"""V1.4.1 Hardened, Crash-Recoverable, Single-Job-Authorized Background Research Worker.

LOCK ACQUISITION HIERARCHY (strict deadlock-free order):
  Level 1: checkpoints/worker.lock         (WorkerLockManager — active-process-safe single-worker lock)
  Level 2: checkpoints/.shared_budget.lock (SharedBudgetLedger — global concurrency & crash-safe accounting)
  Level 3: checkpoints/.external_grant.lock(ExternalGrantStore — single-job scoped external authorization)

NON-NEGOTIABLE SAFETY INVARIANTS:
  - Disabled by default (`enabled = False`); global `allow_external_provider` is permanently `False`.
  - External NVIDIA background execution requires a persistent, non-transferable, non-reusable
    `SingleJobExternalGrant` bound to exact `job_id`, immutable `config_fingerprint`, model, dataset SHA-256,
    and bounded request/token/time caps — validated at ALL 6 enforcement checkpoints and auto-revoked on exit.
  - Worker locks verify OS process identity (including Win32 GetProcessTimes PID-reuse defense) and fail CLOSED
    when identity cannot be verified. An independent `LockHeartbeatThread` refreshes heartbeats during slow HTTP calls.
  - Global concurrency (`max_concurrent_experiments = 1`) is enforced atomically across manual Lab & background jobs.
  - Interrupted external requests are NEVER assumed 0 tokens and NEVER automatically retried.
  - Broker order execution is permanently prohibited (`broker_orders_prohibited = True`).
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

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
    SingleJobExternalGrant,
    compute_job_config_fingerprint,
)
from agents.memory import ResearchMemoryStore
from agents.process_lock import (
    LockHeartbeatThread,
    LockOwnershipError,
    WorkerLockManager,
    get_process_creation_time,
)
from agents.providers.nvidia_nim import (
    DEFAULT_EXPERIMENT_DEADLINE_SECONDS,
    DEFAULT_MAX_COMPLETION_TOKENS,
    DEFAULT_NVIDIA_MODEL,
    VALID_REASONING_MODES,
    NvidiaNimConfig,
    NvidiaNimProvider,
    default_research_timeout_seconds,
)
from agents.research_registry import ResearchRegistryStore, build_experiment_fingerprint
from agents.roles import (
    ExperimentCancelledError,
    ResearchCoordinatorAgent,
    validate_pinned_strategy_params,
)
from backtesting.models import CostModel, RiskConfig
from backtesting.strategies.baselines import STRATEGY_REGISTRY, create_strategy
from engine.config import get_instrument_spec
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
    # Unrestricted global external background authorization is permanently disabled in V1.4.1;
    # external background execution requires an explicit SingleJobExternalGrant.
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
        "Bounded local background research worker (disabled by default; external NVIDIA requires explicit "
        "single-job scoped grant). Runs only while local PC and services are active. Broker execution is permanently prohibited."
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
    experiment_name: str = ""
    pinned_params: dict[str, Any] | None = None
    initial_equity: float = 10000.0
    fixed_lots: float = 0.10
    max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS
    reasoning_mode: str = "auto"
    timeout_seconds: float = 120.0
    deadline_seconds: float = DEFAULT_EXPERIMENT_DEADLINE_SECONDS
    max_requests: int = 5
    token_budget: int = 12000
    evaluation_mode: str = "research_60_20_20"
    unlock_final_holdout: bool = False
    cost_model_config: dict[str, Any] = field(default_factory=dict)
    risk_config: dict[str, Any] = field(default_factory=dict)
    config_fingerprint: str = ""
    grant_id: str | None = None
    dataset_id: str | None = None
    dataset_sha256: str | None = None
    reconsideration_reason: str | None = None
    status: str = "queued"
    current_stage: str | None = None
    current_agent: str | None = None
    completed_agents: list[str] = field(default_factory=list)
    stage_transitions: list[dict[str, Any]] = field(default_factory=list)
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


def _job_config_dict(job: QueuedResearchJob, *, dataset_sha256: str | None = None) -> dict[str, Any]:
    return {
        "experiment_name": job.experiment_name,
        "dataset_id": job.dataset_id,
        "dataset_sha256": dataset_sha256 if dataset_sha256 is not None else (job.dataset_sha256 or ""),
        "symbol": job.symbol,
        "timeframe": job.timeframe,
        "provider": job.requested_provider,
        "model": job.model_override or (DEFAULT_NVIDIA_MODEL if job.requested_provider == "nvidia_nim" else ""),
        "strategy_override": job.strategy_override,
        "pinned_params": job.pinned_params,
        "initial_equity": job.initial_equity,
        "fixed_lots": job.fixed_lots,
        "random_seed": job.random_seed,
        "max_rounds": job.max_rounds,
        "max_completion_tokens": job.max_completion_tokens,
        "reasoning_mode": job.reasoning_mode,
        "timeout_seconds": job.timeout_seconds,
        "deadline_seconds": job.deadline_seconds,
        "max_requests": job.max_requests,
        "token_budget": job.token_budget,
        "evaluation_mode": job.evaluation_mode,
        "unlock_final_holdout": job.unlock_final_holdout,
        "cost_model_config": job.cost_model_config,
        "risk_config": job.risk_config,
    }


def validate_job_configuration(
    *,
    symbol: str,
    timeframe: str,
    strategy_override: str | None,
    pinned_params: dict[str, Any] | None,
    requested_provider: str,
    model_override: str | None,
    initial_equity: float,
    fixed_lots: float,
    random_seed: int,
    max_rounds: int,
    max_completion_tokens: int,
    reasoning_mode: str,
    timeout_seconds: float,
    deadline_seconds: float,
    max_requests: int,
    token_budget: int,
    evaluation_mode: str,
    cost_model_config: dict[str, Any] | None = None,
    risk_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate every background-job configuration parameter strictly before enqueue AND before execution."""
    spec = get_instrument_spec(symbol)
    if not str(timeframe or "").strip():
        raise ValueError("timeframe is required.")
    if requested_provider not in ("local_deterministic", "nvidia_nim"):
        raise ValueError(f"Unsupported requested_provider [{requested_provider}].")
    if evaluation_mode not in ("regression_70_30", "research_60_20_20"):
        raise ValueError(f"Unsupported evaluation_mode [{evaluation_mode}].")
    if reasoning_mode not in VALID_REASONING_MODES:
        raise ValueError(f"Unsupported reasoning_mode [{reasoning_mode}]; allowed: {', '.join(VALID_REASONING_MODES)}.")

    if strategy_override is not None and strategy_override not in STRATEGY_REGISTRY:
        raise ValueError(f"Unsupported strategy_override [{strategy_override}].")

    validated_pinned: dict[str, Any] | None = None
    if pinned_params is not None:
        if not strategy_override:
            raise ValueError("pinned_params requires an explicit approved strategy_override.")
        validated_pinned = validate_pinned_strategy_params(strategy_override, pinned_params)

    if float(initial_equity) <= 0:
        raise ValueError("initial_equity must be > 0.")
    if float(fixed_lots) <= 0 or float(fixed_lots) > 10.0:
        raise ValueError("fixed_lots must be in (0, 10].")
    if int(random_seed) < 0:
        raise ValueError("random_seed must be >= 0.")
    if not (1 <= int(max_rounds) <= 3):
        raise ValueError("max_rounds must be between 1 and 3.")
    if not (256 <= int(max_completion_tokens) <= 4096):
        raise ValueError("max_completion_tokens must be between 256 and 4096.")
    if not (1 <= int(max_requests) <= 20):
        raise ValueError("max_requests must be between 1 and 20.")
    if not (500 <= int(token_budget) <= 100000):
        raise ValueError("token_budget must be between 500 and 100000.")

    resolved_model = (model_override or (DEFAULT_NVIDIA_MODEL if requested_provider == "nvidia_nim" else "")).strip()
    if requested_provider == "nvidia_nim":
        if not resolved_model or "/" not in resolved_model:
            raise ValueError(f"Invalid NVIDIA model identifier [{resolved_model}].")
        min_timeout = default_research_timeout_seconds(resolved_model)
        if float(timeout_seconds) < 10.0 or float(timeout_seconds) > 300.0:
            raise ValueError("timeout_seconds must be in [10, 300].")
        if resolved_model.lower().startswith("qwen/") and float(timeout_seconds) < min_timeout:
            raise ValueError(f"Qwen research model [{resolved_model}] requires timeout_seconds >= {min_timeout:.0f}s.")
        if float(deadline_seconds) < float(timeout_seconds) + 30.0 or float(deadline_seconds) > 900.0:
            raise ValueError(
                f"deadline_seconds ({deadline_seconds}s) must exceed timeout_seconds ({timeout_seconds}s) + 30s and be <= 900s."
            )
    else:
        if float(timeout_seconds) < 5.0 or float(timeout_seconds) > 300.0:
            raise ValueError("timeout_seconds must be in [5, 300].")
        if float(deadline_seconds) < 30.0 or float(deadline_seconds) > 900.0:
            raise ValueError("deadline_seconds must be in [30, 900].")

    cm_in = dict(cost_model_config or {})
    CostModel(
        spread_mode=str(cm_in.get("spread_mode", "bar_spread")),  # type: ignore[arg-type]
        fixed_spread_points=(
            float(cm_in["fixed_spread_points"]) if cm_in.get("fixed_spread_points") is not None else None
        ),
        slippage_points=float(cm_in.get("slippage_points", spec.default_slippage_points)),
        commission_per_lot_round_turn=float(
            cm_in.get("commission_per_lot_round_turn", spec.commission_per_lot_round_turn)
        ),
        spread_multiplier=float(cm_in.get("spread_multiplier", 1.0)),
        slippage_multiplier=float(cm_in.get("slippage_multiplier", 1.0)),
    ).validate()

    rc_in = dict(risk_config or {})
    RiskConfig(
        initial_equity=float(rc_in.get("initial_equity", initial_equity)),
        sizing_mode=str(rc_in.get("sizing_mode", "fixed_lots")),  # type: ignore[arg-type]
        fixed_lots=float(rc_in.get("fixed_lots", fixed_lots)),
        max_risk_per_trade_pct=float(rc_in.get("max_risk_per_trade_pct", 1.0)),
        stop_loss_atr_mult=(
            float(rc_in["stop_loss_atr_mult"]) if rc_in.get("stop_loss_atr_mult") is not None else None
        ),
        take_profit_atr_mult=(
            float(rc_in["take_profit_atr_mult"]) if rc_in.get("take_profit_atr_mult") is not None else None
        ),
        max_drawdown_halt_pct=(
            float(rc_in["max_drawdown_halt_pct"])
            if "max_drawdown_halt_pct" in rc_in and rc_in["max_drawdown_halt_pct"] is not None
            else (None if "max_drawdown_halt_pct" in rc_in else 30.0)
        ),
        max_position_lots=float(rc_in.get("max_position_lots", 1.0)),
    ).validate()

    return {
        "validated_pinned_params": validated_pinned,
        "resolved_model": resolved_model or None,
    }


