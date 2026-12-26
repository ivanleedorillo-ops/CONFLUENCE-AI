"""Offline & isolated local dry-run tests for CONFLUENCE AI V1.4 — Bounded Autonomous Research Foundation.

ZERO external NVIDIA requests are made. All state runs in pytest tmp_path so historical records stay untouched.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from agents.budget_ledger import (
    BudgetLimitExceededError,
    ConcurrencyLimitExceededError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.evidence_guard import (
    DeterministicEvidenceGuard,
    build_market_evidence_facts,
    build_spread_and_cost_context,
)
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.research_registry import (
    ResearchRegistryStore,
    classify_failure_categories,
)
from agents.roles import ResearchCoordinatorAgent
from agents.worker import BackgroundResearchWorker
from engine.config import get_instrument_spec
from engine.data.market_library import HistoricalMarketLibrary, HoldoutExposureRecord
from engine.storage import ResearchStorage


def _make_eurusd_df(n: int = 200, *, zero_spread: bool = True, start_iso: str = "2026-09-28 00:00:00") -> pd.DataFrame:
    ts = pd.date_range(start_iso, periods=n, freq="h", tz="UTC")
    t = np.arange(n, dtype=float)
    closes = 1.1000 + 0.012 * np.sin(t / 11.0) + 0.00005 * t
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.maximum(opens, closes) + 0.0008
    lows = np.minimum(opens, closes) - 0.0008
    spreads = np.zeros(n, dtype=int) if zero_spread else np.full(n, 10, dtype=int)
    if zero_spread and n > 10:
        spreads[5] = 43
    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "tick_volume": np.full(n, 220, dtype=int),
            "real_volume": np.zeros(n, dtype=int),
            "spread": spreads,
        }
    )


def _save_fixture_parquet(storage: ResearchStorage, name: str, df: pd.DataFrame) -> Path:
    return storage.atomic_write_parquet(df, Path("market_data/processed") / name, overwrite=True)


# ---------------------------------------------------------------------------
# Phase A1 & A2 — Spread Interpretation & Hypothesis Discipline
# ---------------------------------------------------------------------------


def test_spread_interpretation_context_and_evidence_guard_zero_spread_rejection() -> None:
    """Zero recorded MT5 spread must disclose 12pt fallback and Evidence Guard must reject zero-cost/liquidity claims."""
    df = _make_eurusd_df(120, zero_spread=True)
    spec = get_instrument_spec("EURUSD")
    ctx = build_spread_and_cost_context(df, spec=spec, proposed_lots=0.10)

    assert ctx["recorded_median_spread_points"] == 0.0
    assert ctx["zero_spread_bar_count"] == 119
    assert ctx["zero_spread_bar_pct"] > 99.0
    assert ctx["missing_or_unreliable_spread_detected"] is True
    assert ctx["configured_fallback_spread_points"] == 12.0
    assert ctx["effective_simulated_median_spread_points"] == 12.0
    assert ctx["effective_simulated_mean_spread_points"] > 12.0
    assert "12.0 points" in ctx["spread_disclosure"]
    assert "NOT proof of high liquidity" in ctx["spread_disclosure"]

    facts = build_market_evidence_facts(
        {
            "lag1_return_autocorr": 0.0585,
            "sample_period_volatility": 0.0294,
            "mean_atr_pct_of_price": 0.106,
            "mean_spread_points": 1.45,
            "median_spread_points": 0.0,
            "max_spread_points": 43.0,
            "bar_count": 1537,
        },
        spread_context=ctx,
    )
    assert facts["missing_or_unreliable_spread_detected"] is True
    assert facts["configured_fallback_spread_points"] == 12.0

    # Agent 1 falsely interpreting zero median spread as liquid conditions MUST be rejected!
    bad_analyst = {
        "regime_hypothesis": "low_vol_persistence",
        "autocorrelation_direction": "positive",
        "proposed_mechanism": "Median zero spread, indicating liquid conditions for entries.",
        "summary": "Positive lag-1 autocorrelation with zero median spread keeps execution costs minimal.",
        "evidence_references": ["lag1_return_autocorr=0.0585"],
    }
    rep1 = DeterministicEvidenceGuard.validate_market_analyst(bad_analyst, facts)
    assert rep1.status == "contradiction_rejected"
    assert any(c.rule_id == "ZERO_SPREAD_MISINTERPRETED_AS_LIQUIDITY_OR_ZERO_COST" for c in rep1.contradictions)

    # Agent 2 falsely echoing minimal cost from zero spread MUST be rejected!
    bad_strat = {
        "rationale": "Zero median spread keeps execution costs minimal on EURUSD H1 breakout.",
        "entry_rule": "Long above prior 20-bar high.",
    }
    rep2 = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="strategy_researcher", payload=bad_strat, spread_context=ctx
    )
    assert rep2.status == "contradiction_rejected"
    assert any(c.rule_id == "ZERO_SPREAD_MISINTERPRETED_AS_LIQUIDITY_OR_ZERO_COST" for c in rep2.contradictions)

    # Honest acknowledgment that zero spread is an artifact and simulator substitutes 12pt fallback MUST PASS!
    good_analyst = {
        "regime_hypothesis": "low_vol_persistence",
        "autocorrelation_direction": "positive",
        "proposed_mechanism": "Zero recorded spread is a feed artifact; simulator substitutes configured 12.0-point fallback spread.",
        "summary": "Weak positive autocorrelation evaluated under effective simulated mean spread of 12.26 points.",
        "evidence_references": ["lag1_return_autocorr=0.0585", "effective_sim_spread_pts=12.26"],
    }
    rep_ok = DeterministicEvidenceGuard.validate_market_analyst(good_analyst, facts)
    assert rep_ok.status == "passed"


def test_hypothesis_discipline_blocks_breakout_failure_implies_mean_reversion() -> None:
    """Coordinator claiming breakout failure proves mean reversion when autocorr is not negative MUST be rejected."""
    market_facts = {"autocorr_direction": "positive", "lag1_return_autocorr": 0.0585}
    bad_coord = {
        "decision": "archive_hypothesis_negative_evidence",
        "summary": "Breakout failure proves mean reversion in EURUSD H1.",
        "next_bounded_experiment": "Switch directly to RSI because breakout failure confirms mean-reverting dynamics.",
    }
    rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="research_coordinator", payload=bad_coord, market_facts=market_facts
    )
    assert rep.status == "contradiction_rejected"
    assert any(c.rule_id == "BREAKOUT_FAILURE_CONFLATED_WITH_MEAN_REVERSION" for c in rep.contradictions)


# ---------------------------------------------------------------------------
# Phase A3 — Actual 60/20/20 Chronological Data-Access Isolation
# ---------------------------------------------------------------------------


def test_actual_60_20_20_partition_isolates_hypothesis_and_validation_from_holdout(tmp_path: Path) -> None:
    """Radically distorting the final 20% holdout partition MUST produce IDENTICAL hypothesis & validation outputs when holdout is locked."""
    base_df = _make_eurusd_df(200, zero_spread=True)
    mutated_holdout_df = base_df.copy()
    # Final 20% starts at bar 160 -> distort [160:] wildly!
    mutated_holdout_df.loc[160:, ["open", "high", "low", "close"]] = (
        mutated_holdout_df.loc[160:, ["open", "high", "low", "close"]] * 4.5 + 10.0
    )

    c1 = ResearchCoordinatorAgent(memory=ResearchMemoryStore(ResearchStorage(tmp_path / "run_a")))
    out_a = c1.run_cycle(
        base_df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref="dataset:a",
        experiment_id="exp-602020-a",
        strategy_override="breakout",
        evaluation_mode="research_60_20_20",
        unlock_final_holdout=False,
    )

    c2 = ResearchCoordinatorAgent(memory=ResearchMemoryStore(ResearchStorage(tmp_path / "run_b")))
    out_b = c2.run_cycle(
        mutated_holdout_df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref="dataset:b",
        experiment_id="exp-602020-b",
        strategy_override="breakout",
        evaluation_mode="research_60_20_20",
        unlock_final_holdout=False,
    )

    # 1. Hypothesis generation physically saw ONLY 60% = 120 bars!
    assert out_a["evaluation_separation"]["evaluation_mode"] == "research_60_20_20"
    assert out_a["evaluation_separation"]["holdout_evaluated"] is False
    assert out_a["evaluation_separation"]["hypothesis_partition_bars"] == 120
    assert out_a["evaluation_separation"]["simulation_scope_bars"] == 160  # train(120) + val(40) ONLY!
    assert out_a["out_of_sample_evaluation"]["protected_holdout"] is None
    assert out_a["out_of_sample_evaluation"]["holdout_evaluated"] is False

    # 2. Agent 1 market statistics & Agent 3 risk stats MUST be bit-for-bit identical despite 4.5x holdout distortion!
    a1_ev_a = out_a["messages"][0]["evidence"]
    a1_ev_b = out_b["messages"][0]["evidence"]
    assert a1_ev_a["bar_count"] == 120
    assert a1_ev_a["lag1_return_autocorr"] == a1_ev_b["lag1_return_autocorr"]
    assert a1_ev_a["mean_atr_pct_of_price"] == a1_ev_b["mean_atr_pct_of_price"]
    assert out_a["messages"][2]["evidence"]["notional_usd"] == out_b["messages"][2]["evidence"]["notional_usd"]

    # 3. Validation metrics MUST be bit-for-bit identical despite 4.5x holdout distortion!
    assert out_a["backtest_summary"]["metrics"]["net_profit"] == out_b["backtest_summary"]["metrics"]["net_profit"]
    assert (
        out_a["out_of_sample_evaluation"]["validation"]["metrics"]["net_profit"]
        == out_b["out_of_sample_evaluation"]["validation"]["metrics"]["net_profit"]
    )

    # 4. Hypothesis discipline fields present on deterministic Market Analyst output
    sp = out_a["messages"][0]["structured_payload"]
    assert len(sp["supporting_observations"]) >= 2
    assert len(sp["explicit_assumptions"]) >= 1
    assert sp["reason_for_testing"]

    # 5. Memory entries for validation-only run MUST NOT be marked holdout_direct, AND must still be excluded from future hypothesis retrieval!
    mem_a = ResearchMemoryStore(ResearchStorage(tmp_path / "run_a"))
    bt_entries = [e for e in mem_a.read_all() if e.category == "backtest_outcome"]
    assert len(bt_entries) == 1
    assert bt_entries[0].evidence_classification == "validation_only"
    assert bt_entries[0].is_holdout_result is False
    retrieved, audit = mem_a.retrieve_prior_findings_with_audit(
        symbol="EURUSD", timeframe="H1", exclude_holdout=True, quarantine_legacy=True, exclude_experiment_id="next"
    )
    assert all(e.evidence_classification == "in_sample_safe" for e in retrieved)
    assert audit["excluded_validation_count"] == 3  # backtest + reviewer + coordinator validation_only entries


# ---------------------------------------------------------------------------
# Phases B, C & H — Isolated Local Deterministic Worker Dry Run
# ---------------------------------------------------------------------------


def test_local_deterministic_worker_full_lifecycle_dry_run(tmp_path: Path) -> None:
    """Comprehensive isolated dry-run covering sequential jobs, duplicate guard, pause/resume, cancel, stale-lock recovery, NVIDIA no-retry interruption, budget exhaustion, and emergency stop."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage, "EURUSD_H1_fixture.parquet", _make_eurusd_df(180))
    worker = BackgroundResearchWorker(storage)

    # 1. Safe V1.4 defaults verified
    st0 = worker.load_state()
    assert st0.enabled is False
    assert st0.allow_external_provider is False
    assert st0.broker_orders_prohibited is True
    assert st0.max_concurrent_experiments == 1
    assert st0.automatic_external_retries == 0
    assert st0.max_requests_per_experiment == 5
    assert st0.token_budget == 12000

    # 2. Enqueue 3 jobs (2 distinct strategies + 1 to cancel), confirm duplicate rejection!
    j1 = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        requested_provider="local_deterministic",
        random_seed=42,
        evaluation_mode="research_60_20_20",
    )
    with pytest.raises(ValueError, match="Duplicate job"):
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="breakout",
            requested_provider="local_deterministic",
            random_seed=42,
            evaluation_mode="research_60_20_20",
        )

    j2 = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
        random_seed=42,
        evaluation_mode="research_60_20_20",
    )
    j3 = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="rsi_signal",
        requested_provider="local_deterministic",
        random_seed=42,
        evaluation_mode="research_60_20_20",
    )

    # Cancel j3 while queued
    cancelled_j3 = worker.cancel_job(j3.job_id)
    assert cancelled_j3.status == "cancelled"

    # Worker disabled by default -> tick skips cleanly
    skip_res = worker.process_one()
    assert skip_res["processed"] is False

    # 3. Enable & process j1 -> completed, report persisted idempotently, registry recorded!
    worker.control("enable", schedule_interval_seconds=0)
    res1 = worker.process_one(enforce_min_interval=False)
    assert res1["processed"] is True
    assert res1["job_id"] == j1.job_id
    assert res1["status"] == "completed"
    assert Path(res1["report_path"]).is_file()

    # Re-queuing identical completed experiment WITHOUT reconsideration_reason MUST be blocked by registry!
    with pytest.raises(ValueError, match="reconsideration_reason"):
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="breakout",
            requested_provider="local_deterministic",
            random_seed=42,
            evaluation_mode="research_60_20_20",
        )

    # 4. Pause & Resume scheduling
    worker.control("pause")
    paused_tick = worker.process_one()
    assert paused_tick["processed"] is False
    assert "paused" in paused_tick["reason"].lower()

    worker.control("resume")
    res2 = worker.process_one(enforce_min_interval=False)
    assert res2["processed"] is True
    assert res2["job_id"] == j2.job_id
    assert res2["status"] == "completed"

    # 5. Stale lock & crash recovery: simulate stale lock + 1 interrupted local job + 1 interrupted NVIDIA job!
    j_local_crash = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="buy_and_hold",
        requested_provider="local_deterministic",
        random_seed=77,
        evaluation_mode="research_60_20_20",
    )
    j_nim_crash = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        requested_provider="nvidia_nim",
        random_seed=88,
        evaluation_mode="research_60_20_20",
    )
    stale_time = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    jobs = worker.load_queue()
    for j in jobs:
        if j.job_id == j_local_crash.job_id:
            j.status = "running"
            j.started_at_utc = stale_time
            j.heartbeat_utc = stale_time
            j.current_stage = "strategy_specification"
            j.completed_agents = ["market_analyst"]
        elif j.job_id == j_nim_crash.job_id:
            j.status = "running"
            j.started_at_utc = stale_time
            j.heartbeat_utc = stale_time
            j.current_stage = "post_backtest_review"
            j.completed_agents = ["market_analyst", "strategy_researcher", "risk_analyst"]
    worker.save_queue(jobs)
    storage.atomic_write_json(
        worker.LOCK_REL_PATH,
        {"worker_id": "crashed-worker", "pid": 99999, "acquired_at_utc": stale_time, "heartbeat_utc": stale_time},
        overwrite=True,
    )

    rec = worker.recover_stale_jobs_detailed(stale_after_seconds=60)
    assert rec["reclaimed_stale_lock"] is True
    assert rec["recovered_to_queue"] == 1  # local job requeued
    assert rec["interrupted_no_retry"] == 1  # NVIDIA job NEVER auto-retried!

    after_rec = {j.job_id: j for j in worker.load_queue()}
    assert after_rec[j_local_crash.job_id].status == "queued"
    assert after_rec[j_local_crash.job_id].recovery_attempts == 1
    assert after_rec[j_local_crash.job_id].partial_evidence is not None
    assert after_rec[j_nim_crash.job_id].status == "interrupted"
    assert after_rec[j_nim_crash.job_id].retry_eligible is False
    assert after_rec[j_nim_crash.job_id].partial_evidence["completed_agents"] == [
        "market_analyst",
        "strategy_researcher",
        "risk_analyst",
    ]

    # Process recovered local job to completion
    res_rec = worker.process_one(enforce_min_interval=False)
    assert res_rec["processed"] is True
    assert res_rec["job_id"] == j_local_crash.job_id
    assert res_rec["status"] == "completed"

    # 6. Budget exhaustion (set daily_job_limit to current completed count = 3 -> next job hits budget_exhausted!)
    worker.control("resume", daily_job_limit=3)
    j_budget = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="rsi_signal",
        requested_provider="local_deterministic",
        random_seed=99,
        evaluation_mode="research_60_20_20",
    )
    res_bud = worker.process_one(enforce_min_interval=False)
    assert res_bud["job_id"] == j_budget.job_id
    assert res_bud["status"] == "budget_exhausted"
    assert worker.load_state().status == "paused"

    # 7. Emergency stop halts worker, blocks enqueue AND blocks manual NVIDIA provider calls!
    worker.control("emergency_stop", reason="Dry-run emergency stop drill")
    assert worker.load_state().status == "emergency_stopped"
    assert worker.load_state().emergency_stop is True
    with pytest.raises(EmergencyStopActiveError):
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="ma_crossover",
            random_seed=101,
        )
    with pytest.raises(EmergencyStopActiveError):
        worker.control("enable")

    # Manual NVIDIA provider must also obey emergency stop in SharedBudgetLedger!
    nim = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True),
        storage=storage,
    )
    with pytest.raises(Exception, match="Emergency stop"):
        nim._reserve_token_budget(system_prompt="sys", user_prompt="usr", requested_max_tokens=500)

    # Clear emergency stop + graceful shutdown -> worker stopped cleanly!
    worker.control("clear_emergency_stop")
    worker.control("shutdown")
    final_snap = worker.status_snapshot()
    assert final_snap["state"]["enabled"] is False
    assert final_snap["state"]["status"] == "stopped"
    assert final_snap["lock"]["locked"] is False
    assert final_snap["memory_growth"]["registry_records"] >= 3


