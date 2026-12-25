"""Tests for chronological train/test splits, walk-forward, sensitivity, and artifact persistence."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import (
    chronological_train_test_split,
    run_cost_sensitivity,
    run_out_of_sample_evaluation,
    run_parameter_sensitivity_in_sample,
    run_walk_forward_validation,
)
from engine.storage import ResearchStorage


def _sample_df(n: int = 300) -> pd.DataFrame:
    rng = np.random.default_rng(99)
    t = np.arange(n, dtype=np.float64)
    prices = 2600.0 + 20.0 * np.sin(t / 14.0) + np.cumsum(rng.normal(0.05, 2.5, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-01 00:00:00", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": prices + 3.5,
            "low": prices - 3.5,
            "close": prices + rng.normal(0.0, 0.8, size=n),
            "tick_volume": np.full(n, 350, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 22, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


def test_chronological_split_and_out_of_sample_evaluation() -> None:
    df = _sample_df(260)
    train_df, test_df = chronological_train_test_split(df, train_ratio=0.70)
    assert train_df["timestamp_utc"].iloc[-1] < test_df["timestamp_utc"].iloc[0]
    assert len(train_df) + len(test_df) == len(df)

    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 8, "slow_window": 24},
    )
    eval_report = run_out_of_sample_evaluation(df, cfg, train_ratio=0.70)

    assert eval_report["anti_leakage_check"]["passed"] is True
    assert eval_report["in_sample"]["split_label"] == "in_sample"
    assert eval_report["out_of_sample"]["split_label"] == "out_of_sample"
    assert eval_report["out_of_sample_benchmark"]["strategy_name"] == "buy_and_hold"


def test_cost_sensitivity_walk_forward_and_in_sample_param_scan() -> None:
    df = _sample_df(260)
    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 6, "slow_window": 18},
        cost_model=CostModel(spread_mode="bar_spread", slippage_points=4.0, commission_per_lot_round_turn=7.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10),
    )

    sens = run_cost_sensitivity(df, cfg, multipliers=(0.5, 1.0, 2.0))
    assert len(sens) == 3
    # Higher transaction cost multiplier must increase total transaction costs and reduce net profit
    assert sens[2]["total_costs_usd"] > sens[0]["total_costs_usd"]
    assert sens[2]["net_profit"] <= sens[0]["net_profit"]

    wf = run_walk_forward_validation(df, cfg, n_folds=3)
    assert wf["n_folds"] == 3
    assert len(wf["folds"]) == 3

    train_df, _ = chronological_train_test_split(df, train_ratio=0.70)
    grid = [
        {"fast_window": 5, "slow_window": 15},
        {"fast_window": 10, "slow_window": 30},
        {"fast_window": 15, "slow_window": 45},
    ]
    scan = run_parameter_sensitivity_in_sample(train_df, cfg, grid)
    # Every candidate is recorded (including unprofitable ones) to prevent cherry-picking
    assert len(scan) == 3


def test_backtest_artifact_persistence_writes_atomic_files(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    df = _sample_df(120)
    cfg = BacktestConfig(symbol="XAUUSD", timeframe="H1", strategy_name="breakout")
    sim = DeterministicBacktester()
    result = sim.run(df, cfg)

    paths = sim.save_artifacts(result, storage, "test_run_001")
    for key in ("trades_path", "equity_curve_path", "report_path"):
        assert Path(paths[key]).is_file()
