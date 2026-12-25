"""Persistent, append-only research memory store on E:\\CONFLUENCE-DATA\\research_memory."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

from agents.schemas import ResearchMemoryEntry
from engine.storage import ResearchStorage

_FORBIDDEN_KEY_RE = re.compile(
    r"(^|_)(password|passwd|secret|api_?key|private_?key|access_?token|refresh_?token|credential|authorization)($|_)",
    re.IGNORECASE,
)
_FORBIDDEN_VAL_RE = re.compile(r"^(nvapi-|sk-|ghp_|Bearer\s+\S+|-----BEGIN\s+)", re.IGNORECASE)


def _assert_no_secrets(obj: Any, path: str = "entry") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            if _FORBIDDEN_KEY_RE.search(ks):
                raise ValueError(f"Refusing to persist potential credential key [{path}.{ks}] into research memory.")
            _assert_no_secrets(v, f"{path}.{ks}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_secrets(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        if _FORBIDDEN_VAL_RE.search(obj.strip()):
            raise ValueError(f"Refusing to persist potential credential value at [{path}] into research memory.")


class ResearchMemoryStore:
    """Stores structured research evidence (including failed hypotheses) without retraining model weights."""

    LOG_RELATIVE_PATH = Path("research_memory/memory_log.jsonl")
    INDEX_RELATIVE_PATH = Path("research_memory/summary_index.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.log_path = self.storage.resolve_safe_path(self.LOG_RELATIVE_PATH)

    def append(self, entry: ResearchMemoryEntry) -> ResearchMemoryEntry:
        payload = entry.model_dump()
        _assert_no_secrets(payload)

        line = json.dumps(payload, sort_keys=True, default=str) + "\n"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()

        self._refresh_index()
        return entry

    def record(
        self,
        *,
        category: Any,
        epistemic_label: Any,
        agent: str,
        summary: str,
        symbol: str | None = None,
        timeframe: str | None = None,
        experiment_id: str | None = None,
        confidence: float | None = None,
        outcome_status: Any = "informational",
        evidence: dict[str, Any] | None = None,
    ) -> ResearchMemoryEntry:
        entry = ResearchMemoryEntry(
            entry_id=uuid.uuid4().hex,
            category=category,
            epistemic_label=epistemic_label,
            agent=agent,
            symbol=symbol.upper() if symbol else None,
            timeframe=timeframe.upper() if timeframe else None,
            experiment_id=experiment_id,
            summary=summary,
            confidence=confidence,
            outcome_status=outcome_status,
            evidence=evidence or {},
        )
        return self.append(entry)

    def read_all(self) -> list[ResearchMemoryEntry]:
        if not self.log_path.is_file():
            return []
        entries: list[ResearchMemoryEntry] = []
        with self.log_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                entries.append(ResearchMemoryEntry(**json.loads(stripped)))
        return entries

    def query(
        self,
        *,
        symbol: str | None = None,
        experiment_id: str | None = None,
        category: str | None = None,
    ) -> list[ResearchMemoryEntry]:
        items = self.read_all()
        if symbol:
            sym = symbol.upper()
            items = [e for e in items if e.symbol == sym]
        if experiment_id:
            items = [e for e in items if e.experiment_id == experiment_id]
        if category:
            items = [e for e in items if e.category == category]
        return items

    def _refresh_index(self) -> None:
        entries = self.read_all()
        counts_by_category: dict[str, int] = {}
        counts_by_outcome: dict[str, int] = {}
        for e in entries:
            counts_by_category[e.category] = counts_by_category.get(e.category, 0) + 1
            counts_by_outcome[e.outcome_status] = counts_by_outcome.get(e.outcome_status, 0) + 1

        summary = {
            "total_entries": len(entries),
            "counts_by_category": counts_by_category,
            "counts_by_outcome": counts_by_outcome,
            "note": "Evidence ledger for guiding future research hypotheses (does not retrain model weights).",
        }
        self.storage.atomic_write_json(self.INDEX_RELATIVE_PATH, summary, overwrite=True)
