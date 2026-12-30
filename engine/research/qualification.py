"""Supplementary diagnostics for frozen historical screening, without changing the evaluator."""

from collections import Counter
from math import isfinite
from statistics import mean

import numpy as np

from agents.statistical_audit import classify_strategy_qualification


def trial_accounting(events, *, prior_count):
    """Count selection attempts separately from simulation, benchmark and stress work."""
    categories = Counter()
    attempts = set()
    for event in events:
        kind, key = event["kind"], event["id"]
        if kind not in {
            "registered",
            "executed",
            "reserved",
            "failed",
            "adaptive",
            "partition",
            "reproduction",
            "stress",
            "benchmark",
            "ai_proposal",
            "exposed",
        }:
            raise ValueError("Unknown trial record")
        categories[kind] += 1
        if kind in {"executed", "failed", "adaptive"}:
            attempts.add(key)
    return dict(
        counts=dict(categories),
        selection_attempts=len(attempts),
        binding_count=prior_count + len(attempts),
    )


def dependence(trades, *, termination):
    ordered = sorted(trades, key=lambda t: t["entry_ms"])
    pnl = [t["net_pnl"] for t in ordered]
    if not all(isfinite(x) for x in pnl):
        raise ValueError("Invalid trade result")
    n = len(pnl)
    top = sum(sorted((x for x in pnl if x > 0), reverse=True)[:3])
    net = sum(pnl)
    holds = [t["bars_held"] for t in ordered]
    lag = None
    if n >= 3 and np.std(pnl[:-1]) and np.std(pnl[1:]):
        lag = float(np.corrcoef(pnl[:-1], pnl[1:])[0, 1])
    episodes = [t.get("trend_episode") for t in ordered]
    known = all(x is not None for x in episodes)
    return dict(
        trades=n,
        trend_episodes=len(set(episodes)) if known else None,
        repeated_episode_trades=n - len(set(episodes)) if known else None,
        lag1=lag,
        top3_share_pct=100 * top / net if net > 0 else None,
        net_without_top3=net - top,
        direction_counts=dict(Counter(t["side"] for t in ordered)),
        holding_bars=dict(
            min=min(holds, default=None),
            max=max(holds, default=None),
            mean=mean(holds) if holds else None,
        ),
        termination=termination,
        effective_sample="Unknown. Trade counts do not establish independence.",
    )


def compare_benchmarks(
    replay, *, frozen_scaled_net, full_net, matched_net, exposure_matched_net=None
):
    net = replay["net_profit_usd"]
    return dict(
        coverage=replay["coverage"],
        frozen_scaled_excess=net - frozen_scaled_net,
        full_period_excess=net - full_net,
        observed_period_excess=net - matched_net,
        exposure_matched_excess=net - exposure_matched_net
        if exposure_matched_net is not None
        else None,
        qualification_input="frozen_scaled_excess",
    )


def screen(
    train,
    validation,
    *,
    stress,
    holm,
    bootstrap,
    dsr,
    benchmark_passed,
    risk,
    integrity,
):
    """Require a matched execution-aware stress and all integrity gates in addition to frozen thresholds."""
    valid_stress = bool(
        stress
        and stress.get("stress_mode") == "EXECUTION_AWARE_COST_STRESS"
        and stress["cost_multiplier"] == 1.5
        and stress.get("configuration_audit", {}).get("validation") == "PASSED"
        and stress["net_profit_usd"] > 0
        and stress.get("expectancy_usd", 0) > 0
        and stress["trade_count"] > 0
    )
    if any(
        x.get("coverage", {}).get("termination")
        in {"DATA_RELATED_TERMINATION", "OPERATIONAL_INTERRUPTION"}
        for x in (train, validation)
    ):
        return {
            "status": "BLOCKED",
            "failed_gates": ["PRECONDITION_BLOCKED"],
            "auto_promotion_permitted": False,
        }
    result = classify_strategy_qualification(
        train_trades=train["total_trades"],
        val_trades=validation["total_trades"],
        val_net_usd=validation["net_profit_usd"],
        val_1_5x_stressed_net_usd=stress["net_profit_usd"] if valid_stress else 0,
        train_dd_pct=train["max_drawdown_pct"],
        val_dd_pct=validation["max_drawdown_pct"],
        holm_reject_null=holm["reject_null"]
        and (holm["holm_adjusted_p_value"] or 1) < 0.05,
        boot_ci95_low=bootstrap["ci95_low"]
        if bootstrap["block_length"] == 5 and bootstrap["resamples"] == 2000
        else None,
        dsr_probability=dsr.get("dsr_probability")
        if validation["total_trades"] >= 60
        else None,
        protective_stop_enabled=risk.require_protective_stop,
        risk_per_trade_pct=risk.max_risk_per_trade_pct,
        benchmark_gate_passed=benchmark_passed,
    )
    gates = result["gates"]
    gates["G1_positive_oos_expectancy"] &= (
        validation.get("expectancy_usd", validation["net_profit_usd"]) > 0
    )
    gates["G5_benchmark_comparison"] &= validation.get("excess_vs_scaled_long", 1) > 0
    if validation["total_trades"] >= 60 and dsr.get("status") != "available":
        gates["G6_statistical_reliability"] = False
    gates.update(
        G7_zero_data_leakage=integrity.get("no_leakage") is True,
        G8_execution_consistency=integrity.get("execution_consistency") is True,
        G10_reproducible_from_immutable_inputs=integrity.get("reproducible") is True,
    )
    if validation["total_trades"] < 60:
        gates["G6_statistical_reliability"] = bool(
            holm["reject_null"]
            and (holm["holm_adjusted_p_value"] or 1) < 0.05
            and bootstrap["block_length"] == 5
            and bootstrap["resamples"] == 2000
            and (bootstrap["ci95_low"] or 0) > 0
        )
    result["failed_gates"] = [k for k, v in gates.items() if not v]
    if not gates["G2_adequate_sample_size"]:
        result["status"] = "INCONCLUSIVE"
    elif result["failed_gates"]:
        result["status"] = "REJECTED"
    else:
        result["status"] = "VALIDATION_CANDIDATE"
    return result
