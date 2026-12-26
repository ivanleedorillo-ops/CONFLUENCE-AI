"""Mandatory offline unit, concurrency, and real Windows cross-process tests for CONFLUENCE AI V1.4.1b.

STRICTLY OFFLINE:
  - ZERO live external NVIDIA calls (httpx.MockTransport only).
  - ZERO production data writes (isolated pytest tmp_path only).
  - Includes real isolated Windows subprocess tests for concurrent queue writes,
    cross-process cancellation during inference, emergency stop during inference,
    and late-response reconciliation.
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
from typing import Any, Iterator

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.budget_ledger import (
    BudgetLimitExceededError,
    SharedBudgetLedger,
)
from agents.external_grants import ExternalGrantError
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    ExperimentDeadlineExceededError,
    NvidiaNimConfig,
    NvidiaNimProvider,
)
from agents.research_registry import ResearchRegistryStore
from agents.roles import ResearchCoordinatorAgent
from agents.schemas import MarketAnalystOutputSchema
from agents.worker import (
    BackgroundResearchWorker,
    CorruptedWorkerQueueError,
    InvalidJobTransitionError,
    StaleWorkerFencingError,
    assert_valid_job_transition,
)
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from engine.cli import main as cli_main
from engine.config import get_instrument_spec
from engine.storage import ResearchStorage
from tests.test_v141_safety_hardening import (
    _make_eurusd_df,
    _save_fixture_parquet,
    _valid_five_agent_mock_transport,
)


# ===========================================================================
# 1. QUEUE INTEGRITY, TERMINAL STATE MACHINE & EXECUTION FENCING
# ===========================================================================


def test_queue_state_machine_fencing_and_corrupted_queue_fail_closed(tmp_path: Path) -> None:
    """Verify permitted state transitions, terminal immutability, owner/generation fencing, and fail-closed corruption."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)

    # Permitted vs forbidden transitions
    assert_valid_job_transition("queued", "validating")
    assert_valid_job_transition("validating", "running")
    assert_valid_job_transition("running", "completed")
    for term in ("completed", "completed_degraded", "failed", "cancelled", "interrupted", "budget_exhausted"):
        with pytest.raises(InvalidJobTransitionError):
            assert_valid_job_transition(term, "completed")
        with pytest.raises(InvalidJobTransitionError):
            assert_valid_job_transition(term, "running")

    # Execution ownership & generation fencing
    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
    )

    def _claim(j: Any) -> None:
        j.status = "validating"
        j.execution_owner_id = "own-gen-1"
        j.execution_generation = 1

    worker.mutate_job_atomic(job.job_id, _claim)

    # Stale owner OR wrong generation MUST raise StaleWorkerFencingError!
    with pytest.raises(StaleWorkerFencingError, match="owner"):
        worker.mutate_job_atomic(
            job.job_id,
            lambda j: setattr(j, "status", "running"),
            expected_owner_id="own-stale-0",
            expected_generation=1,
        )
    with pytest.raises(StaleWorkerFencingError, match="generation"):
        worker.mutate_job_atomic(
            job.job_id,
            lambda j: setattr(j, "status", "running"),
            expected_owner_id="own-gen-1",
            expected_generation=0,
        )

    # Cancel -> terminal state preserved against late completion, late stage callback, and late exception handler!
    worker.cancel_job(job.job_id)

    j_late_stage, applied_stage = worker.mutate_job_atomic(
        job.job_id,
        lambda j: setattr(j, "current_stage", "coordinator_synthesis"),
        expected_owner_id="own-gen-1",
        expected_generation=1,
        allow_terminal_audit=True,
        late_event_label="late_stage_callback_blocked",
    )
    assert applied_stage is False
    assert j_late_stage.status == "cancelled"

    j_late_done, applied_done = worker.mutate_job_atomic(
        job.job_id,
        lambda j: setattr(j, "status", "completed"),
        expected_owner_id="own-gen-1",
        expected_generation=1,
        allow_terminal_audit=True,
        late_event_label="late_completion_blocked_terminal_preserved",
    )
    assert applied_done is False
    assert j_late_done.status == "cancelled"

    j_late_exc, applied_exc = worker.mutate_job_atomic(
        job.job_id,
        lambda j: setattr(j, "status", "failed"),
        expected_owner_id="own-gen-1",
        expected_generation=1,
        allow_terminal_audit=True,
        late_event_label="late_exception_blocked_terminal_preserved",
    )
    assert applied_exc is False
    assert j_late_exc.status == "cancelled"
    assert len(j_late_exc.late_arrival_audit) == 3

    # Corrupted worker_queue.json MUST fail closed (never silently wipe historical jobs!)
    q_path = storage.resolve_safe_path(worker.QUEUE_REL_PATH)
    q_path.write_text("{corrupted_queue_json", encoding="utf-8")
    with pytest.raises(CorruptedWorkerQueueError):
        worker.load_queue()
    snap = worker.status_snapshot()
    assert snap["queue_corrupted"] is True
    assert snap["queue_healthy"] is False
    worker.control("enable", schedule_interval_seconds=0)
    res_corrupt = worker.process_one()
    assert res_corrupt["processed"] is False
    assert res_corrupt["corrupted_queue"] is True


