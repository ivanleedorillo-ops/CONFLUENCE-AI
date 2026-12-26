"""Strict Pydantic v2 schemas for CONFLUENCE AI V1.2 multi-agent outputs, hypotheses, and memory."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

AgentRole = Literal[
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
]

EpistemicLabel = Literal[
    "historical_fact",
    "ai_hypothesis",
    "backtest_result",
    "unverified_assumption",
    "reviewer_finding",
]

ApprovedStrategyName = Literal["buy_and_hold", "ma_crossover", "rsi_signal", "breakout"]
ProviderMode = Literal["local_deterministic", "nvidia_nim"]
AgentExecutionOutcome = Literal[
    "real_nvidia",
    "local_deterministic",
    "deterministic_fallback",
    "no_usable_output",
]
ExternalRequestState = Literal[
    "not_attempted",
    "rejected_before_dispatch",
    "attempted_valid_output",
    "attempted_invalid_output",
    "attempted_interrupted",
]
CycleHealthStatus = Literal["completed", "completed_degraded", "failed"]
EvaluationMode = Literal[
    "regression_70_30",
    "research_60_20_20",
    "chronological_pre_exposure_60_20_20",
]
CycleFinalizationState = Literal[
    "provisional",
    "finalized_completed",
    "finalized_completed_degraded",
    "finalized_incomplete",
    "legacy_untracked",
]
ResearchCompletenessStatus = Literal[
    "provisional_in_progress",
    "completed_cycle",
    "completed_degraded_cycle",
    "incomplete_failed_cycle",
    "legacy_unclassified",
]
AutocorrDirection = Literal["positive", "negative", "near_zero"]
ProfitabilityStatus = Literal["profitable", "unprofitable", "flat"]
BenchmarkComparisonStatus = Literal[
    "outperforms_benchmark_while_profitable",
    "outperforms_benchmark_while_unprofitable",
    "underperforms_benchmark",
    "matches_benchmark",
]
EvaluationStage = Literal[
    "hypothesis_development",
    "in_sample_evaluation",
    "validation_selection",
    "protected_holdout",
    "post_experiment_archival",
    "legacy_unclassified",
]
EvidenceOrigin = Literal[
    "market_data_stats",
    "agent_hypothesis",
    "strategy_specification",
    "pre_backtest_risk",
    "deterministic_backtest",
    "post_backtest_review",
    "coordinator_decision",
    "legacy_unknown",
]
EvidenceClassification = Literal[
    "in_sample_safe",
    "validation_only",
    "holdout_direct",
    "holdout_derived",
    "quarantined_legacy",
]
EvidenceGuardStatus = Literal["passed", "flagged", "contradiction_rejected", "not_applicable"]


class MarketAnalystOutputSchema(BaseModel):
    """Strict validated schema for Agent 1 (Market Analyst) — works for both local & NVIDIA NIM."""

    hypothesis_id: str = Field(..., min_length=3, max_length=80)
    regime_hypothesis: str = Field(..., min_length=3, max_length=120)
    autocorrelation_direction: AutocorrDirection | None = None
    proposed_mechanism: str = Field(..., min_length=10, max_length=600)
    falsification_criteria: str = Field(..., min_length=10, max_length=600)
    recommended_baseline_strategy: ApprovedStrategyName
    supporting_observations: list[str] = Field(default_factory=list)
    explicit_assumptions: list[str] = Field(default_factory=list)
    reason_for_testing: str | None = Field(default=None, max_length=400)
    evidence_references: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(..., min_length=1)
    summary: str = Field(..., min_length=10, max_length=800)
    heuristic_score: float = Field(..., ge=0.0, le=1.0)


class StrategyResearcherOutputSchema(BaseModel):
    """Strict validated schema for Agent 2 (Strategy Researcher) — approved templates ONLY, zero arbitrary code."""

    strategy_name: ApprovedStrategyName
    parameters: dict[str, int | float | bool | str] = Field(default_factory=dict)
    entry_rule: str = Field(..., min_length=10, max_length=500)
    exit_rule: str = Field(..., min_length=10, max_length=500)
    invalidation_criteria: str = Field(..., min_length=10, max_length=500)
    rationale: str = Field(..., min_length=10, max_length=1200)
    evidence_references: list[str] = Field(default_factory=list)


class RiskAnalystOutputSchema(BaseModel):
    """Strict validated schema for Agent 3 (Risk Analyst) pre- and post-backtest critique."""

    risk_verdict: Literal["acceptable_within_test_limits", "proceed_with_caution", "reject_or_revise"]
    flags: list[str] = Field(default_factory=list)
    assumption_challenges: list[str] = Field(default_factory=list)
    recommended_max_lots: float = Field(..., gt=0.0, le=10.0)
    evidence_references: list[str] = Field(default_factory=list)
    summary: str = Field(..., min_length=10, max_length=700)


class BacktestReviewerOutputSchema(BaseModel):
    """Strict validated schema for Agent 4 (Backtest Reviewer) post-simulation audit."""

    review_verdict: Literal[
        "promising_requires_longer_history",
        "insufficient_evidence_to_advance",
        "revise_hypothesis",
        "invalid_methodology",
    ]
    findings: list[str] = Field(default_factory=list)
    oos_profitability_status: ProfitabilityStatus | None = None
    benchmark_comparison_status: BenchmarkComparisonStatus | None = None
    overfitting_risk: Literal["low", "moderate", "high", "critical"]
    unsupported_claims_rejected: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    summary: str = Field(..., min_length=10, max_length=700)


class ResearchCoordinatorOutputSchema(BaseModel):
    """Strict validated schema for Agent 5 (Research Coordinator) synthesis & next bounded step."""

    decision: Literal[
        "archive_hypothesis_negative_evidence",
        "revise_parameters_in_sample_only",
        "retain_for_extended_history_validation",
        "reject_invalid_methodology",
    ]
    disagreements: list[str] = Field(default_factory=list)
    next_bounded_experiment: str = Field(..., min_length=10, max_length=500)
    evidence_references: list[str] = Field(default_factory=list)
    summary: str = Field(..., min_length=10, max_length=1500)


class AgentMessage(BaseModel):
    """Structured, validated envelope emitted by every research agent."""

    agent: str = Field(..., min_length=1, max_length=100)
    role: AgentRole
    task: str = Field(..., min_length=1, max_length=200)
    epistemic_label: EpistemicLabel
    input_references: list[str] = Field(default_factory=list)
    hypothesis_or_result: str = Field(..., min_length=1)
    structured_payload: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(..., ge=0.0, le=1.0)
    score_is_calibrated: bool = False
    score_basis: Literal["heuristic_uncalibrated", "empirically_calibrated"] = "heuristic_uncalibrated"
    uncertainty_notes: list[str] = Field(default_factory=list)
    timestamp_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    experiment_id: str | None = None
    round_number: int = 1
    requested_provider: ProviderMode = "local_deterministic"
    provider_mode: ProviderMode = "local_deterministic"
    requested_model: str = "local-deterministic-v1"
    model_used: str = "local-deterministic-v1"
    execution_outcome: AgentExecutionOutcome = "local_deterministic"
    request_id: str | None = None
    external_request_state: ExternalRequestState = "not_attempted"
    finish_reason: str | None = None
    schema_validation_passed: bool = True
    evidence_validation: dict[str, Any] | None = None
    used_fallback: bool = False
    fallback_category: str | None = None
    fallback_reason: str | None = None
    latency_ms: float = 0.0
    reserved_tokens: int = 0
    effective_max_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tokens_used: int = 0
    http_status: int | None = None
    failure_category: str | None = None
    usage_accounting_basis: str | None = None
    evidence_digest_version: str | None = None
    evidence_digest_id: str | None = None
    disclaimer: str = (
        "Agent output represents a research hypothesis or analytical review — never a verified guarantee of future market returns."
    )

    @field_validator("uncertainty_notes")
    @classmethod
    def ensure_uncertainty_present(cls, value: list[str]) -> list[str]:
        if not value:
            return ["Future market regimes are uncertain and may differ materially from historical samples."]
        return value


class ResearchMemoryEntry(BaseModel):
    """Persistent research evidence record stored on E:\\CONFLUENCE-DATA\\research_memory."""

    schema_version: int = 1
    entry_id: str
    timestamp_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    created_at_utc: str | None = None
    category: Literal[
        "hypothesis",
        "strategy_spec",
        "backtest_outcome",
        "data_quality",
        "risk_review",
        "reviewer_finding",
        "research_decision",
        "verified_observation",
        "infrastructure_failure",
        "strategy_weakness",
        "rejected_hypothesis",
        "validated_lesson",
    ]
    epistemic_label: EpistemicLabel
    agent: str
    agent_id: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    experiment_id: str | None = None
    cycle_id: str | None = None
    job_id: str | None = None
    hypothesis_id: str | None = None
    summary: str
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    score_is_calibrated: bool = False
    outcome_status: Literal["positive", "negative", "inconclusive", "informational"] = "informational"
    provider_mode: ProviderMode = "local_deterministic"
    requested_provider: ProviderMode = "local_deterministic"
    actual_provider: ProviderMode | None = None
    provider: ProviderMode | None = None
    requested_model: str | None = None
    model_used: str = "local-deterministic-v1"
    actual_model: str | None = None
    model: str | None = None
    execution_outcome: AgentExecutionOutcome = "local_deterministic"
    execution_classification: str | None = None
    request_id: str | None = None
    external_request_state: ExternalRequestState = "not_attempted"
    finish_reason: str | None = None
    used_fallback: bool = False
    fallback_category: str | None = None
    fallback_reason: str | None = None
    cycle_status: CycleHealthStatus = "completed"
    cycle_finalization_state: CycleFinalizationState = "legacy_untracked"
    research_completeness: ResearchCompletenessStatus = "legacy_unclassified"
    degraded: bool = False
    latency_ms: float = 0.0
    reserved_tokens: int = 0
    effective_max_tokens: int = 0
    tokens_used: int = 0
    is_holdout_result: bool = False
    derived_from_holdout: bool = False
    dataset_id: str | None = None
    dataset_sha256: str | None = None
    dataset_checksum: str | None = None
    data_period_start_utc: str | None = None
    data_period_end_utc: str | None = None
    source_archive_period: dict[str, str] | None = None
    actual_evidence_period: dict[str, str] | None = None
    training_period: dict[str, str] | None = None
    validation_period: dict[str, str] | None = None
    holdout_period: dict[str, str] | None = None
    evidence_availability_utc: str | None = None
    research_creation_utc: str | None = None
    historical_partition_boundaries: dict[str, Any] | None = None
    evaluation_mode: EvaluationMode = "regression_70_30"
    evaluation_manifest_fingerprint: str | None = None
    exclusive_cutoff_utc: str | None = None
    partition_classification: str | None = None
    evaluation_stage: EvaluationStage = "legacy_unclassified"
    evidence_origin: EvidenceOrigin = "legacy_unknown"
    evidence_classification: EvidenceClassification = "quarantined_legacy"
    parent_evidence_refs: list[str] = Field(default_factory=list)
    derived_evidence_references: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    evidence_validation_status: EvidenceGuardStatus = "not_applicable"
    evidence_contradiction_count: int = 0
    http_status: int | None = None
    failure_category: str | None = None
    experiment_config: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    learning_note: str = (
        "Retained in structured research memory for retrieval-guided hypothesis selection; does not retrain LLM weights."
    )


class MemoryCorrectionRecord(BaseModel):
    """Append-only correction or provenance overlay targeting an immutable historical memory entry."""

    schema_version: int = 1
    correction_id: str
    created_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    target_entry_id: str
    target_experiment_id: str | None = None
    correction_type: Literal[
        "provenance_overlay",
        "evidence_defect_superseded",
        "evidence_ineligible_for_retrieval",
        "incomplete_failed_cycle",
        "degraded_record_quarantined",
        "provider_failure_reclassified",
    ]
    retrieval_eligible: bool = True
    reason: str
    corrected_facts: dict[str, Any] = Field(default_factory=dict)
    reconstructed_provenance: dict[str, Any] = Field(default_factory=dict)
    authoritative_sources: list[str] = Field(default_factory=list)
