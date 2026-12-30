"""CONFLUENCE AI V2.0.0-rc4 — Category-Aware External Request Policy & Endpoint Security (`external-request-category-v2`).

Defines the strictly bounded external request categories permitted for scoped research jobs:
  - `CATALOG_DISCOVERY`: Read-only HTTP GET to exact approved `/v1/models` endpoint (max 1/job, 0 inference tokens).
  - `CHAT_COMPLETION_INFERENCE`: HTTP POST to exact approved `/v1/chat/completions` endpoint (max 5/job, <= 12,000 tokens).

NON-NEGOTIABLE SECURITY INVARIANTS:
  - Zero generic / arbitrary HTTP request categories.
  - Strict origin, scheme, port, method, path, encoding, and redirect validation.
  - Automatic HTTP redirects are strictly disabled (`follow_redirects=False`) so a catalog request
    can NEVER be redirected into an inference call or arbitrary host.
  - Embedded URL credentials, query parameters, fragments, double-encoded path traversal, and
    hostname substitution fail CLOSED with `EndpointSecurityError`.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, ConfigDict, Field

EXTERNAL_REQUEST_CATEGORY_SCHEMA = "external-request-category-v2"

APPROVED_NVIDIA_PROVIDER_ID = "nvidia_nim"
APPROVED_NVIDIA_ORIGINS: frozenset[str] = frozenset({"https://integrate.api.nvidia.com"})
APPROVED_NVIDIA_HOSTS: frozenset[str] = frozenset({"integrate.api.nvidia.com"})


class EndpointSecurityError(PermissionError):
    """Raised when an external endpoint fails strict origin, scheme, port, encoding, or method checks."""


class ExternalRequestCategory(str, Enum):
    """Strictly enumerated external request categories (no generic HTTP category permitted)."""

    CATALOG_DISCOVERY = "CATALOG_DISCOVERY"
    CHAT_COMPLETION_INFERENCE = "CHAT_COMPLETION_INFERENCE"


class ModelAvailabilityStatus(str, Enum):
    """Explicit catalog-discovery states (distinguished from actual inference success)."""

    NOT_CHECKED = "NOT_CHECKED"
    AVAILABLE_IN_CATALOG = "AVAILABLE_IN_CATALOG"
    MODEL_NOT_LISTED = "MODEL_NOT_LISTED"
    CATALOG_AUTHORIZATION_DENIED = "CATALOG_AUTHORIZATION_DENIED"
    PROVIDER_AUTHENTICATION_FAILED = "PROVIDER_AUTHENTICATION_FAILED"
    PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    CATALOG_RESPONSE_INVALID = "CATALOG_RESPONSE_INVALID"
    CATALOG_OUTCOME_UNKNOWN = "CATALOG_OUTCOME_UNKNOWN"


class RequestLifecycleState(str, Enum):
    """Explicit durable external request lifecycle states."""

    RESERVED = "RESERVED"
    DISPATCHED = "DISPATCHED"
    CONFIRMED = "CONFIRMED"
    FAILED_BEFORE_DISPATCH = "FAILED_BEFORE_DISPATCH"
    FAILED_AFTER_DISPATCH = "FAILED_AFTER_DISPATCH"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"
    RECONCILED = "RECONCILED"


CATEGORY_METHOD_ENDPOINT_RULES: dict[ExternalRequestCategory, dict[str, Any]] = {
    ExternalRequestCategory.CATALOG_DISCOVERY: {
        "allowed_method": "GET",
        "required_path": "/v1/models",
        "consumes_inference_tokens": False,
        "max_per_job": 1,
        "follow_redirects": False,
        "read_only": True,
        "description": "Read-only model catalog verification on exact approved NVIDIA /v1/models endpoint.",
    },
    ExternalRequestCategory.CHAT_COMPLETION_INFERENCE: {
        "allowed_method": "POST",
        "required_path": "/v1/chat/completions",
        "consumes_inference_tokens": True,
        "max_per_job": 5,
        "follow_redirects": False,
        "read_only": False,
        "description": "Scoped research chat-completions inference on exact approved NVIDIA /v1/chat/completions endpoint.",
    },
}

_FORBIDDEN_RAW_URL_RE = re.compile(r"(%2e|%2f|%5c|%00|%25|\.\.|\\|[\x00-\x1f\x7f])", re.IGNORECASE)


class ValidatedExternalEndpoint(BaseModel):
    """Normalized, security-verified target URL and HTTP method."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = EXTERNAL_REQUEST_CATEGORY_SCHEMA
    provider: str = APPROVED_NVIDIA_PROVIDER_ID
    category: ExternalRequestCategory
    method: Literal["GET", "POST"]
    scheme: Literal["https", "http"]
    hostname: str
    port: int | None
    path: str
    normalized_url: str
    follow_redirects: bool = False


def normalize_request_category(raw: str | ExternalRequestCategory) -> ExternalRequestCategory:
    """Strictly parse a request category; unknown categories fail closed."""
    if isinstance(raw, ExternalRequestCategory):
        return raw
    cleaned = str(raw or "").strip().upper()
    try:
        return ExternalRequestCategory(cleaned)
    except ValueError as exc:
        raise EndpointSecurityError(
            f"Unsupported external request category [{raw}]. Allowed: "
            f"{', '.join(c.value for c in ExternalRequestCategory)}."
        ) from exc


