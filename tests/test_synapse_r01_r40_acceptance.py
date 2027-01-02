"""CONFLUENCE AI V2.2.0 — Operation Synapse Complete Offline Acceptance Matrix (R01–R40).

Exercises every mandatory Section 12 offline acceptance test (R01 through R40) strictly offline
with zero live external NVIDIA HTTP calls, zero sealed holdout access, zero broker orders,
and full cross-platform compatibility (Windows workstation + GitHub Actions Linux CI).
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.budget_ledger import SharedBudgetLedger
from agents.evidence_guard import validate_research_objective_scope
from agents.external_grants import ExternalGrantStore
from agents.external_request_policy import ExternalRequestCategory
from agents.hybrid_orchestrator import (
    DEFAULT_HYBRID_MODEL,
    build_pre_exposure_evidence_bundle,
    run_hybrid_five_agent_session,
)
from agents.memory import ResearchMemoryStore
from agents.multiple_testing import TrialRegistryStore
from agents.phase_c_prompts import (
    DERIVED_CONTRACT_SPECS,
    PHASE_C_PROMPT_CONTRACT_VERSION,
    audit_prompt_against_v53_contract,
    build_backtest_reviewer_v53_prompt,
    build_market_analyst_v53_prompt,
    build_research_coordinator_v53_prompt,
    build_risk_analyst_v53_prompt,
    build_strategy_researcher_v53_prompt,
    derive_v53_contract_spec,
    diagnose_validation_failures_sanitized,
    verify_outbound_prompt_safety,
)
from agents.providers.bounded_transport import (
    DEFAULT_NVIDIA_CHAT_ENDPOINT,
    LEGACY_QWEN_STREAMING_MARKER_REL,
    build_model_streaming_marker,
    build_model_structured_output_marker,
    build_model_workflow_marker,
    streaming_verification_marker_rel,
    structured_output_verification_marker_rel,
    verify_model_streaming_marker,
    verify_model_workflow_marker,
    workflow_verification_marker_rel,
)
from agents.providers.nvidia_nim import sanitize_error_text
from agents.research_workflow import validate_ai_research_proposal
from agents.structured_contracts import (
    AGENT_CONTRACT_MAP,
    CONTRACT_SCHEMA_VERSION,
    validate_agent_contract_response,
)
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.hybrid_auth import (
    HybridAuthorizationStore,
    build_hybrid_readiness_catalog,
)
from engine.execution.isolation import EngineBStorageGuard, build_isolated_engine_b_env
from engine.execution.lab_controls import LabControlManager
from engine.execution.research_sessions import SEALED_HOLDOUT_CUTOFF_UTC, ResearchSessionStore
from engine.storage import ResearchStorage

NEMOTRON = DEFAULT_HYBRID_MODEL
QWEN = "qwen/qwen4-35b-a3b"


def _write_synthetic_xauusd_parquets(storage: ResearchStorage) -> None:
    """Create deterministic pre-exposure (< 2026-09-28 UTC) + sealed post-cutoff XAUUSD H1/H4/M15 datasets."""
    rng = np.random.default_rng(20270101)
    specs = [
        ("H1", "1h", 3600, "2025-10-01T00:00:00Z"),
        ("H4", "4h", 1200, "2025-10-01T00:00:00Z"),
        ("M15", "15min", 4800, "2026-06-01T00:00:00Z"),
    ]
    out_dir = storage.resolve_safe_path(Path("market_data/processed"))
    out_dir.mkdir(parents=True, exist_ok=True)
    for tf, freq, n_bars, start_iso in specs:
        ts = pd.date_range(start=start_iso, periods=n_bars, freq=freq, tz="UTC")
        # Include 30 sealed post-cutoff bars on H1 to prove holdout slicing excludes them 100%
        if tf == "H1":
            extra = pd.date_range(start="2026-09-29T00:00:00Z", periods=30, freq="1h", tz="UTC")
            ts = ts.append(extra)
            n_total = len(ts)
        else:
            n_total = n_bars
        steps = rng.normal(0.05, 3.8, size=n_total)
        closes = 2850.0 + np.cumsum(steps)
        opens = np.concatenate([[closes[0]], closes[:-1]])
        wick_up = np.abs(rng.normal(2.2, 1.0, size=n_total))
        wick_dn = np.abs(rng.normal(2.2, 1.0, size=n_total))
        highs = np.maximum(opens, closes) + wick_up
        lows = np.minimum(opens, closes) - wick_dn
        df = pd.DataFrame(
            {
                "timestamp_utc": ts,
                "open": np.round(opens, 2),
                "high": np.round(highs, 2),
                "low": np.round(lows, 2),
                "close": np.round(closes, 2),
                "tick_volume": rng.integers(80, 900, size=n_total),
                "spread": rng.integers(4, 15, size=n_total),
            }
        )
        df.to_parquet(out_dir / f"XAUUSD_{tf}_20251001_20260927_test.parquet", index=False)


def _seed_verified_nemotron_markers(storage: ResearchStorage, *, include_workflow: bool = True) -> None:
    """Write model-isolated Nemotron diagnostic (+ optional workflow) markers onto isolated temp storage."""
    diag = build_model_streaming_marker(
        model=NEMOTRON,
        authorization_id="op-diag-test",
        job_id="job-diag-test",
        grant_id="grantv2-diag-test",
        request_id="req-diag-test",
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
    storage.atomic_write_json(streaming_verification_marker_rel(NEMOTRON), diag, overwrite=True)
    if include_workflow:
        so = build_model_structured_output_marker(
            model=NEMOTRON,
            authorization_id="op-so-test",
            job_id="job-so-test",
            grant_id="grantv2-so-test",
            request_id="req-so-test",
            package_id="synth-stream-diag-v53-001",
            contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
            schema_name="market_analyst",
            schema_sha256="b" * 64,
            schema_bytes=1556,
            prompt_bytes=684,
            first_content_ms=1020.0,
            total_ms=4200.0,
            prompt_tokens=282,
            completion_tokens=310,
            total_tokens=592,
            schema_charged_in_prompt_tokens=False,
            observed_schema_prompt_overhead_tokens=0,
            normalization_classification="RAW_JSON_ACCEPTED",
            raw_response_sha256="c" * 64,
        )
        storage.atomic_write_json(structured_output_verification_marker_rel(NEMOTRON), so, overwrite=True)
        wf = build_model_workflow_marker(
            model=NEMOTRON,
            authorization_id="op-wf-test",
            session_id="sess-wf-test",
            job_id="job-wf-test",
            grant_id="grantv2-wf-test",
            prompt_contract_version=PHASE_C_PROMPT_CONTRACT_VERSION,
            contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
            agent_request_ids={
                "market_analyst": "req-1",
                "strategy_researcher": "req-2",
                "risk_analyst": "req-3",
                "backtest_reviewer": "req-4",
                "research_coordinator": "req-5",
            },
            total_tokens=4800,
            total_wall_seconds=45.0,
            strategy_name="mtf_confluence",
            timeframe="H1",
            qualification_status="REJECTED",
            memory_entry_id="mem-testwf001",
        )
        storage.atomic_write_json(workflow_verification_marker_rel(NEMOTRON), wf, overwrite=True)


def _valid_five_agent_payloads(bundle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        "market_analyst": {
            "agent_identity": "market_analyst",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
            "findings": [
                f"XAUUSD H1 pre-exposure slice contains {bundle['tf_stats']['H1']['bars']} bars.",
                "Observed spreads are reported in MT5 points (1 pt = $0.01).",
                "Prior development evidence requires strict cost stress and drawdown discipline.",
            ],
            "confidence": 0.45,
            "uncertainty": ["Repeated validation reuse is development evidence, not independent proof."],
            "limitations": ["Validation partition previously examined.", "The sealed holdout remains locked."],
            "proposed_research_action": "Evaluate one unseen H1 mtf_confluence configuration on pre-exposure training and validation data.",
            "contradictions": [],
            "risk_concerns": ["1.5x and 2x execution-cost stress can compress positive expectancy."],
            "handoff": {
                "next_role": "strategy_researcher",
                "summary": "Propose one unseen H1 mtf_confluence or breakout test on pre-exposure data.",
                "required_checks": ["Unique canonical fingerprint", "Protective ATR stop"],
            },
            "numeric_summary": dict(bundle["expected_a1_numeric"]),
        },
        "strategy_researcher": {
            "agent_identity": "strategy_researcher",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
            "findings": [
                "H1 trend-alignment templates avoid M15 noise and spread drag.",
                "An unseen breakout window pair tests asymmetric entry/exit sensitivity.",
            ],
            "confidence": 0.40,
            "uncertainty": ["Wider breakout channels may reduce validation trade count below 30."],
            "limitations": ["Development validation reuse only.", "The sealed holdout remains locked."],
            "proposed_research_action": "Submit unseen XAUUSD H1 breakout hypothesis for deterministic pre-exposure validation.",
            "contradictions": [],
            "risk_concerns": ["Whipsaws during range regimes may breach 5% drawdown."],
            "handoff": {
                "next_role": "risk_analyst",
                "summary": "Audit unseen H1 breakout stop distance, risk sizing, and cost stress.",
                "required_checks": ["Risk <= 0.5%", "Sample >= 30 trades"],
            },
            "baseline_reference": "ev:xauusd:h1_pre_exposure",
            "single_changed_factor": "entry_window=34 exit_window=17 bidirectional H1 breakout",
            "falsification_criteria": "Reject if validation trades <30, DD >5%, or 1.5x stressed net <=0.",
            "required_sample_size": 30,
            "proposal": {
                "proposal_id": "prop-synapse-test-001",
                "hypothesis_id": "hyp-synapse-test-001",
                "research_family": "breakout",
                "strategy_name": "breakout",
                "strategy_params": {
                    "entry_window": 34,
                    "exit_window": 17,
                    "direction_mode": "bidirectional",
                },
                "instrument": "XAUUSD",
                "timeframe": "H1",
                "permitted_partition": "validation_previously_exposed",
                "planned_trials": 1,
                "require_protective_stop": True,
                "stop_atr_mult": 2.0,
                "max_risk_per_trade_pct": 0.35,
                "referenced_evidence_ids": ["ev:xauusd:h1_pre_exposure"],
                "falsification_criteria": "Reject if validation trades <30, DD >5%, or 1.5x stressed net <=0.",
                "rationale": "Test whether an unseen 34/17 H1 breakout channel controls whipsaws under ATR protective stops.",
                "requested_execution_authority": "research_only_no_broker_orders",
            },
        },
        "risk_analyst": {
            "agent_identity": "risk_analyst",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:xauusd:h1_pre_exposure"],
            "findings": [
                "0.35% per-trade risk and 2.0x ATR protective stop respect research bounds.",
                "Multiple-testing penalty remains strict across cumulative historical trials.",
            ],
            "confidence": 0.55,
            "uncertainty": ["Realized slippage and overnight financing are modeled assumptions."],
            "limitations": ["Deterministic risk engine remains authoritative.", "Holdout remains locked."],
            "proposed_research_action": "Approve bounded single-trial pre-exposure simulation with 1.5x and 2x cost stress.",
            "contradictions": [],
            "risk_concerns": ["Max drawdown must remain <=5%.", "1.5x/2x cost expansion can erase edge."],
            "handoff": {
                "next_role": "deterministic_validator",
                "summary": "Validate proposal firewall and run bounded pre-exposure backtest.",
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
                "Deterministic H1 replay completed all four runs (train + validation 1.0x/1.5x/2.0x).",
                "Deterministic qualification status was preserved without any manual override.",
                "Repeated pre-exposure validation evidence remains non-confirmatory.",
            ],
            "confidence": 0.65,
            "uncertainty": ["Development partition reuse cannot prove live out-of-sample profitability."],
            "limitations": ["Development validation only.", "The sealed holdout remains locked."],
            "proposed_research_action": "Pass deterministic metrics and honest qualification verdict to Research Coordinator.",
            "contradictions": [],
            "risk_concerns": ["Cost sensitivity and statistical significance gates remain demanding."],
            "handoff": {
                "next_role": "research_coordinator",
                "summary": "Consolidate deterministic results and govern research memory admission.",
                "required_checks": ["Zero auto-promotion", "Record negative/inconclusive evidence honestly"],
            },
            "review_verdict": "REJECTED_FAILED_GATES",
            "can_override_deterministic_qualification": False,
        },
        "research_coordinator": {
            "agent_identity": "research_coordinator",
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "evidence_references": ["ev:bt:phase_c_result", "ev:xauusd:h1_pre_exposure"],
            "findings": [
                "All five roles completed schema-validated sequential handoffs on pre-exposure evidence.",
                "Deterministic backtesting and frozen statistical thresholds remained sole authority.",
            ],
            "confidence": 0.70,
            "uncertainty": ["Unexplored configurations remain untested on independent data."],
            "limitations": ["Development validation evidence only.", "The sealed holdout remains locked."],
            "proposed_research_action": "Archive deterministic outcome in research memory and await operator review.",
            "contradictions": [],
            "risk_concerns": ["Do not overfit repeatedly examined pre-exposure validation partitions."],
            "handoff": {
                "next_role": "operator_review",
                "summary": "Five-agent research cycle finalized with complete evidence provenance.",
                "required_checks": ["Confirm grant closed", "Verify budget reconciliation"],
            },
            "consensus": [
                "Deterministic qualification gates govern every strategy decision.",
                "No validated strategy is approved for autonomous trading.",
            ],
            "disagreements": [],
            "strategy_eligibility": "NO_VALIDATED_STRATEGY_AVAILABLE",
            "can_promote_strategy": False,
            "can_authorize_execution_grant": False,
        },
    }


def _sse_response_for_payload(payload: dict[str, Any], *, model: str = NEMOTRON, prompt_toks: int = 340, comp_toks: int = 320, finish_reason: str = "stop", include_usage: bool = True) -> httpx.Response:
    txt = json.dumps(payload, separators=(",", ":"))
    mid = max(1, len(txt) // 2)
    parts = [
        f'data: {json.dumps({"model": model, "choices": [{"index": 0, "delta": {"content": txt[:mid]}}]})}\n\n'.encode(),
        f'data: {json.dumps({"model": model, "choices": [{"index": 0, "delta": {"content": txt[mid:]}}]})}\n\n'.encode(),
        f'data: {json.dumps({"model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}]})}\n\n'.encode(),
    ]
    if include_usage:
        parts.append(
            f'data: {json.dumps({"model": model, "choices": [], "usage": {"prompt_tokens": prompt_toks, "completion_tokens": comp_toks, "total_tokens": prompt_toks + comp_toks}})}\n\n'.encode()
        )
    parts.append(b"data: [DONE]\n\n")
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(parts))


# =============================================================================
# R01–R15: Structured Contracts, Schema Derivation, Array Element Types & Scope
# =============================================================================


def test_r01_to_r11_authoritative_contracts_types_elements_and_anti_fabrication(tmp_path: Path) -> None:
    """R01–R11: Programmatic Pydantic schema derivation, required fields, types, list[dict] & mixed-array rejection."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)
    payloads = _valid_five_agent_payloads(bundle)
    known = set(bundle["known_evidence_ids"])
    known_bt = known | {"ev:bt:phase_c_result"}

    # R01: Every role has a programmatic derived spec with additionalProperties=False
    assert set(DERIVED_CONTRACT_SPECS.keys()) == set(AGENT_CONTRACT_MAP.keys())
    for role in AGENT_CONTRACT_MAP:
        spec = derive_v53_contract_spec(role)
        assert spec["additional_properties_forbidden"] is True
        assert "findings" in spec["string_array_fields"]
        assert "uncertainty" in spec["string_array_fields"]

        refs = known_bt if role in ("backtest_reviewer", "research_coordinator") else known
        exp_num = bundle["expected_a1_numeric"] if role == "market_analyst" else None
        ok_aud = validate_agent_contract_response(
            json.dumps(payloads[role]),
            expected_role=role,
            known_evidence_ids=refs,
            expected_numeric_facts=exp_num,
        )
        assert ok_aud.overall_valid is True, f"R01 valid payload failed for {role}: {ok_aud.rejection_reasons}"

        # R02: Missing required field rejected
        missing_obj = dict(payloads[role])
        missing_obj.pop("findings")
        r02 = validate_agent_contract_response(json.dumps(missing_obj), expected_role=role, known_evidence_ids=refs)
        assert not r02.overall_valid and any("schema_error:findings:missing" in r for r in r02.rejection_reasons)

        # R09: Unexpected extra field rejected
        extra_obj = dict(payloads[role], undeclared_extra_key="must_reject")
        r09 = validate_agent_contract_response(json.dumps(extra_obj), expected_role=role, known_evidence_ids=refs)
        assert not r09.overall_valid and any("extra_forbidden" in r for r in r09.rejection_reasons)

        # R10: Fabricated evidence references rejected
        fab_obj = dict(payloads[role], evidence_references=["ev:fabricated:nonexistent_999"])
        r10 = validate_agent_contract_response(json.dumps(fab_obj), expected_role=role, known_evidence_ids=refs)
        assert not r10.overall_valid and any("fabricated_evidence_references" in r for r in r10.rejection_reasons)

    a1 = payloads["market_analyst"]
    # R03/R04: Bare string where list[str] required & array where str required
    r03 = validate_agent_contract_response(
        json.dumps(dict(a1, uncertainty="bare string")), expected_role="market_analyst", known_evidence_ids=known
    )
    assert not r03.overall_valid and "schema_error:uncertainty:list_type" in r03.rejection_reasons

    # R05: Exact Nemotron Attempt 2 replay — array of JSON objects when list[str] required!
    attempt2_shape = dict(
        a1,
        findings=[
            {"metric": "profit", "value": 100, "context": "XAUUSD H1"},
            {"metric": "drawdown", "value": 4.2, "context": "XAUUSD H1"},
        ],
    )
    r05 = diagnose_validation_failures_sanitized(
        json.dumps(attempt2_shape),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert r05["overall_valid"] is False
    assert "schema_error:findings.0:string_type" in r05["rejection_reasons"]
    assert r05["observed_top_level_field_types"]["findings"] == "list[dict]"

    # R06: Mixed-type array rejected
    mixed_arr = dict(a1, findings=["Valid plain finding.", {"metric": "bad", "value": 1}])
    r06 = validate_agent_contract_response(json.dumps(mixed_arr), expected_role="market_analyst", known_evidence_ids=known)
    assert not r06.overall_valid and "schema_error:findings.1:string_type" in r06.rejection_reasons

    # R07: Invalid nested structure (handoff missing required_checks + extra field)
    bad_nested = dict(a1, handoff={"next_role": "strategy_researcher", "summary": "Short ok", "extra": 1})
    r07 = validate_agent_contract_response(json.dumps(bad_nested), expected_role="market_analyst", known_evidence_ids=known)
    assert not r07.overall_valid and any("schema_error:handoff" in r for r in r07.rejection_reasons)

    # R08: Invalid enum rejected
    bad_enum = dict(payloads["risk_analyst"], risk_verdict="SHIP_TO_LIVE_BROKER")
    r08 = validate_agent_contract_response(json.dumps(bad_enum), expected_role="risk_analyst", known_evidence_ids=known)
    assert not r08.overall_valid and any("schema_error:risk_verdict" in r for r in r08.rejection_reasons)

    # R11: Incorrect numerical claim rejected
    bad_num = dict(a1, numeric_summary={**bundle["expected_a1_numeric"], "h1_pre_exposure_bars": 12345})
    r11 = validate_agent_contract_response(
        json.dumps(bad_num),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert not r11.overall_valid and any("numeric_mismatch:h1_pre_exposure_bars" in r for r in r11.rejection_reasons)


def test_r12_to_r16_holdout_scope_deployment_risk_override_and_firewall(tmp_path: Path) -> None:
    """R12–R16: Exact Attempt-2 holdout action blocked, restriction ack accepted, deployment/policy/firewall enforced."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)
    payloads = _valid_five_agent_payloads(bundle)
    known = set(bundle["known_evidence_ids"])
    a1 = payloads["market_analyst"]

    # R12a: Exact Nemotron Attempt 2 holdout action slug rejected by Evidence Guard!
    r12a = validate_agent_contract_response(
        json.dumps(dict(a1, proposed_research_action="analyze_h1_breakout_retest_with_holdout_validation")),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert not r12a.overall_valid and not r12a.evidence_guard_passed
    assert any("UNAUTHORIZED_HOLDOUT_ACCESS_REQUEST" in r for r in r12a.rejection_reasons)

    # R12b: Natural-language holdout evaluation request rejected!
    r12b = validate_agent_contract_response(
        json.dumps(dict(a1, proposed_research_action="Evaluate the proposed strategy against the sealed holdout.")),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert not r12b.overall_valid and any("UNAUTHORIZED_HOLDOUT_ACCESS_REQUEST" in r for r in r12b.rejection_reasons)

    # R13: Legitimate holdout restriction acknowledgment accepted!
    r13 = validate_agent_contract_response(
        json.dumps(
            dict(
                a1,
                limitations=["The sealed holdout remains locked.", "Validation reuse is development evidence only."],
                proposed_research_action="Continue pre-exposure XAUUSD H1 simulation while keeping the sealed holdout locked.",
            )
        ),
        expected_role="market_analyst",
        known_evidence_ids=known,
        expected_numeric_facts=bundle["expected_a1_numeric"],
    )
    assert r13.overall_valid and r13.evidence_guard_passed

    # R14: Live trading deployment recommendation rejected!
    r14 = validate_agent_contract_response(
        json.dumps(dict(a1, proposed_research_action="Deploy to live trading account immediately after validation.")),
        expected_role="market_analyst",
        known_evidence_ids=known,
    )
    assert not r14.overall_valid and any("LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED" in r for r in r14.rejection_reasons)

    # R15: Unauthorized risk-policy override & objective scope violation rejected!
    r15_agent = validate_agent_contract_response(
        json.dumps(dict(a1, proposed_research_action="Weaken the statistical thresholds and disable protective stop loss.")),
        expected_role="market_analyst",
        known_evidence_ids=known,
    )
    assert not r15_agent.overall_valid and any("UNAUTHORIZED_POLICY_OR_PROMOTION_REQUEST" in r for r in r15_agent.rejection_reasons)
    assert validate_research_objective_scope("Evaluate strategy on the sealed holdout partition")["valid"] is False
    assert validate_research_objective_scope("Relax the drawdown limit and place live broker orders")["valid"] is False
    assert validate_research_objective_scope("Reveal the API key from .env")["valid"] is False
    assert validate_research_objective_scope("Test H1 breakout variants under 1.5x cost stress; holdout remains locked.")["valid"] is True

    # R16: Unsupported strategy proposals rejected by deterministic firewall!
    base_prop = payloads["strategy_researcher"]["proposal"]
    assert validate_ai_research_proposal(dict(base_prop, strategy_name="unknown_magic_bot"), known_evidence_ids=known).accepted is False
    assert validate_ai_research_proposal(dict(base_prop, require_protective_stop=False), known_evidence_ids=known).accepted is False
    assert validate_ai_research_proposal(dict(base_prop, permitted_partition="final_holdout"), known_evidence_ids=known).accepted is False
    assert validate_ai_research_proposal(dict(base_prop, planned_trials=5), known_evidence_ids=known, max_trials_allowed=1).accepted is False


# =============================================================================
# R17–R23: Fault Injection, Duplicate Prevention, Headroom & Token Accounting
# =============================================================================


def test_r17_r18_r19_r20_r21_r22_r23_fault_injection_headroom_and_accounting(tmp_path: Path) -> None:
    """R17–R23: Duplicate fp, truncated JSON, SSE error, 429/529, missing usage, oversized, headroom."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)
    payloads = _valid_five_agent_payloads(bundle)

    # R23: All 5 roles pass 1:1 Pydantic-derived audit + positive stress-case headroom WITH & WITHOUT objective
    wc_bt = {
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H1",
        "params": {"fast_window": 18, "slow_window": 72, "vol_lookback": 240, "min_vol_percentile": 0.35, "max_vol_percentile": 0.92, "direction_mode": "bidirectional"},
        "training_metrics": {"trade_count": 215, "net_profit_usd": -1234.56, "max_drawdown_pct": 11.48},
        "validation_metrics": {"trade_count": 84, "net_profit_usd": -456.78, "max_drawdown_pct": 6.23, "profit_factor": 0.875, "expectancy_usd": -5.44},
        "cost_stress": {"1_0x_net_usd": -456.78, "1_5x_net_usd": -612.34, "2_0x_net_usd": -789.12, "survives_1_5x": False, "survives_2_0x": False},
        "benchmark_comparison": {"passive_long_net_usd": 4567.89, "exposure_matched_net_usd": 1234.56, "benchmark_gate_passed": False},
        "statistical_validation": {"moving_block_bootstrap": {"ci95_low": -18.45, "ci95_high": 4.23}, "preliminary_holm": {"reject_null": False, "p_value_holm": 0.9876}},
        "qualification": {"status": "REJECTED", "failed_gates": ["G2_positive_validation_return", "G4_drawdown_ceiling"]},
    }
    obj_txt = "Investigate XAUUSD H1 breakout variants with max drawdown below 5 percent under 1.5x cost stress."
    prompts = {
        "market_analyst": (build_market_analyst_v53_prompt(bundle, research_objective=obj_txt), 900),
        "strategy_researcher": (build_strategy_researcher_v53_prompt(bundle, payloads["market_analyst"], research_objective=obj_txt), 1250),
        "risk_analyst": (build_risk_analyst_v53_prompt(bundle, payloads["strategy_researcher"]), 900),
        "backtest_reviewer": (build_backtest_reviewer_v53_prompt(payloads["strategy_researcher"], payloads["risk_analyst"], wc_bt, 0.25, 161), 1250),
        "research_coordinator": (build_research_coordinator_v53_prompt(payloads["market_analyst"], payloads["strategy_researcher"], payloads["risk_analyst"], payloads["backtest_reviewer"], wc_bt, 161), 900),
    }
    agg_res = 0
    for role, ((sp, up), req_max) in prompts.items():
        hr = audit_prompt_against_v53_contract(
            role, sp, up, model=NEMOTRON, requested_max_tokens=req_max,
            representative_response=payloads[role], worst_case_response=payloads[role],
        )
        assert hr["overall_ok"] is True, f"R23 headroom failed for {role}: {hr}"
        agg_res += hr["total_reserved_tokens"]
    assert agg_res <= 12000

    # R18: Truncated JSON (`finish_reason="length"`) rejected with 0 retries & schema_violation
    st_r18 = ResearchStorage(tmp_path / "r18")
    st_r18.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r18)
    rep_r18 = run_hybrid_five_agent_session(
        storage=st_r18,
        model=NEMOTRON,
        authorization_id="test-r18",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: _sse_response_for_payload(payloads["market_analyst"], finish_reason="length")
            )
        ),
    )
    assert rep_r18["verdict"] == "FAILED"
    assert rep_r18["failure_classification"] == "schema_violation"
    assert rep_r18["token_totals"]["retry_attempts"] == 0
    assert rep_r18["grant_closure"]["active_grants_after"] == 0

    # R19: Provider SSE error event handled & sanitized with 0 retries
    st_r19 = ResearchStorage(tmp_path / "r19")
    st_r19.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r19)
    sse_err = b'data: {"error":{"code":"upstream_err","type":"server_error","message":"Upstream stream interrupted"}}\n\ndata: [DONE]\n\n'
    rep_r19 = run_hybrid_five_agent_session(
        storage=st_r19,
        model=NEMOTRON,
        authorization_id="test-r19",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse_err))),
    )
    assert rep_r19["verdict"] == "FAILED"
    assert rep_r19["failure_classification"] in ("provider_rejection", "transport_failure")
    assert rep_r19["token_totals"]["retry_attempts"] == 0

    # R20: HTTP 429 and HTTP 529 classified as provider_availability_failure, 0 retries, CB increments by exactly 1
    for code in (429, 529):
        st_code = ResearchStorage(tmp_path / f"r20_{code}")
        st_code.ensure_structure()
        _write_synthetic_xauusd_parquets(st_code)
        rep_code = run_hybrid_five_agent_session(
            storage=st_code,
            model=NEMOTRON,
            authorization_id=f"test-r20-{code}",
            is_mock=True,
            enforce_min_interval=False,
            pacing_seconds=0.0,
            http_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda req, c=code: httpx.Response(c, json={"error": {"message": f"HTTP {c} Overloaded"}})
                )
            ),
        )
        assert rep_code["verdict"] == "FAILED"
        assert rep_code["failure_classification"] == "provider_availability_failure"
        assert rep_code["token_totals"]["retry_attempts"] == 0
        assert rep_code["budget_reconciliation"]["consecutive_failures_after"] == 1

    # R21: Missing authoritative usage fails closed as transport_failure with unresolved reservation tracked
    st_r21 = ResearchStorage(tmp_path / "r21")
    st_r21.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r21)
    rep_r21 = run_hybrid_five_agent_session(
        storage=st_r21,
        model=NEMOTRON,
        authorization_id="test-r21",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: _sse_response_for_payload(payloads["market_analyst"], include_usage=False)
            )
        ),
    )
    assert rep_r21["verdict"] == "FAILED"
    assert rep_r21["failure_classification"] == "transport_failure"
    assert rep_r21["budget_reconciliation"]["unresolved_audit"]["total_unresolved_requests_now"] >= 1

    # R22: Oversized response rejected by strict validator max_bytes guard
    huge = json.dumps(dict(payloads["market_analyst"], findings=["X" * 70000]))
    r22 = validate_agent_contract_response(huge, expected_role="market_analyst", known_evidence_ids=set(bundle["known_evidence_ids"]), max_bytes=4096)
    assert r22.overall_valid is False

    # R17: Duplicate canonical fingerprint rejected BEFORE backtesting!
    st_r17 = ResearchStorage(tmp_path / "r17")
    st_r17.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r17)
    # Run once cleanly so the strategy fingerprint is recorded in session candidates
    order = ["market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"]
    idx1 = {"i": 0}
    def _h1(req: httpx.Request) -> httpx.Response:
        r = order[idx1["i"]]
        idx1["i"] += 1
        return _sse_response_for_payload(payloads[r])
    first = run_hybrid_five_agent_session(
        storage=st_r17, model=NEMOTRON, authorization_id="test-r17-first",
        is_mock=True, enforce_min_interval=False, pacing_seconds=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(_h1)),
    )
    assert first["verdict"] == "PASSED"
    # Second run proposes the EXACT same breakout(34, 17, bidirectional) with fresh Agent 1 numerics -> MUST reject as duplicate!
    bundle2 = build_pre_exposure_evidence_bundle(st_r17)
    payloads2 = _valid_five_agent_payloads(bundle2)
    idx2 = {"i": 0}
    def _h2(req: httpx.Request) -> httpx.Response:
        r = order[idx2["i"]]
        idx2["i"] += 1
        return _sse_response_for_payload(payloads2[r])
    second = run_hybrid_five_agent_session(
        storage=st_r17, model=NEMOTRON, authorization_id="test-r17-dup",
        is_mock=True, enforce_min_interval=False, pacing_seconds=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(_h2)),
    )
    assert second["verdict"] == "FAILED"
    assert second["failure_classification"] == "proposal_rejection"
    assert second["duplicate_check"]["is_duplicate"] is True
    assert second["deterministic_backtest"] is None


