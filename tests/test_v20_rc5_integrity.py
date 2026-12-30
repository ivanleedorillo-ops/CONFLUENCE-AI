from dataclasses import replace
import pytest

from agents.evidence_review_rc4 import CausalReviewedEvidenceRetriever
from engine.execution.operation_status import operation_status
from engine.research.cost_stress import run_execution_aware_cost_stress
from engine.research.financing import FinancingScenarioPolicy
from engine.research.lineage import ResearchLineageRegistry
from engine.research.qualification import (
    trial_accounting,
    dependence,
    compare_benchmarks,
    screen,
)
from test_v20_rc3_research_intelligence import (
    _synthetic_ohlcv,
    _xau_spec,
    MovingAverageCrossoverStrategy,
    ResearchLifecyclePolicy,
    ResearchRiskPolicyV3,
    ReplayV3Config,
    run_research_v3_replay,
)


def inputs():
    return dict(
        df=_synthetic_ohlcv(260),
        strategy=MovingAverageCrossoverStrategy(
            {"fast_window": 8, "slow_window": 20, "direction_mode": "bidirectional"}
        ),
        spec=_xau_spec(),
        risk_policy=ResearchRiskPolicyV3(max_spread_price=0.25),
        lifecycle_policy=ResearchLifecyclePolicy(),
        config=ReplayV3Config(target_rr=2, rearm_pullback_sma_window=8),
        warmup_len=30,
    )


def stress(data):
    args = dict(data)
    args["base_config"] = args.pop("config")
    args["base_spec"] = args.pop("spec")
    return run_execution_aware_cost_stress(**args, multipliers=(1.0, 1.5))


@pytest.mark.parametrize(
    "mode", ["STATE_REENTRY", "EDGE_TRIGGERED_ENTRY", "CONFIRMED_REARM_ENTRY"]
)
@pytest.mark.parametrize("direction", ["long_only", "short_only", "bidirectional"])
@pytest.mark.parametrize("fixed", [None, 0.01])
def test_cost_stress_exact_parity_and_frozen_controls(mode, direction, fixed):
    data = inputs()
    data["config"] = replace(
        data["config"],
        entry_mode=mode,
        allowed_direction=direction,
        fixed_lots=fixed,
        financing_policy=FinancingScenarioPolicy(
            mode="conservative_sensitivity_scenario", long_swap_usd_per_lot_day=-5
        ),
    )
    before = data["df"].copy()
    base = run_research_v3_replay(**data)
    first, second = stress(data)["scenarios"]
    assert first["coverage"] == base["coverage"]
    assert first["net_profit_usd"] == base["net_profit_usd"]
    assert first["rejection_counts"] == base["rejection_counts"]
    assert first["configuration_audit"]["actual_changed_fields"] == []
    assert (
        second["configuration_audit"]["parent_sha256"]
        == first["configuration_audit"]["stressed_sha256"]
    )
    assert data["df"].equals(before)
    assert data["risk_policy"].max_spread_price == 0.25


def test_non_cost_difference_blocks(monkeypatch):
    import engine.research.cost_stress as costs

    monkeypatch.setattr(
        costs,
        "replace",
        lambda cfg, **patch: replace(cfg, entry_mode="EDGE_TRIGGERED_ENTRY", **patch),
    )
    with pytest.raises(ValueError, match="COST_STRESS_CONFIGURATION_MISMATCH"):
        stress(inputs())


def test_lineage(tmp_path):
    registry = ResearchLineageRegistry(tmp_path)
    data = dict(
        family="trend",
        instrument="XAUUSD",
        timeframe="H1",
        partition="dev",
        risk={"cap": 0.5},
        spec={
            "commission_per_lot_round_turn": 7,
            "slippage_price_each_way": 0.05,
            "other_cost_per_lot": 0,
        },
        config={"entry_mode": "STATE_REENTRY", "financing_policy": None},
    )
    args = dict(operation="op", trial="t", parent_operation="prior", parent_trial="p")
    other = dict(data, instrument="EURUSD")
    with pytest.raises(ValueError, match="False lineage"):
        registry.register(
            data,
            other,
            **args,
            relationship="MATCHED_SINGLE_FACTOR",
            registered=["instrument"],
        )
    registry.register(
        data, other, **args, relationship="UNRELATED", registered=["instrument"]
    )
    with pytest.raises(FileExistsError):
        registry.register(
            data, data, **args, relationship="EXACT_REPRODUCTION", registered=[]
        )


def test_coverage_and_diagnostics():
    data = inputs()
    data["risk_policy"] = ResearchRiskPolicyV3(
        max_spread_price=2, max_drawdown_halt_pct=0.01
    )
    data["lifecycle_policy"] = ResearchLifecyclePolicy(max_drawdown_halt_pct=0.01)
    report = run_research_v3_replay(**data)
    coverage = report["coverage"]
    assert (
        coverage["coverage_pct"] < 100
        and coverage["termination"] == "RISK_POLICY_TERMINATION"
    )
    assert coverage["actual_end_utc"] < coverage["intended_end_utc"]
    assert coverage["drawdown_halt_utc"] == coverage["actual_end_utc"]
    assert (
        dependence(report["trades"], termination=coverage["termination"])["trades"]
        == report["total_trades"]
    )
    comp = compare_benchmarks(report, frozen_scaled_net=2, full_net=12, matched_net=6)
    assert comp["frozen_scaled_excess"] != comp["full_period_excess"]


