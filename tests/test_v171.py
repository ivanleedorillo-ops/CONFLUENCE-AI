"""Offline tests. No terminal connection, no provider network and no production data."""

from datetime import datetime, UTC
from types import SimpleNamespace

import httpx
import pytest

from agents import training_study as study
from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.matched import digest, seal
from agents.providers.nvidia_nim import (
    NvidiaNimProvider,
    NvidiaNimConfig,
    ExternalGrantError,
)
from agents.training_plan import proposal
from engine.paper import events, feed, research
from engine.paper.risk import Policy, plan
from engine.paper.store import Session, connect
from engine.storage import ResearchStorage
from test_paper import SPEC, T, cross, q, opened, send, pol
from test_v161_directional_ablation import _make_synthetic_gold_df


@pytest.mark.parametrize(
    "balance,lots",
    [(100, 0), (500, 0), (1000, 0), (2000, 0), (5000, 0.01), (10000, 0.03), (0, 0)],
)
def test_draft_size(balance, lots):
    policy = Policy.entry_proposal()
    assert policy.balance == 10000
    args = (policy, SPEC, balance, balance * 0.01, 1, 100.0, 100.15, {"atr": 6.27})
    if lots:
        result = plan(*args)
        assert result["lots"] == lots and result["planned"] <= balance * 0.005
    else:
        with pytest.raises(ValueError, match="INSUFFICIENT"):
            plan(*args)


@pytest.mark.parametrize(
    "spec,atr,reason",
    [(None, 1, "UNVERIFIED"), (SPEC, 0, "INVALID"), (SPEC, -1, "INVALID")],
)
def test_fail_closed(spec, atr, reason):
    with pytest.raises(ValueError, match=reason):
        plan(Policy.entry_proposal(), spec, 10000, 100, 1, 100, 100.15, {"atr": atr})


def test_clock_and_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(feed.time, "time_ns", lambda: (T - 1) * 1000000)
    db = connect(tmp_path)
    session = Session.start(
        db, Policy(entries=0, risk=0), approval="APPROVE-OBSERVATION-4H"
    )
    for index, offset in enumerate([7201500, 7201500, 0, -11000]):
        received = T + index * 1000
        stamp = received + offset
        clock = feed.clock_evidence(stamp, received, index * 10**9, 123)
        assert clock["normalized_utc"] is None and clock["lead_ms"] == offset
        assert (
            clock["source_epoch_ms"] == stamp and clock["monotonic_ns"] == index * 10**9
        )
        session.record("mt5", q(stamp), received, context=dict(flags=[], clock=clock))
    session.record("disconnected")
    report = session.report()
    assert report["quarantined"] == 4 and report["accepted"] == 0
    assert report["samples"] == 4 and report["interval_ms"]["median"] == 1000
    assert "profit_factor" not in report and report["fills"] == 0
    assert session.s["halt"] == "disconnected"
    db.close()


