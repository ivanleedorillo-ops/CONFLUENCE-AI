"""V1.9.3 Strict Research-Memory Eligibility Gate & Idempotent Inter-Engine Trade Event Pipeline.

NON-NEGOTIABLE SCIENTIFIC & ISOLATION RULES:
- Before ANY post-trade research-memory admission, require:
    entry.memory_eligible is True
  PLUS verified closed status, non-infrastructure-test classification, non-manual-intervention
  status, verified observed evidence quality, and NATIVE_DEMO_FILL record class.
- Infrastructure-test trades (including the verified $12.29 XAUUSD V1.9.2b test `jrn-8ff0586bdb8d`),
  human-modified trades, and unresolved trades MUST NEVER contaminate `research_memory/memory_log.jsonl`.
- Rejected admissions emit a durable, idempotent audit entry into
  `trade_journal/rejected_memory_admissions.jsonl` without creating any learning record.
- Inter-engine event flow is strictly one-way (Engine A -> sanitized read-only queue -> Engine B)
  with durable schema-versioned event IDs, per-purpose idempotency, and checkpoint recovery.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.journal import TradeJournalEntry
from engine.execution.modes import ExecutionRecordClass
from engine.storage import ResearchStorage


INTER_ENGINE_SCHEMA_VERSION = "inter_engine_trade_event_v1"

PerformanceBucket = Literal[
    "historical_backtest",
    "paper_simulation",
    "mt5_shadow",
    "native_demo_infrastructure_test",
    "native_demo_pure_ai",
    "native_demo_manually_modified",
]


def classify_journal_performance_bucket(entry: TradeJournalEntry) -> PerformanceBucket:
    """Map any journal record into the exact V2.0 6-bucket taxonomy."""
    if entry.record_class is ExecutionRecordClass.HISTORICAL_SIMULATION:
        return "historical_backtest"
    if entry.record_class is ExecutionRecordClass.PAPER_SIMULATION:
        return "paper_simulation"
    if entry.record_class is ExecutionRecordClass.SHADOW_SIGNAL:
        return "mt5_shadow"
    if entry.after_exit is not None:
        if entry.after_exit.infrastructure_test_trade:
            return "native_demo_infrastructure_test"
        if entry.after_exit.manual_intervention_status:
            return "native_demo_manually_modified"
    else:
        mc = entry.before_entry.market_conditions or {}
        if bool(mc.get("infrastructure_test_trade")):
            return "native_demo_infrastructure_test"
        if entry.during_position.manual_modifications:
            return "native_demo_manually_modified"
    return "native_demo_pure_ai"


def evaluate_post_trade_memory_eligibility(entry: TradeJournalEntry) -> dict[str, Any]:
    """Strict, fail-closed post-trade research memory admission check."""
    reasons: list[str] = []
    if entry.status != "closed" or entry.after_exit is None:
        reasons.append("trade_not_closed_or_missing_after_exit")
    if entry.memory_eligible is not True:
        reasons.append("entry_memory_eligible_is_not_true")
    if entry.record_class is not ExecutionRecordClass.NATIVE_DEMO_FILL:
        reasons.append(f"non_native_record_class:{entry.record_class.value}")

    mc = entry.before_entry.market_conditions or {}
    if bool(mc.get("infrastructure_test_trade")) or mc.get("autonomous_strategy_eligible") is False:
        reasons.append("before_entry_marked_infrastructure_test_or_ineligible")

    bucket = classify_journal_performance_bucket(entry)
    if entry.after_exit is not None:
        if entry.after_exit.infrastructure_test_trade:
            reasons.append("infrastructure_test_trade_excluded_from_learning_memory")
        if entry.after_exit.manual_intervention_status:
            reasons.append("manual_intervention_trade_excluded_from_pure_ai_learning_memory")
        if entry.after_exit.evidence_quality != "verified_observed":
            reasons.append(f"evidence_quality_not_verified_observed:{entry.after_exit.evidence_quality}")

    if bucket != "native_demo_pure_ai":
        reasons.append(f"performance_bucket_ineligible:{bucket}")

    # Deduplicate while preserving order
    deduped = list(dict.fromkeys(reasons))
    return {
        "eligible": len(deduped) == 0,
        "journal_id": entry.journal_id,
        "session_id": entry.session_id,
        "symbol": entry.symbol,
        "performance_bucket": bucket,
        "reasons": deduped,
    }


class RejectedMemoryAdmissionLog:
    """Durable, idempotent audit log for rejected post-trade memory admissions (zero memory contamination)."""

    LOG_REL_PATH = Path("trade_journal/rejected_memory_admissions.jsonl")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.LOG_REL_PATH)

    def list_all(self) -> list[dict[str, Any]]:
        if not self._path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        for ln in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                continue
        return rows

    def record_rejection_idempotent(
        self,
        *,
        entry: TradeJournalEntry,
        evaluation: dict[str, Any],
        actor: str = "engine_b",
    ) -> dict[str, Any]:
        """Record a rejected memory admission at most once per (journal_id, revision)."""
        idempotency_key = f"{entry.journal_id}:rev{entry.revision}"
        for existing in self.list_all():
            if existing.get("idempotency_key") == idempotency_key:
                return {"recorded": False, "duplicate_skipped": True, "record": existing}

        record = {
            "audit_id": f"rmrej-{uuid.uuid4().hex[:12]}",
            "idempotency_key": idempotency_key,
            "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "journal_id": entry.journal_id,
            "journal_revision": entry.revision,
            "session_id": entry.session_id,
            "symbol": entry.symbol,
            "performance_bucket": evaluation["performance_bucket"],
            "memory_eligible": entry.memory_eligible,
            "rejection_reasons": list(evaluation["reasons"]),
            "memory_log_mutated": False,
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        return {"recorded": True, "duplicate_skipped": False, "record": record}


class InterEngineTradeEvent(BaseModel):
    """Sanitized, schema-versioned one-way trade completion event (Engine A -> Engine B)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    schema_version: str = INTER_ENGINE_SCHEMA_VERSION
    event_id: str
    idempotency_key: str
    emitted_at_utc: str
    source_engine: Literal["engine_a"] = "engine_a"
    journal_id: str
    journal_revision: int = Field(ge=1)
    session_id: str
    symbol: str
    strategy_version: str
    performance_bucket: PerformanceBucket
    memory_eligible: bool
    infrastructure_test_trade: bool
    manual_intervention_status: bool
    exit_reason: str
    net_realized_pnl: float
    realized_r_multiple: float | None = None
    holding_duration_seconds: float = Field(ge=0.0)
    evidence_quality: str


