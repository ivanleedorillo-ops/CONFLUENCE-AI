"""Persistent, append-only research memory with temporal anti-leakage retrieval and provider comparison."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from agents.schemas import (
    AgentExecutionOutcome,
    CycleHealthStatus,
    EvaluationMode,
    EvaluationStage,
    EvidenceClassification,
    EvidenceGuardStatus,
    EvidenceOrigin,
    ExternalRequestState,
    ProviderMode,
    ResearchMemoryEntry,
)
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
        request_id: str | None = None,
        external_request_state: ExternalRequestState = "not_attempted",
        finish_reason: str | None = None,
        used_fallback: bool = False,
        fallback_category: str | None = None,
        fallback_reason: str | None = None,
        cycle_status: CycleHealthStatus = "completed",
        degraded: bool = False,
        latency_ms: float = 0.0,
        reserved_tokens: int = 0,
        effective_max_tokens: int = 0,
        tokens_used: int = 0,
        is_holdout_result: bool = False,
        derived_from_holdout: bool = False,
        dataset_id: str | None = None,
        dataset_sha256: str | None = None,
        data_period_start_utc: str | None = None,
        data_period_end_utc: str | None = None,
        training_period: dict[str, str] | None = None,
        validation_period: dict[str, str] | None = None,
        holdout_period: dict[str, str] | None = None,
        evaluation_mode: EvaluationMode = "regression_70_30",
        evaluation_stage: EvaluationStage | None = None,
        evidence_origin: EvidenceOrigin | None = None,
        evidence_classification: EvidenceClassification | None = None,
        parent_evidence_refs: list[str] | None = None,
        evidence_validation_status: EvidenceGuardStatus = "not_applicable",
        evidence_contradiction_count: int = 0,
        experiment_config: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> ResearchMemoryEntry:
        resolved_outcome: AgentExecutionOutcome = execution_outcome or (
            "deterministic_fallback"
            if used_fallback
            else ("real_nvidia" if provider_mode == "nvidia_nim" else "local_deterministic")
        )
        parents = list(parent_evidence_refs or [])

        # Propagate holdout lineage automatically from parent entries and holdout-reading categories.
        parent_has_holdout = False
        if parents:
            existing_by_id = {e.entry_id: e for e in self.read_all()}
            for ref in parents:
                parent_entry = existing_by_id.get(ref)
                if parent_entry is not None and (
                    parent_entry.is_holdout_result
                    or parent_entry.derived_from_holdout
                    or parent_entry.evidence_classification in ("holdout_direct", "holdout_derived")
                ):
                    parent_has_holdout = True
                    break

        origin_defaults: dict[str, EvidenceOrigin] = {
            "hypothesis": "agent_hypothesis",
            "strategy_spec": "strategy_specification",
            "risk_review": "pre_backtest_risk",
            "data_quality": "market_data_stats",
            "backtest_outcome": "deterministic_backtest",
            "reviewer_finding": "post_backtest_review",
            "research_decision": "coordinator_decision",
        }
        resolved_origin: EvidenceOrigin = evidence_origin or origin_defaults.get(str(category), "legacy_unknown")

        if (
            evidence_classification == "validation_only"
            and not is_holdout_result
            and not derived_from_holdout
            and not parent_has_holdout
        ):
            eff_is_holdout = False
            eff_derived = False
            eff_classification: EvidenceClassification = "validation_only"
            eff_stage: EvaluationStage = evaluation_stage or "validation_selection"
        elif category == "backtest_outcome" or is_holdout_result:
            eff_is_holdout = True
            eff_derived = True
            eff_classification = "holdout_direct"
            eff_stage = evaluation_stage or "protected_holdout"
        elif (
            category in ("reviewer_finding", "research_decision")
            or derived_from_holdout
            or parent_has_holdout
            or evidence_classification == "holdout_derived"
        ):
            eff_is_holdout = False
            eff_derived = True
            eff_classification = "holdout_derived"
            eff_stage = evaluation_stage or "post_experiment_archival"
        else:
            eff_is_holdout = False
            eff_derived = False
            eff_classification = evidence_classification or "in_sample_safe"
            eff_stage = evaluation_stage or (
                "hypothesis_development" if category in ("hypothesis", "data_quality") else "in_sample_evaluation"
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
            request_id=request_id,
            external_request_state=external_request_state,
            finish_reason=finish_reason,
            used_fallback=used_fallback,
            fallback_category=fallback_category,
            fallback_reason=fallback_reason,
            cycle_status=cycle_status,
            degraded=degraded,
            latency_ms=latency_ms,
            reserved_tokens=reserved_tokens,
            effective_max_tokens=effective_max_tokens,
            tokens_used=tokens_used,
            is_holdout_result=eff_is_holdout,
            derived_from_holdout=eff_derived,
            dataset_id=dataset_id,
            dataset_sha256=dataset_sha256,
            data_period_start_utc=data_period_start_utc,
            data_period_end_utc=data_period_end_utc,
            training_period=training_period,
            validation_period=validation_period,
            holdout_period=holdout_period,
            evaluation_mode=evaluation_mode,
            evaluation_stage=eff_stage,
            evidence_origin=resolved_origin,
            evidence_classification=eff_classification,
            parent_evidence_refs=parents,
            evidence_validation_status=evidence_validation_status,
            evidence_contradiction_count=evidence_contradiction_count,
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

    def retrieve_prior_findings_with_audit(
        self,
        *,
        symbol: str,
        timeframe: str | None = None,
        before_utc: datetime | None = None,
        exclude_holdout: bool = True,
        quarantine_legacy: bool = True,
        exclude_experiment_id: str | None = None,
        limit: int = 8,
    ) -> tuple[list[ResearchMemoryEntry], dict[str, Any]]:
        """Retrieve prior memory entries while strictly blocking direct holdout, derived holdout, and unverified legacy entries."""
        sym = symbol.upper()
        tf = timeframe.upper() if timeframe else None
        results: list[ResearchMemoryEntry] = []

        scanned = 0
        excl_holdout_direct = 0
        excl_holdout_derived = 0
        excl_validation = 0
        excl_legacy = 0
        excl_temporal = 0

        for entry in reversed(self.read_all()):
            if entry.symbol != sym:
                continue
            if tf and entry.timeframe and entry.timeframe != tf:
                continue
            if exclude_experiment_id and entry.experiment_id == exclude_experiment_id:
                continue

            scanned += 1

            if exclude_holdout:
                if entry.evidence_classification == "validation_only":
                    excl_validation += 1
                    continue
                if (
                    entry.is_holdout_result
                    or entry.category == "backtest_outcome"
                    or entry.evidence_classification == "holdout_direct"
                ):
                    excl_holdout_direct += 1
                    continue
                if (
                    entry.derived_from_holdout
                    or entry.category in ("reviewer_finding", "research_decision")
                    or entry.evidence_classification == "holdout_derived"
                ):
                    excl_holdout_derived += 1
                    continue
                if quarantine_legacy and entry.evidence_classification == "quarantined_legacy":
                    excl_legacy += 1
                    continue

            if before_utc is not None:
                entry_ts = datetime.fromisoformat(entry.timestamp_utc.replace("Z", "+00:00"))
                if entry_ts >= before_utc:
                    excl_temporal += 1
                    continue
                if entry.data_period_end_utc:
                    end_ts = datetime.fromisoformat(entry.data_period_end_utc.replace("Z", "+00:00"))
                    if end_ts >= before_utc:
                        excl_temporal += 1
                        continue

            if len(results) < limit:
                results.append(entry)

        total_excluded = excl_holdout_direct + excl_holdout_derived + excl_validation + excl_legacy + excl_temporal
        audit = {
            "scanned_matching_symbol_timeframe": scanned,
            "retrieved_count": len(results),
            "excluded_total_count": total_excluded,
            "excluded_holdout_direct_count": excl_holdout_direct,
            "excluded_holdout_derived_count": excl_holdout_derived,
            "excluded_validation_count": excl_validation,
            "excluded_legacy_quarantined_count": excl_legacy,
            "excluded_temporal_count": excl_temporal,
            "holdout_protection_enforced": bool(exclude_holdout),
            "legacy_quarantine_enforced": bool(exclude_holdout and quarantine_legacy),
        }
        return results, audit

    def retrieve_prior_findings(
        self,
        *,
        symbol: str,
        timeframe: str | None = None,
        before_utc: datetime | None = None,
        exclude_holdout: bool = True,
        quarantine_legacy: bool = True,
        exclude_experiment_id: str | None = None,
        limit: int = 8,
    ) -> list[ResearchMemoryEntry]:
        """Retrieve relevant historical lessons WITHOUT leaking direct, indirect, or unverified holdout outcomes."""
        results, _ = self.retrieve_prior_findings_with_audit(
            symbol=symbol,
            timeframe=timeframe,
            before_utc=before_utc,
            exclude_holdout=exclude_holdout,
            quarantine_legacy=quarantine_legacy,
            exclude_experiment_id=exclude_experiment_id,
            limit=limit,
        )
        return results

    def assess_dataset_holdout_exposure(
        self,
        *,
        symbol: str,
        timeframe: str,
        dataset_id: str | None = None,
        dataset_sha256: str | None = None,
        exclude_experiment_id: str | None = None,
    ) -> dict[str, Any]:
        """Count prior holdout evaluations on this dataset/period so repeatedly inspected holdouts are never mislabeled untouched."""
        sym = symbol.upper()
        tf = timeframe.upper()
        prior_exp_ids: set[str] = set()

        for entry in self.read_all():
            if exclude_experiment_id and entry.experiment_id == exclude_experiment_id:
                continue
            matches_dataset = (
                (dataset_sha256 and entry.dataset_sha256 == dataset_sha256)
                or (dataset_id and entry.dataset_id == dataset_id)
                or (entry.symbol == sym and entry.timeframe == tf)
            )
            if not matches_dataset:
                continue
            if (
                entry.is_holdout_result
                or entry.derived_from_holdout
                or entry.category in ("backtest_outcome", "reviewer_finding", "research_decision")
                or entry.evidence_classification in ("holdout_direct", "holdout_derived")
            ):
                prior_exp_ids.add(entry.experiment_id or entry.entry_id)

        count = len(prior_exp_ids)
        inspected = count > 0
        warning = (
            f"Repeated holdout evaluation notice: {sym} {tf} has already been evaluated in {count} prior "
            "experiment(s); this holdout partition is NO LONGER an untouched independent final test."
            if inspected
            else None
        )
        return {
            "symbol": sym,
            "timeframe": tf,
            "dataset_id": dataset_id,
            "dataset_sha256": dataset_sha256,
            "prior_holdout_evaluations_count": count,
            "prior_experiment_ids": sorted(prior_exp_ids)[:20],
            "holdout_previously_inspected": inspected,
            "is_untouched_independent_holdout": not inspected,
            "warning": warning,
        }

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
        counts_by_evidence_classification: dict[str, int] = {}
        for e in entries:
            counts_by_category[e.category] = counts_by_category.get(e.category, 0) + 1
            counts_by_outcome[e.outcome_status] = counts_by_outcome.get(e.outcome_status, 0) + 1
            counts_by_provider[e.provider_mode] = counts_by_provider.get(e.provider_mode, 0) + 1
            counts_by_execution_outcome[e.execution_outcome] = counts_by_execution_outcome.get(e.execution_outcome, 0) + 1
            counts_by_evidence_classification[e.evidence_classification] = (
                counts_by_evidence_classification.get(e.evidence_classification, 0) + 1
            )

        summary = {
            "total_entries": len(entries),
            "counts_by_category": counts_by_category,
            "counts_by_outcome": counts_by_outcome,
            "counts_by_provider": counts_by_provider,
            "counts_by_execution_outcome": counts_by_execution_outcome,
            "counts_by_evidence_classification": counts_by_evidence_classification,
            "provider_comparison": self.summarize_provider_comparison(),
            "note": "Evidence ledger for retrieval-guided hypothesis selection (does not retrain LLM model weights).",
        }
        self.storage.atomic_write_json(self.INDEX_RELATIVE_PATH, summary, overwrite=True)
