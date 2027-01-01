"""Sanitized read-only V1.8 MT5 Trading Laboratory snapshot builder for CLI & Laravel UI.

NEVER exposes raw MT5 login IDs, passwords, bridge signing keys, or NVIDIA API keys.
NEVER fabricates chart candles, trades, fills, or agent heartbeats.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.budget_ledger import LEDGER_SCHEMA_VERSION_ID, SharedBudgetLedger
from agents.evidence_memory_v3 import build_rc3_memory_schema_specification
from agents.external_grants import GRANT_SCHEMA_V2, ExternalGrantStore
from agents.external_request_policy import (
    EXTERNAL_REQUEST_CATEGORY_SCHEMA as EXTERNAL_REQUEST_POLICY_VERSION,
    ModelAvailabilityStatus,
)
from agents.research_workflow import NvidiaBudgetPolicyRc3, NvidiaBudgetPolicyRc4
from agents.statistical_audit import FROZEN_RC3_QUALIFICATION_THRESHOLDS
from agents.strategy_lifecycle import StrategyLifecycleRegistry
from agents.v162_orchestrator import inspect_v162_production_status
from agents.v173_runner import summarize_v173_proposals_status
from backtesting.strategies.rc3_primitives import (
    RC3_PRIMITIVE_REGISTRY,
    SUPPORTED_RC3_INSTRUMENTS,
    SUPPORTED_RC3_TIMEFRAMES,
)
from engine.data.curriculum import HistoricalResearchCurriculum
from engine.data.exposure_ledger import DataExposureLedger
from engine.research.lifecycle import ResearchLifecyclePolicy
from engine.research.risk_accounting import RESEARCH_RISK_POLICY_V3, ResearchRiskPolicyV3
from engine.execution.account import AccountMarginMode, AccountTradeMode, MT5AccountSnapshot, compute_equity_allocation
from engine.execution.account_manager import AccountRegistryStore
from engine.execution.autonomous_session import AutonomousSessionStateStore, V195BoundedDemoPolicy
from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, LocalBridgeFilesystem
from engine.execution.lab_controls import LabControlManager
from engine.execution.plain_status import translate_status
from engine.execution.clock_normalizer import (
    WinterClockPolicyAuthorizationStore,
    capture_fresh_windows_clock_evidence,
    evaluate_winter_only_bounded_policy,
    load_fresh_windows_clock_evidence,
)
from engine.execution.cost_calibration import load_broker_cost_calibration
from engine.execution.dual_engine import DualEngineCoordinator, evaluate_phase18_demo_readiness
from engine.execution.engine_a_supervisor import EngineAIncidentLog
from engine.execution.engine_b_runtime import V194_PROVIDER_GOVERNANCE_CEILINGS, EngineBControlStore
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import BrokerPositionState, PositionOwnershipRegistry
from engine.execution.isolation import audit_engine_b_os_isolation
from engine.execution.journal import TradeJournalStore
from engine.execution.market_intelligence import ClockIntegrityGate, analyze_multi_timeframe_xauusd
from engine.execution.modes import EngineALifecycleState, OperatingMode, derive_engine_a_lifecycle_state, derive_status_badge
from engine.execution.research_pipeline import InterEngineEventPipeline, RejectedMemoryAdmissionLog
from engine.execution.resource_guard import LocalHardwareResourceGuard
from engine.execution.risk_gate import DemoRiskConfig
from engine.storage import ResearchStorage


def _load_latest_observation_quarantine(storage: ResearchStorage) -> dict[str, Any]:
    reports_dir = storage.root / "reports"
    quarantined_total = 0
    median_lead_seconds: float | None = None
    sessions = 0
    if reports_dir.is_dir():
        for p in sorted(reports_dir.glob("observation-*.json")):
            try:
                body = json.loads(p.read_text(encoding="utf-8"))
                sessions += 1
                q = int(body.get("quarantined", 0))
                quarantined_total += q
                lead_med = (body.get("lead_ms") or {}).get("median")
                if lead_med is not None:
                    median_lead_seconds = round(float(lead_med) / 1000.0, 3)
            except Exception:
                continue
    return {
        "observation_sessions": sessions,
        "quarantined_samples_total": quarantined_total,
        "observed_median_lead_seconds": median_lead_seconds,
    }


def _load_market_frames_readonly(storage: ResearchStorage) -> dict[str, Any]:
    market_path = storage.root / "forward" / "market.json"
    if not market_path.is_file():
        return {"connected": False, "frames": {}, "quarantined_frames": {}, "last_quote": None, "spec": None}
    try:
        data = json.loads(market_path.read_text(encoding="utf-8"))
        samples = data.get("samples") or []
        return {
            "connected": bool(data.get("connected", False)),
            "status": data.get("status", "unverified"),
            "warnings": data.get("warnings") or [],
            "frames": data.get("frames") or {},
            "quarantined_frames": data.get("quarantined_frames") or {},
            "last_quote": samples[-1] if samples else None,
            "spec": data.get("spec"),
        }
    except Exception:
        return {"connected": False, "frames": {}, "quarantined_frames": {}, "last_quote": None, "spec": None}


def _discover_configured_bridge_root(storage: ResearchStorage) -> Path | None:
    cfg_path = storage.root / "checkpoints" / "mt5_bridge_config.json"
    if not cfg_path.is_file():
        return None
    try:
        body = json.loads(cfg_path.read_text(encoding="utf-8"))
        raw = str(body.get("bridge_root") or "").strip()
        return Path(raw) if raw else None
    except Exception:
        return None


def _probe_live_mt5_readonly(symbol: str = "XAUUSD") -> dict[str, Any] | None:
    """Strictly read-only MT5 terminal query routed exclusively through MT5ReadOnlyAdapter (ZERO orders)."""
    try:
        from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter

        return MT5ReadOnlyAdapter().snapshot_account_and_quote_readonly(symbol)
    except Exception:
        return None


def _authoritative_account_from_fresh_heartbeat(
    heartbeat_data: dict[str, Any] | None,
    *,
    heartbeat_fresh: bool,
) -> MT5AccountSnapshot | None:
    """Build an authoritative MT5AccountSnapshot ONLY from a fresh, connected, valid EA heartbeat.

    Rejects stale, disconnected, missing-fingerprint, or missing-terminal-identity snapshots (fail-closed).
    """
    if not heartbeat_data or not heartbeat_fresh:
        return None
    if not bool(heartbeat_data.get("terminal_connected")):
        return None
    fp = str(heartbeat_data.get("account_fingerprint") or "").strip()
    term_id = str(heartbeat_data.get("terminal_identity") or "").strip()
    server = str(heartbeat_data.get("broker_server") or "").strip()
    if len(fp) != 64 or not term_id or not server:
        return None
    raw_tm = str(heartbeat_data.get("account_trade_mode") or "UNKNOWN")
    raw_mm = str(heartbeat_data.get("account_margin_mode") or "UNKNOWN")
    tm = AccountTradeMode(raw_tm) if raw_tm in AccountTradeMode._value2member_map_ else AccountTradeMode.UNKNOWN
    mm = AccountMarginMode(raw_mm) if raw_mm in AccountMarginMode._value2member_map_ else AccountMarginMode.UNKNOWN
    cur = str(heartbeat_data.get("currency") or "USD")
    return MT5AccountSnapshot(
        masked_login=str(heartbeat_data.get("masked_login") or "****"),
        account_fingerprint=fp,
        server=server,
        terminal_identity=term_id,
        trade_mode=tm,
        margin_mode=mm,
        currency=cur if len(cur) == 3 else "USD",
        balance=float(heartbeat_data.get("balance") or 0.0),
        equity=float(heartbeat_data.get("equity") or 0.0),
        floating_pnl=float(heartbeat_data.get("floating_pnl") or 0.0),
        credit=float(heartbeat_data.get("credit") or 0.0),
        margin_used=float(heartbeat_data.get("margin_used") or 0.0),
        free_margin=float(heartbeat_data.get("free_margin") or 0.0),
        margin_level=(float(heartbeat_data["margin_level"]) if heartbeat_data.get("margin_level") is not None else None),
        leverage=max(1, int(heartbeat_data.get("leverage") or 1)),
        trade_allowed=bool(heartbeat_data.get("trade_allowed", False)),
        trade_expert_allowed=bool(heartbeat_data.get("expert_trade_allowed", False)),
        connected=True,
        snapshot_utc=str(heartbeat_data.get("heartbeat_utc") or datetime.now(timezone.utc).isoformat()),
        monotonic_ns=time.monotonic_ns(),
        source="mt5_ea_heartbeat",
    )


def _count_unresolved_gateway_intents(storage: ResearchStorage) -> tuple[int, bool]:
    """Read unresolved/uncertain gateway intents & emergency-stop state fail-closed with bounded retry."""
    unresolved = 0
    intents_res = storage.read_json_safe(Path("execution_events/execution_intents.json"))
    if intents_res["status"] != "missing":
        if not intents_res["ok"] or not isinstance(intents_res["data"], dict):
            unresolved += 1
        else:
            for rec in (intents_res["data"].get("intents") or {}).values():
                if isinstance(rec, dict) and rec.get("status") in (
                    "unknown_outcome_quarantined",
                    "uncertain_outcome",
                    "dispatched",
                ):
                    unresolved += 1
    q_res = storage.read_json_safe(Path("checkpoints/gateway_uncertain_quarantine.json"))
    if q_res["status"] != "missing":
        if not q_res["ok"] or not isinstance(q_res["data"], dict) or "quarantine_active" not in q_res["data"]:
            unresolved = max(1, unresolved)
        elif bool(q_res["data"].get("quarantine_active")):
            unresolved = max(1, unresolved)
    estop_active = False
    es_res = storage.read_json_safe(Path("checkpoints/gateway_emergency_stop.json"))
    if es_res["status"] != "missing":
        if not es_res["ok"] or not isinstance(es_res["data"], dict) or "emergency_stop_active" not in es_res["data"]:
            estop_active = True
        else:
            estop_active = bool(es_res["data"].get("emergency_stop_active", True))
    return unresolved, estop_active


def _build_checkpoint_availability_meta(
    read_res: dict[str, Any],
    *,
    fallback_heartbeat_res: dict[str, Any] | None = None,
    now_dt: datetime,
) -> dict[str, Any]:
    """Build honest checkpoint availability metadata without presenting stale data as current."""
    available = bool(read_res["ok"] and isinstance(read_res["data"], dict))
    status = str(read_res["status"])
    lkg_utc: str | None = None
    lkg_age: float | None = None
    if available:
        data = read_res["data"]
        lkg_utc = data.get("last_tick_utc") or data.get("updated_at_utc") or read_res.get("file_mtime_utc")
        lkg_age = read_res.get("age_seconds")
    else:
        # Expose age of any last-known-good snapshot separately without presenting it as current!
        hb_data = (
            fallback_heartbeat_res["data"]
            if fallback_heartbeat_res and fallback_heartbeat_res.get("ok") and isinstance(fallback_heartbeat_res.get("data"), dict)
            else None
        )
        if hb_data and hb_data.get("last_heartbeat_utc"):
            lkg_utc = str(hb_data["last_heartbeat_utc"])
            try:
                dt = datetime.fromisoformat(lkg_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
                lkg_age = round(max(0.0, (now_dt - dt).total_seconds()), 3)
            except Exception:
                lkg_age = fallback_heartbeat_res.get("age_seconds") if fallback_heartbeat_res else None
        elif read_res.get("file_mtime_utc"):
            lkg_utc = str(read_res["file_mtime_utc"])
            lkg_age = read_res.get("age_seconds")
    return {
        "available": available,
        "status": status,
        "degraded": status in ("corrupted_json", "transient_read_exhausted", "io_error"),
        "age_seconds": read_res.get("age_seconds") if available else None,
        "last_known_good_utc": lkg_utc,
        "last_known_good_age_seconds": lkg_age,
        "attempts": int(read_res.get("attempts") or 0),
        "retries_used": int(read_res.get("retries_used") or 0),
        "error_category": read_res.get("error_category"),
    }


def _load_latest_clock_probe_artifact(storage: ResearchStorage) -> dict[str, Any] | None:
    p = storage.root / "reports" / "broker_clock_probe_v19.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def build_v18_laboratory_snapshot(
    storage: ResearchStorage,
    *,
    repo_root: Path | None = None,
    bridge_root: Path | None = None,
    run_live_clock_query: bool = False,
    probe_mt5_readonly: bool = False,
) -> dict[str, Any]:
    """Assemble the authoritative V1.9/V1.8.2 dashboard & readiness state without fabricating live values."""
    storage.ensure_structure()
    grants = DemoSessionGrantStore(storage)
    ownership = PositionOwnershipRegistry(storage)
    journal = TradeJournalStore(storage)
    lifecycle = StrategyLifecycleRegistry(storage)
    dual = DualEngineCoordinator(storage, grant_store=grants, ownership_registry=ownership)

    obs_info = _load_latest_observation_quarantine(storage)
    market_info = _load_market_frames_readonly(storage)
    latest_probe = _load_latest_clock_probe_artifact(storage)

    # Read EA heartbeat FIRST so clock & readiness checks use real live EA evidence (never hardcoded account=None!)
    effective_bridge_root = bridge_root if bridge_root is not None else _discover_configured_bridge_root(storage)
    heartbeat_data = None
    heartbeat_fresh = False
    heartbeat_age_sec: float | None = None
    heartbeat_error: str | None = None
    bridge_protocol_compatible = False
    raw_ea_protocol_version: str | None = None
    if effective_bridge_root is not None and effective_bridge_root.is_dir():
        hb_raw_path = effective_bridge_root / "state" / "heartbeat.json"
        if hb_raw_path.is_file():
            try:
                raw_hb_json = json.loads(hb_raw_path.read_text(encoding="utf-8"))
                if isinstance(raw_hb_json, dict):
                    raw_ea_protocol_version = str(raw_hb_json.get("protocol_version") or "")
                    bridge_protocol_compatible = raw_ea_protocol_version == BRIDGE_PROTOCOL_VERSION
            except Exception:
                pass
        try:
            hb = LocalBridgeFilesystem(effective_bridge_root).read_heartbeat()
            if hb is not None:
                heartbeat_data = hb.model_dump()
                heartbeat_age_sec = round(hb.age_seconds(), 2)
                heartbeat_fresh = -5.0 <= heartbeat_age_sec <= 15.0
                bridge_protocol_compatible = hb.protocol_version == BRIDGE_PROTOCOL_VERSION
        except Exception as exc:
            heartbeat_data = None
            heartbeat_error = str(exc)
            bridge_protocol_compatible = False

    readonly_probe = _probe_live_mt5_readonly("XAUUSD") if (heartbeat_data is None and probe_mt5_readonly) else None

    # Load risk defaults & persisted restart-safe winter clock policy (inactive by default!)
    default_risk = DemoRiskConfig()
    clock_policy_store = WinterClockPolicyAuthorizationStore(storage.root)
    now_dt = datetime.now(timezone.utc)
    eff_winter_policy = clock_policy_store.load_effective_policy(now_utc=now_dt)

    # Construct authoritative account snapshot ONLY from fresh, connected, valid EA heartbeat!
    authoritative_ea_account = _authoritative_account_from_fresh_heartbeat(
        heartbeat_data,
        heartbeat_fresh=heartbeat_fresh,
    )
    fresh_ea_connected = bool(
        heartbeat_data is not None and heartbeat_fresh and heartbeat_data.get("terminal_connected")
    )
    fresh_readonly_connected = bool(readonly_probe is not None and readonly_probe.get("connected"))
    ro_quote = (readonly_probe.get("quote") or {}) if fresh_readonly_connected and readonly_probe else {}
    live_bid: float | None = None
    live_ask: float | None = None
    if fresh_ea_connected and heartbeat_data is not None:
        if heartbeat_data.get("bid") is not None and heartbeat_data.get("ask") is not None:
            live_bid = float(heartbeat_data["bid"])
            live_ask = float(heartbeat_data["ask"])
    elif fresh_readonly_connected:
        if ro_quote.get("bid") is not None and ro_quote.get("ask") is not None:
            live_bid = float(ro_quote["bid"])
            live_ask = float(ro_quote["ask"])

    live_spread_valid = bool(live_bid is not None and live_ask is not None and live_ask >= live_bid > 0.0)
    live_spread_price = round(live_ask - live_bid, 5) if live_spread_valid and live_ask is not None and live_bid is not None else None
    # Phase B4: Distinguish fresh contract metadata availability from per-order spread eligibility!
    contract_metadata_fresh = bool((fresh_ea_connected or fresh_readonly_connected) and live_spread_valid)
    spread_within_entry_limit = bool(
        contract_metadata_fresh
        and live_spread_price is not None
        and live_spread_price <= default_risk.max_spread_price
    )

    # V1.9.2 Phase C1: Strictly distinguish terminal connectivity, heartbeat freshness,
    # quote freshness, and market-feed continuity! A fresh heartbeat alone NEVER proves quotes are fresh.
    now_epoch = now_dt.timestamp()
    raw_q_msc = (
        heartbeat_data.get("quote_time_msc")
        if fresh_ea_connected and heartbeat_data is not None
        else (ro_quote.get("quote_time_msc") if fresh_readonly_connected else None)
    )
    quote_shadow_winter_age_sec: float | None = None
    if raw_q_msc is not None:
        try:
            # Read-only shadow winter EET (+7200s) freshness diagnostic only
            quote_shadow_winter_age_sec = round(now_epoch - ((float(raw_q_msc) / 1000.0) - 7200.0), 3)
        except Exception:
            quote_shadow_winter_age_sec = None
    quote_fresh_shadow_eet = bool(
        (fresh_ea_connected or fresh_readonly_connected)
        and quote_shadow_winter_age_sec is not None
        and -2.0 <= quote_shadow_winter_age_sec <= 10.0
    )
    market_likely_closed_or_quote_frozen = bool(
        (fresh_ea_connected or fresh_readonly_connected) and not quote_fresh_shadow_eet
    )
    market_feed_continuous = bool(
        (fresh_ea_connected or fresh_readonly_connected) and quote_fresh_shadow_eet
    )
    # Gate #4 requires fresh live broker contract metadata (never stale market.json or stale heartbeat!)
    contract_verified = contract_metadata_fresh

    # Resolve fresh Windows Time + NTP evidence (<= 900s max age; fails closed when stale/missing!)
    windows_clock_payload: dict[str, Any] | None = None
    windows_evidence_age_sec: float | None = None
    if run_live_clock_query:
        windows_clock_payload = capture_fresh_windows_clock_evidence(data_root=storage.root)
        # Re-sample UTC timestamp & live EA heartbeat immediately after blocking NTP probe
        now_dt = datetime.now(timezone.utc)
        now_epoch = now_dt.timestamp()
        eff_winter_policy = clock_policy_store.load_effective_policy(now_utc=now_dt)
        if effective_bridge_root is not None and effective_bridge_root.is_dir():
            try:
                hb_post = LocalBridgeFilesystem(effective_bridge_root).read_heartbeat()
                if hb_post is not None:
                    heartbeat_data = hb_post.model_dump()
                    heartbeat_age_sec = round(hb_post.age_seconds(), 2)
                    heartbeat_fresh = -5.0 <= heartbeat_age_sec <= 15.0
                    fresh_ea_connected = bool(heartbeat_fresh and heartbeat_data.get("terminal_connected"))
                    if fresh_ea_connected and heartbeat_data.get("quote_time_msc") is not None:
                        raw_q_msc = heartbeat_data.get("quote_time_msc")
                        quote_shadow_winter_age_sec = round(now_epoch - ((float(raw_q_msc) / 1000.0) - 7200.0), 3)
                        quote_fresh_shadow_eet = bool(-2.0 <= quote_shadow_winter_age_sec <= 10.0)
                        market_likely_closed_or_quote_frozen = not quote_fresh_shadow_eet
                        market_feed_continuous = quote_fresh_shadow_eet
            except Exception:
                pass
        windows_evidence_age_sec = 0.0
    else:
        cached_wc, cached_age = load_fresh_windows_clock_evidence(
            storage.root,
            max_age_seconds=eff_winter_policy.max_clock_evidence_age_seconds,
            max_future_skew_seconds=2.0,
            now_utc=now_dt,
        )
        windows_clock_payload = cached_wc
        windows_evidence_age_sec = cached_age

    # Evaluate authorized winter-only clock policy ONLY when explicitly activated locally
    winter_eval: dict[str, Any] | None = None
    prod_winter_active_ok = False
    if eff_winter_policy.activated_in_production and raw_q_msc is not None:
        wc_dict = windows_clock_payload or {}
        wc_offsets = wc_dict.get("offset_seconds") or []
        wc_ntp_ok = bool(wc_offsets) and all(abs(float(x)) <= 1.0 for x in wc_offsets)
        wc_sync_ok = (
            str(wc_dict.get("service", "")).strip().lower() == "running"
            and "cmos" not in str(wc_dict.get("source") or "").lower()
            and bool(wc_dict.get("source"))
            and not str(wc_dict.get("leap") or "").startswith("3")
            and wc_ntp_ok
        )
        winter_eval = evaluate_winter_only_bounded_policy(
            raw_broker_epoch_seconds=float(raw_q_msc) / 1000.0,
            broker_server=str((heartbeat_data or {}).get("broker_server") or ""),
            local_receipt_utc=now_dt,
            windows_time_synchronized=wc_sync_ok,
            ntp_offsets_within_1s=wc_ntp_ok,
            account_fingerprint=(heartbeat_data or {}).get("account_fingerprint"),
            terminal_identity=(heartbeat_data or {}).get("terminal_identity"),
            feed_connected=fresh_ea_connected,
            receipt_monotonic_ns=time.monotonic_ns(),
            windows_sync_evidence_age_seconds=windows_evidence_age_sec,
            ntp_evidence_age_seconds=windows_evidence_age_sec,
            policy=eff_winter_policy,
        )
        prod_winter_active_ok = bool(winter_eval.get("permitted_for_forward_use"))

    # Evaluate 10-point Clock Integrity Gate honestly:
    # - When winter policy is NOT activated OR fails any constraint -> stays strictly fail-closed!
    # - When authorized winter policy IS active & valid -> clears forward winter scope while preserving
    #   summer_utc_plus_3_empirically_verified=False and keeping all 2,721 historical samples untouched!
    clock_gate = ClockIntegrityGate().evaluate(
        windows_clock=windows_clock_payload if windows_clock_payload is not None else {},
        quarantined_samples_count=obs_info["quarantined_samples_total"],
        observed_lead_seconds=(
            round(max(0.0, -float(winter_eval["quote_age_seconds"])), 3)
            if prod_winter_active_ok and winter_eval is not None and winter_eval.get("quote_age_seconds") is not None
            else obs_info["observed_median_lead_seconds"]
        ),
        quote_age_seconds=(
            max(0.0, float(winter_eval["quote_age_seconds"]))
            if prod_winter_active_ok and winter_eval is not None and winter_eval.get("quote_age_seconds") is not None
            else None
        ),
        broker_utc_verified=prod_winter_active_ok,
        seasonal_dst_verified=False,
        forward_only_winter_policy_active=prod_winter_active_ok,
        approved_seasonal_scope=(
            f"winter_eet_utc_plus_2_bounded_until_{eff_winter_policy.hard_expires_at_utc}"
            if prod_winter_active_ok
            else "none_unverified"
        ),
        summer_utc_plus_3_empirically_verified=False,
        active_policy_id=eff_winter_policy.policy_id if eff_winter_policy.activated_in_production else None,
        active_policy_hard_expires_at_utc=(
            eff_winter_policy.hard_expires_at_utc if eff_winter_policy.activated_in_production else None
        ),
        feed_connected=market_feed_continuous,
        spread_valid=spread_within_entry_limit,
        contract_spec_verified=contract_metadata_fresh,
        completed_bars_aligned=prod_winter_active_ok,
        run_live_windows_query=False,
        run_live_ntp_compare=False,
    )
    clock_gate["live_ea_feed"] = {
        "connected": bool(fresh_ea_connected),
        "terminal_connected": bool(fresh_ea_connected),
        "heartbeat_fresh": heartbeat_fresh,
        "heartbeat_age_seconds": heartbeat_age_sec,
        "contract_metadata_fresh": contract_metadata_fresh,
        "live_spread_points": heartbeat_data.get("spread_points") if heartbeat_data else None,
        "live_spread_price": live_spread_price,
        "max_permitted_spread_price": default_risk.max_spread_price,
        "spread_within_entry_limit": spread_within_entry_limit,
        "quote_fresh": bool(prod_winter_active_ok),
        "quote_fresh_under_shadow_winter_eet": quote_fresh_shadow_eet,
        "quote_shadow_winter_age_seconds": quote_shadow_winter_age_sec,
        "market_feed_continuous": market_feed_continuous,
        "market_likely_closed_or_quote_frozen": market_likely_closed_or_quote_frozen,
        "raw_broker_quote_time_msc": heartbeat_data.get("quote_time_msc") if heartbeat_data else None,
        "raw_broker_quote_time_iso": heartbeat_data.get("quote_time_utc") if heartbeat_data else None,
        "normalized_quote_utc": (
            winter_eval.get("candidate_normalized_utc") if prod_winter_active_ok and winter_eval else None
        ),
        "ea_quote_time_utc_is_server_wall_clock_not_utc": bool(heartbeat_data and heartbeat_data.get("quote_time_utc")),
        "normalized_utc_active": bool(prod_winter_active_ok),
        "policy_id": eff_winter_policy.policy_id if eff_winter_policy.activated_in_production else None,
        "policy_hard_expires_at_utc": (
            eff_winter_policy.hard_expires_at_utc if eff_winter_policy.activated_in_production else None
        ),
        "summer_utc_plus_3_empirically_verified": False,
        "windows_clock_evidence_age_seconds": windows_evidence_age_sec,
    }
    clock_gate["winter_policy_evaluation"] = winter_eval
    clock_gate["legacy_observation_quarantine"] = {
        "legacy_market_json_connected": bool(market_info.get("connected", False)),
        "legacy_market_json_status": market_info.get("status", "unverified"),
        "quarantined_samples_total": obs_info["quarantined_samples_total"],
        "observed_median_lead_seconds": obs_info["observed_median_lead_seconds"],
        "quarantined_frames_present": bool(market_info.get("quarantined_frames")),
    }
    clock_gate["latest_broker_clock_probe"] = latest_probe

    # Check compiled MQL5 artifact locally (without mutating anything)
    effective_repo = repo_root or Path(__file__).resolve().parents[2]
    mq5_path = effective_repo / "mql5" / "ConfluenceAI_ExecutionBridge.mq5"
    ex5_path = effective_repo / "mql5" / "ConfluenceAI_ExecutionBridge.ex5"

    # Load active grants & runtime health
    active_grants = grants.active_grants()
    runtime_health = dual.runtime_health_snapshot()
    mode_str = runtime_health["engine_a"].get("operating_mode", OperatingMode.HISTORICAL_RESEARCH.value)
    try:
        op_mode = OperatingMode(mode_str)
    except ValueError:
        op_mode = OperatingMode.HISTORICAL_RESEARCH

    strategies = lifecycle.list_all()
    has_validated_demo_strat = any(
        s.stage.value in ("DEMO_CANDIDATE", "AUTHORIZED_DEMO") and not s.falsified
        for s in strategies
    )

    unresolved_intents, gateway_estop = _count_unresolved_gateway_intents(storage)
    ea_storage_fail_closed = bool(heartbeat_data.get("storage_fail_closed")) if heartbeat_data else False
    ea_uncertain = bool(heartbeat_data.get("uncertain_quarantine_active")) if heartbeat_data else False
    hb_emergency = bool(heartbeat_data.get("emergency_stop_active")) if heartbeat_data else False
    effective_emergency = hb_emergency or gateway_estop

    # V2.0.0-rc2 safe bounded checkpoint reads BEFORE readiness evaluation so corrupted/unreadable
    # checkpoints fail closed for execution-critical state and NEVER fabricate healthy status.
    ea_cp_read = storage.read_json_safe(Path("checkpoints/engine_a_checkpoint.json"), now_utc=now_dt)
    eb_cp_read = storage.read_json_safe(Path("checkpoints/engine_b_checkpoint.json"), now_utc=now_dt)
    ea_hb_read = storage.read_json_safe(Path("checkpoints/engine_a_heartbeat.json"), now_utc=now_dt)
    eb_hb_read = storage.read_json_safe(Path("checkpoints/engine_b_heartbeat.json"), now_utc=now_dt)
    ea_cp_meta = _build_checkpoint_availability_meta(ea_cp_read, fallback_heartbeat_res=ea_hb_read, now_dt=now_dt)
    eb_cp_meta = _build_checkpoint_availability_meta(eb_cp_read, fallback_heartbeat_res=eb_hb_read, now_dt=now_dt)
    ea_cp: dict[str, Any] = dict(ea_cp_read["data"]) if ea_cp_meta["available"] and isinstance(ea_cp_read["data"], dict) else {}
    eb_cp: dict[str, Any] = dict(eb_cp_read["data"]) if eb_cp_meta["available"] and isinstance(eb_cp_read["data"], dict) else {}
    ea_checkpoint_fail_closed = bool(ea_cp_meta["degraded"])
    effective_storage_fail_closed = bool(ea_storage_fail_closed or ea_checkpoint_fail_closed)

    hb_trade_mode = (
        heartbeat_data.get("account_trade_mode")
        if heartbeat_data and heartbeat_fresh
        else (readonly_probe.get("trade_mode") if readonly_probe else (heartbeat_data.get("account_trade_mode") if heartbeat_data else None))
    )
    hb_connected = (
        bool(heartbeat_data.get("terminal_connected")) and heartbeat_fresh
        if heartbeat_data
        else (bool(readonly_probe.get("connected")) if readonly_probe else bool(market_info.get("connected")))
    )

    badge = derive_status_badge(
        emergency_stopped=effective_emergency or ea_checkpoint_fail_closed,
        connected=hb_connected,
        account_trade_mode=hb_trade_mode,
        feed_quarantined=not bool(clock_gate["gate_passed"]),
        market_closed=False,
        strategy_validated=has_validated_demo_strat,
        demo_grant_active=len(active_grants) > 0,
        operating_mode=op_mode,
    )

    # Multi-timeframe analysis over verified or quarantined bars (clearly tagged!)
    verified_frames = market_info.get("frames") or {}
    quarantined_frames = market_info.get("quarantined_frames") or {}
    mtf_verified = analyze_multi_timeframe_xauusd(verified_frames)
    mtf_quarantined = analyze_multi_timeframe_xauusd(quarantined_frames) if quarantined_frames else None

    acct_src = heartbeat_data or readonly_probe
    broker_equity = float(acct_src.get("equity", 0.0)) if acct_src else 0.0
    allocation_summary = compute_equity_allocation(
        broker_equity=broker_equity,
        allocated_strategy_budget=default_risk.allocated_strategy_budget_usd,
        risk_per_trade_pct=default_risk.risk_per_position_pct,
        aggregate_risk_cap_pct=default_risk.aggregate_open_risk_pct,
        current_total_open_risk=sum(
            p.planned_cash_risk for p in ownership.list_positions(only_open=True)
        ),
        currency=(acct_src.get("currency") if acct_src else None) or "USD",
    ).model_dump()

    # V1.9.2 safety fix: Gate #6 MUST require fresh connected EA position evidence (never hardcoded True!)
    existing_positions_reconciled = False
    if (
        fresh_ea_connected
        and heartbeat_data is not None
        and isinstance(heartbeat_data.get("open_positions"), list)
        and not effective_storage_fail_closed
        and not ea_uncertain
        and ownership.new_entries_suspension_reason() is None
    ):
        try:
            raw_open = heartbeat_data.get("open_positions") or []
            broker_pos_models = [BrokerPositionState(**p) for p in raw_open if isinstance(p, dict)]
            margin_mode_str = str(heartbeat_data.get("account_margin_mode") or "UNKNOWN")
            mm_enum = (
                AccountMarginMode(margin_mode_str)
                if margin_mode_str in AccountMarginMode._value2member_map_
                else AccountMarginMode.UNKNOWN
            )
            netting_blocked, _ = ownership.check_netting_collision(
                symbol=str(heartbeat_data.get("symbol") or "XAUUSD"),
                margin_mode=mm_enum,
                broker_positions=broker_pos_models,
                ai_magic_number=180001,
            )
            broker_tickets = {p.position_ticket for p in broker_pos_models}
            tracked_open_ai = [
                p for p in ownership.list_positions(only_open=True) if p.ownership == "AI_OWNED"
            ]
            tracked_matches_broker = all(p.position_ticket in broker_tickets for p in tracked_open_ai)
            existing_positions_reconciled = (not netting_blocked) and tracked_matches_broker
        except Exception:
            existing_positions_reconciled = False

    ea_exec_enabled = bool(heartbeat_data.get("expert_trade_allowed")) if heartbeat_data else False
    grant_issuable = bool(
        authoritative_ea_account is not None
        and authoritative_ea_account.is_authoritatively_demo
        and contract_verified
        and existing_positions_reconciled
        and bool(clock_gate["gate_passed"])
        and ex5_path.is_file()
        and heartbeat_fresh
        and ea_exec_enabled
        and unresolved_intents == 0
        and not ea_uncertain
        and not effective_storage_fail_closed
        and not effective_emergency
    )

    readiness = evaluate_phase18_demo_readiness(
        account=authoritative_ea_account,
        clock_report=clock_gate,
        contract_verified=contract_verified,
        risk_checks_passed=True,
        existing_positions_reconciled=existing_positions_reconciled,
        unresolved_execution_intents=unresolved_intents + (1 if ea_uncertain else 0),
        emergency_stop_verified_offline=True,
        grant_issuable=grant_issuable,
        ea_compiled_ex5_exists=ex5_path.is_file(),
        strategy_validated_for_demo=has_validated_demo_strat,
        heartbeat_fresh=heartbeat_fresh,
        ea_execution_enabled=ea_exec_enabled,
        emergency_stop_active=effective_emergency,
        storage_fail_closed=effective_storage_fail_closed,
        account_evidence_source=(
            "mt5_ea_heartbeat"
            if authoritative_ea_account is not None
            else ("mt5_ea_heartbeat_stale_or_invalid" if heartbeat_data is not None else "disconnected")
        ),
        last_heartbeat_utc=heartbeat_data.get("heartbeat_utc") if heartbeat_data else None,
    )

    # Cross-check Python-verified mutual IPC handshake for the CURRENT live EA boot identity
    # (NEVER treat bridge_secret_loaded=True alone as proof that both sides hold matching keys!)
    hs_res = storage.read_json_safe(Path("checkpoints/ipc_handshake_state.json"), now_utc=now_dt)
    py_hs_verified = False
    py_hs_last_utc: str | None = None
    py_hs_consecutive = 0
    if hs_res["ok"] and isinstance(hs_res["data"], dict) and heartbeat_data is not None and bridge_protocol_compatible:
        hs_raw = hs_res["data"]
        if (
            hs_raw.get("verified") is True
            and hs_raw.get("protocol_version") == BRIDGE_PROTOCOL_VERSION
            and hs_raw.get("ea_boot_id") == heartbeat_data.get("ea_boot_id")
        ):
            py_hs_verified = True
            py_hs_last_utc = hs_raw.get("last_successful_handshake_utc")
            py_hs_consecutive = int(hs_raw.get("consecutive_successes") or 0)

    ea_secret_loaded = bool(heartbeat_data.get("bridge_secret_loaded")) if heartbeat_data else False
    ea_hs_verified = bool(heartbeat_data.get("ipc_handshake_verified")) if heartbeat_data else False
    ea_ipc_last_err = int(heartbeat_data.get("ipc_last_error_code") or 0) if heartbeat_data else 0
    ea_ipc_last_utc = heartbeat_data.get("ipc_last_successful_handshake_utc") if heartbeat_data else None
    mutual_ipc_handshake_verified = bool(
        bridge_protocol_compatible and ea_secret_loaded and ea_hs_verified and py_hs_verified
    )

    # V2.0.0-rc2 telemetry: fail closed when Engine A checkpoint is degraded/unreadable; never fabricate healthy state.
    open_pos_list = ownership.list_positions(only_open=True)
    manual_override_open = any(p.ownership == "MANUAL_TAKEOVER" for p in open_pos_list)
    ea_running = bool(runtime_health["engine_a"].get("pid")) and not ea_checkpoint_fail_closed
    if ea_checkpoint_fail_closed:
        ea_lifecycle_state = EngineALifecycleState.EXECUTION_HALTED.value
    elif ea_cp_meta["available"] and ea_cp.get("lifecycle_state"):
        ea_lifecycle_state = str(ea_cp["lifecycle_state"])
    else:
        ea_lifecycle_state = derive_engine_a_lifecycle_state(
            running=ea_running,
            operating_mode=op_mode,
            emergency_stopped=effective_emergency,
            uncertain_quarantine=bool(ea_uncertain or unresolved_intents > 0),
            feed_quarantined=not bool(clock_gate["gate_passed"]),
            recovering=False,
            manual_override_active=manual_override_open,
            open_positions_count=len(open_pos_list),
            active_demo_grant=len(active_grants) > 0,
            demo_session_active=len(active_grants) > 0 and op_mode is OperatingMode.MT5_DEMO,
        ).value

    # Aggregate sanitized storage reliability telemetry across Engine A, Engine B, and durable retry/failure log
    persisted_sr = storage.load_persisted_telemetry_summary(max_recent_events=10)
    local_sr = storage.storage_telemetry_snapshot()
    ea_sr = ea_cp.get("storage_reliability") if isinstance(ea_cp.get("storage_reliability"), dict) else {}
    eb_sr = eb_cp.get("storage_reliability") if isinstance(eb_cp.get("storage_reliability"), dict) else {}
    cp_ts_candidates = [
        ts
        for ts in (
            local_sr.get("last_successful_checkpoint_utc"),
            ea_sr.get("last_successful_checkpoint_utc"),
            eb_sr.get("last_successful_checkpoint_utc"),
            ea_cp.get("last_tick_utc") if ea_cp_meta["available"] else None,
            eb_cp.get("last_tick_utc") if eb_cp_meta["available"] else None,
        )
        if isinstance(ts, str) and ts.strip()
    ]
    last_successful_cp_utc = max(cp_ts_candidates) if cp_ts_candidates else None
    storage_reliability = {
        "atomic_replace_max_attempts": local_sr["atomic_replace_max_attempts"],
        "atomic_replace_max_sleep_budget_ms": local_sr["atomic_replace_max_sleep_budget_ms"],
        "atomic_replace_retries_total": max(
            int(persisted_sr.get("atomic_replace_retries_total") or 0),
            int(local_sr.get("atomic_replace_retries_total") or 0),
            int(ea_sr.get("atomic_replace_retries_total") or 0),
            int(eb_sr.get("atomic_replace_retries_total") or 0),
        ),
        "atomic_replace_retry_recoveries_total": max(
            int(persisted_sr.get("atomic_replace_retry_recoveries_total") or 0),
            int(local_sr.get("atomic_replace_retry_recoveries_total") or 0),
            int(ea_sr.get("atomic_replace_retry_recoveries_total") or 0),
            int(eb_sr.get("atomic_replace_retry_recoveries_total") or 0),
        ),
        "atomic_replace_retry_exhausted_total": max(
            int(persisted_sr.get("atomic_replace_retry_exhausted_total") or 0),
            int(local_sr.get("atomic_replace_retry_exhausted_total") or 0),
            int(ea_sr.get("atomic_replace_retry_exhausted_total") or 0),
            int(eb_sr.get("atomic_replace_retry_exhausted_total") or 0),
        ),
        "atomic_replace_max_retry_delay_ms": round(
            max(
                float(persisted_sr.get("atomic_replace_max_retry_delay_ms") or 0.0),
                float(local_sr.get("atomic_replace_max_retry_delay_ms") or 0.0),
                float(ea_sr.get("atomic_replace_max_retry_delay_ms") or 0.0),
                float(eb_sr.get("atomic_replace_max_retry_delay_ms") or 0.0),
            ),
            3,
        ),
        "checkpoint_write_failures_total": max(
            int(persisted_sr.get("checkpoint_write_failures_total") or 0),
            int(local_sr.get("checkpoint_write_failures_total") or 0),
            int(ea_sr.get("checkpoint_write_failures_total") or 0),
            int(eb_sr.get("checkpoint_write_failures_total") or 0),
        ),
        "checkpoint_read_failures_total": max(
            int(persisted_sr.get("checkpoint_read_failures_total") or 0),
            int(local_sr.get("checkpoint_read_failures_total") or 0),
            int(ea_sr.get("checkpoint_read_failures_total") or 0),
            int(eb_sr.get("checkpoint_read_failures_total") or 0),
        ),
        "last_successful_checkpoint_utc": last_successful_cp_utc,
        "engine_a_checkpoint": ea_cp_meta,
        "engine_b_checkpoint": eb_cp_meta,
        "fail_closed_triggered": effective_storage_fail_closed,
        "recent_events": persisted_sr.get("recent_events") or [],
    }

    incident_log = EngineAIncidentLog(storage)
    eb_control = EngineBControlStore(storage).load()
    resource_health = LocalHardwareResourceGuard(data_root=storage.root).evaluate()
    isolation_audit = audit_engine_b_os_isolation(
        data_root=storage.root,
        bridge_root=effective_bridge_root,
        run_subprocess_probe=False,
    )
    rejected_admissions = RejectedMemoryAdmissionLog(storage).list_all()
    pipeline_stats = InterEngineEventPipeline(storage).stats()
    frozen_strat = runtime_health["engine_a"].get("frozen_strategy")
    strategy_eligibility = lifecycle.evaluate_eligibility_summary(
        frozen_strategy_version=(frozen_strat.get("strategy_version") if isinstance(frozen_strat, dict) else None),
    )
    cost_calibration = load_broker_cost_calibration(journal)
    v195_policy = V195BoundedDemoPolicy()
    v195_session_state = AutonomousSessionStateStore(storage)
    curriculum_summary = HistoricalResearchCurriculum(storage).inspect_available_curriculum()
    rc3_risk_policy = ResearchRiskPolicyV3()
    rc3_lifecycle_policy = ResearchLifecyclePolicy()
    rc3_nvidia_policy = NvidiaBudgetPolicyRc3()
    rc4_nvidia_policy = NvidiaBudgetPolicyRc4()
    rc3_exposure_summary = DataExposureLedger(storage).summarize()
    rc3_memory_spec = build_rc3_memory_schema_specification()

    # Phase R — Read-only RC4 Live AI Research Activation & Evidence Intelligence telemetry (zero secrets, zero live calls!)
    ext_grant_snap = ExternalGrantStore(storage).snapshot()
    try:
        budget_ledger_snap = SharedBudgetLedger(storage).snapshot()
    except Exception:
        budget_ledger_snap = {"healthy": False, "corrupted": True, "accounting": {}}
    bl_acct = budget_ledger_snap.get("accounting") or {}
    bl_cat = bl_acct.get("category_accounting") or {}

    from engine.execution.operation_status import (
    operation07a_status,
    operation_genesis_status,
    operation_genesis_ii_status,
    operation_genesis_iii_status,
    operation_status,
)
    operation = operation_status(storage.root, rc4_nvidia_policy.configured_model)
    rc4_live_ai_activation = {
        "schema_version": "rc4-live-ai-activation-v1",
        "provider": "nvidia_nim",
        "configured_model": rc4_nvidia_policy.configured_model,
        "model_availability_status": ModelAvailabilityStatus.AVAILABLE_IN_CATALOG.value if operation.get("catalog_verified") else ModelAvailabilityStatus.NOT_CHECKED.value,
        "model_availability_note": (
            "Catalog status comes from local evidence. Dashboard polling does not contact NVIDIA."
        ),
        "external_inference_enabled_by_default": False,
        "live_external_calls_permitted_without_grant": False,
        "broker_execution_authority": "DENIED",
        "dedicated_os_isolation_pending": not bool(isolation_audit.get("dedicated_low_privilege_os_account_active")),
        "governance_schemas": {
            "request_category_policy": EXTERNAL_REQUEST_POLICY_VERSION,
            "grant_schema_version": GRANT_SCHEMA_V2,
            "ledger_schema_version": LEDGER_SCHEMA_VERSION_ID,
            "budget_policy_version": rc4_nvidia_policy.policy_version,
        },
        "grant_v2_status": {
            "healthy": bool(ext_grant_snap.get("healthy", True)),
            "active_grant_present": ext_grant_snap.get("active_grant") is not None,
            "active_grant": ext_grant_snap.get("active_grant"),
            "recent_grants_count": len(ext_grant_snap.get("recent_grants") or []),
            "per_job_ceilings": {
                "max_catalog_requests": rc4_nvidia_policy.max_catalog_requests_per_cycle,
                "max_inference_requests": rc4_nvidia_policy.max_inference_requests_per_cycle,
                "max_total_http_requests": rc4_nvidia_policy.max_total_http_requests_per_cycle,
                "max_tokens": rc4_nvidia_policy.max_tokens_per_cycle,
                "max_concurrency": rc4_nvidia_policy.max_concurrency,
                "automatic_retries": rc4_nvidia_policy.automatic_retries,
                "grant_ttl_seconds": rc4_nvidia_policy.grant_ttl_seconds,
            },
        },
        "budget_ledger_v2": {
            "healthy": bool(budget_ledger_snap.get("healthy", False)),
            "corrupted": bool(budget_ledger_snap.get("corrupted", False)),
            "emergency_stop": bool(budget_ledger_snap.get("emergency_stop", False)),
            "daily_http_limit": int(bl_cat.get("rc4_daily_total_http_limit", rc4_nvidia_policy.max_http_requests_per_day)),
            "daily_inference_limit": int(bl_cat.get("rc4_daily_inference_limit", rc4_nvidia_policy.max_inference_requests_per_day)),
            "daily_token_limit": int(bl_cat.get("rc4_daily_inference_token_limit", rc4_nvidia_policy.max_tokens_per_day)),
            "catalog_requests_confirmed": int(bl_cat.get("catalog_requests_confirmed", 0)),
            "inference_requests_confirmed": int(bl_cat.get("inference_requests_confirmed", 0)),
            "total_http_requests_confirmed": int(bl_cat.get("total_http_requests_confirmed", 0)),
            "catalog_requests_reserved": int(bl_cat.get("catalog_requests_reserved", 0)),
            "inference_requests_reserved": int(bl_cat.get("inference_requests_reserved", 0)),
            "unresolved_catalog_requests": int(bl_cat.get("unresolved_catalog_requests", 0)),
            "unresolved_inference_requests": int(bl_cat.get("unresolved_inference_requests", 0)),
            "confirmed_tokens": int(bl_acct.get("confirmed_tokens", 0)),
            "reserved_tokens": int(bl_acct.get("reserved_tokens", 0)),
            "unresolved_tokens": int(bl_acct.get("unresolved_tokens", 0)),
            "current_agent": budget_ledger_snap.get("current_agent"),
            "historical_unresolved_tokens": int(budget_ledger_snap.get("historical_unresolved_tokens",0)),
            "historical_unresolved_requests_total": int(budget_ledger_snap.get("unresolved_requests_count", 0)),
            "available_daily_http_requests": int(bl_cat.get("rc4_available_daily_http_requests", rc4_nvidia_policy.max_http_requests_per_day)),
            "available_daily_inference_tokens": int(bl_cat.get("rc4_available_daily_inference_tokens", rc4_nvidia_policy.max_tokens_per_day)),
        },
        "reviewed_memory_summary": {
            "production_memory_records": 65,
            "production_correction_overlays": 19,
            "quarantined_observations": 2721,
            "production_memory_mutated_by_rc4": False,
            "operation_06_proposals_total": 14,
            "operation_06_review_breakdown": {
                "REVIEWED_ELIGIBLE_FOR_ADMISSION": 1,
                "REVIEWED_REQUIRES_CORRECTION": 2,
                "REVIEWED_SCOPE_RESTRICTED": 9,
                "REVIEWED_INSUFFICIENT_EVIDENCE": 2,
                "admitted_to_production": 0,
            },
            "causal_retrieval_enabled": True,
            "preserves_conflicting_evidence": True,
        },
        "operation_06_status": {
            "operation_id": "operation06_diversified_ai_research_20261230T114000Z",
            "status": "COMPLETED_ZERO_CANDIDATES_NVIDIA_PILOT_BLOCKED",
            "primary_trials": 26,
            "execution_aware_stress_trials": 9,
            "scored_replay_invocations": 61,
            "determinism_verification_invocations": 1,
            "total_replay_invocations": 62,
            "validation_candidates": 0,
            "op06_t23_cost_stress_mode": "ANALYTICAL_COST_SENSITIVITY_ONLY",
            "reporting_reconciled_append_only": True,
        },
        "operation_07_status": operation,
        "operation_07a_status": operation07a_status(storage.root),
        "operation_genesis_status": operation_genesis_status(storage.root),
        "operation_genesis_ii_status": operation_genesis_ii_status(storage.root),
        "operation_genesis_iii_status": operation_genesis_iii_status(storage.root),
        "signal_and_financing_enhancements": {
            "signal_entry_modes": ["STATE_REENTRY", "EDGE_TRIGGERED_ENTRY", "CONFIRMED_REARM_ENTRY"],
            "default_signal_entry_mode": "STATE_REENTRY",
            "financing_policy_modes": ["unknown_disclosed", "conservative_sensitivity_scenario"],
            "default_financing_policy_mode": "unknown_disclosed",
        },
    }
    rc3_research_intelligence = {
        "policy_version": RESEARCH_RISK_POLICY_V3,
        "research_laboratory": {
            "engine_b_workload_state": (
                "CHECKPOINT_UNAVAILABLE"
                if eb_cp_meta["degraded"]
                else (eb_cp.get("workload_state") or eb_control.get("workload_state", "IDLE"))
            ),
            "research_phase": eb_control.get("research_phase", "EVIDENCE_COLLECTION"),
            "pause_category": eb_cp.get("pause_category") or eb_control.get("pause_category", "none"),
            "pause_reason": eb_control.get("pause_reason"),
            "active_job_category": eb_control.get("active_job_category"),
            "active_task_id": eb_control.get("active_task_id"),
            "session_experiment_ceiling": 5,
            "supported_instruments": list(SUPPORTED_RC3_INSTRUMENTS),
            "supported_timeframes": list(SUPPORTED_RC3_TIMEFRAMES),
            "diversified_strategy_primitives": sorted(RC3_PRIMITIVE_REGISTRY.keys()),
        },
        "risk_intelligence": {
            "policy_version": rc3_risk_policy.policy_version,
            "legacy_policy_preserved": "ma20-60-protected-v2",
            "separated_measurements": [
                "initial_planned_risk_usd",
                "remaining_entry_relative_risk_usd",
                "current_mark_to_stop_exposure_usd",
                "unrealized_profit_giveback_usd",
                "aggregate_entry_admission_risk_usd",
            ],
            "max_risk_per_trade_pct": rc3_risk_policy.max_risk_per_trade_pct,
            "max_aggregate_entry_risk_pct": rc3_risk_policy.max_aggregate_entry_risk_pct,
            "daily_loss_limit_pct": rc3_risk_policy.daily_loss_limit_pct,
            "weekly_loss_limit_pct": rc3_risk_policy.weekly_loss_limit_pct,
            "max_drawdown_halt_pct": rc3_risk_policy.max_drawdown_halt_pct,
            "cooldown_policy": {
                "consecutive_loss_trigger": rc3_lifecycle_policy.consecutive_loss_trigger,
                "cooldown_duration_seconds": rc3_lifecycle_policy.cooldown_duration_seconds,
                "simulated_time_enforced": True,
                "calendar_convention": rc3_lifecycle_policy.calendar_convention,
            },
            "explicit_rejection_codes": [
                "NO_TRADE_INSUFFICIENT_RISK_BUDGET",
                "NO_TRADE_MINIMUM_VOLUME",
                "NO_TRADE_INSUFFICIENT_MARGIN",
                "NO_TRADE_INVALID_CONTRACT",
                "NO_TRADE_UNKNOWN_COSTS",
                "NO_TRADE_INVALID_STOP",
                "NO_TRADE_AGGREGATE_RISK_LIMIT",
            ],
        },
        "ai_research_intelligence": {
            "inference_mode_default": "local_deterministic_or_mock_offline",
            "external_inference_active": False,
            "nvidia_budget_policy": rc3_nvidia_policy.model_dump(),
            "proposal_firewall_active": True,
            "arbitrary_code_execution_blocked": True,
            "agent_roles": [
                "market_analyst",
                "strategy_researcher",
                "risk_analyst",
                "backtest_reviewer",
                "research_coordinator",
            ],
        },
        "strategy_comparison_and_exposure": {
            "qualification_thresholds": FROZEN_RC3_QUALIFICATION_THRESHOLDS,
            "cost_stress_modes": ["ANALYTICAL_COST_SENSITIVITY", "EXECUTION_AWARE_COST_STRESS"],
            "production_strategy_status": strategy_eligibility["eligibility_status"],
            "data_exposure": rc3_exposure_summary,
        },
        "research_memory_v3": {
            "schema_version": rc3_memory_spec["schema_version"],
            "categories": rc3_memory_spec["memory_categories"],
            "loss_attribution_categories": rc3_memory_spec["loss_attribution_categories"],
            "production_baseline_preserved": rc3_memory_spec["production_baseline_preserved"],
            "proposed_admissions_distinct_from_production": True,
            "learning_terminology": rc3_memory_spec["learning_terminology"],
        },
    }

    # Exact Section 16 Release Acceptance Matrix (honestly separating offline/live/empirical states!)
    release_acceptance_matrix = [
        {
            "capability": "V1.9.2b Native MT5 Demo Fill, 5-ID Reconciliation & Manual Override",
            "status": "LIVE_DEMO_VERIFIED",
            "evidence": "Verified live MetaQuotes-Demo fill (<redacted-demo-ticket>), manual SL modify (0.31s), halt-first manual close (<redacted-demo-ticket>), 0 open exposure.",
        },
        {
            "capability": "V1.9.3 Engine A 11-State Lifecycle & Passive Disconnect Recovery",
            "status": "OFFLINE_VERIFIED",
            "evidence": "Implemented in engine_a_supervisor.py; live 2-hour soak awaits separate operator authorization.",
        },
        {
            "capability": "V1.9.3 Periodic W32Time/NTP Clock Maintenance & Winter Policy",
            "status": "LIVE_READ_ONLY_VERIFIED",
            "evidence": "6/6 live periodic read-only refreshes succeeded (max NTP offset <=0.16s); winter-only policy expires 2027-03-28T00:00:00Z; summer UTC+3 unverified.",
        },
        {
            "capability": "V1.9.3 Engine B Process/Storage Isolation (Non-Admin Local User)",
            "status": "BLOCKED" if isolation_audit["operational_blockers"] else "OFFLINE_VERIFIED",
            "evidence": "Process env allowlist & EngineBStorageGuard enforced; dedicated least-privilege Windows OS account awaits operator admin authorization.",
        },
        {
            "capability": "V1.9.3 Strict Post-Trade Memory Eligibility Gate",
            "status": "OFFLINE_VERIFIED",
            "evidence": "Hard memory_eligible==True guard & idempotent rejected_memory_admissions.jsonl audit log; $12.29 infra trade permanently excluded.",
        },
        {
            "capability": "V1.9.4 Engine B 13-State Lifecycle, 16GB ResourceGuard & Multi-Dimensional MTF",
            "status": "OFFLINE_VERIFIED",
            "evidence": "EngineBControlStore, LocalHardwareResourceGuard, HistoricalResearchCurriculum, causal BOS/ATR features & 4-domain failure attribution implemented.",
        },
        {
            "capability": "V1.9.5 Bounded Autonomous Demo Runtime & Shadow Replay Comparator",
            "status": "NOT_AUTHORIZED",
            "evidence": "Implemented & offline-verified; autonomous demo cohort blocked until a strategy passes validation & operator approves each session.",
        },
        {
            "capability": "V1.6.2 Matched Learning-Effectiveness Comparison (Arms A/B/C)",
            "status": "NOT_AUTHORIZED",
            "evidence": "Original predeclared tasks preserved untouched; production NVIDIA NIM run awaits separate operator budget authorization.",
        },
        {
            "capability": "V2.0.0-rc5.3 Bounded SSE streaming transport, v5.3 structured contracts, Operation 08 deterministic research & Experiment 3 18-gate readiness",
            "status": "OFFLINE_VERIFIED",
            "evidence": "Bounded SSE transport (connect=15s/write=15s/pool=5s/first_content=90s/read_idle=45s/absolute=180s, 0 retries), 35-scenario fault injection, OP06-T23 stress gap resolution, OP07-T11 matched comparison, and offline parity verified; live NVIDIA streaming awaits separate operator authorization.",
        },
        {
            "capability": "Profitable Autonomous Strategy Validation",
            "status": "BLOCKED" if not strategy_eligibility["autonomous_demo_entry_permitted"] else "OFFLINE_VERIFIED",
            "evidence": f"Current eligibility: {strategy_eligibility['eligibility_status']}. Prior negative XAUUSD findings preserved honestly.",
        },
    ]

    # V2.1 Trader-First Experience: plain-English status, account separation, 4-control backend state,
    # revised 6-experiment XAUUSD roadmap (Exp 7 removed), and Section 24 Genesis III reconciliations.
    latest_journal_entries = journal.list_latest_entries()
    acct_registry = AccountRegistryStore(storage)
    acct_mgmt = acct_registry.build_public_summary(
        active_snapshot=authoritative_ea_account,
        journal_entries=latest_journal_entries,
        symbol_spec=market_info.get("spec"),
    )
    lab_ctrl = LabControlManager(storage, repo_root=repo_root)
    v21_controls = lab_ctrl.build_controls_snapshot(
        strategy_eligibility=strategy_eligibility,
        account_connected=hb_connected,
        account_trade_mode=hb_trade_mode or "DISCONNECTED",
        clock_gate_passed=bool(clock_gate.get("gate_passed")),
        ea_boot_id=heartbeat_data.get("ea_boot_id") if heartbeat_data else None,
        emergency_stop_active=effective_emergency,
        active_grants_count=len(active_grants),
        allocated_budget_usd=float(acct_mgmt["allocated_strategy_budget_usd"]),
        risk_per_trade_pct=float(acct_mgmt["risk_per_trade_pct"]),
        small_balance_feasible=bool(acct_mgmt["small_balance_feasibility"]["trade_available"]),
        expert_trade_allowed=bool(acct_src.get("expert_trade_allowed")) if acct_src else False,
        open_positions_count=len(open_pos_list),
        now_utc=now_dt,
    )

    # Build trader-friendly active warnings (never mutates machine status codes)
    active_warnings: list[dict[str, Any]] = []
    if effective_emergency:
        active_warnings.append(translate_status("EMERGENCY_STOP"))
    if (hb_trade_mode or "") == "REAL":
        active_warnings.append(translate_status("REAL_ACCOUNT_READ_ONLY"))
    if not strategy_eligibility.get("autonomous_demo_entry_permitted", False):
        active_warnings.append(translate_status("NO_VALIDATED_STRATEGY_AVAILABLE"))
    if not bool(clock_gate.get("gate_passed")):
        active_warnings.append(translate_status("CLOCK_INTEGRITY_FAILED"))
    if bool(ea_uncertain or unresolved_intents > 0):
        active_warnings.append(translate_status("UNKNOWN_OUTCOME_QUARANTINED"))
    if manual_override_open:
        active_warnings.append(translate_status("MANUAL_TAKEOVER"))
    if not acct_mgmt["small_balance_feasibility"]["trade_available"]:
        active_warnings.append(translate_status("NO_TRADE_MINIMUM_VOLUME"))

    # Section 4 — Official revised 6-experiment XAUUSD-focused roadmap (Experiment 7 removed)
    v21_experiment_roadmap = [
        {
            "experiment": 1,
            "name": "Experiment 1",
            "objective": "Native demo execution and human override",
            "instrument": "XAUUSD",
            "status": "COMPLETED",
            "summary": "Verified native MT5 demo fill, 5-ID reconciliation, 0.31s manual SL override precedence, and halt-first closure (+$12.29 infrastructure test, excluded from strategy metrics).",
        },
        {
            "experiment": 2,
            "name": "Experiment 2",
            "objective": "Dual-engine operational reliability",
            "instrument": "XAUUSD",
            "status": "COMPLETED",
            "summary": "Completed 120-minute uninterrupted concurrent Engine A + Engine B soak plus Genesis III 30-minute live passive soak (179/179 live heartbeats, 0 broker orders).",
        },
        {
            "experiment": 3,
            "name": "Experiment 3",
            "objective": "Autonomous XAUUSD demo trading",
            "instrument": "XAUUSD",
            "status": "NOT_READY",
            "summary": "Blocked pending a statistically validated XAUUSD strategy, fresh Windows Time synchronization, current boot-ID IPC handshake, and explicit operator authorization.",
        },
        {
            "experiment": 4,
            "name": "Experiment 4",
            "objective": "Repeated autonomous trading consistency",
            "instrument": "XAUUSD",
            "status": "PENDING",
            "summary": "Planned multi-session XAUUSD demo consistency verification after Experiment 3 completes.",
        },
        {
            "experiment": 5,
            "name": "Experiment 5",
            "objective": "Controlled learning-effectiveness measurement",
            "instrument": "XAUUSD",
            "status": "PENDING",
            "summary": "Predeclared V1.6.2 Arms A/B/C matched comparison preserved; awaits separate operator approval.",
        },
        {
            "experiment": 6,
            "name": "Experiment 6",
            "objective": "Long-term system reliability and performance",
            "instrument": "XAUUSD",
            "status": "PENDING",
            "summary": "Extended operational stability, cost calibration, and long-horizon risk discipline on XAUUSD.",
        },
    ]

    # Live reconciled cumulative multiple-testing accounting (computed dynamically, never hardcoded!)
    from agents.multiple_testing import TrialRegistryStore

    live_trial_store = TrialRegistryStore(storage)
    live_trial_summary = live_trial_store.summarize_counts()
    live_xau_trial_summary = live_trial_store.summarize_counts(symbol="XAUUSD")

    # Section 24 — Non-destructive Genesis III Evidence Reconciliations (10 exact items + V2.1.3 dynamic trial summary)
    genesis_iii_reconciliation = {
        "non_destructive": True,
        "cumulative_trial_denominator_binding": 146,
        "cumulative_trial_denominator_inclusive": 148,
        "live_reconciled_n_trials": int(live_trial_summary.get("statistical_n_trials") or 0),
        "live_reconciled_xauusd_n_trials": int(live_xau_trial_summary.get("statistical_n_trials") or 0),
        "live_duplicate_evaluation_rows_collapsed": int(
            (live_trial_summary.get("counts") or {}).get("duplicate_evaluation_rows_collapsed") or 0
        ),
        "live_campaign_breakdown": live_trial_summary.get("campaign_breakdown") or [],
        "op08_t04_dual_finding": {
            "trial_id": "OP08-T04",
            "statistical_classification": "INCONCLUSIVE_STATISTICAL_POWER",
            "validation_trades": 21,
            "required_validation_trades": 30,
            "drawdown_halt_reached": True,
            "validation_max_drawdown_pct": 5.05,
            "drawdown_halt_threshold_pct": 5.00,
            "note": "OP08-T04 BOTH breached the 5% drawdown halt (5.05%) AND had insufficient validation trades (21/30).",
        },
        "op08_t01_stress_period_comparison": {
            "trial_id": "OP08-T01 (OP06-T23 reproduction)",
            "instrument": "XAUUSD",
            "timeframe": "H1",
            "common_window_bars": 3585,
            "common_window_end_utc": "2025-06-05T16:00:00+00:00",
            "rows": [
                {"multiplier": "1.0x", "full_policy_bars": 3585, "full_policy_net_usd": 1500.94, "common_window_net_usd": 1500.94, "full_policy_dd_pct": 5.01, "common_window_dd_pct": 5.01},
                {"multiplier": "1.5x", "full_policy_bars": 3587, "full_policy_net_usd": 1403.89, "common_window_net_usd": 1459.91, "full_policy_dd_pct": 5.27, "common_window_dd_pct": 4.80},
                {"multiplier": "2.0x", "full_policy_bars": 3586, "full_policy_net_usd": 1399.89, "common_window_net_usd": 1422.47, "full_policy_dd_pct": 5.05, "common_window_dd_pct": 4.86},
                {"multiplier": "3.0x", "full_policy_bars": 3586, "full_policy_net_usd": 1137.68, "common_window_net_usd": 1149.19, "full_policy_dd_pct": 5.07, "common_window_dd_pct": 4.97},
            ],
        },
        "confirmation_duration_estimate_scope": {
            "estimated_days": 373,
            "applies_strictly_to": "EURUSD H4 (OP07-T11)",
            "applies_to_xauusd": False,
        },
        "soak_vs_clock_separation": {
            "soak_gate_id": "E3-05",
            "soak_status": "PASS (30.11m continuous, 179/179 live heartbeats, 0 orders)",
            "clock_gate_id": "E3-03",
            "clock_status": "EXPIRED (host W32Time drift 0.985s->1.028s, Leap=3 observed during soak)",
        },
        "ipc_verification_separation": {
            "archived_live_proof": "v192_infra_fill_test_002 (10/10 mutual HMAC handshakes)",
            "current_boot_id_handshake_verified": mutual_ipc_handshake_verified,
        },
        "historical_unresolved_nvidia_tokens_preserved": 7805,
        "live_five_agent_verification_complete": False,
        "offline_contract_tests_distinct_from_live_nvidia": True,
        "live_mt5_sampling_distinct_from_isolated_engine_a": True,
    }

    return {
        "version": "2.1.3",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "operating_mode": op_mode.value,
        "status_badge": badge.value,
        "real_money_execution_prohibited": True,
        "demo_execution_currently_active": len(active_grants) > 0 and op_mode is OperatingMode.MT5_DEMO,
        "account": {
            "connected": hb_connected,
            "source": (
                "mt5_ea_heartbeat"
                if (heartbeat_data and heartbeat_fresh)
                else ("mt5_ea_heartbeat_stale" if heartbeat_data else (readonly_probe["source"] if readonly_probe else "disconnected"))
            ),
            "trade_mode": hb_trade_mode or "DISCONNECTED",
            "masked_login": acct_src.get("masked_login") if acct_src else None,
            "broker_server": acct_src.get("broker_server") if acct_src else None,
            "margin_mode": (heartbeat_data.get("account_margin_mode") if heartbeat_data else (readonly_probe.get("margin_mode") if readonly_probe else None)),
            "currency": (acct_src.get("currency") if acct_src else None) or "USD",
            "balance": acct_src.get("balance") if acct_src else None,
            "equity": acct_src.get("equity") if acct_src else None,
            "floating_pnl": acct_src.get("floating_pnl") if acct_src else None,
            "margin_used": acct_src.get("margin_used") if acct_src else None,
            "free_margin": acct_src.get("free_margin") if acct_src else None,
            "margin_level": acct_src.get("margin_level") if acct_src else None,
            "leverage": acct_src.get("leverage") if acct_src else None,
            "trade_allowed": acct_src.get("trade_allowed") if acct_src else False,
            "expert_trade_allowed": acct_src.get("expert_trade_allowed") if acct_src else False,
            "heartbeat_utc": heartbeat_data.get("heartbeat_utc") if heartbeat_data else (readonly_probe.get("observed_utc") if readonly_probe else None),
            "allocation": allocation_summary,
        },
        "mql5_bridge": {
            "ea_name": "ConfluenceAI_ExecutionBridge.mq5",
            "protocol_version": BRIDGE_PROTOCOL_VERSION,
            "ea_reported_protocol_version": raw_ea_protocol_version,
            "ea_version": heartbeat_data.get("ea_version") if heartbeat_data else None,
            "bridge_protocol_compatible": bridge_protocol_compatible,
            "bridge_secret_loaded": ea_secret_loaded,
            "ipc_handshake_verified": mutual_ipc_handshake_verified,
            "ipc_handshake_consecutive_verified": py_hs_consecutive if mutual_ipc_handshake_verified else 0,
            "ipc_last_error_code": ea_ipc_last_err,
            "ipc_last_successful_handshake_utc": py_hs_last_utc or ea_ipc_last_utc,
            "bridge_root_configured": effective_bridge_root is not None,
            "source_present": mq5_path.is_file(),
            "compiled_ex5_present": ex5_path.is_file(),
            "compiled_ex5_bytes": ex5_path.stat().st_size if ex5_path.is_file() else 0,
            "dll_imports_required": False,
            "ipc_transport": "local_filesystem_hmac_sha256_cmd_txt",
            "heartbeat_present": heartbeat_data is not None,
            "heartbeat_fresh": heartbeat_fresh,
            "heartbeat_seq": heartbeat_data.get("heartbeat_seq") if heartbeat_data else None,
            "ea_boot_id": heartbeat_data.get("ea_boot_id") if heartbeat_data else None,
            "ea_chart_id": heartbeat_data.get("ea_chart_id") if heartbeat_data else None,
            "single_instance_locked": bool(heartbeat_data.get("single_instance_locked")) if heartbeat_data else False,
            "storage_fail_closed": bool(heartbeat_data.get("storage_fail_closed")) if heartbeat_data else False,
            "quote_time_msc": heartbeat_data.get("quote_time_msc") if heartbeat_data else ((readonly_probe.get("quote") or {}).get("quote_time_msc") if readonly_probe else None),
            "quote_time_utc": heartbeat_data.get("quote_time_utc") if heartbeat_data else ((readonly_probe.get("quote") or {}).get("quote_time_utc") if readonly_probe else None),
            "pending_orders_count": len(heartbeat_data.get("pending_orders") or []) if heartbeat_data else 0,
            "recent_deals_count": len(heartbeat_data.get("recent_deals") or []) if heartbeat_data else 0,
            "uncertain_quarantine_active": bool(heartbeat_data.get("uncertain_quarantine_active")) if heartbeat_data else False,
            "heartbeat_error": heartbeat_error,
        },
        "clock_integrity": clock_gate,
        "observation_preservation": obs_info,
        "market_intelligence": {
            "symbol": "XAUUSD",
            "verified_mtf": mtf_verified,
            "quarantined_mtf_present": mtf_quarantined is not None,
            "last_quote": (
                {
                    "bid": heartbeat_data.get("bid"),
                    "ask": heartbeat_data.get("ask"),
                    "spread_points": heartbeat_data.get("spread_points"),
                    "quote_time_msc": heartbeat_data.get("quote_time_msc"),
                    "quote_time_utc": heartbeat_data.get("quote_time_utc"),
                    "source": "mt5_ea_heartbeat",
                }
                if heartbeat_data and heartbeat_data.get("bid") is not None
                else (readonly_probe.get("quote") if readonly_probe and readonly_probe.get("quote") else market_info.get("last_quote"))
            ),
            "frames": verified_frames,
            "quarantined_frames": quarantined_frames,
            "spec": market_info.get("spec"),
        },
        "risk_defaults": default_risk.model_dump(),
        "grants": {
            "active_count": len(active_grants),
            "total_count": len(grants.list_grants()),
            "active": [g.model_dump() for g in active_grants],
        },
        "positions": [p.model_dump() for p in ownership.list_positions(only_open=False)[:50]],
        "manual_interventions": [ev.model_dump() for ev in ownership.list_interventions()[-30:]],
        "new_entries_suspended_reason": ownership.new_entries_suspension_reason(),
        "trade_journal": {
            "entries": [e.model_dump() for e in journal.list_latest_entries()[:50]],
            "separated_performance": journal.summarize_separated_performance(),
        },
        "strategy_lifecycle": [s.model_dump() for s in strategies],
        "strategy_eligibility": strategy_eligibility,
        "v162_status": inspect_v162_production_status(storage),
        "v173_proposals": summarize_v173_proposals_status(storage),
        "dual_engine_health": runtime_health,
        "engine_a_lifecycle": {
            "lifecycle_state": ea_lifecycle_state,
            "operating_mode": op_mode.value,
            "checkpoint_availability": ea_cp_meta,
            "passive_recovery": ea_cp.get("passive_recovery") if ea_cp_meta["available"] else None,
            "clock_maintenance": ea_cp.get("clock_maintenance") if ea_cp_meta["available"] else None,
            "recent_incidents": incident_log.tail(15),
        },
        "engine_b_runtime": {
            "workload_state": (
                "CHECKPOINT_UNAVAILABLE"
                if eb_cp_meta["degraded"]
                else (eb_cp.get("workload_state") or eb_control.get("workload_state", "IDLE"))
            ),
            "research_phase": eb_control.get("research_phase", "EVIDENCE_COLLECTION"),
            "pause_category": eb_cp.get("pause_category") or eb_control.get("pause_category", "none"),
            "checkpoint_availability": eb_cp_meta,
            "paused": bool(eb_control.get("paused", False)),
            "pause_reason": eb_control.get("pause_reason"),
            "active_task_id": eb_control.get("active_task_id"),
            "last_completed_task_id": eb_control.get("last_completed_task_id"),
            "isolation_audit": isolation_audit,
            "provider_governance": V194_PROVIDER_GOVERNANCE_CEILINGS,
            "rejected_memory_admissions_count": len(rejected_admissions),
            "recent_rejected_memory_admissions": rejected_admissions[-10:],
            "inter_engine_pipeline": pipeline_stats,
            "curriculum_summary": {
                "holdout_cutoff_utc": curriculum_summary["holdout_cutoff_utc"],
                "supported_windows": curriculum_summary["supported_windows"],
                "eligible_archive_count": curriculum_summary["eligible_archive_count"],
            },
        },
        "storage_reliability": storage_reliability,
        "resource_guard": resource_health,
        "cost_calibration": cost_calibration,
        "v195_demo_policy": {
            "policy": v195_policy.model_dump(),
            "entries_today_utc": v195_session_state.entries_today(now_dt),
            "cooldown_remaining_seconds": v195_session_state.cooldown_remaining_seconds(
                now_dt, v195_policy.post_stop_out_cooldown_seconds
            ),
            "recent_decisions": (v195_session_state.load().get("recent_decisions") or [])[-10:],
        },
        "release_acceptance_matrix": release_acceptance_matrix,
        "rc3_research_intelligence": rc3_research_intelligence,
        "rc4_live_ai_activation": rc4_live_ai_activation,
        "phase18_readiness": readiness,
        "v21_trader_workspace": {
            "primary_instrument": "XAUUSD",
            "experiment_7_removed_from_active_roadmap": True,
            "historical_eurusd_archives_preserved": True,
            "plain_status": {
                "operating_mode": translate_status(op_mode.value),
                "system_badge": translate_status(badge.value),
                "strategy_eligibility": translate_status(strategy_eligibility["eligibility_status"]),
                "active_warnings": active_warnings,
            },
            "controls": v21_controls,
            "account_management": acct_mgmt,
            "experiment_roadmap": v21_experiment_roadmap,
            "genesis_iii_reconciliation": genesis_iii_reconciliation,
        },
    }