def test_trial_count_and_qualification():
    counts = trial_accounting(
        [
            {"kind": kind, "id": id}
            for kind, id in [
                ("executed", "a"),
                ("partition", "a"),
                ("partition", "a"),
                ("stress", "a"),
                ("reserved", "b"),
                ("failed", "c"),
            ]
        ],
        prior_count=131,
    )
    assert counts["binding_count"] == 133
    data = dict(total_trades=80, net_profit_usd=3, max_drawdown_pct=2)
    res = screen(
        data,
        dict(data, total_trades=28),
        stress=None,
        holm=dict(reject_null=False, holm_adjusted_p_value=None),
        bootstrap=dict(block_length=5, resamples=2000, ci95_low=1),
        dsr={},
        benchmark_passed=True,
        risk=ResearchRiskPolicyV3(),
        integrity=dict(no_leakage=True, execution_consistency=True, reproducible=True),
    )
    assert res["status"] == "INCONCLUSIVE"
    assert {k[:2] for k in res["failed_gates"]} == {"G2", "G4", "G6"}


def test_dashboard_missing_and_tampered(tmp_path):
    assert operation_status(tmp_path, "fixture")["status"] == "UNAVAILABLE"
    archive = tmp_path / "archives/operation07_live_ai_targeted_research_fixture"
    archive.mkdir(parents=True)
    (archive / "operation07_final_report.json").write_text("{}")
    assert operation_status(tmp_path, "fixture")["status"] == "RECONCILIATION_REQUIRED"


def test_exact_scope_and_holdout_exclusion():
    from agents.research_context import compact_prompt
    import json

    record = dict(
        memory_proposal_id="one",
        operation_id="sample",
        strategy_id="ma:XAUUSD_H1",
        review_disposition="REVIEWED_SCOPE_RESTRICTED",
        category="REJECTED_HYPOTHESIS",
        dataset_provenance=dict(holdout_accessed=False, configuration_sha256="a" * 64),
        permitted_temporal_scope={
            "partition": "training",
            "evidence_available_utc": "2025-01-01T00:00:00Z",
        },
        evidence_references=["ev:1"],
        verified_metrics={"net": -4},
        research_conclusion="Failed in this sample",
        confidence_limitations=["Small sample"],
        invalidation_conditions=["New evidence"],
    )
    scope = dict(instrument="XAUUSD", timeframe="H1", strategy_family="ma")
    cutoff = "2026-01-01T00:00:00Z"
    records = [
        record,
        dict(record, memory_proposal_id="other", strategy_id="ma:EURUSD_H1"),
        dict(
            record,
            memory_proposal_id="locked",
            dataset_provenance={"holdout_accessed": True},
        ),
        dict(
            record,
            memory_proposal_id="pending",
            review_disposition="PROPOSED_PENDING_REVIEW",
        ),
        dict(record, memory_proposal_id="ops", category="OPERATIONAL_LESSON"),
    ]
    result = CausalReviewedEvidenceRetriever(records).retrieve(
        **scope, decision_timestamp_utc=cutoff, include_scope_restricted=True
    )
    assert result["records"] == [record]
    assert len(result["candidates"]) == 5
    prompt = compact_prompt(
        "market_analyst",
        "system",
        {},
        output=600,
        reviewed=records,
        scope=scope,
        cutoff=cutoff,
    )
    assert [x["id"] for x in json.loads(prompt)["evidence"]] == ["one"]
    assert "Small sample" in prompt


def test_matching_single_factor():
    from engine.research.lineage import lineage

    data = dict(
        family="trend",
        instrument="XAUUSD",
        timeframe="H1",
        partition="dev",
        risk={"cap": 0.5},
        spec={
            "commission_per_lot_round_turn": 7,
            "slippage_price_each_way": 0.05,
            "other_cost_per_lot": 0,
        },
        config={"entry_mode": "STATE_REENTRY", "financing_policy": None},
    )
    child = dict(data, config=dict(data["config"], entry_mode="EDGE_TRIGGERED_ENTRY"))
    rec = lineage(
        data,
        child,
        operation="b",
        trial="2",
        parent_operation="a",
        parent_trial="1",
        relationship="MATCHED_SINGLE_FACTOR",
        registered=["config.entry_mode"],
    )
    assert rec["child_sha256"] != rec["parent_sha256"]


def test_diagnostic_only_risk_sensitivity():
    data = inputs()
    data["risk_policy"] = ResearchRiskPolicyV3(
        max_spread_price=2, max_drawdown_halt_pct=0.01
    )
    data["lifecycle_policy"] = ResearchLifecyclePolicy(max_drawdown_halt_pct=0.01)
    baseline = run_research_v3_replay(**data)
    diagnostic = dict(
        data,
        risk_policy=ResearchRiskPolicyV3(max_spread_price=2, max_drawdown_halt_pct=20),
        lifecycle_policy=ResearchLifecyclePolicy(max_drawdown_halt_pct=20),
    )
    comparison = run_research_v3_replay(**diagnostic)
    assert baseline["bars_processed"] < comparison["bars_processed"]
    assert data["lifecycle_policy"].max_drawdown_halt_pct == 0.01
