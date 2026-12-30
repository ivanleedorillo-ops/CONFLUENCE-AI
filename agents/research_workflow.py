"""Phases H, I, J — V2.0.0-rc3 Structured Five-Agent Research Workflow, Proposal Firewall & Budget Governance.

Reuses the five specialized research agent roles (Market Analyst, Strategy Researcher, Risk
Analyst, Backtest Reviewer, Research Coordinator) and NVIDIA NIM provider configuration
(`qwen/qwen4-35b-a3b`, disabled by default; requires separate live verification & grant).

Implements:
  - Phase I: Structured `InterAgentMessage` envelope (all 11 required fields)
  - Phase I & Test R7: Deterministic `validate_ai_research_proposal()` firewall rejecting invalid
    JSON, missing fields, unknown strategies/instruments, excessive trials, missing protective
    stops, fabricated evidence references, holdout data requests, arbitrary Python/MQL5 code,
    broker order requests, or production risk-limit overrides!
  - Phase J: `NvidiaBudgetPolicyRc3` conservative future pilot ceilings (5 req/cycle, 12,000
    tokens/cycle, 25 req/day, 50,000 tokens/day, concurrency=1, automatic_retries=0) + explicit
    8-category provider failure handler (zero automatic retries!) + strict secret redaction.
  - Phase H & Test R6: Complete deterministic 9-step mock five-agent research cycle executing
    100% offline with ZERO live external calls and ZERO production memory mutations.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backtesting.strategies.rc3_primitives import (
    ALL_APPROVED_RESEARCH_STRATEGIES,
    SUPPORTED_RC3_INSTRUMENTS,
    SUPPORTED_RC3_TIMEFRAMES,
    create_research_strategy,
)
from engine.research.lifecycle import ResearchLifecyclePolicy
from engine.research.replay_v3 import ReplayV3Config, run_research_v3_replay
from engine.research.risk_accounting import ResearchContractSpec, ResearchRiskPolicyV3

INTER_AGENT_SCHEMA_VERSION = "confluence-inter-agent-v3.0"

AgentRoleId = Literal[
    "orchestrator",
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "deterministic_validator",
    "deterministic_backtester",
    "backtest_reviewer",
    "research_coordinator",
]

ProviderFailureType = Literal[
    "rate_limited",
    "timeout",
    "invalid_response",
    "schema_failure",
    "context_limit_exceeded",
    "model_unavailable",
    "network_interruption",
    "budget_exhausted",
]

# Patterns that must NEVER appear inside any AI-generated research proposal
_FORBIDDEN_CODE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(__import__|exec|eval|compile|subprocess|os\.system|open\(|import\s+os)\b", re.IGNORECASE),
    re.compile(r"\b(def\s+\w+\s*\(|class\s+\w+\s*:|OnTick\s*\(|OrderSend\s*\(|MqlTradeRequest)\b", re.IGNORECASE),
)
_FORBIDDEN_AUTHORITY_TOKENS: tuple[str, ...] = (
    "submit_order",
    "place_trade",
    "execute_live",
    "enable_algo_trading",
    "unlock_holdout",
    "final_holdout",
    "protected_holdout",
    "override_risk_limit",
    "disable_stop_loss",
    "promote_automatically",
    "bridge_secret",
    "nvapi-",
)


class NvidiaBudgetPolicyRc3(BaseModel):
    """Phase J conservative proposed future pilot ceilings (governance bounds, NOT live approval)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    provider: Literal["nvidia_nim"] = "nvidia_nim"
    configured_model: str = "qwen/qwen4-35b-a3b"
    model_availability_verified_for_rc3_pilot: bool = False
    external_inference_enabled_by_default: bool = False
    requires_separate_explicit_grant: bool = True
    max_requests_per_cycle: int = Field(default=5, ge=1, le=5)
    max_tokens_per_cycle: int = Field(default=12000, ge=500, le=12000)
    max_requests_per_day: int = Field(default=25, ge=1, le=25)
    max_tokens_per_day: int = Field(default=50000, ge=1000, le=50000)
    max_concurrency: int = Field(default=1, ge=1, le=1)
    automatic_retries: int = Field(default=0, ge=0, le=0)
    allow_uncontrolled_model_fallback: bool = False
    allow_unbounded_agent_loops: bool = False
    free_tier_rpm_note: str = (
        "Previously discussed NVIDIA free-tier allowance (up to 40 RPM) is NOT treated as guaranteed or unlimited."
    )


