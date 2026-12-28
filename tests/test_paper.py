import ast
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from engine.adapters.mt5_readonly import FORBIDDEN_TRADING_MT5_CALLS, MT5ReadOnlyAdapter
from engine.paper.account import Quote, Review, features
from engine.paper.feed import discover, tick
from engine.paper.risk import Contract, Policy, barrier, plan, volume
from engine.paper.store import Session, connect, recover, writer

T = 1800000000000
SPEC = Contract(
    symbol="XAUUSD.a",
    currency="USD",
    quote="USD",
    fx=1,
    contract=100,
    tick=0.01,
    value=1,
    minimum=0.01,
    maximum=10,
    step=0.01,
    stop_distance=0.05,
    commission=7,
    slip=0.05,
    other=0,
)


def pol(**kw):
    return Policy(**dict(dict(version="ma20-60-v1", stop="fixed", distance=2), **kw))


def q(ms=T, bid=100, spread=0.2):
    return Quote(ms=ms, bid=bid, ask=bid + spread)


def send(session, ms=T, bid=100, spread=0.2, bars=(), review=None):
    return session.record("tick", q(ms, bid, spread), ms, bars, review)


def cross(side=1, ms=T):
    return [
        dict(
            ms=ms - 900000 * (61 - i),
            low=99.0,
            high=101.0,
            close=100.0 + (side if i == 60 else 0),
        )
        for i in range(61)
    ]


def opened(tmp_path, side=1, **kw):
    session = Session.start(connect(tmp_path), pol(**kw), SPEC, replay_ms=T - 1)
    send(session, bars=cross(side))
    assert session.s["pending"] and not session.s["positions"]
    send(session, T + 1)
    return session


@pytest.mark.parametrize(
    "balance,risk,lots",
    [
        (100, 0.5, 0),
        (500, 0.5, 0.01),
        (1000, 0.5, 0.02),
        (10000, 0.5, 0.21),
        (500, 0, 0),
    ],
)
def test_budget(balance, risk, lots):
    if lots:
        p = plan(pol(risk=risk), SPEC, balance, balance, 1, 100, 100.2, {})
        assert (
            p["lots"] == lots
            and p["planned"] <= balance * risk / 100
            and p["net_rr"] < p["gross_rr"]
        )
    else:
        with pytest.raises(ValueError, match="INSUFFICIENT"):
            plan(pol(risk=risk), SPEC, balance, balance, 1, 100, 100.2, {})


def test_fx_cost_and_floor():
    assert volume(2.369, 237, SPEC) == 0
    assert volume(4.74, 237, SPEC) == 0.02
    fx = Contract(
        **dict(SPEC.model_dump(), currency="PHP", fx=50.0, value=50.0, commission=350.0)
    )
    assert plan(pol(currency="PHP"), fx, 50000, 500, 1, 100, 100.2, {})["lots"] == 0.02
    for changes in [
        dict(value=0),
        dict(contract=1),
        dict(fx=2),
        dict(step=0),
        dict(tick=float("nan")),
    ]:
        with pytest.raises(ValidationError):
            Contract(**dict(SPEC.model_dump(), **changes))
    with pytest.raises(ValueError):
        plan(pol(distance=0.1), SPEC, 1000, 5, 1, 100, 100.2, {})
    with pytest.raises(ValueError):
        pol(risk=1.01)
    with pytest.raises(ValueError):
        pol(stress=True, risk=5.01)
    assert pol(stress=True, risk=5, aggregate=5).risk == 5


@pytest.mark.parametrize(
    "side,bid,reason",
    [(1, 96, "stop"), (-1, 104, "stop"), (1, 108, "target"), (-1, 92, "target")],
)
def test_execution_journal(tmp_path, side, bid, reason):
    a = opened(tmp_path, side)
    initial = a.s["positions"][0]
    assert initial["entry_ms"] == T + 1
    send(a, T + 1)
    assert a.s["entries"] == 1
    (trade,) = send(a, T + 2, bid)
    assert trade["reason"] == reason
    assert trade["net"] == pytest.approx(trade["gross"] - trade["costs"])
    assert trade["net"] == pytest.approx(
        side * (trade["exit"] - trade["entry"]) * 2 - 0.14
    )
    assert a.report()["net"] == pytest.approx(trade["net"])
    if reason == "stop":
        assert (
            trade["realized_r"] < -1
            and trade["classification"] == "normal_strategy_loss"
        )
    assert a.db.execute("select count(*) from reviews").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        a.db.execute("delete from trades")
    a.db.close()


