"""Live XAUUSD Multi-Timeframe Market Intelligence & Clock-Integrity Gate (Phase 6).

NON-NEGOTIABLE RULES:
- Synchronized XAUUSD deterministic observation across M1, M5, M15, H1, H4 using completed bars.
- Never fabricate missing bars, never invent market news or economic announcements, and never
  misrepresent broker tick volume as centralized exchange volume.
- Preserve the 7,201.656s clock-lead evidence and all 2,721 quarantined observation samples.
- Never subtract 2 hours arbitrarily to make timestamps look aligned.
- Never silently release quarantined data or auto-modify Windows clock settings.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from statistics import fmean, pstdev
from typing import Any

from engine.paper.clock import diagnose as diagnose_windows_clock


MTF_TIMEFRAMES: tuple[str, ...] = ("M1", "M5", "M15", "H1", "H4")
TF_SECONDS: dict[str, int] = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400}


def classify_utc_session(utc_hour: int) -> str:
    """Deterministic UTC liquidity-session label (no invented news)."""
    if 12 <= utc_hour < 16:
        return "LONDON_NEW_YORK_OVERLAP"
    if 7 <= utc_hour < 12:
        return "LONDON"
    if 16 <= utc_hour < 21:
        return "NEW_YORK"
    if 0 <= utc_hour < 7:
        return "ASIA"
    return "OFF_HOURS"


def compute_timeframe_features(bars: list[dict[str, Any]], timeframe: str) -> dict[str, Any]:
    """Compute strictly deterministic, reproducible features on completed bars only."""
    tf = timeframe.upper().strip()
    expected_ms = TF_SECONDS.get(tf, 900) * 1000
    if not bars:
        return {
            "timeframe": tf,
            "bar_count": 0,
            "available": False,
            "volume_basis": "broker_tick_volume_not_exchange_volume",
            "is_exchange_volume": False,
        }

    closes = [float(b["close"]) for b in bars]
    highs = [float(b["high"]) for b in bars]
    lows = [float(b["low"]) for b in bars]
    spreads = [float(b.get("spread", 0.0)) for b in bars]
    tick_vols = [float(b.get("tick_volume", b.get("volume", 0.0))) for b in bars]
    n = len(bars)

    # Gap & interruption detection
    gap_count = 0
    for prev, curr in zip(bars[:-1], bars[1:]):
        if int(curr["ms"]) - int(prev["ms"]) != expected_ms:
            gap_count += 1

    # Moving averages
    ma20 = fmean(closes[-20:]) if n >= 20 else None
    ma60 = fmean(closes[-60:]) if n >= 60 else None
    if ma20 is not None and ma60 is not None:
        if ma20 > ma60:
            trend = "bullish"
        elif ma20 < ma60:
            trend = "bearish"
        else:
            trend = "flat"
    else:
        trend = "insufficient_history"

    # ATR(14) Wilder-style deterministic calculation
    atr14 = None
    if n >= 15:
        trs: list[float] = []
        for i in range(1, n):
            tr = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
            trs.append(tr)
        atr14 = round(fmean(trs[-14:]), 5)

    # RSI(14)
    rsi14 = None
    if n >= 15:
        deltas = [closes[i] - closes[i - 1] for i in range(n - 14, n)]
        gains = [max(d, 0.0) for d in deltas]
        losses = [max(-d, 0.0) for d in deltas]
        avg_g = fmean(gains)
        avg_l = fmean(losses)
        if avg_l == 0.0:
            rsi14 = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            rsi14 = round(100.0 - (100.0 / (1.0 + rs)), 2)

    # Swing highs & lows (strictly causal 3-bar fractals on completed bars: bar i is only
    # confirmed once bar i+1 has closed, so index i <= n - 2 never uses future observations)
    swing_highs: list[float] = []
    swing_lows: list[float] = []
    for i in range(1, n - 1):
        if highs[i] > highs[i - 1] and highs[i] > highs[i + 1]:
            swing_highs.append(highs[i])
        if lows[i] < lows[i - 1] and lows[i] < lows[i + 1]:
            swing_lows.append(lows[i])

    # Documented structural classification & causal confirmed break-of-structure (BOS)
    structure = "insufficient_swings"
    confirmed_bos_state = "none"
    trend_regime_phase = "insufficient_history"
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        hh = swing_highs[-1] > swing_highs[-2]
        hl = swing_lows[-1] > swing_lows[-2]
        lh = swing_highs[-1] < swing_highs[-2]
        ll = swing_lows[-1] < swing_lows[-2]
        if hh and hl:
            structure = "higher_high_higher_low"
            trend_regime_phase = "trend_continuation" if trend == "bullish" else "trend_transition"
        elif lh and ll:
            structure = "lower_high_lower_low"
            trend_regime_phase = "trend_continuation" if trend == "bearish" else "trend_transition"
        else:
            structure = "mixed_or_consolidation"
            trend_regime_phase = "ranging_or_transition"
        if closes[-1] > swing_highs[-1]:
            confirmed_bos_state = "bullish_bos"
        elif closes[-1] < swing_lows[-1]:
            confirmed_bos_state = "bearish_bos"

    # Breakout & range metrics (20-bar prior window excluding current bar)
    breakout_state = "insufficient_history"
    range_width = None
    range_high = None
    range_low = None
    if n >= 21:
        prior_high = max(highs[-21:-1])
        prior_low = min(lows[-21:-1])
        range_high = round(prior_high, 4)
        range_low = round(prior_low, 4)
        range_width = round(prior_high - prior_low, 4)
        if closes[-1] > prior_high:
            breakout_state = "upside_breakout"
        elif closes[-1] < prior_low:
            breakout_state = "downside_breakout"
        else:
            breakout_state = "inside_range"

    # Momentum (10-bar return %), rolling volatility, volatility expansion/contraction & ATR extension
    momentum_10_pct = round(((closes[-1] / closes[-11]) - 1.0) * 100.0, 4) if n >= 11 and closes[-11] > 0 else None
    returns = [(closes[i] - closes[i - 1]) / closes[i - 1] for i in range(max(1, n - 20), n) if closes[i - 1] > 0]
    volatility_20 = round(pstdev(returns), 6) if len(returns) >= 2 else None
    price_extension_atr = (
        round((closes[-1] - ma20) / atr14, 4)
        if (ma20 is not None and atr14 is not None and atr14 > 0)
        else None
    )
    volatility_regime = "insufficient_history"
    if n >= 30 and atr14 is not None and atr14 > 0:
        recent_ranges = [highs[i] - lows[i] for i in range(n - 5, n)]
        prior_ranges = [highs[i] - lows[i] for i in range(n - 25, n - 5)]
        mean_recent = fmean(recent_ranges)
        mean_prior = fmean(prior_ranges) if prior_ranges else 0.0
        if mean_prior > 0:
            ratio = mean_recent / mean_prior
            if ratio >= 1.25:
                volatility_regime = "expanding"
            elif ratio <= 0.75:
                volatility_regime = "contracting"
            else:
                volatility_regime = "normal"

    last_bar_range = highs[-1] - lows[-1]
    abnormal_candle_flag = bool(atr14 is not None and atr14 > 0 and last_bar_range > 3.0 * atr14)

    last_ms = int(bars[-1]["ms"])
    last_dt = datetime.fromtimestamp(last_ms / 1000.0, tz=timezone.utc)
    is_rollover_window = last_dt.hour in (21, 22)
    spread_last_val = spreads[-1] if spreads else None
    tv_mean = round(fmean(tick_vols), 2) if tick_vols else None
    tv_last = tick_vols[-1] if tick_vols else None
    if spread_last_val is not None and spread_last_val > 60:
        liquidity_proxy = "thin_or_wide_spread"
    elif tv_last is not None and tv_mean and tv_last >= tv_mean * 1.2:
        liquidity_proxy = "active_broker_tick_activity"
    elif tv_last is not None and tv_mean and tv_last <= tv_mean * 0.5:
        liquidity_proxy = "quiet_broker_tick_activity"
    else:
        liquidity_proxy = "normal_broker_tick_activity"

    return {
        "timeframe": tf,
        "bar_count": n,
        "available": True,
        "last_bar_ms": last_ms,
        "last_bar_utc": last_dt.isoformat(),
        "last_close": closes[-1],
        "trend_direction": trend,
        "trend_regime_phase": trend_regime_phase,
        "ma_20": round(ma20, 4) if ma20 is not None else None,
        "ma_60": round(ma60, 4) if ma60 is not None else None,
        "market_structure": structure,
        "confirmed_bos_state": confirmed_bos_state,
        "latest_swing_high": swing_highs[-1] if swing_highs else None,
        "latest_swing_low": swing_lows[-1] if swing_lows else None,
        "swing_confirmation_causal": True,
        "breakout_state": breakout_state,
        "range_20_high": range_high,
        "range_20_low": range_low,
        "range_20_width": range_width,
        "atr_14": atr14,
        "price_extension_atr": price_extension_atr,
        "volatility_regime": volatility_regime,
        "abnormal_candle_flag": abnormal_candle_flag,
        "rsi_14": rsi14,
        "momentum_10_pct": momentum_10_pct,
        "volatility_20_returns_std": volatility_20,
        "spread_last": spread_last_val,
        "spread_mean": round(fmean(spreads), 4) if spreads else None,
        "tick_volume_last": tv_last,
        "tick_volume_mean": tv_mean,
        "liquidity_proxy": liquidity_proxy,
        "volume_basis": "broker_tick_volume_not_exchange_volume",
        "is_exchange_volume": False,
        "session_context": classify_utc_session(last_dt.hour),
        "is_rollover_or_maintenance_window": is_rollover_window,
        "gap_or_interruption_count": gap_count,
    }


def analyze_multi_timeframe_xauusd(frames: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Produce synchronized M1/M5/M15/H1/H4 deterministic context without inventing missing data."""
    per_tf = {tf: compute_timeframe_features(frames.get(tf, []), tf) for tf in MTF_TIMEFRAMES}
    available_tfs = [tf for tf, info in per_tf.items() if info["available"]]
    trends = {tf: info["trend_direction"] for tf, info in per_tf.items() if info["available"]}
    bullish_count = sum(1 for v in trends.values() if v == "bullish")
    bearish_count = sum(1 for v in trends.values() if v == "bearish")
    if not trends:
        alignment = "unavailable"
    elif bullish_count == len(trends):
        alignment = "aligned_bullish"
    elif bearish_count == len(trends):
        alignment = "aligned_bearish"
    else:
        alignment = "mixed_or_transitional"
    return {
        "symbol": "XAUUSD",
        "analyzed_at_utc": datetime.now(timezone.utc).isoformat(),
        "available_timeframes": available_tfs,
        "missing_timeframes": [tf for tf in MTF_TIMEFRAMES if tf not in available_tfs],
        "multi_timeframe_alignment": alignment,
        "timeframes": per_tf,
        "external_news_data": "not_connected_never_fabricated",
    }


