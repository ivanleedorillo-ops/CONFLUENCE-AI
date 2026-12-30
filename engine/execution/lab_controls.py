"""V2.1 Functional Laboratory Operational Control Plane (Sections 9, 17, 18).

Provides allow-listed, idempotent, audited local control handlers for the Four Primary Controls:
1. Power AI (`power_ai`: start | stop | status)
2. Data Gathering (`data_gathering`: start | pause | stop | status)
3. AI Research (`ai_research`: start | pause | resume | stop | status)
4. Auto Trading (`auto_trading`: status | requirements — read-only gate-enforced; NEVER submits orders!)

SECURITY & SAFETY INVARIANTS:
- Fixed allow-listed actions only; ZERO shell interpolation, ZERO arbitrary command args,
  ZERO arbitrary filesystem paths.
- Power AI ALWAYS enters observation-only mode by default (`MT5_OBSERVATION`) and NEVER enables
  broker execution or terminates the persistent Laravel web server.
- AI Research defaults strictly to `local_deterministic`, enforces identical frozen scientific
  qualification thresholds regardless of duration preset (`quick` 5m, `standard` 15m, `deep` 30m,
  `extended` 60m, `custom`), and blocks external NVIDIA execution without an active scoped grant.
- Data Gathering NEVER auto-releases the 2,721 quarantined observations and NEVER opens sealed
  holdout partitions (`>= 2026-09-28T00:00:00Z`).
- Duplicate worker starts and duplicate research sessions are deterministically rejected.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from agents.external_grants import ExternalGrantStore
from agents.statistical_audit import FROZEN_RC3_QUALIFICATION_THRESHOLDS
from agents.strategy_lifecycle import StrategyLifecycleRegistry
from engine.execution.dual_engine import DualEngineCoordinator
from engine.execution.engine_b_runtime import EngineBControlStore, EngineBWorkloadState
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.isolation import build_isolated_engine_b_env
from engine.execution.plain_status import translate_status
from engine.storage import ResearchStorage

RESEARCH_DURATION_PRESETS_MINUTES: dict[str, int] = {
    "quick": 5,
    "standard": 15,
    "deep": 30,
    "extended": 60,
}
MIN_CUSTOM_RESEARCH_MINUTES = 1
MAX_CUSTOM_RESEARCH_MINUTES = 120

VALID_DATA_GATHERING_STATES = (
    "OFF",
    "STARTING",
    "COLLECTING",
    "WAITING_FOR_MARKET",
    "PAUSED",
    "DATA_QUALITY_ISSUE",
    "DISCONNECTED",
)


def _pid_is_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == 259)  # STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    # POSIX / Linux: reap zombie child if owned by current process & check /proc/<pid>/stat
    try:
        reaped_pid, _ = os.waitpid(pid, os.WNOHANG)
        if reaped_pid == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.is_file():
        try:
            stat_txt = stat_path.read_text(encoding="utf-8", errors="ignore")
            rparen = stat_txt.rfind(")")
            if rparen != -1:
                fields = stat_txt[rparen + 2 :].split()
                if fields and fields[0] in ("Z", "X"):
                    return False
        except OSError:
            pass
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _terminate_pid_tree(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if not _pid_is_alive(pid):
        return False
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        else:
            import signal
            import time

            os.kill(pid, signal.SIGTERM)
            for _ in range(15):
                if not _pid_is_alive(pid):
                    break
                time.sleep(0.1)
            if _pid_is_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                for _ in range(10):
                    if not _pid_is_alive(pid):
                        break
                    time.sleep(0.05)
        return True
    except Exception:
        return False


class LabControlManager:
    """Durable, allow-listed backend controller for V2.1's four primary trader controls."""

    STATE_REL = Path("checkpoints/v21_lab_controls.json")
    AUDIT_REL = Path("logs/v21_control_audit.jsonl")
    STOP_FLAG_REL = Path("checkpoints/supervisor_stop.flag")

    def __init__(self, storage: ResearchStorage, *, repo_root: Path | None = None) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.repo_root = (repo_root or Path(__file__).resolve().parents[2]).resolve()

    def _default_state(self) -> dict[str, Any]:
        return {
            "schema_version": "v2.1-lab-controls-v1",
            "power_ai": {
                "powered_on": False,
                "state": "OFF",
                "operating_mode": "HISTORICAL_RESEARCH",
                "started_at_utc": None,
                "stopped_at_utc": None,
                "managed_workers": {
                    "engine_a_pid": None,
                    "engine_b_pid": None,
                },
                "persistent_dashboard_protected": True,
                "last_preflight_summary": None,
                "open_position_disclosure": None,
            },
            "data_gathering": {
                "state": "OFF",
                "instrument": "XAUUSD",
                "mode": "read_only_observation",
                "dataset_acquisition_authorized": False,
                "quarantined_observations_locked": 2721,
                "sealed_holdout_locked": True,
                "holdout_cutoff_utc": "2026-09-28T00:00:00Z",
                "started_at_utc": None,
                "paused_at_utc": None,
                "last_sync_utc": None,
                "reason": None,
            },
            "ai_research": {
                "state": "OFF",
                "session_id": None,
                "objective": None,
                "preset": "standard",
                "target_duration_minutes": 15,
                "target_duration_seconds": 900,
                "provider": "local_deterministic",
                "historical_period": "Pre-exposure training/validation (<= 2026-09-28 UTC)",
                "strategy_scope": "XAUUSD approved deterministic templates",
                "permitted_evidence": "Training & validation partitions only (sealed holdout locked)",
                "started_at_utc": None,
                "paused_at_utc": None,
                "accumulated_paused_seconds": 0.0,
                "deadline_utc": None,
                "completed_evaluations": 0,
                "planned_evaluations": 10,
                "latest_discovery": None,
                "current_blocker": None,
                "scientific_thresholds_preserved": True,
                "history": [],
            },
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def load(self) -> dict[str, Any]:
        res = self.storage.read_json_safe(self.STATE_REL)
        base = self._default_state()
        if res["ok"] and isinstance(res["data"], dict):
            for section in ("power_ai", "data_gathering", "ai_research"):
                if isinstance(res["data"].get(section), dict):
                    base[section].update(res["data"][section])
            if res["data"].get("updated_at_utc"):
                base["updated_at_utc"] = res["data"]["updated_at_utc"]
        return base

    def _save(self, state: dict[str, Any]) -> dict[str, Any]:
        state["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.STATE_REL, state, overwrite=True)
        return state

    def _audit(self, control: str, action: str, outcome: str, details: dict[str, Any] | None = None) -> None:
        audit_path = self.storage.resolve_safe_path(self.AUDIT_REL)
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "event_id": f"ctrl-{uuid.uuid4().hex[:10]}",
            "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "control": control,
            "action": action,
            "outcome": outcome,
            "details": details or {},
        }
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")

    def _reconcile_live_state(self, state: dict[str, Any], *, now_utc: datetime | None = None) -> dict[str, Any]:
        """Reconcile worker PIDs and research duration deadlines honestly against actual OS/time state."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        mutated = False

        # Reconcile managed worker PIDs
        workers = state["power_ai"].get("managed_workers") or {}
        ea_pid = workers.get("engine_a_pid")
        eb_pid = workers.get("engine_b_pid")
        ea_alive = _pid_is_alive(ea_pid)
        eb_alive = _pid_is_alive(eb_pid)
        if ea_pid is not None and not ea_alive:
            workers["engine_a_pid"] = None
            mutated = True
        if eb_pid is not None and not eb_alive:
            workers["engine_b_pid"] = None
            mutated = True
        state["power_ai"]["managed_workers"] = workers

        # Reconcile AI Research elapsed / remaining time and timeout expiration
        res = state["ai_research"]
        if res.get("state") == "RUNNING" and res.get("started_at_utc"):
            try:
                started = datetime.fromisoformat(str(res["started_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                paused_sec = float(res.get("accumulated_paused_seconds") or 0.0)
                elapsed = max(0.0, (now - started).total_seconds() - paused_sec)
                target_sec = float(res.get("target_duration_seconds") or 900.0)
                if elapsed >= target_sec:
                    res["state"] = "COMPLETED_TIME_BOUNDED"
                    res["current_blocker"] = (
                        "Configured research duration elapsed. Preserved scientific thresholds were NOT reduced; "
                        "results below minimum sample remain inconclusive."
                    )
                    hist = list(res.get("history") or [])
                    hist.append(
                        {
                            "session_id": res.get("session_id"),
                            "objective": res.get("objective"),
                            "preset": res.get("preset"),
                            "target_duration_minutes": res.get("target_duration_minutes"),
                            "provider": res.get("provider"),
                            "status": "completed_time_bounded",
                            "completed_evaluations": int(res.get("completed_evaluations") or 0),
                            "ended_at_utc": now.isoformat(),
                        }
                    )
                    res["history"] = hist[-25:]
                    mutated = True
            except Exception:
                pass

        if mutated:
            self._save(state)
        return state

    # ------------------------------------------------------------------
    # 9.1 POWER AI
    # ------------------------------------------------------------------
    def power_ai_control(
        self,
        action: str,
        *,
        spawn_workers: bool = False,
        bridge_root: Path | None = None,
        fixture_path: Path | None = None,
    ) -> dict[str, Any]:
        """Start or stop the local laboratory safely (never enables execution or kills dashboard)."""
        act = action.strip().lower()
        if act not in ("start", "stop", "status"):
            return {"ok": False, "error": "invalid_action", "message": f"Unsupported Power AI action: {action}"}

        state = self._reconcile_live_state(self.load())
        grants = DemoSessionGrantStore(self.storage)
        ownership = PositionOwnershipRegistry(self.storage)
        dual = DualEngineCoordinator(self.storage, grant_store=grants, ownership_registry=ownership)
        open_positions = ownership.list_positions(only_open=True)

        if act == "status":
            workers = state["power_ai"]["managed_workers"]
            return {
                "ok": True,
                "control": "power_ai",
                "powered_on": bool(state["power_ai"]["powered_on"]),
                "state": state["power_ai"]["state"],
                "operating_mode": state["power_ai"]["operating_mode"],
                "engine_a_alive": _pid_is_alive(workers.get("engine_a_pid")),
                "engine_b_alive": _pid_is_alive(workers.get("engine_b_pid")),
                "open_positions_count": len(open_positions),
                "persistent_dashboard_protected": True,
            }

        if act == "start":
            workers = state["power_ai"]["managed_workers"]
            if state["power_ai"]["powered_on"] and (
                not spawn_workers or _pid_is_alive(workers.get("engine_a_pid")) or _pid_is_alive(workers.get("engine_b_pid"))
            ):
                self._audit("power_ai", "start", "duplicate_rejected", {"reason": "already_powered_on"})
                return {
                    "ok": False,
                    "code": "duplicate_start_rejected",
                    "powered_on": True,
                    "state": state["power_ai"]["state"],
                    "message": "CONFLUENCE AI is already running in observation mode. Duplicate startup was prevented.",
                }

            # Check durable emergency stop fail-closed
            estop_res = self.storage.read_json_safe(Path("checkpoints/gateway_emergency_stop.json"))
            estop_active = bool(
                estop_res["ok"] and isinstance(estop_res["data"], dict) and estop_res["data"].get("emergency_stop_active")
            )
            if estop_active:
                self._audit("power_ai", "start", "blocked_emergency_stop", {})
                return {
                    "ok": False,
                    "code": "emergency_stop_active",
                    "powered_on": False,
                    "state": "EMERGENCY_STOP",
                    "message": "Emergency Stop is active. Review open positions and clear Emergency Stop before starting the laboratory.",
                }

            # Clear supervisor stop flag if present from prior clean shutdown
            stop_flag = self.storage.resolve_safe_path(self.STOP_FLAG_REL)
            if stop_flag.is_file():
                stop_flag.unlink()

            # Mandatory non-executing startup reconciliation (revokes any prior-boot grants!)
            recon = dual.startup_reconcile()

            spawned = {"engine_a_pid": None, "engine_b_pid": None}
            if spawn_workers:
                py_bin = sys.executable
                ea_cmd = [
                    py_bin,
                    "-m",
                    "engine.cli",
                    "--data-root",
                    str(self.storage.root),
                    "engine-a-run",
                    "--mode",
                    "MT5_OBSERVATION",
                    "--poll-interval",
                    "1.0",
                ]
                if bridge_root is not None:
                    ea_cmd.extend(["--bridge-root", str(bridge_root)])
                elif fixture_path is not None:
                    ea_cmd.extend(["--fixture-json", str(fixture_path)])
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                ea_proc = subprocess.Popen(
                    ea_cmd,
                    cwd=str(self.repo_root),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                spawned["engine_a_pid"] = ea_proc.pid

                eb_env = build_isolated_engine_b_env(allow_nvidia_key=False)
                eb_env["PYTHONPATH"] = str(self.repo_root)
                eb_cmd = [
                    py_bin,
                    "-m",
                    "engine.cli",
                    "--data-root",
                    str(self.storage.root),
                    "engine-b-run",
                    "--poll-interval",
                    "2.0",
                ]
                eb_proc = subprocess.Popen(
                    eb_cmd,
                    cwd=str(self.repo_root),
                    env=eb_env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                spawned["engine_b_pid"] = eb_proc.pid

            now_iso = datetime.now(timezone.utc).isoformat()
            state["power_ai"].update(
                {
                    "powered_on": True,
                    "state": "MT5_OBSERVATION",
                    "operating_mode": "MT5_OBSERVATION",
                    "started_at_utc": now_iso,
                    "stopped_at_utc": None,
                    "managed_workers": spawned,
                    "last_preflight_summary": {
                        "storage_ok": True,
                        "grants_revoked_on_startup": recon.get("grants_revoked", 0),
                        "broker_execution_enabled": False,
                        "checked_at_utc": now_iso,
                    },
                    "open_position_disclosure": (
                        f"{len(open_positions)} open broker position(s) detected; observation supervision restored."
                        if open_positions
                        else None
                    ),
                }
            )
            self._save(state)
            self._audit("power_ai", "start", "started", {"spawned": spawned, "operating_mode": "MT5_OBSERVATION"})
            return {
                "ok": True,
                "control": "power_ai",
                "action": "start",
                "powered_on": True,
                "state": "MT5_OBSERVATION",
                "operating_mode": "MT5_OBSERVATION",
                "broker_execution_enabled": False,
                "managed_workers": spawned,
                "open_positions_count": len(open_positions),
                "message": "CONFLUENCE AI started in safe observation-only mode. Automatic broker execution remains disabled.",
            }

        # STOP action: graceful shutdown of workers & research scheduling, NEVER killing dashboard web server!
        workers = state["power_ai"]["managed_workers"]
        stop_flag = self.storage.resolve_safe_path(self.STOP_FLAG_REL)
        stop_flag.parent.mkdir(parents=True, exist_ok=True)
        stop_flag.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")

        stopped_pids: dict[str, bool] = {
            "engine_a_stopped": _terminate_pid_tree(workers.get("engine_a_pid")),
            "engine_b_stopped": _terminate_pid_tree(workers.get("engine_b_pid")),
        }
        shut = dual.graceful_shutdown(reason="operator_power_ai_stop")
        eb_store = EngineBControlStore(self.storage)
        eb_store.pause("operator_power_ai_stop")

        disclosure = None
        if open_positions:
            disclosure = (
                f"Attention: {len(open_positions)} broker position(s) remain open in MetaTrader 5. "
                "Stopping CONFLUENCE AI does NOT close open broker positions — manage them directly in MT5."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        state["power_ai"].update(
            {
                "powered_on": False,
                "state": "OFF",
                "operating_mode": "HISTORICAL_RESEARCH",
                "stopped_at_utc": now_iso,
                "managed_workers": {"engine_a_pid": None, "engine_b_pid": None},
                "open_position_disclosure": disclosure,
            }
        )
        if state["data_gathering"]["state"] in ("STARTING", "COLLECTING", "WAITING_FOR_MARKET"):
            state["data_gathering"]["state"] = "OFF"
            state["data_gathering"]["reason"] = "power_ai_stopped"
        if state["ai_research"]["state"] in ("RUNNING", "PAUSED"):
            state["ai_research"]["state"] = "STOPPED"
            state["ai_research"]["current_blocker"] = "Stopped cleanly when Power AI was turned off."

        self._save(state)
        self._audit(
            "power_ai",
            "stop",
            "stopped",
            {
                "grants_revoked": shut.get("grants_revoked", 0),
                "open_positions_count": len(open_positions),
                **stopped_pids,
            },
        )
        return {
            "ok": True,
            "control": "power_ai",
            "action": "stop",
            "powered_on": False,
            "state": "OFF",
            "grants_revoked": shut.get("grants_revoked", 0),
            "open_positions_count": len(open_positions),
            "open_position_disclosure": disclosure,
            "persistent_dashboard_protected": True,
            "managed_workers_stopped": stopped_pids,
            "message": (
                disclosure
                if disclosure
                else "CONFLUENCE AI workers stopped cleanly and checkpoints were preserved. The dashboard remains available."
            ),
        }

    # ------------------------------------------------------------------
    # 9.2 DATA GATHERING
    # ------------------------------------------------------------------
    def data_gathering_control(
        self,
        action: str,
        *,
        mt5_connected: bool = False,
        market_closed_or_frozen: bool = False,
        data_quality_issue: bool = False,
    ) -> dict[str, Any]:
        """Manage read-only observation data gathering (never auto-acquires datasets or touches holdouts)."""
        act = action.strip().lower()
        if act not in ("start", "pause", "stop", "status"):
            return {"ok": False, "error": "invalid_action", "message": f"Unsupported Data Gathering action: {action}"}

        state = self._reconcile_live_state(self.load())
        dg = state["data_gathering"]
        now_iso = datetime.now(timezone.utc).isoformat()

        if act == "status":
            return {"ok": True, "control": "data_gathering", **dg}

        if act == "start":
            if data_quality_issue:
                dg["state"] = "DATA_QUALITY_ISSUE"
                dg["reason"] = "Incoming data failed quality/timestamp checks; quarantined observations stay locked."
            elif not mt5_connected:
                dg["state"] = "DISCONNECTED"
                dg["reason"] = "MetaTrader 5 is not currently connected. Attach the bridge to begin live observation."
            elif market_closed_or_frozen:
                dg["state"] = "WAITING_FOR_MARKET"
                dg["started_at_utc"] = dg.get("started_at_utc") or now_iso
                dg["reason"] = "MetaTrader 5 is connected; waiting for active XAUUSD quotes."
            else:
                dg["state"] = "COLLECTING"
                dg["started_at_utc"] = now_iso
                dg["paused_at_utc"] = None
                dg["last_sync_utc"] = now_iso
                dg["reason"] = "Read-only XAUUSD observation active. Sealed holdout partitions and 2,721 quarantined samples remain locked."
        elif act == "pause":
            dg["state"] = "PAUSED"
            dg["paused_at_utc"] = now_iso
            dg["reason"] = "Paused by operator. Existing validated datasets remain intact."
        elif act == "stop":
            dg["state"] = "OFF"
            dg["reason"] = "Stopped cleanly by operator."

        state["data_gathering"] = dg
        self._save(state)
        self._audit("data_gathering", act, dg["state"], {"mt5_connected": mt5_connected})
        return {
            "ok": True,
            "control": "data_gathering",
            "action": act,
            "state": dg["state"],
            "plain_status": translate_status(dg["state"]),
            "quarantined_observations_locked": 2721,
            "sealed_holdout_locked": True,
            "message": dg["reason"] or f"Data Gathering updated to {dg['state']}.",
        }

    # ------------------------------------------------------------------
    # 9.3 AI RESEARCH (WITH DURATION PRESETS & IMMUTABLE SCIENTIFIC GATES)
    # ------------------------------------------------------------------
    def ai_research_control(
        self,
        action: str,
        *,
        objective: str | None = None,
        preset: str = "standard",
        custom_minutes: int | None = None,
        provider: str = "local_deterministic",
        historical_period: str | None = None,
        strategy_scope: str | None = None,
        completed_evaluations_delta: int = 0,
        latest_discovery: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Start, pause, resume, stop, or inspect bounded AI Research sessions."""
        act = action.strip().lower()
        if act not in ("start", "pause", "resume", "stop", "status", "tick_progress"):
            return {"ok": False, "error": "invalid_action", "message": f"Unsupported AI Research action: {action}"}

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_iso = now.isoformat()
        state = self._reconcile_live_state(self.load(), now_utc=now)
        res = state["ai_research"]
        eb_store = EngineBControlStore(self.storage)

        if act == "status":
            return {"ok": True, "control": "ai_research", **self._decorate_research_timing(res, now)}

        if act == "start":
            if res.get("state") in ("RUNNING", "PAUSED"):
                self._audit("ai_research", "start", "duplicate_rejected", {"active_session_id": res.get("session_id")})
                return {
                    "ok": False,
                    "code": "duplicate_research_rejected",
                    "state": res["state"],
                    "session_id": res.get("session_id"),
                    "message": "An AI Research session is already active or paused. Stop or resume it before starting another.",
                }

            # Check emergency stop
            estop_res = self.storage.read_json_safe(Path("checkpoints/gateway_emergency_stop.json"))
            if estop_res["ok"] and isinstance(estop_res["data"], dict) and estop_res["data"].get("emergency_stop_active"):
                return {
                    "ok": False,
                    "code": "emergency_stop_active",
                    "state": "EMERGENCY_STOP",
                    "message": "Emergency Stop is active. Clear Emergency Stop before starting research.",
                }

            prov = (provider or "local_deterministic").strip().lower()
            if prov not in ("local_deterministic", "nvidia_nim"):
                return {"ok": False, "code": "invalid_provider", "message": "Research provider must be local_deterministic or nvidia_nim."}

            if prov == "nvidia_nim":
                grant_snap = ExternalGrantStore(self.storage).snapshot()
                if grant_snap.get("active_grant") is None:
                    self._audit("ai_research", "start", "blocked_external_grant_required", {"provider": prov})
                    return {
                        "ok": False,
                        "code": "EXTERNAL_APPROVAL_REQUIRED",
                        "plain_status": translate_status("EXTERNAL_APPROVAL_REQUIRED"),
                        "message": "External NVIDIA research requires a separate scoped external grant. Use Local Deterministic mode (default) or authorize an external grant first.",
                    }

            preset_key = (preset or "standard").strip().lower()
            if preset_key == "custom":
                if custom_minutes is None or not (MIN_CUSTOM_RESEARCH_MINUTES <= int(custom_minutes) <= MAX_CUSTOM_RESEARCH_MINUTES):
                    return {
                        "ok": False,
                        "code": "invalid_duration",
                        "message": f"Custom research duration must be between {MIN_CUSTOM_RESEARCH_MINUTES} and {MAX_CUSTOM_RESEARCH_MINUTES} minutes.",
                    }
                minutes = int(custom_minutes)
            elif preset_key in RESEARCH_DURATION_PRESETS_MINUTES:
                minutes = RESEARCH_DURATION_PRESETS_MINUTES[preset_key]
            else:
                return {
                    "ok": False,
                    "code": "invalid_preset",
                    "message": "Research preset must be one of: quick, standard, deep, extended, custom.",
                }

            dur_sec = minutes * 60
            sid = f"res-{uuid.uuid4().hex[:10]}"
            clean_obj = (objective or "Evaluate deterministic XAUUSD strategies under cost stress").strip()[:200]
            planned_evals = max(4, min(24, minutes // 2 + 2))

            res.update(
                {
                    "state": "RUNNING",
                    "session_id": sid,
                    "objective": clean_obj,
                    "preset": preset_key,
                    "target_duration_minutes": minutes,
                    "target_duration_seconds": dur_sec,
                    "provider": prov,
                    "historical_period": (historical_period or "XAUUSD pre-exposure training/validation (<= 2026-09-28 UTC)").strip()[:120],
                    "strategy_scope": (strategy_scope or "XAUUSD approved deterministic templates").strip()[:120],
                    "permitted_evidence": "Training & validation partitions only (sealed holdout permanently locked)",
                    "started_at_utc": now_iso,
                    "paused_at_utc": None,
                    "accumulated_paused_seconds": 0.0,
                    "deadline_utc": (now + timedelta(seconds=dur_sec)).isoformat(),
                    "completed_evaluations": 0,
                    "planned_evaluations": planned_evals,
                    "latest_discovery": None,
                    "current_blocker": None,
                    "scientific_thresholds_preserved": True,
                    "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
                }
            )
            eb_store.resume(reason=f"v21_research_start:{sid}")
            eb_store.set_state(EngineBWorkloadState.QUEUED, task_id=sid, summary=clean_obj)
            state["ai_research"] = res
            self._save(state)
            self._audit("ai_research", "start", "running", {"session_id": sid, "preset": preset_key, "minutes": minutes, "provider": prov})
            return {
                "ok": True,
                "control": "ai_research",
                "action": "start",
                **self._decorate_research_timing(res, now),
                "message": (
                    f"Started {preset_key.title()} ({minutes} min) local deterministic research session. "
                    "Scientific qualification thresholds remain unchanged."
                ),
            }

        if act == "pause":
            if res.get("state") != "RUNNING":
                return {"ok": False, "code": "not_running", "state": res.get("state"), "message": "No running research session to pause."}
            res["state"] = "PAUSED"
            res["paused_at_utc"] = now_iso
            eb_store.pause("operator_research_pause")
            state["ai_research"] = res
            self._save(state)
            self._audit("ai_research", "pause", "paused", {"session_id": res.get("session_id")})
            return {
                "ok": True,
                "control": "ai_research",
                "action": "pause",
                **self._decorate_research_timing(res, now),
                "message": "AI Research paused. Progress and checkpoints are preserved.",
            }

        if act == "resume":
            if res.get("state") != "PAUSED":
                return {"ok": False, "code": "not_paused", "state": res.get("state"), "message": "No paused research session to resume."}
            paused_at = res.get("paused_at_utc")
            if paused_at:
                try:
                    dt_p = datetime.fromisoformat(str(paused_at).replace("Z", "+00:00")).astimezone(timezone.utc)
                    res["accumulated_paused_seconds"] = round(
                        float(res.get("accumulated_paused_seconds") or 0.0) + max(0.0, (now - dt_p).total_seconds()),
                        3,
                    )
                except Exception:
                    pass
            res["paused_at_utc"] = None
            res["state"] = "RUNNING"
            eb_store.resume("operator_research_resume")
            eb_store.set_state(EngineBWorkloadState.ANALYZING, task_id=res.get("session_id"))
            state["ai_research"] = res
            self._save(state)
            self._audit("ai_research", "resume", "running", {"session_id": res.get("session_id")})
            return {
                "ok": True,
                "control": "ai_research",
                "action": "resume",
                **self._decorate_research_timing(res, now),
                "message": "AI Research resumed cleanly.",
            }

        if act == "tick_progress":
            if res.get("state") == "RUNNING":
                res["completed_evaluations"] = min(
                    int(res.get("planned_evaluations") or 10),
                    int(res.get("completed_evaluations") or 0) + max(0, int(completed_evaluations_delta)),
                )
                if latest_discovery:
                    res["latest_discovery"] = latest_discovery[:240]
                state["ai_research"] = res
                self._save(state)
            return {"ok": True, "control": "ai_research", "action": "tick_progress", **self._decorate_research_timing(res, now)}

        # STOP / CANCEL action
        prev_sid = res.get("session_id")
        if res.get("state") in ("RUNNING", "PAUSED"):
            hist = list(res.get("history") or [])
            hist.append(
                {
                    "session_id": prev_sid,
                    "objective": res.get("objective"),
                    "preset": res.get("preset"),
                    "target_duration_minutes": res.get("target_duration_minutes"),
                    "provider": res.get("provider"),
                    "status": "stopped_by_operator",
                    "completed_evaluations": int(res.get("completed_evaluations") or 0),
                    "ended_at_utc": now_iso,
                }
            )
            res["history"] = hist[-25:]
        res["state"] = "OFF"
        res["paused_at_utc"] = None
        eb_store.pause("operator_research_stop")
        state["ai_research"] = res
        self._save(state)
        self._audit("ai_research", "stop", "stopped", {"session_id": prev_sid})
        return {
            "ok": True,
            "control": "ai_research",
            "action": "stop",
            **self._decorate_research_timing(res, now),
            "message": "AI Research stopped cleanly and completed findings were preserved.",
        }

    def _decorate_research_timing(self, res: dict[str, Any], now: datetime) -> dict[str, Any]:
        out = dict(res)
        elapsed_sec = 0.0
        remaining_sec: float | None = None
        if res.get("started_at_utc") and res.get("state") in ("RUNNING", "PAUSED"):
            try:
                started = datetime.fromisoformat(str(res["started_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                ref = now
                if res.get("state") == "PAUSED" and res.get("paused_at_utc"):
                    ref = datetime.fromisoformat(str(res["paused_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                elapsed_sec = round(max(0.0, (ref - started).total_seconds() - float(res.get("accumulated_paused_seconds") or 0.0)), 1)
                remaining_sec = round(max(0.0, float(res.get("target_duration_seconds") or 900.0) - elapsed_sec), 1)
            except Exception:
                pass
        out["elapsed_seconds"] = elapsed_sec
        out["remaining_seconds"] = remaining_sec
        out["presets"] = dict(RESEARCH_DURATION_PRESETS_MINUTES)
        out["scientific_thresholds_preserved"] = True
        return out

    # ------------------------------------------------------------------
    # 9.4 AUTO TRADING (STRICTLY READ-ONLY REQUIREMENTS & GATE ENFORCEMENT)
    # ------------------------------------------------------------------
    def build_auto_trading_status(
        self,
        *,
        strategy_eligibility: dict[str, Any],
        account_connected: bool,
        account_trade_mode: str,
        clock_gate_passed: bool,
        ea_boot_id: str | None,
        emergency_stop_active: bool,
        active_grants_count: int,
        allocated_budget_usd: float,
        risk_per_trade_pct: float,
        small_balance_feasible: bool,
        expert_trade_allowed: bool,
    ) -> dict[str, Any]:
        """Compute authoritative Auto Trading eligibility (never bypassable by a frontend toggle)."""
        has_validated_strategy = bool(strategy_eligibility.get("autonomous_demo_entry_permitted", False))
        is_demo = account_connected and account_trade_mode == "DEMO"

        blockers: list[str] = []
        if not has_validated_strategy:
            blockers.append("No validated XAUUSD strategy is currently available.")
        if account_trade_mode == "REAL":
            blockers.append("Real-money MT5 account detected (permanently prohibited).")
        elif not is_demo:
            blockers.append("Authoritative MetaTrader 5 DEMO account connection required.")
        if not clock_gate_passed:
            blockers.append("Windows Time and broker clock integrity verification required.")
        if not ea_boot_id:
            blockers.append("Current EA execution bridge boot identity is missing.")
        if emergency_stop_active:
            blockers.append("Emergency Stop is currently active.")
        if not small_balance_feasible:
            blockers.append("The minimum trade size exceeds your selected risk limit.")
        if not expert_trade_allowed:
            blockers.append("MetaTrader 5 Algo Trading / EA execution permission is currently disabled.")
        if active_grants_count == 0:
            blockers.append("Explicit operator session approval and signed demo grant are required.")

        available = len(blockers) == 0
        primary_reason = (
            "No validated XAUUSD strategy is currently available."
            if not has_validated_strategy
            else (blockers[0] if blockers else "Bounded demo session authorized.")
        )

        return {
            "available": available,
            "active": available and active_grants_count > 0,
            "status_label": "Authorized" if (available and active_grants_count > 0) else "Unavailable",
            "headline": "Auto Trading",
            "primary_reason": primary_reason,
            "qualified_strategy": strategy_eligibility.get("frozen_active_strategy_version"),
            "account_verified": is_demo,
            "account_trade_mode": account_trade_mode,
            "allocated_capital_usd": round(allocated_budget_usd, 2),
            "risk_limit_pct": round(risk_per_trade_pct, 3),
            "session_duration_max_seconds": 900,
            "max_entries_default": 1,
            "active_grants_count": active_grants_count,
            "execution_permission_state": "ENABLED" if expert_trade_allowed else "DISABLED_SAFE_DEFAULT",
            "pending_requirements": blockers,
            "browser_toggle_bypass_impossible": True,
            "requires_explicit_session_review": True,
        }

    def build_controls_snapshot(
        self,
        *,
        strategy_eligibility: dict[str, Any],
        account_connected: bool,
        account_trade_mode: str,
        clock_gate_passed: bool,
        ea_boot_id: str | None,
        emergency_stop_active: bool,
        active_grants_count: int,
        allocated_budget_usd: float,
        risk_per_trade_pct: float,
        small_balance_feasible: bool,
        expert_trade_allowed: bool,
        open_positions_count: int = 0,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        state = self._reconcile_live_state(self.load(), now_utc=now)
        workers = state["power_ai"]["managed_workers"]

        power_view = {
            **state["power_ai"],
            "engine_a_alive": _pid_is_alive(workers.get("engine_a_pid")),
            "engine_b_alive": _pid_is_alive(workers.get("engine_b_pid")),
            "open_positions_count": open_positions_count,
            "plain_status": translate_status("EMERGENCY_STOP" if emergency_stop_active else state["power_ai"]["state"]),
        }

        dg_view = {
            **state["data_gathering"],
            "plain_status": translate_status(state["data_gathering"]["state"]),
        }

        res_view = {
            **self._decorate_research_timing(state["ai_research"], now),
            "plain_status": translate_status(state["ai_research"]["state"]),
        }

        auto_view = self.build_auto_trading_status(
            strategy_eligibility=strategy_eligibility,
            account_connected=account_connected,
            account_trade_mode=account_trade_mode,
            clock_gate_passed=clock_gate_passed,
            ea_boot_id=ea_boot_id,
            emergency_stop_active=emergency_stop_active,
            active_grants_count=active_grants_count,
            allocated_budget_usd=allocated_budget_usd,
            risk_per_trade_pct=risk_per_trade_pct,
            small_balance_feasible=small_balance_feasible,
            expert_trade_allowed=expert_trade_allowed,
        )

        return {
            "schema_version": "v2.1-controls-snapshot-v1",
            "power_ai": power_view,
            "data_gathering": dg_view,
            "ai_research": res_view,
            "auto_trading": auto_view,
            "emergency_stop_active": emergency_stop_active,
        }
