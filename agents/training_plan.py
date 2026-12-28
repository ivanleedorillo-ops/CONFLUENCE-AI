"""Bounded preparation for the historical study. Only training OHLC enters this module."""

from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.matched import CUTOFF, GRID, TASKS, config, digest, seal
from agents.process_lock import WorkerLockManager
from engine.data.market_library import HistoricalMarketLibrary
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    compute_dataframe_subset_fingerprint,
    compute_exposure_registry_fingerprint,
)
from engine.storage import ResearchStorage

GOLD = "XAUUSD_M15"


def training_data(storage, task):
    """Verify source identity and partition metadata. Decode only training price rows."""
    if task not in (*TASKS, GOLD, "XAUUSD_H1"):
        raise ValueError("Unknown task")
    sym, tf = task.split("_")
    library = HistoricalMarketLibrary(storage)
    (manifest,) = [
        x
        for x in library._load_v2_manifests()
        if (x["symbol"], x["timeframe"], x["dataset_version"]) == (sym, tf, 2)
    ]
    (row,) = [
        x
        for x in library.scan_processed_datasets()
        if x["sha256"] == manifest["sha256"]
    ]
    path = storage.resolve_safe_path(row["storage_path"])
    raw = storage.resolve_safe_path(manifest["raw_path"])
    if (
        not row["validation_is_valid"]
        or storage.compute_sha256(path) != manifest["sha256"]
        or storage.compute_sha256(raw) != manifest["raw_sha256"]
        or not manifest["protected_partition"]["final_holdout_locked"]
    ):
        raise ValueError("Unverified or unlocked archive")
    source = pq.ParquetFile(path)
    timestamps = source.read(columns=["timestamp_utc"]).to_pandas()["timestamp_utc"]
    if (
        len(timestamps) != manifest["bar_count"]
        or not timestamps.is_monotonic_increasing
        or timestamps.duplicated().any()
        or timestamps.isna().any()
        or str(timestamps.dt.tz) != "UTC"
        or timestamps.iloc[0].isoformat() != manifest["period_start_utc"]
        or timestamps.iloc[-1].isoformat() != manifest["period_end_utc"]
    ):
        raise ValueError("Invalid time index")
    size = int((timestamps < pd.Timestamp(CUTOFF)).sum())
    first, second = int(size * 0.60), int(size * 0.80)
    if first < 60 or second >= size:
        raise ValueError("Insufficient partition")

    def bounds(start, end):
        return dict(
            start_utc=timestamps.iloc[start].isoformat(),
            end_utc=timestamps.iloc[end - 1].isoformat(),
            bar_count=end - start,
        )

    parts = dict(
        training=bounds(0, first),
        validation=bounds(first, second),
        protected=bounds(second, size),
    )
    exposure = {}
    for name, part in parts.items():
        details = library.check_interval_exposure(
            symbol=sym,
            timeframe=tf,
            start_utc=part["start_utc"],
            end_utc=part["end_utc"],
            dataset_sha256=row["sha256"],
        )
        exposure[name] = details["any_research_exposure_overlap"]
    if exposure["protected"]:
        raise PermissionError("Protected period overlaps known research")
    # A Parquet batch is sliced before conversion. No validation or holdout prices enter pandas.
    train = next(source.iter_batches(batch_size=first)).to_pandas()
    if len(train) != first or not train["timestamp_utc"].equals(
        timestamps.iloc[:first]
    ):
        raise ValueError("Training index mismatch")
    epoch = pq.ParquetFile(raw).read(columns=["time"]).to_pandas()["time"]
    if not pd.to_datetime(epoch, unit="s", utc=True).equals(timestamps):
        raise ValueError("Raw and processed timestamps disagree")
    if (train["spread"] < 0).any() or train["spread"].isna().any():
        raise ValueError("Invalid spread")
    details = dict(
        task=task,
        dataset=manifest["dataset_uuid"],
        sha256=row["sha256"],
        raw_sha256=manifest["raw_sha256"],
        protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        cutoff=CUTOFF,
        parts=parts,
        excluded_tail=len(timestamps) - size,
        exposure=exposure,
        exposure_registry=compute_exposure_registry_fingerprint(storage),
        training_hash=compute_dataframe_subset_fingerprint(train),
        locked=True,
        source_clock="unverified",
        zero_spread=int((train.spread == 0).sum()),
        positive_spread=int((train.spread > 0).sum()),
        quality=manifest["quality_status"],
        gaps=manifest["gap_summary"],
    )
    return train, details


