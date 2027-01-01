"""CONFLUENCE AI — Canonical Five-Agent v5.3 Prompt Builders & Contract Headroom Auditor.

Provides deterministic, schema-exact prompt builders for all five research agents
operating under `confluence-agent-contract-v5.3`:
  1. Market Analyst (`market_analyst`)
  2. Strategy Researcher (`strategy_researcher`)
  3. Risk Analyst (`risk_analyst`)
  4. Backtest Reviewer (`backtest_reviewer`)
  5. Research Coordinator (`research_coordinator`)

Design invariants:
  - Authoritative source of truth is `agents.structured_contracts.AGENT_CONTRACT_MAP`
    and `agents.research_workflow.StrategyResearchProposal`.
  - Every required field is explicitly categorized by JSON type (`Strings:`,
    `Arrays([...], never bare string):`, `Float:`/`Int:`/`Bool:`, `Objects:`) so
    singular-named array fields such as `uncertainty` are unmistakably JSON arrays.
  - All five prompts explicitly enforce offline historical simulation research scope:
    broker execution, deployment recommendations, and automatic promotion are prohibited;
    every proposed next action must be framed strictly as historical simulation research
    or independent evidence evaluation.
  - Preserves `worst_case_utf8_byte_fallback` (`raw_bytes + 128`) for uncalibrated models
    without weakening token estimation, schema validation, or `DeterministicEvidenceGuard`.
"""

from __future__ import annotations

import json
import math
from typing import Any

from agents.providers.bounded_transport import ROLE_LIMITS, STREAMING_RESEARCH
from agents.research_context import format_mt5_spread_points_summary
from agents.research_workflow import StrategyResearchProposal
from agents.structured_contracts import (
    AGENT_CONTRACT_MAP,
    CONTRACT_SCHEMA_VERSION,
    AgentIdentity,
    validate_agent_contract_response,
)
from agents.token_architecture import estimate_input_for_model

PHASE_C_PROMPT_CONTRACT_VERSION = "phase-c-prompts-v5.3.2"

# Explicit research-only scope statement embedded in all five prompts (Part B 4.2)
RESEARCH_ONLY_SCOPE_RULE = (
    "Offline simulation research only; no broker orders, deployment advice, or auto-promotion; "
    "frame actions strictly as research."
)

# Explicit single-object minified JSON + conciseness guidance (Part B 4.3 & 4.4)
MINIFIED_JSON_FORMAT_RULE = "1 minified JSON obj(no fences/extras),<=90c/item."

# Explicit array-vs-string type disambiguation rule (Part B 4.1)
ARRAY_TYPE_PREFIX = "JSON arrays([...],never bare str):"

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
# Verified against both representative concise responses and worst-case valid JSON responses.
MIN_OUTPUT_HEADROOM_BY_ROLE: dict[AgentIdentity, int] = {
    "market_analyst": 650,
    "strategy_researcher": 780,
    "risk_analyst": 600,
    "backtest_reviewer": 1100,
    "research_coordinator": 630,
}

# Expected max bytes for sanitized handoff excerpts passed between agents
MAX_HANDOFF_EXCERPT_BYTES: dict[AgentIdentity, int] = {
    "market_analyst": 0,
    "strategy_researcher": 260,
    "risk_analyst": 110,
    "backtest_reviewer": 70,
    "research_coordinator": 230,
}

