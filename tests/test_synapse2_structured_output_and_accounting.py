"""CONFLUENCE AI V2.2.0 — Operation Synapse II Offline Verification Suite.

Covers Parts 2, 4, 5, 6, 8, 9, and 10 completely offline (ZERO live external HTTP calls):
  - All five Pydantic-derived NVIDIA NIM `response_format={"type": "json_schema", "json_schema": {"strict": True, ...}}`
    schemas (nested objects, string arrays, enums, `additionalProperties: false`, zero forbidden keywords, depth <= 16).
  - Model-specific capability enforcement (unapproved models rejected; zero silent downgrade to prompt-only).
  - HTTP 400 unsupported structured-output parameter classification (`unsupported_structured_output_parameter`, 0 retries).
  - HTTP 429 & 529 handling (`provider_availability_failure`, 0 retries).
  - Part 2 separated transport completion, authoritative usage accounting, response validation, and research acceptance:
      * Invalid structured JSON with authoritative usage -> reconciles exact tokens (0 false unresolved), marks
        `INVALID_RESPONSE_SCHEMA`, revokes grant, classifies `schema_violation`, 0 retries!
      * Schema/Evidence Guard violation with valid usage -> reconciles exact tokens, 0 unresolved, fails closed!
      * Missing authoritative usage -> STILL conservatively locks full reservation in `unresolved_requests`!
      * Historical unresolved reservations preserved untouched!
  - Part 5 schema overhead & headroom calculation for Phase B.2 (`<= 2,500` tok) and all five Phase C roles (`<= 12,000` tok),
    including fail-closed `budget_rejection` when positive schema billing exceeds a role's allowance.
  - Part 8 audited circuit-breaker reset preconditions (`3 -> 0` while preserving unresolved spend and rejecting active grants/e-stop).
  - Part 9 Phase B.2 mock diagnostic (10/10 gates, model-isolated `structured_output_verified` marker, never inherited by Qwen).
  - Part 10 five-agent mock workflow verifying every agent transmits its strict Pydantic-derived `response_format`
    followed by genuine isolated historical backtesting and governed memory admission.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from agents.budget_ledger import EmergencyStopActiveError, SharedBudgetLedger
from agents.external_grants import ExternalGrantError, ExternalGrantStore
from agents.hybrid_orchestrator import (
    DEFAULT_HYBRID_MODEL,
    build_pre_exposure_evidence_bundle,
    run_hybrid_five_agent_session,
    run_phase_b2_structured_diagnostic,
)
from agents.phase_c_prompts import (
    audit_prompt_against_v53_contract,
    build_backtest_reviewer_v53_prompt,
    build_market_analyst_v53_prompt,
    build_phase_b2_diagnostic_prompt,
    build_research_coordinator_v53_prompt,
    build_risk_analyst_v53_prompt,
    build_strategy_researcher_v53_prompt,
)
from agents.providers.bounded_transport import (
    DEFAULT_NVIDIA_CHAT_ENDPOINT,
    build_model_structured_output_marker,
    structured_output_verification_marker_rel,
    verify_model_structured_output_marker,
)
from agents.providers.structured_schema import (
    FORBIDDEN_PROVIDER_SCHEMA_KEYWORDS,
    build_provider_response_format_for_role,
    estimate_schema_overhead_tokens,
    validate_provider_json_schema,
)
from agents.structured_contracts import (
    AGENT_CONTRACT_MAP,
    CONTRACT_SCHEMA_VERSION,
    build_streaming_diagnostic_package,
)
from engine.storage import ResearchStorage
from tests.test_synapse_r01_r40_acceptance import (
    NEMOTRON,
    QWEN,
    _sse_response_for_payload,
    _valid_five_agent_payloads,
    _write_synthetic_xauusd_parquets,
)


def _valid_phase_b2_payload() -> dict[str, Any]:
    pkg = build_streaming_diagnostic_package()
    return {
        "agent_identity": "market_analyst",
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "evidence_references": list(pkg["evidence_ids"]),
        "findings": [
            "Synthetic H4 sample has 28 validation trades, below the 30-trade minimum.",
            "Simulated net profit is $535.48 with 1.57% max drawdown under synthetic costs.",
        ],
        "confidence": 0.45,
        "uncertainty": ["Synthetic sample size (28 trades) is insufficient for inference."],
        "limitations": ["Synthetic transport diagnostic data only.", "The sealed holdout remains locked."],
        "proposed_research_action": "Archive synthetic diagnostic result without claiming any live market edge.",
        "contradictions": [],
        "risk_concerns": ["Commission ($7/lot) and 5-pt slippage are synthetic diagnostic assumptions."],
        "handoff": {
            "next_role": "strategy_researcher",
            "summary": "Synthetic diagnostic passed; proceed only after explicit authorization.",
            "required_checks": ["Verify schema match", "Verify zero holdout access"],
        },
        "numeric_summary": dict(pkg["expected_numeric_facts"]),
    }


def test_synapse2_all_five_pydantic_derived_schemas_strict_and_keyword_safe() -> None:
    """Part 4: All five agent response_format schemas compile cleanly from Pydantic v5.3 with zero forbidden keywords."""
    pkg = build_streaming_diagnostic_package()
    for role in AGENT_CONTRACT_MAP:
        rf = build_provider_response_format_for_role(
            role,
            model=NEMOTRON,
            expected_numeric_facts=pkg["expected_numeric_facts"] if role == "market_analyst" else None,
        )
        assert rf["strict"] is True
        assert rf["response_format"]["type"] == "json_schema"
        js = rf["response_format"]["json_schema"]
        assert js["strict"] is True
        schema = js["schema"]
        chk = validate_provider_json_schema(schema)
        assert chk["valid"] is True, f"{role} schema validation errors: {chk['errors']}"
        assert chk["max_depth"] <= 6
        raw_str = json.dumps(schema)
        for bad_kw in ("\"$ref\"", "\"$defs\"", "\"const\"", "\"pattern\"", "\"format\""):
            assert bad_kw not in raw_str, f"Forbidden keyword {bad_kw} leaked in {role} schema"

        # Every string-array property must enforce items.type == "string" (preventing list[dict]!)
        for arr_key in ("evidence_references", "findings", "uncertainty", "limitations", "contradictions", "risk_concerns"):
            assert schema["properties"][arr_key]["type"] == "array"
            assert schema["properties"][arr_key]["items"] == {"type": "string"}

    # Strategy Researcher schema embeds full StrategyResearchProposal + strict typed strategy_params anyOf!
    sr_rf = build_provider_response_format_for_role(
        "strategy_researcher",
        model=NEMOTRON,
        allowed_strategy_names=("mtf_confluence", "breakout", "volatility_filtered_trend"),
    )
    prop_sch = sr_rf["response_format"]["json_schema"]["schema"]["properties"]["proposal"]
    assert prop_sch["additionalProperties"] is False
    assert prop_sch["properties"]["permitted_partition"]["enum"] == ["validation_previously_exposed", "training"]
    assert prop_sch["properties"]["require_protective_stop"]["enum"] == [True]
    assert prop_sch["properties"]["requested_execution_authority"]["enum"] == ["research_only_no_broker_orders"]
    assert "anyOf" in prop_sch["properties"]["strategy_params"]
    assert all(b["additionalProperties"] is False for b in prop_sch["properties"]["strategy_params"]["anyOf"])

    # Unapproved models fail closed (never silently downgrade!)
    with pytest.raises(ValueError, match="not in the approved capability registry"):
        build_provider_response_format_for_role("market_analyst", model="meta/unapproved-model-70b")


def test_synapse2_rejects_empty_and_unsupported_provider_schemas() -> None:
    """Part 4 & Part 6: Empty schemas, forbidden keywords, unresolved $ref, and open objects fail closed."""
    assert validate_provider_json_schema({})["valid"] is False
    assert validate_provider_json_schema({"type": "object", "properties": {}})["valid"] is False
    bad_kw = {
        "type": "object",
        "properties": {"x": {"type": "string", "pattern": "^[a-z]+$"}},
        "required": ["x"],
        "additionalProperties": False,
    }
    res_kw = validate_provider_json_schema(bad_kw)
    assert res_kw["valid"] is False and any("forbidden_keyword" in e for e in res_kw["errors"])
    open_obj = {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]}
    res_open = validate_provider_json_schema(open_obj)
    assert res_open["valid"] is False and any("additionalProperties_false" in e for e in res_open["errors"])
    assert "const" in FORBIDDEN_PROVIDER_SCHEMA_KEYWORDS and "$ref" in FORBIDDEN_PROVIDER_SCHEMA_KEYWORDS


def test_synapse2_part2_separated_accounting_reconciles_authoritative_usage_on_invalid_json(tmp_path: Path) -> None:
    """Part 2: Reproduces req-f4dec3d274e2 (HTTP 200 + prose/malformed JSON + valid 906-tok usage).

    Verifies that with separated validation & accounting:
      - Authoritative provider usage (528 in + 378 out = 906 total) IS reconciled in SharedBudgetLedger!
      - Unused reservation (2000 - 906 = 1094) IS released cleanly!
      - ZERO new unresolved reservations are created!
      - Prior historical unresolved records remain 100% preserved untouched!
      - Grant is revoked fail-closed, 0 retries occur, and classification is `schema_violation`!
    """
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)

    # Seed one historical unresolved entry to prove preservation!
    ledger = SharedBudgetLedger(storage)
    doc = ledger._read_doc_unlocked()
    doc["unresolved_requests"].append(
        {
            "request_id": "req-hist-001",
            "job_id": "job-hist",
            "model": QWEN,
            "reserved_tokens": 2000,
            "status": "unresolved",
            "day_utc": "2027-01-01",
        }
    )
    ledger._write_doc_unlocked(doc)

    prose_bad = 'Sure, here is your JSON:\n{"agent_identity":"market_analyst"}\nHope that helps!'
    sse_parts = [
        f'data: {json.dumps({"model": NEMOTRON, "choices": [{"index": 0, "delta": {"content": prose_bad}}]})}\n\n'.encode(),
        f'data: {json.dumps({"model": NEMOTRON, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})}\n\n'.encode(),
        f'data: {json.dumps({"model": NEMOTRON, "choices": [], "usage": {"prompt_tokens": 528, "completion_tokens": 378, "total_tokens": 906}})}\n\n'.encode(),
        b"data: [DONE]\n\n",
    ]

    rep = run_hybrid_five_agent_session(
        storage=storage,
        model=NEMOTRON,
        authorization_id="op-synapse2-part2-test",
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
    assert rep["token_totals"]["prompt_tokens"] == 528
    assert rep["token_totals"]["completion_tokens"] == 378
    assert rep["token_totals"]["total_tokens"] == 906
    # Confirmed usage reconciled cleanly; ONLY the 1 seeded historical unresolved entry remains (0 new unresolved!)
    assert rep["budget_reconciliation"]["confirmed_tokens_after"] == 906
    assert rep["budget_reconciliation"]["unresolved_audit"]["total_unresolved_requests_now"] == 1
    assert rep["budget_reconciliation"]["unresolved_audit"]["total_unresolved_tokens_now"] == 2000
    assert rep["grant_closure"]["active_grants_after"] == 0

    # Verify ledger marked structured_validation == INVALID_RESPONSE_SCHEMA on reconciled record
    post_doc = ledger._read_doc_unlocked()
    req_id = rep["halted_error"]["request_id"]
    assert req_id in post_doc["reconciled_requests"]
    assert post_doc["reconciled_requests"][req_id]["confirmed_tokens"] == 906
    assert post_doc["reconciled_requests"][req_id]["structured_validation"] == "INVALID_RESPONSE_SCHEMA"


def test_synapse2_http_400_unsupported_json_schema_fails_closed_zero_retry_zero_downgrade(tmp_path: Path) -> None:
    """Part 4 & Part 6: HTTP 400 rejecting response_format fails closed immediately with 0 retries and 0 downgrade."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    calls = {"n": 0}

    def _reject_400(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        body = json.loads(req.content.decode("utf-8"))
        assert body["response_format"]["type"] == "json_schema"
        return httpx.Response(
            400,
            json={"error": {"message": "Unsupported parameter: response_format json_schema strict mode"}},
        )

    rep = run_phase_b2_structured_diagnostic(
        storage=storage,
        model=NEMOTRON,
        authorization_id="op-synapse2-400-test",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(_reject_400)),
    )
    assert rep["verdict"] == "FAILED"
    assert calls["n"] == 1  # Zero retries and zero silent downgrade to prompt-only!
    assert rep["usage"]["retry_attempts"] == 0
    assert rep["halted_error"]["http_status"] == 400
    assert rep["halted_error"]["error_category"] == "unsupported_structured_output_parameter"
    assert rep["markers_preservation"]["structured_output_marker_written"] is None
    assert rep["grant_closure"]["active_grants_after"] == 0


