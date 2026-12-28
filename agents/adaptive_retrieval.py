"""CONFLUENCE AI V1.6 Adaptive Research Memory Retrieval Engine (Phase B).

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS:
  - Builds directly on ResearchMemoryStore and Compact Evidence Protocol (`cep_v1.5.2`).
  - Resolves append-only correction overlays and individual degraded-cycle quarantines.
  - Strictly enforces instrument/timeframe scope and actual evidence-period temporal boundaries.
  - Excludes protected holdout evidence, validation evidence during hypothesis development,
    and incomplete/provisional/unverified/contradicted findings.
  - Detects overlapping dataset versions and duplicate/superseded conclusions.
  - Ranks eligible evidence deterministically (never using raw LLM confidence as calibrated probability).
  - Explicitly distinguishes AI hypotheses from verified deterministic observations.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from agents.evidence_digest import EVIDENCE_DIGEST_VERSION
from agents.memory import ResearchMemoryStore
from agents.schemas import MemoryCorrectionRecord, ResearchMemoryEntry
from engine.data.market_library import HistoricalMarketLibrary
from engine.storage import ResearchStorage

AdaptiveMemoryCategory = Literal[
    "verified_observation",
    "research_hypothesis",
    "strategy_specification",
    "risk_finding",
    "deterministic_outcome",
    "infrastructure_failure",
    "strategy_weakness",
    "rejected_hypothesis",
    "validated_research_lesson",
    "research_decision",
]

ALL_ADAPTIVE_MEMORY_CATEGORIES: tuple[AdaptiveMemoryCategory, ...] = (
    "verified_observation",
    "research_hypothesis",
    "strategy_specification",
    "risk_finding",
    "deterministic_outcome",
    "infrastructure_failure",
    "strategy_weakness",
    "rejected_hypothesis",
    "validated_research_lesson",
    "research_decision",
)

_CATEGORY_WEIGHTS: dict[str, float] = {
    "verified_observation": 1.00,
    "validated_research_lesson": 0.95,
    "deterministic_outcome": 0.90,
    "risk_finding": 0.85,
    "strategy_weakness": 0.82,
    "rejected_hypothesis": 0.78,
    "strategy_specification": 0.72,
    "research_decision": 0.70,
    "research_hypothesis": 0.55,
    "infrastructure_failure": 0.40,
}


def map_entry_to_adaptive_category(entry: ResearchMemoryEntry) -> AdaptiveMemoryCategory:
    """Map raw ResearchMemoryEntry category/outcome into the 10 explicit Phase B adaptive memory categories."""
    cat = str(entry.category)
    if cat in ("verified_observation", "data_quality"):
        return "verified_observation"
    if cat == "hypothesis":
        return "rejected_hypothesis" if entry.outcome_status == "negative" else "research_hypothesis"
    if cat == "rejected_hypothesis":
        return "rejected_hypothesis"
    if cat == "strategy_spec":
        return "strategy_specification"
    if cat == "risk_review":
        return "risk_finding"
    if cat == "backtest_outcome":
        return "deterministic_outcome"
    if cat == "infrastructure_failure":
        return "infrastructure_failure"
    if cat == "strategy_weakness":
        return "strategy_weakness"
    if cat == "validated_lesson":
        return "validated_research_lesson"
    if cat == "reviewer_finding":
        return "strategy_weakness" if entry.outcome_status == "negative" else "validated_research_lesson"
    if cat == "research_decision":
        return "research_decision"
    return "research_hypothesis"


@dataclass
class RankedAdaptiveFinding:
    entry_id: str
    experiment_id: str | None
    adaptive_category: AdaptiveMemoryCategory
    raw_category: str
    symbol: str | None
    timeframe: str | None
    epistemic_label: str
    is_verified_fact: bool
    summary: str
    actual_evidence_start_utc: str | None
    actual_evidence_end_utc: str | None
    evidence_classification: str
    finalization_state: str
    provider_mode: str
    used_fallback: bool
    relevance_score: float
    ranking_factors: dict[str, float] = field(default_factory=dict)
    overlay_count: int = 0
    dataset_overlap_warning: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AdaptiveResearchMemoryEngine:
    """Structured, overlay-aware, temporally isolated adaptive research retrieval engine."""

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.memory = ResearchMemoryStore(storage)
        self.market_library = HistoricalMarketLibrary(storage)

    @staticmethod
    def _conclusion_fingerprint(entry: ResearchMemoryEntry) -> str:
        norm = " ".join(str(entry.summary or "").lower().split())[:160]
        raw = f"{entry.symbol}|{entry.timeframe}|{entry.category}|{norm}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _detect_dataset_overlaps_for_symbol(self, symbol: str, timeframe: str | None) -> list[str]:
        warnings: list[str] = []
        try:
            audit = self.market_library.audit_cross_dataset_overlaps()
            sym = symbol.upper()
            tf = timeframe.upper() if timeframe else None
            for ov in audit.get("overlaps", []):
                if str(ov.get("symbol", "")).upper() != sym:
                    continue
                if tf and str(ov.get("timeframe", "")).upper() != tf:
                    continue
                warnings.append(str(ov.get("warning") or f"Overlapping dataset versions detected on {sym} {tf or ''}"))
        except Exception:  # noqa: BLE001
            pass
        return warnings

    def retrieve_adaptive_findings(
        self,
        *,
        symbol: str,
        timeframe: str | None = None,
        stage: Literal["hypothesis_development", "post_validation_meta_analysis"] = "hypothesis_development",
        exclude_after_evidence_utc: datetime | None = None,
        exclude_tail_from_utc: datetime | None = None,
        exclude_experiment_id: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Retrieve verified, deduplicated, deterministically ranked adaptive research findings + compact digest."""
        sym = symbol.upper()
        tf = timeframe.upper() if timeframe else None
        allowed_scopes = ("in_sample_safe",) if stage == "hypothesis_development" else ("in_sample_safe", "validation_only")

        entries = self.memory.read_all()
        corrections_by_entry = self.memory.get_effective_corrections_by_entry()
        cycle_finalizations = self.memory.load_cycle_finalizations()
        overlap_warnings = self._detect_dataset_overlaps_for_symbol(sym, tf)

        eligible_ranked: list[RankedAdaptiveFinding] = []
        quarantined_items: list[dict[str, Any]] = []
        seen_fingerprints: set[str] = set()
        duplicate_superseded_count = 0
        excluded_counts: dict[str, int] = {
            "scope_or_holdout": 0,
            "temporal_barrier": 0,
            "tail_overlap": 0,
            "quarantined_or_ineligible": 0,
            "duplicate_or_superseded": 0,
            "symbol_timeframe_mismatch": 0,
        }

        # Scan newest-first so deduplication retains the latest verified conclusion
        for entry in reversed(entries):
            if exclude_experiment_id and entry.experiment_id == exclude_experiment_id:
                continue
            if entry.symbol != sym or (tf is not None and entry.timeframe is not None and entry.timeframe != tf):
                excluded_counts["symbol_timeframe_mismatch"] += 1
                continue

            entry_corrs: list[MemoryCorrectionRecord] = corrections_by_entry.get(entry.entry_id) or []
            eval_res = self.memory.evaluate_record_adaptive_eligibility(
                entry,
                entry_corrections=entry_corrs,
                cycle_finalizations=cycle_finalizations,
                allowed_classifications=allowed_scopes,
            )

            if not eval_res["eligible"]:
                if any(r.startswith("holdout") or r.startswith("incompatible_partition_scope") for r in eval_res["reasons"]):
                    excluded_counts["scope_or_holdout"] += 1
                else:
                    excluded_counts["quarantined_or_ineligible"] += 1
                quarantined_items.append(eval_res)
                continue

            ev_start, ev_end = self.memory._extract_underlying_evidence_bounds_utc(entry, entry_corrs)
            if exclude_tail_from_utc is not None:
                if ev_end is None or ev_end >= exclude_tail_from_utc:
                    excluded_counts["tail_overlap"] += 1
                    continue
            if exclude_after_evidence_utc is not None:
                if entry.evidence.get("historical_decision_available") is False:
                    available = datetime.fromisoformat(entry.evidence_availability_utc or entry.created_at_utc)
                    if available >= exclude_after_evidence_utc:
                        excluded_counts["temporal_barrier"] += 1
                        continue
                if ev_end is None or ev_end >= exclude_after_evidence_utc:
                    excluded_counts["temporal_barrier"] += 1
                    continue

            fp = self._conclusion_fingerprint(entry)
            if fp in seen_fingerprints:
                duplicate_superseded_count += 1
                excluded_counts["duplicate_or_superseded"] += 1
                continue
            seen_fingerprints.add(fp)

            adapt_cat = map_entry_to_adaptive_category(entry)
            is_verified_fact = adapt_cat in ("verified_observation", "deterministic_outcome") and (
                entry.epistemic_label in ("historical_fact", "backtest_result")
            )
            exact_tf_bonus = 0.25 if (tf is not None and entry.timeframe == tf) else 0.10
            cat_weight = _CATEGORY_WEIGHTS.get(adapt_cat, 0.50)
            provenance_score = 0.20 if (entry.dataset_sha256 and entry.evidence_validation_status == "passed") else 0.10
            clean_cycle_bonus = 0.15 if eval_res["finalization_state"] == "finalized_completed" else 0.05
            # Deterministic relevance score (strictly non-probabilistic!)
            total_score = round(cat_weight + exact_tf_bonus + provenance_score + clean_cycle_bonus, 4)

            eligible_ranked.append(
                RankedAdaptiveFinding(
                    entry_id=entry.entry_id,
                    experiment_id=entry.experiment_id,
                    adaptive_category=adapt_cat,
                    raw_category=entry.category,
                    symbol=entry.symbol,
                    timeframe=entry.timeframe,
                    epistemic_label=entry.epistemic_label,
                    is_verified_fact=is_verified_fact,
                    summary=entry.summary[:240],
                    actual_evidence_start_utc=eval_res["actual_evidence_start_utc"],
                    actual_evidence_end_utc=eval_res["actual_evidence_end_utc"],
                    evidence_classification=entry.evidence_classification,
                    finalization_state=eval_res["finalization_state"],
                    provider_mode=entry.provider_mode,
                    used_fallback=entry.used_fallback,
                    relevance_score=total_score,
                    ranking_factors={
                        "category_weight": cat_weight,
                        "timeframe_match": exact_tf_bonus,
                        "provenance_completeness": provenance_score,
                        "cycle_cleanliness": clean_cycle_bonus,
                    },
                    overlay_count=len(entry_corrs),
                    dataset_overlap_warning=overlap_warnings[0] if overlap_warnings else None,
                )
            )

        # Deterministic tie-breaking by (relevance_score desc, actual_evidence_end_utc desc, entry_id asc)
        eligible_ranked.sort(
            key=lambda item: (
                -item.relevance_score,
                item.actual_evidence_end_utc or "",
                item.entry_id,
            )
        )
        selected = eligible_ranked[: max(1, int(limit))]

        digest_payload = {
            "protocol_version": EVIDENCE_DIGEST_VERSION,
            "digest_type": "adaptive_memory_retrieval",
            "symbol": sym,
            "timeframe": tf,
            "stage": stage,
            "hypothesis_is_not_verified_fact": True,
            "dataset_overlap_warnings": overlap_warnings[:3],
            "items": [
                {
                    "ref": f"memory:{f.entry_id}",
                    "cat": f.adaptive_category,
                    "fact": f.is_verified_fact,
                    "scope": f.evidence_classification,
                    "ev_end": f.actual_evidence_end_utc,
                    "score": f.relevance_score,
                    "summary": f.summary[:160],
                }
                for f in selected
            ],
        }
        digest_id = "ed-mem-" + hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:12]
        digest_payload["evidence_id"] = digest_id

        return {
            "symbol": sym,
            "timeframe": tf,
            "stage": stage,
            "eligible_count": len(selected),
            "total_eligible_before_limit": len(eligible_ranked),
            "quarantined_count": len(quarantined_items),
            "duplicate_superseded_count": duplicate_superseded_count,
            "excluded_counts": excluded_counts,
            "dataset_overlap_warnings": overlap_warnings,
            "findings": [f.to_dict() for f in selected],
            "compact_digest": digest_payload,
            "epistemic_note": (
                "AI-generated hypotheses and research summaries are NOT verified historical facts; "
                "only deterministic engine calculations and raw validated dataset statistics carry `is_verified_fact=true`."
            ),
        }

    def summarize_verified_and_quarantined(self) -> dict[str, Any]:
        """Dashboard-ready global summary of verified adaptive memory vs. quarantined/ineligible records."""
        entries = self.memory.read_all()
        corrections_by_entry = self.memory.get_effective_corrections_by_entry()
        cycle_finalizations = self.memory.load_cycle_finalizations()

        verified_in_sample: list[dict[str, Any]] = []
        verified_validation: list[dict[str, Any]] = []
        quarantined: list[dict[str, Any]] = []
        counts_by_adaptive_cat: dict[str, int] = {c: 0 for c in ALL_ADAPTIVE_MEMORY_CATEGORIES}

        for entry in entries:
            corrs = corrections_by_entry.get(entry.entry_id) or []
            cat = map_entry_to_adaptive_category(entry)
            counts_by_adaptive_cat[cat] = counts_by_adaptive_cat.get(cat, 0) + 1

            ev_ins = self.memory.evaluate_record_adaptive_eligibility(
                entry,
                entry_corrections=corrs,
                cycle_finalizations=cycle_finalizations,
                allowed_classifications=("in_sample_safe",),
            )
            ev_val = self.memory.evaluate_record_adaptive_eligibility(
                entry,
                entry_corrections=corrs,
                cycle_finalizations=cycle_finalizations,
                allowed_classifications=("validation_only",),
            )
            item = {
                "entry_id": entry.entry_id,
                "experiment_id": entry.experiment_id,
                "symbol": entry.symbol,
                "timeframe": entry.timeframe,
                "adaptive_category": cat,
                "raw_category": entry.category,
                "partition_scope": entry.evidence_classification,
                "finalization_state": ev_ins["finalization_state"],
                "actual_evidence_end_utc": ev_ins["actual_evidence_end_utc"],
                "summary": entry.summary[:180],
                "provider_mode": entry.provider_mode,
                "used_fallback": entry.used_fallback,
                "overlay_count": len(corrs),
                "reasons": ev_ins["reasons"],
            }
            if ev_ins["eligible"]:
                verified_in_sample.append(item)
            elif ev_val["eligible"]:
                verified_validation.append(item)
            else:
                quarantined.append(item)

        return {
            "total_records": len(entries),
            "verified_hypothesis_eligible_count": len(verified_in_sample),
            "verified_validation_meta_count": len(verified_validation),
            "quarantined_count": len(quarantined),
            "counts_by_adaptive_category": counts_by_adaptive_cat,
            "verified_in_sample_recent": list(reversed(verified_in_sample))[:12],
            "verified_validation_recent": list(reversed(verified_validation))[:12],
            "quarantined_recent": list(reversed(quarantined))[:15],
        }
