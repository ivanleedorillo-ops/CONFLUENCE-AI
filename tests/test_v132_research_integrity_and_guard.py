"""Offline regression tests for CONFLUENCE AI V1.3.2 — Research Integrity & Evidence Guard.

ZERO external NVIDIA HTTP requests are made; all NVIDIA interactions use httpx.MockTransport.
All filesystem state is isolated in pytest tmp_path so historical records are never mutated.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from agents.evidence_guard import (
    DeterministicEvidenceGuard,
    build_backtest_evidence_facts,
    build_market_evidence_facts,
    classify_autocorrelation,
    classify_benchmark_comparison,
    classify_profitability,
)
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.roles import ResearchCoordinatorAgent, StrategyResearcherAgent
from agents.schemas import StrategyResearcherOutputSchema
from backtesting.validation import chronological_three_way_split
from engine.storage import ResearchStorage


def _make_positive_autocorr_df(n: int = 180) -> pd.DataFrame:
    """Create deterministic synthetic EURUSD H1 bars with clear positive lag-1 autocorrelation."""
    ts = pd.date_range("2026-09-28 00:00:00", periods=n, freq="h", tz="UTC")
    # Smooth trending sine wave ensures strong positive lag-1 return autocorrelation (> +0.20)
    t = np.arange(n, dtype=float)
    closes = 1.1000 + 0.015 * np.sin(t / 12.0) + 0.0001 * t
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.maximum(opens, closes) + 0.0008
    lows = np.minimum(opens, closes) - 0.0008
    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "tick_volume": np.full(n, 250, dtype=int),
            "real_volume": np.zeros(n, dtype=int),
            "spread": np.full(n, 10, dtype=int),
        }
    )


def _mock_chat_ok(payload: dict[str, Any], *, p_tok: int = 240, c_tok: int = 160, model: str = "qwen/qwen4-35b-a3b") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "cmpl-v132-offline",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(payload)},
                }
            ],
            "usage": {
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": p_tok + c_tok,
            },
        },
    )


# ---------------------------------------------------------------------------
# Phase A — Strategy Researcher rationale validation & prompt tightening
# ---------------------------------------------------------------------------


def test_strategy_researcher_rationale_valid_overlength_malformed_and_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify valid <= 700 and <= 1200 rationales pass, while > 1200, short, non-string, and missing fail without silent truncation."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v132-mock-key")
    valid_short = StrategyResearcherOutputSchema(
        strategy_name="breakout",
        parameters={"entry_window": 20, "exit_window": 10, "allow_short": True},
        entry_rule="Long when close exceeds prior 20-bar high; short below prior 20-bar low.",
        exit_rule="Exit long below prior 10-bar low; exit short above prior 10-bar high.",
        invalidation_criteria="Invalidate if OOS net profit <= 0 after costs.",
        rationale="Causal Donchian breakout tests directional persistence on EURUSD H1. Entry 20 / exit 10 are locked for baseline parity.",
        evidence_references=["hypothesis:HYP-EURUSD-H1-001", "template:breakout"],
    )
    assert len(valid_short.rationale) <= 700

    valid_near_cap = StrategyResearcherOutputSchema(
        strategy_name="breakout",
        parameters={"entry_window": 20, "exit_window": 10, "allow_short": True},
        entry_rule="Long when close exceeds prior 20-bar high; short below prior 20-bar low.",
        exit_rule="Exit long below prior 10-bar low; exit short above prior 10-bar high.",
        invalidation_criteria="Invalidate if OOS net profit <= 0 after costs.",
        rationale="A" * 1200,
    )
    assert len(valid_near_cap.rationale) == 1200

    # Overlength (> 1200) MUST fail strictly (never silently truncated!)
    with pytest.raises(ValidationError):
        StrategyResearcherOutputSchema(
            strategy_name="breakout",
            parameters={"entry_window": 20, "exit_window": 10, "allow_short": True},
            entry_rule="Long when close exceeds prior 20-bar high.",
            exit_rule="Exit long below prior 10-bar low.",
            invalidation_criteria="Invalidate if OOS <= 0.",
            rationale="B" * 1201,
        )

    # Malformed (non-string) MUST fail
    with pytest.raises(ValidationError):
        StrategyResearcherOutputSchema(
            strategy_name="breakout",
            parameters={},
            entry_rule="Long when close exceeds prior 20-bar high.",
            exit_rule="Exit long below prior 10-bar low.",
            invalidation_criteria="Invalidate if OOS <= 0.",
            rationale={"nested": "not-a-string"},  # type: ignore[arg-type]
        )

    # Missing rationale MUST fail
    with pytest.raises(ValidationError):
        StrategyResearcherOutputSchema.model_validate(
            {
                "strategy_name": "breakout",
                "parameters": {},
                "entry_rule": "Long when close exceeds prior 20-bar high.",
                "exit_rule": "Exit long below prior 10-bar low.",
                "invalidation_criteria": "Invalidate if OOS <= 0.",
            }
        )

    # End-to-end provider rejection -> honest deterministic fallback (zero silent truncation) + compact prompt check
    captured_body: dict[str, Any] = {}

    def _overlength_handler(req: httpx.Request) -> httpx.Response:
        captured_body.update(json.loads(req.content.decode("utf-8")))
        return _mock_chat_ok(
            {
                "strategy_name": "breakout",
                "parameters": {"entry_window": 99, "exit_window": 44, "allow_short": False},
                "entry_rule": "Long when close exceeds prior 20-bar high.",
                "exit_rule": "Exit long below prior 10-bar low.",
                "invalidation_criteria": "Invalidate if OOS <= 0.",
                "rationale": "Overlength model rationale. " * 55,  # > 1200 chars
            }
        )

    storage = ResearchStorage(tmp_path)
    nim = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_overlength_handler)),
        storage=storage,
    )
    df = _make_positive_autocorr_df(120)
    coordinator = ResearchCoordinatorAgent(memory=ResearchMemoryStore(storage), nim_provider=nim)
    analyst_msg = coordinator.analyst.analyze(df, symbol="EURUSD", timeframe="H1", dataset_ref="dataset:test")

    researcher = StrategyResearcherAgent()
    spec_msg = researcher.specify(
        analyst_msg,
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        provider=nim,
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
    )

    assert spec_msg.used_fallback is True
    assert spec_msg.execution_outcome == "deterministic_fallback"
    assert spec_msg.fallback_category == "schema_validation_failed"
    assert spec_msg.schema_validation_passed is False
    # Exact parameter pinning preserved even through fallback!
    assert spec_msg.structured_payload["parameters"] == {"entry_window": 20, "exit_window": 10, "allow_short": True}
    assert spec_msg.structured_payload["parameters_pinned"] is True
    # Prompt tightening verified: 700-char target present and unrelated template defaults omitted from Context when forced to breakout
    sys_msg = captured_body["messages"][0]["content"]
    user_msg = captured_body["messages"][1]["content"]
    assert "700" in sys_msg
    context_json = json.loads(user_msg.split("CONTEXT:", 1)[1])
    assert list(context_json["template_parameters"].keys()) == ["breakout"]
    assert "analyst_digest" in context_json
    assert "proposed_mechanism" not in context_json["analyst_digest"]
    assert spec_msg.reserved_tokens > 0
    assert spec_msg.effective_max_tokens > 0


# ---------------------------------------------------------------------------
# Phase B — Deterministic Evidence Guard unit checks
# ---------------------------------------------------------------------------


def test_evidence_guard_autocorrelation_positive_negative_and_near_zero() -> None:
    """Verify positive, negative, and near-zero autocorrelation classification and contradiction detection."""
    assert classify_autocorrelation(0.058) == ("positive", "directional_persistence")
    assert classify_autocorrelation(-0.058) == ("negative", "mean_reversion")
    assert classify_autocorrelation(0.005) == ("near_zero", "weak_or_noise")

    pos_facts = build_market_evidence_facts(
        {"lag1_return_autocorr": 0.058, "sample_period_volatility": 0.04, "mean_atr_pct_of_price": 0.12, "bar_count": 1537}
    )
    bad_pos_payload = {
        "regime_hypothesis": "short_horizon_mean_reversion",
        "autocorrelation_direction": "negative",
        "proposed_mechanism": "Positive lag-1 autocorrelation implies mean-reverting oscillations.",
        "summary": "EURUSD H1 is mean-reverting with a calibrated probability of 65% and guarantees future returns.",
        "evidence_references": ["dataset:EURUSD_H1"],
    }
    report = DeterministicEvidenceGuard.validate_market_analyst(bad_pos_payload, pos_facts)
    rule_ids = {c.rule_id for c in report.contradictions}
    assert report.status == "contradiction_rejected"
    assert report.passed is False
    assert report.original_output_preserved is True
    assert "AUTOCORR_DIRECTION_MISMATCH" in rule_ids
    assert "POSITIVE_AUTOCORR_LABELED_MEAN_REVERSION" in rule_ids
    assert "UNSUPPORTED_CAUSAL_CLAIM" in rule_ids
    assert "HEURISTIC_MISREPRESENTED_AS_PROBABILITY" in rule_ids
    # Original payload is NEVER silently rewritten
    assert bad_pos_payload["regime_hypothesis"] == "short_horizon_mean_reversion"

    neg_facts = build_market_evidence_facts(
        {"lag1_return_autocorr": -0.075, "sample_period_volatility": 0.05, "mean_atr_pct_of_price": 0.14, "bar_count": 1537}
    )
    bad_neg_payload = {
        "regime_hypothesis": "trend_persistence",
        "autocorrelation_direction": "negative",
        "proposed_mechanism": "Strong directional persistence drives continuation.",
        "summary": "Negative autocorr demonstrates trend persistence.",
        "evidence_references": ["dataset:EURUSD_H1"],
    }
    neg_report = DeterministicEvidenceGuard.validate_market_analyst(bad_neg_payload, neg_facts)
    assert neg_report.status == "contradiction_rejected"
    assert any(c.rule_id == "NEGATIVE_AUTOCORR_LABELED_PERSISTENCE" for c in neg_report.contradictions)


def test_evidence_guard_negative_pnl_benchmark_comparison_and_profitability_conflation() -> None:
    """Verify signed negative P&L comparison (-140.80 vs -235.60) and reject conflation with profitability."""
    assert classify_profitability(-140.80) == "unprofitable"
    assert classify_profitability(45.20) == "profitable"
    assert classify_profitability(0.0) == "flat"

    status, delta = classify_benchmark_comparison(-140.80, -235.60)
    assert status == "outperforms_benchmark_while_unprofitable"
    assert delta == pytest.approx(94.80)

    status_under, delta_under = classify_benchmark_comparison(-300.00, -235.60)
    assert status_under == "underperforms_benchmark"
    assert delta_under == pytest.approx(-64.40)

    bt_facts = build_backtest_evidence_facts(
        full_summary={"metrics": {"net_profit": -323.60, "profit_factor": 0.579, "max_drawdown_pct": 4.22, "win_rate_pct": 29.17, "trade_count": 48}, "risk_halted": False},
        oos_eval={
            "in_sample": {"metrics": {"net_profit": -228.70}},
            "out_of_sample": {"metrics": {"net_profit": -140.80}},
            "out_of_sample_benchmark": {"metrics": {"net_profit": -235.60}},
            "anti_leakage_check": {"passed": True},
        },
        walk_forward={"n_folds": 3, "positive_oos_folds": 0, "mean_oos_net_profit": -110.0},
        cost_sensitivity=[],
    )

    # Case 1: Reversed negative comparison ("underperforms the benchmark" when -140.80 > -235.60)
    reversed_payload = {
        "review_verdict": "insufficient_evidence_to_advance",
        "oos_profitability_status": "unprofitable",
        "benchmark_comparison_status": "underperforms_benchmark",
        "summary": "Breakout underperforms the passive buy-and-hold benchmark out-of-sample (-140.80 vs -235.60).",
        "evidence_references": ["oos_net=-140.80", "benchmark_oos_net=-235.60"],
    }
    rev_report = DeterministicEvidenceGuard.validate_backtest_reviewer(reversed_payload, bt_facts)
    assert rev_report.status == "contradiction_rejected"
    assert any(c.rule_id == "BENCHMARK_COMPARISON_REVERSED" for c in rev_report.contradictions)

    # Case 2: Conflating relative outperformance with profitability
    conflated_payload = {
        "review_verdict": "insufficient_evidence_to_advance",
        "oos_profitability_status": "profitable",
        "benchmark_comparison_status": "outperforms_benchmark_while_profitable",
        "summary": "Strategy beats the benchmark and is profitable out-of-sample, confirming a positive edge.",
        "evidence_references": ["oos_net=-140.80"],
    }
    conf_report = DeterministicEvidenceGuard.validate_backtest_reviewer(conflated_payload, bt_facts)
    conf_rules = {c.rule_id for c in conf_report.contradictions}
    assert conf_report.status == "contradiction_rejected"
    assert "OOS_PROFITABILITY_MISMATCH" in conf_rules
    assert "RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY" in conf_rules

    # Case 3: Accurate scientific statement passes cleanly
    clean_payload = {
        "review_verdict": "insufficient_evidence_to_advance",
        "oos_profitability_status": "unprofitable",
        "benchmark_comparison_status": "outperforms_benchmark_while_unprofitable",
        "summary": "OOS net profit (-140.80 USD) lost less than buy-and-hold (-235.60 USD) but remained unprofitable.",
        "evidence_references": ["oos_net=-140.80", "benchmark_oos_net=-235.60"],
    }
    clean_report = DeterministicEvidenceGuard.validate_backtest_reviewer(clean_payload, bt_facts)
    assert clean_report.status == "passed"
    assert clean_report.passed is True


# ---------------------------------------------------------------------------
# Phase C & D — Research memory provenance, indirect holdout blocking,
# legacy quarantine, 3-way split, and repeated holdout detection
# ---------------------------------------------------------------------------


def test_memory_blocks_direct_indirect_derived_and_legacy_holdout_leakage(tmp_path: Path) -> None:
    """Ensure direct holdout, reviewer/coordinator summaries, derived children, and legacy entries are blocked."""
    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)

    # 1. Inject a raw legacy pre-V1.3.2 JSONL record directly on disk (no evidence_classification field)
    legacy_line = json.dumps(
        {
            "entry_id": "legacy-pre-v132-001",
            "timestamp_utc": "2026-12-25T10:00:00+00:00",
            "category": "hypothesis",
            "epistemic_label": "ai_hypothesis",
            "agent": "market-analyst-agent",
            "symbol": "EURUSD",
            "timeframe": "H1",
            "experiment_id": "exp-legacy",
            "summary": "Legacy entry whose provenance cannot be verified.",
        }
    )
    mem.log_path.parent.mkdir(parents=True, exist_ok=True)
    mem.log_path.write_text(legacy_line + "\n", encoding="utf-8")

    # 2. Record clean in-sample hypothesis
    safe_hyp = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="EURUSD",
        timeframe="H1",
        experiment_id="exp-a",
        summary="In-sample-safe EURUSD H1 market structure hypothesis.",
        evaluation_stage="hypothesis_development",
        evidence_classification="in_sample_safe",
    )
    assert safe_hyp.evidence_classification == "in_sample_safe"
    assert safe_hyp.derived_from_holdout is False

    # 3. Record direct holdout backtest
    bt = mem.record(
        category="backtest_outcome",
        epistemic_label="backtest_result",
        agent="deterministic-backtester",
        symbol="EURUSD",
        timeframe="H1",
        experiment_id="exp-a",
        summary="Holdout OOS net=-140.80 USD.",
        is_holdout_result=True,
    )
    assert bt.evidence_classification == "holdout_direct"
    assert bt.derived_from_holdout is True

    # 4. Record reviewer finding & coordinator decision (indirect holdout prose!)
    rev = mem.record(
        category="reviewer_finding",
        epistemic_label="reviewer_finding",
        agent="backtest-reviewer-agent",
        symbol="EURUSD",
        timeframe="H1",
        experiment_id="exp-a",
        summary="Reviewer noted OOS lost -140.80 USD vs -235.60 benchmark.",
        parent_evidence_refs=[bt.entry_id],
    )
    assert rev.derived_from_holdout is True
    assert rev.evidence_classification == "holdout_derived"

    dec = mem.record(
        category="research_decision",
        epistemic_label="reviewer_finding",
        agent="research-coordinator-agent",
        symbol="EURUSD",
        timeframe="H1",
        experiment_id="exp-a",
        summary="Coordinator archived breakout after -140.80 OOS loss.",
        parent_evidence_refs=[bt.entry_id, rev.entry_id],
    )
    assert dec.derived_from_holdout is True
    assert dec.evidence_classification == "holdout_derived"

    # 5. Record a secondary note whose parent is the holdout-derived reviewer finding -> MUST inherit holdout_derived!
    derived_child = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="EURUSD",
        timeframe="H1",
        experiment_id="exp-a",
        summary="Secondary hypothesis referencing reviewer finding.",
        parent_evidence_refs=[rev.entry_id],
    )
    assert derived_child.derived_from_holdout is True
    assert derived_child.evidence_classification == "holdout_derived"

    # Retrieve with holdout protection + legacy quarantine -> ONLY safe_hyp may pass!
    retrieved, audit = mem.retrieve_prior_findings_with_audit(
        symbol="EURUSD",
        timeframe="H1",
        exclude_holdout=True,
        quarantine_legacy=True,
        exclude_experiment_id="exp-new",
    )
    assert [e.entry_id for e in retrieved] == [safe_hyp.entry_id]
    assert audit["retrieved_count"] == 1
    assert audit["excluded_holdout_direct_count"] == 1
    assert audit["excluded_holdout_derived_count"] == 3  # rev + dec + derived_child
    assert audit["excluded_legacy_quarantined_count"] == 1
    assert audit["excluded_total_count"] == 5
    assert audit["holdout_protection_enforced"] is True
    assert audit["legacy_quarantine_enforced"] is True

    # Verify legacy JSONL line was preserved untouched on disk (never rewritten or deleted!)
    raw_lines = mem.log_path.read_text(encoding="utf-8").splitlines()
    assert raw_lines[0] == legacy_line
    assert len(raw_lines) == 6


def test_chronological_three_way_split_and_repeated_holdout_exposure(tmp_path: Path) -> None:
    """Verify strict chronological 3-way split ordering and repeated holdout inspection warnings."""
    df = _make_positive_autocorr_df(200)
    tr, val, ho = chronological_three_way_split(df, train_ratio=0.60, validation_ratio=0.20)
    assert len(tr) == 120
    assert len(val) == 40
    assert len(ho) == 40
    assert tr["timestamp_utc"].iloc[-1] < val["timestamp_utc"].iloc[0]
    assert val["timestamp_utc"].iloc[-1] < ho["timestamp_utc"].iloc[0]

    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)
    before = mem.assess_dataset_holdout_exposure(
        symbol="EURUSD",
        timeframe="H1",
        dataset_id="ds-eurusd-h1",
        dataset_sha256="abc123sha",
    )
    assert before["prior_holdout_evaluations_count"] == 0
    assert before["holdout_previously_inspected"] is False
    assert before["is_untouched_independent_holdout"] is True
    assert before["warning"] is None

    coordinator = ResearchCoordinatorAgent(memory=mem)
    cycle1 = coordinator.run_cycle(
        df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref="dataset:eurusd-h1",
        dataset_id="ds-eurusd-h1",
        dataset_sha256="abc123sha",
        experiment_id="exp-first-001",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
    )
    assert cycle1["holdout_exposure"]["is_untouched_independent_holdout"] is True
    assert cycle1["evidence_validation_summary"]["passed"] is True
    assert cycle1["cycle_status"] == "completed"
    assert cycle1["degraded"] is False

    # Second run on same dataset MUST detect repeated holdout evaluation and warn honestly!
    cycle2 = coordinator.run_cycle(
        df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref="dataset:eurusd-h1",
        dataset_id="ds-eurusd-h1",
        dataset_sha256="abc123sha",
        experiment_id="exp-second-002",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
    )
    assert cycle2["holdout_exposure"]["holdout_previously_inspected"] is True
    assert cycle2["holdout_exposure"]["is_untouched_independent_holdout"] is False
    assert cycle2["holdout_exposure"]["prior_holdout_evaluations_count"] == 1
    assert any("Repeated holdout evaluation" in w for w in cycle2["research_integrity_warnings"])
    # Second cycle's Market Analyst MUST NOT retrieve Cycle 1's backtest, reviewer, or coordinator records
    assert cycle2["memory_retrieval_audit"]["excluded_holdout_direct_count"] == 1
    assert cycle2["memory_retrieval_audit"]["excluded_holdout_derived_count"] == 2
    assert cycle2["memory_retrieval_audit"]["retrieved_count"] == 3  # hyp, spec, pre-risk only!


# ---------------------------------------------------------------------------
# Full 5-agent Evidence Contradiction & Per-Agent Token Reservation E2E
# ---------------------------------------------------------------------------


def test_five_agent_cycle_distinguishes_transport_success_from_analytical_contradictions_and_persists_reservations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """5/5 HTTP 200 mocked NVIDIA responses with analytical contradictions must mark cycle degraded while preserving original text and per-agent token reservations."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v132-mock-key")
    df = _make_positive_autocorr_df(160)
    call_idx = {"i": 0}

    def _contradictory_nim_handler(req: httpx.Request) -> httpx.Response:
        i = call_idx["i"]
        call_idx["i"] += 1
        if i == 0:
            # Agent 1: Valid schema, HTTP 200, BUT mislabels positive autocorr as mean reversion!
            return _mock_chat_ok(
                {
                    "hypothesis_id": "HYP-CONTRA-001",
                    "regime_hypothesis": "short_horizon_mean_reversion",
                    "autocorrelation_direction": "negative",
                    "proposed_mechanism": "Positive autocorrelation causes mean-reverting snapbacks.",
                    "falsification_criteria": "Falsified if OOS <= 0.",
                    "recommended_baseline_strategy": "breakout",
                    "evidence_references": ["dataset:EURUSD_H1"],
                    "limitations": ["Short sample window."],
                    "summary": "EURUSD H1 shows mean-reverting behavior despite positive autocorrelation.",
                    "heuristic_score": 0.45,
                },
                p_tok=310,
                c_tok=140,
            )
        if i == 1:
            # Agent 2: Valid concise rationale (< 700 chars) + attempts to change pinned params (must stay locked!)
            return _mock_chat_ok(
                {
                    "strategy_name": "breakout",
                    "parameters": {"entry_window": 50, "exit_window": 25, "allow_short": False},
                    "entry_rule": "Long above prior 20-bar high; short below prior 20-bar low.",
                    "exit_rule": "Exit long below prior 10-bar low; exit short above prior 10-bar high.",
                    "invalidation_criteria": "Invalidate if OOS <= 0 after transaction costs.",
                    "rationale": "Locked Donchian 20/10 breakout tests directional legs on EURUSD H1 with causal rolling channels.",
                    "evidence_references": ["hypothesis:HYP-CONTRA-001", "template:breakout"],
                },
                p_tok=280,
                c_tok=150,
            )
        if i == 2:
            # Agent 3: Clean risk critique
            return _mock_chat_ok(
                {
                    "risk_verdict": "proceed_with_caution",
                    "flags": ["no_hard_stop_loss"],
                    "assumption_challenges": ["Modeled spread and 2pt slippage may widen during news."],
                    "recommended_max_lots": 0.05,
                    "evidence_references": ["leverage:1.10x", "slippage_pts:2.0"],
                    "summary": "Pre-backtest audit flags missing hard stop-loss and rollover spread risk.",
                },
                p_tok=330,
                c_tok=130,
            )
        if i == 3:
            # Agent 4: Valid schema, HTTP 200, BUT conflates profitability & claims unsupported causal edge
            return _mock_chat_ok(
                {
                    "review_verdict": "insufficient_evidence_to_advance",
                    "findings": ["Negative OOS profit."],
                    "oos_profitability_status": "profitable",
                    "benchmark_comparison_status": "outperforms_benchmark_while_profitable",
                    "overfitting_risk": "moderate",
                    "unsupported_claims_rejected": [],
                    "evidence_references": ["experiment:exp-contra-001"],
                    "summary": "Strategy is profitable out-of-sample and guarantees future returns.",
                },
                p_tok=360,
                c_tok=150,
            )
        # Agent 5: Clean coordinator
        return _mock_chat_ok(
            {
                "decision": "archive_hypothesis_negative_evidence",
                "disagreements": ["Risk Analyst flagged missing hard stop-loss."],
                "next_bounded_experiment": "Acquire >180 days of unseen EURUSD H1 bars before retesting.",
                "evidence_references": ["hypothesis:HYP-CONTRA-001"],
                "summary": "Archived negative historical evidence; no edge demonstrated out-of-sample.",
            },
            p_tok=390,
            c_tok=160,
        )

    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)
    nim = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            max_completion_tokens=1536,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(_contradictory_nim_handler)),
        storage=storage,
    )
    coordinator = ResearchCoordinatorAgent(memory=mem, nim_provider=nim)
    out = coordinator.run_cycle(
        df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref="dataset:eurusd-h1-contra",
        dataset_id="ds-contra-uuid",
        dataset_sha256="sha256-contra",
        experiment_id="exp-contra-001",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
    )

    # Transport was 5/5 clean HTTP 200 with 0 fallbacks, YET analytical integrity failed -> degraded!
    exec_sum = out["agent_execution_summary"]
    assert exec_sum["real_nvidia_count"] == 5
    assert exec_sum["deterministic_fallback_count"] == 0
    assert exec_sum["transport_clean"] is True
    assert exec_sum["analytical_integrity_passed"] is False
    assert exec_sum["parameters_pinned"] is True
    assert out["cycle_status"] == "completed_degraded"
    assert out["degraded"] is True
    assert "Deterministic Evidence Guard rejected" in (out["degraded_reason"] or "")

    ev_sum = out["evidence_validation_summary"]
    assert ev_sum["status"] == "contradiction_rejected"
    assert ev_sum["total_contradictions"] >= 3
    assert "market_analyst" in ev_sum["flagged_roles"]

    # Original LLM prose MUST be preserved intact on Agent 1 (never silently rewritten!)
    msgs_by_role = {m["role"]: m for m in out["messages"]}
    assert "mean-reverting" in msgs_by_role["market_analyst"]["hypothesis_or_result"].lower()
    assert msgs_by_role["market_analyst"]["evidence_validation"]["original_output_preserved"] is True

    # Pinned params locked despite Agent 2 proposing 50/25
    assert msgs_by_role["strategy_researcher"]["structured_payload"]["parameters"] == {
        "entry_window": 20,
        "exit_window": 10,
        "allow_short": True,
    }
    assert msgs_by_role["strategy_researcher"]["structured_payload"]["llm_proposed_parameters_overridden"] == {
        "entry_window": 50,
        "exit_window": 25,
        "allow_short": False,
    }

    # Per-agent token reservations persisted on every AgentMessage AND on every LLM ResearchMemoryEntry!
    for role in ("market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"):
        assert msgs_by_role[role]["reserved_tokens"] > 0
        assert msgs_by_role[role]["effective_max_tokens"] > 0

    saved_entries = mem.query(experiment_id="exp-contra-001")
    assert len(saved_entries) == 6
    by_cat = {e.category: e for e in saved_entries}
    assert by_cat["hypothesis"].reserved_tokens > 0
    assert by_cat["hypothesis"].evidence_validation_status == "contradiction_rejected"
    assert by_cat["hypothesis"].evidence_contradiction_count >= 2
    assert by_cat["hypothesis"].dataset_id == "ds-contra-uuid"
    assert by_cat["hypothesis"].dataset_sha256 == "sha256-contra"
    assert by_cat["hypothesis"].training_period is not None
    assert by_cat["hypothesis"].validation_period is not None
    assert by_cat["hypothesis"].holdout_period is not None
    assert by_cat["backtest_outcome"].evidence_classification == "holdout_direct"
    assert by_cat["reviewer_finding"].evidence_classification == "holdout_derived"
    assert by_cat["reviewer_finding"].derived_from_holdout is True
    assert by_cat["backtest_outcome"].entry_id in by_cat["reviewer_finding"].parent_evidence_refs
    assert by_cat["research_decision"].evidence_classification == "holdout_derived"
    assert by_cat["research_decision"].derived_from_holdout is True
    assert by_cat["reviewer_finding"].entry_id in by_cat["research_decision"].parent_evidence_refs


def test_real_legacy_memory_log_loads_read_only_and_quarantines_unverified_records() -> None:
    """Verify real historical memory_log.jsonl on E: drive loads cleanly without mutation and quarantines legacy records."""
    real_root = Path(r"E:\CONFLUENCE-DATA")
    log_path = real_root / "research_memory" / "memory_log.jsonl"
    if not log_path.is_file():
        pytest.skip("E:\\CONFLUENCE-DATA research memory log not present in this environment.")

    before_bytes = log_path.read_bytes()
    mem = ResearchMemoryStore(ResearchStorage(real_root))
    entries = mem.read_all()
    assert len(entries) >= 36

    retrieved, audit = mem.retrieve_prior_findings_with_audit(
        symbol="EURUSD",
        timeframe="H1",
        exclude_holdout=True,
        quarantine_legacy=True,
        limit=10,
    )
    # Zero pre-V1.3.2 unverified legacy entries may leak into strategy-generation context!
    assert all(e.evidence_classification != "quarantined_legacy" for e in retrieved)
    assert all(e.is_holdout_result is False and e.derived_from_holdout is False for e in retrieved)
    assert audit["excluded_total_count"] > 0

    # Confirm zero mutation of historical memory log on disk
    assert log_path.read_bytes() == before_bytes

