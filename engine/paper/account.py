"""Single writer, event-time simulation. No provider, network or broker dependencies."""

from datetime import UTC, datetime
from math import isfinite
from statistics import fmean
from typing import Literal

from pydantic import Field

from .risk import Contract, Frozen, Policy, barrier, plan, PROTECTED


class Quote(Frozen):
    ms: int = Field(gt=0)
    bid: float = Field(gt=0)
    ask: float = Field(gt=0)


class Review(Frozen):
    decision: Literal[
        "OBSERVE",
        "NO_TRADE",
        "PAPER_LONG_CANDIDATE",
        "PAPER_SHORT_CANDIDATE",
        "HOLD_VIRTUAL_POSITION",
        "REQUEST_RESEARCH_REVIEW",
    ]
    evidence: str
    summary: str = Field(min_length=1, max_length=400)


def initial(session, policy, spec, freeze, source):
    if source not in ("replay", "mt5-observation") or (
        source != "replay" and policy.version != "observe-v1"
    ):
        raise ValueError("Forward trading has no approved strategy")
    if policy.version != "observe-v1" and (
        not spec or spec.currency != policy.currency
    ):
        raise ValueError("Missing verified specifications")
    return dict(
        session=session,
        policy=policy.model_dump(),
        spec=spec.model_dump() if spec else None,
        freeze=freeze,
        source=source,
        last=None,
        balance=policy.balance,
        equity=policy.balance,
        peak=policy.balance,
        dd=0.0,
        max_dd=0.0,
        daily=policy.balance,
        weekly=policy.balance,
        available=0.0,
        positions=[],
        pending=None,
        features={},
        closes=[],
        chart=[],
        protocol=dict(
            symbol="XAUUSD",
            timeframe="M15",
            context=["H1", "H4"],
            atr=14,
            signal="completed_ma_cross_20_60"
            if policy.version != "observe-v1"
            else "disabled",
            execution="protected_bar_v2"
            if policy.version == PROTECTED
            else "next_quote_v1_stop_first",
            ai="evidence_bound_replay" if policy.ai_required else "off",
            benchmark="cash",
            metrics=["net", "max_dd", "profit_factor", "average_r", "expectancy"],
        ),
        last_bar=0,
        losses=0,
        events=0,
        signals=0,
        entries=0,
        rejected={},
        warnings={},
        halt=None,
        uncertain=False,
        last_ai=None,
        ai_queue=None,
        ai_last_ms=0,
        exposed=False,
        independent=False,
        costs=0.0,
        realized=0.0,
        unrealized=0.0,
        benchmark_bid=None,
    )


def reject(s, reason):
    s["rejected"][reason] = s["rejected"].get(reason, 0) + 1
    s["pending"] = None


def halt(s, reason):
    if s["pending"]:
        reject(s, reason)
    s["halt"] = s["halt"] or reason
    s["ai_queue"] = None


def interrupt(s, reason):
    s["warnings"][reason] = s["warnings"].get(reason, 0) + 1
    s["uncertain"] = bool(s["positions"]) or s["uncertain"]
    halt(s, reason)


def features(s, bars, now):
    """Completed M15 only. Warmup can precede freeze, signals cannot."""
    signal = 0
    for b in bars:
        end = b["ms"] + 900000
        if end > now or end <= s["last_bar"]:
            continue
        if s["last_bar"] and end - s["last_bar"] != 900000:
            s["warnings"]["bar_gap"] = s["warnings"].get("bar_gap", 0) + 1
            s["closes"] = []
            s["chart"] = []
            s["features"] = {}
        old = s["features"]
        close = b["close"]
        if not (0 < b["low"] <= close <= b["high"] and isfinite(b["high"])):
            raise ValueError("Bad bar")
        previous = s["closes"][-1] if s["closes"] else close
        if all(k in b for k in ("open", "spread")):
            s["chart"] = (s["chart"] + [b])[-80:]
        tr = max(b["high"], previous) - min(b["low"], previous)
        closes = s["closes"] = (s["closes"] + [close])[-60:]
        n = min(14, len(closes))
        f = s["features"] = dict(
            atr=(old.get("atr", 0) * (n - 1) + tr) / n,
            high=b["high"],
            low=b["low"],
            fast=fmean(closes[-20:]),
            slow=fmean(closes),
            end=end,
        )
        s["last_bar"] = end
        diff = f["fast"] - f["slow"]
        prior = old.get("fast", 0) - old.get("slow", 0)
        signal = 0
        if (
            len(closes) == 60
            and old.get("ready")
            and end > s["freeze"]
            and now - end <= 10000
        ):
            signal = 1 if prior <= 0 < diff else -1 if prior >= 0 > diff else 0
        f["ready"] = len(closes) == 60
    return signal


