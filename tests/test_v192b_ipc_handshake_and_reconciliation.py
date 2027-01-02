"""CONFLUENCE AI V1.9.2b — IPC Extension Repair, Authenticated Handshake & Quarantine Reconciliation Tests.

Covers all mandatory offline verification gates:
1. Canonical `.cmd.txt` atomic publication & zero legacy `.cmd` consumption.
2. Protocol version compatibility (`confluence-mt5-bridge-v1.9.2b` vs incompatible legacy protocol rejected).
3. Canonical `bridge_secret.txt` single-source enforcement (zero ambiguous `bridge.key` fallback, fail-closed).
4. Dedicated non-trading authenticated IPC handshake (structurally forbids trading fields; valid, invalid HMAC,
   mismatched secret, stale/expired, duplicate/replay, wrong boot ID, malformed file, 10 consecutive handshakes).
5. Non-secret telemetry invariants (`bridge_secret_loaded=True` alone NEVER sets `ipc_handshake_verified=True`!).
6. Explicit audit-logged durable quarantine reconciliation (`reconciled_unexecuted_ipc_sandbox_blocked`):
   fail-closed retention when ANY proof fails; SHA-256 archival before inbox deletion; original uncertain record preserved;
   original revoked grant stays non-reusable; crash/restart cleanly reflects reconciled non-quarantined state.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from engine.execution.account import AccountIdentityMonitor, AccountMarginMode, AccountTradeMode, MT5AccountSnapshot
from engine.execution.bridge_protocol import (
    BRIDGE_PROTOCOL_VERSION,
    CANONICAL_BRIDGE_SECRET_FILENAME,
    CANONICAL_COMMAND_EXTENSION,
    BridgeHeartbeat,
    DiagnosticHandshakeAck,
    DiagnosticHandshakeEnvelope,
    LocalBridgeFilesystem,
    build_signed_command,
    build_signed_handshake,
    generate_bridge_secret,
    load_canonical_bridge_secret,
    parse_pipe_record_strict,
    sign_handshake_ack_payload,
    verify_handshake_signature,
)
from engine.execution.bridge_setup import prepare_mt5_bridge_config
from engine.execution.conditional_smoke import DEFAULT_CONDITIONAL_SMOKE_POLICY
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.modes import OperatingMode, OperatingModeMachine
from engine.execution.risk_gate import BrokerSymbolSpec, DemoRiskConfig, SessionRiskLedger
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import ResearchStorage


def _simulate_ea_handshake_processor(
    *,
    bridge_root: Path,
    ea_secret: str | None,
    ea_boot_id: str = "eaboot-sim-v192b-001",
    ea_protocol: str = BRIDGE_PROTOCOL_VERSION,
    seen_ids: set[str] | None = None,
    seen_nonces: set[str] | None = None,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Exact Python mirror of V1.9.2b MQL5 ProcessCommandFile -> ProcessNonTradingHandshake."""
    inbox = bridge_root / "inbox"
    outbox = bridge_root / "outbox"
    seen_ids = seen_ids if seen_ids is not None else set()
    seen_nonces = seen_nonces if seen_nonces is not None else set()
    processed: list[dict[str, Any]] = []
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)

    # Strictly poll ONLY *.cmd.txt (NEVER legacy *.cmd!)
    for p in sorted(inbox.glob("*.cmd.txt")):
        raw = p.read_text(encoding="utf-8")
        p.unlink()
        try:
            kv = parse_pipe_record_strict(raw)
        except ValueError:
            processed.append({"file": p.name, "status": "malformed_rejected"})
            continue
        if kv.get("message_type") != "non_trading_ipc_handshake":
            continue

        hs_id = kv.get("handshake_id", "")
        nonce = kv.get("nonce", "")
        proto = kv.get("protocol_version", "")
        exp_boot = kv.get("expected_ea_boot_id", "")
        issued = kv.get("issued_at_utc", "")
        expires = kv.get("expires_at_utc", "")
        sig = kv.get("hmac_sha256", "")

        status = "handshake_ok"
        err_code = 0
        msg = "Authenticated non-trading IPC handshake verified"
        secret_loaded = bool(ea_secret and len(ea_secret) >= 32)

        if not hs_id or len(nonce) < 16:
            status, err_code, msg = "malformed_rejected", -102, "Malformed handshake fields"
        elif proto != ea_protocol:
            status, err_code, msg = "protocol_rejected", -103, "Protocol mismatch"
        elif not secret_loaded:
            status, err_code, msg = "secret_unloaded_rejected", -31, "Canonical bridge_secret.txt not loaded"
        elif hs_id in seen_ids or nonce in seen_nonces:
            status, err_code, msg = "replay_rejected", -104, "Duplicate handshake_id or nonce rejected"
        elif not verify_handshake_signature(
            {
                "protocol_version": proto,
                "message_type": kv.get("message_type"),
                "handshake_id": hs_id,
                "nonce": nonce,
                "expected_ea_boot_id": exp_boot,
                "run_sandbox_probe": kv.get("run_sandbox_probe") == "true",
                "include_history_audit": kv.get("include_history_audit") == "true",
                "issued_at_utc": issued,
                "expires_at_utc": expires,
            },
            sig,
            ea_secret or "",
        ):
            status, err_code, msg = "auth_rejected", -2, "HMAC-SHA256 verification failed"
        else:
            iss_dt = datetime.fromisoformat(issued).astimezone(timezone.utc)
            exp_dt = datetime.fromisoformat(expires).astimezone(timezone.utc)
            if exp_dt <= iss_dt or iss_dt > now + timedelta(seconds=30) or now >= exp_dt:
                status, err_code, msg = "expired_rejected", -14, "Handshake expired"
            elif exp_boot != ea_boot_id:
                status, err_code, msg = "boot_id_rejected", -20, "EA boot ID mismatch"
            else:
                seen_ids.add(hs_id)
                seen_nonces.add(nonce)

        resp_utc = now.isoformat()
        ack_base = {
            "protocol_version": ea_protocol,
            "message_type": "non_trading_ipc_handshake_ack",
            "handshake_id": hs_id or p.name,
            "nonce": nonce,
            "ea_boot_id": ea_boot_id,
            "ea_version": "1.9.2b",
            "status": status,
            "error_code": err_code,
            "bridge_secret_loaded": secret_loaded,
            "broker_order_api_called": False,
            "responded_at_utc": resp_utc,
        }
        ack_hmac = sign_handshake_ack_payload(ack_base, ea_secret) if secret_loaded and ea_secret else ""
        ack_full = {
            **ack_base,
            "message": msg,
            "hmac_sha256": ack_hmac,
            "history_audit": (
                {
                    "history_queried": True,
                    "history_orders_total": 0,
                    "history_deals_total": 0,
                    "matching_magic_orders": 0,
                    "matching_magic_deals": 0,
                    "open_positions_total": 0,
                    "pending_orders_total": 0,
                    "broker_order_api_called": False,
                }
                if (status == "handshake_ok" and kv.get("include_history_audit") == "true")
                else None
            ),
        }
        ack_path = outbox / f"{ack_base['handshake_id']}.handshake.ack.json"
        tmp_ack = outbox / f".{ack_base['handshake_id']}.handshake.ack.tmp"
        tmp_ack.write_text(json.dumps(ack_full, indent=2), encoding="utf-8")
        tmp_ack.replace(ack_path)
        processed.append({"file": p.name, "status": status})
    return processed


