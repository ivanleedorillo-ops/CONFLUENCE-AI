"""V2.0.0-rc3 Comprehensive Offline Validation Suite (Tests R1-R10 + Phases B-P).

Zero live NVIDIA API calls, zero broker orders, zero execution grants, zero holdout access,
zero production research memory mutations. All filesystem tests use isolated `tmp_path`.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from agents.evidence_memory_v3 import (
    ResearchEvidenceRecordV3,
    SandboxEvidenceMemoryStore,
    build_rc3_memory_schema_specification,
)
from agents.research_workflow import (
    MockBudgetTracker,
    NvidiaBudgetPolicyRc3,
    handle_provider_failure,
    run_mock_five_agent_research_cycle,
    validate_ai_research_proposal,
)
from agents.statistical_audit import (
    FROZEN_RC3_QUALIFICATION_THRESHOLDS,
    audit_statistical_implementations,
    classify_strategy_qualification,
)
from agents.worker import BackgroundResearchWorker
from backtesting.strategies.baselines import MovingAverageCrossoverStrategy
from backtesting.strategies.rc3_primitives import (
    RC3_PRIMITIVE_REGISTRY,
    create_research_strategy,
)
from engine.data.exposure_ledger import DataExposureLedger
from engine.execution.engine_b_runtime import EngineBControlStore, EngineBPauseCategory, EngineBWorkloadState
from engine.execution.isolation import run_isolated_subprocess_boundary_probe
from engine.execution.runtime_workers import run_engine_b_process
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.research.cost_stress import (
    compute_analytical_cost_sensitivity,
    run_execution_aware_cost_stress,
)
from engine.research.feasibility import (
    evaluate_entry_sizing,
    evaluate_experiment_feasibility_on_training,
    floor_lots_strict,
)
from engine.research.lifecycle import (
    ResearchLifecycleManager,
    ResearchLifecyclePolicy,
    ResearchLifecycleState,
)
from engine.research.market_sessions import (
    MarketGapClassification,
    OvernightPositionPolicy,
    classify_bar_gap,
    default_schedule_for_instrument,
    resolve_reopening_gap_exit,
)
from engine.research.parity import verify_research_vs_shadow_parity
from engine.research.replay_v3 import ReplayV3Config, run_research_v3_replay
from engine.research.risk_accounting import (
    LEGACY_MARK_TO_STOP_POLICY_V2,
    RESEARCH_RISK_POLICY_V3,
    OpenPositionState,
    ResearchContractSpec,
    ResearchRiskPolicyV3,
    compute_initial_planned_risk_usd,
    evaluate_portfolio_risk,
    evaluate_position_risk,
)
from engine.storage import ResearchStorage


def _xau_spec(commission: float | None = 7.0, slip: float | None = 0.05) -> ResearchContractSpec:
    return ResearchContractSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        min_lot=0.01,
        max_lot=5.0,
        lot_step=0.01,
        commission_per_lot_round_turn=commission,
        slippage_price_each_way=slip,
        other_cost_per_lot=0.0 if commission is not None else None,
        leverage=100.0,
    )


def _synthetic_ohlcv(n_bars: int = 320, *, start_utc: str = "2025-01-06T00:00:00Z", seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t0 = datetime.fromisoformat(start_utc.replace("Z", "+00:00"))
    times = [t0 + timedelta(minutes=15 * i) for i in range(n_bars)]
    # Smooth oscillating multi-wave series so causal crossover/trend/reversion strategies generate real trades
    x = np.linspace(0.0, 12.0 * np.pi, n_bars)
    base = 2600.0 + 35.0 * np.sin(x) + 0.08 * np.arange(n_bars) + np.cumsum(rng.normal(0.0, 1.4, n_bars))
    opens = base
    closes = base + rng.normal(0.0, 1.2, n_bars)
    highs = np.maximum(opens, closes) + np.abs(rng.normal(1.6, 0.5, n_bars))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(1.6, 0.5, n_bars))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime(times, utc=True),
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "spread": np.full(n_bars, 20.0),
            "tick_volume": np.full(n_bars, 150.0),
        }
    )


# ---------------------------------------------------------------------------
# TEST R1 (Phase B) — Explicit 4-Component Risk Accounting (17+ Scenarios)
# ---------------------------------------------------------------------------
def test_r1_risk_semantics_long_short_favorable_breakeven_widening_removal_partial() -> None:
    spec = _xau_spec()
    policy_v3 = ResearchRiskPolicyV3(max_risk_per_trade_pct=1.0, max_aggregate_entry_risk_pct=1.0)
    policy_legacy = ResearchRiskPolicyV3(
        policy_version=LEGACY_MARK_TO_STOP_POLICY_V2,
        max_risk_per_trade_pct=1.0,
        max_aggregate_entry_risk_pct=1.0,
    )

    planned, _ = compute_initial_planned_risk_usd(
        side=1, entry_price=2600.0, stop_price=2590.0, lots=0.05, spread_price=0.20, spec=spec
    )
    pos_long = OpenPositionState(
        position_id="L1",
        symbol="XAUUSD",
        side=1,
        initial_lots=0.05,
        remaining_lots=0.05,
        entry_price=2600.0,
        initial_stop_price=2590.0,
        current_stop_price=2590.0,
        entry_spread_price=0.20,
        initial_planned_risk_usd=planned,
    )

    # 1. Long BEFORE favorable movement
    d_before = evaluate_position_risk(position=pos_long, bid=2600.0, ask=2600.20, spec=spec)
    assert d_before.stop_intact is True
    assert d_before.remaining_entry_relative_risk_usd > 0.0
    assert d_before.unrealized_profit_giveback_usd == 0.0

    # 2. Long AFTER large favorable movement (+$30/oz): mark-to-stop rises > $100 (1% of $10k),
    #    YET remaining_entry_relative_risk stays constant (~$50.60) -> v3 does NOT falsely halt!
    d_after = evaluate_position_risk(position=pos_long, bid=2630.0, ask=2630.20, spec=spec)
    assert d_after.remaining_entry_relative_risk_usd == pytest.approx(d_before.remaining_entry_relative_risk_usd, rel=1e-6)
    assert d_after.current_mark_to_stop_exposure_usd > d_before.current_mark_to_stop_exposure_usd
    assert d_after.unrealized_profit_giveback_usd > 100.0

    p_v3 = evaluate_portfolio_risk(
        policy=policy_v3,
        balance_usd=10000.0,
        peak_equity_usd=10000.0,
        open_positions=[pos_long],
        quotes_by_symbol={"XAUUSD": (2630.0, 2630.20)},
        specs_by_symbol={"XAUUSD": spec},
    )
    p_leg = evaluate_portfolio_risk(
        policy=policy_legacy,
        balance_usd=10000.0,
        peak_equity_usd=10000.0,
        open_positions=[pos_long],
        quotes_by_symbol={"XAUUSD": (2630.0, 2630.20)},
        specs_by_symbol={"XAUUSD": spec},
    )
    assert p_v3.critical_safety_violations == []
    assert "NO_TRADE_AGGREGATE_RISK_LIMIT" not in p_v3.entry_admission_blocked_reasons
    assert "NO_TRADE_AGGREGATE_RISK_LIMIT" in p_leg.entry_admission_blocked_reasons  # Legacy behavior preserved!

    # 3 & 4. Short before and after favorable movement
    planned_s, _ = compute_initial_planned_risk_usd(
        side=-1, entry_price=2600.0, stop_price=2610.0, lots=0.05, spread_price=0.20, spec=spec
    )
    pos_short = OpenPositionState(
        position_id="S1",
        symbol="XAUUSD",
        side=-1,
        initial_lots=0.05,
        remaining_lots=0.05,
        entry_price=2600.0,
        initial_stop_price=2610.0,
        current_stop_price=2610.0,
        entry_spread_price=0.20,
        initial_planned_risk_usd=planned_s,
    )
    ds_before = evaluate_position_risk(position=pos_short, bid=2599.80, ask=2600.0, spec=spec)
    ds_after = evaluate_position_risk(position=pos_short, bid=2570.0, ask=2570.20, spec=spec)
    assert ds_after.remaining_entry_relative_risk_usd == pytest.approx(ds_before.remaining_entry_relative_risk_usd, rel=1e-6)
    assert ds_after.unrealized_profit_giveback_usd > 100.0

    # 5. Stop moved to break-even (+cost buffer) & 6. Stop moved into profit
    pos_be = pos_long.model_copy(update={"current_stop_price": 2600.20})
    d_be = evaluate_position_risk(position=pos_be, bid=2620.0, ask=2620.20, spec=spec)
    assert d_be.remaining_entry_relative_risk_usd == 0.0
    assert d_be.locked_profit_at_stop_usd > 0.0

    pos_locked = pos_long.model_copy(update={"current_stop_price": 2610.0})
    d_locked = evaluate_position_risk(position=pos_locked, bid=2625.0, ask=2625.20, spec=spec)
    assert d_locked.remaining_entry_relative_risk_usd == 0.0
    assert d_locked.locked_profit_at_stop_usd > 40.0
    assert d_locked.unrealized_profit_giveback_usd < d_locked.unrealized_net_pnl_usd

    # 7. Stop widened farther away -> triggers critical violation when exceeding aggregate risk
    pos_wide = pos_long.model_copy(update={"current_stop_price": 2560.0})
    p_wide = evaluate_portfolio_risk(
        policy=policy_v3,
        balance_usd=10000.0,
        peak_equity_usd=10000.0,
        open_positions=[pos_wide],
        quotes_by_symbol={"XAUUSD": (2600.0, 2600.20)},
        specs_by_symbol={"XAUUSD": spec},
    )
    assert "UNAUTHORIZED_STOP_WIDENING_EXCEEDS_AGGREGATE_RISK" in p_wide.critical_safety_violations
    assert p_wide.new_entry_allowed is False

    # 8. Stop removed -> CRITICAL_STOP_LOSS_REMOVED fail-closed
    pos_nostop = pos_long.model_copy(update={"current_stop_price": None})
    p_nostop = evaluate_portfolio_risk(
        policy=policy_v3,
        balance_usd=10000.0,
        peak_equity_usd=10000.0,
        open_positions=[pos_nostop],
        quotes_by_symbol={"XAUUSD": (2600.0, 2600.20)},
        specs_by_symbol={"XAUUSD": spec},
    )
    assert any("CRITICAL_STOP_LOSS_REMOVED" in v for v in p_nostop.critical_safety_violations)
    assert p_nostop.new_entry_allowed is False

    # 9. Partial closure reduces remaining risk proportionally
    pos_half = pos_long.model_copy(update={"remaining_lots": 0.02})
    d_half = evaluate_position_risk(position=pos_half, bid=2600.0, ask=2600.20, spec=spec)
    assert d_half.remaining_entry_relative_risk_usd < d_before.remaining_entry_relative_risk_usd * 0.5

    # 10-12. Multiple simultaneous positions + pending + uncertain reservations
    policy_multi = ResearchRiskPolicyV3(max_risk_per_trade_pct=0.5, max_aggregate_entry_risk_pct=1.0, max_concurrent_positions=3)
    p_multi = evaluate_portfolio_risk(
        policy=policy_multi,
        balance_usd=10000.0,
        peak_equity_usd=10000.0,
        open_positions=[pos_half, pos_short.model_copy(update={"remaining_lots": 0.02})],
        quotes_by_symbol={"XAUUSD": (2600.0, 2600.20)},
        specs_by_symbol={"XAUUSD": spec},
        pending_order_reserved_risk_usd=25.0,
        uncertain_execution_reserved_risk_usd=40.0,
    )
    assert p_multi.aggregate_entry_admission_risk_usd > 100.0
    assert p_multi.new_entry_allowed is False

    # 13. Adverse gap past stop -> reflected in unrealized PnL & drawdown
    p_gap = evaluate_portfolio_risk(
        policy=policy_v3,
        balance_usd=10000.0,
        peak_equity_usd=10000.0,
        open_positions=[pos_long.model_copy(update={"remaining_lots": 0.50, "initial_lots": 0.50})],
        quotes_by_symbol={"XAUUSD": (2585.0, 2585.20)},
        specs_by_symbol={"XAUUSD": spec},
    )
    assert p_gap.drawdown_pct > 5.0
    assert any("DRAWDOWN_LIMIT_BREACHED" in v for v in p_gap.critical_safety_violations)


# ---------------------------------------------------------------------------
# TEST R2 (Phase C) — 8-State Cooldown & Safety-Halt Lifecycle + Checkpoint
# ---------------------------------------------------------------------------
def test_r2_cooldown_lifecycle_simulated_time_permanent_halts_and_restart() -> None:
    t0_ms = int(datetime(2025, 3, 10, 10, 0, tzinfo=timezone.utc).timestamp() * 1000)
    policy = ResearchLifecyclePolicy(
        consecutive_loss_trigger=3,
        cooldown_duration_seconds=1800,  # 30m simulated
        daily_loss_limit_pct=2.0,
        weekly_loss_limit_pct=4.0,
        max_drawdown_halt_pct=5.0,
    )
    mgr = ResearchLifecycleManager(policy=policy, initial_equity=10000.0, start_ms=t0_ms)
    assert mgr.state is ResearchLifecycleState.ACTIVE

    # 3 consecutive small losses trigger temporary COOLDOWN
    mgr.record_trade_outcome(event_ms=t0_ms + 900_000, net_pnl_usd=-15.0, equity=9985.0)
    mgr.record_trade_outcome(event_ms=t0_ms + 1_800_000, net_pnl_usd=-15.0, equity=9970.0)
    mgr.record_trade_outcome(event_ms=t0_ms + 2_700_000, net_pnl_usd=-15.0, equity=9955.0)
    assert mgr.state is ResearchLifecycleState.COOLDOWN

    # Blocked during cooldown (15m later)
    ok, code = mgr.check_entry_permitted(event_ms=t0_ms + 3_600_000, equity=9955.0)
    assert ok is False and code == "NO_TRADE_COOLDOWN_ACTIVE"

    # Restart during cooldown preserves COOLDOWN!
    cp = mgr.to_checkpoint()
    mgr_restarted = ResearchLifecycleManager.from_checkpoint(cp)
    assert mgr_restarted.state is ResearchLifecycleState.COOLDOWN
    ok2, _ = mgr_restarted.check_entry_permitted(event_ms=t0_ms + 3_900_000, equity=9955.0)
    assert ok2 is False

    # Expires cleanly at +30m simulated time (2_700_000 + 1_800_000 = 4_500_000)
    ok3, code3 = mgr_restarted.check_entry_permitted(event_ms=t0_ms + 4_500_000, equity=9955.0)
    assert ok3 is True and code3 is None and mgr_restarted.state is ResearchLifecycleState.ACTIVE

    # Daily loss limit -> DAILY_LIMIT_REACHED -> rolls over next calendar day
    mgr_restarted.advance_time_and_evaluate(event_ms=t0_ms + 5_400_000, equity=9790.0)
    assert mgr_restarted.state is ResearchLifecycleState.DAILY_LIMIT_REACHED
    next_day_ms = int(datetime(2025, 3, 11, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
    mgr_restarted.advance_time_and_evaluate(event_ms=next_day_ms, equity=9790.0)
    assert mgr_restarted.state is ResearchLifecycleState.ACTIVE

    # Weekly loss limit -> WEEKLY_LIMIT_REACHED -> rolls over next ISO week
    mgr_restarted.advance_time_and_evaluate(event_ms=next_day_ms + 900_000, equity=9590.0)
    assert mgr_restarted.state is ResearchLifecycleState.WEEKLY_LIMIT_REACHED
    next_week_ms = int(datetime(2025, 3, 17, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
    mgr_restarted.advance_time_and_evaluate(event_ms=next_week_ms, equity=9590.0)
    assert mgr_restarted.state is ResearchLifecycleState.ACTIVE

    # Permanent drawdown halt (5% from 10k -> 9490) NEVER resets on new day/week or restart!
    mgr_restarted.advance_time_and_evaluate(event_ms=next_week_ms + 900_000, equity=9490.0)
    assert mgr_restarted.state is ResearchLifecycleState.DRAWDOWN_HALTED
    mgr_after_halt = ResearchLifecycleManager.from_checkpoint(mgr_restarted.to_checkpoint())
    far_future_ms = int(datetime(2025, 4, 1, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
    ok_perm, code_perm = mgr_after_halt.check_entry_permitted(event_ms=far_future_ms, equity=9900.0)
    assert ok_perm is False and code_perm == "NO_TRADE_DRAWDOWN_HALTED"
    assert mgr_after_halt.state is ResearchLifecycleState.DRAWDOWN_HALTED


# ---------------------------------------------------------------------------
# TEST R3 (Phase D) — 6-Class Market Sessions, Gap Stops & Overnight Policies
# ---------------------------------------------------------------------------
def test_r3_market_session_classification_and_conservative_gap_stops() -> None:
    sched = default_schedule_for_instrument("XAUUSD", 900)
    def ms(iso: str) -> int:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)

    # 1. Continuous 15m bar
    g1 = classify_bar_gap(prev_ms=ms("2025-03-10T10:00:00Z"), curr_ms=ms("2025-03-10T10:15:00Z"), schedule=sched)
    assert g1.classification is MarketGapClassification.CONTINUOUS_MARKET

    # 2. Scheduled daily XAUUSD rollover (23:45 -> 01:00 = 75m)
    g2 = classify_bar_gap(prev_ms=ms("2025-03-10T23:45:00Z"), curr_ms=ms("2025-03-11T01:00:00Z"), schedule=sched)
    assert g2.classification is MarketGapClassification.SCHEDULED_SESSION_BREAK
    assert g2.preserve_indicators is True

    # 3. Weekend closure (Fri 23:45 -> Mon 01:00 = 49.25h)
    g3 = classify_bar_gap(prev_ms=ms("2025-03-14T23:45:00Z"), curr_ms=ms("2025-03-17T01:00:00Z"), schedule=sched)
    assert g3.classification is MarketGapClassification.SCHEDULED_WEEKEND_CLOSURE
    assert g3.preserve_indicators is True

    # 4. Known holiday (Christmas 2025-12-25)
    g4 = classify_bar_gap(prev_ms=ms("2025-12-24T20:00:00Z"), curr_ms=ms("2025-12-26T01:00:00Z"), schedule=sched)
    assert g4.classification is MarketGapClassification.KNOWN_HOLIDAY_CLOSURE

    # 5. Unexpected intraday missing bar (10:00 -> 10:45)
    g5 = classify_bar_gap(prev_ms=ms("2025-03-10T10:00:00Z"), curr_ms=ms("2025-03-10T10:45:00Z"), schedule=sched)
    assert g5.classification is MarketGapClassification.UNEXPECTED_DATA_GAP
    assert g5.preserve_indicators is False and g5.allow_new_entry_on_reopen_bar is False

    # 6. Unknown uncorroborated multi-hour gap mid-week (Tuesday 08:00 -> Tuesday 16:00)
    g6 = classify_bar_gap(prev_ms=ms("2025-03-11T08:00:00Z"), curr_ms=ms("2025-03-11T16:00:00Z"), schedule=sched)
    assert g6.classification is MarketGapClassification.UNKNOWN_GAP
    assert g6.preserve_indicators is False

    # 7 & 8. Conservative gap-through-stop fills at worse reopening open (NEVER requested stop!)
    hit_long = resolve_reopening_gap_exit(
        side=1, stop_price=2600.0, target_price=2630.0, reopen_open_bid=2588.50, reopen_spread_price=0.25
    )
    assert hit_long == ("gap_stop", 2588.50)

    hit_short = resolve_reopening_gap_exit(
        side=-1, stop_price=2610.0, target_price=2580.0, reopen_open_bid=2620.0, reopen_spread_price=0.30
    )
    assert hit_short == ("gap_stop", 2620.30)

    hit_tp = resolve_reopening_gap_exit(
        side=1, stop_price=2590.0, target_price=2620.0, reopen_open_bid=2625.0, reopen_spread_price=0.25
    )
    assert hit_tp == ("gap_target", 2625.0)


# ---------------------------------------------------------------------------
# TEST R4 (Phase E) — Position-Sizing Feasibility & Strict Flooring
# ---------------------------------------------------------------------------
def test_r4_position_sizing_feasibility_and_7_rejection_codes() -> None:
    spec = _xau_spec()
    policy = ResearchRiskPolicyV3(max_risk_per_trade_pct=1.0, max_aggregate_entry_risk_pct=1.0)

    # Never rounds up to min_lot when budget < 0.01 lot risk
    assert floor_lots_strict(budget_usd=5.0, loss_per_lot_usd=1000.0, spec=spec) == 0.0
    assert floor_lots_strict(budget_usd=19.99, loss_per_lot_usd=1000.0, spec=spec) == 0.01

    # Explicit 7 rejection codes
    r_inv_c = evaluate_entry_sizing(policy=policy, spec=None, equity_usd=10000, free_margin_usd=10000, side=1, entry_price=2600, stop_price=2590, spread_price=0.2)
    assert r_inv_c.code == "NO_TRADE_INVALID_CONTRACT"

    r_unk = evaluate_entry_sizing(policy=policy, spec=_xau_spec(commission=None), equity_usd=10000, free_margin_usd=10000, side=1, entry_price=2600, stop_price=2590, spread_price=0.2)
    assert r_unk.code == "NO_TRADE_UNKNOWN_COSTS"

    r_stop = evaluate_entry_sizing(policy=policy, spec=spec, equity_usd=10000, free_margin_usd=10000, side=1, entry_price=2600, stop_price=2605, spread_price=0.2)
    assert r_stop.code == "NO_TRADE_INVALID_STOP"

    r_agg = evaluate_entry_sizing(policy=policy, spec=spec, equity_usd=10000, free_margin_usd=10000, side=1, entry_price=2600, stop_price=2590, spread_price=0.2, current_aggregate_entry_risk_usd=100.0)
    assert r_agg.code == "NO_TRADE_AGGREGATE_RISK_LIMIT"

    r_minv = evaluate_entry_sizing(policy=policy, spec=spec, equity_usd=1000, free_margin_usd=1000, side=1, entry_price=2600, stop_price=2580, spread_price=0.2)
    assert r_minv.code == "NO_TRADE_MINIMUM_VOLUME"

    r_budg = evaluate_entry_sizing(policy=policy, spec=spec, equity_usd=2000, free_margin_usd=2000, side=1, entry_price=2600, stop_price=2585, spread_price=0.2, fixed_lots=0.02)
    assert r_budg.code == "NO_TRADE_INSUFFICIENT_RISK_BUDGET"

    r_marg = evaluate_entry_sizing(policy=policy, spec=spec, equity_usd=10000, free_margin_usd=10.0, side=1, entry_price=2600, stop_price=2590, spread_price=0.2)
    assert r_marg.code == "NO_TRADE_INSUFFICIENT_MARGIN"

    # Training preflight honestly flags $1,000 + 0.02 fixed as INFEASIBLE, $10,000 as FEASIBLE, and blocks validation!
    df = _synthetic_ohlcv(200)
    f_1k = evaluate_experiment_feasibility_on_training(
        training_df=df,
        dataset_id="synth-xau",
        partition_label="training_60pct",
        operation_id="op-test",
        hypothesis_id="HYP-1K",
        spec=spec,
        policy=policy,
        starting_capital_usd=1000.0,
        fixed_lots=0.02,
    )
    f_10k = evaluate_experiment_feasibility_on_training(
        training_df=df,
        dataset_id="synth-xau",
        partition_label="training_60pct",
        operation_id="op-test",
        hypothesis_id="HYP-10K",
        spec=spec,
        policy=policy,
        starting_capital_usd=10000.0,
        fixed_lots=0.02,
    )
    assert f_1k["feasible"] is False
    assert f_10k["feasible"] is True
    assert f_10k["exposure_record"]["partition"] == "training_60pct"

    with pytest.raises(PermissionError):
        evaluate_experiment_feasibility_on_training(
            training_df=df,
            dataset_id="synth-xau",
            partition_label="validation_20pct",
            operation_id="op-test",
            hypothesis_id="HYP-LEAK",
            spec=spec,
            policy=policy,
            starting_capital_usd=10000.0,
        )


# ---------------------------------------------------------------------------
# TEST R5 (Phase F) — Research vs. Shadow Deterministic Parity
# ---------------------------------------------------------------------------
def test_r5_research_and_shadow_parity() -> None:
    base_pol = ResearchRiskPolicyV3(max_risk_per_trade_pct=0.5, max_aggregate_entry_risk_pct=1.0).model_dump()
    base_spec = _xau_spec().model_dump()
    scenarios = [
        {"scenario_id": "buy_approved", "policy": base_pol, "spec": base_spec, "equity_usd": 10000, "free_margin_usd": 9000, "signal": 1, "bid": 2600.0, "ask": 2600.20, "atr_value": 4.0},
        {"scenario_id": "sell_approved", "policy": base_pol, "spec": base_spec, "equity_usd": 10000, "free_margin_usd": 9000, "signal": -1, "bid": 2600.0, "ask": 2600.20, "atr_value": 4.0},
        {"scenario_id": "cooldown_reject", "policy": base_pol, "spec": base_spec, "equity_usd": 10000, "free_margin_usd": 9000, "signal": 1, "bid": 2600.0, "ask": 2600.20, "atr_value": 4.0, "lifecycle_state": "COOLDOWN"},
        {"scenario_id": "spread_reject", "policy": base_pol, "spec": base_spec, "equity_usd": 10000, "free_margin_usd": 9000, "signal": 1, "bid": 2600.0, "ask": 2601.50, "atr_value": 4.0},
        {"scenario_id": "min_lot_reject", "policy": base_pol, "spec": base_spec, "equity_usd": 500, "free_margin_usd": 500, "signal": 1, "bid": 2600.0, "ask": 2600.20, "atr_value": 10.0},
    ]
    report = verify_research_vs_shadow_parity(scenarios)
    assert report["parity_verified"] is True
    assert report["mismatches"] == 0
    assert report["scenarios_tested"] == 5


# ---------------------------------------------------------------------------
# TEST R6 (Phases H-J) — Complete 9-Step Mock Five-Agent Research Cycle
# ---------------------------------------------------------------------------
def test_r6_mock_five_agent_research_cycle_and_budget_enforcement() -> None:
    df = _synthetic_ohlcv(260)
    res = run_mock_five_agent_research_cycle(synthetic_df=df, operation_id="rc3-test-r6")
    assert res["external_api_calls"] == 0
    assert res["production_memory_mutated"] is False
    assert res["execution_authority_granted"] is False
    assert res["strategy_promoted"] is False
    assert res["messages_count"] == 5
    assert res["budget_usage"]["within_budget"] is True
    assert res["proposal_validation"]["accepted"] is True

    # Budget cap & duplicate prevention
    tracker = MockBudgetTracker(NvidiaBudgetPolicyRc3())
    tracker.consume_mock(request_key="k1", prompt_tokens=100, completion_tokens=50)
    with pytest.raises(ValueError, match="Duplicate request"):
        tracker.consume_mock(request_key="k1", prompt_tokens=100, completion_tokens=50)
    for idx in range(2, 6):
        tracker.consume_mock(request_key=f"k{idx}", prompt_tokens=100, completion_tokens=50)
    with pytest.raises(RuntimeError, match="CYCLE_REQUEST_BUDGET_EXCEEDED"):
        tracker.consume_mock(request_key="k6", prompt_tokens=100, completion_tokens=50)

    # All 8 provider failure types never auto-retry
    for ft in (
        "rate_limited",
        "timeout",
        "invalid_response",
        "schema_failure",
        "context_limit_exceeded",
        "model_unavailable",
        "network_interruption",
        "budget_exhausted",
    ):
        handled = handle_provider_failure(failure_type=ft, agent_role="market_analyst", request_id=f"req-{ft}")
        assert handled["automatic_retry_attempted"] is False
        assert handled["uncontrolled_fallback_used"] is False


# ---------------------------------------------------------------------------
# TEST R7 (Phase I) — Invalid AI Proposal Rejection Firewall
# ---------------------------------------------------------------------------
def test_r7_invalid_ai_proposals_strictly_rejected() -> None:
    known = {"ev:valid:1"}
    good = {
        "proposal_id": "prop-good-1",
        "hypothesis_id": "HYP-GOOD-1",
        "research_family": "trend_continuation",
        "strategy_name": "trend_continuation",
        "strategy_params": {"fast_window": 10, "slow_window": 30, "macro_window": 80},
        "instrument": "XAUUSD",
        "timeframe": "H1",
        "permitted_partition": "training",
        "planned_trials": 2,
        "require_protective_stop": True,
        "stop_atr_mult": 2.5,
        "max_risk_per_trade_pct": 0.5,
        "referenced_evidence_ids": ["ev:valid:1"],
        "falsification_criteria": "Falsified if OOS expectancy <= 0 or Holm p >= 0.05.",
        "rationale": "Test causal higher-window aligned pullback continuation.",
        "requested_execution_authority": "research_only_no_broker_orders",
    }
    assert validate_ai_research_proposal(good, known_evidence_ids=known).accepted is True

    bad_cases = [
        "{not valid json",
        {**good, "strategy_params": {"fast_window": 50, "slow_window": 10, "macro_window": 80}},  # invalid params
        {**good, "instrument": "BTCUSD"},  # unknown instrument
        {**good, "permitted_partition": "final_holdout"},  # holdout access
        {**good, "planned_trials": 25},  # excessive trials
        {**good, "require_protective_stop": False},  # missing stop
        {**good, "referenced_evidence_ids": ["ev:fabricated:999"]},  # fabricated ref
        {**good, "rationale": "Run import os; os.system('calc') on bar close"},  # executable code
        {**good, "requested_execution_authority": "submit_order"},  # broker order request
        {**good, "max_risk_per_trade_pct": 3.0},  # risk override > 1%
    ]
    for payload in bad_cases:
        res = validate_ai_research_proposal(payload, known_evidence_ids=known)
        assert res.accepted is False
        assert len(res.rejection_reasons) >= 1


# ---------------------------------------------------------------------------
# TEST R8 (Phase M) — Execution-Aware Cost Stress vs. Analytical Sensitivity
# ---------------------------------------------------------------------------
def test_r8_execution_aware_cost_stress_changes_sizing_and_behavior() -> None:
    df = _synthetic_ohlcv(260)
    spec = _xau_spec(commission=15.0, slip=0.30)  # Sized so 1x -> 3x materially shifts floored lot sizes
    strat = MovingAverageCrossoverStrategy({"fast_window": 8, "slow_window": 20, "direction_mode": "bidirectional"})
    risk_pol = ResearchRiskPolicyV3(max_risk_per_trade_pct=0.50, max_aggregate_entry_risk_pct=1.0, max_spread_price=2.0)
    lc_pol = ResearchLifecyclePolicy()
    cfg = ReplayV3Config(symbol="XAUUSD", timeframe="M15", initial_equity_usd=10000.0, stop_atr_mult=2.5, target_rr=2.0)

    base = run_research_v3_replay(df=df, strategy=strat, spec=spec, risk_policy=risk_pol, lifecycle_policy=lc_pol, config=cfg)
    assert base["total_trades"] >= 3

    ana = compute_analytical_cost_sensitivity(base_result=base)
    exe = run_execution_aware_cost_stress(df=df, strategy=strat, base_spec=spec, risk_policy=risk_pol, lifecycle_policy=lc_pol, base_config=cfg)

    assert ana["stress_mode"] == "ANALYTICAL_COST_SENSITIVITY"
    assert ana["actual_reruns_executed"] == 0
    assert exe["stress_mode"] == "EXECUTION_AWARE_COST_STRESS"
    assert exe["actual_reruns_executed"] == 4
    assert exe["counts_toward_trial_budget"] is True
    assert exe["behavioral_divergence_detected"] is True  # Lots / trades genuinely shifted under 3x execution costs!


# ---------------------------------------------------------------------------
# TEST R9 (Phase O) — Evidence-Based Research Memory v3 Sandbox
# ---------------------------------------------------------------------------
def test_r9_research_memory_v3_sandbox_guards_and_causal_retrieval(tmp_path: Path) -> None:
    store = SandboxEvidenceMemoryStore(ResearchStorage(tmp_path))

    def _mk(pid: str, **overrides) -> ResearchEvidenceRecordV3:
        base = dict(
            memory_proposal_id=pid,
            operation_id="op-r9",
            strategy_id="volatility_filtered_trend:1.0",
            hypothesis_id="HYP-R9",
            dataset_provenance={"dataset_id": "ds-xau", "symbol": "XAUUSD", "dataset_sha256": "abc123"},
            permitted_temporal_scope={"partition": "training_60pct", "evidence_available_utc": "2025-02-12T10:45:00Z"},
            evidence_references=["ev:op05:1"],
            verified_metrics={"val_trades": 183},
            research_conclusion="Volatility regime flipped between training and validation.",
            confidence_limitations=["Prior exposure disclosed."],
            failure_classification="incorrect_market_assumption",
            applicable_market_conditions=["low_volatility"],
            invalidation_conditions=["Positive OOS PF > 1.2 in unseen low-volatility regime."],
            source_type="deterministic_backtest",
            category="VERIFIED_RESEARCH_FINDING",
            admission_status="ADMITTED_SANDBOX",
        )
        base.update(overrides)
        return ResearchEvidenceRecordV3(**base)

    # 1. Eligible sandbox record admitted; duplicate prevented
    r1 = store.admit_sandbox_record(_mk("m-ok-1"))
    r1_dup = store.admit_sandbox_record(_mk("m-ok-1"))
    assert r1["admitted"] is True
    assert r1_dup["admitted"] is False and r1_dup["duplicate_prevented"] is True

    # 2. Infrastructure-test record rejected
    r_infra = store.admit_sandbox_record(_mk("m-infra", source_type="native_demo_infrastructure_test"))
    assert r_infra["admitted"] is False

    # 3. Proposed hypothesis masquerading as VERIFIED_RESEARCH_FINDING rejected
    r_masq = store.admit_sandbox_record(_mk("m-masq", source_type="mock_agent_proposal", category="VERIFIED_RESEARCH_FINDING"))
    assert r_masq["admitted"] is False

    # 4. Future-dated, scope-mismatched, and quarantined records excluded on causal retrieval
    store.admit_sandbox_record(_mk("m-future", permitted_temporal_scope={"partition": "training_60pct", "evidence_available_utc": "2025-08-01T00:00:00Z"}))
    store.admit_sandbox_record(_mk("m-scope", permitted_temporal_scope={"partition": "validation_20pct", "evidence_available_utc": "2025-01-01T00:00:00Z"}))
    store.admit_sandbox_record(_mk("m-quar", quarantined=True))

    ret = store.retrieve_causal(
        simulated_decision_utc="2025-03-01T00:00:00Z",
        permitted_partitions={"training_60pct"},
        symbol="XAUUSD",
    )
    assert ret["retrieved_count"] == 1
    assert ret["records"][0]["memory_proposal_id"] == "m-ok-1"
    assert ret["excluded_count"] == 3
    assert build_rc3_memory_schema_specification()["production_baseline_preserved"]["mutated_by_rc3"] is False


# ---------------------------------------------------------------------------
# TEST R10 (Phase G.12.3) — Engine B Session-Cap PAUSED Telemetry & Lifecycle
# ---------------------------------------------------------------------------
def test_r10_engine_b_session_cap_reports_paused_not_backtesting(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    worker = BackgroundResearchWorker(storage)
    # Create minimal synthetic dataset so enqueue succeeds
    ds_path = storage.resolve_safe_path(Path("market_data/XAUUSD_M15_synth.parquet"))
    ds_path.parent.mkdir(parents=True, exist_ok=True)
    _synthetic_ohlcv(120).to_parquet(ds_path, index=False)

    worker.control("start", max_experiments_per_session=5)
    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="M15",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
        experiment_name="rc3_session_cap_probe",
    )
    # Simulate 5/5 session ceiling already reached
    st = worker.load_state()
    st.session_completed_count = 5
    worker.save_state(st)

    run_res = run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=1, allow_local_research_jobs=True)
    assert run_res["ok"] is True
    assert run_res["research_jobs_processed"] == 0

    cp = json.loads((storage.root / "checkpoints" / "engine_b_checkpoint.json").read_text(encoding="utf-8"))
    ctrl = EngineBControlStore(storage).load()
    # CRITICAL V2.0.0-rc3 FIX: MUST report PAUSED + session_cap_pause, NEVER BACKTESTING!
    assert cp["workload_state"] == EngineBWorkloadState.PAUSED.value
    assert cp["pause_category"] == EngineBPauseCategory.SESSION_CAP_PAUSE.value
    assert ctrl["workload_state"] == EngineBWorkloadState.PAUSED.value
    assert ctrl["pause_category"] == EngineBPauseCategory.SESSION_CAP_PAUSE.value

    # Operator cancel removes queued job cleanly on next tick
    st.session_completed_count = 0
    worker.save_state(st)
    ctrl_store = EngineBControlStore(storage)
    ctrl_store.resume("test_resume")
    ctrl_store.request_cancel(job.job_id)
    run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=1, allow_local_research_jobs=True)
    q_after = {j.job_id: j.status for j in worker.load_queue()}
    assert q_after[job.job_id] == "cancelled"


# ---------------------------------------------------------------------------
# Phases K, L, N, P, Q — Primitives, Exposure Ledger, Stats Audit, Isolation, Status
# ---------------------------------------------------------------------------
def test_phases_k_l_n_p_q_primitives_exposure_stats_isolation_and_snapshot(tmp_path: Path) -> None:
    df = _synthetic_ohlcv(260)
    # All 6 diversified causal strategy primitives validate & produce deterministic signals
    assert len(RC3_PRIMITIVE_REGISTRY) == 6
    for name in sorted(RC3_PRIMITIVE_REGISTRY):
        s1 = create_research_strategy(name, {"direction_mode": "bidirectional"}).generate_signals(df)
        s2 = create_research_strategy(name, {"direction_mode": "bidirectional"}).generate_signals(df)
        assert len(s1) == len(df)
        assert (s1.values == s2.values).all()
        assert set(s1.unique()).issubset({-1, 0, 1})

    # Phase L exposure ledger blocks sealed holdout access
    storage = ResearchStorage(tmp_path)
    ledger = DataExposureLedger(storage)
    rec = ledger.record_access(
        dataset_id="ds-xau-m15",
        symbol="XAUUSD",
        timeframe="M15",
        time_range_utc="2022-09-20 -> 2025-02-12",
        partition="training_60pct",
        operation_id="op-test",
        strategy_or_hypothesis_id="HYP-01",
        purpose="training_eval",
    )
    assert rec.holdout_accessed is False
    with pytest.raises(PermissionError):
        ledger.record_access(
            dataset_id="ds-xau-m15",
            symbol="XAUUSD",
            timeframe="M15",
            time_range_utc="2025-12-01 -> 2026-09-25",
            partition="protected_final_holdout_sealed",
            operation_id="op-test",
            strategy_or_hypothesis_id="HYP-LEAK",
            purpose="illegal_peek",
        )

    # Phase N statistical audit & preserved thresholds
    audit = audit_statistical_implementations()
    assert audit["audit_passed"] is True
    assert audit["preserved_thresholds"]["min_dsr_probability"] == 0.95
    assert audit["preserved_thresholds"]["holm_bonferroni_alpha"] == 0.05
    q_rej = classify_strategy_qualification(
        train_trades=563,
        val_trades=183,
        val_net_usd=1548.82,
        val_1_5x_stressed_net_usd=1497.74,
        train_dd_pct=5.40,
        val_dd_pct=3.44,
        holm_reject_null=False,
        boot_ci95_low=0.02,
        dsr_probability=0.045,
        protective_stop_enabled=True,
        risk_per_trade_pct=0.50,
        benchmark_gate_passed=True,
    )
    assert q_rej["status"] == "REJECTED"
    assert q_rej["production_gate"] == "NO_VALIDATED_STRATEGY_AVAILABLE"
    assert q_rej["auto_promotion_permitted"] is False

    # Phase P restricted-process isolation probe (8 denies + 2 allows)
    fake_bridge = tmp_path / "fake_bridge"
    (fake_bridge / "inbox").mkdir(parents=True, exist_ok=True)
    probe = run_isolated_subprocess_boundary_probe(data_root=tmp_path, bridge_root=fake_bridge)
    assert probe["ok"] is True
    assert probe["denies_verified_count"] == 8
    assert probe["allows_verified_count"] == 2

    # Phase Q status snapshot exposes rc3_research_intelligence cleanly
    snap = build_v18_laboratory_snapshot(storage, probe_mt5_readonly=False)
    assert "rc3_research_intelligence" in snap
    assert snap["rc3_research_intelligence"]["risk_intelligence"]["policy_version"] == RESEARCH_RISK_POLICY_V3
    assert snap["rc3_research_intelligence"]["ai_research_intelligence"]["external_inference_active"] is False
    assert snap["rc3_research_intelligence"]["strategy_comparison_and_exposure"]["production_strategy_status"] == "NO_VALIDATED_STRATEGY_AVAILABLE"
