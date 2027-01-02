"""Single-request bounds for scoped research inference (non-streaming & bounded SSE streaming).

V2.0.0-rc5.3 additions:
  - Bounded SSE streaming profiles (`STREAMING_DIAGNOSTIC`, `STREAMING_RESEARCH`) with explicit
    first-usable-content deadline (90s), read-idle timeout (45s), monotonic absolute deadline
    (180s diagnostic / 165s 5-agent research), 0 retries, and 0 reconnects.
  - Granular streaming telemetry separating reservation time, connection establishment (explicitly
    marked unavailable when httpx does not expose raw socket timing), response headers, first
    received byte, first SSE event, first usable assistant content, first usable output token,
    last content event, terminal finish reason, usage metadata, and total duration.
  - Strict streaming integrity: fragmented network chunks, split multi-byte UTF-8 across chunks,
    empty deltas, role-only deltas, reasoning-only deltas (NEVER treated as usable content and NEVER
    persisted), usage-only terminal chunks, provider error events, mid-stream grant revocation check,
    unauthorized redirect rejection, conflicting completion rejection, model mismatch rejection,
    tool-call rejection, and monotonic deadlines unaffected by SSE keepalive comments.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from agents.response_normalizer import normalize_json_response

MAX_PROVIDER_ERROR_MESSAGE_CHARS = 240
_MAX_PROVIDER_ERROR_TOKEN_CHARS = 80
_SSE_SECRET_RE = re.compile(
    r"(nvapi-[A-Za-z0-9_\-]{6,}"
    r"|sk-[A-Za-z0-9_\-]{8,}"
    r"|ghp_[A-Za-z0-9_\-]{8,}"
    r"|Bearer\s+[A-Za-z0-9._\-]{6,}"
    r"|Authorization\s*:\s*[^\s,;\"']{4,}"
    r"|api[_\-]?key\s*[=:]\s*[^\s,;\"']{4,}"
    r"|-----BEGIN\s+[A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)
_SSE_PATH_RE = re.compile(
    r"([A-Za-z]:\\[^\s\"',;}\]]+|/(?:home|Users|etc|var|opt|root|mnt|tmp)/[^\s\"',;}\]]+)"
)
_SSE_ACCOUNT_RE = re.compile(
    r"((?:account[_\-]?(?:id|num(?:ber)?|login)?|login|terminal[_\-]?id|broker[_\-]?account)\s*[=:]\s*[A-Za-z0-9._\-]{3,}"
    r"|MetaQuotes-[A-Za-z0-9_\-]+"
    r"|[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)
_SSE_PROMPT_ECHO_RE = re.compile(
    r"(\"(?:messages|prompt|system_prompt|user_prompt)\"\s*:\s*[\[\{\"'][^}\]]{0,400})",
    re.IGNORECASE,
)


def _redact_sse_error_text(raw: Any, *, max_chars: int = MAX_PROVIDER_ERROR_MESSAGE_CHARS) -> str:
    text = re.sub(r"[\r\n\t]+", " ", str(raw or "")).strip()
    text = _SSE_SECRET_RE.sub("[REDACTED_SECRET]", text)
    text = _SSE_PATH_RE.sub("[REDACTED_PATH]", text)
    text = _SSE_ACCOUNT_RE.sub("[REDACTED_ACCOUNT]", text)
    text = _SSE_PROMPT_ECHO_RE.sub("[REDACTED_REQUEST_CONTENT]", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if len(text) > max_chars:
        return text[: max(1, max_chars - 3)].rstrip() + "..."
    return text


def sanitize_sse_provider_error(raw_error: Any, *, source: str = "sse_data_error") -> dict[str, Any]:
    """Extract ONLY allowlisted, redacted, <=240-char diagnostic fields from an SSE provider error."""
    out: dict[str, Any] = {"source": source, "malformed": False}
    if raw_error is None:
        out["malformed"] = True
        out["message"] = "Provider emitted SSE error event without error details."
        return out

    if isinstance(raw_error, dict):
        # Unwrap one nested {"error": {...}} layer if present (e.g. event: error\ndata: {"error": {...}})
        inner = raw_error.get("error")
        target = inner if isinstance(inner, dict) else raw_error

        for key in ("code", "status"):
            val = target.get(key)
            if isinstance(val, int) and not isinstance(val, bool):
                out[key] = val
            elif isinstance(val, str) and val.strip():
                out[key] = _redact_sse_error_text(val, max_chars=_MAX_PROVIDER_ERROR_TOKEN_CHARS)
        for key in ("type", "param"):
            val = target.get(key)
            if isinstance(val, str) and val.strip():
                out[key] = _redact_sse_error_text(val, max_chars=_MAX_PROVIDER_ERROR_TOKEN_CHARS)

        msg_val = None
        for mkey in ("message", "detail", "title"):
            cand = target.get(mkey)
            if isinstance(cand, str) and cand.strip():
                msg_val = cand
                break
        if msg_val is None and isinstance(inner, str) and inner.strip():
            msg_val = inner
        if msg_val is not None:
            out["message"] = _redact_sse_error_text(msg_val, max_chars=MAX_PROVIDER_ERROR_MESSAGE_CHARS)
        elif not any(k in out for k in ("code", "type", "status")):
            out["malformed"] = True
            out["message"] = "Provider emitted malformed SSE error object without allowlisted fields."
        else:
            out["message"] = "Provider emitted SSE error event without message text."
        return out

    if isinstance(raw_error, str) and raw_error.strip():
        out["message"] = _redact_sse_error_text(raw_error, max_chars=MAX_PROVIDER_ERROR_MESSAGE_CHARS)
        return out

    if isinstance(raw_error, int) and not isinstance(raw_error, bool):
        out["code"] = raw_error
        out["message"] = f"Provider emitted numeric SSE error code ({raw_error})."
        return out

    out["malformed"] = True
    out["message"] = f"Provider emitted malformed SSE error payload ({type(raw_error).__name__})."
    return out


@dataclass(frozen=True)
class RequestProfile:
    name: str
    connect: float
    write: float
    pool: float
    read_idle: float
    absolute: float
    output: int
    response_bytes: int = 65536
    first_content: float | None = None

    def __post_init__(self):
        phases = [self.connect, self.write, self.pool, self.read_idle]
        if self.first_content is not None:
            phases.append(self.first_content)
        max_abs = (
            210
            if self.name
            in (
                "research_v52",
                "research_extended",
                "streaming_diagnostic",
                "streaming_research",
            )
            else 120
        )
        if not all(math.isfinite(x) and 0 < x <= self.absolute <= max_abs for x in phases):
            raise ValueError("Invalid request deadlines")
        if (
            type(self.output) is not int
            or type(self.response_bytes) is not int
            or not 1 <= self.output <= 4096
            or not 1 <= self.response_bytes <= 262144
        ):
            raise ValueError("Invalid response limits")


MINIMAL = RequestProfile("minimal", 10, 10, 5, 60, 90, 64, 8192)
RESEARCH = RequestProfile("research", 10, 15, 5, 90, 120, 2048)
RESEARCH_V52 = RequestProfile("research_v52", 10, 10, 5, 150, 165, 2048)
STREAMING_DIAGNOSTIC = RequestProfile(
    "streaming_diagnostic",
    connect=15,
    write=15,
    pool=5,
    read_idle=45,
    absolute=180,
    output=1200,
    response_bytes=131072,
    first_content=90,
)
STREAMING_RESEARCH = RequestProfile(
    "streaming_research",
    connect=15,
    write=15,
    pool=5,
    read_idle=45,
    absolute=165,
    output=2048,
    response_bytes=131072,
    first_content=90,
)
CATALOG = RequestProfile("catalog", 10, 10, 5, 25, 30, 1, 262144)
APPROVED_CHAT_PROFILES = (
    MINIMAL,
    RESEARCH,
    RESEARCH_V52,
    STREAMING_DIAGNOSTIC,
    STREAMING_RESEARCH,
)
ROLE_LIMITS = {
    "market_analyst": 2000,
    "strategy_researcher": 3000,
    "risk_analyst": 2000,
    "backtest_reviewer": 3000,
    "research_coordinator": 2000,
}

DEFAULT_NVIDIA_CHAT_ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
LEGACY_QWEN_STREAMING_MARKER_REL = Path("checkpoints/nvidia_streaming_verified.json")
MODEL_STREAMING_MARKERS_DIR_REL = Path("checkpoints/streaming_verified")
MODEL_STRUCTURED_OUTPUT_MARKERS_DIR_REL = Path("checkpoints/structured_output_verified")
MODEL_WORKFLOW_MARKERS_DIR_REL = Path("checkpoints/workflow_verified")
STREAMING_MARKER_SCHEMA_V2 = "nvidia-streaming-verified-v2"
STRUCTURED_OUTPUT_MARKER_SCHEMA_V1 = "nvidia-structured-output-verified-v1"
WORKFLOW_MARKER_SCHEMA_V1 = "nvidia-workflow-verified-v1"
STREAMING_MARKER_COMPAT_VERSION = "bounded-sse-v2.1.3-diag-obs"
_MARKER_MODEL_RE = re.compile(r"^[A-Za-z0-9._\-]+/[A-Za-z0-9._\-]+$")

RESPONSE_MODE_JSON_SCHEMA_STRICT = "response_format_json_schema_strict"
RESPONSE_MODE_JSON_OBJECT_COMPACT = "response_format_json_object_compact_semantic_v1"
APPROVED_STRUCTURED_RESPONSE_MODES: tuple[str, ...] = (
    RESPONSE_MODE_JSON_SCHEMA_STRICT,
    RESPONSE_MODE_JSON_OBJECT_COMPACT,
)

# Explicit per-model capability registry separating documented capabilities, offline
# implementation status, and live-verified status. Unapproved models fail closed.
MODEL_CAPABILITIES: dict[str, dict[str, Any]] = {
    "qwen/qwen4-35b-a3b": {
        "model": "qwen/qwen4-35b-a3b",
        "provider": "nvidia_nim",
        "endpoint": DEFAULT_NVIDIA_CHAT_ENDPOINT,
        "format": "chat/completions",
        "reasoning": {"chat_template_kwargs": {"enable_thinking": False}},
        "output_parameter": "max_tokens",
        "preferred_response_mode": RESPONSE_MODE_JSON_SCHEMA_STRICT,
        "documented_capabilities": {
            "streaming": True,
            "stream_include_usage": True,
            "reasoning_controls": ["chat_template_kwargs.enable_thinking=false"],
            "structured_output": True,
            "prompt_only_json": True,
            "response_format_json_object": True,
            "response_format_json_schema": True,
            "compact_semantic_contracts": True,
            "context_limit": "UNKNOWN",
        },
        "capability_verification_dimensions": {
            "streaming_transport": "REQUIRES_VALID_MODEL_MARKER",
            "authoritative_usage_reporting": "REQUIRES_VALID_MODEL_MARKER",
            "prompt_only_json_generation": "OFFLINE_VERIFIED",
            "json_object_mode": "IMPLEMENTED_OFFLINE_UNVERIFIED_LIVE",
            "strict_json_schema_generation": "IMPLEMENTED_OFFLINE_UNVERIFIED_LIVE",
            "compact_semantic_contract_generation": "IMPLEMENTED_OFFLINE_UNVERIFIED_LIVE",
            "five_agent_workflow": "REQUIRES_VALID_WORKFLOW_MARKER",
            "dashboard_hybrid_research": "REQUIRES_ALL_THREE_MARKERS",
        },
        "offline_implementation_status": "IMPLEMENTED_AND_TESTED",
        "live_verified_status": "REQUIRES_VALID_MODEL_MARKER",
        "streaming": "IMPLEMENTED_OFFLINE_PENDING_LIVE_DIAGNOSTIC",
        "structured_output": "VALIDATED_LOCAL_NORMALIZER_V53_AND_JSON_SCHEMA_ADAPTER_OFFLINE",
        "usage_reporting": "STREAM_INCLUDE_USAGE_PENDING_LIVE_VERIFICATION",
        "context_limit": "UNKNOWN",
        "provenance": "Operation 07 catalog listing, Op 07A/07B non-streaming evidence, and V2.0.0-rc5.3 offline SSE tests.",
    },
    "nvidia/nemotron-3.5-lightning-30b-a3b": {
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "provider": "nvidia_nim",
        "endpoint": DEFAULT_NVIDIA_CHAT_ENDPOINT,
        "format": "chat/completions",
        "reasoning": {"chat_template_kwargs": {"enable_thinking": False}},
        "output_parameter": "max_tokens",
        "preferred_response_mode": RESPONSE_MODE_JSON_OBJECT_COMPACT,
        "documented_capabilities": {
            "streaming": True,
            "stream_include_usage": True,
            "reasoning_controls": [
                "chat_template_kwargs.enable_thinking=false",
                "reasoning_budget",
            ],
            "structured_output": True,
            "prompt_only_json": True,
            "response_format_json_object": True,
            "response_format_json_schema": True,
            "compact_semantic_contracts": True,
            "context_limit": "UP_TO_1M_DOCUMENTED_HOSTED_CAP_UNVERIFIED",
        },
        "capability_verification_dimensions": {
            "streaming_transport": "REQUIRES_VALID_MODEL_MARKER",
            "authoritative_usage_reporting": "REQUIRES_VALID_MODEL_MARKER",
            "prompt_only_json_generation": "LIVE_VERIFIED_DIAGNOSTIC_ONLY_REQ_5FCF8F26AE74",
            "json_object_mode": "REQUIRES_MODE_SPECIFIC_MARKER",
            "strict_json_schema_generation": "FAILED_LIVE_WHITESPACE_TRUNCATION_REQ_D115759C31A8",
            "compact_semantic_contract_generation": "REQUIRES_MODE_SPECIFIC_MARKER",
            "five_agent_workflow": "REQUIRES_VALID_WORKFLOW_MARKER",
            "dashboard_hybrid_research": "REQUIRES_ALL_THREE_MARKERS",
        },
        "offline_implementation_status": "IMPLEMENTED_OFFLINE_PENDING_LIVE_DIAGNOSTIC",
        "live_verified_status": "UNVERIFIED_DIAGNOSTIC_ONLY",
        "streaming": "IMPLEMENTED_OFFLINE_PENDING_LIVE_DIAGNOSTIC",
        "structured_output": "JSON_OBJECT_COMPACT_SEMANTIC_PREFERRED_JSON_SCHEMA_PRESERVED",
        "usage_reporting": "STREAM_INCLUDE_USAGE_PENDING_LIVE_VERIFICATION",
        "context_limit": "UP_TO_1M_DOCUMENTED_HOSTED_CAP_UNVERIFIED",
        "provenance": (
            "NVIDIA NIM docs.nvidia.com & build.nvidia.com documentation; live Phase B.2/B.2b strict json_schema "
            "truncated with 42.54% whitespace on hosted endpoint -> Operation Synapse IV prefers json_object + compact semantic contracts."
        ),
    },
}

STREAMING_APPROVED_MODELS: tuple[str, ...] = tuple(MODEL_CAPABILITIES.keys())
# Preserved alias for legacy single-model callers (`qwen/qwen4-35b-a3b`)
CAPABILITIES = MODEL_CAPABILITIES["qwen/qwen4-35b-a3b"]


def get_model_capabilities(model: str | None) -> dict[str, Any] | None:
    """Return capability metadata for an explicitly approved streaming model, or None (fail-closed)."""
    if not isinstance(model, str) or not model.strip():
        return None
    return MODEL_CAPABILITIES.get(model.strip())


def get_preferred_response_mode(model: str | None) -> str:
    """Return the registry-configured preferred structured response mode for an approved model."""
    caps = get_model_capabilities(model)
    if caps is None:
        return RESPONSE_MODE_JSON_SCHEMA_STRICT
    return str(caps.get("preferred_response_mode") or RESPONSE_MODE_JSON_SCHEMA_STRICT)


def streaming_verification_marker_slug(model: str) -> str:
    """Convert an approved 'org/model' identifier into a safe, unambiguous filename slug."""
    cleaned = str(model or "").strip()
    if not _MARKER_MODEL_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(f"Invalid model identifier for verification marker: [{model}]")
    return cleaned.replace("/", "__")


def streaming_verification_marker_rel(model: str) -> Path:
    """Return the model-isolated checkpoint path for a model's streaming verification marker."""
    return MODEL_STREAMING_MARKERS_DIR_REL / f"{streaming_verification_marker_slug(model)}.json"


