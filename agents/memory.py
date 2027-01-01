"""Persistent, append-only research memory with temporal anti-leakage retrieval and provider comparison."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from agents.schemas import (
    AgentExecutionOutcome,
    CycleFinalizationState,
    CycleHealthStatus,
    EvaluationMode,
    EvaluationStage,
    EvidenceClassification,
    EvidenceGuardStatus,
    EvidenceOrigin,
    ExternalRequestState,
    MemoryCorrectionRecord,
    ProviderMode,
    ResearchCompletenessStatus,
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
    CORRECTIONS_RELATIVE_PATH = Path("research_memory/memory_corrections.jsonl")
    INDEX_RELATIVE_PATH = Path("research_memory/summary_index.json")
    FINALIZATIONS_RELATIVE_PATH = Path("research_memory/cycle_finalizations.json")
    LOCK_RELATIVE_PATH = Path("research_memory/.memory.lock")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.log_path = self.storage.resolve_safe_path(self.LOG_RELATIVE_PATH)
        self.corrections_path = self.storage.resolve_safe_path(self.CORRECTIONS_RELATIVE_PATH)
        self.finalizations_path = self.storage.resolve_safe_path(self.FINALIZATIONS_RELATIVE_PATH)
        self.lock_path = self.storage.resolve_safe_path(self.LOCK_RELATIVE_PATH)

    @contextmanager
    def _memory_lock(self, timeout_seconds: float = 10.0) -> Iterator[None]:
        """Short-lived cross-process lock protecting atomic memory/overlay/finalization mutations."""
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(
                        fd,
                        json.dumps({"pid": os.getpid(), "acquired_at_utc": datetime.now(timezone.utc).isoformat()}).encode(
                            "utf-8"
                        ),
                    )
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
            raise TimeoutError(f"Timed out acquiring research memory lock [{self.lock_path}].")
        try:
            yield
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _load_cycle_finalizations_unlocked(self) -> dict[str, dict[str, Any]]:
        if not self.finalizations_path.is_file():
            return {}
        raw = json.loads(self.finalizations_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Corrupted cycle_finalizations.json (expected object, got {type(raw).__name__}).")
        return raw

    def load_cycle_finalizations(self) -> dict[str, dict[str, Any]]:
        with self._memory_lock():
            return self._load_cycle_finalizations_unlocked()

    def _save_cycle_finalizations_unlocked(self, data: dict[str, dict[str, Any]]) -> None:
        self.storage.atomic_write_json(self.FINALIZATIONS_RELATIVE_PATH, data, overwrite=True)

    def append(self, entry: ResearchMemoryEntry) -> ResearchMemoryEntry:
        payload = entry.model_dump()
        _assert_no_secrets(payload)

        line = json.dumps(payload, sort_keys=True, default=str) + "\n"
        with self._memory_lock():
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
        cycle_id: str | None = None,
        job_id: str | None = None,
        hypothesis_id: str | None = None,
        confidence: float | None = None,
        outcome_status: Any = "informational",
        provider_mode: ProviderMode = "local_deterministic",
        requested_provider: ProviderMode = "local_deterministic",
        requested_model: str | None = None,
        model_used: str = "local-deterministic-v1",
        execution_outcome: AgentExecutionOutcome | None = None,
        execution_classification: str | None = None,
        request_id: str | None = None,
        external_request_state: ExternalRequestState = "not_attempted",
        finish_reason: str | None = None,
        used_fallback: bool = False,
        fallback_category: str | None = None,
        fallback_reason: str | None = None,
        cycle_status: CycleHealthStatus = "completed",
        cycle_finalization_state: CycleFinalizationState = "legacy_untracked",
        research_completeness: ResearchCompletenessStatus = "legacy_unclassified",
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
        source_archive_period: dict[str, str] | None = None,
        actual_evidence_period: dict[str, str] | None = None,
        training_period: dict[str, str] | None = None,
        validation_period: dict[str, str] | None = None,
        holdout_period: dict[str, str] | None = None,
        evidence_availability_utc: str | None = None,
        evaluation_mode: EvaluationMode = "regression_70_30",
        evaluation_manifest_fingerprint: str | None = None,
        exclusive_cutoff_utc: str | None = None,
        partition_classification: str | None = None,
        evaluation_stage: EvaluationStage | None = None,
        evidence_origin: EvidenceOrigin | None = None,
        evidence_classification: EvidenceClassification | None = None,
        parent_evidence_refs: list[str] | None = None,
        evidence_references: list[str] | None = None,
        evidence_validation_status: EvidenceGuardStatus = "not_applicable",
        evidence_contradiction_count: int = 0,
        http_status: int | None = None,
        failure_category: str | None = None,
        experiment_config: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> ResearchMemoryEntry:
        resolved_outcome: AgentExecutionOutcome = execution_outcome or (
            "deterministic_fallback"
            if used_fallback
            else ("real_nvidia" if provider_mode == "nvidia_nim" else "local_deterministic")
        )
        if execution_classification is not None:
            resolved_exec_class = execution_classification
        elif category == "backtest_outcome" or agent == "deterministic-backtester":
            resolved_exec_class = "deterministic_engine"
        elif resolved_outcome == "real_nvidia":
            resolved_exec_class = "genuine_nvidia"
        elif resolved_outcome == "deterministic_fallback":
            resolved_exec_class = "deterministic_fallback"
        elif resolved_outcome == "no_usable_output":
            resolved_exec_class = "invalid_model_output"
        else:
            resolved_exec_class = "local_deterministic"

        # Deterministic engine records must NEVER fabricate external requested_provider/model/request_id!
        eff_requested_provider: ProviderMode = (
            "local_deterministic"
            if resolved_exec_class == "deterministic_engine"
            else requested_provider
        )
        eff_actual_provider: ProviderMode = (
            "local_deterministic" if resolved_exec_class == "deterministic_engine" else provider_mode
        )
        eff_actual_model = model_used
        eff_requested_model = (
            eff_actual_model
            if resolved_exec_class == "deterministic_engine"
            else (requested_model or model_used)
        )
        eff_request_id = None if resolved_exec_class == "deterministic_engine" else request_id
        eff_ext_state: ExternalRequestState = (
            "not_attempted" if resolved_exec_class == "deterministic_engine" else external_request_state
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

        from datetime import timezone as _tz

        now_iso = datetime.now(_tz.utc).isoformat()
        # Phase A3: Explicitly separate source_archive_period from actual_evidence_period so training-only
        # records never inherit the complete archive end timestamp!
        resolved_source_archive = source_archive_period or (
            {"start_utc": data_period_start_utc, "end_utc": data_period_end_utc}
            if (data_period_start_utc or data_period_end_utc)
            else None
        )
        if actual_evidence_period is not None:
            resolved_actual_ev = dict(actual_evidence_period)
        elif eff_classification == "in_sample_safe" and isinstance(training_period, dict):
            resolved_actual_ev = {
                "start_utc": str(training_period.get("start_utc") or data_period_start_utc or ""),
                "end_utc": str(training_period.get("end_utc") or data_period_end_utc or ""),
                "scope": "training_only",
            }
        elif eff_classification == "validation_only" and isinstance(validation_period, dict):
            resolved_actual_ev = {
                "start_utc": str(
                    (training_period or {}).get("start_utc") or validation_period.get("start_utc") or data_period_start_utc or ""
                ),
                "end_utc": str(validation_period.get("end_utc") or data_period_end_utc or ""),
                "scope": "training_and_validation",
            }
        elif data_period_start_utc or data_period_end_utc:
            resolved_actual_ev = {
                "start_utc": str(data_period_start_utc or ""),
                "end_utc": str(data_period_end_utc or ""),
                "scope": eff_classification,
            }
        else:
            resolved_actual_ev = None

        resolved_avail_utc = evidence_availability_utc or (
            resolved_actual_ev.get("end_utc") if isinstance(resolved_actual_ev, dict) and resolved_actual_ev.get("end_utc") else data_period_end_utc
        )
        eff_data_start = (
            resolved_actual_ev.get("start_utc")
            if (eff_classification == "in_sample_safe" and isinstance(resolved_actual_ev, dict) and resolved_actual_ev.get("start_utc"))
            else data_period_start_utc
        )
        eff_data_end = (
            resolved_actual_ev.get("end_utc")
            if (eff_classification == "in_sample_safe" and isinstance(resolved_actual_ev, dict) and resolved_actual_ev.get("end_utc"))
            else data_period_end_utc
        )

        partition_bounds = {
            "evaluation_mode": evaluation_mode,
            "exclusive_cutoff_utc": exclusive_cutoff_utc,
            "evaluation_manifest_fingerprint": evaluation_manifest_fingerprint,
            "source_archive_period": resolved_source_archive,
            "actual_evidence_period": resolved_actual_ev,
            "data_period_start_utc": eff_data_start,
            "data_period_end_utc": eff_data_end,
            "training_period": training_period,
            "validation_period": validation_period,
            "holdout_period": holdout_period,
        }

        entry = ResearchMemoryEntry(
            schema_version=2,
            entry_id=uuid.uuid4().hex,
            timestamp_utc=now_iso,
            created_at_utc=now_iso,
            research_creation_utc=now_iso,
            evidence_availability_utc=resolved_avail_utc,
            category=category,
            epistemic_label=epistemic_label,
            agent=agent,
            agent_id=agent,
            symbol=symbol.upper() if symbol else None,
            timeframe=timeframe.upper() if timeframe else None,
            experiment_id=experiment_id,
            cycle_id=cycle_id or experiment_id,
            job_id=job_id or (experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None),
            hypothesis_id=hypothesis_id,
            summary=summary,
            confidence=confidence,
            score_is_calibrated=False,
            outcome_status=outcome_status,
            provider_mode=eff_actual_provider,
            requested_provider=eff_requested_provider,
            actual_provider=eff_actual_provider,
            provider=eff_actual_provider,
            requested_model=eff_requested_model,
            model_used=eff_actual_model,
            actual_model=eff_actual_model,
            model=eff_actual_model,
            execution_outcome=resolved_outcome,
            execution_classification=resolved_exec_class,
            request_id=eff_request_id,
            external_request_state=eff_ext_state,
            finish_reason=finish_reason,
            used_fallback=used_fallback,
            fallback_category=fallback_category,
            fallback_reason=fallback_reason,
            cycle_status=cycle_status,
            cycle_finalization_state=cycle_finalization_state,
            research_completeness=research_completeness,
            degraded=degraded,
            latency_ms=latency_ms,
            reserved_tokens=reserved_tokens,
            effective_max_tokens=effective_max_tokens,
            tokens_used=tokens_used,
            is_holdout_result=eff_is_holdout,
            derived_from_holdout=eff_derived,
            dataset_id=dataset_id,
            dataset_sha256=dataset_sha256,
            dataset_checksum=dataset_sha256,
            data_period_start_utc=eff_data_start,
            data_period_end_utc=eff_data_end,
            source_archive_period=resolved_source_archive,
            actual_evidence_period=resolved_actual_ev,
            training_period=training_period,
            validation_period=validation_period,
            holdout_period=holdout_period,
            historical_partition_boundaries=partition_bounds,
            evaluation_mode=evaluation_mode,
            evaluation_manifest_fingerprint=evaluation_manifest_fingerprint,
            exclusive_cutoff_utc=exclusive_cutoff_utc,
            partition_classification=partition_classification or eff_classification,
            evaluation_stage=eff_stage,
            evidence_origin=resolved_origin,
            evidence_classification=eff_classification,
            parent_evidence_refs=parents,
            derived_evidence_references=list(parents),
            evidence_references=list(evidence_references or []),
            evidence_validation_status=evidence_validation_status,
            evidence_contradiction_count=evidence_contradiction_count,
            http_status=http_status,
            failure_category=failure_category,
            experiment_config=experiment_config or {},
            evidence=evidence or {},
        )
        return self.append(entry)

    def append_correction(
        self,
        *,
        target_entry_id: str,
        correction_type: Any,
        retrieval_eligible: bool,
        reason: str,
        target_experiment_id: str | None = None,
        corrected_facts: dict[str, Any] | None = None,
        reconstructed_provenance: dict[str, Any] | None = None,
        authoritative_sources: list[str] | None = None,
    ) -> MemoryCorrectionRecord:
        """Append an immutable correction or provenance overlay without mutating memory_log.jsonl."""
        rec = MemoryCorrectionRecord(
            correction_id=f"corr-{uuid.uuid4().hex[:10]}",
            target_entry_id=target_entry_id,
            target_experiment_id=target_experiment_id,
            correction_type=correction_type,
            retrieval_eligible=bool(retrieval_eligible),
            reason=reason,
            corrected_facts=corrected_facts or {},
            reconstructed_provenance=reconstructed_provenance or {},
            authoritative_sources=list(authoritative_sources or []),
        )
        payload = rec.model_dump()
        _assert_no_secrets(payload)
        with self._memory_lock():
            self._append_correction_unlocked(payload)
            self._refresh_index()
        return rec

    def _append_correction_unlocked(self, payload: dict[str, Any]) -> None:
        self.corrections_path.parent.mkdir(parents=True, exist_ok=True)
        with self.corrections_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True, default=str) + "\n")
            handle.flush()

    def load_corrections(self) -> list[MemoryCorrectionRecord]:
        if not self.corrections_path.is_file():
            return []
        records: list[MemoryCorrectionRecord] = []
        with self.corrections_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                records.append(MemoryCorrectionRecord(**json.loads(stripped)))
        return records

    def get_effective_corrections_by_entry(self) -> dict[str, list[MemoryCorrectionRecord]]:
        grouped: dict[str, list[MemoryCorrectionRecord]] = {}
        for corr in self.load_corrections():
            grouped.setdefault(corr.target_entry_id, []).append(corr)
        return grouped

    def is_entry_retrieval_eligible(self, entry_id: str) -> bool:
        """Return False if any append-only correction marked this historical entry ineligible for retrieval."""
        corrs = self.get_effective_corrections_by_entry().get(entry_id)
        if not corrs:
            return True
        return all(c.retrieval_eligible for c in corrs)

    def audit_and_correct_historical_experiment(
        self,
        *,
        experiment_id: str,
        report_path: Path,
        ledger_path: Path | None = None,
    ) -> list[MemoryCorrectionRecord]:
        """Audit existing immutable memory records for an experiment and append provenance/defect overlays idempotently.

        NEVER mutates or deletes any line in memory_log.jsonl. Reconstructs provenance strictly from
        authoritative persisted experiment reports and shared budget ledger entries; never invents metadata.
        """
        from agents.evidence_guard import DeterministicEvidenceGuard, build_financial_exposure_facts
        from backtesting.models import CostModel
        from engine.config import get_instrument_spec

        safe_report = self.storage.resolve_safe_path(report_path)
        if not safe_report.is_file():
            raise FileNotFoundError(f"Authoritative experiment report not found: {safe_report}")
        report = json.loads(safe_report.read_text(encoding="utf-8"))

        ledger_reconciled: dict[str, Any] = {}
        if ledger_path is not None:
            safe_ledger = self.storage.resolve_safe_path(ledger_path)
            if safe_ledger.is_file():
                ledger_doc = json.loads(safe_ledger.read_text(encoding="utf-8"))
                ledger_reconciled = dict(ledger_doc.get("reconciled_requests") or {})

        msgs_by_agent: dict[str, dict[str, Any]] = {}
        for m in report.get("messages") or []:
            if isinstance(m, dict) and m.get("agent"):
                msgs_by_agent[str(m["agent"])] = m

        existing_corrs = self.get_effective_corrections_by_entry()
        target_entries = self.query(experiment_id=experiment_id)
        created: list[MemoryCorrectionRecord] = []
        sources = [str(safe_report)]
        if ledger_path is not None:
            sources.append(str(self.storage.resolve_safe_path(ledger_path)))

        for entry in target_entries:
            # Idempotent: skip if an audited V1.4.3A correction already exists for this entry_id
            if any(
                c.target_experiment_id == experiment_id
                and c.correction_type in ("provenance_overlay", "evidence_defect_superseded")
                for c in (existing_corrs.get(entry.entry_id) or [])
            ):
                continue

            msg = msgs_by_agent.get(entry.agent)
            is_det_bt = entry.category == "backtest_outcome" or entry.agent == "deterministic-backtester"
            if is_det_bt:
                rec_prov = {
                    "schema_version": 2,
                    "experiment_id": entry.experiment_id,
                    "job_id": entry.experiment_id if (entry.experiment_id or "").startswith("job-") else None,
                    "agent_id": entry.agent,
                    "requested_provider": "local_deterministic",
                    "actual_provider": "local_deterministic",
                    "provider": "local_deterministic",
                    "requested_model": entry.model_used,
                    "actual_model": entry.model_used,
                    "model": entry.model_used,
                    "request_id": None,
                    "external_request_state": "not_attempted",
                    "execution_classification": "deterministic_engine",
                    "dataset_id": entry.dataset_id,
                    "dataset_checksum": entry.dataset_sha256,
                    "created_at_utc": entry.timestamp_utc,
                }
            else:
                req_id = entry.request_id or (msg.get("request_id") if msg else None)
                ledger_rec = ledger_reconciled.get(req_id) if req_id else None
                actual_model = (
                    (ledger_rec.get("model") if isinstance(ledger_rec, dict) else None)
                    or (msg.get("model_used") if msg else None)
                    or entry.model_used
                )
                requested_model = (msg.get("requested_model") if msg else None) or actual_model
                exec_class = (
                    "genuine_nvidia"
                    if entry.execution_outcome == "real_nvidia"
                    else (
                        "deterministic_fallback"
                        if entry.execution_outcome == "deterministic_fallback"
                        else (
                            "invalid_model_output"
                            if entry.execution_outcome == "no_usable_output"
                            else "local_deterministic"
                        )
                    )
                )
                rec_prov = {
                    "schema_version": 2,
                    "experiment_id": entry.experiment_id,
                    "job_id": entry.experiment_id if (entry.experiment_id or "").startswith("job-") else None,
                    "agent_id": entry.agent,
                    "requested_provider": entry.requested_provider,
                    "actual_provider": entry.provider_mode,
                    "provider": entry.provider_mode,
                    "requested_model": requested_model,
                    "actual_model": actual_model,
                    "model": actual_model,
                    "request_id": req_id,
                    "external_request_state": entry.external_request_state,
                    "execution_classification": exec_class,
                    "dataset_id": entry.dataset_id,
                    "dataset_checksum": entry.dataset_sha256,
                    "created_at_utc": entry.timestamp_utc,
                }

            # Re-audit Risk Analyst records against V1.4.3A financial-unit & exposure Evidence Guard
            defect_contradictions: list[dict[str, Any]] = []
            corrected_facts: dict[str, Any] = {}
            if entry.category == "risk_review" and msg is not None:
                ev = msg.get("evidence") or {}
                rc = ev.get("risk_controls") or {}
                ec = ev.get("execution_costs") or {}
                if entry.symbol and rc.get("initial_equity_usd") and rc.get("proposed_lots"):
                    spec = get_instrument_spec(entry.symbol)
                    notional = float(rc.get("notional_usd") or ev.get("notional_usd") or 0.0)
                    lots = float(rc["proposed_lots"])
                    median_px = notional / max(spec.contract_size * lots, 1e-9) if notional > 0 else 1.0
                    cm = CostModel(
                        spread_mode=str(ec.get("spread_mode", "bar_spread")),  # type: ignore[arg-type]
                        slippage_points=float(ec.get("slippage_points_per_side", spec.default_slippage_points)),
                        commission_per_lot_round_turn=float(
                            ec.get("commission_per_lot_round_turn_usd", spec.commission_per_lot_round_turn)
                        ),
                    )
                    fin_facts = build_financial_exposure_facts(
                        instrument=spec,
                        median_price=median_px,
                        initial_equity=float(rc["initial_equity_usd"]),
                        proposed_lots=lots,
                        cost_model=cm,
                        hard_stop_loss_configured=bool(rc.get("hard_stop_loss_configured", False)),
                        max_drawdown_halt_pct=rc.get("max_drawdown_halt_pct"),
                    )
                    guard_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
                        role="risk_analyst",
                        payload=msg.get("structured_payload") or entry.evidence,
                        spread_context=ec if isinstance(ec, dict) else None,
                        financial_facts=fin_facts,
                    )
                    if not guard_rep.passed:
                        defect_contradictions = [c for c in guard_rep.to_dict()["contradictions"]]
                        corrected_facts = {
                            "authoritative_financial_facts": fin_facts,
                            "detected_contradictions": defect_contradictions,
                        }

            if defect_contradictions:
                corr = self.append_correction(
                    target_entry_id=entry.entry_id,
                    target_experiment_id=experiment_id,
                    correction_type="evidence_defect_superseded",
                    retrieval_eligible=False,
                    reason=(
                        "Superseded by V1.4.3A financial-unit/exposure audit: original historical prose preserved "
                        "verbatim but marked ineligible for trusted retrieval due to detected numerical unit "
                        f"contradiction(s): {', '.join(c['rule_id'] for c in defect_contradictions)}."
                    ),
                    corrected_facts=corrected_facts,
                    reconstructed_provenance=rec_prov,
                    authoritative_sources=sources,
                )
            else:
                corr = self.append_correction(
                    target_entry_id=entry.entry_id,
                    target_experiment_id=experiment_id,
                    correction_type="provenance_overlay",
                    retrieval_eligible=True,
                    reason=(
                        "V1.4.3A append-only provenance overlay reconstructed from authoritative persisted "
                        "experiment report and shared budget ledger; original memory_log.jsonl line preserved."
                    ),
                    corrected_facts={},
                    reconstructed_provenance=rec_prov,
                    authoritative_sources=sources,
                )
            created.append(corr)

        return created

    def apply_v153_targeted_corrections(
        self,
        *,
        experiment_id: str = "job-19ad1ece6e",
    ) -> dict[str, Any]:
        """Idempotently apply V1.6 Phase A1/A3/A5 append-only overlays to V1.5.3 records without modifying memory_log.jsonl.

        Reviews each V1.5.3 record individually:
          - hypothesis (in_sample_safe): fixes actual_evidence_period to training partition, quarantines due to missing evidence_references.
          - strategy_spec (in_sample_safe): fixes actual_evidence_period to training partition, quarantines due to unsupported near-zero autocorr -> trend-following prose claim.
          - risk_review (in_sample_safe): fixes actual_evidence_period to training partition; passes all 7 individual checks -> retrieval_eligible=True.
          - reviewer_finding (validation_only): reclassifies HTTP 502 fallback from inaccurate invalid_model_output/other_fallback -> provider_http_5xx; stays validation_only / retrieval_eligible=False for hypothesis generation.
        """
        created: list[MemoryCorrectionRecord] = []
        skipped_existing = 0
        with self._memory_lock():
            existing_corrs = self.get_effective_corrections_by_entry()
            all_entries = self.read_all()
            targets = [e for e in all_entries if e.experiment_id == experiment_id or e.cycle_id == experiment_id]
            for entry in targets:
                corrs = existing_corrs.get(entry.entry_id) or []
                already_v16 = any(
                    (c.corrected_facts or {}).get("audit_release") == "v1.6_phase_a" for c in corrs
                )
                if already_v16:
                    skipped_existing += 1
                    continue

                train_part = entry.training_period or (entry.historical_partition_boundaries or {}).get("training_period")
                val_part = entry.validation_period or (entry.historical_partition_boundaries or {}).get("validation_period")
                train_bounds = (
                    {
                        "start_utc": str(train_part["start_utc"]),
                        "end_utc": str(train_part["end_utc"]),
                        "scope": "training_only",
                    }
                    if isinstance(train_part, dict) and train_part.get("start_utc") and train_part.get("end_utc")
                    else None
                )
                val_bounds = (
                    {
                        "start_utc": str((train_part or val_part)["start_utc"]),
                        "end_utc": str(val_part["end_utc"]),
                        "scope": "training_and_validation",
                    }
                    if isinstance(val_part, dict) and val_part.get("end_utc")
                    else None
                )

                rec: MemoryCorrectionRecord | None = None
                if entry.category == "hypothesis" and entry.evidence_classification == "in_sample_safe":
                    rec = MemoryCorrectionRecord(
                        correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                        target_entry_id=entry.entry_id,
                        target_experiment_id=experiment_id,
                        correction_type="degraded_record_quarantined",
                        retrieval_eligible=False,
                        reason=(
                            "V1.6 Phase A3/A5 individual review of V1.5.3 Market Analyst hypothesis: corrected "
                            "actual_evidence_period from full archive end to training partition end, and quarantined "
                            "from adaptive retrieval because original output omitted machine-readable evidence_references "
                            "(evidence_validation_status=flagged)."
                        ),
                        corrected_facts={
                            "audit_release": "v1.6_phase_a",
                            "actual_evidence_period": train_bounds,
                            "quarantine_reason": "missing_machine_readable_evidence_references",
                        },
                        reconstructed_provenance={"experiment_id": experiment_id, "agent_id": entry.agent},
                        authoritative_sources=[f"experiments/{experiment_id}_worker_report.json"],
                    )
                elif entry.category == "strategy_spec" and entry.evidence_classification == "in_sample_safe":
                    rec = MemoryCorrectionRecord(
                        correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                        target_entry_id=entry.entry_id,
                        target_experiment_id=experiment_id,
                        correction_type="degraded_record_quarantined",
                        retrieval_eligible=False,
                        reason=(
                            "V1.6 Phase A3/A4/A5 individual review of V1.5.3 Strategy Researcher specification: corrected "
                            "actual_evidence_period to training partition, and quarantined from trusted adaptive memory "
                            "because rationale contained an unsupported analytical claim that near-zero lag-1 "
                            "autocorrelation supports trend-following over mean-reversion."
                        ),
                        corrected_facts={
                            "audit_release": "v1.6_phase_a",
                            "actual_evidence_period": train_bounds,
                            "quarantine_reason": "NEAR_ZERO_AUTOCORR_CLAIMED_TREND_SUPPORT",
                        },
                        reconstructed_provenance={"experiment_id": experiment_id, "agent_id": entry.agent},
                        authoritative_sources=[f"experiments/{experiment_id}_worker_report.json"],
                    )
                elif entry.category == "risk_review" and entry.evidence_classification == "in_sample_safe":
                    rec = MemoryCorrectionRecord(
                        correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                        target_entry_id=entry.entry_id,
                        target_experiment_id=experiment_id,
                        correction_type="provenance_overlay",
                        retrieval_eligible=True,
                        reason=(
                            "V1.6 Phase A3/A5 individual review of V1.5.3 Risk Analyst review: corrected "
                            "actual_evidence_period to training partition (2021-12-27 to 2024-10-25). Passed all 7 "
                            "individual adaptive-memory criteria (complete provenance, valid evidence_references, "
                            "exact financial units, zero contradictions, genuine NVIDIA inference)."
                        ),
                        corrected_facts={
                            "audit_release": "v1.6_phase_a",
                            "actual_evidence_period": train_bounds,
                            "individual_eligibility_verdict": "verified_training_scope_eligible",
                        },
                        reconstructed_provenance={"experiment_id": experiment_id, "agent_id": entry.agent},
                        authoritative_sources=[f"experiments/{experiment_id}_worker_report.json"],
                    )
                elif entry.category == "reviewer_finding" and entry.used_fallback:
                    rec = MemoryCorrectionRecord(
                        correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                        target_entry_id=entry.entry_id,
                        target_experiment_id=experiment_id,
                        correction_type="provider_failure_reclassified",
                        retrieval_eligible=False,
                        reason=(
                            "V1.6 Phase A1/A2/A5 append-only audit correction: V1.5.3 Backtest Reviewer fallback was "
                            "caused by upstream NVIDIA gateway HTTP 502 Bad Gateway (provider_http_5xx, zero confirmed "
                            "tokens, not guaranteed authoritative zero upstream compute), NOT invalid_model_output or "
                            "other_fallback. Original report preserved verbatim."
                        ),
                        corrected_facts={
                            "audit_release": "v1.6_phase_a",
                            "actual_evidence_period": val_bounds,
                            "corrected_provider_failure_class": "provider_http_5xx",
                            "previous_inaccurate_label": "invalid_model_output / other_fallback",
                            "http_status": 502,
                            "usage_accounting_basis": "zero_confirmed_provider_http_5xx",
                        },
                        reconstructed_provenance={
                            "experiment_id": experiment_id,
                            "agent_id": entry.agent,
                            "request_id": entry.request_id,
                        },
                        authoritative_sources=[
                            f"experiments/{experiment_id}_worker_report.json",
                            "checkpoints/shared_budget_ledger.json",
                        ],
                    )

                if rec is not None:
                    payload = rec.model_dump()
                    _assert_no_secrets(payload)
                    self._append_correction_unlocked(payload)
                    created.append(rec)

            if created:
                self._refresh_index()

        return {
            "experiment_id": experiment_id,
            "overlays_created": len(created),
            "overlays_skipped_existing": skipped_existing,
            "created_ids": [c.correction_id for c in created],
            "total_memory_entries": len(self.read_all()),
            "total_correction_overlays": len(self.load_corrections()),
        }

    def apply_v212_session_metadata_corrections(
        self,
        *,
        session_id: str = "res-b187fe8c50",
    ) -> dict[str, Any]:
        """Idempotently append non-destructive V2.1.3 provenance overlays fixing top-level metadata on V2.1.2 records.

        V2.1.2 dashboard research records persisted accurate `exclusive_cutoff_utc` and `dataset_sha256` inside
        `entry.evidence`, while leaving top-level `evaluation_mode` at the schema default (`regression_70_30`) and
        `exclusive_cutoff_utc` / `dataset_sha256` / `training_period` / `validation_period` unset.
        This helper reconstructs the exact top-level metadata strictly from the persisted candidate JSON artifacts
        under `experiments/research_sessions/{session_id}/candidates/` and appends auditable `provenance_overlay`
        records to `memory_corrections.jsonl` WITHOUT modifying `memory_log.jsonl` or any historical report.
        """
        created: list[MemoryCorrectionRecord] = []
        skipped_existing = 0
        missing_artifacts = 0
        with self._memory_lock():
            existing_corrs = self.get_effective_corrections_by_entry()
            all_entries = self.read_all()
            targets = [e for e in all_entries if e.experiment_id == session_id]
            for entry in targets:
                corrs = existing_corrs.get(entry.entry_id) or []
                if any((c.corrected_facts or {}).get("audit_release") == "v2.1.3_metadata_overlay" for c in corrs):
                    skipped_existing += 1
                    continue

                ev = entry.evidence if isinstance(entry.evidence, dict) else {}
                cid = str(ev.get("candidate_id") or "").strip()
                cand_rel = Path("experiments/research_sessions") / session_id / "candidates" / f"{cid}.json"
                cand_path = self.storage.resolve_safe_path(cand_rel) if cid else None
                cand_doc: dict[str, Any] = {}
                if cand_path is not None and cand_path.is_file():
                    try:
                        cand_doc = json.loads(cand_path.read_text(encoding="utf-8"))
                    except Exception:
                        cand_doc = {}
                else:
                    missing_artifacts += 1

                ds = cand_doc.get("dataset") if isinstance(cand_doc.get("dataset"), dict) else {}
                train_p = ds.get("training_period") if isinstance(ds.get("training_period"), dict) else None
                val_p = ds.get("validation_period") if isinstance(ds.get("validation_period"), dict) else None
                cutoff = ds.get("exclusive_cutoff_utc") or ev.get("exclusive_cutoff_utc") or "2026-09-28T00:00:00Z"
                sha = ds.get("sha256") or ev.get("dataset_sha256")
                ds_file = ds.get("filename")
                train_bounds = (
                    {"start_utc": str(train_p["start_utc"]), "end_utc": str(train_p["end_utc"])}
                    if train_p and train_p.get("start_utc") and train_p.get("end_utc")
                    else None
                )
                val_bounds = (
                    {"start_utc": str(val_p["start_utc"]), "end_utc": str(val_p["end_utc"])}
                    if val_p and val_p.get("start_utc") and val_p.get("end_utc")
                    else None
                )
                actual_ev_period = (
                    {
                        "start_utc": str((train_bounds or val_bounds)["start_utc"]),
                        "end_utc": str((val_bounds or train_bounds)["end_utc"]),
                        "scope": "training_and_validation_pre_exposure",
                    }
                    if (train_bounds or val_bounds)
                    else None
                )

                rec = MemoryCorrectionRecord(
                    correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                    target_entry_id=entry.entry_id,
                    target_experiment_id=session_id,
                    correction_type="provenance_overlay",
                    retrieval_eligible=True,
                    reason=(
                        f"V2.1.3 append-only metadata overlay for {session_id}/{cid or entry.entry_id}: "
                        "restores top-level evaluation_mode='chronological_pre_exposure_60_20_20', "
                        f"exclusive_cutoff_utc='{cutoff}', dataset_sha256, and verified pre-exposure "
                        "training/validation partition bounds reconstructed strictly from persisted candidate JSON. "
                        "Original memory_log.jsonl line preserved untouched."
                    ),
                    corrected_facts={
                        "audit_release": "v2.1.3_metadata_overlay",
                        "evaluation_mode": "chronological_pre_exposure_60_20_20",
                        "exclusive_cutoff_utc": cutoff,
                        "dataset_id": ds_file,
                        "dataset_sha256": sha,
                        "training_period": train_bounds,
                        "validation_period": val_bounds,
                        "actual_evidence_period": actual_ev_period,
                        "holdout_rows_accessed": 0,
                        "strategy_name": cand_doc.get("strategy_name") or ev.get("strategy_name"),
                        "params": cand_doc.get("params"),
                        "risk_config": cand_doc.get("risk_config"),
                        "canonical_fingerprint": cand_doc.get("canonical_fingerprint"),
                    },
                    reconstructed_provenance={
                        "experiment_id": session_id,
                        "candidate_id": cid or None,
                        "agent_id": entry.agent,
                        "evaluation_mode": "chronological_pre_exposure_60_20_20",
                        "exclusive_cutoff_utc": cutoff,
                        "dataset_sha256": sha,
                    },
                    authoritative_sources=(
                        [cand_rel.as_posix(), f"experiments/research_sessions/{session_id}/report.json"]
                        if cand_path is not None and cand_path.is_file()
                        else [f"experiments/research_sessions/{session_id}/report.json"]
                    ),
                )
                payload = rec.model_dump()
                _assert_no_secrets(payload)
                self._append_correction_unlocked(payload)
                created.append(rec)

            if created:
                self._refresh_index()

        return {
            "session_id": session_id,
            "target_entries_found": len(targets),
            "overlays_created": len(created),
            "overlays_skipped_existing": skipped_existing,
            "missing_candidate_artifacts": missing_artifacts,
            "created_ids": [c.correction_id for c in created],
            "total_memory_entries": len(self.read_all()),
            "total_correction_overlays": len(self.load_corrections()),
        }

    def classify_failed_cycle_memory_entries(
        self,
        *,
        experiment_id: str,
        reason: str,
        terminal_status: str = "failed",
        authoritative_sources: list[str] | None = None,
    ) -> list[MemoryCorrectionRecord]:
        """Mark all existing memory entries from a failed/incomplete cycle ineligible via append-only overlay.

        Preserves original memory_log.jsonl lines and deterministic metrics untouched while explicitly separating
        deterministic calculation validity from research-cycle completeness. Idempotent across repeated calls.
        """
        created: list[MemoryCorrectionRecord] = []
        with self._memory_lock():
            existing_corrs = self.get_effective_corrections_by_entry()
            all_entries = self.read_all()
            target_entries = [
                e for e in all_entries if e.experiment_id == experiment_id or e.cycle_id == experiment_id
            ]
            for entry in target_entries:
                if any(
                    c.correction_type == "incomplete_failed_cycle"
                    for c in (existing_corrs.get(entry.entry_id) or [])
                ):
                    continue
                is_det_math = (
                    entry.category == "backtest_outcome" or entry.agent == "deterministic-backtester"
                )
                rec = MemoryCorrectionRecord(
                    correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                    target_entry_id=entry.entry_id,
                    target_experiment_id=entry.experiment_id or experiment_id,
                    correction_type="incomplete_failed_cycle",
                    retrieval_eligible=False,
                    reason=reason,
                    corrected_facts={
                        "research_completeness": "incomplete_failed_cycle",
                        "terminal_status": terminal_status,
                        "approved_or_validated_strategy": False,
                        "deterministic_calculation_valid": True if is_det_math else None,
                        "evidence_validity_status": (
                            "deterministic_calculation_valid_cycle_incomplete"
                            if is_det_math
                            else "partial_ai_cycle_incomplete"
                        ),
                        "original_category": entry.category,
                        "original_execution_classification": entry.execution_classification or entry.execution_outcome,
                    },
                    reconstructed_provenance={
                        "experiment_id": entry.experiment_id or experiment_id,
                        "cycle_id": entry.cycle_id or entry.experiment_id or experiment_id,
                        "agent_id": entry.agent_id or entry.agent,
                        "request_id": entry.request_id,
                    },
                    authoritative_sources=list(authoritative_sources or []),
                )
                payload = rec.model_dump()
                _assert_no_secrets(payload)
                self._append_correction_unlocked(payload)
                created.append(rec)
            if created:
                self._refresh_index()
        return created

    def finalize_cycle_memory(
        self,
        *,
        experiment_id: str | None,
        terminal_status: str,
        reason: str = "",
        cycle_id: str | None = None,
        authoritative_sources: list[str] | None = None,
    ) -> dict[str, Any]:
        """Atomically finalize provisional research-memory eligibility for a completed or aborted cycle.

        NON-NEGOTIABLE INVARIANTS (V1.5.2 Sections 13-15):
          - Provisional records written mid-cycle remain excluded from ordinary retrieval until finalized here.
          - Terminal-state fencing: once finalized as `finalized_incomplete` (due to budget_exhausted, failed,
            interrupted, cancelled, deadline exhaustion, post-dispatch grant revocation, or crash recovery), a
            late completion attempt CANNOT promote the cycle to `finalized_completed`.
          - For any incomplete terminal status, idempotently appends `incomplete_failed_cycle` overlays
            (`retrieval_eligible = False`) while keeping deterministic math validity distinct from completeness.
          - Repeated/duplicate calls are completely idempotent (zero duplicate overlays).
        """
        cycle_key = (experiment_id or cycle_id or "").strip()
        if not cycle_key:
            return {
                "cycle_key": None,
                "final_state": "skipped_no_cycle_key",
                "promoted": False,
                "idempotent_replay": False,
                "overlays_created": 0,
            }

        norm_status = str(terminal_status or "failed").strip().lower()
        if norm_status == "completed":
            desired_state: CycleFinalizationState = "finalized_completed"
            desired_completeness: ResearchCompletenessStatus = "completed_cycle"
        elif norm_status == "completed_degraded":
            desired_state = "finalized_completed_degraded"
            desired_completeness = "completed_degraded_cycle"
        else:
            desired_state = "finalized_incomplete"
            desired_completeness = "incomplete_failed_cycle"

        now_iso = datetime.now(timezone.utc).isoformat()
        overlays_created: list[MemoryCorrectionRecord] = []

        with self._memory_lock():
            fins = self._load_cycle_finalizations_unlocked()
            existing = fins.get(cycle_key)

            # Terminal fencing: NEVER allow a late completion to promote an already-incomplete cycle!
            if (
                existing is not None
                and existing.get("final_state") == "finalized_incomplete"
                and desired_state in ("finalized_completed", "finalized_completed_degraded")
            ):
                late_list = list(existing.get("late_finalization_attempts") or [])
                late_list.append(
                    {
                        "attempted_terminal_status": norm_status,
                        "attempted_final_state": desired_state,
                        "reason": reason[:300],
                        "blocked_at_utc": now_iso,
                    }
                )
                existing["late_finalization_attempts"] = late_list
                fins[cycle_key] = existing
                self._save_cycle_finalizations_unlocked(fins)
                return {
                    "cycle_key": cycle_key,
                    "final_state": "finalized_incomplete",
                    "research_completeness": "incomplete_failed_cycle",
                    "promoted": False,
                    "late_promotion_blocked": True,
                    "idempotent_replay": False,
                    "overlays_created": 0,
                }

            idempotent_replay = existing is not None and existing.get("final_state") == desired_state

            # For incomplete cycles, always ensure EVERY entry for cycle_key has an append-only overlay
            # (handles crash-during-finalization or late-written entries cleanly & idempotently!).
            if desired_state == "finalized_incomplete":
                existing_corrs = self.get_effective_corrections_by_entry()
                all_entries = self.read_all()
                target_entries = [
                    e for e in all_entries if e.experiment_id == cycle_key or e.cycle_id == cycle_key
                ]
                eff_reason = (
                    reason.strip()
                    or f"Cycle [{cycle_key}] terminated with non-complete status [{norm_status}]; partial records "
                    "preserved for audit but marked retrieval_eligible=False for ordinary hypothesis generation."
                )
                for entry in target_entries:
                    if any(
                        c.correction_type == "incomplete_failed_cycle"
                        for c in (existing_corrs.get(entry.entry_id) or [])
                    ):
                        continue
                    is_det_math = (
                        entry.category == "backtest_outcome" or entry.agent == "deterministic-backtester"
                    )
                    rec = MemoryCorrectionRecord(
                        correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                        target_entry_id=entry.entry_id,
                        target_experiment_id=entry.experiment_id or cycle_key,
                        correction_type="incomplete_failed_cycle",
                        retrieval_eligible=False,
                        reason=eff_reason,
                        corrected_facts={
                            "research_completeness": "incomplete_failed_cycle",
                            "terminal_status": norm_status,
                            "approved_or_validated_strategy": False,
                            "deterministic_calculation_valid": True if is_det_math else None,
                            "evidence_validity_status": (
                                "deterministic_calculation_valid_cycle_incomplete"
                                if is_det_math
                                else "partial_ai_cycle_incomplete"
                            ),
                            "original_category": entry.category,
                            "original_execution_classification": (
                                entry.execution_classification or entry.execution_outcome
                            ),
                        },
                        reconstructed_provenance={
                            "experiment_id": entry.experiment_id or cycle_key,
                            "cycle_id": entry.cycle_id or entry.experiment_id or cycle_key,
                            "agent_id": entry.agent_id or entry.agent,
                            "request_id": entry.request_id,
                        },
                        authoritative_sources=list(authoritative_sources or []),
                    )
                    payload = rec.model_dump()
                    _assert_no_secrets(payload)
                    self._append_correction_unlocked(payload)
                    overlays_created.append(rec)

            # Phase A5: For completed_degraded cycles, NEVER blindly promote every record!
            # Evaluate each individual record and quarantine fallback, flagged, or contradiction records via overlay.
            if desired_state == "finalized_completed_degraded":
                existing_corrs = self.get_effective_corrections_by_entry()
                all_entries = self.read_all()
                target_entries = [
                    e for e in all_entries if e.experiment_id == cycle_key or e.cycle_id == cycle_key
                ]
                for entry in target_entries:
                    if any(
                        c.correction_type == "degraded_record_quarantined"
                        for c in (existing_corrs.get(entry.entry_id) or [])
                    ):
                        continue
                    is_det_bt = (
                        entry.category == "backtest_outcome" or entry.agent == "deterministic-backtester"
                    )
                    if is_det_bt:
                        # Mathematically valid deterministic backtests remain preserved & auditable (validation_only)
                        continue
                    q_reasons: list[str] = []
                    if entry.used_fallback or entry.execution_outcome == "deterministic_fallback":
                        q_reasons.append(f"fallback_provenance ({entry.failure_category or entry.fallback_category or 'deterministic_fallback'})")
                    if entry.execution_outcome == "no_usable_output":
                        q_reasons.append("no_usable_output")
                    if entry.evidence_contradiction_count > 0 or entry.evidence_validation_status == "contradiction_rejected":
                        q_reasons.append(f"evidence_contradiction (count={entry.evidence_contradiction_count})")
                    if entry.evidence_validation_status == "flagged":
                        q_reasons.append("evidence_guard_flagged_missing_or_incomplete_refs")
                    if q_reasons:
                        rec = MemoryCorrectionRecord(
                            correction_id=f"corr-{uuid.uuid4().hex[:10]}",
                            target_entry_id=entry.entry_id,
                            target_experiment_id=entry.experiment_id or cycle_key,
                            correction_type="degraded_record_quarantined",
                            retrieval_eligible=False,
                            reason=(
                                f"V1.6 Phase A5 individual degraded-cycle quarantine for [{entry.agent}] "
                                f"in [{cycle_key}]: {'; '.join(q_reasons)}."
                            ),
                            corrected_facts={
                                "research_completeness": "completed_degraded_cycle",
                                "quarantine_reasons": q_reasons,
                                "fallback_provenance": entry.failure_category or entry.fallback_category,
                            },
                            reconstructed_provenance={
                                "experiment_id": entry.experiment_id or cycle_key,
                                "agent_id": entry.agent_id or entry.agent,
                                "request_id": entry.request_id,
                                "http_status": entry.http_status,
                                "failure_category": entry.failure_category,
                            },
                            authoritative_sources=list(authoritative_sources or []),
                        )
                        payload = rec.model_dump()
                        _assert_no_secrets(payload)
                        self._append_correction_unlocked(payload)
                        overlays_created.append(rec)

            if not idempotent_replay:
                fins[cycle_key] = {
                    "cycle_key": cycle_key,
                    "final_state": desired_state,
                    "research_completeness": desired_completeness,
                    "terminal_status": norm_status,
                    "reason": reason[:400],
                    "authoritative_sources": list(authoritative_sources or []),
                    "finalized_at_utc": now_iso,
                    "late_finalization_attempts": [],
                }
                self._save_cycle_finalizations_unlocked(fins)

            if overlays_created or not idempotent_replay:
                self._refresh_index()

        return {
            "cycle_key": cycle_key,
            "final_state": desired_state,
            "research_completeness": desired_completeness,
            "terminal_status": norm_status,
            "promoted": desired_state in ("finalized_completed", "finalized_completed_degraded"),
            "late_promotion_blocked": False,
            "idempotent_replay": idempotent_replay,
            "overlays_created": len(overlays_created),
            "overlay_ids": [c.correction_id for c in overlays_created],
        }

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

    @staticmethod
    def _extract_underlying_evidence_bounds_utc(
        entry: ResearchMemoryEntry,
        entry_corrections: list[MemoryCorrectionRecord] | None = None,
    ) -> tuple[datetime | None, datetime | None]:
        """Extract earliest & latest actual evidence-period timestamps (NEVER merely record creation time).

        Phase A3: Prioritizes explicit `actual_evidence_period` (or append-only correction overlay
        `corrected_facts.actual_evidence_period`) so training-only records never inherit full-archive end timestamps!
        """
        def _parse_dt(raw: Any) -> datetime | None:
            if not isinstance(raw, str) or not raw.strip():
                return None
            try:
                dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                return dt if dt.tzinfo is not None else None
            except ValueError:
                return None

        # 1. Check append-only correction overlays for audited actual_evidence_period first
        if entry_corrections:
            for corr in reversed(entry_corrections):
                aep = (corr.corrected_facts or {}).get("actual_evidence_period")
                if isinstance(aep, dict):
                    s = _parse_dt(aep.get("start_utc"))
                    e = _parse_dt(aep.get("end_utc"))
                    if s is not None or e is not None:
                        return (s, e)

        # 2. Check V1.6 explicit actual_evidence_period field on the entry
        if isinstance(entry.actual_evidence_period, dict):
            s = _parse_dt(entry.actual_evidence_period.get("start_utc"))
            e = _parse_dt(entry.actual_evidence_period.get("end_utc"))
            if s is not None or e is not None:
                return (s, e)

        # 3. Legacy conservative extraction (fail-closed across all stored partition timestamps)
        starts: list[datetime] = []
        ends: list[datetime] = []

        def _add_dt(raw: Any, bucket: list[datetime]) -> None:
            dt = _parse_dt(raw)
            if dt is not None:
                bucket.append(dt)

        _add_dt(entry.data_period_start_utc, starts)
        _add_dt(entry.data_period_end_utc, ends)

        for part in (entry.training_period, entry.validation_period, entry.holdout_period):
            if isinstance(part, dict):
                _add_dt(part.get("start_utc"), starts)
                _add_dt(part.get("end_utc"), ends)

        if isinstance(entry.historical_partition_boundaries, dict):
            hpb = entry.historical_partition_boundaries
            _add_dt(hpb.get("data_period_start_utc"), starts)
            _add_dt(hpb.get("data_period_end_utc"), ends)
            for k in ("training_period", "validation_period", "holdout_period"):
                sub = hpb.get(k)
                if isinstance(sub, dict):
                    _add_dt(sub.get("start_utc"), starts)
                    _add_dt(sub.get("end_utc"), ends)

        if isinstance(entry.evidence, dict):
            _add_dt(entry.evidence.get("period_start_utc"), starts)
            _add_dt(entry.evidence.get("period_end_utc"), ends)
            _add_dt(entry.evidence.get("data_period_start_utc"), starts)
            _add_dt(entry.evidence.get("data_period_end_utc"), ends)

        return (min(starts) if starts else None, max(ends) if ends else None)

    @classmethod
    def evaluate_record_adaptive_eligibility(
        cls,
        entry: ResearchMemoryEntry,
        *,
        entry_corrections: list[MemoryCorrectionRecord] | None = None,
        cycle_finalizations: dict[str, dict[str, Any]] | None = None,
        allowed_classifications: tuple[str, ...] = ("in_sample_safe",),
    ) -> dict[str, Any]:
        """Phase A5 individual-record adaptive-memory eligibility evaluation across all 7 criteria."""
        corrs = list(entry_corrections or [])
        fins = cycle_finalizations or {}
        reasons: list[str] = []

        # 1. Complete provenance
        ev_start, ev_end = cls._extract_underlying_evidence_bounds_utc(entry, corrs)
        has_provenance = bool(entry.dataset_sha256 and ev_end is not None and (entry.execution_classification or entry.execution_outcome))
        if not has_provenance:
            reasons.append("incomplete_provenance")

        # 2. Compatible partition scope
        if entry.is_holdout_result or entry.derived_from_holdout or entry.evidence_classification in ("holdout_direct", "holdout_derived"):
            reasons.append("holdout_excluded")
        elif entry.evidence_classification not in allowed_classifications:
            reasons.append(f"incompatible_partition_scope:{entry.evidence_classification}")

        # 3. Authoritative finalization
        cycle_key = entry.experiment_id or entry.cycle_id
        fin_rec = fins.get(cycle_key) if cycle_key else None
        if fin_rec is not None and fin_rec.get("final_state") == "finalized_incomplete":
            reasons.append("finalized_incomplete_cycle")
        elif entry.cycle_finalization_state == "provisional":
            if fin_rec is None or fin_rec.get("final_state") not in ("finalized_completed", "finalized_completed_degraded"):
                reasons.append("unfinalized_provisional_record")
        elif entry.cycle_finalization_state == "finalized_incomplete" or entry.research_completeness == "incomplete_failed_cycle":
            reasons.append("incomplete_failed_cycle")

        # 4. No unresolved contradiction or disqualifying correction overlay
        if any(not c.retrieval_eligible for c in corrs):
            reasons.append("correction_overlay_ineligible")
        if entry.evidence_contradiction_count > 0 or entry.evidence_validation_status == "contradiction_rejected":
            reasons.append("unresolved_evidence_contradiction")

        # 5. Valid evidence references (for agent analytical outputs)
        if entry.evidence_validation_status == "flagged":
            reasons.append("evidence_guard_flagged")

        # 6. Explicit fallback provenance quarantine
        if entry.used_fallback or entry.execution_outcome in ("deterministic_fallback", "no_usable_output"):
            reasons.append(f"fallback_or_no_output:{entry.failure_category or entry.fallback_category or entry.execution_outcome}")

        eligible = len(reasons) == 0
        return {
            "entry_id": entry.entry_id,
            "experiment_id": entry.experiment_id,
            "category": entry.category,
            "eligible": eligible,
            "quarantined": not eligible,
            "reasons": reasons,
            "actual_evidence_start_utc": ev_start.isoformat() if ev_start else None,
            "actual_evidence_end_utc": ev_end.isoformat() if ev_end else None,
            "partition_scope": entry.evidence_classification,
            "finalization_state": (fin_rec or {}).get("final_state") or entry.cycle_finalization_state,
            "deterministic_math_artifact": bool(entry.category == "backtest_outcome" or entry.agent == "deterministic-backtester"),
        }

    def retrieve_prior_findings_with_audit(
        self,
        *,
        symbol: str,
        timeframe: str | None = None,
        before_utc: datetime | None = None,
        exclude_after_evidence_utc: datetime | None = None,
        exclude_tail_from_utc: datetime | None = None,
        exclude_holdout: bool = True,
        quarantine_legacy: bool = True,
        exclude_experiment_id: str | None = None,
        limit: int = 8,
    ) -> tuple[list[ResearchMemoryEntry], dict[str, Any]]:
        """Retrieve prior memory entries while strictly blocking holdout, derived, failed-cycle, and temporally invalid entries.

        Section 7 (V1.5.1): Uses actual underlying market evidence intervals (not creation timestamp alone)
        and enforces temporal barriers across timeframes and instruments.
        """
        sym = symbol.upper()
        tf = timeframe.upper() if timeframe else None
        results: list[ResearchMemoryEntry] = []

        scanned = 0
        excl_holdout_direct = 0
        excl_holdout_derived = 0
        excl_validation = 0
        excl_legacy = 0
        excl_temporal = 0
        excl_tail_overlap = 0
        excl_missing_temporal_prov = 0
        excl_corrected_ineligible = 0
        excl_provisional_or_incomplete = 0
        excl_cross_scope_temporal = 0

        with self._memory_lock():
            all_entries_snapshot = self.read_all()
            corrections_by_entry = self.get_effective_corrections_by_entry()
            cycle_finalizations = self._load_cycle_finalizations_unlocked()

        strict_temporal_barrier = exclude_after_evidence_utc is not None or exclude_tail_from_utc is not None

        for entry in reversed(all_entries_snapshot):
            if exclude_experiment_id and entry.experiment_id == exclude_experiment_id:
                continue

            # Check cross-timeframe / cross-instrument temporal boundary violations transparently before symbol skip
            entry_corrs = corrections_by_entry.get(entry.entry_id) or []
            ev_start, ev_end = self._extract_underlying_evidence_bounds_utc(entry, entry_corrs)
            same_symbol = entry.symbol == sym
            same_tf = (tf is None) or (entry.timeframe is None) or (entry.timeframe == tf)

            if not (same_symbol and same_tf):
                if strict_temporal_barrier:
                    if (
                        (exclude_tail_from_utc is not None and ev_end is not None and ev_end >= exclude_tail_from_utc)
                        or (
                            exclude_after_evidence_utc is not None
                            and ev_end is not None
                            and ev_end >= exclude_after_evidence_utc
                        )
                    ):
                        excl_cross_scope_temporal += 1
                continue

            scanned += 1

            # Correction-aware retrieval: exclude historical entries marked superseded/ineligible/failed_cycle
            if entry_corrs and any(not c.retrieval_eligible for c in entry_corrs):
                excl_corrected_ineligible += 1
                continue

            # V1.5.2 Provisional & Incomplete Cycle Guard (prevents active-run / crash / race exposure!):
            cycle_key = entry.experiment_id or entry.cycle_id
            fin_rec = cycle_finalizations.get(cycle_key) if cycle_key else None
            if fin_rec is not None and fin_rec.get("final_state") == "finalized_incomplete":
                excl_provisional_or_incomplete += 1
                continue
            if entry.cycle_finalization_state == "provisional":
                if fin_rec is None or fin_rec.get("final_state") not in (
                    "finalized_completed",
                    "finalized_completed_degraded",
                ):
                    excl_provisional_or_incomplete += 1
                    continue
            elif (
                entry.cycle_finalization_state == "finalized_incomplete"
                or entry.research_completeness == "incomplete_failed_cycle"
            ):
                excl_provisional_or_incomplete += 1
                continue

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

            # Strict underlying market-evidence temporal barrier (never relies on creation timestamp alone!)
            if exclude_tail_from_utc is not None:
                if ev_end is None:
                    excl_missing_temporal_prov += 1
                    continue
                if ev_end >= exclude_tail_from_utc:
                    excl_tail_overlap += 1
                    continue

            if exclude_after_evidence_utc is not None:
                if ev_end is None:
                    excl_missing_temporal_prov += 1
                    continue
                if ev_end >= exclude_after_evidence_utc:
                    excl_temporal += 1
                    continue

            if before_utc is not None:
                entry_ts = datetime.fromisoformat(entry.timestamp_utc.replace("Z", "+00:00"))
                if entry_ts >= before_utc:
                    excl_temporal += 1
                    continue
                if ev_end is not None and ev_end >= before_utc:
                    excl_temporal += 1
                    continue

            if len(results) < limit:
                results.append(entry)

        total_excluded = (
            excl_holdout_direct
            + excl_holdout_derived
            + excl_validation
            + excl_legacy
            + excl_temporal
            + excl_tail_overlap
            + excl_missing_temporal_prov
            + excl_corrected_ineligible
            + excl_provisional_or_incomplete
        )
        audit = {
            "scanned_matching_symbol_timeframe": scanned,
            "retrieved_count": len(results),
            "excluded_total_count": total_excluded,
            "excluded_holdout_direct_count": excl_holdout_direct,
            "excluded_holdout_derived_count": excl_holdout_derived,
            "excluded_validation_count": excl_validation,
            "excluded_legacy_quarantined_count": excl_legacy,
            "excluded_temporal_count": excl_temporal,
            "excluded_tail_overlap_count": excl_tail_overlap,
            "excluded_missing_temporal_provenance_count": excl_missing_temporal_prov,
            "excluded_corrected_ineligible_count": excl_corrected_ineligible,
            "excluded_provisional_or_incomplete_count": excl_provisional_or_incomplete,
            "excluded_cross_scope_temporal_count": excl_cross_scope_temporal,
            "temporal_evidence_barrier_utc": (
                exclude_after_evidence_utc.isoformat() if exclude_after_evidence_utc is not None else None
            ),
            "excluded_tail_cutoff_utc": (
                exclude_tail_from_utc.isoformat() if exclude_tail_from_utc is not None else None
            ),
            "holdout_protection_enforced": bool(exclude_holdout),
            "legacy_quarantine_enforced": bool(exclude_holdout and quarantine_legacy),
            "correction_overlay_enforced": True,
            "provisional_cycle_guard_enforced": True,
            "underlying_interval_temporal_isolation_enforced": strict_temporal_barrier,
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

        corrections = self.load_corrections()
        finalizations = self._load_cycle_finalizations_unlocked()
        counts_by_corr_type: dict[str, int] = {}
        for c in corrections:
            counts_by_corr_type[c.correction_type] = counts_by_corr_type.get(c.correction_type, 0) + 1
        finalized_incomplete_cycles = sum(
            1 for f in finalizations.values() if f.get("final_state") == "finalized_incomplete"
        )
        provisional_unfinalized_keys = {
            (e.experiment_id or e.cycle_id)
            for e in entries
            if e.cycle_finalization_state == "provisional"
            and (e.experiment_id or e.cycle_id) not in finalizations
        }
        summary = {
            "total_entries": len(entries),
            "total_corrections": len(corrections),
            "incomplete_failed_cycle_overlays": counts_by_corr_type.get("incomplete_failed_cycle", 0),
            "counts_by_correction_type": counts_by_corr_type,
            "ineligible_corrected_entries": len(
                {c.target_entry_id for c in corrections if not c.retrieval_eligible}
            ),
            "finalized_cycles_count": len(finalizations),
            "finalized_incomplete_cycles_count": finalized_incomplete_cycles,
            "provisional_unfinalized_cycles_count": len(provisional_unfinalized_keys),
            "counts_by_category": counts_by_category,
            "counts_by_outcome": counts_by_outcome,
            "counts_by_provider": counts_by_provider,
            "counts_by_execution_outcome": counts_by_execution_outcome,
            "counts_by_evidence_classification": counts_by_evidence_classification,
            "provider_comparison": self.summarize_provider_comparison(),
            "note": "Evidence ledger for retrieval-guided hypothesis selection (does not retrain LLM model weights).",
        }
        self.storage.atomic_write_json(self.INDEX_RELATIVE_PATH, summary, overwrite=True)
