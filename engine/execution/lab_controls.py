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

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from agents.external_grants import ExternalGrantStore
from agents.hybrid_orchestrator import (
    DEFAULT_HYBRID_MODEL,
    HYBRID_GRANT_TTL_SECONDS,
    HYBRID_MAX_INFERENCE_REQUESTS,
    HYBRID_MAX_TOKENS,
    _init_stage_list,
)
from agents.statistical_audit import FROZEN_RC3_QUALIFICATION_THRESHOLDS
from agents.strategy_lifecycle import StrategyLifecycleRegistry
from agents.worker import BackgroundResearchWorker
from engine.data.protocol import PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE
from engine.execution.dual_engine import DualEngineCoordinator
from engine.execution.engine_b_runtime import EngineBControlStore, EngineBWorkloadState, ResearchOrchestrationPhase
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.hybrid_auth import HybridAuthorizationStore, build_hybrid_readiness_catalog
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.isolation import build_isolated_engine_b_env
from engine.execution.plain_status import translate_status
from engine.execution.research_sessions import (
    SEALED_HOLDOUT_CUTOFF_UTC,
    ResearchSessionStore,
    build_prioritized_candidate_plan,
    discover_approved_xauusd_datasets,
    finalize_research_session,
    planned_evaluations_for_preset,
)
from engine.execution.resource_guard import LocalHardwareResourceGuard
from engine.storage import ResearchStorage

RESEARCH_DURATION_PRESETS_MINUTES: dict[str, int] = {
    "quick": 5,
    "standard": 15,
    "deep": 30,
    "extended": 60,
}
MIN_CUSTOM_RESEARCH_MINUTES = 1
MAX_CUSTOM_RESEARCH_MINUTES = 120
MAX_RESEARCH_OBJECTIVE_CHARS = 5000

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


