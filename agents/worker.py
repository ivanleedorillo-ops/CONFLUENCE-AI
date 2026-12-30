"""V1.4.1b Hardened, Atomically Queued, Fenced, Crash-Recoverable Background Research Worker.

LOCK ACQUISITION HIERARCHY (strict deadlock-free 4-level order — never inverted):
  Level 1: checkpoints/worker.lock          (WorkerLockManager — active-process-safe single-worker lock)
  Level 2: checkpoints/.worker_queue.lock   (WorkerQueueStore — short atomic read-modify-write queue lock;
                                             NEVER held across HTTP inference, backtesting, or long compute)
  Level 3: checkpoints/.shared_budget.lock  (SharedBudgetLedger — global concurrency & crash-safe accounting)
  Level 4: checkpoints/.external_grant.lock (ExternalGrantStore — single-job scoped external authorization)

NON-NEGOTIABLE SAFETY INVARIANTS:
  - Disabled by default (`enabled = False`); global `allow_external_provider` is permanently `False`.
  - Every queue mutation executes as an atomic locked read-modify-write transaction (reload -> verify fencing
    `execution_owner_id` & `execution_generation` -> validate state transition -> atomic write -> release).
  - Terminal job states (`completed`, `completed_degraded`, `failed`, `cancelled`, `interrupted`,
    `budget_exhausted`) are strictly authoritative and CANNOT be overwritten by late worker callbacks,
    late normal completions, or late exception handlers. Late evidence is logged in `late_arrival_audit`
    only; job-state finalization is strictly separated from resource-accounting finalization.
  - Corrupted `worker_queue.json` fails CLOSED (`CorruptedWorkerQueueError`) rather than wiping history.
  - Overall monotonic wall-clock deadline (`660s` default) is enforced across all stages; essential
    accounting, grant revocation, and lock cleanup always finish safely after deadline expiration.
  - Broker order execution is permanently prohibited (`broker_orders_prohibited = True`).
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from agents.budget_ledger import (
    BudgetLimitExceededError,
    ConcurrencyLimitExceededError,
    CorruptedBudgetLedgerError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.budget_planner import (
    AGENT_SEQUENCE,
    DEFAULT_AGENT_BUDGET_TARGETS,
    NOMINAL_TARGET_COMPLETION_TOTAL,
    NOMINAL_TARGET_CYCLE_TOTAL,
    NOMINAL_TARGET_INPUT_TOTAL,
)
from agents.evidence_digest import EVIDENCE_DIGEST_VERSION
from agents.external_grants import (
    ExternalGrantError,
    ExternalGrantStore,
    SingleJobExternalGrant,
    compute_job_config_fingerprint,
)
from agents.failure_taxonomy import classify_provider_failure
from agents.memory import ResearchMemoryStore
from agents.process_lock import (
    LockHeartbeatThread,
    LockOwnershipError,
    WorkerLockManager,
    get_current_process_identity,
    get_process_creation_time,
    verify_process_ownership,
)
from agents.providers.nvidia_nim import (
    DEFAULT_EXPERIMENT_DEADLINE_SECONDS,
    DEFAULT_MAX_COMPLETION_TOKENS,
    DEFAULT_NVIDIA_MODEL,
    VALID_REASONING_MODES,
    ExperimentDeadlineExceededError,
    ExternalGrantRevokedAfterDispatchError,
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
from backtesting.strategies.rc3_primitives import ALL_APPROVED_RESEARCH_STRATEGIES, create_research_strategy
from engine.config import get_instrument_spec
from engine.data.market_library import HistoricalMarketLibrary
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    VALID_EVALUATION_PROTOCOLS,
    build_evaluation_manifest_and_slice,
    parse_strict_utc_timestamp,
)
from engine.storage import ResearchStorage, is_transient_windows_storage_error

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
    {"completed", "completed_degraded", "failed", "cancelled", "interrupted", "budget_exhausted"}
)

PERMITTED_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"validating", "paused", "cancelled", "budget_exhausted", "failed", "interrupted"}),
    "validating": frozenset({"running", "queued", "paused", "cancelled", "budget_exhausted", "failed", "interrupted"}),
    "running": frozenset({"completed", "completed_degraded", "failed", "cancelled", "interrupted", "budget_exhausted", "recoverable"}),
    "recoverable": frozenset({"queued", "interrupted", "cancelled", "failed"}),
    "paused": frozenset({"queued", "cancelled", "interrupted"}),
    # Terminal states have ZERO outgoing transitions via ordinary worker mutations!
    "completed": frozenset(),
    "completed_degraded": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "interrupted": frozenset(),
    "budget_exhausted": frozenset(),
}


class CorruptedWorkerQueueError(RuntimeError):
    """Raised when checkpoints/worker_queue.json is corrupted or structurally invalid (fail-closed)."""


class InvalidJobTransitionError(RuntimeError):
    """Raised when a job mutation attempts an unpermitted state-machine transition or terminal overwrite."""


class StaleWorkerFencingError(RuntimeError):
    """Raised when a stale worker owner_id or outdated execution_generation attempts to mutate a job."""


def is_terminal_job_status(status: str) -> bool:
    return str(status) in TERMINAL_JOB_STATUSES


def assert_valid_job_transition(current_status: str, next_status: str) -> None:
    if current_status == next_status:
        if current_status in TERMINAL_JOB_STATUSES:
            raise InvalidJobTransitionError(
                f"Job is already in terminal state [{current_status}]; ordinary mutations are forbidden."
            )
        return
    allowed = PERMITTED_JOB_TRANSITIONS.get(current_status, frozenset())
    if next_status not in allowed:
        raise InvalidJobTransitionError(
            f"Forbidden job state transition [{current_status}] -> [{next_status}]."
        )


@dataclass
class WorkerState:
    enabled: bool = False
    status: str = "stopped"  # stopped | running | paused | shutting_down | emergency_stopped
    worker_id: str = field(default_factory=lambda: f"wrk-{uuid.uuid4().hex[:8]}")
    # Unrestricted global external background authorization is permanently disabled;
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
    end_utc: str | None = None
    evaluation_manifest: dict[str, Any] | None = None
    evaluation_manifest_fingerprint: str | None = None
    eligible_subset_fingerprint: str | None = None
    unlock_final_holdout: bool = False
    cost_model_config: dict[str, Any] = field(default_factory=dict)
    risk_config: dict[str, Any] = field(default_factory=dict)
    config_fingerprint: str = ""
    grant_id: str | None = None
    dataset_id: str | None = None
    dataset_sha256: str | None = None
    reconsideration_reason: str | None = None
    status: str = "queued"
    execution_owner_id: str | None = None
    execution_generation: int = 0
    deadline_exceeded: bool = False
    current_stage: str | None = None
    current_agent: str | None = None
    completed_agents: list[str] = field(default_factory=list)
    agent_completion_details: dict[str, str] = field(default_factory=dict)
    stage_transitions: list[dict[str, Any]] = field(default_factory=list)
    late_arrival_audit: list[dict[str, Any]] = field(default_factory=list)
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
    session_id: str | None = None
    candidate_id: str | None = None


CANONICAL_AGENT_ROLES: tuple[str, ...] = (
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
)


def derive_completed_agent_outcomes(
    messages: list[dict[str, Any]],
    *,
    interrupted_agent_role: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Derive completed agent roles and explicit outcome classifications strictly from validated agent outputs.

    Never assumes a started stage succeeded; distinguishes genuine_nvidia, local_deterministic,
    deterministic_fallback, invalid_model_output, interrupted, and not_attempted.
    """
    latest_by_role: dict[str, dict[str, Any]] = {}
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role"):
            latest_by_role[str(msg["role"])] = msg

    completed: list[str] = []
    details: dict[str, str] = {}
    for role in CANONICAL_AGENT_ROLES:
        m = latest_by_role.get(role)
        if m is None:
            details[role] = "interrupted" if interrupted_agent_role == role else "not_attempted"
            continue
        exec_out = str(m.get("execution_outcome") or "")
        schema_ok = bool(m.get("schema_validation_passed", True))
        used_fb = bool(m.get("used_fallback", False))
        fb_cat = m.get("fallback_category")
        fail_cat = m.get("failure_category")
        http_status = m.get("http_status")
        finish_reason = m.get("finish_reason")
        ev = m.get("evidence_validation") or {}
        ev_contradictions = int(ev.get("contradiction_count", 0)) if isinstance(ev, dict) else 0

        if used_fb or exec_out == "deterministic_fallback":
            # Phase A1: Distinguish provider HTTP 5xx/4xx/rate-limit/connection/timeout/truncation/budget
            # fallbacks from schema rejections — NEVER mislabel an HTTP 502 as invalid_model_output!
            if fail_cat or fb_cat or http_status is not None or finish_reason == "length":
                p_class = classify_provider_failure(
                    http_status=int(http_status) if isinstance(http_status, int) else None,
                    error_category=str(fail_cat) if fail_cat else None,
                    fallback_category=str(fb_cat) if fb_cat else None,
                    finish_reason=str(finish_reason) if finish_reason else None,
                    evidence_contradiction_count=ev_contradictions,
                )
                details[role] = f"{p_class}_fallback"
            else:
                details[role] = "deterministic_fallback"
            completed.append(role)
        elif exec_out == "no_usable_output" or not schema_ok:
            if fail_cat or fb_cat or http_status is not None:
                details[role] = classify_provider_failure(
                    http_status=int(http_status) if isinstance(http_status, int) else None,
                    error_category=str(fail_cat) if fail_cat else None,
                    fallback_category=str(fb_cat) if fb_cat else None,
                    finish_reason=str(finish_reason) if finish_reason else None,
                    evidence_contradiction_count=ev_contradictions,
                )
            else:
                details[role] = "invalid_model_output"
        elif exec_out == "real_nvidia":
            if ev_contradictions > 0:
                details[role] = "invalid_model_output"
            else:
                details[role] = "genuine_nvidia"
                completed.append(role)
        elif exec_out == "local_deterministic":
            if ev_contradictions > 0:
                details[role] = "invalid_model_output"
            else:
                details[role] = "local_deterministic"
                completed.append(role)
        else:
            details[role] = "invalid_model_output"

    return completed, details


