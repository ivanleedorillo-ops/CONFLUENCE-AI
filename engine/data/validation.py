"""Rigorous market-data quality validation (never manufactures missing bars)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from engine.config import TIMEFRAME_SECONDS, get_instrument_spec
from engine.data.normalization import CANONICAL_OHLCV_COLUMNS


@dataclass
class GapRecord:
    start_utc: str
    end_utc: str
    gap_seconds: int
    estimated_missing_bars: int
    is_weekend_rollover: bool
    is_daily_rollover: bool = False
    is_holiday_closure: bool = False
    gap_category: str = "unexplained"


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


def _is_major_market_holiday_gap(prev_ts: pd.Timestamp, curr_ts: pd.Timestamp, gap_seconds: int) -> bool:
    """Detect scheduled major global FX / Spot Gold holiday closures (Christmas, New Year, Good Friday, US market holidays).

    Conservative classification: only matches well-known recurring market closure dates so true intraday
    broker feed outages are still classified as unexplained gaps.
    """
    if gap_seconds <= 0 or gap_seconds > 120 * 3600:
        return False

    # Fixed annual global market closure date windows (month, day)
    fixed_holidays = {
        (12, 24), (12, 25), (12, 26),  # Christmas
        (12, 31), (1, 1), (1, 2),      # New Year
        (7, 4), (7, 5),                # US Independence Day early close (metals)
    }
    # Check any calendar date spanned between prev_ts and curr_ts (inclusive)
    cur_date = prev_ts.date()
    end_date = curr_ts.date()
    span_days = (end_date - cur_date).days
    if span_days <= 5:
        d = cur_date
        while d <= end_date:
            if (d.month, d.day) in fixed_holidays:
                return True
            # Good Friday (always a Friday in March or April with multi-hour/full-day closure >= 6h)
            if d.weekday() == 4 and d.month in (3, 4) and gap_seconds >= 6 * 3600:
                # Verify against Anonymous Gregorian Easter algorithm
                y = d.year
                a = y % 19
                b = y // 100
                c = y % 100
                dd = b // 4
                e = b % 4
                f = (b + 8) // 25
                g = (b - f + 1) // 3
                h = (19 * a + b - dd - g + 15) % 30
                i = c // 4
                k = c % 4
                l = (32 + 2 * e + 2 * i - h - k) % 7
                m = (a + 11 * h + 22 * l) // 451
                month = (h + l - 7 * m + 114) // 31
                day = ((h + l - 7 * m + 114) % 31) + 1
                easter = pd.Timestamp(year=y, month=month, day=day).date()
                good_friday = easter - pd.Timedelta(days=2)
                if d == good_friday:
                    return True
            # US Thanksgiving (4th Thursday of November) early metals close
            if d.month == 11 and d.weekday() == 3 and 22 <= d.day <= 28 and gap_seconds >= 3 * 3600:
                return True
            # US Memorial Day (last Monday of May), Labor Day (first Monday of September), MLK/Presidents Day metals early close
            if d.weekday() == 0 and gap_seconds >= 3 * 3600:
                if (d.month == 5 and d.day >= 25) or (d.month == 9 and d.day <= 7):
                    return True
                if (d.month == 1 and 15 <= d.day <= 21) or (d.month == 2 and 15 <= d.day <= 21):
                    return True
            d = d + pd.Timedelta(days=1)
    return False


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


def evaluate_historical_quality(
    df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    raw_df: pd.DataFrame | None = None,
    symbol_spec: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
    drop_incomplete_latest: bool = True,
    protected_cutoff_utc: str | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """V1.5 Historical Data Quality Engine (Sections 13 & 14).

    Separates fatal integrity errors (triggering quarantine) from non-fatal warnings,
    classifies gaps into weekend/holiday/daily_rollover/unexplained without fabricating bars,
    audits spread & transaction-cost integrity without discarding valid extreme spikes,
    verifies broker symbol metadata against config/instruments.json, and emits administrative-only
    yearly quality summaries respecting protected-period redaction.
    """
    sym = symbol.upper().strip()
    tf = timeframe.upper().strip()
    work, base_report = validate_ohlcv(
        df,
        symbol=sym,
        timeframe=tf,
        now_utc=now_utc,
        drop_incomplete_latest=drop_incomplete_latest,
    )
    base_dict = base_report.to_dict()
    fatal_errors: list[str] = list(base_report.errors)
    warnings: list[str] = list(base_report.warnings)

    # 1. Instrument metadata consistency check (Section 13 & 14)
    metadata_audit: dict[str, Any] = {
        "checked": False,
        "consistent": True,
        "mismatches": [],
        "configured_spec": None,
        "broker_spec": symbol_spec,
    }
    configured_spec = None
    try:
        configured_spec = get_instrument_spec(sym)
        metadata_audit["configured_spec"] = {
            "digits": configured_spec.digits,
            "point": configured_spec.point,
            "contract_size": configured_spec.contract_size,
            "tick_size": configured_spec.tick_size,
            "tick_value": configured_spec.tick_value,
            "profit_currency": configured_spec.profit_currency,
            "default_spread_points": configured_spec.default_spread_points,
            "default_slippage_points": configured_spec.default_slippage_points,
            "commission_per_lot_round_turn": configured_spec.commission_per_lot_round_turn,
        }
    except KeyError:
        warnings.append(f"Instrument [{sym}] not yet in config/instruments.json; metadata cross-check skipped.")

    if configured_spec is not None and symbol_spec is not None:
        metadata_audit["checked"] = True
        mismatches: list[str] = []
        checks = [
            ("digits", int(symbol_spec.get("digits", -1)), configured_spec.digits, 0.0),
            ("point", float(symbol_spec.get("point", 0.0)), configured_spec.point, 1e-12),
            ("contract_size", float(symbol_spec.get("contract_size", 0.0)), configured_spec.contract_size, 1e-6),
            ("tick_size", float(symbol_spec.get("tick_size", 0.0)), configured_spec.tick_size, 1e-12),
            ("tick_value", float(symbol_spec.get("tick_value", 0.0)), configured_spec.tick_value, 1e-6),
        ]
        for field_name, actual_val, expected_val, tol in checks:
            if abs(float(actual_val) - float(expected_val)) > tol:
                mismatches.append(f"{field_name}: broker={actual_val} vs configured={expected_val}")
        broker_ccy = str(symbol_spec.get("currency_profit", "")).upper().strip()
        if broker_ccy and broker_ccy != configured_spec.profit_currency.upper():
            mismatches.append(f"profit_currency: broker={broker_ccy} vs configured={configured_spec.profit_currency}")

        if mismatches:
            metadata_audit["consistent"] = False
            metadata_audit["mismatches"] = mismatches
            fatal_errors.append(
                f"Instrument metadata mismatch for {sym}: {'; '.join(mismatches)}"
            )

    # 2. Four-category gap classification (weekend / holiday / daily rollover / unexplained)
    expected_step = TIMEFRAME_SECONDS[tf]
    gap_counts = {
        "weekend_gap_count": 0,
        "holiday_gap_count": 0,
        "daily_rollover_gap_count": 0,
        "unexplained_gap_count": 0,
    }
    gap_missing_bars = {
        "holiday_missing_bars": 0,
        "unexplained_missing_bars": 0,
    }
    holiday_gaps_sample: list[dict[str, Any]] = []
    unexplained_gaps_sample: list[dict[str, Any]] = []
    yearly_gap_map: dict[int, dict[str, int]] = {}

    if base_report.timezone_is_utc and base_report.is_chronological and len(work) > 1:
        ts_list = work["timestamp_utc"].tolist()
        for idx in range(1, len(ts_list)):
            prev_ts = pd.Timestamp(ts_list[idx - 1]).tz_convert("UTC")
            curr_ts = pd.Timestamp(ts_list[idx]).tz_convert("UTC")
            gap_sec = int((curr_ts - prev_ts).total_seconds())
            if gap_sec <= expected_step:
                continue
            missing_bars = max(0, (gap_sec // expected_step) - 1)
            yr = int(curr_ts.year)
            y_entry = yearly_gap_map.setdefault(
                yr, {"weekend": 0, "holiday": 0, "daily_rollover": 0, "unexplained": 0}
            )
            if _is_weekend_rollover_gap(prev_ts, curr_ts, gap_sec):
                gap_counts["weekend_gap_count"] += 1
                y_entry["weekend"] += 1
            elif _is_major_market_holiday_gap(prev_ts, curr_ts, gap_sec):
                gap_counts["holiday_gap_count"] += 1
                gap_missing_bars["holiday_missing_bars"] += missing_bars
                y_entry["holiday"] += 1
                if len(holiday_gaps_sample) < 20:
                    holiday_gaps_sample.append(
                        {
                            "start_utc": prev_ts.isoformat(),
                            "end_utc": curr_ts.isoformat(),
                            "gap_seconds": gap_sec,
                            "estimated_missing_bars": missing_bars,
                            "gap_category": "holiday",
                        }
                    )
            elif _is_daily_rollover_gap(prev_ts, curr_ts, gap_sec):
                gap_counts["daily_rollover_gap_count"] += 1
                y_entry["daily_rollover"] += 1
            else:
                gap_counts["unexplained_gap_count"] += 1
                gap_missing_bars["unexplained_missing_bars"] += missing_bars
                y_entry["unexplained"] += 1
                if len(unexplained_gaps_sample) < 25:
                    unexplained_gaps_sample.append(
                        {
                            "start_utc": prev_ts.isoformat(),
                            "end_utc": curr_ts.isoformat(),
                            "gap_seconds": gap_sec,
                            "estimated_missing_bars": missing_bars,
                            "gap_category": "unexplained",
                        }
                    )

    # 3. Spread & transaction-cost integrity (Section 14) — never drops valid extreme spreads
    missing_spread_raw_count = 0
    spread_column_present_in_raw = True
    if raw_df is not None:
        if "spread" not in raw_df.columns:
            spread_column_present_in_raw = False
            missing_spread_raw_count = int(len(raw_df))
        else:
            missing_spread_raw_count = int(pd.to_numeric(raw_df["spread"], errors="coerce").isna().sum())

    total_bars = int(len(work))
    default_spread_pts = float(configured_spec.default_spread_points) if configured_spec else 15.0
    extreme_threshold_pts = max(50.0, default_spread_pts * 5.0)
    point_size = float(configured_spec.point) if configured_spec else 0.0
    contract_size = float(configured_spec.contract_size) if configured_spec else 0.0
    usd_per_point_per_lot = round(point_size * contract_size, 6)

    spread_series = work["spread"].astype("float64") if total_bars > 0 else pd.Series(dtype="float64")
    zero_spread_count = int((spread_series == 0).sum()) if total_bars > 0 else 0
    positive_spread_count = int((spread_series > 0).sum()) if total_bars > 0 else 0
    extreme_mask = spread_series >= extreme_threshold_pts if total_bars > 0 else pd.Series(dtype=bool)
    extreme_spread_count = int(extreme_mask.sum()) if total_bars > 0 else 0

    rollover_extreme_count = 0
    intraday_extreme_count = 0
    if total_bars > 0 and extreme_spread_count > 0 and base_report.timezone_is_utc:
        hours = work["timestamp_utc"].dt.hour
        in_rollover = hours.isin([21, 22, 23, 0, 1])
        rollover_extreme_count = int((extreme_mask & in_rollover).sum())
        intraday_extreme_count = int((extreme_mask & (~in_rollover)).sum())

    if not spread_column_present_in_raw or missing_spread_raw_count == total_bars:
        spread_quality_grade = "missing_spread_column"
    elif zero_spread_count == total_bars and total_bars > 0:
        spread_quality_grade = "all_zero_fallback_required"
    elif zero_spread_count > 0:
        spread_quality_grade = "partial_zero_fallback_required"
    elif extreme_spread_count > 0:
        spread_quality_grade = "recorded_with_extreme_observations"
    else:
        spread_quality_grade = "complete_recorded"

    spread_integrity: dict[str, Any] = {
        "spread_quality_grade": spread_quality_grade,
        "spread_column_present_in_raw": spread_column_present_in_raw,
        "missing_spread_bar_count": missing_spread_raw_count,
        "zero_spread_bar_count": zero_spread_count,
        "zero_spread_pct": round((zero_spread_count / total_bars) * 100.0, 2) if total_bars > 0 else 0.0,
        "positive_spread_bar_count": positive_spread_count,
        "extreme_spread_threshold_points": extreme_threshold_pts,
        "extreme_spread_bar_count": extreme_spread_count,
        "rollover_window_extreme_spread_count": rollover_extreme_count,
        "intraday_extreme_spread_count": intraday_extreme_count,
        "extreme_observations_preserved": True,
        "configured_fallback_spread_points": default_spread_pts,
        "fallback_applied_in_simulator_on_zero_spread": True,
        "point_size": point_size,
        "contract_size": contract_size,
        "usd_per_point_per_lot": usd_per_point_per_lot,
        "fallback_spread_usd_per_lot": round(default_spread_pts * usd_per_point_per_lot, 4),
        "simulated_commission_per_lot_usd": (
            float(configured_spec.commission_per_lot_round_turn) if configured_spec else None
        ),
        "commission_is_simulated_assumption": True,
        "administrative_quality_only": True,
        "recorded_distribution_admin_only": (
            {
                "min_points": int(spread_series.min()),
                "median_points": float(spread_series.median()),
                "p95_points": round(float(spread_series.quantile(0.95)), 2),
                "p99_points": round(float(spread_series.quantile(0.99)), 2),
                "max_points": int(spread_series.max()),
                "max_spread_usd_per_lot": round(float(spread_series.max()) * usd_per_point_per_lot, 4),
            }
            if total_bars > 0
            else None
        ),
    }

    # 4. Price discontinuity audit (preserved, never altered)
    discontinuity_audit: dict[str, Any] = {
        "max_open_gap_pct": base_report.max_open_gap_pct,
        "open_gaps_over_1pct_count": base_report.open_gaps_over_1pct_count,
        "open_gaps_over_2pct_count": 0,
        "max_intrabar_range_pct": 0.0,
        "extreme_bars_preserved": True,
    }
    if base_report.timezone_is_utc and base_report.is_chronological and len(work) > 1:
        prev_close = work["close"].shift(1)
        gap_pct = ((work["open"] - prev_close).abs() / prev_close * 100.0).where(prev_close > 0).dropna()
        if len(gap_pct) > 0:
            discontinuity_audit["open_gaps_over_2pct_count"] = int((gap_pct > 2.0).sum())
        intrabar_pct = ((work["high"] - work["low"]) / work["open"] * 100.0).where(work["open"] > 0).dropna()
        if len(intrabar_pct) > 0:
            discontinuity_audit["max_intrabar_range_pct"] = round(float(intrabar_pct.max()), 4)

    # 5. Yearly quality summaries (administrative-only, respecting protected_cutoff_utc redaction)
    yearly_summaries: list[dict[str, Any]] = []
    protected_ts = (
        pd.Timestamp(protected_cutoff_utc).tz_convert("UTC")
        if protected_cutoff_utc
        else None
    )
    if base_report.timezone_is_utc and total_bars > 0:
        years = sorted(int(y) for y in work["timestamp_utc"].dt.year.unique())
        for yr in years:
            sub_df = work.loc[work["timestamp_utc"].dt.year == yr]
            yr_start = pd.Timestamp(sub_df["timestamp_utc"].iloc[0]).tz_convert("UTC")
            yr_end = pd.Timestamp(sub_df["timestamp_utc"].iloc[-1]).tz_convert("UTC")
            overlaps_protected = bool(protected_ts is not None and yr_end >= protected_ts)
            y_gaps = yearly_gap_map.get(yr, {"weekend": 0, "holiday": 0, "daily_rollover": 0, "unexplained": 0})
            sub_spread = sub_df["spread"].astype("float64")
            entry: dict[str, Any] = {
                "year": yr,
                "bar_count": int(len(sub_df)),
                "period_start_utc": yr_start.isoformat(),
                "period_end_utc": yr_end.isoformat(),
                "weekend_gaps": y_gaps["weekend"],
                "holiday_gaps": y_gaps["holiday"],
                "daily_rollover_gaps": y_gaps["daily_rollover"],
                "unexplained_gaps": y_gaps["unexplained"],
                "zero_spread_bars": int((sub_spread == 0).sum()),
                "extreme_spread_bars": int((sub_spread >= extreme_threshold_pts).sum()),
                "overlaps_protected_partition": overlaps_protected,
                "administrative_quality_only": True,
            }
            if not overlaps_protected:
                entry["median_spread_points"] = float(sub_spread.median())
                entry["max_spread_points"] = int(sub_spread.max())
            else:
                entry["distribution_stats_redacted"] = True
            yearly_summaries.append(entry)

    is_valid = len(fatal_errors) == 0
    quarantine_required = not is_valid
    quality_status = (
        "quarantined"
        if quarantine_required
        else ("validated_with_warnings" if len(warnings) > 0 else "validated")
    )

    quality_report: dict[str, Any] = {
        "schema_version": "v1.5",
        "symbol": sym,
        "timeframe": tf,
        "evaluated_at_utc": (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
        "is_valid": is_valid,
        "quality_status": quality_status,
        "quarantine_required": quarantine_required,
        "quarantine_reason": "; ".join(fatal_errors) if quarantine_required else None,
        "fatal_errors": fatal_errors,
        "warnings": warnings,
        "missing_bars_fabricated": False,
        "prices_forward_filled": False,
        "base_validation": base_dict,
        "gap_classification": {
            **gap_counts,
            **gap_missing_bars,
            "holiday_gaps_sample": holiday_gaps_sample,
            "unexplained_gaps_sample": unexplained_gaps_sample,
        },
        "spread_integrity": spread_integrity,
        "discontinuity_audit": discontinuity_audit,
        "instrument_metadata_audit": metadata_audit,
        "yearly_summaries": yearly_summaries,
        "administrative_quality_only": True,
        "exclude_from_agent_holdout_context": True,
    }

    return work, quality_report
