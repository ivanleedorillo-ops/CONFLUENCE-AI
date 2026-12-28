"""Bounded, explicitly authorized execution of one frozen training-only plan."""

from dataclasses import asdict, replace
from datetime import UTC, datetime
import json
from pathlib import Path

from agents.matched import CUTOFF, digest, seal
from agents.memory import ResearchMemoryStore
from agents.multiple_testing import TrialRegistryStore
from agents.process_lock import WorkerLockManager
from agents.training_plan import GOLD, grid, proposal, training_data
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import run_cost_sensitivity
from engine.storage import ResearchStorage


def score(train, storage, details, plan_id):
    """All prices come from the checked training slice. Reuse each baseline result."""
    engine = DeterministicBacktester()
    trials = TrialRegistryStore(storage)
    candidates = list(grid())

    def account(config, label):
        trials.record_event(
            event_type="actual_strategy_evaluation",
            symbol="XAUUSD",
            timeframe="M15",
            evaluation_protocol=details["protocol"],
            exclusive_cutoff_utc=CUTOFF,
            experiment_id=plan_id,
            dataset_sha256=details["sha256"],
            notes=label,
            strategy_spec_id=digest(asdict(config)),
            canonical_experiment_fingerprint=digest([plan_id, label, asdict(config)]),
        )

    passive = replace(candidates[0], strategy_name="buy_and_hold", strategy_params={})
    account(passive, "passive_long")
    benchmark = engine.run(train, passive).metrics.net_profit
    rows = []
    for index, config in enumerate(candidates):
        account(config, f"training:{index}")
        metrics = engine.run(train, config).metrics
        reason = None
        if metrics.trade_count < 30:
            reason = "insufficient_sample"
        elif metrics.max_drawdown_pct >= 20:
            reason = "excessive_drawdown"
        elif metrics.net_profit <= benchmark:
            reason = "benchmark_underperformance"
        rows.append(
            dict(
                candidate=index,
                trades=metrics.trade_count,
                net=metrics.net_profit,
                excess=metrics.net_profit - benchmark,
                dd=metrics.max_drawdown_pct,
                failure=reason,
            )
        )
    eligible = [r for r in rows if r["trades"] >= 30 and r["dd"] < 20]
    best = max(eligible, key=lambda row: row["excess"], default=None)
    stress = None
    if best:
        selected = candidates[best["candidate"]]
        account(selected, "selected_cost_stress")
        stress = run_cost_sensitivity(train, selected, multipliers=(1.5,))[0][
            "net_profit"
        ]
    if not best:
        outcome = "inconclusive"
    elif best["excess"] <= 0 or stress <= 0:
        outcome = "falsified"
    else:
        outcome = "supported_in_sample"
    return dict(
        plan=plan_id,
        scope="training_only",
        benchmark=benchmark,
        rows=rows,
        selected=best,
        stress_net=stress,
        outcome=outcome,
        validation_evaluated=False,
        holdout_evaluated=False,
        promotion=False,
    )


def execute(storage, approved):
    """The local operator must provide the full frozen identity. No default execution."""
    if (
        not approved
        or len(approved) != 64
        or any(c not in "0123456789abcdef" for c in approved)
    ):
        raise PermissionError("Exact training plan approval required")
    folder = storage.root / "experiments" / "training_plans"
    lock = WorkerLockManager(storage)
    owner = lock.acquire(worker_id="training-study")
    try:
        train, source = training_data(storage, GOLD)
        plan = proposal(source)
        if (
            digest(plan) != approved
            or json.loads((folder / (approved + ".json")).read_bytes()) != plan
        ):
            raise PermissionError("Training plan has changed")
        run = folder / approved
        seal(run, "authorization", dict(plan=approved, scope="training_only"))
        with (run / "started").open("x") as marker:
            marker.write(datetime.now(UTC).isoformat())
        result = score(train, storage, source, approved)
        seal(run, "outcome", result)
        seal(
            run,
            "completion",
            dict(
                plan=approved, result=digest(result), training=source["training_hash"]
            ),
        )
        return result
    finally:
        lock.release(owner.owner_id)


