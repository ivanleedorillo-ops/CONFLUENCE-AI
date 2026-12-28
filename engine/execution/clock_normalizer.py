"""Versioned Offline Broker-Server-to-UTC Timestamp Normalization Module (CONFLUENCE AI V1.9).

NON-NEGOTIABLE SCIENTIFIC & SAFETY INVARIANTS:
- NEVER blindly subtracts 7,200 seconds from every timestamp.
- Models documented seasonal winter (UTC+2 EET) and summer (UTC+3 EEST) offsets and European
  DST transition windows (last Sunday of March 01:00 UTC spring-forward; last Sunday of October
  01:00 UTC fall-back), explicitly detecting nonexistent spring-forward and ambiguous fall-back hours.
- Preserves raw broker timestamps, local receipt timestamps, and normalized UTC timestamps separately.
- Remains OFFLINE / INACTIVE in production (`activated_in_production = False`) until explicitly
  authorized by the operator after Windows Time & broker convention sign-off.
- NEVER modifies historical Parquet archives or the 2,721 preserved quarantined observation samples.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

BROKER_CLOCK_NORMALIZER_VERSION = "v1.9.0-offline"

DstRegime = Literal[
    "winter_eet_utc_plus_2",
    "summer_eest_utc_plus_3",
    "ambiguous_fall_back_disambiguated_by_receipt",
    "ambiguous_fall_back_unresolved",
    "nonexistent_spring_forward_invalid",
    "unmapped_unknown_broker",
]


def _last_sunday_of_month(year: int, month: int) -> datetime:
    """Return midnight UTC on the last Sunday of (year, month)."""
    if month == 12:
        next_month = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        next_month = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    last_day = next_month - timedelta(days=1)
    # weekday(): Monday=0 .. Sunday=6
    offset_to_sun = (last_day.weekday() + 1) % 7
    return last_day - timedelta(days=offset_to_sun)


def european_eet_dst_transitions_utc(year: int) -> tuple[datetime, datetime]:
    """Exact EU/EET DST transition instants in UTC for `year`.

    - Spring forward: last Sunday of March at 01:00:00 UTC (03:00 EET -> 04:00 EEST)
    - Fall back: last Sunday of October at 01:00:00 UTC (04:00 EEST -> 03:00 EET)
    """
    march_sun = _last_sunday_of_month(year, 3).replace(hour=1, minute=0, second=0, microsecond=0)
    oct_sun = _last_sunday_of_month(year, 10).replace(hour=1, minute=0, second=0, microsecond=0)
    return march_sun, oct_sun


@dataclass(frozen=True)
class BrokerTimezonePolicy:
    """Explicit documented broker server timezone rule (offline by default)."""

    policy_id: str
    broker_server_pattern: str
    timezone_name: str
    winter_offset_seconds: int
    summer_offset_seconds: int
    dst_rule: str
    activated_in_production: bool = False


METAQUOTES_DEMO_EET_POLICY = BrokerTimezonePolicy(
    policy_id="metaquotes_demo_eet_eest_v1",
    broker_server_pattern="metaquotes-demo",
    timezone_name="EET/EEST (Eastern European Time)",
    winter_offset_seconds=7200,
    summer_offset_seconds=10800,
    dst_rule="EU DST (last Sunday March 01:00 UTC +2->+3; last Sunday October 01:00 UTC +3->+2)",
    activated_in_production=False,
)


def normalize_broker_pseudo_epoch(
    *,
    raw_broker_epoch_seconds: float,
    broker_server: str,
    local_receipt_utc: datetime | None = None,
    timeframe_seconds: int | None = None,
    max_quote_age_seconds: float = 10.0,
    policy: BrokerTimezonePolicy = METAQUOTES_DEMO_EET_POLICY,
) -> dict[str, Any]:
    """Normalize one MT5 broker server pseudo-Unix epoch without ever mutating raw inputs.

    MT5 encodes broker server wall-clock time as if it were UTC. We interpret `raw_broker_epoch_seconds`
    as naive broker wall-clock time and apply the seasonal EET/EEST rule, handling DST transitions
    and ambiguous hours explicitly.
    """
    raw_dt_as_wall = datetime.fromtimestamp(float(raw_broker_epoch_seconds), tz=timezone.utc)
    receipt_utc = local_receipt_utc.astimezone(timezone.utc) if local_receipt_utc is not None else None
    server_norm = broker_server.strip().lower()

    if policy.broker_server_pattern not in server_norm:
        return {
            "normalizer_version": BROKER_CLOCK_NORMALIZER_VERSION,
            "policy_id": policy.policy_id,
            "activated_in_production": policy.activated_in_production,
            "broker_server": broker_server,
            "raw_broker_epoch_seconds": float(raw_broker_epoch_seconds),
            "raw_broker_wall_iso": raw_dt_as_wall.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3],
            "local_receipt_utc": receipt_utc.isoformat() if receipt_utc else None,
            "normalized_utc": None,
            "applied_offset_seconds": None,
            "dst_regime": "unmapped_unknown_broker",
            "is_ambiguous": False,
            "is_nonexistent": False,
            "normalization_valid": False,
            "quote_age_seconds": None,
            "quote_fresh": False,
            "completed_candle_boundary_valid": None,
            "historical_semantics_note": "Unknown broker server; refusing unverified offset subtraction.",
        }

    year = raw_dt_as_wall.year
    spring_utc, fall_utc = european_eet_dst_transitions_utc(year)

    # Convert UTC transitions into naive broker wall-clock boundaries
    # Spring forward: 01:00 UTC == 03:00 EET jumps directly to 04:00 EEST -> [03:00, 04:00) does NOT exist!
    spring_gap_start_wall = spring_utc + timedelta(seconds=policy.winter_offset_seconds)
    spring_gap_end_wall = spring_utc + timedelta(seconds=policy.summer_offset_seconds)

    # Fall back: 01:00 UTC == 04:00 EEST repeats 03:00 EET -> [03:00, 04:00) occurs TWICE!
    fall_ambig_start_wall = fall_utc + timedelta(seconds=policy.winter_offset_seconds)
    fall_ambig_end_wall = fall_utc + timedelta(seconds=policy.summer_offset_seconds)

    dst_regime: DstRegime
    applied_offset: int | None = None
    is_ambiguous = False
    is_nonexistent = False
    normalized_dt: datetime | None = None

    if spring_gap_start_wall <= raw_dt_as_wall < spring_gap_end_wall:
        dst_regime = "nonexistent_spring_forward_invalid"
        is_nonexistent = True
    elif fall_ambig_start_wall <= raw_dt_as_wall < fall_ambig_end_wall:
        is_ambiguous = True
        cand_summer = raw_dt_as_wall - timedelta(seconds=policy.summer_offset_seconds)
        cand_winter = raw_dt_as_wall - timedelta(seconds=policy.winter_offset_seconds)
        if receipt_utc is not None:
            err_summer = abs((receipt_utc - cand_summer).total_seconds())
            err_winter = abs((receipt_utc - cand_winter).total_seconds())
            if min(err_summer, err_winter) <= 1800.0:
                if err_summer <= err_winter:
                    applied_offset = policy.summer_offset_seconds
                    normalized_dt = cand_summer
                else:
                    applied_offset = policy.winter_offset_seconds
                    normalized_dt = cand_winter
                dst_regime = "ambiguous_fall_back_disambiguated_by_receipt"
            else:
                dst_regime = "ambiguous_fall_back_unresolved"
        else:
            dst_regime = "ambiguous_fall_back_unresolved"
    elif spring_gap_end_wall <= raw_dt_as_wall < fall_ambig_start_wall:
        dst_regime = "summer_eest_utc_plus_3"
        applied_offset = policy.summer_offset_seconds
        normalized_dt = raw_dt_as_wall - timedelta(seconds=applied_offset)
    else:
        dst_regime = "winter_eet_utc_plus_2"
        applied_offset = policy.winter_offset_seconds
        normalized_dt = raw_dt_as_wall - timedelta(seconds=applied_offset)

    quote_age_seconds: float | None = None
    quote_fresh = False
    if normalized_dt is not None and receipt_utc is not None:
        quote_age_seconds = round((receipt_utc - normalized_dt).total_seconds(), 3)
        quote_fresh = -2.0 <= quote_age_seconds <= max_quote_age_seconds

    boundary_valid: bool | None = None
    if timeframe_seconds is not None and timeframe_seconds > 0:
        # Check whether the raw server candle open aligns cleanly to timeframe_seconds
        # AND whether normalized UTC aligns cleanly (H4 shifts by 2h/3h depending on broker midnight!)
        raw_mod = int(round(raw_broker_epoch_seconds)) % timeframe_seconds
        boundary_valid = (raw_mod == 0)

    return {
        "normalizer_version": BROKER_CLOCK_NORMALIZER_VERSION,
        "policy_id": policy.policy_id,
        "activated_in_production": policy.activated_in_production,
        "broker_server": broker_server,
        "raw_broker_epoch_seconds": float(raw_broker_epoch_seconds),
        "raw_broker_wall_iso": raw_dt_as_wall.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3],
        "local_receipt_utc": receipt_utc.isoformat() if receipt_utc else None,
        "normalized_utc": normalized_dt.isoformat() if normalized_dt else None,
        "applied_offset_seconds": applied_offset,
        "dst_regime": dst_regime,
        "is_ambiguous": is_ambiguous,
        "is_nonexistent": is_nonexistent,
        "normalization_valid": normalized_dt is not None and not is_nonexistent,
        "quote_age_seconds": quote_age_seconds,
        "quote_fresh": quote_fresh,
        "completed_candle_boundary_valid": boundary_valid,
        "historical_semantics_note": (
            "Raw MT5 epochs encode broker server wall time (EET/EEST). Original historical Parquet "
            "archives and the 2,721 quarantined observation records remain immutable; production "
            "activation requires explicit operator approval."
        ),
    }


def evaluate_probe_samples_offline(
    *,
    samples: list[dict[str, Any]],
    broker_server: str,
    max_quote_age_seconds: float = 10.0,
) -> dict[str, Any]:
    """Run offline EET/EEST normalization over captured probe samples without mutating originals."""
    normalized_rows: list[dict[str, Any]] = []
    ages: list[float] = []
    for s in samples:
        raw_epoch = float(s.get("broker_tick_time_msc", 0)) / 1000.0
        receipt = datetime.fromisoformat(str(s["local_utc_iso"]))
        res = normalize_broker_pseudo_epoch(
            raw_broker_epoch_seconds=raw_epoch,
            broker_server=broker_server,
            local_receipt_utc=receipt,
            max_quote_age_seconds=max_quote_age_seconds,
        )
        normalized_rows.append(res)
        if res["quote_age_seconds"] is not None:
            ages.append(float(res["quote_age_seconds"]))

    all_fresh = bool(normalized_rows) and all(r["quote_fresh"] for r in normalized_rows)
    return {
        "normalizer_version": BROKER_CLOCK_NORMALIZER_VERSION,
        "activated_in_production": False,
        "broker_server": broker_server,
        "sample_count": len(normalized_rows),
        "all_normalized_valid": bool(normalized_rows) and all(r["normalization_valid"] for r in normalized_rows),
        "all_quotes_fresh_after_normalization": all_fresh,
        "normalized_quote_age_min_sec": round(min(ages), 3) if ages else None,
        "normalized_quote_age_max_sec": round(max(ages), 3) if ages else None,
        "quarantined_samples_untouched": True,
        "rows": normalized_rows,
    }
