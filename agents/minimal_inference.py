"""Fixed minimal request and offline verification. Grant issuance remains external."""

import json

from agents.providers.bounded_transport import CAPABILITIES, MINIMAL, estimate_input

SYSTEM = (
    "Return only valid JSON matching the requested schema. Do not include explanations."
)
USER = "Return status READY and the integer 7."


def minimal_body():
    return dict(
        model=CAPABILITIES["model"],
        temperature=0.1,
        max_tokens=MINIMAL.output,
        stream=False,
        messages=[dict(role="system", content=SYSTEM), dict(role="user", content=USER)],
        **CAPABILITIES["reasoning"],
    )


def validate_minimal(text: str):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate response fields")
        return dict(pairs)

    obj = json.loads(text, object_pairs_hook=unique)
    if obj != {"status": "READY", "value": 7} or type(obj["value"]) is not int:
        raise ValueError("Unexpected minimal response")
    return obj


def verify_minimal(provider):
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
        try:
            response = validate_minimal(text)
        except ValueError:
            provider._budget_ledger.mark_structured_validation(
                request_id=usage.request_id, valid=False
            )
            raise
        provider._budget_ledger.mark_structured_validation(
            request_id=usage.request_id, valid=True
        )
        ok = True
        return dict(
            response=response, latency_ms=usage.latency_ms, tokens=usage.total_tokens
        )
    finally:
        provider._grant_store.revoke_grant(
            grant.grant_id,
            reason="minimal_verification_completed"
            if ok
            else "minimal_verification_failed",
            terminal_status="consumed_completed" if ok else "revoked",
        )
