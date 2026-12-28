"""Freeze disabled proposals from the sealed retrospective study. No execution route."""

from copy import deepcopy
from itertools import product

from agents.matched import digest, seal
from agents.study_evidence import read_study
from engine.paper.risk import PROTECTED, Contract, Policy


def manifests(folder):
    plan, result = read_study(folder)
    source = plan["source"]
    selected = result["selected"]
    parent = selected["config"]
    if (
        result["outcome"] != "falsified"
        or selected["candidate"] != 7
        or len(plan["grid"]) != 63
        or parent["strategy_name"] != "ma_crossover"
        or parent["strategy_params"]
        != dict(
            allow_short=False,
            direction_mode="long_only",
            fast_window=20,
            slow_window=60,
        )
        or parent["risk_config"]["stop_loss_atr_mult"] is not None
        or parent["risk_config"]["take_profit_atr_mult"] is not None
        or parent["risk_config"]["fixed_lots"] != 0.02
    ):
        raise ValueError("Expected the falsified unstopped MA parent")
    spec = Contract(
        symbol="XAUUSD",
        quote="USD",
        currency="USD",
        fx=1.0,
        contract=100.0,
        tick=0.01,
        value=1.0,
        minimum=0.01,
        maximum=1.0,
        step=0.01,
        stop_distance=0.0,
        commission=7.0,
        slip=0.05,
        other=0.0,
    )
    common = dict(
        version=PROTECTED,
        direction="long_only",
        stop="atr",
        distance=2.5,
        target=None,
        entries=source["parts"]["training"]["bar_count"],
        duration=315576000,
    )
    lineage = dict(
        study=folder.name,
        result=digest(result),
        candidate=7,
        parent=digest(parent),
        available_utc=result["available_utc"],
    )

    def arm(name, config, mutation, *, legacy=False):
        return dict(
            name=name,
            config=config,
            fingerprint=digest(config),
            parent=lineage["parent"],
            mutation=mutation,
            engine="legacy_fixed" if legacy else PROTECTED,
        )

    def protected(name, mutation, **options):
        policy = Policy(**dict(common, **options))
        config = dict(
            policy=policy.model_dump(),
            spec=spec.model_dump(),
            timeframe="M15",
            point=0.01,
            fallback_spread_points=25,
            atr_period=14,
            signal="completed_cross_20_60",
            execution="next_open_stop_first",
        )
        return arm(name, config, mutation)

    sizing = []
    for balance, risk in product((1000, 5000, 10000), (None, 0.25, 0.5, 1.0)):
        name = f"{balance}-fixed" if risk is None else f"{balance}-{risk:g}pct"
        sizing.append(
            protected(
                name,
                "protected fixed control" if risk is None else "equity sizing",
                balance=balance,
                risk=1.0 if risk is None else risk,
                fixed_lots=0.02 if risk is None else None,
            )
        )
    variant = deepcopy(parent)
    variant["risk_config"]["stop_loss_atr_mult"] = 2.5
    stop = [
        arm("parent", parent, "unchanged", legacy=True),
        arm("atr-stop", variant, "add initial ATR stop only", legacy=True),
    ]
    exits = [
        protected(f"{rr:g}R", "fixed target", fixed_lots=0.02, risk=1.0, target=rr)
        for rr in (1, 1.5, 2, 3)
    ]
    exits.extend(
        [
            protected("trail", "ATR trail", fixed_lots=0.02, risk=1.0, trail=2.5),
            protected(
                "timeout",
                "16 completed bars",
                fixed_lots=0.02,
                risk=1.0,
                timeout_bars=16,
            ),
            protected(
                "structure",
                "prior ten lows",
                fixed_lots=0.02,
                risk=1.0,
                structure_exit=True,
            ),
        ]
    )
    terms = dict(
        version="1.7.3",
        lineage=lineage,
        source=source["sha256"],
        training_hash=source["training_hash"],
        training=source["parts"]["training"],
        scope="training_only",
        status="awaiting_approval",
        execution_enabled=False,
        validation_runs=0,
        holdout_runs=0,
        inference=0,
        promotion=False,
        retries=0,
        extra_benchmark_runs=0,
        extra_stress_runs=0,
        requirements=[
            "verified UTC and fresh exposure audit",
            "verified contract and cost assumptions",
            "explicit manifest approval and trial ledger reservation",
        ],
        metrics=[
            "net",
            "return_pct",
            "drawdown_pct",
            "exposure_pct",
            "return_over_drawdown",
            "costs",
            "turnover",
            "trades",
            "trades_per_1000_bars",
            "capital_utilization_pct",
            "stressed_net",
            "realized_R_if_protected",
            "risk_halts",
            "rejections",
            "exposure_gap_pct",
        ],
        benchmarks=[
            "cash zero",
            "archived full passive long",
            "passive net scaled by exposure",
            "archived original fixed parent",
        ],
        stress="subtract another 50% of fill costs with executions held fixed",
        eligibility="all compared arms complete with >=30 closed trades and DD <20%; otherwise inconclusive",
        falsification="adequate samples and no qualifying improvement",
        risk_comparison="compare DD, return/DD, exposure and realized loss vs planned. Risk matching requires equal budgets and comparable protection.",
        classification="untested_hypothesis",
    )

    def experiment(label, arms, hypothesis, selection, comparison):
        if len({a["fingerprint"] for a in arms}) != len(arms):
            raise ValueError("Duplicate arm")
        return dict(
            terms,
            experiment=label,
            arms=arms,
            evaluations=len(arms),
            hypothesis=hypothesis,
            selection=selection,
            comparison=comparison,
        )

    return [
        experiment(
            "A",
            sizing,
            "Equity sizing improves the fixed control within a balance",
            "Per balance require higher net and stressed net with DD no higher than fixed. Rank by return/DD then net then arm order. Require improvement at every balance.",
            "Three separate strata, fixed 0.02 is subject to the same 1% ceiling. Never pool balances.",
        ),
        experiment(
            "B",
            stop,
            "Adding protection reduces the original parent's drawdown",
            "Require strictly lower DD, positive net and positive stressed net. Compare against the concurrently evaluated parent.",
            "Legacy target state and fixed lots, unchanged execution and 30% halt. No percentage sizing or claim of protected-v2 parity.",
        ),
        experiment(
            "C",
            exits,
            "An exit improves upon passive performance at lower drawdown",
            "Require net above full passive, DD below passive and positive stressed net. Rank by return/DD then net then arm order.",
            "Identical 10k fixed 0.02 protected crossover control settings across exits. No additional control run.",
        ),
    ]


def prepare(folder):
    return [
        seal(folder.parent / "proposals" / "v173", digest(item), item)
        for item in manifests(folder)
    ]
