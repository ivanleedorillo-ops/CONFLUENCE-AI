"""One local stop-distance investigation per explicit, fingerprint-bound authorization.
Run in a separate process. Never edits the active strategy or invokes a provider.
"""

import json
import time
from dataclasses import asdict, replace
from datetime import UTC, datetime

from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.hypothesis_ledger import HypothesisLedgerStore
from agents.matched import CUTOFF, digest, seal
from agents.training_plan import training_data
from agents.multiple_testing import TrialRegistryStore
from .candidates import PROPOSALS, configure, variations
from agents.process_lock import WorkerLockManager
from agents.strategy_lineage import StrategyLineageRegistry
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import run_cost_sensitivity
from engine.data.protocol import PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE

from .store import Session, connect


def partitions(storage, task):
    train, details = training_data(storage, task)
    return (
        train,
        None,
        {
            "source_dataset_sha256": details["sha256"],
            "training_partition": details["parts"]["training"],
            "training_hash": details["training_hash"],
        },
    )


def prepare(storage, sid, trade_id, variant="atr"):
    db = connect(storage.root)
    try:
        session = Session(db, sid)
        trade = json.loads(
            db.execute(
                "select body from trades where session=? and trade=?", (sid, trade_id)
            ).fetchone()[0]
        )
        if (
            session.policy.version != "ma20-60-v1"
            or not session.s["halt"]
            or session.s["positions"]
            or trade["quality"] != "observed"
            or (variant == "atr" and trade["reason"] != "stop")
            or session.policy.stop != "atr"
            or session.policy.distance != 2.5
        ):
            raise ValueError("Requires a finished, reconciled ATR 2.5 stop case")
        # Monotone exposure marker, never reset or used for independent claims.
        if not session.s["exposed"]:
            with db:
                db.execute(
                    "update sessions set state=json_set(state,'$.exposed',json('true')),revision=revision+1 where id=?",
                    (sid,),
                )
    finally:
        db.close()
    _, _, manifest = partitions(storage, "XAUUSD_M15")
    boundary = min(
        datetime.fromisoformat(manifest["training_partition"]["end_utc"]),
        datetime.fromtimestamp(trade["evidence"]["ms"] / 1000, UTC),
    )
    if boundary < datetime.fromisoformat(manifest["training_partition"]["end_utc"]):
        raise ValueError("Training window extends beyond the original decision")
    memory = AdaptiveResearchMemoryEngine(storage).retrieve_adaptive_findings(
        symbol="XAUUSD", timeframe="M15", exclude_after_evidence_utc=boundary
    )
    refs = ["trade:" + sid + ":" + str(trade_id)] + [
        "memory:" + x["entry_id"] for x in memory["findings"] if x["timeframe"] == "M15"
    ]
    params = dict(
        fast_window=20, slow_window=60, direction_mode="bidirectional", allow_short=True
    )
    cfg = BacktestConfig(
        "XAUUSD",
        "M15",
        "ma_crossover",
        params,
        CostModel(slippage_points=5),
        RiskConfig(fixed_lots=0.02, stop_loss_atr_mult=2.5, take_profit_atr_mult=5),
    )
    (mutation,) = [
        x
        for x in PROPOSALS
        if (x.category == variant and variant != "direction")
        or (x.category == "direction" and x.value == variant)
    ]
    if mutation.category in {"time", "regime"}:
        candidates = variations(
            trade["version"], asdict(cfg), refs[0], manifest["source_dataset_sha256"]
        )
        item = next(row for row in candidates if row["change"]["category"] == variant)
        item.update(session=sid, trade=trade_id, refs=refs)
        item["id"] = digest(item)
        seal(storage.root / "experiments" / "post_trade" / item["id"], "proposal", item)
        return item
    candidate = configure(cfg, mutation)
    data = manifest["source_dataset_sha256"]
    key = digest(
        [
            trade["version"],
            asdict(cfg),
            asdict(candidate),
            data,
            CUTOFF,
            manifest.get("training_hash"),
        ]
    )
    plan = dict(
        parent=trade["version"],
        child="candidate-" + key[:16],
        session=sid,
        trade=trade_id,
        dataset=data,
        refs=refs,
        base=asdict(cfg),
        candidate=asdict(candidate),
        key=key,
        mutation=mutation.hypothesis,
        variant=variant,
        scope="training_only",
        training_hash=manifest.get("training_hash"),
        benchmark="passive_long",
        risk="maximum_drawdown_pct",
        max_evaluations=5,
        promotion=False,
        criteria=mutation.falsification,
        classification="pending",
    )
    token = digest(plan)
    plan["id"] = token
    directory = storage.root / "experiments" / "post_trade" / token
    seal(directory, "proposal", plan)
    ledger = HypothesisLedgerStore(storage)
    if not ledger.get("hyp-" + token[:16]):
        ledger.propose(
            symbol="XAUUSD",
            timeframe="M15",
            eligible_evidence_references=refs,
            parent_strategy_version=trade["version"],
            hypothesis_uuid="hyp-" + token[:16],
            proposed_mechanism=plan["mutation"],
            explicit_assumptions=[
                "Single trade supplies no causal evidence",
                "Training subset, fixed lots",
            ],
            search_space_boundaries=dict(cutoff=CUTOFF, mutation=mutation.model_dump()),
            primary_evaluation_metric="training_excess_net_vs_passive_long",
            falsification_criteria=plan["criteria"],
            evidence_availability_utc=boundary.isoformat(),
        )
        StrategyLineageRegistry(storage).record_edge(
            parent_strategy_id=trade["version"],
            child_strategy_id=plan["child"],
            mutation_type={
                "entry": "window_adjustment",
                "direction": "directional_ablation",
                "atr": "simulated_stop_loss_addition",
                "target": "simulated_take_profit_addition",
                "spread": "execution_cost_sensitivity",
                "execution": "execution_cost_sensitivity",
            }[mutation.category],
            parameter_changes=mutation.model_dump(),
            motivating_evidence_refs=refs,
            experiment_id=token,
            canonical_experiment_fingerprint=key,
            dataset_sha256=data,
            symbol="XAUUSD",
            timeframe="M15",
            evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            exclusive_cutoff_utc=CUTOFF,
            cost_model=asdict(candidate.cost_model),
            risk_config=asdict(candidate.risk_config),
        )
    return plan


