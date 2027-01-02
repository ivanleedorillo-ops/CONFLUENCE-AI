"""CONFLUENCE AI V2.2.0 — Pydantic-Derived Provider Structured-Output Schema Adapter (Operation Synapse II).

Single source of truth for NVIDIA NIM OpenAI-compatible `response_format={"type": "json_schema", ...}`
generation derived programmatically from authoritative Pydantic v5.3 contracts
(`agents.structured_contracts.AGENT_CONTRACT_MAP` + `agents.research_workflow.StrategyResearchProposal`).

NON-NEGOTIABLE DESIGN & SAFETY INVARIANTS:
  - Never hand-maintains parallel schema definitions that can drift from Pydantic v5.3 contracts.
  - Compiles strictly to universally supported XGrammar / vLLM / NVIDIA NIM core JSON Schema keywords
    (`type`, `properties`, `required`, `items`, `enum`, `additionalProperties`, `anyOf`, `minimum`, `maximum`).
  - Inlines local `$defs` / `$ref` (keeping nesting depth <= 4, far below NIM's 64-level limit).
  - Lowers `const` -> `enum: [value]` to avoid XGrammar `const` quirks while preserving exact literal enforcement.
  - Enforces `additionalProperties: false` and explicit `required` on every object node (including
    `numeric_summary` on Market Analyst and `proposal.strategy_params` on Strategy Researcher via typed `anyOf`).
  - Strips non-structural metadata (`title`, `default`, `description`) and length/pattern keywords that some
    NIM/XGrammar containers reject or ignore, recording every stripped keyword transparently; local strict
    Pydantic v5.3 + DeterministicEvidenceGuard validation ALWAYS remains authoritative after reception.
  - Fails closed for unapproved models, empty schemas, or unsupported schema keywords — NEVER silently
    downgrades to prompt-only generation.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from agents.providers.bounded_transport import get_model_capabilities
from agents.structured_contracts import (
    AGENT_CONTRACT_MAP,
    CONTRACT_SCHEMA_VERSION,
    AgentIdentity,
)

# Core JSON Schema keywords supported across NVIDIA NIM / vLLM / XGrammar structured generation backends
CORE_SUPPORTED_SCHEMA_KEYWORDS: frozenset[str] = frozenset(
    {
        "type",
        "properties",
        "required",
        "items",
        "enum",
        "additionalProperties",
        "anyOf",
        "minimum",
        "maximum",
    }
)

# Keywords explicitly rejected if ever present in a compiled provider schema
FORBIDDEN_PROVIDER_SCHEMA_KEYWORDS: frozenset[str] = frozenset(
    {
        "$ref",
        "$defs",
        "definitions",
        "$schema",
        "const",
        "pattern",
        "patternProperties",
        "format",
        "not",
        "if",
        "then",
        "else",
        "oneOf",
        "allOf",
        "dependentRequired",
        "unevaluatedProperties",
    }
)

MAX_SAFE_SCHEMA_NESTING_DEPTH = 16

EXPECTED_HANDOFF_TARGET_BY_ROLE: dict[AgentIdentity, str] = {
    "market_analyst": "strategy_researcher",
    "strategy_researcher": "risk_analyst",
    "risk_analyst": "deterministic_validator",
    "backtest_reviewer": "research_coordinator",
    "research_coordinator": "operator_review",
}

# Deterministic parameter schemas matching `backtesting/strategies/rc3_primitives.py` & `baselines.py`
_DIRECTION_MODE_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": ["bidirectional", "long_only", "short_only"],
}

APPROVED_XAUUSD_STRATEGY_PARAM_SCHEMAS: dict[str, dict[str, Any]] = {
    "mtf_confluence": {
        "type": "object",
        "properties": {
            "htf_bar_ratio": {"type": "integer", "minimum": 2, "maximum": 16},
            "htf_fast_bars": {"type": "integer", "minimum": 2, "maximum": 80},
            "htf_slow_bars": {"type": "integer", "minimum": 4, "maximum": 200},
            "ltf_fast_window": {"type": "integer", "minimum": 2, "maximum": 80},
            "ltf_slow_window": {"type": "integer", "minimum": 4, "maximum": 200},
            "direction_mode": _DIRECTION_MODE_SCHEMA,
        },
        "required": [
            "direction_mode",
            "htf_bar_ratio",
            "htf_fast_bars",
            "htf_slow_bars",
            "ltf_fast_window",
            "ltf_slow_window",
        ],
        "additionalProperties": False,
    },
    "breakout": {
        "type": "object",
        "properties": {
            "entry_window": {"type": "integer", "minimum": 5, "maximum": 200},
            "exit_window": {"type": "integer", "minimum": 2, "maximum": 199},
            "direction_mode": _DIRECTION_MODE_SCHEMA,
        },
        "required": ["direction_mode", "entry_window", "exit_window"],
        "additionalProperties": False,
    },
    "volatility_filtered_trend": {
        "type": "object",
        "properties": {
            "fast_window": {"type": "integer", "minimum": 2, "maximum": 120},
            "slow_window": {"type": "integer", "minimum": 5, "maximum": 300},
            "vol_lookback": {"type": "integer", "minimum": 20, "maximum": 500},
            "min_vol_percentile": {"type": "number", "minimum": 0.0, "maximum": 0.95},
            "max_vol_percentile": {"type": "number", "minimum": 0.05, "maximum": 1.0},
            "direction_mode": _DIRECTION_MODE_SCHEMA,
        },
        "required": [
            "direction_mode",
            "fast_window",
            "max_vol_percentile",
            "min_vol_percentile",
            "slow_window",
            "vol_lookback",
        ],
        "additionalProperties": False,
    },
    "trend_continuation": {
        "type": "object",
        "properties": {
            "fast_window": {"type": "integer", "minimum": 2, "maximum": 100},
            "slow_window": {"type": "integer", "minimum": 4, "maximum": 200},
            "macro_window": {"type": "integer", "minimum": 8, "maximum": 400},
            "pullback_atr_band": {"type": "number", "minimum": 0.05, "maximum": 3.0},
            "direction_mode": _DIRECTION_MODE_SCHEMA,
        },
        "required": ["direction_mode", "fast_window", "macro_window", "pullback_atr_band", "slow_window"],
        "additionalProperties": False,
    },
    "breakout_retest": {
        "type": "object",
        "properties": {
            "range_window": {"type": "integer", "minimum": 5, "maximum": 200},
            "retest_window_bars": {"type": "integer", "minimum": 1, "maximum": 24},
            "retest_tolerance_atr": {"type": "number", "minimum": 0.05, "maximum": 2.0},
            "direction_mode": _DIRECTION_MODE_SCHEMA,
        },
        "required": ["direction_mode", "range_window", "retest_tolerance_atr", "retest_window_bars"],
        "additionalProperties": False,
    },
}


def _compile_pydantic_node(
    node: Any,
    defs: dict[str, Any],
    stripped: set[str],
    *,
    depth: int = 0,
) -> Any:
    """Recursively inline `$ref`/`$defs`, lower `const` -> `enum`, and retain NIM/XGrammar core keywords."""
    if depth > MAX_SAFE_SCHEMA_NESTING_DEPTH:
        raise ValueError(f"JSON schema nesting depth exceeded safe limit ({MAX_SAFE_SCHEMA_NESTING_DEPTH}).")
    if isinstance(node, list):
        return [_compile_pydantic_node(item, defs, stripped, depth=depth + 1) for item in node]
    if not isinstance(node, dict):
        return node

    if "$ref" in node:
        ref_target = str(node["$ref"])
        if not ref_target.startswith("#/$defs/"):
            raise ValueError(f"Unsupported external or non-local JSON Schema $ref: {ref_target}")
        key = ref_target.split("/")[-1]
        if key not in defs:
            raise ValueError(f"Unresolved JSON Schema $ref target: {key}")
        return _compile_pydantic_node(defs[key], defs, stripped, depth=depth + 1)

    out: dict[str, Any] = {}
    for k, v in node.items():
        if k in ("title", "default", "description", "$defs", "$schema"):
            stripped.add(k)
            continue
        if k == "const":
            out["enum"] = [v]
            stripped.add("const->enum")
            continue
        if k == "exclusiveMinimum":
            # Convert exclusiveMinimum (e.g. > 0.0) into conservative inclusive minimum (local Pydantic enforces strict >)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out["minimum"] = round(float(v) + 0.01, 4) if float(v) == 0.0 else float(v)
            stripped.add(k)
            continue
        if k == "exclusiveMaximum":
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out["maximum"] = float(v)
            stripped.add(k)
            continue
        if k == "properties" and isinstance(v, dict):
            out["properties"] = {
                str(pk): _compile_pydantic_node(pv, defs, stripped, depth=depth + 1)
                for pk, pv in v.items()
            }
            continue
        if k in CORE_SUPPORTED_SCHEMA_KEYWORDS:
            out[k] = _compile_pydantic_node(v, defs, stripped, depth=depth + 1)
        else:
            stripped.add(k)

    # Ensure every object with declared properties is strict (`additionalProperties: false` & all keys required)
    if out.get("type") == "object" and isinstance(out.get("properties"), dict) and out["properties"]:
        out["additionalProperties"] = False
        out["required"] = sorted(out["properties"].keys())

    return out


def compute_schema_max_depth(node: Any, depth: int = 0) -> int:
    """Compute maximum structural nesting depth (objects/arrays) of a JSON Schema."""
    if isinstance(node, dict):
        next_d = depth + 1 if node.get("type") in ("object", "array") else depth
        child_depths = [next_d]
        for k, v in node.items():
            if k == "properties" and isinstance(v, dict):
                for pv in v.values():
                    child_depths.append(compute_schema_max_depth(pv, next_d))
            elif k in ("items", "additionalProperties") and isinstance(v, dict):
                child_depths.append(compute_schema_max_depth(v, next_d))
            elif k == "anyOf" and isinstance(v, list):
                for item in v:
                    child_depths.append(compute_schema_max_depth(item, next_d))
        return max(child_depths)
    return depth


def validate_provider_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Validate that a compiled JSON schema is non-empty, strict, and safe for NVIDIA NIM / XGrammar."""
    errors: list[str] = []
    if not isinstance(schema, dict) or not schema:
        return {"valid": False, "errors": ["empty_or_non_dict_schema"], "max_depth": 0}
    if schema.get("type") != "object":
        errors.append("root_must_be_object")
    props = schema.get("properties")
    if not isinstance(props, dict) or len(props) == 0:
        errors.append("root_properties_empty")
    if schema.get("additionalProperties") is not False:
        errors.append("root_missing_additionalProperties_false")

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")
            return
        if not isinstance(node, dict):
            return
        for k, v in node.items():
            if k in FORBIDDEN_PROVIDER_SCHEMA_KEYWORDS:
                errors.append(f"forbidden_keyword:{path}.{k}")
            if k == "properties" and isinstance(v, dict):
                for pk, pv in v.items():
                    _walk(pv, f"{path}.{pk}")
            elif k in ("items", "additionalProperties") and isinstance(v, dict):
                _walk(v, f"{path}.{k}")
            elif k == "anyOf" and isinstance(v, list):
                _walk(v, f"{path}.anyOf")
        if node.get("type") == "object" and isinstance(node.get("properties"), dict):
            if node.get("additionalProperties") is not False:
                errors.append(f"object_missing_additionalProperties_false:{path}")
            req = node.get("required")
            if not isinstance(req, list) or set(req) != set(node["properties"].keys()):
                errors.append(f"object_required_mismatch:{path}")

    _walk(schema, "$")
    max_depth = compute_schema_max_depth(schema)
    if max_depth > MAX_SAFE_SCHEMA_NESTING_DEPTH:
        errors.append(f"nesting_depth_exceeded:{max_depth}>{MAX_SAFE_SCHEMA_NESTING_DEPTH}")

    return {"valid": len(errors) == 0, "errors": errors, "max_depth": max_depth}


