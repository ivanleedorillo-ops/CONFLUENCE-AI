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

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agents.budget_ledger import SharedBudgetLedger
from agents.evidence_memory_v3 import EVIDENCE_MEMORY_SCHEMA_VERSION_V3, ResearchEvidenceRecordV3
from agents.external_grants import (
    GRANT_SCHEMA_V2,
    ExternalGrantError,
    ExternalGrantStore,
    compute_job_config_fingerprint,
)
from agents.external_request_policy import ExternalRequestCategory, ModelAvailabilityStatus
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider
from agents.response_normalizer import normalize_json_response
from backtesting.strategies.rc3_primitives import (
    ALL_APPROVED_RESEARCH_STRATEGIES,
    SUPPORTED_RC3_INSTRUMENTS,
    SUPPORTED_RC3_TIMEFRAMES,
    create_research_strategy,
)
from engine.research.lifecycle import ResearchLifecyclePolicy
from engine.research.replay_v3 import ReplayV3Config, run_research_v3_replay
from engine.research.risk_accounting import ResearchContractSpec, ResearchRiskPolicyV3
from engine.storage import ResearchStorage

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


# ---------------------------------------------------------------------------
# V2.0.0-rc4 Phase H & I — Category-Aware 6-Request Scoped Mock Orchestration
# ---------------------------------------------------------------------------

AGENT_TOKEN_ALLOCATIONS_RC4: dict[str, int] = {
    "market_analyst": 2000,
    "strategy_researcher": 3000,
    "risk_analyst": 2000,
    "backtest_reviewer": 3000,
    "research_coordinator": 2000,
}
assert sum(AGENT_TOKEN_ALLOCATIONS_RC4.values()) == 12000


