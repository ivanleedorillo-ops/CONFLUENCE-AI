"""Optional, disabled-by-default background research worker with persistent queue and crash recovery.

OPERATIONAL INVARIANTS:
  - Disabled by default (`enabled = False`); requires explicit user activation.
  - Bounded queue depth, per-session experiment limits, and daily request/token budgets.
  - Idempotent job keys prevent duplicate execution.
  - Crash recovery detects stale 'running' jobs after unexpected restarts.
  - Continues processing only while local PC and services are running (never claims offline operation).
  - Never automatically enables external NVIDIA API usage.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.roles import ResearchCoordinatorAgent
from engine.storage import ResearchStorage


@dataclass
class WorkerState:
    enabled: bool = False
    status: str = "stopped"  # stopped | running | paused
    max_experiments_per_session: int = 5
    max_requests_per_experiment: int = 6
    daily_request_budget: int = 50
    token_budget: int = 16000
    max_queue_depth: int = 20
    schedule_interval_seconds: int = 300
    allow_external_provider: bool = False
    session_completed_count: int = 0
    failed_job_count: int = 0
    recovered_job_count: int = 0
    current_job_id: str | None = None
    last_successful_cycle_utc: str | None = None
    next_scheduled_cycle_utc: str | None = None
    updated_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    operational_note: str = (
        "Optional local background worker (disabled by default). Runs only while the local PC and worker process are active."
    )


@dataclass
class QueuedResearchJob:
    job_id: str
    job_key: str
    dataset_path: str
    symbol: str
    timeframe: str
    strategy_override: str | None
    requested_provider: str
    model_override: str | None
    random_seed: int
    max_rounds: int
    status: str = "queued"  # queued | running | completed | failed | cancelled
    recovery_attempts: int = 0
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at_utc: str | None = None
    finished_at_utc: str | None = None
    error_message: str | None = None
    result_summary: dict[str, Any] | None = None


class BackgroundResearchWorker:
    """Persistent, crash-recoverable bounded research queue processor."""

    STATE_REL_PATH = Path("checkpoints/worker_state.json")
    QUEUE_REL_PATH = Path("checkpoints/worker_queue.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()

    def load_state(self) -> WorkerState:
        path = self.storage.resolve_safe_path(self.STATE_REL_PATH)
        if not path.is_file():
            return WorkerState()
        raw = json.loads(path.read_text(encoding="utf-8"))
        valid_fields = {f for f in WorkerState.__dataclass_fields__}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        return WorkerState(**filtered)

    def save_state(self, state: WorkerState) -> WorkerState:
        state.updated_at_utc = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.STATE_REL_PATH, asdict(state), overwrite=True)
        return state

    def load_queue(self) -> list[QueuedResearchJob]:
        path = self.storage.resolve_safe_path(self.QUEUE_REL_PATH)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [QueuedResearchJob(**item) for item in raw]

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
    ) -> str:
        raw = f"{dataset_path}|{symbol.upper()}|{timeframe.upper()}|{strategy_override or 'auto'}|{requested_provider}|{model_override or 'default'}|{random_seed}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def control(
        self,
        action: str,
        *,
        max_experiments_per_session: int | None = None,
        max_requests_per_experiment: int | None = None,
        daily_request_budget: int | None = None,
        token_budget: int | None = None,
        schedule_interval_seconds: int | None = None,
    ) -> WorkerState:
        state = self.load_state()
        if max_experiments_per_session is not None:
            state.max_experiments_per_session = max(1, min(int(max_experiments_per_session), 50))
        if max_requests_per_experiment is not None:
            state.max_requests_per_experiment = max(1, min(int(max_requests_per_experiment), 20))
        if daily_request_budget is not None:
            state.daily_request_budget = max(1, min(int(daily_request_budget), 1000))
        if token_budget is not None:
            state.token_budget = max(500, min(int(token_budget), 200000))
        if schedule_interval_seconds is not None:
            state.schedule_interval_seconds = max(30, min(int(schedule_interval_seconds), 86400))

        act = action.strip().lower()
        if act == "enable":
            state.enabled = True
            state.status = "running"
            state.session_completed_count = 0
            state.next_scheduled_cycle_utc = datetime.now(timezone.utc).isoformat()
        elif act == "pause":
            state.status = "paused"
        elif act == "stop":
            state.enabled = False
            state.status = "stopped"
            state.current_job_id = None
            state.next_scheduled_cycle_utc = None
        else:
            raise ValueError(f"Unsupported worker control action [{act}]. Use enable, pause, or stop.")

        return self.save_state(state)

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
    ) -> QueuedResearchJob:
        safe_ds = self.storage.resolve_safe_path(dataset_path)
        if not safe_ds.is_file():
            raise FileNotFoundError(f"Dataset file does not exist: {safe_ds}")

        state = self.load_state()
        jobs = self.load_queue()

        active_depth = sum(1 for j in jobs if j.status in ("queued", "running"))
        if active_depth >= state.max_queue_depth:
            raise OverflowError(
                f"Background research queue is full ({active_depth}/{state.max_queue_depth})."
            )

        job_key = self.build_job_key(
            str(safe_ds), symbol, timeframe, strategy_override, requested_provider, model_override, random_seed
        )
        for existing in jobs:
            if existing.job_key == job_key and existing.status in ("queued", "running"):
                raise ValueError(f"Duplicate job already queued or running (job_id={existing.job_id}).")

        job = QueuedResearchJob(
            job_id=f"job-{uuid.uuid4().hex[:10]}",
            job_key=job_key,
            dataset_path=str(safe_ds),
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            strategy_override=strategy_override,
            requested_provider=requested_provider,
            model_override=model_override,
            random_seed=random_seed,
            max_rounds=max(1, min(int(max_rounds), 3)),
        )
        jobs.append(job)
        self.save_queue(jobs)
        return job

    def cancel_job(self, job_id: str) -> QueuedResearchJob:
        jobs = self.load_queue()
        for job in jobs:
            if job.job_id == job_id:
                if job.status in ("completed", "failed", "cancelled"):
                    raise ValueError(f"Cannot cancel job [{job_id}] in terminal status [{job.status}].")
                job.status = "cancelled"
                job.finished_at_utc = datetime.now(timezone.utc).isoformat()
                job.error_message = "Cancelled by user."
                self.save_queue(jobs)
                return job
        raise KeyError(f"Job [{job_id}] not found.")

    def recover_stale_jobs(self, *, stale_after_seconds: int = 600) -> int:
        """Recover interrupted 'running' jobs left behind after an abrupt restart or crash."""
        jobs = self.load_queue()
        state = self.load_state()
        now = datetime.now(timezone.utc)
        recovered = 0

        for job in jobs:
            if job.status != "running":
                continue
            started = (
                datetime.fromisoformat(job.started_at_utc.replace("Z", "+00:00"))
                if job.started_at_utc
                else now
            )
            age_s = (now - started).total_seconds()
            if age_s >= stale_after_seconds:
                if job.recovery_attempts < 1:
                    job.status = "queued"
                    job.recovery_attempts += 1
                    job.started_at_utc = None
                    job.error_message = "Requeued automatically after stale lock crash recovery."
                else:
                    job.status = "failed"
                    job.finished_at_utc = now.isoformat()
                    job.error_message = "Marked failed after exhausting crash-recovery retry."
                    state.failed_job_count += 1
                recovered += 1

        if recovered > 0:
            state.recovered_job_count += recovered
            state.current_job_id = None
            self.save_queue(jobs)
            self.save_state(state)

        return recovered

    def status_snapshot(self) -> dict[str, Any]:
        state = self.load_state()
        jobs = self.load_queue()
        return {
            "state": asdict(state),
            "queue_depth": sum(1 for j in jobs if j.status == "queued"),
            "running_count": sum(1 for j in jobs if j.status == "running"),
            "completed_count": sum(1 for j in jobs if j.status == "completed"),
            "failed_count": sum(1 for j in jobs if j.status == "failed"),
            "recent_jobs": [asdict(j) for j in reversed(jobs[-15:])],
        }

    def process_one(self, *, nim_provider: NvidiaNimProvider | None = None) -> dict[str, Any]:
        """Process at most one queued job if worker is explicitly enabled and within session limits."""
        recovered = self.recover_stale_jobs()
        state = self.load_state()

        if not state.enabled or state.status != "running":
            return {
                "processed": False,
                "reason": f"Worker is not active (enabled={state.enabled}, status={state.status}).",
                "recovered_jobs": recovered,
            }

        if state.session_completed_count >= state.max_experiments_per_session:
            state.status = "paused"
            self.save_state(state)
            return {
                "processed": False,
                "reason": f"Session experiment limit reached ({state.session_completed_count}/{state.max_experiments_per_session}); worker paused.",
                "recovered_jobs": recovered,
            }

        jobs = self.load_queue()
        target = next((j for j in jobs if j.status == "queued"), None)
        if target is None:
            return {"processed": False, "reason": "Queue is empty.", "recovered_jobs": recovered}

        # Never permit background worker to silently send external requests unless explicitly enabled
        effective_provider = target.requested_provider
        if effective_provider == "nvidia_nim" and not state.allow_external_provider:
            target.status = "failed"
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.error_message = (
                "Blocked unauthorized external NVIDIA request in background worker (allow_external_provider=false)."
            )
            state.failed_job_count += 1
            self.save_queue(jobs)
            self.save_state(state)
            return {
                "processed": True,
                "job_id": target.job_id,
                "status": "failed",
                "error": target.error_message,
                "recovered_jobs": recovered,
            }

        target.status = "running"
        target.started_at_utc = datetime.now(timezone.utc).isoformat()
        state.current_job_id = target.job_id
        self.save_queue(jobs)
        self.save_state(state)

        try:
            df = self.storage.read_parquet(target.dataset_path)
            memory = ResearchMemoryStore(self.storage)
            provider = nim_provider or NvidiaNimProvider(
                config=NvidiaNimConfig.from_env(
                    allow_external_transmission=state.allow_external_provider,
                    model_override=target.model_override,
                    max_requests_per_cycle=state.max_requests_per_experiment,
                    token_budget_per_cycle=state.token_budget,
                ),
                storage=self.storage,
            )
            coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)
            output = coordinator.run_cycle(
                df,
                symbol=target.symbol,
                timeframe=target.timeframe,
                dataset_ref=target.dataset_path,
                experiment_id=target.job_id,
                seed=target.random_seed,
                requested_provider=effective_provider,  # type: ignore[arg-type]
                model_override=target.model_override,
                strategy_override=target.strategy_override,
                max_rounds=target.max_rounds,
                storage=self.storage,
                save_artifacts=True,
            )

            target.status = "completed"
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.result_summary = {
                "cycle_status": output.get("cycle_status", "completed"),
                "degraded": bool(output.get("degraded", False)),
                "degraded_reason": output.get("degraded_reason"),
                "agent_execution_summary": output.get("agent_execution_summary"),
                "net_profit": output["backtest_summary"]["metrics"]["net_profit"],
                "max_drawdown_pct": output["backtest_summary"]["metrics"]["max_drawdown_pct"],
                "trade_count": output["backtest_summary"]["metrics"]["trade_count"],
                "api_usage": output["api_usage"],
            }
            state.session_completed_count += 1
            state.last_successful_cycle_utc = target.finished_at_utc
            state.current_job_id = None
            self.save_queue(jobs)
            self.save_state(state)

            return {
                "processed": True,
                "job_id": target.job_id,
                "status": "completed",
                "result_summary": target.result_summary,
                "recovered_jobs": recovered,
            }
        except Exception as exc:  # noqa: BLE001
            target.status = "failed"
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.error_message = str(exc)[:400]
            state.failed_job_count += 1
            state.current_job_id = None
            self.save_queue(jobs)
            self.save_state(state)
            return {
                "processed": True,
                "job_id": target.job_id,
                "status": "failed",
                "error": target.error_message,
                "recovered_jobs": recovered,
            }

    def run_bounded_loop(self, *, max_ticks: int = 5) -> list[dict[str, Any]]:
        """Run bounded scheduled ticks while enabled (for local Windows terminal operation)."""
        history: list[dict[str, Any]] = []
        for _ in range(max(1, max_ticks)):
            state = self.load_state()
            if not state.enabled or state.status != "running":
                break
            outcome = self.process_one()
            history.append(outcome)
            if not outcome.get("processed"):
                break
            time.sleep(min(state.schedule_interval_seconds, 1))
        return history
