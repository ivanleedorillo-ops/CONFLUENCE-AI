"""Bounded read-only MT5 sampling. Never infer exchange availability from a weekday."""

import json
import math
import shutil
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter

from .account import Quote
from .risk import Contract

FRAMES = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400}
MAX_SESSION_BYTES = 256 * 1024**2


def clock_evidence(source_ms, received_ms, monotonic_ns, latency_ns):
    """A raw epoch has a UTC rendering even when the source clock is unverified."""
    lead = source_ms - received_ms
    return dict(
        policy="mt5-utc-v1",
        source_epoch_ms=source_ms,
        source_utc_candidate=utc(source_ms),
        received_utc=utc(received_ms),
        monotonic_ns=monotonic_ns,
        poll_latency_ns=latency_ns,
        lead_ms=lead,
        normalized_utc=None,
        method="unverified_identity",
        evidence="MT5 epoch versus local receipt",
        uncertainty_ms=None,
    )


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
        for r in () if data is None else data[:80]:
            ms = int(r["time"]) * 1000
            if ms <= 0 or ms + seconds * 1000 > asof:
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
            rows.append(
                dict(
                    ms=ms,
                    source_epoch_s=ms // 1000,
                    close_ms=ms + seconds * 1000,
                    **bar,
                )
            )
        if not rows or asof - rows[-1]["ms"] >= seconds * 2000:
            warnings.append(tf + "_missing_or_stale")
    return frames, sorted(set(warnings))


def publish(root, result):
    folder = Path(root) / "forward"
    folder.mkdir(exist_ok=True)
    temp = folder / (uuid.uuid4().hex + ".tmp")
    temp.write_text(json.dumps(result, allow_nan=False), encoding="utf8")
    temp.replace(folder / "market.json")


def tick_history(adapter, name, source_ms):
    """Diagnostic only. Query a bounded window in the terminal's own epoch space."""
    start = datetime.fromtimestamp((source_ms - 3000) / 1000, UTC)
    data = adapter._call(
        "copy_ticks_from", name, start, 256, adapter._mt5.COPY_TICKS_ALL
    )
    received = now()
    receipt_ns = time.monotonic_ns()
    if data is None:
        return {"status": "unavailable", "rows": []}
    rows = [
        dict(
            epoch_s=int(row["time"]),
            epoch_ms=int(row["time_msc"]),
            bid=float(row["bid"]),
            ask=float(row["ask"]),
            flags=int(row["flags"]),
        )
        for row in data
    ]
    return dict(
        status="diagnostic_only",
        received_utc=utc(received),
        monotonic_ns=receipt_ns,
        anchor_ms=source_ms,
        limit_reached=len(rows) == 256,
        rows=rows,
    )


