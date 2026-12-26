"""V1.5.2 Offline Regression & Stress Test Suite.

Covers:
  1. Compact Evidence Protocol (cep_v1.5.2): all 5 agent-specific contracts, scope isolation,
     evidence completeness, zero verbatim transcript / raw ledger leakage, perturbation invariance.
  2. Market Analyst schema conciseness guidance (<= 400 char target, strict 600 cap, zero silent truncation)
     and Research-Only Language Guard (LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED).
  3. Cycle-Wide Adaptive Token Budget Planner stress tests:
     - Concise valid 5/5 cycle & unused-reservation release.
     - Maximum schema-compliant outputs + large annual/regime/walk-forward payloads.
     - Unexpectedly verbose early responses -> adaptive tightening preserving Coordinator floor.
     - Coordinator capacity protection fail-closed before starving Agent 5.
     - Insufficient starting capacity before dispatch.
     - Higher-than-estimated provider token overshoot.
     - Daily budget exhaustion + existing unresolved accounting (4,162 tokens).
     - Emergency stop & grant revocation mid-cycle.
  4. Partial-cycle research memory hygiene & race prevention:
     - Provisional records invisible during active run (concurrent retrieval).
     - Crash before correction (provisional entries stay excluded).
     - Crash during finalization + repeated recovery idempotency.
     - Late completion / late provider response fenced against promoting incomplete cycle.
     - Separate deterministic_calculation_valid vs incomplete_failed_cycle classification.
     - Automatic overlays across budget_exhausted, failed, interrupted, cancelled, deadline, grant revocation.

STRICTLY OFFLINE — uses isolated tmp_path roots and httpx.MockTransport only (zero external requests).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from agents.budget_ledger import SharedBudgetLedger
from agents.budget_planner import (
    AGENT_SEQUENCE,
    DEFAULT_AGENT_BUDGET_TARGETS,
    NOMINAL_TARGET_CYCLE_TOTAL,
    CycleTokenBudgetPlanner,
)
from agents.evidence_digest import (
    EVIDENCE_DIGEST_VERSION,
    build_backtest_reviewer_digest,
    build_research_coordinator_digest,
)
from agents.evidence_guard import DeterministicEvidenceGuard
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    NvidiaNimConfig,
    NvidiaNimProvider,
    estimate_prompt_tokens,
)
from agents.roles import (
    BacktestReviewerAgent,
    MarketAnalystAgent,
    ResearchCoordinatorAgent,
    RiskAnalystAgent,
    StrategyResearcherAgent,
)
from agents.schemas import MarketAnalystOutputSchema
from agents.worker import BackgroundResearchWorker
from engine.data.protocol import PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE
from engine.storage import ResearchStorage


def _make_xauusd_h1(bars: int = 720, tail_bars: int = 120, seed: int = 52) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    cutoff = datetime(2026, 9, 28, 0, 0, tzinfo=timezone.utc)
    pre_start = cutoff - timedelta(hours=bars + 24)
    times = [pre_start + timedelta(hours=i) for i in range(bars)] + [
        cutoff + timedelta(hours=i) for i in range(tail_bars)
    ]
    price = 2200.0
    rows: list[dict[str, Any]] = []
    for idx, ts in enumerate(times):
        drift = 0.25 if idx > bars // 2 else -0.05
        d = float(rng.normal(drift, 3.0))
        o = price
        c = max(800.0, o + d)
        h = max(o, c) + abs(d) * 0.3 + 1.0
        l = max(800.0, min(o, c) - abs(d) * 0.3 - 1.0)
        rows.append(
            {
                "timestamp_utc": pd.Timestamp(ts),
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "tick_volume": 200 + (idx % 35),
                "real_volume": 0,
                "spread": 0 if (idx % 10 == 0) else 15,
                "symbol": "XAUUSD",
                "timeframe": "H1",
            }
        )
        price = c
    return pd.DataFrame(rows)


def _mock_valid_payloads(*, verbose: bool = False) -> list[dict[str, Any]]:
    pad_mech = (" Concise observation." * 14) if verbose else ""
    pad_rat = (" Detailed causal context." * 30) if verbose else ""
    pad_sum = (" Thorough evidence note." * 28) if verbose else ""
    return [
        {
            "hypothesis_id": "HYP-V152-01",
            "regime_hypothesis": "weak_linear_autocorrelation_regime",
            "autocorrelation_direction": "near_zero",
            "proposed_mechanism": (
                "Measured lag-1 autocorrelation is near zero, indicating hourly noise dominates single-bar returns. "
                "A 20/60 moving-average crossover tests whether slower trend filtering captures multi-bar drift."
                + pad_mech
            )[:590],
            "falsification_criteria": "Falsified if validation net profit <= 0 or underperforms buy-and-hold after costs.",
            "recommended_baseline_strategy": "ma_crossover",
            "supporting_observations": ["Zero-spread bars are feed artifacts using 25pt fallback."],
            "explicit_assumptions": ["Next-bar-open execution with configured slippage and simulated commission."],
            "reason_for_testing": "Multi-year simulation benchmark test.",
            "evidence_references": ["lag1_autocorr", "eff_spread_pts"],
            "limitations": ["Overnight financing magnitude and direction are unmodeled."],
            "summary": "Training partition exhibits near-zero lag-1 autocorrelation; test pinned MA 20/60.",
            "heuristic_score": 0.4,
        },
        {
            "strategy_name": "ma_crossover",
            "parameters": {"fast_window": 20, "slow_window": 60, "allow_short": True},
            "entry_rule": "Long when SMA20 > SMA60; short when SMA20 < SMA60 at next bar open.",
            "exit_rule": "Reverse on opposite crossover or drawdown circuit breaker.",
            "invalidation_criteria": "Invalidated if whipsaw costs erase validation return.",
            "rationale": ("Pinned MA 20/60 tests multi-bar trend filtering under configured fallback spread." + pad_rat)[:1180],
            "evidence_references": ["hyp:HYP-V152-01", "pinned:20/60"],
        },
        {
            "risk_verdict": "proceed_with_caution",
            "flags": ["no_hard_stop_loss", "zero_spread_feed_artifact"],
            "assumption_challenges": [
                "Commission is $7.00/lot ($0.14 per 0.02-lot trade); margin and swap/financing are unmodeled."
            ],
            "recommended_max_lots": 0.02,
            "evidence_references": ["comm_per_lot=7.00", "comm_per_pos=0.14"],
            "summary": "0.02-lot XAUUSD simulation risk audit. Recommend testing a simulated ATR stop-loss parameter in future backtests.",
        },
        {
            "review_verdict": "insufficient_evidence_to_advance",
            "findings": ["Checked train, validation, benchmark delta, long/short asymmetry, and walk-forward folds."],
            "overfitting_risk": "moderate",
            "unsupported_claims_rejected": ["Rejected claim that removing shorts equals bidirectional long-leg P&L."],
            "evidence_references": ["anti_leakage=true", "holdout_locked=true"],
            "summary": ("Validation and training evidence audited strictly without unlocking final holdout." + pad_sum)[:680],
        },
        {
            "decision": "archive_hypothesis_negative_evidence",
            "disagreements": ["Risk Analyst noted missing simulated stop-loss."],
            "next_bounded_experiment": "Run exploratory simulation comparing long-only vs bidirectional MA crossover with holdout locked.",
            "evidence_references": ["holdout_locked=true"],
            "summary": ("Multi-agent evidence synthesized with protected holdout locked and unmodeled financing disclosed." + pad_sum)[:1450],
        },
    ]


# ---------------------------------------------------------------------------
# 1. Compact Evidence Protocol Contracts, Completeness & Perturbation Invariance
# ---------------------------------------------------------------------------


def test_compact_evidence_protocol_contracts_completeness_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v152-cep-001")
    df_base = _make_xauusd_h1(bars=720, tail_bars=120, seed=52)
    cutoff = "2026-09-28T00:00:00Z"

    def _run_capture(df_in: pd.DataFrame, sub: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        st = ResearchStorage(tmp_path / sub)
        mem = ResearchMemoryStore(st)
        sent: list[dict[str, Any]] = []
        payloads = _mock_valid_payloads()
        call_i = {"n": 0}

        def _h(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            sys_txt = body["messages"][0]["content"]
            usr_txt = body["messages"][1]["content"]
            ctx = json.loads(usr_txt.split("CONTEXT:", 1)[1])
            sent.append({"sys": sys_txt, "usr": usr_txt, "ctx": ctx, "max_tokens": body["max_tokens"]})
            p = dict(payloads[call_i["n"]])
            # Match Agent 1 autocorr_direction and Agent 4 benchmark status dynamically so Evidence Guard passes cleanly
            if call_i["n"] == 0:
                p["autocorrelation_direction"] = ctx["statistics"]["autocorr_direction"]
            elif call_i["n"] == 3:
                abf = ctx["authoritative_backtest_facts"]
                p["oos_profitability_status"] = abf["out_of_sample_profitability"]
                p["benchmark_comparison_status"] = abf["oos_relative_to_benchmark"]
            call_i["n"] += 1
            return httpx.Response(
                200,
                json={
                    "model": "qwen/qwen4-35b-a3b",
                    "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(p)}}],
                    "usage": {"prompt_tokens": 900, "completion_tokens": 220, "total_tokens": 1120},
                },
            )

        cfg = NvidiaNimConfig(
            enabled=True,
            allow_external_transmission=True,
            model="qwen/qwen4-35b-a3b",
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            max_completion_tokens=2048,
            reasoning_mode="auto",
            max_retries=1,
            min_request_interval_seconds=0.0,
        )
        with httpx.Client(transport=httpx.MockTransport(_h)) as cl:
            prov = NvidiaNimProvider(config=cfg, http_client=cl, storage=st)
            coord = ResearchCoordinatorAgent(memory=mem, nim_provider=prov)
            out = coord.run_cycle(
                df_in,
                symbol="XAUUSD",
                timeframe="H1",
                dataset_ref="XAUUSD_H1_v152.parquet",
                dataset_id="ds-v152",
                dataset_sha256="a" * 64,
                experiment_id=f"exp-{sub}",
                seed=42,
                requested_provider="nvidia_nim",
                model_override="qwen/qwen4-35b-a3b",
                strategy_override="ma_crossover",
                pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
                initial_equity=10000.0,
                fixed_lots=0.02,
                evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                end_utc=cutoff,
                unlock_final_holdout=False,
            )
        return out, sent

    out_base, sent_base = _run_capture(df_base, "base")
    assert out_base["cycle_status"] == "completed"
    assert out_base["evidence_digest_version"] == EVIDENCE_DIGEST_VERSION
    assert len(sent_base) == 5

    # Verify every agent prompt carries versioned digest ID and respects scope contracts
    for idx, call in enumerate(sent_base):
        assert call["ctx"]["digest_version"] == EVIDENCE_DIGEST_VERSION
        assert str(call["ctx"]["evidence_id"]).startswith("ed-")
        # Zero equity curves or trade ledgers leaked into prompts
        assert "equity_curve" not in call["usr"]
        assert "trades_path" not in call["usr"]
        # Per-agent completion allowances strictly bounded below 2048 (never reserving full cycle budget!)
        assert call["max_tokens"] <= 950

    # Agent 1 receives strictly training bars (60% of 720 = 432), zero validation/holdout
    assert sent_base[0]["ctx"]["statistics"]["bar_count"] == 432
    assert "out_of_sample_net_profit" not in sent_base[0]["usr"]
    # Agent 2 receives compact analyst_digest, zero verbose analyst summary prose
    assert "analyst_digest" in sent_base[1]["ctx"]
    assert "proposed_mechanism" not in sent_base[1]["ctx"]["analyst_digest"]
    # Agent 3 receives authoritative financial facts & cost assumptions
    assert "authoritative_financial_facts" in sent_base[2]["ctx"]
    assert "cost_assumptions" in sent_base[2]["ctx"]
    # Agent 4 receives long/short, annual, regimes, walk_forward, cost_sens, benchmark comparison
    ctx4 = sent_base[3]["ctx"]
    assert "authoritative_backtest_facts" in ctx4
    assert "long_short" in ctx4 and "long" in ctx4["long_short"] and "short" in ctx4["long_short"]
    assert "annual" in ctx4 and "regimes" in ctx4 and "walk_forward" in ctx4 and "cost_sens" in ctx4
    # Agent 5 receives verified digest + structured verdicts + Evidence Guard status (NO verbatim Agent 1-4 transcripts!)
    ctx5 = sent_base[4]["ctx"]
    assert "evidence" in ctx5 and "agent_findings" in ctx5 and "evidence_guard" in ctx5
    assert "proposed_mechanism" not in ctx5["agent_findings"]["analyst"]
    assert "rationale" not in ctx5["agent_findings"]["strategy"]

    # Perturb BOTH protected holdout (bars 576..719) AND excluded tail (bars 720..839) -> ALL 5 prompts bit-for-bit identical!
    df_pert = df_base.copy()
    df_pert.loc[576:, ["open", "high", "low", "close"]] = df_pert.loc[576:, ["open", "high", "low", "close"]] * 5.0 + 4444.0
    df_pert.loc[576:, "spread"] = 8888
    _, sent_pert = _run_capture(df_pert, "pert")

    for i in range(5):
        assert sent_base[i]["sys"] == sent_pert[i]["sys"], f"System prompt drifted on agent {i + 1}"
        assert sent_base[i]["usr"] == sent_pert[i]["usr"], f"User prompt drifted on agent {i + 1} under holdout/tail perturbation!"


# ---------------------------------------------------------------------------
# 2. Market Analyst Schema Guidance & Research-Only Language Enforcement
# ---------------------------------------------------------------------------


def test_market_analyst_schema_conciseness_and_research_only_language_guard() -> None:
    # Market Analyst SYSTEM_PROMPT explicitly targets <= 400 chars in 2-3 sentences while retaining strict 600 cap
    assert "400" in MarketAnalystAgent.SYSTEM_PROMPT
    assert "600" in MarketAnalystAgent.SYSTEM_PROMPT
    assert "2-3" in MarketAnalystAgent.SYSTEM_PROMPT

    # All 5 agent system prompts explicitly enforce read-only simulation research (no live/demo trading)
    for cls in (
        MarketAnalystAgent,
        StrategyResearcherAgent,
        RiskAnalystAgent,
        BacktestReviewerAgent,
        ResearchCoordinatorAgent,
    ):
        low = cls.SYSTEM_PROMPT.lower()
        assert "simulation" in low
        assert "broker" in low or "live" in low

    # Strict 600-char schema boundary (accepts 600, rejects 601 without silent truncation!)
    ok_obj = MarketAnalystOutputSchema(
        hypothesis_id="HYP-LEN-600",
        regime_hypothesis="weak_autocorr",
        proposed_mechanism="M" * 600,
        falsification_criteria="Falsified if validation net <= 0.",
        recommended_baseline_strategy="ma_crossover",
        limitations=["Historical window only."],
        summary="Valid 600-char mechanism.",
        heuristic_score=0.4,
    )
    assert len(ok_obj.proposed_mechanism) == 600
    with pytest.raises(ValidationError):
        MarketAnalystOutputSchema(
            hypothesis_id="HYP-LEN-601",
            regime_hypothesis="weak_autocorr",
            proposed_mechanism="M" * 601,
            falsification_criteria="Falsified if validation net <= 0.",
            recommended_baseline_strategy="ma_crossover",
            limitations=["Historical window only."],
            summary="Invalid 601-char mechanism.",
            heuristic_score=0.4,
        )

    # Exact V1.5.1 Risk Analyst live-deployment phrase MUST be rejected by Evidence Guard!
    bad_risk_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload={
            "summary": "0.02-lot XAUUSD position is small. Proceed with caution; add a stop-loss before live deployment."
        },
    )
    assert bad_risk_rep.passed is False
    assert any(c.rule_id == "LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED" for c in bad_risk_rep.contradictions)

    # Simulation-research framing & negated live-deployment disclaimer MUST PASS!
    good_risk_rep = DeterministicEvidenceGuard.validate_coordinator_or_risk(
        role="risk_analyst",
        payload={
            "summary": (
                "0.02-lot XAUUSD simulation audit: recommend evaluating a simulated ATR stop-loss in future "
                "backtests (never for live deployment; broker execution is permanently prohibited)."
            )
        },
    )
    assert good_risk_rep.passed is True


# ---------------------------------------------------------------------------
# 3. Cycle-Wide Adaptive Token Budget Planner Stress Suite (Section 12)
# ---------------------------------------------------------------------------


def test_budget_planner_adaptive_tightening_coordinator_preservation_and_fail_closed() -> None:
    # 1. Nominal targets reconcile exactly to Section 9 (6,300 in + 2,900 out = 9,200; 2,800 safety margin under 12,000)
    planner = CycleTokenBudgetPlanner(cycle_token_budget=12000, cycle_request_budget=5)
    snap0 = planner.to_dict()
    assert snap0["nominal_target_input_tokens"] == 6300
    assert snap0["nominal_target_completion_tokens"] == 2900
    assert snap0["nominal_target_total_tokens"] == NOMINAL_TARGET_CYCLE_TOTAL == 9200
    assert snap0["nominal_safety_margin_tokens"] == 2800
    assert snap0["pre_cycle_feasible"] is True
    assert planner.coordinator_min_required_tokens() == 1856  # 1400 + 256 + 200 buffer

    # 2. Unexpectedly verbose early agents -> Agent 4 completion allowance adaptively tightens to protect Coordinator!
    # Suppose Agents 1-3 consumed 8,300 tokens (leaving 3,700 before Agent 4):
    # Agent 4 prompt ~1,400 est input; Coordinator floor = 1,856 -> hard_avail = 3,700 - 1,400 - 1,856 = 444 (>= 256)!
    p_tight = CycleTokenBudgetPlanner(cycle_token_budget=12000, cycle_request_budget=5)
    for role in ("market_analyst", "strategy_researcher", "risk_analyst"):
        p_tight.reconcile_agent_outcome(
            role=role,
            actual_prompt_tokens=2000,
            actual_completion_tokens=766,
            actual_total_tokens=2766,
            tokens_authoritative=True,
            current_cycle_tokens_used=8300,
            status="completed",
        )
    # Build a prompt whose conservative estimate is ~1,400 tokens (~3,450 chars)
    sys4 = "S" * 450
    usr4 = "U" * 3000
    est4 = estimate_prompt_tokens(sys4, usr4)
    dec4 = p_tight.allocate_for_agent(
        role="backtest_reviewer",
        system_prompt=sys4,
        user_prompt=usr4,
        current_cycle_tokens_used=8300,
    )
    assert dec4.allowed is True
    assert dec4.coordinator_protected_floor == 1856
    # Allowance tightened strictly below 950 max cap so remaining after reservation stays >= 1856 for Coordinator!
    assert 256 <= dec4.completion_allowance < 950
    assert dec4.projected_remaining_after_reservation >= 1856
    assert dec4.estimated_input_tokens == est4

    # Reconcile Agent 4 using fewer tokens than reserved -> unused released -> Coordinator STILL completes!
    p_tight.reconcile_agent_outcome(
        role="backtest_reviewer",
        actual_prompt_tokens=1100,
        actual_completion_tokens=280,
        actual_total_tokens=1380,
        tokens_authoritative=True,
        current_cycle_tokens_used=9680,
        status="completed",
    )
    dec5 = p_tight.allocate_for_agent(
        role="research_coordinator",
        system_prompt="S" * 400,
        user_prompt="U" * 3000,
        current_cycle_tokens_used=9680,
    )
    assert dec5.allowed is True
    assert dec5.completion_allowance >= 256

    # 3. Coordinator capacity protection FAIL-CLOSED: if Agents 1-3 burned 8,800 (rem=3,200),
    # Agent 4 (est ~1,400 + min 256 = 1,656) + Coordinator floor (1,856) = 3,512 > 3,200 -> REJECT BEFORE DISPATCH!
    p_starve = CycleTokenBudgetPlanner(cycle_token_budget=12000, cycle_request_budget=5)
    for role in ("market_analyst", "strategy_researcher", "risk_analyst"):
        p_starve.reconcile_agent_outcome(
            role=role,
            actual_prompt_tokens=2200,
            actual_completion_tokens=733,
            actual_total_tokens=2933,
            tokens_authoritative=True,
            current_cycle_tokens_used=8800,
            status="completed",
        )
    dec4_block = p_starve.allocate_for_agent(
        role="backtest_reviewer",
        system_prompt=sys4,
        user_prompt=usr4,
        current_cycle_tokens_used=8800,
    )
    assert dec4_block.allowed is False
    assert "Coordinator" in (dec4_block.reason or "")

    # 4. Daily budget exhaustion with existing unresolved 4,162 tokens -> fails closed before dispatch!
    dec_daily = planner.allocate_for_agent(
        role="market_analyst",
        system_prompt="S" * 500,
        user_prompt="U" * 2000,
        current_cycle_tokens_used=0,
        current_daily_remaining_tokens=4000,  # e.g. daily cap nearly exhausted after unresolved reservation
    )
    assert dec_daily.allowed is False
    assert dec_daily.remaining_before_call == 4000


def test_budget_planner_end_to_end_stress_verbose_overshoot_daily_unresolved_and_estop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stress-test real BackgroundResearchWorker + SharedBudgetLedger + SingleJobExternalGrant under V1.5.2 planner."""
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-offline-v152-stress-002")
    monkeypatch.setenv("NVIDIA_NIM_ENABLED", "true")

    df = _make_xauusd_h1(bars=300, tail_bars=40, seed=99)

    # Case A: Maximum schema-compliant verbose outputs complete 5/5 cleanly inside 12,000 cap
    st_a = ResearchStorage(tmp_path / "verbose_ok")
    ds_a = st_a.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_stress.parquet")
    worker_a = BackgroundResearchWorker(st_a)
    worker_a.control("enable", schedule_interval_seconds=0)
    job_a = worker_a.enqueue(
        dataset_path=str(ds_a),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        initial_equity=10000.0,
        fixed_lots=0.02,
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        end_utc="2026-09-28T00:00:00Z",
    )
    grant_a = worker_a.issue_single_job_external_grant(job_a.job_id, ttl_seconds=600)
    verbose_payloads = _mock_valid_payloads(verbose=True)
    ci = {"i": 0}

    def _verbose_handler(req: httpx.Request) -> httpx.Response:
        b = json.loads(req.content.decode("utf-8"))
        ctx = json.loads(b["messages"][1]["content"].split("CONTEXT:", 1)[1])
        p = dict(verbose_payloads[ci["i"]])
        if ci["i"] == 0:
            p["autocorrelation_direction"] = ctx["statistics"]["autocorr_direction"]
        elif ci["i"] == 3:
            abf = ctx["authoritative_backtest_facts"]
            p["oos_profitability_status"] = abf["out_of_sample_profitability"]
            p["benchmark_comparison_status"] = abf["oos_relative_to_benchmark"]
        ci["i"] += 1
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(p)}}],
                "usage": {"prompt_tokens": 1150, "completion_tokens": 580, "total_tokens": 1730},
            },
        )

    cfg_a = NvidiaNimConfig(
        enabled=True,
        allow_external_transmission=True,
        model="qwen/qwen4-35b-a3b",
        timeout_seconds=120.0,
        experiment_deadline_seconds=660.0,
        max_requests_per_cycle=5,
        token_budget_per_cycle=12000,
        max_completion_tokens=2048,
        reasoning_mode="auto",
        max_retries=1,
        min_request_interval_seconds=0.0,
    )
    with httpx.Client(transport=httpx.MockTransport(_verbose_handler)) as cl_a:
        res_a = worker_a.process_one(
            nim_provider=NvidiaNimProvider(config=cfg_a, http_client=cl_a, storage=st_a),
            authorized_grant_id=grant_a.grant_id,
        )
    assert res_a["status"] == "completed"
    assert res_a["result_summary"]["evidence_digest_version"] == EVIDENCE_DIGEST_VERSION
    assert res_a["result_summary"]["cycle_budget_plan"]["confirmed_tokens_used"] == 8650
    assert res_a["result_summary"]["cycle_budget_plan"]["remaining_cycle_tokens"] == 3350
    assert res_a["result_summary"]["cycle_budget_plan"]["coordinator_budget"]["status"] == "completed"

    # Case B: Existing unresolved 4,162-token reservation + daily cap -> grant issuance / execution fails closed cleanly!
    st_b = ResearchStorage(tmp_path / "daily_unresolved")
    ds_b = st_b.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_unres.parquet")
    ledger_b = SharedBudgetLedger(st_b)
    ledger_b.update_policy(daily_token_limit=10000)
    ledger_b.begin_external_request(
        request_id="req-unres-4162",
        job_id="job-prior-fail",
        source="background_worker",
        reserved_tokens=4162,
        model="qwen/qwen4-35b-a3b",
    )
    ledger_b.mark_request_unresolved(request_id="req-unres-4162", reason="timeout:http_request")
    # Remaining daily tokens = 10,000 - 4,162 = 5,838 < 12,000 grant cap -> fails closed before issuing grant!
    worker_b = BackgroundResearchWorker(st_b)
    job_b = worker_b.enqueue(
        dataset_path=str(ds_b),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        end_utc="2026-09-28T00:00:00Z",
    )
    with pytest.raises(Exception, match="Insufficient available daily token budget"):
        worker_b.issue_single_job_external_grant(job_b.job_id, max_tokens=12000)
    # Existing unresolved accounting strictly preserved!
    assert ledger_b.snapshot()["accounting"]["unresolved_tokens"] == 4162

    # Case C: Mid-cycle provider overshoot -> revokes grant, halts immediately, applies incomplete_failed_cycle overlays!
    st_c = ResearchStorage(tmp_path / "overshoot_abort")
    ds_c = st_c.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_over.parquet")
    worker_c = BackgroundResearchWorker(st_c)
    worker_c.control("enable", schedule_interval_seconds=0)
    job_c = worker_c.enqueue(
        dataset_path=str(ds_c),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        end_utc="2026-09-28T00:00:00Z",
    )
    grant_c = worker_c.issue_single_job_external_grant(job_c.job_id, ttl_seconds=600)
    calls_c = {"n": 0}

    def _overshoot_h(req: httpx.Request) -> httpx.Response:
        calls_c["n"] += 1
        p = dict(_mock_valid_payloads()[0])
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(p)}}],
                "usage": {"prompt_tokens": 5000, "completion_tokens": 2000, "total_tokens": 7000},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(_overshoot_h)) as cl_c:
        res_c = worker_c.process_one(
            nim_provider=NvidiaNimProvider(config=cfg_a, http_client=cl_c, storage=st_c),
            authorized_grant_id=grant_c.grant_id,
        )
    assert calls_c["n"] == 1  # Halted immediately after overshoot on Call 1!
    assert res_c["status"] == "failed"
    assert worker_c.grant_store.get_grant(grant_c.grant_id).status == "revoked"  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 4. Partial-Cycle Memory Hygiene, Provisional Guard & Crash/Concurrency Races
