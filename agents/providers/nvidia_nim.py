"""Secure NVIDIA NIM API provider adapter with strict budgets, schema validation, redaction, and honest fallback.

NON-NEGOTIABLE SAFETY INVARIANTS:
  - Disabled by default (`NVIDIA_NIM_ENABLED=false`, `CONFLUENCE_AI_PROVIDER=local`).
  - Never transmits research data externally unless `allow_external_transmission=True` is explicitly granted.
  - Never hardcodes, logs, returns, or stores API keys in memory/audit/exceptions.
  - Minimizes and redacts outbound context; never sends full raw OHLCV datasets.
  - Never disguises deterministic fallback output as NVIDIA-generated reasoning.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import socket
import ssl
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ValidationError

from agents.budget_ledger import (
    BudgetLimitExceededError,
    CorruptedBudgetLedgerError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.providers.bounded_transport import (
    APPROVED_CHAT_PROFILES,
    BoundedResponse,
    CAPABILITIES,
    CATALOG,
    Incomplete,
    MINIMAL,
    MODEL_CAPABILITIES,
    RESEARCH,
    RESEARCH_V52,
    RESPONSE_MODE_JSON_OBJECT_COMPACT,
    RESPONSE_MODE_JSON_SCHEMA_STRICT,
    ROLE_LIMITS,
    RequestProfile,
    STREAMING_DIAGNOSTIC,
    STREAMING_RESEARCH,
    estimate_input,
    get_model_capabilities,
    verify_model_streaming_marker,
    verify_model_structured_output_marker,
)
from agents.providers.structured_schema import validate_provider_json_schema
from agents.response_normalizer import normalize_json_response
from agents.token_architecture import classify_finish_reason, estimate_input_for_model
from agents.budget_planner import CycleTokenBudgetPlanner
from agents.external_grants import (
    GRANT_SCHEMA_V2,
    ExternalGrantError,
    ExternalGrantStore,
)
from agents.external_request_policy import (
    EndpointSecurityError,
    ExternalRequestCategory,
    ModelAvailabilityStatus,
    validate_and_normalize_external_endpoint,
)
from agents.failure_taxonomy import (
    classify_provider_failure,
    classify_usage_accounting_basis,
)
from agents.schemas import AgentExecutionOutcome, ExternalRequestState
from engine.storage import ResearchStorage

TModel = TypeVar("TModel", bound=BaseModel)

# Curated chat-completion candidates verified present in GET /v1/models on 2026-12-25.
# Live inference verified HTTP 200: qwen/qwen4-35b-a3b.
# Note: Catalog listing alone does not guarantee inference entitlement for other models until tested.
SUPPORTED_NVIDIA_MODELS: tuple[str, ...] = (
    "qwen/qwen4-35b-a3b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "moonshotai/kimi-k3.1-pro",
    "minimaxai/minimax-m3.1-flash",
    "z-ai/glm-5.3-flash",
)

DEFAULT_NVIDIA_MODEL = "qwen/qwen4-35b-a3b"
QWEN_RESEARCH_TIMEOUT_SECONDS = 120.0
DEFAULT_RESEARCH_TIMEOUT_SECONDS = 120.0
DEFAULT_EXPERIMENT_DEADLINE_SECONDS = 660.0
DEFAULT_MAX_COMPLETION_TOKENS = 2048
MIN_STRUCTURED_COMPLETION_TOKENS = 256

# Models with NVIDIA build.nvidia.com / docs.nvidia.com documented reasoning-control parameters.
# Unsupported models preserve the standard OpenAI chat-completions payload untouched.
DOCUMENTED_DISABLE_THINKING_MODELS: tuple[str, ...] = (
    "qwen/qwen4-35b-a3b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
)
DOCUMENTED_REASONING_BUDGET_MODELS: tuple[str, ...] = ("nvidia/nemotron-3.5-lightning-30b-a3b",)
VALID_REASONING_MODES: tuple[str, ...] = ("auto", "default", "disable_thinking", "reasoning_budget")


def estimate_prompt_tokens(system_prompt: str | None, user_prompt: str) -> int:
    """Conservative prompt token reservation (accounts for dense JSON tokenization + chat template overhead)."""
    combined = (system_prompt or "") + "\n" + user_prompt
    base = math.ceil(len(combined) / 3.0) + 64
    return math.ceil(base * 1.15)


def resolve_reasoning_control(
    *,
    model: str,
    mode: str,
    reasoning_budget_tokens: int | None,
    effective_max_tokens: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve documented NVIDIA NIM reasoning-control payload fields safely without sending unsupported options."""
    norm_model = model.strip().lower()
    norm_mode = (mode or "default").strip().lower()

    if norm_mode not in VALID_REASONING_MODES:
        return {}, {
            "requested_mode": norm_mode,
            "applied": False,
            "supported": False,
            "fallback_to_default": True,
            "parameter_sent": None,
            "note": f"Unrecognized reasoning_mode [{norm_mode}]; preserved standard OpenAI request payload.",
        }

    if norm_mode == "default":
        return {}, {
            "requested_mode": "default",
            "applied": False,
            "supported": True,
            "fallback_to_default": False,
            "parameter_sent": None,
            "note": "Standard OpenAI request payload (no reasoning-control override).",
        }

    if norm_mode in ("auto", "disable_thinking"):
        if norm_model in DOCUMENTED_DISABLE_THINKING_MODELS:
            return {"chat_template_kwargs": {"enable_thinking": False}}, {
                "requested_mode": norm_mode,
                "applied": True,
                "supported": True,
                "fallback_to_default": False,
                "parameter_sent": "chat_template_kwargs.enable_thinking=false",
                "note": "Documented NVIDIA NIM build.nvidia.com parameter applied to disable private thinking trace for direct JSON output.",
            }
        return {}, {
            "requested_mode": norm_mode,
            "applied": False,
            "supported": False if norm_mode == "disable_thinking" else True,
            "fallback_to_default": norm_mode == "disable_thinking",
            "parameter_sent": None,
            "note": f"Model [{model}] is not in documented disable_thinking allowlist; preserved standard OpenAI payload.",
        }

    # norm_mode == "reasoning_budget"
    if norm_model in DOCUMENTED_REASONING_BUDGET_MODELS:
        if reasoning_budget_tokens is None or int(reasoning_budget_tokens) < 64:
            return {}, {
                "requested_mode": "reasoning_budget",
                "applied": False,
                "supported": False,
                "fallback_to_default": True,
                "parameter_sent": None,
                "note": "reasoning_budget requires an integer >= 64; preserved standard OpenAI payload.",
            }
        bounded = min(int(reasoning_budget_tokens), max(64, effective_max_tokens - 64))
        return {"reasoning_budget": bounded}, {
            "requested_mode": "reasoning_budget",
            "applied": True,
            "supported": True,
            "fallback_to_default": False,
            "parameter_sent": f"reasoning_budget={bounded}",
            "note": "Documented NVIDIA NIM reasoning_budget parameter applied within effective_max_tokens.",
        }

    return {}, {
        "requested_mode": "reasoning_budget",
        "applied": False,
        "supported": False,
        "fallback_to_default": True,
        "parameter_sent": None,
        "note": f"Model [{model}] does not have verified reasoning_budget support; preserved standard OpenAI payload.",
    }