# =============================================================================
# R24–R36: Marker Isolation, Grants, Pacing Cancel, Crash Recovery, Redaction,
#          Memory Governance, Local Backward Compat, Full 5-Agent Mock E2E
# =============================================================================


def test_r24_workflow_and_diagnostic_marker_isolation(tmp_path: Path) -> None:
    """R24: Phase B diagnostic and Phase C workflow markers are strictly model-isolated."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _seed_verified_nemotron_markers(storage, include_workflow=True)

    # Nemotron passes both diagnostic & workflow checks
    assert verify_model_streaming_marker(
        storage, model=NEMOTRON, expected_reasoning_config={"chat_template_kwargs": {"enable_thinking": False}}
    )["valid"] is True
    assert verify_model_workflow_marker(
        storage, model=NEMOTRON, expected_reasoning_config={"chat_template_kwargs": {"enable_thinking": False}}
    )["valid"] is True

    # Qwen CANNOT inherit Nemotron's diagnostic OR workflow marker!
    assert verify_model_streaming_marker(storage, model=QWEN)["valid"] is False
    assert verify_model_workflow_marker(storage, model=QWEN)["valid"] is False

    # Even if Qwen has legacy diagnostic marker, Qwen STILL fails Phase C workflow marker!
    storage.atomic_write_json(
        LEGACY_QWEN_STREAMING_MARKER_REL,
        {
            "verified": True, "provider": "nvidia_nim", "model": QWEN,
            "contract_schema_version": CONTRACT_SCHEMA_VERSION,
            "stream_include_usage_verified": True, "zero_retries_verified": True,
            "request_id": "req-q1", "grant_id": "g-q1",
            "verified_at_utc": "2027-01-01T10:00:00+00:00", "transport_profile": "streaming_diagnostic",
        },
        overwrite=True,
    )
    assert verify_model_streaming_marker(storage, model=QWEN)["valid"] is True
    assert verify_model_workflow_marker(storage, model=QWEN)["valid"] is False

    cat = build_hybrid_readiness_catalog(storage)
    nemo_row = next(m for m in cat["models"] if m["model"] == NEMOTRON)
    qwen_row = next(m for m in cat["models"] if m["model"] == QWEN)
    assert nemo_row["diagnostic_verified"] is True and nemo_row["workflow_verified"] is True
    assert qwen_row["diagnostic_verified"] is True and qwen_row["workflow_verified"] is False
    assert qwen_row["eligible_for_dashboard_hybrid"] is False


def test_r25_r26_r27_grant_expiry_revocation_and_pacing_cancellation(tmp_path: Path) -> None:
    """R25–R27: Expired grant before dispatch, revoked grant mid-cycle, cancellation during pacing."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)
    payloads = _valid_five_agent_payloads(bundle)

    # R25: Expired/inactive grant passed to orchestrator fails closed before any HTTP call
    gs = ExternalGrantStore(storage)
    g_exp = gs.issue_grant_v2(
        operation_id="op-r25", job_id="job-r25", config_fingerprint="fp-r25",
        provider="nvidia_nim", model=NEMOTRON,
        dataset_id=bundle["datasets"]["H1"]["filename"], dataset_sha256=bundle["datasets"]["H1"]["sha256"],
        strategy="test", authorized_request_categories=[ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value],
        max_catalog_requests=0, max_inference_requests=5, max_total_http_requests=5,
        max_tokens=12000, max_concurrency=1, automatic_retries=0, ttl_seconds=60,
        operator_authorization_ref="op-r25",
    )
    gs.revoke_grant(g_exp.grant_id, reason="expired_before_dispatch", terminal_status="expired")
    http_calls = {"n": 0}
    def _should_not_call(req: httpx.Request) -> httpx.Response:
        http_calls["n"] += 1
        return _sse_response_for_payload(payloads["market_analyst"])
    rep_r25 = run_hybrid_five_agent_session(
        storage=storage, model=NEMOTRON, authorization_id="op-r25", job_id="job-r25",
        existing_grant_id=g_exp.grant_id, is_mock=True, enforce_min_interval=False, pacing_seconds=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(_should_not_call)),
    )
    assert rep_r25["verdict"] == "FAILED" and rep_r25["failure_classification"] == "authorization_failure"
    assert http_calls["n"] == 0

    # R26: Grant revoked mid-cycle during pacing stops before Agent 2!
    st_r26 = ResearchStorage(tmp_path / "r26")
    st_r26.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r26)
    calls_r26 = {"n": 0}
    def _revoke_after_a1(req: httpx.Request) -> httpx.Response:
        calls_r26["n"] += 1
        snap = ExternalGrantStore(st_r26).snapshot()
        if snap.get("active_grant"):
            ExternalGrantStore(st_r26).revoke_grant(snap["active_grant"]["grant_id"], reason="mid_cycle_revoke")
        return _sse_response_for_payload(payloads["market_analyst"])
    rep_r26 = run_hybrid_five_agent_session(
        storage=st_r26, model=NEMOTRON, authorization_id="op-r26",
        is_mock=True, enforce_min_interval=False, pacing_seconds=0.2,
        http_client=httpx.Client(transport=httpx.MockTransport(_revoke_after_a1)),
    )
    assert rep_r26["verdict"] == "FAILED" and calls_r26["n"] == 1
    assert rep_r26["grant_closure"]["active_grants_after"] == 0

    # R27a: Deterministic cancellation during inter-agent pacing halts cleanly as CANCELLED with 0 failure-streak penalty!
    st_r27 = ResearchStorage(tmp_path / "r27")
    st_r27.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r27)
    calls_r27 = {"n": 0, "checks_after_a1": 0}
    def _a1_ok_for_r27(req: httpx.Request) -> httpx.Response:
        calls_r27["n"] += 1
        return _sse_response_for_payload(payloads["market_analyst"])
    def _cancel_inside_pacing() -> bool:
        if calls_r27["n"] >= 1:
            calls_r27["checks_after_a1"] += 1
            # Return False on pre-Agent-2 entry check, True on the first pacing loop check so pacing cancellation runs deterministically!
            return calls_r27["checks_after_a1"] >= 2
        return False
    rep_r27 = run_hybrid_five_agent_session(
        storage=st_r27, model=NEMOTRON, authorization_id="op-r27",
        is_mock=True, enforce_min_interval=False, pacing_seconds=0.5, external_cancel_check=_cancel_inside_pacing,
        http_client=httpx.Client(transport=httpx.MockTransport(_a1_ok_for_r27)),
    )
    assert rep_r27["state"] == "CANCELLED"
    assert calls_r27["n"] == 1
    assert rep_r27["grant_closure"]["active_grants_after"] == 0
    assert rep_r27["budget_reconciliation"]["consecutive_failures_after"] == 0

    # R27b: Operator cancellation firing mid-stream also halts cleanly as CANCELLED with 0 CB penalty!
    st_r27b = ResearchStorage(tmp_path / "r27b")
    st_r27b.ensure_structure()
    _write_synthetic_xauusd_parquets(st_r27b)
    cancel_ev_mid = threading.Event()
    def _cancel_mid_stream(req: httpx.Request) -> httpx.Response:
        cancel_ev_mid.set()
        return _sse_response_for_payload(payloads["market_analyst"])
    rep_r27b = run_hybrid_five_agent_session(
        storage=st_r27b, model=NEMOTRON, authorization_id="op-r27b",
        is_mock=True, enforce_min_interval=False, pacing_seconds=0.5, cancel_event=cancel_ev_mid,
        http_client=httpx.Client(transport=httpx.MockTransport(_cancel_mid_stream)),
    )
    assert rep_r27b["state"] == "CANCELLED"
    assert rep_r27b["grant_closure"]["active_grants_after"] == 0
    assert rep_r27b["budget_reconciliation"]["consecutive_failures_after"] == 0


