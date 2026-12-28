"""Offline five-agent event review. All inputs are synthetic or verified replay evidence."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Literal

from pydantic import Field

from .account import Review
from .risk import Frozen

ROLES = (
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
)
MODEL = "qwen/qwen4-35b-a3b"
SIGNAL = "approved_strategy_signal"


class Event(Frozen):
    category: Literal[
        "approved_strategy_signal",
        "significant_regime_change",
        "closed_virtual_trade",
        "suspected_execution_defect",
        "hypothesis_review",
        "scheduled_checkpoint",
    ]
    session: str = Field(min_length=1, max_length=80)
    version: Literal["ma20-60-v1"]
    evidence: str = Field(min_length=1, max_length=128)
    time_ms: int = Field(gt=0)
    side: Literal[-1, 0, 1] = 0
    verified: bool
    facts: dict[str, float] = Field(max_length=16)

    @property
    def fingerprint(self):
        data = self.model_dump()
        return sha256(
            json.dumps(data, sort_keys=True, allow_nan=False).encode()
        ).hexdigest()


class Response(Frozen):
    role: str
    evidence: str
    summary: str = Field(min_length=1, max_length=400)
    verdict: Literal["support", "veto", "review"]
    tokens: int = Field(gt=0, le=2400)


@dataclass(frozen=True)
class MockGrant:
    event_hash: str
    expires_ms: int
    model: str = MODEL
    thinking: bool = False
    requests: int = 5
    tokens: int = 12000
    retries: int = 0


class MockProvider:
    """Only a fixed transcript is available. No HTTP or credential handling."""

    def __init__(self, rows, study=None):
        self.rows = tuple(rows)
        self.calls = 0
        self.study = study
        self.consumed = []

    def respond(self, role, event, previous):
        if self.study is not None:
            evidence = self.study[role]
            if (
                evidence["role"] != role
                or evidence["reference"] != event.evidence
                or evidence["scope"] != "retrospective_training_only"
                or not evidence["provisional"]
                or event.category == SIGNAL
            ):
                raise PermissionError(
                    "Study evidence is restricted to retrospective review"
                )
            self.consumed.append(evidence)
        self.calls += 1
        return Response.model_validate(self.rows[self.calls - 1])

    @classmethod
    def for_study(cls, rows, folder, as_of):
        from agents.study_evidence import packet

        return cls(rows, study=packet(folder, as_of))


def review_event(session, event, grant, provider, now_ms):
    """Claim one replay event atomically. A failed or interrupted attempt consumes the claim."""
    if (
        session.s["source"] != "replay"
        or session.id != event.session
        or session.s["halt"]
        or session.policy.version != event.version
        or not event.verified
        or event.time_ms <= session.s["freeze"]
        or event.time_ms > now_ms
        or type(provider) is not MockProvider
        or type(grant) is not MockGrant
        or grant != MockGrant(event.fingerprint, grant.expires_ms)
        or now_ms >= grant.expires_ms
        or (event.category == SIGNAL and event.side == 0)
    ):
        raise PermissionError("Unverified event or invalid offline scope")
    if len(provider.rows) != len(ROLES) or provider.calls:
        raise ValueError("Expected a fresh five-response transcript")
    if provider.study is not None:
        from datetime import datetime

        available = datetime.fromisoformat(provider.study[ROLES[0]]["available_utc"])
        if event.time_ms < available.timestamp() * 1000 or event.category == SIGNAL:
            raise PermissionError("Retrospective study cannot authorize a signal")
    db = session.db
    with db:
        db.execute("begin immediate")
        previous = db.execute(
            "select max(at_ms) from event_reviews where session=?", (session.id,)
        ).fetchone()[0]
        if previous is not None and now_ms - previous < session.policy.interval * 1000:
            raise PermissionError("Event interval")
        claim = db.execute(
            "insert or ignore into event_reviews values(?,?,?,?,?)",
            (session.id, event.category, event.evidence, now_ms, None),
        )
        if not claim.rowcount:
            raise PermissionError("Duplicate event")
    responses = []
    for role in ROLES:
        response = provider.respond(role, event, tuple(responses))
        if response.role != role or response.evidence != event.evidence:
            raise ValueError("Unrecognized role or evidence")
        responses.append(response)
    support = all(r.verdict == "support" for r in responses)
    decision = "REQUEST_RESEARCH_REVIEW"
    if event.category == SIGNAL:
        decision = "NO_TRADE"
        if support:
            decision = (
                "PAPER_LONG_CANDIDATE" if event.side == 1 else "PAPER_SHORT_CANDIDATE"
            )
    result = Review(
        decision=decision, evidence=event.evidence, summary=responses[-1].summary
    )
    body = dict(
        event=event.model_dump(),
        grant=asdict(grant),
        responses=[r.model_dump() for r in responses],
        decision=result.model_dump(),
        mock_tokens=sum(r.tokens for r in responses),
        external_requests=0,
    )
    with db:
        db.execute(
            "update event_reviews set body=? where session=? and category=? and evidence=?",
            (json.dumps(body), session.id, event.category, event.evidence),
        )
    return result


def review_signal(session, quote, bars, grant, provider):
    """Apply the mock cycle only on a fresh deterministic crossover in a replay session."""
    from copy import deepcopy
    from .account import features

    state = deepcopy(session.s)
    side = features(state, bars, quote.ms)
    if (
        not side
        or not session.policy.ai_required
        or state["halt"]
        or session.s["source"] != "replay"
    ):
        return None
    if (
        quote.ask <= quote.bid
        or quote.ask - quote.bid > session.policy.max_spread
        or (
            state["last"]
            and not 0 < quote.ms - state["last"]["ms"] <= session.policy.max_age * 1000
        )
    ):
        return None
    event = Event(
        category=SIGNAL,
        session=session.id,
        version=session.policy.version,
        evidence=f"m15:{state['last_bar']}",
        time_ms=quote.ms,
        side=side,
        verified=True,
        facts={key: state["features"][key] for key in ("atr", "fast", "slow")},
    )
    return review_event(session, event, grant, provider, quote.ms)
