"""Phase M — Execution-Aware Cost Stress vs. Analytical Cost Sensitivity (`cost-stress-v3`).

Explicitly separates two fundamentally different stress methodologies:
  1. `ANALYTICAL_COST_SENSITIVITY`: Scales modeled costs post-hoc with executions held fixed
     (0 additional simulation reruns; preserved for diagnostic parity with Operation 05).
  2. `EXECUTION_AWARE_COST_STRESS`: Re-executes the full deterministic `research-v3` simulation
     at `1.0x`, `1.5x`, `2.0x`, and `3.0x` cost multipliers (commission, spread, slippage, other fees)
     capturing ACTUAL shifts in entry feasibility, floored lot sizes, margin, stop-out equity paths,
     cooldown activation, drawdown, and trade counts. Every actual rerun increments `actual_reruns_executed`
     so it counts transparently toward trial & resource budgets!
"""

from __future__ import annotations

from typing import Any, Literal, Callable
from dataclasses import replace
from math import isfinite
from engine.research.lineage import COST_FIELDS, differences, fingerprint

import pandas as pd

from backtesting.strategies.base import StrategyBase
from engine.research.lifecycle import ResearchLifecyclePolicy
from engine.research.market_sessions import InstrumentSessionSchedule
from engine.research.replay_v3 import ReplayV3Config, run_research_v3_replay
from engine.research.risk_accounting import ResearchContractSpec, ResearchRiskPolicyV3


CostStressLabel = Literal["ANALYTICAL_COST_SENSITIVITY", "EXECUTION_AWARE_COST_STRESS"]
DEFAULT_COST_MULTIPLIERS: tuple[float, ...] = (1.0, 1.5, 2.0, 3.0)


def compute_analytical_cost_sensitivity(
    *,
    base_result: dict[str, Any],
    multipliers: tuple[float, ...] = DEFAULT_COST_MULTIPLIERS,
) -> dict[str, Any]:
    """Post-hoc analytical cost scaling with trade executions held strictly fixed (0 extra reruns)."""
    trades = list(base_result.get("trades") or [])
    start_eq = float(base_result["starting_equity_usd"])
    scenarios: list[dict[str, Any]] = []
    for mult in multipliers:
        eq = start_eq
        peak = start_eq
        max_dd = 0.0
        wins = 0.0
        losses = 0.0
        tot_cost = 0.0
        for t in trades:
            c_m = float(t["costs"]) * mult
            p_m = float(t["gross_pnl"]) - c_m
            tot_cost += c_m
            eq += p_m
            if eq > peak:
                peak = eq
            dd = ((peak - eq) / peak) * 100.0 if peak > 0 else 0.0
            max_dd = max(max_dd, dd)
            if p_m > 0:
                wins += p_m
            elif p_m < 0:
                losses += abs(p_m)
        net = round(eq - start_eq, 4)
        scenarios.append(
            {
                "stress_mode": "ANALYTICAL_COST_SENSITIVITY",
                "cost_multiplier": mult,
                "trade_count": len(trades),
                "total_modeled_costs_usd": round(tot_cost, 4),
                "net_profit_usd": net,
                "net_return_pct": round((net / start_eq) * 100.0, 4),
                "profit_factor": round(wins / losses, 4) if losses > 0 else None,
                "max_drawdown_pct": round(max_dd, 4),
                "economically_viable_net_positive": net > 0.0,
            }
        )
    return {
        "stress_mode": "ANALYTICAL_COST_SENSITIVITY",
        "actual_reruns_executed": 0,
        "executions_held_fixed": True,
        "scenarios": scenarios,
    }