def roll(s, q):
    def utc(t):
        return datetime.fromtimestamp(t / 1000, UTC).date()

    prev = utc(s["last"]["ms"] if s["last"] else s["freeze"])
    today = utc(q.ms)
    if s["source"] == "mt5-observation":
        return
    if prev != today:
        s["daily"] = s["equity"]
    if prev.isocalendar()[:2] != today.isocalendar()[:2]:
        s["weekly"] = s["equity"]


def mark(p, spec, quote, price, lots):
    exit_price = price - p["side"] * spec.slip
    spread = p["entry_spread"] if p["side"] == 1 else quote.ask - quote.bid
    costs = lots * ((spread + 2 * spec.slip) * spec.cash + spec.commission + spec.other)
    net = lots * (
        (exit_price - p["entry"]) * p["side"] * spec.cash - spec.commission - spec.other
    )
    return exit_price, net, costs


def settle(s, p, spec, q, price, reason, closed, partial=False):
    lots = p["remaining"] / 2 if partial else p["remaining"]
    exit_price, net, costs = mark(p, spec, q, price, lots)
    s["balance"] += net
    s["costs"] += costs
    p["remaining"] -= lots
    if partial:
        p.update(
            partial_net=net,
            partial_cost=costs,
            partial_ms=q.ms,
            partial_exit=exit_price,
        )
        return
    net += p["partial_net"]
    costs += p["partial_cost"]
    s["losses"] = s["losses"] + 1 if net < 0 else 0
    outcome = (
        "data_quality_failure"
        if s["uncertain"]
        else "insufficient_evidence"
        if not net
        else "excessive_transaction_costs"
        if net < 0 < net + costs
        else "normal_strategy_loss"
        if net < 0
        else "normal_strategy_win"
    )
    closed.append(
        dict(
            p,
            session=s["session"],
            version=s["policy"]["version"],
            exit_ms=q.ms,
            exit=exit_price,
            reason=reason,
            net=net,
            gross=net + costs,
            costs=costs,
            realized_r=net / p["planned"],
            quality="uncertain" if s["uncertain"] else "observed",
            classification=outcome,
        )
    )
    if s["policy"]["version"] == PROTECTED:
        from .learning import investigate

        closed[-1]["investigation"] = investigate(closed[-1], spec)
        modeled_r = None
        if reason in ("stop", "target"):
            price_delta = p["side"] * (p[reason] - p["entry"])
            modeled_r = (price_delta * spec.cash - p["friction_per_lot"]) / p[
                "loss_per_lot"
            ]
        closed[-1]["modeled_r"] = modeled_r
    s["positions"].remove(p)


def limits(s, policy):
    s["realized"] = s["balance"] - policy.balance
    s["unrealized"] = sum(p["unrealized"] for p in s["positions"])
    eq = s["equity"] = s["balance"] + s["unrealized"]
    s["peak"] = max(s["peak"], eq)
    s["dd"] = 100 * (1 - eq / s["peak"])
    s["max_dd"] = max(s["dd"], s["max_dd"])
    margins = dict(
        daily=eq - s["daily"] * (1 - policy.daily / 100),
        weekly=eq - s["weekly"] * (1 - policy.weekly / 100),
        drawdown=eq - s["peak"] * (1 - policy.drawdown / 100),
    )
    s["margins"] = margins
    for reason, left in margins.items():
        if left <= 1e-9:
            halt(s, reason)
    if s["losses"] >= policy.cooldown:
        halt(s, "cooldown")
    # Include gains given back on the way from current marks to existing stops.
    if policy.version == PROTECTED:
        spec = Contract(**s["spec"])
        for position in s["positions"]:
            distance = position["side"] * (position["current"] - position["stop"])
            position["remaining_risk"] = max(
                0.0, distance * spec.cash * position["remaining"]
            )
    reserved = sum(
        p.get(
            "remaining_risk",
            max(0, p["planned"] * p["remaining"] / p["lots"] + p["unrealized"]),
        )
        for p in s["positions"]
    )
    s["open_risk"] = reserved
    s["available"] = max(
        0, min(eq * policy.aggregate / 100, *margins.values()) - reserved
    )
    if policy.risk == 0 or policy.version == "observe-v1" or s["halt"]:
        s["available"] = 0.0
    if reserved > eq * policy.aggregate / 100 + 1e-8:
        halt(s, "aggregate")
        s["available"] = 0.0


