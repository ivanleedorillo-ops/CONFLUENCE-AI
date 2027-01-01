"""Centralized, crash-safe, atomically locked global concurrency & shared budget ledger (V1.4.1b).

NON-NEGOTIABLE INVARIANTS:
  - Single authoritative global concurrency gate (`max_concurrent_experiments = 1`) shared across
    manual AI Experimentation Lab runs, background worker jobs, CLI executions, and Laravel jobs.
  - Lock acquisition hierarchy: Level 3 (after Level 1 worker.lock and Level 2 .worker_queue.lock,
    before Level 4 .external_grant.lock).
  - Explicitly distinguishes:
      available budget | reserved budget | confirmed actual consumption |
      unresolved potential consumption | released unused reservations |
      reconciled late responses | detected budget violations | integrity warnings.
  - Tracks every external request with a unique `request_id` persisted BEFORE HTTP dispatch.
  - Interrupted/crashed requests move to `unresolved_requests` (NEVER assumed 0 tokens, NEVER auto-released).
  - Late authoritative responses for requests in `unresolved_requests` reconcile cleanly into confirmed usage
    (deduplicated by `request_id`, zero double-counting, releasing only genuinely unused allowance, and
    flagging conflicting duplicates with integrity warnings without silently mutating confirmed totals).
  - Historical `logs/nim_usage_telemetry.json` consumption is reconciled idempotently (exactly once per UTC day;
    zero double-counting; original telemetry file untouched).
  - Corrupted ledger files FAIL CLOSED (`CorruptedBudgetLedgerError`) rather than silently resetting budgets to zero!
  - Cross-midnight accounting policy: every request is charged strictly to its originating `day_utc` recorded
    at dispatch (`begin_external_request`); UTC day rollover never double-charges across two days and never
    erases prior unresolved entries.
"""

from __future__ import annotations

import json
import os
import socket
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from agents.external_request_policy import (
    ExternalRequestCategory,
    RequestLifecycleState,
    normalize_request_category,
)
from agents.process_lock import (
    get_current_process_identity,
    get_process_creation_time,
    verify_process_ownership,
)
from engine.storage import ResearchStorage

LEDGER_SCHEMA_VERSION_ID = "shared-external-budget-ledger-v2"


class BudgetLimitExceededError(RuntimeError):
    """Raised when a shared scheduling, storage, consecutive-failure, or API budget limit blocks execution."""


class ConcurrencyLimitExceededError(RuntimeError):
    """Raised when the global concurrency gate (`max_concurrent_experiments = 1`) is already occupied."""


class EmergencyStopActiveError(RuntimeError):
    """Raised when the emergency stop flag is active and blocks all new research execution."""


class CorruptedBudgetLedgerError(RuntimeError):
    """Raised when the shared budget ledger file is unreadable or structurally invalid (fail-closed)."""


@dataclass
class BudgetPolicy:
    """Safe default scheduling and category-aware external resource limits (`shared-external-budget-ledger-v2`)."""

    max_concurrent_experiments: int = 1
    max_queue_depth: int = 20
    max_requests_per_job: int = 5
    max_catalog_requests_per_job: int = 1
    max_inference_requests_per_job: int = 5
    max_total_http_requests_per_job: int = 6
    max_tokens_per_job: int = 12000
    max_job_duration_seconds: int = 660
    automatic_external_retries: int = 0
    daily_job_limit: int = 20
    min_interval_between_experiments_seconds: int = 60
    daily_api_request_limit: int = 50
    daily_token_limit: int = 60000
    # V2.0.0-rc4 conservative pilot daily ceilings (catalog counts toward total daily HTTP!)
    daily_inference_request_limit: int = 25
    daily_total_http_request_limit: int = 25
    daily_inference_token_limit: int = 50000
    storage_quota_mb: int = 2048
    max_consecutive_failures: int = 3
    broker_orders_prohibited: bool = True


@dataclass
class ActiveReservation:
    reservation_id: str
    source: str  # manual_lab | background_worker | cli
    job_id: str
    requests_reserved: int
    tokens_reserved: int
    day_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    owner_id: str | None = None
    hostname: str | None = None
    pid: int | None = None
    process_create_time: int | None = None
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    catalog_requests_reserved: int = 0
    inference_requests_reserved: int | None = None
    max_catalog_requests: int = 0
    max_inference_requests: int = 5
    max_total_http_requests: int = 5

    def __post_init__(self) -> None:
        if self.inference_requests_reserved is None:
            self.inference_requests_reserved = max(0, int(self.requests_reserved) - int(self.catalog_requests_reserved))


