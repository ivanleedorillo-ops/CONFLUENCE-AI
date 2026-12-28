from datetime import datetime, UTC, timedelta
from math import inf, nan

import pytest

from backtesting.protective import historical_bar, run_protected, metrics
from engine.paper.account import initial, limits, roll, Quote
from engine.paper.learning import investigate, propose, prospective
from engine.paper.protected import Bar, PERIOD
from engine.paper.risk import PROTECTED, Policy, size, plan
from engine.paper.store import Session, connect, recover
from test_paper import SPEC, T


def policy(**options):
    return Policy(
        **dict(
            dict(
                version=PROTECTED,
                duration=86400,
                balance=10000,
                stop="fixed",
                distance=2,
                fixed_lots=0.02,
                target=None,
            ),
            **options,
        )
    )


def bar(i, close=100.0, opening=100.0, low=None, high=None, **kw):
    return Bar(
        **dict(
            dict(
                ms=T + i * PERIOD,
                open=opening,
                close=close,
                high=high or max(opening, close) + 0.1,
                low=low or min(opening, close) - 0.1,
                spread=0.2,
                verified=True,
            ),
            **kw,
        )
    )


def setup(side=1):
    return [bar(i) for i in range(60)] + [bar(60, 100 + side)]


def run(bars, **options):
    return run_protected(bars, policy(**options), SPEC)


@pytest.mark.parametrize(
    "balance,expected",
    [
        (100, 0),
        (500, 0.01),
        (1000, 0.02),
        (2000, 0.04),
        (5000, 0.1),
        (10000, 0.21),
        (1234, 0.02),
    ],
)
def test_budget(balance, expected):
    args = (policy(fixed_lots=None), SPEC, balance, balance, 1, 100.0, 100.2, {})
    if not expected:
        with pytest.raises(ValueError, match="INSUFFICIENT_RISK_BUDGET"):
            plan(*args)
        return
    order = plan(*args)
    assert order["loss_per_lot"] == 237
    assert order["lots"] == expected
    assert order["planned"] <= balance * 0.005


@pytest.mark.parametrize(
    "changes,reason",
    [
        (dict(equity=0), "INSUFFICIENT"),
        (dict(equity=-1), "INSUFFICIENT"),
        (dict(balance=0), "INSUFFICIENT"),
        (dict(available=-1), "RISK_LIMIT"),
        (dict(stop=None), "INVALID_PROTECTIVE_STOP"),
        (dict(stop=100.25), "INVALID_PROTECTIVE_STOP"),
        (dict(stop=102), "INVALID_PROTECTIVE_STOP"),
        (dict(stop=-1), "INVALID_PROTECTIVE_STOP"),
        (dict(stop=nan), "INVALID_PROTECTIVE_STOP"),
        (dict(entry=inf), "NONFINITE"),
        (dict(spread=nan), "NONFINITE"),
        (dict(spread=0.51), "UNRELIABLE"),
        (dict(halted=True), "RISK_LIMIT"),
        (dict(open_risk=10), "RISK_LIMIT"),
        (dict(evidence_ok=False), "UNVERIFIED"),
        (dict(spec=None), "MISSING_SYMBOL"),
        (dict(policy=policy(risk=0)), "INSUFFICIENT"),
        (dict(policy=policy(currency="SGD")), "INVALID_CURRENCY"),
    ],
)
def test_reject(changes, reason):
    args = dict(
        policy=policy(),
        spec=SPEC,
        equity=1000,
        balance=1000,
        available=10,
        side=1,
        entry=100.25,
        stop=98.25,
        spread=0.2,
    )
    with pytest.raises(ValueError, match=reason):
        size(**dict(args, **changes))


def test_maximum_and_absolute_stop():
    spec = SPEC.model_copy(update={"maximum": 0.055})
    order = plan(
        policy(fixed_lots=None, stop_price=98.25), spec, 10000, 100, 1, 100, 100.2, {}
    )
    assert order["lots"] == 0.05 and order["stop"] == 98.25
    with pytest.raises(ValueError, match="INSUFFICIENT"):
        plan(policy(), spec, 500, 5, 1, 100, 100.2, {})


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("target", [1, 1.5, 2, 3])
def test_target_and_spread(side, target):
    (trade,) = run(
        setup(side)
        + [bar(61, high=108 if side == 1 else 100.1, low=92 if side == -1 else 99.9)],
        target=target,
    )["trades"]
    assert trade["entry_ms"] == T + 61 * PERIOD and trade["reason"] == "target"
    assert trade["entry"] == pytest.approx(100.25 if side == 1 else 99.95)
    assert trade["net"] == pytest.approx(4 * target - 0.24)
    assert trade["costs"] == pytest.approx(0.74)
    assert trade["gross_rr"] == pytest.approx(target)
    assert trade["net_rr"] < target