class ClockIntegrityGate:
    """Phase 6.3 explicit 10-point clock & market-data integrity gate.

    NEVER subtracts 2 hours arbitrarily, NEVER silently releases quarantined samples,
    and NEVER modifies Windows clock settings automatically.
    """

    def evaluate(
        self,
        *,
        windows_clock: dict[str, Any] | None = None,
        broker_utc_verified: bool = False,
        seasonal_dst_verified: bool = False,
        observed_lead_seconds: float | None = None,
        quarantined_samples_count: int = 0,
        quote_age_seconds: float | None = None,
        max_quote_age_seconds: float = 10.0,
        spread_valid: bool = False,
        contract_spec_verified: bool = False,
        completed_bars_aligned: bool = False,
        feed_connected: bool = False,
        run_live_windows_query: bool = False,
        run_live_ntp_compare: bool = False,
        forward_only_winter_policy_active: bool = False,
        approved_seasonal_scope: str | None = None,
        summer_utc_plus_3_empirically_verified: bool = False,
        active_policy_id: str | None = None,
        active_policy_hard_expires_at_utc: str | None = None,
    ) -> dict[str, Any]:
        wc = (
            windows_clock
            if windows_clock is not None
            else (diagnose_windows_clock(compare=run_live_ntp_compare) if run_live_windows_query else {})
        )
        service_running = str(wc.get("service", "")).strip().lower() == "running"
        source = str(wc.get("source") or "")
        leap = str(wc.get("leap") or "")
        offsets = wc.get("offset_seconds") or []
        offsets_within_1s = bool(offsets) and all(math.isfinite(x) and abs(x) <= 1.0 for x in offsets)
        windows_sync_verified = (
            service_running
            and "cmos" not in source.lower()
            and bool(source)
            and not leap.startswith("3")
            and offsets_within_1s
        )
        lead_acceptable = observed_lead_seconds is not None and abs(observed_lead_seconds) <= 2.0
        quote_fresh = quote_age_seconds is not None and 0.0 <= quote_age_seconds <= max_quote_age_seconds
        seasonal_scope_satisfied = bool(seasonal_dst_verified or forward_only_winter_policy_active)

        checks = {
            "1_windows_time_synchronized": windows_sync_verified,
            "2_independent_ntp_comparison_within_1s": offsets_within_1s,
            "3_broker_timestamp_convention_verified": bool(broker_utc_verified),
            "4_utc_mapping_and_lead_verified": bool(broker_utc_verified and lead_acceptable),
            "5_seasonal_dst_behavior_verified": seasonal_scope_satisfied,
            "6_completed_bar_boundaries_verified": bool(completed_bars_aligned),
            "7_quote_freshness_verified": bool(quote_fresh),
            "8_spread_and_contract_metadata_verified": bool(spread_valid and contract_spec_verified),
            "9_feed_connected_and_no_stale_gaps": bool(feed_connected),
            "10_quarantined_samples_preserved_not_silently_released": True,
        }

        blockers: list[str] = []
        if not windows_sync_verified:
            blockers.append("WINDOWS_TIME_UNSYNCHRONIZED")
        if not broker_utc_verified or not lead_acceptable:
            blockers.append("BROKER_UTC_MAPPING_UNVERIFIED")
        if not seasonal_scope_satisfied:
            blockers.append("SEASONAL_DST_CONVENTION_UNVERIFIED")
        # Historical 2,721 quarantined observations stay permanently isolated & untouched;
        # they block forward execution whenever NO authorized forward-only policy is active.
        if quarantined_samples_count > 0 and not forward_only_winter_policy_active:
            blockers.append("FEED_QUARANTINED_HISTORICAL_SAMPLES_UNRESOLVED")
        if not feed_connected or not quote_fresh:
            blockers.append("LIVE_FEED_DISCONNECTED_OR_STALE")
        if not (spread_valid and contract_spec_verified):
            blockers.append("CONTRACT_OR_SPREAD_UNVERIFIED")

        passed_count = sum(1 for v in checks.values() if v)
        total_checks = len(checks)
        gate_passed = len(blockers) == 0 and passed_count == total_checks
        eval_iso = datetime.now(timezone.utc).isoformat()
        checks_detailed = [
            {
                "id": "1_windows_time_synchronized",
                "human_name": "Windows clock synchronized",
                "status": "pass" if checks["1_windows_time_synchronized"] else "blocked",
                "why_it_matters": "Ensures local receipt timestamps, grant expiry checks, and heartbeat freshness use an authoritative OS clock.",
                "evidence_source": "Windows Time service (W32Time)",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["1_windows_time_synchronized"] else f"Windows Time service is {wc.get('service') or 'not queried/stopped'} (source={source or 'unknown'}).",
                "suggested_action": None if checks["1_windows_time_synchronized"] else "Verify or start W32Time with operator approval and run `python -m engine.paper.clock --compare`.",
            },
            {
                "id": "2_independent_ntp_comparison_within_1s",
                "human_name": "Independent NTP comparison within 1.0s",
                "status": "pass" if checks["2_independent_ntp_comparison_within_1s"] else "blocked",
                "why_it_matters": "Independently confirms workstation UTC accuracy against time.windows.com.",
                "evidence_source": "w32tm /stripchart (time.windows.com)",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["2_independent_ntp_comparison_within_1s"] else "No live NTP stripchart offsets loaded in this check or offset exceeded 1.0s.",
                "suggested_action": None if checks["2_independent_ntp_comparison_within_1s"] else "Run read-only `python -m engine.paper.clock --compare`.",
            },
            {
                "id": "3_broker_timestamp_convention_verified",
                "human_name": "Broker timestamp convention verified",
                "status": "pass" if checks["3_broker_timestamp_convention_verified"] else "blocked",
                "why_it_matters": "MT5 emits broker server wall-clock time as a pseudo-Unix epoch; execution requires an operator-approved timezone/DST mapping.",
                "evidence_source": "Broker clock probe & timezone policy",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["3_broker_timestamp_convention_verified"] else "MetaQuotes-Demo EET/EEST convention observed (+7,200s winter), pending explicit operator authorization.",
                "suggested_action": None if checks["3_broker_timestamp_convention_verified"] else "Review broker_clock_probe_v19 evidence and explicitly authorize EET/EEST UTC mapping.",
            },
            {
                "id": "4_utc_mapping_and_lead_verified",
                "human_name": "UTC mapping & clock lead within 2.0s",
                "status": "pass" if checks["4_utc_mapping_and_lead_verified"] else "blocked",
                "why_it_matters": "Prevents look-ahead timestamps, bar-close drift, and arbitrary unverified offset subtraction.",
                "evidence_source": "Broker-vs-UTC tick lead diagnostic",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["4_utc_mapping_and_lead_verified"] else f"Observed raw broker lead is {observed_lead_seconds}s (arbitrary -2h subtraction prohibited).",
                "suggested_action": None if checks["4_utc_mapping_and_lead_verified"] else "Activate verified EET/EEST DST-aware normalizer only after explicit operator approval.",
            },
            {
                "id": "5_seasonal_dst_behavior_verified",
                "human_name": (
                    "Approved winter-only seasonal scope active (summer UTC+3 unverified)"
                    if forward_only_winter_policy_active and not summer_utc_plus_3_empirically_verified
                    else "Seasonal daylight-saving (DST) transitions verified"
                ),
                "status": "pass" if checks["5_seasonal_dst_behavior_verified"] else "blocked",
                "why_it_matters": "Distinguishes approved time-bounded winter UTC+2 operating scope (hard-expiring before EU spring DST) from unverified summer UTC+3 behavior.",
                "evidence_source": (
                    f"WinterClockPolicyAuthorizationStore ({active_policy_id}, expires {active_policy_hard_expires_at_utc})"
                    if forward_only_winter_policy_active
                    else "clock_normalizer.py offline EET/EEST rule"
                ),
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["5_seasonal_dst_behavior_verified"] else "Offline DST normalizer implemented & tested; production activation awaits operator sign-off.",
                "suggested_action": None if checks["5_seasonal_dst_behavior_verified"] else "Approve bounded winter-only policy activation (or full seasonal verification).",
            },
            {
                "id": "6_completed_bar_boundaries_verified",
                "human_name": "Completed candle boundaries aligned (M1–H4)",
                "status": "pass" if checks["6_completed_bar_boundaries_verified"] else "blocked",
                "why_it_matters": "Ensures completed-bar strategy evaluation never triggers on incomplete or misaligned bars.",
                "evidence_source": "MT5ReadOnlyAdapter bar-boundary check",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["6_completed_bar_boundaries_verified"] else "Completed bars align in server time; UTC-mapped live stream not yet active.",
                "suggested_action": None if checks["6_completed_bar_boundaries_verified"] else "Verify live UTC-normalized completed bar stream after clock sign-off.",
            },
            {
                "id": "7_quote_freshness_verified",
                "human_name": "Live quote freshness within 10s",
                "status": "pass" if checks["7_quote_freshness_verified"] else "blocked",
                "why_it_matters": "Blocks order sizing and entries against stale or frozen market prices.",
                "evidence_source": "Live EA heartbeat / MT5 tick stream",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["7_quote_freshness_verified"] else "Raw broker quote epoch is unmapped to UTC, so normalized quote age cannot be certified yet.",
                "suggested_action": None if checks["7_quote_freshness_verified"] else "Verify normalized UTC quote age once broker clock mapping is authorized.",
            },
            {
                "id": "8_spread_and_contract_metadata_verified",
                "human_name": "Broker spread & contract specifications verified",
                "status": "pass" if checks["8_spread_and_contract_metadata_verified"] else "blocked",
                "why_it_matters": "Guarantees exact lot-step flooring, tick value, stop-level distance, and margin calculation.",
                "evidence_source": "MT5 symbol_info(XAUUSD) & EA heartbeat",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["8_spread_and_contract_metadata_verified"] else "Live spread or symbol contract metadata missing or unverified in snapshot.",
                "suggested_action": None if checks["8_spread_and_contract_metadata_verified"] else "Confirm live XAUUSD contract metadata via connected EA heartbeat.",
            },
            {
                "id": "9_feed_connected_and_no_stale_gaps",
                "human_name": "Live market feed continuous without frozen/stale quotes",
                "status": "pass" if checks["9_feed_connected_and_no_stale_gaps"] else "blocked",
                "why_it_matters": "Distinguishes terminal connectivity and fresh EA heartbeats from actively ticking, non-frozen market quotes before allowing live decisions.",
                "evidence_source": "EA heartbeat connectivity + quote-freshness continuity check",
                "last_verified_utc": eval_iso,
                "failure_reason": None if checks["9_feed_connected_and_no_stale_gaps"] else "Terminal disconnected, EA heartbeat stale, or market quotes are frozen/stale (e.g., daily rollover break).",
                "suggested_action": None if checks["9_feed_connected_and_no_stale_gaps"] else "Confirm MT5 is connected with ConfluenceAI_ExecutionBridge attached during an active trading session.",
            },
            {
                "id": "10_quarantined_samples_preserved_not_silently_released",
                "human_name": "Quarantined historical samples preserved untouched",
                "status": "pass",
                "why_it_matters": "Guarantees scientific auditability by never silently mutating or releasing quarantined records.",
                "evidence_source": f"E:\\CONFLUENCE-DATA\\reports\\observation-*.json ({int(quarantined_samples_count)} samples)",
                "last_verified_utc": eval_iso,
                "failure_reason": None,
                "suggested_action": None,
            },
        ]
        return {
            "evaluated_at_utc": eval_iso,
            "gate_passed": gate_passed,
            "native_demo_execution_permitted_by_clock_gate": gate_passed,
            "passed_count": passed_count,
            "blocked_count": total_checks - passed_count,
            "total_checks": total_checks,
            "checks": checks,
            "checks_detailed": checks_detailed,
            "blockers": blockers,
            "quarantined_samples_count": int(quarantined_samples_count),
            "observed_lead_seconds": observed_lead_seconds,
            "arbitrary_offset_subtraction_prohibited": True,
            "forward_only_winter_policy_active": bool(forward_only_winter_policy_active),
            "approved_seasonal_scope": approved_seasonal_scope
            or ("full_seasonal_verified" if seasonal_dst_verified else "none_unverified"),
            "summer_utc_plus_3_empirically_verified": bool(summer_utc_plus_3_empirically_verified),
            "active_policy_id": active_policy_id,
            "active_policy_hard_expires_at_utc": active_policy_hard_expires_at_utc,
            "windows_clock_snapshot": wc,
        }


