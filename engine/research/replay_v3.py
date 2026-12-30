"""Phases B-F Unified Versioned Historical Research Replay Engine (`research-v3`).

Unites:
  - Phase B: Explicit 4-component risk accounting (`ResearchRiskPolicyV3`)
  - Phase C: 8-state simulated-time lifecycle (`ResearchLifecycleManager`, 30m temporary cooldown)
  - Phase D: 6-class market session & gap intelligence (`classify_bar_gap`, conservative gap stops)
  - Phase E: Pre-trade sizing with 7 explicit rejection codes (`evaluate_entry_sizing`)
  - Phase F: Shared deterministic entry calculation kernel (`compute_shared_entry_decision`)

Preserves `engine/paper/protected.py` (`ma20-60-protected-v2`) completely untouched for
exact Operation 05 / V1.7.3 legacy parity.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd

from backtesting.strategies.base import StrategyBase
from engine.features.technical import atr as compute_atr, sma as compute_sma
from engine.research.financing import FinancingScenarioPolicy
from engine.research.lifecycle import (
    ResearchLifecycleManager,
    ResearchLifecyclePolicy,
    ResearchLifecycleState,
)
from engine.research.market_sessions import (
    SCHEDULED_CLOSURE_CLASSES,
    InstrumentSessionSchedule,
    MarketGapClassification,
    OvernightPositionPolicy,
    classify_bar_gap,
    default_schedule_for_instrument,
    resolve_reopening_gap_exit,
)
from engine.research.parity import compute_shared_entry_decision
from engine.research.risk_accounting import (
    OpenPositionState,
    ResearchContractSpec,
    ResearchRiskPolicyV3,
    evaluate_portfolio_risk,
)


@dataclass(frozen=True)
class ReplayV3Config:
    symbol: str = "XAUUSD"
    timeframe: str = "M15"
    timeframe_seconds: int = 900
    initial_equity_usd: float = 10000.0
    fixed_lots: float | None = None
    stop_atr_mult: float = 2.5
    target_rr: float | None = None
    trail_atr_mult: float | None = None
    timeout_bars: int | None = None
    structure_exit_bars: int | None = None
    atr_period: int = 14
    fallback_spread_points: float = 25.0
    point_size: float = 0.01
    allowed_direction: Literal["bidirectional", "long_only", "short_only"] = "bidirectional"
    overnight_policy: OvernightPositionPolicy = OvernightPositionPolicy.HOLD_ACROSS_SCHEDULED_CLOSURES
    preserve_indicators_on_scheduled: bool = True
    reversal_exit: bool = True
    # V2.0.0-rc4 opt-in versioned signal entry semantics (default preserves rc3/Op06 STATE_REENTRY parity!)
    entry_mode: Literal["STATE_REENTRY", "EDGE_TRIGGERED_ENTRY", "CONFIRMED_REARM_ENTRY"] = "STATE_REENTRY"
    rearm_pullback_sma_window: int = 20
    # V2.0.0-rc4 opt-in financing sensitivity policy (default None/unknown_disclosed preserves Op06 exact parity!)
    financing_policy: FinancingScenarioPolicy | None = None


def _series_to_epoch_ms(series: pd.Series) -> np.ndarray:
    dt = pd.to_datetime(series, utc=True)
    return dt.astype("datetime64[ms, UTC]").astype("int64").to_numpy()


def run_research_v3_replay(
    *,
    df: pd.DataFrame,
    strategy: StrategyBase,
    spec: ResearchContractSpec,
    risk_policy: ResearchRiskPolicyV3,
    lifecycle_policy: ResearchLifecyclePolicy,
    config: ReplayV3Config,
    schedule: InstrumentSessionSchedule | None = None,
    warmup_len: int = 0,
) -> dict[str, Any]:
    """Execute a strictly causal, deterministic `research-v3` historical simulation."""
    if df is None or len(df) <= warmup_len + 2:
        raise ValueError("Dataset too short for research-v3 replay.")
    if not spec.costs_known:
        raise ValueError("NO_TRADE_UNKNOWN_COSTS")

    assert spec.commission_per_lot_round_turn is not None
    assert spec.slippage_price_each_way is not None
    assert spec.other_cost_per_lot is not None

    work = df.reset_index(drop=True)
    ts_ms = _series_to_epoch_ms(work["timestamp_utc"])
    opens = work["open"].to_numpy(dtype=np.float64)
    highs = work["high"].to_numpy(dtype=np.float64)
    lows = work["low"].to_numpy(dtype=np.float64)
    closes = work["close"].to_numpy(dtype=np.float64)
    spreads_pts = (
        work["spread"].to_numpy(dtype=np.float64)
        if "spread" in work.columns
        else np.full(len(work), config.fallback_spread_points)
    )

    signals = strategy.generate_signals(work).to_numpy(dtype=np.int8)
    atr_arr = compute_atr(work, config.atr_period).to_numpy(dtype=np.float64)
    rearm_sma_arr = (
        compute_sma(work["close"], config.rearm_pullback_sma_window).to_numpy(dtype=np.float64)
        if config.entry_mode == "CONFIRMED_REARM_ENTRY"
        else None
    )
    eff_financing = config.financing_policy or FinancingScenarioPolicy(mode="unknown_disclosed")

    eff_schedule = schedule or default_schedule_for_instrument(config.symbol, config.timeframe_seconds)
    lifecycle = ResearchLifecycleManager(
        policy=lifecycle_policy,
        initial_equity=config.initial_equity_usd,
        start_ms=int(ts_ms[warmup_len]),
    )

    balance = float(config.initial_equity_usd)
    peak_equity = balance
    max_dd_pct = 0.0
    open_pos: OpenPositionState | None = None
    open_target: float | None = None
    open_entry_bar: int = -1
    open_exit_due: str | None = None
    open_entry_ms: int = 0
    open_accrued_financing_usd: float = 0.0
    total_financing_usd: float = 0.0
    prev_bar_sig: int = int(signals[warmup_len - 1]) if warmup_len > 0 else 0
    rearm_required_for_dir: int = 0  # Non-zero when CONFIRMED_REARM_ENTRY awaits pullback/reset after exit

    pending_signal: int | None = None
    pending_atr: float = np.nan

    trades: list[dict[str, Any]] = []
    equity_curve: list[float] = []
    dd_curve: list[float] = []
    rejection_counts: dict[str, int] = {}
    gap_counts: dict[str, int] = {}
    unexpected_gap_incidents: list[dict[str, Any]] = []
    max_mark_to_stop_usd = 0.0
    max_giveback_usd = 0.0
    exposure_bars = 0
    trade_seq = 0
    cash = spec.cash_per_price_unit_per_lot
    slip = spec.slippage_price_each_way
    comm_other = spec.commission_per_lot_round_turn + spec.other_cost_per_lot
    indicator_cooldown_bars = 0

    def _record_rejection(code: str) -> None:
        rejection_counts[code] = rejection_counts.get(code, 0) + 1

    def _close_open(bar_idx: int, raw_exec_price: float, spread_price: float, reason: str) -> None:
        nonlocal balance, open_pos, open_target, open_exit_due, trade_seq, open_accrued_financing_usd, rearm_required_for_dir
        if open_pos is None:
            return
        side = open_pos.side
        lots = open_pos.remaining_lots
        exit_fill = raw_exec_price - side * slip
        fin_usd = round(open_accrued_financing_usd, 6)
        net_pnl = lots * ((exit_fill - open_pos.entry_price) * side * cash) - comm_other * lots + fin_usd
        tot_costs = lots * ((open_pos.entry_spread_price + 2.0 * slip) * cash + comm_other)
        gross_pnl = net_pnl + tot_costs - fin_usd
        balance += net_pnl
        trade_seq += 1
        trades.append(
            {
                "trade_id": trade_seq,
                "trend_episode": entry_episode,
                "entry_ms": int(open_entry_ms),
                "exit_ms": int(ts_ms[bar_idx]),
                "side": "long" if side == 1 else "short",
                "lots": round(lots, 6),
                "entry_price": round(open_pos.entry_price, 6),
                "exit_price": round(exit_fill, 6),
                "initial_stop": round(open_pos.initial_stop_price, 6),
                "final_stop": round(open_pos.current_stop_price, 6) if open_pos.current_stop_price else None,
                "planned_risk_usd": round(open_pos.initial_planned_risk_usd, 4),
                "net_pnl": round(net_pnl, 4),
                "gross_pnl": round(gross_pnl, 4),
                "costs": round(tot_costs, 4),
                "financing_usd": round(fin_usd, 4),
                "realized_r": round(net_pnl / open_pos.initial_planned_risk_usd, 4) if open_pos.initial_planned_risk_usd > 0 else None,
                "bars_held": max(0, bar_idx - open_entry_bar),
                "exit_reason": reason,
            }
        )
        if config.entry_mode == "CONFIRMED_REARM_ENTRY":
            rearm_required_for_dir = side
        open_pos = None
        open_target = None
        open_exit_due = None
        open_accrued_financing_usd = 0.0
        lifecycle.record_trade_outcome(event_ms=int(ts_ms[bar_idx]), net_pnl_usd=net_pnl, equity=balance)

    prev_bar_ms: int | None = int(ts_ms[warmup_len - 1]) if warmup_len > 0 else None

    episode = entry_episode = 0
    for i in range(warmup_len, len(work)):
        cur_ms = int(ts_ms[i])
        sp_pts = float(spreads_pts[i]) if (np.isfinite(spreads_pts[i]) and spreads_pts[i] > 0) else config.fallback_spread_points
        spread_price = sp_pts * config.point_size
        open_bid = float(opens[i])
        open_ask = open_bid + spread_price

        # 1. Phase D — Market session & gap classification
        gap_info = None
        if prev_bar_ms is not None:
            gap_info = classify_bar_gap(
                prev_ms=prev_bar_ms,
                curr_ms=cur_ms,
                schedule=eff_schedule,
                preserve_indicators_on_scheduled=config.preserve_indicators_on_scheduled,
            )
            gcls = gap_info.classification.value
            gap_counts[gcls] = gap_counts.get(gcls, 0) + 1
            if gap_info.classification in (MarketGapClassification.UNEXPECTED_DATA_GAP, MarketGapClassification.UNKNOWN_GAP):
                unexpected_gap_incidents.append(gap_info.model_dump())
                if pending_signal is not None:
                    _record_rejection("NO_TRADE_UNEXPECTED_DATA_GAP")
                    pending_signal = None
                if not gap_info.preserve_indicators:
                    indicator_cooldown_bars = max(indicator_cooldown_bars, config.atr_period)
            elif gap_info.classification in SCHEDULED_CLOSURE_CLASSES and not gap_info.allow_new_entry_on_reopen_bar:
                if pending_signal is not None:
                    _record_rejection(f"NO_TRADE_{gap_info.classification.value}")
                    pending_signal = None
            if open_pos is not None and eff_financing.mode == "conservative_sensitivity_scenario":
                fin_delta = eff_financing.compute_rollover_financing_usd(
                    prev_ms=prev_bar_ms,
                    curr_ms=cur_ms,
                    side=open_pos.side,
                    lots=open_pos.remaining_lots,
                )
                if fin_delta != 0.0:
                    open_accrued_financing_usd += fin_delta
                    total_financing_usd += fin_delta
        prev_bar_ms = cur_ms

        # 2. Evaluate lifecycle & handle permanent halts
        if lifecycle.is_permanently_halted:
            if open_pos is not None:
                exec_px = open_bid if open_pos.side == 1 else open_ask
                _close_open(i, exec_px, spread_price, f"halt:{lifecycle.state.value}")
            equity_curve.append(round(balance, 4))
            dd_curve.append(round(max_dd_pct, 4))
            break

        # 3. Check open position at bar open (reopening gap stops, overnight rules, due exits)
        if open_pos is not None:
            exec_open = open_bid if open_pos.side == 1 else open_ask
            if open_pos.current_stop_price is not None:
                gap_hit = resolve_reopening_gap_exit(
                    side=open_pos.side,
                    stop_price=open_pos.current_stop_price,
                    target_price=open_target,
                    reopen_open_bid=open_bid,
                    reopen_spread_price=spread_price,
                )
                if gap_hit is not None:
                    _close_open(i, gap_hit[1], spread_price, gap_hit[0])
            if open_pos is not None and open_exit_due is not None:
                _close_open(i, exec_open, spread_price, open_exit_due)
            elif open_pos is not None and gap_info is not None:
                if gap_info.classification in SCHEDULED_CLOSURE_CLASSES and config.overnight_policy in (
                    OvernightPositionPolicy.CLOSE_BEFORE_ROLLOVER,
                    OvernightPositionPolicy.PROHIBIT_OVERNIGHT_EXPOSURE,
                ):
                    _close_open(i, exec_open, spread_price, "overnight_policy_close")
                elif gap_info.classification is MarketGapClassification.UNEXPECTED_DATA_GAP:
                    _close_open(i, exec_open, spread_price, "unexpected_data_gap_close")

        # 4. Execute pending entry from prior bar close at bar i OPEN (strictly next-bar-open!)
        if pending_signal is not None:
            sig_to_exec = pending_signal
            atr_to_exec = pending_atr
            pending_signal = None

            # Evaluate current portfolio risk & lifecycle before admission
            open_list = [open_pos] if open_pos is not None else []
            port_snap = evaluate_portfolio_risk(
                policy=risk_policy,
                balance_usd=balance,
                peak_equity_usd=peak_equity,
                open_positions=open_list,
                quotes_by_symbol={config.symbol: (open_bid, open_ask)},
                specs_by_symbol={config.symbol: spec},
            )
            lc_ok, lc_code = lifecycle.check_entry_permitted(event_ms=cur_ms, equity=port_snap.equity_usd)
            if not lc_ok:
                _record_rejection(lc_code or "NO_TRADE_LIFECYCLE_BLOCKED")
            elif indicator_cooldown_bars > 0:
                _record_rejection("NO_TRADE_GAP_INDICATOR_REWARM")
            elif port_snap.critical_safety_violations:
                lifecycle.trigger_emergency_halt(event_ms=cur_ms, reason=";".join(port_snap.critical_safety_violations))
                _record_rejection("NO_TRADE_CRITICAL_SAFETY_VIOLATION")
            else:
                # Re-use shared deterministic Phase F decision kernel
                prop = compute_shared_entry_decision(
                    policy=risk_policy,
                    spec=spec,
                    equity_usd=port_snap.equity_usd,
                    free_margin_usd=port_snap.equity_usd,
                    signal=1 if sig_to_exec > 0 else -1,
                    bid=open_bid,
                    ask=open_ask,
                    atr_value=float(atr_to_exec) if np.isfinite(atr_to_exec) else 0.0,
                    stop_atr_mult=config.stop_atr_mult,
                    target_rr=config.target_rr,
                    current_aggregate_entry_risk_usd=port_snap.aggregate_entry_admission_risk_usd,
                    fixed_lots=config.fixed_lots,
                    lifecycle_state=lifecycle.state.value,
                    open_positions_count=len(open_list),
                    allowed_direction=config.allowed_direction,
                )
                if prop.approved and prop.stop_loss is not None:
                    open_pos = OpenPositionState(
                        position_id=f"pos-{trade_seq + 1}",
                        symbol=config.symbol,
                        side=1 if sig_to_exec > 0 else -1,
                        initial_lots=prop.lots,
                        remaining_lots=prop.lots,
                        entry_price=prop.entry_price,
                        initial_stop_price=prop.stop_loss,
                        current_stop_price=prop.stop_loss,
                        entry_spread_price=spread_price,
                        initial_planned_risk_usd=prop.planned_risk_usd,
                    )
                    open_target = prop.take_profit
                    open_entry_bar = i
                    entry_episode = episode
                    open_entry_ms = cur_ms
                    open_exit_due = None
                else:
                    _record_rejection(prop.decision_code)

        # 5. Conservative intrabar SL/TP checking (stop ALWAYS checked before target)
        if open_pos is not None:
            exposure_bars += 1
            if open_pos.side == 1:
                if open_pos.current_stop_price is not None and lows[i] <= open_pos.current_stop_price:
                    _close_open(i, min(open_bid, open_pos.current_stop_price), spread_price, "stop_loss")
                elif open_target is not None and highs[i] >= open_target:
                    _close_open(i, max(open_bid, open_target), spread_price, "take_profit")
            else:
                if open_pos.current_stop_price is not None and (highs[i] + spread_price) >= open_pos.current_stop_price:
                    _close_open(i, max(open_ask, open_pos.current_stop_price), spread_price, "stop_loss")
                elif open_target is not None and (lows[i] + spread_price) <= open_target:
                    _close_open(i, min(open_ask, open_target), spread_price, "take_profit")

        # 6. End-of-bar mark-to-market, risk telemetry, trailing/timeout/structure/reversal rules
        close_bid = float(closes[i])
        close_ask = close_bid + spread_price
        if i == len(work) - 1 and open_pos is not None:
            _close_open(i, close_bid if open_pos.side == 1 else close_ask, spread_price, "end_of_sample")

        open_list = [open_pos] if open_pos is not None else []
        end_snap = evaluate_portfolio_risk(
            policy=risk_policy,
            balance_usd=balance,
            peak_equity_usd=peak_equity,
            open_positions=open_list,
            quotes_by_symbol={config.symbol: (close_bid, close_ask)},
            specs_by_symbol={config.symbol: spec},
        )
        max_mark_to_stop_usd = max(max_mark_to_stop_usd, end_snap.total_mark_to_stop_exposure_usd)
        max_giveback_usd = max(max_giveback_usd, end_snap.total_unrealized_profit_giveback_usd)
        if end_snap.equity_usd > peak_equity:
            peak_equity = end_snap.equity_usd
        max_dd_pct = max(max_dd_pct, end_snap.drawdown_pct)
        equity_curve.append(round(end_snap.equity_usd, 4))
        dd_curve.append(round(end_snap.drawdown_pct, 4))

        lifecycle.advance_time_and_evaluate(event_ms=cur_ms, equity=end_snap.equity_usd)
        if end_snap.critical_safety_violations and not lifecycle.is_permanently_halted:
            lifecycle.trigger_emergency_halt(event_ms=cur_ms, reason=";".join(end_snap.critical_safety_violations))

        if indicator_cooldown_bars > 0:
            indicator_cooldown_bars -= 1

        if lifecycle.is_permanently_halted:
            if open_pos is not None:
                _close_open(i, close_bid if open_pos.side == 1 else close_ask, spread_price, f"halt:{lifecycle.state.value}")
            break

        # Trailing / structure / timeout / reversal exits evaluated strictly at bar close -> execute next bar open
        bar_sig = int(signals[i])
        if bar_sig != prev_bar_sig:
            episode += 1
        if open_pos is not None:
            side = open_pos.side
            if config.trail_atr_mult is not None and np.isfinite(atr_arr[i]) and atr_arr[i] > 0:
                ref_px = close_bid if side == 1 else close_ask
                tightened = ref_px - side * (config.trail_atr_mult * float(atr_arr[i]))
                if open_pos.current_stop_price is not None and side * (tightened - open_pos.current_stop_price) > 0:
                    open_pos.current_stop_price = round(tightened, 6)
            if config.structure_exit_bars and i >= config.structure_exit_bars:
                prior_low = float(np.min(lows[i - config.structure_exit_bars : i]))
                prior_high = float(np.max(highs[i - config.structure_exit_bars : i]))
                if (side == 1 and close_bid < prior_low) or (side == -1 and close_ask > prior_high):
                    open_exit_due = "structure_exit"
            if open_exit_due is None and config.timeout_bars and (i - open_entry_bar) >= config.timeout_bars:
                open_exit_due = "timeout_exit"
            if open_exit_due is None and config.reversal_exit and bar_sig == -side:
                open_exit_due = "reversal_exit"
        elif bar_sig != 0 and i < len(work) - 1:
            # Schedule next-bar-open entry strictly from bar i completed signal under explicit entry_mode!
            entry_eligible = True
            if config.entry_mode == "EDGE_TRIGGERED_ENTRY":
                entry_eligible = bar_sig != prev_bar_sig
            elif config.entry_mode == "CONFIRMED_REARM_ENTRY":
                if rearm_required_for_dir == bar_sig:
                    # Causal rearm requires pullback touch to fast SMA before re-entering same direction
                    rearm_touch = (
                        rearm_sma_arr is not None
                        and np.isfinite(rearm_sma_arr[i])
                        and ((bar_sig == 1 and lows[i] <= rearm_sma_arr[i]) or (bar_sig == -1 and highs[i] >= rearm_sma_arr[i]))
                    )
                    if rearm_touch:
                        rearm_required_for_dir = 0
                    else:
                        entry_eligible = False
                elif rearm_required_for_dir == -bar_sig:
                    rearm_required_for_dir = 0

            if entry_eligible and (
                (config.allowed_direction == "bidirectional")
                or (config.allowed_direction == "long_only" and bar_sig == 1)
                or (config.allowed_direction == "short_only" and bar_sig == -1)
            ):
                pending_signal = bar_sig
                pending_atr = float(atr_arr[i])
        elif bar_sig == 0 and config.entry_mode == "CONFIRMED_REARM_ENTRY":
            rearm_required_for_dir = 0
        prev_bar_sig = bar_sig

    lifecycle.mark_completed(event_ms=int(ts_ms[i]), reason="end_of_sample")

    pnls = [t["net_pnl"] for t in trades]
    net_profit = round(balance - config.initial_equity_usd, 4)
    total_costs = round(sum(t["costs"] for t in trades), 4)
    wins = [p for p in pnls if p > 0]
    losses = [abs(p) for p in pnls if p < 0]
    pf = round(sum(wins) / sum(losses), 4) if (losses and sum(losses) > 0) else None
    bars_scored = len(work) - warmup_len

    processed = i - warmup_len + 1
    termination = {"DRAWDOWN_HALTED":"RISK_POLICY_TERMINATION",
                   "EMERGENCY_HALTED":"RISK_POLICY_TERMINATION",
                   "DATA_QUARANTINED":"DATA_RELATED_TERMINATION"}.get(lifecycle.state.value,"FULL_PERIOD_COMPLETION")
    actual_end = pd.Timestamp(int(ts_ms[i]),unit="ms",tz="UTC").isoformat()
    intended_start = pd.Timestamp(int(ts_ms[warmup_len]),unit="ms",tz="UTC").isoformat()
    coverage = dict(intended_start_utc=intended_start,actual_start_utc=intended_start,
                    intended_end_utc=pd.Timestamp(int(ts_ms[-1]),unit="ms",tz="UTC").isoformat(),
                    actual_end_utc=actual_end,available_bars=bars_scored,processed_bars=processed,
                    coverage_pct=round(100*processed/bars_scored,6),termination=termination,
                    termination_reason=lifecycle.halt_reason or "end_of_sample",
                    drawdown_halt_utc=actual_end if lifecycle.state.value=="DRAWDOWN_HALTED" or "DRAWDOWN_LIMIT_BREACHED" in (lifecycle.halt_reason or "") else None,
                    closed_trades=len(trades),rejected_trades=sum(rejection_counts.values()),
                    exposure_bars=exposure_bars,observed_exposure_pct=round(100*exposure_bars/processed,4),
                    evidence="INSUFFICIENT_EVIDENCE" if len(trades)<30 else "MINIMUM_TRADE_COUNT_MET")
    from engine.research.qualification import dependence
    return {
        "dependence": dependence(trades, termination=termination),
        "coverage": coverage,
        "policy_version": risk_policy.policy_version,
        "lifecycle_policy_version": lifecycle_policy.policy_version,
        "entry_mode": config.entry_mode,
        "financing_mode": eff_financing.mode,
        "total_financing_usd": round(total_financing_usd, 4),
        "symbol": config.symbol,
        "timeframe": config.timeframe,
        "bars_scored": bars_scored,
        "bars_processed": processed,
        "starting_equity_usd": config.initial_equity_usd,
        "ending_equity_usd": round(balance, 4),
        "net_profit_usd": net_profit,
        "net_return_pct": round((net_profit / config.initial_equity_usd) * 100.0, 4),
        "max_drawdown_pct": round(max_dd_pct, 4),
        "total_trades": len(trades),
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate_pct": round((len(wins) / len(trades)) * 100.0, 2) if trades else None,
        "profit_factor": pf,
        "expectancy_usd": round(net_profit / len(trades), 4) if trades else None,
        "total_modeled_costs_usd": total_costs,
        "exposure_pct": round((exposure_bars / bars_scored) * 100.0, 4) if bars_scored > 0 else 0.0,
        "max_mark_to_stop_exposure_usd": round(max_mark_to_stop_usd, 4),
        "max_unrealized_profit_giveback_usd": round(max_giveback_usd, 4),
        "final_lifecycle_state": lifecycle.state.value,
        "halt_reason": lifecycle.halt_reason,
        "cooldown_activations": lifecycle.cooldown_activations,
        "daily_lockouts": lifecycle.daily_lockouts,
        "weekly_lockouts": lifecycle.weekly_lockouts,
        "rejection_counts": rejection_counts,
        "gap_classification_counts": gap_counts,
        "unexpected_gap_incidents_count": len(unexpected_gap_incidents),
        "trades": trades,
        "equity_curve": equity_curve,
        "dd_curve": dd_curve,
        "lifecycle_checkpoint": lifecycle.to_checkpoint(),
    }
