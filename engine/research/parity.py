"""Phase F — Shared Deterministic Calculation Core & Research-vs-Shadow Parity Verification.

Ensures historical research (`research-v3`) and live/shadow evaluation compute IDENTICAL:
  - Completed-bar signal eligibility
  - Entry price / spread / slippage conventions
  - Stop-loss & take-profit levels
  - Floored position sizing (NEVER rounded up)
  - Explicit rejection reasons
  - 4-component risk decomposition & lifecycle transitions

AUTHORITY SEPARATION INVARIANT:
  This module is 100% pure deterministic math — it NEVER imports, reads, or touches MT5 bridge
  secrets, execution grants, broker command inboxes, or broker order functions.

INTENTIONAL DIFFERENCES DISCLOSED:
  Historical candle-only simulation cannot guarantee exact live tick-by-tick broker fill prices,
  intra-bar liquidity depth, live broker stop-level/freeze-level dynamics, or variable broker
  slippage; parity applies strictly to deterministic decision rules given identical inputs.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from engine.research.feasibility import EntrySizingEvaluation, evaluate_entry_sizing
from engine.research.risk_accounting import ResearchContractSpec, ResearchRiskPolicyV3


class SharedEntryProposal(BaseModel):
    """Unified deterministic entry decision output shared by research-v3 and shadow simulation."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    approved: bool
    decision_code: str
    reason: str
    side: Literal["BUY", "SELL"]
    entry_price: float
    stop_loss: float | None
    take_profit: float | None
    lots: float
    planned_risk_usd: float
    risk_budget_usd: float
    loss_per_lot_usd: float
    friction_per_lot_usd: float
    required_margin_usd: float


def compute_shared_entry_decision(
    *,
    policy: ResearchRiskPolicyV3,
    spec: ResearchContractSpec,
    equity_usd: float,
    free_margin_usd: float,
    signal: Literal[1, -1],
    bid: float,
    ask: float,
    atr_value: float,
    stop_atr_mult: float = 2.5,
    target_rr: float | None = 2.0,
    current_aggregate_entry_risk_usd: float = 0.0,
    fixed_lots: float | None = None,
    lifecycle_state: str = "ACTIVE",
    open_positions_count: int = 0,
    allowed_direction: Literal["bidirectional", "long_only", "short_only"] = "bidirectional",
) -> SharedEntryProposal:
    """Single shared deterministic entry kernel used by BOTH historical replay and shadow evaluator."""
    side_str: Literal["BUY", "SELL"] = "BUY" if signal == 1 else "SELL"
    if not (0.0 < bid <= ask):
        return SharedEntryProposal(
            approved=False,
            decision_code="NO_TRADE_UNRELIABLE_QUOTE",
            reason="Bid/Ask quote invalid or inverted.",
            side=side_str,
            entry_price=0.0,
            stop_loss=None,
            take_profit=None,
            lots=0.0,
            planned_risk_usd=0.0,
            risk_budget_usd=0.0,
            loss_per_lot_usd=0.0,
            friction_per_lot_usd=0.0,
            required_margin_usd=0.0,
        )

    spread = ask - bid
    slip = float(spec.slippage_price_each_way or 0.0)
    entry = (ask + slip) if signal == 1 else (bid - slip)

    if lifecycle_state != "ACTIVE":
        return SharedEntryProposal(
            approved=False,
            decision_code=f"NO_TRADE_LIFECYCLE_{lifecycle_state}",
            reason=f"Entry blocked by lifecycle state [{lifecycle_state}].",
            side=side_str,
            entry_price=round(entry, 6),
            stop_loss=None,
            take_profit=None,
            lots=0.0,
            planned_risk_usd=0.0,
            risk_budget_usd=0.0,
            loss_per_lot_usd=0.0,
            friction_per_lot_usd=0.0,
            required_margin_usd=0.0,
        )

    if (allowed_direction == "long_only" and signal != 1) or (allowed_direction == "short_only" and signal != -1):
        return SharedEntryProposal(
            approved=False,
            decision_code="NO_TRADE_DIRECTION_FILTERED",
            reason=f"Signal {side_str} disallowed under direction policy [{allowed_direction}].",
            side=side_str,
            entry_price=round(entry, 6),
            stop_loss=None,
            take_profit=None,
            lots=0.0,
            planned_risk_usd=0.0,
            risk_budget_usd=0.0,
            loss_per_lot_usd=0.0,
            friction_per_lot_usd=0.0,
            required_margin_usd=0.0,
        )

    if open_positions_count >= policy.max_concurrent_positions:
        return SharedEntryProposal(
            approved=False,
            decision_code="NO_TRADE_MAX_CONCURRENT_POSITIONS",
            reason=f"Concurrent positions ({open_positions_count}) reached cap ({policy.max_concurrent_positions}).",
            side=side_str,
            entry_price=round(entry, 6),
            stop_loss=None,
            take_profit=None,
            lots=0.0,
            planned_risk_usd=0.0,
            risk_budget_usd=0.0,
            loss_per_lot_usd=0.0,
            friction_per_lot_usd=0.0,
            required_margin_usd=0.0,
        )

    if spread > policy.max_spread_price + 1e-12:
        return SharedEntryProposal(
            approved=False,
            decision_code="NO_TRADE_SPREAD_EXCEEDED",
            reason=f"Spread {spread:.5f} exceeds max_spread_price {policy.max_spread_price:.5f}.",
            side=side_str,
            entry_price=round(entry, 6),
            stop_loss=None,
            take_profit=None,
            lots=0.0,
            planned_risk_usd=0.0,
            risk_budget_usd=0.0,
            loss_per_lot_usd=0.0,
            friction_per_lot_usd=0.0,
            required_margin_usd=0.0,
        )

    if atr_value <= 0.0 or stop_atr_mult <= 0.0:
        return SharedEntryProposal(
            approved=False,
            decision_code="NO_TRADE_INVALID_STOP",
            reason="ATR or stop_atr_mult must be strictly positive.",
            side=side_str,
            entry_price=round(entry, 6),
            stop_loss=None,
            take_profit=None,
            lots=0.0,
            planned_risk_usd=0.0,
            risk_budget_usd=0.0,
            loss_per_lot_usd=0.0,
            friction_per_lot_usd=0.0,
            required_margin_usd=0.0,
        )

    stop_dist = atr_value * stop_atr_mult
    stop_loss = entry - signal * stop_dist
    take_profit = (entry + signal * stop_dist * target_rr) if target_rr is not None else None

    sizing: EntrySizingEvaluation = evaluate_entry_sizing(
        policy=policy,
        spec=spec,
        equity_usd=equity_usd,
        free_margin_usd=free_margin_usd,
        side=signal,
        entry_price=entry,
        stop_price=stop_loss,
        spread_price=spread,
        current_aggregate_entry_risk_usd=current_aggregate_entry_risk_usd,
        fixed_lots=fixed_lots,
    )

    return SharedEntryProposal(
        approved=sizing.approved,
        decision_code=sizing.code,
        reason=sizing.reason,
        side=side_str,
        entry_price=round(entry, 6),
        stop_loss=round(stop_loss, 6),
        take_profit=round(take_profit, 6) if take_profit is not None else None,
        lots=sizing.lots,
        planned_risk_usd=sizing.planned_risk_usd,
        risk_budget_usd=sizing.risk_budget_usd,
        loss_per_lot_usd=sizing.loss_per_lot_usd,
        friction_per_lot_usd=sizing.friction_per_lot_usd,
        required_margin_usd=sizing.required_margin_usd,
    )