def test_barrier_ambiguity_and_gap():
    assert barrier(1, 90, 110, 100, 88, 113) == ("stop", 90)
    assert barrier(-1, 110, 90, 120, 80, 120) == ("stop", 120)


@pytest.mark.parametrize("reason", ["daily", "weekly", "drawdown", "cooldown"])
def test_limits_persist(tmp_path, reason):
    a = opened(tmp_path, **{reason: 1 if reason == "cooldown" else 0.6})
    send(a, T + 2, 96)
    assert a.s["halt"] == reason
    with pytest.raises(ValidationError):
        a.policy.risk = 1.0
    b = Session(a.db, a.id)
    assert b.s["halt"] == reason and b.s["losses"] == 1
    b.s["policy"]["risk"] = 1.0
    with pytest.raises(ValueError):
        send(b, T + 3)
    a.db.close()


def test_emergency_and_recovery(tmp_path):
    with writer(tmp_path) as db:
        a = Session.start(db, pol(), SPEC, replay_ms=T - 1)
        send(a, bars=cross())
        assert recover(db) == [a.id]
        assert not Session(db, a.id).s["pending"]
        with pytest.raises(RuntimeError):
            send(a, T + 2)
    a = opened(tmp_path)
    a.db.close()
    with writer(tmp_path) as db:
        assert recover(db) == [a.id]
        b = Session(db, a.id)
        assert b.s["uncertain"] and b.s["positions"] and not b.report()["closed"]
        assert send(b, T + 20000)[0]["quality"] == "uncertain"
    c = opened(tmp_path)
    with c.db:
        c.db.execute("insert into stops values(?)", (c.id,))
    assert send(c, T + 2)[0]["reason"] == "emergency"
    c.db.close()


def test_no_inference_on_budget_exhaustion(tmp_path):
    a = Session.start(connect(tmp_path), pol(ai_required=True), SPEC, replay_ms=T - 1)
    send(a, bars=cross())
    assert not a.s["pending"] and a.s["rejected"]["AI_UNAVAILABLE_OR_VETO"] == 1
    b = Session.start(a.db, pol(ai_required=True), SPEC, replay_ms=T - 1)
    vote = Review(
        decision="PAPER_LONG_CANDIDATE", summary="fixture", evidence=f"m15:{T}"
    )
    send(b, review=vote)
    assert not b.s["pending"]
    c = Session.start(a.db, pol(ai_required=True), SPEC, replay_ms=T - 1)
    send(c, bars=cross(), review=vote)
    send(c, T + 1)
    assert send(c, T + 2, 95)[0]["reason"] == "stop"
    a.db.close()


def test_no_lookahead_or_missed_fill(tmp_path):
    a = Session.start(connect(tmp_path), pol(), SPEC, replay_ms=T - 1)
    send(a, bars=cross(ms=T + 1))
    assert not a.s["pending"]
    send(a, T + 1, bars=cross(ms=T + 1))
    assert a.s["pending"]
    send(a, T + 11001)
    assert not a.s["positions"] and not a.s["pending"]
    a.db.close()


def test_feed_health(tmp_path):
    a = opened(tmp_path)
    send(a, T)
    assert a.s["halt"] == "out_of_order"
    a.db.close()
    b = opened(tmp_path)
    b.record("late", q(T + 2), T + 20000)
    assert b.s["uncertain"]
    b.db.close()
    c = opened(tmp_path)
    assert send(c, T + 2, 95, 1)[0]["reason"] == "stop"
    c.db.close()
    fake = MT5ReadOnlyAdapter(
        SimpleNamespace(
            terminal_info=lambda: None,
            symbols_get=lambda: [SimpleNamespace(name="mXAUUSD.a")],
        )
    )
    assert discover(fake) == "mXAUUSD.a"
    with pytest.raises(ConnectionError):
        tick(fake, "mXAUUSD.a")


def test_static_runtime_boundary():
    for path in [
        p
        for root in ("engine", "backtesting", "agents")
        for p in Path(root).rglob("*.py")
    ]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Import):
                if any(alias.name == "MetaTrader5" for alias in node.names):
                    assert path.as_posix() == "engine/adapters/mt5_readonly.py"
            if isinstance(node, ast.ImportFrom):
                assert node.module != "MetaTrader5"
            if isinstance(node, ast.Attribute):
                assert node.attr not in {"order_send", "order_check", "position_close"}
    for name in FORBIDDEN_TRADING_MT5_CALLS | {
        "unknown",
        "deposit",
        "withdraw",
        "position_close",
    }:
        with pytest.raises(PermissionError):
            MT5ReadOnlyAdapter(object())._call(name)


