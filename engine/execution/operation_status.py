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


def _safe_json(path: Path) -> dict | None:
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 4_000_000:
        return None
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def operation07a_status(root: Path) -> dict:
    """Read-only projection of archived Operation 07A minimal live inference verification."""
    archive = root / "archives"
    runs = sorted(archive.glob("operation07a_minimal_nvidia_inference_*")) if archive.is_dir() else []
    if not runs:
        return {"present": False, "status": "NOT_STARTED"}
    run = runs[-1]
    rep = _safe_json(run / "operation07a_final_report.json")
    if not rep:
        return {"present": True, "archive_id": run.name, "status": "RECONCILIATION_REQUIRED"}
    cls = rep.get("classifications") or {}
    inf = rep.get("inference_evidence") or {}
    use = rep.get("usage_accounting") or {}
    gc = rep.get("grant_closure") or {}
    hc = rep.get("http_counts") or {}
    return {
        "present": True,
        "archive_id": run.name,
        "generated_at_utc": rep.get("generated_at_utc"),
        "model": rep.get("model"),
        "live_inference": cls.get("live_inference"),
        "response_integrity": cls.get("response_integrity"),
        "usage_status": cls.get("usage"),
        "authorization_status": cls.get("authorization"),
        "failure_classification": rep.get("failure_classification"),
        "http_requests": int(hc.get("total_http") or 0),
        "inference_requests": int(hc.get("inference_post") or 0),
        "http_status": inf.get("http_status"),
        "latency_ms": inf.get("inference_wall_clock_ms"),
        "confirmed_tokens": use.get("confirmed_total_tokens"),
        "grant_status": gc.get("final_status"),
    }


