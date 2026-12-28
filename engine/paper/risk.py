"""Pure virtual-account rules. Prices are USD/XAU, costs per lot in account currency."""

from decimal import Decimal, localcontext
from math import isclose, isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Frozen(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, strict=True
    )


class Contract(Frozen):
    symbol: str
    quote: Literal["USD"]
    currency: str = Field(pattern="^[A-Z]{3}$")
    fx: float = Field(gt=0)
    contract: float = Field(gt=0)
    tick: float = Field(gt=0)
    value: float = Field(gt=0)
    minimum: float = Field(gt=0)
    maximum: float = Field(gt=0)
    step: float = Field(gt=0)
    stop_distance: float = Field(ge=0)
    commission: float = Field(ge=0)
    slip: float = Field(ge=0)
    other: float = Field(ge=0)

    @model_validator(mode="after")
    def reliable(self):
        if (
            "XAUUSD" not in self.symbol.upper()
            or self.minimum > self.maximum
            or not isfinite(self.cash)
            or self.currency == "USD"
            and self.fx != 1
            or not isclose(
                self.contract * self.tick * self.fx, self.value, rel_tol=1e-5
            )
            or Decimal(str(self.minimum)) % Decimal(str(self.step))
        ):
            raise ValueError("Unreliable contract, conversion or volume")
        return self

    @property
    def cash(self):
        return self.value / self.tick


PROTECTED = "ma20-60-protected-v2"
INSUFFICIENT = "NO_TRADE_INSUFFICIENT_RISK_BUDGET"
INVALID_STOP = "NO_TRADE_INVALID_PROTECTIVE_STOP"
MISSING = "NO_TRADE_MISSING_SYMBOL_SPECIFICATIONS"
LIMIT = "NO_TRADE_RISK_LIMIT_REACHED"


class Policy(Frozen):
    version: Literal["observe-v1", "ma20-60-v1", "ma20-60-protected-v2"] = "observe-v1"
    currency: str = Field(default="USD", pattern="^[A-Z]{3}$")
    balance: float = Field(default=1000, gt=0)
    risk: float = Field(default=0.5, ge=0, le=5)
    stress: bool = False
    aggregate: float = Field(default=1, gt=0, le=5)
    daily: float = Field(default=2, gt=0, le=100)
    weekly: float = Field(default=4, gt=0, le=100)
    drawdown: float = Field(default=5, gt=0, le=100)
    concurrent: int = Field(default=1, ge=1, le=10)
    cooldown: int = Field(default=3, ge=1)
    entries: int = Field(default=5, ge=0, le=1000000)
    duration: int = Field(default=14400, gt=0, le=315576000)
    max_spread: float = Field(default=0.50, gt=0)
    max_age: int = Field(default=10, gt=0, le=60)
    stop: Literal["atr", "fixed", "structure"] = "atr"
    distance: float = Field(default=2.5, gt=0)
    target: Literal[1, 1.5, 2, 3, "structure"] | None = 2
    fixed_lots: float | None = Field(default=None, gt=0)
    stop_price: float | None = Field(default=None, gt=0)
    timeout_bars: int | None = Field(default=None, ge=1)
    structure_exit: bool = False
    direction: Literal["long_only", "short_only", "bidirectional"] = "bidirectional"
    trail: float | None = Field(default=None, gt=0)
    time_exit: int | None = Field(default=None, gt=0)
    partial: bool = False
    ai_required: bool = False
    interval: int = Field(default=300, ge=60)

    @classmethod
    def entry_proposal(cls, balance=10000, risk=0.5):
        return cls(version="ma20-60-v1", balance=balance, risk=risk)

    @model_validator(mode="after")
    def ordinary(self):
        if self.version == PROTECTED:
            if (
                self.concurrent != 1
                or self.partial
                or self.ai_required
                or self.time_exit
            ):
                raise ValueError(
                    "Protected bar execution requires one position and bar-based exits"
                )
            if self.stop_price is not None and self.stop != "fixed":
                raise ValueError("An absolute stop requires fixed mode")
            if self.target == "structure":
                raise ValueError("Use the prior-ten-bar structural exit")
        elif (
            self.fixed_lots
            or self.stop_price
            or self.timeout_bars
            or self.structure_exit
            or self.direction != "bidirectional"
            or self.target is None
        ):
            raise ValueError("New exit rules require the protected version")
        if self.version != PROTECTED and (self.duration > 86400 or self.entries > 100):
            raise ValueError("Quote session limits exceeded")
        if not self.stress and max(self.risk, self.aggregate) > 1:
            raise ValueError("Separate stress mode required")
        return self