# ---------------------------------------------------------------------------
# Phases D, E & G — Shared Budget Atomicity, Failure Taxonomy & Cross-Dataset Overlap
# ---------------------------------------------------------------------------


def test_shared_budget_ledger_enforces_concurrent_reservations_and_quotas(tmp_path: Path) -> None:
    """Shared budget ledger must account for active concurrent reservations across manual & background jobs."""
    storage = ResearchStorage(tmp_path)
    ledger = SharedBudgetLedger(storage)
    ledger.update_policy(
        daily_api_request_limit=8,
        daily_token_limit=20000,
        max_requests_per_job=5,
        max_tokens_per_job=12000,
        min_interval_between_experiments_seconds=0,
    )

    r1 = ledger.reserve_job_budget(source="manual_lab", job_id="m1", requests_needed=5, tokens_needed=12000)
    # V1.4.1 Global Concurrency Gate (=1): overlapping background job MUST be blocked while manual run holds the slot!
    with pytest.raises(ConcurrencyLimitExceededError, match="Global concurrency limit reached"):
        ledger.reserve_job_budget(source="background_worker", job_id="w1", requests_needed=5, tokens_needed=8000)

    # Commit 4 confirmed reqs / 10,000 tokens -> only 4 reqs & 10,000 tokens remain -> 5-request job MUST hit budget limit!
    ledger.commit_job_outcome(reservation_id=r1.reservation_id, succeeded=True, actual_requests=4, actual_tokens=10000)
    with pytest.raises(BudgetLimitExceededError, match="Shared daily API request budget"):
        ledger.reserve_job_budget(source="background_worker", job_id="w1", requests_needed=5, tokens_needed=8000)

    # A 4-request / 8,000-token job fits remaining daily cap and commits cleanly to 8 reqs / 18,000 tokens!
    r2 = ledger.reserve_job_budget(source="background_worker", job_id="w2", requests_needed=4, tokens_needed=8000)
    ledger.commit_job_outcome(reservation_id=r2.reservation_id, succeeded=True, actual_requests=4, actual_tokens=8000)

    snap = ledger.snapshot()
    assert snap["today"]["api_requests"] == 8
    assert snap["today"]["api_tokens"] == 18000
    assert snap["today"]["manual_jobs"] == 1
    assert snap["today"]["background_jobs"] == 1


