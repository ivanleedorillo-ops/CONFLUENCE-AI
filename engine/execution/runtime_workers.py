"""Phase D — Independent Headless Runtime Processes for Engine A & Engine B.

Proves Engine A (Live Market & Execution Observation) and Engine B (Historical Research,
Post-Trade Review & Adaptive Memory) run as real, independent OS processes under the local
supervisor without requiring any open browser tab.

NON-NEGOTIABLE SAFETY INVARIANTS:
- Engine A defaults strictly to non-executing modes (`MT5_OBSERVATION` or `MT5_SHADOW`).
  It NEVER automatically activates `MT5_DEMO` or submits broker orders.
- Engine B processes ONLY authorized local deterministic historical research jobs and
  deterministic post-trade journal reviews unless an explicit external grant exists.
- Engine B NEVER mutates Engine A's frozen active strategy.
- Both processes persist durable checkpoints, check emergency stop on every tick, and shut
  down cleanly on stop signals or PC shutdown.
"""

from __future__ import annotations

import json
import os
import signal
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from agents.memory import ResearchMemoryEntry, ResearchMemoryStore
from agents.multiple_testing import TrialRegistryStore
from agents.post_trade_agents import run_deterministic_five_agent_post_trade_review
from agents.process_lock import WorkerLockManager
from agents.worker import BackgroundResearchWorker, QueuedResearchJob, assert_valid_job_transition
from engine.execution.account import AccountIdentityMonitor, AccountMarginMode, AccountTradeMode, MT5AccountSnapshot
from engine.execution.bridge_protocol import LocalBridgeFilesystem
from engine.execution.clock_normalizer import (
    EngineAClockMaintenanceManager,
    WinterClockPolicyAuthorizationStore,
    evaluate_winter_only_bounded_policy,
    load_fresh_windows_clock_evidence,
    validate_windows_clock_evidence,
)
from engine.execution.dual_engine import DualEngineCoordinator
from engine.execution.engine_a_supervisor import (
    EngineAIncidentLog,
    PassiveRecoveryEvidence,
    PassiveRecoveryTracker,
    compute_engine_a_lifecycle_snapshot,
)
from engine.execution.engine_b_runtime import (
    EngineBControlStore,
    EngineBPauseCategory,
    EngineBWorkloadState,
    ResearchJobCategory,
    ResearchOrchestrationPhase,
)
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import BrokerPositionState, PositionOwnershipRegistry
from engine.execution.isolation import EngineBStorageGuard
from engine.execution.journal import TradeJournalStore
from engine.execution.market_intelligence import analyze_multi_timeframe_xauusd
from engine.execution.modes import EngineALifecycleState, OperatingMode, OperatingModeMachine
from engine.execution.research_pipeline import (
    InterEngineEventPipeline,
    RejectedMemoryAdmissionLog,
    evaluate_post_trade_memory_eligibility,
)
from engine.execution.research_sessions import (
    ResearchSessionStore,
    evaluate_single_xauusd_candidate,
    finalize_research_session,
)
from engine.execution.resource_guard import LocalHardwareResourceGuard
from engine.storage import ResearchStorage


class EngineARuntimeLock(WorkerLockManager):
    LOCK_REL_PATH = Path("checkpoints/engine_a.lock")


class EngineBRuntimeLock(WorkerLockManager):
    LOCK_REL_PATH = Path("checkpoints/engine_b.lock")


class _StopFlag:
    def __init__(self) -> None:
        self.triggered = False

    def handle(self, *_args: Any) -> None:
        self.triggered = True


def _is_emergency_stopped(storage: ResearchStorage) -> bool:
    estop_res = storage.read_json_safe(Path("checkpoints/gateway_emergency_stop.json"))
    if estop_res["status"] != "missing":
        if not estop_res["ok"] or not isinstance(estop_res["data"], dict):
            return True
        if estop_res["data"].get("emergency_stop_active") is not False:
            return True
    stop_flag = storage.resolve_safe_path(Path("checkpoints/supervisor_stop.flag"))
    if stop_flag.is_file():
        return True
    return False


def _halt_execution_authority_on_storage_failure(
    *,
    storage: ResearchStorage,
    grants: DemoSessionGrantStore,
    mode_machine: OperatingModeMachine,
    incident_log: EngineAIncidentLog,
    exc: BaseException,
    stage: str,
) -> dict[str, Any]:
    """Fail-closed halt when a critical Engine A checkpoint cannot be persisted after bounded retries.

    Revokes any active demo grants, forces OperatingModeMachine fail-closed, attempts to
    persist durable emergency stop & sanitized incident evidence, and returns structured
    failure evidence so Engine A NEVER silently continues with uncertain durable state.
    """
    grants_revoked = 0
    grant_revoke_error: str | None = None
    try:
        grants_revoked = int(grants.revoke_all_active(f"critical_checkpoint_write_failure:{stage}"))
    except Exception as revoke_exc:
        grant_revoke_error = f"{type(revoke_exc).__name__}"

    mode_machine.fail_closed(reason=f"critical_checkpoint_write_failure:{stage}", actor="engine_a")

    emergency_stop_persisted = False
    try:
        storage.atomic_write_json(
            Path("checkpoints/gateway_emergency_stop.json"),
            {
                "emergency_stop_active": True,
                "reason": f"critical_checkpoint_write_failure:{stage}",
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            },
            overwrite=True,
        )
        emergency_stop_persisted = True
    except Exception:
        emergency_stop_persisted = False

    evidence: dict[str, Any] = {
        "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
        "stage": stage,
        "error_class": type(exc).__name__,
        "winerror": getattr(exc, "winerror", None),
        "errno": getattr(exc, "errno", None),
        "execution_authority_halted": True,
        "grants_revoked": grants_revoked,
        "grant_revoke_error": grant_revoke_error,
        "operating_mode_after_halt": mode_machine.current_mode.value,
        "emergency_stop_persisted": emergency_stop_persisted,
        "storage_reliability": storage.storage_telemetry_snapshot(),
    }
    try:
        incident_log.record(
            event_type="engine_a_critical_checkpoint_write_failure",
            severity="critical",
            lifecycle_to=EngineALifecycleState.EXECUTION_HALTED.value,
            operating_mode=mode_machine.current_mode.value,
            reason=f"critical_checkpoint_write_failure:{stage}:{type(exc).__name__}",
            details={
                "winerror": getattr(exc, "winerror", None),
                "grants_revoked": grants_revoked,
                "emergency_stop_persisted": emergency_stop_persisted,
            },
        )
    except Exception:
        pass
    return evidence


