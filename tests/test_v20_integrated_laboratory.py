"""Comprehensive V1.9.3, V1.9.4, V1.9.5 & V2.0 Integrated Laboratory Verification Suite.

Covers:
- V1.9.3: 11-state Engine A lifecycle, multi-heartbeat passive disconnect recovery,
  actual Engine B OS/env/storage isolation + restricted subprocess boundary probe,
  hard `memory_eligible is True` admission gate, idempotent rejected-admission audit,
  and one-way inter-engine trade event pipeline.
- V1.9.4: 13-state Engine B workload control, 16 GB LocalHardwareResourceGuard pressure
  policy, HistoricalResearchCurriculum holdout clamping, causal MTF market intelligence
  (BOS, ATR extension, volatility regime, rollover, tick-volume labeling), and 4-domain
  trade failure attribution.
- V1.9.5 & Scientific Validation: NO_VALIDATED_STRATEGY_AVAILABLE, candidate evaluator
  (DSR/Holm/None-for-undefined), BrokerCostCalibrationTracker buffer retention on small
  zero-commission samples, BoundedAutonomousDemoRuntime (daily entry cap, 30m cooldown,
  strict NO_TRADE_INSUFFICIENT_RISK_BUDGET, shadow vs replay audit), and Experiment 1
  isolated offline end-to-end dual-engine simulation (0 live broker orders, 0 NVIDIA calls).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from agents.candidate_evaluator import evaluate_candidate_evidence
from agents.failure_taxonomy import classify_trade_failure_domain
from agents.memory import ResearchMemoryStore
from agents.strategy_lifecycle import (
    StrategyLifecycleRegistry,
    StrategyLifecycleStage,
    V20_STAGE_EQUIVALENCE,
)
from engine.data.curriculum import HistoricalResearchCurriculum, SEALED_HOLDOUT_CUTOFF_UTC
from engine.execution.account import AccountIdentityMonitor, snapshot_from_raw_account
from engine.execution.autonomous_session import (
    BoundedAutonomousDemoRuntime,
    CandidateSignal,
    V195BoundedDemoPolicy,
    compare_shadow_vs_deterministic_replay,
)
from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, BridgeAck, BridgeCommandEnvelope
from engine.execution.cost_calibration import summarize_broker_cost_calibration
from engine.execution.engine_a_supervisor import (
    EngineAIncidentLog,
    PassiveRecoveryEvidence,
    PassiveRecoveryTracker,
)
from engine.execution.engine_b_runtime import (
    V194_PROVIDER_GOVERNANCE_CEILINGS,
    EngineBControlStore,
    EngineBWorkloadState,
)
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import ExitOutcomeClass, PositionOwnershipRegistry
from engine.execution.isolation import (
    EngineBIsolationViolationError,
    EngineBStorageGuard,
    audit_engine_b_os_isolation,
    build_isolated_engine_b_env,
    run_isolated_subprocess_boundary_probe,
)
from engine.execution.journal import BeforeEntryRecord, TradeJournalStore
from engine.execution.market_intelligence import compute_timeframe_features
from engine.execution.modes import (
    EngineALifecycleState,
    ExecutionRecordClass,
    LIFECYCLE_TO_OPERATING_MODE,
    OperatingMode,
    OperatingModeMachine,
    derive_engine_a_lifecycle_state,
)
from engine.execution.research_pipeline import (
    InterEngineEventPipeline,
    RejectedMemoryAdmissionLog,
    evaluate_post_trade_memory_eligibility,
)
from engine.execution.resource_guard import LocalHardwareResourceGuard, LocalResourcePolicy
from engine.execution.risk_gate import BrokerSymbolSpec, SessionRiskLedger
from engine.execution.runtime_workers import run_engine_b_process
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import ResearchStorage


def _demo_account(server: str = "MetaQuotes-Demo", trade_mode_int: int = 0) -> Any:
    return snapshot_from_raw_account(
        login=50999888,
        server=server,
        trade_mode_int=trade_mode_int,
        margin_mode_int=2,
        currency="USD",
        balance=100000.0,
        equity=100000.0,
        floating_pnl=0.0,
        credit=0.0,
        margin_used=0.0,
        free_margin=100000.0,
        margin_level=0.0,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=True,
        connected=True,
        terminal_identity=r"C:\MT5_Test_Demo",
        snapshot_utc=datetime.now(timezone.utc).isoformat(),
    )


def _xau_spec(commission: float | None = 7.0, slippage: float | None = 5.0, other: float | None = 0.0) -> BrokerSymbolSpec:
    return BrokerSymbolSpec(
        symbol="XAUUSD",
        digits=2,
        point=0.01,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level_points=10,
        freeze_level_points=0,
        currency_profit="USD",
        account_currency="USD",
        profit_to_account_fx=1.0,
        margin_rate_per_lot=3570.0,
        commission_per_lot_round_turn=commission,
        slippage_points_each_way=slippage,
        other_cost_per_lot=other,
    )


class _MockFillTransport:
    """In-memory deterministic broker bridge mock for Experiment 1 offline simulation (0 real orders)."""

    def __init__(self, fill_price: float = 3570.0) -> None:
        self.fill_price = fill_price
        self.commands: list[BridgeCommandEnvelope] = []

    def dispatch(self, envelope: BridgeCommandEnvelope, *, timeout_seconds: float = 10.0) -> BridgeAck:
        self.commands.append(envelope)
        return BridgeAck(
            command_id=envelope.command_id,
            intent_id=envelope.intent_id,
            status="filled",
            broker_retcode=10009,
            broker_message=f"mock filled at {self.fill_price}",
            order_ticket=700001,
            deal_ticket=800001,
            position_ticket=700001,
            position_identifier=700001,
            deal_position_id=700001,
            requested_volume=envelope.volume,
            executed_volume=envelope.volume,
            executed_price=self.fill_price,
            stop_loss=envelope.stop_loss,
            take_profit=envelope.take_profit,
            commission=0.07,
            swap=0.0,
            fee=0.0,
            account_trade_mode="DEMO",
            account_fingerprint=envelope.account_fingerprint,
            received_at_utc=datetime.now(timezone.utc).isoformat(),
            preflight_only=False,
        )

    def write_emergency_stop(self, *, active: bool, reason: str) -> None:
        return None


# ===========================================================================
# 1. V1.9.3 — Engine A Lifecycle & Safe Passive Disconnect Recovery
# ===========================================================================


def test_v193_engine_a_11_state_lifecycle_and_passive_recovery(tmp_path: Path):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    inc_log = EngineAIncidentLog(storage)
    mm = OperatingModeMachine()
    mm.transition(OperatingMode.MT5_OBSERVATION, reason="test_startup", actor="test")

    # Verify all 11 lifecycle states map cleanly onto OperatingMode
    assert len(EngineALifecycleState) == 11
    for st in EngineALifecycleState:
        assert st in LIFECYCLE_TO_OPERATING_MODE

    assert derive_engine_a_lifecycle_state(running=False) is EngineALifecycleState.STOPPED
    assert derive_engine_a_lifecycle_state(running=True, emergency_stopped=True) is EngineALifecycleState.EXECUTION_HALTED
    assert derive_engine_a_lifecycle_state(running=True, uncertain_quarantine=True) is EngineALifecycleState.UNCERTAIN_QUARANTINE
    assert derive_engine_a_lifecycle_state(running=True, manual_override_active=True, open_positions_count=1) is EngineALifecycleState.MANUAL_OVERRIDE

    fp = "a" * 64
    tracker = PassiveRecoveryTracker(required_consecutive_heartbeats=3)
    tracker.lock_baseline_identity(account_fingerprint=fp, terminal_identity=r"C:\MT5_Demo")

    # Transient disconnect -> fails closed to HISTORICAL_RESEARCH & logs incident
    lc = tracker.mark_disconnected(reason="ap_switch", mode_machine=mm, incident_log=inc_log)
    assert lc is EngineALifecycleState.RECOVERING
    assert mm.current_mode is OperatingMode.HISTORICAL_RESEARCH
    assert tracker.disconnect_events_total == 1

    # Cannot target executing MT5_DEMO mode during passive recovery!
    healthy_ev = PassiveRecoveryEvidence(
        heartbeat_fresh=True,
        heartbeat_seq=101,
        terminal_connected=True,
        account_trade_mode="DEMO",
        account_fingerprint=fp,
        terminal_identity=r"C:\MT5_Demo",
        protocol_version=BRIDGE_PROTOCOL_VERSION,
        clock_integrity_ok=True,
        quote_fresh_ok=True,
        positions_reconciled=True,
        pending_orders_reconciled=True,
        unresolved_execution_intents=0,
        uncertain_quarantine_active=False,
        emergency_stop_active=False,
        ipc_authenticated_ok=True,
    )
    with pytest.raises(PermissionError):
        tracker.evaluate_recovery_tick(healthy_ev, mode_machine=mm, target_passive_mode=OperatingMode.MT5_DEMO)

    # Mismatched fingerprint or uncertain quarantine MUST block recovery
    bad_fp = PassiveRecoveryEvidence(**{**healthy_ev.__dict__, "account_fingerprint": "b" * 64})
    res_bad = tracker.evaluate_recovery_tick(bad_fp, mode_machine=mm, incident_log=inc_log)
    assert res_bad["recovered"] is False
    assert "account_fingerprint_mismatch" in res_bad["blockers"]

    quarantined_ev = PassiveRecoveryEvidence(**{**healthy_ev.__dict__, "uncertain_quarantine_active": True})
    res_q = tracker.evaluate_recovery_tick(quarantined_ev, mode_machine=mm, incident_log=inc_log)
    assert res_q["recovered"] is False
    assert "uncertain_quarantine_active" in res_q["blockers"]

    # 3 distinct advancing healthy heartbeats -> restores passive MT5_OBSERVATION ONLY (0 grants, 0 entries!)
    r1 = tracker.evaluate_recovery_tick(PassiveRecoveryEvidence(**{**healthy_ev.__dict__, "heartbeat_seq": 201}), mode_machine=mm, incident_log=inc_log)
    r2 = tracker.evaluate_recovery_tick(PassiveRecoveryEvidence(**{**healthy_ev.__dict__, "heartbeat_seq": 202}), mode_machine=mm, incident_log=inc_log)
    # Duplicate sequence must NOT advance counter!
    r2_dup = tracker.evaluate_recovery_tick(PassiveRecoveryEvidence(**{**healthy_ev.__dict__, "heartbeat_seq": 202}), mode_machine=mm, incident_log=inc_log)
    assert r1["recovered"] is False and r2["recovered"] is False and r2_dup["consecutive_healthy_heartbeats"] == 2
    r3 = tracker.evaluate_recovery_tick(PassiveRecoveryEvidence(**{**healthy_ev.__dict__, "heartbeat_seq": 203}), mode_machine=mm, incident_log=inc_log)
    assert r3["recovered"] is True
    assert r3["grants_reissued"] == 0
    assert r3["stale_commands_replayed"] == 0
    assert r3["autonomous_entries_resumed"] is False
    assert mm.current_mode is OperatingMode.MT5_OBSERVATION
    assert len(inc_log.tail(10)) == 2


# ===========================================================================
# 2. V1.9.3 — Actual Engine B OS/Env/Storage Security Isolation
# ===========================================================================


def test_v193_engine_b_security_isolation_and_real_subprocess_probe(tmp_path: Path):
    data_root = tmp_path / "data"
    bridge_root = tmp_path / "mt5_bridge"
    (bridge_root / "inbox").mkdir(parents=True)
    (bridge_root / "bridge_secret.txt").write_text("s" * 64, encoding="utf-8")

    storage = ResearchStorage(data_root)
    storage.ensure_structure()
    guard = EngineBStorageGuard(storage, bridge_root=bridge_root)

    # Env allowlist strips NVIDIA key and tags execution authority DENIED
    env = build_isolated_engine_b_env(
        base_env={"SYSTEMROOT": r"C:\WINDOWS", "NVIDIA_API_KEY": "nvapi-secret", "MT5_BRIDGE_ROOT": str(bridge_root)},
        allow_nvidia_key=False,
    )
    assert env["CONFLUENCE_ENGINE_ROLE"] == "engine_b_isolated"
    assert env["CONFLUENCE_EXECUTION_AUTHORITY"] == "DENIED"
    assert "NVIDIA_API_KEY" not in env
    assert "MT5_BRIDGE_ROOT" not in env

    # Direct forbidden accesses raise EngineBIsolationViolationError
    for bad_op, bad_target in [
        ("read", bridge_root / "bridge_secret.txt"),
        ("write", bridge_root / "inbox" / "forged.cmd.txt"),
        ("write", "trading_sessions/demo_session_grants.json"),
        ("write", "execution_events/execution_intents.json"),
        ("write", "checkpoints/dual_engine_state.json"),
        ("read", "market_data/final_holdout_2026.parquet"),
        ("write", "trade_journal/journal_revisions.jsonl"),
    ]:
        with pytest.raises(EngineBIsolationViolationError):
            if bad_op == "read":
                guard.check_read_allowed(bad_target)
            else:
                guard.check_write_allowed(bad_target)

    # Real isolated child process boundary probe passes 100%
    probe = run_isolated_subprocess_boundary_probe(data_root=data_root, bridge_root=bridge_root)
    assert probe["ok"] is True
    assert probe["execution_authority"] == "DENIED"
    assert probe["nvidia_key_stripped_from_env"] is True
    assert probe["denies_verified_count"] == probe["denies_total"] >= 8
    assert probe["allows_verified_count"] == probe["allows_total"] == 2

    # Read-only OS audit reports limitation honestly without admin mutations
    audit = audit_engine_b_os_isolation(data_root=data_root, bridge_root=bridge_root, run_subprocess_probe=False)
    assert audit["admin_os_changes_performed"] is False
    assert audit["process_env_allowlist_enforced"] is True
    assert audit["storage_path_guard_enforced"] is True


# ===========================================================================
# 3. V1.9.3 — Hard memory_eligible Gate & Rejected Admission Audit Idempotency
# ===========================================================================


def test_v193_infra_and_manual_trades_strictly_excluded_from_research_memory(tmp_path: Path):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    journal = TradeJournalStore(storage)
    memory = ResearchMemoryStore(storage)

    # Replicate the verified $12.29 infrastructure-test trade
    je_infra = journal.open_entry(
        session_id="sess-v192-infra-fill-test-002",
        intent_id="int-infra-002",
        symbol="XAUUSD",
        before_entry=BeforeEntryRecord(
            strategy_version="v192_infra_fill_test_002",
            signal_id="sig-infra-002",
            market_conditions={"infrastructure_test_trade": True, "memory_eligible": False},
            entry_rationale="Infrastructure fill test",
            intended_direction="SELL",
            planned_entry=3573.38,
            stop_loss=3588.42,
            take_profit=3550.92,
            planned_risk_cash=15.62,
            intended_volume=0.01,
            estimated_costs_cash=0.77,
            recorded_at_utc=datetime.now(timezone.utc).isoformat(),
        ),
    )
    closed_infra = journal.close_entry(
        je_infra.journal_id,
        actual_closing_price=3561.09,
        gross_realized_pnl=12.29,
        net_realized_pnl=12.29,
        commission_cash=0.0,
        broker_fee_cash=0.0,
        swap_financing_cash=0.0,
        holding_duration_seconds=2032.0,
        exit_reason=ExitOutcomeClass.MANUAL_CLOSE,
        manual_intervention_status=True,
        infrastructure_test_trade=True,
        evidence_quality="verified_observed",
    )
    assert closed_infra.memory_eligible is False

    elig = evaluate_post_trade_memory_eligibility(closed_infra)
    assert elig["eligible"] is False
    assert elig["performance_bucket"] == "native_demo_infrastructure_test"

    # Run Engine B twice — MUST NOT append to memory_log.jsonl, MUST log 1 idempotent rejection!
    res1 = run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=1, allow_local_research_jobs=False)
    res2 = run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=1, allow_local_research_jobs=False)
    assert res1["memory_records_appended"] == 0
    assert res1["rejected_memory_admissions"] == 1
    assert res2["memory_records_appended"] == 0
    assert res2["rejected_memory_admissions"] == 0
    assert len(memory.read_all()) == 0
    rej_rows = RejectedMemoryAdmissionLog(storage).list_all()
    assert len(rej_rows) == 1
    assert rej_rows[0]["journal_id"] == closed_infra.journal_id
    assert rej_rows[0]["memory_log_mutated"] is False


# ===========================================================================
# 4. V1.9.4 — Engine B 13-State Control, 16GB ResourceGuard, Curriculum & Causal MTF
# ===========================================================================


def test_v194_engine_b_control_resource_guard_curriculum_and_causal_features(tmp_path: Path):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    # 13-state Engine B lifecycle + pause/resume/cancel
    assert len(EngineBWorkloadState) == 13
    ctrl = EngineBControlStore(storage)
    assert ctrl.pause("high_ram")["paused"] is True
    assert ctrl.load()["workload_state"] == "PAUSED"
    assert ctrl.resume("ram_recovered")["paused"] is False
    assert ctrl.load()["workload_state"] == "IDLE"

    # 16 GB LocalHardwareResourceGuard backpressure
    normal_guard = LocalHardwareResourceGuard(
        data_root=tmp_path,
        policy=LocalResourcePolicy(),
        memory_sampler=lambda: {"total_ram_mb": 16384.0, "available_ram_mb": 6500.0, "ram_used_pct": 60.0},
    )
    assert normal_guard.evaluate()["pressure_level"] == "normal"
    assert normal_guard.evaluate()["pause_engine_b_recommended"] is False

    elevated_guard = LocalHardwareResourceGuard(
        data_root=tmp_path,
        policy=LocalResourcePolicy(),
        memory_sampler=lambda: {"total_ram_mb": 16384.0, "available_ram_mb": 2000.0, "ram_used_pct": 85.0},
    )
    ev = elevated_guard.evaluate()
    assert ev["pressure_level"] == "elevated"
    assert ev["pause_engine_b_recommended"] is True
    assert ev["reject_new_execution"] is False

    critical_guard = LocalHardwareResourceGuard(
        data_root=tmp_path,
        policy=LocalResourcePolicy(),
        memory_sampler=lambda: {"total_ram_mb": 16384.0, "available_ram_mb": 500.0, "ram_used_pct": 95.0},
    )
    cv = critical_guard.evaluate()
    assert cv["pressure_level"] == "critical"
    assert cv["reject_new_execution"] is True

    # Curriculum window slicing strictly enforces 2026-09-28 sealed holdout cutoff
    curr = HistoricalResearchCurriculum(storage)
    sl = curr.build_window_slice_spec(
        dataset_id="ds-xau-h1",
        window="6M",
        period_start_utc="2025-01-01T00:00:00+00:00",
        period_end_utc="2026-12-29T00:00:00+00:00",
    )
    assert sl["validation_end_utc"] == SEALED_HOLDOUT_CUTOFF_UTC
    assert sl["holdout_excluded"] is True

    # Extended causal MTF market intelligence features
    base_ms = int(datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc).timestamp() * 1000)
    bars = []
    for i in range(65):
        px = 3500.0 + i * 0.8 + (2.0 if i % 4 == 1 else -1.5 if i % 4 == 3 else 0.0)
        bars.append(
            {
                "ms": base_ms + i * 300_000,
                "open": px - 0.3,
                "high": px + 1.4,
                "low": px - 1.2,
                "close": px + 0.4,
                "spread": 18,
                "tick_volume": 120 + (i % 7) * 10,
            }
        )
    feat = compute_timeframe_features(bars, "M5")
    assert feat["swing_confirmation_causal"] is True
    assert feat["volume_basis"] == "broker_tick_volume_not_exchange_volume"
    assert feat["is_exchange_volume"] is False
    assert feat["price_extension_atr"] is not None
    assert feat["volatility_regime"] in ("expanding", "contracting", "normal")
    assert feat["confirmed_bos_state"] in ("bullish_bos", "bearish_bos", "none")

    # 4-domain trade failure taxonomy blocks single-trade overreaction
    dom = classify_trade_failure_domain(failure_category="false_breakout", net_realized_pnl=-12.0, sample_size_pure_ai=1)
    assert dom["failure_domain"] == "strategy_related"
    assert dom["triggers_automatic_strategy_modification"] is False
    assert dom["hypothesis_generation_allowed"] is False
    assert V194_PROVIDER_GOVERNANCE_CEILINGS["external_nvidia_enabled_by_default"] is False
    assert V194_PROVIDER_GOVERNANCE_CEILINGS["max_requests_per_utc_day"] == 25


# ===========================================================================
# 5. Scientific Strategy Validation, Cost Calibration, Shadow Comparator & Experiment 1
# ===========================================================================


def test_v195_strategy_eligibility_cost_calibration_and_experiment1_e2e(tmp_path: Path):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    # Strategy lifecycle: falsified candidate -> NO_VALIDATED_STRATEGY_AVAILABLE
    reg = StrategyLifecycleRegistry(storage)
    reg.register(
        strategy_version="xau-m15-falsified-c7",
        template="ma_crossover",
        symbol="XAUUSD",
        timeframe="M15",
        parameters={"fast": 20, "slow": 60},
        execution_semantics="forward_completed_crossover",
        falsified=True,
        falsification_note="Historically falsified on XAUUSD M15.",
    )
    elig_sum = reg.evaluate_eligibility_summary()
    assert elig_sum["eligibility_status"] == "NO_VALIDATED_STRATEGY_AVAILABLE"
    assert elig_sum["autonomous_demo_entry_permitted"] is False
    assert elig_sum["observation_and_shadow_permitted"] is True
    assert V20_STAGE_EQUIVALENCE[StrategyLifecycleStage.DEMO_CANDIDATE] == "DEMO_ELIGIBLE"

    # Candidate evaluator keeps undefined metrics None and blocks holdout contamination
    with pytest.raises(PermissionError):
        evaluate_candidate_evidence(
            strategy_version="bad",
            trades=[],
            initial_equity=10000.0,
            max_drawdown_pct=0.0,
            total_costs_usd=0.0,
            holdout_touched=True,
        )
    ev_empty = evaluate_candidate_evidence(
        strategy_version="empty-cand",
        trades=[],
        initial_equity=10000.0,
        max_drawdown_pct=0.0,
        total_costs_usd=0.0,
    )
    assert ev_empty["profit_factor"] is None
    assert ev_empty["sharpe_ratio"] is None
    assert ev_empty["auto_promotion_permitted"] is False

    # Cost calibration NEVER retires conservative buffers based on 1 zero-commission fill!
    journal = TradeJournalStore(storage)
    je0 = journal.open_entry(
        session_id="sess-infra-002",
        intent_id="int-infra-002",
        symbol="XAUUSD",
        before_entry=BeforeEntryRecord(
            strategy_version="v192_infra",
            signal_id="sig-infra",
            entry_rationale="infra fill",
            intended_direction="SELL",
            planned_entry=3573.38,
            stop_loss=3588.42,
            take_profit=3550.92,
            planned_risk_cash=15.62,
            intended_volume=0.01,
            estimated_costs_cash=0.77,
            recorded_at_utc=datetime.now(timezone.utc).isoformat(),
        ),
    )
    journal.close_entry(
        je0.journal_id,
        actual_closing_price=3561.09,
        gross_realized_pnl=12.29,
        net_realized_pnl=12.29,
        commission_cash=0.0,
        broker_fee_cash=0.0,
        swap_financing_cash=0.0,
        holding_duration_seconds=2032.0,
        exit_reason=ExitOutcomeClass.MANUAL_CLOSE,
        manual_intervention_status=True,
        infrastructure_test_trade=True,
    )
    cal = summarize_broker_cost_calibration(journal.list_latest_entries())
    assert cal["total_closed_native_demo_fills"] == 1
    assert cal["sufficient_sample_for_buffer_retirement"] is False
    assert cal["conservative_buffers_retained"] is True
    assert cal["buffer_retirement_permitted"] is False

    # Experiment 1 — Complete isolated offline end-to-end bounded autonomous demo simulation
    policy = V195BoundedDemoPolicy()
    grants = DemoSessionGrantStore(storage)
    ownership = PositionOwnershipRegistry(storage)
    mm = OperatingModeMachine()
    acct = _demo_account()
    spec = _xau_spec()
    mock_secret = "x" * 64
    mock_transport = MockBrokerTransport(
        account=acct,
        secret=mock_secret,
        bid=3570.0,
        ask=3570.15,
        ea_boot_id="eaboot-exp1-mock",
    )
    gw = DemoExecutionGateway(
        storage=storage,
        transport=mock_transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mm,
        account_monitor=AccountIdentityMonitor(),
        bridge_secret=mock_secret,
    )
    grant = grants.issue(
        session_id="sess-exp1",
        account=acct,
        authorized_symbol="XAUUSD",
        equity_allocation_usd=10000.0,
        max_positions=1,
        max_entries=3,
        max_volume_lots=0.01,
        strategy_version="synth_validated_v1",
        strategy_fingerprint="1" * 64,
        risk_config_fingerprint=policy.risk_config_fingerprint(),
        ea_boot_id="eaboot-exp1-mock",
        duration_seconds=900,
        permitted_actions=["market_buy", "market_sell"],
        operator_confirmation_note="Experiment 1 isolated offline mock verification",
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    mm.transition(
        OperatingMode.MT5_DEMO,
        reason="exp1_mock_demo",
        actor="test",
        is_verified_demo_account=True,
        has_valid_demo_grant=True,
        clock_verified=True,
        grant_id=grant.grant_id,
    )
    ledger = SessionRiskLedger(
        daily_anchor_equity=10000.0,
        weekly_anchor_equity=10000.0,
        session_peak_equity=10000.0,
    )
    bar_ctx = {"bar_ms": 1798560000000, "close": 3570.0}

    def _eval_sig(ctx: dict[str, Any]) -> CandidateSignal:
        return CandidateSignal(
            signal_id=f"sig-exp1-{ctx['bar_ms']}",
            bar_ms=ctx["bar_ms"],
            symbol="XAUUSD",
            side="SELL",
            stop_loss=3585.0,
            take_profit=3547.5,
            rationale="Synthetic completed-bar deterministic setup",
            market_regime="bearish_continuation",
            strategy_version="synth_validated_v1",
            strategy_fingerprint="1" * 64,
            indicator_values={"rsi_14": 42.0, "atr_14": 6.0},
        )

    runtime = BoundedAutonomousDemoRuntime(
        storage=storage,
        policy=policy,
        gateway=gw,
        grant_store=grants,
        ownership_registry=ownership,
        journal_store=journal,
        strategy_evaluator=_eval_sig,
    )

    # A. MT5_SHADOW records shadow decision with ZERO broker orders!
    sh_res = runtime.evaluate_completed_bar(
        mode=OperatingMode.MT5_SHADOW,
        session_id="sess-exp1",
        grant_id=None,
        ea_boot_id="eaboot-exp1-mock",
        account=acct,
        spec=spec,
        bid=3570.0,
        ask=3570.15,
        clock_integrity_ok=True,
        feed_continuous_ok=True,
        resource_reject_execution=False,
        strategy_eligible_for_demo=True,
        ledger=ledger,
        completed_bar_context=bar_ctx,
    )
    assert sh_res["outcome"] == "SHADOW_SIGNAL_RECORDED_NO_BROKER_ORDER"
    assert sh_res["broker_order_submitted"] is False
    assert len(mock_transport.current_broker_positions()) == 0

    # B. Unvalidated strategy is blocked in MT5_DEMO!
    unval = runtime.evaluate_completed_bar(
        mode=OperatingMode.MT5_DEMO,
        session_id="sess-exp1",
        grant_id=grant.grant_id,
        ea_boot_id="eaboot-exp1-mock",
        account=acct,
        spec=spec,
        bid=3570.0,
        ask=3570.15,
        clock_integrity_ok=True,
        feed_continuous_ok=True,
        resource_reject_execution=False,
        strategy_eligible_for_demo=False,
        ledger=ledger,
        completed_bar_context=bar_ctx,
    )
    assert unval["outcome"] == "NO_VALIDATED_STRATEGY_AVAILABLE"

    # C. Insufficient risk budget ($50 stop on $25 cap) -> strict NO_TRADE_INSUFFICIENT_RISK_BUDGET!
    wide_stop_rt = BoundedAutonomousDemoRuntime(
        storage=storage,
        policy=policy,
        gateway=gw,
        grant_store=grants,
        ownership_registry=ownership,
        journal_store=journal,
        strategy_evaluator=lambda ctx: CandidateSignal(
            signal_id="sig-wide-stop",
            bar_ms=ctx["bar_ms"],
            symbol="XAUUSD",
            side="SELL",
            stop_loss=3620.0,  # $50 stop -> 0.01 lot risks > $50 > $25 cap!
            take_profit=3495.0,
            rationale="Wide stop test",
            market_regime="volatile",
            strategy_version="synth_validated_v1",
            strategy_fingerprint="1" * 64,
            indicator_values={},
        ),
    )
    insuff = wide_stop_rt.evaluate_completed_bar(
        mode=OperatingMode.MT5_DEMO,
        session_id="sess-exp1",
        grant_id=grant.grant_id,
        ea_boot_id="eaboot-exp1-mock",
        account=acct,
        spec=spec,
        bid=3570.0,
        ask=3570.15,
        clock_integrity_ok=True,
        feed_continuous_ok=True,
        resource_reject_execution=False,
        strategy_eligible_for_demo=True,
        ledger=ledger,
        completed_bar_context=bar_ctx,
    )
    assert insuff["outcome"] == "NO_TRADE_INSUFFICIENT_RISK_BUDGET"

    # D. Eligible demo entry executes via mock transport, closes, publishes inter-engine event -> Engine B reviews!
    exec_res = runtime.evaluate_completed_bar(
        mode=OperatingMode.MT5_DEMO,
        session_id="sess-exp1",
        grant_id=grant.grant_id,
        ea_boot_id="eaboot-exp1-mock",
        account=acct,
        spec=spec,
        bid=3570.0,
        ask=3570.15,
        clock_integrity_ok=True,
        feed_continuous_ok=True,
        resource_reject_execution=False,
        strategy_eligible_for_demo=True,
        ledger=ledger,
        completed_bar_context=bar_ctx,
    )
    assert exec_res["outcome"] == "DEMO_ENTRY_EXECUTED"
    assert exec_res["broker_order_submitted"] is True
    assert len(mock_transport.current_broker_positions()) == 1

    # Re-evaluating same signal MUST be blocked by consumed-signal lockout!
    dup_res = runtime.evaluate_completed_bar(
        mode=OperatingMode.MT5_DEMO,
        session_id="sess-exp1",
        grant_id=grant.grant_id,
        ea_boot_id="eaboot-exp1-mock",
        account=acct,
        spec=spec,
        bid=3570.0,
        ask=3570.15,
        clock_integrity_ok=True,
        feed_continuous_ok=True,
        resource_reject_execution=False,
        strategy_eligible_for_demo=True,
        ledger=ledger,
        completed_bar_context=bar_ctx,
    )
    assert dup_res["outcome"] == "NO_TRADE_SIGNAL_ALREADY_CONSUMED"

    # Post-stop-out cooldown blocks new signal for 30 minutes
    now_t = datetime.now(timezone.utc)
    runtime.state_store.record_stop_out(now_t - timedelta(minutes=5))
    cd_res = runtime.evaluate_completed_bar(
        mode=OperatingMode.MT5_DEMO,
        session_id="sess-exp1",
        grant_id=grant.grant_id,
        ea_boot_id="eaboot-exp1-mock",
        account=acct,
        spec=spec,
        bid=3570.0,
        ask=3570.15,
        clock_integrity_ok=True,
        feed_continuous_ok=True,
        resource_reject_execution=False,
        strategy_eligible_for_demo=True,
        ledger=ledger,
        completed_bar_context={"bar_ms": 1798560900000, "close": 3570.0},
        now_utc=now_t,
    )
    assert cd_res["outcome"] == "NO_TRADE_POST_STOP_OUT_COOLDOWN"

    # Finalize trade journal -> publish one-way inter-engine event -> run isolated Engine B!
    closed_pure = journal.close_entry(
        exec_res["journal_id"],
        actual_closing_price=3547.5,
        gross_realized_pnl=22.50,
        net_realized_pnl=22.43,
        commission_cash=0.07,
        broker_fee_cash=0.0,
        swap_financing_cash=0.0,
        holding_duration_seconds=1200.0,
        exit_reason=ExitOutcomeClass.TAKE_PROFIT_EXIT,
        manual_intervention_status=False,
        infrastructure_test_trade=False,
        evidence_quality="verified_observed",
    )
    assert closed_pure.memory_eligible is True
    pipe = InterEngineEventPipeline(storage)
    pub1 = pipe.publish_completed_trade(closed_pure)
    pub2 = pipe.publish_completed_trade(closed_pure)
    assert pub1["published"] is True and pub2["duplicate_skipped"] is True

    eb_res = run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=1, allow_local_research_jobs=False)
    # 1 eligible pure-AI trade appended, 1 ineligible infra-test rejected!
    assert eb_res["memory_records_appended"] == 1
    assert eb_res["rejected_memory_admissions"] == 1
    assert eb_res["external_nvidia_requests_used"] == 0

    # Shadow vs deterministic replay audit comparator (Experiment 3 infrastructure)
    cmp_res = compare_shadow_vs_deterministic_replay(
        shadow_decisions=[
            {"bar_ms": 1000, "side": "SELL", "entry_price": 3570.0},
            {"bar_ms": 2000, "side": "BUY", "entry_price": 3560.0},
        ],
        replay_decisions=[
            {"bar_ms": 1000, "side": "SELL", "entry_price": 3570.05},
            {"bar_ms": 2000, "side": "SELL", "entry_price": 3560.0},
        ],
    )
    assert cmp_res["exact_direction_matches"] == 1
    assert cmp_res["direction_mismatches"] == 1
    assert cmp_res["shadow_fills_are_broker_confirmed"] is False

    # Verify V2.0 status snapshot exposes all new sections cleanly with zero secrets
    snap = build_v18_laboratory_snapshot(storage)
    assert snap["version"] == "2.0.0-rc5.1"
    for key in (
        "engine_a_lifecycle",
        "engine_b_runtime",
        "storage_reliability",
        "resource_guard",
        "strategy_eligibility",
        "cost_calibration",
        "v195_demo_policy",
        "release_acceptance_matrix",
    ):
        assert key in snap
    assert snap["trade_journal"]["separated_performance"]["native_demo_infrastructure_test"]["trade_count"] == 1
    assert snap["trade_journal"]["separated_performance"]["native_demo_pure_ai"]["trade_count"] == 1