def _is_same_or_descendant_pid(candidate_pid: int | None, root_pid: int | None) -> bool:
    """Return True if `candidate_pid` equals `root_pid` or is a direct/nested child of `root_pid`.

    Handles Windows `.venv\\Scripts\\python.exe` launcher stubs where `Popen().pid` is the stub
    launcher PID while the real Python interpreter holding `engine_b.lock` is its child process.
    """
    if not isinstance(candidate_pid, int) or not isinstance(root_pid, int):
        return False
    if candidate_pid <= 0 or root_pid <= 0:
        return False
    if candidate_pid == root_pid:
        return True
    if os.name != "nt":
        # On Linux, check /proc/<pid>/stat ppid chain (up to 4 hops)
        cur = candidate_pid
        for _ in range(4):
            stat_path = Path(f"/proc/{cur}/stat")
            if not stat_path.is_file():
                break
            try:
                txt = stat_path.read_text(encoding="utf-8", errors="ignore")
                rparen = txt.rfind(")")
                if rparen == -1:
                    break
                fields = txt[rparen + 2 :].split()
                if len(fields) < 2:
                    break
                ppid = int(fields[1])
                if ppid == root_pid:
                    return True
                if ppid <= 1 or ppid == cur:
                    break
                cur = ppid
            except Exception:
                break
        return False

    try:
        import ctypes
        import ctypes.wintypes

        TH32CS_SNAPPROCESS = 0x00000002

        class _PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", ctypes.wintypes.DWORD),
                ("cntUsage", ctypes.wintypes.DWORD),
                ("th32ProcessID", ctypes.wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.wintypes.DWORD),
                ("cntThreads", ctypes.wintypes.DWORD),
                ("th32ParentProcessID", ctypes.wintypes.DWORD),
                ("pcPriClassBase", ctypes.wintypes.LONG),
                ("dwFlags", ctypes.wintypes.DWORD),
                ("szExeFile", ctypes.wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == ctypes.wintypes.HANDLE(-1).value:
            return False
        parent_map: dict[int, int] = {}
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                parent_map[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snap)

        cur = candidate_pid
        for _ in range(5):
            ppid = parent_map.get(cur)
            if ppid is None or ppid <= 0 or ppid == cur:
                break
            if ppid == root_pid:
                return True
            cur = ppid
    except Exception:
        return False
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
                "model": None,
                "research_mode": "local_deterministic",
                "grant_id": None,
                "stages": [],
                "agent_summaries": [],
                "requests_consumed": 0,
                "max_requests": 0,
                "confirmed_tokens": 0,
                "unresolved_tokens": 0,
                "max_tokens": 0,
                "current_strategy_family": None,
                "failure_classification": None,
                "historical_period": "Pre-exposure training/validation (<= 2026-09-28 UTC)",
                "strategy_scope": "XAUUSD approved deterministic templates",
                "permitted_evidence": "Training & validation partitions only (sealed holdout locked)",
                "started_at_utc": None,
                "paused_at_utc": None,
                "accumulated_paused_seconds": 0.0,
                "deadline_utc": None,
                "current_stage": "IDLE",
                "current_strategy": None,
                "current_candidate_id": None,
                "completed_evaluations": 0,
                "planned_evaluations": 0,
                "completed_backtests": 0,
                "qualified_count": 0,
                "rejected_count": 0,
                "inconclusive_count": 0,
                "worker_pid": None,
                "worker_alive": False,
                "worker_heartbeat_utc": None,
                "worker_error": None,
                "spawned_worker": False,
                "latest_activity": None,
                "latest_discovery": None,
                "current_blocker": None,
                "report_available": False,
                "report_path": None,
                "memory_admissions_count": 0,
                "memory_rejections_count": 0,
                "outcome_summary": None,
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

    def _inspect_engine_b_worker(self) -> dict[str, Any]:
        """Inspect actual live Engine B worker lock, PID liveness, and latest checkpoint heartbeat.

        Reads `pid` and `heartbeat_utc` from `lock_info["details"]` (where `WorkerLockManager.inspect()`
        stores lock owner metadata) so Windows `.venv` child interpreter PIDs are resolved accurately.
        """
        from engine.execution.runtime_workers import EngineBRuntimeLock

        lock_info = EngineBRuntimeLock(self.storage).inspect(stale_after_seconds=90.0)
        lock_details = lock_info.get("details") if isinstance(lock_info.get("details"), dict) else {}
        raw_lock_pid = lock_details.get("pid")
        lock_pid = int(raw_lock_pid) if isinstance(raw_lock_pid, int) and raw_lock_pid > 0 else None
        lock_proc_state = lock_info.get("process_state")
        lock_alive = bool(
            lock_info.get("locked")
            and lock_pid is not None
            and lock_proc_state != "dead"
            and lock_proc_state != "pid_reused"
            and _pid_is_alive(lock_pid)
        )

        chk_res = self.storage.read_json_safe(Path("checkpoints/engine_b_checkpoint.json"))
        chk = chk_res["data"] if (chk_res["ok"] and isinstance(chk_res["data"], dict)) else {}
        raw_chk_pid = chk.get("pid")
        chk_pid = int(raw_chk_pid) if isinstance(raw_chk_pid, int) and raw_chk_pid > 0 else None
        chk_alive = _pid_is_alive(chk_pid) if chk_pid is not None else False
        hb_utc = lock_details.get("heartbeat_utc") or lock_details.get("acquired_at_utc") or chk.get("last_tick_utc")

        effective_pid = lock_pid if lock_alive else (chk_pid if chk_alive else None)
        return {
            "alive": bool(lock_alive or chk_alive),
            "pid": effective_pid,
            "lock_held": bool(lock_info.get("locked") and lock_alive),
            "lock_acquired_at_utc": lock_details.get("acquired_at_utc"),
            "stale_lock": bool(lock_info.get("stale_heartbeat")),
            "heartbeat_utc": hb_utc,
            "workload_state": chk.get("workload_state"),
            "activity": chk.get("activity"),
        }

    def _ensure_engine_b_worker(
        self,
        *,
        session_id: str,
        worker_spawn_fn: Callable[[list[str], dict[str, str], Path], Any] | None = None,
        startup_wait_seconds: float = 15.0,
    ) -> dict[str, Any]:
        """Reuse an existing healthy Engine B worker or spawn & verify exactly one isolated Engine B process.

        Resolves Windows `.venv\\Scripts\\python.exe` launcher stub PIDs to the actual child interpreter PID
        holding `checkpoints/engine_b.lock`, eliminating the 15-second false PID mismatch spin.
        """
        from engine.execution.runtime_workers import EngineBRuntimeLock

        existing = self._inspect_engine_b_worker()
        if existing["alive"] and existing["pid"]:
            return {
                "ok": True,
                "reused": True,
                "pid": int(existing["pid"]),
                "launcher_pid": int(existing["pid"]),
                "heartbeat_utc": existing["heartbeat_utc"],
            }

        # Reclaim any dead stale lock cleanly before launching
        EngineBRuntimeLock(self.storage).try_reclaim_dead_lock()

        # Clear prior graceful-shutdown stop flag when operator explicitly starts a fresh research session
        stop_flag = self.storage.resolve_safe_path(self.STOP_FLAG_REL)
        if stop_flag.is_file():
            try:
                stop_flag.unlink()
            except OSError:
                pass

        stderr_rel = Path("experiments/research_sessions") / session_id / "worker_stderr.log"
        stderr_path = self.storage.resolve_safe_path(stderr_rel)
        stderr_path.parent.mkdir(parents=True, exist_ok=True)

        eb_env = build_isolated_engine_b_env(allow_nvidia_key=False)
        eb_env["PYTHONPATH"] = str(self.repo_root)
        eb_cmd = [
            sys.executable,
            "-m",
            "engine.cli",
            "--data-root",
            str(self.storage.root),
            "engine-b-run",
            "--poll-interval",
            "1.0",
        ]

        spawn_started_utc = datetime.now(timezone.utc) - timedelta(seconds=1.5)
        try:
            if worker_spawn_fn is not None:
                proc = worker_spawn_fn(eb_cmd, eb_env, stderr_path)
            else:
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                with stderr_path.open("wb") as err_fh:
                    proc = subprocess.Popen(
                        eb_cmd,
                        cwd=str(self.repo_root),
                        env=eb_env,
                        stdout=subprocess.DEVNULL,
                        stderr=err_fh,
                        creationflags=creation_flags,
                    )
        except Exception as exc:
            return {"ok": False, "error": f"Failed to launch Engine B process: {exc}", "pid": None}

        launcher_pid = getattr(proc, "pid", None)
        deadline = time.monotonic() + max(0.5, float(startup_wait_seconds))
        verified_pid: int | None = None
        verified_hb: str | None = None

        def _lock_acquired_since_spawn(info_dict: dict[str, Any]) -> bool:
            raw_acq = info_dict.get("lock_acquired_at_utc") or info_dict.get("heartbeat_utc")
            if not isinstance(raw_acq, str) or not raw_acq.strip():
                return False
            try:
                acq_dt = datetime.fromisoformat(raw_acq.replace("Z", "+00:00")).astimezone(timezone.utc)
                return acq_dt >= spawn_started_utc
            except Exception:
                return False

        while time.monotonic() < deadline:
            info = self._inspect_engine_b_worker()
            cand_pid = info.get("pid")
            if info["alive"] and isinstance(cand_pid, int) and (info["lock_held"] or info["heartbeat_utc"]):
                if _is_same_or_descendant_pid(cand_pid, launcher_pid) or (
                    info["lock_held"] and _lock_acquired_since_spawn(info)
                ):
                    verified_pid = int(cand_pid)
                    verified_hb = info["heartbeat_utc"]
                    break
            rc = proc.poll() if hasattr(proc, "poll") else None
            if rc is not None:
                # Re-inspect once in case a thin launcher wrapper exited cleanly after handing off to child
                info_post = self._inspect_engine_b_worker()
                post_pid = info_post.get("pid")
                if (
                    rc == 0
                    and info_post["alive"]
                    and isinstance(post_pid, int)
                    and info_post["lock_held"]
                    and _lock_acquired_since_spawn(info_post)
                ):
                    verified_pid = int(post_pid)
                    verified_hb = info_post["heartbeat_utc"]
                    break
                err_tail = ""
                if stderr_path.is_file():
                    err_tail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
                return {
                    "ok": False,
                    "error": f"Engine B worker exited immediately (code={rc}). {err_tail}".strip(),
                    "pid": launcher_pid,
                }
            time.sleep(0.15)

        if verified_pid is None:
            info_final = self._inspect_engine_b_worker()
            final_pid = info_final.get("pid")
            if (
                info_final["alive"]
                and isinstance(final_pid, int)
                and (
                    _is_same_or_descendant_pid(final_pid, launcher_pid)
                    or (info_final["lock_held"] and _lock_acquired_since_spawn(info_final))
                )
            ):
                verified_pid = int(final_pid)
                verified_hb = info_final["heartbeat_utc"]

        if verified_pid is None or not _pid_is_alive(verified_pid):
            err_tail = ""
            if stderr_path.is_file():
                err_tail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
            _terminate_pid_tree(launcher_pid)
            return {
                "ok": False,
                "error": f"Engine B worker did not establish a healthy lock or checkpoint within startup window. {err_tail}".strip(),
                "pid": launcher_pid,
            }

        return {
            "ok": True,
            "reused": False,
            "pid": int(verified_pid),
            "launcher_pid": int(launcher_pid) if isinstance(launcher_pid, int) else int(verified_pid),
            "heartbeat_utc": verified_hb,
        }

    def _spawn_hybrid_session_worker(
        self,
        *,
        session_id: str,
        grant_id: str,
        model: str,
        authorization_id: str,
        worker_spawn_fn: Callable[[list[str], dict[str, str], Path], Any] | None = None,
        startup_wait_seconds: float = 15.0,
    ) -> dict[str, Any]:
        """Spawn ONE short-lived, credential-scoped hybrid worker subprocess bound to a single session & grant.

        NEVER reuses a long-lived Local Deterministic Engine B worker so long-lived workers never
        inherit NVIDIA_NIM_API_KEY. Stops any idle local Engine B worker first so EngineBRuntimeLock
        is cleanly transferred for concurrency=1 enforcement.
        """
        from engine.execution.runtime_workers import EngineBRuntimeLock

        existing = self._inspect_engine_b_worker()
        if existing["alive"] and existing["pid"]:
            # Terminate idle long-lived local worker before starting the single-session hybrid process
            _terminate_pid_tree(int(existing["pid"]))
            time.sleep(0.25)

        EngineBRuntimeLock(self.storage).try_reclaim_dead_lock()

        stderr_rel = Path("experiments/research_sessions") / session_id / "hybrid_worker_stderr.log"
        stderr_path = self.storage.resolve_safe_path(stderr_rel)
        stderr_path.parent.mkdir(parents=True, exist_ok=True)

        # Credential isolation (Section 19): allow_nvidia_key=True ONLY for this single confirmed hybrid process!
        hyb_env = build_isolated_engine_b_env(allow_nvidia_key=True)
        hyb_env["PYTHONPATH"] = str(self.repo_root)
        # Propagate optional isolated acceptance namespace if explicitly configured server-side
        for acc_key in ("CONFLUENCE_HYBRID_ACCEPTANCE_RESULTS_DIR", "CONFLUENCE_HYBRID_ACCEPTANCE_ALLOW_MEMORY"):
            if os.environ.get(acc_key):
                hyb_env[acc_key] = os.environ[acc_key]

        hyb_cmd = [
            sys.executable,
            "-m",
            "engine.cli",
            "--data-root",
            str(self.storage.root),
            "engine-b-hybrid-run",
            "--session-id",
            session_id,
            "--grant-id",
            grant_id,
            "--model",
            model,
            "--authorization-id",
            authorization_id,
        ]

        spawn_started_utc = datetime.now(timezone.utc) - timedelta(seconds=1.5)
        try:
            if worker_spawn_fn is not None:
                proc = worker_spawn_fn(hyb_cmd, hyb_env, stderr_path)
            else:
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                with stderr_path.open("wb") as err_fh:
                    proc = subprocess.Popen(
                        hyb_cmd,
                        cwd=str(self.repo_root),
                        env=hyb_env,
                        stdout=subprocess.DEVNULL,
                        stderr=err_fh,
                        creationflags=creation_flags,
                    )
        except Exception as exc:
            return {"ok": False, "error": f"Failed to launch hybrid Engine B process: {exc}", "pid": None}

        launcher_pid = getattr(proc, "pid", None)
        deadline = time.monotonic() + max(0.5, float(startup_wait_seconds))
        verified_pid: int | None = None
        verified_hb: str | None = None
        sess_store = ResearchSessionStore(self.storage)

        while time.monotonic() < deadline:
            info = self._inspect_engine_b_worker()
            cand_pid = info.get("pid")
            cur_s = sess_store.load_session(session_id)
            if cur_s is not None and str(cur_s.get("state") or "").upper() in ("COMPLETED", "FAILED", "CANCELLED"):
                return {
                    "ok": True,
                    "reused": False,
                    "pid": int(cand_pid) if isinstance(cand_pid, int) else (int(launcher_pid) if isinstance(launcher_pid, int) else 0),
                    "launcher_pid": int(launcher_pid) if isinstance(launcher_pid, int) else None,
                    "heartbeat_utc": info.get("heartbeat_utc") or datetime.now(timezone.utc).isoformat(),
                    "completed_quickly": True,
                }
            if info["alive"] and isinstance(cand_pid, int) and info["lock_held"]:
                raw_acq = info.get("lock_acquired_at_utc") or info.get("heartbeat_utc")
                acq_ok = False
                if isinstance(raw_acq, str) and raw_acq.strip():
                    try:
                        acq_ok = datetime.fromisoformat(raw_acq.replace("Z", "+00:00")).astimezone(timezone.utc) >= spawn_started_utc
                    except Exception:
                        acq_ok = False
                if _is_same_or_descendant_pid(cand_pid, launcher_pid) or acq_ok:
                    verified_pid = int(cand_pid)
                    verified_hb = info["heartbeat_utc"]
                    break
            rc = proc.poll() if hasattr(proc, "poll") else None
            if rc is not None:
                cur_post = sess_store.load_session(session_id)
                if cur_post is not None and str(cur_post.get("state") or "").upper() in ("COMPLETED", "FAILED", "CANCELLED"):
                    return {
                        "ok": True,
                        "reused": False,
                        "pid": int(launcher_pid) if isinstance(launcher_pid, int) else 0,
                        "launcher_pid": int(launcher_pid) if isinstance(launcher_pid, int) else None,
                        "heartbeat_utc": datetime.now(timezone.utc).isoformat(),
                        "completed_quickly": True,
                    }
                err_tail = ""
                if stderr_path.is_file():
                    err_tail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
                return {
                    "ok": False,
                    "error": f"Hybrid Engine B worker exited immediately (code={rc}). {err_tail}".strip(),
                    "pid": launcher_pid,
                }
            time.sleep(0.15)

        if verified_pid is None or not _pid_is_alive(verified_pid):
            err_tail = ""
            if stderr_path.is_file():
                err_tail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
            _terminate_pid_tree(launcher_pid)
            return {
                "ok": False,
                "error": f"Hybrid Engine B worker did not acquire lock within startup window. {err_tail}".strip(),
                "pid": launcher_pid,
            }

        return {
            "ok": True,
            "reused": False,
            "pid": int(verified_pid),
            "launcher_pid": int(launcher_pid) if isinstance(launcher_pid, int) else int(verified_pid),
            "heartbeat_utc": verified_hb,
        }

    def _reconcile_live_state(self, state: dict[str, Any], *, now_utc: datetime | None = None) -> dict[str, Any]:
        """Reconcile worker PIDs and V2.1.2 research session telemetry honestly against persisted execution records.

        NEVER fabricates progress or completion from elapsed wall-clock time!
        """
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        mutated = False

        # Reconcile managed worker PIDs (including externally reused live Engine B)
        workers = state["power_ai"].get("managed_workers") or {}
        ea_pid = workers.get("engine_a_pid")
        eb_pid = workers.get("engine_b_pid")
        ea_alive = _pid_is_alive(ea_pid)
        eb_info = self._inspect_engine_b_worker()
        eb_alive = _pid_is_alive(eb_pid) or eb_info["alive"]
        if ea_pid is not None and not ea_alive:
            workers["engine_a_pid"] = None
            mutated = True
        if eb_pid is not None and not _pid_is_alive(eb_pid):
            workers["engine_b_pid"] = eb_info["pid"] if eb_info["alive"] else None
            mutated = True
        elif eb_pid is None and eb_info["alive"] and eb_info["pid"]:
            workers["engine_b_pid"] = eb_info["pid"]
            mutated = True
        state["power_ai"]["managed_workers"] = workers

        # Reconcile AI Research directly from persisted ResearchSessionStore (authoritative source of truth!)
        res = state["ai_research"]
        sess_store = ResearchSessionStore(self.storage)
        sid = res.get("session_id")
        sess = sess_store.load_session(str(sid)) if sid else sess_store.get_active_session()

        if sess is not None:
            # Check if an active session's worker died unexpectedly when a real worker was spawned!
            if (
                sess.get("state") in ("QUEUED", "RUNNING")
                and bool(sess.get("spawned_worker"))
                and not eb_alive
            ):
                # Re-read once in case Engine B finished and exited cleanly in the last millisecond
                fresh_sess = sess_store.load_session(str(sess["session_id"])) or sess
                if fresh_sess.get("state") in ("QUEUED", "RUNNING"):
                    done_n = int(fresh_sess.get("completed_evaluations") or 0)
                    term_st = "PARTIAL" if done_n > 0 else "FAILED"
                    reason = (
                        f"Engine B research worker (PID {fresh_sess.get('worker_pid')}) exited unexpectedly "
                        f"after {done_n}/{fresh_sess.get('planned_evaluations')} completed evaluations."
                    )
                    finalize_research_session(
                        storage=self.storage,
                        session_store=sess_store,
                        session=fresh_sess,
                        terminal_state=term_st,
                        outcome_note=reason,
                        admit_eligible_memory=(done_n > 0),
                    )
                    self._cancel_session_queue_jobs(str(fresh_sess["session_id"]), reason="worker_exited_unexpectedly")
                    if fresh_sess.get("grant_id"):
                        try:
                            ExternalGrantStore(self.storage).revoke_grant(
                                str(fresh_sess["grant_id"]),
                                reason="hybrid_worker_exited_unexpectedly",
                                terminal_status="revoked",
                            )
                        except Exception:
                            pass
                    sess = sess_store.load_session(str(fresh_sess["session_id"])) or fresh_sess
                    mutated = True

            # Check if active deadline elapsed without Engine B finalizing (e.g. unit test without spawned worker)
            if sess.get("state") in ("QUEUED", "RUNNING") and sess.get("started_at_utc"):
                try:
                    started = datetime.fromisoformat(str(sess["started_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                    paused_sec = float(sess.get("accumulated_paused_seconds") or 0.0)
                    elapsed = max(0.0, (now - started).total_seconds() - paused_sec)
                    target_sec = float(sess.get("target_duration_seconds") or 900.0)
                    if elapsed >= target_sec:
                        done_n = int(sess.get("completed_evaluations") or 0)
                        term_st = "PARTIAL" if done_n > 0 else "FAILED"
                        note = (
                            f"Maximum session duration ({sess.get('target_duration_minutes')}m) reached with "
                            f"{done_n}/{sess.get('planned_evaluations')} completed evaluations."
                            if done_n > 0
                            else f"Maximum session duration ({sess.get('target_duration_minutes')}m) elapsed with ZERO genuine evaluations completed."
                        )
                        finalize_research_session(
                            storage=self.storage,
                            session_store=sess_store,
                            session=sess,
                            terminal_state=term_st,
                            outcome_note=note,
                            admit_eligible_memory=(done_n > 0),
                        )
                        self._cancel_session_queue_jobs(str(sess["session_id"]), reason="session_deadline_expired")
                        sess = sess_store.load_session(str(sess["session_id"])) or sess
                        mutated = True
                except Exception:
                    pass

            # Mirror authoritative persisted fields from session.json into ai_research control state
            res.update(
                {
                    "session_id": sess.get("session_id"),
                    "state": sess.get("state", "OFF"),
                    "objective": sess.get("objective"),
                    "preset": sess.get("preset", res.get("preset", "standard")),
                    "target_duration_minutes": int(sess.get("target_duration_minutes") or 15),
                    "target_duration_seconds": int(sess.get("target_duration_seconds") or 900),
                    "provider": sess.get("provider", "local_deterministic"),
                    "model": sess.get("model"),
                    "research_mode": sess.get("research_mode", "local_deterministic"),
                    "grant_id": sess.get("grant_id"),
                    "stages": list(sess.get("stages") or []),
                    "agent_summaries": list(sess.get("agent_summaries") or []),
                    "requests_consumed": int(sess.get("requests_consumed") or 0),
                    "max_requests": int(sess.get("max_requests") or 0),
                    "confirmed_tokens": int(sess.get("confirmed_tokens") or 0),
                    "unresolved_tokens": int(sess.get("unresolved_tokens") or 0),
                    "max_tokens": int(sess.get("max_tokens") or 0),
                    "current_strategy_family": sess.get("current_strategy_family"),
                    "failure_classification": sess.get("failure_classification"),
                    "historical_period": sess.get("historical_period") or res.get("historical_period"),
                    "strategy_scope": sess.get("strategy_scope") or res.get("strategy_scope"),
                    "permitted_evidence": sess.get("permitted_evidence") or res.get("permitted_evidence"),
                    "started_at_utc": sess.get("started_at_utc"),
                    "paused_at_utc": sess.get("paused_at_utc"),
                    "accumulated_paused_seconds": float(sess.get("accumulated_paused_seconds") or 0.0),
                    "deadline_utc": sess.get("deadline_utc"),
                    "ended_at_utc": sess.get("ended_at_utc"),
                    "current_stage": sess.get("current_stage") or sess.get("state", "IDLE"),
                    "current_strategy": sess.get("current_strategy"),
                    "current_candidate_id": sess.get("current_candidate_id"),
                    "completed_evaluations": int(sess.get("completed_evaluations") or 0),
                    "planned_evaluations": int(sess.get("planned_evaluations") or 0),
                    "completed_backtests": int(sess.get("completed_backtests") or 0),
                    "qualified_count": int(sess.get("qualified_count") or 0),
                    "rejected_count": int(sess.get("rejected_count") or 0),
                    "inconclusive_count": int(sess.get("inconclusive_count") or 0),
                    "worker_pid": eb_info["pid"] if eb_alive else sess.get("worker_pid"),
                    "worker_alive": eb_alive,
                    "worker_heartbeat_utc": eb_info["heartbeat_utc"] or sess.get("worker_heartbeat_utc"),
                    "worker_error": sess.get("failure_reason"),
                    "spawned_worker": bool(sess.get("spawned_worker")),
                    "latest_activity": sess.get("latest_activity"),
                    "latest_discovery": sess.get("latest_discovery"),
                    "current_blocker": sess.get("failure_reason") or sess.get("current_blocker"),
                    "report_available": bool(sess.get("report_available")),
                    "report_path": sess.get("report_path"),
                    "memory_admissions_count": int(sess.get("memory_admissions_count") or 0),
                    "memory_rejections_count": int(sess.get("memory_rejections_count") or 0),
                    "outcome_summary": sess.get("outcome_summary"),
                    "scientific_thresholds_preserved": True,
                }
            )
            mutated = True

        # Always keep history synced from persisted ResearchSessionStore summaries
        persisted_history = sess_store.list_session_summaries(limit=25)
        if persisted_history:
            res["history"] = [
                {
                    "session_id": h.get("session_id"),
                    "objective": h.get("objective"),
                    "preset": h.get("preset"),
                    "target_duration_minutes": h.get("target_duration_minutes"),
                    "provider": h.get("provider"),
                    "status": str(h.get("state") or "unknown").lower(),
                    "completed_evaluations": int(h.get("completed_evaluations") or 0),
                    "planned_evaluations": int(h.get("planned_evaluations") or 0),
                    "completed_backtests": int(h.get("completed_backtests") or 0),
                    "qualified_count": int(h.get("qualified_count") or 0),
                    "rejected_count": int(h.get("rejected_count") or 0),
                    "inconclusive_count": int(h.get("inconclusive_count") or 0),
                    "report_available": bool(h.get("report_available")),
                    "outcome_summary": h.get("outcome_summary"),
                    "ended_at_utc": h.get("ended_at_utc") or h.get("updated_at_utc"),
                }
                for h in reversed(persisted_history)
            ]

        res["worker_alive"] = eb_alive
        if eb_alive and eb_info["pid"]:
            res["worker_pid"] = eb_info["pid"]
            res["worker_heartbeat_utc"] = eb_info["heartbeat_utc"]

        if mutated:
            self._save(state)
        return state

    def _cancel_session_queue_jobs(self, session_id: str, *, reason: str) -> int:
        """Cancel any remaining non-terminal worker_queue jobs tied to a session & disable worker if idle."""
        worker = BackgroundResearchWorker(self.storage)
        cancelled = 0
        try:
            for job in worker.load_queue():
                if job.session_id == session_id and job.status in ("queued", "validating", "paused", "recoverable"):
                    try:
                        worker.cancel_job(job.job_id)
                        cancelled += 1
                    except Exception:
                        pass
            remaining = [j for j in worker.load_queue() if j.status in ("queued", "validating", "running")]
            if not remaining:
                ws = worker.load_state()
                ws.enabled = False
                ws.status = "stopped"
                ws.current_job_id = None
                worker.save_state(ws)
        except Exception:
            pass
        return cancelled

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

        live_eb = self._inspect_engine_b_worker()
        eb_target_pid = live_eb.get("pid") if live_eb.get("alive") else workers.get("engine_b_pid")
        eb_stopped = _terminate_pid_tree(eb_target_pid)
        if workers.get("engine_b_pid") and workers.get("engine_b_pid") != eb_target_pid:
            eb_stopped = _terminate_pid_tree(workers.get("engine_b_pid")) or eb_stopped

        stopped_pids: dict[str, bool] = {
            "engine_a_stopped": _terminate_pid_tree(workers.get("engine_a_pid")),
            "engine_b_stopped": eb_stopped,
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
    # 9.3 AI RESEARCH (V2.1.2 GENUINE ENGINE B DISPATCH & FULL LIFECYCLE)
    # ------------------------------------------------------------------
    def ai_research_control(
        self,
        action: str,
        *,
        objective: str | None = None,
        preset: str = "standard",
        custom_minutes: int | None = None,
        provider: str = "local_deterministic",
        model: str | None = None,
        confirm_token: str | None = None,
        confirmed_operator_authorization: bool = False,
        historical_period: str | None = None,
        strategy_scope: str | None = None,
        completed_evaluations_delta: int = 0,
        latest_discovery: str | None = None,
        now_utc: datetime | None = None,
        spawn_worker: bool = True,
        worker_spawn_fn: Callable[[list[str], dict[str, str], Path], Any] | None = None,
    ) -> dict[str, Any]:
        """Start, prepare_hybrid, pause, resume, stop, or inspect genuine bounded AI Research sessions."""
        act = action.strip().lower()
        if act not in ("start", "prepare_hybrid", "pause", "resume", "stop", "status"):
            return {"ok": False, "error": "invalid_action", "message": f"Unsupported AI Research action: {action}"}

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_iso = now.isoformat()
        state = self._reconcile_live_state(self.load(), now_utc=now)
        res = state["ai_research"]
        eb_store = EngineBControlStore(self.storage)
        sess_store = ResearchSessionStore(self.storage)

        if act == "status":
            return {
                "ok": True,
                "control": "ai_research",
                **self._decorate_research_timing(res, now),
                "hybrid_readiness": build_hybrid_readiness_catalog(self.storage, now_utc=now),
            }

        if act == "prepare_hybrid":
            hyb_auth = HybridAuthorizationStore(self.storage)
            prep = hyb_auth.prepare_authorization(
                provider=provider,
                model=model or DEFAULT_HYBRID_MODEL,
                objective=objective or "",
                historical_period=historical_period,
                strategy_scope=strategy_scope,
                now_utc=now,
            )
            self._audit(
                "ai_research",
                "prepare_hybrid",
                "prepared" if prep.get("ok") else str(prep.get("code") or "rejected"),
                {"model": model or DEFAULT_HYBRID_MODEL, "provider": provider},
            )
            return prep

        if act == "start":
            # 1. Duplicate session prevention (authoritative check across control state, session store & queue)
            active_sess = sess_store.get_active_session()
            if res.get("state") in ("QUEUED", "RUNNING", "PAUSED", "REVIEWING") or active_sess is not None:
                active_id = (active_sess or {}).get("session_id") or res.get("session_id")
                self._audit("ai_research", "start", "duplicate_rejected", {"active_session_id": active_id})
                return {
                    "ok": False,
                    "code": "duplicate_research_rejected",
                    "state": (active_sess or {}).get("state") or res["state"],
                    "session_id": active_id,
                    "message": "An AI Research session is already active or paused. Stop or resume it before starting another.",
                }

            # 2. Emergency stop fail-closed check
            estop_res = self.storage.read_json_safe(Path("checkpoints/gateway_emergency_stop.json"))
            if estop_res["ok"] and isinstance(estop_res["data"], dict) and estop_res["data"].get("emergency_stop_active"):
                return {
                    "ok": False,
                    "code": "emergency_stop_active",
                    "state": "EMERGENCY_STOP",
                    "message": "Emergency Stop is active. Clear Emergency Stop before starting research.",
                }

            # 3. Local workstation resource guard check
            res_health = LocalHardwareResourceGuard(data_root=self.storage.root).evaluate()
            if res_health.get("pause_engine_b_recommended"):
                reasons = "; ".join(res_health.get("engine_b_pause_reasons") or ["Insufficient local RAM/disk headroom"])
                self._audit("ai_research", "start", "blocked_resource_limits", {"reasons": reasons})
                return {
                    "ok": False,
                    "code": "resource_limits_exceeded",
                    "state": "FAILED",
                    "message": f"Cannot start research due to local workstation resource limits: {reasons}",
                }

            # 4. Provider validation (Local Deterministic default; NVIDIA strictly gated)
            prov = (provider or "local_deterministic").strip().lower()
            if prov not in ("local_deterministic", "nvidia_nim"):
                return {"ok": False, "code": "invalid_provider", "message": "Research provider must be local_deterministic or nvidia_nim."}

            if prov == "nvidia_nim":
                # Section 18: Server-enforced two-step operator authorization (independent of frontend!)
                hyb_auth = HybridAuthorizationStore(self.storage)
                consumed = hyb_auth.consume_authorization(
                    confirm_token=confirm_token,
                    confirmed_operator_authorization=bool(confirmed_operator_authorization),
                    provider=prov,
                    model=model,
                    objective=objective or "",
                    historical_period=historical_period,
                    strategy_scope=strategy_scope,
                    now_utc=now,
                )
                if not consumed.get("ok"):
                    code = str(consumed.get("code") or "EXTERNAL_APPROVAL_REQUIRED")
                    self._audit("ai_research", "start", f"blocked_hybrid:{code}", {"provider": prov, "model": model})
                    return {
                        "ok": False,
                        "code": code,
                        "plain_status": translate_status("EXTERNAL_APPROVAL_REQUIRED"),
                        "message": str(
                            consumed.get("message")
                            or "NVIDIA Hybrid Research requires verified model workflow completion and explicit two-step operator confirmation."
                        ),
                    }

                hyb_sid = str(consumed["session_id"])
                hyb_jid = str(consumed["job_id"])
                hyb_gid = str(consumed["grant_id"])
                hyb_aid = str(consumed["authorization_id"])
                hyb_model = str(consumed["model"])
                hyb_obj = str(consumed["objective"])
                hyb_period = str(consumed["historical_period"])
                hyb_scope = str(consumed["strategy_scope"])

                initial_stages = _init_stage_list()
                hyb_session_rec = {
                    "schema_version": "v2.2.0-hybrid-session-v1",
                    "session_id": hyb_sid,
                    "job_id": hyb_jid,
                    "authorization_id": hyb_aid,
                    "grant_id": hyb_gid,
                    "config_fingerprint": consumed["config_fingerprint"],
                    "objective": hyb_obj,
                    "preset": "standard",
                    "target_duration_minutes": int(HYBRID_GRANT_TTL_SECONDS // 60),
                    "target_duration_seconds": HYBRID_GRANT_TTL_SECONDS,
                    "provider": "nvidia_nim",
                    "model": hyb_model,
                    "research_mode": "nvidia_hybrid",
                    "historical_period": hyb_period,
                    "strategy_scope": hyb_scope,
                    "permitted_evidence": f"Training & validation partitions only (< {SEALED_HOLDOUT_CUTOFF_UTC}; sealed holdout locked)",
                    "state": "QUEUED",
                    "current_stage": "PREPARING_EVIDENCE",
                    "stages": initial_stages,
                    "agent_summaries": [],
                    "current_strategy": None,
                    "current_strategy_family": None,
                    "started_at_utc": now_iso,
                    "paused_at_utc": None,
                    "accumulated_paused_seconds": 0.0,
                    "deadline_utc": (now + timedelta(seconds=HYBRID_GRANT_TTL_SECONDS)).isoformat(),
                    "ended_at_utc": None,
                    "planned_evaluations": 1,
                    "completed_evaluations": 0,
                    "completed_backtests": 0,
                    "qualified_count": 0,
                    "rejected_count": 0,
                    "inconclusive_count": 0,
                    "memory_admissions_count": 0,
                    "memory_rejections_count": 0,
                    "requests_consumed": 0,
                    "max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
                    "confirmed_tokens": 0,
                    "unresolved_tokens": 0,
                    "max_tokens": HYBRID_MAX_TOKENS,
                    "worker_pid": None,
                    "launcher_pid": None,
                    "worker_heartbeat_utc": None,
                    "spawned_worker": bool(spawn_worker),
                    "latest_activity": f"Authorized {hyb_model} (grant {hyb_gid}); launching isolated hybrid worker.",
                    "latest_discovery": None,
                    "failure_classification": None,
                    "failure_reason": None,
                    "current_blocker": None,
                    "report_available": False,
                    "report_path": None,
                    "report_markdown_path": None,
                    "outcome_summary": None,
                    "scientific_thresholds_preserved": True,
                    "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
                }
                sess_store.save_session(hyb_session_rec)

                worker_pid = None
                worker_hb = None
                if spawn_worker:
                    w_launch = self._spawn_hybrid_session_worker(
                        session_id=hyb_sid,
                        grant_id=hyb_gid,
                        model=hyb_model,
                        authorization_id=hyb_aid,
                        worker_spawn_fn=worker_spawn_fn,
                    )
                    if not w_launch["ok"]:
                        err_msg = str(w_launch.get("error") or "Hybrid Engine B worker failed to start.")
                        ExternalGrantStore(self.storage).revoke_grant(
                            hyb_gid,
                            reason="hybrid_worker_startup_failed",
                            terminal_status="revoked",
                        )
                        fresh_fail = sess_store.load_session(hyb_sid) or hyb_session_rec
                        fresh_fail["state"] = "FAILED"
                        fresh_fail["current_stage"] = "FAILED"
                        fresh_fail["ended_at_utc"] = datetime.now(timezone.utc).isoformat()
                        fresh_fail["failure_classification"] = "local_worker_failure"
                        fresh_fail["failure_reason"] = err_msg
                        fresh_fail["current_blocker"] = err_msg
                        fresh_fail["outcome_summary"] = f"FAILED: {err_msg}"
                        sess_store.save_session(fresh_fail)
                        state = self._reconcile_live_state(state, now_utc=now)
                        self._audit("ai_research", "start", "hybrid_worker_startup_failed", {"session_id": hyb_sid, "error": err_msg})
                        return {
                            "ok": False,
                            "code": "worker_startup_failed",
                            "control": "ai_research",
                            "action": "start",
                            "session_id": hyb_sid,
                            "state": "FAILED",
                            "worker_error": err_msg,
                            "message": f"Hybrid research worker failed to start: {err_msg}",
                        }
                    worker_pid = w_launch["pid"]
                    worker_hb = w_launch["heartbeat_utc"]
                    hyb_session_rec = (
                        sess_store.patch_session_worker_metadata(
                            hyb_sid,
                            worker_pid=worker_pid,
                            launcher_pid=w_launch.get("launcher_pid"),
                            worker_heartbeat_utc=worker_hb,
                            latest_activity_if_queued=f"Isolated hybrid worker (PID {worker_pid}) active for {hyb_model}.",
                        )
                        or sess_store.load_session(hyb_sid)
                        or hyb_session_rec
                    )
                    state["power_ai"]["managed_workers"]["engine_b_pid"] = worker_pid

                res.update(
                    {
                        "state": hyb_session_rec["state"],
                        "session_id": hyb_sid,
                        "objective": hyb_obj,
                        "preset": "standard",
                        "target_duration_minutes": int(HYBRID_GRANT_TTL_SECONDS // 60),
                        "target_duration_seconds": HYBRID_GRANT_TTL_SECONDS,
                        "provider": "nvidia_nim",
                        "model": hyb_model,
                        "research_mode": "nvidia_hybrid",
                        "grant_id": hyb_gid,
                        "stages": hyb_session_rec.get("stages") or initial_stages,
                        "agent_summaries": hyb_session_rec.get("agent_summaries") or [],
                        "requests_consumed": int(hyb_session_rec.get("requests_consumed") or 0),
                        "max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
                        "confirmed_tokens": int(hyb_session_rec.get("confirmed_tokens") or 0),
                        "unresolved_tokens": int(hyb_session_rec.get("unresolved_tokens") or 0),
                        "max_tokens": HYBRID_MAX_TOKENS,
                        "started_at_utc": now_iso,
                        "deadline_utc": hyb_session_rec["deadline_utc"],
                        "current_stage": hyb_session_rec["current_stage"],
                        "completed_evaluations": int(hyb_session_rec.get("completed_evaluations") or 0),
                        "planned_evaluations": 1,
                        "completed_backtests": int(hyb_session_rec.get("completed_backtests") or 0),
                        "worker_pid": worker_pid,
                        "worker_alive": bool(worker_pid and _pid_is_alive(worker_pid)),
                        "worker_heartbeat_utc": worker_hb,
                        "worker_error": None,
                        "spawned_worker": bool(spawn_worker),
                        "latest_activity": hyb_session_rec["latest_activity"],
                        "report_available": bool(hyb_session_rec.get("report_available")),
                        "report_path": hyb_session_rec.get("report_path"),
                        "outcome_summary": hyb_session_rec.get("outcome_summary"),
                    }
                )
                state["ai_research"] = res
                self._save(state)
                self._audit(
                    "ai_research",
                    "start",
                    "hybrid_started",
                    {
                        "session_id": hyb_sid,
                        "job_id": hyb_jid,
                        "grant_id": hyb_gid,
                        "model": hyb_model,
                        "worker_pid": worker_pid,
                    },
                )
                return {
                    "ok": True,
                    "control": "ai_research",
                    "action": "start",
                    **self._decorate_research_timing(res, now),
                    "grant_id": hyb_gid,
                    "authorization_id": hyb_aid,
                    "model": hyb_model,
                    "message": (
                        f"Started authorized NVIDIA Hybrid Research ({hyb_model}, max 5 requests / 12,000 tokens, "
                        f"0 retries, research-only)."
                    ),
                }

            # 5. Duration preset validation (never weakens qualification thresholds!)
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

            # 6. Approved pre-exposure historical XAUUSD dataset verification (NO silent mock/synthetic substitution!)
            datasets = discover_approved_xauusd_datasets(self.storage, exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC)
            if not datasets:
                self._audit("ai_research", "start", "blocked_no_eligible_datasets", {"symbol": "XAUUSD"})
                return {
                    "ok": False,
                    "code": "no_eligible_xauusd_datasets",
                    "state": "FAILED",
                    "message": (
                        "No validated pre-exposure XAUUSD historical Parquet datasets (< 2026-09-28 UTC) were found in "
                        "market_data/processed/. Refusing to start a timer-only or synthetic research session."
                    ),
                }

            dur_sec = minutes * 60
            sid = f"res-{uuid.uuid4().hex[:10]}"
            raw_obj = (
                "Evaluate deterministic XAUUSD strategies under execution-aware cost stress"
                if objective is None or not str(objective).strip()
                else str(objective)
            )
            clean_obj = raw_obj.replace("\r\n", "\n").replace("\r", "\n").strip()
            if len(clean_obj) > MAX_RESEARCH_OBJECTIVE_CHARS:
                return {
                    "ok": False,
                    "code": "objective_too_long",
                    "max_length": MAX_RESEARCH_OBJECTIVE_CHARS,
                    "provided_length": len(clean_obj),
                    "message": (
                        f"Research objective exceeds the {MAX_RESEARCH_OBJECTIVE_CHARS:,}-character limit "
                        f"({len(clean_obj):,} characters provided). Shorten it before starting the session."
                    ),
                }
            desired_evals = planned_evaluations_for_preset(preset_key, minutes)
            candidates, prior_ctx = build_prioritized_candidate_plan(
                storage=self.storage,
                available_datasets=datasets,
                planned_count=desired_evals,
                strategy_scope=strategy_scope,
                objective=clean_obj,
            )
            if not candidates:
                dup_prev = int((prior_ctx.get("duplicates_prevented") or {}).get("count") or 0)
                avoided_n = len(prior_ctx.get("avoided_patterns") or [])
                self._audit(
                    "ai_research",
                    "start",
                    "no_new_hypotheses_remaining",
                    {"duplicates_prevented": dup_prev, "avoided_patterns": avoided_n},
                )
                return {
                    "ok": False,
                    "code": "no_new_hypotheses_remaining",
                    "state": "COMPLETED",
                    "duplicates_prevented": dup_prev,
                    "prior_evidence_context": prior_ctx,
                    "message": (
                        f"No scientifically justified unseen XAUUSD hypotheses remain within the current bounded exploration space "
                        f"({dup_prev} previously evaluated identical configuration(s) prevented from repeating; "
                        f"{avoided_n} persistently negative pattern(s) avoided). Refusing to repeat identical experiments."
                    ),
                }

            # 7. Freeze immutable experiment manifest before dispatching any job
            manifest = {
                "schema_version": "v2.1.3-research-manifest-v1",
                "session_id": sid,
                "objective": clean_obj,
                "instrument": "XAUUSD",
                "preset": preset_key,
                "target_duration_minutes": minutes,
                "target_duration_seconds": dur_sec,
                "provider": prov,
                "evaluation_protocol": PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                "exclusive_holdout_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
                "holdout_locked": True,
                "datasets_used": datasets,
                "prior_evidence_context": prior_ctx,
                "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
                "candidates": candidates,
                "created_at_utc": now_iso,
            }
            manifest_fp = hashlib.sha256(json.dumps(manifest, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:24]
            manifest["manifest_fingerprint"] = manifest_fp
            self.storage.atomic_write_json(sess_store.manifest_file_rel(sid), manifest, overwrite=True)

            # 8. Enqueue genuine bounded research jobs into checkpoints/worker_queue.json & enable local worker state
            worker = BackgroundResearchWorker(self.storage)
            w_state = worker.load_state()
            w_state.max_queue_depth = max(int(w_state.max_queue_depth), len(candidates) + 10)
            w_state.max_experiments_per_session = max(int(w_state.max_experiments_per_session), len(candidates))
            w_state.session_completed_count = 0
            w_state.enabled = True
            w_state.status = "running"
            w_state.allow_external_provider = False
            w_state.shutdown_requested = False
            worker.save_state(w_state)

            enqueued_job_ids: list[str] = []
            for idx, cand in enumerate(candidates):
                try:
                    qjob = worker.enqueue(
                        dataset_path=cand["dataset_path"],
                        symbol=cand["symbol"],
                        timeframe=cand["timeframe"],
                        experiment_name=f"{sid}:{cand['strategy_name']}:{cand['timeframe']}",
                        strategy_override=cand["strategy_name"],
                        pinned_params=cand["params"],
                        requested_provider="local_deterministic",
                        initial_equity=10000.0,
                        fixed_lots=0.01,
                        random_seed=42 + idx,
                        max_rounds=1,
                        deadline_seconds=float(min(dur_sec, 660)),
                        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                        end_utc=SEALED_HOLDOUT_CUTOFF_UTC,
                        unlock_final_holdout=False,
                        risk_config=cand["risk"],
                        dataset_id=cand["dataset_filename"],
                        dataset_sha256=cand["dataset_sha256"],
                        reconsideration_reason=f"v212_dashboard_session:{sid}",
                        session_id=sid,
                        candidate_id=cand["candidate_id"],
                        fail_on_holdout_exposure_overlap=False,
                    )
                    cand["job_id"] = qjob.job_id
                    enqueued_job_ids.append(qjob.job_id)
                except Exception as exc:
                    # Roll back any partially enqueued jobs if queue admission fails
                    self._cancel_session_queue_jobs(sid, reason="enqueue_rollback")
                    return {
                        "ok": False,
                        "code": "research_queue_enqueue_failed",
                        "state": "FAILED",
                        "message": f"Failed to enqueue bounded research job for {cand['strategy_name']} ({cand['timeframe']}): {exc}",
                    }

            # 9. Persist durable session record BEFORE starting worker
            session_record = {
                "schema_version": "v2.1.3-research-session-v1",
                "session_id": sid,
                "manifest_fingerprint": manifest_fp,
                "manifest_path": sess_store.manifest_file_rel(sid).as_posix(),
                "objective": clean_obj,
                "preset": preset_key,
                "target_duration_minutes": minutes,
                "target_duration_seconds": dur_sec,
                "provider": prov,
                "historical_period": (historical_period or f"XAUUSD pre-exposure training/validation (< {SEALED_HOLDOUT_CUTOFF_UTC})").strip()[:120],
                "strategy_scope": (strategy_scope or "XAUUSD approved deterministic primitives & baselines").strip()[:120],
                "permitted_evidence": "Training & validation partitions only (sealed holdout permanently locked)",
                "datasets_used": datasets,
                "prior_evidence_context": prior_ctx,
                "state": "QUEUED",
                "current_stage": "MANIFEST_REGISTERED",
                "current_strategy": None,
                "current_candidate_id": None,
                "started_at_utc": now_iso,
                "paused_at_utc": None,
                "accumulated_paused_seconds": 0.0,
                "deadline_utc": (now + timedelta(seconds=dur_sec)).isoformat(),
                "ended_at_utc": None,
                "planned_evaluations": len(candidates),
                "completed_evaluations": 0,
                "completed_backtests": 0,
                "qualified_count": 0,
                "rejected_count": 0,
                "inconclusive_count": 0,
                "memory_admissions_count": 0,
                "memory_rejections_count": 0,
                "enqueued_job_ids": enqueued_job_ids,
                "candidates": candidates,
                "worker_pid": None,
                "launcher_pid": None,
                "worker_heartbeat_utc": None,
                "spawned_worker": bool(spawn_worker),
                "latest_activity": f"Manifest frozen ({len(candidates)} adaptive XAUUSD candidates enqueued); starting verified Engine B worker.",
                "latest_discovery": None,
                "failure_reason": None,
                "current_blocker": None,
                "report_available": False,
                "report_path": None,
                "report_markdown_path": None,
                "outcome_summary": None,
                "scientific_thresholds_preserved": True,
                "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
            }
            sess_store.save_session(session_record)
            eb_store.resume(reason=f"v213_research_start:{sid}")
            first_obj_line = next((ln.strip() for ln in clean_obj.splitlines() if ln.strip()), clean_obj)[:180]
            eb_store.set_state(
                EngineBWorkloadState.QUEUED,
                task_id=sid,
                summary=first_obj_line,
                research_phase=ResearchOrchestrationPhase.MANIFEST_REGISTRATION,
            )

            # 10. Start or reuse exactly ONE verified Engine B worker (fail-closed if startup fails!)
            # V2.1.3 CRITICAL FIX: NEVER overwrite session.json with stale in-memory `session_record`
            # after Engine B launches! Always patch ONLY worker metadata atomically on the latest on-disk state.
            worker_pid = None
            worker_hb = None
            if spawn_worker:
                w_launch = self._ensure_engine_b_worker(session_id=sid, worker_spawn_fn=worker_spawn_fn)
                if not w_launch["ok"]:
                    err_msg = str(w_launch.get("error") or "Engine B worker failed to start.")
                    fresh_fail = sess_store.load_session(sid) or session_record
                    fresh_fail["state"] = "FAILED"
                    fresh_fail["current_stage"] = "FAILED"
                    fresh_fail["ended_at_utc"] = datetime.now(timezone.utc).isoformat()
                    fresh_fail["failure_reason"] = err_msg
                    fresh_fail["current_blocker"] = err_msg
                    fresh_fail["latest_activity"] = f"Worker startup failed: {err_msg}"
                    fresh_fail["outcome_summary"] = f"FAILED: {err_msg}"
                    sess_store.save_session(fresh_fail)
                    self._cancel_session_queue_jobs(sid, reason="worker_startup_failed")
                    eb_store.set_state(EngineBWorkloadState.FAILED, task_id=sid, failure_reason=err_msg)
                    state = self._reconcile_live_state(state, now_utc=now)
                    self._audit("ai_research", "start", "worker_startup_failed", {"session_id": sid, "error": err_msg})
                    return {
                        "ok": False,
                        "code": "worker_startup_failed",
                        "control": "ai_research",
                        "action": "start",
                        "session_id": sid,
                        "state": "FAILED",
                        "worker_error": err_msg,
                        "message": f"Research session failed to start because Engine B worker could not be verified: {err_msg}",
                    }
                worker_pid = w_launch["pid"]
                worker_hb = w_launch["heartbeat_utc"]
                launcher_pid = w_launch.get("launcher_pid")
                session_record = (
                    sess_store.patch_session_worker_metadata(
                        sid,
                        worker_pid=worker_pid,
                        launcher_pid=launcher_pid,
                        worker_heartbeat_utc=worker_hb,
                        latest_activity_if_queued=(
                            f"Verified Engine B worker (PID {worker_pid}) active; executing {len(candidates)} queued XAUUSD evaluations."
                        ),
                    )
                    or sess_store.load_session(sid)
                    or session_record
                )
                state["power_ai"]["managed_workers"]["engine_b_pid"] = worker_pid

            # Sync control view immediately from authoritative latest session record (never stale!)
            res.update(
                {
                    "state": session_record["state"],
                    "session_id": sid,
                    "objective": clean_obj,
                    "preset": preset_key,
                    "target_duration_minutes": minutes,
                    "target_duration_seconds": dur_sec,
                    "provider": prov,
                    "historical_period": session_record["historical_period"],
                    "strategy_scope": session_record["strategy_scope"],
                    "permitted_evidence": session_record["permitted_evidence"],
                    "started_at_utc": now_iso,
                    "paused_at_utc": session_record.get("paused_at_utc"),
                    "accumulated_paused_seconds": float(session_record.get("accumulated_paused_seconds") or 0.0),
                    "deadline_utc": session_record["deadline_utc"],
                    "current_stage": session_record["current_stage"],
                    "current_strategy": session_record.get("current_strategy"),
                    "completed_evaluations": int(session_record.get("completed_evaluations") or 0),
                    "planned_evaluations": len(candidates),
                    "completed_backtests": int(session_record.get("completed_backtests") or 0),
                    "qualified_count": int(session_record.get("qualified_count") or 0),
                    "rejected_count": int(session_record.get("rejected_count") or 0),
                    "inconclusive_count": int(session_record.get("inconclusive_count") or 0),
                    "worker_pid": worker_pid,
                    "worker_alive": bool(worker_pid and _pid_is_alive(worker_pid)),
                    "worker_heartbeat_utc": worker_hb,
                    "worker_error": None,
                    "spawned_worker": bool(spawn_worker),
                    "latest_activity": session_record["latest_activity"],
                    "latest_discovery": session_record.get("latest_discovery"),
                    "current_blocker": session_record.get("current_blocker"),
                    "report_available": bool(session_record.get("report_available")),
                    "report_path": session_record.get("report_path"),
                    "outcome_summary": session_record.get("outcome_summary"),
                    "scientific_thresholds_preserved": True,
                    "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
                }
            )
            state["ai_research"] = res
            self._save(state)
            self._audit(
                "ai_research",
                "start",
                "queued_for_engine_b",
                {
                    "session_id": sid,
                    "preset": preset_key,
                    "minutes": minutes,
                    "provider": prov,
                    "planned_evaluations": len(candidates),
                    "enqueued_jobs": len(enqueued_job_ids),
                    "worker_pid": worker_pid,
                },
            )
            return {
                "ok": True,
                "control": "ai_research",
                "action": "start",
                **self._decorate_research_timing(res, now),
                "enqueued_jobs": len(enqueued_job_ids),
                "datasets_verified": sorted(datasets.keys()),
                "manifest_fingerprint": manifest_fp,
                "message": (
                    f"Started {preset_key.title()} ({minutes} min max) local deterministic XAUUSD research session "
                    f"with {len(candidates)} queued historical evaluations. Scientific qualification thresholds remain unchanged."
                ),
            }

        if act == "pause":
            sess = sess_store.get_active_session() or (sess_store.load_session(str(res.get("session_id"))) if res.get("session_id") else None)
            if not sess or sess.get("state") not in ("QUEUED", "RUNNING"):
                return {"ok": False, "code": "not_running", "state": res.get("state"), "message": "No active research session to pause."}
            sess["state"] = "PAUSED"
            sess["current_stage"] = "PAUSED"
            sess["paused_at_utc"] = now_iso
            sess["latest_activity"] = "Paused by operator; completed evaluations and checkpoints preserved."
            sess_store.save_session(sess)
            eb_store.pause("operator_research_pause")
            state = self._reconcile_live_state(state, now_utc=now)
            self._audit("ai_research", "pause", "paused", {"session_id": sess.get("session_id")})
            return {
                "ok": True,
                "control": "ai_research",
                "action": "pause",
                **self._decorate_research_timing(state["ai_research"], now),
                "message": "AI Research paused cleanly. Completed evaluations and checkpoints are preserved.",
            }

        if act == "resume":
            sess = sess_store.get_active_session() or (sess_store.load_session(str(res.get("session_id"))) if res.get("session_id") else None)
            if not sess or sess.get("state") != "PAUSED":
                return {"ok": False, "code": "not_paused", "state": res.get("state"), "message": "No paused research session to resume."}
            paused_at = sess.get("paused_at_utc")
            if paused_at:
                try:
                    dt_p = datetime.fromisoformat(str(paused_at).replace("Z", "+00:00")).astimezone(timezone.utc)
                    sess["accumulated_paused_seconds"] = round(
                        float(sess.get("accumulated_paused_seconds") or 0.0) + max(0.0, (now - dt_p).total_seconds()),
                        3,
                    )
                except Exception:
                    pass
            sess["paused_at_utc"] = None
            sess["state"] = "RUNNING"
            sess["current_stage"] = "RESUMING"
            sess["latest_activity"] = "Resumed by operator; continuing queued XAUUSD evaluations."
            sess_store.save_session(sess)
            if spawn_worker and bool(sess.get("spawned_worker")):
                w_launch = self._ensure_engine_b_worker(session_id=str(sess["session_id"]), worker_spawn_fn=worker_spawn_fn)
                if not w_launch["ok"]:
                    err_msg = str(w_launch.get("error") or "Engine B worker failed to restart on resume.")
                    fresh_fail = sess_store.load_session(str(sess["session_id"])) or sess
                    fresh_fail["state"] = "FAILED"
                    fresh_fail["failure_reason"] = err_msg
                    sess_store.save_session(fresh_fail)
                    state = self._reconcile_live_state(state, now_utc=now)
                    return {"ok": False, "code": "worker_startup_failed", "state": "FAILED", "message": err_msg}
                sess_store.patch_session_worker_metadata(
                    str(sess["session_id"]),
                    worker_pid=w_launch["pid"],
                    launcher_pid=w_launch.get("launcher_pid"),
                    worker_heartbeat_utc=w_launch["heartbeat_utc"],
                )
            eb_store.resume("operator_research_resume")
            eb_store.set_state(EngineBWorkloadState.QUEUED, task_id=str(sess["session_id"]))
            state = self._reconcile_live_state(state, now_utc=now)
            self._audit("ai_research", "resume", "running", {"session_id": sess.get("session_id")})
            return {
                "ok": True,
                "control": "ai_research",
                "action": "resume",
                **self._decorate_research_timing(state["ai_research"], now),
                "message": "AI Research resumed cleanly.",
            }

        # STOP / CANCEL action: cleanly cancel queued jobs and finalize any completed work into a report
        sess = sess_store.get_active_session() or (sess_store.load_session(str(res.get("session_id"))) if res.get("session_id") else None)
        prev_sid = (sess or {}).get("session_id") or res.get("session_id")
        if sess is not None and sess.get("state") in ("QUEUED", "RUNNING", "PAUSED", "REVIEWING"):
            self._cancel_session_queue_jobs(str(sess["session_id"]), reason="stopped_by_operator")
            if sess.get("grant_id"):
                try:
                    ExternalGrantStore(self.storage).revoke_grant(
                        str(sess["grant_id"]),
                        reason="cancelled_by_operator",
                        terminal_status="revoked",
                    )
                except Exception:
                    pass
            done_n = int(sess.get("completed_evaluations") or 0)
            if done_n > 0:
                finalize_research_session(
                    storage=self.storage,
                    session_store=sess_store,
                    session=sess,
                    terminal_state="CANCELLED",
                    outcome_note=f"Cancelled by operator after {done_n}/{sess.get('planned_evaluations')} completed evaluations; partial report preserved.",
                    admit_eligible_memory=True,
                )
            else:
                sess["state"] = "CANCELLED"
                sess["current_stage"] = "CANCELLED"
                sess["ended_at_utc"] = now_iso
                sess["outcome_summary"] = "Cancelled by operator before any candidate evaluation completed."
                sess["latest_activity"] = sess["outcome_summary"]
                sess_store.save_session(sess)
        eb_store.pause("operator_research_stop")
        state = self._reconcile_live_state(state, now_utc=now)
        self._audit("ai_research", "stop", "cancelled", {"session_id": prev_sid})
        return {
            "ok": True,
            "control": "ai_research",
            "action": "stop",
            **self._decorate_research_timing(state["ai_research"], now),
            "message": "AI Research cancelled cleanly and any completed evaluations were preserved.",
        }

    def _decorate_research_timing(self, res: dict[str, Any], now: datetime) -> dict[str, Any]:
        out = dict(res)
        elapsed_sec = 0.0
        remaining_sec: float | None = None
        if res.get("started_at_utc"):
            try:
                started = datetime.fromisoformat(str(res["started_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                if res.get("state") in ("QUEUED", "RUNNING", "PAUSED", "REVIEWING"):
                    ref = now
                    if res.get("state") == "PAUSED" and res.get("paused_at_utc"):
                        ref = datetime.fromisoformat(str(res["paused_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                    elapsed_sec = round(max(0.0, (ref - started).total_seconds() - float(res.get("accumulated_paused_seconds") or 0.0)), 1)
                    remaining_sec = round(max(0.0, float(res.get("target_duration_seconds") or 900.0) - elapsed_sec), 1)
                elif res.get("ended_at_utc"):
                    ended = datetime.fromisoformat(str(res["ended_at_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                    elapsed_sec = round(max(0.0, (ended - started).total_seconds() - float(res.get("accumulated_paused_seconds") or 0.0)), 1)
                    remaining_sec = 0.0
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
            "hybrid_readiness": build_hybrid_readiness_catalog(self.storage, now_utc=now),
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
