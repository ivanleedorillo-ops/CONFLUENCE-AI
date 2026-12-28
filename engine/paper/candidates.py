"""Explicit, bounded post-trade counterfactuals for the historical proxy."""

from dataclasses import replace

from agents.matched import digest
from .risk import Frozen


class Mutation(Frozen):
    category: str
    parameter: str
    value: int | float | str
    hypothesis: str
    falsification: str


COMMON = "With at least 30 trades per arm, fail if excess net or stressed net fails to improve, or drawdown fails to decline."
PROPOSALS = (
    Mutation(
        category="entry",
        parameter="fast_window",
        value=10,
        hypothesis="A faster crossover may reduce entry lag.",
        falsification=COMMON,
    ),
    Mutation(
        category="direction",
        parameter="direction_mode",
        value="long_only",
        hypothesis="Removing shorts may reduce downside drag.",
        falsification=COMMON,
    ),
    Mutation(
        category="direction",
        parameter="direction_mode",
        value="short_only",
        hypothesis="Removing longs may reduce downside drag.",
        falsification=COMMON,
    ),
    Mutation(
        category="atr",
        parameter="stop_loss_atr_mult",
        value=3.0,
        hypothesis="A wider ATR stop may reduce whipsaw losses at fixed 2R.",
        falsification=COMMON,
    ),
    Mutation(
        category="target",
        parameter="take_profit_atr_mult",
        value=3.75,
        hypothesis="Reducing the target from 2R to 1.5R may capture shorter moves.",
        falsification=COMMON,
    ),
    Mutation(
        category="time",
        parameter="time_exit_bars",
        value=16,
        hypothesis="A four-hour holding cap may reduce exposure to reversals.",
        falsification=COMMON,
    ),
    Mutation(
        category="spread",
        parameter="spread_multiplier",
        value=1.5,
        hypothesis="A wider spread may erase the baseline excess return.",
        falsification="Falsified if benchmark-relative net remains positive at 1.5 times spread.",
    ),
    Mutation(
        category="regime",
        parameter="regime_filter",
        value="close_above_sma60",
        hypothesis="Restricting entries to closes above the 60-bar mean may reduce drawdown.",
        falsification=COMMON,
    ),
    Mutation(
        category="execution",
        parameter="slippage_multiplier",
        value=2.0,
        hypothesis="Doubled adverse slippage may erase the baseline excess return.",
        falsification="Falsified if benchmark-relative net remains positive at twice slippage.",
    ),
)


def variations(parent, config, reference, source):
    """The time and regime changes require a separate simulator extension before execution."""
    if not parent or not reference or not source:
        raise ValueError("Missing lineage, evidence or dataset")
    candidates = []
    for mutation in PROPOSALS:
        change = mutation.model_dump()
        identity = dict(parent=parent, baseline=config, change=change, source=source)
        key = digest(identity)
        candidates.append(
            dict(
                **identity,
                version="candidate-" + key[:16],
                fingerprint=key,
                evidence=[reference],
                scope="training_only",
                status="awaiting_operator_approval",
                trials=0,
                max_evaluations=5,
                benchmark="passive_long",
                risk="maximum_drawdown_pct",
                classification="pending",
                promotion=False,
                requires_extension=mutation.category in {"time", "regime"},
            )
        )
    return candidates


def configure(base, mutation):
    if mutation.category in {"time", "regime"}:
        raise ValueError("Historical simulator extension required")
    if mutation.category in {"entry", "direction"}:
        params = dict(base.strategy_params, **{mutation.parameter: mutation.value})
        if mutation.category == "direction":
            params["allow_short"] = mutation.value != "long_only"
        return replace(base, strategy_params=params)
    if mutation.category in {"spread", "execution"}:
        return replace(
            base,
            cost_model=replace(base.cost_model, **{mutation.parameter: mutation.value}),
        )
    risk = replace(base.risk_config, **{mutation.parameter: mutation.value})
    if mutation.category == "atr":
        risk = replace(risk, take_profit_atr_mult=2 * mutation.value)
    return replace(base, risk_config=risk)
