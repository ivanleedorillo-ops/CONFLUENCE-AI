"""Phase O — V2.0.0-rc3 Versioned Evidence-Based Research Memory Schema & Sandbox Store.

Preserves production research memory (`65` records / `19` overlays / `2,721` quarantined
observations) completely untouched, while introducing the Phase O evidence schema:

6 Distinct Memory Categories (Section 20.1):
  - `VERIFIED_RESEARCH_FINDING`
  - `REJECTED_HYPOTHESIS`
  - `INCONCLUSIVE_FINDING`
  - `OPERATIONAL_LESSON`
  - `PROPOSED_HYPOTHESIS`
  - `INVALIDATED_FINDING`

7 Distinct Loss Attribution Categories (Section 20.2):
  - `expected_statistical_loss`
  - `strategy_design_weakness`
  - `incorrect_market_assumption`
  - `execution_model_limitation`
  - `data_quality_failure`
  - `risk_management_failure`
  - `operational_failure`

NON-NEGOTIABLE SCIENTIFIC & LEARNING TERMINOLOGY INVARIANTS (Section 20.3-20.5):
  - Proposed hypotheses NEVER masquerade as verified facts.
  - Infrastructure-test trades (e.g. V1.9.2b $12.29 fill) are ALWAYS rejected from strategy learning.
  - Retrieval strictly filters by relevance, simulated decision timestamp (anti-future leakage!),
    permitted dataset scope, valid non-quarantined/non-invalidated classification, and provenance.
  - Explicitly distinguishes application-level evidence memory from LLM model weight fine-tuning
    (NVIDIA model weights are NEVER retrained).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.storage import ResearchStorage

EVIDENCE_MEMORY_SCHEMA_VERSION_V3 = "research-evidence-memory-v3.0"

MemoryCategoryV3 = Literal[
    "VERIFIED_RESEARCH_FINDING",
    "REJECTED_HYPOTHESIS",
    "INCONCLUSIVE_FINDING",
    "OPERATIONAL_LESSON",
    "PROPOSED_HYPOTHESIS",
    "INVALIDATED_FINDING",
]

LossClassificationV3 = Literal[
    "none_applicable",
    "expected_statistical_loss",
    "strategy_design_weakness",
    "incorrect_market_assumption",
    "execution_model_limitation",
    "data_quality_failure",
    "risk_management_failure",
    "operational_failure",
]

AdmissionStatusV3 = Literal[
    "PROPOSED_PENDING_REVIEW",
    "ADMITTED_SANDBOX",
    "REJECTED_ADMISSION",
    "QUARANTINED",
    "INVALIDATED",
]

SourceTypeV3 = Literal[
    "deterministic_backtest",
    "statistical_qualification",
    "operational_audit",
    "mock_agent_proposal",
    "nvidia_agent_proposal",
    "native_demo_pure_ai",
    "native_demo_infrastructure_test",
]

LEARNING_TERMINOLOGY_DISCLOSURE: dict[str, str] = {
    "application_level_memory": "Structured, provenance-tracked JSONL evidence stored locally on disk.",
    "evidence_retrieval": "Causal, scope-filtered lookup of verified findings supplied to agent prompts.",
    "hypothesis_refinement": "Formulating new falsifiable experiments informed by prior verified failures/findings.",
    "strategy_improvement": "Empirical out-of-sample gain demonstrated ONLY by controlled matched comparisons.",
    "model_fine_tuning": "NOT PERFORMED — NVIDIA NIM weights are NEVER retrained by CONFLUENCE AI.",
}


class ResearchEvidenceRecordV3(BaseModel):
    """Exact Phase O Section 20 15-field evidence-based research memory schema."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = EVIDENCE_MEMORY_SCHEMA_VERSION_V3
    memory_proposal_id: str = Field(min_length=4, max_length=64)
    operation_id: str = Field(min_length=4, max_length=128)
    strategy_id: str = Field(min_length=2, max_length=128)
    hypothesis_id: str = Field(min_length=2, max_length=128)
    dataset_provenance: dict[str, Any]
    permitted_temporal_scope: dict[str, str]  # e.g. {"partition": "training", "evidence_available_utc": "..."}
    evidence_references: list[str] = Field(min_length=1)
    verified_metrics: dict[str, Any] = Field(default_factory=dict)
    research_conclusion: str = Field(min_length=5, max_length=1000)
    confidence_limitations: list[str] = Field(min_length=1)
    failure_classification: LossClassificationV3 = "none_applicable"
    applicable_market_conditions: list[str] = Field(default_factory=list)
    invalidation_conditions: list[str] = Field(min_length=1)
    source_type: SourceTypeV3
    category: MemoryCategoryV3
    admission_status: AdmissionStatusV3 = "PROPOSED_PENDING_REVIEW"
    created_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    quarantined: bool = False


def _parse_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except Exception:
        return None


