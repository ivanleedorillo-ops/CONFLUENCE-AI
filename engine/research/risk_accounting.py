"""Phase B — V2.0.0-rc3 Explicit Research Risk Accounting (`research-risk-v3`).

Resolves Operation 05's verified aggregate-risk defect in `engine/paper/account.py:259-277`
WITHOUT modifying or weakening legacy `ma20-60-protected-v2` or live `DemoRiskConfig`.

Explicitly distinguishes five separate quantitative risk measurements:
  1. `initial_planned_risk_usd`: Immutable expected loss at entry to the original protective stop
     plus conservative modeled round-turn costs.
  2. `remaining_entry_relative_risk_usd`: Remaining capital-at-risk relative to actual entry price
     for remaining open volume if the current protective stop is reached (including exit costs).
     Moves to $0.00 when stop is moved to break-even or locked into profit; increases if stop is
     widened away from entry.
  3. `current_mark_to_stop_exposure_usd`: Potential drop in current marked equity if the position
     exits at its protective stop (legitimately rises as unrealized profit grows).
  4. `unrealized_profit_giveback_usd`: Portion of current unrealized profit surrendered if price
     reverts from current mark back to the protective stop (`>= 0`).
  5. `portfolio_aggregate_risk`: Separates entry-admission risk budget (entry-relative capital risk
     + pending reservations + uncertain execution reservations) from total mark-to-stop exposure,
     unrealized profit giveback, equity drawdown, and optional explicit profit-protection caps.

NON-NEGOTIABLE SAFETY INVARIANTS:
  - Favorable price movement alone NEVER triggers an unauthorized entry-risk breach.
  - Stop-loss removal (`stop_price is None` or `<= 0` or non-finite) is ALWAYS a critical violation.
  - Widening a stop farther from entry increases remaining entry-relative risk and is checked
    against aggregate risk limits.
  - Missing or invalid contract specification fails CLOSED.
"""

from __future__ import annotations

from decimal import Decimal
from math import isclose, isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


RESEARCH_RISK_POLICY_V3 = "research-risk-v3"
LEGACY_MARK_TO_STOP_POLICY_V2 = "ma20-60-protected-v2"


