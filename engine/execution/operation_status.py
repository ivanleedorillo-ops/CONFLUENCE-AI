"""Read-only projection of authoritative local operation records.

Only allow-listed fields reach the dashboard. Missing or inconsistent evidence
never authorizes a job, launches a probe, or implies a completed operation.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from agents.external_grants import GRANT_SCHEMA_V2


STATES = frozenset(
    {
        "PREPARED",
        "PREPARED_NOT_AUTHORIZED",
        "AWAITING_AUTHORIZATION",
        "PREFLIGHT",
        "RUNNING",
        "PAUSED",
        "AWAITING_EXTERNAL_INFERENCE",
        "OPERATION_PARTIALLY_COMPLETED",
        "OPERATION_COMPLETED",
        "OPERATION_BLOCKED",
        "FAILED",
        "CANCELLED",
        "RECONCILIATION_REQUIRED",
        "PARTIALLY_COMPLETED",
        "COMPLETED",
        "BLOCKED",
    }
)


def _record(path: Path):
    if path.is_symlink() or path.stat().st_size > 4_000_000:
        raise ValueError("Unsafe operation record")
    return json.loads(path.read_bytes())


def _time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Unqualified operation time")
    return stamp.isoformat()


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid counter")
    return value


def _plan(source, plan, grant):
    return dict(
        source=source,
        status="UNAVAILABLE",
        authorized_for_execution=False,
        operation_id="OPERATION_07",
        timestamp=None,
        planned_hypotheses=_count(plan.get("hypothesis_count", 0)),
        planned_primary_trials=_count(plan.get("primary_trial_count", 0)),
        planned_execution_aware_stress_trials=_count(
            plan.get("execution_aware_stress_trial_slots", 0)
        ),
        planned_total_trials=_count(plan.get("total_trial_ceiling", 0)),
        planned_sessions=_count(plan.get("planned_sessions", 0)),
        planned_max_duration_minutes=_count(plan.get("max_runtime_minutes", 0)),
        proposed_inference_grant=dict(
            grant_schema_version=GRANT_SCHEMA_V2,
            activated=False,
            **{
                k: _count(grant.get(k, 0))
                for k in (
                    "max_catalog_requests",
                    "max_inference_requests",
                    "max_total_http_requests",
                    "max_tokens",
                    "automatic_retries",
                )
            },
            grant_ttl_seconds=_count(grant.get("ttl_seconds", 0)),
        ),
        protected_holdout_access="DENIED",
    )


def operation_status(root: Path, model: str):
    archive = root / "archives"
    result = _plan("No local operation record", {}, {})
    try:
        drafts = sorted(
            archive.glob(
                "v2_0_0_rc4_upgrade_*/operation07_proposed_manifest_inventory.json"
            )
        )
        if drafts:
            plan = _record(drafts[-1])
            grant = _record(
                drafts[-1].with_name("operation07_proposed_inference_grant.json")
            )
            result = _plan(drafts[-1].name, plan, grant)
            if plan["status"] == "PREPARED_NOT_AUTHORIZED" and not plan["executed"]:
                result.update(
                    status=plan["status"], timestamp=_time(plan["generated_at_utc"])
                )
        runs = sorted(archive.glob("operation07_live_ai_targeted_research_*"))
        if not runs:
            return result
        run = runs[-1]
        if run.is_symlink():
            raise ValueError("Invalid archive")
        final = run / "operation07_final_report.json"
        if not final.exists():
            progress = run / "operation07_progress.json"
            state = _record(progress)
            if state["status"] not in STATES or state["status"] in {
                "OPERATION_COMPLETED",
                "OPERATION_PARTIALLY_COMPLETED",
                "COMPLETED",
                "PARTIALLY_COMPLETED",
            }:
                raise ValueError("Unverified progress")
            result.update(
                status=state["status"],
                source=progress.name,
                timestamp=_time(state["timestamp"]),
            )
            return result
        proof = _record(run / "operation07_deliverables_verification.json")["documents"]

        def sealed(key):
            path = run / ("operation07_" + key + ".json")
            if path.is_symlink() or path.stat().st_size > 4_000_000:
                raise ValueError("Unsafe operation file")
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != proof[path.name]:
                raise ValueError("Evidence drift")
            return json.loads(raw)

        report = sealed("final_report")
        activity = report["activity"]
        status = report["classification"]["operational"]
        if (
            status not in STATES
            or report["operation"] != "OPERATION_07_LIVE_AI_TARGETED_RESEARCH"
        ):
            raise ValueError("Unknown operation")
        manifest = sealed("frozen_campaign_manifest")
        q = sealed("statistical_qualification")
        catalog = sealed("catalog_verification")
        usage = sealed("nvidia_usage_reconciliation")
        closure = sealed("grant_closure_report")
        reserved = sealed("t12_frozen_configuration")
        if catalog["requested_model"] != model or usage["model"] != model:
            raise ValueError("Model mismatch")
        budget = manifest["budget"]
        primary, stress = _count(activity["primary"]), _count(activity["stress"])
        counts = q["counts"]
        rejected, inconclusive = (
            _count(counts.get("REJECTED", 0)),
            _count(counts.get("INCONCLUSIVE", 0)),
        )
        qualified = len(q["validation_candidates"])
        if (
            primary != rejected + inconclusive + qualified
            or primary > budget["primary"]
            or stress > budget["stress"]
            or primary + stress != activity["registered"]
            or len(report["primary_leaderboard"]) != primary
            or usage["job"] != closure["job"]
        ):
            raise ValueError("Inconsistent counters")
        error = usage.get("error") or {}
        detail = error.get("details") or {}
        timeout = detail.get("error_category") == "timeout"
        valid = sum(a["validated"] is True for a in report["live"]["agent_status"])
        if timeout and (valid or reserved["frozen"]):
            raise ValueError("Inconsistent inference outcome")
        result.update(
            operation_id=report["operation"],
            status=status,
            timestamp=_time(activity["end_utc"]),
            source=final.name,
            planned_primary_trials=_count(budget["primary"]),
            planned_execution_aware_stress_trials=_count(budget["stress"]),
            planned_total_trials=_count(budget["registered"]),
            planned_hypotheses=_count(budget["hypotheses"]),
            planned_sessions=_count(budget["sessions"]),
            planned_max_duration_minutes=_count(budget["minutes"]),
            primary_completed=primary,
            stress_completed=stress,
            replays=_count(activity["replay_invocations"]),
            trades=_count(activity["trade_rows"]),
            rejected=rejected,
            inconclusive=inconclusive,
            qualified=qualified,
            proposals=_count(activity["memory_proposals"]),
            catalog_verified=catalog["http_status"] == 200
            and catalog["model_listed"] is True,
            validated_responses=valid,
            inference="TIMEOUT_UNKNOWN_OUTCOME" if timeout else "UNKNOWN",
            latency_ms=float(detail["latency_ms"]) if timeout else None,
            error="timeout" if timeout else None,
            current_agent=None,
            grant_closed=closure["grant"]["status"]
            in {"revoked", "consumed_completed", "expired"}
            and closure["reuse_blocked"] is True,
            unresolved_tokens=_count(usage["usage"]["unresolved_tokens"]),
            t12_untouched=reserved["status"] == "UNEXECUTED_RESERVED"
            and reserved["frozen"] is False,
            original_stress_gap=report["stress"]["original_t23"] == "UNRESOLVED",
            transport="non-streaming" if timeout else "unknown",
            timeout_profile="45 s HTTP timeout" if timeout else "unknown",
        )
        result["proposed_inference_grant"]["activated"] = bool(
            closure["grant"]["ever_started"]
        )
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return _plan("Operation evidence incomplete or inconsistent", {}, {}) | {
            "status": "RECONCILIATION_REQUIRED"
        }
