"""Offline matched protocol. This module has no provider, grant or network capability."""

import json
from dataclasses import asdict, replace
from datetime import datetime
from hashlib import sha256
from itertools import product
from time import perf_counter

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.learning_framework import (
    GroupTrialTelemetry,
    compute_learning_effectiveness_metrics,
)
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import run_cost_sensitivity, run_walk_forward_validation
from engine.data.market_library import HistoricalMarketLibrary
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    build_evaluation_manifest_and_slice,
)

TASKS = ("EURUSD_H1", "EURUSD_H4", "XAUUSD_H4")
CUTOFF = "2026-09-28T00:00:00Z"
ROLES = ("market", "strategy", "risk", "backtest", "coordinator")
GROUPS = ("group_a_deterministic", "group_b_ai_no_memory", "group_c_ai_verified_memory")
GRID = tuple(
    product(
        (
            ("ma_crossover", dict(fast_window=20, slow_window=60)),
            ("breakout", dict(entry_window=20, exit_window=10)),
            ("rsi_signal", dict(window=14, oversold=30, overbought=70, exit_mid=50)),
        ),
        ("bidirectional", "long_only", "short_only"),
        (None, 2.0, 2.5, 3.0),
    )
)
PROTOCOL = dict(
    version="1.6.2",
    model="qwen/qwen4-35b-a3b",
    thinking=False,
    roles=ROLES,
    requests=5,
    tokens=12000,
    retries=0,
    rounds=1,
    training=36,
    validation=1,
    benchmark="passive_long",
    endpoint="validation USD excess C minus B",
    min_trades=5,
    max_dd=20,
)


def encode(value):
    return json.dumps(
        value, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def seal(folder, name, value):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + ".json")
    data = encode(value)
    try:
        with path.open("xb") as out:
            out.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError("Frozen artifact differs")
    return path


def config(task, index):
    symbol, tf = task.split("_")
    (strategy, params), mode, atr = GRID[index]
    return BacktestConfig(
        symbol,
        tf,
        strategy,
        dict(params, direction_mode=mode, allow_short=mode != "long_only"),
        CostModel(slippage_points=5 if symbol == "XAUUSD" else 2),
        RiskConfig(
            fixed_lots=0.02 if symbol == "XAUUSD" else 0.1, stop_loss_atr_mult=atr
        ),
    )


def partitions(storage, task):
    if task not in (*TASKS, "XAUUSD_H1", "XAUUSD_M15"):
        raise ValueError("Out of scope")
    symbol, tf = task.split("_")
    (row,) = [
        r
        for r in HistoricalMarketLibrary(storage).scan_processed_datasets()
        if (r["symbol"], r["timeframe"]) == (symbol, tf) and "_v2_" in r["meta_file"]
    ]
    path = storage.resolve_safe_path(row["storage_path"])
    if not row["validation_is_valid"] or storage.compute_sha256(path) != row["sha256"]:
        raise ValueError("Unverified dataset")
    _, train, val, _, manifest = build_evaluation_manifest_and_slice(
        pd.read_parquet(path),
        symbol=symbol,
        timeframe=tf,
        dataset_sha256=row["sha256"],
        storage=storage,
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        end_utc=CUTOFF,
        unlock_final_holdout=False,
    )
    return train, val, manifest


def snapshot(storage, task):
    if task not in TASKS:
        raise ValueError("Unregistered pilot")
    train, val, manifest = partitions(storage, task)
    boundary = manifest["training_partition"]["end_utc"]
    sym, tf = task.split("_")
    audit = AdaptiveResearchMemoryEngine(storage).retrieve_adaptive_findings(
        symbol=sym,
        timeframe=tf,
        stage="hypothesis_development",
        exclude_after_evidence_utc=datetime.fromisoformat(boundary),
        limit=100,
    )
    memory = [
        {
            "ref": "memory:" + x["entry_id"],
            "summary": x["summary"],
            "fact": x["is_verified_fact"],
            "end": x["actual_evidence_end_utc"],
        }
        for x in audit["findings"]
        if x["timeframe"] == tf and x["evidence_classification"] == "in_sample_safe"
    ][:8]
    frozen = dict(
        protocol=PROTOCOL,
        task=task,
        dataset=manifest["source_dataset_sha256"],
        cutoff=CUTOFF,
        train_end=boundary,
        memory=memory,
        exclusions=audit["excluded_counts"],
        treatment="verified" if memory else "memory-empty",
        grid=[asdict(config(task, i)) for i in range(len(GRID))],
    )
    seal(storage.root / "experiments" / "matched", digest(frozen), frozen)
    return frozen, train, val


class Vote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: str
    candidate: int = Field(ge=0, lt=len(GRID))
    evidence: list[str] = Field(min_length=1, max_length=4)
    training_net: float = Field(allow_inf_nan=False)
    hypothesis: str = Field(min_length=10, max_length=320)


def training_packet(training, task, memory=()):
    """No validation fields, metrics, paths, ledger identifiers or competing arm outputs."""
    scores = {}
    for i in range(len(GRID)):
        m = DeterministicBacktester().run(training, config(task, i)).metrics
        scores[i] = (m.net_profit, m.max_drawdown_pct, m.trade_count)
    return dict(task=task, scores=scores, memory=list(memory))


