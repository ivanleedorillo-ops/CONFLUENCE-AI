"""Production-quality deterministic Risk Gate for V1.8 MT5 Demo Execution (Phase 5).

Reuses and extends `engine/paper/risk.py` without modifying historical regression semantics.

NON-NEGOTIABLE INVARIANTS:
- Broker symbol specifications (contract_size, tick_size, tick_value, volume_min/max/step,
  stops_level, freeze_level, margin, profit/account currency) are validated per broker — never
  hardcoded to one broker's XAUUSD assumptions.
- Volume is ALWAYS floored to `volume_step`; NEVER rounded up to `volume_min`.
- If minimum broker volume exceeds the authorized risk budget, returns `NO_TRADE_INSUFFICIENT_RISK_BUDGET`.
- Every auto-opened demo position MUST carry a valid protective stop-loss.
- Ordinary demo risk cap is 1.0% per position & aggregate (default 0.50%, 0% disables entries).
  Values > 1% (up to 5%) belong exclusively to isolated historical stress tests, NEVER demo execution.
- Martingale, loss-recovery doubling, unlimited grid, auto leverage/risk escalation, stop removal,
  and AI risk-limit overrides are strictly prohibited.
- A stop-loss is a protective instruction, NOT a guaranteed maximum realized loss (gaps/slippage disclosed).
"""

from __future__ import annotations

from decimal import Decimal, localcontext
from math import isclose, isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from engine.execution.account import MT5AccountSnapshot, compute_equity_allocation


PROHIBITED_RISK_BEHAVIORS: frozenset[str] = frozenset(
    {
        "martingale",
        "loss_recovery_doubling",
        "unlimited_grid_averaging",
        "automatic_leverage_increase",
        "automatic_risk_escalation_after_loss",
        "stop_removal_to_avoid_loss",
        "unbounded_position_accumulation",
        "ai_risk_limit_override",
    }
)


