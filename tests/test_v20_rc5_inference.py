import json
from dataclasses import replace
from threading import Event

import httpx
import pytest

from agents.budget_ledger import BudgetLimitExceededError
from agents.providers.bounded_transport import MINIMAL, RESEARCH, estimate_input
from agents.providers.nvidia_nim import NimRequestDiagnosticsError
from agents.research_workflow import run_scoped_six_request_research_workflow
from engine.storage import ResearchStorage
from test_v20_rc4_live_ai_activation import (
    _make_synthetic_ohlcv,
    _setup_scoped_v2_harness,
)

MODEL = "qwen/qwen4-35b-a3b"
from agents.minimal_inference import (
    SYSTEM,
    USER,
    verify_minimal,
    validate_minimal,
    minimal_body,
)

USAGE = dict(prompt_tokens=80, completion_tokens=10, total_tokens=90)


@pytest.fixture(autouse=True)
def mock_credentials(monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "offline-fixture-only")


def request(provider):
    return provider._post_chat_completion(
        system_prompt=SYSTEM, user_prompt=USER, model=MODEL, max_tokens=64
    )


def event(obj):
    return ("data: " + json.dumps(obj) + "\n\n").encode()


START = event({"choices": [{"delta": {"content": '{"status":"READY",'}}]})
END = event(
    {"choices": [{"delta": {"content": '"value":7}'}, "finish_reason": "stop"}]}
)
USAGE_EVENT = event({"choices": [], "usage": USAGE})
DONE = b"data: [DONE]\n\n"


