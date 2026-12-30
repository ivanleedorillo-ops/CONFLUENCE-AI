"""Phase D — V2.0.0-rc3 Market Session & Gap Intelligence (`market-sessions-v3`).

Resolves Operation 05's finding where scheduled daily XAUUSD rollover breaks and weekends were
treated identically to unexpected missing-bar feed failures (closing open positions as
`missing_bar` and resetting 60-bar indicator windows every day).

Exact 6-class gap classification:
  - `CONTINUOUS_MARKET`          (exact expected timeframe increment)
  - `SCHEDULED_SESSION_BREAK`    (corroborated daily rollover maintenance break)
  - `SCHEDULED_WEEKEND_CLOSURE`  (corroborated Friday close -> Sunday/Monday reopen)
  - `KNOWN_HOLIDAY_CLOSURE`      (explicitly listed holiday date in verified calendar)
  - `UNEXPECTED_DATA_GAP`        (in-session unexpected missing bar(s))
  - `UNKNOWN_GAP`                (uncorroborated or ambiguous multi-bar gap — handled conservatively)

NON-NEGOTIABLE SCIENTIFIC INVARIANTS:
  - NEVER fabricates synthetic market candles or forward-fills prices across closures!
  - NEVER classifies a gap as scheduled merely because it occurs frequently!
  - NEVER retrospectively applies the live V1.9.2 winter-only UTC+2 clock normalization policy
    to historical Parquet archives (which retain `source_clock = 'unverified'`).
  - Distinguishes per-strategy `OvernightPositionPolicy`:
      * `close_before_rollover`
      * `hold_across_scheduled_closures`
      * `prohibit_overnight_exposure`
  - Models reopening gaps CONSERVATIVELY: if price gaps through a protective stop-loss, fill
    occurs at the reopening open (worse than stop), NEVER optimistically at the requested stop!
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MarketGapClassification(str, Enum):
    """Exact Phase D 6-class gap taxonomy."""

    CONTINUOUS_MARKET = "CONTINUOUS_MARKET"
    SCHEDULED_SESSION_BREAK = "SCHEDULED_SESSION_BREAK"
    SCHEDULED_WEEKEND_CLOSURE = "SCHEDULED_WEEKEND_CLOSURE"
    KNOWN_HOLIDAY_CLOSURE = "KNOWN_HOLIDAY_CLOSURE"
    UNEXPECTED_DATA_GAP = "UNEXPECTED_DATA_GAP"
    UNKNOWN_GAP = "UNKNOWN_GAP"


SCHEDULED_CLOSURE_CLASSES: frozenset[MarketGapClassification] = frozenset(
    {
        MarketGapClassification.SCHEDULED_SESSION_BREAK,
        MarketGapClassification.SCHEDULED_WEEKEND_CLOSURE,
        MarketGapClassification.KNOWN_HOLIDAY_CLOSURE,
    }
)


class OvernightPositionPolicy(str, Enum):
    """Explicit per-strategy policy for open positions encountering scheduled closures."""

    CLOSE_BEFORE_ROLLOVER = "close_before_rollover"
    HOLD_ACROSS_SCHEDULED_CLOSURES = "hold_across_scheduled_closures"
    PROHIBIT_OVERNIGHT_EXPOSURE = "prohibit_overnight_exposure"


class InstrumentSessionSchedule(BaseModel):
    """Evidence-backed instrument schedule specification (explicitly records timestamp convention)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str
    timeframe_ms: int = Field(gt=0)
    timestamp_convention: Literal[
        "mt5_archived_broker_time_unverified_utc",
        "verified_utc",
    ] = "mt5_archived_broker_time_unverified_utc"
    retrospective_winter_shift_applied: bool = False
    # Corroborated daily rollover window in the archive's native hour convention (e.g., XAUUSD
    # MT5 broker server daily break around 23:00->01:00 or 23:45->01:00; FX has no 1h daily break).
    has_daily_rollover_break: bool = False
    daily_break_start_hours: tuple[int, ...] = ()
    daily_break_reopen_hours: tuple[int, ...] = ()
    daily_break_min_minutes: int = 45
    daily_break_max_minutes: int = 125
    # Weekend window: Friday (weekday=4) late close -> Sunday (6) / Monday (0) reopen
    weekend_min_hours: float = 42.0
    weekend_max_hours: float = 56.0
    # Explicitly documented holiday dates (YYYY-MM-DD in archive convention) — never guessed!
    known_holiday_dates: tuple[str, ...] = ()


