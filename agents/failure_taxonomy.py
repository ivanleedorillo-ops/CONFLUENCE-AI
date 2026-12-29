"""CONFLUENCE AI V1.6 Structured Failure Recognition Engine & Provider Failure Classification.

NON-NEGOTIABLE SCIENTIFIC & ENGINEERING INVARIANTS:
  - Strictly separates infrastructure/provider failures from quantitative strategy weaknesses.
  - NEVER interprets an infrastructure failure (e.g., HTTP 502, timeout, schema error) as evidence
    that a trading strategy is unprofitable or scientifically falsified.
  - Every recognized failure record links explicitly to its underlying evidence IDs and evaluation scope.
  - Distinguishes authoritative confirmed usage, authoritative zero (pre-dispatch/client-rejected),
    zero confirmed on HTTP 5xx (provider returned error without usage metadata), and unresolved timeout usage.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

# ---------------------------------------------------------------------------
# Phase A1 — Granular 12-class Provider / Execution Failure Classification
# ---------------------------------------------------------------------------

ProviderFailureClass = Literal[
    "provider_http_5xx",
    "provider_http_4xx",
    "rate_limit_rejection",
    "connection_failure",
    "timeout_unresolved_usage",
    "invalid_model_json",
    "schema_rejection",
    "truncated_output",
    "evidence_contradiction",
    "budget_exhausted",
    "operator_cancellation",
    "internal_execution_failure",
]

ALL_PROVIDER_FAILURE_CLASSES: tuple[ProviderFailureClass, ...] = (
    "provider_http_5xx",
    "provider_http_4xx",
    "rate_limit_rejection",
    "connection_failure",
    "timeout_unresolved_usage",
    "invalid_model_json",
    "schema_rejection",
    "truncated_output",
    "evidence_contradiction",
    "budget_exhausted",
    "operator_cancellation",
    "internal_execution_failure",
)

UsageAccountingBasis = Literal[
    "authoritative_provider_usage",
    "authoritative_zero_not_dispatched",
    "authoritative_zero_client_rejected",
    "zero_confirmed_provider_http_5xx",
    "unresolved_in_flight_unknown",
    "estimated_local_fallback",
]

# ---------------------------------------------------------------------------
# Phase C — Two-Axis Research Failure Taxonomy
# ---------------------------------------------------------------------------

InfrastructureFailureCode = Literal[
    "provider_unavailable",
    "provider_http_5xx",
    "unresolved_timeout",
    "invalid_schema",
    "output_truncated",
    "evidence_contradiction",
    "budget_exhausted",
    "interrupted_execution",
]

ALL_INFRASTRUCTURE_FAILURE_CODES: tuple[InfrastructureFailureCode, ...] = (
    "provider_unavailable",
    "provider_http_5xx",
    "unresolved_timeout",
    "invalid_schema",
    "output_truncated",
    "evidence_contradiction",
    "budget_exhausted",
    "interrupted_execution",
)

QuantitativeWeaknessCode = Literal[
    "negative_training_profitability",
    "negative_validation_profitability",
    "benchmark_underperformance",
    "excessive_drawdown",
    "directional_performance_asymmetry",
    "excessive_transaction_costs",
    "cost_stress_instability",
    "walk_forward_instability",
    "insufficient_trade_sample",
    "unreliable_market_data",
    "missing_financial_realism",
    "overfitting_risk",
    "insufficient_regime_coverage",
]

ALL_QUANTITATIVE_WEAKNESS_CODES: tuple[QuantitativeWeaknessCode, ...] = (
    "negative_training_profitability",
    "negative_validation_profitability",
    "benchmark_underperformance",
    "excessive_drawdown",
    "directional_performance_asymmetry",
    "excessive_transaction_costs",
    "cost_stress_instability",
    "walk_forward_instability",
    "insufficient_trade_sample",
    "unreliable_market_data",
    "missing_financial_realism",
    "overfitting_risk",
    "insufficient_regime_coverage",
)


def classify_provider_failure(
    *,
    http_status: int | None = None,
    error_category: str | None = None,
    fallback_category: str | None = None,
    finish_reason: str | None = None,
    evidence_contradiction_count: int = 0,
    is_json_decode_error: bool = False,
    is_schema_validation_error: bool = False,
) -> ProviderFailureClass:
    """Deterministically map low-level HTTP/transport/parsing/guard signals to the 12 canonical A1 classes."""
    cat = (error_category or fallback_category or "").strip().lower()

    if cat in ALL_PROVIDER_FAILURE_CLASSES:
        return cat  # type: ignore[return-value]

    if evidence_contradiction_count > 0 or cat == "evidence_contradiction":
        return "evidence_contradiction"

    if finish_reason == "length" or cat in ("output_truncated_max_tokens", "truncated_output"):
        return "truncated_output"

    if cat in ("cancelled", "operator_cancellation", "emergency_stop", "emergency_stop_active"):
        return "operator_cancellation"

    if cat in ("budget_exhausted", "budget_overshoot", "daily_budget_exhausted", "grant_budget_exhausted"):
        return "budget_exhausted"

    if http_status == 429 or cat in ("rate_limited", "rate_limit_rejection"):
        return "rate_limit_rejection"

    if http_status is not None and 500 <= int(http_status) <= 599:
        return "provider_http_5xx"
    if cat in ("server_error", "http_5xx", "bad_gateway", "service_unavailable", "gateway_timeout"):
        return "provider_http_5xx"

    if http_status is not None and 400 <= int(http_status) <= 499:
        return "provider_http_4xx"
    if cat in (
        "bad_request",
        "authentication_failed",
        "model_not_found",
        "model_deprecated_or_gone",
        "http_client_error",
        "unsupported_reasoning_parameter",
        "invalid_model",
    ):
        return "provider_http_4xx"

    if cat in (
        "timeout",
        "response_timeout",
        "interrupted_response_streaming",
        "timeout_unresolved_usage",
    ):
        return "timeout_unresolved_usage"

    if cat in (
        "dns_resolution_failed",
        "dns_failure",
        "missing_windows_systemroot",
        "tls_error",
        "tls_failure",
        "tcp_connection_failure",
        "request_transmission_failure",
        "connection_error",
        "connection_failure",
        "not_configured",
    ):
        return "connection_failure"

    if is_json_decode_error or cat in ("invalid_model_json", "json_decode_error", "malformed_response"):
        return "invalid_model_json"

    if is_schema_validation_error or cat in ("schema_validation_failed", "schema_rejection"):
        return "schema_rejection"

    return "internal_execution_failure"


def map_provider_failure_to_infrastructure_code(failure_class: ProviderFailureClass) -> InfrastructureFailureCode:
    """Map an A1 12-class execution failure to its Phase C 8-class infrastructure taxonomy code."""
    mapping: dict[ProviderFailureClass, InfrastructureFailureCode] = {
        "provider_http_5xx": "provider_http_5xx",
        "provider_http_4xx": "provider_unavailable",
        "rate_limit_rejection": "provider_unavailable",
        "connection_failure": "provider_unavailable",
        "timeout_unresolved_usage": "unresolved_timeout",
        "invalid_model_json": "invalid_schema",
        "schema_rejection": "invalid_schema",
        "truncated_output": "output_truncated",
        "evidence_contradiction": "evidence_contradiction",
        "budget_exhausted": "budget_exhausted",
        "operator_cancellation": "interrupted_execution",
        "internal_execution_failure": "interrupted_execution",
    }
    return mapping[failure_class]


def classify_usage_accounting_basis(
    *,
    dispatched: bool,
    http_status: int | None,
    tokens_estimated: bool,
    unresolved: bool,
    actual_total_tokens: int,
) -> tuple[UsageAccountingBasis, bool]:
    """Explicitly distinguish authoritative zero vs. zero-confirmed HTTP 5xx vs. unresolved usage.

    Returns (usage_accounting_basis, tokens_authoritative).
    """
    if unresolved:
        return "unresolved_in_flight_unknown", False
    if not dispatched:
        return "authoritative_zero_not_dispatched", True
    if http_status is not None and 500 <= int(http_status) <= 599 and actual_total_tokens == 0:
        # An upstream HTTP 5xx (e.g., 502 Bad Gateway) returns no usage object; confirmed tokens = 0
        # does NOT prove zero upstream compute occurred before the gateway error!
        return "zero_confirmed_provider_http_5xx", False
    if http_status is not None and 400 <= int(http_status) <= 499 and actual_total_tokens == 0:
        return "authoritative_zero_client_rejected", True
    if tokens_estimated:
        return "estimated_local_fallback", False
    return "authoritative_provider_usage", True


@dataclass(frozen=True)
class StructuredFailureRecord:
    """Evidence-backed, scope-labeled failure or research weakness record."""

    axis: Literal["infrastructure", "quantitative_weakness"]
    code: str
    severity: Literal["info", "warning", "critical"]
    scope: str
    summary: str
    evidence_refs: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    affects_strategy_profitability_verdict: bool = False
    recorded_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FailureRecognitionEngine:
    """Deterministic analyzer separating infrastructure failures from quantitative research weaknesses."""

    MIN_RECOMMENDED_TRADES = 30
    EXCESSIVE_DRAWDOWN_PCT = 15.0
    EXCESSIVE_COST_RATIO_OF_GROSS = 0.35

    @classmethod
    def analyze_cycle_report(
        cls,
        report: dict[str, Any],
        *,
        experiment_id: str | None = None,
    ) -> dict[str, Any]:
        """Inspect a cycle/experiment report and return separated infrastructure & quantitative failure records."""
        exp_ref = experiment_id or str(report.get("experiment_id") or report.get("job_id") or "unknown")
        infra_records: list[StructuredFailureRecord] = []
        quant_records: list[StructuredFailureRecord] = []

        # ------------------------------------------------------------------
        # 1. Infrastructure / Provider Failures (NEVER indict strategy math!)
        # ------------------------------------------------------------------
        messages = report.get("messages") or []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or msg.get("agent") or "unknown")
            req_id = msg.get("request_id")
            ev_val = msg.get("evidence_validation") or {}
            ev_contradictions = int(ev_val.get("contradiction_count", 0)) if isinstance(ev_val, dict) else 0
            used_fb = bool(msg.get("used_fallback", False))
            exec_out = str(msg.get("execution_outcome") or "")
            http_status = msg.get("http_status")
            fb_cat = msg.get("fallback_category")
            finish_reason = msg.get("finish_reason")

            refs = [f"experiment:{exp_ref}", f"agent:{role}"]
            if req_id:
                refs.append(f"request:{req_id}")
            if msg.get("evidence_digest_id"):
                refs.append(f"digest:{msg['evidence_digest_id']}")

            if ev_contradictions > 0:
                infra_records.append(
                    StructuredFailureRecord(
                        axis="infrastructure",
                        code="evidence_contradiction",
                        severity="critical",
                        scope=f"agent:{role}",
                        summary=f"Agent [{role}] emitted {ev_contradictions} Evidence Guard contradiction(s).",
                        evidence_refs=refs,
                        metrics={"contradiction_count": ev_contradictions},
                        affects_strategy_profitability_verdict=False,
                    )
                )

            if used_fb or exec_out == "no_usable_output":
                p_class = classify_provider_failure(
                    http_status=int(http_status) if isinstance(http_status, int) else None,
                    fallback_category=str(fb_cat) if fb_cat else None,
                    finish_reason=str(finish_reason) if finish_reason else None,
                    evidence_contradiction_count=ev_contradictions,
                )
                infra_code = map_provider_failure_to_infrastructure_code(p_class)
                infra_records.append(
                    StructuredFailureRecord(
                        axis="infrastructure",
                        code=infra_code,
                        severity="critical" if p_class in ("timeout_unresolved_usage", "budget_exhausted") else "warning",
                        scope=f"agent:{role}",
                        summary=(
                            f"Agent [{role}] infrastructure failure [{p_class} -> {infra_code}]: "
                            f"{str(msg.get('fallback_reason') or 'provider fallback triggered')[:220]}"
                        ),
                        evidence_refs=refs,
                        metrics={
                            "provider_failure_class": p_class,
                            "http_status": http_status,
                            "finish_reason": finish_reason,
                            "latency_ms": msg.get("latency_ms"),
                        },
                        affects_strategy_profitability_verdict=False,
                    )
                )

        # Check top-level cycle interruption / budget exhaustion
        cycle_status = str(report.get("cycle_status") or report.get("terminal_status") or "")
        if cycle_status in ("budget_exhausted", "interrupted", "cancelled", "failed") and not infra_records:
            p_class = classify_provider_failure(error_category=cycle_status)
            infra_code = map_provider_failure_to_infrastructure_code(p_class)
            infra_records.append(
                StructuredFailureRecord(
                    axis="infrastructure",
                    code=infra_code,
                    severity="critical",
                    scope="cycle",
                    summary=f"Cycle [{exp_ref}] terminated with infrastructure status [{cycle_status}].",
                    evidence_refs=[f"experiment:{exp_ref}"],
                    metrics={"cycle_status": cycle_status},
                    affects_strategy_profitability_verdict=False,
                )
            )

        # ------------------------------------------------------------------
        # 2. Quantitative Strategy Weaknesses (strictly from deterministic metrics)
        # ------------------------------------------------------------------
        bt_summary = report.get("backtest_summary") or {}
        bt_metrics = bt_summary.get("metrics") or {}
        oos_eval = report.get("out_of_sample_evaluation") or {}
        multi_year = report.get("multi_year_report") or {}
        wf = report.get("walk_forward") or {}
        cost_sens = report.get("cost_sensitivity") or []
        exec_cost = report.get("execution_cost_context") or {}

        eval_mode = str(oos_eval.get("evaluation_mode") or "unknown")
        is_metrics = (oos_eval.get("in_sample") or {}).get("metrics") or {}
        oos_metrics = (oos_eval.get("out_of_sample") or {}).get("metrics") or {}
        bench_metrics = (oos_eval.get("out_of_sample_benchmark") or {}).get("metrics") or {}

        # 2a. Negative training profitability
        train_net = is_metrics.get("net_profit")
        if isinstance(train_net, (int, float)) and float(train_net) < 0.0:
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="negative_training_profitability",
                    severity="warning",
                    scope="standalone_training",
                    summary=f"Standalone training net profit was negative ({float(train_net):.2f} USD).",
                    evidence_refs=[f"experiment:{exp_ref}", f"train_net={float(train_net):.2f}"],
                    metrics={"train_net_profit_usd": round(float(train_net), 2), "evaluation_mode": eval_mode},
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2b. Negative validation / OOS profitability
        val_net = oos_metrics.get("net_profit")
        if isinstance(val_net, (int, float)) and float(val_net) < 0.0:
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="negative_validation_profitability",
                    severity="critical",
                    scope="standalone_validation",
                    summary=f"Standalone validation/OOS net profit was negative ({float(val_net):.2f} USD).",
                    evidence_refs=[f"experiment:{exp_ref}", f"val_net={float(val_net):.2f}"],
                    metrics={"validation_net_profit_usd": round(float(val_net), 2)},
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2c. Benchmark underperformance
        bench_net = bench_metrics.get("net_profit")
        if isinstance(val_net, (int, float)) and isinstance(bench_net, (int, float)) and float(val_net) < float(bench_net):
            excess = round(float(val_net) - float(bench_net), 2)
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="benchmark_underperformance",
                    severity="warning",
                    scope="standalone_validation",
                    summary=(
                        f"Validation strategy ({float(val_net):.2f} USD) underperformed passive benchmark "
                        f"({float(bench_net):.2f} USD) by {excess:.2f} USD."
                    ),
                    evidence_refs=[
                        f"experiment:{exp_ref}",
                        f"val_net={float(val_net):.2f}",
                        f"benchmark_net={float(bench_net):.2f}",
                    ],
                    metrics={
                        "validation_net_profit_usd": round(float(val_net), 2),
                        "benchmark_net_profit_usd": round(float(bench_net), 2),
                        "excess_net_usd": excess,
                    },
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2d. Excessive drawdown or risk halt
        max_dd = bt_metrics.get("max_drawdown_pct")
        risk_halted = bool(bt_summary.get("risk_halted", False))
        if risk_halted or (isinstance(max_dd, (int, float)) and float(max_dd) >= cls.EXCESSIVE_DRAWDOWN_PCT):
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="excessive_drawdown",
                    severity="critical" if risk_halted else "warning",
                    scope="combined_train_validation",
                    summary=(
                        f"Simulated maximum drawdown reached {float(max_dd or 0.0):.2f}% "
                        f"(risk_halted={risk_halted})."
                    ),
                    evidence_refs=[f"experiment:{exp_ref}", f"max_dd_pct={float(max_dd or 0.0):.4f}"],
                    metrics={"max_drawdown_pct": float(max_dd or 0.0), "risk_halted": risk_halted},
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2e. Directional performance asymmetry (long vs short)
        comb_my = multi_year.get("combined_training_and_validation") or {}
        ls = comb_my.get("long_short_breakdown") or {}
        long_net = (ls.get("long") or {}).get("net_profit_usd")
        short_net = (ls.get("short") or {}).get("net_profit_usd")
        if (
            isinstance(long_net, (int, float))
            and isinstance(short_net, (int, float))
            and ((long_net > 0 and short_net < 0) or (short_net > 0 and long_net < 0))
        ):
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="directional_performance_asymmetry",
                    severity="warning",
                    scope="combined_train_validation",
                    summary=(
                        f"Opposite-sign directional legs: long={float(long_net):.2f} USD vs "
                        f"short={float(short_net):.2f} USD."
                    ),
                    evidence_refs=[
                        f"experiment:{exp_ref}",
                        f"long_net={float(long_net):.2f}",
                        f"short_net={float(short_net):.2f}",
                    ],
                    metrics={"long_net_usd": round(float(long_net), 2), "short_net_usd": round(float(short_net), 2)},
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2f. Excessive transaction costs
        tot_costs = (
            float(bt_metrics.get("total_commission_usd") or 0.0)
            + float(bt_metrics.get("total_spread_cost_usd") or 0.0)
            + float(bt_metrics.get("total_slippage_cost_usd") or 0.0)
        )
        comb_net = bt_metrics.get("net_profit")
        if isinstance(comb_net, (int, float)) and tot_costs > 0.0:
            gross_approx = float(comb_net) + tot_costs
            if (gross_approx > 0 and (tot_costs / gross_approx) >= cls.EXCESSIVE_COST_RATIO_OF_GROSS) or (
                float(comb_net) < 0 and gross_approx > 0
            ):
                quant_records.append(
                    StructuredFailureRecord(
                        axis="quantitative_weakness",
                        code="excessive_transaction_costs",
                        severity="warning",
                        scope="combined_train_validation",
                        summary=(
                            f"Simulated transaction costs ({tot_costs:.2f} USD) consumed a substantial share of "
                            f"gross PnL (~{gross_approx:.2f} USD)."
                        ),
                        evidence_refs=[f"experiment:{exp_ref}", f"total_costs_usd={tot_costs:.2f}"],
                        metrics={"total_costs_usd": round(tot_costs, 2), "gross_pnl_approx_usd": round(gross_approx, 2)},
                        affects_strategy_profitability_verdict=True,
                    )
                )

        # 2g. Cost-stress instability
        if isinstance(cost_sens, list) and cost_sens:
            c10 = next((c for c in cost_sens if abs(float(c.get("cost_multiplier", 0)) - 1.0) < 1e-6), None)
            c15 = next((c for c in cost_sens if abs(float(c.get("cost_multiplier", 0)) - 1.5) < 1e-6), None)
            if c10 and c15:
                n10 = float(c10.get("net_profit", 0.0))
                n15 = float(c15.get("net_profit", 0.0))
                if (n10 > 0 and n15 <= 0) or (n10 > 0 and ((n10 - n15) / n10) >= 0.40):
                    quant_records.append(
                        StructuredFailureRecord(
                            axis="quantitative_weakness",
                            code="cost_stress_instability",
                            severity="warning",
                            scope="cost_sensitivity",
                            summary=f"1.5x cost stress materially degraded net profit ({n10:.2f} -> {n15:.2f} USD).",
                            evidence_refs=[f"experiment:{exp_ref}", f"cost_1_0x={n10:.2f}", f"cost_1_5x={n15:.2f}"],
                            metrics={"net_1_0x": n10, "net_1_5x": n15},
                            affects_strategy_profitability_verdict=True,
                        )
                    )

        # 2h. Walk-forward instability
        if isinstance(wf, dict) and wf.get("n_folds"):
            n_folds = int(wf.get("n_folds", 0))
            pos_folds = int(wf.get("positive_oos_folds", 0))
            if n_folds > 0 and pos_folds < max(1, (n_folds + 1) // 2):
                quant_records.append(
                    StructuredFailureRecord(
                        axis="quantitative_weakness",
                        code="walk_forward_instability",
                        severity="warning",
                        scope="walk_forward",
                        summary=f"Walk-forward consistency low ({pos_folds}/{n_folds} positive OOS folds).",
                        evidence_refs=[f"experiment:{exp_ref}", f"wf_positive_folds={pos_folds}/{n_folds}"],
                        metrics={"positive_oos_folds": pos_folds, "n_folds": n_folds},
                        affects_strategy_profitability_verdict=True,
                    )
                )

        # 2i. Insufficient trade sample
        trade_count = bt_metrics.get("trade_count")
        val_trades = oos_metrics.get("trade_count")
        if (isinstance(trade_count, int) and trade_count < cls.MIN_RECOMMENDED_TRADES) or (
            isinstance(val_trades, int) and val_trades < 15
        ):
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="insufficient_trade_sample",
                    severity="warning",
                    scope="combined_train_validation",
                    summary=f"Low trade sample size (combined={trade_count}, validation={val_trades}).",
                    evidence_refs=[f"experiment:{exp_ref}", f"trade_count={trade_count}"],
                    metrics={"combined_trades": trade_count, "validation_trades": val_trades},
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2j. Unreliable market data (zero/missing spreads)
        if exec_cost.get("missing_or_unreliable_spread_detected"):
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="unreliable_market_data",
                    severity="warning",
                    scope="market_data_quality",
                    summary=(
                        f"Unreliable spread observations ({exec_cost.get('zero_spread_bar_pct', 0)}% zero-spread bars); "
                        f"simulator substituted {exec_cost.get('configured_fallback_spread_points')} pt fallback."
                    ),
                    evidence_refs=[
                        f"experiment:{exp_ref}",
                        f"zero_spread_bar_pct={exec_cost.get('zero_spread_bar_pct')}",
                    ],
                    metrics={
                        "zero_spread_bar_pct": exec_cost.get("zero_spread_bar_pct"),
                        "effective_simulated_mean_spread_points": exec_cost.get("effective_simulated_mean_spread_points"),
                    },
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2k. Missing financial realism (unmodeled overnight swap/financing & margin)
        quant_records.append(
            StructuredFailureRecord(
                axis="quantitative_weakness",
                code="missing_financial_realism",
                severity="info",
                scope="simulation_assumptions",
                summary=(
                    "Historical overnight swap/financing carry, broker margin/liquidation rules, and order-book "
                    "liquidity depth are not modeled in the deterministic baseline."
                ),
                evidence_refs=[f"experiment:{exp_ref}", "unmodeled:swap_financing_and_margin"],
                metrics={"overnight_swap_modeled": False, "broker_margin_modeled": False},
                affects_strategy_profitability_verdict=False,
            )
        )

        # 2l. Overfitting risk (IS vs OOS divergence or anti-leakage failure)
        anti_leak_ok = (oos_eval.get("anti_leakage_check") or {}).get("passed", True)
        if (not anti_leak_ok) or (
            isinstance(train_net, (int, float))
            and isinstance(val_net, (int, float))
            and float(train_net) > 0
            and float(val_net) < 0
        ):
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="overfitting_risk",
                    severity="critical" if not anti_leak_ok else "warning",
                    scope="in_sample_vs_validation",
                    summary=(
                        f"Potential overfitting or methodology concern (anti_leakage={anti_leak_ok}, "
                        f"train_net={train_net}, val_net={val_net})."
                    ),
                    evidence_refs=[f"experiment:{exp_ref}", f"anti_leakage={anti_leak_ok}"],
                    metrics={"anti_leakage_passed": anti_leak_ok, "train_net": train_net, "val_net": val_net},
                    affects_strategy_profitability_verdict=True,
                )
            )

        # 2m. Insufficient regime coverage (short window < 180d or < 3000 bars)
        bars_proc = bt_metrics.get("bars_processed")
        span_days = comb_my.get("span_days")
        if (isinstance(span_days, (int, float)) and float(span_days) < 180.0) or (
            isinstance(bars_proc, int) and bars_proc < 3000
        ):
            quant_records.append(
                StructuredFailureRecord(
                    axis="quantitative_weakness",
                    code="insufficient_regime_coverage",
                    severity="warning",
                    scope="sample_coverage",
                    summary=f"Limited sample span ({bars_proc} bars, {span_days} days) restricts regime diversity.",
                    evidence_refs=[f"experiment:{exp_ref}", f"bars_processed={bars_proc}"],
                    metrics={"bars_processed": bars_proc, "span_days": span_days},
                    affects_strategy_profitability_verdict=True,
                )
            )

        return {
            "experiment_id": exp_ref,
            "infrastructure_failures": [r.to_dict() for r in infra_records],
            "quantitative_weaknesses": [r.to_dict() for r in quant_records],
            "infrastructure_failure_codes": sorted({r.code for r in infra_records}),
            "quantitative_weakness_codes": sorted({r.code for r in quant_records}),
            "has_infrastructure_failure": bool(infra_records),
            "has_quantitative_weakness": any(r.affects_strategy_profitability_verdict for r in quant_records),
            "separation_note": (
                "Infrastructure/provider failures are tracked strictly separately from quantitative strategy "
                "weaknesses and MUST NOT be interpreted as proof of strategy unprofitability."
            ),
        }


# ---------------------------------------------------------------------------
# V1.9.4 Section 6.7 — 4-Domain Trade Outcome & Mistake Attribution Taxonomy
# ---------------------------------------------------------------------------

TradeFailureDomain = Literal[
    "strategy_related",
    "execution_related",
    "infrastructure_related",
    "human_related",
    "none",
]

TRADE_FAILURE_CATEGORY_TO_DOMAIN: dict[str, TradeFailureDomain] = {
    "strategy_failure": "strategy_related",
    "false_breakout": "strategy_related",
    "whipsaw": "strategy_related",
    "incorrect_market_regime": "strategy_related",
    "inadequate_protective_exit": "strategy_related",
    "unclassified_failure": "strategy_related",
    "insufficient_evidence": "strategy_related",
    "excessive_costs": "execution_related",
    "excessive_slippage": "execution_related",
    "data_quality_failure": "infrastructure_related",
    "clock_integrity_failure": "infrastructure_related",
    "infrastructure_failure": "infrastructure_related",
    "manual_intervention": "human_related",
}


def classify_trade_failure_domain(
    *,
    failure_category: str | None,
    net_realized_pnl: float,
    sample_size_pure_ai: int = 1,
    min_sample_for_hypothesis: int = 5,
) -> dict[str, Any]:
    """Map any trade outcome into the V1.9.4 4-domain taxonomy while blocking single-trade overreaction."""
    cat = (failure_category or "").strip().lower()
    domain: TradeFailureDomain = TRADE_FAILURE_CATEGORY_TO_DOMAIN.get(cat, "none" if net_realized_pnl >= 0 else "strategy_related")
    eligible_for_hypothesis = (
        domain in ("strategy_related", "execution_related")
        and sample_size_pure_ai >= min_sample_for_hypothesis
    )
    return {
        "failure_domain": domain,
        "failure_category": cat or None,
        "triggers_automatic_strategy_modification": False,
        "triggers_automatic_strategy_promotion": False,
        "hypothesis_generation_allowed": eligible_for_hypothesis,
        "sample_size_pure_ai": sample_size_pure_ai,
        "min_sample_for_hypothesis": min_sample_for_hypothesis,
        "scientific_rule": (
            "A single loss never triggers automatic strategy modification; a single win never triggers automatic promotion."
        ),
    }