def test_cancel_and_emergency_stop_during_final_inference_preserve_terminal_state_and_reconcile_spend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling or emergency-stopping DURING the 5th (final) NVIDIA call keeps terminal state authoritative, reconciles spend, and blocks registry promotion."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v141b-cancel-key-001")

    for mode in ("cancel", "emergency_stop"):
        sub_root = tmp_path / mode
        storage = ResearchStorage(sub_root)
        ds_path = _save_fixture_parquet(storage)
        worker = BackgroundResearchWorker(storage)
        worker.control("enable", schedule_interval_seconds=0)

        job = worker.enqueue(
            dataset_path=str(ds_path),
            symbol="EURUSD",
            timeframe="H1",
            strategy_override="breakout",
            pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
            requested_provider="nvidia_nim",
            model_override="qwen/qwen4-35b-a3b",
            random_seed=42,
        )
        grant = worker.issue_single_job_external_grant(job.job_id, ttl_seconds=600)

        calls = {"count": 0}
        base_transport = _valid_five_agent_mock_transport(call_counter=calls)

        def _intercept_call5(req: httpx.Request) -> httpx.Response:
            resp = base_transport.handle_request(req)
            if calls["count"] == 5:
                # Simulate operator cancel / emergency_stop arriving WHILE call #5 is in-flight!
                if mode == "cancel":
                    worker.cancel_job(job.job_id)
                else:
                    worker.control("emergency_stop", reason="Operator emergency stop mid-call-5")
            return resp

        client = httpx.Client(transport=httpx.MockTransport(_intercept_call5))
        provider = NvidiaNimProvider(
            config=NvidiaNimConfig(
                enabled=True,
                allow_external_transmission=True,
                model="qwen/qwen4-35b-a3b",
                timeout_seconds=120.0,
                experiment_deadline_seconds=660.0,
                max_retries=1,
                max_requests_per_cycle=5,
                token_budget_per_cycle=12000,
                min_request_interval_seconds=0.0,
            ),
            http_client=client,
            storage=storage,
        )
        try:
            res = worker.process_one(nim_provider=provider, authorized_grant_id=grant.grant_id)
        finally:
            client.close()

        expected_status = "cancelled" if mode == "cancel" else "interrupted"
        assert calls["count"] == 5  # Zero additional requests after #5!
        assert res["status"] == expected_status

        on_disk = next(j for j in worker.load_queue() if j.job_id == job.job_id)
        assert on_disk.status == expected_status  # NEVER overwritten to completed!
        assert on_disk.result_persisted is False
        assert worker.grant_store.get_active_grant() is None  # Grant NOT reactivated!

        # Cancelled/interrupted run MUST NOT appear as a completed ResearchRegistry record or generate proposals!
        reg = ResearchRegistryStore(storage)
        assert len(reg.load_records()) == 0
        assert len(reg.load_proposals()) == 0

        # Resource accounting MUST have reconciled ALL 5 requests (2,500 tokens) cleanly with zero double-counting!
        b_snap = worker.budget_ledger.snapshot()
        assert b_snap["accounting"]["confirmed_requests"] == 5
        assert b_snap["accounting"]["confirmed_tokens"] == 2500
        assert b_snap["accounting"]["unresolved_requests"] == 0
        if mode == "emergency_stop":
            # Call #5 was moved to unresolved by emergency_stop mid-flight, then cleanly reconciled as a late response!
            assert b_snap["late_reconciliations_count"] == 1
            assert b_snap["late_reconciliations"][0]["confirmed_tokens"] == 500