def select(packet, votes, telemetry):
    scores = packet["scores"]
    eligible = [
        i
        for i, (net, dd, n) in scores.items()
        if dd < PROTOCOL["max_dd"] and n >= PROTOCOL["min_trades"]
    ]
    if votes is None:
        return max(eligible, key=lambda i: (scores[i][0], -i), default=None)
    if len(votes) != len(ROLES):
        raise ValueError("Incomplete cycle")
    refs = {x["ref"] for x in packet["memory"]}
    seen, rejected = set(), set()
    for role, raw in zip(ROLES, votes):
        telemetry.total_agent_calls += 1
        vote = Vote.model_validate(raw)
        if vote.role != role:
            raise ValueError("Wrong role")
        telemetry.schema_compliant_calls += 1
        telemetry.total_hypotheses_generated += 1
        i = vote.candidate
        allowed = refs | {f"train:{i}"}
        telemetry.total_evidence_references += len(vote.evidence)
        telemetry.valid_evidence_references += sum(x in allowed for x in vote.evidence)
        if (
            set(vote.evidence) - allowed
            or f"train:{i}" not in vote.evidence
            or vote.training_net != scores[i][0]
        ):
            telemetry.evidence_contradictions += 1
            raise ValueError("Unsupported evidence")
        if i in seen:
            telemetry.duplicate_attempts_total += 1
            telemetry.duplicate_attempts_avoided += 1
        seen.add(i)
        if i in eligible:
            telemetry.valid_hypotheses_generated += 1
        else:
            telemetry.repeated_mistakes_count += int(i in rejected)
            rejected.add(i)
    return i if i in eligible else None


def compare(storage, task, snapshot_id, transcripts):
    """Score one matched, offline transcript set. No callbacks into agents after freeze."""
    frozen, train, val = snapshot(storage, task)
    if snapshot_id != digest(frozen) or set(transcripts) != {"B", "C"}:
        raise ValueError("Protocol or memory drift")
    training_start = perf_counter()
    packet = training_packet(train, task)
    shared_seconds = perf_counter() - training_start
    selected, runs = {}, []
    for arm, group in zip("ABC", GROUPS):
        start = perf_counter()
        t = GroupTrialTelemetry(group, snapshot_id + arm, False, False)
        runs.append(t)
        context = dict(packet, memory=frozen["memory"] if arm == "C" else [])
        try:
            tr = transcripts.get(arm, {})
            if arm != "A":
                if (
                    tr["packet"] != digest(context)
                    or tr["arm"] != arm
                    or type(tr["tokens"]) is not int
                    or not 0 <= tr["tokens"] <= PROTOCOL["tokens"]
                    or tr.get("model", PROTOCOL["model"]) != PROTOCOL["model"]
                    or tr.get("thinking", False) is not False
                    or tr.get("retries", 0) != 0
                ):
                    raise ValueError("Transcript mismatch")
                t.confirmed_tokens_used = tr["tokens"]
            selected[arm] = select(context, tr["votes"] if arm != "A" else None, t)
        except (KeyError, TypeError, ValueError):
            selected[arm] = None
            t.degraded = True
        t.elapsed_seconds = perf_counter() - start
    folder = storage.root / "experiments" / "matched" / snapshot_id
    seal(
        folder, "selection", dict(candidates=selected, transcripts=digest(transcripts))
    )
    # No second validation pass for an identical training freeze.
    cached = folder / "outcome.json"
    if cached.exists():
        return json.loads(cached.read_bytes())
    with (folder / "validation.started").open("x") as marker:
        marker.write(snapshot_id)
    engine = DeterministicBacktester()
    baseline = replace(
        config(task, 0), strategy_name="buy_and_hold", strategy_params={}
    )
    benchmark = engine.run(val, baseline).metrics.net_profit
    folds, excess, risk = {}, {}, {}
    for (arm, i), t in zip(selected.items(), runs):
        if i is None:
            continue
        start = perf_counter()
        cfg = config(task, i)
        m = engine.run(val, cfg).metrics
        risk[arm] = dict(trades=m.trade_count, max_drawdown=m.max_drawdown_pct)
        t.validation_excess_net_usd = round(m.net_profit - benchmark, 2)
        t.validation_sharpe = m.sharpe_ratio
        t.cost_stress_1_5x_net_usd = run_cost_sensitivity(val, cfg, multipliers=(1.5,))[
            0
        ]["net_profit"]
        folds[arm] = run_walk_forward_validation(val, cfg)["positive_oos_folds"]
        t.completed = True
        t.hypotheses_tested = 1
        t.hypotheses_falsified = int(t.validation_excess_net_usd <= 0)
        if (
            m.trade_count >= PROTOCOL["min_trades"]
            and m.max_drawdown_pct < PROTOCOL["max_dd"]
        ):
            excess[arm] = t.validation_excess_net_usd
        t.elapsed_seconds += perf_counter() - start
    delta = round(excess["C"] - excess["B"], 2) if {"B", "C"} <= excess.keys() else None
    result = compute_learning_effectiveness_metrics(runs)
    result.update(
        validation_risk=risk,
        shared_training_seconds=shared_seconds,
        telemetry=[asdict(t) for t in runs],
        positive_folds_of_three=folds,
        selected=selected,
        paired_usd=delta,
        treatment=frozen["treatment"],
        comparison_verdict="inconclusive"
        if not frozen["memory"] or delta is None or delta == 0
        else "negative"
        if delta < 0
        else "positive exploratory difference only",
        holdout_evaluated=False,
    )
    seal(folder, "outcome", result)
    return result


if __name__ == "__main__":
    import sys

    from engine.storage import ResearchStorage

    for name in TASKS:
        record, training, validation = snapshot(ResearchStorage(sys.argv[1]), name)
        print(
            name,
            record["train_end"],
            len(training),
            len(validation),
            record["treatment"],
            len(record["memory"]),
            record["exclusions"],
            digest(record),
        )