@pytest.mark.parametrize("side", [1, -1])
def test_gap_and_ambiguity(side):
    (trade,) = run(setup(side) + [bar(61, low=90, high=110)], target=2)["trades"]
    assert trade["reason"] == "stop" and trade["net"] == pytest.approx(-4.24)
    gap = 100 - side * 10
    (trade,) = run(setup(side) + [bar(61), bar(62, gap, gap)])["trades"]
    assert trade["exit"] == pytest.approx(89.95 if side == 1 else 110.25)
    assert trade["realized_r"] < -1
    assert trade["modeled_r"] == pytest.approx(-1)


def test_trail_causality():
    bars = setup() + [
        bar(61, 103, low=99),
        bar(62, 103, 103, low=102.95),
        bar(63, 101, 101),
    ]
    (trade,) = run(bars, trail=2.5)["trades"]
    assert trade["reason"] == "stop" and trade["exit_ms"] == T + 63 * PERIOD
    assert trade["stop_history"][1]["ms"] == T + 62 * PERIOD
    assert trade["stop"] > trade["initial_stop"]


@pytest.mark.parametrize("side", [1, -1])
def test_structure(side):
    (trade,) = run(
        setup(side) + [bar(61, 100 - side * 0.5), bar(62)], structure_exit=True
    )["trades"]
    assert trade["reason"] == "structure" and trade["exit_ms"] == T + 62 * PERIOD


def test_timeout():
    (trade,) = run(setup() + [bar(i) for i in range(61, 79)], timeout_bars=16)["trades"]
    assert trade["reason"] == "timeout" and trade["bars_held"] == 16
    assert trade["exit_ms"] == T + 77 * PERIOD


def test_cross_persistence_gap_reset():
    assert run(setup()[:60])["state"]["signals"] == 0
    assert run([bar(i, 100 + i * 0.01) for i in range(65)])["state"]["entries"] == 0
    assert (
        run(setup() + [bar(61, low=90)] + [bar(i) for i in range(62, 70)])["state"][
            "entries"
        ]
        == 1
    )
    assert (
        run(setup() + [bar(61, high=110)] + [bar(i) for i in range(62, 70)], target=1)[
            "state"
        ]["entries"]
        == 1
    )
    state = run(setup() + [bar(62), bar(63, 101)])["state"]
    assert (
        state["rejected"]["NO_TRADE_MISSING_BAR"] == 1
        and not state["features"]["ready"]
    )
    assert not run(setup() + [bar(61)], risk=0)["trades"]


@pytest.mark.parametrize("which", ["daily", "weekly", "drawdown", "cooldown"])
def test_halts(which):
    options = {key: 50 for key in ["daily", "weekly", "drawdown"]}
    if which != "cooldown":
        options[which] = 0.05
    else:
        options["cooldown"] = 1
    state = run(setup() + [bar(61), bar(62, 90, 90), bar(63)], **options)["state"]
    assert state["halt"] == which and state["available"] == 0


def test_reset():
    monday = int(datetime(2027, 1, 4, tzinfo=UTC).timestamp() * 1000)
    s = initial("test", policy(), SPEC, monday - PERIOD, "replay")
    s["equity"] = 9876
    roll(s, Quote(ms=monday, bid=100, ask=101))
    assert s["daily"] == s["weekly"] == 9876 and s["peak"] == 10000
    s["last"] = {"ms": monday}
    s["equity"] = 9800
    roll(s, Quote(ms=monday + 86400000, bid=100, ask=101))
    assert s["weekly"] == 9876 and s["daily"] == 9800
    s["source"] = "mt5-observation"
    roll(s, Quote(ms=monday + 7 * 86400000, bid=100, ask=101))
    assert s["weekly"] == 9876 and s["daily"] == 9800


@pytest.mark.parametrize("side", [1, -1])
def test_parity_restart(tmp_path, side):
    bars = setup(side) + [
        bar(61),
        bar(62, 100 - side * 1.5),
        bar(63),
        bar(64, high=110, low=90),
        bar(65),
    ]
    db = connect(tmp_path)
    a = Session.start(db, policy(), SPEC, replay_ms=T)
    result = run_protected(bars, a.policy, SPEC, session=a.id)
    for i, (b, event) in enumerate(zip(bars, result["events"], strict=True)):
        closed = a.record(
            "bar", bar=b, received=b.ms + PERIOD, final=i == len(bars) - 1
        )
        assert closed == event["closed"]
        for key in (
            "pending",
            "entries",
            "positions",
            "equity",
            "dd",
            "rejected",
            "halt",
        ):
            assert a.s[key] == event[key]
        if i in (60, 61, 64):
            db.close()
            db = connect(tmp_path)
            a = Session(db, a.id)
            assert not a.record("duplicate", bar=b, received=b.ms + PERIOD)
    assert a.report()["closed"] == result["trades"]
    assert a.s["entries"] == 2 and a.s["losses"] == 2
    assert a.s["warnings"]["duplicate"] == 3
    db.close()