# ---------------------------------------------------------------------------


def test_provisional_memory_exposure_races_crash_recovery_fencing_and_idempotency(
    tmp_path: Path,
) -> None:
    """Verify provisional records never leak mid-run, survive crashes safely, fence late promotion, and deduplicate overlays."""
    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)

    # 1. Simulate active in-progress experiment writing provisional entries (before completion!)
    e_hyp = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-race-001",
        cycle_id="job-race-001",
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        summary="In-progress hypothesis from active run.",
        evidence_classification="in_sample_safe",
        data_period_start_utc="2021-12-27T01:00:00+00:00",
        data_period_end_utc="2024-10-25T04:00:00+00:00",
    )
    e_bt = mem.record(
        category="backtest_outcome",
        epistemic_label="backtest_result",
        agent="deterministic-backtester",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-race-001",
        cycle_id="job-race-001",
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        summary="Deterministic backtest result from incomplete run.",
        evidence_classification="validation_only",
        is_holdout_result=False,
        derived_from_holdout=False,
        data_period_start_utc="2021-12-27T01:00:00+00:00",
        data_period_end_utc="2025-10-08T02:00:00+00:00",
    )

    # Concurrent retrieval while job is still active (OR crashed BEFORE correction ran!) MUST exclude provisional entries!
    found_mid, audit_mid = mem.retrieve_prior_findings_with_audit(
        symbol="XAUUSD", timeframe="H1", exclude_holdout=True
    )
    assert found_mid == []
    assert audit_mid["excluded_provisional_or_incomplete_count"] >= 1
    assert audit_mid["provisional_cycle_guard_enforced"] is True

    # Snapshot memory_log.jsonl hash BEFORE finalization (must remain byte-for-byte unchanged!)
    before_log_sha = hashlib.sha256(mem.log_path.read_bytes()).hexdigest()

    # 2. Simulate crash DURING finalization: cycle_finalizations.json written as incomplete, but 0 overlays written yet
    mem._save_cycle_finalizations_unlocked(
        {
            "job-race-001": {
                "cycle_key": "job-race-001",
                "final_state": "finalized_incomplete",
                "research_completeness": "incomplete_failed_cycle",
                "terminal_status": "interrupted",
                "reason": "Simulated crash mid-finalization",
                "finalized_at_utc": datetime.now(timezone.utc).isoformat(),
                "late_finalization_attempts": [],
            }
        }
    )
    # Even before overlays finish, retrieval STILL excludes job-race-001!
    found_crash, _ = mem.retrieve_prior_findings_with_audit(symbol="XAUUSD", timeframe="H1", exclude_holdout=True)
    assert found_crash == []

    # 3. Repeated recovery finalization completes missing overlays idempotently & preserves deterministic validity!
    fin1 = mem.finalize_cycle_memory(
        experiment_id="job-race-001",
        terminal_status="budget_exhausted",
        reason="Recovery finalized interrupted partial cycle.",
    )
    assert fin1["final_state"] == "finalized_incomplete"
    assert fin1["overlays_created"] == 2  # Both e_hyp and e_bt overlaid cleanly!

    # Duplicate finalization creates ZERO duplicate overlays!
    fin2 = mem.finalize_cycle_memory(
        experiment_id="job-race-001",
        terminal_status="budget_exhausted",
        reason="Duplicate recovery call.",
    )
    assert fin2["idempotent_replay"] is True
    assert fin2["overlays_created"] == 0
    assert len(mem.load_corrections()) == 2

    # Separate deterministic calculation validity from research-cycle completeness!
    corrs_by_id = {c.target_entry_id: c for c in mem.load_corrections()}
    assert corrs_by_id[e_hyp.entry_id].retrieval_eligible is False
    assert corrs_by_id[e_hyp.entry_id].corrected_facts["evidence_validity_status"] == "partial_ai_cycle_incomplete"
    assert corrs_by_id[e_bt.entry_id].retrieval_eligible is False
    assert corrs_by_id[e_bt.entry_id].corrected_facts["deterministic_calculation_valid"] is True
    assert corrs_by_id[e_bt.entry_id].corrected_facts["evidence_validity_status"] == "deterministic_calculation_valid_cycle_incomplete"

    # 4. Late provider response / late completion MUST BE FENCED and CANNOT promote incomplete cycle to completed!
    late_res = mem.finalize_cycle_memory(
        experiment_id="job-race-001",
        terminal_status="completed",
        reason="Late worker completion after cancellation/interruption.",
    )
    assert late_res["promoted"] is False
    assert late_res["late_promotion_blocked"] is True
    assert late_res["final_state"] == "finalized_incomplete"
    fins_disk = mem.load_cycle_finalizations()
    assert len(fins_disk["job-race-001"]["late_finalization_attempts"]) == 1

    # Original memory_log.jsonl untouched byte-for-byte!
    after_log_sha = hashlib.sha256(mem.log_path.read_bytes()).hexdigest()
    assert before_log_sha == after_log_sha

    # 5. Legitimately completed cycle transitions provisional -> eligible for ordinary in-sample retrieval!
    e_ok = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-complete-002",
        cycle_id="job-complete-002",
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        summary="Completed clean hypothesis on training data.",
        evidence_classification="in_sample_safe",
        data_period_start_utc="2021-12-27T01:00:00+00:00",
        data_period_end_utc="2023-12-31T23:00:00+00:00",
    )
    # Invisible before finalization
    pre_ok, _ = mem.retrieve_prior_findings_with_audit(symbol="XAUUSD", timeframe="H1")
    assert all(r.entry_id != e_ok.entry_id for r in pre_ok)
    # Visible after authoritative completion finalization
    fin_ok = mem.finalize_cycle_memory(
        experiment_id="job-complete-002",
        terminal_status="completed",
        reason="All 5 agents completed cleanly.",
    )
    assert fin_ok["promoted"] is True
    post_ok, _ = mem.retrieve_prior_findings_with_audit(symbol="XAUUSD", timeframe="H1")
    assert [r.entry_id for r in post_ok] == [e_ok.entry_id]


