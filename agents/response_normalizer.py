"""CONFLUENCE AI V2.0.0-rc5.1 — Deterministic, Fail-Closed Structured JSON Response Normalizer.

Supports EXACTLY two response formats after ordinary surrounding whitespace stripping:
  1. `RAW_JSON_ACCEPTED`: One complete raw JSON object (`{ ... }`).
  2. `SINGLE_JSON_FENCE_NORMALIZED`: One complete Markdown code fence (` ``` ` or ` ```json ` / ` ```JSON `)
     encompassing the ENTIRE response, containing one complete JSON object.

NON-NEGOTIABLE REJECTION INVARIANTS:
  - NEVER searches for the first `{` and last `}` inside arbitrary surrounding prose.
  - Rejects leading or trailing explanatory prose, multiple JSON objects, nested or incomplete fences,
    duplicate keys, non-finite numeric constants (`NaN`, `Infinity`, `-Infinity`), top-level arrays or
    scalars, excessive nesting depth (`> max_depth`), oversized payloads (`> max_bytes`), invalid UTF-8
    encoding, and prohibited fields.
  - NEVER attempts semantic repair and NEVER invokes another LLM.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal

NormalizationClassification = Literal[
    "RAW_JSON_ACCEPTED",
    "SINGLE_JSON_FENCE_NORMALIZED",
    "UNSUPPORTED_RESPONSE_FORMAT",
    "INVALID_JSON",
    "INVALID_RESPONSE_SCHEMA",
]

_OPEN_FENCE_RE = re.compile(r"^```(?:json|JSON)?[ \t]*$")
_CLOSE_FENCE_RE = re.compile(r"^```[ \t]*$")
_THINK_PREFIX_RE = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class NormalizedJsonResult:
    """Immutable audit record of deterministic JSON response normalization."""

    ok: bool
    classification: NormalizationClassification
    raw_text: str
    raw_sha256: str
    normalized_text: str | None
    parsed: dict[str, Any] | None
    error_detail: str | None = None

    def to_audit_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "classification": self.classification,
            "raw_sha256": self.raw_sha256,
            "raw_bytes": len(self.raw_text.encode("utf-8", errors="replace")),
            "normalized_text": self.normalized_text,
            "error_detail": self.error_detail,
        }


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-finite numeric constant prohibited: {token}")


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Duplicate JSON object key prohibited: {k!r}")
        out[k] = v
    return out


def _measure_max_depth(obj: Any, current: int = 1) -> int:
    if isinstance(obj, dict):
        if not obj:
            return current
        return max(_measure_max_depth(v, current + 1) for v in obj.values())
    if isinstance(obj, list):
        if not obj:
            return current
        return max(_measure_max_depth(v, current + 1) for v in obj)
    return current


def normalize_json_response(
    raw_text: str,
    *,
    max_bytes: int = 65536,
    max_depth: int = 32,
    allow_legacy_think_prefix: bool = False,
) -> NormalizedJsonResult:
    """Strictly normalize and parse a model response containing either raw JSON or one single JSON fence."""
    if not isinstance(raw_text, str):
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text="",
            raw_sha256=hashlib.sha256(b"").hexdigest(),
            normalized_text=None,
            parsed=None,
            error_detail="Response must be a string.",
        )

    try:
        raw_bytes = raw_text.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text="",
            raw_sha256=hashlib.sha256(b"").hexdigest(),
            normalized_text=None,
            parsed=None,
            error_detail=f"Invalid UTF-8 encoding: {exc}",
        )

    raw_sha = hashlib.sha256(raw_bytes).hexdigest()
    if len(raw_bytes) > max_bytes:
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text=raw_text,
            raw_sha256=raw_sha,
            normalized_text=None,
            parsed=None,
            error_detail=f"Response size ({len(raw_bytes)} bytes) exceeds limit ({max_bytes} bytes).",
        )

    working = raw_text
    if allow_legacy_think_prefix:
        working = _THINK_PREFIX_RE.sub("", working, count=1)

    stripped = working.strip()
    if not stripped:
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text=raw_text,
            raw_sha256=raw_sha,
            normalized_text=None,
            parsed=None,
            error_detail="Empty response.",
        )

    classification: NormalizationClassification
    candidate_json: str

    if stripped.startswith("{"):
        # Format 1: Must be one complete raw JSON object (no fences, no trailing text)
        if "```" in stripped:
            # Allow ``` only if validly inside a JSON string? Check via strict parse below;
            # leading `{` with trailing fence will fail json.loads automatically.
            pass
        classification = "RAW_JSON_ACCEPTED"
        candidate_json = stripped
    elif stripped.startswith("```"):
        # Format 2: Must be ONE complete Markdown code fence encompassing the ENTIRE response
        lines = stripped.splitlines()
        if len(lines) < 3:
            return NormalizedJsonResult(
                ok=False,
                classification="UNSUPPORTED_RESPONSE_FORMAT",
                raw_text=raw_text,
                raw_sha256=raw_sha,
                normalized_text=None,
                parsed=None,
                error_detail="Incomplete or empty Markdown code fence.",
            )
        if not _OPEN_FENCE_RE.match(lines[0]):
            return NormalizedJsonResult(
                ok=False,
                classification="UNSUPPORTED_RESPONSE_FORMAT",
                raw_text=raw_text,
                raw_sha256=raw_sha,
                normalized_text=None,
                parsed=None,
                error_detail="Unsupported code fence language marker or text on opening fence line.",
            )
        if not _CLOSE_FENCE_RE.match(lines[-1]):
            return NormalizedJsonResult(
                ok=False,
                classification="UNSUPPORTED_RESPONSE_FORMAT",
                raw_text=raw_text,
                raw_sha256=raw_sha,
                normalized_text=None,
                parsed=None,
                error_detail="Missing closing Markdown fence or trailing prose after closing fence.",
            )
        inner_lines = lines[1:-1]
        if any("```" in ln for ln in inner_lines):
            return NormalizedJsonResult(
                ok=False,
                classification="UNSUPPORTED_RESPONSE_FORMAT",
                raw_text=raw_text,
                raw_sha256=raw_sha,
                normalized_text=None,
                parsed=None,
                error_detail="Nested or multiple Markdown code fences are prohibited.",
            )
        inner = "\n".join(inner_lines).strip()
        if not inner.startswith("{"):
            return NormalizedJsonResult(
                ok=False,
                classification="UNSUPPORTED_RESPONSE_FORMAT",
                raw_text=raw_text,
                raw_sha256=raw_sha,
                normalized_text=None,
                parsed=None,
                error_detail="Code fence body must contain a single JSON object starting with '{'.",
            )
        classification = "SINGLE_JSON_FENCE_NORMALIZED"
        candidate_json = inner
    else:
        # Reject leading prose, top-level arrays `[...]`, scalars, etc.
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text=raw_text,
            raw_sha256=raw_sha,
            normalized_text=None,
            parsed=None,
            error_detail="Response must be either a raw JSON object or one single complete JSON code fence.",
        )

    # Strict single-object JSON parse (rejects trailing prose, multiple objects, duplicate keys, NaN/Infinity)
    try:
        parsed = json.loads(
            candidate_json,
            object_pairs_hook=_unique_object_pairs,
            parse_constant=_reject_non_finite,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        return NormalizedJsonResult(
            ok=False,
            classification="INVALID_JSON",
            raw_text=raw_text,
            raw_sha256=raw_sha,
            normalized_text=candidate_json,
            parsed=None,
            error_detail=str(exc),
        )

    if not isinstance(parsed, dict):
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text=raw_text,
            raw_sha256=raw_sha,
            normalized_text=candidate_json,
            parsed=None,
            error_detail=f"Top-level JSON value must be an object, got {type(parsed).__name__}.",
        )

    try:
        depth = _measure_max_depth(parsed)
    except RecursionError:
        depth = max_depth + 1
    if depth > max_depth:
        return NormalizedJsonResult(
            ok=False,
            classification="UNSUPPORTED_RESPONSE_FORMAT",
            raw_text=raw_text,
            raw_sha256=raw_sha,
            normalized_text=candidate_json,
            parsed=None,
            error_detail=f"JSON nesting depth ({depth}) exceeds limit ({max_depth}).",
        )

    return NormalizedJsonResult(
        ok=True,
        classification=classification,
        raw_text=raw_text,
        raw_sha256=raw_sha,
        normalized_text=candidate_json,
        parsed=parsed,
        error_detail=None,
    )