def run_execution_aware_cost_stress(
    *,
    df: pd.DataFrame,
    strategy: StrategyBase,
    base_spec: ResearchContractSpec,
    risk_policy: ResearchRiskPolicyV3,
    lifecycle_policy: ResearchLifecyclePolicy,
    base_config: ReplayV3Config,
    multipliers: tuple[float, ...] = DEFAULT_COST_MULTIPLIERS,
    schedule: InstrumentSessionSchedule | None = None,
    warmup_len: int = 0,
    partition_id: str | None = None,
    random_seed: int | None = None,
    benchmark: str | None = None,
    audit_sink: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute full deterministic reruns at each cost multiplier, recording behavioral divergence."""
    if not base_spec.costs_known:
        raise ValueError("NO_TRADE_UNKNOWN_COSTS")
    assert base_spec.commission_per_lot_round_turn is not None
    assert base_spec.slippage_price_each_way is not None
    assert base_spec.other_cost_per_lot is not None

    scenarios: list[dict[str, Any]] = []
    base_trades_n: int | None = None
    base_avg_lots: float | None = None
    behavioral_divergence_detected = False

    def configuration(frame, spec, config):
        data = frame.drop(columns=["spread"], errors="ignore")
        data_hash = fingerprint(
            [list(data.columns), pd.util.hash_pandas_object(data, index=True).tolist()]
        )
        spread_hash = (
            fingerprint(
                pd.util.hash_pandas_object(frame["spread"], index=True).tolist()
            )
            if "spread" in frame
            else None
        )
        return dict(
            family=strategy.name,
            version=strategy.version,
            params=dict(strategy.params),
            instrument=config.symbol,
            timeframe=config.timeframe,
            partition=partition_id or data_hash,
            data_sha256=data_hash,
            spread_sha256=spread_hash,
            warmup=warmup_len,
            config=config,
            spec=spec,
            risk=risk_policy,
            lifecycle=lifecycle_policy,
            schedule=schedule,
            seed=random_seed,
            benchmark=benchmark,
        )

    parent = configuration(df, base_spec, base_config)
    parent_hash = fingerprint(parent)
    if not multipliers or any(not isfinite(m) or m < 1 for m in multipliers):
        raise ValueError("Invalid stress multiplier")
    for mult in multipliers:
        scaled_spec = base_spec.model_copy(
            update={
                name: getattr(base_spec, name) * mult
                for name in (
                    "commission_per_lot_round_turn",
                    "slippage_price_each_way",
                    "other_cost_per_lot",
                )
            }
        )
        scaled_df = df.copy()
        if mult != 1 and "spread" in scaled_df.columns:
            scaled_df["spread"] = scaled_df["spread"].astype(float) * mult
        scaled_cfg = replace(
            base_config,
            fallback_spread_points=base_config.fallback_spread_points * mult,
        )
        child = configuration(scaled_df, scaled_spec, scaled_cfg)
        changed = differences(parent, child)
        valid = (
            fingerprint(parent) == parent_hash
            and set(changed) <= COST_FIELDS
            and (mult != 1 or not changed)
        )
        audit = dict(
            parent_sha256=parent_hash,
            stressed_sha256=fingerprint(child),
            allowed_changed_fields=sorted(COST_FIELDS),
            actual_changed_fields=changed,
            multiplier=mult,
            validation="PASSED" if valid else "COST_STRESS_CONFIGURATION_MISMATCH",
        )
        if audit_sink:
            audit_sink(audit.copy())
        if not valid:
            raise ValueError("COST_STRESS_CONFIGURATION_MISMATCH")
        res = run_research_v3_replay(
            df=scaled_df,
            strategy=strategy,
            spec=scaled_spec,
            risk_policy=risk_policy,
            lifecycle_policy=lifecycle_policy,
            config=scaled_cfg,
            schedule=schedule,
            warmup_len=warmup_len,
        )
        avg_lots = (
            round(sum(t["lots"] for t in res["trades"]) / len(res["trades"]), 6)
            if res["trades"]
            else 0.0
        )
        if base_trades_n is None:
            base_trades_n = res["total_trades"]
            base_avg_lots = avg_lots
        else:
            if res["total_trades"] != base_trades_n or (
                base_avg_lots is not None and abs(avg_lots - base_avg_lots) > 1e-6
            ):
                behavioral_divergence_detected = True

        scenarios.append(
            {
                "stress_mode": "EXECUTION_AWARE_COST_STRESS",
                "cost_multiplier": mult,
                "configuration_audit": audit,
                "coverage": res["coverage"],
                "trade_count": res["total_trades"],
                "expectancy_usd": res["expectancy_usd"],
                "avg_lots": avg_lots,
                "total_modeled_costs_usd": res["total_modeled_costs_usd"],
                "net_profit_usd": res["net_profit_usd"],
                "net_return_pct": res["net_return_pct"],
                "profit_factor": res["profit_factor"],
                "max_drawdown_pct": res["max_drawdown_pct"],
                "cooldown_activations": res["cooldown_activations"],
                "final_lifecycle_state": res["final_lifecycle_state"],
                "rejection_counts": res["rejection_counts"],
                "economically_viable_net_positive": res["net_profit_usd"] > 0.0,
            }
        )

    return {
        "stress_mode": "EXECUTION_AWARE_COST_STRESS",
        "actual_reruns_executed": len(multipliers),
        "executions_held_fixed": False,
        "behavioral_divergence_detected": behavioral_divergence_detected,
        "counts_toward_trial_budget": True,
        "scenarios": scenarios,
    }
