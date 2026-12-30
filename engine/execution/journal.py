"""Phase 9 Complete Trade Journal, 13-Category Failure Taxonomy & Anti-Overreaction Guard.

NON-NEGOTIABLE SCIENTIFIC RULES:
- Journal captures BEFORE ENTRY, DURING POSITION, and AFTER EXIT evidence in append-only revisions.
- 13 failure categories are explicitly labeled `classification_status = "hypothesis"` unless
  deterministically supported by verifiable execution/cost/risk/clock evidence.
- A single losing trade NEVER demonstrates strategy failure or triggers automatic parameter edits.
- Winning trades NEVER trigger automatic trade-frequency or size escalation.
- Manually modified demo positions are strictly separated from pure automated strategy performance.
- Application-level adaptive learning occurs through verified persistent memory, NOT LLM weight retraining.
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.intervention import ExitOutcomeClass
from engine.execution.modes import ExecutionRecordClass
from engine.storage import ResearchStorage


class TradeFailureCategory(str, Enum):
    """Exact Phase 9.2 13-category trade failure taxonomy."""

    STRATEGY_FAILURE = "strategy_failure"
    FALSE_BREAKOUT = "false_breakout"
    WHIPSAW = "whipsaw"
    INCORRECT_MARKET_REGIME = "incorrect_market_regime"
    EXCESSIVE_COSTS = "excessive_costs"
    EXCESSIVE_SLIPPAGE = "excessive_slippage"
    DATA_QUALITY_FAILURE = "data_quality_failure"
    CLOCK_INTEGRITY_FAILURE = "clock_integrity_failure"
    INADEQUATE_PROTECTIVE_EXIT = "inadequate_protective_exit"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"
    MANUAL_INTERVENTION = "manual_intervention"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    UNCLASSIFIED_FAILURE = "unclassified_failure"


ClassificationBasis = Literal["deterministic_evidence", "hypothesis"]


class BeforeEntryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    strategy_version: str
    signal_id: str
    research_references: list[str] = Field(default_factory=list)
    market_conditions: dict[str, Any] = Field(default_factory=dict)
    entry_rationale: str
    indicator_values: dict[str, float | None] = Field(default_factory=dict)
    intended_direction: Literal["BUY", "SELL"]
    planned_entry: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float | None = None
    planned_risk_cash: float = Field(ge=0.0)
    intended_volume: float = Field(gt=0.0)
    estimated_costs_cash: float = Field(ge=0.0)
    risk_decision: dict[str, Any] = Field(default_factory=dict)
    recorded_at_utc: str


class DuringPositionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    position_ticket: int | None = None
    position_identifier: int | None = None
    deal_position_id: int | None = None
    order_ticket: int | None = None
    deal_ticket: int | None = None
    entry_timestamp_utc: str | None = None
    actual_execution_price: float | None = None
    executed_volume: float | None = None
    slippage_price: float | None = None
    price_milestones: list[dict[str, Any]] = Field(default_factory=list)
    protective_stop_status: str = "active"
    connectivity_interruptions: list[str] = Field(default_factory=list)
    manual_modifications: list[dict[str, Any]] = Field(default_factory=list)
    execution_anomalies: list[str] = Field(default_factory=list)
    operational_warnings: list[str] = Field(default_factory=list)
    mfe_cash: float | None = None
    mae_cash: float | None = None
    mfe_mae_data_coverage_complete: bool = False


class AfterExitRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    actual_closing_price: float = Field(gt=0.0)
    gross_realized_pnl: float
    net_realized_pnl: float
    spread_cost_cash: float = 0.0
    commission_cash: float = 0.0
    broker_fee_cash: float | None = None
    swap_financing_cash: float = 0.0
    commission_available: bool = True
    swap_available: bool = True
    holding_duration_seconds: float = Field(ge=0.0)
    realized_r_multiple: float | None = None
    exit_reason: ExitOutcomeClass
    manual_intervention_status: bool = False
    infrastructure_test_trade: bool = False
    actual_vs_planned_entry_delta: float | None = None
    actual_vs_planned_risk_ratio: float | None = None
    evidence_quality: Literal["verified_observed", "partial_coverage", "quarantined", "synthetic_mock"] = "verified_observed"
    failure_category: TradeFailureCategory | None = None
    failure_classification_basis: ClassificationBasis | None = None
    review_findings: list[str] = Field(default_factory=list)
    strategy_observations: list[str] = Field(default_factory=list)
    closed_at_utc: str


class TradeJournalEntry(BaseModel):
    """Complete immutable-revision lifecycle journal record for one trade."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    journal_id: str
    session_id: str
    intent_id: str
    symbol: str
    account_fingerprint: str | None = None
    account_masked_login: str | None = None
    account_broker_server: str | None = None
    record_class: ExecutionRecordClass = ExecutionRecordClass.NATIVE_DEMO_FILL
    status: Literal["open", "closed", "cancelled"] = "open"
    before_entry: BeforeEntryRecord
    during_position: DuringPositionRecord = Field(default_factory=DuringPositionRecord)
    after_exit: AfterExitRecord | None = None
    memory_eligible: bool = False
    memory_ineligibility_reasons: list[str] = Field(default_factory=list)
    revision: int = 1
    updated_at_utc: str


