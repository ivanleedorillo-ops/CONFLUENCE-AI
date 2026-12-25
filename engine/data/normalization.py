"""Normalize raw OHLCV data into the canonical CONFLUENCE AI UTC schema."""

from __future__ import annotations

import pandas as pd

CANONICAL_OHLCV_COLUMNS: tuple[str, ...] = (
    "timestamp_utc",
    "open",
    "high",
    "low",
    "close",
    "tick_volume",
    "real_volume",
    "spread",
    "symbol",
    "timeframe",
)


def normalize_mt5_rates(
    raw_df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
) -> pd.DataFrame:
    """Normalize MT5 structured rate columns to canonical UTC OHLCV columns without sorting silently.

    Preserving raw input order ensures downstream validation detects chronological ordering errors
    explicitly rather than masking corrupt feeds.
    """
    if raw_df is None or len(raw_df) == 0:
        return pd.DataFrame(columns=list(CANONICAL_OHLCV_COLUMNS))

    df = raw_df.copy()

    if "timestamp_utc" in df.columns:
        ts = pd.to_datetime(df["timestamp_utc"], utc=True)
    elif "time" in df.columns:
        if pd.api.types.is_numeric_dtype(df["time"]):
            ts = pd.to_datetime(df["time"], unit="s", utc=True)
        else:
            ts = pd.to_datetime(df["time"], utc=True)
    else:
        raise ValueError("Input market data must contain either 'time' (Unix seconds) or 'timestamp_utc'.")

    required_price_cols = ("open", "high", "low", "close")
    missing = [col for col in required_price_cols if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required OHLC columns: {', '.join(missing)}")

    normalized = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": pd.to_numeric(df["open"], errors="coerce").astype("float64"),
            "high": pd.to_numeric(df["high"], errors="coerce").astype("float64"),
            "low": pd.to_numeric(df["low"], errors="coerce").astype("float64"),
            "close": pd.to_numeric(df["close"], errors="coerce").astype("float64"),
            "tick_volume": (
                pd.to_numeric(df["tick_volume"], errors="coerce").fillna(0).astype("int64")
                if "tick_volume" in df.columns
                else pd.Series(0, index=df.index, dtype="int64")
            ),
            "real_volume": (
                pd.to_numeric(df["real_volume"], errors="coerce").fillna(0).astype("int64")
                if "real_volume" in df.columns
                else pd.Series(0, index=df.index, dtype="int64")
            ),
            "spread": (
                pd.to_numeric(df["spread"], errors="coerce").fillna(0).astype("int64")
                if "spread" in df.columns
                else pd.Series(0, index=df.index, dtype="int64")
            ),
            "symbol": symbol.upper().strip(),
            "timeframe": timeframe.upper().strip(),
        }
    )

    return normalized.reset_index(drop=True)
