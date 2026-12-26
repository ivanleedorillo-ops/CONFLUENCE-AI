"""Comprehensive V1.2 tests for NVIDIA NIM adapter, 5-agent collaboration, memory anti-leakage, and background worker.

All NVIDIA NIM HTTP calls are strictly mocked via httpx.MockTransport — zero real external requests.
"""

from __future__ import annotations

import json
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    ExternalTransmissionBlockedError,
    NvidiaNimConfig,
    NvidiaNimProvider,
    normalize_nim_base_url,
    redact_outbound_payload,
    sanitize_error_text,
)
from agents.roles import ExperimentCancelledError, ResearchCoordinatorAgent
from agents.schemas import MarketAnalystOutputSchema
from agents.worker import BackgroundResearchWorker
from engine.storage import ResearchStorage


def _make_market_df(n: int = 160) -> pd.DataFrame:
    rng = np.random.default_rng(123)
    t = np.arange(n, dtype=np.float64)
    prices = 3900.0 + 18.0 * np.sin(t / 11.0) + np.cumsum(rng.normal(0.0, 2.5, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-28 00:00:00", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": prices + 3.5,
            "low": prices - 3.5,
            "close": prices + rng.normal(0.0, 0.8, size=n),
            "tick_volume": np.full(n, 240, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 16, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


def _mock_chat_response(content_obj: dict | str, *, status: int = 200, tokens: int = 120) -> httpx.Response:
    content = json.dumps(content_obj) if isinstance(content_obj, dict) else content_obj
    return httpx.Response(
        status,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": tokens // 2, "completion_tokens": tokens - (tokens // 2), "total_tokens": tokens},
        },
    )


def test_missing_key_approval_gate_and_secret_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NVIDIA_NIM_API_KEY", raising=False)
    provider = NvidiaNimProvider(config=NvidiaNimConfig(enabled=True, allow_external_transmission=True))

    ping = provider.test_connection(allow_external_transmission=True)
    assert ping["ok"] is False
    assert ping["status"] == "configuration_required"

    # With key set but without approval -> approval_required
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-secret-abc123456789")
    unapproved = NvidiaNimProvider(config=NvidiaNimConfig(enabled=True, allow_external_transmission=False))
    ping2 = unapproved.test_connection(allow_external_transmission=False)
    assert ping2["ok"] is False
    assert ping2["status"] == "approval_required"
    assert "nvapi-" not in json.dumps(ping2)

    with pytest.raises(ExternalTransmissionBlockedError):
        unapproved.complete_structured(
            requested_provider="nvidia_nim",
            system_prompt="sys",
            context_payload={"x": 1},
            schema_cls=MarketAnalystOutputSchema,
            fallback_fn=lambda: {},
        )

    # Redaction strips secrets, file paths, and truncates large raw arrays
    redacted = redact_outbound_payload(
        {
            "api_key": "nvapi-secret-value-99999",
            "storage_path": r"E:\CONFLUENCE-DATA\secret.parquet",
            "note": r"Loaded from C:\Users\Researcher\file.txt with Bearer mysecrettoken1234",
            "candles": list(range(1000)),
        }
    )
    assert "api_key" not in redacted
    assert "storage_path" not in redacted
    assert "nvapi-" not in json.dumps(redacted)
    assert "mysecrettoken1234" not in json.dumps(redacted)
    assert r"C:\Users" not in json.dumps(redacted)
    assert len(redacted["candles"]) == 25
    assert "nvapi-" not in sanitize_error_text("Error using nvapi-secret-key-9999999 at E:\\secret\\path")


def test_connection_test_handles_success_401_404_429_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-key-12345678")

    # 1. Success
    ok_client = httpx.Client(transport=httpx.MockTransport(lambda req: _mock_chat_response({"status": "ok"}, tokens=40)))
    p_ok = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=ok_client,
    )
    res_ok = p_ok.test_connection(allow_external_transmission=True)
    assert res_ok["ok"] is True
    assert res_ok["status"] == "connected"
    assert res_ok["usage"]["total_tokens"] == 40

    # 2. Invalid API key (401)
    auth_client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401, json={"error": "unauthorized"})))
    p_auth = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=auth_client,
    )
    res_auth = p_auth.test_connection(allow_external_transmission=True)
    assert res_auth["ok"] is False
    assert "401" in res_auth["message"]
    assert "nvapi-" not in res_auth["message"]

    # 3. Unsupported model (404) & invalid format
    mod_client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(404, json={"error": "model not found"})))
    p_mod = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=mod_client,
    )
    res_404 = p_mod.test_connection(model="org/nonexistent-model", allow_external_transmission=True)
    assert res_404["ok"] is False
    assert "404" in res_404["message"]
    res_bad_fmt = p_mod.test_connection(model="bad model spaces!", allow_external_transmission=True)
    assert res_bad_fmt["status"] == "invalid_configuration"

    # 4. Rate limit (429) retry exhaustion
    calls = {"n": 0}

    def _always_429(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"error": "rate_limit"})

    p_429 = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            max_retries=2,
            backoff_base_seconds=0.01,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_always_429)),
    )
    res_429 = p_429.test_connection(allow_external_transmission=True, allow_retries=True)
    assert res_429["ok"] is False
    assert res_429["http_status"] == 429
    assert res_429["diagnostics"]["error_category"] == "rate_limited"
    assert calls["n"] == 2
    assert p_429.budget.rate_limit_hits == 2

    # 5. Timeout exhaustion
    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    p_to = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            max_retries=2,
            backoff_base_seconds=0.01,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_timeout)),
    )
    res_to = p_to.test_connection(allow_external_transmission=True, allow_retries=True)
    assert res_to["ok"] is False
    assert res_to["diagnostics"]["error_category"] == "timeout"
    assert "timeout" in res_to["message"].lower()


