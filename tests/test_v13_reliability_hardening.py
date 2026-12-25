"""Offline V1.3 multi-agent reliability hardening regression tests.

Strictly offline — all HTTP requests use httpx.MockTransport (zero external NVIDIA requests).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    QWEN_RESEARCH_TIMEOUT_SECONDS,
    NvidiaNimConfig,
    NvidiaNimProvider,
    _compact_json_schema,
    default_research_timeout_seconds,
)
from agents.roles import ResearchCoordinatorAgent
from agents.schemas import (
    MarketAnalystOutputSchema,
    ResearchCoordinatorOutputSchema,
    StrategyResearcherOutputSchema,
)
from engine.storage import ResearchStorage


def _make_eurusd_df(n: int = 160) -> pd.DataFrame:
    rng = np.random.default_rng(77)
    t = np.arange(n, dtype=np.float64)
    prices = 1.1100 + 0.0040 * np.sin(t / 12.0) + np.cumsum(rng.normal(0.0, 0.0005, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-28 00:00:00", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": prices + 0.0008,
            "low": prices - 0.0008,
            "close": prices + rng.normal(0.0, 0.0002, size=n),
            "tick_volume": np.full(n, 4200, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 14, dtype=np.int64),
            "symbol": ["EURUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


def _mock_ok(payload: dict, *, model: str = "qwen/qwen4-35b-a3b", p_tok: int = 300, c_tok: int = 200) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}],
            "usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": p_tok + c_tok},
        },
    )


def test_long_valid_and_overlength_structured_responses_enforced_without_silent_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Long valid rationale (<=1200) & summary (<=1500) pass; >1200 / >1500 fail strictly without truncation."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v13-key-123456")

    base_strategy_valid = {
        "strategy_name": "breakout",
        "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
        "entry_rule": "Enter long when close breaks above prior 20-bar high; short below prior 20-bar low.",
        "exit_rule": "Exit long on break below prior 10-bar low; exit short above prior 10-bar high.",
        "invalidation_criteria": "Invalidated if OOS net profit <= 0 across walk-forward folds.",
        "rationale": "R" * 1050,  # Long (>600 old limit) but valid (<=1200 new limit)
    }
    base_strategy_over = {**base_strategy_valid, "rationale": "R" * 1201}  # Strictly over 1200 cap

    base_coord_valid = {
        "decision": "archive_hypothesis_negative_evidence",
        "disagreements": ["Risk Analyst warned on spread spikes."],
        "next_bounded_experiment": "Test lower lot size on longer multi-year EURUSD history.",
        "summary": "S" * 1350,  # Long (>900 old limit) but valid (<=1500 new limit)
    }
    base_coord_over = {**base_coord_valid, "summary": "S" * 1501}  # Strictly over 1500 cap

    fallback_strategy = {**base_strategy_valid, "rationale": "Deterministic breakout fallback rationale."}
    fallback_coord = {**base_coord_valid, "summary": "Deterministic coordinator fallback summary."}

    # 1. Strategy Researcher long valid (1050 chars) -> real_nvidia PASS, exact length preserved
    p1 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _mock_ok(base_strategy_valid, p_tok=410, c_tok=390))),
    )
    out1 = p1.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=StrategyResearcherOutputSchema,
        fallback_fn=lambda: fallback_strategy,
    )
    assert out1.execution_outcome == "real_nvidia"
    assert out1.schema_validation_passed is True
    assert out1.used_fallback is False
    assert len(out1.payload["rationale"]) == 1050

    # 2. Strategy Researcher overlength (1201 chars) -> strictly rejected, NO silent truncation!
    p2 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _mock_ok(base_strategy_over, p_tok=420, c_tok=480))),
    )
    out2 = p2.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=StrategyResearcherOutputSchema,
        fallback_fn=lambda: fallback_strategy,
    )
    assert out2.execution_outcome == "deterministic_fallback"
    assert out2.schema_validation_passed is False
    assert out2.used_fallback is True
    assert out2.fallback_category == "schema_validation_failed"
    assert out2.payload["rationale"] == "Deterministic breakout fallback rationale."
    assert out2.prompt_tokens == 420 and out2.completion_tokens == 480 and out2.tokens_used == 900

    # 3. Coordinator long valid (1350 chars) -> real_nvidia PASS
    p3 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _mock_ok(base_coord_valid))),
    )
    out3 = p3.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=ResearchCoordinatorOutputSchema,
        fallback_fn=lambda: fallback_coord,
    )
    assert out3.execution_outcome == "real_nvidia"
    assert len(out3.payload["summary"]) == 1350

    # 4. Coordinator overlength (1501 chars) & missing required field -> strictly rejected (no fabrication)
    p4 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _mock_ok(base_coord_over))),
    )
    out4 = p4.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=ResearchCoordinatorOutputSchema,
        fallback_fn=lambda: fallback_coord,
    )
    assert out4.execution_outcome == "deterministic_fallback"
    assert out4.fallback_category == "schema_validation_failed"

    p5 = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _mock_ok({"decision": "archive_hypothesis_negative_evidence"}))),
    )
    out5 = p5.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=ResearchCoordinatorOutputSchema,
        fallback_fn=lambda: fallback_coord,
        allow_fallback=False,  # Also proves no_usable_output provenance when fallback disabled
    )
    assert out5.execution_outcome == "no_usable_output"
    assert out5.used_fallback is False
    assert out5.schema_validation_passed is False
    assert out5.payload == {}
    assert p5.budget.no_usable_output_count == 1


def test_transport_timeout_propagates_actual_elapsed_latency_and_qwen_120s_timeout_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transport timeouts MUST record real elapsed latency (>0ms), increment timeout_count, and never retry when max_retries=1."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-timeout-key-999")
    monkeypatch.delenv("NVIDIA_NIM_RESEARCH_TIMEOUT_SECONDS", raising=False)

    assert default_research_timeout_seconds("qwen/qwen4-35b-a3b") == QWEN_RESEARCH_TIMEOUT_SECONDS == 120.0

    calls = {"count": 0}
    seen_timeouts: list[float | None] = []

    def _slow_timeout(req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        seen_timeouts.append(req.extensions.get("timeout", {}).get("read"))
        time.sleep(0.06)
        raise httpx.ReadTimeout("The read operation timed out")

    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_slow_timeout)),
    )

    fallback = {
        "hypothesis_id": "HYP-TIMEOUT-1",
        "regime_hypothesis": "fallback_regime",
        "proposed_mechanism": "Deterministic fallback mechanism.",
        "falsification_criteria": "Falsified if OOS <= 0.",
        "recommended_baseline_strategy": "breakout",
        "limitations": ["Timeout fallback."],
        "summary": "Fallback hypothesis summary after timeout.",
        "heuristic_score": 0.4,
    }
    outcome = provider.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback,
        model_override="qwen/qwen4-35b-a3b",
    )

    assert calls["count"] == 1  # Zero automatic retries!
    assert seen_timeouts == [120.0]
    assert outcome.execution_outcome == "deterministic_fallback"
    assert outcome.used_fallback is True
    assert outcome.fallback_category == "timeout"
    assert outcome.latency_ms >= 50.0  # Real elapsed wait propagated, NEVER masked as 0ms!
    assert provider.budget.timeout_count == 1
    assert provider.budget.retry_attempts == 0


def test_bounded_experiment_deadline_and_api_budget_prevent_extra_external_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exhausted experiment deadline or cycle request budget immediately triggers fallback with zero HTTP traffic."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-deadline-key-888")
    calls = {"count": 0}

    def _never_called(req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return _mock_ok({"should_not_run": True})

    fallback = {
        "hypothesis_id": "HYP-DEADLINE-1",
        "regime_hypothesis": "fallback_regime",
        "proposed_mechanism": "Deterministic fallback mechanism.",
        "falsification_criteria": "Falsified if OOS <= 0.",
        "recommended_baseline_strategy": "ma_crossover",
        "limitations": ["Deadline reached."],
        "summary": "Fallback summary after deadline.",
        "heuristic_score": 0.4,
    }

    # 1. Expired deadline blocks HTTP call completely
    p_dead = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(transport=httpx.MockTransport(_never_called)),
    )
    p_dead.set_experiment_deadline(0.5)  # Below 1.0s safety floor
    out_dead = p_dead.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback,
    )
    assert calls["count"] == 0
    assert out_dead.execution_outcome == "deterministic_fallback"
    assert out_dead.fallback_category == "deadline_exceeded"

    # 2. Token budget exhaustion blocks HTTP call completely
    p_tok = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            token_budget_per_cycle=500,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_never_called)),
    )
    p_tok.budget.tokens_used = 500
    out_tok = p_tok.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"bar_count": 100},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=lambda: fallback,
    )
    assert calls["count"] == 0
    assert out_tok.execution_outcome == "deterministic_fallback"
    assert out_tok.fallback_category == "budget_exhausted"


def test_full_risk_analyst_cost_context_degraded_cycle_status_and_memory_integrity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify full Risk Analyst cost context, compact schemas, degraded cycle status, and memory provenance."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-cycle-key-77777")

    # Compact schema helper strips Pydantic 'title' boilerplate while keeping hard maxLength bounds
    compact_strat, hints = _compact_json_schema(StrategyResearcherOutputSchema)
    assert "title" not in json.dumps(compact_strat)
    assert compact_strat["properties"]["rationale"]["maxLength"] == 1200
    assert any("rationale<=1200" in h for h in hints)

    captured_prompts: list[str] = []
    call_idx = {"i": 0}

    def _cycle_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured_prompts.append(body["messages"][-1]["content"])
        i = call_idx["i"]
        call_idx["i"] += 1

        if i == 0:
            # Agent 1 (Market Analyst): simulate slow timeout -> fallback with real latency > 0
            time.sleep(0.05)
            raise httpx.ReadTimeout("Simulated timeout on Agent 1")
        if i == 1:
            # Agent 2 (Strategy Researcher): long valid rationale (900 chars) -> REAL NVIDIA PASS!
            return _mock_ok(
                {
                    "strategy_name": "breakout",
                    "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
                    "entry_rule": "Long when close exceeds prior 20-bar high; short below prior 20-bar low.",
                    "exit_rule": "Exit long below prior 10-bar low; exit short above prior 10-bar high.",
                    "invalidation_criteria": "Invalidate if OOS net profit <= 0.",
                    "rationale": "Valid detailed causal rationale. " * 28,
                },
                p_tok=350,
                c_tok=310,
            )
        if i == 2:
            # Agent 3 (Risk Analyst): REAL NVIDIA PASS!
            return _mock_ok(
                {
                    "risk_verdict": "proceed_with_caution",
                    "flags": ["no_hard_stop_loss_configured", "spread_and_slippage_drag"],
                    "assumption_challenges": ["Modeled 2pt slippage and $7/lot commission may widen during news."],
                    "recommended_max_lots": 0.05,
                    "summary": "Pre-backtest audit accounts for modeled spread, 2pt slippage, $7/lot commission, and missing hard stop.",
                },
                p_tok=400,
                c_tok=220,
            )
        if i == 3:
            # Agent 4 (Backtest Reviewer): overlength summary (>700 chars) -> schema rejection fallback
            return _mock_ok(
                {
                    "review_verdict": "insufficient_evidence_to_advance",
                    "findings": ["Negative OOS."],
                    "overfitting_risk": "moderate",
                    "unsupported_claims_rejected": [],
                    "summary": "X" * 750,
                },
                p_tok=380,
                c_tok=290,
            )
        # Agent 5 (Research Coordinator): long valid summary (1150 chars) -> REAL NVIDIA PASS!
        return _mock_ok(
            {
                "decision": "archive_hypothesis_negative_evidence",
                "disagreements": ["Risk Analyst recommended halving lot size to 0.05."],
                "next_bounded_experiment": "Evaluate 0.05 lots with ATR stop-loss on extended EURUSD history.",
                "summary": "Evidence synthesis summary. " * 41,
            },
            p_tok=450,
            c_tok=340,
        )

    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            experiment_deadline_seconds=660.0,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_cycle_handler)),
        storage=storage,
    )

    coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)
    output = coordinator.run_cycle(
        _make_eurusd_df(160),
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref=r"E:\CONFLUENCE-DATA\market_data\processed\EURUSD_H1_test.parquet",
        experiment_id="exp-v13-degraded-001",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        max_rounds=1,
        experiment_deadline_seconds=660.0,
    )

    # 1. Experiment-level degraded classification
    assert output["cycle_status"] == "completed_degraded"
    assert output["degraded"] is True
    assert "2/5" in output["degraded_reason"]
    summary = output["agent_execution_summary"]
    assert summary["real_nvidia_count"] == 3
    assert summary["deterministic_fallback_count"] == 2
    assert summary["no_usable_output_count"] == 0
    assert summary["timeout_count"] == 1
    assert summary["schema_failure_count"] == 1
    assert summary["fallback_roles"] == ["market_analyst", "backtest_reviewer"]

    # 2. Agent-level provenance & actual timeout latency propagation
    msgs = {m["role"]: m for m in output["messages"]}
    assert msgs["market_analyst"]["execution_outcome"] == "deterministic_fallback"
    assert msgs["market_analyst"]["fallback_category"] == "timeout"
    assert msgs["market_analyst"]["latency_ms"] >= 40.0  # Real elapsed wait!
    assert msgs["strategy_researcher"]["execution_outcome"] == "real_nvidia"
    assert msgs["risk_analyst"]["execution_outcome"] == "real_nvidia"
    assert msgs["backtest_reviewer"]["execution_outcome"] == "deterministic_fallback"
    assert msgs["backtest_reviewer"]["fallback_category"] == "schema_validation_failed"
    assert msgs["research_coordinator"]["execution_outcome"] == "real_nvidia"

    # 3. Complete Risk Analyst execution-cost & stop-condition context sent outbound AND stored in evidence
    risk_prompt = captured_prompts[2]
    for required_key in (
        "execution_model",
        "spread_mode",
        "default_spread_fallback_points",
        "mean_spread_points",
        "median_spread_points",
        "max_spread_points",
        "slippage_points_per_side",
        "estimated_round_turn_slippage_usd",
        "commission_per_lot_round_turn_usd",
        "estimated_round_turn_commission_usd",
        "sizing_mode",
        "proposed_lots",
        "leverage_ratio",
        "stop_loss_atr_mult",
        "take_profit_atr_mult",
        "hard_stop_loss_configured",
        "max_drawdown_halt_pct",
    ):
        assert required_key in risk_prompt, f"Missing Risk Analyst context key: {required_key}"

    risk_ev = msgs["risk_analyst"]["evidence"]
    assert risk_ev["execution_costs"]["slippage_points_per_side"] == 2.0
    assert risk_ev["execution_costs"]["commission_per_lot_round_turn_usd"] == 7.0
    assert risk_ev["risk_controls"]["hard_stop_loss_configured"] is False
    assert risk_ev["risk_controls"]["max_drawdown_halt_pct"] == 30.0

    # 4. Research-memory integrity & degraded experiment tracking
    entries = memory.read_all()
    assert len(entries) == 6
    hyp_entry = next(e for e in entries if e.category == "hypothesis")
    assert hyp_entry.execution_outcome == "deterministic_fallback"
    assert hyp_entry.fallback_category == "timeout"
    assert hyp_entry.latency_ms >= 40.0
    assert hyp_entry.degraded is True

    dec_entry = next(e for e in entries if e.category == "research_decision")
    assert dec_entry.cycle_status == "completed_degraded"
    assert dec_entry.degraded is True

    comp = memory.summarize_provider_comparison()
    assert comp["nvidia_nim"]["experiments_count"] == 1
    assert comp["nvidia_nim"]["degraded_experiments_count"] == 1
    assert comp["nvidia_nim"]["clean_experiments_count"] == 0
    assert comp["nvidia_nim"]["real_nvidia_entries"] == 3
    assert comp["nvidia_nim"]["fallback_count"] == 2
