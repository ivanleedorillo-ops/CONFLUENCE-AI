"""V1.4.3C Phase A Offline Regression Tests — Execution Hygiene & Unresolved Accounting.

STRICTLY OFFLINE — uses isolated pytest tmp_path roots and mocked transports only.
Never mutates production E:\\CONFLUENCE-DATA records or production unresolved spend.
"""

from __future__ import annotations

import hashlib
import json
import socket
import ssl
from pathlib import Path
from typing import Any

import httpx
import pytest

from agents.budget_ledger import SharedBudgetLedger
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    NvidiaNimConfig,
    NvidiaNimProvider,
    classify_transport_failure_type,
)
from agents.research_registry import ResearchRegistryStore
from agents.roles import ResearchCoordinatorAgent
from agents.worker import BackgroundResearchWorker
from backtesting.simulator import DeterministicBacktester
from engine.cli import main as cli_main
from engine.storage import ResearchStorage
from tests.test_v143a_analytical_hygiene import _clean_five_agent_payloads, _make_synthetic_eurusd_df


def _save_fixture(tmp_path: Path) -> Path:
    df = _make_synthetic_eurusd_df(240)
    ds_path = tmp_path / "market_data" / "processed" / "XAUUSD_H1_v143c.parquet"
    ds_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(ds_path, index=False)
    return ds_path