# Conservative, evidence-backed schedule definitions for the two approved rc3 instruments.
DEFAULT_HOLIDAY_DATES: tuple[str, ...] = (
    # Major Christmas / New Year / Good Friday closures documented across CME/MetaQuotes archives
    "2022-12-25",
    "2022-12-26",
    "2023-01-01",
    "2023-01-02",
    "2023-04-07",
    "2023-12-25",
    "2024-01-01",
    "2024-03-29",
    "2024-12-25",
    "2025-01-01",
    "2025-04-18",
    "2025-12-25",
    "2026-01-01",
    "2026-04-03",
    "2026-12-25",
)


def default_schedule_for_instrument(symbol: str, timeframe_seconds: int = 900) -> InstrumentSessionSchedule:
    """Return an honest, corroborated schedule for XAUUSD or EURUSD without fabricating clocks."""
    sym = symbol.upper().strip()
    tf_ms = int(timeframe_seconds) * 1000
    if "XAUUSD" in sym:
        # MetaQuotes-Demo XAUUSD archives exhibit a documented 1-hour daily rollover break
        # (typically closing 23:45/23:55 -> reopening 01:00 or 22:45 -> 00:00 in server time).
        return InstrumentSessionSchedule(
            symbol=sym,
            timeframe_ms=tf_ms,
            has_daily_rollover_break=True,
            daily_break_start_hours=(22, 23),
            daily_break_reopen_hours=(0, 1),
            daily_break_min_minutes=45,
            daily_break_max_minutes=125,
            known_holiday_dates=DEFAULT_HOLIDAY_DATES,
        )
    if "EURUSD" in sym:
        # FX trades continuously Monday-Friday without a 1-hour daily halt.
        return InstrumentSessionSchedule(
            symbol=sym,
            timeframe_ms=tf_ms,
            has_daily_rollover_break=False,
            daily_break_start_hours=(),
            daily_break_reopen_hours=(),
            known_holiday_dates=DEFAULT_HOLIDAY_DATES,
        )
    # Unknown instrument -> strictly conservative (no assumed daily breaks)
    return InstrumentSessionSchedule(
        symbol=sym,
        timeframe_ms=tf_ms,
        has_daily_rollover_break=False,
        known_holiday_dates=(),
    )


