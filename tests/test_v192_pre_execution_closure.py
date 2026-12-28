"""CONFLUENCE AI V1.9.2 — Pre-Execution Closure Verification Tests.

Covers:
1. Phase A: Time-bounded winter-only mapping policy proposal (`activated_in_production = False`),
   strict fail-closed auto-expiration at `2027-03-28T00:00:00+00:00` (1h before EU spring DST),
   and fail-closed rejection on unsynchronized Windows Time, NTP > 1.0s, broker/account/terminal
   mismatch, double normalization, or stale/future observations.
2. Phase D: Exact `0.25%` smoke-test risk ceiling enforcement using real `MetaQuotes-Demo` XAUUSD
   contract specs (`digits=2`, `point=0.01`, `contract_size=100`, `volume_min=0.01`, `spread=15 pts`),
   verifying strict `NO_TRADE_INSUFFICIENT_RISK_BUDGET` rejection whenever `0.01` lots exceeds the
   `0.25%` risk budget (never rounding up or widening `0.25%`).
3. Phase E: Complete 11-field post-trade feedback journal + 5-agent deterministic review proving a
   manually intervened infrastructure-test trade is strictly separated into
   `native_demo_infrastructure_test`, marked `memory_eligible = False`, sets `proposal_eligible = False`
   and `can_auto_promote = False`, and leaves `native_demo_pure_ai` at `0` trades.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from agents.post_trade_agents import run_deterministic_five_agent_post_trade_review
from engine.execution.account import AccountMarginMode, AccountTradeMode, MT5AccountSnapshot
from engine.execution.clock_normalizer import (
    PROPOSED_WINTER_ONLY_POLICY,
    WinterBoundedMappingPolicy,
    WinterClockPolicyAuthorizationStore,
    evaluate_winter_only_bounded_policy,
)
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.dual_engine import SMOKE_TEST_CLEANUP_PROTOCOL, evaluate_phase18_demo_readiness
from engine.execution.intervention import ExitOutcomeClass
from engine.execution.journal import (
    AntiOverreactionPolicy,
    BeforeEntryRecord,
    DuringPositionRecord,
    TradeFailureCategory,
    TradeJournalStore,
)
from engine.execution.modes import ExecutionRecordClass
from engine.execution.risk_gate import (
    BrokerSymbolSpec,
    DemoRiskConfig,
    SessionRiskLedger,
    compute_breakeven_levels,
    evaluate_demo_entry_risk,
)
import pytest
from pydantic import ValidationError
from engine.storage import ResearchStorage


def test_v192_winter_only_bounded_policy_proposal_and_hard_dst_expiration(tmp_path: Path):
    """Phase A & Phase C: Enforce all 13 constraints, duplicate quotes vs double-norm, restart-safe expiry & zero grant side effects."""
    raw_winter = datetime(2026, 12, 28, 20, 0, 0, tzinfo=timezone.utc).timestamp()
    receipt_winter = datetime(2026, 12, 28, 18, 0, 1, tzinfo=timezone.utc)
    fp = "a" * 64
    term = "C:\\MT5_Demo"

    # 1. Default proposal MUST remain inactive in production!
    prop = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        expected_account_fingerprint=fp,
        terminal_identity=term,
        expected_terminal_identity=term,
    )
    assert PROPOSED_WINTER_ONLY_POLICY.activated_in_production is False
    assert prop["proposal_only_not_activated_in_production"] is True
    assert prop["creates_execution_grant_or_enables_trading"] is False
    assert prop["permitted_for_forward_use"] is False
    assert "policy_proposal_only_not_activated_in_production" in prop["blockers"]
    assert prop["candidate_normalized_utc"] is None

    # 2. Simulated activated winter-only policy bound to exact account, terminal & activation instant
    sim_active = WinterBoundedMappingPolicy(
        account_fingerprint_exact=fp,
        terminal_identity_exact=term,
        activated_at_utc="2026-12-28T17:59:00+00:00",
        activated_in_production=True,
    )
    ok_res = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        receipt_monotonic_ns=1001,
        policy=sim_active,
    )
    assert ok_res["permitted_for_forward_use"] is True
    assert ok_res["expired_fail_closed"] is False
    assert ok_res["candidate_normalized_utc"] == "2026-12-28T18:00:00+00:00"
    assert ok_res["raw_broker_epoch_seconds"] == raw_winter
    assert ok_res["quote_age_seconds"] == 1.0

    # 3. Normal duplicate raw quote (same raw tick 1s later, still <= 10s fresh) is PERMITTED,
    # whereas double-normalization (`already_normalized=True`) is REJECTED!
    dup_quote_ok = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=datetime(2026, 12, 28, 18, 0, 2, tzinfo=timezone.utc),
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        receipt_monotonic_ns=2002,
        policy=sim_active,
    )
    assert dup_quote_ok["permitted_for_forward_use"] is True
    assert dup_quote_ok["quote_age_seconds"] == 2.0

    dbl_norm_rej = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        already_normalized=True,
        policy=sim_active,
    )
    assert dbl_norm_rej["permitted_for_forward_use"] is False
    assert "double_normalization_rejected" in dbl_norm_rej["blockers"]

    # 4. Forward-only enforcement, retroactive quarantine block, disconnect fail-closed, stale clock evidence,
    # future-dated (> 2s), and sudden UTC+3 (+10,800s) timestamp-convention drift all FAIL CLOSED!
    predates = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=datetime(2026, 12, 28, 19, 58, 0, tzinfo=timezone.utc).timestamp(),
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=datetime(2026, 12, 28, 17, 58, 1, tzinfo=timezone.utc),
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        policy=sim_active,
    )
    assert "observation_predates_policy_activation_forward_only" in predates["blockers"]

    quar = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        is_quarantined_historical=True,
        policy=sim_active,
    )
    assert "retroactive_quarantine_release_prohibited" in quar["blockers"]

    disc = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        feed_connected=False,
        policy=sim_active,
    )
    assert "feed_disconnected_fail_closed" in disc["blockers"]

    stale_clock = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        windows_sync_evidence_age_seconds=1200.0,
        ntp_evidence_age_seconds=1200.0,
        policy=sim_active,
    )
    assert "windows_sync_evidence_stale_or_missing" in stale_clock["blockers"]
    assert "independent_ntp_evidence_stale_or_missing" in stale_clock["blockers"]

    # Sudden jump to UTC+3 (+10,800s) MUST fail closed as timestamp_convention_drift!
    utc3_jump = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=datetime(2026, 12, 28, 21, 0, 0, tzinfo=timezone.utc).timestamp(),
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        policy=sim_active,
    )
    assert utc3_jump["permitted_for_forward_use"] is False
    assert "timestamp_convention_drift_possible_dst_jump_fail_closed" in utc3_jump["blockers"]

    # 5. Must FAIL CLOSED when Windows Time or NTP > 1.0s fails
    unsync = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_winter,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_winter,
        windows_time_synchronized=False,
        ntp_offsets_within_1s=False,
        account_fingerprint=fp,
        terminal_identity=term,
        policy=sim_active,
    )
    assert unsync["permitted_for_forward_use"] is False
    assert "windows_time_not_synchronized" in unsync["blockers"]
    assert "independent_ntp_offsets_exceed_1s_or_missing" in unsync["blockers"]

    # 6. Must AUTO-EXPIRE & FAIL CLOSED at 2027-03-28T00:00:00Z (1h BEFORE EU spring-forward DST!)
    raw_at_expiry = datetime(2027, 3, 28, 2, 0, 0, tzinfo=timezone.utc).timestamp()
    receipt_at_expiry = datetime(2027, 3, 28, 0, 0, 0, tzinfo=timezone.utc)
    expired = evaluate_winter_only_bounded_policy(
        raw_broker_epoch_seconds=raw_at_expiry,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt_at_expiry,
        windows_time_synchronized=True,
        ntp_offsets_within_1s=True,
        account_fingerprint=fp,
        terminal_identity=term,
        policy=sim_active,
    )
    assert expired["expired_fail_closed"] is True
    assert expired["permitted_for_forward_use"] is False
    assert "winter_policy_expired_fail_closed_before_dst_transition" in expired["blockers"]
    assert expired["candidate_normalized_utc"] is None

    # 7. Restart-safe persistence & expiration + ZERO execution grant side effects!
    storage = ResearchStorage(tmp_path / "clock_store_test")
    storage.ensure_structure()
    store = WinterClockPolicyAuthorizationStore(storage.root)
    assert store.load_effective_policy().activated_in_production is False  # Default inactive
    store.save_authorized_state(policy=sim_active, operator_approval_note="isolated unit test approval")
    reloaded = store.load_effective_policy(now_utc=receipt_winter)
    assert reloaded.activated_in_production is True
    assert reloaded.account_fingerprint_exact == fp
    # Across restart at/after hard expiry, automatically fails closed with NO renewal!
    reloaded_expired = store.load_effective_policy(now_utc=receipt_at_expiry)
    assert reloaded_expired.activated_in_production is False
    # Clock policy authorization MUST NEVER create a DemoSessionGrant!
    grants = DemoSessionGrantStore(storage)
    assert len(grants.list_grants()) == 0
    assert len(grants.active_grants()) == 0


def test_v192_smoke_test_025_pct_risk_ceiling_and_fail_closed_unknown_costs():
    """Phase D & V1.9.2 safety fix: Unknown commission/fees/slippage NEVER silently become zero; 0.25% cap strictly enforced."""
    # Exact observed MetaQuotes-Demo XAUUSD specs where commission/fees/slippage are unknown (`None`!)
    spec_unknown = BrokerSymbolSpec(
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
        commission_per_lot_round_turn=None,  # Not exposed on MT5 symbol_info -> UNKNOWN, NEVER silently 0.0!
        other_cost_per_lot=None,
        slippage_points_each_way=None,
    )
    now = datetime.now(timezone.utc)
    account = MT5AccountSnapshot(
        masked_login="******0000",
        account_fingerprint="e" * 64,
        server="MetaQuotes-Demo",
        terminal_identity="C:\\MT5_Demo",
        trade_mode=AccountTradeMode.DEMO,
        margin_mode=AccountMarginMode.RETAIL_HEDGING,
        currency="USD",
        balance=1000000.0,
        equity=1000000.0,
        free_margin=1000000.0,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=False,
        connected=True,
        snapshot_utc=now.isoformat(),
        monotonic_ns=time.monotonic_ns(),
        source="mt5_ea_heartbeat",
    )
    ledger = SessionRiskLedger(
        daily_anchor_equity=1000000.0,
        weekly_anchor_equity=1000000.0,
        session_peak_equity=1000000.0,
    )

    # Case 0: Default config MUST FAIL CLOSED on unknown costs (NEVER silently coerce None -> 0.0!)
    cfg_default = DemoRiskConfig(allocated_strategy_budget_usd=10000.0, risk_per_position_pct=0.25)
    dec_unknown = evaluate_demo_entry_risk(
        config=cfg_default,
        spec=spec_unknown,
        account=account,
        ledger=ledger,
        side="BUY",
        bid=3585.46,
        ask=3585.61,
        stop_loss=3570.61,
        clock_verified=True,
        now_utc=now,
    )
    assert dec_unknown.approved is False
    assert dec_unknown.decision_code == "NO_TRADE_UNKNOWN_EXECUTION_COSTS"
    assert dec_unknown.cost_assumptions_verified is False
    assert set(dec_unknown.unknown_cost_fields) == {
        "commission_per_lot_round_turn",
        "other_cost_per_lot",
        "slippage_points_each_way",
    }

    # Zero buffers MUST be rejected by DemoRiskConfig validator (gt=0.0)
    with pytest.raises(ValidationError):
        DemoRiskConfig(
            allocated_strategy_budget_usd=10000.0,
            risk_per_position_pct=0.25,
            allow_unknown_broker_costs_with_buffer=True,
            unknown_cost_buffer_authorization_id="auth-buffer-test-001",
            unknown_commission_buffer_per_lot=0.0,
            unknown_other_cost_buffer_per_lot=1.0,
            unknown_slippage_buffer_points_each_way=5.0,
        )

    # Enabling unknown-cost override WITHOUT separate scoped authorization ID MUST fail closed!
    with pytest.raises(ValidationError, match="separate scoped authorization"):
        DemoRiskConfig(
            allocated_strategy_budget_usd=10000.0,
            risk_per_position_pct=0.25,
            allow_unknown_broker_costs_with_buffer=True,
            unknown_commission_buffer_per_lot=10.0,
            unknown_other_cost_buffer_per_lot=2.0,
            unknown_slippage_buffer_points_each_way=25.0,
        )

    # compute_breakeven_levels MUST refuse None costs rather than treating them as zero
    with pytest.raises(ValueError, match="cannot silently default to zero"):
        compute_breakeven_levels(side="BUY", entry_price=3585.61, spread_price=0.15, spec=spec_unknown)

    # Case 1: Exact non-double-counted planned risk with scoped conservative buffers + broker order_calc_margin
    # BUY ask=3585.61, bid=3585.46 (spread=15pt=$15/lot), SL=3570.61 (quote_stop=15.00=$1,500/lot, bid_stop=14.85=$1,485/lot)
    # Buffers: $10/lot comm + $2/lot fee + 25pt/side slip ($50/lot 2-way) -> friction = $15 + $50 + $10 + $2 = $77/lot
    # Exact loss/lot = $1,500 + $50 + $10 + $2 == $1,485 + $77 == $1,562.00/lot -> $15.62 at 0.01 lots <= $25.00!
    cfg_10k_buffered = DemoRiskConfig(
        allocated_strategy_budget_usd=10000.0,
        risk_per_position_pct=0.25,
        allow_unknown_broker_costs_with_buffer=True,
        unknown_cost_buffer_authorization_id="auth-smoke-cost-buffers-v192",
        unknown_commission_buffer_per_lot=10.0,
        unknown_other_cost_buffer_per_lot=2.0,
        unknown_slippage_buffer_points_each_way=25.0,
    )
    dec_ok = evaluate_demo_entry_risk(
        config=cfg_10k_buffered,
        spec=spec_unknown,
        account=account,
        ledger=ledger,
        side="BUY",
        bid=3585.46,
        ask=3585.61,
        stop_loss=3570.61,
        clock_verified=True,
        now_utc=now,
        broker_margin_required_for_one_lot=3585.61,
    )
    assert dec_ok.approved is True
    assert dec_ok.approved_volume == 0.01
    assert dec_ok.authorized_risk_budget == 25.0
    assert dec_ok.cost_assumptions_verified is False
    assert dec_ok.conservative_cost_buffers_applied == {
        "commission_per_lot_round_turn": 10.0,
        "other_cost_per_lot": 2.0,
        "slippage_points_each_way": 25.0,
    }
    assert dec_ok.estimated_friction_per_lot == 77.0
    assert dec_ok.estimated_loss_per_lot == 1562.0  # ZERO double-counted spread or triple-counted slippage!
    assert dec_ok.planned_cash_risk == 15.62
    assert dec_ok.margin_calculation_source == "broker_order_calc_margin"
    assert dec_ok.required_margin_estimate == 35.86

    # Verify exact BUY & SELL algebraic parity (zero double-counting / zero omitted costs)
    dec_sell = evaluate_demo_entry_risk(
        config=cfg_10k_buffered,
        spec=spec_unknown,
        account=account,
        ledger=ledger,
        side="SELL",
        bid=3585.46,
        ask=3585.61,
        stop_loss=3600.46,  # SL - bid = $15.00; SL - ask = $14.85 (+ $0.15 spread == $15.00)
        clock_verified=True,
        now_utc=now,
        broker_margin_required_for_one_lot=3585.46,
    )
    assert dec_sell.approved is True
    assert dec_sell.estimated_loss_per_lot == 1562.0
    assert dec_sell.planned_cash_risk == 15.62

    # Case 2: $5,000 allocated capital @ 0.25% cap = $12.50 budget; 0.01 lots ($15.62) > $12.50 -> REJECTED!
    cfg_5k_buffered = DemoRiskConfig(
        allocated_strategy_budget_usd=5000.0,
        risk_per_position_pct=0.25,
        allow_unknown_broker_costs_with_buffer=True,
        unknown_cost_buffer_authorization_id="auth-smoke-cost-buffers-v192",
        unknown_commission_buffer_per_lot=10.0,
        unknown_other_cost_buffer_per_lot=2.0,
        unknown_slippage_buffer_points_each_way=25.0,
    )
    dec_rej = evaluate_demo_entry_risk(
        config=cfg_5k_buffered,
        spec=spec_unknown,
        account=account,
        ledger=ledger,
        side="BUY",
        bid=3585.46,
        ask=3585.61,
        stop_loss=3570.61,
        clock_verified=True,
        now_utc=now,
    )
    assert dec_rej.approved is False
    assert dec_rej.decision_code == "NO_TRADE_INSUFFICIENT_RISK_BUDGET"
    assert dec_rej.approved_volume == 0.0


def test_v192_smoke_test_cleanup_protocol_halts_new_entries_before_reconciling_and_closing():
    """V1.9.2 safety fix: Cleanup MUST halt new entries FIRST before reconciling and closing remaining test exposure."""
    ids = [step["id"] for step in SMOKE_TEST_CLEANUP_PROTOCOL]
    assert ids[0] == "halt_new_entries_first"
    assert ids.index("halt_new_entries_first") < ids.index("reconcile_positions_orders_and_deals")
    assert ids.index("reconcile_positions_orders_and_deals") < ids.index("close_remaining_test_exposure")
    assert ids.index("close_remaining_test_exposure") < ids.index("verify_zero_exposure_and_zero_unresolved_intents")
    assert ids.index("verify_zero_exposure_and_zero_unresolved_intents") < ids.index("verify_post_trade_feedback_isolation")
    assert ids[-1] == "clear_emergency_stop_after_verification"
    assert "does NOT auto-close" in SMOKE_TEST_CLEANUP_PROTOCOL[0]["detail"]


def test_v192_gates_4_and_6_require_fresh_live_broker_evidence_not_cached_state():
    """V1.9.2 safety fix: Gates #4 and #6 MUST fail closed when broker evidence is stale or disconnected."""
    res_stale = evaluate_phase18_demo_readiness(
        account=None,
        clock_report={"gate_passed": False, "blockers": ["LIVE_FEED_DISCONNECTED_OR_STALE"]},
        contract_verified=True,  # Even if caller tries to pass True from cached data...
        risk_checks_passed=True,
        existing_positions_reconciled=True,  # ...stale/disconnected state MUST fail Gates #4 and #6!
        unresolved_execution_intents=0,
        emergency_stop_verified_offline=True,
        grant_issuable=False,
        ea_compiled_ex5_exists=True,
        strategy_validated_for_demo=False,
        heartbeat_fresh=False,
    )
    assert res_stale["checks"]["4_broker_contract_info_verified"] is False
    assert res_stale["checks"]["6_existing_positions_reconciled"] is False
    assert "4_broker_contract_info_verified" in res_stale["blockers"]
    assert "6_existing_positions_reconciled" in res_stale["blockers"]


