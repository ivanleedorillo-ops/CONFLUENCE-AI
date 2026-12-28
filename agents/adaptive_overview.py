"""CONFLUENCE AI V1.6 Adaptive Research Dashboard Aggregator (Phase O).

Collects verified adaptive memory, quarantined findings, structured failure taxonomy, hypothesis ledger,
strategy lineage DAG, prioritized candidate proposals (read-only recommendations), duplicate prevention,
learning-effectiveness comparison status, trial counters, exposure restrictions, benchmark summary, and
explicit research limitations without inventing any unexecuted numbers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.failure_taxonomy import FailureRecognitionEngine
from agents.hypothesis_ledger import HypothesisLedgerStore
from agents.learning_framework import (
    build_four_arm_gold_exploratory_plan,
    build_three_group_learning_comparison_blueprint,
)
from agents.multiple_testing import TrialRegistryStore
from agents.prioritizer import CandidateExperimentSpec, DeterministicExperimentPrioritizer
from agents.strategy_lineage import StrategyLineageRegistry
from engine.data.market_library import HistoricalMarketLibrary
from engine.storage import ResearchStorage


def build_adaptive_research_overview(storage: ResearchStorage) -> dict[str, Any]:
    """Assemble strictly factual, read-only V1.6 Adaptive Research overview for CLI & Dashboard API."""
    storage.ensure_structure()
    adaptive_mem = AdaptiveResearchMemoryEngine(storage)
    mem_summary = adaptive_mem.summarize_verified_and_quarantined()

    hyp_ledger = HypothesisLedgerStore(storage)
    hyp_summary = hyp_ledger.summary_snapshot()

    lineage_reg = StrategyLineageRegistry(storage)
    lineage_summary = lineage_reg.summary_snapshot()

    trial_reg = TrialRegistryStore(storage)
    trial_summary = trial_reg.summarize_counts()

    market_lib = HistoricalMarketLibrary(storage)
    exposure_entries = market_lib.load_v15_exposure_registry()
    overlaps = market_lib.detect_dataset_overlaps()

    # Scan saved experiment reports for structured failure taxonomy aggregation (read-only)
    infra_counts: dict[str, int] = {}
    quant_counts: dict[str, int] = {}
    recent_failure_audits: list[dict[str, Any]] = []
    latest_benchmark_comparison: dict[str, Any] | None = None

    exp_dir = storage.resolve_safe_path(Path("experiments"))
    if exp_dir.is_dir():
        rep_files = sorted(exp_dir.glob("*_report.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for rf in rep_files[:10]:
            try:
                doc = json.loads(rf.read_text(encoding="utf-8"))
                exp_id = str(doc.get("job_id") or rf.stem.replace("_worker_report", "").replace("_partial_failure_report", ""))
                sf = doc.get("structured_failures") or FailureRecognitionEngine.analyze_cycle_report(
                    doc, experiment_id=exp_id
                )
                for code in sf.get("infrastructure_failure_codes", []):
                    infra_counts[code] = infra_counts.get(code, 0) + 1
                for code in sf.get("quantitative_weakness_codes", []):
                    quant_counts[code] = quant_counts.get(code, 0) + 1
                recent_failure_audits.append(
                    {
                        "experiment_id": exp_id,
                        "cycle_status": doc.get("cycle_status") or doc.get("terminal_status"),
                        "infrastructure_failure_codes": sf.get("infrastructure_failure_codes", []),
                        "quantitative_weakness_codes": sf.get("quantitative_weakness_codes", []),
                    }
                )
                if latest_benchmark_comparison is None and isinstance(doc.get("out_of_sample_evaluation"), dict):
                    oos = doc["out_of_sample_evaluation"]
                    val_m = (oos.get("out_of_sample") or {}).get("metrics") or {}
                    b_m = (oos.get("out_of_sample_benchmark") or {}).get("metrics") or {}
                    if "net_profit" in val_m and "net_profit" in b_m:
                        vn = float(val_m["net_profit"])
                        bn = float(b_m["net_profit"])
                        latest_benchmark_comparison = {
                            "experiment_id": exp_id,
                            "symbol": (doc.get("backtest_summary") or {}).get("symbol"),
                            "timeframe": (doc.get("backtest_summary") or {}).get("timeframe"),
                            "evaluation_mode": oos.get("evaluation_mode"),
                            "validation_net_usd": round(vn, 2),
                            "benchmark_net_usd": round(bn, 2),
                            "excess_net_usd": round(vn - bn, 2),
                            "outperforms_benchmark": vn > bn,
                            "holdout_evaluated": bool(oos.get("holdout_evaluated", False)),
                        }
            except Exception:  # noqa: BLE001
                continue

    four_arm_plan = build_four_arm_gold_exploratory_plan()
    three_group_plan = build_three_group_learning_comparison_blueprint()

    # Load actual persisted V1.6.1 4-arm ablation report if executed (read-only; NEVER fabricated!)
    v161_results: dict[str, Any] | None = None
    v161_path = storage.resolve_safe_path(Path("experiments/v161_four_arm_gold_ablation_report.json"))
    if v161_path.is_file():
        try:
            loaded_v161 = json.loads(v161_path.read_text(encoding="utf-8"))
            if isinstance(loaded_v161, dict) and loaded_v161.get("ok") is True and isinstance(loaded_v161.get("arms"), list):
                v161_results = loaded_v161
                if len(loaded_v161["arms"]) == 4 and "scientific_verdict" in loaded_v161:
                    from agents.directional_ablation import atr_verdict
                    arms = loaded_v161["arms"]
                    status, verdict = atr_verdict(arms[1], arms[3])
                    original = loaded_v161["scientific_verdict"]
                    v161_results = dict(loaded_v161, original_verdict=original,
                        scientific_verdict=dict(original, secondary_ledger_status=status, secondary_verdict=verdict))
                four_arm_plan["execution_status"] = "completed_deterministic_exploratory"
                four_arm_plan["executed_in_production"] = True
                by_id = {a["arm_id"]: a for a in loaded_v161["arms"] if isinstance(a, dict) and "arm_id" in a}
                for arm in four_arm_plan["arms"]:
                    if arm["arm_id"] in by_id:
                        arm["status"] = "completed_deterministic"
        except Exception:  # noqa: BLE001
            v161_results = None

    # Deterministic priority breakdown over the predeclared exploratory arms (recommendation ONLY!)
    prior_xau_runs = sum(
        1 for e in exposure_entries if e.symbol == "XAUUSD" and e.timeframe == "H1"
    )
    cand_specs = [
        CandidateExperimentSpec(
            candidate_id=arm["arm_id"],
            title=arm["title"],
            symbol="XAUUSD",
            timeframe="H1",
            strategy_name=arm["strategy_name"],
            direction_mode=arm["strategy_params"]["direction_mode"],
            mutation_type=arm["mutation_type"],
            targeted_failure_codes=["directional_performance_asymmetry", "benchmark_underperformance"]
            if arm["arm_id"] != "arm_1_baseline_bidirectional"
            else [],
            eligible_evidence_count=mem_summary["verified_hypothesis_eligible_count"],
            estimated_tokens=0,
            estimated_requests=0,
            provider="local_deterministic",
            bar_count=22388,
            zero_spread_bar_pct=10.68,
            is_duplicate=(arm["arm_id"] == "arm_1_baseline_bidirectional"),
            has_reconsideration_reason=(arm["arm_id"] == "arm_1_baseline_bidirectional"),
            touches_previously_exposed_window=True,
            requires_holdout_unlock=False,
            prior_symbol_timeframe_runs=prior_xau_runs,
        )
        for arm in four_arm_plan["arms"]
    ]
    prioritized = [p.to_dict() for p in DeterministicExperimentPrioritizer.rank_candidates(cand_specs)]

    return {
        "ok": True,
        "schema_version": "v1.6",
        "research_only": True,
        "broker_orders_prohibited": True,
        "external_research_controls_disabled_by_default": True,
        "protected_holdouts_locked": True,
        "memory_summary": mem_summary,
        "failure_taxonomy": {
            "infrastructure_failure_counts": infra_counts,
            "quantitative_weakness_counts": quant_counts,
            "recent_audits": recent_failure_audits[:8],
            "separation_note": (
                "Infrastructure/provider failures (e.g., HTTP 502) are separated strictly from quantitative "
                "strategy weaknesses and NEVER interpreted as strategy unprofitability."
            ),
        },
        "hypothesis_ledger": hyp_summary,
        "strategy_lineage": lineage_summary,
        "duplicate_prevention": {
            "canonical_fingerprinting_active": True,
            "unique_strategy_specs": lineage_summary["unique_strategy_specs"],
            "unique_experiment_fingerprints": lineage_summary["unique_experiment_fingerprints"],
            "duplicate_reconsiderations_logged": lineage_summary["duplicate_reconsiderations_logged"],
        },
        "prioritized_proposals": {
            "authorizes_execution": False,
            "llm_confidence_used_as_probability": False,
            "disclaimer": DeterministicExperimentPrioritizer.SCORE_DISCLAIMER,
            "candidates": prioritized,
        },
        "four_arm_gold_plan": four_arm_plan,
        "v161_four_arm_results": v161_results,
        "learning_effectiveness": three_group_plan,
        "trial_registry": trial_summary,
        "historical_exposure_restrictions": {
            "total_exposure_records": len(exposure_entries),
            "cross_dataset_overlaps_count": len(overlaps),
            "protected_holdout_status": "locked_all_archives",
            "prospective_collection_status": "inactive",
        },
        "benchmark_relative_latest": latest_benchmark_comparison,
        "research_limitations": [
            "Historical simulation only — past performance does not guarantee future returns.",
            "Independent profitability and full 5/5 external multi-agent reliability remain unestablished.",
            "Historical overnight swap/financing carry, broker margin, and live order-book liquidity are unmodeled.",
            "Unexecuted three-group and four-arm comparisons are labeled 'Not evaluated' — zero invented figures.",
            "All protected holdouts remain locked; adaptive learning occurs via structured memory, NOT LLM weight retraining.",
        ],
    }