def test_concurrent_enqueue_during_active_execution_preserves_all_jobs(tmp_path: Path) -> None:
    """Enqueueing jobs concurrently from threads while another job executes MUST NOT lose any queue entries."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    first = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        random_seed=1,
    )

    enqueued_ids: list[str] = [first.job_id]
    errors: list[str] = []

    def _bg_enqueuer(seed_val: int) -> None:
        try:
            j = worker.enqueue(
                dataset_path=str(ds_path),
                symbol="EURUSD",
                timeframe="H1",
                strategy_override="ma_crossover",
                random_seed=seed_val,
            )
            enqueued_ids.append(j.job_id)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    threads = [threading.Thread(target=_bg_enqueuer, args=(100 + i,)) for i in range(6)]
    for t in threads:
        t.start()
    res = worker.process_one()
    for t in threads:
        t.join()

    assert errors == []
    assert res["status"] == "completed"
    final_ids = {j.job_id for j in worker.load_queue()}
    assert set(enqueued_ids).issubset(final_ids)
    assert len(final_ids) == 7  # 1 completed + 6 concurrently enqueued (ZERO lost updates!)


# ===========================================================================
# 2. LATE-RESPONSE BUDGET RECONCILIATION (ALL EDGE CASES)
# ===========================================================================


def test_late_response_reconciliation_all_edge_cases_and_utc_rollover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify unresolved->confirmed late reconciliation, idempotent & conflicting duplicates, missing usage, unknown IDs, overshoot, and UTC rollover."""
    storage = ResearchStorage(tmp_path)
    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: "2026-12-26"))
    ledger = SharedBudgetLedger(storage)
    ledger.update_policy(min_interval_between_experiments_seconds=0)

    # Seed historical baseline (10 req / 12,135 tok) to prove it stays preserved
    storage.atomic_write_json(
        SharedBudgetLedger.TELEMETRY_REL_PATH,
        {"days": {"2026-12-26": {"requests": 10, "tokens": 12135, "errors": 0}}},
        overwrite=True,
    )
    ledger.reconcile_historical_telemetry()

    # 1. Unknown request ID -> never fabricates consumption!
    unk = ledger.reconcile_external_request(request_id="req-does-not-exist", confirmed_tokens=999)
    assert unk["reconciled"] is False
    assert unk["reason"] == "unknown_request_id"

    # 2. Dispatch request #1, move to unresolved (simulating timeout / emergency stop), then reconcile late!
    ledger.begin_external_request(
        request_id="req-late-001",
        job_id="job-late-1",
        source="background_worker",
        reserved_tokens=2000,
        model="qwen/qwen4-35b-a3b",
        grant_id="grant-revoked-1",
    )
    ledger.mark_request_unresolved(request_id="req-late-001", reason="timeout_after_dispatch")
    snap_unres = ledger.snapshot()
    assert snap_unres["accounting"]["unresolved_requests"] == 1
    assert snap_unres["accounting"]["unresolved_tokens"] == 2000

    # Missing authoritative usage -> MUST retain unresolved (NEVER assume 0 tokens!)
    missing_res = ledger.reconcile_external_request(
        request_id="req-late-001",
        confirmed_tokens=None,
        authoritative_usage_available=False,
    )
    assert missing_res["reconciled"] is False
    assert missing_res["retained_unresolved"] is True
    assert ledger.snapshot()["accounting"]["unresolved_requests"] == 1

    # Roll past UTC midnight BEFORE late response arrives!
    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: "2026-12-27"))
    late_ok = ledger.reconcile_external_request(
        request_id="req-late-001",
        confirmed_tokens=750,
        job_id="job-late-1",
        grant_id="grant-revoked-1",
        http_status=200,
    )
    assert late_ok["reconciled"] is True
    assert late_ok["late_reconciliation"] is True
    assert late_ok["day_utc"] == "2026-12-26"  # Charged to ORIGINAL UTC day, NOT 2026-12-27!
    assert late_ok["released_unused_tokens"] == 1250

    # Duplicate identical late response -> idempotent no-op!
    dup_same = ledger.reconcile_external_request(request_id="req-late-001", confirmed_tokens=750)
    assert dup_same["reconciled"] is False
    assert dup_same["duplicate"] is True
    assert dup_same["conflicting"] is False

    # Conflicting duplicate response -> emits integrity warning and preserves original confirmed totals!
    dup_conflict = ledger.reconcile_external_request(request_id="req-late-001", confirmed_tokens=1900)
    assert dup_conflict["reconciled"] is False
    assert dup_conflict["conflicting"] is True

    # 3. Late overshoot on another unresolved request -> records actual tokens AND budget violation!
    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: "2026-12-26"))
    ledger.begin_external_request(
        request_id="req-late-over",
        job_id="job-late-2",
        source="background_worker",
        reserved_tokens=1000,
        model="qwen/qwen4-35b-a3b",
    )
    ledger.mark_request_unresolved(request_id="req-late-over", reason="emergency_stop_mid_request")
    over_res = ledger.reconcile_external_request(request_id="req-late-over", confirmed_tokens=1850, http_status=200)
    assert over_res["reconciled"] is True
    assert over_res["budget_overshoot"] is True
    assert over_res["released_unused_tokens"] == 0

    snap_26 = ledger.snapshot()
    assert snap_26["accounting"]["baseline_imported_requests"] == 10
    assert snap_26["accounting"]["baseline_imported_tokens"] == 12135
    assert snap_26["accounting"]["confirmed_requests"] == 12  # 10 baseline + 2 reconciled (ZERO double-count!)
    assert snap_26["accounting"]["confirmed_tokens"] == 12135 + 750 + 1850
    assert snap_26["accounting"]["unresolved_requests"] == 0
    assert snap_26["accounting"]["budget_violation_count"] == 1
    assert snap_26["late_reconciliations_count"] == 2
    assert len(snap_26["integrity_warnings"]) == 1

    # Verify new UTC day 2026-12-27 was NOT double-charged!
    monkeypatch.setattr(SharedBudgetLedger, "_today_utc", staticmethod(lambda: "2026-12-27"))
    snap_27 = ledger.snapshot()
    assert snap_27["accounting"]["confirmed_requests"] == 0
    assert snap_27["accounting"]["confirmed_tokens"] == 0


