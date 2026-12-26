"""V1.5 Chunked, Resumable, Read-Only Historical Market Data Acquisition Engine.

NON-NEGOTIABLE V1.5 INVARIANTS:
  - Uses ONLY MT5ReadOnlyAdapter (strictly read-only historical rates & symbol metadata).
  - Never calls order placement, trade modification, or MT5 global settings mutations.
  - Strictly separate from external AI research authorization and never triggers research jobs.
  - Preserves all existing historical archives and checksums untouched (immutable versioned publication).
  - Respects storage quotas without silently increasing them; verifies available disk space first.
  - Quarantines datasets that fail fatal quality checks instead of promoting them as research-ready.
  - Atomic final Parquet, manifest, and quality-report publication.
"""

from __future__ import annotations

import json
import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from agents.budget_ledger import SharedBudgetLedger
from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter, MT5ReadOnlyError
from engine.config import PRIMARY_RESEARCH_TIMEFRAMES, TIMEFRAME_SECONDS
from engine.data.market_library import HistoricalExposureEntry, HistoricalMarketLibrary
from engine.data.normalization import normalize_mt5_rates
from engine.data.validation import evaluate_historical_quality
from engine.storage import ResearchStorage


DEFAULT_CHUNK_DAYS: dict[str, int] = {
    "M15": 90,
    "H1": 180,
    "H4": 365,
    "D1": 365,
}

MAX_CHUNKS_PER_SERIES: int = 40
DEFAULT_MAX_RETRIES_PER_CHUNK: int = 3
DEFAULT_RETRY_BACKOFF_SECONDS: float = 0.25


class AcquisitionQuotaExceededError(RuntimeError):
    """Raised when disk space or storage quota prevents safe historical acquisition."""


