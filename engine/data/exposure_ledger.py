"""Phase L — V2.0.0-rc3 Data Exposure Ledger & Independent Confirmation Governance.

Records every analytical access to historical market datasets so previously examined periods
(including XAUUSD_M15 training & validation partitions examined during V1.7.2 & Operation 05)
can NEVER be misrepresented as fresh unseen confirmation evidence when changing strategy versions.

NON-NEGOTIABLE SCIENTIFIC INVARIANTS:
  - Never unseals or repurposes the protected final holdout without separate operator authorization.
  - Explicitly distinguishes `previously_exposed_research_data` vs `unseen_confirmation_eligible`.
  - Records every access with exact 7 Phase L fields (`dataset_id`, `time_range`, `partition`,
    `operation_id`, `strategy_or_hypothesis_id`, `purpose`, `exposure_timestamp_utc`).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.storage import ResearchStorage

PartitionScope = Literal[
    "training_60pct",
    "validation_20pct",
    "validation_previously_exposed",
    "protected_final_holdout_sealed",
    "prospective_forward_unseen",
    "synthetic_fixture",
]


class DataExposureRecord(BaseModel):
    """Exact Phase L Section 17.1 analytical data exposure entry."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    exposure_id: str
    dataset_id: str
    symbol: str
    timeframe: str
    time_range_utc: str
    partition: PartitionScope
    operation_id: str
    strategy_or_hypothesis_id: str
    purpose: str
    exposure_timestamp_utc: str
    holdout_accessed: bool = False


# Authoritative historical prior-exposure facts verified in Operation 05 & V1.7.2
KNOWN_PRIOR_EXPOSURES: list[dict[str, Any]] = [
    {
        "dataset_filename": "XAUUSD_M15_20220920_20261225_v2_20261226T145932Z.parquet",
        "symbol": "XAUUSD",
        "timeframe": "M15",
        "training_status": "PREVIOUSLY_EXPOSED_RESEARCH_DATA",
        "validation_status": "PREVIOUSLY_EXPOSED_RESEARCH_DATA",
        "protected_holdout_status": "SEALED_UNTOUCHED_18874_BARS",
        "prior_operations": ["V1.7.2_training_study", "operation05_historical_validation_20261230T102500Z"],
        "fresh_confirmation_eligible": False,
        "note": "Changing strategy version does NOT turn previously examined training/validation partitions into fresh unseen confirmation data.",
    },
    {
        "dataset_filename": "XAUUSD_H1_20211227_20261225_v2_20261226T145932Z.parquet",
        "symbol": "XAUUSD",
        "timeframe": "H1",
        "training_status": "PREVIOUSLY_EXPOSED_RESEARCH_DATA",
        "validation_status": "PREVIOUSLY_EXPOSED_RESEARCH_DATA",
        "protected_holdout_status": "SEALED_UNTOUCHED_5598_BARS",
        "prior_operations": ["V1.5.1_multi_year_validation", "V1.6.1_directional_ablation"],
        "fresh_confirmation_eligible": False,
        "note": "Prior H1 directional ablation examined training/validation partitions; holdout remains sealed.",
    },
    {
        "dataset_filename": "EURUSD_H1_20211224_20261225_v2_20261226T145932Z.parquet",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "training_status": "PREVIOUSLY_EXPOSED_88D_SUBSET_MULTIYEAR_LOW_EXPOSURE",
        "validation_status": "UNEXAMINED_MULTIYEAR_VALIDATION",
        "protected_holdout_status": "SEALED_UNTOUCHED_5912_BARS",
        "prior_operations": ["V1.3_to_V1.4_88d_baseline_runs"],
        "fresh_confirmation_eligible": False,
        "note": "Multi-year EURUSD H1 remains subject to pre-registered curriculum partitioning.",
    },
]


class DataExposureLedger:
    """Append-only analytical data exposure ledger (isolated under configured storage root)."""

    LEDGER_REL_PATH = Path("checkpoints/rc3_data_exposure_ledger.jsonl")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.LEDGER_REL_PATH)

    def record_access(
        self,
        *,
        dataset_id: str,
        symbol: str,
        timeframe: str,
        time_range_utc: str,
        partition: PartitionScope,
        operation_id: str,
        strategy_or_hypothesis_id: str,
        purpose: str,
    ) -> DataExposureRecord:
        if partition == "protected_final_holdout_sealed":
            raise PermissionError("BLOCKED: Sealed final holdout cannot be accessed without separate authorization.")
        rec = DataExposureRecord(
            exposure_id=f"expacc-{uuid.uuid4().hex[:10]}",
            dataset_id=dataset_id,
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            time_range_utc=time_range_utc,
            partition=partition,
            operation_id=operation_id,
            strategy_or_hypothesis_id=strategy_or_hypothesis_id,
            purpose=purpose,
            exposure_timestamp_utc=datetime.now(timezone.utc).isoformat(),
            holdout_accessed=False,
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec.model_dump(), sort_keys=True) + "\n")
        return rec

    def list_all(self) -> list[DataExposureRecord]:
        if not self._path.is_file():
            return []
        rows: list[DataExposureRecord] = []
        for ln in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                rows.append(DataExposureRecord(**json.loads(ln)))
        return rows

    def summarize(self) -> dict[str, Any]:
        rows = self.list_all()
        return {
            "recorded_access_events": len(rows),
            "holdout_access_events": sum(1 for r in rows if r.holdout_accessed),
            "known_prior_exposures": KNOWN_PRIOR_EXPOSURES,
            "independent_confirmation_plan": {
                "sources": [
                    "Existing sealed 20% final holdout partitions (ONLY after a strategy passes all 10 qualification gates AND receives separate explicit operator authorization).",
                    "Newly collected prospective forward MT5 market bars recorded after strategy freeze.",
                    "Separately authorized new historical archives with verified provenance and zero prior exposure.",
                ],
                "holdout_repurposing_prohibited": True,
                "repeated_confirmation_reuse_prohibited": True,
            },
        }
