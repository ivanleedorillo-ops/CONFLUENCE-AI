"""Pure virtual-account rules. Prices are USD/XAU, costs per lot in account currency."""

from decimal import ROUND_DOWN, Decimal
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


class Policy(Frozen):
    version: Literal["observe-v1", "ma20-60-v1"] = "observe-v1"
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
    entries: int = Field(default=5, ge=0, le=100)
    duration: int = Field(default=14400, gt=0, le=86400)
    max_spread: float = Field(default=0.50, gt=0)
    max_age: int = Field(default=10, gt=0, le=60)
    stop: Literal["atr", "fixed", "structure"] = "atr"
    distance: float = Field(default=2.5, gt=0)
    target: Literal[1, 1.5, 2, 3, "structure"] = 2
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
        if not self.stress and max(self.risk, self.aggregate) > 1:
            raise ValueError("Separate stress mode required")
        return self


def volume(budget, loss, spec):
    if not isfinite(budget) or not isfinite(loss) or loss <= 0 or budget <= 0:
        return 0.0
    step = Decimal(str(spec.step))
    cap = min(Decimal(str(spec.maximum)), Decimal(str(budget)) / Decimal(str(loss)))
    result = (cap / step).to_integral_value(rounding=ROUND_DOWN) * step
    return float(result) if result >= Decimal(str(spec.minimum)) else 0.0


def plan(policy, spec, equity, available, side, bid, ask, features):
    if not isinstance(spec, Contract):
        raise ValueError("UNVERIFIED_SPECIFICATIONS")
    if equity <= 0 or policy.risk == 0 or available <= 0:
        raise ValueError("NO_TRADE_INSUFFICIENT_RISK_BUDGET")
    if (
        not all(isfinite(x) for x in (equity, available, bid, ask))
        or policy.currency != spec.currency
        or side not in (1, -1)
        or not 0 < bid < ask
        or ask - bid > policy.max_spread
    ):
        raise ValueError("UNRELIABLE_QUOTE")
    spread = ask - bid
    entry = (ask if side == 1 else bid) + side * spec.slip
    distance = policy.distance
    if policy.stop == "atr":
        distance *= features.get("atr", 0)
    if policy.stop == "structure":
        distance = side * (entry - features["low" if side == 1 else "high"])
    stop = entry - side * distance
    target = (
        features["high" if side == 1 else "low"]
        if policy.target == "structure"
        else entry + side * distance * policy.target
    )
    reward = side * (target - entry)
    if (
        not all(isfinite(x) for x in (stop, target, entry))
        or min(stop, target, entry) <= 0
        or distance <= spread + spec.slip
        or distance - spread - spec.slip < spec.stop_distance
        or reward <= 0
        or reward < spec.stop_distance
    ):
        raise ValueError("INVALID_STOP_OR_TARGET")
    # Reserve spread and both slippages on top of nominal distance. Actual fills
    # below book each friction once, even when the spread changes.
    friction = (spread + 2 * spec.slip) * spec.cash + spec.commission + spec.other
    loss = distance * spec.cash + friction
    if reward * spec.cash <= friction:
        raise ValueError("COSTS_EXCEED_TARGET")
    budget = min(equity * policy.risk / 100, available)
    lots = volume(budget, loss, spec)
    if not lots:
        raise ValueError("NO_TRADE_INSUFFICIENT_RISK_BUDGET")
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
        lots=lots,
        remaining=lots,
        loss_per_lot=loss,
        risk_budget=budget,
        planned=lots * loss,
        gross_rr=reward / distance,
        net_rr=(reward * spec.cash - friction) / loss,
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
    if high >= target if side == 1 else low <= target:
        return "target", target
    return None
