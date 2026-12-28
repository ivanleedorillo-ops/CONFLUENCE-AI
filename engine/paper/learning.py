"""Deterministic review flags and prospective evidence filters. No memory writes."""

from datetime import datetime
from math import isclose


def investigate(
    trade, spec, *, entry_valid=True, execution_valid=True, risk_valid=True
):
    """Use independent audit flags for defects, never infer a defect from a loss."""
    t = trade
    if t.get("quality") != "observed":
        return "insufficient_evidence"
    if (
        not entry_valid
        or t["entry_ms"] != t["evidence"]["ms"]
        or t["side"] != t["evidence"]["side"]
    ):
        return "invalid_entry"
    expected = (t["exit"] - t["entry"]) * t["side"] * spec.cash * t["lots"]
    expected -= (spec.commission + spec.other) * t["lots"]
    if not execution_valid or not isclose(expected, t["net"], abs_tol=1e-7):
        return "execution_defect"
    if (
        not risk_valid
        or t["planned"] > t["risk_budget"]
        or not t["stop_history"]
        or t["stop_history"][-1]["stop"] != t["stop"]
        or t["side"] * (t["entry"] - t["initial_stop"]) <= 0
        or not isclose(t["planned"], t["lots"] * t["loss_per_lot"], abs_tol=1e-7)
        or any(
            t["side"] * (b["stop"] - a["stop"]) < 0
            for a, b in zip(t["stop_history"], t["stop_history"][1:])
        )
    ):
        return "risk_policy_violation"
    if t["net"] <= 0 < t["gross"]:
        return "excessive_transaction_costs"
    return (
        "normal_strategy_loss"
        if t["net"] < 0
        else "normal_strategy_win"
        if t["net"] > 0
        else "insufficient_evidence"
    )


def propose(
    parent, evidence, question, mutation, falsification, benchmark, risk_comparison
):
    """A repeated pattern can motivate a test, never a causal finding."""
    if question not in {
        "stop_distance_weakness",
        "take_profit_weakness",
        "premature_exit",
        "regime_mismatch_hypothesis",
    }:
        raise ValueError("Unknown research question")
    if not all((parent, mutation, falsification, benchmark, risk_comparison)):
        raise ValueError("Incomplete protocol")
    refs = sorted(set(evidence))
    if len(refs) < 2 or not all(refs):
        raise ValueError("Insufficient evidence")
    return dict(
        parent=parent,
        evidence=refs,
        question=question,
        mutation=mutation,
        falsification=falsification,
        scope="training_only",
        trial_budget=2,
        benchmark=benchmark,
        risk_comparison=risk_comparison,
        classification="untested_hypothesis",
        execution_enabled=False,
        promotion=False,
    )


def prospective(eligible_records, decision_time, *, scope):
    """Intersect an already eligibility-filtered registry with actual publication times."""
    if decision_time.utcoffset() is None or scope != "prospective_operational":
        raise PermissionError(
            "Prospective decisions require an explicit timezone and scope"
        )
    visible = []
    for record in eligible_records:
        if (
            record.get("scope") != scope
            or record.get("status") != "verified"
            or record.get("eligible_for_adaptive_retrieval") is not True
            or record.get("provisional") is not False
            or record.get("quarantined") is not False
            or record.get("synthetic") is not False
        ):
            continue
        available = datetime.fromisoformat(record["available_utc"])
        verified = datetime.fromisoformat(record["verified_utc"])
        if (
            available.utcoffset() is None
            or verified.utcoffset() is None
            or available < verified
        ):
            raise ValueError("Missing or backdated availability")
        if available <= decision_time:
            visible.append(record)
    return visible