def default_research_timeout_seconds(model: str | None = None) -> float:
    """Return the per-request HTTP timeout for multi-agent research calls (120s for Qwen 4 reasoning models)."""
    target = (model or os.environ.get("NVIDIA_NIM_MODEL") or DEFAULT_NVIDIA_MODEL).strip().lower()
    env_raw = os.environ.get("NVIDIA_NIM_RESEARCH_TIMEOUT_SECONDS", "").strip()
    if env_raw:
        try:
            configured = float(env_raw)
            if target.startswith("qwen/"):
                return max(QWEN_RESEARCH_TIMEOUT_SECONDS, configured)
            return max(10.0, configured)
        except ValueError:
            pass
    if target.startswith("qwen/"):
        return QWEN_RESEARCH_TIMEOUT_SECONDS
    return DEFAULT_RESEARCH_TIMEOUT_SECONDS

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._\-]+/[A-Za-z0-9._\-]+$")
_SECRET_VALUE_RE = re.compile(
    r"(nvapi-[A-Za-z0-9_\-]{6,}|sk-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,}|-----BEGIN\s+[A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)
_SENSITIVE_KEY_RE = re.compile(
    r"(^|_)(password|passwd|secret|api_?key|private_?key|access_?token|refresh_?token|credential|authorization|storage_path|raw_path)($|_)",
    re.IGNORECASE,
)
_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")
_MAX_OUTBOUND_BYTES = 16384


class ExternalTransmissionBlockedError(PermissionError):
    """Raised when attempting an external LLM call without explicit user authorization."""


class ProviderBudgetExhaustedError(RuntimeError):
    """Raised when configured request or token budgets are exhausted."""


class ExperimentDeadlineExceededError(RuntimeError):
    """Raised when the bounded overall experiment wall-clock deadline is reached."""


class ExternalGrantRevokedAfterDispatchError(ExternalGrantError):
    """Raised immediately when a post-dispatch failure revokes a single-job external grant (blocks fallback/further work)."""

    def __init__(
        self,
        message: str,
        *,
        grant_id: str | None = None,
        request_id: str | None = None,
        error_category: str = "provider_error",
        transport_failure_type: str | None = None,
        latency_ms: float | None = None,
        reserved_tokens: int = 0,
    ) -> None:
        super().__init__(message)
        self.grant_id = grant_id
        self.request_id = request_id
        self.error_category = error_category
        self.transport_failure_type = transport_failure_type
        self.latency_ms = latency_ms
        self.reserved_tokens = reserved_tokens


def normalize_nim_base_url(raw_url: str) -> str:
    """Normalize NVIDIA NIM base URL cleanly (strip whitespace, trailing slashes, and accidental /chat/completions or /v1/v1)."""
    cleaned = str(raw_url or "").strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        cleaned = cleaned[: -len("/chat/completions")].rstrip("/")
    while cleaned.endswith("/v1/v1"):
        cleaned = cleaned[:-3]
    return cleaned


def _windows_systemroot_present() -> bool:
    if os.name != "nt":
        return True
    return any(k.upper() == "SYSTEMROOT" and bool(v.strip()) for k, v in os.environ.items())


def _proxy_env_detected() -> bool:
    proxy_keys = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    return any(k.upper() in proxy_keys and bool(v.strip()) for k, v in os.environ.items())


def classify_transport_failure_type(exc: BaseException, *, mid_stream: bool = False) -> str:
    """Distinguish DNS, TCP connect, TLS, request transmission, response timeout, and interrupted streaming."""
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and len(chain) < 8:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__

    for item in chain:
        if isinstance(item, socket.gaierror):
            return "dns_failure"
        if isinstance(item, ssl.SSLError):
            return "tls_failure"
        if isinstance(item, httpx.ConnectTimeout):
            return "tcp_connection_failure"
        if isinstance(item, (httpx.WriteTimeout, httpx.WriteError)):
            return "request_transmission_failure"
        if isinstance(item, (httpx.ReadTimeout, httpx.PoolTimeout)):
            return "interrupted_response_streaming" if mid_stream else "response_timeout"
        if isinstance(item, (httpx.ReadError, httpx.RemoteProtocolError)):
            return "interrupted_response_streaming"
        if isinstance(item, httpx.ConnectError):
            # Could wrap gaierror/ssl (checked above) or WinError 10060/10061 TCP connect failure
            sub_msg = str(item).lower()
            if "getaddrinfo" in sub_msg or "11003" in sub_msg or "11001" in sub_msg:
                return "dns_failure"
            if "ssl" in sub_msg or "certificate" in sub_msg or "tls" in sub_msg:
                return "tls_failure"
            return "tcp_connection_failure"

    msg = str(exc).lower()
    if "getaddrinfo" in msg or "name or service not known" in msg or "11003" in msg or "11001" in msg:
        return "dns_failure"
    if "ssl" in msg or "certificate" in msg or "tls" in msg:
        return "tls_failure"
    if "10060" in msg or "10061" in msg or "connection refused" in msg or "connection attempt failed" in msg:
        return "tcp_connection_failure"
    if "write" in msg and ("timeout" in msg or "timed out" in msg or "broken pipe" in msg):
        return "request_transmission_failure"
    if mid_stream:
        return "interrupted_response_streaming"
    if "timed out" in msg or "timeout" in msg:
        return "response_timeout"
    return "tcp_connection_failure"


def _classify_transport_error(exc: BaseException) -> tuple[str, str]:
    """Classify low-level network/TLS/DNS exceptions into (request_stage, error_category) without leaking secrets."""
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and len(chain) < 8:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__

    for item in chain:
        if isinstance(item, socket.gaierror):
            if os.name == "nt" and not _windows_systemroot_present():
                return "dns_resolution", "missing_windows_systemroot"
            return "dns_resolution", "dns_resolution_failed"
        if isinstance(item, ssl.SSLError):
            return "tcp_tls_connect", "tls_error"
        if isinstance(item, httpx.TimeoutException):
            return "http_request", "timeout"

    msg = str(exc).lower()
    if "getaddrinfo" in msg or "name or service not known" in msg or "11003" in msg or "11001" in msg:
        if os.name == "nt" and not _windows_systemroot_present():
            return "dns_resolution", "missing_windows_systemroot"
        return "dns_resolution", "dns_resolution_failed"
    if "ssl" in msg or "certificate" in msg or "tls" in msg:
        return "tcp_tls_connect", "tls_error"
    if "timed out" in msg or "timeout" in msg:
        return "http_request", "timeout"
    return "tcp_tls_connect", "connection_error"


class NimRequestDiagnosticsError(RuntimeError):
    """Structured non-sensitive failure carrying failing hostname, request stage, error category, status, latency, request_id, and allowlisted provider error."""

    def __init__(
        self,
        message: str,
        *,
        hostname: str | None,
        request_stage: str,
        error_category: str,
        transport_failure_type: str | None = None,
        http_status: int | None = None,
        latency_ms: float | None = None,
        provider_error: dict[str, Any] | None = None,
        usage_record: "NimUsageRecord | None" = None,
        request_id: str | None = None,
        reserved_tokens: int = 0,
    ) -> None:
        super().__init__(message)
        self.hostname = hostname
        self.request_stage = request_stage
        self.error_category = error_category
        self.transport_failure_type = transport_failure_type
        self.http_status = http_status
        self.latency_ms = latency_ms
        self.provider_error = provider_error
        self.usage_record = usage_record
        self.request_id = request_id or (usage_record.request_id if usage_record is not None else None)
        self.reserved_tokens = reserved_tokens or (usage_record.reserved_tokens if usage_record is not None else 0)


def sanitize_error_text(text: str) -> str:
    """Redact any credential-like substrings or local filesystem paths before logging or returning errors."""
    cleaned = _SECRET_VALUE_RE.sub("[REDACTED_SECRET]", str(text))
    cleaned = _WINDOWS_PATH_RE.sub("[REDACTED_PATH]", cleaned)
    return cleaned[:400]


def extract_safe_provider_error(resp: httpx.Response, *, raw_bytes: bytes | None = None) -> dict[str, Any] | None:
    """Safely extract ONLY allowlisted diagnostic fields from a provider error response body."""
    try:
        body = json.loads(raw_bytes.decode("utf-8")) if raw_bytes is not None else resp.json()
    except Exception:  # noqa: BLE001
        return None

    if not isinstance(body, dict):
        return None

    safe: dict[str, Any] = {}
    for key in ("detail", "title", "type", "code", "status", "message"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            safe[key] = sanitize_error_text(val.strip())[:240]
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            safe[key] = val

    err_obj = body.get("error")
    if isinstance(err_obj, dict):
        nested: dict[str, Any] = {}
        for key in ("message", "type", "code", "param"):
            val = err_obj.get(key)
            if isinstance(val, str) and val.strip():
                nested[key] = sanitize_error_text(val.strip())[:240]
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                nested[key] = val
        if nested:
            safe["error"] = nested
    elif isinstance(err_obj, str) and err_obj.strip():
        safe["error"] = sanitize_error_text(err_obj.strip())[:240]

    return safe or None


def redact_outbound_payload(data: Any) -> Any:
    """Recursively strip sensitive keys, credentials, local file paths, and oversized arrays before external transmission."""
    if isinstance(data, dict):
        sanitized: dict[str, Any] = {}
        for k, v in data.items():
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                continue
            sanitized[ks] = redact_outbound_payload(v)
        return sanitized
    if isinstance(data, list):
        # Prevent accidentally transmitting full raw candle histories or huge trade logs externally
        bounded = data[:25]
        return [redact_outbound_payload(item) for item in bounded]
    if isinstance(data, str):
        val = _SECRET_VALUE_RE.sub("[REDACTED_SECRET]", data)
        val = _WINDOWS_PATH_RE.sub("[LOCAL_ARTIFACT]", val)
        return val[:1000]
    return data


def _extract_json_object(raw_text: str, *, allow_legacy_think_prefix: bool = False) -> dict[str, Any]:
    """Deterministically normalize and parse a JSON object (raw JSON or single complete JSON fence only; zero prose hunting)."""
    res = normalize_json_response(
        raw_text,
        max_bytes=65536,
        max_depth=32,
        allow_legacy_think_prefix=allow_legacy_think_prefix,
    )
    if not res.ok or res.parsed is None:
        raise ValueError(f"{res.classification}: {res.error_detail}")
    return res.parsed


def _compact_json_schema(schema_cls: type[BaseModel]) -> tuple[dict[str, Any], list[str]]:
    """Strip redundant Pydantic title/description boilerplate while preserving all types, enums, and bounds."""
    raw = schema_cls.model_json_schema()
    length_hints: list[str] = []

    def _strip(node: Any, field_name: str | None = None) -> Any:
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                if k in ("title", "description"):
                    continue
                if k == "maxLength" and field_name is not None and isinstance(v, int):
                    comfortable = max(40, int(v * 0.75))
                    length_hints.append(f"{field_name}<={v} (aim <={comfortable} chars)")
                if k == "properties" and isinstance(v, dict):
                    out[k] = {pk: _strip(pv, pk) for pk, pv in v.items()}
                else:
                    out[k] = _strip(v, None)
            return out
        if isinstance(node, list):
            return [_strip(item, None) for item in node]
        return node

    compact = _strip(raw)
    return compact, sorted(length_hints)


@dataclass
class NimUsageRecord:
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    tokens_estimated: bool
    latency_ms: float
    status_code: int
    request_id: str | None = None
    finish_reason: str | None = None
    reserved_tokens: int = 0
    effective_max_tokens: int = 0
    budget_exceeded_reservation: bool = False
    transport: dict[str, Any] | None = None
    timestamp_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class ApiBudgetState:
    max_requests_per_cycle: int = 8
    token_budget_per_cycle: int = 16000
    daily_request_budget: int = 200
    daily_token_budget: int = 250000
    requests_used: int = 0
    requests_attempted: int = 0
    requests_dispatched: int = 0
    requests_confirmed_provider_response: int = 0
    requests_with_authoritative_tokens: int = 0
    requests_unresolved: int = 0
    requests_rejected_before_dispatch: int = 0
    tokens_used: int = 0
    prompt_tokens_used: int = 0
    completion_tokens_used: int = 0
    estimated_tokens_used: bool = False
    rate_limit_hits: int = 0
    retry_attempts: int = 0
    provider_errors: int = 0
    timeout_count: int = 0
    truncated_output_count: int = 0
    invalid_output_count: int = 0
    fallback_count: int = 0
    no_usable_output_count: int = 0
    reserved_tokens_last_call: int = 0
    effective_max_tokens_last_call: int = 0
    budget_violation_detected: bool = False
    budget_violations: list[str] = field(default_factory=list)
    reasoning_control_last_call: dict[str, Any] | None = None

    def remaining_cycle_requests(self) -> int:
        return max(0, self.max_requests_per_cycle - self.requests_used)

    def remaining_cycle_tokens(self) -> int:
        return max(0, self.token_budget_per_cycle - self.tokens_used)

    def hard_budget_maintained(self) -> bool:
        return (not self.budget_violation_detected) and (self.tokens_used <= self.token_budget_per_cycle)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "remaining_cycle_requests": self.remaining_cycle_requests(),
            "remaining_cycle_tokens": self.remaining_cycle_tokens(),
            "hard_budget_maintained": self.hard_budget_maintained(),
            "usage_note": "Token usage is verified from provider response when available, or estimated locally otherwise; not an invoice.",
        }


@dataclass
class NvidiaNimConfig:
    enabled: bool = False
    base_url: str = "https://integrate.api.nvidia.com/v1"
    model: str = DEFAULT_NVIDIA_MODEL
    timeout_seconds: float = 30.0
    request_profile: RequestProfile = RESEARCH
    campaign_deadline_monotonic: float | None = None
    cancel_event: Any = None
    stream: bool = False
    allow_live_streaming: bool = False
    experiment_deadline_seconds: float | None = None
    max_retries: int = 3
    backoff_base_seconds: float = 0.5
    min_request_interval_seconds: float = 0.5
    allow_external_transmission: bool = False
    max_requests_per_cycle: int = 8
    token_budget_per_cycle: int = 16000
    daily_request_budget: int = 200
    daily_token_budget: int = 250000
    max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS
    min_completion_tokens: int = MIN_STRUCTURED_COMPLETION_TOKENS
    reasoning_mode: str = "auto"
    reasoning_budget_tokens: int | None = None
    allow_custom_models: bool = True
    structured_output_mode: str = "prompt_only"
    separate_validation_from_transport_accounting: bool = False
    allow_markdown_json_fence: bool = True

    @classmethod
    def from_env(
        cls,
        *,
        allow_external_transmission: bool = False,
        model_override: str | None = None,
        max_requests_per_cycle: int | None = None,
        token_budget_per_cycle: int | None = None,
        max_completion_tokens: int | None = None,
        reasoning_mode: str | None = None,
        reasoning_budget_tokens: int | None = None,
    ) -> "NvidiaNimConfig":
        enabled_env = os.environ.get("NVIDIA_NIM_ENABLED", "false").strip().lower() in ("1", "true", "yes")
        provider_env = os.environ.get("CONFLUENCE_AI_PROVIDER", "local").strip().lower()
        effective_enabled = enabled_env or provider_env == "nvidia_nim"

        raw_model = (model_override or os.environ.get("NVIDIA_NIM_MODEL") or DEFAULT_NVIDIA_MODEL).strip()
        raw_max_comp = (
            max_completion_tokens
            if max_completion_tokens is not None
            else int(os.environ.get("NVIDIA_NIM_MAX_COMPLETION_TOKENS", str(DEFAULT_MAX_COMPLETION_TOKENS)))
        )
        raw_reasoning_mode = (reasoning_mode or os.environ.get("NVIDIA_NIM_REASONING_MODE") or "auto").strip().lower()
        env_rb = os.environ.get("NVIDIA_NIM_REASONING_BUDGET_TOKENS", "").strip()
        resolved_rb = reasoning_budget_tokens if reasoning_budget_tokens is not None else (int(env_rb) if env_rb.isdigit() else None)
        return cls(
            enabled=effective_enabled,
            base_url=normalize_nim_base_url(
                os.environ.get("NVIDIA_NIM_BASE_URL", "https://integrate.api.nvidia.com/v1")
            ),
            model=raw_model,
            timeout_seconds=float(os.environ.get("NVIDIA_NIM_TIMEOUT_SECONDS", "30")),
            max_retries=int(os.environ.get("NVIDIA_NIM_MAX_RETRIES", "3")),
            allow_external_transmission=allow_external_transmission,
            max_requests_per_cycle=max_requests_per_cycle or int(os.environ.get("NVIDIA_NIM_MAX_REQUESTS_CYCLE", "8")),
            token_budget_per_cycle=token_budget_per_cycle or int(os.environ.get("NVIDIA_NIM_TOKEN_BUDGET_CYCLE", "16000")),
            daily_request_budget=int(os.environ.get("NVIDIA_NIM_DAILY_REQUEST_BUDGET", "200")),
            daily_token_budget=int(os.environ.get("NVIDIA_NIM_DAILY_TOKEN_BUDGET", "250000")),
            max_completion_tokens=max(MIN_STRUCTURED_COMPLETION_TOKENS, min(int(raw_max_comp), 4096)),
            reasoning_mode=raw_reasoning_mode,
            reasoning_budget_tokens=resolved_rb,
        )


@dataclass
class StructuredCompletionOutcome:
    payload: dict[str, Any]
    requested_provider: str
    provider_mode: str
    requested_model: str
    model_used: str
    execution_outcome: AgentExecutionOutcome
    finish_reason: str | None
    schema_validation_passed: bool
    used_fallback: bool
    fallback_category: str | None
    fallback_reason: str | None
    latency_ms: float
    reserved_tokens: int
    effective_max_tokens: int
    prompt_tokens: int
    completion_tokens: int
    tokens_used: int
    request_id: str | None = None
    external_request_state: ExternalRequestState = "not_attempted"
    http_status: int | None = None
    failure_category: str | None = None
    usage_accounting_basis: str | None = None


class NvidiaNimProvider:
    """Secure NVIDIA NIM chat-completions client with budgets, telemetry, validation, and honest fallback."""

    TELEMETRY_REL_PATH = Path("logs/nim_usage_telemetry.json")

    def __init__(
        self,
        config: NvidiaNimConfig | None = None,
        *,
        http_client: httpx.Client | None = None,
        storage: ResearchStorage | None = None,
        rng_seed: int = 42,
        budget_ledger: SharedBudgetLedger | None = None,
        budget_job_id: str | None = None,
        budget_source: str = "manual_lab",
        grant_store: ExternalGrantStore | None = None,
        grant_id: str | None = None,
        grant_job_id: str | None = None,
        grant_config_fingerprint: str | None = None,
        grant_dataset_sha256: str | None = None,
    ) -> None:
        self.config = config or NvidiaNimConfig.from_env(allow_external_transmission=False)
        self._client = http_client
        self._storage = storage
        self._rng = random.Random(rng_seed)
        self._budget_ledger = budget_ledger
        self._budget_job_id = budget_job_id
        self._budget_source = budget_source
        self._grant_store = grant_store
        self._grant_id = grant_id
        self._grant_job_id = grant_job_id
        self._grant_config_fingerprint = grant_config_fingerprint
        self._grant_dataset_sha256 = grant_dataset_sha256
        self._cycle_budget_planner: CycleTokenBudgetPlanner | None = None
        self._last_request_monotonic: float = 0.0
        self._cycle_deadline_monotonic: float | None = (
            time.monotonic() + float(self.config.experiment_deadline_seconds)
            if self.config.experiment_deadline_seconds is not None and self.config.experiment_deadline_seconds > 0
            else None
        )
        self.usage_log: list[NimUsageRecord] = []
        self.budget = ApiBudgetState(
            max_requests_per_cycle=self.config.max_requests_per_cycle,
            token_budget_per_cycle=self.config.token_budget_per_cycle,
            daily_request_budget=self.config.daily_request_budget,
            daily_token_budget=self.config.daily_token_budget,
        )

    def set_experiment_deadline(self, deadline_seconds: float | None) -> None:
        """Start or clear a bounded wall-clock deadline covering an entire multi-agent experiment cycle."""
        if deadline_seconds is None or deadline_seconds <= 0:
            self._cycle_deadline_monotonic = None
        else:
            self._cycle_deadline_monotonic = time.monotonic() + float(deadline_seconds)

    def set_cycle_budget_planner(self, planner: CycleTokenBudgetPlanner | None) -> None:
        """Attach or clear a deterministic V1.5.2 cycle-wide adaptive token budget planner."""
        self._cycle_budget_planner = planner

    def get_cycle_budget_planner(self) -> CycleTokenBudgetPlanner | None:
        return self._cycle_budget_planner

    def remaining_deadline_seconds(self) -> float | None:
        if self._cycle_deadline_monotonic is None:
            return None
        return max(0.0, self._cycle_deadline_monotonic - time.monotonic())

    def _api_key(self) -> str | None:
        if self._grant_store is not None and self._mock_transport():
            return "offline-fixture-only"
        key = os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
        return key or None

    def has_api_key(self) -> bool:
        if self._api_key() is not None:
            return True
        return os.environ.get("NVIDIA_NIM_API_KEY_CONFIGURED", "false").strip().lower() == "true"

    def validate_model_name(self, model: str | None = None) -> tuple[bool, str | None]:
        candidate = (model or self.config.model).strip()
        if not candidate or not _MODEL_ID_RE.match(candidate):
            return False, f"Invalid NVIDIA NIM model identifier [{candidate}]. Expected 'org/model-name'."
        if not self.config.allow_custom_models and candidate not in SUPPORTED_NVIDIA_MODELS:
            return False, f"Model [{candidate}] is not in approved catalog: {', '.join(SUPPORTED_NVIDIA_MODELS)}"
        return True, None

    def _normalized_base_url(self) -> str:
        return normalize_nim_base_url(self.config.base_url)

    def _safe_diagnostics(
        self,
        *,
        request_stage: str,
        error_category: str,
        http_status: int | None = None,
        endpoint_path: str | None = None,
    ) -> dict[str, Any]:
        base = self._normalized_base_url()
        parsed = urlparse(base)
        default_ep = f"{parsed.path.rstrip('/')}/chat/completions" if parsed.path else "/chat/completions"
        return {
            "hostname": parsed.hostname,
            "scheme": parsed.scheme,
            "endpoint_path": endpoint_path or default_ep,
            "http_status": http_status,
            "request_stage": request_stage,
            "error_category": error_category,
            "windows_systemroot_present": _windows_systemroot_present(),
            "proxy_env_detected": _proxy_env_detected(),
            "tls_verify_enabled": True,
        }

    def validate_local_config(self, model: str | None = None) -> dict[str, Any]:
        errors: list[str] = []
        base = self._normalized_base_url()
        parsed = urlparse(base)
        if parsed.scheme not in ("https",) and not (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"):
            errors.append("NVIDIA_NIM_BASE_URL must use HTTPS.")
        if not parsed.hostname:
            errors.append("NVIDIA_NIM_BASE_URL is missing a valid hostname.")
        model_ok, model_err = self.validate_model_name(model)
        if not model_ok and model_err:
            errors.append(model_err)
        key_present = self.has_api_key()
        if not key_present:
            errors.append("NVIDIA_NIM_API_KEY is not configured in server environment.")
        return {
            "valid": len(errors) == 0,
            "api_key_configured": key_present,
            "base_url": base,
            "hostname": parsed.hostname,
            "model": (model or self.config.model).strip(),
            "enabled": self.config.enabled,
            "errors": errors,
        }

    def _mock_transport(self) -> bool:
        # Existing offline fixtures inject a client with a mock transport for every URL.
        client = self._client
        return (
            type(client) is httpx.Client
            and type(client._transport) is httpx.MockTransport
            and all(value is None or type(value) is httpx.MockTransport
                    for value in client._mounts.values())
        )

    def _require_scoped_dispatch(
        self,
        model: str,
        tokens: int = 1,
        *,
        request_category: ExternalRequestCategory = ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
    ) -> Any:
        # Pure legacy offline mock unit tests inject MockTransport without any grant store or grant_id.
        # Real HTTP clients (not _mock_transport) and any grant-bound provider ALWAYS enforce full scoped validation.
        if (
            self._mock_transport()
            and self._grant_store is None
            and self._grant_id is None
        ):
            return None
        if (
            (self._client is not None and not self._mock_transport())
            or not self.config.enabled
            or not self.config.allow_external_transmission
            or not self._grant_store
            or not self._grant_id
            or not self._budget_ledger
            or not self._grant_job_id
            or self._budget_job_id != self._grant_job_id
            or not self._grant_config_fingerprint
            or not self._grant_dataset_sha256
            or self._grant_store.storage.root != self._budget_ledger.storage.root
            or self._budget_source != "background_worker"
        ):
            raise ExternalGrantError("External dispatch requires a scoped worker grant and reservation")

        is_catalog = request_category is ExternalRequestCategory.CATALOG_DISCOVERY
        grant = self._grant_store.validate_grant(
            grant_id=self._grant_id,
            job_id=self._grant_job_id,
            model=model,
            dataset_sha256=self._grant_dataset_sha256,
            config_fingerprint=self._grant_config_fingerprint,
            require_remaining_requests=1,
            require_remaining_tokens=0 if is_catalog else tokens,
            request_category=request_category,
        )
        if is_catalog:
            if (
                grant.grant_schema_version != GRANT_SCHEMA_V2
                or int(grant.max_catalog_requests) > 1
                or grant.effective_max_total_http_requests > 6
            ):
                raise ExternalGrantError("Catalog discovery requires a valid V2 grant with bounded catalog/total HTTP limits")
        else:
            if grant.effective_max_inference_requests > 5 or grant.effective_max_total_http_requests > 6:
                raise ExternalGrantError("Inference grant exceeds approved per-job request ceiling")

        snapshot = self._budget_ledger.snapshot()
        if (
            not grant.ever_started
            or grant.max_tokens > 12000
            or not snapshot["healthy"]
            or snapshot["emergency_stop"]
            or snapshot["active_reservations_count"] != 1
            or snapshot["policy"]["max_concurrent_experiments"] != 1
            or snapshot["policy"]["daily_token_limit"] > 60000
            or snapshot["policy"]["daily_api_request_limit"] > 50
            or snapshot["policy"]["automatic_external_retries"] != 0
            or snapshot["global_concurrency"]["active_executions"][0]["source"] != "background_worker"
            or snapshot["global_concurrency"]["active_executions"][0]["job_id"] != self._grant_job_id
        ):
            raise ExternalGrantError("Inactive grant or mismatched reservation")

        from agents.worker import BackgroundResearchWorker, _job_config_dict
        from agents.external_grants import compute_job_config_fingerprint

        worker = BackgroundResearchWorker(self._grant_store.storage)
        matches = [job for job in worker.load_queue() if job.job_id == self._grant_job_id]
        if len(matches) != 1:
            raise ExternalGrantError("Expected exactly one running job")
        job = matches[0]
        if (
            job.status != "running"
            or job.grant_id != grant.grant_id
            or job.unlock_final_holdout
            or job.requested_provider != "nvidia_nim"
            or job.config_fingerprint != grant.config_fingerprint
            or compute_job_config_fingerprint(_job_config_dict(job)) != grant.config_fingerprint
            or job.dataset_sha256 != grant.authorized_dataset_sha256
            or job.evaluation_manifest_fingerprint != grant.authorized_evaluation_manifest_fingerprint
            or job.eligible_subset_fingerprint != grant.authorized_eligible_subset_fingerprint
            or job.end_utc != grant.authorized_end_utc
            or self.config.reasoning_mode != job.reasoning_mode
            or self.config.max_requests_per_cycle > job.max_requests
            or self.config.token_budget_per_cycle > job.token_budget
        ):
            raise ExternalGrantError("Running job differs from the scoped grant")
        if grant.grant_schema_version == GRANT_SCHEMA_V2:
            if self.config.request_profile.absolute > job.timeout_seconds:
                raise ExternalGrantError("Request deadline exceeds job allowance")
            if job.started_at_utc:
                started = datetime.fromisoformat(job.started_at_utc)
                job_end = time.monotonic() + job.deadline_seconds - (datetime.now(timezone.utc)-started).total_seconds()
                if self._cycle_deadline_monotonic is None or self._cycle_deadline_monotonic>job_end:
                    self._cycle_deadline_monotonic=job_end
        return grant

    def is_available(self) -> bool:
        return bool(
            self.config.enabled
            and self.config.allow_external_transmission
            and (self._mock_transport() or bool(self._grant_store and self._grant_id and self._budget_ledger))
            and self.has_api_key()
            and self.validate_model_name()[0]
        )

    def _read_daily_totals(self) -> tuple[int, int]:
        if self._storage is None:
            return 0, 0
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = self._storage.resolve_safe_path(self.TELEMETRY_REL_PATH)
        if not path.is_file():
            return 0, 0
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            day_rec = doc.get("days", {}).get(today, {})
            return int(day_rec.get("requests", 0)), int(day_rec.get("tokens", 0))
        except Exception:  # noqa: BLE001
            return 0, 0

    def _record_daily_telemetry(
        self,
        *,
        requests_delta: int,
        tokens_delta: int,
        rate_limited: bool,
        error: bool,
        http_status: int | None = None,
        error_category: str | None = None,
        latency_ms: float | None = None,
    ) -> None:
        if self._storage is None:
            return
        self._storage.ensure_structure()
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = self._storage.resolve_safe_path(self.TELEMETRY_REL_PATH)
        doc: dict[str, Any] = {"days": {}}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("days"), dict):
                    doc = loaded
            except Exception:  # noqa: BLE001
                doc = {"days": {}}

        day = doc["days"].get(today, {"requests": 0, "tokens": 0, "rate_limits": 0, "errors": 0})
        day["requests"] = int(day.get("requests", 0)) + requests_delta
        day["tokens"] = int(day.get("tokens", 0)) + tokens_delta
        if rate_limited:
            day["rate_limits"] = int(day.get("rate_limits", 0)) + 1
        if error:
            day["errors"] = int(day.get("errors", 0)) + 1
        if http_status is not None:
            day["last_http_status"] = int(http_status)
        if error_category is not None:
            day["last_error_category"] = str(error_category)
        if latency_ms is not None:
            day["last_latency_ms"] = round(float(latency_ms), 2)
        day["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        doc["days"][today] = day
        self._storage.atomic_write_json(self.TELEMETRY_REL_PATH, doc, overwrite=True)

    def _reserve_token_budget(
        self,
        *,
        system_prompt: str | None,
        user_prompt: str,
        requested_max_tokens: int,
        min_completion_tokens: int | None = None,
        model: str | None = None,
        agent_role: str | None = None,
        round_number: int = 1,
        schema_overhead_tokens: int = 0,
    ) -> tuple[int, int, int]:
        """Hard pre-call token-budget reservation with fail-closed ledger, emergency-stop, and grant enforcement.

        Returns (est_prompt_tokens, effective_max_tokens, reserved_total_tokens) guaranteed <= remaining budget.
        Raises CorruptedBudgetLedgerError / EmergencyStopActiveError / ExternalGrantError / ProviderBudgetExhaustedError
        before making any HTTP call when safety gates or budgets forbid execution.
        """
        if self.budget.budget_violation_detected:
            raise ProviderBudgetExhaustedError(
                "Subsequent NVIDIA NIM calls halted after prior provider usage exceeded reserved token budget."
            )

        active_ledger = self._budget_ledger
        if active_ledger is None and self._storage is not None:
            ledger_path = self._storage.resolve_safe_path(Path("checkpoints/shared_budget_ledger.json"))
            if ledger_path.is_file():
                active_ledger = SharedBudgetLedger(self._storage)

        ledger_snap: dict[str, Any] | None = None
        if active_ledger is not None:
            ledger_snap = active_ledger.snapshot()
            if ledger_snap.get("corrupted"):
                raise CorruptedBudgetLedgerError(
                    str(ledger_snap.get("error") or "Shared budget ledger is corrupted; failing closed.")
                )
            if ledger_snap.get("emergency_stop"):
                raise EmergencyStopActiveError(
                    f"Emergency stop is active: {ledger_snap.get('emergency_stop_reason') or 'operator halt'}."
                )

        if self.budget.requests_used >= self.budget.max_requests_per_cycle:
            raise ProviderBudgetExhaustedError(
                f"Cycle API request budget exhausted ({self.budget.requests_used}/{self.budget.max_requests_per_cycle})."
            )
        if self.budget.tokens_used >= self.budget.token_budget_per_cycle:
            raise ProviderBudgetExhaustedError(
                f"Cycle token budget exhausted ({self.budget.tokens_used}/{self.budget.token_budget_per_cycle})."
            )

        daily_reqs, daily_tokens = self._read_daily_totals()
        remaining_daily = self.budget.daily_token_budget - daily_tokens
        if ledger_snap is not None and ledger_snap.get("healthy"):
            acct = ledger_snap["accounting"]
            daily_reqs = max(daily_reqs, int(acct["confirmed_requests"]) + int(acct["unresolved_requests"]))
            daily_tokens = max(daily_tokens, int(acct["confirmed_tokens"]) + int(acct["unresolved_tokens"]))
            ledger_daily_req_limit = min(self.budget.daily_request_budget, int(acct["daily_api_request_limit"]))
            ledger_daily_tok_limit = min(self.budget.daily_token_budget, int(acct["daily_token_limit"]))
            if daily_reqs >= ledger_daily_req_limit:
                raise ProviderBudgetExhaustedError(
                    f"Daily API request budget exhausted ({daily_reqs}/{ledger_daily_req_limit}, "
                    f"unresolved={acct['unresolved_requests']})."
                )
            if daily_tokens >= ledger_daily_tok_limit:
                raise ProviderBudgetExhaustedError(
                    f"Daily token budget exhausted ({daily_tokens}/{ledger_daily_tok_limit}, "
                    f"unresolved={acct['unresolved_tokens']})."
                )
            remaining_daily = min(
                self.budget.daily_token_budget - daily_tokens,
                ledger_daily_tok_limit - daily_tokens,
            )
        else:
            if daily_reqs >= self.budget.daily_request_budget:
                raise ProviderBudgetExhaustedError(
                    f"Daily API request budget exhausted ({daily_reqs}/{self.budget.daily_request_budget})."
                )
            if daily_tokens >= self.budget.daily_token_budget:
                raise ProviderBudgetExhaustedError(
                    f"Daily token budget exhausted ({daily_tokens}/{self.budget.daily_token_budget})."
                )
            remaining_daily = self.budget.daily_token_budget - daily_tokens

        remaining_cycle = self.budget.token_budget_per_cycle - self.budget.tokens_used
        remaining = min(remaining_cycle, remaining_daily)

        # If a single-job external grant is bound, also bound completion allowance by remaining grant tokens
        # and strictly validate the grant immediately before dispatching ANY external request (Checkpoint 5).
        target_model = (model or self.config.model).strip()
        grant_remaining_tokens: int | None = None
        if self._grant_store is not None or self._grant_id is not None:
            if self._grant_store is None:
                raise ExternalGrantError("grant_id configured without ExternalGrantStore; failing closed.")
            grant_pre = self._grant_store.validate_grant(
                grant_id=self._grant_id,
                job_id=self._grant_job_id or self._budget_job_id or "",
                config_fingerprint=self._grant_config_fingerprint or "",
                model=target_model,
                dataset_sha256=self._grant_dataset_sha256,
                provider="nvidia_nim",
                require_remaining_requests=1,
                require_remaining_tokens=1,
            )
            grant_remaining_tokens = max(0, grant_pre.max_tokens - grant_pre.consumed_tokens)
            remaining = min(remaining, grant_remaining_tokens)

        scoped = self._grant_store is not None and grant_pre.grant_schema_version == GRANT_SCHEMA_V2
        if scoped and agent_role is not None and self.config.request_profile != MINIMAL:
            est_prompt = estimate_input_for_model(
                system_prompt, user_prompt, model=target_model
            ).input_reservation_upper_bound
        elif scoped:
            est_prompt = estimate_input(system_prompt, user_prompt)
        else:
            est_prompt = estimate_prompt_tokens(system_prompt, user_prompt)
        if schema_overhead_tokens > 0:
            est_prompt += int(schema_overhead_tokens)
        if scoped:
            requested_max_tokens = min(requested_max_tokens, self.config.request_profile.output)
            if agent_role is not None:
                if agent_role not in ROLE_LIMITS:
                    raise ProviderBudgetExhaustedError("Unknown research role")
                remaining = min(remaining, ROLE_LIMITS[agent_role])
        min_comp = min(
            requested_max_tokens,
            min_completion_tokens if min_completion_tokens is not None else self.config.min_completion_tokens,
        )

        # V1.5.2 Cycle-Wide Adaptive Token Budget Planner (preserves downstream/Coordinator capacity!)
        if self._cycle_budget_planner is not None and agent_role is not None:
            decision = self._cycle_budget_planner.allocate_for_agent(
                role=agent_role,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                current_cycle_tokens_used=self.budget.tokens_used,
                current_daily_remaining_tokens=remaining_daily,
                current_grant_remaining_tokens=grant_remaining_tokens,
                round_number=round_number,
            )
            if not decision.allowed:
                if self._grant_store is not None and self._grant_id is not None:
                    self._grant_store.revoke_grant(self._grant_id, reason="grant_or_cycle_token_budget_exhausted")
                raise ProviderBudgetExhaustedError(
                    decision.reason
                    or f"Cycle budget planner rejected [{agent_role}] to protect remaining cycle/Coordinator capacity."
                )
            est_prompt = max(est_prompt, decision.estimated_input_tokens)
            effective_max_tokens = min(int(requested_max_tokens), int(decision.completion_allowance))
            reserved_total = est_input_res = est_prompt + effective_max_tokens
            _ = est_input_res
        else:
            available_for_completion = remaining - est_prompt
            if available_for_completion < min_comp:
                if self._grant_store is not None and self._grant_id is not None:
                    self._grant_store.revoke_grant(self._grant_id, reason="grant_or_cycle_token_budget_exhausted")
                raise ProviderBudgetExhaustedError(
                    f"Insufficient remaining token budget ({remaining} remaining; need >= {est_prompt} est. prompt + "
                    f"{min_comp} min completion tokens = {est_prompt + min_comp})."
                )
            effective_max_tokens = min(int(requested_max_tokens), int(available_for_completion))
            reserved_total = est_prompt + effective_max_tokens

        if self._grant_store is not None and self._grant_id is not None:
            self._grant_store.validate_grant(
                grant_id=self._grant_id,
                job_id=self._grant_job_id or self._budget_job_id or "",
                config_fingerprint=self._grant_config_fingerprint or "",
                model=target_model,
                dataset_sha256=self._grant_dataset_sha256,
                provider="nvidia_nim",
                require_remaining_requests=1,
                require_remaining_tokens=reserved_total,
            )

        if reserved_total > remaining or effective_max_tokens < min_comp:
            raise ProviderBudgetExhaustedError("Insufficient scoped input and output allowance")
        self.budget.reserved_tokens_last_call = reserved_total
        self.budget.effective_max_tokens_last_call = effective_max_tokens
        return est_prompt, effective_max_tokens, reserved_total

    def _post_chat_completion(
        self,
        *,
        system_prompt: str | None,
        user_prompt: str,
        model: str,
        max_tokens: int = 800,
        max_attempts_override: int | None = None,
        apply_reasoning_control: bool = False,
        min_completion_tokens: int | None = None,
        agent_role: str | None = None,
        round_number: int = 1,
        response_format: dict[str, Any] | None = None,
        schema_overhead_tokens: int = 0,
    ) -> tuple[str, NimUsageRecord]:
        self._require_scoped_dispatch(model)
        api_key = self._api_key()
        if api_key is None:
            raise RuntimeError("NVIDIA_NIM_API_KEY is not configured.")

        rf_schema_bytes = 0
        rf_schema_sha256: str | None = None
        rf_type: str | None = None
        if response_format is not None:
            if not isinstance(response_format, dict) or response_format.get("type") not in ("json_schema", "json_object"):
                raise ValueError(
                    "response_format must use OpenAI-compatible {'type': 'json_schema', 'json_schema': {...}} "
                    "or {'type': 'json_object'}."
                )
            rf_type = str(response_format.get("type"))
            if rf_type == "json_schema":
                js_block = response_format.get("json_schema")
                if not isinstance(js_block, dict) or not isinstance(js_block.get("schema"), dict) or not js_block["schema"]:
                    raise ValueError("response_format.json_schema.schema must be a non-empty JSON Schema object.")
                sch_chk = validate_provider_json_schema(js_block["schema"])
                if not sch_chk["valid"]:
                    raise ValueError(f"Invalid provider JSON Schema rejected fail-closed: {sch_chk['errors']}")
            else:
                if set(response_format.keys()) != {"type"}:
                    raise ValueError("response_format type='json_object' forbids extraneous keys.")
            rf_raw = json.dumps(response_format, sort_keys=True, separators=(",", ":")).encode("utf-8")
            rf_schema_bytes = len(rf_raw)
            import hashlib as _hl

            rf_schema_sha256 = _hl.sha256(rf_raw).hexdigest()

        _, effective_max_tokens, reserved_total = self._reserve_token_budget(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            requested_max_tokens=max_tokens,
            min_completion_tokens=min_completion_tokens,
            model=model,
            agent_role=agent_role,
            round_number=round_number,
            schema_overhead_tokens=int(schema_overhead_tokens),
        )

        remaining_deadline = self.remaining_deadline_seconds()
        if remaining_deadline is not None and remaining_deadline <= 1.0:
            raise ExperimentDeadlineExceededError(
                "Bounded experiment wall-clock deadline reached before starting NVIDIA NIM request."
            )

        effective_timeout = (
            min(float(self.config.timeout_seconds), max(1.0, remaining_deadline))
            if remaining_deadline is not None
            else float(self.config.timeout_seconds)
        )

        encoded_size = len(((system_prompt or "") + user_prompt).encode("utf-8"))
        if encoded_size > _MAX_OUTBOUND_BYTES:
            raise ValueError(
                f"Outbound prompt size ({encoded_size} bytes) exceeds safe minimized context limit ({_MAX_OUTBOUND_BYTES} bytes)."
            )

        elapsed = time.monotonic() - self._last_request_monotonic
        if self._last_request_monotonic > 0 and elapsed < self.config.min_request_interval_seconds:
            time.sleep(self.config.min_request_interval_seconds - elapsed)

        base = self._normalized_base_url()
        validated_ep = validate_and_normalize_external_endpoint(
            base_url=base,
            category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
            method="POST",
            allow_mock_local_http=self._mock_transport(),
        )
        parsed = urlparse(validated_ep.normalized_url)
        url = validated_ep.normalized_url
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        messages: list[dict[str, str]] = []
        if system_prompt is not None and system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0.1,
            "max_tokens": effective_max_tokens,
            "stream": False,
            "messages": messages,
        }
        if apply_reasoning_control:
            extra_reasoning, reasoning_meta = resolve_reasoning_control(
                model=model,
                mode=self.config.reasoning_mode,
                reasoning_budget_tokens=self.config.reasoning_budget_tokens,
                effective_max_tokens=effective_max_tokens,
            )
            payload.update(extra_reasoning)
            self.budget.reasoning_control_last_call = reasoning_meta

        own_client = self._client is None
        client = self._client or httpx.Client(timeout=effective_timeout, verify=True, follow_redirects=False)
        last_error_msg = "Unknown provider error"
        last_stage = "http_request"
        last_category = "connection_error"
        last_http_status: int | None = None
        last_latency_ms: float | None = None
        attempts = max(1, max_attempts_override if max_attempts_override is not None else self.config.max_retries)
        if not self._mock_transport() or self._grant_store is not None:
            attempts = 1

        try:
            for attempt in range(attempts):
                if attempt > 0 and self._grant_store is not None and self._grant_id is not None:
                    self._grant_store.validate_grant(
                        grant_id=self._grant_id,
                        job_id=self._grant_job_id or self._budget_job_id or "",
                        config_fingerprint=self._grant_config_fingerprint or "",
                        model=model,
                        dataset_sha256=self._grant_dataset_sha256,
                        provider="nvidia_nim",
                        require_remaining_requests=1,
                        require_remaining_tokens=reserved_total,
                    )

                request_id = f"req-{uuid.uuid4().hex[:12]}"
                active_grant = self._require_scoped_dispatch(
                    model, reserved_total, request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE
                )
                is_v2_grant = bool(active_grant is not None and active_grant.grant_schema_version == GRANT_SCHEMA_V2)
                bounded = None
                if is_v2_grant:
                    profile = self.config.request_profile
                    model_caps = get_model_capabilities(model)
                    if self.config.stream:
                        if model_caps is None:
                            raise ExternalGrantError("Streaming capability unverified for live model")
                        if (not self._mock_transport()) and (
                            not self.config.allow_live_streaming
                            or profile not in (STREAMING_DIAGNOSTIC, STREAMING_RESEARCH)
                        ):
                            raise ExternalGrantError(
                                "Live streaming requires explicit allow_live_streaming with STREAMING_DIAGNOSTIC or STREAMING_RESEARCH profile"
                            )
                        # Unverified models may access ONLY explicitly authorized STREAMING_DIAGNOSTIC operations,
                        # NEVER live production STREAMING_RESEARCH workflows!
                        if (not self._mock_transport()) and profile == STREAMING_RESEARCH:
                            if self._storage is None:
                                raise ExternalGrantError(
                                    "Live STREAMING_RESEARCH requires storage access to verify the model-isolated marker"
                                )
                            marker_check = verify_model_streaming_marker(
                                self._storage,
                                model=model,
                                provider="nvidia_nim",
                                endpoint=url,
                            )
                            if not marker_check["valid"]:
                                raise ExternalGrantError(
                                    f"Live STREAMING_RESEARCH blocked for unverified model [{model}]: {marker_check['reason']}"
                                )
                            if response_format is not None:
                                exp_so_mode = (
                                    RESPONSE_MODE_JSON_OBJECT_COMPACT
                                    if rf_type == "json_object"
                                    else RESPONSE_MODE_JSON_SCHEMA_STRICT
                                )
                                so_check = verify_model_structured_output_marker(
                                    self._storage,
                                    model=model,
                                    provider="nvidia_nim",
                                    endpoint=url,
                                    expected_structured_output_mode=exp_so_mode,
                                )
                                if not so_check["valid"]:
                                    raise ExternalGrantError(
                                        f"Live structured {rf_type} blocked for [{model}] without mode-specific marker ({exp_so_mode}): {so_check['reason']}"
                                    )
                    if response_format is not None:
                        doc_caps = (
                            model_caps.get("documented_capabilities")
                            if isinstance(model_caps, dict) and isinstance(model_caps.get("documented_capabilities"), dict)
                            else {}
                        )
                        cap_key = "response_format_json_object" if rf_type == "json_object" else "response_format_json_schema"
                        if not doc_caps.get(cap_key, False):
                            raise ExternalGrantError(
                                f"Structured response_format {rf_type} is unsupported for model [{model}] (no silent downgrade)."
                            )
                        payload["response_format"] = response_format
                    if profile not in APPROVED_CHAT_PROFILES:
                        raise ExternalGrantError("Unapproved transport profile")
                    if profile == MINIMAL and (active_grant.max_tokens>512 or active_grant.effective_max_inference_requests!=1 or active_grant.effective_max_total_http_requests>2 or
                            (datetime.fromisoformat(active_grant.expires_at_utc)-datetime.fromisoformat(active_grant.issued_at_utc)).total_seconds()>180):
                        raise ExternalGrantError("Minimal profile requires a single-request grant")
                    if profile == STREAMING_DIAGNOSTIC and (
                        active_grant.max_tokens > 2500
                        or active_grant.effective_max_inference_requests != 1
                        or active_grant.effective_max_total_http_requests > 2
                    ):
                        raise ExternalGrantError("Streaming diagnostic profile requires a single-inference grant <= 2,500 tokens")
                    if model_caps is not None:
                        rmode = (self.config.reasoning_mode or "auto").strip().lower()
                        if rmode in {"auto", "disable_thinking", "disabled", "off"}:
                            payload.update(model_caps["reasoning"])
                        elif rmode == "reasoning_budget":
                            if model.strip().lower() not in DOCUMENTED_REASONING_BUDGET_MODELS:
                                raise ExternalGrantError("Unapproved reasoning mode for model")
                            if self.config.reasoning_budget_tokens is None or int(self.config.reasoning_budget_tokens) < 64:
                                raise ExternalGrantError("reasoning_budget requires integer >= 64")
                            bounded_rb = min(int(self.config.reasoning_budget_tokens), max(64, effective_max_tokens - 64))
                            payload["reasoning_budget"] = bounded_rb
                        else:
                            raise ExternalGrantError("Unapproved reasoning mode")
                    if self.config.stream:
                        payload.update(stream=True,stream_options={"include_usage":True})

                    def _check_grant_not_revoked() -> None:
                        if self._grant_store is None or self._grant_id is None:
                            return
                        cur_g = self._grant_store.get_grant(self._grant_id)
                        if cur_g is None or cur_g.status not in ("active", "issued", "in_progress"):
                            raise Incomplete("grant_revoked_mid_stream")

                    bounded = BoundedResponse(
                        profile,
                        active_grant.expires_at_utc,
                        self._cycle_deadline_monotonic,
                        self.config.campaign_deadline_monotonic,
                        self.config.cancel_event,
                        self.config.stream,
                        effective_max_tokens,
                        expected_model=model,
                        grant_check=_check_grant_not_revoked,
                        allow_markdown_json_fence=self.config.allow_markdown_json_fence,
                        defer_structured_json_validation=self.config.separate_validation_from_transport_accounting,
                        reservation_time_utc=datetime.now(timezone.utc).isoformat(),
                    )
                    if response_format is not None:
                        bounded.trace.update(
                            response_format_type=rf_type or "json_schema",
                            response_format_schema_bytes=rf_schema_bytes,
                            response_format_schema_sha256=rf_schema_sha256,
                            schema_overhead_tokens=int(schema_overhead_tokens),
                        )
                    try:
                        bounded.check()
                    except Incomplete as exc:
                        self._grant_store.revoke_grant(self._grant_id, reason=exc.reason)
                        raise
                elif self.config.stream:
                    raise ExternalGrantError("Streaming requires a scoped V2 grant")
                ledger_request_open = False
                if self._budget_ledger is not None:
                    self._budget_ledger.begin_external_request(
                        request_id=request_id,
                        job_id=self._budget_job_id or self._grant_job_id or "direct",
                        source=self._budget_source,
                        reserved_tokens=reserved_total,
                        model=model,
                        grant_id=self._grant_id,
                        request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
                        http_method="POST",
                        endpoint_path=validated_ep.path,
                        enforce_v2_caps=is_v2_grant,
                        agent_role=agent_role if is_v2_grant else None,
                        max_catalog_requests_for_job=(int(active_grant.max_catalog_requests) if is_v2_grant else None),
                        max_inference_requests_for_job=(active_grant.effective_max_inference_requests if is_v2_grant else None),
                        max_total_http_requests_for_job=(active_grant.effective_max_total_http_requests if is_v2_grant else None),
                    )
                    if bounded:
                        try:
                            bounded.check()
                        except Incomplete as exc:
                            self._budget_ledger.mark_request_failed_before_dispatch(request_id=request_id, reason=exc.reason)
                            self._grant_store.revoke_grant(self._grant_id, reason=exc.reason)
                            raise
                    if not self._budget_ledger.mark_request_dispatched(request_id=request_id)["updated"]:
                        raise ExternalGrantError("Dispatch reservation no longer active")
                    ledger_request_open = True
                    if bounded:
                        bounded.trace["states"].extend(["RESERVED","DISPATCH_STARTED"])
                        bounded.trace.update(input_estimate=reserved_total-effective_max_tokens,
                                             output_cap=effective_max_tokens,role=agent_role)

                def _reconcile_dispatched(
                    confirmed_tokens: int | None,
                    *,
                    succeeded: bool,
                    http_status: int | None,
                    input_tokens: int = 0,
                    output_tokens: int = 0,
                    authoritative_usage_available: bool = True,
                    grant_tokens_delta: int | None = None,
                ) -> None:
                    nonlocal ledger_request_open
                    if bounded:
                        bounded.trace["states"].append("USAGE_UNRESOLVED" if confirmed_tokens in (0,None) else "USAGE_CONFIRMED")
                    if bounded and confirmed_tokens == 0:
                        _mark_dispatched_unresolved("http_error_without_authoritative_usage")
                        self.budget.requests_unresolved += 1
                        return
                    if ledger_request_open and self._budget_ledger is not None:
                        self._budget_ledger.reconcile_external_request(
                            transport=bounded.audit() if bounded else None,
                            request_id=request_id,
                            confirmed_tokens=confirmed_tokens,
                            succeeded=succeeded,
                            http_status=http_status,
                            job_id=self._budget_job_id or self._grant_job_id or "direct",
                            grant_id=self._grant_id,
                            authoritative_usage_available=authoritative_usage_available,
                            input_tokens=input_tokens,
                            output_tokens=output_tokens,
                        )
                        ledger_request_open = False
                    if self._grant_store is not None and self._grant_id is not None:
                        eff_grant_tok = (
                            int(grant_tokens_delta)
                            if grant_tokens_delta is not None
                            else int(confirmed_tokens or 0)
                        )
                        self._grant_store.record_consumption(
                            self._grant_id,
                            requests_delta=1,
                            tokens_delta=max(0, eff_grant_tok),
                            request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
                        )

                def _mark_dispatched_unresolved(reason: str) -> None:
                    nonlocal ledger_request_open
                    if bounded:
                        if "USAGE_UNRESOLVED" not in bounded.trace["states"]:
                            bounded.trace["states"].append("USAGE_UNRESOLVED")
                        bounded.trace["states"].append("FAILED_AFTER_DISPATCH")
                    if ledger_request_open and self._budget_ledger is not None:
                        self._budget_ledger.mark_request_unresolved(
                            request_id=request_id,
                            reason=reason,
                            transport=bounded.audit() if bounded else None,
                        )
                        ledger_request_open = False
                    if self._grant_store is not None and self._grant_id is not None:
                        self._grant_store.revoke_grant(
                            self._grant_id,
                            reason=f"interrupted_after_dispatch:{reason[:120]}",
                        )

                t0 = time.monotonic()
                mid_stream = False
                try:
                    self._last_request_monotonic = t0
                    self.budget.requests_used += 1
                    self.budget.requests_dispatched += 1
                    if bounded:
                        resp, raw_body_bytes = bounded.receive(self._client, url, headers, payload)
                        status_code, resp_headers = resp.status_code, resp.headers
                        if 300 <= status_code < 400:
                            _mark_dispatched_unresolved("redirect_blocked")
                            raise EndpointSecurityError("HTTP redirect blocked on NVIDIA inference endpoint")
                    else:
                        raw_body_chunks: list[bytes] = []
                        with client.stream(
                            "POST", url, headers=headers, json=payload, timeout=effective_timeout, follow_redirects=False
                        ) as resp:
                            status_code = resp.status_code
                            resp_headers = resp.headers
                            if 300 <= status_code < 400:
                                _reconcile_dispatched(0, succeeded=False, http_status=status_code)
                                raise EndpointSecurityError(
                                    f"Cross-origin or HTTP redirect (HTTP {status_code}) blocked on NVIDIA inference endpoint."
                                )
                            mid_stream = True
                            for chunk in resp.iter_bytes():
                                if (
                                    self._cycle_deadline_monotonic is not None
                                    and time.monotonic() >= self._cycle_deadline_monotonic
                                ):
                                    self.budget.requests_unresolved += 1
                                    _mark_dispatched_unresolved("deadline_exceeded_mid_stream:interrupted_response_streaming")
                                    dl_err = ExperimentDeadlineExceededError(
                                        "Overall wall-clock research deadline exceeded while receiving NVIDIA NIM response chunks."
                                    )
                                    setattr(dl_err, "request_id", request_id)
                                    setattr(dl_err, "transport_failure_type", "interrupted_response_streaming")
                                    raise dl_err
                                raw_body_chunks.append(chunk)
                        raw_body_bytes = b"".join(raw_body_chunks)
                    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    last_http_status = status_code
                    last_latency_ms = latency_ms
                    self.budget.requests_confirmed_provider_response += 1

                    if status_code == 429:
                        provider_err = extract_safe_provider_error(resp, raw_bytes=raw_body_bytes)
                        self.budget.rate_limit_hits += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=429)
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=True,
                            error=False,
                            http_status=429,
                            error_category="rate_limited",
                            latency_ms=latency_ms,
                        )
                        last_stage, last_category = "http_request", "rate_limited"
                        last_error_msg = "NVIDIA NIM rate limit exceeded (HTTP 429)."
                        if attempt < attempts - 1:
                            self.budget.retry_attempts += 1
                            retry_after = resp_headers.get("Retry-After")
                            if retry_after and retry_after.replace(".", "", 1).isdigit():
                                wait_s = min(float(retry_after), 10.0)
                            else:
                                wait_s = self.config.backoff_base_seconds * (2**attempt) + self._rng.uniform(0.0, 0.2)
                            time.sleep(wait_s)
                            continue
                        raise NimRequestDiagnosticsError(
                            last_error_msg,
                            hostname=parsed.hostname,
                            request_stage="http_request",
                            error_category="rate_limited",
                            http_status=429,
                            latency_ms=latency_ms,
                            provider_error=provider_err,
                            request_id=request_id,
                        )

                    # Permanent HTTP 4xx errors â€” NEVER retry!
                    if status_code in (401, 403):
                        provider_err = extract_safe_provider_error(resp, raw_bytes=raw_body_bytes)
                        self.budget.provider_errors += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=status_code)
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=False,
                            error=True,
                            http_status=status_code,
                            error_category="authentication_failed",
                            latency_ms=latency_ms,
                        )
                        raise NimRequestDiagnosticsError(
                            f"NVIDIA NIM authentication failed (HTTP {status_code}). Check NVIDIA_NIM_API_KEY.",
                            hostname=parsed.hostname,
                            request_stage="http_request",
                            error_category="authentication_failed",
                            http_status=status_code,
                            latency_ms=latency_ms,
                            provider_error=provider_err,
                            request_id=request_id,
                        )

                    if status_code == 410:
                        provider_err = extract_safe_provider_error(resp, raw_bytes=raw_body_bytes)
                        self.budget.provider_errors += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=410)
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=False,
                            error=True,
                            http_status=410,
                            error_category="model_deprecated_or_gone",
                            latency_ms=latency_ms,
                        )
                        raise NimRequestDiagnosticsError(
                            f"NVIDIA NIM model [{model}] is deprecated or retired (HTTP 410 Gone). Select an active catalog model.",
                            hostname=parsed.hostname,
                            request_stage="http_request",
                            error_category="model_deprecated_or_gone",
                            http_status=410,
                            latency_ms=latency_ms,
                            provider_error=provider_err,
                            request_id=request_id,
                        )

                    if status_code == 404:
                        provider_err = extract_safe_provider_error(resp, raw_bytes=raw_body_bytes)
                        self.budget.provider_errors += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=404)
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=False,
                            error=True,
                            http_status=404,
                            error_category="model_not_found",
                            latency_ms=latency_ms,
                        )
                        raise NimRequestDiagnosticsError(
                            f"NVIDIA NIM model or endpoint not found for [{model}] (HTTP 404).",
                            hostname=parsed.hostname,
                            request_stage="http_request",
                            error_category="model_not_found",
                            http_status=404,
                            latency_ms=latency_ms,
                            provider_error=provider_err,
                            request_id=request_id,
                        )

                    if 400 <= status_code < 500:
                        provider_err = extract_safe_provider_error(resp, raw_bytes=raw_body_bytes)
                        self.budget.provider_errors += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=status_code)
                        err_blob = json.dumps(provider_err or {}).lower()
                        if any(tok in err_blob for tok in ("chat_template_kwargs", "enable_thinking", "reasoning_budget")):
                            category = "unsupported_reasoning_parameter"
                        elif response_format is not None and any(
                            tok in err_blob
                            for tok in ("response_format", "json_schema", "json_object", "schema", "grammar", "guided", "strict")
                        ):
                            category = "unsupported_structured_output_parameter"
                        else:
                            category = "bad_request" if status_code == 400 else "http_client_error"
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=False,
                            error=True,
                            http_status=status_code,
                            error_category=category,
                            latency_ms=latency_ms,
                        )
                        raise NimRequestDiagnosticsError(
                            f"NVIDIA NIM rejected request for model [{model}] (HTTP {status_code}, category={category}).",
                            hostname=parsed.hostname,
                            request_stage="http_request",
                            error_category=category,
                            http_status=status_code,
                            latency_ms=latency_ms,
                            provider_error=provider_err,
                            request_id=request_id,
                        )

                    if status_code >= 500:
                        provider_err = extract_safe_provider_error(resp, raw_bytes=raw_body_bytes)
                        self.budget.provider_errors += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=status_code)
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=False,
                            error=True,
                            http_status=status_code,
                            error_category="server_error",
                            latency_ms=latency_ms,
                        )
                        last_stage, last_category = "http_request", "server_error"
                        last_error_msg = f"NVIDIA NIM transient server error (HTTP {status_code})."
                        if attempt < attempts - 1:
                            self.budget.retry_attempts += 1
                            wait_s = self.config.backoff_base_seconds * (2**attempt) + self._rng.uniform(0.0, 0.2)
                            time.sleep(wait_s)
                            continue
                        raise NimRequestDiagnosticsError(
                            last_error_msg,
                            hostname=parsed.hostname,
                            request_stage="http_request",
                            error_category="server_error",
                            http_status=status_code,
                            latency_ms=latency_ms,
                            provider_error=provider_err,
                            request_id=request_id,
                        )

                    body = json.loads(raw_body_bytes.decode("utf-8"))
                    choices = body.get("choices")
                    if not isinstance(choices, list) or not choices:
                        self.budget.provider_errors += 1
                        _reconcile_dispatched(0, succeeded=False, http_status=status_code)
                        self._record_daily_telemetry(
                            requests_delta=1,
                            tokens_delta=0,
                            rate_limited=False,
                            error=True,
                            http_status=status_code,
                            error_category="malformed_response",
                            latency_ms=latency_ms,
                        )
                        raise NimRequestDiagnosticsError(
                            "NVIDIA NIM response missing 'choices' array.",
                            hostname=parsed.hostname,
                            request_stage="response_parsing",
                            error_category="malformed_response",
                            http_status=status_code,
                            latency_ms=latency_ms,
                            request_id=request_id,
                        )
                    choice0 = choices[0] if isinstance(choices[0], dict) else {}
                    finish_reason_raw = choice0.get("finish_reason")
                    finish_reason = str(finish_reason_raw).strip() if finish_reason_raw is not None else None
                    message_obj = choice0.get("message", {}) if isinstance(choice0.get("message"), dict) else {}
                    # NEVER read, expose, or persist private chain-of-thought (`reasoning_content`).
                    content_raw = message_obj.get("content")
                    content = content_raw if isinstance(content_raw, str) else ""

                    actual_model = str(body.get("model") or model)
                    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
                    if bounded:
                        if actual_model != model or len(choices)!=1 or message_obj.get("tool_calls") or message_obj.get("function_call") or message_obj.get("reasoning_content"):
                            raise Incomplete("model_or_output_mismatch")
                        if len(content.encode("utf-8"))>effective_max_tokens*4:
                            raise Incomplete("output_limit")
                        if content and bounded.trace["first_content_ms"] is None:
                            elapsed_ms = round((time.monotonic()-bounded.start)*1000,2)
                            bounded.trace["first_content_ms"] = elapsed_ms
                            bounded.trace["first_assistant_content_ms"] = elapsed_ms
                        if usage and (any(type(usage.get(k)) is not int or usage[k]<0 for k in ("prompt_tokens","completion_tokens","total_tokens"))
                                      or usage["total_tokens"] != usage["prompt_tokens"] + usage["completion_tokens"]):
                            raise Incomplete("invalid_usage")
                        if usage and bounded.trace.get("usage_metadata") is None:
                            bounded.trace["usage_metadata"] = {
                                "prompt_tokens": int(usage["prompt_tokens"]),
                                "completion_tokens": int(usage["completion_tokens"]),
                                "total_tokens": int(usage["total_tokens"]),
                            }
                        bounded.trace["finish_reason"] = finish_reason
                        bounded.trace["terminal_finish_reason"] = finish_reason
                        bounded.trace["finish_classification"] = classify_finish_reason(finish_reason)
                        c_details = usage.get("completion_tokens_details") if isinstance(usage, dict) else None
                        if isinstance(c_details, dict) and isinstance(c_details.get("reasoning_tokens"), int):
                            bounded.trace["confirmed_reasoning_tokens"] = int(c_details["reasoning_tokens"])
                        if finish_reason == "length" and "OUTPUT_TRUNCATED" not in bounded.trace["states"]:
                            bounded.trace["states"].append("OUTPUT_TRUNCATED")
                        bounded.check()
                    p_tok = int(usage.get("prompt_tokens") or 0)
                    c_tok = int(usage.get("completion_tokens") or 0)
                    t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
                    estimated = False
                    if t_tok <= 0:
                        # Conservative fallback token estimate (~4 chars/token) marked explicitly as estimated
                        p_tok = max(1, len(((system_prompt or "") + user_prompt)) // 4)
                        c_tok = max(1, len(content) // 4) if content else 1
                        t_tok = p_tok + c_tok
                        estimated = True
                        self.budget.estimated_tokens_used = True

                    # Always record authoritative provider-reported token usage BEFORE finish_reason/content checks.
                    if not estimated:
                        self.budget.requests_with_authoritative_tokens += 1
                    self.budget.prompt_tokens_used += p_tok
                    self.budget.completion_tokens_used += c_tok
                    self.budget.tokens_used += t_tok

                    structured_json_ok = bool(
                        bounded is None
                        or not self.config.separate_validation_from_transport_accounting
                        or bounded.trace.get("structured_json_valid", True)
                    )
                    if is_v2_grant and estimated:
                        # Conservative V2 handling: missing/unknown provider usage NEVER silently releases
                        # reserved tokens as zero; keep reserved tokens accounted conservatively.
                        _reconcile_dispatched(
                            None,
                            succeeded=(finish_reason != "length" and bool(content.strip()) and structured_json_ok),
                            http_status=status_code,
                            input_tokens=0,
                            output_tokens=0,
                            authoritative_usage_available=False,
                            grant_tokens_delta=max(t_tok, reserved_total),
                        )
                    else:
                        _reconcile_dispatched(
                            t_tok,
                            succeeded=(finish_reason != "length" and bool(content.strip()) and structured_json_ok),
                            http_status=status_code,
                            input_tokens=p_tok,
                            output_tokens=c_tok,
                        )

                    if bounded and estimated:
                        self._grant_store.revoke_grant(self._grant_id, reason="unresolved_usage")
                        self.budget.requests_unresolved += 1
                    exceeded_res = (bounded is not None and c_tok > effective_max_tokens) or (t_tok > reserved_total) or (self.budget.tokens_used > self.budget.token_budget_per_cycle)
                    if exceeded_res:
                        self.budget.budget_violation_detected = True
                        self.budget.budget_violations.append(
                            f"Provider reported {t_tok} tokens (prompt={p_tok}, completion={c_tok}) "
                            f"exceeding reserved allowance {reserved_total} (cycle total "
                            f"{self.budget.tokens_used}/{self.budget.token_budget_per_cycle}); subsequent NVIDIA calls halted."
                        )
                        if self._grant_store is not None and self._grant_id is not None:
                            self._grant_store.revoke_grant(
                                self._grant_id,
                                reason="budget_exhausted_provider_overshoot",
                            )

                    self._record_daily_telemetry(
                        requests_delta=1,
                        tokens_delta=t_tok,
                        rate_limited=False,
                        error=(finish_reason == "length" or not content.strip()),
                        http_status=status_code,
                        error_category=(
                            "output_truncated_max_tokens"
                            if finish_reason == "length"
                            else ("malformed_response" if not content.strip() else "none")
                        ),
                        latency_ms=latency_ms,
                    )

                    rec = NimUsageRecord(
                        model=actual_model,
                        prompt_tokens=p_tok,
                        completion_tokens=c_tok,
                        total_tokens=t_tok,
                        tokens_estimated=estimated,
                        latency_ms=latency_ms,
                        status_code=status_code,
                        request_id=request_id,
                        finish_reason=finish_reason,
                        reserved_tokens=reserved_total,
                        effective_max_tokens=effective_max_tokens,
                        budget_exceeded_reservation=exceeded_res,
                        transport=bounded.audit() if bounded else None,
                    )
                    self.usage_log.append(rec)
                    if bounded and (estimated or exceeded_res):
                        return "",rec

                    # Inspect finish_reason BEFORE attempting to validate or parse assistant content!
                    if bounded and (finish_reason!="stop" or not content.strip()):
                        self._grant_store.revoke_grant(self._grant_id, reason="incomplete_response")
                    if finish_reason == "length":
                        return "", rec

                    if (
                        bounded is not None
                        and self.config.separate_validation_from_transport_accounting
                        and bounded.trace.get("structured_json_valid") is False
                    ):
                        norm_cls = str(bounded.trace.get("normalization_classification") or "INVALID_JSON")
                        if self._budget_ledger is not None and not estimated:
                            try:
                                self._budget_ledger.mark_structured_validation(
                                    request_id=request_id,
                                    valid=False,
                                    normalization_classification=norm_cls,
                                    validation_state="INVALID_RESPONSE_SCHEMA",
                                )
                            except Exception:
                                pass
                        if self._grant_store is not None and self._grant_id is not None:
                            self._grant_store.revoke_grant(
                                self._grant_id,
                                reason=f"invalid_structured_json:{norm_cls}",
                            )
                        raise NimRequestDiagnosticsError(
                            f"Invalid structured JSON response: invalid_structured_json ({norm_cls})",
                            hostname=parsed.hostname,
                            request_stage="response_validation",
                            error_category="invalid_structured_json",
                            http_status=status_code,
                            transport_failure_type="invalid_structured_json",
                            latency_ms=latency_ms,
                            usage_record=rec,
                            request_id=request_id,
                            reserved_tokens=reserved_total,
                        )

                    if not content.strip():
                        self.budget.provider_errors += 1
                        raise NimRequestDiagnosticsError(
                            "NVIDIA NIM response missing assistant message content (private reasoning traces are never exposed).",
                            hostname=parsed.hostname,
                            request_stage="response_parsing",
                            error_category="malformed_response",
                            http_status=status_code,
                            latency_ms=latency_ms,
                            usage_record=rec,
                            request_id=request_id,
                        )

                    return content, rec

                except Incomplete as exc:
                    if exc.reason=="cancelled":
                        bounded.trace["states"].append("CANCELLED")
                    self.budget.requests_unresolved += 1
                    _mark_dispatched_unresolved(exc.reason)
                    sse_provider_err = bounded.trace.get("provider_error_event") if bounded else None
                    norm_cls = bounded.trace.get("normalization_classification") if bounded else None
                    err_suffix = ""
                    if isinstance(sse_provider_err, dict):
                        e_code = sse_provider_err.get("code")
                        e_msg = sse_provider_err.get("message")
                        if e_code is not None and e_msg:
                            err_suffix = f" (code={e_code}: {e_msg})"
                        elif e_msg:
                            err_suffix = f" ({e_msg})"
                    elif norm_cls and exc.reason == "invalid_structured_json":
                        err_suffix = f" ({norm_cls})"
                    raise NimRequestDiagnosticsError(
                        "Incomplete inference: " + exc.reason + err_suffix, hostname=parsed.hostname,
                        request_stage="response_stream" if bounded.trace["bytes"] else "http_request",
                        error_category=(
                            "invalid_structured_json"
                            if exc.reason == "invalid_structured_json"
                            else ("timeout" if "deadline" in exc.reason or "timeout" in exc.reason else "incomplete_response")
                        ),
                        http_status=bounded.trace.get("http_status") if bounded else None,
                        transport_failure_type=exc.reason, latency_ms=bounded.audit()["total_ms"],
                        provider_error=sse_provider_err,
                        request_id=request_id, reserved_tokens=reserved_total,
                    ) from exc
                except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    last_latency_ms = latency_ms
                    self.budget.provider_errors += 1
                    self.budget.requests_unresolved += 1
                    last_stage, last_category = _classify_transport_error(exc)
                    transport_type = classify_transport_failure_type(exc, mid_stream=mid_stream)
                    if bounded:
                        transport_type = {httpx.PoolTimeout:"pool_timeout", httpx.ReadTimeout:"read_idle_timeout",
                                          httpx.WriteTimeout:"write_timeout",httpx.ConnectTimeout:"connection_timeout"}.get(type(exc),transport_type)
                    if last_category == "timeout":
                        self.budget.timeout_count += 1
                    # Ambiguous remote outcome after dispatch -> NEVER assume 0 tokens; move to unresolved spend!
                    _mark_dispatched_unresolved(f"{last_category}:{transport_type}:{last_stage}")
                    self._record_daily_telemetry(
                        requests_delta=1,
                        tokens_delta=0,
                        rate_limited=False,
                        error=True,
                        http_status=None,
                        error_category=last_category,
                        latency_ms=latency_ms,
                    )
                    hint = (
                        " (Windows SystemRoot missing from subprocess environment)"
                        if last_category == "missing_windows_systemroot"
                        else ""
                    )
                    last_error_msg = (
                        f"NVIDIA NIM {last_category} ({transport_type}) at stage [{last_stage}] for host "
                        f"[{parsed.hostname}]: {sanitize_error_text(str(exc))}{hint}"
                    )
                    if attempt < attempts - 1:
                        self.budget.retry_attempts += 1
                        wait_s = self.config.backoff_base_seconds * (2**attempt)
                        time.sleep(wait_s)
                        continue
                    raise NimRequestDiagnosticsError(
                        last_error_msg,
                        hostname=parsed.hostname,
                        request_stage=last_stage,
                        error_category=last_category,
                        transport_failure_type=transport_type,
                        http_status=None,
                        latency_ms=latency_ms,
                        request_id=request_id,
                        reserved_tokens=reserved_total,
                    ) from exc
                except (ValueError,TypeError,AttributeError) as exc:
                    if not bounded:
                        raise
                    if ledger_request_open:
                        self.budget.requests_unresolved += 1
                        _mark_dispatched_unresolved("invalid_response_schema")
                    raise NimRequestDiagnosticsError(
                        "Invalid response schema",hostname=parsed.hostname,request_stage="response_parsing",
                        error_category="malformed_response",request_id=request_id,latency_ms=bounded.audit()["total_ms"]
                    ) from exc
                except BaseException as exc:
                    if ledger_request_open:
                        self.budget.requests_unresolved += 1
                        _mark_dispatched_unresolved(f"interrupted:{type(exc).__name__}")
                    raise
        finally:
            if own_client:
                client.close()

        raise NimRequestDiagnosticsError(
            last_error_msg,
            hostname=parsed.hostname,
            request_stage=last_stage,
            error_category=last_category,
            http_status=last_http_status,
            latency_ms=last_latency_ms,
        )

    def list_models(
        self,
        *,
        allow_external_transmission: bool = False,
        target_model: str | None = None,
    ) -> dict[str, Any]:
        """Execute a scoped read-only GET /v1/models catalog discovery request (V2 grant + ledger enforced, 0 retries)."""
        expected_model = (target_model or self.config.model).strip()
        cfg_check = self.validate_local_config(expected_model)
        if not cfg_check["api_key_configured"]:
            return {
                "ok": False,
                "status": "configuration_required",
                "model_availability_status": ModelAvailabilityStatus.PROVIDER_AUTHENTICATION_FAILED.value,
                "requested_model": expected_model,
                "model_listed": False,
                "models": [],
                "diagnostics": self._safe_diagnostics(
                    request_stage="config_validation",
                    error_category="missing_api_key",
                    endpoint_path="/v1/models",
                ),
                "message": "NVIDIA_NIM_API_KEY is not configured in server environment.",
            }
        if not (allow_external_transmission or self.config.allow_external_transmission):
            return {
                "ok": False,
                "status": "approval_required",
                "model_availability_status": ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value,
                "requested_model": expected_model,
                "model_listed": False,
                "models": [],
                "diagnostics": self._safe_diagnostics(
                    request_stage="approval_gate",
                    error_category="approval_required",
                    endpoint_path="/v1/models",
                ),
                "message": "External NVIDIA model discovery requires explicit user approval.",
            }

        # Strict endpoint normalization & anti-bypass check BEFORE dispatch
        try:
            validated_ep = validate_and_normalize_external_endpoint(
                base_url=self._normalized_base_url(),
                category=ExternalRequestCategory.CATALOG_DISCOVERY,
                method="GET",
                allow_mock_local_http=self._mock_transport(),
            )
        except EndpointSecurityError as exc:
            return {
                "ok": False,
                "status": "endpoint_security_denied",
                "model_availability_status": ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value,
                "requested_model": expected_model,
                "model_listed": False,
                "models": [],
                "diagnostics": self._safe_diagnostics(
                    request_stage="endpoint_validation",
                    error_category="endpoint_security_denied",
                    endpoint_path="/v1/models",
                ),
                "message": sanitize_error_text(str(exc)),
            }

        # Require valid V2 grant + active job + ledger reservation (except legacy standalone MockTransport tests)
        try:
            active_grant = self._require_scoped_dispatch(
                expected_model,
                tokens=0,
                request_category=ExternalRequestCategory.CATALOG_DISCOVERY,
            )
        except ExternalGrantError as exc:
            return {
                "ok": False,
                "status": "grant_required",
                "model_availability_status": ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value,
                "requested_model": expected_model,
                "model_listed": False,
                "models": [],
                "diagnostics": self._safe_diagnostics(
                    request_stage="grant_validation",
                    error_category="catalog_authorization_denied",
                    endpoint_path="/v1/models",
                ),
                "message": sanitize_error_text(str(exc)),
            }

        api_key = self._api_key()
        assert api_key is not None
        url = validated_ep.normalized_url
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        request_id = f"cat-{uuid.uuid4().hex[:12]}"
        ledger_open = False
        bounds = None
        if active_grant is not None:
            bounds = BoundedResponse(CATALOG,active_grant.expires_at_utc,self._cycle_deadline_monotonic,
                                     self.config.campaign_deadline_monotonic,self.config.cancel_event,False,1)
        if self._budget_ledger is not None:
            try:
                is_v2_grant = bool(active_grant is not None and active_grant.grant_schema_version == GRANT_SCHEMA_V2)
                self._budget_ledger.begin_external_request(
                    request_id=request_id,
                    job_id=self._budget_job_id or self._grant_job_id or "direct",
                    source=self._budget_source,
                    reserved_tokens=0,
                    model=expected_model,
                    grant_id=self._grant_id,
                    request_category=ExternalRequestCategory.CATALOG_DISCOVERY,
                    http_method="GET",
                    endpoint_path=validated_ep.path,
                    enforce_v2_caps=is_v2_grant,
                    max_catalog_requests_for_job=(int(active_grant.max_catalog_requests) if is_v2_grant else 1),
                    max_inference_requests_for_job=(active_grant.effective_max_inference_requests if is_v2_grant else 5),
                    max_total_http_requests_for_job=(active_grant.effective_max_total_http_requests if is_v2_grant else 6),
                )
                if bounds:
                    try:
                        bounds.check()
                    except Incomplete as exc:
                        self._budget_ledger.mark_request_failed_before_dispatch(request_id=request_id,reason=exc.reason)
                        self._grant_store.revoke_grant(self._grant_id,reason=exc.reason)
                        raise ExternalGrantError(exc.reason) from exc
                if not self._budget_ledger.mark_request_dispatched(request_id=request_id)["updated"]:
                    raise ExternalGrantError("Catalog reservation closed")
                ledger_open = True
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "status": "budget_denied",
                    "model_availability_status": ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value,
                    "requested_model": expected_model,
                    "model_listed": False,
                    "models": [],
                    "request_id": request_id,
                    "diagnostics": self._safe_diagnostics(
                        request_stage="ledger_reservation",
                        error_category="budget_denied",
                        endpoint_path="/v1/models",
                    ),
                    "message": sanitize_error_text(str(exc)),
                }

        def _reconcile_catalog(*, succeeded: bool, http_status: int | None) -> None:
            nonlocal ledger_open
            if ledger_open and self._budget_ledger is not None:
                self._budget_ledger.reconcile_external_request(
                    request_id=request_id,
                    confirmed_tokens=0,
                    succeeded=succeeded,
                    http_status=http_status,
                    job_id=self._budget_job_id or self._grant_job_id or "direct",
                    grant_id=self._grant_id,
                )
                ledger_open = False
            if self._grant_store is not None and self._grant_id is not None:
                self._grant_store.record_consumption(
                    self._grant_id,
                    requests_delta=1,
                    tokens_delta=0,
                    request_category=ExternalRequestCategory.CATALOG_DISCOVERY,
                )

        def _mark_catalog_unknown(reason: str) -> None:
            nonlocal ledger_open
            if ledger_open and self._budget_ledger is not None:
                self._budget_ledger.mark_request_unresolved(request_id=request_id, reason=reason)
                ledger_open = False
            if self._grant_store is not None and self._grant_id is not None:
                self._grant_store.record_consumption(
                    self._grant_id,
                    requests_delta=1,
                    tokens_delta=0,
                    request_category=ExternalRequestCategory.CATALOG_DISCOVERY,
                )

        own_client = self._client is None
        bounded_timeout = min(30.0, max(5.0, float(self.config.timeout_seconds)))
        client = self._client or httpx.Client(timeout=bounded_timeout, verify=True, follow_redirects=False)
        t0 = time.monotonic()
        try:
            if bounds:
                resp, raw_catalog = bounds.receive(self._client,url,headers,None,method="GET")
                resp = httpx.Response(resp.status_code,content=raw_catalog,headers=resp.headers)
            else:
                resp = client.get(url, headers=headers, follow_redirects=False)
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)

            if 300 <= resp.status_code < 400:
                _reconcile_catalog(succeeded=False, http_status=resp.status_code)
                self._record_daily_telemetry(
                    requests_delta=1,
                    tokens_delta=0,
                    rate_limited=False,
                    error=True,
                    http_status=resp.status_code,
                    error_category="redirect_blocked",
                    latency_ms=latency_ms,
                )
                return {
                    "ok": False,
                    "status": "redirect_blocked",
                    "model_availability_status": ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value,
                    "requested_model": expected_model,
                    "model_listed": False,
                    "http_status": resp.status_code,
                    "latency_ms": latency_ms,
                    "request_id": request_id,
                    "models": [],
                    "diagnostics": self._safe_diagnostics(
                        request_stage="http_request",
                        error_category="redirect_blocked",
                        http_status=resp.status_code,
                        endpoint_path="/v1/models",
                    ),
                    "message": f"Redirect (HTTP {resp.status_code}) blocked on NVIDIA model catalog endpoint.",
                }

            if resp.status_code >= 400:
                if resp.status_code in (401, 403):
                    cat = "authentication_failed"
                    avail_status = ModelAvailabilityStatus.PROVIDER_AUTHENTICATION_FAILED
                elif resp.status_code == 429:
                    cat = "rate_limited"
                    avail_status = ModelAvailabilityStatus.PROVIDER_RATE_LIMITED
                else:
                    cat = "http_server_error" if resp.status_code >= 500 else "http_client_error"
                    avail_status = ModelAvailabilityStatus.PROVIDER_UNAVAILABLE
                _reconcile_catalog(succeeded=False, http_status=resp.status_code)
                self._record_daily_telemetry(
                    requests_delta=1,
                    tokens_delta=0,
                    rate_limited=resp.status_code == 429,
                    error=resp.status_code != 429,
                    http_status=resp.status_code,
                    error_category=cat,
                    latency_ms=latency_ms,
                )
                return {
                    "ok": False,
                    "status": "discovery_failed",
                    "model_availability_status": avail_status.value,
                    "requested_model": expected_model,
                    "model_listed": False,
                    "http_status": resp.status_code,
                    "latency_ms": latency_ms,
                    "request_id": request_id,
                    "models": [],
                    "diagnostics": self._safe_diagnostics(
                        request_stage="http_request",
                        error_category=cat,
                        http_status=resp.status_code,
                        endpoint_path="/v1/models",
                    ),
                    "message": f"NVIDIA model catalog returned HTTP {resp.status_code}.",
                }

            try:
                body = resp.json()
            except Exception:
                body = None

            if not isinstance(body, dict) or not isinstance(body.get("data"), list):
                _reconcile_catalog(succeeded=False, http_status=resp.status_code)
                self._record_daily_telemetry(
                    requests_delta=1,
                    tokens_delta=0,
                    rate_limited=False,
                    error=True,
                    http_status=resp.status_code,
                    error_category="catalog_response_invalid",
                    latency_ms=latency_ms,
                )
                return {
                    "ok": False,
                    "status": "catalog_response_invalid",
                    "model_availability_status": ModelAvailabilityStatus.CATALOG_RESPONSE_INVALID.value,
                    "requested_model": expected_model,
                    "model_listed": False,
                    "http_status": resp.status_code,
                    "latency_ms": latency_ms,
                    "request_id": request_id,
                    "models": [],
                    "diagnostics": self._safe_diagnostics(
                        request_stage="response_parsing",
                        error_category="catalog_response_invalid",
                        http_status=resp.status_code,
                        endpoint_path="/v1/models",
                    ),
                    "message": "NVIDIA model catalog returned malformed JSON schema (missing 'data' array).",
                }

            raw_data = body["data"]
            model_ids = sorted(
                {str(item.get("id")).strip() for item in raw_data if isinstance(item, dict) and item.get("id")}
            )
            model_listed = expected_model in model_ids
            avail_status = (
                ModelAvailabilityStatus.AVAILABLE_IN_CATALOG
                if model_listed
                else ModelAvailabilityStatus.MODEL_NOT_LISTED
            )
            _reconcile_catalog(succeeded=True, http_status=resp.status_code)
            self._record_daily_telemetry(
                requests_delta=1,
                tokens_delta=0,
                rate_limited=False,
                error=False,
                http_status=resp.status_code,
                error_category="none",
                latency_ms=latency_ms,
            )
            return {
                "ok": True,
                "status": "discovered",
                "model_availability_status": avail_status.value,
                "requested_model": expected_model,
                "model_listed": model_listed,
                "inference_verified": False,
                "http_status": resp.status_code,
                "latency_ms": latency_ms,
                "request_id": request_id,
                "request_category": ExternalRequestCategory.CATALOG_DISCOVERY.value,
                "inference_tokens_consumed": 0,
                "total_models": len(model_ids),
                "models": model_ids,
                "diagnostics": self._safe_diagnostics(
                    request_stage="completed",
                    error_category="none",
                    http_status=resp.status_code,
                    endpoint_path="/v1/models",
                ),
            }
        except Exception as exc:  # noqa: BLE001
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            stage, cat = _classify_transport_error(exc)
            _mark_catalog_unknown(f"{cat}:{stage}")
            if bounds:
                self._grant_store.revoke_grant(self._grant_id,reason="catalog_outcome_unknown")
            self._record_daily_telemetry(
                requests_delta=1,
                tokens_delta=0,
                rate_limited=False,
                error=True,
                http_status=None,
                error_category=cat,
                latency_ms=latency_ms,
            )
            return {
                "ok": False,
                "status": "discovery_failed",
                "model_availability_status": ModelAvailabilityStatus.CATALOG_OUTCOME_UNKNOWN.value,
                "requested_model": expected_model,
                "model_listed": False,
                "http_status": None,
                "latency_ms": latency_ms,
                "request_id": request_id,
                "models": [],
                "diagnostics": self._safe_diagnostics(
                    request_stage=stage,
                    error_category=cat,
                    endpoint_path="/v1/models",
                ),
                "message": sanitize_error_text(str(exc)),
            }
        finally:
            if own_client:
                client.close()

    def test_connection(
        self,
        *,
        model: str | None = None,
        allow_external_transmission: bool = False,
        allow_retries: bool = False,
    ) -> dict[str, Any]:
        """Dedicated minimal harmless connection check â€” single attempt by default (no automatic retries)."""
        target_model = (model or self.config.model).strip()
        cfg_check = self.validate_local_config(target_model)

        if not cfg_check["api_key_configured"]:
            return {
                "ok": False,
                "status": "configuration_required",
                "requested_model": target_model,
                "model": target_model,
                "http_status": None,
                "latency_ms": None,
                "usage": None,
                "diagnostics": self._safe_diagnostics(request_stage="config_validation", error_category="missing_api_key"),
                "message": "NVIDIA_NIM_API_KEY is not configured in server environment (.env). Local deterministic mode remains fully operational.",
                "errors": cfg_check["errors"],
            }

        if not cfg_check["valid"]:
            return {
                "ok": False,
                "status": "invalid_configuration",
                "requested_model": target_model,
                "model": target_model,
                "http_status": None,
                "latency_ms": None,
                "usage": None,
                "diagnostics": self._safe_diagnostics(request_stage="config_validation", error_category="invalid_url"),
                "message": "; ".join(cfg_check["errors"]),
                "errors": cfg_check["errors"],
            }

        if not (allow_external_transmission or self.config.allow_external_transmission):
            return {
                "ok": False,
                "status": "approval_required",
                "requested_model": target_model,
                "model": target_model,
                "http_status": None,
                "latency_ms": None,
                "usage": None,
                "diagnostics": self._safe_diagnostics(request_stage="approval_gate", error_category="approval_required"),
                "message": "External NVIDIA NIM transmission is disabled until explicitly authorized by the user.",
                "errors": [],
            }

        try:
            if not self._mock_transport():
                raise ExternalGrantError("Connection checks have no authorized worker scope")
            raw_content, rec = self._post_chat_completion(
                system_prompt=None,
                user_prompt="Reply with exactly: CONFLUENCE ONLINE",
                model=target_model,
                max_tokens=64,
                max_attempts_override=None if allow_retries else 1,
                apply_reasoning_control=False,
                min_completion_tokens=64,
            )
            cleaned_response = sanitize_error_text(raw_content.strip())[:400]

            return {
                "ok": True,
                "status": "connected",
                "requested_model": target_model,
                "model": rec.model,
                "response_text": cleaned_response,
                "http_status": rec.status_code,
                "latency_ms": rec.latency_ms,
                "usage": {
                    "prompt_tokens": rec.prompt_tokens,
                    "completion_tokens": rec.completion_tokens,
                    "total_tokens": rec.total_tokens,
                    "estimated": rec.tokens_estimated,
                },
                "rate_limit_hits": self.budget.rate_limit_hits,
                "provider_error": None,
                "diagnostics": self._safe_diagnostics(
                    request_stage="completed",
                    error_category="none",
                    http_status=rec.status_code,
                ),
                "message": f"Connected to NVIDIA NIM model [{rec.model}] (HTTP {rec.status_code}) in {rec.latency_ms:.1f} ms.",
                "errors": [],
            }
        except NimRequestDiagnosticsError as exc:
            return {
                "ok": False,
                "status": "connection_failed",
                "requested_model": target_model,
                "model": target_model,
                "response_text": None,
                "http_status": exc.http_status,
                "latency_ms": exc.latency_ms,
                "usage": None,
                "rate_limit_hits": self.budget.rate_limit_hits,
                "provider_error": exc.provider_error,
                "diagnostics": self._safe_diagnostics(
                    request_stage=exc.request_stage,
                    error_category=exc.error_category,
                    http_status=exc.http_status,
                ),
                "message": sanitize_error_text(str(exc)),
                "errors": [sanitize_error_text(str(exc))],
            }
        except Exception as exc:  # noqa: BLE001
            stage, cat = _classify_transport_error(exc)
            return {
                "ok": False,
                "status": "connection_failed",
                "requested_model": target_model,
                "model": target_model,
                "http_status": None,
                "latency_ms": None,
                "usage": None,
                "rate_limit_hits": self.budget.rate_limit_hits,
                "diagnostics": self._safe_diagnostics(request_stage=stage, error_category=cat),
                "message": sanitize_error_text(str(exc)),
                "errors": [sanitize_error_text(str(exc))],
            }

    def _run_fallback_or_no_output(
        self,
        *,
        schema_cls: type[TModel],
        fallback_fn: Callable[[], dict[str, Any]],
        allow_fallback: bool,
        target_model: str,
        model_used_on_failure: str,
        fallback_category: str,
        fallback_reason: str,
        actual_latency_ms: float,
        finish_reason: str | None = None,
        reserved_tokens: int = 0,
        effective_max_tokens: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        tokens_used: int = 0,
        request_id: str | None = None,
        external_request_state: ExternalRequestState = "rejected_before_dispatch",
        http_status: int | None = None,
        failure_category: str | None = None,
        usage_accounting_basis: str | None = None,
    ) -> StructuredCompletionOutcome:
        """Execute deterministic fallback when permitted, or honestly report no_usable_output."""
        resolved_failure = failure_category or classify_provider_failure(
            http_status=http_status,
            fallback_category=fallback_category,
            finish_reason=finish_reason,
        )
        if allow_fallback:
            try:
                validated = schema_cls(**fallback_fn()).model_dump()
                self.budget.fallback_count += 1
                return StructuredCompletionOutcome(
                    payload=validated,
                    requested_provider="nvidia_nim",
                    provider_mode="local_deterministic",
                    requested_model=target_model,
                    model_used=model_used_on_failure,
                    execution_outcome="deterministic_fallback",
                    finish_reason=finish_reason,
                    schema_validation_passed=False,
                    used_fallback=True,
                    fallback_category=fallback_category,
                    fallback_reason=fallback_reason,
                    latency_ms=actual_latency_ms,
                    reserved_tokens=reserved_tokens,
                    effective_max_tokens=effective_max_tokens,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    tokens_used=tokens_used,
                    request_id=request_id,
                    external_request_state=external_request_state,
                    http_status=http_status,
                    failure_category=resolved_failure,
                    usage_accounting_basis=usage_accounting_basis,
                )
            except Exception as fb_exc:  # noqa: BLE001
                fallback_reason = (
                    f"{fallback_reason} | Deterministic fallback also failed: {sanitize_error_text(str(fb_exc))}"
                )

        self.budget.no_usable_output_count += 1
        return StructuredCompletionOutcome(
            payload={},
            requested_provider="nvidia_nim",
            provider_mode="local_deterministic",
            requested_model=target_model,
            model_used=model_used_on_failure,
            execution_outcome="no_usable_output",
            finish_reason=finish_reason,
            schema_validation_passed=False,
            used_fallback=False,
            fallback_category=fallback_category,
            fallback_reason=fallback_reason,
            latency_ms=actual_latency_ms,
            reserved_tokens=reserved_tokens,
            effective_max_tokens=effective_max_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            tokens_used=tokens_used,
            request_id=request_id,
            external_request_state=external_request_state,
            http_status=http_status,
            failure_category=resolved_failure,
            usage_accounting_basis=usage_accounting_basis,
        )

    def complete_structured(
        self,
        *,
        requested_provider: str,
        system_prompt: str,
        context_payload: dict[str, Any],
        schema_cls: type[TModel],
        fallback_fn: Callable[[], dict[str, Any]],
        model_override: str | None = None,
        allow_fallback: bool = True,
        agent_role: str | None = None,
        round_number: int = 1,
    ) -> StructuredCompletionOutcome:
        """Execute either local deterministic logic OR validated NVIDIA NIM inference with honest fallback."""
        req = "nvidia_nim" if requested_provider == "nvidia_nim" else "local_deterministic"
        target_model = (model_override or self.config.model).strip()

        if req == "local_deterministic":
            t0 = time.monotonic()
            local_data = fallback_fn()
            validated = schema_cls(**local_data).model_dump()
            if self._cycle_budget_planner is not None and agent_role is not None:
                minimized_local = redact_outbound_payload(context_payload)
                compact_schema_local, length_hints_local = _compact_json_schema(schema_cls)
                schema_json_local = json.dumps(compact_schema_local, sort_keys=True, separators=(",", ":"))
                bounds_line_local = (
                    f"Hard character limits (stay comfortably below each cap): {'; '.join(length_hints_local)}.\n"
                    if length_hints_local
                    else ""
                )
                local_user_prompt = (
                    "Output ONLY valid JSON matching SCHEMA (no fences/preamble), staying under every length cap.\n"
                    f"{bounds_line_local}"
                    f"SCHEMA:{schema_json_local}\n"
                    f"CONTEXT:{json.dumps(minimized_local, sort_keys=True, separators=(',', ':'), default=str)}"
                )
                self._cycle_budget_planner.allocate_for_agent(
                    role=agent_role,
                    system_prompt=system_prompt,
                    user_prompt=local_user_prompt,
                    current_cycle_tokens_used=0,
                    round_number=round_number,
                )
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=0,
                    actual_completion_tokens=0,
                    actual_total_tokens=0,
                    tokens_authoritative=True,
                    current_cycle_tokens_used=0,
                    status="completed",
                )
            return StructuredCompletionOutcome(
                payload=validated,
                requested_provider="local_deterministic",
                provider_mode="local_deterministic",
                requested_model="local-deterministic-v1",
                model_used="local-deterministic-v1",
                execution_outcome="local_deterministic",
                finish_reason="stop",
                schema_validation_passed=True,
                used_fallback=False,
                fallback_category=None,
                fallback_reason=None,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                reserved_tokens=0,
                effective_max_tokens=0,
                prompt_tokens=0,
                completion_tokens=0,
                tokens_used=0,
                request_id=None,
                external_request_state="not_attempted",
            )

        # Requested NVIDIA NIM: verify safety gates first!
        if not self.config.allow_external_transmission:
            raise ExternalTransmissionBlockedError(
                "Refusing to send research data to NVIDIA NIM without explicit allow_external_transmission=True authorization."
            )

        if not self.config.enabled or not self.has_api_key():
            t0 = time.monotonic()
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=0,
                    actual_completion_tokens=0,
                    actual_total_tokens=0,
                    tokens_authoritative=True,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="fallback",
                    fallback_category="not_configured",
                    dispatch_status="rejected_pre_dispatch",
                    failure_category="connection_failure",
                    usage_accounting_basis="authoritative_zero_not_dispatched",
                )
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure="local-deterministic-v1",
                fallback_category="not_configured",
                fallback_reason="NVIDIA NIM is disabled or NVIDIA_NIM_API_KEY is missing; executed local deterministic fallback.",
                actual_latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                failure_category="connection_failure",
                usage_accounting_basis="authoritative_zero_not_dispatched",
            )

        model_ok, model_err = self.validate_model_name(target_model)
        if not model_ok:
            t0 = time.monotonic()
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=0,
                    actual_completion_tokens=0,
                    actual_total_tokens=0,
                    tokens_authoritative=True,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="fallback",
                    fallback_category="invalid_model",
                    dispatch_status="rejected_pre_dispatch",
                    failure_category="provider_http_4xx",
                    usage_accounting_basis="authoritative_zero_not_dispatched",
                )
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure="local-deterministic-v1",
                fallback_category="invalid_model",
                fallback_reason=model_err or "Invalid NVIDIA model identifier.",
                actual_latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                failure_category="provider_http_4xx",
                usage_accounting_basis="authoritative_zero_not_dispatched",
            )

        minimized = redact_outbound_payload(context_payload)
        compact_schema, length_hints = _compact_json_schema(schema_cls)
        schema_json = json.dumps(compact_schema, sort_keys=True, separators=(",", ":"))
        bounds_line = (
            f"Hard character limits (stay comfortably below each cap): {'; '.join(length_hints)}.\n"
            if length_hints
            else ""
        )
        user_prompt = (
            "Output ONLY valid JSON matching SCHEMA (no fences/preamble), staying under every length cap.\n"
            f"{bounds_line}"
            f"SCHEMA:{schema_json}\n"
            f"CONTEXT:{json.dumps(minimized, sort_keys=True, separators=(',', ':'), default=str)}"
        )

        rec: NimUsageRecord | None = None
        attempt_t0 = time.monotonic()
        self.budget.requests_attempted += 1
        try:
            raw_content, rec = self._post_chat_completion(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=target_model,
                max_tokens=self.config.max_completion_tokens,
                apply_reasoning_control=True,
                min_completion_tokens=self.config.min_completion_tokens,
                agent_role=agent_role,
                round_number=round_number,
            )

            # If a single-job grant was revoked due to provider overshoot, terminate immediately!
            if (
                rec.budget_exceeded_reservation
                and self._grant_store is not None
                and self._grant_id is not None
            ):
                if self._cycle_budget_planner is not None and agent_role is not None:
                    self._cycle_budget_planner.reconcile_agent_outcome(
                        role=agent_role,
                        round_number=round_number,
                        actual_prompt_tokens=rec.prompt_tokens,
                        actual_completion_tokens=rec.completion_tokens,
                        actual_total_tokens=rec.total_tokens,
                        tokens_authoritative=not rec.tokens_estimated,
                        current_cycle_tokens_used=self.budget.tokens_used,
                        status="rejected_budget_exhausted",
                        fallback_category="budget_overshoot",
                        request_id=rec.request_id,
                        dispatch_status="dispatched_confirmed_response",
                        http_status=rec.status_code,
                        failure_category="budget_exhausted",
                        usage_accounting_basis=(
                            "authoritative_provider_usage" if not rec.tokens_estimated else "estimated_local_fallback"
                        ),
                    )
                raise ExternalGrantRevokedAfterDispatchError(
                    f"Single-job grant [{self._grant_id}] revoked after provider token overshoot on [{rec.request_id}]; terminating cycle immediately.",
                    grant_id=self._grant_id,
                    request_id=rec.request_id,
                    error_category="budget_overshoot",
                    latency_ms=rec.latency_ms,
                    reserved_tokens=rec.reserved_tokens,
                )

            # Phase 2: Inspect finish_reason BEFORE attempting JSON parsing! Never repair truncated JSON.
            if rec.finish_reason == "length":
                self.budget.truncated_output_count += 1
                self.budget.invalid_output_count += 1
                trunc_basis = (
                    "authoritative_provider_usage" if not rec.tokens_estimated else "estimated_local_fallback"
                )
                if self._cycle_budget_planner is not None and agent_role is not None:
                    self._cycle_budget_planner.reconcile_agent_outcome(
                        role=agent_role,
                        round_number=round_number,
                        actual_prompt_tokens=rec.prompt_tokens,
                        actual_completion_tokens=rec.completion_tokens,
                        actual_total_tokens=rec.total_tokens,
                        tokens_authoritative=not rec.tokens_estimated,
                        current_cycle_tokens_used=self.budget.tokens_used,
                        status="fallback",
                        schema_rejection_reason="output_truncated_max_tokens (finish_reason='length')",
                        fallback_category="output_truncated_max_tokens",
                        request_id=rec.request_id,
                        dispatch_status="dispatched_confirmed_response",
                        http_status=rec.status_code,
                        failure_category="truncated_output",
                        usage_accounting_basis=trunc_basis,
                    )
                return self._run_fallback_or_no_output(
                    schema_cls=schema_cls,
                    fallback_fn=fallback_fn,
                    allow_fallback=allow_fallback,
                    target_model=target_model,
                    model_used_on_failure=rec.model,
                    fallback_category="output_truncated_max_tokens",
                    fallback_reason=(
                        f"NVIDIA output truncated at max_tokens (finish_reason='length', "
                        f"completion_tokens={rec.completion_tokens}/{rec.effective_max_tokens}); "
                        "refused to parse or repair incomplete JSON."
                    ),
                    actual_latency_ms=rec.latency_ms,
                    finish_reason=rec.finish_reason,
                    reserved_tokens=rec.reserved_tokens,
                    effective_max_tokens=rec.effective_max_tokens,
                    prompt_tokens=rec.prompt_tokens,
                    completion_tokens=rec.completion_tokens,
                    tokens_used=rec.total_tokens,
                    request_id=rec.request_id,
                    external_request_state="attempted_invalid_output",
                    http_status=rec.status_code,
                    failure_category="truncated_output",
                    usage_accounting_basis=trunc_basis,
                )

            parsed = _extract_json_object(
                raw_content,
                allow_legacy_think_prefix=(self._grant_store is None and self._grant_id is None),
            )
            # Strict validation â€” NEVER silently truncate fields or fabricate missing keys!
            validated = schema_cls(**parsed).model_dump()
            ok_basis = "authoritative_provider_usage" if not rec.tokens_estimated else "estimated_local_fallback"
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=rec.prompt_tokens,
                    actual_completion_tokens=rec.completion_tokens,
                    actual_total_tokens=rec.total_tokens,
                    tokens_authoritative=not rec.tokens_estimated,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="completed",
                    request_id=rec.request_id,
                    dispatch_status="dispatched_confirmed_response",
                    http_status=rec.status_code,
                    failure_category=None,
                    usage_accounting_basis=ok_basis,
                )
            return StructuredCompletionOutcome(
                payload=validated,
                requested_provider="nvidia_nim",
                provider_mode="nvidia_nim",
                requested_model=target_model,
                model_used=rec.model,
                execution_outcome="real_nvidia",
                finish_reason=rec.finish_reason,
                schema_validation_passed=True,
                used_fallback=False,
                fallback_category=None,
                fallback_reason=None,
                latency_ms=rec.latency_ms,
                reserved_tokens=rec.reserved_tokens,
                effective_max_tokens=rec.effective_max_tokens,
                prompt_tokens=rec.prompt_tokens,
                completion_tokens=rec.completion_tokens,
                tokens_used=rec.total_tokens,
                request_id=rec.request_id,
                external_request_state="attempted_valid_output",
                http_status=rec.status_code,
                failure_category=None,
                usage_accounting_basis=ok_basis,
            )
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            self.budget.invalid_output_count += 1
            actual_latency = (
                rec.latency_ms
                if rec is not None
                else round((time.monotonic() - attempt_t0) * 1000.0, 2)
            )
            schema_err_clean = sanitize_error_text(str(exc))
            is_json_err = isinstance(exc, json.JSONDecodeError)
            f_class = "invalid_model_json" if is_json_err else "schema_rejection"
            err_basis = (
                ("authoritative_provider_usage" if not rec.tokens_estimated else "estimated_local_fallback")
                if rec is not None
                else "authoritative_zero_not_dispatched"
            )
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=rec.prompt_tokens if rec is not None else 0,
                    actual_completion_tokens=rec.completion_tokens if rec is not None else 0,
                    actual_total_tokens=rec.total_tokens if rec is not None else 0,
                    tokens_authoritative=(not rec.tokens_estimated) if rec is not None else True,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="fallback",
                    schema_rejection_reason=schema_err_clean[:240],
                    fallback_category="schema_validation_failed",
                    request_id=rec.request_id if rec is not None else None,
                    dispatch_status="dispatched_confirmed_response" if rec is not None else "rejected_pre_dispatch",
                    http_status=rec.status_code if rec is not None else None,
                    failure_category=f_class,
                    usage_accounting_basis=err_basis,
                )
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure=rec.model if rec is not None else "local-deterministic-v1",
                fallback_category="schema_validation_failed",
                fallback_reason=f"Invalid NVIDIA structured output rejected by schema guard: {schema_err_clean}",
                actual_latency_ms=actual_latency,
                finish_reason=rec.finish_reason if rec is not None else None,
                reserved_tokens=rec.reserved_tokens if rec is not None else self.budget.reserved_tokens_last_call,
                effective_max_tokens=rec.effective_max_tokens if rec is not None else self.budget.effective_max_tokens_last_call,
                prompt_tokens=rec.prompt_tokens if rec is not None else 0,
                completion_tokens=rec.completion_tokens if rec is not None else 0,
                tokens_used=rec.total_tokens if rec is not None else 0,
                request_id=rec.request_id if rec is not None else None,
                external_request_state="attempted_invalid_output" if rec is not None else "rejected_before_dispatch",
                http_status=rec.status_code if rec is not None else None,
                failure_category=f_class,
                usage_accounting_basis=err_basis,
            )
        except ExperimentDeadlineExceededError as exc:
            actual_latency = round((time.monotonic() - attempt_t0) * 1000.0, 2)
            req_id_dl = getattr(exc, "request_id", None)
            if req_id_dl is None:
                self.budget.requests_rejected_before_dispatch += 1
            unres_dl = self.budget.reserved_tokens_last_call if req_id_dl else 0
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=0,
                    actual_completion_tokens=0,
                    actual_total_tokens=0,
                    tokens_authoritative=(req_id_dl is None),
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="timeout_unresolved" if req_id_dl else "failed",
                    fallback_category="deadline_exceeded",
                    request_id=req_id_dl,
                    dispatch_status="dispatched_unresolved_timeout" if req_id_dl else "rejected_pre_dispatch",
                    failure_category="timeout_unresolved_usage" if req_id_dl else "internal_execution_failure",
                    unresolved_tokens=unres_dl,
                    usage_accounting_basis=(
                        "unresolved_in_flight_unknown" if req_id_dl else "authoritative_zero_not_dispatched"
                    ),
                )
            if self._grant_store is not None and self._grant_id is not None:
                # Single-job authorized background execution MUST terminate immediately on deadline expiration!
                raise
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure="local-deterministic-v1",
                fallback_category="deadline_exceeded",
                fallback_reason=f"Bounded experiment deadline reached: {sanitize_error_text(str(exc))}",
                actual_latency_ms=actual_latency,
                request_id=req_id_dl,
                external_request_state="attempted_interrupted" if req_id_dl else "rejected_before_dispatch",
                failure_category="timeout_unresolved_usage" if req_id_dl else "internal_execution_failure",
                usage_accounting_basis=(
                    "unresolved_in_flight_unknown" if req_id_dl else "authoritative_zero_not_dispatched"
                ),
            )
        except ProviderBudgetExhaustedError as exc:
            self.budget.requests_rejected_before_dispatch += 1
            actual_latency = round((time.monotonic() - attempt_t0) * 1000.0, 2)
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=0,
                    actual_completion_tokens=0,
                    actual_total_tokens=0,
                    tokens_authoritative=True,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="rejected_budget_exhausted",
                    fallback_category="budget_exhausted",
                    dispatch_status="rejected_pre_dispatch",
                    failure_category="budget_exhausted",
                    usage_accounting_basis="authoritative_zero_not_dispatched",
                )
            if self._grant_store is not None and self._grant_id is not None:
                raise ExternalGrantRevokedAfterDispatchError(
                    f"Single-job grant [{self._grant_id}] revoked due to budget exhaustion before dispatch: {sanitize_error_text(str(exc))}",
                    grant_id=self._grant_id,
                    request_id=None,
                    error_category="budget_exhausted",
                    latency_ms=actual_latency,
                ) from exc
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure="local-deterministic-v1",
                fallback_category="budget_exhausted",
                fallback_reason=f"NVIDIA provider fallback triggered: {sanitize_error_text(str(exc))}",
                actual_latency_ms=actual_latency,
                request_id=None,
                external_request_state="rejected_before_dispatch",
                failure_category="budget_exhausted",
                usage_accounting_basis="authoritative_zero_not_dispatched",
            )
        except NimRequestDiagnosticsError as exc:
            # Propagate actual measured HTTP / transport timeout latency (never mask with 0ms fallback time!)
            u_rec = exc.usage_record
            actual_latency = (
                float(exc.latency_ms)
                if exc.latency_ms is not None
                else round((time.monotonic() - attempt_t0) * 1000.0, 2)
            )
            f_class = classify_provider_failure(
                http_status=exc.http_status,
                error_category=exc.error_category,
                finish_reason=u_rec.finish_reason if u_rec is not None else None,
            )
            dispatched = exc.request_id is not None
            is_unresolved = (exc.http_status is None) and dispatched and f_class in (
                "timeout_unresolved_usage",
                "connection_failure",
            )
            act_tot = u_rec.total_tokens if u_rec is not None else 0
            act_p = u_rec.prompt_tokens if u_rec is not None else 0
            act_c = u_rec.completion_tokens if u_rec is not None else 0
            usage_basis, tok_auth = classify_usage_accounting_basis(
                dispatched=dispatched,
                http_status=exc.http_status,
                tokens_estimated=(u_rec.tokens_estimated if u_rec is not None else False),
                unresolved=is_unresolved,
                actual_total_tokens=act_tot,
            )
            disp_state = (
                "dispatched_unresolved_timeout"
                if is_unresolved
                else ("dispatched_http_error" if exc.http_status is not None else "rejected_pre_dispatch")
            )
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=act_p,
                    actual_completion_tokens=act_c,
                    actual_total_tokens=act_tot,
                    tokens_authoritative=tok_auth,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="timeout_unresolved" if is_unresolved else "fallback",
                    fallback_category=exc.error_category or f_class,
                    request_id=exc.request_id,
                    dispatch_status=disp_state,
                    http_status=exc.http_status,
                    failure_category=f_class,
                    unresolved_tokens=exc.reserved_tokens if is_unresolved else 0,
                    usage_accounting_basis=usage_basis,
                )
            # V1.4.3C Phase A: When an authorized single-job grant was revoked after post-dispatch failure,
            # terminate the research cycle IMMEDIATELY â€” NEVER proceed to fallback research or backtesting!
            if self._grant_store is not None and self._grant_id is not None:
                active_g = self._grant_store.get_grant(self._grant_id)
                if active_g is None or active_g.status != "active":
                    raise ExternalGrantRevokedAfterDispatchError(
                        f"Single-job grant [{self._grant_id}] revoked after post-dispatch failure on "
                        f"[{exc.request_id}] ({exc.error_category}/{exc.transport_failure_type or 'http'}): "
                        f"{sanitize_error_text(str(exc))}",
                        grant_id=self._grant_id,
                        request_id=exc.request_id,
                        error_category=exc.error_category or "provider_error",
                        transport_failure_type=exc.transport_failure_type,
                        latency_ms=actual_latency,
                        reserved_tokens=exc.reserved_tokens,
                    ) from exc
            ext_state: ExternalRequestState = (
                "attempted_invalid_output"
                if exc.error_category == "malformed_response"
                else "attempted_interrupted"
            )
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure=u_rec.model if u_rec is not None else "local-deterministic-v1",
                fallback_category=exc.error_category or "provider_error",
                fallback_reason=f"NVIDIA provider fallback triggered: {sanitize_error_text(str(exc))}",
                actual_latency_ms=actual_latency,
                finish_reason=u_rec.finish_reason if u_rec is not None else None,
                reserved_tokens=u_rec.reserved_tokens if u_rec is not None else self.budget.reserved_tokens_last_call,
                effective_max_tokens=u_rec.effective_max_tokens if u_rec is not None else self.budget.effective_max_tokens_last_call,
                prompt_tokens=act_p,
                completion_tokens=act_c,
                tokens_used=act_tot,
                request_id=exc.request_id,
                external_request_state=ext_state,
                http_status=exc.http_status,
                failure_category=f_class,
                usage_accounting_basis=usage_basis,
            )
        except (
            ExternalTransmissionBlockedError,
            ExternalGrantError,
            CorruptedBudgetLedgerError,
            EmergencyStopActiveError,
        ):
            raise
        except (PermissionError, RuntimeError, httpx.HTTPError) as exc:
            actual_latency = round((time.monotonic() - attempt_t0) * 1000.0, 2)
            _, err_cat = _classify_transport_error(exc)
            f_class = classify_provider_failure(error_category=err_cat)
            if self._cycle_budget_planner is not None and agent_role is not None:
                self._cycle_budget_planner.reconcile_agent_outcome(
                    role=agent_role,
                    round_number=round_number,
                    actual_prompt_tokens=0,
                    actual_completion_tokens=0,
                    actual_total_tokens=0,
                    tokens_authoritative=False,
                    current_cycle_tokens_used=self.budget.tokens_used,
                    status="fallback",
                    fallback_category=err_cat,
                    dispatch_status="rejected_pre_dispatch",
                    failure_category=f_class,
                    usage_accounting_basis="authoritative_zero_not_dispatched",
                )
            return self._run_fallback_or_no_output(
                schema_cls=schema_cls,
                fallback_fn=fallback_fn,
                allow_fallback=allow_fallback,
                target_model=target_model,
                model_used_on_failure="local-deterministic-v1",
                fallback_category=err_cat,
                fallback_reason=f"NVIDIA provider fallback triggered: {sanitize_error_text(str(exc))}",
                actual_latency_ms=actual_latency,
                failure_category=f_class,
                usage_accounting_basis="authoritative_zero_not_dispatched",
            )

    def complete_json_or_fallback(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        fallback_fn: Callable[[], dict[str, Any]],
    ) -> tuple[dict[str, Any], str]:
        """Backward-compatible wrapper preserving V1 call signature while enforcing V1.2 safety gates."""
        if not self.config.enabled or not self.has_api_key():
            return fallback_fn(), "local_deterministic"
        if not self.config.allow_external_transmission:
            raise ExternalTransmissionBlockedError(
                "Refusing to send research data to NVIDIA NIM without explicit allow_external_transmission=True authorization."
            )
        try:
            content, rec = self._post_chat_completion(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=self.config.model,
                max_tokens=1024,
            )
            return {
                "raw_model_response": content,
                "usage": {
                    "prompt_tokens": rec.prompt_tokens,
                    "completion_tokens": rec.completion_tokens,
                    "total_tokens": rec.total_tokens,
                },
            }, "nvidia_nim"
        except Exception:  # noqa: BLE001
            self.budget.fallback_count += 1
            return fallback_fn(), "local_deterministic"
