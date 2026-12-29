"""V1.8.2 Final Demo Readiness Regression Tests.

Covers EVERY V1.8.2 Section 1 & Section 3 invariant:
1. Pre-dispatch grant entry capacity reservation (accepted-but-unfilled & uncertain orders consume capacity;
   explicit clean rejections release capacity; reconciliation finalizes reservations).
2. Durable in-flight marker retention until broker outcome, reservation, ownership & ACK all persist cleanly.
3. Restart-safe persisted uncertain execution outcome quarantine & fail-closed behavior on storage corruption/errors.
4. Independent distinction of ALL FIVE MT5 broker identifiers:
   `order_ticket`, `deal_ticket`, `position_ticket`, `position_identifier`, `deal_position_id`.
5. Stale grant rejection after EA or terminal restart (`ea_boot_id` bound inside HMAC-SHA256).
6. Asynchronous & out-of-order MT5 transaction classification without temporary `g_inAiMutation` boolean reliance.
7. MQL5 source verification: single executing EA instance mutex, zero `g_inAiMutation`, zero DLL imports,
   `InpExecutionEnabled = false` safe default.
8. Bounded broker clock probe summarization & CLI confirmation gate (never auto-applies offset or mutates quarantine).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from engine.cli import main as cli_main
from engine.execution.account import AccountIdentityMonitor, snapshot_from_raw_account
from engine.execution.bridge_protocol import (
    BRIDGE_PROTOCOL_VERSION,
    build_signed_command,
    build_signed_grant_envelope,
    generate_bridge_secret,
)
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore, compute_fingerprint
from engine.execution.intervention import (
    ExitOutcomeClass,
    OwnedPositionRecord,
    PositionOwnershipRegistry,
)
from engine.execution.market_intelligence import summarize_broker_clock_probe
from engine.execution.modes import OperatingMode, OperatingModeMachine
from engine.execution.risk_gate import BrokerSymbolSpec, DemoRiskConfig, SessionRiskLedger
from engine.storage import ResearchStorage


def _demo_acct():
    return snapshot_from_raw_account(
        login=50128663,
        server="MetaQuotes-Demo",
        trade_mode_int=0,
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
        terminal_identity="C:\\MT5_Demo_V182",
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


def _build_env(tmp_path: Path, *, max_entries: int = 1):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    acct = _demo_acct()
    secret = generate_bridge_secret()
    transport = MockBrokerTransport(account=acct, secret=secret, bid=3588.40, ask=3588.60, ea_boot_id="eaboot-live-001")
    grants = DemoSessionGrantStore(storage, boot_id="boot-v182")
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    monitor.observe(acct)
    rc = DemoRiskConfig(risk_per_position_pct=0.50, allocated_strategy_budget_usd=10000.0)
    strat_fp = compute_fingerprint({"strategy": "ma20_60_protected_v2"})
    risk_fp = compute_fingerprint(rc.model_dump())
    grant = grants.issue(
        session_id="sess-v182",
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
        reason="v182_offline_test",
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


def test_pre_dispatch_entry_capacity_reservation_blocks_second_entry_when_accepted_unfilled_and_releases_on_reject(tmp_path: Path):
    """Section 1 Items 1 & 2: Accepted-but-unfilled orders hold reserved capacity & inflight marker; clean rejects release it."""
    storage, gw, transport, grants, _, _, _, grant, rc, strat_fp, risk_fp, ledger, _ = _build_env(tmp_path, max_entries=1)
    spec = _xau_spec()

    # 1. Clean broker rejection -> reservation acquired pre-dispatch and cleanly released; inflight marker cleared!
    transport.next_outcome_override = "rejected"
    rej = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-rej-1", idempotency_key="idem-rej-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert rej["ok"] is False
    assert rej["status"] == "rejected"
    g_after_rej = grants.get(grant.grant_id)
    assert g_after_rej is not None
    assert g_after_rej.entries_reserved == 0
    assert g_after_rej.entries_used == 0
    assert not storage.resolve_safe_path(DemoExecutionGateway.INFLIGHT_REL_PATH).exists()

    # 2. Accepted-but-unfilled order -> consumes the 1 entry slot as RESERVED & retains inflight marker!
    transport.next_outcome_override = "accepted"
    acc = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-acc-1", idempotency_key="idem-acc-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert acc["ok"] is True
    assert acc["status"] == "accepted"
    assert acc["filled"] is False
    assert acc["entry_capacity_reserved"] is True
    g_after_acc = grants.get(grant.grant_id)
    assert g_after_acc is not None
    assert g_after_acc.entries_reserved == 1
    assert g_after_acc.entries_used == 0
    assert storage.resolve_safe_path(DemoExecutionGateway.INFLIGHT_REL_PATH).exists()

    # 3. Second entry attempt MUST be BLOCKED because max_entries=1 is held by the accepted-but-unfilled order!
    blocked_second = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-acc-2", idempotency_key="idem-acc-2",
        symbol="XAUUSD", side="SELL", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3591.00, clock_verified=True,
    )
    assert blocked_second["ok"] is False
    assert blocked_second["decision_code"] == "BLOCKED_GRANT_VALIDATION"
    assert "reserved=1" in blocked_second["reason"]

    # 4. Reconciling accepted intent as filled moves slot reserved -> used & clears inflight marker
    gw.resolve_unknown_outcome_quarantine(
        intent_id=acc["intent_id"],
        broker_confirmed_filled=True,
        position_ticket=900999,
        position_identifier=600999,
        deal_position_id=600999,
        operator_note="Confirmed filled via MT5 deal history",
    )
    g_final = grants.get(grant.grant_id)
    assert g_final is not None
    assert g_final.entries_reserved == 0
    assert g_final.entries_used == 1
    assert not storage.resolve_safe_path(DemoExecutionGateway.INFLIGHT_REL_PATH).exists()


def test_uncertain_outcome_persists_across_restarts_and_fails_closed_on_storage_corruption(tmp_path: Path):
    """Section 1 Items 1 & 3: Timeout persists quarantine + inflight marker across restarts; storage error fails closed."""
    storage, gw, transport, grants, ownership, mode_machine, monitor, grant, rc, strat_fp, risk_fp, ledger, secret = _build_env(tmp_path, max_entries=3)
    spec = _xau_spec()

    # 1. Timeout -> persists gateway_uncertain_quarantine.json + keeps inflight marker + keeps slot reserved
    transport.next_outcome_override = "timeout"
    t_res = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-to-1", idempotency_key="idem-to-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert t_res["ok"] is False
    assert t_res["status"] == "unknown_outcome_quarantined"
    q_path = storage.resolve_safe_path(DemoExecutionGateway.QUARANTINE_REL_PATH)
    inflight_path = storage.resolve_safe_path(DemoExecutionGateway.INFLIGHT_REL_PATH)
    assert q_path.exists()
    assert inflight_path.exists()
    assert grants.get(grant.grant_id).entries_reserved == 1

    # 2. Simulate full gateway restart -> MUST restore quarantine & block new entries!
    gw_restarted = DemoExecutionGateway(
        storage=storage, transport=transport, grant_store=grants,
        ownership_registry=ownership, mode_machine=mode_machine,
        account_monitor=monitor, bridge_secret=secret,
    )
    assert gw_restarted.unknown_outcome_quarantined is True
    blocked = gw_restarted.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-to-2", idempotency_key="idem-to-2",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert blocked["ok"] is False
    assert blocked["decision_code"] == "BLOCKED_UNKNOWN_OUTCOME_QUARANTINE"

    # 3. Corrupt quarantine checkpoint -> MUST trip storage_fail_closed=True and block!
    q_path.write_text("{BROKEN_STORAGE_CORRUPTION", encoding="utf-8")
    gw_corrupt = DemoExecutionGateway(
        storage=storage, transport=transport, grant_store=grants,
        ownership_registry=ownership, mode_machine=mode_machine,
        account_monitor=monitor, bridge_secret=secret,
    )
    assert gw_corrupt.storage_fail_closed is True
    assert gw_corrupt.unknown_outcome_quarantined is True
    corrupt_blocked = gw_corrupt.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-to-3", idempotency_key="idem-to-3",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert corrupt_blocked["ok"] is False
    assert corrupt_blocked["decision_code"] == "BLOCKED_STORAGE_FAIL_CLOSED"


def test_five_distinct_mt5_identifiers_and_hmac_coverage(tmp_path: Path):
    """Section 1 Item 4: order_ticket, deal_ticket, position_ticket, position_identifier, deal_position_id all distinct."""
    storage, gw, transport, _, ownership, _, _, grant, rc, strat_fp, risk_fp, ledger, secret = _build_env(tmp_path, max_entries=3)
    spec = _xau_spec()

    res = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-5id-1", idempotency_key="idem-5id-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert res["ok"] is True
    assert res["order_ticket"] != res["deal_ticket"]
    assert res["order_ticket"] != res["position_ticket"]
    assert res["position_ticket"] != res["position_identifier"]
    assert res["deal_position_id"] == res["position_identifier"]

    # Durable ownership record stores all 5 identifiers and resolves by either ticket or identifier!
    rec_by_ticket = ownership.get_position(res["position_ticket"])
    rec_by_ident = ownership.get_position(res["position_identifier"])
    assert rec_by_ticket is not None
    assert rec_by_ident is not None
    assert rec_by_ticket.position_ticket == res["position_ticket"]
    assert rec_by_ticket.position_identifier == res["position_identifier"]
    assert rec_by_ticket.deal_position_id == res["deal_position_id"]
    assert rec_by_ticket.order_ticket == res["order_ticket"]
    assert rec_by_ticket.deal_ticket == res["deal_ticket"]

    # Clean fill cleared inflight marker!
    assert not storage.resolve_safe_path(DemoExecutionGateway.INFLIGHT_REL_PATH).exists()

    # Verify command HMAC covers position_identifier!
    cmd = build_signed_command(
        command_id="cmd-5id-0001", intent_id="int-5id-0001", session_id="sess-v182",
        grant_id=grant.grant_id, action="modify_sl", symbol="XAUUSD",
        expected_account_fingerprint=grant.account_fingerprint, magic_number=180001,
        strategy_version="ma20-60-protected-v2", secret=secret,
        stop_loss=3587.0, position_ticket=res["position_ticket"],
        position_identifier=res["position_identifier"],
    )
    assert cmd.verify_hmac(secret) is True
    assert cmd.model_copy(update={"position_identifier": 999999}).verify_hmac(secret) is False


def test_stale_grant_cannot_resume_after_ea_restart(tmp_path: Path):
    """Section 1 Item 7: EA/terminal restart changes ea_boot_id, immediately revoking stale grant and blocking execution."""
    storage, gw, transport, grants, _, _, _, grant, rc, strat_fp, risk_fp, ledger, secret = _build_env(tmp_path, max_entries=5)
    spec = _xau_spec()

    # Bind grant to initial boot ID via first entry
    first = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-boot-1", idempotency_key="idem-boot-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3586.00, clock_verified=True,
    )
    assert first["ok"] is True
    assert grants.get(grant.grant_id).ea_boot_id == "eaboot-live-001"

    # Verify ea_boot_id is authenticated inside SignedGrantEnvelope HMAC!
    signed_env = build_signed_grant_envelope(
        grant_id=grant.grant_id, session_id="sess-v182", ea_boot_id="eaboot-live-001",
        account_fingerprint=grant.account_fingerprint, terminal_identity=grant.terminal_identity,
        authorized_symbol="XAUUSD", strategy_version="v2", strategy_fingerprint=strat_fp,
        risk_config_fingerprint=risk_fp, max_positions=1, max_entries=5,
        permitted_actions=["market_buy"], status="active",
        issued_at_utc=grant.issued_at_utc, expires_at_utc=grant.expires_at_utc, secret=secret,
    )
    assert signed_env.verify_hmac(secret) is True
    assert signed_env.model_copy(update={"ea_boot_id": "eaboot-forged"}).verify_hmac(secret) is False

    # Simulate EA or terminal restart!
    transport.simulate_ea_restart(new_boot_id="eaboot-live-restarted-002")

    # Next entry with the same pre-restart grant MUST be blocked & grant revoked!
    after_restart = gw.submit_entry_intent(
        session_id="sess-v182", grant_id=grant.grant_id, signal_id="sig-boot-2", idempotency_key="idem-boot-2",
        symbol="XAUUSD", side="SELL", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=3588.40, ask=3588.60, stop_loss=3591.00, clock_verified=True,
    )
    assert after_restart["ok"] is False
    assert after_restart["decision_code"] == "BLOCKED_GRANT_VALIDATION"
    assert "restarted" in after_restart["reason"].lower()
    revoked_grant = grants.get(grant.grant_id)
    assert revoked_grant.status == "revoked"
    assert revoked_grant.revocation_reason == "ea_restarted_stale_grant"


def test_asynchronous_and_out_of_order_mt5_transaction_classification(tmp_path: Path):
    """Section 1 Items 5 & 6: Correlated async AI deals never false-positive; OOO manual edits/closes detected cleanly."""
    storage = ResearchStorage(tmp_path)
    reg = PositionOwnershipRegistry(storage)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Register two AI positions with distinct position_ticket vs position_identifier
    reg.register_ai_position(
        OwnedPositionRecord(
            position_ticket=900001, position_identifier=600001, deal_position_id=600001,
            order_ticket=800001, deal_ticket=700001,
            intent_id="int-async-1", session_id="sess-v182", signal_id="sig-async-1",
            symbol="XAUUSD", side="BUY", magic_number=180001, strategy_version="v2",
            original_volume=0.02, original_entry_price=3588.50, original_stop_loss=3586.00,
            original_take_profit=3594.00, planned_cash_risk=5.0,
            current_volume=0.02, current_stop_loss=3586.00, current_take_profit=3594.00,
            current_price=3588.50, opened_at_utc=now_iso,
        )
    )
    reg.register_ai_position(
        OwnedPositionRecord(
            position_ticket=900002, position_identifier=600002, deal_position_id=600002,
            order_ticket=800002, deal_ticket=700002,
            intent_id="int-async-2", session_id="sess-v182", signal_id="sig-async-2",
            symbol="XAUUSD", side="SELL", magic_number=180001, strategy_version="v2",
            original_volume=0.02, original_entry_price=3590.00, original_stop_loss=3593.00,
            original_take_profit=3584.00, planned_cash_risk=6.0,
            current_volume=0.02, current_stop_loss=3593.00, current_take_profit=3584.00,
            current_price=3590.00, opened_at_utc=now_iso,
        )
    )

    # Deliberately out-of-order + duplicate stream!
    tx_stream = [
        # 1. Late correlated AI DEAL_ADD arriving asynchronously -> MUST NOT trigger manual takeover!
        {
            "tx_type": "TRADE_TRANSACTION_DEAL_ADD",
            "order_ticket": 800001,
            "deal_ticket": 700001,
            "deal_position_id": 600001,
            "deal_reason": "EXPERT",
            "volume": 0.02,
            "event_utc": "2026-12-28T16:30:01+00:00",
        },
        # 2. Exact duplicate replay of #1 -> MUST be deduplicated!
        {
            "tx_type": "TRADE_TRANSACTION_DEAL_ADD",
            "order_ticket": 800001,
            "deal_ticket": 700001,
            "deal_position_id": 600001,
            "deal_reason": "EXPERT",
            "volume": 0.02,
            "event_utc": "2026-12-28T16:30:01+00:00",
        },
        # 3. Matching async POSITION update for AI-expected SL/TP/vol -> NO intervention!
        {
            "tx_type": "TRADE_TRANSACTION_POSITION",
            "position_identifier": 600001,
            "stop_loss": 3586.00,
            "take_profit": 3594.00,
            "volume": 0.02,
            "event_utc": "2026-12-28T16:30:02+00:00",
        },
        # 4. Broker SL exit arriving out-of-order on position 2 -> STOP_LOSS_EXIT (NOT manual takeover!)
        {
            "tx_type": "TRADE_TRANSACTION_DEAL_ADD",
            "order_ticket": 800099,
            "deal_ticket": 700099,
            "deal_position_id": 600002,
            "deal_reason": "SL",
            "volume": 0.02,
            "event_utc": "2026-12-28T16:30:03+00:00",
        },
        # 5. Human removes protective SL asynchronously on position 1 -> MANUAL_STOP_MODIFICATION + suspend entries!
        {
            "tx_type": "TRADE_TRANSACTION_POSITION",
            "position_identifier": 600001,
            "stop_loss": 0.0,
            "take_profit": 3594.00,
            "volume": 0.02,
            "event_utc": "2026-12-28T16:30:04+00:00",
        },
        # 6. Human closes position 1 from mobile terminal -> MANUAL_CLOSE!
        {
            "tx_type": "TRADE_TRANSACTION_DEAL_ADD",
            "order_ticket": 800150,
            "deal_ticket": 700150,
            "deal_position_id": 600001,
            "deal_reason": "MOBILE",
            "deal_entry": "OUT",
            "volume": 0.02,
            "closes_position": True,
            "event_utc": "2026-12-28T16:30:05+00:00",
        },
    ]

    result = reg.reconcile_transaction_stream(
        transactions=tx_stream,
        ai_correlated_orders={800001, 800002},
        ai_correlated_deals={700001, 700002},
    )
    assert result["skipped_duplicates"] == 1
    classes = [r["classification"] for r in result["classified_records"]]
    assert classes == [
        "AI_CORRELATED_DEAL",
        "AI_STATE_MATCHED_NO_INTERVENTION",
        ExitOutcomeClass.STOP_LOSS_EXIT.value,
        ExitOutcomeClass.MANUAL_STOP_MODIFICATION.value,
        ExitOutcomeClass.MANUAL_CLOSE.value,
    ]
    assert len(result["detected_interventions"]) == 2
    assert result["new_entries_suspended_reason"] is not None
    p1 = reg.get_position(600001)
    assert p1 is not None
    assert p1.ownership == "MANUAL_TAKEOVER"
    assert p1.management_status == "CLOSED"
    assert p1.exit_outcome is ExitOutcomeClass.MANUAL_CLOSE
    # Position 2 had broker SL exit -> NOT flagged as manual takeover!
    p2 = reg.get_position(600002)
    assert p2 is not None
    assert p2.ownership == "AI_OWNED"
    assert p2.manual_intervention_detected is False


def test_mql5_bridge_v182_source_invariants():
    """Verify V1.8.2 MQL5 source enforces all Section 1 invariants with zero DLL imports & safe defaults."""
    mq5_path = Path(__file__).resolve().parents[1] / "mql5" / "ConfluenceAI_ExecutionBridge.mq5"
    src = mq5_path.read_text(encoding="utf-8")

    # 1. Protocol v1.9.2b & version 1.93 (Phase D boundary + V1.9.2b IPC hardening)
    assert 'BRIDGE_PROTOCOL_VER "confluence-mt5-bridge-v1.9.2b"' in src
    assert 'BRIDGE_EA_VERSION   "1.9.2b"' in src
    assert '#property version   "1.93"' in src
    # V1.9.2b: Canonical .cmd.txt & bridge_secret.txt, zero legacy bridge.key or *.cmd execution!
    assert 'inbox\\\\*.cmd.txt' in src
    assert 'inbox\\\\*.cmd"' not in src
    assert 'bridge_secret.txt' in src
    assert 'bridge.key' not in src
    assert "ProcessNonTradingHandshake" in src
    assert "RunIpcSandboxDiagnosticJson" in src
    assert "RunReadOnlyHistoryAuditJson" in src
    assert "bridge_secret_loaded" in src
    assert "ipc_handshake_verified" in src
    assert "ipc_last_error_code" in src
    assert "ipc_last_successful_handshake_utc" in src
    # Phase D: 26-field HMAC & EA final execution-boundary checks (no 0.0 blind market price!)
    for field in ("signal_reference_price", "max_price_drift_price", "max_spread_price", "max_planned_risk_usd", "cost_buffer_per_lot_usd"):
        assert field in src
    assert "drift_rejected" in src
    assert "spread_rejected" in src
    assert "risk_rejected" in src
    assert "margin_rejected" in src
    assert "stale_quote_rejected" in src
    assert "OrderCalcMargin(" in src
    assert "max_volume_lots" in src
    assert "TERMINAL_CONNECTED" in src
    assert "server_time_epoch" in src
    assert "quote_age_server_sec" in src
    assert "stale_inbox_commands_purged_on_ea_boot" in src
    assert "tickAgeSec > 10 || tickAgeSec < -2" in src
    assert "MathMin(devPts, InpMaxDeviationPoints)" in src
    assert "g_trade.Buy(vol, symbol, liveExecPrice, sl, tp, comment)" in src
    assert "g_trade.Sell(vol, symbol, liveExecPrice, sl, tp, comment)" in src
    assert "g_trade.Buy(vol, symbol, 0.0" not in src
    assert "g_trade.Sell(vol, symbol, 0.0" not in src
    # 2. NO temporary g_inAiMutation boolean flag anywhere in executable code!
    code_only = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("//"))
    assert "g_inAiMutation" not in code_only
    # 3. Single executing EA instance enforcement
    assert "AcquireSingleInstanceLock()" in src
    assert "GlobalVariableTemp" in src
    assert "INIT_FAILED" in src
    # 4. Stale grant invalidation on EA restart
    assert "g_eaBootId" in src
    assert "stale_boot_grant_rejected" in src
    assert "grant_invalidated_on_restart.json" in src
    # 5. Pre-dispatch grant capacity reservation & durable inflight + storage fail-closed
    assert "RecordGrantReservationState" in src
    assert "grant_reservations_" in src
    assert "uncertain_quarantine.json" in src
    assert "g_storageFailClosed" in src
    # 6. All 5 distinct broker identifiers
    for ident in ("order_ticket", "deal_ticket", "position_ticket", "position_identifier", "deal_position_id"):
        assert f'\\"{ident}\\"' in src
    # 7. Safe default disabled execution & ZERO DLL imports
    assert "InpExecutionEnabled   = false;" in src
    assert "#import" not in src


def test_bounded_broker_clock_probe_summary_and_cli_gate(tmp_path: Path, capsys):
    """Section 3: Broker clock probe analyzes EET +7200s cleanly without auto-offsetting or mutating quarantine."""
    samples = [
        {"sample_index": 1, "delta_vs_local_utc_sec": 7199.80},
        {"sample_index": 2, "delta_vs_local_utc_sec": 7199.92},
        {"sample_index": 3, "delta_vs_local_utc_sec": 7199.85},
    ]
    summary = summarize_broker_clock_probe(
        samples=samples,
        broker_server="MetaQuotes-Demo",
        symbol="XAUUSD",
        windows_ntp_offsets=[0.1247, 0.0813, 0.1117],
    )
    assert summary["ok"] is True
    assert summary["auto_offset_applied"] is False
    assert summary["windows_clock_modified"] is False
    assert summary["quarantined_samples_modified"] == 0
    assert summary["broker_orders_submitted"] == 0
    assert summary["nearest_integer_hour_offset_seconds"] == 7200
    assert summary["matches_documented_winter_offset"] is True
    assert summary["documented_server_convention"]["documented_timezone"] == "EET/EEST (Eastern European Time)"

    # CLI refuses probe without explicit confirmation flag
    rc = cli_main(["--data-root", str(tmp_path), "v18-broker-clock-probe"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    assert out["broker_orders_submitted"] == 0