def classify_trade_outcome(
    *,
    entry: TradeJournalEntry,
    actual_closing_price: float,
    gross_pnl: float,
    net_pnl: float,
    exit_reason: ExitOutcomeClass,
    manual_intervention: bool,
    clock_integrity_ok: bool = True,
    data_quality_ok: bool = True,
    infrastructure_fault: bool = False,
    slippage_threshold_price: float = 0.50,
) -> tuple[TradeFailureCategory | None, ClassificationBasis | None, list[str]]:
    """Deterministically assign verifiable failure categories; label analytical causes as hypotheses."""
    findings: list[str] = []
    if manual_intervention or exit_reason in (
        ExitOutcomeClass.MANUAL_CLOSE,
        ExitOutcomeClass.MANUAL_PARTIAL_CLOSE,
        ExitOutcomeClass.MANUAL_STOP_MODIFICATION,
        ExitOutcomeClass.MANUAL_TARGET_MODIFICATION,
    ):
        findings.append(
            "Manual human intervention occurred; outcome must NOT be misattributed to pure AI strategy rules."
        )
        return TradeFailureCategory.MANUAL_INTERVENTION, "deterministic_evidence", findings

    if not clock_integrity_ok:
        findings.append("Clock integrity was unverified/quarantined during trade lifecycle.")
        return TradeFailureCategory.CLOCK_INTEGRITY_FAILURE, "deterministic_evidence", findings

    if not data_quality_ok:
        findings.append("Market data quality warnings or gaps impacted trade observation.")
        return TradeFailureCategory.DATA_QUALITY_FAILURE, "deterministic_evidence", findings

    if infrastructure_fault:
        findings.append("Bridge, terminal, or execution infrastructure fault occurred during trade.")
        return TradeFailureCategory.INFRASTRUCTURE_FAILURE, "deterministic_evidence", findings

    slip = entry.during_position.slippage_price
    if slip is not None and abs(slip) > slippage_threshold_price and net_pnl <= 0:
        findings.append(
            f"Observed adverse execution slippage ({slip:.4f}) exceeded threshold ({slippage_threshold_price:.4f})."
        )
        return TradeFailureCategory.EXCESSIVE_SLIPPAGE, "deterministic_evidence", findings

    if net_pnl <= 0 < gross_pnl:
        findings.append(
            f"Gross trade was positive ({gross_pnl:+.2f}) but spread/commission/swap inverted net result ({net_pnl:+.2f})."
        )
        return TradeFailureCategory.EXCESSIVE_COSTS, "deterministic_evidence", findings

    if net_pnl >= 0:
        findings.append(
            "Positive trade outcome recorded. Note: a winning trade does not prove long-term strategy profitability."
        )
        return None, None, findings

    # Losing trade with clean execution/data -> analytical diagnosis is ALWAYS a hypothesis, never single-trade proof
    findings.append(
        "Clean-execution losing trade recorded. A single loss does not prove strategy failure; "
        "require multi-trade sample before proposing bounded historical hypothesis tests."
    )
    return TradeFailureCategory.UNCLASSIFIED_FAILURE, "hypothesis", findings