def test_recovery_and_evidence(tmp_path):
    db = connect(tmp_path)
    a = Session.start(db, policy(), SPEC, replay_ms=T)
    for b in setup() + [bar(61), bar(62, low=90)]:
        a.record("bar", bar=b, received=b.ms + PERIOD)
    assert recover(db) == [a.id]
    a.reload()
    assert a.s["losses"] == 1 and a.s["halt"] == "restart_reconciliation_required"
    with pytest.raises(PermissionError):
        Session.start(db, policy(), SPEC, approval="APPROVE-OBSERVATION-4H")
    db.close()
    assert (
        run([bar(0, verified=False)])["state"]["halt"]
        == "NO_TRADE_UNVERIFIED_MARKET_EVIDENCE"
    )
    assert (
        historical_bar(
            ms=T, open=100, high=101, low=99, close=100, spread_points=0, point=0.01
        ).spread
        == 0.25
    )


def test_review_and_metrics():
    result = run(setup() + [bar(61, low=90)])
    (t,) = result["trades"]
    assert t["investigation"] == "normal_strategy_loss"
    assert investigate(t, SPEC, entry_valid=False) == "invalid_entry"
    assert investigate(t, SPEC, execution_valid=False) == "execution_defect"
    assert investigate(t, SPEC, risk_valid=False) == "risk_policy_violation"
    assert investigate(dict(t, quality="uncertain"), SPEC) == "insufficient_evidence"
    m = metrics(result, SPEC, sample_bars=62, passive_net=100, parent_net=0)
    assert m["exposure_scaled_passive"] == pytest.approx(100 / 62)
    assert m["stressed_net"] < m["net"]
    args = ("stop_distance_weakness", "change ATR", "lower net", "cash", "match risk")
    with pytest.raises(ValueError):
        propose("parent", ["a"], *args)
    assert propose("parent", ["a", "b"], *args)["trial_budget"] == 2


def test_prospective():
    now = datetime.now(UTC)
    scope = "prospective_operational"
    row = dict(
        scope=scope,
        verified_utc=now.isoformat(),
        available_utc=now.isoformat(),
        status="verified",
        eligible_for_adaptive_retrieval=True,
        provisional=False,
        synthetic=False,
        quarantined=False,
    )
    assert prospective([row], now, scope=scope) == [row]
    assert not prospective([row], now - timedelta(seconds=1), scope=scope)
    for flag in ("provisional", "synthetic", "quarantined"):
        assert not prospective([dict(row, **{flag: True})], now, scope=scope)
    with pytest.raises(ValueError):
        prospective(
            [dict(row, verified_utc=(now + timedelta(seconds=1)).isoformat())],
            now,
            scope=scope,
        )


def test_clock(monkeypatch):
    from engine.paper import clock

    results = iter(
        [
            "Singapore Standard Time",
            "Running",
            "Source: Local CMOS Clock\nLeap Indicator: 3\nStratum: 0\nLast Successful Sync Time: unspecified",
            "+2.310s\n-0.020s",
        ]
    )
    calls = []

    def read(args):
        calls.append(args)
        return next(results)

    monkeypatch.setattr(clock, "_read", read)
    data = clock.diagnose(compare=True)
    assert data["offset_seconds"] == [2.31, -0.02]
    assert data["broker_utc"] == "unverified" and not data["correction_applied"]
    assert all("/resync" not in cmd and "/config" not in cmd for cmd in calls)