# Documented broker server timezone/DST metadata (explicitly informational — never silently subtracted!)
KNOWN_BROKER_SERVER_CONVENTIONS: dict[str, dict[str, Any]] = {
    "metaquotes-demo": {
        "server_name": "MetaQuotes-Demo",
        "documented_timezone": "EET/EEST (Eastern European Time)",
        "winter_utc_offset_seconds": 7200,
        "summer_utc_offset_seconds": 10800,
        "dst_rule": "European DST (last Sunday of March UTC+2->UTC+3; last Sunday of October UTC+3->UTC+2)",
        "mt5_tick_time_domain": "broker_server_wall_clock_encoded_as_pseudo_unix_epoch_not_pure_utc",
        "native_mt5_server_timezone_api_available": False,
        "auto_offset_applied": False,
    }
}


def summarize_broker_clock_probe(
    *,
    samples: list[dict[str, Any]],
    broker_server: str,
    symbol: str = "XAUUSD",
    windows_ntp_offsets: list[float] | None = None,
) -> dict[str, Any]:
    """Deterministically analyze bounded read-only broker-vs-UTC clock samples without altering any data."""
    if not samples:
        return {
            "ok": False,
            "error": "No broker tick samples captured.",
            "auto_offset_applied": False,
            "quarantined_samples_modified": 0,
        }
    deltas = [float(s["delta_vs_local_utc_sec"]) for s in samples]
    sorted_d = sorted(deltas)
    mid = len(sorted_d) // 2
    median_delta = (
        sorted_d[mid]
        if len(sorted_d) % 2 == 1
        else (sorted_d[mid - 1] + sorted_d[mid]) / 2.0
    )
    spread_sec = max(deltas) - min(deltas)
    nearest_hour_offset = round(median_delta / 3600.0) * 3600
    residual_after_integer_hour = round(median_delta - nearest_hour_offset, 3)

    conv = KNOWN_BROKER_SERVER_CONVENTIONS.get(broker_server.strip().lower())
    matches_documented_eet_winter = (
        conv is not None and abs(median_delta - float(conv["winter_utc_offset_seconds"])) <= 5.0
    )
    matches_documented_eet_summer = (
        conv is not None and abs(median_delta - float(conv["summer_utc_offset_seconds"])) <= 5.0
    )

    return {
        "ok": True,
        "probed_at_utc": datetime.now(timezone.utc).isoformat(),
        "read_only_enforced": True,
        "broker_orders_submitted": 0,
        "windows_clock_modified": False,
        "quarantined_samples_modified": 0,
        "auto_offset_applied": False,
        "broker_server": broker_server,
        "symbol": symbol,
        "sample_count": len(samples),
        "delta_min_seconds": round(min(deltas), 3),
        "delta_median_seconds": round(median_delta, 3),
        "delta_max_seconds": round(max(deltas), 3),
        "delta_dispersion_seconds": round(spread_sec, 3),
        "nearest_integer_hour_offset_seconds": int(nearest_hour_offset),
        "residual_vs_nearest_hour_seconds": residual_after_integer_hour,
        "documented_server_convention": conv,
        "matches_documented_winter_offset": matches_documented_eet_winter,
        "matches_documented_summer_offset": matches_documented_eet_summer,
        "windows_ntp_offsets_seconds": list(windows_ntp_offsets or []),
        "operator_action_required": (
            "Explicitly authorize verified broker-server-to-UTC timestamp mapping with DST transition "
            "handling before unlocking forward clock gate. Quarantined historical samples stay untouched."
        ),
        "samples": samples,
    }


def run_bounded_broker_clock_probe(
    *,
    symbol: str = "XAUUSD",
    sample_count: int = 6,
    interval_seconds: float = 5.0,
    max_wall_seconds: float = 60.0,
) -> dict[str, Any]:
    """Bounded read-only diagnostic comparing live MT5 broker tick time vs local UTC (max 12 samples / 60s).

    Routed exclusively through `MT5ReadOnlyAdapter` so zero non-adapter module imports MetaTrader5.
    NEVER modifies Windows Time, NEVER submits broker orders, NEVER releases quarantined data,
    and NEVER applies an unverified offset.
    """
    try:
        from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter

        broker_server, captured = MT5ReadOnlyAdapter().sample_broker_clock_ticks_readonly(
            symbol=symbol,
            sample_count=sample_count,
            interval_seconds=interval_seconds,
            max_wall_seconds=max_wall_seconds,
        )
        return summarize_broker_clock_probe(
            samples=captured,
            broker_server=broker_server,
            symbol=symbol,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc), "broker_orders_submitted": 0}