def observe(root, session=None, adapter=None, terminal_path=None):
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
        connected=False,
    )
    start_ns = time.monotonic_ns()
    deadline = start_ns + (session.policy.duration if session else 60) * 10**9
    next_poll = start_ns
    bytes_written = 0
    try:
        with adapter.read_only_session(terminal_path):
            name = discover(adapter)
            result["spec"] = specifications(adapter, name)
            previous = None
            last_bar_poll = None
            count = 0
            last_change_ns = start_ns
            while True:
                poll_ns = time.monotonic_ns()
                if session:
                    if (
                        poll_ns >= deadline
                        or now() >= session.s["freeze"] + session.policy.duration * 1000
                    ):
                        session.record("duration")
                        break
                    if session.db.execute(
                        "select 1 from stops where session=?", (session.id,)
                    ).fetchone():
                        session.record("emergency")
                        break
                    if (
                        bytes_written >= MAX_SESSION_BYTES
                        or shutil.disk_usage(root).free < 128 * 1024**2
                    ):
                        session.record("storage_limit")
                        break
                try:
                    q = tick(adapter, name)
                except ConnectionError:
                    if not session:
                        raise
                    session.record("disconnected")
                    break
                received = now()
                received_ns = time.monotonic_ns()
                clock = clock_evidence(
                    q.ms, received, received_ns, received_ns - poll_ns
                )
                flags = []
                if (
                    result["samples"]
                    and received_ns - result["samples"][-1]["clock"]["monotonic_ns"]
                    > 2_000_000_000
                ):
                    flags.append("poll_gap")
                if previous and q.ms <= previous.ms:
                    flags.append("duplicate" if q == previous else "out_of_order")
                    if q == previous and received_ns - last_change_ns > 10_000_000_000:
                        flags.append("no_new_quotes")
                if not 0 <= received - q.ms <= 10000:
                    flags.append("stale_or_clock_skew")
                    flags.append(
                        "future_timestamp" if received < q.ms else "stale_timestamp"
                    )
                if not 0 < q.ask - q.bid <= 0.50:
                    flags.append("abnormal_spread")
                if previous is None or q.ms > previous.ms:
                    previous = q
                    last_change_ns = received_ns
                refresh = received_ns // 60_000_000_000 != last_bar_poll
                if refresh:
                    result["frames"], result["bar_warnings"] = completed(
                        adapter, name, q.ms
                    )
                    # Retain position-1 source bars separately when terminal timestamps
                    # disagree with UTC. Never silently subtract a broker offset.
                    if session and not clock["normalized_utc"]:
                        flags.append("unverified_clock")
                    if "stale_or_clock_skew" in flags or "unverified_clock" in flags:
                        result["quarantined_frames"] = result["frames"]
                        result["frames"] = {key: [] for key in FRAMES}
                    else:
                        result.pop("quarantined_frames", None)
                    last_bar_poll = received_ns // 60_000_000_000
                if (
                    "stale_or_clock_skew" in flags
                    and "quarantined_frames" not in result
                ):
                    result["quarantined_frames"] = result["frames"]
                    result["frames"] = {key: [] for key in FRAMES}
                result["samples"] = (
                    result["samples"]
                    + [
                        dict(
                            q.model_dump(),
                            received=received,
                            utc=utc(q.ms),
                            age_ms=received - q.ms,
                            clock=clock,
                            flags=flags,
                        )
                    ]
                )[-8:]
                moving = (
                    len({x["ms"] for x in result["samples"] if not x["flags"]}) >= 2
                )
                result.update(
                    connected=True,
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
                    result["session"] = session.id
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
                            clock=clock,
                            elapsed_ns=received_ns - start_ns,
                            quote_flags=flags,
                            spec=result["spec"],
                            flags=result["warnings"],
                            frames=result["frames"] if refresh else {},
                            quarantined=result.get("quarantined_frames", {})
                            if refresh
                            else {},
                        ),
                    )
                    bytes_written += session.db.execute(
                        "select length(receipt) from events where session=? and revision=?",
                        (session.id, session.rev),
                    ).fetchone()[0]
                    if (
                        received - session.s["freeze"] >= session.policy.duration * 1000
                        and not session.s["halt"]
                    ):
                        session.record("duration")
                    if session.s["halt"]:
                        break
                count += 1
                if not session and count >= 6:
                    if hasattr(adapter._mt5, "COPY_TICKS_ALL"):
                        result["tick_history"] = tick_history(adapter, name, q.ms)
                    break
                publish(root, result)
                next_poll += 1_000_000_000
                if time.monotonic_ns() > next_poll:
                    next_poll = time.monotonic_ns() + 1_000_000_000
                time.sleep(
                    max(0, (min(next_poll, deadline) - time.monotonic_ns()) / 1e9)
                )
    except (
        ConnectionError,
        RuntimeError,
        ValueError,
        AttributeError,
        OSError,
        KeyboardInterrupt,
    ) as exc:
        result.update(
            status="unavailable", warnings=[type(exc).__name__], received=now()
        )
        if session:
            session.record(
                "storage_failure" if isinstance(exc, OSError) else "feed_interrupted",
                context={"flags": [type(exc).__name__]},
            )
    result["ended"] = now()
    result["connected"] = False
    if session:
        result["status"] = session.s["halt"]
        result["elapsed_ns"] = time.monotonic_ns() - start_ns
    publish(root, result)
    if session:
        return result
    history = Path(root) / "forward" / ("probe-" + uuid.uuid4().hex + ".json")
    with history.open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    return result