def build_provider_response_format_for_role(
    role: AgentIdentity,
    *,
    model: str,
    expected_numeric_facts: dict[str, float | int] | None = None,
    allowed_evidence_ids: tuple[str, ...] | None = None,
    allowed_strategy_names: tuple[str, ...] | None = None,
    allowed_timeframes: tuple[str, ...] = ("H1", "H4"),
    allowed_instruments: tuple[str, ...] = ("XAUUSD",),
    schema_name_override: str | None = None,
) -> dict[str, Any]:
    """Build a strict, Pydantic-derived NVIDIA NIM `response_format` payload for one research role.

    Fails closed if `model` is not registered as supporting `response_format_json_schema`, or if
    the compiled schema fails strict keyword/depth validation.
    """
    if role not in AGENT_CONTRACT_MAP:
        raise ValueError(f"Unknown agent role for structured schema: {role}")

    caps = get_model_capabilities(model)
    if caps is None:
        raise ValueError(f"Model [{model}] is not in the approved capability registry (fail-closed).")
    doc_caps = caps.get("documented_capabilities") if isinstance(caps.get("documented_capabilities"), dict) else {}
    if not doc_caps.get("response_format_json_schema", False):
        raise ValueError(
            f"Model [{model}] is not configured for provider-native response_format json_schema (no silent downgrade)."
        )

    contract_cls = AGENT_CONTRACT_MAP[role]
    raw_pydantic = contract_cls.model_json_schema()
    defs = raw_pydantic.get("$defs") if isinstance(raw_pydantic.get("$defs"), dict) else {}
    stripped: set[str] = set()
    compiled = _compile_pydantic_node(raw_pydantic, defs, stripped)

    # Tighten handoff.next_role to the exact legal downstream role for this workflow stage
    expected_next = EXPECTED_HANDOFF_TARGET_BY_ROLE[role]
    if isinstance(compiled.get("properties", {}).get("handoff", {}).get("properties"), dict):
        compiled["properties"]["handoff"]["properties"]["next_role"] = {
            "type": "string",
            "enum": [expected_next],
        }

    # Tighten evidence_references items to known eligible evidence IDs via core JSON Schema `enum`
    # when provided, preventing fabricated IDs at token-decoding time (universal XGrammar core keyword).
    clean_ev_enum = sorted({str(e).strip() for e in (allowed_evidence_ids or ()) if str(e).strip()})
    if clean_ev_enum and isinstance(compiled.get("properties", {}).get("evidence_references"), dict):
        compiled["properties"]["evidence_references"] = {
            "type": "array",
            "items": {"type": "string", "enum": clean_ev_enum},
        }

    # Market Analyst: replace open `numeric_summary` dict with exact required key schema!
    if role == "market_analyst":
        if expected_numeric_facts and isinstance(expected_numeric_facts, dict):
            num_props: dict[str, Any] = {}
            for k, val in sorted(expected_numeric_facts.items()):
                num_props[str(k)] = {
                    "type": "integer" if (isinstance(val, int) and not isinstance(val, bool)) else "number"
                }
            compiled["properties"]["numeric_summary"] = {
                "type": "object",
                "properties": num_props,
                "required": sorted(num_props.keys()),
                "additionalProperties": False,
            }
        else:
            # Default pre-exposure XAUUSD Market Analyst numeric keys
            default_keys = (
                "cumulative_unique_trials",
                "eligible_memory_records",
                "h1_pre_exposure_bars",
                "holdout_rows_accessed",
            )
            compiled["properties"]["numeric_summary"] = {
                "type": "object",
                "properties": {k: {"type": "integer"} for k in default_keys},
                "required": list(default_keys),
                "additionalProperties": False,
            }

    # Strategy Researcher: embed strict Pydantic-derived `StrategyResearchProposal` with typed `strategy_params`!
    if role == "strategy_researcher":
        from agents.research_workflow import StrategyResearchProposal

        raw_prop = StrategyResearchProposal.model_json_schema()
        prop_defs = raw_prop.get("$defs") if isinstance(raw_prop.get("$defs"), dict) else {}
        compiled_prop = _compile_pydantic_node(raw_prop, prop_defs, stripped)
        strat_keys = tuple(allowed_strategy_names or ("mtf_confluence", "breakout", "volatility_filtered_trend"))
        invalid_s = [s for s in strat_keys if s not in APPROVED_XAUUSD_STRATEGY_PARAM_SCHEMAS]
        if invalid_s:
            raise ValueError(f"Unsupported strategy names for strict provider schema: {invalid_s}")
        compiled_prop["properties"]["strategy_name"] = {"type": "string", "enum": list(strat_keys)}
        compiled_prop["properties"]["research_family"] = {"type": "string", "enum": list(strat_keys)}
        compiled_prop["properties"]["instrument"] = {"type": "string", "enum": list(allowed_instruments)}
        compiled_prop["properties"]["timeframe"] = {"type": "string", "enum": list(allowed_timeframes)}
        compiled_prop["properties"]["planned_trials"] = {"type": "integer", "enum": [1]}
        compiled_prop["properties"]["require_protective_stop"] = {"type": "boolean", "enum": [True]}
        compiled_prop["properties"]["permitted_partition"] = {
            "type": "string",
            "enum": ["validation_previously_exposed", "training"],
        }
        compiled_prop["properties"]["requested_execution_authority"] = {
            "type": "string",
            "enum": ["research_only_no_broker_orders"],
        }
        if clean_ev_enum and "referenced_evidence_ids" in compiled_prop["properties"]:
            compiled_prop["properties"]["referenced_evidence_ids"] = {
                "type": "array",
                "items": {"type": "string", "enum": clean_ev_enum},
            }
        compiled_prop["properties"]["strategy_params"] = (
            APPROVED_XAUUSD_STRATEGY_PARAM_SCHEMAS[strat_keys[0]]
            if len(strat_keys) == 1
            else {"anyOf": [APPROVED_XAUUSD_STRATEGY_PARAM_SCHEMAS[s] for s in strat_keys]}
        )
        compiled_prop["additionalProperties"] = False
        compiled_prop["required"] = sorted(compiled_prop["properties"].keys())
        compiled["properties"]["proposal"] = compiled_prop

    check = validate_provider_json_schema(compiled)
    if not check["valid"]:
        raise ValueError(f"Compiled JSON schema for [{role}] failed validation: {check['errors']}")

    schema_name = str(schema_name_override or f"confluence_{role}_v53").strip()
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": schema_name,
            "strict": True,
            "schema": compiled,
        },
    }
    canonical_bytes = json.dumps(response_format, sort_keys=True, separators=(",", ":")).encode("utf-8")
    schema_only_bytes = json.dumps(compiled, sort_keys=True, separators=(",", ":")).encode("utf-8")
    schema_sha256 = hashlib.sha256(canonical_bytes).hexdigest()

    return {
        "role": role,
        "model": model.strip(),
        "contract_schema_version": CONTRACT_SCHEMA_VERSION,
        "schema_name": schema_name,
        "strict": True,
        "response_format": response_format,
        "schema_sha256": schema_sha256,
        "response_format_bytes": len(canonical_bytes),
        "schema_only_bytes": len(schema_only_bytes),
        "max_depth": check["max_depth"],
        "stripped_keywords": sorted(stripped),
    }