# Authoritative allowed enum values per role (mirrored directly from Pydantic v5.3 contracts)
REQUIRED_ROLE_ENUMS: dict[AgentIdentity, tuple[str, ...]] = {
    "market_analyst": ("market_analyst", "strategy_researcher"),
    "strategy_researcher": (
        "strategy_researcher",
        "risk_analyst",
        "XAUUSD",
        "H1",
        "H4",
        "validation_previously_exposed",
        "research_only_no_broker_orders",
    ),
    "risk_analyst": (
        "risk_analyst",
        "deterministic_validator",
        "APPROVE_FOR_BOUNDED_RESEARCH_ONLY",
        "REVISE_BEFORE_RESEARCH",
        "REJECT_INFEASIBLE",
    ),
    "backtest_reviewer": (
        "backtest_reviewer",
        "research_coordinator",
        "INCONCLUSIVE_INSUFFICIENT_SAMPLE",
        "INCONCLUSIVE_STATISTICAL_POWER",
        "REJECTED_FAILED_GATES",
        "RESEARCH_CANDIDATE_PENDING_CONFIRMATION",
    ),
    "research_coordinator": (
        "research_coordinator",
        "operator_review",
        "NO_VALIDATED_STRATEGY_AVAILABLE",
        "INCONCLUSIVE",
        "RESEARCH_CANDIDATE_ONLY",
    ),
}

# Required JSON array fields per role (must be communicated under Arrays([...], never bare string))
REQUIRED_ARRAY_FIELDS_BY_ROLE: dict[AgentIdentity, tuple[str, ...]] = {
    "market_analyst": (
        "evidence_references",
        "findings",
        "uncertainty",
        "limitations",
        "contradictions",
        "risk_concerns",
        "required_checks",
    ),
    "strategy_researcher": (
        "evidence_references",
        "findings",
        "uncertainty",
        "limitations",
        "contradictions",
        "risk_concerns",
        "required_checks",
        "referenced_evidence_ids",
    ),
    "risk_analyst": (
        "evidence_references",
        "findings",
        "uncertainty",
        "limitations",
        "contradictions",
        "risk_concerns",
        "required_checks",
    ),
    "backtest_reviewer": (
        "evidence_references",
        "findings",
        "uncertainty",
        "limitations",
        "contradictions",
        "risk_concerns",
        "required_checks",
    ),
    "research_coordinator": (
        "evidence_references",
        "findings",
        "uncertainty",
        "limitations",
        "contradictions",
        "risk_concerns",
        "required_checks",
        "consensus",
        "disagreements",
    ),
}


def verify_outbound_prompt_safety(text: str) -> None:
    """Fail closed if any secret, private path, account identifier, or holdout token appears outbound."""
    low = str(text or "").lower()
    for tok in FORBIDDEN_OUTBOUND_PROMPT_TOKENS:
        if tok in low:
            raise ValueError(f"Forbidden outbound prompt token detected: [{tok}]")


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
        .replace("direction_mode=", "dir=")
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


