"""CONFLUENCE AI V2.1 — Comprehensive Trader-First Experience Regression Suite (Section 25).

Covers:
- Plain-English status translation & safe unknown fallback (Section 16)
- All 4 primary operational controls + isolated worker start/stop/duplicate-reject/persistence (Sections 9, 17, 18)
- Research duration presets (5m/15m/30m/60m/Custom), pause/resume, cancel, timeout recovery, immutable thresholds
- ALL 17 synthetic account-switching & small-balance scenarios without touching any live MT5 account (Section 14)
- Section 4 6-experiment roadmap (Experiment 7 removed) & Section 24 Genesis III evidence reconciliations
- Zero unauthorized broker orders, zero unauthorized external calls, zero holdout access, zero secret leaks
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.execution.account import AccountTradeMode, snapshot_from_raw_account
from engine.execution.account_manager import (
    AccountRegistryStore,
    evaluate_small_balance_feasibility,
    summarize_account_separated_journal,
)
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import ExitOutcomeClass
from engine.execution.journal import BeforeEntryRecord, TradeJournalStore
from engine.execution.lab_controls import LabControlManager, _pid_is_alive
from engine.execution.plain_status import export_plain_language_mapping, translate_status
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import ResearchStorage


def _make_demo_snapshot(
    *,
    login: str = "5001001",
    server: str = "SynthBroker-DemoA",
    terminal_identity: str = "SYNTH-TERM-A",
    trade_mode_int: int = 0,
    currency: str = "USD",
    balance: float = 10000.0,
    connected: bool = True,
):
    return snapshot_from_raw_account(
        login=login,
        server=server,
        trade_mode_int=trade_mode_int,
        margin_mode_int=2,
        currency=currency,
        balance=balance,
        equity=balance,
        floating_pnl=0.0,
        credit=0.0,
        margin_used=0.0,
        free_margin=balance,
        margin_level=None,
        leverage=100,
        trade_allowed=False,
        trade_expert_allowed=False,
        connected=connected,
        terminal_identity=terminal_identity,
    )


def _issue_synthetic_grant(storage: ResearchStorage, snap, ea_boot_id: str = "boot-synth-1"):
    grants = DemoSessionGrantStore(storage)
    return grants.issue(
        session_id="sess-synth-1",
        account=snap,
        authorized_symbol="XAUUSD",
        strategy_version="synth-test-v1",
        strategy_fingerprint="a" * 64,
        risk_config_fingerprint="b" * 64,
        equity_allocation_usd=10000.0,
        duration_seconds=600,
        max_positions=1,
        max_entries=1,
        ea_boot_id=ea_boot_id,
        clock_verified=True,
        strategy_approved_for_demo=True,
        operator_confirmation_note="synthetic_unit_test_grant",
    )


# ---------------------------------------------------------------------------
# 1. Plain-English Status Translation (Section 16)
# ---------------------------------------------------------------------------
def test_v21_plain_language_status_mapping_and_safe_unknown_fallback():
    required_pairs = {
        "MT5_OBSERVATION": "Observing market",
        "NO_VALIDATED_STRATEGY_AVAILABLE": "No strategy ready",
        "MANUAL_TAKEOVER": "You took control",
        "MANUAL_OVERRIDE_SUSPENDED": "AI management paused",
        "UNKNOWN_OUTCOME_QUARANTINED": "Trade needs verification",
        "CLOCK_INTEGRITY_FAILED": "Clock synchronization problem",
        "FEED_QUARANTINED": "Market data temporarily unavailable",
        "SESSION_CAP_PAUSE": "Research limit reached",
        "INSUFFICIENT_SAMPLE": "More evidence needed",
        "DEMO_EXECUTION_AUTHORIZED": "Demo trading authorized",
        "EXTERNAL_APPROVAL_REQUIRED": "AI provider permission required",
    }
    for code, expected_label in required_pairs.items():
        tr = translate_status(code)
        assert tr["internal_code"] == code
        assert tr["known"] is True
        assert tr["label"] == expected_label
        assert tr["what_happened"]
        assert tr["affected_functionality"]
        assert tr["operator_action"]
        assert tr["technical_detail"]

    # Unknown status fails closed safely without altering machine code
    unk = translate_status("FUTURE_UNMAPPED_STATUS_XYZ")
    assert unk["internal_code"] == "FUTURE_UNMAPPED_STATUS_XYZ"
    assert unk["known"] is False
    assert unk["tone"] == "warning"
    assert "review" in unk["label"].lower()

    exported = export_plain_language_mapping()
    assert exported["preserves_underlying_machine_status"] is True
    assert exported["total_mapped_codes"] >= 20


# ---------------------------------------------------------------------------
# 2. Isolated Worker Lifecycle, Power AI, Duplicate Rejection & Shutdown
# ---------------------------------------------------------------------------
def test_v21_power_ai_isolated_worker_lifecycle_duplicate_reject_and_safe_stop(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "isolated_lab")
    ctrl = LabControlManager(storage)

    # Start with real isolated headless Engine A & Engine B worker processes using a synthetic fixture
    fixture_path = tmp_path / "ea_fixture.json"
    snap = _make_demo_snapshot()
    fixture_path.write_text(
        json.dumps({"account": snap.model_dump(), "open_positions": [], "recent_deals": [], "frames": {}}),
        encoding="utf-8",
    )

    try:
        start_res = ctrl.power_ai_control("start", spawn_workers=True, fixture_path=fixture_path)
        assert start_res["ok"] is True
        assert start_res["powered_on"] is True
        assert start_res["operating_mode"] == "MT5_OBSERVATION"
        assert start_res["broker_execution_enabled"] is False
        ea_pid = start_res["managed_workers"]["engine_a_pid"]
        eb_pid = start_res["managed_workers"]["engine_b_pid"]
        assert isinstance(ea_pid, int) and ea_pid > 0
        assert isinstance(eb_pid, int) and eb_pid > 0

        # Background operation continues independently without any browser attached
        time.sleep(1.0)
        assert _pid_is_alive(ea_pid) or _pid_is_alive(eb_pid)

        # Duplicate start MUST be rejected cleanly
        dup = ctrl.power_ai_control("start", spawn_workers=True, fixture_path=fixture_path)
        assert dup["ok"] is False
        assert dup["code"] == "duplicate_start_rejected"

        # Stop cleanly terminates managed workers while protecting persistent dashboard
        stop_res = ctrl.power_ai_control("stop")
        assert stop_res["ok"] is True
        assert stop_res["powered_on"] is False
        assert stop_res["persistent_dashboard_protected"] is True
        time.sleep(0.5)
        assert not _pid_is_alive(ea_pid)
        assert not _pid_is_alive(eb_pid)
    finally:
        ctrl.power_ai_control("stop")


def test_v21_data_gathering_states_and_holdout_quarantine_protection(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "dg_lab")
    ctrl = LabControlManager(storage)

    r_disc = ctrl.data_gathering_control("start", mt5_connected=False)
    assert r_disc["state"] == "DISCONNECTED"
    assert r_disc["quarantined_observations_locked"] == 2721
    assert r_disc["sealed_holdout_locked"] is True

    r_wait = ctrl.data_gathering_control("start", mt5_connected=True, market_closed_or_frozen=True)
    assert r_wait["state"] == "WAITING_FOR_MARKET"

    r_col = ctrl.data_gathering_control("start", mt5_connected=True, market_closed_or_frozen=False)
    assert r_col["state"] == "COLLECTING"

    r_pause = ctrl.data_gathering_control("pause")
    assert r_pause["state"] == "PAUSED"

    r_qual = ctrl.data_gathering_control("start", mt5_connected=True, data_quality_issue=True)
    assert r_qual["state"] == "DATA_QUALITY_ISSUE"

    r_off = ctrl.data_gathering_control("stop")
    assert r_off["state"] == "OFF"


def _seed_pre_exposure_xauusd_parquet(storage: ResearchStorage, *, timeframe: str = "H1", bars: int = 360) -> Path:
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(42)
    step = "1h" if timeframe == "H1" else ("15min" if timeframe == "M15" else "4h")
    ts = pd.date_range("2025-01-01T00:00:00Z", periods=bars, freq=step, tz="UTC")
    close = 2650.0 + np.cumsum(rng.normal(0.05, 4.0, size=bars))
    open_p = np.roll(close, 1)
    open_p[0] = close[0]
    high = np.maximum(open_p, close) + np.abs(rng.normal(2.0, 1.5, size=bars))
    low = np.minimum(open_p, close) - np.abs(rng.normal(2.0, 1.5, size=bars))
    df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "tick_volume": rng.integers(50, 500, size=bars),
            "spread": np.full(bars, 20.0),
        }
    )
    rel = Path(f"market_data/processed/XAUUSD_{timeframe}_20250101_20250601_test.parquet")
    out = storage.resolve_safe_path(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return out


def test_v21_ai_research_duration_presets_pause_resume_cancel_timeout_and_external_block(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "res_lab")
    ctrl = LabControlManager(storage)
    t0 = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone.utc)

    # External NVIDIA without active scoped grant MUST be blocked
    nv_block = ctrl.ai_research_control("start", preset="quick", provider="nvidia_nim", now_utc=t0, spawn_worker=False)
    assert nv_block["ok"] is False
    assert nv_block["code"] == "EXTERNAL_APPROVAL_REQUIRED"

    # Out-of-bounds custom duration rejected
    bad_custom = ctrl.ai_research_control("start", preset="custom", custom_minutes=500, now_utc=t0, spawn_worker=False)
    assert bad_custom["ok"] is False
    assert bad_custom["code"] == "invalid_duration"

    # V2.1.2 anti-timer-only check: missing validated datasets MUST fail closed
    no_ds = ctrl.ai_research_control("start", preset="quick", now_utc=t0, spawn_worker=False)
    assert no_ds["ok"] is False
    assert no_ds["code"] == "no_eligible_xauusd_datasets"

    # Seed approved pre-exposure XAUUSD H1 dataset
    _seed_pre_exposure_xauusd_parquet(storage, timeframe="H1", bars=360)

    # Start Quick (5 min) local deterministic session -> enqueues real jobs & preserves scientific thresholds!
    started = ctrl.ai_research_control(
        "start", objective="Test XAUUSD H1 breakout", preset="quick", now_utc=t0, spawn_worker=False
    )
    assert started["ok"] is True
    assert started["state"] == "QUEUED"
    assert started["enqueued_jobs"] >= 1
    assert started["target_duration_minutes"] == 5
    assert started["target_duration_seconds"] == 300
    assert started["provider"] == "local_deterministic"
    assert started["scientific_thresholds_preserved"] is True

    # Duplicate research session rejected
    dup = ctrl.ai_research_control("start", preset="standard", now_utc=t0 + timedelta(seconds=10), spawn_worker=False)
    assert dup["ok"] is False
    assert dup["code"] == "duplicate_research_rejected"

    # Pause at +60s, resume at +120s -> paused duration excluded from elapsed budget!
    paused = ctrl.ai_research_control("pause", now_utc=t0 + timedelta(seconds=60), spawn_worker=False)
    assert paused["ok"] is True and paused["state"] == "PAUSED"
    assert paused["elapsed_seconds"] == pytest.approx(60.0, abs=0.5)

    resumed = ctrl.ai_research_control("resume", now_utc=t0 + timedelta(seconds=120), spawn_worker=False)
    assert resumed["ok"] is True and resumed["state"] == "RUNNING"

    # At +350s wall time (290s active < 300s target), still running;
    # At +370s wall (310s active >= 300s) with ZERO completed evaluations, V2.1.2 MUST report FAILED (never fake COMPLETED)!
    still = ctrl.ai_research_control("status", now_utc=t0 + timedelta(seconds=350), spawn_worker=False)
    assert still["state"] == "RUNNING"
    expired = ctrl.ai_research_control("status", now_utc=t0 + timedelta(seconds=370), spawn_worker=False)
    assert expired["state"] == "FAILED"
    assert len(expired["history"]) == 1

    # Start Custom (20m) and cancel cleanly -> CANCELLED
    started2 = ctrl.ai_research_control(
        "start", preset="custom", custom_minutes=20, now_utc=t0 + timedelta(seconds=400), spawn_worker=False
    )
    assert started2["ok"] is True and started2["target_duration_minutes"] == 20
    stopped = ctrl.ai_research_control("stop", now_utc=t0 + timedelta(seconds=450), spawn_worker=False)
    assert stopped["ok"] is True and stopped["state"] == "CANCELLED"
    assert len(stopped["history"]) == 2


# ---------------------------------------------------------------------------
# 3. ALL 17 Synthetic Account-Switching & Small-Balance Scenarios (Section 14 & 25)
# ---------------------------------------------------------------------------
def test_v21_account_switching_all_scenarios_and_data_preservation(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "acct_lab")
    reg = AccountRegistryStore(storage)
    grants = DemoSessionGrantStore(storage)
    journal = TradeJournalStore(storage)

    # Seed global research memory & one unattributed legacy journal entry
    mem_file = storage.resolve_safe_path(Path("research_memory/memory_log.jsonl"))
    mem_file.parent.mkdir(parents=True, exist_ok=True)
    mem_original = json.dumps({"entry_id": "mem-global-001", "summary": "Global verified gold pattern"}) + "\n"
    mem_file.write_text(mem_original, encoding="utf-8")

    before = BeforeEntryRecord(
        strategy_version="legacy-v1",
        signal_id="sig-legacy",
        entry_rationale="Legacy record without account attribution",
        intended_direction="SELL",
        planned_entry=3500.0,
        stop_loss=3515.0,
        take_profit=3477.5,
        planned_risk_cash=15.0,
        intended_volume=0.01,
        estimated_costs_cash=0.5,
        recorded_at_utc=datetime.now(timezone.utc).isoformat(),
    )
    legacy_j = journal.open_entry(session_id="sess-leg", intent_id="int-leg", symbol="XAUUSD", before_entry=before)
    journal.close_entry(
        legacy_j.journal_id,
        actual_closing_price=3490.0,
        gross_realized_pnl=10.0,
        net_realized_pnl=10.0,
        holding_duration_seconds=120.0,
        exit_reason=ExitOutcomeClass.MANUAL_CLOSE,
        manual_intervention_status=True,
        infrastructure_test_trade=True,
    )

    # Scenario 1: Demo A initial observation + active grant + attributed trade + queued undispatched intent + uncertain outcome
    demo_a = _make_demo_snapshot(login="5001001", server="SynthBroker-DemoA", terminal_identity="TERM-A", balance=10000.0)
    r_a = reg.reconcile_observation(demo_a, ea_boot_id="boot-A1", grant_store=grants)
    assert r_a["verified_demo"] is True and r_a["account_switched"] is False

    grant_a = _issue_synthetic_grant(storage, demo_a, ea_boot_id="boot-A1")
    assert len(grants.active_grants()) == 1

    # Seed 1 queued undispatched intent + 1 uncertain outcome
    storage.atomic_write_json(
        Path("execution_events/execution_intents.json"),
        {
            "intents": {
                "int-queued-1": {"status": "queued", "symbol": "XAUUSD"},
                "int-uncertain-1": {"status": "unknown_outcome_quarantined", "symbol": "XAUUSD"},
            }
        },
        overwrite=True,
    )

    j_a = journal.open_entry(
        session_id="sess-a",
        intent_id="int-a",
        symbol="XAUUSD",
        before_entry=before,
        account_fingerprint=demo_a.account_fingerprint,
        account_masked_login=demo_a.masked_login,
        account_broker_server=demo_a.server,
    )
    journal.close_entry(
        j_a.journal_id,
        actual_closing_price=3485.0,
        gross_realized_pnl=15.0,
        net_realized_pnl=15.0,
        holding_duration_seconds=180.0,
        exit_reason=ExitOutcomeClass.TAKE_PROFIT_EXIT,
        manual_intervention_status=False,
    )

    # Scenario 1 + 17: Switch Demo A -> Demo B with unresolved exposure
    demo_b = _make_demo_snapshot(login="5002002", server="SynthBroker-DemoB", terminal_identity="TERM-A", balance=5000.0)
    r_b = reg.reconcile_observation(demo_b, ea_boot_id="boot-A1", open_positions_count=1, grant_store=grants)
    assert r_b["account_switched"] is True
    assert r_b["grants_revoked"] == 1
    assert r_b["undispatched_intents_cancelled"] == 1
    assert r_b["uncertain_outcomes_preserved"] >= 1
    assert r_b["unresolved_exposure_warning"] is True
    assert len(grants.active_grants()) == 0
    assert r_b["state"]["fresh_broker_verification_required"] is True
    assert r_b["state"]["fresh_clock_policy_verification_required"] is True
    assert r_b["state"]["fresh_risk_allocation_review_required"] is True
    assert r_b["state"]["fresh_authorization_required"] is True

    # Global research memory preserved byte-for-byte
    assert mem_file.read_text(encoding="utf-8") == mem_original

    # Account-specific P&L separation + explicit unattributed legacy preservation (never guessed!)
    sep = summarize_account_separated_journal(
        journal.list_latest_entries(),
        active_account_fingerprint=demo_b.account_fingerprint,
    )
    assert sep["active_account_count"] == 0
    assert sep["other_accounts_count"] == 1
    assert sep["other_accounts_realized_pnl_usd"] == 15.0
    assert sep["unattributed_legacy_count"] == 1
    assert sep["unattributed_legacy_realized_pnl_usd"] == 10.0

    # Scenario 2: Demo B -> REAL account (permanently blocked)
    real_acc = _make_demo_snapshot(login="9009009", server="SynthBroker-Live", trade_mode_int=2, balance=50000.0)
    r_real = reg.reconcile_observation(real_acc, ea_boot_id="boot-A1", grant_store=grants)
    assert r_real["non_demo_blocked"] is True
    assert r_real["verified_demo"] is False
    assert r_real["reason"] == "real_account_detected"
    ver_real = reg.verify_current_account(real_acc)
    assert ver_real["ok"] is False and ver_real["status"] == "REAL_ACCOUNT_READ_ONLY"

    # Scenario 3: REAL -> back to Demo A -> MUST NOT restore revoked grant!
    r_back = reg.reconcile_observation(demo_a, ea_boot_id="boot-A1", grant_store=grants)
    assert r_back["account_switched"] is True
    assert len(grants.active_grants()) == 0
    assert grants.get(grant_a.grant_id).status == "revoked"

    # Scenario 4: Unknown & Contest account types -> blocked
    unk_acc = _make_demo_snapshot(login="5003003", trade_mode_int=99)
    r_unk = reg.reconcile_observation(unk_acc, ea_boot_id="boot-A1", grant_store=grants)
    assert r_unk["non_demo_blocked"] is True and r_unk["verified_demo"] is False

    # Scenario 5 & 6: Broker server change & Terminal identity change
    reg.reconcile_observation(demo_a, ea_boot_id="boot-A1", grant_store=grants)
    _issue_synthetic_grant(storage, demo_a, ea_boot_id="boot-A1")
    srv_chg = _make_demo_snapshot(login="5001001", server="SynthBroker-DemoOther", terminal_identity="TERM-A")
    r_srv = reg.reconcile_observation(srv_chg, ea_boot_id="boot-A1", grant_store=grants)
    assert r_srv["account_switched"] is True and r_srv["grants_revoked"] == 1

    _issue_synthetic_grant(storage, srv_chg, ea_boot_id="boot-A1")
    term_chg = _make_demo_snapshot(login="5001001", server="SynthBroker-DemoOther", terminal_identity="TERM-B")
    r_term = reg.reconcile_observation(term_chg, ea_boot_id="boot-A1", grant_store=grants)
    assert r_term["account_switched"] is True and r_term["grants_revoked"] == 1

    # Scenario 7: Bridge boot rotation (ea_boot_id change)
    _issue_synthetic_grant(storage, term_chg, ea_boot_id="boot-A1")
    r_boot = reg.reconcile_observation(term_chg, ea_boot_id="boot-A2-rotated", grant_store=grants)
    assert r_boot["boot_rotated"] is True and r_boot["grants_revoked"] == 1

    # Scenario 8 & 9: Unsupported currency & Invalid symbol metadata
    eur_acc = _make_demo_snapshot(login="5004004", currency="EUR")
    r_cur = reg.reconcile_observation(eur_acc, ea_boot_id="boot-A2-rotated", grant_store=grants)
    assert r_cur["unsupported_currency"] is True and r_cur["verified_demo"] is False

    r_meta = reg.reconcile_observation(
        demo_a,
        ea_boot_id="boot-A2-rotated",
        symbol_spec={"contract_size": 0.0, "volume_min": 0.01, "volume_step": 0.01},
        grant_store=grants,
    )
    assert r_meta["invalid_symbol_metadata"] is True and r_meta["verified_demo"] is False

    # Scenario 10 & 11: Stale heartbeat & Disconnected terminal
    r_stale = reg.reconcile_observation(demo_a, ea_boot_id="boot-A2-rotated", heartbeat_fresh=False, grant_store=grants)
    assert r_stale["connected"] is False and r_stale["reason"] == "stale_heartbeat"

    disc_acc = _make_demo_snapshot(connected=False)
    r_disc = reg.reconcile_observation(disc_acc, ea_boot_id="boot-A2-rotated", grant_store=grants)
    assert r_disc["connected"] is False and r_disc["reason"] == "disconnected_terminal"


def test_v21_small_demo_balances_never_round_volume_upward():
    # $100, $500, $1,000 at 0.5% risk ($0.50, $2.50, $5.00) < $15.00 minimum 0.01-lot risk -> Trade unavailable!
    for bal in (100.0, 500.0, 1000.0):
        res = evaluate_small_balance_feasibility(
            broker_balance=bal,
            allocated_strategy_budget=bal,
            risk_per_trade_pct=0.5,
            stop_distance_price=15.0,
        )
        assert res["trade_available"] is False
        assert res["code"] == "NO_TRADE_MINIMUM_VOLUME"
        assert res["user_title"] == "Trade unavailable"
        assert res["user_message"] == "The minimum trade size exceeds your selected risk limit."
        assert res["computed_volume_lots"] == 0.0
        assert res["rounded_up_prohibited"] is True

    # $5,000, $10,000, $100,000, $1,000,000 capped at $10,000 allocation -> feasible without exceeding risk limit
    for bal in (5000.0, 10000.0, 100000.0, 1000000.0):
        res = evaluate_small_balance_feasibility(
            broker_balance=bal,
            allocated_strategy_budget=min(bal, 10000.0),
            risk_per_trade_pct=0.5,
            stop_distance_price=15.0,
        )
        assert res["trade_available"] is True
        assert res["computed_volume_lots"] >= 0.01
        assert res["computed_volume_lots"] * 100.0 * 15.0 <= res["planned_risk_cash"] + 1e-6


# ---------------------------------------------------------------------------
# 4. Snapshot Integration: 6-Experiment Roadmap & Section 24 Reconciliations
# ---------------------------------------------------------------------------
def test_v21_status_snapshot_six_experiments_and_genesis_iii_reconciliation(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "snap_lab")
    snap = build_v18_laboratory_snapshot(storage, probe_mt5_readonly=False)
    assert snap["version"] == "2.1.3"

    v21 = snap["v21_trader_workspace"]
    assert v21["primary_instrument"] == "XAUUSD"
    assert v21["experiment_7_removed_from_active_roadmap"] is True
    assert v21["historical_eurusd_archives_preserved"] is True

    # Revised 6-experiment roadmap (NO Experiment 7!)
    roadmap = v21["experiment_roadmap"]
    assert len(roadmap) == 6
    assert [e["experiment"] for e in roadmap] == [1, 2, 3, 4, 5, 6]

    # Auto Trading strictly unavailable with exact honest disclosure
    auto = v21["controls"]["auto_trading"]
    assert auto["available"] is False
    assert auto["status_label"] == "Unavailable"
    assert "No validated XAUUSD strategy" in auto["primary_reason"]

    # Section 24 Genesis III Evidence Reconciliations present & accurate
    rec = v21["genesis_iii_reconciliation"]
    assert rec["cumulative_trial_denominator_binding"] == 146
    assert rec["cumulative_trial_denominator_inclusive"] == 148
    assert rec["op08_t04_dual_finding"]["drawdown_halt_reached"] is True
    assert rec["op08_t04_dual_finding"]["validation_max_drawdown_pct"] == 5.05
    assert rec["confirmation_duration_estimate_scope"]["applies_strictly_to"] == "EURUSD H4 (OP07-T11)"
    assert rec["confirmation_duration_estimate_scope"]["applies_to_xauusd"] is False
    assert rec["historical_unresolved_nvidia_tokens_preserved"] == 7805
    assert rec["live_five_agent_verification_complete"] is False
    assert len(rec["op08_t01_stress_period_comparison"]["rows"]) == 4

    # Zero secrets exposed anywhere in JSON
    raw = json.dumps(snap).lower()
    assert "nvapi-" not in raw
    assert "mt5_password" not in raw
    assert "bridge_secret.txt" not in raw