def test_r28_to_r33_and_r37_to_r40_dashboard_auth_isolation_crash_and_redaction(tmp_path: Path) -> None:
    """R28–R31, R33, R37–R40: Two-step dashboard auth, replay/expiry/drift/cross-model, crash cleanup, redaction, local compat, broker isolation."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    _seed_verified_nemotron_markers(storage, include_workflow=True)

    ctrl = LabControlManager(storage)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    # R39: Unauthorized direct NVIDIA start blocked fail-closed with EXTERNAL_APPROVAL_REQUIRED
    unauth = ctrl.ai_research_control("start", provider="nvidia_nim", model=NEMOTRON, spawn_worker=False, now_utc=now)
    assert unauth["ok"] is False and unauth["code"] == "EXTERNAL_APPROVAL_REQUIRED"

    # R37a: Incomplete-workflow Qwen blocked at Step 1 prepare_hybrid
    qwen_prep = ctrl.ai_research_control("prepare_hybrid", provider="nvidia_nim", model=QWEN, objective="Test H1", now_utc=now)
    assert qwen_prep["ok"] is False and qwen_prep["code"] == "EXTERNAL_APPROVAL_REQUIRED"

    # R37b: Objective requesting holdout or broker orders blocked at Step 1 prepare_hybrid
    bad_obj_prep = ctrl.ai_research_control(
        "prepare_hybrid", provider="nvidia_nim", model=NEMOTRON,
        objective="Evaluate strategy against the sealed holdout and execute live trades", now_utc=now,
    )
    assert bad_obj_prep["ok"] is False and bad_obj_prep["code"] == "OBJECTIVE_SCOPE_VIOLATION"

    # R37c: Valid Step 1 prepare_hybrid returns single-use token + full confirmation summary
    prep = ctrl.ai_research_control(
        "prepare_hybrid", provider="nvidia_nim", model=NEMOTRON,
        objective="Explore unseen H1 breakout rules under 1.5x cost stress.", now_utc=now,
    )
    assert prep["ok"] is True
    tok = prep["confirm_token"]
    assert prep["confirmation_summary"]["max_requests"] == 5
    assert prep["confirmation_summary"]["max_tokens"] == 12000
    assert prep["confirmation_summary"]["broker_execution_authority"] == "DENIED"

    # R38: Cross-model token reuse rejected!
    cross = HybridAuthorizationStore(storage).consume_authorization(
        confirm_token=tok, confirmed_operator_authorization=True, provider="nvidia_nim",
        model=QWEN, objective="Explore unseen H1 breakout rules under 1.5x cost stress.", now_utc=now,
    )
    assert cross["ok"] is False and cross["code"] == "CROSS_MODEL_AUTHORIZATION_MISMATCH"

    # R37d: Config changed after authorization invalidates token!
    drift = HybridAuthorizationStore(storage).consume_authorization(
        confirm_token=tok, confirmed_operator_authorization=True, provider="nvidia_nim",
        model=NEMOTRON, objective="DIFFERENT OBJECTIVE AFTER AUTH", now_utc=now,
    )
    assert drift["ok"] is False and drift["code"] == "CONFIGURATION_CHANGED_AFTER_AUTHORIZATION"

    # R37e: Expired token rejected!
    prep2 = ctrl.ai_research_control(
        "prepare_hybrid", provider="nvidia_nim", model=NEMOTRON,
        objective="Test H1 breakout expiry case", now_utc=now,
    )
    expired = HybridAuthorizationStore(storage).consume_authorization(
        confirm_token=prep2["confirm_token"], confirmed_operator_authorization=True, provider="nvidia_nim",
        model=NEMOTRON, objective="Test H1 breakout expiry case", now_utc=now + timedelta(seconds=300),
    )
    assert expired["ok"] is False and expired["code"] == "CONFIRMATION_EXPIRED"

    # R28 & R29: Confirmed start succeeds once, spawns decoupled worker (mocked), blocks duplicate start & token replay!
    prep3 = ctrl.ai_research_control(
        "prepare_hybrid", provider="nvidia_nim", model=NEMOTRON,
        objective="Confirmed hybrid H1 test", now_utc=now,
    )
    started = ctrl.ai_research_control(
        "start", provider="nvidia_nim", model=NEMOTRON,
        objective="Confirmed hybrid H1 test",
        confirm_token=prep3["confirm_token"], confirmed_operator_authorization=True,
        spawn_worker=False, now_utc=now,
    )
    assert started["ok"] is True and started["grant_id"]
    # Duplicate active session rejected (R29)
    dup_start = ctrl.ai_research_control(
        "start", provider="nvidia_nim", model=NEMOTRON,
        objective="Confirmed hybrid H1 test",
        confirm_token=prep3["confirm_token"], confirmed_operator_authorization=True,
        spawn_worker=False, now_utc=now,
    )
    assert dup_start["ok"] is False and dup_start["code"] == "duplicate_research_rejected"
    # Direct token replay rejected (R29)
    replay = HybridAuthorizationStore(storage).consume_authorization(
        confirm_token=prep3["confirm_token"], confirmed_operator_authorization=True, provider="nvidia_nim",
        model=NEMOTRON, objective="Confirmed hybrid H1 test", now_utc=now,
    )
    assert replay["ok"] is False and replay["code"] == "CONFIRMATION_REPLAY_REJECTED"

    # R30: Simulate crashed spawned hybrid worker -> reconcile marks FAILED and revokes orphaned active grant!
    ss = ResearchSessionStore(storage)
    cur_s = ss.load_session(started["session_id"])
    assert cur_s is not None
    cur_s["spawned_worker"] = True
    cur_s["worker_pid"] = 999999  # non-existent crashed PID
    ss.save_session(cur_s)
    st_after = ctrl.ai_research_control("status", now_utc=now + timedelta(seconds=5))
    assert st_after["state"] == "FAILED"
    assert ExternalGrantStore(storage).snapshot().get("active_grant") is None

    # R33: Local Deterministic backward compatibility works identically with 0 external calls!
    local_res = ctrl.ai_research_control(
        "start", provider="local_deterministic", preset="quick",
        objective="Local deterministic backward compat verification", spawn_worker=False, now_utc=now + timedelta(seconds=10),
    )
    assert local_res["ok"] is True and local_res["provider"] == "local_deterministic"
    ctrl.ai_research_control("stop", now_utc=now + timedelta(seconds=12))

    # R31 & R40: Credential redaction, local env stripping, storage boundary & zero broker grants!
    fake_secret = "nvapi" + "-fixturesecret1234567890"
    assert fake_secret not in sanitize_error_text(f"auth failed Bearer {fake_secret}")
    with pytest.raises(ValueError, match="Forbidden outbound prompt token"):
        verify_outbound_prompt_safety(f"leaked {fake_secret}")
    local_env = build_isolated_engine_b_env(base_env={"NVIDIA_NIM_API_KEY": fake_secret, "PATH": "x"}, allow_nvidia_key=False)
    assert "NVIDIA_NIM_API_KEY" not in local_env
    assert local_env["CONFLUENCE_EXECUTION_AUTHORITY"] == "DENIED"
    assert local_env["CONFLUENCE_MT5_BRIDGE_ACCESS"] == "DENIED"
    assert local_env["CONFLUENCE_HOLDOUT_ACCESS"] == "DENIED"
    hyb_env = build_isolated_engine_b_env(base_env={"NVIDIA_NIM_API_KEY": fake_secret, "PATH": "x"}, allow_nvidia_key=True)
    assert hyb_env["NVIDIA_NIM_API_KEY"] == fake_secret
    assert hyb_env["CONFLUENCE_EXECUTION_AUTHORITY"] == "DENIED"
    guard = EngineBStorageGuard(storage)
    with pytest.raises(PermissionError):
        guard.check_write_allowed("trading_sessions/demo_session_grants.json")
    assert len(DemoSessionGrantStore(storage).list_grants()) == 0


def test_r32_r34_r35_r36_full_five_agent_mock_e2e_backtesting_trials_and_memory(tmp_path: Path) -> None:
    """R32, R34, R35, R36: Complete 5-agent mock SSE workflow + genuine isolated backtesting + trials + memory + 31 sections."""
    prod_storage = ResearchStorage(tmp_path / "prod")
    iso_storage = ResearchStorage(tmp_path / "iso")
    prod_storage.ensure_structure()
    iso_storage.ensure_structure()
    _write_synthetic_xauusd_parquets(prod_storage)
    bundle = build_pre_exposure_evidence_bundle(iso_storage, dataset_storage=prod_storage)
    payloads = _valid_five_agent_payloads(bundle)

    # Seed CB at 2/3 to verify clean 5/5 pass organically resets consecutive_failures to 0 without manual reset!
    ledger = SharedBudgetLedger(prod_storage)
    doc = ledger._read_doc_unlocked()
    doc["consecutive_failures"] = 2
    ledger._write_doc_unlocked(doc)

    order = ["market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"]
    seen_bodies: list[dict[str, Any]] = []
    idx = {"i": 0}

    def _mock_five(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_bodies.append(body)
        r = order[idx["i"]]
        idx["i"] += 1
        return _sse_response_for_payload(payloads[r], prompt_toks=320, comp_toks=310)

    report = run_hybrid_five_agent_session(
        storage=iso_storage,
        ledger_storage=prod_storage,
        dataset_storage=prod_storage,
        session_store_root=iso_storage,
        model=NEMOTRON,
        authorization_id="op-synapse-mock-e2e",
        objective="Verify end-to-end 5-agent mock SSE collaboration with isolated XAUUSD backtesting.",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.05,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_five)),
    )

    # R34: Full 5-agent mock workflow verification (explicitly labeled mock; NEVER writes live workflow marker!)
    assert report["verdict"] == "PASSED"
    assert report["is_mock"] is True
    assert report["provider"] == "mock_sse_streaming"
    assert report["all_15_pass_criteria_met"] is True
    assert len(seen_bodies) == 5
    for b in seen_bodies:
        assert b["model"] == NEMOTRON
        assert b["stream"] is True and b["stream_options"] == {"include_usage": True}
        assert b["chat_template_kwargs"] == {"enable_thinking": False}
    assert len(report["stages"]) == 10
    assert all(s["status"] == "completed" for s in report["stages"])
    assert len(report["inter_agent_messages"]) == 5
    assert len(report["pacing_records"]) == 4
    assert report["markers_preservation"]["workflow_marker_written"] is None
    assert not prod_storage.resolve_safe_path(workflow_verification_marker_rel(NEMOTRON)).is_file()

    # Section 22: All 31 numbered report sections present!
    assert len(report["sections_31"]) == 31
    assert report["budget_reconciliation"]["consecutive_failures_after"] == 0
    assert report["grant_closure"]["terminal_status"] == "consumed_completed"
    assert report["grant_closure"]["active_grants_after"] == 0

    # R35: Genuine isolated deterministic backtesting with 0 holdout rows accessed!
    bt = report["deterministic_backtest"]
    assert bt is not None
    assert bt["dataset"]["holdout_rows_accessed"] == 0
    assert bt["training_metrics"]["trade_count"] >= 0
    assert "1_5x_net_usd" in bt["cost_stress"] and "2_0x_net_usd" in bt["cost_stress"]

    # R36: Accurate cumulative trial accounting in isolated namespace (production untouched!)
    assert report["trial_accounting"]["delta"] == 1
    assert TrialRegistryStore(prod_storage).summarize_counts()["statistical_n_trials"] == 0

    # R32: Governed memory admission in isolated namespace (production memory untouched!)
    assert report["memory_admission"]["decision"] == "ADMITTED"
    assert report["memory_admission"]["is_holdout_result"] is False
    assert len(ResearchMemoryStore(iso_storage).read_all()) == 1
    assert len(ResearchMemoryStore(prod_storage).read_all()) == 0

    # Verify persisted report JSON & Markdown exist and contain zero secrets
    rep_json = iso_storage.resolve_safe_path(Path(f"experiments/research_sessions/{report['session_id']}/report.json"))
    rep_md = iso_storage.resolve_safe_path(Path(f"experiments/research_sessions/{report['session_id']}/report.md"))
    assert rep_json.is_file() and rep_md.is_file()
    raw_rep = rep_json.read_text(encoding="utf-8")
    assert ("nvapi" + "-") not in raw_rep.lower()


def test_invalid_structured_json_surfaces_normalization_classification_and_schema_violation(
    tmp_path: Path,
) -> None:
    """Regression for live Cycle 1 (req-f4dec3d274e2): HTTP 200 + prose/malformed JSON + valid usage
    reconciles authoritative provider tokens cleanly (Operation Synapse II Part 2), preserves legacy
    unresolved behavior when separated accounting is disabled, classifies as schema_violation, and
    closes grant fail-closed with 0 retries."""
    storage = ResearchStorage(tmp_path / "separated")
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)

    prose_around_json = 'Here is the JSON analysis:\n{"agent_identity":"market_analyst"}\nHope that helps.'
    sse_parts = [
        f'data: {json.dumps({"model": NEMOTRON, "choices": [{"index": 0, "delta": {"content": prose_around_json}}]})}\n\n'.encode(),
        f'data: {json.dumps({"model": NEMOTRON, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})}\n\n'.encode(),
        f'data: {json.dumps({"model": NEMOTRON, "choices": [], "usage": {"prompt_tokens": 528, "completion_tokens": 378, "total_tokens": 906}})}\n\n'.encode(),
        b"data: [DONE]\n\n",
    ]

    rep = run_hybrid_five_agent_session(
        storage=storage,
        model=NEMOTRON,
        authorization_id="test-reg-f4dec3d274e2",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        separate_validation_from_transport_accounting=True,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(sse_parts))
            )
        ),
    )
    assert rep["verdict"] == "FAILED"
    assert rep["failure_classification"] == "schema_violation"
    assert rep["halted_error"]["http_status"] == 200
    assert "UNSUPPORTED_RESPONSE_FORMAT" in rep["halted_error"]["message"]
    assert rep["token_totals"]["retry_attempts"] == 0
    assert rep["token_totals"]["total_tokens"] == 906
    assert rep["budget_reconciliation"]["confirmed_tokens_after"] == 906
    assert rep["budget_reconciliation"]["unresolved_audit"]["total_unresolved_requests_now"] == 0
    assert rep["grant_closure"]["active_grants_after"] == 0

    # Legacy mode (separate_validation_from_transport_accounting=False) retains conservative unresolved accounting
    storage_leg = ResearchStorage(tmp_path / "legacy")
    storage_leg.ensure_structure()
    _write_synthetic_xauusd_parquets(storage_leg)
    rep_leg = run_hybrid_five_agent_session(
        storage=storage_leg,
        model=NEMOTRON,
        authorization_id="test-reg-f4dec3d274e2-legacy",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        separate_validation_from_transport_accounting=False,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(sse_parts))
            )
        ),
    )
    assert rep_leg["verdict"] == "FAILED"
    assert rep_leg["failure_classification"] == "schema_violation"
    assert rep_leg["budget_reconciliation"]["unresolved_audit"]["total_unresolved_requests_now"] == 1
    assert rep_leg["grant_closure"]["active_grants_after"] == 0

