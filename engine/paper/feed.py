"""Bounded read-only MT5 sampling. Never infer exchange availability from a weekday."""

import json
import math
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter

from .account import Quote
from .risk import Contract

FRAMES = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400}


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat()


def now():
    return time.time_ns() // 1000000


def discover(adapter):
    names = [
        s.name for s in adapter._call("symbols_get") or () if "XAUUSD" in s.name.upper()
    ]
    if "XAUUSD" in names:
        return "XAUUSD"
    if len(names) != 1:
        raise ConnectionError("Ambiguous or absent XAUUSD")
    return names[0]


def specifications(adapter, symbol):
    info = adapter._call("symbol_info", symbol)
    account = adapter._call("account_info")
    if not info or not account:
        raise ConnectionError("Missing symbol information")
    return dict(
        symbol=symbol,
        quote=info.currency_profit,
        currency=account.currency,
        contract=info.trade_contract_size,
        tick=info.trade_tick_size,
        value=info.trade_tick_value_loss,
        profit_value=info.trade_tick_value_profit,
        minimum=info.volume_min,
        maximum=info.volume_max,
        step=info.volume_step,
        stop_distance=info.trade_stops_level * info.point,
        point=info.point,
        spread_points=info.spread,
        mode=info.trade_mode,
        visible=info.visible,
    )


def usd_contract(raw, commission, slippage_points, other):
    if (
        raw["currency"] != "USD"
        or raw["profit_value"] != raw["value"]
        or raw["point"] <= 0
    ):
        raise ValueError("Conversion or tick value unavailable")
    return Contract(
        **{k: v for k, v in raw.items() if k in Contract.model_fields},
        fx=1.0,
        commission=commission,
        slip=slippage_points * raw["point"],
        other=other,
    )


def tick(adapter, symbol):
    terminal = adapter._call("terminal_info")
    if not terminal or not terminal.connected:
        raise ConnectionError("Disconnected")
    t = adapter._call("symbol_info_tick", symbol)
    if not t:
        raise ConnectionError("Tick unavailable")
    return Quote(ms=t.time_msc, bid=t.bid, ask=t.ask)


def completed(adapter, symbol, asof):
    frames, warnings = {}, []
    for tf, seconds in FRAMES.items():
        code = getattr(adapter._mt5, "TIMEFRAME_" + tf)
        data = adapter._call("copy_rates_from_pos", symbol, code, 1, 80)
        rows = frames[tf] = []
        for r in () if data is None else data:
            ms = int(r["time"]) * 1000
            if ms + seconds * 1000 > asof:
                warnings.append(tf + "_future")
                continue
            if rows and ms - rows[-1]["ms"] != seconds * 1000:
                warnings.append(tf + "_gap_or_closure")
                if ms <= rows[-1]["ms"]:
                    continue
            bar = {k: float(r[k]) for k in ("open", "high", "low", "close", "spread")}
            if not (
                all(math.isfinite(x) for x in bar.values())
                and bar["spread"] >= 0
                and 0
                < bar["low"]
                <= min(bar["open"], bar["close"])
                <= max(bar["open"], bar["close"])
                <= bar["high"]
            ):
                warnings.append(tf + "_invalid")
                continue
            rows.append(dict(ms=ms, **bar))
        if not rows or asof - rows[-1]["ms"] >= seconds * 2000:
            warnings.append(tf + "_missing_or_stale")
    return frames, sorted(set(warnings))


def publish(root, result):
    folder = Path(root) / "forward"
    folder.mkdir(exist_ok=True)
    temp = folder / (uuid.uuid4().hex + ".tmp")
    temp.write_text(json.dumps(result, allow_nan=False), encoding="utf8")
    temp.replace(folder / "market.json")


def observe(root, session=None, adapter=None):
    """One diagnostic sample, or a separately authorized observation loop."""
    if session is not None and session.s["source"] != "mt5-observation":
        raise PermissionError("A terminal cannot feed a replay account")
    adapter = adapter or MT5ReadOnlyAdapter()
    result = dict(
        source="MT5 read-only XAUUSD",
        status="unverified",
        warnings=[],
        frames={},
        samples=[],
    )
    try:
        with adapter.read_only_session():
            name = discover(adapter)
            result["spec"] = specifications(adapter, name)
            previous = None
            last_bar_poll = 0
            count = 0
            while True:
                try:
                    q = tick(adapter, name)
                except ConnectionError:
                    if not session:
                        raise
                    session.record("disconnected")
                    break
                received = now()
                flags = []
                if previous and q.ms <= previous.ms:
                    flags.append("duplicate" if q == previous else "out_of_order")
                if not 0 <= received - q.ms <= 10000:
                    flags.append("stale_or_clock_skew")
                if not 0 < q.ask - q.bid <= 0.50:
                    flags.append("abnormal_spread")
                if previous is None or q.ms > previous.ms:
                    previous = q
                refresh = received // 60000 != last_bar_poll
                if refresh:
                    result["frames"], result["bar_warnings"] = completed(
                        adapter, name, q.ms
                    )
                    # Retain position-1 source bars separately when terminal timestamps
                    # disagree with UTC. Never silently subtract a broker offset.
                    if "stale_or_clock_skew" in flags:
                        result["quarantined_frames"] = result["frames"]
                        result["frames"] = {key: [] for key in FRAMES}
                    else:
                        result.pop("quarantined_frames", None)
                    last_bar_poll = received // 60000
                result["samples"] = (
                    result["samples"]
                    + [
                        dict(
                            q.model_dump(),
                            received=received,
                            utc=utc(q.ms),
                            age_ms=received - q.ms,
                            flags=flags,
                        )
                    ]
                )[-8:]
                moving = (
                    len({x["ms"] for x in result["samples"] if not x["flags"]}) >= 2
                )
                result.update(
                    received=received,
                    warnings=sorted(
                        set(
                            flags
                            + result["bar_warnings"]
                            + (
                                ["quarantined_clock"]
                                if "quarantined_frames" in result
                                else []
                            )
                        )
                    ),
                    status="receiving"
                    if moving and not flags and "quarantined_frames" not in result
                    else "unverified",
                )
                if session:
                    bars = [
                        b
                        for b in result["frames"]["M15"]
                        if b["ms"] + 900000 > session.s["last_bar"]
                    ]
                    session.record(
                        "mt5",
                        q,
                        received,
                        bars,
                        context=dict(
                            spec=result["spec"],
                            flags=result["warnings"],
                            frames=result["frames"] if refresh else {},
                            quarantined=result.get("quarantined_frames", {})
                            if refresh
                            else {},
                        ),
                    )
                    if (
                        received - session.s["freeze"] >= session.policy.duration * 1000
                        and not session.s["halt"]
                    ):
                        session.record("duration")
                    if session.s["halt"]:
                        break
                count += 1
                if not session and count >= 6:
                    break
                publish(root, result)
                time.sleep(1)
    except (
        ConnectionError,
        RuntimeError,
        ValueError,
        AttributeError,
        KeyboardInterrupt,
    ) as exc:
        result.update(
            status="unavailable", warnings=[type(exc).__name__], received=now()
        )
        if session:
            session.record("feed_interrupted")
    result["ended"] = now()
    publish(root, result)
    history = Path(root) / "forward" / ("probe-" + uuid.uuid4().hex + ".json")
    with history.open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    return result
