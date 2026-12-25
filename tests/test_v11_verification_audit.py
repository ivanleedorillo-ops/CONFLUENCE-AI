"""V1.1 independent mathematical verification tests for backtesting, Sortino, SL cooldown, and gap classification."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backtesting.metrics import compute_performance_metrics
from backtesting.models import BacktestConfig, CostModel, EquityPoint, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.base import StrategyBase
from backtesting.validation import walk_forward_splits
from engine.data.validation import validate_ohlcv


def test_sortino_uses_standard_full_sample_downside_semideviation() -> None:
    # 20 bars: 18 bars gain +1.0% each, 2 bars lose exactly -1.0% each.
    # Naive std(rets[rets < 0]) would be 0.0 (returning None!); true semi-deviation is finite and exact.
    equities = [10000.0]
    for i in range(1, 21):
        r = -0.01 if i in (5, 15) else 0.01
        equities.append(equities[-1] * (1.0 + r))

    curve = [
        EquityPoint(
            timestamp_utc=f"2026-10-01T{i:02d}:00:00+00:00",
            balance=e,
            equity=e,
            unrealized_pnl=0.0,
            drawdown_pct=0.0,
            position_direction="long",
            position_lots=0.1,
            bar_close=2600.0,
        )
        for i, e in enumerate(equities)
    ]

    metrics = compute_performance_metrics(
        initial_equity=10000.0,
        trades=[],
        equity_curve=curve,
        timeframe="H1",
    )
    assert metrics.sortino_ratio is not None
    # Analytical check: mean = (18*0.01 - 2*0.01)/20 = 0.008; down_dev = sqrt((2 * 0.01^2)/20) = sqrt(1e-5)
    expected_down_dev = np.sqrt((2.0 * (0.01**2)) / 20.0)
    expected_ann = np.sqrt(252.0 * 24.0)
    expected_sortino = round((0.008 / expected_down_dev) * expected_ann, 4)
    assert abs(metrics.sortino_ratio - expected_sortino) < 1e-3


def test_daily_rollover_maintenance_gaps_separated_from_unexpected_gaps() -> None:
    # Build XAUUSD H1 timestamps with one normal daily rollover (22:00 -> 01:00 UTC) and one midday outage (10:00 -> 14:00 UTC)
    timestamps = pd.to_datetime(
        [
            "2026-10-05 21:00:00+00:00",
            "2026-10-05 22:00:00+00:00",
            "2026-10-06 01:00:00+00:00",  # daily CME/broker maintenance rollover (3h across 22:00->01:00)
            "2026-10-06 02:00:00+00:00",
            "2026-10-06 06:00:00+00:00",  # unexpected 4h midday gap (3 missing bars)
        ],
        utc=True,
    )
    n = len(timestamps)
    df = pd.DataFrame(
        {
            "timestamp_utc": timestamps,
            "open": [3900.0] * n,
            "high": [3905.0] * n,
            "low": [3895.0] * n,
            "close": [3902.0] * n,
            "tick_volume": [100] * n,
            "real_volume": [0] * n,
            "spread": [0, 15, 25, 18, 20],
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )

    processed, report = validate_ohlcv(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        now_utc=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    assert report.is_valid is True
    assert report.daily_rollover_gap_count == 1
    assert report.unexpected_gap_count == 1
    assert report.estimated_missing_bars_non_weekend == 3
    assert report.zero_spread_bar_count == 1
    assert report.max_spread_points == 25
    assert len(processed) == n  # Zero silent fabrication


class _ConstantLongThenFlipStrategy(StrategyBase):
    name = "const_long_then_flip"
    version = "1.0.0"

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        s = pd.Series(1, index=df.index, dtype="int8")
        # Stay +1 through bars 0..5, then go flat at bar 6, then +1 again at bar 7
        s.iloc[6] = 0
        return s


def test_stop_loss_blocks_immediate_same_direction_reentry_until_signal_resets() -> None:
    # Bar 0..17 warm up ATR(~10). We force stop_loss_atr_mult=1.0 -> SL ~10 USD below entry.
    n = 25
    ts = pd.date_range("2026-10-05 00:00:00", periods=n, freq="1h", tz="UTC")
    opens = np.full(n, 3900.0)
    highs = np.full(n, 3905.0)
    lows = np.full(n, 3895.0)
    closes = np.full(n, 3900.0)

    # Bar 18 enters long at open 3900; Bar 19 drops sharply to 3850 -> hits stop_loss!
    # Signal remains +1 at bars 19, 20, 21, 22, 23; should NOT re-enter long after SL!
    lows[19] = 3850.0
    closes[19] = 3890.0

    class _LateLong(StrategyBase):
        name = "late_long"
        version = "1.0.0"

        def generate_signals(self, df: pd.DataFrame) -> pd.Series:
            s = pd.Series(0, index=df.index, dtype="int8")
            s.iloc[17:] = 1  # enters on bar 18 open, remains +1 forever
            return s

    df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "tick_volume": np.full(n, 200, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 15, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )

    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="late_long",
        cost_model=CostModel(spread_mode="fixed_points", fixed_spread_points=15.0, slippage_points=2.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10, stop_loss_atr_mult=1.0),
    )

    res = DeterministicBacktester().run(df, cfg, strategy=_LateLong())
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "stop_loss"
    assert res.metrics.peak_leverage_ratio > 3.5  # 0.10 lot XAUUSD @ $3900 = $39k / $10k = 3.9x
    assert all(pt.bar_close is not None for pt in res.equity_curve)


def test_long_and_short_trade_accounting_identity_holds_exactly() -> None:
    prices = [3900.0, 3910.0, 3930.0, 3920.0, 3890.0, 3880.0, 3905.0, 3915.0]
    n = len(prices)
    df = pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-10-05", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": [p + 4.0 for p in prices],
            "low": [p - 4.0 for p in prices],
            "close": prices,
            "tick_volume": [200] * n,
            "real_volume": [0] * n,
            "spread": [20] * n,
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )

    class _LongThenShort(StrategyBase):
        name = "long_then_short"
        version = "1.0.0"

        def generate_signals(self, df: pd.DataFrame) -> pd.Series:
            return pd.Series([1, 1, -1, -1, -1, 0, 0, 0], index=df.index, dtype="int8")

    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="long_then_short",
        cost_model=CostModel(spread_mode="bar_spread", slippage_points=5.0, commission_per_lot_round_turn=7.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10),
    )
    res = DeterministicBacktester().run(df, cfg, strategy=_LongThenShort())
    assert len(res.trades) == 2
    assert {t.direction for t in res.trades} == {"long", "short"}
    for t in res.trades:
        reconciled = round(t.gross_pnl_usd - t.spread_cost_usd - t.slippage_cost_usd - t.commission_usd, 4)
        assert abs(reconciled - t.net_pnl_usd) <= 1e-3
    assert abs(sum(t.net_pnl_usd for t in res.trades) - res.metrics.net_profit) <= 1e-3


def test_walk_forward_fold_one_has_meaningful_proportional_train_window() -> None:
    n = 600
    df = pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-09-01", periods=n, freq="1h", tz="UTC"),
            "close": np.linspace(1.10, 1.12, n),
        }
    )
    folds = walk_forward_splits(df, n_folds=3)
    assert len(folds) == 3
    assert len(folds[0][0]) >= int(n * 0.35)


def test_intrabar_sl_and_tp_ambiguity_always_resolves_conservatively_to_stop_loss() -> None:
    """When a single candle's [low, high] touches BOTH stop-loss and take-profit, SL must win conservatively."""
    n = 24
    ts = pd.date_range("2026-10-05 00:00:00", periods=n, freq="1h", tz="UTC")
    opens = np.full(n, 3900.0)
    highs = np.full(n, 3905.0)
    lows = np.full(n, 3895.0)
    closes = np.full(n, 3900.0)

    # Wide volatile bar 19 hits BOTH far below SL AND far above TP
    highs[19] = 4020.0
    lows[19] = 3780.0

    class _DirectionStrat(StrategyBase):
        name = "dir_test"
        version = "1.0.0"

        def generate_signals(self, df: pd.DataFrame) -> pd.Series:
            s = pd.Series(0, index=df.index, dtype="int8")
            s.iloc[17:] = int(self.params["dir"])
            return s

    df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "tick_volume": np.full(n, 200, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 15, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )

    for direction in (1, -1):
        cfg = BacktestConfig(
            symbol="XAUUSD",
            timeframe="H1",
            strategy_name="dir_test",
            cost_model=CostModel(spread_mode="fixed_points", fixed_spread_points=15.0, slippage_points=2.0),
            risk_config=RiskConfig(
                initial_equity=10000.0,
                fixed_lots=0.10,
                stop_loss_atr_mult=1.0,
                take_profit_atr_mult=1.0,
            ),
        )
        res = DeterministicBacktester().run(df, cfg, strategy=_DirectionStrat({"dir": direction}))
        assert len(res.trades) == 1
        assert res.trades[0].exit_reason == "stop_loss"
        assert res.trades[0].net_pnl_usd < 0