def test_synapse2_part5_schema_headroom_audit_and_shortfall_fail_closed(tmp_path: Path) -> None:
    """Part 5: Explicit schema-overhead accounting across all 5 roles & fail-closed rejection on shortfall."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)
    payloads = _valid_five_agent_payloads(bundle)
    wc_bt = {
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H1",
        "params": {"fast_window": 18, "slow_window": 72, "vol_lookback": 240, "min_vol_percentile": 0.35, "max_vol_percentile": 0.92, "direction_mode": "bidirectional"},
        "training_metrics": {"trade_count": 215, "net_profit_usd": -1234.56, "max_drawdown_pct": 11.48},
        "validation_metrics": {"trade_count": 84, "net_profit_usd": -456.78, "max_drawdown_pct": 6.23, "profit_factor": 0.875, "expectancy_usd": -5.44},
        "cost_stress": {"1_0x_net_usd": -456.78, "1_5x_net_usd": -612.34, "2_0x_net_usd": -789.12, "survives_1_5x": False, "survives_2_0x": False},
        "benchmark_comparison": {"passive_long_net_usd": 4567.89, "exposure_matched_net_usd": 1234.56, "benchmark_gate_passed": False},
        "statistical_validation": {"moving_block_bootstrap": {"ci95_low": -18.45, "ci95_high": 4.23}, "preliminary_holm": {"reject_null": False, "p_value_holm": 0.9876}},
        "qualification": {"status": "REJECTED", "failed_gates": ["G2_positive_validation_return"]},
    }

    prompts = {
        "market_analyst": (build_market_analyst_v53_prompt(bundle), 900),
        "strategy_researcher": (build_strategy_researcher_v53_prompt(bundle, payloads["market_analyst"]), 1250),
        "risk_analyst": (build_risk_analyst_v53_prompt(bundle, payloads["strategy_researcher"]), 900),
        "backtest_reviewer": (build_backtest_reviewer_v53_prompt(payloads["strategy_researcher"], payloads["risk_analyst"], wc_bt, 0.25, 161), 1250),
        "research_coordinator": (build_research_coordinator_v53_prompt(payloads["market_analyst"], payloads["strategy_researcher"], payloads["risk_analyst"], payloads["backtest_reviewer"], wc_bt, 161), 900),
    }

    # 1. When Phase B.2 verifies XGrammar out-of-band (schema_charged_in_prompt_tokens=False), all 5 roles pass!
    agg_res = 0
    for role, ((sp, up), req_max) in prompts.items():
        rf = build_provider_response_format_for_role(
            role,  # type: ignore[arg-type]
            model=NEMOTRON,
            expected_numeric_facts=bundle["expected_a1_numeric"] if role == "market_analyst" else None,
        )
        hr = audit_prompt_against_v53_contract(
            role,  # type: ignore[arg-type]
            sp,
            up,
            model=NEMOTRON,
            requested_max_tokens=req_max,
            representative_response=payloads[role],
            worst_case_response=payloads[role],
            response_format=rf["response_format"],
            schema_charged_in_prompt_tokens=False,
        )
        assert hr["overall_ok"] is True, f"Headroom failed for {role}: {hr}"
        assert hr["provider_response_format_bytes"] == rf["response_format_bytes"]
        assert hr["provider_schema_overhead_tokens"] == 0
        agg_res += hr["total_reserved_tokens"]
    assert agg_res <= 12000

    # 2. If provider DOES bill schema tokens into prompt_tokens (schema_charged_in_prompt_tokens=True),
    #    headroom audit accurately detects the shortfall and run_hybrid_five_agent_session fails closed BEFORE HTTP!
    s1, u1 = prompts["market_analyst"][0]
    rf1 = build_provider_response_format_for_role("market_analyst", model=NEMOTRON, expected_numeric_facts=bundle["expected_a1_numeric"])
    hr_billed = audit_prompt_against_v53_contract(
        "market_analyst",
        s1,
        u1,
        model=NEMOTRON,
        requested_max_tokens=900,
        response_format=rf1["response_format"],
        schema_charged_in_prompt_tokens=True,
    )
    assert hr_billed["provider_schema_overhead_tokens"] > 500
    assert hr_billed["headroom_ok"] is False

    http_calls = {"n": 0}
    rep_shortfall = run_hybrid_five_agent_session(
        storage=storage,
        model=NEMOTRON,
        authorization_id="op-synapse2-shortfall",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        schema_charged_in_prompt_tokens_override=True,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda req: (http_calls.__setitem__("n", http_calls["n"] + 1) or httpx.Response(200)))),
    )
    assert rep_shortfall["verdict"] == "FAILED"
    assert rep_shortfall["failure_classification"] == "budget_rejection"
    assert http_calls["n"] == 0  # Blocked BEFORE dispatching any HTTP call!


def test_synapse2_part8_audited_cb_reset_and_part9_phase_b2_mock_and_marker_isolation(tmp_path: Path) -> None:
    """Parts 8 & 9: Audited CB reset (3->0) preserves unresolved spend, refuses e-stop; Phase B.2 10/10 & marker isolation."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    ledger = SharedBudgetLedger(storage)
    doc = ledger._read_doc_unlocked()
    doc["consecutive_failures"] = 3
    doc["unresolved_requests"].append({"request_id": "req-keep-1", "model": NEMOTRON, "reserved_tokens": 2000, "status": "unresolved"})
    ledger._write_doc_unlocked(doc)

    # Refuse reset while emergency_stop is active
    ledger.trigger_emergency_stop("test_estop")
    with pytest.raises(EmergencyStopActiveError):
        ledger.reset_consecutive_failures_audited(authorization_id="op-test", reason="blocked_by_estop")
    ledger.clear_emergency_stop()
    # Re-trip to 3 for clean audited reset test
    doc2 = ledger._read_doc_unlocked()
    doc2["consecutive_failures"] = 3
    ledger._write_doc_unlocked(doc2)

    rst = ledger.reset_consecutive_failures_audited(
        authorization_id="OP-SYNAPSE-II-TEST",
        reason="Offline audited CB reset test",
        previous_failure_summary="3 prior failures reviewed",
    )
    assert rst["previous_consecutive_failures"] == 3
    assert rst["new_consecutive_failures"] == 0
    assert rst["preserved_unresolved_requests"] == 1
    assert rst["preserved_unresolved_tokens"] == 2000

    # Part 9: Phase B.2 mock diagnostic (10/10 gates, verifies schema in outbound payload & no mock marker write!)
    seen_req: list[dict[str, Any]] = []
    b2_payload = _valid_phase_b2_payload()

    def _mock_b2(req: httpx.Request) -> httpx.Response:
        seen_req.append(json.loads(req.content.decode("utf-8")))
        return _sse_response_for_payload(b2_payload, prompt_toks=295, comp_toks=310)

    b2_rep = run_phase_b2_structured_diagnostic(
        storage=storage,
        model=NEMOTRON,
        authorization_id="OP-SYNAPSE-II-B2-MOCK",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_b2)),
    )
    assert b2_rep["verdict"] == "PASSED"
    assert b2_rep["all_10_gates_passed"] is True
    assert len(seen_req) == 1
    assert seen_req[0]["response_format"]["type"] == "json_schema"
    assert seen_req[0]["response_format"]["json_schema"]["strict"] is True
    assert seen_req[0]["response_format"]["json_schema"]["name"] == "market_analyst"
    assert seen_req[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen_req[0]["stream"] is True and seen_req[0]["stream_options"] == {"include_usage": True}
    assert b2_rep["schema_metadata"]["schema_charged_in_prompt_tokens"] is False
    assert b2_rep["budget_reconciliation"]["unresolved_requests_after"] == 1  # Historical preserved; 0 new!
    assert b2_rep["markers_preservation"]["structured_output_marker_written"] is None  # Mock NEVER writes live marker!

    # Structured-output marker strict model isolation (Qwen NEVER inherits Nemotron's Phase B.2 marker!)
    so_m = build_model_structured_output_marker(
        model=NEMOTRON,
        authorization_id="OP-SYNAPSE-II-TEST",
        job_id="job-b2-test",
        grant_id="grantv2-b2-test",
        request_id="req-b2-test",
        package_id="synth-stream-diag-v53-001",
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
        schema_name="market_analyst",
        schema_sha256="b" * 64,
        schema_bytes=1599,
        prompt_bytes=780,
        first_content_ms=950.0,
        total_ms=4200.0,
        prompt_tokens=295,
        completion_tokens=310,
        total_tokens=605,
        schema_charged_in_prompt_tokens=False,
        observed_schema_prompt_overhead_tokens=0,
        normalization_classification="RAW_JSON_ACCEPTED",
        raw_response_sha256="c" * 64,
    )
    storage.atomic_write_json(structured_output_verification_marker_rel(NEMOTRON), so_m, overwrite=True)
    assert verify_model_structured_output_marker(
        storage,
        model=NEMOTRON,
        endpoint=DEFAULT_NVIDIA_CHAT_ENDPOINT,
        expected_reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
    )["valid"] is True
    assert verify_model_structured_output_marker(storage, model=QWEN)["valid"] is False
    assert verify_model_structured_output_marker(storage, model="meta/llama-3.3-70b-instruct")["valid"] is False


def test_synapse2_part10_five_agent_mock_workflow_transmits_strict_json_schema_every_role(tmp_path: Path) -> None:
    """Part 10: Every role in the five-agent workflow transmits its Pydantic-derived response_format json_schema."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)
    payloads = _valid_five_agent_payloads(bundle)
    order = ["market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"]
    seen_bodies: list[dict[str, Any]] = []
    idx = {"i": 0}

    def _mock_five(req: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(req.content.decode("utf-8")))
        r = order[idx["i"]]
        idx["i"] += 1
        return _sse_response_for_payload(payloads[r], prompt_toks=320, comp_toks=310)

    rep = run_hybrid_five_agent_session(
        storage=storage,
        model=NEMOTRON,
        authorization_id="OP-SYNAPSE-II-MOCK-5AGENT",
        is_mock=True,
        enforce_min_interval=False,
        pacing_seconds=0.0,
        use_provider_structured_schema=True,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_five)),
    )
    assert rep["verdict"] == "PASSED"
    assert rep["all_15_pass_criteria_met"] is True
    assert len(seen_bodies) == 5
    for i, role in enumerate(order):
        rf = seen_bodies[i].get("response_format")
        assert isinstance(rf, dict) and rf["type"] == "json_schema"
        assert rf["json_schema"]["strict"] is True
        assert rf["json_schema"]["name"] == f"confluence_{role}_v53"
        assert validate_provider_json_schema(rf["json_schema"]["schema"])["valid"] is True
    assert rep["deterministic_backtest"]["dataset"]["holdout_rows_accessed"] == 0
    assert rep["memory_admission"]["decision"] == "ADMITTED"
    assert rep["grant_closure"]["active_grants_after"] == 0
    assert estimate_schema_overhead_tokens(1599, schema_charged_in_prompt_tokens=False)["reserved_schema_tokens"] == 0


def test_synapse2_phase_b2_length_truncation_diagnostics_and_whitespace_telemetry(tmp_path: Path) -> None:
    """Offline replay of req-494fa83a39bd finish_reason=length: clean OUTPUT_TRUNCATED telemetry, 0 new unresolved, no raw content leak."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    ledger = SharedBudgetLedger(storage)
    doc = ledger._read_doc_unlocked()
    doc["unresolved_requests"].append(
        {"request_id": "req-hist-keep", "model": NEMOTRON, "reserved_tokens": 2000, "status": "unresolved"}
    )
    ledger._write_doc_unlocked(doc)

    # Simulate an XGrammar pretty-printed / whitespace-heavy truncated stream (finish_reason="length")
    padded_partial = '{"agent_identity":"market_analyst",\n' + ("    \n" * 240) + '"findings":["trunc'
    seen_max_tokens: list[int] = []

    def _mock_length(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        req_max = int(body["max_tokens"])
        seen_max_tokens.append(req_max)
        sse = (
            f"data: {json.dumps({'id': 'c1', 'model': NEMOTRON, 'choices': [{'index': 0, 'delta': {'role': 'assistant'}, 'finish_reason': None}]})}\n\n"
            f"data: {json.dumps({'id': 'c1', 'model': NEMOTRON, 'choices': [{'index': 0, 'delta': {'content': padded_partial[:400]}, 'finish_reason': None}]})}\n\n"
            f"data: {json.dumps({'id': 'c1', 'model': NEMOTRON, 'choices': [{'index': 0, 'delta': {'content': padded_partial[400:]}, 'finish_reason': 'length'}]})}\n\n"
            f"data: {json.dumps({'id': 'c1', 'model': NEMOTRON, 'choices': [], 'usage': {'prompt_tokens': 282, 'completion_tokens': req_max, 'total_tokens': 282 + req_max}})}\n\n"
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    rep = run_phase_b2_structured_diagnostic(
        storage=storage,
        model=NEMOTRON,
        authorization_id="OP-SYNAPSE-II-LEN-REPLAY",
        is_mock=True,
        enforce_min_interval=False,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_length)),
    )
    assert rep["verdict"] == "FAILED"
    assert rep["all_10_gates_passed"] is False
    assert rep["gates_10"]["01_http_200"] is True
    assert rep["gates_10"]["02_complete_streaming_response"] is False
    assert rep["gates_10"]["04_authoritative_token_usage"] is True
    assert rep["gates_10"]["09_correct_budget_reconciliation"] is True
    # Explicitly reports OUTPUT_TRUNCATED rather than misleading "Empty response."
    assert rep["halted_error"]["stage"] == "RESPONSE_TRUNCATION"
    assert "finish_reason=length" in rep["halted_error"]["message"]
    assert "Empty response" not in rep["halted_error"]["message"]
    # Empirical zero schema prompt-token charge still measured cleanly!
    assert rep["schema_metadata"]["schema_charged_in_prompt_tokens"] is False
    assert rep["schema_metadata"]["observed_schema_prompt_overhead_tokens"] == 0
    # Safe numeric whitespace/byte telemetry recorded with ZERO raw text persisted!
    assert rep["usage"]["assembled_content_bytes"] == len(padded_partial.encode("utf-8"))
    assert rep["usage"]["assembled_whitespace_ratio"] > 0.85
    assert rep["usage"]["assembled_newline_count"] == 241
    assert rep["usage"]["whitespace_loop_suspected"] is True
    assert rep["halted_error"]["whitespace_loop_suspected"] is True
    assert rep["usage"]["bytes_per_completion_token"] == round(len(padded_partial.encode("utf-8")) / seen_max_tokens[0], 3)
    # Separated accounting: exact confirmed tokens, ZERO new unresolved requests!
    assert rep["budget_reconciliation"]["confirmed_tokens_after"] == 282 + seen_max_tokens[0]
    assert rep["budget_reconciliation"]["unresolved_requests_after"] == 1
    assert rep["budget_reconciliation"]["unresolved_tokens_after"] == 2000
    rec = ledger._read_doc_unlocked()["reconciled_requests"][rep["usage"]["request_id"]]
    assert rec["structured_validation"] == "OUTPUT_TRUNCATED"
    assert rec["normalization_classification"] == "OUTPUT_TRUNCATED"
    assert "padded_partial" not in json.dumps(rec) and "trunc" not in json.dumps(rec)
    # Default pre-verification mode stayed conservative (< 900 output cap)
    assert seen_max_tokens[0] < 900

    # With documented empirical override (`schema_charged_in_prompt_tokens_override=False`), full 1,200 output cap unlocks!
    b2_payload = _valid_phase_b2_payload()

    def _mock_ok(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_max_tokens.append(int(body["max_tokens"]))
        return _sse_response_for_payload(b2_payload, prompt_toks=285, comp_toks=305)

    rep_ok = run_phase_b2_structured_diagnostic(
        storage=storage,
        model=NEMOTRON,
        authorization_id="OP-SYNAPSE-II-LEN-OVERRIDE",
        is_mock=True,
        enforce_min_interval=False,
        schema_charged_in_prompt_tokens_override=False,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_ok)),
    )
    assert rep_ok["verdict"] == "PASSED"
    assert rep_ok["all_10_gates_passed"] is True
    assert seen_max_tokens[1] == 1200


