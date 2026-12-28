"""Completed M15 replay. No market or order adapters. Both callers use this state transition."""

from pydantic import Field, model_validator

from .account import (
    Quote,
    features,
    halt,
    interrupt,
    limits,
    mark,
    reject,
    roll,
    settle,
)
from .risk import PROTECTED, Frozen, barrier, plan

PERIOD = 900_000


class Bar(Frozen):
    ms: int = Field(gt=0)
    open: float = Field(gt=0)
    low: float = Field(gt=0)
    high: float = Field(gt=0)
    close: float = Field(gt=0)
    spread: float = Field(gt=0)
    verified: bool = False
    fallback: bool = False

    @model_validator(mode="after")
    def valid(self):
        if (
            self.ms % PERIOD
            or not self.low
            <= min(self.open, self.close)
            <= max(self.open, self.close)
            <= self.high
        ):
            raise ValueError("Unaligned or inconsistent M15 bar")
        return self


def _entry(s, policy, spec, q, pending):
    if s["entries"] >= policy.entries:
        reject(s, "NO_TRADE_ENTRY_LIMIT")
        return
    try:
        p = plan(
            policy,
            spec,
            s["equity"],
            s["available"],
            pending["side"],
            q.bid,
            q.ask,
            pending["features"],
            balance=s["balance"],
            open_risk=s["open_risk"],
            halted=bool(s["halt"]),
        )
    except ValueError as exc:
        reject(s, str(exc))
        return
    s["entries"] += 1
    s["pending"] = None
    p.update(
        trade_id=s["entries"],
        entry_ms=q.ms,
        evidence=pending,
        ai=None,
        regime="up" if p["side"] == 1 else "down",
        bars_held=0,
        unrealized=0.0,
        exit_due=None,
        stop_history=[dict(ms=q.ms, stop=p["stop"])],
    )
    s["positions"].append(p)


def _mark(s, policy, spec, q, closed):
    p = s["positions"][0]
    price = q.bid if p["side"] == 1 else q.ask
    _, net, _ = mark(p, spec, q, price, p["lots"])
    p.update(
        current=price,
        unrealized=net,
        current_r=net / p["planned"],
        mae=min(p["mae"], net),
        mfe=max(p["mfe"], net),
    )
    limits(s, policy)
    if s["halt"]:
        settle(s, p, spec, q, price, s["halt"], closed)
        limits(s, policy)


def _exit(s, spec, q, hit, closed):
    p = s["positions"][0]
    _, net, _ = mark(p, spec, q, hit[1], p["lots"])
    p.update(
        current=hit[1],
        unrealized=net,
        current_r=net / p["planned"],
        mae=min(p["mae"], net),
        mfe=max(p["mfe"], net),
    )
    settle(s, p, spec, q, hit[1], hit[0], closed)


def _close_rules(s, policy, spec, bar, signal, prior):
    if s["positions"]:
        p = s["positions"][0]
        side = p["side"]
        if policy.trail:
            price = bar.close + (bar.spread if side == -1 else 0)
            distance = max(spec.stop_distance, policy.trail * s["features"]["atr"])
            tightened = price - side * distance
            if side * (tightened - p["stop"]) > 0:
                p["stop"] = tightened
                p["stop_history"].append(dict(ms=bar.ms + PERIOD, stop=tightened))
        if policy.structure_exit and len(prior) == 10:
            if (side == 1 and bar.close < min(b["low"] for b in prior)) or (
                side == -1 and bar.close > max(b["high"] for b in prior)
            ):
                p["exit_due"] = "structure"
        if (
            not p["exit_due"]
            and policy.timeout_bars
            and p["bars_held"] >= policy.timeout_bars
        ):
            p["exit_due"] = "timeout"
        if signal == -side and not p["exit_due"]:
            p["exit_due"] = "reversal"
    if not signal:
        return
    s["signals"] += 1
    if policy.direction == ("short_only" if signal == 1 else "long_only"):
        return
    if s["positions"] and s["positions"][0]["side"] == signal:
        return
    if not policy.risk:
        reject(s, "NO_TRADE_INSUFFICIENT_RISK_BUDGET")
        return
    s["pending"] = dict(
        ms=bar.ms + PERIOD,
        side=signal,
        features=s["features"],
        ref=f"m15:{bar.ms + PERIOD}",
        ai=None,
    )


def step(s, policy, spec, bar, received, *, final=False):
    """Replay the open using only prior decisions, then resolve this completed bar."""
    if (
        policy.version != PROTECTED
        or s["source"] != "replay"
        or not isinstance(bar, Bar)
    ):
        raise PermissionError("Protected execution requires offline bar replay")
    closed = []
    end = bar.ms + PERIOD
    if (
        not bar.verified
        or received is None
        or not 0 <= received - end <= policy.max_age * 1000
    ):
        interrupt(s, "NO_TRADE_UNVERIFIED_MARKET_EVIDENCE")
        return closed
    if bar.ms < s["freeze"] or bar.ms < s["last_bar"]:
        if s.get("last_input") == bar.model_dump():
            s["warnings"]["duplicate"] = s["warnings"].get("duplicate", 0) + 1
        else:
            interrupt(s, "out_of_order")
        return closed
    if s["halt"]:
        return closed
    gap = bool(s["last_bar"] and bar.ms != s["last_bar"])
    if gap and s["pending"]:
        reject(s, "NO_TRADE_MISSING_BAR")
    q = Quote(ms=bar.ms, bid=bar.open, ask=bar.open + bar.spread)
    roll(s, q)
    s.update(last=q.model_dump(), last_input=bar.model_dump(), events=s["events"] + 1)
    if bar.fallback:
        s["warnings"]["fallback_spread"] = s["warnings"].get("fallback_spread", 0) + 1
    if end > s["freeze"] + policy.duration * 1000:
        halt(s, "duration")
    if s["positions"]:
        p = s["positions"][0]
        opening = q.bid if p["side"] == 1 else q.ask
        hit = barrier(p["side"], p["stop"], p["target"], opening, opening, opening)
        if hit or p["exit_due"] or gap or s["halt"]:
            _exit(
                s,
                spec,
                q,
                hit or ("missing_bar" if gap else p["exit_due"] or s["halt"], opening),
                closed,
            )
        else:
            _mark(s, policy, spec, q, closed)
    limits(s, policy)
    if s["pending"] and not s["halt"]:
        _entry(s, policy, spec, q, s["pending"])
    if s["positions"]:
        p = s["positions"][0]
        p["bars_held"] += 1
        s["exposure_bars"] = s.get("exposure_bars", 0) + 1
        if p["entry_ms"] == q.ms:
            _mark(s, policy, spec, q, closed)
    if s["positions"]:
        p = s["positions"][0]
        offset = bar.spread if p["side"] == -1 else 0
        hit = barrier(
            p["side"],
            p["stop"],
            p["target"],
            bar.open + offset,
            bar.low + offset,
            bar.high + offset,
        )
        if hit:
            # OHLC cannot tell us when the barrier was reached.
            _exit(s, spec, q.model_copy(update={"ms": end}), hit, closed)
            limits(s, policy)
    prior = [] if gap else s["chart"][-10:]
    signal = features(s, [bar.model_dump()], end)
    close = Quote(ms=end, bid=bar.close, ask=bar.close + bar.spread)
    if final or end >= s["freeze"] + policy.duration * 1000:
        halt(s, "end_of_sample" if final else "duration")
    if s["positions"]:
        _mark(s, policy, spec, close, closed)
    if not s["halt"]:
        _close_rules(s, policy, spec, bar, signal, prior)
        limits(s, policy)
    return closed
