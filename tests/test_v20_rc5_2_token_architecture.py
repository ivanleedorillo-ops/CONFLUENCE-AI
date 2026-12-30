"""V2.0.0-rc5.2 Token Architecture, Completion Headroom, Truncation Lifecycle & Failure-Matrix Tests (100% Offline)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from agents.budget_ledger import BudgetLimitExceededError, SharedBudgetLedger
from agents.external_grants import ExternalGrantError, ExternalGrantStore
from agents.external_request_policy import ExternalRequestCategory
from agents.providers.bounded_transport import (
    APPROVED_CHAT_PROFILES,
    MINIMAL,
    RESEARCH,
    RESEARCH_V52,
    ROLE_LIMITS,
    estimate_input,
)
from agents.providers.nvidia_nim import NimRequestDiagnosticsError
from agents.research_context import CONSTRAINTS, compact_prompt
from agents.research_workflow import (
    run_scoped_six_request_research_workflow,
    validate_ai_research_proposal,
)
from agents.token_architecture import (
    MANDATORY_AGENT_ORDER,
    MIN_COMPLETION_HEADROOM,
    ROLE_BUDGET_TARGETS,
    SUPPORTED_CALIBRATED_MODEL,
    TokenAccountingRecord,
    classify_finish_reason,
    compact_evidence_packet,
    estimate_input_for_model,
    evaluate_five_agent_timeout_feasibility,
    inspect_local_tokenizers,
    plan_agent_dispatch,
)
from engine.execution.operation_status import operation_genesis_ii_status
from engine.storage import ResearchStorage
from test_v20_rc4_live_ai_activation import (
    _make_synthetic_ohlcv,
    _setup_scoped_v2_harness,
)


@pytest.fixture(autouse=True)
def _mock_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "offline-rc52-fixture-key")


# ---------------------------------------------------------------------------
# 1. Calibration, Layered Estimation & Adversarial Inputs (Section 8.2)
# ---------------------------------------------------------------------------


def test_local_tokenizer_inspection_never_downloads() -> None:
    info = inspect_local_tokenizers()
    assert info["network_download_attempted"] is False
    assert isinstance(info["checked_packages"], dict)


def test_calibrated_estimator_safe_above_archived_qwen4_pairs() -> None:
    """Calibrated upper bound must safely exceed all 3 verified live qwen/qwen4-35b-a3b prompt/usage pairs."""
    pairs = [
        # (name, system, user, actual_provider_input_tokens)
        (
            "orig_op07a",
            "Return only valid JSON.",
            'Reply with exact JSON: {"status":"READY","value":7}',
            51,
        ),
        (
            "phase2_op07a_followup",
            "Return only raw JSON. Do not include Markdown code fences, explanations, or additional fields.",
            "Return a JSON object with status READY and integer value 7.",
            59,
        ),
        (
            "phase3_op07b_market_analyst",
            "Market Analyst. Return ONLY raw JSON with exact keys: hypothesis_id,findings,assumptions,uncertainties,referenced_evidence_ids,requested_action. Use ONLY ev_ids. Concise.",
            json.dumps(
                {
                    "role": "market_analyst",
                    "constraints": CONSTRAINTS,
                    "required": "hypothesis_id, findings, assumptions, uncertainties, referenced_evidence_ids, requested_action",
                    "context": {
                        "goal": "Formulate one falsifiable EURUSD H4 hypothesis targeting >=30 val trades without overfitting.",
                        "ev": {
                            "ev_ids": ["op07-proposal-T11", "op07-proposal-T07", "op07-proposal-T08", "ev:eurusd_h4_exposed_summary"],
                            "data": "EURUSD H4 train=4440(2021-12..2024-10) val=1480(2024-10..2025-10) sealed=0",
                            "T11": "volatility_filtered_trend(15,45,50,0.3,0.9) EDGE: train 80(+527.7), val 28(+535.5,PF2.04,DD1.57%,ex+183.4), INCONCLUSIVE(<30)",
                            "T07_08": "breakout(20/10): val 19-20, net -423/-431, DD 5%, INCONCLUSIVE",
                        },
                    },
                    "evidence": [],
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
            393,
        ),
    ]
    for name, sys_p, usr_p, actual in pairs:
        res = estimate_input_for_model(sys_p, usr_p, model=SUPPORTED_CALIBRATED_MODEL)
        assert res.method == "calibrated_model_conservative_estimator"
        assert res.input_reservation_upper_bound > actual, f"{name} underestimated!"
        assert res.estimated_input_tokens >= actual
    # Verify phase 3 Market Analyst now fits 1,200 output headroom cleanly inside 2,000 role ceiling!
    ma = estimate_input_for_model(pairs[2][1], pairs[2][2], model=SUPPORTED_CALIBRATED_MODEL)
    assert ma.input_reservation_upper_bound < 800
    assert ma.input_reservation_upper_bound + 1200 <= ROLE_LIMITS["market_analyst"]


def test_unknown_model_retains_worst_case_utf8_byte_fallback() -> None:
    res = estimate_input_for_model("sys", "hello", model="unknown/other-model")
    assert res.method == "worst_case_utf8_byte_fallback"
    assert res.input_reservation_upper_bound == len(b"sys") + len(b"hello") + 128


@pytest.mark.parametrize(
    "case_name,payload",
    [
        ("dense_json", json.dumps({f"k{i}": i * 1.23456 for i in range(60)}, separators=(",", ":"))),
        ("long_numeric_sequences", " ".join(str(10**9 + i * 7919) for i in range(80))),
        ("random_identifiers", " ".join(f"id-{i:04x}-deadbeef-{9999 - i:04x}" for i in range(40))),
        ("unicode_symbols", "αβγδεζηθικλμνξοπρστυφχψω ±×÷≈≠≤≥ ∑∏∫√∞ " * 15),
        ("multilingual", "历史策略验证 テスト検証 Проверка стратегии التحقق من الاستراتيجية " * 10),
        ("escaped_strings", r'\"quoted\"\n\t\\path\\to\\file\u0020' * 30),
        ("repeated_punctuation", "{}[]():;,.!@#$%^&*-_+=|\\/<>?~" * 25),
        ("long_evidence_refs", json.dumps([f"OP08-T{i:02d}:validation:{'a' * 64}" for i in range(12)])),
        ("unusual_whitespace", "word   \t\t\n\r\n   next    \t  end\n" * 35),
        ("large_structured_message", json.dumps({"findings": ["x" * 90 for _ in range(12)], "metrics": {f"m{i}": i for i in range(40)}})),
    ],
)
def test_adversarial_inputs_maintain_conservative_upper_bound(case_name: str, payload: str) -> None:
    res = estimate_input_for_model("Return JSON.", payload, model=SUPPORTED_CALIBRATED_MODEL)
    raw_bytes = len("Return JSON.".encode("utf-8")) + len(payload.encode("utf-8"))
    assert res.serialized_request_bytes == raw_bytes
    assert res.input_reservation_upper_bound >= res.estimated_input_tokens
    # Even on adversarial dense inputs, upper bound must remain safely high (>= 0.45 * bytes) and never negative
    assert res.input_reservation_upper_bound >= int(raw_bytes * 0.45)


# ---------------------------------------------------------------------------
# 2. 13-Field Accounting, Headroom & 11-Step Reservation Planner (Section 8.3-8.6)
# ---------------------------------------------------------------------------


def test_role_budget_targets_and_minimum_headroom_sum_to_12000() -> None:
    assert sum(spec["role_ceiling"] for spec in ROLE_BUDGET_TARGETS.values()) == 12000
    assert MIN_COMPLETION_HEADROOM == {
        "market_analyst": 900,
        "strategy_researcher": 1200,
        "risk_analyst": 900,
        "backtest_reviewer": 1200,
        "research_coordinator": 900,
    }


def test_plan_agent_dispatch_enforces_headroom_and_downstream_capacity() -> None:
    # 1. Valid dispatch for market_analyst with 12,000 remaining grant tokens
    ok = plan_agent_dispatch(
        role="market_analyst",
        system_prompt="Return raw JSON.",
        user_prompt='{"goal":"test"}',
        model=SUPPORTED_CALIBRATED_MODEL,
        remaining_grant_tokens=12000,
        remaining_daily_tokens=40000,
        remaining_grant_seconds=850.0,
        timeout_seconds=165.0,
    )
    assert ok.allowed is True
    assert ok.effective_output_cap == 1200
    assert ok.total_reserved_tokens <= 2000
    assert len(ok.remaining_mandatory_roles) == 4
    assert ok.total_reserved_tokens + ok.required_remaining_agent_capacity <= 12000

    # 2. Input exceeds role ceiling
    over_in = plan_agent_dispatch(
        role="market_analyst",
        system_prompt="s",
        user_prompt="1234567890" * 350,
        model=SUPPORTED_CALIBRATED_MODEL,
        remaining_grant_tokens=12000,
        remaining_daily_tokens=40000,
        remaining_grant_seconds=850.0,
        timeout_seconds=165.0,
    )
    assert not over_in.allowed and over_in.classification == "INPUT_EXCEEDS_ROLE_CEILING"

    # 3. Insufficient output headroom (input eats into required 900 min headroom)
    low_head = plan_agent_dispatch(
        role="market_analyst",
        system_prompt="s",
        user_prompt="1234567890" * 160,
        model=SUPPORTED_CALIBRATED_MODEL,
        remaining_grant_tokens=12000,
        remaining_daily_tokens=40000,
        remaining_grant_seconds=850.0,
        timeout_seconds=165.0,
    )
    assert not low_head.allowed and low_head.classification == "INSUFFICIENT_COMPLETION_HEADROOM"

    # 4. Remaining-agent capacity exhaustion (protects downstream 4 mandatory agents!)
    starve = plan_agent_dispatch(
        role="market_analyst",
        system_prompt="Return raw JSON.",
        user_prompt='{"goal":"test"}',
        model=SUPPORTED_CALIBRATED_MODEL,
        remaining_grant_tokens=4000,
        remaining_daily_tokens=40000,
        remaining_grant_seconds=850.0,
        timeout_seconds=165.0,
    )
    assert not starve.allowed and starve.classification == "INSUFFICIENT_REMAINING_AGENT_CAPACITY"

    # 5. Daily budget insufficient
    daily_low = plan_agent_dispatch(
        role="research_coordinator",
        system_prompt="Return raw JSON.",
        user_prompt='{"goal":"test"}',
        model=SUPPORTED_CALIBRATED_MODEL,
        remaining_grant_tokens=2000,
        remaining_daily_tokens=500,
        remaining_grant_seconds=850.0,
        timeout_seconds=165.0,
    )
    assert not daily_low.allowed and daily_low.classification == "DAILY_BUDGET_INSUFFICIENT"

    # 6. Deadline infeasible
    late = plan_agent_dispatch(
        role="research_coordinator",
        system_prompt="Return raw JSON.",
        user_prompt='{"goal":"test"}',
        model=SUPPORTED_CALIBRATED_MODEL,
        remaining_grant_tokens=2000,
        remaining_daily_tokens=40000,
        remaining_grant_seconds=20.0,
        timeout_seconds=165.0,
    )
    assert not late.allowed and late.classification == "DEADLINE_INFEASIBLE"


def test_deterministic_evidence_compaction_preserves_numbers_and_constraints() -> None:
    recs = [
        {
            "memory_proposal_id": "op07-proposal-T11",
            "dataset_provenance": {"instrument": "EURUSD", "timeframe": "H4", "configuration_sha256": "0e3c8b29" * 8, "exposure_status": "previously exposed"},
            "verified_metrics": {"total_trades": 28, "net_profit_usd": 535.478, "max_drawdown_pct": 1.574},
            "research_conclusion": "INCONCLUSIVE due to 28 < 30 validation trades.",
            "confidence_limitations": ["Previously exposed development", "Unmodeled historical swap"],
            "redundant_padding": "extra " * 80,
        },
        # Duplicate record should be stripped
        {
            "memory_proposal_id": "op07-proposal-T11",
            "dataset_provenance": {"instrument": "EURUSD", "timeframe": "H4"},
            "verified_metrics": {"total_trades": 28, "net_profit_usd": 535.478, "max_drawdown_pct": 1.574},
            "research_conclusion": "Duplicate",
        },
    ]
    packet, report = compact_evidence_packet(recs, mandatory_constraints=CONSTRAINTS)
    assert report["compaction_mode"] == "DETERMINISTIC_LOCAL_ZERO_LLM"
    assert report["removed_duplicate_records"] == 1
    assert report["bytes_saved"] > 0
    assert report["mandatory_constraints_preserved"] is True
    assert report["numerical_metrics_unmodified"] is True
    assert packet["items"][0]["metrics"]["net_profit_usd"] == 535.478


# ---------------------------------------------------------------------------
# 3. Truncation, Validation Lifecycle, Timeout Feasibility & Mock Workflow
# ---------------------------------------------------------------------------


def test_timeout_feasibility_and_research_v52_profile() -> None:
    assert RESEARCH_V52 in APPROVED_CHAT_PROFILES
    assert RESEARCH_V52.read_idle == 150 and RESEARCH_V52.absolute == 165
    with pytest.raises(ValueError):
        replace(RESEARCH_V52, absolute=211)
    feas = evaluate_five_agent_timeout_feasibility(
        role_timeouts_seconds={r: 165.0 for r in MANDATORY_AGENT_ORDER},
        observed_tokens_per_second=14.46,
        deterministic_replay_seconds=20.0,
        grant_ttl_seconds=900.0,
    )
    assert feas["feasible"] is True
    assert feas["worst_case_scheduled_total_seconds"] == 845.0 <= 900.0


def test_truncation_finish_reason_records_cleanly_without_secondary_exception(tmp_path: Path) -> None:
    """Reproduces the original Op07B finish_reason='length' failure offline and verifies no masking ValueError."""
    assert classify_finish_reason("length") == "OUTPUT_TRUNCATED"
    assert classify_finish_reason("stop") == "COMPLETED_STOP"

    def truncated_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": SUPPORTED_CALIBRATED_MODEL}]})
        return httpx.Response(
            200,
            json={
                "model": SUPPORTED_CALIBRATED_MODEL,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": '{"hypothesis_id":"OP07B-1","findings":["cut off'},
                    }
                ],
                "usage": {"prompt_tokens": 393, "completion_tokens": 480, "total_tokens": 873},
            },
        )

    res = run_scoped_six_request_research_workflow(
        sandbox_storage=ResearchStorage(tmp_path),
        synthetic_df=_make_synthetic_ohlcv(),
        mock_handler=truncated_handler,
    )
    assert res["succeeded"] is False
    assert res["failed_stage"] == "market_analyst"
    assert res["messages_count"] == 0
    assert res["grant_final_state"]["status"] == "revoked"
    assert res["closed_grant_reuse_blocked"] is True
    assert res["grant_final_state"]["consumed_tokens"] == 873
    # Verify OUTPUT_TRUNCATED recorded in ledger without throwing "Validation requires a completed response"
    ledger_doc = json.loads((tmp_path / "checkpoints" / "shared_budget_ledger.json").read_text(encoding="utf-8"))
    rec = next(
        r
        for r in ledger_doc["reconciled_requests"].values()
        if r.get("request_category") == "CHAT_COMPLETION_INFERENCE"
    )
    assert rec["structured_validation"] == "OUTPUT_TRUNCATED"
    assert "OUTPUT_TRUNCATED" in rec["transport"]["states"]


def test_ledger_still_forbids_valid_true_on_failed_response(tmp_path: Path) -> None:
    def trunc(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": SUPPORTED_CALIBRATED_MODEL,
                "choices": [{"index": 0, "finish_reason": "length", "message": {"role": "assistant", "content": '{"a":'}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 64, "total_tokens": 104},
            },
        )

    _, _, ledger, _, provider, *_ = _setup_scoped_v2_harness(tmp_path, trunc, max_tokens=512, max_inference=1, max_total_http=2, ttl_seconds=180)
    provider.config.request_profile = MINIMAL
    _, u = provider._post_chat_completion(system_prompt="sys", user_prompt="usr", model=SUPPORTED_CALIBRATED_MODEL, max_tokens=64)
    with pytest.raises(ValueError, match="Validation requires a completed response"):
        ledger.mark_structured_validation(request_id=u.request_id, valid=True)
    # Recording OUTPUT_TRUNCATED with valid=False succeeds cleanly
    ledger.mark_structured_validation(request_id=u.request_id, valid=False, validation_state="OUTPUT_TRUNCATED")


def test_compact_prompt_enforces_min_headroom_when_requested() -> None:
    with pytest.raises(ValueError, match="INSUFFICIENT_COMPLETION_HEADROOM"):
        compact_prompt("market_analyst", "sys", {"k": "v"}, output=480, model=SUPPORTED_CALIBRATED_MODEL, enforce_min_headroom=True)
    p = compact_prompt("market_analyst", "sys", {"k": "v"}, output=1200, model=SUPPORTED_CALIBRATED_MODEL, enforce_min_headroom=True)
    assert '"role":"market_analyst"' in p


def test_operation_genesis_ii_status_projection_and_zero_secrets(tmp_path: Path) -> None:
    assert operation_genesis_ii_status(tmp_path)["present"] is False
    run_dir = tmp_path / "archives" / "operation_genesis_ii_20261230T174705Z"
    (run_dir / "00_baseline").mkdir(parents=True)
    (run_dir / "03_operation07b_attempt2").mkdir(parents=True)
    (run_dir / "09_final_reconciliation").mkdir(parents=True)
    (run_dir / "00_baseline" / "genesis_ii_phase_transitions.jsonl").write_text(
        json.dumps({"phase_id": "PHASE_0_BASELINE", "status": "PASSED", "elapsed_seconds": 1.0, "budget_consumed": {"catalog_http": 0, "inference_http": 0, "tokens": 0}}) + "\n",
        encoding="utf-8",
    )
    (run_dir / "03_operation07b_attempt2" / "op07b_attempt2_agent_validation.json").write_text(
        json.dumps({"agents_validated": 5, "per_agent_token_accounting": [{"agent_role": "market_analyst", "role_ceiling": 2000, "estimated_input_tokens": 500, "input_reservation_upper_bound": 600, "required_min_completion_headroom": 900, "effective_provider_output_cap": 1200, "confirmed_provider_input_tokens": 390, "confirmed_provider_output_tokens": 320, "confirmed_aggregate_tokens": 710, "finish_reason": "stop", "validation_state": "VALIDATED", "latency_ms": 14000.0}]}),
        encoding="utf-8",
    )
    proj = operation_genesis_ii_status(tmp_path)
    assert proj["present"] is True
    assert proj["completed_phases"] == ["PHASE_0_BASELINE"]
    assert proj["agent_token_accounting"][0]["confirmed_aggregate_tokens"] == 710
    assert "nvapi-" not in json.dumps(proj)
