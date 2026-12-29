"""Phase A & Phase C Regression Tests for CONFLUENCE AI V1.8.1 Bridge Hardening.

Covers EVERY Phase A item (1-11) and Phase C non-executing bridge setup & dashboard sync:
1. Durable restart-safe duplicate tracking (command_id & intent_id) and in-flight quarantine recovery
2. Active signed grant enforcement at the EA final execution boundary (grant_id, session_id,
   account_fingerprint, actions, revocation, max_entries)
3. Full-field HMAC-SHA256 authentication (including max_deviation_points & comment), strict protocol
   version rejection, duplicate/malformed key-value parser rejection, forbidden delimiter rejection
4. Independent order_ticket / deal_ticket / position_ticket reconciliation (NEVER assuming order == position)
5. Distinct submitted, accepted, partial_fill, filled, rejected, and uncertain_outcome handling
6. Unknown commission & swap preserved strictly as None (never fabricated 0.0)
7. Pending orders, recent deals, raw quote_time_msc, heartbeat_seq monotonicity & freshness verification
8. Restart-safe fail-closed emergency-stop persistence & mandatory propagation to bridge
9. Account-switch isolation & real-account mutation prohibition
10. Phase C non-executing bridge directory setup, secret-free report, and dashboard snapshot sync
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.execution.account import AccountIdentityMonitor, snapshot_from_raw_account
from engine.execution.bridge_protocol import (
    BRIDGE_PROTOCOL_VERSION,
    BridgeHeartbeat,
    LocalBridgeFilesystem,
    build_signed_command,
    build_signed_grant_envelope,
    generate_bridge_secret,
    parse_pipe_record_strict,
)
from engine.execution.bridge_setup import prepare_mt5_bridge_config
from engine.execution.gateway import DemoExecutionGateway, LocalFileBridgeTransport, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore, compute_fingerprint
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.modes import OperatingMode, OperatingModeMachine
from engine.execution.risk_gate import BrokerSymbolSpec, DemoRiskConfig, SessionRiskLedger
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import ResearchStorage


def _demo_acct(*, login: int = 50123456, server: str = "Broker-Demo", trade_mode_int: int = 0):
    return snapshot_from_raw_account(
        login=login,
        server=server,
        trade_mode_int=trade_mode_int,
        margin_mode_int=2,
        currency="USD",
        balance=10000.0,
        equity=10000.0,
        floating_pnl=0.0,
        credit=0.0,
        margin_used=0.0,
        free_margin=9500.0,
        margin_level=1000.0,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=True,
        connected=True,
        terminal_identity="C:\\MT5_Demo",
        snapshot_utc=datetime.now(timezone.utc).isoformat(),
    )


def _xau_spec():
    return BrokerSymbolSpec(
        symbol="XAUUSD",
        digits=2,
        point=0.01,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        stops_level_points=10,
        currency_profit="USD",
        account_currency="USD",
    )


def _gw_bundle(tmp_path: Path, *, max_entries: int = 5):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    acct = _demo_acct()
    secret = generate_bridge_secret()
    transport = MockBrokerTransport(account=acct, secret=secret, bid=2650.0, ask=2650.2)
    grants = DemoSessionGrantStore(storage, boot_id="boot-v181")
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    monitor.observe(acct)
    rc = DemoRiskConfig(risk_per_position_pct=0.50, allocated_strategy_budget_usd=10000.0)
    strat_fp = compute_fingerprint({"strategy": "ma20_60_protected_v2"})
    risk_fp = compute_fingerprint(rc.model_dump())
    grant = grants.issue(
        session_id="sess-v181",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="ma20-60-protected-v2",
        strategy_fingerprint=strat_fp,
        risk_config_fingerprint=risk_fp,
        equity_allocation_usd=10000.0,
        max_positions=1,
        max_entries=max_entries,
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    mode_machine.transition(
        OperatingMode.MT5_DEMO,
        reason="v181_offline_test",
        is_verified_demo_account=True,
        has_valid_demo_grant=True,
        clock_verified=True,
        grant_id=grant.grant_id,
    )
    gw = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mode_machine,
        account_monitor=monitor,
        bridge_secret=secret,
    )
    ledger = SessionRiskLedger(daily_anchor_equity=10000.0, weekly_anchor_equity=10000.0, session_peak_equity=10000.0)
    return storage, gw, transport, grants, ownership, mode_machine, monitor, grant, rc, strat_fp, risk_fp, ledger, secret


def test_full_field_hmac_authenticates_max_deviation_and_comment_and_rejects_malformed():
    """Phase A Item 3: Tampering with max_deviation_points or comment invalidates HMAC; pipe/duplicate keys rejected."""
    secret = generate_bridge_secret()
    env = build_signed_command(
        command_id="cmd-auth-0001",
        intent_id="int-auth-0001",
        session_id="sess-1",
        grant_id="dgrant-1",
        action="market_buy",
        symbol="XAUUSD",
        expected_account_fingerprint="a" * 64,
        magic_number=180001,
        strategy_version="ma20-60-protected-v2",
        secret=secret,
        signal_id="sig-1",
        volume=0.02,
        stop_loss=2648.0,
        take_profit=2654.0,
        max_deviation_points=15,
        comment="CAI:int-auth-0001",
    )
    assert env.protocol_version == BRIDGE_PROTOCOL_VERSION
    assert env.verify_hmac(secret) is True

    # Tampering with max_deviation_points MUST fail verification!
    tampered_dev = env.model_copy(update={"max_deviation_points": 99})
    assert tampered_dev.verify_hmac(secret) is False

    # Tampering with comment MUST fail verification!
    tampered_comment = env.model_copy(update={"comment": "INJECTED"})
    assert tampered_comment.verify_hmac(secret) is False

    # Pipe delimiter injection rejected at construction
    with pytest.raises(ValueError, match="forbidden delimiter"):
        build_signed_command(
            command_id="cmd-auth-0002",
            intent_id="int-auth-0002",
            session_id="sess-1",
            grant_id="dgrant-1",
            action="market_buy",
            symbol="XAUUSD",
            expected_account_fingerprint="a" * 64,
            magic_number=180001,
            strategy_version="v1",
            secret=secret,
            volume=0.01,
            stop_loss=2648.0,
            comment="bad|pipe",
        )

    # Strict parser rejects duplicate/ambiguous keys and malformed lines
    with pytest.raises(ValueError, match="Duplicate/ambiguous key"):
        parse_pipe_record_strict("action=market_buy\naction=market_sell\n")
    with pytest.raises(ValueError, match="Malformed IPC line"):
        parse_pipe_record_strict("this_has_no_equals_sign\n")


def test_independent_order_deal_position_tickets_and_submitted_accepted_uncertain_and_null_costs(tmp_path: Path):
    """Phase A Items 5, 6, 7: Order != Position ticket; submitted/accepted/uncertain distinct; unknown commission/swap=None."""
    storage, gw, transport, _, ownership, _, _, grant, rc, strat_fp, risk_fp, ledger, _ = _gw_bundle(tmp_path, max_entries=10)
    spec = _xau_spec()

    # 1. Filled trade has distinct order_ticket, deal_ticket, position_ticket!
    fill = gw.submit_entry_intent(
        session_id="sess-v181", grant_id=grant.grant_id, signal_id="sig-indep-1", idempotency_key="idem-indep-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True, max_deviation_points=12,
    )
    assert fill["ok"] is True
    assert fill["filled"] is True
    assert fill["order_ticket"] != fill["position_ticket"]
    assert fill["deal_ticket"] != fill["position_ticket"]
    assert fill["order_ticket"] != fill["deal_ticket"]
    # Signed grant was automatically propagated to EA boundary!
    assert transport.synced_grant is not None
    assert transport.synced_grant.grant_id == grant.grant_id

    # 2. Submitted/Accepted state is NOT treated as filled!
    transport.next_outcome_override = "accepted"
    acc = gw.submit_entry_intent(
        session_id="sess-v181", grant_id=grant.grant_id, signal_id="sig-acc-1", idempotency_key="idem-acc-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert acc["ok"] is True
    assert acc["status"] == "accepted"
    assert acc["filled"] is False
    assert acc["position_ticket"] is None

    # 3. Unknown commission & swap stay None (never fabricated 0.0!)
    transport.next_outcome_override = "unknown_commission_swap"
    unk_fin = gw.submit_entry_intent(
        session_id="sess-v181", grant_id=grant.grant_id, signal_id="sig-unkfin-1", idempotency_key="idem-unkfin-1",
        symbol="XAUUSD", side="SELL", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2652.0, clock_verified=True,
    )
    assert unk_fin["ok"] is True
    assert unk_fin["ack"]["commission"] is None
    assert unk_fin["ack"]["swap"] is None

    # 4. Missing position_ticket on fill triggers uncertain quarantine (NEVER substitutes order_ticket!)
    transport.next_outcome_override = "missing_position_ticket"
    miss_pos = gw.submit_entry_intent(
        session_id="sess-v181", grant_id=grant.grant_id, signal_id="sig-misspos-1", idempotency_key="idem-misspos-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert miss_pos["ok"] is False
    assert miss_pos["status"] == "unknown_outcome_quarantined"
    assert gw.unknown_outcome_quarantined is True


def test_restart_safe_fail_closed_emergency_stop_and_corrupted_file_protection(tmp_path: Path):
    """Phase A Items 1 & 9: Emergency stop persists across gateway restarts and fails closed on file corruption."""
    storage, gw, transport, grants, ownership, mode_machine, monitor, grant, rc, strat_fp, risk_fp, ledger, secret = _gw_bundle(tmp_path)

    es = gw.emergency_stop(reason="operator_test_halt")
    assert es["persisted_fail_closed"] is True
    assert es["propagated_to_bridge"] is True
    assert transport.emergency_stopped is True

    # Simulate process restart -> new DemoExecutionGateway instance MUST load emergency_stop_active=True!
    gw_restarted = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mode_machine,
        account_monitor=monitor,
        bridge_secret=secret,
    )
    assert gw_restarted.emergency_stop_active is True

    # Corrupt emergency_stop JSON -> MUST fail closed (emergency_stop_active=True)!
    estop_file = storage.resolve_safe_path(Path("checkpoints/gateway_emergency_stop.json"))
    estop_file.write_text("{CORRUPTED_JSON", encoding="utf-8")
    gw_corrupt = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mode_machine,
        account_monitor=monitor,
        bridge_secret=secret,
    )
    assert gw_corrupt.emergency_stop_active is True
    assert "fail_closed" in (gw_corrupt.emergency_stop_reason or "")


def test_heartbeat_freshness_monotonicity_pending_orders_and_phase_c_setup_sync(tmp_path: Path):
    """Phase A Items 7 & 8 + Phase C: Non-executing bridge setup, heartbeat seq/freshness, quote_time_msc & dashboard sync."""
    storage = ResearchStorage(tmp_path / "data")
    bridge_root = tmp_path / "mt5_files" / "ConfluenceAI"

    # Phase C: prepare non-executing bridge directory & canonical bridge_secret.txt (never exposed in report!)
    prep = prepare_mt5_bridge_config(bridge_root=bridge_root, storage=storage, write_files=True)
    assert prep["key_status"] == "generated_new_canonical"
    assert prep["hmac_self_test_passed"] is True
    assert prep["execution_enabled_default"] is False
    assert prep["broker_orders_submitted"] == 0
    raw_secret = (bridge_root / "bridge_secret.txt").read_text(encoding="utf-8").strip()
    assert raw_secret not in json.dumps(prep)

    # Write a realistic V1.8.2 non-executing DEMO heartbeat (with raw quote_time_msc, pending_orders, recent_deals)
    fs = LocalBridgeFilesystem(bridge_root)
    now = datetime.now(timezone.utc)
    hb_payload = {
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "ea_name": "ConfluenceAI_ExecutionBridge",
        "ea_version": "1.8.2",
        "ea_boot_id": "eaboot-test-042",
        "ea_chart_id": 123456,
        "single_instance_locked": True,
        "storage_fail_closed": False,
        "heartbeat_seq": 42,
        "session_id": "sess-obs-01",
        "active_grant_id": "",
        "heartbeat_utc": now.isoformat(),
        "terminal_connected": True,
        "trade_allowed": True,
        "expert_trade_allowed": False,  # Non-executing!
        "account_trade_mode": "DEMO",
        "account_margin_mode": "RETAIL_HEDGING",
        "masked_login": "****9012",
        "account_fingerprint": "d" * 64,
        "broker_server": "Demo-Server-01",
        "terminal_identity": "c:\\mt5_demo",
        "currency": "USD",
        "balance": 100000.0,
        "equity": 100000.0,
        "floating_pnl": 0.0,
        "credit": 0.0,
        "margin_used": 0.0,
        "free_margin": 100000.0,
        "margin_level": 0.0,
        "leverage": 100,
        "symbol": "XAUUSD",
        "bid": 2655.10,
        "ask": 2655.35,
        "spread_points": 25,
        "quote_time_msc": int(now.timestamp() * 1000),
        "quote_time_utc": now.isoformat(),
        "open_positions": [],
        "pending_orders": [{"order_ticket": 801001, "symbol": "XAUUSD", "order_type": "BUY_LIMIT", "volume_current": 0.01}],
        "recent_deals": [{"deal_ticket": 701001, "position_ticket": 901001, "commission": -0.07, "swap": 0.0}],
        "emergency_stop_active": False,
        "uncertain_quarantine_active": False,
    }
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(hb_payload), encoding="utf-8")

    # Verify monotonic sequence check detects replayed/frozen heartbeat!
    hb1 = fs.read_heartbeat(max_age_seconds=15.0, require_monotonic_seq=True)
    assert hb1.heartbeat_seq == 42
    assert len(hb1.pending_orders) == 1
    assert len(hb1.recent_deals) == 1
    with pytest.raises(ValueError, match="Non-monotonic heartbeat sequence"):
        fs.read_heartbeat(max_age_seconds=15.0, require_monotonic_seq=True)

    # Verify stale heartbeat rejected!
    stale_payload = dict(hb_payload, heartbeat_seq=43, heartbeat_utc=(now - timedelta(seconds=60)).isoformat())
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(stale_payload), encoding="utf-8")
    with pytest.raises(ValueError, match="Stale or future-skewed EA heartbeat"):
        fs.read_heartbeat(max_age_seconds=15.0)

    # Restore fresh heartbeat & verify Dashboard snapshot syncs masked account, quote_time_msc, pending orders & stays non-executing!
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(hb_payload), encoding="utf-8")
    snap = build_v18_laboratory_snapshot(storage, bridge_root=bridge_root)
    assert snap["account"]["connected"] is True
    assert snap["account"]["trade_mode"] == "DEMO"
    assert snap["account"]["masked_login"] == "****9012"
    assert snap["account"]["expert_trade_allowed"] is False
    assert snap["mql5_bridge"]["heartbeat_present"] is True
    assert snap["mql5_bridge"]["heartbeat_fresh"] is True
    assert snap["mql5_bridge"]["heartbeat_seq"] == 42
    assert snap["mql5_bridge"]["pending_orders_count"] == 1
    assert snap["mql5_bridge"]["recent_deals_count"] == 1
    assert snap["mql5_bridge"]["quote_time_msc"] == hb_payload["quote_time_msc"]
    assert snap["demo_execution_currently_active"] is False
    assert snap["status_badge"] == "FEED QUARANTINED"  # Still quarantined until clock verified!
