"""Exhaustive offline regression suite for CONFLUENCE AI V1.4.1 — Autonomous Research Safety Hardening.

STRICTLY OFFLINE:
  - ZERO live external NVIDIA inference calls (all HTTP calls use httpx.MockTransport).
  - ZERO production data writes (all tests run in isolated pytest tmp_path).
  - Includes real isolated Windows subprocess lock tests (not exclusively mocked OS liveness checks).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.budget_ledger import (
    BudgetLimitExceededError,
    ConcurrencyLimitExceededError,
    CorruptedBudgetLedgerError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.external_grants import (
    ExternalGrantError,
    ExternalGrantStore,
)
from agents.process_lock import (
    LockHeartbeatThread,
    LockOwnershipError,
    WorkerLockManager,
    get_current_process_identity,
    verify_process_ownership,
)
from agents.providers.nvidia_nim import (
    NvidiaNimConfig,
    NvidiaNimProvider,
)
from agents.worker import BackgroundResearchWorker
from engine.storage import ResearchStorage


def _make_eurusd_df(n: int = 180) -> pd.DataFrame:
    ts = pd.date_range("2026-09-28 00:00:00", periods=n, freq="h", tz="UTC")
    t = np.arange(n, dtype=float)
    closes = 1.1000 + 0.010 * np.sin(t / 9.0) + 0.00004 * t
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.maximum(opens, closes) + 0.0007
    lows = np.minimum(opens, closes) - 0.0007
    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "tick_volume": np.full(n, 200, dtype=int),
            "real_volume": np.zeros(n, dtype=int),
            "spread": np.zeros(n, dtype=int),
        }
    )


def _save_fixture_parquet(storage: ResearchStorage, name: str = "EURUSD_H1_fixture.parquet") -> Path:
    return storage.atomic_write_parquet(_make_eurusd_df(180), Path("market_data/processed") / name, overwrite=True)


def _valid_five_agent_mock_transport(
    *,
    delay_seconds: float = 0.0,
    fail_on_call: int | None = None,
    overshoot_on_call: int | None = None,
    call_counter: dict[str, int] | None = None,
) -> httpx.MockTransport:
    """Offline mock transport returning schema-valid, Evidence-Guard-clean JSON for all 5 agents."""
    state = call_counter if call_counter is not None else {"count": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        state["count"] += 1
        idx = state["count"]
        if delay_seconds > 0:
            time.sleep(delay_seconds)
        if fail_on_call is not None and idx == fail_on_call:
            raise httpx.ReadTimeout("Simulated read timeout after dispatch")

        body_in = json.loads(req.content.decode("utf-8"))
        user_text = str(body_in["messages"][-1]["content"])
        schema_part = user_text.split("CONTEXT:", 1)[0]

        if '"hypothesis_id"' in schema_part and '"regime_hypothesis"' in schema_part:
            # Parse actual autocorr_direction from CONTEXT so Evidence Guard stays 100% clean
            direction = "positive"
            if '"autocorr_direction":"negative"' in user_text:
                direction = "negative"
            elif '"autocorr_direction":"near_zero"' in user_text:
                direction = "near_zero"
            payload = {
                "hypothesis_id": "HYP-V141-MOCK-01",
                "regime_hypothesis": "directional_persistence_test",
                "autocorrelation_direction": direction,
                "proposed_mechanism": "Zero recorded spread is a feed artifact; simulator applies configured 12.0-point fallback spread.",
                "supporting_observations": [
                    "Training partition shows measured volatility and return persistence.",
                    "Effective simulated spread uses 12.0-point fallback on zero-spread bars.",
                ],
                "explicit_assumptions": ["Transaction costs reflect fallback 12.0pt spread plus slippage and commission."],
                "falsification_criteria": "Falsified if validation net profit <= 0.",
                "reason_for_testing": "Technical regression test of bounded V1.4.1 background-worker pipeline.",
                "recommended_baseline_strategy": "breakout",
                "evidence_references": ["effective_sim_spread_pts=12.0", "train_bars=108"],
                "limitations": ["Synthetic 180-bar offline test fixture."],
                "summary": "Offline mock hypothesis acknowledging 12.0-point fallback spread.",
                "heuristic_score": 0.45,
            }
        elif '"entry_rule"' in schema_part and '"rationale"' in schema_part:
            payload = {
                "strategy_name": "breakout",
                "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
                "entry_rule": "Enter long on close above prior 20-bar high; short below prior 20-bar low at next-bar open.",
                "exit_rule": "Exit on 10-bar counter-channel breakout at next-bar open.",
                "invalidation_criteria": "Invalidated if validation net profit <= 0 or drawdown exceeds 30% halt.",
                "rationale": "Pinned breakout 20/10 parameters preserved under configured 12.0-point fallback spread assumptions.",
                "evidence_references": ["pinned_params=20/10", "fallback_spread_pts=12.0"],
            }
        elif '"risk_verdict"' in schema_part:
            payload = {
                "risk_verdict": "proceed_with_caution",
                "recommended_max_lots": 0.10,
                "flags": ["Zero recorded spread requires configured 12.0-point fallback spread disclosure."],
                "assumption_challenges": ["Round-turn spread, slippage, and commission drag on short windows."],
                "evidence_references": ["fallback_spread_pts=12.0", "max_drawdown_halt_pct=30.0"],
                "summary": "Pre-backtest risk critique confirms 0.10 lot cap and 30% drawdown halt.",
            }
        elif '"review_verdict"' in schema_part:
            ctx_json: dict[str, Any] = {}
            if "CONTEXT:" in user_text:
                try:
                    ctx_json = json.loads(user_text.split("CONTEXT:", 1)[1])
                except Exception:  # noqa: BLE001
                    ctx_json = {}
            bt_facts = ctx_json.get("authoritative_backtest_facts") or {}
            oos_net = float(bt_facts.get("out_of_sample_net_profit", 0.0))
            bench_net = float(bt_facts.get("benchmark_oos_net_profit", 0.0))
            oos_status = "profitable" if oos_net > 0 else ("breakeven" if oos_net == 0 else "unprofitable")
            if oos_net > bench_net:
                bench_status = (
                    "outperforms_benchmark_while_profitable"
                    if oos_net > 0
                    else "outperforms_benchmark_while_unprofitable"
                )
            elif oos_net < bench_net:
                bench_status = "underperforms_benchmark"
            else:
                bench_status = "matches_benchmark"
            payload = {
                "review_verdict": "insufficient_evidence_to_advance",
                "overfitting_risk": "moderate",
                "oos_profitability_status": oos_status,
                "benchmark_comparison_status": bench_status,
                "findings": ["Offline validation simulation evaluated with protected holdout locked."],
                "unsupported_claims_rejected": [],
                "evidence_references": ["validation_only", "holdout_locked"],
                "summary": "Validation results reviewed strictly matching authoritative backtest facts with holdout locked.",
            }
        else:
            payload = {
                "decision": "archive_hypothesis_negative_evidence",
                "summary": "Offline V1.4.1 technical pipeline check completed with fallback spread disclosure and locked holdout.",
                "disagreements": [],
                "evidence_references": ["validation_only", "holdout_locked"],
                "next_bounded_experiment": "Document additional evidence before proposing any follow-up hypothesis.",
            }

        p_tok = 320
        c_tok = 180
        t_tok = 500
        if overshoot_on_call is not None and idx == overshoot_on_call:
            p_tok = 9000
            c_tok = 4000
            t_tok = 13000  # Exceeds 12,000 cycle budget & reservation!

        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": json.dumps(payload)},
                    }
                ],
                "usage": {
                    "prompt_tokens": p_tok,
                    "completion_tokens": c_tok,
                    "total_tokens": t_tok,
                },
            },
        )

    return httpx.MockTransport(_handler)


# ===========================================================================
# PHASE A — Single-Job Scoped External Authorization
# ===========================================================================


def test_phase_a_single_job_external_grant_rejects_missing_wrong_expired_revoked_tampered_and_reused(
    tmp_path: Path,
) -> None:
    """Every authorization abuse vector MUST fail closed and permanently revoke tampered grants."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    # 1. Tampering worker_state.json to allow_external_provider=true MUST be ignored & forced False!
    st_path = storage.resolve_safe_path(worker.STATE_REL_PATH)
    st_raw = json.loads(st_path.read_text(encoding="utf-8"))
    st_raw["allow_external_provider"] = True
    st_path.write_text(json.dumps(st_raw), encoding="utf-8")
    assert worker.load_state().allow_external_provider is False

    # 2. Enqueue external job WITHOUT issuing a grant -> blocked at Checkpoint 1!
    j_nogrant = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=42,
    )
    res_no = worker.process_one()
    assert res_no["status"] == "failed"
    assert "Missing single-job external authorization" in res_no["error"]

    # 3. Grant bound to Job A CANNOT be transferred to Job B!
    j_a = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=43,
    )
    j_b = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=44,
    )
    grant_a = worker.issue_single_job_external_grant(j_a.job_id, ttl_seconds=600)
    with pytest.raises(ExternalGrantError, match="strictly bound to job"):
        worker.grant_store.validate_grant(
            grant_id=grant_a.grant_id,
            job_id=j_b.job_id,
            config_fingerprint=j_b.config_fingerprint,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=j_b.dataset_sha256,
        )

    # 4. Model mismatch immediately revokes grant permanently!
    with pytest.raises(ExternalGrantError, match="model"):
        worker.grant_store.validate_grant(
            grant_id=grant_a.grant_id,
            job_id=j_a.job_id,
            config_fingerprint=j_a.config_fingerprint,
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            dataset_sha256=j_a.dataset_sha256,
        )
    # Revoked grant cannot be reused even with original model!
    with pytest.raises(ExternalGrantError, match="not active"):
        worker.grant_store.validate_grant(
            grant_id=grant_a.grant_id,
            job_id=j_a.job_id,
            config_fingerprint=j_a.config_fingerprint,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=j_a.dataset_sha256,
        )

    # 5. Dataset checksum mismatch revokes grant!
    grant_a2 = worker.issue_single_job_external_grant(j_a.job_id, ttl_seconds=600)
    with pytest.raises(ExternalGrantError, match="dataset checksum"):
        worker.grant_store.validate_grant(
            grant_id=grant_a2.grant_id,
            job_id=j_a.job_id,
            config_fingerprint=j_a.config_fingerprint,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256="tampered-sha-000",
        )

    # 6. Pinned params / config_fingerprint mismatch revokes grant!
    grant_a3 = worker.issue_single_job_external_grant(j_a.job_id, ttl_seconds=600)
    with pytest.raises(ExternalGrantError, match="fingerprint mismatch"):
        worker.grant_store.validate_grant(
            grant_id=grant_a3.grant_id,
            job_id=j_a.job_id,
            config_fingerprint="tampered-fingerprint",
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=j_a.dataset_sha256,
        )

    # 7. Expired grant transitions to 'expired' and is rejected!
    grant_exp = worker.issue_single_job_external_grant(j_a.job_id, ttl_seconds=600)
    grants_path = storage.resolve_safe_path(worker.grant_store.GRANTS_REL_PATH)
    raw_g = json.loads(grants_path.read_text(encoding="utf-8"))
    for g in raw_g:
        if g["grant_id"] == grant_exp.grant_id:
            g["expires_at_utc"] = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    grants_path.write_text(json.dumps(raw_g), encoding="utf-8")
    with pytest.raises(ExternalGrantError, match="expired"):
        worker.grant_store.validate_grant(
            grant_id=grant_exp.grant_id,
            job_id=j_a.job_id,
            config_fingerprint=j_a.config_fingerprint,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=j_a.dataset_sha256,
        )

    # 8. Grant marked started (crash simulation) CANNOT be reused on restart and is revoked by recovery!
    grant_reuse = worker.issue_single_job_external_grant(j_a.job_id, ttl_seconds=600)
    worker.grant_store.mark_started(grant_reuse.grant_id, job_id=j_a.job_id)
    with pytest.raises(ExternalGrantError, match="already started"):
        worker.grant_store.validate_grant(
            grant_id=grant_reuse.grant_id,
            job_id=j_a.job_id,
            config_fingerprint=j_a.config_fingerprint,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=j_a.dataset_sha256,
            forbid_if_ever_started=True,
        )

    # 9. Budget exhaustion on grant immediately revokes it!
    grant_bud = worker.issue_single_job_external_grant(j_a.job_id, ttl_seconds=600)
    worker.grant_store.record_consumption(grant_bud.grant_id, requests_delta=5, tokens_delta=5000)
    with pytest.raises(ExternalGrantError, match="request allowance exhausted"):
        worker.grant_store.validate_grant(
            grant_id=grant_bud.grant_id,
            job_id=j_a.job_id,
            config_fingerprint=j_a.config_fingerprint,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=j_a.dataset_sha256,
            require_remaining_requests=1,
        )