def _job_config_dict(
    job: QueuedResearchJob,
    *,
    dataset_sha256: str | None = None,
    evaluation_manifest_fingerprint: str | None = None,
    eligible_subset_fingerprint: str | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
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
    eff_end = job.end_utc
    eff_man_fp = (
        evaluation_manifest_fingerprint
        if evaluation_manifest_fingerprint is not None
        else job.evaluation_manifest_fingerprint
    )
    eff_sub_fp = (
        eligible_subset_fingerprint
        if eligible_subset_fingerprint is not None
        else job.eligible_subset_fingerprint
    )
    if eff_end is not None or eff_man_fp is not None or eff_sub_fp is not None:
        d["end_utc"] = eff_end
        d["evaluation_manifest_fingerprint"] = eff_man_fp
        d["eligible_subset_fingerprint"] = eff_sub_fp
    return d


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
    end_utc: str | None = None,
    cost_model_config: dict[str, Any] | None = None,
    risk_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate every background-job configuration parameter strictly before enqueue AND before execution."""
    spec = get_instrument_spec(symbol)
    if not str(timeframe or "").strip():
        raise ValueError("timeframe is required.")
    if requested_provider not in ("local_deterministic", "nvidia_nim"):
        raise ValueError(f"Unsupported requested_provider [{requested_provider}].")
    if evaluation_mode not in VALID_EVALUATION_PROTOCOLS:
        raise ValueError(f"Unsupported evaluation_mode [{evaluation_mode}].")
    if evaluation_mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE:
        if end_utc is None or not str(end_utc).strip():
            raise ValueError(
                f"Evaluation protocol [{PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE}] requires an explicit UTC --end-utc cutoff."
            )
        parse_strict_utc_timestamp(end_utc, field_name="end_utc")
    elif end_utc is not None and str(end_utc).strip() != "":
        parse_strict_utc_timestamp(end_utc, field_name="end_utc")
    if reasoning_mode not in VALID_REASONING_MODES:
        raise ValueError(f"Unsupported reasoning_mode [{reasoning_mode}]; allowed: {', '.join(VALID_REASONING_MODES)}.")

    if strategy_override is not None and strategy_override not in ALL_APPROVED_RESEARCH_STRATEGIES:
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
        if float(deadline_seconds) <= 0.0 or float(deadline_seconds) > 900.0:
            raise ValueError("deadline_seconds must be in (0, 900].")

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
    """Persistent, active-process-locked, atomically-queued, fenced bounded research queue processor."""

    STATE_REL_PATH = Path("checkpoints/worker_state.json")
    QUEUE_REL_PATH = Path("checkpoints/worker_queue.json")
    QUEUE_LOCK_REL_PATH = Path("checkpoints/.worker_queue.lock")
    LOCK_REL_PATH = WorkerLockManager.LOCK_REL_PATH

    def __init__(
        self,
        storage: ResearchStorage,
        *,
        probe_fn: Callable[[int], tuple[bool | None, int | None]] = get_process_creation_time,
        queue_lock_stale_seconds: float = 30.0,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._probe_fn = probe_fn
        self._queue_lock_stale_seconds = float(queue_lock_stale_seconds)
        self.lock_manager = WorkerLockManager(storage, probe_fn=probe_fn)
        self.budget_ledger = SharedBudgetLedger(storage, probe_fn=probe_fn)
        self.grant_store = ExternalGrantStore(storage)
        self.registry = ResearchRegistryStore(storage)
        self.market_library = HistoricalMarketLibrary(storage)

    # ------------------------------------------------------------------
    # Level 2 Lock: Atomic Cross-Process Queue Lock & Fail-Closed I/O
    # ------------------------------------------------------------------

    @contextmanager
    def _queue_lock(self, timeout_seconds: float = 10.0) -> Iterator[None]:
        """Acquire Level 2 cross-process queue lock (NEVER held during HTTP inference or backtesting)."""
        lp = self.storage.resolve_safe_path(self.QUEUE_LOCK_REL_PATH)
        lp.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        hostname, pid, create_time = get_current_process_identity()
        acquired = False

        while time.monotonic() < deadline:
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    payload = json.dumps(
                        {
                            "hostname": hostname,
                            "pid": pid,
                            "process_create_time": create_time,
                            "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
                        }
                    ).encode("utf-8")
                    os.write(fd, payload)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    raw = json.loads(lp.read_text(encoding="utf-8")) if lp.is_file() else {}
                    pstate = verify_process_ownership(
                        hostname=raw.get("hostname"),
                        pid=raw.get("pid"),
                        expected_create_time=raw.get("process_create_time"),
                        probe_fn=self._probe_fn,
                    )
                    if pstate in ("dead", "pid_reused"):
                        lp.unlink(missing_ok=True)
                        continue
                    age = time.time() - lp.stat().st_mtime
                    if pstate == "unverifiable" and age >= self._queue_lock_stale_seconds and raw.get("pid") is None:
                        lp.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                except Exception:  # noqa: BLE001
                    try:
                        if (time.time() - lp.stat().st_mtime) >= self._queue_lock_stale_seconds:
                            lp.unlink(missing_ok=True)
                            continue
                    except OSError:
                        pass
                time.sleep(0.01)

        if not acquired:
            raise TimeoutError(f"Timed out acquiring cross-process queue lock [{lp}].")

        try:
            yield
        finally:
            for _attempt in range(8):
                try:
                    lp.unlink(missing_ok=True)
                    break
                except OSError as exc:
                    if not is_transient_windows_storage_error(exc):
                        break
                    time.sleep(0.02)

    def _read_queue_unlocked(self) -> list[QueuedResearchJob]:
        """Load worker_queue.json failing CLOSED on corruption (never resets historical jobs!)."""
        path = self.storage.resolve_safe_path(self.QUEUE_REL_PATH)
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise CorruptedWorkerQueueError(
                f"Worker queue file [{path}] is corrupted (invalid JSON); failing closed: {exc}"
            ) from exc
        if not isinstance(raw, list):
            raise CorruptedWorkerQueueError(
                f"Worker queue file [{path}] has invalid root type ({type(raw).__name__}); failing closed."
            )
        valid_fields = set(QueuedResearchJob.__dataclass_fields__)
        jobs: list[QueuedResearchJob] = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise CorruptedWorkerQueueError(f"Worker queue entry #{idx} is not a JSON object; failing closed.")
            filtered = {k: v for k, v in item.items() if k in valid_fields}
            if "experiment_fingerprint" not in filtered:
                filtered["experiment_fingerprint"] = str(filtered.get("job_key", ""))
            try:
                job = QueuedResearchJob(**filtered)
            except Exception as exc:  # noqa: BLE001
                raise CorruptedWorkerQueueError(f"Worker queue entry #{idx} failed schema load: {exc}") from exc
            if not job.config_fingerprint:
                job.config_fingerprint = compute_job_config_fingerprint(_job_config_dict(job))
            jobs.append(job)
        return jobs

    def _write_queue_unlocked(self, jobs: list[QueuedResearchJob]) -> None:
        self.storage.atomic_write_json(self.QUEUE_REL_PATH, [asdict(j) for j in jobs], overwrite=True)

    @contextmanager
    def _queue_transaction(self) -> Iterator[list[QueuedResearchJob]]:
        """Atomic locked read-modify-write transaction over worker_queue.json."""
        with self._queue_lock():
            jobs = self._read_queue_unlocked()
            yield jobs
            self._write_queue_unlocked(jobs)

    def load_queue(self) -> list[QueuedResearchJob]:
        """Read the latest persisted queue cleanly under Level 2 lock (fail-closed on corruption)."""
        with self._queue_lock():
            return self._read_queue_unlocked()

    def save_queue(self, jobs: list[QueuedResearchJob]) -> None:
        """Persist a full queue list atomically under Level 2 lock (prefer mutate_job_atomic for single-job updates)."""
        with self._queue_lock():
            self._write_queue_unlocked(jobs)

    def mutate_job_atomic(
        self,
        job_id: str,
        mutator: Callable[[QueuedResearchJob], None],
        *,
        expected_owner_id: str | None = None,
        expected_generation: int | None = None,
        allow_terminal_audit: bool = False,
        late_event_label: str | None = None,
        late_event_details: dict[str, Any] | None = None,
    ) -> tuple[QueuedResearchJob, bool]:
        """Atomically reload -> verify ownership/generation fencing -> guard terminal states -> validate transition -> persist.

        Returns (updated_job, applied):
          - applied=True: normal mutation succeeded.
          - applied=False: job was already in a terminal state on disk (`allow_terminal_audit=True`); authoritative
            terminal status was preserved and a non-destructive audit note was appended to `late_arrival_audit`.
        Raises StaleWorkerFencingError if fencing tokens mismatch, or InvalidJobTransitionError on illegal transitions.
        """
        with self._queue_lock():
            jobs = self._read_queue_unlocked()
            job = next((j for j in jobs if j.job_id == job_id), None)
            if job is None:
                raise KeyError(f"Job [{job_id}] not found in queue.")

            # 1. Fencing verification: stale owner or outdated execution generation MUST NOT mutate a newer attempt!
            if expected_owner_id is not None and job.execution_owner_id != expected_owner_id:
                raise StaleWorkerFencingError(
                    f"Stale worker fencing violation for [{job_id}]: expected owner [{expected_owner_id}] "
                    f"!= active owner [{job.execution_owner_id}]."
                )
            if expected_generation is not None and int(job.execution_generation) != int(expected_generation):
                raise StaleWorkerFencingError(
                    f"Stale execution generation for [{job_id}]: expected gen={expected_generation} "
                    f"!= active gen={job.execution_generation}."
                )

            # 2. Authoritative terminal-state protection: NEVER overwrite terminal job outcomes!
            if is_terminal_job_status(job.status):
                if allow_terminal_audit:
                    job.late_arrival_audit.append(
                        {
                            "event": late_event_label or "late_worker_update_blocked",
                            "authoritative_terminal_status": job.status,
                            "worker_owner_id": expected_owner_id,
                            "execution_generation": expected_generation,
                            "details": dict(late_event_details or {}),
                            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                    self._write_queue_unlocked(jobs)
                    return job, False
                raise InvalidJobTransitionError(
                    f"Cannot mutate job [{job_id}] in authoritative terminal state [{job.status}]."
                )

            old_status = job.status
            mutator(job)
            new_status = job.status
            if new_status != old_status:
                assert_valid_job_transition(old_status, new_status)

            self._write_queue_unlocked(jobs)
            return job, True

    def load_state(self) -> WorkerState:
        path = self.storage.resolve_safe_path(self.STATE_REL_PATH)
        if not path.is_file():
            return WorkerState()
        raw = json.loads(path.read_text(encoding="utf-8"))
        valid_fields = set(WorkerState.__dataclass_fields__)
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        state = WorkerState(**filtered)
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
        end_utc: str | None = None,
    ) -> str:
        params_part = json.dumps(pinned_params, sort_keys=True, separators=(",", ":")) if pinned_params else ""
        end_part = f"|{end_utc}" if end_utc else ""
        raw = (
            f"{dataset_path}|{symbol.upper()}|{timeframe.upper()}|{strategy_override or 'auto'}|"
            f"{params_part}|{requested_provider}|{model_override or 'default'}|{random_seed}|{evaluation_mode}{end_part}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    # ------------------------------------------------------------------
    # Level 1 Lock: Active-Process-Safe Single-Worker Lock & Heartbeat
    # ------------------------------------------------------------------

    def inspect_lock(self) -> dict[str, Any]:
        state = self.load_state()
        info = self.lock_manager.inspect(stale_after_seconds=float(state.stale_lock_seconds))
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
        expected_config_fingerprint: str | None = None,
        max_requests: int | None = None,
        max_tokens: int | None = None,
    ) -> SingleJobExternalGrant:
        """Issue one non-transferable, non-reusable external grant bound strictly to one queued job's exact config.

        Preconditions enforced BEFORE issuing any grant:
          - SharedBudgetLedger is healthy (not corrupted), emergency stop is inactive,
            global concurrency slot is free, and daily available request/token budgets cover the grant.
          - Job exists, status is strictly `queued` (terminal/paused/running jobs rejected),
            provider is `nvidia_nim`, dataset SHA-256 unchanged, config valid & fingerprint verified.
        """
        # Level 3 check (released before Level 2 queue lock to obey strict lock order!)
        ledger_snap = self.budget_ledger.snapshot()
        if ledger_snap.get("corrupted"):
            raise CorruptedBudgetLedgerError(
                str(ledger_snap.get("error") or "Shared budget ledger is corrupted; refusing to issue external grant.")
            )
        if ledger_snap.get("emergency_stop"):
            raise EmergencyStopActiveError(
                f"Cannot issue external grant while Emergency Stop is active: {ledger_snap.get('emergency_stop_reason')}."
            )
        if ledger_snap.get("global_concurrency", {}).get("locked"):
            raise ConcurrencyLimitExceededError(
                "Cannot issue external grant while another experiment occupies the global concurrency gate."
            )

        state = self.load_state()
        if state.emergency_stop:
            raise EmergencyStopActiveError("Cannot issue external grant while worker Emergency Stop is active.")

        # Read job snapshot cleanly under Level 2 lock
        jobs_snap = self.load_queue()
        job = next((j for j in jobs_snap if j.job_id == job_id), None)
        if job is None:
            raise KeyError(f"Queued job [{job_id}] not found.")
        if is_terminal_job_status(job.status) or job.status != "queued":
            raise ValueError(f"Can only issue external grant for queued job (current status={job.status}).")
        if job.requested_provider != "nvidia_nim":
            raise ValueError(f"Job [{job_id}] is local_deterministic; external NVIDIA grant is not applicable.")

        safe_ds = self.storage.resolve_safe_path(job.dataset_path)
        if not safe_ds.is_file():
            raise FileNotFoundError(f"Dataset file missing for job [{job_id}]: {safe_ds}")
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
            end_utc=job.end_utc,
            cost_model_config=job.cost_model_config,
            risk_config=job.risk_config,
        )
        # Re-verify immutable evaluation manifest & eligible subset against disk before issuing external grant!
        live_man_fp: str | None = None
        live_sub_fp: str | None = None
        if job.evaluation_mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE or job.end_utc is not None or job.evaluation_manifest_fingerprint is not None:
            df_grant_check = self.storage.read_parquet(safe_ds)
            _, _, _, _, live_manifest = build_evaluation_manifest_and_slice(
                df_grant_check,
                symbol=job.symbol,
                timeframe=job.timeframe,
                evaluation_mode=job.evaluation_mode,
                storage=self.storage,
                dataset_id=job.dataset_id,
                dataset_sha256=actual_sha,
                end_utc=job.end_utc,
                unlock_final_holdout=job.unlock_final_holdout,
            )
            live_man_fp = str(live_manifest["evaluation_manifest_fingerprint"])
            live_sub_fp = str(live_manifest["eligible_subset_fingerprint"])
            if job.evaluation_manifest_fingerprint and job.evaluation_manifest_fingerprint != live_man_fp:
                raise ExternalGrantError(
                    "Evaluation manifest fingerprint mismatch before grant issuance (dataset, cutoff, or exposure registry changed)."
                )
            if job.eligible_subset_fingerprint and job.eligible_subset_fingerprint != live_sub_fp:
                raise ExternalGrantError("Eligible subset fingerprint mismatch before grant issuance.")

        recomputed_fp = compute_job_config_fingerprint(
            _job_config_dict(
                job,
                dataset_sha256=actual_sha,
                evaluation_manifest_fingerprint=live_man_fp,
                eligible_subset_fingerprint=live_sub_fp,
            )
        )
        if job.config_fingerprint and job.config_fingerprint != recomputed_fp:
            raise ExternalGrantError("Job configuration fingerprint mismatch before grant issuance.")
        if expected_config_fingerprint is not None and expected_config_fingerprint.strip() != recomputed_fp:
            raise ExternalGrantError(
                f"Expected configuration fingerprint [{expected_config_fingerprint[:16]}] does not match job fingerprint [{recomputed_fp[:16]}]."
            )

        eff_reqs = int(max_requests if max_requests is not None else job.max_requests)
        eff_toks = int(max_tokens if max_tokens is not None else job.token_budget)
        if eff_reqs > job.max_requests or eff_toks > job.token_budget:
            raise ValueError(
                f"Grant limits ({eff_reqs} req / {eff_toks} tok) cannot exceed job configuration ({job.max_requests} req / {job.token_budget} tok)."
            )
        acct = ledger_snap["accounting"]
        if eff_reqs > int(acct["available_requests"]):
            raise BudgetLimitExceededError(
                f"Insufficient available daily request budget ({acct['available_requests']}) for grant ({eff_reqs})."
            )
        if eff_toks > int(acct["available_tokens"]):
            raise BudgetLimitExceededError(
                f"Insufficient available daily token budget ({acct['available_tokens']}) for grant ({eff_toks})."
            )

        # Level 4: issue persistent bounded single-job grant (bound to evaluation manifest & eligible subset!)
        grant = self.grant_store.issue_grant(
            job_id=job.job_id,
            config_fingerprint=recomputed_fp,
            provider="nvidia_nim",
            model=str(val_info["resolved_model"]),
            dataset_id=job.dataset_id,
            dataset_sha256=actual_sha,
            strategy=job.strategy_override,
            params=dict(job.pinned_params or {}),
            max_requests=eff_reqs,
            max_tokens=eff_toks,
            ttl_seconds=ttl_seconds,
            evaluation_mode=job.evaluation_mode,
            end_utc=job.end_utc,
            evaluation_manifest_fingerprint=live_man_fp,
            eligible_subset_fingerprint=live_sub_fp,
        )

        # Level 2: attach grant_id atomically (re-verifying job is still queued!)
        def _attach(j: QueuedResearchJob) -> None:
            if j.status != "queued":
                raise InvalidJobTransitionError(f"Job [{job_id}] left queued status ({j.status}) during grant issuance.")
            j.config_fingerprint = recomputed_fp
            j.grant_id = grant.grant_id

        try:
            self.mutate_job_atomic(job_id, _attach)
        except Exception:
            self.grant_store.revoke_grant(grant.grant_id, reason="job_no_longer_queued_at_grant_attach")
            raise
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
            # Non-nested sequential lock acquisitions: Level 3 -> Level 4 -> Level 2 -> Level 1 check
            self.budget_ledger.trigger_emergency_stop(stop_reason)
            self.grant_store.revoke_all_active(reason=f"emergency_stop: {stop_reason}")
            state.enabled = False
            state.status = "emergency_stopped"
            state.emergency_stop = True
            state.emergency_stop_reason = stop_reason
            state.shutdown_requested = True
            state.next_scheduled_cycle_utc = None

            interrupted_ids_for_mem: list[str] = []
            with self._queue_transaction() as jobs:
                for j in jobs:
                    if j.status == "queued":
                        assert_valid_job_transition(j.status, "paused")
                        j.status = "paused"
                        j.error_message = f"Paused by emergency stop: {stop_reason}"
                    elif j.status in ("running", "validating", "recoverable"):
                        assert_valid_job_transition(j.status, "interrupted")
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
                        interrupted_ids_for_mem.append(j.job_id)

            if interrupted_ids_for_mem:
                mem_store = ResearchMemoryStore(self.storage)
                for jid in interrupted_ids_for_mem:
                    try:
                        mem_store.finalize_cycle_memory(
                            experiment_id=jid,
                            terminal_status="interrupted",
                            reason=f"Emergency stop interrupted active job [{jid}]: {stop_reason}",
                        )
                    except Exception:  # noqa: BLE001
                        pass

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
    # Atomic Enqueue, Duplicate Prevention & Cancellation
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
        end_utc: str | None = None,
        unlock_final_holdout: bool = False,
        cost_model_config: dict[str, Any] | None = None,
        risk_config: dict[str, Any] | None = None,
        dataset_id: str | None = None,
        dataset_sha256: str | None = None,
        reconsideration_reason: str | None = None,
        session_id: str | None = None,
        candidate_id: str | None = None,
        fail_on_holdout_exposure_overlap: bool | None = None,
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
            end_utc=end_utc,
            cost_model_config=cost_model_config,
            risk_config=risk_config,
        )
        validated_pinned = val_info["validated_pinned_params"]

        computed_sha = self.storage.compute_sha256(safe_ds)
        if dataset_sha256 and dataset_sha256.strip() != computed_sha:
            raise ValueError(
                f"Provided dataset_sha256 ({dataset_sha256[:12]}) does not match file checksum ({computed_sha[:12]})."
            )
        resolved_sha = computed_sha

        # Build & verify immutable evaluation manifest at enqueue time whenever pre-exposure protocol or end_utc is used!
        eval_manifest: dict[str, Any] | None = None
        eval_manifest_fp: str | None = None
        elig_subset_fp: str | None = None
        canonical_end_utc: str | None = None
        if evaluation_mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE or (end_utc is not None and str(end_utc).strip() != ""):
            df_enq = self.storage.read_parquet(safe_ds)
            _, _, _, _, eval_manifest = build_evaluation_manifest_and_slice(
                df_enq,
                symbol=symbol,
                timeframe=timeframe,
                evaluation_mode=evaluation_mode,
                storage=self.storage,
                dataset_id=dataset_id,
                dataset_sha256=resolved_sha,
                end_utc=end_utc,
                unlock_final_holdout=bool(unlock_final_holdout),
                fail_on_holdout_exposure_overlap=fail_on_holdout_exposure_overlap,
            )
            eval_manifest_fp = str(eval_manifest["evaluation_manifest_fingerprint"])
            elig_subset_fp = str(eval_manifest["eligible_subset_fingerprint"])
            canonical_end_utc = eval_manifest.get("exclusive_cutoff_utc")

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
            end_utc=canonical_end_utc,
        )

        if validated_pinned is not None:
            resolved_params = dict(validated_pinned)
        elif strategy_override and strategy_override in ALL_APPROVED_RESEARCH_STRATEGIES:
            resolved_params = dict(create_research_strategy(strategy_override, {}).params)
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
            end_utc=canonical_end_utc,
            evaluation_manifest_fingerprint=eval_manifest_fp,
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
            end_utc=canonical_end_utc,
            evaluation_manifest=eval_manifest,
            evaluation_manifest_fingerprint=eval_manifest_fp,
            eligible_subset_fingerprint=elig_subset_fp,
            unlock_final_holdout=bool(unlock_final_holdout),
            cost_model_config=dict(cost_model_config or {}),
            risk_config=dict(risk_config or {}),
            dataset_id=dataset_id,
            dataset_sha256=resolved_sha,
            reconsideration_reason=reconsideration_reason,
            retry_eligible=(requested_provider != "nvidia_nim"),
            session_id=session_id,
            candidate_id=candidate_id,
        )
        job.config_fingerprint = compute_job_config_fingerprint(
            _job_config_dict(
                job,
                dataset_sha256=resolved_sha,
                evaluation_manifest_fingerprint=eval_manifest_fp,
                eligible_subset_fingerprint=elig_subset_fp,
            )
        )

        # Level 2 atomic read-modify-write transaction prevents lost concurrent enqueues!
        with self._queue_transaction() as jobs:
            active_depth = sum(1 for j in jobs if j.status in ACTIVE_JOB_STATUSES)
            if active_depth >= state.max_queue_depth:
                raise OverflowError(f"Background research queue is full ({active_depth}/{state.max_queue_depth}).")
            for existing in jobs:
                if existing.job_key == job_key and existing.status in ACTIVE_JOB_STATUSES:
                    raise ValueError(f"Duplicate job already queued or running (job_id={existing.job_id}).")
            jobs.append(job)

        return job

    def cancel_job(self, job_id: str) -> QueuedResearchJob:
        """Atomically transition a non-terminal job to authoritative `cancelled` and revoke any bound grant."""
        now_iso = datetime.now(timezone.utc).isoformat()

        def _do_cancel(job: QueuedResearchJob) -> None:
            assert_valid_job_transition(job.status, "cancelled")
            job.status = "cancelled"
            job.retry_eligible = False
            job.finished_at_utc = now_iso
            job.error_message = "Cancelled by operator."

        try:
            updated, _ = self.mutate_job_atomic(job_id, _do_cancel)
        except InvalidJobTransitionError as exc:
            raise ValueError(str(exc)) from exc

        # Level 4 (after Level 2 released!): immediately revoke any grant bound to cancelled job
        self.grant_store.revoke_grants_for_job(job_id, reason="job_cancelled_by_operator")
        try:
            ResearchMemoryStore(self.storage).finalize_cycle_memory(
                experiment_id=job_id,
                terminal_status="cancelled",
                reason=f"Job [{job_id}] cancelled by operator; any partial provisional records fenced incomplete.",
            )
        except Exception:  # noqa: BLE001
            pass
        return updated

    # ------------------------------------------------------------------
    # Active-Process-Safe Crash Recovery & Dead-Lock Reclamation
    # ------------------------------------------------------------------

    def recover_stale_jobs_detailed(self, *, stale_after_seconds: int | None = None) -> dict[str, Any]:
        """Verify process identity before reclaiming locks and atomically recover dead jobs without stealing live locks."""
        state = self.load_state()
        stale_s = int(stale_after_seconds if stale_after_seconds is not None else state.stale_lock_seconds)
        now = datetime.now(timezone.utc)

        reclaimed_lock, lock_info = self.lock_manager.try_reclaim_dead_lock(stale_after_seconds=float(stale_s))
        live_locked_job_id: str | None = None
        if lock_info["locked"] and not reclaimed_lock:
            live_locked_job_id = (lock_info.get("details") or {}).get("job_id")

        # Run orphaned-process reconciliation in SharedBudgetLedger (moves crashed in-flight calls -> unresolved!)
        try:
            self.budget_ledger.snapshot()
        except Exception:  # noqa: BLE001
            pass

        recovered_to_queue = 0
        marked_interrupted_no_retry = 0
        exhausted_failed = 0
        jobs_needing_grant_revocation: list[tuple[str, str]] = []
        jobs_needing_memory_incomplete: list[tuple[str, str, str]] = []
        any_running_remaining = False

        # Level 2 atomic queue transaction (never holds Level 4 grant lock inside!)
        with self._queue_transaction() as jobs:
            for job in jobs:
                if live_locked_job_id is not None and job.job_id == live_locked_job_id:
                    if job.status in ("running", "validating"):
                        any_running_remaining = True
                    continue

                if job.status not in ("running", "validating", "recoverable"):
                    if is_terminal_job_status(job.status):
                        jobs_needing_grant_revocation.append((job.job_id, f"recovery_cleanup_for_{job.status}_job"))
                    continue

                if job.status == "recoverable":
                    if job.requested_provider == "nvidia_nim" or not job.retry_eligible:
                        assert_valid_job_transition(job.status, "interrupted")
                        job.status = "interrupted"
                        job.retry_eligible = False
                        job.finished_at_utc = now.isoformat()
                        job.error_message = (
                            "External NVIDIA job interrupted; automatic retry prohibited and grant permanently revoked."
                        )
                        jobs_needing_grant_revocation.append((job.job_id, "interrupted_external_job_recovery"))
                        jobs_needing_memory_incomplete.append(
                            (job.job_id, "interrupted", "Crash recovery classified interrupted external job as incomplete.")
                        )
                        marked_interrupted_no_retry += 1
                    else:
                        assert_valid_job_transition(job.status, "queued")
                        job.status = "queued"
                        job.recovery_attempts += 1
                        job.started_at_utc = None
                        job.execution_owner_id = None
                        job.current_stage = None
                        job.current_agent = None
                        recovered_to_queue += 1
                    continue

                ref_ts_str = job.heartbeat_utc or job.started_at_utc
                ref_ts = datetime.fromisoformat(ref_ts_str.replace("Z", "+00:00")) if ref_ts_str else now
                age_s = (now - ref_ts).total_seconds()
                if not reclaimed_lock and age_s < stale_s:
                    any_running_remaining = True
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
                    assert_valid_job_transition(job.status, "interrupted")
                    job.status = "interrupted"
                    job.retry_eligible = False
                    job.finished_at_utc = now.isoformat()
                    job.error_message = (
                        "Interrupted during external NVIDIA inference; automatic retry prohibited and grant permanently revoked."
                    )
                    jobs_needing_grant_revocation.append((job.job_id, "interrupted_external_job_recovery"))
                    jobs_needing_memory_incomplete.append(
                        (job.job_id, "interrupted", "Crash recovery classified interrupted external job as incomplete.")
                    )
                    marked_interrupted_no_retry += 1
                    state.interrupted_job_count += 1
                elif job.recovery_attempts < job.max_local_retries:
                    assert_valid_job_transition(job.status, "recoverable")
                    job.status = "recoverable"
                    assert_valid_job_transition(job.status, "queued")
                    job.status = "queued"
                    job.recovery_attempts += 1
                    job.started_at_utc = None
                    job.execution_owner_id = None
                    job.current_stage = "recovered_pending_reclaim"
                    job.current_agent = None
                    job.error_message = (
                        f"Recovered from dead lock/interruption (attempt {job.recovery_attempts}/{job.max_local_retries}); requeued."
                    )
                    recovered_to_queue += 1
                else:
                    assert_valid_job_transition(job.status, "failed")
                    job.status = "failed"
                    job.retry_eligible = False
                    job.finished_at_utc = now.isoformat()
                    job.error_message = "Marked failed after exhausting local crash-recovery retry limit."
                    jobs_needing_memory_incomplete.append(
                        (job.job_id, "failed", "Crash recovery exhausted retry limit; partial records fenced incomplete.")
                    )
                    exhausted_failed += 1
                    state.failed_job_count += 1

        # Level 4: revoke grants after releasing Level 2 queue lock
        revoked_grants = 0
        for jid, rev_reason in jobs_needing_grant_revocation:
            revoked_grants += self.grant_store.revoke_grants_for_job(jid, reason=rev_reason)

        # Finalize incomplete partial memory records idempotently after releasing Level 2 queue lock
        if jobs_needing_memory_incomplete:
            mem_store = ResearchMemoryStore(self.storage)
            for jid, term_st, mem_reason in jobs_needing_memory_incomplete:
                try:
                    mem_store.finalize_cycle_memory(
                        experiment_id=jid,
                        terminal_status=term_st,
                        reason=mem_reason,
                    )
                except Exception:  # noqa: BLE001
                    pass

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
            if state.current_job_id and not any_running_remaining:
                state.current_job_id = None
                state.current_stage = None
                state.current_agent = None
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
    # Single-Job Claiming & Execution (Atomic Queue + Fencing + Wall-Clock Deadline)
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
        """Atomically claim and execute at most one queued job with fencing, terminal protection & hard deadlines."""
        try:
            recovery_summary = self.recover_stale_jobs_detailed(stale_after_seconds=stale_after_seconds)
        except CorruptedWorkerQueueError as q_err:
            return {
                "processed": False,
                "reason": f"Fail-closed: {q_err}",
                "corrupted_queue": True,
            }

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

        try:
            queued_snapshot = self.load_queue()
        except CorruptedWorkerQueueError as q_err:
            return {
                "processed": False,
                "reason": f"Fail-closed: {q_err}",
                "corrupted_queue": True,
                "recovery": recovery_summary,
            }

        candidate = next((j for j in queued_snapshot if j.status == "queued"), None)
        if candidate is None:
            self.update_heartbeat(stage="idle", agent=None)
            return {"processed": False, "reason": "Queue is empty.", "recovery": recovery_summary}

        job_id = candidate.job_id

        # Level 1 Lock: Acquire active-process-safe single-worker lock BEFORE claiming job
        try:
            lock_doc = self.acquire_worker_lock(job_id=job_id, stale_after_seconds=stale_after_seconds)
            owner_id = str(lock_doc["owner_id"])
        except (LockOwnershipError, RuntimeError) as lock_err:
            return {"processed": False, "reason": str(lock_err), "recovery": recovery_summary}

        hb_thread = LockHeartbeatThread(
            lock_manager=self.lock_manager,
            owner_id=owner_id,
            job_id=job_id,
            interval_seconds=heartbeat_interval_seconds,
        )
        hb_thread.start()

        reservation_id: str | None = None
        provider: NvidiaNimProvider | None = None
        resolved_grant_id: str | None = None
        grant_revocation_reason: str | None = None
        grant_terminal_status: Literal["consumed_completed", "revoked"] = "revoked"
        effective_provider = candidate.requested_provider
        exec_generation: int | None = None
        claimed_target: QueuedResearchJob = candidate
        local_stage_transitions: list[dict[str, Any]] = []
        last_stage: str | None = None
        last_agent: str | None = None
        last_completed_agents: list[str] = []
        partial_messages: list[Any] = []
        recomputed_fp: str = str(candidate.config_fingerprint or "")
        agent_name_to_role: dict[str, str] = {
            "market-analyst-agent": "market_analyst",
            "strategy-researcher-agent": "strategy_researcher",
            "risk-analyst-agent": "risk_analyst",
            "backtest-reviewer-agent": "backtest_reviewer",
            "research-coordinator-agent": "research_coordinator",
        }

        def _build_request_accounting() -> dict[str, Any]:
            b = provider.budget if provider is not None else None
            max_reqs = int(claimed_target.max_requests if effective_provider == "nvidia_nim" else 0)
            attempted = int(b.requests_attempted if b else 0)
            dispatched = int(b.requests_dispatched if b else 0)
            confirmed_resp = int(b.requests_confirmed_provider_response if b else 0)
            auth_tok_reqs = int(b.requests_with_authoritative_tokens if b else 0)
            unresolved = int(b.requests_unresolved if b else 0)
            rejected_pre = int(b.requests_rejected_before_dispatch if b else 0)
            never_attempted = max(0, max_reqs - attempted)
            return {
                "max_requests_authorized": max_reqs,
                "requests_attempted": attempted,
                "requests_dispatched": dispatched,
                "requests_confirmed_provider_response": confirmed_resp,
                "requests_with_authoritative_tokens": auth_tok_reqs,
                "requests_unresolved": unresolved,
                "requests_rejected_before_dispatch": rejected_pre,
                "requests_never_attempted": never_attempted,
                "confirmed_tokens": int(b.tokens_used if b else 0),
                "prompt_tokens_confirmed": int(b.prompt_tokens_used if b else 0),
                "completion_tokens_confirmed": int(b.completion_tokens_used if b else 0),
            }

        def _persist_partial_failure_report(
            *,
            terminal_status: str,
            failure_reason: str,
            failure_category: str,
            interrupted_role: str | None,
            request_accounting: dict[str, Any],
            extra_diagnostics: dict[str, Any] | None = None,
        ) -> tuple[str | None, list[str], dict[str, str]]:
            msg_dicts = [m.model_dump() if hasattr(m, "model_dump") else dict(m) for m in partial_messages]
            comp_roles, comp_details = derive_completed_agent_outcomes(
                msg_dicts,
                interrupted_agent_role=interrupted_role,
            )
            planner_snap = (
                provider.get_cycle_budget_planner().to_dict()
                if (provider is not None and provider.get_cycle_budget_planner() is not None)
                else None
            )
            schema_rejections = [
                {
                    "role": m.get("role"),
                    "fallback_category": m.get("fallback_category"),
                    "reason": str(m.get("fallback_reason") or "")[:240],
                }
                for m in msg_dicts
                if (not bool(m.get("schema_validation_passed", True)))
                or m.get("fallback_category") == "schema_validation_failed"
            ]
            partial_report_rel = Path("experiments") / f"{job_id}_partial_failure_report.json"
            report_doc = {
                "incomplete_failed_cycle": True,
                "research_completeness": "incomplete_failed_cycle",
                "evidence_digest_version": EVIDENCE_DIGEST_VERSION,
                "approved_or_validated_strategy": False,
                "job_id": job_id,
                "experiment_name": claimed_target.experiment_name,
                "config_fingerprint": recomputed_fp,
                "grant_id": resolved_grant_id,
                "terminal_status": terminal_status,
                "failure_category": failure_category,
                "failure_reason": failure_reason[:500],
                "execution_owner_id": owner_id,
                "execution_generation": exec_generation,
                "last_stage": last_stage,
                "last_agent": last_agent,
                "completed_agents": comp_roles,
                "agent_completion_details": comp_details,
                "schema_rejection_reasons": schema_rejections,
                "cycle_budget_plan": planner_snap,
                "request_accounting": request_accounting,
                "messages": msg_dicts,
                "stage_transitions": list(local_stage_transitions),
                "heartbeat_beats": hb_thread.beat_count,
                "diagnostics": extra_diagnostics or {},
                "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            saved_path_str: str | None = None
            try:
                rp_path = self.storage.atomic_write_json(partial_report_rel, report_doc, overwrite=True)
                saved_path_str = str(rp_path)
            except Exception:  # noqa: BLE001
                saved_path_str = None
            try:
                ResearchMemoryStore(self.storage).finalize_cycle_memory(
                    experiment_id=job_id,
                    terminal_status=terminal_status,
                    reason=f"Worker job [{job_id}] terminated with [{terminal_status}]: {failure_reason[:260]}",
                    authoritative_sources=[saved_path_str] if saved_path_str else [],
                )
            except Exception:  # noqa: BLE001
                pass
            return saved_path_str, comp_roles, comp_details

        def _append_transition(job_obj: QueuedResearchJob, stage_name: str, agent_name: str | None = None) -> None:
            entry = {
                "stage": stage_name,
                "agent": agent_name,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }
            job_obj.stage_transitions.append(entry)
            local_stage_transitions.append(entry)

        try:
            # Re-read fresh job state under Level 2 lock before validating
            fresh_jobs = self.load_queue()
            target = next((j for j in fresh_jobs if j.job_id == job_id), None)
            if target is None or target.status != "queued":
                return {
                    "processed": False,
                    "job_id": job_id,
                    "reason": f"Job [{job_id}] is no longer queued (status={target.status if target else 'missing'}).",
                    "recovery": recovery_summary,
                }
            claimed_target = target
            effective_provider = target.requested_provider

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
                end_utc=target.end_utc,
                cost_model_config=target.cost_model_config,
                risk_config=target.risk_config,
            )
            exec_man_fp: str | None = None
            exec_sub_fp: str | None = None
            if (
                target.evaluation_mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE
                or target.end_utc is not None
                or target.evaluation_manifest_fingerprint is not None
            ):
                df_pre = self.storage.read_parquet(safe_ds)
                _, _, _, _, pre_manifest = build_evaluation_manifest_and_slice(
                    df_pre,
                    symbol=target.symbol,
                    timeframe=target.timeframe,
                    evaluation_mode=target.evaluation_mode,
                    storage=self.storage,
                    dataset_id=target.dataset_id,
                    dataset_sha256=actual_sha,
                    end_utc=target.end_utc,
                    unlock_final_holdout=target.unlock_final_holdout,
                )
                exec_man_fp = str(pre_manifest["evaluation_manifest_fingerprint"])
                exec_sub_fp = str(pre_manifest["eligible_subset_fingerprint"])
                if target.evaluation_manifest_fingerprint and target.evaluation_manifest_fingerprint != exec_man_fp:
                    if authorized_grant_id or target.grant_id:
                        self.grant_store.revoke_grant(
                            str(authorized_grant_id or target.grant_id),
                            reason="unauthorized_configuration_change:evaluation_manifest_tampered",
                        )
                    raise ExternalGrantError(
                        "Immutable evaluation manifest fingerprint mismatch before execution; job cutoff, dataset, or exposure state changed."
                    )
                if target.eligible_subset_fingerprint and target.eligible_subset_fingerprint != exec_sub_fp:
                    if authorized_grant_id or target.grant_id:
                        self.grant_store.revoke_grant(
                            str(authorized_grant_id or target.grant_id),
                            reason="unauthorized_configuration_change:eligible_subset_tampered",
                        )
                    raise ExternalGrantError("Eligible subset fingerprint mismatch before execution.")

            recomputed_fp = compute_job_config_fingerprint(
                _job_config_dict(
                    target,
                    dataset_sha256=actual_sha,
                    evaluation_manifest_fingerprint=exec_man_fp,
                    eligible_subset_fingerprint=exec_sub_fp,
                )
            )
            if target.config_fingerprint and target.config_fingerprint != recomputed_fp:
                if authorized_grant_id or target.grant_id:
                    self.grant_store.revoke_grant(
                        str(authorized_grant_id or target.grant_id),
                        reason="unauthorized_configuration_change:job_tampered_after_enqueue",
                    )
                raise ExternalGrantError(
                    "Immutable job configuration fingerprint mismatch; job config was modified after enqueue."
                )

            # CHECKPOINT 1 (Before claiming an external job): Validate SingleJobExternalGrant!
            if effective_provider == "nvidia_nim":
                resolved_grant_id = authorized_grant_id or target.grant_id
                try:
                    self.grant_store.validate_grant(
                        grant_id=resolved_grant_id,
                        job_id=job_id,
                        config_fingerprint=recomputed_fp,
                        model=target.model_override or DEFAULT_NVIDIA_MODEL,
                        dataset_sha256=actual_sha,
                        provider="nvidia_nim",
                        require_remaining_requests=1,
                        require_remaining_tokens=1,
                        forbid_if_ever_started=True,
                        evaluation_manifest_fingerprint=exec_man_fp,
                        eligible_subset_fingerprint=exec_sub_fp,
                        end_utc=target.end_utc,
                    )
                except ExternalGrantError as grant_err:
                    err_msg = f"Blocked unauthorized external NVIDIA background job: {grant_err}"

                    def _mark_unauth(j: QueuedResearchJob) -> None:
                        j.status = "failed"
                        j.retry_eligible = False
                        j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                        j.error_message = err_msg

                    self.mutate_job_atomic(job_id, _mark_unauth, allow_terminal_audit=True)
                    state = self.load_state()
                    state.failed_job_count += 1
                    state.current_job_id = None
                    state.current_stage = None
                    state.current_agent = None
                    self.save_state(state)
                    return {
                        "processed": True,
                        "job_id": job_id,
                        "status": "failed",
                        "error": err_msg,
                        "recovery": recovery_summary,
                    }

            # Stage 1: Atomic Claim & Fencing Generation Assignment (Level 2)
            now_claim = datetime.now(timezone.utc).isoformat()

            def _claim_job(j: QueuedResearchJob) -> None:
                if j.status != "queued":
                    raise InvalidJobTransitionError(f"Job [{job_id}] changed to [{j.status}] before atomic claim.")
                j.status = "validating"
                j.execution_owner_id = owner_id
                j.execution_generation = int(j.execution_generation) + 1
                j.config_fingerprint = recomputed_fp
                j.current_stage = "validating_inputs_and_budgets"
                j.current_agent = None
                j.completed_agents = []
                j.started_at_utc = now_claim
                j.heartbeat_utc = now_claim
                _append_transition(j, "validating_inputs_and_budgets")

            claimed_target, claim_ok = self.mutate_job_atomic(job_id, _claim_job)
            if not claim_ok:
                return {
                    "processed": False,
                    "job_id": job_id,
                    "status": claimed_target.status,
                    "reason": f"Job [{job_id}] reached terminal state [{claimed_target.status}] before claim.",
                    "recovery": recovery_summary,
                }
            exec_generation = claimed_target.execution_generation
            last_stage = "validating_inputs_and_budgets"

            self.update_heartbeat(
                owner_id=owner_id,
                job_id=job_id,
                stage="validating_inputs_and_budgets",
                agent=None,
                completed_agents=[],
            )

            # CHECKPOINT 4 (Before reserving request & token budgets): Re-validate grant caps!
            req_need = claimed_target.max_requests if effective_provider == "nvidia_nim" else 0
            tok_need = claimed_target.token_budget if effective_provider == "nvidia_nim" else 0
            if effective_provider == "nvidia_nim" and resolved_grant_id is not None:
                self.grant_store.validate_grant(
                    grant_id=resolved_grant_id,
                    job_id=job_id,
                    config_fingerprint=recomputed_fp,
                    model=claimed_target.model_override or DEFAULT_NVIDIA_MODEL,
                    dataset_sha256=actual_sha,
                    provider="nvidia_nim",
                    require_remaining_requests=req_need,
                    require_remaining_tokens=tok_need,
                    forbid_if_ever_started=True,
                )

            # Level 3 Lock: Atomic global concurrency (=1) + shared daily budget reservation
            try:
                reservation = self.budget_ledger.reserve_job_budget(
                    source="background_worker",
                    job_id=job_id,
                    requests_needed=req_need,
                    tokens_needed=tok_need,
                    enforce_min_interval=enforce_min_interval,
                    owner_id=owner_id,
                )
                reservation_id = reservation.reservation_id
            except ConcurrencyLimitExceededError as conc_err:
                def _requeue_conc(j: QueuedResearchJob) -> None:
                    j.status = "queued"
                    j.execution_owner_id = None
                    j.started_at_utc = None
                    j.current_stage = None

                self.mutate_job_atomic(
                    job_id,
                    _requeue_conc,
                    expected_owner_id=owner_id,
                    expected_generation=exec_generation,
                    allow_terminal_audit=True,
                    late_event_label="concurrency_requeue_skipped_terminal",
                )
                return {
                    "processed": False,
                    "job_id": job_id,
                    "status": "queued",
                    "concurrency_blocked": True,
                    "reason": str(conc_err),
                    "recovery": recovery_summary,
                }
            except EmergencyStopActiveError as estop_err:
                grant_revocation_reason = "emergency_stop_during_validation"

                def _pause_estop(j: QueuedResearchJob) -> None:
                    j.status = "paused"
                    j.error_message = str(estop_err)

                updated_e, _ = self.mutate_job_atomic(
                    job_id,
                    _pause_estop,
                    expected_owner_id=owner_id,
                    expected_generation=exec_generation,
                    allow_terminal_audit=True,
                    late_event_label="estop_during_validation_preserved_terminal",
                )
                state = self.load_state()
                state.status = "emergency_stopped"
                state.enabled = False
                state.current_job_id = None
                self.save_state(state)
                return {
                    "processed": False,
                    "job_id": job_id,
                    "status": updated_e.status,
                    "reason": str(estop_err),
                    "recovery": recovery_summary,
                }
            except BudgetLimitExceededError as bud_err:
                grant_revocation_reason = "shared_budget_exhausted"

                def _mark_bud(j: QueuedResearchJob) -> None:
                    j.status = "budget_exhausted"
                    j.retry_eligible = False
                    j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                    j.error_message = str(bud_err)

                updated_b, _ = self.mutate_job_atomic(
                    job_id,
                    _mark_bud,
                    expected_owner_id=owner_id,
                    expected_generation=exec_generation,
                    allow_terminal_audit=True,
                    late_event_label="budget_exhausted_preserved_terminal",
                )
                state = self.load_state()
                state.status = "paused"
                state.current_job_id = None
                state.current_stage = "budget_exhausted"
                self.save_state(state)
                return {
                    "processed": True,
                    "job_id": job_id,
                    "status": updated_b.status,
                    "error": str(bud_err),
                    "recovery": recovery_summary,
                }

            # CHECKPOINT 3 (Before initializing provider): Re-validate grant & mark ever_started=True (non-reusable!)
            if effective_provider == "nvidia_nim" and resolved_grant_id is not None:
                self.grant_store.validate_grant(
                    grant_id=resolved_grant_id,
                    job_id=job_id,
                    config_fingerprint=recomputed_fp,
                    model=claimed_target.model_override or DEFAULT_NVIDIA_MODEL,
                    dataset_sha256=actual_sha,
                    provider="nvidia_nim",
                    require_remaining_requests=1,
                    require_remaining_tokens=1,
                    forbid_if_ever_started=True,
                )
                self.grant_store.mark_started(resolved_grant_id, job_id=job_id)

            # Stage 2: Atomic Transition validating -> running (aborts immediately if cancelled on disk!)
            def _mark_running(j: QueuedResearchJob) -> None:
                j.status = "running"
                j.current_stage = "loading_dataset"
                _append_transition(j, "loading_dataset")

            running_job, run_applied = self.mutate_job_atomic(
                job_id,
                _mark_running,
                expected_owner_id=owner_id,
                expected_generation=exec_generation,
                allow_terminal_audit=True,
                late_event_label="start_aborted_already_terminal",
            )
            if not run_applied:
                raise ExperimentCancelledError(
                    f"Job [{job_id}] reached terminal state [{running_job.status}] before entering running stage."
                )
            last_stage = "loading_dataset"
            self.update_heartbeat(
                owner_id=owner_id,
                job_id=job_id,
                stage="loading_dataset",
                agent=None,
                completed_agents=[],
            )

            df = self.storage.read_parquet(claimed_target.dataset_path)
            memory = ResearchMemoryStore(self.storage)

            nim_cfg = NvidiaNimConfig.from_env(
                allow_external_transmission=(effective_provider == "nvidia_nim" and resolved_grant_id is not None),
                model_override=claimed_target.model_override,
                max_requests_per_cycle=claimed_target.max_requests,
                token_budget_per_cycle=claimed_target.token_budget,
                max_completion_tokens=claimed_target.max_completion_tokens,
                reasoning_mode=claimed_target.reasoning_mode,
            )
            nim_cfg.timeout_seconds = float(claimed_target.timeout_seconds)
            nim_cfg.experiment_deadline_seconds = float(claimed_target.deadline_seconds)
            nim_cfg.max_retries = 1  # Zero automatic external retries in background worker!
            if effective_provider == "nvidia_nim" and resolved_grant_id is not None:
                nim_cfg.enabled = True

            if nim_provider is not None:
                provider = nim_provider
                if effective_provider == "nvidia_nim":
                    if provider._budget_ledger is None:
                        provider._budget_ledger = self.budget_ledger
                    if provider._budget_job_id is None:
                        provider._budget_job_id = job_id
                    provider._budget_source = "background_worker"
                    if provider._grant_store is None and resolved_grant_id is not None:
                        provider._grant_store = self.grant_store
                        provider._grant_id = resolved_grant_id
                        provider._grant_job_id = job_id
                        provider._grant_config_fingerprint = recomputed_fp
                        provider._grant_dataset_sha256 = actual_sha
            else:
                provider = NvidiaNimProvider(
                    config=nim_cfg,
                    storage=self.storage,
                    rng_seed=claimed_target.random_seed,
                    budget_ledger=self.budget_ledger if effective_provider == "nvidia_nim" else None,
                    budget_job_id=job_id,
                    budget_source="background_worker",
                    grant_store=self.grant_store if effective_provider == "nvidia_nim" else None,
                    grant_id=resolved_grant_id,
                    grant_job_id=job_id,
                    grant_config_fingerprint=recomputed_fp,
                    grant_dataset_sha256=actual_sha,
                )

            coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=provider)

            def _on_stage(stage_name: str, agent_name: str | None, done_agents: list[str]) -> None:
                nonlocal last_stage, last_agent, last_completed_agents
                hb = self.update_heartbeat(
                    owner_id=owner_id,
                    job_id=job_id,
                    stage=stage_name,
                    agent=agent_name,
                    completed_agents=done_agents,
                )
                last_stage = stage_name
                last_agent = agent_name
                last_completed_agents = list(done_agents)

                def _stage_mut(j: QueuedResearchJob) -> None:
                    j.current_stage = stage_name
                    j.current_agent = agent_name
                    j.completed_agents = list(done_agents)
                    j.heartbeat_utc = hb
                    _append_transition(j, stage_name, agent_name)

                # Atomic fenced update: if cancelled/interrupted concurrently, preserves terminal state & raises!
                j_after, applied = self.mutate_job_atomic(
                    job_id,
                    _stage_mut,
                    expected_owner_id=owner_id,
                    expected_generation=exec_generation,
                    allow_terminal_audit=True,
                    late_event_label="late_stage_callback_blocked",
                    late_event_details={"stage": stage_name, "agent": agent_name},
                )
                if not applied:
                    raise ExperimentCancelledError(
                        f"Job [{job_id}] reached terminal state [{j_after.status}] before stage [{stage_name}]."
                    )

            def _should_cancel() -> bool:
                cur_state = self.load_state()
                cur_snap = self.budget_ledger.snapshot()
                if cur_state.emergency_stop or cur_snap.get("emergency_stop") or cur_snap.get("corrupted"):
                    return True
                cur_jobs = self.load_queue()
                me = next((x for x in cur_jobs if x.job_id == job_id), None)
                return bool(me is not None and is_terminal_job_status(me.status))

            output = coordinator.run_cycle(
                df,
                symbol=claimed_target.symbol,
                timeframe=claimed_target.timeframe,
                dataset_ref=claimed_target.dataset_path,
                dataset_id=claimed_target.dataset_id,
                dataset_sha256=actual_sha,
                experiment_id=job_id,
                seed=claimed_target.random_seed,
                requested_provider=effective_provider,  # type: ignore[arg-type]
                model_override=claimed_target.model_override,
                strategy_override=claimed_target.strategy_override,
                pinned_params=claimed_target.pinned_params,
                initial_equity=claimed_target.initial_equity,
                fixed_lots=claimed_target.fixed_lots,
                cost_model_config=claimed_target.cost_model_config or None,
                risk_config=claimed_target.risk_config or None,
                max_rounds=claimed_target.max_rounds,
                evaluation_mode=claimed_target.evaluation_mode,  # type: ignore[arg-type]
                end_utc=claimed_target.end_utc,
                expected_manifest_fingerprint=claimed_target.evaluation_manifest_fingerprint,
                unlock_final_holdout=claimed_target.unlock_final_holdout,
                experiment_deadline_seconds=float(claimed_target.deadline_seconds),
                cancel_check=_should_cancel,
                stage_callback=_on_stage,
                partial_collector=partial_messages,
                storage=self.storage,
                save_artifacts=True,
                reconsideration_reason=claimed_target.reconsideration_reason,
            )

            # Finalize resource accounting FIRST (strictly separate from job-state finalization!)
            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            api_u = output.get("api_usage") or {}
            is_degraded = bool(output.get("degraded", False))
            finished_iso = datetime.now(timezone.utc).isoformat()
            report_rel = Path("experiments") / f"{job_id}_worker_report.json"

            derived_completed_agents, derived_completion_details = derive_completed_agent_outcomes(
                output.get("messages") or []
            )

            # Check on-disk authoritative status atomically BEFORE saving final completion!
            schema_rej_completed = [
                {
                    "role": m.get("role"),
                    "fallback_category": m.get("fallback_category"),
                    "reason": str(m.get("fallback_reason") or "")[:240],
                }
                for m in (output.get("messages") or [])
                if isinstance(m, dict)
                and (
                    (not bool(m.get("schema_validation_passed", True)))
                    or m.get("fallback_category") == "schema_validation_failed"
                )
            ]
            proposed_summary = {
                "experiment_name": claimed_target.experiment_name,
                "config_fingerprint": recomputed_fp,
                "grant_id": resolved_grant_id,
                "evidence_digest_version": output.get("evidence_digest_version", EVIDENCE_DIGEST_VERSION),
                "cycle_budget_plan": output.get("cycle_budget_plan"),
                "research_completeness": output.get(
                    "research_completeness",
                    "completed_degraded_cycle" if is_degraded else "completed_cycle",
                ),
                "schema_rejection_reasons": schema_rej_completed,
                "cycle_status": output.get("cycle_status", "completed"),
                "degraded": is_degraded,
                "degraded_reason": output.get("degraded_reason"),
                "evaluation_mode": claimed_target.evaluation_mode,
                "exclusive_cutoff_utc": claimed_target.end_utc,
                "evaluation_manifest_fingerprint": (output.get("evaluation_manifest") or {}).get("evaluation_manifest_fingerprint"),
                "eligible_subset_fingerprint": (output.get("evaluation_manifest") or {}).get("eligible_subset_fingerprint"),
                "eligible_bar_count": (output.get("evaluation_manifest") or {}).get("eligible_bar_count"),
                "excluded_tail_bar_count": (output.get("evaluation_manifest") or {}).get("excluded_tail_bar_count"),
                "protected_holdout_locked": (output.get("evaluation_manifest") or {}).get("protected_holdout_locked", True),
                "parameters_pinned": claimed_target.pinned_params is not None,
                "completed_agents": list(derived_completed_agents),
                "agent_completion_details": dict(derived_completion_details),
                "agent_execution_summary": output.get("agent_execution_summary"),
                "evidence_validation_summary": output.get("evidence_validation_summary"),
                "failure_categories": output.get("failure_categories", []),
                "research_status": output.get("research_status"),
                "net_profit": output["backtest_summary"]["metrics"]["net_profit"],
                "max_drawdown_pct": output["backtest_summary"]["metrics"]["max_drawdown_pct"],
                "trade_count": output["backtest_summary"]["metrics"]["trade_count"],
                "multi_year_summary": (
                    {
                        "combined_span_years": (output.get("multi_year_report") or {}).get("combined_training_and_validation", {}).get("span_years"),
                        "combined_annualized_return_pct": (output.get("multi_year_report") or {}).get("combined_training_and_validation", {}).get("annualized_return_pct"),
                        "combined_annualized_volatility_pct": (output.get("multi_year_report") or {}).get("combined_training_and_validation", {}).get("annualized_volatility_pct"),
                        "standalone_training_net_usd": (output.get("multi_year_report") or {}).get("standalone_training", {}).get("net_profit_usd"),
                        "standalone_validation_net_usd": (output.get("multi_year_report") or {}).get("standalone_validation", {}).get("net_profit_usd"),
                        "validation_benchmark_net_usd": (output.get("multi_year_report") or {}).get("validation_benchmark", {}).get("net_profit_usd"),
                    }
                    if output.get("multi_year_report")
                    else None
                ),
                "api_usage": api_u,
                "heartbeat_beats": hb_thread.beat_count,
            }

            report_path_str: str | None = None

            def _complete_mut(j: QueuedResearchJob) -> None:
                nonlocal report_path_str
                rp = self.storage.atomic_write_json(report_rel, output, overwrite=True)
                report_path_str = str(rp)
                j.status = "completed_degraded" if is_degraded else "completed"
                j.finished_at_utc = finished_iso
                j.current_stage = "completed"
                j.current_agent = None
                j.completed_agents = list(derived_completed_agents)
                j.agent_completion_details = dict(derived_completion_details)
                j.result_persisted = True
                j.report_path = report_path_str
                j.result_summary = proposed_summary
                _append_transition(j, "completed")

            final_job, completed_applied = self.mutate_job_atomic(
                job_id,
                _complete_mut,
                expected_owner_id=owner_id,
                expected_generation=exec_generation,
                allow_terminal_audit=True,
                late_event_label="late_completion_blocked_terminal_preserved",
                late_event_details={
                    "late_cycle_status": output.get("cycle_status"),
                    "late_api_requests_used": int(api_u.get("requests_used", 0)),
                    "late_api_tokens_used": int(api_u.get("tokens_used", 0)),
                },
            )

            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=completed_applied,
                actual_requests=int(api_u.get("requests_used", 0)),
                actual_tokens=int(api_u.get("tokens_used", 0)),
                requests_already_reconciled_per_call=per_call_reconciled,
                record_failure_streak=False,
            )
            reservation_id = None

            if not completed_applied:
                try:
                    ResearchMemoryStore(self.storage).finalize_cycle_memory(
                        experiment_id=job_id,
                        terminal_status=final_job.status,
                        reason=f"Late completion blocked after authoritative terminal status [{final_job.status}].",
                    )
                except Exception:  # noqa: BLE001
                    pass
                # Authoritative terminal state (e.g. cancelled/interrupted) was preserved!
                # Retain late output only as a separate audit file; NEVER promote to completed!
                late_audit_path = self.storage.atomic_write_json(
                    Path("experiments") / f"{job_id}_late_arrival_audit.json",
                    {
                        "authoritative_status": final_job.status,
                        "note": "Worker cycle returned after job was already finalized as terminal; outcome NOT promoted.",
                        "api_usage": api_u,
                        "messages_count": len(output.get("messages") or []),
                        "recorded_at_utc": finished_iso,
                    },
                    overwrite=True,
                )
                grant_terminal_status = "revoked"
                grant_revocation_reason = f"late_completion_discarded_after_{final_job.status}"
                state = self.load_state()
                state.current_job_id = None
                state.current_stage = None
                state.current_agent = None
                state.completed_agents = []
                self.save_state(state)
                return {
                    "processed": True,
                    "job_id": job_id,
                    "status": final_job.status,
                    "terminal_state_preserved": True,
                    "late_audit_path": str(late_audit_path),
                    "recovery": recovery_summary,
                }

            if is_degraded:
                grant_terminal_status = "revoked"
                grant_revocation_reason = "job_completed_degraded"
            else:
                grant_terminal_status = "consumed_completed"
                grant_revocation_reason = "job_completed"

            state = self.load_state()
            state.session_completed_count += 1
            state.last_successful_cycle_utc = finished_iso
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            state.completed_agents = []
            if state.shutdown_requested:
                state.enabled = False
                state.status = "stopped"
                state.shutdown_requested = False
            self.save_state(state)

            return {
                "processed": True,
                "job_id": job_id,
                "status": final_job.status,
                "report_path": report_path_str,
                "result_summary": final_job.result_summary,
                "stage_transitions": list(final_job.stage_transitions),
                "heartbeat_beats": hb_thread.beat_count,
                "recovery": recovery_summary,
            }
        except ExperimentDeadlineExceededError as dl_exc:
            finished_iso = datetime.now(timezone.utc).isoformat()
            grant_revocation_reason = "deadline_exceeded"
            interrupted_role = agent_name_to_role.get(str(last_agent or ""))
            req_acct = _build_request_accounting()
            partial_report_path, comp_roles, partial_details = _persist_partial_failure_report(
                terminal_status="interrupted",
                failure_reason=str(dl_exc),
                failure_category="overall_wall_clock_deadline",
                interrupted_role=interrupted_role,
                request_accounting=req_acct,
                extra_diagnostics={
                    "request_id": getattr(dl_exc, "request_id", None),
                    "transport_failure_type": getattr(dl_exc, "transport_failure_type", None),
                },
            )
            partial = {
                "interrupted_by": "overall_wall_clock_deadline",
                "last_stage": last_stage,
                "last_agent": last_agent,
                "completed_agents": list(comp_roles),
                "agent_completion_details": partial_details,
                "request_accounting": req_acct,
                "confirmed_requests_before_deadline": req_acct["requests_confirmed_provider_response"],
                "confirmed_tokens_before_deadline": req_acct["confirmed_tokens"],
                "partial_report_path": partial_report_path,
            }

            def _mark_deadline(j: QueuedResearchJob) -> None:
                j.status = "interrupted"
                j.deadline_exceeded = True
                j.retry_eligible = False
                j.finished_at_utc = finished_iso
                j.completed_agents = list(comp_roles)
                j.agent_completion_details = dict(partial_details)
                j.error_message = str(dl_exc)[:400]
                j.partial_evidence = partial

            final_dl, _ = self.mutate_job_atomic(
                job_id,
                _mark_deadline,
                expected_owner_id=owner_id,
                expected_generation=exec_generation,
                allow_terminal_audit=True,
                late_event_label="deadline_handler_preserved_terminal",
                late_event_details={"error": str(dl_exc)[:240]},
            )
            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                actual_requests=req_acct["requests_confirmed_provider_response"],
                actual_tokens=req_acct["confirmed_tokens"],
                requests_already_reconciled_per_call=per_call_reconciled,
                record_failure_streak=False,
            )
            reservation_id = None
            state = self.load_state()
            state.interrupted_job_count += 1
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            state.completed_agents = []
            self.save_state(state)
            return {
                "processed": True,
                "job_id": job_id,
                "status": final_dl.status,
                "deadline_exceeded": True,
                "partial_report_path": partial_report_path,
                "error": str(dl_exc)[:400],
                "recovery": recovery_summary,
            }
        except (ExperimentCancelledError, EmergencyStopActiveError) as cancel_exc:
            estop_now = bool(self.budget_ledger.snapshot().get("emergency_stop", False))
            finished_iso = datetime.now(timezone.utc).isoformat()
            grant_revocation_reason = "emergency_stop_interrupt" if estop_now else "job_cancelled"
            interrupted_role = agent_name_to_role.get(str(last_agent or ""))
            req_acct = _build_request_accounting()
            term_st = "interrupted" if estop_now else "cancelled"
            partial_report_path, comp_roles, partial_details = _persist_partial_failure_report(
                terminal_status=term_st,
                failure_reason=str(cancel_exc),
                failure_category="emergency_stop" if estop_now else "operator_cancel",
                interrupted_role=interrupted_role,
                request_accounting=req_acct,
            )
            partial = {
                "last_stage": last_stage,
                "last_agent": last_agent,
                "completed_agents": list(comp_roles),
                "agent_completion_details": partial_details,
                "request_accounting": req_acct,
                "confirmed_requests_before_interrupt": req_acct["requests_confirmed_provider_response"],
                "confirmed_tokens_before_interrupt": req_acct["confirmed_tokens"],
                "partial_report_path": partial_report_path,
            }

            def _mark_cancel(j: QueuedResearchJob) -> None:
                j.status = term_st
                j.retry_eligible = False
                j.finished_at_utc = finished_iso
                j.completed_agents = list(comp_roles)
                j.agent_completion_details = dict(partial_details)
                j.error_message = str(cancel_exc)[:400]
                j.partial_evidence = partial

            final_c, _ = self.mutate_job_atomic(
                job_id,
                _mark_cancel,
                expected_owner_id=owner_id,
                expected_generation=exec_generation,
                allow_terminal_audit=True,
                late_event_label="cancel_handler_preserved_terminal",
                late_event_details={"error": str(cancel_exc)[:240]},
            )
            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            self.budget_ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                actual_requests=req_acct["requests_confirmed_provider_response"],
                actual_tokens=req_acct["confirmed_tokens"],
                requests_already_reconciled_per_call=per_call_reconciled,
                record_failure_streak=False,
            )
            reservation_id = None
            state = self.load_state()
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            state.completed_agents = []
            if estop_now:
                state.status = "emergency_stopped"
                state.enabled = False
                state.emergency_stop = True
            self.save_state(state)
            return {
                "processed": True,
                "job_id": job_id,
                "status": final_c.status,
                "partial_report_path": partial_report_path,
                "error": final_c.error_message or str(cancel_exc),
                "recovery": recovery_summary,
            }
        except Exception as exc:  # noqa: BLE001
            finished_iso = datetime.now(timezone.utc).isoformat()
            is_grant_revoked_post = isinstance(exc, ExternalGrantRevokedAfterDispatchError)
            is_budget_exh = (
                is_grant_revoked_post and getattr(exc, "error_category", None) == "budget_exhausted"
            ) or isinstance(exc, BudgetLimitExceededError)
            grant_revocation_reason = (
                f"post_dispatch_revoked:{getattr(exc, 'error_category', 'error')}"
                if is_grant_revoked_post
                else f"job_failed:{type(exc).__name__}"
            )
            interrupted_role = agent_name_to_role.get(str(last_agent or ""))
            req_acct = _build_request_accounting()
            target_status = "budget_exhausted" if is_budget_exh else "failed"
            extra_diag = (
                {
                    "grant_id": exc.grant_id,
                    "request_id": exc.request_id,
                    "error_category": exc.error_category,
                    "transport_failure_type": exc.transport_failure_type,
                    "latency_ms": exc.latency_ms,
                    "reserved_tokens": exc.reserved_tokens,
                    "terminated_immediately_after_revocation": True,
                }
                if is_grant_revoked_post
                else {"exception_type": type(exc).__name__}
            )
            partial_report_path, comp_roles, partial_details = _persist_partial_failure_report(
                terminal_status=target_status,
                failure_reason=str(exc),
                failure_category=getattr(exc, "error_category", type(exc).__name__),
                interrupted_role=interrupted_role,
                request_accounting=req_acct,
                extra_diagnostics=extra_diag,
            )
            partial = {
                "last_stage": last_stage,
                "last_agent": last_agent,
                "completed_agents": list(comp_roles),
                "agent_completion_details": partial_details,
                "evidence_digest_version": EVIDENCE_DIGEST_VERSION,
                "research_completeness": "incomplete_failed_cycle",
                "cycle_budget_plan": (
                    provider.get_cycle_budget_planner().to_dict()
                    if (provider is not None and provider.get_cycle_budget_planner() is not None)
                    else None
                ),
                "request_accounting": req_acct,
                "confirmed_requests_before_failure": req_acct["requests_confirmed_provider_response"],
                "confirmed_tokens_before_failure": req_acct["confirmed_tokens"],
                "partial_report_path": partial_report_path,
                "diagnostics": extra_diag,
            }

            def _mark_fail(j: QueuedResearchJob) -> None:
                j.status = target_status
                j.retry_eligible = False if effective_provider == "nvidia_nim" else j.retry_eligible
                j.finished_at_utc = finished_iso
                j.completed_agents = list(comp_roles)
                j.agent_completion_details = dict(partial_details)
                j.error_message = str(exc)[:400]
                j.partial_evidence = partial

            try:
                final_f, applied_fail = self.mutate_job_atomic(
                    job_id,
                    _mark_fail,
                    expected_owner_id=owner_id if exec_generation is not None else None,
                    expected_generation=exec_generation,
                    allow_terminal_audit=True,
                    late_event_label="late_exception_blocked_terminal_preserved",
                    late_event_details={"exception": type(exc).__name__, "message": str(exc)[:240]},
                )
                out_status = final_f.status
            except Exception:  # noqa: BLE001
                applied_fail = False
                out_status = target_status

            per_call_reconciled = bool(
                effective_provider == "nvidia_nim"
                and provider is not None
                and provider._budget_ledger is self.budget_ledger
            )
            try:
                self.budget_ledger.commit_job_outcome(
                    reservation_id=reservation_id,
                    succeeded=False,
                    actual_requests=req_acct["requests_confirmed_provider_response"],
                    actual_tokens=req_acct["confirmed_tokens"],
                    requests_already_reconciled_per_call=per_call_reconciled,
                    record_failure_streak=applied_fail,
                )
            except Exception:  # noqa: BLE001
                pass
            reservation_id = None
            state = self.load_state()
            if applied_fail:
                state.failed_job_count += 1
            state.current_job_id = None
            state.current_stage = None
            state.current_agent = None
            state.completed_agents = []
            snap = self.budget_ledger.snapshot()
            if snap.get("healthy") and snap["consecutive_failures"] >= snap["policy"]["max_consecutive_failures"]:
                state.status = "paused"
                state.enabled = False
            self.save_state(state)
            return {
                "processed": True,
                "job_id": job_id,
                "status": out_status,
                "partial_report_path": partial_report_path,
                "request_accounting": req_acct,
                "error": str(exc)[:400],
                "recovery": recovery_summary,
            }
        finally:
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
            hb_thread.stop()
            self.lock_manager.release(owner_id)

    def status_snapshot(self) -> dict[str, Any]:
        """Return authoritative live worker, owner-verified lock, grant, budget, storage, memory & registry telemetry."""
        state = self.load_state()
        queue_healthy = True
        queue_error: str | None = None
        try:
            jobs = self.load_queue()
        except CorruptedWorkerQueueError as exc:
            jobs = []
            queue_healthy = False
            queue_error = str(exc)

        budget_snap = self.budget_ledger.snapshot()
        grant_snap = self.grant_store.snapshot()
        reg_summary = self.registry.summarize()
        lib_report = self.market_library.coverage_report()
        mem_store = ResearchMemoryStore(self.storage)
        mem_entries = mem_store.read_all()
        mem_corrections = mem_store.load_corrections()
        mem_finalizations = mem_store.load_cycle_finalizations()

        incomplete_overlays_by_job: dict[str, int] = {}
        for corr in mem_corrections:
            if corr.correction_type == "incomplete_failed_cycle" and corr.target_experiment_id:
                incomplete_overlays_by_job[corr.target_experiment_id] = (
                    incomplete_overlays_by_job.get(corr.target_experiment_id, 0) + 1
                )

        counts_by_status: dict[str, int] = {}
        for j in jobs:
            counts_by_status[j.status] = counts_by_status.get(j.status, 0) + 1

        holdout_warnings: list[str] = []
        for ov in lib_report.get("cross_dataset_overlaps", []):
            holdout_warnings.append(str(ov.get("warning")))
        for short_key in lib_report.get("short_window_under_180d", []):
            holdout_warnings.append(f"Dataset coverage under 180 days: {short_key} (insufficient for multi-year claims).")

        enriched_recent_jobs: list[dict[str, Any]] = []
        for j in reversed(jobs[-15:]):
            jd = asdict(j)
            rs = jd.get("result_summary") if isinstance(jd.get("result_summary"), dict) else {}
            pe = jd.get("partial_evidence") if isinstance(jd.get("partial_evidence"), dict) else {}
            fin = mem_finalizations.get(j.job_id) or {}
            if j.status == "completed":
                completeness = rs.get("research_completeness") or "completed_cycle"
            elif j.status == "completed_degraded":
                completeness = rs.get("research_completeness") or "completed_degraded_cycle"
            elif j.status in ("failed", "budget_exhausted", "interrupted", "cancelled"):
                completeness = fin.get("research_completeness") or pe.get("research_completeness") or "incomplete_failed_cycle"
            elif j.status in ("running", "validating"):
                completeness = "provisional_in_progress"
            else:
                completeness = "queued_pending"

            schema_rejections = rs.get("schema_rejection_reasons") or pe.get("schema_rejection_reasons")
            if schema_rejections is None and isinstance(pe.get("partial_report_path"), str):
                try:
                    prp = self.storage.resolve_safe_path(pe["partial_report_path"])
                    if prp.is_file():
                        pdoc = json.loads(prp.read_text(encoding="utf-8"))
                        schema_rejections = pdoc.get("schema_rejection_reasons") or [
                            {
                                "role": m.get("role"),
                                "fallback_category": m.get("fallback_category"),
                                "reason": str(m.get("fallback_reason") or "")[:240],
                            }
                            for m in (pdoc.get("messages") or [])
                            if isinstance(m, dict)
                            and (
                                (not bool(m.get("schema_validation_passed", True)))
                                or m.get("fallback_category") == "schema_validation_failed"
                            )
                        ]
                except Exception:  # noqa: BLE001
                    schema_rejections = []

            jd["evidence_digest_version"] = (
                rs.get("evidence_digest_version") or pe.get("evidence_digest_version")
            )
            jd["cycle_budget_plan"] = rs.get("cycle_budget_plan") or pe.get("cycle_budget_plan")
            jd["research_completeness"] = completeness
            jd["partial_cycle_memory_overlays_count"] = incomplete_overlays_by_job.get(j.job_id, 0)
            jd["partial_cycle_memory_classification"] = (
                "incomplete_failed_cycle (retrieval_eligible=false)"
                if incomplete_overlays_by_job.get(j.job_id, 0) > 0
                else (fin.get("final_state") or "standard")
            )
            jd["schema_rejection_reasons"] = schema_rejections or []
            enriched_recent_jobs.append(jd)

        return {
            "state": asdict(state),
            "queue_healthy": queue_healthy,
            "queue_corrupted": not queue_healthy,
            "queue_error": queue_error,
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
            "recent_jobs": enriched_recent_jobs,
            "budget": budget_snap,
            "memory_growth": {
                "total_memory_entries": len(mem_entries),
                "total_correction_overlays": len(mem_corrections),
                "incomplete_failed_cycle_overlays": sum(
                    1 for c in mem_corrections if c.correction_type == "incomplete_failed_cycle"
                ),
                "ineligible_memory_entries": len(
                    {c.target_entry_id for c in mem_corrections if not c.retrieval_eligible}
                ),
                "finalized_incomplete_cycles": sum(
                    1 for f in mem_finalizations.values() if f.get("final_state") == "finalized_incomplete"
                ),
                "evidence_digest_version": EVIDENCE_DIGEST_VERSION,
                "cycle_budget_targets": {
                    "cycle_cap_tokens": 12000,
                    "nominal_target_input_tokens": NOMINAL_TARGET_INPUT_TOTAL,
                    "nominal_target_completion_tokens": NOMINAL_TARGET_COMPLETION_TOTAL,
                    "nominal_target_total_tokens": NOMINAL_TARGET_CYCLE_TOTAL,
                    "nominal_safety_margin_tokens": 12000 - NOMINAL_TARGET_CYCLE_TOTAL,
                    "agents": [
                        {
                            "role": r,
                            "target_input": DEFAULT_AGENT_BUDGET_TARGETS[r].target_input_tokens,
                            "target_completion": DEFAULT_AGENT_BUDGET_TARGETS[r].target_completion_tokens,
                            "max_completion_cap": DEFAULT_AGENT_BUDGET_TARGETS[r].default_max_completion_tokens,
                        }
                        for r in AGENT_SEQUENCE
                    ],
                },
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