def compare_training(train, base, candidate, variant="atr", account=lambda label: None):
    engine = DeterministicBacktester()
    benchmark = replace(
        base,
        strategy_name="buy_and_hold",
        strategy_params={},
        risk_config=replace(
            base.risk_config, stop_loss_atr_mult=None, take_profit_atr_mult=None
        ),
    )
    account("passive_long")
    passive = engine.run(train, benchmark).metrics.net_profit

    def score(cfg, label):
        time.sleep(0.05)
        account(label)
        m = engine.run(train, cfg).metrics
        account(label + "-stress")
        stress = run_cost_sensitivity(train, cfg, multipliers=(1.5,))[0]
        return dict(
            trades=m.trade_count,
            dd=m.max_drawdown_pct,
            net=m.net_profit,
            excess=m.net_profit - passive,
            stressed=stress["net_profit"],
        )

    a, b = score(base, "baseline"), score(candidate, "candidate")
    outcome = (
        "inconclusive"
        if min(a["trades"], b["trades"]) < 30
        else (
            "supported_in_sample"
            if b["net"] > a["net"]
            and b["dd"] < a["dd"]
            and b["stressed"] > a["stressed"]
            else "falsified"
        )
    )
    if variant in {"spread", "execution"} and outcome != "inconclusive":
        outcome = "supported_in_sample" if b["excess"] <= 0 else "falsified"
    return dict(
        baseline=a,
        candidate=b,
        passive=passive,
        outcome=outcome,
        scope="training_only_exposed",
        holdout_evaluated=False,
        eligible_for_adaptive_retrieval=False,
    )


def investigate(storage, sid, trade_id, approved=None, variant="atr"):
    lock = WorkerLockManager(storage)
    owner = lock.acquire(worker_id="post-trade")
    try:
        plan = prepare(storage, sid, trade_id, variant)
        if approved is None:
            return plan
        if plan.get("requires_extension") or approved != plan["id"]:
            raise PermissionError("Scope mismatch")
        directory = storage.root / "experiments" / "post_trade" / approved
        ledger = HypothesisLedgerStore(storage)
        uid = "hyp-" + approved[:16]
        if ledger.get(uid).status != "proposed" or not any(
            node.experiment_id == approved
            for node in StrategyLineageRegistry(storage).list_nodes()
        ):
            raise PermissionError("Not a new registered proposal")
        ledger.transition(
            uid, new_status="approved", reason="Explicit local approval " + approved
        )
        ledger.transition(uid, new_status="queued", reason="One comparison")
        train, _, manifest = partitions(storage, "XAUUSD_M15")
        if manifest["source_dataset_sha256"] != plan["dataset"]:
            raise ValueError("Archive changed")

        def load(d):
            return BacktestConfig(
                **dict(
                    d,
                    risk_config=RiskConfig(**d["risk_config"]),
                    cost_model=CostModel(**d["cost_model"]),
                )
            )

        if manifest.get("training_hash") != plan["training_hash"]:
            raise ValueError("Historical training drift")

        def account(label):
            TrialRegistryStore(storage).record_event(
                event_type="actual_strategy_evaluation",
                symbol="XAUUSD",
                timeframe="M15",
                evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
                exclusive_cutoff_utc=CUTOFF,
                experiment_id=approved,
                dataset_sha256=plan["dataset"],
                notes=label,
                canonical_experiment_fingerprint=digest([plan["key"], label]),
            )

        result = compare_training(
            train, load(plan["base"]), load(plan["candidate"]), variant, account
        )
        seal(directory, "finding", dict(result, plan=plan))
        # Reviewed findings remain in a separate, ineligible evidence stream.
        # Never add a forward-derived hypothesis to the historical training corpus.
        seal(
            storage.root / "forward" / "reviewed",
            approved,
            dict(
                session=sid,
                trade=trade_id,
                scope="exposed_post_trade",
                evidence=plan["refs"],
                plan=approved,
                report_digest=digest(result),
                outcome=result["outcome"],
                eligible_for_adaptive_retrieval=False,
            ),
        )
        db = connect(storage.root)
        try:
            with db:
                db.execute(
                    "delete from reviews where session=? and trade=?", (sid, trade_id)
                )
        finally:
            db.close()
        ledger.transition(uid, new_status="tested", reason=result["outcome"])
        ledger.transition(
            uid,
            new_status="falsified"
            if result["outcome"] == "falsified"
            else "inconclusive",
            reason=result["outcome"]
            + " historical proxy. Independent review required.",
        )
        return result
    finally:
        lock.release(owner.owner_id)