def test_manifests(tmp_path):
    from agents.matched import digest, seal
    from agents.protective_plans import prepare
    from agents.training_plan import proposal
    import json

    details = dict(
        task="XAUUSD_M15",
        locked=True,
        source_clock="unverified",
        sha256="a" * 64,
        dataset="synthetic",
        training_hash="b" * 64,
        protocol="chronological_pre_exposure_60_20_20",
        parts=dict(
            training=dict(
                start_utc="2024-01-02T00:00:00+00:00",
                end_utc="2024-01-26T23:00:00+00:00",
                bar_count=600,
            )
        ),
    )
    plan = proposal(details)
    token = digest(plan)
    folder = tmp_path / token
    seal(tmp_path, token, plan)
    rows = [
        dict(config=cfg, candidate=i, trades=40, dd=5, excess=-1 if i == 7 else -2)
        for i, cfg in enumerate(plan["grid"])
    ]
    result = dict(
        plan=token,
        scope="training_only",
        holdout_evaluated=False,
        validation_evaluated=False,
        promotion=False,
        rows=rows,
        counts=dict(total=65, failed=0),
        selected=rows[7],
        outcome="falsified",
        available_utc="2025-01-01T00:00:00+00:00",
    )
    seal(folder, "outcome", result)
    seal(
        folder,
        "completion",
        dict(plan=token, result=digest(result), training=details["training_hash"]),
    )
    seal(
        folder,
        "provisional",
        dict(result_digest=digest(result), eligible_for_adaptive_retrieval=False),
    )
    files = prepare(folder)
    assert files == prepare(folder)
    a, b, c = [json.loads(file.read_bytes()) for file in files]
    assert [x["evaluations"] for x in (a, b, c)] == [12, 2, 7]
    for item in (a, b, c):
        assert not any(
            item[k]
            for k in (
                "execution_enabled",
                "promotion",
                "holdout_runs",
                "validation_runs",
                "inference",
            )
        )
        for arm in item["arms"]:
            assert arm["fingerprint"] == digest(arm["config"])
            assert arm["parent"] == digest(rows[7]["config"])
    original, variant = [arm["config"] for arm in b["arms"]]
    assert (
        original == rows[7]["config"]
        and variant["risk_config"]["stop_loss_atr_mult"] == 2.5
    )
    variant["risk_config"]["stop_loss_atr_mult"] = None
    assert variant == original
    assert all(
        arm["config"]["policy"]["stop"] == "atr" for arm in a["arms"] + c["arms"]
    )
    (folder / "outcome.json").write_text("{}")
    with pytest.raises((KeyError, ValueError)):
        prepare(folder)


def test_three_losses_and_stale(tmp_path):
    bars = setup() + [
        bar(61, 98, low=90),
        bar(62, 103, high=110),
        bar(63, 97, low=90),
        bar(64),
    ]
    state = run(bars)["state"]
    assert (
        state["halt"] == "cooldown" and state["losses"] == 3 and state["entries"] == 3
    )
    db = connect(tmp_path)
    a = Session.start(db, policy(), SPEC, replay_ms=T)
    for b in setup():
        a.record("bar", bar=b, received=b.ms + PERIOD)
    a.record("stale", bar=bar(61), received=bar(61).ms + PERIOD + 10001)
    assert a.s["halt"] == "NO_TRADE_UNVERIFIED_MARKET_EVIDENCE" and not a.s["entries"]
    db.close()


def test_dynamic_equity_budget_and_cost_inversion():
    config = policy(fixed_lots=None)
    smaller = plan(config, SPEC, 500, 50, 1, 100, 100.2, {}, balance=10000)
    assert smaller["lots"] == 0.01 and smaller["risk_budget"] == 2.5
    (trade,) = run(setup() + [bar(61, 100.3)])["trades"]
    assert trade["gross"] > 0 and trade["net"] < 0
    assert trade["investigation"] == "excessive_transaction_costs"


def test_annual_replay_does_not_expand_quote_limits():
    with pytest.raises(ValueError):
        Policy(version="ma20-60-v1", duration=315576000)
    with pytest.raises(ValueError):
        policy(concurrent=2)
    with pytest.raises(ValueError):
        policy(risk=1.1)
    assert policy(stress=True, risk=5, aggregate=5).risk == 5
    assert policy(duration=315576000, entries=56620).version == PROTECTED


def test_atr_and_spread_causality():
    base = setup()
    ordinary = run(base + [bar(61), bar(62)], stop="atr", distance=2.5)
    changed = run(base + [bar(61, low=80, high=125), bar(62)], stop="atr", distance=2.5)
    a, b = [r["trades"][0] for r in (ordinary, changed)]
    assert a["initial_stop"] == b["initial_stop"]
    assert a["planned"] == b["planned"]
    assert a["stop_distance"] == pytest.approx(2.5 * a["evidence"]["features"]["atr"])
    assert b["reason"] == "stop"
    assert run(base + [bar(61, spread=0.6)])["state"]["rejected"] == {
        "NO_TRADE_UNRELIABLE_QUOTE": 1
    }
    assert not run(base + [bar(61, spread=0.6)])["trades"]


def test_reverse_long_only_and_gap():
    bars = setup() + [bar(61, 98.5), bar(62, 99, 99)]
    (trade,) = run(bars, direction="long_only")["trades"]
    assert trade["reason"] == "reversal" and trade["exit_ms"] == T + 62 * PERIOD
    (trade,) = run(setup() + [bar(61), bar(64)])["trades"]
    assert trade["reason"] == "missing_bar"
    assert run(setup() + [bar(61), bar(64)])["state"]["warnings"]["bar_gap"] == 1
