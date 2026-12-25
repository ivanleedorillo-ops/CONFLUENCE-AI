"""Five modular research agents with deterministic statistical analysis and evidence reviews."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimProvider
from agents.schemas import AgentMessage
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import (
    run_cost_sensitivity,
    run_out_of_sample_evaluation,
    run_walk_forward_validation,
)
from engine.config import get_instrument_spec
from engine.features.technical import atr as compute_atr
from engine.features.technical import log_returns


class MarketAnalystAgent:
    """Analyzes validated historical OHLCV behavior and formulates testable hypotheses."""

    name = "market-analyst-local"
    role = "market_analyst"

    def analyze(
        self,
        df: pd.DataFrame,
        *,
        symbol: str,
        timeframe: str,
        dataset_ref: str,
        experiment_id: str | None = None,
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

        # Formulate transparent statistical hypothesis (explicitly labeled as hypothesis, NOT fact!)
        if autocorr_1 < -0.04:
            regime_hypothesis = "short_horizon_mean_reversion"
            candidate_strategy = "rsi_signal"
            hypothesis_text = (
                f"{symbol} {timeframe} exhibits mild negative lag-1 return autocorrelation ({autocorr_1:.4f}) "
                f"over {len(df)} historical bars; test causal RSI mean-reversion benchmark against passive hold."
            )
            confidence = 0.45
        elif autocorr_1 > 0.04:
            regime_hypothesis = "short_horizon_momentum"
            candidate_strategy = "breakout"
            hypothesis_text = (
                f"{symbol} {timeframe} exhibits mild positive lag-1 return autocorrelation ({autocorr_1:.4f}) "
                f"over {len(df)} historical bars; test causal Donchian breakout benchmark against passive hold."
            )
            confidence = 0.45
        else:
            regime_hypothesis = "weak_linear_autocorrelation_regime"
            candidate_strategy = "ma_crossover"
            hypothesis_text = (
                f"{symbol} {timeframe} displays near-zero lag-1 return autocorrelation ({autocorr_1:.4f}) "
                f"with average ATR {mean_atr_pct:.3f}% of price; evaluate simple SMA crossover benchmark to test "
                f"whether slower trend filters overcome transaction costs."
            )
            confidence = 0.35

        return AgentMessage(
            agent=self.name,
            role="market_analyst",
            task=f"Analyze historical structure of {symbol} {timeframe}",
            epistemic_label="ai_hypothesis",
            input_references=[dataset_ref],
            hypothesis_or_result=hypothesis_text,
            structured_payload={
                "symbol": symbol.upper(),
                "timeframe": timeframe.upper(),
                "regime_hypothesis": regime_hypothesis,
                "recommended_baseline_strategy": candidate_strategy,
            },
            evidence={
                "bar_count": int(len(df)),
                "lag1_return_autocorr": round(autocorr_1, 6),
                "mean_atr_pct_of_price": round(mean_atr_pct, 4),
                "sample_period_volatility": round(ann_vol, 4),
                "mean_spread_points": round(avg_spread, 2),
            },
            confidence=confidence,
            uncertainty_notes=[
                "Historical autocorrelation over a single 90-day sample is noisy and non-stationary.",
                "Hypothesis must be tested strictly out-of-sample with realistic spread, slippage, and commission.",
            ],
            experiment_id=experiment_id,
        )


class StrategyResearcherAgent:
    """Converts a market hypothesis into an explicit, safe, non-executable-code strategy specification."""

    name = "strategy-researcher-local"
    role = "strategy_researcher"

    def specify(
        self,
        analyst_msg: AgentMessage,
        *,
        experiment_id: str | None = None,
    ) -> AgentMessage:
        rec = str(analyst_msg.structured_payload.get("recommended_baseline_strategy", "ma_crossover"))
        specs: dict[str, dict[str, Any]] = {
            "ma_crossover": {
                "strategy_name": "ma_crossover",
                "parameters": {"fast_window": 10, "slow_window": 30, "allow_short": True},
                "entry_rule": "Long at next bar open when SMA(10) > SMA(30); short when SMA(10) < SMA(30).",
                "exit_rule": "Reverse or flatten at next bar open on crossover or drawdown risk halt.",
            },
            "rsi_signal": {
                "strategy_name": "rsi_signal",
                "parameters": {"window": 14, "oversold": 30.0, "overbought": 70.0, "exit_mid": 50.0, "allow_short": True},
                "entry_rule": "Long at next bar open when Wilder RSI(14) < 30; short when RSI(14) > 70.",
                "exit_rule": "Close position at next bar open when RSI crosses midpoint 50.",
            },
            "breakout": {
                "strategy_name": "breakout",
                "parameters": {"entry_window": 20, "exit_window": 10, "allow_short": True},
                "entry_rule": "Long when close breaks prior 20-bar high; short when close breaks prior 20-bar low.",
                "exit_rule": "Exit long on break below prior 10-bar low; exit short on break above prior 10-bar high.",
            },
        }
        chosen = specs.get(rec, specs["ma_crossover"])

        return AgentMessage(
            agent=self.name,
            role="strategy_researcher",
            task="Translate market hypothesis into declarative baseline strategy specification",
            epistemic_label="ai_hypothesis",
            input_references=[f"agent:{analyst_msg.agent}:{analyst_msg.timestamp_utc}"],
            hypothesis_or_result=(
                f"Proposed testable baseline specification [{chosen['strategy_name']}] with explicit "
                f"next-bar-open causal rules and parameters {chosen['parameters']}."
            ),
            structured_payload=chosen,
            evidence={"source_hypothesis": analyst_msg.hypothesis_or_result},
            confidence=0.50,
            uncertainty_notes=[
                "Default baseline parameters have not been validated on out-of-sample data prior to simulation.",
                "No arbitrary AI-generated executable code is permitted; only audited strategy implementations run.",
            ],
            experiment_id=experiment_id,
        )


class RiskAnalystAgent:
    """Audits drawdowns, transaction-cost fragility, sample size, and risk-limit breaches."""

    name = "risk-analyst-local"
    role = "risk_analyst"

    def review(
        self,
        *,
        summary: dict[str, Any],
        cost_sensitivity: list[dict[str, Any]],
        experiment_id: str | None = None,
    ) -> AgentMessage:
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

        # Check cost sensitivity degradation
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
            uncertainty_notes=[
                "Simulated spread and slippage assumptions may underestimate extreme news-event liquidity gaps.",
            ],
            experiment_id=experiment_id,
        )


class BacktestReviewerAgent:
    """Audits methodology for leakage, overfitting (IS vs OOS divergence), and baseline comparison."""

    name = "backtest-reviewer-local"
    role = "backtest_reviewer"

    def review(
        self,
        *,
        oos_eval: dict[str, Any],
        walk_forward: dict[str, Any] | None,
        experiment_id: str | None = None,
    ) -> AgentMessage:
        findings: list[str] = []
        leakage_ok = bool(oos_eval["anti_leakage_check"]["passed"])
        if not leakage_ok:
            findings.append("CRITICAL: Strategy failed causal anti-lookahead verification.")

        is_profit = float(oos_eval["in_sample"]["metrics"]["net_profit"])
        oos_profit = float(oos_eval["out_of_sample"]["metrics"]["net_profit"])
        bh_oos_profit = float(oos_eval["out_of_sample_benchmark"]["metrics"]["net_profit"])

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

        if walk_forward is not None:
            pos_folds = int(walk_forward.get("positive_oos_folds", 0))
            n_folds = int(walk_forward.get("n_folds", 0))
            if n_folds > 0 and pos_folds <= n_folds // 2:
                findings.append(
                    f"Weak walk-forward consistency: only {pos_folds}/{n_folds} out-of-sample folds were profitable."
                )

        if not leakage_ok:
            verdict = "invalid_methodology"
        elif findings:
            verdict = "insufficient_evidence_to_advance"
        else:
            verdict = "promising_requires_longer_history"

        return AgentMessage(
            agent=self.name,
            role="backtest_reviewer",
            task="Review backtest methodology, anti-leakage, OOS performance, and overfitting risk",
            epistemic_label="reviewer_finding",
            input_references=[f"experiment:{experiment_id}" if experiment_id else "oos_evaluation"],
            hypothesis_or_result=f"Methodology review verdict: {verdict}. Found {len(findings)} issue(s).",
            structured_payload={"review_verdict": verdict, "findings": findings, "anti_leakage_passed": leakage_ok},
            evidence={
                "in_sample_net_profit": is_profit,
                "out_of_sample_net_profit": oos_profit,
                "benchmark_oos_net_profit": bh_oos_profit,
                "walk_forward": walk_forward,
            },
            confidence=0.90,
            uncertainty_notes=[
                "A 90-day historical window covers limited macro regimes and cannot validate multi-year durability.",
            ],
            experiment_id=experiment_id,
        )


class ResearchCoordinatorAgent:
    """Coordinates all specialist agents, runs deterministic simulation, and persists evidence to memory."""

    name = "research-coordinator-local"
    role = "research_coordinator"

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
        experiment_id: str | None = None,
        seed: int = 42,
    ) -> dict[str, Any]:
        """Run a full reproducible hypothesis -> simulation -> risk & overfitting review -> memory cycle."""
        spec = get_instrument_spec(symbol)

        # 1. Market Analyst -> hypothesis
        analyst_msg = self.analyst.analyze(
            df,
            symbol=spec.symbol,
            timeframe=timeframe,
            dataset_ref=dataset_ref,
            experiment_id=experiment_id,
        )
        self.memory.record(
            category="hypothesis",
            epistemic_label=analyst_msg.epistemic_label,
            agent=analyst_msg.agent,
            symbol=spec.symbol,
            timeframe=timeframe,
            experiment_id=experiment_id,
            summary=analyst_msg.hypothesis_or_result,
            confidence=analyst_msg.confidence,
            outcome_status="informational",
            evidence=analyst_msg.evidence,
        )

        # 2. Strategy Researcher -> declarative strategy spec
        spec_msg = self.researcher.specify(analyst_msg, experiment_id=experiment_id)
        strat_name = spec_msg.structured_payload["strategy_name"]
        strat_params = spec_msg.structured_payload["parameters"]
        self.memory.record(
            category="strategy_spec",
            epistemic_label=spec_msg.epistemic_label,
            agent=spec_msg.agent,
            symbol=spec.symbol,
            timeframe=timeframe,
            experiment_id=experiment_id,
            summary=spec_msg.hypothesis_or_result,
            confidence=spec_msg.confidence,
            outcome_status="informational",
            evidence=spec_msg.structured_payload,
        )

        # 3. Deterministic Simulation + OOS + Cost Sensitivity + Walk-Forward
        bt_cfg = BacktestConfig(
            symbol=spec.symbol,
            timeframe=timeframe.upper(),
            strategy_name=strat_name,
            strategy_params=strat_params,
            cost_model=CostModel(
                spread_mode="bar_spread",
                slippage_points=spec.default_slippage_points,
                commission_per_lot_round_turn=spec.commission_per_lot_round_turn,
            ),
            risk_config=RiskConfig(initial_equity=10000.0, fixed_lots=0.10),
            random_seed=seed,
        )
        sim_result = DeterministicBacktester(instrument_spec=spec).run(df, bt_cfg)
        summary_dict = sim_result.to_summary_dict()
        oos_eval = run_out_of_sample_evaluation(df, bt_cfg, train_ratio=0.70)
        cost_sens = run_cost_sensitivity(df, bt_cfg)
        wf = run_walk_forward_validation(df, bt_cfg, n_folds=3) if len(df) >= 100 else None

        oos_net = float(oos_eval["out_of_sample"]["metrics"]["net_profit"])
        outcome_status = "positive" if oos_net > 0 else ("negative" if oos_net < 0 else "inconclusive")
        self.memory.record(
            category="backtest_outcome",
            epistemic_label="backtest_result",
            agent="deterministic-backtester",
            symbol=spec.symbol,
            timeframe=timeframe,
            experiment_id=experiment_id,
            summary=(
                f"{spec.symbol} {timeframe} {strat_name}: full net={sim_result.metrics.net_profit:.2f} USD, "
                f"OOS net={oos_net:.2f} USD, trades={sim_result.metrics.trade_count}, maxDD={sim_result.metrics.max_drawdown_pct:.2f}%."
            ),
            outcome_status=outcome_status,
            evidence={
                "full_metrics": sim_result.metrics.to_dict(),
                "oos_net_profit": oos_net,
                "benchmark_oos_net_profit": oos_eval["out_of_sample_benchmark"]["metrics"]["net_profit"],
            },
        )

        # 4. Risk Analyst review
        risk_msg = self.risk_analyst.review(
            summary=summary_dict,
            cost_sensitivity=cost_sens,
            experiment_id=experiment_id,
        )
        self.memory.record(
            category="risk_review",
            epistemic_label="reviewer_finding",
            agent=risk_msg.agent,
            symbol=spec.symbol,
            timeframe=timeframe,
            experiment_id=experiment_id,
            summary=risk_msg.hypothesis_or_result,
            confidence=risk_msg.confidence,
            outcome_status="negative" if risk_msg.structured_payload["flags"] else "positive",
            evidence=risk_msg.structured_payload,
        )

        # 5. Backtest Reviewer methodology & overfitting audit
        reviewer_msg = self.reviewer.review(
            oos_eval=oos_eval,
            walk_forward=wf,
            experiment_id=experiment_id,
        )
        self.memory.record(
            category="reviewer_finding",
            epistemic_label="reviewer_finding",
            agent=reviewer_msg.agent,
            symbol=spec.symbol,
            timeframe=timeframe,
            experiment_id=experiment_id,
            summary=reviewer_msg.hypothesis_or_result,
            confidence=reviewer_msg.confidence,
            outcome_status="negative" if reviewer_msg.structured_payload["findings"] else "positive",
            evidence=reviewer_msg.structured_payload,
        )

        # 6. Coordinator synthesis (uses deterministic fallback unless NVIDIA NIM explicitly authorized)
        def _local_synthesis() -> dict[str, Any]:
            decision = (
                "archive_hypothesis_negative_evidence"
                if (risk_msg.structured_payload["flags"] or reviewer_msg.structured_payload["findings"])
                else "retain_for_extended_history_validation"
            )
            return {
                "decision": decision,
                "summary": (
                    f"Completed research cycle on {spec.symbol} {timeframe} using {strat_name}. "
                    f"Risk verdict: {risk_msg.structured_payload['risk_verdict']}. "
                    f"Methodology verdict: {reviewer_msg.structured_payload['review_verdict']}. "
                    f"Decision: {decision}."
                ),
            }

        synth_payload, provider_mode = self.nim_provider.complete_json_or_fallback(
            system_prompt="You are a quantitative research coordinator summarizing backtest evidence conservatively.",
            user_prompt=f"Summarize evidence for {spec.symbol} {timeframe} {strat_name}.",
            fallback_fn=_local_synthesis,
        )

        coordinator_msg = AgentMessage(
            agent=self.name,
            role="research_coordinator",
            task=f"Synthesize research evidence for {spec.symbol} {timeframe}",
            epistemic_label="reviewer_finding",
            input_references=[dataset_ref],
            hypothesis_or_result=str(synth_payload.get("summary", _local_synthesis()["summary"])),
            structured_payload=synth_payload,
            evidence={
                "risk_verdict": risk_msg.structured_payload["risk_verdict"],
                "review_verdict": reviewer_msg.structured_payload["review_verdict"],
                "anti_leakage_passed": oos_eval["anti_leakage_check"]["passed"],
            },
            confidence=0.80,
            uncertainty_notes=[
                "Stored evidence improves future hypothesis prioritization; it does not train LLM model weights.",
                "Historical backtests do not guarantee future returns.",
            ],
            experiment_id=experiment_id,
            provider_mode=provider_mode,  # type: ignore[arg-type]
        )

        self.memory.record(
            category="research_decision",
            epistemic_label="reviewer_finding",
            agent=coordinator_msg.agent,
            symbol=spec.symbol,
            timeframe=timeframe,
            experiment_id=experiment_id,
            summary=coordinator_msg.hypothesis_or_result,
            confidence=coordinator_msg.confidence,
            outcome_status=outcome_status,
            evidence=coordinator_msg.evidence,
        )

        return {
            "research_only": True,
            "messages": [
                analyst_msg.model_dump(),
                spec_msg.model_dump(),
                risk_msg.model_dump(),
                reviewer_msg.model_dump(),
                coordinator_msg.model_dump(),
            ],
            "backtest_summary": summary_dict,
            "out_of_sample_evaluation": oos_eval,
        }