def test_malformed_json_schema_rejection_and_budget_exhaustion_trigger_honest_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-key-12345678")

    fallback_payload = {
        "hypothesis_id": "HYP-LOCAL-1",
        "regime_hypothesis": "fallback_regime",
        "proposed_mechanism": "Deterministic fallback mechanism over historical statistics.",
        "falsification_criteria": "Falsified if OOS net profit <= 0 after costs.",
        "recommended_baseline_strategy": "ma_crossover",
        "limitations": ["Fallback used."],
        "summary": "Deterministic fallback summary for verification.",
        "heuristic_score": 0.4,
    }

    # Malformed JSON -> honest fallback
    bad_json_client = httpx.Client(transport=httpx.MockTransport(lambda req: _mock_chat_response("NOT JSON AT ALL {{{")))
    p1 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=bad_json_client,
    )
    out1 = p1.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback_payload,
    )
    assert out1.used_fallback is True
    assert out1.provider_mode == "local_deterministic"
    assert out1.requested_provider == "nvidia_nim"
    assert p1.budget.invalid_output_count == 1

    # Schema violation (attempting unapproved strategy name) -> rejected + honest fallback
    bad_schema_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: _mock_chat_response({**fallback_payload, "recommended_baseline_strategy": "exec_arbitrary_python"})
        )
    )
    p2 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=bad_schema_client,
    )
    out2 = p2.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback_payload,
    )
    assert out2.used_fallback is True
    assert out2.payload["recommended_baseline_strategy"] == "ma_crossover"
    assert p2.budget.invalid_output_count == 1

    # Request budget exhaustion -> blocks additional API calls & falls back honestly
    p3 = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            max_requests_per_cycle=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _mock_chat_response(fallback_payload))),
    )
    first = p3.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback_payload,
    )
    second = p3.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback_payload,
    )
    assert first.provider_mode == "nvidia_nim" and first.used_fallback is False
    assert second.provider_mode == "local_deterministic" and second.used_fallback is True
    assert "budget exhausted" in (second.fallback_reason or "").lower()


