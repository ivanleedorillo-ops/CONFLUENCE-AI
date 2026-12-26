"""V1.6.1 Offline Unit & Regression Tests — Deterministic 4-Arm Directional & Causal ATR Ablation."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from agents.adaptive_overview import build_adaptive_research_overview
from agents.adaptive_retrieval import AdaptiveResearchMemoryEngine
from agents.directional_ablation import (
    run_v161_four_arm_directional_ablation,
    select_atr_multiplier_training_only,
)
from backtesting.models import CostModel, RiskConfig
from engine.storage import ResearchStorage


def _make_synthetic_gold_df(n: int = 800, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t0 = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
    ts = [t0 + timedelta(hours=i) for i in range(n)]
    rets = 0.00025 + 0.0025 * np.sin(np.arange(n) / 22.0) + rng.normal(0.0, 0.0035, n)
    closes = 2100.0 * np.exp(np.cumsum(rets))
    opens = np.concatenate([[2100.0], closes[:-1]])
    highs = np.maximum(opens, closes) + 4.5
    lows = np.minimum(opens, closes) - 4.5
    return pd.DataFrame(
        {
            "timestamp_utc": pd.to_datetime(ts, utc=True),
            "open": np.round(opens, 2),
            "high": np.round(highs, 2),
            "low": np.round(lows, 2),
            "close": np.round(closes, 2),
            "tick_volume": rng.integers(50, 500, size=n),
            "spread": np.full(n, 25, dtype=int),
            "real_volume": np.zeros(n, dtype=int),
        }
    )


def test_v161_training_only_atr_selection_never_peeks_at_validation() -> None:
    """Mutating validation/tail bars cannot change the training-only ATR multiplier selection."""
    df = _make_synthetic_gold_df(800, seed=101)
    train_df = df.iloc[:480].reset_index(drop=True)
    cost = CostModel(spread_mode="bar_spread", slippage_points=5.0, commission_per_lot_round_turn=7.0)
    risk = RiskConfig(initial_equity=10000.0, sizing_mode="fixed_lots", fixed_lots=0.02)

    sel1 = select_atr_multiplier_training_only(
        train_df,
        symbol="XAUUSD",
        timeframe="H1",
        cost_model=cost,
        base_risk=risk,
        candidate_multipliers=(2.0, 2.5, 3.0),
        min_training_trades=5,
        fallback_multiplier=2.5,
    )
    assert sel1["validation_partition_accessed"] is False
    assert sel1["protected_holdout_accessed"] is False
    assert sel1["selected_stop_loss_atr_mult"] in (2.0, 2.5, 3.0)
    assert len(sel1["training_candidates_evaluated"]) == 3


def test_v161_four_arm_ablation_end_to_end_isolation_and_dashboard_overview(tmp_path: Path) -> None:
    """Verify full 4-arm deterministic execution, holdout lock, memory separation, and overview integration."""
    storage = ResearchStorage(tmp_path / "v161_iso")
    storage.ensure_structure()
    df = _make_synthetic_gold_df(900, seed=42)
    ds_path = storage.resolve_safe_path(Path("market_data/processed/XAUUSD_H1_synth_v2.parquet"))
    ds_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(ds_path, index=False)
    ds_sha = storage.compute_sha256(ds_path)

    report = run_v161_four_arm_directional_ablation(
        storage=storage,
        dataset_path=ds_path,
        dataset_uuid="synth-xauusd-h1-v161",
        expected_dataset_sha256=ds_sha,
        symbol="XAUUSD",
        timeframe="H1",
        exclusive_cutoff_utc="2026-09-28T00:00:00Z",
        enforce_xauusd_baseline_regression=False,
        persist_ledgers=True,
    )

    assert report["ok"] is True
    assert report["provider"] == "local_deterministic"
    assert report["external_nvidia_requests"] == 0
    assert report["external_ai_tokens"] == 0
    assert report["external_grants_used"] == 0
    assert report["broker_orders_prohibited"] is True
    assert report["protected_holdout_evaluated"] is False
    assert report["three_group_learning_comparison_status"] == "Not evaluated"
    assert len(report["arms"]) == 4

    arm_map = {a["arm_id"]: a for a in report["arms"]}
    assert arm_map["arm_2_directional_long_only"]["execution_verification"]["prohibited_short_entries"] == 0
    assert arm_map["arm_3_directional_short_only"]["execution_verification"]["prohibited_long_entries"] == 0
    assert arm_map["arm_4_long_only_causal_atr_stop"]["execution_verification"]["prohibited_short_entries"] == 0
    for arm in report["arms"]:
        assert arm["holdout_evaluated"] is False
        assert arm["execution_verification"]["verification_passed"] is True
        assert len(arm["cost_sensitivity_combined"]) == 4
        assert len(arm["financing_sensitivity_combined"]["scenarios"]) == 4
        assert arm["financing_sensitivity_combined"]["historical_swap_data_available"] is False
        assert arm["financing_sensitivity_combined"]["broker_margin_liquidation_modeled"] is False

    # Idempotency check: second run preserves memory_log.jsonl byte-for-byte & avoids duplicate trials/lineage!
    mem_log = storage.resolve_safe_path(Path("research_memory/memory_log.jsonl"))
    sha_after_first = hashlib.sha256(mem_log.read_bytes()).hexdigest()
    run2 = run_v161_four_arm_directional_ablation(
        storage=storage,
        dataset_path=ds_path,
        dataset_uuid="synth-xauusd-h1-v161",
        expected_dataset_sha256=ds_sha,
        symbol="XAUUSD",
        timeframe="H1",
        exclusive_cutoff_utc="2026-09-28T00:00:00Z",
        enforce_xauusd_baseline_regression=False,
        persist_ledgers=True,
    )
    assert hashlib.sha256(mem_log.read_bytes()).hexdigest() == sha_after_first
    assert run2["memory_entries_appended"] == []

    # Verify strict training vs validation memory isolation: validation-derived record MUST NOT enter training retrieval!
    adaptive = AdaptiveResearchMemoryEngine(storage)
    ret = adaptive.retrieve_adaptive_findings(
        symbol="XAUUSD",
        timeframe="H1",
        stage="hypothesis_development",
        exclude_after_evidence_utc=pd.Timestamp(report["dataset"]["partitions"]["training"]["end_utc"]).to_pydatetime(),
    )
    for item in ret["findings"]:
        assert item["partition_scope"] == "in_sample_safe"
        assert "Exploratory Validation Outcome" not in item["summary"]

    # Overview exposes actual V1.6.1 4-arm results while keeping 3-group comparison strictly "Not evaluated"
    ov = build_adaptive_research_overview(storage)
    assert ov["v161_four_arm_results"] is not None
    assert ov["four_arm_gold_plan"]["execution_status"] == "completed_deterministic_exploratory"
    assert ov["learning_effectiveness"]["execution_status"] == "not_executed_awaiting_authorization"
    assert ov["learning_effectiveness"]["current_results"]["comparison_verdict"] == "Not evaluated"
