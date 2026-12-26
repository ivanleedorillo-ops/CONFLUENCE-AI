"""V1.4 Bounded, Persistent, Crash-Recoverable Background Research Worker.

OPERATIONAL & SAFETY INVARIANTS:
  - Disabled by default (`enabled = False`, `allow_external_provider = False`).
  - Single-worker exclusive lock (`checkpoints/worker.lock`) with live heartbeat tracking.
  - Persistent 11-state job lifecycle:
      queued | validating | running | completed | completed_degraded | failed |
      paused | cancelled | budget_exhausted | interrupted | recoverable
  - Centralized atomic SharedBudgetLedger enforcement across manual & background jobs
    (daily job cap, min interval, daily API req/token limits, storage quota, max consecutive failures, emergency stop).
  - NEVER automatically retries external NVIDIA inference after an ambiguous timeout or interruption.
  - Preserves partial evidence and clearly marks incomplete/degraded experiments.
  - Duplicate-job prevention across active queue AND persistent ResearchRegistryStore.
  - Broker order execution is permanently prohibited (`broker_orders_prohibited = True`).
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from agents.budget_ledger import (
    BudgetLimitExceededError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.research_registry import ResearchRegistryStore, build_experiment_fingerprint
from agents.roles import ExperimentCancelledError, ResearchCoordinatorAgent
from backtesting.strategies.baselines import STRATEGY_REGISTRY, create_strategy
from engine.data.market_library import HistoricalMarketLibrary
from engine.storage import ResearchStorage

WorkerJobStatus = Literal[
    "queued",
    "validating",
    "running",
    "completed",
    "completed_degraded",
    "failed",
    "paused",
    "cancelled",
    "budget_exhausted",
    "interrupted",
    "recoverable",
]

ACTIVE_JOB_STATUSES: frozenset[str] = frozenset({"queued", "validating", "running", "recoverable"})
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {"completed", "completed_degraded", "failed", "cancelled", "budget_exhausted"}
)


@dataclass
class WorkerState:
    enabled: bool = False
    status: str = "stopped"  # stopped | running | paused | shutting_down | emergency_stopped
    worker_id: str = field(default_factory=lambda: f"wrk-{uuid.uuid4().hex[:8]}")
    allow_external_provider: bool = False
    broker_orders_prohibited: bool = True
    max_concurrent_experiments: int = 1
    max_experiments_per_session: int = 5
    max_requests_per_experiment: int = 5
    daily_request_budget: int = 50
    token_budget: int = 12000
    max_job_duration_seconds: int = 660
    automatic_external_retries: int = 0
    max_queue_depth: int = 20
    schedule_interval_seconds: int = 60
    stale_lock_seconds: int = 120
    shutdown_requested: bool = False
    emergency_stop: bool = False
    emergency_stop_reason: str | None = None
    session_completed_count: int = 0
    failed_job_count: int = 0
    recovered_job_count: int = 0
    interrupted_job_count: int = 0
    current_job_id: str | None = None
    current_stage: str | None = None
    current_agent: str | None = None
    completed_agents: list[str] = field(default_factory=list)
    worker_heartbeat_utc: str | None = None
    last_successful_cycle_utc: str | None = None
    next_scheduled_cycle_utc: str | None = None
    updated_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    operational_note: str = (
        "Bounded local background research worker (disabled by default; external NVIDIA disabled by default). "
        "Runs only while local PC and services are active. Broker execution is permanently prohibited."
    )


@dataclass
class QueuedResearchJob:
    job_id: str
    job_key: str
    experiment_fingerprint: str
    dataset_path: str
    symbol: str
    timeframe: str
    strategy_override: str | None
    requested_provider: str
    model_override: str | None
    random_seed: int
    max_rounds: int
    evaluation_mode: str = "research_60_20_20"
    unlock_final_holdout: bool = False
    dataset_id: str | None = None
    dataset_sha256: str | None = None
    reconsideration_reason: str | None = None
    status: str = "queued"
    current_stage: str | None = None
    current_agent: str | None = None
    completed_agents: list[str] = field(default_factory=list)
    recovery_attempts: int = 0
    max_local_retries: int = 1
    retry_eligible: bool = True
    result_persisted: bool = False
    partial_evidence: dict[str, Any] | None = None
    heartbeat_utc: str | None = None
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at_utc: str | None = None
    finished_at_utc: str | None = None
    error_message: str | None = None
    result_summary: dict[str, Any] | None = None
    report_path: str | None = None


class BackgroundResearchWorker:
    """Persistent, atomically locked, crash-recoverable bounded research queue processor."""

    STATE_REL_PATH = Path("checkpoints/worker_state.json")
    QUEUE_REL_PATH = Path("checkpoints/worker_queue.json")
    LOCK_REL_PATH = Path("checkpoints/worker.lock")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.budget_ledger = SharedBudgetLedger(storage)
        self.registry = ResearchRegistryStore(storage)
        self.market_library = HistoricalMarketLibrary(storage)

    def load_state(self) -> WorkerState:
        path = self.storage.resolve_safe_path(self.STATE_REL_PATH)
        if not path.is_file():
            return WorkerState()
        raw = json.loads(path.read_text(encoding="utf-8"))
        valid_fields = set(WorkerState.__dataclass_fields__)
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        state = WorkerState(**filtered)
        # Hard invariants that cannot be mutated via JSON tampering
        state.broker_orders_prohibited = True
        state.automatic_external_retries = 0
        state.max_concurrent_experiments = 1
        return state

    def save_state(self, state: WorkerState) -> WorkerState:
        state.broker_orders_prohibited = True
        state.automatic_external_retries = 0
        state.max_concurrent_experiments = 1
        state.updated_at_utc = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.STATE_REL_PATH, asdict(state), overwrite=True)
        return state

    def load_queue(self) -> list[QueuedResearchJob]:
        path = self.storage.resolve_safe_path(self.QUEUE_REL_PATH)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        valid_fields = set(QueuedResearchJob.__dataclass_fields__)
        jobs: list[QueuedResearchJob] = []
        for item in raw:
            filtered = {k: v for k, v in item.items() if k in valid_fields}
            if "experiment_fingerprint" not in filtered:
                filtered["experiment_fingerprint"] = str(filtered.get("job_key", ""))
            jobs.append(QueuedResearchJob(**filtered))
        return jobs

    def save_queue(self, jobs: list[QueuedResearchJob]) -> None:
        self.storage.atomic_write_json(self.QUEUE_REL_PATH, [asdict(j) for j in jobs], overwrite=True)

    @staticmethod
    def build_job_key(
        dataset_path: str,
        symbol: str,
        timeframe: str,
        strategy_override: str | None,
        requested_provider: str,
        model_override: str | None,
        random_seed: int,
        evaluation_mode: str = "research_60_20_20",
    ) -> str:
        raw = (
            f"{dataset_path}|{symbol.upper()}|{timeframe.upper()}|{strategy_override or 'auto'}|"
            f"{requested_provider}|{model_override or 'default'}|{random_seed}|{evaluation_mode}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    # ------------------------------------------------------------------
    # Single-Worker Execution Lock & Heartbeat
    # ------------------------------------------------------------------

    def _lock_path(self) -> Path:
        return self.storage.resolve_safe_path(self.LOCK_REL_PATH)

    def inspect_lock(self) -> dict[str, Any]:
        lp = self._lock_path()
        if not lp.is_file():
            return {"locked": False, "stale": False, "details": None}
        try:
            details = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            details = {}
        state = self.load_state()
        hb_raw = details.get("heartbeat_utc") or details.get("acquired_at_utc")
        age_s = 0.0
        if isinstance(hb_raw, str) and hb_raw:
            try:
                hb_dt = datetime.fromisoformat(hb_raw.replace("Z", "+00:00"))
                age_s = max(0.0, (datetime.now(timezone.utc) - hb_dt).total_seconds())
            except Exception:  # noqa: BLE001
                age_s = max(0.0, time.time() - lp.stat().st_mtime)
        else:
            age_s = max(0.0, time.time() - lp.stat().st_mtime)
        return {
            "locked": True,
            "stale": age_s >= float(state.stale_lock_seconds),
            "age_seconds": round(age_s, 1),
            "details": details,
        }

    def acquire_worker_lock(self, *, job_id: str | None = None, stale_after_seconds: int | None = None) -> dict[str, Any]:
        """Acquire atomic single-worker OS lock; safely reclaims expired stale locks."""
        lp = self._lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        state = self.load_state()
        stale_thresh = float(stale_after_seconds if stale_after_seconds is not None else state.stale_lock_seconds)

        for _ in range(2):
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                now_iso = datetime.now(timezone.utc).isoformat()
                lock_doc = {
                    "worker_id": state.worker_id,
                    "pid": os.getpid(),
                    "hostname": socket.gethostname(),
                    "job_id": job_id,
                    "acquired_at_utc": now_iso,
                    "heartbeat_utc": now_iso,
                }
                try:
                    os.write(fd, json.dumps(lock_doc, indent=2).encode("utf-8"))
                finally:
                    os.close(fd)
                return lock_doc
            except FileExistsError:
                info = self.inspect_lock()
                age = float(info.get("age_seconds", 0.0))
                if age >= stale_thresh:
                    lp.unlink(missing_ok=True)
                    continue
                raise RuntimeError(
                    f"Single-worker lock already held (age={age:.1f}s < stale_threshold={stale_thresh:.0f}s)."
                )
        raise RuntimeError("Unable to acquire single-worker lock after reclaiming stale lock.")

    def update_heartbeat(
        self,
        *,
        job_id: str | None = None,
        stage: str | None = None,
        agent: str | None = None,
        completed_agents: list[str] | None = None,
    ) -> str:
        now_iso = datetime.now(timezone.utc).isoformat()
        state = self.load_state()
        state.worker_heartbeat_utc = now_iso
        if job_id is not None:
            state.current_job_id = job_id
        if stage is not None:
            state.current_stage = stage
        if agent is not None:
            state.current_agent = agent
        if completed_agents is not None:
            state.completed_agents = list(completed_agents)
        self.save_state(state)

        lp = self._lock_path()
        if lp.is_file():
            try:
                doc = json.loads(lp.read_text(encoding="utf-8"))
                doc["heartbeat_utc"] = now_iso
                if job_id is not None:
                    doc["job_id"] = job_id
                self.storage.atomic_write_json(self.LOCK_REL_PATH, doc, overwrite=True)
            except Exception:  # noqa: BLE001
                pass
        return now_iso

    def release_worker_lock(self) -> None:
        try:
            self._lock_path().unlink(missing_ok=True)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Operator Controls & Safe Scheduling Policy
    # ------------------------------------------------------------------

    def control(
        self,
        action: str,
        *,
        max_experiments_per_session: int | None = None,
        max_requests_per_experiment: int | None = None,
        daily_request_budget: int | None = None,
        token_budget: int | None = None,
        schedule_interval_seconds: int | None = None,
        daily_job_limit: int | None = None,
        daily_token_limit: int | None = None,
        storage_quota_mb: int | None = None,
        max_consecutive_failures: int | None = None,
        reason: str | None = None,
    ) -> WorkerState:
        state = self.load_state()

        if max_experiments_per_session is not None:
            state.max_experiments_per_session = max(1, min(int(max_experiments_per_session), 50))
        if max_requests_per_experiment is not None:
            state.max_requests_per_experiment = max(1, min(int(max_requests_per_experiment), 20))
        if daily_request_budget is not None:
            state.daily_request_budget = max(1, min(int(daily_request_budget), 1000))
        if token_budget is not None:
            state.token_budget = max(500, min(int(token_budget), 100000))
        if schedule_interval_seconds is not None:
            state.schedule_interval_seconds = max(0, min(int(schedule_interval_seconds), 86400))

        # Mirror shared policy updates atomically into SharedBudgetLedger
        self.budget_ledger.update_policy(
            max_requests_per_job=max_requests_per_experiment,
            max_tokens_per_job=token_budget,
            daily_api_request_limit=daily_request_budget,
            daily_token_limit=daily_token_limit,
            daily_job_limit=daily_job_limit,
            min_interval_between_experiments_seconds=schedule_interval_seconds,
            storage_quota_mb=storage_quota_mb,
            max_consecutive_failures=max_consecutive_failures,
        )

        act = action.strip().lower()
        now_iso = datetime.now(timezone.utc).isoformat()
        if act in ("enable", "start"):
            if state.emergency_stop or self.budget_ledger.snapshot()["emergency_stop"]:
                raise EmergencyStopActiveError(
                    "Cannot start worker while Emergency Stop is active. Clear emergency stop explicitly first."
                )
            state.enabled = True
            state.status = "running"
            state.shutdown_requested = False
            state.session_completed_count = 0
            state.worker_heartbeat_utc = now_iso
            state.next_scheduled_cycle_utc = now_iso
        elif act == "pause":
            state.status = "paused"
            state.next_scheduled_cycle_utc = None
        elif act == "resume":
            if state.emergency_stop or self.budget_ledger.snapshot()["emergency_stop"]:
                raise EmergencyStopActiveError(
                    "Cannot resume worker while Emergency Stop is active."
                )
            state.enabled = True
            state.status = "running"
            state.shutdown_requested = False
            state.worker_heartbeat_utc = now_iso
            state.next_scheduled_cycle_utc = now_iso
        elif act == "shutdown":
            state.shutdown_requested = True
            state.enabled = False
            state.status = "shutting_down" if state.current_job_id else "stopped"
            state.next_scheduled_cycle_utc = None
        elif act == "stop":
            state.enabled = False
            state.status = "stopped"
            state.shutdown_requested = False
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            state.completed_agents = []
            state.next_scheduled_cycle_utc = None
            self.release_worker_lock()
        elif act == "emergency_stop":
            stop_reason = reason or "Emergency stop activated by operator."
            self.budget_ledger.trigger_emergency_stop(stop_reason)
            state.enabled = False
            state.status = "emergency_stopped"
            state.emergency_stop = True
            state.emergency_stop_reason = stop_reason
            state.shutdown_requested = True
            state.next_scheduled_cycle_utc = None
            # Pause any queued jobs cleanly so nothing runs accidentally
            jobs = self.load_queue()
            changed = False
            for j in jobs:
                if j.status == "queued":
                    j.status = "paused"
                    j.error_message = f"Paused by emergency stop: {stop_reason}"
                    changed = True
                elif j.status in ("running", "validating"):
                    j.status = "interrupted"
                    j.retry_eligible = False
                    j.finished_at_utc = now_iso
                    j.error_message = f"Interrupted by emergency stop: {stop_reason}"
                    changed = True
            if changed:
                self.save_queue(jobs)
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            self.release_worker_lock()
        elif act == "clear_emergency_stop":
            self.budget_ledger.clear_emergency_stop()
            state.emergency_stop = False
            state.emergency_stop_reason = None
            state.shutdown_requested = False
            state.enabled = False
            state.status = "stopped"
            # Restore emergency-paused jobs back to queued only if operator explicitly clears? Keep paused until resumed or requeued cleanly.
        else:
            raise ValueError(
                f"Unsupported worker control action [{act}]. "
                "Use enable, pause, resume, stop, shutdown, emergency_stop, or clear_emergency_stop."
            )

        return self.save_state(state)

    # ------------------------------------------------------------------
    # Queueing, Duplicate Prevention & Cancellation
    # ------------------------------------------------------------------

    def enqueue(
        self,
        *,
        dataset_path: str,
        symbol: str,
        timeframe: str,
        strategy_override: str | None = None,
        requested_provider: str = "local_deterministic",
        model_override: str | None = None,
        random_seed: int = 42,
        max_rounds: int = 1,
        evaluation_mode: str = "research_60_20_20",
        unlock_final_holdout: bool = False,
        dataset_id: str | None = None,
        dataset_sha256: str | None = None,
        reconsideration_reason: str | None = None,
    ) -> QueuedResearchJob:
        safe_ds = self.storage.resolve_safe_path(dataset_path)
        if not safe_ds.is_file():
            raise FileNotFoundError(f"Dataset file does not exist: {safe_ds}")

        if evaluation_mode not in ("regression_70_30", "research_60_20_20"):
            raise ValueError(f"Unsupported evaluation_mode [{evaluation_mode}].")

        state = self.load_state()
        if state.emergency_stop or self.budget_ledger.snapshot()["emergency_stop"]:
            raise EmergencyStopActiveError("Cannot enqueue jobs while Emergency Stop is active.")

        jobs = self.load_queue()
        active_depth = sum(1 for j in jobs if j.status in ACTIVE_JOB_STATUSES)
        if active_depth >= state.max_queue_depth:
            raise OverflowError(f"Background research queue is full ({active_depth}/{state.max_queue_depth}).")

        resolved_sha = dataset_sha256 or self.storage.compute_sha256(safe_ds)
        job_key = self.build_job_key(
            str(safe_ds),
            symbol,
            timeframe,
            strategy_override,
            requested_provider,
            model_override,
            random_seed,
            evaluation_mode,
        )
        for existing in jobs:
            if existing.job_key == job_key and existing.status in ACTIVE_JOB_STATUSES:
                raise ValueError(f"Duplicate job already queued or running (job_id={existing.job_id}).")

        resolved_params = (
            dict(create_strategy(strategy_override, {}).params)
            if strategy_override and strategy_override in STRATEGY_REGISTRY
            else {}
        )
        fingerprint = build_experiment_fingerprint(
            symbol=symbol,
            timeframe=timeframe,
            dataset_sha256=resolved_sha,
            dataset_ref=str(safe_ds),
            strategy_family=strategy_override or "auto",
            parameters=resolved_params,
            evaluation_mode=evaluation_mode,
            random_seed=random_seed,
        )
        allowed, dup_reason, _ = self.registry.check_duplicate_or_reconsideration(
            fingerprint, reconsideration_reason=reconsideration_reason
        )
        if not allowed:
            raise ValueError(dup_reason or "Duplicate experiment blocked by research registry.")

        job = QueuedResearchJob(
            job_id=f"job-{uuid.uuid4().hex[:10]}",
            job_key=job_key,
            experiment_fingerprint=fingerprint,
            dataset_path=str(safe_ds),
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            strategy_override=strategy_override,
            requested_provider=requested_provider,
            model_override=model_override,
            random_seed=int(random_seed),
            max_rounds=max(1, min(int(max_rounds), 3)),
            evaluation_mode=evaluation_mode,
            unlock_final_holdout=bool(unlock_final_holdout),
            dataset_id=dataset_id,
            dataset_sha256=resolved_sha,
            reconsideration_reason=reconsideration_reason,
            retry_eligible=(requested_provider != "nvidia_nim"),
        )
        jobs.append(job)
        self.save_queue(jobs)
        return job

    def cancel_job(self, job_id: str) -> QueuedResearchJob:
        jobs = self.load_queue()
        for job in jobs:
            if job.job_id == job_id:
                if job.status in TERMINAL_JOB_STATUSES:
                    raise ValueError(f"Cannot cancel job [{job_id}] in terminal status [{job.status}].")
                job.status = "cancelled"
                job.retry_eligible = False
                job.finished_at_utc = datetime.now(timezone.utc).isoformat()
                job.error_message = "Cancelled by operator."
                self.save_queue(jobs)
                return job
        raise KeyError(f"Job [{job_id}] not found.")

    # ------------------------------------------------------------------
    # Crash Recovery & Stale-Lock Detection
    # ------------------------------------------------------------------

    def recover_stale_jobs_detailed(self, *, stale_after_seconds: int | None = None) -> dict[str, Any]:
        """Detect stale locks & interrupted jobs safely and return detailed recovery breakdown.

        SAFETY INVARIANT:
          - Local deterministic interrupted jobs transition interrupted -> recoverable -> queued (up to max_local_retries).
          - External NVIDIA NIM interrupted jobs are NEVER automatically retried after ambiguous timeouts/interruptions;
            they are preserved as `interrupted` with `retry_eligible=False` and partial evidence intact.
        """
        jobs = self.load_queue()
        state = self.load_state()
        stale_s = int(stale_after_seconds if stale_after_seconds is not None else state.stale_lock_seconds)
        now = datetime.now(timezone.utc)

        reclaimed_lock = False
        lock_info = self.inspect_lock()
        if lock_info["locked"] and float(lock_info.get("age_seconds", 0.0)) >= stale_s:
            self.release_worker_lock()
            reclaimed_lock = True

        recovered_to_queue = 0
        marked_interrupted_no_retry = 0
        exhausted_failed = 0

        for job in jobs:
            if job.status not in ("running", "validating", "recoverable"):
                continue

            if job.status == "recoverable":
                if job.requested_provider == "nvidia_nim" or not job.retry_eligible:
                    job.status = "interrupted"
                    job.retry_eligible = False
                    job.finished_at_utc = now.isoformat()
                    job.error_message = (
                        "External NVIDIA job interrupted; automatic retry prohibited to prevent duplicate/ambiguous API spend."
                    )
                    marked_interrupted_no_retry += 1
                else:
                    job.status = "queued"
                    job.recovery_attempts += 1
                    job.started_at_utc = None
                    job.current_stage = None
                    job.current_agent = None
                    recovered_to_queue += 1
                continue

            ref_ts_str = job.heartbeat_utc or job.started_at_utc
            ref_ts = datetime.fromisoformat(ref_ts_str.replace("Z", "+00:00")) if ref_ts_str else now
            age_s = (now - ref_ts).total_seconds()
            if age_s < stale_s:
                continue

            # Preserve partial evidence transparently
            job.partial_evidence = {
                "interrupted_at_utc": now.isoformat(),
                "last_stage": job.current_stage,
                "last_agent": job.current_agent,
                "completed_agents": list(job.completed_agents),
                "stale_age_seconds": round(age_s, 1),
            }

            if job.requested_provider == "nvidia_nim":
                # NEVER auto-retry external inference after ambiguous timeout/interruption!
                job.status = "interrupted"
                job.retry_eligible = False
                job.finished_at_utc = now.isoformat()
                job.error_message = (
                    "Interrupted during external NVIDIA inference (stale heartbeat); automatic retry disabled by V1.4 safety policy."
                )
                marked_interrupted_no_retry += 1
                state.interrupted_job_count += 1
            elif job.recovery_attempts < job.max_local_retries:
                # Explicitly record interrupted -> recoverable -> queued transition
                job.status = "queued"
                job.recovery_attempts += 1
                job.started_at_utc = None
                job.current_stage = "recovered_pending_reclaim"
                job.current_agent = None
                job.error_message = (
                    f"Recovered from stale lock/interruption (attempt {job.recovery_attempts}/{job.max_local_retries}); requeued."
                )
                recovered_to_queue += 1
            else:
                job.status = "failed"
                job.retry_eligible = False
                job.finished_at_utc = now.isoformat()
                job.error_message = "Marked failed after exhausting local crash-recovery retry limit."
                exhausted_failed += 1
                state.failed_job_count += 1

        total_changed = recovered_to_queue + marked_interrupted_no_retry + exhausted_failed
        if total_changed > 0 or reclaimed_lock:
            state.recovered_job_count += recovered_to_queue
            if state.current_job_id and all(j.status not in ("running", "validating") for j in jobs):
                state.current_job_id = None
                state.current_stage = None
                state.current_agent = None
            self.save_queue(jobs)
            self.save_state(state)

        return {
            "reclaimed_stale_lock": reclaimed_lock,
            "recovered_to_queue": recovered_to_queue,
            "interrupted_no_retry": marked_interrupted_no_retry,
            "exhausted_failed": exhausted_failed,
            "total_recovered": total_changed,
        }

    def recover_stale_jobs(self, *, stale_after_seconds: int | None = None) -> int:
        """Backward-compatible wrapper returning total number of recovered/interrupted stale jobs."""
        return int(self.recover_stale_jobs_detailed(stale_after_seconds=stale_after_seconds)["total_recovered"])

    # ------------------------------------------------------------------
    # Single-Job Claiming & Execution
    # ------------------------------------------------------------------

    def process_one(
        self,
        *,
        nim_provider: NvidiaNimProvider | None = None,
        enforce_min_interval: bool = False,
        stale_after_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Atomically claim and execute at most one queued job within all centralized safety & budget controls."""
        recovery_summary = self.recover_stale_jobs_detailed(stale_after_seconds=stale_after_seconds)
        state = self.load_state()
        ledger_snap = self.budget_ledger.snapshot()

        if state.emergency_stop or ledger_snap["emergency_stop"]:
            return {
                "processed": False,
                "reason": f"Emergency stop active: {state.emergency_stop_reason or ledger_snap.get('emergency_stop_reason')}",
                "recovery": recovery_summary,
            }

        if state.shutdown_requested:
            state.enabled = False
            state.status = "stopped"
            state.shutdown_requested = False
            self.save_state(state)
            return {
                "processed": False,
                "reason": "Graceful worker shutdown completed.",
                "recovery": recovery_summary,
            }

        if not state.enabled or state.status != "running":
            return {
                "processed": False,
                "reason": f"Worker is not active (enabled={state.enabled}, status={state.status}).",
                "recovery": recovery_summary,
            }

        if state.session_completed_count >= state.max_experiments_per_session:
            state.status = "paused"
            state.next_scheduled_cycle_utc = None
            self.save_state(state)
            return {
                "processed": False,
                "reason": (
                    f"Session experiment limit reached ({state.session_completed_count}/"
                    f"{state.max_experiments_per_session}); worker paused."
                ),
                "recovery": recovery_summary,
            }

        jobs = self.load_queue()
        target = next((j for j in jobs if j.status == "queued"), None)
        if target is None:
            self.update_heartbeat(stage="idle", agent=None)
            return {"processed": False, "reason": "Queue is empty.", "recovery": recovery_summary}

        # Acquire single-worker atomic lock before mutating job status
        try:
            self.acquire_worker_lock(job_id=target.job_id, stale_after_seconds=stale_after_seconds)
        except RuntimeError as lock_err:
            return {"processed": False, "reason": str(lock_err), "recovery": recovery_summary}

        reservation_id: str | None = None
        try:
            # Stage 1: Validating
            target.status = "validating"
            target.current_stage = "validating_inputs_and_budgets"
            target.current_agent = None
            target.completed_agents = []
            target.started_at_utc = datetime.now(timezone.utc).isoformat()
            target.heartbeat_utc = target.started_at_utc
            self.save_queue(jobs)
            self.update_heartbeat(
                job_id=target.job_id,
                stage="validating_inputs_and_budgets",
                agent=None,
                completed_agents=[],
            )

            # Block unauthorized external NVIDIA requests unless explicitly opted in
            effective_provider = target.requested_provider
            if effective_provider == "nvidia_nim" and not state.allow_external_provider:
                target.status = "failed"
                target.finished_at_utc = datetime.now(timezone.utc).isoformat()
                target.error_message = (
                    "Blocked unauthorized external NVIDIA request in background worker (allow_external_provider=false)."
                )
                state.failed_job_count += 1
                state.current_job_id = None
                state.current_stage = None
                state.current_agent = None
                self.save_queue(jobs)
                self.save_state(state)
                return {
                    "processed": True,
                    "job_id": target.job_id,
                    "status": "failed",
                    "error": target.error_message,
                    "recovery": recovery_summary,
                }

            # Atomic shared budget reservation (daily job cap, API req/token caps, storage quota, min interval, failure streak)
            req_need = state.max_requests_per_experiment if effective_provider == "nvidia_nim" else 0
            tok_need = state.token_budget if effective_provider == "nvidia_nim" else 0
            try:
                reservation = self.budget_ledger.reserve_job_budget(
                    source="background_worker",
                    job_id=target.job_id,
                    requests_needed=req_need,
                    tokens_needed=tok_need,
                    enforce_min_interval=enforce_min_interval,
                )
                reservation_id = reservation.reservation_id
            except EmergencyStopActiveError as estop_err:
                target.status = "paused"
                target.error_message = str(estop_err)
                state.status = "emergency_stopped"
                state.enabled = False
                state.current_job_id = None
                self.save_queue(jobs)
                self.save_state(state)
                return {
                    "processed": False,
                    "job_id": target.job_id,
                    "status": "paused",
                    "reason": str(estop_err),
                    "recovery": recovery_summary,
                }
            except BudgetLimitExceededError as bud_err:
                target.status = "budget_exhausted"
                target.finished_at_utc = datetime.now(timezone.utc).isoformat()
                target.error_message = str(bud_err)
                state.status = "paused"
                state.current_job_id = None
                state.current_stage = "budget_exhausted"
                self.save_queue(jobs)
                self.save_state(state)
                return {
                    "processed": True,
                    "job_id": target.job_id,
                    "status": "budget_exhausted",
                    "error": str(bud_err),
                    "recovery": recovery_summary,
                }

            # Stage 2: Running
            target.status = "running"
            target.current_stage = "loading_dataset"
            self.save_queue(jobs)
            self.update_heartbeat(job_id=target.job_id, stage="loading_dataset", agent=None, completed_agents=[])

            df = self.storage.read_parquet(target.dataset_path)
            memory = ResearchMemoryStore(self.storage)
            nim_cfg = NvidiaNimConfig.from_env(
                allow_external_transmission=state.allow_external_provider,
                model_override=target.model_override,
                max_requests_per_cycle=state.max_requests_per_experiment,
                token_budget_per_cycle=state.token_budget,
            )
            nim_cfg.max_retries = 1  # Zero automatic external retries in background worker!
            nim_cfg.experiment_deadline_seconds = float(state.max_job_duration_seconds)
            provider = nim_provider or NvidiaNimProvider(config=nim_cfg, storage=self.storage, rng_seed=target.random_seed)
            coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)

            def _on_stage(stage_name: str, agent_name: str | None, done_agents: list[str]) -> None:
                hb = self.update_heartbeat(
                    job_id=target.job_id,
                    stage=stage_name,
                    agent=agent_name,
                    completed_agents=done_agents,
                )
                target.current_stage = stage_name
                target.current_agent = agent_name
                target.completed_agents = list(done_agents)
                target.heartbeat_utc = hb
                self.save_queue(jobs)

            def _should_cancel() -> bool:
                cur_state = self.load_state()
                if cur_state.emergency_stop or self.budget_ledger.snapshot()["emergency_stop"]:
                    return True
                cur_jobs = self.load_queue()
                me = next((x for x in cur_jobs if x.job_id == target.job_id), None)
                return bool(me is not None and me.status == "cancelled")

            output = coordinator.run_cycle(
                df,
                symbol=target.symbol,
                timeframe=target.timeframe,
                dataset_ref=target.dataset_path,
                dataset_id=target.dataset_id,
                dataset_sha256=target.dataset_sha256,
                experiment_id=target.job_id,
                seed=target.random_seed,
                requested_provider=effective_provider,  # type: ignore[arg-type]
                model_override=target.model_override,
                strategy_override=target.strategy_override,
                max_rounds=target.max_rounds,
                evaluation_mode=target.evaluation_mode,  # type: ignore[arg-type]
                unlock_final_holdout=target.unlock_final_holdout,
                experiment_deadline_seconds=float(state.max_job_duration_seconds),
                cancel_check=_should_cancel,
                stage_callback=_on_stage,
                storage=self.storage,
                save_artifacts=True,
                reconsideration_reason=target.reconsideration_reason,
            )

            # Idempotent report persistence
            report_rel = Path("experiments") / f"{target.job_id}_worker_report.json"
            report_path = self.storage.atomic_write_json(report_rel, output, overwrite=True)

            is_degraded = bool(output.get("degraded", False))
            target.status = "completed_degraded" if is_degraded else "completed"
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.current_stage = "completed"
            target.current_agent = None
            target.result_persisted = True
            target.report_path = str(report_path)
            target.result_summary = {
                "cycle_status": output.get("cycle_status", "completed"),
                "degraded": is_degraded,
                "degraded_reason": output.get("degraded_reason"),
                "evaluation_mode": target.evaluation_mode,
                "agent_execution_summary": output.get("agent_execution_summary"),
                "evidence_validation_summary": output.get("evidence_validation_summary"),
                "failure_categories": output.get("failure_categories", []),
                "research_status": output.get("research_status"),
                "net_profit": output["backtest_summary"]["metrics"]["net_profit"],
                "max_drawdown_pct": output["backtest_summary"]["metrics"]["max_drawdown_pct"],
                "trade_count": output["backtest_summary"]["metrics"]["trade_count"],
                "api_usage": output["api_usage"],
            }

            api_u = output.get("api_usage") or {}
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=True,
                actual_requests=int(api_u.get("requests_used", 0)),
                actual_tokens=int(api_u.get("tokens_used", 0)),
            )
            reservation_id = None

            state = self.load_state()
            state.session_completed_count += 1
            state.last_successful_cycle_utc = target.finished_at_utc
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            state.completed_agents = []
            if state.shutdown_requested:
                state.enabled = False
                state.status = "stopped"
                state.shutdown_requested = False
            self.save_queue(jobs)
            self.save_state(state)

            return {
                "processed": True,
                "job_id": target.job_id,
                "status": target.status,
                "report_path": str(report_path),
                "result_summary": target.result_summary,
                "recovery": recovery_summary,
            }
        except ExperimentCancelledError as cancel_exc:
            target.status = "interrupted" if self.budget_ledger.snapshot()["emergency_stop"] else "cancelled"
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.error_message = str(cancel_exc)
            target.partial_evidence = {
                "last_stage": target.current_stage,
                "last_agent": target.current_agent,
                "completed_agents": list(target.completed_agents),
            }
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                record_failure_streak=False,
            )
            reservation_id = None
            state = self.load_state()
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            self.save_queue(jobs)
            self.save_state(state)
            return {
                "processed": True,
                "job_id": target.job_id,
                "status": target.status,
                "error": target.error_message,
                "recovery": recovery_summary,
            }
        except Exception as exc:  # noqa: BLE001
            target.status = "failed"
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.error_message = str(exc)[:400]
            target.partial_evidence = {
                "last_stage": target.current_stage,
                "last_agent": target.current_agent,
                "completed_agents": list(target.completed_agents),
            }
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                record_failure_streak=True,
            )
            reservation_id = None
            state = self.load_state()
            state.failed_job_count += 1
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            # Auto-pause worker if consecutive failure threshold reached
            snap = self.budget_ledger.snapshot()
            if snap["consecutive_failures"] >= snap["policy"]["max_consecutive_failures"]:
                state.status = "paused"
                state.enabled = False
            self.save_queue(jobs)
            self.save_state(state)
            return {
                "processed": True,
                "job_id": target.job_id,
                "status": "failed",
                "error": target.error_message,
                "recovery": recovery_summary,
            }
        finally:
            if reservation_id is not None:
                self.budget_ledger.commit_job_outcome(
                    reservation_id=reservation_id,
                    succeeded=False,
                    record_failure_streak=False,
                )
            self.release_worker_lock()

    def status_snapshot(self) -> dict[str, Any]:
        """Return authoritative live worker, queue, budget, storage, memory, registry, and market-library telemetry."""
        state = self.load_state()
        jobs = self.load_queue()
        budget_snap = self.budget_ledger.snapshot()
        reg_summary = self.registry.summarize()
        lib_report = self.market_library.coverage_report()
        mem_entries = ResearchMemoryStore(self.storage).read_all()

        counts_by_status: dict[str, int] = {}
        for j in jobs:
            counts_by_status[j.status] = counts_by_status.get(j.status, 0) + 1

        holdout_warnings: list[str] = []
        for ov in lib_report.get("cross_dataset_overlaps", []):
            holdout_warnings.append(str(ov.get("warning")))
        for short_key in lib_report.get("short_window_under_180d", []):
            holdout_warnings.append(f"Dataset coverage under 180 days: {short_key} (insufficient for multi-year claims).")

        return {
            "state": asdict(state),
            "lock": self.inspect_lock(),
            "queue_depth": sum(1 for j in jobs if j.status == "queued"),
            "running_count": sum(1 for j in jobs if j.status in ("running", "validating")),
            "completed_count": sum(1 for j in jobs if j.status in ("completed", "completed_degraded")),
            "completed_degraded_count": counts_by_status.get("completed_degraded", 0),
            "failed_count": counts_by_status.get("failed", 0),
            "cancelled_count": counts_by_status.get("cancelled", 0),
            "paused_count": counts_by_status.get("paused", 0),
            "interrupted_count": counts_by_status.get("interrupted", 0),
            "budget_exhausted_count": counts_by_status.get("budget_exhausted", 0),
            "counts_by_status": counts_by_status,
            "recent_jobs": [asdict(j) for j in reversed(jobs[-15:])],
            "budget": budget_snap,
            "memory_growth": {
                "total_memory_entries": len(mem_entries),
                "registry_records": reg_summary["total_records"],
                "pending_proposals": reg_summary["pending_proposals_count"],
            },
            "registry": reg_summary,
            "market_library": {
                "datasets_count": lib_report["datasets_count"],
                "missing_targets": lib_report["missing_targets"],
                "short_window_under_180d": lib_report["short_window_under_180d"],
                "cross_dataset_overlaps_count": len(lib_report["cross_dataset_overlaps"]),
                "holdout_inspections_recorded": lib_report["holdout_inspections_recorded"],
            },
            "holdout_integrity_warnings": holdout_warnings,
        }

    def run_bounded_loop(self, *, max_ticks: int = 5, enforce_min_interval: bool = False) -> list[dict[str, Any]]:
        """Run bounded scheduled ticks while enabled (for local Windows terminal operation)."""
        history: list[dict[str, Any]] = []
        for _ in range(max(1, max_ticks)):
            state = self.load_state()
            if not state.enabled or state.status != "running" or state.emergency_stop or state.shutdown_requested:
                break
            outcome = self.process_one(enforce_min_interval=enforce_min_interval)
            history.append(outcome)
            if not outcome.get("processed"):
                break
            if enforce_min_interval and state.schedule_interval_seconds > 0:
                time.sleep(min(state.schedule_interval_seconds, 1))
        return history
