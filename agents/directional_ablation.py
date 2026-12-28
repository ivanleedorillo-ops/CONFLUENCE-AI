"""CONFLUENCE AI V1.6.1 — Controlled Four-Arm Deterministic Directional & Causal ATR Ablation Runner.

NON-NEGOTIABLE SCIENTIFIC & SAFETY INVARIANTS:
  - Strictly deterministic (`provider='local_deterministic'`, 0 external NVIDIA requests, 0 tokens, 0 grants).
  - Permanently research & simulation only (`broker_orders_prohibited=True`).
  - Enforces physical chronological pre-exposure slicing (`chronological_pre_exposure_60_20_20`)
    and keeps the final 20% protected holdout LOCKED (`holdout_evaluated=False`).
  - Pre-registers primary & secondary hypotheses in HypothesisLedgerStore BEFORE running any new arm.
  - Halts immediately if Arm 1 fails exact baseline regression verification (when baseline expectations supplied).
  - Selects Arm 4's causal ATR stop-loss multiplier STRICTLY on the training partition using the
    predeclared rule — NEVER peeks at the validation partition during parameter selection.
  - Preserves all existing original memory records byte-for-byte; appends new findings with strict
    training (`in_sample_safe`) vs validation (`validation_only`) separation.
"""

from __future__ import annotations

import math
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from agents.hypothesis_ledger import HypothesisLedgerStore
from agents.learning_framework import build_four_arm_gold_exploratory_plan
from agents.memory import ResearchMemoryStore
from agents.multiple_testing import (
    TrialRegistryStore,
    compute_deflated_sharpe_ratio,
    compute_holm_adjusted_tests,
)
from agents.strategy_lineage import (
    StrategyLineageRegistry,
    compute_canonical_experiment_fingerprint,
    compute_strategy_spec_id,
)
from backtesting import ENGINE_VERSION
from backtesting.benchmarks import compute_calmar_ratio, evaluate_benchmark_relative
from backtesting.financing import (
    FinancingScenarioConfig,
    count_rollover_nights,
    evaluate_financing_sensitivity,
)
from backtesting.models import BacktestConfig, BacktestResult, CostModel, RiskConfig, TradeRecord
from backtesting.reporting import _compute_annualized_metrics, _compute_span_days
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import (
    run_cost_sensitivity,
    run_three_way_evaluation,
    run_walk_forward_validation,
)
from engine.config import get_instrument_spec
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    build_evaluation_manifest_and_slice,
)
from engine.features.regime_features import extract_causal_regime_features
from engine.storage import ResearchStorage

V161_REPORT_REL_PATH = Path("experiments/v161_four_arm_gold_ablation_report.json")

# Predeclared financing sensitivity scenarios (strictly labeled hypothetical — NEVER historical broker rates!)
V161_FINANCING_SCENARIOS: tuple[FinancingScenarioConfig, ...] = (
    FinancingScenarioConfig(
        mode="disabled_baseline",
        scenario_label="baseline_unmodeled_0_swap",
        long_daily_swap_usd_per_lot=0.0,
        short_daily_swap_usd_per_lot=0.0,
        rollover_hour_utc=21,
        triple_swap_weekday=2,
    ),
    FinancingScenarioConfig(
        mode="sensitivity_scenario",
        scenario_label="hypothetical_mild_gold_carry_long_neg8_short_pos2",
        long_daily_swap_usd_per_lot=-8.0,
        short_daily_swap_usd_per_lot=2.0,
        rollover_hour_utc=21,
        triple_swap_weekday=2,
    ),
    FinancingScenarioConfig(
        mode="sensitivity_scenario",
        scenario_label="hypothetical_moderate_gold_carry_long_neg18_short_pos4",
        long_daily_swap_usd_per_lot=-18.0,
        short_daily_swap_usd_per_lot=4.0,
        rollover_hour_utc=21,
        triple_swap_weekday=2,
    ),
    FinancingScenarioConfig(
        mode="sensitivity_scenario",
        scenario_label="hypothetical_severe_two_sided_carry_long_neg30_short_neg10",
        long_daily_swap_usd_per_lot=-30.0,
        short_daily_swap_usd_per_lot=-10.0,
        rollover_hour_utc=21,
        triple_swap_weekday=2,
    ),
)

# Authoritative V1.5.1 / V1.5.3 regression expectations for XAUUSD H1 v2 Arm 1
XAUUSD_H1_V2_BASELINE_REGRESSION: dict[str, Any] = {
    "combined_net_profit": 1541.98,
    "combined_trades": 406,
    "combined_profit_factor": 1.185082,
    "combined_max_drawdown_pct": 10.8545,
    "standalone_training_net": -79.98,
    "standalone_validation_net": 1571.44,
    "validation_passive_benchmark_net": 2531.42,
    "holdout_evaluated": False,
}


def _downsample_equity_curve(result: BacktestResult, max_points: int = 240) -> list[dict[str, Any]]:
    """Deterministically downsample equity/drawdown series preserving first, last, and peak-DD points."""
    curve = result.equity_curve
    n = len(curve)
    if n == 0:
        return []
    if n <= max_points:
        idxs = list(range(n))
    else:
        step = (n - 1) / float(max_points - 1)
        idx_set = {int(round(i * step)) for i in range(max_points)}
        idx_set.add(0)
        idx_set.add(n - 1)
        # Preserve exact maximum drawdown point for visual accuracy
        worst_idx = max(range(n), key=lambda k: curve[k].drawdown_pct)
        idx_set.add(worst_idx)
        idxs = sorted(idx_set)
    return [
        {
            "t": curve[k].timestamp_utc[:10],
            "ts": curve[k].timestamp_utc,
            "equity": round(curve[k].equity, 2),
            "dd_pct": round(curve[k].drawdown_pct, 4),
        }
        for k in idxs
    ]


def _extract_daily_returns(result: BacktestResult) -> list[float]:
    """Compute calendar-day close-to-close equity returns for DSR / Holm HAC diagnostics."""
    if len(result.equity_curve) < 2:
        return []
    df_eq = pd.DataFrame(
        {
            "ts": pd.to_datetime([p.timestamp_utc for p in result.equity_curve], utc=True),
            "equity": [p.equity for p in result.equity_curve],
        }
    )
    daily = df_eq.set_index("ts")["equity"].resample("1D").last().dropna()
    if len(daily) < 2:
        return []
    rets = daily.pct_change().dropna().to_numpy(dtype=np.float64)
    return [float(x) for x in rets if math.isfinite(x)]


def atr_verdict(parent, candidate):
    """Validation veto is unconditional, including when pooled Calmar improves."""
    base, test = (arm["validation_metrics"] for arm in (parent, candidate))
    if (test["max_drawdown_pct"] >= base["max_drawdown_pct"]
            or test["net_profit_usd"] < base["net_profit_usd"]
            or (test["profit_factor"] or 0) <= 1):
        return "inconclusive", "mixed_or_failed_standalone_validation_no_promotion"
    old, new = (arm["combined_metrics"] for arm in (parent, candidate))
    if ((new["profit_factor"] or 0) > 1 and old["calmar_ratio"] is not None
            and new["calmar_ratio"] is not None and new["calmar_ratio"] > old["calmar_ratio"]):
        return "candidate_for_extended_validation", "exploratory_only_validation_gate_passed"
    return "inconclusive", "mixed_combined_evidence"


def calendar_returns(result):
    ends = {}
    for point in result.equity_curve:
        ends[pd.Timestamp(point.timestamp_utc).tz_convert("UTC").year] = point.equity
    previous = result.metrics.initial_equity
    rows = []
    for year, equity in ends.items():
        rows.append({"year": year, "ending_equity": equity,
                     "mtm_return_pct": round(100 * (equity / previous - 1), 6) if previous > 0 else None})
        previous = equity
    return rows


def _compute_annual_breakdown(trades: list[TradeRecord]) -> list[dict[str, Any]]:
    """Group completed trades by exit calendar year (UTC)."""
    by_year: dict[int, list[TradeRecord]] = {}
    for tr in trades:
        yr = pd.Timestamp(tr.exit_time_utc).tz_convert("UTC").year
        by_year.setdefault(yr, []).append(tr)
    rows: list[dict[str, Any]] = []
    for yr in sorted(by_year):
        trs = by_year[yr]
        wins = [t.net_pnl_usd for t in trs if t.net_pnl_usd > 0]
        losses = [t.net_pnl_usd for t in trs if t.net_pnl_usd < 0]
        net = round(sum(t.net_pnl_usd for t in trs), 2)
        gross_loss = abs(sum(losses))
        pf = round(sum(wins) / gross_loss, 4) if gross_loss > 0 else None
        rows.append(
            {
                "year": yr,
                "trade_count": len(trs),
                "long_trades": sum(1 for t in trs if t.direction == "long"),
                "short_trades": sum(1 for t in trs if t.direction == "short"),
                "net_profit_usd": net,
                "win_rate_pct": round((len(wins) / len(trs)) * 100.0, 2) if trs else None,
                "profit_factor": pf,
                "total_costs_usd": round(
                    sum(t.spread_cost_usd + t.slippage_cost_usd + t.commission_usd for t in trs), 2
                ),
            }
        )
    return rows