def test_all_five_agents_genuinely_use_mocked_nvidia_nim_and_respect_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-key-12345678")

    # Serve role-appropriate valid JSON for each of the 5 sequential agent calls!
    step_responses = [
        # 1. Market Analyst
        {
            "hypothesis_id": "HYP-NIM-001",
            "regime_hypothesis": "oscillating_volatility",
            "proposed_mechanism": "Mean-reverting intraday oscillations may yield positive signal if costs stay bounded.",
            "falsification_criteria": "Falsified if out-of-sample net profit <= 0 or underperforms buy-and-hold.",
            "recommended_baseline_strategy": "rsi_signal",
            "limitations": ["90-day window is short", "Tick volume is not centralized exchange volume."],
            "summary": "NVIDIA Market Analyst recommends testing causal RSI benchmark on XAUUSD H1.",
            "heuristic_score": 0.42,
        },
        # 2. Strategy Researcher
        {
            "strategy_name": "rsi_signal",
            "parameters": {"window": 14, "oversold": 30.0, "overbought": 70.0, "exit_mid": 50.0, "allow_short": True},
            "entry_rule": "Enter long at next bar open when RSI(14) < 30; short when RSI(14) > 70.",
            "exit_rule": "Exit at next bar open when RSI crosses 50.",
            "invalidation_criteria": "Invalidate if OOS drawdown exceeds 20% or trend whipsaw dominates.",
            "rationale": "Standard causal Wilder RSI template with explicit midpoint exit.",
        },
        # 3. Risk Analyst (pre-backtest)
        {
            "risk_verdict": "proceed_with_caution",
            "flags": ["XAUUSD 0.10 lot carries elevated notional leverage on $10,000 equity."],
            "assumption_challenges": ["Verify slippage sensitivity during London/NY news spikes."],
            "recommended_max_lots": 0.05,
            "summary": "NVIDIA Risk Analyst cautions against unhedged 0.10 lot Gold exposure.",
        },
        # 4. Backtest Reviewer (post-backtest)
        {
            "review_verdict": "insufficient_evidence_to_advance",
            "findings": ["Sample size and OOS consistency require longer history."],
            "overfitting_risk": "moderate",
            "unsupported_claims_rejected": ["No evidence of persistent OOS alpha."],
            "summary": "NVIDIA Backtest Reviewer recommends archiving negative/weak OOS outcome.",
        },
        # 5. Research Coordinator
        {
            "decision": "archive_hypothesis_negative_evidence",
            "disagreements": ["Risk Analyst warned on leverage prior to simulation."],
            "next_bounded_experiment": "Test 0.03 lot risk-scaled sizing on extended multi-year history.",
            "summary": "NVIDIA Research Coordinator archived hypothesis and logged all evidence.",
        },
    ]
    call_idx = {"i": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        idx = min(call_idx["i"], len(step_responses) - 1)
        call_idx["i"] += 1
        return _mock_chat_response(step_responses[idx], tokens=110)

    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="meta/llama-3.1-70b-instruct",
            max_requests_per_cycle=8,
            token_budget_per_cycle=8000,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
        storage=storage,
    )

    coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)
    df = _make_market_df(160)
    output = coordinator.run_cycle(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        dataset_ref="dataset:xauusd-h1-nim-test",
        experiment_id="exp-nim-001",
        requested_provider="nvidia_nim",
        model_override="meta/llama-3.1-70b-instruct",
        max_rounds=1,
        storage=storage,
        save_artifacts=True,
    )

    assert call_idx["i"] == 5
    assert len(output["messages"]) == 5
    assert [m["role"] for m in output["messages"]] == [
        "market_analyst",
        "strategy_researcher",
        "risk_analyst",
        "backtest_reviewer",
        "research_coordinator",
    ]
    assert all(m["provider_mode"] == "nvidia_nim" for m in output["messages"])
    assert all(m["used_fallback"] is False for m in output["messages"])
    assert all(m["score_is_calibrated"] is False for m in output["messages"])
    assert output["api_usage"]["requests_used"] == 5
    assert output["api_usage"]["tokens_used"] == 550
    assert output["artifacts"] is not None

    # Verify memory temporal anti-leakage excludes holdout results and future timestamps
    holdout_only = memory.retrieve_prior_findings(symbol="XAUUSD", exclude_holdout=True)
    assert all(e.is_holdout_result is False for e in holdout_only)
    past_cutoff = memory.retrieve_prior_findings(
        symbol="XAUUSD",
        before_utc=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )
    assert past_cutoff == []

    # Verify provider comparison telemetry
    comp = memory.summarize_provider_comparison()
    assert comp["nvidia_nim"]["experiments_count"] == 1
    assert comp["nvidia_nim"]["total_tokens"] == 550

    # Verify mid-cycle cancellation
    with pytest.raises(ExperimentCancelledError):
        coordinator.run_cycle(
            df,
            symbol="XAUUSD",
            timeframe="H1",
            dataset_ref="dataset:cancel-test",
            cancel_check=lambda: True,
        )


