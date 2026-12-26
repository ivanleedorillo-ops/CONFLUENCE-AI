"""Structured Research Registry, 10-Category Failure Taxonomy & Bounded Follow-Up Proposal Generator.

SCIENTIFIC INTEGRITY INVARIANTS:
  - Preserves existing memory_log.jsonl untouched while maintaining a structured registry of every experiment.
  - Strictly distinguishes infrastructure failures (provider/schema/evidence contradiction) from market-hypothesis
    falsification; an API timeout or schema rejection NEVER counts as evidence against a market hypothesis.
  - Prevents identical experiments from being silently re-queued without a documented reconsideration reason.
  - Generates bounded, non-auto-executed follow-up proposals backed by supporting observations, assumptions,
    falsification criteria, and evidence references — never inferring mean reversion solely from breakout failure.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from engine.storage import ResearchStorage

FailureCategory = Literal[
    "strategy_failure",
    "data_quality_failure",
    "insufficient_evidence",
    "excessive_transaction_costs",
    "risk_limit_violation",
    "overfitting",
    "provider_failure",
    "schema_failure",
    "evidence_contradiction",
    "holdout_contamination",
]

INFRASTRUCTURE_FAILURE_CATEGORIES: frozenset[str] = frozenset(
    {"provider_failure", "schema_failure", "evidence_contradiction"}
)

ResearchRegistryStatus = Literal[
    "inconclusive_infra_failure",
    "falsified_negative_evidence",
    "requires_extended_unseen_history",
    "rejected_invalid_methodology",
    "archived_contaminated_holdout",
]


@dataclass
class ResearchRegistryRecord:
    record_id: str
    experiment_id: str
    experiment_fingerprint: str
    hypothesis_id: str
    symbol: str
    timeframe: str
    strategy_family: str
    parameters: dict[str, Any]
    dataset_id: str | None
    dataset_sha256: str | None
    evaluation_mode: str
    evaluation_period: dict[str, Any]
    evidence_references: list[str]
    experiment_outcome: dict[str, Any]
    failure_categories: list[str]
    infrastructure_failure: bool
    risk_findings: list[str]
    research_limitations: list[str]
    provider_provenance: dict[str, Any]
    holdout_exposure: dict[str, Any]
    research_status: ResearchRegistryStatus
    reconsideration_reason: str | None = None
    recorded_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class FollowUpProposal:
    proposal_id: str
    source_experiment_id: str
    symbol: str
    timeframe: str
    proposed_strategy_family: str
    proposed_parameters: dict[str, Any]
    evaluation_mode: str
    supporting_observations: list[str]
    explicit_assumptions: list[str]
    falsification_criteria: str
    evidence_references: list[str]
    reason_for_testing: str
    status: str = "proposed_pending_approval"
    auto_execute: bool = False
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    scoped_evidence: list[dict[str, Any]] = field(default_factory=list)
    what_remains_unproven: list[str] = field(default_factory=list)
    schema_version: int = 2
    proposal_version: int = 1
    supersedes_proposal_id: str | None = None
    superseded_by_proposal_id: str | None = None
    correction_reason: str | None = None


def _format_signed_usd(value: float) -> str:
    if value > 1e-9:
        return f"+${value:.2f}"
    if value < -1e-9:
        return f"-${abs(value):.2f}"
    return "$0.00"


def _format_scope_outcome_clause(scope_label: str, net_profit: float) -> str:
    if net_profit < -1e-9:
        return f"lost ${abs(net_profit):.2f} (-${abs(net_profit):.2f}) across {scope_label}"
    if net_profit > 1e-9:
        return f"gained ${net_profit:.2f} (+${net_profit:.2f}) across {scope_label}"
    return f"broke even ($0.00) across {scope_label}"


def build_scope_aware_evidence_items(record: ResearchRegistryRecord) -> list[dict[str, Any]]:
    """Build explicit scope-labeled, signed evidence references for follow-up proposals."""
    out = record.experiment_outcome or {}
    eval_mode = record.evaluation_mode
    is_three_way = eval_mode in ("research_60_20_20", "chronological_pre_exposure_60_20_20")
    combined_scope = (
        "combined_training_and_validation" if is_three_way else "full_sample_regression"
    )
    oos_scope = "validation_partition" if is_three_way else "out_of_sample_partition"
    bench_scope = "validation_benchmark" if is_three_way else "out_of_sample_benchmark"

    items: list[dict[str, Any]] = []
    metric_specs = [
        (combined_scope, "net_profit_usd", out.get("full_net_profit"), "combined_net_profit"),
        ("training_partition", "net_profit_usd", out.get("in_sample_net_profit"), "training_net_profit"),
        (oos_scope, "net_profit_usd", out.get("oos_net_profit"), "validation_net_profit"),
        (bench_scope, "net_profit_usd", out.get("benchmark_oos_net_profit"), "benchmark_net_profit"),
    ]
    for scope, metric_name, val, slug in metric_specs:
        if isinstance(val, (int, float)):
            fval = float(val)
            items.append(
                {
                    "evaluation_scope": scope,
                    "metric": metric_name,
                    "signed_value": round(fval, 4),
                    "formatted_value": _format_signed_usd(fval),
                    "source_experiment_id": record.experiment_id,
                    "evidence_id": f"reg:{record.record_id}:{slug}",
                }
            )
    wf_pos = out.get("walk_forward_positive_folds")
    wf_tot = out.get("walk_forward_total_folds")
    if isinstance(wf_pos, int) and isinstance(wf_tot, int) and wf_tot > 0:
        items.append(
            {
                "evaluation_scope": f"walk_forward_{combined_scope}",
                "metric": "positive_oos_folds",
                "signed_value": wf_pos,
                "formatted_value": f"{wf_pos}/{wf_tot} positive folds",
                "source_experiment_id": record.experiment_id,
                "evidence_id": f"reg:{record.record_id}:walk_forward_folds",
            }
        )
    return items


def build_experiment_fingerprint(
    *,
    symbol: str,
    timeframe: str,
    dataset_sha256: str | None,
    dataset_ref: str,
    strategy_family: str,
    parameters: dict[str, Any],
    evaluation_mode: str,
    random_seed: int,
    end_utc: str | None = None,
    evaluation_manifest_fingerprint: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "symbol": symbol.upper(),
        "timeframe": timeframe.upper(),
        "dataset_id_or_sha": dataset_sha256 or Path(dataset_ref).name,
        "strategy_family": strategy_family.lower(),
        "parameters": parameters,
        "evaluation_mode": evaluation_mode,
        "random_seed": int(random_seed),
    }
    if end_utc is not None or evaluation_manifest_fingerprint is not None:
        payload["end_utc"] = end_utc
        payload["evaluation_manifest_fingerprint"] = evaluation_manifest_fingerprint
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def classify_failure_categories(cycle_output: dict[str, Any]) -> tuple[list[str], bool, ResearchRegistryStatus]:
    """Deterministically map a research cycle output into canonical failure categories & research status."""
    categories: list[str] = []
    exec_sum = cycle_output.get("agent_execution_summary") or {}
    ev_sum = cycle_output.get("evidence_validation_summary") or {}
    bt_sum = cycle_output.get("backtest_summary") or {}
    bt_metrics = bt_sum.get("metrics") or {}
    oos_eval = cycle_output.get("out_of_sample_evaluation") or {}
    cost_sens = cycle_output.get("cost_sensitivity") or []
    wf = cycle_output.get("walk_forward") or {}
    holdout_exp = cycle_output.get("holdout_exposure") or {}
    spread_ctx = cycle_output.get("execution_cost_context") or {}

    # 1. Infrastructure / AI pipeline failures (NEVER interpreted as falsifying the market hypothesis!)
    if (
        int(exec_sum.get("timeout_count", 0)) > 0
        or int(exec_sum.get("budget_exhausted_count", 0)) > 0
        or int(exec_sum.get("no_usable_output_count", 0)) > 0
        or bool(exec_sum.get("budget_violation_detected", False))
    ):
        categories.append("provider_failure")
    if int(exec_sum.get("schema_failure_count", 0)) > 0 or int(exec_sum.get("truncated_count", 0)) > 0:
        categories.append("schema_failure")
    if int(ev_sum.get("total_contradictions", 0)) > 0:
        categories.append("evidence_contradiction")

    # 2. Data & holdout quality
    if bool(spread_ctx.get("missing_or_unreliable_spread_detected", False)):
        categories.append("data_quality_failure")
    if bool(holdout_exp.get("holdout_previously_inspected", False)) or bool(
        holdout_exp.get("overlapping_period_detected", False)
    ):
        categories.append("holdout_contamination")

    # 3. Sample size / insufficient evidence
    trade_count = int(bt_metrics.get("trade_count", 0))
    bars_processed = int(bt_metrics.get("bars_processed", 0))
    if trade_count < 20 or bars_processed < 3000:
        categories.append("insufficient_evidence")

    # 4. Risk limits
    max_dd = float(bt_metrics.get("max_drawdown_pct", 0.0))
    if bool(bt_sum.get("risk_halted", False)) or max_dd >= 15.0:
        categories.append("risk_limit_violation")

    # 5. Overfitting & strategy performance
    is_net = float(((oos_eval.get("in_sample") or {}).get("metrics") or {}).get("net_profit", 0.0))
    oos_net = float(((oos_eval.get("out_of_sample") or {}).get("metrics") or {}).get("net_profit", 0.0))
    anti_leakage_passed = bool(((oos_eval.get("anti_leakage_check") or {}).get("passed", True)))
    wf_pos = int(wf.get("positive_oos_folds", 0)) if isinstance(wf, dict) else 0
    wf_n = int(wf.get("n_folds", 0)) if isinstance(wf, dict) else 0
    if (is_net > 0 and oos_net < 0) or (wf_n > 0 and wf_pos <= wf_n // 2 and is_net > oos_net):
        categories.append("overfitting")

    # 6. Transaction costs
    total_costs = (
        float(bt_metrics.get("total_commission_usd", 0.0))
        + float(bt_metrics.get("total_spread_cost_usd", 0.0))
        + float(bt_metrics.get("total_slippage_cost_usd", 0.0))
    )
    cost_fragile = False
    if isinstance(cost_sens, list) and len(cost_sens) >= 2:
        base = next((r for r in cost_sens if r.get("cost_multiplier") == 1.0), cost_sens[0])
        stress = cost_sens[-1]
        if float(base.get("net_profit", 0.0)) > 0 and float(stress.get("net_profit", 0.0)) <= 0:
            cost_fragile = True
    full_net = float(bt_metrics.get("net_profit", 0.0))
    if cost_fragile or (full_net <= 0 and (full_net + total_costs) > 0):
        categories.append("excessive_transaction_costs")

    infra_failure = any(c in INFRASTRUCTURE_FAILURE_CATEGORIES for c in categories)
    if (not infra_failure) and (oos_net <= 0 or full_net <= 0):
        categories.append("strategy_failure")

    # Deduplicate while preserving deterministic order
    unique_cats = list(dict.fromkeys(categories))

    if not anti_leakage_passed:
        status: ResearchRegistryStatus = "rejected_invalid_methodology"
    elif infra_failure:
        # Infrastructure/provider/schema failures MUST NOT falsify the underlying market hypothesis!
        status = "inconclusive_infra_failure"
    elif "holdout_contamination" in unique_cats and oos_net > 0:
        status = "archived_contaminated_holdout"
    elif oos_net <= 0:
        status = "falsified_negative_evidence"
    else:
        status = "requires_extended_unseen_history"

    return unique_cats, infra_failure, status


class ResearchRegistryStore:
    """Persistent structured experiment registry & bounded follow-up proposal manager."""

    REGISTRY_REL_PATH = Path("research_memory/research_registry.json")
    PROPOSALS_REL_PATH = Path("research_memory/followup_proposals.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()

    def load_records(self) -> list[ResearchRegistryRecord]:
        path = self.storage.resolve_safe_path(self.REGISTRY_REL_PATH)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        return [ResearchRegistryRecord(**item) for item in raw]

    def save_records(self, records: list[ResearchRegistryRecord]) -> None:
        self.storage.atomic_write_json(self.REGISTRY_REL_PATH, [asdict(r) for r in records], overwrite=True)

    def load_proposals(self) -> list[FollowUpProposal]:
        path = self.storage.resolve_safe_path(self.PROPOSALS_REL_PATH)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        return [FollowUpProposal(**item) for item in raw]

    def save_proposals(self, proposals: list[FollowUpProposal]) -> None:
        self.storage.atomic_write_json(self.PROPOSALS_REL_PATH, [asdict(p) for p in proposals], overwrite=True)

    def check_duplicate_or_reconsideration(
        self,
        fingerprint: str,
        *,
        reconsideration_reason: str | None = None,
    ) -> tuple[bool, str | None, ResearchRegistryRecord | None]:
        """Prevent repeated queuing of identical experiments unless a documented reconsideration reason is supplied."""
        existing = next((r for r in reversed(self.load_records()) if r.experiment_fingerprint == fingerprint), None)
        if existing is None:
            return True, None, None

        cleaned_reason = (reconsideration_reason or "").strip()
        if len(cleaned_reason) >= 15:
            return True, None, existing

        return (
            False,
            (
                f"Identical experiment [{existing.strategy_family} {existing.parameters} on {existing.symbol} "
                f"{existing.timeframe}] was already evaluated (experiment_id={existing.experiment_id}, "
                f"status={existing.research_status}). Provide a documented reconsideration_reason (>= 15 chars "
                "citing new evidence, unseen data, assumptions, or methodology) to re-test."
            ),
            existing,
        )

    def register_cycle_outcome(
        self,
        cycle_output: dict[str, Any],
        *,
        experiment_id: str,
        dataset_ref: str,
        seed: int = 42,
        reconsideration_reason: str | None = None,
    ) -> ResearchRegistryRecord:
        """Persist structured registry record idempotently (replaces existing record with same experiment_id)."""
        records = self.load_records()
        msgs = cycle_output.get("messages") or []
        by_role = {m.get("role"): m for m in msgs if isinstance(m, dict)}
        analyst_p = (by_role.get("market_analyst") or {}).get("structured_payload") or {}
        spec_p = (by_role.get("strategy_researcher") or {}).get("structured_payload") or {}
        risk_p = (by_role.get("risk_analyst") or {}).get("structured_payload") or {}

        bt_sum = cycle_output.get("backtest_summary") or {}
        bt_metrics = bt_sum.get("metrics") or {}
        oos_eval = cycle_output.get("out_of_sample_evaluation") or {}
        wf_info = cycle_output.get("walk_forward") or {}
        eval_sep = cycle_output.get("evaluation_separation") or {}
        eval_man = cycle_output.get("evaluation_manifest") or {}
        holdout_exp = cycle_output.get("holdout_exposure") or {}

        symbol = str(bt_sum.get("symbol") or analyst_p.get("symbol") or "UNKNOWN").upper()
        timeframe = str(bt_sum.get("timeframe") or analyst_p.get("timeframe") or "H1").upper()
        strategy_family = str(spec_p.get("strategy_name") or bt_sum.get("strategy_name") or "unknown")
        parameters = dict(spec_p.get("parameters") or bt_sum.get("strategy_params") or {})
        eval_mode = str(eval_sep.get("evaluation_mode") or "regression_70_30")
        dataset_id = eval_sep.get("dataset_id")
        dataset_sha = eval_sep.get("dataset_sha256")

        has_pre_exposure_manifest = (
            eval_mode == "chronological_pre_exposure_60_20_20"
            or eval_man.get("exclusive_cutoff_utc") is not None
        )
        fingerprint = build_experiment_fingerprint(
            symbol=symbol,
            timeframe=timeframe,
            dataset_sha256=dataset_sha,
            dataset_ref=dataset_ref,
            strategy_family=strategy_family,
            parameters=parameters,
            evaluation_mode=eval_mode,
            random_seed=seed,
            end_utc=eval_man.get("exclusive_cutoff_utc") if has_pre_exposure_manifest else None,
            evaluation_manifest_fingerprint=(
                eval_man.get("evaluation_manifest_fingerprint") if has_pre_exposure_manifest else None
            ),
        )

        failure_cats, infra_fail, status = classify_failure_categories(cycle_output)

        ev_refs: list[str] = []
        for role_msg in msgs:
            sp = (role_msg or {}).get("structured_payload") or {}
            for r in sp.get("evidence_references") or []:
                if isinstance(r, str) and r not in ev_refs:
                    ev_refs.append(r)

        limitations = list(analyst_p.get("limitations") or [])
        for w in cycle_output.get("research_integrity_warnings") or []:
            if isinstance(w, str) and w not in limitations:
                limitations.append(w)

        record = ResearchRegistryRecord(
            record_id=f"reg-{uuid.uuid4().hex[:10]}",
            experiment_id=experiment_id,
            experiment_fingerprint=fingerprint,
            hypothesis_id=str(analyst_p.get("hypothesis_id") or f"HYP-{symbol}-{timeframe}"),
            symbol=symbol,
            timeframe=timeframe,
            strategy_family=strategy_family,
            parameters=parameters,
            dataset_id=dataset_id,
            dataset_sha256=dataset_sha,
            evaluation_mode=eval_mode,
            evaluation_period={
                "data_period_start_utc": eval_sep.get("data_period_start_utc"),
                "data_period_end_utc": eval_sep.get("data_period_end_utc"),
                "bar_count": eval_sep.get("bar_count"),
                "training_period": eval_sep.get("training_period"),
                "validation_period": eval_sep.get("validation_period"),
                "holdout_period": eval_sep.get("holdout_period"),
                "holdout_evaluated": eval_sep.get("holdout_evaluated", True),
            },
            evidence_references=ev_refs[:20],
            experiment_outcome={
                "cycle_status": cycle_output.get("cycle_status"),
                "degraded": bool(cycle_output.get("degraded", False)),
                "full_net_profit": bt_metrics.get("net_profit"),
                "in_sample_net_profit": ((oos_eval.get("in_sample") or {}).get("metrics") or {}).get("net_profit"),
                "oos_net_profit": ((oos_eval.get("out_of_sample") or {}).get("metrics") or {}).get("net_profit"),
                "benchmark_oos_net_profit": ((oos_eval.get("out_of_sample_benchmark") or {}).get("metrics") or {}).get(
                    "net_profit"
                ),
                "trade_count": bt_metrics.get("trade_count"),
                "oos_trade_count": ((oos_eval.get("out_of_sample") or {}).get("metrics") or {}).get("trade_count"),
                "walk_forward_positive_folds": wf_info.get("positive_oos_folds") if isinstance(wf_info, dict) else None,
                "walk_forward_total_folds": wf_info.get("n_folds") if isinstance(wf_info, dict) else None,
                "max_drawdown_pct": bt_metrics.get("max_drawdown_pct"),
                "profit_factor": bt_metrics.get("profit_factor"),
                "win_rate_pct": bt_metrics.get("win_rate_pct"),
                "risk_halted": bool(bt_sum.get("risk_halted", False)),
                "note": "Historical simulation result only; profitable backtests do not guarantee future performance.",
            },
            failure_categories=failure_cats,
            infrastructure_failure=infra_fail,
            risk_findings=list(risk_p.get("flags") or []),
            research_limitations=limitations[:12],
            provider_provenance={
                "requested_provider": cycle_output.get("requested_provider"),
                "agent_execution_summary": cycle_output.get("agent_execution_summary"),
                "api_usage": cycle_output.get("api_usage"),
            },
            holdout_exposure=dict(holdout_exp),
            research_status=status,
            reconsideration_reason=reconsideration_reason,
        )

        # Idempotent upsert by experiment_id
        updated = [r for r in records if r.experiment_id != experiment_id]
        updated.append(record)
        self.save_records(updated)
        return record

    def build_scope_aware_proposal_content(
        self,
        *,
        record: ResearchRegistryRecord,
        market_facts: dict[str, Any] | None = None,
    ) -> list[FollowUpProposal]:
        """Construct bounded, scope-aware, strictly non-auto-executed follow-up proposals without persisting."""
        proposals: list[FollowUpProposal] = []
        cats = set(record.failure_categories)
        autocorr_dir = (market_facts or {}).get("autocorr_direction", "unknown")
        scoped_ev = build_scope_aware_evidence_items(record)
        out = record.experiment_outcome or {}
        combined_net = float(out.get("full_net_profit") or 0.0)
        train_net = out.get("in_sample_net_profit")
        val_net = float(out.get("oos_net_profit") or 0.0)
        bench_net = out.get("benchmark_oos_net_profit")
        combined_trades = out.get("trade_count")
        val_trades = out.get("oos_trade_count")
        wf_pos = out.get("walk_forward_positive_folds")
        wf_tot = out.get("walk_forward_total_folds")

        combined_scope_text = (
            "the combined training and validation simulation"
            if record.evaluation_mode == "research_60_20_20"
            else "the full-sample regression simulation"
        )
        val_scope_text = (
            "the separate validation simulation"
            if record.evaluation_mode == "research_60_20_20"
            else "the out-of-sample partition"
        )
        combined_clause = _format_scope_outcome_clause(combined_scope_text, combined_net)
        val_clause = _format_scope_outcome_clause(val_scope_text, val_net)

        trade_detail = f" ({combined_trades} trades)" if isinstance(combined_trades, int) else ""
        train_detail = (
            f"; training partition: {_format_signed_usd(float(train_net))}"
            if isinstance(train_net, (int, float))
            else ""
        )
        val_trade_detail = f" across {val_trades} trades" if isinstance(val_trades, int) else ""
        bench_detail = (
            f" vs benchmark {_format_signed_usd(float(bench_net))}"
            if isinstance(bench_net, (int, float))
            else ""
        )
        wf_detail = (
            f" and weak walk-forward consistency ({wf_pos}/{wf_tot} positive folds)"
            if isinstance(wf_pos, int) and isinstance(wf_tot, int) and wf_tot > 0
            else ""
        )

        # Build an unambiguous, scope-separated summary sentence covering combined vs validation signs!
        if combined_net < -1e-9 and val_net > 1e-9:
            scope_summary_obs = (
                f"The {record.strategy_family} strategy ({record.parameters}) {combined_clause}{trade_detail}{train_detail}. "
                f"Although {val_scope_text} gained ${val_net:.2f} (+${val_net:.2f}){val_trade_detail}{bench_detail}, "
                f"its small sample{wf_detail} provides insufficient evidence of robustness."
            )
        elif combined_net > 1e-9 and val_net < -1e-9:
            scope_summary_obs = (
                f"Although the {record.strategy_family} strategy ({record.parameters}) {combined_clause}{trade_detail}{train_detail}, "
                f"{val_scope_text} lost ${abs(val_net):.2f} (-${abs(val_net):.2f}){val_trade_detail}{bench_detail}{wf_detail}, "
                "indicating potential in-sample overfitting."
            )
        else:
            scope_summary_obs = (
                f"The {record.strategy_family} strategy ({record.parameters}) {combined_clause}{trade_detail}{train_detail}, "
                f"and {val_clause}{val_trade_detail}{bench_detail}{wf_detail}."
            )

        base_unproven = [
            "No strategy family is proven profitable or robust by this historical sample.",
            "Final 20% protected holdout remains locked and untested; multi-year unseen history is still required.",
        ]
        ev_refs = list(dict.fromkeys(
            [item["evidence_id"] for item in scoped_ev]
            + (record.evidence_references[:5] or [f"experiment:{record.experiment_id}"])
        ))

        if record.infrastructure_failure:
            proposals.append(
                FollowUpProposal(
                    proposal_id=f"prop-{uuid.uuid4().hex[:8]}",
                    source_experiment_id=record.experiment_id,
                    symbol=record.symbol,
                    timeframe=record.timeframe,
                    proposed_strategy_family=record.strategy_family,
                    proposed_parameters=dict(record.parameters),
                    evaluation_mode="research_60_20_20",
                    supporting_observations=[
                        f"Prior run failed due to infrastructure categories: {', '.join(sorted(cats & INFRASTRUCTURE_FAILURE_CATEGORIES))}.",
                        "Infrastructure errors do not falsify the underlying market hypothesis.",
                    ],
                    explicit_assumptions=[
                        "Underlying deterministic backtest engine remains unchanged.",
                        "Re-run requires explicit operator approval and healthy provider/schema controls.",
                    ],
                    falsification_criteria="Falsified only after a clean, non-degraded validation run yields non-positive net profit or PF < 1.0.",
                    evidence_references=ev_refs,
                    reason_for_testing="Re-evaluate hypothesis cleanly without infrastructure/provider degradation.",
                    scoped_evidence=scoped_ev,
                    what_remains_unproven=base_unproven,
                )
            )
        elif "risk_limit_violation" in cats:
            proposals.append(
                FollowUpProposal(
                    proposal_id=f"prop-{uuid.uuid4().hex[:8]}",
                    source_experiment_id=record.experiment_id,
                    symbol=record.symbol,
                    timeframe=record.timeframe,
                    proposed_strategy_family=record.strategy_family,
                    proposed_parameters=dict(record.parameters),
                    evaluation_mode="research_60_20_20",
                    supporting_observations=[
                        scope_summary_obs,
                        f"Prior {record.strategy_family} run triggered elevated drawdown ({out.get('max_drawdown_pct')}%).",
                        f"Risk findings recorded: {', '.join(record.risk_findings[:3]) or 'elevated drawdown'}.",
                    ],
                    explicit_assumptions=[
                        "Reducing lot exposure and evaluating strictly on train/validation partitions isolates signal quality from leverage blow-up.",
                    ],
                    falsification_criteria="Falsified if risk-scaled validation run still exhibits max drawdown >= 15% or negative validation net profit.",
                    evidence_references=ev_refs,
                    reason_for_testing="Test whether drawdown was driven by excessive notional exposure rather than signal structure.",
                    scoped_evidence=scoped_ev,
                    what_remains_unproven=base_unproven,
                )
            )
        elif "strategy_failure" in cats:
            # Discipline: NEVER claim breakout failure proves ma_crossover or mean reversion will succeed!
            if record.strategy_family == "breakout" and autocorr_dir == "positive":
                next_strat = "ma_crossover"
                next_params = {"fast_window": 20, "slow_window": 60, "allow_short": True}
                obs = [
                    scope_summary_obs,
                    "A moving-average crossover may be investigated as a separate hypothesis to test whether slower trend filtering reduces whipsaw sensitivity; failure of breakout does NOT prove that moving-average crossover or mean reversion will succeed.",
                ]
                reason = "Investigate slower moving-average trend filtering as a separate, falsifiable hypothesis on training/validation partitions without claiming breakout failure proves alternative strategies will succeed."
                unproven = base_unproven + [
                    "Whether a moving-average crossover or mean-reversion rule improves risk-adjusted returns remains completely unproven.",
                ]
            elif autocorr_dir == "negative" and record.strategy_family != "rsi_signal":
                next_strat = "rsi_signal"
                next_params = {"window": 14, "oversold": 30.0, "overbought": 70.0, "exit_mid": 50.0, "allow_short": True}
                obs = [
                    scope_summary_obs,
                    "Observed negative lag-1 autocorrelation in training data motivates testing a causal RSI mean-reversion baseline as a separate hypothesis.",
                ]
                reason = "Test causal Wilder RSI mean-reversion baseline motivated by observed negative training lag-1 autocorrelation."
                unproven = base_unproven + [
                    "Whether negative lag-1 autocorrelation persists net of transaction costs remains unproven.",
                ]
            else:
                next_strat = "buy_and_hold"
                next_params = {}
                obs = [
                    scope_summary_obs,
                    f"Active strategy [{record.strategy_family}] lacked consistent positive performance on {record.symbol} {record.timeframe}; acquire extended unseen multi-year history (>180 days) before proposing further active timing rules.",
                ]
                reason = "Establish passive benchmark reference on unseen extended historical data before proposing new active timing rules."
                unproven = base_unproven + [
                    "Whether any active timing strategy adds value over passive exposure on multi-year unseen data remains unproven.",
                ]

            proposals.append(
                FollowUpProposal(
                    proposal_id=f"prop-{uuid.uuid4().hex[:8]}",
                    source_experiment_id=record.experiment_id,
                    symbol=record.symbol,
                    timeframe=record.timeframe,
                    proposed_strategy_family=next_strat,
                    proposed_parameters=next_params,
                    evaluation_mode="research_60_20_20",
                    supporting_observations=obs,
                    explicit_assumptions=[
                        "Must execute in research_60_20_20 mode with final holdout locked until validation passes.",
                        "Effective simulated spread includes configured fallback spread on zero-spread bars.",
                    ],
                    falsification_criteria="Falsified if combined or validation net profit <= 0, profit factor <= 1.0, or cost sensitivity at 1.5x turns negative.",
                    evidence_references=ev_refs,
                    reason_for_testing=reason,
                    scoped_evidence=scoped_ev,
                    what_remains_unproven=unproven,
                )
            )
        elif "holdout_contamination" in cats or "insufficient_evidence" in cats:
            proposals.append(
                FollowUpProposal(
                    proposal_id=f"prop-{uuid.uuid4().hex[:8]}",
                    source_experiment_id=record.experiment_id,
                    symbol=record.symbol,
                    timeframe=record.timeframe,
                    proposed_strategy_family=record.strategy_family,
                    proposed_parameters=dict(record.parameters),
                    evaluation_mode="research_60_20_20",
                    supporting_observations=[
                        scope_summary_obs,
                        "Prior result occurred on a short or previously inspected historical window and cannot establish independent durability.",
                        f"Active failure/warning categories: {', '.join(sorted(cats))}.",
                    ],
                    explicit_assumptions=[
                        "Requires newly ingested unseen multi-year historical data (>180 days) with zero period overlap.",
                        "Final 20% holdout remains locked until validation criteria pass.",
                    ],
                    falsification_criteria="Falsified if unseen validation partition yields negative net profit, PF <= 1.0, or cost fragility at 1.5x.",
                    evidence_references=ev_refs,
                    reason_for_testing="Re-test on genuinely unseen extended historical data because short or contaminated holdouts cannot confirm edge.",
                    scoped_evidence=scoped_ev,
                    what_remains_unproven=base_unproven,
                )
            )
        return proposals

    def generate_follow_up_proposals(
        self,
        *,
        record: ResearchRegistryRecord,
        market_facts: dict[str, Any] | None = None,
    ) -> list[FollowUpProposal]:
        """Generate and persist bounded, scope-aware, strictly non-auto-executed follow-up proposals."""
        proposals = self.build_scope_aware_proposal_content(record=record, market_facts=market_facts)
        if proposals:
            existing = self.load_proposals()
            # Keep bounded recent list (max 50 proposals)
            merged = (existing + proposals)[-50:]
            self.save_proposals(merged)
        return proposals

    def create_superseded_correction_proposal(
        self,
        *,
        original_proposal_id: str,
        record: ResearchRegistryRecord,
        market_facts: dict[str, Any] | None = None,
        correction_reason: str,
    ) -> FollowUpProposal:
        """Preserve an existing proposal verbatim for audit and append a versioned, scope-aware superseding proposal."""
        proposals = self.load_proposals()
        original = next((p for p in proposals if p.proposal_id == original_proposal_id), None)
        if original is None:
            raise ValueError(f"Proposal [{original_proposal_id}] not found.")

        # Idempotent guard: return existing superseding correction if already created
        if original.superseded_by_proposal_id:
            existing_corr = next(
                (p for p in proposals if p.proposal_id == original.superseded_by_proposal_id),
                None,
            )
            if existing_corr is not None:
                return existing_corr

        rebuilt = self.build_scope_aware_proposal_content(record=record, market_facts=market_facts)
        if not rebuilt:
            raise ValueError(f"Unable to build corrected proposal for record [{record.record_id}].")
        corrected = rebuilt[0]
        corrected.proposal_version = int(original.proposal_version) + 1
        corrected.supersedes_proposal_id = original.proposal_id
        corrected.correction_reason = correction_reason
        corrected.status = "proposed_pending_approval"
        corrected.auto_execute = False

        # Preserve original wording untouched; mark status as superseded and link to corrected v2 proposal
        original.status = "superseded"
        original.superseded_by_proposal_id = corrected.proposal_id
        original.correction_reason = correction_reason

        merged = (proposals + [corrected])[-50:]
        self.save_proposals(merged)
        return corrected

    def summarize(self) -> dict[str, Any]:
        records = self.load_records()
        proposals = self.load_proposals()
        failure_counts: dict[str, int] = {}
        status_counts: dict[str, int] = {}
        for r in records:
            status_counts[r.research_status] = status_counts.get(r.research_status, 0) + 1
            for c in r.failure_categories:
                failure_counts[c] = failure_counts.get(c, 0) + 1
        return {
            "total_records": len(records),
            "counts_by_status": status_counts,
            "counts_by_failure_category": failure_counts,
            "recent_records": [asdict(r) for r in reversed(records[-10:])],
            "pending_proposals_count": sum(1 for p in proposals if p.status == "proposed_pending_approval"),
            "recent_proposals": [asdict(p) for p in reversed(proposals[-10:])],
        }