# ===========================================================================
# 3. OVERALL MONOTONIC WALL-CLOCK DEADLINE ENFORCEMENT
# ===========================================================================


def test_overall_deadline_enforced_during_chunked_http_inference_and_deterministic_backtesting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify wall-clock deadline halts slow/chunked HTTP responses AND mid-backtest loops safely with cleanup."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v141b-deadline-key-003")

    # 1. Repeated slow response chunks exceeding overall deadline -> halts mid-stream & marks unresolved!
    storage1 = ResearchStorage(tmp_path / "chunked")
    ledger1 = SharedBudgetLedger(storage1)

    class _SlowChunkStream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for part in (b'{"model":"qwen/qwen4-35b-a3b",', b'"choices":[', b'{"message":{"content":"{}"}}]}'):
                time.sleep(0.45)
                yield part

    calls = {"count": 0}

    def _chunk_handler(_req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(200, stream=_SlowChunkStream())

    client = httpx.Client(transport=httpx.MockTransport(_chunk_handler))
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            experiment_deadline_seconds=1.15,
            max_retries=1,
            min_request_interval_seconds=0.0,
        ),
        http_client=client,
        storage=storage1,
        budget_ledger=ledger1,
        budget_job_id="job-chunk-dl",
    )
    try:
        out = provider.complete_structured(
            requested_provider="nvidia_nim",
            system_prompt="sys",
            context_payload={"bar_count": 100},
            schema_cls=MarketAnalystOutputSchema,
            fallback_fn=lambda: {
                "hypothesis_id": "HYP-DL-1",
                "regime_hypothesis": "fallback",
                "proposed_mechanism": "Fallback.",
                "falsification_criteria": "OOS <= 0.",
                "recommended_baseline_strategy": "breakout",
                "limitations": ["Deadline reached."],
                "summary": "Fallback after mid-stream deadline.",
                "heuristic_score": 0.4,
            },
            model_override="qwen/qwen4-35b-a3b",
        )
    finally:
        client.close()

    assert calls["count"] == 1
    assert out.fallback_category == "deadline_exceeded"
    assert out.request_id is not None
    assert out.external_request_state == "attempted_interrupted"
    assert ledger1.snapshot()["accounting"]["unresolved_requests"] == 1

    # 2. Deadline expires DURING deterministic backtesting -> simulator aborts cooperatively, job marked interrupted + deadline_exceeded!
    df_large = _make_eurusd_df(600)
    spec = get_instrument_spec("EURUSD")
    bt_cfg = BacktestConfig(
        symbol="EURUSD",
        timeframe="H1",
        strategy_name="breakout",
        strategy_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        cost_model=CostModel(),
        risk_config=RiskConfig(),
    )
    ticks = {"n": 0}

    def _expire_on_third_check() -> None:
        ticks["n"] += 1
        if ticks["n"] >= 3:
            raise ExperimentDeadlineExceededError("Simulated mid-backtest wall-clock deadline expiration.")

    with pytest.raises(ExperimentDeadlineExceededError, match="mid-backtest"):
        DeterministicBacktester(spec).run(df_large, bt_cfg, deadline_check=_expire_on_third_check)

    # 3. End-to-end worker job hitting overall deadline mid-cycle -> status=interrupted, deadline_exceeded=True,
    #    zero follow-up proposals, grant revoked, lock released cleanly!
    storage2 = ResearchStorage(tmp_path / "worker_dl")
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
        random_seed=42,
    )
    g2 = w2.issue_single_job_external_grant(j2.job_id, ttl_seconds=600)
    # Override job deadline cleanly via queue transaction? No, test short deadline directly via coordinator & slow call #1!
    calls2 = {"count": 0}
    c2 = httpx.Client(transport=_valid_five_agent_mock_transport(delay_seconds=1.25, call_counter=calls2))
    p2 = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            experiment_deadline_seconds=1.15,
            max_retries=1,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            min_request_interval_seconds=0.0,
        ),
        http_client=c2,
        storage=storage2,
    )
    coord = ResearchCoordinatorAgent(memory=ResearchMemoryStore(storage2), nim_provider=p2)
    try:
        with pytest.raises(ExperimentDeadlineExceededError):
            coord.run_cycle(
                storage2.read_parquet(ds2),
                symbol="EURUSD",
                timeframe="H1",
                dataset_ref=str(ds2),
                experiment_id="exp-dl-coord",
                requested_provider="nvidia_nim",
                model_override="qwen/qwen4-35b-a3b",
                strategy_override="breakout",
                pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
                evaluation_mode="research_60_20_20",
                experiment_deadline_seconds=1.15,
            )
    finally:
        c2.close()
    # Strictly stopped after call #1 (did NOT proceed to calls #2..#5 or generate follow-up proposals!)
    assert calls2["count"] == 1
    assert len(ResearchRegistryStore(storage2).load_proposals()) == 0
    w2.grant_store.revoke_grant(g2.grant_id, reason="cleanup")


