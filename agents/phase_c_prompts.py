"""CONFLUENCE AI — Canonical Five-Agent v5.3 Prompt Builders, Pydantic Schema Derivation & Headroom Auditor.

Provides deterministic, Pydantic-derived, schema-exact prompt builders for all five research agents
operating under `confluence-agent-contract-v5.3`:
  1. Market Analyst (`market_analyst`)
  2. Strategy Researcher (`strategy_researcher`)
  3. Risk Analyst (`risk_analyst`)
  4. Backtest Reviewer (`backtest_reviewer`)
  5. Research Coordinator (`research_coordinator`)

Design invariants (V2.2.0 / Operation Synapse):
  - Single source of truth: `derive_v53_contract_spec(role)` programmatically extracts every required
    field, JSON type, string-array item type (`list[str]` — never objects or mixed types), nested
    structure (`AgentHandoffContract`, `StrategyResearchProposal`), enum/const literal, cardinality,
    string length bound, numeric bound, and `additionalProperties: false` constraint directly from
    Pydantic v2 JSON schemas (`AGENT_CONTRACT_MAP` & `StrategyResearchProposal`).
  - Explicitly forbids object-valued list elements (`String-only arrays(["s1","s2"],NEVER {} objs/bare str)`)
    with a literal example (`"findings":["fact1","fact2"]`) to prevent Nemotron Attempt-2 style
    `list[dict]` responses without weakening strict local Pydantic validation or introducing repair.
  - Explicitly forbids sealed holdout testing/validation, live deployment advice, broker orders,
    and automatic promotion; optional bounded operator `research_objective` context is strictly
    validated through `validate_research_objective_scope()` before inclusion.
  - Preserves conservative `worst_case_utf8_byte_fallback` (`raw_bytes + 128`) untouched while
    guaranteeing positive output headroom across ALL five roles under BOTH observed (~3.9 B/tok)
    and conservative stress-case (2.8 B/tok) response bounds within the 12,000-token grant ceiling.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from agents.evidence_guard import validate_research_objective_scope
from agents.providers.bounded_transport import ROLE_LIMITS, STREAMING_RESEARCH
from agents.providers.structured_schema import estimate_schema_overhead_tokens
from agents.research_context import format_mt5_spread_points_summary
from agents.research_workflow import StrategyResearchProposal
from agents.structured_contracts import (
    AGENT_CONTRACT_MAP,
    CONTRACT_SCHEMA_VERSION,
    AgentIdentity,
    validate_agent_contract_response,
)
from agents.token_architecture import estimate_input_for_model

PHASE_C_PROMPT_CONTRACT_VERSION = "phase-c-prompts-v5.3.3"
COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION = "phase-c-compact-prompts-v1.1"

# Explicit research-only & pre-exposure scope rule embedded in all five prompts (Sections 8, 9)
RESEARCH_ONLY_SCOPE_RULE = (
    "Pre-exposure train/val only;holdout locked(no holdout val/test);no broker/deploy/promote."
)

# Explicit single-object minified JSON + plain-string array item example (Sections 7, 10)
MINIFIED_JSON_FORMAT_RULE = (
    '1 single-line JSON(no \\n/indent/fences);<=75c/str;e.g."findings":["f1","f2"].'
)

# Maximum verbatim UTF-8 byte allowance for an operator research objective in NVIDIA Hybrid mode
# so the full objective fits cleanly in Agent 1 (>=680 tok) & Agent 2 (>=1,250 tok) without silent truncation
# under untouched `worst_case_utf8_byte_fallback` (`raw_bytes + 128`).
MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES = 520

# Explicit string-array vs object-array vs bare-string disambiguation rule (Section 7)
ARRAY_TYPE_PREFIX = 'Str arrays(["a","b"],NEVER {} objs/str):'

# Prohibited outbound tokens that must NEVER appear in any prompt sent to an external provider
FORBIDDEN_OUTBOUND_PROMPT_TOKENS: tuple[str, ...] = (
    "nvapi-",
    "bearer ",
    "api_key",
    "bridge_secret",
    "mt5_bridge.key",
    "password",
    "account_login",
    "account_number",
    "metaquotes",
    "confluence-data",
    "c:\\",
    "e:\\",
    "holdout_sealed",
    "protected_holdout",
    "final_holdout",
)

# Conservative minimum effective output allowances under worst_case_utf8_byte_fallback
# Upgraded in V2.2.0 so Strategy Researcher has >= 980 tokens even under worst-case inputs,
# eliminating the previous 104-token stress-case shortfall completely.
MIN_OUTPUT_HEADROOM_BY_ROLE: dict[AgentIdentity, int] = {
    "market_analyst": 680,
    "strategy_researcher": 980,
    "risk_analyst": 650,
    "backtest_reviewer": 1100,
    "research_coordinator": 650,
}

# Compact semantic v1 responses are ~120-250 tokens (~3x smaller than full 12-32 key v5.3 JSON);
# conservative minimums still guarantee >= 3x output headroom even with a 520-byte verbatim objective.
MIN_COMPACT_OUTPUT_HEADROOM_BY_ROLE: dict[AgentIdentity, int] = {
    "market_analyst": 600,
    "strategy_researcher": 700,
    "risk_analyst": 600,
    "backtest_reviewer": 850,
    "research_coordinator": 600,
}

# Expected max bytes for sanitized handoff excerpts passed between agents
MAX_HANDOFF_EXCERPT_BYTES: dict[AgentIdentity, int] = {
    "market_analyst": 0,
    "strategy_researcher": 220,
    "risk_analyst": 95,
    "backtest_reviewer": 70,
    "research_coordinator": 210,
}

# Expected handoff next_role per agent (derived workflow graph)
EXPECTED_HANDOFF_NEXT_ROLE: dict[AgentIdentity, str] = {
    "market_analyst": "strategy_researcher",
    "strategy_researcher": "risk_analyst",
    "risk_analyst": "deterministic_validator",
    "backtest_reviewer": "research_coordinator",
    "research_coordinator": "operator_review",
}


def _extract_enums_from_schema(prop_schema: dict[str, Any]) -> list[Any]:
    """Extract const / enum literal values from a JSON schema property node."""
    vals: list[Any] = []
    if "const" in prop_schema:
        vals.append(prop_schema["const"])
    if isinstance(prop_schema.get("enum"), list):
        vals.extend(prop_schema["enum"])
    return vals


def _extract_field_descriptor(name: str, prop_schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """Normalize a single Pydantic JSON schema property into an inspectable contract descriptor."""
    resolved = dict(prop_schema)
    ref = resolved.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        def_name = ref.split("#/$defs/", 1)[1]
        if def_name in defs:
            resolved = dict(defs[def_name])

    ptype = resolved.get("type")
    if ptype is None and isinstance(resolved.get("anyOf"), list):
        types = [opt.get("type") for opt in resolved["anyOf"] if isinstance(opt, dict) and opt.get("type")]
        ptype = "|".join(types) if types else "any"

    desc: dict[str, Any] = {
        "name": name,
        "type": ptype or "any",
        "enums": _extract_enums_from_schema(resolved),
    }
    if ptype == "array":
        items = resolved.get("items") if isinstance(resolved.get("items"), dict) else {}
        desc["item_type"] = items.get("type", "any")
        if "minItems" in resolved:
            desc["min_items"] = resolved["minItems"]
        if "maxItems" in resolved:
            desc["max_items"] = resolved["maxItems"]
    if ptype == "string":
        if "minLength" in resolved:
            desc["min_length"] = resolved["minLength"]
        if "maxLength" in resolved:
            desc["max_length"] = resolved["maxLength"]
    if ptype in ("number", "integer"):
        for k in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
            if k in resolved:
                desc[k] = resolved[k]
    if ptype == "object":
        desc["additional_properties_forbidden"] = resolved.get("additionalProperties") is False
        if isinstance(resolved.get("properties"), dict):
            desc["nested_fields"] = sorted(resolved["properties"].keys())
    return desc


def derive_v53_contract_spec(role: AgentIdentity) -> dict[str, Any]:
    """Programmatically derive authoritative v5.3 contract specification directly from Pydantic schemas.

    Eliminates manually duplicated schema definitions that could drift from runtime validators.
    """
    contract_cls = AGENT_CONTRACT_MAP[role]
    schema = contract_cls.model_json_schema()
    defs = schema.get("$defs") if isinstance(schema.get("$defs"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = list(schema.get("required") or [])

    fields_map: dict[str, dict[str, Any]] = {}
    string_fields: list[str] = []
    string_array_fields: list[str] = []
    numeric_fields: list[str] = []
    bool_fields: list[str] = []
    object_fields: list[str] = []
    required_string_enums: list[str] = [role, EXPECTED_HANDOFF_NEXT_ROLE[role]]

    for fname, fschema in props.items():
        desc = _extract_field_descriptor(fname, fschema, defs)
        fields_map[fname] = desc
        ftype = desc["type"]
        if ftype == "string":
            string_fields.append(fname)
        elif ftype == "array" and desc.get("item_type") == "string":
            string_array_fields.append(fname)
        elif ftype in ("number", "integer"):
            numeric_fields.append(fname)
        elif ftype == "boolean":
            bool_fields.append(fname)
        elif ftype == "object":
            object_fields.append(fname)

        for ev in desc.get("enums") or []:
            if isinstance(ev, str) and ev not in required_string_enums:
                required_string_enums.append(ev)

    # Include nested handoff.required_checks as a mandatory string-array field
    if "required_checks" not in string_array_fields:
        string_array_fields.append("required_checks")

    nested_proposal: dict[str, Any] | None = None
    if role == "strategy_researcher":
        pschema = StrategyResearchProposal.model_json_schema()
        pdefs = pschema.get("$defs") if isinstance(pschema.get("$defs"), dict) else {}
        pprops = pschema.get("properties") if isinstance(pschema.get("properties"), dict) else {}
        pfields: dict[str, dict[str, Any]] = {}
        for pfname, pfschema in pprops.items():
            pdesc = _extract_field_descriptor(pfname, pfschema, pdefs)
            pfields[pfname] = pdesc
            if pdesc["type"] == "array" and pdesc.get("item_type") == "string":
                if pfname not in string_array_fields:
                    string_array_fields.append(pfname)
            for ev in pdesc.get("enums") or []:
                # Pre-exposure validation workflow intentionally locks permitted_partition to validation_previously_exposed
                if pfname == "permitted_partition" and ev != "validation_previously_exposed":
                    continue
                if isinstance(ev, str) and ev not in required_string_enums:
                    required_string_enums.append(ev)
        # XAUUSD & H1/H4 are enforced for our XAUUSD pre-exposure scope
        for scoped_enum in ("XAUUSD", "H1", "H4"):
            if scoped_enum not in required_string_enums:
                required_string_enums.append(scoped_enum)
        nested_proposal = {
            "model": "StrategyResearchProposal",
            "additional_properties_forbidden": pschema.get("additionalProperties") is False,
            "all_fields": list(pprops.keys()),
            "required_fields": list(pschema.get("required") or []),
            "fields": pfields,
        }

    spec: dict[str, Any] = {
        "role": role,
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
        "contract_class": contract_cls.__name__,
        "additional_properties_forbidden": schema.get("additionalProperties") is False,
        "all_fields": list(props.keys()),
        "required_fields": required,
        "string_fields": string_fields,
        "string_array_fields": string_array_fields,
        "numeric_fields": numeric_fields,
        "bool_fields": bool_fields,
        "object_fields": object_fields,
        "required_enums": required_string_enums,
        "fields": fields_map,
        "nested_proposal": nested_proposal,
    }
    spec["spec_fingerprint"] = hashlib.sha256(
        json.dumps(spec, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]
    return spec


# Programmatically derived lookup tables (single source of truth; zero hand-maintained drift)
DERIVED_CONTRACT_SPECS: dict[AgentIdentity, dict[str, Any]] = {
    role: derive_v53_contract_spec(role) for role in AGENT_CONTRACT_MAP
}

REQUIRED_ROLE_ENUMS: dict[AgentIdentity, tuple[str, ...]] = {
    role: tuple(spec["required_enums"]) for role, spec in DERIVED_CONTRACT_SPECS.items()
}

REQUIRED_ARRAY_FIELDS_BY_ROLE: dict[AgentIdentity, tuple[str, ...]] = {
    role: tuple(spec["string_array_fields"]) for role, spec in DERIVED_CONTRACT_SPECS.items()
}


def verify_outbound_prompt_safety(text: str) -> None:
    """Fail closed if any secret, private path, account identifier, or holdout token appears outbound."""
    low = str(text or "").lower()
    for tok in FORBIDDEN_OUTBOUND_PROMPT_TOKENS:
        if tok in low:
            raise ValueError(f"Forbidden outbound prompt token detected: [{tok}]")


def _sanitize_bounded_objective(
    research_objective: str | None,
    *,
    max_chars: int = 96,
    allow_truncation: bool = True,
) -> str | None:
    """Validate an optional operator research objective as untrusted scope context.

    When `allow_truncation=False` (used by strict `schema_constrained` NVIDIA Hybrid runs),
    preserves the complete normalized objective verbatim up to `MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES`
    and raises `ValueError` rather than silently truncating an oversized objective.
    """
    raw = " ".join(str(research_objective or "").replace("\r\n", "\n").replace("\r", "\n").split()).strip()
    if not raw:
        return None
    scope = validate_research_objective_scope(raw)
    if not scope["valid"]:
        raise ValueError(f"Research objective violated permitted scope: {','.join(scope['violations'])}")
    verify_outbound_prompt_safety(raw)
    if not allow_truncation:
        raw_bytes = len(raw.encode("utf-8"))
        if raw_bytes > max_chars:
            raise ValueError(
                f"Research objective ({raw_bytes} UTF-8 bytes) exceeds the {max_chars}-byte NVIDIA Hybrid "
                f"inference budget allowance; shorten the objective instead of silently truncating it."
            )
        return raw
    return _trim_words(raw, max_chars)


def _select_compact_ev_ids(refs: list[str], limit: int = 3) -> list[str]:
    """Deterministically pick traceable evidence IDs, preferring canonical short mem-/ev: IDs."""
    uniq = list(dict.fromkeys(r.strip() for r in refs if isinstance(r, str) and r.strip()))
    ranked = sorted(
        uniq,
        key=lambda s: (
            0 if s.startswith("ev:bt:") else (1 if s.startswith("ev:") else (2 if s.startswith("mem-") else 3)),
            len(s),
            s,
        ),
    )
    return ranked[:limit]


def _compact_tested_signature(sig: str) -> str:
    """Deterministically compact a tested-configuration signature while retaining every parameter value."""
    return (
        str(sig)
        .replace("volatility_filtered_trend", "vft")
        .replace("mtf_confluence", "mtf")
        .replace("breakout_retest", "bret")
        .replace("breakout", "brk")
        .replace("direction_mode=", "d=")
        .replace("bidirectional", "bi")
        .replace("long_only", "long")
        .replace("short_only", "short")
        .replace("entry_window=", "ew=")
        .replace("exit_window=", "xw=")
        .replace("htf_bar_ratio=", "r=")
        .replace("htf_fast_bars=", "hf=")
        .replace("htf_slow_bars=", "hs=")
        .replace("ltf_fast_window=", "lf=")
        .replace("ltf_slow_window=", "ls=")
        .replace("fast_window=", "fw=")
        .replace("slow_window=", "sw=")
        .replace("vol_lookback=", "vl=")
        .replace("min_vol_percentile=", "vmin=")
        .replace("max_vol_percentile=", "vmax=")
    )


def _trim_words(text: Any, max_chars: int) -> str:
    """Deterministically trim text to <= max_chars on a clean word boundary (no mid-word cuts)."""
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[:max_chars].rsplit(" ", 1)[0].strip()
    return cut if len(cut) >= max(8, max_chars // 2) else cleaned[:max_chars].strip()


def _compact_gate_code(gate: str) -> str:
    """Compact verbose gate IDs deterministically while preserving gate number and meaning."""
    g = str(gate or "").strip()
    mapping = {
        "G1_minimum_sample_size": "G1_sample",
        "G2_positive_validation_return": "G2_val_net",
        "G3_cost_stress_1_5x": "G3_cost15x",
        "G4_drawdown_ceiling": "G4_dd",
        "G5_benchmark_comparison": "G5_bench",
        "G6_statistical_reliability": "G6_stats",
        "G7_risk_and_stop_integrity": "G7_risk",
    }
    return mapping.get(g, g[:20])


def build_market_analyst_v53_prompt(
    bundle: dict[str, Any],
    *,
    research_objective: str | None = None,
    schema_constrained: bool = False,
) -> tuple[str, str]:
    """Agent 1 (`market_analyst`, ROLE_LIMIT=2000): Pydantic-derived 12-key contract & plain-string array guarantee."""
    if schema_constrained:
        # Provider enforces exact JSON Schema via `response_format` — avoid duplicating schema prose (vLLM #42110)
        # while freeing byte headroom to pass the complete operator objective verbatim without truncation.
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} market_analyst;XAUUSD val=dev,USD,1pt=$0.01. "
            "1 single-line JSON(0 newlines/indent,<=60c/str,2-3 findings,1-2 unc/risk,2 lim,contradictions=[],exact ev&nums)."
        )
    else:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} XAUUSD val=dev,USD,1pt=$0.01(10pts=1pip). "
            f"{MINIFIED_JSON_FORMAT_RULE} "
            f'Str:agent_identity="market_analyst",schema_version="{CONTRACT_SCHEMA_VERSION}",'
            "proposed_research_action(train/val). "
            f"{ARRAY_TYPE_PREFIX}evidence_references(ev),findings(3),"
            "uncertainty(1-2),limitations(2:dev,holdout),contradictions([]),risk_concerns(1-2). "
            "Num:confidence(0..1). "
            'Obj:handoff={"next_role":"strategy_researcher","summary":"str","required_checks":["s1","s2"]},'
            "numeric_summary={copy nums}."
        )

    tf_compact: dict[str, str] = {}
    for tf, stats in bundle["tf_stats"].items():
        sp_info = format_mt5_spread_points_summary(stats["train_mean_spread_pts"], symbol="XAUUSD")
        if schema_constrained:
            tf_compact[tf] = (
                f"{stats['bars']},ac={stats['train_lag1_autocorr']:.2f},"
                f"atr{stats['train_mean_atr_pct']:.2f}%,"
                f"{sp_info['spread_pts']}pt(${sp_info['spread_price_units']:.2f})"
            )
        else:
            tf_compact[tf] = (
                f"{stats['bars']}b,ac={stats['train_lag1_autocorr']:.3f},"
                f"atr={stats['train_mean_atr_pct']:.2f}%,"
                f"sp={sp_info['spread_pts']}pt(${sp_info['spread_price_units']:.3f})"
            )

    fams = bundle["family_compact"]
    prom_limit = 1 if schema_constrained else 2
    prom = sorted([k for k, v in fams.items() if v["prom"] > 0], key=lambda k: fams[k]["best_val_usd"], reverse=True)[:prom_limit]
    avoid = [k for k, v in fams.items() if v["neg"] > 0 or v["dd_breach"] > 0][:1]
    selected_ev_ids = ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"]
    mem_brief: dict[str, str] = {}
    for fk in [*prom, *avoid]:
        fd = fams[fk]
        mids = fd["mem_ids"]
        mid = next((m for m in mids if m.startswith("mem-")), mids[0] if mids else None)
        if not schema_constrained and mid and mid not in selected_ev_ids and len(selected_ev_ids) < 3:
            selected_ev_ids.append(mid)
        mem_key = _compact_tested_signature(fk) if schema_constrained else fk
        mem_brief[mem_key] = f"{fd['prom']}/{fd['obs']},${fd['best_val_usd']:.0f},dd{fd['max_dd_pct']:.1f}%"

    user_obj: dict[str, Any] = {
        "ev": selected_ev_ids,
        "nums": bundle["expected_a1_numeric"],
        "tfs": tf_compact,
        "mem": mem_brief,
    }
    safe_obj = (
        _sanitize_bounded_objective(research_objective, max_chars=MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES, allow_truncation=False)
        if schema_constrained
        else _sanitize_bounded_objective(research_objective, max_chars=56, allow_truncation=True)
    )
    if safe_obj:
        user_obj["obj"] = safe_obj

    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_strategy_researcher_v53_prompt(
    bundle: dict[str, Any],
    a1_out: dict[str, Any],
    *,
    research_objective: str | None = None,
    schema_constrained: bool = False,
) -> tuple[str, str]:
    """Agent 2 (`strategy_researcher`, ROLE_LIMIT=3000): 16-key + 16-key proposal with >=1,040 tok headroom."""
    if schema_constrained:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Role:strategy_researcher. Propose 1 UNSEEN XAUUSD idea(M15/H1/H4, "
            "approved prims only, !tested, no code/deploy). Ensure research_family==strategy_name, "
            "exit_window<entry_window or fast<slow, min_vol<max_vol, stop_atr_mult 1.5-3.0, max_risk_per_trade_pct 0.2-0.5, "
            "falsification_criteria>=10c, rationale>=10c. "
            "Output 1 compact single-line JSON (zero newlines/indent, <=70c/str, 2 findings, 1-2 uncertainty/limitations/risk, contradictions=[])."
        )
    else:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} 1 UNSEEN XAUUSD idea(no tested/mean_rev/M15/code);USD. "
            f"{MINIFIED_JSON_FORMAT_RULE} "
            f'Str:agent_identity="strategy_researcher",schema_version="{CONTRACT_SCHEMA_VERSION}",'
            "proposed_research_action,baseline_reference,single_changed_factor,falsification_criteria(>=10c). "
            f"{ARRAY_TYPE_PREFIX}evidence_references(ev),findings(2),uncertainty(1-2),"
            "limitations(1-2),contradictions([]),risk_concerns(1-2). "
            "Num:confidence(0..1),required_sample_size(int>=30). "
            'Obj:handoff={"next_role":"risk_analyst","summary":"str","required_checks":["s1","s2"]},'
            "proposal={16 keys:Str proposal_id,hypothesis_id,research_family,strategy_name(prims),"
            'instrument="XAUUSD",timeframe("H1"|"H4"),permitted_partition="validation_previously_exposed",'
            'falsification_criteria,rationale(>=10c),requested_execution_authority="research_only_no_broker_orders";'
            "Obj strategy_params(prims,!tested);StrArr referenced_evidence_ids(ev);"
            "Bool require_protective_stop=true;Int planned_trials=1;Float stop_atr_mult(1.5-3),max_risk_per_trade_pct(0.2-0.5)}."
        )

    prims = {
        "dir": "bidirectional|long_only|short_only",
        "mtf_confluence": "htf_bar_ratio[2-16],htf_fast_bars<htf_slow_bars,ltf_fast_window<ltf_slow_window,direction_mode",
        "breakout": "entry_window[5-200],exit_window<entry,direction_mode",
        "volatility_filtered_trend": "fast_window<slow_window,vol_lookback[20-500],min_vol_percentile<max_vol_percentile,direction_mode",
    }
    prim_names = ("mtf_confluence", "breakout", "volatility_filtered_trend")
    tested_focus = [
        _compact_tested_signature(s)
        for s in bundle["tested_signatures"]
        if any(s.startswith(p + "@H1") or s.startswith(p + "@H4") or s.startswith(p + "@M15") for p in prim_names)
    ][:2]
    short_refs = [r for r in a1_out["evidence_references"] if isinstance(r, str) and len(r) <= 28]
    ev_ids = _select_compact_ev_ids(
        [*short_refs, "ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
        limit=3,
    )
    a1_ho = a1_out.get("handoff") or {}
    user_obj: dict[str, Any] = {
        "ev": ev_ids,
        "a1": {
            "sum": _trim_words(a1_ho.get("summary"), 36),
            "chk": [_trim_words(c, 16) for c in (a1_ho.get("required_checks") or [])[:1]],
            "f": [_trim_words(f, 30) for f in a1_out["findings"][:2]],
        },
        "prims": prims,
        "tested": tested_focus,
    }
    safe_obj = (
        _sanitize_bounded_objective(research_objective, max_chars=MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES, allow_truncation=False)
        if schema_constrained
        else _sanitize_bounded_objective(research_objective, max_chars=52, allow_truncation=True)
    )
    if safe_obj:
        user_obj["obj"] = safe_obj

    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_risk_analyst_v53_prompt(
    bundle: dict[str, Any],
    a2_out: dict[str, Any],
    *,
    schema_constrained: bool = False,
) -> tuple[str, str]:
    """Agent 3 (`risk_analyst`, ROLE_LIMIT=2000): Pydantic-derived 13-key risk audit contract."""
    if schema_constrained:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Role:risk_analyst. Audit Agent2:stops,sizing,DD<=5%,1.5x/2x costs,n>=30,N_trials; "
            "det risk engine authoritative;USD. Output 1 compact single-line JSON (zero newlines/indent, <=65c/str, "
            "2 findings, 1-2 uncertainty/limitations, 2 risk_concerns, contradictions=[])."
        )
    else:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Audit Agent2:stops,sizing,DD,1.5x/2x costs,n>=30,N_trials;det engine authoritative;USD. "
            f"{MINIFIED_JSON_FORMAT_RULE} "
            f'Str:agent_identity="risk_analyst",schema_version="{CONTRACT_SCHEMA_VERSION}",'
            "proposed_research_action,"
            'risk_verdict("APPROVE_FOR_BOUNDED_RESEARCH_ONLY"|"REVISE_BEFORE_RESEARCH"|"REJECT_INFEASIBLE"). '
            f"{ARRAY_TYPE_PREFIX}evidence_references(ev),findings(2),uncertainty(1-2),"
            "limitations(1-2),contradictions([]),risk_concerns(2:DD,costs). "
            "Num:confidence(0..1). Bool:deterministic_risk_engine_authoritative=true. "
            'Obj:handoff={"next_role":"deterministic_validator","summary":"str","required_checks":["s1","s2"]}.'
        )

    prop = a2_out["proposal"]
    a2_ho = a2_out.get("handoff") or {}
    user_obj = {
        "ev": _select_compact_ev_ids(list(a2_out["evidence_references"]), limit=2),
        "N": bundle["trials_before"],
        "lim": {"rk<=%": 1.0, "dd<=%": 5.0, "tr>=": 30},
        "prop": {
            "s": prop["strategy_name"],
            "tf": prop["timeframe"],
            "p": prop["strategy_params"],
            "sl_atr": prop["stop_atr_mult"],
            "rk%": prop["max_risk_per_trade_pct"],
            "tr": prop["planned_trials"],
            "sl": prop["require_protective_stop"],
        },
        "fac": _trim_words(a2_out["single_changed_factor"], 32),
        "a2_ho": _trim_words(a2_ho.get("summary"), 42),
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_backtest_reviewer_v53_prompt(
    a2_out: dict[str, Any],
    a3_out: dict[str, Any],
    bt_res: dict[str, Any],
    dsr_val: float | None,
    n_trials_after: int,
    *,
    schema_constrained: bool = False,
) -> tuple[str, str]:
    """Agent 4 (`backtest_reviewer`, ROLE_LIMIT=3000): Pydantic-derived 13-key deterministic metric review."""
    if schema_constrained:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Role:backtest_reviewer. Review ONLY authoritative det metrics; cite exact "
            "train/val/1.5x/2x/bench/stats; never fabricate or override qualification; distinguish dev vs independent proof; "
            "include ev:bt:phase_c_result in evidence_references. Output 1 compact single-line JSON (zero newlines/indent, "
            "<=70c/str, 2-3 findings, 1-2 uncertainty/risk, 2 limitations:dev&holdout, contradictions=[])."
        )
    else:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Review ONLY authoritative det metrics;cite exact train/val/1.5x/2x/bench/stats;"
            f"never fabricate/override qualification;distinguish dev vs independent proof;USD. "
            f"{MINIFIED_JSON_FORMAT_RULE} "
            f'Str:agent_identity="backtest_reviewer",schema_version="{CONTRACT_SCHEMA_VERSION}",'
            "proposed_research_action,"
            'review_verdict("INCONCLUSIVE_INSUFFICIENT_SAMPLE"|"INCONCLUSIVE_STATISTICAL_POWER"|'
            '"REJECTED_FAILED_GATES"|"RESEARCH_CANDIDATE_PENDING_CONFIRMATION"). '
            f"{ARRAY_TYPE_PREFIX}evidence_references(from ev incl ev:bt:phase_c_result),findings(3 plain sentences w/metrics),"
            "uncertainty(1-2),limitations(2:dev,holdout),contradictions([]),risk_concerns(1-2). "
            "Num:confidence(0..1). Bool:can_override_deterministic_qualification=false. "
            'Obj:handoff={"next_role":"research_coordinator","summary":"str","required_checks":["s1","s2"]}.'
        )

    ev_ids = _select_compact_ev_ids(["ev:bt:phase_c_result", *a2_out["evidence_references"]], limit=3)
    tm = bt_res["training_metrics"]
    vm = bt_res["validation_metrics"]
    cs = bt_res["cost_stress"]
    bm = bt_res["benchmark_comparison"]
    sv = bt_res["statistical_validation"]
    a3_ho = a3_out.get("handoff") or {}
    user_obj = {
        "ev": ev_ids,
        "a3_ho": _trim_words(a3_ho.get("summary"), 48),
        "strat": f"{bt_res['strategy_name']}@{bt_res['timeframe']}",
        "p": bt_res["params"],
        "tr": {
            "n": tm["trade_count"],
            "net": round(float(tm["net_profit_usd"]), 2),
            "dd%": round(float(tm["max_drawdown_pct"]), 2),
        },
        "val": {
            "n": vm["trade_count"],
            "net": round(float(vm["net_profit_usd"]), 2),
            "dd%": round(float(vm["max_drawdown_pct"]), 2),
            "pf": round(float(vm["profit_factor"]), 3) if vm.get("profit_factor") is not None else None,
            "exp": round(float(vm["expectancy_usd"]), 2),
        },
        "cost": {
            "1x": round(float(cs["1_0x_net_usd"]), 2),
            "1.5x": round(float(cs["1_5x_net_usd"]), 2),
            "2x": round(float(cs["2_0x_net_usd"]), 2),
            "ok15": bool(cs["survives_1_5x"]),
            "ok20": bool(cs["survives_2_0x"]),
        },
        "bm": {
            "plong": round(float(bm["passive_long_net_usd"]), 2),
            "em": round(float(bm["exposure_matched_net_usd"]), 2),
            "ok": bool(bm["benchmark_gate_passed"]),
        },
        "st": {
            "ci95": [
                round(float(sv["moving_block_bootstrap"]["ci95_low"]), 4)
                if sv["moving_block_bootstrap"].get("ci95_low") is not None
                else None,
                round(float(sv["moving_block_bootstrap"]["ci95_high"]), 4)
                if sv["moving_block_bootstrap"].get("ci95_high") is not None
                else None,
            ],
            "holm_p": round(float(sv["preliminary_holm"]["p_value_holm"]), 4)
            if sv["preliminary_holm"].get("p_value_holm") is not None
            else None,
            "holm_rej": bool(sv["preliminary_holm"].get("reject_null")),
            "dsr": round(float(dsr_val), 4) if dsr_val is not None else None,
            "N": n_trials_after,
        },
        "qual": {
            "st": bt_res["qualification"]["status"],
            "fail": [_compact_gate_code(g) for g in bt_res["qualification"].get("failed_gates", [])],
        },
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_research_coordinator_v53_prompt(
    a1_out: dict[str, Any],
    a2_out: dict[str, Any],
    a3_out: dict[str, Any],
    a4_out: dict[str, Any],
    bt_res: dict[str, Any],
    n_trials_after: int,
    *,
    schema_constrained: bool = False,
) -> tuple[str, str]:
    """Agent 5 (`research_coordinator`, ROLE_LIMIT=2000): Pydantic-derived 16-key synthesis & memory governance."""
    if schema_constrained:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Role:research_coordinator. Synthesize Agents1-4 & det results; govern memory; "
            "USD; never promote strategy or authorize execution. Output 1 compact single-line JSON (zero newlines/indent, "
            "<=65c/str, 2 findings, 2 consensus, 0-2 disagreements, 1-2 uncertainty/risk, 2 limitations, contradictions=[])."
        )
    else:
        system_prompt = (
            f"{RESEARCH_ONLY_SCOPE_RULE} Synthesize Agents1-4 & det results;govern memory;USD. "
            f"{MINIFIED_JSON_FORMAT_RULE} "
            f'Str:agent_identity="research_coordinator",schema_version="{CONTRACT_SCHEMA_VERSION}",'
            "proposed_research_action,"
            'strategy_eligibility("NO_VALIDATED_STRATEGY_AVAILABLE"|"INCONCLUSIVE"|"RESEARCH_CANDIDATE_ONLY"). '
            f"{ARRAY_TYPE_PREFIX}evidence_references(ev),findings(2),uncertainty(1-2),limitations(2),"
            "contradictions([]),risk_concerns(1-2),consensus(2),disagreements(0-2). "
            "Num:confidence(0..1). Bool:can_promote_strategy=false,can_authorize_execution_grant=false. "
            'Obj:handoff={"next_role":"operator_review","summary":"str","required_checks":["s1","s2"]}.'
        )

    ev_ids = _select_compact_ev_ids(["ev:bt:phase_c_result", *a4_out["evidence_references"]], limit=2)
    fail_short = [_compact_gate_code(g) for g in bt_res["qualification"].get("failed_gates", [])]
    user_obj = {
        "ev": ev_ids,
        "a1": _trim_words((a1_out.get("handoff") or {}).get("summary"), 36),
        "a2": f"{a2_out['proposal']['strategy_name']}@{a2_out['proposal']['timeframe']}:{_trim_words(a2_out['single_changed_factor'], 20)}",
        "a3": str(a3_out["risk_verdict"]),
        "a4": f"{a4_out['review_verdict']}:{_trim_words((a4_out.get('handoff') or {}).get('summary'), 30)}",
        "det": {
            "st": bt_res["qualification"]["status"],
            "val": round(float(bt_res["validation_metrics"]["net_profit_usd"]), 2),
            "s15": round(float(bt_res["cost_stress"]["1_5x_net_usd"]), 2),
            "dd%": round(float(bt_res["validation_metrics"]["max_drawdown_pct"]), 2),
            "fail": fail_short,
            "N": n_trials_after,
        },
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_phase_b2_diagnostic_prompt(pkg: dict[str, Any]) -> tuple[str, str]:
    """Build the isolated synthetic Phase B.2 structured-schema diagnostic prompt (`synth-stream-diag-v53-001`).

    Uses strictly synthetic diagnostic evidence (zero private market data, paths, accounts, or holdouts)
    paired with Pydantic-derived `response_format={"type": "json_schema", "json_schema": {"strict": True, ...}}`.
    Eliminates duplicate prose schema listings already enforced by `response_format` while preserving
    100% of synthetic evidence facts, IDs, and research-only scope constraints.
    """
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Synthetic diagnostic only (no live alpha). "
        "Output 1 compact single-line JSON on ONE line (ZERO newlines, ZERO indentation, ZERO markdown, <=55c/str, max 2 items/list). "
        "Use exact ev IDs, exact numeric_summary facts, 2 short findings, 1 uncertainty, 1 risk_concern, "
        "2 limitations(synthetic_only,holdout_locked), contradictions=[]."
    )
    sf = pkg["summary_facts"]
    f1 = sf["ev:synth:diag_trend_2026_01"]
    f2 = sf["ev:synth:diag_cost_2026_02"]
    user_obj = {
        "pkg": pkg["package_id"],
        "ev": pkg["evidence_ids"],
        "ev:synth:diag_trend_2026_01": {
            "sym": f1["instrument"],
            "tf": f1["timeframe"],
            "validation_trades": f1["validation_trades"],
            "minimum_required_trades": f1["minimum_required_trades"],
            "net_profit_usd": f1["net_profit_usd"],
            "max_drawdown_pct": f1["max_drawdown_pct"],
            "status": f1["status"],
        },
        "ev:synth:diag_cost_2026_02": {
            "comm_rt_usd": f2["commission_per_lot_round_turn_usd"],
            "slip_pts_ew": f2["slippage_points_each_way"],
        },
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_phase_b2c_compact_diagnostic_prompt(pkg: dict[str, Any]) -> tuple[str, str]:
    """Build the Phase B.2c compact semantic diagnostic prompt paired with `response_format={"type":"json_object"}`.

    Uses strictly synthetic diagnostic evidence (`synth-stream-diag-v53-001`) with a minimal 9-key flat
    compact semantic contract (`CompactMarketAnalystDiagV1`). Python deterministically assembles the full
    v5.3 metadata while the model provides genuine interpretation and exact numeric fact reproduction.
    """
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Synthetic diagnostic only(no live alpha). "
        "Return 1 compact JSON object with ONLY these exact keys(NO extra keys;plain string arrays ONLY,NEVER {} in arrays;<=70c/str):"
        '{"findings":["short plain text"],"risks":["short risk"],"uncertainty":["short unc"],'
        '"limitations":["synthetic_only","holdout_locked"],"evidence_refs":["exact_id_from_ev"],'
        '"confidence":0.6,"next_action":"short bounded research step","handoff_summary":"short handoff",'
        '"contradictions":[],"numeric_facts":{"validation_trades":28,"minimum_required_trades":30,"net_profit_usd":535.48,"max_drawdown_pct":1.57}}. '
        "Copy exact numeric_facts from input and select evidence_refs ONLY from input ev."
    )
    sf = pkg["summary_facts"]
    f1 = sf["ev:synth:diag_trend_2026_01"]
    f2 = sf["ev:synth:diag_cost_2026_02"]
    user_obj = {
        "pkg": pkg["package_id"],
        "ev": pkg["evidence_ids"],
        "facts": {
            "ev:synth:diag_trend_2026_01": {
                "sym": f1["instrument"],
                "tf": f1["timeframe"],
                "validation_trades": f1["validation_trades"],
                "minimum_required_trades": f1["minimum_required_trades"],
                "net_profit_usd": f1["net_profit_usd"],
                "max_drawdown_pct": f1["max_drawdown_pct"],
                "status": f1["status"],
            },
            "ev:synth:diag_cost_2026_02": {
                "comm_rt_usd": f2["commission_per_lot_round_turn_usd"],
                "slip_pts_ew": f2["slippage_points_each_way"],
            },
        },
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_market_analyst_compact_v1_prompt(
    bundle: dict[str, Any],
    *,
    research_objective: str | None = None,
) -> tuple[str, str]:
    """Agent 1 compact semantic prompt (`CompactMarketAnalystV1`, ROLE_LIMIT=2000)."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Role:MarketAnalyst(XAUUSD val=dev,USD,1pt=$0.01). "
        "Return 1 compact JSON object with ALL 9 exact top-level keys(NO extra/missing keys;1-3 short plain strings/list,<=75c/str;NEVER merge risks/uncertainty into findings;evidence_refs ONLY from input ev):"
        '{"findings":["short finding"],"risks":["short risk"],"uncertainty":["short unc"],'
        '"limitations":["dev_only","holdout_locked"],"evidence_refs":["exact_id_from_ev"],'
        '"confidence":0.55,"next_action":"short bounded step","handoff_summary":"short handoff","contradictions":[]}.'
    )
    tf_compact: dict[str, str] = {}
    for tf, stats in bundle["tf_stats"].items():
        sp_info = format_mt5_spread_points_summary(stats["train_mean_spread_pts"], symbol="XAUUSD")
        tf_compact[tf] = (
            f"{stats['bars']},ac={stats['train_lag1_autocorr']:.2f},"
            f"atr{stats['train_mean_atr_pct']:.2f}%,"
            f"{sp_info['spread_pts']}pt(${sp_info['spread_price_units']:.2f})"
        )
    fams = bundle["family_compact"]
    prom = sorted([k for k, v in fams.items() if v["prom"] > 0], key=lambda k: fams[k]["best_val_usd"], reverse=True)[:1]
    avoid = [k for k, v in fams.items() if v["neg"] > 0 or v["dd_breach"] > 0][:1]
    selected_ev_ids = ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"]
    mem_brief: dict[str, str] = {}
    for fk in [*prom, *avoid]:
        fd = fams[fk]
        mem_brief[_compact_tested_signature(fk)] = f"{fd['prom']}/{fd['obs']},${fd['best_val_usd']:.0f},dd{fd['max_dd_pct']:.1f}%"

    user_obj: dict[str, Any] = {
        "ev": selected_ev_ids,
        "tfs": tf_compact,
        "mem": mem_brief,
        "N": bundle["expected_a1_numeric"]["cumulative_unique_trials"],
    }
    safe_obj = _sanitize_bounded_objective(
        research_objective,
        max_chars=MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES,
        allow_truncation=False,
    )
    if safe_obj:
        user_obj["obj"] = safe_obj
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_strategy_researcher_compact_v1_prompt(
    bundle: dict[str, Any],
    a1_out: dict[str, Any],
    *,
    research_objective: str | None = None,
) -> tuple[str, str]:
    """Agent 2 compact semantic prompt (`CompactStrategyResearcherV1`, ROLE_LIMIT=3000)."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Role:StrategyResearcher(1 UNSEEN XAUUSD idea M15/H1/H4,!tested). "
        "Return 1 compact JSON object with ALL 19 exact top-level keys(NO extra/missing keys;1-2 short plain strings/list;NEVER merge keys into findings;evidence_refs ONLY from input ev):"
        '{"findings":["short finding"],"risks":["short risk"],"uncertainty":["short unc"],"limitations":["dev_only"],'
        '"evidence_refs":["exact_id_from_ev"],"confidence":0.5,"next_action":"test 1 idea","handoff_summary":"short handoff",'
        '"baseline_reference":"prior_ref","single_changed_factor":"1 factor","falsification_criteria":"reject if val<0",'
        '"required_sample_size":30,"strategy_name":"<prim>","timeframe":"M15|H1|H4",'
        '"strategy_params":{},"stop_atr_mult":2.0,"max_risk_per_trade_pct":0.5,"rationale":"short reason","contradictions":[]}. '
        "SL 1.5-3.5,rk 0.1-1.0,exit<entry,fast<slow<macro,min_vol<max_vol."
    )
    prims = {
        "dir": "bidirectional|long_only|short_only",
        "breakout": "entry_window,exit_window<entry,direction_mode",
        "breakout_retest": "range_window,retest_window_bars[1-24],retest_tolerance_atr[0.1-2],direction_mode",
        "mtf_confluence": "htf_bar_ratio[2-16],htf_fast_bars<htf_slow_bars,ltf_fast_window<ltf_slow_window,direction_mode",
        "trend_continuation": "fast_window<slow_window<macro_window,pullback_atr_band[0.1-3],direction_mode",
        "volatility_filtered_trend": "fast_window<slow_window,vol_lookback[20-500],min_vol_percentile<max_vol_percentile,direction_mode",
    }
    prim_names = ("breakout", "breakout_retest", "mtf_confluence", "trend_continuation", "volatility_filtered_trend")
    tested_focus = [
        _compact_tested_signature(s)
        for s in bundle["tested_signatures"]
        if any(s.startswith(p + "@H1") or s.startswith(p + "@H4") or s.startswith(p + "@M15") for p in prim_names)
    ][:3]
    short_refs = [r for r in a1_out["evidence_references"] if isinstance(r, str) and len(r) <= 28]
    ev_ids = _select_compact_ev_ids(
        [*short_refs, "ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
        limit=2,
    )
    a1_ho = a1_out.get("handoff") or {}
    user_obj: dict[str, Any] = {
        "ev": ev_ids,
        "a1": {
            "sum": _trim_words(a1_ho.get("summary"), 36),
            "f": [_trim_words(f, 36) for f in a1_out["findings"][:1]],
        },
        "prims": prims,
        "tested": tested_focus,
    }
    safe_obj = _sanitize_bounded_objective(
        research_objective,
        max_chars=MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES,
        allow_truncation=False,
    )
    if safe_obj:
        user_obj["obj"] = safe_obj
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_risk_analyst_compact_v1_prompt(
    bundle: dict[str, Any],
    a2_out: dict[str, Any],
) -> tuple[str, str]:
    """Agent 3 compact semantic prompt (`CompactRiskAnalystV1`, ROLE_LIMIT=2000)."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Role:RiskAnalyst;audit Agent2 stops,sizing,DD<=5%,1.5x/2x costs,n>=30,N_trials;det risk engine authoritative. "
        "Return 1 compact JSON object with ALL 10 exact top-level keys(NO extra/missing keys;1-3 plain strings/list;NEVER merge keys into findings;evidence_refs ONLY from input ev):"
        '{"findings":["short finding"],"risks":["DD risk","cost risk"],"uncertainty":["short unc"],"limitations":["dev_only"],'
        '"evidence_refs":["id_from_ev"],"confidence":0.6,"next_action":"bounded stress test","handoff_summary":"short handoff",'
        '"risk_verdict":"APPROVE_FOR_BOUNDED_RESEARCH_ONLY|REVISE_BEFORE_RESEARCH|REJECT_INFEASIBLE","contradictions":[]}. '
        "Approve bounded research when SL>=1.5 ATR, risk<=1.0%, 1 trial on pre-exposure dev."
    )
    prop = a2_out["proposal"]
    a2_ho = a2_out.get("handoff") or {}
    user_obj = {
        "ev": _select_compact_ev_ids(list(a2_out["evidence_references"]), limit=2),
        "N": bundle["trials_before"],
        "lim": {"rk<=%": 1.0, "dd<=%": 5.0, "tr>=": 30},
        "prop": {
            "s": prop["strategy_name"],
            "tf": prop["timeframe"],
            "p": prop["strategy_params"],
            "sl_atr": prop["stop_atr_mult"],
            "rk%": prop["max_risk_per_trade_pct"],
            "tr": prop["planned_trials"],
            "sl": prop["require_protective_stop"],
        },
        "fac": _trim_words(a2_out["single_changed_factor"], 42),
        "a2_ho": _trim_words(a2_ho.get("summary"), 55),
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_backtest_reviewer_compact_v1_prompt(
    a2_out: dict[str, Any],
    a3_out: dict[str, Any],
    bt_res: dict[str, Any],
    dsr_val: float | None,
    n_trials_after: int,
) -> tuple[str, str]:
    """Agent 4 compact semantic prompt (`CompactBacktestReviewerV1`, ROLE_LIMIT=3000)."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Role:BacktestReviewer;critically evaluate ONLY authoritative det metrics;never override qualification;distinguish dev vs independent proof. "
        "Include ev:bt:phase_c_result in evidence_refs. "
        "Return 1 compact JSON object with ALL 10 exact top-level keys(NO extra/missing keys;1-3 plain strings/list;NEVER merge keys into findings;evidence_refs ONLY from input ev):"
        '{"findings":["exact metric finding"],"risks":["short risk"],"uncertainty":["short unc"],"limitations":["dev_only","holdout_locked"],'
        '"evidence_refs":["ev:bt:phase_c_result"],"confidence":0.7,"next_action":"bounded next step","handoff_summary":"short handoff",'
        '"review_verdict":"INCONCLUSIVE_INSUFFICIENT_SAMPLE|INCONCLUSIVE_STATISTICAL_POWER|REJECTED_FAILED_GATES|RESEARCH_CANDIDATE_PENDING_CONFIRMATION","contradictions":[]}.'
    )
    ev_ids = _select_compact_ev_ids(["ev:bt:phase_c_result", *a2_out["evidence_references"]], limit=3)
    tm = bt_res["training_metrics"]
    vm = bt_res["validation_metrics"]
    cs = bt_res["cost_stress"]
    bm = bt_res["benchmark_comparison"]
    sv = bt_res["statistical_validation"]
    a3_ho = a3_out.get("handoff") or {}
    user_obj = {
        "ev": ev_ids,
        "a3_ho": _trim_words(a3_ho.get("summary"), 48),
        "strat": f"{bt_res['strategy_name']}@{bt_res['timeframe']}",
        "p": bt_res["params"],
        "tr": {"n": tm["trade_count"], "net": round(float(tm["net_profit_usd"]), 2), "dd%": round(float(tm["max_drawdown_pct"]), 2)},
        "val": {
            "n": vm["trade_count"],
            "net": round(float(vm["net_profit_usd"]), 2),
            "dd%": round(float(vm["max_drawdown_pct"]), 2),
            "pf": round(float(vm["profit_factor"]), 3) if vm.get("profit_factor") is not None else None,
            "exp": round(float(vm["expectancy_usd"]), 2),
        },
        "cost": {
            "1x": round(float(cs["1_0x_net_usd"]), 2),
            "1.5x": round(float(cs["1_5x_net_usd"]), 2),
            "2x": round(float(cs["2_0x_net_usd"]), 2),
            "ok15": bool(cs["survives_1_5x"]),
            "ok20": bool(cs["survives_2_0x"]),
        },
        "bm": {"plong": round(float(bm["passive_long_net_usd"]), 2), "em": round(float(bm["exposure_matched_net_usd"]), 2), "ok": bool(bm["benchmark_gate_passed"])},
        "st": {
            "holm_p": round(float(sv["preliminary_holm"]["p_value_holm"]), 4) if sv["preliminary_holm"].get("p_value_holm") is not None else None,
            "holm_rej": bool(sv["preliminary_holm"].get("reject_null")),
            "dsr": round(float(dsr_val), 4) if dsr_val is not None else None,
            "N": n_trials_after,
        },
        "qual": {"st": bt_res["qualification"]["status"], "fail": [_compact_gate_code(g) for g in bt_res["qualification"].get("failed_gates", [])]},
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_research_coordinator_compact_v1_prompt(
    a1_out: dict[str, Any],
    a2_out: dict[str, Any],
    a3_out: dict[str, Any],
    a4_out: dict[str, Any],
    bt_res: dict[str, Any],
    n_trials_after: int,
) -> tuple[str, str]:
    """Agent 5 compact semantic prompt (`CompactResearchCoordinatorV1`, ROLE_LIMIT=2000)."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Role:ResearchCoordinator;synthesize Agents1-4 & det results;never promote or authorize execution. "
        "Return 1 compact JSON object with ALL 11 exact top-level keys(NO extra/missing keys;1-3 plain strings/list;NEVER merge keys into findings;evidence_refs ONLY from input ev):"
        '{"findings":["short finding"],"consensus":["short consensus"],"disagreements":[],"risks":["short risk"],"uncertainty":["short unc"],'
        '"limitations":["dev_only","holdout_locked"],"evidence_refs":["ev:bt:phase_c_result"],"confidence":0.65,'
        '"next_action":"next justified research step","handoff_summary":"final summary","contradictions":[]}.'
    )
    ev_ids = _select_compact_ev_ids(["ev:bt:phase_c_result", *a4_out["evidence_references"]], limit=2)
    fail_short = [_compact_gate_code(g) for g in bt_res["qualification"].get("failed_gates", [])]
    user_obj = {
        "ev": ev_ids,
        "a1": _trim_words((a1_out.get("handoff") or {}).get("summary"), 42),
        "a2": f"{a2_out['proposal']['strategy_name']}@{a2_out['proposal']['timeframe']}:{_trim_words(a2_out['single_changed_factor'], 24)}",
        "a3": str(a3_out["risk_verdict"]),
        "a4": f"{a4_out['review_verdict']}:{_trim_words((a4_out.get('handoff') or {}).get('summary'), 36)}",
        "det": {
            "st": bt_res["qualification"]["status"],
            "val": round(float(bt_res["validation_metrics"]["net_profit_usd"]), 2),
            "s15": round(float(bt_res["cost_stress"]["1_5x_net_usd"]), 2),
            "dd%": round(float(bt_res["validation_metrics"]["max_drawdown_pct"]), 2),
            "fail": fail_short,
            "N": n_trials_after,
        },
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def audit_compact_v1_prompt_headroom(
    role: AgentIdentity,
    system_prompt: str,
    user_prompt: str,
    *,
    model: str,
    requested_max_tokens: int,
    diagnostic: bool = False,
    role_limit_override: int | None = None,
) -> dict[str, Any]:
    """Audit a compact semantic v1 prompt against its Compact*V1 Pydantic schema & conservative byte headroom."""
    from agents.compact_semantic_contracts import (
        COMPACT_CONTRACT_MAP,
        COMPACT_SEMANTIC_CONTRACT_VERSION,
        CompactMarketAnalystDiagV1,
        compute_compact_contract_fingerprint,
    )

    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    cls = CompactMarketAnalystDiagV1 if (diagnostic and role == "market_analyst") else COMPACT_CONTRACT_MAP[role]
    req_fields = [k for k, finfo in cls.model_fields.items() if finfo.is_required()]
    missing_fields = [k for k in req_fields if k not in system_prompt]
    has_scope = RESEARCH_ONLY_SCOPE_RULE in system_prompt
    est = estimate_input_for_model(system_prompt, user_prompt, model=model)
    role_cap = int(role_limit_override) if role_limit_override is not None else ROLE_LIMITS[role]
    eff_out = min(int(requested_max_tokens), STREAMING_RESEARCH.output, role_cap - est.input_reservation_upper_bound)
    reserved_total = est.input_reservation_upper_bound + max(0, eff_out)
    min_req = 450 if diagnostic else MIN_COMPACT_OUTPUT_HEADROOM_BY_ROLE[role]
    headroom_ok = eff_out >= min_req and reserved_total <= role_cap
    contract_ok = len(missing_fields) == 0 and has_scope
    return {
        "role": role,
        "prompt_contract_version": COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION,
        "compact_contract_version": COMPACT_SEMANTIC_CONTRACT_VERSION,
        "compact_contract_fingerprint": compute_compact_contract_fingerprint(role, diagnostic=diagnostic),
        "response_format_type": "json_object",
        "estimator_method": est.method,
        "contract_audit_passed": contract_ok,
        "missing_fields": missing_fields,
        "has_research_only_scope": has_scope,
        "system_bytes": len(system_prompt.encode("utf-8")),
        "user_bytes": len(user_prompt.encode("utf-8")),
        "combined_prompt_bytes": len(system_prompt.encode("utf-8")) + len(user_prompt.encode("utf-8")),
        "provider_response_format_bytes": 22,
        "provider_schema_overhead_tokens": 0,
        "input_reservation_upper_bound": est.input_reservation_upper_bound,
        "role_limit": role_cap,
        "requested_max_tokens": int(requested_max_tokens),
        "effective_output_cap": eff_out,
        "min_required_output_headroom": min_req,
        "total_reserved_tokens": reserved_total,
        "headroom_ok": headroom_ok,
        "overall_ok": contract_ok and headroom_ok,
    }


def audit_prompt_against_v53_contract(
    role: AgentIdentity,
    system_prompt: str,
    user_prompt: str,
    *,
    model: str,
    requested_max_tokens: int,
    min_required_headroom: int | None = None,
    representative_response: dict[str, Any] | None = None,
    worst_case_response: dict[str, Any] | None = None,
    expected_estimator_method: str | None = "worst_case_utf8_byte_fallback",
    response_format: dict[str, Any] | None = None,
    schema_charged_in_prompt_tokens: bool | None = None,
    observed_schema_bytes_per_token: float | None = None,
    role_limit_override: int | None = None,
    schema_constrained: bool = False,
) -> dict[str, Any]:
    """Audit a single agent prompt 1:1 against Pydantic-derived v5.3 spec & conservative byte headroom."""
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)

    derived = DERIVED_CONTRACT_SPECS[role]
    schema_blob = (
        json.dumps(response_format, sort_keys=True, separators=(",", ":"))
        if (schema_constrained and response_format is not None)
        else ""
    )
    audit_surface = schema_blob if schema_blob else system_prompt

    missing_fields = [k for k in derived["all_fields"] if k not in audit_surface]
    if derived.get("nested_proposal"):
        for pk in derived["nested_proposal"]["all_fields"]:
            if pk not in audit_surface:
                missing_fields.append(f"proposal.{pk}")

    missing_enums = [e for e in derived["required_enums"] if e not in audit_surface]
    has_schema_version = CONTRACT_SCHEMA_VERSION in audit_surface
    has_array_disambiguation = True if schema_blob else (ARRAY_TYPE_PREFIX in system_prompt)
    has_research_only_scope = RESEARCH_ONLY_SCOPE_RULE in system_prompt
    has_minified_format = (
        ("single-line JSON" in system_prompt)
        if schema_blob
        else (MINIFIED_JSON_FORMAT_RULE in system_prompt)
    )
    has_ambiguous_bracket_shorthand = "[str]" in system_prompt
    missing_array_fields = [af for af in derived["string_array_fields"] if af not in audit_surface]

    est = estimate_input_for_model(system_prompt, user_prompt, model=model)
    if expected_estimator_method is not None and est.method != expected_estimator_method:
        raise AssertionError(
            f"Expected conservative estimator [{expected_estimator_method}], observed [{est.method}]."
        )

    provider_schema_bytes = (
        len(json.dumps(response_format, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        if response_format is not None
        else 0
    )
    schema_overhead_info = estimate_schema_overhead_tokens(
        provider_schema_bytes,
        schema_charged_in_prompt_tokens=schema_charged_in_prompt_tokens,
        observed_bytes_per_token=observed_schema_bytes_per_token,
    )
    schema_res_tokens = int(schema_overhead_info["reserved_schema_tokens"])
    total_input_reservation = est.input_reservation_upper_bound + schema_res_tokens

    role_cap = int(role_limit_override) if role_limit_override is not None else ROLE_LIMITS[role]
    eff_out = min(int(requested_max_tokens), STREAMING_RESEARCH.output, role_cap - total_input_reservation)
    reserved_total = total_input_reservation + max(0, eff_out)

    full_req_body: dict[str, Any] = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": max(0, eff_out),
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if response_format is not None:
        full_req_body["response_format"] = response_format
    full_http_bytes = len(json.dumps(full_req_body, separators=(",", ":")).encode("utf-8"))

    # Report BOTH observed Nemotron ratio (~3.9 B/tok from Phase B) AND conservative 2.8 B/tok stress bound.
    rep_bytes: int | None = None
    rep_est_tokens_obs: int | None = None
    rep_est_tokens_conservative: int | None = None
    wc_bytes: int | None = None
    wc_est_tokens_obs: int | None = None
    wc_est_tokens_conservative: int | None = None
    if representative_response is not None:
        rep_bytes = len(json.dumps(representative_response, separators=(",", ":")).encode("utf-8"))
        rep_est_tokens_obs = int(math.ceil(rep_bytes / 3.9))
        rep_est_tokens_conservative = int(math.ceil(rep_bytes / 2.8))
    if worst_case_response is not None:
        wc_bytes = len(json.dumps(worst_case_response, separators=(",", ":")).encode("utf-8"))
        wc_est_tokens_obs = int(math.ceil(wc_bytes / 3.9))
        wc_est_tokens_conservative = int(math.ceil(wc_bytes / 2.8))

    min_req = MIN_OUTPUT_HEADROOM_BY_ROLE[role] if min_required_headroom is None else int(min_required_headroom)
    remaining_margin_vs_rep_obs = (eff_out - rep_est_tokens_obs) if rep_est_tokens_obs is not None else None
    remaining_margin_vs_rep = (eff_out - rep_est_tokens_conservative) if rep_est_tokens_conservative is not None else None
    remaining_margin_vs_wc_obs = (eff_out - wc_est_tokens_obs) if wc_est_tokens_obs is not None else None
    remaining_margin_vs_wc = (eff_out - wc_est_tokens_conservative) if wc_est_tokens_conservative is not None else None

    contract_ok = (
        len(missing_fields) == 0
        and len(missing_enums) == 0
        and len(missing_array_fields) == 0
        and has_schema_version
        and has_array_disambiguation
        and has_research_only_scope
        and has_minified_format
        and not has_ambiguous_bracket_shorthand
    )
    # Section 10: require POSITIVE safety margin even against conservative 2.8 B/tok stress-case estimates!
    headroom_ok = (
        eff_out >= min_req
        and reserved_total <= role_cap
        and (remaining_margin_vs_rep is None or remaining_margin_vs_rep >= 150)
        and (remaining_margin_vs_wc_obs is None or remaining_margin_vs_wc_obs >= 150)
        and (remaining_margin_vs_wc is None or remaining_margin_vs_wc >= 80)
    )

    return {
        "role": role,
        "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
        "derived_spec_fingerprint": derived["spec_fingerprint"],
        "estimator_method": est.method,
        "estimation_limitation": (
            "No local Nemotron tokenizer installed; using worst_case_utf8_byte_fallback (raw_bytes+128) "
            "for input reservation and reporting response size bounds at both 3.9 B/tok (Phase B observed) "
            "and 2.8 B/tok (conservative dense JSON stress ratio)."
        ),
        "contract_audit_passed": contract_ok,
        "missing_fields": missing_fields,
        "missing_enums": missing_enums,
        "missing_array_fields": missing_array_fields,
        "has_schema_version": has_schema_version,
        "has_array_disambiguation": has_array_disambiguation,
        "has_research_only_scope": has_research_only_scope,
        "has_minified_format": has_minified_format,
        "has_ambiguous_bracket_shorthand": has_ambiguous_bracket_shorthand,
        "system_bytes": len(system_prompt.encode("utf-8")),
        "user_bytes": len(user_prompt.encode("utf-8")),
        "schema_overhead_bytes": len(system_prompt.encode("utf-8")),
        "provider_response_format_bytes": provider_schema_bytes,
        "provider_schema_overhead_tokens": schema_res_tokens,
        "provider_schema_accounting_basis": schema_overhead_info["basis"],
        "provider_schema_overhead_audit": schema_overhead_info,
        "combined_prompt_bytes": len(system_prompt.encode("utf-8")) + len(user_prompt.encode("utf-8")),
        "full_serialized_http_body_bytes": full_http_bytes,
        "prompt_input_reservation_upper_bound": est.input_reservation_upper_bound,
        "input_reservation_upper_bound": total_input_reservation,
        "role_limit": role_cap,
        "requested_max_tokens": int(requested_max_tokens),
        "effective_output_cap": eff_out,
        "min_required_output_headroom": min_req,
        "total_reserved_tokens": reserved_total,
        "max_handoff_excerpt_bytes": MAX_HANDOFF_EXCERPT_BYTES[role],
        "representative_response_bytes": rep_bytes,
        "representative_response_tokens_obs_ratio": rep_est_tokens_obs,
        "representative_response_tokens_upper_bound": rep_est_tokens_conservative,
        "worst_case_response_bytes": wc_bytes,
        "worst_case_response_tokens_obs_ratio": wc_est_tokens_obs,
        "worst_case_response_tokens_upper_bound": wc_est_tokens_conservative,
        "remaining_margin_vs_representative_obs_tokens": remaining_margin_vs_rep_obs,
        "remaining_margin_vs_representative_tokens": remaining_margin_vs_rep,
        "remaining_margin_vs_worst_case_obs_tokens": remaining_margin_vs_wc_obs,
        "remaining_margin_vs_worst_case_tokens": remaining_margin_vs_wc,
        "headroom_ok": headroom_ok,
        "overall_ok": contract_ok and headroom_ok,
    }


def diagnose_validation_failures_sanitized(
    raw_text: str,
    *,
    expected_role: AgentIdentity,
    known_evidence_ids: set[str],
    expected_numeric_facts: dict[str, float | int] | None = None,
) -> dict[str, Any]:
    """Run existing strict validator untouched and extract sanitized field & element-type diagnostics."""
    audit = validate_agent_contract_response(
        raw_text,
        expected_role=expected_role,
        known_evidence_ids=known_evidence_ids,
        allow_single_markdown_fence=True,
        expected_numeric_facts=expected_numeric_facts,
    )
    field_types: dict[str, str] = {}
    try:
        parsed = json.loads(raw_text.strip())
        if isinstance(parsed, dict):
            for k, v in parsed.items():
                if isinstance(v, list):
                    elem_types = sorted({type(item).__name__ for item in v})
                    field_types[str(k)] = f"list[{','.join(elem_types)}]" if elem_types else "list[]"
                else:
                    field_types[str(k)] = type(v).__name__
    except Exception:
        pass
    return {
        "overall_valid": audit.overall_valid,
        "raw_validation_passed": audit.raw_validation_passed,
        "normalization_classification": audit.normalization_classification,
        "evidence_guard_passed": audit.evidence_guard_passed,
        "rejection_reasons": list(audit.rejection_reasons),
        "observed_top_level_field_types": field_types,
    }
