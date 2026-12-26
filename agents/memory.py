"""Persistent, append-only research memory with temporal anti-leakage retrieval and provider comparison."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from agents.schemas import AgentExecutionOutcome, CycleHealthStatus, ProviderMode, ResearchMemoryEntry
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
    """Stores structured research evidence across restarts without modifying model weights."""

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
        hypothesis_id: str | None = None,
        confidence: float | None = None,
        outcome_status: Any = "informational",
        provider_mode: ProviderMode = "local_deterministic",
        requested_provider: ProviderMode = "local_deterministic",
        model_used: str = "local-deterministic-v1",
        execution_outcome: AgentExecutionOutcome | None = None,
        finish_reason: str | None = None,
        used_fallback: bool = False,
        fallback_category: str | None = None,
        fallback_reason: str | None = None,
        cycle_status: CycleHealthStatus = "completed",
        degraded: bool = False,
        latency_ms: float = 0.0,
        tokens_used: int = 0,
        is_holdout_result: bool = False,
        data_period_end_utc: str | None = None,
        experiment_config: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> ResearchMemoryEntry:
        resolved_outcome: AgentExecutionOutcome = execution_outcome or (
            "deterministic_fallback"
            if used_fallback
            else ("real_nvidia" if provider_mode == "nvidia_nim" else "local_deterministic")
        )
        entry = ResearchMemoryEntry(
            entry_id=uuid.uuid4().hex,
            category=category,
            epistemic_label=epistemic_label,
            agent=agent,
            symbol=symbol.upper() if symbol else None,
            timeframe=timeframe.upper() if timeframe else None,
            experiment_id=experiment_id,
            hypothesis_id=hypothesis_id,
            summary=summary,
            confidence=confidence,
            score_is_calibrated=False,
            outcome_status=outcome_status,
            provider_mode=provider_mode,
            requested_provider=requested_provider,
            model_used=model_used,
            execution_outcome=resolved_outcome,
            finish_reason=finish_reason,
            used_fallback=used_fallback,
            fallback_category=fallback_category,
            fallback_reason=fallback_reason,
            cycle_status=cycle_status,
            degraded=degraded,
            latency_ms=latency_ms,
            tokens_used=tokens_used,
            is_holdout_result=is_holdout_result,
            data_period_end_utc=data_period_end_utc,
            experiment_config=experiment_config or {},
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

    def retrieve_prior_findings(
        self,
        *,
        symbol: str,
        timeframe: str | None = None,
        before_utc: datetime | None = None,
        exclude_holdout: bool = True,
        exclude_experiment_id: str | None = None,
        limit: int = 8,
    ) -> list[ResearchMemoryEntry]:
        """Retrieve relevant historical lessons WITHOUT leaking future or holdout outcomes."""
        sym = symbol.upper()
        tf = timeframe.upper() if timeframe else None
        results: list[ResearchMemoryEntry] = []

        for entry in reversed(self.read_all()):
            if entry.symbol != sym:
                continue
            if tf and entry.timeframe and entry.timeframe != tf:
                continue
            if exclude_experiment_id and entry.experiment_id == exclude_experiment_id:
                continue
            if exclude_holdout and (entry.is_holdout_result or entry.category == "backtest_outcome"):
                continue
            if before_utc is not None:
                entry_ts = datetime.fromisoformat(entry.timestamp_utc.replace("Z", "+00:00"))
                if entry_ts >= before_utc:
                    continue
                if entry.data_period_end_utc:
                    end_ts = datetime.fromisoformat(entry.data_period_end_utc.replace("Z", "+00:00"))
                    if end_ts >= before_utc:
                        continue
            results.append(entry)
            if len(results) >= limit:
                break

        return results

    def summarize_provider_comparison(self) -> dict[str, Any]:
        """Compute honest side-by-side comparison telemetry between local deterministic and NVIDIA NIM runs."""
        entries = self.read_all()
        buckets: dict[str, dict[str, Any]] = {
            "local_deterministic": {
                "entries": 0,
                "experiments": set(),
                "degraded_experiments": set(),
                "reviewer_rejections": 0,
                "reviewer_total": 0,
                "fallbacks": 0,
                "real_nvidia_entries": 0,
                "no_usable_output_entries": 0,
                "total_tokens": 0,
                "latencies": [],
                "oos_profits": [],
            },
            "nvidia_nim": {
                "entries": 0,
                "experiments": set(),
                "degraded_experiments": set(),
                "reviewer_rejections": 0,
                "reviewer_total": 0,
                "fallbacks": 0,
                "real_nvidia_entries": 0,
                "no_usable_output_entries": 0,
                "total_tokens": 0,
                "latencies": [],
                "oos_profits": [],
            },
        }

        for e in entries:
            key = e.requested_provider if e.requested_provider in buckets else "local_deterministic"
            b = buckets[key]
            b["entries"] += 1
            if e.experiment_id:
                b["experiments"].add(e.experiment_id)
                if e.degraded or e.used_fallback or e.execution_outcome in ("deterministic_fallback", "no_usable_output"):
                    b["degraded_experiments"].add(e.experiment_id)
            if e.used_fallback or e.execution_outcome == "deterministic_fallback":
                b["fallbacks"] += 1
            if e.execution_outcome == "real_nvidia" or (e.provider_mode == "nvidia_nim" and not e.used_fallback):
                b["real_nvidia_entries"] += 1
            if e.execution_outcome == "no_usable_output":
                b["no_usable_output_entries"] += 1
            b["total_tokens"] += int(e.tokens_used)
            if e.latency_ms > 0:
                b["latencies"].append(float(e.latency_ms))
            if e.category == "reviewer_finding":
                b["reviewer_total"] += 1
                if e.outcome_status == "negative":
                    b["reviewer_rejections"] += 1
            if e.category == "backtest_outcome" and "oos_net_profit" in e.evidence:
                val = e.evidence.get("oos_net_profit")
                if isinstance(val, (int, float)):
                    b["oos_profits"].append(float(val))

        out: dict[str, Any] = {}
        for k, b in buckets.items():
            exp_count = len(b["experiments"])
            degraded_exp_count = len(b["degraded_experiments"])
            rev_total = b["reviewer_total"]
            lats = b["latencies"]
            oos = b["oos_profits"]
            out[k] = {
                "entries_count": b["entries"],
                "experiments_count": exp_count,
                "degraded_experiments_count": degraded_exp_count,
                "clean_experiments_count": max(0, exp_count - degraded_exp_count),
                "real_nvidia_entries": b["real_nvidia_entries"],
                "fallback_count": b["fallbacks"],
                "no_usable_output_count": b["no_usable_output_entries"],
                "fallback_rate_pct": round((b["fallbacks"] / b["entries"]) * 100.0, 2) if b["entries"] > 0 else None,
                "reviewer_rejection_rate_pct": round((b["reviewer_rejections"] / rev_total) * 100.0, 2) if rev_total > 0 else None,
                "total_tokens": b["total_tokens"],
                "avg_latency_ms": round(sum(lats) / len(lats), 2) if lats else None,
                "mean_oos_net_profit": round(sum(oos) / len(oos), 2) if oos else None,
            }
        return out

    def _refresh_index(self) -> None:
        entries = self.read_all()
        counts_by_category: dict[str, int] = {}
        counts_by_outcome: dict[str, int] = {}
        counts_by_provider: dict[str, int] = {}
        counts_by_execution_outcome: dict[str, int] = {}
        for e in entries:
            counts_by_category[e.category] = counts_by_category.get(e.category, 0) + 1
            counts_by_outcome[e.outcome_status] = counts_by_outcome.get(e.outcome_status, 0) + 1
            counts_by_provider[e.provider_mode] = counts_by_provider.get(e.provider_mode, 0) + 1
            counts_by_execution_outcome[e.execution_outcome] = counts_by_execution_outcome.get(e.execution_outcome, 0) + 1

        summary = {
            "total_entries": len(entries),
            "counts_by_category": counts_by_category,
            "counts_by_outcome": counts_by_outcome,
            "counts_by_provider": counts_by_provider,
            "counts_by_execution_outcome": counts_by_execution_outcome,
            "provider_comparison": self.summarize_provider_comparison(),
            "note": "Evidence ledger for retrieval-guided hypothesis selection (does not retrain LLM model weights).",
        }
        self.storage.atomic_write_json(self.INDEX_RELATIVE_PATH, summary, overwrite=True)