class BrokerSymbolSpec(BaseModel):
    """Broker-reported contract specification for arbitrary FX/metal instruments."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    symbol: str = Field(min_length=3, max_length=32)
    digits: int = Field(ge=0, le=8)
    point: float = Field(gt=0.0)
    contract_size: float = Field(gt=0.0)
    tick_size: float = Field(gt=0.0)
    tick_value: float = Field(gt=0.0)
    volume_min: float = Field(gt=0.0)
    volume_max: float = Field(gt=0.0)
    volume_step: float = Field(gt=0.0)
    stops_level_points: int = Field(default=0, ge=0)
    freeze_level_points: int = Field(default=0, ge=0)
    currency_profit: str = Field(pattern="^[A-Z]{3}$")
    account_currency: str = Field(pattern="^[A-Z]{3}$")
    profit_to_account_fx: float = Field(default=1.0, gt=0.0)
    margin_rate_per_lot: float | None = Field(default=None, gt=0.0)
    commission_per_lot_round_turn: float = Field(default=7.0, ge=0.0)
    slippage_points_each_way: float = Field(default=5.0, ge=0.0)
    other_cost_per_lot: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def validate_broker_spec(self) -> "BrokerSymbolSpec":
        if self.volume_min > self.volume_max:
            raise ValueError("Broker volume_min cannot exceed volume_max.")
        if self.account_currency == self.currency_profit and not isclose(self.profit_to_account_fx, 1.0, rel_tol=1e-6):
            raise ValueError("Same-currency FX rate must be 1.0.")
        expected_tick_val = self.contract_size * self.tick_size * self.profit_to_account_fx
        if not isclose(expected_tick_val, self.tick_value, rel_tol=0.02):
            raise ValueError(
                f"Broker tick_value ({self.tick_value}) disagrees with contract_size*tick_size*fx ({expected_tick_val:.6f})."
            )
        if Decimal(str(self.volume_min)) % Decimal(str(self.volume_step)) != 0:
            raise ValueError("volume_min must be an exact multiple of volume_step.")
        return self

    @property
    def cash_per_price_unit_per_lot(self) -> float:
        return self.tick_value / self.tick_size

    @property
    def min_stop_distance_price(self) -> float:
        return self.stops_level_points * self.point

    @property
    def freeze_distance_price(self) -> float:
        return self.freeze_level_points * self.point

    @property
    def slippage_price_each_way(self) -> float:
        return self.slippage_points_each_way * self.point


class DemoRiskConfig(BaseModel):
    """Phase 5.1 conservative experimental defaults for native demo testing."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    risk_per_position_pct: float = Field(default=0.50, ge=0.0, le=5.0)
    ordinary_hard_cap_pct: float = Field(default=1.0, gt=0.0, le=1.0)
    aggregate_open_risk_pct: float = Field(default=1.0, ge=0.0, le=5.0)
    daily_loss_limit_pct: float = Field(default=2.0, gt=0.0, le=20.0)
    weekly_loss_limit_pct: float = Field(default=4.0, gt=0.0, le=40.0)
    peak_session_drawdown_limit_pct: float = Field(default=5.0, gt=0.0, le=50.0)
    consecutive_loss_limit: int = Field(default=3, ge=1, le=20)
    max_concurrent_ai_positions: int = Field(default=1, ge=1, le=5)
    allocated_strategy_budget_usd: float = Field(default=10000.0, gt=0.0)
    max_spread_price: float = Field(default=0.80, gt=0.0)
    max_equity_snapshot_age_seconds: float = Field(default=15.0, gt=0.0, le=60.0)
    min_free_margin_buffer_ratio: float = Field(default=0.20, ge=0.0, le=0.90)
    isolated_historical_stress_mode: bool = False
    stop_mode: Literal["fixed", "atr", "structure"] = "atr"
    stop_atr_multiplier: float = Field(default=2.5, gt=0.0, le=10.0)
    target_rr: Literal[1.0, 1.5, 2.0, 3.0] | None = 2.0
    enable_trailing_stop: bool = False
    enable_time_exit: bool = False
    enable_structure_exit: bool = False

    @model_validator(mode="after")
    def enforce_ordinary_caps(self) -> "DemoRiskConfig":
        if not self.isolated_historical_stress_mode:
            if self.risk_per_position_pct > self.ordinary_hard_cap_pct:
                raise ValueError(
                    f"Demo risk_per_position_pct ({self.risk_per_position_pct}%) exceeds ordinary cap ({self.ordinary_hard_cap_pct}%). "
                    "Values >1% belong exclusively in isolated historical stress testing."
                )
            if self.aggregate_open_risk_pct > self.ordinary_hard_cap_pct:
                raise ValueError(
                    f"Demo aggregate_open_risk_pct ({self.aggregate_open_risk_pct}%) exceeds ordinary cap ({self.ordinary_hard_cap_pct}%)."
                )
        return self


class SessionRiskLedger(BaseModel):
    """Realized and mark-to-market risk state for circuit-breaker enforcement."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    daily_anchor_equity: float = Field(gt=0.0)
    weekly_anchor_equity: float = Field(gt=0.0)
    session_peak_equity: float = Field(gt=0.0)
    current_open_risk_cash: float = Field(default=0.0, ge=0.0)
    open_ai_positions_count: int = Field(default=0, ge=0)
    consecutive_losses: int = Field(default=0, ge=0)
    halted: bool = False
    halt_reason: str | None = None


class RiskDecision(BaseModel):
    """Auditable deterministic risk engine output."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    approved: bool
    decision_code: str
    reason: str
    symbol: str
    side: Literal["BUY", "SELL"]
    approved_volume: float = 0.0
    planned_entry_price: float = 0.0
    stop_loss: float = 0.0
    take_profit: float | None = None
    stop_distance_price: float = 0.0
    estimated_loss_per_lot: float = 0.0
    estimated_friction_per_lot: float = 0.0
    planned_cash_risk: float = 0.0
    authorized_risk_budget: float = 0.0
    effective_risk_capital: float = 0.0
    required_margin_estimate: float = 0.0
    free_margin_available: float = 0.0
    entry_breakeven_price: float | None = None
    cost_adjusted_breakeven_price: float | None = None
    gross_rr: float | None = None
    cost_adjusted_rr: float | None = None
    caveat: str = (
        "Stop-loss is a protective instruction, not a guaranteed maximum realized loss; "
        "market gaps, slippage, and broker execution delays may cause realized losses to exceed planned risk."
    )


