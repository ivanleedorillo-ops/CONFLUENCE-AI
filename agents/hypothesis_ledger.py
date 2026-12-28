"""CONFLUENCE AI V1.6 Append-Only Scientific Hypothesis Ledger (Phase D).

Storage: `E:\\CONFLUENCE-DATA\\research_memory\\hypotheses.jsonl` (relative to configured data_root).

NON-NEGOTIABLE SCIENTIFIC & SAFETY INVARIANTS:
  - Append-only event persistence: original hypothesis records are never overwritten or deleted.
  - Strictly enforces lifecycle transitions:
      proposed -> approved -> queued -> tested -> (falsified | inconclusive | candidate_for_extended_validation)
      plus terminal/branch states: rejected, superseded, cancelled, infrastructure_inconclusive.
  - Hypothesis creation NEVER authorizes external execution (`auto_execute` is permanently False;
    transitioning to `queued` requires explicit `operator_approval_status == 'approved'`).
"""

from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from pydantic import BaseModel, Field

from engine.storage import ResearchStorage

HypothesisStatus = Literal[
    "proposed",
    "approved",
    "queued",
    "tested",
    "falsified",
    "inconclusive",
    "candidate_for_extended_validation",
    "rejected",
    "superseded",
    "cancelled",
    "infrastructure_inconclusive",
]

OperatorApprovalStatus = Literal["pending_approval", "approved", "rejected"]

ALLOWED_HYPOTHESIS_TRANSITIONS: dict[HypothesisStatus, set[HypothesisStatus]] = {
    "proposed": {"approved", "rejected", "superseded", "cancelled"},
    "approved": {"queued", "rejected", "superseded", "cancelled"},
    "queued": {"tested", "cancelled", "infrastructure_inconclusive"},
    "tested": {"falsified", "inconclusive", "candidate_for_extended_validation", "infrastructure_inconclusive", "superseded"},
    "falsified": {"superseded"},
    "inconclusive": {"superseded", "approved"},
    "candidate_for_extended_validation": {"superseded", "falsified", "inconclusive"},
    "rejected": {"superseded"},
    "superseded": set(),
    "cancelled": set(),
    "infrastructure_inconclusive": {"approved", "superseded", "cancelled"},
}


class HypothesisRecord(BaseModel):
    schema_version: int = 1
    event_type: Literal["created", "status_transition"] = "created"
    hypothesis_uuid: str = Field(default_factory=lambda: f"hyp-{uuid.uuid4().hex[:12]}")
    parent_experiment_ids: list[str] = Field(default_factory=list)
    parent_strategy_version: str | None = None
    symbol: str
    timeframe: str
    failure_taxonomy_codes: list[str] = Field(default_factory=list)
    eligible_evidence_references: list[str] = Field(..., min_length=1)
    proposed_mechanism: str = Field(..., min_length=10, max_length=600)
    explicit_assumptions: list[str] = Field(..., min_length=1)
    falsification_criteria: str = Field(..., min_length=10, max_length=600)
    search_space_boundaries: dict[str, Any] = Field(default_factory=dict)
    primary_evaluation_metric: str = "validation_excess_return_vs_benchmark"
    secondary_risk_metrics: list[str] = Field(
        default_factory=lambda: ["max_drawdown_pct", "profit_factor", "cost_stress_1_5x_net", "walk_forward_positive_folds"]
    )
    estimated_experiment_cost: dict[str, Any] = Field(
        default_factory=lambda: {"estimated_requests": 5, "estimated_tokens": 9200, "provider": "local_deterministic"}
    )
    created_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    evidence_availability_utc: str
    status: HypothesisStatus = "proposed"
    operator_approval_status: OperatorApprovalStatus = "pending_approval"
    auto_execute: Literal[False] = False
    transition_reason: str | None = None
    linked_experiment_id: str | None = None
    superseded_by_uuid: str | None = None
    exploratory_only: bool = True


