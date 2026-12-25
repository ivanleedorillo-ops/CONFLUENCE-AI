"""Phase A4 verification tests for deterministic agents on positive, negative, contradictory, and incomplete evidence."""

from __future__ import annotations

import numpy as np
import pandas as pd

from agents.roles import BacktestReviewerAgent, MarketAnalystAgent, RiskAnalystAgent


def _make_df(n: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    prices = 3900.0 + np.cumsum(rng.normal(0.2, 4.0, size=n))
    return pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2026-10-01", periods=n, freq="1h", tz="UTC"),
            "open": prices,
            "high": prices + 3.0,
            "low": prices - 3.0,
            "close": prices,
            "tick_volume": np.full(n, 200, dtype=np.int64),
            "real_volume": np.zeros(n, dtype=np.int64),
            "spread": np.full(n, 18, dtype=np.int64),
            "symbol": ["XAUUSD"] * n,
            "timeframe": ["H1"] * n,
        }
    )


def test_market_analyst_produces_falsifiable_hypothesis_with_explicit_limitations() -> None:
    df = _make_df(120)
    msg = MarketAnalystAgent().analyze(
        df, symbol="XAUUSD", timeframe="H1", dataset_ref="dataset:xauusd-h1-test"
    )
    assert msg.epistemic_label == "ai_hypothesis"
    assert "dataset:xauusd-h1-test" in msg.input_references
    assert msg.evidence["bar_count"] == 120
    assert len(msg.uncertainty_notes) >= 1


def test_reviewer_rejects_contradictory_evidence_and_leakage_even_when_profitable() -> None:
    reviewer = BacktestReviewerAgent()

    # Contradictory case 1: Profitable run that FAILED anti-leakage check -> MUST reject as invalid_methodology
    leaky_eval = {
        "anti_leakage_check": {"passed": False, "violations": [{"cutoff_index": 50}]},
        "in_sample": {"metrics": {"net_profit": 2500.0}},
        "out_of_sample": {"metrics": {"net_profit": 1800.0}},
        "out_of_sample_benchmark": {"metrics": {"net_profit": 200.0}},
    }
    res_leak = reviewer.review(oos_eval=leaky_eval, walk_forward=None, experiment_id="exp-leaky")
    assert res_leak.structured_payload["review_verdict"] == "invalid_methodology"

    # Contradictory case 2: Strong positive In-Sample vs negative Out-of-Sample -> overfitting warning
    overfit_eval = {
        "anti_leakage_check": {"passed": True, "violations": []},
        "in_sample": {"metrics": {"net_profit": 1900.0}},
        "out_of_sample": {"metrics": {"net_profit": -450.0}},
        "out_of_sample_benchmark": {"metrics": {"net_profit": 100.0}},
    }
    res_overfit = reviewer.review(oos_eval=overfit_eval, walk_forward=None, experiment_id="exp-overfit")
    assert res_overfit.structured_payload["review_verdict"] == "insufficient_evidence_to_advance"
    assert any("Overfitting" in f for f in res_overfit.structured_payload["findings"])


def test_reviewer_and_risk_analyst_handle_positive_and_incomplete_evidence() -> None:
    reviewer = BacktestReviewerAgent()
    risk = RiskAnalystAgent()

    # Positive consistent evidence across OOS + walk-forward + low drawdown + adequate trades
    pos_eval = {
        "anti_leakage_check": {"passed": True, "violations": []},
        "in_sample": {"metrics": {"net_profit": 600.0}},
        "out_of_sample": {"metrics": {"net_profit": 420.0}},
        "out_of_sample_benchmark": {"metrics": {"net_profit": 120.0}},
    }
    wf_pos = {"n_folds": 3, "positive_oos_folds": 3, "mean_oos_net_profit": 150.0}
    rev_pos = reviewer.review(oos_eval=pos_eval, walk_forward=wf_pos, experiment_id="exp-pos")
    assert rev_pos.structured_payload["review_verdict"] == "promising_requires_longer_history"

    risk_pos = risk.review(
        summary={"metrics": {"trade_count": 35, "max_drawdown_pct": 6.2, "net_profit": 1020.0}, "risk_halted": False},
        cost_sensitivity=[
            {"cost_multiplier": 1.0, "net_profit": 1020.0},
            {"cost_multiplier": 2.0, "net_profit": 650.0},
        ],
        experiment_id="exp-pos",
    )
    assert risk_pos.structured_payload["risk_verdict"] == "acceptable_within_test_limits"

    # Incomplete evidence: 0 trades, empty cost sensitivity
    risk_incomplete = risk.review(
        summary={"metrics": {"trade_count": 0, "max_drawdown_pct": 0.0, "net_profit": 0.0}, "risk_halted": False},
        cost_sensitivity=[],
        experiment_id="exp-empty",
    )
    assert risk_incomplete.structured_payload["risk_verdict"] == "reject_or_revise"
    assert any("sample size" in f.lower() for f in risk_incomplete.structured_payload["flags"])