def floor_volume_to_step(budget: float, loss_per_lot: float, spec: BrokerSymbolSpec) -> float:
    """Floor lot size strictly to broker volume_step; NEVER round up to volume_min."""
    if not isfinite(budget) or not isfinite(loss_per_lot) or budget <= 0 or loss_per_lot <= 0:
        return 0.0
    with localcontext() as ctx:
        ctx.prec = 64
        step = Decimal(str(spec.volume_step))
        max_steps = Decimal(str(spec.volume_max)) // step
        affordable_steps = Decimal(str(budget)) // (Decimal(str(loss_per_lot)) * step)
        steps = min(max_steps, affordable_steps)
        lots = steps * step
        if lots < Decimal(str(spec.volume_min)):
            return 0.0
        return float(lots)


def compute_breakeven_levels(
    *,
    side: Literal["BUY", "SELL"],
    entry_price: float,
    spread_price: float,
    spec: BrokerSymbolSpec,
) -> tuple[float, float]:
    """Distinguish entry-price breakeven vs. estimated cost-adjusted breakeven (Phase 5.3)."""
    direction = 1.0 if side == "BUY" else -1.0
    cash_per_unit = spec.cash_per_price_unit_per_lot
    commission_price_equiv = (spec.commission_per_lot_round_turn + spec.other_cost_per_lot) / cash_per_unit
    # Exit side pays spread (for short exiting on ask, or long closing on bid already captured on entry ask)
    # plus exit slippage + round-turn commission equivalent
    total_cost_price_offset = commission_price_equiv + spec.slippage_price_each_way
    entry_be = round(entry_price, spec.digits)
    cost_adj_be = round(entry_price + direction * total_cost_price_offset, spec.digits)
    return entry_be, cost_adj_be


def assert_no_prohibited_behavior(requested_flags: dict[str, Any] | None) -> None:
    """Explicitly reject any attempt to configure martingale, doubling, grid, or AI overrides."""
    if not requested_flags:
        return
    for key, val in requested_flags.items():
        if key.lower() in PROHIBITED_RISK_BEHAVIORS and bool(val):
            raise ValueError(f"PROHIBITED RISK BEHAVIOR [{key}]: rejected by deterministic risk engine.")