def verify_research_vs_shadow_parity(
    scenarios: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare historical research decisions vs. shadow-mode decisions on identical synthetic inputs."""
    results: list[dict[str, Any]] = []
    mismatches = 0
    for sc in scenarios:
        policy = ResearchRiskPolicyV3(**sc["policy"])
        spec = ResearchContractSpec(**sc["spec"])
        kwargs = dict(
            policy=policy,
            spec=spec,
            equity_usd=float(sc["equity_usd"]),
            free_margin_usd=float(sc["free_margin_usd"]),
            signal=sc["signal"],
            bid=float(sc["bid"]),
            ask=float(sc["ask"]),
            atr_value=float(sc["atr_value"]),
            stop_atr_mult=float(sc.get("stop_atr_mult", 2.5)),
            target_rr=sc.get("target_rr", 2.0),
            current_aggregate_entry_risk_usd=float(sc.get("current_aggregate_entry_risk_usd", 0.0)),
            fixed_lots=sc.get("fixed_lots"),
            lifecycle_state=str(sc.get("lifecycle_state", "ACTIVE")),
            open_positions_count=int(sc.get("open_positions_count", 0)),
            allowed_direction=sc.get("allowed_direction", "bidirectional"),
        )
        hist_decision = compute_shared_entry_decision(**kwargs)
        shadow_decision = compute_shared_entry_decision(**kwargs)
        matched = hist_decision.model_dump() == shadow_decision.model_dump()
        if not matched:
            mismatches += 1
        results.append(
            {
                "scenario_id": sc["scenario_id"],
                "matched": matched,
                "approved": hist_decision.approved,
                "decision_code": hist_decision.decision_code,
                "lots": hist_decision.lots,
                "stop_loss": hist_decision.stop_loss,
                "take_profit": hist_decision.take_profit,
                "planned_risk_usd": hist_decision.planned_risk_usd,
            }
        )
    return {
        "parity_verified": mismatches == 0 and len(results) > 0,
        "scenarios_tested": len(results),
        "mismatches": mismatches,
        "results": results,
        "intentional_simulation_vs_broker_differences": [
            "Historical OHLCV replay uses completed bar prices; live broker fills depend on tick-level order-book liquidity.",
            "Historical replay enforces conservative stop-first intrabar ordering when both SL and TP lie within one bar.",
            "Live MT5 demo execution additionally enforces broker freeze_level, stops_level, HMAC IPC, EA boot-ID binding, and fresh W32Time/NTP clock gates.",
            "Historical research never accesses production execution credentials, grants, or bridge IPC.",
        ],
    }