def test_observation_gate(tmp_path):
    with writer(tmp_path) as db:
        for policy, approval in [
            (pol(), "APPROVE-OBSERVATION-4H"),
            (Policy(entries=0, risk=0), None),
        ]:
            with pytest.raises(PermissionError):
                Session.start(db, policy, approval=approval)


def test_monitor_while_historical_replay(tmp_path):
    from test_v161_directional_ablation import _make_synthetic_gold_df

    from agents.matched import training_packet

    a = opened(tmp_path)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(training_packet, _make_synthetic_gold_df(), "XAUUSD_H4")
        assert send(a, T + 2, 96)[0]["reason"] == "stop"
        assert len(future.result()["scores"]) == 36
    a.db.close()


@pytest.mark.skipif(not os.getenv("CF_PRIVATE_FIXTURES"), reason="private local replay")
def test_historical_warmup(tmp_path):
    from agents.matched import partitions
    from engine.storage import ResearchStorage

    if os.getenv("CF_ARCHIVED_REGRESSIONS") == "1":
        # No production bars enter feature computation in archive-only mode.
        from engine.data.market_library import HistoricalMarketLibrary

        storage = ResearchStorage(os.environ["CF_PRIVATE_FIXTURES"])
        rows = HistoricalMarketLibrary(storage).scan_processed_datasets()
        assert any(
            r["symbol"] == "XAUUSD"
            and r["timeframe"] == "M15"
            and r["bar_count"] >= 200
            and storage.compute_sha256(Path(r["storage_path"])) == r["sha256"]
            for r in rows
        )
        return
    train, _, _ = partitions(
        ResearchStorage(os.environ["CF_PRIVATE_FIXTURES"]), "XAUUSD_M15"
    )
    bars = [
        dict(
            ms=int(r.timestamp_utc.timestamp() * 1000),
            low=r.low,
            high=r.high,
            close=r.close,
        )
        for r in train.tail(200).itertuples()
    ]
    a = Session.start(connect(tmp_path), pol(), SPEC, replay_ms=bars[0]["ms"])
    for bar in bars:
        features(a.s, [bar], bar["ms"] + 900000)
    assert a.s["features"]["atr"] > 0 and len(a.s["closes"]) <= 60
    a.db.close()


def test_training_investigation_is_scoped_and_isolated(tmp_path, monkeypatch):
    from test_v161_directional_ablation import _make_synthetic_gold_df

    from engine.paper import research
    from engine.storage import ResearchStorage

    storage = ResearchStorage(tmp_path)
    a = opened(tmp_path, stop="atr", distance=2.5, balance=5000)
    send(a, T + 2, 90)
    a.record("shutdown")
    frame = _make_synthetic_gold_df(800)
    manifest = dict(
        source_dataset_sha256="a" * 64,
        training_partition=dict(end_utc="2024-02-25T00:00:00Z"),
    )
    monkeypatch.setattr(research, "partitions", lambda *_: (frame, None, manifest))
    proposal = research.investigate(storage, a.id, 1)
    assert Session(a.db, a.id).s["exposed"]
    with pytest.raises(PermissionError):
        research.investigate(storage, a.id, 1, "wrong")
    result = research.investigate(storage, a.id, 1, proposal["id"])
    assert (
        not result["holdout_evaluated"]
        and not result["eligible_for_adaptive_retrieval"]
    )
    assert Session(a.db, a.id).policy == a.policy
    report = Session(a.db, a.id).report()
    assert report["reviews_queued"] == 0 and len(report["historical_experiments"]) == 1
    with pytest.raises(PermissionError):
        research.investigate(storage, a.id, 1, proposal["id"])
    a.db.close()


def test_trailing_partial_and_time_exit(tmp_path):
    a = opened(tmp_path, partial=True, trail=0.75, time_exit=5, aggregate=1)
    send(a, T + 2, 102.5)
    p = a.s["positions"][0]
    assert p["remaining"] == 0.01 and p["stop"] > p["initial_stop"]
    initial = p["stop"]
    send(a, T + 3, 102.3)
    assert p["stop"] == initial
    (trade,) = send(a, T + 5001, 102.2)
    assert trade["reason"] == "time" and trade["net"] == pytest.approx(
        a.report()["net"]
    )
    a.db.close()