def volume(budget, loss, spec):
    if not isfinite(budget) or not isfinite(loss) or loss <= 0 or budget <= 0:
        return 0.0
    with localcontext() as ctx:
        ctx.prec = 700
        step = Decimal(str(spec.step))
        steps = min(
            Decimal(str(spec.maximum)) // step,
            Decimal(str(budget)) // (Decimal(str(loss)) * step),
        )
        result = steps * step
        return float(result) if result >= Decimal(str(spec.minimum)) else 0.0


def size(
    policy,
    spec,
    *,
    equity,
    balance,
    available,
    side,
    entry,
    stop,
    spread,
    open_risk=0.0,
    halted=False,
    evidence_ok=True,
):
    """One stop-based sizing rule for historical and paper execution."""
    if halted:
        raise ValueError(LIMIT)
    if evidence_ok is not True:
        raise ValueError("NO_TRADE_UNVERIFIED_MARKET_EVIDENCE")
    if not isinstance(spec, Contract):
        raise ValueError(MISSING + " UNVERIFIED_SPECIFICATIONS")
    if policy.currency != spec.currency:
        raise ValueError("NO_TRADE_INVALID_CURRENCY_CONVERSION")
    if not all(
        isfinite(x) for x in (equity, balance, available, open_risk, entry, spread)
    ):
        raise ValueError("NO_TRADE_NONFINITE_INPUT")
    if min(equity, balance, policy.risk) <= 0:
        raise ValueError(INSUFFICIENT)
    if available <= 0:
        raise ValueError(LIMIT)
    if (
        side not in (1, -1)
        or spread <= 0
        or spread > policy.max_spread
        or open_risk < 0
    ):
        raise ValueError("NO_TRADE_UNRELIABLE_QUOTE")
    if stop is None or not isfinite(stop) or stop <= 0 or entry <= 0:
        raise ValueError(INVALID_STOP)
    distance = float(side * (Decimal(str(entry)) - Decimal(str(stop))))
    clearance = Decimal(str(distance)) - Decimal(str(spread)) - Decimal(str(spec.slip))
    if clearance <= 0 or clearance < Decimal(str(spec.stop_distance)):
        raise ValueError(INVALID_STOP)
    cash = Decimal(str(spec.value)) / Decimal(str(spec.tick))
    costs = (
        (Decimal(str(spread)) + 2 * Decimal(str(spec.slip))) * cash
        + Decimal(str(spec.commission))
        + Decimal(str(spec.other))
    )
    friction = float(costs)
    loss = float(Decimal(str(distance)) * cash + costs)
    if not isfinite(loss) or loss <= 0:
        raise ValueError("NO_TRADE_NONFINITE_INPUT")
    eq = Decimal(str(equity))
    budget = float(
        min(
            eq * Decimal(str(policy.risk)) / 100,
            Decimal(str(available)),
            eq * Decimal(str(policy.aggregate)) / 100 - Decimal(str(open_risk)),
        )
    )
    if budget <= 0:
        raise ValueError(LIMIT)
    lots = volume(budget, loss, spec)
    if policy.fixed_lots is not None:
        requested = policy.fixed_lots
        if (
            requested > lots
            or requested < spec.minimum
            or Decimal(str(requested)) % Decimal(str(spec.step))
        ):
            raise ValueError(INSUFFICIENT)
        lots = requested
    planned = float(Decimal(str(lots)) * Decimal(str(loss)))
    if not lots or planned <= 0 or planned > budget:
        raise ValueError(INSUFFICIENT)
    return dict(
        lots=lots,
        planned=planned,
        risk_budget=budget,
        loss_per_lot=loss,
        stop_distance=distance,
        friction_per_lot=friction,
        sizing="fixed_protected"
        if policy.fixed_lots is not None
        else "protective_stop_percentage",
    )