class Chunks(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


@pytest.mark.parametrize("delayed", [False, True])
def test_minimal_success(tmp_path, monkeypatch, delayed):
    import agents.providers.bounded_transport as transport

    clock = [0.0]
    monkeypatch.setattr(
        transport, "time", type("Clock", (), {"monotonic": lambda: clock[0]})
    )

    def handler(req):
        assert req.extensions["timeout"] == dict(connect=10, read=60, write=10, pool=5)
        body = json.loads(req.content)
        assert body == minimal_body()
        assert body["stream"] is False and body["max_tokens"] == 64
        if delayed:
            clock[0] += 49
        return httpx.Response(
            200,
            json=dict(
                model=MODEL,
                usage=USAGE,
                choices=[
                    dict(
                        finish_reason="stop",
                        message={"content": '{"status":"READY","value":7}'},
                    )
                ],
            ),
        )

    _, gs, ledger, _, provider, grant, *_ = _setup_scoped_v2_harness(
        tmp_path,
        handler,
        max_tokens=512,
        max_inference=1,
        max_total_http=2,
        ttl_seconds=180,
    )
    provider.config.request_profile = MINIMAL
    result = verify_minimal(provider)
    rec = provider.usage_log[0]
    assert result["response"] == {"status": "READY", "value": 7}
    assert gs.get_grant(grant.grant_id).status == "consumed_completed"
    assert rec.reserved_tokens == estimate_input(SYSTEM, USER) + 64 <= 512
    assert rec.transport["first_byte_ms"] == clock[0] * 1000
    assert ledger.snapshot()["accounting"]["confirmed_tokens"] == 90
    assert gs.get_grant(grant.grant_id).consumed_tokens == 90


@pytest.mark.parametrize(
    "case",
    [
        "complete",
        "progress",
        "idle",
        "interrupted",
        "invalid_sse",
        "invalid_json",
        "missing_done",
        "missing_usage",
        "large",
        "expiry",
        "deadline",
        "cancel",
        "output",
        "tool",
        "campaign",
    ],
)
def test_bounded_sse(tmp_path, monkeypatch, case):
    import agents.providers.bounded_transport as transport

    clock = [0.0]
    monkeypatch.setattr(
        transport, "time", type("Clock", (), {"monotonic": lambda: clock[0]})
    )
    cancel = Event()
    calls = []

    def chunks():
        yield START[:5]
        yield START[5:]
        if case == "progress":
            clock[0] += 45
        if case == "idle":
            clock[0] += 61
        if case == "interrupted":
            raise httpx.ReadError("closed")
        if case == "invalid_sse":
            yield b"broken\n"
        if case == "invalid_json":
            yield b"data: {\n\n"
        if case == "large":
            yield b"x" * 9000
        if case == "expiry":
            clock[0] += 65
        if case == "deadline":
            clock[0] += 91
        if case == "campaign":
            clock[0] += 5
        if case == "cancel":
            cancel.set()
        if case == "tool":
            yield event({"choices": [{"delta": {"tool_calls": [{}]}}]})
        if case == "output":
            yield event({"choices": [{"delta": {"content": "x" * 300}}]})
        yield END
        if case == "progress":
            clock[0] += 35
        if case != "missing_usage":
            yield USAGE_EVENT
        if case != "missing_done":
            yield DONE

    def handler(req):
        calls.append(req)
        assert json.loads(req.content)["stream"]
        return httpx.Response(200, stream=Chunks(chunks()))

    _, gs, ledger, _, provider, grant, *_ = _setup_scoped_v2_harness(
        tmp_path,
        handler,
        max_tokens=512,
        max_inference=1,
        max_total_http=2,
        ttl_seconds=60 if case == "expiry" else 180,
    )
    provider.config.stream = True
    provider.config.request_profile = MINIMAL
    provider.config.cancel_event = cancel
    if case == "campaign":
        provider.config.campaign_deadline_monotonic = 4
    if case in ("complete", "progress"):
        data, rec = request(provider)
        assert json.loads(data)["value"] == 7
        assert rec.transport["states"][-4:] == [
            "FIRST_BYTE_RECEIVED",
            "PARTIAL_CONTENT_RECEIVED",
            "RESPONSE_COMPLETED",
            "USAGE_CONFIRMED",
        ]
        assert rec.total_tokens == 90
    else:
        with pytest.raises(NimRequestDiagnosticsError):
            request(provider)
        assert gs.get_grant(grant.grant_id).status == "revoked"
        record = ledger.snapshot()["unresolved_requests"][0]
        assert record["reserved_tokens"] > 0
        assert "PARTIAL_CONTENT_RECEIVED" in record["transport"]["states"]
        assert "READY" not in json.dumps(record)
        assert ledger.snapshot()["accounting"]["confirmed_tokens"] == 0
    assert len(calls) == 1


@pytest.mark.parametrize(
    "exc",
    [httpx.ReadTimeout, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.WriteTimeout],
)
def test_failure_after_dispatch(tmp_path, exc):
    def fail(req):
        raise exc("timeout")

    _, gs, ledger, _, provider, grant, *_ = _setup_scoped_v2_harness(tmp_path, fail)
    with pytest.raises(NimRequestDiagnosticsError):
        request(provider)
    assert gs.get_grant(grant.grant_id).status == "revoked"
    record = ledger.snapshot()["unresolved_requests"][0]
    assert record["reserved_tokens"] > 0
    assert ledger.reconcile_external_request(
        request_id=record["request_id"], confirmed_tokens=0, succeeded=False
    )["retained_unresolved"]


def test_duplicate_dispatch_and_role_limit(tmp_path):
    _, _, ledger, _, provider, grant, *_ = _setup_scoped_v2_harness(
        tmp_path, lambda r: httpx.Response(200)
    )
    args = dict(
        job_id=grant.authorized_job_id,
        source="background_worker",
        reserved_tokens=1700,
        model=MODEL,
        agent_role="market_analyst",
    )
    ledger.begin_external_request(request_id="r1", **args)
    ledger.mark_request_dispatched(request_id="r1")
    with pytest.raises(BudgetLimitExceededError, match="Duplicate"):
        ledger.mark_request_dispatched(request_id="r1")
    ledger.mark_request_unresolved(request_id="r1", reason="timeout")
    with pytest.raises(BudgetLimitExceededError, match="Role"):
        ledger.begin_external_request(request_id="r2", **args)


def test_invalid_proposal_no_backtest(tmp_path):
    result = run_scoped_six_request_research_workflow(
        sandbox_storage=ResearchStorage(tmp_path),
        synthetic_df=_make_synthetic_ohlcv(),
        proposal_override={"code": "unsafe"},
    )
    assert not result["succeeded"]
    assert result["messages_count"] == 1
    assert result["failed_stage"] == "strategy_researcher"
    assert result["grant_final_state"]["status"] == "revoked"
    assert not list(tmp_path.rglob("*frozen_manifest*"))
    assert result["closed_grant_reuse_blocked"]


def test_invalid_profiles():
    with pytest.raises(ValueError):
        replace(RESEARCH, read_idle=0)
    with pytest.raises(ValueError):
        replace(RESEARCH, absolute=121)
    assert estimate_input("é", "中") == 133


@pytest.mark.parametrize(
    "text",
    [
        '{"status":"READY","value":7.0}',
        '{"status":"READY","value":7,"value":7}',
        '{"status":"READY","value":7,"extra":1}',
        '{"status":"FAILED","value":7}',
    ],
)
def test_minimal_schema(text):
    with pytest.raises(ValueError):
        validate_minimal(text)


def test_async_absolute_deadline(monkeypatch):
    import asyncio
    from datetime import datetime, timedelta, timezone
    from agents.providers.bounded_transport import BoundedResponse, Incomplete

    client = httpx.AsyncClient

    async def slow(req):
        await asyncio.sleep(1)
        return httpx.Response(200)

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(slow), **kwargs),
    )
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=180)).isoformat()
    bound = BoundedResponse(
        replace(
            MINIMAL, connect=0.01, pool=0.01, write=0.01, read_idle=0.01, absolute=0.02
        ),
        expiry,
        None,
        None,
        None,
        False,
        64,
    )
    with pytest.raises(Incomplete, match="absolute_deadline"):
        bound.receive(None, "https://example.invalid", {}, {})


