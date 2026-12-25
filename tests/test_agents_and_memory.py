"""Tests for modular research agents, optional NVIDIA NIM safety gates, and persistent research memory."""

from __future__ import annotations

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
)
from agents.roles import ResearchCoordinatorAgent
from engine.storage import ResearchStorage


def _sample_df(n: int = 180) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    t = np.arange(n, dtype=np.float64)
    prices = 2600.0 + 15.0 * np.sin(t / 10.0) + np.cumsum(rng.normal(0.0, 2.5, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-28 00:00:00", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": prices + 3.0,
            "low": prices - 3.0,
            "close": prices + rng.normal(0.0, 0.7, size=n),
            "tick_volume": np.full(n, 250, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 22, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


def test_nvidia_nim_defaults_to_local_fallback_and_blocks_unauthorized_external_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NVIDIA_NIM_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_NIM_ENABLED", "false")

    provider = NvidiaNimProvider()
    res, mode = provider.complete_json_or_fallback(
        system_prompt="sys",
        user_prompt="user",
        fallback_fn=lambda: {"decision": "local_ok"},
    )
    assert mode == "local_deterministic"
    assert res["decision"] == "local_ok"

    # When enabled + key present, MUST refuse sending data externally unless allow_external_transmission=True
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-fake-test-key-00000000")
    cfg_blocked = NvidiaNimConfig(enabled=True, allow_external_transmission=False)
    blocked_provider = NvidiaNimProvider(config=cfg_blocked)
    with pytest.raises(ExternalTransmissionBlockedError):
        blocked_provider.complete_json_or_fallback(
            system_prompt="sys",
            user_prompt="user",
            fallback_fn=lambda: {"decision": "should_not_reach"},
        )


def test_nvidia_nim_retries_on_429_and_logs_usage_without_exposing_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-test-token-1234567890")
    calls = {"count": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Conservative review summary."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
            },
        )

    transport = httpx.MockTransport(_handler)
    client = httpx.Client(transport=transport)
    cfg = NvidiaNimConfig(
        enabled=True,
        allow_external_transmission=True,
        backoff_base_seconds=0.01,
        min_request_interval_seconds=0.0,
    )
    provider = NvidiaNimProvider(config=cfg, http_client=client)

    res, mode = provider.complete_json_or_fallback(
        system_prompt="sys",
        user_prompt="user",
        fallback_fn=lambda: {"decision": "fallback"},
    )
    assert mode == "nvidia_nim"
    assert calls["count"] == 2
    assert len(provider.usage_log) == 1
    assert provider.usage_log[0].total_tokens == 70
    assert "nvapi-" not in str(res)


def test_research_memory_persists_evidence_and_rejects_secrets(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)

    memory.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-local",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="exp-001",
        summary="Test mean reversion hypothesis.",
        confidence=0.40,
        outcome_status="negative",
        evidence={"lag1_autocorr": -0.05},
    )

    items = memory.query(symbol="XAUUSD", experiment_id="exp-001")
    assert len(items) == 1
    assert items[0].outcome_status == "negative"
    assert "does not retrain LLM weights" in items[0].learning_note

    with pytest.raises(ValueError):
        memory.record(
            category="hypothesis",
            epistemic_label="ai_hypothesis",
            agent="market-analyst-local",
            summary="Should fail",
            evidence={"api_key": "nvapi-secret-should-fail"},
        )


def test_research_coordinator_runs_full_five_agent_cycle_and_writes_memory(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    coordinator = ResearchCoordinatorAgent(memory=memory)

    df = _sample_df(180)
    output = coordinator.run_cycle(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        dataset_ref="dataset:test-xauusd-h1",
        experiment_id="exp-cycle-001",
        seed=42,
    )

    assert output["research_only"] is True
    assert len(output["messages"]) == 5
    roles = [m["role"] for m in output["messages"]]
    assert roles == [
        "market_analyst",
        "strategy_researcher",
        "risk_analyst",
        "backtest_reviewer",
        "research_coordinator",
    ]
    assert output["out_of_sample_evaluation"]["anti_leakage_check"]["passed"] is True

    # All 6 evidence records (hypothesis, spec, backtest, risk, reviewer, decision) persisted
    stored = memory.query(experiment_id="exp-cycle-001")
    assert len(stored) == 6
