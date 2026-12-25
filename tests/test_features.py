"""Tests verifying technical features are strictly causal (zero future leakage)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine.features.technical import compute_research_features


def test_research_features_have_zero_future_data_leakage() -> None:
    rng = np.random.default_rng(42)
    n = 120
    close = 2600.0 + np.cumsum(rng.normal(0.0, 3.0, size=n))
    df = pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-01", periods=n, freq="1h", tz="UTC"),
            "open": close - 0.5,
            "high": close + 2.0,
            "low": close - 2.0,
            "close": close,
            "tick_volume": np.full(n, 100, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 20, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )

    full_features = compute_research_features(df)

    # Perturb the future (bars 80..119) dramatically and recompute.
    mutated = df.copy()
    mutated.loc[80:, ["open", "high", "low", "close"]] *= 5.0
    mutated_features = compute_research_features(mutated)

    # Every single feature up to bar 79 MUST remain bit-for-bit identical!
    feature_cols = [
        "log_return_1",
        "sma_20",
        "sma_50",
        "ema_20",
        "rsi_14",
        "atr_14",
        "rolling_high_20",
        "rolling_low_20",
    ]
    for col in feature_cols:
        pd.testing.assert_series_equal(
            full_features[col].iloc[:80],
            mutated_features[col].iloc[:80],
            check_exact=False,
            rtol=1e-12,
            atol=1e-12,
        )