def test_failure_taxonomy_separates_infra_failure_from_hypothesis_falsification_and_cross_dataset_overlap(
    tmp_path: Path,
) -> None:
    """Infrastructure failure must NEVER mark a hypothesis falsified; overlapping periods across new dataset IDs must flag holdout contamination."""
    # 1. Provider timeout / schema failure -> inconclusive_infra_failure (NOT strategy_failure / falsified)
    infra_cycle: dict[str, Any] = {
        "agent_execution_summary": {"timeout_count": 1, "schema_failure_count": 1},
        "evidence_validation_summary": {"total_contradictions": 0},
        "backtest_summary": {"metrics": {"net_profit": -100.0, "trade_count": 30, "max_drawdown_pct": 4.0, "bars_processed": 4000}},
        "out_of_sample_evaluation": {
            "in_sample": {"metrics": {"net_profit": -50.0}},
            "out_of_sample": {"metrics": {"net_profit": -50.0}},
            "anti_leakage_check": {"passed": True},
        },
        "holdout_exposure": {"holdout_previously_inspected": False},
    }
    cats, is_infra, status = classify_failure_categories(infra_cycle)
    assert is_infra is True
    assert "provider_failure" in cats
    assert "schema_failure" in cats
    assert "strategy_failure" not in cats
    assert status == "inconclusive_infra_failure"

    # 2. Cross-dataset temporal overlap detection: different dataset UUID & SHA covering same period MUST flag overlap!
    storage = ResearchStorage(tmp_path)
    lib = HistoricalMarketLibrary(storage)
    lib.record_holdout_inspection(
        HoldoutExposureRecord(
            symbol="EURUSD",
            timeframe="H1",
            dataset_id="dataset-uuid-original",
            dataset_sha256="sha-original-111",
            period_start_utc="2026-09-28T00:00:00+00:00",
            period_end_utc="2026-12-25T00:00:00+00:00",
            holdout_start_utc="2026-11-27T19:00:00+00:00",
            holdout_end_utc="2026-12-25T00:00:00+00:00",
            experiment_id="exp-orig-001",
            evaluation_mode="regression_70_30",
        )
    )
    ov = lib.check_period_holdout_overlap(
        symbol="EURUSD",
        timeframe="H1",
        holdout_start_utc="2026-12-01T00:00:00+00:00",
        holdout_end_utc="2027-01-15T00:00:00+00:00",
        dataset_sha256="sha-brand-new-222",
        exclude_experiment_id="exp-new-002",
    )
    assert ov["overlapping_period_detected"] is True
    assert ov["overlap_count"] == 1
    assert ov["overlapping_inspections"][0]["cross_dataset_overlap"] is True
    assert ov["overlapping_inspections"][0]["overlap_days"] > 20.0

    # 3. Follow-up proposal generator respects hypothesis discipline (breakout failure + positive autocorr -> NOT rsi mean reversion!)
    reg = ResearchRegistryStore(storage)
    coordinator = ResearchCoordinatorAgent(memory=ResearchMemoryStore(storage))
    out = coordinator.run_cycle(
        _make_eurusd_df(160, start_iso="2026-11-25 00:00:00"),
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref="dataset:overlap-test",
        dataset_id="dataset-uuid-new",
        dataset_sha256="sha-brand-new-222",
        experiment_id="exp-overlap-003",
        strategy_override="breakout",
        evaluation_mode="regression_70_30",
    )
    assert out["holdout_exposure"]["overlapping_period_detected"] is True
    assert out["holdout_exposure"]["holdout_previously_inspected"] is True
    proposals = reg.load_proposals()
    assert len(proposals) >= 1
    assert proposals[-1].auto_execute is False
    assert proposals[-1].status == "proposed_pending_approval"
    assert proposals[-1].proposed_strategy_family != "rsi_signal"