def build_model_streaming_marker(
    *,
    model: str,
    authorization_id: str,
    job_id: str,
    grant_id: str,
    request_id: str,
    package_id: str,
    contract_schema_version: str,
    reasoning_config: dict[str, Any],
    first_content_ms: float | None,
    total_ms: float | None,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    normalization_classification: str,
    raw_response_sha256: str,
    provider: str = "nvidia_nim",
    endpoint: str = DEFAULT_NVIDIA_CHAT_ENDPOINT,
    transport_profile: str = "streaming_diagnostic",
    confirmed_reasoning_tokens: int | None = None,
) -> dict[str, Any]:
    """Construct an immutable, model-isolated v2 verification marker bound to exact provenance."""
    return {
        "schema_version": STREAMING_MARKER_SCHEMA_V2,
        "verified": True,
        "provider": str(provider).strip().lower(),
        "model": str(model).strip(),
        "endpoint": str(endpoint).strip(),
        "transport_profile": str(transport_profile).strip(),
        "transport_compatibility_version": STREAMING_MARKER_COMPAT_VERSION,
        "contract_schema_version": str(contract_schema_version).strip(),
        "reasoning_config": dict(reasoning_config),
        "authorization_id": str(authorization_id).strip(),
        "job_id": str(job_id).strip(),
        "grant_id": str(grant_id).strip(),
        "request_id": str(request_id).strip(),
        "package_id": str(package_id).strip(),
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "first_content_ms": first_content_ms,
        "total_ms": total_ms,
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "total_tokens": int(total_tokens),
        "confirmed_reasoning_tokens": confirmed_reasoning_tokens,
        "normalization_classification": str(normalization_classification),
        "raw_response_sha256": str(raw_response_sha256),
        "stream_include_usage_verified": True,
        "zero_retries_verified": True,
        "broker_execution_authority": "DENIED",
        "note": (
            "Model-isolated live SSE streaming diagnostic proof only; binds strictly to this "
            "provider/model/endpoint/contract and does not authorize another model, Phase C/D, or trading."
        ),
    }


