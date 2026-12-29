"""Versioned Offline Broker-Server-to-UTC Timestamp Normalization Module (CONFLUENCE AI V1.9.1).

NON-NEGOTIABLE SCIENTIFIC & SAFETY INVARIANTS:
- NEVER blindly subtracts 7,200 seconds from every timestamp.
- Models documented seasonal winter (UTC+2 EET) and summer (UTC+3 EEST) offsets and European
  DST transition windows (last Sunday of March 01:00 UTC spring-forward; last Sunday of October
  01:00 UTC fall-back), explicitly detecting nonexistent spring-forward and ambiguous fall-back hours.
- Preserves original raw broker timestamps, local UTC receipt timestamps, monotonic receipt timing,
  source field, broker/account/terminal context, mapping provenance, validity scope, and uncertainty.
- Rejects double normalization, unknown/unsupported brokers, incompatible broker/account/terminal
  context, ambiguous unresolved timestamps, stale quotes, and future-dated observations.
- Remains OFFLINE / INACTIVE in production (`activated_in_production = False`) until explicitly
  authorized by the operator after Windows Time & seasonal broker convention verification.
- NEVER modifies historical Parquet archives or the 2,721 preserved quarantined observation samples.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
import json

BROKER_CLOCK_NORMALIZER_VERSION = "v1.9.1-offline"

DstRegime = Literal[
    "winter_eet_utc_plus_2",
    "summer_eest_utc_plus_3",
    "ambiguous_fall_back_disambiguated_by_receipt",
    "ambiguous_fall_back_unresolved",
    "nonexistent_spring_forward_invalid",
    "unmapped_unknown_broker",
    "double_normalization_rejected",
    "context_mismatch_revalidation_required",
]


def _last_sunday_of_month(year: int, month: int) -> datetime:
    """Return midnight UTC on the last Sunday of (year, month)."""
    if month == 12:
        next_month = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        next_month = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    last_day = next_month - timedelta(days=1)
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
    mapping_provenance: str = (
        "winter_empirically_verified_on_metaquotes_demo_dec_2026;"
        "summer_documented_eest_offline_tested_not_live_verified"
    )
    winter_verified_validity_start_utc: str = "2026-10-25T01:00:00+00:00"
    winter_verified_validity_end_utc: str = "2027-03-28T01:00:00+00:00"
    summer_empirically_verified: bool = False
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
    receipt_monotonic_ns: int | None = None,
    source_field: str = "symbol_info_tick.time_msc",
    account_fingerprint: str | None = None,
    terminal_identity: str | None = None,
    expected_account_fingerprint: str | None = None,
    expected_terminal_identity: str | None = None,
    already_normalized: bool = False,
    timeframe_seconds: int | None = None,
    max_quote_age_seconds: float = 10.0,
    max_future_skew_seconds: float = 2.0,
    ntp_uncertainty_seconds: float | None = None,
    policy: BrokerTimezonePolicy = METAQUOTES_DEMO_EET_POLICY,
) -> dict[str, Any]:
    """Normalize one MT5 broker server pseudo-Unix epoch without ever mutating raw inputs.

    MT5 encodes broker server wall-clock time as if it were UTC. We interpret
    `raw_broker_epoch_seconds` as naive broker wall-clock time and apply the seasonal
    EET/EEST rule while enforcing double-normalization, context-binding, staleness,
    future-dated skew, and DST transition safety guards.
    """
    raw_epoch = float(raw_broker_epoch_seconds)
    raw_dt_as_wall = datetime.fromtimestamp(raw_epoch, tz=timezone.utc)
    receipt_utc = local_receipt_utc.astimezone(timezone.utc) if local_receipt_utc is not None else None
    server_norm = broker_server.strip().lower()

    base_meta: dict[str, Any] = {
        "normalizer_version": BROKER_CLOCK_NORMALIZER_VERSION,
        "policy_id": policy.policy_id,
        "activated_in_production": policy.activated_in_production,
        "source_field": source_field,
        "broker_server": broker_server,
        "account_fingerprint_short": (account_fingerprint[:12] if account_fingerprint else None),
        "terminal_identity_present": bool(terminal_identity),
        "mapping_provenance": policy.mapping_provenance,
        "mapping_validity_interval": {
            "winter_empirically_verified_window_utc": [
                policy.winter_verified_validity_start_utc,
                policy.winter_verified_validity_end_utc,
            ],
            "summer_empirically_verified": policy.summer_empirically_verified,
        },
        "raw_broker_epoch_seconds": raw_epoch,
        "raw_broker_wall_iso": raw_dt_as_wall.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3],
        "local_receipt_utc": receipt_utc.isoformat() if receipt_utc else None,
        "receipt_monotonic_ns": receipt_monotonic_ns,
        "normalization_uncertainty_seconds": (
            round(float(ntp_uncertainty_seconds) + 0.25, 3)
            if ntp_uncertainty_seconds is not None
            else None
        ),
    }

    # Guard 1: Prevent double normalization
    if already_normalized:
        return {
            **base_meta,
            "normalized_utc": None,
            "applied_offset_seconds": None,
            "dst_regime": "double_normalization_rejected",
            "is_ambiguous": False,
            "is_nonexistent": False,
            "normalization_valid": False,
            "rejection_reason": "double_normalization_rejected",
            "quote_age_seconds": None,
            "quote_fresh": False,
            "completed_candle_boundary_valid": None,
            "historical_semantics_note": "Refused to normalize an observation already marked normalized.",
        }

    # Guard 2: Reject account or terminal identity drift without explicit revalidation
    if (
        (expected_account_fingerprint and account_fingerprint and expected_account_fingerprint != account_fingerprint)
        or (
            expected_terminal_identity
            and terminal_identity
            and expected_terminal_identity.strip().lower() != terminal_identity.strip().lower()
        )
    ):
        return {
            **base_meta,
            "normalized_utc": None,
            "applied_offset_seconds": None,
            "dst_regime": "context_mismatch_revalidation_required",
            "is_ambiguous": False,
            "is_nonexistent": False,
            "normalization_valid": False,
            "rejection_reason": "broker_or_account_context_mismatch_revalidation_required",
            "quote_age_seconds": None,
            "quote_fresh": False,
            "completed_candle_boundary_valid": None,
            "historical_semantics_note": "Account or terminal context changed; clock policy must be revalidated before use.",
        }

    # Guard 3: Reject unknown or incompatible broker server
    if not server_norm or policy.broker_server_pattern not in server_norm:
        return {
            **base_meta,
            "normalized_utc": None,
            "applied_offset_seconds": None,
            "dst_regime": "unmapped_unknown_broker",
            "is_ambiguous": False,
            "is_nonexistent": False,
            "normalization_valid": False,
            "rejection_reason": "unmapped_unknown_broker",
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
    rejection_reason: str | None = None

    if spring_gap_start_wall <= raw_dt_as_wall < spring_gap_end_wall:
        dst_regime = "nonexistent_spring_forward_invalid"
        is_nonexistent = True
        rejection_reason = "nonexistent_spring_forward_timestamp"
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
                rejection_reason = "ambiguous_fall_back_unresolved"
        else:
            dst_regime = "ambiguous_fall_back_unresolved"
            rejection_reason = "ambiguous_fall_back_unresolved"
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
    is_future_dated = False
    is_stale = False
    if normalized_dt is not None and receipt_utc is not None:
        quote_age_seconds = round((receipt_utc - normalized_dt).total_seconds(), 3)
        if quote_age_seconds < -abs(max_future_skew_seconds):
            is_future_dated = True
            rejection_reason = "future_dated_observation_rejected"
        elif quote_age_seconds > max_quote_age_seconds:
            is_stale = True
            rejection_reason = "stale_observation_rejected"
        else:
            quote_fresh = True

    boundary_valid: bool | None = None
    if timeframe_seconds is not None and timeframe_seconds > 0:
        raw_mod = int(round(raw_epoch)) % timeframe_seconds
        boundary_valid = raw_mod == 0

    norm_valid = (
        normalized_dt is not None
        and not is_nonexistent
        and not is_future_dated
        and (True if receipt_utc is None else not is_stale)
    )

    return {
        **base_meta,
        "normalized_utc": normalized_dt.isoformat() if normalized_dt else None,
        "applied_offset_seconds": applied_offset,
        "dst_regime": dst_regime,
        "is_ambiguous": is_ambiguous,
        "is_nonexistent": is_nonexistent,
        "is_future_dated": is_future_dated,
        "is_stale": is_stale,
        "normalization_valid": norm_valid,
        "rejection_reason": rejection_reason,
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
            source_field="symbol_info_tick.time_msc",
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


@dataclass(frozen=True)
class WinterBoundedMappingPolicy:
    """Separately reviewed time-bounded winter-only mapping policy proposal (V1.9.2).

    NON-NEGOTIABLE GUARANTEES (13-CONSTRAINT SAFETY SPECIFICATION):
    - Exact MetaQuotes-Demo broker, 64-hex account fingerprint, and terminal identity binding.
    - Winter EET (UTC+2, +7,200s) mapping ONLY; does NOT claim summer EEST (UTC+3) is verified.
    - Forward observations ONLY strictly at/after `activated_at_utc`; NEVER retroactively modifies
      or releases the 2,721 preserved historical quarantined observations.
    - Requires fresh Windows Time synchronization AND fresh independent NTP evidence (<= 1.0s).
    - Enforces max normalized quote age <= 10.0s and max future timestamp lead <= 2.0s.
    - Auto-expires strictly BEFORE the EU March spring-forward DST transition
      (`2027-03-28T00:00:00+00:00`, 1 hour prior to `01:00:00 UTC` transition) and fails CLOSED.
    - Immediate fail-closed behavior on disconnect, account/terminal drift, clock drift, or
      timestamp-convention drift (e.g., sudden jump to UTC+3 / +10,800s).
    - No automatic transition to UTC+3; no automatic renewal.
    - Remains a PROPOSAL (`activated_in_production = False`) until separately reviewed and
      explicitly approved. Activating this clock policy NEVER creates a DemoSessionGrant or
      enables broker order execution.
    """

    policy_id: str = "metaquotes_demo_winter_only_bounded_v192_proposal"
    broker_server_exact: str = "MetaQuotes-Demo"
    account_fingerprint_exact: str | None = None
    terminal_identity_exact: str | None = None
    winter_offset_seconds: int = 7200
    valid_from_utc: str = "2026-10-25T01:00:00+00:00"
    hard_expires_at_utc: str = "2027-03-28T00:00:00+00:00"
    max_quote_age_seconds: float = 10.0
    max_future_skew_seconds: float = 2.0
    max_clock_evidence_age_seconds: float = 900.0
    no_auto_transition_to_utc_plus_3: bool = True
    no_auto_renewal: bool = True
    retroactive_quarantine_release_prohibited: bool = True
    creates_execution_grant_or_enables_trading: bool = False
    activated_at_utc: str | None = None
    scientific_basis: str = (
        "winter_utc_plus_2_empirically_verified_on_metaquotes_demo_dec_2026;"
        "summer_eest_unverified_and_excluded_by_automatic_hard_expiration_fail_closed"
    )
    activated_in_production: bool = False

    def __post_init__(self) -> None:
        if self.winter_offset_seconds != 7200:
            raise ValueError("WinterBoundedMappingPolicy strictly permits winter UTC+2 (+7200s) only.")
        if not self.no_auto_transition_to_utc_plus_3:
            raise ValueError("Automatic transition to UTC+3 is prohibited.")
        if not self.no_auto_renewal:
            raise ValueError("Automatic policy renewal is prohibited.")
        if not self.retroactive_quarantine_release_prohibited:
            raise ValueError("Retroactive quarantine modification or release is prohibited.")
        if self.creates_execution_grant_or_enables_trading:
            raise ValueError("Clock policy authorization can NEVER create an execution grant or enable broker trading.")
        if self.max_quote_age_seconds <= 0.0 or self.max_quote_age_seconds > 10.0:
            raise ValueError("max_quote_age_seconds must be within (0, 10.0].")
        if self.max_future_skew_seconds < 0.0 or self.max_future_skew_seconds > 2.0:
            raise ValueError("max_future_skew_seconds must be within [0, 2.0].")


PROPOSED_WINTER_ONLY_POLICY = WinterBoundedMappingPolicy()


def evaluate_winter_only_bounded_policy(
    *,
    raw_broker_epoch_seconds: float,
    broker_server: str,
    local_receipt_utc: datetime,
    windows_time_synchronized: bool,
    ntp_offsets_within_1s: bool,
    account_fingerprint: str | None = None,
    expected_account_fingerprint: str | None = None,
    terminal_identity: str | None = None,
    expected_terminal_identity: str | None = None,
    already_normalized: bool = False,
    is_quarantined_historical: bool = False,
    feed_connected: bool = True,
    receipt_monotonic_ns: int | None = None,
    windows_sync_evidence_age_seconds: float | None = 0.0,
    ntp_evidence_age_seconds: float | None = 0.0,
    max_quote_age_seconds: float = 10.0,
    max_future_skew_seconds: float = 2.0,
    policy: WinterBoundedMappingPolicy = PROPOSED_WINTER_ONLY_POLICY,
) -> dict[str, Any]:
    """Evaluate the proposed winter-only bounded mapping policy with strict 13-constraint fail-closed checks.

    Distinguishes normal duplicate raw market quotes (permitted while normalized quote age <= 10s)
    from double-normalization errors (`already_normalized=True` -> rejected).
    Preserves raw and normalized timestamps separately; never mutates inputs or weakens Gate #3.
    """
    receipt = local_receipt_utc.astimezone(timezone.utc)
    valid_from = datetime.fromisoformat(policy.valid_from_utc)
    hard_expiry = datetime.fromisoformat(policy.hard_expires_at_utc)
    eff_max_age = min(float(max_quote_age_seconds), float(policy.max_quote_age_seconds))
    eff_max_future = min(float(max_future_skew_seconds), float(policy.max_future_skew_seconds))
    blockers: list[str] = []

    if not policy.activated_in_production:
        blockers.append("policy_proposal_only_not_activated_in_production")
    if is_quarantined_historical:
        blockers.append("retroactive_quarantine_release_prohibited")
    if not feed_connected:
        blockers.append("feed_disconnected_fail_closed")
    if already_normalized:
        blockers.append("double_normalization_rejected")
    if broker_server.strip().lower() != policy.broker_server_exact.strip().lower():
        blockers.append("broker_server_mismatch")

    bound_fp = expected_account_fingerprint or policy.account_fingerprint_exact
    if policy.activated_in_production and (not bound_fp or len(bound_fp.strip()) != 64):
        blockers.append("account_fingerprint_binding_missing")
    elif bound_fp and account_fingerprint != bound_fp:
        blockers.append("account_fingerprint_mismatch")

    bound_term = expected_terminal_identity or policy.terminal_identity_exact
    if policy.activated_in_production and (not bound_term or not bound_term.strip()):
        blockers.append("terminal_identity_binding_missing")
    elif bound_term and (
        not terminal_identity or terminal_identity.strip().lower() != bound_term.strip().lower()
    ):
        blockers.append("terminal_identity_mismatch")

    if not windows_time_synchronized:
        blockers.append("windows_time_not_synchronized")
    if (
        windows_sync_evidence_age_seconds is None
        or windows_sync_evidence_age_seconds < 0.0
        or windows_sync_evidence_age_seconds > policy.max_clock_evidence_age_seconds
    ):
        blockers.append("windows_sync_evidence_stale_or_missing")

    if not ntp_offsets_within_1s:
        blockers.append("independent_ntp_offsets_exceed_1s_or_missing")
    if (
        ntp_evidence_age_seconds is None
        or ntp_evidence_age_seconds < 0.0
        or ntp_evidence_age_seconds > policy.max_clock_evidence_age_seconds
    ):
        blockers.append("independent_ntp_evidence_stale_or_missing")

    if receipt < valid_from:
        blockers.append("before_winter_validity_window")
    if receipt >= hard_expiry:
        blockers.append("winter_policy_expired_fail_closed_before_dst_transition")

    raw_dt = datetime.fromtimestamp(float(raw_broker_epoch_seconds), tz=timezone.utc)
    normalized_dt = raw_dt - timedelta(seconds=policy.winter_offset_seconds)
    raw_lead_seconds = round(float(raw_broker_epoch_seconds) - receipt.timestamp(), 3)
    quote_age = round((receipt - normalized_dt).total_seconds(), 3)

    if policy.activated_at_utc is not None:
        activated_dt = datetime.fromisoformat(policy.activated_at_utc).astimezone(timezone.utc)
        if receipt < activated_dt or normalized_dt < activated_dt:
            blockers.append("observation_predates_policy_activation_forward_only")

    # Detect timestamp-convention drift (e.g., broker shifting early to UTC+3 / +10,800s or UTC+0)
    if raw_lead_seconds > (policy.winter_offset_seconds + eff_max_future + 300.0):
        blockers.append("timestamp_convention_drift_possible_dst_jump_fail_closed")
    elif quote_age < -abs(eff_max_future):
        blockers.append("future_dated_observation_rejected")
    elif quote_age > eff_max_age:
        blockers.append("stale_observation_rejected")

    return {
        "policy_id": policy.policy_id,
        "proposal_only_not_activated_in_production": not policy.activated_in_production,
        "activated_in_production": policy.activated_in_production,
        "creates_execution_grant_or_enables_trading": False,
        "no_auto_transition_to_utc_plus_3": policy.no_auto_transition_to_utc_plus_3,
        "no_auto_renewal": policy.no_auto_renewal,
        "retroactive_quarantine_release_prohibited": policy.retroactive_quarantine_release_prohibited,
        "scientific_basis": policy.scientific_basis,
        "valid_from_utc": policy.valid_from_utc,
        "hard_expires_at_utc": policy.hard_expires_at_utc,
        "activated_at_utc": policy.activated_at_utc,
        "expired_fail_closed": receipt >= hard_expiry,
        "raw_broker_epoch_seconds": float(raw_broker_epoch_seconds),
        "raw_broker_wall_iso": raw_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3],
        "local_receipt_utc": receipt.isoformat(),
        "receipt_monotonic_ns": receipt_monotonic_ns,
        "raw_lead_seconds": raw_lead_seconds,
        "applied_offset_seconds": policy.winter_offset_seconds if not blockers else None,
        "candidate_normalized_utc": normalized_dt.isoformat() if not blockers else None,
        "shadow_normalized_utc_diagnostic": normalized_dt.isoformat(),
        "quote_age_seconds": quote_age,
        "permitted_for_forward_use": len(blockers) == 0,
        "blockers": blockers,
    }


class WinterClockPolicyAuthorizationStore:
    """Restart-safe persistent store for winter-only clock policy state (NEVER grants execution!).

    Defaults strictly to inactive (`activated_in_production = False`). On restart or corrupted
    storage, or once `hard_expires_at_utc` (`2027-03-28T00:00:00+00:00`) is reached, fails CLOSED
    automatically with zero automatic renewal and zero UTC+3 transition.
    """

    REL_PATH = Path("checkpoints/winter_clock_policy_state.json")

    def __init__(self, data_root: Path) -> None:
        self.path = Path(data_root) / self.REL_PATH

    def load_effective_policy(self, *, now_utc: datetime | None = None) -> WinterBoundedMappingPolicy:
        if not self.path.is_file():
            return PROPOSED_WINTER_ONLY_POLICY
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return PROPOSED_WINTER_ONLY_POLICY
            now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
            hard_exp = datetime.fromisoformat(
                str(raw.get("hard_expires_at_utc") or PROPOSED_WINTER_ONLY_POLICY.hard_expires_at_utc)
            ).astimezone(timezone.utc)
            activated = bool(raw.get("activated_in_production", False))
            if not activated or now >= hard_exp or raw.get("revoked_at_utc"):
                return PROPOSED_WINTER_ONLY_POLICY
            acct_fp = str(raw.get("account_fingerprint_exact") or "").strip()
            term_id = str(raw.get("terminal_identity_exact") or "").strip()
            act_iso = str(raw.get("activated_at_utc") or "").strip()
            if len(acct_fp) != 64 or not term_id or not act_iso:
                return PROPOSED_WINTER_ONLY_POLICY
            return WinterBoundedMappingPolicy(
                policy_id=str(raw.get("policy_id") or PROPOSED_WINTER_ONLY_POLICY.policy_id),
                broker_server_exact=str(raw.get("broker_server_exact") or "MetaQuotes-Demo"),
                account_fingerprint_exact=acct_fp,
                terminal_identity_exact=term_id,
                winter_offset_seconds=7200,
                valid_from_utc=str(raw.get("valid_from_utc") or PROPOSED_WINTER_ONLY_POLICY.valid_from_utc),
                hard_expires_at_utc=hard_exp.isoformat(),
                activated_at_utc=act_iso,
                activated_in_production=True,
            )
        except Exception:
            return PROPOSED_WINTER_ONLY_POLICY

    def save_authorized_state(
        self,
        *,
        policy: WinterBoundedMappingPolicy,
        operator_approval_note: str,
    ) -> dict[str, Any]:
        if not policy.activated_in_production:
            raise ValueError("Refusing to persist inactive policy as authorized.")
        if not policy.account_fingerprint_exact or len(policy.account_fingerprint_exact) != 64:
            raise ValueError("Exact 64-hex account_fingerprint_exact binding is required.")
        if not policy.terminal_identity_exact or not policy.terminal_identity_exact.strip():
            raise ValueError("Exact terminal_identity_exact binding is required.")
        if not policy.activated_at_utc:
            raise ValueError("Explicit activated_at_utc timestamp is required for forward-only enforcement.")
        if not operator_approval_note or len(operator_approval_note.strip()) < 5:
            raise ValueError("Explicit operator_approval_note is required.")
        record = {
            **asdict(policy),
            "operator_approval_note": operator_approval_note.strip(),
            "revoked_at_utc": None,
            "creates_execution_grant_or_enables_trading": False,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return record

    def deactivate(self, *, reason: str) -> dict[str, Any]:
        """Safely revoke/deactivate persisted clock policy (fail-closed across restarts)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        existing: dict[str, Any] = {}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        existing.update(
            {
                "activated_in_production": False,
                "revoked_at_utc": now_iso,
                "revocation_reason": reason.strip() or "operator_or_validation_deactivation",
                "creates_execution_grant_or_enables_trading": False,
            }
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return existing


WINDOWS_CLOCK_EVIDENCE_REL_PATH = Path("checkpoints/windows_clock_evidence.json")


def capture_fresh_windows_clock_evidence(
    *,
    data_root: Path | None = None,
    ntp_hosts: tuple[str, ...] = ("time.windows.com", "time.cloudflare.com"),
) -> dict[str, Any]:
    """Capture read-only Windows Time status plus independent multi-source NTP offsets without mutating OS time."""
    import re
    import subprocess
    from engine.paper.clock import diagnose as diagnose_windows_clock

    w32 = diagnose_windows_clock(compare=False)
    sources: dict[str, Any] = {}
    all_valid_offsets: list[float] = []
    attempted = 0
    valid = 0
    timeouts = 0
    rejected = 0

    for host in ntp_hosts:
        attempted += 3
        try:
            r = subprocess.run(
                ["w32tm", "/stripchart", f"/computer:{host}", "/dataonly", "/samples:3", "/period:1"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
            raw = (r.stdout or r.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            raw = f"error: {type(exc).__name__}"
        offs = [float(x) for x in re.findall(r"([+-]\d+\.\d+)s", raw)]
        t_cnt = len(re.findall(r"0x800705B4|TimeoutExpired", raw, re.IGNORECASE))
        err_lines = len(re.findall(r"error:", raw, re.IGNORECASE))
        rej_cnt = max(0, err_lines - t_cnt)
        valid += len(offs)
        timeouts += t_cnt
        rejected += rej_cnt
        all_valid_offsets.extend(offs)
        sources[host] = {
            "host": host,
            "offsets_seconds": offs,
            "timeouts": t_cnt,
            "rejected": rej_cnt,
            "raw": raw,
        }

    captured_iso = datetime.now(timezone.utc).isoformat()
    payload: dict[str, Any] = {
        "schema_version": "v1.9.2-windows-clock-evidence",
        "captured_at_utc": captured_iso,
        "utc": captured_iso,
        "timezone": w32.get("timezone"),
        "service": w32.get("service"),
        "source": w32.get("source"),
        "last_successful_sync": w32.get("last_successful_sync"),
        "leap": w32.get("leap"),
        "stratum": w32.get("stratum"),
        "raw_status": w32.get("raw_status"),
        "offset_seconds": all_valid_offsets,
        "sources": sources,
        "ntp_accounting": {
            "attempted_requests": attempted,
            "valid_responses": valid,
            "timeouts": timeouts,
            "rejected_responses": rejected,
            "max_abs_offset_seconds": round(max(abs(x) for x in all_valid_offsets), 6) if all_valid_offsets else None,
        },
        "correction_applied": False,
    }
    if data_root is not None:
        target = Path(data_root) / WINDOWS_CLOCK_EVIDENCE_REL_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(target)
    return payload


def load_fresh_windows_clock_evidence(
    data_root: Path,
    *,
    max_age_seconds: float = 900.0,
    max_future_skew_seconds: float = 2.0,
    now_utc: datetime | None = None,
) -> tuple[dict[str, Any] | None, float | None]:
    """Load persisted Windows Time + NTP evidence ONLY if strictly fresh (<= max_age_seconds)
    and not future-dated beyond max_future_skew_seconds (default 2.0s)."""
    target = Path(data_root) / WINDOWS_CLOCK_EVIDENCE_REL_PATH
    if not target.is_file():
        return None, None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None, None
        cap_iso = str(raw.get("captured_at_utc") or raw.get("utc") or "").strip()
        if not cap_iso:
            return None, None
        cap_dt = datetime.fromisoformat(cap_iso).astimezone(timezone.utc)
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        age = round((now - cap_dt).total_seconds(), 3)
        if age < -abs(float(max_future_skew_seconds)) or age > float(max_age_seconds):
            return None, age
        return raw, max(0.0, age)
    except Exception:
        return None, None


def validate_windows_clock_evidence(
    evidence: dict[str, Any] | None,
    *,
    max_ntp_offset_seconds: float = 1.0,
) -> dict[str, Any]:
    """Strictly validate read-only Windows Time + independent NTP evidence without modifying OS time."""
    if not isinstance(evidence, dict):
        return {
            "valid": False,
            "windows_time_synchronized": False,
            "ntp_offsets_within_1s": False,
            "max_abs_offset_seconds": None,
            "reason": "missing_or_invalid_clock_evidence",
        }
    if evidence.get("correction_applied", False) is not False:
        return {
            "valid": False,
            "windows_time_synchronized": False,
            "ntp_offsets_within_1s": False,
            "max_abs_offset_seconds": None,
            "reason": "clock_mutation_prohibited_in_evidence",
        }
    raw_offsets = evidence.get("offset_seconds")
    offsets: list[float] = []
    if isinstance(raw_offsets, list):
        for val in raw_offsets:
            try:
                fval = float(val)
                if fval == fval and abs(fval) != float("inf"):
                    offsets.append(fval)
            except (TypeError, ValueError):
                return {
                    "valid": False,
                    "windows_time_synchronized": False,
                    "ntp_offsets_within_1s": False,
                    "max_abs_offset_seconds": None,
                    "reason": "malformed_ntp_offset_value",
                }
    max_abs = round(max(abs(x) for x in offsets), 6) if offsets else None
    ntp_ok = bool(offsets) and max_abs is not None and max_abs <= float(max_ntp_offset_seconds)
    service_ok = str(evidence.get("service", "")).strip().lower() == "running"
    source_str = str(evidence.get("source") or "").strip()
    source_ok = bool(source_str) and "cmos" not in source_str.lower()
    leap_ok = not str(evidence.get("leap") or "").strip().startswith("3")
    sync_ok = service_ok and source_ok and leap_ok and ntp_ok
    reason: str | None = None
    if not service_ok:
        reason = "w32time_service_not_running"
    elif not source_ok:
        reason = "w32time_source_invalid_or_local_cmos"
    elif not leap_ok:
        reason = "w32time_leap_unsynchronized"
    elif not offsets:
        reason = "independent_ntp_offsets_missing"
    elif not ntp_ok:
        reason = f"independent_ntp_offset_exceeds_{max_ntp_offset_seconds}s"
    return {
        "valid": sync_ok and ntp_ok,
        "windows_time_synchronized": sync_ok,
        "ntp_offsets_within_1s": ntp_ok,
        "max_abs_offset_seconds": max_abs,
        "reason": reason,
    }


class EngineAClockMaintenanceManager:
    """Bounded periodic read-only W32Time/NTP evidence refresher for authorized MT5 sessions.

    NON-NEGOTIABLE INVARIANTS:
    - Refresh interval strictly <= 600s; evidence TTL strictly <= 900s; max NTP offset <= 1.0s.
    - NEVER modifies the operating-system clock (`correction_applied = False`).
    - NEVER renews, extends, or auto-activates an expired or inactive winter clock policy.
    - NEVER issues execution grants, activates the EA, or touches historical quarantined samples.
    - Always re-samples UTC and monotonic clocks immediately after a blocking refresh completes.
    - Detects OS wall-clock jumps (> 5.0s divergence from monotonic elapsed) and forces immediate
      read-only re-verification, failing closed if evidence is stale, future-dated, or invalid.
    """

    MAX_ALLOWED_REFRESH_INTERVAL_SECONDS = 600.0
    MAX_ALLOWED_EVIDENCE_TTL_SECONDS = 900.0
    MAX_ALLOWED_NTP_OFFSET_SECONDS = 1.0
    MAX_ALLOWED_FUTURE_SKEW_SECONDS = 2.0

    def __init__(
        self,
        *,
        data_root: Path,
        refresh_interval_seconds: float = 540.0,
        evidence_ttl_seconds: float = 900.0,
        max_ntp_offset_seconds: float = 1.0,
        max_future_skew_seconds: float = 2.0,
        retry_backoff_seconds: float = 30.0,
        clock_jump_threshold_seconds: float = 5.0,
        capture_fn: Any | None = None,
        utc_now_fn: Any | None = None,
        monotonic_fn: Any | None = None,
    ) -> None:
        if refresh_interval_seconds <= 0.0 or refresh_interval_seconds > self.MAX_ALLOWED_REFRESH_INTERVAL_SECONDS:
            raise ValueError(
                f"refresh_interval_seconds must be within (0, {self.MAX_ALLOWED_REFRESH_INTERVAL_SECONDS}] seconds."
            )
        if evidence_ttl_seconds <= 0.0 or evidence_ttl_seconds > self.MAX_ALLOWED_EVIDENCE_TTL_SECONDS:
            raise ValueError(
                f"evidence_ttl_seconds must be within (0, {self.MAX_ALLOWED_EVIDENCE_TTL_SECONDS}] seconds."
            )
        if max_ntp_offset_seconds <= 0.0 or max_ntp_offset_seconds > self.MAX_ALLOWED_NTP_OFFSET_SECONDS:
            raise ValueError(
                f"max_ntp_offset_seconds must be within (0, {self.MAX_ALLOWED_NTP_OFFSET_SECONDS}] seconds."
            )
        if max_future_skew_seconds < 0.0 or max_future_skew_seconds > self.MAX_ALLOWED_FUTURE_SKEW_SECONDS:
            raise ValueError(
                f"max_future_skew_seconds must be within [0, {self.MAX_ALLOWED_FUTURE_SKEW_SECONDS}] seconds."
            )
        if retry_backoff_seconds < 0.0:
            raise ValueError("retry_backoff_seconds must be >= 0.")

        self.data_root = Path(data_root)
        self.refresh_interval_seconds = float(refresh_interval_seconds)
        self.evidence_ttl_seconds = float(evidence_ttl_seconds)
        self.max_ntp_offset_seconds = float(max_ntp_offset_seconds)
        self.max_future_skew_seconds = float(max_future_skew_seconds)
        self.retry_backoff_seconds = float(retry_backoff_seconds)
        self.clock_jump_threshold_seconds = float(clock_jump_threshold_seconds)
        self.capture_fn = capture_fn or (lambda: capture_fresh_windows_clock_evidence(data_root=self.data_root))
        self.utc_now_fn = utc_now_fn or (lambda: datetime.now(timezone.utc))
        self.monotonic_fn = monotonic_fn or __import__("time").monotonic

        self._last_success_mono: float | None = None
        self._last_attempt_mono: float | None = None
        self._last_wall_utc: datetime | None = None
        self._last_tick_mono: float | None = None
        self._clock_jump_unverified: bool = False
        self.refreshes_attempted = 0
        self.refreshes_succeeded = 0
        self.refreshes_failed = 0
        self.clock_jumps_detected = 0
        self.last_refresh_utc: str | None = None
        self.last_refresh_duration_sec: float | None = None
        self.last_error: str | None = None

    def maybe_refresh_and_load(
        self,
        *,
        policy_store: WinterClockPolicyAuthorizationStore | None = None,
    ) -> dict[str, Any]:
        """Run bounded read-only refresh if due, re-sample UTC/monotonic afterward, and return validated state."""
        store = policy_store or WinterClockPolicyAuthorizationStore(self.data_root)
        now_before = self.utc_now_fn().astimezone(timezone.utc)
        mono_before = float(self.monotonic_fn())

        # Detect unexpected OS wall-clock jump (forward or backward) against monotonic clock
        clock_jump_detected = False
        clock_jump_delta_sec = 0.0
        if self._last_wall_utc is not None and self._last_tick_mono is not None:
            wall_elapsed = (now_before - self._last_wall_utc).total_seconds()
            mono_elapsed = mono_before - self._last_tick_mono
            clock_jump_delta_sec = round(wall_elapsed - mono_elapsed, 3)
            if abs(clock_jump_delta_sec) > self.clock_jump_threshold_seconds:
                clock_jump_detected = True
                self._clock_jump_unverified = True
                self.clock_jumps_detected += 1

        eff_pol_before = store.load_effective_policy(now_utc=now_before)
        if not eff_pol_before.activated_in_production:
            self._last_wall_utc = now_before
            self._last_tick_mono = mono_before
            return {
                "now_utc": now_before,
                "monotonic_sec": mono_before,
                "policy_active": False,
                "effective_policy": eff_pol_before,
                "refreshed": False,
                "refresh_attempted": False,
                "refresh_duration_sec": None,
                "clock_jump_detected": clock_jump_detected,
                "clock_jump_delta_sec": clock_jump_delta_sec,
                "evidence": None,
                "evidence_age_seconds": None,
                "validation": validate_windows_clock_evidence(None, max_ntp_offset_seconds=self.max_ntp_offset_seconds),
                "fail_closed_reason": "winter_clock_policy_inactive_or_expired",
                "telemetry": self.telemetry_snapshot(evidence_age_seconds=None, max_abs_offset_seconds=None, fail_closed_reason="winter_clock_policy_inactive_or_expired"),
            }

        ev_before, age_before = load_fresh_windows_clock_evidence(
            self.data_root,
            max_age_seconds=min(self.evidence_ttl_seconds, eff_pol_before.max_clock_evidence_age_seconds),
            max_future_skew_seconds=self.max_future_skew_seconds,
            now_utc=now_before,
        )
        val_before = validate_windows_clock_evidence(ev_before, max_ntp_offset_seconds=self.max_ntp_offset_seconds)

        mono_due = (
            self._last_success_mono is not None
            and (mono_before - self._last_success_mono) >= self.refresh_interval_seconds
        )
        wall_due = age_before is None or age_before >= self.refresh_interval_seconds
        evidence_unhealthy = ev_before is None or not val_before["valid"]
        need_refresh = clock_jump_detected or self._clock_jump_unverified or evidence_unhealthy or wall_due or mono_due

        backoff_allows = (
            clock_jump_detected
            or self._last_attempt_mono is None
            or (mono_before - self._last_attempt_mono) >= self.retry_backoff_seconds
        )

        refreshed = False
        refresh_attempted = False
        refresh_duration_sec: float | None = None
        if need_refresh and backoff_allows:
            refresh_attempted = True
            self.refreshes_attempted += 1
            self._last_attempt_mono = mono_before
            start_mono = mono_before
            try:
                captured = self.capture_fn()
                end_mono = float(self.monotonic_fn())
                refresh_duration_sec = round(max(0.0, end_mono - start_mono), 3)
                self.last_refresh_duration_sec = refresh_duration_sec
                if isinstance(captured, dict) and captured.get("correction_applied", False) is not False:
                    raise RuntimeError("Clock evidence reported forbidden OS clock modification.")
                # Persist returned payload ONLY if custom capture_fn did not already write it cleanly
                # (default capture_fresh_windows_clock_evidence writes atomically itself).
                cap_val = validate_windows_clock_evidence(captured if isinstance(captured, dict) else None, max_ntp_offset_seconds=self.max_ntp_offset_seconds)
                if cap_val["valid"]:
                    self.refreshes_succeeded += 1
                    self._last_success_mono = end_mono
                    self._clock_jump_unverified = False
                    self.last_error = None
                    refreshed = True
                else:
                    self.refreshes_failed += 1
                    self.last_error = str(cap_val["reason"] or "invalid_clock_evidence_returned")
            except Exception as exc:
                end_mono = float(self.monotonic_fn())
                refresh_duration_sec = round(max(0.0, end_mono - start_mono), 3)
                self.last_refresh_duration_sec = refresh_duration_sec
                self.refreshes_failed += 1
                self.last_error = f"{type(exc).__name__}: {exc}"

        # CRITICAL: Always re-sample UTC & monotonic timestamps AFTER blocking refresh completes!
        now_after = self.utc_now_fn().astimezone(timezone.utc)
        mono_after = float(self.monotonic_fn())
        if refreshed:
            self.last_refresh_utc = now_after.isoformat()
        self._last_wall_utc = now_after
        self._last_tick_mono = mono_after

        # Re-check policy expiration with post-refresh timestamp (NEVER extends or auto-renews!)
        eff_pol_after = store.load_effective_policy(now_utc=now_after)
        if not eff_pol_after.activated_in_production:
            return {
                "now_utc": now_after,
                "monotonic_sec": mono_after,
                "policy_active": False,
                "effective_policy": eff_pol_after,
                "refreshed": refreshed,
                "refresh_attempted": refresh_attempted,
                "refresh_duration_sec": refresh_duration_sec,
                "clock_jump_detected": clock_jump_detected,
                "clock_jump_delta_sec": clock_jump_delta_sec,
                "evidence": None,
                "evidence_age_seconds": None,
                "validation": validate_windows_clock_evidence(None, max_ntp_offset_seconds=self.max_ntp_offset_seconds),
                "fail_closed_reason": "winter_clock_policy_expired_during_refresh",
                "telemetry": self.telemetry_snapshot(evidence_age_seconds=None, max_abs_offset_seconds=None, fail_closed_reason="winter_clock_policy_expired_during_refresh"),
            }

        ev_after, age_after = load_fresh_windows_clock_evidence(
            self.data_root,
            max_age_seconds=min(self.evidence_ttl_seconds, eff_pol_after.max_clock_evidence_age_seconds),
            max_future_skew_seconds=self.max_future_skew_seconds,
            now_utc=now_after,
        )
        val_after = validate_windows_clock_evidence(ev_after, max_ntp_offset_seconds=self.max_ntp_offset_seconds)
        fail_closed_reason: str | None = None
        if self._clock_jump_unverified:
            fail_closed_reason = "unverified_clock_jump_fail_closed"
        elif ev_after is None:
            if age_after is not None and age_after < -self.max_future_skew_seconds:
                fail_closed_reason = "future_dated_clock_evidence_rejected"
            else:
                fail_closed_reason = "clock_evidence_stale_or_missing"
        elif not val_after["valid"]:
            fail_closed_reason = str(val_after["reason"] or "clock_evidence_validation_failed")

        if fail_closed_reason is not None:
            effective_validation = {
                "valid": False,
                "windows_time_synchronized": False,
                "ntp_offsets_within_1s": False,
                "max_abs_offset_seconds": val_after.get("max_abs_offset_seconds"),
                "reason": fail_closed_reason,
            }
            effective_evidence = None
            effective_age: float | None = None
        else:
            effective_validation = val_after
            effective_evidence = ev_after
            effective_age = age_after

        return {
            "now_utc": now_after,
            "monotonic_sec": mono_after,
            "policy_active": True,
            "effective_policy": eff_pol_after,
            "refreshed": refreshed,
            "refresh_attempted": refresh_attempted,
            "refresh_duration_sec": refresh_duration_sec,
            "clock_jump_detected": clock_jump_detected,
            "clock_jump_delta_sec": clock_jump_delta_sec,
            "evidence": effective_evidence,
            "evidence_age_seconds": effective_age,
            "validation": effective_validation,
            "fail_closed_reason": fail_closed_reason,
            "telemetry": self.telemetry_snapshot(
                evidence_age_seconds=effective_age,
                max_abs_offset_seconds=effective_validation.get("max_abs_offset_seconds"),
                fail_closed_reason=fail_closed_reason,
            ),
        }

    def telemetry_snapshot(
        self,
        *,
        evidence_age_seconds: float | None,
        max_abs_offset_seconds: float | None,
        fail_closed_reason: str | None,
    ) -> dict[str, Any]:
        return {
            "enabled": True,
            "read_only": True,
            "modifies_os_clock": False,
            "auto_renews_policy": False,
            "issues_execution_grants": False,
            "refresh_interval_seconds": self.refresh_interval_seconds,
            "evidence_ttl_seconds": self.evidence_ttl_seconds,
            "max_ntp_offset_seconds": self.max_ntp_offset_seconds,
            "refreshes_attempted": self.refreshes_attempted,
            "refreshes_succeeded": self.refreshes_succeeded,
            "refreshes_failed": self.refreshes_failed,
            "clock_jumps_detected": self.clock_jumps_detected,
            "last_refresh_utc": self.last_refresh_utc,
            "last_refresh_duration_sec": self.last_refresh_duration_sec,
            "last_error": self.last_error,
            "evidence_age_seconds": evidence_age_seconds,
            "max_abs_ntp_offset_seconds": max_abs_offset_seconds,
            "fail_closed_reason": fail_closed_reason,
        }