def advance(
    s,
    policy: Policy,
    spec: Contract | None,
    q: Quote,
    received: int,
    bars=(),
    review: Review | None = None,
):
    if policy.version == PROTECTED:
        raise ValueError("Protected replay requires completed bars")
    closed = []
    if q.ms <= s["freeze"] or received <= s["freeze"]:
        return closed
    last = s["last"]
    if received - q.ms > policy.max_age * 1000 or received < q.ms or q.ask <= q.bid:
        interrupt(s, "stale_or_invalid")
        return closed
    if last and q.ms <= last["ms"]:
        if q.model_dump() == last:
            s["warnings"]["duplicate"] = s["warnings"].get("duplicate", 0) + 1
        else:
            interrupt(s, "out_of_order")
        return closed
    if last and q.ms - last["ms"] > policy.max_age * 1000:
        interrupt(s, "unmonitored_interval")
    roll(s, q)
    s["last"] = q.model_dump()
    s["events"] += 1
    if s["benchmark_bid"] is None:
        s["benchmark_bid"] = q.bid
    try:
        signal = features(s, bars, q.ms)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        interrupt(s, "bad_features")
        signal = 0
    if q.ms >= s["freeze"] + policy.duration * 1000:
        halt(s, "duration")
    wide = q.ask - q.bid > policy.max_spread
    if wide:
        s["warnings"]["spread"] = s["warnings"].get("spread", 0) + 1
    for p in list(s["positions"]):
        side = p["side"]
        price = q.bid if side == 1 else q.ask
        _, net, _ = mark(p, spec, q, price, p["remaining"])
        p.update(
            current=price,
            unrealized=net,
            current_r=(net + p["partial_net"]) / p["planned"],
            mfe=max(p["mfe"], net + p["partial_net"]),
            mae=min(p["mae"], net + p["partial_net"]),
        )
        hit = barrier(side, p["stop"], p["target"], price, price, price)
        if hit:
            settle(s, p, spec, q, hit[1], hit[0], closed)
        elif policy.time_exit and q.ms - p["entry_ms"] >= policy.time_exit * 1000:
            settle(s, p, spec, q, price, "time", closed)
        else:
            if (
                policy.partial
                and "partial_ms" not in p
                and side * (price - p["entry"]) >= abs(p["entry"] - p["initial_stop"])
            ):
                settle(s, p, spec, q, price, "partial", closed, True)
                p["unrealized"] = net / 2
            if policy.trail and s["features"].get("atr", 0) > 0:
                distance = max(policy.trail * s["features"]["atr"], spec.stop_distance)
                p["stop"] = side * max(side * p["stop"], side * price - distance)
    limits(s, policy)
    if s["halt"]:
        for p in list(s["positions"]):
            settle(s, p, spec, q, p["current"], s["halt"], closed)
        limits(s, policy)
        return closed
    if policy.version == "observe-v1":
        return closed
    pending = s["pending"]
    if pending:
        if q.ms - pending["ms"] > policy.max_age * 1000 or wide:
            reject(s, "EXPIRED_OR_WIDE")
        else:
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
            else:
                s["entries"] += 1
                price = q.bid if p["side"] == 1 else q.ask
                net = mark(p, spec, q, price, p["lots"])[1]
                p.update(
                    trade_id=s["entries"],
                    entry_ms=q.ms,
                    evidence=pending,
                    ai=pending["ai"],
                    regime="up" if p["side"] == 1 else "down",
                    unrealized=net,
                    current=price,
                    current_r=net / p["planned"],
                    mae=net,
                )
                s["positions"].append(p)
                s["pending"] = None
                limits(s, policy)
                if s["halt"]:
                    for pos in list(s["positions"]):
                        settle(s, pos, spec, q, pos["current"], s["halt"], closed)
                    limits(s, policy)
    if not signal or s["halt"]:
        return closed
    s["signals"] += 1
    evidence = f"m15:{s['last_bar']}"
    if (
        wide
        or s["entries"] >= policy.entries
        or len(s["positions"]) >= policy.concurrent
    ):
        reject(s, "SPREAD_OR_CAPACITY")
        return closed
    if policy.ai_required:
        if q.ms - s["ai_last_ms"] < policy.interval * 1000:
            reject(s, "AI_INTERVAL")
            return closed
        s["ai_last_ms"] = q.ms
        expected = "PAPER_LONG_CANDIDATE" if signal == 1 else "PAPER_SHORT_CANDIDATE"
        if not review or review.evidence != evidence or review.decision != expected:
            s.update(
                ai_queue=dict(
                    evidence=evidence,
                    roles=["market", "strategy", "risk", "backtest", "coordinator"],
                    status="blocked_no_grant",
                )
            )
            reject(s, "AI_UNAVAILABLE_OR_VETO")
            return closed
        s["last_ai"] = review.model_dump()
        s["ai_queue"] = None
    try:
        plan(
            policy,
            spec,
            s["equity"],
            s["available"],
            signal,
            q.bid,
            q.ask,
            s["features"],
            balance=s["balance"],
            open_risk=s["open_risk"],
            halted=bool(s["halt"]),
        )
    except ValueError as exc:
        reject(s, str(exc))
        return closed
    s["pending"] = dict(
        ms=q.ms, side=signal, features=s["features"], ref=evidence, ai=s["last_ai"]
    )
    return closed
