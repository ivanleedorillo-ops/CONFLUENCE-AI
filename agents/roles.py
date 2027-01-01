"""Five modular research agents supporting Local Deterministic and NVIDIA NIM inference.

Workflow order (Phase B3):
  Validated Historical Data -> Prior Non-Leaking Memory ->
  1. Market Analyst -> 2. Strategy Researcher -> 3. Risk Analyst (Pre-Backtest Critique) ->
  Deterministic Backtesting Engine (Authoritative) ->
  4. Backtest Reviewer (Post-Backtest Audit) -> 5. Research Coordinator (Synthesis & Report) ->
  Persistent Research Memory + Dashboard
"""

from __future__ import annotations

import base64
import inspect
import json
import math
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from agents.budget_ledger import BudgetLimitExceededError, EmergencyStopActiveError
from agents.budget_planner import CycleTokenBudgetPlanner, NOMINAL_TARGET_CYCLE_TOTAL
from agents.evidence_digest import (
    EVIDENCE_DIGEST_VERSION,
    build_backtest_reviewer_digest,
    build_market_analyst_digest,
    build_research_coordinator_digest,
    build_risk_analyst_digest,
    build_strategy_researcher_digest,
)
from agents.evidence_guard import (
    DeterministicEvidenceGuard,
    build_backtest_evidence_facts,
    build_financial_exposure_facts,
    build_market_evidence_facts,
    build_spread_and_cost_context,
)
from agents.failure_taxonomy import FailureRecognitionEngine, classify_provider_failure
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    ExperimentDeadlineExceededError,
    ExternalGrantRevokedAfterDispatchError,
    NvidiaNimProvider,
)
from agents.research_registry import ResearchRegistryStore
from agents.schemas import (
    AgentMessage,
    BacktestReviewerOutputSchema,
    EvaluationMode,
    MarketAnalystOutputSchema,
    ProviderMode,
    ResearchCoordinatorOutputSchema,
    RiskAnalystOutputSchema,
    StrategyResearcherOutputSchema,
)
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.reporting import build_multi_year_report
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.baselines import STRATEGY_REGISTRY, create_strategy
from backtesting.validation import (
    chronological_three_way_split,
    run_cost_sensitivity,
    run_out_of_sample_evaluation,
    run_three_way_evaluation,
    run_walk_forward_validation,
)
from engine.config import InstrumentSpec, get_instrument_spec
from engine.data.market_library import (
    HistoricalExposureEntry,
    HistoricalMarketLibrary,
    HoldoutExposureRecord,
)
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    PROTOCOL_RESEARCH_60_20_20,
    VALID_EVALUATION_PROTOCOLS,
    build_evaluation_manifest_and_slice,
)
from engine.features.regime_features import extract_causal_regime_features
from engine.features.technical import atr as compute_atr
from engine.features.technical import log_returns
from engine.storage import ResearchStorage


class ExperimentCancelledError(RuntimeError):
    """Raised when a collaborative research experiment is cancelled mid-cycle."""


APPROVED_STRATEGY_PARAM_KEYS: dict[str, set[str]] = {
    "buy_and_hold": {"direction_mode"},
    "ma_crossover": {"fast_window", "slow_window", "allow_short", "direction_mode"},
    "rsi_signal": {"window", "oversold", "overbought", "exit_mid", "allow_short", "direction_mode"},
    "breakout": {"entry_window", "exit_window", "allow_short", "direction_mode"},
    "trend_continuation": {"fast_window", "slow_window", "macro_window", "pullback_atr_band", "allow_short", "direction_mode"},
    "breakout_retest": {"range_window", "retest_window_bars", "retest_tolerance_atr", "allow_short", "direction_mode"},
    "mean_reversion_zscore": {"window", "entry_z", "exit_z", "max_atr_ratio", "allow_short", "direction_mode"},
    "volatility_filtered_trend": {
        "fast_window",
        "slow_window",
        "vol_lookback",
        "min_vol_percentile",
        "max_vol_percentile",
        "atr_window",
        "vol_rank_window",
        "min_vol_pct",
        "max_vol_pct",
        "allow_short",
        "direction_mode",
    },
    "bidirectional_structure": {
        "rsi_window",
        "long_rsi_min",
        "short_rsi_max",
        "swing_lookback",
        "exit_lookback",
        "min_bos_atr",
        "allow_short",
        "direction_mode",
    },
    "mtf_confluence": {"htf_bar_ratio", "htf_fast_bars", "htf_slow_bars", "ltf_fast_window", "ltf_slow_window", "allow_short", "direction_mode"},
}


def decode_pinned_params_b64(encoded: str) -> dict[str, Any]:
    """Strictly decode a Base64-encoded JSON object of pinned strategy parameters."""
    cleaned = str(encoded or "").strip()
    if not cleaned:
        raise ValueError("Pinned parameter payload (--pin-params-b64) cannot be empty.")
    try:
        raw_bytes = base64.b64decode(cleaned, validate=True)
        decoded = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Invalid --pin-params-b64 payload: {exc}") from exc
    if not isinstance(decoded, dict):
        raise ValueError("Decoded --pin-params-b64 payload must be a JSON object.")
    return decoded


def validate_pinned_strategy_params(strategy_name: str, raw_params: Any) -> dict[str, Any]:
    """Strictly validate pinned strategy parameters against the approved strategy schema (zero silent coercion)."""
    from backtesting.strategies.rc3_primitives import ALL_APPROVED_RESEARCH_STRATEGIES, create_research_strategy

    key = str(strategy_name or "").strip().lower()
    if key not in ALL_APPROVED_RESEARCH_STRATEGIES or key not in APPROVED_STRATEGY_PARAM_KEYS:
        raise ValueError(f"Cannot pin parameters for unapproved strategy [{strategy_name}].")
    if not isinstance(raw_params, dict):
        raise ValueError("Pinned strategy parameters must be a JSON object.")

    allowed_keys = APPROVED_STRATEGY_PARAM_KEYS[key]
    unknown_keys = sorted(set(raw_params.keys()) - allowed_keys)
    if unknown_keys:
        raise ValueError(
            f"Unsupported pinned parameter key(s) for [{key}]: {', '.join(unknown_keys)}. "
            f"Allowed keys: {', '.join(sorted(allowed_keys)) or '(none)'}."
        )

    for param_name, param_val in raw_params.items():
        if param_name == "direction_mode":
            if not isinstance(param_val, str) or param_val.strip().lower() not in (
                "bidirectional",
                "long_only",
                "short_only",
            ):
                raise ValueError(
                    "Pinned parameter [direction_mode] must be one of: bidirectional, long_only, short_only."
                )
            continue
        if not isinstance(param_val, (bool, int, float)):
            raise ValueError(f"Pinned parameter [{param_name}] must be a bool, int, or float.")
        if isinstance(param_val, float) and not math.isfinite(param_val):
            raise ValueError(f"Pinned parameter [{param_name}] must be a finite number.")

    strat = create_research_strategy(key, dict(raw_params))
    return dict(strat.params)


def _sanitize_strategy_params(strategy_name: str, proposed: dict[str, Any]) -> dict[str, Any]:
    """Enforce safe parameter bounds using the approved strategy validator; never execute arbitrary code."""
    if strategy_name not in STRATEGY_REGISTRY:
        strategy_name = "ma_crossover"
    try:
        strat = create_strategy(strategy_name, proposed)
        return dict(strat.params)
    except Exception:  # noqa: BLE001
        return dict(create_strategy(strategy_name, {}).params)


def _call_structured_compat(
    nim: NvidiaNimProvider,
    *,
    requested_provider: str,
    system_prompt: str,
    context_payload: dict[str, Any],
    schema_cls: Any,
    fallback_fn: Callable[[], dict[str, Any]],
    model_override: str | None = None,
    agent_role: str | None = None,
    round_number: int = 1,
) -> Any:
    """Invoke nim.complete_structured, forwarding agent_role/round_number only when accepted by provider/mocks."""
    kwargs: dict[str, Any] = {
        "requested_provider": requested_provider,
        "system_prompt": system_prompt,
        "context_payload": context_payload,
        "schema_cls": schema_cls,
        "fallback_fn": fallback_fn,
        "model_override": model_override,
    }
    try:
        sig = inspect.signature(nim.complete_structured)
        params = sig.parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if accepts_var_kw or "agent_role" in params:
            kwargs["agent_role"] = agent_role
        if accepts_var_kw or "round_number" in params:
            kwargs["round_number"] = round_number
    except (TypeError, ValueError):
        pass
    return nim.complete_structured(**kwargs)


class MarketAnalystAgent:
    """Agent 1: Inspects historical OHLCV statistics and produces falsifiable hypotheses."""

    name = "market-analyst-agent"
    role = "market_analyst"
    SYSTEM_PROMPT = (
        "You are Agent 1 (Market Analyst) in CONFLUENCE AI, strictly a read-only historical/prospective simulation "
        "research platform (live and demo broker trading are permanently prohibited). Analyze ONLY the authoritative "
        "training statistics and cost_context provided. Never equate MT5 tick_volume with exchange volume or infer "
        "causation from correlation. NEVER treat zero recorded MT5 spread as liquidity or zero execution cost; cite "
        "fallback_pts and eff_mean_pts when unreliable=true. Match autocorrelation_direction strictly to "
        "statistics.autocorr_direction (positive=persistence, NEVER mean reversion; negative=mean reversion; "
        "near_zero=weak/noise). Separate measured observations from hypotheses. Choose one approved baseline "
        "(buy_and_hold, ma_crossover, rsi_signal, breakout). Treat heuristic_score as uncalibrated [0,1]. "
        "Concise targets: proposed_mechanism in 2-3 sentences <= 400 chars (strict cap 600); falsification_criteria "
        "<= 350 chars; reason_for_testing <= 250 chars; summary <= 450 chars; avoid redundant prose."
    )

    def analyze(
        self,
        df: pd.DataFrame,
        *,
        symbol: str,
        timeframe: str,
        dataset_ref: str,
        experiment_id: str | None = None,
        provider: NvidiaNimProvider | None = None,
        requested_provider: ProviderMode = "local_deterministic",
        model_override: str | None = None,
        prior_findings: list[dict[str, Any]] | None = None,
        execution_cost_context: dict[str, Any] | None = None,
        causal_regime_summary: dict[str, Any] | None = None,
        round_number: int = 1,
    ) -> AgentMessage:
        rets = log_returns(df["close"]).dropna()
        atr_vals = compute_atr(df, 14).dropna()
        mean_close = float(df["close"].mean())
        mean_atr_pct = float((atr_vals.mean() / mean_close) * 100.0) if len(atr_vals) > 0 and mean_close > 0 else 0.0
        autocorr_1 = float(rets.autocorr(lag=1)) if len(rets) > 10 else 0.0
        if not np.isfinite(autocorr_1):
            autocorr_1 = 0.0
        ann_vol = float(rets.std(ddof=1) * np.sqrt(len(rets))) if len(rets) > 2 else 0.0
        avg_spread = float(df["spread"].mean()) if "spread" in df.columns else 0.0
        median_spread = float(df["spread"].median()) if "spread" in df.columns else 0.0
        max_spread = float(df["spread"].max()) if "spread" in df.columns else 0.0
        avg_tick_vol = float(df["tick_volume"].mean()) if "tick_volume" in df.columns else 0.0
        pct_range = float(((df["close"].max() - df["close"].min()) / max(df["close"].min(), 1e-9)) * 100.0)

        spec_for_spread = get_instrument_spec(symbol)
        spread_ctx = execution_cost_context or build_spread_and_cost_context(df, spec=spec_for_spread)

        evidence = {
            "symbol": symbol.upper(),
            "timeframe": timeframe.upper(),
            "bar_count": int(len(df)),
            "lag1_return_autocorr": round(autocorr_1, 6),
            "mean_atr_pct_of_price": round(mean_atr_pct, 4),
            "sample_period_volatility": round(ann_vol, 4),
            "price_range_pct": round(pct_range, 2),
            "mean_spread_points": round(avg_spread, 2),
            "median_spread_points": round(median_spread, 2),
            "max_spread_points": round(max_spread, 2),
            "zero_spread_bar_count": spread_ctx["zero_spread_bar_count"],
            "zero_spread_bar_pct": spread_ctx["zero_spread_bar_pct"],
            "configured_fallback_spread_points": spread_ctx["configured_fallback_spread_points"],
            "effective_simulated_mean_spread_points": spread_ctx["effective_simulated_mean_spread_points"],
            "mean_tick_volume_proxy": round(avg_tick_vol, 2),
            "tick_volume_caveat": "MT5 tick_volume counts broker price ticks, NOT centralized exchange volume.",
            "prior_memory_count": len(prior_findings or []),
        }
        market_facts = build_market_evidence_facts(evidence, spread_context=spread_ctx)
        dataset_label = Path(dataset_ref).name
        det_evidence_refs = [
            f"dataset:{dataset_label}",
            f"lag1_return_autocorr={evidence['lag1_return_autocorr']}",
            f"mean_atr_pct={evidence['mean_atr_pct_of_price']}",
            f"effective_sim_spread_pts={spread_ctx['effective_simulated_mean_spread_points']}",
            f"bar_count={evidence['bar_count']}",
        ]

        hyp_id = f"HYP-{symbol.upper()}-{timeframe.upper()}-{uuid.uuid4().hex[:6]}"

        def _deterministic() -> dict[str, Any]:
            if autocorr_1 < -0.04:
                regime = "short_horizon_mean_reversion"
                rec = "rsi_signal"
                mechanism = "Negative lag-1 autocorrelation suggests short-horizon overextensions may partially revert toward local mean."
                falsification = "Falsified if out-of-sample net profit <= 0 or underperforms passive buy-and-hold after spread, slippage, and commission."
                reason = "Observed negative lag-1 autocorrelation warrants controlled testing of a causal mean-reversion benchmark."
                summary = (
                    f"{symbol.upper()} {timeframe.upper()} shows negative lag-1 autocorrelation ({autocorr_1:.4f}) "
                    f"across {len(df)} bars (effective sim spread {spread_ctx['effective_simulated_mean_spread_points']:.1f} pts); test causal RSI benchmark."
                )
                score = 0.45
            elif autocorr_1 > 0.04:
                regime = "short_horizon_momentum"
                rec = "breakout"
                mechanism = "Positive lag-1 autocorrelation suggests directional persistence may allow channel breakouts to capture trend legs."
                falsification = "Falsified if out-of-sample net profit <= 0, max drawdown exceeds 20%, or walk-forward folds fail consistency."
                reason = "Observed positive lag-1 autocorrelation warrants testing a causal breakout benchmark."
                summary = (
                    f"{symbol.upper()} {timeframe.upper()} shows positive lag-1 autocorrelation ({autocorr_1:.4f}) "
                    f"across {len(df)} bars (effective sim spread {spread_ctx['effective_simulated_mean_spread_points']:.1f} pts); test causal Donchian breakout."
                )
                score = 0.45
            else:
                regime = "weak_linear_autocorrelation_regime"
                rec = "ma_crossover"
                dir_label = market_facts["autocorr_direction"]
                mechanism = (
                    f"Weak {dir_label} single-lag linear autocorrelation implies short-term noise dominates; "
                    "slower moving average filters test multi-bar trend drift."
                )
                falsification = "Falsified if whipsaw losses and transaction costs yield negative OOS returns or fail to beat buy-and-hold."
                reason = "Weak single-lag linear structure warrants testing a conservative multi-bar trend filter benchmark."
                summary = (
                    f"{symbol.upper()} {timeframe.upper()} shows weak {dir_label} lag-1 autocorrelation ({autocorr_1:.4f}) "
                    f"with mean ATR {mean_atr_pct:.3f}% (effective sim spread {spread_ctx['effective_simulated_mean_spread_points']:.1f} pts); evaluate SMA crossover."
                )
                score = 0.35

            return {
                "hypothesis_id": hyp_id,
                "regime_hypothesis": regime,
                "autocorrelation_direction": market_facts["autocorr_direction"],
                "proposed_mechanism": mechanism,
                "falsification_criteria": falsification,
                "recommended_baseline_strategy": rec,
                "supporting_observations": [
                    f"lag1_return_autocorr={evidence['lag1_return_autocorr']} ({market_facts['autocorr_direction']})",
                    f"mean_atr_pct_of_price={evidence['mean_atr_pct_of_price']}% across {len(df)} permitted bars",
                    spread_ctx["spread_disclosure"],
                ],
                "explicit_assumptions": [
                    f"Effective simulated spread substitutes {spread_ctx['configured_fallback_spread_points']:.1f} pts fallback on zero-spread bars.",
                    "Next-bar-open execution with configured slippage and round-turn commission.",
                ],
                "reason_for_testing": reason,
                "evidence_references": det_evidence_refs,
                "limitations": [
                    (
                        "Multi-year historical window remains sample-dependent and does not guarantee future market regimes."
                        if len(df) >= 3000
                        else "Short historical window covers limited macro regimes."
                    ),
                    "MT5 tick_volume is a broker tick-count proxy, not centralized market volume.",
                    "Correlation/autocorrelation does not establish causal predictability.",
                ],
                "summary": summary,
                "heuristic_score": score,
            }

        nim = provider or NvidiaNimProvider()
        analyst_ctx = build_market_analyst_digest(
            dataset_ref=dataset_ref,
            evidence=evidence,
            market_facts=market_facts,
            spread_ctx=spread_ctx,
            prior_findings=prior_findings,
            causal_regime_summary=causal_regime_summary,
            round_number=round_number,
        )
        outcome = _call_structured_compat(
            nim,
            requested_provider=requested_provider,
            system_prompt=self.SYSTEM_PROMPT,
            context_payload=analyst_ctx,
            schema_cls=MarketAnalystOutputSchema,
            fallback_fn=_deterministic,
            model_override=model_override,
            agent_role=self.role,
            round_number=round_number,
        )

        payload = dict(outcome.payload)
        authorized_refs: set[str] = {
            str(analyst_ctx["evidence_id"]),
            EVIDENCE_DIGEST_VERSION,
            f"dataset:{symbol.upper()}_{timeframe.upper()}",
            *det_evidence_refs,
            *(
                f"memory:{pf.get('entry_id')}"
                for pf in (prior_findings or [])
                if isinstance(pf, dict) and pf.get("entry_id")
            ),
            *(
                str(pf.get("entry_id"))
                for pf in (prior_findings or [])
                if isinstance(pf, dict) and pf.get("entry_id")
            ),
        }
        ev_report = DeterministicEvidenceGuard.validate_market_analyst(
            payload,
            market_facts,
            authorized_evidence_refs=authorized_refs,
            require_evidence_references=True,
        )
        payload["symbol"] = symbol.upper()
        payload["timeframe"] = timeframe.upper()
        payload["dataset_reference"] = dataset_ref
        payload["research_status"] = "proposed"

        return AgentMessage(
            agent=self.name,
            role="market_analyst",
            task=f"Analyze historical structure of {symbol.upper()} {timeframe.upper()}",
            epistemic_label="ai_hypothesis",
            input_references=[dataset_ref],
            hypothesis_or_result=str(payload.get("summary", "No usable output returned by Market Analyst.")),
            structured_payload=payload,
            evidence={
                **evidence,
                "authoritative_market_facts": market_facts,
                "execution_cost_context": spread_ctx,
                "evidence_digest_version": EVIDENCE_DIGEST_VERSION,
                "evidence_digest_id": analyst_ctx["evidence_id"],
            },
            confidence=float(payload.get("heuristic_score", 0.0)),
            score_is_calibrated=False,
            score_basis="heuristic_uncalibrated",
            uncertainty_notes=list(payload.get("limitations") or ["Future market regimes are uncertain."]),
            experiment_id=experiment_id,
            round_number=round_number,
            requested_provider=outcome.requested_provider,  # type: ignore[arg-type]
            provider_mode=outcome.provider_mode,  # type: ignore[arg-type]
            requested_model=outcome.requested_model,
            model_used=outcome.model_used,
            execution_outcome=outcome.execution_outcome,
            request_id=outcome.request_id,
            external_request_state=outcome.external_request_state,
            finish_reason=outcome.finish_reason,
            schema_validation_passed=outcome.schema_validation_passed,
            evidence_validation=ev_report.to_dict(),
            used_fallback=outcome.used_fallback,
            fallback_category=outcome.fallback_category,
            fallback_reason=outcome.fallback_reason,
            latency_ms=outcome.latency_ms,
            reserved_tokens=outcome.reserved_tokens,
            effective_max_tokens=outcome.effective_max_tokens,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            tokens_used=outcome.tokens_used,
            http_status=getattr(outcome, "http_status", None),
            failure_category=getattr(outcome, "failure_category", None),
            usage_accounting_basis=getattr(outcome, "usage_accounting_basis", None),
            evidence_digest_version=EVIDENCE_DIGEST_VERSION,
            evidence_digest_id=analyst_ctx["evidence_id"],
        )