def test_v192_ea_input_edit_rotates_boot_id_and_invalidates_prior_grant_and_frozen_quotes_fail_check9(tmp_path: Path):
    """Phase C1/C2/C3/C6: Frozen quotes fail Clock Check #9 even with fresh heartbeat; EA boot-ID rotation revokes grant; calc_margin_readonly works."""
    import json
    from datetime import timedelta
    from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
    from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION
    from engine.execution.grants import DemoGrantError, compute_fingerprint
    from engine.execution.status_snapshot import build_v18_laboratory_snapshot

    storage = ResearchStorage(tmp_path / "c123_data")
    storage.ensure_structure()
    now = datetime.now(timezone.utc)

    # C1: Fresh heartbeat + connected terminal, BUT frozen XAUUSD quote (90 minutes old!) -> Check #9 MUST FAIL!
    bridge_root = tmp_path / "mt5_bridge"
    (bridge_root / "state").mkdir(parents=True)
    mock_repo = tmp_path / "repo"
    (mock_repo / "mql5").mkdir(parents=True)
    (mock_repo / "mql5" / "ConfluenceAI_ExecutionBridge.mq5").write_text("// stub", encoding="utf-8")
    (mock_repo / "mql5" / "ConfluenceAI_ExecutionBridge.ex5").write_bytes(b"EX5_STUB")
    frozen_hb = {
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "ea_name": "ConfluenceAI_ExecutionBridge",
        "ea_version": "1.8.2",
        "ea_boot_id": "eaboot-live-001",
        "ea_chart_id": 123456,
        "single_instance_locked": True,
        "storage_fail_closed": False,
        "heartbeat_seq": 50,
        "session_id": "",
        "active_grant_id": "",
        "heartbeat_utc": now.isoformat(),
        "terminal_connected": True,
        "trade_allowed": True,
        "expert_trade_allowed": False,
        "account_trade_mode": "DEMO",
        "account_margin_mode": "RETAIL_HEDGING",
        "masked_login": "******0000",
        "account_fingerprint": "a" * 64,
        "broker_server": "MetaQuotes-Demo",
        "terminal_identity": "C:\\MT5_Demo",
        "currency": "USD",
        "balance": 1000000.0,
        "equity": 1000000.0,
        "floating_pnl": 0.0,
        "credit": 0.0,
        "margin_used": 0.0,
        "free_margin": 1000000.0,
        "margin_level": 0.0,
        "leverage": 100,
        "symbol": "XAUUSD",
        "bid": 3593.59,
        "ask": 3593.82,
        "spread_points": 23,
        # Frozen quote 90 minutes old in EET (+7200 - 5400 = +1800s vs UTC)
        "quote_time_msc": int((now - timedelta(minutes=90) + timedelta(hours=2)).timestamp() * 1000),
        "quote_time_utc": (now - timedelta(minutes=90) + timedelta(hours=2)).isoformat(),
        "open_positions": [],
        "pending_orders": [],
        "recent_deals": [],
        "emergency_stop_active": False,
        "uncertain_quarantine_active": False,
    }
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(frozen_hb), encoding="utf-8")
    snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    feed = snap["clock_integrity"]["live_ea_feed"]
    assert feed["terminal_connected"] is True
    assert feed["heartbeat_fresh"] is True
    assert feed["quote_fresh"] is False
    assert feed["market_feed_continuous"] is False
    assert feed["market_likely_closed_or_quote_frozen"] is True
    assert snap["clock_integrity"]["checks"]["9_feed_connected_and_no_stale_gaps"] is False

    # C2 & C3: Non-circular grant issuance requires final verified ea_boot_id, and rotating ea_boot_id revokes grant!
    acct = MT5AccountSnapshot(
        masked_login="******0000",
        account_fingerprint="a" * 64,
        server="MetaQuotes-Demo",
        terminal_identity="C:\\MT5_Demo",
        trade_mode=AccountTradeMode.DEMO,
        margin_mode=AccountMarginMode.RETAIL_HEDGING,
        currency="USD",
        balance=1000000.0,
        equity=1000000.0,
        free_margin=1000000.0,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=True,
        connected=True,
        snapshot_utc=now.isoformat(),
        monotonic_ns=time.monotonic_ns(),
        source="mt5_ea_heartbeat",
    )
    grants = DemoSessionGrantStore(storage)
    sfp = compute_fingerprint({"s": "smoke"})
    rfp = compute_fingerprint({"r": "0.25"})
    with pytest.raises(DemoGrantError, match="final verified ea_boot_id"):
        grants.issue(
            session_id="sess-c3",
            account=acct,
            authorized_symbol="XAUUSD",
            strategy_version="smoke-v1",
            strategy_fingerprint=sfp,
            risk_config_fingerprint=rfp,
            equity_allocation_usd=10000.0,
            ea_boot_id="",
            require_bound_ea_boot_id=True,
            clock_verified=True,
            strategy_approved_for_demo=True,
        )
    bound_grant = grants.issue(
        session_id="sess-c3",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="smoke-v1",
        strategy_fingerprint=sfp,
        risk_config_fingerprint=rfp,
        equity_allocation_usd=10000.0,
        ea_boot_id="eaboot-final-verified-001",
        require_bound_ea_boot_id=True,
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    # Changing EA inputs/permissions rotates ea_boot_id -> prior grant MUST be revoked immediately!
    with pytest.raises(DemoGrantError, match="stale grant revoked"):
        grants.validate_for_mutation(
            grant_id=bound_grant.grant_id,
            session_id="sess-c3",
            account=acct,
            symbol="XAUUSD",
            action="market_buy",
            strategy_fingerprint=sfp,
            risk_config_fingerprint=rfp,
            expected_ea_boot_id="eaboot-after-input-edit-002",
        )
    assert grants.get(bound_grant.grant_id).status == "revoked"

    # C6: Read-only broker order_calc_margin works cleanly through MT5ReadOnlyAdapter
    class _FakeMarginMT5:
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1

        def initialize(self):
            return True

        def shutdown(self):
            return True

        def order_calc_margin(self, order_type, symbol, volume, price):
            assert order_type == 0 and symbol == "XAUUSD" and volume == 0.01
            return 35.94

    m_res = MT5ReadOnlyAdapter(mt5_module=_FakeMarginMT5()).calc_margin_readonly(
        symbol="XAUUSD", side="BUY", volume=0.01, price=3593.82
    )
    assert m_res["ok"] is True
    assert m_res["required_margin"] == 35.94
    assert m_res["source"] == "broker_order_calc_margin"


def test_v192_production_winter_policy_end_to_end_and_all_fail_closed_synthetic_cases(tmp_path: Path):
    """Phase B1/B4/B5/C/D: Active winter policy clears 10/10 clock & 9/9 pre-grant gates (keeping Gate #9 blocked & summer unverified),
    while stale quote, excessive spread, disconnect, expired NTP, context mismatch, UTC+3 jump, and 2027-03-28 expiry ALL fail closed."""
    import json
    from datetime import timedelta
    from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION
    from engine.execution.clock_normalizer import WINDOWS_CLOCK_EVIDENCE_REL_PATH
    from engine.execution.status_snapshot import build_v18_laboratory_snapshot

    storage = ResearchStorage(tmp_path / "prod_norm_data")
    storage.ensure_structure()
    # Preserve historical 2,721 quarantined observations untouched in reports!
    (storage.root / "reports").mkdir(parents=True, exist_ok=True)
    (storage.root / "reports" / "observation-legacy.json").write_text(
        json.dumps({"quarantined": 2721, "lead_ms": {"median": 7201656}}),
        encoding="utf-8",
    )

    bridge_root = tmp_path / "mt5_bridge"
    (bridge_root / "state").mkdir(parents=True)
    mock_repo = tmp_path / "repo"
    (mock_repo / "mql5").mkdir(parents=True)
    (mock_repo / "mql5" / "ConfluenceAI_ExecutionBridge.mq5").write_text("// stub", encoding="utf-8")
    (mock_repo / "mql5" / "ConfluenceAI_ExecutionBridge.ex5").write_bytes(b"EX5_STUB")

    fp = "f" * 64
    term = "C:\\Synthetic_MT5_Demo"
    now = datetime.now(timezone.utc)

    def _write_wc(age_sec: float = 10.0):
        cap = (now - timedelta(seconds=age_sec)).isoformat()
        p = storage.root / WINDOWS_CLOCK_EVIDENCE_REL_PATH
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(
                {
                    "captured_at_utc": cap,
                    "service": "Running",
                    "source": "time.windows.com,0x9",
                    "leap": "0(no warning)",
                    "stratum": "5",
                    "offset_seconds": [0.05, 0.06],
                }
            ),
            encoding="utf-8",
        )

    def _write_hb(
        *,
        quote_age_sec: float = 1.5,
        spread_pts: int = 23,
        connected: bool = True,
        acct_fp: str = fp,
        term_id: str = term,
        broker_offset_sec: int = 7200,
    ):
        bid = 3596.80
        ask = round(bid + spread_pts * 0.01, 2)
        raw_q_dt = now - timedelta(seconds=quote_age_sec) + timedelta(seconds=broker_offset_sec)
        hb = {
            "protocol_version": BRIDGE_PROTOCOL_VERSION,
            "ea_name": "ConfluenceAI_ExecutionBridge",
            "ea_version": "1.8.2",
            "ea_boot_id": "eaboot-synth-prod-001",
            "ea_chart_id": 555111,
            "single_instance_locked": True,
            "storage_fail_closed": False,
            "heartbeat_seq": 77,
            "session_id": "",
            "active_grant_id": "",
            "heartbeat_utc": now.isoformat(),
            "terminal_connected": connected,
            "trade_allowed": True,
            "expert_trade_allowed": False,
            "account_trade_mode": "DEMO",
            "account_margin_mode": "RETAIL_HEDGING",
            "masked_login": "******0000",
            "account_fingerprint": acct_fp,
            "broker_server": "MetaQuotes-Demo",
            "terminal_identity": term_id,
            "currency": "USD",
            "balance": 1000000.0,
            "equity": 1000000.0,
            "floating_pnl": 0.0,
            "credit": 0.0,
            "margin_used": 0.0,
            "free_margin": 1000000.0,
            "margin_level": 0.0,
            "leverage": 100,
            "symbol": "XAUUSD",
            "bid": bid,
            "ask": ask,
            "spread_points": spread_pts,
            "quote_time_msc": int(raw_q_dt.timestamp() * 1000),
            "quote_time_utc": raw_q_dt.isoformat(),
            "open_positions": [],
            "pending_orders": [],
            "recent_deals": [],
            "emergency_stop_active": False,
            "uncertain_quarantine_active": False,
        }
        (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(hb), encoding="utf-8")

    # Persist authorized winter-only policy strictly inside isolated tmp_path
    store = WinterClockPolicyAuthorizationStore(storage.root)
    active_pol = WinterBoundedMappingPolicy(
        account_fingerprint_exact=fp,
        terminal_identity_exact=term,
        activated_at_utc=(now - timedelta(seconds=60)).isoformat(),
        activated_in_production=True,
    )
    store.save_authorized_state(policy=active_pol, operator_approval_note="synthetic phase D test activation")

    # 1. Clean active-market pass: 10/10 clock checks, 9/9 pre-grant gates, Gate #9 STILL blocked, summer unverified!
    _write_wc(age_sec=10.0)
    _write_hb(quote_age_sec=1.5, spread_pts=23)
    ok_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    ci = ok_snap["clock_integrity"]
    assert ci["gate_passed"] is True
    assert ci["passed_count"] == 10
    assert ci["total_checks"] == 10
    assert ci["blocked_count"] == 0
    assert ci["forward_only_winter_policy_active"] is True
    assert ci["summer_utc_plus_3_empirically_verified"] is False
    assert ci["quarantined_samples_count"] == 2721
    assert ci["live_ea_feed"]["normalized_utc_active"] is True
    assert ci["live_ea_feed"]["normalized_quote_utc"] is not None
    assert ci["live_ea_feed"]["contract_metadata_fresh"] is True
    assert ci["live_ea_feed"]["spread_within_entry_limit"] is True
    assert ok_snap["phase18_readiness"]["pre_grant_gates_passed_count"] == 9
    assert ok_snap["phase18_readiness"]["ready_for_controlled_smoke_test_request"] is True
    assert ok_snap["phase18_readiness"]["checks"]["9_valid_session_grant_issuable"] is False
    assert ok_snap["grants"]["active_count"] == 0

    # 1b. Normal fresh quote aged 4.5s (2.0s < age <= 10.0s, zero future lead) MUST still pass Check #4 & Check #7!
    _write_hb(quote_age_sec=4.5, spread_pts=23)
    age45_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert age45_snap["clock_integrity"]["gate_passed"] is True
    assert age45_snap["clock_integrity"]["passed_count"] == 10
    assert age45_snap["clock_integrity"]["checks"]["4_utc_mapping_and_lead_verified"] is True
    assert age45_snap["clock_integrity"]["checks"]["7_quote_freshness_verified"] is True
    assert age45_snap["phase18_readiness"]["pre_grant_gates_passed_count"] == 9

    # 2. Excessive live spread (175 pts = $1.75 > $0.80 cap): contract metadata fresh, BUT spread ineligible -> Gate #3 FAILS CLOSED!
    _write_hb(quote_age_sec=1.5, spread_pts=175)
    wide_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert wide_snap["clock_integrity"]["live_ea_feed"]["contract_metadata_fresh"] is True
    assert wide_snap["clock_integrity"]["live_ea_feed"]["spread_within_entry_limit"] is False
    assert wide_snap["clock_integrity"]["checks"]["8_spread_and_contract_metadata_verified"] is False
    assert wide_snap["clock_integrity"]["gate_passed"] is False
    assert wide_snap["phase18_readiness"]["checks"]["3_clock_and_market_data_verified"] is False

    # 3. Stale quote (25s > 10s limit) -> FAILS CLOSED!
    _write_hb(quote_age_sec=25.0, spread_pts=23)
    stale_q = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert stale_q["clock_integrity"]["gate_passed"] is False
    assert "stale_observation_rejected" in stale_q["clock_integrity"]["winter_policy_evaluation"]["blockers"]

    # 4. Expired NTP evidence (> 900s old) -> FAILS CLOSED!
    _write_wc(age_sec=1200.0)
    _write_hb(quote_age_sec=1.5, spread_pts=23)
    exp_ntp = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert exp_ntp["clock_integrity"]["gate_passed"] is False
    assert exp_ntp["clock_integrity"]["checks"]["1_windows_time_synchronized"] is False
    assert exp_ntp["clock_integrity"]["checks"]["2_independent_ntp_comparison_within_1s"] is False

    # 5. Account fingerprint mismatch -> FAILS CLOSED!
    _write_wc(age_sec=10.0)
    _write_hb(quote_age_sec=1.5, spread_pts=23, acct_fp="b" * 64)
    acct_drift = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert acct_drift["clock_integrity"]["gate_passed"] is False
    assert "account_fingerprint_mismatch" in acct_drift["clock_integrity"]["winter_policy_evaluation"]["blockers"]

    # 6. Terminal disconnect -> FAILS CLOSED!
    _write_hb(quote_age_sec=1.5, spread_pts=23, connected=False)
    disc_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert disc_snap["clock_integrity"]["gate_passed"] is False

    # 7. Unexpected UTC+3 (+10,800s) timestamp jump -> FAILS CLOSED!
    _write_hb(quote_age_sec=1.5, spread_pts=23, broker_offset_sec=10800)
    jump_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert jump_snap["clock_integrity"]["gate_passed"] is False
    assert "timestamp_convention_drift_possible_dst_jump_fail_closed" in jump_snap["clock_integrity"]["winter_policy_evaluation"]["blockers"]

    # 8. Safe deactivation & restart recovery -> FAILS CLOSED across reload!
    store.deactivate(reason="synthetic_test_cleanup")
    _write_hb(quote_age_sec=1.5, spread_pts=23)
    revoked_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert revoked_snap["clock_integrity"]["gate_passed"] is False
    assert revoked_snap["clock_integrity"]["live_ea_feed"]["normalized_utc_active"] is False