def plan(
    policy,
    spec,
    equity,
    available,
    side,
    bid,
    ask,
    features,
    *,
    balance=None,
    open_risk=0.0,
    halted=False,
    evidence_ok=True,
):
    if not isinstance(spec, Contract):
        raise ValueError(MISSING + " UNVERIFIED_SPECIFICATIONS")
    if side not in (1, -1) or not all(isfinite(v) for v in (bid, ask)):
        raise ValueError("NO_TRADE_NONFINITE_INPUT")
    if not 0 < bid < ask:
        raise ValueError("NO_TRADE_UNRELIABLE_QUOTE")
    spread = float(Decimal(str(ask)) - Decimal(str(bid)))
    entry = float(
        Decimal(str(ask if side == 1 else bid)) + side * Decimal(str(spec.slip))
    )
    distance = policy.distance
    if policy.stop == "atr":
        atr = features.get("atr")
        if atr is None or not isfinite(atr) or atr <= 0:
            raise ValueError(INVALID_STOP)
        distance *= atr
    if policy.stop == "structure":
        level = features.get("low" if side == 1 else "high")
        if level is None or not isfinite(level):
            raise ValueError(INVALID_STOP)
        distance = side * (entry - level)
    stop = (
        policy.stop_price
        if policy.stop_price is not None
        else float(Decimal(str(entry)) - side * Decimal(str(distance)))
    )
    sizing = size(
        policy,
        spec,
        equity=equity,
        balance=equity if balance is None else balance,
        available=available,
        side=side,
        entry=entry,
        stop=stop,
        spread=spread,
        open_risk=open_risk,
        halted=halted,
        evidence_ok=evidence_ok,
    )
    distance = sizing["stop_distance"]
    friction = sizing["friction_per_lot"]
    lots = sizing["lots"]
    target = None
    reward = None
    if policy.target is not None:
        target = (
            features.get("high" if side == 1 else "low", entry)
            if policy.target == "structure"
            else entry + side * distance * policy.target
        )
        reward = side * (target - entry)
        if (
            not isfinite(target)
            or not isfinite(reward * spec.cash)
            or target <= 0
            or reward <= 0
            or reward < spec.stop_distance
        ):
            raise ValueError("INVALID_STOP_OR_TARGET")
        if reward * spec.cash <= friction:
            raise ValueError("COSTS_EXCEED_TARGET")
    if policy.partial and (
        lots / 2 < spec.minimum or Decimal(str(lots / 2)) % Decimal(str(spec.step))
    ):
        raise ValueError("INVALID_PARTIAL_VOLUME")
    return dict(
        entry=entry,
        side=side,
        stop=stop,
        initial_stop=stop,
        target=target,
        **sizing,
        remaining=lots,
        gross_rr=reward / distance if reward is not None else None,
        net_rr=(reward * spec.cash - friction) / sizing["loss_per_lot"]
        if reward is not None
        else None,
        entry_bid=bid,
        entry_spread=spread,
        partial_net=0.0,
        partial_cost=0.0,
        mfe=0.0,
        mae=0.0,
    )


def barrier(side, stop, target, opening, low, high):
    """Liquidation side OHLC. Stop wins ties. No favorable gap improvement."""
    if low <= stop if side == 1 else high >= stop:
        return "stop", min(opening, stop) if side == 1 else max(opening, stop)
    if target is not None and (high >= target if side == 1 else low <= target):
        return "target", target
    return None
