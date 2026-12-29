"""Section 7.3 Deterministic Quantitative Candidate Evaluator.

Consolidates reproducible strategy evaluation metrics without fabricating undefined
statistics as zero or optimizing against sealed holdout partitions.
Integrates existing Deflated Sharpe Ratio (DSR) and Holm-Bonferroni adjustment
utilities from `agents/multiple_testing.py` where statistically appropriate.
"""

from __future__ import annotations

import math
from statistics import fmean, pstdev
from typing import Any

from agents.multiple_testing import compute_deflated_sharpe_ratio, compute_holm_adjusted_tests


def evaluate_candidate_evidence(
    *,
    strategy_version: str,
    trades: list[dict[str, Any]],
    initial_equity: float,
    max_drawdown_pct: float,
    total_costs_usd: float,
    validation_net_1_0x_usd: float | None = None,
    validation_net_1_5x_usd: float | None = None,
    walk_forward_positive_folds: int | None = None,
    walk_forward_total_folds: int | None = None,
    trial_count: int = 1,
    candidate_return_series: dict[str, list[float]] | None = None,
    regime_pnl_by_label: dict[str, float] | None = None,
    holdout_touched: bool = False,
) -> dict[str, Any]:
    """Compute complete Section 7.3 deterministic quantitative evaluation metrics."""
    if holdout_touched:
        raise PermissionError("BLOCKED: Candidate evaluation cannot optimize or score against sealed holdouts.")

    n = len(trades)
    pnls = [float(t.get("net_pnl", t.get("pnl", 0.0))) for t in trades]
    wins = [p for p in pnls if p > 0.0]
    losses = [abs(p) for p in pnls if p < 0.0]
    total_net = round(sum(pnls), 2) if n > 0 else 0.0
    total_return_pct = round((total_net / initial_equity) * 100.0, 4) if initial_equity > 0 else None
    expectancy = round(total_net / n, 4) if n > 0 else None
    win_rate_pct = round((len(wins) / n) * 100.0, 2) if n > 0 else None
    avg_win = round(fmean(wins), 2) if wins else None
    avg_loss = round(-fmean(losses), 2) if losses else None
    gross_win = sum(wins)
    gross_loss = sum(losses)
    # Never fabricate profit_factor as 0 or infinity when undefined!
    profit_factor = round(gross_win / gross_loss, 4) if (gross_loss > 0 and n > 0) else None

    # Consecutive losses
    max_consec_losses = 0
    cur_losses = 0
    for p in pnls:
        if p < 0:
            cur_losses += 1
            max_consec_losses = max(max_consec_losses, cur_losses)
        else:
            cur_losses = 0

    # Holding durations (seconds)
    durations = [float(t["holding_seconds"]) for t in trades if t.get("holding_seconds") is not None]
    avg_holding_sec = round(fmean(durations), 1) if durations else None

    # Risk-adjusted performance (per-trade Sharpe & Sortino — None when sample < 2 or zero std)
    trade_returns = [p / initial_equity for p in pnls] if initial_equity > 0 else []
    sharpe = None
    sortino = None
    dsr_result: dict[str, Any] | None = None
    if len(trade_returns) >= 2:
        mean_r = fmean(trade_returns)
        std_r = pstdev(trade_returns)
        if std_r > 0:
            sharpe = round((mean_r / std_r) * math.sqrt(len(trade_returns)), 4)
            dsr_result = compute_deflated_sharpe_ratio(
                trade_returns,
                num_evaluated_trials=max(1, trial_count),
            )
        downside = [r for r in trade_returns if r < 0]
        if len(downside) >= 2:
            d_std = pstdev(downside)
            if d_std > 0:
                sortino = round((mean_r / d_std) * math.sqrt(len(trade_returns)), 4)

    # Long vs short split
    long_pnls = [float(t.get("net_pnl", t.get("pnl", 0.0))) for t in trades if str(t.get("side", "")).upper() in ("BUY", "LONG")]
    short_pnls = [float(t.get("net_pnl", t.get("pnl", 0.0))) for t in trades if str(t.get("side", "")).upper() in ("SELL", "SHORT")]

    # Walk-forward stability ratio (None if not run)
    wf_ratio = (
        round(walk_forward_positive_folds / walk_forward_total_folds, 4)
        if (walk_forward_positive_folds is not None and walk_forward_total_folds and walk_forward_total_folds > 0)
        else None
    )

    # Cost sensitivity survival
    cost_stress_survives = (
        bool(validation_net_1_0x_usd is not None and validation_net_1_5x_usd is not None and validation_net_1_5x_usd > 0)
        if (validation_net_1_0x_usd is not None and validation_net_1_5x_usd is not None)
        else None
    )

    # Holm-Bonferroni adjustment if candidate return series supplied
    holm_adjusted = compute_holm_adjusted_tests(candidate_return_series) if candidate_return_series else None

    # Regime consistency
    regimes = dict(regime_pnl_by_label or {})
    positive_regimes = sum(1 for v in regimes.values() if v > 0) if regimes else None

    # Conservative promotion eligibility diagnostic (never auto-promotes!)
    blockers: list[str] = []
    if n < 30:
        blockers.append(f"insufficient_trade_sample:{n}<30")
    if expectancy is None or expectancy <= 0:
        blockers.append("non_positive_net_expectancy")
    if max_drawdown_pct >= 15.0:
        blockers.append(f"excessive_drawdown:{max_drawdown_pct:.2f}%")
    if cost_stress_survives is False:
        blockers.append("fails_1_5x_cost_stress")
    if wf_ratio is not None and wf_ratio < 0.5:
        blockers.append(f"weak_walk_forward_stability:{wf_ratio}")

    return {
        "strategy_version": strategy_version,
        "trade_count": n,
        "net_profit_usd": total_net,
        "total_return_pct": total_return_pct,
        "net_expectancy_per_trade_usd": expectancy,
        "profit_factor": profit_factor,
        "max_drawdown_pct": round(float(max_drawdown_pct), 4),
        "win_rate_pct": win_rate_pct,
        "average_win_usd": avg_win,
        "average_loss_usd": avg_loss,
        "max_consecutive_losses": max_consec_losses,
        "average_holding_seconds": avg_holding_sec,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "deflated_sharpe_diagnostic": dsr_result,
        "holm_adjusted_p_values": holm_adjusted,
        "total_costs_usd": round(float(total_costs_usd), 2),
        "cost_sensitivity": {
            "validation_net_1_0x_usd": validation_net_1_0x_usd,
            "validation_net_1_5x_usd": validation_net_1_5x_usd,
            "survives_1_5x_cost_stress": cost_stress_survives,
        },
        "directional_breakdown": {
            "long_count": len(long_pnls),
            "long_net_usd": round(sum(long_pnls), 2) if long_pnls else None,
            "short_count": len(short_pnls),
            "short_net_usd": round(sum(short_pnls), 2) if short_pnls else None,
        },
        "regime_consistency": {
            "regimes_evaluated": len(regimes),
            "positive_regimes": positive_regimes,
            "pnl_by_regime": regimes,
        },
        "walk_forward_stability_ratio": wf_ratio,
        "trial_count": max(1, trial_count),
        "sample_uncertainty_note": (
            f"Sample size n={n}; statistical uncertainty remains high below 30+ independent out-of-sample trades."
            if n < 30
            else f"Sample size n={n} evaluated out-of-sample with holdout sealed."
        ),
        "promotion_blockers": blockers,
        "auto_promotion_permitted": False,
        "holdout_touched": False,
    }