class ResearchContractSpec(BaseModel):
    """Validated instrument contract specification for multi-instrument research (XAUUSD, EURUSD, etc.)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    symbol: str = Field(min_length=3, max_length=32)
    quote_currency: str = Field(default="USD", pattern="^[A-Z]{3}$")
    account_currency: str = Field(default="USD", pattern="^[A-Z]{3}$")
    profit_to_account_fx: float = Field(default=1.0, gt=0.0)
    contract_size: float = Field(gt=0.0)
    tick_size: float = Field(gt=0.0)
    tick_value: float = Field(gt=0.0)
    min_lot: float = Field(gt=0.0)
    max_lot: float = Field(gt=0.0)
    lot_step: float = Field(gt=0.0)
    stop_distance_min_price: float = Field(default=0.0, ge=0.0)
    commission_per_lot_round_turn: float | None = Field(default=7.0, ge=0.0)
    slippage_price_each_way: float | None = Field(default=0.05, ge=0.0)
    other_cost_per_lot: float | None = Field(default=0.0, ge=0.0)
    leverage: float = Field(default=100.0, gt=0.0)
    margin_rate_per_lot: float | None = Field(default=None, gt=0.0)

    @model_validator(mode="after")
    def validate_contract(self) -> "ResearchContractSpec":
        if self.min_lot > self.max_lot:
            raise ValueError("min_lot cannot exceed max_lot.")
        if self.account_currency == self.quote_currency and not isclose(self.profit_to_account_fx, 1.0, rel_tol=1e-6):
            raise ValueError("Same-currency FX rate must equal 1.0.")
        expected_tick_val = self.contract_size * self.tick_size * self.profit_to_account_fx
        if not isclose(expected_tick_val, self.tick_value, rel_tol=0.02):
            raise ValueError(
                f"Inconsistent tick_value ({self.tick_value}) vs contract_size*tick_size*fx ({expected_tick_val:.6f})."
            )
        if Decimal(str(self.min_lot)) % Decimal(str(self.lot_step)) != 0:
            raise ValueError("min_lot must be an exact multiple of lot_step.")
        return self

    @property
    def cash_per_price_unit_per_lot(self) -> float:
        return self.tick_value / self.tick_size

    @property
    def costs_known(self) -> bool:
        return (
            self.commission_per_lot_round_turn is not None
            and self.slippage_price_each_way is not None
            and self.other_cost_per_lot is not None
        )


class ResearchRiskPolicyV3(BaseModel):
    """Explicitly versioned research risk policy separating entry risk from mark-to-stop exposure."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_version: Literal["research-risk-v3", "ma20-60-protected-v2"] = RESEARCH_RISK_POLICY_V3
    max_risk_per_trade_pct: float = Field(default=0.50, ge=0.0, le=5.0)
    max_aggregate_entry_risk_pct: float = Field(default=1.0, gt=0.0, le=5.0)
    # Optional explicit profit-protection / mark-to-stop cap (None = observe mark-to-stop without
    # misclassifying favorable unrealized profit as an unauthorized entry-risk breach).
    max_mark_to_stop_exposure_pct: float | None = Field(default=None, gt=0.0, le=20.0)
    max_unrealized_profit_giveback_pct: float | None = Field(default=None, gt=0.0, le=20.0)
    daily_loss_limit_pct: float = Field(default=2.0, gt=0.0, le=50.0)
    weekly_loss_limit_pct: float = Field(default=4.0, gt=0.0, le=50.0)
    max_drawdown_halt_pct: float = Field(default=5.0, gt=0.0, le=50.0)
    max_concurrent_positions: int = Field(default=1, ge=1, le=10)
    max_spread_price: float = Field(default=0.80, gt=0.0)
    min_free_margin_buffer_ratio: float = Field(default=0.20, ge=0.0, le=0.90)
    isolated_stress_mode: bool = False
    require_protective_stop: bool = True

    @model_validator(mode="after")
    def enforce_caps(self) -> "ResearchRiskPolicyV3":
        if not self.require_protective_stop:
            raise ValueError("Protective stop-loss is mandatory and cannot be disabled.")
        if not self.isolated_stress_mode:
            if self.max_risk_per_trade_pct > 1.0 or self.max_aggregate_entry_risk_pct > 1.0:
                raise ValueError(
                    "Risk > 1.0% requires isolated_stress_mode=True (ordinary research cap is 1.0%)."
                )
        return self


class OpenPositionState(BaseModel):
    """Auditable state of an open research position."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    position_id: str
    symbol: str
    side: Literal[1, -1]  # 1 = LONG, -1 = SHORT
    initial_lots: float = Field(gt=0.0)
    remaining_lots: float = Field(gt=0.0)
    entry_price: float = Field(gt=0.0)
    initial_stop_price: float = Field(gt=0.0)
    current_stop_price: float | None = None
    entry_spread_price: float = Field(ge=0.0)
    initial_planned_risk_usd: float = Field(gt=0.0)
    realized_partial_pnl_usd: float = 0.0

    @model_validator(mode="after")
    def check_volumes(self) -> "OpenPositionState":
        if self.remaining_lots > self.initial_lots + 1e-12:
            raise ValueError("remaining_lots cannot exceed initial_lots.")
        return self


class PositionRiskDecomposition(BaseModel):
    """Explicit 4-component risk breakdown for a single open position."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    position_id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    initial_lots: float
    remaining_lots: float
    entry_price: float
    current_mark_price: float
    current_stop_price: float | None
    stop_intact: bool
    stop_violation_code: str | None = None
    unrealized_net_pnl_usd: float
    initial_planned_risk_usd: float
    remaining_entry_relative_risk_usd: float
    current_mark_to_stop_exposure_usd: float
    unrealized_profit_giveback_usd: float
    locked_profit_at_stop_usd: float
    modeled_exit_cost_usd: float


