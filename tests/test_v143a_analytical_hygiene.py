"""V1.4.3A Offline Regression Tests — Analytical Integrity & Research Hygiene.

Covers:
  1. Phase A: Deterministic financial unit/exposure facts & Evidence Guard rules (commission/lot vs per-position,
     exposure ratio vs %, decimal scaling, valid rounding, margin leverage distinction, currency units, outcome signs).
  2. Phase B: Scope-aware follow-up proposal generator (negative combined + positive val, positive combined +
     negative val, zero return, signed scoped evidence, no unsupported causal inference, versioned superseding).
  3. Phase C: Completed-agent tracking (all 5 roles incl. research_coordinator, genuine_nvidia vs local_deterministic
     vs deterministic_fallback vs invalid_model_output vs interrupted/not_attempted, terminal fencing intact).
  4. Phase D & E: Full V1.4.3A memory provenance (genuine NVIDIA, deterministic engine, fallback), byte-for-byte
     memory_log.jsonl preservation, append-only corrections, correction-aware retrieval, and holdout protection.

STRICTLY OFFLINE — uses isolated temporary data roots and mocked HTTP/provider responses only.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.evidence_guard import (
    DeterministicEvidenceGuard,
    build_backtest_evidence_facts,
    build_financial_exposure_facts,
)
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.research_registry import ResearchRegistryRecord, ResearchRegistryStore
from agents.roles import ResearchCoordinatorAgent, RiskAnalystAgent
from agents.worker import BackgroundResearchWorker, CANONICAL_AGENT_ROLES, derive_completed_agent_outcomes
from backtesting.models import CostModel, RiskConfig
from engine.config import get_instrument_spec
from engine.storage import ResearchStorage


def _make_synthetic_eurusd_df(n: int = 320, *, zero_spread: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    times = pd.date_range("2026-09-28T00:00:00Z", periods=n, freq="1h", tz="UTC")
    rets = rng.normal(0.0, 0.0008, size=n)
    close = 1.12 * np.exp(np.cumsum(rets))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + 0.0004
    low = np.minimum(open_, close) - 0.0004
    spread = np.zeros(n, dtype=float) if zero_spread else np.full(n, 12.0, dtype=float)
    return pd.DataFrame(
        {
            "timestamp_utc": times,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "tick_volume": np.full(n, 5000, dtype=int),
            "spread": spread,
        }
    )


def _mock_nim_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    responses: list[dict[str, Any]],
) -> NvidiaNimProvider:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v143a-test-key-001")
    monkeypatch.setenv("NVIDIA_NIM_ENABLED", "true")
    monkeypatch.setenv("NVIDIA_NIM_MODEL", "qwen/qwen4-35b-a3b")
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    cfg = NvidiaNimConfig.from_env(
        allow_external_transmission=True,
        model_override="qwen/qwen4-35b-a3b",
        max_requests_per_cycle=5,
        token_budget_per_cycle=12000,
        max_completion_tokens=2048,
        reasoning_mode="auto",
    )
    cfg.enabled = True
    cfg.max_retries = 1
    cfg.timeout_seconds = 30.0
    cfg.min_request_interval_seconds = 0.0
    call_idx = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        idx = call_idx["n"]
        call_idx["n"] += 1
        payload_obj = responses[min(idx, len(responses) - 1)]
        body = {
            "id": f"chatcmpl-v143a-{idx}",
            "model": "qwen/qwen4-35b-a3b",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(payload_obj)},
                }
            ],
            "usage": {"prompt_tokens": 500, "completion_tokens": 180, "total_tokens": 680},
        }
        return httpx.Response(200, json=body)

    return NvidiaNimProvider(
        config=cfg,
        storage=storage,
        http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )


def _clean_five_agent_payloads(risk_override: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "hypothesis_id": "EURUSD_H1_V143A_TEST",
            "regime_hypothesis": "Low-volatility EURUSD H1 range expansion baseline.",
            "autocorrelation_direction": "positive",
            "proposed_mechanism": "Test 20-bar breakout range expansion with realistic 12-point fallback spread disclosure.",
            "falsification_criteria": "Falsified if combined or validation net profit <= 0 after costs.",
            "recommended_baseline_strategy": "breakout",
            "supporting_observations": ["Training partition analyzed strictly without validation/holdout access."],
            "explicit_assumptions": ["Fallback 12-point spread represents realistic execution friction."],
            "reason_for_testing": "Bounded baseline test on training partition.",
            "evidence_references": ["lag1_return_autocorr", "effective_simulated_mean_spread_points=12.0"],
            "limitations": ["Synthetic short sample cannot prove live profitability."],
            "summary": "Training partition shows low volatility; zero recorded spread is a broker artifact substituted with 12-pt fallback.",
            "heuristic_score": 0.4,
        },
        {
            "strategy_name": "breakout",
            "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
            "entry_rule": "Enter long above prior 20-bar high or short below prior 20-bar low.",
            "exit_rule": "Exit long below prior 10-bar low or short above prior 10-bar high.",
            "invalidation_criteria": "Invalidated if cost-adjusted returns remain negative.",
            "rationale": "Pinned 20/10 breakout baseline evaluated with 12-point fallback spread assumption.",
            "evidence_references": ["effective_simulated_mean_spread_points=12.0"],
        },
        risk_override
        or {
            "risk_verdict": "proceed_with_caution",
            "flags": ["no_hard_stop_loss", "unreliable_spread_data"],
            "assumption_challenges": [
                "Commission is $7.00 per lot round-turn ($0.70 per 0.10-lot trade); verify swap/overnight fees.",
                "Notional-to-equity exposure is 1.12x (112.0% of equity), distinct from broker margin leverage which is not modeled.",
            ],
            "recommended_max_lots": 0.1,
            "evidence_references": ["commission_per_lot=7.00", "commission_per_position=0.70", "notional_exposure=112.0%"],
            "summary": "No hard stop-loss configured. Position is 0.10 lots (1.12x notional-to-equity ratio, 112.0% of initial equity); commission is $7.00/lot ($0.70/trade).",
        },
        {
            "review_verdict": "insufficient_evidence_to_advance",
            "findings": ["Short synthetic sample with limited statistical power."],
            "overfitting_risk": "moderate",
            "unsupported_claims_rejected": ["Rejected any claim of durable edge on short synthetic sample."],
            "evidence_references": ["experiment:test", "anti_leakage=True"],
            "summary": "Review completed strictly on authorized training and validation partitions without unlocking final holdout.",
        },
        {
            "decision": "archive_hypothesis_negative_evidence",
            "disagreements": ["Risk Analyst flagged absence of hard stop-loss."],
            "next_bounded_experiment": "Test alternative risk-controlled baseline on unseen multi-year data without assuming breakout failure proves mean reversion.",
            "evidence_references": ["experiment:test", "holdout_locked=true"],
            "summary": "Experiment archived; zero recorded spread was substituted with 12-pt fallback, and final holdout remained locked.",
        },
    ]


# ---------------------------------------------------------------------------
# Phase A — Financial Unit & Exposure Integrity Tests
# ---------------------------------------------------------------------------


def test_financial_facts_and_evidence_guard_units_rounding_and_rejections() -> None:
    spec = get_instrument_spec("EURUSD")
    cost_model = CostModel(spread_mode="bar_spread", slippage_points=2.0, commission_per_lot_round_turn=7.0)
    facts = build_financial_exposure_facts(
        instrument=spec,
        median_price=1.120015,
        initial_equity=10000.0,
        proposed_lots=0.10,
        cost_model=cost_model,
        hard_stop_loss_configured=False,
        max_drawdown_halt_pct=30.0,
    )

    # Verify exact authoritative deterministic financial facts
    assert facts["initial_equity_usd"] == 10000.0
    assert facts["position_size_lots"] == 0.10
    assert facts["contract_size_units_per_lot"] == 100000.0
    assert facts["position_units"] == 10000.0
    assert facts["position_notional_usd"] == 11200.15
    assert facts["notional_to_equity_ratio"] == pytest.approx(1.120015, rel=1e-6)
    assert facts["notional_exposure_pct_of_equity"] == pytest.approx(112.0015, rel=1e-6)
    assert facts["commission_per_lot_round_turn_usd"] == 7.0
    assert facts["commission_per_position_round_turn_usd"] == 0.70
    assert facts["broker_margin_leverage_configured"] is None

    # 1. Valid exact and reasonably rounded claims MUST PASS
    valid_payload = {
        "summary": (
            "Position is 0.10 lots on EURUSD with 1.1x notional-to-equity ratio (112% notional of initial equity). "
            "Commission of $7/lot round-turn equals $0.70 per 0.10-lot trade. Broker margin leverage is not modeled."
        ),
        "assumption_challenges": [
            "Commission of $7.00/lot round-turn ($0.70 per trade) may omit swap fees.",
            "Notional exposure of 112.0% is distinct from broker margin leverage.",
        ],
        "evidence_references": ["commission_per_lot:7.00", "notional_to_equity:1.12x"],
    }
    valid_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload=valid_payload,
        financial_facts=facts,
    )
    assert valid_rep.passed is True
    assert valid_rep.contradictions == []

    # 2. Exact V1.4.2 Risk Analyst prose slips MUST BE REJECTED without rewriting original output
    v142_defective_payload = {
        "summary": "Leverage (1.12x) and position sizing (0.1 lots, 1.1% notional) are conservative.",
        "assumption_challenges": [
            "Commission of $0.70/lot round-turn is low; verify broker does not impose swap or additional fees."
        ],
        "evidence_references": ["leverage_ratio: 1.12x"],
    }
    defective_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload=v142_defective_payload,
        financial_facts=facts,
    )
    assert defective_rep.passed is False
    assert defective_rep.status == "contradiction_rejected"
    assert defective_rep.original_output_preserved is True
    rule_ids = {c.rule_id for c in defective_rep.contradictions}
    assert "COMMISSION_PER_LOT_VS_POSITION_CONFLATED" in rule_ids
    assert "EXPOSURE_PERCENTAGE_SCALING_ERROR" in rule_ids
    # Verify original payload was NOT silently rewritten
    assert "1.1% notional" in v142_defective_payload["summary"]
    assert "$0.70/lot" in v142_defective_payload["assumption_challenges"][0]

    # 3. Reversed commission error ($7.00 per 0.10-lot trade) MUST BE REJECTED
    rev_comm_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload={"summary": "Commission of $7.00 per 0.10-lot trade is high."},
        financial_facts=facts,
    )
    assert rev_comm_rep.passed is False
    assert any(c.rule_id == "COMMISSION_PER_LOT_VS_POSITION_CONFLATED" for c in rev_comm_rep.contradictions)

    # 4. Exposure ratio scaling error (112x instead of 1.12x) MUST BE REJECTED
    bad_ratio_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload={"summary": "Notional leverage of 112x is extreme."},
        financial_facts=facts,
    )
    assert bad_ratio_rep.passed is False
    assert any(c.rule_id == "EXPOSURE_RATIO_SCALING_ERROR" for c in bad_ratio_rep.contradictions)

    # 5. Unsupported broker margin / leverage claims MUST BE REJECTED
    bad_margin_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload={"summary": "Account uses 1:100 broker leverage with margin requirement of $112."},
        financial_facts=facts,
    )
    assert bad_margin_rep.passed is False
    assert any(c.rule_id == "UNSUPPORTED_MARGIN_OR_LEVERAGE_CLAIM" for c in bad_margin_rep.contradictions)

    # 6. Incorrect currency unit MUST BE REJECTED (while EURUSD pair name passes above)
    bad_ccy_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload={"summary": "Commission is €7.00/lot on EUR 11,200 notional."},
        financial_facts=facts,
    )
    assert bad_ccy_rep.passed is False
    assert any(c.rule_id == "INCORRECT_CURRENCY_UNIT" for c in bad_ccy_rep.contradictions)

    # 7. Positive/negative financial outcome sign contradictions MUST BE REJECTED
    bt_facts = build_backtest_evidence_facts(
        full_summary={"metrics": {"net_profit": -181.2, "trade_count": 36, "max_drawdown_pct": 3.46, "win_rate_pct": 33.3, "profit_factor": 0.69}, "risk_halted": False},
        oos_eval={
            "in_sample": {"metrics": {"net_profit": -160.7}},
            "out_of_sample": {"metrics": {"net_profit": 26.2}},
            "out_of_sample_benchmark": {"metrics": {"net_profit": -124.3}},
            "anti_leakage_check": {"passed": True},
        },
        walk_forward={"positive_oos_folds": 1, "n_folds": 3, "mean_oos_net_profit": -12.03},
        cost_sensitivity=None,
    )
    bad_sign_rep = DeterministicEvidenceGuard.validate_backtest_reviewer(
        payload={
            "review_verdict": "insufficient_evidence_to_advance",
            "summary": "Combined simulation gained $181.20 while validation lost $26.20.",
            "evidence_references": ["full_net=-181.2"],
        },
        backtest_facts=bt_facts,
    )
    assert bad_sign_rep.passed is False
    assert any(c.rule_id == "FINANCIAL_OUTCOME_SIGN_CONTRADICTION" for c in bad_sign_rep.contradictions)


def test_risk_analyst_preserves_original_prose_and_flags_degraded_on_unit_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    df = _make_synthetic_eurusd_df(240)
    ds_path = tmp_path / "market_data" / "processed" / "EURUSD_H1_test.parquet"
    ds_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(ds_path, index=False)

    bad_risk = {
        "risk_verdict": "proceed_with_caution",
        "flags": ["no_hard_stop_loss"],
        "assumption_challenges": ["Commission of $0.70/lot round-turn is low."],
        "recommended_max_lots": 0.1,
        "evidence_references": ["leverage_ratio:1.12x"],
        "summary": "Leverage (1.12x) and position sizing (0.1 lots, 1.1% notional) are conservative.",
    }
    nim = _mock_nim_provider(tmp_path, monkeypatch, _clean_five_agent_payloads(risk_override=bad_risk))
    coord = ResearchCoordinatorAgent(memory=memory, nim_provider=nim)

    out = coord.run_cycle(
        df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref=str(ds_path),
        experiment_id="job-risk-guard-check",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        evaluation_mode="research_60_20_20",
    )

    assert out["cycle_status"] == "completed_degraded"
    assert out["degraded"] is True
    assert out["agent_execution_summary"]["analytical_integrity_passed"] is False
    assert "risk_analyst" in out["agent_execution_summary"]["evidence_flagged_roles"]
    risk_msg = next(m for m in out["messages"] if m["role"] == "risk_analyst")
    assert risk_msg["evidence_validation"]["passed"] is False
    assert risk_msg["evidence_validation"]["original_output_preserved"] is True
    # Original prose preserved untouched for audit
    assert "1.1% notional" in risk_msg["structured_payload"]["summary"]


# ---------------------------------------------------------------------------
# Phase B — Scope-Aware Proposal Generation & Versioned Correction Tests
# ---------------------------------------------------------------------------


def _make_registry_record(
    *,
    exp_id: str = "job-test-prop",
    full_net: float = -181.2,
    train_net: float = -160.7,
    val_net: float = 26.2,
    bench_net: float = -124.3,
    trades: int = 36,
    val_trades: int = 8,
    wf_pos: int = 1,
    wf_tot: int = 3,
    failure_categories: list[str] | None = None,
) -> ResearchRegistryRecord:
    return ResearchRegistryRecord(
        record_id="reg-test123456",
        experiment_id=exp_id,
        experiment_fingerprint="fp-test-1234",
        hypothesis_id="HYP-EURUSD-H1",
        symbol="EURUSD",
        timeframe="H1",
        strategy_family="breakout",
        parameters={"entry_window": 20, "exit_window": 10, "allow_short": True},
        dataset_id="ds-001",
        dataset_sha256="abc123",
        evaluation_mode="research_60_20_20",
        evaluation_period={"bar_count": 1537, "holdout_evaluated": False},
        evidence_references=["lag1_return_autocorr=0.020312"],
        experiment_outcome={
            "full_net_profit": full_net,
            "in_sample_net_profit": train_net,
            "oos_net_profit": val_net,
            "benchmark_oos_net_profit": bench_net,
            "trade_count": trades,
            "oos_trade_count": val_trades,
            "walk_forward_positive_folds": wf_pos,
            "walk_forward_total_folds": wf_tot,
            "max_drawdown_pct": 3.4595,
        },
        failure_categories=failure_categories or ["strategy_failure", "insufficient_evidence"],
        infrastructure_failure=False,
        risk_findings=["no_hard_stop_loss"],
        research_limitations=["Short 90-day sample"],
        provider_provenance={"requested_provider": "nvidia_nim"},
        holdout_exposure={"holdout_previously_inspected": True},
        research_status="archived_contaminated_holdout",
    )


def test_scope_aware_proposal_wording_and_versioned_correction(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    reg = ResearchRegistryStore(storage)

    # Case 1: Negative combined (-$181.20) + positive validation (+$26.20)
    rec_mixed = _make_registry_record(full_net=-181.2, train_net=-160.7, val_net=26.2, bench_net=-124.3)
    props_mixed = reg.generate_follow_up_proposals(
        record=rec_mixed, market_facts={"autocorr_direction": "positive"}
    )
    assert len(props_mixed) == 1
    p1 = props_mixed[0]
    joined = " ".join(p1.supporting_observations)
    assert "lost $181.20" in joined
    assert "gained $26.20" in joined
    assert "lost money (26.2" not in joined
    assert "lost $26.20" not in joined
    assert "does NOT prove that moving-average crossover or mean reversion will succeed" in joined
    assert p1.status == "proposed_pending_approval"
    assert p1.auto_execute is False
    assert len(p1.what_remains_unproven) >= 2
    scopes = {item["evaluation_scope"]: item for item in p1.scoped_evidence}
    assert scopes["combined_training_and_validation"]["signed_value"] == -181.2
    assert scopes["training_partition"]["signed_value"] == -160.7
    assert scopes["validation_partition"]["signed_value"] == 26.2
    assert scopes["validation_benchmark"]["signed_value"] == -124.3
    assert scopes["combined_training_and_validation"]["source_experiment_id"] == rec_mixed.experiment_id
    assert scopes["combined_training_and_validation"]["evidence_id"].startswith("reg:")

    # Case 2: Positive combined (+$240.00) + negative validation (-$95.50)
    rec_overfit = _make_registry_record(exp_id="job-overfit", full_net=240.0, train_net=335.5, val_net=-95.5)
    props_overfit = reg.build_scope_aware_proposal_content(
        record=rec_overfit, market_facts={"autocorr_direction": "positive"}
    )
    joined_ov = " ".join(props_overfit[0].supporting_observations)
    assert "gained $240.00" in joined_ov
    assert "lost $95.50" in joined_ov
    assert "overfitting" in joined_ov.lower()

    # Case 3: Zero-return wording ($0.00 combined and $0.00 validation)
    rec_flat = _make_registry_record(exp_id="job-flat", full_net=0.0, train_net=0.0, val_net=0.0)
    props_flat = reg.build_scope_aware_proposal_content(
        record=rec_flat, market_facts={"autocorr_direction": "positive"}
    )
    joined_flat = " ".join(props_flat[0].supporting_observations)
    assert "broke even ($0.00)" in joined_flat
    assert "lost $0.00" not in joined_flat
    assert "gained $0.00" not in joined_flat

    # Case 4: Versioned superseding correction preserves original proposal verbatim
    orig_id = p1.proposal_id
    orig_obs = list(p1.supporting_observations)
    corr_p = reg.create_superseded_correction_proposal(
        original_proposal_id=orig_id,
        record=rec_mixed,
        market_facts={"autocorr_direction": "positive"},
        correction_reason="Test versioned correction",
    )
    assert corr_p.proposal_version == 2
    assert corr_p.supersedes_proposal_id == orig_id
    assert corr_p.status == "proposed_pending_approval"
    assert corr_p.auto_execute is False

    all_props = reg.load_proposals()
    orig_after = next(p for p in all_props if p.proposal_id == orig_id)
    assert orig_after.status == "superseded"
    assert orig_after.superseded_by_proposal_id == corr_p.proposal_id
    assert orig_after.supporting_observations == orig_obs  # Preserved untouched!
    # Idempotency: calling again returns the exact same superseding proposal
    corr_again = reg.create_superseded_correction_proposal(
        original_proposal_id=orig_id,
        record=rec_mixed,
        market_facts={"autocorr_direction": "positive"},
        correction_reason="Test versioned correction",
    )
    assert corr_again.proposal_id == corr_p.proposal_id


# ---------------------------------------------------------------------------
# Phase C — Completed-Agent State Accuracy & Terminal Fencing Tests
# ---------------------------------------------------------------------------


def test_completed_agents_tracking_all_five_and_classifications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = ResearchStorage(tmp_path)
    df = _make_synthetic_eurusd_df(240)
    ds_path = tmp_path / "market_data" / "processed" / "EURUSD_H1_worker.parquet"
    ds_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(ds_path, index=False)

    worker = BackgroundResearchWorker(storage)
    worker.control("enable", max_experiments_per_session=5)

    # 1. Genuine 5-agent NVIDIA cycle MUST record all 5 agents including research_coordinator
    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        evaluation_mode="research_60_20_20",
    )
    grant = worker.issue_single_job_external_grant(job.job_id, ttl_seconds=600)
    nim = _mock_nim_provider(tmp_path, monkeypatch, _clean_five_agent_payloads())
    res = worker.process_one(nim_provider=nim, authorized_grant_id=grant.grant_id)

    assert res["processed"] is True
    assert res["status"] == "completed"
    persisted_job = next(j for j in worker.load_queue() if j.job_id == job.job_id)
    assert persisted_job.completed_agents == list(CANONICAL_AGENT_ROLES)
    assert "research_coordinator" in persisted_job.completed_agents
    assert persisted_job.agent_completion_details == {role: "genuine_nvidia" for role in CANONICAL_AGENT_ROLES}

    # 2. Direct unit verification of derive_completed_agent_outcomes for fallback, invalid, partial, interrupted
    mixed_messages = [
        {"role": "market_analyst", "execution_outcome": "real_nvidia", "schema_validation_passed": True, "used_fallback": False, "evidence_validation": {"contradiction_count": 0}},
        {"role": "strategy_researcher", "execution_outcome": "deterministic_fallback", "schema_validation_passed": True, "used_fallback": True, "evidence_validation": {"contradiction_count": 0}},
        {"role": "risk_analyst", "execution_outcome": "real_nvidia", "schema_validation_passed": True, "used_fallback": False, "evidence_validation": {"contradiction_count": 1}},
        {"role": "backtest_reviewer", "execution_outcome": "no_usable_output", "schema_validation_passed": False, "used_fallback": False},
    ]
    completed_list, details = derive_completed_agent_outcomes(
        mixed_messages, interrupted_agent_role="research_coordinator"
    )
    assert completed_list == ["market_analyst", "strategy_researcher"]
    assert details == {
        "market_analyst": "genuine_nvidia",
        "strategy_researcher": "deterministic_fallback",
        "risk_analyst": "invalid_model_output",
        "backtest_reviewer": "invalid_model_output",
        "research_coordinator": "interrupted",
    }

    # 3. Cancelled/interrupted terminal job cannot be mutated into completed
    job_cancel = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="EURUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
        evaluation_mode="research_60_20_20",
    )
    worker.cancel_job(job_cancel.job_id)
    j_after, applied = worker.mutate_job_atomic(
        job_cancel.job_id,
        lambda j: setattr(j, "status", "completed"),
        allow_terminal_audit=True,
        late_event_label="test_terminal_block",
    )
    assert applied is False
    assert j_after.status == "cancelled"


# ---------------------------------------------------------------------------
# Phase D & E — Research-Memory Provenance & Append-Only Correction Tests
# ---------------------------------------------------------------------------


def test_memory_provenance_deterministic_fallback_and_correction_aware_retrieval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = ResearchStorage(tmp_path)
    memory = ResearchMemoryStore(storage)
    df = _make_synthetic_eurusd_df(240)
    ds_path = tmp_path / "market_data" / "processed" / "EURUSD_H1_prov.parquet"
    ds_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(ds_path, index=False)
    ds_sha = storage.compute_sha256(ds_path)

    # Run a mocked NVIDIA cycle where Risk Analyst emits V1.4.2-like defective financial units
    bad_risk = {
        "risk_verdict": "proceed_with_caution",
        "flags": ["no_hard_stop_loss"],
        "assumption_challenges": ["Commission of $0.70/lot round-turn is low."],
        "recommended_max_lots": 0.1,
        "evidence_references": ["leverage_ratio:1.12x"],
        "summary": "Leverage (1.12x) and position sizing (0.1 lots, 1.1% notional) are conservative.",
    }
    nim = _mock_nim_provider(tmp_path, monkeypatch, _clean_five_agent_payloads(risk_override=bad_risk))
    coord = ResearchCoordinatorAgent(memory=memory, nim_provider=nim)
    out = coord.run_cycle(
        df,
        symbol="EURUSD",
        timeframe="H1",
        dataset_ref=str(ds_path),
        dataset_id="ds-v143a-001",
        dataset_sha256=ds_sha,
        experiment_id="job-prov-001",
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        strategy_override="breakout",
        pinned_params={"entry_window": 20, "exit_window": 10, "allow_short": True},
        evaluation_mode="research_60_20_20",
    )

    entries = memory.read_all()
    assert len(entries) == 6

    # 1. Verify genuine NVIDIA provenance fields on Market Analyst entry
    hyp_e = next(e for e in entries if e.category == "hypothesis")
    assert hyp_e.schema_version == 2
    assert hyp_e.experiment_id == "job-prov-001"
    assert hyp_e.job_id == "job-prov-001"
    assert hyp_e.agent_id == "market-analyst-agent"
    assert hyp_e.requested_provider == "nvidia_nim"
    assert hyp_e.actual_provider == "nvidia_nim"
    assert hyp_e.provider == "nvidia_nim"
    assert hyp_e.requested_model == "qwen/qwen4-35b-a3b"
    assert hyp_e.actual_model == "qwen/qwen4-35b-a3b"
    assert hyp_e.model == "qwen/qwen4-35b-a3b"
    assert hyp_e.request_id is not None and hyp_e.request_id.startswith("req-")
    assert hyp_e.external_request_state == "attempted_valid_output"
    assert hyp_e.execution_classification == "genuine_nvidia"
    assert hyp_e.dataset_id == "ds-v143a-001"
    assert hyp_e.dataset_checksum == ds_sha
    assert hyp_e.historical_partition_boundaries is not None
    assert hyp_e.created_at_utc is not None

    # 2. Verify deterministic backtest record has ZERO fabricated external model/provider/request_id
    bt_e = next(e for e in entries if e.category == "backtest_outcome")
    assert bt_e.requested_provider == "local_deterministic"
    assert bt_e.actual_provider == "local_deterministic"
    assert bt_e.provider == "local_deterministic"
    assert bt_e.actual_model == "deterministic-backtester-v1.1"
    assert bt_e.model == "deterministic-backtester-v1.1"
    assert bt_e.request_id is None
    assert bt_e.external_request_state == "not_attempted"
    assert bt_e.execution_classification == "deterministic_engine"
    assert bt_e.evidence_classification == "validation_only"
    assert len(bt_e.derived_evidence_references) == 2

    # 3. Verify fallback record distinguishes attempted external model from actual deterministic producer
    fb_entry = memory.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="EURUSD",
        timeframe="H1",
        experiment_id="job-fb-001",
        summary="Deterministic fallback hypothesis after schema error.",
        provider_mode="local_deterministic",
        requested_provider="nvidia_nim",
        requested_model="qwen/qwen4-35b-a3b",
        model_used="local-deterministic-v1",
        execution_outcome="deterministic_fallback",
        request_id="req-fb-1234",
        external_request_state="attempted_invalid_output",
        used_fallback=True,
        fallback_category="schema_validation_failed",
        evidence_classification="in_sample_safe",
    )
    assert fb_entry.requested_provider == "nvidia_nim"
    assert fb_entry.actual_provider == "local_deterministic"
    assert fb_entry.provider == "local_deterministic"
    assert fb_entry.requested_model == "qwen/qwen4-35b-a3b"
    assert fb_entry.actual_model == "local-deterministic-v1"
    assert fb_entry.model == "local-deterministic-v1"
    assert fb_entry.execution_classification == "deterministic_fallback"

    # 4. Append-only historical correction preserves memory_log.jsonl byte-for-byte & blocks defective retrieval
    report_path = storage.atomic_write_json(Path("experiments/job-prov-001_worker_report.json"), out, overwrite=True)
    log_sha_before = hashlib.sha256(memory.log_path.read_bytes()).hexdigest()

    corrs = memory.audit_and_correct_historical_experiment(
        experiment_id="job-prov-001",
        report_path=report_path,
    )
    assert len(corrs) == 6
    log_sha_after = hashlib.sha256(memory.log_path.read_bytes()).hexdigest()
    assert log_sha_before == log_sha_after  # memory_log.jsonl untouched byte-for-byte!

    risk_e = next(e for e in entries if e.category == "risk_review")
    spec_e = next(e for e in entries if e.category == "strategy_spec")
    assert memory.is_entry_retrieval_eligible(risk_e.entry_id) is False
    assert memory.is_entry_retrieval_eligible(hyp_e.entry_id) is True
    assert memory.is_entry_retrieval_eligible(spec_e.entry_id) is True

    # Correction-aware retrieval excludes defective Risk Analyst entry AND protected validation_only entries,
    # while still retrieving valid in_sample_safe entries (Market Analyst, Strategy Researcher, fallback)!
    retrieved, audit = memory.retrieve_prior_findings_with_audit(
        symbol="EURUSD",
        timeframe="H1",
        exclude_holdout=True,
        quarantine_legacy=True,
        exclude_experiment_id="job-future-999",
    )
    retrieved_ids = {e.entry_id for e in retrieved}
    assert risk_e.entry_id not in retrieved_ids
    assert bt_e.entry_id not in retrieved_ids
    assert hyp_e.entry_id in retrieved_ids
    assert spec_e.entry_id in retrieved_ids
    assert audit["excluded_corrected_ineligible_count"] == 1
    assert audit["excluded_validation_count"] == 3
    assert audit["correction_overlay_enforced"] is True
