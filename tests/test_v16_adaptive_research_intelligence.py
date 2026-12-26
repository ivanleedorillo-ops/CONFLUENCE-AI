"""Comprehensive V1.6 Offline Tests — Phases A through P (Zero External Network / Zero Live Orders)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.adaptive_overview import build_adaptive_research_overview
from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.budget_planner import CycleTokenBudgetPlanner
from agents.evidence_guard import DeterministicEvidenceGuard, build_market_evidence_facts
from agents.failure_taxonomy import (
    ALL_PROVIDER_FAILURE_CLASSES,
    FailureRecognitionEngine,
    classify_provider_failure,
    classify_usage_accounting_basis,
)
from agents.hypothesis_ledger import HypothesisLedgerStore
from agents.learning_framework import (
    GroupTrialTelemetry,
    build_four_arm_gold_exploratory_plan,
    build_three_group_learning_comparison_blueprint,
    compute_learning_effectiveness_metrics,
)
from agents.memory import ResearchMemoryStore
from agents.multiple_testing import (
    TrialRegistryStore,
    compute_deflated_sharpe_ratio,
    compute_holm_adjusted_tests,
    compute_walk_forward_degradation,
    evaluate_parameter_neighborhood_stability,
)
from agents.prioritizer import CandidateExperimentSpec, DeterministicExperimentPrioritizer
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.schemas import BacktestReviewerOutputSchema, MarketAnalystOutputSchema
from agents.strategy_lineage import (
    StrategyLineageRegistry,
    compute_canonical_experiment_fingerprint,
    compute_strategy_spec_id,
)
from agents.worker import BackgroundResearchWorker, derive_completed_agent_outcomes
from backtesting.benchmarks import compute_calmar_ratio, evaluate_benchmark_relative
from backtesting.financing import (
    FinancingScenarioConfig,
    count_rollover_nights,
    evaluate_financing_sensitivity,
)
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.baselines import create_strategy, resolve_direction_mode
from engine.demo import generate_synthetic_demo_ohlcv, run_deterministic_demo
from engine.storage import ResearchStorage


def _make_synthetic_df(n: int = 300, *, trend: float = 0.0005, seed: int = 123) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t0 = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
    ts = [t0 + timedelta(hours=i) for i in range(n)]
    rets = trend + 0.003 * np.sin(np.arange(n) / 14.0) + rng.normal(0.0, 0.0025, n)
    closes = 2000.0 * np.exp(np.cumsum(rets))
    opens = np.concatenate([[2000.0], closes[:-1]])
    highs = np.maximum(opens, closes) + 3.5
    lows = np.minimum(opens, closes) - 3.5
    return pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime(ts, utc=True),
            "open": np.round(opens, 2),
            "high": np.round(highs, 2),
            "low": np.round(lows, 2),
            "close": np.round(closes, 2),
            "tick_volume": np.full(n, 500, dtype=int),
            "real_volume": np.zeros(n, dtype=int),
            "spread": np.full(n, 20, dtype=int),
        }
    )


# ===========================================================================
# Phase A1 & A2: Provider Failure Classification + Planner Terminal Accounting
# ===========================================================================


def test_phase_a1_granular_provider_failure_classification_and_http_502_worker_labeling() -> None:
    """All 12 A1 failure classes resolve accurately; HTTP 502 is NEVER mislabeled invalid_model_output."""
    assert len(ALL_PROVIDER_FAILURE_CLASSES) == 12
    assert classify_provider_failure(http_status=502, fallback_category="server_error") == "provider_http_5xx"
    assert classify_provider_failure(http_status=404, fallback_category="model_not_found") == "provider_http_4xx"
    assert classify_provider_failure(http_status=429, fallback_category="rate_limited") == "rate_limit_rejection"
    assert classify_provider_failure(error_category="dns_resolution_failed") == "connection_failure"
    assert classify_provider_failure(error_category="timeout") == "timeout_unresolved_usage"
    assert classify_provider_failure(is_json_decode_error=True) == "invalid_model_json"
    assert classify_provider_failure(is_schema_validation_error=True) == "schema_rejection"
    assert classify_provider_failure(finish_reason="length") == "truncated_output"
    assert classify_provider_failure(evidence_contradiction_count=1) == "evidence_contradiction"
    assert classify_provider_failure(error_category="budget_exhausted") == "budget_exhausted"
    assert classify_provider_failure(error_category="cancelled") == "operator_cancellation"
    assert classify_provider_failure(error_category="unexpected_boom") == "internal_execution_failure"

    # Reproduce exact V1.5.3 Agent 4 HTTP 502 message shape -> MUST be provider_http_5xx_fallback, NOT invalid_model_output!
    v153_msgs = [
        {"role": "market_analyst", "execution_outcome": "real_nvidia", "schema_validation_passed": True, "used_fallback": False},
        {"role": "strategy_researcher", "execution_outcome": "real_nvidia", "schema_validation_passed": True, "used_fallback": False},
        {"role": "risk_analyst", "execution_outcome": "real_nvidia", "schema_validation_passed": True, "used_fallback": False},
        {
            "role": "backtest_reviewer",
            "execution_outcome": "deterministic_fallback",
            "schema_validation_passed": False,
            "used_fallback": True,
            "fallback_category": "server_error",
            "http_status": 502,
        },
        {"role": "research_coordinator", "execution_outcome": "real_nvidia", "schema_validation_passed": True, "used_fallback": False},
    ]
    completed, details = derive_completed_agent_outcomes(v153_msgs)
    assert details["backtest_reviewer"] == "provider_http_5xx_fallback"
    assert details["backtest_reviewer"] != "invalid_model_output"
    assert "backtest_reviewer" in completed


def test_phase_a2_budget_planner_terminal_accounting_for_http_502_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Attempted agents NEVER stay 'planned' after HTTP 502 or timeout; zero-confirmed HTTP 5xx != authoritative zero."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v16-test-key")
    storage = ResearchStorage(tmp_path)

    # 1. HTTP 502 Bad Gateway -> terminal status='fallback', failure_category='provider_http_5xx',
    #    usage_accounting_basis='zero_confirmed_provider_http_5xx', actual_tokens_authoritative=False!
    def _http_502_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"detail": "Bad Gateway"})

    planner = CycleTokenBudgetPlanner(cycle_token_budget=12000, cycle_request_budget=5)
    client_502 = httpx.Client(transport=httpx.MockTransport(_http_502_handler))
    prov_502 = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            max_retries=1,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            min_request_interval_seconds=0.0,
        ),
        http_client=client_502,
        storage=storage,
    )
    prov_502.set_cycle_budget_planner(planner)

    try:
        out_502 = prov_502.complete_structured(
            requested_provider="nvidia_nim",
            system_prompt="Review backtest.",
            context_payload={"oos_net": 1571.44},
            schema_cls=BacktestReviewerOutputSchema,
            fallback_fn=lambda: {
                "review_verdict": "insufficient_evidence_to_advance",
                "findings": ["Underperformed benchmark."],
                "overfitting_risk": "moderate",
                "evidence_references": ["oos_net=1571.44"],
                "summary": "Deterministic fallback review after HTTP 502.",
            },
            agent_role="backtest_reviewer",
            round_number=1,
        )
    finally:
        client_502.close()

    assert out_502.used_fallback is True
    assert out_502.http_status == 502
    assert out_502.failure_category == "provider_http_5xx"
    assert out_502.usage_accounting_basis == "zero_confirmed_provider_http_5xx"

    plan_dict = planner.to_dict()
    rev_row = next(r for r in plan_dict["agents"] if r["role"] == "backtest_reviewer")
    assert rev_row["status"] == "fallback"
    assert rev_row["status"] != "planned"
    assert rev_row["http_status"] == 502
    assert rev_row["failure_category"] == "provider_http_5xx"
    assert rev_row["dispatch_status"] == "dispatched_http_error"
    assert rev_row["actual_total_tokens"] == 0
    assert rev_row["actual_tokens_authoritative"] is False
    assert rev_row["usage_accounting_basis"] == "zero_confirmed_provider_http_5xx"
    assert rev_row["unused_released_tokens"] == rev_row["conservative_reservation"]
    assert rev_row["request_id"] is not None

    # 2. Transport timeout -> status='timeout_unresolved', unresolved_tokens == reserved, unused_released == 0
    def _timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Simulated timeout")

    planner_to = CycleTokenBudgetPlanner(cycle_token_budget=12000, cycle_request_budget=5)
    client_to = httpx.Client(transport=httpx.MockTransport(_timeout_handler))
    prov_to = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            max_retries=1,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            min_request_interval_seconds=0.0,
        ),
        http_client=client_to,
        storage=storage,
    )
    prov_to.set_cycle_budget_planner(planner_to)
    try:
        prov_to.complete_structured(
            requested_provider="nvidia_nim",
            system_prompt="Analyze market.",
            context_payload={"symbol": "XAUUSD"},
            schema_cls=MarketAnalystOutputSchema,
            fallback_fn=lambda: {
                "hypothesis_id": "HYP-TO-1",
                "regime_hypothesis": "weak_autocorr",
                "proposed_mechanism": "Fallback mechanism after transport timeout.",
                "falsification_criteria": "Falsified if validation net <= 0.",
                "recommended_baseline_strategy": "ma_crossover",
                "evidence_references": ["lag1_return_autocorr=0.0"],
                "limitations": ["Timeout fallback."],
                "summary": "Deterministic fallback after timeout.",
                "heuristic_score": 0.3,
            },
            agent_role="market_analyst",
            round_number=1,
        )
    finally:
        client_to.close()

    ma_row = next(r for r in planner_to.to_dict()["agents"] if r["role"] == "market_analyst")
    assert ma_row["status"] == "timeout_unresolved"
    assert ma_row["failure_category"] == "timeout_unresolved_usage"
    assert ma_row["usage_accounting_basis"] == "unresolved_in_flight_unknown"
    assert ma_row["unresolved_tokens"] == ma_row["conservative_reservation"]
    assert ma_row["unused_released_tokens"] == 0

    # 3. Direct accounting-basis distinction checks
    assert classify_usage_accounting_basis(dispatched=False, http_status=None, tokens_estimated=False, unresolved=False, actual_total_tokens=0) == (
        "authoritative_zero_not_dispatched",
        True,
    )
    assert classify_usage_accounting_basis(dispatched=True, http_status=502, tokens_estimated=False, unresolved=False, actual_total_tokens=0) == (
        "zero_confirmed_provider_http_5xx",
        False,
    )


# ===========================================================================
# Phase A3, A4, A5: Evidence-Ref Integrity, Strengthened Guards, Provenance & Hygiene
# ===========================================================================


def test_phase_a4_evidence_reference_integrity_and_five_new_unsupported_claim_guards() -> None:
    """Reject missing & invented evidence references AND all 5 new unsupported statistical/causal overclaims."""
    near_zero_facts = {
        "autocorr_direction": "near_zero",
        "lag1_return_autocorr": -0.00985,
        "missing_or_unreliable_spread_detected": False,
        "configured_fallback_spread_points": 25.0,
    }
    base_valid = {
        "autocorrelation_direction": "near_zero",
        "regime_hypothesis": "High volatility with near-zero lag-1 autocorrelation.",
        "proposed_mechanism": "Test a causal trend filter as an exploratory benchmark.",
        "summary": "Training partition has near-zero lag-1 autocorrelation.",
        "evidence_references": ["ed-ca95bff24ceb", "lag1_return_autocorr=-0.00985"],
    }

    # Valid passes
    ok_rep = DeterministicEvidenceGuard.validate_market_analyst(
        base_valid, near_zero_facts, authorized_evidence_refs={"ed-ca95bff24ceb", "lag1_return_autocorr=-0.00985"}
    )
    assert ok_rep.passed is True

    # Missing evidence_references rejected
    missing_rep = DeterministicEvidenceGuard.validate_market_analyst(
        {**base_valid, "evidence_references": []}, near_zero_facts
    )
    assert missing_rep.passed is False
    assert any(c.rule_id == "MISSING_EVIDENCE_REFERENCES" for c in missing_rep.contradictions)

    # Invented evidence_reference rejected
    invented_rep = DeterministicEvidenceGuard.validate_market_analyst(
        {**base_valid, "evidence_references": ["fabricated_bloomberg_flow_index=99.9"]},
        near_zero_facts,
        authorized_evidence_refs={"ed-ca95bff24ceb"},
    )
    assert invented_rep.passed is False
    assert any(c.rule_id == "INVENTED_EVIDENCE_REFERENCE" for c in invented_rep.contradictions)

    # 1. Near-zero autocorr supports trend-following over mean-reversion (exact V1.5.3 Agent 2 defect!)
    r1 = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="strategy_researcher",
        payload={
            "rationale": "High-volatility XAUUSD H1 with near-zero lag-1 autocorrelation (-0.00985) supports trend-following over mean-reversion."
        },
        market_facts=near_zero_facts,
    )
    assert r1.passed is False
    assert any(c.rule_id == "NEAR_ZERO_AUTOCORR_CLAIMED_TREND_SUPPORT" for c in r1.contradictions)

    # 2. Near-zero autocorr proves absence of all market predictability
    r2 = DeterministicEvidenceGuard.validate_market_analyst(
        {**base_valid, "summary": "Near-zero lag-1 autocorrelation proves the complete absence of all market predictability."},
        near_zero_facts,
    )
    assert r2.passed is False
    assert any(c.rule_id == "NEAR_ZERO_AUTOCORR_CLAIMED_NO_PREDICTABILITY" for c in r2.contradictions)

    # 3. Breakout failure establishes mean-reversion profitability
    r3 = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="strategy_researcher",
        payload={"rationale": "Breakout failure confirms mean-reversion profitability on this asset."},
        market_facts=near_zero_facts,
    )
    assert r3.passed is False
    assert any(c.rule_id == "BREAKOUT_FAILURE_CONFLATED_WITH_MEAN_REVERSION" for c in r3.contradictions)

    # 4. Positive historical profit establishes future profitability
    r4 = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="research_coordinator",
        payload={"summary": "Positive historical profit establishes future profitability in gold."},
    )
    assert r4.passed is False
    assert any(c.rule_id == "HISTORICAL_PROFIT_CLAIMED_FUTURE_GUARANTEE" for c in r4.contradictions)

    # 5. Removing losing trades guarantees equivalent improvement
    r5 = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="research_coordinator",
        payload={"summary": "Disabling the short leg guarantees an equivalent improvement in a long-only strategy."},
    )
    assert r5.passed is False
    assert any(c.rule_id == "REMOVING_LOSING_TRADES_GUARANTEES_IMPROVEMENT" for c in r5.contradictions)


def test_phase_a3_a5_evidence_period_provenance_degraded_hygiene_and_v153_overlay_idempotency(tmp_path: Path) -> None:
    """Training-only records get actual training period (not archive end); degraded records quarantined individually."""
    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)

    train_p = {"start_utc": "2021-12-27T01:00:00+00:00", "end_utc": "2024-10-25T04:00:00+00:00", "bar_count": "16791"}
    val_p = {"start_utc": "2024-10-25T05:00:00+00:00", "end_utc": "2025-10-08T02:00:00+00:00", "bar_count": "5597"}
    hold_p = {"start_utc": "2025-10-08T03:00:00+00:00", "end_utc": "2026-09-25T22:00:00+00:00", "bar_count": "5598"}

    # Record a training-only clean record + flagged hypothesis + HTTP 502 fallback reviewer in a degraded cycle
    e_hyp = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-19ad1ece6e",
        summary="Flagged hypothesis missing evidence references.",
        provider_mode="nvidia_nim",
        requested_provider="nvidia_nim",
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        evidence_classification="in_sample_safe",
        evidence_validation_status="flagged",
        dataset_sha256="abc123",
        data_period_start_utc="2021-12-27T01:00:00+00:00",
        data_period_end_utc="2026-09-25T22:00:00+00:00",
        training_period=train_p,
        validation_period=val_p,
        holdout_period=hold_p,
        evaluation_mode="chronological_pre_exposure_60_20_20",
    )
    e_risk = mem.record(
        category="risk_review",
        epistemic_label="reviewer_finding",
        agent="risk-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-19ad1ece6e",
        summary="Clean risk review with exact financial units.",
        provider_mode="nvidia_nim",
        requested_provider="nvidia_nim",
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        evidence_classification="in_sample_safe",
        evidence_validation_status="passed",
        evidence_references=["ed-20d9e5f7ea4d"],
        dataset_sha256="abc123",
        data_period_start_utc="2021-12-27T01:00:00+00:00",
        data_period_end_utc="2026-09-25T22:00:00+00:00",
        training_period=train_p,
        validation_period=val_p,
        holdout_period=hold_p,
        evaluation_mode="chronological_pre_exposure_60_20_20",
    )
    e_rev = mem.record(
        category="reviewer_finding",
        epistemic_label="reviewer_finding",
        agent="backtest-reviewer-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-19ad1ece6e",
        summary="Deterministic fallback after HTTP 502.",
        provider_mode="local_deterministic",
        requested_provider="nvidia_nim",
        used_fallback=True,
        fallback_category="server_error",
        http_status=502,
        failure_category="provider_http_5xx",
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        evidence_classification="validation_only",
        evidence_validation_status="passed",
        dataset_sha256="abc123",
        data_period_start_utc="2021-12-27T01:00:00+00:00",
        data_period_end_utc="2026-09-25T22:00:00+00:00",
        training_period=train_p,
        validation_period=val_p,
        holdout_period=hold_p,
        evaluation_mode="chronological_pre_exposure_60_20_20",
    )

    # Training-only actual_evidence_period MUST end at training_period.end_utc (2024-10-25), NOT 2026-09-25!
    assert e_risk.actual_evidence_period is not None
    assert e_risk.actual_evidence_period["end_utc"] == train_p["end_utc"]
    assert e_risk.source_archive_period is not None
    assert e_risk.source_archive_period["end_utc"] == "2026-09-25T22:00:00+00:00"
    assert e_risk.evidence_availability_utc == train_p["end_utc"]

    # Finalizing completed_degraded automatically quarantines flagged hypothesis & fallback reviewer, keeping clean risk_review eligible!
    fin = mem.finalize_cycle_memory(experiment_id="job-19ad1ece6e", terminal_status="completed_degraded", reason="HTTP 502 on reviewer")
    assert fin["overlays_created"] == 2

    # V1.5.3 overlay audit is idempotent
    res1 = mem.apply_v153_targeted_corrections(experiment_id="job-19ad1ece6e")
    res2 = mem.apply_v153_targeted_corrections(experiment_id="job-19ad1ece6e")
    assert res1["overlays_created"] >= 1
    assert res2["overlays_created"] == 0

    # Retrieval with temporal barrier STRICTLY AFTER training end returns ONLY clean e_risk (excludes quarantined e_hyp & validation e_rev!)
    adapt = AdaptiveResearchMemoryEngine(storage)
    got = adapt.retrieve_adaptive_findings(
        symbol="XAUUSD",
        timeframe="H1",
        stage="hypothesis_development",
        exclude_after_evidence_utc=datetime(2024, 10, 26, 0, 0, tzinfo=timezone.utc),
    )
    assert got["eligible_count"] == 1
    assert got["findings"][0]["entry_id"] == e_risk.entry_id
    assert got["compact_digest"]["hypothesis_is_not_verified_fact"] is True


# ===========================================================================
# Phases C, D, E, F: Taxonomy, Hypothesis Ledger, Prioritizer, Strategy Lineage
# ===========================================================================


def test_phase_c_d_e_f_taxonomy_ledger_prioritizer_and_lineage_dag(tmp_path: Path) -> None:
    """Verify separated failure taxonomy, hypothesis lifecycle, deterministic prioritizer, and acyclic lineage DAG."""
    storage = ResearchStorage(tmp_path)

    # Phase C: HTTP 502 infra failure NEVER marks strategy unprofitable; benchmark underperformance is quantitative
    rep_sample = {
        "cycle_status": "completed_degraded",
        "messages": [
            {
                "role": "backtest_reviewer",
                "used_fallback": True,
                "execution_outcome": "deterministic_fallback",
                "http_status": 502,
                "fallback_category": "server_error",
                "fallback_reason": "HTTP 502 Bad Gateway",
                "request_id": "req-502",
            }
        ],
        "backtest_summary": {"metrics": {"net_profit": 1541.98, "max_drawdown_pct": 10.85, "trade_count": 406}, "risk_halted": False},
        "out_of_sample_evaluation": {
            "evaluation_mode": "chronological_pre_exposure_60_20_20",
            "in_sample": {"metrics": {"net_profit": -79.98}},
            "out_of_sample": {"metrics": {"net_profit": 1571.44, "trade_count": 99}},
            "out_of_sample_benchmark": {"metrics": {"net_profit": 2531.42}},
            "anti_leakage_check": {"passed": True},
        },
        "multi_year_report": {
            "combined_training_and_validation": {
                "long_short_breakdown": {"long": {"net_profit_usd": 2971.84}, "short": {"net_profit_usd": -1429.86}}
            }
        },
    }
    sf = FailureRecognitionEngine.analyze_cycle_report(rep_sample, experiment_id="job-test-tax")
    assert "provider_http_5xx" in sf["infrastructure_failure_codes"]
    assert all(not r["affects_strategy_profitability_verdict"] for r in sf["infrastructure_failures"])
    assert "benchmark_underperformance" in sf["quantitative_weakness_codes"]
    assert "directional_performance_asymmetry" in sf["quantitative_weakness_codes"]
    assert "negative_training_profitability" in sf["quantitative_weakness_codes"]

    # Phase D: Hypothesis ledger lifecycle + approval gate
    ledger = HypothesisLedgerStore(storage)
    h = ledger.propose(
        symbol="XAUUSD",
        timeframe="H1",
        parent_experiment_ids=["job-19ad1ece6e"],
        failure_taxonomy_codes=["directional_performance_asymmetry", "benchmark_underperformance"],
        eligible_evidence_references=["ed-20d9e5f7ea4d"],
        proposed_mechanism="Test long-only MA 20/60 ablation to evaluate directional asymmetry without assuming equivalent gain.",
        explicit_assumptions=["Exploratory ablation on already-inspected period; holdout stays locked."],
        falsification_criteria="Falsified if validation fails to exceed passive buy-and-hold or 1.5x cost stress fails.",
        evidence_availability_utc="2024-10-25T04:00:00+00:00",
    )
    assert h.status == "proposed"
    assert h.auto_execute is False
    with pytest.raises(ValueError):
        ledger.transition(h.hypothesis_uuid, new_status="queued", reason="Skip approval")
    h_app = ledger.transition(h.hypothesis_uuid, new_status="approved", reason="Operator approved offline")
    assert h_app.operator_approval_status == "approved"
    h_q = ledger.transition(h.hypothesis_uuid, new_status="queued", reason="Queued after approval")
    h_t = ledger.transition(h.hypothesis_uuid, new_status="tested", reason="Simulation complete", linked_experiment_id="exp-test-1")
    h_f = ledger.transition(h.hypothesis_uuid, new_status="falsified", reason="Trailed benchmark")
    assert h_f.status == "falsified"
    assert ledger.event_count() == 5

    # Phase E: Deterministic prioritizer
    cands = [
        CandidateExperimentSpec(
            candidate_id="cand_dup",
            title="Duplicate without reason",
            symbol="XAUUSD",
            timeframe="H1",
            strategy_name="ma_crossover",
            is_duplicate=True,
            has_reconsideration_reason=False,
        ),
        CandidateExperimentSpec(
            candidate_id="cand_long_ablation",
            title="Long-only ablation",
            symbol="XAUUSD",
            timeframe="H1",
            strategy_name="ma_crossover",
            direction_mode="long_only",
            mutation_type="directional_ablation",
            targeted_failure_codes=["directional_performance_asymmetry"],
            eligible_evidence_count=3,
            provider="local_deterministic",
        ),
    ]
    r_a = DeterministicExperimentPrioritizer.rank_candidates(cands)
    r_b = DeterministicExperimentPrioritizer.rank_candidates(cands)
    assert [x.to_dict() for x in r_a] == [x.to_dict() for x in r_b]
    assert r_a[0].candidate_id == "cand_long_ablation"
    assert r_a[0].authorizes_execution is False
    assert r_a[0].llm_confidence_used_as_probability is False
    assert r_a[1].recommendation == "blocked_policy"

    # Phase F: Strategy lineage DAG + cycle prevention + duplicate prevention
    lin = StrategyLineageRegistry(storage)
    spec_root = compute_strategy_spec_id(strategy_name="ma_crossover", strategy_params={"fast_window": 20, "slow_window": 60}, direction_mode="bidirectional")
    spec_child = compute_strategy_spec_id(strategy_name="ma_crossover", strategy_params={"fast_window": 20, "slow_window": 60}, direction_mode="long_only")
    assert spec_root != spec_child

    fp_root = compute_canonical_experiment_fingerprint(
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 20, "slow_window": 60},
        direction_mode="bidirectional",
        dataset_sha256="sha123",
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_protocol="chronological_pre_exposure_60_20_20",
    )
    fp_child = compute_canonical_experiment_fingerprint(
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 20, "slow_window": 60},
        direction_mode="long_only",
        dataset_sha256="sha123",
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_protocol="chronological_pre_exposure_60_20_20",
    )
    assert fp_root != fp_child

    n1 = lin.record_edge(
        parent_strategy_id=None,
        child_strategy_id=spec_root,
        mutation_type="baseline_root",
        parameter_changes={},
        motivating_evidence_refs=["ed-root"],
        experiment_id="exp-root",
        canonical_experiment_fingerprint=fp_root,
        dataset_sha256="sha123",
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_protocol="chronological_pre_exposure_60_20_20",
    )
    n2 = lin.record_edge(
        parent_strategy_id=spec_root,
        child_strategy_id=spec_child,
        mutation_type="directional_ablation",
        parameter_changes={"direction_mode": "long_only"},
        motivating_evidence_refs=["short_net=-1429.86"],
        experiment_id="exp-child",
        canonical_experiment_fingerprint=fp_child,
        dataset_sha256="sha123",
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_protocol="chronological_pre_exposure_60_20_20",
    )
    assert n1.execution_attempt_id != n2.execution_attempt_id

    # Cycle rejected!
    with pytest.raises(ValueError, match="cycle"):
        lin.record_edge(
            parent_strategy_id=spec_child,
            child_strategy_id=spec_root,
            mutation_type="directional_ablation",
            parameter_changes={},
            motivating_evidence_refs=[],
            experiment_id="exp-cycle",
            canonical_experiment_fingerprint="fp-unique-cycle",
            dataset_sha256="sha123",
            symbol="XAUUSD",
            timeframe="H1",
            evaluation_protocol="chronological_pre_exposure_60_20_20",
        )

    # Unauthorized duplicate rejected; documented reconsideration allowed!
    with pytest.raises(ValueError, match="duplicate"):
        lin.record_edge(
            parent_strategy_id=None,
            child_strategy_id=spec_root,
            mutation_type="baseline_root",
            parameter_changes={},
            motivating_evidence_refs=[],
            experiment_id="exp-dup-no-reason",
            canonical_experiment_fingerprint=fp_root,
            dataset_sha256="sha123",
            symbol="XAUUSD",
            timeframe="H1",
            evaluation_protocol="chronological_pre_exposure_60_20_20",
        )
    dup_ok = lin.record_edge(
        parent_strategy_id=None,
        child_strategy_id=spec_root,
        mutation_type="baseline_root",
        parameter_changes={},
        motivating_evidence_refs=[],
        experiment_id="exp-dup-with-reason",
        canonical_experiment_fingerprint=fp_root,
        dataset_sha256="sha123",
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_protocol="chronological_pre_exposure_60_20_20",
        reconsideration_reason="Regression verification of engine determinism.",
    )
    assert dup_ok.reconsideration_reason == "Regression verification of engine determinism."


# ===========================================================================
# Phases G & H: Directional Strategy Modes & Causal ATR Stop-Loss
# ===========================================================================


def test_phase_g_and_h_directional_modes_conflict_rejection_and_causal_atr_stop() -> None:
    """Verify long_only/short_only/bidirectional, legacy allow_short compat, conflict rejection, and causal ATR stop."""
    df = _make_synthetic_df(320, trend=0.0002, seed=77)
    tester = DeterministicBacktester()

    # Conflict rejection
    with pytest.raises(ValueError, match="Conflicting"):
        resolve_direction_mode({"direction_mode": "long_only", "allow_short": True})
    with pytest.raises(ValueError, match="Conflicting"):
        resolve_direction_mode({"direction_mode": "short_only", "allow_short": False})
    with pytest.raises(ValueError, match="Conflicting"):
        resolve_direction_mode({"direction_mode": "bidirectional", "allow_short": False})
    with pytest.raises(ValueError, match="Invalid direction_mode"):
        resolve_direction_mode({"direction_mode": "both_ways"})

    # Legacy allow_short=True matches explicit bidirectional identically across all 3 signal strategies
    for strat_name, base_p in (
        ("ma_crossover", {"fast_window": 10, "slow_window": 30}),
        ("breakout", {"entry_window": 15, "exit_window": 8}),
        ("rsi_signal", {"window": 14, "oversold": 35.0, "overbought": 65.0, "exit_mid": 50.0}),
    ):
        s_leg = create_strategy(strat_name, {**base_p, "allow_short": True}).generate_signals(df)
        s_bid = create_strategy(strat_name, {**base_p, "direction_mode": "bidirectional"}).generate_signals(df)
        assert s_leg.equals(s_bid)

        s_long = create_strategy(strat_name, {**base_p, "direction_mode": "long_only"}).generate_signals(df)
        s_short = create_strategy(strat_name, {**base_p, "direction_mode": "short_only"}).generate_signals(df)
        assert (s_long >= 0).all()
        assert (s_short <= 0).all()

    # Execute long_only and short_only backtests -> ZERO prohibited directional trades!
    cfg_long = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 10, "slow_window": 30, "direction_mode": "long_only"},
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.02),
    )
    cfg_short = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 10, "slow_window": 30, "direction_mode": "short_only"},
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.02),
    )
    res_long = tester.run(df, cfg_long)
    res_short = tester.run(df, cfg_short)
    assert res_long.trades and all(t.direction == "long" for t in res_long.trades)
    assert res_short.trades and all(t.direction == "short" for t in res_short.trades)

    # Phase H: Causal ATR stop-loss — strictly causal (future mutation after bar k CANNOT alter trades exiting <= bar k)
    rng_sl = np.random.default_rng(999)
    t0_sl = datetime(2024, 2, 1, 0, 0, tzinfo=timezone.utc)
    rets_sl = rng_sl.normal(0.0, 0.006, 260)
    c_sl = 2000.0 * np.exp(np.cumsum(rets_sl))
    o_sl = np.concatenate([[2000.0], c_sl[:-1]])
    df_sl = pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime([t0_sl + timedelta(hours=i) for i in range(260)], utc=True),
            "open": np.round(o_sl, 2),
            "high": np.round(np.maximum(o_sl, c_sl) + 2.5, 2),
            "low": np.round(np.minimum(o_sl, c_sl) - 2.5, 2),
            "close": np.round(c_sl, 2),
            "spread": np.full(260, 20, dtype=int),
            "tick_volume": np.full(260, 100, dtype=int),
            "real_volume": np.zeros(260, dtype=int),
        }
    )
    cfg_sl = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 5, "slow_window": 15, "direction_mode": "long_only"},
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.02, atr_period=14, stop_loss_atr_mult=1.0),
    )
    res_sl_1 = tester.run(df_sl, cfg_sl)
    df_mut = df_sl.copy()
    cut_bar = 180
    df_mut.loc[cut_bar:, ["open", "high", "low", "close"]] *= 1.40
    res_sl_2 = tester.run(df_mut, cfg_sl)

    cut_ts = pd.Timestamp(df_sl["timestamp_utc"].iloc[cut_bar]).tz_convert("UTC").isoformat()
    early_1 = [t.to_dict() for t in res_sl_1.trades if t.exit_time_utc < cut_ts]
    early_2 = [t.to_dict() for t in res_sl_2.trades if t.exit_time_utc < cut_ts]
    assert early_1 == early_2
    assert any(t.exit_reason == "stop_loss" for t in res_sl_1.trades)

    # Gap-through stop & same-bar stop-first ambiguity test on synthetic crash bar
    t0 = datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc)
    gap_df = pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime([t0 + timedelta(hours=i) for i in range(40)], utc=True),
            "open": [2000.0] * 35 + [1950.0, 1950.0, 1950.0, 1950.0, 1950.0],
            "high": [2002.0] * 35 + [2050.0, 1955.0, 1955.0, 1955.0, 1955.0],
            "low": [1998.0] * 35 + [1940.0, 1945.0, 1945.0, 1945.0, 1945.0],
            "close": [2000.0 + i * 0.5 for i in range(35)] + [1950.0, 1950.0, 1950.0, 1950.0, 1950.0],
            "spread": [20] * 40,
            "tick_volume": [100] * 40,
            "real_volume": [0] * 40,
        }
    )
    cfg_gap = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 3, "slow_window": 6, "direction_mode": "long_only"},
        risk_config=RiskConfig(
            initial_equity=10000.0,
            fixed_lots=0.02,
            atr_period=5,
            stop_loss_atr_mult=1.0,
            take_profit_atr_mult=1.0,
        ),
    )
    res_gap = tester.run(gap_df, cfg_gap)
    stop_trades = [t for t in res_gap.trades if t.exit_reason == "stop_loss"]
    assert len(stop_trades) >= 1
    # Gap-down open (1950) MUST fill conservatively at <= 1950, never optimistic stop_loss price!
    assert any(t.exit_price <= 1950.0 for t in stop_trades)


# ===========================================================================
# Phases I, J, K, L, M, N: Plans, Benchmarks, Multiple Testing, Financing
# ===========================================================================


def test_phase_i_j_k_l_m_n_benchmarks_stats_financing_and_learning_framework(tmp_path: Path) -> None:
    """Verify benchmarks, multiple-testing DSR/Holm/trials, financing guards, 4-arm plan, and 3-group metrics."""
    storage = ResearchStorage(tmp_path)
    df = _make_synthetic_df(400, trend=0.0004, seed=99)
    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 10, "slow_window": 30, "direction_mode": "long_only"},
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.02),
    )
    res = DeterministicBacktester().run(df, cfg)

    # Phase L: Benchmark-relative evaluation (passive long, cash, passive short, exposure-matched, Calmar zero-denom)
    bench = evaluate_benchmark_relative(df=df, strategy_result=res, base_config=cfg)
    assert set(bench["benchmarks"].keys()) == {"passive_long", "cash_zero_return", "simulated_passive_short"}
    assert bench["benchmarks"]["cash_zero_return"]["calmar_ratio"] is None
    assert compute_calmar_ratio(10.0, 0.0)[0] is None
    assert compute_calmar_ratio(None, 5.0)[0] is None

    # Phase M: Trial registry separates infra failures from statistical N_trials & blocks holdout tuning
    treg = TrialRegistryStore(storage)
    treg.record_event(event_type="proposed_candidate", symbol="XAUUSD", timeframe="H1", evaluation_protocol="chronological_pre_exposure_60_20_20")
    treg.record_event(event_type="failed_infrastructure_attempt", symbol="XAUUSD", timeframe="H1", evaluation_protocol="chronological_pre_exposure_60_20_20", notes="HTTP 502")
    treg.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="chronological_pre_exposure_60_20_20", strategy_spec_id="strat-1", touches_validation=True)
    treg.record_event(event_type="repeated_regression_check", symbol="XAUUSD", timeframe="H1", evaluation_protocol="chronological_pre_exposure_60_20_20", strategy_spec_id="strat-1")
    with pytest.raises(PermissionError):
        treg.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="chronological_pre_exposure_60_20_20", touches_protected_holdout=True)
    tsum = treg.summarize_counts(symbol="XAUUSD", timeframe="H1")
    assert tsum["statistical_n_trials"] == 1
    assert tsum["counts"]["failed_infrastructure_attempts"] == 1
    assert tsum["counts"]["repeated_regression_checks"] == 1
    assert tsum["counts"]["protected_holdout_queries"] == 0

    # DSR & Holm statistical gating
    rng = np.random.default_rng(42)
    short_dsr = compute_deflated_sharpe_ratio([0.01] * 20, num_evaluated_trials=1)
    assert short_dsr["status"] == "insufficient_evidence"
    no_std_dsr = compute_deflated_sharpe_ratio(rng.normal(0.001, 0.01, 200), num_evaluated_trials=5, cross_trial_sharpe_std=None)
    assert no_std_dsr["status"] == "unavailable"
    ok_dsr = compute_deflated_sharpe_ratio(rng.normal(0.002, 0.01, 200), num_evaluated_trials=3, cross_trial_sharpe_std=0.05)
    assert ok_dsr["status"] == "available" and 0.0 <= ok_dsr["dsr_probability"] <= 1.0

    holm = compute_holm_adjusted_tests({"c1": rng.normal(0.004, 0.01, 80).tolist(), "c2": [0.01] * 10})
    assert holm["status"] == "available"
    by_cid = {r["candidate_id"]: r for r in holm["results"]}
    assert by_cid["c1"]["status"] == "available"
    assert by_cid["c2"]["status"] == "insufficient_evidence"

    wf_deg = compute_walk_forward_degradation({"folds": [{"in_sample_net_profit": -100.0, "out_of_sample_net_profit": 50.0}], "positive_oos_folds": 1})
    assert wf_deg["degradation_ratio"] is None
    stab = evaluate_parameter_neighborhood_stability({"18_55": -50.0, "20_60": 100.0, "22_65": -20.0}, baseline_key="20_60")
    assert stab["knife_edge_warning"] is True

    # Phase N: Financing realism rejects retroactive historical_rate_series without historical data
    with pytest.raises(ValueError, match="retroactively"):
        FinancingScenarioConfig(mode="historical_rate_series", historical_rate_data_available=False).validate()
    evs, bdays = count_rollover_nights("2025-01-01T10:00:00+00:00", "2025-01-02T10:00:00+00:00")  # Wed Jan 1 rollover -> 3x swap
    assert evs == 1 and bdays == 3
    fin_sens = evaluate_financing_sensitivity(res.trades, symbol="XAUUSD")
    assert fin_sens["historical_swap_data_available"] is False
    assert fin_sens["broker_margin_liquidation_modeled"] is False
    assert fin_sens["scenarios"][0]["simulated_financing_pnl_usd"] == 0.0

    # Phase I, J, K: Four-arm plan + 3-group learning metrics (including transparent negative finding!)
    plan4 = build_four_arm_gold_exploratory_plan()
    assert plan4["executed_in_production"] is False
    assert plan4["protected_holdout_locked"] is True
    assert len(plan4["arms"]) == 4

    bp3 = build_three_group_learning_comparison_blueprint()
    assert bp3["execution_status"] == "not_executed_awaiting_authorization"
    assert bp3["current_results"]["comparison_verdict"] == "Not evaluated"

    neg_metrics = compute_learning_effectiveness_metrics(
        [
            GroupTrialTelemetry(group="group_a_deterministic", run_id="a1", completed=True, degraded=False, validation_excess_net_usd=100.0),
            GroupTrialTelemetry(group="group_b_ai_no_memory", run_id="b1", completed=True, degraded=False, confirmed_tokens_used=6000, validation_excess_net_usd=80.0),
            GroupTrialTelemetry(group="group_c_ai_verified_memory", run_id="c1", completed=True, degraded=False, confirmed_tokens_used=6500, validation_excess_net_usd=50.0),
        ]
    )
    assert "Negative / non-superior" in neg_metrics["comparison_verdict"]
    assert neg_metrics["groups"]["group_c_ai_verified_memory"]["outcome_dimensions"]["independent_prospective_performance"] == "Not evaluated"


# ===========================================================================
# Concurrent Memory Access, Emergency Shutdown, Adaptive Overview & Demo Mode
# ===========================================================================


def test_concurrent_memory_access_emergency_shutdown_overview_and_synthetic_demo(tmp_path: Path) -> None:
    """Verify concurrent memory writes, emergency stop, adaptive overview, and zero-credential synthetic demo."""
    storage = ResearchStorage(tmp_path / "conc")
    mem = ResearchMemoryStore(storage)
    errors: list[Exception] = []

    def _writer(idx: int) -> None:
        try:
            mem.record(
                category="verified_observation",
                epistemic_label="historical_fact",
                agent="data-validator",
                symbol="XAUUSD",
                timeframe="H1",
                summary=f"Concurrent observation {idx}",
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(mem.read_all()) == 6

    # Emergency shutdown blocks worker processing cleanly
    worker = BackgroundResearchWorker(storage)
    worker.control("emergency_stop", reason="V1.6 offline emergency drill")
    st = worker.status_snapshot()
    assert st["state"]["emergency_stop"] is True
    assert st["state"]["enabled"] is False
    assert st["state"]["broker_orders_prohibited"] is True

    # Zero-credential synthetic demo runs end-to-end with locked holdout & feeds Adaptive Overview cleanly!
    demo_root = tmp_path / "demo_checkout"
    demo_res = run_deterministic_demo(demo_root, bars=400, seed=42)
    assert demo_res["ok"] is True
    assert demo_res["requires_nvidia_api_key"] is False
    assert demo_res["requires_mt5"] is False
    assert demo_res["protected_holdout_evaluated"] is False
    assert demo_res["cycle_status"] == "completed"

    ov = build_adaptive_research_overview(ResearchStorage(demo_root))
    assert ov["ok"] is True
    assert ov["protected_holdouts_locked"] is True
    assert ov["broker_orders_prohibited"] is True
    assert ov["learning_effectiveness"]["current_results"]["comparison_verdict"] == "Not evaluated"