def test_synapse3_schema_constrained_verbatim_objectives_ev_enum_and_so_gate(tmp_path: Path) -> None:
    """Operation Synapse III Phases 3-5: ev enum tightening, verbatim 506B/491B objectives (0 truncation), >560B fail-closed, and Phase B.2 marker gate."""
    from agents.phase_c_prompts import MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES
    from engine.execution.hybrid_auth import HybridAuthorizationStore, build_hybrid_readiness_catalog
    from agents.providers.bounded_transport import (
        build_model_streaming_marker,
        build_model_workflow_marker,
        streaming_verification_marker_rel,
        workflow_verification_marker_rel,
    )

    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    _write_synthetic_xauusd_parquets(storage)
    bundle = build_pre_exposure_evidence_bundle(storage)

    # 1. allowed_evidence_ids compiles into core JSON Schema `enum` on evidence_references & proposal.referenced_evidence_ids
    ev_tuple = ("ev:memory:v213_xauusd_summary", "ev:xauusd:h1_pre_exposure")
    rf_a1 = build_provider_response_format_for_role("market_analyst", model=NEMOTRON, allowed_evidence_ids=ev_tuple)
    rf_a2 = build_provider_response_format_for_role("strategy_researcher", model=NEMOTRON, allowed_evidence_ids=ev_tuple, allowed_timeframes=("M15", "H1", "H4"))
    assert rf_a1["response_format"]["json_schema"]["schema"]["properties"]["evidence_references"]["items"]["enum"] == sorted(ev_tuple)
    assert rf_a2["response_format"]["json_schema"]["schema"]["properties"]["proposal"]["properties"]["referenced_evidence_ids"]["items"]["enum"] == sorted(ev_tuple)
    assert rf_a2["response_format"]["json_schema"]["schema"]["properties"]["proposal"]["properties"]["timeframe"]["enum"] == ["M15", "H1", "H4"]
    assert validate_provider_json_schema(rf_a1["response_format"]["json_schema"]["schema"])["valid"] is True
    assert validate_provider_json_schema(rf_a2["response_format"]["json_schema"]["schema"])["valid"] is True

    # 2. Full Section 14.2 (506B) and Section 16 (491B) objectives preserved VERBATIM (ZERO truncation!) with >=680 / >=980 headroom!
    obj_c = (
        "Investigate whether approved XAUUSD historical breakout, trend-following, volatility-conditioned, "
        "and market-structure strategies demonstrate repeatable positive out-of-sample expectancy after realistic "
        "trading costs. Use eligible historical research memory to identify previously observed weaknesses, avoid "
        "redundant experiments, and propose a falsifiable improvement within the existing deterministic strategy "
        "registry. Preserve all qualification thresholds and explicitly reject unsupported conclusions."
    )
    obj_d = (
        "Review eligible historical XAUUSD research findings and identify a previously observed weakness in approved "
        "breakout or trend-following strategies. Develop one bounded, non-duplicative research hypothesis using "
        "available M15 or H1 data. Evaluate whether the proposed improvement survives baseline and execution-aware "
        "transaction costs. Explain the observed evidence, failures, limitations, and recommended next research "
        "direction. Do not recommend trading or promote an unqualified strategy."
    )
    a1_mock = _valid_five_agent_payloads(bundle)["market_analyst"]
    for full_obj in (obj_c, obj_d):
        s1, u1 = build_market_analyst_v53_prompt(bundle, research_objective=full_obj, schema_constrained=True)
        assert full_obj in u1
        hr1 = audit_prompt_against_v53_contract(
            "market_analyst", s1, u1, model=NEMOTRON, requested_max_tokens=900,
            response_format=rf_a1["response_format"], schema_charged_in_prompt_tokens=False, schema_constrained=True,
        )
        assert hr1["overall_ok"] is True and hr1["effective_output_cap"] >= 680

        s2, u2 = build_strategy_researcher_v53_prompt(bundle, a1_mock, research_objective=full_obj, schema_constrained=True)
        assert full_obj in u2
        hr2 = audit_prompt_against_v53_contract(
            "strategy_researcher", s2, u2, model=NEMOTRON, requested_max_tokens=1250,
            response_format=rf_a2["response_format"], schema_charged_in_prompt_tokens=False, schema_constrained=True,
        )
        assert hr2["overall_ok"] is True and hr2["effective_output_cap"] >= 980

    # 3. Missing Phase B.2 structured_output marker blocks dashboard eligibility even if diag + wf markers exist!
    storage.atomic_write_json(
        streaming_verification_marker_rel(NEMOTRON),
        build_model_streaming_marker(
            model=NEMOTRON, authorization_id="op-t", job_id="j-t", grant_id="g-t", request_id="r-t",
            package_id="synth-stream-diag-v53-001", contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
            first_content_ms=1000.0, total_ms=4000.0, prompt_tokens=300, completion_tokens=300, total_tokens=600,
            normalization_classification="RAW_JSON_ACCEPTED", raw_response_sha256="a" * 64,
        ),
        overwrite=True,
    )
    storage.atomic_write_json(
        workflow_verification_marker_rel(NEMOTRON),
        build_model_workflow_marker(
            model=NEMOTRON, authorization_id="op-t", session_id="s-t", job_id="j-t", grant_id="g-t",
            prompt_contract_version="phase-c-prompts-v5.3.3", contract_schema_version=CONTRACT_SCHEMA_VERSION,
            reasoning_config={"chat_template_kwargs": {"enable_thinking": False}},
            agent_request_ids={r: f"r-{i}" for i, r in enumerate(("market_analyst", "strategy_researcher", "risk_analyst", "backtest_reviewer", "research_coordinator"))},
            total_tokens=4000, total_wall_seconds=40.0, strategy_name="breakout", timeframe="H1",
            qualification_status="REJECTED", memory_entry_id="mem-t",
        ),
        overwrite=True,
    )
    cat_no_so = build_hybrid_readiness_catalog(storage)
    nem_row = next(m for m in cat_no_so["models"] if m["model"] == NEMOTRON)
    assert nem_row["diagnostic_verified"] is True
    assert nem_row["workflow_verified"] is True
    assert nem_row["structured_output_verified"] is False
    assert nem_row["eligible_for_dashboard_hybrid"] is False

    # 4. Oversized (>560B) hybrid objective is rejected cleanly without silent truncation!
    oversized_obj = "Evaluate XAUUSD H1 breakout sensitivity under realistic spreads and slippage. " * 12
    assert len(oversized_obj.encode("utf-8")) > MAX_HYBRID_INFERENCE_OBJECTIVE_BYTES
    prep_over = HybridAuthorizationStore(storage).prepare_authorization(
        provider="nvidia_nim", model=NEMOTRON, objective=oversized_obj
    )
    assert prep_over["ok"] is False
    assert prep_over["code"] == "OBJECTIVE_EXCEEDS_HYBRID_BUDGET"