def validate_and_normalize_external_endpoint(
    *,
    base_url: str,
    category: str | ExternalRequestCategory,
    method: str,
    endpoint_suffix: str | None = None,
    provider: str = APPROVED_NVIDIA_PROVIDER_ID,
    allow_mock_local_http: bool = False,
) -> ValidatedExternalEndpoint:
    """Strictly validate origin, scheme, port, encoding, path, and HTTP method (fail-closed).

    Rejects:
      - Unapproved providers, hosts, schemes, or non-standard ports
      - Embedded URL credentials (`user:pass@host`)
      - Query parameters or URL fragments
      - Path traversal, double slashes, percent-encoded slashes/dots/nulls
      - Method substitution (GET required for CATALOG_DISCOVERY; POST for CHAT_COMPLETION_INFERENCE)
      - Arbitrary endpoint suffix substitution
    """
    if str(provider or "").strip().lower() != APPROVED_NVIDIA_PROVIDER_ID:
        raise EndpointSecurityError(f"Unapproved external provider [{provider}].")

    cat = normalize_request_category(category)
    rule = CATEGORY_METHOD_ENDPOINT_RULES[cat]
    norm_method = str(method or "").strip().upper()
    if norm_method != rule["allowed_method"]:
        raise EndpointSecurityError(
            f"HTTP method [{norm_method}] is forbidden for category [{cat.value}]; "
            f"required method is [{rule['allowed_method']}]."
        )

    raw_base = str(base_url or "").strip()
    if not raw_base:
        raise EndpointSecurityError("Empty external base URL.")
    if any(ch.isspace() for ch in raw_base):
        raise EndpointSecurityError("Whitespace detected inside external URL.")
    if _FORBIDDEN_RAW_URL_RE.search(raw_base):
        raise EndpointSecurityError("Forbidden encoded or traversal characters detected in external URL.")

    if endpoint_suffix is not None:
        raw_suf = str(endpoint_suffix).strip()
        if _FORBIDDEN_RAW_URL_RE.search(raw_suf) or "?" in raw_suf or "#" in raw_suf or "@" in raw_suf:
            raise EndpointSecurityError("Forbidden characters or query/fragment detected in endpoint suffix.")

    parsed = urlparse(raw_base)
    if parsed.username is not None or parsed.password is not None or "@" in raw_base:
        raise EndpointSecurityError("Embedded URL credentials are strictly prohibited.")
    if parsed.query or parsed.fragment or "?" in raw_base or "#" in raw_base:
        raise EndpointSecurityError("Query parameters and URL fragments are prohibited on scoped NVIDIA endpoints.")

    scheme = (parsed.scheme or "").lower()
    hostname = (parsed.hostname or "").lower()
    port = parsed.port

    if not hostname:
        raise EndpointSecurityError("Missing hostname in external URL.")

    if scheme == "https":
        if hostname not in APPROVED_NVIDIA_HOSTS:
            raise EndpointSecurityError(f"Unapproved external hostname [{hostname}].")
        if port is not None and port != 443:
            raise EndpointSecurityError(f"Unapproved HTTPS port [{port}]; only standard port 443 is permitted.")
    elif scheme == "http" and allow_mock_local_http and hostname == "127.0.0.1":
        # Strictly for offline local mock transports only
        pass
    else:
        raise EndpointSecurityError(f"Unapproved external URL scheme/host [{scheme}://{hostname}].")

    # Normalize base path strictly to `/v1`
    raw_path = parsed.path or ""
    if "//" in raw_path:
        raise EndpointSecurityError("Duplicate path slashes detected in external URL.")
    decoded_once = unquote(raw_path)
    decoded_twice = unquote(decoded_once)
    if decoded_once != raw_path or decoded_twice != raw_path or ".." in decoded_twice or "\\" in decoded_twice:
        raise EndpointSecurityError("Encoded path or traversal bypass attempt detected.")

    base_path = raw_path.rstrip("/")
    expected_full_path: str = rule["required_path"]
    if endpoint_suffix is not None:
        candidate_path = f"{base_path}/{endpoint_suffix.lstrip('/')}" if base_path else f"/{endpoint_suffix.lstrip('/')}"
    else:
        # Allow base_url to be either https://integrate.api.nvidia.com/v1 or exact full path
        if base_path == "/v1":
            candidate_path = expected_full_path
        elif base_path == expected_full_path:
            candidate_path = expected_full_path
        else:
            raise EndpointSecurityError(
                f"Unexpected base path [{base_path!r}] for category [{cat.value}]; expected '/v1' or '{expected_full_path}'."
            )

    if candidate_path != expected_full_path:
        raise EndpointSecurityError(
            f"Endpoint path [{candidate_path}] is not permitted for category [{cat.value}]; "
            f"exact required path is [{expected_full_path}]."
        )

    port_part = f":{port}" if (port is not None and not (scheme == "https" and port == 443)) else ""
    normalized_url = f"{scheme}://{hostname}{port_part}{candidate_path}"

    return ValidatedExternalEndpoint(
        provider=APPROVED_NVIDIA_PROVIDER_ID,
        category=cat,
        method=norm_method,  # type: ignore[arg-type]
        scheme=scheme,  # type: ignore[arg-type]
        hostname=hostname,
        port=port,
        path=candidate_path,
        normalized_url=normalized_url,
        follow_redirects=False,
    )


def export_request_category_policy_spec() -> dict[str, Any]:
    """Export machine-readable `external-request-category-v2` policy specification."""
    return {
        "schema_version": EXTERNAL_REQUEST_CATEGORY_SCHEMA,
        "approved_provider": APPROVED_NVIDIA_PROVIDER_ID,
        "approved_origins": sorted(APPROVED_NVIDIA_ORIGINS),
        "generic_http_category_permitted": False,
        "follow_redirects_permitted": False,
        "categories": {
            cat.value: dict(rule) for cat, rule in CATEGORY_METHOD_ENDPOINT_RULES.items()
        },
        "model_availability_statuses": [s.value for s in ModelAvailabilityStatus],
        "request_lifecycle_states": [s.value for s in RequestLifecycleState],
    }
