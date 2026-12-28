"""Validation, anti-overfitting, chronological splitting, and leakage checks."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from backtesting.models import BacktestConfig, CostModel
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.base import StrategyBase
from backtesting.strategies.baselines import create_strategy


def chronological_train_test_split(
    df: pd.DataFrame,
    *,
    train_ratio: float = 0.70,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split time-series strictly chronologically with zero temporal overlap."""
    if not (0.1 <= train_ratio <= 0.9):
        raise ValueError("train_ratio must be in [0.1, 0.9].")
    if len(df) < 10:
        raise ValueError("Chronological split requires at least 10 bars.")

    split_idx = int(len(df) * train_ratio)
    split_idx = max(2, min(split_idx, len(df) - 2))

    train_df = df.iloc[:split_idx].reset_index(drop=True)
    test_df = df.iloc[split_idx:].reset_index(drop=True)

    if pd.Timestamp(train_df["timestamp_utc"].iloc[-1]) >= pd.Timestamp(test_df["timestamp_utc"].iloc[0]):
        raise ValueError("Chronological integrity violated: train period overlaps or follows test period.")

    return train_df, test_df


def chronological_three_way_split(
    df: pd.DataFrame,
    *,
    train_ratio: float = 0.60,
    validation_ratio: float = 0.20,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Split time-series strictly chronologically into training, validation, and protected holdout partitions."""
    if not (0.3 <= train_ratio <= 0.8) or not (0.1 <= validation_ratio <= 0.4):
        raise ValueError("train_ratio must be in [0.3, 0.8] and validation_ratio in [0.1, 0.4].")
    if train_ratio + validation_ratio >= 0.95:
        raise ValueError("train_ratio + validation_ratio must leave at least 5% for protected holdout.")
    if len(df) < 15:
        raise ValueError("Three-way chronological split requires at least 15 bars.")

    train_end = max(3, int(len(df) * train_ratio))
    val_end = max(train_end + 3, int(len(df) * (train_ratio + validation_ratio)))
    val_end = min(val_end, len(df) - 3)

    train_df = df.iloc[:train_end].reset_index(drop=True)
    val_df = df.iloc[train_end:val_end].reset_index(drop=True)
    holdout_df = df.iloc[val_end:].reset_index(drop=True)

    if pd.Timestamp(train_df["timestamp_utc"].iloc[-1]) >= pd.Timestamp(val_df["timestamp_utc"].iloc[0]):
        raise ValueError("Chronological integrity violated between train and validation partitions.")
    if pd.Timestamp(val_df["timestamp_utc"].iloc[-1]) >= pd.Timestamp(holdout_df["timestamp_utc"].iloc[0]):
        raise ValueError("Chronological integrity violated between validation and protected holdout partitions.")

    return train_df, val_df, holdout_df


def walk_forward_splits(
    df: pd.DataFrame,
    *,
    n_folds: int = 3,
    min_train_bars: int = 40,
) -> list[tuple[pd.DataFrame, pd.DataFrame]]:
    """Generate expanding-window chronological walk-forward folds with meaningful initial training window."""
    if n_folds < 2:
        raise ValueError("Walk-forward testing requires at least 2 folds.")
    n = len(df)
    effective_min_train = max(min_train_bars, int(n * 0.35))
    if n < effective_min_train + n_folds * 10:
        effective_min_train = min_train_bars
    if n < effective_min_train + n_folds * 10:
        raise ValueError(f"Dataset too short ({n} bars) for {n_folds} walk-forward folds.")

    remaining = n - effective_min_train
    test_size = remaining // n_folds
    folds: list[tuple[pd.DataFrame, pd.DataFrame]] = []

    for fold_idx in range(n_folds):
        train_end = effective_min_train + fold_idx * test_size
        test_end = min(n, train_end + test_size)
        if test_end - train_end < 5:
            break
        train_df = df.iloc[:train_end].reset_index(drop=True)
        test_df = df.iloc[train_end:test_end].reset_index(drop=True)
        folds.append((train_df, test_df))

    return folds


def check_no_lookahead_leakage(
    strategy: StrategyBase,
    df: pd.DataFrame,
    *,
    probe_fractions: tuple[float, ...] = (0.35, 0.65, 0.85),
) -> dict[str, Any]:
    """Empirically verify a strategy has zero look-ahead leakage.

    Mutates future prices after each probe index k and confirms signals[0:k]
    remain identical to the full unperturbed run.
    """
    full_signals = strategy.generate_signals(df).reset_index(drop=True)
    violations: list[dict[str, Any]] = []

    for frac in probe_fractions:
        cutoff = max(2, min(len(df) - 2, int(len(df) * frac)))
        perturbed = df.copy().reset_index(drop=True)
        # Radically distort future bars [cutoff..N]
        perturbed.loc[cutoff:, ["open", "high", "low", "close"]] = (
            perturbed.loc[cutoff:, ["open", "high", "low", "close"]] * 3.5 + 500.0
        )

        perturbed_signals = strategy.generate_signals(perturbed).reset_index(drop=True)
        diff_mask = full_signals.iloc[:cutoff] != perturbed_signals.iloc[:cutoff]
        diff_count = int(diff_mask.sum())
        if diff_count > 0:
            first_idx = int(np.flatnonzero(diff_mask.to_numpy())[0])
            violations.append(
                {
                    "cutoff_index": cutoff,
                    "mismatched_bars": diff_count,
                    "first_leaking_index": first_idx,
                }
            )

    return {
        "strategy_name": strategy.name,
        "passed": len(violations) == 0,
        "probes_checked": len(probe_fractions),
        "violations": violations,
    }


def run_out_of_sample_evaluation(
    df: pd.DataFrame,
    base_config: BacktestConfig,
    *,
    train_ratio: float = 0.70,
) -> dict[str, Any]:
    """Run clearly labeled in-sample, out-of-sample, and passive benchmark evaluations."""
    train_df, test_df = chronological_train_test_split(df, train_ratio=train_ratio)
    engine = DeterministicBacktester()

    strategy = create_strategy(base_config.strategy_name, base_config.strategy_params)
    leakage = check_no_lookahead_leakage(strategy, df)

    in_sample_cfg = replace(base_config, split_label="in_sample")
    out_of_sample_cfg = replace(base_config, split_label="out_of_sample")
    benchmark_cfg = replace(
        base_config,
        strategy_name="buy_and_hold",
        strategy_params={},
        split_label="out_of_sample_benchmark",
    )

    in_sample_res = engine.run(train_df, in_sample_cfg)
    out_of_sample_res = engine.run(test_df, out_of_sample_cfg)
    benchmark_res = engine.run(test_df, benchmark_cfg)

    return {
        "train_ratio": train_ratio,
        "anti_leakage_check": leakage,
        "in_sample": in_sample_res.to_summary_dict(),
        "out_of_sample": out_of_sample_res.to_summary_dict(),
        "out_of_sample_benchmark": benchmark_res.to_summary_dict(),
        "outperforms_passive_oos": (
            out_of_sample_res.metrics.net_profit > benchmark_res.metrics.net_profit
        ),
        "methodology_note": (
            "In-sample and out-of-sample splits are strictly separated chronologically. "
            "Out-of-sample metrics must never be used to iteratively tune strategy parameters."
        ),
    }


def run_three_way_evaluation(
    df: pd.DataFrame,
    base_config: BacktestConfig,
    *,
    train_ratio: float = 0.60,
    validation_ratio: float = 0.20,
    evaluate_holdout: bool = False,
    evaluation_mode_label: str = "research_60_20_20",
    return_results: bool = False,
) -> dict[str, Any]:
    """Execute strict 60/20/20 chronological protocol enforcing real partition boundaries.

    When evaluate_holdout=False (default during research & parameter selection), the final 20%
    holdout partition is NEVER passed to the simulator or anti-leakage probe.
    """
    train_df, val_df, holdout_df = chronological_three_way_split(
        df, train_ratio=train_ratio, validation_ratio=validation_ratio
    )
    dev_df = pd.concat([train_df, val_df], ignore_index=True)
    engine = DeterministicBacktester()
    strategy = create_strategy(base_config.strategy_name, base_config.strategy_params)

    # Anti-leakage check runs strictly on permitted partitions (never touches holdout unless unlocked!)
    leakage_scope_df = df if evaluate_holdout else dev_df
    leakage = check_no_lookahead_leakage(strategy, leakage_scope_df)

    train_res = engine.run(train_df, replace(base_config, split_label="in_sample_train"))
    val_res = engine.run(val_df, replace(base_config, split_label="validation"))
    val_bench_res = engine.run(
        val_df,
        replace(base_config, strategy_name="buy_and_hold", strategy_params={}, split_label="validation_benchmark"),
    )

    holdout_summary: dict[str, Any] | None = None
    holdout_bench_summary: dict[str, Any] | None = None
    if evaluate_holdout:
        holdout_res = engine.run(holdout_df, replace(base_config, split_label="protected_holdout"))
        holdout_bench_res = engine.run(
            holdout_df,
            replace(
                base_config,
                strategy_name="buy_and_hold",
                strategy_params={},
                split_label="protected_holdout_benchmark",
            ),
        )
        holdout_summary = holdout_res.to_summary_dict()
        holdout_bench_summary = holdout_bench_res.to_summary_dict()

    # Keep 'out_of_sample' & 'out_of_sample_benchmark' keys aligned to the active evaluation partition
    # (validation when holdout is locked; protected_holdout only when explicitly unlocked).
    active_eval = holdout_summary if holdout_summary is not None else val_res.to_summary_dict()
    active_bench = holdout_bench_summary if holdout_bench_summary is not None else val_bench_res.to_summary_dict()

    payload: dict[str, Any] = {
        "evaluation_mode": evaluation_mode_label,
        "train_ratio": train_ratio,
        "validation_ratio": validation_ratio,
        "holdout_ratio": round(1.0 - train_ratio - validation_ratio, 4),
        "holdout_evaluated": bool(evaluate_holdout),
        "active_oos_partition": "protected_holdout" if evaluate_holdout else "validation",
        "anti_leakage_check": leakage,
        "in_sample": train_res.to_summary_dict(),
        "validation": val_res.to_summary_dict(),
        "validation_benchmark": val_bench_res.to_summary_dict(),
        "protected_holdout": holdout_summary,
        "protected_holdout_benchmark": holdout_bench_summary,
        "out_of_sample": active_eval,
        "out_of_sample_benchmark": active_bench,
        "outperforms_passive_oos": (
            float(active_eval["metrics"]["net_profit"]) > float(active_bench["metrics"]["net_profit"])
        ),
        "methodology_note": (
            f"Strict {evaluation_mode_label} chronological split enforced: hypothesis development reads ONLY the 60% training "
            "partition; validation runs on the 20% middle partition; the final 20% holdout remains locked "
            "unless explicitly unlocked."
        ),
    }
    if return_results:
        payload["_results"] = {
            "train_res": train_res,
            "val_res": val_res,
            "val_bench_res": val_bench_res,
            "train_df": train_df,
            "val_df": val_df,
        }
    return payload


def run_cost_sensitivity(
    df: pd.DataFrame,
    base_config: BacktestConfig,
    *,
    multipliers: tuple[float, ...] = (0.5, 1.0, 1.5, 2.0),
) -> list[dict[str, Any]]:
    """Measure strategy robustness across scaled transaction costs."""
    engine = DeterministicBacktester()
    rows: list[dict[str, Any]] = []

    for mult in multipliers:
        scaled_cost = CostModel(
            spread_mode=base_config.cost_model.spread_mode,
            fixed_spread_points=base_config.cost_model.fixed_spread_points,
            slippage_points=base_config.cost_model.slippage_points,
            commission_per_lot_round_turn=base_config.cost_model.commission_per_lot_round_turn * mult,
            spread_multiplier=base_config.cost_model.spread_multiplier * mult,
            slippage_multiplier=base_config.cost_model.slippage_multiplier * mult,
        )
        cfg = replace(base_config, cost_model=scaled_cost, split_label=f"cost_sensitivity_{mult}x")
        res = engine.run(df, cfg)
        # ATR stops move with entry fills. Reconcile each rerun independently.
        gross = sum(t.gross_pnl_usd for t in res.trades)
        costs = sum(t.spread_cost_usd + t.slippage_cost_usd + t.commission_usd for t in res.trades)
        net = sum(t.net_pnl_usd for t in res.trades)
        tolerance = 0.01 + len(res.trades) * 0.00025
        if max(abs(gross - costs - net), abs(net - res.metrics.net_profit)) > tolerance:
            raise ArithmeticError("Trade fills and cost sensitivity totals disagree")
        rows.append(
            {
                "gross_bid_reference_usd": round(gross, 4),
                "fill_net_usd": round(net, 4),
                "stop_exits": sum(t.exit_reason == "stop_loss" for t in res.trades),
                "cost_multiplier": mult,
                "net_profit": res.metrics.net_profit,
                "total_return_pct": res.metrics.total_return_pct,
                "max_drawdown_pct": res.metrics.max_drawdown_pct,
                "profit_factor": res.metrics.profit_factor,
                "trade_count": res.metrics.trade_count,
                "total_costs_usd": round(
                    res.metrics.total_commission_usd
                    + res.metrics.total_spread_cost_usd
                    + res.metrics.total_slippage_cost_usd,
                    4,
                ),
            }
        )

    return rows


def run_walk_forward_validation(
    df: pd.DataFrame,
    base_config: BacktestConfig,
    *,
    n_folds: int = 3,
) -> dict[str, Any]:
    """Evaluate a fixed strategy configuration across multiple expanding-window OOS folds."""
    folds = walk_forward_splits(df, n_folds=n_folds)
    engine = DeterministicBacktester()
    fold_reports: list[dict[str, Any]] = []

    for idx, (train_df, test_df) in enumerate(folds, start=1):
        train_res = engine.run(train_df, replace(base_config, split_label=f"wf_fold_{idx}_in_sample"))
        test_res = engine.run(test_df, replace(base_config, split_label=f"wf_fold_{idx}_out_of_sample"))
        fold_reports.append(
            {
                "fold": idx,
                "train_bars": len(train_df),
                "test_bars": len(test_df),
                "in_sample_net_profit": train_res.metrics.net_profit,
                "out_of_sample_net_profit": test_res.metrics.net_profit,
                "out_of_sample_max_drawdown_pct": test_res.metrics.max_drawdown_pct,
                "out_of_sample_trade_count": test_res.metrics.trade_count,
                "out_of_sample_win_rate_pct": test_res.metrics.win_rate_pct,
                "out_of_sample_profit_factor": test_res.metrics.profit_factor,
            }
        )

    oos_profits = [f["out_of_sample_net_profit"] for f in fold_reports]
    return {
        "n_folds": len(fold_reports),
        "folds": fold_reports,
        "positive_oos_folds": sum(1 for p in oos_profits if p > 0),
        "mean_oos_net_profit": round(sum(oos_profits) / len(oos_profits), 4) if oos_profits else None,
    }


def run_parameter_sensitivity_in_sample(
    train_df: pd.DataFrame,
    base_config: BacktestConfig,
    param_grid: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Run parameter sensitivity strictly on in-sample data and record ALL outcomes (no cherry-picking)."""
    engine = DeterministicBacktester()
    records: list[dict[str, Any]] = []

    for params in param_grid:
        cfg = replace(base_config, strategy_params=params, split_label="in_sample_sensitivity")
        res = engine.run(train_df, cfg)
        records.append(
            {
                "params": dict(params),
                "net_profit": res.metrics.net_profit,
                "max_drawdown_pct": res.metrics.max_drawdown_pct,
                "trade_count": res.metrics.trade_count,
                "win_rate_pct": res.metrics.win_rate_pct,
                "profit_factor": res.metrics.profit_factor,
                "sharpe_ratio": res.metrics.sharpe_ratio,
            }
        )

    return records
