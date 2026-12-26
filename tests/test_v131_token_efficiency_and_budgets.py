"""Offline V1.3.1 regression tests for reasoning controls, finish_reason='length', hard token budgets, and parameter pinning.

Zero external NVIDIA inference requests — all HTTP calls use httpx.MockTransport.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    NvidiaNimConfig,
    NvidiaNimProvider,
    estimate_prompt_tokens,
    resolve_reasoning_control,
)
from agents.roles import (
    ResearchCoordinatorAgent,
    decode_pinned_params_b64,
    validate_pinned_strategy_params,
)
from agents.schemas import MarketAnalystOutputSchema, RiskAnalystOutputSchema
from engine.cli import main as cli_main
from engine.storage import ResearchStorage


def _make_df(n: int = 160) -> pd.DataFrame:
    rng = np.random.default_rng(101)
    t = np.arange(n, dtype=np.float64)
    prices = 1.1050 + 0.0045 * np.sin(t / 10.0) + np.cumsum(rng.normal(0.0, 0.0005, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-28 00:00:00", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": prices + 0.0008,
            "low": prices - 0.0008,
            "close": prices + rng.normal(0.0, 0.0002, size=n),
            "tick_volume": np.full(n, 3500, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 14, dtype=np.int64),
            "symbol": ["EURUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


def _valid_analyst() -> dict:
    return {
        "hypothesis_id": "HYP-V131-01",
        "regime_hypothesis": "mild_intraday_trend",
        "proposed_mechanism": "Mild short-horizon persistence may support breakout continuation.",
        "falsification_criteria": "Falsified if OOS net profit <= 0 after spread, slippage, and commission.",
        "recommended_baseline_strategy": "breakout",
        "limitations": ["90-day window covers limited macro regimes."],
        "summary": "Concise valid analyst hypothesis for EURUSD H1.",
        "heuristic_score": 0.41,
    }


def _valid_risk() -> dict:
    return {
        "risk_verdict": "proceed_with_caution",
        "flags": ["no_hard_stop_loss_configured"],
        "assumption_challenges": ["Verify slippage under news events."],
        "recommended_max_lots": 0.05,
        "summary": "Concise risk critique accounting for spread, slippage, and commission.",
    }


def _resp(
    content: dict | str | None,
    *,
    finish_reason: str = "stop",
    p_tok: int = 250,
    c_tok: int = 180,
    model: str = "qwen/qwen4-35b-a3b",
    reasoning_content: str | None = None,
) -> httpx.Response:
    msg: dict = {"role": "assistant"}
    if content is not None:
        msg["content"] = json.dumps(content) if isinstance(content, dict) else content
    else:
        msg["content"] = None
    if reasoning_content is not None:
        msg["reasoning_content"] = reasoning_content
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"finish_reason": finish_reason, "message": msg}],
            "usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": p_tok + c_tok},
        },
    )


def test_complete_valid_json_finish_reason_length_malformed_json_and_private_cot_never_exposed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify valid JSON, finish_reason='length' classification without parsing/repair, malformed JSON, and CoT secrecy."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v131-key-12345")
    captured_bodies: list[dict] = []

    # 1. Complete valid JSON with documented Qwen 4 disable_thinking parameter
    def _ok_handler(req: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(req.content.decode("utf-8")))
        return _resp(_valid_analyst(), finish_reason="stop", p_tok=310, c_tok=140)

    p_ok = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            reasoning_mode="auto",
            max_completion_tokens=2048,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_ok_handler)),
    )
    out_ok = p_ok.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"symbol": "EURUSD"},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=_valid_analyst,
    )
    assert out_ok.execution_outcome == "real_nvidia"
    assert out_ok.finish_reason == "stop"
    assert out_ok.schema_validation_passed is True
    assert captured_bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert p_ok.budget.reasoning_control_last_call is not None
    assert p_ok.budget.reasoning_control_last_call["applied"] is True

    # 2. finish_reason="length" -> output_truncated_max_tokens BEFORE JSON parsing, preserves tokens & latency, NEVER leaks CoT!
    secret_cot = "PRIVATE_COT_MUST_NEVER_BE_EXPOSED_OR_PARSED"
    truncated_json = '{"risk_verdict":"proceed_with_caution","flags":["unterminated'

    p_len = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            max_completion_tokens=1024,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: _resp(
                    truncated_json,
                    finish_reason="length",
                    p_tok=410,
                    c_tok=1024,
                    reasoning_content=secret_cot,
                )
            )
        ),
    )
    out_len = p_len.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"symbol": "EURUSD"},
        schema_cls=RiskAnalystOutputSchema,
        fallback_fn=_valid_risk,
    )
    assert out_len.execution_outcome == "deterministic_fallback"
    assert out_len.used_fallback is True
    assert out_len.finish_reason == "length"
    assert out_len.fallback_category == "output_truncated_max_tokens"
    assert out_len.prompt_tokens == 410
    assert out_len.completion_tokens == 1024
    assert out_len.tokens_used == 1434
    assert out_len.latency_ms >= 0.0
    assert p_len.budget.truncated_output_count == 1
    assert secret_cot not in json.dumps(out_len.__dict__)

    # 3. Empty content with private reasoning_content & finish_reason="stop" -> malformed_response, CoT NEVER copied!
    p_cot = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: _resp(None, finish_reason="stop", p_tok=220, c_tok=330, reasoning_content=secret_cot)
            )
        ),
    )
    out_cot = p_cot.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"symbol": "EURUSD"},
        schema_cls=RiskAnalystOutputSchema,
        fallback_fn=_valid_risk,
    )
    assert out_cot.used_fallback is True
    assert out_cot.fallback_category == "malformed_response"
    assert out_cot.tokens_used == 550
    assert secret_cot not in json.dumps(out_cot.__dict__)

    # 4. Malformed JSON with finish_reason="stop" -> schema_validation_failed (not truncated)
    p_bad = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, max_retries=1, min_request_interval_seconds=0.0),
        http_client=httpx.Client(
            transport=httpx.MockTransport(lambda req: _resp("{not valid json", finish_reason="stop", p_tok=200, c_tok=50))
        ),
    )
    out_bad = p_bad.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"symbol": "EURUSD"},
        schema_cls=RiskAnalystOutputSchema,
        fallback_fn=_valid_risk,
    )
    assert out_bad.fallback_category == "schema_validation_failed"
    assert out_bad.finish_reason == "stop"
    assert out_bad.tokens_used == 250


def test_unsupported_reasoning_control_parameters_preserve_safe_payload_and_classify_provider_rejections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Undocumented models never receive chat_template_kwargs/reasoning_budget; provider 400/422 rejections classify clearly."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-reasoning-key-999")

    # 1. Undocumented model drops disable_thinking & reasoning_budget cleanly
    extra1, meta1 = resolve_reasoning_control(
        model="moonshotai/kimi-k3.1-pro",
        mode="disable_thinking",
        reasoning_budget_tokens=None,
        effective_max_tokens=2048,
    )
    assert extra1 == {}
    assert meta1["applied"] is False
    assert meta1["supported"] is False
    assert meta1["fallback_to_default"] is True

    extra2, meta2 = resolve_reasoning_control(
        model="qwen/qwen4-35b-a3b",
        mode="reasoning_budget",
        reasoning_budget_tokens=512,
        effective_max_tokens=2048,
    )
    assert extra2 == {}
    assert meta2["supported"] is False

    extra3, meta3 = resolve_reasoning_control(
        model="qwen/qwen4-35b-a3b",
        mode="bogus_mode",
        reasoning_budget_tokens=None,
        effective_max_tokens=2048,
    )
    assert extra3 == {}
    assert meta3["supported"] is False

    # 2. Verify undocumented model HTTP payload omits chat_template_kwargs completely
    sent: list[dict] = []

    def _capture(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content.decode("utf-8")))
        return _resp(_valid_analyst(), model="moonshotai/kimi-k3.1-pro")

    p_other = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="moonshotai/kimi-k3.1-pro",
            reasoning_mode="disable_thinking",
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_capture)),
    )
    out = p_other.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=_valid_analyst,
    )
    assert out.execution_outcome == "real_nvidia"
    assert "chat_template_kwargs" not in sent[0]
    assert "reasoning_budget" not in sent[0]

    # 3. Provider HTTP 400 rejecting chat_template_kwargs classifies as unsupported_reasoning_parameter (0 retries)
    calls = {"n": 0}

    def _reject_400(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"error": {"message": "Extra inputs are not permitted: chat_template_kwargs"}})

    p_rej = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            reasoning_mode="disable_thinking",
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_reject_400)),
    )
    out_rej = p_rej.complete_structured(
        requested_provider="nvidia_nim",
        system_prompt="sys",
        context_payload={"x": 1},
        schema_cls=MarketAnalystOutputSchema,
        fallback_fn=_valid_analyst,
    )
    assert calls["n"] == 1
    assert out_rej.used_fallback is True
    assert out_rej.fallback_category == "unsupported_reasoning_parameter"


def test_hard_token_budget_reservation_clamping_exhaustion_across_five_agents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Across all 5 agents, pre-call reservation clamps max_tokens and halts before exceeding cycle token budget."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-budget-key-55555")

    assert estimate_prompt_tokens("system", "user") > 64

    sent_max_tokens: list[int] = []
    responses = [
        _valid_analyst(),
        {
            "strategy_name": "breakout",
            "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
            "entry_rule": "Long above prior 20-bar high; short below prior 20-bar low.",
            "exit_rule": "Exit long below prior 10-bar low; exit short above prior 10-bar high.",
            "invalidation_criteria": "Invalidated if OOS net <= 0.",
            "rationale": "Causal Donchian breakout.",
        },
        _valid_risk(),
        {
            "review_verdict": "insufficient_evidence_to_advance",
            "findings": ["Negative OOS."],
            "overfitting_risk": "moderate",
            "unsupported_claims_rejected": [],
            "summary": "Reviewer rejects negative OOS.",
        },
        {
            "decision": "archive_hypothesis_negative_evidence",
            "disagreements": [],
            "next_bounded_experiment": "Archive negative result.",
            "summary": "Coordinator archived negative result.",
        },
    ]
    idx = {"i": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        mt = int(body["max_tokens"])
        sent_max_tokens.append(mt)
        cur = idx["i"]
        idx["i"] += 1
        # Simulate realistic usage: ~700 prompt + ~600 completion = 1300 tokens per call
        return _resp(responses[cur], finish_reason="stop", p_tok=700, c_tok=min(600, mt))

    # Set cycle budget to 4,200 tokens:
    # Call 1: rem=4200 -> succeeds (used=1300, rem=2900)
    # Call 2: rem=2900 -> max_tokens clamped <= 2900 - est_prompt -> succeeds (used=2600, rem=1600)
    # Call 3: rem=1600 -> max_tokens clamped <= 1600 - est_prompt -> succeeds (used=3900, rem=300)
    # Call 4 & 5: rem=300 < est_prompt + 256 -> BLOCKED pre-call with ZERO HTTP requests!
    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            token_budget_per_cycle=4200,
            max_completion_tokens=2048,
            min_completion_tokens=256,
            max_requests_per_cycle=5,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
        storage=storage,
    )

    coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)
    output = coordinator.run_cycle(
        _make_df(160),
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref=r"E:\CONFLUENCE-DATA\market_data\processed\EURUSD_H1_budget.parquet",
        experiment_id="exp-v131-budget-001",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        max_rounds=1,
    )

    # Hard cycle budget NEVER exceeded!
    assert output["api_usage"]["tokens_used"] <= 4200
    assert output["api_usage"]["hard_budget_maintained"] is True
    assert output["api_usage"]["budget_violation_detected"] is False
    assert output["api_usage"]["requests_used"] == len(sent_max_tokens)
    assert len(sent_max_tokens) < 5
    # Verify completion allowance was dynamically reduced below 2048 as remaining budget tightened
    assert any(mt < 2048 for mt in sent_max_tokens)

    # Remaining agents fell back cleanly with budget_exhausted
    msgs = output["messages"]
    exhausted = [m for m in msgs if m["fallback_category"] == "budget_exhausted"]
    assert len(exhausted) == 5 - len(sent_max_tokens)
    assert output["cycle_status"] == "completed_degraded"
    assert output["agent_execution_summary"]["budget_exhausted_count"] == len(exhausted)


def test_provider_usage_exceeding_reserved_allowance_records_violation_and_halts_subsequent_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If provider reports more tokens than reserved/budgeted, record authoritative usage, flag violation, and halt."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-violation-key-777")
    calls = {"n": 0}

    def _overshoot_handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        # Provider unexpectedly reports 5,500 tokens even though cycle budget was 4,000!
        return _resp(_valid_analyst(), finish_reason="stop", p_tok=3500, c_tok=2000)

    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            token_budget_per_cycle=4000,
            max_completion_tokens=1024,
            max_requests_per_cycle=5,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_overshoot_handler)),
        storage=storage,
    )

    coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)
    output = coordinator.run_cycle(
        _make_df(160),
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref=r"E:\CONFLUENCE-DATA\market_data\processed\EURUSD_H1_violation.parquet",
        experiment_id="exp-v131-violation-001",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        max_rounds=1,
    )

    # Exactly 1 HTTP call made; calls 2-5 halted immediately!
    assert calls["n"] == 1
    assert output["api_usage"]["tokens_used"] == 5500  # Authoritative provider usage preserved verbatim!
    assert output["api_usage"]["budget_violation_detected"] is True
    assert output["api_usage"]["hard_budget_maintained"] is False
    assert len(output["api_usage"]["budget_violations"]) == 1
    assert output["degraded"] is True
    assert output["cycle_status"] == "completed_degraded"
    assert output["agent_execution_summary"]["budget_violation_detected"] is True
    assert output["agent_execution_summary"]["real_nvidia_count"] == 1
    assert output["agent_execution_summary"]["budget_exhausted_count"] == 4


def test_parameter_pinning_prevents_llm_override_and_rejects_invalid_pinned_payloads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pinned strategy parameters cannot be altered by Strategy Researcher; free exploration still works when unpinned."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-pin-key-33333")

    # 1. Strict decoding & schema validation tests
    valid_b64 = base64.b64encode(json.dumps({"entry_window": 20, "exit_window": 10, "allow_short": True}).encode()).decode()
    decoded = decode_pinned_params_b64(valid_b64)
    assert validate_pinned_strategy_params("breakout", decoded) == {
        "entry_window": 20,
        "exit_window": 10,
        "allow_short": True,
    }

    with pytest.raises(ValueError, match="Invalid --pin-params-b64"):
        decode_pinned_params_b64("!!!not-valid-base64!!!")
    with pytest.raises(ValueError, match="JSON object"):
        decode_pinned_params_b64(base64.b64encode(b"[1,2,3]").decode())
    with pytest.raises(ValueError, match="Unsupported pinned parameter"):
        validate_pinned_strategy_params("breakout", {"entry_window": 20, "rogue_key": 99})
    with pytest.raises(ValueError, match=">= 2"):
        validate_pinned_strategy_params("breakout", {"entry_window": 1, "exit_window": 10, "allow_short": True})

    # 2. Live-mocked cycle where Agent 2 tries to drift to 35/15/False -> pinned 20/10/True MUST win!
    step_payloads = [
        _valid_analyst(),
        {
            "strategy_name": "breakout",
            "parameters": {"entry_window": 35, "exit_window": 15, "allow_short": False},
            "entry_rule": "Long above prior 35-bar high.",
            "exit_rule": "Exit below prior 15-bar low.",
            "invalidation_criteria": "Invalidated if OOS net <= 0.",
            "rationale": "LLM attempted to widen breakout window.",
        },
        _valid_risk(),
        {
            "review_verdict": "insufficient_evidence_to_advance",
            "findings": ["Negative OOS."],
            "overfitting_risk": "moderate",
            "unsupported_claims_rejected": [],
            "summary": "Reviewer audited exact pinned backtest.",
        },
        {
            "decision": "archive_hypothesis_negative_evidence",
            "disagreements": [],
            "next_bounded_experiment": "Archive negative result.",
            "summary": "Coordinator completed pinned cycle.",
        },
    ]

    def _run_with_pin(pin: dict | None) -> dict:
        call_i = {"i": 0}

        def _h(req: httpx.Request) -> httpx.Response:
            c = call_i["i"]
            call_i["i"] += 1
            return _resp(step_payloads[c], finish_reason="stop", p_tok=250, c_tok=180)

        storage = ResearchStorage(tmp_path / ("pinned" if pin else "free"))
        memory = ResearchMemoryStore(storage)
        provider = NvidiaNimProvider(
            config=NvidiaNimConfig(
                enabled=True,
                allow_external_transmission=True,
                model="qwen/qwen4-35b-a3b",
                token_budget_per_cycle=12000,
                max_requests_per_cycle=5,
                max_retries=1,
                min_request_interval_seconds=0.0,
            ),
            http_client=httpx.Client(transport=httpx.MockTransport(_h)),
            storage=storage,
        )
        coord = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)
        return coord.run_cycle(
            _make_df(160),
            symbol="EURUSD",
            timeframe="H1",
            dataset_ref=r"E:\CONFLUENCE-DATA\market_data\processed\EURUSD_H1_pin.parquet",
            experiment_id="exp-pin-test" if pin else "exp-free-test",
            requested_provider="nvidia_nim",
            model_override="qwen/qwen4-35b-a3b",
            strategy_override="breakout",
            pinned_params=pin,
            max_rounds=1,
        )

    out_pinned = _run_with_pin({"entry_window": 20, "exit_window": 10, "allow_short": True})
    assert out_pinned["backtest_summary"]["strategy_params"] == {
        "entry_window": 20,
        "exit_window": 10,
        "allow_short": True,
    }
    spec_pinned = next(m for m in out_pinned["messages"] if m["role"] == "strategy_researcher")
    assert spec_pinned["structured_payload"]["parameters_pinned"] is True
    assert spec_pinned["structured_payload"]["llm_proposed_parameters_overridden"] == {
        "entry_window": 35,
        "exit_window": 15,
        "allow_short": False,
    }
    assert out_pinned["agent_execution_summary"]["parameters_pinned"] is True

    # 3. Free exploration (pinned_params=None) preserves Agent 2's valid 35/15/False parameters
    out_free = _run_with_pin(None)
    assert out_free["backtest_summary"]["strategy_params"] == {
        "entry_window": 35,
        "exit_window": 15,
        "allow_short": False,
    }
    spec_free = next(m for m in out_free["messages"] if m["role"] == "strategy_researcher")
    assert spec_free["structured_payload"]["parameters_pinned"] is False
    assert out_free["agent_execution_summary"]["parameters_pinned"] is False

    # 4. CLI rejects --pin-params-b64 without --strategy-override cleanly
    ds_storage = ResearchStorage(tmp_path / "cli")
    ds_storage.ensure_structure()
    ds_path = ds_storage.atomic_write_parquet(_make_df(120), "market_data/processed/EURUSD_H1_cli.parquet")
    rc = cli_main(
        [
            "--data-root",
            str(ds_storage.root),
            "run-research-cycle",
            "--dataset-path",
            str(ds_path),
            "--symbol",
            "EURUSD",
            "--timeframe",
            "H1",
            "--pin-params-b64",
            valid_b64,
        ]
    )
    assert rc == 1