def test_day_week_and_floating_halt(tmp_path):
    t = 1798416000000  # Monday UTC
    a = Session.start(
        connect(tmp_path),
        pol(daily=0.5, weekly=0.5, drawdown=0.5),
        SPEC,
        replay_ms=t - 5001,
    )
    send(a, t - 5000, bars=cross(ms=t - 5000))
    send(a, t - 4999)
    before = a.s["equity"]
    send(a, t + 1)
    assert a.s["daily"] == a.s["weekly"] == before
    a.db.close()
    b = opened(tmp_path, drawdown=0.5, balance=1000, concurrent=2)
    send(b, T + 2, 101.8)
    closed = send(b, T + 3, 99)
    assert closed[0]["reason"] == "drawdown"
    b.db.close()


def test_diagnostic_mock(tmp_path, monkeypatch):
    import time

    from engine.paper import feed

    fake = SimpleNamespace(
        initialize=lambda: True,
        shutdown=lambda: True,
        symbols_get=lambda: [SimpleNamespace(name="XAUUSD")],
    )
    for tf in feed.FRAMES:
        setattr(fake, "TIMEFRAME_" + tf, tf)
    fake.copy_rates_from_pos = lambda name, tf, start, count: [
        dict(
            time=T // 1000 - feed.FRAMES[tf],
            open=99,
            low=98,
            high=101,
            close=100,
            spread=12,
        )
    ]
    stamps = iter(range(T, T + 6))
    monkeypatch.setattr(feed, "tick", lambda *_: q(next(stamps)))
    monkeypatch.setattr(feed, "specifications", lambda *_: {})
    monkeypatch.setattr(feed, "now", lambda: T + 6)
    # The first poll must initialize all frames even in the first monotonic minute.
    monkeypatch.setattr(time, "monotonic_ns", lambda: 1_000_000_000)
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    r = feed.observe(tmp_path, adapter=MT5ReadOnlyAdapter(fake))
    assert r["status"] == "receiving" and len(r["frames"]) == 5
    assert r["frames"]["M15"][0]["spread"] == 12
    assert not (tmp_path / "forward/paper.sqlite").exists()


def test_quarantine_never_becomes_evidence(tmp_path, monkeypatch):
    from engine.paper import feed

    monkeypatch.setattr(feed.time, "time_ns", lambda: (T - 1) * 1000000)
    db = connect(tmp_path)
    a = Session.start(db, Policy(entries=0, risk=0), approval="APPROVE-OBSERVATION-4H")
    a.record("mt5", q(T + 7200000), T, context={"flags": ["stale_or_clock_skew"]})
    assert not a.s["last"] and a.s["observations"] == 1 and a.s["events"] == 0
    a.record("mt5", q(T + 1000), T + 1001, context={"flags": []})
    assert a.s["events"] == 1 and not a.s["positions"]
    a.record("shutdown")
    db.close()
    replay = opened(tmp_path)
    with pytest.raises(PermissionError):
        feed.observe(tmp_path, replay)
    replay.db.close()


def test_process_exit_rolls_back_half_transaction(tmp_path):
    import subprocess
    import sys

    a = opened(tmp_path)
    a.db.close()
    script = """
import os,sqlite3,sys
db=sqlite3.connect(sys.argv[1])
db.execute('begin immediate')
db.execute("update sessions set state='{}'")
db.execute("insert into trades values('interrupted',1,'{}')")
os._exit(23)
"""
    r = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path / "forward/paper.sqlite")],
        timeout=20,
    )
    assert r.returncode == 23
    with writer(tmp_path) as db:
        assert recover(db) == [a.id]
        assert db.execute("select count(*) from trades").fetchone() == (0,)
        assert Session(db, a.id).s["uncertain"]


def test_limits_and_bad_structure(tmp_path):
    a = opened(tmp_path)
    assert a.s["available"] < a.s["equity"] * 0.01
    other = Session.start(a.db, pol(entries=0), SPEC, replay_ms=T - 1)
    send(other, bars=cross())
    assert other.s["rejected"] == {"SPREAD_OR_CAPACITY": 1}
    with pytest.raises(ValueError, match="INVALID_STOP_OR_TARGET"):
        plan(pol(target="structure"), SPEC, 1000, 5, 1, 100, 100.2, {"high": 99.0})
    with pytest.raises(ValueError):
        plan(pol(), SPEC, 1000, 5, 1, 100, 101, {})
    for rr in [1, 1.5, 2, 3]:
        assert plan(pol(target=rr), SPEC, 1000, 5, -1, 100, 100.2, {})[
            "gross_rr"
        ] == pytest.approx(rr)
    a.db.close()
