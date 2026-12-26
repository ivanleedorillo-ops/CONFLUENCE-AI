"""V1.5.2 Deterministic Cycle-Wide Adaptive Token Budget Planner.

NON-NEGOTIABLE BUDGET & SAFETY INVARIANTS:
  - Retains the hard cycle token budget (default 12,000) and never increases it automatically.
  - Plans agent-level token allocations deterministically BEFORE the first external request.
  - Protects downstream Research Coordinator minimum capacity so early agents cannot starve Agent 5
    without an explicit fail-closed `budget_exhausted` decision.
  - Never reserves the entire remaining cycle budget independently for each agent.
  - After every completed request, reconciles authoritative provider usage, releases unused reserved
    capacity, and adaptively recalculates completion allowances for remaining agents.
  - Explicitly distinguishes character-based input estimates from authoritative provider token counts.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

AGENT_SEQUENCE: tuple[str, ...] = (
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
)


@dataclass(frozen=True)
class AgentBudgetTarget:
    """Provisional per-agent engineering budget targets (NOT measured provider token counts)."""

    role: str
    target_input_tokens: int
    target_completion_tokens: int
    default_max_completion_tokens: int
    min_completion_tokens: int = 256

    @property
    def target_total_tokens(self) -> int:
        return self.target_input_tokens + self.target_completion_tokens

    @property
    def min_viable_tokens(self) -> int:
        return self.target_input_tokens + self.min_completion_tokens


# Section 9 provisional engineering targets (Total: 6,300 input + 2,900 completion = 9,200; 2,800 nominal margin under 12,000)
DEFAULT_AGENT_BUDGET_TARGETS: dict[str, AgentBudgetTarget] = {
    "market_analyst": AgentBudgetTarget(
        role="market_analyst",
        target_input_tokens=1200,
        target_completion_tokens=600,
        default_max_completion_tokens=800,
        min_completion_tokens=256,
    ),
    "strategy_researcher": AgentBudgetTarget(
        role="strategy_researcher",
        target_input_tokens=1000,
        target_completion_tokens=500,
        default_max_completion_tokens=700,
        min_completion_tokens=256,
    ),
    "risk_analyst": AgentBudgetTarget(
        role="risk_analyst",
        target_input_tokens=1200,
        target_completion_tokens=500,
        default_max_completion_tokens=700,
        min_completion_tokens=256,
    ),
    "backtest_reviewer": AgentBudgetTarget(
        role="backtest_reviewer",
        target_input_tokens=1500,
        target_completion_tokens=700,
        default_max_completion_tokens=950,
        min_completion_tokens=256,
    ),
    "research_coordinator": AgentBudgetTarget(
        role="research_coordinator",
        target_input_tokens=1400,
        target_completion_tokens=600,
        default_max_completion_tokens=900,
        min_completion_tokens=256,
    ),
}

NOMINAL_TARGET_INPUT_TOTAL = sum(t.target_input_tokens for t in DEFAULT_AGENT_BUDGET_TARGETS.values())
NOMINAL_TARGET_COMPLETION_TOTAL = sum(t.target_completion_tokens for t in DEFAULT_AGENT_BUDGET_TARGETS.values())
NOMINAL_TARGET_CYCLE_TOTAL = NOMINAL_TARGET_INPUT_TOTAL + NOMINAL_TARGET_COMPLETION_TOTAL  # 9,200
MIN_VIABLE_SINGLE_ROUND_TOTAL = sum(t.min_viable_tokens for t in DEFAULT_AGENT_BUDGET_TARGETS.values())  # 7,580


def estimate_serialized_prompt_tokens(system_prompt: str | None, user_prompt: str) -> tuple[int, int]:
    """Return (serialized_char_count, conservative_estimated_input_tokens).

    Explicitly an estimate (ceil(chars / 3.0) + 64) * 1.15, NEVER a provider tokenizer measurement.
    """
    combined = (system_prompt or "") + "\n" + user_prompt
    char_count = len(combined)
    base = math.ceil(char_count / 3.0) + 64
    return char_count, math.ceil(base * 1.15)


@dataclass
class AgentAllocationDecision:
    role: str
    round_number: int
    allowed: bool
    reason: str | None
    serialized_prompt_chars: int
    estimated_input_tokens: int
    target_input_tokens: int
    target_completion_tokens: int
    completion_allowance: int
    conservative_reservation: int
    downstream_min_floor_tokens: int
    downstream_target_tokens: int
    coordinator_protected_floor: int
    remaining_before_call: int
    projected_remaining_after_reservation: int
    strict_coordinator_protection: bool


@dataclass
class AgentBudgetLedgerRow:
    role: str
    round_number: int
    target_input_tokens: int
    target_completion_tokens: int
    min_completion_tokens: int
    max_completion_cap: int
    serialized_prompt_chars: int | None = None
    estimated_input_tokens: int | None = None
    input_estimate_note: str = "conservative_char_estimate_not_provider_tokenizer"
    completion_allowance: int | None = None
    conservative_reservation: int | None = None
    downstream_protected_floor: int | None = None
    request_id: str | None = None
    dispatch_status: str = "not_dispatched"  # not_dispatched | rejected_pre_dispatch | dispatched_confirmed_response | dispatched_http_error | dispatched_unresolved_timeout
    http_status: int | None = None
    failure_category: str | None = None
    actual_prompt_tokens: int | None = None
    actual_completion_tokens: int | None = None
    actual_total_tokens: int | None = None
    actual_tokens_authoritative: bool | None = None
    usage_accounting_basis: str | None = None
    unresolved_tokens: int = 0
    unused_released_tokens: int | None = None
    remaining_after_call: int | None = None
    status: str = "planned"  # planned | completed | fallback | failed | rejected_budget_exhausted | timeout_unresolved | skipped
    schema_rejection_reason: str | None = None
    fallback_category: str | None = None


class CycleTokenBudgetPlanner:
    """Deterministic pre-cycle & adaptive within-cycle token budget planner protecting Coordinator capacity."""

    def __init__(
        self,
        *,
        cycle_token_budget: int = 12000,
        cycle_request_budget: int = 5,
        model_max_completion_tokens: int = 2048,
        min_completion_tokens: int = 256,
        max_rounds: int = 1,
        daily_available_tokens: int | None = None,
        daily_available_requests: int | None = None,
        grant_remaining_tokens: int | None = None,
        grant_remaining_requests: int | None = None,
        strict_coordinator_protection: bool = True,
        targets: dict[str, AgentBudgetTarget] | None = None,
    ) -> None:
        self.cycle_token_budget = int(cycle_token_budget)
        self.cycle_request_budget = int(cycle_request_budget)
        self.model_max_completion_tokens = max(int(min_completion_tokens), int(model_max_completion_tokens))
        self.min_completion_tokens = max(64, int(min_completion_tokens))
        self.max_rounds = max(1, min(int(max_rounds), 3))
        self.strict_coordinator_protection = bool(strict_coordinator_protection)
        self.targets: dict[str, AgentBudgetTarget] = dict(targets or DEFAULT_AGENT_BUDGET_TARGETS)

        caps = [self.cycle_token_budget]
        if daily_available_tokens is not None:
            caps.append(max(0, int(daily_available_tokens)))
        if grant_remaining_tokens is not None:
            caps.append(max(0, int(grant_remaining_tokens)))
        self.effective_starting_budget = min(caps)

        req_caps = [self.cycle_request_budget]
        if daily_available_requests is not None:
            req_caps.append(max(0, int(daily_available_requests)))
        if grant_remaining_requests is not None:
            req_caps.append(max(0, int(grant_remaining_requests)))
        self.effective_starting_requests = min(req_caps)

        self.confirmed_tokens_used: int = 0
        self.confirmed_requests_used: int = 0
        self.remaining_cycle_tokens: int = self.cycle_token_budget
        self.last_effective_remaining: int = self.effective_starting_budget
        self.budget_exhausted_reason: str | None = None
        self.pre_cycle_feasible: bool = (
            self.effective_starting_budget >= self.minimum_viable_cycle_tokens()
            and self.effective_starting_requests >= len(AGENT_SEQUENCE)
        )

        self.rows: list[AgentBudgetLedgerRow] = []
        for rnd in range(1, self.max_rounds + 1):
            for role in AGENT_SEQUENCE:
                t = self.targets[role]
                eff_cap = min(self.model_max_completion_tokens, t.default_max_completion_tokens)
                self.rows.append(
                    AgentBudgetLedgerRow(
                        role=role,
                        round_number=rnd,
                        target_input_tokens=t.target_input_tokens,
                        target_completion_tokens=min(t.target_completion_tokens, eff_cap),
                        min_completion_tokens=min(self.min_completion_tokens, eff_cap),
                        max_completion_cap=eff_cap,
                    )
                )

    def minimum_viable_cycle_tokens(self) -> int:
        single = sum(
            (
                self.coordinator_min_required_tokens()
                if r == "research_coordinator"
                else (
                    self.targets[r].target_input_tokens
                    + min(self.min_completion_tokens, self.targets[r].default_max_completion_tokens)
                )
            )
            for r in AGENT_SEQUENCE
        )
        return single * self.max_rounds

    def nominal_target_cycle_tokens(self) -> int:
        single = sum(
            self.targets[r].target_input_tokens
            + min(self.targets[r].target_completion_tokens, self.model_max_completion_tokens)
            for r in AGENT_SEQUENCE
        )
        return single * self.max_rounds

    def coordinator_min_required_tokens(self) -> int:
        t = self.targets["research_coordinator"]
        # Includes a +200 conservative estimation-uncertainty buffer so multi-year Agent 5 prompts never starve.
        return t.target_input_tokens + min(self.min_completion_tokens, t.default_max_completion_tokens) + 200

    def _find_row(self, role: str, round_number: int) -> AgentBudgetLedgerRow | None:
        for row in self.rows:
            if row.role == role and row.round_number == round_number:
                return row
        return None

    def _downstream_rows(self, role: str, round_number: int) -> list[AgentBudgetLedgerRow]:
        out: list[AgentBudgetLedgerRow] = []
        found = False
        for row in self.rows:
            if found and row.status == "planned":
                out.append(row)
            if row.role == role and row.round_number == round_number:
                found = True
        return out

    def allocate_for_agent(
        self,
        *,
        role: str,
        system_prompt: str | None,
        user_prompt: str,
        current_cycle_tokens_used: int,
        current_daily_remaining_tokens: int | None = None,
        current_grant_remaining_tokens: int | None = None,
        round_number: int = 1,
    ) -> AgentAllocationDecision:
        """Compute adaptive completion allowance and conservative reservation before dispatching an agent call."""
        target = self.targets.get(role)
        if target is None:
            target = AgentBudgetTarget(
                role=role,
                target_input_tokens=1200,
                target_completion_tokens=600,
                default_max_completion_tokens=min(800, self.model_max_completion_tokens),
                min_completion_tokens=self.min_completion_tokens,
            )

        char_count, est_input = estimate_serialized_prompt_tokens(system_prompt, user_prompt)
        remaining_cycle = max(0, self.cycle_token_budget - int(current_cycle_tokens_used))
        rem_candidates = [remaining_cycle]
        if current_daily_remaining_tokens is not None:
            rem_candidates.append(max(0, int(current_daily_remaining_tokens)))
        if current_grant_remaining_tokens is not None:
            rem_candidates.append(max(0, int(current_grant_remaining_tokens)))
        effective_remaining = min(rem_candidates)
        self.remaining_cycle_tokens = remaining_cycle
        self.last_effective_remaining = effective_remaining

        downstream = self._downstream_rows(role, round_number)
        downstream_min_floor = sum(
            (self.coordinator_min_required_tokens() if r.role == "research_coordinator" else (r.target_input_tokens + r.min_completion_tokens))
            for r in downstream
        )
        downstream_target_tokens = sum(r.target_input_tokens + r.target_completion_tokens for r in downstream)
        coord_floor = (
            self.coordinator_min_required_tokens()
            if any(r.role == "research_coordinator" for r in downstream)
            else 0
        )

        min_comp = min(self.min_completion_tokens, self.model_max_completion_tokens, target.default_max_completion_tokens)
        max_cap = min(self.model_max_completion_tokens, target.default_max_completion_tokens)
        row = self._find_row(role, round_number)

        if self.strict_coordinator_protection:
            hard_avail = effective_remaining - est_input - downstream_min_floor
            soft_avail = effective_remaining - est_input - downstream_target_tokens
        else:
            hard_avail = effective_remaining - est_input
            soft_avail = effective_remaining - est_input

        if hard_avail < min_comp:
            if self.strict_coordinator_protection and downstream_min_floor > 0:
                reason = (
                    f"Insufficient budget for [{role}] while preserving downstream/Coordinator floor "
                    f"(remaining={effective_remaining}; est_input={est_input}, min_completion={min_comp}, "
                    f"downstream_min_floor={downstream_min_floor}, coordinator_floor={coord_floor}; "
                    f"total_needed={est_input + min_comp + downstream_min_floor})."
                )
            else:
                reason = (
                    f"Insufficient remaining token budget for [{role}] "
                    f"(remaining={effective_remaining}; need >= {est_input} est. prompt + "
                    f"{min_comp} min completion = {est_input + min_comp})."
                )
            self.budget_exhausted_reason = reason
            if row is not None:
                row.serialized_prompt_chars = char_count
                row.estimated_input_tokens = est_input
                row.completion_allowance = 0
                row.conservative_reservation = 0
                row.downstream_protected_floor = downstream_min_floor if self.strict_coordinator_protection else 0
                row.dispatch_status = "rejected_pre_dispatch"
                row.failure_category = "budget_exhausted"
                row.usage_accounting_basis = "authoritative_zero_not_dispatched"
                row.actual_prompt_tokens = 0
                row.actual_completion_tokens = 0
                row.actual_total_tokens = 0
                row.actual_tokens_authoritative = True
                row.unresolved_tokens = 0
                row.unused_released_tokens = 0
                row.remaining_after_call = effective_remaining
                row.status = "rejected_budget_exhausted"
                row.fallback_category = "budget_exhausted"
            return AgentAllocationDecision(
                role=role,
                round_number=round_number,
                allowed=False,
                reason=reason,
                serialized_prompt_chars=char_count,
                estimated_input_tokens=est_input,
                target_input_tokens=target.target_input_tokens,
                target_completion_tokens=target.target_completion_tokens,
                completion_allowance=0,
                conservative_reservation=0,
                downstream_min_floor_tokens=downstream_min_floor if self.strict_coordinator_protection else 0,
                downstream_target_tokens=downstream_target_tokens if self.strict_coordinator_protection else 0,
                coordinator_protected_floor=coord_floor if self.strict_coordinator_protection else 0,
                remaining_before_call=effective_remaining,
                projected_remaining_after_reservation=effective_remaining,
                strict_coordinator_protection=self.strict_coordinator_protection,
            )

        # Adaptive completion allowance:
        #   - When full downstream targets fit comfortably, allow up to agent max_cap (bounded by soft_avail).
        #   - When budget tightens, adaptively shrink toward target_completion and down to min_comp while
        #     strictly guaranteeing downstream_min_floor (including Research Coordinator) remains untouched!
        if soft_avail >= target.target_completion_tokens:
            allowance = min(max_cap, int(soft_avail))
        else:
            allowance = min(target.target_completion_tokens, max_cap, int(hard_avail))
        allowance = max(min_comp, int(allowance))

        conservative_res = est_input + allowance
        proj_rem = effective_remaining - conservative_res

        if row is not None:
            row.serialized_prompt_chars = char_count
            row.estimated_input_tokens = est_input
            row.completion_allowance = allowance
            row.conservative_reservation = conservative_res
            row.downstream_protected_floor = downstream_min_floor if self.strict_coordinator_protection else 0

        return AgentAllocationDecision(
            role=role,
            round_number=round_number,
            allowed=True,
            reason=None,
            serialized_prompt_chars=char_count,
            estimated_input_tokens=est_input,
            target_input_tokens=target.target_input_tokens,
            target_completion_tokens=target.target_completion_tokens,
            completion_allowance=allowance,
            conservative_reservation=conservative_res,
            downstream_min_floor_tokens=downstream_min_floor if self.strict_coordinator_protection else 0,
            downstream_target_tokens=downstream_target_tokens if self.strict_coordinator_protection else 0,
            coordinator_protected_floor=coord_floor if self.strict_coordinator_protection else 0,
            remaining_before_call=effective_remaining,
            projected_remaining_after_reservation=proj_rem,
            strict_coordinator_protection=self.strict_coordinator_protection,
        )

    def reconcile_agent_outcome(
        self,
        *,
        role: str,
        round_number: int = 1,
        actual_prompt_tokens: int,
        actual_completion_tokens: int,
        actual_total_tokens: int,
        tokens_authoritative: bool,
        current_cycle_tokens_used: int,
        status: str = "completed",
        schema_rejection_reason: str | None = None,
        fallback_category: str | None = None,
        request_id: str | None = None,
        dispatch_status: str | None = None,
        http_status: int | None = None,
        failure_category: str | None = None,
        unresolved_tokens: int = 0,
        usage_accounting_basis: str | None = None,
    ) -> None:
        """Reconcile authoritative or failed/unresolved usage after an agent step, never leaving attempted agents as 'planned'."""
        self.confirmed_tokens_used = int(current_cycle_tokens_used)
        self.remaining_cycle_tokens = max(0, self.cycle_token_budget - self.confirmed_tokens_used)
        if actual_total_tokens > 0:
            self.confirmed_requests_used += 1

        row = self._find_row(role, round_number)
        if row is not None:
            row.request_id = request_id if request_id is not None else row.request_id
            row.http_status = http_status if http_status is not None else row.http_status
            row.failure_category = failure_category if failure_category is not None else row.failure_category
            row.unresolved_tokens = max(0, int(unresolved_tokens))
            if dispatch_status is not None:
                row.dispatch_status = dispatch_status
            elif row.dispatch_status == "not_dispatched":
                if row.unresolved_tokens > 0:
                    row.dispatch_status = "dispatched_unresolved_timeout"
                elif http_status is not None and int(http_status) >= 400:
                    row.dispatch_status = "dispatched_http_error"
                elif request_id is not None:
                    row.dispatch_status = "dispatched_confirmed_response"
            row.actual_prompt_tokens = int(actual_prompt_tokens)
            row.actual_completion_tokens = int(actual_completion_tokens)
            row.actual_total_tokens = int(actual_total_tokens)
            row.actual_tokens_authoritative = bool(tokens_authoritative)
            if usage_accounting_basis is not None:
                row.usage_accounting_basis = usage_accounting_basis
            elif row.unresolved_tokens > 0:
                row.usage_accounting_basis = "unresolved_in_flight_unknown"
            elif http_status is not None and 500 <= int(http_status) <= 599 and int(actual_total_tokens) == 0:
                row.usage_accounting_basis = "zero_confirmed_provider_http_5xx"
            elif http_status is not None and 400 <= int(http_status) <= 499 and int(actual_total_tokens) == 0:
                row.usage_accounting_basis = "authoritative_zero_client_rejected"
            elif request_id is None and int(actual_total_tokens) == 0:
                row.usage_accounting_basis = "authoritative_zero_not_dispatched"
            else:
                row.usage_accounting_basis = (
                    "authoritative_provider_usage" if tokens_authoritative else "estimated_local_fallback"
                )
            if row.conservative_reservation is not None and row.conservative_reservation > 0:
                if row.unresolved_tokens > 0:
                    row.unused_released_tokens = 0
                else:
                    row.unused_released_tokens = max(0, row.conservative_reservation - int(actual_total_tokens))
            else:
                row.unused_released_tokens = 0
            row.remaining_after_call = self.remaining_cycle_tokens
            # Never leave an attempted agent stuck at 'planned'
            row.status = "fallback" if status == "planned" else status
            row.schema_rejection_reason = schema_rejection_reason
            row.fallback_category = fallback_category

    def coordinator_budget_status(self) -> dict[str, Any]:
        """Compute live Research Coordinator budget availability from remaining cycle capacity."""
        coord_rows = [r for r in self.rows if r.role == "research_coordinator"]
        latest_coord = coord_rows[-1] if coord_rows else None
        min_req = self.coordinator_min_required_tokens()
        target_req = self.targets["research_coordinator"].target_total_tokens
        if latest_coord and latest_coord.status in ("completed", "fallback"):
            avail = True
            state = "completed"
        elif latest_coord and latest_coord.status == "rejected_budget_exhausted":
            avail = False
            state = "exhausted"
        else:
            avail = self.remaining_cycle_tokens >= min_req
            state = (
                "target_headroom_available"
                if self.remaining_cycle_tokens >= target_req
                else ("minimum_viable_available" if avail else "insufficient")
            )
        return {
            "coordinator_capacity_available": avail,
            "status": state,
            "coordinator_min_required_tokens": min_req,
            "coordinator_target_tokens": target_req,
            "remaining_cycle_tokens": self.remaining_cycle_tokens,
        }

    def to_dict(self) -> dict[str, Any]:
        nominal_target = self.nominal_target_cycle_tokens()
        coord_status = self.coordinator_budget_status()
        est_input_sum = sum(r.estimated_input_tokens or 0 for r in self.rows if r.estimated_input_tokens is not None)
        actual_total_sum = sum(r.actual_total_tokens or 0 for r in self.rows if r.actual_total_tokens is not None)
        unused_released_sum = sum(r.unused_released_tokens or 0 for r in self.rows if r.unused_released_tokens is not None)
        return {
            "planner_version": "v1.6",
            "cycle_token_budget": self.cycle_token_budget,
            "cycle_request_budget": self.cycle_request_budget,
            "effective_starting_budget": self.effective_starting_budget,
            "strict_coordinator_protection": self.strict_coordinator_protection,
            "pre_cycle_feasible": self.pre_cycle_feasible,
            "nominal_target_input_tokens": NOMINAL_TARGET_INPUT_TOTAL * self.max_rounds,
            "nominal_target_completion_tokens": NOMINAL_TARGET_COMPLETION_TOTAL * self.max_rounds,
            "nominal_target_total_tokens": nominal_target,
            "nominal_safety_margin_tokens": self.cycle_token_budget - nominal_target,
            "minimum_viable_cycle_tokens": self.minimum_viable_cycle_tokens(),
            "estimated_input_tokens_so_far": est_input_sum,
            "confirmed_tokens_used": self.confirmed_tokens_used,
            "actual_agent_tokens_sum": actual_total_sum,
            "unresolved_tokens_sum": sum(r.unresolved_tokens for r in self.rows),
            "unused_reserved_tokens_released": unused_released_sum,
            "remaining_cycle_tokens": self.remaining_cycle_tokens,
            "coordinator_budget": coord_status,
            "budget_exhausted_reason": self.budget_exhausted_reason,
            "estimation_disclaimer": (
                "Estimated input tokens are conservative character-based pre-call reservations, NOT exact provider "
                "tokenizer measurements. Actual confirmed tokens are reported separately when returned by the provider."
            ),
            "agents": [asdict(r) for r in self.rows],
        }