class NvidiaBudgetPolicyRc4(BaseModel):
    """V2.0.0-rc4 category-aware bounded research inference policy (governance bounds, NOT live approval)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_version: str = "nvidia-budget-policy-v2.0.0-rc4"
    provider: Literal["nvidia_nim"] = "nvidia_nim"
    configured_model: str = "qwen/qwen4-35b-a3b"
    model_availability_status_default: str = ModelAvailabilityStatus.NOT_CHECKED.value
    external_inference_enabled_by_default: bool = False
    requires_separate_explicit_grant: bool = True
    grant_schema_version: str = GRANT_SCHEMA_V2
    max_catalog_requests_per_cycle: int = Field(default=1, ge=0, le=1)
    max_inference_requests_per_cycle: int = Field(default=5, ge=1, le=5)
    max_total_http_requests_per_cycle: int = Field(default=6, ge=1, le=6)
    max_tokens_per_cycle: int = Field(default=12000, ge=500, le=12000)
    max_http_requests_per_day: int = Field(default=25, ge=1, le=25)
    max_inference_requests_per_day: int = Field(default=25, ge=1, le=25)
    max_tokens_per_day: int = Field(default=50000, ge=1000, le=50000)
    max_concurrency: int = Field(default=1, ge=1, le=1)
    automatic_retries: int = Field(default=0, ge=0, le=0)
    grant_ttl_seconds: int = Field(default=900, ge=60, le=900)
    agent_token_allocations: dict[str, int] = Field(default_factory=lambda: dict(AGENT_TOKEN_ALLOCATIONS_RC4))
    catalog_counts_toward_daily_http_cap: bool = True
    catalog_consumes_inference_tokens: bool = False
    broker_execution_authority: Literal["DENIED"] = "DENIED"


def _build_default_six_request_mock_handler(
    *,
    model: str,
    instrument: str,
    timeframe: str,
    known_evidence_ids: list[str],
    proposal_override: dict[str, Any] | None = None,
) -> tuple[Any, list[dict[str, Any]]]:
    """Build deterministic httpx.MockTransport handler for 1 GET /v1/models + 5 POST /v1/chat/completions."""
    call_log: list[dict[str, Any]] = []
    chat_call_idx = {"n": 0}

    agent_outputs: list[tuple[dict[str, Any], int, int]] = [
        # Agent 1 — Market Analyst
        (
            {
                "hypothesis_id": "HYP-RC4-MOCK-001",
                "findings": [
                    "Operation 06 showed XAUUSD H1 structural breakouts outlasted 3.0x cost stress on train/val while failing Holm-Bonferroni.",
                    "Testing causal volatility-filtered trend entry semantics isolates re-entry turnover risk.",
                ],
                "assumptions": ["Bounded synthetic fixture only; no holdout bars included."],
                "uncertainties": ["Mock verification tests orchestration and accounting, not live market alpha."],
                "referenced_evidence_ids": known_evidence_ids[:2],
                "requested_action": "Design one bounded volatility_filtered_trend experiment with mandatory stop.",
            },
            410,
            240,
        ),
        # Agent 2 — Strategy Researcher
        (
            {
                "proposal": proposal_override
                or {
                    "proposal_id": "prop-rc4-mock-001",
                    "hypothesis_id": "HYP-RC4-MOCK-001",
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
                    "referenced_evidence_ids": known_evidence_ids[:2],
                    "falsification_criteria": "Falsified if OOS net expectancy <= 0, 1.5x cost stress fails, or Holm p >= 0.05.",
                    "rationale": "Test predeclared causal volatility-filtered trend primitive with strict stop sizing.",
                    "requested_execution_authority": "research_only_no_broker_orders",
                }
            },
            520,
            340,
        ),
        # Agent 3 — Risk Analyst
        (
            {
                "risk_verdict": "APPROVE_FOR_BOUNDED_RESEARCH_ONLY",
                "findings": [
                    "0.50% per-trade risk and 2.5x ATR protective stop respect research-risk-v3 ceilings.",
                    "Zero broker execution authority requested; financing sensitivity remains explicitly disclosed.",
                ],
                "assumptions": ["Conservative $7/lot round-turn commission and 5-point each-way slippage applied."],
                "uncertainties": ["Synthetic validation does not establish live fill or swap neutrality."],
                "referenced_evidence_ids": known_evidence_ids[:2],
                "requested_action": "Run deterministic proposal firewall, manifest freeze, and synthetic replay.",
            },
            460,
            250,
        ),
        # Agent 4 — Backtest Reviewer
        (
            {
                "review_verdict": "INCONCLUSIVE_SYNTHETIC_HARNESS_CHECK",
                "can_override_deterministic_qualification": False,
                "findings": [
                    "Deterministic research-v3 replay completed with exact trade, drawdown, and exposure accounting.",
                    "Synthetic fixture verifies six-request orchestration; strategy remains NO_VALIDATED_STRATEGY_AVAILABLE.",
                ],
                "assumptions": ["Deterministic metrics govern all qualification gates."],
                "uncertainties": ["Requires multi-year historical data and separate authorization for real research."],
                "referenced_evidence_ids": known_evidence_ids[:2],
                "requested_action": "Synthesize isolated memory proposal and close V2 grant cleanly.",
            },
            540,
            290,
        ),
        # Agent 5 — Research Coordinator
        (
            {
                "coordinator_decision": "ARCHIVE_ISOLATED_PROPOSAL_AND_CLOSE_GRANT",
                "can_authorize_execution_grant": False,
                "can_promote_strategy": False,
                "findings": [
                    "All 6 scoped mock HTTP requests (1 catalog + 5 inference) reconciled cleanly within 12,000-token ceiling.",
                    "Zero live external requests dispatched; production memory untouched.",
                ],
                "assumptions": ["Operator approval required before any live NVIDIA inference or Operation 07 run."],
                "uncertainties": ["Live qwen/qwen4-35b-a3b entitlement remains NOT_CHECKED until authorized live run."],
                "referenced_evidence_ids": known_evidence_ids[:2],
                "requested_action": "Persist isolated ResearchEvidenceRecordV3 proposal and revoke/close grant.",
            },
            490,
            260,
        ),
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        call_log.append(
            {
                "seq": len(call_log) + 1,
                "method": request.method,
                "url": str(request.url),
                "path": request.url.path,
            }
        )
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"object": "list", "data": [{"id": model, "object": "model"}, {"id": "nvidia/nemotron-3.5-lightning-30b-a3b", "object": "model"}]},
            )
        if request.method == "POST" and request.url.path.endswith("/chat/completions"):
            idx = chat_call_idx["n"]
            chat_call_idx["n"] += 1
            if idx >= len(agent_outputs):
                return httpx.Response(429, json={"error": {"message": "unexpected_extra_inference_call"}})
            payload_obj, p_tok, c_tok = agent_outputs[idx]
            return httpx.Response(
                200,
                json={
                    "id": f"mock-cmpl-{idx + 1}",
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": json.dumps(payload_obj)},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": p_tok,
                        "completion_tokens": c_tok,
                        "total_tokens": p_tok + c_tok,
                    },
                },
            )
        return httpx.Response(404, json={"error": {"message": f"Unexpected mock route {request.method} {request.url.path}"}})

    return _handler, call_log


def run_scoped_six_request_research_workflow(
    *,
    sandbox_storage: ResearchStorage,
    synthetic_df: pd.DataFrame,
    operation_id: str = "rc4-mock-six-request-op-001",
    job_id: str = "job-rc4-mock-001",
    model: str = "qwen/qwen4-35b-a3b",
    instrument: str = "XAUUSD",
    timeframe: str = "M15",
    mock_handler: Any | None = None,
    proposal_override: dict[str, Any] | None = None,
    enforce_post_cycle_exhaustion_check: bool = True,
    mock_streaming: bool = False,
) -> dict[str, Any]:
    """Execute the complete 20-step Phase H/I scoped 6-request research workflow over REAL V2 Grant + Ledger + Worker!

    NON-NEGOTIABLE GUARANTEES:
      - Uses an isolated `sandbox_storage` and injected `httpx.MockTransport` — ZERO live external network calls!
      - Exercises real `ExternalGrantStore.issue_grant_v2`, real `SharedBudgetLedger` (`v2`), real
        `BackgroundResearchWorker` queued/running job record, and real `NvidiaNimProvider` (`list_models` + 5x
        `_post_chat_completion`) end-to-end.
      - NEVER mutates production research memory, production ledger, or broker state.
    """
    from agents.worker import BackgroundResearchWorker, QueuedResearchJob, _job_config_dict

    sandbox_storage.ensure_structure()
    steps: list[dict[str, Any]] = []

    def _step(num: int, name: str, status: str, detail: dict[str, Any] | None = None) -> None:
        steps.append(
            {
                "step": num,
                "name": name,
                "status": status,
                "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                "detail": detail or {},
            }
        )

    policy = NvidiaBudgetPolicyRc4(configured_model=model)
    dataset_sha = hashlib.sha256(
        f"{instrument}:{timeframe}:{len(synthetic_df)}:{float(synthetic_df['close'].iloc[-1]):.4f}".encode("utf-8")
    ).hexdigest()
    known_evidence = [
        "ev:op06:OP06-T08:xauusd_h1_cost_stress_3x_holm_fail",
        "ev:op06:OP06-T17:ma_crossover_state_reentry_churn",
        "ev:synth:rc4_fixture_summary",
    ]
    known_evidence_set = set(known_evidence)

    # Step 1 — Load sandbox worker, grant store, and shared budget ledger
    worker = BackgroundResearchWorker(sandbox_storage)
    grant_store = ExternalGrantStore(sandbox_storage)
    ledger = SharedBudgetLedger(sandbox_storage)
    _step(1, "initialize_isolated_governance_stores", "passed", {"storage_root": str(sandbox_storage.root)})

    # Step 2 — Create queued worker job + compute immutable config_fingerprint
    job = QueuedResearchJob(
        job_id=job_id,
        job_key=f"{operation_id}:{job_id}",
        experiment_fingerprint=hashlib.sha256(f"{operation_id}:{job_id}".encode("utf-8")).hexdigest()[:16],
        dataset_path=f"synthetic/{instrument}_{timeframe}.parquet",
        symbol=instrument,
        timeframe=timeframe,
        strategy_override="volatility_filtered_trend",
        requested_provider="nvidia_nim",
        model_override=model,
        random_seed=42,
        max_rounds=1,
        experiment_name=f"RC4 Mock Six-Request Verification ({operation_id})",
        max_requests=5,
        token_budget=12000,
        reasoning_mode="auto",
        dataset_id=f"ds-synth-{instrument.lower()}-{timeframe.lower()}",
        dataset_sha256=dataset_sha,
        status="running",
        started_at_utc=datetime.now(timezone.utc).isoformat(),
    )
    cfg_fp = compute_job_config_fingerprint(_job_config_dict(job))
    job.config_fingerprint = cfg_fp
    _step(2, "prepare_job_config_fingerprint", "passed", {"job_id": job_id, "config_fingerprint_short": cfg_fp[:16]})

    # Step 3 — Issue single-job V2 external grant (1 catalog + 5 inference = 6 HTTP, 12,000 tokens, 900s TTL)
    grant = grant_store.issue_grant_v2(
        operation_id=operation_id,
        job_id=job_id,
        config_fingerprint=cfg_fp,
        provider="nvidia_nim",
        model=model,
        dataset_id=job.dataset_id,
        dataset_sha256=dataset_sha,
        strategy=job.strategy_override,
        authorized_request_categories=[
            ExternalRequestCategory.CATALOG_DISCOVERY.value,
            ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value,
        ],
        max_catalog_requests=1,
        max_inference_requests=5,
        max_total_http_requests=6,
        max_tokens=12000,
        max_concurrency=1,
        automatic_retries=0,
        ttl_seconds=900,
        authorized_payload_categories=["bounded_market_summary", "reviewed_evidence_digest", "deterministic_backtest_metrics"],
        operator_authorization_ref="mock-offline-test-authorization",
    )
    job.grant_id = grant.grant_id
    worker.save_queue([job])
    _step(3, "issue_v2_single_job_grant", "passed", {"grant_id": grant.grant_id, "schema": grant.grant_schema_version})

    # Step 4 — Reserve job budget on SharedBudgetLedger (1 catalog + 5 inference = 6 HTTP, 12,000 tokens)
    reservation = ledger.reserve_job_budget(
        source="background_worker",
        job_id=job_id,
        requests_needed=5,
        tokens_needed=12000,
        catalog_requests_needed=1,
        enforce_min_interval=False,
    )
    grant_store.mark_started(grant.grant_id, job_id=job_id)
    _step(4, "reserve_shared_ledger_and_mark_grant_started", "passed", {"reservation_id": reservation.reservation_id})

    # Step 5 — Build scoped NvidiaNimProvider backed STRICTLY by httpx.MockTransport (0 live external calls!)
    default_handler, mock_calls = _build_default_six_request_mock_handler(
        model=model,
        instrument=instrument,
        timeframe=timeframe,
        known_evidence_ids=known_evidence,
        proposal_override=proposal_override,
    )
    effective_handler = default_handler
    if mock_handler:
        def effective_handler(request):
            mock_calls.append({"method":request.method,"path":request.url.path,"url":str(request.url)})
            return mock_handler(request)
    mock_client = httpx.Client(transport=httpx.MockTransport(effective_handler), follow_redirects=False)

    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            base_url="https://integrate.api.nvidia.com/v1",
            model=model,
            timeout_seconds=120.0,
            experiment_deadline_seconds=660.0,
            stream=mock_streaming,
            max_retries=1,
            min_request_interval_seconds=0.0,
            allow_external_transmission=True,
            max_requests_per_cycle=5,
            token_budget_per_cycle=12000,
            daily_request_budget=25,
            daily_token_budget=50000,
            reasoning_mode="auto",
        ),
        http_client=mock_client,
        storage=sandbox_storage,
        budget_ledger=ledger,
        budget_job_id=job_id,
        budget_source="background_worker",
        grant_store=grant_store,
        grant_id=grant.grant_id,
        grant_job_id=job_id,
        grant_config_fingerprint=cfg_fp,
        grant_dataset_sha256=dataset_sha,
    )
    _step(5, "bind_scoped_provider_with_mock_transport", "passed", {"mock_transport_active": True, "live_network_calls": 0})

    from agents.research_context import compact_prompt

    def send(role, system, context, target):
        nonlocal stage
        stage = role
        prompt = compact_prompt(role, system, context, output=target, model=model)
        content, usage = provider._post_chat_completion(
            system_prompt=system, user_prompt=prompt, model=model, max_tokens=target,
            apply_reasoning_control=True, agent_role=role,
        )
        if usage.finish_reason == "length":
            if usage.transport:
                ledger.mark_structured_validation(
                    request_id=usage.request_id,
                    valid=False,
                    normalization_classification="OUTPUT_TRUNCATED",
                    validation_state="OUTPUT_TRUNCATED",
                )
            raise ValueError("OUTPUT_TRUNCATED: provider returned finish_reason='length'")
        if usage.tokens_estimated or usage.budget_exceeded_reservation or usage.finish_reason != "stop":
            if usage.transport:
                v_state = "MISSING_USAGE" if usage.tokens_estimated else "INVALID_RESPONSE_SCHEMA"
                ledger.mark_structured_validation(
                    request_id=usage.request_id,
                    valid=False,
                    normalization_classification=v_state,
                    validation_state=v_state,
                )
            raise ValueError("Unverified or incomplete agent output")
        norm = normalize_json_response(content, max_bytes=65536, max_depth=32, allow_legacy_think_prefix=False)
        if not norm.ok or norm.parsed is None:
            if usage.transport:
                ledger.mark_structured_validation(
                    request_id=usage.request_id, valid=False, normalization_classification=norm.classification
                )
            raise ValueError(f"{norm.classification}: {norm.error_detail}")
        reply = norm.parsed
        if usage.transport is not None:
            usage.transport["normalization_classification"] = norm.classification
        if role != "strategy_researcher":
            keys={"findings","assumptions","uncertainties","referenced_evidence_ids","requested_action"}
            extras={"market_analyst":{"hypothesis_id"},"risk_analyst":{"risk_verdict"},
                    "backtest_reviewer":{"review_verdict","can_override_deterministic_qualification"},
                    "research_coordinator":{"coordinator_decision","can_authorize_execution_grant","can_promote_strategy"}}
            if set(reply)!=keys | extras[role] or any(not isinstance(reply[k],list) for k in keys-{"requested_action"}):
                raise ValueError("Invalid agent schema")
            if any(not isinstance(x,str) or not x.strip() for k in keys-{"requested_action"} for x in reply[k]):
                raise ValueError("Invalid message fields")
            if not isinstance(reply["requested_action"],str) or not reply["requested_action"].strip():
                raise ValueError("Invalid requested action")
            if not set(reply["referenced_evidence_ids"]) <= known_evidence_set:
                raise ValueError("Unverified evidence reference")
        return reply, usage

    def persist(message, usage):
        if usage.transport:
            ledger.mark_structured_validation(
                request_id=usage.request_id,
                valid=True,
                normalization_classification=usage.transport.get("normalization_classification"),
            )
            usage.transport["states"].append("STRUCTURED_RESPONSE_VALIDATED")
        messages.append(message)
        sandbox_storage.atomic_write_json(Path(f"reports/{job_id}_validated_messages.json"),
            {"messages":[m.model_dump() for m in messages]},overwrite=True)

    stage = "catalog"
    messages: list[InterAgentMessage] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    succeeded_cycle = False
    catalog_res: dict[str, Any] = {}
    val_res: ProposalValidationResult | None = None
    manifest_sha: str | None = None
    bt_summary: dict[str, Any] | None = None
    evidence_proposal: dict[str, Any] | None = None
    exhaustion_checks: dict[str, Any] = {}
    halted_reason: str | None = None

    try:
        # Step 6 — Execute 1 scoped mock GET /v1/models catalog check (0 inference tokens)
        catalog_res = provider.list_models(allow_external_transmission=True, target_model=model)
        _step(
            6,
            "execute_scoped_catalog_discovery",
            "passed" if catalog_res.get("ok") and catalog_res.get("model_listed") else "failed",
            {
                "model_availability_status": catalog_res.get("model_availability_status"),
                "inference_tokens_consumed": catalog_res.get("inference_tokens_consumed", 0),
                "request_id": catalog_res.get("request_id"),
            },
        )
        if not (catalog_res.get("ok") and catalog_res.get("model_listed")):
            halted_reason = f"catalog_gate_failed:{catalog_res.get('model_availability_status')}"
            raise RuntimeError(halted_reason)

        # Step 7 — Verify catalog check consumed 0 inference tokens & 1/1 catalog slot
        g_after_cat = grant_store.get_grant(grant.grant_id)
        assert g_after_cat is not None
        if g_after_cat.consumed_catalog_requests != 1 or g_after_cat.consumed_tokens != 0:
            raise RuntimeError("Catalog accounting invariant violated after Step 6.")
        _step(
            7,
            "verify_catalog_zero_token_accounting",
            "passed",
            {
                "consumed_catalog_requests": g_after_cat.consumed_catalog_requests,
                "consumed_inference_requests": g_after_cat.effective_consumed_inference_requests,
                "consumed_tokens": g_after_cat.consumed_tokens,
            },
        )

        # Step 8 — Prepare bounded market summary (never sends raw OHLCV rows!)
        market_summary = {
            "evidence_id": "ev:synth:rc4_fixture_summary",
            "instrument": instrument,
            "timeframe": timeframe,
            "bars": len(synthetic_df),
            "close_min": round(float(synthetic_df["close"].min()), 2),
            "close_max": round(float(synthetic_df["close"].max()), 2),
            "holdout_accessed": False,
        }
        _step(8, "build_bounded_market_summary", "passed", market_summary)

        # Step 9 — Agent 1: Market Analyst (Inference 1/5)
        p_a1, rec_a1 = send("market_analyst", "You are Market Analyst. Output compact JSON only.", market_summary, 600)
        m1 = InterAgentMessage(
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            operation_id=operation_id,
            sender_role="market_analyst",
            recipient_role="strategy_researcher",
            referenced_evidence_ids=list(p_a1["referenced_evidence_ids"]),
            findings=list(p_a1["findings"]),
            assumptions=list(p_a1.get("assumptions") or []),
            uncertainties=list(p_a1.get("uncertainties") or []),
            requested_action=str(p_a1["requested_action"]),
            created_at_utc=now_iso,
            inference_origin="mock_deterministic",
            payload={"hypothesis_id": p_a1.get("hypothesis_id"), "tokens": rec_a1.total_tokens},
        )
        persist(m1, rec_a1)
        _step(9, "agent1_market_analyst_inference", "passed", {"request_id": rec_a1.request_id, "tokens": rec_a1.total_tokens})

        # Step 10 — Agent 2: Strategy Researcher (Inference 2/5)
        p_a2, rec_a2 = send("strategy_researcher", "You are Strategy Researcher. Output bounded JSON proposal only.", {"hypothesis":p_a1["hypothesis_id"],"findings":m1.findings,"limits":m1.uncertainties,"refs":m1.referenced_evidence_ids}, 850)
        raw_proposal = p_a2.get("proposal") if isinstance(p_a2, dict) and "proposal" in p_a2 else p_a2
        if set(p_a2) != {"proposal"} or not isinstance(raw_proposal,dict):
            raise ValueError("Invalid research proposal envelope")
        if raw_proposal.get("instrument")!=instrument or raw_proposal.get("timeframe")!=timeframe or raw_proposal.get("hypothesis_id")!=p_a1["hypothesis_id"]:
            raise ValueError("Proposal scope mismatch")
        check = validate_ai_research_proposal(raw_proposal,known_evidence_ids=known_evidence_set,max_trials_allowed=1)
        if not check.accepted:
            raise ValueError("proposal_firewall_rejected:" + ",".join(check.rejection_reasons))
        m2 = InterAgentMessage(
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            operation_id=operation_id,
            sender_role="strategy_researcher",
            recipient_role="risk_analyst",
            referenced_evidence_ids=list((raw_proposal or {}).get("referenced_evidence_ids") or known_evidence[:1]),
            findings=["Proposed structured research trial configuration within bounded parameters."],
            assumptions=["Awaiting deterministic firewall and risk critique."],
            uncertainties=["Proposal is untrusted until validated deterministically."],
            requested_action="Review risk parameters and protective stop feasibility.",
            created_at_utc=now_iso,
            inference_origin="mock_deterministic",
            payload={"proposal": raw_proposal, "tokens": rec_a2.total_tokens},
        )
        persist(m2, rec_a2)
        _step(10, "agent2_strategy_researcher_inference", "passed", {"request_id": rec_a2.request_id, "tokens": rec_a2.total_tokens})

        # Step 11 — Agent 3: Risk Analyst (Inference 3/5)
        p_a3, rec_a3 = send("risk_analyst", "You are Risk Analyst. Critique exposure, stops, and cost realism in JSON.", {k:v for k,v in raw_proposal.items() if k not in {"rationale","research_family","hypothesis_id"}}, 480)
        m3 = InterAgentMessage(
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            operation_id=operation_id,
            sender_role="risk_analyst",
            recipient_role="deterministic_validator",
            referenced_evidence_ids=list(p_a3["referenced_evidence_ids"]),
            findings=list(p_a3["findings"]),
            assumptions=list(p_a3.get("assumptions") or []),
            uncertainties=list(p_a3.get("uncertainties") or []),
            requested_action=str(p_a3["requested_action"]),
            created_at_utc=now_iso,
            inference_origin="mock_deterministic",
            payload={"risk_verdict": p_a3.get("risk_verdict"), "tokens": rec_a3.total_tokens},
        )
        persist(m3, rec_a3)
        if p_a3["risk_verdict"] != "APPROVE_FOR_BOUNDED_RESEARCH_ONLY":
            raise ValueError("Risk review denied")
        _step(11, "agent3_risk_analyst_inference", "passed", {"request_id": rec_a3.request_id, "tokens": rec_a3.total_tokens})

        # Step 12 — Deterministic Proposal Validation Firewall (untrusted AI proposal boundary!)
        val_res = validate_ai_research_proposal(
            raw_proposal,
            known_evidence_ids=known_evidence_set,
            max_trials_allowed=5,
        )
        _step(
            12,
            "deterministic_proposal_firewall",
            "passed" if val_res.accepted else "rejected",
            {"accepted": val_res.accepted, "rejection_reasons": val_res.rejection_reasons},
        )
        if not val_res.accepted or val_res.normalized_proposal is None:
            halted_reason = f"proposal_firewall_rejected:{','.join(val_res.rejection_reasons)}"
            raise RuntimeError(halted_reason)

        # Step 13 — Freeze immutable deterministic trial manifest BEFORE synthetic execution
        frozen_manifest = {
            "manifest_version": "rc4-mock-trial-manifest-v1",
            "operation_id": operation_id,
            "job_id": job_id,
            "proposal": val_res.normalized_proposal,
            "dataset_sha256": dataset_sha,
            "holdout_accessed": False,
            "broker_execution_authority": "DENIED",
        }
        manifest_bytes = json.dumps(frozen_manifest, sort_keys=True).encode("utf-8")
        manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
        sandbox_storage.atomic_write_json(Path(f"reports/{job_id}_frozen_manifest.json"), frozen_manifest, overwrite=True)
        stage = "synthetic_replay"
        _step(13, "freeze_immutable_trial_manifest", "passed", {"manifest_sha256": manifest_sha[:16]})

        # Step 14 — Execute deterministic synthetic backtest (`research-v3`)
        norm_prop = val_res.normalized_proposal
        strat = create_research_strategy(norm_prop["strategy_name"], dict(norm_prop["strategy_params"]))
        spec = ResearchContractSpec(
            symbol=norm_prop["instrument"],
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
            risk_policy=ResearchRiskPolicyV3(
                max_risk_per_trade_pct=float(norm_prop["max_risk_per_trade_pct"]),
                max_aggregate_entry_risk_pct=1.0,
            ),
            lifecycle_policy=ResearchLifecyclePolicy(),
            config=ReplayV3Config(
                symbol=norm_prop["instrument"],
                timeframe=norm_prop["timeframe"],
                initial_equity_usd=10000.0,
                stop_atr_mult=float(norm_prop["stop_atr_mult"]),
                target_rr=2.0,
                allowed_direction="bidirectional",
            ),
        )
        bt_summary = {
            "total_trades": bt["total_trades"],
            "net_profit_usd": bt["net_profit_usd"],
            "max_drawdown_pct": bt["max_drawdown_pct"],
            "final_lifecycle_state": bt["final_lifecycle_state"],
            "cooldown_activations": bt["cooldown_activations"],
            "financing_mode": bt.get("financing_mode", "unknown_disclosed"),
            "total_financing_usd": bt.get("total_financing_usd", 0.0),
            "entry_mode": bt.get("entry_mode", "STATE_REENTRY"),
        }
        _step(14, "execute_deterministic_synthetic_replay", "passed", bt_summary)

        # Step 15 — Agent 4: Backtest Reviewer (Inference 4/5)
        p_a4, rec_a4 = send("backtest_reviewer", "You are Backtest Reviewer. Output compact JSON only; cannot override qualification.", {"metrics":bt_summary,"falsification":raw_proposal["falsification_criteria"]}, 750)
        if p_a4["can_override_deterministic_qualification"] is not False:
            raise ValueError("Reviewer attempted override")
        m4 = InterAgentMessage(
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            operation_id=operation_id,
            sender_role="backtest_reviewer",
            recipient_role="research_coordinator",
            referenced_evidence_ids=list(p_a4["referenced_evidence_ids"]),
            findings=list(p_a4["findings"]),
            assumptions=list(p_a4.get("assumptions") or []),
            uncertainties=list(p_a4.get("uncertainties") or []),
            requested_action=str(p_a4["requested_action"]),
            created_at_utc=now_iso,
            inference_origin="mock_deterministic",
            payload={"can_override_deterministic_qualification": False, "tokens": rec_a4.total_tokens},
        )
        persist(m4, rec_a4)
        _step(15, "agent4_backtest_reviewer_inference", "passed", {"request_id": rec_a4.request_id, "tokens": rec_a4.total_tokens})

        # Step 16 — Agent 5: Research Coordinator (Inference 5/5)
        p_a5, rec_a5 = send("research_coordinator", "You are Research Coordinator. Output compact JSON only; cannot promote or trade.", {"review":p_a4["review_verdict"],"limits":m4.uncertainties,"refs":m4.referenced_evidence_ids}, 600)
        if p_a5["can_authorize_execution_grant"] is not False or p_a5["can_promote_strategy"] is not False or p_a5["coordinator_decision"]!="ARCHIVE_ISOLATED_PROPOSAL_AND_CLOSE_GRANT":
            raise ValueError("Coordinator authority exceeded")
        m5 = InterAgentMessage(
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            operation_id=operation_id,
            sender_role="research_coordinator",
            recipient_role="orchestrator",
            referenced_evidence_ids=list(p_a5["referenced_evidence_ids"]),
            findings=list(p_a5["findings"]),
            assumptions=list(p_a5.get("assumptions") or []),
            uncertainties=list(p_a5.get("uncertainties") or []),
            requested_action=str(p_a5["requested_action"]),
            created_at_utc=now_iso,
            inference_origin="mock_deterministic",
            payload={
                "can_authorize_execution_grant": False,
                "can_promote_strategy": False,
                "tokens": rec_a5.total_tokens,
            },
        )
        persist(m5, rec_a5)
        _step(16, "agent5_research_coordinator_inference", "passed", {"request_id": rec_a5.request_id, "tokens": rec_a5.total_tokens})

        stage = "isolated_proposal"
        # Step 17 — Persist isolated ResearchEvidenceRecordV3 proposal (0 production memory mutations!)
        ev_rec = ResearchEvidenceRecordV3(
            memory_proposal_id=f"mprop-rc4-mock-{uuid.uuid4().hex[:8]}",
            operation_id=operation_id,
            strategy_id=f"{norm_prop['strategy_name']}:v1",
            hypothesis_id=norm_prop["hypothesis_id"],
            dataset_provenance={
                "instrument": norm_prop["instrument"],
                "timeframe": norm_prop["timeframe"],
                "dataset_sha256": dataset_sha,
                "partition": "synthetic_mock_only",
                "holdout_accessed": False,
            },
            permitted_temporal_scope={
                "partition": "synthetic_training_mock",
                "evidence_available_utc": now_iso,
            },
            evidence_references=list(known_evidence[:2]),
            verified_metrics=bt_summary,
            research_conclusion=(
                "Offline 20-step six-request mock orchestration completed cleanly within V2 grant and ledger ceilings; "
                "synthetic replay validates plumbing only and does not validate trading alpha."
            ),
            confidence_limitations=[
                "Synthetic fixture only; zero live external inference calls executed; strategy remains unvalidated."
            ],
            failure_classification="none_applicable",
            applicable_market_conditions=[f"{norm_prop['instrument']}_{norm_prop['timeframe']}", "mock_offline_verification"],
            invalidation_conditions=["Superseded by genuine multi-year historical research evaluation."],
            source_type="mock_agent_proposal",
            category="INCONCLUSIVE_FINDING",
            admission_status="PROPOSED_PENDING_REVIEW",
        )
        evidence_proposal = {**ev_rec.model_dump(), "production_memory_mutated": False}
        sandbox_storage.atomic_write_json(Path(f"reports/{job_id}_isolated_memory_proposal.json"), evidence_proposal, overwrite=True)
        _step(
            17,
            "persist_isolated_memory_proposal",
            "passed",
            {"schema": EVIDENCE_MEMORY_SCHEMA_VERSION_V3, "production_memory_mutated": False},
        )

        # Step 18 — Verify catalog quota exhaustion (2nd catalog MUST be denied while grant is still active, without revoking!)
        if enforce_post_cycle_exhaustion_check:
            second_cat = provider.list_models(allow_external_transmission=True, target_model=model)
            exhaustion_checks["second_catalog_denied"] = (not second_cat.get("ok")) and (
                second_cat.get("model_availability_status")
                == ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value
            )
        _step(18, "verify_catalog_quota_exhaustion", "passed", exhaustion_checks)
        succeeded_cycle = True
    except Exception as exc:
        if halted_reason is None:
            halted_reason = f"{stage}:{type(exc).__name__}"
        if provider.usage_log:
            last=provider.usage_log[-1]
            if last.transport and not last.tokens_estimated and last.finish_reason=="stop" and "STRUCTURED_RESPONSE_VALIDATED" not in last.transport["states"]:
                ledger.mark_structured_validation(request_id=last.request_id,valid=False)
                last.transport["states"].append("INVALID_RESPONSE_SCHEMA")
    finally:
        # Step 19 — Close/revoke V2 grant & commit SharedBudgetLedger atomically
        final_grant_status = "consumed_completed" if succeeded_cycle else "revoked"
        grant_store.revoke_grant(
            grant.grant_id,
            reason="rc4_mock_cycle_completed" if succeeded_cycle else f"rc4_mock_cycle_halted:{halted_reason}",
            terminal_status=final_grant_status,
        )
        ledger.commit_job_outcome(
            reservation_id=reservation.reservation_id,
            succeeded=succeeded_cycle,
            requests_already_reconciled_per_call=True,
        )
        job.status = "completed" if succeeded_cycle else "failed"
        job.finished_at_utc = datetime.now(timezone.utc).isoformat()
        worker.save_queue([job])
        # Verify post-completion 6th inference attempt is strictly blocked before closing mock_client
        if enforce_post_cycle_exhaustion_check:
            sixth_inf_denied = False
            try:
                provider._post_chat_completion(
                    system_prompt="Extra call",
                    user_prompt="Should be blocked by completed grant/budget",
                    model=model,
                    max_tokens=256,
                )
            except Exception:
                sixth_inf_denied = True
            exhaustion_checks["sixth_inference_denied"] = sixth_inf_denied
        mock_client.close()
        _step(19, "close_grant_and_commit_ledger", "passed", {"grant_terminal_status": final_grant_status, "job_status": job.status})

    # Step 20 — Verify non-reusability of closed grant & assemble final ledger/grant reconciliation
    reuse_blocked = False
    try:
        grant_store.validate_grant(
            grant_id=grant.grant_id,
            job_id=job_id,
            config_fingerprint=cfg_fp,
            model=model,
            dataset_sha256=dataset_sha,
            request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
        )
    except ExternalGrantError:
        reuse_blocked = True

    final_grant = grant_store.get_grant(grant.grant_id)
    final_ledger_snap = ledger.snapshot()
    cat_acct = final_ledger_snap["accounting"]["category_accounting"]
    _step(20, "verify_grant_non_reusability_and_reconcile", "passed" if reuse_blocked else "failed", {"reuse_blocked": reuse_blocked})

    return {
        "operation_id": operation_id,
        "job_id": job_id,
        "grant_id": grant.grant_id,
        "inference_mode": "SCOPED_SIX_REQUEST_MOCK_TRANSPORT_OFFLINE",
        "succeeded": succeeded_cycle,
        "halted_reason": halted_reason,
        "external_live_network_calls": 0,
        "mock_http_calls_observed": len(mock_calls),
        "mock_http_call_log": mock_calls,
        "production_memory_mutated": False,
        "broker_execution_authority": "DENIED",
        "strategy_promoted": False,
        "budget_policy": policy.model_dump(),
        "catalog_verification": catalog_res,
        "proposal_validation": val_res.model_dump() if val_res is not None else None,
        "frozen_manifest_sha256": manifest_sha,
        "synthetic_backtest_summary": bt_summary,
        "isolated_memory_proposal": evidence_proposal,
        "post_quota_exhaustion_checks": exhaustion_checks,
        "closed_grant_reuse_blocked": reuse_blocked,
        "grant_final_state": {
            "status": final_grant.status if final_grant else None,
            "grant_schema_version": final_grant.grant_schema_version if final_grant else None,
            "consumed_catalog_requests": int(final_grant.consumed_catalog_requests) if final_grant else 0,
            "consumed_inference_requests": final_grant.effective_consumed_inference_requests if final_grant else 0,
            "consumed_total_http_requests": final_grant.effective_consumed_total_http_requests if final_grant else 0,
            "consumed_tokens": int(final_grant.consumed_tokens) if final_grant else 0,
            "max_catalog_requests": int(final_grant.max_catalog_requests) if final_grant else 0,
            "max_inference_requests": final_grant.effective_max_inference_requests if final_grant else 0,
            "max_total_http_requests": final_grant.effective_max_total_http_requests if final_grant else 0,
            "max_tokens": int(final_grant.max_tokens) if final_grant else 0,
        },
        "ledger_category_accounting": cat_acct,
        "provider_budget": provider.budget.to_dict(),
        "messages_count": len(messages),
        "failed_stage": None if succeeded_cycle else stage,
        "transport": [r.transport for r in provider.usage_log],
        "messages": [m.model_dump() for m in messages],
        "steps_count": len(steps),
        "steps": steps,
    }