def run_engine_a_process(
    *,
    storage: ResearchStorage,
    mode: Literal["MT5_OBSERVATION", "MT5_SHADOW"] = "MT5_OBSERVATION",
    bridge_root: Path | None = None,
    fixture_path: Path | None = None,
    poll_interval_seconds: float = 0.5,
    max_ticks: int = 0,
    max_heartbeat_age_seconds: float = 15.0,
    conditional_controller: Any | None = None,
    conditional_frames_fn: Any | None = None,
    conditional_spec_fn: Any | None = None,
    enable_periodic_clock_maintenance: bool = True,
    clock_refresh_interval_seconds: float = 540.0,
    clock_refresh_fn: Any | None = None,
    utc_now_fn: Any | None = None,
    monotonic_fn: Any | None = None,
) -> dict[str, Any]:
    """Run Engine A as an independent headless local process (zero browser required)."""
    storage.ensure_structure()
    stop_flag = _StopFlag()
    try:
        signal.signal(signal.SIGTERM, stop_flag.handle)
        signal.signal(signal.SIGINT, stop_flag.handle)
    except ValueError:
        pass

    lock = EngineARuntimeLock(storage)
    lock.try_reclaim_dead_lock()
    token = lock.acquire(worker_id=f"engine-a-{os.getpid()}")

    grants = DemoSessionGrantStore(storage)
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    coord = DualEngineCoordinator(storage, grant_store=grants, ownership_registry=ownership, mode_machine=mode_machine)
    monitor = AccountIdentityMonitor()
    incident_log = EngineAIncidentLog(storage)
    recovery_tracker = PassiveRecoveryTracker(required_consecutive_heartbeats=3)
    resource_guard = LocalHardwareResourceGuard(data_root=storage.root)
    event_pipeline = InterEngineEventPipeline(storage)
    journal_store = TradeJournalStore(storage)

    # Mandatory non-executing startup reconciliation
    coord.startup_reconcile()
    op_mode = OperatingMode(mode)
    if op_mode.allows_broker_mutations:
        raise PermissionError("Engine A runtime process refuses auto-entering executing MT5_DEMO mode.")
    mode_machine.transition(op_mode, reason="engine_a_headless_startup", actor="engine_a")

    ticks_completed = 0
    interventions_detected_total = 0
    account_switches_detected = 0
    last_heartbeat_seq: int | None = None
    last_account_mode: str = "DISCONNECTED"
    last_mtf_alignment: str = "unavailable"
    stop_reason = "completed_max_ticks"
    clock_policy_store = WinterClockPolicyAuthorizationStore(storage.root)
    clock_maintainer: EngineAClockMaintenanceManager | None = None
    if enable_periodic_clock_maintenance and bridge_root is not None and conditional_controller is None:
        clock_maintainer = EngineAClockMaintenanceManager(
            data_root=storage.root,
            refresh_interval_seconds=clock_refresh_interval_seconds,
            evidence_ttl_seconds=900.0,
            max_ntp_offset_seconds=1.0,
            max_future_skew_seconds=2.0,
            capture_fn=clock_refresh_fn,
            utc_now_fn=utc_now_fn,
            monotonic_fn=monotonic_fn,
        )
    normalized_ticks_permitted = 0
    normalized_ticks_rejected = 0
    events_published_total = 0
    critical_storage_failure: dict[str, Any] | None = None

    try:
        while not stop_flag.triggered:
            if _is_emergency_stopped(storage):
                stop_reason = "emergency_stop_or_supervisor_stop"
                incident_log.record(
                    event_type="engine_a_emergency_stop",
                    severity="warning",
                    lifecycle_to=EngineALifecycleState.EXECUTION_HALTED.value,
                    operating_mode=mode_machine.current_mode.value,
                    reason=stop_reason,
                )
                coord.heartbeat(engine="engine_a", activity_label="emergency_stopped", extra={"pid": os.getpid()})
                break

            ticks_completed += 1
            res_health = resource_guard.evaluate()
            # Bounded periodic read-only W32Time/NTP maintenance BEFORE reading live EA heartbeat
            # so UTC clock and heartbeat are both fresh and never suffer a blocking-refresh timestamp race.
            maint_res: dict[str, Any] | None = None
            if clock_maintainer is not None:
                maint_res = clock_maintainer.maybe_refresh_and_load(policy_store=clock_policy_store)
                now_dt_tick = maint_res["now_utc"]
            else:
                now_dt_tick = (utc_now_fn() if utc_now_fn is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
            now_iso = now_dt_tick.isoformat()
            snap: MT5AccountSnapshot | None = None
            hb = None
            positions: list[BrokerPositionState] = []
            deals: list[dict[str, Any]] = []
            frames: dict[str, list[dict[str, Any]]] = {}

            if bridge_root is not None and Path(bridge_root).is_dir():
                fs = LocalBridgeFilesystem(bridge_root)
                try:
                    hb = fs.read_heartbeat(max_age_seconds=max_heartbeat_age_seconds)
                    if hb is not None:
                        last_heartbeat_seq = hb.heartbeat_seq
                        snap = MT5AccountSnapshot(
                            masked_login=hb.masked_login,
                            account_fingerprint=hb.account_fingerprint or ("0" * 64),
                            server=hb.broker_server or "unknown",
                            terminal_identity=hb.terminal_identity or "unknown",
                            trade_mode=AccountTradeMode(hb.account_trade_mode)
                            if hb.account_trade_mode in AccountTradeMode._value2member_map_
                            else AccountTradeMode.UNKNOWN,
                            margin_mode=AccountMarginMode(hb.account_margin_mode)
                            if hb.account_margin_mode in AccountMarginMode._value2member_map_
                            else AccountMarginMode.UNKNOWN,
                            currency=hb.currency if len(hb.currency) == 3 else "USD",
                            balance=hb.balance,
                            equity=hb.equity,
                            floating_pnl=hb.floating_pnl,
                            credit=hb.credit,
                            margin_used=hb.margin_used,
                            free_margin=hb.free_margin,
                            margin_level=hb.margin_level,
                            leverage=max(1, hb.leverage),
                            trade_allowed=hb.trade_allowed,
                            trade_expert_allowed=hb.expert_trade_allowed,
                            connected=hb.terminal_connected,
                            snapshot_utc=hb.heartbeat_utc,
                            monotonic_ns=time.monotonic_ns(),
                            source="mt5_ea_heartbeat",
                        )
                        positions = [BrokerPositionState(**p) for p in hb.open_positions]
                        deals = list(hb.recent_deals)
                        fs.drain_transaction_events()
                except Exception:
                    snap = None
            elif fixture_path is not None and Path(fixture_path).is_file():
                fx = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
                if fx.get("account"):
                    a = dict(fx["account"])
                    a["snapshot_utc"] = now_iso
                    a["monotonic_ns"] = time.monotonic_ns()
                    snap = MT5AccountSnapshot(**a)
                positions = [BrokerPositionState(**p) for p in fx.get("open_positions", [])]
                deals = list(fx.get("recent_deals", []))
                frames = fx.get("frames", {})

            if snap is not None:
                obs = monitor.observe(
                    snap,
                    on_revoke_grants=lambda r: grants.revoke_all_active(r),
                    on_force_read_only=lambda r, is_real: mode_machine.fail_closed(reason=r, real_account_detected=is_real),
                )
                last_account_mode = obs["trade_mode"]
                if obs["account_switched"]:
                    account_switches_detected += 1
                    incident_log.record(
                        event_type="engine_a_account_switch_detected",
                        severity="critical",
                        operating_mode=mode_machine.current_mode.value,
                        reason="mt5_account_identity_changed",
                    )
                if snap.is_authoritatively_demo and snap.connected:
                    recovery_tracker.lock_baseline_identity(
                        account_fingerprint=snap.account_fingerprint,
                        terminal_identity=snap.terminal_identity,
                    )
                elif bridge_root is not None and not snap.connected:
                    recovery_tracker.mark_disconnected(
                        reason="ea_heartbeat_terminal_disconnected",
                        mode_machine=mode_machine,
                        incident_log=incident_log,
                    )
            elif bridge_root is not None:
                recovery_tracker.mark_disconnected(
                    reason="ea_heartbeat_stale_or_missing",
                    mode_machine=mode_machine,
                    incident_log=incident_log,
                )

            reconcile = ownership.reconcile_broker_snapshot(broker_positions=positions, recent_closed_deals=deals)
            interventions_detected_total += len(reconcile["detected_interventions"])

            # Publish sanitized completed-trade events into durable one-way Engine A -> Engine B queue
            for je in journal_store.list_latest_entries():
                if je.status == "closed" and je.after_exit is not None:
                    pub = event_pipeline.publish_completed_trade(je)
                    if pub.get("published"):
                        events_published_total += 1

            if frames:
                mtf = analyze_multi_timeframe_xauusd(frames)
                last_mtf_alignment = mtf["multi_timeframe_alignment"]

            # Evaluate authorized forward-only winter clock policy on live EA tick (read-only; fails closed!)
            clock_norm_status: dict[str, Any] = {
                "policy_active": False,
                "permitted_for_forward_use": False,
                "normalized_quote_utc": None,
                "raw_broker_quote_time_msc": None,
                "summer_utc_plus_3_empirically_verified": False,
                "blockers": [],
            }
            if bridge_root is not None and snap is not None:
                if maint_res is not None:
                    now_dt = maint_res["now_utc"]
                    eff_pol = maint_res["effective_policy"]
                    wc_ev = maint_res["evidence"]
                    wc_age = maint_res["evidence_age_seconds"]
                    wc_val = maint_res["validation"]
                else:
                    now_dt = (utc_now_fn() if utc_now_fn is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
                    eff_pol = clock_policy_store.load_effective_policy(now_utc=now_dt)
                    wc_ev, wc_age = load_fresh_windows_clock_evidence(
                        storage.root,
                        max_age_seconds=eff_pol.max_clock_evidence_age_seconds,
                        max_future_skew_seconds=2.0,
                        now_utc=now_dt,
                    )
                    wc_val = validate_windows_clock_evidence(wc_ev, max_ntp_offset_seconds=1.0)
                if eff_pol.activated_in_production and hb is not None and hb.quote_time_msc is not None:
                    wc_ntp_ok = bool(wc_val["ntp_offsets_within_1s"])
                    wc_sync_ok = bool(wc_val["windows_time_synchronized"])
                    ev = evaluate_winter_only_bounded_policy(
                        raw_broker_epoch_seconds=float(hb.quote_time_msc) / 1000.0,
                        broker_server=hb.broker_server,
                        local_receipt_utc=now_dt,
                        windows_time_synchronized=wc_sync_ok,
                        ntp_offsets_within_1s=wc_ntp_ok,
                        account_fingerprint=hb.account_fingerprint,
                        terminal_identity=hb.terminal_identity,
                        feed_connected=hb.terminal_connected,
                        receipt_monotonic_ns=time.monotonic_ns(),
                        windows_sync_evidence_age_seconds=wc_age,
                        ntp_evidence_age_seconds=wc_age,
                        policy=eff_pol,
                    )
                    clock_norm_status = {
                        "policy_active": True,
                        "policy_id": eff_pol.policy_id,
                        "permitted_for_forward_use": bool(ev["permitted_for_forward_use"]),
                        "normalized_quote_utc": ev["candidate_normalized_utc"] if ev["permitted_for_forward_use"] else None,
                        "raw_broker_quote_time_msc": hb.quote_time_msc,
                        "quote_age_seconds": ev["quote_age_seconds"],
                        "summer_utc_plus_3_empirically_verified": False,
                        "blockers": list(ev["blockers"]),
                    }
                    if ev["permitted_for_forward_use"]:
                        normalized_ticks_permitted += 1
                    else:
                        normalized_ticks_rejected += 1

            # V1.9.3 Safe Passive Recovery (observation ONLY; NEVER reissues grants or resumes execution!)
            if (
                bridge_root is not None
                and hb is not None
                and snap is not None
                and (recovery_tracker.in_disconnect_recovery or mode_machine.current_mode is OperatingMode.HISTORICAL_RESEARCH)
                and op_mode in (OperatingMode.MT5_OBSERVATION, OperatingMode.MT5_SHADOW)
            ):
                if not recovery_tracker.in_disconnect_recovery and mode_machine.current_mode is OperatingMode.HISTORICAL_RESEARCH:
                    recovery_tracker.in_disconnect_recovery = True
                q_file = storage.resolve_safe_path(Path("checkpoints/gateway_uncertain_quarantine.json"))
                uncertain_q = False
                if q_file.is_file():
                    try:
                        uncertain_q = bool(json.loads(q_file.read_text(encoding="utf-8")).get("quarantine_active"))
                    except Exception:
                        uncertain_q = True
                recovery_tracker.evaluate_recovery_tick(
                    PassiveRecoveryEvidence(
                        heartbeat_fresh=True,
                        heartbeat_seq=hb.heartbeat_seq,
                        terminal_connected=bool(hb.terminal_connected),
                        account_trade_mode=hb.account_trade_mode,
                        account_fingerprint=hb.account_fingerprint or "",
                        terminal_identity=hb.terminal_identity or "",
                        protocol_version=hb.protocol_version,
                        clock_integrity_ok=bool(clock_norm_status.get("permitted_for_forward_use")),
                        quote_fresh_ok=bool(clock_norm_status.get("permitted_for_forward_use")),
                        positions_reconciled=ownership.new_entries_suspension_reason() is None,
                        pending_orders_reconciled=isinstance(hb.pending_orders, list),
                        unresolved_execution_intents=1 if uncertain_q else 0,
                        uncertain_quarantine_active=bool(uncertain_q or hb.uncertain_quarantine_active),
                        emergency_stop_active=bool(hb.emergency_stop_active),
                        ipc_authenticated_ok=bool(hb.bridge_secret_loaded),
                    ),
                    mode_machine=mode_machine,
                    target_passive_mode=op_mode,
                    incident_log=incident_log,
                )

            conditional_smoke_summary: dict[str, Any] | None = None
            if conditional_controller is not None and conditional_frames_fn is not None and conditional_spec_fn is not None:
                c_frames = conditional_frames_fn()
                c_spec = conditional_spec_fn()
                c_state = conditional_controller.step(frames=c_frames, spec=c_spec)
                conditional_smoke_summary = {
                    "lifecycle_state": c_state.get("lifecycle_state"),
                    "terminal_outcome": c_state.get("terminal_outcome"),
                    "bars_evaluated_count": c_state.get("bars_evaluated_count"),
                    "active_grant_id": c_state.get("active_grant_id"),
                }

            open_tracked = ownership.list_positions(only_open=True)
            manual_override_open = any(p.ownership == "MANUAL_TAKEOVER" for p in open_tracked)
            lc_snap = compute_engine_a_lifecycle_snapshot(
                running=True,
                starting=False,
                operating_mode=mode_machine.current_mode,
                emergency_stopped=False,
                uncertain_quarantine=bool(hb.uncertain_quarantine_active) if hb is not None else False,
                feed_quarantined=bool(bridge_root is not None and not clock_norm_status.get("permitted_for_forward_use")),
                recovery_tracker=recovery_tracker,
                manual_override_active=manual_override_open,
                open_positions_count=len(open_tracked),
                active_demo_grant=len(grants.active_grants()) > 0,
                demo_session_active=mode_machine.current_mode is OperatingMode.MT5_DEMO,
            )

            checkpoint = {
                "engine": "engine_a",
                "pid": os.getpid(),
                "operating_mode": mode_machine.current_mode.value,
                "lifecycle_state": lc_snap["lifecycle_state"],
                "passive_recovery": lc_snap["passive_recovery"],
                "resource_health": res_health,
                "ticks_completed": ticks_completed,
                "last_tick_utc": now_iso,
                "last_account_mode": last_account_mode,
                "last_heartbeat_seq": last_heartbeat_seq,
                "open_tracked_positions": reconcile["open_tracked_positions"],
                "interventions_detected_total": interventions_detected_total,
                "account_switches_detected": account_switches_detected,
                "events_published_to_engine_b": events_published_total,
                "mtf_alignment": last_mtf_alignment,
                "clock_normalization": clock_norm_status,
                "clock_maintenance": maint_res["telemetry"] if maint_res is not None else None,
                "normalized_ticks_permitted": normalized_ticks_permitted,
                "normalized_ticks_rejected": normalized_ticks_rejected,
                "conditional_smoke": conditional_smoke_summary,
                "storage_reliability": storage.storage_telemetry_snapshot(),
                "broker_orders_submitted": (
                    1
                    if conditional_smoke_summary and conditional_smoke_summary.get("terminal_outcome") == "FILLED_INFRASTRUCTURE_TEST"
                    else 0
                ),
            }
            try:
                storage.atomic_write_json(Path("checkpoints/engine_a_checkpoint.json"), checkpoint, overwrite=True)
                coord.heartbeat(
                    engine="engine_a",
                    activity_label=f"observing_{mode_machine.current_mode.value.lower()}",
                    extra={
                        "pid": os.getpid(),
                        "ticks_completed": ticks_completed,
                        "operating_mode": mode_machine.current_mode.value,
                        "lifecycle_state": lc_snap["lifecycle_state"],
                    },
                )
                lock.refresh_heartbeat(token.owner_id)
            except Exception as exc:
                stop_reason = "critical_checkpoint_write_failure"
                critical_storage_failure = _halt_execution_authority_on_storage_failure(
                    storage=storage,
                    grants=grants,
                    mode_machine=mode_machine,
                    incident_log=incident_log,
                    exc=exc,
                    stage="engine_a_checkpoint_persist",
                )
                break

            if conditional_smoke_summary and conditional_smoke_summary.get("lifecycle_state") == "TERMINATED":
                stop_reason = f"conditional_smoke_terminated:{conditional_smoke_summary.get('terminal_outcome')}"
                break
            if max_ticks > 0 and ticks_completed >= max_ticks:
                break
            time.sleep(max(0.05, poll_interval_seconds))
    finally:
        try:
            coord.heartbeat(
                engine="engine_a",
                activity_label=f"stopped:{stop_reason}",
                extra={
                    "pid": os.getpid(),
                    "ticks_completed": ticks_completed,
                    "execution_authority_halted": critical_storage_failure is not None,
                },
            )
        except Exception:
            pass
        try:
            lock.release(token.owner_id)
        except Exception:
            pass

    return {
        "ok": critical_storage_failure is None,
        "engine": "engine_a",
        "pid": os.getpid(),
        "operating_mode": mode_machine.current_mode.value,
        "ticks_completed": ticks_completed,
        "interventions_detected_total": interventions_detected_total,
        "account_switches_detected": account_switches_detected,
        "last_account_mode": last_account_mode,
        "mtf_alignment": last_mtf_alignment,
        "stop_reason": stop_reason,
        "execution_authority_halted": critical_storage_failure is not None,
        "critical_storage_failure": critical_storage_failure,
        "storage_reliability": storage.storage_telemetry_snapshot(),
        "broker_orders_submitted": 0,
    }


def run_engine_b_process(
    *,
    storage: ResearchStorage,
    poll_interval_seconds: float = 0.5,
    max_ticks: int = 0,
    allow_local_research_jobs: bool = True,
) -> dict[str, Any]:
    """Run Engine B (Historical Research, Post-Trade Review & Memory) as an independent headless process."""
    storage.ensure_structure()
    stop_flag = _StopFlag()
    try:
        signal.signal(signal.SIGTERM, stop_flag.handle)
        signal.signal(signal.SIGINT, stop_flag.handle)
    except ValueError:
        pass

    lock = EngineBRuntimeLock(storage)
    lock.try_reclaim_dead_lock()
    token = lock.acquire(worker_id=f"engine-b-{os.getpid()}")

    coord = DualEngineCoordinator(storage)
    journal = TradeJournalStore(storage)
    memory = ResearchMemoryStore(storage)
    worker = BackgroundResearchWorker(storage)
    session_store = ResearchSessionStore(storage)
    control_store = EngineBControlStore(storage)
    resource_guard = LocalHardwareResourceGuard(data_root=storage.root)
    storage_guard = EngineBStorageGuard(storage)
    rejected_log = RejectedMemoryAdmissionLog(storage)
    event_pipeline = InterEngineEventPipeline(storage)
    reviewed_path = storage.resolve_safe_path(Path("checkpoints/engine_b_reviewed_journals.json"))

    def load_reviewed() -> set[str]:
        res = storage.read_json_safe(Path("checkpoints/engine_b_reviewed_journals.json"))
        if res["status"] == "missing":
            return set()
        if not res["ok"] or not isinstance(res["data"], dict):
            raise RuntimeError(f"Unable to read engine_b_reviewed_journals.json safely: {res['status']}")
        return set(res["data"].get("reviewed_journal_ids", []))

    def save_reviewed(ids: set[str]) -> None:
        storage_guard.write_json_approved(
            Path("checkpoints/engine_b_reviewed_journals.json"),
            {"reviewed_journal_ids": sorted(ids), "updated_at_utc": datetime.now(timezone.utc).isoformat()},
        )

    ticks_completed = 0
    research_jobs_processed = 0
    post_trade_reviews_completed = 0
    memory_records_appended = 0
    rejected_memory_admissions = 0
    stop_reason = "completed_max_ticks"
    critical_storage_failure: dict[str, Any] | None = None

    try:
        while not stop_flag.triggered:
            if _is_emergency_stopped(storage):
                stop_reason = "emergency_stop_or_supervisor_stop"
                control_store.set_state(EngineBWorkloadState.PAUSED, summary=stop_reason)
                coord.heartbeat(engine="engine_b", activity_label="emergency_stopped", extra={"pid": os.getpid(), "workload_state": EngineBWorkloadState.PAUSED.value})
                break

            ticks_completed += 1
            now_iso = datetime.now(timezone.utc).isoformat()
            res_health = resource_guard.evaluate()
            ctrl = control_store.load()
            activity = "idle_monitoring_queues"
            workload_state = EngineBWorkloadState.IDLE

            # Pause Engine B cleanly under operator pause OR excessive local 16 GB hardware pressure
            pause_category = EngineBPauseCategory.NONE
            if ctrl.get("paused") or res_health.get("pause_engine_b_recommended"):
                if ctrl.get("paused"):
                    pause_why = str(ctrl.get("pause_reason") or "operator_paused")
                    pause_category = EngineBPauseCategory(
                        ctrl.get("pause_category") or EngineBPauseCategory.OPERATOR_PAUSE.value
                    )
                else:
                    pause_why = "; ".join(res_health.get("engine_b_pause_reasons") or ["resource_pressure"])
                    pause_category = EngineBPauseCategory.RESOURCE_PAUSE
                workload_state = EngineBWorkloadState.PAUSED
                activity = f"paused:{pause_why}"
                control_store.set_state(
                    EngineBWorkloadState.PAUSED,
                    summary=pause_why,
                    pause_category=pause_category,
                )
            else:
                control_store.set_state(EngineBWorkloadState.IDLE, summary="monitoring_research_queues")

                # 1a. Execute active V2.1.2 dashboard-driven local deterministic research session (one candidate per tick)
                if allow_local_research_jobs:
                    active_sess = session_store.get_active_session()
                    if active_sess is not None and active_sess.get("provider") == "local_deterministic":
                        sid = str(active_sess["session_id"])
                        if active_sess.get("state") == "PAUSED":
                            workload_state = EngineBWorkloadState.PAUSED
                            activity = f"research_session_paused:{sid}"
                            active_sess["worker_pid"] = os.getpid()
                            active_sess["worker_heartbeat_utc"] = now_iso
                            session_store.save_session(active_sess)
                        elif active_sess.get("state") in ("QUEUED", "RUNNING", "REVIEWING"):
                            # Calculate real active elapsed & remaining duration (excluding paused time)
                            now_dt_eb = datetime.now(timezone.utc)
                            started_dt = datetime.fromisoformat(
                                str(active_sess["started_at_utc"]).replace("Z", "+00:00")
                            ).astimezone(timezone.utc)
                            paused_s = float(active_sess.get("accumulated_paused_seconds") or 0.0)
                            elapsed_s = max(0.0, (now_dt_eb - started_dt).total_seconds() - paused_s)
                            target_s = float(active_sess.get("target_duration_seconds") or 900.0)
                            remaining_s = max(0.0, target_s - elapsed_s)

                            # V2.1.3 Crash/Restart Recovery & Idempotency Guard:
                            # 1) Reconcile any candidate whose persisted `candidates/{cid}.json` ALREADY exists on disk
                            #    (so startup/restart/recovery NEVER re-runs backtests or duplicates trial_registry rows!).
                            # 2) Recover any candidate left in `status == "running"` by a previously crashed worker PID.
                            reconciled_any = False
                            for sc in active_sess.get("candidates") or []:
                                sc_cid = str(sc.get("candidate_id") or "")
                                if not sc_cid:
                                    continue
                                cand_rel_chk = session_store.candidate_file_rel(sid, sc_cid)
                                if sc.get("status") in ("queued", "running"):
                                    existing_cand = storage.read_json_safe(cand_rel_chk)
                                    if existing_cand["ok"] and isinstance(existing_cand["data"], dict):
                                        cr_prev = existing_cand["data"]
                                        sc["status"] = "completed"
                                        sc["result_path"] = cand_rel_chk.as_posix()
                                        sc["qualification_status"] = (cr_prev.get("qualification") or {}).get("status")
                                        sc["validation_net_usd"] = (cr_prev.get("validation_metrics") or {}).get("net_profit_usd")
                                        sc["validation_trades"] = (cr_prev.get("validation_metrics") or {}).get("trade_count")
                                        sc["backtests_executed"] = int(cr_prev.get("backtests_executed") or 4)
                                        reconciled_any = True
                                        if sc.get("job_id"):
                                            def _mark_recovered_done(j: QueuedResearchJob) -> None:
                                                if j.status in ("queued", "validating", "running"):
                                                    if j.status == "queued":
                                                        assert_valid_job_transition(j.status, "validating")
                                                        j.status = "validating"
                                                    if j.status == "validating":
                                                        assert_valid_job_transition(j.status, "running")
                                                        j.status = "running"
                                                    assert_valid_job_transition(j.status, "completed")
                                                    j.status = "completed"
                                                    j.result_persisted = True
                                                    j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                                            try:
                                                worker.mutate_job_atomic(str(sc["job_id"]), _mark_recovered_done)
                                            except Exception:
                                                pass
                                    elif sc.get("status") == "running" and active_sess.get("worker_pid") != os.getpid():
                                        # Previous worker crashed mid-candidate before persisting result -> reset to queued once
                                        sc["status"] = "queued"
                                        reconciled_any = True

                            if reconciled_any:
                                done_list = [
                                    sc for sc in (active_sess.get("candidates") or []) if sc.get("status") == "completed"
                                ]
                                active_sess["completed_evaluations"] = len(done_list)
                                active_sess["completed_backtests"] = sum(
                                    int(sc.get("backtests_executed") or 4) for sc in done_list
                                )
                                active_sess["qualified_count"] = sum(
                                    1 for sc in done_list if sc.get("qualification_status") == "VALIDATION_CANDIDATE"
                                )
                                active_sess["inconclusive_count"] = sum(
                                    1 for sc in done_list if sc.get("qualification_status") == "INCONCLUSIVE"
                                )
                                active_sess["rejected_count"] = sum(
                                    1
                                    for sc in done_list
                                    if sc.get("qualification_status") not in ("VALIDATION_CANDIDATE", "INCONCLUSIVE")
                                )
                                active_sess["worker_pid"] = os.getpid()
                                active_sess["worker_heartbeat_utc"] = now_iso
                                session_store.save_session(active_sess)

                            queued_cands = [
                                c for c in (active_sess.get("candidates") or []) if c.get("status") == "queued"
                            ]

                            def _finish_worker_queue_idle() -> None:
                                rem_q = [
                                    j for j in worker.load_queue() if j.status in ("queued", "validating", "running")
                                ]
                                if not rem_q:
                                    ws_end = worker.load_state()
                                    ws_end.enabled = False
                                    ws_end.status = "stopped"
                                    ws_end.current_job_id = None
                                    worker.save_state(ws_end)

                            if not queued_cands:
                                # Early completion: all planned evaluations finished cleanly!
                                active_sess["state"] = "REVIEWING"
                                active_sess["current_stage"] = "REVIEWING"
                                active_sess["latest_activity"] = "Reviewing statistical qualification gates, cost stress, and memory governance."
                                session_store.save_session(active_sess)
                                control_store.set_state(
                                    EngineBWorkloadState.REVIEWING,
                                    task_id=sid,
                                    summary="finalizing_research_session_report",
                                    research_phase=ResearchOrchestrationPhase.STATISTICAL_QUALIFICATION,
                                )
                                finalize_research_session(
                                    storage=storage,
                                    session_store=session_store,
                                    session=active_sess,
                                    terminal_state="COMPLETED",
                                    admit_eligible_memory=True,
                                )
                                _finish_worker_queue_idle()
                                workload_state = EngineBWorkloadState.COMPLETED
                                activity = f"research_session_completed:{sid}"
                                control_store.set_state(
                                    EngineBWorkloadState.COMPLETED,
                                    task_id=sid,
                                    summary=activity,
                                    research_phase=ResearchOrchestrationPhase.COMPLETED,
                                )
                            elif remaining_s < 4.0:
                                # Deadline reached: stop scheduling new evaluations, cancel remaining queue items, finalize honestly!
                                for c in queued_cands:
                                    c["status"] = "skipped_deadline"
                                    if c.get("job_id"):
                                        try:
                                            worker.cancel_job(str(c["job_id"]))
                                        except Exception:
                                            pass
                                done_n = int(active_sess.get("completed_evaluations") or 0)
                                term_st = "PARTIAL" if done_n > 0 else "FAILED"
                                note = (
                                    f"Maximum session duration ({active_sess.get('target_duration_minutes')}m) reached; "
                                    f"completed {done_n}/{active_sess.get('planned_evaluations')} XAUUSD evaluations with unchanged scientific gates."
                                    if done_n > 0
                                    else "Maximum session duration expired before any candidate evaluation completed."
                                )
                                active_sess["state"] = "REVIEWING"
                                active_sess["current_stage"] = "REVIEWING"
                                session_store.save_session(active_sess)
                                finalize_research_session(
                                    storage=storage,
                                    session_store=session_store,
                                    session=active_sess,
                                    terminal_state=term_st,
                                    outcome_note=note,
                                    admit_eligible_memory=(done_n > 0),
                                )
                                _finish_worker_queue_idle()
                                workload_state = EngineBWorkloadState.COMPLETED if done_n > 0 else EngineBWorkloadState.FAILED
                                activity = f"research_session_{term_st.lower()}:{sid}"
                                control_store.set_state(
                                    workload_state,
                                    task_id=sid,
                                    summary=note,
                                    research_phase=ResearchOrchestrationPhase.COMPLETED if done_n > 0 else ResearchOrchestrationPhase.FAILED,
                                )
                            else:
                                # Execute next queued genuine deterministic XAUUSD candidate evaluation!
                                cand = queued_cands[0]
                                cid = str(cand["candidate_id"])
                                qjob_id = cand.get("job_id")
                                strat_label = f"{cand['strategy_name']} ({cand['timeframe']} · {cand['params'].get('direction_mode', 'bidirectional')})"
                                active_sess["state"] = "RUNNING"
                                active_sess["current_stage"] = "BACKTESTING"
                                active_sess["current_strategy"] = strat_label
                                active_sess["current_candidate_id"] = cid
                                active_sess["worker_pid"] = os.getpid()
                                active_sess["worker_heartbeat_utc"] = now_iso
                                active_sess["latest_activity"] = (
                                    f"Evaluating {strat_label}: train/validation split + 1.5x/2.0x cost stress + benchmark audit."
                                )
                                cand["status"] = "running"
                                session_store.save_session(active_sess)

                                if qjob_id:
                                    def _mark_validating(j: QueuedResearchJob) -> None:
                                        if j.status == "queued":
                                            assert_valid_job_transition(j.status, "validating")
                                            j.status = "validating"
                                            j.started_at_utc = now_iso
                                            j.heartbeat_utc = now_iso
                                    def _mark_running(j: QueuedResearchJob) -> None:
                                        if j.status == "validating":
                                            assert_valid_job_transition(j.status, "running")
                                            j.status = "running"
                                            j.current_stage = "BACKTESTING"
                                            j.heartbeat_utc = now_iso
                                    try:
                                        worker.mutate_job_atomic(str(qjob_id), _mark_validating)
                                        worker.mutate_job_atomic(str(qjob_id), _mark_running)
                                    except Exception:
                                        pass

                                activity = f"running_xauusd_research:{sid}:{cid}"
                                workload_state = EngineBWorkloadState.BACKTESTING
                                control_store.set_state(
                                    EngineBWorkloadState.BACKTESTING,
                                    task_id=sid,
                                    summary=active_sess["latest_activity"],
                                    research_phase=ResearchOrchestrationPhase.TRAINING_EVALUATION,
                                    job_category=ResearchJobCategory.DETERMINISTIC_BACKTESTING,
                                )
                                coord.heartbeat(
                                    engine="engine_b",
                                    activity_label=activity,
                                    extra={"pid": os.getpid(), "workload_state": workload_state.value, "session_id": sid},
                                )

                                eval_mono_deadline = time.monotonic() + max(5.0, remaining_s)
                                def _cand_deadline_check() -> None:
                                    if stop_flag.triggered or _is_emergency_stopped(storage):
                                        raise InterruptedError("Worker stopped or emergency stop activated.")
                                    if time.monotonic() >= eval_mono_deadline:
                                        raise TimeoutError("Research session maximum duration reached during evaluation.")

                                try:
                                    prior_n_trials = int(
                                        TrialRegistryStore(storage).summarize_counts().get("statistical_n_trials") or 0
                                    )
                                    cand_result = evaluate_single_xauusd_candidate(
                                        storage=storage,
                                        session_id=sid,
                                        candidate=cand,
                                        cumulative_n_trials_before=prior_n_trials,
                                        deadline_check=_cand_deadline_check,
                                    )
                                    cand_rel = session_store.candidate_file_rel(sid, cid)
                                    storage_guard.write_json_approved(cand_rel, cand_result)

                                    # Reload latest session in case operator paused/cancelled while candidate ran
                                    fresh_sess = session_store.load_session(sid) or active_sess
                                    for sc in fresh_sess.get("candidates") or []:
                                        if sc.get("candidate_id") == cid:
                                            sc["status"] = "completed"
                                            sc["result_path"] = cand_rel.as_posix()
                                            sc["qualification_status"] = cand_result["qualification"]["status"]
                                            sc["validation_net_usd"] = cand_result["validation_metrics"]["net_profit_usd"]
                                            sc["validation_trades"] = cand_result["validation_metrics"]["trade_count"]
                                            sc["backtests_executed"] = int(cand_result.get("backtests_executed") or 4)
                                    completed_list = [
                                        sc for sc in (fresh_sess.get("candidates") or []) if sc.get("status") == "completed"
                                    ]
                                    fresh_sess["completed_evaluations"] = len(completed_list)
                                    fresh_sess["completed_backtests"] = sum(
                                        int(sc.get("backtests_executed") or 4) for sc in completed_list
                                    )
                                    fresh_sess["qualified_count"] = sum(
                                        1 for sc in completed_list if sc.get("qualification_status") == "VALIDATION_CANDIDATE"
                                    )
                                    fresh_sess["inconclusive_count"] = sum(
                                        1 for sc in completed_list if sc.get("qualification_status") == "INCONCLUSIVE"
                                    )
                                    fresh_sess["rejected_count"] = sum(
                                        1 for sc in completed_list if sc.get("qualification_status") not in ("VALIDATION_CANDIDATE", "INCONCLUSIVE")
                                    )
                                    vm = cand_result["validation_metrics"]
                                    cs = cand_result["cost_stress"]
                                    fresh_sess["worker_pid"] = os.getpid()
                                    fresh_sess["worker_heartbeat_utc"] = datetime.now(timezone.utc).isoformat()
                                    fresh_sess["latest_activity"] = (
                                        f"Completed {cand['strategy_name']} ({cand['timeframe']}): val net "
                                        f"${vm['net_profit_usd']:+.2f}, {vm['trade_count']} trades, "
                                        f"1.5x stress ${cs['1_5x_net_usd']:+.2f} -> {cand_result['qualification']['status']}."
                                    )
                                    fresh_sess["latest_discovery"] = fresh_sess["latest_activity"]
                                    session_store.save_session(fresh_sess)
                                    research_jobs_processed += 1

                                    if qjob_id:
                                        def _mark_done(j: QueuedResearchJob) -> None:
                                            if j.status == "running":
                                                assert_valid_job_transition(j.status, "completed")
                                                j.status = "completed"
                                                j.result_persisted = True
                                                j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                                                j.result_summary = {
                                                    "qualification_status": cand_result["qualification"]["status"],
                                                    "validation_net_usd": vm["net_profit_usd"],
                                                    "validation_trades": vm["trade_count"],
                                                    "val_1_5x_net_usd": cs["1_5x_net_usd"],
                                                    "result_path": cand_rel.as_posix(),
                                                }
                                        try:
                                            worker.mutate_job_atomic(str(qjob_id), _mark_done)
                                        except Exception:
                                            pass

                                    # If that was the final queued candidate and session wasn't cancelled, finalize immediately!
                                    rem_cands = [
                                        sc for sc in (fresh_sess.get("candidates") or []) if sc.get("status") == "queued"
                                    ]
                                    if not rem_cands and fresh_sess.get("state") in ("QUEUED", "RUNNING"):
                                        fresh_sess["state"] = "REVIEWING"
                                        fresh_sess["current_stage"] = "REVIEWING"
                                        session_store.save_session(fresh_sess)
                                        try:
                                            finalize_research_session(
                                                storage=storage,
                                                session_store=session_store,
                                                session=fresh_sess,
                                                terminal_state="COMPLETED",
                                                admit_eligible_memory=True,
                                            )
                                            _finish_worker_queue_idle()
                                            workload_state = EngineBWorkloadState.COMPLETED
                                            activity = f"research_session_completed:{sid}"
                                            control_store.set_state(
                                                EngineBWorkloadState.COMPLETED,
                                                task_id=sid,
                                                summary=activity,
                                                research_phase=ResearchOrchestrationPhase.COMPLETED,
                                            )
                                        except Exception as fin_exc:
                                            fresh_sess["state"] = "FAILED"
                                            fresh_sess["current_stage"] = "FAILED"
                                            fresh_sess["ended_at_utc"] = datetime.now(timezone.utc).isoformat()
                                            fresh_sess["failure_reason"] = f"Finalization error: {type(fin_exc).__name__}: {fin_exc}"
                                            fresh_sess["outcome_summary"] = fresh_sess["failure_reason"]
                                            session_store.save_session(fresh_sess)
                                            _finish_worker_queue_idle()
                                            workload_state = EngineBWorkloadState.FAILED
                                            control_store.set_state(
                                                EngineBWorkloadState.FAILED,
                                                task_id=sid,
                                                failure_reason=fresh_sess["failure_reason"],
                                            )
                                except TimeoutError as exc:
                                    # Deadline hit mid-candidate: checkpoint safely without losing prior completed candidates
                                    fresh_sess = session_store.load_session(sid) or active_sess
                                    for sc in fresh_sess.get("candidates") or []:
                                        if sc.get("status") in ("queued", "running"):
                                            sc["status"] = "skipped_deadline"
                                            if sc.get("job_id"):
                                                try:
                                                    worker.cancel_job(str(sc["job_id"]))
                                                except Exception:
                                                    pass
                                    done_n = int(fresh_sess.get("completed_evaluations") or 0)
                                    term_st = "PARTIAL" if done_n > 0 else "FAILED"
                                    finalize_research_session(
                                        storage=storage,
                                        session_store=session_store,
                                        session=fresh_sess,
                                        terminal_state=term_st,
                                        outcome_note=f"{exc} ({done_n}/{fresh_sess.get('planned_evaluations')} evaluations preserved).",
                                        admit_eligible_memory=(done_n > 0),
                                    )
                                    _finish_worker_queue_idle()
                                    workload_state = EngineBWorkloadState.COMPLETED if done_n > 0 else EngineBWorkloadState.FAILED
                                except Exception as exc:
                                    # Record candidate error honestly in queue & session
                                    fresh_sess = session_store.load_session(sid) or active_sess
                                    for sc in fresh_sess.get("candidates") or []:
                                        if sc.get("candidate_id") == cid:
                                            sc["status"] = "failed"
                                            sc["error"] = f"{type(exc).__name__}: {exc}"
                                    fresh_sess["latest_activity"] = f"Candidate {cid} failed: {type(exc).__name__}: {exc}"
                                    session_store.save_session(fresh_sess)
                                    if qjob_id:
                                        def _mark_fail(j: QueuedResearchJob) -> None:
                                            if j.status in ("queued", "validating", "running"):
                                                assert_valid_job_transition(j.status, "failed")
                                                j.status = "failed"
                                                j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                                                j.error_message = f"{type(exc).__name__}: {exc}"
                                        try:
                                            worker.mutate_job_atomic(str(qjob_id), _mark_fail)
                                        except Exception:
                                            pass

                # 1b. Process at most one legacy standalone local deterministic job (session_id is None)
                if allow_local_research_jobs:
                    w_state = worker.load_state()
                    if w_state.enabled and not w_state.emergency_stop:
                        queue = worker.load_queue()
                        local_queued = [
                            j for j in queue
                            if j.status == "queued"
                            and j.requested_provider == "local_deterministic"
                            and j.session_id is None
                        ]
                        cancel_target = ctrl.get("cancel_requested_job_id")
                        if cancel_target and any(j.job_id == cancel_target for j in local_queued):
                            try:
                                worker.cancel_job(cancel_target)
                            except Exception:
                                pass
                            control_store.clear_cancel()
                            local_queued = [j for j in local_queued if j.job_id != cancel_target]

                        if local_queued:
                            job_id = local_queued[0].job_id
                            # V2.0.0-rc3 Phase G.12.3 fix: check session cap BEFORE flashing BACKTESTING!
                            if w_state.session_completed_count >= w_state.max_experiments_per_session:
                                pause_why = (
                                    f"session_cap_reached:{w_state.session_completed_count}/"
                                    f"{w_state.max_experiments_per_session}"
                                )
                                pause_category = EngineBPauseCategory.SESSION_CAP_PAUSE
                                workload_state = EngineBWorkloadState.PAUSED
                                activity = f"paused:{pause_why}"
                                control_store.set_state(
                                    EngineBWorkloadState.PAUSED,
                                    task_id=job_id,
                                    summary=pause_why,
                                    pause_category=pause_category,
                                )
                            else:
                                activity = f"running_historical_research:{job_id}"
                                workload_state = EngineBWorkloadState.BACKTESTING
                                control_store.set_state(
                                    EngineBWorkloadState.QUEUED,
                                    task_id=job_id,
                                    summary="job_dequeued",
                                    job_category=ResearchJobCategory.DETERMINISTIC_BACKTESTING,
                                )
                                control_store.set_state(
                                    EngineBWorkloadState.PREPARING_DATA,
                                    task_id=job_id,
                                    summary="loading_validated_archive",
                                    research_phase=ResearchOrchestrationPhase.TRAINING_EVALUATION,
                                )
                                control_store.set_state(
                                    EngineBWorkloadState.BACKTESTING,
                                    task_id=job_id,
                                    summary=activity,
                                    research_phase=ResearchOrchestrationPhase.TRAINING_EVALUATION,
                                )
                                coord.heartbeat(
                                    engine="engine_b",
                                    activity_label=activity,
                                    extra={"pid": os.getpid(), "workload_state": workload_state.value},
                                )
                                tick_res = worker.process_one(enforce_min_interval=False)
                                if tick_res.get("processed"):
                                    research_jobs_processed += 1
                                    control_store.set_state(
                                        EngineBWorkloadState.CHECKPOINTING,
                                        task_id=job_id,
                                        summary="persisting_research_results",
                                        research_phase=ResearchOrchestrationPhase.RESEARCH_REVIEW,
                                    )
                                    control_store.set_state(
                                        EngineBWorkloadState.COMPLETED,
                                        task_id=job_id,
                                        summary="local_deterministic_job_completed",
                                        research_phase=ResearchOrchestrationPhase.COMPLETED,
                                    )
                                    workload_state = EngineBWorkloadState.COMPLETED
                                else:
                                    # V2.0.0-rc3 Phase G.12.3 fix: NEVER stay stuck in BACKTESTING when deferred!
                                    defer_reason = str(tick_res.get("reason") or "job_deferred")
                                    if "session experiment limit" in defer_reason.lower() or "paused" in defer_reason.lower():
                                        pause_category = EngineBPauseCategory.SESSION_CAP_PAUSE
                                        workload_state = EngineBWorkloadState.PAUSED
                                        activity = f"paused:{defer_reason}"
                                        control_store.set_state(
                                            EngineBWorkloadState.PAUSED,
                                            task_id=job_id,
                                            summary=defer_reason,
                                            pause_category=pause_category,
                                        )
                                    else:
                                        workload_state = EngineBWorkloadState.IDLE
                                        activity = f"deferred:{defer_reason}"
                                        control_store.set_state(
                                            EngineBWorkloadState.IDLE,
                                            task_id=job_id,
                                            summary=defer_reason,
                                        )

                # 2. Process newly closed TradeJournal entries with STRICT V1.9.3 memory_eligible == True guard!
                reviewed_ids = load_reviewed()
                all_entries = journal.list_latest_entries()
                closed_entries = [e for e in all_entries if e.status == "closed" and e.after_exit is not None]
                for entry in closed_entries:
                    if entry.journal_id in reviewed_ids:
                        continue
                    control_store.set_state(EngineBWorkloadState.REVIEWING, task_id=entry.journal_id, summary=f"evaluating_eligibility:{entry.journal_id}")
                    elig = evaluate_post_trade_memory_eligibility(entry)
                    if not elig["eligible"]:
                        # V1.9.3 HARD GUARD: Infrastructure-test, human-modified, and ineligible trades
                        # MUST NEVER be appended to research_memory/memory_log.jsonl!
                        rej = rejected_log.record_rejection_idempotent(
                            entry=entry,
                            evaluation=elig,
                            actor="engine_b",
                        )
                        if rej.get("recorded"):
                            rejected_memory_admissions += 1
                        reviewed_ids.add(entry.journal_id)
                        save_reviewed(reviewed_ids)
                        for pe in event_pipeline.pending_events(purpose="post_trade_review"):
                            if pe.journal_id == entry.journal_id:
                                event_pipeline.mark_processed(pe.event_id, purpose="post_trade_review")
                        control_store.set_state(
                            EngineBWorkloadState.CHECKPOINTING,
                            task_id=entry.journal_id,
                            summary=f"rejected_ineligible_memory_admission:{elig['performance_bucket']}",
                        )
                        continue

                    activity = f"reviewing_trade:{entry.journal_id}"
                    workload_state = EngineBWorkloadState.REVIEWING
                    coord.heartbeat(engine="engine_b", activity_label=activity, extra={"pid": os.getpid(), "workload_state": workload_state.value})
                    review = run_deterministic_five_agent_post_trade_review(
                        entry=entry,
                        closed_history=closed_entries,
                    )
                    storage_guard.write_json_approved(
                        Path(f"trade_journal/post_trade_reviews/{entry.journal_id}.json"),
                        review,
                    )
                    control_store.set_state(EngineBWorkloadState.RECORDING_EVIDENCE, task_id=entry.journal_id, summary="appending_eligible_post_trade_memory")
                    # Strictly gated by entry.memory_eligible is True!
                    memory.append(
                        ResearchMemoryEntry(
                            entry_id=f"mem-ptr-{entry.journal_id}",
                            category="reviewer_finding",
                            epistemic_label="reviewer_finding",
                            agent="Backtest and Trade Reviewer",
                            symbol=entry.symbol,
                            experiment_id=entry.session_id,
                            summary=review["agents"]["research_coordinator"]["summary"],
                            evidence={
                                "journal_id": entry.journal_id,
                                "symbol": entry.symbol,
                                "exit_reason": entry.after_exit.exit_reason.value,
                                "failure_category": entry.after_exit.failure_category.value if entry.after_exit.failure_category else None,
                                "memory_eligible": True,
                                "performance_bucket": elig["performance_bucket"],
                            },
                            provider_mode="local_deterministic",
                            cycle_finalization_state="finalized_completed",
                            research_completeness="completed_cycle",
                            evaluation_stage="post_experiment_archival",
                            evidence_origin="post_backtest_review",
                            evidence_classification="in_sample_safe",
                            evidence_references=[f"journal:{entry.journal_id}"],
                        )
                    )
                    memory_records_appended += 1
                    post_trade_reviews_completed += 1
                    reviewed_ids.add(entry.journal_id)
                    save_reviewed(reviewed_ids)
                    for pe in event_pipeline.pending_events(purpose="post_trade_review"):
                        if pe.journal_id == entry.journal_id:
                            event_pipeline.mark_processed(pe.event_id, purpose="post_trade_review")
                    control_store.set_state(EngineBWorkloadState.COMPLETED, task_id=entry.journal_id, summary="eligible_post_trade_review_recorded")
                    workload_state = EngineBWorkloadState.COMPLETED

            checkpoint = {
                "engine": "engine_b",
                "pid": os.getpid(),
                "isolation_role": os.environ.get("CONFLUENCE_ENGINE_ROLE", "engine_b_isolated"),
                "execution_authority": "DENIED",
                "workload_state": workload_state.value,
                "pause_category": pause_category.value,
                "resource_health": res_health,
                "ticks_completed": ticks_completed,
                "last_tick_utc": now_iso,
                "activity": activity,
                "research_jobs_processed": research_jobs_processed,
                "post_trade_reviews_completed": post_trade_reviews_completed,
                "memory_records_appended": memory_records_appended,
                "rejected_memory_admissions": rejected_memory_admissions,
                "inter_engine_pipeline": event_pipeline.stats(),
                "storage_reliability": storage.storage_telemetry_snapshot(),
                "external_nvidia_requests_used": 0,
            }
            try:
                storage_guard.write_json_approved(Path("checkpoints/engine_b_checkpoint.json"), checkpoint)
                coord.heartbeat(
                    engine="engine_b",
                    activity_label=activity,
                    extra={
                        "pid": os.getpid(),
                        "workload_state": workload_state.value,
                        "ticks_completed": ticks_completed,
                        "research_jobs_processed": research_jobs_processed,
                        "post_trade_reviews_completed": post_trade_reviews_completed,
                        "rejected_memory_admissions": rejected_memory_admissions,
                    },
                )
                lock.refresh_heartbeat(token.owner_id)
            except Exception as exc:
                stop_reason = "critical_checkpoint_write_failure"
                critical_storage_failure = {
                    "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
                    "stage": "engine_b_checkpoint_persist",
                    "error_class": type(exc).__name__,
                    "winerror": getattr(exc, "winerror", None),
                    "errno": getattr(exc, "errno", None),
                    "storage_reliability": storage.storage_telemetry_snapshot(),
                }
                break

            if max_ticks > 0 and ticks_completed >= max_ticks:
                break
            time.sleep(max(0.05, poll_interval_seconds))
    finally:
        try:
            coord.heartbeat(engine="engine_b", activity_label=f"stopped:{stop_reason}", extra={"pid": os.getpid(), "ticks_completed": ticks_completed})
        except Exception:
            pass
        try:
            lock.release(token.owner_id)
        except Exception:
            pass

    return {
        "ok": critical_storage_failure is None,
        "engine": "engine_b",
        "pid": os.getpid(),
        "ticks_completed": ticks_completed,
        "research_jobs_processed": research_jobs_processed,
        "post_trade_reviews_completed": post_trade_reviews_completed,
        "memory_records_appended": memory_records_appended,
        "rejected_memory_admissions": rejected_memory_admissions,
        "external_nvidia_requests_used": 0,
        "critical_storage_failure": critical_storage_failure,
        "storage_reliability": storage.storage_telemetry_snapshot(),
        "stop_reason": stop_reason,
    }
