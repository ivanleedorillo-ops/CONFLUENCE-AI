"""Phase E — V2.0.0-rc3 Position-Sizing & Experiment Feasibility Preflight (`feasibility-v3`).

Resolves Operation 05's Family C finding where $1,000 capital + 0.02 fixed lots + 1% risk cap
($10) rejected 60/60 validation signals without pre-registration feasibility screening.

Exact 7 explicit rejection codes (Section 10.2):
  - `NO_TRADE_INSUFFICIENT_RISK_BUDGET`
  - `NO_TRADE_MINIMUM_VOLUME`
  - `NO_TRADE_INSUFFICIENT_MARGIN`
  - `NO_TRADE_INVALID_CONTRACT`
  - `NO_TRADE_UNKNOWN_COSTS`
  - `NO_TRADE_INVALID_STOP`
  - `NO_TRADE_AGGREGATE_RISK_LIMIT`

NON-NEGOTIABLE INVARIANTS:
  - Volume is ALWAYS floored strictly to `lot_step`; NEVER rounded up to `min_lot`.
  - Small-capital research ($1,000) remains fully supported and honestly reported when infeasible.
  - Zero cent-account or real-money functionality introduced.
  - Any inspection of historical bars for feasibility counts as research exposure and returns an
    explicit `exposure_record` (STRICTLY permitted on training data ONLY — NEVER validation/holdout!).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, localcontext
from math import isfinite
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from engine.research.risk_accounting import ResearchContractSpec, ResearchRiskPolicyV3


RejectionCode = Literal[
    "APPROVED",
    "NO_TRADE_INSUFFICIENT_RISK_BUDGET",
    "NO_TRADE_MINIMUM_VOLUME",
    "NO_TRADE_INSUFFICIENT_MARGIN",
    "NO_TRADE_INVALID_CONTRACT",
    "NO_TRADE_UNKNOWN_COSTS",
    "NO_TRADE_INVALID_STOP",
    "NO_TRADE_AGGREGATE_RISK_LIMIT",
]


class EntrySizingEvaluation(BaseModel):
    """Single deterministic entry sizing & feasibility verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    approved: bool
    code: RejectionCode
    reason: str
    lots: float = 0.0
    planned_risk_usd: float = 0.0
    risk_budget_usd: float = 0.0
    loss_per_lot_usd: float = 0.0
    friction_per_lot_usd: float = 0.0
    required_margin_usd: float = 0.0
    free_margin_after_usd: float = 0.0
    sizing_mode: Literal["fixed_protected", "equity_risk_percentage"] = "equity_risk_percentage"


def floor_lots_strict(budget_usd: float, loss_per_lot_usd: float, spec: ResearchContractSpec) -> float:
    """Strictly floor affordable lots to `lot_step`; return 0.0 if below `min_lot` (NEVER round up)."""
    if not (isfinite(budget_usd) and isfinite(loss_per_lot_usd) and budget_usd > 0.0 and loss_per_lot_usd > 0.0):
        return 0.0
    with localcontext() as ctx:
        ctx.prec = 64
        step = Decimal(str(spec.lot_step))
        max_steps = Decimal(str(spec.max_lot)) // step
        affordable_steps = Decimal(str(budget_usd)) // (Decimal(str(loss_per_lot_usd)) * step)
        steps = min(max_steps, affordable_steps)
        lots = steps * step
        if lots < Decimal(str(spec.min_lot)):
            return 0.0
        return float(lots)


def estimate_required_margin_usd(
    *,
    lots: float,
    entry_price: float,
    spec: ResearchContractSpec,
) -> float:
    """Estimate initial margin required for `lots` using explicit margin rate or leverage fallback."""
    if spec.margin_rate_per_lot is not None:
        return round(lots * spec.margin_rate_per_lot, 6)
    notional = lots * spec.contract_size * entry_price * spec.profit_to_account_fx
    return round(notional / max(spec.leverage, 1.0), 6)