class InterEngineEventPipeline:
    """Durable, idempotent, checkpointed Engine A -> Engine B research event queue."""

    QUEUE_REL_PATH = Path("checkpoints/inter_engine_trade_events.jsonl")
    OFFSETS_REL_PATH = Path("checkpoints/engine_b_event_offsets.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._queue_path = self.storage.resolve_safe_path(self.QUEUE_REL_PATH)
        self._offsets_path = self.storage.resolve_safe_path(self.OFFSETS_REL_PATH)

    def _read_all_events(self) -> list[InterEngineTradeEvent]:
        if not self._queue_path.is_file():
            return []
        events: list[InterEngineTradeEvent] = []
        for ln in self._queue_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            events.append(InterEngineTradeEvent(**json.loads(ln)))
        return events

    def _load_offsets(self) -> dict[str, Any]:
        if not self._offsets_path.is_file():
            return {"schema_version": 1, "processed_by_purpose": {}, "updated_at_utc": None}
        return json.loads(self._offsets_path.read_text(encoding="utf-8"))

    def _save_offsets(self, data: dict[str, Any]) -> None:
        data["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.OFFSETS_REL_PATH, data, overwrite=True)

    def publish_completed_trade(self, entry: TradeJournalEntry) -> dict[str, Any]:
        """Publish a sanitized completed trade event from Engine A (idempotent per journal_id+revision)."""
        if entry.status != "closed" or entry.after_exit is None:
            raise ValueError("Only closed TradeJournalEntry with after_exit can be published to Engine B.")
        idem = f"evt:{entry.journal_id}:rev{entry.revision}"
        existing = self._read_all_events()
        for ev in existing:
            if ev.idempotency_key == idem:
                return {"published": False, "duplicate_skipped": True, "event": ev.model_dump()}

        bucket = classify_journal_performance_bucket(entry)
        ev = InterEngineTradeEvent(
            event_id=f"ievt-{uuid.uuid4().hex[:12]}",
            idempotency_key=idem,
            emitted_at_utc=datetime.now(timezone.utc).isoformat(),
            journal_id=entry.journal_id,
            journal_revision=entry.revision,
            session_id=entry.session_id,
            symbol=entry.symbol,
            strategy_version=entry.before_entry.strategy_version,
            performance_bucket=bucket,
            memory_eligible=bool(entry.memory_eligible),
            infrastructure_test_trade=bool(entry.after_exit.infrastructure_test_trade),
            manual_intervention_status=bool(entry.after_exit.manual_intervention_status),
            exit_reason=entry.after_exit.exit_reason.value,
            net_realized_pnl=entry.after_exit.net_realized_pnl,
            realized_r_multiple=entry.after_exit.realized_r_multiple,
            holding_duration_seconds=entry.after_exit.holding_duration_seconds,
            evidence_quality=entry.after_exit.evidence_quality,
        )
        self._queue_path.parent.mkdir(parents=True, exist_ok=True)
        with self._queue_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev.model_dump(), sort_keys=True, default=str) + "\n")
        return {"published": True, "duplicate_skipped": False, "event": ev.model_dump()}

    def pending_events(self, *, purpose: str = "post_trade_review") -> list[InterEngineTradeEvent]:
        offsets = self._load_offsets()
        done = set((offsets.get("processed_by_purpose") or {}).get(purpose, []))
        return [ev for ev in self._read_all_events() if ev.event_id not in done]

    def mark_processed(self, event_id: str, *, purpose: str = "post_trade_review") -> bool:
        offsets = self._load_offsets()
        by_purpose = offsets.setdefault("processed_by_purpose", {})
        lst: list[str] = list(by_purpose.get(purpose, []))
        if event_id in lst:
            return False
        lst.append(event_id)
        by_purpose[purpose] = lst
        self._save_offsets(offsets)
        return True

    def stats(self) -> dict[str, Any]:
        events = self._read_all_events()
        offsets = self._load_offsets()
        by_purpose = offsets.get("processed_by_purpose") or {}
        return {
            "schema_version": INTER_ENGINE_SCHEMA_VERSION,
            "total_events_published": len(events),
            "eligible_events_count": sum(1 for e in events if e.memory_eligible),
            "ineligible_events_count": sum(1 for e in events if not e.memory_eligible),
            "processed_counts_by_purpose": {k: len(v) for k, v in by_purpose.items()},
            "pending_post_trade_review": len(self.pending_events(purpose="post_trade_review")),
        }