def test_partial_response_halts_cycle(tmp_path):
    calls = []

    def handler(req):
        calls.append(req.method)
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        return httpx.Response(200, stream=Chunks([START]))

    result = run_scoped_six_request_research_workflow(
        sandbox_storage=ResearchStorage(tmp_path),
        synthetic_df=_make_synthetic_ohlcv(),
        mock_handler=handler,
        mock_streaming=True,
    )
    assert calls == ["GET", "POST"]
    assert result["failed_stage"] == "market_analyst"
    assert result["messages_count"] == 0
    assert result["grant_final_state"]["status"] == "revoked"
    assert result["ledger_category_accounting"]["unresolved_inference_requests"] == 1


def test_evidence_bound_and_critical_constraints():
    from agents.research_context import compact_prompt, CONSTRAINTS

    with pytest.raises(ValueError, match="role budget"):
        compact_prompt("market_analyst", "system", {"context": "x" * 2500}, output=600)
    body = json.loads(
        compact_prompt("market_analyst", "system", {"context": "synthetic"}, output=600)
    )
    assert body["constraints"] == CONSTRAINTS
    with pytest.raises(ValueError, match="Unsafe"):
        compact_prompt(
            "market_analyst", "system", {"account_login": "private"}, output=600
        )


def test_scoped_late_usage_retains_original(tmp_path):
    def fail(req):
        raise httpx.ReadTimeout("timeout")

    _, gs, ledger, _, provider, grant, *_ = _setup_scoped_v2_harness(tmp_path, fail)
    with pytest.raises(NimRequestDiagnosticsError):
        request(provider)
    original = ledger.snapshot()["unresolved_requests"][0]
    args = dict(
        request_id=original["request_id"],
        confirmed_tokens=90,
        http_status=200,
        job_id=grant.authorized_job_id,
        grant_id=grant.grant_id,
    )
    assert ledger.reconcile_external_request(**args)["retained_unresolved"]
    assert ledger.reconcile_external_request(**args, input_tokens=80, output_tokens=10)[
        "reconciled"
    ]
    assert (
        ledger.snapshot()["late_reconciliations"][0]["original_unresolved_record"]
        == original
    )
    assert gs.get_grant(grant.grant_id).status == "revoked"


def test_five_agent_communication(tmp_path):
    result = run_scoped_six_request_research_workflow(
        sandbox_storage=ResearchStorage(tmp_path), synthetic_df=_make_synthetic_ohlcv()
    )
    assert result["succeeded"] and result["messages_count"] == 5
    assert result["mock_http_calls_observed"] == 6
    assert result["grant_final_state"]["consumed_tokens"] == 3800
    assert result["closed_grant_reuse_blocked"]
    assert all(
        x["states"][-1] == "STRUCTURED_RESPONSE_VALIDATED" for x in result["transport"]
    )
    assert (
        sum(x["input_estimate"] + x["output_cap"] for x in result["transport"]) <= 12000
    )
    assert result["frozen_manifest_sha256"] and result["isolated_memory_proposal"]
