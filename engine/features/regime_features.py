"""V1.5 Deterministic, Strictly Causal Training-Period Market-Regime Feature Foundation.

SCIENTIFIC INTEGRITY INVARIANTS (Section 17):
  - Strictly causal and timestamp-aware: feature[t] depends ONLY on market data from indices [0..t].
  - Never peeks at future bars [t+1..N]; optional `training_end_utc` enforces a hard chronological
    cut BEFORE computing any rolling or expanding statistics.
  - Explicitly distinguishes deterministic OBSERVED FEATURES from heuristic INFERRED REGIME LABELS.
  - Never claims that any feature or inferred regime establishes a profitable trading advantage.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from engine.config import get_instrument_spec
from engine.features.technical import atr, log_returns, rolling_high, rolling_low, sma


OBSERVED_FEATURE_COLUMNS: tuple[str, ...] = (
    "log_return_1",
    "return_5",
    "return_20",
    "realized_vol_20",
    "realized_vol_60",
    "trend_strength_20",
    "ma_slope_20",
    "ma_slope_50",
    "autocorr_lag1_50",
    "atr_14",
    "atr_pct_14",
    "trading_range_pct_20",
    "rolling_drawdown_50",
    "effective_spread_points",
    "spread_to_atr_ratio",
    "session_bucket",
    "tick_volume_zscore_20",
)


def _session_bucket_from_hour(hour: int) -> str:
    if 0 <= hour < 7:
        return "asia_00_07"
    if 7 <= hour < 13:
        return "london_07_13"
    if 13 <= hour < 17:
        return "london_ny_overlap_13_17"
    if 17 <= hour < 21:
        return "ny_late_17_21"
    return "rollover_21_00"


def _rolling_lag1_autocorr(series: pd.Series, window: int = 50) -> pd.Series:
    """Strictly causal rolling lag-1 Pearson autocorrelation using only [t-window+1 .. t]."""
    shifted = series.shift(1)
    return series.rolling(window=window, min_periods=window).corr(shifted)


def extract_causal_regime_features(
    df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    training_end_utc: str | pd.Timestamp | None = None,
) -> dict[str, Any]:
    """Compute strictly causal observed market-regime features and separate descriptive heuristic labels.

    If `training_end_utc` is provided, all bars strictly after `training_end_utc` are excluded BEFORE
    any calculation so protected validation/holdout bars can never influence scaling, rolling stats,
    or quantile thresholds.
    """
    if df is None or len(df) == 0:
        raise ValueError("Input DataFrame must contain at least one OHLCV bar.")

    sym = symbol.upper().strip()
    tf = timeframe.upper().strip()

    work = df.copy().reset_index(drop=True)
    ts = pd.to_datetime(work["timestamp_utc"], utc=True)
    if not ts.is_monotonic_increasing:
        raise ValueError("Input OHLCV DataFrame must be chronologically ordered before feature extraction.")

    excluded_future_bars = 0
    if training_end_utc is not None:
        cutoff = pd.Timestamp(training_end_utc).tz_convert("UTC") if pd.Timestamp(training_end_utc).tzinfo else pd.Timestamp(training_end_utc, tz="UTC")
        mask = ts <= cutoff
        excluded_future_bars = int((~mask).sum())
        work = work.loc[mask].reset_index(drop=True)
        ts = ts.loc[mask].reset_index(drop=True)

    if len(work) == 0:
        raise ValueError("Zero bars remain within the allowed training_end_utc boundary.")

    close = work["close"].astype("float64")
    high = work["high"].astype("float64")
    low = work["low"].astype("float64")
    spread_raw = work["spread"].astype("float64") if "spread" in work.columns else pd.Series(0.0, index=work.index)
    tick_vol = work["tick_volume"].astype("float64") if "tick_volume" in work.columns else pd.Series(0.0, index=work.index)

    try:
        spec = get_instrument_spec(sym)
        fallback_spread_pts = float(spec.default_spread_points)
        point_size = float(spec.point)
    except KeyError:
        fallback_spread_pts = 15.0
        point_size = 0.0001

    # --- 1. Deterministic Observed Features (strictly causal: [0..t] only) ---
    obs = pd.DataFrame({"timestamp_utc": ts})
    obs["log_return_1"] = log_returns(close)
    obs["return_5"] = close.pct_change(5)
    obs["return_20"] = close.pct_change(20)

    obs["realized_vol_20"] = obs["log_return_1"].rolling(window=20, min_periods=20).std(ddof=1)
    obs["realized_vol_60"] = obs["log_return_1"].rolling(window=60, min_periods=60).std(ddof=1)

    # Kaufman-style causal directional efficiency ratio in [0, 1]
    net_move_20 = (close - close.shift(20)).abs()
    path_len_20 = close.diff().abs().rolling(window=20, min_periods=20).sum()
    obs["trend_strength_20"] = (net_move_20 / path_len_20.replace(0.0, np.nan)).clip(0.0, 1.0)

    sma20 = sma(close, 20)
    sma50 = sma(close, 50)
    obs["ma_slope_20"] = (sma20 - sma20.shift(5)) / sma20.shift(5).replace(0.0, np.nan)
    obs["ma_slope_50"] = (sma50 - sma50.shift(10)) / sma50.shift(10).replace(0.0, np.nan)

    obs["autocorr_lag1_50"] = _rolling_lag1_autocorr(obs["log_return_1"], window=50)

    atr14 = atr(work, 14)
    obs["atr_14"] = atr14
    obs["atr_pct_14"] = (atr14 / close.replace(0.0, np.nan)) * 100.0

    rh20 = rolling_high(high, 20)
    rl20 = rolling_low(low, 20)
    obs["trading_range_pct_20"] = ((rh20 - rl20) / close.replace(0.0, np.nan)) * 100.0

    rolling_peak_50 = close.rolling(window=50, min_periods=1).max()
    obs["rolling_drawdown_50"] = ((close - rolling_peak_50) / rolling_peak_50.replace(0.0, np.nan)) * 100.0

    eff_spread_pts = spread_raw.where(spread_raw > 0.0, fallback_spread_pts)
    obs["effective_spread_points"] = eff_spread_pts
    obs["spread_to_atr_ratio"] = (eff_spread_pts * point_size) / atr14.replace(0.0, np.nan)

    obs["session_bucket"] = ts.dt.hour.map(_session_bucket_from_hour)

    tv_mean = tick_vol.rolling(window=20, min_periods=20).mean()
    tv_std = tick_vol.rolling(window=20, min_periods=20).std(ddof=1)
    obs["tick_volume_zscore_20"] = (tick_vol - tv_mean) / tv_std.replace(0.0, np.nan)

    # --- 2. Separate Heuristic Descriptive Inferred Regime Labels (strictly causal expanding medians) ---
    # Explicitly separated from observed features and NEVER presented as proof of edge.
    expanding_vol_med = obs["realized_vol_20"].expanding(min_periods=60).median()
    inferred = pd.DataFrame({"timestamp_utc": ts})
    inferred["volatility_regime_heuristic"] = np.where(
        obs["realized_vol_20"].isna() | expanding_vol_med.isna(),
        "insufficient_warmup",
        np.where(obs["realized_vol_20"] >= expanding_vol_med * 1.25, "elevated_vol", np.where(obs["realized_vol_20"] <= expanding_vol_med * 0.75, "compressed_vol", "normal_vol")),
    )
    inferred["trend_regime_heuristic"] = np.where(
        obs["trend_strength_20"].isna() | obs["ma_slope_20"].isna(),
        "insufficient_warmup",
        np.where(
            obs["trend_strength_20"] >= 0.45,
            np.where(obs["ma_slope_20"] >= 0.0, "directional_up_descriptive", "directional_down_descriptive"),
            "range_or_chop_descriptive",
        ),
    )

    valid_vol = obs["realized_vol_20"].dropna()
    valid_ac = obs["autocorr_lag1_50"].dropna()
    valid_ts = obs["trend_strength_20"].dropna()

    summary: dict[str, Any] = {
        "symbol": sym,
        "timeframe": tf,
        "bars_processed": int(len(work)),
        "excluded_future_bars_after_cutoff": excluded_future_bars,
        "period_start_utc": ts.iloc[0].isoformat(),
        "period_end_utc": ts.iloc[-1].isoformat(),
        "strictly_causal": True,
        "observed_feature_columns": list(OBSERVED_FEATURE_COLUMNS),
        "observed_summary_training_only": {
            "median_realized_vol_20": round(float(valid_vol.median()), 6) if len(valid_vol) > 0 else None,
            "median_trend_strength_20": round(float(valid_ts.median()), 4) if len(valid_ts) > 0 else None,
            "median_autocorr_lag1_50": round(float(valid_ac.median()), 4) if len(valid_ac) > 0 else None,
            "zero_recorded_spread_bars": int((spread_raw == 0).sum()),
            "fallback_spread_points_used_when_zero": fallback_spread_pts,
        },
        "inferred_regime_distribution_heuristic_only": {
            "volatility_regime_counts": inferred["volatility_regime_heuristic"].value_counts().to_dict(),
            "trend_regime_counts": inferred["trend_regime_heuristic"].value_counts().to_dict(),
            "heuristic_descriptive_only": True,
            "predictive_advantage_unproven": True,
        },
        "epistemic_disclaimer": (
            "Observed features are strictly causal historical descriptors calculated within the authorized "
            "training window. Inferred regime labels are heuristic partitions and do NOT establish a "
            "profitable trading advantage."
        ),
    }

    return {
        "observed_features": obs,
        "inferred_regimes": inferred,
        "summary": summary,
    }


def verify_strict_causality(
    df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    split_index: int,
) -> dict[str, Any]:
    """Prove zero future-data leakage by mutating bars[split_index:] dramatically and asserting exact equality on bars[:split_index]."""
    if split_index < 65 or split_index >= len(df) - 5:
        raise ValueError("split_index must leave sufficient warmup before and future bars after.")

    baseline = extract_causal_regime_features(df, symbol=symbol, timeframe=timeframe)
    perturbed_df = df.copy().reset_index(drop=True)
    # Apply extreme future perturbation after split_index
    perturbed_df.loc[split_index:, "open"] = perturbed_df.loc[split_index:, "open"] * 3.5 + 250.0
    perturbed_df.loc[split_index:, "high"] = perturbed_df.loc[split_index:, "high"] * 4.0 + 300.0
    perturbed_df.loc[split_index:, "low"] = perturbed_df.loc[split_index:, "low"] * 3.0 + 200.0
    perturbed_df.loc[split_index:, "close"] = perturbed_df.loc[split_index:, "close"] * 3.5 + 260.0
    if "spread" in perturbed_df.columns:
        perturbed_df.loc[split_index:, "spread"] = 999
    if "tick_volume" in perturbed_df.columns:
        perturbed_df.loc[split_index:, "tick_volume"] = 999999

    perturbed = extract_causal_regime_features(perturbed_df, symbol=symbol, timeframe=timeframe)

    base_obs = baseline["observed_features"].iloc[:split_index]
    pert_obs = perturbed["observed_features"].iloc[:split_index]
    base_inf = baseline["inferred_regimes"].iloc[:split_index]
    pert_inf = perturbed["inferred_regimes"].iloc[:split_index]

    mismatched_columns: list[str] = []
    for col in base_obs.columns:
        if col == "timestamp_utc":
            continue
        s1, s2 = base_obs[col], pert_obs[col]
        if pd.api.types.is_numeric_dtype(s1):
            a = s1.to_numpy(dtype=np.float64)
            b = s2.to_numpy(dtype=np.float64)
            equal_mask = np.isclose(a, b, rtol=0.0, atol=1e-12, equal_nan=True)
            if not bool(equal_mask.all()):
                mismatched_columns.append(col)
        else:
            if not bool((s1.astype(str) == s2.astype(str)).all()):
                mismatched_columns.append(col)

    for col in base_inf.columns:
        if col == "timestamp_utc":
            continue
        if not bool((base_inf[col].astype(str) == pert_inf[col].astype(str)).all()):
            mismatched_columns.append(f"inferred:{col}")

    return {
        "causality_verified": len(mismatched_columns) == 0,
        "checked_prefix_bars": split_index,
        "perturbed_future_bars": len(df) - split_index,
        "mismatched_columns": mismatched_columns,
    }
