"""V2.1.1 — Strictly Read-Only Real-Time Operational Chart Pipeline for XAUUSD.

NON-NEGOTIABLE ARCHITECTURE & SAFETY INVARIANTS:
- Read-only visualization layer ONLY. Strictly isolated from broker execution, strategy mutation,
  deterministic backtesting, research memory, and sealed holdout archives.
- MetaTrader 5 (via `MT5ReadOnlyAdapter` ONLY) is the sole authoritative operational market source.
- Writes ONLY ephemeral operational visualization buffers inside `<data_root>/chart_buffer/`.
  NEVER writes into `market_data/`, `research_memory/`, `checkpoints/`, `experiments/`, or `forward/`.
- NEVER fabricates candles, NEVER simulates price ticks, NEVER uses Ask prices to build Bid-based
  OHLC candles, NEVER fabricates trade volume from price changes, and NEVER bypasses clock quarantine.
- Context-bound cache invalidation prevents cross-account or cross-server candle mixing.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import signal
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from agents.process_lock import WorkerLockManager
from engine.adapters.mt5_readonly import (
    ALLOWED_OPERATIONAL_CHART_SYMBOLS,
    ALLOWED_OPERATIONAL_CHART_TIMEFRAMES,
    MT5ReadOnlyAdapter,
    MT5ReadOnlyError,
)
from engine.config import TIMEFRAME_SECONDS
from engine.execution.clock_normalizer import (
    WinterClockPolicyAuthorizationStore,
    evaluate_winter_only_bounded_policy,
    load_fresh_windows_clock_evidence,
    validate_windows_clock_evidence,
)
from engine.storage import ResearchStorage

CHART_BUFFER_SCHEMA_VERSION = "v2.1.1-chart-feed"
CHART_BUFFER_REL_DIR = Path("chart_buffer")
ALLOWED_CHART_SYMBOLS: tuple[str, ...] = ALLOWED_OPERATIONAL_CHART_SYMBOLS
ALLOWED_CHART_TIMEFRAMES: tuple[str, ...] = ALLOWED_OPERATIONAL_CHART_TIMEFRAMES

DEFAULT_INITIAL_BAR_COUNT = 400
MAX_INITIAL_BAR_COUNT = 1000
MAX_HISTORY_PAGE_LIMIT = 500
MAX_TOTAL_OPERATIONAL_HISTORY_BARS = 5000

FEED_STATUS_DISPLAY: dict[str, str] = {
    "LIVE": "Live market",
    "DELAYED": "Delayed prices",
    "MARKET_CLOSED": "Market closed",
    "MAINTENANCE": "Market maintenance",
    "STALE": "Market data outdated",
    "DISCONNECTED": "MT5 disconnected",
    "CLOCK_UNVERIFIED": "Market time unverified",
    "HISTORICAL_ONLY": "Historical chart",
    "LOADING": "Loading market data",
    "UNAVAILABLE": "Market data unavailable",
}

CHART_SAFETY_ISOLATION: dict[str, Any] = {
    "chart_forming_candle_display": "permitted_when_valid",
    "forming_candle_strategy_input": "prohibited",
    "chart_to_broker_execution": "prohibited",
    "chart_to_strategy_mutation": "prohibited",
    "chart_to_research_memory": "prohibited",
    "sealed_holdout_archive_access": "prohibited",
    "read_only_mt5_only": True,
}


class ChartDaemonLock(WorkerLockManager):
    LOCK_REL_PATH = Path("chart_buffer/chart_daemon.lock")


def validate_chart_symbol(symbol: str) -> str:
    sym = str(symbol or "").upper().strip()
    if sym not in ALLOWED_CHART_SYMBOLS:
        raise ValueError(f"Unsupported chart symbol [{sym}]. Allowed: {', '.join(ALLOWED_CHART_SYMBOLS)}")
    return sym


def validate_chart_timeframe(timeframe: str) -> str:
    tf = str(timeframe or "").upper().strip()
    if tf not in ALLOWED_CHART_TIMEFRAMES:
        raise ValueError(f"Unsupported chart timeframe [{tf}]. Allowed: {', '.join(ALLOWED_CHART_TIMEFRAMES)}")
    return tf


def build_chart_context_id(
    *,
    account_fingerprint: str,
    broker_server: str,
    terminal_identity: str,
    symbol: str,
    digits: int,
    chart_mode: int,
    connection_generation: int,
) -> str:
    raw = (
        f"{account_fingerprint}|{broker_server.strip().lower()}|"
        f"{terminal_identity.strip().lower()}|{symbol.upper().strip()}|"
        f"{int(digits)}|{int(chart_mode)}|{int(connection_generation)}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _is_metaquotes_xauusd_daily_maintenance_utc(now_utc: datetime, broker_server: str, symbol: str) -> bool:
    """Documented MetaQuotes-Demo XAUUSD daily rollover/maintenance window (21:00–22:05 UTC Mon–Thu)."""
    if "metaquotes-demo" not in broker_server.strip().lower() or symbol.upper().strip() != "XAUUSD":
        return False
    wd = now_utc.weekday()  # Mon=0 .. Sun=6
    if wd not in (0, 1, 2, 3):
        return False
    mins = now_utc.hour * 60 + now_utc.minute
    return (21 * 60) <= mins <= (22 * 60 + 5)


def _is_metaquotes_xauusd_weekend_closed_utc(now_utc: datetime, broker_server: str, symbol: str) -> bool:
    """Documented MetaQuotes-Demo XAUUSD weekend closure (Fri >= 21:00 UTC through Sun < 22:00 UTC)."""
    if "metaquotes-demo" not in broker_server.strip().lower() or symbol.upper().strip() != "XAUUSD":
        return False
    wd = now_utc.weekday()
    if wd == 4 and now_utc.hour >= 21:
        return True
    if wd == 5:
        return True
    if wd == 6 and now_utc.hour < 22:
        return True
    return False


def evaluate_chart_clock_context(
    *,
    storage: ResearchStorage,
    broker_server: str,
    account_fingerprint: str,
    terminal_identity: str,
    connected: bool,
    raw_quote_time_msc: int | None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate active winter clock policy strictly without bypassing quarantine or double-normalizing."""
    now_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    policy_store = WinterClockPolicyAuthorizationStore(storage.root)
    eff_policy = policy_store.load_effective_policy(now_utc=now_dt)
    wc_ev, wc_age = load_fresh_windows_clock_evidence(
        storage.root,
        max_age_seconds=eff_policy.max_clock_evidence_age_seconds,
        max_future_skew_seconds=2.0,
        now_utc=now_dt,
    )
    wc_val = validate_windows_clock_evidence(wc_ev, max_ntp_offset_seconds=1.0)
    windows_sync_ok = bool(wc_val.get("windows_time_synchronized"))
    ntp_ok = bool(wc_val.get("ntp_offsets_within_1s"))

    winter_eval: dict[str, Any] | None = None
    clock_integrity_verified = False
    applied_offset_seconds: int | None = None
    quote_age_seconds: float | None = None
    normalized_quote_utc: str | None = None
    blockers: list[str] = []

    if not eff_policy.activated_in_production:
        blockers.append("WINTER_CLOCK_POLICY_INACTIVE")
    if not windows_sync_ok:
        blockers.append("WINDOWS_TIME_UNSYNCHRONIZED")
    if not ntp_ok:
        blockers.append("INDEPENDENT_NTP_UNVERIFIED")

    if eff_policy.activated_in_production and raw_quote_time_msc is not None and raw_quote_time_msc > 0:
        winter_eval = evaluate_winter_only_bounded_policy(
            raw_broker_epoch_seconds=float(raw_quote_time_msc) / 1000.0,
            broker_server=broker_server,
            local_receipt_utc=now_dt,
            windows_time_synchronized=windows_sync_ok,
            ntp_offsets_within_1s=ntp_ok,
            account_fingerprint=account_fingerprint or None,
            terminal_identity=terminal_identity or None,
            feed_connected=connected,
            receipt_monotonic_ns=time.monotonic_ns(),
            windows_sync_evidence_age_seconds=wc_age,
            ntp_evidence_age_seconds=wc_age,
            policy=eff_policy,
        )
        # Distinguish clock-policy validity (time mapping valid) from quote staleness (e.g. market closed/maintenance)!
        non_staleness_blockers = [
            b
            for b in (winter_eval.get("blockers") or [])
            if b not in ("QUOTE_STALE_EXCEEDS_MAX_AGE", "FEED_DISCONNECTED")
        ]
        clock_integrity_verified = (
            bool(windows_sync_ok)
            and bool(ntp_ok)
            and len(non_staleness_blockers) == 0
            and winter_eval.get("applied_offset_seconds") is not None
        )
        if clock_integrity_verified:
            applied_offset_seconds = int(winter_eval["applied_offset_seconds"])
            quote_age_seconds = winter_eval.get("quote_age_seconds")
            normalized_quote_utc = winter_eval.get("candidate_normalized_utc")
        else:
            blockers = sorted(set(blockers + list(winter_eval.get("blockers") or [])))
    elif raw_quote_time_msc is None:
        blockers.append("QUOTE_TIMESTAMP_UNAVAILABLE")

    # Shadow diagnostic quote age ONLY for descriptive session hints (NEVER used to authorize execution!)
    shadow_quote_age_sec: float | None = None
    if raw_quote_time_msc is not None and raw_quote_time_msc > 0 and "metaquotes-demo" in broker_server.lower():
        shadow_quote_age_sec = round(now_dt.timestamp() - ((float(raw_quote_time_msc) / 1000.0) - 7200.0), 3)

    return {
        "evaluated_at_utc": now_dt.isoformat(),
        "clock_integrity_verified": clock_integrity_verified,
        "applied_offset_seconds": applied_offset_seconds,
        "time_basis": "normalized_utc" if clock_integrity_verified else "raw_broker_unverified",
        "normalized_quote_utc": normalized_quote_utc,
        "quote_age_seconds": quote_age_seconds,
        "shadow_quote_age_seconds": shadow_quote_age_sec,
        "windows_clock_evidence_age_seconds": wc_age,
        "policy_id": eff_policy.policy_id if eff_policy.activated_in_production else None,
        "blockers": blockers,
    }


