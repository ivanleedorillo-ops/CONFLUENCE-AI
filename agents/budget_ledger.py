"""Centralized, atomically locked shared budget & safety ledger for manual and background research.

NON-NEGOTIABLE INVARIANTS:
  - Enforces shared daily job, API request, token, storage, consecutive-failure, and emergency-stop limits
    across BOTH manual Lab experiments and background research worker jobs.
  - Uses atomic OS-level exclusive lock files (O_CREAT | O_EXCL) with stale-lock detection to prevent
    concurrent reservation races without introducing external DB/Redis dependencies.
  - Never enables broker order execution (`broker_orders_prohibited = True` always).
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
from typing import Any, Iterator

from engine.storage import ResearchStorage


class BudgetLimitExceededError(RuntimeError):
    """Raised when a shared scheduling, storage, consecutive-failure, or API budget limit blocks execution."""


class EmergencyStopActiveError(RuntimeError):
    """Raised when the emergency stop flag is active and blocks all new research execution."""


@dataclass
class BudgetPolicy:
    """Safe default V1.4 scheduling and resource limits."""

    max_concurrent_experiments: int = 1
    max_queue_depth: int = 20
    max_requests_per_job: int = 5
    max_tokens_per_job: int = 12000
    max_job_duration_seconds: int = 660
    automatic_external_retries: int = 0
    daily_job_limit: int = 20
    min_interval_between_experiments_seconds: int = 60
    daily_api_request_limit: int = 50
    daily_token_limit: int = 60000
    storage_quota_mb: int = 2048
    max_consecutive_failures: int = 3
    broker_orders_prohibited: bool = True


@dataclass
class ActiveReservation:
    reservation_id: str
    source: str  # manual_lab | background_worker
    job_id: str
    requests_reserved: int
    tokens_reserved: int
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class SharedBudgetLedger:
    """Persistent atomic budget & emergency-stop ledger stored in E:\\CONFLUENCE-DATA\\checkpoints."""

    LEDGER_REL_PATH = Path("checkpoints/shared_budget_ledger.json")
    LOCK_REL_PATH = Path("checkpoints/.shared_budget.lock")

    def __init__(self, storage: ResearchStorage, *, lock_stale_seconds: float = 30.0) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.lock_stale_seconds = float(lock_stale_seconds)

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
                # Reclaim stale lock left behind by a crashed process
                try:
                    age = time.time() - lock_path.stat().st_mtime
                    if age >= self.lock_stale_seconds:
                        lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.02)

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
            "policy": asdict(BudgetPolicy()),
            "emergency_stop": False,
            "emergency_stop_reason": None,
            "emergency_stop_at_utc": None,
            "consecutive_failures": 0,
            "last_experiment_finished_utc": None,
            "active_reservations": [],
            "days": {},
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def _read_doc_unlocked(self) -> dict[str, Any]:
        path = self.storage.resolve_safe_path(self.LEDGER_REL_PATH)
        if not path.is_file():
            return self._default_doc()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return self._default_doc()
        except Exception:  # noqa: BLE001
            return self._default_doc()

        doc = self._default_doc()
        doc.update(raw)
        merged_policy = asdict(BudgetPolicy())
        if isinstance(raw.get("policy"), dict):
            for k, v in raw["policy"].items():
                if k in merged_policy and k != "broker_orders_prohibited":
                    merged_policy[k] = v
        merged_policy["broker_orders_prohibited"] = True
        merged_policy["automatic_external_retries"] = 0
        doc["policy"] = merged_policy
        if not isinstance(doc.get("days"), dict):
            doc["days"] = {}
        if not isinstance(doc.get("active_reservations"), list):
            doc["active_reservations"] = []
        return doc

    def _write_doc_unlocked(self, doc: dict[str, Any]) -> None:
        doc["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        doc["policy"]["broker_orders_prohibited"] = True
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
            }
            doc["days"][day_key] = bucket
        return bucket

    def compute_storage_usage_bytes(self) -> int:
        """Compute actual disk usage inside storage.root (bytes)."""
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
            "max_concurrent_experiments": (1, 1),  # single-worker invariant in V1.4
            "max_queue_depth": (1, 100),
            "max_requests_per_job": (1, 20),
            "max_tokens_per_job": (500, 100000),
            "max_job_duration_seconds": (60, 900),
            "daily_job_limit": (1, 200),
            "min_interval_between_experiments_seconds": (0, 86400),
            "daily_api_request_limit": (1, 1000),
            "daily_token_limit": (1000, 500000),
            "storage_quota_mb": (10, 100000),
            "max_consecutive_failures": (1, 20),
        }
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            for key, value in kwargs.items():
                if value is None or key not in bounds:
                    continue
                lo, hi = bounds[key]
                doc["policy"][key] = max(lo, min(int(value), hi))
            doc["policy"]["automatic_external_retries"] = 0
            doc["policy"]["broker_orders_prohibited"] = True
            self._write_doc_unlocked(doc)
            return dict(doc["policy"])

    def trigger_emergency_stop(self, reason: str = "Emergency stop activated by operator.") -> dict[str, Any]:
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            doc["emergency_stop"] = True
            doc["emergency_stop_reason"] = str(reason)[:300]
            doc["emergency_stop_at_utc"] = datetime.now(timezone.utc).isoformat()
            doc["active_reservations"] = []
            self._write_doc_unlocked(doc)
            return doc

    def clear_emergency_stop(self) -> dict[str, Any]:
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            doc["emergency_stop"] = False
            doc["emergency_stop_reason"] = None
            doc["emergency_stop_at_utc"] = None
            doc["consecutive_failures"] = 0
            self._write_doc_unlocked(doc)
            return doc

    def reserve_job_budget(
        self,
        *,
        source: str,
        job_id: str,
        requests_needed: int = 0,
        tokens_needed: int = 0,
        enforce_min_interval: bool = True,
    ) -> ActiveReservation:
        """Atomically verify emergency stop, storage quota, interval, consecutive failures, and daily budgets."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            pol = doc["policy"]

            if doc.get("emergency_stop"):
                raise EmergencyStopActiveError(
                    f"Emergency stop is active: {doc.get('emergency_stop_reason') or 'operator halt'}."
                )

            if int(doc.get("consecutive_failures", 0)) >= int(pol["max_consecutive_failures"]):
                raise BudgetLimitExceededError(
                    f"Maximum consecutive failure threshold reached ({doc['consecutive_failures']}/{pol['max_consecutive_failures']}); manual review required."
                )

            # Storage quota check
            used_bytes = self.compute_storage_usage_bytes()
            quota_bytes = int(pol["storage_quota_mb"]) * 1024 * 1024
            if used_bytes >= quota_bytes:
                used_mb = round(used_bytes / (1024 * 1024), 2)
                raise BudgetLimitExceededError(
                    f"Research storage quota reached ({used_mb} MB / {pol['storage_quota_mb']} MB)."
                )

            # Min interval check between background experiments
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

            # Daily job limit (including active reservations)
            active_res = doc["active_reservations"]
            if int(day["jobs_started"]) >= int(pol["daily_job_limit"]):
                raise BudgetLimitExceededError(
                    f"Daily research-job limit reached ({day['jobs_started']}/{pol['daily_job_limit']})."
                )

            # Shared daily API request & token limits (including concurrent reservations!)
            if requests_needed > 0 or tokens_needed > 0:
                if requests_needed > int(pol["max_requests_per_job"]):
                    raise BudgetLimitExceededError(
                        f"Requested job API calls ({requests_needed}) exceed per-job cap ({pol['max_requests_per_job']})."
                    )
                if tokens_needed > int(pol["max_tokens_per_job"]):
                    raise BudgetLimitExceededError(
                        f"Requested job token budget ({tokens_needed}) exceeds per-job cap ({pol['max_tokens_per_job']})."
                    )
                reserved_reqs = sum(int(r.get("requests_reserved", 0)) for r in active_res)
                reserved_toks = sum(int(r.get("tokens_reserved", 0)) for r in active_res)
                if int(day["api_requests"]) + reserved_reqs + requests_needed > int(pol["daily_api_request_limit"]):
                    raise BudgetLimitExceededError(
                        f"Shared daily API request budget insufficient ({day['api_requests']} used + "
                        f"{reserved_reqs} reserved + {requests_needed} requested > {pol['daily_api_request_limit']})."
                    )
                if int(day["api_tokens"]) + reserved_toks + tokens_needed > int(pol["daily_token_limit"]):
                    raise BudgetLimitExceededError(
                        f"Shared daily API token budget insufficient ({day['api_tokens']} used + "
                        f"{reserved_toks} reserved + {tokens_needed} requested > {pol['daily_token_limit']})."
                    )

            day["jobs_started"] = int(day["jobs_started"]) + 1
            if source == "background_worker":
                day["background_jobs"] = int(day["background_jobs"]) + 1
            else:
                day["manual_jobs"] = int(day["manual_jobs"]) + 1

            res = ActiveReservation(
                reservation_id=f"res-{uuid.uuid4().hex[:10]}",
                source=source,
                job_id=job_id,
                requests_reserved=max(0, int(requests_needed)),
                tokens_reserved=max(0, int(tokens_needed)),
            )
            active_res.append(asdict(res))
            self._write_doc_unlocked(doc)
            return res

    def commit_job_outcome(
        self,
        *,
        reservation_id: str | None,
        succeeded: bool,
        actual_requests: int = 0,
        actual_tokens: int = 0,
        record_failure_streak: bool = True,
    ) -> dict[str, Any]:
        """Release any active reservation and commit authoritative job & API usage totals atomically."""
        with self._exclusive_lock():
            doc = self._read_doc_unlocked()
            today = self._today_utc()
            day = self._day_bucket(doc, today)

            if reservation_id:
                doc["active_reservations"] = [
                    r for r in doc["active_reservations"] if r.get("reservation_id") != reservation_id
                ]

            day["api_requests"] = int(day["api_requests"]) + max(0, int(actual_requests))
            day["api_tokens"] = int(day["api_tokens"]) + max(0, int(actual_tokens))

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
        doc = self._read_doc_unlocked()
        today = self._today_utc()
        day = self._day_bucket(doc, today)
        used_bytes = self.compute_storage_usage_bytes()
        quota_mb = int(doc["policy"]["storage_quota_mb"])
        return {
            "policy": doc["policy"],
            "emergency_stop": bool(doc.get("emergency_stop", False)),
            "emergency_stop_reason": doc.get("emergency_stop_reason"),
            "emergency_stop_at_utc": doc.get("emergency_stop_at_utc"),
            "consecutive_failures": int(doc.get("consecutive_failures", 0)),
            "last_experiment_finished_utc": doc.get("last_experiment_finished_utc"),
            "active_reservations_count": len(doc.get("active_reservations", [])),
            "reserved_requests": sum(int(r.get("requests_reserved", 0)) for r in doc.get("active_reservations", [])),
            "reserved_tokens": sum(int(r.get("tokens_reserved", 0)) for r in doc.get("active_reservations", [])),
            "today": {
                "date_utc": today,
                **day,
            },
            "storage": {
                "used_bytes": used_bytes,
                "used_mb": round(used_bytes / (1024 * 1024), 2),
                "quota_mb": quota_mb,
                "within_quota": used_bytes < (quota_mb * 1024 * 1024),
            },
            "updated_at_utc": doc.get("updated_at_utc"),
        }
