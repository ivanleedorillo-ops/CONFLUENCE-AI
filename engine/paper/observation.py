"""Local observation statistics computed from committed receipts."""

from collections import Counter
from datetime import UTC, datetime
import json
import os
from pathlib import Path
from statistics import fmean, median, pstdev
import time
from zoneinfo import ZoneInfo


def resources():
    if os.name == "nt":
        import ctypes

        counters = (ctypes.c_size_t * 12)()
        counters[0] = ctypes.sizeof(counters)
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(-1), ctypes.byref(counters), ctypes.sizeof(counters)
        )
        peak = counters[1] if ok else None
    else:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if os.uname().sysname != "Darwin":
            peak *= 1024
    return dict(cpu_seconds=time.process_time(), peak_working_set_bytes=peak)


def timestamps(ms):
    instant = datetime.fromtimestamp(ms / 1000, UTC)
    return dict(
        utc=instant.isoformat(),
        philippine=instant.astimezone(ZoneInfo("Asia/Manila")).isoformat(),
    )


def distribution(values):
    if not values:
        return None
    return dict(
        min=min(values),
        median=median(values),
        mean=fmean(values),
        stddev=pstdev(values),
        max=max(values),
    )


def summarize(session):
    from .feed import FRAMES

    state = session.s
    samples, lead, spreads = set(), [], []
    accepted = quarantined = storage = 0
    warnings, spread_counts = Counter(), Counter()
    bars = {name: set() for name in FRAMES}
    usable = {name: set() for name in FRAMES}
    elapsed, spec, end, usage = 0, None, None, None
    intervals, latencies = [], []
    previous = None
    clock_drift = []
    first_receipt = None
    for (raw,) in session.db.execute(
        "select receipt from events where session=? order by revision", (session.id,)
    ):
        storage += len(raw.encode())
        event = json.loads(raw)
        if "quote" not in event:
            end = event.get("ended_ms", event.get("received"))
            usage = event.get("resources")
            continue
        q, context = event["quote"], event.get("context") or {}
        spec = context.get("spec", spec)
        samples.add((q["ms"], q["bid"], q["ask"]))
        lead.append(q["ms"] - event["received"])
        spread = round(q["ask"] - q["bid"], 8)
        spreads.append(spread)
        spread_counts[str(spread)] += 1
        elapsed = context.get("elapsed_ns", elapsed)
        clock = context.get("clock")
        if clock:
            stamp = clock["monotonic_ns"]
            if previous is not None:
                intervals.append((stamp - previous) / 1e6)
            if first_receipt is None:
                first_receipt = (event["received"], stamp)
            clock_drift.append(
                event["received"] - first_receipt[0] - (stamp - first_receipt[1]) / 1e6
            )
            previous = stamp
            latencies.append(clock["poll_latency_ns"] / 1e6)
        warnings.update(context.get("flags", []))
        excluded = event.get("quarantined", False)
        quarantined += int(excluded)
        accepted += int(not excluded)
        for name in FRAMES:
            for key in ("frames", "quarantined"):
                for bar in context.get(key, {}).get(name, []):
                    bars[name].add(bar["ms"])
                    if key == "frames" and not excluded and bar["ms"] > state["freeze"]:
                        usable[name].add(bar["ms"])
    root = Path(session.db.execute("pragma database_list").fetchone()[2]).parent
    return dict(
        session=session.id,
        mode="OBSERVATION_ONLY",
        start=timestamps(state["freeze"]),
        end=timestamps(end) if end else None,
        stop=state["halt"],
        duration_seconds=(end - state["freeze"]) / 1000 if end else elapsed / 1e9,
        samples=len(lead),
        unique=len(samples),
        accepted=accepted,
        quarantined=quarantined,
        lead_ms=distribution(lead),
        spread_usd=distribution(spreads),
        spread_frequency=spread_counts,
        receipt_wall_minus_monotonic_ms=distribution(clock_drift),
        interval_ms=distribution(intervals),
        poll_latency_ms=distribution(latencies),
        intervals_over_two_seconds=sum(value > 2000 for value in intervals),
        warnings=warnings,
        interruptions={
            k: v for k, v in state["warnings"].items() if not k.startswith("feed:")
        },
        completed_source_bars={k: len(v) for k, v in bars.items()},
        accepted_post_freeze_bars={k: len(v) for k, v in usable.items()},
        contract=spec,
        resources=usage,
        receipt_bytes=storage,
        database_bytes=sum(p.stat().st_size for p in root.glob("paper.sqlite*")),
        entries=state["entries"],
        fills=len(state["positions"])
        + session.db.execute(
            "select count(*) from trades where session=?", (session.id,)
        ).fetchone()[0],
        inference_requests=0,
        coverage="one-second samples, incomplete tick coverage",
        blockers=[
            "STRATEGY_NOT_VALIDATED",
            "EXTERNAL_INFERENCE_DISABLED",
            "AWAITING_OPERATOR_APPROVAL",
            "Unverified session costs",
            "Incomplete tick coverage",
        ]
        + (["FEED_QUARANTINED", "Unverified clock"] if quarantined else [])
        + (["Missing live feed"] if not lead else []),
    )