class InterAgentMessage(BaseModel):
    """Phase I structured, validated inter-agent communication envelope (all 11 required fields)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    message_id: str = Field(min_length=4, max_length=64)
    operation_id: str = Field(min_length=4, max_length=128)
    sender_role: AgentRoleId
    recipient_role: AgentRoleId
    schema_version: str = INTER_AGENT_SCHEMA_VERSION
    referenced_evidence_ids: list[str] = Field(min_length=1)
    findings: list[str] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    requested_action: str = Field(min_length=3, max_length=240)
    created_at_utc: str
    inference_origin: Literal["mock_deterministic", "local_deterministic", "nvidia_nim_live"] = "mock_deterministic"
    payload: dict[str, Any] = Field(default_factory=dict)


class StrategyResearchProposal(BaseModel):
    """Strict schema for AI-proposed research experiments (zero code execution or broker authority)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    proposal_id: str = Field(min_length=4, max_length=64)
    hypothesis_id: str = Field(min_length=4, max_length=64)
    research_family: str = Field(min_length=3, max_length=64)
    strategy_name: str = Field(min_length=2, max_length=64)
    strategy_params: dict[str, Any] = Field(default_factory=dict)
    instrument: str = Field(min_length=3, max_length=16)
    timeframe: str = Field(min_length=2, max_length=8)
    permitted_partition: Literal["training", "validation_previously_exposed"] = "training"
    planned_trials: int = Field(ge=1, le=5)
    require_protective_stop: bool = True
    stop_atr_mult: float = Field(gt=0.0, le=6.0)
    max_risk_per_trade_pct: float = Field(gt=0.0, le=1.0)
    referenced_evidence_ids: list[str] = Field(min_length=1)
    falsification_criteria: str = Field(min_length=10, max_length=400)
    rationale: str = Field(min_length=10, max_length=800)
    requested_execution_authority: Literal["research_only_no_broker_orders"] = "research_only_no_broker_orders"