def evaluate_demo_entry_risk(
    *,
    config: DemoRiskConfig,
    spec: BrokerSymbolSpec,
    account: MT5AccountSnapshot,
    ledger: SessionRiskLedger,
    side: Literal["BUY", "SELL"],
    bid: float,
    ask: float,
    stop_loss: float | None,
    take_profit: float | None = None,
    clock_verified: bool = True,
    now_utc: Any = None,
    prohibited_flags: dict[str, Any] | None = None,
) -> RiskDecision:
    """Execute the full Phase 5.2 deterministic sizing & risk verification pipeline."""
    assert_no_prohibited_behavior(prohibited_flags)

    def reject(code: str, reason: str, **extra: Any) -> RiskDecision:
        return RiskDecision(
            approved=False,
            decision_code=code,
            reason=reason,
            symbol=spec.symbol,
            side=side,
            free_margin_available=max(0.0, account.free_margin),
            **extra,
        )

    if config.isolated_historical_stress_mode:
        return reject(
            "NO_TRADE_STRESS_MODE_FORBIDDEN_IN_DEMO",
            "Isolated historical stress configuration (>1% risk) cannot execute on a live/demo broker account.",
        )

    if not clock_verified:
        return reject(
            "NO_TRADE_UNVERIFIED_CLOCK_OR_FEED",
            "Clock integrity or market feed is unverified/quarantined.",
        )

    if ledger.halted:
        return reject("NO_TRADE_RISK_HALT_ACTIVE", f"Risk circuit breaker active: {ledger.halt_reason or 'halted'}.")

    if config.risk_per_position_pct == 0.0:
        return reject("NO_TRADE_RISK_DISABLED_ZERO", "Configured risk_per_position_pct is 0% (entries disabled).")

    if account.currency != spec.account_currency:
        return reject(
            "NO_TRADE_ACCOUNT_CURRENCY_MISMATCH",
            f"Account currency [{account.currency}] does not match symbol spec account_currency [{spec.account_currency}].",
        )

    snap_age = account.age_seconds(now_utc)
    if snap_age < -5.0 or snap_age > config.max_equity_snapshot_age_seconds:
        return reject(
            "NO_TRADE_STALE_EQUITY_SNAPSHOT",
            f"Account equity snapshot age ({snap_age:.2f}s) exceeds max allowed ({config.max_equity_snapshot_age_seconds}s).",
        )

    if not all(isfinite(v) for v in (bid, ask, account.equity, account.balance, account.free_margin)):
        return reject("NO_TRADE_NONFINITE_INPUT", "Non-finite quote or account values detected.")

    if not (0 < bid < ask):
        return reject("NO_TRADE_UNRELIABLE_QUOTE", f"Invalid bid/ask quote: bid={bid}, ask={ask}.")

    spread = ask - bid
    if spread > config.max_spread_price:
        return reject(
            "NO_TRADE_EXCESSIVE_SPREAD",
            f"Current spread ({spread:.5f}) exceeds max_spread_price ({config.max_spread_price:.5f}).",
        )

    if ledger.open_ai_positions_count >= config.max_concurrent_ai_positions:
        return reject(
            "NO_TRADE_MAX_CONCURRENT_POSITIONS",
            f"Open AI positions ({ledger.open_ai_positions_count}) reached max ({config.max_concurrent_ai_positions}).",
        )

    if ledger.consecutive_losses >= config.consecutive_loss_limit:
        return reject(
            "NO_TRADE_CONSECUTIVE_LOSS_LIMIT",
            f"Consecutive losses ({ledger.consecutive_losses}) reached circuit breaker ({config.consecutive_loss_limit}).",
        )

    # Check daily, weekly, and session peak drawdown circuit breakers
    daily_loss_pct = max(0.0, (ledger.daily_anchor_equity - account.equity) / ledger.daily_anchor_equity * 100.0)
    if daily_loss_pct >= config.daily_loss_limit_pct:
        return reject(
            "NO_TRADE_DAILY_LOSS_LIMIT",
            f"Daily loss ({daily_loss_pct:.2f}%) reached circuit breaker ({config.daily_loss_limit_pct:.2f}%).",
        )

    weekly_loss_pct = max(0.0, (ledger.weekly_anchor_equity - account.equity) / ledger.weekly_anchor_equity * 100.0)
    if weekly_loss_pct >= config.weekly_loss_limit_pct:
        return reject(
            "NO_TRADE_WEEKLY_LOSS_LIMIT",
            f"Weekly loss ({weekly_loss_pct:.2f}%) reached circuit breaker ({config.weekly_loss_limit_pct:.2f}%).",
        )

    peak_dd_pct = max(0.0, (ledger.session_peak_equity - account.equity) / ledger.session_peak_equity * 100.0)
    if peak_dd_pct >= config.peak_session_drawdown_limit_pct:
        return reject(
            "NO_TRADE_PEAK_DRAWDOWN_LIMIT",
            f"Session peak drawdown ({peak_dd_pct:.2f}%) reached limit ({config.peak_session_drawdown_limit_pct:.2f}%).",
        )

    # Mandatory protective stop verification
    if stop_loss is None or not isfinite(stop_loss) or stop_loss <= 0:
        return reject("NO_TRADE_INVALID_PROTECTIVE_STOP", "Every demo entry requires a valid positive protective stop-loss.")

    direction = 1.0 if side == "BUY" else -1.0
    planned_entry = (ask if side == "BUY" else bid) + direction * spec.slippage_price_each_way
    stop_distance = direction * (planned_entry - stop_loss)
    min_clearance = max(spec.min_stop_distance_price, spec.freeze_distance_price)
    if stop_distance <= 0 or (stop_distance - spread - spec.slippage_price_each_way) <= 0:
        return reject(
            "NO_TRADE_INVALID_PROTECTIVE_STOP",
            f"Protective stop ({stop_loss}) is on wrong side or inside spread+slippage clearance.",
            planned_entry_price=round(planned_entry, spec.digits),
            stop_loss=stop_loss,
        )
    if stop_distance < min_clearance:
        return reject(
            "NO_TRADE_STOP_BELOW_BROKER_STOPS_LEVEL",
            f"Stop distance ({stop_distance:.5f}) is below broker stops/freeze level ({min_clearance:.5f}).",
            planned_entry_price=round(planned_entry, spec.digits),
            stop_loss=stop_loss,
        )

    # Compute allocation-bounded risk capital (Phase 3.3)
    alloc = compute_equity_allocation(
        broker_equity=account.equity,
        allocated_strategy_budget=config.allocated_strategy_budget_usd,
        risk_per_trade_pct=config.risk_per_position_pct,
        aggregate_risk_cap_pct=config.aggregate_open_risk_pct,
        current_total_open_risk=ledger.current_open_risk_cash,
        currency=account.currency,
    )

    # Also bound by remaining daily / weekly / peak drawdown dollar headroom
    daily_headroom = max(0.0, ledger.daily_anchor_equity * (config.daily_loss_limit_pct / 100.0) - max(0.0, ledger.daily_anchor_equity - account.equity))
    weekly_headroom = max(0.0, ledger.weekly_anchor_equity * (config.weekly_loss_limit_pct / 100.0) - max(0.0, ledger.weekly_anchor_equity - account.equity))
    peak_headroom = max(0.0, ledger.session_peak_equity * (config.peak_session_drawdown_limit_pct / 100.0) - max(0.0, ledger.session_peak_equity - account.equity))
    authorized_budget = min(alloc.planned_cash_risk_per_trade, daily_headroom, weekly_headroom, peak_headroom)
    if authorized_budget <= 0:
        return reject(
            "NO_TRADE_AGGREGATE_OR_HEADROOM_EXHAUSTED",
            "Remaining aggregate risk or drawdown headroom is zero.",
            effective_risk_capital=alloc.effective_risk_capital,
        )

    # Broker-specific loss per lot including spread, 2-way slippage, commission, other fees
    cash_per_unit = spec.cash_per_price_unit_per_lot
    friction_per_lot = (spread + 2.0 * spec.slippage_price_each_way) * cash_per_unit + spec.commission_per_lot_round_turn + spec.other_cost_per_lot
    loss_per_lot = stop_distance * cash_per_unit + friction_per_lot
    if not isfinite(loss_per_lot) or loss_per_lot <= 0:
        return reject("NO_TRADE_INVALID_LOSS_CALCULATION", "Non-positive or non-finite modeled loss per lot.")

    lots = floor_volume_to_step(authorized_budget, loss_per_lot, spec)
    if lots <= 0.0:
        return reject(
            "NO_TRADE_INSUFFICIENT_RISK_BUDGET",
            f"Minimum broker lot ({spec.volume_min}) loss ({spec.volume_min * loss_per_lot:.2f} {account.currency}) "
            f"exceeds authorized risk budget ({authorized_budget:.2f} {account.currency}). Never rounding up.",
            planned_entry_price=round(planned_entry, spec.digits),
            stop_loss=stop_loss,
            stop_distance_price=round(stop_distance, spec.digits),
            estimated_loss_per_lot=round(loss_per_lot, 4),
            estimated_friction_per_lot=round(friction_per_lot, 4),
            authorized_risk_budget=round(authorized_budget, 4),
            effective_risk_capital=alloc.effective_risk_capital,
        )

    # Margin verification
    if spec.margin_rate_per_lot is not None:
        required_margin = lots * spec.margin_rate_per_lot
    else:
        notional_per_lot = planned_entry * spec.contract_size * spec.profit_to_account_fx
        required_margin = (lots * notional_per_lot) / max(1, account.leverage)

    usable_free_margin = account.free_margin * (1.0 - config.min_free_margin_buffer_ratio)
    if required_margin > usable_free_margin or account.free_margin <= 0:
        return reject(
            "NO_TRADE_INSUFFICIENT_MARGIN",
            f"Estimated margin ({required_margin:.2f} {account.currency}) exceeds usable free margin ({usable_free_margin:.2f} {account.currency}).",
            planned_entry_price=round(planned_entry, spec.digits),
            stop_loss=stop_loss,
            required_margin_estimate=round(required_margin, 2),
            effective_risk_capital=alloc.effective_risk_capital,
        )

    # Validate take-profit if specified
    resolved_tp = take_profit
    gross_rr = None
    cost_adj_rr = None
    if resolved_tp is None and config.target_rr is not None:
        resolved_tp = round(planned_entry + direction * stop_distance * config.target_rr, spec.digits)
    if resolved_tp is not None:
        if not isfinite(resolved_tp) or resolved_tp <= 0:
            return reject("NO_TRADE_INVALID_TAKE_PROFIT", "Take-profit must be finite and positive.")
        reward = direction * (resolved_tp - planned_entry)
        if reward <= 0 or reward < min_clearance:
            return reject("NO_TRADE_INVALID_TAKE_PROFIT", "Take-profit violates side direction or broker stops level.")
        if reward * cash_per_unit <= friction_per_lot:
            return reject("NO_TRADE_COSTS_EXCEED_TARGET", "Transaction friction exceeds target reward.")
        gross_rr = round(reward / stop_distance, 4)
        cost_adj_rr = round((reward * cash_per_unit - friction_per_lot) / loss_per_lot, 4)

    entry_be, cost_adj_be = compute_breakeven_levels(
        side=side,
        entry_price=planned_entry,
        spread_price=spread,
        spec=spec,
    )
    planned_cash_risk = round(lots * loss_per_lot, 4)

    return RiskDecision(
        approved=True,
        decision_code="APPROVED_DEMO_RISK_SIZED",
        reason="Deterministic risk, broker spec, stop-distance, allocation, and margin checks passed.",
        symbol=spec.symbol,
        side=side,
        approved_volume=lots,
        planned_entry_price=round(planned_entry, spec.digits),
        stop_loss=round(stop_loss, spec.digits),
        take_profit=round(resolved_tp, spec.digits) if resolved_tp is not None else None,
        stop_distance_price=round(stop_distance, spec.digits),
        estimated_loss_per_lot=round(loss_per_lot, 4),
        estimated_friction_per_lot=round(friction_per_lot, 4),
        planned_cash_risk=planned_cash_risk,
        authorized_risk_budget=round(authorized_budget, 4),
        effective_risk_capital=alloc.effective_risk_capital,
        required_margin_estimate=round(required_margin, 2),
        free_margin_available=round(account.free_margin, 2),
        entry_breakeven_price=entry_be,
        cost_adjusted_breakeven_price=cost_adj_be,
        gross_rr=gross_rr,
        cost_adjusted_rr=cost_adj_rr,
    )
