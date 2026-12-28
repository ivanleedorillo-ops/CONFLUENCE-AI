"""Phase 17.1 & 17.2 Integration Tests for V1.8 Research, Journal, Lifecycle, V1.6.2, V1.7.3 & End-to-End Mock Lifecycle.

Verifies the complete Phase 17.2 lifecycle:
  Research proposal -> Frozen strategy -> Market signal -> Risk decision
  -> Authorized execution intent -> Mock broker acknowledgment -> Position management
  -> Manual intervention -> Position closure -> Trade review -> Memory eligibility decision
PLUS real-account switch mutation blocking, clock quarantine preservation, MTF XAUUSD intelligence,
13-category failure taxonomy, anti-overreaction guard, V1.6.2 matched orchestration, and V1.7.3 21-arm runner.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from agents.post_trade_agents import (
    assert_prompt_payload_sanitized,
    run_deterministic_five_agent_post_trade_review,
)
from agents.strategy_lifecycle import (
    StrategyLifecycleRegistry,
    StrategyLifecycleStage,
)
from agents.v162_orchestrator import inspect_v162_production_status
from agents.v173_runner import (
    evaluate_legacy_stop_arm_on_synthetic_df,
    evaluate_protected_arm_on_synthetic_bars,
)
from engine.execution.account import AccountIdentityMonitor, AccountTradeMode, snapshot_from_raw_account
from engine.execution.bridge_protocol import generate_bridge_secret
from engine.execution.dual_engine import DualEngineCoordinator, evaluate_phase18_demo_readiness
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore, compute_fingerprint
from engine.execution.intervention import ExitOutcomeClass, PositionOwnershipRegistry
from engine.execution.journal import (
    AntiOverreactionPolicy,
    BeforeEntryRecord,
    TradeFailureCategory,
    TradeJournalStore,
)
from engine.execution.market_intelligence import (
    ClockIntegrityGate,
    analyze_multi_timeframe_xauusd,
)
from engine.execution.modes import ExecutionRecordClass, OperatingMode, OperatingModeMachine
from engine.execution.risk_gate import BrokerSymbolSpec, DemoRiskConfig, SessionRiskLedger
from engine.paper.protected import PERIOD, Bar
from engine.paper.risk import PROTECTED, Contract, Policy
from engine.storage import ResearchStorage


def _synthetic_bars(n: int = 85, start_price: float = 2640.0) -> list[dict]:
    base_ms = 1_766_000_700_000 - (1_766_000_700_000 % PERIOD)
    out = []
    price = start_price
    for i in range(n):
        step = 0.8 if (i % 20 < 13) else -0.6
        o = round(price, 2)
        c = round(price + step, 2)
        h = round(max(o, c) + 0.5, 2)
        l = round(min(o, c) - 0.5, 2)
        out.append(
            {
                "ms": base_ms + i * PERIOD,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "spread": 0.20,
                "tick_volume": 120 + (i % 15),
            }
        )
        price = c
    return out


def test_full_phase17_2_end_to_end_mock_broker_lifecycle(tmp_path: Path):
    """Complete Phase 17.2 lifecycle from research proposal through manual intervention to memory eligibility."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    # 1. Strategy lifecycle: PROPOSED -> ... -> DEMO_CANDIDATE (and reject falsified candidate!)
    lifecycle = StrategyLifecycleRegistry(storage)
    falsified = lifecycle.register(
        strategy_version="xauusd-m15-cand7-falsified",
        template="ma_crossover",
        symbol="XAUUSD",
        timeframe="M15",
        parameters={"fast_window": 20, "slow_window": 60, "direction_mode": "long_only"},
        execution_semantics="legacy_target_position",
        initial_stage=StrategyLifecycleStage.TRAINING_EVALUATION,
        falsified=True,
        falsification_note="V1.7.2 falsified vs passive long",
    )
    with pytest.raises(PermissionError, match="Falsified"):
        lifecycle.transition(
            falsified.strategy_version,
            StrategyLifecycleStage.VALIDATION_CANDIDATE,
            reason="attempt_promote",
        )

    cand = lifecycle.register(
        strategy_version="ma20-60-protected-v2-demo-test",
        template="ma_crossover",
        symbol="XAUUSD",
        timeframe="M15",
        parameters={"fast_window": 20, "slow_window": 60, "direction_mode": "long_only"},
        execution_semantics="protected_bar_replay_v2",
    )
    # Semantic parity check explicitly distinguishes legacy_target_position vs protected_bar_replay_v2
    parity = StrategyLifecycleRegistry.check_semantic_equivalence(falsified, cand)
    assert parity["same_indicator_parameters"] is True
    assert parity["same_execution_semantics"] is False
    assert parity["equivalent"] is False

    lifecycle.transition(cand.strategy_version, StrategyLifecycleStage.TRAINING_EVALUATION, reason="training")
    lifecycle.transition(cand.strategy_version, StrategyLifecycleStage.VALIDATION_CANDIDATE, reason="val", evidence_refs=["val:1"])
    lifecycle.transition(cand.strategy_version, StrategyLifecycleStage.RESEARCH_APPROVED, reason="approved", evidence_refs=["val:1"])
    lifecycle.transition(cand.strategy_version, StrategyLifecycleStage.SHADOW_OBSERVATION, reason="shadow", evidence_refs=["shad:1"])
    lifecycle.transition(cand.strategy_version, StrategyLifecycleStage.DEMO_CANDIDATE, reason="demo_cand", evidence_refs=["shad:1"])

    # 2. Freeze active strategy in Engine A
    coord = DualEngineCoordinator(storage)
    frozen = coord.assign_frozen_strategy(
        strategy_version=cand.strategy_version,
        strategy_fingerprint=cand.parameter_fingerprint,
        symbol="XAUUSD",
        lifecycle_stage=StrategyLifecycleStage.DEMO_CANDIDATE.value,
        actor="operator",
    )
    assert frozen["locked"] is True

    # 3. Demo account, grant, gateway, risk decision, mock broker ack
    demo_acct = snapshot_from_raw_account(
        login=50998877, server="Broker-Demo01", trade_mode_int=0, margin_mode_int=2,
        currency="USD", balance=10000.0, equity=10000.0, floating_pnl=0.0, credit=0.0,
        margin_used=0.0, free_margin=10000.0, margin_level=0.0, leverage=100,
        trade_allowed=True, trade_expert_allowed=True, connected=True,
        terminal_identity="C:\\MT5_Demo", snapshot_utc=datetime.now(timezone.utc).isoformat(),
    )
    secret = generate_bridge_secret()
    transport = MockBrokerTransport(account=demo_acct, secret=secret, bid=2650.00, ask=2650.20)
    grants = DemoSessionGrantStore(storage, boot_id="e2e-boot")
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    monitor.observe(demo_acct)
    risk_cfg = DemoRiskConfig(risk_per_position_pct=0.50, allocated_strategy_budget_usd=10000.0)
    risk_fp = compute_fingerprint(risk_cfg.model_dump())

    grant = grants.issue(
        session_id="sess-e2e",
        account=demo_acct,
        authorized_symbol="XAUUSD",
        strategy_version=cand.strategy_version,
        strategy_fingerprint=cand.parameter_fingerprint,
        risk_config_fingerprint=risk_fp,
        equity_allocation_usd=10000.0,
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    mode_machine.transition(
        OperatingMode.MT5_DEMO,
        reason="e2e_mock_demo",
        is_verified_demo_account=True,
        has_valid_demo_grant=True,
        clock_verified=True,
        grant_id=grant.grant_id,
    )
    gw = DemoExecutionGateway(
        storage=storage, transport=transport, grant_store=grants, ownership_registry=ownership,
        mode_machine=mode_machine, account_monitor=monitor, bridge_secret=secret,
    )
    spec = BrokerSymbolSpec(
        symbol="XAUUSD", digits=2, point=0.01, contract_size=100.0, tick_size=0.01, tick_value=1.0,
        volume_min=0.01, volume_max=10.0, volume_step=0.01, currency_profit="USD", account_currency="USD",
    )
    ledger = SessionRiskLedger(daily_anchor_equity=10000.0, weekly_anchor_equity=10000.0, session_peak_equity=10000.0)

    # 4. Submit market BUY intent -> mock fill -> journal before/during
    fill = gw.submit_entry_intent(
        session_id="sess-e2e", grant_id=grant.grant_id, signal_id="sig-e2e-001", idempotency_key="idem-e2e-001",
        symbol="XAUUSD", side="BUY", strategy_version=cand.strategy_version,
        strategy_fingerprint=cand.parameter_fingerprint, risk_config=risk_cfg,
        risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.00, ask=2650.20, stop_loss=2648.00, clock_verified=True,
    )
    assert fill["ok"] is True
    ticket = fill["position_ticket"]

    journal = TradeJournalStore(storage)
    j_entry = journal.open_entry(
        session_id="sess-e2e",
        intent_id=fill["intent_id"],
        symbol="XAUUSD",
        before_entry=BeforeEntryRecord(
            strategy_version=cand.strategy_version,
            signal_id="sig-e2e-001",
            entry_rationale="Completed-bar MA20>MA60 bullish crossover in mock integration test",
            intended_direction="BUY",
            planned_entry=fill["risk_decision"]["planned_entry_price"],
            stop_loss=fill["risk_decision"]["stop_loss"],
            take_profit=fill["risk_decision"]["take_profit"],
            planned_risk_cash=fill["risk_decision"]["planned_cash_risk"],
            intended_volume=fill["risk_decision"]["approved_volume"],
            estimated_costs_cash=fill["risk_decision"]["estimated_friction_per_lot"] * fill["risk_decision"]["approved_volume"],
            risk_decision=fill["risk_decision"],
            recorded_at_utc=datetime.now(timezone.utc).isoformat(),
        ),
    )
    journal.update_during_position(
        j_entry.journal_id,
        position_ticket=ticket,
        actual_execution_price=fill["ack"]["executed_price"],
        executed_volume=fill["ack"]["executed_volume"],
        mfe_cash=42.0,
        mae_cash=-8.5,
        mfe_mae_complete=True,
    )

    # 5. Human manual partial close & manual final close inside MT5
    transport.simulate_human_partial_close(ticket, round(fill["ack"]["executed_volume"] / 2, 2))
    rec_partial = gw.check_account_and_reconcile()
    assert rec_partial["reconciliation"]["detected_interventions"][0]["intervention_type"] == ExitOutcomeClass.MANUAL_PARTIAL_CLOSE.value

    transport.simulate_human_manual_close(ticket, close_price=2653.00, profit=52.50)
    gw.check_account_and_reconcile()
    assert ownership.get_position(ticket).exit_outcome is ExitOutcomeClass.MANUAL_CLOSE

    # 6. Close trade journal & run 5-agent post-trade review -> verify manual override quarantined from strategy memory!
    closed_j = journal.close_entry(
        j_entry.journal_id,
        actual_closing_price=2653.00,
        gross_realized_pnl=54.00,
        net_realized_pnl=52.50,
        commission_cash=1.50,
        holding_duration_seconds=900.0,
        exit_reason=ExitOutcomeClass.MANUAL_CLOSE,
        manual_intervention_status=True,
        evidence_quality="verified_observed",
    )
    assert closed_j.after_exit.failure_category is TradeFailureCategory.MANUAL_INTERVENTION
    assert closed_j.memory_eligible is False  # Manual override separated from pure strategy evidence!

    perf = journal.summarize_separated_performance()
    assert perf["native_demo_manually_modified"]["trade_count"] == 1
    assert perf["native_demo_pure_ai"]["trade_count"] == 0
    assert perf["native_demo_pure_ai"]["profit_factor"] is None  # Undefined stays None!

    review = run_deterministic_five_agent_post_trade_review(
        entry=closed_j,
        closed_history=[closed_j],
        mtf_context=analyze_multi_timeframe_xauusd({"M15": _synthetic_bars(80)}),
    )
    assert review["external_requests_used"] == 0
    assert review["agents"]["research_coordinator"]["memory_admission_decision"] == "quarantine_ineligible"
    assert review["agents"]["risk_analyst"]["can_override_risk_engine"] is False

    # Anti-overreaction guard blocks single-trade parameter edits and win-streak frequency escalation
    assert AntiOverreactionPolicy.evaluate_proposal_eligibility(closed_entries=[closed_j], proposed_action="parameter_change")["allowed"] is False
    assert AntiOverreactionPolicy.evaluate_proposal_eligibility(closed_entries=[closed_j], proposed_action="increase_frequency")["allowed"] is False
    assert AntiOverreactionPolicy.evaluate_proposal_eligibility(closed_entries=[closed_j], proposed_action="bounded_research_proposal")["allowed"] is False


def test_clock_integrity_gate_blocks_when_quarantined_and_mtf_discloses_tick_volume():
    gate = ClockIntegrityGate().evaluate(
        windows_clock={"service": "Stopped", "source": "Local CMOS Clock", "leap": "3", "offset_seconds": [2.31]},
        broker_utc_verified=False,
        seasonal_dst_verified=False,
        observed_lead_seconds=7201.656,
        quarantined_samples_count=2721,
    )
    assert gate["gate_passed"] is False
    assert "WINDOWS_TIME_UNSYNCHRONIZED" in gate["blockers"]
    assert "BROKER_UTC_MAPPING_UNVERIFIED" in gate["blockers"]
    assert gate["arbitrary_offset_subtraction_prohibited"] is True

    mtf = analyze_multi_timeframe_xauusd({"M15": _synthetic_bars(80), "H1": _synthetic_bars(70)})
    assert mtf["timeframes"]["M15"]["is_exchange_volume"] is False
    assert mtf["timeframes"]["M15"]["volume_basis"] == "broker_tick_volume_not_exchange_volume"
    assert mtf["external_news_data"] == "not_connected_never_fabricated"
    assert "M1" in mtf["missing_timeframes"]


def test_prompt_sanitizer_blocks_secrets_and_logins():
    with pytest.raises(ValueError, match="Blocked forbidden sensitive key"):
        assert_prompt_payload_sanitized({"mt5_password": "secret"})
    with pytest.raises(ValueError, match="Blocked secret token"):
        assert_prompt_payload_sanitized({"note": "key nvapi-1234567890abcdef"})


def test_v162_production_status_and_v173_synthetic_arms(tmp_path: Path):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    v162 = inspect_v162_production_status(storage)
    assert v162["production_status"] == "awaiting_authorization"
    assert v162["external_inference_consumed"] == 0
    assert v162["predeclared_tasks"] == ["EURUSD_H1", "EURUSD_H4", "XAUUSD_H4"]

    # Exercise V1.7.3 protected arm & legacy stop arm on synthetic data
    raw_bars = _synthetic_bars(80)
    bars = [
        Bar(
            ms=b["ms"], open=b["open"], high=b["high"], low=b["low"], close=b["close"],
            spread=0.20, verified=True, fallback=False,
        )
        for b in raw_bars
    ]
    spec = Contract(
        symbol="XAUUSD", quote="USD", currency="USD", fx=1.0, contract=100.0, tick=0.01, value=1.0,
        minimum=0.01, maximum=1.0, step=0.01, stop_distance=0.0, commission=7.0, slip=0.05, other=0.0,
    )
    pol = Policy(version=PROTECTED, balance=10000, risk=0.5, direction="long_only", stop="atr", distance=2.5, target=2, entries=100, duration=315576000)
    res_p = evaluate_protected_arm_on_synthetic_bars({"policy": pol.model_dump(), "spec": spec.model_dump()}, bars)
    assert res_p["engine"] == PROTECTED
    assert res_p["promotion"] is False

    df = pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2025-01-01", periods=120, freq="15min", tz="UTC"),
            "open": [2600.0 + np.sin(i / 5.0) * 10.0 for i in range(120)],
            "high": [2602.0 + np.sin(i / 5.0) * 10.0 for i in range(120)],
            "low": [2598.0 + np.sin(i / 5.0) * 10.0 for i in range(120)],
            "close": [2600.5 + np.sin(i / 5.0) * 10.0 for i in range(120)],
            "tick_volume": [100] * 120,
            "spread": [20] * 120,
        }
    )
    res_l = evaluate_legacy_stop_arm_on_synthetic_df(
        {
            "symbol": "XAUUSD",
            "timeframe": "M15",
            "strategy_name": "ma_crossover",
            "strategy_params": {"fast_window": 10, "slow_window": 30, "allow_short": False, "direction_mode": "long_only"},
            "cost_model": {"slippage_points": 5.0},
            "risk_config": {"fixed_lots": 0.02, "stop_loss_atr_mult": 2.5},
        },
        df,
    )
    assert res_l["engine"] == "legacy_fixed"
    assert res_l["promotion"] is False


def test_phase18_readiness_stays_blocked_while_clock_unverified():
    gate = ClockIntegrityGate().evaluate(quarantined_samples_count=2721, observed_lead_seconds=7201.656)
    readiness = evaluate_phase18_demo_readiness(
        account=None,
        clock_report=gate,
        contract_verified=True,
        risk_checks_passed=True,
        existing_positions_reconciled=True,
        unresolved_execution_intents=0,
        emergency_stop_verified_offline=True,
        grant_issuable=False,
        ea_compiled_ex5_exists=True,
        strategy_validated_for_demo=False,
    )
    assert readiness["ready_for_controlled_smoke_test_request"] is False
    assert readiness["live_demo_order_submitted"] is False
    assert "3_clock_and_market_data_verified" in readiness["blockers"]