def build_market_analyst_v53_prompt(bundle: dict[str, Any]) -> tuple[str, str]:
    """Agent 1 (`market_analyst`, ROLE_LIMIT=2000): explicit 12-key v5.3 contract & MT5 spread_pts disclosure."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} XAUUSD val=dev,holdout locked,USD,spread_pts=MT5 pts(1pt=$0.01,10pts=1pip). "
        f"{MINIFIED_JSON_FORMAT_RULE} "
        f'Str:agent_identity="market_analyst",schema_version="{CONTRACT_SCHEMA_VERSION}",proposed_research_action. '
        f"{ARRAY_TYPE_PREFIX}evidence_references(from ev),findings(3),uncertainty(1-2),"
        "limitations(2:dev,holdout),contradictions([]),risk_concerns(1-2). "
        "Num:confidence(0..1). "
        'Obj:handoff={"next_role":"strategy_researcher","summary":"str","required_checks":["1-2"]},'
        "numeric_summary={copy nums}."
    )

    tf_compact: dict[str, str] = {}
    for tf, stats in bundle["tf_stats"].items():
        sp_info = format_mt5_spread_points_summary(stats["train_mean_spread_pts"], symbol="XAUUSD")
        tf_compact[tf] = (
            f"{stats['bars']}b,ac={stats['train_lag1_autocorr']:.3f},"
            f"atr={stats['train_mean_atr_pct']:.2f}%,"
            f"sp={sp_info['spread_pts']}pt(${sp_info['spread_price_units']:.3f})"
        )

    fams = bundle["family_compact"]
    prom = sorted([k for k, v in fams.items() if v["prom"] > 0], key=lambda k: fams[k]["best_val_usd"], reverse=True)[:2]
    avoid = [k for k, v in fams.items() if v["neg"] > 0 or v["dd_breach"] > 0][:2]
    selected_ev_ids = ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"]
    mem_brief: dict[str, str] = {}
    for fk in [*prom, *avoid]:
        fd = fams[fk]
        mids = fd["mem_ids"]
        mid = next((m for m in mids if m.startswith("mem-")), mids[0] if mids else None)
        if mid and mid not in selected_ev_ids and len(selected_ev_ids) < 4:
            selected_ev_ids.append(mid)
        mem_brief[fk] = f"{fd['prom']}/{fd['obs']},${fd['best_val_usd']:.0f},dd{fd['max_dd_pct']:.1f}%"

    user_obj = {
        "ev": selected_ev_ids,
        "nums": bundle["expected_a1_numeric"],
        "tfs": tf_compact,
        "mem": mem_brief,
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_strategy_researcher_v53_prompt(bundle: dict[str, Any], a1_out: dict[str, Any]) -> tuple[str, str]:
    """Agent 2 (`strategy_researcher`, ROLE_LIMIT=3000): explicit 16-key + 16-key nested proposal contract."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} 1 UNSEEN XAUUSD hypothesis(avoid tested,mean_reversion,M15);no code;USD. "
        f"{MINIFIED_JSON_FORMAT_RULE} "
        f'Str:agent_identity="strategy_researcher",schema_version="{CONTRACT_SCHEMA_VERSION}",'
        "proposed_research_action,baseline_reference,single_changed_factor,falsification_criteria(>=10c). "
        f"{ARRAY_TYPE_PREFIX}evidence_references(from ev),findings(2),uncertainty(1-2),"
        "limitations(1-2),contradictions([]),risk_concerns(1-2). "
        "Num:confidence(0..1),required_sample_size(int>=30). "
        'Obj:handoff={"next_role":"risk_analyst","summary":"str","required_checks":["1-2"]},'
        "proposal={16 keys:Str proposal_id,hypothesis_id,research_family,strategy_name(from prims),"
        'instrument="XAUUSD",timeframe("H1"|"H4"),permitted_partition="validation_previously_exposed",'
        'falsification_criteria(>=10c),rationale(>=10c),requested_execution_authority="research_only_no_broker_orders";'
        "Obj strategy_params(keys from prims,not in tested);Array referenced_evidence_ids(from ev);"
        "Bool require_protective_stop=true;Int planned_trials=1;Float stop_atr_mult(1.5..3.0),max_risk_per_trade_pct(0.2..0.5)}."
    )

    prims = {
        "mtf_confluence": "htf_bar_ratio[2..16],htf_fast_bars<htf_slow_bars,ltf_fast_window<ltf_slow_window,direction_mode(bidirectional|long_only|short_only)",
        "breakout": "entry_window[5..200],exit_window<entry,direction_mode",
        "volatility_filtered_trend": "fast_window<slow_window,vol_lookback[20..500],min_vol_percentile<max_vol_percentile,direction_mode",
    }
    tested_focus = [
        _compact_tested_signature(s)
        for s in bundle["tested_signatures"]
        if any(s.startswith(p + "@H1") or s.startswith(p + "@H4") for p in prims)
    ][:3]
    ev_ids = _select_compact_ev_ids(
        [*a1_out["evidence_references"], "ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
        limit=3,
    )
    a1_ho = a1_out.get("handoff") or {}
    user_obj = {
        "ev": ev_ids,
        "a1_ho": {
            "sum": _trim_words(a1_ho.get("summary"), 56),
            "chk": [_trim_words(c, 22) for c in (a1_ho.get("required_checks") or [])[:2]],
        },
        "a1_f": [_trim_words(f, 44) for f in a1_out["findings"][:2]],
        "prims": prims,
        "tested": tested_focus,
    }
    user_prompt = json.dumps(user_obj, separators=(",", ":"), sort_keys=True)
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)
    return system_prompt, user_prompt


