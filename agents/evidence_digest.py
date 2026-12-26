"""V1.5.2 Compact Evidence Protocol (CEP) — Versioned, Deterministic Inter-Agent Evidence Digests.

NON-NEGOTIABLE SCIENTIFIC & SECURITY INVARIANTS:
  - Separates complete locally stored research artifacts from compact agent-facing evidence payloads.
  - Deterministic numeric values from the Python engine remain the sole authoritative source.
  - Enforces strict per-agent scope contracts:
      * Agent 1 (Market Analyst): Training-period stats, causal regime features, data quality, eligible memory ONLY.
      * Agent 2 (Strategy Researcher): Compact market observations, hypothesis ID, pinned spec, cost constraints ONLY.
      * Agent 3 (Risk Analyst): Instrument contract specs, exposure facts, cost assumptions, risk limits, compact spec.
      * Agent 4 (Backtest Reviewer): Train/val metrics, benchmark comparison, long/short, cost sensitivity, WF folds,
        compact annual/regime summaries, material limitations. ZERO equity curves or trade ledgers.
      * Agent 5 (Research Coordinator): Verified evidence digest, essential structured agent verdicts, Evidence Guard
        status, disagreements, proposal eligibility, limitations. ZERO verbatim transcripts of prior agents.
  - Preserves every fact needed to detect contradictions, negative training P&L, benchmark underperformance,
    long/short asymmetry, regime dependence, drawdown, cost sensitivity, and unmodeled constraints.
  - Explicitly forbids leaking protected holdout or excluded-tail data into any digest.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

EVIDENCE_DIGEST_VERSION = "cep_v1.5.2"

OMITTED_FINANCING_CONSTRAINTS_COMPACT = (
    "Unmodeled: overnight swap/financing (magnitude & direction unknown), margin requirements, live liquidity."
)


def compute_evidence_digest_id(role: str, payload: dict[str, Any]) -> str:
    """Compute a deterministic, reproducible evidence digest identifier traceable to its structured payload."""
    canonical = json.dumps(
        {"version": EVIDENCE_DIGEST_VERSION, "role": role, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return f"ed-{hashlib.sha256(canonical).hexdigest()[:12]}"


def _round_opt(val: Any, ndigits: int = 2) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return round(float(val), ndigits)
    return None


def _compact_spread_block(spread_ctx: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(spread_ctx, dict):
        return {}
    return {
        "mode": spread_ctx.get("spread_mode"),
        "rec_mean_pts": spread_ctx.get("recorded_mean_spread_points"),
        "rec_med_pts": spread_ctx.get("recorded_median_spread_points"),
        "rec_max_pts": spread_ctx.get("recorded_max_spread_points"),
        "zero_bars": spread_ctx.get("zero_spread_bar_count"),
        "zero_pct": spread_ctx.get("zero_spread_bar_pct"),
        "missing_bars": spread_ctx.get("missing_spread_bar_count"),
        "unreliable": bool(spread_ctx.get("missing_or_unreliable_spread_detected", False)),
        "fallback_pts": spread_ctx.get("configured_fallback_spread_points"),
        "eff_mean_pts": spread_ctx.get("effective_simulated_mean_spread_points"),
        "eff_mean_usd": spread_ctx.get("effective_simulated_mean_spread_usd"),
        "slip_pts_side": spread_ctx.get("slippage_points_per_side"),
        "rt_slip_usd": spread_ctx.get("estimated_round_turn_slippage_usd"),
        "comm_per_lot_usd": spread_ctx.get("commission_per_lot_round_turn_usd"),
        "rt_comm_usd": spread_ctx.get("estimated_round_turn_commission_usd"),
    }


def _compact_training_regime_summary(causal_regime_summary: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(causal_regime_summary, dict):
        return None
    obs = causal_regime_summary.get("observed_summary") or {}
    counts = causal_regime_summary.get("inferred_regime_counts_heuristic_only") or {}
    vol_c = counts.get("volatility_regime_heuristic") or counts.get("volatility") or {}
    trend_c = counts.get("trend_regime_heuristic") or counts.get("trend") or {}
    return {
        "scope": "train_only_causal",
        "bars": causal_regime_summary.get("bars_processed"),
        "atr_med": _round_opt(obs.get("atr_pct_median"), 4),
        "rvol24_med": _round_opt(obs.get("rolling_vol_24_median"), 6),
        "vol_counts": vol_c,
        "trend_counts": trend_c,
    }


# ---------------------------------------------------------------------------
# Agent 1 — Market Analyst Evidence Contract
# ---------------------------------------------------------------------------
def build_market_analyst_digest(
    *,
    dataset_ref: str,
    evidence: dict[str, Any],
    market_facts: dict[str, Any],
    spread_ctx: dict[str, Any],
    prior_findings: list[dict[str, Any]] | None,
    causal_regime_summary: dict[str, Any] | None,
    round_number: int,
    evaluation_scope: str = "training_only",
) -> dict[str, Any]:
    """Agent 1 Contract: Training stats + causal regime summary + data quality + eligible memory ONLY.

    Preserves the `statistics` key for backward-compatible perturbation-invariance checks while stripping
    duplicated fields and verbose prose paragraphs.
    """
    dataset_label = Path(dataset_ref).name
    compact_stats = {
        "symbol": evidence.get("symbol"),
        "timeframe": evidence.get("timeframe"),
        "bar_count": evidence.get("bar_count"),
        "lag1_return_autocorr": evidence.get("lag1_return_autocorr"),
        "autocorr_direction": market_facts.get("autocorr_direction"),
        "autocorr_implication": market_facts.get("autocorr_implication"),
        "mean_atr_pct_of_price": evidence.get("mean_atr_pct_of_price"),
        "sample_period_volatility": evidence.get("sample_period_volatility"),
        "volatility_band": market_facts.get("volatility_band"),
        "price_range_pct": evidence.get("price_range_pct"),
        "mean_tick_volume_proxy": evidence.get("mean_tick_volume_proxy"),
        "prior_memory_count": len(prior_findings or []),
    }
    quality_notes = [
        "MT5 tick_volume counts broker ticks, NOT centralized exchange volume.",
    ]
    if spread_ctx.get("missing_or_unreliable_spread_detected"):
        quality_notes.append(
            f"Zero spread on {spread_ctx.get('zero_spread_bar_count')}/{evidence.get('bar_count')} bars "
            f"({spread_ctx.get('zero_spread_bar_pct')}%) is a broker feed artifact, NOT liquidity/zero cost; "
            f"sim substitutes {spread_ctx.get('configured_fallback_spread_points')}pt fallback "
            f"(eff mean {spread_ctx.get('effective_simulated_mean_spread_points')}pts)."
        )
    if market_facts.get("short_sample_warning"):
        quality_notes.append("Short sample (<3000 bars): limited macro regime diversity.")

    compact_prior = [
        {
            "cat": p.get("category"),
            "out": p.get("outcome"),
            "note": str(p.get("summary", ""))[:100],
        }
        for p in (prior_findings or [])[:3]
    ]

    core: dict[str, Any] = {
        "digest_version": EVIDENCE_DIGEST_VERSION,
        "scope": evaluation_scope,
        "dataset": dataset_label,
        "round": round_number,
        "statistics": compact_stats,
        "cost_context": _compact_spread_block(spread_ctx),
        "data_quality": quality_notes,
        "prior_memory": compact_prior,
    }
    compact_regime = _compact_training_regime_summary(causal_regime_summary)
    if compact_regime is not None:
        core["causal_regime_train"] = compact_regime

    core["evidence_id"] = compute_evidence_digest_id("market_analyst", core)
    return core


# ---------------------------------------------------------------------------
# Agent 2 — Strategy Researcher Evidence Contract
# ---------------------------------------------------------------------------
def build_strategy_researcher_digest(
    *,
    analyst_payload: dict[str, Any],
    analyst_evidence: dict[str, Any],
    strategy_override: str | None,
    template_defaults: dict[str, Any],
    pinned_params: dict[str, Any] | None,
    spread_ctx: dict[str, Any] | None,
    round_number: int,
) -> dict[str, Any]:
    """Agent 2 Contract: Compact market observations + hypothesis ID + pinned spec + cost constraints.

    Excludes redundant Market Analyst prose and unrelated template defaults when strategy is pinned.
    """
    market_obs = {
        "hyp_id": analyst_payload.get("hypothesis_id"),
        "symbol": analyst_payload.get("symbol"),
        "timeframe": analyst_payload.get("timeframe"),
        "bars": analyst_evidence.get("bar_count"),
        "lag1_autocorr": analyst_evidence.get("lag1_return_autocorr"),
        "autocorr_dir": analyst_payload.get("autocorrelation_direction"),
        "mean_atr_pct": analyst_evidence.get("mean_atr_pct_of_price"),
        "regime": analyst_payload.get("regime_hypothesis"),
        "rec_strategy": analyst_payload.get("recommended_baseline_strategy"),
        "refs": list(analyst_payload.get("evidence_references") or [])[:4],
    }
    cost_constraints = (
        {
            "eff_mean_spread_pts": spread_ctx.get("effective_simulated_mean_spread_points"),
            "fallback_spread_pts": spread_ctx.get("configured_fallback_spread_points"),
            "zero_spread_pct": spread_ctx.get("zero_spread_bar_pct"),
            "unreliable_spread": bool(spread_ctx.get("missing_or_unreliable_spread_detected", False)),
            "slip_pts_side": spread_ctx.get("slippage_points_per_side"),
            "comm_per_lot_usd": spread_ctx.get("commission_per_lot_round_turn_usd"),
        }
        if isinstance(spread_ctx, dict)
        else {}
    )
    core: dict[str, Any] = {
        "digest_version": EVIDENCE_DIGEST_VERSION,
        "round": round_number,
        "analyst_digest": market_obs,
        "forced_template": strategy_override,
        "template_parameters": template_defaults,
        "params_locked": pinned_params is not None,
        "cost_constraints": cost_constraints,
        "limitations": [
            "Approved causal baselines only; zero-spread bars use fallback spread.",
        ],
    }
    if pinned_params is not None:
        core["pinned_params"] = dict(pinned_params)
    core["evidence_id"] = compute_evidence_digest_id("strategy_researcher", core)
    return core


# ---------------------------------------------------------------------------
# Agent 3 — Risk Analyst Evidence Contract
# ---------------------------------------------------------------------------
def build_risk_analyst_digest(
    *,
    symbol: str,
    contract_size: float,
    point: float,
    median_price: float,
    spec_payload: dict[str, Any],
    financial_facts: dict[str, Any],
    spread_ctx: dict[str, Any],
    risk_controls: dict[str, Any],
    deterministic_flags: list[str],
    train_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Agent 3 Contract: Contract metadata, authoritative exposure facts, cost assumptions, risk limits, compact spec.

    Preserves `authoritative_financial_facts` key (with compact fields, omitting redundant verbose paragraph).
    """
    compact_fin_facts = {
        k: v
        for k, v in financial_facts.items()
        if k != "unit_disambiguation_note"
    }
    compact_spec = {
        "strategy_name": spec_payload.get("strategy_name"),
        "parameters": spec_payload.get("parameters"),
        "parameters_pinned": bool(spec_payload.get("parameters_pinned", False)),
        "entry_rule": str(spec_payload.get("entry_rule") or "")[:180],
        "exit_rule": str(spec_payload.get("exit_rule") or "")[:180],
    }
    compact_risk = {
        "sizing_mode": risk_controls.get("sizing_mode"),
        "proposed_lots": risk_controls.get("proposed_lots"),
        "max_position_lots": risk_controls.get("max_position_lots"),
        "leverage_ratio": risk_controls.get("leverage_ratio"),
        "stop_loss_atr_mult": risk_controls.get("stop_loss_atr_mult"),
        "take_profit_atr_mult": risk_controls.get("take_profit_atr_mult"),
        "hard_stop_loss_configured": bool(risk_controls.get("hard_stop_loss_configured", False)),
        "max_drawdown_halt_pct": risk_controls.get("max_drawdown_halt_pct"),
        "margin_mode": risk_controls.get("margin_requirement_mode"),
    }
    compact_cost_assumptions = {
        "execution_model": spread_ctx.get("execution_model"),
        "spread_mode": spread_ctx.get("spread_mode"),
        "default_spread_fallback_points": spread_ctx.get(
            "default_spread_fallback_points", spread_ctx.get("configured_fallback_spread_points")
        ),
        "mean_spread_points": spread_ctx.get("recorded_mean_spread_points", spread_ctx.get("mean_spread_points")),
        "median_spread_points": spread_ctx.get("recorded_median_spread_points", spread_ctx.get("median_spread_points")),
        "max_spread_points": spread_ctx.get("recorded_max_spread_points", spread_ctx.get("max_spread_points")),
        "zero_spread_bar_pct": spread_ctx.get("zero_spread_bar_pct"),
        "missing_or_unreliable_spread_detected": bool(spread_ctx.get("missing_or_unreliable_spread_detected", False)),
        "effective_simulated_mean_spread_points": spread_ctx.get("effective_simulated_mean_spread_points"),
        "slippage_points_per_side": spread_ctx.get("slippage_points_per_side"),
        "estimated_round_turn_slippage_usd": spread_ctx.get("estimated_round_turn_slippage_usd"),
        "commission_per_lot_round_turn_usd": spread_ctx.get("commission_per_lot_round_turn_usd"),
        "estimated_round_turn_commission_usd": spread_ctx.get("estimated_round_turn_commission_usd"),
    }
    core: dict[str, Any] = {
        "digest_version": EVIDENCE_DIGEST_VERSION,
        "phase": "pre_backtest_critique",
        "instrument": {
            "symbol": symbol,
            "contract_size": contract_size,
            "point": point,
            "median_price": median_price,
        },
        "strategy_spec": compact_spec,
        "authoritative_financial_facts": compact_fin_facts,
        "cost_assumptions": compact_cost_assumptions,
        "risk_limits": compact_risk,
        "deterministic_flags": list(deterministic_flags),
        "notes": f"USD only; {OMITTED_FINANCING_CONSTRAINTS_COMPACT}",
    }
    if train_stats:
        core["train_stats"] = {
            "bars": train_stats.get("bar_count"),
            "lag1_autocorr": train_stats.get("lag1_return_autocorr"),
            "mean_atr_pct": train_stats.get("mean_atr_pct_of_price"),
        }
    core["evidence_id"] = compute_evidence_digest_id("risk_analyst", core)
    return core


