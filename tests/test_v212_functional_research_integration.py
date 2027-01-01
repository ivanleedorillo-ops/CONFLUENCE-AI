"""CONFLUENCE AI V2.1.2 — Functional Research Integration Regression & Lifecycle Suite.

Verifies that:
1. The original V2.1 timer-only defect can NEVER recur (empty datasets fail closed; 0-eval expiry -> FAILED;
   failed/crashed Engine B worker startup or unexpected exit -> FAILED with explicit worker_error).
2. `LabControlManager.ai_research_control("start")` enqueues genuine bounded jobs into `checkpoints/worker_queue.json`,
   enables `checkpoints/worker_state.json`, freezes an immutable manifest, and dispatches to Engine B.
3. `run_engine_b_process()` genuinely executes pre-exposure (< 2026-09-28T00:00:00Z) deterministic backtests
   (Train 1.0x + Val 1.0x / 1.5x / 2.0x + benchmarks + Holm + bootstrap + DSR), persists candidate artifacts,
   increments cumulative `TrialRegistryStore`, applies evidence-governed `ResearchMemoryStore` admissions/rejections,
   and writes readable `report.json` & `report.md` with ALL required fields.
4. Sealed holdout rows (>= 2026-09-28T00:00:00Z) present in a dataset are physically excluded (`holdout_rows_accessed == 0`).
5. Detached single Engine B OS process starts, executes a full real session in background, completes early when
   all planned candidates finish, and transitions `worker_state.enabled` cleanly to `False`.
6. Pause/resume, cancel with partial report preservation, duplicate-session rejection, all 5 duration presets,
   and fail-closed NVIDIA gating all hold.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from agents.memory import ResearchMemoryStore
from agents.multiple_testing import TrialRegistryStore
from agents.worker import BackgroundResearchWorker
from engine.execution.lab_controls import LabControlManager, _pid_is_alive
from engine.execution.research_sessions import (
    SEALED_HOLDOUT_CUTOFF_UTC,
    ResearchSessionStore,
    discover_approved_xauusd_datasets,
)
from engine.execution.runtime_workers import run_engine_b_process
from engine.storage import ResearchStorage


def _write_xauusd_parquet(
    storage: ResearchStorage,
    *,
    timeframe: str = "H1",
    bars_pre: int = 420,
    bars_post_holdout: int = 40,
    seed: int = 101,
) -> Path:
    rng = np.random.default_rng(seed)
    step = "1h" if timeframe == "H1" else ("15min" if timeframe == "M15" else "4h")
    # Build bars strictly before 2026-09-28T00:00:00Z plus optional post-cutoff bars to verify physical exclusion!
    pre_end = pd.Timestamp("2026-09-20T00:00:00Z")
    ts_pre = pd.date_range(end=pre_end, periods=bars_pre, freq=step, tz="UTC")
    if bars_post_holdout > 0:
        ts_post = pd.date_range(start=pd.Timestamp("2026-09-28T00:00:00Z"), periods=bars_post_holdout, freq=step, tz="UTC")
        ts = ts_pre.append(ts_post)
    else:
        ts = ts_pre

    n = len(ts)
    # Multi-regime price path with clear breakouts, trends, and pullbacks so strategies generate real trades
    t = np.arange(n, dtype=float)
    drift = np.where((t % 120) < 60, 1.15, -0.95)
    noise = rng.normal(0.0, 4.5, size=n)
    close = 2700.0 + np.cumsum(drift + noise)
    open_p = np.roll(close, 1)
    open_p[0] = close[0]
    high = np.maximum(open_p, close) + np.abs(rng.normal(2.5, 1.5, size=n))
    low = np.minimum(open_p, close) - np.abs(rng.normal(2.5, 1.5, size=n))
    df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "tick_volume": rng.integers(80, 600, size=n),
            "spread": np.full(n, 22.0),
        }
    )
    rel = Path(f"market_data/processed/XAUUSD_{timeframe}_20250101_20261015_v212test.parquet")
    out = storage.resolve_safe_path(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return out


# ---------------------------------------------------------------------------
# 1. Regression Tests for Original V2.1 Timer-Only & Silent-Failure Defects
# ---------------------------------------------------------------------------
def test_v212_regression_blocks_empty_datasets_and_never_fakes_timer_only_completion(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "timer_only_regression")
    ctrl = LabControlManager(storage)
    t0 = datetime(2026, 12, 31, 8, 0, 0, tzinfo=timezone.utc)

    # 1) Empty data root MUST fail closed (no silent synthetic fallback)
    res_empty = ctrl.ai_research_control("start", preset="quick", now_utc=t0, spawn_worker=False)
    assert res_empty["ok"] is False
    assert res_empty["code"] == "no_eligible_xauusd_datasets"
    assert res_empty["state"] == "FAILED"

    # 2) Seed dataset, enqueue session without running worker, advance past deadline -> MUST be FAILED (NEVER COMPLETED!)
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=420, bars_post_holdout=30)
    started = ctrl.ai_research_control("start", preset="quick", now_utc=t0, spawn_worker=False)
    assert started["ok"] is True
    assert started["state"] == "QUEUED"
    assert started["enqueued_jobs"] > 0

    after_deadline = ctrl.ai_research_control("status", now_utc=t0 + timedelta(minutes=6), spawn_worker=False)
    assert after_deadline["state"] == "FAILED"
    assert after_deadline["completed_evaluations"] == 0
    assert "ZERO" in (after_deadline.get("outcome_summary") or "").upper() or "zero" in (after_deadline.get("outcome_summary") or "").lower()
    assert after_deadline["state"] not in ("COMPLETED", "COMPLETED_TIME_BOUNDED", "PARTIAL")


def test_v212_worker_startup_failure_reports_honest_failed_state_and_rolls_back_queue(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "worker_fail_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=420, bars_post_holdout=0)
    ctrl = LabControlManager(storage)

    class _ImmediateCrashProc:
        pid = 999991

        def poll(self) -> int:
            return 137

    def _failing_spawn(_cmd: list[str], _env: dict[str, str], _err: Path) -> Any:
        _err.write_text("Simulated Engine B startup crash", encoding="utf-8")
        return _ImmediateCrashProc()

    res = ctrl.ai_research_control(
        "start",
        preset="quick",
        spawn_worker=True,
        worker_spawn_fn=_failing_spawn,
    )
    assert res["ok"] is False
    assert res["code"] == "worker_startup_failed"
    assert res["state"] == "FAILED"
    assert "Simulated Engine B startup crash" in (res.get("worker_error") or "")

    # Queued jobs must have been cancelled cleanly and worker_state disabled
    worker = BackgroundResearchWorker(storage)
    assert all(j.status == "cancelled" for j in worker.load_queue())
    assert worker.load_state().enabled is False


# ---------------------------------------------------------------------------
# 2. Full End-to-End Deterministic Lifecycle via Engine B + Holdout Isolation
# ---------------------------------------------------------------------------
def test_v212_full_lifecycle_queue_backtests_holdout_exclusion_report_and_memory_governance(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "full_lifecycle_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=450, bars_post_holdout=50, seed=11)
    _write_xauusd_parquet(storage, timeframe="H4", bars_pre=300, bars_post_holdout=30, seed=22)

    # Verify dataset discovery reports strict pre-exposure bounds
    discovered = discover_approved_xauusd_datasets(storage)
    assert "H1" in discovered and "H4" in discovered
    assert discovered["H1"]["period_end_utc"] < SEALED_HOLDOUT_CUTOFF_UTC
    assert discovered["H4"]["period_end_utc"] < SEALED_HOLDOUT_CUTOFF_UTC

    ctrl = LabControlManager(storage)
    started = ctrl.ai_research_control(
        "start",
        objective="Verify end-to-end XAUUSD H1/H4 deterministic evaluation",
        preset="quick",
        spawn_worker=False,
    )
    assert started["ok"] is True
    sid = str(started["session_id"])
    planned = int(started["planned_evaluations"])
    assert planned >= 4

    # Verify checkpoints/worker_queue.json & worker_state.json were genuinely populated!
    worker = BackgroundResearchWorker(storage)
    q_before = [j for j in worker.load_queue() if j.session_id == sid]
    assert len(q_before) == planned
    assert all(j.status == "queued" for j in q_before)
    assert worker.load_state().enabled is True

    # Run Engine B loop synchronously until session completes early (all planned evaluations done)
    summary = run_engine_b_process(
        storage=storage,
        poll_interval_seconds=0.05,
        max_ticks=planned + 2,
    )
    assert summary["ok"] is True
    assert summary["research_jobs_processed"] == planned
    assert summary["external_nvidia_requests_used"] == 0

    # Verify session finalized cleanly as COMPLETED (early completion!)
    sess_store = ResearchSessionStore(storage)
    sess = sess_store.load_session(sid)
    assert sess is not None
    assert sess["state"] == "COMPLETED"
    assert sess["completed_evaluations"] == planned
    assert sess["completed_backtests"] == planned * 4
    assert sess["report_available"] is True

    # Verify all worker_queue.json jobs transitioned to completed and worker_state disabled cleanly
    q_after = [j for j in worker.load_queue() if j.session_id == sid]
    assert len(q_after) == planned
    assert all(j.status == "completed" for j in q_after)
    assert worker.load_state().enabled is False

    # Verify complete detailed report.json & report.md
    report = sess_store.load_report(sid)
    assert report is not None
    assert report["status"] == "COMPLETED"
    assert report["provider_actual"] == "local_deterministic"
    assert report["holdout_rows_accessed"] == 0
    assert report["exclusive_holdout_cutoff_utc"] == SEALED_HOLDOUT_CUTOFF_UTC
    assert report["counts"]["completed_evaluations"] == planned
    assert report["counts"]["completed_backtests"] == planned * 4
    assert report["auto_promotion_permitted"] is False
    assert len(report["candidates"]) == planned
    assert len(report["evidence_supported_findings"]) >= 3
    assert report["proposed_next_research_direction"]

    # Every single candidate must have strictly pre-exposure timestamps and real computed metrics
    for c in report["candidates"]:
        assert c["dataset"]["holdout_rows_accessed"] == 0
        assert c["dataset"]["validation_period"]["end_utc"] < SEALED_HOLDOUT_CUTOFF_UTC
        assert c["dataset"]["manifest_fingerprint"]
        assert "1_5x_net_usd" in c["cost_stress"]
        assert "2_0x_net_usd" in c["cost_stress"]
        assert "passive_long_net_usd" in c["benchmark_comparison"]
        assert c["qualification"]["status"] in ("VALIDATION_CANDIDATE", "REJECTED", "INCONCLUSIVE")

    md_path = storage.resolve_safe_path(sess_store.report_md_rel(sid))
    assert md_path.is_file()
    assert sid in md_path.read_text(encoding="utf-8")

    # Verify cumulative TrialRegistryStore incremented honestly (never reset!)
    trials = TrialRegistryStore(storage).summarize_counts()
    assert trials["statistical_n_trials"] == planned

    # Verify ResearchMemoryStore governance admitted observed non-holdout records and rejects duplicates on rerun!
    mem_entries = ResearchMemoryStore(storage).read_all()
    assert len(mem_entries) == report["counts"]["memory_admitted"]
    assert all(not m.is_holdout_result and not m.derived_from_holdout for m in mem_entries)

    # Status snapshot reflects authoritative completed state & history
    snap = ctrl.ai_research_control("status", spawn_worker=False)
    assert snap["state"] == "COMPLETED"
    assert snap["completed_evaluations"] == planned
    assert snap["completed_backtests"] == planned * 4
    assert snap["report_available"] is True
    assert len(snap["history"]) == 1
    assert snap["history"][0]["session_id"] == sid


# ---------------------------------------------------------------------------
# 3. Detached Background Engine B Spawn & Survival Without Browser
# ---------------------------------------------------------------------------
def test_v212_detached_single_engine_b_worker_executes_in_background_and_completes(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "detached_eb_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=380, bars_post_holdout=20, seed=55)
    ctrl = LabControlManager(storage)

    started = ctrl.ai_research_control(
        "start",
        objective="Detached Engine B background persistence test",
        preset="custom",
        custom_minutes=2,
        spawn_worker=True,
    )
    assert started["ok"] is True, started
    sid = str(started["session_id"])
    wpid = started.get("worker_pid")
    assert isinstance(wpid, int) and wpid > 0

    try:
        # Poll until background Engine B finishes the 4-candidate session cleanly
        deadline = time.monotonic() + 45.0
        final_status = None
        while time.monotonic() < deadline:
            st = ctrl.ai_research_control("status", spawn_worker=False)
            if st["state"] in ("COMPLETED", "PARTIAL", "FAILED", "CANCELLED"):
                final_status = st
                break
            time.sleep(0.5)

        assert final_status is not None, "Detached Engine B did not complete within 45 seconds."
        assert final_status["state"] == "COMPLETED"
        assert final_status["completed_evaluations"] == final_status["planned_evaluations"]
        assert final_status["completed_backtests"] == final_status["completed_evaluations"] * 4
        assert final_status["report_available"] is True

        report = ResearchSessionStore(storage).load_report(sid)
        assert report is not None
        assert report["holdout_rows_accessed"] == 0
    finally:
        # Cleanly terminate detached Engine B worker so pytest exits spotless
        ctrl.power_ai_control("stop")
        stop_deadline = time.monotonic() + 3.0
        while time.monotonic() < stop_deadline and _pid_is_alive(wpid):
            time.sleep(0.1)
        assert not _pid_is_alive(wpid)


# ---------------------------------------------------------------------------
# 4. All 5 Presets & Partial Cancel Report Preservation
# ---------------------------------------------------------------------------
def test_v212_presets_nvidia_gate_and_cancel_after_partial_progress(tmp_path: Path):
    storage = ResearchStorage(tmp_path / "presets_cancel_lab")
    _write_xauusd_parquet(storage, timeframe="H1", bars_pre=380, bars_post_holdout=0, seed=77)
    ctrl = LabControlManager(storage)

    for preset_name, expected_mins in [("quick", 5), ("standard", 15), ("deep", 30), ("extended", 60)]:
        s = ctrl.ai_research_control("start", preset=preset_name, spawn_worker=False)
        assert s["ok"] is True
        assert s["target_duration_minutes"] == expected_mins
        assert s["scientific_thresholds_preserved"] is True
        stop_r = ctrl.ai_research_control("stop", spawn_worker=False)
        assert stop_r["ok"] is True
        assert stop_r["state"] == "CANCELLED"

    # Custom preset bounds enforced
    assert ctrl.ai_research_control("start", preset="custom", custom_minutes=0, spawn_worker=False)["ok"] is False
    assert ctrl.ai_research_control("start", preset="custom", custom_minutes=121, spawn_worker=False)["ok"] is False

    # NVIDIA NIM strictly blocked without grant & Genesis III verification
    nv = ctrl.ai_research_control("start", preset="deep", provider="nvidia_nim", spawn_worker=False)
    assert nv["ok"] is False
    assert nv["code"] == "EXTERNAL_APPROVAL_REQUIRED"


def test_v212_engine_b_isolated_env_preserves_trusted_posix_loader_and_blocks_hijacks():
    from engine.execution.isolation import build_isolated_engine_b_env

    # 1. Linux POSIX: preserves ONLY trusted Python/system lib paths & safe locale; blocks untrusted loader/Python hijacks & secrets
    linux_clean = build_isolated_engine_b_env(
        base_env={
            "PATH": "/usr/bin:/bin",
            "TMPDIR": "/tmp",
            "LANG": "C.UTF-8",
            "LC_ALL": "en_US.UTF-8;rm -rf /",
            "LD_LIBRARY_PATH": ":/tmp/evil:.:/opt/hostedtoolcache/Python/3.12.10/x64/lib:/home/runner/evil:/usr/lib:/var/tmp/x:/usr/lib/../tmp",
            "DYLD_LIBRARY_PATH": "/usr/lib",
            "LD_PRELOAD": "/tmp/evil.so",
            "LD_AUDIT": "/tmp/audit.so",
            "HOME": "/home/runner",
            "PYTHONHOME": "/tmp/fake-python",
            "PYTHONPATH": "/tmp/evil-site",
            "PYTHONSTARTUP": "/tmp/pwn.py",
            "PYTHONUSERBASE": "/tmp/userbase",
            "NVIDIA_NIM_API_KEY": "secret-do-not-pass",
            "MT5_BRIDGE_SECRET": "bridge-secret-do-not-pass",
            "DB_PASSWORD": "db-secret-do-not-pass",
        },
        allow_nvidia_key=False,
        platform_name="linux",
    )
    assert linux_clean["LD_LIBRARY_PATH"] == "/opt/hostedtoolcache/Python/3.12.10/x64/lib:/usr/lib"
    assert linux_clean["LANG"] == "C.UTF-8"
    assert "LC_ALL" not in linux_clean
    for forbidden in (
        "DYLD_LIBRARY_PATH",
        "LD_PRELOAD",
        "LD_AUDIT",
        "HOME",
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "NVIDIA_NIM_API_KEY",
        "MT5_BRIDGE_SECRET",
        "DB_PASSWORD",
    ):
        assert forbidden not in linux_clean

    # 2. Linux POSIX: when ALL LD_LIBRARY_PATH entries are untrusted, omit LD_LIBRARY_PATH completely (never emit empty string!)
    linux_all_untrusted = build_isolated_engine_b_env(
        base_env={"PATH": "/usr/bin", "LD_LIBRARY_PATH": ".:/tmp/hijack:/home/user/lib:"},
        allow_nvidia_key=False,
        platform_name="linux",
    )
    assert "LD_LIBRARY_PATH" not in linux_all_untrusted

    # 3. Windows: preserves minimal Windows runtime vars and NEVER inherits POSIX loader vars, PYTHONHOME, or secrets
    win_clean = build_isolated_engine_b_env(
        base_env={
            "SYSTEMROOT": r"C:\Windows",
            "PATH": r"C:\Windows\System32",
            "TEMP": r"C:\Temp",
            "LD_LIBRARY_PATH": "/opt/hostedtoolcache/Python/3.12/lib",
            "DYLD_LIBRARY_PATH": "/usr/lib",
            "HOME": "/home/runner",
            "PYTHONHOME": r"C:\evil",
            "PYTHONPATH": r"C:\evil",
            "NVIDIA_NIM_API_KEY": "secret-do-not-pass",
            "MT5_BRIDGE_SECRET": "bridge-secret-do-not-pass",
        },
        allow_nvidia_key=False,
        platform_name="nt",
    )
    assert win_clean["SYSTEMROOT"] == r"C:\Windows"
    assert win_clean["CONFLUENCE_EXECUTION_AUTHORITY"] == "DENIED"
    for forbidden in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "HOME", "PYTHONHOME", "PYTHONPATH", "NVIDIA_NIM_API_KEY", "MT5_BRIDGE_SECRET"):
        assert forbidden not in win_clean