def _compute_causal_regime_breakdown(
    trades: list[TradeRecord],
    inferred_regimes: pd.DataFrame,
) -> dict[str, list[dict[str, Any]]]:
    """Attribute each trade strictly to its causal signal-bar volatility & trend regime."""
    if not trades or len(inferred_regimes) == 0:
        return {"by_volatility_regime": [], "by_trend_regime": []}

    ts_lookup = {
        pd.Timestamp(ts).tz_convert("UTC").isoformat(): (str(vol), str(trd))
        for ts, vol, trd in zip(
            inferred_regimes["timestamp_utc"],
            inferred_regimes["volatility_regime_heuristic"],
            inferred_regimes["trend_regime_heuristic"],
        )
    }

    vol_groups: dict[str, list[TradeRecord]] = {}
    trend_groups: dict[str, list[TradeRecord]] = {}
    for tr in trades:
        sig_iso = pd.Timestamp(tr.signal_time_utc).tz_convert("UTC").isoformat()
        vol_lbl, trd_lbl = ts_lookup.get(sig_iso, ("unknown_outside_map", "unknown_outside_map"))
        vol_groups.setdefault(vol_lbl, []).append(tr)
        trend_groups.setdefault(trd_lbl, []).append(tr)

    def _agg(groups: dict[str, list[TradeRecord]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for lbl in sorted(groups):
            trs = groups[lbl]
            wins = [t.net_pnl_usd for t in trs if t.net_pnl_usd > 0]
            losses = [t.net_pnl_usd for t in trs if t.net_pnl_usd < 0]
            gl = abs(sum(losses))
            out.append(
                {
                    "regime": lbl,
                    "trade_count": len(trs),
                    "net_profit_usd": round(sum(t.net_pnl_usd for t in trs), 2),
                    "win_rate_pct": round((len(wins) / len(trs)) * 100.0, 2) if trs else None,
                    "profit_factor": round(sum(wins) / gl, 4) if gl > 0 else None,
                    "avg_trade_usd": round(sum(t.net_pnl_usd for t in trs) / len(trs), 2) if trs else None,
                }
            )
        return out

    return {
        "by_volatility_regime": _agg(vol_groups),
        "by_trend_regime": _agg(trend_groups),
    }


def _compute_detailed_metrics(result: BacktestResult, df: pd.DataFrame, timeframe: str) -> dict[str, Any]:
    """Compute complete Section 11 performance metrics without fabricating unavailable values."""
    m = result.metrics
    span_days = _compute_span_days(df)
    ann = _compute_annualized_metrics(
        initial_equity=m.initial_equity,
        final_equity=m.final_equity,
        equity_curve=result.equity_curve,
        span_days=span_days,
        timeframe=timeframe,
    )
    calmar, calmar_note = compute_calmar_ratio(ann["annualized_return_pct"], m.max_drawdown_pct)

    trades = result.trades
    long_trades = [t for t in trades if t.direction == "long"]
    short_trades = [t for t in trades if t.direction == "short"]
    wins = [t.net_pnl_usd for t in trades if t.net_pnl_usd > 0]
    losses = [t.net_pnl_usd for t in trades if t.net_pnl_usd < 0]

    largest_win = round(max(wins), 4) if wins else None
    largest_loss = round(min(losses), 4) if losses else None

    total_costs = round(m.total_commission_usd + m.total_spread_cost_usd + m.total_slippage_cost_usd, 4)
    stop_loss_exits = sum(1 for t in trades if t.exit_reason == "stop_loss")
    signal_exits = sum(1 for t in trades if t.exit_reason == "signal")
    end_of_sample_exits = sum(1 for t in trades if t.exit_reason == "end_of_sample")
    risk_halt_exits = sum(1 for t in trades if t.exit_reason == "risk_halt")

    return {
        "bars_processed": int(m.bars_processed),
        "span_days": round(span_days, 2),
        "initial_equity_usd": round(m.initial_equity, 2),
        "final_equity_usd": round(m.final_equity, 2),
        "net_profit_usd": round(m.net_profit, 2),
        "total_return_pct": round(m.total_return_pct, 4),
        "annualized_return_pct": ann["annualized_return_pct"],
        "annualized_return_note": ann["annualized_return_note"],
        "max_drawdown_pct": round(m.max_drawdown_pct, 4),
        "max_drawdown_usd": round(m.max_drawdown_usd, 2),
        "trade_count": int(m.trade_count),
        "win_rate_pct": round(m.win_rate_pct, 4) if m.win_rate_pct is not None else None,
        "profit_factor": m.profit_factor,
        "sharpe_ratio": m.sharpe_ratio,
        "sortino_ratio": m.sortino_ratio,
        "calmar_ratio": calmar,
        "calmar_note": calmar_note,
        "avg_trade_usd": round(m.expectancy_usd, 4) if m.expectancy_usd is not None else None,
        "avg_win_usd": round(m.avg_win_usd, 4) if m.avg_win_usd is not None else None,
        "avg_loss_usd": round(m.avg_loss_usd, 4) if m.avg_loss_usd is not None else None,
        "largest_win_usd": largest_win,
        "largest_loss_usd": largest_loss,
        "market_exposure_pct": round(m.exposure_pct, 4),
        "long_trade_count": len(long_trades),
        "long_net_profit_usd": round(sum(t.net_pnl_usd for t in long_trades), 2),
        "short_trade_count": len(short_trades),
        "short_net_profit_usd": round(sum(t.net_pnl_usd for t in short_trades), 2),
        "total_commission_usd": round(m.total_commission_usd, 4),
        "total_spread_cost_usd": round(m.total_spread_cost_usd, 4),
        "total_slippage_cost_usd": round(m.total_slippage_cost_usd, 4),
        "total_transaction_costs_usd": total_costs,
        "exit_reason_counts": {
            "signal": signal_exits,
            "stop_loss": stop_loss_exits,
            "end_of_sample": end_of_sample_exits,
            "risk_halt": risk_halt_exits,
        },
        "risk_halted": bool(result.risk_halted),
    }


def _compute_financing_with_breakeven(
    trades: list[TradeRecord],
    *,
    symbol: str,
    direction_mode: str,
) -> dict[str, Any]:
    """Run V1.6 financing sensitivity + exact long/short rollover accounting & break-even financing rate."""
    base = evaluate_financing_sensitivity(trades, symbol=symbol, scenarios=V161_FINANCING_SCENARIOS)

    long_rollovers = 0
    long_billing_days = 0
    long_lot_days = 0.0
    short_rollovers = 0
    short_billing_days = 0
    short_lot_days = 0.0

    for tr in trades:
        evs, bdays = count_rollover_nights(
            tr.entry_time_utc,
            tr.exit_time_utc,
            rollover_hour_utc=21,
            triple_swap_weekday=2,
        )
        if tr.direction == "long":
            long_rollovers += evs
            long_billing_days += bdays
            long_lot_days += tr.lots * bdays
        else:
            short_rollovers += evs
            short_billing_days += bdays
            short_lot_days += tr.lots * bdays

    baseline_net = round(sum(t.net_pnl_usd for t in trades), 4)
    base["baseline_net_profit_usd"] = baseline_net
    total_lot_days = long_lot_days + short_lot_days

    breakeven_usd_per_lot_night: float | None = None
    breakeven_note: str
    if baseline_net <= 0.0:
        breakeven_note = "Not applicable: baseline net profit is already non-positive before overnight financing."
    elif direction_mode == "long_only" and long_lot_days > 0:
        breakeven_usd_per_lot_night = round(-baseline_net / long_lot_days, 2)
        breakeven_note = (
            f"Long-only net profit reaches $0.00 at {breakeven_usd_per_lot_night:.2f} USD/lot/billing-night "
            f"across {long_billing_days} triple-swap-adjusted billing nights ({long_rollovers} calendar rollovers)."
        )
    elif direction_mode == "short_only" and short_lot_days > 0:
        breakeven_usd_per_lot_night = round(-baseline_net / short_lot_days, 2)
        breakeven_note = (
            f"Short-only net profit reaches $0.00 at {breakeven_usd_per_lot_night:.2f} USD/lot/billing-night "
            f"across {short_billing_days} billing nights."
        )
    elif total_lot_days > 0:
        breakeven_usd_per_lot_night = round(-baseline_net / total_lot_days, 2)
        breakeven_note = (
            f"Uniform symmetric financing cost breaks even at {breakeven_usd_per_lot_night:.2f} USD/lot/billing-night "
            f"across {long_billing_days} long + {short_billing_days} short billing nights (actual carry is asymmetric)."
        )
    else:
        breakeven_note = "Not applicable: zero overnight rollover exposure."

    base["overnight_exposure"] = {
        "rollover_hour_utc": 21,
        "triple_swap_weekday": "Wednesday (weekday=2)",
        "long_rollover_events": long_rollovers,
        "long_billing_days": long_billing_days,
        "long_lot_billing_days": round(long_lot_days, 4),
        "short_rollover_events": short_rollovers,
        "short_billing_days": short_billing_days,
        "short_lot_billing_days": round(short_lot_days, 4),
        "breakeven_swap_usd_per_lot_per_billing_night": breakeven_usd_per_lot_night,
        "breakeven_note": breakeven_note,
    }
    return base


def _verify_arm_execution_and_sample_trades(
    result: BacktestResult,
    *,
    direction_mode: str,
    expected_lots: float,
    expected_commission_per_trade: float,
    atr_enabled: bool,
) -> dict[str, Any]:
    """Section 8 verification: directional bounds, no accidental reversals, cost reconciliation, representative trades."""
    trades = result.trades
    prohibited_longs = sum(1 for t in trades if direction_mode == "short_only" and t.direction == "long")
    prohibited_shorts = sum(1 for t in trades if direction_mode == "long_only" and t.direction == "short")

    # Verify exact commission at fixed lots & chronological non-overlap (no simultaneous conflicting positions)
    commission_mismatches = 0
    overlap_violations = 0
    immediate_reentry_after_stop = 0
    prev_exit_ts: pd.Timestamp | None = None
    prev_stop_dir: str | None = None
    prev_stop_exit_ts: pd.Timestamp | None = None

    for tr in trades:
        if abs(tr.commission_usd - expected_commission_per_trade) > 0.001:
            commission_mismatches += 1
        t_in = pd.Timestamp(tr.entry_time_utc).tz_convert("UTC")
        t_out = pd.Timestamp(tr.exit_time_utc).tz_convert("UTC")
        if prev_exit_ts is not None and t_in < prev_exit_ts:
            overlap_violations += 1
        if prev_stop_dir is not None and prev_stop_exit_ts is not None:
            # Immediate next-bar re-entry in the same direction right after a stop-out would have t_in <= prev_stop_exit + 1h
            if tr.direction == prev_stop_dir and (t_in - prev_stop_exit_ts).total_seconds() <= 3600:
                immediate_reentry_after_stop += 1
        prev_exit_ts = t_out
        if tr.exit_reason == "stop_loss":
            prev_stop_dir = tr.direction
            prev_stop_exit_ts = t_out
        else:
            prev_stop_dir = None
            prev_stop_exit_ts = None

    # Select 4 representative trades (first, largest win, largest loss, and a stop-loss exit if present)
    rep_indices: list[int] = []
    if trades:
        rep_indices.append(0)
        best_i = max(range(len(trades)), key=lambda i: trades[i].net_pnl_usd)
        worst_i = min(range(len(trades)), key=lambda i: trades[i].net_pnl_usd)
        for idx in (best_i, worst_i):
            if idx not in rep_indices:
                rep_indices.append(idx)
        stop_idxs = [i for i, t in enumerate(trades) if t.exit_reason == "stop_loss"]
        if stop_idxs and stop_idxs[0] not in rep_indices:
            rep_indices.append(stop_idxs[0])
        if (len(trades) - 1) not in rep_indices and len(rep_indices) < 5:
            rep_indices.append(len(trades) - 1)

    representatives = [trades[i].to_dict() for i in sorted(rep_indices)]

    passed = (
        prohibited_longs == 0
        and prohibited_shorts == 0
        and commission_mismatches == 0
        and overlap_violations == 0
        and immediate_reentry_after_stop == 0
    )
    return {
        "verification_passed": passed,
        "direction_mode": direction_mode,
        "prohibited_long_entries": prohibited_longs,
        "prohibited_short_entries": prohibited_shorts,
        "commission_reconciliation_mismatches": commission_mismatches,
        "expected_commission_per_trade_usd": expected_commission_per_trade,
        "expected_lots": expected_lots,
        "chronological_overlap_violations": overlap_violations,
        "immediate_post_stop_reentries": immediate_reentry_after_stop,
        "atr_stop_enabled": atr_enabled,
        "stop_loss_exits_count": sum(1 for t in trades if t.exit_reason == "stop_loss"),
        "representative_trades": representatives,
    }


def select_atr_multiplier_training_only(
    train_df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    cost_model: CostModel,
    base_risk: RiskConfig,
    candidate_multipliers: tuple[float, ...] = (2.0, 2.5, 3.0),
    min_training_trades: int = 50,
    fallback_multiplier: float = 2.5,
    random_seed: int = 42,
) -> dict[str, Any]:
    """Execute the predeclared V1.6 training-only ATR selection rule (ZERO validation access!)."""
    tester = DeterministicBacktester()
    candidates: list[dict[str, Any]] = []

    for mult in candidate_multipliers:
        rc = replace(
            base_risk,
            atr_period=14,
            stop_loss_atr_mult=float(mult),
            same_bar_ambiguity_policy="conservative_stop_first",
        )
        cfg = BacktestConfig(
            symbol=symbol,
            timeframe=timeframe,
            strategy_name="ma_crossover",
            strategy_params={"fast_window": 20, "slow_window": 60, "direction_mode": "long_only", "allow_short": False},
            cost_model=cost_model,
            risk_config=rc,
            random_seed=random_seed,
            split_label=f"v161_train_only_atr_select_{mult}x",
        )
        res = tester.run(train_df, cfg)
        m = res.metrics
        calmar_style = (
            round(m.total_return_pct / m.max_drawdown_pct, 6)
            if m.max_drawdown_pct > 1e-9
            else None
        )
        qualifies = m.trade_count >= min_training_trades and calmar_style is not None
        candidates.append(
            {
                "atr_period": 14,
                "stop_loss_atr_mult": float(mult),
                "training_net_profit_usd": round(m.net_profit, 2),
                "training_return_pct": round(m.total_return_pct, 4),
                "training_max_drawdown_pct": round(m.max_drawdown_pct, 4),
                "training_trade_count": int(m.trade_count),
                "training_stop_loss_exits": sum(1 for t in res.trades if t.exit_reason == "stop_loss"),
                "training_calmar_style_ratio": calmar_style,
                "qualifies_min_trades": qualifies,
            }
        )

    qualified = [c for c in candidates if c["qualifies_min_trades"]]
    if not qualified:
        selected_mult = fallback_multiplier
        selection_reason = f"Fallback {fallback_multiplier}x selected: no candidate reached >= {min_training_trades} training trades."
    else:
        best_val = max(float(c["training_calmar_style_ratio"]) for c in qualified)
        tied = [c for c in qualified if abs(float(c["training_calmar_style_ratio"]) - best_val) <= 1e-9]
        if len(tied) > 1:
            selected_mult = fallback_multiplier
            selection_reason = f"Tie at training Calmar-style {best_val:.6f}; fallback {fallback_multiplier}x applied."
        else:
            selected_mult = float(tied[0]["stop_loss_atr_mult"])
            selection_reason = (
                f"Selected {selected_mult}x ATR strictly on training partition (highest training Calmar-style "
                f"return/drawdown = {best_val:.6f} with {tied[0]['training_trade_count']} training trades >= {min_training_trades})."
            )

    return {
        "atr_period": 14,
        "candidate_multipliers": list(candidate_multipliers),
        "selection_partition": "training_only",
        "training_period_start_utc": pd.Timestamp(train_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
        "training_period_end_utc": pd.Timestamp(train_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
        "training_bars": int(len(train_df)),
        "validation_partition_accessed": False,
        "protected_holdout_accessed": False,
        "selection_criterion": (
            f"Highest training Calmar-style return/drawdown with >= {min_training_trades} training trades; "
            f"fallback {fallback_multiplier}x if tied."
        ),
        "selected_stop_loss_atr_mult": selected_mult,
        "selection_reason": selection_reason,
        "stop_update_semantics": "Static entry-time stop: stop_loss = entry_price - mult * Wilder_ATR_14(bar_{i-1}) computed strictly causally prior to bar_i open.",
        "gap_through_behavior": "Conservative gap-through fill at min(bar_open, stop_loss) - slippage for longs.",
        "same_bar_ambiguity_policy": "conservative_stop_first",
        "reentry_policy": "Immediate same-direction re-entry suppressed until signal leaves stopped direction.",
        "training_candidates_evaluated": candidates,
    }


def run_v161_four_arm_directional_ablation(
    *,
    storage: ResearchStorage,
    dataset_path: Path,
    dataset_uuid: str = "01a2b2dd-62da-7753-8baf-6b9eb401984a",
    expected_dataset_sha256: str | None = "26fbd6d8853f407e8f2c5d415f02df3dc8f7bf53d97618db15a319af703f58c7",
    symbol: str = "XAUUSD",
    timeframe: str = "H1",
    exclusive_cutoff_utc: str = "2026-09-28T00:00:00Z",
    enforce_xauusd_baseline_regression: bool = True,
    persist_ledgers: bool = True,
) -> dict[str, Any]:
    """Execute the authorized V1.6.1 deterministic 4-arm directional & causal ATR ablation study."""
    storage.ensure_structure()
    started_at_utc = datetime.now(timezone.utc).isoformat()
    run_id = "v161-four-arm-xauusd-h1-ablation"

    # 1. Immutable Dataset Checksum & Physical Pre-Exposure Manifest Verification (Section 4)
    resolved_ds = storage.resolve_safe_path(dataset_path)
    actual_sha = storage.compute_sha256(resolved_ds)
    if expected_dataset_sha256 and actual_sha != expected_dataset_sha256:
        raise RuntimeError(
            f"Dataset SHA-256 mismatch: expected {expected_dataset_sha256}, observed {actual_sha}."
        )

    raw_df = pd.read_parquet(resolved_ds)
    eligible_df, train_df, val_df, holdout_df, manifest = build_evaluation_manifest_and_slice(
        raw_df,
        symbol=symbol,
        timeframe=timeframe,
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        storage=storage,
        dataset_id=dataset_uuid,
        dataset_sha256=actual_sha,
        end_utc=exclusive_cutoff_utc,
        unlock_final_holdout=False,
        fail_on_holdout_exposure_overlap=False,
    )
    assert train_df is not None and val_df is not None and holdout_df is not None
    # Strictly exclude holdout_df from ALL downstream feature, regime, and backtest computation!
    combined_tv_df = pd.concat([train_df, val_df], ignore_index=True)

    spec = get_instrument_spec(symbol)
    common_cost = CostModel(
        spread_mode="bar_spread",
        slippage_points=5.0,
        commission_per_lot_round_turn=7.0,
    )
    common_risk = RiskConfig(
        initial_equity=10000.0,
        sizing_mode="fixed_lots",
        fixed_lots=0.02,
        max_drawdown_halt_pct=30.0,
        atr_period=14,
        stop_loss_atr_mult=None,
        same_bar_ambiguity_policy="conservative_stop_first",
    )
    expected_comm_per_trade = round(common_cost.commission_per_lot_round_turn * common_risk.fixed_lots, 4)

    # 2. Pre-Register Primary & Secondary Hypotheses BEFORE Executing Any New Arm (Section 6)
    predeclared_plan = build_four_arm_gold_exploratory_plan()
    hyp_store = HypothesisLedgerStore(storage)
    lineage_store = StrategyLineageRegistry(storage)
    trial_store = TrialRegistryStore(storage)
    memory_store = ResearchMemoryStore(storage)

    train_end_iso = pd.Timestamp(train_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat()
    val_end_iso = pd.Timestamp(val_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat()

    primary_hyp_uuid = "hyp-v161-xauusd-h1-directional-long-only"
    secondary_hyp_uuid = "hyp-v161-xauusd-h1-long-only-causal-atr-sl"

    verified_evidence_refs = [
        f"dataset:{dataset_uuid}",
        f"dataset_sha256:{actual_sha[:16]}",
        "memory:548bb46754fd4e3488aefbc6429f9c5c",
        "experiment:job-19ad1ece6e",
        "protocol:chronological_pre_exposure_60_20_20",
    ]
    predeclared_criteria = {
        "primary_criteria": [
            "Arm 2 (long_only) improves validation excess return vs passive long benchmark relative to Arm 1 (bidirectional), OR improves risk-adjusted Calmar/Sharpe without degrading drawdown or cost resilience.",
            "Arm 2 must remain net positive under 1.5x transaction-cost stress and avoid catastrophic drawdown (>= 20%).",
        ],
        "secondary_criteria": [
            "Arm 4 (long_only + training-selected causal ATR stop-loss) must reduce standalone validation maximum drawdown and preserve validation net relative to Arm 2 (long_only without stop-loss) without collapsing net profitability or profit factor below 1.0.",
        ],
        "epistemic_classification": "exploratory_post_hoc_not_independent_confirmation",
        "promotion_bar": "Positive net profit alone NEVER promotes a strategy; protected holdout remains locked.",
    }

    if persist_ledgers:
        if hyp_store.get(primary_hyp_uuid) is None:
            hyp_store.propose(
                hypothesis_uuid=primary_hyp_uuid,
                symbol=symbol,
                timeframe=timeframe,
                parent_experiment_ids=["job-19ad1ece6e"],
                parent_strategy_version="ma_crossover_20_60_bidirectional",
                failure_taxonomy_codes=["directional_performance_asymmetry", "benchmark_underperformance"],
                eligible_evidence_references=verified_evidence_refs,
                proposed_mechanism=(
                    "Exploratory directional ablation: restricting MA crossover 20/60 on XAUUSD H1 to long_only "
                    "may improve benchmark-relative or risk-adjusted performance by removing short-side drag "
                    "(without assuming removing losing short trades guarantees an equivalent gain)."
                ),
                explicit_assumptions=[
                    "Motivated by previously evaluated XAUUSD H1 bidirectional evidence — strictly exploratory.",
                    "Positive exploratory results cannot establish independent profitability.",
                    "Overnight gold financing/swap carry is unmodeled in core P&L and evaluated separately via sensitivity.",
                    "Protected 20% holdout remains locked throughout V1.6.1.",
                ],
                falsification_criteria=(
                    "Falsified if long_only fails to improve both validation benchmark-excess return and risk-adjusted "
                    "Calmar/max-drawdown over bidirectional baseline, or turns unprofitable under 1.5x cost stress."
                ),
                search_space_boundaries={"template": "ma_crossover", "fast_window": 20, "slow_window": 60, "direction_modes": ["bidirectional", "long_only", "short_only"]},
                primary_evaluation_metric="validation_excess_return_vs_passive_long_and_calmar",
                secondary_risk_metrics=["max_drawdown_pct", "cost_stress_1_5x_net", "walk_forward_positive_folds", "financing_breakeven"],
                estimated_experiment_cost={"provider": "local_deterministic", "external_requests": 0, "external_tokens": 0},
                evidence_availability_utc=train_end_iso,
                exploratory_only=True,
            )
            hyp_store.transition(
                primary_hyp_uuid,
                new_status="approved",
                reason="Explicitly authorized by operator in V1.6.1 Controlled Directional Research directive.",
                operator_approval_status="approved",
            )
            hyp_store.transition(
                primary_hyp_uuid,
                new_status="queued",
                reason="Queued for deterministic 4-arm execution (provider=local_deterministic).",
                linked_experiment_id=run_id,
            )

        if hyp_store.get(secondary_hyp_uuid) is None:
            hyp_store.propose(
                hypothesis_uuid=secondary_hyp_uuid,
                symbol=symbol,
                timeframe=timeframe,
                parent_experiment_ids=["job-19ad1ece6e"],
                parent_strategy_version="ma_crossover_20_60_long_only",
                failure_taxonomy_codes=["excessive_drawdown", "directional_performance_asymmetry"],
                eligible_evidence_references=verified_evidence_refs,
                proposed_mechanism=(
                    "Exploratory risk-control modification: adding a predeclared training-only causal Wilder ATR(14) "
                    "stop-loss to MA crossover 20/60 long_only may reduce downside drawdown relative to unstopped long_only."
                ),
                explicit_assumptions=[
                    "ATR multiplier is selected strictly on the 60% training partition from [2.0, 2.5, 3.0] — zero validation tuning.",
                    "Stop-loss is a falsifiable risk-control hypothesis, not a guaranteed profitability improvement.",
                    "Same-bar SL/TP ambiguity follows conservative_stop_first; gap-through fills conservatively.",
                ],
                falsification_criteria=(
                    "Falsified if causal ATR stop-loss fails to reduce maximum drawdown relative to Arm 2 (long_only) "
                    "or degrades profit factor below 1.0 / validation net profit materially without meaningful risk relief."
                ),
                search_space_boundaries={"template": "ma_crossover", "fast_window": 20, "slow_window": 60, "direction_mode": "long_only", "atr_period": 14, "candidate_multipliers": [2.0, 2.5, 3.0]},
                primary_evaluation_metric="max_drawdown_reduction_and_calmar_vs_arm_2",
                secondary_risk_metrics=["validation_net_profit_usd", "profit_factor", "stop_loss_exits_count", "cost_stress_1_5x_net"],
                estimated_experiment_cost={"provider": "local_deterministic", "external_requests": 0, "external_tokens": 0},
                evidence_availability_utc=train_end_iso,
                exploratory_only=True,
            )
            hyp_store.transition(
                secondary_hyp_uuid,
                new_status="approved",
                reason="Explicitly authorized by operator in V1.6.1 Controlled Directional Research directive.",
                operator_approval_status="approved",
            )
            hyp_store.transition(
                secondary_hyp_uuid,
                new_status="queued",
                reason="Queued for deterministic 4-arm execution after training-only ATR selection.",
                linked_experiment_id=run_id,
            )

    # 3. Extract Strictly Causal Regime Features ONCE on combined_tv_df (NEVER touches holdout!)
    regime_payload = extract_causal_regime_features(
        combined_tv_df,
        symbol=symbol,
        timeframe=timeframe,
        training_end_utc=val_end_iso,
    )
    inferred_regimes = regime_payload["inferred_regimes"]

    # 4. Execute Arm 1 FIRST & Verify Mandatory Baseline Regression Gate (Section 9)
    tester = DeterministicBacktester()

    def _run_single_arm(
        *,
        arm_id: str,
        title: str,
        mutation_type: str,
        parent_arm_id: str | None,
        direction_mode: str,
        allow_short: bool,
        risk_cfg: RiskConfig,
        is_regression_check: bool,
    ) -> tuple[dict[str, Any], BacktestResult, BacktestResult, BacktestResult]:
        params = {
            "fast_window": 20,
            "slow_window": 60,
            "direction_mode": direction_mode,
            "allow_short": allow_short,
        }
        cfg = BacktestConfig(
            symbol=symbol,
            timeframe=timeframe,
            strategy_name="ma_crossover",
            strategy_params=params,
            cost_model=common_cost,
            risk_config=risk_cfg,
            random_seed=42,
            split_label=f"v161_{arm_id}_combined",
        )
        # Continuous combined (Train + Validation ONLY; holdout physically excluded!)
        comb_res = tester.run(combined_tv_df, cfg)

        # Standalone Train + Standalone Validation (explicitly separate; holdout LOCKED!)
        three_way = run_three_way_evaluation(
            eligible_df,
            cfg,
            train_ratio=0.60,
            validation_ratio=0.20,
            evaluate_holdout=False,
            evaluation_mode_label=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            return_results=True,
        )
        train_res: BacktestResult = three_way["_results"]["train_res"]
        val_res: BacktestResult = three_way["_results"]["val_res"]

        # Detailed metrics (Section 11)
        comb_metrics = _compute_detailed_metrics(comb_res, combined_tv_df, timeframe)
        train_metrics = _compute_detailed_metrics(train_res, train_df, timeframe)
        val_metrics = _compute_detailed_metrics(val_res, val_df, timeframe)

        # Benchmarks (Section 12) on BOTH combined and validation
        comb_cost_sens = run_cost_sensitivity(combined_tv_df, cfg, multipliers=(0.5, 1.0, 1.5, 2.0))
        val_cost_sens = run_cost_sensitivity(val_df, cfg, multipliers=(0.5, 1.0, 1.5, 2.0))
        wf_res = run_walk_forward_validation(combined_tv_df, cfg, n_folds=3)

        comb_bench = evaluate_benchmark_relative(
            df=combined_tv_df,
            strategy_result=comb_res,
            base_config=cfg,
            cost_sensitivity=comb_cost_sens,
            walk_forward=wf_res,
            include_passive_short=True,
        )
        val_bench = evaluate_benchmark_relative(
            df=val_df,
            strategy_result=val_res,
            base_config=replace(cfg, split_label=f"v161_{arm_id}_validation"),
            cost_sensitivity=val_cost_sens,
            walk_forward=None,
            include_passive_short=True,
        )

        # Financing sensitivity (Section 13) on combined & validation
        comb_fin = _compute_financing_with_breakeven(
            comb_res.trades, symbol=symbol, direction_mode=direction_mode
        )
        val_fin = _compute_financing_with_breakeven(
            val_res.trades, symbol=symbol, direction_mode=direction_mode
        )

        # Annual & causal market-regime breakdowns (Section 11)
        annual_rows = _compute_annual_breakdown(comb_res.trades)
        regime_rows = _compute_causal_regime_breakdown(comb_res.trades, inferred_regimes)

        # Directional & execution verification + representative trades (Section 8)
        exec_verify = _verify_arm_execution_and_sample_trades(
            comb_res,
            direction_mode=direction_mode,
            expected_lots=risk_cfg.fixed_lots,
            expected_commission_per_trade=expected_comm_per_trade,
            atr_enabled=risk_cfg.stop_loss_atr_mult is not None,
        )

        # Identity hashes (Section 14)
        spec_id = compute_strategy_spec_id(
            strategy_name="ma_crossover",
            strategy_params=params,
            direction_mode=direction_mode,
            risk_config=asdict(risk_cfg),
        )
        exp_fp = compute_canonical_experiment_fingerprint(
            strategy_name="ma_crossover",
            strategy_params=params,
            direction_mode=direction_mode,
            engine_version=ENGINE_VERSION,
            dataset_sha256=actual_sha,
            symbol=symbol,
            timeframe=timeframe,
            evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            exclusive_cutoff_utc=exclusive_cutoff_utc,
            cost_model=asdict(common_cost),
            risk_config=asdict(risk_cfg),
            random_seed=42,
        )

        arm_dict = {
            "arm_id": arm_id,
            "title": title,
            "mutation_type": mutation_type,
            "parent_arm_id": parent_arm_id,
            "is_baseline_regression": is_regression_check,
            "strategy_name": "ma_crossover",
            "strategy_params": params,
            "risk_config": asdict(risk_cfg),
            "strategy_spec_id": spec_id,
            "canonical_experiment_fingerprint": exp_fp,
            "execution_attempt_id": f"{run_id}-{arm_id}",
            "holdout_evaluated": bool(three_way["holdout_evaluated"]),
            "combined_metrics": comb_metrics,
            "training_metrics": train_metrics,
            "validation_metrics": val_metrics,
            "validation_passive_benchmark_net_usd": round(
                float(three_way["validation_benchmark"]["metrics"]["net_profit"]), 2
            ),
            "benchmark_relative_combined": comb_bench,
            "benchmark_relative_validation": val_bench,
            "cost_sensitivity_combined": comb_cost_sens,
            "cost_sensitivity_validation": val_cost_sens,
            "financing_sensitivity_combined": comb_fin,
            "financing_sensitivity_validation": val_fin,
            "walk_forward": wf_res,
            "annual_breakdown": annual_rows,
            "annual_basis": "realized_trade_pnl_by_exit_year_utc",
            "calendar_mark_to_market": calendar_returns(comb_res),
            "causal_regime_breakdown": regime_rows,
            "execution_verification": exec_verify,
            "equity_curve_compact": _downsample_equity_curve(comb_res, max_points=220),
            "daily_returns_count": len(_extract_daily_returns(comb_res)),
        }
        return arm_dict, comb_res, train_res, val_res

    # Execute Arm 1 first
    arm1, arm1_comb_res, _, _ = _run_single_arm(
        arm_id="arm_1_baseline_bidirectional",
        title="Arm 1 — Bidirectional Baseline (MA 20/60)",
        mutation_type="baseline_root",
        parent_arm_id=None,
        direction_mode="bidirectional",
        allow_short=True,
        risk_cfg=common_risk,
        is_regression_check=True,
    )

    # Mandatory Baseline Regression Gate (Section 9)
    baseline_checks = {
        "combined_net_profit": abs(arm1["combined_metrics"]["net_profit_usd"] - XAUUSD_H1_V2_BASELINE_REGRESSION["combined_net_profit"]) <= 0.01,
        "combined_trades": arm1["combined_metrics"]["trade_count"] == XAUUSD_H1_V2_BASELINE_REGRESSION["combined_trades"],
        "combined_profit_factor": arm1["combined_metrics"]["profit_factor"] is not None and abs(float(arm1["combined_metrics"]["profit_factor"]) - XAUUSD_H1_V2_BASELINE_REGRESSION["combined_profit_factor"]) <= 1e-6,
        "combined_max_drawdown_pct": abs(arm1["combined_metrics"]["max_drawdown_pct"] - XAUUSD_H1_V2_BASELINE_REGRESSION["combined_max_drawdown_pct"]) <= 1e-4,
        "standalone_training_net": abs(arm1["training_metrics"]["net_profit_usd"] - XAUUSD_H1_V2_BASELINE_REGRESSION["standalone_training_net"]) <= 0.01,
        "standalone_validation_net": abs(arm1["validation_metrics"]["net_profit_usd"] - XAUUSD_H1_V2_BASELINE_REGRESSION["standalone_validation_net"]) <= 0.01,
        "validation_passive_benchmark_net": abs(arm1["validation_passive_benchmark_net_usd"] - XAUUSD_H1_V2_BASELINE_REGRESSION["validation_passive_benchmark_net"]) <= 0.01,
        "holdout_evaluated_false": arm1["holdout_evaluated"] is False,
    }
    baseline_regression_passed = all(baseline_checks.values())
    if enforce_xauusd_baseline_regression and not baseline_regression_passed:
        raise RuntimeError(
            f"MANDATORY BASELINE REGRESSION GATE FAILED — HALTING REMAINING ARMS: {baseline_checks}"
        )

    # 5. Predeclared Training-Only ATR Selection for Arm 4 (Section 7 — ZERO validation access!)
    atr_selection = select_atr_multiplier_training_only(
        train_df,
        symbol=symbol,
        timeframe=timeframe,
        cost_model=common_cost,
        base_risk=common_risk,
        candidate_multipliers=(2.0, 2.5, 3.0),
        min_training_trades=50,
        fallback_multiplier=2.5,
        random_seed=42,
    )
    selected_atr_mult = float(atr_selection["selected_stop_loss_atr_mult"])
    arm4_risk = replace(
        common_risk,
        atr_period=14,
        stop_loss_atr_mult=selected_atr_mult,
        same_bar_ambiguity_policy="conservative_stop_first",
    )

    # 6. Execute Arms 2, 3, and 4 sequentially
    arm2, arm2_comb_res, _, _ = _run_single_arm(
        arm_id="arm_2_directional_long_only",
        title="Arm 2 — Long-Only Directional Ablation (MA 20/60)",
        mutation_type="directional_ablation",
        parent_arm_id="arm_1_baseline_bidirectional",
        direction_mode="long_only",
        allow_short=False,
        risk_cfg=common_risk,
        is_regression_check=False,
    )
    arm3, arm3_comb_res, _, _ = _run_single_arm(
        arm_id="arm_3_directional_short_only",
        title="Arm 3 — Short-Only Directional Ablation (MA 20/60)",
        mutation_type="directional_ablation",
        parent_arm_id="arm_1_baseline_bidirectional",
        direction_mode="short_only",
        allow_short=True,
        risk_cfg=common_risk,
        is_regression_check=False,
    )
    arm4, arm4_comb_res, _, _ = _run_single_arm(
        arm_id="arm_4_long_only_causal_atr_stop",
        title=f"Arm 4 — Long-Only + Causal ATR(14) x{selected_atr_mult:.1f} Stop-Loss",
        mutation_type="simulated_stop_loss_addition",
        parent_arm_id="arm_2_directional_long_only",
        direction_mode="long_only",
        allow_short=False,
        risk_cfg=arm4_risk,
        is_regression_check=False,
    )

    arms = [arm1, arm2, arm3, arm4]
    arm_results = {
        arm1["arm_id"]: arm1_comb_res,
        arm2["arm_id"]: arm2_comb_res,
        arm3["arm_id"]: arm3_comb_res,
        arm4["arm_id"]: arm4_comb_res,
    }

    # 7. Multiple-Testing Diagnostics (Section 15 — Honest DSR & Holm HAC strictly on combined daily returns)
    daily_return_map = {aid: _extract_daily_returns(res) for aid, res in arm_results.items()}
    # Total actual non-regression strategy evaluations performed in this study = 3 new arms + 3 training-only ATR candidates = 6
    # (Plus baseline regression tracked separately!)
    new_eval_trials = 6
    dsr_by_arm: dict[str, Any] = {}
    for aid, d_rets in daily_return_map.items():
        dsr_by_arm[aid] = compute_deflated_sharpe_ratio(
            d_rets,
            num_evaluated_trials=new_eval_trials,
            min_observations=60,
        )
    holm_diag = compute_holm_adjusted_tests(daily_return_map, alpha=0.05, min_observations=30)

    # 8. Scientific Hypothesis Evaluation (Section 15 — Evidence-driven, never cherry-picked!)
    arm1_val_ex = float(arm1["benchmark_relative_validation"]["comparisons"]["vs_primary_benchmark"]["excess_return_pct"])
    arm2_val_ex = float(arm2["benchmark_relative_validation"]["comparisons"]["vs_primary_benchmark"]["excess_return_pct"])
    arm1_comb_calmar = arm1["combined_metrics"]["calmar_ratio"]
    arm2_comb_calmar = arm2["combined_metrics"]["calmar_ratio"]
    arm2_cost_15x = next((r["net_profit"] for r in arm2["cost_sensitivity_combined"] if abs(r["cost_multiplier"] - 1.5) < 1e-6), 0.0)
    arm2_improves_val_excess = arm2_val_ex > arm1_val_ex
    arm2_improves_calmar = (
        arm2_comb_calmar is not None
        and arm1_comb_calmar is not None
        and float(arm2_comb_calmar) > float(arm1_comb_calmar)
    )
    arm2_lower_dd = arm2["combined_metrics"]["max_drawdown_pct"] < arm1["combined_metrics"]["max_drawdown_pct"]
    arm2_beats_passive_val = arm2["validation_metrics"]["net_profit_usd"] > arm2["validation_passive_benchmark_net_usd"]

    if (arm2_improves_val_excess or arm2_improves_calmar) and arm2_cost_15x > 0 and arm2["combined_metrics"]["max_drawdown_pct"] < 20.0:
        primary_outcome = "candidate_for_extended_validation" if arm2_beats_passive_val else "inconclusive"
        primary_classification = (
            "supported_within_exploratory_evidence_requires_independent_validation"
            if arm2_beats_passive_val
            else "partially_supported_exploratory_still_trails_passive_benchmark_or_mixed"
        )
    else:
        primary_outcome = "falsified"
        primary_classification = "falsified_within_exploratory_evidence"

    # Secondary hypothesis: Arm 4 causal ATR stop vs Arm 2 unstopped long-only
    secondary_outcome, secondary_classification = atr_verdict(arm2, arm4)

    scientific_verdict = {
        "epistemic_classification": "exploratory_only_not_independent_confirmation",
        "independent_profitability_established": False,
        "protected_holdout_evaluated": False,
        "primary_hypothesis_uuid": primary_hyp_uuid,
        "primary_ledger_status": primary_outcome,
        "primary_verdict": primary_classification,
        "primary_evidence_summary": (
            f"Arm 2 (long_only) combined net={arm2['combined_metrics']['net_profit_usd']:+.2f} USD vs Arm 1 "
            f"(bidirectional) {arm1['combined_metrics']['net_profit_usd']:+.2f} USD; "
            f"Arm 2 validation={arm2['validation_metrics']['net_profit_usd']:+.2f} USD vs passive long benchmark "
            f"{arm2['validation_passive_benchmark_net_usd']:+.2f} USD (excess={arm2_val_ex:+.2f}% vs Arm 1 {arm1_val_ex:+.2f}%); "
            f"combined MaxDD={arm2['combined_metrics']['max_drawdown_pct']:.4f}% vs Arm 1 {arm1['combined_metrics']['max_drawdown_pct']:.4f}%; "
            f"1.5x cost net={arm2_cost_15x:+.2f} USD."
        ),
        "secondary_hypothesis_uuid": secondary_hyp_uuid,
        "secondary_ledger_status": secondary_outcome,
        "secondary_verdict": secondary_classification,
        "secondary_evidence_summary": (
            f"Arm 4 (long_only + ATR(14) x{selected_atr_mult:.1f}) combined net={arm4['combined_metrics']['net_profit_usd']:+.2f} USD "
            f"vs Arm 2 {arm2['combined_metrics']['net_profit_usd']:+.2f} USD; combined MaxDD="
            f"{arm4['combined_metrics']['max_drawdown_pct']:.4f}% vs Arm 2 {arm2['combined_metrics']['max_drawdown_pct']:.4f}%; "
            f"validation MaxDD={arm4['validation_metrics']['max_drawdown_pct']:.4f}% vs Arm 2 "
            f"{arm2['validation_metrics']['max_drawdown_pct']:.4f}%; Calmar={arm4['combined_metrics']['calmar_ratio']} "
            f"vs Arm 2 {arm2['combined_metrics']['calmar_ratio']}."
        ),
    }

    # 9. Record Strategy Lineage, Trial Registry, Hypothesis Outcomes, & Finalized Memory (Sections 14 & 16)
    lineage_records_written: list[dict[str, Any]] = []
    memory_entries_appended: list[str] = []

    if persist_ledgers:
        # 9A. Strategy Lineage DAG (preserving baseline + all 3 mutated arms, idempotent by execution_attempt_id!)
        existing_lineage_nodes = lineage_store.list_nodes(symbol=symbol)
        existing_lineage_attempts = {n.experiment_id for n in existing_lineage_nodes}
        existing_lineage_fps = {n.canonical_experiment_fingerprint for n in existing_lineage_nodes}
        arm_by_id = {a["arm_id"]: a for a in arms}
        for arm in arms:
            if arm["execution_attempt_id"] in existing_lineage_attempts:
                continue
            parent_arm = arm_by_id.get(arm["parent_arm_id"]) if arm["parent_arm_id"] else None
            param_diff = (
                {"direction_mode": {"from": "bidirectional", "to": arm["strategy_params"]["direction_mode"]}}
                if arm["mutation_type"] == "directional_ablation"
                else (
                    {"stop_loss_atr_mult": {"from": None, "to": selected_atr_mult}, "atr_period": 14}
                    if arm["mutation_type"] == "simulated_stop_loss_addition"
                    else {"baseline": "ma_crossover 20/60 bidirectional"}
                )
            )
            outcome_delta = None
            if parent_arm is not None:
                outcome_delta = {
                    "combined_net_delta_usd": round(
                        arm["combined_metrics"]["net_profit_usd"] - parent_arm["combined_metrics"]["net_profit_usd"], 2
                    ),
                    "validation_net_delta_usd": round(
                        arm["validation_metrics"]["net_profit_usd"] - parent_arm["validation_metrics"]["net_profit_usd"], 2
                    ),
                    "combined_max_dd_delta_pct": round(
                        arm["combined_metrics"]["max_drawdown_pct"] - parent_arm["combined_metrics"]["max_drawdown_pct"], 4
                    ),
                }
            recons_reason = (
                "V1.6.1 authorized deterministic baseline regression reproducibility check."
                if arm["is_baseline_regression"] or arm["canonical_experiment_fingerprint"] in existing_lineage_fps
                else None
            )
            node = lineage_store.record_edge(
                parent_strategy_id=parent_arm["strategy_spec_id"] if parent_arm else None,
                child_strategy_id=arm["strategy_spec_id"],
                mutation_type=arm["mutation_type"],  # type: ignore[arg-type]
                parameter_changes=param_diff,
                motivating_evidence_refs=verified_evidence_refs,
                experiment_id=arm["execution_attempt_id"],
                canonical_experiment_fingerprint=arm["canonical_experiment_fingerprint"],
                dataset_sha256=actual_sha,
                symbol=symbol,
                timeframe=timeframe,
                evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                cost_model=asdict(common_cost),
                risk_config=arm["risk_config"],
                random_seed=42,
                outcome_delta=outcome_delta,
                reconsideration_reason=recons_reason,
                allow_duplicate_with_reason=True,
            )
            lineage_records_written.append(node.model_dump())

        # 9B. Trial Registry (counts baseline regression separately from new evaluations & validation queries; idempotent!)
        existing_trial_exp_ids = {ev.experiment_id for ev in trial_store.read_all()}
        if f"{run_id}-atr-train-select" not in existing_trial_exp_ids:
            for cand in atr_selection["training_candidates_evaluated"]:
                trial_store.record_event(
                    event_type="actual_strategy_evaluation",
                    symbol=symbol,
                    timeframe=timeframe,
                    evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                    exclusive_cutoff_utc=exclusive_cutoff_utc,
                    strategy_spec_id=f"atr_train_cand_{cand['stop_loss_atr_mult']}x",
                    experiment_id=f"{run_id}-atr-train-select",
                    dataset_sha256=actual_sha,
                    touches_validation=False,
                    touches_protected_holdout=False,
                    notes=f"Training-only predeclared ATR candidate {cand['stop_loss_atr_mult']}x (zero validation access).",
                )
        for arm in arms:
            if arm["execution_attempt_id"] in existing_trial_exp_ids:
                continue
            trial_store.record_event(
                event_type="proposed_candidate",
                symbol=symbol,
                timeframe=timeframe,
                evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                strategy_spec_id=arm["strategy_spec_id"],
                canonical_experiment_fingerprint=arm["canonical_experiment_fingerprint"],
                experiment_id=arm["execution_attempt_id"],
                dataset_sha256=actual_sha,
                touches_validation=False,
                touches_protected_holdout=False,
                notes=arm["title"],
            )
            trial_store.record_event(
                event_type="attempted_experiment",
                symbol=symbol,
                timeframe=timeframe,
                evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                strategy_spec_id=arm["strategy_spec_id"],
                canonical_experiment_fingerprint=arm["canonical_experiment_fingerprint"],
                experiment_id=arm["execution_attempt_id"],
                dataset_sha256=actual_sha,
                touches_validation=True,
                touches_protected_holdout=False,
                notes=f"Deterministic execution of {arm['arm_id']}",
            )
            trial_store.record_event(
                event_type="repeated_regression_check" if arm["is_baseline_regression"] else "actual_strategy_evaluation",
                symbol=symbol,
                timeframe=timeframe,
                evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                strategy_spec_id=arm["strategy_spec_id"],
                canonical_experiment_fingerprint=arm["canonical_experiment_fingerprint"],
                experiment_id=arm["execution_attempt_id"],
                dataset_sha256=actual_sha,
                touches_validation=True,
                touches_protected_holdout=False,
                notes="Baseline reproducibility verification" if arm["is_baseline_regression"] else f"New exploratory ablation {arm['arm_id']}",
            )
            trial_store.record_event(
                event_type="validation_query",
                symbol=symbol,
                timeframe=timeframe,
                evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                strategy_spec_id=arm["strategy_spec_id"],
                canonical_experiment_fingerprint=arm["canonical_experiment_fingerprint"],
                experiment_id=arm["execution_attempt_id"],
                dataset_sha256=actual_sha,
                touches_validation=True,
                touches_protected_holdout=False,
                notes=f"Validation partition evaluation (holdout locked) for {arm['arm_id']}",
            )

        # 9C. Hypothesis Ledger Finalization (only transition if still queued!)
        p_rec = hyp_store.get(primary_hyp_uuid)
        if p_rec is not None and p_rec.status == "queued":
            hyp_store.transition(
                primary_hyp_uuid,
                new_status="tested",
                reason="Deterministic Arms 1-3 completed without error (holdout locked).",
                linked_experiment_id=run_id,
            )
            hyp_store.transition(
                primary_hyp_uuid,
                new_status=primary_outcome,  # type: ignore[arg-type]
                reason=scientific_verdict["primary_evidence_summary"],
                linked_experiment_id=run_id,
            )
        s_rec = hyp_store.get(secondary_hyp_uuid)
        if s_rec is not None and s_rec.status == "queued":
            hyp_store.transition(
                secondary_hyp_uuid,
                new_status="tested",
                reason=f"Deterministic Arm 4 (training-selected ATR x{selected_atr_mult:.1f}) completed without error.",
                linked_experiment_id=run_id,
            )
            hyp_store.transition(
                secondary_hyp_uuid,
                new_status=secondary_outcome,  # type: ignore[arg-type]
                reason=scientific_verdict["secondary_evidence_summary"],
                linked_experiment_id=run_id,
            )

        # 9D. Research Memory Finalization (Section 16 — STRICT training vs validation separation; append-only!)
        existing_mem_exps = {(e.experiment_id, e.category) for e in memory_store.read_all()}
        source_archive_period = {
            "start_utc": manifest["source_archive_start_utc"],
            "end_utc": manifest["source_archive_end_utc"],
        }
        train_period = {
            "start_utc": manifest["training_partition"]["start_utc"],
            "end_utc": manifest["training_partition"]["end_utc"],
        }
        val_period = {
            "start_utc": manifest["validation_partition"]["start_utc"],
            "end_utc": manifest["validation_partition"]["end_utc"],
        }
        holdout_period = {
            "start_utc": manifest["protected_holdout_partition"]["start_utc"],
            "end_utc": manifest["protected_holdout_partition"]["end_utc"],
        }

        # Record 1: STRICTLY TRAINING-ONLY deterministic observation (`in_sample_safe`)
        if (run_id, "verified_observation") not in existing_mem_exps:
            e_train = memory_store.record(
                category="verified_observation",
                epistemic_label="backtest_result",
                agent="deterministic-backtester",
                symbol=symbol,
                timeframe=timeframe,
                experiment_id=run_id,
                job_id=run_id,
                hypothesis_id=primary_hyp_uuid,
                dataset_id=dataset_uuid,
                dataset_sha256=actual_sha,
                data_period_start_utc=train_period["start_utc"],
                data_period_end_utc=train_period["end_utc"],
                source_archive_period=source_archive_period,
                actual_evidence_period=train_period,
                training_period=train_period,
                validation_period=val_period,
                holdout_period=holdout_period,
                evidence_availability_utc=train_end_iso,
                evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                evaluation_manifest_fingerprint=manifest["evaluation_manifest_fingerprint"],
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                partition_classification="in_sample_training_only",
                evaluation_stage="in_sample_evaluation",
                evidence_origin="deterministic_backtest",
                evidence_classification="in_sample_safe",
                cycle_status="completed",
                cycle_finalization_state="finalized_completed",
                research_completeness="completed_cycle",
                provider_mode="local_deterministic",
                requested_provider="local_deterministic",
                requested_model="deterministic-backtester-v1.6",
                model_used="deterministic-backtester-v1.6",
                execution_outcome="local_deterministic",
                execution_classification="deterministic_engine",
                external_request_state="not_attempted",
                evidence_references=[
                    f"dataset:{dataset_uuid}",
                    f"experiment:{run_id}",
                    f"train_bars={len(train_df)}",
                    f"selected_atr_mult={selected_atr_mult}",
                ],
                evidence_validation_status="passed",
                summary=(
                    f"[V1.6.1 Training-Only Observation | {len(train_df)} bars {train_period['start_utc'][:10]}..{train_period['end_utc'][:10]}] "
                    f"{symbol} {timeframe} MA 20/60 standalone training net: bidirectional={arm1['training_metrics']['net_profit_usd']:+.2f}, "
                    f"long_only={arm2['training_metrics']['net_profit_usd']:+.2f}, short_only={arm3['training_metrics']['net_profit_usd']:+.2f}, "
                    f"long_only+ATR(14)x{selected_atr_mult:.1f}={arm4['training_metrics']['net_profit_usd']:+.2f} USD. "
                    f"Training-only ATR rule selected {selected_atr_mult:.1f}x without validation access."
                ),
                evidence={
                    "scope": "training_only",
                    "arm1_train_net": arm1["training_metrics"]["net_profit_usd"],
                    "arm2_train_net": arm2["training_metrics"]["net_profit_usd"],
                    "arm3_train_net": arm3["training_metrics"]["net_profit_usd"],
                    "arm4_train_net": arm4["training_metrics"]["net_profit_usd"],
                    "selected_atr_mult": selected_atr_mult,
                },
            )
            memory_entries_appended.append(e_train.entry_id)

        # Record 2: VALIDATION-DERIVED directional comparison (`validation_only` — NEVER retrieved in training-only hypothesis gen!)
        if (run_id, "backtest_outcome") not in existing_mem_exps:
            e_val = memory_store.record(
                category="backtest_outcome",
                epistemic_label="backtest_result",
                agent="deterministic-backtester",
                symbol=symbol,
                timeframe=timeframe,
                experiment_id=run_id,
                job_id=run_id,
                hypothesis_id=primary_hyp_uuid,
                dataset_id=dataset_uuid,
                dataset_sha256=actual_sha,
                data_period_start_utc=train_period["start_utc"],
                data_period_end_utc=val_period["end_utc"],
                source_archive_period=source_archive_period,
                actual_evidence_period={"start_utc": train_period["start_utc"], "end_utc": val_period["end_utc"]},
                training_period=train_period,
                validation_period=val_period,
                holdout_period=holdout_period,
                evidence_availability_utc=val_end_iso,
                evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                evaluation_manifest_fingerprint=manifest["evaluation_manifest_fingerprint"],
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                partition_classification="validation_exploratory_holdout_locked",
                evaluation_stage="validation_selection",
                evidence_origin="deterministic_backtest",
                evidence_classification="validation_only",
                cycle_status="completed",
                cycle_finalization_state="finalized_completed",
                research_completeness="completed_cycle",
                provider_mode="local_deterministic",
                requested_provider="local_deterministic",
                requested_model="deterministic-backtester-v1.6",
                model_used="deterministic-backtester-v1.6",
                execution_outcome="local_deterministic",
                execution_classification="deterministic_engine",
                external_request_state="not_attempted",
                evidence_references=[
                    f"dataset:{dataset_uuid}",
                    f"experiment:{run_id}",
                    "holdout_locked=true",
                ],
                evidence_validation_status="passed",
                summary=(
                    f"[V1.6.1 Exploratory Validation Outcome | Holdout Locked] "
                    f"Combined/Validation net USD: Arm1(bi)={arm1['combined_metrics']['net_profit_usd']:+.2f}/{arm1['validation_metrics']['net_profit_usd']:+.2f}, "
                    f"Arm2(long)={arm2['combined_metrics']['net_profit_usd']:+.2f}/{arm2['validation_metrics']['net_profit_usd']:+.2f}, "
                    f"Arm3(short)={arm3['combined_metrics']['net_profit_usd']:+.2f}/{arm3['validation_metrics']['net_profit_usd']:+.2f}, "
                    f"Arm4(long+ATR{selected_atr_mult:.1f})={arm4['combined_metrics']['net_profit_usd']:+.2f}/{arm4['validation_metrics']['net_profit_usd']:+.2f}; "
                    f"Validation passive long benchmark={arm1['validation_passive_benchmark_net_usd']:+.2f} USD. "
                    f"Primary={primary_outcome}, Secondary={secondary_outcome}. Exploratory only; validation-scoped."
                ),
                evidence={
                    "scope": "train_and_validation_exploratory",
                    "arm1_val_net": arm1["validation_metrics"]["net_profit_usd"],
                    "arm2_val_net": arm2["validation_metrics"]["net_profit_usd"],
                    "arm3_val_net": arm3["validation_metrics"]["net_profit_usd"],
                    "arm4_val_net": arm4["validation_metrics"]["net_profit_usd"],
                    "val_passive_benchmark_net": arm1["validation_passive_benchmark_net_usd"],
                    "primary_outcome": primary_outcome,
                    "secondary_outcome": secondary_outcome,
                },
            )
            memory_entries_appended.append(e_val.entry_id)

    finished_at_utc = datetime.now(timezone.utc).isoformat()
    report: dict[str, Any] = {
        "ok": True,
        "experiment_id": run_id,
        "schema_version": "v1.6.1",
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "provider": "local_deterministic",
        "external_nvidia_requests": 0,
        "external_ai_tokens": 0,
        "external_grants_used": 0,
        "broker_orders_prohibited": True,
        "research_only": True,
        "epistemic_classification": "exploratory_post_hoc_not_independent_confirmation",
        "protected_holdout_evaluated": False,
        "dataset": {
            "symbol": symbol,
            "timeframe": timeframe,
            "dataset_uuid": dataset_uuid,
            "dataset_sha256": actual_sha,
            "evaluation_protocol": PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            "exclusive_cutoff_utc": exclusive_cutoff_utc,
            "original_bars": int(len(raw_df)),
            "eligible_bars": int(len(eligible_df)),
            "training_bars": int(len(train_df)),
            "validation_bars": int(len(val_df)),
            "protected_holdout_bars_locked": int(len(holdout_df)),
            "eligible_subset_fingerprint": manifest["eligible_subset_fingerprint"],
            "manifest_fingerprint": manifest["evaluation_manifest_fingerprint"],
            "partitions": {
                "training": manifest["training_partition"],
                "validation": manifest["validation_partition"],
                "protected_holdout": manifest["protected_holdout_partition"],
            },
            "holdout_exposure_classification": manifest["protected_holdout_exposure_classification"],
        },
        "common_simulation_config": {
            "initial_equity_usd": common_risk.initial_equity,
            "fixed_lots": common_risk.fixed_lots,
            "contract_size_oz_per_lot": spec.contract_size,
            "position_exposure_oz": round(common_risk.fixed_lots * spec.contract_size, 4),
            "seed": 42,
            "ma_fast_window": 20,
            "ma_slow_window": 60,
            "execution_model": "next_bar_open",
            "fallback_spread_points": spec.default_spread_points,
            "slippage_points_per_side": common_cost.slippage_points,
            "commission_per_lot_round_turn_usd": common_cost.commission_per_lot_round_turn,
            "commission_per_trade_usd": expected_comm_per_trade,
            "max_drawdown_halt_pct": common_risk.max_drawdown_halt_pct,
        },
        "predeclared_plan_id": predeclared_plan["plan_id"],
        "predeclared_evaluation_criteria": predeclared_criteria,
        "atr_training_only_selection": atr_selection,
        "baseline_regression_verification": {
            "passed": baseline_regression_passed,
            "checks": baseline_checks,
            "expected": XAUUSD_H1_V2_BASELINE_REGRESSION,
        },
        "arms": arms,
        "multiple_testing_diagnostics": {
            "evaluated_non_regression_trials_in_study": new_eval_trials,
            "baseline_regression_counted_separately": True,
            "deflated_sharpe_ratio_by_arm": dsr_by_arm,
            "holm_adjusted_hac_tests": holm_diag,
        },
        "scientific_verdict": scientific_verdict,
        "lineage_records_written_count": len(lineage_records_written),
        "trial_registry_summary": trial_store.summarize_counts(symbol=symbol, timeframe=timeframe),
        "memory_entries_appended": memory_entries_appended,
        "three_group_learning_comparison_status": "Not evaluated",
    }

    if persist_ledgers:
        storage.atomic_write_json(V161_REPORT_REL_PATH, report, overwrite=True)

    return report