def test_tick_history_is_bounded():
    from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter

    def get(symbol, start, count, mode):
        assert start.tzinfo == UTC and count == 256 and mode == 1
        return [dict(time=T // 1000, time_msc=T, bid=99, ask=100, flags=2)]

    data = feed.tick_history(
        MT5ReadOnlyAdapter(SimpleNamespace(copy_ticks_from=get, COPY_TICKS_ALL=1)),
        "XAUUSD",
        T,
    )
    assert data["status"] == "diagnostic_only" and data["rows"][0]["epoch_ms"] == T


def test_external_paths_require_worker_scope(monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "test_only")
    provider = NvidiaNimProvider(
        NvidiaNimConfig(enabled=True, allow_external_transmission=True)
    )

    def forbidden(*args, **kwargs):
        pytest.fail("Transport opened")

    monkeypatch.setattr(httpx.Client, "stream", forbidden)
    monkeypatch.setattr(httpx.Client, "get", forbidden)
    with pytest.raises(ExternalGrantError):
        provider._post_chat_completion(
            system_prompt=None, user_prompt="test", model=provider.config.model
        )
    assert not provider.test_connection(allow_external_transmission=True)["ok"]
    assert not provider.list_models(allow_external_transmission=True)["ok"]


def transcript(evidence):
    return [
        dict(
            role=role,
            evidence=evidence,
            summary="Synthetic observation",
            verdict="support",
            tokens=800,
        )
        for role in events.ROLES
    ]


@pytest.mark.parametrize(
    "category",
    [
        "approved_strategy_signal",
        "significant_regime_change",
        "closed_virtual_trade",
        "suspected_execution_defect",
        "hypothesis_review",
        "scheduled_checkpoint",
    ],
)
def test_scoped_event(tmp_path, category):
    db = connect(tmp_path)
    session = Session.start(db, pol(ai_required=True), SPEC, replay_ms=T - 1)
    event = events.Event(
        category=category,
        session=session.id,
        version=session.policy.version,
        evidence="fixture",
        time_ms=T,
        side=1,
        verified=True,
        facts={"atr": 2.0},
    )
    grant = events.MockGrant(event.fingerprint, T + 1000)
    mock = events.MockProvider(transcript(event.evidence))
    for bad in [
        None,
        events.MockGrant("bad", T + 1000),
        events.MockGrant(event.fingerprint, T),
        events.MockGrant(event.fingerprint, T + 1000, tokens=12001),
    ]:
        with pytest.raises(PermissionError):
            events.review_event(session, event, bad, mock, T)
    assert not mock.calls
    result = events.review_event(session, event, grant, mock, T)
    assert result.decision == (
        "PAPER_LONG_CANDIDATE"
        if category == events.SIGNAL
        else "REQUEST_RESEARCH_REVIEW"
    )
    assert mock.calls == 5 and not session.s["entries"]
    with pytest.raises(PermissionError):
        events.review_event(
            session,
            event,
            grant,
            events.MockProvider(transcript(event.evidence)),
            T + 1,
        )
    db.close()


def test_mock_signal_cannot_override_risk(tmp_path):
    db = connect(tmp_path)
    session = Session.start(db, pol(ai_required=True, risk=0), SPEC, replay_ms=T - 1)
    bars = cross()
    state = __import__("copy").deepcopy(session.s)
    from engine.paper.account import features

    assert features(state, bars, T) == 1
    evidence = f"m15:{T}"
    event = events.Event(
        category=events.SIGNAL,
        session=session.id,
        version=session.policy.version,
        evidence=evidence,
        time_ms=T,
        side=1,
        verified=True,
        facts={key: state["features"][key] for key in ("atr", "fast", "slow")},
    )
    mock = events.MockProvider(transcript(evidence))
    session.record(
        "tick",
        q(),
        T,
        bars,
        mock_cycle=(events.MockGrant(event.fingerprint, T + 1), mock),
    )
    assert mock.calls == 5 and not session.s["pending"] and not session.s["entries"]
    db.close()


@pytest.mark.parametrize(
    "variant",
    [
        "entry",
        "long_only",
        "short_only",
        "atr",
        "target",
        "time",
        "spread",
        "regime",
        "execution",
    ],
)
def test_candidate_proposals(tmp_path, monkeypatch, variant):
    session = opened(tmp_path, stop="atr", distance=2.5, balance=5000)
    send(session, T + 2, 90)
    session.record("shutdown")
    frame = _make_synthetic_gold_df(800)
    manifest = dict(
        source_dataset_sha256="a" * 64,
        training_partition=dict(end_utc="2024-02-25T00:00:00Z"),
    )
    monkeypatch.setattr(research, "partitions", lambda *_: (frame, None, manifest))
    storage = ResearchStorage(tmp_path)
    item = research.investigate(storage, session.id, 1, variant=variant)
    assert item["parent"] == session.policy.version and item["scope"] == "training_only"
    assert item["max_evaluations"] == 5 and not item["promotion"]
    assert Session(session.db, session.id).policy == session.policy
    with pytest.raises(PermissionError):
        research.investigate(storage, session.id, 1, "wrong", variant=variant)
    session.db.close()


def test_training_authorization_and_memory(tmp_path, monkeypatch):
    storage = ResearchStorage(tmp_path)
    frame = _make_synthetic_gold_df(600)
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
            )
        ),
    )
    monkeypatch.setattr(study, "training_data", lambda *_: (frame, details))
    plan = proposal(details)
    assert len(plan["grid"]) == 63
    with pytest.raises(PermissionError):
        study.execute(storage, None)
    token = digest(plan)
    folder = tmp_path / "experiments" / "training_plans"
    seal(folder, token, plan)
    result = study.execute(storage, token)
    assert result["counts"]["total"] in (64, 65)
    assert result["counts"]["completed"] == 63
    assert result["counts"]["failed"] == 0
    assert (folder / token / "provisional.json").is_file()
    assert all(abs(r["gross"] - r["costs"] - r["net"]) < 0.01 for r in result["rows"])
    assert not result["holdout_evaluated"] and not result["validation_evaluated"]
    with pytest.raises(FileExistsError):
        study.execute(storage, token)
    with pytest.raises(PermissionError):
        study.finalize(storage, token, None)
    from agents.study_evidence import packet, proposals
    from datetime import timedelta
    from math import ceil

    run = folder / token
    available = datetime.fromisoformat(result["available_utc"])
    with pytest.raises(PermissionError):
        packet(run, available - timedelta(seconds=1))
    now = ceil(available.timestamp() * 1000)
    evidence = packet(run, available)
    ref = evidence[events.ROLES[0]]["reference"]
    rows = transcript(ref)
    for response, summary in zip(
        rows,
        (
            "Retrospective training only. Current conditions unknown.",
            "Test an ATR stop against the fixed parent. Falsify if drawdown does not fall.",
            "Unstopped parent cannot claim percentage risk. Defer to the deterministic limit.",
            "Multiple comparisons increase overfit risk. Compare net with passive and check costs.",
            "Review only. No execution authorization.",
        ),
        strict=True,
    ):
        response["summary"] = summary
    mock = events.MockProvider.for_study(rows, run, available)
    assert len({packet["objective"] for packet in mock.study.values()}) == 5
    assert all(
        p["beaten_passive"] == sum(r["excess"] > 0 for r in result["rows"])
        for p in mock.study.values()
    )
    db = connect(tmp_path)
    session = Session.start(db, pol(), SPEC, replay_ms=now - 1)
    event = events.Event(
        category="hypothesis_review",
        session=session.id,
        version=session.policy.version,
        evidence=ref,
        time_ms=now,
        verified=True,
        facts={},
    )
    reply = events.review_event(
        session, event, events.MockGrant(event.fingerprint, now + 1), mock, now
    )
    assert reply.decision == "REQUEST_RESEARCH_REVIEW" and len(mock.consumed) == 5
    assert all(
        "validation" not in str(item) and "holdout" not in str(item)
        for item in mock.consumed
    )
    assert not session.s["entries"]
    db.close()
    if (
        result["selected"]
        and result["selected"]["config"]["risk_config"]["stop_loss_atr_mult"] is None
    ):
        sizing, exits = proposals(run)
        assert len(sizing["arms"]) == 12 and len(exits["arms"]) == 7
    proof = dict(
        dataset_sha256=details["sha256"],
        training_hash=details["training_hash"],
        authority="fixture",
        verified_utc=True,
        evidence_reference="synthetic",
        method="independent_event_match",
    )
    seal(folder / token, "clock_verification", proof)
    entry = study.finalize(storage, token, digest(proof))
    assert entry.evidence["historical_decision_available"] is False
    memory = AdaptiveResearchMemoryEngine(storage)
    assert (
        memory.retrieve_adaptive_findings(
            symbol="XAUUSD",
            timeframe="M15",
            exclude_after_evidence_utc=datetime(2025, 1, 1, tzinfo=UTC),
        )["eligible_count"]
        == 0
    )
    assert (
        memory.retrieve_adaptive_findings(symbol="XAUUSD", timeframe="M15")[
            "eligible_count"
        ]
        == 1
    )
    with pytest.raises(ValueError):
        study.finalize(storage, token, digest(proof))


