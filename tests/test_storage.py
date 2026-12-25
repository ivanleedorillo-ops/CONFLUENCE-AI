"""Tests for safe atomic research storage and traversal protection."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from engine.storage import REQUIRED_SUBDIRECTORIES, ResearchStorage, UnsafeStoragePathError


def test_storage_creates_required_directories_and_atomic_writes(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    for rel in REQUIRED_SUBDIRECTORIES:
        assert (tmp_path / rel).is_dir()

    written = storage.atomic_write_json("reports/test_report.json", {"status": "ok", "bars": 42})
    assert written.is_file()
    checksum = storage.compute_sha256(written)
    assert len(checksum) == 64

    # Overwrite protection blocks silent overwriting of historical artifacts
    with pytest.raises(FileExistsError):
        storage.atomic_write_json("reports/test_report.json", {"status": "mutated"})

    # Explicit overwrite=True succeeds atomically
    updated = storage.atomic_write_json("reports/test_report.json", {"status": "updated"}, overwrite=True)
    assert storage.compute_sha256(updated) != checksum


def test_storage_blocks_traversal_unc_schemes_and_outside_paths(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)

    unsafe_candidates = [
        "",
        "../outside.txt",
        r"market_data\..\..\escape.parquet",
        "file://C:/Windows/win.ini",
        r"\\server\share\file.parquet",
        "bad\x00name.json",
        str(tmp_path.parent / "escaped.parquet"),
        str(tmp_path),
    ]

    for bad in unsafe_candidates:
        with pytest.raises(UnsafeStoragePathError):
            storage.resolve_safe_path(bad)


def test_storage_saves_raw_and_processed_datasets_separately_with_checksums(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    ts = pd.date_range("2026-10-01 00:00:00", periods=3, freq="1h", tz="UTC")
    raw_df = pd.DataFrame(
        {"time": [int(t.timestamp()) for t in ts], "open": [1.1, 1.11, 1.12], "high": [1.12, 1.13, 1.14], "low": [1.09, 1.10, 1.11], "close": [1.11, 1.12, 1.13]}
    )
    processed_df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": [1.1, 1.11, 1.12],
            "high": [1.12, 1.13, 1.14],
            "low": [1.09, 1.10, 1.11],
            "close": [1.11, 1.12, 1.13],
            "tick_volume": [100, 110, 120],
            "real_volume": [0, 0, 0],
            "spread": [10, 10, 11],
            "symbol": ["EURUSD"] * 3,
            "timeframe": ["H1"] * 3,
        }
    )

    manifest = storage.save_market_dataset(
        raw_df=raw_df,
        processed_df=processed_df,
        symbol="EURUSD",
        timeframe="H1",
        source="mt5",
        validation_report={"is_valid": True},
        provenance={"adapter": "test"},
    )

    assert Path(manifest["raw_path"]).is_file()
    assert Path(manifest["storage_path"]).is_file()
    assert "raw" in manifest["raw_path"]
    assert "processed" in manifest["storage_path"]
    assert manifest["sha256"] == storage.compute_sha256(Path(manifest["storage_path"]))
    assert manifest["raw_sha256"] == storage.compute_sha256(Path(manifest["raw_path"]))
    assert manifest["bar_count"] == 3
