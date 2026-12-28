"""Phase 17.1 Comprehensive Offline Tests for CONFLUENCE AI V1.8 MT5 Trading Laboratory.

Covers:
- Account isolation, official ACCOUNT_TRADE_MODE verification, switching, race mitigation, allocation cap
- Deterministic risk management, multiple balances, flooring, FX, stops/freeze, margin, breakers, prohibited flags
- Isolated demo execution gateway, HMAC signing, local file IPC, idempotency, partial fills, rejections,
  timeout quarantine (no blind retry), disconnects, restarts, netting/hedging, human intervention precedence
- Emergency controls, safe shutdown, and preservation of MT5ReadOnlyAdapter read-only invariant
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.adapters.mt5_readonly import FORBIDDEN_TRADING_MT5_CALLS, MT5ReadOnlyAdapter
from engine.execution.account import (
    AccountIdentityMonitor,
    AccountMarginMode,
    AccountTradeMode,
    compute_equity_allocation,
    mask_login,
    snapshot_from_raw_account,
)
from engine.execution.bridge_protocol import (
    BridgeAck,
    LocalBridgeFilesystem,
    build_signed_command,
    generate_bridge_secret,
)
from engine.execution.dual_engine import DualEngineCoordinator, FrozenStrategyAssignmentError
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoGrantError, DemoSessionGrantStore, compute_fingerprint
from engine.execution.intervention import (
    BrokerPositionState,
    ExitOutcomeClass,
    PositionOwnershipRegistry,
)
from engine.execution.modes import OperatingMode, OperatingModeMachine, SystemStatusBadge, derive_status_badge
from engine.execution.risk_gate import (
    BrokerSymbolSpec,
    DemoRiskConfig,
    SessionRiskLedger,
    compute_breakeven_levels,
    evaluate_demo_entry_risk,
)
from engine.storage import ResearchStorage


def _make_demo_account(
    *,
    login: int = 50123456,
    server: str = "Broker-Demo01",
    trade_mode_int: int = 0,
    margin_mode_int: int = 2,
    currency: str = "USD",
    equity: float = 10000.0,
    free_margin: float = 9500.0,
    connected: bool = True,
    terminal_identity: str = "C:\\MT5_Demo_Terminal",
    age_seconds: float = 0.0,
):
    snap_time = (datetime.now(timezone.utc) - timedelta(seconds=age_seconds)).isoformat()
    return snapshot_from_raw_account(
        login=login,
        server=server,
        trade_mode_int=trade_mode_int,
        margin_mode_int=margin_mode_int,
        currency=currency,
        balance=equity,
        equity=equity,
        floating_pnl=0.0,
        credit=0.0,
        margin_used=max(0.0, equity - free_margin),
        free_margin=free_margin,
        margin_level=1000.0 if free_margin > 0 else 0.0,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=True,
        connected=connected,
        terminal_identity=terminal_identity,
        snapshot_utc=snap_time,
    )


def _xau_spec(
    *,
    account_currency: str = "USD",
    fx: float = 1.0,
    stops_level_points: int = 10,
    freeze_level_points: int = 0,
) -> BrokerSymbolSpec:
    return BrokerSymbolSpec(
        symbol="XAUUSD",
        digits=2,
        point=0.01,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=round(100.0 * 0.01 * fx, 6),
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        stops_level_points=stops_level_points,
        freeze_level_points=freeze_level_points,
        currency_profit="USD",
        account_currency=account_currency,
        profit_to_account_fx=fx,
        commission_per_lot_round_turn=7.0,
        slippage_points_each_way=5.0,
    )


def _setup_authorized_gateway(tmp_path: Path, *, account=None, risk_cfg=None, max_entries: int = 5):
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    acct = account or _make_demo_account()
    secret = generate_bridge_secret()
    transport = MockBrokerTransport(account=acct, secret=secret, bid=2650.00, ask=2650.20)
    grants = DemoSessionGrantStore(storage, boot_id="boot-test-1")
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    monitor.observe(acct)

    rc = risk_cfg or DemoRiskConfig(
        risk_per_position_pct=0.50,
        allocated_strategy_budget_usd=10000.0,
        max_spread_price=0.80,
    )
    strat_fp = compute_fingerprint({"strategy": "ma20_60_protected_v2", "symbol": "XAUUSD"})
    risk_fp = compute_fingerprint(rc.model_dump())

    grant = grants.issue(
        session_id="sess-test-1",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="ma20-60-protected-v2",
        strategy_fingerprint=strat_fp,
        risk_config_fingerprint=risk_fp,
        equity_allocation_usd=rc.allocated_strategy_budget_usd,
        duration_seconds=3600,
        max_positions=1,
        max_entries=max_entries,
        permitted_actions=["market_buy", "market_sell", "modify_sl", "modify_tp", "close_position", "partial_close"],
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    mode_machine.transition(
        OperatingMode.MT5_DEMO,
        reason="authorized_offline_mock_test",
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
        magic_number=180001,
    )
    ledger = SessionRiskLedger(
        daily_anchor_equity=acct.equity,
        weekly_anchor_equity=acct.equity,
        session_peak_equity=acct.equity,
    )
    return storage, gw, transport, grants, ownership, mode_machine, monitor, grant, rc, strat_fp, risk_fp, ledger


# ---------------------------------------------------------------------------
# 1. Account Isolation & Operating Mode Tests
# ---------------------------------------------------------------------------


def test_account_mode_uses_official_enum_never_server_name_substring():
    """Server named 'Super-Demo-Server' with ACCOUNT_TRADE_MODE_REAL (2) MUST be treated as REAL."""
    sneaky_real = _make_demo_account(server="Super-Demo-Server-Fake", trade_mode_int=2)
    assert sneaky_real.trade_mode is AccountTradeMode.REAL
    assert sneaky_real.is_authoritatively_demo is False
    assert mask_login(50123456) == "****3456"

    contest = _make_demo_account(trade_mode_int=1)
    unknown = _make_demo_account(trade_mode_int=99)
    assert contest.trade_mode is AccountTradeMode.CONTEST
    assert contest.is_authoritatively_demo is False
    assert unknown.trade_mode is AccountTradeMode.UNKNOWN
    assert unknown.is_authoritatively_demo is False


def test_ui_mode_selection_alone_cannot_enter_mt5_demo():
    machine = OperatingModeMachine()
    assert machine.current_mode is OperatingMode.HISTORICAL_RESEARCH
    with pytest.raises(PermissionError, match="DemoSessionGrant"):
        machine.transition(
            OperatingMode.MT5_DEMO,
            reason="ui_click_without_grant",
            is_verified_demo_account=True,
            has_valid_demo_grant=False,
            clock_verified=True,
        )
    with pytest.raises(PermissionError, match="clock integrity"):
        machine.transition(
            OperatingMode.MT5_DEMO,
            reason="clock_quarantined",
            is_verified_demo_account=True,
            has_valid_demo_grant=True,
            clock_verified=False,
            grant_id="dgrant-1",
        )


def test_real_contest_and_unknown_accounts_cannot_receive_grant_or_execute(tmp_path):
    storage = ResearchStorage(tmp_path)
    grants = DemoSessionGrantStore(storage)
    for bad_mode in (1, 2, 99):
        acct = _make_demo_account(trade_mode_int=bad_mode)
        with pytest.raises(DemoGrantError):
            grants.issue(
                session_id="s1",
                account=acct,
                authorized_symbol="XAUUSD",
                strategy_version="v1",
                strategy_fingerprint="a" * 64,
                risk_config_fingerprint="b" * 64,
                equity_allocation_usd=5000.0,
                clock_verified=True,
                strategy_approved_for_demo=True,
            )


def test_account_switch_to_real_revokes_grants_cancels_queued_and_forces_readonly(tmp_path):
    storage, gw, transport, grants, _, mode_machine, _, grant, rc, strat_fp, risk_fp, ledger = _setup_authorized_gateway(tmp_path)
    # Switch connected account to REAL
    real_acct = _make_demo_account(login=99988877, server="Broker-Live01", trade_mode_int=2)
    transport.account = real_acct

    res = gw.submit_entry_intent(
        session_id="sess-test-1",
        grant_id=grant.grant_id,
        signal_id="sig-1",
        idempotency_key="idem-1",
        symbol="XAUUSD",
        side="BUY",
        strategy_version="ma20-60-protected-v2",
        strategy_fingerprint=strat_fp,
        risk_config=rc,
        risk_config_fingerprint=risk_fp,
        spec=_xau_spec(),
        ledger=ledger,
        bid=2650.0,
        ask=2650.2,
        stop_loss=2648.0,
        clock_verified=True,
    )
    assert res["ok"] is False
    assert mode_machine.current_mode is OperatingMode.REAL_ACCOUNT_READ_ONLY
    assert grants.get(grant.grant_id).status == "revoked"
    assert len(transport.dispatched_commands) == 0


def test_account_switch_race_mid_flight_caught_by_ea_forces_readonly(tmp_path):
    _, gw, transport, grants, _, mode_machine, _, grant, rc, strat_fp, risk_fp, ledger = _setup_authorized_gateway(tmp_path)
    transport.next_outcome_override = "switch_to_real_mid_flight"

    res = gw.submit_entry_intent(
        session_id="sess-test-1",
        grant_id=grant.grant_id,
        signal_id="sig-race",
        idempotency_key="idem-race",
        symbol="XAUUSD",
        side="BUY",
        strategy_version="ma20-60-protected-v2",
        strategy_fingerprint=strat_fp,
        risk_config=rc,
        risk_config_fingerprint=risk_fp,
        spec=_xau_spec(),
        ledger=ledger,
        bid=2650.0,
        ask=2650.2,
        stop_loss=2648.0,
        clock_verified=True,
    )
    assert res["ok"] is False
    assert res["status"] == "account_mode_rejected"
    assert mode_machine.current_mode is OperatingMode.REAL_ACCOUNT_READ_ONLY
    assert grants.get(grant.grant_id).status == "revoked"


def test_grant_expiration_different_terminal_and_process_restart_block_execution(tmp_path):
    storage = ResearchStorage(tmp_path)
    acct = _make_demo_account()
    grants = DemoSessionGrantStore(storage, boot_id="boot-A")
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    expired_grant = grants.issue(
        session_id="s1",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="v1",
        strategy_fingerprint="a" * 64,
        risk_config_fingerprint="b" * 64,
        equity_allocation_usd=5000.0,
        duration_seconds=300,
        clock_verified=True,
        strategy_approved_for_demo=True,
        now_utc=past,
    )
    with pytest.raises(DemoGrantError, match="expired"):
        grants.validate_for_mutation(
            grant_id=expired_grant.grant_id,
            session_id="s1",
            account=acct,
            symbol="XAUUSD",
            action="market_buy",
            strategy_fingerprint="a" * 64,
            risk_config_fingerprint="b" * 64,
        )

    # Fresh active grant under boot-A
    active_grant = grants.issue(
        session_id="s1",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="v1",
        strategy_fingerprint="a" * 64,
        risk_config_fingerprint="b" * 64,
        equity_allocation_usd=5000.0,
        duration_seconds=3600,
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    # Different terminal identity rejected
    other_term_acct = _make_demo_account(terminal_identity="C:\\Different_MT5_Terminal")
    with pytest.raises(DemoGrantError, match="fingerprint mismatch"):
        grants.validate_for_mutation(
            grant_id=active_grant.grant_id,
            session_id="s1",
            account=other_term_acct,
            symbol="XAUUSD",
            action="market_buy",
            strategy_fingerprint="a" * 64,
            risk_config_fingerprint="b" * 64,
        )

    # Reissue under boot-A, then simulate restart (boot-B) -> invalidated!
    g2 = grants.issue(
        session_id="s1",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version="v1",
        strategy_fingerprint="a" * 64,
        risk_config_fingerprint="b" * 64,
        equity_allocation_usd=5000.0,
        duration_seconds=3600,
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    restarted_store = DemoSessionGrantStore(storage, boot_id="boot-B")
    with pytest.raises(DemoGrantError, match="previous process lifetime"):
        restarted_store.validate_for_mutation(
            grant_id=g2.grant_id,
            session_id="s1",
            account=acct,
            symbol="XAUUSD",
            action="market_buy",
            strategy_fingerprint="a" * 64,
            risk_config_fingerprint="b" * 64,
        )


def test_million_dollar_demo_balance_capped_by_operator_allocation():
    alloc = compute_equity_allocation(
        broker_equity=1_000_000.0,
        allocated_strategy_budget=10_000.0,
        risk_per_trade_pct=0.50,
        aggregate_risk_cap_pct=1.0,
    )
    assert alloc.capped_by_allocation is True
    assert alloc.effective_risk_capital == 10_000.0
    assert alloc.planned_cash_risk_per_trade == 50.0
    assert alloc.remaining_permitted_exposure == 100.0


# ---------------------------------------------------------------------------
# 2. Risk Management Tests
# ---------------------------------------------------------------------------


def test_risk_sizing_across_balances_never_rounds_up_to_min_lot():
    spec = _xau_spec()
    rc = DemoRiskConfig(risk_per_position_pct=0.50, allocated_strategy_budget_usd=100000.0)
    # $100 account -> $0.50 budget; min 0.01 lot loss ~$2.37 -> MUST reject, never round up!
    small_acct = _make_demo_account(equity=100.0, free_margin=100.0)
    small_ledger = SessionRiskLedger(daily_anchor_equity=100.0, weekly_anchor_equity=100.0, session_peak_equity=100.0)
    dec_small = evaluate_demo_entry_risk(
        config=rc,
        spec=spec,
        account=small_acct,
        ledger=small_ledger,
        side="BUY",
        bid=2650.00,
        ask=2650.20,
        stop_loss=2648.25,
    )
    assert dec_small.approved is False
    assert dec_small.decision_code == "NO_TRADE_INSUFFICIENT_RISK_BUDGET"

    # $10,000 account -> $50 budget -> 0.23 lots (exact non-double-counted loss/lot:
    # BUY entry ask 2650.20 + $0.05 slip = 2650.25 -> SL exit bid 2648.25 - $0.05 slip = 2648.20
    # => $2.05 * $100 = $205 price loss (spread already in ask-SL) + $7 comm = $212/lot; 50 / 212 = 0.2358 -> 0.23)
    acct_10k = _make_demo_account(equity=10000.0, free_margin=9500.0)
    ledger_10k = SessionRiskLedger(daily_anchor_equity=10000.0, weekly_anchor_equity=10000.0, session_peak_equity=10000.0)
    dec_10k = evaluate_demo_entry_risk(
        config=rc,
        spec=spec,
        account=acct_10k,
        ledger=ledger_10k,
        side="BUY",
        bid=2650.00,
        ask=2650.20,
        stop_loss=2648.25,
    )
    assert dec_10k.approved is True
    assert dec_10k.approved_volume == 0.23
    assert dec_10k.estimated_loss_per_lot == 212.0
    assert dec_10k.planned_cash_risk <= 50.0
    assert dec_10k.cost_adjusted_breakeven_price > dec_10k.entry_breakeven_price


def test_risk_rejects_fx_mismatch_stale_snapshot_margin_stops_breakers_and_prohibited():
    spec_eur = _xau_spec(account_currency="EUR", fx=0.92)
    acct_eur = _make_demo_account(currency="EUR", equity=5000.0, free_margin=4500.0)
    ledger = SessionRiskLedger(daily_anchor_equity=5000.0, weekly_anchor_equity=5000.0, session_peak_equity=5000.0)
    rc = DemoRiskConfig(risk_per_position_pct=0.50, allocated_strategy_budget_usd=5000.0)

    # Valid EUR conversion
    ok_eur = evaluate_demo_entry_risk(
        config=rc, spec=spec_eur, account=acct_eur, ledger=ledger,
        side="SELL", bid=2650.00, ask=2650.20, stop_loss=2652.00,
    )
    assert ok_eur.approved is True

    # Stale snapshot rejected
    stale = _make_demo_account(currency="EUR", equity=5000.0, age_seconds=45.0)
    dec_stale = evaluate_demo_entry_risk(
        config=rc, spec=spec_eur, account=stale, ledger=ledger,
        side="BUY", bid=2650.0, ask=2650.2, stop_loss=2647.0,
    )
    assert dec_stale.decision_code == "NO_TRADE_STALE_EQUITY_SNAPSHOT"

    # Insufficient margin rejected
    low_margin = _make_demo_account(currency="EUR", equity=5000.0, free_margin=5.0)
    dec_margin = evaluate_demo_entry_risk(
        config=rc, spec=spec_eur, account=low_margin, ledger=ledger,
        side="BUY", bid=2650.0, ask=2650.2, stop_loss=2647.0,
    )
    assert dec_margin.decision_code == "NO_TRADE_INSUFFICIENT_MARGIN"

    # Invalid stop inside broker stops_level
    strict_spec = _xau_spec(account_currency="EUR", fx=0.92, stops_level_points=500)
    dec_stop = evaluate_demo_entry_risk(
        config=rc, spec=strict_spec, account=acct_eur, ledger=ledger,
        side="BUY", bid=2650.0, ask=2650.2, stop_loss=2649.0,
    )
    assert dec_stop.decision_code == "NO_TRADE_STOP_BELOW_BROKER_STOPS_LEVEL"

    # Daily, weekly, peak DD, consecutive loss circuit breakers
    daily_hit = SessionRiskLedger(daily_anchor_equity=5200.0, weekly_anchor_equity=5200.0, session_peak_equity=5200.0)
    assert evaluate_demo_entry_risk(
        config=rc, spec=spec_eur, account=acct_eur, ledger=daily_hit,
        side="BUY", bid=2650.0, ask=2650.2, stop_loss=2647.0,
    ).decision_code == "NO_TRADE_DAILY_LOSS_LIMIT"

    consec_hit = SessionRiskLedger(
        daily_anchor_equity=5000.0, weekly_anchor_equity=5000.0, session_peak_equity=5000.0, consecutive_losses=3
    )
    assert evaluate_demo_entry_risk(
        config=rc, spec=spec_eur, account=acct_eur, ledger=consec_hit,
        side="BUY", bid=2650.0, ask=2650.2, stop_loss=2647.0,
    ).decision_code == "NO_TRADE_CONSECUTIVE_LOSS_LIMIT"

    # >1% ordinary demo risk rejected by config validator; stress mode rejected in demo evaluation
    with pytest.raises(ValueError, match="ordinary cap"):
        DemoRiskConfig(risk_per_position_pct=5.0, isolated_historical_stress_mode=False)

    stress_rc = DemoRiskConfig(risk_per_position_pct=5.0, aggregate_open_risk_pct=5.0, isolated_historical_stress_mode=True)
    assert evaluate_demo_entry_risk(
        config=stress_rc, spec=spec_eur, account=acct_eur, ledger=ledger,
        side="BUY", bid=2650.0, ask=2650.2, stop_loss=2647.0,
    ).decision_code == "NO_TRADE_STRESS_MODE_FORBIDDEN_IN_DEMO"

    # Prohibited behavior raises ValueError
    with pytest.raises(ValueError, match="PROHIBITED RISK BEHAVIOR"):
        evaluate_demo_entry_risk(
            config=rc, spec=spec_eur, account=acct_eur, ledger=ledger,
            side="BUY", bid=2650.0, ask=2650.2, stop_loss=2647.0,
            prohibited_flags={"martingale": True},
        )


# ---------------------------------------------------------------------------
# 3. Execution, Idempotency, Partial Fill, Timeout Quarantine, Netting & Human Intervention
# ---------------------------------------------------------------------------


def test_execution_long_short_duplicates_partial_rejected_timeout_and_reconcile(tmp_path):
    _, gw, transport, _, ownership, _, _, grant, rc, strat_fp, risk_fp, ledger = _setup_authorized_gateway(tmp_path, max_entries=10)
    spec = _xau_spec()

    # Long entry fills cleanly
    r1 = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-long-1", idempotency_key="idem-1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r1["ok"] is True
    assert r1["status"] == "filled"
    t1 = r1["position_ticket"]

    # Duplicate signal blocked immediately
    r_dup_sig = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-long-1", idempotency_key="idem-2",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r_dup_sig["ok"] is False
    assert r_dup_sig["decision_code"] == "BLOCKED_DUPLICATE_OR_CONSUMED_SIGNAL"

    # Duplicate idempotency key blocked
    r_dup_key = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-short-2", idempotency_key="idem-1",
        symbol="XAUUSD", side="SELL", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2652.0, clock_verified=True,
    )
    assert r_dup_key["decision_code"] == "BLOCKED_DUPLICATE_IDEMPOTENCY_KEY"

    # Close position via authorized AI mutation
    close_res = gw.submit_position_mutation(
        session_id="sess-test-1", grant_id=grant.grant_id, position_ticket=t1, action="close_position",
        symbol="XAUUSD", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config_fingerprint=risk_fp,
    )
    assert close_res["ok"] is True

    # Partial fill on short entry
    transport.next_outcome_override = "partial_fill"
    r_partial = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-short-partial", idempotency_key="idem-3",
        symbol="XAUUSD", side="SELL", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2652.0, clock_verified=True,
    )
    assert r_partial["ok"] is True
    assert r_partial["status"] == "partial_fill"
    assert r_partial["ack"]["executed_volume"] < r_partial["ack"]["requested_volume"]

    # Rejected order
    transport.next_outcome_override = "rejected"
    r_rej = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-rej", idempotency_key="idem-4",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r_rej["ok"] is False
    assert r_rej["status"] == "rejected"

    # Timeout -> UNKNOWN_OUTCOME_QUARANTINED blocks all subsequent entries until reconciled!
    transport.next_outcome_override = "timeout"
    r_to = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-timeout", idempotency_key="idem-5",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r_to["status"] == "unknown_outcome_quarantined"
    assert gw.unknown_outcome_quarantined is True

    r_blocked_after_to = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-after-to", idempotency_key="idem-6",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r_blocked_after_to["decision_code"] == "BLOCKED_UNKNOWN_OUTCOME_QUARANTINE"

    # Reconcile uncertain intent explicitly
    gw.resolve_unknown_outcome_quarantine(
        intent_id=r_to["intent_id"],
        broker_confirmed_filled=False,
        operator_note="Checked MT5 deal history; order never reached broker.",
    )
    assert gw.unknown_outcome_quarantined is False


def test_human_intervention_precedence_stop_removal_and_netting_collision(tmp_path):
    _, gw, transport, _, ownership, _, _, grant, rc, strat_fp, risk_fp, ledger = _setup_authorized_gateway(tmp_path, max_entries=5)
    spec = _xau_spec()

    # Open AI position
    r1 = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-human-1", idempotency_key="idem-h1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    ticket = r1["position_ticket"]

    # Human moves SL to breakeven in MT5 directly
    transport.simulate_human_modify_sl(ticket, 2650.20)
    rec = gw.check_account_and_reconcile()
    interventions = rec["reconciliation"]["detected_interventions"]
    assert len(interventions) == 1
    assert interventions[0]["intervention_type"] == ExitOutcomeClass.MANUAL_STOP_MODIFICATION.value
    assert interventions[0]["moved_to_breakeven"] is True

    # AI tries to modify SL -> BLOCKED because human took over!
    ai_mod = gw.submit_position_mutation(
        session_id="sess-test-1", grant_id=grant.grant_id, position_ticket=ticket, action="modify_sl",
        symbol="XAUUSD", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config_fingerprint=risk_fp, new_stop_loss=2649.0,
    )
    assert ai_mod["ok"] is False
    assert ai_mod["status"] == "blocked_human_takeover_or_unmanaged"

    # Human removes protective stop -> new AI entries suspended without touching position!
    transport.simulate_human_modify_sl(ticket, 0.0)
    rec2 = gw.check_account_and_reconcile()
    assert rec2["reconciliation"]["new_entries_suspended_reason"] is not None
    r_susp = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-human-2", idempotency_key="idem-h2",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=spec, ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r_susp["decision_code"] == "BLOCKED_MANUAL_INTERVENTION_SUSPENSION"

    # Human manually closes position -> signal remains locked & cannot be reopened!
    ownership.clear_new_entries_suspension()
    transport.simulate_human_manual_close(ticket, close_price=2651.50, profit=25.0)
    rec3 = gw.check_account_and_reconcile()
    assert ownership.get_position(ticket).exit_outcome is ExitOutcomeClass.MANUAL_CLOSE
    assert ownership.is_signal_consumed("sig-human-1") is True

    # Netting mode collision blocks AI merging into manual exposure
    netting_acct = _make_demo_account(margin_mode_int=0)  # RETAIL_NETTING
    manual_pos = BrokerPositionState(
        position_ticket=777777, symbol="XAUUSD", side="BUY", magic_number=0,
        volume=0.05, entry_price=2650.0, current_price=2650.5,
    )
    blocked, msg = ownership.check_netting_collision(
        symbol="XAUUSD",
        margin_mode=netting_acct.margin_mode,
        broker_positions=[manual_pos],
        ai_magic_number=180001,
    )
    assert blocked is True
    assert "NETTING COLLISION" in msg


# ---------------------------------------------------------------------------
# 4. Emergency Stop, Local IPC HMAC Signing & Read-Only Adapter Preservation
# ---------------------------------------------------------------------------


def test_emergency_stop_halts_new_entries_without_auto_liquidating_positions(tmp_path):
    _, gw, transport, grants, _, mode_machine, _, grant, rc, strat_fp, risk_fp, ledger = _setup_authorized_gateway(tmp_path)
    r1 = gw.submit_entry_intent(
        session_id="sess-test-1", grant_id=grant.grant_id, signal_id="sig-es-1", idempotency_key="idem-es1",
        symbol="XAUUSD", side="BUY", strategy_version="ma20-60-protected-v2", strategy_fingerprint=strat_fp,
        risk_config=rc, risk_config_fingerprint=risk_fp, spec=_xau_spec(), ledger=ledger,
        bid=2650.0, ask=2650.2, stop_loss=2648.0, clock_verified=True,
    )
    assert r1["ok"] is True
    assert len(transport.positions) == 1

    es = gw.emergency_stop(reason="operator_panic_button")
    assert es["emergency_stop_active"] is True
    assert es["grants_revoked"] == 1
    assert es["positions_auto_liquidated"] == 0
    assert len(transport.positions) == 1  # Position NOT auto-liquidated!
    assert mode_machine.current_mode is OperatingMode.HISTORICAL_RESEARCH
    assert grants.active_grants() == []


def test_local_bridge_hmac_signing_and_filesystem_ipc(tmp_path):
    secret = generate_bridge_secret()
    env = build_signed_command(
        command_id="cmd-12345678",
        intent_id="int-12345678",
        session_id="sess-1",
        grant_id="dgrant-1",
        action="market_buy",
        symbol="XAUUSD",
        expected_account_fingerprint="a" * 64,
        magic_number=180001,
        strategy_version="ma20-60-protected-v2",
        secret=secret,
        volume=0.01,
        stop_loss=2645.0,
        take_profit=2660.0,
    )
    assert env.verify_hmac(secret) is True
    assert env.verify_hmac("wrong-secret-0123456789") is False

    fs = LocalBridgeFilesystem(tmp_path / "bridge")
    cmd_file = fs.write_command(env)
    assert cmd_file.is_file()
    assert "hmac_sha256=" in cmd_file.read_text(encoding="utf-8")


def test_mt5_readonly_adapter_remains_strictly_read_only():
    class DummyMt5:
        def order_send(self, *args, **kwargs):
            raise AssertionError("MUST NEVER BE CALLED")

    adapter = MT5ReadOnlyAdapter(mt5_module=DummyMt5())
    assert adapter.READ_ONLY_ONLY is True
    assert "order_send" in FORBIDDEN_TRADING_MT5_CALLS
    with pytest.raises(PermissionError, match="Blocked unapproved MT5 call"):
        adapter._call("order_send", {})


def test_dual_engine_prevents_engine_b_from_mutating_frozen_strategy(tmp_path):
    storage = ResearchStorage(tmp_path)
    coord = DualEngineCoordinator(storage)
    coord.assign_frozen_strategy(
        strategy_version="ma20-60-protected-v2",
        strategy_fingerprint="f" * 64,
        symbol="XAUUSD",
        lifecycle_stage="DEMO_CANDIDATE",
        actor="operator",
    )
    with pytest.raises(FrozenStrategyAssignmentError):
        coord.assign_frozen_strategy(
            strategy_version="mutated-v3",
            strategy_fingerprint="e" * 64,
            symbol="XAUUSD",
            lifecycle_stage="PROPOSED",
            actor="engine_b",
        )
    sh = coord.graceful_shutdown("pc_power_off")
    assert sh["operating_mode"] == OperatingMode.HISTORICAL_RESEARCH.value
    st = coord.startup_reconcile()
    assert st["requires_fresh_authorization"] is True
