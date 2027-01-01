"""CONFLUENCE AI V2.1.3 — Adaptive Research, Execution Integrity & Scientific Reconciliation Tests.

Proves all V2.1.3 acceptance criteria offline on isolated namespaces:
  1. Windows `.venv` launcher stub PID resolution & elimination of stale `session_record` overwrites.
  2. Crash/restart recovery idempotency (zero duplicate candidate executions or duplicate trial rows).
  3. Genuine adaptive planning: different eligible research memories produce appropriately different
     candidate plans, strictly excluding sealed holdouts and quarantined records.
  4. Strict anti-repetition deduplication, controlled expansion beyond 20 static blueprints,
     parent-memory traceability, and honest early stop when no justified hypotheses remain.
  5. Idempotent historical campaign trial reconciliation without hardcoding 160 or double-counting
     cost-stress reruns, exact reproductions, or PID-race duplicates.
  6. Auditable non-destructive `MemoryCorrectionRecord` metadata overlays preserving `memory_log.jsonl`
     byte-for-byte, plus native top-level V2.1.3 metadata and complete Objective 4 report sections.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from agents.memory import ResearchMemoryEntry, ResearchMemoryStore
from agents.multiple_testing import (
    TrialRegistryStore,
    reconcile_historical_campaigns_into_trial_registry,
)
from engine.data.protocol import PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE
from engine.execution.lab_controls import LabControlManager
from engine.execution.research_sessions import (
    SEALED_HOLDOUT_CUTOFF_UTC,
    ResearchSessionStore,
    analyze_prior_research_memory,
    build_prioritized_candidate_plan,
    discover_approved_xauusd_datasets,
)
from engine.execution.runtime_workers import EngineBRuntimeLock, run_engine_b_process
from engine.storage import ResearchStorage


def _write_xauusd_parquet(
    storage: ResearchStorage,
    *,
    timeframe: str = "H1",
    bars_pre: int = 440,
    bars_post_holdout: int = 30,
    seed: int = 213,
) -> Path:
    rng = np.random.default_rng(seed)
    step = "1h" if timeframe == "H1" else ("15min" if timeframe == "M15" else "4h")
    pre_end = pd.Timestamp("2026-09-20T00:00:00Z")
    ts_pre = pd.date_range(end=pre_end, periods=bars_pre, freq=step, tz="UTC")
    if bars_post_holdout > 0:
        ts_post = pd.date_range(start=pd.Timestamp("2026-09-28T00:00:00Z"), periods=bars_post_holdout, freq=step, tz="UTC")
        ts = ts_pre.append(ts_post)
    else:
        ts = ts_pre

    n = len(ts)
    t = np.arange(n, dtype=float)
    drift = np.where((t % 110) < 65, 1.2, -0.85)
    noise = rng.normal(0.0, 4.2, size=n)
    close = 2850.0 + np.cumsum(drift + noise)
    open_p = np.roll(close, 1)
    open_p[0] = close[0]
    high = np.maximum(open_p, close) + np.abs(rng.normal(2.4, 1.2, size=n))
    low = np.minimum(open_p, close) - np.abs(rng.normal(2.4, 1.2, size=n))
    df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "tick_volume": rng.integers(90, 550, size=n),
            "spread": np.full(n, 22.0),
        }
    )
    rel = Path(f"market_data/processed/XAUUSD_{timeframe}_20250101_20261015_v213test.parquet")
    out = storage.resolve_safe_path(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return out


# ---------------------------------------------------------------------------
# 1. Execution Integrity: Windows Launcher Stub PID & No Stale Session Overwrite
# ---------------------------------------------------------------------------
def test_v213_windows_launcher_stub_pid_resolution_and_no_stale_session_overwrite(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "stub_pid_race_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=420, bars_post_holdout=20)
    ctrl = LabControlManager(storage)
    sess_store = ResearchSessionStore(storage)
    lock = EngineBRuntimeLock(storage)
    lock_token_box: dict[str, Any] = {}

    class _FakeStubLauncherProc:
        # Different PID from current process (simulates Windows .venv\Scripts\python.exe stub)
        pid = 999997

        def poll(self) -> int | None:
            return None

    def _sim_stub_spawn(_cmd: list[str], _env: dict[str, str], _err: Path) -> Any:
        # Real child interpreter (simulated by current live PID) acquires engine_b.lock
        # AND immediately completes cand-01 & cand-02 in session.json BEFORE launcher returns!
        tok = lock.acquire(worker_id=f"engine-b-{os.getpid()}")
        lock_token_box["token"] = tok
        active = sess_store.get_active_session()
        assert active is not None
        for idx in (0, 1):
            active["candidates"][idx]["status"] = "completed"
            active["candidates"][idx]["backtests_executed"] = 4
            active["candidates"][idx]["qualification_status"] = "REJECTED"
        active["state"] = "RUNNING"
        active["current_stage"] = "BACKTESTING"
        active["completed_evaluations"] = 2
        active["completed_backtests"] = 8
        active["rejected_count"] = 2
        active["worker_pid"] = os.getpid()
        sess_store.save_session(active)
        return _FakeStubLauncherProc()

    t0 = time.monotonic()
    try:
        res = ctrl.ai_research_control(
            "start",
            preset="quick",
            spawn_worker=True,
            worker_spawn_fn=_sim_stub_spawn,
        )
        elapsed = time.monotonic() - t0
    finally:
        if "token" in lock_token_box:
            lock.release(lock_token_box["token"].owner_id)

    assert res["ok"] is True, res
    # Resolved quickly (< 3s) without spinning the full 15s timeout!
    assert elapsed < 3.0
    # Returned actual lock-holding child PID (os.getpid()), NOT stub PID 999997!
    assert res["worker_pid"] == os.getpid()
    # Critical invariant: cand-01 & cand-02 progress was NOT overwritten back to queued!
    persisted = sess_store.load_session(str(res["session_id"]))
    assert persisted is not None
    assert persisted["state"] == "RUNNING"
    assert persisted["completed_evaluations"] == 2
    assert persisted["completed_backtests"] == 8
    assert persisted["candidates"][0]["status"] == "completed"
    assert persisted["candidates"][1]["status"] == "completed"
    assert persisted["candidates"][2]["status"] == "queued"
    assert persisted["launcher_pid"] == 999997
    assert persisted["worker_pid"] == os.getpid()


# ---------------------------------------------------------------------------
# 2. Crash/Restart Recovery Idempotency: Zero Duplicate Evaluations or Trials
# ---------------------------------------------------------------------------
def test_v213_crash_restart_recovery_idempotency_never_duplicates_evaluations_or_trials(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "recovery_idempotency_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=420, bars_post_holdout=20)
    ctrl = LabControlManager(storage)
    sess_store = ResearchSessionStore(storage)

    started = ctrl.ai_research_control("start", preset="quick", spawn_worker=False)
    assert started["ok"] is True
    sid = str(started["session_id"])
    planned = int(started["planned_evaluations"])
    assert planned == 4

    # Run Engine B for 2 ticks -> 1 or 2 candidates complete & persist candidates/*.json
    s1 = run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=2)
    assert s1["ok"] is True
    done_before = int(s1["research_jobs_processed"])
    assert 1 <= done_before <= 2

    # Simulate stale session.json crash corruption: completed candidates reverted to "queued" / stuck "running" with old PID!
    corrupted = sess_store.load_session(sid)
    assert corrupted is not None
    corrupted["candidates"][0]["status"] = "queued"
    if done_before >= 2:
        corrupted["candidates"][1]["status"] = "running"
    corrupted["completed_evaluations"] = 0
    corrupted["completed_backtests"] = 0
    corrupted["worker_pid"] = 777771
    sess_store.save_session(corrupted)

    # Restart Engine B: MUST reconcile already-persisted candidates from disk WITHOUT re-running them,
    # then execute ONLY the remaining (4 - done_before) candidates!
    s2 = run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=8)
    assert s2["ok"] is True
    assert s2["research_jobs_processed"] == 4 - done_before

    final_sess = sess_store.load_session(sid)
    assert final_sess is not None
    assert final_sess["state"] == "COMPLETED"
    assert final_sess["completed_evaluations"] == 4
    assert final_sess["completed_backtests"] == 16  # Strictly 4 * 4, zero double-counting!

    trial_summary = TrialRegistryStore(storage).summarize_counts()
    assert trial_summary["counts"]["actual_strategy_evaluations"] == 4
    assert trial_summary["counts"]["duplicate_evaluation_rows_collapsed"] == 0
    assert trial_summary["statistical_n_trials"] == 4


# ---------------------------------------------------------------------------
# 3. Genuine Adaptive Planning: Different Memories -> Different Candidate Plans
# ---------------------------------------------------------------------------
def test_v213_different_eligible_memories_produce_different_adaptive_plans_and_block_holdouts(tmp_path: Path):
    storage_a = ResearchStorage(tmp_path / "adaptive_ns_a")
    storage_b = ResearchStorage(tmp_path / "adaptive_ns_b")
    for st in (storage_a, storage_b):
        _write_xauusd_parquet(st, timeframe="H1", bars_pre=420, bars_post_holdout=20, seed=11)
        _write_xauusd_parquet(st, timeframe="H4", bars_pre=300, bars_post_holdout=20, seed=12)

    mem_a = ResearchMemoryStore(storage_a)
    mem_b = ResearchMemoryStore(storage_b)

    # Namespace A: breakout H1 promising (failed G6 only), mtf_confluence H1 strongly negative (-$950, 10.8% DD)
    mem_a.append(
        ResearchMemoryEntry(
            entry_id="mem-a-breakout-pos",
            category="rejected_hypothesis",
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.3)",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id="sess-prior-a",
            summary="[XAUUSD H1 breakout] Positive val net $+1510.00, 1.5x $+1460.00, DD 3.10%; failed G6 only.",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence={
                "strategy_name": "breakout",
                "timeframe": "H1",
                "params": {"entry_window": 24, "exit_window": 12, "direction_mode": "long_only"},
                "risk_config": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
                "val_net_usd": 1510.0,
                "val_1_5x_net_usd": 1460.0,
                "val_max_dd_pct": 3.10,
                "val_trades": 110,
                "train_trades": 150,
                "failed_gates": ["G6_statistical_reliability"],
            },
        )
    )
    mem_a.append(
        ResearchMemoryEntry(
            entry_id="mem-a-mtf-neg",
            category="rejected_hypothesis",
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.3)",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id="sess-prior-a",
            summary="[XAUUSD H1 mtf_confluence] Rejected negative val net $-950.00, DD 10.80%.",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence={
                "strategy_name": "mtf_confluence",
                "timeframe": "H1",
                "val_net_usd": -950.0,
                "val_1_5x_net_usd": -1120.0,
                "val_max_dd_pct": 10.80,
                "val_trades": 95,
                "failed_gates": ["G1_positive_oos_expectancy", "G4_cost_stress_resilience"],
            },
        )
    )

    # Namespace B: mtf_confluence H1 promising (failed G6 only), breakout H1 strongly negative (-$1100, 11.5% DD)
    mem_b.append(
        ResearchMemoryEntry(
            entry_id="mem-b-mtf-pos",
            category="rejected_hypothesis",
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.3)",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id="sess-prior-b",
            summary="[XAUUSD H1 mtf_confluence] Positive val net $+1420.00, 1.5x $+1330.00, DD 2.90%; failed G6 only.",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence={
                "strategy_name": "mtf_confluence",
                "timeframe": "H1",
                "params": {"htf_bar_ratio": 4, "htf_fast_bars": 8, "htf_slow_bars": 21, "ltf_fast_window": 8, "ltf_slow_window": 24, "direction_mode": "bidirectional"},
                "risk_config": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
                "val_net_usd": 1420.0,
                "val_1_5x_net_usd": 1330.0,
                "val_max_dd_pct": 2.90,
                "val_trades": 92,
                "train_trades": 140,
                "failed_gates": ["G6_statistical_reliability"],
            },
        )
    )
    mem_b.append(
        ResearchMemoryEntry(
            entry_id="mem-b-breakout-neg",
            category="rejected_hypothesis",
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.3)",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id="sess-prior-b",
            summary="[XAUUSD H1 breakout] Rejected negative val net $-1100.00, DD 11.50%.",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence={
                "strategy_name": "breakout",
                "timeframe": "H1",
                "val_net_usd": -1100.0,
                "val_1_5x_net_usd": -1250.0,
                "val_max_dd_pct": 11.50,
                "val_trades": 100,
                "failed_gates": ["G1_positive_oos_expectancy", "G4_cost_stress_resilience"],
            },
        )
    )

    # Seed BOTH a sealed holdout entry AND a quarantined entry into Namespace A — neither may leak into planning!
    mem_a.append(
        ResearchMemoryEntry(
            entry_id="mem-a-holdout-secret",
            category="backtest_outcome",
            epistemic_label="backtest_result",
            agent="Holdout Test",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id="sess-holdout",
            summary="[XAUUSD H1 rsi_signal] Sealed holdout result $+99999.",
            evidence_classification="holdout_direct",
            is_holdout_result=True,
            derived_from_holdout=True,
            evidence={"strategy_name": "rsi_signal", "timeframe": "H1", "val_net_usd": 99999.0},
        )
    )
    mem_a.append(
        ResearchMemoryEntry(
            entry_id="mem-a-quarantined",
            category="backtest_outcome",
            epistemic_label="backtest_result",
            agent="Quarantined Test",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id="sess-bad",
            summary="[XAUUSD H1 ma_crossover] Quarantined defective entry $+55555.",
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence={"strategy_name": "ma_crossover", "timeframe": "H1", "val_net_usd": 55555.0},
        )
    )
    mem_a.append_correction(
        target_entry_id="mem-a-quarantined",
        correction_type="evidence_defect_superseded",
        retrieval_eligible=False,
        reason="Quarantined defective test entry.",
    )

    ds_a = discover_approved_xauusd_datasets(storage_a)
    ds_b = discover_approved_xauusd_datasets(storage_b)
    plan_a, ctx_a = build_prioritized_candidate_plan(storage=storage_a, available_datasets=ds_a, planned_count=6)
    plan_b, ctx_b = build_prioritized_candidate_plan(storage=storage_b, available_datasets=ds_b, planned_count=6)

    # Holdout & quarantined entries strictly excluded from planning
    assert ctx_a["holdout_memory_records_excluded"] == 1
    assert ctx_a["quarantined_memory_records_excluded"] == 1
    assert "mem-a-holdout-secret" not in ctx_a["memory_ids_referenced"]
    assert "mem-a-quarantined" not in ctx_a["memory_ids_referenced"]

    # Namespace A prioritizes breakout refinements traced to mem-a-breakout-pos & avoids mtf_confluence H1
    assert plan_a[0]["strategy_name"] == "breakout"
    assert "mem-a-breakout-pos" in plan_a[0]["parent_memory_ids"]
    assert all(not (c["strategy_name"] == "mtf_confluence" and c["timeframe"] == "H1") for c in plan_a)
    assert any(ap["strategy_name"] == "mtf_confluence" and "mem-a-mtf-neg" in ap["memory_entry_ids"] for ap in ctx_a["avoided_patterns"])

    # Namespace B prioritizes mtf_confluence refinements traced to mem-b-mtf-pos & avoids breakout H1
    assert plan_b[0]["strategy_name"] == "mtf_confluence"
    assert "mem-b-mtf-pos" in plan_b[0]["parent_memory_ids"]
    assert all(not (c["strategy_name"] == "breakout" and c["timeframe"] == "H1") for c in plan_b)
    assert any(ap["strategy_name"] == "breakout" and "mem-b-breakout-neg" in ap["memory_entry_ids"] for ap in ctx_b["avoided_patterns"])

    # Prove plans are genuinely distinct
    assert [c["canonical_fingerprint"] for c in plan_a] != [c["canonical_fingerprint"] for c in plan_b]


# ---------------------------------------------------------------------------
# 4. Anti-Repetition, Expansion Beyond 20 Blueprints & Honest Early Stop
# ---------------------------------------------------------------------------
def test_v213_prevents_identical_repetitions_expands_beyond_20_and_stops_early_when_exhausted(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "adaptive_chain_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=420, bars_post_holdout=20, seed=41)
    _write_xauusd_parquet(storage, timeframe="H4", bars_pre=300, bars_post_holdout=20, seed=42)
    ctrl = LabControlManager(storage)
    sess_store = ResearchSessionStore(storage)

    # Session 1 (Quick, 4 candidates)
    st1 = ctrl.ai_research_control("start", preset="quick", spawn_worker=False)
    assert st1["ok"] is True
    sid1 = str(st1["session_id"])
    assert run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=6)["ok"] is True
    rep1 = sess_store.load_report(sid1)
    assert rep1 is not None and rep1["status"] == "COMPLETED"
    fps1 = {c["canonical_fingerprint"] for c in rep1["candidates"]}
    assert len(fps1) == 4

    # Verify Session 1 newly admitted memory entries have native V2.1.3 top-level protocol/cutoff/partition metadata!
    mems1 = ResearchMemoryStore(storage).read_all()
    assert len(mems1) == rep1["counts"]["memory_admitted"]
    for m in mems1:
        assert m.evaluation_mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE
        assert m.exclusive_cutoff_utc == SEALED_HOLDOUT_CUTOFF_UTC
        assert m.dataset_sha256
        assert m.training_period is not None
        assert m.validation_period is not None

    # Session 2 (Quick, 4 candidates): MUST adapt to Session 1's memory, prevent repeating Session 1's 4 configs!
    st2 = ctrl.ai_research_control("start", preset="quick", spawn_worker=False)
    assert st2["ok"] is True
    sid2 = str(st2["session_id"])
    assert run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=6)["ok"] is True
    rep2 = sess_store.load_report(sid2)
    assert rep2 is not None and rep2["status"] == "COMPLETED"
    fps2 = {c["canonical_fingerprint"] for c in rep2["candidates"]}
    assert len(fps2) == 4
    assert fps1.isdisjoint(fps2)  # ZERO repeated identical configurations!
    assert rep2["duplicates_prevented"]["count"] >= 4
    assert rep2["previous_findings_utilized"]["eligible_memory_records_analyzed"] >= 4
    assert len(rep2["newly_generated_hypotheses"]) == 4
    assert len(rep2["lessons_learned"]) >= 1
    assert rep2["multiple_testing"]["cumulative_n_trials"] == 8
    assert len(rep2["multiple_testing"]["campaign_breakdown"]) == 2

    # Prove controlled parameter exploration expands well beyond the 20 static blueprints!
    ds = discover_approved_xauusd_datasets(storage)
    large_plan, large_ctx = build_prioritized_candidate_plan(storage=storage, available_datasets=ds, planned_count=35)
    assert len(large_plan) > 20
    assert large_ctx["exploration_beyond_20_blueprints_selected"] > 0
    assert len({c["canonical_fingerprint"] for c in large_plan}) == len(large_plan)
    assert {c["canonical_fingerprint"] for c in large_plan}.isdisjoint(fps1 | fps2)

    # Prove early stop when all justified hypotheses in a bounded scope are exhausted (rsi_signal only, H1 only)
    st_rsi = ctrl.ai_research_control(
        "start",
        preset="quick",
        strategy_scope="rsi_signal only h1 only",
        spawn_worker=False,
    )
    assert st_rsi["ok"] is True
    assert st_rsi["planned_evaluations"] == 1  # Stopped early below 4 rather than padding!
    assert run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=3)["ok"] is True

    # Keep running bounded rsi_signal refinements until exhausted -> MUST refuse to repeat!
    exhausted_resp = None
    for _ in range(4):
        resp = ctrl.ai_research_control(
            "start",
            preset="quick",
            strategy_scope="rsi_signal only h1 only",
            spawn_worker=False,
        )
        if not resp["ok"]:
            exhausted_resp = resp
            break
        assert run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=4)["ok"] is True
    assert exhausted_resp is not None
    assert exhausted_resp["code"] == "no_new_hypotheses_remaining"
    assert exhausted_resp["duplicates_prevented"] >= 1


# ---------------------------------------------------------------------------
# 5. Historical Trial Reconciliation (No Hardcoded 160, No Double Counting)
# ---------------------------------------------------------------------------
def test_v213_reconciles_historical_trials_without_hardcoding_or_double_counting(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "trial_reconcile_lab")
    store = TrialRegistryStore(storage)

    # Existing registry: 2 V1.6.1 evals + 1 V1.6.1 regression check + 1 V1.7.2 spec evaluated twice (cost stress) + 2 V2.1.2 specs with 1 PID-race dup
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="p", strategy_spec_id="v161-arm2", experiment_id="v161-four-arm-xauusd-h1-ablation-arm2")
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="p", strategy_spec_id="v161-arm3", experiment_id="v161-four-arm-xauusd-h1-ablation-arm3")
    store.record_event(event_type="repeated_regression_check", symbol="XAUUSD", timeframe="H1", evaluation_protocol="p", strategy_spec_id="v161-arm1", experiment_id="v161-four-arm-xauusd-h1-ablation-arm1")
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="M15", evaluation_protocol="p", strategy_spec_id="v172-spec-1", canonical_experiment_fingerprint="fp-v172-train", experiment_id="b605e38b_test")
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="M15", evaluation_protocol="p", strategy_spec_id="v172-spec-1", canonical_experiment_fingerprint="fp-v172-stress", experiment_id="b605e38b_test")
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="p", strategy_spec_id="bp-1", canonical_experiment_fingerprint="fp-bp-1", experiment_id="res-dup-test")
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="p", strategy_spec_id="bp-1", canonical_experiment_fingerprint="fp-bp-1", experiment_id="res-dup-test")
    store.record_event(event_type="actual_strategy_evaluation", symbol="XAUUSD", timeframe="H1", evaluation_protocol="p", strategy_spec_id="bp-2", canonical_experiment_fingerprint="fp-bp-2", experiment_id="res-dup-test")

    # Seed realistic Operations 05–08 archive files under archives/
    arch = storage.root / "archives"
    op5_dir = arch / "operation05_historical_validation_test"
    op5_dir.mkdir(parents=True)
    (op5_dir / "operation05_manifest_inventory.json").write_text(
        json.dumps({
            "operation_id": "operation05_test",
            "arms": [
                {"experiment_id": f"OP05-A-{i}", "arm_fingerprint": f"op05-fp-{i}", "instrument": "XAUUSD", "timeframe": "M15"}
                for i in range(1, 4)
            ],
        }),
        encoding="utf-8",
    )

    op6_dir = arch / "operation06_diversified_ai_research_test"
    op6_dir.mkdir(parents=True)
    op6_rows = [
        {"trial_id": f"OP06-T0{i}", "cost_scenario": "1.0x_baseline", "strategy_config_hash": f"op06-fp-{i}", "instrument": "XAUUSD", "timeframe": "H1", "strategy_name": "breakout"}
        for i in range(1, 5)
    ] + [
        {"trial_id": "OP06-CS01", "cost_scenario": "1.5x_execution_aware_rerun", "strategy_config_hash": "op06-fp-1", "instrument": "XAUUSD", "timeframe": "H1", "strategy_name": "breakout"},
        {"trial_id": "OP06-CS02", "cost_scenario": "2.0x_execution_aware_rerun", "strategy_config_hash": "op06-fp-1", "instrument": "XAUUSD", "timeframe": "H1", "strategy_name": "breakout"},
    ]
    (op6_dir / "operation06_trial_registry.jsonl").write_text("\n".join(json.dumps(r) for r in op6_rows) + "\n", encoding="utf-8")

    op7_dir = arch / "operation07_live_ai_targeted_research_test"
    op7_dir.mkdir(parents=True)
    op7_rows = [
        {"trial_id": f"OP07-T0{i}", "stress": None, "config_sha256": f"op07-fp-{i}", "instrument": "EURUSD" if i == 3 else "XAUUSD", "timeframe": "H4" if i == 3 else "H1", "strategy": "volatility_filtered_trend"}
        for i in range(1, 4)
    ] + [
        {"trial_id": "OP07-CS01", "stress": {"cost_multiplier": 1.5}, "config_sha256": "op07-fp-3", "instrument": "EURUSD", "timeframe": "H4", "strategy": "volatility_filtered_trend"},
    ]
    (op7_dir / "operation07_trial_registry.jsonl").write_text("\n".join(json.dumps(r) for r in op7_rows) + "\n", encoding="utf-8")

    op8_dir = arch / "genesis_iii_test"
    op8_dir.mkdir(parents=True)
    (op8_dir / "operation08_trial_registry.json").write_text(
        json.dumps({
            "trials": [
                {"trial_id": "OP08-T01", "trial_kind": "DIAGNOSTIC_EXACT_REPRODUCTION", "full_config_fingerprint": "op08-repro-1", "instrument": "XAUUSD", "timeframe": "H1", "strategy_name": "bidirectional_structure"},
                {"trial_id": "OP08-T02", "trial_kind": "NEW_MATCHED_CONTROL", "full_config_fingerprint": "op08-new-2", "instrument": "EURUSD", "timeframe": "H4", "strategy_name": "volatility_filtered_trend"},
                {"trial_id": "OP08-T04", "trial_kind": "NEW_SINGLE_FACTOR_VARIANT", "full_config_fingerprint": "op08-new-4", "instrument": "XAUUSD", "timeframe": "H1", "strategy_name": "bidirectional_structure"},
            ]
        }),
        encoding="utf-8",
    )

    r1 = reconcile_historical_campaigns_into_trial_registry(storage)
    assert r1["before_n_trials"] == 5  # 2 (V1.6.1) + 1 (V1.7.2 dedup) + 2 (res-dup-test dedup)
    assert r1["appended_evaluations"] == 12  # 3 (OP05) + 4 (OP06) + 3 (OP07) + 2 (OP08 new)
    assert r1["appended_regression_checks"] == 1  # OP08-T01 exact reproduction
    assert r1["excluded_cost_stress_reruns"] == 3  # 2 OP06 + 1 OP07
    assert r1["after_n_trials"] == 17  # Dynamically computed, NOT hardcoded!

    # Second pass MUST be strictly idempotent (zero duplicate rows appended!)
    r2 = reconcile_historical_campaigns_into_trial_registry(storage)
    assert r2["appended_evaluations"] == 0
    assert r2["appended_regression_checks"] == 0
    assert r2["after_n_trials"] == 17

    # XAUUSD-scoped count excludes EURUSD trials (OP07-T03 + OP08-T02 = 2) -> 15
    xau_sum = store.summarize_counts(symbol="XAUUSD")
    assert xau_sum["statistical_n_trials"] == 15


# ---------------------------------------------------------------------------
# 6. Non-Destructive Memory Metadata Overlays Preserving Original memory_log.jsonl
# ---------------------------------------------------------------------------
def test_v213_non_destructive_memory_metadata_correction_preserves_original_log(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "mem_overlay_lab")
    mem_store = ResearchMemoryStore(storage)
    sid = "res-legacy-v212"
    cid = "cand-01-xau_h1_breakout_long_v1"

    # Persist legacy V2.1.2 candidate artifact
    cand_rel = Path("experiments/research_sessions") / sid / "candidates" / f"{cid}.json"
    storage.atomic_write_json(
        cand_rel,
        {
            "candidate_id": cid,
            "strategy_name": "breakout",
            "timeframe": "H1",
            "params": {"entry_window": 24, "exit_window": 12, "direction_mode": "long_only"},
            "risk_config": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
            "canonical_fingerprint": "deadbeef1234567890abcdef",
            "dataset": {
                "filename": "XAUUSD_H1_test.parquet",
                "sha256": "a" * 64,
                "exclusive_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
                "training_period": {"start_utc": "2022-01-01T00:00:00+00:00", "end_utc": "2024-11-01T00:00:00+00:00", "bars": 1000},
                "validation_period": {"start_utc": "2024-11-01T01:00:00+00:00", "end_utc": "2026-09-27T23:00:00+00:00", "bars": 500},
            },
        },
        overwrite=True,
    )

    # Persist legacy V2.1.2 memory record with default regression_70_30 and exclusive_cutoff_utc=None
    mem_store.append(
        ResearchMemoryEntry(
            entry_id="mem-legacy-01",
            category="rejected_hypothesis",
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.2)",
            symbol="XAUUSD",
            timeframe="H1",
            experiment_id=sid,
            summary="[XAUUSD H1 breakout] Rejected legacy entry.",
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence={"session_id": sid, "candidate_id": cid, "val_net_usd": 1481.7, "val_1_5x_net_usd": 1456.02, "val_max_dd_pct": 3.88, "failed_gates": ["G6_statistical_reliability"]},
        )
    )

    before_sha = hashlib.sha256(mem_store.log_path.read_bytes()).hexdigest()
    m1 = mem_store.apply_v212_session_metadata_corrections(session_id=sid)
    m2 = mem_store.apply_v212_session_metadata_corrections(session_id=sid)
    after_sha = hashlib.sha256(mem_store.log_path.read_bytes()).hexdigest()

    assert before_sha == after_sha  # Original memory_log.jsonl 100% untouched!
    assert m1["overlays_created"] == 1
    assert m2["overlays_created"] == 0
    corrs = mem_store.load_corrections()
    assert len(corrs) == 1
    assert corrs[0].correction_type == "provenance_overlay"
    assert corrs[0].retrieval_eligible is True
    assert corrs[0].corrected_facts["evaluation_mode"] == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE
    assert corrs[0].corrected_facts["exclusive_cutoff_utc"] == SEALED_HOLDOUT_CUTOFF_UTC
    assert corrs[0].corrected_facts["dataset_sha256"] == "a" * 64

    # Analyzer cleanly reads corrected metadata and recognizes the entry as a promising breakout seed
    analysis = analyze_prior_research_memory(storage, symbol="XAUUSD")
    assert analysis["eligible_memory_records_analyzed"] == 1
    assert len(analysis["promising_patterns"]) == 1
    assert analysis["promising_patterns"][0]["memory_entry_id"] == "mem-legacy-01"
    assert analysis["promising_patterns"][0]["strategy_name"] == "breakout"


# ---------------------------------------------------------------------------
# 7. Multiline Long Research Objective Preservation & 5,000-Char Boundary
# ---------------------------------------------------------------------------
def test_v213_multiline_long_research_objective_preservation_cli_b64_and_boundaries(tmp_path: Path):
    import base64
    import subprocess
    import sys

    storage = ResearchStorage(tmp_path / "long_objective_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=420, bars_post_holdout=20, seed=77)
    ctrl = LabControlManager(storage)
    sess_store = ResearchSessionStore(storage)

    # 1) Boundary > 5,000 characters MUST be explicitly rejected (zero silent truncation!)
    too_long = "A" * 5001
    rej = ctrl.ai_research_control("start", objective=too_long, preset="quick", spawn_worker=False)
    assert rej["ok"] is False
    assert rej["code"] == "objective_too_long"
    assert rej["provided_length"] == 5001
    assert rej["max_length"] == 5000

    # 2) Exact 5,000-character multiline objective MUST be accepted cleanly
    exact_5000 = ("Paragraph 1: Investigate XAUUSD H1 breakout & volatility-filtered trend.\n\n" + ("X" * 4930))[:5000]
    assert len(exact_5000) == 5000
    ok_5000 = ctrl.ai_research_control("start", objective=exact_5000, preset="quick", spawn_worker=False)
    assert ok_5000["ok"] is True
    assert ok_5000["objective"] == exact_5000
    assert ctrl.ai_research_control("stop", spawn_worker=False)["ok"] is True

    # 3) Realistic 4,700+ char multi-paragraph objective via CLI `--objective-b64` preserves paragraphs,
    #    quotes, symbols, and Unicode losslessly through manifest, session, planner, report.json & report.md!
    paragraph_block = (
        "Phase 1 — Adaptive Hypothesis Focus (XAUUSD H1/H4)\n"
        "- Evaluate volatility-filtered trend & breakout refinements under 1.5x–2.0x spread/slippage stress.\n"
        "- Keep drawdown strictly below 5.0% demo ceiling and verify trades ≥ 30 per split.\n"
        "- Notes: preserve \"quoted parameters\", $10,000 virtual capital, and zero sealed holdout access.\n\n"
    )
    long_multiline = (paragraph_block * 14).strip()
    assert 4000 <= len(long_multiline) <= 5000
    assert "\n\n" in long_multiline

    b64_payload = base64.b64encode(long_multiline.encode("utf-8")).decode("ascii")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "engine.cli",
            "--data-root",
            str(storage.root),
            "v21-control",
            "--control",
            "ai_research",
            "--action",
            "start",
            "--preset",
            "quick",
            "--objective-b64",
            b64_payload,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    cli_res = json.loads(proc.stdout)
    assert cli_res["ok"] is True, cli_res
    sid = str(cli_res["session_id"])
    assert cli_res["objective"] == long_multiline

    # Verify manifest & planner received the complete objective verbatim
    manifest = json.loads(storage.resolve_safe_path(sess_store.manifest_file_rel(sid)).read_text(encoding="utf-8"))
    assert manifest["objective"] == long_multiline
    assert manifest["prior_evidence_context"]["objective_passed_to_planner"] is True
    assert manifest["prior_evidence_context"]["objective_char_count"] == len(long_multiline)
    assert "does not interpret unrestricted natural-language" in manifest["prior_evidence_context"]["objective_interpretation_note"]

    # Execute session through Engine B and verify complete objective in report.json & report.md
    assert run_engine_b_process(storage=storage, poll_interval_seconds=0.05, max_ticks=6)["ok"] is True
    report = sess_store.load_report(sid)
    assert report is not None and report["status"] == "COMPLETED"
    assert report["objective"] == long_multiline
    md_text = storage.resolve_safe_path(sess_store.report_md_rel(sid)).read_text(encoding="utf-8")
    assert "## Research Objective" in md_text
    assert long_multiline in md_text