def test_v192_post_trade_feedback_isolates_manually_intervened_infrastructure_smoke_test(tmp_path: Path):
    """Phase E: Verify all 11 journal fields and strict isolation of manually intervened infrastructure-test trade."""
    storage = ResearchStorage(tmp_path / "data")
    journal = TradeJournalStore(storage)
    now_iso = datetime.now(timezone.utc).isoformat()

    opened = journal.open_entry(
        session_id="sess-v192-smoke-sim",
        intent_id="int-v192-smoke-001",
        symbol="XAUUSD",
        record_class=ExecutionRecordClass.NATIVE_DEMO_FILL,
        before_entry=BeforeEntryRecord(
            strategy_version="infrastructure-smoke-test-v1.9.2",
            signal_id="sig-v192-smoke-001",
            research_references=["runbook:DEMO_EXECUTION_RUNBOOK"],
            market_conditions={"spread_points": 15, "clock_verified": True},
            entry_rationale="Controlled single-intent infrastructure test (not autonomous strategy alpha).",
            indicator_values={"close": 3585.46},
            intended_direction="BUY",
            planned_entry=3585.61,
            stop_loss=3570.61,
            take_profit=3600.61,
            planned_risk_cash=15.15,
            intended_volume=0.01,
            estimated_costs_cash=0.15,
            risk_decision={"approved": True, "risk_ceiling_pct": 0.25},
            recorded_at_utc=now_iso,
        ),
        during_position=DuringPositionRecord(),
    )

    # Record all 5 broker execution IDs, entry timestamp, protective stop, manual edit & execution anomaly
    mid = journal.update_during_position(
        opened.journal_id,
        position_ticket=910001,
        position_identifier=610001,
        deal_position_id=610001,
        order_ticket=810001,
        deal_ticket=710001,
        entry_timestamp_utc=now_iso,
        actual_execution_price=3585.65,
        executed_volume=0.01,
        protective_stop_status="manually_moved_to_breakeven",
        manual_modification={"action": "MANUAL_STOP_MODIFICATION", "new_sl": 3585.65},
        execution_anomaly="minor_entry_slippage_0.04",
    )
    assert mid.during_position.position_identifier == 610001
    assert mid.during_position.deal_position_id == 610001
    assert mid.during_position.order_ticket == 810001
    assert mid.during_position.deal_ticket == 710001
    assert mid.during_position.entry_timestamp_utc == now_iso
    assert "minor_entry_slippage_0.04" in mid.during_position.execution_anomalies

    # Close with unknown broker commission (`None`) + manual close + infrastructure_test_trade=True
    closed = journal.close_entry(
        opened.journal_id,
        actual_closing_price=3585.80,
        gross_realized_pnl=0.15,
        net_realized_pnl=0.15,
        spread_cost_cash=0.15,
        commission_cash=None,  # Explicitly unknown -> commission_available=False (never fabricated!)
        broker_fee_cash=None,
        swap_financing_cash=0.0,
        holding_duration_seconds=95.0,
        exit_reason=ExitOutcomeClass.MANUAL_CLOSE,
        manual_intervention_status=True,
        infrastructure_test_trade=True,
        strategy_observations=["Infrastructure plumbing verified; excluded from strategy alpha metrics."],
        evidence_quality="verified_observed",
        clock_integrity_ok=True,
        data_quality_ok=True,
        infrastructure_fault=False,
    )

    assert closed.after_exit is not None
    assert closed.after_exit.commission_available is False
    assert closed.after_exit.infrastructure_test_trade is True
    assert closed.after_exit.manual_intervention_status is True
    assert closed.after_exit.failure_category is TradeFailureCategory.MANUAL_INTERVENTION
    assert closed.memory_eligible is False
    assert "infrastructure_test_trade_excluded_from_strategy_performance" in closed.memory_ineligibility_reasons
    assert "manual_intervention_override_separated_from_strategy_evidence" in closed.memory_ineligibility_reasons

    # Must NEVER contaminate `native_demo_pure_ai` performance bucket!
    perf = journal.summarize_separated_performance()
    assert perf["native_demo_pure_ai"]["trade_count"] == 0
    assert perf["native_demo_infrastructure_test"]["trade_count"] == 1

    # 5-agent deterministic post-trade review MUST keep proposal_eligible=False & can_auto_promote=False
    review = run_deterministic_five_agent_post_trade_review(
        entry=closed,
        closed_history=[closed],
        mtf_context={"multi_timeframe_alignment": "unavailable"},
    )
    assert review["external_requests_used"] == 0
    assert review["brief"]["infrastructure_test_trade"] is True
    assert review["agents"]["strategy_researcher"]["proposal_eligible"] is False
    assert review["agents"]["strategy_researcher"]["can_auto_promote"] is False
    assert review["agents"]["research_coordinator"]["memory_admission_decision"] == "quarantine_ineligible"

    # AntiOverreactionPolicy MUST exclude infrastructure-test trades even if 10 occurred
    gate = AntiOverreactionPolicy.evaluate_proposal_eligibility(
        closed_entries=[closed] * 10,
        proposed_action="bounded_research_proposal",
    )
    assert gate["allowed"] is False