def test_background_worker_lifecycle_duplicate_guard_and_crash_recovery(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    df = _make_market_df(120)
    ds_path = storage.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_worker.parquet")

    worker = BackgroundResearchWorker(storage)

    # Disabled by default
    snap0 = worker.status_snapshot()
    assert snap0["state"]["enabled"] is False
    assert snap0["state"]["status"] == "stopped"
    tick_disabled = worker.process_one()
    assert tick_disabled["processed"] is False

    # Enqueue job & block duplicate
    job1 = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
        random_seed=42,
    )
    with pytest.raises(ValueError, match="Duplicate"):
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="XAUUSD",
            timeframe="H1",
            strategy_override="ma_crossover",
            requested_provider="local_deterministic",
            random_seed=42,
        )

    # Crash recovery: simulate stale running job left from prior crash
    jobs = worker.load_queue()
    jobs[0].status = "running"
    jobs[0].started_at_utc = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    worker.save_queue(jobs)

    recovered = worker.recover_stale_jobs(stale_after_seconds=600)
    assert recovered == 1
    assert worker.load_queue()[0].status == "queued"

    # Explicit enable & process one local deterministic job cleanly
    worker.control("enable", max_experiments_per_session=2)
    outcome = worker.process_one()
    assert outcome["processed"] is True
    assert outcome["status"] == "completed"
    assert outcome["job_id"] == job1.job_id

    # Background worker MUST block unauthorized external NVIDIA request
    job_nim = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="breakout",
        requested_provider="nvidia_nim",
        random_seed=99,
    )
    outcome_nim = worker.process_one()
    assert outcome_nim["status"] == "failed"
    assert "unauthorized external" in outcome_nim["error"].lower()
    assert outcome_nim["job_id"] == job_nim.job_id

    # Explicit pause & stop
    worker.control("pause")
    assert worker.load_state().status == "paused"
    worker.control("stop")
    assert worker.load_state().enabled is False
    assert worker.load_state().status == "stopped"


def test_nim_url_normalization_and_errno_11003_safe_diagnostics_regression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression test for URL normalization and safe [Errno 11003] DNS/SystemRoot diagnostics."""
    assert normalize_nim_base_url("  https://integrate.api.nvidia.com/v1/  ") == "https://integrate.api.nvidia.com/v1"
    assert normalize_nim_base_url("https://integrate.api.nvidia.com/v1/v1") == "https://integrate.api.nvidia.com/v1"
    assert (
        normalize_nim_base_url("https://integrate.api.nvidia.com/v1/chat/completions")
        == "https://integrate.api.nvidia.com/v1"
    )

    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-regression-secret-99999")

    def _raise_11003(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("[Errno 11003] getaddrinfo failed") from socket.gaierror(11003, "getaddrinfo failed")

    # Simulate Windows subprocess with stripped SystemRoot (the exact cli-server bug!)
    monkeypatch.setattr("agents.providers.nvidia_nim.os.name", "nt")
    monkeypatch.delenv("SYSTEMROOT", raising=False)
    monkeypatch.delenv("SystemRoot", raising=False)

    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            base_url="  https://integrate.api.nvidia.com/v1/v1/  ",
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_raise_11003)),
    )
    res = provider.test_connection(allow_external_transmission=True)
    assert res["ok"] is False
    assert res["status"] == "connection_failed"
    assert res["diagnostics"]["hostname"] == "integrate.api.nvidia.com"
    assert res["diagnostics"]["endpoint_path"] == "/v1/chat/completions"
    assert res["diagnostics"]["request_stage"] == "dns_resolution"
    assert res["diagnostics"]["error_category"] == "missing_windows_systemroot"
    assert res["diagnostics"]["windows_systemroot_present"] is False
    assert res["diagnostics"]["tls_verify_enabled"] is True
    assert "nvapi-" not in json.dumps(res)

    # With SystemRoot restored, same gaierror is classified as dns_resolution_failed
    monkeypatch.setenv("SystemRoot", r"C:\WINDOWS")
    res2 = provider.test_connection(allow_external_transmission=True)
    assert res2["diagnostics"]["error_category"] == "dns_resolution_failed"
    assert res2["diagnostics"]["windows_systemroot_present"] is True


@pytest.mark.parametrize(
    ("status_code", "expected_category"),
    [
        (410, "model_deprecated_or_gone"),
        (404, "model_not_found"),
        (401, "authentication_failed"),
        (403, "authentication_failed"),
        (400, "bad_request"),
        (422, "http_client_error"),
        (429, "rate_limited"),
        (502, "server_error"),
    ],
)
def test_http_410_404_auth_rate_limit_and_unexpected_http_errors_update_telemetry_without_retrying_4xx(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_category: str,
) -> None:
    """Phase 1 regression: HTTP 410/404/401/403/400/422 never retry and always update daily telemetry + latency."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-secret-regression-token-777")
    storage = ResearchStorage(tmp_path)
    calls = {"count": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(status_code, json={"error": f"status_{status_code}"})

    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            max_retries=3,
            backoff_base_seconds=0.01,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
        storage=storage,
    )

    # Single-shot test_connection default (allow_retries=False) NEVER retries any status
    res = provider.test_connection(model="meta/llama-3.1-70b-instruct", allow_external_transmission=True)
    assert res["ok"] is False
    assert res["http_status"] == status_code
    assert res["latency_ms"] is not None
    assert res["diagnostics"]["request_stage"] == "http_request"
    assert res["diagnostics"]["error_category"] == expected_category
    assert res["diagnostics"]["http_status"] == status_code
    assert calls["count"] == 1
    assert "nvapi-" not in json.dumps(res)

    # Verify daily telemetry persisted accurately
    tel_path = storage.resolve_safe_path(provider.TELEMETRY_REL_PATH)
    tel_doc = json.loads(tel_path.read_text(encoding="utf-8"))
    day_entry = next(iter(tel_doc["days"].values()))
    assert day_entry["requests"] == 1
    assert day_entry["last_http_status"] == status_code
    assert day_entry["last_error_category"] == expected_category
    if status_code == 429:
        assert day_entry["rate_limits"] == 1
    else:
        assert day_entry["errors"] == 1

    # Even with allow_retries=True, permanent 4xx (410/404/401/403/400/422) MUST NOT retry!
    if status_code in (410, 404, 401, 403, 400, 422):
        calls["count"] = 0
        provider.test_connection(model="meta/llama-3.1-70b-instruct", allow_external_transmission=True, allow_retries=True)
        assert calls["count"] == 1


