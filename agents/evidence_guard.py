"""Centralized Deterministic Evidence Guard for auditing AI-generated analytical claims.

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS:
  - The deterministic Python engine is the sole authoritative source of numerical facts.
  - Machine-readable claim identifiers are preferred over heuristic prose matching.
  - Contradictions are explicitly rejected or flagged with exact expected vs. observed facts.
  - AI responses are NEVER silently rewritten and presented as the original model output.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd

from backtesting.models import CostModel
from engine.config import InstrumentSpec

AutocorrDirection = Literal["positive", "negative", "near_zero"]
ProfitabilityStatus = Literal["profitable", "unprofitable", "flat"]
BenchmarkComparisonStatus = Literal[
    "outperforms_benchmark_while_profitable",
    "outperforms_benchmark_while_unprofitable",
    "underperforms_benchmark",
    "matches_benchmark",
]
EvidenceGuardStatus = Literal["passed", "flagged", "contradiction_rejected", "not_applicable"]

_AUTOCORR_DEADBAND = 0.02

# Narrow phrase patterns used ONLY as secondary checks alongside machine-readable claim fields
# to prevent known high-impact scientific contradictions without brittle keyword parsing.
_MEAN_REVERSION_CLAIM_RE = re.compile(r"\bmean[- ]revert(?:ing|sion)\b", re.IGNORECASE)
_MOMENTUM_PERSISTENCE_CLAIM_RE = re.compile(
    r"\b(?:directional\s+persistence|trend\s+persistence|momentum\s+continuation)\b",
    re.IGNORECASE,
)
_NEGATED_MEAN_REV_RE = re.compile(
    r"\b(?:not|no|rather\s+than|instead\s+of|abandon(?:ing)?|reject(?:ing)?|unlike)\s+(?:a\s+)?mean[- ]revert",
    re.IGNORECASE,
)
_UNDERPERFORM_BENCH_RE = re.compile(
    r"\bunderperform(?:s|ed|ing)?\s+(?:the\s+)?(?:passive\s+)?(?:buy[- ]and[- ]hold|benchmark)\b",
    re.IGNORECASE,
)
_OUTPERFORM_BENCH_RE = re.compile(
    r"\b(?:outperform(?:s|ed|ing)?|beat(?:s|ing)?)\s+(?:the\s+)?(?:passive\s+)?(?:buy[- ]and[- ]hold|benchmark)\b",
    re.IGNORECASE,
)
_PROFITABLE_OOS_CLAIM_RE = re.compile(
    r"\b(?:profitable\s+out[- ]of[- ]sample|positive\s+out[- ]of[- ]sample\s+(?:net\s+)?(?:profit|return|edge|expectancy)|confirms?\s+(?:a\s+)?(?:positive\s+)?edge)\b",
    re.IGNORECASE,
)
_NEGATED_PROFIT_RE = re.compile(
    r"\b(?:not|no|no\s+evidence\s+of|non-|lacks?|fails?\s+to|reject(?:ed)?|un)\s*(?:profitable|positive\s+out[- ]of[- ]sample|edge)",
    re.IGNORECASE,
)
_UNSUPPORTED_CAUSAL_RE = re.compile(
    r"\b(?:proves?\s+causation|causally\s+(?:drives?|determines?|causes?)|guarantees?\s+future\s+(?:returns?|profits?))\b",
    re.IGNORECASE,
)
_NEGATED_CAUSAL_RE = re.compile(
    r"\b(?:does\s+not|cannot|never|not)\s+(?:establish|prove|imply|guarantee|claim)\b",
    re.IGNORECASE,
)
_CALIBRATED_PROB_CLAIM_RE = re.compile(
    r"\b(?:calibrated\s+probability|statistical\s+probability\s+of\s+(?:profit|success)|true\s+win\s+probability)\b",
    re.IGNORECASE,
)
_NEGATED_PROB_RE = re.compile(
    r"\b(?:not|never|uncalibrated|rather\s+than)\s+(?:a\s+)?(?:calibrated\s+|statistical\s+)?probability",
    re.IGNORECASE,
)
_ZERO_SPREAD_LIQUIDITY_CLAIM_RE = re.compile(
    r"\b(?:(?:median\s+)?zero[- ]spread|zero\s+median\s+spread|0(?:\.0)?\s*(?:pt|pts|point|points)?\s*spread)\b[^.?!;\n]{0,90}\b(?:liquid(?:ity)?|minimal\s+(?:execution\s+)?costs?|zero\s+(?:execution\s+)?costs?|negligible\s+(?:execution\s+)?costs?|(?:execution\s+)?costs?\s+(?:minimal|zero|negligible|near[- ]zero)|low\s+friction|cost[- ]free)\b",
    re.IGNORECASE,
)
_ZERO_COST_CLAIM_RE = re.compile(
    r"\b(?:zero\s+execution\s+costs?|no\s+spread\s+cost|spread\s+cost\s+is\s+zero|free\s+of\s+spread\s+cost)\b",
    re.IGNORECASE,
)
_NEGATED_ZERO_SPREAD_RE = re.compile(
    r"\b(?:not|never|do(?:es)?\s+not|cannot|implausible|suspicious|artifact|unreliable|substitut(?:e|es|ed|ing)|fallback)\b",
    re.IGNORECASE,
)
_BREAKOUT_PROVES_MEAN_REV_RE = re.compile(
    r"\bbreakout\s+(?:failure|failed|loss|losses|unprofitable)\b[^.?!;\n]{0,80}\b(?:proves?|implies?|confirms?|demonstrates?|means?\s+(?:the\s+market\s+is\s+)?)\s*(?:a\s+)?mean[- ]revert",
    re.IGNORECASE,
)
_NEGATED_BREAKOUT_MEAN_REV_RE = re.compile(
    r"\b(?:does\s+not|cannot|never|not)\s+(?:prove|imply|confirm|demonstrate)\b",
    re.IGNORECASE,
)


@dataclass
class EvidenceContradiction:
    rule_id: str
    severity: Literal["error", "warning"]
    field: str
    expected_fact: str
    observed_claim: str
    message: str


@dataclass
class EvidenceValidationReport:
    status: EvidenceGuardStatus
    passed: bool
    contradictions: list[EvidenceContradiction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    authoritative_facts_checked: list[str] = field(default_factory=list)
    original_output_preserved: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "contradiction_count": sum(1 for c in self.contradictions if c.severity == "error"),
            "warning_count": len(self.warnings) + sum(1 for c in self.contradictions if c.severity == "warning"),
            "contradictions": [asdict(c) for c in self.contradictions],
            "warnings": list(self.warnings),
            "authoritative_facts_checked": list(self.authoritative_facts_checked),
            "original_output_preserved": self.original_output_preserved,
        }


def classify_autocorrelation(autocorr_1: float) -> tuple[AutocorrDirection, str]:
    """Deterministically classify lag-1 autocorrelation sign and directional implication."""
    if autocorr_1 > _AUTOCORR_DEADBAND:
        return "positive", "directional_persistence"
    if autocorr_1 < -_AUTOCORR_DEADBAND:
        return "negative", "mean_reversion"
    return "near_zero", "weak_or_noise"


def classify_profitability(net_profit: float) -> ProfitabilityStatus:
    if net_profit > 1e-9:
        return "profitable"
    if net_profit < -1e-9:
        return "unprofitable"
    return "flat"


def classify_benchmark_comparison(
    strategy_net: float,
    benchmark_net: float,
) -> tuple[BenchmarkComparisonStatus, float]:
    """Compare signed P&L values accurately (e.g., -140.8 > -235.6 is relative outperformance while unprofitable)."""
    delta = round(float(strategy_net) - float(benchmark_net), 4)
    if abs(delta) <= 1e-9:
        return "matches_benchmark", 0.0
    if delta > 0:
        if strategy_net > 1e-9:
            return "outperforms_benchmark_while_profitable", delta
        return "outperforms_benchmark_while_unprofitable", delta
    return "underperforms_benchmark", delta


def build_spread_and_cost_context(
    df: pd.DataFrame,
    *,
    spec: InstrumentSpec,
    cost_model: CostModel | None = None,
    proposed_lots: float = 0.10,
    execution_model: str = "next_bar_open",
) -> dict[str, Any]:
    """Explicitly distinguish recorded MT5 spread from unreliable/zero observations and effective simulated spread."""
    effective_cost = cost_model or CostModel(
        spread_mode="bar_spread",
        slippage_points=spec.default_slippage_points,
        commission_per_lot_round_turn=spec.commission_per_lot_round_turn,
    )
    bar_count = int(len(df))
    has_spread_col = "spread" in df.columns and bar_count > 0

    if has_spread_col:
        raw_vals = pd.to_numeric(df["spread"], errors="coerce").to_numpy(dtype=np.float64)
        finite_mask = np.isfinite(raw_vals)
        missing_count = int((~finite_mask).sum())
        zero_or_neg_mask = finite_mask & (raw_vals <= 0.0)
        zero_count = int(zero_or_neg_mask.sum())
        valid_recorded = raw_vals[finite_mask]
        rec_mean = float(valid_recorded.mean()) if len(valid_recorded) > 0 else 0.0
        rec_median = float(np.median(valid_recorded)) if len(valid_recorded) > 0 else 0.0
        rec_max = float(valid_recorded.max()) if len(valid_recorded) > 0 else 0.0

        # Compute exact simulated spread matching DeterministicBacktester._effective_spread_points
        if effective_cost.spread_mode == "fixed_points":
            eff_arr = np.full(bar_count, float(effective_cost.fixed_spread_points or 0.0), dtype=np.float64)
        else:
            eff_arr = np.where(
                finite_mask & (raw_vals > 0.0),
                raw_vals,
                float(spec.default_spread_points),
            )
        eff_arr = eff_arr * float(effective_cost.spread_multiplier)
        eff_mean = float(eff_arr.mean())
        eff_median = float(np.median(eff_arr))
        eff_max = float(eff_arr.max())
    else:
        missing_count = bar_count
        zero_count = 0
        rec_mean = 0.0
        rec_median = 0.0
        rec_max = 0.0
        base_fb = (
            float(effective_cost.fixed_spread_points or 0.0)
            if effective_cost.spread_mode == "fixed_points"
            else float(spec.default_spread_points)
        )
        eff_mean = base_fb * float(effective_cost.spread_multiplier)
        eff_median = eff_mean
        eff_max = eff_mean

    zero_pct = round((zero_count / bar_count) * 100.0, 2) if bar_count > 0 else 0.0
    missing_pct = round((missing_count / bar_count) * 100.0, 2) if bar_count > 0 else 0.0
    unreliable = (not has_spread_col) or (missing_count > 0) or (rec_median <= 0.0) or (zero_pct >= 5.0)

    point_value_per_lot_usd = abs(spec.price_delta_to_usd(spec.point, 1.0))
    fallback_spread_usd = abs(spec.price_delta_to_usd(spec.default_spread_points * spec.point, proposed_lots))
    eff_mean_spread_usd = abs(spec.price_delta_to_usd(eff_mean * spec.point, proposed_lots))
    max_spread_usd = abs(spec.price_delta_to_usd(eff_max * spec.point, proposed_lots))
    rt_slippage_usd = abs(
        spec.price_delta_to_usd(2.0 * effective_cost.slippage_points * effective_cost.slippage_multiplier * spec.point, proposed_lots)
    )
    rt_commission_usd = round(effective_cost.commission_per_lot_round_turn * proposed_lots, 4)

    if unreliable and effective_cost.spread_mode != "fixed_points":
        disclosure = (
            f"Recorded MT5 spread is 0 on {zero_count}/{bar_count} bars ({zero_pct:.2f}%) and missing on "
            f"{missing_count} bars; zero recorded spread is a broker feed artifact, NOT proof of high liquidity "
            f"or zero execution cost. Simulator substitutes configured fallback spread of "
            f"{spec.default_spread_points:.1f} points (${fallback_spread_usd:.2f} at {proposed_lots:.2f} lots), "
            f"yielding effective simulated mean spread of {eff_mean:.2f} points (${eff_mean_spread_usd:.2f})."
        )
    else:
        disclosure = (
            f"Recorded spread mean={rec_mean:.2f} pts, median={rec_median:.2f} pts; effective simulated "
            f"mean spread={eff_mean:.2f} pts (${eff_mean_spread_usd:.2f} at {proposed_lots:.2f} lots)."
        )

    return {
        "execution_model": execution_model,
        "spread_mode": effective_cost.spread_mode,
        "spread_units": "points",
        "point_size_price": spec.point,
        "usd_per_point_per_lot": round(point_value_per_lot_usd, 6),
        "proposed_lots": round(float(proposed_lots), 4),
        "recorded_mean_spread_points": round(rec_mean, 2),
        "recorded_median_spread_points": round(rec_median, 2),
        "recorded_max_spread_points": round(rec_max, 2),
        "zero_spread_bar_count": zero_count,
        "zero_spread_bar_pct": zero_pct,
        "missing_spread_bar_count": missing_count,
        "missing_spread_bar_pct": missing_pct,
        "missing_or_unreliable_spread_detected": unreliable,
        "configured_fallback_spread_points": float(spec.default_spread_points),
        "fallback_spread_usd_at_proposed_lots": round(fallback_spread_usd, 4),
        "effective_simulated_mean_spread_points": round(eff_mean, 2),
        "effective_simulated_median_spread_points": round(eff_median, 2),
        "effective_simulated_max_spread_points": round(eff_max, 2),
        "effective_simulated_mean_spread_usd": round(eff_mean_spread_usd, 4),
        "max_spread_cost_usd": round(max_spread_usd, 4),
        "slippage_points_per_side": float(effective_cost.slippage_points),
        "estimated_round_turn_slippage_usd": round(rt_slippage_usd, 4),
        "commission_per_lot_round_turn_usd": float(effective_cost.commission_per_lot_round_turn),
        "estimated_round_turn_commission_usd": round(rt_commission_usd, 4),
        "spread_disclosure": disclosure,
    }


def build_market_evidence_facts(
    evidence: dict[str, Any],
    spread_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct the authoritative deterministic market-structure fact ledger."""
    autocorr_1 = float(evidence.get("lag1_return_autocorr", 0.0))
    autocorr_dir, autocorr_impl = classify_autocorrelation(autocorr_1)
    vol = float(evidence.get("sample_period_volatility", 0.0))
    atr_pct = float(evidence.get("mean_atr_pct_of_price", 0.0))
    median_spread = float(evidence.get("median_spread_points", 0.0))
    max_spread = float(evidence.get("max_spread_points", 0.0))
    bar_count = int(evidence.get("bar_count", 0))

    if vol < 0.05:
        vol_band = "low"
    elif vol < 0.15:
        vol_band = "moderate"
    else:
        vol_band = "high"

    unreliable_spread = bool(
        spread_context.get("missing_or_unreliable_spread_detected")
        if isinstance(spread_context, dict)
        else (median_spread <= 0.0)
    )
    fallback_pts = (
        float(spread_context["configured_fallback_spread_points"])
        if isinstance(spread_context, dict) and "configured_fallback_spread_points" in spread_context
        else None
    )
    eff_mean_pts = (
        float(spread_context["effective_simulated_mean_spread_points"])
        if isinstance(spread_context, dict) and "effective_simulated_mean_spread_points" in spread_context
        else float(evidence.get("mean_spread_points", 0.0))
    )

    return {
        "lag1_return_autocorr": round(autocorr_1, 6),
        "autocorr_direction": autocorr_dir,
        "autocorr_implication": autocorr_impl,
        "sample_period_volatility": round(vol, 4),
        "volatility_band": vol_band,
        "mean_atr_pct_of_price": round(atr_pct, 4),
        "mean_spread_points": float(evidence.get("mean_spread_points", 0.0)),
        "median_spread_points": median_spread,
        "max_spread_points": max_spread,
        "zero_spread_median_detected": median_spread <= 0.0,
        "missing_or_unreliable_spread_detected": unreliable_spread,
        "configured_fallback_spread_points": fallback_pts,
        "effective_simulated_mean_spread_points": round(eff_mean_pts, 2),
        "bar_count": bar_count,
        "short_sample_warning": bar_count < 3000,
    }