def test_canonical_cmd_txt_extension_and_legacy_cmd_ignored(tmp_path: Path):
    bridge_root = tmp_path / "ConfluenceAI"
    secret = generate_bridge_secret()
    fs = LocalBridgeFilesystem(bridge_root)

    # Write a legacy .cmd file — MUST NEVER be consumed or treated as canonical!
    legacy_path = bridge_root / "inbox" / "cmd-legacy-0001.cmd"
    legacy_path.write_text("action=market_sell\nvolume=0.01\n", encoding="utf-8")

    cmd = build_signed_command(
        command_id="cmd-v192b-0001",
        intent_id="int-v192b-0001",
        session_id="sess-v192b",
        grant_id="dgrant-v192b",
        action="market_sell",
        symbol="XAUUSD",
        expected_account_fingerprint="a" * 64,
        magic_number=180001,
        strategy_version="v192b-test",
        secret=secret,
        volume=0.01,
        stop_loss=3600.0,
        take_profit=3562.5,
        signal_reference_price=3585.0,
        max_price_drift_price=5.0,
        max_spread_price=0.80,
        max_planned_risk_usd=25.0,
        cost_buffer_per_lot_usd=62.0,
    )
    written = fs.write_command(cmd)
    assert written.name == f"cmd-v192b-0001{CANONICAL_COMMAND_EXTENSION}"
    assert written.name.endswith(".cmd.txt")
    assert written.is_file()
    assert not (bridge_root / "inbox" / "cmd-v192b-0001.cmd").exists()
    # Temp hidden publication file must be cleaned up atomically
    assert list((bridge_root / "inbox").glob("*.tmp")) == []
    assert legacy_path.is_file()  # Legacy .cmd untouched!