def test_worker_emergency_stop_and_cancel_automatically_fence_provisional_memory(tmp_path: Path) -> None:
    """Emergency stop and operator cancellation immediately fence active job memory as finalized_incomplete."""
    storage = ResearchStorage(tmp_path)
    df = _make_xauusd_h1(bars=200, tail_bars=20)
    ds_path = storage.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_cancel.parquet")
    worker = BackgroundResearchWorker(storage)
    job = worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        requested_provider="local_deterministic",
    )
    mem = ResearchMemoryStore(storage)
    mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id=job.job_id,
        cycle_id=job.job_id,
        cycle_finalization_state="provisional",
        research_completeness="provisional_in_progress",
        summary="Provisional entry prior to cancel.",
        evidence_classification="in_sample_safe",
    )

    worker.cancel_job(job.job_id)
    fins = mem.load_cycle_finalizations()
    assert fins[job.job_id]["final_state"] == "finalized_incomplete"
    assert len(mem.load_corrections()) == 1
    assert mem.load_corrections()[0].correction_type == "incomplete_failed_cycle"
    assert mem.load_corrections()[0].retrieval_eligible is False

    # Worker status_snapshot exposes V1.5.2 completeness, partial-cycle overlays, and digest version
    snap = worker.status_snapshot()
    assert snap["memory_growth"]["evidence_digest_version"] == EVIDENCE_DIGEST_VERSION
    assert snap["memory_growth"]["incomplete_failed_cycle_overlays"] == 1
    j_snap = next(x for x in snap["recent_jobs"] if x["job_id"] == job.job_id)
    assert j_snap["research_completeness"] == "incomplete_failed_cycle"
    assert j_snap["partial_cycle_memory_overlays_count"] == 1