class PortfolioRiskSnapshot(BaseModel):
    """Explicit portfolio-level risk accounting distinguishing entry budget from equity exposure."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_version: str
    balance_usd: float
    equity_usd: float
    peak_equity_usd: float
    drawdown_pct: float
    open_position_count: int
    total_initial_planned_risk_usd: float
    total_remaining_entry_relative_risk_usd: float
    pending_order_reserved_risk_usd: float
    uncertain_execution_reserved_risk_usd: float
    aggregate_entry_admission_risk_usd: float
    aggregate_entry_risk_limit_usd: float
    remaining_entry_risk_budget_usd: float
    total_mark_to_stop_exposure_usd: float
    total_unrealized_profit_giveback_usd: float
    critical_safety_violations: list[str] = Field(default_factory=list)
    entry_admission_blocked_reasons: list[str] = Field(default_factory=list)
    profit_protection_triggered: bool = False
    new_entry_allowed: bool = True
    positions: list[PositionRiskDecomposition] = Field(default_factory=list)


def compute_initial_planned_risk_usd(
    *,
    side: Literal[1, -1],
    entry_price: float,
    stop_price: float,
    lots: float,
    spread_price: float,
    spec: ResearchContractSpec,
) -> tuple[float, float]:
    """Compute immutable initial planned risk (USD) & modeled round-turn friction (USD) at entry.

    Raises ValueError on invalid/missing contract costs or non-protective stop placement.
    """
    if not isinstance(spec, ResearchContractSpec) or not spec.costs_known:
        raise ValueError("NO_TRADE_UNKNOWN_COSTS")
    if not all(isfinite(v) for v in (entry_price, stop_price, lots, spread_price)):
        raise ValueError("NO_TRADE_INVALID_STOP")
    if lots <= 0.0 or entry_price <= 0.0 or stop_price <= 0.0 or spread_price < 0.0:
        raise ValueError("NO_TRADE_INVALID_STOP")
    assert spec.commission_per_lot_round_turn is not None
    assert spec.slippage_price_each_way is not None
    assert spec.other_cost_per_lot is not None

    distance = float(side * (Decimal(str(entry_price)) - Decimal(str(stop_price))))
    if distance <= 0.0:
        raise ValueError("NO_TRADE_INVALID_STOP")
    clearance = distance - spread_price - spec.slippage_price_each_way
    if clearance <= 0.0 or clearance < spec.stop_distance_min_price:
        raise ValueError("NO_TRADE_INVALID_STOP")

    cash = spec.cash_per_price_unit_per_lot
    friction_per_lot = (
        (spread_price + 2.0 * spec.slippage_price_each_way) * cash
        + spec.commission_per_lot_round_turn
        + spec.other_cost_per_lot
    )
    loss_per_lot = distance * cash + friction_per_lot
    return round(lots * loss_per_lot, 6), round(lots * friction_per_lot, 6)


def evaluate_position_risk(
    *,
    position: OpenPositionState,
    bid: float,
    ask: float,
    spec: ResearchContractSpec,
) -> PositionRiskDecomposition:
    """Compute exact 4-component risk decomposition for one open position.

    - Long marks at `bid`; Short marks at `ask`.
    - Stop removal (`current_stop_price is None` or `<= 0`) flags `STOP_REMOVED_CRITICAL_VIOLATION`
      without crashing so the portfolio evaluator fails closed immediately.
    """
    if not isinstance(spec, ResearchContractSpec) or not spec.costs_known:
        raise ValueError("NO_TRADE_INVALID_CONTRACT")
    if not (isfinite(bid) and isfinite(ask) and 0.0 < bid <= ask):
        raise ValueError("NO_TRADE_UNRELIABLE_QUOTE")

    assert spec.commission_per_lot_round_turn is not None
    assert spec.slippage_price_each_way is not None
    assert spec.other_cost_per_lot is not None

    side = position.side
    rem = position.remaining_lots
    cash = spec.cash_per_price_unit_per_lot
    mark_price = bid if side == 1 else ask
    spread_now = ask - bid

    # Exit execution costs on remaining volume (exit slippage + round-turn commission/fees attributable
    # to remaining lots; spread on exit applies when closing a short on ask, already reflected in `ask`
    # for mark_price and modeled conservatively on stop fill).
    exit_slip_cash = spec.slippage_price_each_way * cash * rem
    comm_other_cash = (spec.commission_per_lot_round_turn + spec.other_cost_per_lot) * rem
    modeled_exit_cost = exit_slip_cash + comm_other_cash

    # Current net unrealized PnL if closed right now at mark_price (minus exit slippage & commission/fees)
    exit_fill_now = mark_price - side * spec.slippage_price_each_way
    unrealized_net = rem * ((exit_fill_now - position.entry_price) * side * cash) - comm_other_cash

    stop = position.current_stop_price
    if stop is None or not isfinite(stop) or stop <= 0.0:
        # Stop removed! Fail-closed critical safety violation.
        return PositionRiskDecomposition(
            position_id=position.position_id,
            symbol=position.symbol,
            side="LONG" if side == 1 else "SHORT",
            initial_lots=position.initial_lots,
            remaining_lots=rem,
            entry_price=position.entry_price,
            current_mark_price=mark_price,
            current_stop_price=None,
            stop_intact=False,
            stop_violation_code="CRITICAL_STOP_LOSS_REMOVED",
            unrealized_net_pnl_usd=round(unrealized_net, 6),
            initial_planned_risk_usd=round(position.initial_planned_risk_usd, 6),
            remaining_entry_relative_risk_usd=round(max(position.initial_planned_risk_usd, rem * mark_price * cash), 6),
            current_mark_to_stop_exposure_usd=round(rem * mark_price * cash, 6),
            unrealized_profit_giveback_usd=round(max(0.0, unrealized_net), 6),
            locked_profit_at_stop_usd=0.0,
            modeled_exit_cost_usd=round(modeled_exit_cost, 6),
        )

    # Expected net PnL relative to actual entry price if closed at current stop (with conservative exit slippage)
    stop_fill = stop - side * spec.slippage_price_each_way
    # For a short position whose stop is a buy-stop, spread on exit is conservatively included if stop is bid-referenced;
    # here stop is already in the triggering side's price convention (bid for long stop, ask for short stop).
    net_pnl_at_stop = rem * ((stop_fill - position.entry_price) * side * cash) - comm_other_cash

    # 1. Remaining entry-relative capital risk: strictly potential LOSS relative to entry price (>= 0)
    #    If stop is at break-even or locked in profit (net_pnl_at_stop >= 0), remaining capital risk is 0!
    remaining_entry_risk = max(0.0, -net_pnl_at_stop)
    locked_profit = max(0.0, net_pnl_at_stop)

    # 2. Current mark-to-stop exposure: potential drop in current marked equity if price moves from
    #    current mark to stop_fill (includes adverse price gap if market already gapped past stop:
    #    mark_price beyond stop means equity already reflects the loss, so additional drop from mark is 0,
    #    while unrealized_net already captures the gap loss).
    #    Note: mark-to-stop drop = max(0, unrealized_net - net_pnl_at_stop).
    mark_to_stop_exposure = max(0.0, unrealized_net - net_pnl_at_stop)

    # 3. Unrealized profit giveback: portion of current positive unrealized profit surrendered before stop.
    #    Equals max(0, unrealized_net) - max(0, net_pnl_at_stop) clamped at >= 0, i.e., if unrealized > 0,
    #    how much of that gain disappears before hitting stop (capped at unrealized_net).
    if unrealized_net > 0.0:
        profit_giveback = max(0.0, unrealized_net - max(0.0, net_pnl_at_stop))
    else:
        profit_giveback = 0.0

    # Keep spread_now referenced cleanly for audit parity
    _ = spread_now

    return PositionRiskDecomposition(
        position_id=position.position_id,
        symbol=position.symbol,
        side="LONG" if side == 1 else "SHORT",
        initial_lots=position.initial_lots,
        remaining_lots=rem,
        entry_price=position.entry_price,
        current_mark_price=mark_price,
        current_stop_price=stop,
        stop_intact=True,
        stop_violation_code=None,
        unrealized_net_pnl_usd=round(unrealized_net, 6),
        initial_planned_risk_usd=round(position.initial_planned_risk_usd, 6),
        remaining_entry_relative_risk_usd=round(remaining_entry_risk, 6),
        current_mark_to_stop_exposure_usd=round(mark_to_stop_exposure, 6),
        unrealized_profit_giveback_usd=round(profit_giveback, 6),
        locked_profit_at_stop_usd=round(locked_profit, 6),
        modeled_exit_cost_usd=round(modeled_exit_cost, 6),
    )


def evaluate_portfolio_risk(
    *,
    policy: ResearchRiskPolicyV3,
    balance_usd: float,
    peak_equity_usd: float,
    open_positions: list[OpenPositionState],
    quotes_by_symbol: dict[str, tuple[float, float]],
    specs_by_symbol: dict[str, ResearchContractSpec],
    pending_order_reserved_risk_usd: float = 0.0,
    uncertain_execution_reserved_risk_usd: float = 0.0,
) -> PortfolioRiskSnapshot:
    """Evaluate portfolio-level risk explicitly separating entry budget vs mark-to-stop exposure.

    - Under `research-risk-v3`:
      * Aggregate entry admission risk = sum(remaining_entry_relative_risk) + pending + uncertain.
      * Favorable price movement NEVER inflates `remaining_entry_relative_risk`, so winning trades
        are NEVER falsely halted as an aggregate entry-risk violation!
      * Stop removal or missing contract spec ALWAYS triggers a critical safety violation (fail closed).
      * Widening an open stop beyond `max_aggregate_entry_risk_pct` blocks new entries and flags
        `UNAUTHORIZED_EXPOSURE_INCREASE` if remaining entry-relative risk exceeds aggregate cap.
      * Optional explicit `max_mark_to_stop_exposure_pct` / `max_unrealized_profit_giveback_pct`
        policies remain enforceable when intentionally configured.
    - Under legacy `ma20-60-protected-v2`:
      * Preserves historical behavior where mark-to-stop exposure counts directly against aggregate cap.
    """
    if not (isfinite(balance_usd) and isfinite(peak_equity_usd) and balance_usd > 0.0 and peak_equity_usd > 0.0):
        raise ValueError("Invalid non-finite or non-positive account equity state.")
    if pending_order_reserved_risk_usd < 0.0 or uncertain_execution_reserved_risk_usd < 0.0:
        raise ValueError("Reserved risk values cannot be negative.")

    decomps: list[PositionRiskDecomposition] = []
    critical_violations: list[str] = []
    entry_blocks: list[str] = []

    for pos in open_positions:
        spec = specs_by_symbol.get(pos.symbol)
        quote = quotes_by_symbol.get(pos.symbol)
        if spec is None or not spec.costs_known:
            critical_violations.append(f"MISSING_OR_INVALID_CONTRACT:{pos.symbol}")
            continue
        if quote is None:
            critical_violations.append(f"MISSING_QUOTE:{pos.symbol}")
            continue
        decomp = evaluate_position_risk(position=pos, bid=quote[0], ask=quote[1], spec=spec)
        decomps.append(decomp)
        if not decomp.stop_intact:
            critical_violations.append(f"{decomp.stop_violation_code}:{pos.position_id}")

    total_unrealized = sum(d.unrealized_net_pnl_usd for d in decomps)
    equity = balance_usd + total_unrealized
    eff_peak = max(peak_equity_usd, equity)
    dd_pct = ((eff_peak - equity) / eff_peak) * 100.0 if eff_peak > 0.0 else 0.0

    tot_initial = sum(d.initial_planned_risk_usd for d in decomps)
    tot_entry_rel = sum(d.remaining_entry_relative_risk_usd for d in decomps)
    tot_mark_to_stop = sum(d.current_mark_to_stop_exposure_usd for d in decomps)
    tot_giveback = sum(d.unrealized_profit_giveback_usd for d in decomps)

    agg_limit_usd = max(0.0, equity * (policy.max_aggregate_entry_risk_pct / 100.0))

    if policy.policy_version == LEGACY_MARK_TO_STOP_POLICY_V2:
        agg_used = tot_mark_to_stop + pending_order_reserved_risk_usd + uncertain_execution_reserved_risk_usd
    else:
        agg_used = tot_entry_rel + pending_order_reserved_risk_usd + uncertain_execution_reserved_risk_usd

    remaining_budget = max(0.0, agg_limit_usd - agg_used)

    # Check unauthorized entry-relative exposure breach (e.g., stop widened farther from entry!)
    if policy.policy_version == RESEARCH_RISK_POLICY_V3:
        if tot_entry_rel > agg_limit_usd + 1e-6:
            # Distinguish adverse equity drop from active stop widening: if any stop was widened beyond
            # initial stop, flag explicit critical violation; otherwise block new entries.
            widened = any(
                (p.current_stop_price is not None)
                and (
                    (p.side == 1 and p.current_stop_price < p.initial_stop_price - 1e-9)
                    or (p.side == -1 and p.current_stop_price > p.initial_stop_price + 1e-9)
                )
                for p in open_positions
            )
            if widened:
                critical_violations.append("UNAUTHORIZED_STOP_WIDENING_EXCEEDS_AGGREGATE_RISK")
            entry_blocks.append("NO_TRADE_AGGREGATE_RISK_LIMIT")
    else:
        if agg_used > agg_limit_usd + 1e-6:
            entry_blocks.append("NO_TRADE_AGGREGATE_RISK_LIMIT")

    if agg_used >= agg_limit_usd - 1e-9 and "NO_TRADE_AGGREGATE_RISK_LIMIT" not in entry_blocks:
        entry_blocks.append("NO_TRADE_AGGREGATE_RISK_LIMIT")

    if len(open_positions) >= policy.max_concurrent_positions:
        entry_blocks.append("NO_TRADE_MAX_CONCURRENT_POSITIONS")

    if dd_pct >= policy.max_drawdown_halt_pct - 1e-9:
        critical_violations.append(f"DRAWDOWN_LIMIT_BREACHED:{dd_pct:.4f}%>={policy.max_drawdown_halt_pct:.2f}%")

    profit_protection_triggered = False
    if policy.max_mark_to_stop_exposure_pct is not None:
        m2s_cap = equity * (policy.max_mark_to_stop_exposure_pct / 100.0)
        if tot_mark_to_stop > m2s_cap + 1e-6:
            profit_protection_triggered = True
            entry_blocks.append("PROFIT_PROTECTION_MARK_TO_STOP_CAP")
    if policy.max_unrealized_profit_giveback_pct is not None:
        gb_cap = equity * (policy.max_unrealized_profit_giveback_pct / 100.0)
        if tot_giveback > gb_cap + 1e-6:
            profit_protection_triggered = True
            entry_blocks.append("PROFIT_PROTECTION_GIVEBACK_CAP")

    new_entry_allowed = (
        len(critical_violations) == 0
        and len(entry_blocks) == 0
        and remaining_budget > 0.0
        and policy.max_risk_per_trade_pct > 0.0
    )

    return PortfolioRiskSnapshot(
        policy_version=policy.policy_version,
        balance_usd=round(balance_usd, 6),
        equity_usd=round(equity, 6),
        peak_equity_usd=round(eff_peak, 6),
        drawdown_pct=round(dd_pct, 6),
        open_position_count=len(open_positions),
        total_initial_planned_risk_usd=round(tot_initial, 6),
        total_remaining_entry_relative_risk_usd=round(tot_entry_rel, 6),
        pending_order_reserved_risk_usd=round(pending_order_reserved_risk_usd, 6),
        uncertain_execution_reserved_risk_usd=round(uncertain_execution_reserved_risk_usd, 6),
        aggregate_entry_admission_risk_usd=round(agg_used, 6),
        aggregate_entry_risk_limit_usd=round(agg_limit_usd, 6),
        remaining_entry_risk_budget_usd=round(remaining_budget, 6),
        total_mark_to_stop_exposure_usd=round(tot_mark_to_stop, 6),
        total_unrealized_profit_giveback_usd=round(tot_giveback, 6),
        critical_safety_violations=critical_violations,
        entry_admission_blocked_reasons=entry_blocks,
        profit_protection_triggered=profit_protection_triggered,
        new_entry_allowed=new_entry_allowed,
        positions=decomps,
    )