def test_phase_a_and_e_offline_mocked_nvidia_background_job_with_scoped_grant_and_pinned_params(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Authorized single-job external grant completes 5-agent mocked NVIDIA job, locks params, heartbeats, and auto-closes grant."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v141-mock-key-001")
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    job = worker.enqueue(
        dataset_path=str(ds_path),
        experiment_name="V1.4.1 Offline Mocked Scoped Grant Run",
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        initial_equity=10000.0,
        fixed_lots=0.10,
        random_seed=42,
        max_completion_tokens=2048,
        reasoning_mode="auto",
        timeout_seconds=120.0,
        deadline_seconds=660.0,
        max_requests=5,
        token_budget=12000,
        evaluation_mode="research_60_20_20",
        unlock_final_holdout=False,
    )
    grant = worker.issue_single_job_external_grant(job.job_id, ttl_seconds=600)
    calls = {"count": 0}
    mock_client = httpx.Client(transport=_valid_five_agent_mock_transport(delay_seconds=0.06, call_counter=calls))
    nim_cfg = NvidiaNimConfig(
        enabled=True,
        allow_external_transmission=True,
        model="qwen/qwen4-35b-a3b",
        timeout_seconds=120.0,
        experiment_deadline_seconds=660.0,
        max_retries=1,
        max_requests_per_cycle=5,
        token_budget_per_cycle=12000,
        max_completion_tokens=2048,
        reasoning_mode="auto",
        min_request_interval_seconds=0.0,
    )
    provider = NvidiaNimProvider(config=nim_cfg, http_client=mock_client, storage=storage, rng_seed=42)

    try:
        res = worker.process_one(
            nim_provider=provider,
            authorized_grant_id=grant.grant_id,
            heartbeat_interval_seconds=0.06,
        )
    finally:
        mock_client.close()

    assert res["processed"] is True
    assert res["status"] == "completed"
    assert calls["count"] == 5
    assert res["heartbeat_beats"] >= 2  # Independent heartbeat fired during simulated HTTP latency!
    assert len(res["stage_transitions"]) >= 5
    assert res["result_summary"]["parameters_pinned"] is True

    # Verify exact pinned params executed in report!
    report = json.loads(Path(res["report_path"]).read_text(encoding="utf-8"))
    strat_msg = next(m for m in report["messages"] if m["role"] == "strategy_researcher")
    assert strat_msg["structured_payload"]["parameters"] == {"entry_window": 20, "exit_window": 10, "allow_short": True}

    # Verify grant is permanently consumed_completed (no active grant left!)
    g_snap = worker.grant_store.snapshot()
    assert g_snap["active_grant"] is None
    assert g_snap["recent_grants"][0]["grant_id"] == grant.grant_id
    assert g_snap["recent_grants"][0]["status"] == "consumed_completed"
    assert g_snap["recent_grants"][0]["consumed_requests"] == 5
    assert g_snap["recent_grants"][0]["consumed_tokens"] == 2500

    # Verify SharedBudgetLedger confirmed EXACTLY 5 requests & 2,500 tokens (zero double-counting!)
    b_snap = worker.budget_ledger.snapshot()
    assert b_snap["accounting"]["confirmed_requests"] == 5
    assert b_snap["accounting"]["confirmed_tokens"] == 2500
    assert b_snap["accounting"]["reserved_requests"] == 0
    assert b_snap["accounting"]["unresolved_requests"] == 0
    assert b_snap["accounting"]["released_unused_tokens"] > 0