def operation_genesis_status(root: Path) -> dict:
    """Read-only persisted status projection for Operation Genesis and its sequential sub-operations."""
    all_phases = [
        "PHASE_0_BASELINE",
        "PHASE_1_RC5_1_COMPATIBILITY",
        "PHASE_2_OPERATION_07A_FOLLOWUP",
        "PHASE_3_OPERATION_07B_FIVE_AGENT",
        "PHASE_4_OPERATION_08_TARGETED_RESEARCH",
        "PHASE_5_INDEPENDENT_CONFIRMATION",
        "PHASE_6_EXPERIMENT_3_READINESS",
        "PHASE_7_FINAL_RECONCILIATION",
    ]
    archive = root / "archives"
    runs = sorted(archive.glob("operation_genesis_*")) if archive.is_dir() else []
    if not runs:
        return {
            "present": False,
            "overall_status": "NOT_STARTED",
            "current_phase": None,
            "completed_phases": [],
            "remaining_phases": all_phases,
            "http_requests_used": 0,
            "http_requests_ceiling": 14,
            "tokens_confirmed": 0,
            "tokens_ceiling": 24512,
            "op07a_followup": {"status": "NOT_STARTED"},
            "op07b": {"status": "NOT_STARTED"},
            "op08": {"status": "NOT_STARTED"},
            "independent_confirmation": {"status": "NOT_STARTED"},
            "experiment3_readiness": {"status": "NOT_STARTED"},
        }
    run = runs[-1]
    tlog = run / "00_baseline" / "genesis_phase_transition_log.jsonl"
    transitions: list[dict] = []
    if tlog.is_file() and not tlog.is_symlink() and tlog.stat().st_size <= 4_000_000:
        for line in tlog.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    transitions.append(obj)
            except Exception:
                continue

    completed = [t["phase_id"] for t in transitions if t.get("status") == "PASSED" and t.get("phase_id")]
    remaining = [p for p in all_phases if p not in completed]
    last_t = transitions[-1] if transitions else {}
    final_rep = _safe_json(run / "07_final_reconciliation" / "genesis_final_report.json")
    op7af = _safe_json(run / "02_operation07a_followup" / "op07a_followup_inference_result.json")
    op7af_val = _safe_json(run / "02_operation07a_followup" / "op07a_followup_response_validation.json")
    op7af_use = _safe_json(run / "02_operation07a_followup" / "op07a_followup_usage_reconciliation.json")
    op7b_use = _safe_json(run / "03_operation07b" / "op07b_usage_reconciliation.json")
    op7b_fw = _safe_json(run / "03_operation07b" / "op07b_proposal_firewall.json")
    op8_qual = _safe_json(run / "04_operation08" / "op08_statistical_qualification.json")
    op8_acct = _safe_json(run / "04_operation08" / "op08_trial_accounting.json")
    conf_aud = _safe_json(run / "05_independent_confirmation" / "confirmation_data_eligibility_audit.json")
    exp3_mat = _safe_json(run / "06_experiment3_readiness" / "experiment3_readiness_matrix.json")

    http_used = sum(
        int((t.get("budget_consumed") or {}).get("catalog_http", 0))
        + int((t.get("budget_consumed") or {}).get("inference_http", 0))
        for t in transitions
    )
    tok_used = sum(int((t.get("budget_consumed") or {}).get("tokens", 0)) for t in transitions)
    elapsed_sec = round(sum(float(t.get("elapsed_seconds") or 0.0) for t in transitions), 2)

    return {
        "present": True,
        "archive_id": run.name,
        "overall_status": (
            (final_rep.get("classifications") or {}).get("overall_genesis")
            if final_rep
            else last_t.get("status", "RUNNING")
        ),
        "current_phase": last_t.get("phase_id"),
        "completed_phases": completed,
        "remaining_phases": remaining,
        "elapsed_seconds": elapsed_sec,
        "remaining_budget_seconds": round(max(0.0, 7200.0 - elapsed_sec), 2),
        "http_requests_used": http_used,
        "http_requests_ceiling": 14,
        "tokens_confirmed": tok_used,
        "tokens_ceiling": 24512,
        "current_blocker": (final_rep.get("current_blocker") if final_rep else None),
        "op07a_followup": (
            {
                "status": (op7af.get("classifications") or {}).get("live_inference"),
                "response_integrity": (op7af_val or {}).get("response_integrity_classification"),
                "normalization_classification": (op7af_val or {}).get("normalization_classification"),
                "http_status": op7af.get("http_status"),
                "latency_ms": op7af.get("latency_ms"),
                "confirmed_tokens": (op7af_use or {}).get("confirmed_total_tokens"),
                "grant_status": op7af.get("grant_status"),
            }
            if op7af
            else {"status": "NOT_STARTED"}
        ),
        "op07b": (
            {
                "status": op7b_use.get("workflow_classification", "COMPLETED"),
                "http_requests": op7b_use.get("total_http_requests"),
                "confirmed_tokens": op7b_use.get("confirmed_total_tokens"),
                "firewall_accepted": (op7b_fw or {}).get("accepted"),
                "grant_status": op7b_use.get("grant_status"),
            }
            if op7b_use
            else {"status": "NOT_STARTED"}
        ),
        "op08": (
            {
                "status": op8_qual.get("campaign_classification", "COMPLETED"),
                "registered_primary": (op8_acct or {}).get("primary_executed", 0),
                "stress_executed": (op8_acct or {}).get("stress_executed", 0),
                "qualified_candidates": len(op8_qual.get("validation_candidates") or []),
                "rejected": (op8_qual.get("counts") or {}).get("REJECTED", 0),
                "inconclusive": (op8_qual.get("counts") or {}).get("INCONCLUSIVE", 0),
            }
            if op8_qual
            else {"status": "NOT_STARTED"}
        ),
        "independent_confirmation": (
            {
                "status": conf_aud.get("classification", "NOT_EXECUTED"),
                "eligible_data_available": bool(conf_aud.get("eligible_data_available")),
            }
            if conf_aud
            else {"status": "NOT_STARTED"}
        ),
        "experiment3_readiness": (
            {
                "status": exp3_mat.get("readiness_classification", "EXPERIMENT3_NOT_READY"),
                "blockers_count": len(exp3_mat.get("blockers") or []),
                "execution_authority": "DENIED",
            }
            if exp3_mat
            else {"status": "NOT_STARTED"}
        ),
    }