def evaluate_entry_sizing(
    *,
    policy: ResearchRiskPolicyV3,
    spec: ResearchContractSpec | None,
    equity_usd: float,
    free_margin_usd: float,
    side: Literal[1, -1],
    entry_price: float,
    stop_price: float | None,
    spread_price: float,
    current_aggregate_entry_risk_usd: float = 0.0,
    fixed_lots: float | None = None,
) -> EntrySizingEvaluation:
    """Evaluate single-trade sizing with explicit 7-code rejection taxonomy."""
    mode: Literal["fixed_protected", "equity_risk_percentage"] = (
        "fixed_protected" if fixed_lots is not None else "equity_risk_percentage"
    )
    if spec is None or not isinstance(spec, ResearchContractSpec):
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INVALID_CONTRACT",
            reason="Missing or invalid instrument contract specification.",
            sizing_mode=mode,
        )
    if not spec.costs_known:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_UNKNOWN_COSTS",
            reason="Commission, slippage, or other broker fee is unknown (fail-closed).",
            sizing_mode=mode,
        )
    if (
        stop_price is None
        or not all(isfinite(v) for v in (equity_usd, free_margin_usd, entry_price, stop_price, spread_price, current_aggregate_entry_risk_usd))
        or equity_usd <= 0.0
        or entry_price <= 0.0
        or stop_price <= 0.0
        or spread_price < 0.0
        or current_aggregate_entry_risk_usd < 0.0
    ):
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INVALID_STOP",
            reason="Invalid or non-finite stop-loss, entry price, or equity input.",
            sizing_mode=mode,
        )

    assert spec.commission_per_lot_round_turn is not None
    assert spec.slippage_price_each_way is not None
    assert spec.other_cost_per_lot is not None

    distance = float(side * (Decimal(str(entry_price)) - Decimal(str(stop_price))))
    clearance = distance - spread_price - spec.slippage_price_each_way
    if distance <= 0.0 or clearance <= 0.0 or clearance < spec.stop_distance_min_price:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INVALID_STOP",
            reason=f"Stop distance ({distance:.5f}) fails minimum protective clearance ({clearance:.5f}).",
            sizing_mode=mode,
        )

    agg_limit = equity_usd * (policy.max_aggregate_entry_risk_pct / 100.0)
    agg_remaining = agg_limit - current_aggregate_entry_risk_usd
    if agg_remaining <= 1e-9:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_AGGREGATE_RISK_LIMIT",
            reason=f"Aggregate entry risk ({current_aggregate_entry_risk_usd:.2f}) reached cap ({agg_limit:.2f}).",
            sizing_mode=mode,
        )

    per_trade_budget = equity_usd * (policy.max_risk_per_trade_pct / 100.0)
    effective_budget = min(per_trade_budget, agg_remaining)
    if effective_budget <= 1e-9:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INSUFFICIENT_RISK_BUDGET",
            reason="Per-trade risk budget is zero or negative.",
            sizing_mode=mode,
        )

    cash = spec.cash_per_price_unit_per_lot
    friction_per_lot = (
        (spread_price + 2.0 * spec.slippage_price_each_way) * cash
        + spec.commission_per_lot_round_turn
        + spec.other_cost_per_lot
    )
    loss_per_lot = distance * cash + friction_per_lot
    if not isfinite(loss_per_lot) or loss_per_lot <= 0.0:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INVALID_STOP",
            reason="Calculated per-lot loss is non-positive or non-finite.",
            sizing_mode=mode,
        )

    min_lot_risk = spec.min_lot * loss_per_lot
    affordable_lots = floor_lots_strict(effective_budget, loss_per_lot, spec)

    if fixed_lots is not None:
        if (
            fixed_lots < spec.min_lot
            or fixed_lots > spec.max_lot
            or Decimal(str(fixed_lots)) % Decimal(str(spec.lot_step)) != 0
        ):
            return EntrySizingEvaluation(
                approved=False,
                code="NO_TRADE_MINIMUM_VOLUME",
                reason=f"Requested fixed_lots ({fixed_lots}) violates broker volume bounds/step.",
                risk_budget_usd=round(effective_budget, 4),
                loss_per_lot_usd=round(loss_per_lot, 4),
                friction_per_lot_usd=round(friction_per_lot, 4),
                sizing_mode=mode,
            )
        if fixed_lots > affordable_lots + 1e-12:
            # Distinguish minimum-volume impossibility from fixed-lot overshoot
            code: RejectionCode = (
                "NO_TRADE_MINIMUM_VOLUME"
                if min_lot_risk > effective_budget + 1e-9
                else "NO_TRADE_INSUFFICIENT_RISK_BUDGET"
            )
            return EntrySizingEvaluation(
                approved=False,
                code=code,
                reason=(
                    f"Fixed lots ({fixed_lots:.2f}) risk ${fixed_lots * loss_per_lot:.2f} exceeds "
                    f"budget ${effective_budget:.2f} (min_lot {spec.min_lot:.2f} risk=${min_lot_risk:.2f})."
                ),
                risk_budget_usd=round(effective_budget, 4),
                loss_per_lot_usd=round(loss_per_lot, 4),
                friction_per_lot_usd=round(friction_per_lot, 4),
                sizing_mode=mode,
            )
        lots = fixed_lots
    else:
        if affordable_lots <= 0.0:
            return EntrySizingEvaluation(
                approved=False,
                code="NO_TRADE_MINIMUM_VOLUME",
                reason=(
                    f"Minimum volume {spec.min_lot:.2f} lots requires ${min_lot_risk:.2f} risk, "
                    f"exceeding budget ${effective_budget:.2f} (NEVER rounded up)."
                ),
                risk_budget_usd=round(effective_budget, 4),
                loss_per_lot_usd=round(loss_per_lot, 4),
                friction_per_lot_usd=round(friction_per_lot, 4),
                sizing_mode=mode,
            )
        lots = affordable_lots

    planned_risk = lots * loss_per_lot
    if planned_risk > effective_budget + 1e-6:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INSUFFICIENT_RISK_BUDGET",
            reason=f"Planned risk ${planned_risk:.2f} exceeds effective budget ${effective_budget:.2f}.",
            risk_budget_usd=round(effective_budget, 4),
            loss_per_lot_usd=round(loss_per_lot, 4),
            friction_per_lot_usd=round(friction_per_lot, 4),
            sizing_mode=mode,
        )

    req_margin = estimate_required_margin_usd(lots=lots, entry_price=entry_price, spec=spec)
    min_free_after = equity_usd * policy.min_free_margin_buffer_ratio
    free_after = free_margin_usd - req_margin
    if req_margin > free_margin_usd or free_after < min_free_after - 1e-6:
        return EntrySizingEvaluation(
            approved=False,
            code="NO_TRADE_INSUFFICIENT_MARGIN",
            reason=(
                f"Required margin ${req_margin:.2f} leaves ${free_after:.2f} free margin "
                f"(below required buffer ${min_free_after:.2f})."
            ),
            risk_budget_usd=round(effective_budget, 4),
            loss_per_lot_usd=round(loss_per_lot, 4),
            friction_per_lot_usd=round(friction_per_lot, 4),
            required_margin_usd=round(req_margin, 4),
            free_margin_after_usd=round(free_after, 4),
            sizing_mode=mode,
        )

    return EntrySizingEvaluation(
        approved=True,
        code="APPROVED",
        reason="Sizing, stop clearance, risk budget, and margin buffer passed.",
        lots=round(lots, 6),
        planned_risk_usd=round(planned_risk, 4),
        risk_budget_usd=round(effective_budget, 4),
        loss_per_lot_usd=round(loss_per_lot, 4),
        friction_per_lot_usd=round(friction_per_lot, 4),
        required_margin_usd=round(req_margin, 4),
        free_margin_after_usd=round(free_after, 4),
        sizing_mode=mode,
    )


