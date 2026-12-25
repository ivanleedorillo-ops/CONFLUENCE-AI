"""Honest, reproducible performance metric calculations (never fabricates uncomputable metrics)."""

from __future__ import annotations

import math

import numpy as np

from backtesting.models import EquityPoint, PerformanceMetrics, TradeRecord
from engine.config import TIMEFRAME_SECONDS


def _bars_per_year(timeframe: str) -> float:
    tf = timeframe.upper().strip()
    sec = TIMEFRAME_SECONDS.get(tf, 3600)
    # Approximate active trading hours/year for 24x5 FX & Spot Gold (~252 trading days * 24h)
    trading_seconds_per_year = 252.0 * 24.0 * 3600.0
    return trading_seconds_per_year / float(sec)


def compute_performance_metrics(
    *,
    initial_equity: float,
    trades: list[TradeRecord],
    equity_curve: list[EquityPoint],
    timeframe: str,
    peak_notional_usd: float = 0.0,
) -> PerformanceMetrics:
    """Compute portfolio & trade metrics strictly from simulated records.

    Uncomputable metrics (e.g., profit_factor with 0 losing trades, win_rate with 0 trades,
    Sharpe/Sortino with zero return volatility) are returned as None rather than fabricated.
    """
    final_equity = equity_curve[-1].equity if equity_curve else initial_equity
    net_profit = round(final_equity - initial_equity, 4)
    total_return_pct = round((net_profit / initial_equity) * 100.0, 4) if initial_equity > 0 else 0.0

    trade_count = len(trades)
    wins = [t.net_pnl_usd for t in trades if t.net_pnl_usd > 0.0]
    losses = [t.net_pnl_usd for t in trades if t.net_pnl_usd < 0.0]
    flats = [t.net_pnl_usd for t in trades if t.net_pnl_usd == 0.0]

    win_rate_pct = round((len(wins) / trade_count) * 100.0, 4) if trade_count > 0 else None
    expectancy_usd = round(sum(t.net_pnl_usd for t in trades) / trade_count, 4) if trade_count > 0 else None
    avg_win_usd = round(sum(wins) / len(wins), 4) if wins else None
    avg_loss_usd = round(sum(losses) / len(losses), 4) if losses else None

    gross_profit = sum(wins)
    gross_loss_abs = abs(sum(losses))
    profit_factor: float | None
    if trade_count == 0 or gross_loss_abs == 0.0:
        profit_factor = None
    else:
        profit_factor = round(gross_profit / gross_loss_abs, 6)

    # Max drawdown from equity curve
    peak = initial_equity
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    exposed_bars = 0
    for pt in equity_curve:
        if pt.equity > peak:
            peak = pt.equity
        dd_usd = max(0.0, peak - pt.equity)
        dd_pct = (dd_usd / peak) * 100.0 if peak > 0 else 0.0
        if dd_usd > max_dd_usd:
            max_dd_usd = dd_usd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
        if pt.position_direction != "flat":
            exposed_bars += 1

    bars_processed = len(equity_curve)
    exposure_pct = round((exposed_bars / bars_processed) * 100.0, 4) if bars_processed > 0 else 0.0

    # Bar-to-bar equity returns for Sharpe & Sortino (risk-free = 0 for research baseline)
    sharpe_ratio: float | None = None
    sortino_ratio: float | None = None
    if bars_processed >= 3:
        equities = np.array([pt.equity for pt in equity_curve], dtype=np.float64)
        prev = equities[:-1]
        valid = prev > 0
        if np.all(valid):
            rets = np.diff(equities) / prev
            mean_ret = float(np.mean(rets))
            std_ret = float(np.std(rets, ddof=1))
            ann = math.sqrt(_bars_per_year(timeframe))
            if std_ret > 1e-12:
                sharpe_ratio = round((mean_ret / std_ret) * ann, 4)
            # Standard Sortino downside semi-deviation across ALL periods (MAR = 0)
            downside_diff = np.minimum(rets, 0.0)
            downside_dev = float(np.sqrt(np.mean(downside_diff * downside_diff)))
            if downside_dev > 1e-12:
                sortino_ratio = round((mean_ret / downside_dev) * ann, 4)

    total_commission = round(sum(t.commission_usd for t in trades), 4)
    total_spread = round(sum(t.spread_cost_usd for t in trades), 4)
    total_slippage = round(sum(t.slippage_cost_usd for t in trades), 4)

    return PerformanceMetrics(
        initial_equity=round(initial_equity, 4),
        final_equity=round(final_equity, 4),
        net_profit=net_profit,
        total_return_pct=total_return_pct,
        trade_count=trade_count,
        winning_trades=len(wins),
        losing_trades=len(losses),
        flat_trades=len(flats),
        win_rate_pct=win_rate_pct,
        profit_factor=profit_factor,
        max_drawdown_pct=round(max_dd_pct, 4),
        max_drawdown_usd=round(max_dd_usd, 4),
        expectancy_usd=expectancy_usd,
        avg_win_usd=avg_win_usd,
        avg_loss_usd=avg_loss_usd,
        sharpe_ratio=sharpe_ratio,
        sortino_ratio=sortino_ratio,
        total_commission_usd=total_commission,
        total_spread_cost_usd=total_spread,
        total_slippage_cost_usd=total_slippage,
        exposure_pct=exposure_pct,
        bars_processed=bars_processed,
        peak_notional_usd=round(peak_notional_usd, 2),
        peak_leverage_ratio=round(peak_notional_usd / initial_equity, 4) if initial_equity > 0 else 0.0,
    )