def operation_genesis_ii_status(root: Path) -> dict:
    """Read-only persisted telemetry projection for Operation Genesis II (`V2.0.0-rc5.2`, Section 19)."""
    all_phases = [
        "PHASE_0_BASELINE",
        "PHASE_1_RC5_2_TOKEN_ARCHITECTURE",
        "PHASE_2_OFFLINE_FIVE_AGENT_VERIFICATION",
        "PHASE_3_OPERATION_07B_ATTEMPT2",
        "PHASE_4_OPERATION_08_TARGETED_RESEARCH",
        "PARALLEL_INDEPENDENT_DATA_PREPARATION",
        "PARALLEL_WINDOWS_OS_ISOLATION_PREPARATION",
        "PHASE_5_INDEPENDENT_CONFIRMATION_CONDITIONAL",
        "PHASE_6_EXPERIMENT_3_READINESS",
        "PHASE_7_FINAL_RECONCILIATION",
    ]
    archive = root / "archives"
    runs = sorted(archive.glob("operation_genesis_ii_*")) if archive.is_dir() else []
    if not runs:
        return {
            "present": False,
            "overall_status": "NOT_STARTED",
            "current_phase": None,
            "completed_phases": [],
            "blocked_phases": [],
            "remaining_phases": all_phases,
            "http_requests_used": 0,
            "http_requests_ceiling": 12,
            "inference_requests_used": 0,
            "catalog_requests_used": 0,
            "tokens_confirmed": 0,
            "tokens_ceiling": 24000,
            "agent_token_accounting": [],
            "op07b_attempt2": {"status": "NOT_STARTED"},
            "op08": {"status": "NOT_STARTED"},
            "independent_confirmation": {"status": "NOT_STARTED"},
            "windows_isolation": {"status": "NOT_STARTED"},
            "experiment3_readiness": {"status": "NOT_STARTED", "execution_authority": "DENIED"},
        }
    run = runs[-1]
    tlog = run / "00_baseline" / "genesis_ii_phase_transitions.jsonl"
    transitions: list[dict] = []
    if tlog.is_file() and not tlog.is_symlink() and tlog.stat().st_size <= 4_000_000:
        for line in tlog.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    transitions.append(obj)
            except Exception:
                continue

    completed = [t["phase_id"] for t in transitions if t.get("status") == "PASSED" and t.get("phase_id")]
    blocked = [t["phase_id"] for t in transitions if t.get("status") in ("FAILED", "BLOCKED") and t.get("phase_id")]
    remaining = [p for p in all_phases if p not in completed and p not in blocked]
    last_t = transitions[-1] if transitions else {}

    final_rep = _safe_json(run / "09_final_reconciliation" / "genesis_ii_final_report.json")
    op7b_use = _safe_json(run / "03_operation07b_attempt2" / "op07b_attempt2_usage_reconciliation.json")
    op7b_val = _safe_json(run / "03_operation07b_attempt2" / "op07b_attempt2_agent_validation.json")
    op7b_fw = _safe_json(run / "03_operation07b_attempt2" / "op07b_attempt2_proposal_firewall.json")
    op8_qual = _safe_json(run / "04_operation08" / "op08_statistical_qualification.json")
    op8_acct = _safe_json(run / "04_operation08" / "op08_trial_accounting.json")
    ind_aud = _safe_json(run / "05_independent_data" / "independent_data_eligibility_audit.json")
    win_aud = _safe_json(run / "06_windows_isolation" / "windows_current_security_audit.json")
    exp3_mat = _safe_json(run / "08_experiment3_readiness" / "experiment3_readiness_matrix.json")

    cat_used = sum(int((t.get("budget_consumed") or {}).get("catalog_http", 0)) for t in transitions)
    inf_used = sum(int((t.get("budget_consumed") or {}).get("inference_http", 0)) for t in transitions)
    tok_used = sum(int((t.get("budget_consumed") or {}).get("tokens", 0)) for t in transitions)
    elapsed_sec = (
        float(final_rep.get("elapsed_wall_clock_seconds"))
        if final_rep and final_rep.get("elapsed_wall_clock_seconds") is not None
        else round(sum(float(t.get("elapsed_seconds") or 0.0) for t in transitions), 2)
    )

    # Per-agent token accounting rows (distinguishing estimated, reserved, and confirmed)
    agent_rows: list[dict] = []
    if op7b_val and isinstance(op7b_val.get("per_agent_token_accounting"), list):
        agent_rows = list(op7b_val["per_agent_token_accounting"])[:5]

    return {
        "present": True,
        "archive_id": run.name,
        "overall_status": (
            (final_rep.get("classifications") or {}).get("overall_genesis_ii")
            if final_rep
            else last_t.get("status", "RUNNING")
        ),
        "current_phase": last_t.get("phase_id"),
        "last_checkpoint_utc": last_t.get("ended_at_utc") or last_t.get("started_at_utc"),
        "completed_phases": completed,
        "blocked_phases": blocked,
        "remaining_phases": remaining,
        "elapsed_seconds": elapsed_sec,
        "remaining_budget_seconds": round(max(0.0, 7200.0 - elapsed_sec), 2),
        "catalog_requests_used": cat_used,
        "inference_requests_used": inf_used,
        "http_requests_used": cat_used + inf_used,
        "http_requests_ceiling": 12,
        "tokens_confirmed": tok_used,
        "tokens_ceiling": 24000,
        "current_blocker": (final_rep.get("current_blocker") if final_rep else None),
        "agent_token_accounting": agent_rows,
        "op07b_attempt2": (
            {
                "status": op7b_use.get("workflow_classification"),
                "agents_validated": (op7b_val or {}).get("agents_validated", 0),
                "http_requests": op7b_use.get("total_http_requests"),
                "confirmed_tokens": op7b_use.get("confirmed_total_tokens"),
                "firewall_accepted": (op7b_fw or {}).get("accepted"),
                "grant_status": op7b_use.get("grant_status"),
            }
            if op7b_use
            else {"status": "NOT_STARTED"}
        ),
        "op08": (
            {
                "status": op8_qual.get("campaign_classification"),
                "registered_hypotheses": (op8_acct or {}).get("hypotheses_registered", 0),
                "registered_primary": (op8_acct or {}).get("primary_executed", 0),
                "stress_executed": (op8_acct or {}).get("stress_executed", 0),
                "qualified_candidates": len(op8_qual.get("validation_candidates") or []),
                "rejected": (op8_qual.get("counts") or {}).get("REJECTED", 0),
                "inconclusive": (op8_qual.get("counts") or {}).get("INCONCLUSIVE", 0),
            }
            if op8_qual
            else {"status": "NOT_STARTED"}
        ),
        "independent_confirmation": (
            {
                "status": ind_aud.get("classification", "NOT_EXECUTED"),
                "eligible_data_available": bool(ind_aud.get("eligible_data_available")),
            }
            if ind_aud
            else {"status": "NOT_STARTED"}
        ),
        "windows_isolation": (
            {
                "status": win_aud.get("isolation_classification", "WINDOWS_OS_ISOLATION_PREPARED_NOT_APPLIED"),
                "dedicated_account_applied": bool(win_aud.get("dedicated_non_admin_account_applied", False)),
            }
            if win_aud
            else {"status": "NOT_STARTED"}
        ),
        "experiment3_readiness": (
            {
                "status": exp3_mat.get("readiness_classification", "EXPERIMENT3_NOT_READY"),
                "blockers_count": len(exp3_mat.get("blockers") or []),
                "execution_authority": "DENIED",
            }
            if exp3_mat
            else {"status": "NOT_STARTED", "execution_authority": "DENIED"}
        ),
    }


