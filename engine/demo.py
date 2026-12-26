"""CONFLUENCE AI Deterministic Synthetic Demonstration Mode (Zero Credentials / Zero MT5 Required).

Allows open-source users, researchers, and CI pipelines to verify the entire CONFLUENCE AI workflow
(synthetic OHLCV generation -> chronological pre-exposure protocol -> 5-agent deterministic workflow ->
deterministic backtester -> benchmark-relative evaluation -> adaptive research overview) on a clean
checkout without an NVIDIA API key, MetaTrader 5 terminal, or private broker data.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from agents.adaptive_overview import build_adaptive_research_overview
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.roles import ResearchCoordinatorAgent
from backtesting.benchmarks import evaluate_benchmark_relative
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from engine.storage import ResearchStorage


def generate_synthetic_demo_ohlcv(
    *,
    symbol: str = "DEMO_XAUUSD",
    n_bars: int = 1200,
    seed: int = 42,
    start_utc: str = "2024-01-02T00:00:00+00:00",
) -> pd.DataFrame:
    """Generate a reproducible synthetic H1 OHLCV dataset (clearly labeled synthetic, zero broker data)."""
    rng = np.random.default_rng(seed)
    t0 = datetime.fromisoformat(start_utc).astimezone(timezone.utc)
    times = [t0 + timedelta(hours=i) for i in range(n_bars)]

    # Deterministic regime-switching drift + noise synthetic price path
    drift = np.where(np.arange(n_bars) < n_bars // 2, 0.0001, 0.00035)
    shocks = rng.normal(loc=0.0, scale=0.0028, size=n_bars)
    cycle = 0.0012 * np.sin(np.arange(n_bars) / 36.0)
    log_rets = drift + shocks + cycle
    closes = 2000.0 * np.exp(np.cumsum(log_rets))
    opens = np.concatenate([[2000.0], closes[:-1]])
    intra_range = np.abs(rng.normal(loc=0.0015, scale=0.0008, size=n_bars)) * closes
    highs = np.maximum(opens, closes) + intra_range
    lows = np.minimum(opens, closes) - intra_range
    spreads = rng.integers(low=18, high=34, size=n_bars)
    tick_vol = rng.integers(low=500, high=4000, size=n_bars)

    return pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime(times, utc=True),
            "open": np.round(opens, 2),
            "high": np.round(highs, 2),
            "low": np.round(lows, 2),
            "close": np.round(closes, 2),
            "tick_volume": tick_vol,
            "real_volume": np.zeros(n_bars, dtype=int),
            "spread": spreads,
        }
    )


def run_deterministic_demo(
    data_root: Path,
    *,
    bars: int = 1200,
    seed: int = 42,
) -> dict[str, Any]:
    """Run a complete offline deterministic synthetic research demonstration into `data_root`."""
    storage = ResearchStorage(data_root)
    storage.ensure_structure()

    df = generate_synthetic_demo_ohlcv(n_bars=bars, seed=seed)
    ds_rel = Path("market_data/processed/SYNTHETIC_XAUUSD_H1_demo.parquet")
    ds_path = storage.atomic_write_parquet(df, ds_rel, overwrite=True)
    ds_sha = storage.compute_sha256(ds_path)

    memory = ResearchMemoryStore(storage)
    nim = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=False, allow_external_transmission=False),
        storage=storage,
        rng_seed=seed,
    )
    coord = ResearchCoordinatorAgent(memory=memory, nim_provider=nim)
    report = coord.run_cycle(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        dataset_ref=str(ds_path),
        dataset_id="demo-synthetic-xauusd-h1",
        dataset_sha256=ds_sha,
        experiment_id="demo-exp-001",
        requested_provider="local_deterministic",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "direction_mode": "bidirectional", "allow_short": True},
        initial_equity=10000.0,
        fixed_lots=0.02,
        seed=seed,
        max_rounds=1,
        evaluation_mode="research_60_20_20",
        unlock_final_holdout=False,
        storage=storage,
        save_artifacts=True,
    )

    # Also compute benchmark-relative evaluation on training+validation slice
    n_tv = int(len(df) * 0.80)
    df_tv = df.iloc[:n_tv].reset_index(drop=True)
    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 20, "slow_window": 60, "direction_mode": "bidirectional", "allow_short": True},
        cost_model=CostModel(spread_mode="bar_spread", slippage_points=5.0, commission_per_lot_round_turn=7.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.02),
        random_seed=seed,
    )
    sim_res = DeterministicBacktester().run(df_tv, cfg)
    bench_rel = evaluate_benchmark_relative(
        df=df_tv,
        strategy_result=sim_res,
        base_config=cfg,
        cost_sensitivity=report.get("cost_sensitivity"),
        walk_forward=report.get("walk_forward"),
    )
    overview = build_adaptive_research_overview(storage)

    return {
        "ok": True,
        "mode": "synthetic_deterministic_demonstration",
        "requires_nvidia_api_key": False,
        "requires_mt5": False,
        "broker_orders_prohibited": True,
        "synthetic_dataset_path": str(ds_path),
        "synthetic_dataset_sha256": ds_sha,
        "bars_generated": len(df),
        "cycle_status": report["cycle_status"],
        "protected_holdout_evaluated": bool(report["out_of_sample_evaluation"]["holdout_evaluated"]),
        "backtest_net_profit_usd": report["backtest_summary"]["metrics"]["net_profit"],
        "trade_count": report["backtest_summary"]["metrics"]["trade_count"],
        "benchmark_relative_promotion_passed": bench_rel["promotion_gate_passed"],
        "adaptive_memory_entries": overview["memory_summary"]["total_records"],
        "disclaimer": (
            "Synthetic demonstration data ONLY. Not real market prices and never proof of trading profitability."
        ),
    }
