"""Offline protected research entry point. Inputs are explicit verified bars, never datasets."""

from copy import deepcopy

from engine.paper.account import initial, limits
from engine.paper.protected import Bar, PERIOD, step
from engine.paper.risk import PROTECTED, Contract, Policy


def historical_bar(*, ms, open, high, low, close, spread_points, point, verified=False):
    if point <= 0 or spread_points < 0:
        raise ValueError("Invalid quote units")
    return Bar(
        ms=ms,
        open=open,
        low=low,
        high=high,
        close=close,
        spread=(spread_points or 25) * point,
        fallback=spread_points == 0,
        verified=verified,
    )


def run_protected(bars, policy: Policy, spec: Contract, *, session="historical"):
    """Run a bounded replay. Preserve each event for parity and independent audit."""
    if policy.version != PROTECTED or not bars:
        raise ValueError("Explicit protected version and bars required")
    s = initial(session, policy, spec, bars[0].ms, "replay")
    limits(s, policy)
    events = []
    trades = []
    for i, bar in enumerate(bars):
        closed = step(s, policy, spec, bar, bar.ms + PERIOD, final=i == len(bars) - 1)
        trades.extend(closed)
        events.append(
            dict(
                ms=bar.ms,
                entries=s["entries"],
                closed=closed,
                pending=s["pending"],
                equity=s["equity"],
                dd=s["dd"],
                positions=deepcopy(s["positions"]),
                rejected=dict(s["rejected"]),
                halt=s["halt"],
            )
        )
        if s["halt"]:
            break
    return dict(events=events, trades=trades, state=s)


def metrics(result, spec, *, sample_bars, passive_net, parent_net):
    """Compare on a common horizon. The matched passive is a scaled P&L reference."""
    state, trades = result["state"], result["trades"]
    if (
        sample_bars <= 0
        or state["events"] > sample_bars
        or state["uncertain"]
        or state["positions"]
        or not state["halt"]
        or state["halt"] in {"out_of_order", "NO_TRADE_UNVERIFIED_MARKET_EVIDENCE"}
    ):
        raise ValueError("Incomplete or uncertain execution")
    equity = state["policy"]["balance"]
    net = state["equity"] - equity
    exposure = state.get("exposure_bars", 0) / sample_bars
    dd = state["max_dd"]
    costs = sum(t["costs"] for t in trades)
    turnover = sum(
        (t["entry"] + t["exit"]) * t["lots"] * spec.contract * spec.fx for t in trades
    )
    capital = sum(
        t["entry"] * t["lots"] * spec.contract * spec.fx * t["bars_held"]
        for t in trades
    )
    return dict(
        net=net,
        return_pct=100 * net / equity,
        drawdown_pct=dd,
        exposure_pct=100 * exposure,
        return_over_drawdown=100 * net / equity / dd if dd else None,
        costs=costs,
        turnover=turnover,
        trades=len(trades),
        trades_per_1000_bars=1000 * len(trades) / sample_bars,
        capital_utilization_pct=100 * capital / (sample_bars * equity),
        stressed_net=net - 0.5 * costs,
        passive_net=passive_net,
        cash_net=0.0,
        exposure_scaled_passive=passive_net * exposure,
        excess_vs_parent=net - parent_net,
        exposure_gap_pct=100 * (exposure - 1),
        excess_vs_passive=net - passive_net,
        excess_vs_exposure_scaled=net - passive_net * exposure,
        risk_halts=[state["halt"]]
        if state["halt"] in {"daily", "weekly", "drawdown", "aggregate", "cooldown"}
        else [],
        realized_R_if_protected=[t["realized_r"] for t in trades],
        rejections=state["rejected"],
    )