def classify_chart_feed_state(
    *,
    connected: bool,
    has_bars: bool,
    has_quote: bool,
    clock_integrity_verified: bool,
    quote_age_seconds: float | None,
    shadow_quote_age_seconds: float | None,
    broker_server: str,
    symbol: str,
    symbol_trade_mode: int | None = None,
    historical_only: bool = False,
    loading: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Classify chart feed status honestly into one of the 10 Section-11 states."""
    now_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if loading:
        status = "LOADING"
        detail = "Connecting to MetaTrader 5 read-only operational market feed."
    elif historical_only:
        status = "HISTORICAL_ONLY"
        detail = "Displaying historical operational candles only; live price updates are inactive."
    elif not connected:
        if has_bars:
            status = "DISCONNECTED"
            detail = "MetaTrader 5 is disconnected. Preserving last trustworthy candles without implying live prices."
        else:
            status = "UNAVAILABLE"
            detail = "MetaTrader 5 is disconnected and no cached operational candles are available."
    elif not has_bars and not has_quote:
        status = "UNAVAILABLE"
        detail = "MetaTrader 5 is connected, but no operational XAUUSD chart data was returned."
    elif not clock_integrity_verified:
        # Strict Section 11 enforcement: never bypass clock quarantine or claim 'LIVE' when clock is unverified!
        status = "CLOCK_UNVERIFIED"
        if _is_metaquotes_xauusd_daily_maintenance_utc(now_dt, broker_server, symbol) and (
            shadow_quote_age_seconds is None or shadow_quote_age_seconds > 15.0
        ):
            detail = "Market time unverified (Windows Time sync warning) · Broker daily rollover/maintenance window active."
        elif _is_metaquotes_xauusd_weekend_closed_utc(now_dt, broker_server, symbol):
            detail = "Market time unverified (Windows Time sync warning) · Weekend market closure."
        elif shadow_quote_age_seconds is not None and -2.0 <= shadow_quote_age_seconds <= 15.0:
            detail = "Receiving fresh MT5 quotes in read-only observation mode, but clock integrity is unverified (ineligible for strategy execution)."
        else:
            detail = "Clock integrity unverified. Displayed candles use raw broker timestamps and remain ineligible for strategy execution."
    else:
        # Clock integrity verified: classify strictly by normalized UTC quote age & documented session schedule
        if quote_age_seconds is None:
            status = "UNAVAILABLE"
            detail = "Quote timestamp unavailable from MetaTrader 5."
        elif -2.0 <= quote_age_seconds <= 10.0:
            status = "LIVE"
            detail = "Authoritative MetaTrader 5 read-only XAUUSD feed updating live."
        elif 10.0 < quote_age_seconds <= 60.0:
            status = "DELAYED"
            detail = f"Latest valid MT5 quote is {quote_age_seconds:.1f}s old."
        elif symbol_trade_mode == 0 or _is_metaquotes_xauusd_daily_maintenance_utc(now_dt, broker_server, symbol):
            status = "MAINTENANCE"
            detail = "Daily broker rollover/maintenance window active; preserving latest authoritative bars without fabricating ticks."
        elif _is_metaquotes_xauusd_weekend_closed_utc(now_dt, broker_server, symbol):
            status = "MARKET_CLOSED"
            detail = "Weekend XAUUSD market closure; preserving latest authoritative bars without fabricating ticks."
        else:
            status = "STALE"
            detail = f"No fresh broker quote received for {quote_age_seconds:.0f}s while MT5 remains connected."

    return {
        "feed_status": status,
        "feed_status_label": FEED_STATUS_DISPLAY[status],
        "feed_status_detail": detail,
        "strategy_eligible": bool(status == "LIVE" and clock_integrity_verified),
    }


def evaluate_quote_bar_consistency(
    *,
    quote: dict[str, Any] | None,
    bars: list[dict[str, Any]],
    timeframe: str,
    quote_context_id: str | None,
    bars_context_id: str | None,
    feed_status: str,
) -> dict[str, Any]:
    """Ensure live quote lines are NEVER mixed onto a price axis with incompatible/stale candles."""
    if not quote or not bars:
        return {"consistent": False, "reason": "missing_quote_or_bars", "time_gap_seconds": None}
    if quote_context_id and bars_context_id and quote_context_id != bars_context_id:
        return {"consistent": False, "reason": "context_id_mismatch", "time_gap_seconds": None}
    if feed_status in ("DISCONNECTED", "HISTORICAL_ONLY", "UNAVAILABLE"):
        return {"consistent": False, "reason": f"feed_status_{feed_status.lower()}", "time_gap_seconds": None}

    tf_sec = TIMEFRAME_SECONDS.get(timeframe.upper(), 900)
    last_bar = bars[-1]
    last_bar_raw = int(last_bar.get("raw_broker_time") or 0)
    q_raw_s = int(quote.get("raw_broker_time_s") or 0)
    if last_bar_raw <= 0 or q_raw_s <= 0:
        return {"consistent": False, "reason": "missing_timestamps", "time_gap_seconds": None}

    gap = q_raw_s - last_bar_raw
    # Within the forming bar window [0, tf_sec) or at most one bar plus rollover gap
    max_gap = max(2 * tf_sec, 7200)
    if gap < -120 or gap > max_gap:
        return {
            "consistent": False,
            "reason": "quote_bar_timestamp_divergence",
            "time_gap_seconds": gap,
        }
    return {"consistent": True, "reason": "aligned_same_context_and_session", "time_gap_seconds": gap}


def _convert_raw_bars_to_chart_bars(
    raw_bars: list[dict[str, Any]],
    *,
    timeframe: str,
    digits: int,
    clock_integrity_verified: bool,
    applied_offset_seconds: int | None,
    mark_last_as_forming: bool,
) -> list[dict[str, Any]]:
    """Map authoritative raw MT5 bars into chart-ready bars with explicit raw vs UTC timestamps."""
    tf_sec = TIMEFRAME_SECONDS[timeframe]
    offset = int(applied_offset_seconds) if (clock_integrity_verified and applied_offset_seconds is not None) else None
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    n = len(raw_bars)
    for idx, rb in enumerate(raw_bars):
        raw_t = int(rb["raw_broker_time"])
        if raw_t <= 0 or raw_t in seen:
            continue
        seen.add(raw_t)
        o = round(float(rb["open"]), digits)
        h = round(float(rb["high"]), digits)
        l = round(float(rb["low"]), digits)
        c = round(float(rb["close"]), digits)
        if not all(math.isfinite(x) for x in (o, h, l, c)):
            continue
        if not (0.0 < l <= min(o, c) <= max(o, c) <= h):
            continue
        norm_utc = (raw_t - offset) if offset is not None else None
        display_time = norm_utc if norm_utc is not None else raw_t
        is_forming = bool(mark_last_as_forming and idx == n - 1)
        out.append(
            {
                "time": int(display_time),
                "raw_broker_time": raw_t,
                "normalized_utc_time": int(norm_utc) if norm_utc is not None else None,
                "bar_close_time": int(display_time) + tf_sec,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "tick_volume": max(0, int(rb.get("tick_volume", 0))),
                "spread": max(0, int(rb.get("spread", 0))),
                "completed": not is_forming,
                "forming": is_forming,
                "validation_state": "verified" if clock_integrity_verified else "unverified",
            }
        )
    out.sort(key=lambda b: b["time"])
    return out


class ChartBufferEngine:
    """In-memory deterministic operational chart state machine with forming-bar updates,
    broker-aligned rollover reconciliation, context-switch invalidation, and zero fabrication.
    """

    def __init__(self, *, symbol: str = "XAUUSD", max_bars_per_tf: int = MAX_INITIAL_BAR_COUNT) -> None:
        self.symbol = validate_chart_symbol(symbol)
        self.max_bars_per_tf = max(50, min(int(max_bars_per_tf), MAX_INITIAL_BAR_COUNT))
        self.connection_generation: int = 0
        self.context_id: str | None = None
        self.context_meta: dict[str, Any] = {}
        self.sequence: int = 0
        self.bars_by_tf: dict[str, list[dict[str, Any]]] = {}
        self.last_quote: dict[str, Any] | None = None
        self.last_tick_msc: int | None = None
        self.rollover_events: list[dict[str, Any]] = []
        self.context_switch_count: int = 0
        self.out_of_order_ticks_dropped: int = 0
        self.duplicate_ticks_ignored: int = 0
        self.missed_tick_reconciliations: int = 0

    def update_context(
        self,
        *,
        account_fingerprint: str,
        masked_login: str,
        broker_server: str,
        terminal_identity: str,
        trade_mode: str,
        digits: int,
        point: float,
        chart_mode: int,
        chart_price_basis: str,
        connected: bool,
        force_new_generation: bool = False,
    ) -> bool:
        """Detect account/server/terminal/contract changes and invalidate incompatible caches."""
        prev = self.context_meta
        identity_changed = bool(
            prev
            and (
                prev.get("account_fingerprint") != account_fingerprint
                or prev.get("broker_server") != broker_server
                or prev.get("terminal_identity") != terminal_identity
                or int(prev.get("digits", -1)) != int(digits)
                or int(prev.get("chart_mode", -1)) != int(chart_mode)
            )
        )
        if self.context_id is None or identity_changed or force_new_generation:
            if self.context_id is not None:
                self.context_switch_count += 1
            self.connection_generation += 1
            self.bars_by_tf.clear()
            self.last_quote = None
            self.last_tick_msc = None
            self.sequence += 1
            self.context_id = build_chart_context_id(
                account_fingerprint=account_fingerprint,
                broker_server=broker_server,
                terminal_identity=terminal_identity,
                symbol=self.symbol,
                digits=digits,
                chart_mode=chart_mode,
                connection_generation=self.connection_generation,
            )
        self.context_meta = {
            "account_fingerprint": account_fingerprint,
            "account_fingerprint_short": account_fingerprint[:12] if account_fingerprint else None,
            "masked_login": masked_login,
            "broker_server": broker_server,
            "terminal_identity": terminal_identity,
            "trade_mode": trade_mode,
            "digits": int(digits),
            "point": float(point),
            "chart_mode": int(chart_mode),
            "chart_price_basis": chart_price_basis,
            "connected": bool(connected),
            "connection_generation": self.connection_generation,
        }
        return identity_changed or force_new_generation

    def load_timeframe_bars(
        self,
        *,
        timeframe: str,
        raw_bars: list[dict[str, Any]],
        clock_integrity_verified: bool,
        applied_offset_seconds: int | None,
        mark_last_as_forming: bool = True,
    ) -> list[dict[str, Any]]:
        tf = validate_chart_timeframe(timeframe)
        digits = int(self.context_meta.get("digits", 2))
        bars = _convert_raw_bars_to_chart_bars(
            raw_bars,
            timeframe=tf,
            digits=digits,
            clock_integrity_verified=clock_integrity_verified,
            applied_offset_seconds=applied_offset_seconds,
            mark_last_as_forming=mark_last_as_forming,
        )
        if len(bars) > self.max_bars_per_tf:
            bars = bars[-self.max_bars_per_tf :]
        self.bars_by_tf[tf] = bars
        self.sequence += 1
        return bars

    def apply_tick_update(
        self,
        *,
        bid: float,
        ask: float,
        last: float,
        spread_points: int,
        quote_time_s: int,
        quote_time_msc: int,
        chart_mode: int,
        digits: int,
        clock_integrity_verified: bool,
        applied_offset_seconds: int | None,
        expected_context_id: str | None = None,
        received_at_utc: str | None = None,
    ) -> dict[str, Any]:
        """Incrementally update active forming bars from one validated read-only tick.

        - Rejects mismatched context IDs and out-of-order timestamps.
        - Uses `bid` for SYMBOL_CHART_MODE_BID (0) and `last` for SYMBOL_CHART_MODE_LAST (1).
        - NEVER builds Bid-based candles from Ask prices and NEVER fabricates tick_volume.
        """
        if expected_context_id is not None and self.context_id is not None and expected_context_id != self.context_id:
            return {"applied": False, "reason": "stale_context_rejected", "changed": False}
        if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0.0 and ask >= bid):
            return {"applied": False, "reason": "invalid_quote_values", "changed": False}
        if quote_time_msc <= 0 or quote_time_s <= 0:
            return {"applied": False, "reason": "invalid_quote_timestamp", "changed": False}
        if self.last_tick_msc is not None and quote_time_msc < self.last_tick_msc:
            self.out_of_order_ticks_dropped += 1
            return {"applied": False, "reason": "out_of_order_tick_dropped", "changed": False}

        chart_price: float | None
        if int(chart_mode) == 1:
            # SYMBOL_CHART_MODE_LAST: strictly require positive Last trade price; never substitute Ask
            chart_price = round(last, digits) if (math.isfinite(last) and last > 0.0) else None
        else:
            # SYMBOL_CHART_MODE_BID (verified for MetaQuotes-Demo XAUUSD)
            chart_price = round(bid, digits)

        prev_q = self.last_quote
        is_duplicate = bool(
            prev_q is not None
            and self.last_tick_msc == quote_time_msc
            and prev_q.get("bid") == round(bid, digits)
            and prev_q.get("ask") == round(ask, digits)
            and prev_q.get("spread_points") == int(spread_points)
        )
        if is_duplicate:
            self.duplicate_ticks_ignored += 1
            return {"applied": True, "reason": "duplicate_tick", "changed": False}

        offset = int(applied_offset_seconds) if (clock_integrity_verified and applied_offset_seconds is not None) else None
        norm_utc_iso = (
            datetime.fromtimestamp((quote_time_msc / 1000.0) - offset, tz=timezone.utc).isoformat()
            if offset is not None
            else None
        )
        now_iso = received_at_utc or datetime.now(timezone.utc).isoformat()
        self.last_tick_msc = quote_time_msc
        self.last_quote = {
            "symbol": self.symbol,
            "bid": round(bid, digits),
            "ask": round(ask, digits),
            "last": round(last, digits) if (math.isfinite(last) and last > 0.0) else None,
            "spread_points": max(0, int(spread_points)),
            "chart_price_basis": "LAST" if int(chart_mode) == 1 else "BID",
            "raw_broker_time_s": int(quote_time_s),
            "raw_broker_time_msc": int(quote_time_msc),
            "normalized_utc": norm_utc_iso,
            "received_at_utc": now_iso,
        }

        updated_tfs: list[str] = []
        if chart_price is not None:
            for tf, bars in self.bars_by_tf.items():
                if not bars:
                    continue
                last_bar = bars[-1]
                tf_sec = TIMEFRAME_SECONDS[tf]
                raw_open = int(last_bar["raw_broker_time"])
                # Only update the forming bar while quote falls within the active broker bar period!
                # If quote_time_s >= raw_open + tf_sec, wait for authoritative reconcile_recent_rates()
                # rather than guessing H4/D1 broker boundaries or fabricating empty candles.
                if raw_open <= quote_time_s < (raw_open + tf_sec):
                    last_bar["high"] = round(max(float(last_bar["high"]), chart_price), digits)
                    last_bar["low"] = round(min(float(last_bar["low"]), chart_price), digits)
                    last_bar["close"] = chart_price
                    last_bar["completed"] = False
                    last_bar["forming"] = True
                    updated_tfs.append(tf)

        self.sequence += 1
        return {"applied": True, "reason": "updated", "changed": True, "updated_timeframes": updated_tfs}

    def reconcile_recent_rates(
        self,
        *,
        timeframe: str,
        recent_raw_bars: list[dict[str, Any]],
        clock_integrity_verified: bool,
        applied_offset_seconds: int | None,
        mark_last_as_forming: bool = True,
    ) -> dict[str, Any]:
        """Reconcile forming candle and broker-aligned rollovers against authoritative MT5 rates.

        - Recovers intra-interval highs/lows missed between tick polls.
        - Finalizes previous bar (`completed=True`) and appends newly forming bar (`completed=False`)
          when MT5 opens a new broker-aligned bar.
        - Prevents duplicate timestamps and never fabricates bars during market closures.
        """
        tf = validate_chart_timeframe(timeframe)
        if not recent_raw_bars:
            return {"changed": False, "rollover_detected": False, "recovered_extremes": False}

        digits = int(self.context_meta.get("digits", 2))
        incoming = _convert_raw_bars_to_chart_bars(
            recent_raw_bars,
            timeframe=tf,
            digits=digits,
            clock_integrity_verified=clock_integrity_verified,
            applied_offset_seconds=applied_offset_seconds,
            mark_last_as_forming=mark_last_as_forming,
        )
        if not incoming:
            return {"changed": False, "rollover_detected": False, "recovered_extremes": False}

        existing = self.bars_by_tf.get(tf)
        if not existing:
            self.bars_by_tf[tf] = incoming[-self.max_bars_per_tf :]
            self.sequence += 1
            return {"changed": True, "rollover_detected": False, "recovered_extremes": False}

        by_raw_time: dict[int, dict[str, Any]] = {int(b["raw_broker_time"]): b for b in existing}
        prev_last_raw = int(existing[-1]["raw_broker_time"])
        prev_forming_high = float(existing[-1]["high"])
        prev_forming_low = float(existing[-1]["low"])

        changed = False
        rollover_detected = False
        recovered_extremes = False
        newest_incoming_raw = int(incoming[-1]["raw_broker_time"])

        if newest_incoming_raw > prev_last_raw:
            rollover_detected = True

        for inc in incoming:
            rt = int(inc["raw_broker_time"])
            old = by_raw_time.get(rt)
            if old is None:
                if rt > prev_last_raw:
                    by_raw_time[rt] = inc
                    changed = True
            else:
                # Reconcile authoritative broker OHLCV (including missed highs/lows and finalized close)
                if rt == prev_last_raw and (
                    float(inc["high"]) > prev_forming_high or float(inc["low"]) < prev_forming_low
                ):
                    recovered_extremes = True
                    self.missed_tick_reconciliations += 1
                # Compare material OHLCV / completion changes
                if (
                    old["open"] != inc["open"]
                    or old["high"] != inc["high"]
                    or old["low"] != inc["low"]
                    or old["close"] != inc["close"]
                    or old["tick_volume"] != inc["tick_volume"]
                    or old["completed"] != inc["completed"]
                    or old["time"] != inc["time"]
                ):
                    by_raw_time[rt] = inc
                    changed = True

        merged = [by_raw_time[k] for k in sorted(by_raw_time.keys())]
        # Ensure strictly all bars prior to the latest bar are marked completed=True
        for i in range(len(merged) - 1):
            merged[i]["completed"] = True
            merged[i]["forming"] = False
        if merged:
            merged[-1]["completed"] = not mark_last_as_forming
            merged[-1]["forming"] = mark_last_as_forming

        if len(merged) > self.max_bars_per_tf:
            merged = merged[-self.max_bars_per_tf :]
        self.bars_by_tf[tf] = merged

        if rollover_detected:
            self.rollover_events.append(
                {
                    "timeframe": tf,
                    "previous_bar_raw_time": prev_last_raw,
                    "new_bar_raw_time": newest_incoming_raw,
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                }
            )
            self.rollover_events = self.rollover_events[-100:]

        if changed:
            self.sequence += 1

        return {
            "changed": changed,
            "rollover_detected": rollover_detected,
            "recovered_extremes": recovered_extremes,
            "finalized_bar": merged[-2] if (rollover_detected and len(merged) >= 2) else None,
            "forming_bar": merged[-1] if merged else None,
        }

    def build_snapshot_payload(
        self,
        *,
        timeframe: str,
        clock_ctx: dict[str, Any],
        feed_state: dict[str, Any],
        count: int = DEFAULT_INITIAL_BAR_COUNT,
        source: str = "MT5_READ_ONLY",
    ) -> dict[str, Any]:
        tf = validate_chart_timeframe(timeframe)
        bounded = max(1, min(int(count), MAX_INITIAL_BAR_COUNT))
        bars = list((self.bars_by_tf.get(tf) or [])[-bounded:])
        consistency = evaluate_quote_bar_consistency(
            quote=self.last_quote,
            bars=bars,
            timeframe=tf,
            quote_context_id=self.context_id,
            bars_context_id=self.context_id,
            feed_status=feed_state["feed_status"],
        )
        forming_bar = bars[-1] if (bars and bars[-1].get("forming")) else None
        return {
            "ok": True,
            "schema_version": CHART_BUFFER_SCHEMA_VERSION,
            "symbol": self.symbol,
            "timeframe": tf,
            "timeframe_seconds": TIMEFRAME_SECONDS[tf],
            "source": source,
            "feed_status": feed_state["feed_status"],
            "feed_status_label": feed_state["feed_status_label"],
            "feed_status_detail": feed_state["feed_status_detail"],
            "connected": bool(self.context_meta.get("connected", False)),
            "clock_integrity_verified": bool(clock_ctx["clock_integrity_verified"]),
            "strategy_eligible": bool(feed_state["strategy_eligible"]),
            "time_basis": clock_ctx["time_basis"],
            "applied_offset_seconds": clock_ctx["applied_offset_seconds"],
            "context_id": self.context_id,
            "connection_generation": self.connection_generation,
            "account_context": {
                "masked_login": self.context_meta.get("masked_login"),
                "broker_server": self.context_meta.get("broker_server"),
                "trade_mode": self.context_meta.get("trade_mode"),
                "account_fingerprint_short": self.context_meta.get("account_fingerprint_short"),
            },
            "sequence": self.sequence,
            "price_digits": int(self.context_meta.get("digits", 2)),
            "price_point": float(self.context_meta.get("point", 0.01)),
            "chart_price_basis": self.context_meta.get("chart_price_basis", "BID"),
            "volume_basis": "broker_tick_volume_not_exchange_volume",
            "quote": self.last_quote,
            "quote_consistent_with_bars": bool(consistency["consistent"]),
            "quote_consistency_reason": consistency["reason"],
            "forming_bar": forming_bar,
            "bars_count": len(bars),
            "bars": bars,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "clock_blockers": clock_ctx.get("blockers") or [],
            "safety_isolation": CHART_SAFETY_ISOLATION,
        }

    def build_live_update_payload(
        self,
        *,
        clock_ctx: dict[str, Any],
        feed_state: dict[str, Any],
        source: str = "MT5_READ_ONLY",
    ) -> dict[str, Any]:
        """Compact ~1.5 KB atomic update payload read by Laravel `/api/v21/chart/updates` in < 2ms."""
        tf_updates: dict[str, dict[str, Any]] = {}
        for tf, bars in self.bars_by_tf.items():
            if not bars:
                continue
            consistency = evaluate_quote_bar_consistency(
                quote=self.last_quote,
                bars=bars,
                timeframe=tf,
                quote_context_id=self.context_id,
                bars_context_id=self.context_id,
                feed_status=feed_state["feed_status"],
            )
            tf_updates[tf] = {
                "timeframe": tf,
                "timeframe_seconds": TIMEFRAME_SECONDS[tf],
                "bars_count": len(bars),
                "forming_bar": bars[-1],
                "previous_completed_bar": bars[-2] if len(bars) >= 2 else None,
                "quote_consistent_with_bars": bool(consistency["consistent"]),
                "quote_consistency_reason": consistency["reason"],
            }
        return {
            "ok": True,
            "schema_version": CHART_BUFFER_SCHEMA_VERSION,
            "symbol": self.symbol,
            "source": source,
            "feed_status": feed_state["feed_status"],
            "feed_status_label": feed_state["feed_status_label"],
            "feed_status_detail": feed_state["feed_status_detail"],
            "connected": bool(self.context_meta.get("connected", False)),
            "clock_integrity_verified": bool(clock_ctx["clock_integrity_verified"]),
            "strategy_eligible": bool(feed_state["strategy_eligible"]),
            "time_basis": clock_ctx["time_basis"],
            "applied_offset_seconds": clock_ctx["applied_offset_seconds"],
            "context_id": self.context_id,
            "connection_generation": self.connection_generation,
            "account_context": {
                "masked_login": self.context_meta.get("masked_login"),
                "broker_server": self.context_meta.get("broker_server"),
                "trade_mode": self.context_meta.get("trade_mode"),
                "account_fingerprint_short": self.context_meta.get("account_fingerprint_short"),
            },
            "sequence": self.sequence,
            "price_digits": int(self.context_meta.get("digits", 2)),
            "price_point": float(self.context_meta.get("point", 0.01)),
            "chart_price_basis": self.context_meta.get("chart_price_basis", "BID"),
            "volume_basis": "broker_tick_volume_not_exchange_volume",
            "quote": self.last_quote,
            "timeframes": tf_updates,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "clock_blockers": clock_ctx.get("blockers") or [],
            "daemon_pid": os.getpid(),
            "safety_isolation": CHART_SAFETY_ISOLATION,
        }


def _chart_snapshot_rel_path(symbol: str, timeframe: str) -> Path:
    return CHART_BUFFER_REL_DIR / f"{validate_chart_symbol(symbol)}_{validate_chart_timeframe(timeframe)}_snapshot.json"


def _chart_live_rel_path(symbol: str) -> Path:
    return CHART_BUFFER_REL_DIR / f"{validate_chart_symbol(symbol)}_quote_live.json"


def _requested_tf_rel_path(symbol: str) -> Path:
    return CHART_BUFFER_REL_DIR / f"{validate_chart_symbol(symbol)}_requested_timeframe.json"


def _active_client_rel_path() -> Path:
    return CHART_BUFFER_REL_DIR / "active_client.json"


def capture_chart_snapshot_once(
    *,
    storage: ResearchStorage,
    symbol: str = "XAUUSD",
    timeframe: str = "M15",
    count: int = DEFAULT_INITIAL_BAR_COUNT,
    adapter: MT5ReadOnlyAdapter | None = None,
) -> dict[str, Any]:
    """One-shot strictly read-only operational chart snapshot persisted to `chart_buffer/`."""
    sym = validate_chart_symbol(symbol)
    tf = validate_chart_timeframe(timeframe)
    bounded = max(50, min(int(count), MAX_INITIAL_BAR_COUNT))
    storage.ensure_structure()
    (storage.root / CHART_BUFFER_REL_DIR).mkdir(parents=True, exist_ok=True)

    ad = adapter or MT5ReadOnlyAdapter()
    engine = ChartBufferEngine(symbol=sym, max_bars_per_tf=bounded)
    try:
        with ad.read_only_session():
            ctx = ad.inspect_operational_chart_context_in_session(sym)
            smeta = ctx.get("symbol_meta") or {}
            digits = int(smeta.get("digits", 2))
            point = float(smeta.get("point", 0.01))
            chart_mode = int(smeta.get("chart_mode", 0))
            chart_basis = str(smeta.get("chart_price_basis", "BID"))
            engine.update_context(
                account_fingerprint=str(ctx.get("account_fingerprint") or ""),
                masked_login=str(ctx.get("masked_login") or "****"),
                broker_server=str(ctx.get("broker_server") or ""),
                terminal_identity=str(ctx.get("terminal_identity") or ""),
                trade_mode=str(ctx.get("trade_mode") or "UNKNOWN"),
                digits=digits,
                point=point,
                chart_mode=chart_mode,
                chart_price_basis=chart_basis,
                connected=bool(ctx.get("connected", False)),
            )
            tick = ad.fetch_operational_chart_tick_in_session(sym) or {}
            raw_q_msc = int(tick["quote_time_msc"]) if tick.get("tick_available") else None
            now_dt = datetime.now(timezone.utc)
            clock_ctx = evaluate_chart_clock_context(
                storage=storage,
                broker_server=str(ctx.get("broker_server") or ""),
                account_fingerprint=str(ctx.get("account_fingerprint") or ""),
                terminal_identity=str(ctx.get("terminal_identity") or ""),
                connected=bool(ctx.get("connected", False)),
                raw_quote_time_msc=raw_q_msc,
                now_utc=now_dt,
            )
            raw_bars = ad.fetch_operational_chart_rates_in_session(
                symbol=sym,
                timeframe=tf,
                start_pos=0,
                count=bounded,
            )
            # Determine if latest bar is actively forming or settled during maintenance/closure
            feed_state = classify_chart_feed_state(
                connected=bool(ctx.get("connected", False)),
                has_bars=bool(raw_bars),
                has_quote=bool(tick.get("tick_available")),
                clock_integrity_verified=bool(clock_ctx["clock_integrity_verified"]),
                quote_age_seconds=clock_ctx["quote_age_seconds"],
                shadow_quote_age_seconds=clock_ctx["shadow_quote_age_seconds"],
                broker_server=str(ctx.get("broker_server") or ""),
                symbol=sym,
                symbol_trade_mode=smeta.get("symbol_trade_mode"),
                now_utc=now_dt,
            )
            is_forming = feed_state["feed_status"] in ("LIVE", "DELAYED", "CLOCK_UNVERIFIED")
            engine.load_timeframe_bars(
                timeframe=tf,
                raw_bars=raw_bars,
                clock_integrity_verified=bool(clock_ctx["clock_integrity_verified"]),
                applied_offset_seconds=clock_ctx["applied_offset_seconds"],
                mark_last_as_forming=is_forming,
            )
            if tick.get("tick_available"):
                engine.apply_tick_update(
                    bid=float(tick["bid"]),
                    ask=float(tick["ask"]),
                    last=float(tick.get("last") or 0.0),
                    spread_points=int(tick.get("spread_points") or 0),
                    quote_time_s=int(tick["quote_time_s"]),
                    quote_time_msc=int(tick["quote_time_msc"]),
                    chart_mode=chart_mode,
                    digits=digits,
                    clock_integrity_verified=bool(clock_ctx["clock_integrity_verified"]),
                    applied_offset_seconds=clock_ctx["applied_offset_seconds"],
                    received_at_utc=now_dt.isoformat(),
                )
            snap = engine.build_snapshot_payload(
                timeframe=tf,
                clock_ctx=clock_ctx,
                feed_state=feed_state,
                count=bounded,
            )
            live_upd = engine.build_live_update_payload(clock_ctx=clock_ctx, feed_state=feed_state)
            storage.atomic_write_json(_chart_snapshot_rel_path(sym, tf), snap, overwrite=True)
            storage.atomic_write_json(_chart_live_rel_path(sym), live_upd, overwrite=True)
            return snap
    except (MT5ReadOnlyError, RuntimeError, OSError) as exc:
        # Preserve last trustworthy cached snapshot on disconnect, clearly marked DISCONNECTED
        cached_res = storage.read_json_safe(_chart_snapshot_rel_path(sym, tf))
        cached_bars = (
            list(cached_res["data"].get("bars") or [])[-bounded:]
            if cached_res["ok"] and isinstance(cached_res["data"], dict)
            else []
        )
        feed_state = classify_chart_feed_state(
            connected=False,
            has_bars=bool(cached_bars),
            has_quote=False,
            clock_integrity_verified=False,
            quote_age_seconds=None,
            shadow_quote_age_seconds=None,
            broker_server="",
            symbol=sym,
        )
        return {
            "ok": True,
            "schema_version": CHART_BUFFER_SCHEMA_VERSION,
            "symbol": sym,
            "timeframe": tf,
            "timeframe_seconds": TIMEFRAME_SECONDS[tf],
            "source": "MT5_READ_ONLY",
            "feed_status": feed_state["feed_status"],
            "feed_status_label": feed_state["feed_status_label"],
            "feed_status_detail": f"{feed_state['feed_status_detail']} ({type(exc).__name__})",
            "connected": False,
            "clock_integrity_verified": False,
            "strategy_eligible": False,
            "time_basis": "raw_broker_unverified",
            "applied_offset_seconds": None,
            "context_id": cached_res["data"].get("context_id") if cached_res["ok"] and isinstance(cached_res["data"], dict) else None,
            "sequence": int(cached_res["data"].get("sequence", 0)) if cached_res["ok"] and isinstance(cached_res["data"], dict) else 0,
            "price_digits": int(cached_res["data"].get("price_digits", 2)) if cached_res["ok"] and isinstance(cached_res["data"], dict) else 2,
            "chart_price_basis": "BID",
            "volume_basis": "broker_tick_volume_not_exchange_volume",
            "quote": None,
            "quote_consistent_with_bars": False,
            "quote_consistency_reason": "mt5_disconnected",
            "forming_bar": None,
            "bars_count": len(cached_bars),
            "bars": cached_bars,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "safety_isolation": CHART_SAFETY_ISOLATION,
        }


def fetch_chart_history_once(
    *,
    storage: ResearchStorage,
    symbol: str = "XAUUSD",
    timeframe: str = "M15",
    before_time: int,
    limit: int = 250,
    adapter: MT5ReadOnlyAdapter | None = None,
) -> dict[str, Any]:
    """Bounded operational history pagination strictly from read-only MT5 (never holdout archives)."""
    sym = validate_chart_symbol(symbol)
    tf = validate_chart_timeframe(timeframe)
    lim = max(20, min(int(limit), MAX_HISTORY_PAGE_LIMIT))
    before_epoch = int(before_time)
    if before_epoch <= 0:
        raise ValueError("before_time must be a positive Unix epoch in seconds.")

    ad = adapter or MT5ReadOnlyAdapter()
    try:
        with ad.read_only_session():
            ctx = ad.inspect_operational_chart_context_in_session(sym)
            smeta = ctx.get("symbol_meta") or {}
            digits = int(smeta.get("digits", 2))
            tick = ad.fetch_operational_chart_tick_in_session(sym) or {}
            raw_q_msc = int(tick["quote_time_msc"]) if tick.get("tick_available") else None
            clock_ctx = evaluate_chart_clock_context(
                storage=storage,
                broker_server=str(ctx.get("broker_server") or ""),
                account_fingerprint=str(ctx.get("account_fingerprint") or ""),
                terminal_identity=str(ctx.get("terminal_identity") or ""),
                connected=bool(ctx.get("connected", False)),
                raw_quote_time_msc=raw_q_msc,
            )
            # Walk backward in bounded operational windows up to MAX_TOTAL_OPERATIONAL_HISTORY_BARS
            collected: list[dict[str, Any]] = []
            pos = 0
            page_size = min(1000, max(lim * 2, 400))
            while pos < MAX_TOTAL_OPERATIONAL_HISTORY_BARS and len(collected) < lim:
                raw_chunk = ad.fetch_operational_chart_rates_in_session(
                    symbol=sym,
                    timeframe=tf,
                    start_pos=pos,
                    count=min(page_size, MAX_TOTAL_OPERATIONAL_HISTORY_BARS - pos),
                )
                if not raw_chunk:
                    break
                converted = _convert_raw_bars_to_chart_bars(
                    raw_chunk,
                    timeframe=tf,
                    digits=digits,
                    clock_integrity_verified=bool(clock_ctx["clock_integrity_verified"]),
                    applied_offset_seconds=clock_ctx["applied_offset_seconds"],
                    mark_last_as_forming=False,
                )
                older = [b for b in converted if int(b["time"]) < before_epoch]
                if older:
                    collected = older + collected
                if len(raw_chunk) < page_size:
                    break
                pos += len(raw_chunk)

            dedup = {int(b["time"]): b for b in collected}
            ordered = [dedup[k] for k in sorted(dedup.keys())]
            page = ordered[-lim:]
            return {
                "ok": True,
                "schema_version": CHART_BUFFER_SCHEMA_VERSION,
                "symbol": sym,
                "timeframe": tf,
                "source": "MT5_READ_ONLY",
                "before_time": before_epoch,
                "bars_count": len(page),
                "has_more": len(ordered) > lim or (pos < MAX_TOTAL_OPERATIONAL_HISTORY_BARS and len(page) == lim),
                "bars": page,
                "time_basis": clock_ctx["time_basis"],
                "clock_integrity_verified": bool(clock_ctx["clock_integrity_verified"]),
                "safety_isolation": CHART_SAFETY_ISOLATION,
            }
    except (MT5ReadOnlyError, RuntimeError, OSError) as exc:
        return {
            "ok": False,
            "symbol": sym,
            "timeframe": tf,
            "bars_count": 0,
            "has_more": False,
            "bars": [],
            "error": f"Unable to paginate operational chart history: {type(exc).__name__}",
        }


class _DaemonStop:
    def __init__(self) -> None:
        self.triggered = False

    def handle(self, *_args: Any) -> None:
        self.triggered = True


def run_chart_feed_daemon(
    *,
    storage: ResearchStorage,
    symbol: str = "XAUUSD",
    initial_timeframe: str = "M15",
    poll_interval_seconds: float = 0.25,
    reconcile_interval_seconds: float = 1.25,
    idle_timeout_seconds: float = 180.0,
    max_ticks: int = 0,
    adapter_factory: Callable[[], MT5ReadOnlyAdapter] | None = None,
) -> dict[str, Any]:
    """Supervised read-only operational chart observer daemon holding ONE persistent MT5 session.

    - Singleton lock-protected (`chart_buffer/chart_daemon.lock`).
    - Auto-shuts down cleanly when no browser client has polled within `idle_timeout_seconds`
      (if `idle_timeout_seconds > 0`), or on SIGTERM/SIGINT/supervisor_stop.flag.
    - Reconnects cleanly with bounded backoff if MT5 disconnects, preserving last trustworthy bars.
    - NEVER submits broker orders, NEVER accesses sealed holdout archives, NEVER writes research memory.
    """
    sym = validate_chart_symbol(symbol)
    active_tf = validate_chart_timeframe(initial_timeframe)
    storage.ensure_structure()
    (storage.root / CHART_BUFFER_REL_DIR).mkdir(parents=True, exist_ok=True)

    stop = _DaemonStop()
    try:
        signal.signal(signal.SIGTERM, stop.handle)
        signal.signal(signal.SIGINT, stop.handle)
    except ValueError:
        pass

    lock = ChartDaemonLock(storage)
    lock.try_reclaim_dead_lock()
    try:
        token = lock.acquire(worker_id=f"chart-daemon-{os.getpid()}")
    except Exception as exc:
        return {"ok": False, "status": "already_running_or_locked", "error": str(exc)}

    engine = ChartBufferEngine(symbol=sym, max_bars_per_tf=DEFAULT_INITIAL_BAR_COUNT)
    loaded_tfs: set[str] = set()
    ticks_completed = 0
    quote_changes = 0
    reconciles_completed = 0
    disconnect_events = 0
    reconnect_events = 0
    stop_reason = "completed_max_ticks"
    started_mono = time.monotonic()
    last_write_mono = 0.0
    last_reconcile_mono = 0.0
    last_clock_check_mono = 0.0
    last_lock_hb_mono = 0.0
    backoff_s = 1.0
    was_connected = False
    cached_clock_ctx: dict[str, Any] | None = None

    def _read_requested_tf(current: str) -> str:
        res = storage.read_json_safe(_requested_tf_rel_path(sym))
        if res["ok"] and isinstance(res["data"], dict):
            req = str(res["data"].get("timeframe") or "").upper().strip()
            if req in ALLOWED_CHART_TIMEFRAMES:
                return req
        return current

    def _client_idle_exceeded() -> bool:
        if idle_timeout_seconds <= 0:
            return False
        if (time.monotonic() - started_mono) < min(30.0, idle_timeout_seconds):
            return False
        res = storage.read_json_safe(_active_client_rel_path())
        if not res["ok"] or not isinstance(res["data"], dict):
            return (time.monotonic() - started_mono) > idle_timeout_seconds
        ts = res["data"].get("last_poll_utc")
        if not isinstance(ts, str):
            return (time.monotonic() - started_mono) > idle_timeout_seconds
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
            return (datetime.now(timezone.utc) - dt).total_seconds() > idle_timeout_seconds
        except Exception:
            return False

    try:
        while not stop.triggered:
            if (storage.root / "checkpoints" / "supervisor_stop.flag").is_file():
                stop_reason = "supervisor_stop_flag"
                break
            if _client_idle_exceeded():
                stop_reason = "client_idle_timeout"
                break

            ad = adapter_factory() if adapter_factory else MT5ReadOnlyAdapter()
            try:
                with ad.read_only_session():
                    backoff_s = 1.0
                    while not stop.triggered:
                        if (storage.root / "checkpoints" / "supervisor_stop.flag").is_file():
                            stop_reason = "supervisor_stop_flag"
                            break
                        if _client_idle_exceeded():
                            stop_reason = "client_idle_timeout"
                            break

                        now_mono = time.monotonic()
                        now_dt = datetime.now(timezone.utc)
                        prev_tf = active_tf
                        active_tf = _read_requested_tf(active_tf)
                        tf_switched = active_tf != prev_tf

                        if now_mono - last_lock_hb_mono >= 3.0:
                            lock.refresh_heartbeat(token.owner_id)
                            last_lock_hb_mono = now_mono

                        # Periodic context check + immediate hydration on timeframe switch
                        need_reconcile = (
                            (now_mono - last_reconcile_mono) >= reconcile_interval_seconds
                            or active_tf not in loaded_tfs
                            or tf_switched
                            or engine.context_id is None
                        )
                        if need_reconcile:
                            ctx = ad.inspect_operational_chart_context_in_session(sym)
                            smeta = ctx.get("symbol_meta") or {}
                            digits = int(smeta.get("digits", 2))
                            point = float(smeta.get("point", 0.01))
                            chart_mode = int(smeta.get("chart_mode", 0))
                            chart_basis = str(smeta.get("chart_price_basis", "BID"))
                            conn = bool(ctx.get("connected", False))
                            if conn and not was_connected and ticks_completed > 0:
                                reconnect_events += 1
                            elif not conn and was_connected:
                                disconnect_events += 1
                            was_connected = conn

                            switched = engine.update_context(
                                account_fingerprint=str(ctx.get("account_fingerprint") or ""),
                                masked_login=str(ctx.get("masked_login") or "****"),
                                broker_server=str(ctx.get("broker_server") or ""),
                                terminal_identity=str(ctx.get("terminal_identity") or ""),
                                trade_mode=str(ctx.get("trade_mode") or "UNKNOWN"),
                                digits=digits,
                                point=point,
                                chart_mode=chart_mode,
                                chart_price_basis=chart_basis,
                                connected=conn,
                            )
                            if switched:
                                loaded_tfs.clear()

                        tick = ad.fetch_operational_chart_tick_in_session(sym) or {}
                        raw_q_msc = int(tick["quote_time_msc"]) if tick.get("tick_available") else None
                        conn_now = bool(tick.get("connected", engine.context_meta.get("connected", False)))
                        engine.context_meta["connected"] = conn_now

                        # Evaluate clock integrity every ~2.0s (or on first tick / reconcile)
                        if cached_clock_ctx is None or (now_mono - last_clock_check_mono) >= 2.0 or need_reconcile:
                            cached_clock_ctx = evaluate_chart_clock_context(
                                storage=storage,
                                broker_server=str(engine.context_meta.get("broker_server") or ""),
                                account_fingerprint=str(engine.context_meta.get("account_fingerprint") or ""),
                                terminal_identity=str(engine.context_meta.get("terminal_identity") or ""),
                                connected=conn_now,
                                raw_quote_time_msc=raw_q_msc,
                                now_utc=now_dt,
                            )
                            last_clock_check_mono = now_mono

                        smeta_trade_mode = tick.get("symbol_trade_mode")
                        feed_state = classify_chart_feed_state(
                            connected=conn_now,
                            has_bars=bool(engine.bars_by_tf.get(active_tf)),
                            has_quote=bool(tick.get("tick_available")),
                            clock_integrity_verified=bool(cached_clock_ctx["clock_integrity_verified"]),
                            quote_age_seconds=cached_clock_ctx["quote_age_seconds"],
                            shadow_quote_age_seconds=cached_clock_ctx["shadow_quote_age_seconds"],
                            broker_server=str(engine.context_meta.get("broker_server") or ""),
                            symbol=sym,
                            symbol_trade_mode=smeta_trade_mode,
                            now_utc=now_dt,
                        )
                        is_forming = feed_state["feed_status"] in ("LIVE", "DELAYED", "CLOCK_UNVERIFIED")

                        snapshot_dirty_tfs: set[str] = set()
                        if need_reconcile and conn_now:
                            # Hydrate requested timeframe (and primary M1/M15 on boot)
                            tfs_to_hydrate = [active_tf]
                            if "M15" not in loaded_tfs and "M15" not in tfs_to_hydrate:
                                tfs_to_hydrate.append("M15")
                            if "M1" not in loaded_tfs and "M1" not in tfs_to_hydrate:
                                tfs_to_hydrate.append("M1")
                            for tf in tfs_to_hydrate:
                                if tf not in loaded_tfs:
                                    raw_bars = ad.fetch_operational_chart_rates_in_session(
                                        symbol=sym,
                                        timeframe=tf,
                                        start_pos=0,
                                        count=DEFAULT_INITIAL_BAR_COUNT,
                                    )
                                    if raw_bars:
                                        engine.load_timeframe_bars(
                                            timeframe=tf,
                                            raw_bars=raw_bars,
                                            clock_integrity_verified=bool(cached_clock_ctx["clock_integrity_verified"]),
                                            applied_offset_seconds=cached_clock_ctx["applied_offset_seconds"],
                                            mark_last_as_forming=is_forming,
                                        )
                                        loaded_tfs.add(tf)
                                        snapshot_dirty_tfs.add(tf)
                                else:
                                    recent = ad.fetch_operational_chart_rates_in_session(
                                        symbol=sym,
                                        timeframe=tf,
                                        start_pos=0,
                                        count=3,
                                    )
                                    rec = engine.reconcile_recent_rates(
                                        timeframe=tf,
                                        recent_raw_bars=recent,
                                        clock_integrity_verified=bool(cached_clock_ctx["clock_integrity_verified"]),
                                        applied_offset_seconds=cached_clock_ctx["applied_offset_seconds"],
                                        mark_last_as_forming=is_forming,
                                    )
                                    reconciles_completed += 1
                                    if rec["changed"]:
                                        snapshot_dirty_tfs.add(tf)
                            # Re-evaluate feed_state after initial bar load
                            feed_state = classify_chart_feed_state(
                                connected=conn_now,
                                has_bars=bool(engine.bars_by_tf.get(active_tf)),
                                has_quote=bool(tick.get("tick_available")),
                                clock_integrity_verified=bool(cached_clock_ctx["clock_integrity_verified"]),
                                quote_age_seconds=cached_clock_ctx["quote_age_seconds"],
                                shadow_quote_age_seconds=cached_clock_ctx["shadow_quote_age_seconds"],
                                broker_server=str(engine.context_meta.get("broker_server") or ""),
                                symbol=sym,
                                symbol_trade_mode=smeta_trade_mode,
                                now_utc=now_dt,
                            )
                            last_reconcile_mono = now_mono

                        tick_changed = False
                        if tick.get("tick_available") and conn_now:
                            res_tick = engine.apply_tick_update(
                                bid=float(tick["bid"]),
                                ask=float(tick["ask"]),
                                last=float(tick.get("last") or 0.0),
                                spread_points=int(tick.get("spread_points") or 0),
                                quote_time_s=int(tick["quote_time_s"]),
                                quote_time_msc=int(tick["quote_time_msc"]),
                                chart_mode=int(engine.context_meta.get("chart_mode", 0)),
                                digits=int(engine.context_meta.get("digits", 2)),
                                clock_integrity_verified=bool(cached_clock_ctx["clock_integrity_verified"]),
                                applied_offset_seconds=cached_clock_ctx["applied_offset_seconds"],
                                received_at_utc=now_dt.isoformat(),
                            )
                            if res_tick.get("changed"):
                                tick_changed = True
                                quote_changes += 1

                        # Persist dirty snapshots & live quote delta atomically
                        for tf in snapshot_dirty_tfs:
                            snap_payload = engine.build_snapshot_payload(
                                timeframe=tf,
                                clock_ctx=cached_clock_ctx,
                                feed_state=feed_state,
                                count=DEFAULT_INITIAL_BAR_COUNT,
                            )
                            storage.atomic_write_json(_chart_snapshot_rel_path(sym, tf), snap_payload, overwrite=True)

                        if tick_changed or snapshot_dirty_tfs or (now_mono - last_write_mono) >= 1.0:
                            live_payload = engine.build_live_update_payload(
                                clock_ctx=cached_clock_ctx,
                                feed_state=feed_state,
                            )
                            storage.atomic_write_json(_chart_live_rel_path(sym), live_payload, overwrite=True)
                            last_write_mono = now_mono

                        ticks_completed += 1
                        if max_ticks > 0 and ticks_completed >= max_ticks:
                            stop_reason = "completed_max_ticks"
                            stop.triggered = True
                            break
                        time.sleep(max(0.05, poll_interval_seconds))
            except (MT5ReadOnlyError, RuntimeError, OSError):
                disconnect_events += 1
                was_connected = False
                engine.context_meta["connected"] = False
                now_dt = datetime.now(timezone.utc)
                disconn_clock = cached_clock_ctx or {
                    "clock_integrity_verified": False,
                    "time_basis": "raw_broker_unverified",
                    "applied_offset_seconds": None,
                    "blockers": ["MT5_DISCONNECTED"],
                }
                disconn_state = classify_chart_feed_state(
                    connected=False,
                    has_bars=bool(engine.bars_by_tf.get(active_tf)),
                    has_quote=False,
                    clock_integrity_verified=False,
                    quote_age_seconds=None,
                    shadow_quote_age_seconds=None,
                    broker_server=str(engine.context_meta.get("broker_server") or ""),
                    symbol=sym,
                    now_utc=now_dt,
                )
                live_payload = engine.build_live_update_payload(clock_ctx=disconn_clock, feed_state=disconn_state)
                storage.atomic_write_json(_chart_live_rel_path(sym), live_payload, overwrite=True)
                ticks_completed += 1
                if max_ticks > 0 and ticks_completed >= max_ticks:
                    stop_reason = "completed_max_ticks_disconnected"
                    stop.triggered = True
                    break
                time.sleep(min(5.0, backoff_s))
                backoff_s = min(5.0, backoff_s * 1.5)
    finally:
        try:
            lock.release(token.owner_id)
        except Exception:
            pass

    return {
        "ok": True,
        "symbol": sym,
        "pid": os.getpid(),
        "ticks_completed": ticks_completed,
        "quote_changes": quote_changes,
        "reconciles_completed": reconciles_completed,
        "rollovers_detected": len(engine.rollover_events),
        "disconnect_events": disconnect_events,
        "reconnect_events": reconnect_events,
        "context_switches": engine.context_switch_count,
        "stop_reason": stop_reason,
        "broker_orders_submitted": 0,
        "safety_isolation": CHART_SAFETY_ISOLATION,
    }
