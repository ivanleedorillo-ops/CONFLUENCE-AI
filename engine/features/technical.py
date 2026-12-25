"""Strictly backward-looking technical features for historical research.

Every function guarantees causal computation: feature[t] depends exclusively on
market data from indices [0..t] and never reads future bars [t+1..N].
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(series: pd.Series, window: int) -> pd.Series:
    if window < 1:
        raise ValueError("SMA window must be >= 1.")
    return series.rolling(window=window, min_periods=window).mean()


def ema(series: pd.Series, window: int) -> pd.Series:
    if window < 1:
        raise ValueError("EMA window must be >= 1.")
    return series.ewm(span=window, adjust=False, min_periods=window).mean()


def rsi(series: pd.Series, window: int = 14) -> pd.Series:
    """Wilder's Relative Strength Index (strictly causal)."""
    if window < 2:
        raise ValueError("RSI window must be >= 2.")
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)

    avg_gain = gain.ewm(alpha=1.0 / window, adjust=False, min_periods=window).mean()
    avg_loss = loss.ewm(alpha=1.0 / window, adjust=False, min_periods=window).mean()

    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    result = 100.0 - (100.0 / (1.0 + rs))
    # Handle zero-loss / zero-gain edge cases causally
    result = result.where(avg_loss != 0.0, np.where(avg_gain > 0.0, 100.0, 50.0))
    result.iloc[:window] = np.nan
    return result


def atr(df: pd.DataFrame, window: int = 14) -> pd.Series:
    """Average True Range (strictly causal)."""
    if window < 1:
        raise ValueError("ATR window must be >= 1.")
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / window, adjust=False, min_periods=window).mean()


def rolling_high(series: pd.Series, window: int) -> pd.Series:
    if window < 1:
        raise ValueError("Rolling window must be >= 1.")
    return series.rolling(window=window, min_periods=window).max()


def rolling_low(series: pd.Series, window: int) -> pd.Series:
    if window < 1:
        raise ValueError("Rolling window must be >= 1.")
    return series.rolling(window=window, min_periods=window).min()


def log_returns(series: pd.Series) -> pd.Series:
    return np.log(series / series.shift(1))


def compute_research_features(df: pd.DataFrame) -> pd.DataFrame:
    """Attach standard causal research features without modifying OHLCV columns."""
    out = df.copy()
    out["log_return_1"] = log_returns(out["close"])
    out["sma_20"] = sma(out["close"], 20)
    out["sma_50"] = sma(out["close"], 50)
    out["ema_20"] = ema(out["close"], 20)
    out["rsi_14"] = rsi(out["close"], 14)
    out["atr_14"] = atr(out, 14)
    out["rolling_high_20"] = rolling_high(out["high"], 20)
    out["rolling_low_20"] = rolling_low(out["low"], 20)
    return out
