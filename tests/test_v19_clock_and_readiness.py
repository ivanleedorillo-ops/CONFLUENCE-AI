"""V1.9 Offline Broker-to-UTC Timestamp Normalization & Phase 18 Readiness Wiring Tests.

Verifies:
1. Seasonal EET/EEST winter (+7,200s) and summer (+10,800s) offsets (never blindly subtracting 7,200s!).
2. European DST transitions: March spring-forward nonexistent gap rejected; October fall-back
   ambiguous hour flagged unresolved without receipt and disambiguated cleanly with receipt UTC.
3. Unknown broker fails closed without applying an unverified offset; `activated_in_production` stays False.
4. Quote freshness, completed candle boundaries, and offline evaluation of captured MetaQuotes-Demo probe samples.
5. `build_v18_laboratory_snapshot()` consumes fresh authoritative EA DEMO heartbeat for Gate #1
   while keeping Gate #3 (Clock) & Gate #9 (Grant Eligible) blocked (account verified != execution authorized!).
6. Stale or REAL EA heartbeats fail closed in readiness evaluation.
7. All 10 activation gates and all 10 clock checks emit complete human-readable diagnostic metadata.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION
from engine.execution.clock_normalizer import (
    BROKER_CLOCK_NORMALIZER_VERSION,
    european_eet_dst_transitions_utc,
    evaluate_probe_samples_offline,
    normalize_broker_pseudo_epoch,
)
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import ResearchStorage


def test_eet_eest_seasonal_offsets_and_dst_transition_edge_cases():
    """Never blindly subtracts 7,200s: distinguishes winter (+2h), summer (+3h), spring gap & fall ambiguity."""
    spring_utc, fall_utc = european_eet_dst_transitions_utc(2026)
    # 2026: last Sunday of March is 2026-03-29; last Sunday of October is 2026-10-25
    assert spring_utc == datetime(2026, 3, 29, 1, 0, 0, tzinfo=timezone.utc)
    assert fall_utc == datetime(2026, 10, 25, 1, 0, 0, tzinfo=timezone.utc)

    # 1. Winter EET (2026-12-28 19:06:23 server time -> 17:06:23 UTC, +7,200s)
    winter_raw = datetime(2026, 12, 28, 19, 6, 23, tzinfo=timezone.utc).timestamp()
    winter_receipt = datetime(2026, 12, 28, 17, 6, 23, 300000, tzinfo=timezone.utc)
    w = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=winter_raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=winter_receipt,
        timeframe_seconds=60,
    )
    assert w["normalizer_version"] == BROKER_CLOCK_NORMALIZER_VERSION
    assert w["activated_in_production"] is False
    assert w["dst_regime"] == "winter_eet_utc_plus_2"
    assert w["applied_offset_seconds"] == 7200
    assert w["normalized_utc"] == "2026-12-28T17:06:23+00:00"
    assert w["quote_fresh"] is True
    assert w["quote_age_seconds"] == 0.3

    # 2. Summer EEST (2026-07-15 15:00:00 server time -> 12:00:00 UTC, +10,800s — NOT +7,200s!)
    summer_raw = datetime(2026, 7, 15, 15, 0, 0, tzinfo=timezone.utc).timestamp()
    summer_receipt = datetime(2026, 7, 15, 12, 0, 0, 500000, tzinfo=timezone.utc)
    s = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=summer_raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=summer_receipt,
        timeframe_seconds=3600,
    )
    assert s["dst_regime"] == "summer_eest_utc_plus_3"
    assert s["applied_offset_seconds"] == 10800
    assert s["normalized_utc"] == "2026-07-15T12:00:00+00:00"
    assert s["completed_candle_boundary_valid"] is True
    assert s["quote_fresh"] is True

    # 3. Spring-forward nonexistent hour (2026-03-29 03:30:00 does NOT exist in EET/EEST!)
    nonexist_raw = datetime(2026, 3, 29, 3, 30, 0, tzinfo=timezone.utc).timestamp()
    nx = normalize_broker_pseudo_epoch(raw_broker_epoch_seconds=nonexist_raw, broker_server="MetaQuotes-Demo")
    assert nx["dst_regime"] == "nonexistent_spring_forward_invalid"
    assert nx["is_nonexistent"] is True
    assert nx["normalization_valid"] is False
    assert nx["normalized_utc"] is None

    # 4. Fall-back ambiguous hour (2026-10-25 03:30:00 happens TWICE: 00:30 UTC EEST & 01:30 UTC EET!)
    ambig_raw = datetime(2026, 10, 25, 3, 30, 0, tzinfo=timezone.utc).timestamp()
    amb_no_receipt = normalize_broker_pseudo_epoch(raw_broker_epoch_seconds=ambig_raw, broker_server="MetaQuotes-Demo")
    assert amb_no_receipt["is_ambiguous"] is True
    assert amb_no_receipt["dst_regime"] == "ambiguous_fall_back_unresolved"
    assert amb_no_receipt["normalization_valid"] is False

    # Disambiguated with first-pass (summer EEST 00:30 UTC) receipt
    amb_first = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=ambig_raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=datetime(2026, 10, 25, 0, 30, 1, tzinfo=timezone.utc),
    )
    assert amb_first["dst_regime"] == "ambiguous_fall_back_disambiguated_by_receipt"
    assert amb_first["applied_offset_seconds"] == 10800
    assert amb_first["normalized_utc"] == "2026-10-25T00:30:00+00:00"

    # Disambiguated with second-pass (winter EET 01:30 UTC) receipt
    amb_second = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=ambig_raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=datetime(2026, 10, 25, 1, 30, 1, tzinfo=timezone.utc),
    )
    assert amb_second["applied_offset_seconds"] == 7200
    assert amb_second["normalized_utc"] == "2026-10-25T01:30:00+00:00"

    # 5. Unknown broker fails closed
    unk = normalize_broker_pseudo_epoch(raw_broker_epoch_seconds=winter_raw, broker_server="UnknownBroker-Live")
    assert unk["dst_regime"] == "unmapped_unknown_broker"
    assert unk["normalization_valid"] is False


def test_offline_probe_evaluation_on_metaquotes_demo_winter_samples():
    """Verify offline evaluation of captured MetaQuotes-Demo probe samples yields sub-second normalized quote age."""
    samples = [
        {"local_utc_iso": "2026-12-28T17:06:23.300834+00:00", "broker_tick_time_msc": 1798484783082},
        {"local_utc_iso": "2026-12-28T17:06:28.302622+00:00", "broker_tick_time_msc": 1798484788200},
        {"local_utc_iso": "2026-12-28T17:06:33.303148+00:00", "broker_tick_time_msc": 1798484793137},
    ]
    res = evaluate_probe_samples_offline(samples=samples, broker_server="MetaQuotes-Demo")
    assert res["activated_in_production"] is False
    assert res["quarantined_samples_untouched"] is True
    assert res["all_normalized_valid"] is True
    assert res["all_quotes_fresh_after_normalization"] is True
    assert 0.0 <= res["normalized_quote_age_min_sec"] <= 1.0
    assert 0.0 <= res["normalized_quote_age_max_sec"] <= 1.0


def test_readiness_evaluator_uses_fresh_ea_demo_heartbeat_while_keeping_clock_and_grant_blocked(tmp_path: Path):
    """Addendum C: Fresh valid EA DEMO heartbeat passes Gate #1 while Gate #3 & Gate #9 stay blocked; stale/REAL fail closed."""
    storage = ResearchStorage(tmp_path / "data")
    storage.ensure_structure()
    bridge_root = tmp_path / "mt5_bridge"
    (bridge_root / "state").mkdir(parents=True)
    # Provide an isolated mock repo_root with compiled EA stub so Linux CI does not depend on gitignored .ex5
    mock_repo = tmp_path / "repo"
    (mock_repo / "mql5").mkdir(parents=True)
    (mock_repo / "mql5" / "ConfluenceAI_ExecutionBridge.mq5").write_text("// stub", encoding="utf-8")
    (mock_repo / "mql5" / "ConfluenceAI_ExecutionBridge.ex5").write_bytes(b"EX5_TEST_STUB")

    now = datetime.now(timezone.utc)
    fresh_hb = {
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "ea_name": "ConfluenceAI_ExecutionBridge",
        "ea_version": "1.8.2",
        "ea_boot_id": "eaboot-v19-test",
        "ea_chart_id": 987654,
        "single_instance_locked": True,
        "storage_fail_closed": False,
        "heartbeat_seq": 100,
        "session_id": "",
        "active_grant_id": "",
        "heartbeat_utc": now.isoformat(),
        "terminal_connected": True,
        "trade_allowed": True,
        "expert_trade_allowed": False,
        "account_trade_mode": "DEMO",
        "account_margin_mode": "RETAIL_HEDGING",
        "masked_login": "******0000",
        "account_fingerprint": "e" * 64,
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
        "bid": 3589.50,
        "ask": 3589.65,
        "spread_points": 15,
        "quote_time_msc": int(now.timestamp() * 1000) + 7200000,
        "quote_time_utc": (now + timedelta(hours=2)).isoformat(),
        "open_positions": [],
        "pending_orders": [],
        "recent_deals": [],
        "emergency_stop_active": False,
        "uncertain_quarantine_active": False,
    }
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(fresh_hb), encoding="utf-8")

    snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert snap["version"] == "2.0.0-rc5.1"
    assert snap["account"]["connected"] is True
    assert snap["account"]["source"] == "mt5_ea_heartbeat"
    # Gate #1 MUST pass with fresh authoritative DEMO EA heartbeat!
    assert snap["phase18_readiness"]["checks"]["1_account_authoritatively_demo"] is True
    # Gate #3 (Clock) & Gate #9 (Grant Eligible) MUST stay blocked!
    assert snap["phase18_readiness"]["checks"]["3_clock_and_market_data_verified"] is False
    assert snap["phase18_readiness"]["checks"]["9_valid_session_grant_issuable"] is False
    assert snap["phase18_readiness"]["ready_for_controlled_smoke_test_request"] is False
    assert snap["phase18_readiness"]["pre_grant_gates_total"] == 9
    assert snap["phase18_readiness"]["pre_grant_gates_passed_count"] == 8
    assert len(snap["phase18_readiness"]["gates_detailed"]) == 10
    assert len(snap["clock_integrity"]["checks_detailed"]) == 10
    assert snap["clock_integrity"]["live_ea_feed"]["connected"] is True
    assert snap["clock_integrity"]["live_ea_feed"]["normalized_utc_active"] is False
    assert snap["clock_integrity"]["live_ea_feed"]["ea_quote_time_utc_is_server_wall_clock_not_utc"] is True

    # Stale heartbeat (>15s old) MUST fail closed on Gate #1, Gate #4, Gate #6, Gate #10 AND report account.connected=False!
    # Even if stale cached forward/market.json contains a legacy spec, Gate #4 MUST stay blocked!
    (tmp_path / "data" / "forward").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "forward" / "market.json").write_text(
        json.dumps({"connected": False, "status": "disconnected", "spec": {"symbol": "XAUUSD", "digits": 2}}),
        encoding="utf-8",
    )
    stale_hb = dict(fresh_hb, heartbeat_utc=(now - timedelta(seconds=45)).isoformat())
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(stale_hb), encoding="utf-8")
    stale_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert stale_snap["account"]["connected"] is False
    assert stale_snap["account"]["source"] == "mt5_ea_heartbeat_stale"
    assert stale_snap["phase18_readiness"]["checks"]["1_account_authoritatively_demo"] is False
    assert stale_snap["phase18_readiness"]["checks"]["4_broker_contract_info_verified"] is False
    assert stale_snap["phase18_readiness"]["checks"]["6_existing_positions_reconciled"] is False
    assert stale_snap["phase18_readiness"]["checks"]["9_valid_session_grant_issuable"] is False
    assert stale_snap["phase18_readiness"]["checks"]["10_operator_mt5_visibility_ready"] is False

    # REAL account heartbeat MUST fail closed on Gate #1 & show REAL ACCOUNT — READ ONLY!
    real_hb = dict(fresh_hb, account_trade_mode="REAL")
    (bridge_root / "state" / "heartbeat.json").write_text(json.dumps(real_hb), encoding="utf-8")
    real_snap = build_v18_laboratory_snapshot(storage, repo_root=mock_repo, bridge_root=bridge_root)
    assert real_snap["phase18_readiness"]["checks"]["1_account_authoritatively_demo"] is False
    assert real_snap["status_badge"] == "REAL ACCOUNT — READ ONLY"