def test_post_dispatch_timeout_terminates_immediately_without_fallback_or_backtest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Agent 3 hits a post-dispatch TCP timeout under a single-job grant:
      - Grant is revoked immediately.
      - Cycle terminates immediately (NO deterministic fallback, NO backtesting, NO Agent 4/5 dispatch).
      - Exact confirmed vs dispatched vs unresolved request accounting is persisted.
      - Partial failure report & agent_completion_details are persisted cleanly.
      - Zero registry records or follow-up proposals are created.
    """
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v143c-test-key-001")
    monkeypatch.setenv("NVIDIA_NIM_ENABLED", "true")
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture(tmp_path)

    worker = BackgroundResearchWorker(storage)
    worker.control("enable", max_experiments_per_session=5)

    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        initial_equity=10000.0,
        fixed_lots=0.02,
        evaluation_mode="research_60_20_20",
    )
    grant = worker.issue_single_job_external_grant(job.job_id, ttl_seconds=600)

    payloads = _clean_five_agent_payloads()
    # Adjust Strategy Researcher mock for ma_crossover 20/60
    payloads[1]["strategy_name"] = "ma_crossover"
    payloads[1]["parameters"] = {"fast_window": 20, "slow_window": 60, "allow_short": True}

    calls = {"count": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 3:
            raise httpx.ConnectTimeout(
                "[WinError 10060] A connection attempt failed because the connected party did not properly respond"
            )
        p = payloads[calls["count"] - 1]
        return httpx.Response(
            200,
            json={
                "id": f"chatcmpl-v143c-{calls['count']}",
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(p)}}],
                "usage": {"prompt_tokens": 600, "completion_tokens": 200, "total_tokens": 800},
            },
        )

    backtest_invoked = {"called": False}
    orig_bt_run = DeterministicBacktester.run

    def _spy_bt_run(self: Any, *args: Any, **kwargs: Any) -> Any:
        backtest_invoked["called"] = True
        return orig_bt_run(self, *args, **kwargs)

    monkeypatch.setattr(DeterministicBacktester, "run", _spy_bt_run)

    cfg = NvidiaNimConfig.from_env(
        allow_external_transmission=True,
        model_override="qwen/qwen4-35b-a3b",
        max_requests_per_cycle=5,
        token_budget_per_cycle=12000,
    )
    cfg.enabled = True
    cfg.max_retries = 1
    cfg.min_request_interval_seconds = 0.0
    client = httpx.Client(transport=httpx.MockTransport(_handler))
    provider = NvidiaNimProvider(config=cfg, storage=storage, http_client=client)
    try:
        res = worker.process_one(nim_provider=provider, authorized_grant_id=grant.grant_id)
    finally:
        client.close()

    assert res["processed"] is True
    assert res["status"] == "failed"
    assert calls["count"] == 3  # Agents 4 & 5 NEVER dispatched!
    assert backtest_invoked["called"] is False  # Backtesting NEVER ran after revocation!

    # Verify grant revoked and non-reusable
    g_after = worker.grant_store.get_grant(grant.grant_id)
    assert g_after is not None
    assert g_after.status == "revoked"
    assert g_after.consumed_requests == 2
    assert g_after.consumed_tokens == 1600

    # Verify exact request accounting breakdown
    req_acct = res["request_accounting"]
    assert req_acct["requests_attempted"] == 3
    assert req_acct["requests_dispatched"] == 3
    assert req_acct["requests_confirmed_provider_response"] == 2
    assert req_acct["requests_with_authoritative_tokens"] == 2
    assert req_acct["requests_unresolved"] == 1
    assert req_acct["requests_rejected_before_dispatch"] == 0
    assert req_acct["requests_never_attempted"] == 2
    assert req_acct["confirmed_tokens"] == 1600

    # Verify job record has accurate completed_agents, agent_completion_details, and partial failure report
    j_after = next(j for j in worker.load_queue() if j.job_id == job.job_id)
    assert j_after.status == "failed"
    assert j_after.completed_agents == ["market_analyst", "strategy_researcher"]
    assert j_after.agent_completion_details == {
        "market_analyst": "genuine_nvidia",
        "strategy_researcher": "genuine_nvidia",
        "risk_analyst": "interrupted",
        "backtest_reviewer": "not_attempted",
        "research_coordinator": "not_attempted",
    }
    assert j_after.partial_evidence is not None
    assert j_after.partial_evidence["confirmed_requests_before_failure"] == 2
    partial_path = Path(j_after.partial_evidence["partial_report_path"])
    assert partial_path.is_file()
    p_doc = json.loads(partial_path.read_text(encoding="utf-8"))
    assert p_doc["incomplete_failed_cycle"] is True
    assert p_doc["approved_or_validated_strategy"] is False
    assert len(p_doc["messages"]) == 2
    assert p_doc["messages"][0]["prompt_tokens"] == 600
    assert p_doc["messages"][0]["completion_tokens"] == 200
    assert p_doc["diagnostics"]["transport_failure_type"] == "tcp_connection_failure"
    assert p_doc["diagnostics"]["terminated_immediately_after_revocation"] is True

    # Verify unresolved reservation preserved in ledger & zero registry/proposal promotion
    snap = worker.budget_ledger.snapshot()
    assert snap["unresolved_requests_count"] == 1
    assert snap["accounting"]["confirmed_requests"] == 2
    assert snap["accounting"]["confirmed_tokens"] == 1600
    reg = ResearchRegistryStore(storage)
    assert reg.load_records() == []
    assert reg.load_proposals() == []

    # Verify memory contains ONLY the 2 completed genuine agents (NO Agent 3 fallback & NO backtest outcome!)
    mem = ResearchMemoryStore(storage)
    assert [e.category for e in mem.read_all()] == ["hypothesis", "strategy_spec"]


def test_transport_failure_taxonomy_and_legitimate_non_grant_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify all 6 transport failure classifications AND confirm non-grant runs still permit honest fallback."""
    assert classify_transport_failure_type(socket.gaierror(11003, "getaddrinfo failed")) == "dns_failure"
    assert classify_transport_failure_type(httpx.ConnectTimeout("WinError 10060")) == "tcp_connection_failure"
    assert classify_transport_failure_type(ssl.SSLError("certificate verify failed")) == "tls_failure"
    assert classify_transport_failure_type(httpx.WriteTimeout("write timed out")) == "request_transmission_failure"
    assert classify_transport_failure_type(httpx.ReadTimeout("read timed out"), mid_stream=False) == "response_timeout"
    assert classify_transport_failure_type(httpx.ReadTimeout("stream stall"), mid_stream=True) == "interrupted_response_streaming"
    assert classify_transport_failure_type(httpx.RemoteProtocolError("peer closed")) == "interrupted_response_streaming"

    # Non-grant run (e.g., manual Experimentation Lab without single-job background grant) still allows honest fallback
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v143c-fallback-002")
    monkeypatch.setenv("NVIDIA_NIM_ENABLED", "true")
    storage = ResearchStorage(tmp_path)
    df = _make_synthetic_eurusd_df(200)
    ds_path = _save_fixture(tmp_path)

    def _timeout_all(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated lab read timeout")

    cfg = NvidiaNimConfig.from_env(allow_external_transmission=True, max_requests_per_cycle=5, token_budget_per_cycle=12000)
    cfg.enabled = True
    cfg.max_retries = 1
    cfg.min_request_interval_seconds = 0.0
    client = httpx.Client(transport=httpx.MockTransport(_timeout_all))
    provider = NvidiaNimProvider(config=cfg, storage=storage, http_client=client)
    coord = ResearchCoordinatorAgent(memory=ResearchMemoryStore(storage), nim_provider=provider)
    try:
        out = coord.run_cycle(
            df,
            symbol="XAUUSD",
            timeframe="H1",
            dataset_ref=str(ds_path),
            experiment_id="lab-fallback-preserved",
            requested_provider="nvidia_nim",
            evaluation_mode="research_60_20_20",
        )
    finally:
        client.close()

    assert out["cycle_status"] == "completed_degraded"
    assert out["agent_execution_summary"]["deterministic_fallback_count"] == 5


def test_generic_exception_persists_partial_report_and_completion_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture(tmp_path)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", max_experiments_per_session=5)

    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
        evaluation_mode="research_60_20_20",
    )

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Simulated deterministic backtest failure")

    monkeypatch.setattr(DeterministicBacktester, "run", _boom)
    res = worker.process_one()
    assert res["status"] == "failed"
    j_after = next(j for j in worker.load_queue() if j.job_id == job.job_id)
    assert j_after.completed_agents == ["market_analyst", "strategy_researcher", "risk_analyst"]
    assert j_after.agent_completion_details["market_analyst"] == "local_deterministic"
    assert j_after.agent_completion_details["risk_analyst"] == "local_deterministic"
    assert j_after.agent_completion_details["backtest_reviewer"] == "not_attempted"
    assert Path(j_after.partial_evidence["partial_report_path"]).is_file()
    assert ResearchRegistryStore(storage).load_records() == []