class StrategyResearcherAgent:
    """Agent 2: Converts hypotheses into explicit, validated baseline strategy specifications (zero arbitrary code)."""

    name = "strategy-researcher-agent"
    role = "strategy_researcher"
    SYSTEM_PROMPT = (
        "You are Agent 2 (Strategy Researcher) in CONFLUENCE AI, strictly a read-only simulation research platform "
        "(no live/demo broker execution). Specify ONE approved baseline template (buy_and_hold, ma_crossover, "
        "rsi_signal, breakout) with valid parameters; NEVER output executable code or live-trading instructions. "
        "NEVER treat zero recorded spread as liquidity or zero cost; respect cost_constraints.eff_mean_spread_pts "
        "and fallback_spread_pts. If params_locked=true, echo pinned_params verbatim. Write rationale in 2-4 concise "
        "sentences targeting <= 700 chars (strict cap 1200) and cite compact evidence_references; keep entry_rule, "
        "exit_rule, and invalidation_criteria <= 280 chars each."
    )

    def specify(
        self,
        analyst_msg: AgentMessage,
        *,
        experiment_id: str | None = None,
        strategy_override: str | None = None,
        pinned_params: dict[str, Any] | None = None,
        execution_cost_context: dict[str, Any] | None = None,
        provider: NvidiaNimProvider | None = None,
        requested_provider: ProviderMode = "local_deterministic",
        model_override: str | None = None,
        round_number: int = 1,
    ) -> AgentMessage:
        rec = strategy_override or str(analyst_msg.structured_payload.get("recommended_baseline_strategy", "ma_crossover"))
        if rec not in STRATEGY_REGISTRY:
            rec = "ma_crossover"

        validated_pinned_params: dict[str, Any] | None = None
        if pinned_params is not None:
            if not strategy_override or strategy_override not in STRATEGY_REGISTRY:
                raise ValueError("Parameter pinning requires an explicit approved strategy_override.")
            validated_pinned_params = validate_pinned_strategy_params(strategy_override, pinned_params)

        defaults: dict[str, dict[str, Any]] = {
            "buy_and_hold": {
                "strategy_name": "buy_and_hold",
                "parameters": {},
                "entry_rule": "Enter long at bar 1 open and hold through sample as passive baseline.",
                "exit_rule": "Liquidate at end of sample or drawdown risk halt.",
                "invalidation_criteria": "Benchmark reference only; fails if risk halt triggers due to excessive leverage.",
                "rationale": "Passive long-only benchmark isolating asset drift from active timing.",
            },
            "ma_crossover": {
                "strategy_name": "ma_crossover",
                "parameters": {"fast_window": 10, "slow_window": 30, "allow_short": True},
                "entry_rule": "Long at next bar open when SMA(10) > SMA(30); short when SMA(10) < SMA(30).",
                "exit_rule": "Reverse at next bar open on opposite crossover or exit on drawdown circuit breaker.",
                "invalidation_criteria": "Invalidated if whipsaw costs exceed trend capture out-of-sample.",
                "rationale": "Causal dual moving average filter testing whether trend persistence overcomes spread and slippage.",
            },
            "rsi_signal": {
                "strategy_name": "rsi_signal",
                "parameters": {"window": 14, "oversold": 30.0, "overbought": 70.0, "exit_mid": 50.0, "allow_short": True},
                "entry_rule": "Long at next bar open when Wilder RSI(14) < 30; short when RSI(14) > 70.",
                "exit_rule": "Flatten position at next bar open when Wilder RSI returns across midpoint 50.",
                "invalidation_criteria": "Invalidated if strong trends cause sustained drawdown against counter-trend entries.",
                "rationale": "Causal Wilder RSI threshold rules testing short-horizon mean reversion.",
            },
            "breakout": {
                "strategy_name": "breakout",
                "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
                "entry_rule": "Long when close exceeds prior 20-bar high; short when close breaks below prior 20-bar low.",
                "exit_rule": "Exit long on break below prior 10-bar low; exit short on break above prior 10-bar high.",
                "invalidation_criteria": "Invalidated if false breakouts in range-bound regimes generate repeated stop-outs.",
                "rationale": "Causal Donchian channel breakout using strictly prior-bar rolling extrema (zero self-leakage).",
            },
        }

        source_hyp_id = str(analyst_msg.structured_payload.get("hypothesis_id") or "hypothesis")

        def _deterministic() -> dict[str, Any]:
            base = dict(defaults[rec])
            if validated_pinned_params is not None:
                base["parameters"] = dict(validated_pinned_params)
            base["evidence_references"] = [
                f"hypothesis:{source_hyp_id}",
                f"template:{rec}",
                "params:pinned" if validated_pinned_params is not None else "params:template_defaults",
            ]
            return base

        nim = provider or NvidiaNimProvider()
        template_defaults = (
            {strategy_override: defaults[strategy_override]["parameters"]}
            if strategy_override and strategy_override in defaults
            else {k: v["parameters"] for k, v in defaults.items()}
        )
        spread_ctx = execution_cost_context or analyst_msg.evidence.get("execution_cost_context")
        spec_context = build_strategy_researcher_digest(
            analyst_payload=analyst_msg.structured_payload,
            analyst_evidence=analyst_msg.evidence,
            strategy_override=strategy_override,
            template_defaults=template_defaults,
            pinned_params=validated_pinned_params,
            spread_ctx=spread_ctx if isinstance(spread_ctx, dict) else None,
            round_number=round_number,
        )

        outcome = _call_structured_compat(
            nim,
            requested_provider=requested_provider,
            system_prompt=self.SYSTEM_PROMPT,
            context_payload=spec_context,
            schema_cls=StrategyResearcherOutputSchema,
            fallback_fn=_deterministic,
            model_override=model_override,
            agent_role=self.role,
            round_number=round_number,
        )

        payload = dict(outcome.payload)
        analyst_mkt_facts = analyst_msg.evidence.get("authoritative_market_facts") if isinstance(analyst_msg.evidence, dict) else None
        ev_report = DeterministicEvidenceGuard.validate_coordinator_or_risk(
            role="strategy_researcher",
            payload=payload,
            spread_context=spread_ctx if isinstance(spread_ctx, dict) else None,
            market_facts=analyst_mkt_facts if isinstance(analyst_mkt_facts, dict) else None,
        )
        if strategy_override and strategy_override in STRATEGY_REGISTRY:
            payload["strategy_name"] = strategy_override
        strat_name_clean = str(payload.get("strategy_name", rec))
        payload["strategy_name"] = strat_name_clean if strat_name_clean in STRATEGY_REGISTRY else rec

        if validated_pinned_params is not None:
            proposed_raw = dict(payload.get("parameters", {})) if isinstance(payload.get("parameters"), dict) else {}
            if proposed_raw != validated_pinned_params:
                payload["llm_proposed_parameters_overridden"] = proposed_raw
            payload["parameters"] = dict(validated_pinned_params)
            payload["parameters_pinned"] = True
        else:
            payload["parameters"] = _sanitize_strategy_params(payload["strategy_name"], payload.get("parameters", {}))
            payload["parameters_pinned"] = False

        return AgentMessage(
            agent=self.name,
            role="strategy_researcher",
            task="Translate hypothesis into validated baseline strategy specification",
            epistemic_label="ai_hypothesis",
            input_references=[f"agent:{analyst_msg.agent}:{analyst_msg.timestamp_utc}"],
            hypothesis_or_result=(
                f"Specified [{payload['strategy_name']}] with bounded causal parameters {payload['parameters']}. "
                f"{payload.get('rationale', '')}"
            ),
            structured_payload=payload,
            evidence={"source_hypothesis_id": source_hyp_id},
            confidence=0.50,
            score_is_calibrated=False,
            score_basis="heuristic_uncalibrated",
            uncertainty_notes=[
                "Strategy parameters are untested out-of-sample prior to deterministic simulation.",
                "Only audited baseline implementations in STRATEGY_REGISTRY can execute; arbitrary AI code is blocked.",
            ],
            experiment_id=experiment_id,
            round_number=round_number,
            requested_provider=outcome.requested_provider,  # type: ignore[arg-type]
            provider_mode=outcome.provider_mode,  # type: ignore[arg-type]
            requested_model=outcome.requested_model,
            model_used=outcome.model_used,
            execution_outcome=outcome.execution_outcome,
            request_id=outcome.request_id,
            external_request_state=outcome.external_request_state,
            finish_reason=outcome.finish_reason,
            schema_validation_passed=outcome.schema_validation_passed,
            evidence_validation=ev_report.to_dict(),
            used_fallback=outcome.used_fallback,
            fallback_category=outcome.fallback_category,
            fallback_reason=outcome.fallback_reason,
            latency_ms=outcome.latency_ms,
            reserved_tokens=outcome.reserved_tokens,
            effective_max_tokens=outcome.effective_max_tokens,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            tokens_used=outcome.tokens_used,
            http_status=getattr(outcome, "http_status", None),
            failure_category=getattr(outcome, "failure_category", None),
            usage_accounting_basis=getattr(outcome, "usage_accounting_basis", None),
            evidence_digest_version=EVIDENCE_DIGEST_VERSION,
            evidence_digest_id=spec_context["evidence_id"],
        )