# ===========================================================================
# PHASE B — Active-Process-Safe Worker Locking (REAL Windows Subprocesses!)
# ===========================================================================


def test_phase_b_real_windows_subprocess_active_lock_cannot_be_stolen_and_reclaims_after_exit(
    tmp_path: Path,
) -> None:
    """Real isolated OS subprocess holding worker.lock MUST NOT be stolen even when heartbeat is stale; reclaimed cleanly after exit."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    repo_root = Path(__file__).resolve().parents[1]

    # Spawn a real isolated Python subprocess that acquires worker.lock, backdates heartbeat_utc by 1 hour, and stays alive!
    holder_script = (
        "import json, sys, time; "
        "from datetime import datetime, timedelta, timezone; "
        "from pathlib import Path; "
        "from engine.storage import ResearchStorage; "
        "from agents.process_lock import WorkerLockManager; "
        f"storage = ResearchStorage(Path(r'{tmp_path}')); "
        "mgr = WorkerLockManager(storage); "
        "rec = mgr.acquire(worker_id='subproc-wrk', job_id='job-live-subproc'); "
        "lp = mgr.lock_path(); "
        "doc = json.loads(lp.read_text(encoding='utf-8')); "
        "doc['heartbeat_utc'] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(); "
        "lp.write_text(json.dumps(doc), encoding='utf-8'); "
        "print(json.dumps({'owner_id': rec.owner_id, 'pid': rec.pid, 'create_time': rec.process_create_time}), flush=True); "
        "time.sleep(30)"
    )

    proc = subprocess.Popen(
        [sys.executable, "-c", holder_script],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    info: dict[str, Any] = {}
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
        assert line, f"Subprocess failed to acquire lock: {proc.stderr.read() if proc.stderr else ''}"
        info = json.loads(line)
        # On Windows venv, sys.executable may be a launcher shim whose child holds the real Python PID!
        assert isinstance(info["pid"], int) and info["pid"] > 0
        assert info["create_time"] is not None

        # Mark a matching running job with old heartbeat in queue
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="breakout",
        )
        jobs = worker.load_queue()
        jobs[0].job_id = "job-live-subproc"
        jobs[0].status = "running"
        jobs[0].heartbeat_utc = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        worker.save_queue(jobs)

        # 1. Inspect lock: stale heartbeat is True, BUT process_state is 'alive' so reclaimable MUST be False!
        lock_state = worker.lock_manager.inspect(stale_after_seconds=1.0)
        assert lock_state["locked"] is True
        assert lock_state["stale_heartbeat"] is True
        assert lock_state["process_state"] == "alive"
        assert lock_state["reclaimable"] is False

        # 2. Second worker attempting to acquire lock MUST fail closed!
        with pytest.raises(LockOwnershipError, match="process_state=alive"):
            worker.lock_manager.acquire(worker_id="rival-worker", job_id="job-rival", stale_after_seconds=1.0)

        # 3. Crash-recovery pass MUST NOT steal the live subprocess's lock OR mark its running job interrupted!
        rec_live = worker.recover_stale_jobs_detailed(stale_after_seconds=1)
        assert rec_live["reclaimed_stale_lock"] is False
        assert rec_live["lock_process_state"] == "alive"
        assert rec_live["total_recovered"] == 0
        assert worker.load_queue()[0].status == "running"
    finally:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if info.get("pid") and info["pid"] != proc.pid:
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(info["pid"])],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        else:
            proc.terminate()
        proc.wait(timeout=10)

    # 4. Now that the OS process has actually terminated -> verified DEAD -> reclaimed cleanly!
    lock_after = worker.lock_manager.inspect(stale_after_seconds=1.0)
    assert lock_after["process_state"] == "dead"
    assert lock_after["reclaimable"] is True

    rec_dead = worker.recover_stale_jobs_detailed(stale_after_seconds=1)
    assert rec_dead["reclaimed_stale_lock"] is True
    assert rec_dead["recovered_to_queue"] == 1
    assert worker.load_queue()[0].status == "queued"

    # New worker acquires lock cleanly now
    new_rec = worker.lock_manager.acquire(worker_id="replacement-worker", job_id="job-new")
    assert worker.lock_manager.release(new_rec.owner_id) is True


def test_phase_b_pid_reuse_unverifiable_fail_closed_owner_isolation_and_concurrent_race(tmp_path: Path) -> None:
    """Verify Windows PID-reuse detection, fail-closed on unverifiable identity, strict owner release, and race safety."""
    storage = ResearchStorage(tmp_path)
    mgr = WorkerLockManager(storage)
    host, my_pid, my_create_time = get_current_process_identity()
    assert my_create_time is not None

    # 1. PID reuse: PID is alive (current process!), but recorded creation timestamp differs -> 'pid_reused' -> reclaimable!
    assert verify_process_ownership(
        hostname=host, pid=my_pid, expected_create_time=my_create_time - 999999
    ) == "pid_reused"
    storage.atomic_write_json(
        mgr.LOCK_REL_PATH,
        {
            "owner_id": "old-reused-owner",
            "worker_id": "wrk-old",
            "hostname": host,
            "pid": my_pid,
            "process_create_time": my_create_time - 999999,
            "job_id": "job-old",
            "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
            "heartbeat_utc": datetime.now(timezone.utc).isoformat(),
        },
        overwrite=True,
    )
    reclaimed, info = mgr.try_reclaim_dead_lock(stale_after_seconds=120.0)
    assert reclaimed is True
    assert info["process_state"] == "pid_reused"

    # 2. Unverifiable process identity (remote host OR missing creation time on live PID OR OS access denied) -> FAIL CLOSED!
    assert verify_process_ownership(hostname="DIFFERENT-HOST", pid=my_pid, expected_create_time=my_create_time) == "unverifiable"
    assert verify_process_ownership(hostname=host, pid=my_pid, expected_create_time=None) == "unverifiable"
    assert verify_process_ownership(
        hostname=host, pid=my_pid, expected_create_time=my_create_time, probe_fn=lambda _p: (None, None)
    ) == "unverifiable"

    mgr_unverifiable = WorkerLockManager(storage, probe_fn=lambda _p: (None, None))
    storage.atomic_write_json(
        mgr.LOCK_REL_PATH,
        {
            "owner_id": "unverifiable-owner",
            "worker_id": "wrk-priv",
            "hostname": host,
            "pid": my_pid,
            "process_create_time": my_create_time,
            "job_id": "job-priv",
            "acquired_at_utc": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
            "heartbeat_utc": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        },
        overwrite=True,
    )
    reclaimed_u, info_u = mgr_unverifiable.try_reclaim_dead_lock(stale_after_seconds=1.0)
    assert reclaimed_u is False
    assert info_u["process_state"] == "unverifiable"
    with pytest.raises(LockOwnershipError, match="unverifiable"):
        mgr_unverifiable.acquire(worker_id="intruder", job_id="job-x", stale_after_seconds=1.0)
    mgr.lock_path().unlink(missing_ok=True)

    # 3. Owner-only refresh & release + heartbeat thread clean shutdown!
    rec_a = mgr.acquire(worker_id="wrk-a", job_id="job-a")
    assert mgr.refresh_heartbeat("wrong-owner") is None
    assert mgr.release("wrong-owner") is False
    assert mgr.inspect()["locked"] is True

    hb = LockHeartbeatThread(lock_manager=mgr, owner_id=rec_a.owner_id, job_id="job-a", interval_seconds=0.05)
    hb.start()
    time.sleep(0.18)
    assert hb.beat_count >= 2
    hb.stop()
    assert hb.is_alive() is False
    assert mgr.release(rec_a.owner_id) is True

    # 4. Concurrent multi-thread lock acquisition race: strictly 1 winner!
    winners: list[str] = []
    errors: list[str] = []
    barrier = threading.Barrier(6)

    def _race(idx: int) -> None:
        barrier.wait()
        try:
            r = mgr.acquire(worker_id=f"race-{idx}", job_id=f"job-{idx}")
            winners.append(r.owner_id)
        except LockOwnershipError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=_race, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(winners) == 1
    assert len(errors) == 5
    # Old/loser owners cannot release winner's lock!
    assert mgr.release("not-the-winner") is False
    assert mgr.release(winners[0]) is True


# ===========================================================================
# PHASE C, D & G — Global Concurrency, Crash-Safe Budget, Reconciliation & Emergency Stop
# ===========================================================================


def test_phase_c_global_concurrency_blocks_manual_and_background_overlap_and_thread_race(tmp_path: Path) -> None:
    """Manual Lab and Background Worker share one atomic max_concurrent_experiments=1 gate."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
    )

    # Manual Lab acquires the single global slot -> background worker tick MUST defer cleanly without corrupting job!
    manual_res = worker.budget_ledger.reserve_job_budget(
        source="manual_lab", job_id="manual-exp-001", enforce_min_interval=False
    )
    bg_res = worker.process_one()
    assert bg_res["processed"] is False
    assert bg_res["concurrency_blocked"] is True
    assert worker.load_queue()[0].status == "queued"

    # Release manual slot -> background worker now completes job cleanly!
    worker.budget_ledger.commit_job_outcome(reservation_id=manual_res.reservation_id, succeeded=True)
    bg_res2 = worker.process_one()
    assert bg_res2["processed"] is True
    assert bg_res2["job_id"] == job.job_id
    assert bg_res2["status"] == "completed"

    # Concurrent multi-thread reservation race: strictly 1 succeeds!
    res_ids: list[str] = []
    conc_errs: list[str] = []
    barrier = threading.Barrier(5)

    def _reserve(i: int) -> None:
        barrier.wait()
        try:
            r = worker.budget_ledger.reserve_job_budget(
                source="manual_lab" if i % 2 == 0 else "background_worker",
                job_id=f"race-job-{i}",
                enforce_min_interval=False,
            )
            res_ids.append(r.reservation_id)
        except ConcurrencyLimitExceededError as exc:
            conc_errs.append(str(exc))

    threads = [threading.Thread(target=_reserve, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(res_ids) == 1
    assert len(conc_errs) == 4
    worker.budget_ledger.commit_job_outcome(reservation_id=res_ids[0], succeeded=True)


def test_phase_d_interrupted_request_unresolved_spend_overshoot_and_corrupted_ledger_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Interrupted HTTP call preserves prior confirmed spend, moves timed-out call to unresolved, revokes grant, and handles overshoot & corruption."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v141-crash-key-002")
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    # 1. Fail on call #3 (ReadTimeout AFTER calls #1 & #2 succeeded with 500 tokens each!)
    j1 = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=51,
    )
    g1 = worker.issue_single_job_external_grant(j1.job_id, ttl_seconds=600)
    calls = {"count": 0}
    client = httpx.Client(transport=_valid_five_agent_mock_transport(fail_on_call=3, call_counter=calls))
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            max_retries=1,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            min_request_interval_seconds=0.0,
        ),
        http_client=client,
        storage=storage,
    )
    try:
        res = worker.process_one(nim_provider=provider, authorized_grant_id=g1.grant_id)
    finally:
        client.close()

    # After call #3 timed out, grant was immediately revoked -> call #4 halted with ExternalGrantError -> job failed!
    assert calls["count"] == 3
    assert res["status"] == "failed"

    snap = worker.budget_ledger.snapshot()
    # Confirmed spend from calls 1 & 2 MUST be preserved (1000 tokens, NEVER reset to 0!)
    assert snap["accounting"]["confirmed_requests"] == 2
    assert snap["accounting"]["confirmed_tokens"] == 1000
    # Call #3 MUST sit in unresolved_requests (NEVER assumed 0 tokens or auto-released!)
    assert snap["accounting"]["unresolved_requests"] == 1
    assert snap["accounting"]["unresolved_tokens"] > 0
    assert snap["accounting"]["available_requests"] == 50 - 2 - 1

    # 2. Provider usage exceeding reservation -> budget violation recorded, grant revoked, subsequent call halted!
    storage2 = ResearchStorage(tmp_path / "overshoot")
    ds2 = _save_fixture_parquet(storage2)
    w2 = BackgroundResearchWorker(storage2)
    w2.control("enable", schedule_interval_seconds=0)
    j2 = w2.enqueue(
        dataset_path=str(ds2),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=52,
    )
    g2 = w2.issue_single_job_external_grant(j2.job_id, ttl_seconds=600)
    calls2 = {"count": 0}
    c2 = httpx.Client(transport=_valid_five_agent_mock_transport(overshoot_on_call=1, call_counter=calls2))
    p2 = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            max_retries=1,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            min_request_interval_seconds=0.0,
        ),
        http_client=c2,
        storage=storage2,
    )
    try:
        r2 = w2.process_one(nim_provider=p2, authorized_grant_id=g2.grant_id)
    finally:
        c2.close()

    assert calls2["count"] == 1  # Halted immediately after overshoot on call #1!
    assert r2["status"] in ("completed_degraded", "failed")
    assert w2.grant_store.get_active_grant() is None
    assert w2.grant_store.snapshot()["recent_grants"][0]["revocation_reason"] in (
        "grant_token_budget_exceeded",
        "budget_exhausted_provider_overshoot",
    )
    s2 = w2.budget_ledger.snapshot()
    assert s2["accounting"]["budget_violation_count"] == 1
    assert len(s2["budget_violations"]) == 1
    assert s2["accounting"]["confirmed_tokens"] == 13000

    # 3. Corrupted ledger file MUST fail closed across ledger, worker, AND provider!
    ledger_file = storage2.resolve_safe_path(SharedBudgetLedger.LEDGER_REL_PATH)
    ledger_file.write_text("{corrupted_json_not_closed", encoding="utf-8")
    assert w2.budget_ledger.snapshot()["corrupted"] is True
    with pytest.raises(CorruptedBudgetLedgerError):
        w2.budget_ledger.reserve_job_budget(source="manual_lab", job_id="fail-closed")
    w2_res = w2.process_one()
    assert w2_res["processed"] is False
    assert w2_res["corrupted_ledger"] is True
    p_corrupt = NvidiaNimProvider(
        config=NvidiaNimConfig(enabled=True, allow_external_transmission=True),
        storage=storage2,
    )
    with pytest.raises(CorruptedBudgetLedgerError):
        p_corrupt._reserve_token_budget(system_prompt="sys", user_prompt="usr", requested_max_tokens=500)


