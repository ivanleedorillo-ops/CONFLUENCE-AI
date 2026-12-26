"""Deterministic historical market backtesting simulator (no look-ahead bias).

Execution Model: next_bar_open (MT5 BID-price candle convention)
  - Signals are computed strictly from closed bars [0..i].
  - Any position change triggered by signal[i] executes at bar[i+1].open.
  - Because MT5 OHLCV candles represent BID prices:
      * Long entry / Short exit executes at ASK = open + spread_price + slippage_price
      * Long exit / Short entry executes at BID = open - slippage_price
  - Conservative intrabar SL/TP checking: if both SL and TP fall inside bar [low, high],
    stop-loss is assumed hit first (never optimistic fill ordering).
  - Instrument contract sizes & point values are loaded distinctly per symbol
    (XAUUSD != EURUSD).
"""

from __future__ import annotations

import math
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from backtesting import ENGINE_VERSION
from backtesting.metrics import compute_performance_metrics
from backtesting.models import BacktestConfig, BacktestResult, EquityPoint, TradeRecord
from backtesting.strategies.base import StrategyBase
from backtesting.strategies.baselines import create_strategy
from engine.config import InstrumentSpec, get_instrument_spec
from engine.features.technical import atr as compute_atr
from engine.storage import ResearchStorage