def test_unverified_clock_never_enters_session_even_with_small_offset(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(feed.time, "time_ns", lambda: (T - 1) * 1000000)
    db = connect(tmp_path)
    session = Session.start(
        db, Policy(entries=0, risk=0), approval="APPROVE-OBSERVATION-4H"
    )
    assert not session.s["available"]
    session.record(
        "mt5", q(T), T, context={"clock": feed.clock_evidence(T, T, 10, 1), "flags": []}
    )
    assert session.s["quarantined"] == 1 and not session.s["last"]
    session.record("duration")
    db.close()


def test_grant_without_running_job_cannot_transmit(tmp_path, monkeypatch):
    from agents.budget_ledger import SharedBudgetLedger
    from agents.external_grants import ExternalGrantStore

    storage = ResearchStorage(tmp_path)
    grants = ExternalGrantStore(storage)
    ledger = SharedBudgetLedger(storage)
    grant = grants.issue_grant(
        job_id="case",
        config_fingerprint="a" * 64,
        provider="nvidia_nim",
        model=events.MODEL,
        dataset_id="synthetic",
        dataset_sha256="b" * 64,
        strategy="ma_crossover",
    )
    ledger.reserve_job_budget(
        job_id="case",
        source="background_worker",
        requests_needed=5,
        tokens_needed=12000,
    )
    grants.mark_started(grant.grant_id, job_id="case")
    provider = NvidiaNimProvider(
        NvidiaNimConfig(enabled=True, allow_external_transmission=True),
        grant_store=grants,
        grant_id=grant.grant_id,
        grant_job_id="case",
        grant_config_fingerprint="a" * 64,
        grant_dataset_sha256="b" * 64,
        budget_job_id="case",
        budget_source="background_worker",
        budget_ledger=ledger,
        storage=storage,
    )
    monkeypatch.setattr(
        httpx.Client, "stream", lambda *a, **kw: pytest.fail("HTTP dispatch")
    )
    with pytest.raises(ExternalGrantError, match="running job"):
        provider._post_chat_completion(
            system_prompt=None, user_prompt="fixture", model=events.MODEL
        )
    assert not ledger.snapshot()["in_flight_requests_count"]


def test_feed_failure_and_expiry(tmp_path, monkeypatch):
    from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter

    db = connect(tmp_path)
    session = Session.start(
        db, Policy(entries=0, risk=0), approval="APPROVE-OBSERVATION-4H"
    )
    fake = SimpleNamespace(
        initialize=lambda: True,
        shutdown=lambda: True,
        symbols_get=lambda: [SimpleNamespace(name="XAUUSD")],
    )
    monkeypatch.setattr(feed, "specifications", lambda *_: {})
    monkeypatch.setattr(feed, "now", lambda: session.s["freeze"] + 14400000)
    feed.observe(tmp_path, session, MT5ReadOnlyAdapter(fake))
    assert session.s["halt"] == "duration" and not session.s["entries"]
    session = Session.start(
        db, Policy(entries=0, risk=0), approval="APPROVE-OBSERVATION-4H"
    )
    monkeypatch.setattr(feed, "now", lambda: session.s["freeze"] + 1000)
    fake.terminal_info = lambda: SimpleNamespace(connected=False)
    result = feed.observe(tmp_path, session, MT5ReadOnlyAdapter(fake))
    assert not result["connected"] and session.s["halt"] == "disconnected"
    db.close()


def test_warmup_and_gap_reset(tmp_path):
    from engine.paper.account import features

    db = connect(tmp_path)
    session = Session.start(db, pol(), SPEC, replay_ms=T - 1)
    bars = cross()
    assert features(session.s, bars[:50], T) == 0
    assert not session.s["features"]["ready"]
    assert features(session.s, bars[50:60], T) == 0
    assert session.s["features"]["ready"]
    assert features(session.s, bars[60:], T) == 1
    next_bar = dict(bars[-1], ms=bars[-1]["ms"] + 1800000)
    assert features(session.s, [next_bar], T + 1800000) == 0
    assert not session.s["features"]["ready"]
    db.close()


def test_unregistered_training_grid_rejected_before_execution(tmp_path, monkeypatch):
    details = dict(task="XAUUSD_M15", locked=True)
    plan = proposal(details)
    plan["grid"][0]["risk_config"]["fixed_lots"] = 0.03
    token = digest(plan)
    folder = tmp_path / "experiments" / "training_plans"
    seal(folder, token, plan)
    monkeypatch.setattr(study, "training_data", lambda *_: (None, details))
    monkeypatch.setattr(study, "score", lambda *_: pytest.fail("Unexpected simulation"))
    with pytest.raises(PermissionError):
        study.execute(ResearchStorage(tmp_path), token)
    assert not (folder / token).exists()


def test_cost_accounting_and_qualification(tmp_path, monkeypatch):

    def mock_run(self, frame, config):
        count = 1 if config.strategy_name == "buy_and_hold" else 29
        if config.strategy_name == "breakout":
            count = 30
        metrics = SimpleNamespace(
            total_spread_cost_usd=1,
            total_slippage_cost_usd=1,
            total_commission_usd=1,
            net_profit=10,
            final_equity=10010,
            initial_equity=10000,
            max_drawdown_pct=20,
            trade_count=count,
            win_rate_pct=50,
            profit_factor=1,
            sharpe_ratio=None,
            sortino_ratio=None,
            exposure_pct=10,
        )
        trade = SimpleNamespace(
            gross_pnl_usd=13,
            net_pnl_usd=10,
            bars_held=1,
            direction="long",
            exit_reason="signal",
        )
        return SimpleNamespace(
            metrics=metrics,
            trades=[trade],
            risk_halted=False,
            period_start_utc="2024-01-01T00:00:00Z",
            period_end_utc="2024-01-02T00:00:00Z",
        )

    monkeypatch.setattr(study.DeterministicBacktester, "run", mock_run)
    monkeypatch.setattr(
        study, "run_cost_sensitivity", lambda *a, **kw: pytest.fail("Unexpected stress")
    )
    details = dict(protocol="chronological_pre_exposure_60_20_20", sha256="a" * 64)
    data = study.score(None, ResearchStorage(tmp_path), details, "synthetic")
    assert data["counts"]["total"] == 64 and data["counts"]["qualifying"] == 0
    assert data["outcome"] == "inconclusive" and data["selected"] is None
    assert data["classifications"] == {
        "insufficient_sample": 42,
        "excessive_drawdown": 21,
    }
