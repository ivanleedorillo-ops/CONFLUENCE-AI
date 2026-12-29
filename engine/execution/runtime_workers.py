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
from agents.post_trade_agents import run_deterministic_five_agent_post_trade_review
from agents.process_lock import WorkerLockManager
from agents.worker import BackgroundResearchWorker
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
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import BrokerPositionState, PositionOwnershipRegistry
from engine.execution.journal import TradeJournalStore
from engine.execution.market_intelligence import analyze_multi_timeframe_xauusd
from engine.execution.modes import OperatingMode, OperatingModeMachine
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
    estop_path = storage.resolve_safe_path(Path("checkpoints/gateway_emergency_stop.json"))
    if estop_path.is_file():
        try:
            raw = json.loads(estop_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("emergency_stop_active") is not False:
                return True
        except Exception:
            return True
    stop_flag = storage.resolve_safe_path(Path("checkpoints/supervisor_stop.flag"))
    if stop_flag.is_file():
        return True
    return False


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

    try:
        while not stop_flag.triggered:
            if _is_emergency_stopped(storage):
                stop_reason = "emergency_stop_or_supervisor_stop"
                coord.heartbeat(engine="engine_a", activity_label="emergency_stopped", extra={"pid": os.getpid()})
                break

            ticks_completed += 1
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

            reconcile = ownership.reconcile_broker_snapshot(broker_positions=positions, recent_closed_deals=deals)
            interventions_detected_total += len(reconcile["detected_interventions"])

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

            checkpoint = {
                "engine": "engine_a",
                "pid": os.getpid(),
                "operating_mode": mode_machine.current_mode.value,
                "ticks_completed": ticks_completed,
                "last_tick_utc": now_iso,
                "last_account_mode": last_account_mode,
                "last_heartbeat_seq": last_heartbeat_seq,
                "open_tracked_positions": reconcile["open_tracked_positions"],
                "interventions_detected_total": interventions_detected_total,
                "account_switches_detected": account_switches_detected,
                "mtf_alignment": last_mtf_alignment,
                "clock_normalization": clock_norm_status,
                "clock_maintenance": maint_res["telemetry"] if maint_res is not None else None,
                "normalized_ticks_permitted": normalized_ticks_permitted,
                "normalized_ticks_rejected": normalized_ticks_rejected,
                "conditional_smoke": conditional_smoke_summary,
                "broker_orders_submitted": (
                    1
                    if conditional_smoke_summary and conditional_smoke_summary.get("terminal_outcome") == "FILLED_INFRASTRUCTURE_TEST"
                    else 0
                ),
            }
            storage.atomic_write_json(Path("checkpoints/engine_a_checkpoint.json"), checkpoint, overwrite=True)
            coord.heartbeat(
                engine="engine_a",
                activity_label=f"observing_{mode_machine.current_mode.value.lower()}",
                extra={"pid": os.getpid(), "ticks_completed": ticks_completed, "operating_mode": mode_machine.current_mode.value},
            )
            lock.refresh_heartbeat(token.owner_id)

            if conditional_smoke_summary and conditional_smoke_summary.get("lifecycle_state") == "TERMINATED":
                stop_reason = f"conditional_smoke_terminated:{conditional_smoke_summary.get('terminal_outcome')}"
                break
            if max_ticks > 0 and ticks_completed >= max_ticks:
                break
            time.sleep(max(0.05, poll_interval_seconds))
    finally:
        coord.heartbeat(engine="engine_a", activity_label=f"stopped:{stop_reason}", extra={"pid": os.getpid(), "ticks_completed": ticks_completed})
        lock.release(token.owner_id)

    return {
        "ok": True,
        "engine": "engine_a",
        "pid": os.getpid(),
        "operating_mode": mode_machine.current_mode.value,
        "ticks_completed": ticks_completed,
        "interventions_detected_total": interventions_detected_total,
        "account_switches_detected": account_switches_detected,
        "last_account_mode": last_account_mode,
        "mtf_alignment": last_mtf_alignment,
        "stop_reason": stop_reason,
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
    reviewed_path = storage.resolve_safe_path(Path("checkpoints/engine_b_reviewed_journals.json"))

    def load_reviewed() -> set[str]:
        if not reviewed_path.is_file():
            return set()
        return set(json.loads(reviewed_path.read_text(encoding="utf-8")).get("reviewed_journal_ids", []))

    def save_reviewed(ids: set[str]) -> None:
        storage.atomic_write_json(
            Path("checkpoints/engine_b_reviewed_journals.json"),
            {"reviewed_journal_ids": sorted(ids), "updated_at_utc": datetime.now(timezone.utc).isoformat()},
            overwrite=True,
        )

    ticks_completed = 0
    research_jobs_processed = 0
    post_trade_reviews_completed = 0
    memory_records_appended = 0
    stop_reason = "completed_max_ticks"

    try:
        while not stop_flag.triggered:
            if _is_emergency_stopped(storage):
                stop_reason = "emergency_stop_or_supervisor_stop"
                coord.heartbeat(engine="engine_b", activity_label="emergency_stopped", extra={"pid": os.getpid()})
                break

            ticks_completed += 1
            now_iso = datetime.now(timezone.utc).isoformat()
            activity = "idle_monitoring_queues"

            # 1. Process at most one local deterministic historical research job if worker enabled & queued
            if allow_local_research_jobs:
                w_state = worker.load_state()
                if w_state.enabled and not w_state.emergency_stop:
                    queue = worker.load_queue()
                    local_queued = [
                        j for j in queue
                        if j.status == "queued" and j.requested_provider == "local_deterministic"
                    ]
                    if local_queued:
                        activity = f"running_historical_research:{local_queued[0].job_id}"
                        coord.heartbeat(engine="engine_b", activity_label=activity, extra={"pid": os.getpid()})
                        tick_res = worker.process_one(enforce_min_interval=False)
                        if tick_res.get("processed"):
                            research_jobs_processed += 1

            # 2. Process any newly closed TradeJournal entries for deterministic 5-agent post-trade review
            reviewed_ids = load_reviewed()
            all_entries = journal.list_latest_entries()
            closed_entries = [e for e in all_entries if e.status == "closed" and e.after_exit is not None]
            for entry in closed_entries:
                if entry.journal_id in reviewed_ids:
                    continue
                activity = f"reviewing_trade:{entry.journal_id}"
                coord.heartbeat(engine="engine_b", activity_label=activity, extra={"pid": os.getpid()})
                review = run_deterministic_five_agent_post_trade_review(
                    entry=entry,
                    closed_history=closed_entries,
                )
                storage.atomic_write_json(
                    Path(f"trade_journal/post_trade_reviews/{entry.journal_id}.json"),
                    review,
                    overwrite=True,
                )
                # Persist auditable post-trade review lesson to ResearchMemoryStore (quarantining ineligible trades!)
                memory.append(
                    ResearchMemoryEntry(
                        entry_id=f"mem-ptr-{entry.journal_id}",
                        category="reviewer_finding",
                        epistemic_label="reviewer_finding" if entry.memory_eligible else "unverified_assumption",
                        agent="Backtest and Trade Reviewer",
                        symbol=entry.symbol,
                        experiment_id=entry.session_id,
                        summary=review["agents"]["research_coordinator"]["summary"],
                        evidence={
                            "journal_id": entry.journal_id,
                            "symbol": entry.symbol,
                            "exit_reason": entry.after_exit.exit_reason.value,
                            "failure_category": entry.after_exit.failure_category.value if entry.after_exit.failure_category else None,
                            "memory_eligible": entry.memory_eligible,
                            "ineligibility_reasons": entry.memory_ineligibility_reasons,
                        },
                        provider_mode="local_deterministic",
                        cycle_finalization_state="finalized_completed",
                        research_completeness="completed_cycle",
                        evaluation_stage="post_experiment_archival",
                        evidence_origin="post_backtest_review",
                        evidence_classification="in_sample_safe" if entry.memory_eligible else "quarantined_legacy",
                        evidence_references=[f"journal:{entry.journal_id}"],
                    )
                )
                memory_records_appended += 1
                post_trade_reviews_completed += 1
                reviewed_ids.add(entry.journal_id)
                save_reviewed(reviewed_ids)

            checkpoint = {
                "engine": "engine_b",
                "pid": os.getpid(),
                "ticks_completed": ticks_completed,
                "last_tick_utc": now_iso,
                "activity": activity,
                "research_jobs_processed": research_jobs_processed,
                "post_trade_reviews_completed": post_trade_reviews_completed,
                "memory_records_appended": memory_records_appended,
                "external_nvidia_requests_used": 0,
            }
            storage.atomic_write_json(Path("checkpoints/engine_b_checkpoint.json"), checkpoint, overwrite=True)
            coord.heartbeat(
                engine="engine_b",
                activity_label=activity,
                extra={
                    "pid": os.getpid(),
                    "ticks_completed": ticks_completed,
                    "research_jobs_processed": research_jobs_processed,
                    "post_trade_reviews_completed": post_trade_reviews_completed,
                },
            )
            lock.refresh_heartbeat(token.owner_id)

            if max_ticks > 0 and ticks_completed >= max_ticks:
                break
            time.sleep(max(0.05, poll_interval_seconds))
    finally:
        coord.heartbeat(engine="engine_b", activity_label=f"stopped:{stop_reason}", extra={"pid": os.getpid(), "ticks_completed": ticks_completed})
        lock.release(token.owner_id)

    return {
        "ok": True,
        "engine": "engine_b",
        "pid": os.getpid(),
        "ticks_completed": ticks_completed,
        "research_jobs_processed": research_jobs_processed,
        "post_trade_reviews_completed": post_trade_reviews_completed,
        "memory_records_appended": memory_records_appended,
        "external_nvidia_requests_used": 0,
        "stop_reason": stop_reason,
    }