class AntiOverreactionPolicy:
    """Phase 9.3 guard against knee-jerk parameter changes or win-streak risk escalation."""

    MIN_TRADES_FOR_HYPOTHESIS = 5

    @classmethod
    def evaluate_proposal_eligibility(
        cls,
        *,
        closed_entries: list[TradeJournalEntry],
        proposed_action: Literal["parameter_change", "increase_frequency", "increase_risk", "bounded_research_proposal"],
    ) -> dict[str, Any]:
        if proposed_action in ("increase_frequency", "increase_risk"):
            return {
                "allowed": False,
                "reason": "Prohibited: CONFLUENCE AI never auto-increases trade frequency or risk because of recent wins.",
            }
        if proposed_action == "parameter_change":
            return {
                "allowed": False,
                "reason": "Prohibited: Live/frozen strategy parameters are never modified directly from trade outcomes; submit a bounded historical research proposal instead.",
            }

        pure_ai_observed = [
            e
            for e in closed_entries
            if e.status == "closed"
            and e.after_exit is not None
            and not e.after_exit.manual_intervention_status
            and not e.after_exit.infrastructure_test_trade
            and e.after_exit.evidence_quality == "verified_observed"
        ]
        if len(pure_ai_observed) < cls.MIN_TRADES_FOR_HYPOTHESIS:
            return {
                "allowed": False,
                "reason": (
                    f"Anti-overreaction guard: only {len(pure_ai_observed)} verified pure-AI trades available "
                    f"(minimum {cls.MIN_TRADES_FOR_HYPOTHESIS} required before opening a bounded research proposal)."
                ),
            }
        return {
            "allowed": True,
            "reason": f"Eligible to submit a bounded historical research proposal backed by {len(pure_ai_observed)} verified trades.",
            "evidence_journal_ids": [e.journal_id for e in pure_ai_observed[-20:]],
        }