def test_canonical_bridge_secret_txt_no_legacy_fallback_and_secret_redaction(tmp_path: Path):
    bridge_root = tmp_path / "ConfluenceAI"
    bridge_root.mkdir(parents=True, exist_ok=True)
    # Only legacy bridge.key present -> load_canonical_bridge_secret MUST FAIL CLOSED (no ambiguous fallback!)
    (bridge_root / "bridge.key").write_text(generate_bridge_secret(), encoding="utf-8")
    with pytest.raises(ValueError, match="bridge_secret.txt"):
        load_canonical_bridge_secret(bridge_root)

    # Malformed / too-short bridge_secret.txt -> FAIL CLOSED!
    (bridge_root / CANONICAL_BRIDGE_SECRET_FILENAME).write_text("too-short", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed"):
        load_canonical_bridge_secret(bridge_root)

    # Clean migration via prepare_mt5_bridge_config writes canonical bridge_secret.txt and NEVER exposes secret!
    (bridge_root / CANONICAL_BRIDGE_SECRET_FILENAME).unlink()
    storage = ResearchStorage(tmp_path / "data")
    prep = prepare_mt5_bridge_config(bridge_root=bridge_root, storage=storage, write_files=True)
    assert prep["key_status"] == "migrated_from_legacy_bridge_key"
    assert prep["secret_filename"] == "bridge_secret.txt"
    assert prep["command_extension"] == ".cmd.txt"
    assert prep["hmac_self_test_passed"] is True
    loaded = load_canonical_bridge_secret(bridge_root)
    assert len(loaded) == 64
    assert loaded not in json.dumps(prep)


def test_handshake_structurally_forbids_trading_fields_and_verifies_all_auth_cases(tmp_path: Path):
    # 1. Structurally incapable of representing a trading intent (extra="forbid")!
    secret = generate_bridge_secret()
    now = datetime.now(timezone.utc)
    with pytest.raises(ValidationError):
        DiagnosticHandshakeEnvelope(
            handshake_id="hs-forbid-001",
            nonce="a" * 32,
            expected_ea_boot_id="eaboot-001",
            issued_at_utc=now.isoformat(),
            expires_at_utc=(now + timedelta(seconds=20)).isoformat(),
            hmac_sha256="b" * 64,
            volume=0.01,  # type: ignore[call-arg]
        )

    bridge_root = tmp_path / "ConfluenceAI"
    fs = LocalBridgeFilesystem(bridge_root)
    ea_boot = "eaboot-v192b-live-001"
    seen_ids: set[str] = set()
    seen_nonces: set[str] = set()

    # Write non-executing heartbeat (Algo Trading OFF, InpExecutionEnabled=false, Quarantine active!)
    hb = BridgeHeartbeat(
        protocol_version=BRIDGE_PROTOCOL_VERSION,
        ea_version="1.9.2b",
        ea_boot_id=ea_boot,
        heartbeat_seq=10,
        heartbeat_utc=now.isoformat(),
        terminal_connected=True,
        trade_allowed=True,
        expert_trade_allowed=False,
        account_trade_mode="DEMO",
        account_margin_mode="RETAIL_HEDGING",
        masked_login="******0001",
        account_fingerprint="a" * 64,
        broker_server="MetaQuotes-Demo",
        terminal_identity="C:\\MT5_Synthetic",
        balance=1000000.0,
        equity=1000000.0,
        free_margin=1000000.0,
        emergency_stop_active=False,
        uncertain_quarantine_active=True,
        bridge_secret_loaded=True,
        ipc_handshake_verified=False,
    )
    (bridge_root / "state" / "heartbeat.json").write_text(hb.model_dump_json(), encoding="utf-8")

    # 2. Invalid HMAC rejected!
    bad_sig_env = build_signed_handshake(expected_ea_boot_id=ea_boot, secret=secret, handshake_id="hs-badsig-001")
    tampered = bad_sig_env.model_copy(update={"hmac_sha256": "0" * 64})
    fs.write_handshake(tampered)
    _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces)
    ack_bad = fs.read_handshake_ack("hs-badsig-001")
    assert ack_bad is not None and ack_bad.status == "auth_rejected" and ack_bad.broker_order_api_called is False

    # 3. Mismatched secret between Python & EA rejected!
    other_secret = generate_bridge_secret()
    mismatch_env = build_signed_handshake(expected_ea_boot_id=ea_boot, secret=other_secret, handshake_id="hs-mismatch-01")
    fs.write_handshake(mismatch_env)
    _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces)
    ack_mm = fs.read_handshake_ack("hs-mismatch-01")
    assert ack_mm is not None and ack_mm.status == "auth_rejected"
    assert ack_mm.verify_hmac(other_secret) is False  # Mutual auth detects mismatched key too!

    # 4. Stale/expired handshake rejected!
    stale_env = build_signed_handshake(
        expected_ea_boot_id=ea_boot,
        secret=secret,
        handshake_id="hs-expired-001",
        now_utc=now - timedelta(seconds=120),
        ttl_seconds=10,
    )
    fs.write_handshake(stale_env)
    _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces, now_utc=now)
    ack_exp = fs.read_handshake_ack("hs-expired-001")
    assert ack_exp is not None and ack_exp.status == "expired_rejected"

    # 5. Wrong boot ID rejected!
    wrong_boot_env = build_signed_handshake(expected_ea_boot_id="eaboot-stale-999", secret=secret, handshake_id="hs-badboot-01")
    fs.write_handshake(wrong_boot_env)
    _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces)
    ack_boot = fs.read_handshake_ack("hs-badboot-01")
    assert ack_boot is not None and ack_boot.status == "boot_id_rejected"

    # 6. Malformed file rejected!
    (bridge_root / "inbox" / "hs-malformed-01.cmd.txt").write_text("garbage_no_equals_sign\n", encoding="utf-8")
    mal_res = _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces)
    assert mal_res[0]["status"] == "malformed_rejected"

    # 7. Valid handshake + Duplicate replay rejected!
    good_env = build_signed_handshake(expected_ea_boot_id=ea_boot, secret=secret, handshake_id="hs-replay-001")
    fs.write_handshake(good_env)
    _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces)
    ack_ok = fs.read_handshake_ack("hs-replay-001")
    assert ack_ok is not None and ack_ok.status == "handshake_ok" and ack_ok.verify_hmac(secret) is True
    # Replay exact same signed handshake file -> MUST be rejected!
    fs.write_handshake(good_env)
    _simulate_ea_handshake_processor(bridge_root=bridge_root, ea_secret=secret, ea_boot_id=ea_boot, seen_ids=seen_ids, seen_nonces=seen_nonces)
    ack_rep = fs.read_handshake_ack("hs-replay-001")
    assert ack_rep is not None and ack_rep.status == "replay_rejected"

    # 8. 10 consecutive mutually authenticated handshakes via LocalBridgeFilesystem.run_authenticated_handshake()!
    stop_bg = threading.Event()

    def _ea_loop() -> None:
        while not stop_bg.is_set():
            _simulate_ea_handshake_processor(
                bridge_root=bridge_root,
                ea_secret=secret,
                ea_boot_id=ea_boot,
                seen_ids=seen_ids,
                seen_nonces=seen_nonces,
            )
            time.sleep(0.05)

    t = threading.Thread(target=_ea_loop, daemon=True)
    t.start()
    try:
        for i in range(10):
            res = fs.run_authenticated_handshake(
                secret=secret,
                expected_ea_boot_id=ea_boot,
                include_history_audit=(i == 9),
                timeout_seconds=3.0,
                poll_interval=0.05,
            )
            assert res["ok"] is True
            assert res["ack_hmac_valid"] is True
            assert res["nonce_matched"] is True
            assert res["boot_id_matched"] is True
            assert res["consumed_from_inbox"] is True
            assert res["broker_order_api_called"] is False
    finally:
        stop_bg.set()
        t.join(timeout=2.0)