def evaluate_experiment_feasibility_on_training(
    *,
    training_df: pd.DataFrame,
    dataset_id: str,
    partition_label: str,
    operation_id: str,
    hypothesis_id: str,
    spec: ResearchContractSpec,
    policy: ResearchRiskPolicyV3,
    starting_capital_usd: float,
    stop_atr_mult: float = 2.5,
    atr_period: int = 14,
    fixed_lots: float | None = None,
    fallback_spread_points: float = 25.0,
    point_size: float = 0.01,
    min_feasible_bar_ratio: float = 0.25,
) -> dict[str, Any]:
    """Pre-registration feasibility preflight strictly on PERMITTED TRAINING DATA ONLY.

    Refuses validation or holdout partitions to prevent selection leakage!
    Records explicit data-exposure metadata for the exposure ledger.
    """
    pl = partition_label.strip().lower()
    if "validation" in pl or "holdout" in pl:
        raise PermissionError(
            f"BLOCKED: Feasibility preflight cannot inspect [{partition_label}] data; training data ONLY."
        )
    if training_df is None or len(training_df) < max(30, atr_period + 5):
        raise ValueError("Training dataframe too short for feasibility assessment.")

    highs = training_df["high"].to_numpy(dtype=np.float64)
    lows = training_df["low"].to_numpy(dtype=np.float64)
    closes = training_df["close"].to_numpy(dtype=np.float64)
    spreads = (
        training_df["spread"].to_numpy(dtype=np.float64)
        if "spread" in training_df.columns
        else np.full(len(training_df), fallback_spread_points)
    )
    prev_c = np.concatenate([[closes[0]], closes[:-1]])
    tr = np.maximum(highs - lows, np.maximum(np.abs(highs - prev_c), np.abs(lows - prev_c)))
    atr_vals = pd.Series(tr).rolling(atr_period, min_periods=atr_period).mean().to_numpy()

    valid_idxs = [i for i in range(atr_period, len(training_df)) if np.isfinite(atr_vals[i]) and atr_vals[i] > 0]
    # Sample up to 500 evenly spaced training bars for fast, deterministic coverage across regimes
    if len(valid_idxs) > 500:
        sample_idxs = [valid_idxs[int(k)] for k in np.linspace(0, len(valid_idxs) - 1, 500).astype(int)]
    else:
        sample_idxs = valid_idxs

    approved_count = 0
    rejection_counts: dict[str, int] = {}
    lots_observed: list[float] = []
    risks_observed: list[float] = []
    stop_dists: list[float] = []

    for idx in sample_idxs:
        sp_pts = float(spreads[idx]) if (np.isfinite(spreads[idx]) and spreads[idx] > 0) else fallback_spread_points
        sp_price = sp_pts * point_size
        entry_ask = float(closes[idx]) + sp_price + float(spec.slippage_price_each_way or 0.0)
        stop_dist = float(atr_vals[idx]) * stop_atr_mult
        stop_dists.append(stop_dist)
        res = evaluate_entry_sizing(
            policy=policy,
            spec=spec,
            equity_usd=starting_capital_usd,
            free_margin_usd=starting_capital_usd,
            side=1,
            entry_price=entry_ask,
            stop_price=entry_ask - stop_dist,
            spread_price=sp_price,
            fixed_lots=fixed_lots,
        )
        if res.approved:
            approved_count += 1
            lots_observed.append(res.lots)
            risks_observed.append(res.planned_risk_usd)
        else:
            rejection_counts[res.code] = rejection_counts.get(res.code, 0) + 1

    total_checked = len(sample_idxs)
    feasible_ratio = (approved_count / total_checked) if total_checked > 0 else 0.0
    feasible = feasible_ratio >= min_feasible_bar_ratio

    ts_start = str(pd.Timestamp(training_df["timestamp_utc"].iloc[0]).isoformat()) if "timestamp_utc" in training_df.columns else "unknown"
    ts_end = str(pd.Timestamp(training_df["timestamp_utc"].iloc[-1]).isoformat()) if "timestamp_utc" in training_df.columns else "unknown"

    return {
        "feasible": feasible,
        "feasibility_verdict": "FEASIBLE" if feasible else "INFEASIBLE_FOR_CAPITAL_AND_SIZING",
        "symbol": spec.symbol,
        "starting_capital_usd": round(starting_capital_usd, 2),
        "risk_per_trade_pct": policy.max_risk_per_trade_pct,
        "fixed_lots": fixed_lots,
        "stop_atr_mult": stop_atr_mult,
        "bars_sampled": total_checked,
        "feasible_bars_count": approved_count,
        "feasible_bar_ratio": round(feasible_ratio, 4),
        "min_required_feasible_ratio": min_feasible_bar_ratio,
        "rejection_breakdown": rejection_counts,
        "median_stop_distance_price": round(float(np.median(stop_dists)), 5) if stop_dists else None,
        "p90_stop_distance_price": round(float(np.quantile(stop_dists, 0.90)), 5) if stop_dists else None,
        "median_approved_lots": round(float(np.median(lots_observed)), 4) if lots_observed else 0.0,
        "median_planned_risk_usd": round(float(np.median(risks_observed)), 4) if risks_observed else 0.0,
        "exposure_record": {
            "dataset_id": dataset_id,
            "partition": partition_label,
            "time_range_utc": f"{ts_start} -> {ts_end}",
            "operation_id": operation_id,
            "strategy_or_hypothesis_id": hypothesis_id,
            "purpose": "pre_registration_sizing_feasibility_preflight",
            "exposure_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        },
    }
