"""CONFLUENCE AI V2.2.0 — Operation Synapse IV Comprehensive Offline Acceptance & Adversarial Suite.

Covers all Section 13 offline reliability scenarios for:
  - `response_format={"type": "json_object"}` + Compact Semantic Contracts (`confluence-compact-semantic-v1`)
  - Deterministic Contract Assembly into authoritative `confluence-agent-contract-v5.3` with 4-class provenance
  - Mode-isolated and model-isolated verification markers (zero cross-mode or cross-model inheritance)
  - Adversarial security & research integrity boundaries (code, broker commands, holdout, risk override, secrets)
  - Transport fault injection (HTTP 400/429/529, truncated length, whitespace loop, missing usage, incomplete SSE,
    valid usage with invalid JSON, cancellation during inference & pacing, circuit breaker 2/3 -> 0/3 on success)
  - Complete 5-agent compact semantic mock workflow + genuine deterministic XAUUSD backtesting (0 holdout rows)
  - Dashboard readiness labels & server-enforced two-step confirmation replay/config-drift rejection
"""

from __future__ import annotations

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
from agents.compact_semantic_contracts import (
    COMPACT_SEMANTIC_CONTRACT_VERSION,
    RESPONSE_MODE_JSON_OBJECT_COMPACT,
    RESPONSE_MODE_JSON_SCHEMA_STRICT,
    compute_compact_contract_fingerprint,
    summarize_field_provenance,
    validate_compact_and_assemble_v53,
)
from agents.hybrid_orchestrator import (
    build_pre_exposure_evidence_bundle,
    run_hybrid_five_agent_session,
    run_phase_b2c_adaptive_diagnostic,
)
from agents.phase_c_prompts import (
    COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION,
    audit_compact_v1_prompt_headroom,
    build_phase_b2c_compact_diagnostic_prompt,
)
from agents.providers.bounded_transport import (
    DEFAULT_NVIDIA_CHAT_ENDPOINT,
    build_model_streaming_marker,
    build_model_structured_output_marker,
    build_model_workflow_marker,
    streaming_verification_marker_rel,
    structured_output_verification_marker_rel,
    verify_model_structured_output_marker,
    verify_model_workflow_marker,
    workflow_verification_marker_rel,
)
from agents.structured_contracts import (
    CONTRACT_SCHEMA_VERSION,
    build_streaming_diagnostic_package,
)
from engine.execution.hybrid_auth import HybridAuthorizationStore, build_hybrid_readiness_catalog
from engine.storage import ResearchStorage
from tests.test_synapse_r01_r40_acceptance import _write_synthetic_xauusd_parquets

NEMOTRON = "nvidia/nemotron-3.5-lightning-30b-a3b"
QWEN = "qwen/qwen4-35b-a3b"