def build_backtest_evidence_facts(
    *,
    full_summary: dict[str, Any] | None,
    oos_eval: dict[str, Any],
    walk_forward: dict[str, Any] | None,
    cost_sensitivity: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Construct the authoritative deterministic backtest fact ledger for Agents 4 & 5."""
    full_m = (full_summary or {}).get("metrics", {})
    full_net = float(full_m.get("net_profit", 0.0)) if full_m else None
    is_net = float(oos_eval["in_sample"]["metrics"]["net_profit"])
    oos_net = float(oos_eval["out_of_sample"]["metrics"]["net_profit"])
    bench_oos_net = float(oos_eval["out_of_sample_benchmark"]["metrics"]["net_profit"])
    anti_leakage_passed = bool(oos_eval["anti_leakage_check"]["passed"])
    risk_halted = bool((full_summary or {}).get("risk_halted", False))

    bench_status, bench_delta = classify_benchmark_comparison(oos_net, bench_oos_net)
    pf_raw = full_m.get("profit_factor") if full_m else None
    pf_val = float(pf_raw) if isinstance(pf_raw, (int, float)) else None
    max_dd = float(full_m.get("max_drawdown_pct", 0.0)) if full_m else None
    win_rate = float(full_m.get("win_rate_pct", 0.0)) if full_m else None
    trade_count = int(full_m.get("trade_count", 0)) if full_m else None

    total_costs = None
    if full_m:
        total_costs = round(
            float(full_m.get("total_commission_usd", 0.0))
            + float(full_m.get("total_spread_cost_usd", 0.0))
            + float(full_m.get("total_slippage_cost_usd", 0.0)),
            4,
        )

    wf_pos = int(walk_forward.get("positive_oos_folds", 0)) if isinstance(walk_forward, dict) else None
    wf_total = int(walk_forward.get("n_folds", 0)) if isinstance(walk_forward, dict) else None
    wf_mean = walk_forward.get("mean_oos_net_profit") if isinstance(walk_forward, dict) else None
    if wf_total and wf_total > 0 and wf_pos is not None:
        if wf_pos == wf_total and isinstance(wf_mean, (int, float)) and wf_mean > 0:
            wf_consistency = "consistent"
        elif wf_pos <= wf_total // 2 or (isinstance(wf_mean, (int, float)) and wf_mean <= 0):
            wf_consistency = "weak"
        else:
            wf_consistency = "mixed"
    else:
        wf_consistency = "unavailable"

    cost_fragile = False
    if cost_sensitivity and len(cost_sensitivity) >= 2:
        base_row = next((r for r in cost_sensitivity if r.get("cost_multiplier") == 1.0), cost_sensitivity[0])
        stress_row = cost_sensitivity[-1]
        if float(base_row.get("net_profit", 0.0)) > 0 and float(stress_row.get("net_profit", 0.0)) <= 0:
            cost_fragile = True

    risk_violations: list[str] = []
    if risk_halted:
        risk_violations.append("drawdown_circuit_breaker_triggered")
    if max_dd is not None and max_dd >= 15.0:
        risk_violations.append("elevated_drawdown_ge_15pct")
    if not anti_leakage_passed:
        risk_violations.append("anti_leakage_failed")

    return {
        "full_net_profit": full_net,
        "full_profitability": classify_profitability(full_net) if full_net is not None else None,
        "in_sample_net_profit": is_net,
        "in_sample_profitability": classify_profitability(is_net),
        "out_of_sample_net_profit": oos_net,
        "out_of_sample_profitability": classify_profitability(oos_net),
        "benchmark_oos_net_profit": bench_oos_net,
        "benchmark_oos_profitability": classify_profitability(bench_oos_net),
        "oos_vs_benchmark_delta": bench_delta,
        "oos_relative_to_benchmark": bench_status,
        "profit_factor": pf_val,
        "profit_factor_status": (
            "unavailable" if pf_val is None else ("above_breakeven" if pf_val > 1.0 else "below_breakeven")
        ),
        "max_drawdown_pct": max_dd,
        "win_rate_pct": win_rate,
        "trade_count": trade_count,
        "total_costs_usd": total_costs,
        "cost_fragile": cost_fragile,
        "walk_forward_positive_folds": wf_pos,
        "walk_forward_total_folds": wf_total,
        "walk_forward_mean_oos": wf_mean,
        "walk_forward_consistency": wf_consistency,
        "risk_halted": risk_halted,
        "anti_leakage_passed": anti_leakage_passed,
        "risk_limit_violations": risk_violations,
    }


def _has_unnegated_pattern(text: str, positive_re: re.Pattern[str], negation_re: re.Pattern[str]) -> bool:
    for match in positive_re.finditer(text):
        window_start = max(0, match.start() - 48)
        prefix = text[window_start : match.end()]
        if not negation_re.search(prefix):
            return True
    return False


class DeterministicEvidenceGuard:
    """Validates AI agent outputs against authoritative deterministic facts without rewriting outputs."""

    @staticmethod
    def _check_universal_epistemic_rules(
        text_blob: str,
        contradictions: list[EvidenceContradiction],
    ) -> None:
        if _has_unnegated_pattern(text_blob, _UNSUPPORTED_CAUSAL_RE, _NEGATED_CAUSAL_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="UNSUPPORTED_CAUSAL_CLAIM",
                    severity="error",
                    field="summary",
                    expected_fact="Observational statistics cannot establish market causation or guarantee future returns.",
                    observed_claim="Unnegated causal or future-return guarantee claim.",
                    message="Rejected unsupported causal or future-guarantee claim in analytical text.",
                )
            )
        if _has_unnegated_pattern(text_blob, _CALIBRATED_PROB_CLAIM_RE, _NEGATED_PROB_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="HEURISTIC_MISREPRESENTED_AS_PROBABILITY",
                    severity="error",
                    field="heuristic_score",
                    expected_fact="score_is_calibrated=False (heuristic_uncalibrated)",
                    observed_claim="Claimed calibrated or statistical probability.",
                    message="Heuristic agent scores are uncalibrated and must never be presented as calibrated probabilities.",
                )
            )

    @staticmethod
    def _check_spread_interpretation(
        text_blob: str,
        unreliable_spread: bool,
        fallback_points: float | None,
        field_name: str,
        contradictions: list[EvidenceContradiction],
    ) -> None:
        if not unreliable_spread:
            return
        if _has_unnegated_pattern(text_blob, _ZERO_SPREAD_LIQUIDITY_CLAIM_RE, _NEGATED_ZERO_SPREAD_RE) or _has_unnegated_pattern(
            text_blob, _ZERO_COST_CLAIM_RE, _NEGATED_ZERO_SPREAD_RE
        ):
            fb_note = (
                f"Simulator substitutes configured fallback spread of {fallback_points:.1f} pts on zero-spread bars."
                if fallback_points is not None
                else "Zero recorded spread is a broker feed artifact, not zero execution cost."
            )
            contradictions.append(
                EvidenceContradiction(
                    rule_id="ZERO_SPREAD_MISINTERPRETED_AS_LIQUIDITY_OR_ZERO_COST",
                    severity="error",
                    field=field_name,
                    expected_fact=f"missing_or_unreliable_spread_detected=True; {fb_note}",
                    observed_claim="Interpreted zero recorded spread as proof of liquidity or zero/minimal execution costs.",
                    message=(
                        "Analytical contradiction: zero recorded MT5 spread is a feed artifact, not proof of high "
                        f"liquidity or zero execution cost. {fb_note}"
                    ),
                )
            )

    @classmethod
    def validate_market_analyst(
        cls,
        payload: dict[str, Any],
        market_facts: dict[str, Any],
    ) -> EvidenceValidationReport:
        contradictions: list[EvidenceContradiction] = []
        warnings: list[str] = []
        checked = [
            "lag1_return_autocorr",
            "autocorr_direction",
            "sample_period_volatility",
            "mean_atr_pct_of_price",
            "median_spread_points",
            "effective_simulated_mean_spread_points",
            "missing_or_unreliable_spread_detected",
            "max_spread_points",
            "bar_count",
        ]

        expected_dir = str(market_facts["autocorr_direction"])
        autocorr_val = float(market_facts["lag1_return_autocorr"])

        # 1. Machine-readable claim check (preferred primary check)
        claimed_dir = payload.get("autocorrelation_direction")
        if claimed_dir is not None and claimed_dir != expected_dir:
            contradictions.append(
                EvidenceContradiction(
                    rule_id="AUTOCORR_DIRECTION_MISMATCH",
                    severity="error",
                    field="autocorrelation_direction",
                    expected_fact=f"{expected_dir} (lag1_return_autocorr={autocorr_val:.6f})",
                    observed_claim=str(claimed_dir),
                    message=(
                        f"Claimed autocorrelation_direction='{claimed_dir}' contradicts deterministic "
                        f"lag-1 autocorrelation {autocorr_val:.6f} ({expected_dir})."
                    ),
                )
            )

        # 2. Prevent positive autocorrelation being automatically described as mean reversion (and vice versa)
        regime_text = " ".join(
            str(payload.get(k, ""))
            for k in ("regime_hypothesis", "proposed_mechanism", "summary", "reason_for_testing")
        )
        if expected_dir == "positive" and _has_unnegated_pattern(
            regime_text, _MEAN_REVERSION_CLAIM_RE, _NEGATED_MEAN_REV_RE
        ):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="POSITIVE_AUTOCORR_LABELED_MEAN_REVERSION",
                    severity="error",
                    field="regime_hypothesis",
                    expected_fact=f"positive lag1_return_autocorr={autocorr_val:.6f} implies directional persistence, not mean reversion",
                    observed_claim="Described positive lag-1 autocorrelation regime as mean-reverting.",
                    message=(
                        f"Analytical contradiction: positive lag-1 autocorrelation ({autocorr_val:.4f}) "
                        "indicates directional persistence, not mean reversion."
                    ),
                )
            )
        elif expected_dir == "negative" and _MOMENTUM_PERSISTENCE_CLAIM_RE.search(regime_text):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="NEGATIVE_AUTOCORR_LABELED_PERSISTENCE",
                    severity="error",
                    field="regime_hypothesis",
                    expected_fact=f"negative lag1_return_autocorr={autocorr_val:.6f} implies mean reversion, not directional persistence",
                    observed_claim="Described negative lag-1 autocorrelation regime as directional persistence.",
                    message=(
                        f"Analytical contradiction: negative lag-1 autocorrelation ({autocorr_val:.4f}) "
                        "indicates mean reversion, not trend persistence."
                    ),
                )
            )

        cls._check_spread_interpretation(
            regime_text,
            bool(market_facts.get("missing_or_unreliable_spread_detected", False)),
            market_facts.get("configured_fallback_spread_points"),
            "proposed_mechanism",
            contradictions,
        )
        cls._check_universal_epistemic_rules(regime_text, contradictions)

        if not payload.get("evidence_references"):
            warnings.append("Market Analyst omitted explicit machine-readable evidence_references.")

        has_err = any(c.severity == "error" for c in contradictions)
        status: EvidenceGuardStatus = (
            "contradiction_rejected" if has_err else ("flagged" if warnings else "passed")
        )
        return EvidenceValidationReport(
            status=status,
            passed=not has_err,
            contradictions=contradictions,
            warnings=warnings,
            authoritative_facts_checked=checked,
            original_output_preserved=True,
        )

    @classmethod
    def validate_backtest_reviewer(
        cls,
        payload: dict[str, Any],
        backtest_facts: dict[str, Any],
    ) -> EvidenceValidationReport:
        contradictions: list[EvidenceContradiction] = []
        warnings: list[str] = []
        checked = [
            "full_net_profit",
            "in_sample_net_profit",
            "out_of_sample_net_profit",
            "benchmark_oos_net_profit",
            "oos_relative_to_benchmark",
            "profit_factor",
            "max_drawdown_pct",
            "win_rate_pct",
            "total_costs_usd",
            "walk_forward_consistency",
            "risk_halted",
            "anti_leakage_passed",
        ]

        oos_net = float(backtest_facts["out_of_sample_net_profit"])
        bench_net = float(backtest_facts["benchmark_oos_net_profit"])
        expected_oos_prof = str(backtest_facts["out_of_sample_profitability"])
        expected_bench_status = str(backtest_facts["oos_relative_to_benchmark"])

        # 1. Machine-readable OOS profitability claim check
        claimed_prof = payload.get("oos_profitability_status")
        if claimed_prof is not None and claimed_prof != expected_oos_prof:
            contradictions.append(
                EvidenceContradiction(
                    rule_id="OOS_PROFITABILITY_MISMATCH",
                    severity="error",
                    field="oos_profitability_status",
                    expected_fact=f"{expected_oos_prof} (out_of_sample_net_profit={oos_net:.2f})",
                    observed_claim=str(claimed_prof),
                    message=(
                        f"Claimed oos_profitability_status='{claimed_prof}' contradicts deterministic "
                        f"OOS net profit {oos_net:.2f} USD ({expected_oos_prof})."
                    ),
                )
            )

        # 2. Machine-readable benchmark comparison check (prevents sign reversal AND profit conflation)
        claimed_bench = payload.get("benchmark_comparison_status")
        if claimed_bench is not None and claimed_bench != expected_bench_status:
            if (
                expected_bench_status == "outperforms_benchmark_while_unprofitable"
                and claimed_bench == "outperforms_benchmark_while_profitable"
            ):
                rule_id = "RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY"
            else:
                rule_id = "BENCHMARK_COMPARISON_REVERSED"
            contradictions.append(
                EvidenceContradiction(
                    rule_id=rule_id,
                    severity="error",
                    field="benchmark_comparison_status",
                    expected_fact=(
                        f"{expected_bench_status} (strategy OOS={oos_net:.2f} vs benchmark OOS={bench_net:.2f})"
                    ),
                    observed_claim=str(claimed_bench),
                    message=(
                        f"Claimed benchmark_comparison_status='{claimed_bench}' contradicts deterministic "
                        f"comparison ({oos_net:.2f} vs {bench_net:.2f} => {expected_bench_status})."
                    ),
                )
            )

        # 3. Secondary prose contradiction checks on summary (never rewriting!)
        summary_text = str(payload.get("summary", ""))
        if oos_net > bench_net + 1e-9 and _UNDERPERFORM_BENCH_RE.search(summary_text):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="BENCHMARK_COMPARISON_REVERSED",
                    severity="error",
                    field="summary",
                    expected_fact=f"strategy OOS ({oos_net:.2f}) > benchmark OOS ({bench_net:.2f}) [relative outperformance]",
                    observed_claim="Stated strategy underperforms the benchmark.",
                    message=(
                        f"Signed P&L comparison reversed: OOS {oos_net:.2f} USD is greater than benchmark "
                        f"{bench_net:.2f} USD (smaller loss, though still unprofitable)."
                    ),
                )
            )
        elif oos_net < bench_net - 1e-9 and _OUTPERFORM_BENCH_RE.search(summary_text):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="BENCHMARK_COMPARISON_REVERSED",
                    severity="error",
                    field="summary",
                    expected_fact=f"strategy OOS ({oos_net:.2f}) < benchmark OOS ({bench_net:.2f}) [underperforms benchmark]",
                    observed_claim="Stated strategy outperforms/beats the benchmark.",
                    message=(
                        f"Signed P&L comparison reversed: OOS {oos_net:.2f} USD is lower than benchmark {bench_net:.2f} USD."
                    ),
                )
            )

        if oos_net <= 0.0 and _has_unnegated_pattern(summary_text, _PROFITABLE_OOS_CLAIM_RE, _NEGATED_PROFIT_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY",
                    severity="error",
                    field="summary",
                    expected_fact=f"out_of_sample_net_profit={oos_net:.2f} (non-positive)",
                    observed_claim="Claimed OOS profitability or confirmed positive edge.",
                    message=f"Claimed positive OOS edge/profitability despite non-positive OOS net profit ({oos_net:.2f} USD).",
                )
            )

        if not bool(backtest_facts["anti_leakage_passed"]) and payload.get("review_verdict") != "invalid_methodology":
            contradictions.append(
                EvidenceContradiction(
                    rule_id="ANTI_LEAKAGE_VIOLATION_IGNORED",
                    severity="error",
                    field="review_verdict",
                    expected_fact="invalid_methodology (anti_leakage_passed=False)",
                    observed_claim=str(payload.get("review_verdict")),
                    message="Backtest Reviewer failed to mark review_verdict='invalid_methodology' after anti-leakage failure.",
                )
            )

        cls._check_universal_epistemic_rules(summary_text, contradictions)

        if not payload.get("evidence_references"):
            warnings.append("Backtest Reviewer omitted explicit machine-readable evidence_references.")

        has_err = any(c.severity == "error" for c in contradictions)
        status: EvidenceGuardStatus = (
            "contradiction_rejected" if has_err else ("flagged" if warnings else "passed")
        )
        return EvidenceValidationReport(
            status=status,
            passed=not has_err,
            contradictions=contradictions,
            warnings=warnings,
            authoritative_facts_checked=checked,
            original_output_preserved=True,
        )

    @classmethod
    def validate_coordinator_or_risk(
        cls,
        *,
        role: str,
        payload: dict[str, Any],
        backtest_facts: dict[str, Any] | None = None,
        spread_context: dict[str, Any] | None = None,
        market_facts: dict[str, Any] | None = None,
    ) -> EvidenceValidationReport:
        contradictions: list[EvidenceContradiction] = []
        warnings: list[str] = []
        checked = ["epistemic_rules"]

        summary_text = " ".join(
            str(payload.get(k, ""))
            for k in ("summary", "rationale", "entry_rule", "next_bounded_experiment")
            if payload.get(k)
        )
        cls._check_universal_epistemic_rules(summary_text, contradictions)

        if isinstance(spread_context, dict):
            checked.append("spread_interpretation")
            cls._check_spread_interpretation(
                summary_text,
                bool(spread_context.get("missing_or_unreliable_spread_detected", False)),
                spread_context.get("configured_fallback_spread_points"),
                "rationale" if role == "strategy_researcher" else "summary",
                contradictions,
            )

        if role == "research_coordinator":
            checked.append("hypothesis_discipline")
            autocorr_dir = (market_facts or {}).get("autocorr_direction")
            if autocorr_dir != "negative" and _has_unnegated_pattern(
                summary_text, _BREAKOUT_PROVES_MEAN_REV_RE, _NEGATED_BREAKOUT_MEAN_REV_RE
            ):
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="BREAKOUT_FAILURE_CONFLATED_WITH_MEAN_REVERSION",
                        severity="error",
                        field="next_bounded_experiment",
                        expected_fact=f"autocorr_direction={autocorr_dir}; breakout failure does not prove mean reversion.",
                        observed_claim="Concluded breakout failure proves/implies mean reversion without negative-autocorr evidence.",
                        message=(
                            "Hypothesis-discipline violation: failure of a breakout strategy does NOT prove "
                            "mean reversion; any mean-reversion proposal requires independent supporting evidence."
                        ),
                    )
                )

        if backtest_facts is not None:
            checked.extend(["out_of_sample_net_profit", "anti_leakage_passed", "risk_halted"])
            oos_net = float(backtest_facts["out_of_sample_net_profit"])
            if oos_net <= 0.0 and _has_unnegated_pattern(summary_text, _PROFITABLE_OOS_CLAIM_RE, _NEGATED_PROFIT_RE):
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY",
                        severity="error",
                        field="summary",
                        expected_fact=f"out_of_sample_net_profit={oos_net:.2f} (non-positive)",
                        observed_claim=f"{role} claimed positive OOS edge/profitability.",
                        message=f"{role} claimed positive OOS edge despite deterministic OOS net profit {oos_net:.2f} USD.",
                    )
                )
            if not bool(backtest_facts["anti_leakage_passed"]) and role == "research_coordinator":
                if payload.get("decision") != "reject_invalid_methodology":
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="ANTI_LEAKAGE_VIOLATION_IGNORED",
                            severity="error",
                            field="decision",
                            expected_fact="reject_invalid_methodology",
                            observed_claim=str(payload.get("decision")),
                            message="Coordinator did not reject invalid methodology after anti-leakage failure.",
                        )
                    )

        has_err = any(c.severity == "error" for c in contradictions)
        status: EvidenceGuardStatus = (
            "contradiction_rejected" if has_err else ("flagged" if warnings else "passed")
        )
        return EvidenceValidationReport(
            status=status,
            passed=not has_err,
            contradictions=contradictions,
            warnings=warnings,
            authoritative_facts_checked=checked,
            original_output_preserved=True,
        )
