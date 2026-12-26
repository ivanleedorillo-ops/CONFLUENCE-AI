"""V1.5.1 Deterministic Multi-Year Research Reporting (Section 10).

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS:
  - Computes multi-year metrics, calendar-year summaries, long/short breakdowns, and causal
    market-regime performance STRICTLY within authorized training and validation partitions.
  - NEVER computes, receives, or publishes protected holdout metrics.
  - Explicitly distinguishes calendar-year summaries from rolling/full-partition summaries.
  - Explicitly explains non-additivity between standalone partitions and combined training+validation.
  - Explicitly discloses unmodeled swap/overnight financing, margin requirements, liquidity, and
    simulated commission assumptions.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from backtesting.metrics import _bars_per_year
from backtesting.models import BacktestResult, EquityPoint, TradeRecord
from engine.features.regime_features import extract_causal_regime_features


def _compute_span_days(df: pd.DataFrame) -> float:
    if len(df) < 2:
        return 0.0
    ts = pd.to_datetime(df["timestamp_utc"], utc=True)
    return round(float((ts.iloc[-1] - ts.iloc[0]).total_seconds() / 86400.0), 2)


def _compute_annualized_metrics(
    *,
    initial_equity: float,
    final_equity: float,
    equity_curve: list[EquityPoint],
    span_days: float,
    timeframe: str,
) -> dict[str, Any]:
    annualized_return_pct: float | None = None
    annualized_return_note: str
    if span_days >= 180.0 and initial_equity > 0.0 and final_equity > 0.0:
        years = span_days / 365.25
        cagr = ((final_equity / initial_equity) ** (1.0 / years) - 1.0) * 100.0
        if math.isfinite(cagr):
            annualized_return_pct = round(cagr, 4)
            annualized_return_note = f"Geometric CAGR over {span_days:.1f} calendar days ({years:.2f} years)."
        else:
            annualized_return_note = "Not mathematically finite."
    elif span_days < 180.0:
        annualized_return_note = f"Omitted: span ({span_days:.1f}d) < 180 days; annualizing short windows distorts returns."
    else:
        annualized_return_note = "Omitted: non-positive terminal equity prevents geometric CAGR."

    annualized_vol_pct: float | None = None
    if len(equity_curve) >= 3:
        eq = np.array([pt.equity for pt in equity_curve], dtype=np.float64)
        prev = eq[:-1]
        if np.all(prev > 0.0):
            rets = np.diff(eq) / prev
            std_r = float(np.std(rets, ddof=1))
            if math.isfinite(std_r):
                annualized_vol_pct = round(std_r * math.sqrt(_bars_per_year(timeframe)) * 100.0, 4)

    return {
        "span_days": span_days,
        "span_years": round(span_days / 365.25, 2) if span_days > 0 else 0.0,
        "annualized_return_pct": annualized_return_pct,
        "annualized_return_note": annualized_return_note,
        "annualized_volatility_pct": annualized_vol_pct,
        "annualization_basis": f"sqrt(252*24*3600 / timeframe_seconds) for {timeframe.upper()}",
    }


def _long_short_breakdown(trades: list[TradeRecord]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for side in ("long", "short"):
        sub = [t for t in trades if t.direction == side]
        wins = [t for t in sub if t.net_pnl_usd > 0.0]
        losses = [t for t in sub if t.net_pnl_usd < 0.0]
        gross_win = sum(t.net_pnl_usd for t in wins)
        gross_loss_abs = abs(sum(t.net_pnl_usd for t in losses))
        out[side] = {
            "trade_count": len(sub),
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate_pct": round((len(wins) / len(sub)) * 100.0, 4) if sub else None,
            "net_profit_usd": round(sum(t.net_pnl_usd for t in sub), 4),
            "expectancy_usd": round(sum(t.net_pnl_usd for t in sub) / len(sub), 4) if sub else None,
            "profit_factor": round(gross_win / gross_loss_abs, 6) if (sub and gross_loss_abs > 0.0) else None,
            "total_costs_usd": round(
                sum(t.commission_usd + t.spread_cost_usd + t.slippage_cost_usd for t in sub), 4
            ),
        }
    return out


def _calendar_year_breakdown(
    *,
    result: BacktestResult,
    scope_label: str,
) -> list[dict[str, Any]]:
    """Compute calendar-year summaries strictly from the authorized equity curve & closed trades."""
    if not result.equity_curve:
        return []

    eq_by_year: dict[int, list[EquityPoint]] = {}
    for pt in result.equity_curve:
        yr = int(str(pt.timestamp_utc)[:4])
        eq_by_year.setdefault(yr, []).append(pt)

    trades_by_year: dict[int, list[TradeRecord]] = {}
    for tr in result.trades:
        yr = int(str(tr.exit_time_utc)[:4])
        trades_by_year.setdefault(yr, []).append(tr)

    rows: list[dict[str, Any]] = []
    prev_year_end_equity = float(result.metrics.initial_equity)

    for yr in sorted(eq_by_year.keys()):
        pts = eq_by_year[yr]
        start_eq = prev_year_end_equity
        end_eq = float(pts[-1].equity)
        prev_year_end_equity = end_eq

        # Intra-year peak-to-trough drawdown
        peak = start_eq
        max_dd_pct = 0.0
        for p in pts:
            if p.equity > peak:
                peak = p.equity
            dd = ((peak - p.equity) / peak) * 100.0 if peak > 0.0 else 0.0
            if dd > max_dd_pct:
                max_dd_pct = dd

        yr_trades = trades_by_year.get(yr, [])
        wins = [t for t in yr_trades if t.net_pnl_usd > 0.0]
        losses = [t for t in yr_trades if t.net_pnl_usd < 0.0]
        gross_win = sum(t.net_pnl_usd for t in wins)
        gross_loss_abs = abs(sum(t.net_pnl_usd for t in losses))
        realized_pnl = sum(t.net_pnl_usd for t in yr_trades)
        costs_usd = sum(t.commission_usd + t.spread_cost_usd + t.slippage_cost_usd for t in yr_trades)
        mtm_change = end_eq - start_eq
        yr_ret_pct = ((end_eq / start_eq) - 1.0) * 100.0 if start_eq > 0.0 else None

        rows.append(
            {
                "summary_type": "calendar_year",
                "authorized_scope": scope_label,
                "year": yr,
                "period_start_utc": pts[0].timestamp_utc,
                "period_end_utc": pts[-1].timestamp_utc,
                "bars_processed": len(pts),
                "start_equity_usd": round(start_eq, 4),
                "end_equity_usd": round(end_eq, 4),
                "mark_to_market_net_change_usd": round(mtm_change, 4),
                "calendar_year_return_pct": round(yr_ret_pct, 4) if yr_ret_pct is not None else None,
                "closed_trade_count": len(yr_trades),
                "closed_trade_net_pnl_usd": round(realized_pnl, 4),
                "win_rate_pct": round((len(wins) / len(yr_trades)) * 100.0, 4) if yr_trades else None,
                "profit_factor": round(gross_win / gross_loss_abs, 6) if (yr_trades and gross_loss_abs > 0.0) else None,
                "max_drawdown_pct": round(max_dd_pct, 4),
                "total_costs_usd": round(costs_usd, 4),
            }
        )

    return rows


def _causal_regime_trade_breakdown(
    *,
    authorized_df: pd.DataFrame,
    trades: list[TradeRecord],
    symbol: str,
    timeframe: str,
) -> dict[str, Any]:
    """Attribute closed trades to strictly causal market-regime labels observed AT trade entry time."""
    if len(authorized_df) < 65:
        return {
            "strictly_causal": True,
            "heuristic_descriptive_only": True,
            "available": False,
            "reason": "Insufficient bars (< 65) for causal regime feature warmup.",
            "by_volatility_regime": {},
            "by_trend_regime": {},
        }

    extracted = extract_causal_regime_features(authorized_df, symbol=symbol, timeframe=timeframe)
    inf_df = extracted["inferred_regimes"].copy()
    inf_df["ts_key"] = pd.to_datetime(inf_df["timestamp_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")
    vol_map = dict(zip(inf_df["ts_key"], inf_df["volatility_regime_heuristic"]))
    trend_map = dict(zip(inf_df["ts_key"], inf_df["trend_regime_heuristic"]))

    # Also build exact timestamp lookup using parsed timestamps to avoid ISO formatting drift
    ts_epoch_vol = dict(
        zip(
            pd.to_datetime(inf_df["timestamp_utc"], utc=True).astype("int64"),
            inf_df["volatility_regime_heuristic"],
        )
    )
    ts_epoch_trend = dict(
        zip(
            pd.to_datetime(inf_df["timestamp_utc"], utc=True).astype("int64"),
            inf_df["trend_regime_heuristic"],
        )
    )

    def _agg(bucket_map: dict[int, str], fallback_map: dict[str, str]) -> dict[str, Any]:
        grouped: dict[str, list[TradeRecord]] = {}
        for tr in trades:
            ep = int(pd.Timestamp(tr.entry_time_utc).tz_convert("UTC").value)
            label = bucket_map.get(ep) or fallback_map.get(tr.entry_time_utc) or "unmapped"
            grouped.setdefault(str(label), []).append(tr)
        summary: dict[str, Any] = {}
        for label in sorted(grouped.keys()):
            sub = grouped[label]
            wins = [t for t in sub if t.net_pnl_usd > 0.0]
            losses = [t for t in sub if t.net_pnl_usd < 0.0]
            gw = sum(t.net_pnl_usd for t in wins)
            gl = abs(sum(t.net_pnl_usd for t in losses))
            summary[label] = {
                "trade_count": len(sub),
                "win_rate_pct": round((len(wins) / len(sub)) * 100.0, 4) if sub else None,
                "net_profit_usd": round(sum(t.net_pnl_usd for t in sub), 4),
                "expectancy_usd": round(sum(t.net_pnl_usd for t in sub) / len(sub), 4) if sub else None,
                "profit_factor": round(gw / gl, 6) if (sub and gl > 0.0) else None,
            }
        return summary

    return {
        "strictly_causal": True,
        "heuristic_descriptive_only": True,
        "available": True,
        "authorized_bars_only": int(len(authorized_df)),
        "by_volatility_regime": _agg(ts_epoch_vol, vol_map),
        "by_trend_regime": _agg(ts_epoch_trend, trend_map),
        "caveat": (
            "Regime labels are strictly causal expanding-window heuristics observed at entry bar open "
            "within authorized training/validation data only. They do NOT establish future predictive edge."
        ),
    }


def _partition_metrics_block(
    result: BacktestResult,
    partition_df: pd.DataFrame,
    *,
    scope_label: str,
    timeframe: str,
) -> dict[str, Any]:
    m = result.metrics
    span_days = _compute_span_days(partition_df)
    ann = _compute_annualized_metrics(
        initial_equity=m.initial_equity,
        final_equity=m.final_equity,
        equity_curve=result.equity_curve,
        span_days=span_days,
        timeframe=timeframe,
    )
    total_costs = round(m.total_commission_usd + m.total_spread_cost_usd + m.total_slippage_cost_usd, 4)
    gross_pnl = round(sum(t.gross_pnl_usd for t in result.trades), 4)
    return {
        "scope_label": scope_label,
        "summary_type": "full_partition_window",
        "period_start_utc": pd.Timestamp(partition_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
        "period_end_utc": pd.Timestamp(partition_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
        "bars_processed": m.bars_processed,
        **ann,
        "initial_equity_usd": m.initial_equity,
        "final_equity_usd": m.final_equity,
        "net_profit_usd": m.net_profit,
        "gross_pnl_before_costs_usd": gross_pnl,
        "total_return_pct": m.total_return_pct,
        "max_drawdown_pct": m.max_drawdown_pct,
        "max_drawdown_usd": m.max_drawdown_usd,
        "profit_factor": m.profit_factor,
        "expectancy_usd": m.expectancy_usd,
        "trade_count": m.trade_count,
        "winning_trades": m.winning_trades,
        "losing_trades": m.losing_trades,
        "win_rate_pct": m.win_rate_pct,
        "sharpe_ratio": m.sharpe_ratio,
        "sortino_ratio": m.sortino_ratio,
        "long_short_breakdown": _long_short_breakdown(result.trades),
        "transaction_costs": {
            "commission_usd": m.total_commission_usd,
            "spread_cost_usd": m.total_spread_cost_usd,
            "slippage_cost_usd": m.total_slippage_cost_usd,
            "total_costs_usd": total_costs,
        },
        "risk_limit_events": {
            "risk_halted": bool(result.risk_halted),
            "risk_halt_reason": getattr(result, "risk_halt_reason", None),
            "peak_notional_usd": m.peak_notional_usd,
            "peak_notional_to_equity_ratio": m.peak_leverage_ratio,
        },
    }


def build_multi_year_report(
    *,
    combined_result: BacktestResult,
    combined_df: pd.DataFrame,
    train_result: BacktestResult,
    train_df: pd.DataFrame,
    validation_result: BacktestResult,
    validation_df: pd.DataFrame,
    validation_benchmark_result: BacktestResult,
    symbol: str,
    timeframe: str,
    cost_sensitivity: list[dict[str, Any]],
    walk_forward: dict[str, Any] | None,
    evaluation_manifest: dict[str, Any],
) -> dict[str, Any]:
    """Assemble Section 10 multi-year research report strictly excluding protected holdout outcomes."""
    combined_block = _partition_metrics_block(
        combined_result, combined_df, scope_label="combined_training_and_validation", timeframe=timeframe
    )
    train_block = _partition_metrics_block(
        train_result, train_df, scope_label="standalone_training", timeframe=timeframe
    )
    val_block = _partition_metrics_block(
        validation_result, validation_df, scope_label="standalone_validation", timeframe=timeframe
    )
    bench_block = _partition_metrics_block(
        validation_benchmark_result, validation_df, scope_label="standalone_validation_benchmark", timeframe=timeframe
    )

    calendar_years = _calendar_year_breakdown(
        result=combined_result,
        scope_label="combined_training_and_validation",
    )
    regime_perf = _causal_regime_trade_breakdown(
        authorized_df=combined_df,
        trades=combined_result.trades,
        symbol=symbol,
        timeframe=timeframe,
    )

    return {
        "schema_version": "v1.5.1",
        "symbol": symbol.upper(),
        "timeframe": timeframe.upper(),
        "evaluation_protocol": evaluation_manifest.get("evaluation_protocol"),
        "evaluation_manifest_fingerprint": evaluation_manifest.get("evaluation_manifest_fingerprint"),
        "protected_holdout_published": False,
        "protected_holdout_status": evaluation_manifest.get("holdout_authorization_status", "locked"),
        "combined_training_and_validation": combined_block,
        "standalone_training": train_block,
        "standalone_validation": val_block,
        "validation_benchmark": bench_block,
        "calendar_year_breakdown": calendar_years,
        "causal_regime_performance": regime_perf,
        "cost_sensitivity": cost_sensitivity,
        "walk_forward": walk_forward,
        "non_additivity_disclosure": (
            "Standalone training and standalone validation simulations are NOT strictly additive to "
            "combined_training_and_validation because each standalone partition starts flat at initial equity "
            f"(${combined_result.metrics.initial_equity:,.2f}) and resets indicator warm-up bars at "
            "the partition boundary, whereas the continuous combined run carries open positions and indicator "
            "state smoothly across the training->validation transition."
        ),
        "omitted_execution_constraints_disclosure": (
            "Simulated results incorporate recorded MT5 bar spread (with configured instrument fallback on "
            "zero-spread bars), configured slippage per side, and a simulated round-turn commission assumption "
            f"(${float((combined_result.cost_assumptions or {}).get('commission_per_lot_round_turn', 7.0)):.2f}/lot — NOT verified live "
            "broker pricing). Overnight swap/rollover financing charges (whose magnitude and direction — positive "
            "carry or negative financing cost — depend on broker rates and position side and have NOT been modeled), "
            "broker margin calls/requirements, order-book depth/liquidity impact, and partial fills are NOT modeled."
        ),
    }
