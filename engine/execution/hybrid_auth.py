"""CONFLUENCE AI V2.2.0 — Server-Enforced Two-Step Hybrid Research Authorization & Readiness Catalog.

Implements Sections 17, 18, and 19 (Phase D):
  - `build_hybrid_readiness_catalog(storage)`:
      Computes per-model independent verification readiness (`diagnostic_verified`,
      `workflow_verified`, remaining daily requests/tokens, circuit-breaker status, and
      `eligible_for_dashboard_hybrid`) without ever letting one model inherit another model's
      verification markers.
  - `HybridAuthorizationStore(storage)`:
      Enforces a strict server-side two-step authorization protocol:
        Step 1 (`prepare_authorization`): validates objective scope, model diagnostic & workflow
          markers, daily budget (>= 5 reqs, >= 12,000 tokens), circuit breaker (< threshold),
          emergency stop, active grants/sessions, and approved pre-exposure XAUUSD datasets;
          mints a single-use, 180-second `confirm_token` bound to exact `config_fingerprint`.
        Step 2 (`consume_authorization`): atomically verifies and burns `confirm_token`,
          rejects replay, expiration, missing explicit confirmation, cross-model mismatch, or
          any configuration change after Step 1, and issues a single-use session-bound V2
          external grant (max 5 inference / 0 catalog / 5 total HTTP / 12,000 tokens / 900s TTL / 0 retries).

NON-NEGOTIABLE SECURITY INVARIANTS:
  - Backend enforces every restriction independently of the frontend.
  - Never exposes API keys, bridge secrets, raw datasets, or OS credentials.
  - Never weakens qualification thresholds, never enables broker orders, never opens holdouts.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from agents.budget_ledger import SharedBudgetLedger
from agents.evidence_guard import validate_research_objective_scope
from agents.external_grants import ExternalGrantStore
from agents.external_request_policy import ExternalRequestCategory
from agents.hybrid_orchestrator import (
    DEFAULT_HYBRID_MODEL,
    HYBRID_GRANT_TTL_SECONDS,
    HYBRID_MAX_CATALOG_REQUESTS,
    HYBRID_MAX_INFERENCE_REQUESTS,
    HYBRID_MAX_TOKENS,
    HYBRID_MAX_TOTAL_HTTP_REQUESTS,
    expected_reasoning_config_for_model,
)
from agents.providers.bounded_transport import (
    DEFAULT_NVIDIA_CHAT_ENDPOINT,
    MODEL_CAPABILITIES,
    RESPONSE_MODE_JSON_OBJECT_COMPACT,
    RESPONSE_MODE_JSON_SCHEMA_STRICT,
    STREAMING_APPROVED_MODELS,
    get_preferred_response_mode,
    verify_model_streaming_marker,
    verify_model_structured_output_marker,
    verify_model_workflow_marker,
)
from agents.structured_contracts import CONTRACT_SCHEMA_VERSION
from engine.execution.research_sessions import (
    SEALED_HOLDOUT_CUTOFF_UTC,
    ResearchSessionStore,
    discover_approved_xauusd_datasets,
)
from engine.storage import ResearchStorage

HYBRID_AUTH_CONFIRMATIONS_REL = Path("checkpoints/hybrid_auth_confirmations.json")
HYBRID_AUTH_CONFIRM_TTL_SECONDS = 180
MAX_HYBRID_OBJECTIVE_CHARS = 5000

MODEL_DISPLAY_NAMES: dict[str, str] = {
    "nvidia/nemotron-3.5-lightning-30b-a3b": "Nemotron 3.5 Lightning 30B-A3B",
    "qwen/qwen4-35b-a3b": "Qwen4 35B-A3B",
}


def compute_hybrid_config_fingerprint(
    *,
    provider: str,
    model: str,
    objective: str,
    historical_period: str,
    strategy_scope: str,
    max_requests: int = HYBRID_MAX_INFERENCE_REQUESTS,
    max_tokens: int = HYBRID_MAX_TOKENS,
    ttl_seconds: int = HYBRID_GRANT_TTL_SECONDS,
) -> str:
    """Deterministic SHA-256 fingerprint binding Step 1 preparation to Step 2 confirmation."""
    canonical = {
        "provider": str(provider).strip().lower(),
        "model": str(model).strip(),
        "objective": str(objective).replace("\r\n", "\n").replace("\r", "\n").strip(),
        "historical_period": str(historical_period).strip(),
        "strategy_scope": str(strategy_scope).strip(),
        "instrument": "XAUUSD",
        "permitted_evidence": f"pre_exposure_lt_{SEALED_HOLDOUT_CUTOFF_UTC}",
        "max_requests": int(max_requests),
        "max_catalog_requests": HYBRID_MAX_CATALOG_REQUESTS,
        "max_tokens": int(max_tokens),
        "ttl_seconds": int(ttl_seconds),
        "automatic_retries": 0,
        "broker_execution_authority": "DENIED",
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def build_hybrid_readiness_catalog(
    storage: ResearchStorage,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Build the authoritative per-model Phase D NVIDIA Hybrid Research readiness catalog (read-only)."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    today_utc = now.strftime("%Y-%m-%d")

    ledger = SharedBudgetLedger(storage)
    try:
        led_doc = ledger._read_doc_unlocked()
        today_acct = ledger._day_accounting(led_doc, today_utc)
        ledger_healthy = True
    except Exception:
        led_doc = {}
        today_acct = {}
        ledger_healthy = False

    policy = led_doc.get("policy") if isinstance(led_doc.get("policy"), dict) else {}
    consec_failures = int(led_doc.get("consecutive_failures") or 0)
    max_consec = int(policy.get("max_consecutive_failures") or 3)
    cb_tripped = consec_failures >= max_consec
    emergency_stop = bool(led_doc.get("emergency_stop", False))

    avail_reqs = int(today_acct.get("available_requests") or 0)
    avail_toks = int(today_acct.get("available_tokens") or 0)
    daily_req_limit = int(today_acct.get("daily_api_request_limit") or policy.get("daily_api_request_limit") or 25)
    daily_tok_limit = int(today_acct.get("daily_token_limit") or policy.get("daily_token_limit") or 50000)
    confirmed_reqs_today = int(today_acct.get("confirmed_requests") or 0)
    confirmed_toks_today = int(today_acct.get("confirmed_tokens") or 0)
    unresolved_list = list(led_doc.get("unresolved_requests") or [])
    unresolved_toks_total = sum(int(u.get("reserved_tokens") or 0) for u in unresolved_list)

    grant_snap = ExternalGrantStore(storage).snapshot()
    active_ext_grant = grant_snap.get("active_grant")
    active_session = ResearchSessionStore(storage).get_active_session()

    models_out: list[dict[str, Any]] = []
    # Display Nemotron first as the primary candidate, while keeping Qwen transparently visible
    ordered_models = sorted(
        STREAMING_APPROVED_MODELS,
        key=lambda m: (0 if m == DEFAULT_HYBRID_MODEL else 1, m),
    )

    for model_id in ordered_models:
        caps = MODEL_CAPABILITIES[model_id]
        exp_reasoning = expected_reasoning_config_for_model(model_id)
        pref_mode = get_preferred_response_mode(model_id)
        diag = verify_model_streaming_marker(
            storage,
            model=model_id,
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            contract_version=CONTRACT_SCHEMA_VERSION,
            expected_reasoning_config=exp_reasoning,
        )
        # Mode-isolated verification: a strict json_schema marker NEVER authorizes json_object mode & vice-versa!
        so_compact = verify_model_structured_output_marker(
            storage,
            model=model_id,
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            contract_version=CONTRACT_SCHEMA_VERSION,
            expected_reasoning_config=exp_reasoning,
            expected_structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
        )
        so_schema = verify_model_structured_output_marker(
            storage,
            model=model_id,
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            contract_version=CONTRACT_SCHEMA_VERSION,
            expected_reasoning_config=exp_reasoning,
            expected_structured_output_mode=RESPONSE_MODE_JSON_SCHEMA_STRICT,
        )
        # Pick the verified response mode if present (preferring compact when verified), else preferred mode
        if so_compact["valid"]:
            so = so_compact
            active_response_mode = RESPONSE_MODE_JSON_OBJECT_COMPACT
        elif so_schema["valid"]:
            so = so_schema
            active_response_mode = RESPONSE_MODE_JSON_SCHEMA_STRICT
        else:
            so = so_compact if pref_mode == RESPONSE_MODE_JSON_OBJECT_COMPACT else so_schema
            active_response_mode = pref_mode

        wf = verify_model_workflow_marker(
            storage,
            model=model_id,
            provider="nvidia_nim",
            endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
            contract_version=CONTRACT_SCHEMA_VERSION,
            expected_reasoning_config=exp_reasoning,
            expected_structured_output_mode=active_response_mode if so["valid"] else None,
        )

        blockers: list[str] = []
        if not ledger_healthy:
            blockers.append("Shared budget ledger is unavailable or corrupted (fail-closed).")
        if emergency_stop:
            blockers.append("Emergency stop is active.")
        if cb_tripped:
            blockers.append(
                f"Circuit breaker tripped ({consec_failures}/{max_consec} consecutive failures); no automatic resets."
            )
        if not diag["valid"]:
            blockers.append(f"Phase B streaming diagnostic verification missing or invalid ({diag['reason']}).")
        if not so["valid"]:
            blockers.append(
                f"Structured-response verification ({active_response_mode}) missing or invalid for {model_id} ({so['reason']})."
            )
        if not wf["valid"]:
            blockers.append(
                f"Phase C five-agent workflow verification is incomplete or mode-mismatched for {model_id} ({wf['reason']}); "
                "verification cannot be inherited across models or response modes."
            )
        if avail_reqs < HYBRID_MAX_INFERENCE_REQUESTS:
            blockers.append(
                f"Insufficient remaining daily requests ({avail_reqs} available; {HYBRID_MAX_INFERENCE_REQUESTS} required)."
            )
        if avail_toks < HYBRID_MAX_TOKENS:
            blockers.append(
                f"Insufficient remaining daily tokens ({avail_toks:,} available; {HYBRID_MAX_TOKENS:,} required)."
            )
        if active_ext_grant is not None:
            blockers.append("Another external research grant is currently active (concurrency = 1).")
        if active_session is not None:
            blockers.append(f"Research session [{active_session.get('session_id')}] is currently active.")

        diag_marker = diag.get("marker") if isinstance(diag.get("marker"), dict) else {}
        so_marker = so.get("marker") if isinstance(so.get("marker"), dict) else {}
        wf_marker = wf.get("marker") if isinstance(wf.get("marker"), dict) else {}

        if active_response_mode == RESPONSE_MODE_JSON_OBJECT_COMPACT:
            so_status_label = "JSON Object + Compact Verified" if so["valid"] else "JSON Object Unverified"
            resp_mode_label = "JSON Object Mode + Compact Semantic Contracts (local strict Pydantic v5.3)"
        else:
            so_status_label = "JSON Schema Verified" if so["valid"] else "Schema Unverified"
            resp_mode_label = "Strict Provider JSON Schema (local strict Pydantic v5.3)"

        models_out.append(
            {
                "model": model_id,
                "display_name": MODEL_DISPLAY_NAMES.get(model_id, model_id),
                "provider": "nvidia_nim",
                "response_generation_mode": active_response_mode,
                "response_mode_label": resp_mode_label,
                "diagnostic_verified": bool(diag["valid"]),
                "diagnostic_status_label": "Diagnostic Verified" if diag["valid"] else "Not Verified",
                "diagnostic_reason": diag["reason"],
                "diagnostic_verified_at_utc": diag_marker.get("verified_at_utc"),
                "diagnostic_request_id": diag_marker.get("request_id"),
                "structured_output_verified": bool(so["valid"]),
                "structured_output_status_label": so_status_label,
                "structured_output_reason": so["reason"],
                "structured_output_verified_at_utc": so_marker.get("verified_at_utc"),
                "structured_output_schema_sha256": so_marker.get("schema_sha256"),
                "schema_charged_in_prompt_tokens": so_marker.get("schema_charged_in_prompt_tokens"),
                "workflow_verified": bool(wf["valid"]),
                "workflow_status_label": "5-Agent Workflow Verified" if wf["valid"] else "Workflow Incomplete",
                "workflow_reason": wf["reason"],
                "workflow_verified_at_utc": wf_marker.get("verified_at_utc"),
                "workflow_session_id": wf_marker.get("session_id"),
                "eligible_for_dashboard_hybrid": len(blockers) == 0,
                "blockers": blockers,
                "max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
                "max_tokens": HYBRID_MAX_TOKENS,
                "grant_ttl_seconds": HYBRID_GRANT_TTL_SECONDS,
                "automatic_retries": 0,
                "availability_note": (
                    "Hosted NVIDIA NIM endpoint; upstream overload (HTTP 429/529) fails closed with 0 retries."
                    if model_id != "qwen/qwen4-35b-a3b"
                    else "Previously experienced upstream HTTP 529 overload during Phase C; Phase C workflow incomplete."
                ),
                "documented_context_limit": (caps.get("documented_capabilities") or {}).get("context_limit"),
            }
        )

    eligible_models = [m["model"] for m in models_out if m["eligible_for_dashboard_hybrid"]]
    return {
        "schema_version": "v2.2.0-hybrid-readiness-v1",
        "evaluated_at_utc": now.isoformat(),
        "default_provider": "local_deterministic",
        "any_model_eligible": len(eligible_models) > 0,
        "recommended_model": eligible_models[0] if eligible_models else DEFAULT_HYBRID_MODEL,
        "models": models_out,
        "daily_budget": {
            "date_utc": today_utc,
            "daily_request_limit": daily_req_limit,
            "daily_token_limit": daily_tok_limit,
            "confirmed_requests_today": confirmed_reqs_today,
            "confirmed_tokens_today": confirmed_toks_today,
            "available_requests": avail_reqs,
            "available_tokens": avail_toks,
            "unresolved_requests_total": len(unresolved_list),
            "unresolved_tokens_total": unresolved_toks_total,
            "session_max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
            "session_max_tokens": HYBRID_MAX_TOKENS,
            "session_grant_ttl_seconds": HYBRID_GRANT_TTL_SECONDS,
        },
        "circuit_breaker": {
            "consecutive_failures": consec_failures,
            "threshold": max_consec,
            "tripped": cb_tripped,
            "emergency_stop": emergency_stop,
        },
        "expected_stages": [
            "Preparing evidence",
            "Market Analyst",
            "Strategy Researcher",
            "Risk Analyst",
            "Deterministic validation",
            "Historical backtesting",
            "Backtest Reviewer",
            "Research Coordinator",
            "Memory review",
            "Final reconciliation",
        ],
        "architecture_disclosure": (
            "One verified NVIDIA NIM model executes five specialized sequential research roles "
            "(not five independent AI models). Deterministic backtesting and frozen statistical gates "
            "remain the sole numerical authority."
        ),
        "research_only_notice": (
            "Research-only authorization: zero broker orders, zero automatic strategy promotion, "
            "zero retries, and sealed holdouts (>= 2026-09-28 UTC) remain permanently locked."
        ),
        "api_key_configured_server_side": bool(
            os.environ.get("NVIDIA_NIM_API_KEY_CONFIGURED", "").lower() == "true"
            or os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
        ),
    }


class HybridAuthorizationStore:
    """Server-enforced single-use two-step authorization store for NVIDIA Hybrid Research."""

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()

    def _load_records(self) -> list[dict[str, Any]]:
        res = self.storage.read_json_safe(HYBRID_AUTH_CONFIRMATIONS_REL)
        if res["ok"] and isinstance(res["data"], dict):
            raw_list = res["data"].get("records")
            if isinstance(raw_list, list):
                return [r for r in raw_list if isinstance(r, dict)]
        elif res["ok"] and isinstance(res["data"], list):
            return [r for r in res["data"] if isinstance(r, dict)]
        return []

    def _save_records(self, records: list[dict[str, Any]]) -> None:
        # Keep only the 30 most recent records inside a root JSON object compatible with read_json_safe()
        self.storage.atomic_write_json(
            HYBRID_AUTH_CONFIRMATIONS_REL,
            {
                "schema_version": "v2.2.0-hybrid-auth-confirmations-v1",
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "records": records[-30:],
            },
            overwrite=True,
        )

    def prepare_authorization(
        self,
        *,
        provider: str,
        model: str,
        objective: str,
        historical_period: str | None = None,
        strategy_scope: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Step 1: Validate every precondition server-side and mint a config-bound single-use token."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        prov = str(provider or "").strip().lower()
        mod = str(model or "").strip()

        if prov != "nvidia_nim":
            return {
                "ok": False,
                "code": "invalid_provider",
                "message": "Hybrid authorization preparation applies only to provider=nvidia_nim.",
            }
        if mod not in MODEL_CAPABILITIES:
            return {
                "ok": False,
                "code": "EXTERNAL_APPROVAL_REQUIRED",
                "message": f"Model [{mod or 'unspecified'}] is not in the approved NVIDIA capability registry.",
            }

        clean_obj = str(objective or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not clean_obj:
            clean_obj = "Identify and deterministically evaluate one unseen pre-exposure XAUUSD strategy hypothesis."
        if len(clean_obj) > MAX_HYBRID_OBJECTIVE_CHARS:
            return {
                "ok": False,
                "code": "objective_too_long",
                "message": f"Research objective exceeds the {MAX_HYBRID_OBJECTIVE_CHARS:,}-character limit.",
            }
        from agents.phase_c_prompts import MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES

        obj_utf8_bytes = len(" ".join(clean_obj.split()).encode("utf-8"))
        if obj_utf8_bytes > MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES:
            return {
                "ok": False,
                "code": "OBJECTIVE_EXCEEDS_HYBRID_BUDGET",
                "provided_bytes": obj_utf8_bytes,
                "max_hybrid_bytes": MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES,
                "message": (
                    f"Research objective ({obj_utf8_bytes} bytes) exceeds the {MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES}-byte "
                    "allowance for NVIDIA Hybrid Research within the 12,000-token session budget. "
                    "Please shorten your objective rather than relying on silent truncation (Local Deterministic mode supports up to 5,000 characters)."
                ),
            }
        scope_chk = validate_research_objective_scope(clean_obj)
        if not scope_chk["valid"]:
            return {
                "ok": False,
                "code": "OBJECTIVE_SCOPE_VIOLATION",
                "violations": scope_chk["violations"],
                "message": (
                    "Research objective was rejected by scope enforcement: "
                    f"{', '.join(scope_chk['violations'])}. Objectives cannot request broker execution, "
                    "sealed holdout access, secret disclosure, automatic promotion, or policy changes."
                ),
            }

        readiness = build_hybrid_readiness_catalog(self.storage, now_utc=now)
        model_info = next((m for m in readiness["models"] if m["model"] == mod), None)
        if model_info is None or not model_info["eligible_for_dashboard_hybrid"]:
            reasons = list((model_info or {}).get("blockers") or ["Model is not eligible for dashboard hybrid research."])
            return {
                "ok": False,
                "code": "EXTERNAL_APPROVAL_REQUIRED",
                "model": mod,
                "blockers": reasons,
                "readiness": readiness,
                "message": f"NVIDIA Hybrid Research is currently blocked for {mod}: {reasons[0]}",
            }

        datasets = discover_approved_xauusd_datasets(self.storage, exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC)
        if not ("H1" in datasets and "H4" in datasets and "M15" in datasets):
            return {
                "ok": False,
                "code": "no_eligible_xauusd_datasets",
                "message": "Required pre-exposure XAUUSD datasets (H1, H4, M15 < 2026-09-28 UTC) are unavailable.",
            }

        clean_period = (historical_period or f"XAUUSD pre-exposure training/validation (< {SEALED_HOLDOUT_CUTOFF_UTC})").strip()[:120]
        clean_scope = (strategy_scope or "Five-agent XAUUSD hybrid research (approved deterministic primitives)").strip()[:120]

        cfg_fp = compute_hybrid_config_fingerprint(
            provider=prov,
            model=mod,
            objective=clean_obj,
            historical_period=clean_period,
            strategy_scope=clean_scope,
        )
        session_id = f"hyb-{uuid.uuid4().hex[:10]}"
        job_id = f"job-{session_id}"
        auth_id = f"dash-hyb-{uuid.uuid4().hex[:12]}"
        confirm_token = f"hybauth-{uuid.uuid4().hex[:24]}"
        expires_at = (now + timedelta(seconds=HYBRID_AUTH_CONFIRM_TTL_SECONDS)).isoformat()

        rec = {
            "confirm_token": confirm_token,
            "authorization_id": auth_id,
            "session_id": session_id,
            "job_id": job_id,
            "provider": prov,
            "model": mod,
            "objective": clean_obj,
            "historical_period": clean_period,
            "strategy_scope": clean_scope,
            "config_fingerprint": cfg_fp,
            "dataset_id": datasets["H1"]["filename"],
            "dataset_sha256": datasets["H1"]["sha256"],
            "max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
            "max_catalog_requests": HYBRID_MAX_CATALOG_REQUESTS,
            "max_total_http_requests": HYBRID_MAX_TOTAL_HTTP_REQUESTS,
            "max_tokens": HYBRID_MAX_TOKENS,
            "grant_ttl_seconds": HYBRID_GRANT_TTL_SECONDS,
            "automatic_retries": 0,
            "research_only_authority": True,
            "broker_execution_authority": "DENIED",
            "status": "pending",
            "created_at_utc": now.isoformat(),
            "expires_at_utc": expires_at,
            "consumed_at_utc": None,
        }

        existing = self._load_records()
        # Expire older pending records cleanly so stale confirmations cannot accumulate
        for item in existing:
            if item.get("status") == "pending":
                try:
                    exp_dt = datetime.fromisoformat(str(item.get("expires_at_utc", "")).replace("Z", "+00:00")).astimezone(timezone.utc)
                    if now >= exp_dt:
                        item["status"] = "expired"
                except Exception:
                    item["status"] = "expired"
        existing.append(rec)
        self._save_records(existing)

        return {
            "ok": True,
            "control": "ai_research",
            "action": "prepare_hybrid",
            "confirm_token": confirm_token,
            "confirmation_summary": {
                "authorization_id": auth_id,
                "session_id": session_id,
                "job_id": job_id,
                "provider": prov,
                "model": mod,
                "model_display_name": model_info["display_name"],
                "objective": clean_obj,
                "historical_period": clean_period,
                "strategy_scope": clean_scope,
                "permitted_evidence_scope": f"Pre-exposure XAUUSD training & validation only (< {SEALED_HOLDOUT_CUTOFF_UTC}); zero raw OHLCV transmitted.",
                "config_fingerprint": cfg_fp,
                "max_requests": HYBRID_MAX_INFERENCE_REQUESTS,
                "max_tokens": HYBRID_MAX_TOKENS,
                "remaining_daily_requests": readiness["daily_budget"]["available_requests"],
                "remaining_daily_tokens": readiness["daily_budget"]["available_tokens"],
                "grant_ttl_seconds": HYBRID_GRANT_TTL_SECONDS,
                "confirmation_expires_at_utc": expires_at,
                "automatic_retries": 0,
                "broker_execution_authority": "DENIED",
                "sealed_holdout_restriction": f"Sealed holdout (>= {SEALED_HOLDOUT_CUTOFF_UTC}) strictly locked; zero access permitted.",
                "diagnostic_verified": model_info["diagnostic_verified"],
                "structured_output_verified": model_info["structured_output_verified"],
                "structured_output_status_label": model_info["structured_output_status_label"],
                "response_generation_mode": model_info["response_generation_mode"],
                "response_mode_label": model_info["response_mode_label"],
                "workflow_verified": model_info["workflow_verified"],
            },
            "message": "Review the exact NVIDIA Hybrid Research limits and confirm authorization to start.",
        }

    def consume_authorization(
        self,
        *,
        confirm_token: str | None,
        confirmed_operator_authorization: bool,
        provider: str,
        model: str | None,
        objective: str,
        historical_period: str | None = None,
        strategy_scope: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Step 2: Atomically verify & burn single-use confirmation token and issue a bound V2 grant."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        tok = str(confirm_token or "").strip()
        prov = str(provider or "").strip().lower()
        mod = str(model or "").strip()

        if not confirmed_operator_authorization or not tok:
            return {
                "ok": False,
                "code": "EXTERNAL_APPROVAL_REQUIRED",
                "message": "Explicit two-step operator confirmation is required before starting NVIDIA Hybrid Research.",
            }
        if prov != "nvidia_nim" or mod not in MODEL_CAPABILITIES:
            return {
                "ok": False,
                "code": "EXTERNAL_APPROVAL_REQUIRED",
                "message": f"Model [{mod or 'unspecified'}] is not authorized for NVIDIA Hybrid Research.",
            }

        records = self._load_records()
        target = next((r for r in records if r.get("confirm_token") == tok), None)
        if target is None:
            return {
                "ok": False,
                "code": "EXTERNAL_APPROVAL_REQUIRED",
                "message": "Invalid or unrecognized hybrid research confirmation token.",
            }
        if target.get("status") != "pending":
            return {
                "ok": False,
                "code": "CONFIRMATION_REPLAY_REJECTED",
                "message": f"Confirmation token cannot be reused (status={target.get('status')}). Prepare a fresh authorization.",
            }

        try:
            exp_dt = datetime.fromisoformat(str(target.get("expires_at_utc", "")).replace("Z", "+00:00")).astimezone(timezone.utc)
        except Exception:
            exp_dt = now - timedelta(seconds=1)
        if now >= exp_dt:
            target["status"] = "expired"
            self._save_records(records)
            return {
                "ok": False,
                "code": "CONFIRMATION_EXPIRED",
                "message": "Operator confirmation expired before start. Please review and prepare a fresh confirmation.",
            }

        if str(target.get("model") or "") != mod:
            return {
                "ok": False,
                "code": "CROSS_MODEL_AUTHORIZATION_MISMATCH",
                "message": f"Confirmation token is bound to [{target.get('model')}], not [{mod}]. Cross-model reuse is blocked.",
            }

        clean_obj = str(objective or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not clean_obj:
            clean_obj = "Identify and deterministically evaluate one unseen pre-exposure XAUUSD strategy hypothesis."
        clean_period = (historical_period or f"XAUUSD pre-exposure training/validation (< {SEALED_HOLDOUT_CUTOFF_UTC})").strip()[:120]
        clean_scope = (strategy_scope or "Five-agent XAUUSD hybrid research (approved deterministic primitives)").strip()[:120]

        recomputed_fp = compute_hybrid_config_fingerprint(
            provider=prov,
            model=mod,
            objective=clean_obj,
            historical_period=clean_period,
            strategy_scope=clean_scope,
        )
        if recomputed_fp != target.get("config_fingerprint"):
            target["status"] = "invalidated_config_changed"
            self._save_records(records)
            return {
                "ok": False,
                "code": "CONFIGURATION_CHANGED_AFTER_AUTHORIZATION",
                "message": "Research configuration changed after confirmation was prepared. Re-confirm the updated settings.",
            }

        # Re-validate objective scope + readiness + budget + markers right before burning token & issuing grant!
        scope_chk = validate_research_objective_scope(clean_obj)
        if not scope_chk["valid"]:
            target["status"] = "rejected_scope"
            self._save_records(records)
            return {
                "ok": False,
                "code": "OBJECTIVE_SCOPE_VIOLATION",
                "message": f"Research objective violated permitted scope: {','.join(scope_chk['violations'])}",
            }

        readiness = build_hybrid_readiness_catalog(self.storage, now_utc=now)
        model_info = next((m for m in readiness["models"] if m["model"] == mod), None)
        if model_info is None or not model_info["eligible_for_dashboard_hybrid"]:
            reasons = list((model_info or {}).get("blockers") or ["Model no longer eligible."])
            return {
                "ok": False,
                "code": "EXTERNAL_APPROVAL_REQUIRED",
                "blockers": reasons,
                "message": f"Pre-start verification failed for {mod}: {reasons[0]}",
            }

        # Atomically mark token consumed BEFORE issuing the external V2 grant (prevents double-submit race!)
        target["status"] = "consumed"
        target["consumed_at_utc"] = now.isoformat()
        self._save_records(records)

        grant_store = ExternalGrantStore(self.storage)
        try:
            grant = grant_store.issue_grant_v2(
                operation_id=str(target["authorization_id"]),
                job_id=str(target["job_id"]),
                config_fingerprint=str(target["config_fingerprint"]),
                provider="nvidia_nim",
                model=mod,
                dataset_id=str(target["dataset_id"]),
                dataset_sha256=str(target["dataset_sha256"]),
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
                operator_authorization_ref=str(target["authorization_id"]),
                research_only_authority=True,
                execution_authority="DENIED",
            )
            grant_store.mark_started(grant.grant_id, job_id=str(target["job_id"]))
        except Exception as exc:
            return {
                "ok": False,
                "code": "EXTERNAL_GRANT_ISSUE_FAILED",
                "message": f"Unable to issue scoped external grant: {exc}",
            }

        return {
            "ok": True,
            "grant": grant,
            "grant_id": grant.grant_id,
            "authorization_id": str(target["authorization_id"]),
            "session_id": str(target["session_id"]),
            "job_id": str(target["job_id"]),
            "model": mod,
            "objective": clean_obj,
            "historical_period": clean_period,
            "strategy_scope": clean_scope,
            "config_fingerprint": str(target["config_fingerprint"]),
            "dataset_id": str(target["dataset_id"]),
            "dataset_sha256": str(target["dataset_sha256"]),
        }
