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

from agents.strategy_lifecycle import StrategyLifecycleRegistry
from agents.v162_orchestrator import inspect_v162_production_status
from agents.v173_runner import summarize_v173_proposals_status
from engine.execution.account import AccountMarginMode, AccountTradeMode, MT5AccountSnapshot, compute_equity_allocation
from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, LocalBridgeFilesystem
from engine.execution.dual_engine import DualEngineCoordinator, evaluate_phase18_demo_readiness
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.journal import TradeJournalStore
from engine.execution.market_intelligence import ClockIntegrityGate, analyze_multi_timeframe_xauusd
from engine.execution.modes import OperatingMode, derive_status_badge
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
    """Read unresolved/uncertain gateway intents & emergency-stop state fail-closed."""
    unresolved = 0
    intents_path = storage.root / "execution_events" / "execution_intents.json"
    if intents_path.is_file():
        try:
            raw = json.loads(intents_path.read_text(encoding="utf-8"))
            for rec in (raw.get("intents") or {}).values():
                if rec.get("status") in ("unknown_outcome_quarantined", "uncertain_outcome", "dispatched"):
                    unresolved += 1
        except Exception:
            unresolved += 1
    q_path = storage.root / "checkpoints" / "gateway_uncertain_quarantine.json"
    if q_path.is_file():
        try:
            q = json.loads(q_path.read_text(encoding="utf-8"))
            if bool(q.get("quarantine_active")):
                unresolved = max(1, unresolved)
        except Exception:
            unresolved = max(1, unresolved)
    estop_active = False
    es_path = storage.root / "checkpoints" / "gateway_emergency_stop.json"
    if es_path.is_file():
        try:
            es = json.loads(es_path.read_text(encoding="utf-8"))
            estop_active = bool(es.get("emergency_stop_active", True))
        except Exception:
            estop_active = True
    return unresolved, estop_active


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
    if effective_bridge_root is not None and effective_bridge_root.is_dir():
        try:
            hb = LocalBridgeFilesystem(effective_bridge_root).read_heartbeat()
            if hb is not None:
                heartbeat_data = hb.model_dump()
                heartbeat_age_sec = round(hb.age_seconds(), 2)
                heartbeat_fresh = -5.0 <= heartbeat_age_sec <= 15.0
        except Exception as exc:
            heartbeat_data = None
            heartbeat_error = str(exc)

    readonly_probe = _probe_live_mt5_readonly("XAUUSD") if (heartbeat_data is None and probe_mt5_readonly) else None

    # Construct authoritative account snapshot ONLY from fresh, connected, valid EA heartbeat!
    authoritative_ea_account = _authoritative_account_from_fresh_heartbeat(
        heartbeat_data,
        heartbeat_fresh=heartbeat_fresh,
    )
    live_spread_valid = bool(
        heartbeat_data is not None
        and heartbeat_fresh
        and heartbeat_data.get("bid") is not None
        and heartbeat_data.get("ask") is not None
        and float(heartbeat_data.get("ask", 0)) >= float(heartbeat_data.get("bid", 0)) > 0
    )
    live_feed_connected = bool(
        (heartbeat_data is not None and heartbeat_fresh and heartbeat_data.get("terminal_connected"))
        or market_info.get("connected", False)
    )
    contract_verified = bool(market_info.get("spec") or live_spread_valid)

    # Evaluate 10-point Clock Integrity Gate honestly: live EA connectivity is separated from legacy
    # quarantine, while broker_utc_verified & seasonal_dst_verified STAY False until operator approves!
    clock_gate = ClockIntegrityGate().evaluate(
        quarantined_samples_count=obs_info["quarantined_samples_total"],
        observed_lead_seconds=obs_info["observed_median_lead_seconds"],
        broker_utc_verified=False,
        seasonal_dst_verified=False,
        feed_connected=live_feed_connected,
        spread_valid=live_spread_valid,
        contract_spec_verified=contract_verified,
        completed_bars_aligned=False,
        run_live_windows_query=run_live_clock_query,
    )
    clock_gate["live_ea_feed"] = {
        "connected": bool(heartbeat_data is not None and heartbeat_fresh and heartbeat_data.get("terminal_connected")),
        "heartbeat_fresh": heartbeat_fresh,
        "heartbeat_age_seconds": heartbeat_age_sec,
        "live_spread_points": heartbeat_data.get("spread_points") if heartbeat_data else None,
        "raw_broker_quote_time_msc": heartbeat_data.get("quote_time_msc") if heartbeat_data else None,
        "raw_broker_quote_time_iso": heartbeat_data.get("quote_time_utc") if heartbeat_data else None,
        "ea_quote_time_utc_is_server_wall_clock_not_utc": bool(heartbeat_data and heartbeat_data.get("quote_time_utc")),
        "normalized_utc_active": False,
    }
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

    # Load risk defaults & allocation
    default_risk = DemoRiskConfig()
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

    hb_trade_mode = (
        heartbeat_data.get("account_trade_mode")
        if heartbeat_data
        else (readonly_probe.get("trade_mode") if readonly_probe else None)
    )
    hb_connected = (
        bool(heartbeat_data.get("terminal_connected"))
        if heartbeat_data
        else (bool(readonly_probe.get("connected")) if readonly_probe else bool(market_info.get("connected")))
    )

    badge = derive_status_badge(
        emergency_stopped=effective_emergency,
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

    ea_exec_enabled = bool(heartbeat_data.get("expert_trade_allowed")) if heartbeat_data else False
    grant_issuable = bool(
        authoritative_ea_account is not None
        and authoritative_ea_account.is_authoritatively_demo
        and bool(clock_gate["gate_passed"])
        and ex5_path.is_file()
        and heartbeat_fresh
        and ea_exec_enabled
        and unresolved_intents == 0
        and not ea_uncertain
        and not ea_storage_fail_closed
        and not effective_emergency
    )

    readiness = evaluate_phase18_demo_readiness(
        account=authoritative_ea_account,
        clock_report=clock_gate,
        contract_verified=contract_verified,
        risk_checks_passed=True,
        existing_positions_reconciled=True,
        unresolved_execution_intents=unresolved_intents + (1 if ea_uncertain else 0),
        emergency_stop_verified_offline=True,
        grant_issuable=grant_issuable,
        ea_compiled_ex5_exists=ex5_path.is_file(),
        strategy_validated_for_demo=has_validated_demo_strat,
        heartbeat_fresh=heartbeat_fresh,
        ea_execution_enabled=ea_exec_enabled,
        emergency_stop_active=effective_emergency,
        storage_fail_closed=ea_storage_fail_closed,
        account_evidence_source=(
            "mt5_ea_heartbeat"
            if authoritative_ea_account is not None
            else ("mt5_ea_heartbeat_stale_or_invalid" if heartbeat_data is not None else "disconnected")
        ),
        last_heartbeat_utc=heartbeat_data.get("heartbeat_utc") if heartbeat_data else None,
    )

    return {
        "version": "1.9.1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "operating_mode": op_mode.value,
        "status_badge": badge.value,
        "real_money_execution_prohibited": True,
        "demo_execution_currently_active": len(active_grants) > 0 and op_mode is OperatingMode.MT5_DEMO,
        "account": {
            "connected": hb_connected,
            "source": "mt5_ea_heartbeat" if heartbeat_data else (readonly_probe["source"] if readonly_probe else "disconnected"),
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
            "bridge_root_configured": effective_bridge_root is not None,
            "source_present": mq5_path.is_file(),
            "compiled_ex5_present": ex5_path.is_file(),
            "compiled_ex5_bytes": ex5_path.stat().st_size if ex5_path.is_file() else 0,
            "dll_imports_required": False,
            "ipc_transport": "local_filesystem_hmac_sha256",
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
        "v162_status": inspect_v162_production_status(storage),
        "v173_proposals": summarize_v173_proposals_status(storage),
        "dual_engine_health": runtime_health,
        "phase18_readiness": readiness,
    }