class BackgroundResearchWorker:
    """Persistent, active-process-locked, single-job-authorized bounded research queue processor."""

    STATE_REL_PATH = Path("checkpoints/worker_state.json")
    QUEUE_REL_PATH = Path("checkpoints/worker_queue.json")
    LOCK_REL_PATH = WorkerLockManager.LOCK_REL_PATH

    def __init__(
        self,
        storage: ResearchStorage,
        *,
        probe_fn: Callable[[int], tuple[bool | None, int | None]] = get_process_creation_time,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.lock_manager = WorkerLockManager(storage, probe_fn=probe_fn)
        self.budget_ledger = SharedBudgetLedger(storage, probe_fn=probe_fn)
        self.grant_store = ExternalGrantStore(storage)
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
        # Hard V1.4.1 safety invariants that cannot be weakened via JSON editing
        state.allow_external_provider = False
        state.broker_orders_prohibited = True
        state.automatic_external_retries = 0
        state.max_concurrent_experiments = 1
        return state

    def save_state(self, state: WorkerState) -> WorkerState:
        state.allow_external_provider = False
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
            job = QueuedResearchJob(**filtered)
            if not job.config_fingerprint:
                job.config_fingerprint = compute_job_config_fingerprint(_job_config_dict(job))
            jobs.append(job)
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
        pinned_params: dict[str, Any] | None = None,
    ) -> str:
        params_part = json.dumps(pinned_params, sort_keys=True, separators=(",", ":")) if pinned_params else ""
        raw = (
            f"{dataset_path}|{symbol.upper()}|{timeframe.upper()}|{strategy_override or 'auto'}|"
            f"{params_part}|{requested_provider}|{model_override or 'default'}|{random_seed}|{evaluation_mode}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    # ------------------------------------------------------------------
    # Active-Process-Safe Single-Worker Lock & Heartbeat
    # ------------------------------------------------------------------

    def inspect_lock(self) -> dict[str, Any]:
        state = self.load_state()
        info = self.lock_manager.inspect(stale_after_seconds=float(state.stale_lock_seconds))
        # Preserve legacy `stale` key alongside explicit `stale_heartbeat` & `reclaimable`
        return {
            **info,
            "stale": bool(info["stale_heartbeat"]),
        }

    def acquire_worker_lock(
        self,
        *,
        job_id: str | None = None,
        owner_id: str | None = None,
        stale_after_seconds: int | None = None,
    ) -> dict[str, Any]:
        state = self.load_state()
        stale_thresh = float(stale_after_seconds if stale_after_seconds is not None else state.stale_lock_seconds)
        rec = self.lock_manager.acquire(
            worker_id=state.worker_id,
            job_id=job_id,
            owner_id=owner_id,
            stale_after_seconds=stale_thresh,
        )
        return asdict(rec)

    def update_heartbeat(
        self,
        *,
        owner_id: str | None = None,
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

        if owner_id is not None:
            self.lock_manager.refresh_heartbeat(owner_id, job_id=job_id)
        return now_iso

    def release_worker_lock(self, owner_id: str | None = None) -> bool:
        if owner_id is None:
            reclaimed, _ = self.lock_manager.try_reclaim_dead_lock()
            return reclaimed
        return self.lock_manager.release(owner_id)

    # ------------------------------------------------------------------
    # Single-Job External Grant Issuance (Explicitly Scoped Only)
    # ------------------------------------------------------------------

    def issue_single_job_external_grant(
        self,
        job_id: str,
        *,
        ttl_seconds: int = 900,
    ) -> SingleJobExternalGrant:
        """Issue one non-transferable, non-reusable external grant bound strictly to one queued job's exact config."""
        jobs = self.load_queue()
        job = next((j for j in jobs if j.job_id == job_id), None)
        if job is None:
            raise KeyError(f"Queued job [{job_id}] not found.")
        if job.status != "queued":
            raise ValueError(f"Can only issue external grant for queued job (current status={job.status}).")
        if job.requested_provider != "nvidia_nim":
            raise ValueError(f"Job [{job_id}] is local_deterministic; external NVIDIA grant is not applicable.")

        safe_ds = self.storage.resolve_safe_path(job.dataset_path)
        actual_sha = self.storage.compute_sha256(safe_ds)
        if job.dataset_sha256 and job.dataset_sha256 != actual_sha:
            raise ExternalGrantError(
                f"Dataset checksum changed since enqueue ({job.dataset_sha256[:12]} != {actual_sha[:12]})."
            )

        val_info = validate_job_configuration(
            symbol=job.symbol,
            timeframe=job.timeframe,
            strategy_override=job.strategy_override,
            pinned_params=job.pinned_params,
            requested_provider=job.requested_provider,
            model_override=job.model_override,
            initial_equity=job.initial_equity,
            fixed_lots=job.fixed_lots,
            random_seed=job.random_seed,
            max_rounds=job.max_rounds,
            max_completion_tokens=job.max_completion_tokens,
            reasoning_mode=job.reasoning_mode,
            timeout_seconds=job.timeout_seconds,
            deadline_seconds=job.deadline_seconds,
            max_requests=job.max_requests,
            token_budget=job.token_budget,
            evaluation_mode=job.evaluation_mode,
            cost_model_config=job.cost_model_config,
            risk_config=job.risk_config,
        )
        recomputed_fp = compute_job_config_fingerprint(_job_config_dict(job, dataset_sha256=actual_sha))
        if job.config_fingerprint and job.config_fingerprint != recomputed_fp:
            raise ExternalGrantError("Job configuration fingerprint mismatch before grant issuance.")
        job.config_fingerprint = recomputed_fp

        grant = self.grant_store.issue_grant(
            job_id=job.job_id,
            config_fingerprint=recomputed_fp,
            provider="nvidia_nim",
            model=str(val_info["resolved_model"]),
            dataset_id=job.dataset_id,
            dataset_sha256=actual_sha,
            strategy=job.strategy_override,
            params=dict(job.pinned_params or {}),
            max_requests=job.max_requests,
            max_tokens=job.token_budget,
            ttl_seconds=ttl_seconds,
        )
        job.grant_id = grant.grant_id
        self.save_queue(jobs)
        return grant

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

        # Mirror shared policy updates atomically into SharedBudgetLedger (Level 2)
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
            ledger_snap = self.budget_ledger.snapshot()
            if ledger_snap.get("corrupted"):
                raise CorruptedBudgetLedgerError(str(ledger_snap.get("error")))
            if state.emergency_stop or ledger_snap["emergency_stop"]:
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
            ledger_snap = self.budget_ledger.snapshot()
            if ledger_snap.get("corrupted"):
                raise CorruptedBudgetLedgerError(str(ledger_snap.get("error")))
            if state.emergency_stop or ledger_snap["emergency_stop"]:
                raise EmergencyStopActiveError("Cannot resume worker while Emergency Stop is active.")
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
            self.grant_store.revoke_all_active(reason="worker_stopped_by_operator")
            self.lock_manager.try_reclaim_dead_lock()
        elif act == "emergency_stop":
            stop_reason = reason or "Emergency stop activated by operator."
            # Level 2 -> Level 3 order: preserve confirmed/unresolved spend, revoke ALL active grants immediately!
            self.budget_ledger.trigger_emergency_stop(stop_reason)
            self.grant_store.revoke_all_active(reason=f"emergency_stop: {stop_reason}")
            state.enabled = False
            state.status = "emergency_stopped"
            state.emergency_stop = True
            state.emergency_stop_reason = stop_reason
            state.shutdown_requested = True
            state.next_scheduled_cycle_utc = None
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
                    j.partial_evidence = {
                        **(j.partial_evidence or {}),
                        "interrupted_by": "emergency_stop",
                        "interrupted_at_utc": now_iso,
                        "last_stage": j.current_stage,
                        "last_agent": j.current_agent,
                        "completed_agents": list(j.completed_agents),
                    }
                    j.error_message = f"Interrupted by emergency stop: {stop_reason}"
                    changed = True
            if changed:
                self.save_queue(jobs)
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            self.lock_manager.try_reclaim_dead_lock()
        elif act == "clear_emergency_stop":
            # NEVER reactivates revoked grants, NEVER resets daily usage, NEVER erases unresolved spend,
            # and NEVER automatically resumes interrupted external NVIDIA jobs!
            self.budget_ledger.clear_emergency_stop()
            state.emergency_stop = False
            state.emergency_stop_reason = None
            state.shutdown_requested = False
            state.enabled = False
            state.status = "stopped"
        else:
            raise ValueError(
                f"Unsupported worker control action [{act}]. "
                "Use enable, pause, resume, stop, shutdown, emergency_stop, or clear_emergency_stop."
            )

        return self.save_state(state)

    # ------------------------------------------------------------------
    # Queueing, Configuration Parity Validation, Duplicate Prevention & Cancellation
    # ------------------------------------------------------------------

    def enqueue(
        self,
        *,
        dataset_path: str,
        symbol: str,
        timeframe: str,
        experiment_name: str = "",
        strategy_override: str | None = None,
        pinned_params: dict[str, Any] | None = None,
        requested_provider: str = "local_deterministic",
        model_override: str | None = None,
        initial_equity: float = 10000.0,
        fixed_lots: float = 0.10,
        random_seed: int = 42,
        max_rounds: int = 1,
        max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS,
        reasoning_mode: str = "auto",
        timeout_seconds: float | None = None,
        deadline_seconds: float | None = None,
        max_requests: int | None = None,
        token_budget: int | None = None,
        evaluation_mode: str = "research_60_20_20",
        unlock_final_holdout: bool = False,
        cost_model_config: dict[str, Any] | None = None,
        risk_config: dict[str, Any] | None = None,
        dataset_id: str | None = None,
        dataset_sha256: str | None = None,
        reconsideration_reason: str | None = None,
    ) -> QueuedResearchJob:
        safe_ds = self.storage.resolve_safe_path(dataset_path)
        if not safe_ds.is_file():
            raise FileNotFoundError(f"Dataset file does not exist: {safe_ds}")

        state = self.load_state()
        ledger_snap = self.budget_ledger.snapshot()
        if ledger_snap.get("corrupted"):
            raise CorruptedBudgetLedgerError(str(ledger_snap.get("error")))
        if state.emergency_stop or ledger_snap["emergency_stop"]:
            raise EmergencyStopActiveError("Cannot enqueue jobs while Emergency Stop is active.")

        resolved_model = (
            model_override.strip()
            if isinstance(model_override, str) and model_override.strip()
            else (DEFAULT_NVIDIA_MODEL if requested_provider == "nvidia_nim" else None)
        )
        eff_timeout = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else (default_research_timeout_seconds(resolved_model) if requested_provider == "nvidia_nim" else 30.0)
        )
        eff_deadline = (
            float(deadline_seconds)
            if deadline_seconds is not None
            else float(state.max_job_duration_seconds)
        )
        eff_max_reqs = int(max_requests if max_requests is not None else state.max_requests_per_experiment)
        eff_tok_budget = int(token_budget if token_budget is not None else state.token_budget)

        val_info = validate_job_configuration(
            symbol=symbol,
            timeframe=timeframe,
            strategy_override=strategy_override,
            pinned_params=pinned_params,
            requested_provider=requested_provider,
            model_override=resolved_model,
            initial_equity=initial_equity,
            fixed_lots=fixed_lots,
            random_seed=random_seed,
            max_rounds=max_rounds,
            max_completion_tokens=max_completion_tokens,
            reasoning_mode=reasoning_mode,
            timeout_seconds=eff_timeout,
            deadline_seconds=eff_deadline,
            max_requests=eff_max_reqs,
            token_budget=eff_tok_budget,
            evaluation_mode=evaluation_mode,
            cost_model_config=cost_model_config,
            risk_config=risk_config,
        )
        validated_pinned = val_info["validated_pinned_params"]

        jobs = self.load_queue()
        active_depth = sum(1 for j in jobs if j.status in ACTIVE_JOB_STATUSES)
        if active_depth >= state.max_queue_depth:
            raise OverflowError(f"Background research queue is full ({active_depth}/{state.max_queue_depth}).")

        computed_sha = self.storage.compute_sha256(safe_ds)
        if dataset_sha256 and dataset_sha256.strip() != computed_sha:
            raise ValueError(
                f"Provided dataset_sha256 ({dataset_sha256[:12]}) does not match file checksum ({computed_sha[:12]})."
            )
        resolved_sha = computed_sha

        job_key = self.build_job_key(
            str(safe_ds),
            symbol,
            timeframe,
            strategy_override,
            requested_provider,
            resolved_model,
            random_seed,
            evaluation_mode,
            validated_pinned,
        )
        for existing in jobs:
            if existing.job_key == job_key and existing.status in ACTIVE_JOB_STATUSES:
                raise ValueError(f"Duplicate job already queued or running (job_id={existing.job_id}).")

        if validated_pinned is not None:
            resolved_params = dict(validated_pinned)
        elif strategy_override and strategy_override in STRATEGY_REGISTRY:
            resolved_params = dict(create_strategy(strategy_override, {}).params)
        else:
            resolved_params = {}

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

        resolved_name = (
            experiment_name.strip()
            if experiment_name and experiment_name.strip()
            else f"{symbol.upper()} {timeframe.upper()} {strategy_override or 'auto'} ({evaluation_mode})"
        )
        job = QueuedResearchJob(
            job_id=f"job-{uuid.uuid4().hex[:10]}",
            job_key=job_key,
            experiment_fingerprint=fingerprint,
            experiment_name=resolved_name,
            dataset_path=str(safe_ds),
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            strategy_override=strategy_override,
            pinned_params=validated_pinned,
            requested_provider=requested_provider,
            model_override=resolved_model,
            initial_equity=float(initial_equity),
            fixed_lots=float(fixed_lots),
            random_seed=int(random_seed),
            max_rounds=max(1, min(int(max_rounds), 3)),
            max_completion_tokens=int(max_completion_tokens),
            reasoning_mode=reasoning_mode,
            timeout_seconds=eff_timeout,
            deadline_seconds=eff_deadline,
            max_requests=eff_max_reqs,
            token_budget=eff_tok_budget,
            evaluation_mode=evaluation_mode,
            unlock_final_holdout=bool(unlock_final_holdout),
            cost_model_config=dict(cost_model_config or {}),
            risk_config=dict(risk_config or {}),
            dataset_id=dataset_id,
            dataset_sha256=resolved_sha,
            reconsideration_reason=reconsideration_reason,
            retry_eligible=(requested_provider != "nvidia_nim"),
        )
        job.config_fingerprint = compute_job_config_fingerprint(_job_config_dict(job, dataset_sha256=resolved_sha))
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
                self.grant_store.revoke_grants_for_job(job_id, reason="job_cancelled_by_operator")
                self.save_queue(jobs)
                return job
        raise KeyError(f"Job [{job_id}] not found.")

    # ------------------------------------------------------------------
    # Active-Process-Safe Crash Recovery & Dead-Lock Reclamation
    # ------------------------------------------------------------------

    def recover_stale_jobs_detailed(self, *, stale_after_seconds: int | None = None) -> dict[str, Any]:
        """Verify process identity before reclaiming locks and safely recover dead jobs without stealing live locks.

        SAFETY INVARIANTS:
          - NEVER reclaims a lock owned by a verified-alive or unverifiable OS process (even if heartbeat is old).
          - NEVER marks a job belonging to an active/unverifiable lock owner as interrupted.
          - External NVIDIA interrupted jobs are NEVER automatically retried AND any bound grant is permanently revoked.
          - Local deterministic interrupted jobs transition interrupted -> queued (up to max_local_retries).
        """
        jobs = self.load_queue()
        state = self.load_state()
        stale_s = int(stale_after_seconds if stale_after_seconds is not None else state.stale_lock_seconds)
        now = datetime.now(timezone.utc)

        reclaimed_lock, lock_info = self.lock_manager.try_reclaim_dead_lock(stale_after_seconds=float(stale_s))
        live_locked_job_id: str | None = None
        if lock_info["locked"] and not reclaimed_lock:
            # Active or unverifiable process owns the lock -> DO NOT touch its active job!
            live_locked_job_id = (lock_info.get("details") or {}).get("job_id")

        # Also run orphaned-process reconciliation in SharedBudgetLedger (moves crashed in-flight calls -> unresolved!)
        try:
            self.budget_ledger.snapshot()
        except Exception:  # noqa: BLE001
            pass

        recovered_to_queue = 0
        marked_interrupted_no_retry = 0
        exhausted_failed = 0
        revoked_grants = 0

        for job in jobs:
            if live_locked_job_id is not None and job.job_id == live_locked_job_id:
                continue

            if job.status not in ("running", "validating", "recoverable"):
                # Checkpoint 6: ensure terminal/interrupted jobs never leave active grants dangling!
                if job.status in ("interrupted", "failed", "cancelled", "completed", "completed_degraded", "budget_exhausted"):
                    revoked_grants += self.grant_store.revoke_grants_for_job(
                        job.job_id, reason=f"recovery_cleanup_for_{job.status}_job"
                    )
                continue

            if job.status == "recoverable":
                if job.requested_provider == "nvidia_nim" or not job.retry_eligible:
                    job.status = "interrupted"
                    job.retry_eligible = False
                    job.finished_at_utc = now.isoformat()
                    job.error_message = (
                        "External NVIDIA job interrupted; automatic retry prohibited and grant permanently revoked."
                    )
                    revoked_grants += self.grant_store.revoke_grants_for_job(
                        job.job_id, reason="interrupted_external_job_recovery"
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
            # Reclaim immediately if we just proved the owner process died, OR if unlocked and heartbeat is stale
            if not reclaimed_lock and age_s < stale_s:
                continue

            job.partial_evidence = {
                "interrupted_at_utc": now.isoformat(),
                "last_stage": job.current_stage,
                "last_agent": job.current_agent,
                "completed_agents": list(job.completed_agents),
                "stale_age_seconds": round(age_s, 1),
                "dead_lock_reclaimed": reclaimed_lock,
            }

            if job.requested_provider == "nvidia_nim":
                job.status = "interrupted"
                job.retry_eligible = False
                job.finished_at_utc = now.isoformat()
                job.error_message = (
                    "Interrupted during external NVIDIA inference; automatic retry prohibited and grant permanently revoked."
                )
                revoked_grants += self.grant_store.revoke_grants_for_job(
                    job.job_id, reason="interrupted_external_job_recovery"
                )
                marked_interrupted_no_retry += 1
                state.interrupted_job_count += 1
            elif job.recovery_attempts < job.max_local_retries:
                job.status = "queued"
                job.recovery_attempts += 1
                job.started_at_utc = None
                job.current_stage = "recovered_pending_reclaim"
                job.current_agent = None
                job.error_message = (
                    f"Recovered from dead lock/interruption (attempt {job.recovery_attempts}/{job.max_local_retries}); requeued."
                )
                recovered_to_queue += 1
            else:
                job.status = "failed"
                job.retry_eligible = False
                job.finished_at_utc = now.isoformat()
                job.error_message = "Marked failed after exhausting local crash-recovery retry limit."
                exhausted_failed += 1
                state.failed_job_count += 1

        # Also revoke any active grant marked `ever_started=True` when no live lock is running!
        if live_locked_job_id is None:
            active_grant = self.grant_store.get_active_grant()
            if active_grant is not None and active_grant.ever_started:
                self.grant_store.revoke_grant(
                    active_grant.grant_id,
                    reason="crash_recovery_revoked_previously_started_grant",
                )
                revoked_grants += 1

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
            "lock_process_state": lock_info.get("process_state"),
            "recovered_to_queue": recovered_to_queue,
            "interrupted_no_retry": marked_interrupted_no_retry,
            "exhausted_failed": exhausted_failed,
            "revoked_grants": revoked_grants,
            "total_recovered": total_changed,
        }

    def recover_stale_jobs(self, *, stale_after_seconds: int | None = None) -> int:
        return int(self.recover_stale_jobs_detailed(stale_after_seconds=stale_after_seconds)["total_recovered"])

    # ------------------------------------------------------------------
    # Single-Job Claiming & Execution (All 6 Grant Checkpoints + Independent Heartbeat)
    # ------------------------------------------------------------------

    def process_one(
        self,
        *,
        nim_provider: NvidiaNimProvider | None = None,
        authorized_grant_id: str | None = None,
        enforce_min_interval: bool = False,
        stale_after_seconds: int | None = None,
        heartbeat_interval_seconds: float = 5.0,
    ) -> dict[str, Any]:
        """Atomically claim and execute at most one queued job within all centralized safety, lock & grant controls."""
        recovery_summary = self.recover_stale_jobs_detailed(stale_after_seconds=stale_after_seconds)
        state = self.load_state()
        ledger_snap = self.budget_ledger.snapshot()

        if ledger_snap.get("corrupted"):
            return {
                "processed": False,
                "reason": f"Fail-closed: {ledger_snap.get('error')}",
                "corrupted_ledger": True,
                "recovery": recovery_summary,
            }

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

        # Level 1 Lock: Acquire active-process-safe single-worker lock BEFORE mutating job state
        try:
            lock_doc = self.acquire_worker_lock(job_id=target.job_id, stale_after_seconds=stale_after_seconds)
            owner_id = str(lock_doc["owner_id"])
        except (LockOwnershipError, RuntimeError) as lock_err:
            return {"processed": False, "reason": str(lock_err), "recovery": recovery_summary}

        # Independent heartbeat thread keeps lock fresh even during 120s NVIDIA HTTP requests!
        hb_thread = LockHeartbeatThread(
            lock_manager=self.lock_manager,
            owner_id=owner_id,
            job_id=target.job_id,
            interval_seconds=heartbeat_interval_seconds,
        )
        hb_thread.start()

        reservation_id: str | None = None
        provider: NvidiaNimProvider | None = None
        resolved_grant_id: str | None = None
        grant_revocation_reason: str | None = None
        grant_terminal_status: Literal["consumed_completed", "revoked"] = "revoked"
        effective_provider = target.requested_provider

        def _record_transition(stage_name: str, agent_name: str | None = None) -> None:
            target.stage_transitions.append(
                {
                    "stage": stage_name,
                    "agent": agent_name,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                }
            )

        try:
            # Re-validate dataset integrity & complete job configuration BEFORE claiming!
            safe_ds = self.storage.resolve_safe_path(target.dataset_path)
            if not safe_ds.is_file():
                raise FileNotFoundError(f"Dataset file missing before execution: {safe_ds}")
            actual_sha = self.storage.compute_sha256(safe_ds)
            if target.dataset_sha256 and target.dataset_sha256 != actual_sha:
                raise ExternalGrantError(
                    f"Dataset SHA-256 changed before execution ({target.dataset_sha256[:12]} != {actual_sha[:12]})."
                )
            validate_job_configuration(
                symbol=target.symbol,
                timeframe=target.timeframe,
                strategy_override=target.strategy_override,
                pinned_params=target.pinned_params,
                requested_provider=target.requested_provider,
                model_override=target.model_override,
                initial_equity=target.initial_equity,
                fixed_lots=target.fixed_lots,
                random_seed=target.random_seed,
                max_rounds=target.max_rounds,
                max_completion_tokens=target.max_completion_tokens,
                reasoning_mode=target.reasoning_mode,
                timeout_seconds=target.timeout_seconds,
                deadline_seconds=target.deadline_seconds,
                max_requests=target.max_requests,
                token_budget=target.token_budget,
                evaluation_mode=target.evaluation_mode,
                cost_model_config=target.cost_model_config,
                risk_config=target.risk_config,
            )
            recomputed_fp = compute_job_config_fingerprint(_job_config_dict(target, dataset_sha256=actual_sha))
            if target.config_fingerprint and target.config_fingerprint != recomputed_fp:
                if authorized_grant_id or target.grant_id:
                    self.grant_store.revoke_grant(
                        str(authorized_grant_id or target.grant_id),
                        reason="unauthorized_configuration_change:job_tampered_after_enqueue",
                    )
                raise ExternalGrantError(
                    "Immutable job configuration fingerprint mismatch; job config was modified after enqueue."
                )
            target.config_fingerprint = recomputed_fp

            # CHECKPOINT 1 (Before claiming an external job): Validate SingleJobExternalGrant!
            if effective_provider == "nvidia_nim":
                resolved_grant_id = authorized_grant_id or target.grant_id
                try:
                    self.grant_store.validate_grant(
                        grant_id=resolved_grant_id,
                        job_id=target.job_id,
                        config_fingerprint=target.config_fingerprint,
                        model=target.model_override or DEFAULT_NVIDIA_MODEL,
                        dataset_sha256=actual_sha,
                        provider="nvidia_nim",
                        require_remaining_requests=1,
                        require_remaining_tokens=1,
                        forbid_if_ever_started=True,
                    )
                except ExternalGrantError as grant_err:
                    target.status = "failed"
                    target.retry_eligible = False
                    target.finished_at_utc = datetime.now(timezone.utc).isoformat()
                    target.error_message = f"Blocked unauthorized external NVIDIA background job: {grant_err}"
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

            # Stage 1: Validating
            target.status = "validating"
            target.current_stage = "validating_inputs_and_budgets"
            target.current_agent = None
            target.completed_agents = []
            target.started_at_utc = datetime.now(timezone.utc).isoformat()
            target.heartbeat_utc = target.started_at_utc
            _record_transition("validating_inputs_and_budgets")
            self.save_queue(jobs)
            self.update_heartbeat(
                owner_id=owner_id,
                job_id=target.job_id,
                stage="validating_inputs_and_budgets",
                agent=None,
                completed_agents=[],
            )

            # CHECKPOINT 4 (Before reserving request & token budgets): Re-validate grant caps!
            req_need = target.max_requests if effective_provider == "nvidia_nim" else 0
            tok_need = target.token_budget if effective_provider == "nvidia_nim" else 0
            if effective_provider == "nvidia_nim" and resolved_grant_id is not None:
                self.grant_store.validate_grant(
                    grant_id=resolved_grant_id,
                    job_id=target.job_id,
                    config_fingerprint=target.config_fingerprint,
                    model=target.model_override or DEFAULT_NVIDIA_MODEL,
                    dataset_sha256=actual_sha,
                    provider="nvidia_nim",
                    require_remaining_requests=req_need,
                    require_remaining_tokens=tok_need,
                    forbid_if_ever_started=True,
                )

            # Level 2 Lock: Atomic global concurrency (=1) + shared daily budget reservation
            try:
                reservation = self.budget_ledger.reserve_job_budget(
                    source="background_worker",
                    job_id=target.job_id,
                    requests_needed=req_need,
                    tokens_needed=tok_need,
                    enforce_min_interval=enforce_min_interval,
                    owner_id=owner_id,
                )
                reservation_id = reservation.reservation_id
            except ConcurrencyLimitExceededError as conc_err:
                # Leave queued so it is NOT marked failed while a manual Lab run holds the single global slot!
                target.status = "queued"
                target.started_at_utc = None
                target.current_stage = None
                self.save_queue(jobs)
                return {
                    "processed": False,
                    "job_id": target.job_id,
                    "status": "queued",
                    "concurrency_blocked": True,
                    "reason": str(conc_err),
                    "recovery": recovery_summary,
                }
            except EmergencyStopActiveError as estop_err:
                target.status = "paused"
                target.error_message = str(estop_err)
                grant_revocation_reason = "emergency_stop_during_validation"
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
                grant_revocation_reason = "shared_budget_exhausted"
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

            # CHECKPOINT 3 (Before initializing provider): Re-validate grant & mark ever_started=True (non-reusable!)
            if effective_provider == "nvidia_nim" and resolved_grant_id is not None:
                self.grant_store.validate_grant(
                    grant_id=resolved_grant_id,
                    job_id=target.job_id,
                    config_fingerprint=target.config_fingerprint,
                    model=target.model_override or DEFAULT_NVIDIA_MODEL,
                    dataset_sha256=actual_sha,
                    provider="nvidia_nim",
                    require_remaining_requests=1,
                    require_remaining_tokens=1,
                    forbid_if_ever_started=True,
                )
                self.grant_store.mark_started(resolved_grant_id, job_id=target.job_id)

            # Stage 2: Running
            target.status = "running"
            target.current_stage = "loading_dataset"
            _record_transition("loading_dataset")
            self.save_queue(jobs)
            self.update_heartbeat(
                owner_id=owner_id,
                job_id=target.job_id,
                stage="loading_dataset",
                agent=None,
                completed_agents=[],
            )

            df = self.storage.read_parquet(target.dataset_path)
            memory = ResearchMemoryStore(self.storage)

            nim_cfg = NvidiaNimConfig.from_env(
                allow_external_transmission=(effective_provider == "nvidia_nim" and resolved_grant_id is not None),
                model_override=target.model_override,
                max_requests_per_cycle=target.max_requests,
                token_budget_per_cycle=target.token_budget,
                max_completion_tokens=target.max_completion_tokens,
                reasoning_mode=target.reasoning_mode,
            )
            nim_cfg.timeout_seconds = float(target.timeout_seconds)
            nim_cfg.experiment_deadline_seconds = float(target.deadline_seconds)
            nim_cfg.max_retries = 1  # Zero automatic external retries in background worker!
            if effective_provider == "nvidia_nim" and resolved_grant_id is not None:
                nim_cfg.enabled = True

            if nim_provider is not None:
                provider = nim_provider
                # Ensure injected test providers STILL enforce grant + crash-safe budget ledger when running external jobs!
                if effective_provider == "nvidia_nim":
                    if provider._budget_ledger is None:
                        provider._budget_ledger = self.budget_ledger
                    if provider._budget_job_id is None:
                        provider._budget_job_id = target.job_id
                    provider._budget_source = "background_worker"
                    if provider._grant_store is None and resolved_grant_id is not None:
                        provider._grant_store = self.grant_store
                        provider._grant_id = resolved_grant_id
                        provider._grant_job_id = target.job_id
                        provider._grant_config_fingerprint = target.config_fingerprint
                        provider._grant_dataset_sha256 = actual_sha
            else:
                provider = NvidiaNimProvider(
                    config=nim_cfg,
                    storage=self.storage,
                    rng_seed=target.random_seed,
                    budget_ledger=self.budget_ledger if effective_provider == "nvidia_nim" else None,
                    budget_job_id=target.job_id,
                    budget_source="background_worker",
                    grant_store=self.grant_store if effective_provider == "nvidia_nim" else None,
                    grant_id=resolved_grant_id,
                    grant_job_id=target.job_id,
                    grant_config_fingerprint=target.config_fingerprint,
                    grant_dataset_sha256=actual_sha,
                )

            coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)

            def _on_stage(stage_name: str, agent_name: str | None, done_agents: list[str]) -> None:
                hb = self.update_heartbeat(
                    owner_id=owner_id,
                    job_id=target.job_id,
                    stage=stage_name,
                    agent=agent_name,
                    completed_agents=done_agents,
                )
                target.current_stage = stage_name
                target.current_agent = agent_name
                target.completed_agents = list(done_agents)
                target.heartbeat_utc = hb
                _record_transition(stage_name, agent_name)
                self.save_queue(jobs)

            def _should_cancel() -> bool:
                cur_state = self.load_state()
                cur_snap = self.budget_ledger.snapshot()
                if cur_state.emergency_stop or cur_snap.get("emergency_stop") or cur_snap.get("corrupted"):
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
                dataset_sha256=actual_sha,
                experiment_id=target.job_id,
                seed=target.random_seed,
                requested_provider=effective_provider,  # type: ignore[arg-type]
                model_override=target.model_override,
                strategy_override=target.strategy_override,
                pinned_params=target.pinned_params,
                initial_equity=target.initial_equity,
                fixed_lots=target.fixed_lots,
                cost_model_config=target.cost_model_config or None,
                risk_config=target.risk_config or None,
                max_rounds=target.max_rounds,
                evaluation_mode=target.evaluation_mode,  # type: ignore[arg-type]
                unlock_final_holdout=target.unlock_final_holdout,
                experiment_deadline_seconds=float(target.deadline_seconds),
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
            _record_transition("completed")
            target.result_summary = {
                "experiment_name": target.experiment_name,
                "config_fingerprint": target.config_fingerprint,
                "grant_id": resolved_grant_id,
                "cycle_status": output.get("cycle_status", "completed"),
                "degraded": is_degraded,
                "degraded_reason": output.get("degraded_reason"),
                "evaluation_mode": target.evaluation_mode,
                "parameters_pinned": target.pinned_params is not None,
                "agent_execution_summary": output.get("agent_execution_summary"),
                "evidence_validation_summary": output.get("evidence_validation_summary"),
                "failure_categories": output.get("failure_categories", []),
                "research_status": output.get("research_status"),
                "net_profit": output["backtest_summary"]["metrics"]["net_profit"],
                "max_drawdown_pct": output["backtest_summary"]["metrics"]["max_drawdown_pct"],
                "trade_count": output["backtest_summary"]["metrics"]["trade_count"],
                "api_usage": output["api_usage"],
                "heartbeat_beats": hb_thread.beat_count,
            }

            if is_degraded:
                grant_terminal_status = "revoked"
                grant_revocation_reason = "job_completed_degraded"
            else:
                grant_terminal_status = "consumed_completed"
                grant_revocation_reason = "job_completed"

            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            api_u = output.get("api_usage") or {}
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=True,
                actual_requests=int(api_u.get("requests_used", 0)),
                actual_tokens=int(api_u.get("tokens_used", 0)),
                requests_already_reconciled_per_call=per_call_reconciled,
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
                "stage_transitions": list(target.stage_transitions),
                "heartbeat_beats": hb_thread.beat_count,
                "recovery": recovery_summary,
            }
        except (ExperimentCancelledError, EmergencyStopActiveError) as cancel_exc:
            estop_now = bool(self.budget_ledger.snapshot().get("emergency_stop", False))
            target.status = "interrupted" if estop_now else "cancelled"
            target.retry_eligible = False
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.error_message = str(cancel_exc)
            target.partial_evidence = {
                "last_stage": target.current_stage,
                "last_agent": target.current_agent,
                "completed_agents": list(target.completed_agents),
                "confirmed_requests_before_interrupt": int(provider.budget.requests_used if provider else 0),
                "confirmed_tokens_before_interrupt": int(provider.budget.tokens_used if provider else 0),
            }
            grant_revocation_reason = "emergency_stop_interrupt" if estop_now else "job_cancelled"
            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                actual_requests=int(provider.budget.requests_used if provider else 0),
                actual_tokens=int(provider.budget.tokens_used if provider else 0),
                requests_already_reconciled_per_call=per_call_reconciled,
                record_failure_streak=False,
            )
            reservation_id = None
            state = self.load_state()
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            if estop_now:
                state.status = "emergency_stopped"
                state.enabled = False
                state.emergency_stop = True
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
            target.retry_eligible = False if effective_provider == "nvidia_nim" else target.retry_eligible
            target.finished_at_utc = datetime.now(timezone.utc).isoformat()
            target.error_message = str(exc)[:400]
            target.partial_evidence = {
                "last_stage": target.current_stage,
                "last_agent": target.current_agent,
                "completed_agents": list(target.completed_agents),
                "confirmed_requests_before_failure": int(provider.budget.requests_used if provider else 0),
                "confirmed_tokens_before_failure": int(provider.budget.tokens_used if provider else 0),
            }
            grant_revocation_reason = f"job_failed:{type(exc).__name__}"
            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            try:
                self.budget_ledger.commit_job_outcome(
                    reservation_id=reservation_id,
                    succeeded=False,
                    actual_requests=int(provider.budget.requests_used if provider else 0),
                    actual_tokens=int(provider.budget.tokens_used if provider else 0),
                    requests_already_reconciled_per_call=per_call_reconciled,
                    record_failure_streak=True,
                )
            except Exception:  # noqa: BLE001
                pass
            reservation_id = None
            state = self.load_state()
            state.failed_job_count += 1
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            snap = self.budget_ledger.snapshot()
            if snap.get("healthy") and snap["consecutive_failures"] >= snap["policy"]["max_consecutive_failures"]:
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
            # Always revoke any single-job external grant on exit (never remains active after job finishes/fails/interrupts!)
            if resolved_grant_id is not None:
                try:
                    self.grant_store.revoke_grant(
                        resolved_grant_id,
                        reason=grant_revocation_reason or "job_exited",
                        terminal_status=grant_terminal_status,
                    )
                except Exception:  # noqa: BLE001
                    pass
            if reservation_id is not None:
                try:
                    per_call_reconciled = bool(
                        effective_provider == "nvidia_nim"
                        and provider is not None
                        and provider._budget_ledger is self.budget_ledger
                    )
                    self.budget_ledger.commit_job_outcome(
                        reservation_id=reservation_id,
                        succeeded=False,
                        actual_requests=int(provider.budget.requests_used if provider else 0),
                        actual_tokens=int(provider.budget.tokens_used if provider else 0),
                        requests_already_reconciled_per_call=per_call_reconciled,
                        record_failure_streak=False,
                    )
                except Exception:  # noqa: BLE001
                    pass
            # Cleanly terminate independent heartbeat thread BEFORE releasing owner-verified Level 1 lock
            hb_thread.stop()
            self.lock_manager.release(owner_id)

    def status_snapshot(self) -> dict[str, Any]:
        """Return authoritative live worker, owner-verified lock, grant, budget, storage, memory & registry telemetry."""
        state = self.load_state()
        jobs = self.load_queue()
        budget_snap = self.budget_ledger.snapshot()
        grant_snap = self.grant_store.snapshot()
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
            "external_authorization": grant_snap,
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