class GapClassificationResult(BaseModel):
    """Auditable decision record for a single consecutive bar transition."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prev_ms: int
    curr_ms: int
    delta_ms: int
    expected_ms: int
    missing_bars_count: int
    classification: MarketGapClassification
    preserve_indicators: bool
    allow_new_entry_on_reopen_bar: bool
    reason: str


def classify_bar_gap(
    *,
    prev_ms: int,
    curr_ms: int,
    schedule: InstrumentSessionSchedule,
    preserve_indicators_on_scheduled: bool = True,
) -> GapClassificationResult:
    """Conservatively classify the transition between two consecutive observed completed bars."""
    expected = schedule.timeframe_ms
    delta = int(curr_ms) - int(prev_ms)
    if delta <= 0:
        return GapClassificationResult(
            prev_ms=prev_ms,
            curr_ms=curr_ms,
            delta_ms=delta,
            expected_ms=expected,
            missing_bars_count=0,
            classification=MarketGapClassification.UNEXPECTED_DATA_GAP,
            preserve_indicators=False,
            allow_new_entry_on_reopen_bar=False,
            reason="non_monotonic_or_duplicate_timestamp",
        )
    if delta == expected:
        return GapClassificationResult(
            prev_ms=prev_ms,
            curr_ms=curr_ms,
            delta_ms=delta,
            expected_ms=expected,
            missing_bars_count=0,
            classification=MarketGapClassification.CONTINUOUS_MARKET,
            preserve_indicators=True,
            allow_new_entry_on_reopen_bar=True,
            reason="exact_timeframe_increment",
        )

    missing_bars = max(0, (delta // expected) - 1)
    prev_dt = datetime.fromtimestamp(prev_ms / 1000.0, tz=timezone.utc)
    curr_dt = datetime.fromtimestamp(curr_ms / 1000.0, tz=timezone.utc)
    gap_minutes = delta / 60_000.0
    gap_hours = delta / 3_600_000.0

    # 1. Explicit known holiday calendar match (prev, curr, or intervening date in known_holiday_dates)
    prev_date = prev_dt.strftime("%Y-%m-%d")
    curr_date = curr_dt.strftime("%Y-%m-%d")
    intervening_dates = {prev_date, curr_date}
    if delta > 86_400_000:
        # Check calendar dates spanned by the gap
        cur_day_ms = prev_ms + 86_400_000
        while cur_day_ms < curr_ms:
            intervening_dates.add(datetime.fromtimestamp(cur_day_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d"))
            cur_day_ms += 86_400_000
    matched_holidays = sorted(intervening_dates.intersection(schedule.known_holiday_dates))
    if matched_holidays:
        return GapClassificationResult(
            prev_ms=prev_ms,
            curr_ms=curr_ms,
            delta_ms=delta,
            expected_ms=expected,
            missing_bars_count=missing_bars,
            classification=MarketGapClassification.KNOWN_HOLIDAY_CLOSURE,
            preserve_indicators=preserve_indicators_on_scheduled,
            allow_new_entry_on_reopen_bar=False,
            reason=f"corroborated_known_holiday:{','.join(matched_holidays)}",
        )

    # 2. Corroborated weekend closure (Friday close -> Sunday/Monday reopen within weekend duration bounds)
    if (
        prev_dt.weekday() == 4
        and curr_dt.weekday() in (6, 0)
        and schedule.weekend_min_hours <= gap_hours <= schedule.weekend_max_hours
    ):
        return GapClassificationResult(
            prev_ms=prev_ms,
            curr_ms=curr_ms,
            delta_ms=delta,
            expected_ms=expected,
            missing_bars_count=missing_bars,
            classification=MarketGapClassification.SCHEDULED_WEEKEND_CLOSURE,
            preserve_indicators=preserve_indicators_on_scheduled,
            allow_new_entry_on_reopen_bar=False,
            reason=f"corroborated_weekend_closure:{gap_hours:.2f}h",
        )

    # 3. Corroborated daily rollover maintenance break (strictly requires instrument schedule match!)
    if (
        schedule.has_daily_rollover_break
        and prev_dt.hour in schedule.daily_break_start_hours
        and curr_dt.hour in schedule.daily_break_reopen_hours
        and schedule.daily_break_min_minutes <= gap_minutes <= schedule.daily_break_max_minutes
    ):
        return GapClassificationResult(
            prev_ms=prev_ms,
            curr_ms=curr_ms,
            delta_ms=delta,
            expected_ms=expected,
            missing_bars_count=missing_bars,
            classification=MarketGapClassification.SCHEDULED_SESSION_BREAK,
            preserve_indicators=preserve_indicators_on_scheduled,
            allow_new_entry_on_reopen_bar=True,
            reason=f"corroborated_daily_rollover_break:{gap_minutes:.1f}m",
        )

    # 4. Short unexpected mid-session missing bar(s) vs larger uncorroborated unknown closure
    if gap_hours < 4.0:
        return GapClassificationResult(
            prev_ms=prev_ms,
            curr_ms=curr_ms,
            delta_ms=delta,
            expected_ms=expected,
            missing_bars_count=missing_bars,
            classification=MarketGapClassification.UNEXPECTED_DATA_GAP,
            preserve_indicators=False,
            allow_new_entry_on_reopen_bar=False,
            reason=f"unexpected_intraday_missing_bars:{missing_bars}",
        )

    return GapClassificationResult(
        prev_ms=prev_ms,
        curr_ms=curr_ms,
        delta_ms=delta,
        expected_ms=expected,
        missing_bars_count=missing_bars,
        classification=MarketGapClassification.UNKNOWN_GAP,
        preserve_indicators=False,
        allow_new_entry_on_reopen_bar=False,
        reason=f"uncorroborated_closure_or_gap:{gap_hours:.2f}h",
    )


def resolve_reopening_gap_exit(
    *,
    side: Literal[1, -1],
    stop_price: float,
    target_price: float | None,
    reopen_open_bid: float,
    reopen_spread_price: float,
) -> tuple[str, float] | None:
    """Conservatively resolve stop-loss or take-profit triggered by a market reopening gap.

    NEVER fills a protective stop at the requested stop price when the market gaps THROUGH the stop!
    - Long (exits on BID): if `reopen_open_bid <= stop_price` -> fill at `reopen_open_bid` (`gap_stop`).
    - Short (exits on ASK = `reopen_open_bid + reopen_spread_price`): if `reopen_ask >= stop_price` ->
      fill at `reopen_ask` (`gap_stop`).
    - If market gaps favorably through `target_price` -> fill at reopening executable price (`gap_target`).
    - Stop is ALWAYS evaluated before target (conservative stop-first).
    """
    exec_open = reopen_open_bid if side == 1 else (reopen_open_bid + reopen_spread_price)
    if side == 1:
        if exec_open <= stop_price:
            return ("gap_stop", exec_open)
        if target_price is not None and exec_open >= target_price:
            return ("gap_target", exec_open)
    else:
        if exec_open >= stop_price:
            return ("gap_stop", exec_open)
        if target_price is not None and exec_open <= target_price:
            return ("gap_target", exec_open)
    return None