def test_list_models_discovery_respects_approval_gate_and_parses_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-secret-catalog-key-999")
    storage = ResearchStorage(tmp_path)

    # Blocked without explicit approval
    p_blocked = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=False),
        storage=storage,
    )
    unapproved = p_blocked.list_models(allow_external_transmission=False)
    assert unapproved["ok"] is False
    assert unapproved["status"] == "approval_required"

    # Mocked catalog success
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "meta/llama-3.3-70b-instruct"},
                        {"id": "nvidia/llama-3.1-nemotron-70b-instruct"},
                    ]
                },
            )
        )
    )
    p_ok = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True),
        http_client=client,
        storage=storage,
    )
    res = p_ok.list_models(allow_external_transmission=True)
    assert res["ok"] is True
    assert res["http_status"] == 200
    assert res["models"] == ["meta/llama-3.3-70b-instruct", "nvidia/llama-3.1-nemotron-70b-instruct"]
    assert "nvapi-" not in json.dumps(res)


def test_minimal_ping_payload_structure_and_allowlisted_provider_error_parsing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify OpenAI-compatible minimal ping payload, response_text capture, and allowlisted error body parsing."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-secret-ping-test-88888")
    storage = ResearchStorage(tmp_path)
    captured: dict = {}

    def _ok_handler(req: httpx.Request) -> httpx.Response:
        captured["url"] = str(req.url)
        captured["auth_starts_bearer"] = req.headers.get("Authorization", "").startswith("Bearer nvapi-")
        captured["body"] = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"message": {"role": "assistant", "content": "CONFLUENCE ONLINE"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
            },
        )

    p_ok = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(_ok_handler)),
        storage=storage,
    )
    res_ok = p_ok.test_connection(model="qwen/qwen4-35b-a3b", allow_external_transmission=True)
    assert res_ok["ok"] is True
    assert res_ok["http_status"] == 200
    assert res_ok["requested_model"] == "qwen/qwen4-35b-a3b"
    assert res_ok["model"] == "qwen/qwen4-35b-a3b"
    assert res_ok["response_text"] == "CONFLUENCE ONLINE"
    assert res_ok["usage"]["prompt_tokens"] == 11
    assert res_ok["usage"]["completion_tokens"] == 4
    assert captured["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert captured["auth_starts_bearer"] is True
    assert captured["body"]["stream"] is False
    assert "tools" not in captured["body"]
    assert captured["body"]["messages"] == [{"role": "user", "content": "Reply with exactly: CONFLUENCE ONLINE"}]
    assert "nvapi-" not in json.dumps(res_ok)

    # Allowlisted error parsing drops non-allowlisted keys and redacts embedded secrets
    def _err_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={
                "status": 404,
                "title": "Not Found",
                "detail": "Function 'qwen/qwen4-35b-a3b' not found with nvapi-leak-1234567890",
                "secret_debug_headers": {"Authorization": "Bearer nvapi-leak-1234567890"},
            },
        )

    p_err = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(_err_handler)),
        storage=storage,
    )
    res_err = p_err.test_connection(model="qwen/qwen4-35b-a3b", allow_external_transmission=True)
    assert res_err["ok"] is False
    assert res_err["http_status"] == 404
    assert res_err["provider_error"]["title"] == "Not Found"
    assert "[REDACTED_SECRET]" in res_err["provider_error"]["detail"]
    assert "secret_debug_headers" not in res_err["provider_error"]
    assert "nvapi-" not in json.dumps(res_err)


