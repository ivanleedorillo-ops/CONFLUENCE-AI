"""Tests for OHLCV normalization and strict market-data quality validation."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from engine.data.normalization import normalize_mt5_rates
from engine.data.validation import validate_ohlcv


def _make_clean_df(start: str = "2026-10-05 00:00:00", periods: int = 10, freq: str = "1h") -> pd.DataFrame:
    ts = pd.date_range(start, periods=periods, freq=freq, tz="UTC")
    base = np.linspace(2600.0, 2618.0, periods)
    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": base,
            "high": base + 2.5,
            "low": base - 2.0,
            "close": base + 1.0,
            "tick_volume": np.full(periods, 500, dtype=np.int64),
            "real_volume": np.zeros(periods, dtype=np.int64),
            "spread": np.full(periods, 20, dtype=np.int64),
            "symbol": ["XAUUSD"] * periods,
            "timeframe": ["H1"] * periods,
        }
    )


def test_normalize_mt5_rates_converts_unix_seconds_to_utc() -> None:
    raw = pd.DataFrame(
        {
            "time": [1760000000, 1760003600],
            "open": [2650.0, 2652.0],
            "high": [2655.0, 2656.0],
            "low": [2648.0, 2650.0],
            "close": [2652.0, 2654.0],
            "tick_volume": [120, 140],
            "spread": [18, 22],
            "real_volume": [0, 0],
        }
    )
    norm = normalize_mt5_rates(raw, symbol="xauusd", timeframe="h1")
    assert str(norm["timestamp_utc"].dtype.tz) == "UTC"
    assert list(norm["symbol"]) == ["XAUUSD", "XAUUSD"]
    assert list(norm["timeframe"]) == ["H1", "H1"]


def test_validation_accepts_clean_ohlcv_and_drops_incomplete_forming_candle() -> None:
    df = _make_clean_df("2026-10-05 00:00:00", periods=5, freq="1h")
    # Final candle opened at 04:00 UTC -> closes at 05:00 UTC; simulate now = 04:30 UTC
    now = datetime(2026, 10, 5, 4, 30, 0, tzinfo=timezone.utc)

    processed, report = validate_ohlcv(df, symbol="XAUUSD", timeframe="H1", now_utc=now, drop_incomplete_latest=True)

    assert report.is_valid is True
    assert report.incomplete_current_candle_detected is True
    assert report.incomplete_current_candle_dropped is True
    assert report.input_bar_count == 5
    assert report.output_bar_count == 4
    assert len(processed) == 4


def test_validation_detects_duplicates_ordering_ohlc_and_timezone_violations() -> None:
    # Duplicate timestamp
    dup = _make_clean_df(periods=4)
    dup.loc[2, "timestamp_utc"] = dup.loc[1, "timestamp_utc"]
    _, rep_dup = validate_ohlcv(dup, symbol="XAUUSD", timeframe="H1", now_utc=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert rep_dup.is_valid is False
    assert rep_dup.duplicate_timestamp_count == 1

    # Out-of-order timestamps
    ooo = _make_clean_df(periods=4).iloc[[0, 2, 1, 3]].reset_index(drop=True)
    _, rep_ooo = validate_ohlcv(ooo, symbol="XAUUSD", timeframe="H1", now_utc=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert rep_ooo.is_valid is False
    assert rep_ooo.is_chronological is False
    assert rep_ooo.out_of_order_count == 1

    # Invalid OHLC (high < open)
    bad_ohlc = _make_clean_df(periods=4)
    bad_ohlc.loc[1, "high"] = bad_ohlc.loc[1, "open"] - 5.0
    _, rep_ohlc = validate_ohlcv(bad_ohlc, symbol="XAUUSD", timeframe="H1", now_utc=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert rep_ohlc.is_valid is False
    assert rep_ohlc.invalid_ohlc_count == 1

    # Naive non-UTC timestamps
    naive = _make_clean_df(periods=4)
    naive["timestamp_utc"] = naive["timestamp_utc"].dt.tz_localize(None)
    _, rep_tz = validate_ohlcv(naive, symbol="XAUUSD", timeframe="H1", now_utc=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert rep_tz.is_valid is False
    assert rep_tz.timezone_is_utc is False


def test_validation_reports_gaps_without_manufacturing_missing_bars() -> None:
    # Create Monday H1 bars with a 3-hour unexpected gap (2 missing bars)
    df = _make_clean_df("2026-10-05 00:00:00", periods=6, freq="1h")
    df_with_gap = df.drop(index=[2, 3]).reset_index(drop=True)

    processed, report = validate_ohlcv(
        df_with_gap,
        symbol="XAUUSD",
        timeframe="H1",
        now_utc=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    assert report.is_valid is True
    assert report.unexpected_gap_count == 1
    assert report.estimated_missing_bars_non_weekend == 2
    # Crucial invariant: missing bars must NOT be silently invented!
    assert len(processed) == 4
