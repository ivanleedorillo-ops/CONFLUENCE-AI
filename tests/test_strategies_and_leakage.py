"""Tests for all baseline strategies and anti-lookahead leakage enforcement."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backtesting.models import BacktestConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.base import StrategyBase
from backtesting.strategies.baselines import STRATEGY_REGISTRY, create_strategy
from backtesting.validation import check_no_lookahead_leakage


def _sample_market_df(n: int = 240) -> pd.DataFrame:
    rng = np.random.default_rng(2026)
    t = np.arange(n, dtype=np.float64)
    # Oscillating + trending synthetic series so all 4 baseline strategies trigger trades
    wave = 2600.0 + 18.0 * np.sin(t / 11.0) + 0.12 * t + np.cumsum(rng.normal(0.0, 2.2, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-01 00:00:00", periods=n, freq="1h", tz="UTC"),
            "open": wave,
            "high": wave + 4.5,
            "low": wave - 4.5,
            "close": wave + rng.normal(0.0, 1.0, size=n),
            "tick_volume": np.full(n, 300, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 20, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


class _LeakyLookaheadStrategy(StrategyBase):
    """Intentionally flawed strategy peeking at tomorrow's close (must be caught!)."""

    name = "leaky_cheat"
    version = "0.0.1"

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        future_up = df["close"].shift(-1) > df["close"]
        return future_up.map({True: 1, False: -1}).fillna(0).astype("int8")


@pytest.mark.parametrize("strategy_name", sorted(STRATEGY_REGISTRY.keys()))
def test_every_baseline_strategy_is_causal_and_executes_next_bar(strategy_name: str) -> None:
    df = _sample_market_df()
    strat = create_strategy(strategy_name)

    leakage = check_no_lookahead_leakage(strat, df)
    assert leakage["passed"] is True, f"Look-ahead leakage detected in {strategy_name}: {leakage}"

    cfg = BacktestConfig(symbol="XAUUSD", timeframe="H1", strategy_name=strategy_name, random_seed=7)
    res = DeterministicBacktester().run(df, cfg, strategy=strat)

    assert res.metrics.trade_count >= 1
    for trade in res.trades:
        assert trade.entry_time_utc > trade.signal_time_utc
        assert trade.exit_time_utc >= trade.entry_time_utc


def test_anti_lookahead_checker_catches_leaky_strategy() -> None:
    df = _sample_market_df(n=120)
    leaky = _LeakyLookaheadStrategy()

    leakage = check_no_lookahead_leakage(leaky, df)
    assert leakage["passed"] is False
    assert len(leakage["violations"]) >= 1
