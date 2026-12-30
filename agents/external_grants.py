"""Single-job scoped external-provider authorization store (V1.4.1 -> V2.0.0-rc4 Grant V2).

NON-NEGOTIABLE SAFETY INVARIANTS:
  - External background inference is NEVER granted globally or indefinitely.
  - Every external grant is bound to ONE exact `job_id`, ONE immutable `config_fingerprint`,
    ONE model, ONE dataset checksum, and bounded category/aggregate/token/time caps.
  - V2 (`single-job-external-grant-v2`) separates `CATALOG_DISCOVERY` (max 1 GET `/v1/models`,
    0 inference tokens) from `CHAT_COMPLETION_INFERENCE` (max 5 POST `/v1/chat/completions`,
    <= 12,000 tokens) under an explicit `max_total_http_requests` ceiling (<= 6).
  - Historical V1 grants (`single-job-external-grant-v1`) remain immutable and readable for
    auditing, NEVER automatically acquire catalog-discovery authority, and unknown grant
    schema versions fail CLOSED.
  - Grants are non-transferable and non-reusable: once marked started, expired, consumed, or
    revoked, no restart or recovery pass can ever reactivate or reuse the grant.
  - Lock acquisition level: Level 4 (innermost; never acquires Level 1/2/3 locks).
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from agents.external_request_policy import (
    APPROVED_NVIDIA_PROVIDER_ID,
    ExternalRequestCategory,
    normalize_request_category,
)
from engine.storage import ResearchStorage

GrantStatus = Literal["active", "consumed_completed", "revoked", "expired"]
GRANT_SCHEMA_V1 = "single-job-external-grant-v1"
GRANT_SCHEMA_V2 = "single-job-external-grant-v2"
SUPPORTED_GRANT_SCHEMAS: frozenset[str] = frozenset({GRANT_SCHEMA_V1, GRANT_SCHEMA_V2})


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
    # V2.0.0-rc4 category-aware Grant V2 fields (V1 defaults NEVER grant catalog authority!)
    grant_schema_version: str = GRANT_SCHEMA_V1
    operation_id: str | None = None
    authorized_request_categories: list[str] = field(
        default_factory=lambda: [ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value]
    )
    max_catalog_requests: int = 0
    max_inference_requests: int | None = None
    max_total_http_requests: int | None = None
    consumed_catalog_requests: int = 0
    consumed_inference_requests: int | None = None
    consumed_total_http_requests: int | None = None
    max_concurrency: int = 1
    automatic_retries: int = 0
    activated_at_utc: str | None = None
    authorized_payload_categories: list[str] = field(default_factory=list)
    operator_authorization_ref: str | None = None
    research_only_authority: bool = True
    execution_authority: str = "DENIED"

    def __post_init__(self) -> None:
        if self.grant_schema_version not in SUPPORTED_GRANT_SCHEMAS:
            raise ExternalGrantError(
                f"Unsupported grant schema version [{self.grant_schema_version}]; failing closed."
            )
        if self.grant_schema_version == GRANT_SCHEMA_V1:
            # V1 grants strictly preserve legacy semantics and NEVER gain catalog authority.
            self.authorized_request_categories = [ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value]
            self.max_catalog_requests = 0
            if self.max_inference_requests is None:
                self.max_inference_requests = int(self.max_requests)
            if self.max_total_http_requests is None:
                self.max_total_http_requests = int(self.max_requests)
            if self.consumed_inference_requests is None:
                self.consumed_inference_requests = int(self.consumed_requests)
            if self.consumed_total_http_requests is None:
                self.consumed_total_http_requests = int(self.consumed_requests)
        else:
            if self.max_inference_requests is None:
                self.max_inference_requests = int(self.max_requests)
            if self.max_total_http_requests is None:
                self.max_total_http_requests = int(self.max_catalog_requests) + int(self.max_inference_requests)
            if self.consumed_inference_requests is None:
                self.consumed_inference_requests = int(self.consumed_requests)
            if self.consumed_total_http_requests is None:
                self.consumed_total_http_requests = int(self.consumed_catalog_requests) + int(
                    self.consumed_inference_requests
                )

    @property
    def effective_max_inference_requests(self) -> int:
        return int(self.max_inference_requests if self.max_inference_requests is not None else self.max_requests)

    @property
    def effective_max_total_http_requests(self) -> int:
        return int(
            self.max_total_http_requests
            if self.max_total_http_requests is not None
            else (int(self.max_catalog_requests) + self.effective_max_inference_requests)
        )

    @property
    def effective_consumed_inference_requests(self) -> int:
        return int(
            self.consumed_inference_requests if self.consumed_inference_requests is not None else self.consumed_requests
        )

    @property
    def effective_consumed_total_http_requests(self) -> int:
        return int(
            self.consumed_total_http_requests
            if self.consumed_total_http_requests is not None
            else (int(self.consumed_catalog_requests) + self.effective_consumed_inference_requests)
        )


def validate_v2_grant_consistency(grant: SingleJobExternalGrant) -> None:
    """Enforce all Phase C Section 8.1 consistency invariants on a V2 grant (fail-closed)."""
    if grant.grant_schema_version != GRANT_SCHEMA_V2:
        raise ExternalGrantError(f"Expected schema [{GRANT_SCHEMA_V2}], got [{grant.grant_schema_version}].")
    if grant.authorized_provider != APPROVED_NVIDIA_PROVIDER_ID:
        raise ExternalGrantError(f"Unsupported external provider [{grant.authorized_provider}].")
    if not grant.authorized_job_id or not grant.config_fingerprint or not grant.authorized_model or not grant.authorized_dataset_sha256:
        raise ExternalGrantError("V2 grant requires job_id, config_fingerprint, authorized_model, and dataset_sha256.")
    if not grant.research_only_authority or str(grant.execution_authority).upper() != "DENIED":
        raise ExternalGrantError("External research grants cannot authorize broker execution.")
    if int(grant.max_concurrency) != 1:
        raise ExternalGrantError(f"V2 grant max_concurrency must equal 1, got {grant.max_concurrency}.")
    if int(grant.automatic_retries) != 0:
        raise ExternalGrantError(f"V2 grant automatic_retries must equal 0, got {grant.automatic_retries}.")

    cats = [normalize_request_category(c).value for c in (grant.authorized_request_categories or [])]
    if not cats:
        raise ExternalGrantError("V2 grant requires at least one explicit authorized_request_category.")
    has_cat = ExternalRequestCategory.CATALOG_DISCOVERY.value in cats
    has_inf = ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value in cats

    max_cat = int(grant.max_catalog_requests)
    max_inf = grant.effective_max_inference_requests
    max_tot = grant.effective_max_total_http_requests

    if max_cat < 0 or max_inf < 0 or max_tot < 1:
        raise ExternalGrantError("V2 grant request limits must be non-negative with max_total_http_requests >= 1.")
    if max_cat > 0 and not has_cat:
        raise ExternalGrantError("max_catalog_requests > 0 requires explicit CATALOG_DISCOVERY category.")
    if has_cat and max_cat < 1:
        raise ExternalGrantError("CATALOG_DISCOVERY category requires max_catalog_requests >= 1.")
    if max_cat > 1:
        raise ExternalGrantError(f"max_catalog_requests ({max_cat}) exceeds approved ceiling (1).")
    if max_inf > 0 and not has_inf:
        raise ExternalGrantError("max_inference_requests > 0 requires explicit CHAT_COMPLETION_INFERENCE category.")
    if max_inf > 5:
        raise ExternalGrantError(f"max_inference_requests ({max_inf}) exceeds approved ceiling (5).")
    if max_tot > 6:
        raise ExternalGrantError(f"max_total_http_requests ({max_tot}) exceeds approved ceiling (6).")
    if max_cat > max_tot or max_inf > max_tot or (max_cat + max_inf) > max_tot:
        raise ExternalGrantError(
            f"Category ceilings (catalog={max_cat} + inference={max_inf}) exceed max_total_http_requests ({max_tot})."
        )
    if int(grant.max_tokens) < 500 or int(grant.max_tokens) > 12000:
        raise ExternalGrantError(f"V2 grant max_tokens ({grant.max_tokens}) outside allowed [500, 12000] policy range.")

    # Validate expiration timestamps
    try:
        iss = datetime.fromisoformat(grant.issued_at_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
        exp = datetime.fromisoformat(grant.expires_at_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception as exc:
        raise ExternalGrantError(f"Invalid V2 grant timestamps: {exc}") from exc
    if exp <= iss:
        raise ExternalGrantError("V2 grant expires_at_utc must be strictly after issued_at_utc.")
    if (exp - iss).total_seconds() > 900.5:
        raise ExternalGrantError("V2 grant TTL exceeds maximum 900 seconds.")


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


def export_external_grant_v2_schema() -> dict[str, Any]:
    """Export machine-readable specification of `single-job-external-grant-v2`."""
    return {
        "grant_schema_version": GRANT_SCHEMA_V2,
        "legacy_supported_read_only_audit_schema": GRANT_SCHEMA_V1,
        "legacy_v1_catalog_discovery_permitted": False,
        "unknown_schema_behavior": "FAIL_CLOSED",
        "proposed_pilot_ceilings": {
            "max_catalog_requests": 1,
            "max_inference_requests": 5,
            "max_total_http_requests": 6,
            "max_tokens": 12000,
            "max_concurrency": 1,
            "automatic_retries": 0,
            "max_ttl_seconds": 900,
            "research_only_authority": True,
            "execution_authority": "DENIED",
        },
        "fields": [
            "grant_schema_version",
            "grant_id",
            "operation_id",
            "authorized_job_id",
            "config_fingerprint",
            "authorized_provider",
            "authorized_model",
            "authorized_dataset_id",
            "authorized_dataset_sha256",
            "authorized_request_categories",
            "max_catalog_requests",
            "max_inference_requests",
            "max_total_http_requests",
            "max_tokens",
            "consumed_catalog_requests",
            "consumed_inference_requests",
            "consumed_total_http_requests",
            "consumed_tokens",
            "max_concurrency",
            "automatic_retries",
            "issued_at_utc",
            "activated_at_utc",
            "expires_at_utc",
            "status",
            "revoked_at_utc",
            "revocation_reason",
            "ever_started",
            "authorized_payload_categories",
            "operator_authorization_ref",
            "research_only_authority",
            "execution_authority",
        ],
    }


class ExternalGrantStore:
    """Atomically locked persistent store for non-transferable, single-job external NVIDIA grants (V1 & V2)."""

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
        parsed: list[SingleJobExternalGrant] = []
        for item in raw:
            if not isinstance(item, dict):
                raise ExternalGrantError("External grant entry is not a JSON object; failing closed.")
            schema_v = item.get("grant_schema_version", GRANT_SCHEMA_V1)
            if schema_v not in SUPPORTED_GRANT_SCHEMAS:
                raise ExternalGrantError(
                    f"Unknown external grant schema version [{schema_v}]; failing closed."
                )
            try:
                parsed.append(SingleJobExternalGrant(**item))
            except ExternalGrantError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ExternalGrantError(f"Malformed external grant entry; failing closed: {exc}") from exc
        return parsed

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
        """Issue one legacy V1-compatible inference-only grant (NEVER grants catalog discovery)."""
        if provider != "nvidia_nim":
            raise ValueError("SingleJobExternalGrant is only applicable to external provider 'nvidia_nim'.")
        if not job_id or not config_fingerprint or not model or not dataset_sha256:
            raise ValueError("job_id, config_fingerprint, model, and dataset_sha256 are required for external grant.")

        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            now = datetime.now(timezone.utc)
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
            bounded_reqs = max(1, min(int(max_requests), 20))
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
                max_requests=bounded_reqs,
                max_tokens=max(500, min(int(max_tokens), 100000)),
                issued_at_utc=now.isoformat(),
                expires_at_utc=(now + timedelta(seconds=bounded_ttl)).isoformat(),
                status="active",
                authorized_evaluation_mode=evaluation_mode,
                authorized_end_utc=end_utc,
                authorized_evaluation_manifest_fingerprint=evaluation_manifest_fingerprint,
                authorized_eligible_subset_fingerprint=eligible_subset_fingerprint,
                grant_schema_version=GRANT_SCHEMA_V1,
                authorized_request_categories=[ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value],
                max_catalog_requests=0,
                max_inference_requests=bounded_reqs,
                max_total_http_requests=bounded_reqs,
                consumed_catalog_requests=0,
                consumed_inference_requests=0,
                consumed_total_http_requests=0,
            )
            grants.append(grant)
            self._write_grants_unlocked(grants)
            return grant

    def issue_grant_v2(
        self,
        *,
        operation_id: str,
        job_id: str,
        config_fingerprint: str,
        provider: str,
        model: str,
        dataset_id: str | None,
        dataset_sha256: str,
        strategy: str | None = None,
        params: dict[str, Any] | None = None,
        authorized_request_categories: list[str] | tuple[str, ...] = (
            ExternalRequestCategory.CATALOG_DISCOVERY.value,
            ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value,
        ),
        max_catalog_requests: int = 1,
        max_inference_requests: int = 5,
        max_total_http_requests: int = 6,
        max_tokens: int = 12000,
        max_concurrency: int = 1,
        automatic_retries: int = 0,
        ttl_seconds: int = 900,
        authorized_payload_categories: list[str] | None = None,
        operator_authorization_ref: str | None = None,
        research_only_authority: bool = True,
        execution_authority: str = "DENIED",
        evaluation_mode: str | None = None,
        end_utc: str | None = None,
        evaluation_manifest_fingerprint: str | None = None,
        eligible_subset_fingerprint: str | None = None,
        grant_id_override: str | None = None,
    ) -> SingleJobExternalGrant:
        """Issue one strictly validated `single-job-external-grant-v2` with category-aware ceilings."""
        if int(ttl_seconds) < 60 or int(ttl_seconds) > 900:
            raise ExternalGrantError(f"V2 grant ttl_seconds ({ttl_seconds}) must lie in [60, 900].")

        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            now = datetime.now(timezone.utc)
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

            gid = str(grant_id_override).strip() if grant_id_override else f"grantv2-{uuid.uuid4().hex[:12]}"
            if any(g.grant_id == gid for g in grants):
                raise ExternalGrantError(f"Grant identifier [{gid}] already exists; grant reuse is strictly prohibited.")

            cats_norm = list(dict.fromkeys(normalize_request_category(c).value for c in authorized_request_categories))
            grant = SingleJobExternalGrant(
                grant_id=gid,
                authorized_job_id=str(job_id).strip(),
                config_fingerprint=str(config_fingerprint).strip(),
                authorized_provider=str(provider).strip().lower(),
                authorized_model=str(model).strip(),
                authorized_dataset_id=dataset_id,
                authorized_dataset_sha256=str(dataset_sha256).strip(),
                authorized_strategy=strategy,
                authorized_params=dict(params or {}),
                max_requests=int(max_inference_requests),
                max_tokens=int(max_tokens),
                issued_at_utc=now.isoformat(),
                activated_at_utc=now.isoformat(),
                expires_at_utc=(now + timedelta(seconds=int(ttl_seconds))).isoformat(),
                status="active",
                authorized_evaluation_mode=evaluation_mode,
                authorized_end_utc=end_utc,
                authorized_evaluation_manifest_fingerprint=evaluation_manifest_fingerprint,
                authorized_eligible_subset_fingerprint=eligible_subset_fingerprint,
                grant_schema_version=GRANT_SCHEMA_V2,
                operation_id=str(operation_id).strip(),
                authorized_request_categories=cats_norm,
                max_catalog_requests=int(max_catalog_requests),
                max_inference_requests=int(max_inference_requests),
                max_total_http_requests=int(max_total_http_requests),
                consumed_catalog_requests=0,
                consumed_inference_requests=0,
                consumed_total_http_requests=0,
                max_concurrency=int(max_concurrency),
                automatic_retries=int(automatic_retries),
                authorized_payload_categories=list(authorized_payload_categories or []),
                operator_authorization_ref=operator_authorization_ref,
                research_only_authority=bool(research_only_authority),
                execution_authority=str(execution_authority).upper(),
            )
            validate_v2_grant_consistency(grant)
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
        request_category: str | ExternalRequestCategory = ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
    ) -> SingleJobExternalGrant:
        """Strictly validate a single-job grant (V1 or V2) at every enforcement checkpoint."""
        if not grant_id:
            raise ExternalGrantError("Missing single-job external authorization grant_id.")

        cat = normalize_request_category(request_category)

        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            grant = next((g for g in grants if g.grant_id == grant_id), None)
            if grant is None:
                raise ExternalGrantError(f"External authorization grant [{grant_id}] not found.")

            if grant.grant_schema_version not in SUPPORTED_GRANT_SCHEMAS:
                raise ExternalGrantError(
                    f"Unsupported grant schema version [{grant.grant_schema_version}]; failing closed."
                )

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

            if not grant.research_only_authority or str(grant.execution_authority).upper() != "DENIED":
                raise ExternalGrantError("External grant contains forbidden execution authority; failing closed.")
            if int(grant.automatic_retries) != 0 or int(grant.max_concurrency) != 1:
                raise ExternalGrantError("External grant violates concurrency/retry safety invariants.")

            if grant.authorized_provider != provider:
                raise ExternalGrantError(
                    f"External grant [{grant_id}] authorizes provider [{grant.authorized_provider}], not [{provider}]."
                )

            if grant.authorized_job_id != job_id:
                raise ExternalGrantError(
                    f"External grant [{grant_id}] is strictly bound to job [{grant.authorized_job_id}], not [{job_id}]."
                )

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

            req_needed = max(0, int(require_remaining_requests))
            tok_needed = max(0, int(require_remaining_tokens))

            # Category-aware authorization & budget checks
            if cat is ExternalRequestCategory.CATALOG_DISCOVERY:
                if grant.grant_schema_version != GRANT_SCHEMA_V2:
                    raise ExternalGrantError(
                        f"External grant [{grant_id}] is schema [{grant.grant_schema_version}]; "
                        "V1 grants cannot perform CATALOG_DISCOVERY."
                    )
                if ExternalRequestCategory.CATALOG_DISCOVERY.value not in grant.authorized_request_categories:
                    raise ExternalGrantError(
                        f"External grant [{grant_id}] does not authorize CATALOG_DISCOVERY."
                    )
                if grant.consumed_catalog_requests + req_needed > int(grant.max_catalog_requests):
                    raise ExternalGrantError(
                        f"External grant [{grant_id}] CATALOG_DISCOVERY allowance exhausted "
                        f"({grant.consumed_catalog_requests}/{grant.max_catalog_requests})."
                    )
                if grant.effective_consumed_total_http_requests + req_needed > grant.effective_max_total_http_requests:
                    raise ExternalGrantError(
                        f"External grant [{grant_id}] total HTTP request allowance exhausted "
                        f"({grant.effective_consumed_total_http_requests}/{grant.effective_max_total_http_requests})."
                    )
                return grant

            # CHAT_COMPLETION_INFERENCE checks
            if ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value not in grant.authorized_request_categories:
                raise ExternalGrantError(
                    f"External grant [{grant_id}] does not authorize CHAT_COMPLETION_INFERENCE."
                )

            if grant.effective_consumed_inference_requests + req_needed > grant.effective_max_inference_requests:
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "grant_request_budget_exhausted"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] inference request allowance exhausted "
                    f"({grant.effective_consumed_inference_requests}/{grant.effective_max_inference_requests})."
                )

            if grant.effective_consumed_total_http_requests + req_needed > grant.effective_max_total_http_requests:
                grant.status = "revoked"
                grant.revoked_at_utc = now.isoformat()
                grant.revocation_reason = "grant_total_http_budget_exhausted"
                self._write_grants_unlocked(grants)
                raise ExternalGrantError(
                    f"External grant [{grant_id}] total HTTP request allowance exhausted "
                    f"({grant.effective_consumed_total_http_requests}/{grant.effective_max_total_http_requests})."
                )

            if grant.consumed_tokens + tok_needed > grant.max_tokens:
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
            if grant.activated_at_utc is None:
                grant.activated_at_utc = datetime.now(timezone.utc).isoformat()
            self._write_grants_unlocked(grants)
            return grant

    def record_consumption(
        self,
        grant_id: str,
        *,
        requests_delta: int,
        tokens_delta: int,
        request_category: str | ExternalRequestCategory = ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
    ) -> SingleJobExternalGrant:
        cat = normalize_request_category(request_category)
        req_d = max(0, int(requests_delta))
        tok_d = max(0, int(tokens_delta))
        if cat is ExternalRequestCategory.CATALOG_DISCOVERY and tok_d > 0:
            raise ExternalGrantError("CATALOG_DISCOVERY requests must consume 0 inference tokens.")

        with self._exclusive_lock():
            grants = self._read_grants_unlocked()
            grant = next((g for g in grants if g.grant_id == grant_id), None)
            if grant is None:
                raise ExternalGrantError(f"Grant [{grant_id}] not found when recording consumption.")

            if cat is ExternalRequestCategory.CATALOG_DISCOVERY:
                grant.consumed_catalog_requests += req_d
                grant.consumed_total_http_requests = grant.effective_consumed_total_http_requests + req_d
            else:
                grant.consumed_requests += req_d
                grant.consumed_inference_requests = grant.effective_consumed_inference_requests + req_d
                grant.consumed_total_http_requests = grant.effective_consumed_total_http_requests + req_d
                grant.consumed_tokens += tok_d
                if grant.status == "active" and grant.consumed_tokens > grant.max_tokens:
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
        """Safe non-secret authorization summary for dashboard telemetry."""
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
                "schema_version": GRANT_SCHEMA_V2,
                "error": str(exc),
                "active_grant": None,
                "recent_grants": [],
            }

        active = next((g for g in grants if g.status == "active"), None)
        return {
            "healthy": True,
            "schema_version": GRANT_SCHEMA_V2,
            "error": None,
            "active_grant": (
                {
                    "grant_id": active.grant_id,
                    "grant_schema_version": active.grant_schema_version,
                    "operation_id": active.operation_id,
                    "authorized_job_id": active.authorized_job_id,
                    "authorized_model": active.authorized_model,
                    "authorized_strategy": active.authorized_strategy,
                    "authorized_request_categories": list(active.authorized_request_categories),
                    "config_fingerprint_short": active.config_fingerprint[:16],
                    "status": active.status,
                    "expires_at_utc": active.expires_at_utc,
                    "max_catalog_requests": int(active.max_catalog_requests),
                    "consumed_catalog_requests": int(active.consumed_catalog_requests),
                    "remaining_catalog_requests": max(0, int(active.max_catalog_requests) - int(active.consumed_catalog_requests)),
                    "max_inference_requests": active.effective_max_inference_requests,
                    "consumed_inference_requests": active.effective_consumed_inference_requests,
                    "remaining_inference_requests": max(
                        0, active.effective_max_inference_requests - active.effective_consumed_inference_requests
                    ),
                    "max_total_http_requests": active.effective_max_total_http_requests,
                    "consumed_total_http_requests": active.effective_consumed_total_http_requests,
                    "remaining_total_http_requests": max(
                        0, active.effective_max_total_http_requests - active.effective_consumed_total_http_requests
                    ),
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
                    "grant_schema_version": g.grant_schema_version,
                    "operation_id": g.operation_id,
                    "authorized_job_id": g.authorized_job_id,
                    "authorized_model": g.authorized_model,
                    "authorized_request_categories": list(g.authorized_request_categories),
                    "config_fingerprint_short": g.config_fingerprint[:16],
                    "status": g.status,
                    "issued_at_utc": g.issued_at_utc,
                    "expires_at_utc": g.expires_at_utc,
                    "revoked_at_utc": g.revoked_at_utc,
                    "revocation_reason": g.revocation_reason,
                    "consumed_catalog_requests": int(g.consumed_catalog_requests),
                    "max_catalog_requests": int(g.max_catalog_requests),
                    "consumed_inference_requests": g.effective_consumed_inference_requests,
                    "max_inference_requests": g.effective_max_inference_requests,
                    "consumed_total_http_requests": g.effective_consumed_total_http_requests,
                    "max_total_http_requests": g.effective_max_total_http_requests,
                    "consumed_requests": g.consumed_requests,
                    "max_requests": g.max_requests,
                    "consumed_tokens": g.consumed_tokens,
                    "max_tokens": g.max_tokens,
                }
                for g in reversed(grants[-10:])
            ],
        }
