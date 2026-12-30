"""Fixed minimal request and offline/live verification (`V2.0.0-rc5.1`). Grant issuance remains external."""

from __future__ import annotations

from typing import Any

from agents.providers.bounded_transport import CAPABILITIES, MINIMAL, estimate_input
from agents.response_normalizer import NormalizedJsonResult, normalize_json_response

SYSTEM = (
    "Return only raw JSON. Do not include Markdown code fences, explanations, or additional fields."
)
USER = "Return a JSON object with status READY and integer value 7."


def minimal_body() -> dict[str, Any]:
    return dict(
        model=CAPABILITIES["model"],
        temperature=0.1,
        max_tokens=MINIMAL.output,
        stream=False,
        messages=[dict(role="system", content=SYSTEM), dict(role="user", content=USER)],
        **CAPABILITIES["reasoning"],
    )


def validate_minimal_detailed(text: str) -> dict[str, Any]:
    """Deterministically normalize and strictly validate the minimal probe response, preserving raw & normalized evidence."""
    norm: NormalizedJsonResult = normalize_json_response(
        text,
        max_bytes=MINIMAL.response_bytes,
        max_depth=8,
        allow_legacy_think_prefix=False,
    )
    if not norm.ok or norm.parsed is None:
        return {
            "valid": False,
            "classification": norm.classification,
            "raw_sha256": norm.raw_sha256,
            "normalized_text": norm.normalized_text,
            "parsed": None,
            "error": norm.error_detail or "Failed strict JSON normalization.",
        }

    obj = norm.parsed
    if (
        set(obj.keys()) != {"status", "value"}
        or type(obj.get("status")) is not str
        or obj.get("status") != "READY"
        or type(obj.get("value")) is not int
        or obj.get("value") != 7
    ):
        return {
            "valid": False,
            "classification": "INVALID_RESPONSE_SCHEMA",
            "raw_sha256": norm.raw_sha256,
            "normalized_text": norm.normalized_text,
            "parsed": obj,
            "error": "Unexpected minimal response schema or field values.",
        }

    return {
        "valid": True,
        "classification": norm.classification,
        "raw_sha256": norm.raw_sha256,
        "normalized_text": norm.normalized_text,
        "parsed": obj,
        "error": None,
    }


def validate_minimal(text: str) -> dict[str, Any]:
    """Validate minimal probe output (accepts raw JSON object or one single complete JSON fence; raises ValueError otherwise)."""
    res = validate_minimal_detailed(text)
    if not res["valid"]:
        raise ValueError(f"{res['classification']}: {res['error']}")
    return res["parsed"]


def verify_minimal(provider: Any) -> dict[str, Any]:
    """Check a previously authorized, running job. Consume at most one inference."""
    if provider.config.request_profile != MINIMAL or provider.config.stream:
        raise ValueError("Minimal non-streaming profile required")
    model = CAPABILITIES["model"]
    grant = provider._require_scoped_dispatch(
        model, estimate_input(SYSTEM, USER) + MINIMAL.output
    )
    if not grant or not provider._budget_ledger:
        raise ValueError("Scoped grant required")
    ok = False
    try:
        text, usage = provider._post_chat_completion(
            system_prompt=SYSTEM,
            user_prompt=USER,
            model=model,
            max_tokens=MINIMAL.output,
        )
        if (
            usage.tokens_estimated
            or usage.budget_exceeded_reservation
            or usage.finish_reason != "stop"
        ):
            raise ValueError("Minimal response could not be verified")
        detailed = validate_minimal_detailed(text)
        if not detailed["valid"]:
            provider._budget_ledger.mark_structured_validation(
                request_id=usage.request_id,
                valid=False,
                normalization_classification=detailed["classification"],
            )
            raise ValueError(f"{detailed['classification']}: {detailed['error']}")
        provider._budget_ledger.mark_structured_validation(
            request_id=usage.request_id,
            valid=True,
            normalization_classification=detailed["classification"],
        )
        ok = True
        return dict(
            response=detailed["parsed"],
            latency_ms=usage.latency_ms,
            tokens=usage.total_tokens,
            request_id=usage.request_id,
            raw_sha256=detailed["raw_sha256"],
            normalized_text=detailed["normalized_text"],
            normalization_classification=detailed["classification"],
        )
    finally:
        provider._grant_store.revoke_grant(
            grant.grant_id,
            reason="minimal_verification_completed"
            if ok
            else "minimal_verification_failed",
            terminal_status="consumed_completed" if ok else "revoked",
        )