def treatment(storage, details):
    symbol, timeframe = details["task"].split("_")
    boundary = datetime.fromisoformat(details["parts"]["training"]["end_utc"])
    result = AdaptiveResearchMemoryEngine(storage).retrieve_adaptive_findings(
        symbol=symbol,
        timeframe=timeframe,
        stage="hypothesis_development",
        exclude_after_evidence_utc=boundary,
        limit=100,
    )
    eligible = [
        item
        for item in result["findings"]
        if item["timeframe"] == timeframe
        and item["evidence_classification"] == "in_sample_safe"
    ]
    return dict(
        count=len(eligible),
        exclusions=result["excluded_counts"],
        boundary=boundary.isoformat(),
        treatment="verified" if eligible else "memory-empty",
    )


def grid():
    for index in range(len(GRID)):
        base = config(GOLD, index)
        yield base
        if base.risk_config.stop_loss_atr_mult is not None:
            yield replace(
                base,
                risk_config=replace(
                    base.risk_config,
                    take_profit_atr_mult=2 * base.risk_config.stop_loss_atr_mult,
                ),
            )


def proposal(details):
    if details["task"] != GOLD or not details["locked"]:
        raise ValueError("XAUUSD M15 v2 required")
    return dict(
        version="1.7.1",
        source=details,
        status="awaiting_operator_approval",
        scope="training_only",
        grid=[asdict(c) for c in grid()],
        benchmark="passive_long_same_costs",
        max_evaluations=65,
        selection="highest training excess with >=30 trades and DD <20%, ties by grid order",
        stress_multiplier=1.5,
        validation_runs=0,
        holdout_runs=0,
        external_requests=0,
        hypothesis="At least one eligible strategy beats passive long and stays profitable at 1.5x costs.",
        falsification="No eligible strategy beats passive long or the selected net is nonpositive under stress.",
        evidence="retrospective_training",
        promotion=False,
    )


def audit(storage):
    from engine.paper.observation import resources

    lock = WorkerLockManager(storage)
    owner = lock.acquire(worker_id="training-preparation")
    try:
        tasks, gold = {}, {}
        for task in (*TASKS, GOLD, "XAUUSD_H1"):
            train, details = training_data(storage, task)
            if task != "XAUUSD_H1":
                tasks[task] = treatment(storage, details)
            if task.startswith("XAUUSD"):
                gold[task] = train["timestamp_utc"]
            if task == GOLD:
                plan = proposal(details)
                stamp = digest(plan)
                folder = storage.root / "experiments" / "training_plans"
                seal(folder, stamp, plan)
                session_gaps = train.timestamp_utc.diff().dt.total_seconds()
                sessions = train.loc[session_gaps > 3600, "timestamp_utc"]
                by_month = sessions.groupby(sessions.dt.month).apply(
                    lambda group: int(group.dt.hour.mode().iloc[0])
                )
                summary = dict(
                    manifest=stamp,
                    source=details,
                    session_start_modal_hour=by_month.to_dict(),
                )
        alignment = {}
        for task in ("XAUUSD_H1", "XAUUSD_H4"):
            times = gold[task]
            common = times[
                (times >= gold[GOLD].iloc[0]) & (times <= gold[GOLD].iloc[-1])
            ]
            missing = common[~common.isin(gold[GOLD])]
            delta = gold[GOLD].iloc[gold[GOLD].searchsorted(missing)].reset_index(
                drop=True
            ) - missing.reset_index(drop=True)
            alignment[task] = dict(
                overlap=len(common),
                aligned=len(common) - len(missing),
                missing_utc_hours=missing.dt.hour.value_counts().to_dict(),
                next_m15_delay_seconds=delta.dt.total_seconds()
                .value_counts()
                .to_dict(),
            )
        summary.update(
            treatment=tasks,
            alignment=alignment,
            resources=resources(),
            candidate_status="STRATEGY_NOT_VALIDATED",
        )
        seal(folder, "audit-" + digest(summary), summary)
        return summary
    finally:
        lock.release(owner.owner_id)


if __name__ == "__main__":
    import json
    import sys
    from engine.paper.__main__ import constrain

    constrain(1, 2048)
    root = Path(sys.argv[1])
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("Mounted local root required")
    print(json.dumps(audit(ResearchStorage(root)), indent=2))