def test_v191_normalizer_guards_double_norm_context_mismatch_stale_and_future():
    """Phase A3: Enforce double-normalization, account/terminal drift, stale, and future-dated guards."""
    raw = datetime(2026, 12, 28, 19, 30, 0, tzinfo=timezone.utc).timestamp()
    receipt = datetime(2026, 12, 28, 17, 30, 0, 500000, tzinfo=timezone.utc)

    # 1. Double normalization rejected
    dbl = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt,
        already_normalized=True,
    )
    assert dbl["normalization_valid"] is False
    assert dbl["rejection_reason"] == "double_normalization_rejected"

    # 2. Account or terminal mismatch requires revalidation
    mismatch = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt,
        account_fingerprint="a" * 64,
        expected_account_fingerprint="b" * 64,
    )
    assert mismatch["normalization_valid"] is False
    assert mismatch["rejection_reason"] == "broker_or_account_context_mismatch_revalidation_required"

    # 3. Stale observation rejected (> max_quote_age_seconds)
    stale = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt + timedelta(seconds=25),
        max_quote_age_seconds=10.0,
    )
    assert stale["normalization_valid"] is False
    assert stale["is_stale"] is True
    assert stale["rejection_reason"] == "stale_observation_rejected"

    # 4. Future-dated observation rejected (quote_age < -2.0s)
    fut = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt - timedelta(seconds=15),
        max_future_skew_seconds=2.0,
    )
    assert fut["normalization_valid"] is False
    assert fut["is_future_dated"] is True
    assert fut["rejection_reason"] == "future_dated_observation_rejected"

    # 5. Valid observation records provenance, validity window, monotonic timing & uncertainty
    ok = normalize_broker_pseudo_epoch(
        raw_broker_epoch_seconds=raw,
        broker_server="MetaQuotes-Demo",
        local_receipt_utc=receipt,
        receipt_monotonic_ns=123456789,
        source_field="ea_heartbeat.quote_time_msc",
        account_fingerprint="e" * 64,
        expected_account_fingerprint="e" * 64,
        ntp_uncertainty_seconds=0.27,
    )
    assert ok["normalization_valid"] is True
    assert ok["activated_in_production"] is False
    assert ok["source_field"] == "ea_heartbeat.quote_time_msc"
    assert ok["receipt_monotonic_ns"] == 123456789
    assert ok["normalization_uncertainty_seconds"] == 0.52
    assert ok["mapping_validity_interval"]["summer_empirically_verified"] is False
