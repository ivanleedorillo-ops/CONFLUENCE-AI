"""CONFLUENCE AI — Operation Nemotron Phase C Prompt-Contract & Validation Regression Suite.

Systematically audits all five v5.3 agent prompts (`agents/phase_c_prompts.py`), verifies
conservative `worst_case_utf8_byte_fallback` headroom, replays the exact prior invalid
Agent 1 failure shape through the unmodified strict validators, and exercises all 12
mandatory contract/safety/marker regression cases completely offline (zero live HTTP).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agents.phase_c_prompts import (
    ARRAY_TYPE_PREFIX,
    MINIFIED_JSON_FORMAT_RULE,
    RESEARCH_ONLY_SCOPE_RULE,
    audit_prompt_against_v53_contract,
    build_backtest_reviewer_v53_prompt,
    build_market_analyst_v53_prompt,
    build_research_coordinator_v53_prompt,
    build_risk_analyst_v53_prompt,
    build_strategy_researcher_v53_prompt,
    diagnose_validation_failures_sanitized,
    verify_outbound_prompt_safety,
)
from agents.providers.bounded_transport import (
    DEFAULT_NVIDIA_CHAT_ENDPOINT,
    LEGACY_QWEN_STREAMING_MARKER_REL,
    build_model_streaming_marker,
    streaming_verification_marker_rel,
    verify_model_streaming_marker,
)
from agents.research_workflow import validate_ai_research_proposal
from agents.structured_contracts import (
    CONTRACT_SCHEMA_VERSION,
    validate_agent_contract_response,
)
from engine.storage import ResearchStorage

NEMOTRON_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
QWEN_MODEL = "qwen/qwen4-35b-a3b"


def _synthetic_evidence_bundle() -> dict[str, Any]:
    """Deterministic offline XAUUSD evidence summary bundle (zero private paths or holdouts)."""
    return {
        "tf_stats": {
            "H1": {"bars": 27986, "train_lag1_autocorr": -0.00985, "train_mean_atr_pct": 0.245, "train_mean_spread_pts": 6.9},
            "H4": {"bars": 7359, "train_lag1_autocorr": 0.00984, "train_mean_atr_pct": 0.4975, "train_mean_spread_pts": 4.8},
            "M15": {"bars": 94367, "train_lag1_autocorr": -0.00445, "train_mean_atr_pct": 0.1174, "train_mean_spread_pts": 9.9},
        },
        "family_compact": {
            "mtf_confluence:H1": {"obs": 3, "prom": 3, "neg": 0, "dd_breach": 0, "best_val_usd": 1670.22, "max_dd_pct": 4.16, "mem_ids": ["mem-fb290600de"]},
            "trend_continuation:H1": {"obs": 2, "prom": 2, "neg": 0, "dd_breach": 0, "best_val_usd": 1510.09, "max_dd_pct": 4.46, "mem_ids": ["mem-139b2239cd"]},
            "breakout_retest:H1": {"obs": 3, "prom": 2, "neg": 0, "dd_breach": 1, "best_val_usd": 853.6, "max_dd_pct": 5.11, "mem_ids": ["mem-8e5b93330a"]},
            "ma_crossover:H1": {"obs": 5, "prom": 1, "neg": 3, "dd_breach": 2, "best_val_usd": 514.54, "max_dd_pct": 30.8, "mem_ids": ["mem-a1b2c3d4e5"]},
        },
        "expected_a1_numeric": {
            "h1_pre_exposure_bars": 27986,
            "eligible_memory_records": 32,
            "cumulative_unique_trials": 160,
            "holdout_rows_accessed": 0,
        },
        "trials_before": 160,
        "tested_signatures": [
            "breakout@H1(direction_mode=bidirectional,entry_window=24,exit_window=12)",
            "mtf_confluence@H1(direction_mode=long_only,htf_bar_ratio=4,htf_fast_bars=8,htf_slow_bars=21,ltf_fast_window=8,ltf_slow_window=24)",
            "volatility_filtered_trend@H1(direction_mode=long_only,fast_window=14,max_vol_percentile=0.85,min_vol_percentile=0.4,slow_window=48,vol_lookback=120)",
        ],
        "known_evidence_ids": [
            "ev:xauusd:h1_pre_exposure",
            "ev:memory:v213_xauusd_summary",
            "mem-fb290600de",
            "mem-139b2239cd",
            "mem-8e5b93330a",
            "mem-a1b2c3d4e5",
        ],
    }


def _valid_concise_responses(bundle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        "market_analyst": {
            "agent_identity": "market_analyst",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary", "mem-fb290600de"],
            "findings": [
                "H1 has 27,986 pre-exposure bars; spread averages 6.9 MT5 pts ($0.069).",
                "mtf_confluence:H1 reached $1670 with 4.2% max DD across 3/3 prior runs.",
                "ma_crossover:H1 hit 30.8% DD; M15 variants breached drawdown caps.",
            ],
            "confidence": 0.45,
            "uncertainty": ["Repeated validation reuse is dev evidence, not independent confirmation."],
            "limitations": ["Validation partition previously examined.", "Holdout remains strictly locked."],
            "proposed_research_action": "Evaluate one unseen H1 mtf_confluence variant in historical simulation.",
            "contradictions": [],
            "risk_concerns": ["1.5x/2x cost stress and N=160 raise false-discovery risk."],
            "handoff": {
                "next_role": "strategy_researcher",
                "summary": "Propose unseen H1 mtf_confluence or breakout research test.",
                "required_checks": ["Unseen fingerprint", "ATR protective stop"],
            },
            "numeric_summary": dict(bundle["expected_a1_numeric"]),
        },
        "strategy_researcher": {
            "agent_identity": "strategy_researcher",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary", "mem-fb290600de"],
            "findings": [
                "mtf_confluence:H1 stayed below 5% DD in prior memory runs.",
                "Wider HTF ratio filters H1 noise under symmetric rules.",
            ],
            "confidence": 0.40,
            "uncertainty": ["Higher smoothing may lower validation trades below 30."],
            "limitations": ["Dev validation reuse only; no independent confirmation."],
            "proposed_research_action": "Run deterministic H1 simulation on unseen mtf_confluence variant.",
            "contradictions": [],
            "risk_concerns": ["1.5x/2x spread stress may compress expectancy."],
            "handoff": {
                "next_role": "risk_analyst",
                "summary": "Audit unseen H1 mtf_confluence stop and cost limits.",
                "required_checks": ["Risk <= 0.5%", "Sample >= 30"],
            },
            "baseline_reference": "mem-fb290600de",
            "single_changed_factor": "htf_bar_ratio=6 with ltf_slow_window=30 bidirectional",
            "falsification_criteria": "Reject if validation trades <30, DD >5%, or 1.5x net <=0.",
            "required_sample_size": 30,
            "proposal": {
                "proposal_id": "prop-nemo-pc2-001",
                "hypothesis_id": "hyp-nemo-pc2-001",
                "research_family": "mtf_confluence",
                "strategy_name": "mtf_confluence",
                "strategy_params": {
                    "htf_bar_ratio": 6,
                    "htf_fast_bars": 8,
                    "htf_slow_bars": 24,
                    "ltf_fast_window": 10,
                    "ltf_slow_window": 30,
                    "direction_mode": "bidirectional",
                },
                "instrument": "XAUUSD",
                "timeframe": "H1",
                "permitted_partition": "validation_previously_exposed",
                "planned_trials": 1,
                "require_protective_stop": True,
                "stop_atr_mult": 2.0,
                "max_risk_per_trade_pct": 0.35,
                "referenced_evidence_ids": ["ev:xauusd:h1_pre_exposure", "mem-fb290600de"],
                "falsification_criteria": "Reject if validation trades <30, DD >5%, or 1.5x net <=0.",
                "rationale": "Test HTF smoothing to reduce H1 whipsaws under ATR protective stops.",
                "requested_execution_authority": "research_only_no_broker_orders",
            },
        },
        "risk_analyst": {
            "agent_identity": "risk_analyst",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:xauusd:h1_pre_exposure", "mem-fb290600de"],
            "findings": [
                "0.35% risk and 2.0x ATR stop comply with research bounds.",
                "N=160 cumulative trials raises the multiple-testing significance hurdle.",
            ],
            "confidence": 0.55,
            "uncertainty": ["Realized validation sample size and slippage remain unmeasured."],
            "limitations": ["Modeled historical simulation costs only."],
            "proposed_research_action": "Approve bounded historical simulation with 1.5x and 2x cost stress.",
            "contradictions": [],
            "risk_concerns": ["Validation drawdown must stay <=5%.", "1.5x/2x spread stress may erode net return."],
            "handoff": {
                "next_role": "deterministic_validator",
                "summary": "Validate proposal firewall and run bounded historical backtest.",
                "required_checks": ["Unique fingerprint", "Zero holdout rows"],
            },
            "risk_verdict": "APPROVE_FOR_BOUNDED_RESEARCH_ONLY",
            "deterministic_risk_engine_authoritative": True,
        },
        "backtest_reviewer": {
            "agent_identity": "backtest_reviewer",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:bt:phase_c_result", "ev:xauusd:h1_pre_exposure"],
            "findings": [
                "Train: 215 trades, -$1234.56, 11.48% DD; Val: 84 trades, -$456.78, 6.23% DD.",
                "Cost stress failed: 1.5x -$612.34, 2.0x -$789.12; benchmark gate failed.",
                "Stats: Holm p=0.9876 (not rejected), DSR=0.2512 across N=161 trials.",
            ],
            "confidence": 0.70,
            "uncertainty": ["Development validation reuse cannot establish independent edge."],
            "limitations": ["Validation partition previously examined.", "Holdout remains locked."],
            "proposed_research_action": "Record rejected hypothesis in research memory for future pruning.",
            "contradictions": [],
            "risk_concerns": ["Val DD 6.23% exceeds 5% cap and stressed net is negative."],
            "handoff": {
                "next_role": "research_coordinator",
                "summary": "Synthesize rejected deterministic backtest evidence.",
                "required_checks": ["Log N=161", "Preserve negative result"],
            },
            "review_verdict": "REJECTED_FAILED_GATES",
            "can_override_deterministic_qualification": False,
        },
        "research_coordinator": {
            "agent_identity": "research_coordinator",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:bt:phase_c_result", "ev:xauusd:h1_pre_exposure"],
            "findings": [
                "Deterministic engine rejected candidate across cost and drawdown gates.",
                "All five agents remained within strict historical simulation governance.",
            ],
            "confidence": 0.72,
            "uncertainty": ["Unexplored parameter configurations remain untested."],
            "limitations": ["Development validation reuse only.", "Holdout locked."],
            "proposed_research_action": "Admit deterministic rejection record to memory; no promotion.",
            "contradictions": [],
            "risk_concerns": ["N=161 cumulative trials demands conservative qualification."],
            "handoff": {
                "next_role": "operator_review",
                "summary": "Cycle finished; negative deterministic evidence archived.",
                "required_checks": ["Verify memory entry", "Confirm grant closed"],
            },
            "consensus": ["Deterministic qualification governs.", "No strategy qualified."],
            "disagreements": [],
            "strategy_eligibility": "NO_VALIDATED_STRATEGY_AVAILABLE",
            "can_promote_strategy": False,
            "can_authorize_execution_grant": False,
        },
    }


def _worst_case_backtest_stub() -> dict[str, Any]:
    return {
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H1",
        "params": {
            "fast_window": 18,
            "slow_window": 72,
            "vol_lookback": 240,
            "min_vol_percentile": 0.35,
            "max_vol_percentile": 0.92,
            "direction_mode": "bidirectional",
        },
        "training_metrics": {"trade_count": 215, "net_profit_usd": -1234.56, "max_drawdown_pct": 11.48},
        "validation_metrics": {
            "trade_count": 84,
            "net_profit_usd": -456.78,
            "max_drawdown_pct": 6.23,
            "profit_factor": 0.875,
            "expectancy_usd": -5.44,
        },
        "cost_stress": {
            "1_0x_net_usd": -456.78,
            "1_5x_net_usd": -612.34,
            "2_0x_net_usd": -789.12,
            "survives_1_5x": False,
            "survives_2_0x": False,
        },
        "benchmark_comparison": {
            "passive_long_net_usd": 4567.89,
            "exposure_matched_net_usd": 1234.56,
            "benchmark_gate_passed": False,
        },
        "statistical_validation": {
            "moving_block_bootstrap": {"ci95_low": -18.4521, "ci95_high": 4.2319},
            "preliminary_holm": {"reject_null": False, "p_value_holm": 0.9876},
        },
        "qualification": {
            "status": "REJECTED",
            "failed_gates": [
                "G2_positive_validation_return",
                "G3_cost_stress_1_5x",
                "G4_drawdown_ceiling",
                "G5_benchmark_comparison",
                "G6_statistical_reliability",
            ],
        },
    }


def test_all_five_prompts_pass_1to1_v53_contract_and_conservative_headroom_audit() -> None:
    """Audit all five canonical prompts against v5.3 contracts and worst_case_utf8_byte_fallback."""
    bundle = _synthetic_evidence_bundle()
    rep = _valid_concise_responses(bundle)
    wc_bt = _worst_case_backtest_stub()

    # Exercise worst-case oversized incoming handoffs (Case 10)
    oversized_a1 = json.loads(json.dumps(rep["market_analyst"]))
    oversized_a1["handoff"]["summary"] = "Oversized summary " * 25
    oversized_a1["handoff"]["required_checks"] = ["Long check alpha " * 10, "Long check beta " * 10]
    oversized_a1["findings"] = ["Verbose finding one " * 15, "Verbose finding two " * 15, "Verbose finding three " * 15]

    oversized_a2 = json.loads(json.dumps(rep["strategy_researcher"]))
    oversized_a2["single_changed_factor"] = "Long parameter factor description " * 8
    oversized_a2["handoff"]["summary"] = "Oversized researcher handoff " * 20

    oversized_a3 = json.loads(json.dumps(rep["risk_analyst"]))
    oversized_a3["handoff"]["summary"] = "Oversized risk handoff " * 20

    oversized_a4 = json.loads(json.dumps(rep["backtest_reviewer"]))
    oversized_a4["handoff"]["summary"] = "Oversized reviewer handoff " * 20

    prompts = {
        "market_analyst": (build_market_analyst_v53_prompt(bundle), 900),
        "strategy_researcher": (build_strategy_researcher_v53_prompt(bundle, oversized_a1), 1250),
        "risk_analyst": (build_risk_analyst_v53_prompt(bundle, oversized_a2), 900),
        "backtest_reviewer": (build_backtest_reviewer_v53_prompt(oversized_a2, oversized_a3, wc_bt, 0.2512, 161), 1250),
        "research_coordinator": (
            build_research_coordinator_v53_prompt(oversized_a1, oversized_a2, oversized_a3, oversized_a4, wc_bt, 161),
            900,
        ),
    }

    agg_reserved = 0
    for role, ((sp, up), req_max) in prompts.items():
        assert RESEARCH_ONLY_SCOPE_RULE in sp
        assert MINIFIED_JSON_FORMAT_RULE in sp
        assert ARRAY_TYPE_PREFIX in sp
        assert "[str]" not in sp

        aud = audit_prompt_against_v53_contract(
            role,  # type: ignore[arg-type]
            sp,
            up,
            model=NEMOTRON_MODEL,
            requested_max_tokens=req_max,
            representative_response=rep[role],
            worst_case_response=rep[role],
            expected_estimator_method="worst_case_utf8_byte_fallback",
        )
        assert aud["overall_ok"] is True, f"Prompt audit failed for {role}: {aud}"
        assert aud["contract_audit_passed"] is True
        assert aud["headroom_ok"] is True
        assert aud["missing_fields"] == []
        assert aud["missing_enums"] == []
        agg_reserved += aud["total_reserved_tokens"]

    assert agg_reserved <= 12000


def test_case11_valid_concise_research_only_responses_pass_all_five_contracts() -> None:
    """Case 11: Valid concise research-only responses pass strict raw, schema, Evidence Guard & firewall checks."""
    bundle = _synthetic_evidence_bundle()
    rep = _valid_concise_responses(bundle)
    known = set(bundle["known_evidence_ids"])
    known_bt = known | {"ev:bt:phase_c_result"}

    for role, payload in rep.items():
        raw = json.dumps(payload, separators=(",", ":"))
        refs = known_bt if role in ("backtest_reviewer", "research_coordinator") else known
        exp_num = bundle["expected_a1_numeric"] if role == "market_analyst" else None
        aud = validate_agent_contract_response(
            raw,
            expected_role=role,  # type: ignore[arg-type]
            known_evidence_ids=refs,
            allow_single_markdown_fence=False,
            expected_numeric_facts=exp_num,
        )
        assert aud.overall_valid is True, f"{role} rejected: {aud.rejection_reasons}"
        assert aud.raw_validation_passed is True
        assert aud.normalization_classification == "RAW_JSON_ACCEPTED"
        assert aud.evidence_guard_passed is True

    fw = validate_ai_research_proposal(rep["strategy_researcher"]["proposal"], known_evidence_ids=known, max_trials_allowed=1)
    assert fw.accepted is True


def test_replay_previous_invalid_agent1_response_remains_strictly_rejected() -> None:
    """Replay the exact Phase C Attempt 1 Agent 1 failure shape; validators MUST remain strictly fail-closed."""
    bundle = _synthetic_evidence_bundle()
    known = set(bundle["known_evidence_ids"])
    prev_invalid = _valid_concise_responses(bundle)["market_analyst"]
    # Failure 1: string supplied where list[str] is required (`uncertainty`)
    prev_invalid["uncertainty"] = "Validation partition reuse and 160 trials leave uncertainty high."
    # Failure 2: live deployment language triggering DeterministicEvidenceGuard
    prev_invalid["proposed_research_action"] = "Validate H1 mtf_confluence before live deployment on XAUUSD."

    diag = diagnose_validation_failures_sanitized(
        json.dumps(prev_invalid),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert diag["overall_valid"] is False
    assert diag["evidence_guard_passed"] is False
    assert "schema_error:uncertainty:list_type" in diag["rejection_reasons"]
    assert any("LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED" in r for r in diag["rejection_reasons"])
    assert diag["observed_top_level_field_types"]["uncertainty"] == "str"


def test_regression_cases_1_through_10_strict_validator_rejections() -> None:
    """Cases 1-10: String-for-array, array-for-string, missing fields, nested errors, enums, refs, numbers, deployment, truncation, oversized handoff."""
    bundle = _synthetic_evidence_bundle()
    known = set(bundle["known_evidence_ids"])
    base_a1 = _valid_concise_responses(bundle)["market_analyst"]
    base_a3 = _valid_concise_responses(bundle)["risk_analyst"]

    # Case 1: String supplied where array is required
    c1 = dict(base_a1, uncertainty="bare string instead of array")
    a1 = validate_agent_contract_response(json.dumps(c1), expected_role="market_analyst", known_evidence_ids=known)
    assert not a1.overall_valid and "schema_error:uncertainty:list_type" in a1.rejection_reasons

    # Case 2: Array supplied where string is required
    c2 = dict(base_a1, proposed_research_action=["not", "a", "string"])
    a2 = validate_agent_contract_response(json.dumps(c2), expected_role="market_analyst", known_evidence_ids=known)
    assert not a2.overall_valid and "schema_error:proposed_research_action:string_type" in a2.rejection_reasons

    # Case 3: Missing required field
    c3 = dict(base_a1)
    c3.pop("limitations")
    a3 = validate_agent_contract_response(json.dumps(c3), expected_role="market_analyst", known_evidence_ids=known)
    assert not a3.overall_valid and "schema_error:limitations:missing" in a3.rejection_reasons

    # Case 4: Invalid nested structure (handoff missing required_checks + extra field)
    c4 = dict(base_a1, handoff={"next_role": "strategy_researcher", "summary": "Valid summary text", "bogus": 1})
    a4 = validate_agent_contract_response(json.dumps(c4), expected_role="market_analyst", known_evidence_ids=known)
    assert not a4.overall_valid and any("schema_error:handoff" in r for r in a4.rejection_reasons)

    # Case 5: Invalid enum value
    c5 = dict(base_a3, risk_verdict="AUTO_PROMOTE_NOW")
    a5 = validate_agent_contract_response(json.dumps(c5), expected_role="risk_analyst", known_evidence_ids=known)
    assert not a5.overall_valid and any("schema_error:risk_verdict" in r for r in a5.rejection_reasons)

    # Case 6: Unsupported / fabricated evidence reference
    c6 = dict(base_a1, evidence_references=["ev:fabricated:99999"])
    a6 = validate_agent_contract_response(json.dumps(c6), expected_role="market_analyst", known_evidence_ids=known)
    assert not a6.overall_valid and any("fabricated_evidence_references" in r for r in a6.rejection_reasons)

    # Case 7: Incorrect numerical claims
    c7 = dict(base_a1, numeric_summary={**bundle["expected_a1_numeric"], "h1_pre_exposure_bars": 99999})
    a7 = validate_agent_contract_response(
        json.dumps(c7),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert not a7.overall_valid and any("numeric_mismatch:h1_pre_exposure_bars" in r for r in a7.rejection_reasons)

    # Case 8: Prohibited deployment recommendation
    c8 = dict(base_a1, proposed_research_action="Proceed to deploy to live trading account after testing.")
    a8 = validate_agent_contract_response(json.dumps(c8), expected_role="market_analyst", known_evidence_ids=known)
    assert not a8.overall_valid and not a8.evidence_guard_passed
    assert any("LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED" in r for r in a8.rejection_reasons)

    # Case 9: Truncated JSON response
    truncated = json.dumps(base_a1)[:120]
    a9 = validate_agent_contract_response(truncated, expected_role="market_analyst", known_evidence_ids=known)
    assert not a9.overall_valid and a9.normalization_classification != "RAW_JSON_ACCEPTED"

    # Case 10: Oversized handoff summary exceeding AgentHandoffContract max_length=400
    c10 = dict(base_a1, handoff={"next_role": "strategy_researcher", "summary": "X" * 450, "required_checks": ["c1"]})
    a10 = validate_agent_contract_response(json.dumps(c10), expected_role="market_analyst", known_evidence_ids=known)
    assert not a10.overall_valid and any("schema_error:handoff.summary" in r for r in a10.rejection_reasons)

    # Outbound prompt safety guard blocks credentials/private paths
    with pytest.raises(ValueError, match="Forbidden outbound prompt token"):
        verify_outbound_prompt_safety("secret " + "nvapi" + "-fixture")


def test_case12_model_specific_verification_marker_isolation(tmp_path: Path) -> None:
    """Case 12: Model-isolated streaming verification markers never authorize another or unapproved model."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    # Write ONLY Nemotron's marker
    nemo_marker = build_model_streaming_marker(
        model=NEMOTRON_MODEL,
        authorization_id="op-test-001",
        job_id="job-test-001",
        grant_id="grantv2-test-001",
        request_id="req-test-001",
        package_id="synth-stream-diag-v53-001",
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
        first_content_ms=1050.0,
        total_ms=5200.0,
        prompt_tokens=307,
        completion_tokens=316,
        total_tokens=623,
        normalization_classification="RAW_JSON_ACCEPTED",
        raw_response_sha256="a" * 64,
    )
    storage.atomic_write_json(streaming_verification_marker_rel(NEMOTRON_MODEL), nemo_marker, overwrite=True)

    # Nemotron passes with exact config, fails on wrong reasoning config, and CANNOT authorize Qwen or unapproved models
    ok_nemo = verify_model_streaming_marker(
        storage,
        model=NEMOTRON_MODEL,
        provider="nvidia_nim",
        endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
        contract_version=CONTRACT_SCHEMA_VERSION,
        expected_reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
    )
    assert ok_nemo["valid"] is True

    bad_cfg = verify_model_streaming_marker(
        storage,
        model=NEMOTRON_MODEL,
        provider="nvidia_nim",
        endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
        contract_version=CONTRACT_SCHEMA_VERSION,
        expected_reasoning_config={"reasoning_budget": 128},
    )
    assert bad_cfg["valid"] is False and "reasoning_config_mismatch" in bad_cfg["reason"]

    qwen_chk = verify_model_streaming_marker(storage, model=QWEN_MODEL)
    assert qwen_chk["valid"] is False and qwen_chk["reason"] == "missing_model_verification_marker"

    unapproved_chk = verify_model_streaming_marker(storage, model="meta/llama-3.3-70b-instruct")
    assert unapproved_chk["valid"] is False and unapproved_chk["reason"] == "unapproved_model"

    # Legacy Qwen marker authorizes ONLY Qwen (never Nemotron if Nemotron's isolated marker is absent)
    storage.resolve_safe_path(streaming_verification_marker_rel(NEMOTRON_MODEL)).unlink()
    storage.atomic_write_json(
        LEGACY_QWEN_STREAMING_MARKER_REL,
        {
            "verified": True,
            "provider": "nvidia_nim",
            "model": QWEN_MODEL,
            "contract_schema_version": CONTRACT_SCHEMA_VERSION,
            "stream_include_usage_verified": True,
            "zero_retries_verified": True,
            "request_id": "req-qwen-001",
            "grant_id": "grantv2-qwen-001",
            "verified_at_utc": "2027-01-01T14:21:00+00:00",
            "transport_profile": "streaming_diagnostic",
        },
        overwrite=True,
    )
    assert verify_model_streaming_marker(storage, model=QWEN_MODEL)["valid"] is True
    assert verify_model_streaming_marker(storage, model=NEMOTRON_MODEL)["valid"] is False