def verify_model_streaming_marker(
    storage: Any,
    *,
    model: str,
    provider: str = "nvidia_nim",
    endpoint: str = DEFAULT_NVIDIA_CHAT_ENDPOINT,
    contract_version: str = "confluence-agent-contract-v5.3",
    expected_reasoning_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify a model-isolated streaming marker; one model's marker can NEVER authorize another model."""
    req_model = str(model or "").strip()
    if get_model_capabilities(req_model) is None:
        return {"valid": False, "reason": "unapproved_model", "marker_path": None, "marker": None}

    candidates: list[Path] = [streaming_verification_marker_rel(req_model)]
    # Read-only compatibility for Qwen's preserved legacy Phase B marker ONLY (never usable by other models!).
    if req_model == "qwen/qwen4-35b-a3b":
        candidates.append(LEGACY_QWEN_STREAMING_MARKER_REL)

    marker_path_used: Path | None = None
    data: dict[str, Any] | None = None
    for rel in candidates:
        p = storage.resolve_safe_path(rel)
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                return {
                    "valid": False,
                    "reason": f"corrupted_marker_json:{type(exc).__name__}",
                    "marker_path": rel.as_posix(),
                    "marker": None,
                }
            if not isinstance(loaded, dict):
                return {
                    "valid": False,
                    "reason": "invalid_marker_root_type",
                    "marker_path": rel.as_posix(),
                    "marker": None,
                }
            marker_path_used = rel
            data = loaded
            break

    if data is None or marker_path_used is None:
        return {
            "valid": False,
            "reason": "missing_model_verification_marker",
            "marker_path": candidates[0].as_posix(),
            "marker": None,
        }

    mismatches: list[str] = []
    if data.get("verified") is not True:
        mismatches.append("verified_flag_false")
    if str(data.get("provider") or "").strip().lower() != str(provider).strip().lower():
        mismatches.append("provider_mismatch")
    if str(data.get("model") or "").strip() != req_model:
        mismatches.append("model_mismatch")
    if str(data.get("contract_schema_version") or "").strip() != str(contract_version).strip():
        mismatches.append("contract_version_mismatch")
    if data.get("stream_include_usage_verified") is not True:
        mismatches.append("stream_usage_unverified")
    if data.get("zero_retries_verified") is not True:
        mismatches.append("zero_retries_unverified")
    for req_field in ("request_id", "grant_id", "verified_at_utc", "transport_profile"):
        if not isinstance(data.get(req_field), str) or not str(data.get(req_field)).strip():
            mismatches.append(f"missing_{req_field}")

    is_v2 = data.get("schema_version") == STREAMING_MARKER_SCHEMA_V2
    if is_v2 or data.get("endpoint") is not None:
        if str(data.get("endpoint") or "").strip() != str(endpoint).strip():
            mismatches.append("endpoint_mismatch")
    if is_v2:
        if not isinstance(data.get("transport_compatibility_version"), str) or not data["transport_compatibility_version"].strip():
            mismatches.append("missing_transport_compatibility_version")
        if not isinstance(data.get("reasoning_config"), dict) or not data["reasoning_config"]:
            mismatches.append("missing_reasoning_config")
        elif expected_reasoning_config is not None and data.get("reasoning_config") != expected_reasoning_config:
            mismatches.append("reasoning_config_mismatch")
    elif expected_reasoning_config is not None and data.get("reasoning_config") is not None:
        if data.get("reasoning_config") != expected_reasoning_config:
            mismatches.append("reasoning_config_mismatch")

    if mismatches:
        return {
            "valid": False,
            "reason": ",".join(mismatches),
            "marker_path": marker_path_used.as_posix(),
            "marker": data,
        }
    return {
        "valid": True,
        "reason": "verified",
        "marker_path": marker_path_used.as_posix(),
        "marker": data,
    }


def structured_output_verification_marker_rel(
    model: str,
    *,
    structured_output_mode: str = RESPONSE_MODE_JSON_SCHEMA_STRICT,
) -> Path:
    """Return the model-and-mode-isolated checkpoint path proving structured response compatibility.

    Strict mode isolation (Operation Synapse IV Section 12):
      - `response_format_json_schema_strict` -> `<slug>.json` (preserves existing V2.2.0-rc1/rc2 layout)
      - `response_format_json_object_compact_semantic_v1` -> `<slug>__json_object_compact_semantic_v1.json`
    One mode's marker can NEVER authorize another response-generation mode.
    """
    mode = str(structured_output_mode or RESPONSE_MODE_JSON_SCHEMA_STRICT).strip()
    slug = streaming_verification_marker_slug(model)
    if mode == RESPONSE_MODE_JSON_SCHEMA_STRICT:
        return MODEL_STRUCTURED_OUTPUT_MARKERS_DIR_REL / f"{slug}.json"
    if mode == RESPONSE_MODE_JSON_OBJECT_COMPACT:
        return MODEL_STRUCTURED_OUTPUT_MARKERS_DIR_REL / f"{slug}__json_object_compact_semantic_v1.json"
    safe_suffix = re.sub(r"[^A-Za-z0-9._\-]", "_", mode)
    return MODEL_STRUCTURED_OUTPUT_MARKERS_DIR_REL / f"{slug}__{safe_suffix}.json"


def build_model_structured_output_marker(
    *,
    model: str,
    authorization_id: str,
    job_id: str,
    grant_id: str,
    request_id: str,
    package_id: str,
    contract_schema_version: str,
    reasoning_config: dict[str, Any],
    schema_name: str,
    schema_sha256: str,
    schema_bytes: int,
    prompt_bytes: int,
    first_content_ms: float | None,
    total_ms: float | None,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    schema_charged_in_prompt_tokens: bool,
    observed_schema_prompt_overhead_tokens: int,
    normalization_classification: str,
    raw_response_sha256: str,
    provider: str = "nvidia_nim",
    endpoint: str = DEFAULT_NVIDIA_CHAT_ENDPOINT,
    transport_profile: str = "streaming_diagnostic",
    generation_parameters: dict[str, Any] | None = None,
    structured_output_mode: str = RESPONSE_MODE_JSON_SCHEMA_STRICT,
    compact_contract_version: str | None = None,
    prompt_contract_version: str | None = None,
    validation_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Construct an immutable, model-and-mode-isolated Phase B.2 / B.2c verification proof."""
    mode = str(structured_output_mode or RESPONSE_MODE_JSON_SCHEMA_STRICT).strip()
    is_compact = mode == RESPONSE_MODE_JSON_OBJECT_COMPACT
    return {
        "schema_version": STRUCTURED_OUTPUT_MARKER_SCHEMA_V1,
        "verified": True,
        "verification_phase": (
            "PHASE_B2C_JSON_OBJECT_COMPACT_SEMANTIC_DIAGNOSTIC"
            if is_compact
            else "PHASE_B2_STRUCTURED_SCHEMA_DIAGNOSTIC"
        ),
        "provider": str(provider).strip().lower(),
        "model": str(model).strip(),
        "endpoint": str(endpoint).strip(),
        "transport_profile": str(transport_profile).strip(),
        "transport_compatibility_version": STREAMING_MARKER_COMPAT_VERSION,
        "contract_schema_version": str(contract_schema_version).strip(),
        "compact_contract_version": compact_contract_version,
        "prompt_contract_version": prompt_contract_version,
        "structured_output_mode": mode,
        "schema_name": str(schema_name).strip(),
        "schema_sha256": str(schema_sha256).strip(),
        "validation_fingerprint": str(validation_fingerprint or schema_sha256).strip(),
        "schema_bytes": int(schema_bytes),
        "prompt_bytes": int(prompt_bytes),
        "reasoning_config": dict(reasoning_config),
        "generation_parameters": dict(
            generation_parameters
            or {"temperature": 0.1, "stream": True, "stream_options": {"include_usage": True}}
        ),
        "authorization_id": str(authorization_id).strip(),
        "job_id": str(job_id).strip(),
        "grant_id": str(grant_id).strip(),
        "request_id": str(request_id).strip(),
        "package_id": str(package_id).strip(),
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "first_content_ms": first_content_ms,
        "total_ms": total_ms,
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "total_tokens": int(total_tokens),
        "schema_charged_in_prompt_tokens": bool(schema_charged_in_prompt_tokens),
        "observed_schema_prompt_overhead_tokens": int(observed_schema_prompt_overhead_tokens),
        "observed_prompt_bytes_per_token": (
            round(float(prompt_bytes) / float(prompt_tokens), 3) if int(prompt_tokens) > 0 else None
        ),
        "normalization_classification": str(normalization_classification),
        "raw_response_sha256": str(raw_response_sha256),
        "stream_include_usage_verified": True,
        "zero_retries_verified": True,
        "broker_execution_authority": "DENIED",
        "note": (
            "Demonstrates response_format json_object + compact semantic contract compatibility for this "
            "exact model, endpoint, prompt version, and validation fingerprint. Does NOT claim strict "
            "provider-side json_schema enforcement; strict local compact + Pydantic v5.3 + Evidence Guard "
            "validation remain mandatory."
            if is_compact
            else "Demonstrates response_format json_schema compatibility for this verified model, endpoint, "
            "schema fingerprint, and transport configuration. Does NOT claim guaranteed provider-side "
            "grammar enforcement across all future requests; strict local Pydantic v5.3 and Evidence Guard "
            "validation remain mandatory."
        ),
    }


def verify_model_structured_output_marker(
    storage: Any,
    *,
    model: str,
    provider: str = "nvidia_nim",
    endpoint: str = DEFAULT_NVIDIA_CHAT_ENDPOINT,
    contract_version: str = "confluence-agent-contract-v5.3",
    expected_reasoning_config: dict[str, Any] | None = None,
    expected_structured_output_mode: str = RESPONSE_MODE_JSON_SCHEMA_STRICT,
) -> dict[str, Any]:
    """Verify a model-and-mode-isolated Phase B.2/B.2c marker; never inherited across models or modes."""
    req_model = str(model or "").strip()
    if get_model_capabilities(req_model) is None:
        return {"valid": False, "reason": "unapproved_model", "marker_path": None, "marker": None}

    exp_mode = str(expected_structured_output_mode or RESPONSE_MODE_JSON_SCHEMA_STRICT).strip()
    rel = structured_output_verification_marker_rel(req_model, structured_output_mode=exp_mode)
    p = storage.resolve_safe_path(rel)
    if not p.is_file():
        return {
            "valid": False,
            "reason": f"missing_structured_output_verification_marker:{exp_mode}",
            "marker_path": rel.as_posix(),
            "marker": None,
        }
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {
            "valid": False,
            "reason": f"corrupted_structured_output_marker_json:{type(exc).__name__}",
            "marker_path": rel.as_posix(),
            "marker": None,
        }
    if not isinstance(data, dict):
        return {
            "valid": False,
            "reason": "invalid_structured_output_marker_root_type",
            "marker_path": rel.as_posix(),
            "marker": None,
        }

    mismatches: list[str] = []
    if data.get("verified") is not True:
        mismatches.append("verified_flag_false")
    if data.get("schema_version") != STRUCTURED_OUTPUT_MARKER_SCHEMA_V1:
        mismatches.append("schema_version_mismatch")
    if str(data.get("provider") or "").strip().lower() != str(provider).strip().lower():
        mismatches.append("provider_mismatch")
    if str(data.get("model") or "").strip() != req_model:
        mismatches.append("model_mismatch")
    if str(data.get("endpoint") or "").strip() != str(endpoint).strip():
        mismatches.append("endpoint_mismatch")
    if str(data.get("contract_schema_version") or "").strip() != str(contract_version).strip():
        mismatches.append("contract_version_mismatch")
    if str(data.get("structured_output_mode") or "").strip() != exp_mode:
        mismatches.append("structured_output_mode_mismatch")
    if data.get("stream_include_usage_verified") is not True:
        mismatches.append("stream_usage_unverified")
    if data.get("zero_retries_verified") is not True:
        mismatches.append("zero_retries_unverified")
    if expected_reasoning_config is not None and data.get("reasoning_config") != expected_reasoning_config:
        mismatches.append("reasoning_config_mismatch")
    for req_field in ("schema_sha256", "schema_name", "authorization_id", "job_id", "grant_id", "request_id", "verified_at_utc"):
        if not isinstance(data.get(req_field), str) or not str(data.get(req_field)).strip():
            mismatches.append(f"missing_{req_field}")

    if mismatches:
        return {
            "valid": False,
            "reason": ",".join(mismatches),
            "marker_path": rel.as_posix(),
            "marker": data,
        }
    return {
        "valid": True,
        "reason": "verified",
        "marker_path": rel.as_posix(),
        "marker": data,
    }


def workflow_verification_marker_rel(model: str) -> Path:
    """Return the model-isolated checkpoint path proving a complete 5-agent Phase C workflow pass."""
    return MODEL_WORKFLOW_MARKERS_DIR_REL / f"{streaming_verification_marker_slug(model)}.json"


def build_model_workflow_marker(
    *,
    model: str,
    authorization_id: str,
    session_id: str,
    job_id: str,
    grant_id: str,
    prompt_contract_version: str,
    contract_schema_version: str,
    reasoning_config: dict[str, Any],
    agent_request_ids: dict[str, str],
    total_tokens: int,
    total_wall_seconds: float,
    strategy_name: str,
    timeframe: str,
    qualification_status: str,
    memory_entry_id: str | None,
    provider: str = "nvidia_nim",
    endpoint: str = DEFAULT_NVIDIA_CHAT_ENDPOINT,
    structured_output_mode: str = RESPONSE_MODE_JSON_SCHEMA_STRICT,
    compact_contract_version: str | None = None,
) -> dict[str, Any]:
    """Construct an immutable, model-and-mode-isolated Phase C five-agent workflow verification proof."""
    return {
        "schema_version": WORKFLOW_MARKER_SCHEMA_V1,
        "verified": True,
        "workflow_phase": "PHASE_C_FIVE_AGENT_COLLABORATION",
        "provider": str(provider).strip().lower(),
        "model": str(model).strip(),
        "endpoint": str(endpoint).strip(),
        "transport_profile": STREAMING_RESEARCH.name,
        "transport_compatibility_version": STREAMING_MARKER_COMPAT_VERSION,
        "contract_schema_version": str(contract_schema_version).strip(),
        "compact_contract_version": compact_contract_version,
        "structured_output_mode": str(structured_output_mode or RESPONSE_MODE_JSON_SCHEMA_STRICT).strip(),
        "prompt_contract_version": str(prompt_contract_version).strip(),
        "reasoning_config": dict(reasoning_config),
        "authorization_id": str(authorization_id).strip(),
        "session_id": str(session_id).strip(),
        "job_id": str(job_id).strip(),
        "grant_id": str(grant_id).strip(),
        "agent_request_ids": dict(agent_request_ids),
        "agents_completed": len(agent_request_ids),
        "total_tokens": int(total_tokens),
        "total_wall_seconds": round(float(total_wall_seconds), 3),
        "strategy_name": str(strategy_name),
        "timeframe": str(timeframe),
        "qualification_status": str(qualification_status),
        "memory_entry_id": memory_entry_id,
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "zero_retries_verified": True,
        "broker_execution_authority": "DENIED",
        "note": (
            "Model-and-mode-isolated live Phase C five-agent workflow proof; unlocks dashboard NVIDIA Hybrid "
            "Research strictly for this exact model and verified response mode under explicit two-step operator authorization."
        ),
    }


def verify_model_workflow_marker(
    storage: Any,
    *,
    model: str,
    provider: str = "nvidia_nim",
    endpoint: str = DEFAULT_NVIDIA_CHAT_ENDPOINT,
    contract_version: str = "confluence-agent-contract-v5.3",
    expected_reasoning_config: dict[str, Any] | None = None,
    expected_structured_output_mode: str | None = None,
) -> dict[str, Any]:
    """Verify a model-and-mode-isolated Phase C five-agent workflow marker; never inherited across models or modes."""
    req_model = str(model or "").strip()
    if get_model_capabilities(req_model) is None:
        return {"valid": False, "reason": "unapproved_model", "marker_path": None, "marker": None}

    rel = workflow_verification_marker_rel(req_model)
    p = storage.resolve_safe_path(rel)
    if not p.is_file():
        return {
            "valid": False,
            "reason": "missing_workflow_verification_marker",
            "marker_path": rel.as_posix(),
            "marker": None,
        }
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {
            "valid": False,
            "reason": f"corrupted_workflow_marker_json:{type(exc).__name__}",
            "marker_path": rel.as_posix(),
            "marker": None,
        }
    if not isinstance(data, dict):
        return {
            "valid": False,
            "reason": "invalid_workflow_marker_root_type",
            "marker_path": rel.as_posix(),
            "marker": None,
        }

    mismatches: list[str] = []
    if data.get("verified") is not True:
        mismatches.append("verified_flag_false")
    if data.get("schema_version") != WORKFLOW_MARKER_SCHEMA_V1:
        mismatches.append("schema_version_mismatch")
    if str(data.get("provider") or "").strip().lower() != str(provider).strip().lower():
        mismatches.append("provider_mismatch")
    if str(data.get("model") or "").strip() != req_model:
        mismatches.append("model_mismatch")
    if str(data.get("endpoint") or "").strip() != str(endpoint).strip():
        mismatches.append("endpoint_mismatch")
    if str(data.get("contract_schema_version") or "").strip() != str(contract_version).strip():
        mismatches.append("contract_version_mismatch")
    if expected_structured_output_mode is not None:
        marker_mode = str(data.get("structured_output_mode") or "").strip()
        if marker_mode != str(expected_structured_output_mode).strip():
            mismatches.append("workflow_structured_output_mode_mismatch")
    if data.get("zero_retries_verified") is not True:
        mismatches.append("zero_retries_unverified")
    if int(data.get("agents_completed") or 0) != 5:
        mismatches.append("incomplete_five_agent_count")
    req_ids = data.get("agent_request_ids")
    expected_roles = {"market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"}
    if not isinstance(req_ids, dict) or set(req_ids.keys()) != expected_roles or any(not str(v).strip() for v in req_ids.values()):
        mismatches.append("incomplete_agent_request_ids")
    if expected_reasoning_config is not None and data.get("reasoning_config") != expected_reasoning_config:
        mismatches.append("reasoning_config_mismatch")
    for req_field in ("authorization_id", "session_id", "job_id", "grant_id", "verified_at_utc"):
        if not isinstance(data.get(req_field), str) or not str(data.get(req_field)).strip():
            mismatches.append(f"missing_{req_field}")

    if mismatches:
        return {
            "valid": False,
            "reason": ",".join(mismatches),
            "marker_path": rel.as_posix(),
            "marker": data,
        }
    return {
        "valid": True,
        "reason": "verified",
        "marker_path": rel.as_posix(),
        "marker": data,
    }


def estimate_input(system, user):
    # One token per UTF-8 byte plus a fixed allowance for role wrappers, template and generation prefix.
    # This is an estimate, not a tokenizer guarantee. Reconcile actual usage and stop on overshoot.
    return len((system or "").encode()) + len(user.encode()) + 128


class Incomplete(httpx.RequestError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class BoundedResponse:
    def __init__(
        self,
        profile: RequestProfile,
        expiry: str,
        cycle: float | None,
        campaign: float | None,
        cancel: Any,
        streaming: bool,
        output: int,
        *,
        expected_model: str | None = None,
        grant_check: Callable[[], None] | None = None,
        allow_reasoning_events: bool = True,
        allow_markdown_json_fence: bool = True,
        defer_structured_json_validation: bool = False,
        reservation_time_utc: str | None = None,
    ):
        if any(x is not None and not math.isfinite(x) for x in (cycle, campaign)):
            raise ValueError("Invalid campaign or cycle deadline")
        self.profile = profile
        self.expiry = datetime.fromisoformat(expiry)
        self.cancel = cancel
        self.streaming = streaming
        self.output = output
        self.expected_model = expected_model
        self.grant_check = grant_check
        self.allow_reasoning_events = allow_reasoning_events
        self.allow_markdown_json_fence = allow_markdown_json_fence
        self.defer_structured_json_validation = defer_structured_json_validation
        self.start = self.last = time.monotonic()
        limits = {
            "absolute_deadline": self.start + profile.absolute,
            "grant_expired": self.start
            + (self.expiry - datetime.now(timezone.utc)).total_seconds(),
        }
        if cycle is not None:
            limits["cycle_deadline"] = cycle
        if campaign is not None:
            limits["campaign_deadline"] = campaign
        self.reason, self.deadline = min(limits.items(), key=lambda pair: pair[1])
        self.trace: dict[str, Any] = dict(
            profile=profile.name,
            streaming=streaming,
            states=["PREPARED"],
            reservation_time_utc=reservation_time_utc or datetime.now(timezone.utc).isoformat(),
            connection_established_ms=None,
            response_headers_ms=None,
            bytes=0,
            first_byte_ms=None,
            first_sse_event_ms=None,
            first_content_ms=None,
            first_assistant_content_ms=None,
            first_usable_output_token_ms=None,
            last_content_event_ms=None,
            terminal_finish_reason=None,
            usage_metadata=None,
            provider_error_event=None,
            sse_events_received=0,
            keepalive_events_received=0,
            empty_delta_events_received=0,
            role_only_events_received=0,
            reasoning_only_events_received=0,
            content_chunks_received=0,
            max_idle_ms=0,
            deadline_source=self.reason,
            effective_seconds=round(self.deadline - self.start, 3),
            first_content_deadline_seconds=profile.first_content,
            telemetry_unavailable_fields=["connection_established_ms"],
        )
        self.buffer = bytearray()
        self.sha = hashlib.sha256()
        self.text: list[str] = []
        self.done = self.finished = False
        self.finish_reason: str | None = None
        self.usage: dict[str, Any] | None = None
        self.model: str | None = None
        self._last_sse_event_type: str | None = None
        self._pending_error_event: bool = False

    def check(self) -> float:
        if self.cancel and self.cancel.is_set():
            raise Incomplete("cancelled")
        if datetime.now(timezone.utc) >= self.expiry:
            raise Incomplete("grant_expired")
        if self.grant_check is not None:
            self.grant_check()
        now = time.monotonic()
        left = self.deadline - now
        if left <= 0:
            raise Incomplete(self.reason)
        if self.streaming and self.profile.first_content is not None and not self.text:
            fc_left = (self.start + self.profile.first_content) - now
            if fc_left <= 0:
                raise Incomplete("first_content_timeout")
            return min(left, fc_left)
        return left

    def timeout(self) -> httpx.Timeout:
        left = self.check()
        p = self.profile
        read_limit = min(p.read_idle, left)
        if self.streaming and p.first_content is not None and not self.text:
            fc_left = max(0.001, (self.start + p.first_content) - time.monotonic())
            read_limit = min(read_limit, fc_left)
        return httpx.Timeout(
            connect=min(p.connect, left),
            write=min(p.write, left),
            pool=min(p.pool, left),
            read=read_limit,
        )

    def accept(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.check()
        now = time.monotonic()
        gap = (now - self.last) * 1000
        self.trace["max_idle_ms"] = max(self.trace["max_idle_ms"], round(gap, 2))
        if gap > self.profile.read_idle * 1000:
            raise Incomplete("read_idle_timeout")
        self.last = now
        if self.trace["first_byte_ms"] is None:
            self.trace["first_byte_ms"] = round((now - self.start) * 1000, 2)
            self.trace["states"].append("FIRST_BYTE_RECEIVED")
        self.trace["bytes"] += len(chunk)
        if self.trace["bytes"] > self.profile.response_bytes:
            raise Incomplete("oversized_response")
        self.sha.update(chunk)
        self.buffer.extend(chunk)
        if self.streaming:
            while b"\n" in self.buffer:
                line, _, tail = self.buffer.partition(b"\n")
                self.buffer = bytearray(tail)
                self._line(line.rstrip(b"\r"))
            # Re-verify monotonic deadlines after processing keepalives or non-content SSE frames
            self.check()

    def _validate_usage_dict(self, usage_obj: Any) -> dict[str, Any]:
        if not isinstance(usage_obj, dict):
            raise Incomplete("invalid_usage")
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            val = usage_obj.get(key)
            if type(val) is not int or val < 0:
                raise Incomplete("invalid_usage")
        if usage_obj["total_tokens"] != usage_obj["prompt_tokens"] + usage_obj["completion_tokens"]:
            raise Incomplete("invalid_usage")
        if usage_obj["total_tokens"] <= 0:
            raise Incomplete("invalid_usage")
        return usage_obj

    def _line(self, line: bytes) -> None:
        if not line:
            if self._pending_error_event:
                self._pending_error_event = False
                self.trace["provider_error_event"] = sanitize_sse_provider_error(
                    None, source="sse_event_error_empty"
                )
                raise Incomplete("provider_error_event")
            self._last_sse_event_type = None
            return
        if line.startswith(b":"):
            self.trace["keepalive_events_received"] += 1
            return
        if line.startswith((b"event:", b"id:", b"retry:")):
            if line.startswith(b"event:"):
                ev_type = line[6:].strip().decode("utf-8", errors="replace").lower()
                self._last_sse_event_type = ev_type
                if ev_type == "error":
                    self._pending_error_event = True
            return
        if not line.startswith(b"data:") or self.done:
            if self._pending_error_event:
                self._pending_error_event = False
                self.trace["provider_error_event"] = sanitize_sse_provider_error(
                    None, source="sse_event_error_malformed"
                )
                raise Incomplete("provider_error_event")
            raise Incomplete("malformed_sse")
        now = time.monotonic()
        self.trace["sse_events_received"] += 1
        if self.trace["first_sse_event_ms"] is None:
            self.trace["first_sse_event_ms"] = round((now - self.start) * 1000, 2)
        data = line[5:].strip()
        if self._pending_error_event:
            self._pending_error_event = False
            try:
                decoded_err = data[:2048].decode("utf-8", errors="replace")
                parsed_err = json.loads(decoded_err)
                self.trace["provider_error_event"] = sanitize_sse_provider_error(
                    parsed_err, source="sse_event_error"
                )
            except Exception:
                sanitized_non_json = sanitize_sse_provider_error(
                    data[:512].decode("utf-8", errors="replace"), source="sse_event_error_non_json"
                )
                sanitized_non_json["malformed"] = True
                self.trace["provider_error_event"] = sanitized_non_json
            raise Incomplete("provider_error_event")
        if data == b"[DONE]":
            self.done = True
            return
        try:
            decoded = data.decode("utf-8", errors="strict")
            event = json.loads(decoded)
        except (ValueError, UnicodeError) as exc:
            raise Incomplete("invalid_sse_json") from exc

        if not isinstance(event, dict):
            raise Incomplete("invalid_sse_json")
        if event.get("error") is not None:
            self.trace["provider_error_event"] = sanitize_sse_provider_error(
                event.get("error"), source="sse_data_error"
            )
            raise Incomplete("provider_error_event")

        if event.get("model"):
            ev_model = str(event["model"])
            if self.expected_model and ev_model != self.expected_model:
                raise Incomplete("model_mismatch")
            if self.model and ev_model != self.model:
                raise Incomplete("model_mismatch")
            self.model = ev_model

        choices = event.get("choices")
        if not isinstance(choices, list):
            raise Incomplete("invalid_sse_json")
        if len(choices) > 1:
            raise Incomplete("conflicting_completions")

        ev_usage = event.get("usage")
        if ev_usage is not None:
            if self.usage is not None:
                raise Incomplete("invalid_usage")
            if not self.finished:
                # Allow usage attached to the SAME chunk carrying terminal finish_reason
                has_terminal = bool(choices and isinstance(choices[0], dict) and choices[0].get("finish_reason") is not None)
                if not has_terminal:
                    raise Incomplete("invalid_usage")
            self.usage = self._validate_usage_dict(ev_usage)
            self.trace["usage_metadata"] = {
                "prompt_tokens": self.usage["prompt_tokens"],
                "completion_tokens": self.usage["completion_tokens"],
                "total_tokens": self.usage["total_tokens"],
            }

        if not choices:
            if ev_usage is None:
                self.trace["empty_delta_events_received"] += 1
            return

        choice = choices[0]
        if not isinstance(choice, dict):
            raise Incomplete("invalid_sse_json")
        if choice.get("index", 0) != 0:
            raise Incomplete("conflicting_completions")
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            raise Incomplete("invalid_sse_json")

        if delta.get("tool_calls") or delta.get("function_call"):
            raise Incomplete("unexpected_tool_call")

        has_reasoning = bool(delta.get("reasoning_content") or delta.get("reasoning"))
        raw_content = delta.get("content")
        if raw_content is not None and not isinstance(raw_content, str):
            raise Incomplete("invalid_sse_json")
        content = raw_content or ""

        if self.finished and (content or choice.get("finish_reason") is not None):
            raise Incomplete("conflicting_completions")

        if has_reasoning and not content:
            if not self.allow_reasoning_events:
                raise Incomplete("unsupported_output")
            # NEVER treat reasoning-only chunks as usable assistant content and NEVER persist CoT text
            self.trace["reasoning_only_events_received"] += 1
        elif not content:
            if delta.get("role") and len(delta) == 1:
                self.trace["role_only_events_received"] += 1
            else:
                self.trace["empty_delta_events_received"] += 1
        else:
            if not self.text:
                elapsed_ms = round((now - self.start) * 1000, 2)
                self.trace["first_content_ms"] = elapsed_ms
                self.trace["first_assistant_content_ms"] = elapsed_ms
                self.trace["states"].append("PARTIAL_CONTENT_RECEIVED")
            if self.trace["first_usable_output_token_ms"] is None and content.strip():
                self.trace["first_usable_output_token_ms"] = round((now - self.start) * 1000, 2)
            self.trace["last_content_event_ms"] = round((now - self.start) * 1000, 2)
            self.trace["content_chunks_received"] += 1
            self.text.append(content)
            if sum(len(x.encode("utf-8")) for x in self.text) > self.output * 4:
                raise Incomplete("output_limit")

        fr = choice.get("finish_reason")
        if fr is not None:
            fr_str = str(fr).strip()
            if self.finished:
                raise Incomplete("conflicting_completions")
            self.finish_reason = fr_str
            self.trace["terminal_finish_reason"] = fr_str
            if fr_str == "stop":
                self.finished = True
            elif fr_str == "length":
                self.finished = True
                if "OUTPUT_TRUNCATED" not in self.trace["states"]:
                    self.trace["states"].append("OUTPUT_TRUNCATED")
            else:
                raise Incomplete("incomplete_finish")

    def finish(self, status: int) -> bytes:
        self.check()
        if self._pending_error_event:
            self._pending_error_event = False
            self.trace["provider_error_event"] = sanitize_sse_provider_error(
                None, source="sse_event_error_eof"
            )
            raise Incomplete("provider_error_event")
        raw = bytes(self.buffer)
        if self.streaming and status == 200:
            if raw.strip():
                raise Incomplete("incomplete_stream")
            if not self.done:
                raise Incomplete("missing_terminal_marker")
            if not self.finished:
                raise Incomplete("incomplete_stream")
            if self.finish_reason == "length":
                if not isinstance(self.usage, dict) or not self.usage.get("total_tokens"):
                    raise Incomplete("output_truncated")
                assembled = "".join(self.text)
                self._record_assembled_content_metrics(assembled)
                self.trace["states"].append("RESPONSE_COMPLETED")
                return json.dumps(
                    dict(
                        model=self.model or self.expected_model,
                        usage=self.usage,
                        choices=[
                            dict(
                                finish_reason="length",
                                message=dict(content=assembled),
                            )
                        ],
                    )
                ).encode("utf-8")
            if not self.text or not "".join(self.text).strip():
                raise Incomplete("missing_assistant_content")
            if not isinstance(self.usage, dict) or not self.usage.get("total_tokens"):
                raise Incomplete("missing_usage")
            if self.expected_model and self.model and self.model != self.expected_model:
                raise Incomplete("model_mismatch")
            assembled = "".join(self.text)
            self._record_assembled_content_metrics(assembled)
            norm = normalize_json_response(assembled, max_bytes=self.profile.response_bytes)
            self.trace["normalization_classification"] = norm.classification
            json_ok = bool(
                norm.ok
                and (
                    self.allow_markdown_json_fence
                    or norm.classification == "RAW_JSON_ACCEPTED"
                )
            )
            self.trace["structured_json_valid"] = json_ok
            if not json_ok:
                err_txt = str(norm.error_detail or norm.classification).strip()
                self.trace["normalization_error"] = err_txt[:160]
                # When validation is cleanly separated from transport completion & usage accounting
                # (Operation Synapse II Part 2), return the completed transport payload so the provider
                # reconciles authoritative token usage FIRST before rejecting invalid content fail-closed!
                if not self.defer_structured_json_validation:
                    raise Incomplete("invalid_structured_json")
            raw = json.dumps(
                dict(
                    model=self.model or self.expected_model,
                    usage=self.usage,
                    choices=[
                        dict(
                            finish_reason="stop",
                            message=dict(content=assembled),
                        )
                    ],
                )
            ).encode("utf-8")
        self.trace["states"].append("RESPONSE_COMPLETED")
        return raw

    def _record_assembled_content_metrics(self, assembled: str) -> None:
        """Record strictly non-secret numeric assembly & whitespace telemetry (ZERO raw content persisted)."""
        raw_bytes = len(assembled.encode("utf-8"))
        ws_bytes = sum(1 for ch in assembled if ch in (" ", "\t", "\r", "\n"))
        nl_count = assembled.count("\n")
        ws_ratio = round(ws_bytes / raw_bytes, 4) if raw_bytes > 0 else 0.0
        self.trace["assembled_content_bytes"] = raw_bytes
        self.trace["assembled_whitespace_bytes"] = ws_bytes
        self.trace["assembled_whitespace_ratio"] = ws_ratio
        self.trace["assembled_newline_count"] = nl_count
        self.trace["whitespace_loop_suspected"] = bool(
            nl_count >= 120 or (raw_bytes >= 512 and ws_ratio >= 0.35)
        )
        comp_toks = (self.usage or {}).get("completion_tokens") if isinstance(self.usage, dict) else None
        if isinstance(comp_toks, int) and comp_toks > 0:
            self.trace["bytes_per_completion_token"] = round(raw_bytes / comp_toks, 3)

    def audit(self) -> dict[str, Any]:
        self.trace.update(
            total_ms=round((time.monotonic() - self.start) * 1000, 2),
            trailing_idle_ms=round((time.monotonic() - self.last) * 1000, 2),
            response_sha256=self.sha.hexdigest(),
        )
        return self.trace

    def start_response(self, resp: httpx.Response) -> None:
        self.check()
        self.trace["response_headers_ms"] = round((time.monotonic() - self.start) * 1000, 2)
        self.trace["states"].append("RESPONSE_STARTED")
        self.trace["http_status"] = resp.status_code
        if 300 <= resp.status_code < 400:
            self.trace["redirect_detected"] = True
            self.streaming = False
            return
        if resp.headers.get("content-encoding", "identity").lower() != "identity":
            raise Incomplete("unsupported_encoding")
        if resp.status_code != 200:
            self.streaming = False

    def receive(self, client, url, headers, payload, *, method="POST"):
        headers = {**headers, "Accept-Encoding": "identity"}
        if self.streaming:
            headers["Accept"] = "text/event-stream"
        args = dict(
            headers=headers,
            json=payload,
            timeout=self.timeout(),
            follow_redirects=False,
        )
        if client is None:
            return asyncio.run(self._receive_async(url, args, method))
        # Injected synchronous transports are restricted to MockTransport by the provider.
        with client.stream(method, url, **args) as resp:
            self.start_response(resp)
            for chunk in resp.iter_bytes():
                self.accept(chunk)
            return resp, self.finish(resp.status_code)

    async def _receive_async(self, url, args, method):
        async def read():
            async with httpx.AsyncClient(
                verify=True, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(method, url, **args) as resp:
                    self.start_response(resp)
                    async for chunk in resp.aiter_bytes():
                        self.accept(chunk)
                    return resp, self.finish(resp.status_code)

        task = asyncio.create_task(read())
        try:
            while not task.done():
                await asyncio.wait(
                    {task}, timeout=min(self.check(), 0.1 if (self.cancel or self.grant_check) else 120)
                )
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


DEFAULT_INTER_AGENT_PACING_SECONDS = 3.0


def pace_between_sequential_requests(
    *,
    last_request_end_monotonic: float | None,
    expiry_utc: str | datetime,
    min_pacing_seconds: float = DEFAULT_INTER_AGENT_PACING_SECONDS,
    cancel_event: Any = None,
    grant_check: Callable[[], None] | None = None,
    max_slice_seconds: float = 0.25,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
    utc_now_fn: Callable[[], datetime] | None = None,
) -> float:
    """Cancellation-aware and grant-expiry-aware pacing between sequential live agent requests.

    Sleeps in bounded slices (<= 0.25s) so cancellation, grant expiration, or mid-cycle grant
    revocation halts immediately rather than blocking. Note: operational pacing hygiene only —
    not a substitute for upstream provider capacity availability.
    """
    if not math.isfinite(min_pacing_seconds) or min_pacing_seconds < 0.0:
        raise ValueError("min_pacing_seconds must be a finite non-negative number.")
    if not math.isfinite(max_slice_seconds) or max_slice_seconds <= 0.0:
        raise ValueError("max_slice_seconds must be a finite positive number.")

    expiry_dt = (
        expiry_utc.astimezone(timezone.utc)
        if isinstance(expiry_utc, datetime)
        else datetime.fromisoformat(str(expiry_utc).replace("Z", "+00:00")).astimezone(timezone.utc)
    )
    now_utc_call = utc_now_fn or (lambda: datetime.now(timezone.utc))

    def _guard() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise Incomplete("cancelled")
        if now_utc_call().astimezone(timezone.utc) >= expiry_dt:
            raise Incomplete("grant_expired")
        if grant_check is not None:
            grant_check()

    _guard()
    if last_request_end_monotonic is None or min_pacing_seconds == 0.0:
        return 0.0

    target_mono = float(last_request_end_monotonic) + float(min_pacing_seconds)
    wait_start = monotonic_fn()
    while True:
        _guard()
        remaining = target_mono - monotonic_fn()
        if remaining <= 0.0:
            break
        sleep_fn(min(float(max_slice_seconds), remaining))
    return round(max(0.0, monotonic_fn() - wait_start), 4)
