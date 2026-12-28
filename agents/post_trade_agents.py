"""Phase 7 & Phase 15 Five-Agent Post-Trade Review & Priority-Separated Budget Policy.

NON-NEGOTIABLE SAFETY RULES:
- LLM agents NEVER receive direct access to MT5 broker order functions or `DemoExecutionGateway`.
- Zero per-tick NVIDIA calls; AI runs only for bounded analytical research, post-trade reviews,
  periodic market analysis, and strategy proposals.
- External prompts NEVER contain broker credentials, raw account logins, passwords, or
  unrestricted raw trade exports.
- Shared API limits remain authoritative (`5/cycle`, `12,000/cycle`, `50/day`, `60,000/day`,
  `0 auto retries`, `1 concurrent external experiment`) and historical unresolved spend
  (`req-91a85419926a`, `4,162` tokens) is preserved untouched.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.journal import AntiOverreactionPolicy, TradeJournalEntry

ResearchPriorityLane = Literal[
    "completed_trade_review",
    "historical_research",
    "periodic_market_analysis",
    "strategy_proposal",
]

PRIORITY_ORDER: dict[ResearchPriorityLane, int] = {
    "completed_trade_review": 1,
    "historical_research": 2,
    "periodic_market_analysis": 3,
    "strategy_proposal": 4,
}

# Daily sub-budgets within the 50 req / 60,000 token shared ceiling so no single lane starves others
LANE_DAILY_REQUEST_CAPS: dict[ResearchPriorityLane, int] = {
    "completed_trade_review": 15,
    "historical_research": 20,
    "periodic_market_analysis": 5,
    "strategy_proposal": 10,
}

_FORBIDDEN_PROMPT_KEYS = re.compile(
    r"(password|passwd|secret|api_?key|token|login|account_number|raw_trades_export)",
    re.IGNORECASE,
)


class PostTradeAgentBrief(BaseModel):
    """Sanitized, bounded compact evidence brief for 5-agent post-trade review (no secrets/logins)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    journal_id: str
    symbol: str
    strategy_version: str
    record_class: str
    intended_direction: str
    planned_entry: float
    actual_entry: float | None
    slippage_price: float | None
    actual_exit: float
    gross_pnl: float
    net_pnl: float
    total_costs: float
    realized_r: float | None
    exit_reason: str
    manual_intervention: bool
    infrastructure_test_trade: bool = False
    failure_category: str | None
    failure_basis: str | None
    evidence_quality: str
    memory_eligible: bool
    holding_duration_seconds: float
    review_timestamp_utc: str


def build_sanitized_post_trade_brief(entry: TradeJournalEntry) -> PostTradeAgentBrief:
    """Distill a closed trade journal entry into a compact, secret-free agent brief."""
    if entry.after_exit is None:
        raise ValueError("Cannot build post-trade review brief for an unclosed trade.")
    ae = entry.after_exit
    dp = entry.during_position
    costs = abs(ae.spread_cost_cash) + abs(ae.commission_cash) + abs(ae.swap_financing_cash) + abs(ae.broker_fee_cash or 0.0)
    return PostTradeAgentBrief(
        journal_id=entry.journal_id,
        symbol=entry.symbol,
        strategy_version=entry.before_entry.strategy_version,
        record_class=entry.record_class.value,
        intended_direction=entry.before_entry.intended_direction,
        planned_entry=entry.before_entry.planned_entry,
        actual_entry=dp.actual_execution_price,
        slippage_price=dp.slippage_price,
        actual_exit=ae.actual_closing_price,
        gross_pnl=ae.gross_realized_pnl,
        net_pnl=ae.net_realized_pnl,
        total_costs=round(costs, 2),
        realized_r=ae.realized_r_multiple,
        exit_reason=ae.exit_reason.value,
        manual_intervention=ae.manual_intervention_status,
        infrastructure_test_trade=ae.infrastructure_test_trade,
        failure_category=ae.failure_category.value if ae.failure_category else None,
        failure_basis=ae.failure_classification_basis,
        evidence_quality=ae.evidence_quality,
        memory_eligible=entry.memory_eligible,
        holding_duration_seconds=ae.holding_duration_seconds,
        review_timestamp_utc=datetime.now(timezone.utc).isoformat(),
    )


def assert_prompt_payload_sanitized(payload: dict[str, Any]) -> None:
    """Ensure external NVIDIA prompts never contain credentials, logins, or raw dumps."""
    for key, val in payload.items():
        if _FORBIDDEN_PROMPT_KEYS.search(str(key)):
            raise ValueError(f"Blocked forbidden sensitive key [{key}] in external AI prompt payload.")
        if isinstance(val, dict):
            assert_prompt_payload_sanitized(val)
        elif isinstance(val, str) and ("nvapi-" in val or "Bearer " in val):
            raise ValueError("Blocked secret token pattern in external AI prompt payload.")