class RiskAnalystAgent:
    """Agent 3: Evaluates exposure/leverage/assumptions pre-backtest and audits realized drawdown/costs post-backtest."""

    name = "risk-analyst-agent"
    role = "risk_analyst"
    SYSTEM_PROMPT = (
        "You are Agent 3 (Risk Analyst) in CONFLUENCE AI, strictly a read-only historical/prospective market research "
        "and simulation platform (live and demo broker trading are permanently prohibited). NEVER suggest live "
        "deployment or broker order execution; frame every recommendation strictly as a simulation-research parameter "
        "(e.g. evaluating a simulated ATR stop-loss in future backtests). Use ONLY authoritative_financial_facts: "
        "strictly distinguish commission_per_lot_round_turn_usd ($/1.00 lot) from commission_per_position_round_turn_usd "
        "($/trade at position_size_lots), distinguish notional_to_equity_ratio (e.g. 0.39x) from "
        "notional_exposure_pct_of_equity (e.g. 38.8%, NEVER 0.4%), and NEVER conflate notional exposure with broker "
        "margin leverage (margin and overnight swap/financing magnitude & direction are unmodeled). Do NOT falsely claim "
        "modeled slippage/commission are absent. Keep summary concise (<= 450 chars, strict cap 700)."
    )

    def pre_backtest_critique(
        self,
        *,
        spec_msg: AgentMessage,
        instrument: InstrumentSpec,
        median_price: float,
        initial_equity: float,
        proposed_lots: float,
        max_spread_points: float,
        mean_spread_points: float | None = None,
        median_spread_points: float | None = None,
        cost_model: CostModel | None = None,
        risk_config: RiskConfig | None = None,
        execution_cost_context: dict[str, Any] | None = None,
        train_stats: dict[str, Any] | None = None,
        execution_model: str = "next_bar_open",
        experiment_id: str | None = None,
        provider: NvidiaNimProvider | None = None,
        requested_provider: ProviderMode = "local_deterministic",
        model_override: str | None = None,
        round_number: int = 1,
    ) -> AgentMessage:
        effective_cost = cost_model or CostModel(
            spread_mode="bar_spread",
            slippage_points=instrument.default_slippage_points,
            commission_per_lot_round_turn=instrument.commission_per_lot_round_turn,
        )
        effective_risk = risk_config or RiskConfig(initial_equity=initial_equity, fixed_lots=proposed_lots)

        notional_usd = abs(instrument.price_delta_to_usd(median_price, proposed_lots))
        leverage = notional_usd / max(initial_equity, 1.0)
        max_spread_cost_usd = abs(instrument.price_delta_to_usd(max_spread_points * instrument.point, proposed_lots))
        eff_mean_spread = (
            float(mean_spread_points) if mean_spread_points is not None else float(instrument.default_spread_points)
        )
        eff_median_spread = (
            float(median_spread_points) if median_spread_points is not None else float(instrument.default_spread_points)
        )
        # Round-turn slippage occurs on both entry and exit (2x per-side slippage points)
        rt_slippage_usd = abs(
            instrument.price_delta_to_usd(2.0 * effective_cost.slippage_points * instrument.point, proposed_lots)
        )
        rt_commission_usd = round(effective_cost.commission_per_lot_round_turn * proposed_lots, 4)

        flags: list[str] = []
        challenges: list[str] = []
        recommended_max_lots = proposed_lots

        if leverage > 2.0:
            flags.append(
                f"High notional leverage ({leverage:.2f}x: ${notional_usd:,.0f} on ${initial_equity:,.0f}) amplifies drawdown risk on {instrument.symbol}."
            )
            recommended_max_lots = max(instrument.min_lot, round((2.0 * initial_equity) / max(instrument.contract_size * median_price, 1.0), 2))
            challenges.append(
                f"Consider reducing lot size from {proposed_lots:.2f} toward {recommended_max_lots:.2f} or enforcing an ATR stop-loss."
            )
        if max_spread_points > instrument.default_spread_points * 5:
            flags.append(
                f"Observed historical spread spike up to {max_spread_points:.0f} pts (${max_spread_cost_usd:.2f} per {proposed_lots:.2f} lot) during low-liquidity rollovers."
            )
            challenges.append("Rollover spread spikes can widen stop-out slippage relative to median spreads.")

        verdict = "proceed_with_caution" if flags else "acceptable_within_test_limits"

        def _deterministic() -> dict[str, Any]:
            return {
                "risk_verdict": verdict,
                "flags": flags,
                "assumption_challenges": challenges or ["Verify sensitivity across 0.5x to 2.0x transaction costs."],
                "recommended_max_lots": recommended_max_lots,
                "evidence_references": [
                    f"strategy:{spec_msg.structured_payload.get('strategy_name')}",
                    f"leverage:{leverage:.2f}x",
                    f"max_spread_pts:{max_spread_points:.0f}",
                    f"slippage_pts:{effective_cost.slippage_points}",
                    f"commission_usd:{effective_cost.commission_per_lot_round_turn}",
                ],
                "summary": (
                    f"Pre-backtest risk audit for {instrument.symbol} ({proposed_lots:.2f} lots, "
                    f"{leverage:.2f}x notional leverage): verdict={verdict}, {len(flags)} warning(s)."
                ),
            }

        effective_cost_context = execution_cost_context or {
            "execution_model": execution_model,
            "spread_mode": effective_cost.spread_mode,
            "default_spread_fallback_points": instrument.default_spread_points,
            "configured_fallback_spread_points": instrument.default_spread_points,
            "recorded_mean_spread_points": round(eff_mean_spread, 2),
            "recorded_median_spread_points": round(eff_median_spread, 2),
            "recorded_max_spread_points": round(max_spread_points, 2),
            "mean_spread_points": round(eff_mean_spread, 2),
            "median_spread_points": round(eff_median_spread, 2),
            "max_spread_points": round(max_spread_points, 2),
            "max_spread_cost_usd": round(max_spread_cost_usd, 2),
            "slippage_points_per_side": effective_cost.slippage_points,
            "estimated_round_turn_slippage_usd": round(rt_slippage_usd, 2),
            "commission_per_lot_round_turn_usd": effective_cost.commission_per_lot_round_turn,
            "estimated_round_turn_commission_usd": round(rt_commission_usd, 2),
        }
        # Preserve backward-compatible keys alongside explicit V1.4 recorded vs effective simulated spread fields
        if "default_spread_fallback_points" not in effective_cost_context:
            effective_cost_context = {
                **effective_cost_context,
                "default_spread_fallback_points": instrument.default_spread_points,
                "mean_spread_points": effective_cost_context.get("recorded_mean_spread_points", round(eff_mean_spread, 2)),
                "median_spread_points": effective_cost_context.get("recorded_median_spread_points", round(eff_median_spread, 2)),
                "max_spread_points": effective_cost_context.get("recorded_max_spread_points", round(max_spread_points, 2)),
            }
        execution_cost_context = effective_cost_context
        financial_facts = build_financial_exposure_facts(
            instrument=instrument,
            median_price=median_price,
            initial_equity=effective_risk.initial_equity,
            proposed_lots=proposed_lots,
            cost_model=effective_cost,
            hard_stop_loss_configured=effective_risk.stop_loss_atr_mult is not None,
            max_drawdown_halt_pct=effective_risk.max_drawdown_halt_pct,
        )
        risk_controls_context = {
            "initial_equity_usd": effective_risk.initial_equity,
            "sizing_mode": effective_risk.sizing_mode,
            "proposed_lots": proposed_lots,
            "max_position_lots": effective_risk.max_position_lots,
            "notional_usd": financial_facts["position_notional_usd"],
            "notional_to_equity_ratio": financial_facts["notional_to_equity_ratio"],
            "notional_exposure_pct_of_equity": financial_facts["notional_exposure_pct_of_equity"],
            "leverage_ratio": round(leverage, 2),
            "broker_margin_leverage_configured": None,
            "margin_requirement_mode": financial_facts["margin_requirement_mode"],
            "stop_loss_atr_mult": effective_risk.stop_loss_atr_mult,
            "take_profit_atr_mult": effective_risk.take_profit_atr_mult,
            "hard_stop_loss_configured": effective_risk.stop_loss_atr_mult is not None,
            "max_drawdown_halt_pct": effective_risk.max_drawdown_halt_pct,
        }
        nim = provider or NvidiaNimProvider()
        risk_ctx = build_risk_analyst_digest(
            symbol=instrument.symbol,
            contract_size=instrument.contract_size,
            point=instrument.point,
            median_price=round(median_price, instrument.digits),
            spec_payload=spec_msg.structured_payload,
            financial_facts=financial_facts,
            spread_ctx=execution_cost_context,
            risk_controls=risk_controls_context,
            deterministic_flags=flags,
            train_stats=train_stats,
        )
        outcome = _call_structured_compat(
            nim,
            requested_provider=requested_provider,
            system_prompt=self.SYSTEM_PROMPT,
            context_payload=risk_ctx,
            schema_cls=RiskAnalystOutputSchema,
            fallback_fn=_deterministic,
            model_override=model_override,
            agent_role=self.role,
            round_number=round_number,
        )

        payload = dict(outcome.payload)
        ev_report = DeterministicEvidenceGuard.validate_coordinator_or_risk(
            role="risk_analyst",
            payload=payload,
            spread_context=execution_cost_context,
            financial_facts=financial_facts,
        )
        # Hard guardrail: LLM cannot erase deterministic high-leverage or spread-spike warnings!
        merged_flags = list(dict.fromkeys(flags + list(payload.get("flags", []))))
        payload["flags"] = merged_flags
        if flags and payload.get("risk_verdict") == "acceptable_within_test_limits":
            payload["risk_verdict"] = "proceed_with_caution"

        return AgentMessage(
            agent=self.name,
            role="risk_analyst",
            task=f"Pre-backtest exposure and assumption audit for {instrument.symbol}",
            epistemic_label="reviewer_finding",
            input_references=[f"agent:{spec_msg.agent}:{spec_msg.timestamp_utc}"],
            hypothesis_or_result=str(payload.get("summary", "No usable output returned by Risk Analyst.")),
            structured_payload=payload,
            evidence={
                "notional_usd": financial_facts["position_notional_usd"],
                "notional_to_equity_ratio": financial_facts["notional_to_equity_ratio"],
                "notional_exposure_pct_of_equity": financial_facts["notional_exposure_pct_of_equity"],
                "leverage_ratio": round(leverage, 2),
                "max_spread_points": round(max_spread_points, 2),
                "max_spread_cost_usd": round(max_spread_cost_usd, 2),
                "authoritative_financial_facts": financial_facts,
                "execution_costs": execution_cost_context,
                "risk_controls": risk_controls_context,
            },
            confidence=0.80,
            score_is_calibrated=False,
            score_basis="heuristic_uncalibrated",
            uncertainty_notes=["Pre-backtest risk bounds do not prevent gap-risk beyond simulated bar opens."],
            experiment_id=experiment_id,
            round_number=round_number,
            requested_provider=outcome.requested_provider,  # type: ignore[arg-type]
            provider_mode=outcome.provider_mode,  # type: ignore[arg-type]
            requested_model=outcome.requested_model,
            model_used=outcome.model_used,
            execution_outcome=outcome.execution_outcome,
            request_id=outcome.request_id,
            external_request_state=outcome.external_request_state,
            finish_reason=outcome.finish_reason,
            schema_validation_passed=outcome.schema_validation_passed,
            evidence_validation=ev_report.to_dict(),
            used_fallback=outcome.used_fallback,
            fallback_category=outcome.fallback_category,
            fallback_reason=outcome.fallback_reason,
            latency_ms=outcome.latency_ms,
            reserved_tokens=outcome.reserved_tokens,
            effective_max_tokens=outcome.effective_max_tokens,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            tokens_used=outcome.tokens_used,
            http_status=getattr(outcome, "http_status", None),
            failure_category=getattr(outcome, "failure_category", None),
            usage_accounting_basis=getattr(outcome, "usage_accounting_basis", None),
            evidence_digest_version=EVIDENCE_DIGEST_VERSION,
            evidence_digest_id=risk_ctx["evidence_id"],
        )

    def review(
        self,
        *,
        summary: dict[str, Any],
        cost_sensitivity: list[dict[str, Any]],
        experiment_id: str | None = None,
    ) -> AgentMessage:
        """Deterministic post-backtest risk audit (kept backward-compatible with V1.1 tests)."""
        metrics = summary["metrics"]
        flags: list[str] = []

        trade_count = int(metrics.get("trade_count", 0))
        max_dd = float(metrics.get("max_drawdown_pct", 0.0))
        net_profit = float(metrics.get("net_profit", 0.0))
        risk_halted = bool(summary.get("risk_halted", False))

        if trade_count < 20:
            flags.append(f"Low statistical sample size ({trade_count} trades < 20 minimum recommended).")
        if max_dd >= 15.0:
            flags.append(f"Elevated peak-to-trough drawdown ({max_dd:.2f}% >= 15% threshold).")
        if risk_halted:
            flags.append("Risk circuit-breaker halt was triggered during historical simulation.")
        if net_profit <= 0:
            flags.append(f"Strategy was net unprofitable over the sample ({net_profit:.2f} USD).")

        if len(cost_sensitivity) >= 2:
            base_row = next((r for r in cost_sensitivity if r["cost_multiplier"] == 1.0), cost_sensitivity[0])
            stress_row = cost_sensitivity[-1]
            if base_row["net_profit"] > 0 and stress_row["net_profit"] <= 0:
                flags.append(
                    f"Transaction-cost fragile: positive at 1.0x costs ({base_row['net_profit']}) but turns negative at {stress_row['cost_multiplier']}x costs ({stress_row['net_profit']})."
                )

        risk_verdict = "reject_or_revise" if flags else "acceptable_within_test_limits"

        return AgentMessage(
            agent=self.name,
            role="risk_analyst",
            task="Audit drawdown, transaction-cost sensitivity, and risk exposure",
            epistemic_label="reviewer_finding",
            input_references=[f"experiment:{experiment_id}" if experiment_id else "backtest_summary"],
            hypothesis_or_result=f"Risk verdict: {risk_verdict}. Identified {len(flags)} risk finding(s).",
            structured_payload={"risk_verdict": risk_verdict, "flags": flags},
            evidence={
                "trade_count": trade_count,
                "max_drawdown_pct": max_dd,
                "net_profit": net_profit,
                "risk_halted": risk_halted,
                "cost_sensitivity": cost_sensitivity,
            },
            confidence=0.85,
            score_is_calibrated=False,
            score_basis="heuristic_uncalibrated",
            uncertainty_notes=[
                "Simulated spread and slippage assumptions may underestimate extreme news-event liquidity gaps.",
            ],
            experiment_id=experiment_id,
        )


