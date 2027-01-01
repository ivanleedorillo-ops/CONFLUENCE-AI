"""Bounded research-only messages built from reviewed, causal evidence."""

import json
from math import isfinite

from agents.providers.bounded_transport import estimate_input, ROLE_LIMITS
from agents.token_architecture import MIN_COMPLETION_HEADROOM, estimate_input_reservation

CONSTRAINTS = "Research only. Training only. No holdout, code or orders. Mandatory stop, risk <=0.5%, drawdown halt 5%, one position. Preserve costs, financing uncertainty and falsification criteria."
SCHEMAS = {
    "market_analyst": "hypothesis_id, findings, assumptions, uncertainties, referenced_evidence_ids, requested_action",
    "strategy_researcher": "proposal with identifier, hypothesis, family, approved strategy and parameters, scope, partition, trial count, stop, risk, references, falsification, rationale and research-only authority",
    "risk_analyst": "risk_verdict, findings, assumptions, uncertainties, referenced_evidence_ids, requested_action",
    "backtest_reviewer": "review_verdict, can_override_deterministic_qualification=false, findings, assumptions, uncertainties, referenced_evidence_ids, requested_action",
    "research_coordinator": "coordinator_decision, can_promote_strategy=false, can_authorize_execution_grant=false, findings, assumptions, uncertainties, referenced_evidence_ids, requested_action",
}


def compact_prompt(
    role,
    system,
    context,
    *,
    output,
    reviewed=(),
    scope=None,
    cutoff=None,
    model=None,
    enforce_min_headroom=False,
):
    """Omit an entire optional finding if its provenance or limitations cannot fit."""
    from agents.evidence_review_rc4 import CausalReviewedEvidenceRetriever

    if type(output) is not int or output <= 0:
        raise ValueError("Invalid output allowance")
    if enforce_min_headroom and role in MIN_COMPLETION_HEADROOM and output < MIN_COMPLETION_HEADROOM[role]:
        raise ValueError(
            f"INSUFFICIENT_COMPLETION_HEADROOM: output={output} < minimum {MIN_COMPLETION_HEADROOM[role]} for {role}"
        )
    package = dict(
        role=role,
        constraints=CONSTRAINTS,
        required=SCHEMAS[role],
        context=context,
        evidence=[],
    )

    def pack():
        return json.dumps(
            package,
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def _est(user_str):
        if model is not None:
            return estimate_input_reservation(system, user_str, model=model)
        return estimate_input(system, user_str)

    if _est(pack()) + output > ROLE_LIMITS[role]:
        raise ValueError("Required research context exceeds role budget")
    if reviewed:
        if (
            not scope
            or not cutoff
            or not all(
                scope.get(k) for k in ("instrument", "timeframe", "strategy_family")
            )
        ):
            raise ValueError("Exact evidence scope and decision time required")
        matches = CausalReviewedEvidenceRetriever(reviewed).retrieve(
            **scope, decision_timestamp_utc=cutoff, include_scope_restricted=True
        )
        seen = set()
        for record in matches["records"]:
            if (
                record.get("source_type") == "operational_audit"
                or record.get("category") == "OPERATIONAL_LESSON"
            ):
                continue
            ident = record["memory_proposal_id"]
            if ident in seen:
                continue
            seen.add(ident)
            metrics = {
                k: v
                for k, v in record["verified_metrics"].items()
                if type(v) in (float, int) and isfinite(v)
            }
            item = dict(
                id=ident,
                refs=record["evidence_references"],
                scope=scope,
                available=record.get(
                    "effective_available_utc",
                    record["permitted_temporal_scope"]["evidence_available_utc"],
                ),
                source=record["operation_id"],
                exposure=record["dataset_provenance"].get("exposure_status"),
                invalidation=record["invalidation_conditions"],
                configuration=record["dataset_provenance"].get("configuration_sha256"),
                metrics=metrics,
                finding=record["research_conclusion"],
                limitations=record["confidence_limitations"],
            )
            package["evidence"].append(item)
            if _est(pack()) + output > ROLE_LIMITS[role]:
                package["evidence"].pop()
    raw = pack()
    if any(
        x in raw.lower()
        for x in (
            "nvapi-",
            "bearer ",
            "api_key",
            "password",
            "account_login",
            "account_number",
            "private_key",
            "secret_key",
            "protected_holdout",
            "final_holdout",
        )
    ):
        raise ValueError("Unsafe research payload")
    return raw


MT5_SPREAD_UNIT_DISCLOSURE = (
    "MT5 bar spread_pts is measured in broker MT5 points (NOT pips). "
    "On standard 2-decimal XAUUSD, 1 MT5 point = $0.01/oz and 10 MT5 points = 1 pip = $0.10/oz. "
    "On standard 5-decimal FX (e.g. EURUSD), 1 MT5 point = 0.00001 and 10 MT5 points = 1 pip = 0.0001."
)


def format_mt5_spread_points_summary(
    spread_pts: float,
    *,
    symbol: str = "XAUUSD",
    point_size: float | None = None,
    points_per_pip: float = 10.0,
) -> dict[str, object]:
    """Return an unambiguous spread summary separating MT5 points, pips, and price units."""
    val = float(spread_pts)
    if not isfinite(val) or val < 0.0:
        raise ValueError("spread_pts must be a finite non-negative number.")
    sym = str(symbol or "XAUUSD").strip().upper()
    if point_size is None:
        eff_point = 0.01 if sym in ("XAUUSD", "XAGUSD") else (0.001 if sym.endswith("JPY") else 0.00001)
    else:
        eff_point = float(point_size)
        if not isfinite(eff_point) or eff_point <= 0.0:
            raise ValueError("point_size must be a finite positive number.")
    if not isfinite(points_per_pip) or points_per_pip <= 0.0:
        raise ValueError("points_per_pip must be a finite positive number.")

    price_unit = "USD" if sym in ("XAUUSD", "XAGUSD") else "quote_price_units"
    return {
        "symbol": sym,
        "spread_pts": round(val, 2),
        "spread_pips": round(val / float(points_per_pip), 3),
        "spread_price_units": round(val * eff_point, 6),
        "price_unit_label": price_unit,
        "point_size": eff_point,
        "points_per_pip": float(points_per_pip),
        "unit_disclosure": MT5_SPREAD_UNIT_DISCLOSURE,
    }
