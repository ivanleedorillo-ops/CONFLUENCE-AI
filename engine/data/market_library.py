"""Historical Market Library scanner, overlap detector, and cross-dataset holdout exposure registry.

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS:
  - Read-only inspection of immutable raw and versioned processed Parquet artifacts (never overwrites datasets).
  - Tracks overlapping historical UTC periods across different dataset UUIDs/files so a newly ingested file
    covering an already-inspected historical window is NEVER mislabeled as an untouched independent holdout.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.storage import ResearchStorage


@dataclass
class HoldoutExposureRecord:
    symbol: str
    timeframe: str
    dataset_id: str | None
    dataset_sha256: str | None
    period_start_utc: str
    period_end_utc: str
    holdout_start_utc: str
    holdout_end_utc: str
    experiment_id: str
    evaluation_mode: str
    recorded_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class HistoricalExposureEntry:
    """V1.5 granular exposure entry persisted in market_data/exposure_registry/exposure_registry.json."""

    exposure_id: str
    symbol: str
    timeframe: str
    broker_source: str
    period_start_utc: str
    period_end_utc: str
    dataset_id: str | None
    dataset_sha256: str | None
    experiment_id: str | None
    evidence_origin: str
    exposure_types: list[str]
    human_or_model_access: str = "unknown"
    notes: str = ""
    recorded_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


RESEARCH_EXPOSURE_TYPES: frozenset[str] = frozenset(
    {
        "training",
        "validation",
        "holdout",
        "derived_evidence",
        "prior_research_access",
    }
)

# Conservative USD macro-regime linkage pairs (e.g. XAUUSD and EURUSD share USD macro shocks)
CONSERVATIVE_CROSS_INSTRUMENT_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"EURUSD", "XAUUSD", "GBPUSD", "USDJPY"}),
)


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(timezone.utc)


def periods_overlap(start_a: str, end_a: str, start_b: str, end_b: str) -> tuple[bool, float]:
    """Return (overlaps, overlap_days) for two UTC ISO intervals."""
    sa, ea = _parse_iso(start_a), _parse_iso(end_a)
    sb, eb = _parse_iso(start_b), _parse_iso(end_b)
    lo = max(sa, sb)
    hi = min(ea, eb)
    if lo < hi:
        return True, round((hi - lo).total_seconds() / 86400.0, 2)
    return False, 0.0


class HistoricalMarketLibrary:
    """Indexes local market datasets, diagnoses coverage/spread quality, and tracks cross-dataset period overlaps."""

    EXPOSURE_REGISTRY_REL_PATH = Path("research_memory/holdout_exposure_registry.json")
    V15_EXPOSURE_REGISTRY_REL_PATH = Path("market_data/exposure_registry/exposure_registry.json")
    MANIFESTS_DIR_REL = Path("market_data/manifests")
    QUALITY_REPORTS_DIR_REL = Path("market_data/quality_reports")
    ACQUISITION_CHECKPOINTS_DIR_REL = Path("market_data/acquisition_checkpoints")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()

    def scan_processed_datasets(self) -> list[dict[str, Any]]:
        """Read all *.meta.json manifests under market_data/processed without modifying any files."""
        processed_dir = self.storage.root / "market_data" / "processed"
        if not processed_dir.is_dir():
            return []

        datasets: list[dict[str, Any]] = []
        for meta_file in sorted(processed_dir.glob("*.meta.json")):
            try:
                raw = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            val = raw.get("validation") or {}
            p_start = raw.get("period_start")
            p_end = raw.get("period_end")
            span_days = None
            if p_start and p_end:
                try:
                    span_days = round((_parse_iso(p_end) - _parse_iso(p_start)).total_seconds() / 86400.0, 2)
                except Exception:  # noqa: BLE001
                    span_days = None
            datasets.append(
                {
                    "meta_file": meta_file.name,
                    "storage_path": raw.get("storage_path"),
                    "symbol": str(raw.get("symbol", "")).upper(),
                    "timeframe": str(raw.get("timeframe", "")).upper(),
                    "source": raw.get("source"),
                    "bar_count": int(raw.get("bar_count", 0)),
                    "period_start_utc": p_start,
                    "period_end_utc": p_end,
                    "span_days": span_days,
                    "sha256": raw.get("sha256"),
                    "raw_sha256": raw.get("raw_sha256"),
                    "validation_is_valid": bool(val.get("is_valid", False)),
                    "unexpected_gap_count": val.get("unexpected_gap_count"),
                    "weekend_gap_count": val.get("weekend_gap_count"),
                    "daily_rollover_gap_count": val.get("daily_rollover_gap_count"),
                    "zero_spread_bar_count": val.get("zero_spread_bar_count"),
                    "max_spread_points": val.get("max_spread_points"),
                }
            )
        return datasets

    def detect_dataset_overlaps(self, datasets: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Detect overlapping historical time ranges across distinct datasets of the same symbol."""
        items = datasets if datasets is not None else self.scan_processed_datasets()
        overlaps: list[dict[str, Any]] = []
        for i in range(len(items)):
            a = items[i]
            if not a.get("period_start_utc") or not a.get("period_end_utc"):
                continue
            for j in range(i + 1, len(items)):
                b = items[j]
                if a["symbol"] != b["symbol"] or a["timeframe"] != b["timeframe"]:
                    continue
                if not b.get("period_start_utc") or not b.get("period_end_utc"):
                    continue
                ov, ov_days = periods_overlap(
                    a["period_start_utc"], a["period_end_utc"], b["period_start_utc"], b["period_end_utc"]
                )
                if ov:
                    overlaps.append(
                        {
                            "symbol": a["symbol"],
                            "timeframe": a["timeframe"],
                            "dataset_a": a["meta_file"],
                            "dataset_a_sha256": a["sha256"],
                            "dataset_b": b["meta_file"],
                            "dataset_b_sha256": b["sha256"],
                            "overlap_days": ov_days,
                            "warning": (
                                f"Datasets [{a['meta_file']}] and [{b['meta_file']}] overlap by {ov_days:.1f} days; "
                                "a distinct dataset identifier does NOT guarantee unseen historical evidence."
                            ),
                        }
                    )
        return overlaps

    def load_holdout_registry(self) -> list[HoldoutExposureRecord]:
        path = self.storage.resolve_safe_path(self.EXPOSURE_REGISTRY_REL_PATH)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        return [HoldoutExposureRecord(**item) for item in raw]

    def record_holdout_inspection(self, record: HoldoutExposureRecord) -> HoldoutExposureRecord:
        records = self.load_holdout_registry()
        # Idempotent by experiment_id
        filtered = [r for r in records if r.experiment_id != record.experiment_id]
        filtered.append(record)
        self.storage.atomic_write_json(
            self.EXPOSURE_REGISTRY_REL_PATH,
            [asdict(r) for r in filtered],
            overwrite=True,
        )
        return record

    def check_period_holdout_overlap(
        self,
        *,
        symbol: str,
        timeframe: str,
        holdout_start_utc: str,
        holdout_end_utc: str,
        dataset_sha256: str | None = None,
        exclude_experiment_id: str | None = None,
    ) -> dict[str, Any]:
        """Verify whether a candidate holdout period overlaps ANY previously inspected holdout (even across different dataset IDs!)."""
        sym = symbol.upper()
        tf = timeframe.upper()
        matches: list[dict[str, Any]] = []
        for rec in self.load_holdout_registry():
            if exclude_experiment_id and rec.experiment_id == exclude_experiment_id:
                continue
            if rec.symbol != sym:
                continue
            ov, ov_days = periods_overlap(holdout_start_utc, holdout_end_utc, rec.holdout_start_utc, rec.holdout_end_utc)
            same_sha = bool(dataset_sha256 and rec.dataset_sha256 == dataset_sha256)
            if ov or same_sha:
                matches.append(
                    {
                        "experiment_id": rec.experiment_id,
                        "timeframe": rec.timeframe,
                        "dataset_id": rec.dataset_id,
                        "dataset_sha256": rec.dataset_sha256,
                        "overlap_days": ov_days,
                        "same_timeframe": rec.timeframe == tf,
                        "cross_dataset_overlap": bool(dataset_sha256 and rec.dataset_sha256 != dataset_sha256),
                    }
                )
        return {
            "overlapping_period_detected": len(matches) > 0,
            "overlap_count": len(matches),
            "overlapping_inspections": matches[:20],
        }

    def coverage_report(self) -> dict[str, Any]:
        datasets = self.scan_processed_datasets()
        overlaps = self.detect_dataset_overlaps(datasets)
        holdouts = self.load_holdout_registry()

        by_instrument: dict[str, list[dict[str, Any]]] = {}
        for d in datasets:
            key = f"{d['symbol']}_{d['timeframe']}"
            by_instrument.setdefault(key, []).append(d)

        targets = [f"{s}_{t}" for s in ("EURUSD", "XAUUSD") for t in ("M15", "H1", "H4")]
        missing_targets = [t for t in targets if t not in by_instrument]
        short_window_targets = [
            k for k, items in by_instrument.items() if max((i.get("span_days") or 0.0) for i in items) < 180.0
        ]

        return {
            "datasets_count": len(datasets),
            "target_coverage_matrix": targets,
            "missing_targets": missing_targets,
            "short_window_under_180d": sorted(short_window_targets),
            "datasets": datasets,
            "cross_dataset_overlaps": overlaps,
            "holdout_inspections_recorded": len(holdouts),
        }

    # ------------------------------------------------------------------
    # V1.5 Extended Historical Exposure Registry (Section 15)
    # ------------------------------------------------------------------
    def load_v15_exposure_registry(self) -> list[HistoricalExposureEntry]:
        path = self.storage.resolve_safe_path(self.V15_EXPOSURE_REGISTRY_REL_PATH)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        entries: list[HistoricalExposureEntry] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                entries.append(HistoricalExposureEntry(**item))
            except TypeError:
                continue
        return entries

    def record_exposure_entry(self, entry: HistoricalExposureEntry) -> HistoricalExposureEntry:
        """Idempotently persist a historical exposure record under market_data/exposure_registry/."""
        existing = self.load_v15_exposure_registry()
        filtered = [e for e in existing if e.exposure_id != entry.exposure_id]
        filtered.append(entry)
        self.storage.atomic_write_json(
            self.V15_EXPOSURE_REGISTRY_REL_PATH,
            [asdict(e) for e in filtered],
            overwrite=True,
        )
        return entry

    def seed_exposure_registry_from_history(self) -> dict[str, Any]:
        """Idempotently backfill historical exposures from existing V1.1–V1.4 research artifacts.

        Inspects:
          - market_data/processed/*.meta.json (existing baseline datasets, e.g. 2026-09-28..2026-12-25)
          - research_memory/research_registry.json (prior experiments)
          - research_memory/memory_log.jsonl (prior training/validation/holdout/derived agent outputs)
          - research_memory/holdout_exposure_registry.json (explicit holdout inspections)
        Never mutates or deletes any historical file.
        """
        added: list[str] = []
        existing_ids = {e.exposure_id for e in self.load_v15_exposure_registry()}

        def _upsert(entry: HistoricalExposureEntry) -> None:
            if entry.exposure_id not in existing_ids:
                self.record_exposure_entry(entry)
                existing_ids.add(entry.exposure_id)
                added.append(entry.exposure_id)

        # 1. Existing processed baseline datasets (administrative quality + baseline registration)
        processed = self.scan_processed_datasets()
        baseline_windows_by_sym: dict[str, tuple[str, str, str | None]] = {}
        for d in processed:
            p_start = d.get("period_start_utc")
            p_end = d.get("period_end_utc")
            sym = str(d.get("symbol") or "").upper()
            tf = str(d.get("timeframe") or "").upper()
            sha = d.get("sha256")
            if not (sym and tf and p_start and p_end):
                continue
            span = d.get("span_days") or 0.0
            if span < 180.0:
                baseline_windows_by_sym.setdefault(sym, (p_start, p_end, sha))
                exp_id = f"seed-baseline-{sym}-{tf}-{(sha or 'nosha')[:12]}"
                _upsert(
                    HistoricalExposureEntry(
                        exposure_id=exp_id,
                        symbol=sym,
                        timeframe=tf,
                        broker_source=str(d.get("source") or "mt5"),
                        period_start_utc=p_start,
                        period_end_utc=p_end,
                        dataset_id=None,
                        dataset_sha256=sha,
                        experiment_id="v1_baseline_archive",
                        evidence_origin="historical_v1_88d_baseline",
                        exposure_types=["administrative_quality", "prior_research_access"],
                        human_or_model_access="v1_to_v143_human_and_model_inspected",
                        notes=(
                            "Original 88-day V1 historical baseline period (~2026-09-28 to 2026-12-25) "
                            "previously inspected across V1.1–V1.4.3B experiments; NOT unseen data."
                        ),
                    )
                )

        # 2. Existing research_memory/research_registry.json experiments
        reg_path = self.storage.root / "research_memory" / "research_registry.json"
        if reg_path.is_file():
            try:
                reg_items = json.loads(reg_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                reg_items = []
            if isinstance(reg_items, list):
                for rec in reg_items:
                    if not isinstance(rec, dict):
                        continue
                    sym = str(rec.get("symbol") or "").upper()
                    tf = str(rec.get("timeframe") or "").upper()
                    eid = str(rec.get("experiment_id") or "")
                    if not (sym and tf and eid):
                        continue
                    p_start = rec.get("period_start_utc") or (baseline_windows_by_sym.get(sym, (None, None, None))[0])
                    p_end = rec.get("period_end_utc") or (baseline_windows_by_sym.get(sym, (None, None, None))[1])
                    if not (p_start and p_end):
                        continue
                    eval_mode = str(rec.get("evaluation_mode") or "regression_70_30")
                    exp_types = ["training", "validation", "derived_evidence", "prior_research_access"]
                    if eval_mode == "regression_70_30" or bool(rec.get("holdout_unlocked", False)):
                        exp_types.append("holdout")
                    exp_id = f"seed-reg-{eid}"
                    _upsert(
                        HistoricalExposureEntry(
                            exposure_id=exp_id,
                            symbol=sym,
                            timeframe=tf,
                            broker_source="mt5",
                            period_start_utc=str(p_start),
                            period_end_utc=str(p_end),
                            dataset_id=rec.get("dataset_id"),
                            dataset_sha256=rec.get("dataset_sha256"),
                            experiment_id=eid,
                            evidence_origin=f"research_registry:{eval_mode}",
                            exposure_types=sorted(set(exp_types)),
                            human_or_model_access="ai_agent_and_operator_reviewed",
                            notes=f"Seeded from research_registry.json ({rec.get('strategy_name')}, {eval_mode}).",
                        )
                    )

        # 3. Existing research_memory/memory_log.jsonl entries (covers V1.2–V1.4.3B including 70/30 OOS & partial XAUUSD!)
        mem_path = self.storage.root / "research_memory" / "memory_log.jsonl"
        if mem_path.is_file():
            seen_exp_keys: set[tuple[str, str, str]] = set()
            for raw_line in mem_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(item, dict):
                    continue
                ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
                sym = str(item.get("symbol") or ev.get("symbol") or "").upper()
                tf = str(item.get("timeframe") or ev.get("timeframe") or "").upper()
                eid = str(item.get("experiment_id") or "")
                if not (sym and tf and eid):
                    continue
                key = (eid, sym, tf)
                if key in seen_exp_keys:
                    continue
                seen_exp_keys.add(key)
                p_start = (
                    item.get("data_period_start_utc")
                    or ev.get("period_start_utc")
                    or (baseline_windows_by_sym.get(sym, (None, None, None))[0])
                )
                p_end = (
                    item.get("data_period_end_utc")
                    or ev.get("period_end_utc")
                    or (baseline_windows_by_sym.get(sym, (None, None, None))[1])
                )
                if not (p_start and p_end):
                    continue
                exp_types = ["training", "validation", "derived_evidence", "prior_research_access"]
                if bool(item.get("is_holdout_result")) or bool(item.get("derived_from_holdout")) or str(item.get("evaluation_stage", "")) in ("holdout", "oos_70_30"):
                    exp_types.append("holdout")
                exp_id = f"seed-mem-{eid}-{sym}-{tf}"
                _upsert(
                    HistoricalExposureEntry(
                        exposure_id=exp_id,
                        symbol=sym,
                        timeframe=tf,
                        broker_source="mt5",
                        period_start_utc=str(p_start),
                        period_end_utc=str(p_end),
                        dataset_id=item.get("dataset_id"),
                        dataset_sha256=item.get("dataset_sha256"),
                        experiment_id=eid,
                        evidence_origin=f"memory_log:{item.get('evidence_classification') or 'historical'}",
                        exposure_types=sorted(set(exp_types)),
                        human_or_model_access="ai_agent_and_operator_reviewed",
                        notes=f"Seeded from memory_log.jsonl experiment {eid} ({sym} {tf}).",
                    )
                )

        # 4. Existing legacy holdout_exposure_registry.json
        for hrec in self.load_holdout_registry():
            exp_id = f"seed-holdout-{hrec.experiment_id}"
            _upsert(
                HistoricalExposureEntry(
                    exposure_id=exp_id,
                    symbol=hrec.symbol.upper(),
                    timeframe=hrec.timeframe.upper(),
                    broker_source="mt5",
                    period_start_utc=hrec.holdout_start_utc,
                    period_end_utc=hrec.holdout_end_utc,
                    dataset_id=hrec.dataset_id,
                    dataset_sha256=hrec.dataset_sha256,
                    experiment_id=hrec.experiment_id,
                    evidence_origin=f"holdout_registry:{hrec.evaluation_mode}",
                    exposure_types=["holdout", "prior_research_access"],
                    human_or_model_access="holdout_inspected",
                    notes="Seeded from research_memory/holdout_exposure_registry.json.",
                )
            )

        all_entries = self.load_v15_exposure_registry()
        return {
            "seeded_new_entries": len(added),
            "total_exposure_entries": len(all_entries),
            "new_exposure_ids": added,
        }

    def check_interval_exposure(
        self,
        *,
        symbol: str,
        timeframe: str,
        start_utc: str,
        end_utc: str,
        dataset_sha256: str | None = None,
        include_administrative_only: bool = False,
    ) -> dict[str, Any]:
        """Inspect whether [start_utc, end_utc] overlaps prior exposures across versions, timeframes, and conservatively across instruments."""
        sym = symbol.upper().strip()
        tf = timeframe.upper().strip()
        entries = self.load_v15_exposure_registry()

        same_symbol_same_tf: list[dict[str, Any]] = []
        cross_timeframe_same_symbol: list[dict[str, Any]] = []
        conservative_cross_instrument: list[dict[str, Any]] = []
        administrative_only_matches: list[dict[str, Any]] = []

        sym_groups = [g for g in CONSERVATIVE_CROSS_INSTRUMENT_GROUPS if sym in g]

        for entry in entries:
            is_research_exposed = any(t in RESEARCH_EXPOSURE_TYPES for t in entry.exposure_types)
            if not is_research_exposed and not include_administrative_only:
                ov_admin, ov_admin_days = periods_overlap(start_utc, end_utc, entry.period_start_utc, entry.period_end_utc)
                if ov_admin and entry.symbol.upper() == sym:
                    administrative_only_matches.append(
                        {
                            "exposure_id": entry.exposure_id,
                            "symbol": entry.symbol,
                            "timeframe": entry.timeframe,
                            "overlap_days": ov_admin_days,
                            "exposure_types": entry.exposure_types,
                        }
                    )
                continue

            ov, ov_days = periods_overlap(start_utc, end_utc, entry.period_start_utc, entry.period_end_utc)
            if not ov:
                continue

            match_payload = {
                "exposure_id": entry.exposure_id,
                "symbol": entry.symbol,
                "timeframe": entry.timeframe,
                "broker_source": entry.broker_source,
                "period_start_utc": entry.period_start_utc,
                "period_end_utc": entry.period_end_utc,
                "overlap_days": ov_days,
                "dataset_sha256": entry.dataset_sha256,
                "cross_version_overlap": bool(dataset_sha256 and entry.dataset_sha256 and entry.dataset_sha256 != dataset_sha256),
                "experiment_id": entry.experiment_id,
                "evidence_origin": entry.evidence_origin,
                "exposure_types": entry.exposure_types,
                "human_or_model_access": entry.human_or_model_access,
            }
            if entry.symbol.upper() == sym and entry.timeframe.upper() == tf:
                same_symbol_same_tf.append(match_payload)
            elif entry.symbol.upper() == sym:
                cross_timeframe_same_symbol.append(match_payload)
            elif any(entry.symbol.upper() in g for g in sym_groups):
                conservative_cross_instrument.append(match_payload)

        direct_or_tf_exposed = len(same_symbol_same_tf) > 0 or len(cross_timeframe_same_symbol) > 0
        cross_inst_exposed = len(conservative_cross_instrument) > 0
        any_research_overlap = direct_or_tf_exposed or cross_inst_exposed

        earliest_exposed_start: str | None = None
        all_matches = same_symbol_same_tf + cross_timeframe_same_symbol + conservative_cross_instrument
        if all_matches:
            earliest_dt = min(_parse_iso(m["period_start_utc"]) for m in all_matches)
            earliest_exposed_start = earliest_dt.isoformat()

        return {
            "symbol": sym,
            "timeframe": tf,
            "checked_start_utc": start_utc,
            "checked_end_utc": end_utc,
            "any_research_exposure_overlap": any_research_overlap,
            "direct_same_symbol_timeframe_overlap": len(same_symbol_same_tf) > 0,
            "cross_timeframe_same_symbol_overlap": len(cross_timeframe_same_symbol) > 0,
            "conservative_cross_instrument_overlap": cross_inst_exposed,
            "earliest_overlapping_exposure_start_utc": earliest_exposed_start,
            "same_symbol_same_tf_matches": same_symbol_same_tf[:20],
            "cross_timeframe_matches": cross_timeframe_same_symbol[:20],
            "conservative_cross_instrument_matches": conservative_cross_instrument[:20],
            "administrative_only_matches_count": len(administrative_only_matches),
            "epistemic_classification": (
                "previously_inspected_overlap_detected"
                if any_research_overlap
                else "known_unexposed_within_confluence_ai_not_prospective"
            ),
            "llm_pretraining_caveat": (
                "CONFLUENCE AI tracks local experimental exposure only and cannot verify whether "
                "external pretrained LLMs encountered historical market periods during model pretraining. "
                "Only future prospective market data collected strictly after experiment design is fully independent."
            ),
        }

    # ------------------------------------------------------------------
    # V1.5 Protected Historical Partitions & Eligibility (Section 16)
    # ------------------------------------------------------------------
    def evaluate_protected_partition_eligibility(
        self,
        *,
        symbol: str,
        timeframe: str,
        period_start_utc: str,
        period_end_utc: str,
        bar_count: int,
        dataset_sha256: str | None = None,
        quality_status: str = "validated",
        is_regression_baseline: bool = False,
    ) -> dict[str, Any]:
        """Inspect exposure registry BEFORE designating any final 20% partition as an untouched holdout."""
        sym = symbol.upper().strip()
        tf = timeframe.upper().strip()
        start_dt = _parse_iso(period_start_utc)
        end_dt = _parse_iso(period_end_utc)
        span_days = round((end_dt - start_dt).total_seconds() / 86400.0, 2)

        if quality_status == "quarantined":
            return {
                "symbol": sym,
                "timeframe": tf,
                "span_days": span_days,
                "bar_count": int(bar_count),
                "research_eligibility": "quarantined",
                "protected_period_status": "quarantined_ineligible",
                "naive_final_20pct_independent": False,
                "final_holdout_locked": True,
                "operator_approval_required_for_protocol": True,
                "proposed_alternatives": [],
                "reason": "Dataset failed fatal data-quality validation and is quarantined.",
            }

        # Compute chronological 60/20/20 boundaries by calendar span approximation
        total_delta = end_dt - start_dt
        train_end_dt = start_dt + timedelta(seconds=total_delta.total_seconds() * 0.60)
        val_end_dt = start_dt + timedelta(seconds=total_delta.total_seconds() * 0.80)

        full_exposure = self.check_interval_exposure(
            symbol=sym,
            timeframe=tf,
            start_utc=period_start_utc,
            end_utc=period_end_utc,
            dataset_sha256=dataset_sha256,
        )
        naive_holdout_exposure = self.check_interval_exposure(
            symbol=sym,
            timeframe=tf,
            start_utc=val_end_dt.isoformat(),
            end_utc=period_end_utc,
            dataset_sha256=dataset_sha256,
        )

        overlaps_prior = bool(naive_holdout_exposure["any_research_exposure_overlap"])
        naive_independent = (not overlaps_prior) and span_days >= 180.0 and (not is_regression_baseline)

        proposed_alternatives: list[dict[str, Any]] = []
        pre_exposure_window: dict[str, Any] | None = None

        if overlaps_prior and full_exposure.get("earliest_overlapping_exposure_start_utc"):
            cutoff_dt = _parse_iso(str(full_exposure["earliest_overlapping_exposure_start_utc"]))
            # Enforce clean chronological truncation strictly prior to earliest exposed date
            pre_span_days = round((cutoff_dt - start_dt).total_seconds() / 86400.0, 2)
            if pre_span_days >= 365.0:
                pre_delta = cutoff_dt - start_dt
                alt_train_end = start_dt + timedelta(seconds=pre_delta.total_seconds() * 0.60)
                alt_val_end = start_dt + timedelta(seconds=pre_delta.total_seconds() * 0.80)
                alt_holdout_check = self.check_interval_exposure(
                    symbol=sym,
                    timeframe=tf,
                    start_utc=alt_val_end.isoformat(),
                    end_utc=cutoff_dt.isoformat(),
                    dataset_sha256=dataset_sha256,
                )
                pre_exposure_window = {
                    "protocol_id": "chronological_pre_exposure_60_20_20",
                    "cutoff_utc": cutoff_dt.isoformat(),
                    "pre_exposure_span_days": pre_span_days,
                    "train_start_utc": start_dt.isoformat(),
                    "train_end_utc": alt_train_end.isoformat(),
                    "validation_start_utc": alt_train_end.isoformat(),
                    "validation_end_utc": alt_val_end.isoformat(),
                    "sealed_holdout_start_utc": alt_val_end.isoformat(),
                    "sealed_holdout_end_utc": cutoff_dt.isoformat(),
                    "confluence_ai_unexposed_holdout": not alt_holdout_check["any_research_exposure_overlap"],
                    "excluded_tail_start_utc": cutoff_dt.isoformat(),
                    "excluded_tail_end_utc": end_dt.isoformat(),
                    "requires_operator_approval": True,
                    "epistemic_note": (
                        "Unexposed within CONFLUENCE AI research history, preserving strict chronological order. "
                        "Still historical data (not prospective future market data)."
                    ),
                }
                proposed_alternatives.append(pre_exposure_window)

        forward_policy = {
            "protocol_id": "prospective_forward_data_collection",
            "collect_bars_strictly_after_utc": end_dt.isoformat(),
            "requires_operator_approval": True,
            "description": (
                "Seal all newly completed broker bars arriving strictly AFTER the current archive end date "
                f"({end_dt.date().isoformat()}) as a genuinely prospective out-of-time holdout for future validation."
            ),
        }
        proposed_alternatives.append(forward_policy)

        if is_regression_baseline or span_days < 180.0:
            eligibility = "regression_baseline_only"
            protected_status = "previously_inspected_regression_window"
        elif overlaps_prior:
            eligibility = "research_ready_overlapping_tail_requires_protocol"
            protected_status = "naive_final_20pct_overlaps_prior_exposure"
        else:
            eligibility = "research_ready_unexposed_confluence_window"
            protected_status = "sealed_unexposed_within_confluence_ai"

        return {
            "symbol": sym,
            "timeframe": tf,
            "span_days": span_days,
            "bar_count": int(bar_count),
            "research_eligibility": eligibility,
            "protected_period_status": protected_status,
            "final_holdout_locked": True,
            "naive_60_20_20_boundaries": {
                "train_start_utc": start_dt.isoformat(),
                "train_end_utc": train_end_dt.isoformat(),
                "validation_start_utc": train_end_dt.isoformat(),
                "validation_end_utc": val_end_dt.isoformat(),
                "proposed_final_20pct_start_utc": val_end_dt.isoformat(),
                "proposed_final_20pct_end_utc": end_dt.isoformat(),
            },
            "naive_final_20pct_independent": naive_independent,
            "naive_final_20pct_overlaps_prior_exposure": overlaps_prior,
            "naive_holdout_exposure_audit": naive_holdout_exposure,
            "full_period_exposure_audit": full_exposure,
            "pre_exposure_chronological_alternative": pre_exposure_window,
            "forward_data_collection_policy": forward_policy,
            "proposed_alternatives": proposed_alternatives,
            "operator_approval_required_for_protocol": overlaps_prior,
            "protected_stats_redacted": True,
        }

    # ------------------------------------------------------------------
    # V1.5 Comprehensive Library Inventory (Sections 12, 18)
    # ------------------------------------------------------------------
    def _load_v2_manifests(self) -> list[dict[str, Any]]:
        man_dir = self.storage.root / self.MANIFESTS_DIR_REL
        if not man_dir.is_dir():
            return []
        manifests: list[dict[str, Any]] = []
        for f in sorted(man_dir.glob("*.json")):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(doc, dict):
                    manifests.append(doc)
            except Exception:  # noqa: BLE001
                continue
        return manifests

    def _load_acquisition_checkpoints(self) -> list[dict[str, Any]]:
        cp_dir = self.storage.root / self.ACQUISITION_CHECKPOINTS_DIR_REL
        if not cp_dir.is_dir():
            return []
        checkpoints: list[dict[str, Any]] = []
        for f in sorted(cp_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(doc, dict):
                    checkpoints.append(doc)
            except Exception:  # noqa: BLE001
                continue
        return checkpoints[:15]

    def library_inventory(self, *, storage_quota_mb: int = 2048, include_protected_stats: bool = False) -> dict[str, Any]:
        """Build complete non-leaking V1.5 Market Library inventory for CLI and Dashboard."""
        v2_manifests = self._load_v2_manifests()
        v2_by_sha = {str(m.get("sha256") or ""): m for m in v2_manifests if m.get("sha256")}
        legacy_processed = self.scan_processed_datasets()

        datasets_out: list[dict[str, Any]] = []
        seen_shas: set[str] = set()

        # 1. Include all v2 manifests (both validated and quarantined)
        for m in v2_manifests:
            sha = str(m.get("sha256") or "")
            if sha:
                seen_shas.add(sha)
            entry = dict(m)
            if not include_protected_stats:
                # Strictly strip protected-period price/distribution summaries from ordinary research views
                entry.pop("protected_distribution_stats", None)
                entry["protected_period_stats_redacted"] = True
            datasets_out.append(entry)

        # 2. Include preserved legacy V1 regression baselines not yet wrapped in a v2 manifest
        for d in legacy_processed:
            sha = str(d.get("sha256") or "")
            if sha and sha in seen_shas:
                continue
            sym = str(d.get("symbol") or "").upper()
            tf = str(d.get("timeframe") or "").upper()
            p_start = d.get("period_start_utc")
            p_end = d.get("period_end_utc")
            span_days = float(d.get("span_days") or 0.0)
            is_reg = span_days < 180.0
            file_path = Path(str(d.get("storage_path") or ""))
            file_size = file_path.stat().st_size if file_path.is_file() else 0
            elig = (
                self.evaluate_protected_partition_eligibility(
                    symbol=sym,
                    timeframe=tf,
                    period_start_utc=str(p_start),
                    period_end_utc=str(p_end),
                    bar_count=int(d.get("bar_count") or 0),
                    dataset_sha256=sha or None,
                    quality_status="validated" if d.get("validation_is_valid") else "quarantined",
                    is_regression_baseline=is_reg,
                )
                if (p_start and p_end)
                else {}
            )
            datasets_out.append(
                {
                    "dataset_uuid": f"legacy-{(sha or d['meta_file'])[:16]}",
                    "dataset_version": 1,
                    "dataset_role": "existing_regression_baseline" if is_reg else "processed_archive",
                    "schema_version": "v1.0",
                    "symbol": sym,
                    "broker_symbol": sym,
                    "timeframe": tf,
                    "source": d.get("source") or "mt5",
                    "period_start_utc": p_start,
                    "period_end_utc": p_end,
                    "span_days": span_days,
                    "span_years": round(span_days / 365.25, 2) if span_days > 0 else 0.0,
                    "bar_count": int(d.get("bar_count") or 0),
                    "storage_path": d.get("storage_path"),
                    "file_size_bytes": file_size,
                    "sha256": sha,
                    "quality_status": "validated" if d.get("validation_is_valid") else "quarantined",
                    "spread_quality_grade": (
                        "all_zero_fallback_required"
                        if (d.get("zero_spread_bar_count") or 0) == int(d.get("bar_count") or 0) and int(d.get("bar_count") or 0) > 0
                        else ("partial_zero_fallback_required" if (d.get("zero_spread_bar_count") or 0) > 0 else "complete_recorded")
                    ),
                    "gap_summary": {
                        "weekend_gap_count": d.get("weekend_gap_count", 0),
                        "holiday_gap_count": 0,
                        "daily_rollover_gap_count": d.get("daily_rollover_gap_count", 0),
                        "unexplained_gap_count": d.get("unexpected_gap_count", 0),
                    },
                    "exposure_status": elig.get("protected_period_status", "previously_inspected_regression_window"),
                    "protected_partition": elig,
                    "research_eligibility": elig.get("research_eligibility", "regression_baseline_only"),
                    "protected_period_stats_redacted": not include_protected_stats,
                }
            )

        quota_info = self.storage.check_storage_quota(quota_mb=storage_quota_mb)
        market_data_bytes = self.storage.directory_usage_bytes("market_data")
        exposure_entries = self.load_v15_exposure_registry()
        checkpoints = self._load_acquisition_checkpoints()

        instruments = sorted({str(d.get("symbol") or "") for d in datasets_out if d.get("symbol")})
        timeframes = sorted({str(d.get("timeframe") or "") for d in datasets_out if d.get("timeframe")})
        total_bars = sum(int(d.get("bar_count") or 0) for d in datasets_out if d.get("quality_status") != "quarantined")

        return {
            "schema_version": "v1.5",
            "total_datasets": len(datasets_out),
            "existing_regression_count": sum(1 for d in datasets_out if d.get("dataset_role") == "existing_regression_baseline"),
            "expanded_archive_count": sum(1 for d in datasets_out if d.get("dataset_role") == "expanded_historical_archive"),
            "quarantined_count": sum(1 for d in datasets_out if d.get("quality_status") == "quarantined"),
            "instruments": instruments,
            "timeframes": timeframes,
            "total_historical_bars": total_bars,
            "disk_usage": {
                **quota_info,
                "market_data_bytes": market_data_bytes,
                "market_data_mb": round(market_data_bytes / (1024 * 1024), 3),
            },
            "exposure_registry_entries_count": len(exposure_entries),
            "acquisition_checkpoints": checkpoints,
            "datasets": datasets_out,
            "protected_period_stats_redacted": not include_protected_stats,
            "auto_research_on_acquisition_complete": False,
        }
