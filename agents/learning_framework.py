"""CONFLUENCE AI V1.6 Experimental Plans & Learning-Effectiveness Framework (Phases I, J, K).

NON-NEGOTIABLE SCIENTIFIC INVARIANTS:
  - Phase I four-arm gold ablation plan is documented & schema-validated ONLY — NEVER executed automatically.
  - Explicitly labels post-hoc directional ablations as EXPLORATORY (not independent confirmation).
  - Phase J three-group comparison enforces strict information parity across:
      Group A: Deterministic research (no external AI calls)
      Group B: Five-agent AI WITHOUT persistent memory retrieval
      Group C: Five-agent AI WITH verified adaptive memory, failure taxonomy, lineage, and prioritizer
    Group C NEVER receives validation results inaccessible to Groups A and B!
  - Phase K separates 6 distinct outcome dimensions and reports negative findings transparently.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from agents.strategy_lineage import compute_canonical_experiment_fingerprint, compute_strategy_spec_id
from backtesting import ENGINE_VERSION

ResearchArmGroup = Literal[
    "group_a_deterministic",
    "group_b_ai_no_memory",
    "group_c_ai_verified_memory",
]


def build_four_arm_gold_exploratory_plan() -> dict[str, Any]:
    """Phase I — Predeclared, NOT-executed four-arm exploratory XAUUSD H1 ablation blueprint."""
    dataset_uuid = "01a2b2dd-62da-7753-8baf-6b9eb401984a"
    dataset_sha256 = "26fbd6d8853f407e8f2c5d415f02df3dc8f7bf53d97618db15a319af703f58c7"
    protocol = "chronological_pre_exposure_60_20_20"
    cutoff = "2026-09-28T00:00:00Z"
    cost_model = {
        "spread_mode": "bar_spread",
        "fallback_spread_points": 25.0,
        "slippage_points": 5.0,
        "commission_per_lot_round_turn": 7.0,
    }
    base_risk = {
        "initial_equity": 10000.0,
        "sizing_mode": "fixed_lots",
        "fixed_lots": 0.02,
        "max_drawdown_halt_pct": 30.0,
        "atr_period": 14,
        "stop_loss_atr_mult": None,
        "same_bar_ambiguity_policy": "conservative_stop_first",
    }

    arms_spec = [
        {
            "arm_id": "arm_1_baseline_bidirectional",
            "title": "Arm 1 — Existing Baseline (MA Crossover 20/60 Bidirectional)",
            "mutation_type": "baseline_root",
            "strategy_name": "ma_crossover",
            "strategy_params": {"fast_window": 20, "slow_window": 60, "direction_mode": "bidirectional", "allow_short": True},
            "risk_config": dict(base_risk),
            "status": "not_executed_planned",
            "notes": "Existing V1.5.1/V1.5.3 regression reference (+$1,541.98 combined, -$79.98 train, +$1,571.44 val vs +$2,531.42 benchmark).",
        },
        {
            "arm_id": "arm_2_directional_long_only",
            "title": "Arm 2 — Directional Ablation (MA Crossover 20/60 Long-Only)",
            "mutation_type": "directional_ablation",
            "strategy_name": "ma_crossover",
            "strategy_params": {"fast_window": 20, "slow_window": 60, "direction_mode": "long_only", "allow_short": False},
            "risk_config": dict(base_risk),
            "status": "not_executed_planned",
            "notes": "Exploratory test of removing short entries motivated by observed bidirectional short-leg drag (-$1,429.86). Does NOT guarantee equivalent gain.",
        },
        {
            "arm_id": "arm_3_directional_short_only",
            "title": "Arm 3 — Directional Ablation (MA Crossover 20/60 Short-Only)",
            "mutation_type": "directional_ablation",
            "strategy_name": "ma_crossover",
            "strategy_params": {"fast_window": 20, "slow_window": 60, "direction_mode": "short_only", "allow_short": True},
            "risk_config": dict(base_risk),
            "status": "not_executed_planned",
            "notes": "Isolated short-only behavior compared against cash and simulated passive short benchmark (unmodeled short carry disclosed).",
        },
        {
            "arm_id": "arm_4_long_only_causal_atr_stop",
            "title": "Arm 4 — Risk-Control Modification (MA Crossover 20/60 Long-Only + Predeclared Causal ATR Stop-Loss)",
            "mutation_type": "simulated_stop_loss_addition",
            "strategy_name": "ma_crossover",
            "strategy_params": {"fast_window": 20, "slow_window": 60, "direction_mode": "long_only", "allow_short": False},
            "risk_config": {
                **base_risk,
                "atr_period": 14,
                "stop_loss_atr_mult": "PREDECLARED_TRAINING_ONLY_RULE",
            },
            "predeclared_atr_selection_rule": {
                "atr_period": 14,
                "candidate_multipliers": [2.0, 2.5, 3.0],
                "selection_partition": "training_only_2021-12-27_to_2024-10-25",
                "selection_criterion": "Highest training Calmar-style return/drawdown with >= 50 training trades; fallback 2.5x ATR if tied.",
                "validation_tuning_prohibited": True,
                "stop_loss_is_hypothesis_not_guaranteed_improvement": True,
            },
            "status": "not_executed_planned",
            "notes": "Tests whether a causal Wilder ATR stop-loss alters drawdown vs whipsaw drag; frozen strictly on training partition before validation.",
        },
    ]

    for arm in arms_spec:
        arm["strategy_spec_id"] = compute_strategy_spec_id(
            strategy_name=arm["strategy_name"],
            strategy_params=arm["strategy_params"],
            direction_mode=arm["strategy_params"]["direction_mode"],
            risk_config=arm["risk_config"],
        )
        arm["canonical_experiment_fingerprint"] = compute_canonical_experiment_fingerprint(
            strategy_name=arm["strategy_name"],
            strategy_params=arm["strategy_params"],
            direction_mode=arm["strategy_params"]["direction_mode"],
            engine_version=ENGINE_VERSION,
            dataset_sha256=dataset_sha256,
            symbol="XAUUSD",
            timeframe="H1",
            evaluation_protocol=protocol,
            exclusive_cutoff_utc=cutoff,
            cost_model=cost_model,
            risk_config=arm["risk_config"],
            random_seed=42,
        )

    return {
        "plan_id": "v1.6-plan-xauusd-h1-four-arm-exploratory",
        "execution_status": "not_executed_awaiting_authorization",
        "executed_in_production": False,
        "epistemic_classification": "exploratory_post_hoc_not_independent_confirmation",
        "protected_holdout_locked": True,
        "dataset": {
            "symbol": "XAUUSD",
            "timeframe": "H1",
            "dataset_uuid": dataset_uuid,
            "dataset_sha256": dataset_sha256,
            "evaluation_protocol": protocol,
            "exclusive_cutoff_utc": cutoff,
            "training_bars": 16791,
            "validation_bars": 5597,
            "protected_holdout_bars_locked": 5598,
        },
        "shared_assumptions": {
            "initial_equity_usd": 10000.0,
            "fixed_lots": 0.02,
            "seed": 42,
            "execution_model": "next_bar_open",
            "cost_model": cost_model,
        },
        "arms": arms_spec,
        "epistemic_warning": (
            "EXPLORATORY PLAN ONLY: Motivated by previously evaluated XAUUSD H1 directional asymmetry. "
            "Results cannot be presented as independent profitability confirmation. Protected holdout remains locked."
        ),
    }


@dataclass(frozen=True)
class MatchedResearchProtocolSpec:
    """Shared parity contract enforced identically across Groups A, B, and C (Phase J)."""

    protocol_id: str
    dataset_sha256: str
    symbol: str
    timeframe: str
    evaluation_protocol: str
    exclusive_cutoff_utc: str
    information_availability_barrier_utc: str
    approved_strategy_search_space: dict[str, Any]
    max_candidate_evaluations: int
    initial_equity: float
    fixed_lots: float
    cost_model: dict[str, Any]
    risk_config: dict[str, Any]
    primary_benchmark: str
    predeclared_metrics: list[str]
    protected_holdout_locked: bool = True
    memory_group_validation_leakage_prohibited: bool = True


@dataclass
class GroupTrialTelemetry:
    """Per-run telemetry collected for one arm in Group A, B, or C."""

    group: ResearchArmGroup
    run_id: str
    completed: bool
    degraded: bool
    valid_hypotheses_generated: int = 0
    total_hypotheses_generated: int = 0
    valid_evidence_references: int = 0
    total_evidence_references: int = 0
    schema_compliant_calls: int = 0
    total_agent_calls: int = 0
    evidence_contradictions: int = 0
    duplicate_attempts_avoided: int = 0
    duplicate_attempts_total: int = 0
    repeated_mistakes_count: int = 0
    hypotheses_falsified: int = 0
    hypotheses_tested: int = 0
    confirmed_tokens_used: int = 0
    elapsed_seconds: float = 0.0
    validation_excess_net_usd: float | None = None
    validation_sharpe: float | None = None
    cost_stress_1_5x_net_usd: float | None = None
    independent_prospective_net_usd: float | None = None


def compute_learning_effectiveness_metrics(
    runs: list[GroupTrialTelemetry],
) -> dict[str, Any]:
    """Compute all 14 Phase K metrics while strictly separating the 6 distinct outcome dimensions."""
    groups: tuple[ResearchArmGroup, ...] = (
        "group_a_deterministic",
        "group_b_ai_no_memory",
        "group_c_ai_verified_memory",
    )

    def _safe_rate(num: float, den: float) -> float | None:
        return round((num / den) * 100.0, 2) if den > 0 else None

    by_group: dict[str, Any] = {}
    for grp in groups:
        sub = [r for r in runs if r.group == grp]
        if not sub:
            by_group[grp] = {
                "status": "not_evaluated",
                "run_count": 0,
                "metrics": None,
                "outcome_dimensions": {
                    "application_reliability": "Not evaluated",
                    "analytical_communication": "Not evaluated",
                    "memory_retrieval_quality": "Not evaluated",
                    "research_decision_quality": "Not evaluated",
                    "historical_strategy_performance": "Not evaluated",
                    "independent_prospective_performance": "Not evaluated",
                },
            }
            continue

        tot_runs = len(sub)
        completed_runs = sum(1 for r in sub if r.completed and not r.degraded)
        tot_hyps = sum(r.total_hypotheses_generated for r in sub)
        val_hyps = sum(r.valid_hypotheses_generated for r in sub)
        tot_refs = sum(r.total_evidence_references for r in sub)
        val_refs = sum(r.valid_evidence_references for r in sub)
        tot_calls = sum(r.total_agent_calls for r in sub)
        ok_schema = sum(r.schema_compliant_calls for r in sub)
        tot_contra = sum(r.evidence_contradictions for r in sub)
        dup_avoided = sum(r.duplicate_attempts_avoided for r in sub)
        dup_tot = sum(r.duplicate_attempts_total for r in sub)
        rep_mistakes = sum(r.repeated_mistakes_count for r in sub)
        falsified = sum(r.hypotheses_falsified for r in sub)
        tested = sum(r.hypotheses_tested for r in sub)
        tot_tokens = sum(r.confirmed_tokens_used for r in sub)
        tot_secs = round(sum(r.elapsed_seconds for r in sub), 2)
        val_excess = [r.validation_excess_net_usd for r in sub if r.validation_excess_net_usd is not None]
        val_sharpe = [r.validation_sharpe for r in sub if r.validation_sharpe is not None]
        c15_vals = [r.cost_stress_1_5x_net_usd for r in sub if r.cost_stress_1_5x_net_usd is not None]
        prosp_vals = [r.independent_prospective_net_usd for r in sub if r.independent_prospective_net_usd is not None]

        valid_outcomes_per_10k_tokens = (
            round((completed_runs / tot_tokens) * 10000.0, 4) if tot_tokens > 0 else None
        )

        metrics = {
            "valid_hypothesis_generation_rate_pct": _safe_rate(val_hyps, tot_hyps),
            "evidence_reference_accuracy_pct": _safe_rate(val_refs, tot_refs),
            "schema_compliance_rate_pct": _safe_rate(ok_schema, tot_calls),
            "contradiction_rate_pct": _safe_rate(tot_contra, tot_calls),
            "duplicate_experiment_avoidance_rate_pct": _safe_rate(dup_avoided, dup_tot),
            "repeated_mistake_frequency": round(rep_mistakes / tot_runs, 4),
            "successful_experiment_completion_rate_pct": _safe_rate(completed_runs, tot_runs),
            "valid_outcomes_per_10k_confirmed_tokens": valid_outcomes_per_10k_tokens,
            "hypothesis_falsification_rate_pct": _safe_rate(falsified, tested),
            "candidate_quality_mean_excess_net_usd": round(sum(val_excess) / len(val_excess), 4) if val_excess else None,
            "benchmark_relative_positive_rate_pct": _safe_rate(sum(1 for v in val_excess if v > 0), len(val_excess)),
            "risk_adjusted_mean_validation_sharpe": round(sum(val_sharpe) / len(val_sharpe), 4) if val_sharpe else None,
            "cost_stress_1_5x_positive_rate_pct": _safe_rate(sum(1 for v in c15_vals if v > 0), len(c15_vals)),
            "research_resource_efficiency": {
                "total_confirmed_tokens": tot_tokens,
                "total_elapsed_seconds": tot_secs,
                "mean_seconds_per_run": round(tot_secs / tot_runs, 2),
            },
        }

        by_group[grp] = {
            "status": "evaluated_offline" if tot_tokens == 0 else "evaluated",
            "run_count": tot_runs,
            "metrics": metrics,
            "outcome_dimensions": {
                "application_reliability": {
                    "completion_rate_pct": metrics["successful_experiment_completion_rate_pct"],
                    "schema_compliance_pct": metrics["schema_compliance_rate_pct"],
                },
                "analytical_communication": {
                    "evidence_reference_accuracy_pct": metrics["evidence_reference_accuracy_pct"],
                    "contradiction_rate_pct": metrics["contradiction_rate_pct"],
                },
                "memory_retrieval_quality": {
                    "duplicate_avoidance_pct": metrics["duplicate_experiment_avoidance_rate_pct"],
                    "repeated_mistake_frequency": metrics["repeated_mistake_frequency"],
                },
                "research_decision_quality": {
                    "valid_hypothesis_rate_pct": metrics["valid_hypothesis_generation_rate_pct"],
                    "hypothesis_falsification_rate_pct": metrics["hypothesis_falsification_rate_pct"],
                },
                "historical_strategy_performance": {
                    "mean_validation_excess_net_usd": metrics["candidate_quality_mean_excess_net_usd"],
                    "cost_stress_1_5x_positive_rate_pct": metrics["cost_stress_1_5x_positive_rate_pct"],
                },
                "independent_prospective_performance": (
                    {"mean_prospective_net_usd": round(sum(prosp_vals) / len(prosp_vals), 4), "sample_runs": len(prosp_vals)}
                    if prosp_vals
                    else "Not evaluated"
                ),
            },
        }

    # Explicit negative-finding transparency comparison between Group C and controls
    comparison_verdict = "Not evaluated"
    g_a = by_group["group_a_deterministic"]
    g_b = by_group["group_b_ai_no_memory"]
    g_c = by_group["group_c_ai_verified_memory"]
    if g_a["run_count"] > 0 and g_b["run_count"] > 0 and g_c["run_count"] > 0:
        c_ex = g_c["metrics"]["candidate_quality_mean_excess_net_usd"]
        a_ex = g_a["metrics"]["candidate_quality_mean_excess_net_usd"]
        b_ex = g_b["metrics"]["candidate_quality_mean_excess_net_usd"]
        if c_ex is not None and a_ex is not None and b_ex is not None:
            if c_ex > a_ex and c_ex > b_ex:
                comparison_verdict = (
                    "Historical validation excess return higher in Group C than controls; "
                    "still requires repeated matched tasks and prospective evidence before claiming adaptive superiority."
                )
            else:
                comparison_verdict = (
                    "Negative / non-superior historical finding: Group C (verified memory) did NOT outperform "
                    "deterministic and/or memory-disabled controls on validation excess return."
                )
        else:
            comparison_verdict = "Insufficient paired validation outcomes to compare groups."

    return {
        "schema_version": "v1.6",
        "groups": by_group,
        "comparison_verdict": comparison_verdict,
        "scientific_discipline_note": (
            "Application reliability, analytical communication, memory retrieval, research decisions, "
            "historical performance, and independent prospective performance are distinct dimensions and MUST NOT be conflated."
        ),
    }


def build_three_group_learning_comparison_blueprint() -> dict[str, Any]:
    """Return the predeclared Phase J three-group comparison protocol (NOT executed in production)."""
    return {
        "framework_id": "v1.6-three-group-learning-comparison",
        "execution_status": "not_executed_awaiting_authorization",
        "groups": [
            {
                "id": "group_a_deterministic",
                "label": "Group A — Deterministic Research Baseline",
                "external_ai_calls": 0,
                "memory_retrieval_enabled": False,
                "candidate_generation": "Bounded deterministic grid / rule sweep over identical search space.",
            },
            {
                "id": "group_b_ai_no_memory",
                "label": "Group B — Five-Agent AI Without Persistent Memory",
                "external_ai_calls": "Identical budget cap to Group C",
                "memory_retrieval_enabled": False,
                "candidate_generation": "Five-agent workflow with persistent memory disabled.",
            },
            {
                "id": "group_c_ai_verified_memory",
                "label": "Group C — Five-Agent AI With Verified Adaptive Memory",
                "external_ai_calls": "Identical budget cap to Group B",
                "memory_retrieval_enabled": True,
                "candidate_generation": "Five-agent workflow + verified adaptive memory, failure taxonomy, lineage, prioritizer.",
            },
        ],
        "parity_guarantees": [
            "Identical historical dataset SHA-256 and physical pre-exposure cutoff.",
            "Identical information availability barrier (Group C CANNOT see validation data inaccessible to Groups A/B).",
            "Identical approved strategy search space and maximum candidate evaluations.",
            "Identical deterministic backtesting engine, risk config, transaction costs, and benchmark definitions.",
            "Identical predeclared evaluation metrics; token cost and wall-clock time tracked separately.",
        ],
        "current_results": compute_learning_effectiveness_metrics([]),
    }