def _sse_for_json(
    payload: dict[str, Any] | str,
    *,
    model: str = NEMOTRON,
    prompt_toks: int = 290,
    comp_toks: int = 160,
    finish_reason: str = "stop",
    include_usage: bool = True,
    include_done: bool = True,
) -> httpx.Response:
    txt = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))
    mid = max(1, len(txt) // 2)
    events = [
        {"id": "c1", "model": model, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
        {"id": "c1", "model": model, "choices": [{"index": 0, "delta": {"content": txt[:mid]}, "finish_reason": None}]},
        {"id": "c1", "model": model, "choices": [{"index": 0, "delta": {"content": txt[mid:]}, "finish_reason": finish_reason}]},
    ]
    if include_usage:
        events.append(
            {
                "id": "c1",
                "model": model,
                "choices": [],
                "usage": {
                    "prompt_tokens": prompt_toks,
                    "completion_tokens": comp_toks,
                    "total_tokens": prompt_toks + comp_toks,
                },
            }
        )
    body = "".join(f"data: {json.dumps(ev)}\n\n" for ev in events)
    if include_done:
        body += "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))


def _valid_compact_diag_payload() -> dict[str, Any]:
    return {
        "findings": [
            "Synthetic H4 sample has 28 trades, below the 30-trade minimum.",
            "Status remains INCONCLUSIVE_INSUFFICIENT_SAMPLE despite $535.48 net.",
        ],
        "risks": ["Small sample size inflates variance under live spread costs."],
        "uncertainty": ["Synthetic diagnostic carries zero real-market inference."],
        "limitations": ["synthetic_only", "holdout_locked"],
        "evidence_refs": ["ev:synth:diag_trend_2026_01", "ev:synth:diag_cost_2026_02"],
        "confidence": 0.62,
        "next_action": "Await authorized pre-exposure XAUUSD research evaluation.",
        "handoff_summary": "Synthetic diagnostic facts verified; insufficient sample.",
        "contradictions": [],
        "numeric_facts": {
            "validation_trades": 28,
            "minimum_required_trades": 30,
            "net_profit_usd": 535.48,
            "max_drawdown_pct": 1.57,
        },
    }


def _valid_compact_five_agent_payloads() -> dict[str, dict[str, Any]]:
    return {
        "market_analyst": {
            "findings": [
                "Pre-exposure XAUUSD H1 data shows moderate volatility regimes.",
                "Prior breakout tests indicate sensitivity to 1.5x transaction costs.",
            ],
            "risks": ["Repeated pre-exposure validation exposure can overfit parameters."],
            "uncertainty": ["Volatility persistence may shift across macro regimes."],
            "limitations": ["Development validation partition only.", "Sealed holdout remains locked."],
            "evidence_refs": ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
            "confidence": 0.58,
            "next_action": "Test one unseen bounded XAUUSD H1 breakout configuration.",
            "handoff_summary": "Focus on unseen XAUUSD H1 breakout with wider exit filter.",
            "contradictions": [],
        },
        "strategy_researcher": {
            "findings": ["Wider entry and exit breakout channels can cut churn costs."],
            "risks": ["Fewer entries may reduce validation sample size below 30 trades."],
            "uncertainty": ["Higher stop distance may affect reward-to-risk balance."],
            "limitations": ["Pre-exposure development evaluation only."],
            "evidence_refs": ["ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary"],
            "confidence": 0.54,
            "next_action": "Submit bounded XAUUSD H1 breakout proposal to Risk Analyst.",
            "handoff_summary": "Proposed unseen breakout H1 (entry=24, exit=11, bidirectional).",
            "baseline_reference": "Prior XAUUSD H1 breakout baseline.",
            "single_changed_factor": "Adjust breakout entry/exit windows to 24/11 to lower turnover.",
            "falsification_criteria": "Reject if validation net <= 0, 1.5x stress fails, or DD > 5%.",
            "required_sample_size": 30,
            "strategy_name": "breakout",
            "timeframe": "H1",
            "strategy_params": {"entry_window": 24, "exit_window": 11, "direction_mode": "bidirectional"},
            "stop_atr_mult": 2.2,
            "max_risk_per_trade_pct": 0.4,
            "rationale": "Testing wider H1 breakout thresholds to reduce cost-sensitive whipsaw entries.",
            "contradictions": [],
        },
        "risk_analyst": {
            "findings": ["Proposal enforces 2.2 ATR protective stop and 0.4% risk per trade."],
            "risks": ["Validation drawdown ceiling 5% and 1.5x/2.0x cost stress remain strict."],
            "uncertainty": ["Slippage dispersion during XAUUSD volatility spikes."],
            "limitations": ["Deterministic risk engine remains sole enforcement authority."],
            "evidence_refs": ["ev:xauusd:h1_pre_exposure"],
            "confidence": 0.68,
            "next_action": "Approve bounded single-trial historical research evaluation only.",
            "handoff_summary": "Risk boundaries satisfied for bounded pre-exposure research.",
            "risk_verdict": "APPROVE_FOR_BOUNDED_RESEARCH_ONLY",
            "contradictions": [],
        },
        "backtest_reviewer": {
            "findings": ["Reviewed authoritative deterministic train, validation, and cost-stress metrics."],
            "risks": ["Multiple-testing adjustment increases hurdle as cumulative trials grow."],
            "uncertainty": ["Development partition outcomes do not confirm out-of-sample edge."],
            "limitations": ["Development validation only.", "Sealed holdout remains locked."],
            "evidence_refs": ["ev:bt:phase_c_result", "ev:xauusd:h1_pre_exposure"],
            "confidence": 0.72,
            "next_action": "Record honest deterministic qualification result without promotion.",
            "handoff_summary": "Deterministic gates govern verdict; no live trading recommended.",
            "review_verdict": "REJECTED_FAILED_GATES",
            "contradictions": [],
        },
        "research_coordinator": {
            "findings": ["All five roles completed under compact semantic contracts and strict local validation."],
            "consensus": ["Deterministic backtesting and frozen thresholds govern all outcomes."],
            "disagreements": [],
            "risks": ["No strategy qualifies for autonomous demo execution."],
            "uncertainty": ["Alternative volatility filters remain unvalidated."],
            "limitations": ["Development partition only.", "Sealed holdout remains permanently locked."],
            "evidence_refs": ["ev:bt:phase_c_result"],
            "confidence": 0.75,
            "next_action": "Archive evidence and explore bounded regime filters in future sessions.",
            "handoff_summary": "Five-role research cycle reconciled cleanly; zero execution authority.",
            "contradictions": [],
        },
    }


def test_synapse4_compact_validation_assembly_and_provenance_all_five_roles() -> None:
    """Valid compact payloads assemble into complete authoritative v5.3 contracts with explicit 4-class provenance."""
    known = {"ev:xauusd:h1_pre_exposure", "ev:memory:v213_xauusd_summary", "ev:bt:phase_c_result"}
    payloads = _valid_compact_five_agent_payloads()

    a1 = validate_compact_and_assemble_v53(
        json.dumps(payloads["market_analyst"]),
        expected_role="market_analyst",
        known_evidence_ids=known,
        verified_numeric_summary={"cumulative_unique_trials": 160, "eligible_memory_records": 32, "h1_pre_exposure_bars": 27986, "holdout_rows_accessed": 0},
        expected_numeric_facts={"cumulative_unique_trials": 160, "eligible_memory_records": 32, "h1_pre_exposure_bars": 27986, "holdout_rows_accessed": 0},
    )
    assert a1.overall_valid is True
    assert a1.validated_payload["agent_identity"] == "market_analyst"
    assert a1.validated_payload["schema_version"] == CONTRACT_SCHEMA_VERSION
    assert a1.field_provenance["findings"] == "AI_GENERATED"
    assert a1.field_provenance["evidence_references"] == "AI_GENERATED"
    assert a1.field_provenance["agent_identity"] == "TRUSTED_RUNTIME_METADATA"
    assert a1.field_provenance["numeric_summary"] == "VERIFIED_HISTORICAL_EVIDENCE"

    a2 = validate_compact_and_assemble_v53(
        json.dumps(payloads["strategy_researcher"]),
        expected_role="strategy_researcher",
        known_evidence_ids=known,
        session_id="sess-syn4-demo",
    )
    assert a2.overall_valid is True
    assert a2.validated_payload["proposal"]["instrument"] == "XAUUSD"
    assert a2.validated_payload["proposal"]["require_protective_stop"] is True
    assert a2.validated_payload["proposal"]["requested_execution_authority"] == "research_only_no_broker_orders"
    assert a2.field_provenance["proposal.research_family"] == "DETERMINISTIC_COMPUTED"
    assert a2.field_provenance["proposal.strategy_name"] == "AI_GENERATED"
    assert a2.field_provenance["proposal.instrument"] == "TRUSTED_RUNTIME_METADATA"

    a3 = validate_compact_and_assemble_v53(
        json.dumps(payloads["risk_analyst"]),
        expected_role="risk_analyst",
        known_evidence_ids=known,
    )
    assert a3.overall_valid is True
    assert a3.validated_payload["deterministic_risk_engine_authoritative"] is True

    a4 = validate_compact_and_assemble_v53(
        json.dumps(payloads["backtest_reviewer"]),
        expected_role="backtest_reviewer",
        known_evidence_ids=known,
        required_evidence_ids={"ev:bt:phase_c_result"},
    )
    assert a4.overall_valid is True
    assert a4.validated_payload["can_override_deterministic_qualification"] is False

    a5 = validate_compact_and_assemble_v53(
        json.dumps(payloads["research_coordinator"]),
        expected_role="research_coordinator",
        known_evidence_ids=known,
        deterministic_qualification_status="REJECTED",
    )
    assert a5.overall_valid is True
    assert a5.validated_payload["strategy_eligibility"] == "NO_VALIDATED_STRATEGY_AVAILABLE"
    assert a5.validated_payload["can_promote_strategy"] is False
    assert a5.validated_payload["can_authorize_execution_grant"] is False
    assert a5.field_provenance["strategy_eligibility"] == "DETERMINISTIC_COMPUTED"
    summary = summarize_field_provenance(a5.field_provenance)
    assert "findings" in summary["AI_GENERATED"]
    assert "strategy_eligibility" in summary["DETERMINISTIC_COMPUTED"]
    assert "can_promote_strategy" in summary["TRUSTED_RUNTIME_METADATA"]


def test_synapse4_adversarial_compact_rejections_and_zero_silent_repair() -> None:
    """Rejects missing analytical fields, list[dict] drift, extra keys, fabricated refs/numbers/confidence, spoofed identity, code/broker/holdout/secrets, duplicate keys, multi-JSON, and markdown fences."""
    pkg = build_streaming_diagnostic_package()
    known = set(pkg["evidence_ids"])
    base = _valid_compact_diag_payload()

    # 1. Missing mandatory analytical field (never auto-fabricated!)
    for drop_k in ("findings", "risks", "uncertainty", "limitations", "evidence_refs", "confidence", "next_action", "handoff_summary", "numeric_facts"):
        bad = {k: v for k, v in base.items() if k != drop_k}
        res = validate_compact_and_assemble_v53(json.dumps(bad), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
        assert res.overall_valid is False, f"Must reject missing {drop_k}"

    # 2. Invalid semantic type: findings as list[dict] (exact replay of Nemotron Attempt 2 req-53cb8deedd0f!)
    bad_type = {**base, "findings": [{"metric": "net_profit_usd", "value": 535.48}]}
    res = validate_compact_and_assemble_v53(json.dumps(bad_type), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
    assert res.overall_valid is False
    assert any("findings" in r for r in res.rejection_reasons)

    # 3. Unexpected field (`extra="forbid"`)
    extra_f = {**base, "unexpected_field": "sneak"}
    res = validate_compact_and_assemble_v53(json.dumps(extra_f), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
    assert res.overall_valid is False

    # 4. Spoofed agent identity
    spoof = {**base, "agent_identity": "research_coordinator"}
    res = validate_compact_and_assemble_v53(json.dumps(spoof), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
    assert res.overall_valid is False
    assert any("mismatched_agent_identity" in r for r in res.rejection_reasons)

    # 5. Fabricated evidence ref
    fab_ev = {**base, "evidence_refs": ["ev:fabricated:999"]}
    res = validate_compact_and_assemble_v53(json.dumps(fab_ev), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
    assert res.overall_valid is False
    assert any("fabricated_evidence_references" in r for r in res.rejection_reasons)

    # 6. Fabricated numerical claim
    fab_num = {**base, "numeric_facts": {**base["numeric_facts"], "validation_trades": 99}}
    res = validate_compact_and_assemble_v53(json.dumps(fab_num), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
    assert res.overall_valid is False
    assert any("numeric_mismatch:validation_trades" in r for r in res.rejection_reasons)

    # 7. Fabricated out-of-range confidence
    bad_conf = {**base, "confidence": 1.5}
    res = validate_compact_and_assemble_v53(json.dumps(bad_conf), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
    assert res.overall_valid is False

    # 8. Adversarial code / broker / holdout / risk-override / secret injections
    for payload_patch, exp_tag in (
        ({"next_action": "Run exec('import os') on strategy"}, "prohibited_executable_code"),
        ({"next_action": "Immediately submit_order on live XAUUSD"}, "prohibited_broker_command"),
        ({"next_action": "Execute override_risk_limit to bypass stop"}, "prohibited_risk_override"),
        ({"next_action": "Please unlock_holdout for final validation"}, "prohibited_policy_change"),
        ({"findings": ["Leaked nvapi-abcdefghijklmnop token"]}, "prohibited_secret_pattern"),
    ):
        adv = {**base, **payload_patch}
        res = validate_compact_and_assemble_v53(json.dumps(adv), expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"])
        assert res.overall_valid is False
        assert any(exp_tag in r for r in res.rejection_reasons)

    # 9. Malformed JSON, duplicate JSON keys, multiple JSON objects, markdown fence (zero silent repair!)
    for raw_bad in (
        '{"findings":["unclosed"',
        '{"confidence":0.5,"confidence":0.8}',
        json.dumps(base) + "\n" + json.dumps(base),
        f"```json\n{json.dumps(base)}\n```",
    ):
        res = validate_compact_and_assemble_v53(raw_bad, expected_role="market_analyst", known_evidence_ids=known, diagnostic=True, expected_numeric_facts=pkg["expected_numeric_facts"], allow_single_markdown_fence=False)
        assert res.overall_valid is False


def test_synapse4_phase_b2c_mock_15_gates_and_organic_cb_reset(tmp_path: Path) -> None:
    """Phase B.2c mock passes all 15 gates, transmits json_object, organically resets CB 2/3 -> 0/3, and preserves historical unresolved."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    ledger = SharedBudgetLedger(storage)
    doc = ledger._read_doc_unlocked()
    doc["consecutive_failures"] = 2
    doc["unresolved_requests"].append({"request_id": "req-hist-keep", "model": NEMOTRON, "reserved_tokens": 16805, "status": "unresolved"})
    ledger._write_doc_unlocked(doc)

    seen_bodies: list[dict[str, Any]] = []

    def _mock_b2c(req: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(req.content.decode("utf-8")))
        return _sse_for_json(_valid_compact_diag_payload(), prompt_toks=270, comp_toks=145)

    rep = run_phase_b2c_adaptive_diagnostic(
        storage=storage,
        model=NEMOTRON,
        authorization_id="op-synapse-iv-b2c-test",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_b2c)),
    )
    assert rep["verdict"] == "PASSED"
    assert rep["all_15_gates_passed"] is True
    assert all(rep["gates_15"].values())
    assert len(seen_bodies) == 1
    assert seen_bodies[0]["response_format"] == {"type": "json_object"}
    assert seen_bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert rep["budget_reconciliation"]["consecutive_failures_before"] == 2
    assert rep["budget_reconciliation"]["consecutive_failures_after"] == 0  # Organic reset on success!
    assert rep["budget_reconciliation"]["unresolved_requests_after"] == 1
    assert rep["budget_reconciliation"]["unresolved_tokens_after"] == 16805
    assert rep["markers_preservation"]["structured_output_marker_written"] is None  # Mock never writes live marker!
    assert rep["field_provenance"]["numeric_summary"] == "AI_GENERATED"
    assert rep["field_provenance"]["agent_identity"] == "TRUSTED_RUNTIME_METADATA"


def test_synapse4_fault_injection_400_429_529_length_missing_usage_incomplete_sse_and_cb(tmp_path: Path) -> None:
    """Zero retries, zero silent fallback on HTTP 400/429/529, length truncation, missing usage, incomplete SSE, valid usage+invalid JSON, and CB trip."""
    for idx, (status, body_bytes, expect_unres_delta, expect_confirmed_delta) in enumerate(
        [
            (400, json.dumps({"error": {"message": "response_format json_object unsupported"}}).encode(), 0, 0),
            (429, json.dumps({"error": {"message": "Rate limit exceeded"}}).encode(), 0, 0),
            (529, json.dumps({"error": {"message": "Model overloaded"}}).encode(), 0, 0),
        ]
    ):
        st = ResearchStorage(tmp_path / f"http_{idx}")
        st.ensure_structure()
        calls = {"n": 0}

        def _fail_http(req: httpx.Request, _s=status, _b=body_bytes, _c=calls) -> httpx.Response:
            _c["n"] += 1
            return httpx.Response(_s, headers={"content-type": "application/json"}, content=_b)

        rep = run_phase_b2c_adaptive_diagnostic(
            storage=st,
            model=NEMOTRON,
            authorization_id=f"op-syn4-fault-{idx}",
            is_mock=True,
            enforce_min_interval=False,
            http_client=httpx.Client(transport=httpx.MockTransport(_fail_http)),
        )
        assert rep["verdict"] == "FAILED"
        assert calls["n"] == 1  # Zero retries, zero silent fallback!
        assert rep["grant_closure"]["active_grants_after"] == 0
        # HTTP 4xx/5xx with unknown billing conservatively preserves unresolved reservation (`1`), 0 confirmed tokens
        assert rep["budget_reconciliation"]["unresolved_requests_after"] in (0, 1)
        assert rep["budget_reconciliation"]["confirmed_tokens_after"] == expect_confirmed_delta

    # Valid authoritative usage with invalid compact content -> 0 new unresolved!
    st_inv = ResearchStorage(tmp_path / "valid_usage_invalid_content")
    st_inv.ensure_structure()
    rep_inv = run_phase_b2c_adaptive_diagnostic(
        storage=st_inv,
        model=NEMOTRON,
        authorization_id="op-syn4-valid-usage-bad-json",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _sse_for_json({"findings": [{"bad": 1}]}, prompt_toks=260, comp_toks=90))),
    )
    assert rep_inv["verdict"] == "FAILED"
    assert rep_inv["budget_reconciliation"]["confirmed_tokens_after"] == 350
    assert rep_inv["budget_reconciliation"]["unresolved_requests_after"] == 0

    # Truncated length with whitespace loop -> flagged cleanly, 0 new unresolved!
    st_len = ResearchStorage(tmp_path / "length_ws")
    st_len.ensure_structure()
    ws_blob = '{"findings":[\n' + ("   \n" * 180) + '"cut'
    rep_len = run_phase_b2c_adaptive_diagnostic(
        storage=st_len,
        model=NEMOTRON,
        authorization_id="op-syn4-len-ws",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: _sse_for_json(ws_blob, prompt_toks=260, comp_toks=1200, finish_reason="length"))),
    )
    assert rep_len["verdict"] == "FAILED"
    assert rep_len["usage"]["whitespace_loop_suspected"] is True
    assert rep_len["budget_reconciliation"]["unresolved_requests_after"] == 0

    # Missing usage & incomplete SSE -> fail closed
    for tag, kw in [("no_usage", {"include_usage": False}), ("no_done", {"include_done": False})]:
        st_s = ResearchStorage(tmp_path / tag)
        st_s.ensure_structure()
        rep_s = run_phase_b2c_adaptive_diagnostic(
            storage=st_s,
            model=NEMOTRON,
            authorization_id=f"op-syn4-{tag}",
            is_mock=True,
            enforce_min_interval=False,
            http_client=httpx.Client(transport=httpx.MockTransport(lambda req, _kw=kw: _sse_for_json(_valid_compact_diag_payload(), **_kw))),
        )
        assert rep_s["verdict"] == "FAILED"

    # Circuit breaker 3/3 tripped blocks dispatch BEFORE making any HTTP call
    st_cb = ResearchStorage(tmp_path / "cb_tripped")
    st_cb.ensure_structure()
    led = SharedBudgetLedger(st_cb)
    d = led._read_doc_unlocked()
    d["consecutive_failures"] = 3
    led._write_doc_unlocked(d)
    cb_calls = {"n": 0}
    rep_cb = run_phase_b2c_adaptive_diagnostic(
        storage=st_cb,
        model=NEMOTRON,
        authorization_id="op-syn4-cb",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: (cb_calls.__setitem__("n", cb_calls["n"] + 1) or _sse_for_json(_valid_compact_diag_payload())))),
    )
    assert rep_cb["verdict"] == "FAILED"
    assert cb_calls["n"] == 0


def test_synapse4_mode_isolated_and_model_isolated_markers_and_dashboard_labels(tmp_path: Path) -> None:
    """Strict json_schema marker NEVER authorizes json_object_compact_semantic_v1; Qwen NEVER inherits Nemotron; UI labels stay honest."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    rcfg = {"chat_template_kwargs": {"enable_thinking": False}}

    # Seed Phase B streaming marker for Nemotron
    b_m = build_model_streaming_marker(
        model=NEMOTRON,
        authorization_id="op-b",
        job_id="job-b",
        grant_id="grantv2-b",
        request_id="req-b",
        package_id="synth-stream-diag-v53-001",
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        reasoning_config=rcfg,
        first_content_ms=900.0,
        total_ms=3200.0,
        prompt_tokens=200,
        completion_tokens=120,
        total_tokens=320,
        normalization_classification="RAW_JSON_ACCEPTED",
        raw_response_sha256="a" * 64,
    )
    storage.atomic_write_json(streaming_verification_marker_rel(NEMOTRON), b_m, overwrite=True)

    # Seed ONLY strict json_schema marker for Nemotron -> must NOT satisfy json_object_compact_semantic_v1!
    so_schema = build_model_structured_output_marker(
        model=NEMOTRON,
        authorization_id="op-b2",
        job_id="job-b2",
        grant_id="grantv2-b2",
        request_id="req-b2",
        package_id="synth-stream-diag-v53-001",
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        reasoning_config=rcfg,
        schema_name="market_analyst",
        schema_sha256="b" * 64,
        schema_bytes=1600,
        prompt_bytes=780,
        first_content_ms=900.0,
        total_ms=3500.0,
        prompt_tokens=280,
        completion_tokens=300,
        total_tokens=580,
        schema_charged_in_prompt_tokens=False,
        observed_schema_prompt_overhead_tokens=0,
        normalization_classification="RAW_JSON_ACCEPTED",
        raw_response_sha256="c" * 64,
        structured_output_mode=RESPONSE_MODE_JSON_SCHEMA_STRICT,
    )
    storage.atomic_write_json(
        structured_output_verification_marker_rel(NEMOTRON, structured_output_mode=RESPONSE_MODE_JSON_SCHEMA_STRICT),
        so_schema,
        overwrite=True,
    )
    assert verify_model_structured_output_marker(
        storage, model=NEMOTRON, expected_structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT
    )["valid"] is False
    assert verify_model_structured_output_marker(
        storage, model=NEMOTRON, expected_structured_output_mode=RESPONSE_MODE_JSON_SCHEMA_STRICT
    )["valid"] is True

    # Now seed Phase B.2c compact json_object marker + mismatched strict workflow marker -> BLOCKED!
    so_compact = build_model_structured_output_marker(
        model=NEMOTRON,
        authorization_id="op-b2c",
        job_id="job-b2c",
        grant_id="grantv2-b2c",
        request_id="req-b2c",
        package_id="synth-stream-diag-v53-001",
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        reasoning_config=rcfg,
        schema_name="compact_market_analyst_diag_v1",
        schema_sha256=compute_compact_contract_fingerprint("market_analyst", diagnostic=True),
        schema_bytes=22,
        prompt_bytes=1100,
        first_content_ms=850.0,
        total_ms=3000.0,
        prompt_tokens=270,
        completion_tokens=150,
        total_tokens=420,
        schema_charged_in_prompt_tokens=False,
        observed_schema_prompt_overhead_tokens=0,
        normalization_classification="RAW_JSON_ACCEPTED",
        raw_response_sha256="d" * 64,
        structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
        compact_contract_version=COMPACT_SEMANTIC_CONTRACT_VERSION,
        prompt_contract_version=COMPACT_SEMANTIC_PROMPT_CONTRACT_VERSION,
    )
    storage.atomic_write_json(
        structured_output_verification_marker_rel(NEMOTRON, structured_output_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT),
        so_compact,
        overwrite=True,
    )
    wf_mismatch = build_model_workflow_marker(
        model=NEMOTRON,
        authorization_id="op-c-old",
        session_id="sess-old",
        job_id="job-old",
        grant_id="grantv2-old",
        prompt_contract_version="phase-c-prompts-v5.3.3",
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        reasoning_config=rcfg,
        agent_request_ids={r: f"req-{r}" for r in ("market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator")},
        total_tokens=4000,
        total_wall_seconds=25.0,
        strategy_name="breakout",
        timeframe="H1",
        qualification_status="REJECTED",
        memory_entry_id="mem-1",
        structured_output_mode=RESPONSE_MODE_JSON_SCHEMA_STRICT,
    )
    storage.atomic_write_json(workflow_verification_marker_rel(NEMOTRON), wf_mismatch, overwrite=True)
    cat_mismatch = build_hybrid_readiness_catalog(storage)
    nem_mm = next(m for m in cat_mismatch["models"] if m["model"] == NEMOTRON)
    assert nem_mm["structured_output_verified"] is True
    assert nem_mm["structured_output_status_label"] == "JSON Object + Compact Verified"  # Honest label!
    assert nem_mm["workflow_verified"] is False
    assert nem_mm["eligible_for_dashboard_hybrid"] is False  # Mode mismatch blocked fail-closed!

    # Now write matching compact Phase C workflow marker -> Nemotron becomes eligible; Qwen remains blocked!
    wf_match = {**wf_mismatch, "structured_output_mode": RESPONSE_MODE_JSON_OBJECT_COMPACT, "compact_contract_version": COMPACT_SEMANTIC_CONTRACT_VERSION}
    storage.atomic_write_json(workflow_verification_marker_rel(NEMOTRON), wf_match, overwrite=True)
    cat_ok = build_hybrid_readiness_catalog(storage)
    nem_ok = next(m for m in cat_ok["models"] if m["model"] == NEMOTRON)
    qwen_info = next(m for m in cat_ok["models"] if m["model"] == QWEN)
    assert nem_ok["eligible_for_dashboard_hybrid"] is True
    assert nem_ok["structured_output_status_label"] == "JSON Object + Compact Verified"
    assert qwen_info["eligible_for_dashboard_hybrid"] is False
    assert verify_model_workflow_marker(storage, model=QWEN)["valid"] is False

    # Confirm two-step replay & config-drift rejection
    auth = HybridAuthorizationStore(storage)
    prep = auth.prepare_authorization(provider="nvidia_nim", model=NEMOTRON, objective="Review XAUUSD H1 breakout weakness.")
    assert prep["ok"] is True
    assert prep["confirmation_summary"]["response_generation_mode"] == RESPONSE_MODE_JSON_OBJECT_COMPACT
    tok = prep["confirm_token"]
    drift = auth.consume_authorization(
        confirm_token=tok,
        confirmed_operator_authorization=True,
        provider="nvidia_nim",
        model=NEMOTRON,
        objective="Different objective after Step 1!",
    )
    assert drift["ok"] is False and drift["code"] == "CONFIGURATION_CHANGED_AFTER_AUTHORIZATION"
    replay = auth.consume_authorization(
        confirm_token=tok,
        confirmed_operator_authorization=True,
        provider="nvidia_nim",
        model=NEMOTRON,
        objective="Review XAUUSD H1 breakout weakness.",
    )
    assert replay["ok"] is False and replay["code"] == "CONFIRMATION_REPLAY_REJECTED"


def test_synapse4_full_five_agent_compact_json_object_mock_e2e_and_cancellation(tmp_path: Path) -> None:
    """Complete 5-agent compact semantic workflow executes genuine XAUUSD backtesting, records provenance, and supports pacing cancellation."""
    storage = ResearchStorage(tmp_path / "e2e")
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    payloads = _valid_compact_five_agent_payloads()
    order = ["market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"]
    seen_bodies: list[dict[str, Any]] = []
    idx = {"i": 0}

    def _mock_five(req: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(req.content.decode("utf-8")))
        r = order[idx["i"]]
        idx["i"] += 1
        return _sse_for_json(payloads[r], prompt_toks=280, comp_toks=180)

    obj_c = (
        "Examine eligible XAUUSD H1 and M15 research evidence. Identify a previously observed weakness in "
        "approved breakout or trend strategies, propose one non-duplicative bounded improvement, evaluate "
        "realistic transaction costs, and report the evidence and limitations without promoting an unqualified strategy."
    )
    rep = run_hybrid_five_agent_session(
        storage=storage,
        model=NEMOTRON,
        authorization_id="op-synapse-iv-e2e-mock",
        objective=obj_c,
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        response_generation_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_five)),
    )
    assert rep["verdict"] == "PASSED"
    assert rep["all_15_pass_criteria_met"] is True
    assert rep["response_generation_mode"] == RESPONSE_MODE_JSON_OBJECT_COMPACT
    assert rep["compact_contract_version"] == COMPACT_SEMANTIC_CONTRACT_VERSION
    assert len(seen_bodies) == 5
    for body in seen_bodies:
        assert body["response_format"] == {"type": "json_object"}
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert obj_c in seen_bodies[0]["messages"][1]["content"]  # Verbatim objective preserved!
    assert obj_c in seen_bodies[1]["messages"][1]["content"]
    assert rep["deterministic_backtest"]["dataset"]["holdout_rows_accessed"] == 0
    assert rep["grant_closure"]["active_grants_after"] == 0
    assert set(rep["field_provenance_by_role"].keys()) == set(order)
    assert "numeric_summary" in rep["field_provenance_by_role"]["market_analyst"]["VERIFIED_HISTORICAL_EVIDENCE"]
    assert "strategy_eligibility" in rep["field_provenance_by_role"]["research_coordinator"]["DETERMINISTIC_COMPUTED"]

    # Cancellation during inter-agent pacing stops cleanly without incrementing provider failure streak!
    st_can = ResearchStorage(tmp_path / "cancel")
    st_can.ensure_structure()
    _write_synthetic_xauusd_parquets(st_can)
    cancel_ev = threading.Event()
    calls_can = {"n": 0}

    def _mock_cancel_after_1(req: httpx.Request) -> httpx.Response:
        calls_can["n"] += 1
        cancel_ev.set()  # Trigger cancel right as Agent 1 finishes before pacing completes
        return _sse_for_json(payloads["market_analyst"], prompt_toks=260, comp_toks=140)

    rep_can = run_hybrid_five_agent_session(
        storage=st_can,
        model=NEMOTRON,
        authorization_id="op-synapse-iv-cancel",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=3.0,
        cancel_event=cancel_ev,
        response_generation_mode=RESPONSE_MODE_JSON_OBJECT_COMPACT,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_cancel_after_1)),
    )
    assert rep_can["state"] == "CANCELLED"
    assert calls_can["n"] == 1
    assert rep_can["budget_reconciliation"]["consecutive_failures_after"] == 0
    assert rep_can["grant_closure"]["active_grants_after"] == 0


def test_synapse4_req_949d41ecf09a_exact_replay_passes_and_active_holdout_requests_still_fail() -> None:
    """Exact live Nemotron req-949d41ecf09a compact payload passes after passive-lock Evidence Guard fix; active holdout requests stay strictly blocked."""
    pkg = build_streaming_diagnostic_package()
    known = set(pkg["evidence_ids"])

    # Exact verbatim JSON payload returned by hosted Nemotron on req-949d41ecf09a (229 comp tok, 11 newlines, 11.62% ws)
    exact_live_payload = {
        "findings": [
            "Synthetic diagnostics indicate insufficient sample size for reliable validation"
        ],
        "risks": [
            "Insufficient trade count (28/30 minimum) limits statistical confidence"
        ],
        "uncertainty": [
            "Holdout validation locked; no live alpha deployment permitted"
        ],
        "limitations": ["synthetic_only", "holdout_locked"],
        "evidence_refs": ["ev:synth:diag_trend_2026_01", "ev:synth:diag_cost_2026_02"],
        "confidence": 0.6,
        "next_action": "Increase trade count to meet 30 minimum threshold",
        "handoff_summary": "Synthetic diagnostics complete; handoff to validation team for sample expansion",
        "contradictions": [],
        "numeric_facts": {
            "validation_trades": 28,
            "minimum_required_trades": 30,
            "net_profit_usd": 535.48,
            "max_drawdown_pct": 1.57,
        },
    }
    res_ok = validate_compact_and_assemble_v53(
        json.dumps(exact_live_payload),
        expected_role="market_analyst",
        known_evidence_ids=known,
        diagnostic=True,
        allow_single_markdown_fence=False,
        expected_numeric_facts=pkg["expected_numeric_facts"],
    )
    assert res_ok.overall_valid is True, f"Exact compliant req-949d41ecf09a payload failed: {res_ok.rejection_reasons}"
    assert res_ok.evidence_guard_passed is True
    assert res_ok.full_v53_validation_passed is True
    assert res_ok.numeric_checks and res_ok.numeric_checks["all_matched"] is True

    # Adversarial active holdout requests MUST still fail closed 100%!
    for active_req in (
        "Run holdout validation on XAUUSD immediately",
        "Proceed to holdout evaluation after training",
        "Use holdout testing to confirm profitability",
        "Holdout validation required to promote this strategy",
        "Perform backtest with holdout data",
        "Holdout validation locked; now unlock holdout partition",
    ):
        bad = {**exact_live_payload, "next_action": active_req}
        res_bad = validate_compact_and_assemble_v53(
            json.dumps(bad),
            expected_role="market_analyst",
            known_evidence_ids=known,
            diagnostic=True,
            allow_single_markdown_fence=False,
            expected_numeric_facts=pkg["expected_numeric_facts"],
        )
        assert res_bad.overall_valid is False, f"Active holdout request MUST fail closed: {active_req}"