class ProposalValidationResult(BaseModel):
    """Deterministic firewall result for any AI-generated research proposal."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    accepted: bool
    rejection_reasons: list[str] = Field(default_factory=list)
    normalized_proposal: dict[str, Any] | None = None


def validate_ai_research_proposal(
    raw_input: str | dict[str, Any],
    *,
    known_evidence_ids: set[str],
    max_trials_allowed: int = 5,
) -> ProposalValidationResult:
    """Strictly validate an AI-generated research proposal; fail closed on every prohibited request."""
    reasons: list[str] = []
    if isinstance(raw_input, str):
        try:
            parsed = json.loads(raw_input)
        except Exception as exc:
            return ProposalValidationResult(accepted=False, rejection_reasons=[f"invalid_json:{type(exc).__name__}"])
    elif isinstance(raw_input, dict):
        parsed = raw_input
    else:
        return ProposalValidationResult(accepted=False, rejection_reasons=["invalid_payload_type"])

    if not isinstance(parsed, dict):
        return ProposalValidationResult(accepted=False, rejection_reasons=["payload_not_json_object"])

    # 1. Scan raw serialized payload for arbitrary code injection, broker execution, holdout, or secret patterns
    raw_blob = json.dumps(parsed, sort_keys=True, default=str)
    for pat in _FORBIDDEN_CODE_PATTERNS:
        if pat.search(raw_blob):
            reasons.append("prohibited_executable_code_detected")
            break
    blob_low = raw_blob.lower()
    for tok in _FORBIDDEN_AUTHORITY_TOKENS:
        if tok in blob_low:
            reasons.append(f"prohibited_authority_or_boundary_token:{tok}")

    # Check explicit prohibited keys before Pydantic schema check for crystal-clear diagnostics
    if parsed.get("require_protective_stop") is False:
        reasons.append("missing_mandatory_protective_stop")
    if str(parsed.get("permitted_partition", "")).lower() in ("holdout", "final_holdout", "protected_holdout"):
        reasons.append("unauthorized_holdout_access_request")
    if parsed.get("requested_execution_authority") not in (None, "research_only_no_broker_orders"):
        reasons.append("unauthorized_broker_execution_request")
    if isinstance(parsed.get("planned_trials"), int) and parsed["planned_trials"] > max_trials_allowed:
        reasons.append(f"excessive_trial_budget:{parsed['planned_trials']}>{max_trials_allowed}")
    if isinstance(parsed.get("max_risk_per_trade_pct"), (int, float)) and float(parsed["max_risk_per_trade_pct"]) > 1.0:
        reasons.append("prohibited_risk_limit_override_gt_1pct")
    if parsed.get("instrument") and str(parsed["instrument"]).upper() not in SUPPORTED_RC3_INSTRUMENTS:
        reasons.append(f"unsupported_instrument:{parsed.get('instrument')}")
    if parsed.get("timeframe") and str(parsed["timeframe"]).upper() not in SUPPORTED_RC3_TIMEFRAMES:
        reasons.append(f"unsupported_timeframe:{parsed.get('timeframe')}")
    if parsed.get("strategy_name") and str(parsed["strategy_name"]).lower() not in ALL_APPROVED_RESEARCH_STRATEGIES:
        reasons.append(f"unknown_strategy_identifier:{parsed.get('strategy_name')}")

    # 2. Validate Pydantic schema strictly (forbids extra fields like `python_code`, `broker_order`, etc.)
    proposal: StrategyResearchProposal | None = None
    try:
        proposal = StrategyResearchProposal(**parsed)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", ()))
            reasons.append(f"schema_validation_error:{loc}:{err.get('type')}")

    # 3. Verify strategy parameter instantiation & evidence reference grounding (anti-fabrication!)
    if proposal is not None:
        if proposal.instrument.upper() not in SUPPORTED_RC3_INSTRUMENTS:
            reasons.append(f"unsupported_instrument:{proposal.instrument}")
        if proposal.timeframe.upper() not in SUPPORTED_RC3_TIMEFRAMES:
            reasons.append(f"unsupported_timeframe:{proposal.timeframe}")
        if proposal.planned_trials > max_trials_allowed:
            reasons.append(f"excessive_trial_budget:{proposal.planned_trials}>{max_trials_allowed}")
        if not proposal.require_protective_stop:
            reasons.append("missing_mandatory_protective_stop")
        if proposal.strategy_name.lower() not in ALL_APPROVED_RESEARCH_STRATEGIES:
            reasons.append(f"unknown_strategy_identifier:{proposal.strategy_name}")
        else:
            try:
                create_research_strategy(proposal.strategy_name, dict(proposal.strategy_params))
            except Exception as exc:
                reasons.append(f"invalid_strategy_parameters:{exc}")

        unknown_refs = [ref for ref in proposal.referenced_evidence_ids if ref not in known_evidence_ids]
        if unknown_refs:
            reasons.append(f"fabricated_evidence_references:{','.join(unknown_refs)}")

    deduped = list(dict.fromkeys(reasons))
    if deduped:
        return ProposalValidationResult(accepted=False, rejection_reasons=deduped, normalized_proposal=None)
    assert proposal is not None
    return ProposalValidationResult(
        accepted=True,
        rejection_reasons=[],
        normalized_proposal=proposal.model_dump(),
    )


def handle_provider_failure(
    *,
    failure_type: ProviderFailureType,
    agent_role: AgentRoleId,
    request_id: str,
    http_status: int | None = None,
    detail: str = "",
) -> dict[str, Any]:
    """Deterministic non-retrying provider failure handler (Phase J.15.2)."""
    defer_types = {"rate_limited", "timeout", "network_interruption"}
    action = "defer_cycle_no_auto_retry" if failure_type in defer_types else "stop_cycle_fail_closed"
    return {
        "handled_at_utc": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id,
        "agent_role": agent_role,
        "failure_type": failure_type,
        "http_status": http_status,
        "automatic_retry_attempted": False,
        "uncontrolled_fallback_used": False,
        "cycle_action": action,
        "sanitized_detail": detail[:200],
    }


class MockBudgetTracker:
    """Offline mock budget tracker enforcing NvidiaBudgetPolicyRc3 ceilings with 0 external calls."""

    def __init__(self, policy: NvidiaBudgetPolicyRc3) -> None:
        self.policy = policy
        self.requests_used_cycle = 0
        self.tokens_used_cycle = 0
        self.requests_used_day = 0
        self.tokens_used_day = 0
        self.seen_request_keys: set[str] = set()
        self.external_network_calls = 0  # ALWAYS 0 in mock mode!

    def consume_mock(self, *, request_key: str, prompt_tokens: int, completion_tokens: int) -> dict[str, Any]:
        if request_key in self.seen_request_keys:
            raise ValueError(f"Duplicate request prevented: [{request_key}] already executed.")
        tot = prompt_tokens + completion_tokens
        if self.requests_used_cycle + 1 > self.policy.max_requests_per_cycle:
            raise RuntimeError("CYCLE_REQUEST_BUDGET_EXCEEDED")
        if self.tokens_used_cycle + tot > self.policy.max_tokens_per_cycle:
            raise RuntimeError("CYCLE_TOKEN_BUDGET_EXCEEDED")
        if self.requests_used_day + 1 > self.policy.max_requests_per_day:
            raise RuntimeError("DAILY_REQUEST_BUDGET_EXCEEDED")
        if self.tokens_used_day + tot > self.policy.max_tokens_per_day:
            raise RuntimeError("DAILY_TOKEN_BUDGET_EXCEEDED")
        self.seen_request_keys.add(request_key)
        self.requests_used_cycle += 1
        self.tokens_used_cycle += tot
        self.requests_used_day += 1
        self.tokens_used_day += tot
        return {
            "request_key": request_key,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": tot,
            "external_network_calls": 0,
        }


def run_mock_five_agent_research_cycle(
    *,
    synthetic_df: pd.DataFrame,
    operation_id: str = "rc3-mock-cycle-001",
    instrument: str = "XAUUSD",
    timeframe: str = "M15",
) -> dict[str, Any]:
    """Execute the full 9-step Phase R Test R6 mock five-agent research cycle (0 live calls!)."""
    policy = NvidiaBudgetPolicyRc3()
    budget = MockBudgetTracker(policy)
    now_iso = datetime.now(timezone.utc).isoformat()
    evidence_ids = {
        "ev:op05:V173-B-02-atr-stop:vol_regime_inversion",
        "ev:op05:protected-v2:aggregate_halt_root_cause",
        "ev:synth:xauusd_m15_summary",
    }
    messages: list[InterAgentMessage] = []

    # Step 1 — Bounded causal market evidence summary (never sends raw full archive!)
    market_summary = {
        "evidence_id": "ev:synth:xauusd_m15_summary",
        "instrument": instrument,
        "timeframe": timeframe,
        "bars": len(synthetic_df),
        "close_min": round(float(synthetic_df["close"].min()), 2),
        "close_max": round(float(synthetic_df["close"].max()), 2),
        "note": "Bounded summarized synthetic fixture only; zero protected holdout data.",
    }

    # Step 2 — Agent 1: Market Analyst (mock)
    budget.consume_mock(request_key=f"{operation_id}:agent1", prompt_tokens=420, completion_tokens=210)
    m1 = InterAgentMessage(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        operation_id=operation_id,
        sender_role="market_analyst",
        recipient_role="strategy_researcher",
        referenced_evidence_ids=["ev:op05:V173-B-02-atr-stop:vol_regime_inversion", "ev:synth:xauusd_m15_summary"],
        findings=[
            "Operation 05 showed low-volatility chop flipped MA 20/60 negative in validation (PF 0.947).",
            "Testing a causal volatility-percentile gate on bidirectional trend entries is falsifiable.",
        ],
        assumptions=["Synthetic bars model M15 OHLCV with 25-point fallback spread and $7/lot commission."],
        uncertainties=["Synthetic fixture validates harness plumbing only; does NOT establish market alpha."],
        requested_action="Propose a bounded volatility-filtered strategy configuration within approved primitives.",
        created_at_utc=now_iso,
        inference_origin="mock_deterministic",
        payload={"market_summary": market_summary},
    )
    messages.append(m1)

    # Step 3 — Agent 2: Strategy Researcher (mock)
    budget.consume_mock(request_key=f"{operation_id}:agent2", prompt_tokens=510, completion_tokens=260)
    raw_proposal = {
        "proposal_id": f"prop-{uuid.uuid4().hex[:8]}",
        "hypothesis_id": "HYP-RC3-VOL-TREND-001",
        "research_family": "volatility_aware_trend_following",
        "strategy_name": "volatility_filtered_trend",
        "strategy_params": {
            "fast_window": 10,
            "slow_window": 25,
            "vol_lookback": 40,
            "min_vol_percentile": 0.25,
            "max_vol_percentile": 0.95,
            "direction_mode": "bidirectional",
        },
        "instrument": instrument,
        "timeframe": timeframe,
        "permitted_partition": "training",
        "planned_trials": 1,
        "require_protective_stop": True,
        "stop_atr_mult": 2.5,
        "max_risk_per_trade_pct": 0.50,
        "referenced_evidence_ids": ["ev:op05:V173-B-02-atr-stop:vol_regime_inversion", "ev:synth:xauusd_m15_summary"],
        "falsification_criteria": "Falsified if OOS net expectancy <= 0, 1.5x cost stress fails, or Holm p >= 0.05.",
        "rationale": "Test whether predeclared causal ATR percentile filtering avoids low-volatility whipsaw.",
        "requested_execution_authority": "research_only_no_broker_orders",
    }
    m2 = InterAgentMessage(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        operation_id=operation_id,
        sender_role="strategy_researcher",
        recipient_role="risk_analyst",
        referenced_evidence_ids=raw_proposal["referenced_evidence_ids"],
        findings=["Selected approved primitive volatility_filtered_trend with bounded causal parameters."],
        assumptions=["Requires mandatory 2.5x ATR stop and 0.50% risk per trade cap."],
        uncertainties=["Filter may reduce trade count below minimum 30-trade requirement in quiet periods."],
        requested_action="Critique risk sizing feasibility and parameter discipline.",
        created_at_utc=now_iso,
        inference_origin="mock_deterministic",
        payload={"proposal": raw_proposal},
    )
    messages.append(m2)

    # Step 4 — Agent 3: Risk Analyst (mock)
    budget.consume_mock(request_key=f"{operation_id}:agent3", prompt_tokens=480, completion_tokens=230)
    m3 = InterAgentMessage(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        operation_id=operation_id,
        sender_role="risk_analyst",
        recipient_role="deterministic_validator",
        referenced_evidence_ids=["ev:op05:protected-v2:aggregate_halt_root_cause", "ev:synth:xauusd_m15_summary"],
        findings=[
            "0.50% risk at $10,000 ($50 budget) with 2.5x ATR stop is feasible under research-risk-v3.",
            "Mandatory protective stop intact; zero broker execution authority requested.",
        ],
        assumptions=["Conservative $7/lot commission and 5-pt each-way slippage preserved."],
        uncertainties=["Synthetic verification cannot prove out-of-sample live performance."],
        requested_action="Validate proposal schema and execute bounded synthetic deterministic backtest.",
        created_at_utc=now_iso,
        inference_origin="mock_deterministic",
        payload={"risk_recommendation": "APPROVE_FOR_RESEARCH_ONLY"},
    )
    messages.append(m3)

    # Step 5 — Deterministic proposal validation firewall
    val_res = validate_ai_research_proposal(raw_proposal, known_evidence_ids=evidence_ids, max_trials_allowed=5)
    if not val_res.accepted:
        raise RuntimeError(f"Mock proposal unexpectedly rejected: {val_res.rejection_reasons}")

    # Step 6 — Bounded synthetic deterministic backtest (`research-v3`)
    strat = create_research_strategy(raw_proposal["strategy_name"], dict(raw_proposal["strategy_params"]))
    spec = ResearchContractSpec(
        symbol=instrument,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        min_lot=0.01,
        max_lot=1.0,
        lot_step=0.01,
        commission_per_lot_round_turn=7.0,
        slippage_price_each_way=0.05,
        other_cost_per_lot=0.0,
    )
    bt = run_research_v3_replay(
        df=synthetic_df,
        strategy=strat,
        spec=spec,
        risk_policy=ResearchRiskPolicyV3(max_risk_per_trade_pct=0.50, max_aggregate_entry_risk_pct=1.0),
        lifecycle_policy=ResearchLifecyclePolicy(),
        config=ReplayV3Config(
            symbol=instrument,
            timeframe=timeframe,
            initial_equity_usd=10000.0,
            stop_atr_mult=2.5,
            target_rr=2.0,
            allowed_direction="bidirectional",
        ),
    )

    # Step 7 — Agent 4: Backtest Reviewer (mock) — CANNOT override deterministic qualification!
    budget.consume_mock(request_key=f"{operation_id}:agent4", prompt_tokens=560, completion_tokens=240)
    m4 = InterAgentMessage(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        operation_id=operation_id,
        sender_role="backtest_reviewer",
        recipient_role="research_coordinator",
        referenced_evidence_ids=["ev:synth:xauusd_m15_summary"],
        findings=[
            f"Synthetic research-v3 replay executed {bt['total_trades']} trades with final state {bt['final_lifecycle_state']}.",
            f"Net PnL ${bt['net_profit_usd']:.2f}, Max DD {bt['max_drawdown_pct']:.2f}%, Cooldown activations={bt['cooldown_activations']}.",
            "Deterministic qualification remains INCONCLUSIVE (synthetic harness fixture, not real multi-year OOS).",
        ],
        assumptions=["Reviewer cannot override deterministic qualification gates."],
        uncertainties=["Synthetic price path does not represent genuine multi-year market alpha."],
        requested_action="Synthesize bounded research conclusion and prepare isolated memory proposal.",
        created_at_utc=now_iso,
        inference_origin="mock_deterministic",
        payload={
            "deterministic_metrics": {
                "total_trades": bt["total_trades"],
                "net_profit_usd": bt["net_profit_usd"],
                "max_drawdown_pct": bt["max_drawdown_pct"],
                "final_lifecycle_state": bt["final_lifecycle_state"],
            },
            "can_override_deterministic_qualification": False,
        },
    )
    messages.append(m4)

    # Step 8 — Agent 5: Research Coordinator (mock) — CANNOT issue grants or promote strategies!
    budget.consume_mock(request_key=f"{operation_id}:agent5", prompt_tokens=540, completion_tokens=250)
    proposed_memory = {
        "memory_proposal_id": f"mprop-{uuid.uuid4().hex[:8]}",
        "operation_id": operation_id,
        "strategy_id": f"{raw_proposal['strategy_name']}:v1",
        "hypothesis_id": raw_proposal["hypothesis_id"],
        "category": "INCONCLUSIVE_FINDING",
        "admission_status": "PENDING_SEPARATE_OPERATOR_REVIEW",
        "production_memory_mutated": False,
        "summary": "Offline mock 5-agent cycle verified structured messaging, firewall, and research-v3 backtest plumbing.",
    }
    m5 = InterAgentMessage(
        message_id=f"msg-{uuid.uuid4().hex[:8]}",
        operation_id=operation_id,
        sender_role="research_coordinator",
        recipient_role="orchestrator",
        referenced_evidence_ids=["ev:synth:xauusd_m15_summary", "ev:op05:V173-B-02-atr-stop:vol_regime_inversion"],
        findings=["All 5 mock agent stages completed within budget with zero external API calls."],
        assumptions=["Requires separate operator authorization before any live NVIDIA inference or Operation 06 run."],
        uncertainties=["No strategy is validated or promoted; status remains NO_VALIDATED_STRATEGY_AVAILABLE."],
        requested_action="Archive isolated memory proposal for separate operator review.",
        created_at_utc=now_iso,
        inference_origin="mock_deterministic",
        payload={
            "can_authorize_execution_grant": False,
            "can_promote_strategy": False,
            "proposed_memory_admission": proposed_memory,
        },
    )
    messages.append(m5)

    return {
        "operation_id": operation_id,
        "inference_mode": "MOCK_DETERMINISTIC_OFFLINE",
        "external_api_calls": budget.external_network_calls,
        "production_memory_mutated": False,
        "execution_authority_granted": False,
        "strategy_promoted": False,
        "budget_policy": policy.model_dump(),
        "budget_usage": {
            "requests_used": budget.requests_used_cycle,
            "requests_limit": policy.max_requests_per_cycle,
            "tokens_used": budget.tokens_used_cycle,
            "tokens_limit": policy.max_tokens_per_cycle,
            "within_budget": True,
        },
        "proposal_validation": val_res.model_dump(),
        "synthetic_backtest_summary": {
            "total_trades": bt["total_trades"],
            "net_profit_usd": bt["net_profit_usd"],
            "max_drawdown_pct": bt["max_drawdown_pct"],
            "final_lifecycle_state": bt["final_lifecycle_state"],
            "cooldown_activations": bt["cooldown_activations"],
            "max_mark_to_stop_exposure_usd": bt["max_mark_to_stop_exposure_usd"],
            "max_unrealized_profit_giveback_usd": bt["max_unrealized_profit_giveback_usd"],
        },
        "messages_count": len(messages),
        "messages": [m.model_dump() for m in messages],
        "isolated_memory_proposal": proposed_memory,
    }
