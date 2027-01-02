"""CONFLUENCE AI V2.2.0 — Production Hybrid Five-Agent Research Orchestrator (Operation Synapse).

Promotes the complete five-agent NVIDIA NIM + Deterministic Backtesting research workflow into
version-controlled production code shared by:
  - Phase C controlled live five-agent verification (`engine.cli phase-c-run`)
  - Phase D dashboard-authorized hybrid research sessions (`engine.cli engine-b-hybrid-run`)
  - Offline mock SSE and fault-injection acceptance tests (zero live HTTP)

NON-NEGOTIABLE ARCHITECTURAL & SAFETY INVARIANTS:
  - Single NVIDIA model performs five specialized sequential roles (never falsely advertised as
    five independent AI models); zero automatic model switching, zero retries, zero silent fallback.
  - Strict pre-exposure data boundary (`< 2026-09-28T00:00:00Z`); zero sealed holdout access;
    zero raw OHLCV rows, local paths, broker accounts, or credentials transmitted externally.
  - Every agent response passes unmodified strict Pydantic v5.3 + DeterministicEvidenceGuard
    validation BEFORE any downstream agent or deterministic stage consumes it.
  - Deterministic proposal firewall, historical backtester, and frozen statistical qualification
    thresholds remain the sole numerical authority.
  - A rejected historical trading hypothesis is classified as `research_strategy_rejection`
    (a valid scientific research outcome, NOT an external provider failure).
  - Never mutates `web/.env`, never resets the circuit breaker, never alters prior unresolved
    reservations, and never authorizes broker execution or automatic strategy promotion.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal

import httpx
import pandas as pd

from agents.budget_ledger import SharedBudgetLedger
from agents.compact_semantic_contracts import (
    COMPACT_SEMANTIC_CONTRACT_VERSION,
    RESPONSE_MODE_JSON_OBJECT_COMPACT,
    RESPONSE_MODE_JSON_SCHEMA_STRICT,
    RESPONSE_MODE_PROMPT_ONLY,
    compute_compact_contract_fingerprint,
    summarize_field_provenance,
    validate_compact_and_assemble_v53,
)
from agents.evidence_guard import validate_research_objective_scope
from agents.external_grants import ExternalGrantStore, compute_job_config_fingerprint
from agents.external_request_policy import ExternalRequestCategory
from agents.memory import ResearchMemoryEntry, ResearchMemoryStore
from agents.multiple_testing import TrialRegistryStore, compute_deflated_sharpe_ratio
from agents.phase_c_prompts import (
    COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION,
    PHASE_C_PROMPT_CONTRACT_VERSION,
    audit_compact_v1_prompt_headroom,
    audit_prompt_against_v53_contract,
    build_backtest_reviewer_compact_v1_prompt,
    build_backtest_reviewer_v53_prompt,
    build_market_analyst_compact_v1_prompt,
    build_market_analyst_v53_prompt,
    build_phase_b2_diagnostic_prompt,
    build_phase_b2c_compact_diagnostic_prompt,
    build_research_coordinator_compact_v1_prompt,
    build_research_coordinator_v53_prompt,
    build_risk_analyst_compact_v1_prompt,
    build_risk_analyst_v53_prompt,
    build_strategy_researcher_compact_v1_prompt,
    build_strategy_researcher_v53_prompt,
    diagnose_validation_failures_sanitized,
)
from agents.providers.bounded_transport import (
    DEFAULT_INTER_AGENT_PACING_SECONDS,
    DEFAULT_NVIDIA_CHAT_ENDPOINT,
    LEGACY_QWEN_STREAMING_MARKER_REL,
    STREAMING_DIAGNOSTIC,
    STREAMING_RESEARCH,
    Incomplete,
    build_model_structured_output_marker,
    build_model_workflow_marker,
    get_model_capabilities,
    get_preferred_response_mode,
    pace_between_sequential_requests,
    streaming_verification_marker_rel,
    structured_output_verification_marker_rel,
    verify_model_streaming_marker,
    verify_model_structured_output_marker,
    verify_model_workflow_marker,
    workflow_verification_marker_rel,
)
from agents.providers.structured_schema import (
    build_provider_response_format_for_role,
    estimate_schema_overhead_tokens,
)
from agents.providers.nvidia_nim import (
    NimRequestDiagnosticsError,
    NvidiaNimConfig,
    NvidiaNimProvider,
    sanitize_error_text,
)
from agents.research_workflow import InterAgentMessage, validate_ai_research_proposal
from agents.statistical_audit import (
    FROZEN_RC3_QUALIFICATION_THRESHOLDS,
    classify_strategy_qualification,
)
from agents.structured_contracts import (
    CONTRACT_SCHEMA_VERSION,
    build_streaming_diagnostic_package,
    validate_agent_contract_response,
)
from agents.worker import BackgroundResearchWorker, QueuedResearchJob, _job_config_dict
from engine.data.protocol import PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE, build_evaluation_manifest_and_slice
from engine.execution.research_sessions import (
    SEALED_HOLDOUT_CUTOFF_UTC,
    STRATEGY_FAMILY_LABELS,
    ResearchSessionStore,
    _canonical_candidate_fingerprint,
    _normalize_risk_dict,
    _normalize_validated_params,
    analyze_prior_research_memory,
    discover_approved_xauusd_datasets,
    evaluate_single_xauusd_candidate,
)
from engine.features.technical import atr as compute_atr
from engine.features.technical import log_returns
from engine.storage import ResearchStorage

HYBRID_ORCHESTRATOR_VERSION = "v2.2.0-hybrid-orchestrator-v1"
DEFAULT_HYBRID_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
HYBRID_MAX_INFERENCE_REQUESTS = 5
HYBRID_MAX_CATALOG_REQUESTS = 0
HYBRID_MAX_TOTAL_HTTP_REQUESTS = 5
HYBRID_MAX_TOKENS = 12000
HYBRID_GRANT_TTL_SECONDS = 900

StageStatus = Literal["waiting", "running", "completed", "rejected", "failed", "skipped", "cancelled"]

FailureClassification = Literal[
    "provider_availability_failure",
    "provider_rejection",
    "transport_failure",
    "timeout",
    "schema_violation",
    "semantic_evidence_violation",
    "proposal_rejection",
    "budget_rejection",
    "authorization_failure",
    "local_worker_failure",
    "research_strategy_rejection",
]

HYBRID_STAGE_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("PREPARING_EVIDENCE", "Preparing evidence"),
    ("MARKET_ANALYST", "Market Analyst"),
    ("STRATEGY_RESEARCHER", "Strategy Researcher"),
    ("RISK_ANALYST", "Risk Analyst"),
    ("DETERMINISTIC_VALIDATION", "Deterministic validation"),
    ("HISTORICAL_BACKTESTING", "Historical backtesting"),
    ("BACKTEST_REVIEWER", "Backtest Reviewer"),
    ("RESEARCH_COORDINATOR", "Research Coordinator"),
    ("MEMORY_REVIEW", "Memory review"),
    ("FINAL_RECONCILIATION", "Final reconciliation"),
)

AGENT_ROLE_LABELS: dict[str, str] = {
    "market_analyst": "Market Analyst",
    "strategy_researcher": "Strategy Researcher",
    "risk_analyst": "Risk Analyst",
    "backtest_reviewer": "Backtest Reviewer",
    "research_coordinator": "Research Coordinator",
}


class HybridStageError(RuntimeError):
    """Structured fail-closed stage exception carrying an explicit Section 11 failure taxonomy class."""

    def __init__(
        self,
        message: str,
        *,
        stage_id: str,
        classification: FailureClassification,
        details: dict[str, Any] | None = None,
        count_as_provider_failure: bool = True,
    ) -> None:
        super().__init__(message)
        self.stage_id = stage_id
        self.classification = classification
        self.details = dict(details or {})
        self.count_as_provider_failure = count_as_provider_failure


def expected_reasoning_config_for_model(model: str) -> dict[str, Any] | None:
    """Return the verified model-specific reasoning payload config required for streaming calls."""
    caps = get_model_capabilities(model)
    if caps is None:
        return None
    if isinstance(caps.get("reasoning"), dict) and caps["reasoning"]:
        return dict(caps["reasoning"])
    return None


def classify_nim_exception(exc: Exception) -> FailureClassification:
    """Map an NVIDIA transport/provider/budget/auth exception to the exact Section 11 taxonomy."""
    if isinstance(exc, HybridStageError):
        return exc.classification
    if isinstance(exc, NimRequestDiagnosticsError):
        status = exc.http_status
        cat = str(exc.error_category or "").lower()
        tfail = str(exc.transport_failure_type or "").lower()
        msg = str(exc).lower()
        if tfail == "invalid_structured_json" or cat == "invalid_structured_json":
            return "schema_violation"
        if status in (429, 502, 503, 504, 529) or "overloaded" in msg or "rate_limit" in cat:
            return "provider_availability_failure"
        if "timeout" in tfail or "timeout" in cat or "deadline" in msg:
            return "timeout"
        if status in (400, 401, 403, 404, 422) or tfail == "sse_provider_error":
            return "provider_rejection"
        if "missing_usage" in tfail or "usage" in cat:
            return "transport_failure"
        return "transport_failure"
    msg = str(exc).lower()
    if "grant" in msg or "verification marker" in msg or "not verified" in msg or "unauthorized" in msg:
        return "authorization_failure"
    if "budget" in msg or "circuit breaker" in msg or "daily_request" in msg or "daily_token" in msg:
        return "budget_rejection"
    if "timeout" in msg or "deadline" in msg:
        return "timeout"
    return "local_worker_failure"


def classify_contract_rejection(rejection_reasons: list[str]) -> FailureClassification:
    """Distinguish pure schema/JSON violations from semantic/evidence/scope violations."""
    semantic_prefixes = (
        "evidence_guard:",
        "fabricated_evidence_references:",
        "numeric_mismatch:",
        "missing_required_numeric_claim:",
        "prohibited_",
        "undeclared_or_mismatched_agent_identity:",
    )
    for r in rejection_reasons:
        if any(str(r).startswith(p) for p in semantic_prefixes):
            return "semantic_evidence_violation"
    return "schema_violation"


def collect_historical_fingerprints_and_tested_summary(
    storage: ResearchStorage,
    mem_analysis: dict[str, Any],
) -> tuple[set[str], list[str]]:
    """Collect all historical canonical fingerprints & concise tested signatures to prevent duplicates."""
    fps: set[str] = set(mem_analysis.get("evaluated_fingerprints") or [])
    tested_sigs: list[str] = []

    sess_root = storage.resolve_safe_path(Path("experiments/research_sessions"))
    if sess_root.is_dir():
        for cand_file in sorted(sess_root.glob("*/candidates/*.json")):
            try:
                cd = json.loads(cand_file.read_text(encoding="utf-8"))
                if str(cd.get("symbol") or "").upper() != "XAUUSD":
                    continue
                if cd.get("canonical_fingerprint"):
                    fps.add(str(cd["canonical_fingerprint"]))
                sname = str(cd.get("strategy_name") or "").lower()
                tf = str(cd.get("timeframe") or "").upper()
                params = cd.get("params") or {}
                risk = cd.get("risk_config") or {}
                if sname and tf:
                    fps.add(_canonical_candidate_fingerprint("XAUUSD", tf, sname, params, risk))
                    p_compact = ",".join(f"{k}={v}" for k, v in sorted(params.items()) if k != "allow_short")
                    tested_sigs.append(f"{sname}@{tf}({p_compact})")
            except Exception:
                continue

    for tr in TrialRegistryStore(storage).read_all():
        if str(tr.symbol or "").upper() != "XAUUSD":
            continue
        if tr.canonical_experiment_fingerprint:
            fps.add(str(tr.canonical_experiment_fingerprint))
        if tr.strategy_spec_id:
            fps.add(str(tr.strategy_spec_id))

    unique_sigs = list(dict.fromkeys(tested_sigs))
    return fps, unique_sigs


def build_pre_exposure_evidence_bundle(
    storage: ResearchStorage,
    *,
    dataset_storage: ResearchStorage | None = None,
) -> dict[str, Any]:
    """Compute strictly pre-exposure (< 2026-09-28 UTC) XAUUSD summary stats & eligible memory digest.

    NEVER accesses sealed holdout rows and NEVER puts raw OHLCV rows into outbound context.
    """
    ds_store = dataset_storage or storage
    datasets = discover_approved_xauusd_datasets(ds_store, exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC)
    required_tfs = ("H1", "H4", "M15")
    missing_tfs = [tf for tf in required_tfs if tf not in datasets]
    if missing_tfs:
        raise HybridStageError(
            f"Required pre-exposure XAUUSD datasets unavailable: {missing_tfs}",
            stage_id="PREPARING_EVIDENCE",
            classification="local_worker_failure",
            count_as_provider_failure=False,
        )

    cutoff_ts = pd.Timestamp(SEALED_HOLDOUT_CUTOFF_UTC)
    tf_stats: dict[str, dict[str, Any]] = {}
    for tf in required_tfs:
        ds = datasets[tf]
        p = ds_store.resolve_safe_path(Path(ds["dataset_path"]))
        df_full = pd.read_parquet(p)
        eligible_df, train_df, val_df, _ho, _man = build_evaluation_manifest_and_slice(
            df_full,
            symbol="XAUUSD",
            timeframe=tf,
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            storage=ds_store,
            dataset_id=ds["filename"],
            dataset_sha256=ds["sha256"],
            end_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            unlock_final_holdout=False,
            fail_on_holdout_exposure_overlap=False,
        )
        if train_df is None or val_df is None:
            raise HybridStageError(
                f"Failed to build chronological pre-exposure slice for XAUUSD {tf}",
                stage_id="PREPARING_EVIDENCE",
                classification="local_worker_failure",
                count_as_provider_failure=False,
            )
        if pd.to_datetime(train_df["timestamp_utc"], utc=True).max() >= cutoff_ts:
            raise HybridStageError(
                f"Holdout cutoff boundary violated in XAUUSD {tf} training slice!",
                stage_id="PREPARING_EVIDENCE",
                classification="local_worker_failure",
                count_as_provider_failure=False,
            )
        if pd.to_datetime(val_df["timestamp_utc"], utc=True).max() >= cutoff_ts:
            raise HybridStageError(
                f"Holdout cutoff boundary violated in XAUUSD {tf} validation slice!",
                stage_id="PREPARING_EVIDENCE",
                classification="local_worker_failure",
                count_as_provider_failure=False,
            )

        rets = log_returns(train_df["close"]).dropna()
        lag1 = float(rets.autocorr(lag=1)) if len(rets) > 10 else 0.0
        atr14 = compute_atr(train_df, 14).dropna()
        atr_pct = float((atr14 / train_df["close"].loc[atr14.index]).mean() * 100.0) if len(atr14) else 0.0
        spread_col = train_df["spread"] if "spread" in train_df.columns else pd.Series(dtype=float)
        mean_spread_pts = float(spread_col.mean()) if len(spread_col) else 0.0
        zero_spread_pct = float((spread_col <= 0).mean() * 100.0) if len(spread_col) else 0.0

        tf_stats[tf] = {
            "evidence_id": f"ev:xauusd:{tf.lower()}_pre_exposure",
            "bars": int(len(eligible_df)),
            "train_bars": int(len(train_df)),
            "val_bars": int(len(val_df)),
            "train_start_utc": pd.Timestamp(train_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
            "train_end_utc": pd.Timestamp(train_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
            "val_start_utc": pd.Timestamp(val_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
            "val_end_utc": pd.Timestamp(val_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
            "train_lag1_autocorr": round(lag1, 5),
            "train_mean_atr_pct": round(atr_pct, 4),
            "train_mean_spread_pts": round(mean_spread_pts, 1),
            "train_zero_spread_pct": round(zero_spread_pct, 1),
            "holdout_rows_accessed": 0,
        }

    mem_analysis = analyze_prior_research_memory(storage, symbol="XAUUSD")
    trials_before = int(TrialRegistryStore(storage).summarize_counts().get("statistical_n_trials") or 0)
    hist_fps, tested_sigs = collect_historical_fingerprints_and_tested_summary(storage, mem_analysis)

    fam_compact: dict[str, dict[str, Any]] = {}
    verified_mem_ids: list[str] = []
    for fk, fd in (mem_analysis.get("family_diagnostics") or {}).items():
        mids = list(fd.get("memory_entry_ids") or [])[:3]
        verified_mem_ids.extend(mids)
        fam_compact[fk] = {
            "obs": int(fd.get("observations") or 0),
            "prom": int(fd.get("promising_count") or 0),
            "neg": int(fd.get("rejected_negative_count") or 0),
            "dd_breach": int(fd.get("drawdown_breach_count") or 0),
            "cost_fail": int(fd.get("cost_failure_count") or 0),
            "best_val_usd": round(float(fd.get("best_val_net_usd") or 0.0), 2),
            "max_dd_pct": round(float(fd.get("max_dd_observed_pct") or 0.0), 2),
            "mem_ids": mids,
        }

    known_evidence_ids = sorted(
        set(
            [
                "ev:xauusd:h1_pre_exposure",
                "ev:xauusd:h4_pre_exposure",
                "ev:xauusd:m15_pre_exposure",
                "ev:memory:v213_xauusd_summary",
                *verified_mem_ids,
            ]
        )
    )

    expected_a1_numeric = {
        "h1_pre_exposure_bars": tf_stats["H1"]["bars"],
        "eligible_memory_records": int(mem_analysis.get("eligible_memory_records_analyzed") or 0),
        "cumulative_unique_trials": trials_before,
        "holdout_rows_accessed": 0,
    }

    return {
        "datasets": datasets,
        "tf_stats": tf_stats,
        "mem_analysis": mem_analysis,
        "family_compact": fam_compact,
        "known_evidence_ids": known_evidence_ids,
        "expected_a1_numeric": expected_a1_numeric,
        "trials_before": trials_before,
        "historical_fingerprints": hist_fps,
        "tested_signatures": tested_sigs,
    }


def _init_stage_list() -> list[dict[str, Any]]:
    return [
        {
            "id": stage_id,
            "label": label,
            "status": "waiting",
            "started_at_utc": None,
            "ended_at_utc": None,
            "detail": None,
        }
        for stage_id, label in HYBRID_STAGE_DEFINITIONS
    ]


def _set_stage(
    stages: list[dict[str, Any]],
    stage_id: str,
    status: StageStatus,
    *,
    detail: str | None = None,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    for st in stages:
        if st["id"] == stage_id:
            if status == "running" and st["started_at_utc"] is None:
                st["started_at_utc"] = now_iso
            if status in ("completed", "rejected", "failed", "skipped", "cancelled"):
                if st["started_at_utc"] is None:
                    st["started_at_utc"] = now_iso
                st["ended_at_utc"] = now_iso
            st["status"] = status
            if detail is not None:
                st["detail"] = detail[:240]
            return


def _skip_remaining_waiting_stages(stages: list[dict[str, Any]], *, status: StageStatus = "skipped", detail: str) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    for st in stages:
        if st["status"] == "waiting":
            st["status"] = status
            st["ended_at_utc"] = now_iso
            st["detail"] = detail[:240]


def _build_validated_agent_summary(role: str, agent_rec: dict[str, Any]) -> dict[str, Any]:
    """Extract concise, trader-readable, evidence-supported agent summary (ZERO raw CoT or secrets)."""
    vp = agent_rec.get("validated_payload") or {}
    ho = vp.get("handoff") if isinstance(vp.get("handoff"), dict) else {}
    verdict = vp.get("risk_verdict") or vp.get("review_verdict") or vp.get("strategy_eligibility")
    return {
        "role": role,
        "label": AGENT_ROLE_LABELS.get(role, role),
        "status": "completed" if agent_rec.get("passed") else "failed",
        "request_id": agent_rec.get("request_id"),
        "returned_model": agent_rec.get("returned_model"),
        "findings": list(vp.get("findings") or [])[:4],
        "evidence_references": list(vp.get("evidence_references") or [])[:6],
        "uncertainty": list(vp.get("uncertainty") or [])[:3],
        "limitations": list(vp.get("limitations") or [])[:3],
        "risk_concerns": list(vp.get("risk_concerns") or [])[:3],
        "proposed_research_action": vp.get("proposed_research_action"),
        "confidence": vp.get("confidence"),
        "verdict": verdict,
        "handoff_next_role": ho.get("next_role"),
        "handoff_summary": ho.get("summary"),
        "handoff_checks": list(ho.get("required_checks") or [])[:4],
        "prompt_tokens": agent_rec.get("prompt_tokens"),
        "completion_tokens": agent_rec.get("completion_tokens"),
        "total_tokens": agent_rec.get("total_tokens"),
        "first_content_ms": agent_rec.get("first_content_ms"),
        "total_ms": agent_rec.get("total_ms"),
        "normalization_classification": agent_rec.get("normalization_classification"),
        "evidence_guard_passed": agent_rec.get("evidence_guard_passed"),
        "rejection_reasons": list(agent_rec.get("rejection_reasons") or []),
    }


def build_hybrid_session_report(
    *,
    session_id: str,
    job_id: str,
    authorization_id: str,
    grant_id: str,
    objective: str,
    provider_label: str,
    model: str,
    is_mock: bool,
    started_at_utc: str,
    completed_at_utc: str,
    total_wall_seconds: float,
    verdict: str,
    terminal_state: str,
    failure_classification: str | None,
    halted_stage: str | None,
    halted_error: dict[str, Any] | None,
    bundle: dict[str, Any] | None,
    stages: list[dict[str, Any]],
    agent_results: dict[str, Any],
    agent_summaries: list[dict[str, Any]],
    inter_agent_messages: list[dict[str, Any]],
    proposal_firewall: dict[str, Any] | None,
    duplicate_check: dict[str, Any] | None,
    frozen_manifest: dict[str, Any] | None,
    bt_clean: dict[str, Any] | None,
    dsr_result: dict[str, Any] | None,
    memory_admission: dict[str, Any] | None,
    n_trials_before: int,
    n_trials_after: int,
    token_totals: dict[str, Any],
    budget_reconciliation: dict[str, Any],
    grant_closure: dict[str, Any],
    pacing_records: list[dict[str, Any]],
    prompt_headroom_observed: dict[str, Any],
    markers_preservation: dict[str, Any],
    pass_criteria_15: dict[str, bool],
    response_generation_mode: str = RESPONSE_MODE_JSON_SCHEMA_STRICT,
    compact_contract_version: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Construct the complete Section 22 31-section trader-friendly hybrid report (JSON + Markdown).

    Preserves full backward compatibility with V2.1.3 `ResearchSessionReportModal` fields while
    providing all 31 required Section 22 sections and strict epistemic separation.
    """
    a1 = (agent_results.get("market_analyst") or {}).get("validated_payload") or {}
    a2 = (agent_results.get("strategy_researcher") or {}).get("validated_payload") or {}
    a3 = (agent_results.get("risk_analyst") or {}).get("validated_payload") or {}
    a4 = (agent_results.get("backtest_reviewer") or {}).get("validated_payload") or {}
    a5 = (agent_results.get("research_coordinator") or {}).get("validated_payload") or {}

    prop = a2.get("proposal") if isinstance(a2.get("proposal"), dict) else None
    tm = (bt_clean or {}).get("training_metrics") if isinstance(bt_clean, dict) else None
    vm = (bt_clean or {}).get("validation_metrics") if isinstance(bt_clean, dict) else None
    cs = (bt_clean or {}).get("cost_stress") if isinstance(bt_clean, dict) else None
    bm = (bt_clean or {}).get("benchmark_comparison") if isinstance(bt_clean, dict) else None
    sv = (bt_clean or {}).get("statistical_validation") if isinstance(bt_clean, dict) else None
    qual = (bt_clean or {}).get("qualification") if isinstance(bt_clean, dict) else None
    ds_info = (bt_clean or {}).get("dataset") if isinstance(bt_clean, dict) else None
    cand = (frozen_manifest or {}).get("candidate") if isinstance(frozen_manifest, dict) else None

    qual_status = (qual or {}).get("status") if isinstance(qual, dict) else None
    qualified_count = 1 if qual_status == "VALIDATION_CANDIDATE" else 0
    inconclusive_count = 1 if qual_status == "INCONCLUSIVE" else 0
    rejected_count = 1 if (qual_status is not None and qual_status not in ("VALIDATION_CANDIDATE", "INCONCLUSIVE")) else 0

    h1_stats = ((bundle or {}).get("tf_stats") or {}).get("H1") or {}
    hist_period = (
        f"Pre-exposure XAUUSD training/validation ({h1_stats.get('train_start_utc', 'N/A')[:10]} to "
        f"{h1_stats.get('val_end_utc', '2026-09-27')[:10]}; sealed holdout >= {SEALED_HOLDOUT_CUTOFF_UTC} LOCKED)"
    )

    limitations: list[str] = []
    for role_payload in (a1, a2, a3, a4, a5):
        for lim in role_payload.get("limitations") or []:
            if isinstance(lim, str) and lim.strip() and lim not in limitations:
                limitations.append(lim.strip())
    if not limitations:
        limitations = [
            "Repeatedly examined pre-exposure validation partition is development evidence, not independent confirmation.",
            f"Sealed holdout partition (>= {SEALED_HOLDOUT_CUTOFF_UTC}) remains strictly locked with zero rows accessed.",
        ]

    lessons: list[str] = []
    if qual_status:
        failed_gates = list((qual or {}).get("failed_gates") or [])
        lessons.append(
            f"Deterministic qualification classified {(bt_clean or {}).get('strategy_name')} ({(bt_clean or {}).get('timeframe')}) "
            f"as {qual_status}" + (f" (failed gates: {', '.join(failed_gates)})." if failed_gates else ".")
        )
    for c_item in (a5.get("consensus") or [])[:3]:
        if isinstance(c_item, str) and c_item.strip():
            lessons.append(c_item.strip())
    if halted_error and halted_error.get("message"):
        lessons.append(f"Cycle halted safely at {halted_stage}: {halted_error.get('message')}")

    next_direction = (
        a5.get("proposed_research_action")
        or a4.get("proposed_research_action")
        or a1.get("proposed_research_action")
        or "Review deterministic evidence and continue bounded pre-exposure research before any independent confirmation."
    )

    # Exact Section 22 31-section structured payload (never fabricates missing metrics as zero!)
    sections_31: dict[str, Any] = {
        "01_research_objective": objective,
        "02_provider_and_model": {
            "provider": provider_label,
            "model": model,
            "inference_origin": "mock_sse_deterministic" if is_mock else "nvidia_nim_live",
            "architecture_disclosure": "One verified NVIDIA NIM model performing five specialized sequential roles (not five separate AI models).",
            "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
        },
        "03_research_scope": {
            "instrument": "XAUUSD",
            "permitted_partition": "Pre-exposure training & validation only (< 2026-09-28T00:00:00Z)",
            "sealed_holdout_locked": True,
            "holdout_rows_accessed": 0,
            "broker_execution_authority": "DENIED",
            "auto_strategy_promotion": "PROHIBITED",
        },
        "04_historical_period": {
            "summary": hist_period,
            "training_period": (ds_info or {}).get("training_period") if isinstance(ds_info, dict) else None,
            "validation_period": (ds_info or {}).get("validation_period") if isinstance(ds_info, dict) else None,
            "exclusive_holdout_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
        },
        "05_previous_evidence_utilized": {
            "eligible_memory_records_analyzed": int(((bundle or {}).get("mem_analysis") or {}).get("eligible_memory_records_analyzed") or 0),
            "historical_fingerprints_checked": int((duplicate_check or {}).get("checked_against_count") or len((bundle or {}).get("historical_fingerprints") or [])),
            "parent_memory_ids": list((cand or {}).get("parent_memory_ids") or []),
            "evidence_ids_referenced": sorted(
                set(r for s in agent_summaries for r in (s.get("evidence_references") or []))
            ),
        },
        "06_individual_ai_agent_findings": agent_summaries,
        "07_inter_agent_handoff_summaries": [
            {
                "sender": m.get("sender_role"),
                "recipient": m.get("recipient_role"),
                "summary": ((m.get("payload") or {}).get("handoff") or {}).get("summary"),
                "required_checks": ((m.get("payload") or {}).get("handoff") or {}).get("required_checks") or [],
                "evidence_ids": m.get("referenced_evidence_ids") or [],
                "request_id": (m.get("payload") or {}).get("request_id"),
            }
            for m in inter_agent_messages
        ],
        "08_proposed_strategy": {
            "epistemic_classification": "AI_GENERATED_HYPOTHESIS",
            "proposal_id": (prop or {}).get("proposal_id"),
            "strategy_name": (cand or {}).get("strategy_name") or (prop or {}).get("strategy_name"),
            "research_family": (cand or {}).get("family") or (prop or {}).get("research_family"),
            "instrument": (prop or {}).get("instrument") or "XAUUSD",
            "timeframe": (cand or {}).get("timeframe") or (prop or {}).get("timeframe"),
            "params": (cand or {}).get("params") or (prop or {}).get("strategy_params"),
            "risk_config": (cand or {}).get("risk"),
            "canonical_fingerprint": (duplicate_check or {}).get("canonical_fingerprint"),
            "manifest_sha256": (frozen_manifest or {}).get("manifest_sha256"),
        },
        "09_strategy_rationale": {
            "rationale": (prop or {}).get("rationale"),
            "baseline_reference": a2.get("baseline_reference"),
            "single_changed_factor": a2.get("single_changed_factor"),
            "falsification_criteria": a2.get("falsification_criteria") or (prop or {}).get("falsification_criteria"),
        },
        "10_deterministic_firewall_decision": {
            "accepted": (proposal_firewall or {}).get("accepted"),
            "rejection_reasons": list((proposal_firewall or {}).get("rejection_reasons") or []),
            "duplicate_check": duplicate_check,
        },
        "11_actual_training_results": tm,
        "12_actual_validation_results": vm,
        "13_baseline_transaction_costs": {
            "net_profit_usd_1_0x": (cs or {}).get("1_0x_net_usd") if isinstance(cs, dict) else None,
            "cost_model_note": "Execution-aware historical bar spread + configured slippage/commission simulation (uncalibrated to future live fills).",
        },
        "14_cost_stress_1_5x": {
            "net_profit_usd": (cs or {}).get("1_5x_net_usd") if isinstance(cs, dict) else None,
            "survives_1_5x": (cs or {}).get("survives_1_5x") if isinstance(cs, dict) else None,
        },
        "15_cost_stress_2_0x": {
            "net_profit_usd": (cs or {}).get("2_0x_net_usd") if isinstance(cs, dict) else None,
            "survives_2_0x": (cs or {}).get("survives_2_0x") if isinstance(cs, dict) else None,
        },
        "16_trade_count": {
            "training_trades": (tm or {}).get("trade_count") if isinstance(tm, dict) else None,
            "validation_trades": (vm or {}).get("trade_count") if isinstance(vm, dict) else None,
            "minimum_required_validation_trades": int(FROZEN_RC3_QUALIFICATION_THRESHOLDS.get("min_val_trades", 30)),
        },
        "17_net_simulation_pnl_usd": {
            "training_net_usd": (tm or {}).get("net_profit_usd") if isinstance(tm, dict) else None,
            "validation_net_usd": (vm or {}).get("net_profit_usd") if isinstance(vm, dict) else None,
            "historical_simulation_only": True,
        },
        "18_profit_factor": {
            "training_profit_factor": (tm or {}).get("profit_factor") if isinstance(tm, dict) else None,
            "validation_profit_factor": (vm or {}).get("profit_factor") if isinstance(vm, dict) else None,
        },
        "19_win_rate": {
            "training_win_rate_pct": (tm or {}).get("win_rate_pct") if isinstance(tm, dict) else None,
            "validation_win_rate_pct": (vm or {}).get("win_rate_pct") if isinstance(vm, dict) else None,
        },
        "20_expectancy_usd": {
            "training_expectancy_usd": (tm or {}).get("expectancy_usd") if isinstance(tm, dict) else None,
            "validation_expectancy_usd": (vm or {}).get("expectancy_usd") if isinstance(vm, dict) else None,
        },
        "21_maximum_drawdown_pct": {
            "training_max_dd_pct": (tm or {}).get("max_drawdown_pct") if isinstance(tm, dict) else None,
            "validation_max_dd_pct": (vm or {}).get("max_drawdown_pct") if isinstance(vm, dict) else None,
            "drawdown_ceiling_pct": float(FROZEN_RC3_QUALIFICATION_THRESHOLDS.get("max_val_drawdown_pct", 5.0)),
        },
        "22_benchmark_comparison": bm,
        "23_statistical_qualification_results": {
            "qualification": qual,
            "moving_block_bootstrap": (sv or {}).get("moving_block_bootstrap") if isinstance(sv, dict) else None,
            "preliminary_holm": (sv or {}).get("preliminary_holm") if isinstance(sv, dict) else None,
            "deflated_sharpe_ratio": dsr_result,
            "thresholds_frozen": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
        },
        "24_cumulative_trial_count": {
            "n_trials_before": n_trials_before,
            "n_trials_after": n_trials_after,
            "delta": n_trials_after - n_trials_before,
        },
        "25_research_limitations": limitations,
        "26_lessons_learned": lessons,
        "27_memory_admission_decisions": memory_admission
        or {"decision": "NOT_ADMITTED", "reason": halted_stage or "no_backtest_completed"},
        "28_recommended_next_research_direction": next_direction,
        "29_confirmed_token_consumption": token_totals,
        "30_remaining_budget": {
            "date_utc": budget_reconciliation.get("date_utc"),
            "available_requests_after": budget_reconciliation.get("available_requests_after"),
            "available_tokens_after": budget_reconciliation.get("available_tokens_after"),
            "unresolved_requests_total": ((budget_reconciliation.get("unresolved_audit") or {}).get("total_unresolved_requests_now")),
            "unresolved_tokens_total": ((budget_reconciliation.get("unresolved_audit") or {}).get("total_unresolved_tokens_now")),
            "consecutive_failures_after": budget_reconciliation.get("consecutive_failures_after"),
        },
        "31_research_only_and_qualification_status": {
            "epistemic_separation": {
                "ai_generated_hypotheses": "Untrusted proposals generated by NVIDIA NIM roles prior to deterministic validation.",
                "deterministic_calculations": "Authoritative Python backtesting, cost stress, benchmark & statistical computations.",
                "historical_research_evidence": "Pre-exposure development training/validation evidence only — never guarantees future profit.",
                "independent_confirmation": "NOT_PERFORMED (sealed holdout >= 2026-09-28T00:00:00Z strictly locked).",
                "approved_trading_strategies": "NONE — zero autonomous trading approval granted.",
            },
            "strategy_eligibility": a5.get("strategy_eligibility") or "NO_VALIDATED_STRATEGY_AVAILABLE",
            "deterministic_qualification_status": qual_status or "NOT_EVALUATED",
            "broker_execution_authority": "DENIED",
            "auto_promotion_permitted": False,
            "future_profit_guaranteed": False,
        },
    }

    # Build V2.1.3-compatible candidate_summaries row so existing UI report tables work seamlessly
    cand_rows: list[dict[str, Any]] = []
    if isinstance(bt_clean, dict) and isinstance(vm, dict) and isinstance(tm, dict) and isinstance(cs, dict):
        cand_rows.append(
            {
                "candidate_id": (cand or {}).get("candidate_id") or session_id,
                "family": (cand or {}).get("family") or bt_clean.get("strategy_name"),
                "strategy_name": bt_clean.get("strategy_name"),
                "timeframe": bt_clean.get("timeframe"),
                "params": bt_clean.get("params"),
                "hypothesis_origin": "nvidia_hybrid_five_agent_hypothesis",
                "train_trades": tm.get("trade_count"),
                "train_net_usd": tm.get("net_profit_usd"),
                "train_dd_pct": tm.get("max_drawdown_pct"),
                "val_trades": vm.get("trade_count"),
                "val_net_usd": vm.get("net_profit_usd"),
                "val_dd_pct": vm.get("max_drawdown_pct"),
                "val_pf": vm.get("profit_factor"),
                "val_win_rate_pct": vm.get("win_rate_pct"),
                "val_expectancy_usd": vm.get("expectancy_usd"),
                "stress_1_5x_net_usd": cs.get("1_5x_net_usd"),
                "stress_2_0x_net_usd": cs.get("2_0x_net_usd"),
                "survives_1_5x": cs.get("survives_1_5x"),
                "survives_2_0x": cs.get("survives_2_0x"),
                "benchmark_passed": (bm or {}).get("benchmark_gate_passed") if isinstance(bm, dict) else None,
                "qualification_status": qual_status,
                "failed_gates": list((qual or {}).get("failed_gates") or []),
            }
        )

    outcome_summary = (
        f"Hybrid 5-agent cycle {verdict} ({model}): "
        + (
            f"{(bt_clean or {}).get('strategy_name')}@{(bt_clean or {}).get('timeframe')} -> {qual_status} "
            f"(val ${vm['net_profit_usd']:+.2f}, {vm['trade_count']} trades, DD {vm['max_drawdown_pct']:.2f}%, "
            f"{token_totals.get('total_tokens', 0):,} confirmed tokens)."
            if isinstance(bt_clean, dict) and isinstance(vm, dict)
            else f"halted at {halted_stage} ({failure_classification}): {(halted_error or {}).get('message', '')}"
        )
    )

    report: dict[str, Any] = {
        "schema_version": "v2.2.0-hybrid-research-report-v1",
        "orchestrator_version": HYBRID_ORCHESTRATOR_VERSION,
        "report_type": "nvidia_hybrid_five_agent",
        "response_generation_mode": response_generation_mode,
        "compact_contract_version": compact_contract_version,
        "authorization_id": authorization_id,
        "session_id": session_id,
        "job_id": job_id,
        "grant_id": grant_id,
        "objective": objective,
        "provider": provider_label,
        "model": model,
        "is_mock": is_mock,
        "prompt_contract_version": (
            COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION
            if response_generation_mode == RESPONSE_MODE_JSON_OBJECT_COMPACT
            else PHASE_C_PROMPT_CONTRACT_VERSION
        ),
        "field_provenance_by_role": {
            role: (res.get("provenance_summary") or {})
            for role, res in agent_results.items()
            if isinstance(res, dict) and res.get("provenance_summary")
        },
        "transport_profile": STREAMING_RESEARCH.name,
        "state": terminal_state,
        "verdict": verdict,
        "failure_classification": failure_classification,
        "halted_stage": halted_stage,
        "halted_error": halted_error,
        "started_at_utc": started_at_utc,
        "completed_at_utc": completed_at_utc,
        "total_wall_seconds": round(total_wall_seconds, 2),
        "outcome_summary": outcome_summary,
        "summary": {
            "planned_evaluations": 1,
            "completed_evaluations": 1 if bt_clean is not None else 0,
            "completed_backtests": 4 if bt_clean is not None else 0,
            "qualified_count": qualified_count,
            "rejected_count": rejected_count,
            "inconclusive_count": inconclusive_count,
            "memory_admissions_count": 1 if (memory_admission or {}).get("decision") == "ADMITTED" else 0,
            "memory_rejections_count": 0 if (memory_admission or {}).get("decision") == "ADMITTED" else 1,
            "holdout_rows_accessed": 0,
            "requests_consumed": int(token_totals.get("requests_dispatched") or 0),
            "confirmed_tokens": int(token_totals.get("total_tokens") or 0),
        },
        "stages": stages,
        "agent_summaries": agent_summaries,
        "agents": agent_results,
        "inter_agent_messages": inter_agent_messages,
        "proposal_firewall": proposal_firewall,
        "duplicate_check": duplicate_check,
        "frozen_manifest_sha256": (frozen_manifest or {}).get("manifest_sha256"),
        "deterministic_backtest": bt_clean,
        "deflated_sharpe": dsr_result,
        "candidate_summaries": cand_rows,
        "memory_admission": memory_admission,
        "trial_accounting": {
            "n_trials_before": n_trials_before,
            "n_trials_after": n_trials_after,
            "delta": n_trials_after - n_trials_before,
        },
        "token_totals": token_totals,
        "budget_reconciliation": budget_reconciliation,
        "grant_closure": grant_closure,
        "pacing_records": pacing_records,
        "prompt_headroom_observed": prompt_headroom_observed,
        "markers_preservation": markers_preservation,
        "pass_criteria_15": pass_criteria_15,
        "all_15_pass_criteria_met": all(pass_criteria_15.values()),
        "sections_31": sections_31,
        "research_only_notice": (
            "Historical research simulation only. Does NOT guarantee future profit, open sealed holdouts, "
            "promote strategies automatically, or authorize broker execution."
        ),
    }

    md_lines = [
        f"# CONFLUENCE AI — Hybrid Five-Agent Research Report (`{session_id}`)",
        "",
        f"- **Verdict:** `{verdict}` (`{terminal_state}`)",
        f"- **Provider / Model:** `{provider_label}` / `{model}` (1 model executing 5 specialized sequential roles)",
        f"- **Response Generation Mode:** `{response_generation_mode}`"
        + (f" (`{compact_contract_version}` + deterministic `v5.3` assembly)" if compact_contract_version else ""),
        f"- **Authorization / Grant:** `{authorization_id}` / `{grant_id}`",
        f"- **Research Objective:** {objective}",
        f"- **Historical Scope:** {hist_period}",
        f"- **Requests / Confirmed Tokens:** `{token_totals.get('requests_dispatched', 0)}/5` requests · `{token_totals.get('total_tokens', 0):,}/12,000` tokens",
        f"- **Cumulative Trials (`N_trials`):** `{n_trials_before} -> {n_trials_after}` · **Holdout Rows Accessed:** `0`",
        "",
        "## Agent Findings & Handoffs",
    ]
    for ag in agent_summaries:
        md_lines.append(f"### {ag['label']} (`{ag['status']}` · `{ag.get('total_tokens')}` tok)")
        for f in ag.get("findings") or []:
            md_lines.append(f"- {f}")
        if ag.get("handoff_summary"):
            md_lines.append(f"- *Handoff -> `{ag.get('handoff_next_role')}`:* {ag['handoff_summary']}")
    md_lines.extend(
        [
            "",
            "## Deterministic Evaluation & Qualification",
            f"- **Outcome:** {outcome_summary}",
            f"- **Memory Admission:** `{(memory_admission or {}).get('decision', 'NOT_ADMITTED')}` (`{(memory_admission or {}).get('memory_entry_id', 'none')}`)",
            f"- **Recommended Next Direction:** {next_direction}",
            "",
            "> Research-only historical simulation evidence. Broker execution authority is DENIED and sealed holdouts remain strictly locked.",
        ]
    )
    return report, "\n".join(md_lines) + "\n"


