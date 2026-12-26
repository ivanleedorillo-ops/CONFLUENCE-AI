"""Single-job scoped external-provider authorization store (V1.4.1 Phase A).

NON-NEGOTIABLE SAFETY INVARIANTS:
  - External background inference is NEVER granted globally or indefinitely.
  - Every external grant is bound to ONE exact `job_id`, ONE immutable `config_fingerprint`,
    ONE model, ONE dataset checksum, and bounded request/token/time caps.
  - Grants are non-transferable and non-reusable: once marked started, expired, consumed, or revoked,
    no restart or recovery pass can ever reactivate or reuse the grant.
  - Any mutation of model, dataset, strategy, pinned parameters, evaluation mode, or limits invalidates
    and permanently revokes the grant.
  - Lock acquisition level: Level 3 (innermost; never acquires Level 1 worker.lock or Level 2 budget lock).
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from engine.storage import ResearchStorage

GrantStatus = Literal["active", "consumed_completed", "revoked", "expired"]


class ExternalGrantError(PermissionError):
    """Raised when a single-job external authorization grant is missing, invalid, expired, mismatched, or revoked."""


@dataclass
class SingleJobExternalGrant:
    grant_id: str
    authorized_job_id: str
    config_fingerprint: str
    authorized_provider: str
    authorized_model: str
    authorized_dataset_id: str | None
    authorized_dataset_sha256: str
    authorized_strategy: str | None
    authorized_params: dict[str, Any]
    max_requests: int
    max_tokens: int
    issued_at_utc: str
    expires_at_utc: str
    status: GrantStatus = "active"
    revoked_at_utc: str | None = None
    revocation_reason: str | None = None
    consumed_requests: int = 0
    consumed_tokens: int = 0
    ever_started: bool = False
    # V1.5.1 protocol & evaluation manifest binding (defaults None for backward compatibility with prior grants)
    authorized_evaluation_mode: str | None = None
    authorized_end_utc: str | None = None
    authorized_evaluation_manifest_fingerprint: str | None = None
    authorized_eligible_subset_fingerprint: str | None = None


def compute_job_config_fingerprint(config: dict[str, Any]) -> str:
    """Compute an immutable SHA-256 fingerprint over every safety-relevant job configuration parameter."""
    normalized: dict[str, Any] = {
        "experiment_name": str(config.get("experiment_name") or ""),
        "dataset_id": config.get("dataset_id"),
        "dataset_sha256": str(config.get("dataset_sha256") or ""),
        "symbol": str(config.get("symbol") or "").upper(),
        "timeframe": str(config.get("timeframe") or "").upper(),
        "provider": str(config.get("provider") or config.get("requested_provider") or "local_deterministic"),
        "model": str(config.get("model") or config.get("model_override") or ""),
        "strategy_override": config.get("strategy_override"),
        "pinned_params": config.get("pinned_params"),
        "initial_equity": round(float(config.get("initial_equity", 10000.0)), 4),
        "fixed_lots": round(float(config.get("fixed_lots", 0.10)), 6),
        "random_seed": int(config.get("random_seed", 42)),
        "max_rounds": int(config.get("max_rounds", 1)),
        "max_completion_tokens": int(config.get("max_completion_tokens", 2048)),
        "reasoning_mode": str(config.get("reasoning_mode") or "auto"),
        "timeout_seconds": round(float(config.get("timeout_seconds", 120.0)), 2),
        "deadline_seconds": round(float(config.get("deadline_seconds", 660.0)), 2),
        "max_requests": int(config.get("max_requests", 5)),
        "token_budget": int(config.get("token_budget", 12000)),
        "evaluation_mode": str(config.get("evaluation_mode") or "research_60_20_20"),
        "unlock_final_holdout": bool(config.get("unlock_final_holdout", False)),
        "cost_model_config": config.get("cost_model_config") or {},
        "risk_config": config.get("risk_config") or {},
    }
    # Bind V1.5.1 pre-exposure cutoff & immutable evaluation manifest whenever present
    # (omitted only when all three are None to preserve exact fingerprints of pre-V1.5.1 historical jobs).
    if (
        config.get("end_utc") is not None
        or config.get("evaluation_manifest_fingerprint") is not None
        or config.get("eligible_subset_fingerprint") is not None
    ):
        normalized["end_utc"] = config.get("end_utc")
        normalized["evaluation_manifest_fingerprint"] = config.get("evaluation_manifest_fingerprint")
        normalized["eligible_subset_fingerprint"] = config.get("eligible_subset_fingerprint")
    raw = json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ExternalGrantStore:
    """Atomically locked persistent store for non-transferable, single-job external NVIDIA grants."""

    GRANTS_REL_PATH = Path("checkpoints/external_grants.json")
    LOCK_REL_PATH = Path("checkpoints/.external_grant.lock")

    def __init__(self, storage: ResearchStorage, *, lock_stale_seconds: float = 30.0) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.lock_stale_seconds = float(lock_stale_seconds)

    @contextmanager
    def _exclusive_lock(self, timeout_seconds: float = 5.0) -> Iterator[None]:
        lp = self.storage.resolve_safe_path(self.LOCK_REL_PATH)
        lp.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(
                        fd,
                        json.dumps(
                            {
                                "pid": os.getpid(),
                                "hostname": socket.gethostname(),
                                "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
                            }
                        ).encode("utf-8"),
                    )
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    if (time.time() - lp.stat().st_mtime) >= self.lock_stale_seconds:
                        lp.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise TimeoutError(f"Timed out acquiring external grant lock [{lp}].")
        try:
            yield
        finally:
            try:
                lp.unlink(missing_ok=True)
            except OSError:
                pass

    def _read_grants_unlocked(self) -> list[SingleJobExternalGrant]:
        path = self.storage.resolve_safe_path(self.GRANTS_REL_PATH)
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ExternalGrantError(f"External grant store is corrupted; failing closed: {exc}") from exc
        if not isinstance(raw, list):
            raise ExternalGrantError("External grant store has invalid root structure; failing closed.")
        return [SingleJobExternalGrant(**item) for item in raw]

    def _write_grants_unlocked(self, grants: list[SingleJobExternalGrant]) -> None:
        self.storage.atomic_write_json(
            self.GRANTS_REL_PATH,
            [asdict(g) for g in grants],
            overwrite=True,
        )

    @staticmethod
    def _is_expired(grant: SingleJobExternalGrant, now: datetime) -> bool:
        exp = datetime.fromisoformat(grant.expires_at_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
        return now >= exp

    def issue_grant(
        self,
        *,
        job_id: str,
        config_fingerprint: str,
        provider: str,
        model: str,
        dataset_id: str | None,
        dataset_sha256: str,
        strategy: str | None,
        params: dict[str, Any] | None = None,
        max_requests: int = 5,
        max_tokens: int = 12000,
        ttl_seconds: int = 900,
        evaluation_mode: str | None = None,
        end_utc: str | None = None,
        evaluation_manifest_fingerprint: str | None = None,
        eligible_subset_fingerprint: str | None = None,
    ) -> SingleJobExternalGrant:
        """Issue one non-transferable, bounded authorization grant scoped strictly to `job_id`."""
        if provider != "nvidia_nim":
            raise ValueError("SingleJobExternalGrant is only applicable to external provider 'nvidia_nim'.")
        if not job_id or not config_fingerprint or not model or not dataset_sha256:
            raise ValueError("job_id, config_fingerprint, model, and dataset_sha256 are required for external grant.")

        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            now = datetime.now(timezone.utc)
            # Auto-expire any stale active grants first
            for g in grants:
                if g.status == "active" and self._is_expired(g, now):
                    g.status = "expired"
                    g.revoked_at_utc = now.isoformat()
                    g.revocation_reason = "grant_expired"

            active_others = [g for g in grants if g.status == "active"]
            if active_others:
                raise ExternalGrantError(
                    f"Another active single-job external grant already exists ({active_others[0].grant_id} for "
                    f"job {active_others[0].authorized_job_id}); revoke or complete it before issuing a new grant."
                )

            bounded_ttl = max(60, min(int(ttl_seconds), 3600))
            grant = SingleJobExternalGrant(
                grant_id=f"grant-{uuid.uuid4().hex[:12]}",
                authorized_job_id=str(job_id),
                config_fingerprint=str(config_fingerprint),
                authorized_provider="nvidia_nim",
                authorized_model=str(model).strip(),
                authorized_dataset_id=dataset_id,
                authorized_dataset_sha256=str(dataset_sha256).strip(),
                authorized_strategy=strategy,
                authorized_params=dict(params or {}),
                max_requests=max(1, min(int(max_requests), 20)),
                max_tokens=max(500, min(int(max_tokens), 100000)),
                issued_at_utc=now.isoformat(),
                expires_at_utc=(now + timedelta(seconds=bounded_ttl)).isoformat(),
                status="active",
                authorized_evaluation_mode=evaluation_mode,
                authorized_end_utc=end_utc,
                authorized_evaluation_manifest_fingerprint=evaluation_manifest_fingerprint,
                authorized_eligible_subset_fingerprint=eligible_subset_fingerprint,
            )
            grants.append(grant)
            self._write_grants_unlocked(grants)
            return grant

    def get_grant(self, grant_id: str | None) -> SingleJobExternalGrant | None:
        """Read-only lookup of a specific grant by ID under the grant store lock."""
        if not grant_id:
            return None
        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            return next((g for g in grants if g.grant_id == grant_id), None)

    def validate_grant(
        self,
        *,
        grant_id: str | None,
        job_id: str,
        config_fingerprint: str,
        model: str | None = None,
        dataset_sha256: str | None = None,
        provider: str = "nvidia_nim",
        require_remaining_requests: int = 1,
        require_remaining_tokens: int = 1,
        forbid_if_ever_started: bool = False,
        evaluation_manifest_fingerprint: str | None = None,
        eligible_subset_fingerprint: str | None = None,
        end_utc: str | None = None,
    ) -> SingleJobExternalGrant:
        """Strictly validate a single-job grant at every enforcement checkpoint. Auto-revokes on expiration or tampering."""
        if not grant_id:
            raise ExternalGrantError("Missing single-job external authorization grant_id.")

        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            grant = next((g for g in grants if g.grant_id == grant_id), None)
            if grant is None:
                raise ExternalGrantError(f"External authorization grant [{grant_id}] not found.")

            now = datetime.now(timezone.utc)
            if grant.status != "active":
                raise ExternalGrantError(
                    f"External grant [{grant_id}] is not active (status={grant.status}, "
                    f"reason={grant.revocation_reason}). Grants are non-reusable."
                )

            if self._is_expired(grant, now):
                grant.status = "expired"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "deadline_or_grant_expired"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(f"External grant [{grant_id}] has expired ({grant.expires_at_utc}).")

            if forbid_if_ever_started and grant.ever_started:
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "reused_after_prior_start_or_interruption"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] was already started previously and cannot be reused after interruption."
                )

            if grant.authorized_provider != provider:
                raise ExternalGrantError(
                    f"External grant [{grant_id}] authorizes provider [{grant.authorized_provider}], not [{provider}]."
                )

            if grant.authorized_job_id != job_id:
                raise ExternalGrantError(
                    f"External grant [{grant_id}] is strictly bound to job [{grant.authorized_job_id}], not [{job_id}]."
                )

            # Configuration tamper / mutation checks -> immediately permanently revoke the grant!
            if model is not None and grant.authorized_model != str(model).strip():
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "unauthorized_configuration_change:model_mismatch"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] revoked: model [{model}] does not match authorized [{grant.authorized_model}]."
                )

            if dataset_sha256 is not None and grant.authorized_dataset_sha256 != str(dataset_sha256).strip():
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "unauthorized_configuration_change:dataset_checksum_mismatch"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] revoked: dataset checksum mismatch."
                )

            if grant.config_fingerprint != config_fingerprint:
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "unauthorized_configuration_change:fingerprint_mismatch"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] revoked: immutable job configuration fingerprint mismatch."
                )

            if (
                grant.authorized_evaluation_manifest_fingerprint is not None
                and evaluation_manifest_fingerprint is not None
                and grant.authorized_evaluation_manifest_fingerprint != evaluation_manifest_fingerprint
            ):
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "unauthorized_configuration_change:evaluation_manifest_mismatch"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] revoked: evaluation manifest fingerprint mismatch."
                )

            if (
                grant.authorized_eligible_subset_fingerprint is not None
                and eligible_subset_fingerprint is not None
                and grant.authorized_eligible_subset_fingerprint != eligible_subset_fingerprint
            ):
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "unauthorized_configuration_change:eligible_subset_mismatch"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] revoked: eligible subset fingerprint mismatch."
                )

            if (
                grant.authorized_end_utc is not None
                and end_utc is not None
                and grant.authorized_end_utc != end_utc
            ):
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "unauthorized_configuration_change:cutoff_mismatch"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] revoked: exclusive cutoff mismatch ({end_utc} != {grant.authorized_end_utc})."
                )

            if grant.consumed_requests + max(0, int(require_remaining_requests)) > grant.max_requests:
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "grant_request_budget_exhausted"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] request allowance exhausted "
                    f"({grant.consumed_requests}/{grant.max_requests})."
                )

            if grant.consumed_tokens + max(0, int(require_remaining_tokens)) > grant.max_tokens:
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "grant_token_budget_exhausted"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] token allowance exhausted "
                    f"({grant.consumed_tokens}/{grant.max_tokens})."
                )

            return grant

    def mark_started(self, grant_id: str, *, job_id: str) -> SingleJobExternalGrant:
        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            grant = next((g for g in grants if g.grant_id == grant_id and g.authorized_job_id == job_id), None)
            if grant is None:
                raise ExternalGrantError(f"Grant [{grant_id}] not found for job [{job_id}].")
            if grant.status != "active":
                raise ExternalGrantError(f"Cannot mark non-active grant [{grant_id}] started (status={grant.status}).")
            if grant.ever_started:
                grant.status = "revoked"
                grant.revoked_at_utc = datetime.now(timezone.utc).isoformat()
                grant.revocation_reason = "reused_after_prior_start"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(f"Grant [{grant_id}] was already started; non-reusable.")
            grant.ever_started = True
            self._write_grants_unlocked(grants)
            return grant

    def record_consumption(
        self,
        grant_id: str,
        *,
        requests_delta: int,
        tokens_delta: int,
    ) -> SingleJobExternalGrant:
        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            grant = next((g for g in grants if g.grant_id == grant_id), None)
            if grant is None:
                raise ExternalGrantError(f"Grant [{grant_id}] not found when recording consumption.")
            grant.consumed_requests += max(0, int(requests_delta))
            grant.consumed_tokens += max(0, int(tokens_delta))
            if grant.status == "active" and (
                grant.consumed_requests >= grant.max_requests or grant.consumed_tokens >= grant.max_tokens
            ):
                # Keep active only until last call finishes? Mark consumed/revoked once request/token cap reached.
                if grant.consumed_tokens > grant.max_tokens:
                    grant.status = "revoked"
                    grant.revoked_at_utc = datetime.now(timezone.utc).isoformat()
                    grant.revocation_reason = "grant_token_budget_exceeded"
            self._write_grants_unlocked(grants)
            return grant

    def revoke_grant(
        self,
        grant_id: str,
        *,
        reason: str,
        terminal_status: GrantStatus = "revoked",
    ) -> SingleJobExternalGrant | None:
        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            grant = next((g for g in grants if g.grant_id == grant_id), None)
            if grant is None:
                return None
            if grant.status == "active":
                grant.status = terminal_status
                grant.revoked_at_utc = datetime.now(timezone.utc).isoformat()
                grant.revocation_reason = str(reason)[:240]
                self._write_grants_unlocked(grants)
            return grant

    def revoke_grants_for_job(self, job_id: str, *, reason: str, terminal_status: GrantStatus = "revoked") -> int:
        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            now_iso = datetime.now(timezone.utc).isoformat()
            changed = 0
            for g in grants:
                if g.authorized_job_id == job_id and g.status == "active":
                    g.status = terminal_status
                    g.revoked_at_utc = now_iso
                    g.revocation_reason = str(reason)[:240]
                    changed += 1
            if changed > 0:
                self._write_grants_unlocked(grants)
            return changed

    def revoke_all_active(self, *, reason: str) -> int:
        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            now_iso = datetime.now(timezone.utc).isoformat()
            changed = 0
            for g in grants:
                if g.status == "active":
                    g.status = "revoked"
                    g.revoked_at_utc = now_iso
                    g.revocation_reason = str(reason)[:240]
                    changed += 1
            if changed > 0:
                self._write_grants_unlocked(grants)
            return changed

    def get_active_grant(self) -> SingleJobExternalGrant | None:
        try:
            with self._exclusive_lock():
                grants = self._read_grants_unlocked()
                now = datetime.now(timezone.utc)
                dirty = False
                active: SingleJobExternalGrant | None = None
                for g in grants:
                    if g.status == "active" and self._is_expired(g, now):
                        g.status = "expired"
                        g.revoked_at_utc = now.isoformat()
                        g.revocation_reason = "grant_expired"
                        dirty = True
                    elif g.status == "active" and active is None:
                        active = g
                if dirty:
                    self._write_grants_unlocked(grants)
                return active
        except ExternalGrantError:
            return None

    def snapshot(self) -> dict[str, Any]:
        """Safe non-secret authorization summary for the Background Research Control Center."""
        try:
            with self._exclusive_lock():
                grants = self._read_grants_unlocked()
                now = datetime.now(timezone.utc)
                dirty = False
                for g in grants:
                    if g.status == "active" and self._is_expired(g, now):
                        g.status = "expired"
                        g.revoked_at_utc = now.isoformat()
                        g.revocation_reason = "grant_expired"
                        dirty = True
                if dirty:
                    self._write_grants_unlocked(grants)
        except ExternalGrantError as exc:
            return {
                "healthy": False,
                "error": str(exc),
                "active_grant": None,
                "recent_grants": [],
            }

        active = next((g for g in grants if g.status == "active"), None)
        return {
            "healthy": True,
            "error": None,
            "active_grant": (
                {
                    "grant_id": active.grant_id,
                    "authorized_job_id": active.authorized_job_id,
                    "authorized_model": active.authorized_model,
                    "authorized_strategy": active.authorized_strategy,
                    "config_fingerprint_short": active.config_fingerprint[:16],
                    "status": active.status,
                    "expires_at_utc": active.expires_at_utc,
                    "max_requests": active.max_requests,
                    "consumed_requests": active.consumed_requests,
                    "remaining_requests": max(0, active.max_requests - active.consumed_requests),
                    "max_tokens": active.max_tokens,
                    "consumed_tokens": active.consumed_tokens,
                    "remaining_tokens": max(0, active.max_tokens - active.consumed_tokens),
                    "ever_started": active.ever_started,
                }
                if active
                else None
            ),
            "recent_grants": [
                {
                    "grant_id": g.grant_id,
                    "authorized_job_id": g.authorized_job_id,
                    "authorized_model": g.authorized_model,
                    "config_fingerprint_short": g.config_fingerprint[:16],
                    "status": g.status,
                    "issued_at_utc": g.issued_at_utc,
                    "expires_at_utc": g.expires_at_utc,
                    "revoked_at_utc": g.revoked_at_utc,
                    "revocation_reason": g.revocation_reason,
                    "consumed_requests": g.consumed_requests,
                    "max_requests": g.max_requests,
                    "consumed_tokens": g.consumed_tokens,
                    "max_tokens": g.max_tokens,
                }
                for g in reversed(grants[-10:])
            ],
        }