def test_qwen_think_stripping_per_agent_token_metrics_and_legacy_holdout_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify <think> tag stripping, prompt/completion token tracking, schema_validation_passed, and legacy holdout exclusion."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-secret-qwen-test-12345")

    valid_payload = {
        "hypothesis_id": "HYP-QWEN-01",
        "regime_hypothesis": "mean_reverting_intraday",
        "proposed_mechanism": "Short-horizon price swings revert toward intraday equilibrium after liquidity spikes.",
        "falsification_criteria": "Falsified if out-of-sample net profit <= 0 or trails buy-and-hold.",
        "recommended_baseline_strategy": "rsi_signal",
        "limitations": ["90-day window covers limited macro regimes."],
        "summary": "Qwen 4 hypothesis testing causal Wilder RSI reversion on EURUSD H1.",
        "heuristic_score": 0.44,
    }
    think_wrapped = f"<think>\nAnalyzing lag-1 autocorrelation carefully...\n</think>\n```json\n{json.dumps(valid_payload)}\n```"

    def _ok_think(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"message": {"role": "assistant", "content": think_wrapped}}],
                "usage": {"prompt_tokens": 210, "completion_tokens": 145, "total_tokens": 355},
            },
        )

    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_ok_think)),
    )
    out = provider.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"symbol": "EURUSD"},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: valid_payload,
        model_override="qwen/qwen4-35b-a3b",
    )
    assert out.provider_mode == "nvidia_nim"
    assert out.requested_model == "qwen/qwen4-35b-a3b"
    assert out.model_used == "qwen/qwen4-35b-a3b"
    assert out.schema_validation_passed is True
    assert out.used_fallback is False
    assert out.prompt_tokens == 210
    assert out.completion_tokens == 145
    assert out.tokens_used == 355

    # Schema rejection on HTTP 200 MUST still preserve real prompt/completion token spend and actual model
    def _bad_schema_200(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"message": {"role": "assistant", "content": json.dumps({"bad": "fields"})}}],
                "usage": {"prompt_tokens": 180, "completion_tokens": 70, "total_tokens": 250},
            },
        )

    provider_bad = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_bad_schema_200)),
    )
    out_bad = provider_bad.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"symbol": "EURUSD"},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: valid_payload,
        model_override="qwen/qwen4-35b-a3b",
    )
    assert out_bad.provider_mode == "local_deterministic"
    assert out_bad.used_fallback is True
    assert out_bad.schema_validation_passed is False
    assert out_bad.requested_model == "qwen/qwen4-35b-a3b"
    assert out_bad.model_used == "qwen/qwen4-35b-a3b"
    assert out_bad.prompt_tokens == 180
    assert out_bad.completion_tokens == 70
    assert out_bad.tokens_used == 250

    # Legacy V1 backtest_outcome entry (without is_holdout_result=True) MUST still be excluded when exclude_holdout=True
    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)
    mem.record(
        category="backtest_outcome",
        epistemic_label="backtest_result",
        agent="deterministic-backtester",
        symbol="EURUSD",
        timeframe="H1",
        summary="Legacy backtest outcome with OOS net=-140.80 USD.",
        is_holdout_result=False,
    )
    assert mem.retrieve_prior_findings(symbol="EURUSD", timeframe="H1", exclude_holdout=True) == []




