"""CONFLUENCE AI V1.6 Deterministic Experiment Prioritization Engine (Phase E).

NON-NEGOTIABLE SCIENTIFIC & GOVERNANCE INVARIANTS:
  - 100% deterministic, auditable, reproducible heuristic scoring across 10 explicit factors.
  - NEVER uses raw LLM confidence scores as calibrated probabilities.
  - NEVER describes heuristic priority scores as scientifically measured information gain.
  - Exposes the complete itemized factor breakdown for every candidate experiment.
  - Recommendation ONLY: the prioritizer CANNOT authorize execution or issue external grants.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PRIORITY_WEIGHTS: dict[str, float] = {
    "evidence_relevance": 0.18,
    "structural_novelty": 0.16,
    "targeted_failure_mode": 0.16,
    "estimated_research_cost": 0.10,
    "expected_information_value": 0.12,
    "data_quality": 0.10,
    "sample_adequacy": 0.10,
    "instrument_timeframe_diversity": 0.08,
}

PENALTY_WEIGHTS: dict[str, float] = {
    "duplicate_penalty": 0.45,
    "exposure_restriction_penalty": 0.35,
}


@dataclass(frozen=True)
class CandidateExperimentSpec:
    candidate_id: str
    title: str
    symbol: str
    timeframe: str
    strategy_name: str
    direction_mode: str = "bidirectional"
    mutation_type: str = "baseline"
    targeted_failure_codes: list[str] = field(default_factory=list)
    eligible_evidence_count: int = 0
    estimated_tokens: int = 9200
    estimated_requests: int = 5
    provider: str = "local_deterministic"
    bar_count: int = 20000
    zero_spread_bar_pct: float = 0.0
    is_duplicate: bool = False
    has_reconsideration_reason: bool = False
    touches_previously_exposed_window: bool = False
    requires_holdout_unlock: bool = False
    prior_symbol_timeframe_runs: int = 0
    hypothesis_uuid: str | None = None
    exploratory_only: bool = True


@dataclass(frozen=True)
class PrioritizedCandidate:
    candidate_id: str
    title: str
    symbol: str
    timeframe: str
    strategy_name: str
    direction_mode: str
    heuristic_priority_score: float
    recommendation: str  # recommended_for_operator_review | deprioritized | blocked_policy
    authorizes_execution: bool
    llm_confidence_used_as_probability: bool
    factor_scores: dict[str, float]
    weighted_contributions: dict[str, float]
    penalties: dict[str, float]
    blocking_reasons: list[str]
    score_disclaimer: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DeterministicExperimentPrioritizer:
    """Auditable, deterministic heuristic experiment ranker (recommendation only; never grants permission)."""

    SCORE_DISCLAIMER = (
        "Heuristic multi-factor ranking score for operator triage ONLY. It is NOT a scientifically "
        "measured information gain, NOT a calibrated probability of profitability, and NEVER authorizes execution."
    )

    @staticmethod
    def _clamp01(val: float) -> float:
        return round(max(0.0, min(1.0, float(val))), 4)

    @classmethod
    def score_candidate(cls, cand: CandidateExperimentSpec) -> PrioritizedCandidate:
        blocking: list[str] = []
        if cand.requires_holdout_unlock:
            blocking.append("Requires locked protected holdout unlock (prohibited during exploratory research).")
        if cand.is_duplicate and not cand.has_reconsideration_reason:
            blocking.append("Duplicate experiment without documented reconsideration reason.")

        # 1. Evidence relevance (bounded by eligible verified references, never raw LLM confidence!)
        f_evidence = cls._clamp01(min(cand.eligible_evidence_count, 5) / 5.0)

        # 2. Structural novelty
        novelty_map = {
            "directional_ablation": 0.90,
            "simulated_stop_loss_addition": 0.85,
            "causal_regime_filter": 0.85,
            "strategy_family_change": 0.80,
            "simulated_take_profit_addition": 0.70,
            "position_sizing_adjustment": 0.55,
            "window_adjustment": 0.40,
            "baseline": 0.35,
        }
        f_novelty = cls._clamp01(novelty_map.get(cand.mutation_type, 0.50))

        # 3. Targeted failure mode specificity
        high_value_codes = {
            "directional_performance_asymmetry",
            "benchmark_underperformance",
            "excessive_drawdown",
            "cost_stress_instability",
            "walk_forward_instability",
            "negative_validation_profitability",
        }
        matched_hv = sum(1 for c in cand.targeted_failure_codes if c in high_value_codes)
        f_failure = cls._clamp01(0.30 + 0.35 * min(matched_hv, 2)) if cand.targeted_failure_codes else 0.15

        # 4. Estimated research cost efficiency (lower token cost -> higher score; local deterministic = 1.0)
        if cand.provider == "local_deterministic" or cand.estimated_tokens <= 0:
            f_cost = 1.0
        else:
            f_cost = cls._clamp01(1.0 - (cand.estimated_tokens / 15000.0))

        # 5. Heuristic expected research utility (higher for structural ablation targeting quantified failure)
        f_info = cls._clamp01(0.5 * f_novelty + 0.5 * f_failure)

        # 6. Data quality (penalizes elevated zero-spread feed artifacts)
        f_quality = cls._clamp01(1.0 - (cand.zero_spread_bar_pct / 50.0))

        # 7. Sample adequacy (multi-year >= 10,000 bars -> 1.0; short windows penalized)
        f_sample = cls._clamp01(cand.bar_count / 10000.0)

        # 8. Instrument & timeframe diversity (penalizes repeated mining of same symbol/tf)
        f_diversity = cls._clamp01(1.0 / (1.0 + 0.35 * max(0, cand.prior_symbol_timeframe_runs)))

        factors = {
            "evidence_relevance": f_evidence,
            "structural_novelty": f_novelty,
            "targeted_failure_mode": f_failure,
            "estimated_research_cost": f_cost,
            "expected_information_value": f_info,
            "data_quality": f_quality,
            "sample_adequacy": f_sample,
            "instrument_timeframe_diversity": f_diversity,
        }

        weighted = {k: round(factors[k] * PRIORITY_WEIGHTS[k], 4) for k in PRIORITY_WEIGHTS}
        gross_score = sum(weighted.values())

        dup_pen = PENALTY_WEIGHTS["duplicate_penalty"] if cand.is_duplicate else 0.0
        exp_pen = (
            PENALTY_WEIGHTS["exposure_restriction_penalty"]
            if (cand.touches_previously_exposed_window or cand.requires_holdout_unlock)
            else 0.0
        )
        penalties = {
            "duplicate_penalty": round(dup_pen, 4),
            "exposure_restriction_penalty": round(exp_pen, 4),
        }

        final_score = 0.0 if blocking else round(max(0.0, min(1.0, gross_score - dup_pen - exp_pen)), 4)
        if blocking:
            rec = "blocked_policy"
        elif final_score >= 0.45:
            rec = "recommended_for_operator_review"
        else:
            rec = "deprioritized"

        return PrioritizedCandidate(
            candidate_id=cand.candidate_id,
            title=cand.title,
            symbol=cand.symbol.upper(),
            timeframe=cand.timeframe.upper(),
            strategy_name=cand.strategy_name,
            direction_mode=cand.direction_mode,
            heuristic_priority_score=final_score,
            recommendation=rec,
            authorizes_execution=False,
            llm_confidence_used_as_probability=False,
            factor_scores=factors,
            weighted_contributions=weighted,
            penalties=penalties,
            blocking_reasons=blocking,
            score_disclaimer=cls.SCORE_DISCLAIMER,
        )

    @classmethod
    def rank_candidates(cls, candidates: list[CandidateExperimentSpec]) -> list[PrioritizedCandidate]:
        scored = [cls.score_candidate(c) for c in candidates]
        # Deterministic sort: unblocked first, highest score first, then candidate_id asc
        scored.sort(
            key=lambda x: (
                1 if x.recommendation == "blocked_policy" else 0,
                -x.heuristic_priority_score,
                x.candidate_id,
            )
        )
        return scored
