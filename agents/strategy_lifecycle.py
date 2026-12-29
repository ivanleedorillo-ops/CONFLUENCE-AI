"""Phase 11 Strict 8-Stage Strategy Lifecycle & Semantic Parity Registry.

Lifecycle stages:
  PROPOSED -> TRAINING_EVALUATION -> VALIDATION_CANDIDATE -> RESEARCH_APPROVED
  -> SHADOW_OBSERVATION -> DEMO_CANDIDATE -> AUTHORIZED_DEMO -> REVIEWED / SUSPENDED / RETIRED

NON-NEGOTIABLE RULES:
- Falsified historical candidates (including XAUUSD M15 Candidate #7) CANNOT be promoted
  to RESEARCH_APPROVED, DEMO_CANDIDATE, or AUTHORIZED_DEMO.
- Target-position historical semantics (`legacy_target_position`) and forward completed-bar
  crossover semantics (`forward_completed_crossover`) are explicitly distinguished and NEVER
  treated as equivalent solely because indicator parameters match.
- Protected final holdout partitions remain locked.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.storage import ResearchStorage


class StrategyLifecycleStage(str, Enum):
    PROPOSED = "PROPOSED"
    TRAINING_EVALUATION = "TRAINING_EVALUATION"
    VALIDATION_CANDIDATE = "VALIDATION_CANDIDATE"
    RESEARCH_APPROVED = "RESEARCH_APPROVED"
    SHADOW_OBSERVATION = "SHADOW_OBSERVATION"
    DEMO_CANDIDATE = "DEMO_CANDIDATE"
    AUTHORIZED_DEMO = "AUTHORIZED_DEMO"
    REVIEWED = "REVIEWED"
    SUSPENDED = "SUSPENDED"
    RETIRED = "RETIRED"


# Section 7.2 V2.0 stage equivalence mapping (preserves existing registry compatibility)
V20_STAGE_EQUIVALENCE: dict[StrategyLifecycleStage, str] = {
    StrategyLifecycleStage.PROPOSED: "HYPOTHESIS",
    StrategyLifecycleStage.TRAINING_EVALUATION: "HISTORICALLY_EVALUATED",
    StrategyLifecycleStage.VALIDATION_CANDIDATE: "CANDIDATE",
    StrategyLifecycleStage.RESEARCH_APPROVED: "INDEPENDENTLY_REVIEWED",
    StrategyLifecycleStage.SHADOW_OBSERVATION: "SHADOW_VALIDATED",
    StrategyLifecycleStage.DEMO_CANDIDATE: "DEMO_ELIGIBLE",
    StrategyLifecycleStage.AUTHORIZED_DEMO: "OPERATOR_APPROVED",
    StrategyLifecycleStage.REVIEWED: "REJECTED_OR_REVIEWED",
    StrategyLifecycleStage.SUSPENDED: "INVALIDATED_OR_SUSPENDED",
    StrategyLifecycleStage.RETIRED: "RETIRED",
}


ExecutionSemantics = Literal[
    "legacy_target_position",
    "forward_completed_crossover",
    "protected_bar_replay_v2",
    "passive_benchmark",
]

ALLOWED_TRANSITIONS: dict[StrategyLifecycleStage, frozenset[StrategyLifecycleStage]] = {
    StrategyLifecycleStage.PROPOSED: frozenset({
        StrategyLifecycleStage.TRAINING_EVALUATION,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.TRAINING_EVALUATION: frozenset({
        StrategyLifecycleStage.VALIDATION_CANDIDATE,
        StrategyLifecycleStage.REVIEWED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.VALIDATION_CANDIDATE: frozenset({
        StrategyLifecycleStage.RESEARCH_APPROVED,
        StrategyLifecycleStage.REVIEWED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.RESEARCH_APPROVED: frozenset({
        StrategyLifecycleStage.SHADOW_OBSERVATION,
        StrategyLifecycleStage.SUSPENDED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.SHADOW_OBSERVATION: frozenset({
        StrategyLifecycleStage.DEMO_CANDIDATE,
        StrategyLifecycleStage.REVIEWED,
        StrategyLifecycleStage.SUSPENDED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.DEMO_CANDIDATE: frozenset({
        StrategyLifecycleStage.AUTHORIZED_DEMO,
        StrategyLifecycleStage.REVIEWED,
        StrategyLifecycleStage.SUSPENDED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.AUTHORIZED_DEMO: frozenset({
        StrategyLifecycleStage.REVIEWED,
        StrategyLifecycleStage.SUSPENDED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.REVIEWED: frozenset({
        StrategyLifecycleStage.SHADOW_OBSERVATION,
        StrategyLifecycleStage.SUSPENDED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.SUSPENDED: frozenset({
        StrategyLifecycleStage.REVIEWED,
        StrategyLifecycleStage.RETIRED,
    }),
    StrategyLifecycleStage.RETIRED: frozenset(),
}


def strategy_parameter_fingerprint(
    *,
    template: str,
    version: str,
    parameters: dict[str, Any],
    execution_semantics: ExecutionSemantics,
) -> str:
    canonical = json.dumps(
        {
            "template": template,
            "version": version,
            "parameters": parameters,
            "execution_semantics": execution_semantics,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class StrategyLifecycleRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    strategy_version: str
    template: str
    symbol: str
    timeframe: str
    parameters: dict[str, Any]
    execution_semantics: ExecutionSemantics
    parameter_fingerprint: str
    stage: StrategyLifecycleStage = StrategyLifecycleStage.PROPOSED
    falsified: bool = False
    falsification_note: str | None = None
    validation_evidence_refs: list[str] = Field(default_factory=list)
    shadow_evidence_refs: list[str] = Field(default_factory=list)
    holdout_locked: bool = True
    parent_strategy_version: str | None = None
    risk_fingerprint: str | None = None
    dataset_provenance: dict[str, Any] = Field(default_factory=dict)
    cost_model_summary: dict[str, Any] = Field(default_factory=dict)
    known_limitations: list[str] = Field(default_factory=list)
    approval_history: list[dict[str, Any]] = Field(default_factory=list)
    created_at_utc: str
    updated_at_utc: str
    history: list[dict[str, Any]] = Field(default_factory=list)


class StrategyLifecycleRegistry:
    """Enforces immutable strategy versions, semantic parity, and anti-overfitting promotion gates."""

    REGISTRY_REL = Path("strategies/lifecycle_registry.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.REGISTRY_REL)

    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {"schema_version": 1, "strategies": {}}
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, Any]) -> None:
        self.storage.atomic_write_json(self.REGISTRY_REL, data, overwrite=True)

    def register(
        self,
        *,
        strategy_version: str,
        template: str,
        symbol: str,
        timeframe: str,
        parameters: dict[str, Any],
        execution_semantics: ExecutionSemantics,
        initial_stage: StrategyLifecycleStage = StrategyLifecycleStage.PROPOSED,
        falsified: bool = False,
        falsification_note: str | None = None,
    ) -> StrategyLifecycleRecord:
        data = self._load()
        fp = strategy_parameter_fingerprint(
            template=template,
            version=strategy_version,
            parameters=parameters,
            execution_semantics=execution_semantics,
        )
        if strategy_version in data["strategies"]:
            existing = StrategyLifecycleRecord(**data["strategies"][strategy_version])
            if existing.parameter_fingerprint != fp:
                raise ValueError(
                    f"Immutable strategy version [{strategy_version}] cannot be overwritten with different parameters or execution semantics."
                )
            return existing

        now_iso = datetime.now(timezone.utc).isoformat()
        rec = StrategyLifecycleRecord(
            strategy_version=strategy_version,
            template=template,
            symbol=symbol.upper().strip(),
            timeframe=timeframe.upper().strip(),
            parameters=parameters,
            execution_semantics=execution_semantics,
            parameter_fingerprint=fp,
            stage=initial_stage,
            falsified=falsified,
            falsification_note=falsification_note,
            created_at_utc=now_iso,
            updated_at_utc=now_iso,
            history=[{"stage": initial_stage.value, "at_utc": now_iso, "reason": "registered"}],
        )
        data["strategies"][strategy_version] = rec.model_dump()
        self._save(data)
        return rec

    def transition(
        self,
        strategy_version: str,
        target: StrategyLifecycleStage,
        *,
        reason: str,
        evidence_refs: list[str] | None = None,
        mark_falsified: bool = False,
    ) -> StrategyLifecycleRecord:
        data = self._load()
        raw = data["strategies"].get(strategy_version)
        if not raw:
            raise KeyError(f"Strategy version [{strategy_version}] not registered.")
        rec = StrategyLifecycleRecord(**raw)

        if target not in ALLOWED_TRANSITIONS[rec.stage]:
            raise ValueError(
                f"Invalid lifecycle transition for [{strategy_version}]: {rec.stage.value} -> {target.value}."
            )

        promotion_targets = {
            StrategyLifecycleStage.VALIDATION_CANDIDATE,
            StrategyLifecycleStage.RESEARCH_APPROVED,
            StrategyLifecycleStage.SHADOW_OBSERVATION,
            StrategyLifecycleStage.DEMO_CANDIDATE,
            StrategyLifecycleStage.AUTHORIZED_DEMO,
        }
        if target in promotion_targets and (rec.falsified or mark_falsified):
            raise PermissionError(
                f"BLOCKED: Falsified strategy [{strategy_version}] cannot be promoted to {target.value}."
            )

        refs = list(evidence_refs or [])
        if target is StrategyLifecycleStage.RESEARCH_APPROVED and not (refs or rec.validation_evidence_refs):
            raise PermissionError(
                "BLOCKED: RESEARCH_APPROVED requires verified out-of-sample validation evidence references."
            )
        if target is StrategyLifecycleStage.DEMO_CANDIDATE and not (refs or rec.shadow_evidence_refs):
            raise PermissionError(
                "BLOCKED: DEMO_CANDIDATE requires verified SHADOW_OBSERVATION evidence references."
            )
        if target is StrategyLifecycleStage.AUTHORIZED_DEMO and rec.execution_semantics == "legacy_target_position":
            raise PermissionError(
                "BLOCKED: Legacy target-position historical strategy cannot be promoted directly to AUTHORIZED_DEMO "
                "without forward completed-bar crossover parity verification."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        val_refs = list(rec.validation_evidence_refs)
        shad_refs = list(rec.shadow_evidence_refs)
        if target in (StrategyLifecycleStage.VALIDATION_CANDIDATE, StrategyLifecycleStage.RESEARCH_APPROVED):
            val_refs = sorted(set(val_refs + refs))
        if target in (StrategyLifecycleStage.SHADOW_OBSERVATION, StrategyLifecycleStage.DEMO_CANDIDATE):
            shad_refs = sorted(set(shad_refs + refs))

        updated = rec.model_copy(
            update={
                "stage": target,
                "falsified": rec.falsified or mark_falsified,
                "falsification_note": reason if mark_falsified else rec.falsification_note,
                "validation_evidence_refs": val_refs,
                "shadow_evidence_refs": shad_refs,
                "updated_at_utc": now_iso,
                "history": rec.history + [{"stage": target.value, "at_utc": now_iso, "reason": reason, "refs": refs}],
            }
        )
        data["strategies"][strategy_version] = updated.model_dump()
        self._save(data)
        return updated

    def list_all(self) -> list[StrategyLifecycleRecord]:
        data = self._load()
        return [StrategyLifecycleRecord(**raw) for raw in data["strategies"].values()]

    def evaluate_eligibility_summary(self, *, frozen_strategy_version: str | None = None) -> dict[str, Any]:
        """Authoritatively report whether any validated strategy is eligible for autonomous demo execution."""
        records = self.list_all()
        eligible_demo = [
            r for r in records
            if (not r.falsified)
            and r.stage in (StrategyLifecycleStage.DEMO_CANDIDATE, StrategyLifecycleStage.AUTHORIZED_DEMO)
            and r.execution_semantics != "legacy_target_position"
        ]
        shadow_candidates = [
            r for r in records
            if (not r.falsified)
            and r.stage in (StrategyLifecycleStage.RESEARCH_APPROVED, StrategyLifecycleStage.SHADOW_OBSERVATION)
        ]
        falsified = [r for r in records if r.falsified]
        status = "VALIDATED_STRATEGY_ELIGIBLE" if eligible_demo else "NO_VALIDATED_STRATEGY_AVAILABLE"
        return {
            "eligibility_status": status,
            "total_registered": len(records),
            "eligible_for_demo_count": len(eligible_demo),
            "shadow_candidate_count": len(shadow_candidates),
            "falsified_count": len(falsified),
            "eligible_strategy_versions": [r.strategy_version for r in eligible_demo],
            "falsified_strategy_versions": [r.strategy_version for r in falsified],
            "frozen_active_strategy_version": frozen_strategy_version,
            "observation_and_shadow_permitted": True,
            "autonomous_demo_entry_permitted": len(eligible_demo) > 0,
            "stage_equivalence_map": {k.value: v for k, v in V20_STAGE_EQUIVALENCE.items()},
        }

    @staticmethod
    def check_semantic_equivalence(a: StrategyLifecycleRecord, b: StrategyLifecycleRecord) -> dict[str, Any]:
        """Explicitly check whether two strategy definitions share identical execution semantics."""
        same_params = a.parameters == b.parameters and a.template == b.template
        same_semantics = a.execution_semantics == b.execution_semantics
        return {
            "strategy_a": a.strategy_version,
            "strategy_b": b.strategy_version,
            "same_indicator_parameters": same_params,
            "same_execution_semantics": same_semantics,
            "equivalent": same_params and same_semantics,
            "warning": (
                None
                if same_semantics
                else f"Semantic mismatch: {a.execution_semantics} != {b.execution_semantics}. "
                "Identical indicator parameters do NOT imply equivalent execution behavior."
            ),
        }