def test_phase_d_historical_telemetry_reconciliation_zero_double_count_and_utc_rollover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reconciling same-day historical telemetry (10 req / 12,135 tok) MUST be idempotent and handle UTC day rollover cleanly."""
    storage = ResearchStorage(tmp_path)
    today_utc = "2026-12-26"
    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: today_utc))

    tel_payload = {
        "days": {
            "2026-12-26": {
                "requests": 10,
                "tokens": 12135,
                "rate_limits": 0,
                "errors": 0,
            }
        }
    }
    tel_path = storage.atomic_write_json(SharedBudgetLedger.TELEMETRY_REL_PATH, tel_payload, overwrite=True)
    orig_tel_bytes = tel_path.read_bytes()

    ledger = SharedBudgetLedger(storage)
    # Reconcile 5 repeated times -> MUST NOT double-count and MUST leave original telemetry file untouched!
    for _ in range(5):
        ledger.reconcile_historical_telemetry()
    assert tel_path.read_bytes() == orig_tel_bytes

    snap1 = ledger.snapshot()
    assert snap1["accounting"]["baseline_imported_requests"] == 10
    assert snap1["accounting"]["baseline_imported_tokens"] == 12135
    assert snap1["accounting"]["confirmed_requests"] == 10
    assert snap1["accounting"]["confirmed_tokens"] == 12135
    assert snap1["accounting"]["available_requests"] == 40
    assert snap1["accounting"]["available_tokens"] == 60000 - 12135

    # Dispatch 1 new request BEFORE midnight, then roll clock past UTC midnight BEFORE reconciling!
    res = ledger.reserve_job_budget(
        source="background_worker",
        job_id="midnight-job",
        requests_needed=1,
        tokens_needed=2000,
        enforce_min_interval=False,
    )
    ledger.begin_external_request(
        request_id="req-midnight-1",
        job_id="midnight-job",
        source="background_worker",
        reserved_tokens=2000,
        model="qwen/qwen4-35b-a3b",
    )

    # Simulate UTC midnight rollover -> now 2026-12-27!
    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: "2026-12-27"))
    rec = ledger.reconcile_external_request(
        request_id="req-midnight-1",
        confirmed_tokens=650,
        succeeded=True,
        http_status=200,
    )
    assert rec["reconciled"] is True
    assert rec["day_utc"] == "2026-12-26"  # Attributed to originating UTC day!
    # Duplicate reconciliation of same request_id MUST be ignored!
    dup_rec = ledger.reconcile_external_request(
        request_id="req-midnight-1", confirmed_tokens=650, succeeded=True, http_status=200
    )
    assert dup_rec["reconciled"] is False

    ledger.commit_job_outcome(
        reservation_id=res.reservation_id,
        succeeded=True,
        requests_already_reconciled_per_call=True,
    )

    # On new UTC day (2026-12-27), fresh budget is available; on 2026-12-26, total confirmed is 11 / 12,785!
    snap_new_day = ledger.snapshot()
    assert snap_new_day["accounting"]["date_utc"] == "2026-12-27"
    assert snap_new_day["accounting"]["confirmed_requests"] == 0
    assert snap_new_day["accounting"]["available_requests"] == 50

    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: "2026-12-26"))
    snap_old_day = ledger.snapshot()
    assert snap_old_day["accounting"]["confirmed_requests"] == 11
    assert snap_old_day["accounting"]["confirmed_tokens"] == 12135 + 650


def test_phase_g_emergency_stop_preserves_spend_moves_inflight_unresolved_and_clear_never_reactivates_grants(
    tmp_path: Path,
) -> None:
    """Emergency stop revokes active grants, preserves confirmed & unresolved spend; clearing NEVER reactivates or erases."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    j_ext = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
    )
    grant = worker.issue_single_job_external_grant(j_ext.job_id, ttl_seconds=600)

    # Simulate 1 confirmed request + 1 currently in-flight remote request when Emergency Stop fires!
    res = worker.budget_ledger.reserve_job_budget(
        source="background_worker",
        job_id=j_ext.job_id,
        requests_needed=5,
        tokens_needed=12000,
        enforce_min_interval=False,
    )
    worker.budget_ledger.begin_external_request(
        request_id="req-confirmed-1",
        job_id=j_ext.job_id,
        source="background_worker",
        reserved_tokens=2000,
        model="qwen/qwen4-35b-a3b",
        grant_id=grant.grant_id,
    )
    worker.budget_ledger.reconcile_external_request(
        request_id="req-confirmed-1", confirmed_tokens=800, succeeded=True, http_status=200
    )
    worker.budget_ledger.begin_external_request(
        request_id="req-inflight-2",
        job_id=j_ext.job_id,
        source="background_worker",
        reserved_tokens=2200,
        model="qwen/qwen4-35b-a3b",
        grant_id=grant.grant_id,
    )
    jobs = worker.load_queue()
    jobs[0].status = "running"
    worker.save_queue(jobs)

    # Trigger Emergency Stop!
    worker.control("emergency_stop", reason="V1.4.1 safety drill")

    # 1. Active grant is permanently revoked!
    assert worker.grant_store.get_active_grant() is None
    # 2. Confirmed spend (800 tok) AND in-flight request (2200 tok -> unresolved!) are BOTH preserved!
    snap_stop = worker.budget_ledger.snapshot()
    assert snap_stop["emergency_stop"] is True
    assert snap_stop["accounting"]["confirmed_requests"] == 1
    assert snap_stop["accounting"]["confirmed_tokens"] == 800
    assert snap_stop["accounting"]["unresolved_requests"] == 1
    assert snap_stop["accounting"]["unresolved_tokens"] == 2200
    assert snap_stop["accounting"]["available_requests"] == 50 - 1 - 1
    assert worker.load_queue()[0].status == "interrupted"
    assert worker.load_queue()[0].retry_eligible is False

    # Clear Emergency Stop!
    worker.control("clear_emergency_stop")
    snap_clear = worker.budget_ledger.snapshot()
    assert snap_clear["emergency_stop"] is False
    # Clearing MUST NEVER reset daily usage, erase unresolved spend, reactivate revoked grants, or resume interrupted NVIDIA job!
    assert snap_clear["accounting"]["confirmed_requests"] == 1
    assert snap_clear["accounting"]["confirmed_tokens"] == 800
    assert snap_clear["accounting"]["unresolved_requests"] == 1
    assert snap_clear["accounting"]["unresolved_tokens"] == 2200
    assert worker.grant_store.get_active_grant() is None
    assert worker.load_queue()[0].status == "interrupted"
    assert worker.load_queue()[0].retry_eligible is False
    assert res.reservation_id.startswith("res-")