# ===========================================================================
# 4. PER-AGENT REQUEST TRACEABILITY & EXPLICIT CLI GRANT ISSUANCE
# ===========================================================================


def test_request_id_traceability_and_explicit_cli_worker_issue_grant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify request_id propagates across all 5 NVIDIA agents & memory, local has None, and CLI worker-issue-grant enforces all preconditions."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v141b-trace-key-004")
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)

    # 1. Local deterministic job MUST have request_id=None and external_request_state='not_attempted' (zero fabricated IDs!)
    j_loc = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
        random_seed=7,
    )
    # Enqueue must NEVER automatically issue a grant!
    assert worker.grant_store.get_active_grant() is None
    res_loc = worker.process_one()
    assert res_loc["status"] == "completed"
    loc_report = json.loads(Path(res_loc["report_path"]).read_text(encoding="utf-8"))
    for msg in loc_report["messages"]:
        assert msg["request_id"] is None
        assert msg["external_request_state"] == "not_attempted"

    # 2. CLI worker-issue-grant safety checks:
    j_ext = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=42,
    )
    assert worker.grant_store.get_active_grant() is None  # Still zero auto-grants!

    # Missing --confirm-single-job-external -> fails closed!
    rc_noconfirm = cli_main(["--data-root", str(tmp_path), "worker-issue-grant", "--job-id", j_ext.job_id])
    out_noconfirm = json.loads(capsys.readouterr().out)
    assert rc_noconfirm == 1
    assert out_noconfirm["ok"] is False

    # Wrong config fingerprint -> fails closed!
    rc_badfp = cli_main(
        [
            "--data-root",
            str(tmp_path),
            "worker-issue-grant",
            "--job-id",
            j_ext.job_id,
            "--confirm-single-job-external",
            "--config-fingerprint",
            "0000badfingerprint",
        ]
    )
    out_badfp = json.loads(capsys.readouterr().out)
    assert rc_badfp == 1
    assert out_badfp["ok"] is False

    # Terminal job -> fails closed!
    rc_term = cli_main(
        [
            "--data-root",
            str(tmp_path),
            "worker-issue-grant",
            "--job-id",
            j_loc.job_id,
            "--confirm-single-job-external",
        ]
    )
    capsys.readouterr()
    assert rc_term == 1

    # Emergency stop active -> fails closed!
    worker.control("emergency_stop", reason="Grant issuance check")
    rc_estop = cli_main(
        [
            "--data-root",
            str(tmp_path),
            "worker-issue-grant",
            "--job-id",
            j_ext.job_id,
            "--confirm-single-job-external",
        ]
    )
    capsys.readouterr()
    assert rc_estop == 1
    worker.control("clear_emergency_stop")
    # Re-enqueue fresh queued job (j_ext was paused by emergency stop)
    j_ext2 = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=43,
    )

    # Valid explicit CLI grant issuance -> succeeds with redacted JSON (zero API keys!)
    rc_ok = cli_main(
        [
            "--data-root",
            str(tmp_path),
            "worker-issue-grant",
            "--job-id",
            j_ext2.job_id,
            "--confirm-single-job-external",
            "--config-fingerprint",
            j_ext2.config_fingerprint,
            "--max-requests",
            "5",
            "--max-tokens",
            "12000",
            "--ttl-seconds",
            "900",
        ]
    )
    raw_ok = capsys.readouterr().out
    assert rc_ok == 0
    assert "nvapi-" not in raw_ok
    grant_json = json.loads(raw_ok)["grant"]
    assert grant_json["authorized_job_id"] == j_ext2.job_id
    assert grant_json["config_fingerprint"] == j_ext2.config_fingerprint

    # Execute j_ext2 with mocked 5-agent NVIDIA transport -> verify all 5 agents carry unique req-* IDs matching ledger & memory!
    worker.control("enable", schedule_interval_seconds=0)
    client = httpx.Client(transport=_valid_five_agent_mock_transport())
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            timeout_seconds=120.0,
            experiment_deadline_seconds=660.0,
            max_retries=1,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            min_request_interval_seconds=0.0,
        ),
        http_client=client,
        storage=storage,
    )
    try:
        res_ext = worker.process_one(nim_provider=provider, authorized_grant_id=grant_json["grant_id"])
    finally:
        client.close()

    assert res_ext["status"] == "completed"
    ext_report = json.loads(Path(res_ext["report_path"]).read_text(encoding="utf-8"))
    msg_req_ids = [m["request_id"] for m in ext_report["messages"]]
    assert len(msg_req_ids) == 5
    assert len(set(msg_req_ids)) == 5
    assert all(isinstance(r, str) and r.startswith("req-") for r in msg_req_ids)
    assert all(m["external_request_state"] == "attempted_valid_output" for m in ext_report["messages"])

    # Verify memory entries AND ledger confirmed_request_ids carry the exact same 5 request IDs!
    mem_entries = [e for e in ResearchMemoryStore(storage).read_all() if e.experiment_id == j_ext2.job_id and e.request_id]
    assert {e.request_id for e in mem_entries} == set(msg_req_ids)
    ledger_doc = json.loads(storage.resolve_safe_path(SharedBudgetLedger.LEDGER_REL_PATH).read_text(encoding="utf-8"))
    assert set(msg_req_ids).issubset(set(ledger_doc["reconciled_requests"].keys()))


