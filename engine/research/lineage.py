"""Canonical research configurations and append-only, validated lineage records."""

from dataclasses import asdict, is_dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path

COST_FIELDS = frozenset(
    {
        "spec.commission_per_lot_round_turn",
        "spec.slippage_price_each_way",
        "spec.other_cost_per_lot",
        "config.fallback_spread_points",
        "spread_sha256",
    }
)


def _encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Enum):
        return value.value
    return value.model_dump(mode="json")


def canonical(value):
    return json.dumps(
        value, sort_keys=True, allow_nan=False, separators=(",", ":"), default=_encode
    )


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def differences(parent, child):
    def walk(a, b, prefix):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(a.keys() | b.keys()):
                path = prefix + key
                if key not in a or key not in b:
                    yield path
                else:
                    yield from walk(a[key], b[key], path + ".")
        elif canonical(a) != canonical(b):
            yield prefix[:-1]

    return list(walk(json.loads(canonical(parent)), json.loads(canonical(child)), ""))


def lineage(
    parent,
    child,
    *,
    operation,
    trial,
    parent_operation,
    parent_trial,
    relationship,
    registered,
):
    fields = set(differences(parent, child))
    if fields != set(registered):
        raise ValueError("Unregistered or missing configuration differences")
    same_partition = parent["partition"] == child["partition"]
    same_scope = all(
        parent[k] == child[k] for k in ("family", "instrument", "timeframe")
    )
    valid = {
        "EXACT_REPRODUCTION": not fields,
        "MATCHED_SINGLE_FACTOR": len(fields) == 1 and same_partition and same_scope,
        "COST_STRESS": bool(fields)
        and fields <= COST_FIELDS
        and same_partition
        and same_scope,
        "FINANCING_SENSITIVITY": bool(fields)
        and all(
            f == "config.financing_policy" or f.startswith("config.financing_policy.")
            for f in fields
        ),
        "MULTI_FACTOR": len(fields) > 1 and same_partition and same_scope,
        "DESCRIPTIVE_COMPARATOR": bool(fields),
        "UNRELATED": not same_scope or not same_partition,
    }
    if not valid.get(relationship):
        raise ValueError("False lineage claim")
    return dict(
        operation=operation,
        trial=trial,
        parent_operation=parent_operation,
        parent_trial=parent_trial,
        parent_sha256=fingerprint(parent),
        child_sha256=fingerprint(child),
        family=child["family"],
        instrument=child["instrument"],
        timeframe=child["timeframe"],
        partition=child["partition"],
        entry=child["config"]["entry_mode"],
        risk_policy=fingerprint(child["risk"]),
        cost_policy=fingerprint(
            {
                "fallback_spread_points": child["config"].get("fallback_spread_points"),
                "spread_sha256": child.get("spread_sha256"),
                **{
                    k: child["spec"][k.split(".")[1]]
                    for k in COST_FIELDS
                    if k.startswith("spec.")
                },
            }
        ),
        financing_policy=fingerprint(child["config"]["financing_policy"]),
        relationship=relationship,
        registered_changed_factors=sorted(fields),
    )


class ResearchLineageRegistry:
    def __init__(self, directory: Path):
        self.directory = directory

    def register(self, parent, child, **claim):
        record = lineage(parent, child, **claim)
        self.directory.mkdir(parents=True, exist_ok=True)
        key = fingerprint([record["operation"], record["trial"]])
        with (self.directory / (key + ".json")).open("x", encoding="utf8") as target:
            target.write(canonical(record))
        return record