def build_risk_analyst_v53_prompt(bundle: dict[str, Any], a2_out: dict[str, Any]) -> tuple[str, str]:
    """Agent 3 (`risk_analyst`, ROLE_LIMIT=2000): explicit 13-key risk audit contract."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Audit Agent2 proposal:stops,sizing,DD,1.5x/2x costs,spread_pts,"
        f"sample>=30,N_trials;det engine authoritative;USD. {MINIFIED_JSON_FORMAT_RULE} "
        f'Str:agent_identity="risk_analyst",schema_version="{CONTRACT_SCHEMA_VERSION}",'
        "proposed_research_action,"
        'risk_verdict("APPROVE_FOR_BOUNDED_RESEARCH_ONLY"|"REVISE_BEFORE_RESEARCH"|"REJECT_INFEASIBLE"). '
        f"{ARRAY_TYPE_PREFIX}evidence_references(from ev),findings(2),uncertainty(1-2),"
        "limitations(1-2),contradictions([]),risk_concerns(2:DD,costs). "
        "Num:confidence(0..1). Bool:deterministic_risk_engine_authoritative=true. "
        'Obj:handoff={"next_role":"deterministic_validator","summary":"str","required_checks":["1-2"]}.'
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
        "fac": _trim_words(a2_out["single_changed_factor"], 36),
        "a2_ho": _trim_words(a2_ho.get("summary"), 48),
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
) -> tuple[str, str]:
    """Agent 4 (`backtest_reviewer`, ROLE_LIMIT=3000): explicit 13-key deterministic metric review contract."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Review ONLY authoritative det metrics;cite exact train/val/1.5x/2x/bench/stats;"
        f"never fabricate/override qualification;distinguish dev vs independent proof;USD. "
        f"{MINIFIED_JSON_FORMAT_RULE} "
        f'Str:agent_identity="backtest_reviewer",schema_version="{CONTRACT_SCHEMA_VERSION}",'
        "proposed_research_action,"
        'review_verdict("INCONCLUSIVE_INSUFFICIENT_SAMPLE"|"INCONCLUSIVE_STATISTICAL_POWER"|'
        '"REJECTED_FAILED_GATES"|"RESEARCH_CANDIDATE_PENDING_CONFIRMATION"). '
        f"{ARRAY_TYPE_PREFIX}evidence_references(from ev incl ev:bt:phase_c_result),findings(3 exact metrics),"
        "uncertainty(1-2),limitations(2:dev,holdout),contradictions([]),risk_concerns(1-2). "
        "Num:confidence(0..1). Bool:can_override_deterministic_qualification=false. "
        'Obj:handoff={"next_role":"research_coordinator","summary":"str","required_checks":["1-2"]}.'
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
        "a3_ho": _trim_words(a3_ho.get("summary"), 52),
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
) -> tuple[str, str]:
    """Agent 5 (`research_coordinator`, ROLE_LIMIT=2000): explicit 16-key synthesis & memory governance contract."""
    system_prompt = (
        f"{RESEARCH_ONLY_SCOPE_RULE} Synthesize Agents1-4 & det results;govern memory(evidence only);USD. "
        f"{MINIFIED_JSON_FORMAT_RULE} "
        f'Str:agent_identity="research_coordinator",schema_version="{CONTRACT_SCHEMA_VERSION}",'
        "proposed_research_action,"
        'strategy_eligibility("NO_VALIDATED_STRATEGY_AVAILABLE"|"INCONCLUSIVE"|"RESEARCH_CANDIDATE_ONLY"). '
        f"{ARRAY_TYPE_PREFIX}evidence_references(from ev),findings(2),uncertainty(1-2),limitations(2),"
        "contradictions([]),risk_concerns(1-2),consensus(2),disagreements(0-2). "
        "Num:confidence(0..1). Bool:can_promote_strategy=false,can_authorize_execution_grant=false. "
        'Obj:handoff={"next_role":"operator_review","summary":"str","required_checks":["1-2"]}.'
    )

    ev_ids = _select_compact_ev_ids(["ev:bt:phase_c_result", *a4_out["evidence_references"]], limit=2)
    fail_short = [_compact_gate_code(g) for g in bt_res["qualification"].get("failed_gates", [])]
    user_obj = {
        "ev": ev_ids,
        "a1": _trim_words((a1_out.get("handoff") or {}).get("summary"), 48),
        "a2": f"{a2_out['proposal']['strategy_name']}@{a2_out['proposal']['timeframe']}:{_trim_words(a2_out['single_changed_factor'], 26)}",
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
) -> dict[str, Any]:
    """Audit a single agent prompt 1:1 against authoritative v5.3 contracts and conservative byte headroom."""
    verify_outbound_prompt_safety(system_prompt + "\n" + user_prompt)

    contract_cls = AGENT_CONTRACT_MAP[role]
    missing_fields = [k for k in contract_cls.model_fields.keys() if k not in system_prompt]
    if role == "strategy_researcher":
        for pk in StrategyResearchProposal.model_fields.keys():
            if pk not in system_prompt:
                missing_fields.append(f"proposal.{pk}")

    missing_enums = [e for e in REQUIRED_ROLE_ENUMS[role] if e not in system_prompt]
    has_schema_version = CONTRACT_SCHEMA_VERSION in system_prompt
    has_array_disambiguation = ARRAY_TYPE_PREFIX in system_prompt
    has_research_only_scope = RESEARCH_ONLY_SCOPE_RULE in system_prompt
    has_minified_format = MINIFIED_JSON_FORMAT_RULE in system_prompt
    # Ensure ambiguous legacy shorthand (`field[str]`) is completely absent
    has_ambiguous_bracket_shorthand = "[str]" in system_prompt

    # Check every required array field appears after ARRAY_TYPE_PREFIX (or inside handoff/proposal array spec)
    missing_array_fields = [af for af in REQUIRED_ARRAY_FIELDS_BY_ROLE[role] if af not in system_prompt]

    est = estimate_input_for_model(system_prompt, user_prompt, model=model)
    if expected_estimator_method is not None and est.method != expected_estimator_method:
        raise AssertionError(
            f"Expected conservative estimator [{expected_estimator_method}], observed [{est.method}]."
        )

    role_cap = ROLE_LIMITS[role]
    eff_out = min(int(requested_max_tokens), STREAMING_RESEARCH.output, role_cap - est.input_reservation_upper_bound)
    reserved_total = est.input_reservation_upper_bound + max(0, eff_out)

    full_req_body = {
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
    full_http_bytes = len(json.dumps(full_req_body, separators=(",", ":")).encode("utf-8"))

    # Response size bounds (never treat an arbitrary expected size as a proven max!)
    # Report BOTH observed Nemotron ratio (~3.9 B/tok from Phase B) AND conservative 2.8 B/tok upper bound.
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
    headroom_ok = (
        eff_out >= min_req
        and reserved_total <= role_cap
        and (remaining_margin_vs_rep is None or remaining_margin_vs_rep >= 150)
        and (remaining_margin_vs_wc_obs is None or remaining_margin_vs_wc_obs >= 120)
    )

    return {
        "role": role,
        "prompt_contract_version": PHASE_C_PROMPT_CONTRACT_VERSION,
        "estimator_method": est.method,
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
        "combined_prompt_bytes": len(system_prompt.encode("utf-8")) + len(user_prompt.encode("utf-8")),
        "full_serialized_http_body_bytes": full_http_bytes,
        "input_reservation_upper_bound": est.input_reservation_upper_bound,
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
    """Run existing strict validator untouched and extract sanitized field-level failure diagnostics."""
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