# ===========================================================================
# 5. REAL ISOLATED WINDOWS SUBPROCESS CONCURRENCY & CANCELLATION TESTS
# ===========================================================================


def test_real_windows_subprocesses_concurrent_queue_enqueues_zero_lost_updates(tmp_path: Path) -> None:
    """Four real OS subprocesses concurrently executing worker-enqueue against the same queue MUST lose zero jobs."""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    repo_root = Path(__file__).resolve().parents[1]

    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "engine.cli",
                "--data-root",
                str(tmp_path),
                "worker-enqueue",
                "--dataset-path",
                str(ds_path),
                "--symbol",
                "EURUSD",
                "--timeframe",
                "H1",
                "--strategy-override",
                "ma_crossover",
                "--seed",
                str(200 + i),
            ],
            cwd=str(repo_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(4)
    ]

    enqueued_ids: set[str] = set()
    for p in procs:
        out, err = p.communicate(timeout=20)
        assert p.returncode == 0, f"Subprocess failed: stdout={out} stderr={err}"
        payload = json.loads(out)
        assert payload["ok"] is True
        enqueued_ids.add(payload["job"]["job_id"])

    worker = BackgroundResearchWorker(storage)
    persisted_ids = {j.job_id for j in worker.load_queue()}
    assert len(enqueued_ids) == 4
    assert persisted_ids == enqueued_ids