def test_status_snapshot_protocol_mismatch_and_secret_loaded_not_handshake_proof(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "data")
    bridge_root = tmp_path / "ConfluenceAI"
    LocalBridgeFilesystem(bridge_root)
    now = datetime.now(timezone.utc)

    # 1. Incompatible legacy v1.9.2 EA heartbeat -> bridge_protocol_compatible MUST be False!
    legacy_hb = {
        "protocol_version": "confluence-mt5-bridge-v1.9.2",
        "ea_name": "ConfluenceAI_ExecutionBridge",
        "ea_version": "1.9.2",
        "ea_boot_id": "eaboot-old-192",
        "heartbeat_seq": 5,
        "heartbeat_utc": now.isoformat(),
        "terminal_connected": True,
        "account_trade_mode": "DEMO",
        "broker_server": "MetaQuotes-Demo",
    }
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(legacy_hb), encoding="utf-8")
    snap_old = build_v18_laboratory_snapshot(storage, bridge_root=bridge_root)
    assert snap_old["mql5_bridge"]["bridge_protocol_compatible"] is False
    assert snap_old["mql5_bridge"]["ipc_handshake_verified"] is False
    assert "mismatch" in str(snap_old["mql5_bridge"]["heartbeat_error"]).lower()

    # 2. V1.9.2b heartbeat with bridge_secret_loaded=True, ea ipc_handshake_verified=True,
    #    BUT NO Python-verified checkpoints/ipc_handshake_state.json -> ipc_handshake_verified MUST stay False!
    new_hb = BridgeHeartbeat(
        protocol_version=BRIDGE_PROTOCOL_VERSION,
        ea_version="1.9.2b",
        ea_boot_id="eaboot-new-192b",
        heartbeat_seq=6,
        heartbeat_utc=now.isoformat(),
        terminal_connected=True,
        trade_allowed=True,
        expert_trade_allowed=False,
        account_trade_mode="DEMO",
        account_margin_mode="RETAIL_HEDGING",
        masked_login="******0001",
        account_fingerprint="a" * 64,
        broker_server="MetaQuotes-Demo",
        terminal_identity="C:\\MT5_Synthetic",
        balance=1000000.0,
        equity=1000000.0,
        free_margin=1000000.0,
        bridge_secret_loaded=True,
        ipc_handshake_verified=True,
        ipc_last_error_code=0,
        ipc_last_successful_handshake_utc=now.isoformat(),
    )
    (bridge_root / "state" / "heartbeat.json").write_text(new_hb.model_dump_json(), encoding="utf-8")
    snap_unverified = build_v18_laboratory_snapshot(storage, bridge_root=bridge_root)
    assert snap_unverified["mql5_bridge"]["bridge_protocol_compatible"] is True
    assert snap_unverified["mql5_bridge"]["bridge_secret_loaded"] is True
    assert snap_unverified["mql5_bridge"]["ipc_handshake_verified"] is False  # Never trust EA self-claim alone!

    # 3. Once Python verifies EA-signed ACK for THIS exact ea_boot_id -> ipc_handshake_verified becomes True!
    storage.atomic_write_json(
        Path("checkpoints/ipc_handshake_state.json"),
        {
            "protocol_version": BRIDGE_PROTOCOL_VERSION,
            "verified": True,
            "ea_boot_id": "eaboot-new-192b",
            "consecutive_successes": 10,
            "last_successful_handshake_utc": now.isoformat(),
        },
        overwrite=True,
    )
    snap_verified = build_v18_laboratory_snapshot(storage, bridge_root=bridge_root)
    assert snap_verified["mql5_bridge"]["ipc_handshake_verified"] is True
    assert snap_verified["mql5_bridge"]["ipc_handshake_consecutive_verified"] == 10