class HypothesisLedgerStore:
    """Cross-process locked, append-only scientific hypothesis ledger."""

    LEDGER_REL_PATH = Path("research_memory/hypotheses.jsonl")
    LOCK_REL_PATH = Path("research_memory/.hypotheses.lock")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.ledger_path = self.storage.resolve_safe_path(self.LEDGER_REL_PATH)
        self.lock_path = self.storage.resolve_safe_path(self.LOCK_REL_PATH)

    @contextmanager
    def _lock(self, timeout_seconds: float = 10.0) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("utf-8"))
                    os.fsync(fd)
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    if (time.time() - self.lock_path.stat().st_mtime) >= 30.0:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise TimeoutError(f"Timed out acquiring hypothesis ledger lock [{self.lock_path}].")
        try:
            yield
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _append_unlocked(self, rec: HypothesisRecord) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(rec.model_dump(), sort_keys=True, default=str) + "\n")
            handle.flush()

    def _read_events_unlocked(self) -> list[HypothesisRecord]:
        if not self.ledger_path.is_file():
            return []
        events: list[HypothesisRecord] = []
        with self.ledger_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                s = line.strip()
                if s:
                    events.append(HypothesisRecord(**json.loads(s)))
        return events

    def propose(
        self,
        *,
        symbol: str,
        timeframe: str,
        eligible_evidence_references: list[str],
        proposed_mechanism: str,
        explicit_assumptions: list[str],
        falsification_criteria: str,
        evidence_availability_utc: str,
        parent_experiment_ids: list[str] | None = None,
        parent_strategy_version: str | None = None,
        failure_taxonomy_codes: list[str] | None = None,
        search_space_boundaries: dict[str, Any] | None = None,
        primary_evaluation_metric: str = "validation_excess_return_vs_benchmark",
        secondary_risk_metrics: list[str] | None = None,
        estimated_experiment_cost: dict[str, Any] | None = None,
        exploratory_only: bool = True,
        hypothesis_uuid: str | None = None,
    ) -> HypothesisRecord:
        """Append a new hypothesis strictly in `proposed` / `pending_approval` state (never auto-executes)."""
        rec = HypothesisRecord(
            event_type="created",
            hypothesis_uuid=hypothesis_uuid or f"hyp-{uuid.uuid4().hex[:12]}",
            parent_experiment_ids=list(parent_experiment_ids or []),
            parent_strategy_version=parent_strategy_version,
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            failure_taxonomy_codes=list(failure_taxonomy_codes or []),
            eligible_evidence_references=list(eligible_evidence_references),
            proposed_mechanism=proposed_mechanism,
            explicit_assumptions=list(explicit_assumptions),
            falsification_criteria=falsification_criteria,
            search_space_boundaries=dict(search_space_boundaries or {}),
            primary_evaluation_metric=primary_evaluation_metric,
            secondary_risk_metrics=list(
                secondary_risk_metrics
                or ["max_drawdown_pct", "profit_factor", "cost_stress_1_5x_net", "walk_forward_positive_folds"]
            ),
            estimated_experiment_cost=dict(
                estimated_experiment_cost
                or {"estimated_requests": 5, "estimated_tokens": 9200, "provider": "local_deterministic"}
            ),
            evidence_availability_utc=evidence_availability_utc,
            status="proposed",
            operator_approval_status="pending_approval",
            auto_execute=False,
            exploratory_only=bool(exploratory_only),
        )
        with self._lock():
            existing = {e.hypothesis_uuid for e in self._read_events_unlocked()}
            if rec.hypothesis_uuid in existing:
                raise ValueError(f"Hypothesis UUID [{rec.hypothesis_uuid}] already exists in ledger.")
            self._append_unlocked(rec)
        return rec

    def transition(
        self,
        hypothesis_uuid: str,
        *,
        new_status: HypothesisStatus,
        reason: str,
        operator_approval_status: OperatorApprovalStatus | None = None,
        linked_experiment_id: str | None = None,
        superseded_by_uuid: str | None = None,
    ) -> HypothesisRecord:
        """Append an immutable lifecycle state transition enforcing valid state machine & operator approval."""
        with self._lock():
            latest_map = self._materialize_unlocked()
            current = latest_map.get(hypothesis_uuid)
            if current is None:
                raise KeyError(f"Hypothesis [{hypothesis_uuid}] not found in ledger.")

            allowed = ALLOWED_HYPOTHESIS_TRANSITIONS.get(current.status, set())
            if new_status not in allowed:
                raise ValueError(
                    f"Invalid hypothesis lifecycle transition [{current.status} -> {new_status}] for [{hypothesis_uuid}]."
                )

            eff_approval = operator_approval_status or current.operator_approval_status
            if new_status == "approved":
                eff_approval = "approved"
            elif new_status == "rejected":
                eff_approval = "rejected"
            elif new_status == "queued" and eff_approval != "approved":
                raise PermissionError(
                    f"Hypothesis [{hypothesis_uuid}] cannot enter 'queued' state without explicit operator approval."
                )

            updated = current.model_copy(
                update={
                    "event_type": "status_transition",
                    "status": new_status,
                    "operator_approval_status": eff_approval,
                    "transition_reason": reason.strip()[:400],
                    "linked_experiment_id": linked_experiment_id or current.linked_experiment_id,
                    "superseded_by_uuid": superseded_by_uuid or current.superseded_by_uuid,
                    "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    "auto_execute": False,
                }
            )
            self._append_unlocked(updated)
            return updated

    def _materialize_unlocked(self) -> dict[str, HypothesisRecord]:
        latest: dict[str, HypothesisRecord] = {}
        for ev in self._read_events_unlocked():
            latest[ev.hypothesis_uuid] = ev
        return latest

    def list_hypotheses(self, *, status: HypothesisStatus | None = None, symbol: str | None = None) -> list[HypothesisRecord]:
        with self._lock():
            items = list(self._materialize_unlocked().values())
        if status is not None:
            items = [h for h in items if h.status == status]
        if symbol is not None:
            sym = symbol.upper()
            items = [h for h in items if h.symbol == sym]
        return sorted(items, key=lambda h: h.created_at_utc, reverse=True)

    def get(self, hypothesis_uuid: str) -> HypothesisRecord | None:
        with self._lock():
            return self._materialize_unlocked().get(hypothesis_uuid)

    def event_count(self) -> int:
        with self._lock():
            return len(self._read_events_unlocked())

    def summary_snapshot(self) -> dict[str, Any]:
        items = self.list_hypotheses()
        by_status: dict[str, int] = {}
        for h in items:
            by_status[h.status] = by_status.get(h.status, 0) + 1
        return {
            "total_hypotheses": len(items),
            "counts_by_status": by_status,
            "pending_approval_count": sum(1 for h in items if h.operator_approval_status == "pending_approval"),
            "hypotheses": [h.model_dump() for h in items[:20]],
        }