# ---------------------------------------------------------------------------
# Agent 4 — Backtest Reviewer Evidence Contract
# ---------------------------------------------------------------------------
def build_backtest_reviewer_digest(
    *,
    symbol: str,
    timeframe: str,
    evaluation_mode: str,
    strategy_name: str,
    strategy_params: dict[str, Any],
    backtest_facts: dict[str, Any],
    walk_forward: dict[str, Any] | None,
    cost_sensitivity: list[dict[str, Any]] | None,
    spread_ctx: dict[str, Any] | None,
    multi_year_report: dict[str, Any] | None,
    deterministic_findings: list[str],
    manifest_fingerprint: str | None = None,
    holdout_locked: bool = True,
) -> dict[str, Any]:
    """Agent 4 Contract: Compact authoritative train/val metrics, benchmark comparison, long/short,
    cost sensitivity, walk-forward folds, compact annual/regime summaries, and material limitations.

    ZERO full reports, ZERO equity curves, ZERO individual trade ledgers, ZERO duplicated metric blocks.
    """
    metrics: dict[str, Any] = {
        "full_net_profit": _round_opt(backtest_facts.get("full_net_profit"), 2),
        "full_profitability": backtest_facts.get("full_profitability"),
        "trade_count": backtest_facts.get("trade_count"),
        "win_rate_pct": _round_opt(backtest_facts.get("win_rate_pct"), 2),
        "profit_factor": _round_opt(backtest_facts.get("profit_factor"), 4),
        "max_drawdown_pct": _round_opt(backtest_facts.get("max_drawdown_pct"), 2),
        "total_costs_usd": _round_opt(backtest_facts.get("total_costs_usd"), 2),
        "risk_halted": bool(backtest_facts.get("risk_halted", False)),
        "in_sample_net_profit": _round_opt(backtest_facts.get("in_sample_net_profit"), 2),
        "in_sample_profitability": backtest_facts.get("in_sample_profitability"),
        "out_of_sample_net_profit": _round_opt(backtest_facts.get("out_of_sample_net_profit"), 2),
        "out_of_sample_profitability": backtest_facts.get("out_of_sample_profitability"),
        "benchmark_oos_net_profit": _round_opt(backtest_facts.get("benchmark_oos_net_profit"), 2),
        "oos_vs_benchmark_delta": _round_opt(backtest_facts.get("oos_vs_benchmark_delta"), 2),
        "oos_relative_to_benchmark": backtest_facts.get("oos_relative_to_benchmark"),
        "cost_fragile": bool(backtest_facts.get("cost_fragile", False)),
        "anti_leakage_passed": bool(backtest_facts.get("anti_leakage_passed", True)),
    }

    long_short: dict[str, Any] | None = None
    annual_compact: list[dict[str, Any]] = []
    regimes_compact: dict[str, Any] | None = None
    span_years: float | None = None

    if isinstance(multi_year_report, dict):
        comb = multi_year_report.get("combined_training_and_validation") or {}
        tr = multi_year_report.get("standalone_training") or {}
        va = multi_year_report.get("standalone_validation") or {}
        bm = multi_year_report.get("validation_benchmark") or {}
        span_years = comb.get("span_years")
        metrics["comb_cagr_pct"] = _round_opt(comb.get("annualized_return_pct"), 2)
        metrics["comb_ann_vol_pct"] = _round_opt(comb.get("annualized_volatility_pct"), 2)
        metrics["train_pf"] = _round_opt(tr.get("profit_factor"), 4)
        metrics["train_trades"] = tr.get("trade_count")
        metrics["val_pf"] = _round_opt(va.get("profit_factor"), 4)
        metrics["val_trades"] = va.get("trade_count")
        metrics["val_dd_pct"] = _round_opt(va.get("max_drawdown_pct"), 2)
        metrics["bench_val_dd_pct"] = _round_opt(bm.get("max_drawdown_pct"), 2)

        raw_ls = comb.get("long_short_breakdown") or {}
        if raw_ls:
            long_short = {
                side: {
                    "n": (raw_ls.get(side) or {}).get("trade_count"),
                    "wr": _round_opt((raw_ls.get(side) or {}).get("win_rate_pct"), 1),
                    "net": _round_opt((raw_ls.get(side) or {}).get("net_profit_usd"), 2),
                    "pf": _round_opt((raw_ls.get(side) or {}).get("profit_factor"), 3),
                }
                for side in ("long", "short")
                if isinstance(raw_ls.get(side), dict)
            }

        for yr_row in multi_year_report.get("calendar_year_breakdown") or []:
            annual_compact.append(
                {
                    "y": yr_row.get("year"),
                    "ret_pct": _round_opt(yr_row.get("calendar_year_return_pct"), 2),
                    "n": yr_row.get("closed_trade_count"),
                    "net": _round_opt(yr_row.get("closed_trade_net_pnl_usd"), 2),
                    "dd": _round_opt(yr_row.get("max_drawdown_pct"), 2),
                }
            )

        rp = multi_year_report.get("causal_regime_performance") or {}
        if rp.get("available"):
            def _slim_reg(bucket: dict[str, Any]) -> dict[str, Any]:
                return {
                    k: {
                        "n": v.get("trade_count"),
                        "net": _round_opt(v.get("net_profit_usd"), 2),
                        "pf": _round_opt(v.get("profit_factor"), 2),
                    }
                    for k, v in bucket.items()
                    if isinstance(v, dict)
                }

            regimes_compact = {
                "causal_descriptive_only": True,
                "vol": _slim_reg(rp.get("by_volatility_regime") or {}),
                "trend": _slim_reg(rp.get("by_trend_regime") or {}),
            }

    wf_compact = (
        {
            "pos": walk_forward.get("positive_oos_folds"),
            "total": walk_forward.get("n_folds"),
            "mean_oos": _round_opt(walk_forward.get("mean_oos_net_profit"), 2),
            "folds": [
                {
                    "f": f.get("fold"),
                    "is": _round_opt(f.get("in_sample_net_profit"), 2),
                    "oos": _round_opt(f.get("out_of_sample_net_profit"), 2),
                    "pf": _round_opt(f.get("out_of_sample_profit_factor"), 3),
                    "dd": _round_opt(f.get("out_of_sample_max_drawdown_pct"), 2),
                }
                for f in (walk_forward.get("folds") or [])
            ],
        }
        if isinstance(walk_forward, dict)
        else None
    )

    costs_compact = [
        {
            "m": r.get("cost_multiplier"),
            "net": _round_opt(r.get("net_profit"), 2),
            "dd": _round_opt(r.get("max_drawdown_pct"), 2),
        }
        for r in (cost_sensitivity or [])
    ]

    spread_compact = (
        {
            "eff_mean_pts": spread_ctx.get("effective_simulated_mean_spread_points"),
            "fallback_pts": spread_ctx.get("configured_fallback_spread_points"),
            "zero_pct": spread_ctx.get("zero_spread_bar_pct"),
            "unreliable": bool(spread_ctx.get("missing_or_unreliable_spread_detected", False)),
        }
        if isinstance(spread_ctx, dict)
        else {}
    )

    limitations = [
        "Standalone train+val != combined (equity/warmup reset at split).",
        OMITTED_FINANCING_CONSTRAINTS_COMPACT,
        "Removing shorts != bidirectional long-leg P&L.",
    ]

    # IMPORTANT: NEVER include evaluation_manifest_fingerprint in agent-facing prompts when holdout is locked!
    # The manifest hashes eligible_subset_fingerprint (which covers the locked holdout slice); omitting it here
    # guarantees strict cryptographic invariance of Agent 4 prompts under protected holdout perturbations!
    _ = manifest_fingerprint
    core: dict[str, Any] = {
        "digest_version": EVIDENCE_DIGEST_VERSION,
        "scope": {
            "symbol": symbol,
            "timeframe": timeframe,
            "protocol": evaluation_mode,
            "holdout_locked": holdout_locked,
            "span_years": span_years,
        },
        "strategy": {"name": strategy_name, "params": strategy_params},
        "authoritative_backtest_facts": metrics,
        "cost_sens": costs_compact,
        "walk_forward": wf_compact,
        "spread": spread_compact,
        "det_findings": list(deterministic_findings)[:6],
        "limitations": limitations,
    }
    if long_short:
        core["long_short"] = long_short
    if annual_compact:
        core["annual"] = annual_compact
    if regimes_compact:
        core["regimes"] = regimes_compact

    core["evidence_id"] = compute_evidence_digest_id("backtest_reviewer", core)
    return core