class SandboxEvidenceMemoryStore:
    """Isolated rc3 sandbox memory store verifying admission guards & causal retrieval (NEVER touches production!)."""

    SANDBOX_REL_PATH = Path("research_memory_sandbox/evidence_v3.jsonl")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.SANDBOX_REL_PATH)

    def list_all(self) -> list[ResearchEvidenceRecordV3]:
        if not self._path.is_file():
            return []
        rows: list[ResearchEvidenceRecordV3] = []
        for ln in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                rows.append(ResearchEvidenceRecordV3(**json.loads(ln)))
        return rows

    def admit_sandbox_record(self, record: ResearchEvidenceRecordV3) -> dict[str, Any]:
        """Validate eligibility, reject infrastructure-test contamination, prevent duplicates, and persist."""
        reasons: list[str] = []
        if record.source_type == "native_demo_infrastructure_test":
            reasons.append("infrastructure_test_evidence_excluded_from_strategy_memory")
        if record.category == "VERIFIED_RESEARCH_FINDING" and record.source_type in (
            "mock_agent_proposal",
            "nvidia_agent_proposal",
        ):
            reasons.append("proposed_hypothesis_cannot_masquerade_as_verified_finding")
        if str(record.permitted_temporal_scope.get("partition", "")).lower() in (
            "holdout",
            "final_holdout",
            "protected_holdout",
        ):
            reasons.append("holdout_evidence_cannot_enter_general_research_memory")
        if not record.dataset_provenance.get("dataset_id") and not record.dataset_provenance.get("dataset_sha256"):
            reasons.append("missing_dataset_provenance")

        existing = self.list_all()
        if any(e.memory_proposal_id == record.memory_proposal_id for e in existing):
            return {"admitted": False, "duplicate_prevented": True, "reasons": ["duplicate_memory_proposal_id"]}

        if reasons:
            return {"admitted": False, "duplicate_prevented": False, "reasons": reasons}

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.model_dump(), sort_keys=True) + "\n")
        return {"admitted": True, "duplicate_prevented": False, "reasons": [], "record_id": record.memory_proposal_id}

    def retrieve_causal(
        self,
        *,
        simulated_decision_utc: str,
        permitted_partitions: set[str],
        symbol: str | None = None,
        allowed_categories: set[MemoryCategoryV3] | None = None,
    ) -> dict[str, Any]:
        """Retrieve strictly causal, non-quarantined, non-invalidated, scope-matched evidence."""
        cutoff_dt = _parse_utc(simulated_decision_utc)
        if cutoff_dt is None:
            raise ValueError("Valid simulated_decision_utc ISO timestamp is required.")
        cats = allowed_categories or {
            "VERIFIED_RESEARCH_FINDING",
            "REJECTED_HYPOTHESIS",
            "INCONCLUSIVE_FINDING",
            "OPERATIONAL_LESSON",
        }
        eligible: list[ResearchEvidenceRecordV3] = []
        excluded: list[dict[str, str]] = []

        for rec in self.list_all():
            if rec.quarantined or rec.admission_status == "QUARANTINED":
                excluded.append({"id": rec.memory_proposal_id, "reason": "quarantined"})
                continue
            if rec.category == "INVALIDATED_FINDING" or rec.admission_status == "INVALIDATED":
                excluded.append({"id": rec.memory_proposal_id, "reason": "invalidated"})
                continue
            if rec.category not in cats:
                excluded.append({"id": rec.memory_proposal_id, "reason": f"category_excluded:{rec.category}"})
                continue
            part = str(rec.permitted_temporal_scope.get("partition", ""))
            if part not in permitted_partitions:
                excluded.append({"id": rec.memory_proposal_id, "reason": f"scope_mismatch:{part}"})
                continue
            avail_dt = _parse_utc(rec.permitted_temporal_scope.get("evidence_available_utc"))
            if avail_dt is None or avail_dt > cutoff_dt:
                excluded.append({"id": rec.memory_proposal_id, "reason": "future_dated_evidence_rejected"})
                continue
            if symbol and str(rec.dataset_provenance.get("symbol", "")).upper() not in ("", symbol.upper()):
                excluded.append({"id": rec.memory_proposal_id, "reason": "symbol_mismatch"})
                continue
            eligible.append(rec)

        return {
            "retrieved_count": len(eligible),
            "excluded_count": len(excluded),
            "records": [r.model_dump() for r in eligible],
            "excluded": excluded,
            "learning_terminology": LEARNING_TERMINOLOGY_DISCLOSURE,
        }


def build_rc3_memory_schema_specification() -> dict[str, Any]:
    """Export machine-readable Phase O memory schema specification for archive deliverable #11."""
    return {
        "schema_version": EVIDENCE_MEMORY_SCHEMA_VERSION_V3,
        "pydantic_json_schema": ResearchEvidenceRecordV3.model_json_schema(),
        "memory_categories": [
            "VERIFIED_RESEARCH_FINDING",
            "REJECTED_HYPOTHESIS",
            "INCONCLUSIVE_FINDING",
            "OPERATIONAL_LESSON",
            "PROPOSED_HYPOTHESIS",
            "INVALIDATED_FINDING",
        ],
        "loss_attribution_categories": [
            "expected_statistical_loss",
            "strategy_design_weakness",
            "incorrect_market_assumption",
            "execution_model_limitation",
            "data_quality_failure",
            "risk_management_failure",
            "operational_failure",
        ],
        "production_baseline_preserved": {
            "production_memory_records": 65,
            "correction_overlays": 19,
            "quarantined_observations": 2721,
            "mutated_by_rc3": False,
        },
        "learning_terminology": LEARNING_TERMINOLOGY_DISCLOSURE,
    }