def run_phase_b2_structured_diagnostic(
    *,
    storage: ResearchStorage,
    model: str = DEFAULT_HYBRID_MODEL,
    authorization_id: str,
    job_id: str | None = None,
    http_client: httpx.Client | None = None,
    is_mock: bool = False,
    write_structured_output_marker: bool = True,
    enforce_min_interval: bool = True,
    max_tokens_budget: int = 2500,
    max_output_tokens: int = 1200,
    ttl_seconds: int = 300,
    schema_charged_in_prompt_tokens_override: bool | None = None,
) -> dict[str, Any]:
    """Execute one bounded Phase B.2 structured-schema diagnostic (`STREAMING_DIAGNOSTIC`, 1 req, <=2,500 tok).

    Verifies OpenAI-compatible `response_format={"type": "json_schema", "json_schema": {"strict": True, ...}}`
    on the target model using strictly synthetic diagnostic evidence (`synth-stream-diag-v53-001`),
    measures whether schema tokens affect provider `prompt_tokens`, checks all 10 Part 9 pass gates,
    and writes the model-isolated structured-output verification marker ONLY on genuine live 10/10 PASS.
    """
    import math as _math

    started_dt = datetime.now(timezone.utc)
    started_iso = started_dt.isoformat()
    started_wall = time.perf_counter()
    jid = job_id or f"job-b2diag-{uuid.uuid4().hex[:10]}"

    storage.ensure_structure()
    ledger = SharedBudgetLedger(storage)
    grant_store = ExternalGrantStore(storage)
    worker = BackgroundResearchWorker(storage)

    qwen_marker_path = storage.resolve_safe_path(LEGACY_QWEN_STREAMING_MARKER_REL)
    qwen_sha_before = hashlib.sha256(qwen_marker_path.read_bytes()).hexdigest() if qwen_marker_path.is_file() else None
    diag_marker_path = storage.resolve_safe_path(streaming_verification_marker_rel(model))
    diag_sha_before = hashlib.sha256(diag_marker_path.read_bytes()).hexdigest() if diag_marker_path.is_file() else None

    pkg = build_streaming_diagnostic_package()
    sys_p, usr_p = build_phase_b2_diagnostic_prompt(pkg)
    rf_spec = build_provider_response_format_for_role(
        "market_analyst",
        model=model,
        expected_numeric_facts=pkg["expected_numeric_facts"],
        allowed_evidence_ids=tuple(sorted(pkg["evidence_ids"])),
        schema_name_override="market_analyst",
    )
    prompt_bytes = len(sys_p.encode("utf-8")) + len(usr_p.encode("utf-8"))
    schema_bytes = int(rf_spec["response_format_bytes"])
    # Pre-Phase B.2 conservative schema overhead bound by default (`None` -> 2.0 B/tok);
    # only uses `False` when caller explicitly supplies documented empirical proof from a prior live probe.
    pre_schema_overhead = estimate_schema_overhead_tokens(
        schema_bytes,
        schema_charged_in_prompt_tokens=schema_charged_in_prompt_tokens_override,
    )
    pre_input_est = prompt_bytes + 128 + int(pre_schema_overhead["reserved_schema_tokens"])
    eff_max_out_expected = min(int(max_output_tokens), int(max_tokens_budget) - pre_input_est)

    pre_ledger = ledger._read_doc_unlocked()
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pre_today = ledger._day_accounting(pre_ledger, today_utc)
    pre_unres_count = len(pre_ledger.get("unresolved_requests") or [])
    pre_unres_tokens = sum(int(u.get("reserved_tokens") or 0) for u in (pre_ledger.get("unresolved_requests") or []))

    grant_obj: Any = None
    reservation: Any = None
    provider: NvidiaNimProvider | None = None
    usage_rec: Any = None
    raw_text = ""
    audit: Any = None
    halted_error: dict[str, Any] | None = None
    failure_classification: FailureClassification | None = None
    passed_run = False
    structured_marker_written: str | None = None
    schema_charged_in_prompt_tokens: bool | None = None
    observed_schema_prompt_overhead_tokens: int | None = None

    try:
        if eff_max_out_expected < 400:
            raise HybridStageError(
                f"Insufficient Phase B.2 diagnostic output headroom ({eff_max_out_expected} tok available in {max_tokens_budget} budget; prompt={prompt_bytes}B, schema={schema_bytes}B).",
                stage_id="PREPARING_EVIDENCE",
                classification="budget_rejection",
                count_as_provider_failure=False,
            )

        pkg_sha = hashlib.sha256(json.dumps(pkg, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        existing_queue = worker.load_queue()
        qjob = QueuedResearchJob(
            job_id=jid,
            job_key=f"b2diag:{jid}",
            experiment_fingerprint="pending",
            dataset_path=pkg["package_id"],
            symbol="SYNTH_FX",
            timeframe="H4",
            strategy_override="phase_b2_structured_schema_diagnostic",
            requested_provider="nvidia_nim",
            model_override=model,
            random_seed=42,
            max_rounds=1,
            experiment_name=f"CONFLUENCE AI Phase B.2 Structured Schema Diagnostic ({model})",
            max_requests=1,
            token_budget=int(max_tokens_budget),
            max_completion_tokens=int(max_output_tokens),
            timeout_seconds=float(STREAMING_DIAGNOSTIC.absolute),
            deadline_seconds=float(ttl_seconds),
            reasoning_mode="auto",
            dataset_id=pkg["package_id"],
            dataset_sha256=pkg_sha,
            unlock_final_holdout=False,
            status="running",
            started_at_utc=started_iso,
            heartbeat_utc=started_iso,
        )
        cfg_fp = compute_job_config_fingerprint(_job_config_dict(qjob))
        qjob.config_fingerprint = cfg_fp
        qjob.experiment_fingerprint = cfg_fp[:16]

        grant_obj = grant_store.issue_grant_v2(
            operation_id=authorization_id,
            job_id=jid,
            config_fingerprint=cfg_fp,
            provider="nvidia_nim",
            model=model,
            dataset_id=pkg["package_id"],
            dataset_sha256=pkg_sha,
            strategy="phase_b2_structured_schema_diagnostic",
            authorized_request_categories=[ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value],
            max_catalog_requests=0,
            max_inference_requests=1,
            max_total_http_requests=1,
            max_tokens=int(max_tokens_budget),
            max_concurrency=1,
            automatic_retries=0,
            ttl_seconds=int(ttl_seconds),
            authorized_payload_categories=["synthetic_transport_diagnostic_only"],
            operator_authorization_ref=authorization_id,
            research_only_authority=True,
            execution_authority="DENIED",
        )
        grant_store.mark_started(grant_obj.grant_id, job_id=jid)
        qjob.grant_id = grant_obj.grant_id
        worker.save_queue([*existing_queue, qjob])

        reservation = ledger.reserve_job_budget(
            source="background_worker",
            job_id=jid,
            requests_needed=1,
            catalog_requests_needed=0,
            tokens_needed=int(max_tokens_budget),
            enforce_min_interval=enforce_min_interval,
        )

        cfg = NvidiaNimConfig(
            enabled=True,
            base_url=DEFAULT_NVIDIA_CHAT_ENDPOINT.rsplit("/chat/completions", 1)[0],
            model=model,
            timeout_seconds=float(STREAMING_DIAGNOSTIC.absolute),
            experiment_deadline_seconds=float(ttl_seconds),
            request_profile=STREAMING_DIAGNOSTIC,
            stream=True,
            allow_live_streaming=not is_mock,
            max_retries=0,
            min_request_interval_seconds=0.0 if is_mock else 0.5,
            allow_external_transmission=True,
            max_requests_per_cycle=1,
            token_budget_per_cycle=int(max_tokens_budget),
            daily_request_budget=25,
            daily_token_budget=50000,
            max_completion_tokens=int(max_output_tokens),
            reasoning_mode="auto",
            structured_output_mode="json_schema_strict",
            separate_validation_from_transport_accounting=True,
            allow_markdown_json_fence=False,
        )
        provider = NvidiaNimProvider(
            config=cfg,
            http_client=http_client,
            storage=storage,
            budget_ledger=ledger,
            budget_job_id=jid,
            budget_source="background_worker",
            grant_store=grant_store,
            grant_id=grant_obj.grant_id,
            grant_job_id=jid,
            grant_config_fingerprint=cfg_fp,
            grant_dataset_sha256=pkg_sha,
        )

        raw_text, usage_rec = provider._post_chat_completion(
            system_prompt=sys_p,
            user_prompt=usr_p,
            model=model,
            max_tokens=int(max_output_tokens),
            apply_reasoning_control=True,
            agent_role=None,
            response_format=rf_spec["response_format"],
            schema_overhead_tokens=int(pre_schema_overhead["reserved_schema_tokens"]),
        )

        # Empirically determine whether hosted NIM charged schema tokens in `prompt_tokens`
        # whenever authoritative provider prompt_tokens > 0 (even if completion truncated at max_tokens).
        if not usage_rec.tokens_estimated and int(usage_rec.prompt_tokens) > 0:
            prompt_only_upper = _math.ceil(prompt_bytes / 1.8) + 80
            obs_p_tok = int(usage_rec.prompt_tokens)
            if obs_p_tok <= prompt_only_upper:
                schema_charged_in_prompt_tokens = False
                observed_schema_prompt_overhead_tokens = 0
            else:
                schema_charged_in_prompt_tokens = True
                est_prompt_only_mid = _math.ceil(prompt_bytes / 3.0) + 48
                observed_schema_prompt_overhead_tokens = max(0, obs_p_tok - est_prompt_only_mid)

        # Handle provider output truncation (`finish_reason == "length"`) explicitly BEFORE contract validation
        # because `NvidiaNimProvider` intentionally suppresses truncated partial JSON (`raw_text == ""`).
        if usage_rec.finish_reason == "length":
            tr_len = dict(usage_rec.transport or {})
            if usage_rec.request_id and not usage_rec.tokens_estimated:
                try:
                    ledger.mark_structured_validation(
                        request_id=usage_rec.request_id,
                        valid=False,
                        normalization_classification="OUTPUT_TRUNCATED",
                        validation_state="OUTPUT_TRUNCATED",
                    )
                except Exception:
                    pass
            failure_classification = "schema_violation"
            halted_error = {
                "stage": "RESPONSE_TRUNCATION",
                "classification": failure_classification,
                "finish_reason": "length",
                "completion_tokens": int(usage_rec.completion_tokens),
                "effective_max_tokens": int(usage_rec.effective_max_tokens),
                "assembled_content_bytes": tr_len.get("assembled_content_bytes"),
                "assembled_whitespace_bytes": tr_len.get("assembled_whitespace_bytes"),
                "assembled_whitespace_ratio": tr_len.get("assembled_whitespace_ratio"),
                "assembled_newline_count": tr_len.get("assembled_newline_count"),
                "whitespace_loop_suspected": bool(tr_len.get("whitespace_loop_suspected", False)),
                "bytes_per_completion_token": tr_len.get("bytes_per_completion_token"),
                "message": (
                    f"Phase B.2 response truncated by provider at max_tokens "
                    f"(finish_reason=length, completion_tokens={usage_rec.completion_tokens}/"
                    f"{usage_rec.effective_max_tokens}, assembled_bytes={tr_len.get('assembled_content_bytes')}, "
                    f"whitespace_ratio={tr_len.get('assembled_whitespace_ratio')}, "
                    f"newlines={tr_len.get('assembled_newline_count')}, "
                    f"whitespace_loop_suspected={bool(tr_len.get('whitespace_loop_suspected', False))})."
                ),
            }
        else:
            audit = validate_agent_contract_response(
                raw_text,
                expected_role="market_analyst",
                known_evidence_ids=set(pkg["evidence_ids"]),
                allow_single_markdown_fence=False,
                expected_numeric_facts=pkg["expected_numeric_facts"],
            )
            if usage_rec.request_id and not usage_rec.tokens_estimated:
                try:
                    ledger.mark_structured_validation(
                        request_id=usage_rec.request_id,
                        valid=audit.overall_valid,
                        normalization_classification=audit.normalization_classification,
                        validation_state="VALIDATED" if audit.overall_valid else "INVALID_RESPONSE_SCHEMA",
                    )
                except Exception:
                    pass

            if not audit.overall_valid:
                failure_classification = classify_contract_rejection(audit.rejection_reasons)
                halted_error = {
                    "stage": "RESPONSE_VALIDATION",
                    "classification": failure_classification,
                    "message": f"Phase B.2 response rejected by strict validator: {audit.rejection_reasons}",
                    "rejection_reasons": audit.rejection_reasons,
                }
            else:
                passed_run = True

    except NimRequestDiagnosticsError as exc:
        failure_classification = classify_nim_exception(exc)
        if exc.usage_record is not None:
            usage_rec = exc.usage_record
        halted_error = {
            "stage": exc.request_stage or "MARKET_ANALYST",
            "classification": failure_classification,
            "error_type": type(exc).__name__,
            "message": sanitize_error_text(str(exc)),
            "error_category": exc.error_category,
            "transport_failure_type": exc.transport_failure_type,
            "http_status": exc.http_status,
            "provider_error": exc.provider_error,
            "request_id": exc.request_id,
        }
    except Exception as exc:
        failure_classification = classify_nim_exception(exc)
        halted_error = {
            "stage": "PREPARING_EVIDENCE",
            "classification": failure_classification,
            "error_type": type(exc).__name__,
            "message": sanitize_error_text(str(exc)),
        }
    finally:
        if grant_obj is not None:
            try:
                grant_store.revoke_grant(
                    grant_obj.grant_id,
                    reason="phase_b2_structured_diagnostic_completed" if passed_run else f"phase_b2_failed:{failure_classification}",
                    terminal_status="consumed_completed" if passed_run else "revoked",
                )
            except Exception:
                pass
        if reservation is not None:
            try:
                ledger.commit_job_outcome(
                    reservation_id=reservation.reservation_id,
                    succeeded=passed_run,
                    actual_requests=provider.budget.requests_dispatched if provider else 0,
                    actual_tokens=provider.budget.tokens_used if provider else 0,
                    requests_already_reconciled_per_call=True,
                    record_failure_streak=True,
                )
            except Exception:
                pass
        if grant_obj is not None:
            def _fin_b2(j: QueuedResearchJob) -> None:
                j.status = "completed" if passed_run else "failed"
                j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                j.result_persisted = True
                if not passed_run and halted_error:
                    j.error_message = sanitize_error_text(str(halted_error.get("message")))
            try:
                worker.mutate_job_atomic(jid, _fin_b2)
            except Exception:
                pass

    total_wall_s = round(time.perf_counter() - started_wall, 2)
    post_ledger = ledger._read_doc_unlocked()
    post_today = ledger._day_accounting(post_ledger, today_utc)
    post_grant = grant_store.get_grant(grant_obj.grant_id) if grant_obj is not None else None
    post_unres_count = len(post_ledger.get("unresolved_requests") or [])
    post_unres_tokens = sum(int(u.get("reserved_tokens") or 0) for u in (post_ledger.get("unresolved_requests") or []))
    qwen_sha_after = hashlib.sha256(qwen_marker_path.read_bytes()).hexdigest() if qwen_marker_path.is_file() else None
    diag_sha_after = hashlib.sha256(diag_marker_path.read_bytes()).hexdigest() if diag_marker_path.is_file() else None

    trace = dict(usage_rec.transport or {}) if usage_rec is not None else {}
    gates_10: dict[str, bool] = {
        "01_http_200": usage_rec is not None and usage_rec.status_code == 200,
        "02_complete_streaming_response": (
            usage_rec is not None
            and usage_rec.finish_reason == "stop"
            and int(trace.get("content_chunks_received") or 0) > 0
        ),
        "03_correct_model_identity": usage_rec is not None and usage_rec.model == model,
        "04_authoritative_token_usage": (
            usage_rec is not None
            and (not usage_rec.tokens_estimated)
            and int(usage_rec.prompt_tokens) > 0
            and int(usage_rec.completion_tokens) > 0
            and int(usage_rec.total_tokens) == int(usage_rec.prompt_tokens) + int(usage_rec.completion_tokens)
        ),
        "05_valid_raw_json": audit is not None and bool(audit.raw_validation_passed) and audit.normalization_classification == "RAW_JSON_ACCEPTED",
        "06_strict_pydantic_validation": audit is not None and bool(audit.semantic_validation_passed),
        "07_evidence_guard_compliance": audit is not None and bool(audit.evidence_guard_passed),
        "08_exact_synthetic_numerical_facts": audit is not None and bool((audit.numeric_checks or {}).get("all_matched")),
        "09_correct_budget_reconciliation": (
            usage_rec is not None
            and (not usage_rec.tokens_estimated)
            and (not usage_rec.budget_exceeded_reservation)
            and post_unres_count == pre_unres_count
            and post_unres_tokens == pre_unres_tokens
            and int(post_today.get("confirmed_tokens") or 0) == int(pre_today.get("confirmed_tokens") or 0) + int(usage_rec.total_tokens)
        ),
        "10_clean_grant_closure": (
            post_grant is not None
            and post_grant.status == "consumed_completed"
            and grant_store.snapshot().get("active_grant") is None
        ),
    }
    all_10_passed = bool(passed_run and all(gates_10.values()))

    if all_10_passed and (not is_mock) and write_structured_output_marker and usage_rec is not None and audit is not None:
        so_rel = structured_output_verification_marker_rel(model)
        so_marker = build_model_structured_output_marker(
            model=model,
            authorization_id=authorization_id,
            job_id=jid,
            grant_id=grant_obj.grant_id,
            request_id=str(usage_rec.request_id),
            package_id=pkg["package_id"],
            contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config=expected_reasoning_config_for_model(model) or {},
            schema_name=rf_spec["schema_name"],
            schema_sha256=rf_spec["schema_sha256"],
            schema_bytes=schema_bytes,
            prompt_bytes=prompt_bytes,
            first_content_ms=trace.get("first_content_ms"),
            total_ms=trace.get("total_ms"),
            prompt_tokens=int(usage_rec.prompt_tokens),
            completion_tokens=int(usage_rec.completion_tokens),
            total_tokens=int(usage_rec.total_tokens),
            schema_charged_in_prompt_tokens=bool(schema_charged_in_prompt_tokens),
            observed_schema_prompt_overhead_tokens=int(observed_schema_prompt_overhead_tokens or 0),
            normalization_classification=audit.normalization_classification,
            raw_response_sha256=audit.raw_sha256,
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            transport_profile=STREAMING_DIAGNOSTIC.name,
        )
        storage.atomic_write_json(so_rel, so_marker, overwrite=True)
        structured_marker_written = so_rel.as_posix()

    return {
        "schema_version": "v2.2.0-phase-b2-diagnostic-v1",
        "authorization_id": authorization_id,
        "job_id": jid,
        "grant_id": grant_obj.grant_id if grant_obj is not None else None,
        "provider": "mock_sse_streaming" if is_mock else "nvidia_nim",
        "model": model,
        "is_mock": is_mock,
        "package_id": pkg["package_id"],
        "verdict": "PASSED" if all_10_passed else "FAILED",
        "all_10_gates_passed": all_10_passed,
        "gates_10": gates_10,
        "failure_classification": failure_classification,
        "halted_error": halted_error,
        "started_at_utc": started_iso,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_wall_seconds": total_wall_s,
        "schema_metadata": {
            "schema_name": rf_spec["schema_name"],
            "schema_sha256": rf_spec["schema_sha256"],
            "response_format_bytes": schema_bytes,
            "schema_only_bytes": rf_spec["schema_only_bytes"],
            "max_depth": rf_spec["max_depth"],
            "stripped_keywords": rf_spec["stripped_keywords"],
            "prompt_bytes": prompt_bytes,
            "pre_dispatch_schema_overhead_reserved": int(pre_schema_overhead["reserved_schema_tokens"]),
            "schema_charged_in_prompt_tokens": schema_charged_in_prompt_tokens,
            "observed_schema_prompt_overhead_tokens": observed_schema_prompt_overhead_tokens,
        },
        "usage": {
            "request_id": usage_rec.request_id if usage_rec else None,
            "http_status": usage_rec.status_code if usage_rec else None,
            "returned_model": usage_rec.model if usage_rec else None,
            "finish_reason": usage_rec.finish_reason if usage_rec else None,
            "prompt_tokens": int(usage_rec.prompt_tokens) if usage_rec else 0,
            "completion_tokens": int(usage_rec.completion_tokens) if usage_rec else 0,
            "total_tokens": int(usage_rec.total_tokens) if usage_rec else 0,
            "reserved_tokens": int(usage_rec.reserved_tokens) if usage_rec else 0,
            "effective_max_tokens": int(usage_rec.effective_max_tokens) if usage_rec else 0,
            "tokens_estimated": bool(usage_rec.tokens_estimated) if usage_rec else None,
            "first_byte_ms": trace.get("first_byte_ms"),
            "first_content_ms": trace.get("first_content_ms"),
            "total_ms": trace.get("total_ms"),
            "total_latency_ms": trace.get("total_ms"),
            "max_idle_ms": trace.get("max_idle_ms"),
            "sse_events": trace.get("sse_events_received"),
            "sse_event_count": trace.get("sse_events_received"),
            "content_chunks": trace.get("content_chunks_received"),
            "content_chunk_count": trace.get("content_chunks_received"),
            "reasoning_only_events": trace.get("reasoning_only_events_received"),
            "assembled_content_bytes": trace.get("assembled_content_bytes"),
            "assembled_whitespace_bytes": trace.get("assembled_whitespace_bytes"),
            "assembled_whitespace_ratio": trace.get("assembled_whitespace_ratio"),
            "assembled_newline_count": trace.get("assembled_newline_count"),
            "whitespace_loop_suspected": bool(trace.get("whitespace_loop_suspected", False)),
            "bytes_per_completion_token": trace.get("bytes_per_completion_token"),
            "normalization_classification": (
                "OUTPUT_TRUNCATED"
                if (usage_rec is not None and usage_rec.finish_reason == "length")
                else (audit.normalization_classification if audit is not None else trace.get("normalization_classification"))
            ),
            "validation_error_category": failure_classification,
            "retry_attempts": int(provider.budget.retry_attempts) if provider else 0,
        },
        "validation": audit.to_audit_dict() if audit is not None else None,
        "budget_reconciliation": {
            "date_utc": today_utc,
            "confirmed_requests_before": int(pre_today.get("confirmed_requests") or 0),
            "confirmed_requests_after": int(post_today.get("confirmed_requests") or 0),
            "confirmed_tokens_before": int(pre_today.get("confirmed_tokens") or 0),
            "confirmed_tokens_after": int(post_today.get("confirmed_tokens") or 0),
            "available_requests_after": int(post_today.get("available_requests") or 0),
            "available_tokens_after": int(post_today.get("available_tokens") or 0),
            "unresolved_requests_before": pre_unres_count,
            "unresolved_requests_after": post_unres_count,
            "unresolved_tokens_before": pre_unres_tokens,
            "unresolved_tokens_after": post_unres_tokens,
            "consecutive_failures_after": int(post_ledger.get("consecutive_failures") or 0),
        },
        "grant_closure": {
            "grant_id": grant_obj.grant_id if grant_obj is not None else None,
            "terminal_status": post_grant.status if post_grant else None,
            "active_grants_after": 0 if grant_store.snapshot().get("active_grant") is None else 1,
        },
        "markers_preservation": {
            "qwen_marker_byte_identical": qwen_sha_before == qwen_sha_after,
            "qwen_marker_sha256": qwen_sha_after,
            "phase_b_streaming_marker_byte_identical": diag_sha_before == diag_sha_after,
            "phase_b_streaming_marker_sha256": diag_sha_after,
            "structured_output_marker_written": structured_marker_written,
        },
    }


def run_phase_b2c_adaptive_diagnostic(
    *,
    storage: ResearchStorage,
    model: str = DEFAULT_HYBRID_MODEL,
    authorization_id: str,
    job_id: str | None = None,
    http_client: httpx.Client | None = None,
    is_mock: bool = False,
    write_structured_output_marker: bool = True,
    enforce_min_interval: bool = True,
    max_tokens_budget: int = 2500,
    max_output_tokens: int = 1200,
    ttl_seconds: int = 300,
) -> dict[str, Any]:
    """Execute one bounded Phase B.2c adaptive diagnostic (Operation Synapse IV Section 15).

    Uses OpenAI-compatible `response_format={"type": "json_object"}` paired with compact semantic
    contract `CompactMarketAnalystDiagV1` and deterministic full `v5.3` assembly with explicit
    4-class field provenance. Evaluates all 15 mandatory gates and writes the model-and-mode-isolated
    marker ONLY on genuine live 15/15 PASS. Zero retries, zero silent fallback.
    """
    started_dt = datetime.now(timezone.utc)
    started_iso = started_dt.isoformat()
    started_wall = time.perf_counter()
    jid = job_id or f"job-b2cdiag-{uuid.uuid4().hex[:10]}"

    storage.ensure_structure()
    ledger = SharedBudgetLedger(storage)
    grant_store = ExternalGrantStore(storage)
    worker = BackgroundResearchWorker(storage)

    qwen_marker_path = storage.resolve_safe_path(LEGACY_QWEN_STREAMING_MARKER_REL)
    qwen_sha_before = hashlib.sha256(qwen_marker_path.read_bytes()).hexdigest() if qwen_marker_path.is_file() else None
    diag_marker_path = storage.resolve_safe_path(streaming_verification_marker_rel(model))
    diag_sha_before = hashlib.sha256(diag_marker_path.read_bytes()).hexdigest() if diag_marker_path.is_file() else None

    pkg = build_streaming_diagnostic_package()
    sys_p, usr_p = build_phase_b2c_compact_diagnostic_prompt(pkg)
    rf_payload: dict[str, Any] = {"type": "json_object"}
    compact_fp = compute_compact_contract_fingerprint("market_analyst", diagnostic=True)
    prompt_audit = audit_compact_v1_prompt_headroom(
        "market_analyst",
        sys_p,
        usr_p,
        model=model,
        requested_max_tokens=int(max_output_tokens),
        diagnostic=True,
        role_limit_override=int(max_tokens_budget),
    )
    prompt_bytes = int(prompt_audit["combined_prompt_bytes"])

    pre_ledger = ledger._read_doc_unlocked()
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pre_today = ledger._day_accounting(pre_ledger, today_utc)
    pre_consec = int(pre_ledger.get("consecutive_failures") or 0)
    pre_unres_count = len(pre_ledger.get("unresolved_requests") or [])
    pre_unres_tokens = sum(int(u.get("reserved_tokens") or 0) for u in (pre_ledger.get("unresolved_requests") or []))

    grant_obj: Any = None
    reservation: Any = None
    provider: NvidiaNimProvider | None = None
    usage_rec: Any = None
    raw_text = ""
    audit: Any = None
    halted_error: dict[str, Any] | None = None
    failure_classification: FailureClassification | None = None
    passed_run = False
    structured_marker_written: str | None = None

    try:
        if not prompt_audit["overall_ok"]:
            raise HybridStageError(
                f"Phase B.2c compact diagnostic failed pre-dispatch headroom/contract gate (eff_out={prompt_audit['effective_output_cap']}).",
                stage_id="PREPARING_EVIDENCE",
                classification="budget_rejection",
                count_as_provider_failure=False,
            )

        pkg_sha = hashlib.sha256(json.dumps(pkg, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        existing_queue = worker.load_queue()
        qjob = QueuedResearchJob(
            job_id=jid,
            job_key=f"b2cdiag:{jid}",
            experiment_fingerprint="pending",
            dataset_path=pkg["package_id"],
            symbol="SYNTH_FX",
            timeframe="H4",
            strategy_override="phase_b2c_json_object_compact_diagnostic",
            requested_provider="nvidia_nim",
            model_override=model,
            random_seed=42,
            max_rounds=1,
            experiment_name=f"CONFLUENCE AI Phase B.2c Adaptive Diagnostic ({model})",
            max_requests=1,
            token_budget=int(max_tokens_budget),
            max_completion_tokens=int(max_output_tokens),
            timeout_seconds=float(STREAMING_DIAGNOSTIC.absolute),
            deadline_seconds=float(ttl_seconds),
            reasoning_mode="auto",
            dataset_id=pkg["package_id"],
            dataset_sha256=pkg_sha,
            unlock_final_holdout=False,
            status="running",
            started_at_utc=started_iso,
            heartbeat_utc=started_iso,
        )
        cfg_fp = compute_job_config_fingerprint(_job_config_dict(qjob))
        qjob.config_fingerprint = cfg_fp
        qjob.experiment_fingerprint = cfg_fp[:16]

        grant_obj = grant_store.issue_grant_v2(
            operation_id=authorization_id,
            job_id=jid,
            config_fingerprint=cfg_fp,
            provider="nvidia_nim",
            model=model,
            dataset_id=pkg["package_id"],
            dataset_sha256=pkg_sha,
            strategy="phase_b2c_json_object_compact_diagnostic",
            authorized_request_categories=[ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value],
            max_catalog_requests=0,
            max_inference_requests=1,
            max_total_http_requests=1,
            max_tokens=int(max_tokens_budget),
            max_concurrency=1,
            automatic_retries=0,
            ttl_seconds=int(ttl_seconds),
            authorized_payload_categories=["synthetic_transport_diagnostic_only"],
            operator_authorization_ref=authorization_id,
            research_only_authority=True,
            execution_authority="DENIED",
        )
        grant_store.mark_started(grant_obj.grant_id, job_id=jid)
        qjob.grant_id = grant_obj.grant_id
        worker.save_queue([*existing_queue, qjob])

        reservation = ledger.reserve_job_budget(
            source="background_worker",
            job_id=jid,
            requests_needed=1,
            catalog_requests_needed=0,
            tokens_needed=int(max_tokens_budget),
            enforce_min_interval=enforce_min_interval,
        )

        cfg = NvidiaNimConfig(
            enabled=True,
            base_url=DEFAULT_NVIDIA_CHAT_ENDPOINT.rsplit("/chat/completions", 1)[0],
            model=model,
            timeout_seconds=float(STREAMING_DIAGNOSTIC.absolute),
            experiment_deadline_seconds=float(ttl_seconds),
            request_profile=STREAMING_DIAGNOSTIC,
            stream=True,
            allow_live_streaming=not is_mock,
            max_retries=0,
            min_request_interval_seconds=0.0 if is_mock else 0.5,
            allow_external_transmission=True,
            max_requests_per_cycle=1,
            token_budget_per_cycle=int(max_tokens_budget),
            daily_request_budget=25,
            daily_token_budget=50000,
            max_completion_tokens=int(max_output_tokens),
            reasoning_mode="auto",
            structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
            separate_validation_from_transport_accounting=True,
            allow_markdown_json_fence=False,
        )
        provider = NvidiaNimProvider(
            config=cfg,
            http_client=http_client,
            storage=storage,
            budget_ledger=ledger,
            budget_job_id=jid,
            budget_source="background_worker",
            grant_store=grant_store,
            grant_id=grant_obj.grant_id,
            grant_job_id=jid,
            grant_config_fingerprint=cfg_fp,
            grant_dataset_sha256=pkg_sha,
        )

        raw_text, usage_rec = provider._post_chat_completion(
            system_prompt=sys_p,
            user_prompt=usr_p,
            model=model,
            max_tokens=int(max_output_tokens),
            apply_reasoning_control=True,
            agent_role=None,
            response_format=rf_payload,
            schema_overhead_tokens=0,
        )

        if usage_rec.finish_reason == "length":
            tr_len = dict(usage_rec.transport or {})
            if usage_rec.request_id and not usage_rec.tokens_estimated:
                try:
                    ledger.mark_structured_validation(
                        request_id=usage_rec.request_id,
                        valid=False,
                        normalization_classification="OUTPUT_TRUNCATED",
                        validation_state="OUTPUT_TRUNCATED",
                    )
                except Exception:
                    pass
            failure_classification = "schema_violation"
            halted_error = {
                "stage": "RESPONSE_TRUNCATION",
                "classification": failure_classification,
                "finish_reason": "length",
                "completion_tokens": int(usage_rec.completion_tokens),
                "effective_max_tokens": int(usage_rec.effective_max_tokens),
                "assembled_content_bytes": tr_len.get("assembled_content_bytes"),
                "assembled_whitespace_bytes": tr_len.get("assembled_whitespace_bytes"),
                "assembled_whitespace_ratio": tr_len.get("assembled_whitespace_ratio"),
                "assembled_newline_count": tr_len.get("assembled_newline_count"),
                "whitespace_loop_suspected": bool(tr_len.get("whitespace_loop_suspected", False)),
                "bytes_per_completion_token": tr_len.get("bytes_per_completion_token"),
                "message": (
                    f"Phase B.2c response truncated at max_tokens (finish_reason=length, "
                    f"completion_tokens={usage_rec.completion_tokens}/{usage_rec.effective_max_tokens}, "
                    f"whitespace_ratio={tr_len.get('assembled_whitespace_ratio')}, "
                    f"newlines={tr_len.get('assembled_newline_count')})."
                ),
            }
        else:
            audit = validate_compact_and_assemble_v53(
                raw_text,
                expected_role="market_analyst",
                known_evidence_ids=set(pkg["evidence_ids"]),
                session_id=jid,
                diagnostic=True,
                allow_single_markdown_fence=False,
                expected_numeric_facts=pkg["expected_numeric_facts"],
            )
            if usage_rec.request_id and not usage_rec.tokens_estimated:
                try:
                    ledger.mark_structured_validation(
                        request_id=usage_rec.request_id,
                        valid=audit.overall_valid,
                        normalization_classification=audit.normalization_classification,
                        validation_state="VALIDATED" if audit.overall_valid else "INVALID_RESPONSE_SCHEMA",
                    )
                except Exception:
                    pass
            if not audit.overall_valid:
                failure_classification = classify_contract_rejection(audit.rejection_reasons)
                halted_error = {
                    "stage": "RESPONSE_VALIDATION",
                    "classification": failure_classification,
                    "message": f"Phase B.2c compact response rejected: {audit.rejection_reasons}",
                    "rejection_reasons": audit.rejection_reasons,
                }
            else:
                passed_run = True

    except NimRequestDiagnosticsError as exc:
        failure_classification = classify_nim_exception(exc)
        if exc.usage_record is not None:
            usage_rec = exc.usage_record
        halted_error = {
            "stage": exc.request_stage or "MARKET_ANALYST",
            "classification": failure_classification,
            "error_type": type(exc).__name__,
            "message": sanitize_error_text(str(exc)),
            "error_category": exc.error_category,
            "transport_failure_type": exc.transport_failure_type,
            "http_status": exc.http_status,
            "provider_error": exc.provider_error,
            "request_id": exc.request_id,
        }
    except Exception as exc:
        failure_classification = classify_nim_exception(exc)
        halted_error = {
            "stage": "PREPARING_EVIDENCE",
            "classification": failure_classification,
            "error_type": type(exc).__name__,
            "message": sanitize_error_text(str(exc)),
        }
    finally:
        if grant_obj is not None:
            try:
                grant_store.revoke_grant(
                    grant_obj.grant_id,
                    reason="phase_b2c_adaptive_diagnostic_completed" if passed_run else f"phase_b2c_failed:{failure_classification}",
                    terminal_status="consumed_completed" if passed_run else "revoked",
                )
            except Exception:
                pass
        if reservation is not None:
            try:
                ledger.commit_job_outcome(
                    reservation_id=reservation.reservation_id,
                    succeeded=passed_run,
                    actual_requests=provider.budget.requests_dispatched if provider else 0,
                    actual_tokens=provider.budget.tokens_used if provider else 0,
                    requests_already_reconciled_per_call=True,
                    record_failure_streak=True,
                )
            except Exception:
                pass
        if grant_obj is not None:
            def _fin_b2c(j: QueuedResearchJob) -> None:
                j.status = "completed" if passed_run else "failed"
                j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                j.result_persisted = True
                if not passed_run and halted_error:
                    j.error_message = sanitize_error_text(str(halted_error.get("message")))
            try:
                worker.mutate_job_atomic(jid, _fin_b2c)
            except Exception:
                pass

    total_wall_s = round(time.perf_counter() - started_wall, 2)
    post_ledger = ledger._read_doc_unlocked()
    post_today = ledger._day_accounting(post_ledger, today_utc)
    post_grant = grant_store.get_grant(grant_obj.grant_id) if grant_obj is not None else None
    post_unres_count = len(post_ledger.get("unresolved_requests") or [])
    post_unres_tokens = sum(int(u.get("reserved_tokens") or 0) for u in (post_ledger.get("unresolved_requests") or []))
    qwen_sha_after = hashlib.sha256(qwen_marker_path.read_bytes()).hexdigest() if qwen_marker_path.is_file() else None
    diag_sha_after = hashlib.sha256(diag_marker_path.read_bytes()).hexdigest() if diag_marker_path.is_file() else None

    trace = dict(usage_rec.transport or {}) if usage_rec is not None else {}
    gates_15: dict[str, bool] = {
        "01_valid_scoped_authorization": grant_obj is not None and post_grant is not None,
        "02_correct_provider_and_model": usage_rec is not None and usage_rec.model == model,
        "03_correct_response_generation_mode": trace.get("response_format_type") == "json_object",
        "04_http_200": usage_rec is not None and usage_rec.status_code == 200,
        "05_complete_streaming_lifecycle": int(trace.get("content_chunks_received") or 0) > 0 and int(trace.get("sse_events_received") or 0) > 0,
        "06_normal_completion_stop": usage_rec is not None and usage_rec.finish_reason == "stop",
        "07_authoritative_token_usage": (
            usage_rec is not None
            and (not usage_rec.tokens_estimated)
            and int(usage_rec.prompt_tokens) > 0
            and int(usage_rec.completion_tokens) > 0
            and int(usage_rec.total_tokens) == int(usage_rec.prompt_tokens) + int(usage_rec.completion_tokens)
        ),
        "08_valid_complete_raw_json": audit is not None and bool(audit.raw_validation_passed) and audit.normalization_classification == "RAW_JSON_ACCEPTED",
        "09_strict_semantic_contract_validation": audit is not None and bool(audit.compact_validation_passed) and bool(audit.evidence_refs_validation_passed),
        "10_deterministic_assembly_and_provenance": audit is not None and bool(audit.deterministic_assembly_passed) and bool(audit.field_provenance),
        "11_full_authoritative_pydantic_validation": audit is not None and bool(audit.full_v53_validation_passed),
        "12_evidence_guard_compliance": audit is not None and bool(audit.evidence_guard_passed),
        "13_exact_synthetic_numerical_facts": audit is not None and bool((audit.numeric_checks or {}).get("all_matched")),
        "14_correct_budget_reconciliation": (
            usage_rec is not None
            and (not usage_rec.tokens_estimated)
            and (not usage_rec.budget_exceeded_reservation)
            and post_unres_count == pre_unres_count
            and post_unres_tokens == pre_unres_tokens
            and int(post_today.get("confirmed_tokens") or 0) == int(pre_today.get("confirmed_tokens") or 0) + int(usage_rec.total_tokens)
        ),
        "15_clean_grant_closure": (
            post_grant is not None
            and post_grant.status == "consumed_completed"
            and grant_store.snapshot().get("active_grant") is None
        ),
    }
    all_15_passed = bool(passed_run and all(gates_15.values()))

    if all_15_passed and (not is_mock) and write_structured_output_marker and usage_rec is not None and audit is not None:
        so_rel = structured_output_verification_marker_rel(
            model,
            structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
        )
        so_marker = build_model_structured_output_marker(
            model=model,
            authorization_id=authorization_id,
            job_id=jid,
            grant_id=grant_obj.grant_id,
            request_id=str(usage_rec.request_id),
            package_id=pkg["package_id"],
            contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config=expected_reasoning_config_for_model(model) or {},
            schema_name="compact_market_analyst_diag_v1",
            schema_sha256=compact_fp,
            schema_bytes=22,
            prompt_bytes=prompt_bytes,
            first_content_ms=trace.get("first_content_ms"),
            total_ms=trace.get("total_ms"),
            prompt_tokens=int(usage_rec.prompt_tokens),
            completion_tokens=int(usage_rec.completion_tokens),
            total_tokens=int(usage_rec.total_tokens),
            schema_charged_in_prompt_tokens=False,
            observed_schema_prompt_overhead_tokens=0,
            normalization_classification=audit.normalization_classification,
            raw_response_sha256=audit.raw_sha256,
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            transport_profile=STREAMING_DIAGNOSTIC.name,
            structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
            compact_contract_version=COMPACT_SEMANTIC_CONTRACT_VERSION,
            prompt_contract_version=COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION,
            validation_fingerprint=compact_fp,
        )
        storage.atomic_write_json(so_rel, so_marker, overwrite=True)
        structured_marker_written = so_rel.as_posix()

    return {
        "schema_version": "v2.2.0-phase-b2c-adaptive-diagnostic-v1",
        "authorization_id": authorization_id,
        "job_id": jid,
        "grant_id": grant_obj.grant_id if grant_obj is not None else None,
        "provider": "mock_sse_streaming" if is_mock else "nvidia_nim",
        "model": model,
        "response_generation_mode": RESPONSE_MODE_JSON_OBJECT_COMPACT,
        "compact_contract_version": COMPACT_SEMANTIC_CONTRACT_VERSION,
        "prompt_contract_version": COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION,
        "is_mock": is_mock,
        "package_id": pkg["package_id"],
        "verdict": "PASSED" if all_15_passed else "FAILED",
        "all_15_gates_passed": all_15_passed,
        "gates_15": gates_15,
        "failure_classification": failure_classification,
        "halted_error": halted_error,
        "started_at_utc": started_iso,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_wall_seconds": total_wall_s,
        "prompt_metadata": {
            "prompt_bytes": prompt_bytes,
            "system_bytes": prompt_audit["system_bytes"],
            "user_bytes": prompt_audit["user_bytes"],
            "response_format": rf_payload,
            "compact_contract_fingerprint": compact_fp,
            "input_reservation_upper_bound": prompt_audit["input_reservation_upper_bound"],
            "effective_output_cap": prompt_audit["effective_output_cap"],
        },
        "usage": {
            "request_id": usage_rec.request_id if usage_rec else None,
            "http_status": usage_rec.status_code if usage_rec else None,
            "returned_model": usage_rec.model if usage_rec else None,
            "finish_reason": usage_rec.finish_reason if usage_rec else None,
            "prompt_tokens": int(usage_rec.prompt_tokens) if usage_rec else 0,
            "completion_tokens": int(usage_rec.completion_tokens) if usage_rec else 0,
            "total_tokens": int(usage_rec.total_tokens) if usage_rec else 0,
            "reserved_tokens": int(usage_rec.reserved_tokens) if usage_rec else 0,
            "effective_max_tokens": int(usage_rec.effective_max_tokens) if usage_rec else 0,
            "tokens_estimated": bool(usage_rec.tokens_estimated) if usage_rec else None,
            "first_byte_ms": trace.get("first_byte_ms"),
            "first_content_ms": trace.get("first_content_ms"),
            "total_ms": trace.get("total_ms"),
            "total_latency_ms": trace.get("total_ms"),
            "max_idle_ms": trace.get("max_idle_ms"),
            "sse_events": trace.get("sse_events_received"),
            "content_chunks": trace.get("content_chunks_received"),
            "reasoning_only_events": trace.get("reasoning_only_events_received"),
            "assembled_content_bytes": trace.get("assembled_content_bytes"),
            "assembled_whitespace_bytes": trace.get("assembled_whitespace_bytes"),
            "assembled_whitespace_ratio": trace.get("assembled_whitespace_ratio"),
            "assembled_newline_count": trace.get("assembled_newline_count"),
            "whitespace_loop_suspected": bool(trace.get("whitespace_loop_suspected", False)),
            "bytes_per_completion_token": trace.get("bytes_per_completion_token"),
            "normalization_classification": (
                "OUTPUT_TRUNCATED"
                if (usage_rec is not None and usage_rec.finish_reason == "length")
                else (audit.normalization_classification if audit is not None else trace.get("normalization_classification"))
            ),
            "retry_attempts": int(provider.budget.retry_attempts) if provider else 0,
        },
        "validation": audit.to_audit_dict() if audit is not None else None,
        "field_provenance": audit.field_provenance if audit is not None else {},
        "provenance_summary": summarize_field_provenance(audit.field_provenance) if audit is not None else {},
        "budget_reconciliation": {
            "date_utc": today_utc,
            "confirmed_requests_before": int(pre_today.get("confirmed_requests") or 0),
            "confirmed_requests_after": int(post_today.get("confirmed_requests") or 0),
            "confirmed_tokens_before": int(pre_today.get("confirmed_tokens") or 0),
            "confirmed_tokens_after": int(post_today.get("confirmed_tokens") or 0),
            "available_requests_after": int(post_today.get("available_requests") or 0),
            "available_tokens_after": int(post_today.get("available_tokens") or 0),
            "unresolved_requests_before": pre_unres_count,
            "unresolved_requests_after": post_unres_count,
            "unresolved_tokens_before": pre_unres_tokens,
            "unresolved_tokens_after": post_unres_tokens,
            "consecutive_failures_before": pre_consec,
            "consecutive_failures_after": int(post_ledger.get("consecutive_failures") or 0),
        },
        "grant_closure": {
            "grant_id": grant_obj.grant_id if grant_obj is not None else None,
            "terminal_status": post_grant.status if post_grant else None,
            "active_grants_after": 0 if grant_store.snapshot().get("active_grant") is None else 1,
        },
        "markers_preservation": {
            "qwen_marker_byte_identical": qwen_sha_before == qwen_sha_after,
            "qwen_marker_sha256": qwen_sha_after,
            "phase_b_streaming_marker_byte_identical": diag_sha_before == diag_sha_after,
            "phase_b_streaming_marker_sha256": diag_sha_after,
            "structured_output_marker_written": structured_marker_written,
        },
    }


def run_hybrid_five_agent_session(
    *,
    storage: ResearchStorage,
    model: str = DEFAULT_HYBRID_MODEL,
    authorization_id: str,
    session_id: str | None = None,
    job_id: str | None = None,
    objective: str = "Identify and deterministically evaluate one unseen pre-exposure XAUUSD strategy hypothesis.",
    existing_grant_id: str | None = None,
    http_client: httpx.Client | None = None,
    is_mock: bool = False,
    require_workflow_marker: bool = False,
    write_workflow_marker: bool = True,
    enforce_min_interval: bool = True,
    pacing_seconds: float = DEFAULT_INTER_AGENT_PACING_SECONDS,
    cancel_event: threading.Event | None = None,
    external_cancel_check: Callable[[], bool] | None = None,
    ledger_storage: ResearchStorage | None = None,
    dataset_storage: ResearchStorage | None = None,
    allow_memory_mutation: bool = True,
    session_store_root: ResearchStorage | None = None,
    persist_session_index: bool = True,
    use_provider_structured_schema: bool = True,
    response_generation_mode: str | None = None,
    schema_charged_in_prompt_tokens_override: bool | None = None,
    separate_validation_from_transport_accounting: bool = True,
) -> dict[str, Any]:
    """Execute one bounded, fail-closed five-agent hybrid research cycle end-to-end.

    Supports both:
      - Production Phase C (`storage == ledger_storage == dataset_storage`)
      - Production Phase D dashboard execution (`existing_grant_id` issued at Step 2 confirmation)
      - Isolated acceptance mode (`storage` = isolated temp/acceptance namespace while `ledger_storage`
        accounts live spend cleanly in production `SharedBudgetLedger` + `ExternalGrantStore` and
        `dataset_storage` reads pre-exposure XAUUSD Parquet archives read-only!).
    """
    started_dt = datetime.now(timezone.utc)
    started_iso = started_dt.isoformat()
    started_wall = time.perf_counter()

    sid = session_id or f"hyb-{uuid.uuid4().hex[:10]}"
    jid = job_id or f"job-{sid}"
    clean_obj = " ".join(str(objective or "").replace("\r\n", "\n").splitlines()).strip()
    if not clean_obj:
        clean_obj = "Identify and deterministically evaluate one unseen pre-exposure XAUUSD strategy hypothesis."

    # Separate accounting storage (grants + shared ledger + markers) from session/memory storage if isolated
    acct_storage = ledger_storage or storage
    ds_storage = dataset_storage or storage
    sess_storage = session_store_root or storage

    storage.ensure_structure()
    acct_storage.ensure_structure()
    sess_storage.ensure_structure()
    sess_store = ResearchSessionStore(sess_storage)
    ledger = SharedBudgetLedger(acct_storage)
    grant_store = ExternalGrantStore(acct_storage)
    worker = BackgroundResearchWorker(acct_storage)

    stages = _init_stage_list()
    agent_results: dict[str, Any] = {}
    agent_summaries: list[dict[str, Any]] = []
    prompt_headroom_live: dict[str, Any] = {}
    inter_agent_messages: list[dict[str, Any]] = []
    pacing_records: list[dict[str, Any]] = []
    bundle: dict[str, Any] | None = None
    proposal_firewall_result: dict[str, Any] | None = None
    duplicate_check_result: dict[str, Any] | None = None
    frozen_manifest: dict[str, Any] | None = None
    bt_result: dict[str, Any] | None = None
    bt_wall_seconds: float | None = None
    dsr_result: dict[str, Any] | None = None
    memory_admission: dict[str, Any] | None = None
    halted_stage: str | None = None
    halted_error: dict[str, Any] | None = None
    failure_classification: FailureClassification | None = None
    cancelled_by_operator = False
    cycle_passed = False
    workflow_marker_written: str | None = None
    n_trials_before = int(TrialRegistryStore(storage).summarize_counts().get("statistical_n_trials") or 0)
    n_trials_after = n_trials_before
    last_http_end_mono: float | None = None
    grant_obj: Any = None
    reservation: Any = None
    provider: NvidiaNimProvider | None = None
    cfg_fp = ""

    # Resolve explicit response-generation mode (zero silent fallback!)
    if response_generation_mode is None:
        active_response_mode = (
            RESPONSE_MODE_JSON_SCHEMA_STRICT if use_provider_structured_schema else RESPONSE_MODE_PROMPT_ONLY
        )
    elif str(response_generation_mode).strip().lower() == "auto":
        active_response_mode = get_preferred_response_mode(model)
    else:
        active_response_mode = str(response_generation_mode).strip()
    use_compact_json_object = active_response_mode == RESPONSE_MODE_JSON_OBJECT_COMPACT
    use_strict_json_schema = active_response_mode == RESPONSE_MODE_JSON_SCHEMA_STRICT
    active_prompt_version = (
        COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION if use_compact_json_object else PHASE_C_PROMPT_CONTRACT_VERSION
    )

    # Snapshot verification markers before run to prove Qwen & Phase B markers stay untouched
    qwen_marker_path = acct_storage.resolve_safe_path(LEGACY_QWEN_STREAMING_MARKER_REL)
    qwen_sha_before = hashlib.sha256(qwen_marker_path.read_bytes()).hexdigest() if qwen_marker_path.is_file() else None
    model_diag_path = acct_storage.resolve_safe_path(streaming_verification_marker_rel(model))
    model_diag_sha_before = hashlib.sha256(model_diag_path.read_bytes()).hexdigest() if model_diag_path.is_file() else None

    pre_ledger = ledger._read_doc_unlocked()
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pre_today = ledger._day_accounting(pre_ledger, today_utc)
    pre_confirmed_reqs = int(pre_today.get("confirmed_requests") or 0)
    pre_confirmed_toks = int(pre_today.get("confirmed_tokens") or 0)
    pre_consec = int(pre_ledger.get("consecutive_failures") or 0)

    def _is_cancelled() -> bool:
        if cancel_event is not None and cancel_event.is_set():
            return True
        if external_cancel_check is not None:
            try:
                if external_cancel_check():
                    return True
            except Exception:
                pass
        # Also inspect durable session state so dashboard Cancel stops cleanly between stages/pacing
        cur = sess_store.load_session(sid)
        if cur is not None and str(cur.get("state") or "").upper() in ("CANCELLED", "STOPPED"):
            return True
        return False

    def _persist_live_session(
        *,
        state_val: str,
        current_stage: str,
        latest_activity: str,
        current_strategy: str | None = None,
        current_strategy_family: str | None = None,
        latest_discovery: str | None = None,
        ended_at_utc: str | None = None,
        report_available: bool = False,
        report_path: str | None = None,
        report_md_path: str | None = None,
        outcome_summary: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        if not persist_session_index:
            return
        existing = sess_store.load_session(sid) or {}
        reqs_used = int(provider.budget.requests_dispatched) if provider is not None else 0
        toks_used = int(provider.budget.tokens_used) if provider is not None else 0
        # Live unresolved tokens snapshot
        try:
            unres_now = sum(
                int(u.get("reserved_tokens") or 0)
                for u in (ledger._read_doc_unlocked().get("unresolved_requests") or [])
                if str(u.get("job_id") or "") == jid
            )
        except Exception:
            unres_now = 0
        qual_st = (bt_result or {}).get("qualification", {}).get("status") if isinstance(bt_result, dict) else None
        payload = {
            **existing,
            "schema_version": "v2.2.0-hybrid-session-v1",
            "session_id": sid,
            "job_id": jid,
            "authorization_id": authorization_id,
            "grant_id": grant_obj.grant_id if grant_obj is not None else existing_grant_id,
            "objective": clean_obj,
            "preset": existing.get("preset") or "standard",
            "target_duration_minutes": int(existing.get("target_duration_minutes") or 15),
            "target_duration_seconds": int(existing.get("target_duration_seconds") or HYBRID_GRANT_TTL_SECONDS),
            "provider": "nvidia_nim" if not is_mock else "mock_sse_streaming",
            "model": model,
            "research_mode": "nvidia_hybrid",
            "historical_period": existing.get("historical_period")
            or f"XAUUSD pre-exposure training/validation (< {SEALED_HOLDOUT_CUTOFF_UTC})",
            "strategy_scope": existing.get("strategy_scope") or "Five-agent XAUUSD hybrid research (approved deterministic primitives)",
            "permitted_evidence": "Training & validation partitions only (sealed holdout permanently locked)",
            "state": state_val,
            "current_stage": current_stage,
            "stages": stages,
            "agent_summaries": agent_summaries,
            "current_strategy": current_strategy or existing.get("current_strategy"),
            "current_strategy_family": current_strategy_family or existing.get("current_strategy_family"),
            "started_at_utc": existing.get("started_at_utc") or started_iso,
            "deadline_utc": existing.get("deadline_utc")
            or (started_dt + timedelta(seconds=HYBRID_GRANT_TTL_SECONDS)).isoformat(),
            "ended_at_utc": ended_at_utc,
            "planned_evaluations": 1,
            "completed_evaluations": 1 if bt_result is not None else 0,
            "completed_backtests": 4 if bt_result is not None else 0,
            "qualified_count": 1 if qual_st == "VALIDATION_CANDIDATE" else 0,
            "rejected_count": 1 if (qual_st is not None and qual_st not in ("VALIDATION_CANDIDATE", "INCONCLUSIVE")) else 0,
            "inconclusive_count": 1 if qual_st == "INCONCLUSIVE" else 0,
            "memory_admissions_count": 1 if (memory_admission or {}).get("decision") == "ADMITTED" else 0,
            "memory_rejections_count": 0 if (memory_admission or {}).get("decision") == "ADMITTED" else (1 if ended_at_utc else 0),
            "requests_consumed": reqs_used,
            "max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
            "confirmed_tokens": toks_used,
            "unresolved_tokens": unres_now,
            "max_tokens": HYBRID_MAX_TOKENS,
            "latest_activity": latest_activity[:280],
            "latest_discovery": latest_discovery or existing.get("latest_discovery"),
            "failure_classification": failure_classification,
            "failure_reason": failure_reason,
            "current_blocker": failure_reason,
            "report_available": report_available,
            "report_path": report_path,
            "report_markdown_path": report_md_path,
            "outcome_summary": outcome_summary,
            "scientific_thresholds_preserved": True,
            "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
        }
        sess_store.save_session(payload)

    # Validate objective scope + model capability + verification markers fail-closed BEFORE any external call!
    try:
        halted_stage = "PREPARING_EVIDENCE"
        _set_stage(stages, "PREPARING_EVIDENCE", "running", detail="Validating scope, model markers, and pre-exposure XAUUSD evidence.")
        _persist_live_session(
            state_val="RUNNING",
            current_stage="PREPARING_EVIDENCE",
            latest_activity="Validating research objective scope, model verification markers, and pre-exposure XAUUSD data.",
        )

        obj_scope = validate_research_objective_scope(clean_obj)
        if not obj_scope["valid"]:
            raise HybridStageError(
                f"Research objective violated permitted scope: {','.join(obj_scope['violations'])}",
                stage_id="PREPARING_EVIDENCE",
                classification="authorization_failure",
                details={"violations": obj_scope["violations"]},
                count_as_provider_failure=False,
            )

        caps = get_model_capabilities(model)
        if caps is None:
            raise HybridStageError(
                f"Model [{model}] is not in the approved streaming capability registry.",
                stage_id="PREPARING_EVIDENCE",
                classification="authorization_failure",
                count_as_provider_failure=False,
            )

        exp_reasoning = expected_reasoning_config_for_model(model)
        eff_schema_charged_in_prompt: bool | None = (
            schema_charged_in_prompt_tokens_override
            if schema_charged_in_prompt_tokens_override is not None
            else (False if is_mock else None)
        )
        obs_schema_bpt: float | None = None
        if not is_mock:
            diag_chk = verify_model_streaming_marker(
                acct_storage,
                model=model,
                provider="nvidia_nim",
                endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
                contract_version=CONTRACT_SCHEMA_VERSION,
                expected_reasoning_config=exp_reasoning,
            )
            if not diag_chk["valid"]:
                raise HybridStageError(
                    f"Model [{model}] lacks a valid live Phase B streaming verification marker ({diag_chk['reason']}).",
                    stage_id="PREPARING_EVIDENCE",
                    classification="authorization_failure",
                    details={"diagnostic_marker": diag_chk},
                    count_as_provider_failure=False,
                )
            if use_compact_json_object or use_strict_json_schema:
                so_chk = verify_model_structured_output_marker(
                    acct_storage,
                    model=model,
                    provider="nvidia_nim",
                    endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
                    contract_version=CONTRACT_SCHEMA_VERSION,
                    expected_reasoning_config=exp_reasoning,
                    expected_structured_output_mode=active_response_mode,
                )
                if not so_chk["valid"]:
                    raise HybridStageError(
                        f"Model [{model}] lacks a valid mode-specific structured-output verification marker "
                        f"({active_response_mode}: {so_chk['reason']}); no silent downgrade.",
                        stage_id="PREPARING_EVIDENCE",
                        classification="authorization_failure",
                        details={"structured_output_marker": so_chk},
                        count_as_provider_failure=False,
                    )
                so_m = so_chk.get("marker") or {}
                if schema_charged_in_prompt_tokens_override is None:
                    eff_schema_charged_in_prompt = bool(so_m.get("schema_charged_in_prompt_tokens", False if use_compact_json_object else True))
                obs_schema_bpt = so_m.get("observed_prompt_bytes_per_token")
            if require_workflow_marker:
                wf_chk = verify_model_workflow_marker(
                    acct_storage,
                    model=model,
                    provider="nvidia_nim",
                    endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
                    contract_version=CONTRACT_SCHEMA_VERSION,
                    expected_reasoning_config=exp_reasoning,
                    expected_structured_output_mode=active_response_mode if (use_compact_json_object or use_strict_json_schema) else None,
                )
                if not wf_chk["valid"]:
                    raise HybridStageError(
                        f"Model [{model}] lacks a valid live Phase C five-agent workflow verification marker ({wf_chk['reason']}).",
                        stage_id="PREPARING_EVIDENCE",
                        classification="authorization_failure",
                        details={"workflow_marker": wf_chk},
                        count_as_provider_failure=False,
                    )

        bundle = build_pre_exposure_evidence_bundle(storage, dataset_storage=ds_storage)
        h1_ds = bundle["datasets"]["H1"]

        # Register / verify single-use V2 grant & worker queue binding
        existing_queue = worker.load_queue()
        if any(j.job_id == jid and j.status in ("running", "completed") for j in existing_queue):
            raise HybridStageError(
                f"Duplicate execution prevented: job [{jid}] is already registered in worker_queue.json.",
                stage_id="PREPARING_EVIDENCE",
                classification="authorization_failure",
                count_as_provider_failure=False,
            )

        qjob = QueuedResearchJob(
            job_id=jid,
            job_key=f"hybrid:{jid}",
            experiment_fingerprint="pending",
            dataset_path=h1_ds["dataset_path"],
            symbol="XAUUSD",
            timeframe="H1",
            strategy_override="ai_five_agent_hybrid_v220",
            requested_provider="nvidia_nim",
            model_override=model,
            random_seed=42,
            max_rounds=1,
            experiment_name=f"CONFLUENCE AI Hybrid Five-Agent Research ({sid})",
            max_requests=HYBRID_MAX_INFERENCE_REQUESTS,
            token_budget=HYBRID_MAX_TOKENS,
            max_completion_tokens=1250,
            timeout_seconds=165.0,
            deadline_seconds=float(HYBRID_GRANT_TTL_SECONDS),
            reasoning_mode="auto",
            dataset_id=h1_ds["filename"],
            dataset_sha256=h1_ds["sha256"],
            unlock_final_holdout=False,
            status="running",
            started_at_utc=started_iso,
            heartbeat_utc=started_iso,
            session_id=sid,
        )
        cfg_fp = compute_job_config_fingerprint(_job_config_dict(qjob))
        qjob.config_fingerprint = cfg_fp
        qjob.experiment_fingerprint = cfg_fp[:16]

        if existing_grant_id:
            loaded_g = grant_store.get_grant(existing_grant_id)
            if loaded_g is None or loaded_g.status != "active":
                raise HybridStageError(
                    f"Provided external grant [{existing_grant_id}] is missing or inactive.",
                    stage_id="PREPARING_EVIDENCE",
                    classification="authorization_failure",
                    count_as_provider_failure=False,
                )
            if loaded_g.model != model or loaded_g.job_id != jid:
                raise HybridStageError(
                    f"External grant [{existing_grant_id}] model/job mismatch (grant={loaded_g.model}/{loaded_g.job_id}, req={model}/{jid}).",
                    stage_id="PREPARING_EVIDENCE",
                    classification="authorization_failure",
                    count_as_provider_failure=False,
                )
            cfg_fp = loaded_g.config_fingerprint
            qjob.config_fingerprint = cfg_fp
            qjob.experiment_fingerprint = cfg_fp[:16]
            grant_obj = loaded_g
        else:
            grant_obj = grant_store.issue_grant_v2(
                operation_id=authorization_id,
                job_id=jid,
                config_fingerprint=cfg_fp,
                provider="nvidia_nim",
                model=model,
                dataset_id=h1_ds["filename"],
                dataset_sha256=h1_ds["sha256"],
                strategy="ai_five_agent_hybrid_v220",
                authorized_request_categories=[ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value],
                max_catalog_requests=HYBRID_MAX_CATALOG_REQUESTS,
                max_inference_requests=HYBRID_MAX_INFERENCE_REQUESTS,
                max_total_http_requests=HYBRID_MAX_TOTAL_HTTP_REQUESTS,
                max_tokens=HYBRID_MAX_TOKENS,
                max_concurrency=1,
                automatic_retries=0,
                ttl_seconds=HYBRID_GRANT_TTL_SECONDS,
                authorized_payload_categories=[
                    "pre_exposure_xauusd_summary_stats",
                    "eligible_non_holdout_research_memory_summary",
                    "deterministic_backtest_metrics",
                ],
                operator_authorization_ref=authorization_id,
                research_only_authority=True,
                execution_authority="DENIED",
            )
            grant_store.mark_started(grant_obj.grant_id, job_id=jid)

        qjob.grant_id = grant_obj.grant_id
        worker.save_queue([*existing_queue, qjob])

        reservation = ledger.reserve_job_budget(
            source="background_worker",
            job_id=jid,
            requests_needed=HYBRID_MAX_INFERENCE_REQUESTS,
            catalog_requests_needed=HYBRID_MAX_CATALOG_REQUESTS,
            tokens_needed=HYBRID_MAX_TOKENS,
            enforce_min_interval=enforce_min_interval,
        )

        cfg = NvidiaNimConfig(
            enabled=True,
            base_url=DEFAULT_NVIDIA_CHAT_ENDPOINT.rsplit("/chat/completions", 1)[0],
            model=model,
            timeout_seconds=165.0,
            experiment_deadline_seconds=float(HYBRID_GRANT_TTL_SECONDS),
            request_profile=STREAMING_RESEARCH,
            stream=True,
            allow_live_streaming=not is_mock,
            max_retries=0,
            min_request_interval_seconds=0.0 if is_mock else 0.5,
            allow_external_transmission=True,
            max_requests_per_cycle=HYBRID_MAX_INFERENCE_REQUESTS,
            token_budget_per_cycle=HYBRID_MAX_TOKENS,
            daily_request_budget=25,
            daily_token_budget=50000,
            max_completion_tokens=1250,
            reasoning_mode="auto",
            structured_output_mode=active_response_mode,
            separate_validation_from_transport_accounting=separate_validation_from_transport_accounting,
            allow_markdown_json_fence=not use_compact_json_object,
            cancel_event=cancel_event,
        )
        provider = NvidiaNimProvider(
            config=cfg,
            http_client=http_client,
            storage=acct_storage,
            budget_ledger=ledger,
            budget_job_id=jid,
            budget_source="background_worker",
            grant_store=grant_store,
            grant_id=grant_obj.grant_id,
            grant_job_id=jid,
            grant_config_fingerprint=cfg_fp,
            grant_dataset_sha256=h1_ds["sha256"],
        )

        _set_stage(
            stages,
            "PREPARING_EVIDENCE",
            "completed",
            detail=(
                f"Prepared pre-exposure XAUUSD bundle ({bundle['tf_stats']['H1']['bars']:,} H1 bars, "
                f"{bundle['expected_a1_numeric']['eligible_memory_records']} eligible memory records, 0 holdout rows)."
            ),
        )
        _persist_live_session(
            state_val="RUNNING",
            current_stage="MARKET_ANALYST",
            latest_activity="Pre-exposure evidence prepared; dispatching Agent 1 (Market Analyst).",
        )

        known_ids = set(bundle["known_evidence_ids"])
        known_ids_with_bt = known_ids | {"ev:bt:phase_c_result"}

        def _check_grant_and_cancel() -> None:
            if _is_cancelled():
                raise Incomplete("cancelled_by_operator")
            g = grant_store.get_grant(grant_obj.grant_id)
            if g is None or g.status != "active":
                raise Incomplete("grant_revoked_during_pacing")

        def _run_agent(
            stage_id: str,
            role: str,
            recipient: str,
            sys_p: str,
            usr_p: str,
            max_tokens: int,
            allowed_refs: set[str],
            expected_numeric: dict[str, Any] | None = None,
            required_ev_refs: set[str] | None = None,
            det_qual_status: str | None = None,
        ) -> tuple[dict[str, Any], Any]:
            nonlocal last_http_end_mono, halted_stage, cancelled_by_operator
            halted_stage = stage_id
            if _is_cancelled():
                cancelled_by_operator = True
                _set_stage(stages, stage_id, "cancelled", detail="Cancelled by operator before agent dispatch.")
                raise HybridStageError(
                    f"Cancelled by operator prior to {role}.",
                    stage_id=stage_id,
                    classification="authorization_failure",
                    count_as_provider_failure=False,
                )

            _set_stage(stages, stage_id, "running", detail=f"Running {AGENT_ROLE_LABELS[role]} via {model}.")
            _persist_live_session(
                state_val="RUNNING",
                current_stage=stage_id,
                latest_activity=f"Running {AGENT_ROLE_LABELS[role]} ({model})...",
            )

            rf_spec: dict[str, Any] | None = None
            outbound_rf: dict[str, Any] | None = None
            if use_compact_json_object:
                outbound_rf = {"type": "json_object"}
                hr = audit_compact_v1_prompt_headroom(
                    role,  # type: ignore[arg-type]
                    sys_p,
                    usr_p,
                    model=model,
                    requested_max_tokens=max_tokens,
                )
            else:
                if use_strict_json_schema:
                    try:
                        usr_ev_list = json.loads(usr_p).get("ev")
                    except Exception:
                        usr_ev_list = None
                    prompt_ev_tuple = tuple(
                        sorted({str(e).strip() for e in (usr_ev_list or []) if isinstance(e, str) and str(e).strip() in allowed_refs})
                    )
                    rf_spec = build_provider_response_format_for_role(
                        role,  # type: ignore[arg-type]
                        model=model,
                        expected_numeric_facts=expected_numeric if role == "market_analyst" else None,
                        allowed_evidence_ids=prompt_ev_tuple if prompt_ev_tuple else tuple(sorted(allowed_refs)),
                        allowed_strategy_names=(
                            ("mtf_confluence", "breakout", "volatility_filtered_trend", "trend_continuation", "breakout_retest")
                            if role == "strategy_researcher"
                            else None
                        ),
                        allowed_timeframes=("M15", "H1", "H4"),
                    )
                    outbound_rf = rf_spec["response_format"]

                hr = audit_prompt_against_v53_contract(
                    role,  # type: ignore[arg-type]
                    sys_p,
                    usr_p,
                    model=model,
                    requested_max_tokens=max_tokens,
                    expected_estimator_method="worst_case_utf8_byte_fallback" if model != "qwen/qwen4-35b-a3b" else None,
                    response_format=outbound_rf,
                    schema_charged_in_prompt_tokens=eff_schema_charged_in_prompt if rf_spec else None,
                    observed_schema_bytes_per_token=obs_schema_bpt if rf_spec else None,
                    schema_constrained=bool(use_strict_json_schema),
                )
                if rf_spec is not None:
                    hr["provider_schema_name"] = rf_spec["schema_name"]
                    hr["provider_schema_sha256"] = rf_spec["schema_sha256"]
            prompt_headroom_live[role] = hr
            if not hr["overall_ok"]:
                _set_stage(stages, stage_id, "failed", detail="Pre-dispatch prompt contract/headroom gate failed.")
                raise HybridStageError(
                    f"Agent [{role}] failed pre-dispatch contract/headroom gate (eff_out={hr['effective_output_cap']}, schema_overhead={hr['provider_schema_overhead_tokens']}).",
                    stage_id=stage_id,
                    classification="budget_rejection" if not hr["headroom_ok"] else "schema_violation",
                    details={"headroom_audit": hr},
                    count_as_provider_failure=False,
                )

            if last_http_end_mono is not None and pacing_seconds > 0.0:
                try:
                    waited = pace_between_sequential_requests(
                        last_request_end_monotonic=last_http_end_mono,
                        expiry_utc=grant_obj.expires_at_utc,
                        min_pacing_seconds=pacing_seconds,
                        cancel_event=cfg.cancel_event,
                        grant_check=_check_grant_and_cancel,
                    )
                    pacing_records.append(
                        {"before_role": role, "waited_seconds": round(float(waited), 3), "min_target_seconds": pacing_seconds}
                    )
                except Incomplete as inc:
                    if "cancelled" in str(inc).lower() or _is_cancelled():
                        cancelled_by_operator = True
                        _set_stage(stages, stage_id, "cancelled", detail="Cancelled cleanly during inter-agent pacing.")
                        raise HybridStageError(
                            f"Cancelled cleanly during inter-agent pacing before {role}.",
                            stage_id=stage_id,
                            classification="authorization_failure",
                            count_as_provider_failure=False,
                        ) from inc
                    _set_stage(stages, stage_id, "failed", detail=f"Pacing halted: {inc}")
                    raise HybridStageError(
                        f"Inter-agent pacing halted before {role}: {inc}",
                        stage_id=stage_id,
                        classification="authorization_failure",
                        count_as_provider_failure=False,
                    ) from inc

            raw_text, usage_rec = provider._post_chat_completion(
                system_prompt=sys_p,
                user_prompt=usr_p,
                model=model,
                max_tokens=max_tokens,
                apply_reasoning_control=True,
                agent_role=role,
                response_format=outbound_rf,
                schema_overhead_tokens=int(hr.get("provider_schema_overhead_tokens") or 0),
            )
            last_http_end_mono = time.monotonic()

            trace = dict(usage_rec.transport or {})
            if (
                usage_rec.status_code != 200
                or usage_rec.model != model
                or usage_rec.finish_reason != "stop"
                or usage_rec.tokens_estimated
                or usage_rec.budget_exceeded_reservation
                or provider.budget.retry_attempts != 0
            ):
                val_st = "OUTPUT_TRUNCATED" if usage_rec.finish_reason == "length" else "INVALID_RESPONSE_SCHEMA"
                if usage_rec.request_id and not usage_rec.tokens_estimated:
                    try:
                        ledger.mark_structured_validation(
                            request_id=usage_rec.request_id,
                            valid=False,
                            normalization_classification=val_st,
                            validation_state=val_st,
                        )
                    except Exception:
                        pass
                _set_stage(stages, stage_id, "failed", detail=f"Transport/usage gate rejected ({usage_rec.finish_reason}).")
                cls_err: FailureClassification = (
                    "schema_violation"
                    if usage_rec.finish_reason == "length"
                    else ("budget_rejection" if usage_rec.budget_exceeded_reservation else "transport_failure")
                )
                raise HybridStageError(
                    f"Agent [{role}] failed transport/usage/model gate: status={usage_rec.status_code}, "
                    f"model={usage_rec.model}, finish_reason={usage_rec.finish_reason}, "
                    f"estimated={usage_rec.tokens_estimated}, overshoot={usage_rec.budget_exceeded_reservation}",
                    stage_id=stage_id,
                    classification=cls_err,
                    count_as_provider_failure=True,
                )

            field_prov: dict[str, Any] = {}
            prov_summary: dict[str, Any] = {}
            if use_compact_json_object:
                compact_audit = validate_compact_and_assemble_v53(
                    raw_text,
                    expected_role=role,  # type: ignore[arg-type]
                    known_evidence_ids=allowed_refs,
                    session_id=sid,
                    diagnostic=False,
                    allow_single_markdown_fence=False,
                    verified_numeric_summary=expected_numeric if role == "market_analyst" else None,
                    expected_numeric_facts=expected_numeric if role == "market_analyst" else None,
                    deterministic_qualification_status=det_qual_status,
                    required_evidence_ids=required_ev_refs,
                )
                audit = compact_audit
                field_prov = dict(compact_audit.field_provenance)
                prov_summary = summarize_field_provenance(compact_audit.field_provenance) if compact_audit.field_provenance else {}
                sem_passed = bool(compact_audit.full_v53_validation_passed)
            else:
                audit = validate_agent_contract_response(
                    raw_text,
                    expected_role=role,  # type: ignore[arg-type]
                    known_evidence_ids=allowed_refs,
                    allow_single_markdown_fence=True,
                    expected_numeric_facts=expected_numeric,
                )
                sem_passed = bool(audit.semantic_validation_passed)

            if usage_rec.request_id and not usage_rec.tokens_estimated:
                try:
                    ledger.mark_structured_validation(
                        request_id=usage_rec.request_id,
                        valid=audit.overall_valid,
                        normalization_classification=audit.normalization_classification,
                        validation_state="VALIDATED" if audit.overall_valid else "INVALID_RESPONSE_SCHEMA",
                    )
                except Exception:
                    pass

            rec: dict[str, Any] = {
                "passed": audit.overall_valid,
                "response_generation_mode": active_response_mode,
                "request_id": usage_rec.request_id,
                "http_status": usage_rec.status_code,
                "returned_model": usage_rec.model,
                "finish_reason": usage_rec.finish_reason,
                "first_content_ms": trace.get("first_content_ms"),
                "total_ms": trace.get("total_ms") if trace.get("total_ms") is not None else usage_rec.latency_ms,
                "max_idle_ms": trace.get("max_idle_ms"),
                "sse_events": trace.get("sse_events_received"),
                "content_chunks": trace.get("content_chunks_received"),
                "reasoning_only_events": trace.get("reasoning_only_events_received"),
                "assembled_content_bytes": trace.get("assembled_content_bytes"),
                "assembled_whitespace_bytes": trace.get("assembled_whitespace_bytes"),
                "assembled_whitespace_ratio": trace.get("assembled_whitespace_ratio"),
                "assembled_newline_count": trace.get("assembled_newline_count"),
                "whitespace_loop_suspected": bool(trace.get("whitespace_loop_suspected", False)),
                "prompt_tokens": usage_rec.prompt_tokens,
                "completion_tokens": usage_rec.completion_tokens,
                "total_tokens": usage_rec.total_tokens,
                "reserved_tokens": usage_rec.reserved_tokens,
                "effective_max_tokens": usage_rec.effective_max_tokens,
                "tokens_estimated": usage_rec.tokens_estimated,
                "confirmed_reasoning_tokens": trace.get("confirmed_reasoning_tokens"),
                "raw_validation_passed": audit.raw_validation_passed,
                "normalization_classification": audit.normalization_classification,
                "semantic_validation_passed": sem_passed,
                "evidence_guard_passed": audit.evidence_guard_passed,
                "numeric_checks": audit.numeric_checks,
                "rejection_reasons": audit.rejection_reasons,
                "raw_sha256": audit.raw_sha256,
                "raw_bytes": audit.raw_bytes,
                "field_provenance": field_prov,
                "provenance_summary": prov_summary,
                "validated_payload": audit.validated_payload,
            }
            agent_results[role] = rec
            if not audit.overall_valid or audit.validated_payload is None:
                rec["sanitized_diagnostics"] = diagnose_validation_failures_sanitized(
                    raw_text,
                    expected_role=role,  # type: ignore[arg-type]
                    known_evidence_ids=allowed_refs,
                    expected_numeric_facts=expected_numeric,
                )
                rec["raw_preview_redacted"] = sanitize_error_text(raw_text)
                agent_summaries.append(_build_validated_agent_summary(role, rec))
                fcls = classify_contract_rejection(audit.rejection_reasons)
                _set_stage(stages, stage_id, "rejected", detail=f"Strict validator rejected: {audit.rejection_reasons[:2]}")
                raise HybridStageError(
                    f"Agent [{role}] failed strict v5.3 contract validation: {audit.rejection_reasons}",
                    stage_id=stage_id,
                    classification=fcls,
                    details={"rejection_reasons": audit.rejection_reasons},
                    count_as_provider_failure=True,
                )

            vp = audit.validated_payload
            agent_summaries.append(_build_validated_agent_summary(role, rec))
            msg = InterAgentMessage(
                message_id=f"msg-{uuid.uuid4().hex[:8]}",
                operation_id=authorization_id,
                sender_role=role,  # type: ignore[arg-type]
                recipient_role=recipient,  # type: ignore[arg-type]
                referenced_evidence_ids=list(vp["evidence_references"]),
                findings=list(vp["findings"]),
                assumptions=[],
                uncertainties=list(vp["uncertainty"]),
                requested_action=str(vp["proposed_research_action"])[:240],
                created_at_utc=datetime.now(timezone.utc).isoformat(),
                inference_origin="mock_deterministic" if is_mock else "nvidia_nim_live",
                payload={
                    "handoff": vp["handoff"],
                    "confidence": vp["confidence"],
                    "tokens": usage_rec.total_tokens,
                    "request_id": usage_rec.request_id,
                },
            )
            inter_agent_messages.append(msg.model_dump())
            _set_stage(
                stages,
                stage_id,
                "completed",
                detail=f"Validated ({usage_rec.total_tokens} tok, {audit.normalization_classification}).",
            )
            _persist_live_session(
                state_val="RUNNING",
                current_stage=stage_id,
                latest_activity=f"{AGENT_ROLE_LABELS[role]} completed ({usage_rec.total_tokens} tokens).",
            )
            return vp, usage_rec

        # Stage 2: Agent 1 — Market Analyst
        obj_context = clean_obj if clean_obj else None
        if use_compact_json_object:
            s1, u1 = build_market_analyst_compact_v1_prompt(bundle, research_objective=obj_context)
        else:
            s1, u1 = build_market_analyst_v53_prompt(
                bundle,
                research_objective=obj_context,
                schema_constrained=use_strict_json_schema,
            )
        a1_out, _ = _run_agent(
            "MARKET_ANALYST",
            "market_analyst",
            "strategy_researcher",
            s1,
            u1,
            900,
            known_ids,
            bundle["expected_a1_numeric"],
        )

        # Stage 3: Agent 2 — Strategy Researcher
        if use_compact_json_object:
            s2, u2 = build_strategy_researcher_compact_v1_prompt(bundle, a1_out, research_objective=obj_context)
        else:
            s2, u2 = build_strategy_researcher_v53_prompt(
                bundle,
                a1_out,
                research_objective=obj_context,
                schema_constrained=use_strict_json_schema,
            )
        a2_out, _ = _run_agent(
            "STRATEGY_RESEARCHER",
            "strategy_researcher",
            "risk_analyst",
            s2,
            u2,
            1250,
            known_ids,
        )

        # Stage 4: Agent 3 — Risk Analyst
        if use_compact_json_object:
            s3, u3 = build_risk_analyst_compact_v1_prompt(bundle, a2_out)
        else:
            s3, u3 = build_risk_analyst_v53_prompt(
                bundle,
                a2_out,
                schema_constrained=use_strict_json_schema,
            )
        a3_out, _ = _run_agent(
            "RISK_ANALYST",
            "risk_analyst",
            "deterministic_validator",
            s3,
            u3,
            900,
            known_ids,
        )

        # Stage 5: Deterministic Validation (Risk verdict + Proposal Firewall + Duplicate Fingerprint + Manifest Freeze)
        halted_stage = "DETERMINISTIC_VALIDATION"
        _set_stage(stages, "DETERMINISTIC_VALIDATION", "running", detail="Checking risk verdict, proposal firewall & fingerprint uniqueness.")
        _persist_live_session(
            state_val="RUNNING",
            current_stage="DETERMINISTIC_VALIDATION",
            latest_activity="Running deterministic proposal firewall and canonical fingerprint deduplication.",
            current_strategy=f"{(a2_out.get('proposal') or {}).get('strategy_name')}@{(a2_out.get('proposal') or {}).get('timeframe')}",
            current_strategy_family=(a2_out.get("proposal") or {}).get("research_family"),
        )

        if a3_out["risk_verdict"] != "APPROVE_FOR_BOUNDED_RESEARCH_ONLY":
            _set_stage(stages, "DETERMINISTIC_VALIDATION", "rejected", detail=f"Risk Analyst verdict: {a3_out['risk_verdict']}")
            raise HybridStageError(
                f"Risk Analyst did not approve bounded research: {a3_out['risk_verdict']}",
                stage_id="DETERMINISTIC_VALIDATION",
                classification="proposal_rejection",
                count_as_provider_failure=True,
            )

        fw = validate_ai_research_proposal(
            a2_out["proposal"], known_evidence_ids=known_ids, max_trials_allowed=1
        )
        proposal_firewall_result = fw.model_dump()
        if not fw.accepted or fw.normalized_proposal is None:
            _set_stage(stages, "DETERMINISTIC_VALIDATION", "rejected", detail=f"Firewall rejected: {fw.rejection_reasons[:2]}")
            raise HybridStageError(
                f"Deterministic proposal firewall rejected proposal: {fw.rejection_reasons}",
                stage_id="DETERMINISTIC_VALIDATION",
                classification="proposal_rejection",
                details={"firewall_reasons": fw.rejection_reasons},
                count_as_provider_failure=True,
            )

        norm_prop = fw.normalized_proposal
        tf = str(norm_prop["timeframe"]).upper()
        if tf not in bundle["datasets"]:
            _set_stage(stages, "DETERMINISTIC_VALIDATION", "rejected", detail=f"Unsupported timeframe: {tf}")
            raise HybridStageError(
                f"Proposed timeframe [{tf}] unavailable in approved pre-exposure XAUUSD datasets.",
                stage_id="DETERMINISTIC_VALIDATION",
                classification="proposal_rejection",
                count_as_provider_failure=True,
            )
        ds_sel = bundle["datasets"][tf]

        val_params = _normalize_validated_params(norm_prop["strategy_name"], norm_prop["strategy_params"])
        stop_mult = float(norm_prop["stop_atr_mult"])
        risk_dict = _normalize_risk_dict(
            {
                "max_risk_per_trade_pct": float(norm_prop["max_risk_per_trade_pct"]),
                "stop_loss_atr_mult": stop_mult,
                "take_profit_atr_mult": round(stop_mult * 1.5, 4),
                "max_drawdown_halt_pct": 12.0,
            }
        )
        cand_fp = _canonical_candidate_fingerprint("XAUUSD", tf, norm_prop["strategy_name"], val_params, risk_dict)
        is_dup = cand_fp in bundle["historical_fingerprints"]
        duplicate_check_result = {
            "canonical_fingerprint": cand_fp,
            "checked_against_count": len(bundle["historical_fingerprints"]),
            "is_duplicate": is_dup,
        }
        if is_dup:
            _set_stage(stages, "DETERMINISTIC_VALIDATION", "rejected", detail=f"Duplicate fingerprint rejected ({cand_fp[:12]}).")
            raise HybridStageError(
                f"Duplicate configuration prevented: canonical_fingerprint [{cand_fp}] already evaluated!",
                stage_id="DETERMINISTIC_VALIDATION",
                classification="proposal_rejection",
                details={"duplicate_check": duplicate_check_result},
                count_as_provider_failure=True,
            )

        parent_mem_ids = [
            r
            for r in dict.fromkeys([*a1_out["evidence_references"], *a2_out["evidence_references"]])
            if not r.startswith("ev:")
        ]
        candidate = {
            "candidate_id": f"hyb-{uuid.uuid4().hex[:8]}",
            "blueprint_id": str(norm_prop["proposal_id"]),
            "family": STRATEGY_FAMILY_LABELS.get(norm_prop["strategy_name"], norm_prop["research_family"]),
            "symbol": "XAUUSD",
            "timeframe": tf,
            "strategy_name": norm_prop["strategy_name"],
            "params": val_params,
            "risk": risk_dict,
            "rationale": norm_prop["rationale"],
            "hypothesis_origin": "nvidia_hybrid_five_agent_hypothesis",
            "target_weakness": a2_out["single_changed_factor"],
            "parent_memory_ids": parent_mem_ids,
            "canonical_fingerprint": cand_fp,
            "dataset_filename": ds_sel["filename"],
            "dataset_path": ds_sel["dataset_path"],
            "dataset_sha256": ds_sel["sha256"],
        }
        frozen_manifest = {
            "schema_version": "hybrid-frozen-candidate-manifest-v1",
            "authorization_id": authorization_id,
            "job_id": jid,
            "session_id": sid,
            "model": model,
            "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
            "epistemic_label": "ai_hypothesis",
            "candidate": candidate,
            "exclusive_holdout_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
            "holdout_locked": True,
            "broker_execution_authority": "DENIED",
            "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
            "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        manifest_sha = hashlib.sha256(json.dumps(frozen_manifest, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        frozen_manifest["manifest_sha256"] = manifest_sha
        sess_storage.atomic_write_json(
            Path(f"experiments/research_sessions/{sid}/frozen_manifest.json"),
            frozen_manifest,
            overwrite=True,
        )
        _set_stage(
            stages,
            "DETERMINISTIC_VALIDATION",
            "completed",
            detail=f"Proposal accepted & manifest frozen ({norm_prop['strategy_name']}@{tf}, fp={cand_fp[:10]}).",
        )

        # Stage 6: Genuine Deterministic Historical Backtesting (Train + Val 1.0x / 1.5x / 2.0x)
        halted_stage = "HISTORICAL_BACKTESTING"
        _set_stage(
            stages,
            "HISTORICAL_BACKTESTING",
            "running",
            detail=f"Running 4 deterministic replays for {norm_prop['strategy_name']}@{tf} (train + 1x/1.5x/2x val).",
        )
        _persist_live_session(
            state_val="RUNNING",
            current_stage="HISTORICAL_BACKTESTING",
            latest_activity=f"Running deterministic backtests for {norm_prop['strategy_name']} ({tf}) under 1.0x/1.5x/2.0x costs.",
            current_strategy=f"{norm_prop['strategy_name']}@{tf}",
            current_strategy_family=candidate["family"],
        )

        # Ensure candidate dataset file is resolvable via `storage` (copy read-only if isolated storage lacks dataset)
        bt_ds_rel = Path(ds_sel["dataset_path"])
        if not storage.resolve_safe_path(bt_ds_rel).is_file():
            src_ds = ds_storage.resolve_safe_path(bt_ds_rel)
            dst_ds = storage.resolve_safe_path(bt_ds_rel)
            dst_ds.parent.mkdir(parents=True, exist_ok=True)
            dst_ds.write_bytes(src_ds.read_bytes())

        t_bt0 = time.perf_counter()
        bt_result = evaluate_single_xauusd_candidate(
            storage=storage,
            session_id=sid,
            candidate=candidate,
            cumulative_n_trials_before=n_trials_before,
        )
        bt_wall_seconds = round(time.perf_counter() - t_bt0, 3)
        if int(bt_result["dataset"]["holdout_rows_accessed"]) != 0:
            raise HybridStageError(
                "CRITICAL: Non-zero holdout rows accessed during deterministic replay!",
                stage_id="HISTORICAL_BACKTESTING",
                classification="local_worker_failure",
                count_as_provider_failure=False,
            )

        n_trials_after = int(TrialRegistryStore(storage).summarize_counts().get("statistical_n_trials") or (n_trials_before + 1))
        val_rets = bt_result["statistical_validation"].get("validation_trade_returns") or []
        dsr_prob: float | None = None
        if len(val_rets) >= 5:
            dsr_out = compute_deflated_sharpe_ratio(val_rets, num_evaluated_trials=max(1, n_trials_after))
            dsr_result = dsr_out
            dsr_prob = dsr_out.get("dsr_probability")
            bt_result["statistical_validation"]["session_dsr"] = dsr_out

        holm_row = bt_result["statistical_validation"].get("preliminary_holm") or {}
        boot_row = bt_result["statistical_validation"].get("moving_block_bootstrap") or {}
        bt_result["qualification"] = classify_strategy_qualification(
            train_trades=int(bt_result["training_metrics"]["trade_count"]),
            val_trades=int(bt_result["validation_metrics"]["trade_count"]),
            val_net_usd=float(bt_result["validation_metrics"]["net_profit_usd"]),
            val_1_5x_stressed_net_usd=float(bt_result["cost_stress"]["1_5x_net_usd"]),
            train_dd_pct=float(bt_result["training_metrics"]["max_drawdown_pct"]),
            val_dd_pct=float(bt_result["validation_metrics"]["max_drawdown_pct"]),
            holm_reject_null=bool(holm_row.get("reject_null", False)),
            boot_ci95_low=boot_row.get("ci95_low"),
            dsr_probability=dsr_prob,
            protective_stop_enabled=True,
            risk_per_trade_pct=float(bt_result["risk_config"]["max_risk_per_trade_pct"]),
            benchmark_gate_passed=bool(bt_result["benchmark_comparison"]["benchmark_gate_passed"]),
        )
        vm_bt = bt_result["validation_metrics"]
        _set_stage(
            stages,
            "HISTORICAL_BACKTESTING",
            "completed",
            detail=(
                f"4 replays done ({bt_wall_seconds:.2f}s): Val ${vm_bt['net_profit_usd']:+.2f}, "
                f"{vm_bt['trade_count']} trades, DD {vm_bt['max_drawdown_pct']:.2f}% -> {bt_result['qualification']['status']}."
            ),
        )
        _persist_live_session(
            state_val="RUNNING",
            current_stage="BACKTEST_REVIEWER",
            latest_activity=f"Backtests complete ({bt_result['qualification']['status']}); dispatching Agent 4 (Backtest Reviewer).",
            current_strategy=f"{norm_prop['strategy_name']}@{tf}",
            current_strategy_family=candidate["family"],
            latest_discovery=(
                f"{norm_prop['strategy_name']} ({tf}): val ${vm_bt['net_profit_usd']:+.2f}, "
                f"{vm_bt['trade_count']} trades, DD {vm_bt['max_drawdown_pct']:.2f}% ({bt_result['qualification']['status']})."
            ),
        )

        # Stage 7: Agent 4 — Backtest Reviewer
        if use_compact_json_object:
            s4, u4 = build_backtest_reviewer_compact_v1_prompt(a2_out, a3_out, bt_result, dsr_prob, n_trials_after)
        else:
            s4, u4 = build_backtest_reviewer_v53_prompt(
                a2_out,
                a3_out,
                bt_result,
                dsr_prob,
                n_trials_after,
                schema_constrained=use_strict_json_schema,
            )
        a4_out, _ = _run_agent(
            "BACKTEST_REVIEWER",
            "backtest_reviewer",
            "research_coordinator",
            s4,
            u4,
            1250,
            known_ids_with_bt,
            required_ev_refs={"ev:bt:phase_c_result"} if use_compact_json_object else None,
        )

        # Stage 8: Agent 5 — Research Coordinator
        if use_compact_json_object:
            s5, u5 = build_research_coordinator_compact_v1_prompt(a1_out, a2_out, a3_out, a4_out, bt_result, n_trials_after)
        else:
            s5, u5 = build_research_coordinator_v53_prompt(
                a1_out,
                a2_out,
                a3_out,
                a4_out,
                bt_result,
                n_trials_after,
                schema_constrained=use_strict_json_schema,
            )
        a5_out, _ = _run_agent(
            "RESEARCH_COORDINATOR",
            "research_coordinator",
            "orchestrator",
            s5,
            u5,
            900,
            known_ids_with_bt,
            det_qual_status=bt_result["qualification"]["status"],
        )

        # Stage 9: Governed Research Memory Review & Admission
        halted_stage = "MEMORY_REVIEW"
        _set_stage(stages, "MEMORY_REVIEW", "running", detail="Applying Research Memory governance admission rules.")
        _persist_live_session(
            state_val="RUNNING",
            current_stage="MEMORY_REVIEW",
            latest_activity="Recording governed deterministic evidence in Research Memory.",
        )

        qst = bt_result["qualification"]["status"]
        vm = bt_result["validation_metrics"]
        tm = bt_result["training_metrics"]
        cs = bt_result["cost_stress"]
        ds_info = bt_result["dataset"]
        tp = ds_info.get("training_period") or {}
        vp = ds_info.get("validation_period") or {}
        train_bounds = {"start_utc": str(tp["start_utc"]), "end_utc": str(tp["end_utc"])} if tp.get("start_utc") else None
        val_bounds = {"start_utc": str(vp["start_utc"]), "end_utc": str(vp["end_utc"])} if vp.get("start_utc") else None
        actual_period = (
            {"start_utc": train_bounds["start_utc"], "end_utc": val_bounds["end_utc"], "scope": "training_and_validation_pre_exposure"}
            if (train_bounds and val_bounds)
            else None
        )
        if qst == "VALIDATION_CANDIDATE":
            cat = "backtest_outcome"
            outcome_st = "positive"
        elif qst == "INCONCLUSIVE":
            cat = "backtest_outcome"
            outcome_st = "inconclusive"
        else:
            cat = "rejected_hypothesis"
            outcome_st = "positive" if (vm["net_profit_usd"] > 0 and cs["1_5x_net_usd"] > 0 and vm["max_drawdown_pct"] < 5.0) else "negative"

        mem_entry = ResearchMemoryEntry(
            schema_version=2,
            entry_id=f"mem-{uuid.uuid4().hex[:10]}",
            category=cat,
            epistemic_label="backtest_result",
            agent=f"CONFLUENCE AI Hybrid Five-Agent Research ({model})",
            agent_id="nvidia_hybrid_five_agent_v220",
            symbol="XAUUSD",
            timeframe=tf,
            experiment_id=sid,
            cycle_id=sid,
            summary=(
                f"Hybrid 5-agent ({model}) hypothesis {bt_result['strategy_name']} ({tf}, {val_params.get('direction_mode')}) "
                f"val net ${vm['net_profit_usd']:+.2f} ({vm['trade_count']} trades, max DD {vm['max_drawdown_pct']:.2f}%), "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}, 2.0x stress ${cs['2_0x_net_usd']:+.2f} -> {qst}."
            ),
            outcome_status=outcome_st,
            provider_mode="local_deterministic" if is_mock else "nvidia_nim",
            requested_provider="nvidia_nim",
            actual_provider="local_deterministic" if is_mock else "nvidia_nim",
            provider="local_deterministic" if is_mock else "nvidia_nim",
            execution_outcome="local_deterministic" if is_mock else "real_nvidia",
            execution_classification="nvidia_hybrid_five_agent_plus_deterministic_engine",
            cycle_finalization_state="finalized_completed",
            research_completeness="completed_cycle",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            evaluation_manifest_fingerprint=ds_info.get("manifest_fingerprint"),
            exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            dataset_id=ds_info.get("filename"),
            dataset_sha256=ds_info.get("sha256"),
            dataset_checksum=ds_info.get("sha256"),
            data_period_start_utc=actual_period["start_utc"] if actual_period else None,
            data_period_end_utc=actual_period["end_utc"] if actual_period else None,
            training_period=train_bounds,
            validation_period=val_bounds,
            actual_evidence_period=actual_period,
            evidence_availability_utc=actual_period["end_utc"] if actual_period else None,
            evaluation_stage="post_experiment_archival",
            evidence_origin="deterministic_backtest",
            evidence_classification="in_sample_safe",
            partition_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            parent_evidence_refs=parent_mem_ids,
            derived_evidence_references=parent_mem_ids,
            evidence_references=[
                f"session:{sid}",
                f"candidate:{candidate['candidate_id']}",
                f"candidate_fp:{cand_fp}",
                f"operation:{authorization_id}",
            ],
            experiment_config={
                "model": model,
                "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
                "strategy_name": bt_result["strategy_name"],
                "timeframe": tf,
                "params": val_params,
                "risk_config": bt_result["risk_config"],
                "hypothesis_origin": "nvidia_hybrid_five_agent_hypothesis",
                "target_weakness": a2_out["single_changed_factor"],
            },
            evidence={
                "operation_id": authorization_id,
                "model": model,
                "grant_id": grant_obj.grant_id,
                "session_id": sid,
                "candidate_id": candidate["candidate_id"],
                "strategy_name": bt_result["strategy_name"],
                "timeframe": tf,
                "params": val_params,
                "risk_config": bt_result["risk_config"],
                "parent_memory_ids": parent_mem_ids,
                "qualification_status": qst,
                "train_trades": tm["trade_count"],
                "val_trades": vm["trade_count"],
                "val_net_usd": vm["net_profit_usd"],
                "val_1_5x_net_usd": cs["1_5x_net_usd"],
                "val_2_0x_net_usd": cs["2_0x_net_usd"],
                "val_max_dd_pct": vm["max_drawdown_pct"],
                "failed_gates": bt_result["qualification"].get("failed_gates", []),
                "dataset_sha256": ds_info.get("sha256"),
                "exclusive_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
                "holdout_rows_accessed": 0,
                "ai_proposal_epistemic_label": "ai_hypothesis",
                "agent_request_ids": {r: agent_results[r]["request_id"] for r in agent_results},
            },
        )
        if allow_memory_mutation:
            ResearchMemoryStore(storage).append(mem_entry)
            memory_admission = {
                "decision": "ADMITTED",
                "memory_entry_id": mem_entry.entry_id,
                "category": cat,
                "epistemic_label": "backtest_result",
                "ai_proposal_tag": "ai_hypothesis",
                "parent_memory_ids": parent_mem_ids,
                "is_holdout_result": False,
                "isolated_namespace": storage.root != acct_storage.root,
            }
        else:
            memory_admission = {
                "decision": "DRY_RUN_ELIGIBLE_NOT_PERSISTED",
                "memory_entry_id": mem_entry.entry_id,
                "category": cat,
                "epistemic_label": "backtest_result",
                "ai_proposal_tag": "ai_hypothesis",
                "parent_memory_ids": parent_mem_ids,
                "is_holdout_result": False,
            }

        _set_stage(
            stages,
            "MEMORY_REVIEW",
            "completed",
            detail=f"{memory_admission['decision']}: {mem_entry.entry_id} ({cat}).",
        )

        # Record non-failure taxonomy tag if trading strategy itself was rejected by deterministic gates
        if qst != "VALIDATION_CANDIDATE":
            failure_classification = "research_strategy_rejection"

        cycle_passed = True
        halted_stage = None

    except HybridStageError as exc:
        failure_classification = exc.classification
        halted_stage = exc.stage_id
        halted_error = {
            "stage": exc.stage_id,
            "classification": exc.classification,
            "error_type": type(exc).__name__,
            "message": sanitize_error_text(str(exc)),
            "details": exc.details,
        }
        if not cancelled_by_operator:
            _skip_remaining_waiting_stages(stages, status="skipped", detail=f"Skipped after {exc.stage_id} ({exc.classification}).")
        else:
            _skip_remaining_waiting_stages(stages, status="cancelled", detail="Cancelled by operator.")
    except NimRequestDiagnosticsError as exc:
        if exc.transport_failure_type == "cancelled" or _is_cancelled():
            cancelled_by_operator = True
            failure_classification = "authorization_failure"
            if halted_stage:
                _set_stage(stages, halted_stage, "cancelled", detail="Cancelled cleanly by operator during stream.")
            halted_error = {
                "stage": halted_stage,
                "classification": "authorization_failure",
                "error_type": type(exc).__name__,
                "message": sanitize_error_text(str(exc)),
                "hostname": exc.hostname,
                "request_stage": exc.request_stage,
                "error_category": exc.error_category,
                "transport_failure_type": exc.transport_failure_type,
                "http_status": exc.http_status,
                "latency_ms": exc.latency_ms,
                "request_id": exc.request_id,
                "reserved_tokens": exc.reserved_tokens,
            }
            _skip_remaining_waiting_stages(stages, status="cancelled", detail="Cancelled by operator.")
        else:
            failure_classification = classify_nim_exception(exc)
            if halted_stage:
                _set_stage(stages, halted_stage, "failed", detail=sanitize_error_text(str(exc)))
            halted_error = {
                "stage": halted_stage,
                "classification": failure_classification,
                "error_type": type(exc).__name__,
                "message": sanitize_error_text(str(exc)),
                "hostname": exc.hostname,
                "request_stage": exc.request_stage,
                "error_category": exc.error_category,
                "transport_failure_type": exc.transport_failure_type,
                "http_status": exc.http_status,
                "latency_ms": exc.latency_ms,
                "provider_error": exc.provider_error,
                "request_id": exc.request_id,
                "reserved_tokens": exc.reserved_tokens,
            }
            _skip_remaining_waiting_stages(stages, status="skipped", detail=f"Skipped after {halted_stage} ({failure_classification}).")
    except Exception as exc:
        failure_classification = classify_nim_exception(exc)
        if halted_stage:
            _set_stage(stages, halted_stage, "failed", detail=sanitize_error_text(str(exc)))
        halted_error = {
            "stage": halted_stage,
            "classification": failure_classification,
            "error_type": type(exc).__name__,
            "message": sanitize_error_text(str(exc)),
        }
        _skip_remaining_waiting_stages(stages, status="skipped", detail=f"Skipped after {halted_stage} ({failure_classification}).")
    finally:
        # Stage 10: Final Reconciliation (always runs fail-closed: grant closure + ledger commit + queue close!)
        _set_stage(stages, "FINAL_RECONCILIATION", "running", detail="Closing grant, reconciling budget ledger & writing final report.")
        if grant_obj is not None:
            try:
                grant_store.revoke_grant(
                    grant_obj.grant_id,
                    reason=(
                        "hybrid_five_agent_completed"
                        if cycle_passed
                        else ("hybrid_cancelled_by_operator" if cancelled_by_operator else f"hybrid_halted:{halted_stage}")
                    ),
                    terminal_status="consumed_completed" if cycle_passed else "revoked",
                )
            except Exception:
                pass
        if reservation is not None:
            # Cancelled-before-failure does NOT record a provider failure streak!
            # Completed cycle (including honest strategy rejection) records succeeded=True (organically resets CB to 0!).
            should_record_streak = not cancelled_by_operator
            try:
                ledger.commit_job_outcome(
                    reservation_id=reservation.reservation_id,
                    succeeded=cycle_passed,
                    actual_requests=provider.budget.requests_dispatched if provider else 0,
                    actual_tokens=provider.budget.tokens_used if provider else 0,
                    requests_already_reconciled_per_call=True,
                    record_failure_streak=should_record_streak,
                )
            except Exception:
                pass
        if grant_obj is not None:
            def _fin_q(j: QueuedResearchJob) -> None:
                j.status = "completed" if cycle_passed else ("cancelled" if cancelled_by_operator else "failed")
                j.finished_at_utc = datetime.now(timezone.utc).isoformat()
                j.result_persisted = True
                if not cycle_passed and halted_error:
                    j.error_message = sanitize_error_text(f"{halted_stage}:{halted_error.get('message')}")
            try:
                worker.mutate_job_atomic(jid, _fin_q)
            except Exception:
                pass

    total_wall_s = round(time.perf_counter() - started_wall, 2)
    completed_iso = datetime.now(timezone.utc).isoformat()
    post_ledger = ledger._read_doc_unlocked()
    post_today = ledger._day_accounting(post_ledger, today_utc)
    post_grant = grant_store.get_grant(grant_obj.grant_id) if grant_obj is not None else None
    qwen_sha_after = hashlib.sha256(qwen_marker_path.read_bytes()).hexdigest() if qwen_marker_path.is_file() else None
    model_diag_sha_after = hashlib.sha256(model_diag_path.read_bytes()).hexdigest() if model_diag_path.is_file() else None

    # Verify all 15 Section 15 Pass Criteria objectively!
    all_five_roles = ("market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator")
    pass_criteria_15: dict[str, bool] = {
        "01_offline_contract_and_headroom_gates": all(
            bool((prompt_headroom_live.get(r) or {}).get("overall_ok")) for r in all_five_roles
        ),
        "02_all_five_roles_completed": all(r in agent_results and agent_results[r].get("http_status") == 200 for r in all_five_roles),
        "03_every_response_passed_contract": all(bool((agent_results.get(r) or {}).get("passed")) for r in all_five_roles),
        "04_every_evidence_guard_passed": all(bool((agent_results.get(r) or {}).get("evidence_guard_passed")) for r in all_five_roles),
        "05_inter_agent_messages_traceable": len(inter_agent_messages) == 5,
        "06_no_invalid_upstream_consumed": all(bool((agent_results.get(r) or {}).get("passed")) for r in agent_results),
        "07_proposal_passed_deterministic_firewall": bool((proposal_firewall_result or {}).get("accepted")),
        "08_genuine_historical_backtesting_completed": bt_result is not None and int(bt_result["dataset"]["holdout_rows_accessed"]) == 0,
        "09_reviewer_interpreted_deterministic_results": bool((agent_results.get("backtest_reviewer") or {}).get("passed")),
        "10_coordinator_produced_synthesis": bool((agent_results.get("research_coordinator") or {}).get("passed")),
        "11_memory_governance_followed": memory_admission is not None and memory_admission.get("is_holdout_result") is False,
        "12_tokens_authoritatively_reconciled": (
            provider is not None
            and provider.budget.requests_dispatched == 5
            and provider.budget.retry_attempts == 0
            and all(not bool((agent_results.get(r) or {}).get("tokens_estimated")) for r in all_five_roles)
        ),
        "13_grant_closed_correctly": post_grant is not None and post_grant.status == "consumed_completed" and grant_store.snapshot().get("active_grant") is None,
        "14_protected_data_integrity_intact": (
            (qwen_sha_before == qwen_sha_after)
            and (model_diag_sha_before == model_diag_sha_after)
            and (bt_result is None or int(bt_result["dataset"]["holdout_rows_accessed"]) == 0)
        ),
        "15_zero_broker_execution": True,
    }
    all_15_passed = bool(cycle_passed and all(pass_criteria_15.values()))

    # Persist model-isolated Phase C workflow marker ONLY on genuine live 15/15 PASS!
    if all_15_passed and (not is_mock) and write_workflow_marker and bt_result is not None:
        wf_rel = workflow_verification_marker_rel(model)
        wf_marker = build_model_workflow_marker(
            model=model,
            authorization_id=authorization_id,
            session_id=sid,
            job_id=jid,
            grant_id=grant_obj.grant_id,
            prompt_contract_version=active_prompt_version,
            contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config=expected_reasoning_config_for_model(model) or {},
            agent_request_ids={r: str(agent_results[r]["request_id"]) for r in all_five_roles},
            total_tokens=int(provider.budget.tokens_used) if provider else 0,
            total_wall_seconds=total_wall_s,
            strategy_name=str(bt_result["strategy_name"]),
            timeframe=str(bt_result["timeframe"]),
            qualification_status=str(bt_result["qualification"]["status"]),
            memory_entry_id=(memory_admission or {}).get("memory_entry_id"),
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            structured_output_mode=active_response_mode,
            compact_contract_version=COMPACT_SEMANTIC_CONTRACT_VERSION if use_compact_json_object else None,
        )
        acct_storage.atomic_write_json(wf_rel, wf_marker, overwrite=True)
        workflow_marker_written = wf_rel.as_posix()

    _set_stage(
        stages,
        "FINAL_RECONCILIATION",
        "completed" if cycle_passed else ("cancelled" if cancelled_by_operator else "failed"),
        detail=(
            f"Grant closed ({post_grant.status if post_grant else 'none'}); "
            f"reconciled {provider.budget.tokens_used if provider else 0:,} tokens."
        ),
    )

    bt_clean = None
    if bt_result is not None:
        bt_clean = json.loads(json.dumps(bt_result, default=str))
        if isinstance(bt_clean.get("statistical_validation"), dict):
            bt_clean["statistical_validation"]["validation_trade_returns_count"] = len(
                bt_clean["statistical_validation"].pop("validation_trade_returns", [])
            )

    token_totals = {
        "requests_dispatched": int(provider.budget.requests_dispatched) if provider else 0,
        "prompt_tokens": int(provider.budget.prompt_tokens_used) if provider else 0,
        "completion_tokens": int(provider.budget.completion_tokens_used) if provider else 0,
        "total_tokens": int(provider.budget.tokens_used) if provider else 0,
        "retry_attempts": int(provider.budget.retry_attempts) if provider else 0,
        "fallback_count": int(provider.budget.fallback_count) if provider else 0,
    }
    unresolved_list = list(post_ledger.get("unresolved_requests") or [])
    budget_reconciliation = {
        "date_utc": today_utc,
        "confirmed_requests_before": pre_confirmed_reqs,
        "confirmed_requests_after": int(post_today.get("confirmed_requests") or 0),
        "confirmed_tokens_before": pre_confirmed_toks,
        "confirmed_tokens_after": int(post_today.get("confirmed_tokens") or 0),
        "available_requests_after": int(post_today.get("available_requests") or 0),
        "available_tokens_after": int(post_today.get("available_tokens") or 0),
        "active_reservations_after": len(post_ledger.get("active_reservations") or []),
        "in_flight_requests_after": len(post_ledger.get("in_flight_requests") or []),
        "consecutive_failures_before": pre_consec,
        "consecutive_failures_after": int(post_ledger.get("consecutive_failures") or 0),
        "circuit_breaker_tripped_after": int(post_ledger.get("consecutive_failures") or 0)
        >= int((post_ledger.get("policy") or {}).get("max_consecutive_failures") or 3),
        "unresolved_audit": {
            "total_unresolved_requests_now": len(unresolved_list),
            "total_unresolved_tokens_now": sum(int(u.get("reserved_tokens") or 0) for u in unresolved_list),
        },
        "budget_violations": len(post_ledger.get("budget_violations") or []),
    }
    grant_closure = {
        "grant_id": grant_obj.grant_id if grant_obj is not None else existing_grant_id,
        "terminal_status": post_grant.status if post_grant else None,
        "reason": post_grant.revocation_reason if post_grant else None,
        "consumed_requests": post_grant.effective_consumed_inference_requests if post_grant else 0,
        "consumed_tokens": post_grant.consumed_tokens if post_grant else 0,
        "active_grants_after": 0 if grant_store.snapshot().get("active_grant") is None else 1,
    }
    markers_preservation = {
        "qwen_marker_byte_identical": qwen_sha_before == qwen_sha_after,
        "qwen_marker_sha256": qwen_sha_after,
        "model_diagnostic_marker_byte_identical": model_diag_sha_before == model_diag_sha_after,
        "model_diagnostic_marker_sha256": model_diag_sha_after,
        "workflow_marker_written": workflow_marker_written,
    }

    terminal_state = "COMPLETED" if cycle_passed else ("CANCELLED" if cancelled_by_operator else "FAILED")
    verdict_str = "PASSED" if all_15_passed else ("CANCELLED" if cancelled_by_operator else "FAILED")

    report, report_md = build_hybrid_session_report(
        session_id=sid,
        job_id=jid,
        authorization_id=authorization_id,
        grant_id=str(grant_closure["grant_id"] or ""),
        objective=clean_obj,
        provider_label="nvidia_nim" if not is_mock else "mock_sse_streaming",
        model=model,
        is_mock=is_mock,
        started_at_utc=started_iso,
        completed_at_utc=completed_iso,
        total_wall_seconds=total_wall_s,
        verdict=verdict_str,
        terminal_state=terminal_state,
        failure_classification=failure_classification,
        halted_stage=halted_stage,
        halted_error=halted_error,
        bundle=bundle,
        stages=stages,
        agent_results=agent_results,
        agent_summaries=agent_summaries,
        inter_agent_messages=inter_agent_messages,
        proposal_firewall=proposal_firewall_result,
        duplicate_check=duplicate_check_result,
        frozen_manifest=frozen_manifest,
        bt_clean=bt_clean,
        dsr_result=dsr_result,
        memory_admission=memory_admission,
        n_trials_before=n_trials_before,
        n_trials_after=n_trials_after,
        token_totals=token_totals,
        budget_reconciliation=budget_reconciliation,
        grant_closure=grant_closure,
        pacing_records=pacing_records,
        prompt_headroom_observed=prompt_headroom_live,
        markers_preservation=markers_preservation,
        pass_criteria_15=pass_criteria_15,
        response_generation_mode=active_response_mode,
        compact_contract_version=COMPACT_SEMANTIC_CONTRACT_VERSION if use_compact_json_object else None,
    )

    rep_json_rel = sess_store.report_json_rel(sid)
    rep_md_rel = sess_store.report_md_rel(sid)
    sess_storage.atomic_write_json(rep_json_rel, report, overwrite=True)
    sess_storage.atomic_write_bytes(rep_md_rel, report_md.encode("utf-8"), overwrite=True)

    _persist_live_session(
        state_val=terminal_state,
        current_stage=terminal_state,
        latest_activity=report["outcome_summary"],
        ended_at_utc=completed_iso,
        report_available=True,
        report_path=rep_json_rel.as_posix(),
        report_md_path=rep_md_rel.as_posix(),
        outcome_summary=report["outcome_summary"],
        failure_reason=(halted_error or {}).get("message") if not cycle_passed else None,
    )

    # Append sanitized live audit entry to production audit log when executing live
    if not is_mock:
        audit_path = acct_storage.resolve_safe_path(Path("logs/nvidia_activation_audit.jsonl"))
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "event_type": "hybrid_five_agent_session_completed",
                        "authorization_id": authorization_id,
                        "job_id": jid,
                        "session_id": sid,
                        "grant_id": grant_closure["grant_id"],
                        "model": model,
                        "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
                        "verdict": verdict_str,
                        "terminal_state": terminal_state,
                        "failure_classification": failure_classification,
                        "halted_stage": halted_stage,
                        "requests_dispatched": token_totals["requests_dispatched"],
                        "total_tokens": token_totals["total_tokens"],
                        "total_wall_seconds": total_wall_s,
                        "n_trials_after": n_trials_after,
                        "memory_entry_id": (memory_admission or {}).get("memory_entry_id"),
                        "workflow_marker_written": workflow_marker_written,
                        "all_15_pass_criteria_met": all_15_passed,
                        "occurred_at_utc": completed_iso,
                    },
                    sort_keys=True,
                )
                + "\n"
            )

    return report