def test_durable_quarantine_reconciliation_fail_closed_and_evidence_based_clear(tmp_path: Path):
    now = datetime.now(timezone.utc)
    storage = ResearchStorage(tmp_path / "data")
    storage.ensure_structure()
    secret = generate_bridge_secret()
    acct = MT5AccountSnapshot(
        masked_login="******0001",
        account_fingerprint="a" * 64,
        server="MetaQuotes-Demo",
        terminal_identity="C:\\MT5_Synthetic",
        trade_mode=AccountTradeMode.DEMO,
        margin_mode=AccountMarginMode.RETAIL_HEDGING,
        currency="USD",
        balance=1000000.0,
        equity=1000000.0,
        floating_pnl=0.0,
        credit=0.0,
        margin_used=0.0,
        free_margin=1000000.0,
        margin_level=0.0,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=True,
        connected=True,
        snapshot_utc=now.isoformat(),
        monotonic_ns=1,
        source="mt5_ea_heartbeat",
    )
    transport = MockBrokerTransport(account=acct, secret=secret, bid=3580.0, ask=3580.15, ea_boot_id="eaboot-qrec-01")
    transport.next_outcome_override = "timeout"  # Trigger real uncertain-outcome quarantine!
    grants = DemoSessionGrantStore(storage)
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    gw = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mode_machine,
        account_monitor=monitor,
        bridge_secret=secret,
    )
    risk_cfg = DEFAULT_CONDITIONAL_SMOKE_POLICY.build_risk_config().model_copy(
        update={"unknown_cost_buffer_authorization_id": "v192-test-buf"}
    )
    spec = BrokerSymbolSpec(
        symbol="XAUUSD",
        digits=2,
        point=0.01,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level_points=0,
        freeze_level_points=0,
        currency_profit="USD",
        account_currency="USD",
    )
    grant = grants.issue(
        session_id="sess-qrec-01",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="v192_infra",
        strategy_fingerprint="b" * 64,
        risk_config_fingerprint="c" * 64,
        equity_allocation_usd=10000.0,
        duration_seconds=300,
        max_positions=1,
        max_entries=1,
        max_volume_lots=0.01,
        ea_boot_id="eaboot-qrec-01",
        require_bound_ea_boot_id=True,
        permitted_actions=["market_sell"],
        clock_verified=True,
        strategy_approved_for_demo=True,
        now_utc=now,
    )
    mode_machine.transition(
        OperatingMode.MT5_DEMO,
        reason="test",
        actor="test",
        is_verified_demo_account=True,
        has_valid_demo_grant=True,
        clock_verified=True,
        grant_id=grant.grant_id,
    )
    ledger = SessionRiskLedger(daily_anchor_equity=acct.equity, weekly_anchor_equity=acct.equity, session_peak_equity=acct.equity)
    res = gw.submit_entry_intent(
        session_id="sess-qrec-01",
        grant_id=grant.grant_id,
        signal_id="sig-qrec-01",
        idempotency_key="idem-qrec-01",
        symbol="XAUUSD",
        side="SELL",
        strategy_version="v192_infra",
        strategy_fingerprint="b" * 64,
        risk_config=risk_cfg,
        risk_config_fingerprint="c" * 64,
        spec=spec,
        ledger=ledger,
        bid=3580.0,
        ask=3580.15,
        stop_loss=3595.0,
        take_profit=3557.5,
        clock_verified=True,
        broker_margin_required_for_one_lot=3580.0,
        signal_reference_price=3580.0,
        max_price_drift_price=5.0,
    )
    assert res["status"] == "unknown_outcome_quarantined"
    intent_id = res["intent_id"]
    command_id = res["command_id"]

    # Create simulated stale legacy .cmd file in inbox
    stale_inbox = tmp_path / "inbox" / f"{command_id}.cmd"
    stale_inbox.parent.mkdir(parents=True, exist_ok=True)
    stale_inbox.write_text(f"command_id={command_id}\nintent_id={intent_id}\n", encoding="utf-8")
    orig_sha = hashlib.sha256(stale_inbox.read_bytes()).hexdigest()

    clean_history = {
        "history_queried": True,
        "history_orders_total": 0,
        "history_deals_total": 0,
        "matching_magic_orders": 0,
        "matching_magic_deals": 0,
        "open_positions_total": 0,
        "pending_orders_total": 0,
    }

    # 1. Fail-closed while original grant is still active!
    r_act = gw.reconcile_uncertain_quarantine_unexecuted(
        intent_id=intent_id, grant_id=grant.grant_id, command_id=command_id,
        broker_history_audit=clean_history, operator_note="Attempt while grant active",
        stale_command_inbox_path=stale_inbox, private_archive_dir=tmp_path / "archive",
    )
    assert r_act["ok"] is False and r_act["quarantine_retained"] is True
    assert stale_inbox.is_file()

    # Revoke grant (just like production!)
    grants.revoke(grant.grant_id, "test_revoked")

    # 2. Fail-closed if broker history shows matching broker order or deal!
    r_match = gw.reconcile_uncertain_quarantine_unexecuted(
        intent_id=intent_id, grant_id=grant.grant_id, command_id=command_id,
        broker_history_audit={**clean_history, "matching_magic_deals": 1},
        operator_note="Attempt with matching deal",
        stale_command_inbox_path=stale_inbox, private_archive_dir=tmp_path / "archive",
    )
    assert r_match["ok"] is False and r_match["quarantine_retained"] is True

    # 3. Fail-closed if broker history wasn't queried!
    r_unq = gw.reconcile_uncertain_quarantine_unexecuted(
        intent_id=intent_id, grant_id=grant.grant_id, command_id=command_id,
        broker_history_audit={"history_queried": False},
        operator_note="Attempt without history query",
        stale_command_inbox_path=stale_inbox, private_archive_dir=tmp_path / "archive",
    )
    assert r_unq["ok"] is False and r_unq["quarantine_retained"] is True

    # 4. Succeeds cleanly ONLY when ALL proofs pass!
    r_ok = gw.reconcile_uncertain_quarantine_unexecuted(
        intent_id=intent_id, grant_id=grant.grant_id, command_id=command_id,
        broker_history_audit=clean_history,
        operator_note="Operator-approved V1.9.2b evidence-based reconciliation",
        stale_command_inbox_path=stale_inbox, private_archive_dir=tmp_path / "archive",
    )
    assert r_ok["ok"] is True and r_ok["quarantine_retained"] is False
    assert r_ok["reconciliation_status"] == "reconciled_unexecuted_ipc_sandbox_blocked"
    assert r_ok["archived_command_sha256"] == orig_sha
    assert not stale_inbox.exists()  # Removed from inbox ONLY after SHA-256 archival!
    assert (tmp_path / "archive" / f"{command_id}.cmd.archived").is_file()

    # Original uncertain record preserved verbatim in intents ledger; original grant stays revoked!
    intents_disk = json.loads((storage.root / "execution_events" / "execution_intents.json").read_text(encoding="utf-8"))
    rec_disk = intents_disk["intents"][intent_id]
    assert rec_disk["status"] == "reconciled_unexecuted_ipc_sandbox_blocked"
    assert rec_disk["original_uncertain_record"]["status"] == "unknown_outcome_quarantined"
    assert grants.get(grant.grant_id).status == "revoked"

    # Restarted gateway loads clean non-quarantined state!
    gw_restarted = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=DemoSessionGrantStore(storage),
        ownership_registry=PositionOwnershipRegistry(storage),
        mode_machine=OperatingModeMachine(),
        account_monitor=AccountIdentityMonitor(),
        bridge_secret=secret,
    )
    assert gw_restarted.unknown_outcome_quarantined is False