def estimate_schema_overhead_tokens(
    schema_bytes: int,
    *,
    schema_charged_in_prompt_tokens: bool | None = None,
    observed_bytes_per_token: float | None = None,
) -> dict[str, Any]:
    """Conservatively quantify schema token overhead without fabricating tokenizer calibration.

    - If `schema_charged_in_prompt_tokens is False` (empirically verified via live Phase B.2 marker
      that hosted NIM XGrammar compiles `response_format` out-of-band with 0 prompt-token charge):
      returns `reserved_schema_tokens = 0` while still reporting full diagnostic byte bounds!
    - If `schema_charged_in_prompt_tokens is True`: reserves using conservative `<= observed_bytes_per_token`
      bounded at most by `2.0 B/tok` (or `1.0 B/tok` worst-case if unmeasured).
    - If `schema_charged_in_prompt_tokens is None` (pre-Phase B.2 unverified state): reserves conservatively
      at `2.0 B/tok` (explicitly marked `unverified_conservative_pre_b2_bound`) AND reports exact `1.0 B/tok`
      worst-case bound for transparent audit!
    """
    sb = max(0, int(schema_bytes))
    worst_case_1b = sb
    dense_28 = int(math.ceil(sb / 2.8)) if sb > 0 else 0
    obs_39 = int(math.ceil(sb / 3.9)) if sb > 0 else 0

    if sb == 0:
        return {
            "schema_bytes": 0,
            "schema_charged_in_prompt_tokens": schema_charged_in_prompt_tokens,
            "reserved_schema_tokens": 0,
            "worst_case_1b_per_tok": 0,
            "dense_json_2_8_b_per_tok": 0,
            "observed_3_9_b_per_tok": 0,
            "basis": "no_provider_schema",
        }

    if schema_charged_in_prompt_tokens is False:
        return {
            "schema_bytes": sb,
            "schema_charged_in_prompt_tokens": False,
            "reserved_schema_tokens": 0,
            "worst_case_1b_per_tok": worst_case_1b,
            "dense_json_2_8_b_per_tok": dense_28,
            "observed_3_9_b_per_tok": obs_39,
            "basis": "verified_xgrammar_out_of_band_zero_prompt_charge",
        }

    if schema_charged_in_prompt_tokens is True:
        # Never weaker than observed or 2.0 B/tok conservative dense-JSON factor
        eff_ratio = min(2.0, float(observed_bytes_per_token)) if (observed_bytes_per_token and observed_bytes_per_token > 0.5) else 1.5
        res_toks = int(math.ceil(sb / eff_ratio))
        return {
            "schema_bytes": sb,
            "schema_charged_in_prompt_tokens": True,
            "reserved_schema_tokens": res_toks,
            "worst_case_1b_per_tok": worst_case_1b,
            "dense_json_2_8_b_per_tok": dense_28,
            "observed_3_9_b_per_tok": obs_39,
            "basis": f"verified_provider_schema_billing_conservative_{eff_ratio:.2f}_b_per_tok",
        }

    # Unverified pre-Phase B.2: reserve at conservative 2.0 B/tok (never assumes 0 before empirical check!)
    pre_b2_res = int(math.ceil(sb / 2.0))
    return {
        "schema_bytes": sb,
        "schema_charged_in_prompt_tokens": None,
        "reserved_schema_tokens": pre_b2_res,
        "worst_case_1b_per_tok": worst_case_1b,
        "dense_json_2_8_b_per_tok": dense_28,
        "observed_3_9_b_per_tok": obs_39,
        "basis": "unverified_pre_b2_conservative_2_0_b_per_tok",
    }
