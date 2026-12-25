"""Tests for deterministic backtesting, contract specs, costs, risk controls, and metrics."""

from __future__ import annotations

import numpy as np
import pandas as pd

from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.base import StrategyBase
from engine.config import get_instrument_spec


def _make_ohlcv(prices: list[float], symbol: str = "XAUUSD", timeframe: str = "H1", spread: int = 20) -> pd.DataFrame:
    n = len(prices)
    ts = pd.date_range("2026-10-01 00:00:00", periods=n, freq="1h", tz="UTC")
    arr = np.array(prices, dtype=np.float64)
    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": arr,
            "high": arr + 1.0,
            "low": arr - 1.0,
            "close": arr,
            "tick_volume": np.full(n, 200, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, spread, dtype=np.int64),
            "symbol": [symbol] * n,
            "timeframe": [timeframe] * n,
        }
    )


class _ZeroSignalStrategy(StrategyBase):
    name = "always_flat"
    version = "1.0.0"

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return pd.Series(0, index=df.index, dtype="int8")


class _OneShotLongStrategy(StrategyBase):
    name = "one_shot_long"
    version = "1.0.0"

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        s = pd.Series(0, index=df.index, dtype="int8")
        s.iloc[0] = 1
        s.iloc[1] = 1
        s.iloc[2] = 0
        return s


def test_backtest_is_strictly_deterministic_across_repeated_runs() -> None:
    rng = np.random.default_rng(123)
    prices = list(2600.0 + np.cumsum(rng.normal(0.1, 4.0, size=180)))
    df = _make_ohlcv(prices, symbol="XAUUSD", timeframe="H1", spread=25)

    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="ma_crossover",
        strategy_params={"fast_window": 5, "slow_window": 15, "allow_short": True},
        cost_model=CostModel(spread_mode="bar_spread", slippage_points=5.0, commission_per_lot_round_turn=7.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10),
        random_seed=42,
    )

    sim = DeterministicBacktester()
    r1 = sim.run(df, cfg)
    r2 = sim.run(df, cfg)

    assert r1.metrics == r2.metrics
    assert [t.to_dict() for t in r1.trades] == [t.to_dict() for t in r2.trades]
    assert [e.to_dict() for e in r1.equity_curve] == [e.to_dict() for e in r2.equity_curve]
    assert round(r1.metrics.final_equity - r1.metrics.initial_equity, 4) == r1.metrics.net_profit


def test_exact_pnl_and_distinct_contract_specs_xauusd_vs_eurusd() -> None:
    xau_spec = get_instrument_spec("XAUUSD")
    eur_spec = get_instrument_spec("EURUSD")
    assert xau_spec.contract_size == 100.0
    assert eur_spec.contract_size == 100000.0
    assert xau_spec.point != eur_spec.point

    # XAUUSD: signal long at bar 0 -> enters at bar 1 open (2600.0)
    # spread=20 pts -> 0.20 USD, slippage=5 pts -> 0.05 USD
    # entry ASK = 2600.0 + 0.20 + 0.05 = 2600.25
    # signal flat at bar 2 -> exits at bar 3 open (2610.0)
    # exit BID = 2610.0 - 0.05 = 2609.95
    # price delta = 9.70; 0.10 lot * 100 oz = 10 oz => $97.00 - $0.70 commission = $96.30
    df_xau = _make_ohlcv([2595.0, 2600.0, 2605.0, 2610.0, 2612.0], symbol="XAUUSD", spread=20)
    cfg_xau = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="one_shot_long",
        cost_model=CostModel(spread_mode="fixed_points", fixed_spread_points=20.0, slippage_points=5.0, commission_per_lot_round_turn=7.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10),
    )
    res_xau = DeterministicBacktester().run(df_xau, cfg_xau, strategy=_OneShotLongStrategy())
    assert len(res_xau.trades) == 1
    trade_xau = res_xau.trades[0]
    assert trade_xau.entry_price == 2600.25
    assert trade_xau.exit_price == 2609.95
    assert trade_xau.net_pnl_usd == 96.3
    assert res_xau.metrics.final_equity == 10096.3
    # Verify next-bar execution (entry strictly after signal bar)
    assert trade_xau.entry_time_utc > trade_xau.signal_time_utc

    # EURUSD: signal long at bar 0 -> enters at bar 1 open (1.10000), exits bar 3 open (1.11000)
    # spread=10 pts (0.00010), slippage=2 pts (0.00002)
    # entry ASK = 1.10012, exit BID = 1.10998, delta = 0.00986
    # 0.10 lot * 100,000 = 10,000 EUR => $98.60 - $0.70 commission = $97.90
    df_eur = _make_ohlcv([1.0990, 1.1000, 1.1050, 1.1100, 1.1110], symbol="EURUSD", spread=10)
    df_eur["high"] = df_eur["open"] + 0.0005
    df_eur["low"] = df_eur["open"] - 0.0005
    cfg_eur = BacktestConfig(
        symbol="EURUSD",
        timeframe="H1",
        strategy_name="one_shot_long",
        cost_model=CostModel(spread_mode="fixed_points", fixed_spread_points=10.0, slippage_points=2.0, commission_per_lot_round_turn=7.0),
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10),
    )
    res_eur = DeterministicBacktester().run(df_eur, cfg_eur, strategy=_OneShotLongStrategy())
    assert len(res_eur.trades) == 1
    assert res_eur.trades[0].net_pnl_usd == 97.9
    assert res_eur.metrics.final_equity == 10097.9
    # All-winner run must leave profit_factor as None (no division by zero fabrication)
    assert res_eur.metrics.profit_factor is None


def test_zero_trades_leaves_uncomputable_metrics_as_none() -> None:
    df = _make_ohlcv([2600.0, 2602.0, 2604.0, 2601.0, 2605.0], symbol="XAUUSD")
    cfg = BacktestConfig(symbol="XAUUSD", timeframe="H1", strategy_name="always_flat")
    res = DeterministicBacktester().run(df, cfg, strategy=_ZeroSignalStrategy())

    assert res.metrics.trade_count == 0
    assert res.metrics.net_profit == 0.0
    assert res.metrics.win_rate_pct is None
    assert res.metrics.profit_factor is None
    assert res.metrics.expectancy_usd is None
    assert res.metrics.avg_win_usd is None
    assert res.metrics.avg_loss_usd is None
    assert res.metrics.sharpe_ratio is None


def test_max_drawdown_risk_halt_stops_new_entries() -> None:
    # Sharp drop while long triggers 5% drawdown circuit breaker
    prices = [2600.0, 2600.0, 2500.0, 2400.0, 2450.0, 2500.0]
    df = _make_ohlcv(prices, symbol="XAUUSD", spread=10)
    cfg = BacktestConfig(
        symbol="XAUUSD",
        timeframe="H1",
        strategy_name="buy_and_hold",
        risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.50, max_drawdown_halt_pct=5.0),
    )
    res = DeterministicBacktester().run(df, cfg)
    assert res.risk_halted is True
    assert any(t.exit_reason == "risk_halt" for t in res.trades)