class SharedBudgetLedger:
    """Persistent atomic global concurrency, per-request reservation, and emergency-stop ledger."""

    LEDGER_REL_PATH = Path("checkpoints/shared_budget_ledger.json")
    LOCK_REL_PATH = Path("checkpoints/.shared_budget.lock")
    TELEMETRY_REL_PATH = Path("logs/nim_usage_telemetry.json")

    def __init__(
        self,
        storage: ResearchStorage,
        *,
        lock_stale_seconds: float = 30.0,
        probe_fn: Callable[[int], tuple[bool | None, int | None]] = get_process_creation_time,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.lock_stale_seconds = float(lock_stale_seconds)
        self._probe_fn = probe_fn

    @staticmethod
    def _today_utc() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    @contextmanager
    def _exclusive_lock(self, timeout_seconds: float = 5.0) -> Iterator[None]:
        lock_path = self.storage.resolve_safe_path(self.LOCK_REL_PATH)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    payload = json.dumps(
                        {
                            "pid": os.getpid(),
                            "host": socket.gethostname(),
                            "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
                        }
                    ).encode("utf-8")
                    os.write(fd, payload)
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    age = time.time() - lock_path.stat().st_mtime
                    if age >= self.lock_stale_seconds:
                        lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)

        if not acquired:
            raise TimeoutError(f"Timed out acquiring shared budget lock [{lock_path}].")

        try:
            yield
        finally:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _default_doc(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "ledger_schema_version": LEDGER_SCHEMA_VERSION_ID,
            "policy": asdict(BudgetPolicy()),
            "emergency_stop": False,
            "emergency_stop_reason": None,
            "emergency_stop_at_utc": None,
            "consecutive_failures": 0,
            "last_experiment_finished_utc": None,
            "active_reservations": [],
            "in_flight_requests": [],
            "unresolved_requests": [],
            "reconciled_requests": {},
            "failed_before_dispatch_requests": {},
            "late_reconciliations": [],
            "integrity_warnings": [],
            "reconciled_telemetry_baselines": {},
            "budget_violations": [],
            "circuit_breaker_resets": [],
            "days": {},
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def _read_doc_unlocked(self) -> dict[str, Any]:
        path = self.storage.resolve_safe_path(self.LEDGER_REL_PATH)
        if not path.is_file():
            return self._default_doc()

        # FAIL CLOSED on corrupted JSON or malformed ledger structure!
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise CorruptedBudgetLedgerError(
                f"Shared budget ledger [{path}] is corrupted (invalid JSON); failing closed until resolved: {exc}"
            ) from exc

        if not isinstance(raw, dict):
            raise CorruptedBudgetLedgerError(
                f"Shared budget ledger [{path}] has invalid root type ({type(raw).__name__}); failing closed."
            )
        if "days" in raw and not isinstance(raw["days"], dict):
            raise CorruptedBudgetLedgerError("Shared budget ledger 'days' field must be an object; failing closed.")
        if "active_reservations" in raw and not isinstance(raw["active_reservations"], list):
            raise CorruptedBudgetLedgerError(
                "Shared budget ledger 'active_reservations' field must be a list; failing closed."
            )
        if "policy" in raw and not isinstance(raw["policy"], dict):
            raise CorruptedBudgetLedgerError("Shared budget ledger 'policy' field must be an object; failing closed.")

        doc = self._default_doc()
        doc.update(raw)
        merged_policy = asdict(BudgetPolicy())
        for k, v in (raw.get("policy") or {}).items():
            if k in merged_policy and k != "broker_orders_prohibited":
                merged_policy[k] = v
        merged_policy["broker_orders_prohibited"] = True
        merged_policy["automatic_external_retries"] = 0
        merged_policy["max_concurrent_experiments"] = 1
        doc["policy"] = merged_policy
        if not isinstance(doc.get("in_flight_requests"), list):
            doc["in_flight_requests"] = []
        if not isinstance(doc.get("unresolved_requests"), list):
            doc["unresolved_requests"] = []
        if not isinstance(doc.get("reconciled_requests"), dict):
            doc["reconciled_requests"] = {}
        if not isinstance(doc.get("late_reconciliations"), list):
            doc["late_reconciliations"] = []
        if not isinstance(doc.get("integrity_warnings"), list):
            doc["integrity_warnings"] = []
        if not isinstance(doc.get("reconciled_telemetry_baselines"), dict):
            doc["reconciled_telemetry_baselines"] = {}
        if not isinstance(doc.get("budget_violations"), list):
            doc["budget_violations"] = []
        if not isinstance(doc.get("failed_before_dispatch_requests"), dict):
            doc["failed_before_dispatch_requests"] = {}
        doc["ledger_schema_version"] = LEDGER_SCHEMA_VERSION_ID
        return doc

    def _write_doc_unlocked(self, doc: dict[str, Any]) -> None:
        doc["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        doc["policy"]["broker_orders_prohibited"] = True
        doc["policy"]["automatic_external_retries"] = 0
        doc["policy"]["max_concurrent_experiments"] = 1
        self.storage.atomic_write_json(self.LEDGER_REL_PATH, doc, overwrite=True)

    @staticmethod
    def _day_bucket(doc: dict[str, Any], day_key: str) -> dict[str, Any]:
        bucket = doc["days"].get(day_key)
        if not isinstance(bucket, dict):
            bucket = {
                "jobs_started": 0,
                "jobs_completed": 0,
                "jobs_failed": 0,
                "manual_jobs": 0,
                "background_jobs": 0,
                "api_requests": 0,
                "api_tokens": 0,
                "catalog_requests_dispatched": 0,
                "catalog_requests_confirmed": 0,
                "inference_requests_dispatched": 0,
                "inference_requests_confirmed": 0,
                "total_http_requests_confirmed": 0,
                "input_tokens_confirmed": 0,
                "output_tokens_confirmed": 0,
                "released_unused_tokens": 0,
                "budget_violation_count": 0,
                "confirmed_request_ids": [],
            }
            doc["days"][day_key] = bucket
        bucket.setdefault("catalog_requests_dispatched", 0)
        bucket.setdefault("catalog_requests_confirmed", 0)
        bucket.setdefault("inference_requests_dispatched", int(bucket.get("api_requests", 0)))
        bucket.setdefault("inference_requests_confirmed", int(bucket.get("api_requests", 0)))
        bucket.setdefault("total_http_requests_confirmed", int(bucket.get("api_requests", 0)))
        bucket.setdefault("input_tokens_confirmed", 0)
        bucket.setdefault("output_tokens_confirmed", 0)
        bucket.setdefault("released_unused_tokens", 0)
        bucket.setdefault("budget_violation_count", 0)
        bucket.setdefault("confirmed_request_ids", [])
        return bucket

    # ------------------------------------------------------------------
    # Historical Telemetry Reconciliation (Idempotent â€” Zero Double-Count)
    # ------------------------------------------------------------------

    def _reconcile_historical_telemetry_unlocked(self, doc: dict[str, Any]) -> bool:
        """Import historical pre-ledger telemetry from nim_usage_telemetry.json strictly ONCE per UTC day.

        Preserves original nim_usage_telemetry.json untouched and never double-counts on repeated calls.
        """
        tel_path = self.storage.resolve_safe_path(self.TELEMETRY_REL_PATH)
        if not tel_path.is_file():
            return False
        try:
            tel_doc = json.loads(tel_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return False

        days_map = tel_doc.get("days")
        if not isinstance(days_map, dict):
            return False

        baselines = doc["reconciled_telemetry_baselines"]
        changed = False
        now_iso = datetime.now(timezone.utc).isoformat()
        for day_key, rec in days_map.items():
            if not isinstance(rec, dict) or day_key in baselines:
                continue
            tel_reqs = max(0, int(rec.get("requests", 0)))
            tel_toks = max(0, int(rec.get("tokens", 0)))
            tel_errs = max(0, int(rec.get("errors", 0)))
            day_bucket = self._day_bucket(doc, day_key)
            # Subtract any requests already recorded natively in this ledger for day_key to prevent overlap!
            already_in_ledger_reqs = int(day_bucket.get("api_requests", 0))
            already_in_ledger_toks = int(day_bucket.get("api_tokens", 0))
            baseline_reqs = max(0, tel_reqs - already_in_ledger_reqs)
            baseline_toks = max(0, tel_toks - already_in_ledger_toks)
            baselines[day_key] = {
                "imported_requests": baseline_reqs,
                "imported_tokens": baseline_toks,
                "telemetry_snapshot_requests": tel_reqs,
                "telemetry_snapshot_tokens": tel_toks,
                "telemetry_snapshot_errors": tel_errs,
                "source": str(self.TELEMETRY_REL_PATH),
                "reconciled_at_utc": now_iso,
            }
            changed = True
        return changed

    def reconcile_historical_telemetry(self) -> dict[str, Any]:
        """Public idempotent reconciliation entry point."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            changed = self._reconcile_historical_telemetry_unlocked(doc)
            if changed:
                self._write_doc_unlocked(doc)
            return dict(doc["reconciled_telemetry_baselines"])

    # ------------------------------------------------------------------
    # Orphaned Execution & In-Flight Request Reconciliation (Crash-Safe)
    # ------------------------------------------------------------------

    def _reconcile_orphaned_unlocked(self, doc: dict[str, Any]) -> bool:
        """Detect reservations belonging to verified-dead/reused processes and move any in-flight calls to unresolved."""
        changed = False
        now_iso = datetime.now(timezone.utc).isoformat()
        surviving_res: list[dict[str, Any]] = []
        dead_job_ids: set[str] = set()

        for r in doc["active_reservations"]:
            pid = r.get("pid")
            create_time = r.get("process_create_time")
            hostname = r.get("hostname")
            if pid is not None and create_time is not None:
                pstate = verify_process_ownership(
                    hostname=hostname,
                    pid=int(pid),
                    expected_create_time=int(create_time),
                    probe_fn=self._probe_fn,
                )
                if pstate in ("dead", "pid_reused"):
                    dead_job_ids.add(str(r.get("job_id")))
                    changed = True
                    continue
            surviving_res.append(r)

        if dead_job_ids:
            doc["active_reservations"] = surviving_res
            # Any in-flight HTTP requests from a crashed process MUST become unresolved (never dropped as 0 tokens!)
            surviving_inflight: list[dict[str, Any]] = []
            for req in doc["in_flight_requests"]:
                if str(req.get("job_id")) in dead_job_ids:
                    unresolved_item = {
                        **req,
                        "status": "unresolved",
                        "unresolved_at_utc": now_iso,
                        "unresolved_reason": "owner_process_terminated_mid_request",
                    }
                    doc["unresolved_requests"].append(unresolved_item)
                    changed = True
                else:
                    surviving_inflight.append(req)
            doc["in_flight_requests"] = surviving_inflight

        return changed

    def _day_accounting(self, doc: dict[str, Any], day_key: str) -> dict[str, Any]:
        """Compute authoritative daily accounting separating confirmed, reserved, unresolved, and available budgets."""
        pol = doc["policy"]
        day = self._day_bucket(doc, day_key)
        base = doc["reconciled_telemetry_baselines"].get(day_key) or {}
        baseline_reqs = int(base.get("imported_requests", 0))
        baseline_toks = int(base.get("imported_tokens", 0))

        confirmed_reqs = baseline_reqs + int(day.get("api_requests", 0))
        confirmed_toks = baseline_toks + int(day.get("api_tokens", 0))

        # Active job reservations for this day (or un-dated legacy reservations)
        job_res_reqs = sum(
            int(r.get("requests_reserved", 0))
            for r in doc["active_reservations"]
            if (r.get("day_utc") or day_key) == day_key
        )
        job_res_toks = sum(
            int(r.get("tokens_reserved", 0))
            for r in doc["active_reservations"]
            if (r.get("day_utc") or day_key) == day_key
        )
        # Per-request in-flight reservations not already covered by a parent job reservation
        active_job_ids = {str(r.get("job_id")) for r in doc["active_reservations"]}
        standalone_inflight_reqs = sum(
            1
            for req in doc["in_flight_requests"]
            if (req.get("day_utc") or day_key) == day_key and str(req.get("job_id")) not in active_job_ids
        )
        standalone_inflight_toks = sum(
            int(req.get("reserved_tokens", 0))
            for req in doc["in_flight_requests"]
            if (req.get("day_utc") or day_key) == day_key and str(req.get("job_id")) not in active_job_ids
        )
        reserved_reqs = job_res_reqs + standalone_inflight_reqs
        reserved_toks = job_res_toks + standalone_inflight_toks

        unresolved_reqs = sum(
            1 for u in doc["unresolved_requests"] if (u.get("day_utc") or day_key) == day_key
        )
        unresolved_toks = sum(
            int(u.get("reserved_tokens", 0))
            for u in doc["unresolved_requests"]
            if (u.get("day_utc") or day_key) == day_key
        )

        req_limit = int(pol["daily_api_request_limit"])
        tok_limit = int(pol["daily_token_limit"])
        avail_reqs = max(0, req_limit - confirmed_reqs - reserved_reqs - unresolved_reqs)
        avail_toks = max(0, tok_limit - confirmed_toks - reserved_toks - unresolved_toks)

        # Category-aware V2 accounting (catalog counts toward total daily HTTP, consumes 0 inference tokens!)
        cat_confirmed = int(day.get("catalog_requests_confirmed", 0))
        inf_confirmed = baseline_reqs + int(day.get("inference_requests_confirmed", day.get("api_requests", 0)))
        cat_reserved = sum(
            int(r.get("catalog_requests_reserved", 0))
            for r in doc["active_reservations"]
            if (r.get("day_utc") or day_key) == day_key
        ) + sum(
            1
            for req in doc["in_flight_requests"]
            if (req.get("day_utc") or day_key) == day_key
            and str(req.get("job_id")) not in active_job_ids
            and req.get("request_category") == ExternalRequestCategory.CATALOG_DISCOVERY.value
        )
        inf_reserved = sum(
            int(
                r.get(
                    "inference_requests_reserved",
                    max(0, int(r.get("requests_reserved", 0)) - int(r.get("catalog_requests_reserved", 0))),
                )
            )
            for r in doc["active_reservations"]
            if (r.get("day_utc") or day_key) == day_key
        ) + sum(
            1
            for req in doc["in_flight_requests"]
            if (req.get("day_utc") or day_key) == day_key
            and str(req.get("job_id")) not in active_job_ids
            and req.get("request_category", ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value)
            == ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value
        )
        unresolved_cat = sum(
            1
            for u in doc["unresolved_requests"]
            if (u.get("day_utc") or day_key) == day_key
            and u.get("request_category") == ExternalRequestCategory.CATALOG_DISCOVERY.value
        )
        unresolved_inf = unresolved_reqs - unresolved_cat

        rc4_daily_http_limit = min(25, req_limit, int(pol.get("daily_total_http_request_limit", 25)))
        rc4_daily_inf_limit = min(25, req_limit, int(pol.get("daily_inference_request_limit", 25)))
        rc4_daily_tok_limit = min(50000, tok_limit, int(pol.get("daily_inference_token_limit", 50000)))
        rc4_avail_http = max(0, rc4_daily_http_limit - confirmed_reqs - reserved_reqs - unresolved_reqs)
        rc4_avail_inf = max(0, rc4_daily_inf_limit - inf_confirmed - inf_reserved - unresolved_inf)
        rc4_avail_toks = max(0, rc4_daily_tok_limit - confirmed_toks - reserved_toks - unresolved_toks)

        return {
            "date_utc": day_key,
            "baseline_imported_requests": baseline_reqs,
            "baseline_imported_tokens": baseline_toks,
            "ledger_confirmed_requests": int(day.get("api_requests", 0)),
            "ledger_confirmed_tokens": int(day.get("api_tokens", 0)),
            "confirmed_requests": confirmed_reqs,
            "confirmed_tokens": confirmed_toks,
            "reserved_requests": reserved_reqs,
            "reserved_tokens": reserved_toks,
            "unresolved_requests": unresolved_reqs,
            "unresolved_tokens": unresolved_toks,
            "released_unused_tokens": int(day.get("released_unused_tokens", 0)),
            "available_requests": avail_reqs,
            "available_tokens": avail_toks,
            "daily_api_request_limit": req_limit,
            "daily_token_limit": tok_limit,
            "budget_violation_count": int(day.get("budget_violation_count", 0)),
            "category_accounting": {
                "ledger_schema_version": LEDGER_SCHEMA_VERSION_ID,
                "catalog_requests_reserved": cat_reserved,
                "catalog_requests_dispatched": int(day.get("catalog_requests_dispatched", 0)),
                "catalog_requests_confirmed": cat_confirmed,
                "inference_requests_reserved": inf_reserved,
                "inference_requests_dispatched": int(day.get("inference_requests_dispatched", 0)),
                "inference_requests_confirmed": inf_confirmed,
                "total_http_requests_reserved": reserved_reqs,
                "total_http_requests_confirmed": confirmed_reqs,
                "input_tokens_confirmed": int(day.get("input_tokens_confirmed", 0)),
                "output_tokens_confirmed": int(day.get("output_tokens_confirmed", 0)),
                "total_inference_tokens_confirmed": confirmed_toks,
                "unresolved_catalog_requests": unresolved_cat,
                "unresolved_inference_requests": unresolved_inf,
                "unresolved_tokens": unresolved_toks,
                "rc4_daily_http_limit": rc4_daily_http_limit,
                "rc4_daily_inference_limit": rc4_daily_inf_limit,
                "rc4_daily_token_limit": rc4_daily_tok_limit,
                "rc4_available_daily_http_requests": rc4_avail_http,
                "rc4_available_daily_inference_requests": rc4_avail_inf,
                "rc4_available_daily_inference_tokens": rc4_avail_toks,
            },
        }

    def compute_storage_usage_bytes(self) -> int:
        total = 0
        for p in self.storage.root.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return total

    def update_policy(self, **kwargs: Any) -> dict[str, Any]:
        bounds: dict[str, tuple[int, int]] = {
            "max_concurrent_experiments": (1, 1),
            "max_queue_depth": (1, 100),
            "max_requests_per_job": (1, 20),
            "max_catalog_requests_per_job": (0, 1),
            "max_inference_requests_per_job": (1, 5),
            "max_total_http_requests_per_job": (1, 6),
            "max_tokens_per_job": (500, 100000),
            "max_job_duration_seconds": (60, 900),
            "daily_job_limit": (1, 200),
            "min_interval_between_experiments_seconds": (0, 86400),
            "daily_api_request_limit": (1, 1000),
            "daily_token_limit": (1000, 500000),
            "daily_inference_request_limit": (1, 25),
            "daily_total_http_request_limit": (1, 25),
            "daily_inference_token_limit": (1000, 50000),
            "storage_quota_mb": (10, 100000),
            "max_consecutive_failures": (1, 20),
        }
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            for key, value in kwargs.items():
                if value is None or key not in bounds:
                    continue
                lo, hi = bounds[key]
                doc["policy"][key] = max(lo, min(int(value), hi))
            doc["policy"]["automatic_external_retries"] = 0
            doc["policy"]["broker_orders_prohibited"] = True
            self._write_doc_unlocked(doc)
            return dict(doc["policy"])

    # ------------------------------------------------------------------
    # Emergency Stop (Preserves Confirmed Spend AND Unresolved Reservations!)
    # ------------------------------------------------------------------

    def trigger_emergency_stop(self, reason: str = "Emergency stop activated by operator.") -> dict[str, Any]:
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            now_iso = datetime.now(timezone.utc).isoformat()
            doc["emergency_stop"] = True
            doc["emergency_stop_reason"] = str(reason)[:300]
            doc["emergency_stop_at_utc"] = now_iso

            # NEVER erase in-flight remote requests; transfer them to unresolved_requests for honest accounting!
            if doc["in_flight_requests"]:
                for req in doc["in_flight_requests"]:
                    doc["unresolved_requests"].append(
                        {
                            **req,
                            "status": "unresolved",
                            "unresolved_at_utc": now_iso,
                            "unresolved_reason": f"emergency_stop_mid_request: {str(reason)[:160]}",
                        }
                    )
                doc["in_flight_requests"] = []

            # Preserve job-level reservation audit trail cleanly: any external job reservation without
            # individual in-flight entries still releases only its unused future budget, while confirmed &
            # unresolved requests remain permanently preserved!
            doc["active_reservations"] = []
            self._write_doc_unlocked(doc)
            return doc

    def clear_emergency_stop(self) -> dict[str, Any]:
        """Clear emergency stop ONLY; NEVER resets daily usage, NEVER erases unresolved spend, NEVER reactivates grants."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            doc["emergency_stop"] = False
            doc["emergency_stop_reason"] = None
            doc["emergency_stop_at_utc"] = None
            doc["consecutive_failures"] = 0
            self._write_doc_unlocked(doc)
            return doc

    def reset_consecutive_failures_audited(
        self,
        *,
        authorization_id: str,
        reason: str,
        previous_failure_summary: str | None = None,
    ) -> dict[str, Any]:
        """Audited single circuit-breaker reset (NEVER clears an active emergency stop or unresolved spend)."""
        auth_clean = str(authorization_id or "").strip()
        reason_clean = str(reason or "").strip()
        if not auth_clean or not reason_clean:
            raise ValueError("authorization_id and reason are required for an audited circuit-breaker reset.")

        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            self._reconcile_orphaned_unlocked(doc)

            # NEVER clear an unrelated emergency stop!
            if doc.get("emergency_stop"):
                raise EmergencyStopActiveError(
                    "Refusing circuit-breaker reset while emergency_stop is active; resolve emergency stop separately."
                )
            if doc.get("active_reservations"):
                raise ConcurrencyLimitExceededError(
                    "Refusing circuit-breaker reset while active reservations exist."
                )
            if doc.get("in_flight_requests"):
                raise ConcurrencyLimitExceededError(
                    "Refusing circuit-breaker reset while in-flight external requests exist."
                )

            prev_failures = int(doc.get("consecutive_failures", 0))
            threshold = int((doc.get("policy") or {}).get("max_consecutive_failures", 3))
            unresolved = list(doc.get("unresolved_requests") or [])
            unresolved_tokens = sum(int(u.get("reserved_tokens") or 0) for u in unresolved)

            doc["consecutive_failures"] = 0
            doc.setdefault("circuit_breaker_resets", [])
            reset_record = {
                "reset_id": f"cbreset-{uuid.uuid4().hex[:10]}",
                "authorization_id": auth_clean[:120],
                "reason": reason_clean[:300],
                "previous_failure_summary": (str(previous_failure_summary).strip()[:400] if previous_failure_summary else None),
                "previous_consecutive_failures": prev_failures,
                "new_consecutive_failures": 0,
                "threshold_preserved": threshold,
                "preserved_unresolved_requests": len(unresolved),
                "preserved_unresolved_tokens": unresolved_tokens,
                "emergency_stop_was_active": False,
                "reset_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            doc["circuit_breaker_resets"].append(reset_record)
            self._write_doc_unlocked(doc)
            return reset_record

    # ------------------------------------------------------------------
    # Atomic Global Concurrency Gate + Job Budget Reservation
    # ------------------------------------------------------------------

    def reserve_job_budget(
        self,
        *,
        source: str,
        job_id: str,
        requests_needed: int = 0,
        tokens_needed: int = 0,
        catalog_requests_needed: int = 0,
        enforce_min_interval: bool = True,
        owner_id: str | None = None,
        record_process_identity: bool = True,
    ) -> ActiveReservation:
        """Atomically enforce emergency stop, GLOBAL CONCURRENCY (=1), storage quota, interval, failures, and daily budgets."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            self._reconcile_orphaned_unlocked(doc)
            pol = doc["policy"]

            if doc.get("emergency_stop"):
                raise EmergencyStopActiveError(
                    f"Emergency stop is active: {doc.get('emergency_stop_reason') or 'operator halt'}."
                )

            # GLOBAL CONCURRENCY GATE: manual Lab + background worker + CLI share max_concurrent_experiments = 1!
            active_res = doc["active_reservations"]
            max_conc = int(pol["max_concurrent_experiments"])
            if len(active_res) >= max_conc:
                holder = active_res[0]
                raise ConcurrencyLimitExceededError(
                    f"Global concurrency limit reached ({len(active_res)}/{max_conc}): "
                    f"active execution [{holder.get('source')}:{holder.get('job_id')}] is currently running."
                )

            if int(doc.get("consecutive_failures", 0)) >= int(pol["max_consecutive_failures"]):
                raise BudgetLimitExceededError(
                    f"Maximum consecutive failure threshold reached ({doc['consecutive_failures']}/"
                    f"{pol['max_consecutive_failures']}); manual review required."
                )

            used_bytes = self.compute_storage_usage_bytes()
            quota_bytes = int(pol["storage_quota_mb"]) * 1024 * 1024
            if used_bytes >= quota_bytes:
                used_mb = round(used_bytes / (1024 * 1024), 2)
                raise BudgetLimitExceededError(
                    f"Research storage quota reached ({used_mb} MB / {pol['storage_quota_mb']} MB)."
                )

            if enforce_min_interval and int(pol["min_interval_between_experiments_seconds"]) > 0:
                last_fin = doc.get("last_experiment_finished_utc")
                if isinstance(last_fin, str) and last_fin:
                    elapsed = (
                        datetime.now(timezone.utc) - datetime.fromisoformat(last_fin.replace("Z", "+00:00"))
                    ).total_seconds()
                    if elapsed < float(pol["min_interval_between_experiments_seconds"]):
                        wait_left = round(float(pol["min_interval_between_experiments_seconds"]) - elapsed, 1)
                        raise BudgetLimitExceededError(
                            f"Minimum interval between experiments not yet elapsed ({wait_left}s remaining)."
                        )

            today = self._today_utc()
            day = self._day_bucket(doc, today)

            if int(day["jobs_started"]) >= int(pol["daily_job_limit"]):
                raise BudgetLimitExceededError(
                    f"Daily research-job limit reached ({day['jobs_started']}/{pol['daily_job_limit']})."
                )

            acct = self._day_accounting(doc, today)
            cat_needed = max(0, int(catalog_requests_needed))
            inf_needed = max(0, int(requests_needed))
            total_http_needed = cat_needed + inf_needed
            if total_http_needed > 0 or tokens_needed > 0:
                if cat_needed > int(pol.get("max_catalog_requests_per_job", 1)):
                    raise BudgetLimitExceededError(
                        f"Requested catalog calls ({cat_needed}) exceed per-job catalog cap ({pol.get('max_catalog_requests_per_job', 1)})."
                    )
                if inf_needed > int(pol["max_requests_per_job"]):
                    raise BudgetLimitExceededError(
                        f"Requested job API calls ({inf_needed}) exceed per-job cap ({pol['max_requests_per_job']})."
                    )
                if cat_needed > 0 and total_http_needed > int(pol.get("max_total_http_requests_per_job", 6)):
                    raise BudgetLimitExceededError(
                        f"Requested total HTTP calls ({total_http_needed}) exceed per-job total HTTP cap ({pol.get('max_total_http_requests_per_job', 6)})."
                    )
                if tokens_needed > int(pol["max_tokens_per_job"]):
                    raise BudgetLimitExceededError(
                        f"Requested job token budget ({tokens_needed}) exceeds per-job cap ({pol['max_tokens_per_job']})."
                    )
                eff_avail_reqs = (
                    min(acct["available_requests"], acct["category_accounting"]["rc4_available_daily_http_requests"])
                    if cat_needed > 0
                    else acct["available_requests"]
                )
                eff_avail_toks = (
                    min(acct["available_tokens"], acct["category_accounting"]["rc4_available_daily_inference_tokens"])
                    if cat_needed > 0
                    else acct["available_tokens"]
                )
                if total_http_needed > eff_avail_reqs:
                    raise BudgetLimitExceededError(
                        f"Shared daily API request budget insufficient (confirmed={acct['confirmed_requests']}, "
                        f"reserved={acct['reserved_requests']}, unresolved={acct['unresolved_requests']}, "
                        f"requested={total_http_needed}, limit={acct['daily_api_request_limit']})."
                    )
                if tokens_needed > eff_avail_toks:
                    raise BudgetLimitExceededError(
                        f"Shared daily API token budget insufficient (confirmed={acct['confirmed_tokens']}, "
                        f"reserved={acct['reserved_tokens']}, unresolved={acct['unresolved_tokens']}, "
                        f"requested={tokens_needed}, limit={acct['daily_token_limit']})."
                    )

            day["jobs_started"] = int(day["jobs_started"]) + 1
            if source == "background_worker":
                day["background_jobs"] = int(day["background_jobs"]) + 1
            else:
                day["manual_jobs"] = int(day["manual_jobs"]) + 1

            hostname, pid, create_time = (
                get_current_process_identity() if record_process_identity else (None, None, None)
            )
            res = ActiveReservation(
                reservation_id=f"res-{uuid.uuid4().hex[:10]}",
                source=source,
                job_id=job_id,
                requests_reserved=total_http_needed,
                tokens_reserved=max(0, int(tokens_needed)),
                day_utc=today,
                owner_id=owner_id,
                hostname=hostname,
                pid=pid,
                process_create_time=create_time,
                catalog_requests_reserved=cat_needed,
                inference_requests_reserved=inf_needed,
                max_catalog_requests=cat_needed,
                max_inference_requests=inf_needed if inf_needed > 0 else int(pol["max_requests_per_job"]),
                max_total_http_requests=total_http_needed if total_http_needed > 0 else int(pol["max_requests_per_job"]),
            )
            active_res.append(asdict(res))
            self._write_doc_unlocked(doc)
            return res

    # ------------------------------------------------------------------
    # Per-Request Atomic External Spend Tracking
    # ------------------------------------------------------------------

    def begin_external_request(
        self,
        *,
        request_id: str,
        job_id: str,
        source: str,
        reserved_tokens: int,
        model: str,
        grant_id: str | None = None,
        request_category: str | ExternalRequestCategory = ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
        http_method: str | None = None,
        endpoint_path: str | None = None,
        enforce_v2_caps: bool = False,
        agent_role: str | None = None,
        max_catalog_requests_for_job: int | None = None,
        max_inference_requests_for_job: int | None = None,
        max_total_http_requests_for_job: int | None = None,
    ) -> dict[str, Any]:
        """Persist durable per-request reservation BEFORE dispatching HTTP call (atomic, category-aware)."""
        cat = normalize_request_category(request_category)
        res_tok = max(0, int(reserved_tokens))
        if cat is ExternalRequestCategory.CATALOG_DISCOVERY and res_tok != 0:
            raise BudgetLimitExceededError("CATALOG_DISCOVERY requests must reserve exactly 0 inference tokens.")

        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            self._reconcile_orphaned_unlocked(doc)
            if doc.get("emergency_stop"):
                raise EmergencyStopActiveError(
                    f"Emergency stop is active: {doc.get('emergency_stop_reason') or 'operator halt'}."
                )

            req_id_s = str(request_id).strip()
            if not req_id_s:
                raise ValueError("request_id must be non-empty.")

            # Duplicate request_id protection across all durable buckets
            if (
                any(r.get("request_id") == req_id_s for r in doc["in_flight_requests"])
                or any(r.get("request_id") == req_id_s for r in doc["unresolved_requests"])
                or req_id_s in doc["reconciled_requests"]
                or req_id_s in doc["failed_before_dispatch_requests"]
            ):
                raise BudgetLimitExceededError(
                    f"Duplicate external request_id [{req_id_s}] denied; duplicate dispatch is prohibited."
                )

            today = self._today_utc()
            acct = self._day_accounting(doc, today)
            cat_acct = acct["category_accounting"]
            active_res_by_job = {str(r.get("job_id")): r for r in doc["active_reservations"]}
            parent_res = active_res_by_job.get(str(job_id))

            # Concurrency protection for V2 category requests (max_concurrency == 1)
            if enforce_v2_caps and doc["in_flight_requests"]:
                raise ConcurrencyLimitExceededError(
                    f"Concurrent external request denied for job [{job_id}]: max_concurrency=1."
                )

            if enforce_v2_caps and grant_id is not None and (
                parent_res is None or parent_res["day_utc"] != today
                or int(parent_res.get("requests_reserved",0)) < 1
                or int(parent_res.get("tokens_reserved",0)) < res_tok
                or (cat is ExternalRequestCategory.CHAT_COMPLETION_INFERENCE and not parent_res.get("inference_requests_reserved"))
                or (cat is ExternalRequestCategory.CATALOG_DISCOVERY and not parent_res.get("catalog_requests_reserved"))
            ):
                raise BudgetLimitExceededError("Missing or insufficient current-day job reservation")
            # Enforce per-job category and aggregate HTTP caps atomically under the ledger lock!
            if (
                enforce_v2_caps
                or max_catalog_requests_for_job is not None
                or max_inference_requests_for_job is not None
                or max_total_http_requests_for_job is not None
            ):
                job_id_s = str(job_id)
                job_all_reqs: list[dict[str, Any]] = [
                    *[r for r in doc["in_flight_requests"] if str(r.get("job_id")) == job_id_s],
                    *[r for r in doc["unresolved_requests"] if str(r.get("job_id")) == job_id_s],
                    *[r for r in doc["reconciled_requests"].values() if isinstance(r, dict) and str(r.get("job_id")) == job_id_s],
                ]
                job_cat_used = sum(
                    1 for r in job_all_reqs if r.get("request_category") == ExternalRequestCategory.CATALOG_DISCOVERY.value
                )
                job_inf_used = sum(
                    1
                    for r in job_all_reqs
                    if r.get("request_category", ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value)
                    == ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value
                )
                job_tot_used = len(job_all_reqs)

                cap_cat = (
                    int(max_catalog_requests_for_job)
                    if max_catalog_requests_for_job is not None
                    else int((parent_res or {}).get("max_catalog_requests", doc["policy"].get("max_catalog_requests_per_job", 1)))
                )
                cap_inf = (
                    int(max_inference_requests_for_job)
                    if max_inference_requests_for_job is not None
                    else int((parent_res or {}).get("max_inference_requests", doc["policy"].get("max_inference_requests_per_job", 5)))
                )
                cap_tot = (
                    int(max_total_http_requests_for_job)
                    if max_total_http_requests_for_job is not None
                    else int((parent_res or {}).get("max_total_http_requests", doc["policy"].get("max_total_http_requests_per_job", 6)))
                )

                if cat is ExternalRequestCategory.CATALOG_DISCOVERY and job_cat_used + 1 > cap_cat:
                    raise BudgetLimitExceededError(
                        f"Job [{job_id_s}] CATALOG_DISCOVERY budget exhausted ({job_cat_used}/{cap_cat})."
                    )
                if cat is ExternalRequestCategory.CHAT_COMPLETION_INFERENCE and job_inf_used + 1 > cap_inf:
                    raise BudgetLimitExceededError(
                        f"Job [{job_id_s}] CHAT_COMPLETION_INFERENCE budget exhausted ({job_inf_used}/{cap_inf})."
                    )
                if job_tot_used + 1 > cap_tot:
                    raise BudgetLimitExceededError(
                        f"Job [{job_id_s}] total HTTP budget exhausted ({job_tot_used}/{cap_tot})."
                    )

            # Daily budget check for standalone calls or V2 stricter ceilings
            if parent_res is None:
                eff_avail_reqs = (
                    min(acct["available_requests"], cat_acct["rc4_available_daily_http_requests"])
                    if enforce_v2_caps
                    else acct["available_requests"]
                )
                eff_avail_toks = (
                    min(acct["available_tokens"], cat_acct["rc4_available_daily_inference_tokens"])
                    if enforce_v2_caps
                    else acct["available_tokens"]
                )
                if eff_avail_reqs < 1:
                    raise BudgetLimitExceededError(
                        f"Shared daily API request budget exhausted (confirmed={acct['confirmed_requests']}, "
                        f"reserved={acct['reserved_requests']}, unresolved={acct['unresolved_requests']}, "
                        f"limit={acct['daily_api_request_limit']})."
                    )
                if res_tok > eff_avail_toks:
                    raise BudgetLimitExceededError(
                        f"Shared daily API token budget insufficient for request reservation ({res_tok} > "
                        f"available {eff_avail_toks})."
                    )

            now_iso = datetime.now(timezone.utc).isoformat()
            if agent_role is not None:
                from agents.providers.bounded_transport import ROLE_LIMITS
                prior = [*doc["in_flight_requests"], *doc["unresolved_requests"], *doc["reconciled_requests"].values()]
                spent = sum(max(int(r.get("confirmed_tokens",0)),int(r.get("reserved_tokens",0)))
                            for r in prior if r.get("job_id")==job_id and r.get("agent_role")==agent_role)
                if spent + res_tok > ROLE_LIMITS.get(agent_role,0):
                    raise BudgetLimitExceededError("Role allocation exhausted")
            entry = {
                "agent_role": agent_role,
                "scoped_usage": enforce_v2_caps,
                "request_id": req_id_s,
                "job_id": str(job_id),
                "grant_id": grant_id,
                "source": source,
                "model": model,
                "request_category": cat.value,
                "http_method": http_method or ("GET" if cat is ExternalRequestCategory.CATALOG_DISCOVERY else "POST"),
                "endpoint_path": endpoint_path or ("/v1/models" if cat is ExternalRequestCategory.CATALOG_DISCOVERY else "/v1/chat/completions"),
                "day_utc": today,
                "reserved_tokens": res_tok,
                "reserved_at_utc": now_iso,
                "dispatched_at_utc": None,
                "status": "in_flight",
                "lifecycle_state": RequestLifecycleState.RESERVED.value,
            }
            doc["in_flight_requests"].append(entry)
            self._write_doc_unlocked(doc)
            return entry

    def mark_request_dispatched(self, *, request_id: str) -> dict[str, Any]:
        """Transition a durably reserved request from RESERVED -> DISPATCHED immediately upon transport send."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            rec = next((r for r in doc["in_flight_requests"] if r.get("request_id") == request_id), None)
            if rec is None:
                return {"updated": False, "reason": "request_not_in_flight"}
            now_iso = datetime.now(timezone.utc).isoformat()
            if rec.get("lifecycle_state") != RequestLifecycleState.RESERVED.value:
                raise BudgetLimitExceededError("Duplicate dispatch")
            if doc.get("emergency_stop") or rec["day_utc"] != self._today_utc():
                raise BudgetLimitExceededError("Dispatch blocked by stop or UTC rollover")
            rec["lifecycle_state"] = RequestLifecycleState.DISPATCHED.value
            rec["dispatched_at_utc"] = now_iso
            day = self._day_bucket(doc, str(rec.get("day_utc") or self._today_utc()))
            if rec.get("request_category") == ExternalRequestCategory.CATALOG_DISCOVERY.value:
                day["catalog_requests_dispatched"] = int(day.get("catalog_requests_dispatched", 0)) + 1
            else:
                day["inference_requests_dispatched"] = int(day.get("inference_requests_dispatched", 0)) + 1
            self._write_doc_unlocked(doc)
            return {"updated": True, "request_id": request_id, "lifecycle_state": RequestLifecycleState.DISPATCHED.value}

    def mark_request_failed_before_dispatch(self, *, request_id: str, reason: str) -> dict[str, Any]:
        """Record pre-dispatch failure (HTTP never sent) and safely release unused reservation."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            rec = next((r for r in doc["in_flight_requests"] if r.get("request_id") == request_id), None)
            if rec is None:
                return {"updated": False, "reason": "request_not_in_flight"}
            if rec.get("lifecycle_state") == RequestLifecycleState.DISPATCHED.value:
                raise BudgetLimitExceededError(
                    f"Cannot mark already-DISPATCHED request [{request_id}] as FAILED_BEFORE_DISPATCH."
                )
            doc["in_flight_requests"] = [r for r in doc["in_flight_requests"] if r.get("request_id") != request_id]
            audit = {
                **rec,
                "status": "failed_before_dispatch",
                "lifecycle_state": RequestLifecycleState.FAILED_BEFORE_DISPATCH.value,
                "failed_at_utc": datetime.now(timezone.utc).isoformat(),
                "failure_reason": str(reason)[:240],
            }
            doc["failed_before_dispatch_requests"][request_id] = audit
            self._write_doc_unlocked(doc)
            return {"updated": True, "request_id": request_id, "lifecycle_state": RequestLifecycleState.FAILED_BEFORE_DISPATCH.value}

    def reconcile_external_request(
        self,
        *,
        request_id: str,
        confirmed_tokens: int | None,
        transport: dict[str, Any] | None = None,
        succeeded: bool = True,
        http_status: int | None = None,
        job_id: str | None = None,
        grant_id: str | None = None,
        authoritative_usage_available: bool = True,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> dict[str, Any]:
        """Reconcile an external request from `in_flight_requests` OR `unresolved_requests` (strictly idempotent).

        SAFETY INVARIANTS:
          - Supports late authoritative provider responses for entries already moved to `unresolved_requests`
            (e.g., after emergency stop or interruption) without double-counting.
          - Duplicate identical reconciliations are no-ops; conflicting duplicates emit an integrity warning
            and NEVER silently overwrite confirmed totals.
          - Unknown `request_id` values NEVER fabricate consumption records.
          - Missing or negative authoritative usage NEVER assumes zero tokens; retains/moves entry as unresolved.
          - Charges strictly to the originating `day_utc` recorded at dispatch (clean across UTC midnight rollover).
        """
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            now_iso = datetime.now(timezone.utc).isoformat()

            # 1. Check already-reconciled registry first (handles exact & conflicting duplicate responses!)
            prior = doc["reconciled_requests"].get(request_id)
            if isinstance(prior, dict):
                prior_tokens = int(prior.get("confirmed_tokens", 0))
                if (
                    authoritative_usage_available
                    and confirmed_tokens is not None
                    and int(confirmed_tokens) != prior_tokens
                ):
                    warn = {
                        "type": "conflicting_duplicate_reconciliation",
                        "request_id": request_id,
                        "job_id": prior.get("job_id"),
                        "prior_confirmed_tokens": prior_tokens,
                        "conflicting_tokens": int(confirmed_tokens),
                        "recorded_at_utc": now_iso,
                        "message": (
                            f"Conflicting duplicate reconciliation for [{request_id}]: prior confirmed={prior_tokens} "
                            f"vs incoming={int(confirmed_tokens)}; original totals preserved pending investigation."
                        ),
                    }
                    doc["integrity_warnings"].append(warn)
                    self._write_doc_unlocked(doc)
                    return {
                        "reconciled": False,
                        "duplicate": True,
                        "conflicting": True,
                        "reason": "conflicting_duplicate_reconciliation",
                        "warning": warn["message"],
                    }
                return {
                    "reconciled": False,
                    "duplicate": True,
                    "conflicting": False,
                    "reason": "duplicate_reconciliation_ignored",
                }

            # 2. Locate original request record in either in_flight_requests OR unresolved_requests
            source_bucket: str | None = None
            record = next((r for r in doc["in_flight_requests"] if r.get("request_id") == request_id), None)
            if record is not None:
                source_bucket = "in_flight"
            else:
                record = next((r for r in doc["unresolved_requests"] if r.get("request_id") == request_id), None)
                if record is not None:
                    source_bucket = "unresolved"

            if record is None or source_bucket is None:
                # Also guard legacy days[*].confirmed_request_ids without reconciled_requests entry
                for d_bucket in doc["days"].values():
                    if isinstance(d_bucket, dict) and request_id in (d_bucket.get("confirmed_request_ids") or []):
                        return {
                            "reconciled": False,
                            "duplicate": True,
                            "conflicting": False,
                            "reason": "duplicate_reconciliation_ignored",
                        }
                return {"reconciled": False, "reason": "unknown_request_id"}

            # 3. Verify job_id & grant_id association when supplied
            if job_id is not None and str(record.get("job_id")) != str(job_id):
                warn = {
                    "type": "reconciliation_job_mismatch",
                    "request_id": request_id,
                    "expected_job_id": record.get("job_id"),
                    "provided_job_id": job_id,
                    "recorded_at_utc": now_iso,
                }
                doc["integrity_warnings"].append(warn)
                self._write_doc_unlocked(doc)
                return {"reconciled": False, "reason": "job_id_mismatch"}

            if grant_id is not None and record.get("grant_id") is not None and str(record.get("grant_id")) != str(grant_id):
                warn = {
                    "type": "reconciliation_grant_mismatch",
                    "request_id": request_id,
                    "expected_grant_id": record.get("grant_id"),
                    "provided_grant_id": grant_id,
                    "recorded_at_utc": now_iso,
                }
                doc["integrity_warnings"].append(warn)
                self._write_doc_unlocked(doc)
                return {"reconciled": False, "reason": "grant_id_mismatch"}

            if source_bucket == "unresolved" and record.get("reserved_tokens",0) and (
                confirmed_tokens == 0 or (record.get("scoped_usage") and confirmed_tokens is not None and (
                    http_status != 200 or input_tokens < 0 or output_tokens < 0
                    or input_tokens + output_tokens != confirmed_tokens
                ))
            ):
                authoritative_usage_available = False
            # 4. Validate authoritative provider usage â€” NEVER assume missing/invalid usage equals zero!
            if (not authoritative_usage_available) or confirmed_tokens is None or int(confirmed_tokens) < 0:
                if source_bucket == "in_flight":
                    doc["in_flight_requests"] = [
                        r for r in doc["in_flight_requests"] if r.get("request_id") != request_id
                    ]
                    doc["unresolved_requests"].append(
                        {
                            **record,
                            "status": "unresolved",
                            "unresolved_at_utc": now_iso,
                            "unresolved_reason": "missing_or_invalid_authoritative_usage",
                            "transport": transport,
                        }
                    )
                    parent_job = str(record.get("job_id"))
                    reserved_in = int(record.get("reserved_tokens", 0))
                    for res in doc["active_reservations"]:
                        if str(res.get("job_id")) == parent_job:
                            res["requests_reserved"] = max(0, int(res.get("requests_reserved", 0)) - 1)
                            res["tokens_reserved"] = max(0, int(res.get("tokens_reserved", 0)) - reserved_in)
                            break
                    self._write_doc_unlocked(doc)
                return {
                    "reconciled": False,
                    "retained_unresolved": True,
                    "reason": "missing_or_invalid_authoritative_usage",
                }

            # 5. Remove atomically from originating bucket (in_flight OR unresolved)
            if source_bucket == "in_flight":
                doc["in_flight_requests"] = [
                    r for r in doc["in_flight_requests"] if r.get("request_id") != request_id
                ]
            else:
                doc["unresolved_requests"] = [
                    r for r in doc["unresolved_requests"] if r.get("request_id") != request_id
                ]

            day_key = str(record.get("day_utc") or self._today_utc())
            day = self._day_bucket(doc, day_key)
            if request_id in day["confirmed_request_ids"]:
                self._write_doc_unlocked(doc)
                return {
                    "reconciled": False,
                    "duplicate": True,
                    "conflicting": False,
                    "reason": "duplicate_reconciliation_ignored",
                }

            reserved = int(record.get("reserved_tokens", 0))
            actual = int(confirmed_tokens)
            rec_category = str(
                record.get("request_category") or ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value
            )
            is_catalog = rec_category == ExternalRequestCategory.CATALOG_DISCOVERY.value
            if is_catalog and actual != 0:
                actual = 0
            day["api_requests"] = int(day["api_requests"]) + 1
            day["api_tokens"] = int(day["api_tokens"]) + actual
            day["total_http_requests_confirmed"] = int(day.get("total_http_requests_confirmed", 0)) + 1
            if is_catalog:
                day["catalog_requests_confirmed"] = int(day.get("catalog_requests_confirmed", 0)) + 1
            else:
                day["inference_requests_confirmed"] = int(day.get("inference_requests_confirmed", 0)) + 1
                day["input_tokens_confirmed"] = int(day.get("input_tokens_confirmed", 0)) + max(0, int(input_tokens))
                day["output_tokens_confirmed"] = int(day.get("output_tokens_confirmed", 0)) + max(0, int(output_tokens))
            day["confirmed_request_ids"].append(request_id)

            released = max(0, reserved - actual)
            day["released_unused_tokens"] = int(day.get("released_unused_tokens", 0)) + released

            overshoot = actual > reserved > 0
            if overshoot:
                day["budget_violation_count"] = int(day.get("budget_violation_count", 0)) + 1
                doc["budget_violations"].append(
                    {
                        "request_id": request_id,
                        "job_id": record.get("job_id"),
                        "grant_id": record.get("grant_id"),
                        "request_category": rec_category,
                        "day_utc": day_key,
                        "reconciled_from": source_bucket,
                        "reserved_tokens": reserved,
                        "confirmed_tokens": actual,
                        "overshoot_tokens": actual - reserved,
                        "recorded_at_utc": now_iso,
                    }
                )

            final_lc = (
                RequestLifecycleState.RECONCILED.value
                if source_bucket == "unresolved"
                else (
                    RequestLifecycleState.CONFIRMED.value
                    if succeeded
                    else RequestLifecycleState.FAILED_AFTER_DISPATCH.value
                )
            )
            audit_rec = {
                "request_id": request_id,
                "job_id": record.get("job_id"),
                "grant_id": record.get("grant_id"),
                "request_category": rec_category,
                "http_method": record.get("http_method"),
                "endpoint_path": record.get("endpoint_path"),
                "model": record.get("model"),
                "day_utc": day_key,
                "agent_role": record.get("agent_role"),
                "transport": transport or record.get("transport"),
                "usage_evidence": "authoritative_provider_response",
                "remaining_uncertainty": "none_for_reported_usage",
                "reconciled_from": source_bucket,
                "lifecycle_state": final_lc,
                "reserved_tokens": reserved,
                "input_tokens": max(0, int(input_tokens)),
                "output_tokens": max(0, int(output_tokens)),
                "confirmed_tokens": actual,
                "released_unused_tokens": released,
                "budget_overshoot": overshoot,
                "http_status": http_status,
                "succeeded": succeeded,
                "reconciled_at_utc": now_iso,
            }
            doc["reconciled_requests"][request_id] = audit_rec
            if source_bucket == "unresolved":
                doc["late_reconciliations"].append({**audit_rec, "original_unresolved_record": record})

            # Decrement parent job reservation ONLY when transitioning from in_flight
            if source_bucket == "in_flight":
                parent_job = str(record.get("job_id"))
                for res in doc["active_reservations"]:
                    if str(res.get("job_id")) == parent_job:
                        res["requests_reserved"] = max(0, int(res.get("requests_reserved", 0)) - 1)
                        if is_catalog:
                            res["catalog_requests_reserved"] = max(0, int(res.get("catalog_requests_reserved", 0)) - 1)
                        else:
                            if "inference_requests_reserved" in res and res["inference_requests_reserved"] is not None:
                                res["inference_requests_reserved"] = max(0, int(res["inference_requests_reserved"]) - 1)
                            res["tokens_reserved"] = max(0, int(res.get("tokens_reserved", 0)) - max(reserved, actual))
                        break

            self._write_doc_unlocked(doc)
            return {
                "reconciled": True,
                "reconciled_from": source_bucket,
                "late_reconciliation": source_bucket == "unresolved",
                "request_category": rec_category,
                "lifecycle_state": final_lc,
                "day_utc": day_key,
                "reserved_tokens": reserved,
                "confirmed_tokens": actual,
                "released_unused_tokens": released,
                "budget_overshoot": overshoot,
                "http_status": http_status,
                "succeeded": succeeded,
            }

    def mark_structured_validation(
        self,
        *,
        request_id: str,
        valid: bool,
        normalization_classification: str | None = None,
        validation_state: str | None = None,
    ):
        """Record a schema/validation decision separately from transport success and usage (V2.0.0-rc5.2)."""
        allowed_states = {
            "VALIDATED",
            "REJECTED",
            "OUTPUT_TRUNCATED",
            "TRANSPORT_FAILURE",
            "INVALID_RESPONSE_SCHEMA",
            "MISSING_USAGE",
            "UNKNOWN_POST_DISPATCH_OUTCOME",
        }
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            record = doc["reconciled_requests"][request_id]
            eff_state = validation_state or ("VALIDATED" if valid else "REJECTED")
            if eff_state not in allowed_states:
                raise ValueError(f"Unsupported validation_state [{eff_state}]")
            if valid and (not record["succeeded"] or not record.get("transport")):
                raise ValueError("Validation requires a completed response")
            if "structured_validation" in record:
                raise ValueError("Validation already recorded")
            record["structured_validation"] = eff_state
            if normalization_classification is not None:
                record["normalization_classification"] = str(normalization_classification)
            record["validated_at_utc"] = datetime.now(timezone.utc).isoformat()
            if isinstance(record.get("transport"), dict) and isinstance(record["transport"].get("states"), list):
                state_tag = (
                    "STRUCTURED_RESPONSE_VALIDATED"
                    if valid
                    else (eff_state if eff_state != "REJECTED" else "INVALID_RESPONSE_SCHEMA")
                )
                if state_tag not in record["transport"]["states"]:
                    record["transport"]["states"].append(state_tag)
            self._write_doc_unlocked(doc)

    def mark_request_unresolved(self, *, request_id: str, reason: str, transport: dict[str, Any] | None = None) -> dict[str, Any]:
        """Move an interrupted/timed-out request into unresolved potential spend (NEVER assumed 0 tokens!)."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            inflight = next((r for r in doc["in_flight_requests"] if r.get("request_id") == request_id), None)
            if inflight is None:
                return {"moved_to_unresolved": False}

            doc["in_flight_requests"] = [r for r in doc["in_flight_requests"] if r.get("request_id") != request_id]
            rec_category = str(
                inflight.get("request_category") or ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value
            )
            is_catalog = rec_category == ExternalRequestCategory.CATALOG_DISCOVERY.value
            unresolved_item = {
                **inflight,
                "status": "unresolved",
                "lifecycle_state": RequestLifecycleState.UNKNOWN_OUTCOME.value,
                "unresolved_at_utc": datetime.now(timezone.utc).isoformat(),
                "unresolved_reason": str(reason)[:240],
            }
            if transport:
                unresolved_item["transport"] = transport
            doc["unresolved_requests"].append(unresolved_item)

            # Decrement parent job reservation so it isn't double-counted alongside unresolved_requests
            parent_job = str(inflight.get("job_id"))
            reserved = int(inflight.get("reserved_tokens", 0))
            for res in doc["active_reservations"]:
                if str(res.get("job_id")) == parent_job:
                    res["requests_reserved"] = max(0, int(res.get("requests_reserved", 0)) - 1)
                    if is_catalog:
                        res["catalog_requests_reserved"] = max(0, int(res.get("catalog_requests_reserved", 0)) - 1)
                    else:
                        if "inference_requests_reserved" in res and res["inference_requests_reserved"] is not None:
                            res["inference_requests_reserved"] = max(0, int(res["inference_requests_reserved"]) - 1)
                        res["tokens_reserved"] = max(0, int(res.get("tokens_reserved", 0)) - reserved)
                    break

            self._write_doc_unlocked(doc)
            return {
                "moved_to_unresolved": True,
                "request_id": request_id,
                "request_category": rec_category,
                "lifecycle_state": RequestLifecycleState.UNKNOWN_OUTCOME.value,
                "reserved_tokens": reserved,
            }

    def resolve_unresolved_request_administratively(
        self,
        *,
        request_id: str,
        job_id: str,
        grant_id: str | None,
        day_utc: str,
        resolution_reason: str,
        supporting_evidence: str,
        operator_authorization: str,
        confirm_operator_writeoff: bool = False,
    ) -> dict[str, Any]:
        """Audited, idempotent operator-approved administrative write-off of an unresolved reservation.

        Explicitly distinct from authoritative provider reconciliation: never claims provider usage was zero,
        never runs automatically, and records full before/after accounting snapshots.
        """
        if not confirm_operator_writeoff:
            raise ValueError(
                "Refusing administrative unresolved write-off without explicit confirm_operator_writeoff=True."
            )
        op_auth = str(operator_authorization or "").strip()
        reason_clean = str(resolution_reason or "").strip()
        evidence_clean = str(supporting_evidence or "").strip()
        if len(op_auth) < 3 or len(reason_clean) < 10 or len(evidence_clean) < 10:
            raise ValueError(
                "Administrative resolution requires non-empty operator_authorization (>=3 chars), "
                "resolution_reason (>=10 chars), and supporting_evidence (>=10 chars)."
            )

        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)
            doc.setdefault("administrative_resolutions", [])

            # Idempotency protection: return existing record if already resolved
            existing = next(
                (r for r in doc["administrative_resolutions"] if r.get("request_id") == request_id),
                None,
            )
            if existing is not None:
                return {"idempotent_replay": True, "resolution": existing}

            target = next((r for r in doc["unresolved_requests"] if r.get("request_id") == request_id), None)
            if target is None:
                raise ValueError(f"Unresolved request [{request_id}] not found in unresolved_requests.")

            if str(target.get("job_id") or "") != str(job_id):
                raise ValueError(
                    f"Job ID mismatch for unresolved request [{request_id}]: "
                    f"expected [{target.get('job_id')}], got [{job_id}]."
                )
            if grant_id is not None and str(target.get("grant_id") or "") != str(grant_id):
                raise ValueError(
                    f"Grant ID mismatch for unresolved request [{request_id}]: "
                    f"expected [{target.get('grant_id')}], got [{grant_id}]."
                )
            orig_day = str(target.get("day_utc") or "")
            if orig_day != str(day_utc):
                raise ValueError(
                    f"UTC accounting day mismatch for unresolved request [{request_id}]: "
                    f"expected [{orig_day}], got [{day_utc}]."
                )

            prev_acct = self._day_accounting(doc, orig_day)
            reserved_tokens = int(target.get("reserved_tokens", 0))
            doc["unresolved_requests"] = [
                r for r in doc["unresolved_requests"] if r.get("request_id") != request_id
            ]
            day_bucket = self._day_bucket(doc, orig_day)
            day_bucket["released_unused_tokens"] = int(day_bucket.get("released_unused_tokens", 0)) + reserved_tokens
            next_acct = self._day_accounting(doc, orig_day)

            resolution_record = {
                "resolution_id": f"admres-{uuid.uuid4().hex[:10]}",
                "resolution_type": "operator_administrative_writeoff",
                "authoritative_provider_confirmation": False,
                "request_id": request_id,
                "job_id": str(target.get("job_id")),
                "grant_id": target.get("grant_id"),
                "day_utc": orig_day,
                "reserved_tokens_written_off": reserved_tokens,
                "original_unresolved_reason": target.get("unresolved_reason"),
                "original_unresolved_record": target,
                "resolution_reason": reason_clean[:300],
                "supporting_evidence": evidence_clean[:500],
                "operator_authorization": op_auth[:120],
                "resolved_at_utc": datetime.now(timezone.utc).isoformat(),
                "previous_accounting": prev_acct,
                "resulting_accounting": next_acct,
            }
            doc["administrative_resolutions"].append(resolution_record)
            self._write_doc_unlocked(doc)
            return {"idempotent_replay": False, "resolution": resolution_record}

    def commit_job_outcome(
        self,
        *,
        reservation_id: str | None,
        succeeded: bool,
        actual_requests: int = 0,
        actual_tokens: int = 0,
        requests_already_reconciled_per_call: bool = False,
        record_failure_streak: bool = True,
    ) -> dict[str, Any]:
        """Release unused job-level reservation and commit authoritative job & API usage totals atomically."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            self._reconcile_historical_telemetry_unlocked(doc)

            parent_res = next(
                (r for r in doc["active_reservations"] if reservation_id and r.get("reservation_id") == reservation_id),
                None,
            )
            day_key = str((parent_res or {}).get("day_utc") or self._today_utc())
            day = self._day_bucket(doc, day_key)

            if reservation_id:
                doc["active_reservations"] = [
                    r for r in doc["active_reservations"] if r.get("reservation_id") != reservation_id
                ]

            if not requests_already_reconciled_per_call:
                day["api_requests"] = int(day["api_requests"]) + max(0, int(actual_requests))
                day["api_tokens"] = int(day["api_tokens"]) + max(0, int(actual_tokens))
                if parent_res is not None:
                    unused = max(0, int(parent_res.get("tokens_reserved", 0)) - max(0, int(actual_tokens)))
                    day["released_unused_tokens"] = int(day.get("released_unused_tokens", 0)) + unused
            elif parent_res is not None:
                # Remaining tokens on parent reservation were never dispatched -> record as released unused
                unused = max(0, int(parent_res.get("tokens_reserved", 0)))
                day["released_unused_tokens"] = int(day.get("released_unused_tokens", 0)) + unused

            if succeeded:
                day["jobs_completed"] = int(day["jobs_completed"]) + 1
                doc["consecutive_failures"] = 0
            else:
                day["jobs_failed"] = int(day["jobs_failed"]) + 1
                if record_failure_streak:
                    doc["consecutive_failures"] = int(doc.get("consecutive_failures", 0)) + 1

            doc["last_experiment_finished_utc"] = datetime.now(timezone.utc).isoformat()
            self._write_doc_unlocked(doc)
            return doc

    def snapshot(self) -> dict[str, Any]:
        try:
            with self._exclusive_lock():
                doc = self._read_doc_unlocked()
                changed = self._reconcile_historical_telemetry_unlocked(doc)
                if self._reconcile_orphaned_unlocked(doc):
                    changed = True
                if changed:
                    self._write_doc_unlocked(doc)
        except CorruptedBudgetLedgerError as exc:
            return {
                "healthy": False,
                "corrupted": True,
                "error": str(exc),
                "emergency_stop": True,
                "emergency_stop_reason": f"Fail-closed: {exc}",
            }

        today = self._today_utc()
        day = self._day_bucket(doc, today)
        acct = self._day_accounting(doc, today)
        used_bytes = self.compute_storage_usage_bytes()
        quota_mb = int(doc["policy"]["storage_quota_mb"])
        return {
            "healthy": True,
            "corrupted": False,
            "ledger_schema_version": LEDGER_SCHEMA_VERSION_ID,
            "policy": doc["policy"],
            "emergency_stop": bool(doc.get("emergency_stop", False)),
            "emergency_stop_reason": doc.get("emergency_stop_reason"),
            "emergency_stop_at_utc": doc.get("emergency_stop_at_utc"),
            "consecutive_failures": int(doc.get("consecutive_failures", 0)),
            "last_experiment_finished_utc": doc.get("last_experiment_finished_utc"),
            "global_concurrency": {
                "max_concurrent_experiments": int(doc["policy"]["max_concurrent_experiments"]),
                "active_executions_count": len(doc["active_reservations"]),
                "locked": len(doc["active_reservations"]) >= int(doc["policy"]["max_concurrent_experiments"]),
                "active_executions": [
                    {
                        "source": r.get("source"),
                        "job_id": r.get("job_id"),
                        "pid": r.get("pid"),
                        "created_at_utc": r.get("created_at_utc"),
                    }
                    for r in doc["active_reservations"]
                ],
            },
            "active_reservations_count": len(doc["active_reservations"]),
            "in_flight_requests_count": len(doc["in_flight_requests"]),
            "current_agent": next((r.get("agent_role") for r in doc["in_flight_requests"] if r.get("agent_role")),None),
            "historical_unresolved_tokens": sum(int(x.get("reserved_tokens",0)) for x in doc["unresolved_requests"]),
            "unresolved_requests_count": len(doc["unresolved_requests"]),
            "unresolved_requests": doc["unresolved_requests"][-10:],
            "reconciled_requests_count": len(doc["reconciled_requests"]),
            "late_reconciliations_count": len(doc["late_reconciliations"]),
            "late_reconciliations": doc["late_reconciliations"][-10:],
            "administrative_resolutions_count": len(doc.get("administrative_resolutions") or []),
            "administrative_resolutions": list(doc.get("administrative_resolutions") or [])[-10:],
            "integrity_warnings": doc["integrity_warnings"][-10:],
            "reserved_requests": acct["reserved_requests"],
            "reserved_tokens": acct["reserved_tokens"],
            "accounting": acct,
            "reconciled_telemetry_baselines": doc["reconciled_telemetry_baselines"],
            "budget_violations": doc["budget_violations"][-10:],
            "today": {
                "date_utc": today,
                "jobs_started": day["jobs_started"],
                "jobs_completed": day["jobs_completed"],
                "jobs_failed": day["jobs_failed"],
                "manual_jobs": day["manual_jobs"],
                "background_jobs": day["background_jobs"],
                "api_requests": acct["confirmed_requests"],
                "api_tokens": acct["confirmed_tokens"],
                "confirmed_requests": acct["confirmed_requests"],
                "confirmed_tokens": acct["confirmed_tokens"],
                "reserved_requests": acct["reserved_requests"],
                "reserved_tokens": acct["reserved_tokens"],
                "unresolved_requests": acct["unresolved_requests"],
                "unresolved_tokens": acct["unresolved_tokens"],
                "released_unused_tokens": acct["released_unused_tokens"],
                "available_requests": acct["available_requests"],
                "available_tokens": acct["available_tokens"],
            },
            "storage": {
                "used_bytes": used_bytes,
                "used_mb": round(used_bytes / (1024 * 1024), 2),
                "quota_mb": quota_mb,
                "within_quota": used_bytes < (quota_mb * 1024 * 1024),
            },
            "updated_at_utc": doc.get("updated_at_utc"),
        }
