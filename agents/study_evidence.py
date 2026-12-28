"""Read-only study evidence and future proposals. This module performs no simulations."""

from datetime import datetime
from pathlib import Path
import json
from itertools import product

from agents.matched import digest, seal


def read_study(folder: Path):
    """Verify the sealed result before deriving retrospective evidence."""
    plan = json.loads(folder.with_suffix(".json").read_bytes())
    outcome = json.loads((folder / "outcome.json").read_bytes())
    proof = json.loads((folder / "completion.json").read_bytes())
    provisional = json.loads((folder / "provisional.json").read_bytes())
    source = plan["source"]
    if (
        digest(plan) != folder.name
        or outcome["plan"] != folder.name
        or proof
        != dict(
            plan=folder.name, result=digest(outcome), training=source["training_hash"]
        )
        or provisional["result_digest"] != proof["result"]
        or outcome["scope"] != "training_only"
        or outcome["holdout_evaluated"]
        or outcome["validation_evaluated"]
        or outcome["promotion"]
        or provisional["eligible_for_adaptive_retrieval"]
        or not source["locked"]
        or len(outcome["rows"]) != len(plan["grid"])
        or outcome["counts"]["total"] > 65
    ):
        raise ValueError("Study integrity or scope mismatch")
    for index, item in enumerate(outcome["rows"]):
        if item["candidate"] != index or item["config"] != plan["grid"][index]:
            raise ValueError("Unregistered candidate")
    qualified = [r for r in outcome["rows"] if r["trades"] >= 30 and r["dd"] < 20]
    ranked = sorted(qualified, key=lambda item: (-item["excess"], item["candidate"]))
    if not ranked or ranked[0] != outcome["selected"] or outcome["counts"]["failed"]:
        raise ValueError("No complete selected result")
    return plan, outcome


def packet(folder, as_of):
    """One compact reference for offline review. No market rows, validation data or credentials."""
    from engine.paper.events import ROLES

    plan, result = read_study(folder)
    available = datetime.fromisoformat(result["available_utc"])
    if as_of.tzinfo is None or as_of < available:
        raise PermissionError("Study unavailable at the requested decision time")
    selected = result["selected"]
    config = selected["config"]
    evidence = dict(
        scope="retrospective_training_only",
        available_utc=available.isoformat(),
        training_end=plan["source"]["parts"]["training"]["end_utc"],
        clock=plan["source"]["source_clock"],
        hypothesis=result["outcome"],
        candidate=selected["candidate"],
        strategy=config["strategy_name"],
        direction=config["strategy_params"]["direction_mode"],
        net=selected["net"],
        benchmark=result["benchmark"],
        excess=selected["excess"],
        drawdown=selected["dd"],
        trades=selected["trades"],
        stress_net=result["stress_net"],
        costs=selected["costs"],
        stop=config["risk_config"]["stop_loss_atr_mult"],
        target=config["risk_config"]["take_profit_atr_mult"],
        count=result["counts"]["completed"],
        provisional=True,
        profitable=sum(r["net"] > 0 for r in result["rows"]),
        beaten_passive=sum(r["excess"] > 0 for r in result["rows"]),
        cost_inversions=sum(r["gross"] > 0 >= r["net"] for r in result["rows"]),
        exposure=selected["exposure"],
    )
    objectives = {
        "market_analyst": "Historical training only. No current market observation.",
        "strategy_researcher": "Specify one mutation and a falsifiable comparison.",
        "risk_analyst": "Require a protective stop and deterministic risk limits.",
        "backtest_reviewer": "Check multiple testing, cost sensitivity, exposure and passive excess.",
        "research_coordinator": "Research review only. Entry and promotion remain disabled.",
    }
    return {
        role: dict(
            evidence,
            role=role,
            objective=objectives[role],
            reference="study:" + digest(result),
        )
        for role in ROLES
    }


def proposals(folder):
    plan, result = read_study(folder)
    selected = result["selected"]
    parent = selected["config"]
    terms = dict(
        parent=folder.name,
        result=digest(result),
        strategy=parent,
        source=plan["source"]["sha256"],
        training_hash=plan["source"]["training_hash"],
        scope="training_only",
        status="awaiting_approval",
        execution_enabled=False,
        validation_runs=0,
        holdout_runs=0,
        inference=0,
        promotion=False,
    )
    if parent["risk_config"]["stop_loss_atr_mult"] is not None:
        raise ValueError("This proposal is for an unstopped parent")
    sizing = dict(terms)
    sizing.update(
        evaluations=12,
        balance_currency="USD",
        arms=[
            dict(balance=b, risk_pct=r, lots=0.02 if r is None else None)
            for b, r in product((1000, 5000, 10000), (None, 0.25, 0.5, 1.0))
        ],
        reference="ATR(14) x 2.5 for sizing only, no protective exit in the parent",
        risk_limit_pct=1,
        aggregate_pct=1,
        daily_pct=2,
        weekly_pct=4,
        peak_dd_pct=5,
        consecutive_losses=3,
        concurrent=1,
        step=0.01,
        minimum=0.01,
        maximum=100,
        volume="floor to step, reject below minimum, no forced fills",
        loss_model="ATR distance times contract plus spread, two slippages and round-trip fees",
        comparison="Within each balance compare net, costs, peak DD, loss halts, rejection count and realized loss versus sizing allowance",
        constraints="Use identical parent signals and exits with shared safety halts. Require verified UTC and volume terms. A reference distance cannot limit loss.",
        blocked_reason="Parent has no protective stop. Approve the reference and implement safe sizing and equity halts before running.",
    )
    exits = dict(terms)
    exits.update(
        evaluations=7,
        fixed_lots=0.02,
        balance=10000,
        stop_atr=2.5,
        comparison="Use parent result as historical reference. Compare net, drawdown, costs and exit counts. No retuning.",
        arms=[
            dict(target_r=r, target_atr=2.5 * r, status="simulator_supported")
            for r in (1, 1.5, 2, 3)
        ]
        + [
            dict(
                exit="trailing",
                distance_atr=2.5,
                update="tighten after completed bars",
                status="proposal_only",
            ),
            dict(
                exit="time",
                bars=16,
                execution="next open after bar 16",
                status="proposal_only",
            ),
            dict(
                exit="structure",
                rule="exit on close below prior 10 completed lows at next open",
                status="proposal_only",
            ),
        ],
    )
    return sizing, exits


def prepare(folder):
    for name, proposal in zip(("dynamic", "exits"), proposals(folder)):
        key = digest(proposal)
        seal(folder.parent / "proposals", key, proposal)
        print(name, key)
