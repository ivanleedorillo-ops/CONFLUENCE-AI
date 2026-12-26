"""Historical Market Library scanner, overlap detector, and cross-dataset holdout exposure registry.

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS:
  - Read-only inspection of immutable raw and versioned processed Parquet artifacts (never overwrites datasets).
  - Tracks overlapping historical UTC periods across different dataset UUIDs/files so a newly ingested file
    covering an already-inspected historical window is NEVER mislabeled as an untouched independent holdout.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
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