class DeterministicBacktester:
    """Reproducible bar-by-bar simulation engine for validated OHLCV datasets."""

    def __init__(self, instrument_spec: InstrumentSpec | None = None) -> None:
        self._explicit_spec = instrument_spec

    def _effective_spread_points(
        self,
        bar_spread: float,
        config: BacktestConfig,
        spec: InstrumentSpec,
    ) -> float:
        cm = config.cost_model
        if cm.spread_mode == "fixed_points":
            base = float(cm.fixed_spread_points or 0.0)
        else:
            base = float(bar_spread) if (np.isfinite(bar_spread) and bar_spread > 0) else spec.default_spread_points
        return base * cm.spread_multiplier

    @staticmethod
    def _round_lots(raw_lots: float, spec: InstrumentSpec, max_lots: float) -> float:
        clamped = min(max(raw_lots, 0.0), min(spec.max_lot, max_lots))
        steps = math.floor((clamped + 1e-12) / spec.lot_step)
        rounded = round(steps * spec.lot_step, 8)
        if rounded < spec.min_lot:
            return 0.0
        return rounded

    def _compute_position_lots(
        self,
        *,
        equity: float,
        bar_atr: float,
        config: BacktestConfig,
        spec: InstrumentSpec,
    ) -> float:
        rc = config.risk_config
        if rc.sizing_mode == "fixed_lots":
            return self._round_lots(rc.fixed_lots, spec, rc.max_position_lots)

        # risk_fraction sizing using stop distance = stop_loss_atr_mult * ATR (fallback 1.0 * ATR)
        if not np.isfinite(bar_atr) or bar_atr <= 0:
            return self._round_lots(spec.min_lot, spec, rc.max_position_lots)
        stop_mult = rc.stop_loss_atr_mult if rc.stop_loss_atr_mult is not None else 1.5
        stop_distance_price = bar_atr * stop_mult
        risk_per_lot_usd = abs(spec.price_delta_to_usd(stop_distance_price, 1.0))
        if risk_per_lot_usd <= 0:
            return 0.0
        risk_budget_usd = equity * (rc.max_risk_per_trade_pct / 100.0)
        return self._round_lots(risk_budget_usd / risk_per_lot_usd, spec, rc.max_position_lots)

    def run(
        self,
        df: pd.DataFrame,
        config: BacktestConfig,
        strategy: StrategyBase | None = None,
        *,
        deadline_check: Callable[[], None] | None = None,
    ) -> BacktestResult:
        if deadline_check is not None:
            deadline_check()
        config.validate()
        if df is None or len(df) < 2:
            raise ValueError("Backtest requires at least 2 validated OHLCV bars.")

        spec = self._explicit_spec or get_instrument_spec(config.symbol)
        strat = strategy or create_strategy(config.strategy_name, config.strategy_params)

        # Explicit deterministic RNG reserved for any future stochastic extensions.
        _rng = np.random.default_rng(config.random_seed)

        work = df.reset_index(drop=True)
        signals = strat.generate_signals(work).to_numpy(dtype=np.int8)
        if len(signals) != len(work):
            raise ValueError("Strategy signal length must match dataset bar count.")

        atr_series = compute_atr(work, config.risk_config.atr_period).to_numpy(dtype=np.float64)

        timestamps = [pd.Timestamp(t).tz_convert("UTC").isoformat() for t in work["timestamp_utc"]]
        opens = work["open"].to_numpy(dtype=np.float64)
        highs = work["high"].to_numpy(dtype=np.float64)
        lows = work["low"].to_numpy(dtype=np.float64)
        closes = work["close"].to_numpy(dtype=np.float64)
        spreads = work["spread"].to_numpy(dtype=np.float64) if "spread" in work.columns else np.zeros(len(work))

        balance = float(config.risk_config.initial_equity)
        peak_equity = balance
        peak_notional_usd = 0.0
        risk_halted = False
        stopped_out_direction: int | None = None

        pos_dir: int = 0  # +1 long, -1 short, 0 flat
        pos_lots: float = 0.0
        entry_price: float = 0.0
        entry_mid_ref: float = 0.0
        entry_spread_usd: float = 0.0
        entry_slippage_usd: float = 0.0
        entry_commission_usd: float = 0.0
        entry_bar_idx: int = -1
        entry_time_utc: str = ""
        signal_time_utc: str = ""
        stop_loss: float | None = None
        take_profit: float | None = None

        pending_target: int | None = None
        pending_signal_time: str = ""
        pending_atr: float = np.nan

        trades: list[TradeRecord] = []
        equity_curve: list[EquityPoint] = []
        trade_seq = 0

        slippage_price = config.cost_model.slippage_points * spec.point * config.cost_model.slippage_multiplier

        def close_position(
            bar_idx: int,
            raw_bid_exit: float,
            bar_spread_price: float,
            reason: str,
        ) -> None:
            nonlocal balance, pos_dir, pos_lots, trade_seq, stop_loss, take_profit
            if pos_dir == 0 or pos_lots <= 0.0:
                return

            exit_commission = 0.5 * config.cost_model.commission_per_lot_round_turn * pos_lots
            exit_slippage_usd = abs(spec.price_delta_to_usd(slippage_price, pos_lots))

            if pos_dir == 1:
                # Long closes by selling at BID - slippage
                fill_exit = raw_bid_exit - slippage_price
                price_delta = fill_exit - entry_price
                exit_spread_usd = 0.0
                direction_str = "long"
            else:
                # Short closes by buying at ASK = BID + spread + slippage
                fill_exit = raw_bid_exit + bar_spread_price + slippage_price
                price_delta = entry_price - fill_exit
                exit_spread_usd = abs(spec.price_delta_to_usd(bar_spread_price, pos_lots))
                direction_str = "short"

            # Gross PnL excludes commission (includes actual fill prices vs entry/exit spread)
            raw_bid_delta = (raw_bid_exit - entry_mid_ref) if pos_dir == 1 else (entry_mid_ref - raw_bid_exit)
            gross_pnl = spec.price_delta_to_usd(raw_bid_delta, pos_lots)

            total_commission = entry_commission_usd + exit_commission
            net_pnl = spec.price_delta_to_usd(price_delta, pos_lots) - total_commission

            balance += net_pnl
            trade_seq += 1
            trades.append(
                TradeRecord(
                    trade_id=trade_seq,
                    symbol=spec.symbol,
                    direction=direction_str,
                    lots=round(pos_lots, 4),
                    signal_time_utc=signal_time_utc,
                    entry_time_utc=entry_time_utc,
                    exit_time_utc=timestamps[bar_idx],
                    entry_price=round(entry_price, spec.digits + 2),
                    exit_price=round(fill_exit, spec.digits + 2),
                    spread_cost_usd=round(entry_spread_usd + exit_spread_usd, 4),
                    slippage_cost_usd=round(entry_slippage_usd + exit_slippage_usd, 4),
                    commission_usd=round(total_commission, 4),
                    gross_pnl_usd=round(gross_pnl, 4),
                    net_pnl_usd=round(net_pnl, 4),
                    exit_reason=reason,
                    bars_held=max(0, bar_idx - entry_bar_idx),
                )
            )
            pos_dir = 0
            pos_lots = 0.0
            stop_loss = None
            take_profit = None

        def open_position(
            bar_idx: int,
            direction: int,
            bar_open_bid: float,
            bar_spread_price: float,
            sig_ts: str,
            ref_atr: float,
        ) -> None:
            nonlocal pos_dir, pos_lots, entry_price, entry_mid_ref, entry_spread_usd
            nonlocal entry_slippage_usd, entry_commission_usd, entry_bar_idx, entry_time_utc
            nonlocal signal_time_utc, stop_loss, take_profit

            if direction == 0 or risk_halted or balance <= 0:
                return

            lots = self._compute_position_lots(
                equity=balance,
                bar_atr=ref_atr,
                config=config,
                spec=spec,
            )
            if lots <= 0.0:
                return

            pos_dir = direction
            pos_lots = lots
            entry_mid_ref = bar_open_bid
            entry_bar_idx = bar_idx
            entry_time_utc = timestamps[bar_idx]
            signal_time_utc = sig_ts
            entry_commission_usd = 0.5 * config.cost_model.commission_per_lot_round_turn * lots
            entry_slippage_usd = abs(spec.price_delta_to_usd(slippage_price, lots))

            if direction == 1:
                # Long enters at ASK = BID open + spread + slippage
                entry_price = bar_open_bid + bar_spread_price + slippage_price
                entry_spread_usd = abs(spec.price_delta_to_usd(bar_spread_price, lots))
                if config.risk_config.stop_loss_atr_mult is not None and np.isfinite(ref_atr) and ref_atr > 0:
                    stop_loss = entry_price - config.risk_config.stop_loss_atr_mult * ref_atr
                if config.risk_config.take_profit_atr_mult is not None and np.isfinite(ref_atr) and ref_atr > 0:
                    take_profit = entry_price + config.risk_config.take_profit_atr_mult * ref_atr
            else:
                # Short enters at BID = BID open - slippage
                entry_price = bar_open_bid - slippage_price
                entry_spread_usd = 0.0
                if config.risk_config.stop_loss_atr_mult is not None and np.isfinite(ref_atr) and ref_atr > 0:
                    stop_loss = entry_price + config.risk_config.stop_loss_atr_mult * ref_atr
                if config.risk_config.take_profit_atr_mult is not None and np.isfinite(ref_atr) and ref_atr > 0:
                    take_profit = entry_price - config.risk_config.take_profit_atr_mult * ref_atr

        n_bars = len(work)
        for i in range(n_bars):
            if deadline_check is not None and (i & 63) == 0:
                deadline_check()
            spread_pts = self._effective_spread_points(spreads[i], config, spec)
            spread_price = spread_pts * spec.point

            # Step 1: Execute order queued from bar i-1 strictly at bar i OPEN (no look-ahead!)
            if pending_target is not None:
                target = 0 if risk_halted else pending_target
                if target != pos_dir:
                    if pos_dir != 0:
                        close_position(
                            i,
                            opens[i],
                            spread_price,
                            "risk_halt" if risk_halted else "signal",
                        )
                    if target != 0 and not risk_halted:
                        open_position(i, target, opens[i], spread_price, pending_signal_time, pending_atr)
                pending_target = None

            # Step 2: Conservative intrabar SL/TP evaluation (SL evaluated before TP if both touched)
            if pos_dir == 1:
                if stop_loss is not None and lows[i] <= stop_loss:
                    close_position(i, min(opens[i], stop_loss), spread_price, "stop_loss")
                    stopped_out_direction = 1
                elif take_profit is not None and highs[i] >= take_profit:
                    close_position(i, max(opens[i], take_profit), spread_price, "take_profit")
            elif pos_dir == -1:
                # Short covers at ASK = BID + spread
                if stop_loss is not None and (highs[i] + spread_price) >= stop_loss:
                    bid_trigger = max(opens[i], stop_loss - spread_price)
                    close_position(i, bid_trigger, spread_price, "stop_loss")
                    stopped_out_direction = -1
                elif take_profit is not None and (lows[i] + spread_price) <= take_profit:
                    bid_trigger = min(opens[i], take_profit - spread_price)
                    close_position(i, bid_trigger, spread_price, "take_profit")

            # Step 3: On the final bar, liquidate any open position at bar close for clean accounting
            if i == n_bars - 1 and pos_dir != 0:
                close_position(i, closes[i], spread_price, "end_of_sample")

            # Step 4: Mark-to-market equity & drawdown tracking at bar i close
            if pos_dir == 1:
                unrealized = spec.price_delta_to_usd((closes[i] - slippage_price) - entry_price, pos_lots) - (
                    entry_commission_usd + 0.5 * config.cost_model.commission_per_lot_round_turn * pos_lots
                )
            elif pos_dir == -1:
                mtm_ask = closes[i] + spread_price + slippage_price
                unrealized = spec.price_delta_to_usd(entry_price - mtm_ask, pos_lots) - (
                    entry_commission_usd + 0.5 * config.cost_model.commission_per_lot_round_turn * pos_lots
                )
            else:
                unrealized = 0.0

            equity = balance + unrealized
            if equity > peak_equity:
                peak_equity = equity
            dd_pct = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0 else 0.0

            if (
                config.risk_config.max_drawdown_halt_pct is not None
                and dd_pct >= config.risk_config.max_drawdown_halt_pct
            ):
                risk_halted = True

            if pos_dir != 0 and pos_lots > 0.0:
                notional_now = abs(spec.price_delta_to_usd(closes[i], pos_lots))
                if notional_now > peak_notional_usd:
                    peak_notional_usd = notional_now

            dir_label = "long" if pos_dir == 1 else ("short" if pos_dir == -1 else "flat")
            equity_curve.append(
                EquityPoint(
                    timestamp_utc=timestamps[i],
                    balance=round(balance, 4),
                    equity=round(equity, 4),
                    unrealized_pnl=round(unrealized, 4),
                    drawdown_pct=round(dd_pct, 4),
                    position_direction=dir_label,
                    position_lots=round(pos_lots, 4),
                    bar_close=round(float(closes[i]), spec.digits),
                )
            )

            # Step 5: Queue bar i's causal signal for execution at bar i+1 open
            if i < n_bars - 1:
                raw_sig = int(signals[i])
                if stopped_out_direction is not None:
                    if raw_sig == stopped_out_direction:
                        raw_sig = 0
                    else:
                        stopped_out_direction = None
                pending_target = 0 if risk_halted else raw_sig
                pending_signal_time = timestamps[i]
                pending_atr = float(atr_series[i])

        metrics = compute_performance_metrics(
            initial_equity=config.risk_config.initial_equity,
            trades=trades,
            equity_curve=equity_curve,
            timeframe=config.timeframe,
            peak_notional_usd=peak_notional_usd,
        )

        return BacktestResult(
            engine_version=ENGINE_VERSION,
            research_only=True,
            split_label=config.split_label,
            symbol=spec.symbol,
            timeframe=config.timeframe.upper(),
            strategy_name=strat.name,
            strategy_version=strat.version,
            strategy_params=dict(strat.params),
            random_seed=config.random_seed,
            execution_model=config.execution_model,
            period_start_utc=timestamps[0],
            period_end_utc=timestamps[-1],
            cost_assumptions=asdict(config.cost_model),
            risk_config=asdict(config.risk_config),
            metrics=metrics,
            trades=trades,
            equity_curve=equity_curve,
            risk_halted=risk_halted,
        )

    @staticmethod
    def save_artifacts(
        result: BacktestResult,
        storage: ResearchStorage,
        run_identifier: str,
    ) -> dict[str, str]:
        """Atomically persist trades, equity curve, and summary report to E: research storage."""
        storage.ensure_structure()
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in run_identifier)
        base_dir = Path("backtest_results") / safe_id

        trades_path = storage.atomic_write_json(
            base_dir / "trades.json",
            [t.to_dict() for t in result.trades],
        )
        equity_path = storage.atomic_write_json(
            base_dir / "equity_curve.json",
            [e.to_dict() for e in result.equity_curve],
        )
        report_payload: dict[str, Any] = result.to_summary_dict()
        report_payload["artifacts"] = {
            "trades_path": str(trades_path),
            "equity_curve_path": str(equity_path),
        }
        report_path = storage.atomic_write_json(base_dir / "report.json", report_payload)

        return {
            "trades_path": str(trades_path),
            "equity_curve_path": str(equity_path),
            "report_path": str(report_path),
        }