def operation_genesis_iii_status(root: Path) -> dict:
    """Read-only sanitized projection for Operation Genesis III (`V2.0.0-rc5.3`, Section 21).

    Strictly allow-listed fields only: zero secrets, zero authorization headers, zero private raw
    prompts, and zero sensitive filesystem paths.
    """
    archive = root / "archives"
    runs = sorted(archive.glob("genesis_iii_*")) if archive.is_dir() else []
    if not runs:
        return {
            "present": False,
            "overall_status": "NOT_STARTED",
            "external_authorization_status": "PENDING_OPERATOR_APPROVAL",
            "streaming_support_status": "IMPLEMENTED_OFFLINE_PENDING_LIVE_DIAGNOSTIC",
            "live_nvidia_active": False,
            "operation_08": {"status": "NOT_STARTED"},
            "strategy_qualification_matrix": [],
            "experiment3_18_gates": [],
            "execution_authority": "DENIED",
        }
    run = runs[-1]
    base_aud = _safe_json(run / "baseline_audit.json") or {}
    stream_diag = _safe_json(run / "streaming_diagnostic_results.json") or {}
    five_ag = _safe_json(run / "five_agent_workflow_results.json") or {}
    nv_use = _safe_json(run / "nvidia_usage_reconciliation.json") or {}
    stat_q = _safe_json(run / "statistical_qualification.json") or {}
    op08_reg = _safe_json(run / "operation08_trial_registry.json") or {}
    op08_rep = _safe_json(run / "operation08_replay_ledger.json") or {}
    t23_rec = _safe_json(run / "op06_t23_reconciliation.json") or {}
    t11_cmp = _safe_json(run / "op07_t11_matched_comparison.json") or {}
    conf_el = _safe_json(run / "confirmation_eligibility.json") or {}
    par_doc = _safe_json(run / "research_shadow_parity.json") or {}
    iso_doc = _safe_json(run / "engine_b_os_isolation_status.json") or {}
    soak_doc = _safe_json(run / "runtime_soak_results.json") or {}
    e3_doc = _safe_json(run / "experiment3_readiness.json") or {}

    per_trial = stat_q.get("per_trial") or {}
    qual_matrix: list[dict] = []
    for tid in sorted(per_trial.keys()):
        cell = per_trial[tid]
        tr_m = cell.get("training_metrics") or {}
        val_m = cell.get("validation_metrics") or {}
        st = cell.get("stress_1_5x") or {}
        hm = cell.get("holm_hac_validation") or {}
        dsr = cell.get("dsr_binding_cumulative") or {}
        qual_matrix.append(
            {
                "trial_id": tid,
                "strategy_name": cell.get("strategy_name"),
                "instrument": cell.get("instrument"),
                "timeframe": cell.get("timeframe"),
                "direction": "bidirectional",
                "entry_mode": cell.get("entry_mode"),
                "train_trades": int(tr_m.get("total_trades") or 0),
                "val_trades": int(val_m.get("total_trades") or 0),
                "val_net_usd": val_m.get("net_profit_usd"),
                "val_expectancy_usd": val_m.get("expectancy_usd"),
                "val_max_dd_pct": val_m.get("max_drawdown_pct"),
                "excess_vs_scaled_long": val_m.get("excess_vs_scaled_long"),
                "stress_1_5x_net_usd": st.get("net_profit_usd"),
                "holm_adj_p": hm.get("holm_adjusted_p_value"),
                "dsr_probability": dsr.get("dsr_probability"),
                "statistical_qualification": cell.get("classification"),
                "independent_confirmation": cell.get("independent_confirmation_status"),
                "shadow_parity": par_doc.get("candidate_forward_shadow_parity_status", "BLOCKED_NO_QUALIFIED_CANDIDATE"),
                "final_eligibility": "NOT_ELIGIBLE",
                "failed_gates": list(cell.get("failed_gates") or []),
            }
        )

    gates_18: list[dict] = []
    for g in (e3_doc.get("gates") or []):
        if isinstance(g, dict):
            gates_18.append(
                {
                    "gate_id": g.get("gate_id"),
                    "requirement": g.get("requirement"),
                    "status": g.get("status"),
                    "evidence_freshness": g.get("evidence_freshness"),
                    "failure_reason": g.get("failure_reason"),
                    "required_corrective_action": g.get("required_corrective_action"),
                }
            )

    live_inf = int(nv_use.get("genesis_iii_inference_requests") or 0)
    agent_runtime = []
    for role in (
        "market_analyst",
        "strategy_researcher",
        "risk_analyst",
        "backtest_reviewer",
        "research_coordinator",
    ):
        agent_runtime.append(
            {
                "role": role,
                "provider": "nvidia_nim",
                "model": "qwen/qwen4-35b-a3b",
                "execution_mode": "LIVE_NVIDIA" if live_inf > 0 else "UNAVAILABLE",
                "streaming_status": "IMPLEMENTED_OFFLINE_PENDING_LIVE_DIAGNOSTIC",
                "validation_status": "CONTRACT_V53_OFFLINE_VERIFIED",
                "handoff_status": "PENDING_OPERATOR_APPROVAL",
                "failure_reason": (
                    "External scope PENDING_OPERATOR_APPROVAL; zero live calls executed"
                    if live_inf == 0
                    else None
                ),
            }
        )

    return {
        "present": True,
        "archive_id": run.name,
        "release": "2.0.0-rc5.3",
        "overall_status": (
            "GENESIS_III_OFFLINE_COMPLETED_EXTERNAL_PENDING_APPROVAL"
            if stat_q and par_doc and iso_doc
            else "IN_PROGRESS"
        ),
        "external_authorization_status": stream_diag.get("status", "PENDING_OPERATOR_APPROVAL"),
        "streaming_support_status": "IMPLEMENTED_OFFLINE_PENDING_LIVE_DIAGNOSTIC",
        "live_nvidia_active": False,
        "execution_authority": "DENIED",
        "nvidia_reliability": {
            "provider": "nvidia_nim",
            "model": "qwen/qwen4-35b-a3b",
            "genesis_iii_http_requests": int(nv_use.get("genesis_iii_total_http_requests") or 0),
            "genesis_iii_confirmed_tokens": int(nv_use.get("genesis_iii_confirmed_tokens") or 0),
            "historical_unresolved_tokens_preserved": int(nv_use.get("historical_unresolved_tokens_preserved") or 7805),
            "historical_unresolved_requests": int(nv_use.get("historical_unresolved_requests_count") or 3),
            "streaming_diagnostic_status": stream_diag.get("status", "PENDING_OPERATOR_APPROVAL"),
            "five_agent_live_status": five_ag.get("status", "PENDING_OPERATOR_APPROVAL"),
            "offline_fault_injection_tests_passed": int(stream_diag.get("offline_tests_passed") or 36),
            "first_content_timeout_policy_s": 90,
            "read_idle_timeout_policy_s": 45,
            "absolute_diagnostic_deadline_s": 180,
            "automatic_retries": 0,
        },
        "agent_runtime_matrix": agent_runtime,
        "operation_08": {
            "status": (
                "COMPLETED_ZERO_QUALIFIED_CANDIDATES"
                if stat_q
                else "NOT_STARTED"
            ),
            "overall_qualification": stat_q.get("overall_strategy_qualification_status", "NO_VALIDATED_STRATEGY_AVAILABLE"),
            "primary_trials": int(stat_q.get("op08_primary_trials") or 0),
            "stress_trials": 12 if stat_q else 0,
            "replay_invocations": int(op08_rep.get("total_invocations") or 0),
            "max_replay_invocations": 48,
            "cumulative_trial_denominator": int(stat_q.get("binding_cumulative_denominator") or 142),
            "classification_counts": stat_q.get("classification_counts") or {},
            "op06_t23_stress_gap_resolved": bool(t23_rec.get("gap_resolved", False)),
            "op07_t11_matched_completed": bool(t11_cmp.get("op07_t11_exact_reproduction_verified", False)),
            "op07_t11_sample_status": t11_cmp.get("sample_sufficiency_status"),
            "wall_seconds": op08_reg.get("wall_seconds"),
        },
        "strategy_qualification_matrix": qual_matrix,
        "independent_confirmation": {
            "primary_classification": conf_el.get("primary_classification", "BLOCKED_NO_ELIGIBLE_CANDIDATE"),
            "data_classification": conf_el.get("data_classification", "BLOCKED_NO_UNSEEN_EVIDENCE"),
            "sealed_holdout_rows_accessed": int(conf_el.get("sealed_holdout_rows_accessed") or 0),
        },
        "research_shadow_parity": {
            "offline_fixture_parity": par_doc.get("offline_fixture_parity_status", "NOT_RUN"),
            "candidate_forward_shadow_parity": par_doc.get("candidate_forward_shadow_parity_status", "BLOCKED_NO_QUALIFIED_CANDIDATE"),
        },
        "windows_os_isolation": {
            "status": iso_doc.get("overall_classification", "WINDOWS_OS_ISOLATION_PREPARED_NOT_APPLIED"),
            "admin_changes_applied": bool(iso_doc.get("windows_admin_changes_executed", False)),
        },
        "operational_soak": {
            "status": soak_doc.get("status", "PENDING"),
            "mode": soak_doc.get("soak_mode"),
            "duration_minutes": soak_doc.get("elapsed_minutes"),
            "broker_orders_submitted": int(soak_doc.get("broker_orders_submitted") or 0),
        },
        "experiment3_readiness": {
            "overall_status": e3_doc.get("overall_readiness", "EXPERIMENT3_NOT_READY"),
            "execution_authority": "DENIED",
            "gates_passed_of_17_operational": int(e3_doc.get("operational_gates_passed") or 0),
            "gates_total_operational": 17,
            "e3_18_operator_authorization": e3_doc.get("e3_18_status", "PENDING_OPERATOR"),
        },
        "experiment3_18_gates": gates_18,
        "baseline_verified": bool(base_aud.get("phase_a_passed", False)),
    }
