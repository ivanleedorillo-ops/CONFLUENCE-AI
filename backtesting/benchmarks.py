"""CONFLUENCE AI V1.6 Benchmark-Relative Evaluation Module (Phase L).

NON-NEGOTIABLE SCIENTIFIC INVARIANTS:
  - Evaluates strategies against passive long, cash/zero-return, simulated passive short, and
    exposure-matched benchmarks under IDENTICAL transaction-cost, sizing, and execution assumptions.
  - Handles zero denominators, short spans (< 180d), and small samples (< 30 bars/trades) explicitly
    by returning `None` + explicit reason instead of fabricating annualized or risk-adjusted metrics.
  - NEVER promotes a strategy solely because historical net profit is positive!
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from backtesting.models import BacktestConfig, BacktestResult
from backtesting.reporting import _compute_annualized_metrics, _compute_span_days
from backtesting.simulator import DeterministicBacktester

MIN_BARS_FOR_SHARPE = 30
MIN_TRADES_FOR_PROMOTION = 20


def compute_calmar_ratio(
    annualized_return_pct: float | None,
    max_drawdown_pct: float | None,
) -> tuple[float | None, str]:
    """Compute Calmar ratio ONLY when annualized return is valid and max drawdown > 0."""
    if annualized_return_pct is None or not math.isfinite(annualized_return_pct):
        return None, "Unavailable: annualized return omitted (span < 180 days or non-positive terminal equity)."
    if max_drawdown_pct is None or not math.isfinite(max_drawdown_pct) or max_drawdown_pct <= 1e-9:
        return None, "Unavailable: zero maximum drawdown prevents division."
    val = annualized_return_pct / max_drawdown_pct
    if not math.isfinite(val):
        return None, "Unavailable: non-finite ratio."
    return round(val, 4), "annualized_return_pct / max_drawdown_pct"


def evaluate_benchmark_relative(
    *,
    df: pd.DataFrame,
    strategy_result: BacktestResult,
    base_config: BacktestConfig,
    cost_sensitivity: list[dict[str, Any]] | None = None,
    walk_forward: dict[str, Any] | None = None,
    include_passive_short: bool = True,
) -> dict[str, Any]:
    """Evaluate a deterministic backtest against passive long, cash, simulated passive short, and exposure-matched benchmarks."""
    tester = DeterministicBacktester()
    span_days = _compute_span_days(df)

    def _summarize_result(res: BacktestResult, label: str) -> dict[str, Any]:
        m = res.metrics
        ann = _compute_annualized_metrics(
            initial_equity=m.initial_equity,
            final_equity=m.final_equity,
            equity_curve=res.equity_curve,
            span_days=span_days,
            timeframe=base_config.timeframe,
        )
        calmar, calmar_note = compute_calmar_ratio(ann["annualized_return_pct"], m.max_drawdown_pct)
        sharpe_valid = (
            m.sharpe_ratio
            if (m.bars_processed >= MIN_BARS_FOR_SHARPE and m.sharpe_ratio is not None and math.isfinite(m.sharpe_ratio))
            else None
        )
        sharpe_note = (
            "computed_from_bar_returns"
            if sharpe_valid is not None
            else f"unavailable_insufficient_bars_or_zero_variance (bars={m.bars_processed})"
        )
        return {
            "label": label,
            "net_profit_usd": round(m.net_profit, 4),
            "total_return_pct": round(m.total_return_pct, 4),
            "annualized_return_pct": ann["annualized_return_pct"],
            "annualized_return_note": ann["annualized_return_note"],
            "max_drawdown_pct": round(m.max_drawdown_pct, 4),
            "profit_factor": m.profit_factor,
            "sharpe_ratio": sharpe_valid,
            "sharpe_note": sharpe_note,
            "calmar_ratio": calmar,
            "calmar_note": calmar_note,
            "exposure_pct": round(m.exposure_pct, 4),
            "trade_count": int(m.trade_count),
            "total_costs_usd": round(
                m.total_commission_usd + m.total_spread_cost_usd + m.total_slippage_cost_usd, 4
            ),
        }

    strat_block = _summarize_result(strategy_result, "strategy")

    # 1. Passive Long Benchmark (identical costs, sizing, execution model)
    long_cfg = BacktestConfig(
        symbol=base_config.symbol,
        timeframe=base_config.timeframe,
        strategy_name="buy_and_hold",
        strategy_params={"direction_mode": "long_only"},
        cost_model=base_config.cost_model,
        risk_config=base_config.risk_config,
        random_seed=base_config.random_seed,
        split_label=f"{base_config.split_label}_passive_long_benchmark",
    )
    long_res = tester.run(df, long_cfg)
    passive_long = _summarize_result(long_res, "passive_long_benchmark")

    # 2. Cash / Zero-Return Benchmark
    cash_benchmark = {
        "label": "cash_zero_return_benchmark",
        "net_profit_usd": 0.0,
        "total_return_pct": 0.0,
        "annualized_return_pct": 0.0 if span_days >= 180.0 else None,
        "annualized_return_note": "Zero-return cash reference (excludes risk-free interest / Treasury yield).",
        "max_drawdown_pct": 0.0,
        "profit_factor": None,
        "sharpe_ratio": None,
        "sharpe_note": "zero_variance_cash_benchmark",
        "calmar_ratio": None,
        "calmar_note": "Unavailable: zero maximum drawdown prevents division.",
        "exposure_pct": 0.0,
        "trade_count": 0,
        "total_costs_usd": 0.0,
    }

    # 3. Simulated Passive Short Benchmark (explicitly labeled as simulated price-only short without overnight carry)
    passive_short: dict[str, Any] | None = None
    if include_passive_short:
        short_cfg = BacktestConfig(
            symbol=base_config.symbol,
            timeframe=base_config.timeframe,
            strategy_name="buy_and_hold",
            strategy_params={"direction_mode": "short_only"},
            cost_model=base_config.cost_model,
            risk_config=base_config.risk_config,
            random_seed=base_config.random_seed,
            split_label=f"{base_config.split_label}_passive_short_benchmark",
        )
        short_res = tester.run(df, short_cfg)
        passive_short = _summarize_result(short_res, "simulated_passive_short_benchmark")
        passive_short["disclosure"] = (
            "Simulated passive short benchmark uses identical bid/ask spread, slippage, and commission; "
            "overnight short financing/borrow carry is unmodeled."
        )

    # 4. Exposure-Matched Comparison against Passive Long (linear scaling approximation)
    strat_exp = strat_block["exposure_pct"]
    long_exp = passive_long["exposure_pct"]
    if long_exp > 1e-9:
        exp_ratio = strat_exp / long_exp
        exp_matched_net = round(passive_long["net_profit_usd"] * exp_ratio, 4)
        exp_matched_ret = round(passive_long["total_return_pct"] * exp_ratio, 4)
        exp_matched_excess_net = round(strat_block["net_profit_usd"] - exp_matched_net, 4)
        exp_matched_excess_ret = round(strat_block["total_return_pct"] - exp_matched_ret, 4)
    else:
        exp_ratio = None
        exp_matched_net = None
        exp_matched_ret = None
        exp_matched_excess_net = None
        exp_matched_excess_ret = None

    # Primary comparison against direction-appropriate benchmark
    dir_mode = str((base_config.strategy_params or {}).get("direction_mode") or "").lower()
    if dir_mode == "short_only" and passive_short is not None:
        primary_bench = passive_short
        primary_bench_name = "simulated_passive_short_benchmark"
    else:
        primary_bench = passive_long
        primary_bench_name = "passive_long_benchmark"

    excess_net_vs_primary = round(strat_block["net_profit_usd"] - primary_bench["net_profit_usd"], 4)
    excess_ret_vs_primary = round(strat_block["total_return_pct"] - primary_bench["total_return_pct"], 4)
    dd_diff_vs_primary = round(strat_block["max_drawdown_pct"] - primary_bench["max_drawdown_pct"], 4)

    excess_net_vs_cash = round(strat_block["net_profit_usd"] - 0.0, 4)
    excess_ret_vs_cash = round(strat_block["total_return_pct"] - 0.0, 4)

    # Cost-stressed 1.5x check if provided
    cost_15_net = None
    if isinstance(cost_sensitivity, list):
        c15 = next((c for c in cost_sensitivity if abs(float(c.get("cost_multiplier", 0)) - 1.5) < 1e-6), None)
        if c15 is not None:
            cost_15_net = float(c15.get("net_profit", 0.0))

    # Strict promotion gate: NEVER promotes merely because net_profit > 0!
    gate_failures: list[str] = []
    if strat_block["net_profit_usd"] <= 0.0:
        gate_failures.append("non_positive_net_profit")
    if strat_block["trade_count"] < MIN_TRADES_FOR_PROMOTION:
        gate_failures.append(f"insufficient_trades ({strat_block['trade_count']} < {MIN_TRADES_FOR_PROMOTION})")
    if excess_net_vs_primary <= 0.0:
        gate_failures.append(f"underperforms_{primary_bench_name} ({excess_net_vs_primary:.2f} USD)")
    if cost_15_net is not None and cost_15_net <= 0.0:
        gate_failures.append(f"fails_1_5x_cost_stress ({cost_15_net:.2f} USD)")
    if isinstance(walk_forward, dict) and walk_forward.get("n_folds"):
        nf = int(walk_forward["n_folds"])
        pf = int(walk_forward.get("positive_oos_folds", 0))
        if pf < max(1, (nf + 1) // 2):
            gate_failures.append(f"walk_forward_unstable ({pf}/{nf})")

    return {
        "schema_version": "v1.6",
        "primary_benchmark_name": primary_bench_name,
        "strategy": strat_block,
        "benchmarks": {
            "passive_long": passive_long,
            "cash_zero_return": cash_benchmark,
            "simulated_passive_short": passive_short,
        },
        "comparisons": {
            "vs_primary_benchmark": {
                "benchmark_name": primary_bench_name,
                "excess_net_usd": excess_net_vs_primary,
                "excess_return_pct": excess_ret_vs_primary,
                "drawdown_difference_pct": dd_diff_vs_primary,
                "outperforms_benchmark": excess_net_vs_primary > 0.0,
            },
            "vs_cash_benchmark": {
                "excess_net_usd": excess_net_vs_cash,
                "excess_return_pct": excess_ret_vs_cash,
                "drawdown_difference_pct": strat_block["max_drawdown_pct"],
            },
            "exposure_matched_vs_passive_long": {
                "exposure_ratio": round(exp_ratio, 4) if exp_ratio is not None else None,
                "exposure_matched_benchmark_net_usd": exp_matched_net,
                "exposure_matched_benchmark_return_pct": exp_matched_ret,
                "excess_net_usd": exp_matched_excess_net,
                "excess_return_pct": exp_matched_excess_ret,
                "approximation_note": "Linear exposure scaling of passive long return; ignores intraday path correlation.",
            },
        },
        "cost_stressed_outcomes": cost_sensitivity or [],
        "walk_forward_summary": walk_forward,
        "promotion_gate_passed": len(gate_failures) == 0,
        "promotion_gate_failures": gate_failures,
        "scientific_caveat": (
            "Benchmark-relative outperformance on historical validation data is a necessary screening "
            "criterion, NOT proof of future live profitability."
        ),
    }