# ---------------------------------------------------------------------------
# Agent 5 — Research Coordinator Evidence Contract
# ---------------------------------------------------------------------------
def build_research_coordinator_digest(
    *,
    round_number: int,
    symbol: str,
    timeframe: str,
    evaluation_mode: str,
    holdout_evaluated: bool,
    manifest_fingerprint: str | None,
    analyst_payload: dict[str, Any],
    strategy_name: str,
    strategy_params: dict[str, Any],
    parameters_pinned: bool,
    risk_payload: dict[str, Any],
    reviewer_payload: dict[str, Any],
    backtest_facts: dict[str, Any],
    spread_ctx: dict[str, Any],
    holdout_exposure: dict[str, Any],
    multi_year_report: dict[str, Any] | None,
    evidence_guard_per_agent: dict[str, dict[str, Any]],
    disagreements: list[str],
    reviewer_digest_id: str | None = None,
) -> dict[str, Any]:
    """Agent 5 Contract: Verified evidence digest + essential structured verdicts + Evidence Guard status.

    ZERO verbatim transcripts of Agents 1-4 and ZERO redundant copies of annual/regime/cost arrays already
    audited by Agent 4; retains compact numerical highlights required for accurate synthesis & contradiction checks.
    """
    evidence_summary: dict[str, Any] = {
        "reviewer_digest_id": reviewer_digest_id,
        "comb_net": _round_opt(backtest_facts.get("full_net_profit"), 2),
        "train_net": _round_opt(backtest_facts.get("in_sample_net_profit"), 2),
        "val_net": _round_opt(backtest_facts.get("out_of_sample_net_profit"), 2),
        "bench_val_net": _round_opt(backtest_facts.get("benchmark_oos_net_profit"), 2),
        "val_vs_bench_delta": _round_opt(backtest_facts.get("oos_vs_benchmark_delta"), 2),
        "val_rel_bench": backtest_facts.get("oos_relative_to_benchmark"),
        "trades": backtest_facts.get("trade_count"),
        "wr_pct": _round_opt(backtest_facts.get("win_rate_pct"), 2),
        "pf": _round_opt(backtest_facts.get("profit_factor"), 4),
        "max_dd_pct": _round_opt(backtest_facts.get("max_drawdown_pct"), 2),
        "costs_usd": _round_opt(backtest_facts.get("total_costs_usd"), 2),
        "cost_fragile": bool(backtest_facts.get("cost_fragile", False)),
        "wf_pos": backtest_facts.get("walk_forward_positive_folds"),
        "wf_total": backtest_facts.get("walk_forward_total_folds"),
        "risk_halted": bool(backtest_facts.get("risk_halted", False)),
        "anti_leakage": bool(backtest_facts.get("anti_leakage_passed", True)),
        "eff_mean_spread_pts": spread_ctx.get("effective_simulated_mean_spread_points"),
        "unreliable_spread": bool(spread_ctx.get("missing_or_unreliable_spread_detected", False)),
    }

    if isinstance(multi_year_report, dict):
        comb = multi_year_report.get("combined_training_and_validation") or {}
        evidence_summary["span_years"] = comb.get("span_years")
        evidence_summary["comb_cagr_pct"] = _round_opt(comb.get("annualized_return_pct"), 2)
        ls = comb.get("long_short_breakdown") or {}
        if isinstance(ls.get("long"), dict) and isinstance(ls.get("short"), dict):
            evidence_summary["long_net"] = _round_opt(ls["long"].get("net_profit_usd"), 2)
            evidence_summary["short_net"] = _round_opt(ls["short"].get("net_profit_usd"), 2)
        yrs = multi_year_report.get("calendar_year_breakdown") or []
        if yrs:
            worst = min(yrs, key=lambda r: float(r.get("closed_trade_net_pnl_usd") or 0.0))
            best = max(yrs, key=lambda r: float(r.get("closed_trade_net_pnl_usd") or 0.0))
            evidence_summary["worst_year"] = {
                "y": worst.get("year"),
                "net": _round_opt(worst.get("closed_trade_net_pnl_usd"), 2),
                "ret_pct": _round_opt(worst.get("calendar_year_return_pct"), 2),
            }
            evidence_summary["best_year"] = {
                "y": best.get("year"),
                "net": _round_opt(best.get("closed_trade_net_pnl_usd"), 2),
                "ret_pct": _round_opt(best.get("calendar_year_return_pct"), 2),
            }

    total_contradictions = sum(
        int((v or {}).get("contradiction_count", 0)) for v in evidence_guard_per_agent.values()
    )
    ev_guard_compact = {
        "all_passed": total_contradictions == 0,
        "contradictions": total_contradictions,
        "by_role": {
            r: (v or {}).get("status", "not_applicable") for r, v in evidence_guard_per_agent.items()
        },
    }

    agent_findings = {
        "analyst": {
            "hyp_id": analyst_payload.get("hypothesis_id"),
            "regime": analyst_payload.get("regime_hypothesis"),
            "autocorr_dir": analyst_payload.get("autocorrelation_direction"),
            "rec_strategy": analyst_payload.get("recommended_baseline_strategy"),
        },
        "strategy": {
            "name": strategy_name,
            "params": strategy_params,
            "pinned": parameters_pinned,
        },
        "risk": {
            "verdict": risk_payload.get("risk_verdict"),
            "max_lots": risk_payload.get("recommended_max_lots"),
            "flags": [str(f)[:90] for f in (risk_payload.get("flags") or [])[:4]],
        },
        "reviewer": {
            "verdict": reviewer_payload.get("review_verdict"),
            "overfit": reviewer_payload.get("overfitting_risk"),
            "oos_status": reviewer_payload.get("oos_profitability_status"),
            "bench_status": reviewer_payload.get("benchmark_comparison_status"),
            "findings": [str(f)[:110] for f in (reviewer_payload.get("findings") or [])[:4]],
        },
    }

    # Omit manifest_fingerprint from Agent 5 prompt when holdout is locked (same invariance guarantee as Agent 4!).
    _ = manifest_fingerprint
    core: dict[str, Any] = {
        "digest_version": EVIDENCE_DIGEST_VERSION,
        "scope": {
            "round": round_number,
            "symbol": symbol,
            "timeframe": timeframe,
            "protocol": evaluation_mode,
            "holdout_evaluated": holdout_evaluated,
            "holdout_locked": not holdout_evaluated,
        },
        "evidence": evidence_summary,
        "agent_findings": agent_findings,
        "evidence_guard": ev_guard_compact,
        "disagreements": [str(d)[:120] for d in disagreements[:4]],
        "proposal_eligibility": {
            "followup_allowed": True,
            "auto_execute": False,
            "holdout_previously_inspected": bool(holdout_exposure.get("holdout_previously_inspected", False)),
            "overlap_detected": bool(holdout_exposure.get("overlapping_period_detected", False)),
        },
        "limitations": [
            OMITTED_FINANCING_CONSTRAINTS_COMPACT,
            "Train+val != combined; removing shorts != long-leg P&L; failure != mean reversion.",
        ],
    }
    core["evidence_id"] = compute_evidence_digest_id("research_coordinator", core)
    return core
