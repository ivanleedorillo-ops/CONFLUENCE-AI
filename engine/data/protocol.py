"""V1.5.1 Chronological Pre-Exposure Research Protocol & Immutable Evaluation Manifest.

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS (Sections 3, 4, 6, 8):
  - Enforces an explicit, physically sliced exclusive upper cutoff (`timestamp_utc < end_utc`) BEFORE
    any feature extraction, market analysis, hypothesis generation, risk audit, backtesting,
    benchmarking, walk-forward validation, cost sensitivity, memory retrieval, or prompt construction.
  - Never silently falls back to full-dataset evaluation when `chronological_pre_exposure_60_20_20`
    is selected without a valid exclusive UTC cutoff.
  - Never modifies the underlying immutable Parquet archive on disk.
  - Checks the Historical Exposure Registry BEFORE authorizing the protected final holdout;
    fails closed if the proposed holdout overlaps known strategy-development exposure.
  - Binds the immutable manifest fingerprint and eligible subset fingerprint to the queued job
    configuration and single-job external authorization grant.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from backtesting.validation import chronological_three_way_split
from engine.data.market_library import HistoricalMarketLibrary
from engine.storage import ResearchStorage

PROTOCOL_REGRESSION_70_30 = "regression_70_30"
PROTOCOL_RESEARCH_60_20_20 = "research_60_20_20"
PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE = "chronological_pre_exposure_60_20_20"

VALID_EVALUATION_PROTOCOLS: tuple[str, ...] = (
    PROTOCOL_REGRESSION_70_30,
    PROTOCOL_RESEARCH_60_20_20,
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
)

PARTITIONING_ALGORITHM_VERSION = "chronological_3way_60_20_20_v1.5.1"
REGRESSION_PARTITIONING_ALGORITHM_VERSION = "chronological_2way_70_30_v1.1"


class EvaluationProtocolError(ValueError):
    """Raised when evaluation protocol boundaries, cutoff, exposure gate, or manifest integrity fail."""


def parse_strict_utc_timestamp(raw: str | None, *, field_name: str = "end_utc") -> datetime:
    """Strictly parse an ISO-8601 timezone-aware UTC timestamp (rejects naive or malformed strings)."""
    if raw is None or not isinstance(raw, str) or not raw.strip():
        raise EvaluationProtocolError(f"Required UTC timestamp [{field_name}] is missing or empty.")
    text = raw.strip()
    if not (text.endswith("Z") or text.endswith("z") or "+00:00" in text or "-00:00" in text):
        raise EvaluationProtocolError(
            f"Timestamp [{field_name}] must be explicitly UTC (ending with 'Z' or '+00:00'), got [{raw}]."
        )
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise EvaluationProtocolError(f"Malformed ISO-8601 UTC timestamp for [{field_name}]: [{raw}].") from exc
    if dt.tzinfo is None:
        raise EvaluationProtocolError(f"Naive timestamp forbidden for [{field_name}]: [{raw}].")
    return dt.astimezone(timezone.utc)


def canonical_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_dataframe_subset_fingerprint(df: pd.DataFrame) -> str:
    """Compute a deterministic SHA-256 fingerprint over the exact eligible OHLCV subset.

    Depends ONLY on the bars inside `df` (timestamps + OHLC + tick_volume + spread).
    Modifying excluded tail bars outside `df` has zero effect on this fingerprint;
    modifying any bar inside `df` invalidates it immediately.
    """
    hasher = hashlib.sha256()
    hasher.update(f"rows={len(df)}|".encode("utf-8"))
    if len(df) == 0:
        return hasher.hexdigest()

    ts_ns = pd.to_datetime(df["timestamp_utc"], utc=True).astype("int64").to_numpy(dtype=np.int64, copy=False)
    hasher.update(ts_ns.tobytes())
    for col in ("open", "high", "low", "close"):
        arr = np.round(pd.to_numeric(df[col], errors="raise").to_numpy(dtype=np.float64, copy=False), 8)
        hasher.update(arr.tobytes())
    for col in ("tick_volume", "spread"):
        if col in df.columns:
            arr_i = pd.to_numeric(df[col], errors="coerce").fillna(0).to_numpy(dtype=np.int64, copy=False)
            hasher.update(arr_i.tobytes())
    return hasher.hexdigest()


def compute_exposure_registry_fingerprint(storage: ResearchStorage) -> str:
    """Compute a deterministic SHA-256 fingerprint of the active Historical Exposure Registry state."""
    hasher = hashlib.sha256()
    v15_path = storage.resolve_safe_path(HistoricalMarketLibrary.V15_EXPOSURE_REGISTRY_REL_PATH)
    legacy_path = storage.resolve_safe_path(HistoricalMarketLibrary.EXPOSURE_REGISTRY_REL_PATH)

    any_found = False
    for label, p in (("v15", v15_path), ("legacy", legacy_path)):
        if p.is_file():
            any_found = True
            hasher.update(f"{label}:".encode("utf-8"))
            hasher.update(p.read_bytes())
        else:
            hasher.update(f"{label}:missing;".encode("utf-8"))

    if not any_found:
        return hashlib.sha256(b"empty_exposure_registry_v1.5.1").hexdigest()
    return hasher.hexdigest()


def build_evaluation_manifest_and_slice(
    df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    evaluation_mode: str,
    storage: ResearchStorage,
    dataset_id: str | None = None,
    dataset_sha256: str | None = None,
    end_utc: str | None = None,
    unlock_final_holdout: bool = False,
    fail_on_holdout_exposure_overlap: bool | None = None,
) -> tuple[
    pd.DataFrame,
    pd.DataFrame | None,
    pd.DataFrame | None,
    pd.DataFrame | None,
    dict[str, Any],
]:
    """Physically slice `df` under the selected research protocol and produce an immutable evaluation manifest.

    Returns:
      (eligible_df, train_df, val_df, holdout_df, evaluation_manifest)

    Strict enforcement rules:
      - `chronological_pre_exposure_60_20_20` REQUIRES a valid exclusive UTC `end_utc`; missing or malformed
        `end_utc` raises EvaluationProtocolError (never silently falls back to full dataset!).
      - Physically filters `eligible_df = df[timestamp_utc < end_utc]` before any partition calculation.
      - Checks the Historical Exposure Registry for the computed protected final holdout; in
        `chronological_pre_exposure_60_20_20`, fails closed if the proposed protected holdout overlaps
        known strategy-development exposure!
    """
    mode = str(evaluation_mode or "").strip()
    if mode not in VALID_EVALUATION_PROTOCOLS:
        raise EvaluationProtocolError(
            f"Unsupported evaluation protocol [{mode}]. Allowed: {', '.join(VALID_EVALUATION_PROTOCOLS)}."
        )

    if df is None or len(df) == 0:
        raise EvaluationProtocolError("Input dataset contains zero bars.")

    sym = symbol.upper().strip()
    tf = timeframe.upper().strip()

    ts_all = pd.to_datetime(df["timestamp_utc"], utc=True)
    if not ts_all.is_monotonic_increasing:
        raise EvaluationProtocolError("Dataset timestamps are not strictly chronological.")

    source_bar_count = int(len(df))
    source_start_utc = ts_all.iloc[0].isoformat()
    source_end_utc = ts_all.iloc[-1].isoformat()

    cutoff_dt: datetime | None = None
    cutoff_iso: str | None = None
    if mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE:
        if end_utc is None or not str(end_utc).strip():
            raise EvaluationProtocolError(
                f"Protocol [{PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE}] requires an explicit exclusive UTC cutoff (--end-utc). "
                "Refusing to fall back silently to full-dataset evaluation."
            )
        cutoff_dt = parse_strict_utc_timestamp(end_utc, field_name="end_utc")
        cutoff_iso = canonical_utc_iso(cutoff_dt)
    elif end_utc is not None and str(end_utc).strip() != "":
        cutoff_dt = parse_strict_utc_timestamp(end_utc, field_name="end_utc")
        cutoff_iso = canonical_utc_iso(cutoff_dt)

    if cutoff_dt is not None:
        cutoff_ts = pd.Timestamp(cutoff_dt)
        eligible_mask = ts_all < cutoff_ts
        eligible_df = df.loc[eligible_mask].reset_index(drop=True)
        excluded_tail_df = df.loc[~eligible_mask]
        excluded_tail_bar_count = int(len(excluded_tail_df))
        excluded_tail_start_utc = (
            pd.to_datetime(excluded_tail_df["timestamp_utc"], utc=True).iloc[0].isoformat()
            if excluded_tail_bar_count > 0
            else None
        )
        excluded_tail_end_utc = (
            pd.to_datetime(excluded_tail_df["timestamp_utc"], utc=True).iloc[-1].isoformat()
            if excluded_tail_bar_count > 0
            else None
        )
    else:
        eligible_df = df.reset_index(drop=True)
        excluded_tail_bar_count = 0
        excluded_tail_start_utc = None
        excluded_tail_end_utc = None

    if len(eligible_df) < 15:
        raise EvaluationProtocolError(
            f"Eligible historical subset after exclusive cutoff [{cutoff_iso}] has only {len(eligible_df)} bars (< 15 minimum)."
        )

    elig_ts = pd.to_datetime(eligible_df["timestamp_utc"], utc=True)
    eligible_start_utc = elig_ts.iloc[0].isoformat()
    eligible_end_utc = elig_ts.iloc[-1].isoformat()
    if cutoff_dt is not None and elig_ts.iloc[-1] >= pd.Timestamp(cutoff_dt):
        raise EvaluationProtocolError(
            f"Exclusive cutoff invariant violated: eligible_end_utc ({eligible_end_utc}) >= cutoff ({cutoff_iso})."
        )

    eligible_subset_fp = compute_dataframe_subset_fingerprint(eligible_df)
    registry_fp = compute_exposure_registry_fingerprint(storage)

    train_df: pd.DataFrame | None = None
    val_df: pd.DataFrame | None = None
    holdout_df: pd.DataFrame | None = None

    if mode in (PROTOCOL_RESEARCH_60_20_20, PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE):
        train_df, val_df, holdout_df = chronological_three_way_split(
            eligible_df, train_ratio=0.60, validation_ratio=0.20
        )
        train_bounds = {
            "start_utc": pd.Timestamp(train_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
            "end_utc": pd.Timestamp(train_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
            "bar_count": int(len(train_df)),
        }
        val_bounds = {
            "start_utc": pd.Timestamp(val_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
            "end_utc": pd.Timestamp(val_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
            "bar_count": int(len(val_df)),
        }
        holdout_bounds = {
            "start_utc": pd.Timestamp(holdout_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
            "end_utc": pd.Timestamp(holdout_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
            "bar_count": int(len(holdout_df)),
        }
        part_algo = PARTITIONING_ALGORITHM_VERSION
        holdout_auth_status = "unlocked_explicit_operator_override" if unlock_final_holdout else "locked"
    else:
        # Preserve exact V1.1 regression_70_30 split alongside 60/20/20 metadata compatibility
        train_df, val_df, holdout_df = chronological_three_way_split(
            eligible_df, train_ratio=0.60, validation_ratio=0.20
        )
        split_70 = max(2, min(int(len(eligible_df) * 0.70), len(eligible_df) - 2))
        train_bounds = {
            "start_utc": elig_ts.iloc[0].isoformat(),
            "end_utc": elig_ts.iloc[split_70 - 1].isoformat(),
            "bar_count": int(split_70),
        }
        val_bounds = {
            "start_utc": elig_ts.iloc[split_70].isoformat(),
            "end_utc": elig_ts.iloc[-1].isoformat(),
            "bar_count": int(len(eligible_df) - split_70),
        }
        holdout_bounds = dict(val_bounds)
        part_algo = REGRESSION_PARTITIONING_ALGORITHM_VERSION
        holdout_auth_status = "regression_70_30_evaluated"

    # Section 8: Check Historical Exposure Registry on the computed protected holdout partition!
    market_lib = HistoricalMarketLibrary(storage)
    holdout_exposure_check = market_lib.check_interval_exposure(
        symbol=sym,
        timeframe=tf,
        start_utc=holdout_bounds["start_utc"],
        end_utc=holdout_bounds["end_utc"],
        dataset_sha256=dataset_sha256,
        include_administrative_only=False,
    )
    train_val_exposure_check = market_lib.check_interval_exposure(
        symbol=sym,
        timeframe=tf,
        start_utc=train_bounds["start_utc"],
        end_utc=val_bounds["end_utc"],
        dataset_sha256=dataset_sha256,
        include_administrative_only=False,
    )

    enforce_clean_holdout = (
        fail_on_holdout_exposure_overlap
        if fail_on_holdout_exposure_overlap is not None
        else (mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE)
    )
    if enforce_clean_holdout and holdout_exposure_check["any_research_exposure_overlap"]:
        raise EvaluationProtocolError(
            f"Protected holdout [{holdout_bounds['start_utc']} .. {holdout_bounds['end_utc']}] overlaps "
            f"prior strategy-development exposure in Historical Exposure Registry "
            f"(earliest overlapping exposure: {holdout_exposure_check.get('earliest_overlapping_exposure_start_utc')}). "
            "Adjust exclusive --end-utc strictly earlier than prior exposure."
        )

    holdout_exposure_classification = (
        "previously_exposed_within_confluence_ai"
        if holdout_exposure_check["any_research_exposure_overlap"]
        else "no_known_prior_strategy_development_exposure_within_confluence_ai"
    )

    manifest_core: dict[str, Any] = {
        "schema_version": "v1.5.1",
        "source_dataset_uuid": dataset_id,
        "source_dataset_sha256": dataset_sha256,
        "symbol": sym,
        "timeframe": tf,
        "evaluation_protocol": mode,
        "exclusive_cutoff_utc": cutoff_iso,
        "cutoff_enforced_physically": cutoff_dt is not None,
        "source_archive_bar_count": source_bar_count,
        "source_archive_start_utc": source_start_utc,
        "source_archive_end_utc": source_end_utc,
        "excluded_tail_bar_count": excluded_tail_bar_count,
        "excluded_tail_start_utc": excluded_tail_start_utc,
        "excluded_tail_end_utc": excluded_tail_end_utc,
        "eligible_start_utc": eligible_start_utc,
        "eligible_end_utc": eligible_end_utc,
        "eligible_bar_count": int(len(eligible_df)),
        "eligible_subset_fingerprint": eligible_subset_fp,
        "training_partition": train_bounds,
        "validation_partition": val_bounds,
        "protected_holdout_partition": holdout_bounds,
        "exposure_registry_fingerprint": registry_fp,
        "partitioning_algorithm_version": part_algo,
        "holdout_authorization_status": holdout_auth_status,
        "protected_holdout_locked": not unlock_final_holdout if mode != PROTOCOL_REGRESSION_70_30 else False,
        "protected_holdout_exposure_classification": holdout_exposure_classification,
        "train_val_prior_strategy_exposure_detected": bool(train_val_exposure_check["any_research_exposure_overlap"]),
        "protected_holdout_prior_strategy_exposure_detected": bool(
            holdout_exposure_check["any_research_exposure_overlap"]
        ),
        "administrative_quality_checks_excluded_from_contamination": True,
        "llm_pretraining_independence_claimed": False,
        "epistemic_classification_note": (
            "Protected holdout classification reflects tracked strategy-development exposure within CONFLUENCE AI only. "
            "Historical data is NOT claimed to be independent of an LLM's original pretraining corpus; only future "
            "prospective out-of-time bars collected after strategy freeze are fully prospective."
        ),
    }

    # Immutable manifest fingerprint excludes only the fingerprint field itself
    manifest_fp = hashlib.sha256(
        json.dumps(manifest_core, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()

    manifest: dict[str, Any] = {
        **manifest_core,
        "evaluation_manifest_fingerprint": manifest_fp,
        "protected_holdout_exposure_audit": holdout_exposure_check,
    }

    return eligible_df, train_df, val_df, holdout_df, manifest