class BacktestReviewerAgent:
    """Agent 4: Audits deterministic simulation metrics for leakage, overfitting, sample size, and benchmark drag."""

    name = "backtest-reviewer-agent"
    role = "backtest_reviewer"
    SYSTEM_PROMPT = (
        "You are Agent 4 (Backtest Reviewer) in CONFLUENCE AI, strictly a read-only simulation research platform "
        "(no live/demo broker execution). Audit ONLY the authoritative deterministic metrics in the compact digest; "
        "NEVER invent or alter numbers. Match oos_profitability_status to "
        "authoritative_backtest_facts.out_of_sample_profitability and benchmark_comparison_status to "
        "authoritative_backtest_facts.oos_relative_to_benchmark. Compare signed P&L accurately (smaller loss is "
        "relative outperformance while still unprofitable; positive P&L below benchmark is underperformance). "
        "Assess negative training P&L, long/short asymmetry (removing shorts does NOT automatically yield long-leg "
        "P&L), annual/regime concentration, cost sensitivity, walk-forward, and unmodeled swap/financing (unknown "
        "magnitude & direction). Cite compact evidence_references; keep summary <= 450 chars (cap 700)."
    )

    def review(
        self,
        *,
        oos_eval: dict[str, Any],
        walk_forward: dict[str, Any] | None,
        experiment_id: str | None = None,
        cost_sensitivity: list[dict[str, Any]] | None = None,
        full_summary: dict[str, Any] | None = None,
        execution_cost_context: dict[str, Any] | None = None,
        multi_year_summary: dict[str, Any] | None = None,
        multi_year_report: dict[str, Any] | None = None,
        symbol: str = "UNKNOWN",
        timeframe: str = "H1",
        evaluation_mode: str = "research_60_20_20",
        strategy_name: str = "baseline",
        strategy_params: dict[str, Any] | None = None,
        manifest_fingerprint: str | None = None,
        holdout_locked: bool = True,
        provider: NvidiaNimProvider | None = None,
        requested_provider: ProviderMode = "local_deterministic",
        model_override: str | None = None,
        round_number: int = 1,
    ) -> AgentMessage:
        findings: list[str] = []
        leakage_ok = bool(oos_eval["anti_leakage_check"]["passed"])
        if not leakage_ok:
            findings.append("CRITICAL: Strategy failed causal anti-lookahead verification.")

        is_profit = float(oos_eval["in_sample"]["metrics"]["net_profit"])
        oos_profit = float(oos_eval["out_of_sample"]["metrics"]["net_profit"])
        bh_oos_profit = float(oos_eval["out_of_sample_benchmark"]["metrics"]["net_profit"])
        backtest_facts = build_backtest_evidence_facts(
            full_summary=full_summary,
            oos_eval=oos_eval,
            walk_forward=walk_forward,
            cost_sensitivity=cost_sensitivity,
        )

        if is_profit > 0 and oos_profit < 0:
            findings.append(
                f"Overfitting warning: positive in-sample ({is_profit:.2f} USD) degraded to negative out-of-sample ({oos_profit:.2f} USD)."
            )
        if oos_profit <= bh_oos_profit:
            findings.append(
                f"Underperformed passive buy-and-hold out-of-sample ({oos_profit:.2f} USD vs benchmark {bh_oos_profit:.2f} USD)."
            )
        if oos_profit <= 0:
            findings.append(f"Negative or flat out-of-sample net profit ({oos_profit:.2f} USD).")

        if full_summary is not None:
            m = full_summary.get("metrics", {})
            if int(m.get("trade_count", 0)) < 20:
                findings.append(f"Low trade sample size ({int(m.get('trade_count', 0))} trades < 20 recommended).")
            if bool(full_summary.get("risk_halted", False)):
                findings.append("Drawdown risk-halt circuit breaker triggered during backtest.")

        if walk_forward is not None:
            pos_folds = int(walk_forward.get("positive_oos_folds", 0))
            n_folds = int(walk_forward.get("n_folds", 0))
            if n_folds > 0 and pos_folds <= n_folds // 2:
                findings.append(
                    f"Weak walk-forward consistency: only {pos_folds}/{n_folds} out-of-sample folds were profitable."
                )

        if not leakage_ok:
            det_verdict = "invalid_methodology"
            overfit_risk = "critical"
        elif findings:
            det_verdict = "insufficient_evidence_to_advance"
            overfit_risk = "high" if (is_profit > 0 and oos_profit < 0) else "moderate"
        else:
            det_verdict = "promising_requires_longer_history"
            overfit_risk = "low"

        def _deterministic() -> dict[str, Any]:
            bench_note = (
                f"Out-of-sample ({oos_profit:.2f} USD) had a smaller loss than buy-and-hold ({bh_oos_profit:.2f} USD) "
                "but remained unprofitable."
                if backtest_facts["oos_relative_to_benchmark"] == "outperforms_benchmark_while_unprofitable"
                else f"Out-of-sample ({oos_profit:.2f} USD) vs benchmark ({bh_oos_profit:.2f} USD): "
                f"{backtest_facts['oos_relative_to_benchmark']}."
            )
            return {
                "review_verdict": det_verdict,
                "findings": findings,
                "oos_profitability_status": backtest_facts["out_of_sample_profitability"],
                "benchmark_comparison_status": backtest_facts["oos_relative_to_benchmark"],
                "overfitting_risk": overfit_risk,
                "unsupported_claims_rejected": (
                    ["Rejected assumption of positive edge due to non-positive OOS evidence."] if oos_profit <= 0 else []
                ),
                "evidence_references": [
                    f"experiment:{experiment_id}" if experiment_id else "oos_evaluation",
                    f"oos_net={oos_profit:.2f}",
                    f"benchmark_oos_net={bh_oos_profit:.2f}",
                    f"anti_leakage={leakage_ok}",
                ],
                "summary": (
                    f"Methodology review verdict: {det_verdict}. {bench_note} "
                    f"Identified {len(findings)} deterministic audit finding(s)."
                ),
            }

        full_m = (full_summary or {}).get("metrics", {})
        nim = provider or NvidiaNimProvider()
        reviewer_ctx = build_backtest_reviewer_digest(
            symbol=symbol,
            timeframe=timeframe,
            evaluation_mode=evaluation_mode,
            strategy_name=strategy_name,
            strategy_params=dict(strategy_params or {}),
            backtest_facts=backtest_facts,
            walk_forward=walk_forward,
            cost_sensitivity=cost_sensitivity,
            spread_ctx=execution_cost_context,
            multi_year_report=multi_year_report,
            deterministic_findings=findings,
            manifest_fingerprint=manifest_fingerprint,
            holdout_locked=holdout_locked,
        )
        if multi_year_report is None and multi_year_summary is not None:
            reviewer_ctx["authorized_multi_year_summary"] = multi_year_summary
        outcome = _call_structured_compat(
            nim,
            requested_provider=requested_provider,
            system_prompt=self.SYSTEM_PROMPT,
            context_payload=reviewer_ctx,
            schema_cls=BacktestReviewerOutputSchema,
            fallback_fn=_deterministic,
            model_override=model_override,
            agent_role=self.role,
            round_number=round_number,
        )

        # Audit raw payload BEFORE applying hard deterministic safety guardrails so contradictions are honestly flagged.
        raw_payload = dict(outcome.payload)
        ev_report = DeterministicEvidenceGuard.validate_backtest_reviewer(raw_payload, backtest_facts)

        payload = dict(raw_payload)
        # Non-negotiable guardrail: LLM can NEVER override failed anti-leakage or clear deterministic red flags!
        payload["anti_leakage_passed"] = leakage_ok
        payload["findings"] = list(dict.fromkeys(findings + list(payload.get("findings", []))))
        if not leakage_ok:
            if payload.get("review_verdict") != "invalid_methodology":
                payload["original_review_verdict_before_guardrail"] = payload.get("review_verdict")
            payload["review_verdict"] = "invalid_methodology"
            payload["overfitting_risk"] = "critical"
        elif oos_profit <= 0 and payload.get("review_verdict") == "promising_requires_longer_history":
            payload["original_review_verdict_before_guardrail"] = payload.get("review_verdict")
            payload["review_verdict"] = "insufficient_evidence_to_advance"

        return AgentMessage(
            agent=self.name,
            role="backtest_reviewer",
            task="Review backtest methodology, anti-leakage, OOS performance, and overfitting risk",
            epistemic_label="reviewer_finding",
            input_references=[f"experiment:{experiment_id}" if experiment_id else "oos_evaluation"],
            hypothesis_or_result=str(payload.get("summary", "No usable output returned by Backtest Reviewer.")),
            structured_payload=payload,
            evidence={
                "in_sample_net_profit": is_profit,
                "out_of_sample_net_profit": oos_profit,
                "benchmark_oos_net_profit": bh_oos_profit,
                "authoritative_backtest_facts": backtest_facts,
                "walk_forward": walk_forward,
            },
            confidence=0.90,
            score_is_calibrated=False,
            score_basis="heuristic_uncalibrated",
            uncertainty_notes=[
                (
                    "Multi-year historical simulation remains regime-dependent and excludes unmodeled overnight "
                    "financing, margin requirements, and live liquidity impact; past results never guarantee future returns."
                    if int(full_m.get("bars_processed") or 0) >= 3000
                    else "A short historical window covers limited macro regimes and cannot validate multi-year durability."
                ),
            ],
            experiment_id=experiment_id,
            round_number=round_number,
            requested_provider=outcome.requested_provider,  # type: ignore[arg-type]
            provider_mode=outcome.provider_mode,  # type: ignore[arg-type]
            requested_model=outcome.requested_model,
            model_used=outcome.model_used,
            execution_outcome=outcome.execution_outcome,
            request_id=outcome.request_id,
            external_request_state=outcome.external_request_state,
            finish_reason=outcome.finish_reason,
            schema_validation_passed=outcome.schema_validation_passed,
            evidence_validation=ev_report.to_dict(),
            used_fallback=outcome.used_fallback,
            fallback_category=outcome.fallback_category,
            fallback_reason=outcome.fallback_reason,
            latency_ms=outcome.latency_ms,
            reserved_tokens=outcome.reserved_tokens,
            effective_max_tokens=outcome.effective_max_tokens,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            tokens_used=outcome.tokens_used,
            http_status=getattr(outcome, "http_status", None),
            failure_category=getattr(outcome, "failure_category", None),
            usage_accounting_basis=getattr(outcome, "usage_accounting_basis", None),
            evidence_digest_version=EVIDENCE_DIGEST_VERSION,
            evidence_digest_id=reviewer_ctx["evidence_id"],
        )