def test_phase_e_config_validation_and_post_enqueue_tamper_detection(tmp_path: Path) -> None:
    """Invalid job params fail BEFORE enqueue; post-enqueue tampering fails closed BEFORE execution."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    # 1. Qwen timeout < 120s rejected BEFORE enqueue!
    with pytest.raises(ValueError, match="requires timeout_seconds >= 120"):
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="breakout",
            requested_provider="nvidia_nim",
            model_override="qwen/qwen4-35b-a3b",
            timeout_seconds=30.0,
            deadline_seconds=660.0,
        )

    # 2. Invalid pinned param key rejected BEFORE enqueue!
    with pytest.raises(ValueError, match="Unsupported pinned parameter"):
        worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="breakout",
            pinned_params={"hacked_param": 999},
        )

    # 3. Post-enqueue tampering in worker_queue.json invalidates immutable config_fingerprint -> fails closed!
    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="local_deterministic",
    )
    q_path = storage.resolve_safe_path(worker.QUEUE_REL_PATH)
    q_raw = json.loads(q_path.read_text(encoding="utf-8"))
    q_raw[0]["pinned_params"]["entry_window"] = 5  # Tamper without updating config_fingerprint!
    q_path.write_text(json.dumps(q_raw), encoding="utf-8")

    res = worker.process_one()
    assert res["status"] == "failed"
    assert "fingerprint mismatch" in res["error"]
    assert job.config_fingerprint