def finalize(storage, approved, verified_clock):
    """Append only after verifying the result's provenance and historical clock mapping."""
    if (
        not verified_clock
        or len(approved) != 64
        or any(c not in "0123456789abcdef" for c in approved)
    ):
        raise PermissionError("Verified temporal provenance required")
    folder = storage.root / "experiments" / "training_plans" / approved
    lock = WorkerLockManager(storage)
    owner = lock.acquire(worker_id="training-memory")
    try:
        _, source = training_data(storage, GOLD)
        evidence = json.loads((folder / "outcome.json").read_bytes())
        completion = json.loads((folder / "completion.json").read_bytes())
        if completion != dict(
            plan=approved, result=digest(evidence), training=source["training_hash"]
        ):
            raise ValueError("Result digest mismatch")
        proof = json.loads((folder / "clock_verification.json").read_bytes())
        if (
            digest(proof) != verified_clock
            or proof.get("dataset_sha256") != source["sha256"]
            or proof.get("training_hash") != source["training_hash"]
            or proof.get("verified_utc") is not True
            or not proof.get("authority")
            or not proof.get("evidence_reference")
            or proof.get("method")
            not in {"independent_event_match", "documented_server_schedule"}
        ):
            raise PermissionError("Missing independently reviewed time evidence")
        trials = [
            t
            for t in TrialRegistryStore(storage).read_all()
            if t.experiment_id == approved
        ]
        if (
            digest(proposal(source)) != approved
            or evidence["plan"] != approved
            or evidence["scope"] != "training_only"
            or evidence["validation_evaluated"]
            or evidence["holdout_evaluated"]
            or evidence["promotion"]
            or len(evidence["rows"]) != 63
            or len(trials) != 64 + int(evidence["selected"] is not None)
            or any(
                t.touches_validation
                or t.touches_protected_holdout
                or t.dataset_sha256 != source["sha256"]
                for t in trials
            )
        ):
            raise ValueError("Unverified training result")
        memory = ResearchMemoryStore(storage)
        if any(item.experiment_id == approved for item in memory.read_all()):
            raise ValueError("Already recorded")
        period = source["parts"]["training"]
        return memory.record(
            category="verified_observation",
            epistemic_label="backtest_result",
            agent="deterministic-backtester",
            symbol="XAUUSD",
            timeframe="M15",
            experiment_id=approved,
            dataset_id=source["dataset"],
            dataset_sha256=source["sha256"],
            actual_evidence_period=period,
            training_period=period,
            data_period_start_utc=period["start_utc"],
            data_period_end_utc=period["end_utc"],
            evidence_availability_utc=datetime.now(UTC).isoformat(),
            evaluation_mode=source["protocol"],
            evaluation_manifest_fingerprint=approved,
            exclusive_cutoff_utc=CUTOFF,
            partition_classification="in_sample_training_only",
            evaluation_stage="in_sample_evaluation",
            evidence_origin="deterministic_backtest",
            evidence_classification="in_sample_safe",
            cycle_status="completed",
            cycle_finalization_state="finalized_completed",
            research_completeness="completed_cycle",
            execution_outcome="local_deterministic",
            execution_classification="deterministic_engine",
            evidence_validation_status="passed",
            evidence_references=[
                "dataset:" + source["dataset"],
                "experiment:" + approved,
                "result:" + digest(evidence),
            ],
            summary=f"Retrospective XAUUSD M15 training study. {evidence['outcome']}. "
            f"Selected {evidence['selected']}. Stress net {evidence['stress_net']}.",
            evidence=dict(
                scope="training_only",
                result_sha256=digest(evidence),
                clock_proof=verified_clock,
                historical_decision_available=False,
                failures=[row["failure"] for row in evidence["rows"]],
            ),
        )
    finally:
        lock.release(owner.owner_id)


if __name__ == "__main__":
    import argparse
    from engine.paper.__main__ import constrain

    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--approve", required=True)
    args = parser.parse_args()
    if not args.root.is_absolute() or not args.root.is_dir():
        parser.error("Mounted absolute data root required")
    constrain(1, 2048)
    print(json.dumps(execute(ResearchStorage(args.root), args.approve), indent=2))