class ResearchCoordinatorAgent:
    """Agent 5: Orchestrates all 5 specialist agents, enforces budgets/rounds, and writes persistent memory."""

    name = "research-coordinator-agent"
    role = "research_coordinator"
    SYSTEM_PROMPT = (
        "You are Agent 5 (Research Coordinator) in CONFLUENCE AI, strictly a read-only historical/prospective "
        "simulation research platform (live and demo broker execution are permanently prohibited; recommend ONLY "
        "simulation experiments). Synthesize the verified compact evidence digest, essential agent verdicts, and "
        "Evidence Guard status. Record disagreements honestly, respect deterministic rejections, NEVER present a "
        "previously inspected holdout as untouched or claim profitability when OOS <= 0, NEVER infer mean reversion "
        "from breakout/trend failure alone, NEVER claim removing shorts equals bidirectional long-leg P&L, and NEVER "
        "treat zero recorded spread as zero cost. Cite compact evidence_references. Keep summary <= 900 chars "
        "(strict cap 1500) and next_bounded_experiment <= 320 chars (cap 500)."
    )

    def __init__(
        self,
        memory: ResearchMemoryStore,
        nim_provider: NvidiaNimProvider | None = None,
    ) -> None:
        self.memory = memory
        self.nim_provider = nim_provider or NvidiaNimProvider()
        self.analyst = MarketAnalystAgent()
        self.researcher = StrategyResearcherAgent()
        self.risk_analyst = RiskAnalystAgent()
        self.reviewer = BacktestReviewerAgent()

    def run_cycle(
        self,
        df: pd.DataFrame,
        *,
        symbol: str,
        timeframe: str,
        dataset_ref: str,
        dataset_id: str | None = None,
        dataset_sha256: str | None = None,
        experiment_id: str | None = None,
        seed: int = 42,
        requested_provider: ProviderMode = "local_deterministic",
        model_override: str | None = None,
        strategy_override: str | None = None,
        pinned_params: dict[str, Any] | None = None,
        initial_equity: float = 10000.0,
        fixed_lots: float = 0.10,
        cost_model_config: dict[str, Any] | None = None,
        risk_config: dict[str, Any] | None = None,
        max_rounds: int = 1,
        evaluation_mode: EvaluationMode = "regression_70_30",
        end_utc: str | None = None,
        expected_manifest_fingerprint: str | None = None,
        unlock_final_holdout: bool = False,
        experiment_deadline_seconds: float | None = None,
        cancel_check: Callable[[], bool] | None = None,
        stage_callback: Callable[[str, str | None, list[str]], None] | None = None,
        partial_collector: list[AgentMessage] | None = None,
        storage: ResearchStorage | None = None,
        save_artifacts: bool = False,
        reconsideration_reason: str | None = None,
    ) -> dict[str, Any]:
        """Execute bounded multi-agent research cycle (1..3 rounds) with authoritative deterministic backtest."""
        bounded_rounds = max(1, min(int(max_rounds), 3))
        if evaluation_mode not in VALID_EVALUATION_PROTOCOLS:
            raise ValueError(f"Unsupported evaluation_mode [{evaluation_mode}].")

        validated_pinned_params: dict[str, Any] | None = None
        if pinned_params is not None:
            if not strategy_override or strategy_override not in STRATEGY_REGISTRY:
                raise ValueError("Parameter pinning (--pin-params-b64) requires an explicit approved --strategy-override.")
            validated_pinned_params = validate_pinned_strategy_params(strategy_override, pinned_params)

        effective_cycle_deadline: float | None = None
        if experiment_deadline_seconds is not None and float(experiment_deadline_seconds) > 0:
            effective_cycle_deadline = float(experiment_deadline_seconds)
            self.nim_provider.set_experiment_deadline(effective_cycle_deadline)
        elif requested_provider == "nvidia_nim" and self.nim_provider.config.experiment_deadline_seconds is not None:
            effective_cycle_deadline = float(self.nim_provider.config.experiment_deadline_seconds)
            self.nim_provider.set_experiment_deadline(effective_cycle_deadline)

        cycle_deadline_monotonic: float | None = (
            time.monotonic() + effective_cycle_deadline if effective_cycle_deadline is not None else None
        )

        spec = get_instrument_spec(symbol)

        # SECTION 3–4 (V1.5.1): Physically enforce exclusive cutoff & build immutable evaluation manifest FIRST,
        # BEFORE any feature extraction, market statistics, memory query, prompt construction, or simulation!
        eligible_df, train_df_split, val_df_split, holdout_df_split, evaluation_manifest = (
            build_evaluation_manifest_and_slice(
                df,
                symbol=spec.symbol,
                timeframe=timeframe,
                evaluation_mode=evaluation_mode,
                storage=self.memory.storage,
                dataset_id=dataset_id,
                dataset_sha256=dataset_sha256,
                end_utc=end_utc,
                unlock_final_holdout=bool(unlock_final_holdout),
            )
        )
        manifest_fp = str(evaluation_manifest["evaluation_manifest_fingerprint"])
        if expected_manifest_fingerprint is not None and expected_manifest_fingerprint.strip() != manifest_fp:
            raise ValueError(
                f"Evaluation manifest fingerprint mismatch: expected [{expected_manifest_fingerprint[:16]}] "
                f"!= computed [{manifest_fp[:16]}]. Refusing execution."
            )

        # Drop raw full dataframe reference immediately so excluded tail bars can NEVER enter downstream code!
        df = eligible_df
        data_start_utc = str(evaluation_manifest["eligible_start_utc"])
        data_end_utc = str(evaluation_manifest["eligible_end_utc"])
        exclusive_cutoff_iso = evaluation_manifest.get("exclusive_cutoff_utc")

        training_period: dict[str, str] | None = {
            "start_utc": str(evaluation_manifest["training_partition"]["start_utc"]),
            "end_utc": str(evaluation_manifest["training_partition"]["end_utc"]),
            "bar_count": str(evaluation_manifest["training_partition"]["bar_count"]),
        }
        validation_period: dict[str, str] | None = {
            "start_utc": str(evaluation_manifest["validation_partition"]["start_utc"]),
            "end_utc": str(evaluation_manifest["validation_partition"]["end_utc"]),
            "bar_count": str(evaluation_manifest["validation_partition"]["bar_count"]),
        }
        holdout_period: dict[str, str] | None = {
            "start_utc": str(evaluation_manifest["protected_holdout_partition"]["start_utc"]),
            "end_utc": str(evaluation_manifest["protected_holdout_partition"]["end_utc"]),
            "bar_count": str(evaluation_manifest["protected_holdout_partition"]["bar_count"]),
        }

        is_three_way_protocol = evaluation_mode in (PROTOCOL_RESEARCH_60_20_20, PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE)

        # REAL DATA-ACCESS BOUNDARY ENFORCEMENT (V1.4 + V1.5.1 Section 6):
        # In 60/20/20 protocols, Agents 1-3 strictly receive ONLY the 60% training partition of eligible_df!
        if is_three_way_protocol:
            if train_df_split is None or val_df_split is None or holdout_df_split is None:
                raise ValueError(f"{evaluation_mode} requires at least 15 eligible bars.")
            hypothesis_df = train_df_split
            holdout_will_be_evaluated = bool(unlock_final_holdout)
            sim_df = eligible_df if holdout_will_be_evaluated else pd.concat([train_df_split, val_df_split], ignore_index=True)
            active_holdout_start = holdout_period["start_utc"]
            active_holdout_end = holdout_period["end_utc"]
        else:
            hypothesis_df = eligible_df
            holdout_will_be_evaluated = True
            sim_df = eligible_df
            split_70_idx = max(2, min(int(len(eligible_df) * 0.70), len(eligible_df) - 2))
            active_holdout_start = pd.Timestamp(eligible_df["timestamp_utc"].iloc[split_70_idx]).tz_convert("UTC").isoformat()
            active_holdout_end = data_end_utc

        # Strictly causal training-only regime feature summary for Agent 1 (NEVER sees validation, holdout, or excluded tail!)
        training_causal_regime_summary: dict[str, Any] | None = None
        if is_three_way_protocol and len(hypothesis_df) >= 65:
            regime_extracted = extract_causal_regime_features(
                hypothesis_df,
                symbol=spec.symbol,
                timeframe=timeframe,
                training_end_utc=training_period["end_utc"],
            )
            r_sum = regime_extracted["summary"]
            training_causal_regime_summary = {
                "partition": "training_only",
                "bars_processed": r_sum["bars_processed"],
                "period_start_utc": r_sum["period_start_utc"],
                "period_end_utc": r_sum["period_end_utc"],
                "strictly_causal": True,
                "observed_summary": r_sum["observed_summary_training_only"],
                "inferred_regime_counts_heuristic_only": r_sum["inferred_regime_distribution_heuristic_only"],
            }

        median_price = float(hypothesis_df["close"].median())
        mean_spread_pts = float(hypothesis_df["spread"].mean()) if "spread" in hypothesis_df.columns else spec.default_spread_points
        median_spread_pts = float(hypothesis_df["spread"].median()) if "spread" in hypothesis_df.columns else spec.default_spread_points
        max_spread_pts = float(hypothesis_df["spread"].max()) if "spread" in hypothesis_df.columns else spec.default_spread_points

        def _check_cancel() -> None:
            if cancel_check is not None and cancel_check():
                raise ExperimentCancelledError("Research experiment cancelled by user.")

        def _check_deadline(stage_name: str) -> None:
            if cycle_deadline_monotonic is not None and time.monotonic() >= cycle_deadline_monotonic:
                raise ExperimentDeadlineExceededError(
                    f"Overall wall-clock research deadline exceeded at stage [{stage_name}]."
                )

        completed_agent_roles: list[str] = []

        def _emit_stage(stage: str, agent_name: str | None) -> None:
            if stage_callback is not None:
                stage_callback(stage, agent_name, list(completed_agent_roles))

        # Assess whether this dataset OR any overlapping historical period was previously inspected
        if evaluation_mode == PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE:
            # Section 8: For pre-exposure protocol, evaluate holdout contamination strictly against the sealed holdout window!
            holdout_exposure = {
                "symbol": spec.symbol,
                "timeframe": timeframe.upper(),
                "dataset_id": dataset_id,
                "dataset_sha256": dataset_sha256,
                "prior_holdout_evaluations_count": 0,
                "prior_experiment_ids": [],
                "holdout_previously_inspected": bool(
                    evaluation_manifest["protected_holdout_prior_strategy_exposure_detected"]
                ),
                "is_untouched_independent_holdout": not bool(
                    evaluation_manifest["protected_holdout_prior_strategy_exposure_detected"]
                ),
                "exposure_classification": evaluation_manifest["protected_holdout_exposure_classification"],
                "llm_pretraining_independence_claimed": False,
                "warning": None,
            }
        else:
            holdout_exposure = self.memory.assess_dataset_holdout_exposure(
                symbol=spec.symbol,
                timeframe=timeframe,
                dataset_id=dataset_id,
                dataset_sha256=dataset_sha256,
                exclude_experiment_id=experiment_id,
            )
            holdout_exposure["exposure_classification"] = (
                "previously_exposed_within_confluence_ai"
                if holdout_exposure["holdout_previously_inspected"]
                else "no_known_prior_strategy_development_exposure_within_confluence_ai"
            )
            holdout_exposure["llm_pretraining_independence_claimed"] = False

        market_lib = HistoricalMarketLibrary(self.memory.storage)
        period_overlap = market_lib.check_period_holdout_overlap(
            symbol=spec.symbol,
            timeframe=timeframe,
            holdout_start_utc=active_holdout_start,
            holdout_end_utc=active_holdout_end,
            dataset_sha256=dataset_sha256,
            exclude_experiment_id=experiment_id,
        )
        holdout_exposure["overlapping_period_detected"] = bool(
            period_overlap["overlapping_period_detected"]
            or evaluation_manifest["protected_holdout_prior_strategy_exposure_detected"]
        )
        holdout_exposure["overlapping_inspections"] = period_overlap["overlapping_inspections"]
        if period_overlap["overlapping_period_detected"] and not holdout_exposure["holdout_previously_inspected"]:
            holdout_exposure["holdout_previously_inspected"] = True
            holdout_exposure["is_untouched_independent_holdout"] = False
            holdout_exposure["exposure_classification"] = "previously_exposed_within_confluence_ai"
            holdout_exposure["warning"] = (
                f"Overlapping historical period detected across {period_overlap['overlap_count']} prior holdout "
                f"inspection(s) on {spec.symbol}; a new dataset identifier does NOT make this holdout untouched."
            )

        # Retrieve prior strictly in-sample-safe & temporally isolated memory (Section 7):
        # Blocks failed-cycle overlays, corrected-ineligible records, holdout direct/derived, validation-only,
        # legacy quarantined entries, AND any evidence extending into/after the active training barrier or excluded tail!
        temporal_barrier_dt = (
            pd.Timestamp(training_period["end_utc"]).tz_convert("UTC").to_pydatetime()
            if (is_three_way_protocol and training_period is not None)
            else None
        )
        tail_cutoff_dt = (
            pd.Timestamp(exclusive_cutoff_iso).tz_convert("UTC").to_pydatetime()
            if exclusive_cutoff_iso is not None
            else None
        )
        prior_entries, memory_retrieval_audit = self.memory.retrieve_prior_findings_with_audit(
            symbol=spec.symbol,
            timeframe=timeframe,
            exclude_after_evidence_utc=temporal_barrier_dt,
            exclude_tail_from_utc=tail_cutoff_dt,
            exclude_holdout=True,
            quarantine_legacy=True,
            exclude_experiment_id=experiment_id,
            limit=6,
        )
        prior_summaries = [
            {
                "entry_id": e.entry_id,
                "category": e.category,
                "outcome": e.outcome_status,
                "summary": e.summary[:140],
                "provider": e.provider_mode,
            }
            for e in prior_entries
        ]

        all_messages: list[AgentMessage] = []
        last_summary_dict: dict[str, Any] = {}
        last_oos_eval: dict[str, Any] = {}
        last_cost_sens: list[dict[str, Any]] = []
        last_wf: dict[str, Any] | None = None
        last_spread_ctx: dict[str, Any] = {}
        last_market_facts: dict[str, Any] = {}
        last_multi_year_report: dict[str, Any] | None = None
        artifacts: dict[str, str] | None = None

        exp_cfg_snapshot = {
            "symbol": spec.symbol,
            "timeframe": timeframe.upper(),
            "dataset_id": dataset_id,
            "dataset_sha256": dataset_sha256,
            "evaluation_mode": evaluation_mode,
            "exclusive_cutoff_utc": exclusive_cutoff_iso,
            "evaluation_manifest_fingerprint": manifest_fp,
            "eligible_subset_fingerprint": evaluation_manifest["eligible_subset_fingerprint"],
            "unlock_final_holdout": bool(unlock_final_holdout),
            "requested_provider": requested_provider,
            "model_override": model_override,
            "strategy_override": strategy_override,
            "pinned_params": validated_pinned_params,
            "parameters_pinned": validated_pinned_params is not None,
            "initial_equity": initial_equity,
            "fixed_lots": fixed_lots,
            "seed": seed,
            "max_rounds": bounded_rounds,
        }

        cycle_key = experiment_id or f"cycle-{uuid.uuid4().hex[:10]}"

        # V1.5.2 Deterministic Cycle-Wide Adaptive Token Budget Planner (built BEFORE first external request!)
        existing_planner = self.nim_provider.get_cycle_budget_planner()
        if existing_planner is not None:
            cycle_planner = existing_planner
        else:
            daily_avail_tok: int | None = None
            daily_avail_req: int | None = None
            grant_rem_tok: int | None = None
            grant_rem_req: int | None = None
            has_grant = bool(
                getattr(self.nim_provider, "_grant_store", None) is not None
                and getattr(self.nim_provider, "_grant_id", None) is not None
            )
            if getattr(self.nim_provider, "_budget_ledger", None) is not None:
                try:
                    lsnap = self.nim_provider._budget_ledger.snapshot()  # type: ignore[union-attr]
                    if lsnap.get("healthy"):
                        acct = lsnap["accounting"]
                        daily_avail_tok = int(acct["available_tokens"])
                        daily_avail_req = int(acct["available_requests"])
                except Exception:  # noqa: BLE001
                    pass
            if has_grant:
                try:
                    g_obj = self.nim_provider._grant_store.get_grant(self.nim_provider._grant_id)  # type: ignore[union-attr]
                    if g_obj is not None:
                        grant_rem_tok = max(0, g_obj.max_tokens - g_obj.consumed_tokens)
                        grant_rem_req = max(0, g_obj.max_requests - g_obj.consumed_requests)
                except Exception:  # noqa: BLE001
                    pass

            strict_coord = bool(
                has_grant
                or self.nim_provider.budget.token_budget_per_cycle >= (NOMINAL_TARGET_CYCLE_TOTAL * bounded_rounds)
            )
            cycle_planner = CycleTokenBudgetPlanner(
                cycle_token_budget=self.nim_provider.budget.token_budget_per_cycle,
                cycle_request_budget=self.nim_provider.budget.max_requests_per_cycle,
                model_max_completion_tokens=self.nim_provider.config.max_completion_tokens,
                min_completion_tokens=self.nim_provider.config.min_completion_tokens,
                max_rounds=bounded_rounds,
                daily_available_tokens=daily_avail_tok,
                daily_available_requests=daily_avail_req,
                grant_remaining_tokens=grant_rem_tok,
                grant_remaining_requests=grant_rem_req,
                strict_coordinator_protection=strict_coord,
            )
            self.nim_provider.set_cycle_budget_planner(cycle_planner)

        source_archive_period = {
            "start_utc": str(evaluation_manifest["source_archive_start_utc"]),
            "end_utc": str(evaluation_manifest["source_archive_end_utc"]),
            "bar_count": str(evaluation_manifest["source_archive_bar_count"]),
        }
        common_provenance = {
            "cycle_id": cycle_key,
            "cycle_finalization_state": "provisional",
            "research_completeness": "provisional_in_progress",
            "dataset_id": dataset_id,
            "dataset_sha256": dataset_sha256,
            "data_period_start_utc": data_start_utc,
            "data_period_end_utc": data_end_utc,
            "source_archive_period": source_archive_period,
            "training_period": training_period,
            "validation_period": validation_period,
            "holdout_period": holdout_period,
            "evaluation_mode": evaluation_mode,
            "evaluation_manifest_fingerprint": manifest_fp,
            "exclusive_cutoff_utc": exclusive_cutoff_iso,
        }

        def _ev_status_and_count(msg: AgentMessage) -> tuple[Any, int]:
            ev = msg.evidence_validation or {}
            return ev.get("status", "not_applicable"), int(ev.get("contradiction_count", 0))

        def _finalize_incomplete_on_abort(abort_exc: BaseException) -> None:
            if isinstance(abort_exc, ExternalGrantRevokedAfterDispatchError) and getattr(
                abort_exc, "error_category", None
            ) == "budget_exhausted":
                t_status = "budget_exhausted"
            elif isinstance(abort_exc, BudgetLimitExceededError):
                t_status = "budget_exhausted"
            elif isinstance(abort_exc, ExperimentCancelledError):
                t_status = "cancelled"
            elif isinstance(abort_exc, (ExperimentDeadlineExceededError, EmergencyStopActiveError)):
                t_status = "interrupted"
            else:
                t_status = "failed"
            try:
                self.memory.finalize_cycle_memory(
                    experiment_id=experiment_id,
                    cycle_id=cycle_key,
                    terminal_status=t_status,
                    reason=f"Aborted mid-cycle ({type(abort_exc).__name__}): {str(abort_exc)[:260]}",
                )
            except Exception:  # noqa: BLE001
                pass

        cycle_finalized = False
        try:
          for round_num in range(1, bounded_rounds + 1):
            _check_cancel()
            _check_deadline(f"round_{round_num}_start")

            # Shared execution cost & risk configs passed identically to ALL 5 agents AND Deterministic Backtester
            cm_cfg = cost_model_config or {}
            round_cost_model = CostModel(
                spread_mode=str(cm_cfg.get("spread_mode", "bar_spread")),  # type: ignore[arg-type]
                fixed_spread_points=(
                    float(cm_cfg["fixed_spread_points"]) if cm_cfg.get("fixed_spread_points") is not None else None
                ),
                slippage_points=float(cm_cfg.get("slippage_points", spec.default_slippage_points)),
                commission_per_lot_round_turn=float(
                    cm_cfg.get("commission_per_lot_round_turn", spec.commission_per_lot_round_turn)
                ),
                spread_multiplier=float(cm_cfg.get("spread_multiplier", 1.0)),
                slippage_multiplier=float(cm_cfg.get("slippage_multiplier", 1.0)),
            )
            rc_cfg = risk_config or {}
            round_risk_config = RiskConfig(
                initial_equity=float(rc_cfg.get("initial_equity", initial_equity)),
                sizing_mode=str(rc_cfg.get("sizing_mode", "fixed_lots")),  # type: ignore[arg-type]
                fixed_lots=float(rc_cfg.get("fixed_lots", fixed_lots)),
                max_risk_per_trade_pct=float(rc_cfg.get("max_risk_per_trade_pct", 1.0)),
                stop_loss_atr_mult=(
                    float(rc_cfg["stop_loss_atr_mult"]) if rc_cfg.get("stop_loss_atr_mult") is not None else None
                ),
                take_profit_atr_mult=(
                    float(rc_cfg["take_profit_atr_mult"]) if rc_cfg.get("take_profit_atr_mult") is not None else None
                ),
                max_drawdown_halt_pct=(
                    float(rc_cfg["max_drawdown_halt_pct"])
                    if "max_drawdown_halt_pct" in rc_cfg and rc_cfg["max_drawdown_halt_pct"] is not None
                    else (None if "max_drawdown_halt_pct" in rc_cfg else 30.0)
                ),
                max_position_lots=float(rc_cfg.get("max_position_lots", 1.0)),
            )
            round_cost_model.validate()
            round_risk_config.validate()
            round_spread_ctx = build_spread_and_cost_context(
                hypothesis_df,
                spec=spec,
                cost_model=round_cost_model,
                proposed_lots=fixed_lots,
                execution_model="next_bar_open",
            )
            last_spread_ctx = round_spread_ctx

            # Agent 1: Market Analyst (Stage 1: hypothesis_development — receives ONLY hypothesis_df!)
            _check_deadline("before_market_analyst")
            _emit_stage("hypothesis_development", self.analyst.name)
            analyst_msg = self.analyst.analyze(
                hypothesis_df,
                symbol=spec.symbol,
                timeframe=timeframe,
                dataset_ref=dataset_ref,
                experiment_id=experiment_id,
                provider=self.nim_provider,
                requested_provider=requested_provider,
                model_override=model_override,
                prior_findings=prior_summaries,
                execution_cost_context=round_spread_ctx,
                causal_regime_summary=training_causal_regime_summary,
                round_number=round_num,
            )
            all_messages.append(analyst_msg)
            if partial_collector is not None:
                partial_collector.append(analyst_msg)
            if analyst_msg.execution_outcome != "no_usable_output" and analyst_msg.schema_validation_passed:
                completed_agent_roles.append(analyst_msg.role)
            last_market_facts = dict(analyst_msg.evidence.get("authoritative_market_facts") or {})
            hyp_id = str(analyst_msg.structured_payload.get("hypothesis_id", ""))
            a1_ev_status, a1_ev_err = _ev_status_and_count(analyst_msg)
            hyp_entry = self.memory.record(
                category="hypothesis",
                epistemic_label=analyst_msg.epistemic_label,
                agent=analyst_msg.agent,
                symbol=spec.symbol,
                timeframe=timeframe,
                experiment_id=experiment_id,
                job_id=experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None,
                hypothesis_id=hyp_id,
                summary=analyst_msg.hypothesis_or_result,
                confidence=analyst_msg.confidence,
                outcome_status="informational",
                provider_mode=analyst_msg.provider_mode,
                requested_provider=analyst_msg.requested_provider,
                requested_model=analyst_msg.requested_model,
                model_used=analyst_msg.model_used,
                execution_outcome=analyst_msg.execution_outcome,
                request_id=analyst_msg.request_id,
                external_request_state=analyst_msg.external_request_state,
                finish_reason=analyst_msg.finish_reason,
                used_fallback=analyst_msg.used_fallback,
                fallback_category=analyst_msg.fallback_category,
                fallback_reason=analyst_msg.fallback_reason,
                cycle_status="completed_degraded" if (analyst_msg.used_fallback or a1_ev_err > 0) else "completed",
                degraded=analyst_msg.used_fallback or analyst_msg.execution_outcome == "no_usable_output" or a1_ev_err > 0,
                latency_ms=analyst_msg.latency_ms,
                reserved_tokens=analyst_msg.reserved_tokens,
                effective_max_tokens=analyst_msg.effective_max_tokens,
                tokens_used=analyst_msg.tokens_used,
                evaluation_stage="hypothesis_development",
                evidence_origin="agent_hypothesis",
                evidence_classification="in_sample_safe",
                parent_evidence_refs=[],
                evidence_validation_status=a1_ev_status,
                evidence_contradiction_count=a1_ev_err,
                evidence_references=list(analyst_msg.structured_payload.get("evidence_references") or []),
                http_status=analyst_msg.http_status,
                failure_category=analyst_msg.failure_category,
                experiment_config=exp_cfg_snapshot,
                evidence=analyst_msg.evidence,
                **common_provenance,
            )

            _check_cancel()
            _check_deadline("after_market_analyst")

            # Agent 2: Strategy Researcher (Stage 2: in_sample_evaluation — zero holdout access)
            _emit_stage("strategy_specification", self.researcher.name)
            spec_msg = self.researcher.specify(
                analyst_msg,
                experiment_id=experiment_id,
                strategy_override=strategy_override,
                pinned_params=validated_pinned_params,
                execution_cost_context=round_spread_ctx,
                provider=self.nim_provider,
                requested_provider=requested_provider,
                model_override=model_override,
                round_number=round_num,
            )
            all_messages.append(spec_msg)
            if partial_collector is not None:
                partial_collector.append(spec_msg)
            if spec_msg.execution_outcome != "no_usable_output" and spec_msg.schema_validation_passed:
                completed_agent_roles.append(spec_msg.role)
            strat_name = spec_msg.structured_payload["strategy_name"]
            strat_params = spec_msg.structured_payload["parameters"]
            a2_ev_status, a2_ev_err = _ev_status_and_count(spec_msg)
            spec_entry = self.memory.record(
                category="strategy_spec",
                epistemic_label=spec_msg.epistemic_label,
                agent=spec_msg.agent,
                symbol=spec.symbol,
                timeframe=timeframe,
                experiment_id=experiment_id,
                job_id=experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None,
                hypothesis_id=hyp_id,
                summary=spec_msg.hypothesis_or_result,
                confidence=spec_msg.confidence,
                outcome_status="informational",
                provider_mode=spec_msg.provider_mode,
                requested_provider=spec_msg.requested_provider,
                requested_model=spec_msg.requested_model,
                model_used=spec_msg.model_used,
                execution_outcome=spec_msg.execution_outcome,
                request_id=spec_msg.request_id,
                external_request_state=spec_msg.external_request_state,
                finish_reason=spec_msg.finish_reason,
                used_fallback=spec_msg.used_fallback,
                fallback_category=spec_msg.fallback_category,
                fallback_reason=spec_msg.fallback_reason,
                cycle_status="completed_degraded" if (spec_msg.used_fallback or a2_ev_err > 0) else "completed",
                degraded=spec_msg.used_fallback or spec_msg.execution_outcome == "no_usable_output" or a2_ev_err > 0,
                latency_ms=spec_msg.latency_ms,
                reserved_tokens=spec_msg.reserved_tokens,
                effective_max_tokens=spec_msg.effective_max_tokens,
                tokens_used=spec_msg.tokens_used,
                evaluation_stage="in_sample_evaluation",
                evidence_origin="strategy_specification",
                evidence_classification="in_sample_safe",
                parent_evidence_refs=[hyp_entry.entry_id],
                evidence_validation_status=a2_ev_status,
                evidence_contradiction_count=a2_ev_err,
                evidence_references=list(spec_msg.structured_payload.get("evidence_references") or []),
                http_status=spec_msg.http_status,
                failure_category=spec_msg.failure_category,
                experiment_config=exp_cfg_snapshot,
                evidence=spec_msg.structured_payload,
                **common_provenance,
            )

            _check_cancel()
            _check_deadline("after_strategy_researcher")

            # Agent 3: Risk Analyst (Pre-Backtest Critique — full spread & execution-cost disclosure!)
            _emit_stage("pre_backtest_risk_audit", self.risk_analyst.name)
            pre_risk_msg = self.risk_analyst.pre_backtest_critique(
                spec_msg=spec_msg,
                instrument=spec,
                median_price=median_price,
                initial_equity=initial_equity,
                proposed_lots=fixed_lots,
                max_spread_points=max_spread_pts,
                mean_spread_points=mean_spread_pts,
                median_spread_points=median_spread_pts,
                cost_model=round_cost_model,
                risk_config=round_risk_config,
                execution_cost_context=round_spread_ctx,
                train_stats=analyst_msg.evidence,
                execution_model="next_bar_open",
                experiment_id=experiment_id,
                provider=self.nim_provider,
                requested_provider=requested_provider,
                model_override=model_override,
                round_number=round_num,
            )
            all_messages.append(pre_risk_msg)
            if partial_collector is not None:
                partial_collector.append(pre_risk_msg)
            if pre_risk_msg.execution_outcome != "no_usable_output" and pre_risk_msg.schema_validation_passed:
                completed_agent_roles.append(pre_risk_msg.role)
            a3_ev_status, a3_ev_err = _ev_status_and_count(pre_risk_msg)
            risk_entry = self.memory.record(
                category="risk_review",
                epistemic_label="reviewer_finding",
                agent=pre_risk_msg.agent,
                symbol=spec.symbol,
                timeframe=timeframe,
                experiment_id=experiment_id,
                job_id=experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None,
                hypothesis_id=hyp_id,
                summary=pre_risk_msg.hypothesis_or_result,
                confidence=pre_risk_msg.confidence,
                outcome_status="negative" if pre_risk_msg.structured_payload.get("flags") else "positive",
                provider_mode=pre_risk_msg.provider_mode,
                requested_provider=pre_risk_msg.requested_provider,
                requested_model=pre_risk_msg.requested_model,
                model_used=pre_risk_msg.model_used,
                execution_outcome=pre_risk_msg.execution_outcome,
                request_id=pre_risk_msg.request_id,
                external_request_state=pre_risk_msg.external_request_state,
                finish_reason=pre_risk_msg.finish_reason,
                used_fallback=pre_risk_msg.used_fallback,
                fallback_category=pre_risk_msg.fallback_category,
                fallback_reason=pre_risk_msg.fallback_reason,
                cycle_status="completed_degraded" if (pre_risk_msg.used_fallback or a3_ev_err > 0) else "completed",
                degraded=pre_risk_msg.used_fallback or pre_risk_msg.execution_outcome == "no_usable_output" or a3_ev_err > 0,
                latency_ms=pre_risk_msg.latency_ms,
                reserved_tokens=pre_risk_msg.reserved_tokens,
                effective_max_tokens=pre_risk_msg.effective_max_tokens,
                tokens_used=pre_risk_msg.tokens_used,
                evaluation_stage="in_sample_evaluation",
                evidence_origin="pre_backtest_risk",
                evidence_classification="in_sample_safe",
                parent_evidence_refs=[spec_entry.entry_id],
                evidence_validation_status=a3_ev_status,
                evidence_contradiction_count=a3_ev_err,
                evidence_references=list(pre_risk_msg.structured_payload.get("evidence_references") or []),
                http_status=pre_risk_msg.http_status,
                failure_category=pre_risk_msg.failure_category,
                experiment_config=exp_cfg_snapshot,
                evidence=pre_risk_msg.structured_payload,
                **common_provenance,
            )

            _check_cancel()
            _check_deadline("before_deterministic_backtesting")

            # Deterministic Backtesting Engine (Authoritative — NEVER generated by LLM!)
            _emit_stage("deterministic_backtesting", "deterministic-backtester")
            bt_cfg = BacktestConfig(
                symbol=spec.symbol,
                timeframe=timeframe.upper(),
                strategy_name=strat_name,
                strategy_params=strat_params,
                cost_model=round_cost_model,
                risk_config=round_risk_config,
                random_seed=seed + (round_num - 1),
            )
            simulator = DeterministicBacktester(instrument_spec=spec)
            sim_result = simulator.run(
                sim_df,
                bt_cfg,
                deadline_check=lambda: _check_deadline("deterministic_backtesting_loop"),
            )
            _check_cancel()
            _check_deadline("after_primary_backtest")
            last_summary_dict = sim_result.to_summary_dict()
            three_way_results: dict[str, Any] | None = None
            if is_three_way_protocol:
                last_oos_eval = run_three_way_evaluation(
                    eligible_df,
                    bt_cfg,
                    train_ratio=0.60,
                    validation_ratio=0.20,
                    evaluate_holdout=holdout_will_be_evaluated,
                    evaluation_mode_label=evaluation_mode,
                    return_results=True,
                )
                three_way_results = last_oos_eval.pop("_results", None)
            else:
                last_oos_eval = run_out_of_sample_evaluation(eligible_df, bt_cfg, train_ratio=0.70)
            _check_deadline("after_oos_evaluation")
            last_cost_sens = run_cost_sensitivity(sim_df, bt_cfg)
            _check_deadline("after_cost_sensitivity")
            last_wf = run_walk_forward_validation(sim_df, bt_cfg, n_folds=3) if len(sim_df) >= 100 else None
            _check_deadline("after_walk_forward")

            # Section 10: Build deterministic multi-year report strictly within authorized train+val partitions!
            if three_way_results is not None:
                last_multi_year_report = build_multi_year_report(
                    combined_result=sim_result,
                    combined_df=sim_df,
                    train_result=three_way_results["train_res"],
                    train_df=three_way_results["train_df"],
                    validation_result=three_way_results["val_res"],
                    validation_df=three_way_results["val_df"],
                    validation_benchmark_result=three_way_results["val_bench_res"],
                    symbol=spec.symbol,
                    timeframe=timeframe,
                    cost_sensitivity=last_cost_sens,
                    walk_forward=last_wf,
                    evaluation_manifest=evaluation_manifest,
                )
            _check_deadline("after_multi_year_report")

            # Record newly exposed authorized training & validation intervals in V1.5 Exposure Registry
            # (NEVER marks locked protected holdout as exposed!)
            if experiment_id and training_period and validation_period:
                exposed_types = ["training", "validation", "derived_evidence", "prior_research_access"]
                exposed_end = validation_period["end_utc"]
                if holdout_will_be_evaluated and holdout_period:
                    exposed_types.append("holdout")
                    exposed_end = holdout_period["end_utc"]
                market_lib.record_exposure_entry(
                    HistoricalExposureEntry(
                        exposure_id=f"exp-{experiment_id}-{spec.symbol}-{timeframe.upper()}-r{round_num}",
                        symbol=spec.symbol,
                        timeframe=timeframe.upper(),
                        broker_source="mt5",
                        period_start_utc=training_period["start_utc"],
                        period_end_utc=exposed_end,
                        dataset_id=dataset_id,
                        dataset_sha256=dataset_sha256,
                        experiment_id=experiment_id,
                        evidence_origin=f"research_cycle:{evaluation_mode}",
                        exposure_types=sorted(set(exposed_types)),
                        human_or_model_access="authorized_research_cycle",
                        notes=(
                            f"Authorized {evaluation_mode} evaluation (holdout_locked={not holdout_will_be_evaluated}, "
                            f"manifest={manifest_fp[:16]})."
                        ),
                    )
                )

            if save_artifacts and storage is not None:
                run_tag = experiment_id or f"lab_{spec.symbol}_{timeframe}_{uuid.uuid4().hex[:8]}"
                artifacts = simulator.save_artifacts(sim_result, storage, f"{run_tag}_r{round_num}")

            oos_net = float(last_oos_eval["out_of_sample"]["metrics"]["net_profit"])
            outcome_status = "positive" if oos_net > 0 else ("negative" if oos_net < 0 else "inconclusive")
            bt_stage = "protected_holdout" if holdout_will_be_evaluated else "validation_selection"
            bt_class = "holdout_direct" if holdout_will_be_evaluated else "validation_only"
            bt_entry = self.memory.record(
                category="backtest_outcome",
                epistemic_label="backtest_result",
                agent="deterministic-backtester",
                symbol=spec.symbol,
                timeframe=timeframe,
                experiment_id=experiment_id,
                job_id=experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None,
                hypothesis_id=hyp_id,
                summary=(
                    f"[Round {round_num} | {evaluation_mode}] {spec.symbol} {timeframe.upper()} {strat_name}: "
                    f"scope net={sim_result.metrics.net_profit:.2f} USD, eval net={oos_net:.2f} USD, "
                    f"trades={sim_result.metrics.trade_count}, maxDD={sim_result.metrics.max_drawdown_pct:.2f}%."
                ),
                outcome_status=outcome_status,
                provider_mode="local_deterministic",
                requested_provider="local_deterministic",
                requested_model="deterministic-backtester-v1.1",
                model_used="deterministic-backtester-v1.1",
                execution_outcome="local_deterministic",
                execution_classification="deterministic_engine",
                request_id=None,
                external_request_state="not_attempted",
                is_holdout_result=holdout_will_be_evaluated,
                derived_from_holdout=holdout_will_be_evaluated,
                evaluation_stage=bt_stage,  # type: ignore[arg-type]
                evidence_origin="deterministic_backtest",
                evidence_classification=bt_class,  # type: ignore[arg-type]
                parent_evidence_refs=[spec_entry.entry_id, risk_entry.entry_id],
                evidence_validation_status="passed",
                evidence_contradiction_count=0,
                experiment_config=exp_cfg_snapshot,
                evidence={
                    "full_metrics": sim_result.metrics.to_dict(),
                    "oos_net_profit": oos_net,
                    "benchmark_oos_net_profit": last_oos_eval["out_of_sample_benchmark"]["metrics"]["net_profit"],
                    "holdout_evaluated": holdout_will_be_evaluated,
                },
                **common_provenance,
            )

            # Record protected holdout inspection in cross-dataset exposure registry ONLY when holdout actually ran!
            if holdout_will_be_evaluated and experiment_id:
                market_lib.record_holdout_inspection(
                    HoldoutExposureRecord(
                        symbol=spec.symbol,
                        timeframe=timeframe.upper(),
                        dataset_id=dataset_id,
                        dataset_sha256=dataset_sha256,
                        period_start_utc=data_start_utc,
                        period_end_utc=data_end_utc,
                        holdout_start_utc=active_holdout_start,
                        holdout_end_utc=active_holdout_end,
                        experiment_id=experiment_id,
                        evaluation_mode=evaluation_mode,
                    )
                )

            _check_cancel()
            _check_deadline("before_backtest_reviewer")

            # Agent 4: Backtest Reviewer (Post-Backtest Audit — Compact Evidence Protocol)
            _emit_stage("post_backtest_review", self.reviewer.name)
            reviewer_msg = self.reviewer.review(
                oos_eval=last_oos_eval,
                walk_forward=last_wf,
                cost_sensitivity=last_cost_sens,
                full_summary=last_summary_dict,
                execution_cost_context=round_spread_ctx,
                multi_year_report=last_multi_year_report,
                symbol=spec.symbol,
                timeframe=timeframe.upper(),
                evaluation_mode=evaluation_mode,
                strategy_name=strat_name,
                strategy_params=strat_params,
                manifest_fingerprint=manifest_fp,
                holdout_locked=not holdout_will_be_evaluated,
                experiment_id=experiment_id,
                provider=self.nim_provider,
                requested_provider=requested_provider,
                model_override=model_override,
                round_number=round_num,
            )
            all_messages.append(reviewer_msg)
            if partial_collector is not None:
                partial_collector.append(reviewer_msg)
            if reviewer_msg.execution_outcome != "no_usable_output" and reviewer_msg.schema_validation_passed:
                completed_agent_roles.append(reviewer_msg.role)
            a4_ev_status, a4_ev_err = _ev_status_and_count(reviewer_msg)
            rev_entry = self.memory.record(
                category="reviewer_finding",
                epistemic_label="reviewer_finding",
                agent=reviewer_msg.agent,
                symbol=spec.symbol,
                timeframe=timeframe,
                experiment_id=experiment_id,
                job_id=experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None,
                hypothesis_id=hyp_id,
                summary=reviewer_msg.hypothesis_or_result,
                confidence=reviewer_msg.confidence,
                outcome_status="negative" if reviewer_msg.structured_payload.get("findings") else "positive",
                provider_mode=reviewer_msg.provider_mode,
                requested_provider=reviewer_msg.requested_provider,
                requested_model=reviewer_msg.requested_model,
                model_used=reviewer_msg.model_used,
                execution_outcome=reviewer_msg.execution_outcome,
                request_id=reviewer_msg.request_id,
                external_request_state=reviewer_msg.external_request_state,
                finish_reason=reviewer_msg.finish_reason,
                used_fallback=reviewer_msg.used_fallback,
                fallback_category=reviewer_msg.fallback_category,
                fallback_reason=reviewer_msg.fallback_reason,
                cycle_status="completed_degraded" if (reviewer_msg.used_fallback or a4_ev_err > 0) else "completed",
                degraded=reviewer_msg.used_fallback or reviewer_msg.execution_outcome == "no_usable_output" or a4_ev_err > 0,
                latency_ms=reviewer_msg.latency_ms,
                reserved_tokens=reviewer_msg.reserved_tokens,
                effective_max_tokens=reviewer_msg.effective_max_tokens,
                tokens_used=reviewer_msg.tokens_used,
                derived_from_holdout=holdout_will_be_evaluated,
                evaluation_stage=bt_stage,  # type: ignore[arg-type]
                evidence_origin="post_backtest_review",
                evidence_classification="holdout_derived" if holdout_will_be_evaluated else "validation_only",
                parent_evidence_refs=[bt_entry.entry_id],
                evidence_validation_status=a4_ev_status,
                evidence_contradiction_count=a4_ev_err,
                evidence_references=list(reviewer_msg.structured_payload.get("evidence_references") or []),
                http_status=reviewer_msg.http_status,
                failure_category=reviewer_msg.failure_category,
                experiment_config=exp_cfg_snapshot,
                evidence=reviewer_msg.structured_payload,
                **common_provenance,
            )

            _check_cancel()
            _check_deadline("before_research_coordinator")

            # Agent 5: Research Coordinator Synthesis
            _emit_stage("coordinator_synthesis", self.name)
            disagreements: list[str] = []
            if pre_risk_msg.structured_payload.get("flags"):
                disagreements.append(
                    f"Risk Analyst flagged {len(pre_risk_msg.structured_payload['flags'])} exposure/assumption concern(s) prior to simulation."
                )
            if reviewer_msg.structured_payload.get("findings"):
                disagreements.append(
                    f"Backtest Reviewer challenged hypothesis with {len(reviewer_msg.structured_payload['findings'])} methodology/OOS finding(s)."
                )

            round_backtest_facts = build_backtest_evidence_facts(
                full_summary=last_summary_dict,
                oos_eval=last_oos_eval,
                walk_forward=last_wf,
                cost_sensitivity=last_cost_sens,
            )

            def _det_coordinator() -> dict[str, Any]:
                rev_v = reviewer_msg.structured_payload["review_verdict"]
                if rev_v == "invalid_methodology":
                    decision = "reject_invalid_methodology"
                    next_step = "Audit causal signal alignment and re-run leakage checks before any further testing."
                elif rev_v in ("insufficient_evidence_to_advance", "revise_hypothesis"):
                    decision = "archive_hypothesis_negative_evidence"
                    next_step = "Archive negative outcome in research memory; evaluate lower leverage or alternative timeframe on separate unseen historical partition."
                else:
                    decision = "retain_for_extended_history_validation"
                    next_step = "Acquire multi-year historical data (>180 days) before evaluating further."
                return {
                    "decision": decision,
                    "disagreements": disagreements,
                    "next_bounded_experiment": next_step,
                    "evidence_references": [
                        f"hypothesis:{hyp_id}",
                        f"backtest:{bt_entry.entry_id[:8]}",
                        f"reviewer:{rev_entry.entry_id[:8]}",
                    ],
                    "summary": (
                        f"Round {round_num} completed on {spec.symbol} {timeframe.upper()} using {strat_name}. "
                        f"Risk verdict: {pre_risk_msg.structured_payload['risk_verdict']}. "
                        f"Reviewer verdict: {rev_v}. Decision: {decision}."
                    ),
                }

            compact_coord_context = build_research_coordinator_digest(
                round_number=round_num,
                symbol=spec.symbol,
                timeframe=timeframe.upper(),
                evaluation_mode=evaluation_mode,
                holdout_evaluated=holdout_will_be_evaluated,
                manifest_fingerprint=manifest_fp,
                analyst_payload=analyst_msg.structured_payload,
                strategy_name=strat_name,
                strategy_params=strat_params,
                parameters_pinned=validated_pinned_params is not None,
                risk_payload=pre_risk_msg.structured_payload,
                reviewer_payload=reviewer_msg.structured_payload,
                backtest_facts=round_backtest_facts,
                spread_ctx=round_spread_ctx,
                holdout_exposure=holdout_exposure,
                multi_year_report=last_multi_year_report,
                evidence_guard_per_agent={
                    "market_analyst": analyst_msg.evidence_validation or {},
                    "strategy_researcher": spec_msg.evidence_validation or {},
                    "risk_analyst": pre_risk_msg.evidence_validation or {},
                    "backtest_reviewer": reviewer_msg.evidence_validation or {},
                },
                disagreements=disagreements,
                reviewer_digest_id=reviewer_msg.evidence_digest_id,
            )

            coord_outcome = _call_structured_compat(
                self.nim_provider,
                requested_provider=requested_provider,
                system_prompt=self.SYSTEM_PROMPT,
                context_payload=compact_coord_context,
                schema_cls=ResearchCoordinatorOutputSchema,
                fallback_fn=_det_coordinator,
                model_override=model_override,
                agent_role=self.role,
                round_number=round_num,
            )
            raw_coord_payload = dict(coord_outcome.payload)
            coord_ev_report = DeterministicEvidenceGuard.validate_coordinator_or_risk(
                role="research_coordinator",
                payload=raw_coord_payload,
                backtest_facts=round_backtest_facts,
                spread_context=round_spread_ctx,
                market_facts=last_market_facts,
                financial_facts=pre_risk_msg.evidence.get("authoritative_financial_facts"),
            )
            coord_payload = dict(raw_coord_payload)
            # Coordinator cannot override deterministic methodology rejection
            if reviewer_msg.structured_payload.get("review_verdict") == "invalid_methodology":
                if coord_payload.get("decision") != "reject_invalid_methodology":
                    coord_payload["original_decision_before_guardrail"] = coord_payload.get("decision")
                coord_payload["decision"] = "reject_invalid_methodology"

            coordinator_msg = AgentMessage(
                agent=self.name,
                role="research_coordinator",
                task=f"Synthesize Round {round_num} multi-agent evidence for {spec.symbol} {timeframe.upper()}",
                epistemic_label="reviewer_finding",
                input_references=[dataset_ref],
                hypothesis_or_result=str(coord_payload.get("summary", "No usable output returned by Coordinator.")),
                structured_payload=coord_payload,
                evidence={
                    "risk_verdict": pre_risk_msg.structured_payload.get("risk_verdict"),
                    "review_verdict": reviewer_msg.structured_payload.get("review_verdict"),
                    "anti_leakage_passed": last_oos_eval["anti_leakage_check"]["passed"],
                    "disagreements": coord_payload.get("disagreements", []),
                },
                confidence=0.80,
                score_is_calibrated=False,
                score_basis="heuristic_uncalibrated",
                uncertainty_notes=[
                    "Stored evidence improves future hypothesis retrieval; it does not train LLM model weights.",
                    "Historical backtests do not guarantee future returns.",
                ],
                experiment_id=experiment_id,
                round_number=round_num,
                requested_provider=coord_outcome.requested_provider,  # type: ignore[arg-type]
                provider_mode=coord_outcome.provider_mode,  # type: ignore[arg-type]
                requested_model=coord_outcome.requested_model,
                model_used=coord_outcome.model_used,
                execution_outcome=coord_outcome.execution_outcome,
                request_id=coord_outcome.request_id,
                external_request_state=coord_outcome.external_request_state,
                finish_reason=coord_outcome.finish_reason,
                schema_validation_passed=coord_outcome.schema_validation_passed,
                evidence_validation=coord_ev_report.to_dict(),
                used_fallback=coord_outcome.used_fallback,
                fallback_category=coord_outcome.fallback_category,
                fallback_reason=coord_outcome.fallback_reason,
                latency_ms=coord_outcome.latency_ms,
                reserved_tokens=coord_outcome.reserved_tokens,
                effective_max_tokens=coord_outcome.effective_max_tokens,
                prompt_tokens=coord_outcome.prompt_tokens,
                completion_tokens=coord_outcome.completion_tokens,
                tokens_used=coord_outcome.tokens_used,
                http_status=getattr(coord_outcome, "http_status", None),
                failure_category=getattr(coord_outcome, "failure_category", None),
                usage_accounting_basis=getattr(coord_outcome, "usage_accounting_basis", None),
                evidence_digest_version=EVIDENCE_DIGEST_VERSION,
                evidence_digest_id=compact_coord_context["evidence_id"],
            )
            all_messages.append(coordinator_msg)
            if partial_collector is not None:
                partial_collector.append(coordinator_msg)
            if coordinator_msg.execution_outcome != "no_usable_output" and coordinator_msg.schema_validation_passed:
                completed_agent_roles.append(coordinator_msg.role)
            _emit_stage("finalizing_results", None)

            a5_ev_status, a5_ev_err = _ev_status_and_count(coordinator_msg)
            round_msgs = [analyst_msg, spec_msg, pre_risk_msg, reviewer_msg, coordinator_msg]
            round_contradictions = sum(
                int((m.evidence_validation or {}).get("contradiction_count", 0)) for m in round_msgs
            )
            round_degraded = (
                any(
                    m.used_fallback or m.execution_outcome in ("deterministic_fallback", "no_usable_output")
                    for m in round_msgs
                )
                or round_contradictions > 0
            )
            round_failed = any(m.execution_outcome == "no_usable_output" for m in round_msgs)
            round_cycle_status = (
                "failed" if round_failed else ("completed_degraded" if round_degraded else "completed")
            )

            self.memory.record(
                category="research_decision",
                epistemic_label="reviewer_finding",
                agent=coordinator_msg.agent,
                symbol=spec.symbol,
                timeframe=timeframe,
                experiment_id=experiment_id,
                job_id=experiment_id if isinstance(experiment_id, str) and experiment_id.startswith("job-") else None,
                hypothesis_id=hyp_id,
                summary=coordinator_msg.hypothesis_or_result,
                confidence=coordinator_msg.confidence,
                outcome_status=outcome_status,
                provider_mode=coordinator_msg.provider_mode,
                requested_provider=coordinator_msg.requested_provider,
                requested_model=coordinator_msg.requested_model,
                model_used=coordinator_msg.model_used,
                execution_outcome=coordinator_msg.execution_outcome,
                request_id=coordinator_msg.request_id,
                external_request_state=coordinator_msg.external_request_state,
                finish_reason=coordinator_msg.finish_reason,
                used_fallback=coordinator_msg.used_fallback,
                fallback_category=coordinator_msg.fallback_category,
                fallback_reason=coordinator_msg.fallback_reason,
                cycle_status=round_cycle_status,
                degraded=round_degraded,
                latency_ms=coordinator_msg.latency_ms,
                reserved_tokens=coordinator_msg.reserved_tokens,
                effective_max_tokens=coordinator_msg.effective_max_tokens,
                tokens_used=coordinator_msg.tokens_used,
                derived_from_holdout=holdout_will_be_evaluated,
                evaluation_stage="post_experiment_archival" if holdout_will_be_evaluated else "validation_selection",
                evidence_origin="coordinator_decision",
                evidence_classification="holdout_derived" if holdout_will_be_evaluated else "validation_only",
                parent_evidence_refs=[bt_entry.entry_id, rev_entry.entry_id, risk_entry.entry_id],
                evidence_validation_status=a5_ev_status,
                evidence_contradiction_count=a5_ev_err,
                evidence_references=list(coordinator_msg.structured_payload.get("evidence_references") or []),
                http_status=coordinator_msg.http_status,
                failure_category=coordinator_msg.failure_category,
                experiment_config=exp_cfg_snapshot,
                evidence=coordinator_msg.evidence,
                **common_provenance,
            )

            _check_cancel()
            _check_deadline("after_research_coordinator")

            # Stop early if methodology invalid or promising; only iterate if multi-round explicitly requested
            if coord_payload.get("decision") == "reject_invalid_methodology":
                break
        except BaseException as abort_exc:
            if not cycle_finalized:
                _finalize_incomplete_on_abort(abort_exc)
            raise

        _check_cancel()
        _check_deadline("before_result_finalization")

        real_nvidia_count = sum(1 for m in all_messages if m.execution_outcome == "real_nvidia")
        local_det_count = sum(1 for m in all_messages if m.execution_outcome == "local_deterministic")
        fallback_count = sum(1 for m in all_messages if m.execution_outcome == "deterministic_fallback")
        no_usable_count = sum(1 for m in all_messages if m.execution_outcome == "no_usable_output")
        timeout_count = sum(1 for m in all_messages if m.fallback_category == "timeout")
        truncated_count = sum(1 for m in all_messages if m.fallback_category == "output_truncated_max_tokens")
        schema_fail_count = sum(1 for m in all_messages if m.fallback_category == "schema_validation_failed")
        budget_exhausted_count = sum(1 for m in all_messages if m.fallback_category == "budget_exhausted")
        budget_violation = bool(self.nim_provider.budget.budget_violation_detected)
        fallback_roles = [
            m.role for m in all_messages if m.execution_outcome in ("deterministic_fallback", "no_usable_output")
        ]

        # Evidence Guard aggregate (explicitly separated from transport success!)
        ev_checked = [m for m in all_messages if isinstance(m.evidence_validation, dict)]
        ev_passed_count = sum(1 for m in ev_checked if (m.evidence_validation or {}).get("status") == "passed")
        ev_flagged_count = sum(1 for m in ev_checked if (m.evidence_validation or {}).get("status") == "flagged")
        ev_rejected_count = sum(
            1 for m in ev_checked if (m.evidence_validation or {}).get("status") == "contradiction_rejected"
        )
        total_contradictions = sum(int((m.evidence_validation or {}).get("contradiction_count", 0)) for m in ev_checked)
        total_ev_warnings = sum(int((m.evidence_validation or {}).get("warning_count", 0)) for m in ev_checked)
        ev_flagged_roles = [
            m.role for m in ev_checked if int((m.evidence_validation or {}).get("contradiction_count", 0)) > 0
        ]
        ev_overall_status = (
            "contradiction_rejected"
            if total_contradictions > 0
            else ("flagged" if total_ev_warnings > 0 else "passed")
        )
        evidence_validation_summary = {
            "status": ev_overall_status,
            "passed": total_contradictions == 0,
            "agents_checked": len(ev_checked),
            "passed_count": ev_passed_count,
            "flagged_count": ev_flagged_count,
            "contradiction_rejected_count": ev_rejected_count,
            "total_contradictions": total_contradictions,
            "total_warnings": total_ev_warnings,
            "flagged_roles": ev_flagged_roles,
        }

        research_integrity_warnings: list[str] = []
        for m in ev_checked:
            for c in (m.evidence_validation or {}).get("contradictions", []):
                research_integrity_warnings.append(f"[{m.role} / {c.get('rule_id')}] {c.get('message')}")
        if holdout_exposure.get("warning"):
            research_integrity_warnings.append(str(holdout_exposure["warning"]))
        if last_spread_ctx.get("missing_or_unreliable_spread_detected"):
            research_integrity_warnings.append(str(last_spread_ctx["spread_disclosure"]))
        if len(df) < 3000:
            research_integrity_warnings.append(
                f"Short historical sample ({len(df)} bars across {spec.symbol} {timeframe.upper()}): "
                "insufficient regime diversity for multi-year durability claims."
            )
        if budget_violation:
            research_integrity_warnings.append(
                "Hard token budget violation recorded: provider-reported tokens exceeded reserved allowance."
            )

        transport_clean = (fallback_count == 0) and (no_usable_count == 0) and (not budget_violation)
        analytical_integrity_passed = total_contradictions == 0
        degraded = (not transport_clean) or (not analytical_integrity_passed)

        if no_usable_count > 0:
            cycle_status = "failed"
            degraded_reason = (
                f"{no_usable_count}/{len(all_messages)} agent step(s) produced no usable output "
                f"and {fallback_count} fell back to local deterministic."
            )
        elif fallback_count > 0 or budget_violation:
            cycle_status = "completed_degraded"
            detail_counts: dict[str, int] = {}
            for m in all_messages:
                if m.execution_outcome == "deterministic_fallback" or m.used_fallback:
                    f_cls = m.failure_category or classify_provider_failure(
                        http_status=m.http_status,
                        fallback_category=m.fallback_category,
                        finish_reason=m.finish_reason,
                    )
                    detail_counts[f_cls] = detail_counts.get(f_cls, 0) + 1
            detail_parts = [f"{cnt} {cls_name}" for cls_name, cnt in sorted(detail_counts.items())]
            if budget_violation:
                detail_parts.append("provider_budget_violation_detected")
            if total_contradictions > 0:
                detail_parts.append(f"{total_contradictions} evidence_contradiction")
            degraded_reason = (
                f"{fallback_count}/{len(all_messages)} requested {requested_provider} agent call(s) "
                f"degraded to local deterministic fallback ({', '.join(detail_parts)})."
            )
        elif total_contradictions > 0:
            cycle_status = "completed_degraded"
            degraded_reason = (
                f"Transport completed with 0 fallback(s), but Deterministic Evidence Guard rejected "
                f"{total_contradictions} analytical contradiction(s) in: {', '.join(ev_flagged_roles)}."
            )
        else:
            cycle_status = "completed"
            degraded_reason = None

        agent_execution_summary = {
            "total_agents": len(all_messages),
            "real_nvidia_count": real_nvidia_count,
            "local_deterministic_count": local_det_count,
            "deterministic_fallback_count": fallback_count,
            "no_usable_output_count": no_usable_count,
            "timeout_count": timeout_count,
            "truncated_count": truncated_count,
            "schema_failure_count": schema_fail_count,
            "budget_exhausted_count": budget_exhausted_count,
            "budget_violation_detected": budget_violation,
            "hard_budget_maintained": self.nim_provider.budget.hard_budget_maintained(),
            "parameters_pinned": validated_pinned_params is not None,
            "transport_clean": transport_clean,
            "analytical_integrity_passed": analytical_integrity_passed,
            "evidence_validation_status": ev_overall_status,
            "evidence_contradiction_count": total_contradictions,
            "fallback_roles": fallback_roles,
            "evidence_flagged_roles": ev_flagged_roles,
        }

        evaluation_separation = {
            "evaluation_mode": evaluation_mode,
            "exclusive_cutoff_utc": exclusive_cutoff_iso,
            "evaluation_manifest_fingerprint": manifest_fp,
            "eligible_subset_fingerprint": evaluation_manifest["eligible_subset_fingerprint"],
            "excluded_tail_bar_count": evaluation_manifest["excluded_tail_bar_count"],
            "holdout_evaluated": holdout_will_be_evaluated,
            "hypothesis_partition_bars": int(len(hypothesis_df)),
            "simulation_scope_bars": int(len(sim_df)),
            "stages": [
                "hypothesis_development",
                "in_sample_evaluation",
                "validation_selection",
                "protected_holdout",
                "post_experiment_archival",
            ],
            "dataset_id": dataset_id,
            "dataset_sha256": dataset_sha256,
            "data_period_start_utc": data_start_utc,
            "data_period_end_utc": data_end_utc,
            "bar_count": int(len(eligible_df)),
            "training_period": training_period,
            "validation_period": validation_period,
            "holdout_period": holdout_period,
            "active_oos_split_ratio": 0.70 if evaluation_mode == "regression_70_30" else 0.60,
            "holdout_previously_inspected": bool(holdout_exposure["holdout_previously_inspected"]),
            "overlapping_period_detected": bool(holdout_exposure["overlapping_period_detected"]),
            "is_untouched_independent_holdout": bool(holdout_exposure["is_untouched_independent_holdout"]),
        }

        result_payload: dict[str, Any] = {
            "research_only": True,
            "requested_provider": requested_provider,
            "cycle_status": cycle_status,
            "degraded": degraded,
            "degraded_reason": degraded_reason,
            "agent_execution_summary": agent_execution_summary,
            "evidence_validation_summary": evidence_validation_summary,
            "execution_cost_context": last_spread_ctx,
            "memory_retrieval_audit": memory_retrieval_audit,
            "holdout_exposure": holdout_exposure,
            "evaluation_manifest": evaluation_manifest,
            "evaluation_separation": evaluation_separation,
            "multi_year_report": last_multi_year_report,
            "research_integrity_warnings": research_integrity_warnings,
            "rounds_completed": max((m.round_number for m in all_messages), default=1),
            "messages": [m.model_dump() for m in all_messages],
            "backtest_summary": last_summary_dict,
            "out_of_sample_evaluation": last_oos_eval,
            "cost_sensitivity": last_cost_sens,
            "walk_forward": last_wf,
            "artifacts": artifacts,
            "api_usage": self.nim_provider.budget.to_dict(),
        }

        # Enforce cancellation & overall wall-clock deadline BEFORE promoting outcome into ResearchRegistryStore
        # or finalizing provisional research-memory entries (cancelled/interrupted runs NEVER become completed!).
        try:
            _check_cancel()
            _check_deadline("before_registry_finalization")
            mem_fin = self.memory.finalize_cycle_memory(
                experiment_id=experiment_id,
                cycle_id=cycle_key,
                terminal_status=cycle_status,
                reason=degraded_reason or "Authorized multi-agent research cycle finalized.",
            )
            if mem_fin.get("late_promotion_blocked"):
                raise ExperimentCancelledError(
                    f"Cycle [{cycle_key}] was already finalized as incomplete; late promotion to [{cycle_status}] blocked."
                )
            cycle_finalized = True
        except BaseException as fin_exc:
            if not cycle_finalized:
                _finalize_incomplete_on_abort(fin_exc)
            raise

        result_payload["evidence_digest_version"] = EVIDENCE_DIGEST_VERSION
        result_payload["cycle_budget_plan"] = cycle_planner.to_dict()
        result_payload["memory_completeness"] = mem_fin
        result_payload["research_completeness"] = mem_fin.get("research_completeness", "completed_cycle")
        result_payload["structured_failures"] = FailureRecognitionEngine.analyze_cycle_report(
            result_payload, experiment_id=experiment_id
        )

        # Persist structured research registry record & generate bounded non-auto-executed follow-up proposals
        registry_store = ResearchRegistryStore(self.memory.storage)
        reg_exp_id = experiment_id or f"cycle-{uuid.uuid4().hex[:8]}"
        reg_record = registry_store.register_cycle_outcome(
            result_payload,
            experiment_id=reg_exp_id,
            dataset_ref=dataset_ref,
            seed=seed,
            reconsideration_reason=reconsideration_reason,
        )
        _check_cancel()
        _check_deadline("before_followup_proposal_generation")
        proposals = registry_store.generate_follow_up_proposals(
            record=reg_record,
            market_facts=last_market_facts,
        )
        result_payload["failure_categories"] = reg_record.failure_categories
        result_payload["infrastructure_failure"] = reg_record.infrastructure_failure
        result_payload["research_status"] = reg_record.research_status
        result_payload["registry_record_id"] = reg_record.record_id
        result_payload["followup_proposals"] = [
            {
                "proposal_id": p.proposal_id,
                "proposed_strategy_family": p.proposed_strategy_family,
                "proposed_parameters": p.proposed_parameters,
                "evaluation_mode": p.evaluation_mode,
                "reason_for_testing": p.reason_for_testing,
                "status": p.status,
                "auto_execute": p.auto_execute,
            }
            for p in proposals
        ]
        return result_payload