def test_idempotent_administrative_unresolved_resolution_and_failed_cycle_memory_overlay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = ResearchStorage(tmp_path)
    ledger = SharedBudgetLedger(storage)
    ledger.begin_external_request(
        request_id="req-unres-test01",
        job_id="job-unres-01",
        source="background_worker",
        reserved_tokens=4162,
        model="qwen/qwen4-35b-a3b",
        grant_id="grant-unres-01",
    )
    ledger.mark_request_unresolved(request_id="req-unres-test01", reason="timeout:tcp_connection_failure:http_request")
    day_utc = ledger.snapshot()["accounting"]["date_utc"]

    # 1. Refused without explicit --confirm-operator-writeoff flag
    rc_no = cli_main(
        [
            "--data-root", str(tmp_path),
            "worker-resolve-unresolved",
            "--request-id", "req-unres-test01",
            "--job-id", "job-unres-01",
            "--grant-id", "grant-unres-01",
            "--day-utc", day_utc,
            "--reason", "TCP connect timeout before HTTP response",
            "--evidence", "WinError 10060 at 42.11s in telemetry log",
            "--operator", "operator-admin",
        ]
    )
    assert rc_no == 1
    capsys.readouterr()

    # 2. Rejected on wrong job_id
    with pytest.raises(ValueError, match="Job ID mismatch"):
        ledger.resolve_unresolved_request_administratively(
            request_id="req-unres-test01",
            job_id="job-wrong",
            grant_id="grant-unres-01",
            day_utc=day_utc,
            resolution_reason="TCP connect timeout before HTTP response",
            supporting_evidence="WinError 10060 at 42.11s",
            operator_authorization="operator-admin",
            confirm_operator_writeoff=True,
        )

    # 3. Succeeds with explicit flag and records full before/after accounting
    rc_ok = cli_main(
        [
            "--data-root", str(tmp_path),
            "worker-resolve-unresolved",
            "--request-id", "req-unres-test01",
            "--job-id", "job-unres-01",
            "--grant-id", "grant-unres-01",
            "--day-utc", day_utc,
            "--reason", "Operator write-off after confirmed WinError 10060 connect timeout",
            "--evidence", "WinError 10060 at 42.11s with zero HTTP response received",
            "--operator", "operator-admin",
            "--confirm-operator-writeoff",
        ]
    )
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["ok"] is True
    assert out_ok["idempotent_replay"] is False
    res_rec = out_ok["resolution"]
    assert res_rec["resolution_type"] == "operator_administrative_writeoff"
    assert res_rec["authoritative_provider_confirmation"] is False
    assert res_rec["previous_accounting"]["unresolved_tokens"] == 4162
    assert res_rec["resulting_accounting"]["unresolved_tokens"] == 0
    assert res_rec["resulting_accounting"]["available_tokens"] == (
        res_rec["previous_accounting"]["available_tokens"] + 4162
    )

    # 4. Idempotent replay does NOT double-release tokens
    replay = ledger.resolve_unresolved_request_administratively(
        request_id="req-unres-test01",
        job_id="job-unres-01",
        grant_id="grant-unres-01",
        day_utc=day_utc,
        resolution_reason="Duplicate call",
        supporting_evidence="Duplicate call evidence",
        operator_authorization="operator-admin",
        confirm_operator_writeoff=True,
    )
    assert replay["idempotent_replay"] is True
    assert ledger.snapshot()["accounting"]["released_unused_tokens"] == 4162

    # 5. Incomplete failed-cycle memory overlay preserves memory_log.jsonl byte-for-byte & blocks retrieval
    mem = ResearchMemoryStore(storage)
    e_failed = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-failed-xau",
        summary="Hypothesis from failed cycle.",
        evidence_classification="in_sample_safe",
    )
    e_valid = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-valid-xau",
        summary="Hypothesis from clean completed cycle.",
        evidence_classification="in_sample_safe",
    )
    sha_before = hashlib.sha256(mem.log_path.read_bytes()).hexdigest()
    corrs = mem.classify_failed_cycle_memory_entries(
        experiment_id="job-failed-xau",
        reason="Failed AI cycle before reviewer/coordinator completion.",
    )
    assert len(corrs) == 1
    assert hashlib.sha256(mem.log_path.read_bytes()).hexdigest() == sha_before
    retrieved, audit = mem.retrieve_prior_findings_with_audit(symbol="XAUUSD", timeframe="H1", exclude_holdout=True)
    ids = {e.entry_id for e in retrieved}
    assert e_failed.entry_id not in ids
    assert e_valid.entry_id in ids
    assert audit["excluded_corrected_ineligible_count"] == 1