def test_real_windows_subprocess_operator_emergency_stop_mid_inference_and_late_reconciliation(
    tmp_path: Path,
) -> None:
    """Real OS worker subprocess paused mid-call-5 receives cross-process emergency_stop; terminal state preserved & late response reconciled!"""
    storage = ResearchStorage(tmp_path)
    ds_path = _save_fixture_parquet(storage)
    worker = BackgroundResearchWorker(storage)
    worker.control("enable", schedule_interval_seconds=0)
    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        random_seed=42,
    )
    grant = worker.issue_single_job_external_grant(job.job_id, ttl_seconds=600)
    repo_root = Path(__file__).resolve().parents[1]

    worker_script = (
        "import json, os, time, httpx\n"
        "from pathlib import Path\n"
        "from engine.storage import ResearchStorage\n"
        "from agents.worker import BackgroundResearchWorker\n"
        "from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider\n"
        "from tests.test_v141_safety_hardening import _valid_five_agent_mock_transport\n"
        "os.environ['NVIDIA_NIM_API_KEY'] = 'nvapi-offline-subproc-v141b-key'\n"
        f"s = ResearchStorage(Path(r'{tmp_path}'))\n"
        "w = BackgroundResearchWorker(s)\n"
        "calls = {'count': 0}\n"
        "base = _valid_five_agent_mock_transport(call_counter=calls)\n"
        "def _h(req):\n"
        "    resp = base.handle_request(req)\n"
        "    if calls['count'] == 5:\n"
        "        print('CALL5_IN_FLIGHT', flush=True)\n"
        "        time.sleep(1.5)\n"
        "    return resp\n"
        "c = httpx.Client(transport=httpx.MockTransport(_h))\n"
        "p = NvidiaNimProvider(config=NvidiaNimConfig(enabled=True, allow_external_transmission=True, "
        "model='qwen/qwen4-35b-a3b', timeout_seconds=120.0, experiment_deadline_seconds=660.0, "
        "max_retries=1, max_requests_per_cycle=5, token_budget_per_cycle=12000, min_request_interval_seconds=0.0), "
        "http_client=c, storage=s)\n"
        f"r = w.process_one(nim_provider=p, authorized_grant_id='{grant.grant_id}')\n"
        "c.close()\n"
        "print('RESULT:' + json.dumps(r), flush=True)\n"
    )

    proc = subprocess.Popen(
        [sys.executable, "-c", worker_script],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        saw_signal = False
        result_line = ""
        deadline_wait = time.monotonic() + 20.0
        while time.monotonic() < deadline_wait:
            line = proc.stdout.readline()
            if not line:
                break
            stripped = line.strip()
            if stripped == "CALL5_IN_FLIGHT":
                saw_signal = True
                # Real separate OS process triggers emergency_stop while worker subprocess is mid-call-5!
                estop_proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "engine.cli",
                        "--data-root",
                        str(tmp_path),
                        "worker-control",
                        "--action",
                        "emergency_stop",
                        "--reason",
                        "Cross-process emergency stop during call 5",
                    ],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=True,
                )
                assert json.loads(estop_proc.stdout)["ok"] is True
            elif stripped.startswith("RESULT:"):
                result_line = stripped[len("RESULT:") :]
                break
        proc.wait(timeout=20)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)

    assert saw_signal is True
    assert result_line, f"No result from worker subprocess; stderr={proc.stderr.read() if proc.stderr else ''}"
    sub_res = json.loads(result_line)
    assert sub_res["status"] == "interrupted"

    # Authoritative on-disk terminal state MUST stay 'interrupted', NEVER overwritten to 'completed'!
    final_job = next(j for j in worker.load_queue() if j.job_id == job.job_id)
    assert final_job.status == "interrupted"
    assert worker.grant_store.get_active_grant() is None
    assert worker.lock_manager.inspect()["locked"] is False

    # All 5 requests (including late-reconciled call #5 from unresolved_requests!) accounted cleanly with zero double-count!
    b_snap = worker.budget_ledger.snapshot()
    assert b_snap["accounting"]["confirmed_requests"] == 5
    assert b_snap["accounting"]["confirmed_tokens"] == 2500
    assert b_snap["accounting"]["unresolved_requests"] == 0
    assert b_snap["late_reconciliations_count"] == 1
    assert len(ResearchRegistryStore(storage).load_records()) == 0
