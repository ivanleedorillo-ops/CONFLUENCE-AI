"""Rigorous market-data quality validation (never manufactures missing bars)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from engine.config import TIMEFRAME_SECONDS
from engine.data.normalization import CANONICAL_OHLCV_COLUMNS


@dataclass
class GapRecord:
    start_utc: str
    end_utc: str
    gap_seconds: int
    estimated_missing_bars: int
    is_weekend_rollover: bool
    is_daily_rollover: bool = False


@dataclass
class ValidationReport:
    symbol: str
    timeframe: str
    is_valid: bool
    input_bar_count: int
    output_bar_count: int
    timezone_is_utc: bool
    is_chronological: bool
    out_of_order_count: int
    duplicate_timestamp_count: int
    nan_or_inf_count: int
    invalid_ohlc_count: int
    negative_volume_or_spread_count: int
    incomplete_current_candle_detected: bool
    incomplete_current_candle_dropped: bool
    weekend_gap_count: int
    daily_rollover_gap_count: int
    unexpected_gap_count: int
    estimated_missing_bars_non_weekend: int
    zero_spread_bar_count: int = 0
    max_spread_points: int = 0
    sample_span_days: float = 0.0
    max_open_gap_pct: float = 0.0
    open_gaps_over_1pct_count: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unexpected_gaps_sample: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_weekend_rollover_gap(prev_ts: pd.Timestamp, curr_ts: pd.Timestamp, gap_seconds: int) -> bool:
    """Detect standard FX / spot metals Friday-close to Sunday-open market closure."""
    # Typical FX/Gold weekend closure is ~48-56 hours (Fri ~21-22 UTC to Sun ~21-23 UTC).
    if gap_seconds > 60 * 3600:
        return False
    prev_wd = prev_ts.day_of_week  # Mon=0 .. Fri=4, Sat=5, Sun=6
    curr_wd = curr_ts.day_of_week
    return (prev_wd == 4 and curr_wd in (6, 0)) or (prev_wd == 5 and curr_wd in (6, 0))


def _is_daily_rollover_gap(prev_ts: pd.Timestamp, curr_ts: pd.Timestamp, gap_seconds: int) -> bool:
    """Detect recurring daily CME/broker session maintenance rollover (e.g. XAUUSD 21:45-01:00 UTC)."""
    if gap_seconds > 3 * 3600:
        return False
    prev_hour = prev_ts.hour
    curr_hour = curr_ts.hour
    return prev_hour in (21, 22, 23) and curr_hour in (0, 1)


def validate_ohlcv(
    df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    now_utc: datetime | None = None,
    drop_incomplete_latest: bool = True,
) -> tuple[pd.DataFrame, ValidationReport]:
    """Validate canonical OHLCV candles without fabricating missing market data.

    Critical failures (causing is_valid=False):
      - Empty dataset or missing canonical columns
      - Non-UTC or naive timestamps
      - Duplicate timestamps
      - Non-chronological timestamps
      - NaN / infinite / non-positive OHLC prices
      - Broken OHLC invariants (high < max(open, close), low > min(open, close), high < low)
      - Negative tick_volume, real_volume, or spread

    Non-fatal diagnostics (recorded transparently in warnings):
      - Incomplete current forming bar (optionally excluded from processed output)
      - Weekend closures vs unexpected intraday/holiday gaps (never forward-filled)
    """
    sym = symbol.upper().strip()
    tf = timeframe.upper().strip()
    if tf not in TIMEFRAME_SECONDS:
        raise ValueError(f"Unsupported timeframe [{tf}] for validation.")

    expected_step = TIMEFRAME_SECONDS[tf]
    reference_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)

    errors: list[str] = []
    warnings: list[str] = []

    if df is None or len(df) == 0:
        report = ValidationReport(
            symbol=sym,
            timeframe=tf,
            is_valid=False,
            input_bar_count=0,
            output_bar_count=0,
            timezone_is_utc=False,
            is_chronological=False,
            out_of_order_count=0,
            duplicate_timestamp_count=0,
            nan_or_inf_count=0,
            invalid_ohlc_count=0,
            negative_volume_or_spread_count=0,
            incomplete_current_candle_detected=False,
            incomplete_current_candle_dropped=False,
            weekend_gap_count=0,
            daily_rollover_gap_count=0,
            unexpected_gap_count=0,
            estimated_missing_bars_non_weekend=0,
            errors=["Dataset contains zero bars."],
        )
        return pd.DataFrame(columns=list(CANONICAL_OHLCV_COLUMNS)), report

    missing_cols = [c for c in CANONICAL_OHLCV_COLUMNS if c not in df.columns]
    if missing_cols:
        errors.append(f"Missing canonical columns: {', '.join(missing_cols)}")
        report = ValidationReport(
            symbol=sym,
            timeframe=tf,
            is_valid=False,
            input_bar_count=int(len(df)),
            output_bar_count=0,
            timezone_is_utc=False,
            is_chronological=False,
            out_of_order_count=0,
            duplicate_timestamp_count=0,
            nan_or_inf_count=0,
            invalid_ohlc_count=0,
            negative_volume_or_spread_count=0,
            incomplete_current_candle_detected=False,
            incomplete_current_candle_dropped=False,
            weekend_gap_count=0,
            daily_rollover_gap_count=0,
            unexpected_gap_count=0,
            estimated_missing_bars_non_weekend=0,
            errors=errors,
        )
        return df.copy(), report

    work = df.copy().reset_index(drop=True)
    input_count = int(len(work))

    # 1. Timezone consistency check
    ts_series = work["timestamp_utc"]
    tz = getattr(ts_series.dtype, "tz", None)
    timezone_is_utc = tz is not None and str(tz).upper() in ("UTC", "DATETIME.TIMEZONE.UTC")
    if not timezone_is_utc:
        errors.append(f"timestamp_utc must be timezone-aware UTC (got dtype={ts_series.dtype}).")

    # 2. NaT / NaN / Inf checks
    price_frame = work[["open", "high", "low", "close"]].to_numpy(dtype=np.float64, copy=False)
    nan_inf_mask = ~np.isfinite(price_frame).all(axis=1) | ts_series.isna().to_numpy()
    nan_or_inf_count = int(nan_inf_mask.sum())
    if nan_or_inf_count > 0:
        errors.append(f"Detected {nan_or_inf_count} bars with NaN, NaT, or infinite values.")

    # 3. Duplicate timestamps
    duplicate_count = int(ts_series.duplicated().sum())
    if duplicate_count > 0:
        errors.append(f"Detected {duplicate_count} duplicate timestamps.")

    # 4. Chronological ordering
    diffs_ns = ts_series.diff().dt.total_seconds().iloc[1:]
    out_of_order_count = int((diffs_ns < 0).sum()) if len(diffs_ns) > 0 else 0
    is_chronological = out_of_order_count == 0
    if not is_chronological:
        errors.append(f"Detected {out_of_order_count} out-of-order timestamp transitions.")

    # 5. OHLC relationship invariants
    o = work["open"].to_numpy(dtype=np.float64, copy=False)
    h = work["high"].to_numpy(dtype=np.float64, copy=False)
    l = work["low"].to_numpy(dtype=np.float64, copy=False)
    c = work["close"].to_numpy(dtype=np.float64, copy=False)

    valid_prices = (
        np.isfinite(o)
        & np.isfinite(h)
        & np.isfinite(l)
        & np.isfinite(c)
        & (o > 0)
        & (h > 0)
        & (l > 0)
        & (c > 0)
        & (h >= l)
        & (h >= np.maximum(o, c))
        & (l <= np.minimum(o, c))
    )
    invalid_ohlc_count = int((~valid_prices).sum())
    if invalid_ohlc_count > 0:
        errors.append(f"Detected {invalid_ohlc_count} bars violating OHLC price invariants.")

    # 6. Non-negative volume & spread
    neg_mask = (work["tick_volume"] < 0) | (work["real_volume"] < 0) | (work["spread"] < 0)
    negative_vol_spread_count = int(neg_mask.sum())
    if negative_vol_spread_count > 0:
        errors.append(f"Detected {negative_vol_spread_count} bars with negative volume or spread.")

    # 7. Incomplete current candle detection (only when timestamps are UTC and non-empty)
    incomplete_detected = False
    incomplete_dropped = False
    if timezone_is_utc and len(work) > 0 and not ts_series.isna().iloc[-1]:
        last_open_ts = pd.Timestamp(work["timestamp_utc"].iloc[-1]).tz_convert("UTC")
        bar_close_ts = last_open_ts + pd.Timedelta(seconds=expected_step)
        if bar_close_ts > pd.Timestamp(reference_now):
            incomplete_detected = True
            if drop_incomplete_latest:
                work = work.iloc[:-1].reset_index(drop=True)
                incomplete_dropped = True
                warnings.append(
                    f"Dropped incomplete forming bar opened at {last_open_ts.isoformat()} (closes {bar_close_ts.isoformat()})."
                )
            else:
                warnings.append(
                    f"Retained incomplete forming bar opened at {last_open_ts.isoformat()} (closes {bar_close_ts.isoformat()})."
                )

    if len(work) == 0:
        errors.append("No completed bars remain after excluding incomplete forming candle.")

    # 8. Gap and missing-candle audit (no silent fabrication!)
    weekend_gap_count = 0
    daily_rollover_gap_count = 0
    unexpected_gaps: list[GapRecord] = []
    if timezone_is_utc and is_chronological and len(work) > 1:
        ts_list = work["timestamp_utc"].tolist()
        for idx in range(1, len(ts_list)):
            prev_ts = pd.Timestamp(ts_list[idx - 1]).tz_convert("UTC")
            curr_ts = pd.Timestamp(ts_list[idx]).tz_convert("UTC")
            gap_sec = int((curr_ts - prev_ts).total_seconds())
            if gap_sec > expected_step:
                missing_bars = max(0, (gap_sec // expected_step) - 1)
                if _is_weekend_rollover_gap(prev_ts, curr_ts, gap_sec):
                    weekend_gap_count += 1
                elif _is_daily_rollover_gap(prev_ts, curr_ts, gap_sec):
                    daily_rollover_gap_count += 1
                else:
                    unexpected_gaps.append(
                        GapRecord(
                            start_utc=prev_ts.isoformat(),
                            end_utc=curr_ts.isoformat(),
                            gap_seconds=gap_sec,
                            estimated_missing_bars=missing_bars,
                            is_weekend_rollover=False,
                            is_daily_rollover=False,
                        )
                    )

    est_missing_non_weekend = sum(g.estimated_missing_bars for g in unexpected_gaps)
    zero_spread_bars = int((work["spread"] == 0).sum()) if len(work) > 0 else 0
    max_spread_pts = int(work["spread"].max()) if len(work) > 0 else 0

    sample_span_days = 0.0
    max_open_gap_pct = 0.0
    open_gaps_over_1pct = 0
    if timezone_is_utc and is_chronological and len(work) > 1:
        span_sec = (
            pd.Timestamp(work["timestamp_utc"].iloc[-1]).tz_convert("UTC")
            - pd.Timestamp(work["timestamp_utc"].iloc[0]).tz_convert("UTC")
        ).total_seconds()
        sample_span_days = round(span_sec / 86400.0, 2)
        prev_close = work["close"].shift(1)
        valid_gap = prev_close > 0
        gap_pct = ((work["open"] - prev_close).abs() / prev_close * 100.0).where(valid_gap).dropna()
        if len(gap_pct) > 0:
            max_open_gap_pct = round(float(gap_pct.max()), 4)
            open_gaps_over_1pct = int((gap_pct > 1.0).sum())

    if daily_rollover_gap_count > 0:
        warnings.append(
            f"Observed {daily_rollover_gap_count} scheduled daily market-rollover maintenance break(s) (21:00–01:00 UTC). Missing bars were NOT fabricated."
        )
    if unexpected_gaps:
        warnings.append(
            f"Observed {len(unexpected_gaps)} non-rollover timestamp gap(s) (~{est_missing_non_weekend} missing bars, e.g. holiday early close or feed gap). Missing bars were NOT fabricated."
        )
    if zero_spread_bars > 0:
        warnings.append(
            f"Observed {zero_spread_bars} bar(s) reporting zero historical spread; simulator falls back to configured instrument default spread on zero-spread bars."
        )
    if 0 < sample_span_days < 180.0:
        warnings.append(
            f"Limited historical sample ({sample_span_days:.1f} days < 180 days): covers few macro regimes and cannot support claims of long-term strategy robustness."
        )

    report = ValidationReport(
        symbol=sym,
        timeframe=tf,
        is_valid=len(errors) == 0,
        input_bar_count=input_count,
        output_bar_count=int(len(work)),
        timezone_is_utc=timezone_is_utc,
        is_chronological=is_chronological,
        out_of_order_count=out_of_order_count,
        duplicate_timestamp_count=duplicate_count,
        nan_or_inf_count=nan_or_inf_count,
        invalid_ohlc_count=invalid_ohlc_count,
        negative_volume_or_spread_count=negative_vol_spread_count,
        incomplete_current_candle_detected=incomplete_detected,
        incomplete_current_candle_dropped=incomplete_dropped,
        weekend_gap_count=weekend_gap_count,
        daily_rollover_gap_count=daily_rollover_gap_count,
        unexpected_gap_count=len(unexpected_gaps),
        estimated_missing_bars_non_weekend=est_missing_non_weekend,
        zero_spread_bar_count=zero_spread_bars,
        max_spread_points=max_spread_pts,
        sample_span_days=sample_span_days,
        max_open_gap_pct=max_open_gap_pct,
        open_gaps_over_1pct_count=open_gaps_over_1pct,
        errors=errors,
        warnings=warnings,
        unexpected_gaps_sample=[asdict(g) for g in unexpected_gaps[:20]],
    )

    return work, report