def run_deterministic_five_agent_post_trade_review(
    *,
    entry: TradeJournalEntry,
    closed_history: list[TradeJournalEntry],
    mtf_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute the deterministic 5-agent post-trade review (zero external inference calls).

    Produces role-separated, evidence-backed conclusions respecting deterministic risk authority,
    human intervention precedence, and anti-overreaction discipline.
    """
    brief = build_sanitized_post_trade_brief(entry)
    assert_prompt_payload_sanitized(brief.model_dump())

    proposal_gate = AntiOverreactionPolicy.evaluate_proposal_eligibility(
        closed_entries=closed_history,
        proposed_action="bounded_research_proposal",
    )

    slip_flag = brief.slippage_price is not None and abs(brief.slippage_price) > 0.25
    cost_inversion = brief.net_pnl <= 0 < brief.gross_pnl

    roles = {
        "market_analyst": {
            "agent": "Market Analyst",
            "provider": "local_deterministic",
            "broker_access": "none_prohibited",
            "summary": (
                f"Reviewed completed {brief.symbol} context for trade {brief.journal_id}. "
                f"MTF alignment: {(mtf_context or {}).get('multi_timeframe_alignment', 'not_supplied')}. "
                "Uncertainty reported honestly; single trade provides insufficient regime proof."
            ),
            "evidence_refs": [f"journal:{brief.journal_id}"],
        },
        "strategy_researcher": {
            "agent": "Strategy Researcher",
            "provider": "local_deterministic",
            "broker_access": "none_prohibited",
            "summary": (
                f"Strategy {brief.strategy_version} recorded exit_reason={brief.exit_reason}. "
                + (
                    "Infrastructure smoke-test trade — excluded from autonomous strategy performance and promotion."
                    if brief.infrastructure_test_trade
                    else (
                        "Manual human takeover detected — excluded from pure strategy rule evaluation."
                        if brief.manual_intervention
                        else (
                            "Eligible to open bounded historical comparison proposal."
                            if proposal_gate["allowed"]
                            else proposal_gate["reason"]
                        )
                    )
                )
            ),
            "can_auto_promote": False,
            "proposal_eligible": bool(
                proposal_gate["allowed"] and not brief.manual_intervention and not brief.infrastructure_test_trade
            ),
            "evidence_refs": [f"journal:{brief.journal_id}"],
        },
        "risk_analyst": {
            "agent": "Risk Analyst",
            "provider": "local_deterministic",
            "broker_access": "none_prohibited",
            "can_override_risk_engine": False,
            "summary": (
                f"Realized net={brief.net_pnl:+.2f}, costs={brief.total_costs:.2f}, realized_R={brief.realized_r}. "
                + ("Cost inversion detected (gross positive, net non-positive). " if cost_inversion else "")
                + (f"Notable entry slippage ({brief.slippage_price:+.4f}). " if slip_flag else "")
                + "Deterministic risk engine remains sole sizing and stop authority."
            ),
            "evidence_refs": [f"journal:{brief.journal_id}"],
        },
        "backtest_and_trade_reviewer": {
            "agent": "Backtest and Trade Reviewer",
            "provider": "local_deterministic",
            "broker_access": "none_prohibited",
            "execution_discrepancy_detected": bool(slip_flag or cost_inversion),
            "manual_intervention_attributed": brief.manual_intervention,
            "failure_category": brief.failure_category,
            "failure_basis": brief.failure_basis,
            "summary": (
                f"Planned entry {brief.planned_entry} vs actual {brief.actual_entry}; "
                f"exit {brief.actual_exit} ({brief.exit_reason}). "
                f"Failure classification: {brief.failure_category or 'none'} ({brief.failure_basis or 'n/a'})."
            ),
            "evidence_refs": [f"journal:{brief.journal_id}"],
        },
        "research_coordinator": {
            "agent": "Research Coordinator",
            "provider": "local_deterministic",
            "broker_access": "none_prohibited",
            "can_bypass_broker_auth": False,
            "can_modify_source_code": False,
            "can_unlock_holdout": False,
            "memory_admission_decision": "admit_verified" if brief.memory_eligible else "quarantine_ineligible",
            "memory_ineligibility_reasons": entry.memory_ineligibility_reasons,
            "summary": (
                f"Consolidated post-trade review for {brief.journal_id}. "
                f"Memory status: {'admit_verified' if brief.memory_eligible else 'quarantine_ineligible'}. "
                "Frozen active strategy remains untouched."
            ),
            "evidence_refs": [f"journal:{brief.journal_id}"],
        },
    }

    return {
        "review_at_utc": datetime.now(timezone.utc).isoformat(),
        "lane": "completed_trade_review",
        "priority": PRIORITY_ORDER["completed_trade_review"],
        "provider_mode": "local_deterministic",
        "external_requests_used": 0,
        "brief": brief.model_dump(),
        "agents": roles,
        "anti_overreaction_gate": proposal_gate,
    }