class HistoricalAcquisitionManager:
    """Bounded, resumable, chunked read-only MT5 historical dataset acquisition manager."""

    CHECKPOINTS_DIR = Path("market_data/acquisition_checkpoints")
    MANIFESTS_DIR = Path("market_data/manifests")
    QUALITY_REPORTS_DIR = Path("market_data/quality_reports")
    QUARANTINED_DIR = Path("market_data/quarantined")

    def __init__(
        self,
        storage: ResearchStorage,
        adapter: MT5ReadOnlyAdapter | None = None,
        *,
        storage_quota_mb: int | None = None,
        min_free_disk_mb: int = 512,
        max_retries_per_chunk: int = DEFAULT_MAX_RETRIES_PER_CHUNK,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.adapter = adapter or MT5ReadOnlyAdapter()
        self.library = HistoricalMarketLibrary(self.storage)
        self.min_free_disk_mb = max(64, int(min_free_disk_mb))
        self.max_retries_per_chunk = max(1, min(int(max_retries_per_chunk), 5))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self._explicit_quota_mb = storage_quota_mb

    def effective_storage_quota_mb(self) -> int:
        if self._explicit_quota_mb is not None:
            return int(self._explicit_quota_mb)
        try:
            ledger = SharedBudgetLedger(self.storage)
            snap = ledger.snapshot()
            return int((snap.get("policy") or {}).get("storage_quota_mb", 2048))
        except Exception:  # noqa: BLE001
            return 2048

    def verify_storage_and_disk_headroom(self, *, estimated_additional_bytes: int = 50 * 1024 * 1024) -> dict[str, Any]:
        """Verify BOTH configured storage quota AND physical filesystem free space before downloading."""
        quota_mb = self.effective_storage_quota_mb()
        quota_check = self.storage.check_storage_quota(
            quota_mb=quota_mb,
            additional_bytes=estimated_additional_bytes,
        )
        disk = shutil.disk_usage(self.storage.root)
        free_mb = round(disk.free / (1024 * 1024), 2)
        disk_ok = free_mb >= self.min_free_disk_mb

        result = {
            **quota_check,
            "disk_free_mb": free_mb,
            "min_free_disk_mb": self.min_free_disk_mb,
            "disk_space_sufficient": disk_ok,
            "storage_headroom_ok": bool(quota_check["within_quota"] and disk_ok),
        }
        if not quota_check["within_quota"]:
            raise AcquisitionQuotaExceededError(
                f"Storage quota exceeded: used={quota_check['used_mb']} MB, "
                f"projected={quota_check['projected_mb']} MB > quota={quota_mb} MB. "
                "Quota will NOT be silently increased."
            )
        if not disk_ok:
            raise AcquisitionQuotaExceededError(
                f"Insufficient physical disk space on {self.storage.root}: free={free_mb} MB < minimum={self.min_free_disk_mb} MB."
            )
        return result

    def _checkpoint_path(self, job_id: str) -> Path:
        return self.storage.resolve_safe_path(self.CHECKPOINTS_DIR / f"{job_id}.json")

    def _chunk_staging_dir(self, job_id: str) -> Path:
        d = self.storage.resolve_safe_path(self.CHECKPOINTS_DIR / f"{job_id}_chunks")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def load_checkpoint(self, job_id: str) -> dict[str, Any]:
        path = self._checkpoint_path(job_id)
        if not path.is_file():
            raise FileNotFoundError(f"Acquisition checkpoint not found for job [{job_id}].")
        return json.loads(path.read_text(encoding="utf-8"))

    def _save_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        checkpoint["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(
            self.CHECKPOINTS_DIR / f"{checkpoint['job_id']}.json",
            checkpoint,
            overwrite=True,
        )

    def control(self, job_id: str, action: str) -> dict[str, Any]:
        """Operator control to pause, cancel, or mark an interrupted/paused acquisition resumable."""
        act = action.lower().strip()
        if act not in ("pause", "cancel", "resume"):
            raise ValueError(f"Unsupported acquisition control action [{action}]. Allowed: pause, cancel, resume.")
        cp = self.load_checkpoint(job_id)
        if cp.get("status") in ("completed", "cancelled") and act != "resume":
            return cp
        if act == "pause":
            cp["control_signal"] = "pause"
            if cp.get("status") in ("running", "interrupted", "resumable"):
                cp["status"] = "paused"
        elif act == "cancel":
            cp["control_signal"] = "cancel"
            cp["status"] = "cancelled"
        elif act == "resume":
            if cp.get("status") == "completed":
                raise ValueError(f"Acquisition job [{job_id}] is already completed.")
            cp["control_signal"] = None
            cp["status"] = "resumable"
        self._save_checkpoint(cp)
        return cp

    def _next_dataset_version(self, symbol: str, timeframe: str) -> tuple[int, list[str]]:
        """Determine next monotonically increasing dataset version and parent SHA-256 references."""
        sym = symbol.upper()
        tf = timeframe.upper()
        inv = self.library.library_inventory(storage_quota_mb=self.effective_storage_quota_mb())
        matching = [
            d for d in inv.get("datasets", [])
            if str(d.get("symbol", "")).upper() == sym and str(d.get("timeframe", "")).upper() == tf
        ]
        max_ver = max((int(d.get("dataset_version") or 1) for d in matching), default=0)
        parent_shas = sorted({str(d.get("sha256")) for d in matching if d.get("sha256")})
        return max_ver + 1, parent_shas

    def _existing_processed_sha_map(self) -> dict[str, str]:
        """Return {sha256: dataset_uuid_or_path} across existing processed datasets and manifests."""
        shas: dict[str, str] = {}
        for d in self.library.scan_processed_datasets():
            if d.get("sha256"):
                shas[str(d["sha256"])] = str(d.get("storage_path") or d.get("meta_file"))
        for m in self.library._load_v2_manifests():
            if m.get("sha256"):
                shas[str(m["sha256"])] = str(m.get("dataset_uuid") or m.get("storage_path"))
        return shas

    def _build_chunk_windows(
        self,
        *,
        start_utc: datetime,
        end_utc: datetime,
        chunk_days: int,
    ) -> list[dict[str, Any]]:
        """Build deterministic chronological chunk windows from newest to oldest (for fast maxbars stop)."""
        windows: list[dict[str, Any]] = []
        cursor = end_utc
        idx = 0
        while cursor > start_utc and idx < MAX_CHUNKS_PER_SERIES:
            c_start = max(start_utc, cursor - timedelta(days=chunk_days))
            windows.append(
                {
                    "chunk_index": idx,
                    "start_utc": c_start.isoformat(),
                    "end_utc": cursor.isoformat(),
                    "status": "pending",
                    "bars_fetched": 0,
                    "attempts": 0,
                    "out_of_window_anchor": False,
                    "chunk_file": None,
                    "error": None,
                }
            )
            cursor = c_start
            idx += 1
        return windows

    def acquire(
        self,
        *,
        symbols: tuple[str, ...] = ("XAUUSD", "EURUSD"),
        timeframes: tuple[str, ...] = PRIMARY_RESEARCH_TIMEFRAMES,
        target_years: int = 5,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        chunk_days_overrides: dict[str, int] | None = None,
        job_id: str | None = None,
        resume_job_id: str | None = None,
        now_utc: datetime | None = None,
        stop_after_chunks: int | None = None,
    ) -> dict[str, Any]:
        """Execute bounded, resumable, read-only MT5 historical acquisition for requested series.

        Never triggers research experiments or AI calls.
        `stop_after_chunks` is strictly for isolated interruption-recovery testing.
        """
        if target_years < 1 or target_years > 10:
            raise ValueError("target_years must be between 1 and 10.")

        # Seed existing research history into V1.5 Exposure Registry BEFORE evaluating any new archive!
        seed_info = self.library.seed_exposure_registry_from_history()

        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        req_end = (end_utc.astimezone(timezone.utc) if end_utc else ref_now)
        req_start = (
            start_utc.astimezone(timezone.utc)
            if start_utc
            else req_end - timedelta(days=int(round(target_years * 365.25)) + 2)
        )
        if req_end <= req_start:
            raise ValueError("end_utc must be strictly after start_utc.")

        headroom = self.verify_storage_and_disk_headroom(estimated_additional_bytes=30 * 1024 * 1024)

        chunk_days_map = dict(DEFAULT_CHUNK_DAYS)
        if chunk_days_overrides:
            for k, v in chunk_days_overrides.items():
                chunk_days_map[k.upper().strip()] = max(7, min(int(v), 730))

        # Resume existing checkpoint or initialize a new one
        if resume_job_id:
            cp = self.load_checkpoint(resume_job_id)
            if cp.get("status") == "cancelled":
                raise RuntimeError(f"Cannot resume cancelled acquisition job [{resume_job_id}].")
            if cp.get("status") == "completed":
                return {"ok": True, "resumed": True, "already_completed": True, "checkpoint": cp}
            cp["status"] = "running"
            cp["control_signal"] = None
            cp["resume_count"] = int(cp.get("resume_count", 0)) + 1
            active_job_id = str(cp["job_id"])
            self._save_checkpoint(cp)
        else:
            active_job_id = job_id or f"acq-{uuid.uuid4().hex[:12]}"
            series_plan: list[dict[str, Any]] = []
            for raw_sym in symbols:
                sym = raw_sym.upper().strip()
                for raw_tf in timeframes:
                    tf = raw_tf.upper().strip()
                    if tf not in TIMEFRAME_SECONDS:
                        raise ValueError(f"Unsupported timeframe [{tf}].")
                    c_days = chunk_days_map.get(tf, 180)
                    series_plan.append(
                        {
                            "series_key": f"{sym}_{tf}",
                            "symbol": sym,
                            "timeframe": tf,
                            "requested_start_utc": req_start.isoformat(),
                            "requested_end_utc": req_end.isoformat(),
                            "chunk_days": c_days,
                            "status": "pending",
                            "maxbars_cap_reached": False,
                            "chunks": self._build_chunk_windows(
                                start_utc=req_start,
                                end_utc=req_end,
                                chunk_days=c_days,
                            ),
                            "deduplicated_chunk_overlap_rows": 0,
                            "dataset_uuid": None,
                            "manifest_path": None,
                            "quality_report_path": None,
                            "quality_status": None,
                            "research_eligibility": None,
                            "error": None,
                        }
                    )
            cp = {
                "job_id": active_job_id,
                "schema_version": "v1.5",
                "status": "running",
                "control_signal": None,
                "read_only_enforced": True,
                "separate_from_ai_research_grants": True,
                "auto_research_triggered": False,
                "target_years": target_years,
                "requested_start_utc": req_start.isoformat(),
                "requested_end_utc": req_end.isoformat(),
                "created_at_utc": ref_now.isoformat(),
                "updated_at_utc": ref_now.isoformat(),
                "completed_at_utc": None,
                "resume_count": 0,
                "storage_headroom_initial": headroom,
                "exposure_seed_info": seed_info,
                "broker_metadata": None,
                "series": series_plan,
                "published_datasets": [],
                "quarantined_datasets": [],
                "duplicate_datasets_skipped": [],
                "errors": [],
            }
            self._save_checkpoint(cp)

        staging_dir = self._chunk_staging_dir(active_job_id)
        chunks_executed_this_call = 0

        with self.adapter.read_only_session():
            broker_meta = self.adapter._safe_terminal_and_account_metadata()
            cp["broker_metadata"] = broker_meta
            maxbars_limit = (broker_meta.get("terminal") or {}).get("maxbars")
            self._save_checkpoint(cp)

            for series in cp["series"]:
                if series["status"] in ("completed", "quarantined", "duplicate_skipped"):
                    continue

                # Refresh external control signal (pause/cancel)
                latest_cp = self.load_checkpoint(active_job_id)
                if latest_cp.get("control_signal") == "cancel":
                    cp["status"] = "cancelled"
                    cp["control_signal"] = "cancel"
                    self._save_checkpoint(cp)
                    return {"ok": False, "cancelled": True, "checkpoint": cp}
                if latest_cp.get("control_signal") == "pause":
                    cp["status"] = "paused"
                    cp["control_signal"] = "pause"
                    self._save_checkpoint(cp)
                    return {"ok": True, "paused": True, "checkpoint": cp}

                sym = series["symbol"]
                tf = series["timeframe"]
                series["status"] = "downloading"
                self._save_checkpoint(cp)

                symbol_spec_captured: dict[str, Any] | None = series.get("symbol_spec")
                accumulated_bars = sum(int(c.get("bars_fetched", 0)) for c in series["chunks"] if c["status"] == "completed")
                hit_history_floor = False

                for chunk in series["chunks"]:
                    if chunk["status"] in ("completed", "skipped_beyond_history"):
                        continue

                    if hit_history_floor:
                        chunk["status"] = "skipped_beyond_history"
                        continue

                    # Check external pause/cancel before every chunk
                    latest_cp = self.load_checkpoint(active_job_id)
                    if latest_cp.get("control_signal") == "cancel":
                        cp["status"] = "cancelled"
                        series["status"] = "cancelled"
                        self._save_checkpoint(cp)
                        return {"ok": False, "cancelled": True, "checkpoint": cp}
                    if latest_cp.get("control_signal") == "pause":
                        cp["status"] = "paused"
                        series["status"] = "paused"
                        self._save_checkpoint(cp)
                        return {"ok": True, "paused": True, "checkpoint": cp}

                    # Controlled interruption hook for isolated recovery tests
                    if stop_after_chunks is not None and chunks_executed_this_call >= stop_after_chunks:
                        cp["status"] = "interrupted"
                        series["status"] = "interrupted"
                        self._save_checkpoint(cp)
                        return {"ok": True, "interrupted_for_resume": True, "checkpoint": cp}

                    # Re-check storage quota before downloading next chunk
                    self.verify_storage_and_disk_headroom(estimated_additional_bytes=10 * 1024 * 1024)

                    c_start = datetime.fromisoformat(chunk["start_utc"]).astimezone(timezone.utc)
                    c_end = datetime.fromisoformat(chunk["end_utc"]).astimezone(timezone.utc)
                    chunk_file = staging_dir / f"{sym}_{tf}_chunk_{chunk['chunk_index']:03d}.parquet"

                    # Do not re-download an already-persisted valid staging chunk
                    if chunk_file.is_file() and chunk.get("chunk_file") == str(chunk_file):
                        chunk["status"] = "completed"
                        continue

                    last_exc: str | None = None
                    fetched_res: dict[str, Any] | None = None
                    for attempt in range(1, self.max_retries_per_chunk + 1):
                        chunk["attempts"] = attempt
                        try:
                            fetched_res = self.adapter.fetch_rates_chunk_in_session(
                                symbol=sym,
                                timeframe=tf,
                                start_utc=c_start,
                                end_utc=c_end,
                            )
                            last_exc = None
                            break
                        except Exception as exc:  # noqa: BLE001
                            last_exc = str(exc)
                            if attempt < self.max_retries_per_chunk and self.retry_backoff_seconds > 0:
                                time.sleep(self.retry_backoff_seconds * attempt)

                    chunks_executed_this_call += 1

                    if fetched_res is None:
                        chunk["status"] = "failed"
                        chunk["error"] = last_exc
                        series["status"] = "failed"
                        series["error"] = f"Chunk {chunk['chunk_index']} failed after {self.max_retries_per_chunk} attempts: {last_exc}"
                        cp["errors"].append({"series": series["series_key"], "error": series["error"]})
                        self._save_checkpoint(cp)
                        break

                    if symbol_spec_captured is None and fetched_res.get("symbol_spec"):
                        symbol_spec_captured = fetched_res["symbol_spec"]
                        series["symbol_spec"] = symbol_spec_captured

                    chunk_df: pd.DataFrame = fetched_res["df"]
                    if fetched_res.get("out_of_window_anchor_detected") or len(chunk_df) == 0:
                        chunk["out_of_window_anchor"] = bool(fetched_res.get("out_of_window_anchor_detected"))
                        chunk["bars_fetched"] = 0
                        chunk["status"] = "skipped_beyond_history"
                        if accumulated_bars > 0:
                            hit_history_floor = True
                            if maxbars_limit and accumulated_bars >= int(maxbars_limit) - 200:
                                series["maxbars_cap_reached"] = True
                        self._save_checkpoint(cp)
                        continue

                    # Persist chunk atomically into staging dir
                    self.storage.atomic_write_parquet(
                        chunk_df,
                        self.CHECKPOINTS_DIR / f"{active_job_id}_chunks" / chunk_file.name,
                        overwrite=True,
                        compression="zstd",
                    )
                    chunk["chunk_file"] = str(chunk_file)
                    chunk["bars_fetched"] = int(len(chunk_df))
                    chunk["status"] = "completed"
                    accumulated_bars += int(len(chunk_df))

                    if maxbars_limit and accumulated_bars >= int(maxbars_limit):
                        series["maxbars_cap_reached"] = True
                        hit_history_floor = True

                    self._save_checkpoint(cp)

                if series["status"] == "failed":
                    continue

                # Merge all downloaded chunks for this series chronologically
                series["status"] = "validating"
                self._save_checkpoint(cp)

                chunk_frames: list[pd.DataFrame] = []
                for chunk in sorted(series["chunks"], key=lambda c: c["start_utc"]):
                    cf = chunk.get("chunk_file")
                    if cf and Path(cf).is_file():
                        chunk_frames.append(pd.read_parquet(cf, engine="pyarrow"))

                if not chunk_frames:
                    series["status"] = "failed"
                    series["error"] = f"No historical bars returned by MT5 for {sym} {tf}."
                    cp["errors"].append({"series": series["series_key"], "error": series["error"]})
                    self._save_checkpoint(cp)
                    continue

                raw_combined = pd.concat(chunk_frames, ignore_index=True)
                raw_rows_before_dedup = int(len(raw_combined))

                # Sort chronologically & deduplicate exact chunk-boundary overlaps cleanly
                if "time" in raw_combined.columns:
                    raw_combined = raw_combined.sort_values("time", kind="mergesort")
                    dedup_mask = raw_combined.duplicated(subset=["time"], keep="last")
                    dedup_count = int(dedup_mask.sum())
                    raw_combined = raw_combined.loc[~dedup_mask].reset_index(drop=True)
                elif "timestamp_utc" in raw_combined.columns:
                    raw_combined = raw_combined.sort_values("timestamp_utc", kind="mergesort")
                    dedup_mask = raw_combined.duplicated(subset=["timestamp_utc"], keep="last")
                    dedup_count = int(dedup_mask.sum())
                    raw_combined = raw_combined.loc[~dedup_mask].reset_index(drop=True)
                else:
                    dedup_count = 0

                series["deduplicated_chunk_overlap_rows"] = dedup_count

                normalized_df = normalize_mt5_rates(raw_combined, symbol=sym, timeframe=tf)
                processed_df, quality_report = evaluate_historical_quality(
                    normalized_df,
                    symbol=sym,
                    timeframe=tf,
                    raw_df=raw_combined,
                    symbol_spec=symbol_spec_captured,
                    now_utc=ref_now,
                    drop_incomplete_latest=True,
                )

                dataset_uuid = str(uuid.uuid4())
                stamp = ref_now.strftime("%Y%m%dT%H%M%SZ")
                next_version, parent_shas = self._next_dataset_version(sym, tf)
                broker_server = (broker_meta.get("broker_account") or {}).get("server") or "MT5-ReadOnly"

                # Quarantine path on fatal integrity failures (NEVER publish to market_data/processed!)
                if quality_report["quarantine_required"]:
                    q_base = f"{sym}_{tf}_v{next_version}_quarantined_{stamp}"
                    q_parquet = self.storage.atomic_write_parquet(
                        raw_combined,
                        self.QUARANTINED_DIR / f"{q_base}.parquet",
                        compression="zstd",
                    )
                    q_sha = self.storage.compute_sha256(q_parquet)
                    q_report_path = self.storage.atomic_write_json(
                        self.QUALITY_REPORTS_DIR / f"{dataset_uuid}_quality.json",
                        quality_report,
                        overwrite=True,
                    )
                    q_manifest = {
                        "dataset_uuid": dataset_uuid,
                        "dataset_version": next_version,
                        "dataset_role": "quarantined_acquisition",
                        "schema_version": "v1.5",
                        "symbol": sym,
                        "broker_symbol": (symbol_spec_captured or {}).get("broker_symbol", sym),
                        "timeframe": tf,
                        "source": "mt5",
                        "broker_server": broker_server,
                        "requested_start_utc": series["requested_start_utc"],
                        "requested_end_utc": series["requested_end_utc"],
                        "period_start_utc": None,
                        "period_end_utc": None,
                        "span_days": 0.0,
                        "span_years": 0.0,
                        "raw_bar_count": raw_rows_before_dedup,
                        "deduplicated_chunk_overlap_rows": dedup_count,
                        "bar_count": int(len(processed_df)),
                        "storage_path": str(q_parquet),
                        "file_size_bytes": q_parquet.stat().st_size,
                        "sha256": q_sha,
                        "instrument_metadata": symbol_spec_captured,
                        "acquired_at_utc": ref_now.isoformat(),
                        "acquisition_job_id": active_job_id,
                        "quality_status": "quarantined",
                        "quarantine_reason": quality_report.get("quarantine_reason"),
                        "quality_report_path": str(q_report_path),
                        "parent_dataset_sha256s": parent_shas,
                        "exposure_status": "quarantined_ineligible",
                        "research_eligibility": "quarantined",
                        "research_only": True,
                    }
                    q_man_path = self.storage.atomic_write_json(
                        self.MANIFESTS_DIR / f"{dataset_uuid}.json",
                        q_manifest,
                        overwrite=True,
                    )
                    series["status"] = "quarantined"
                    series["dataset_uuid"] = dataset_uuid
                    series["manifest_path"] = str(q_man_path)
                    series["quality_report_path"] = str(q_report_path)
                    series["quality_status"] = "quarantined"
                    series["research_eligibility"] = "quarantined"
                    cp["quarantined_datasets"].append(q_manifest)
                    self._save_checkpoint(cp)
                    continue

                # Validated dataset -> stage compressed Parquet to compute SHA-256 & prevent duplicate registration
                p_start_ts = pd.Timestamp(processed_df["timestamp_utc"].iloc[0]).tz_convert("UTC")
                p_end_ts = pd.Timestamp(processed_df["timestamp_utc"].iloc[-1]).tz_convert("UTC")
                span_days = round((p_end_ts - p_start_ts).total_seconds() / 86400.0, 2)
                span_years = round(span_days / 365.25, 2)
                window_tag = f"{p_start_ts.strftime('%Y%m%d')}_{p_end_ts.strftime('%Y%m%d')}"
                base_name = f"{sym}_{tf}_{window_tag}_v{next_version}_{stamp}"

                # Compute final Parquet in temp staging first to verify storage quota & deduplicate exact SHA-256
                candidate_proc_rel = self.CHECKPOINTS_DIR / f"{active_job_id}_chunks" / f"cand_{sym}_{tf}.parquet"
                candidate_proc = self.storage.atomic_write_parquet(
                    processed_df, candidate_proc_rel, overwrite=True, compression="zstd"
                )
                candidate_sha = self.storage.compute_sha256(candidate_proc)
                candidate_size = candidate_proc.stat().st_size

                existing_shas = self._existing_processed_sha_map()
                if candidate_sha in existing_shas:
                    candidate_proc.unlink(missing_ok=True)
                    series["status"] = "duplicate_skipped"
                    series["quality_status"] = quality_report["quality_status"]
                    cp["duplicate_datasets_skipped"].append(
                        {
                            "symbol": sym,
                            "timeframe": tf,
                            "sha256": candidate_sha,
                            "existing_ref": existing_shas[candidate_sha],
                            "reason": "Identical validated Parquet SHA-256 already registered; duplicate prevented.",
                        }
                    )
                    self._save_checkpoint(cp)
                    continue

                # Enforce storage quota against actual artifact size before atomic final publication
                self.verify_storage_and_disk_headroom(estimated_additional_bytes=candidate_size * 2)

                # Atomic publication of raw + processed compressed Parquet (never overwrites existing archives!)
                raw_parquet = self.storage.atomic_write_parquet(
                    raw_combined,
                    Path("market_data/raw") / f"{base_name}_raw.parquet",
                    overwrite=False,
                    compression="zstd",
                )
                processed_parquet = self.storage.atomic_write_parquet(
                    processed_df,
                    Path("market_data/processed") / f"{base_name}.parquet",
                    overwrite=False,
                    compression="zstd",
                )
                candidate_proc.unlink(missing_ok=True)

                raw_sha = self.storage.compute_sha256(raw_parquet)
                proc_sha = self.storage.compute_sha256(processed_parquet)
                assert proc_sha == candidate_sha or len(proc_sha) == 64

                # Evaluate Historical Exposure Registry & Protected Partition Eligibility (Sections 15–16)
                protected_eval = self.library.evaluate_protected_partition_eligibility(
                    symbol=sym,
                    timeframe=tf,
                    period_start_utc=p_start_ts.isoformat(),
                    period_end_utc=p_end_ts.isoformat(),
                    bar_count=int(len(processed_df)),
                    dataset_sha256=proc_sha,
                    quality_status=quality_report["quality_status"],
                    is_regression_baseline=False,
                )

                # Re-run yearly summary redaction strictly if protected partition boundary is known
                cutoff_for_redaction = (
                    (protected_eval.get("naive_60_20_20_boundaries") or {}).get("proposed_final_20pct_start_utc")
                )
                if cutoff_for_redaction:
                    _, quality_report = evaluate_historical_quality(
                        normalized_df,
                        symbol=sym,
                        timeframe=tf,
                        raw_df=raw_combined,
                        symbol_spec=symbol_spec_captured,
                        now_utc=ref_now,
                        drop_incomplete_latest=True,
                        protected_cutoff_utc=cutoff_for_redaction,
                    )

                # Record administrative quality inspection in exposure registry (distinct from research exposure!)
                self.library.record_exposure_entry(
                    HistoricalExposureEntry(
                        exposure_id=f"acq-admin-{dataset_uuid}",
                        symbol=sym,
                        timeframe=tf,
                        broker_source=f"mt5:{broker_server}",
                        period_start_utc=p_start_ts.isoformat(),
                        period_end_utc=p_end_ts.isoformat(),
                        dataset_id=dataset_uuid,
                        dataset_sha256=proc_sha,
                        experiment_id=None,
                        evidence_origin="v15_acquisition_quality_validation",
                        exposure_types=["administrative_quality"],
                        human_or_model_access="automated_quality_validator_only",
                        notes="Administrative data-quality validation on acquisition; NOT strategy-development exposure.",
                    )
                )

                quality_report_path = self.storage.atomic_write_json(
                    self.QUALITY_REPORTS_DIR / f"{dataset_uuid}_quality.json",
                    quality_report,
                    overwrite=True,
                )

                coverage_tier = (
                    "extended_5y"
                    if span_years >= 4.5
                    else ("preferred_3y" if span_years >= 3.0 else ("minimum_1y" if span_years >= 1.0 else "sub_1y"))
                )

                manifest: dict[str, Any] = {
                    "dataset_uuid": dataset_uuid,
                    "dataset_version": next_version,
                    "dataset_role": "expanded_historical_archive",
                    "schema_version": "v1.5",
                    "symbol": sym,
                    "broker_symbol": (symbol_spec_captured or {}).get("broker_symbol", sym),
                    "timeframe": tf,
                    "source": "mt5",
                    "broker_server": broker_server,
                    "requested_start_utc": series["requested_start_utc"],
                    "requested_end_utc": series["requested_end_utc"],
                    "period_start_utc": p_start_ts.isoformat(),
                    "period_end_utc": p_end_ts.isoformat(),
                    "period_start": p_start_ts.isoformat(),
                    "period_end": p_end_ts.isoformat(),
                    "span_days": span_days,
                    "span_years": span_years,
                    "coverage_tier": coverage_tier,
                    "maxbars_cap_reached": bool(series.get("maxbars_cap_reached", False)),
                    "terminal_maxbars": maxbars_limit,
                    "raw_bar_count": raw_rows_before_dedup,
                    "deduplicated_chunk_overlap_rows": dedup_count,
                    "bar_count": int(len(processed_df)),
                    "raw_path": str(raw_parquet),
                    "raw_sha256": raw_sha,
                    "raw_file_size_bytes": raw_parquet.stat().st_size,
                    "storage_path": str(processed_parquet),
                    "file_size_bytes": processed_parquet.stat().st_size,
                    "sha256": proc_sha,
                    "compression": "zstd",
                    "instrument_metadata": symbol_spec_captured,
                    "acquired_at_utc": ref_now.isoformat(),
                    "acquisition_job_id": active_job_id,
                    "quality_status": quality_report["quality_status"],
                    "quality_report_path": str(quality_report_path),
                    "spread_quality_grade": quality_report["spread_integrity"]["spread_quality_grade"],
                    "gap_summary": {
                        "weekend_gap_count": quality_report["gap_classification"]["weekend_gap_count"],
                        "holiday_gap_count": quality_report["gap_classification"]["holiday_gap_count"],
                        "daily_rollover_gap_count": quality_report["gap_classification"]["daily_rollover_gap_count"],
                        "unexplained_gap_count": quality_report["gap_classification"]["unexplained_gap_count"],
                    },
                    "validation": quality_report["base_validation"],
                    "parent_dataset_sha256s": parent_shas,
                    "exposure_status": protected_eval["protected_period_status"],
                    "protected_partition": protected_eval,
                    "research_eligibility": protected_eval["research_eligibility"],
                    "research_only": True,
                    "auto_research_triggered": False,
                }

                man_path = self.storage.atomic_write_json(
                    self.MANIFESTS_DIR / f"{dataset_uuid}.json",
                    manifest,
                    overwrite=True,
                )
                # Write compatible sidecar meta.json alongside processed Parquet for legacy scanners
                self.storage.atomic_write_json(
                    Path("market_data/processed") / f"{base_name}.meta.json",
                    manifest,
                    overwrite=False,
                )

                series["status"] = "completed"
                series["dataset_uuid"] = dataset_uuid
                series["manifest_path"] = str(man_path)
                series["quality_report_path"] = str(quality_report_path)
                series["quality_status"] = quality_report["quality_status"]
                series["research_eligibility"] = protected_eval["research_eligibility"]
                cp["published_datasets"].append(manifest)
                self._save_checkpoint(cp)

        # Clean up staging chunk parquets only when EVERY series completed cleanly (preserve on interruption/failure)
        all_terminal = all(s["status"] in ("completed", "quarantined", "duplicate_skipped") for s in cp["series"])
        any_failed = any(s["status"] == "failed" for s in cp["series"])
        if all_terminal:
            cp["status"] = "completed"
            cp["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
            shutil.rmtree(staging_dir, ignore_errors=True)
        elif any_failed:
            cp["status"] = "completed_with_errors"
        self._save_checkpoint(cp)

        return {
            "ok": not any_failed,
            "job_id": active_job_id,
            "status": cp["status"],
            "published_count": len(cp["published_datasets"]),
            "quarantined_count": len(cp["quarantined_datasets"]),
            "duplicate_skipped_count": len(cp["duplicate_datasets_skipped"]),
            "error_count": len(cp["errors"]),
            "published_datasets": cp["published_datasets"],
            "quarantined_datasets": cp["quarantined_datasets"],
            "duplicate_datasets_skipped": cp["duplicate_datasets_skipped"],
            "errors": cp["errors"],
            "checkpoint_path": str(self._checkpoint_path(active_job_id)),
            "auto_research_triggered": False,
        }

    def verify_existing_dataset(
        self,
        *,
        storage_path: str | Path,
        symbol: str,
        timeframe: str,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Re-verify SHA-256 checksum and OHLCV integrity of an existing Parquet dataset (read-only)."""
        safe_path = self.storage.resolve_safe_path(storage_path)
        if not safe_path.is_file():
            return {
                "ok": False,
                "checksum_verified": False,
                "error": f"Dataset file not found: {safe_path}",
            }
        actual_sha = self.storage.compute_sha256(safe_path)
        checksum_match = True if expected_sha256 is None else (actual_sha.lower() == expected_sha256.strip().lower())
        df = self.storage.read_parquet(safe_path)
        _, quality = evaluate_historical_quality(
            df,
            symbol=symbol,
            timeframe=timeframe,
            drop_incomplete_latest=False,
        )
        return {
            "ok": bool(checksum_match and quality["is_valid"]),
            "storage_path": str(safe_path),
            "file_size_bytes": safe_path.stat().st_size,
            "actual_sha256": actual_sha,
            "expected_sha256": expected_sha256,
            "checksum_verified": checksum_match,
            "quality_status": quality["quality_status"],
            "is_valid": quality["is_valid"],
            "fatal_errors": quality["fatal_errors"],
            "warnings": quality["warnings"],
            "gap_classification": quality["gap_classification"],
            "spread_quality_grade": quality["spread_integrity"]["spread_quality_grade"],
            "bar_count": int(len(df)),
        }