class TradeJournalStore:
    """Append-only revision trade journal persisted under `E:\\CONFLUENCE-DATA\\trade_journal\\`."""

    JOURNAL_LOG_REL = Path("trade_journal/journal_revisions.jsonl")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.JOURNAL_LOG_REL)

    def _append_revision(self, entry: TradeJournalEntry) -> TradeJournalEntry:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.model_dump(), sort_keys=True, default=str) + "\n")
        return entry

    def open_entry(
        self,
        *,
        session_id: str,
        intent_id: str,
        symbol: str,
        before_entry: BeforeEntryRecord,
        during_position: DuringPositionRecord | None = None,
        record_class: ExecutionRecordClass = ExecutionRecordClass.NATIVE_DEMO_FILL,
        account_fingerprint: str | None = None,
        account_masked_login: str | None = None,
        account_broker_server: str | None = None,
    ) -> TradeJournalEntry:
        entry = TradeJournalEntry(
            journal_id=f"jrn-{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            intent_id=intent_id,
            symbol=symbol.upper().strip(),
            account_fingerprint=account_fingerprint,
            account_masked_login=account_masked_login,
            account_broker_server=account_broker_server,
            record_class=record_class,
            status="open",
            before_entry=before_entry,
            during_position=during_position or DuringPositionRecord(),
            revision=1,
            updated_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        return self._append_revision(entry)

    def update_during_position(
        self,
        journal_id: str,
        *,
        position_ticket: int | None = None,
        position_identifier: int | None = None,
        deal_position_id: int | None = None,
        order_ticket: int | None = None,
        deal_ticket: int | None = None,
        entry_timestamp_utc: str | None = None,
        actual_execution_price: float | None = None,
        executed_volume: float | None = None,
        protective_stop_status: str | None = None,
        manual_modification: dict[str, Any] | None = None,
        execution_anomaly: str | None = None,
        warning: str | None = None,
        mfe_cash: float | None = None,
        mae_cash: float | None = None,
        mfe_mae_complete: bool | None = None,
    ) -> TradeJournalEntry:
        current = self.get_latest(journal_id)
        if current is None:
            raise ValueError(f"Journal entry [{journal_id}] not found.")
        dp = current.during_position.model_copy(deep=True)
        if position_ticket is not None:
            dp.position_ticket = position_ticket
        if position_identifier is not None:
            dp.position_identifier = position_identifier
        if deal_position_id is not None:
            dp.deal_position_id = deal_position_id
        if order_ticket is not None:
            dp.order_ticket = order_ticket
        if deal_ticket is not None:
            dp.deal_ticket = deal_ticket
        if entry_timestamp_utc is not None:
            dp.entry_timestamp_utc = entry_timestamp_utc
        if actual_execution_price is not None:
            dp.actual_execution_price = actual_execution_price
            direction = 1.0 if current.before_entry.intended_direction == "BUY" else -1.0
            dp.slippage_price = round(direction * (actual_execution_price - current.before_entry.planned_entry), 5)
        if executed_volume is not None:
            dp.executed_volume = executed_volume
        if protective_stop_status is not None:
            dp.protective_stop_status = protective_stop_status
        if manual_modification is not None:
            dp.manual_modifications.append(manual_modification)
        if execution_anomaly:
            dp.execution_anomalies.append(execution_anomaly)
        if warning:
            dp.operational_warnings.append(warning)
        if mfe_cash is not None:
            dp.mfe_cash = mfe_cash
        if mae_cash is not None:
            dp.mae_cash = mae_cash
        if mfe_mae_complete is not None:
            dp.mfe_mae_data_coverage_complete = mfe_mae_complete

        updated = current.model_copy(
            update={
                "during_position": dp,
                "revision": current.revision + 1,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
        )
        return self._append_revision(updated)

    def close_entry(
        self,
        journal_id: str,
        *,
        actual_closing_price: float,
        gross_realized_pnl: float,
        net_realized_pnl: float,
        spread_cost_cash: float = 0.0,
        commission_cash: float | None = 0.0,
        broker_fee_cash: float | None = None,
        swap_financing_cash: float | None = 0.0,
        holding_duration_seconds: float = 0.0,
        exit_reason: ExitOutcomeClass,
        manual_intervention_status: bool = False,
        infrastructure_test_trade: bool = False,
        strategy_observations: list[str] | None = None,
        evidence_quality: Literal["verified_observed", "partial_coverage", "quarantined", "synthetic_mock"] = "verified_observed",
        clock_integrity_ok: bool = True,
        data_quality_ok: bool = True,
        infrastructure_fault: bool = False,
    ) -> TradeJournalEntry:
        current = self.get_latest(journal_id)
        if current is None:
            raise ValueError(f"Journal entry [{journal_id}] not found.")

        planned_risk = current.before_entry.planned_risk_cash
        realized_r = (
            round(net_realized_pnl / planned_risk, 4)
            if (planned_risk > 0 and math.isfinite(net_realized_pnl))
            else None
        )
        actual_entry = current.during_position.actual_execution_price
        entry_delta = (
            round(actual_entry - current.before_entry.planned_entry, 5)
            if actual_entry is not None
            else None
        )
        fail_cat, fail_basis, findings = classify_trade_outcome(
            entry=current,
            actual_closing_price=actual_closing_price,
            gross_pnl=gross_realized_pnl,
            net_pnl=net_realized_pnl,
            exit_reason=exit_reason,
            manual_intervention=manual_intervention_status,
            clock_integrity_ok=clock_integrity_ok,
            data_quality_ok=data_quality_ok,
            infrastructure_fault=infrastructure_fault,
        )

        # Memory eligibility rules: require observed verified evidence, clean clock, non-synthetic,
        # non-manual override, and non-infrastructure smoke-test trades!
        ineligible_reasons: list[str] = []
        if evidence_quality != "verified_observed":
            ineligible_reasons.append(f"evidence_quality={evidence_quality}")
        if not clock_integrity_ok:
            ineligible_reasons.append("clock_unverified")
        if manual_intervention_status:
            ineligible_reasons.append("manual_intervention_override_separated_from_strategy_evidence")
        if infrastructure_test_trade:
            ineligible_reasons.append("infrastructure_test_trade_excluded_from_strategy_performance")
        if current.record_class is not ExecutionRecordClass.NATIVE_DEMO_FILL:
            ineligible_reasons.append(f"non_native_record_class={current.record_class.value}")

        after = AfterExitRecord(
            actual_closing_price=actual_closing_price,
            gross_realized_pnl=round(gross_realized_pnl, 2),
            net_realized_pnl=round(net_realized_pnl, 2),
            spread_cost_cash=round(spread_cost_cash, 2),
            commission_cash=round(float(commission_cash), 2) if commission_cash is not None else 0.0,
            broker_fee_cash=round(float(broker_fee_cash), 2) if broker_fee_cash is not None else None,
            swap_financing_cash=round(float(swap_financing_cash), 2) if swap_financing_cash is not None else 0.0,
            commission_available=commission_cash is not None,
            swap_available=swap_financing_cash is not None,
            holding_duration_seconds=max(0.0, float(holding_duration_seconds)),
            realized_r_multiple=realized_r,
            exit_reason=exit_reason,
            manual_intervention_status=manual_intervention_status,
            infrastructure_test_trade=infrastructure_test_trade,
            actual_vs_planned_entry_delta=entry_delta,
            actual_vs_planned_risk_ratio=round(abs(net_realized_pnl) / planned_risk, 4) if (net_realized_pnl < 0 and planned_risk > 0) else None,
            evidence_quality=evidence_quality,
            failure_category=fail_cat,
            failure_classification_basis=fail_basis,
            review_findings=findings,
            strategy_observations=list(strategy_observations or []),
            closed_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        updated = current.model_copy(
            update={
                "status": "closed",
                "after_exit": after,
                "memory_eligible": len(ineligible_reasons) == 0,
                "memory_ineligibility_reasons": ineligible_reasons,
                "revision": current.revision + 1,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
        )
        return self._append_revision(updated)

    def list_latest_entries(self) -> list[TradeJournalEntry]:
        if not self._path.exists():
            return []
        latest_by_id: dict[str, TradeJournalEntry] = {}
        for line in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            obj = TradeJournalEntry(**json.loads(line))
            latest_by_id[obj.journal_id] = obj
        return sorted(latest_by_id.values(), key=lambda e: e.updated_at_utc, reverse=True)

    def get_latest(self, journal_id: str) -> TradeJournalEntry | None:
        for e in self.list_latest_entries():
            if e.journal_id == journal_id:
                return e
        return None

    def summarize_separated_performance(self) -> dict[str, Any]:
        """Phase 12.6 strict performance separation (undefined metrics remain None, never fabricated)."""
        entries = self.list_latest_entries()
        buckets: dict[str, list[TradeJournalEntry]] = {
            "native_demo_pure_ai": [],
            "native_demo_manually_modified": [],
            "native_demo_infrastructure_test": [],
            "paper_simulation": [],
            "shadow_signal": [],
            "historical_simulation": [],
        }
        for e in entries:
            if e.status != "closed" or e.after_exit is None:
                continue
            if e.record_class is ExecutionRecordClass.NATIVE_DEMO_FILL:
                if e.after_exit.infrastructure_test_trade:
                    buckets["native_demo_infrastructure_test"].append(e)
                elif e.after_exit.manual_intervention_status:
                    buckets["native_demo_manually_modified"].append(e)
                else:
                    buckets["native_demo_pure_ai"].append(e)
            elif e.record_class.value in buckets:
                buckets[e.record_class.value].append(e)

        summary: dict[str, Any] = {}
        for name, items in buckets.items():
            if not items:
                summary[name] = {
                    "trade_count": 0,
                    "realized_pnl": None,
                    "win_rate_pct": None,
                    "profit_factor": None,
                    "average_win": None,
                    "average_loss": None,
                    "expectancy": None,
                    "total_costs": None,
                    "manual_intervention_count": 0,
                }
                continue
            nets = [x.after_exit.net_realized_pnl for x in items if x.after_exit]
            wins = [v for v in nets if v > 0]
            losses = [abs(v) for v in nets if v < 0]
            costs = sum(
                abs(x.after_exit.spread_cost_cash) + abs(x.after_exit.commission_cash) + abs(x.after_exit.swap_financing_cash)
                for x in items
                if x.after_exit
            )
            gross_win = sum(wins)
            gross_loss = sum(losses)
            summary[name] = {
                "trade_count": len(items),
                "realized_pnl": round(sum(nets), 2),
                "win_rate_pct": round(len(wins) / len(items) * 100.0, 2),
                "profit_factor": round(gross_win / gross_loss, 4) if gross_loss > 0 else None,
                "average_win": round(gross_win / len(wins), 2) if wins else None,
                "average_loss": round(-gross_loss / len(losses), 2) if losses else None,
                "expectancy": round(sum(nets) / len(items), 2),
                "total_costs": round(costs, 2),
                "manual_intervention_count": sum(1 for x in items if x.after_exit and x.after_exit.manual_intervention_status),
            }
        return summary
