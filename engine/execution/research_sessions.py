"""CONFLUENCE AI V2.1.3 — Adaptive Dashboard-Driven Historical Research Session Orchestrator.

Reuses CONFLUENCE AI's existing deterministic research infrastructure end-to-end:
  - Approved historical pre-exposure Parquet archives (`< 2026-09-28T00:00:00Z` exclusive cutoff)
    sliced strictly via `engine.data.protocol.build_evaluation_manifest_and_slice` (0 holdout rows).
  - Genuine eligible historical research memory retrieval & evidence synthesis (`ResearchMemoryStore`
    + `MemoryCorrectionRecord` overlays + persisted prior session artifacts) BEFORE planning each session.
  - Controlled, bounded, evidence-driven adaptive candidate generation expanding beyond the 20 static
    blueprints across approved causal strategies (`backtesting.strategies.rc3_primitives` + `baselines`),
    with strict anti-repetition deduplication, parent-memory traceability, and honest early stop when
    no scientifically justified new hypotheses remain.
  - `DeterministicBacktester` (next-bar-open BID/ASK execution, protective ATR stops, 1.0x/1.5x/2.0x
    execution-aware cost stress).
  - `evaluate_benchmark_relative` (passive long, cash, passive short, exposure-matched).
  - `evaluate_candidate_evidence`, `moving_block_bootstrap_mean_ci`, `compute_holm_adjusted_tests`,
    `compute_deflated_sharpe_ratio`, and frozen non-weakened `classify_strategy_qualification`.
  - Cumulative, reconciled `TrialRegistryStore` (`research_memory/trial_registry.jsonl`) with
    campaign-by-campaign breakdown and zero double-counting or hardcoded N_trials.
  - Existing `BackgroundResearchWorker` queue (`checkpoints/worker_queue.json`) & `EngineBControlStore`.
  - Evidence-governed `ResearchMemoryStore` admissions with full top-level protocol/cutoff/partition
    metadata and parent-evidence lineage (strictly non-holdout, non-duplicate, provenance-bound).

NON-NEGOTIABLE INVARIANTS:
  - ZERO synthetic backtest substitution on real research runs.
  - ZERO external NVIDIA calls in Local Deterministic mode (and zero external bypass without valid V2 grant).
  - ZERO broker execution, ZERO execution grants, ZERO automatic strategy promotion.
  - ZERO weakening of qualification thresholds for shorter sessions.
  - ZERO identical configuration repetitions unless explicitly justified as replication.
  - A session with zero genuine evaluations NEVER reports success or completed-time-bounded.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np
import pandas as pd

from agents.candidate_evaluator import evaluate_candidate_evidence
from agents.memory import ResearchMemoryEntry, ResearchMemoryStore
from agents.multiple_testing import (
    TrialRegistryStore,
    compute_deflated_sharpe_ratio,
    compute_holm_adjusted_tests,
)
from agents.statistical_audit import (
    FROZEN_RC3_QUALIFICATION_THRESHOLDS,
    classify_strategy_qualification,
    moving_block_bootstrap_mean_ci,
)
from backtesting.benchmarks import evaluate_benchmark_relative
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.strategies.rc3_primitives import (
    ALL_APPROVED_RESEARCH_STRATEGIES,
    create_research_strategy,
)
from engine.config import get_instrument_spec
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    build_evaluation_manifest_and_slice,
)
from engine.storage import ResearchStorage

V213_RESEARCH_SESSION_SCHEMA = "v2.1.3-research-session-v1"
V212_RESEARCH_SESSION_SCHEMA = V213_RESEARCH_SESSION_SCHEMA  # Backward-compatible export alias
SEALED_HOLDOUT_CUTOFF_UTC = "2026-09-28T00:00:00Z"

SESSIONS_DIR_REL = Path("experiments/research_sessions")
SESSIONS_INDEX_REL = Path("checkpoints/engine_b_research_sessions.json")

PRESET_PLANNED_EVALUATIONS: dict[str, int] = {
    "quick": 4,      # 5 minutes max
    "standard": 8,   # 15 minutes max
    "deep": 14,      # 30 minutes max
    "extended": 20,  # 60 minutes max
}

STRATEGY_FAMILY_LABELS: dict[str, str] = {
    "trend_continuation": "Trend Continuation",
    "breakout_retest": "Breakout & Retest",
    "volatility_filtered_trend": "Volatility-Filtered Trend",
    "bidirectional_structure": "Bidirectional Market Structure",
    "mtf_confluence": "Multi-Timeframe Confluence",
    "mean_reversion_zscore": "Mean Reversion",
    "breakout": "Baseline Breakout",
    "ma_crossover": "Baseline MA Crossover",
    "rsi_signal": "Baseline RSI Signal",
}

# Original 20 diversified XAUUSD baseline blueprints (preserved for legacy compatibility & baseline coverage).
# Note: V2.1.3 adaptive planner deduplicates against both legacy raw fingerprints and validated parameter
# fingerprints, and dynamically generates new bounded hypotheses well beyond these 20 entries.
XAUUSD_RESEARCH_CANDIDATE_BLUEPRINT: list[dict[str, Any]] = [
    {
        "blueprint_id": "xau_h1_trend_cont_bi_v1",
        "family": "Trend Continuation",
        "strategy_name": "trend_continuation",
        "timeframe": "H1",
        "params": {"fast_window": 12, "slow_window": 36, "macro_window": 96, "pullback_atr_band": 0.50, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Investigate causal pullback continuation on XAUUSD H1 with 2 ATR protective stop and 1.5R target.",
    },
    {
        "blueprint_id": "xau_h1_breakout_retest_bi_v1",
        "family": "Breakout & Retest",
        "strategy_name": "breakout_retest",
        "timeframe": "H1",
        "params": {"range_window": 24, "retest_window_bars": 6, "retest_tolerance_atr": 0.35, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test whether post-breakout boundary retest reduces false-breakout whipsaw observed in raw Donchian breakout.",
    },
    {
        "blueprint_id": "xau_h1_vol_trend_bi_v1",
        "family": "Volatility-Filtered Trend",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H1",
        "params": {"fast_window": 14, "slow_window": 48, "vol_lookback": 100, "min_vol_percentile": 0.35, "max_vol_percentile": 0.90, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate ATR percentile gating on XAUUSD H1 to suppress low-volatility chop while preserving trade count >= 30.",
    },
    {
        "blueprint_id": "xau_h1_bidir_struct_bi_v1",
        "family": "Bidirectional Market Structure",
        "strategy_name": "bidirectional_structure",
        "timeframe": "H1",
        "params": {"rsi_window": 14, "long_rsi_min": 52.0, "short_rsi_max": 48.0, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.35, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Investigate OP06-T23/OP08-T01 bidirectional BOS drawdown breach under lower 0.35% per-trade risk sizing.",
    },
    {
        "blueprint_id": "xau_h1_mtf_confluence_bi_v1",
        "family": "Multi-Timeframe Confluence",
        "strategy_name": "mtf_confluence",
        "timeframe": "H1",
        "params": {"htf_bar_ratio": 4, "htf_fast_bars": 8, "htf_slow_bars": 21, "ltf_fast_window": 8, "ltf_slow_window": 24, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate completed H4 block trend filter confirming H1 directional entries with zero look-ahead.",
    },
    {
        "blueprint_id": "xau_h1_mean_rev_zscore_bi_v1",
        "family": "Mean Reversion",
        "strategy_name": "mean_reversion_zscore",
        "timeframe": "H1",
        "params": {"window": 24, "entry_z": 1.8, "exit_z": 0.2, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 1.8, "take_profit_atr_mult": 2.4, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test bounded z-score mean reversion on XAUUSD H1.",
    },
    {
        "blueprint_id": "xau_h4_trend_cont_long_v1",
        "family": "Trend Continuation",
        "strategy_name": "trend_continuation",
        "timeframe": "H4",
        "params": {"fast_window": 10, "slow_window": 30, "macro_window": 80, "pullback_atr_band": 0.60, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Investigate directional long-only structural drift hypothesis on XAUUSD H4 against passive long benchmark.",
    },
    {
        "blueprint_id": "xau_h4_vol_trend_bi_v1",
        "family": "Volatility-Filtered Trend",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H4",
        "params": {"fast_window": 10, "slow_window": 32, "vol_lookback": 100, "min_vol_percentile": 0.35, "max_vol_percentile": 0.90, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test higher-timeframe cost resilience (1.5x/2.0x) on XAUUSD H4 where spread impact per trade is lower.",
    },
    {
        "blueprint_id": "xau_m15_mtf_confluence_bi_v1",
        "family": "Multi-Timeframe Confluence",
        "strategy_name": "mtf_confluence",
        "timeframe": "M15",
        "params": {"htf_bar_ratio": 4, "htf_fast_bars": 10, "htf_slow_bars": 28, "ltf_fast_window": 10, "ltf_slow_window": 30, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate XAUUSD M15 higher-frequency sample adequacy while testing spread sensitivity at 1.5x/2.0x.",
    },
    {
        "blueprint_id": "xau_m15_breakout_retest_bi_v1",
        "family": "Breakout & Retest",
        "strategy_name": "breakout_retest",
        "timeframe": "M15",
        "params": {"range_window": 32, "retest_window_bars": 8, "retest_tolerance_atr": 0.40, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate M15 breakout-retest trade density and cost-stress degradation.",
    },
    {
        "blueprint_id": "xau_h1_breakout_long_v1",
        "family": "Baseline Breakout",
        "strategy_name": "breakout",
        "timeframe": "H1",
        "params": {"entry_window": 24, "exit_window": 12, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Directional ablation control: long-only Donchian 24/12 with mandatory ATR protective stops.",
    },
    {
        "blueprint_id": "xau_h1_bidir_struct_tight_v1",
        "family": "Bidirectional Market Structure",
        "strategy_name": "bidirectional_structure",
        "timeframe": "H1",
        "params": {"rsi_window": 14, "long_rsi_min": 56.0, "short_rsi_max": 44.0, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.2, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test stricter RSI BOS confirmation (56/44) to filter noisy intra-session structure flips.",
    },
    {
        "blueprint_id": "xau_h4_breakout_retest_bi_v1",
        "family": "Breakout & Retest",
        "strategy_name": "breakout_retest",
        "timeframe": "H4",
        "params": {"range_window": 20, "retest_window_bars": 5, "retest_tolerance_atr": 0.40, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate H4 range breakout-retest drawdown stability and sample size.",
    },
    {
        "blueprint_id": "xau_h4_bidir_struct_bi_v1",
        "family": "Bidirectional Market Structure",
        "strategy_name": "bidirectional_structure",
        "timeframe": "H4",
        "params": {"rsi_window": 14, "long_rsi_min": 52.0, "short_rsi_max": 48.0, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Compare H4 bidirectional BOS against H1 BOS on cost resilience and trade frequency.",
    },
    {
        "blueprint_id": "xau_m15_vol_trend_bi_v1",
        "family": "Volatility-Filtered Trend",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "M15",
        "params": {"fast_window": 20, "slow_window": 60, "vol_lookback": 160, "min_vol_percentile": 0.35, "max_vol_percentile": 0.90, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test M15 ATR volatility gating to reduce quiet-session spread drag.",
    },
    {
        "blueprint_id": "xau_h1_mean_rev_zscore_tight_v1",
        "family": "Mean Reversion",
        "strategy_name": "mean_reversion_zscore",
        "timeframe": "H1",
        "params": {"window": 36, "entry_z": 2.1, "exit_z": 0.15, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 1.6, "take_profit_atr_mult": 2.4, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test stricter 2.1-sigma reversion threshold with tighter protective stops on XAUUSD H1.",
    },
    {
        "blueprint_id": "xau_h1_ma_cross_long_v1",
        "family": "Baseline MA Crossover",
        "strategy_name": "ma_crossover",
        "timeframe": "H1",
        "params": {"fast_window": 20, "slow_window": 60, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Control benchmark comparing long-only MA 20/60 with ATR stops against diversified primitives.",
    },
    {
        "blueprint_id": "xau_h4_mtf_confluence_bi_v1",
        "family": "Multi-Timeframe Confluence",
        "strategy_name": "mtf_confluence",
        "timeframe": "H4",
        "params": {"htf_bar_ratio": 6, "htf_fast_bars": 6, "htf_slow_bars": 18, "ltf_fast_window": 8, "ltf_slow_window": 24, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate daily-aligned H4 confluence (6x H4 = D1 completed blocks) on XAUUSD.",
    },
    {
        "blueprint_id": "xau_m15_trend_cont_bi_v1",
        "family": "Trend Continuation",
        "strategy_name": "trend_continuation",
        "timeframe": "M15",
        "params": {"fast_window": 16, "slow_window": 48, "macro_window": 144, "pullback_atr_band": 0.55, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.35, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test M15 pullback continuation with lower per-trade risk and macro 36h trend alignment.",
    },
    {
        "blueprint_id": "xau_h1_rsi_reversion_bi_v1",
        "family": "Baseline RSI Signal",
        "strategy_name": "rsi_signal",
        "timeframe": "H1",
        "params": {"window": 14, "oversold": 28.0, "overbought": 72.0, "exit_mid": 50.0, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 1.8, "take_profit_atr_mult": 2.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Baseline Wilder RSI 28/72 control on XAUUSD H1 with mandatory protective ATR stops.",
    },
]

# Controlled, finite parameter-exploration templates beyond the 20 static blueprints (validated against
# exact causal strategy parameter schemas; used strictly when unseen and NOT contradicted by memory).
CONTROLLED_ADAPTIVE_EXPLORATION_CATALOG: list[dict[str, Any]] = [
    {
        "blueprint_id": "xau_h1_breakout_long_30_14_v2",
        "strategy_name": "breakout",
        "timeframe": "H1",
        "params": {"entry_window": 30, "exit_window": 14, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 4.0, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G6_statistical_reliability",
        "rationale": "Controlled parameter exploration: slower Donchian 30/14 long-only with 2.0R target to reduce whipsaw variance.",
    },
    {
        "blueprint_id": "xau_h1_breakout_bi_28_12_v2",
        "strategy_name": "breakout",
        "timeframe": "H1",
        "params": {"entry_window": 28, "exit_window": 12, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G5_benchmark_comparison",
        "rationale": "Controlled exploration: symmetric bidirectional Donchian 28/12 testing whether short-side breakouts add crisis alpha.",
    },
    {
        "blueprint_id": "xau_h4_breakout_long_18_9_v2",
        "strategy_name": "breakout",
        "timeframe": "H4",
        "params": {"entry_window": 18, "exit_window": 9, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G4_cost_stress_resilience",
        "rationale": "Controlled exploration: H4 Donchian 18/9 long-only evaluating spread resilience at higher timeframe.",
    },
    {
        "blueprint_id": "xau_h1_vol_trend_long_16_52_v2",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H1",
        "params": {"fast_window": 16, "slow_window": 52, "vol_lookback": 120, "min_vol_percentile": 0.40, "max_vol_percentile": 0.88, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.8, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G6_statistical_reliability",
        "rationale": "Controlled exploration: tighter ATR regime band [0.40, 0.88] long-only trend to improve return-to-volatility stability.",
    },
    {
        "blueprint_id": "xau_h1_vol_trend_bi_12_42_v2",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H1",
        "params": {"fast_window": 12, "slow_window": 42, "vol_lookback": 100, "min_vol_percentile": 0.30, "max_vol_percentile": 0.85, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 1.9, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G6_statistical_reliability",
        "rationale": "Controlled exploration: bidirectional ATR-filtered 12/42 capping extreme >85th-percentile volatility spikes.",
    },
    {
        "blueprint_id": "xau_h4_vol_trend_long_12_36_v2",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "H4",
        "params": {"fast_window": 12, "slow_window": 36, "vol_lookback": 90, "min_vol_percentile": 0.30, "max_vol_percentile": 0.88, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G4_cost_stress_resilience",
        "rationale": "Controlled exploration: H4 volatility-filtered long-only trend prioritizing lower turnover and cost durability.",
    },
    {
        "blueprint_id": "xau_h1_mtf_confluence_long_4_6_18_v2",
        "strategy_name": "mtf_confluence",
        "timeframe": "H1",
        "params": {"htf_bar_ratio": 4, "htf_fast_bars": 6, "htf_slow_bars": 18, "ltf_fast_window": 10, "ltf_slow_window": 28, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G6_statistical_reliability",
        "rationale": "Controlled exploration: H4-aligned long-only MTF confluence (6/18 HTF, 10/28 LTF) filtering counter-trend chop.",
    },
    {
        "blueprint_id": "xau_h1_mtf_confluence_bi_4_10_26_v2",
        "strategy_name": "mtf_confluence",
        "timeframe": "H1",
        "params": {"htf_bar_ratio": 4, "htf_fast_bars": 10, "htf_slow_bars": 26, "ltf_fast_window": 12, "ltf_slow_window": 32, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.6, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G5_benchmark_comparison",
        "rationale": "Controlled exploration: slower H4-block bidirectional confluence reducing mid-trend churn.",
    },
    {
        "blueprint_id": "xau_h1_trend_cont_long_10_32_90_v2",
        "strategy_name": "trend_continuation",
        "timeframe": "H1",
        "params": {"fast_window": 10, "slow_window": 32, "macro_window": 90, "pullback_atr_band": 0.40, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.6, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G6_statistical_reliability",
        "rationale": "Controlled exploration: tighter 0.40 ATR pullback continuation long-only on XAUUSD H1.",
    },
    {
        "blueprint_id": "xau_h1_trend_cont_bi_15_45_120_v2",
        "strategy_name": "trend_continuation",
        "timeframe": "H1",
        "params": {"fast_window": 15, "slow_window": 45, "macro_window": 120, "pullback_atr_band": 0.45, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 1.9, "take_profit_atr_mult": 3.4, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G5_benchmark_comparison",
        "rationale": "Controlled exploration: slower macro-120 bidirectional pullback continuation testing smoother equity slope.",
    },
    {
        "blueprint_id": "xau_h4_trend_cont_bi_8_24_72_v2",
        "strategy_name": "trend_continuation",
        "timeframe": "H4",
        "params": {"fast_window": 8, "slow_window": 24, "macro_window": 72, "pullback_atr_band": 0.65, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G2_adequate_sample_size",
        "rationale": "Controlled exploration: slightly faster H4 pullback continuation testing >=30 trade adequacy with low turnover.",
    },
    {
        "blueprint_id": "xau_h1_breakout_retest_long_28_lowdd_v2",
        "strategy_name": "breakout_retest",
        "timeframe": "H1",
        "params": {"range_window": 28, "retest_window_bars": 5, "retest_tolerance_atr": 0.25, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.30, "stop_loss_atr_mult": 1.8, "take_profit_atr_mult": 3.4, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G3_drawdown_control",
        "rationale": "Controlled exploration: tighter retest band (0.25 ATR) and 0.30% risk addressing >5% H1 breakout-retest drawdown.",
    },
    {
        "blueprint_id": "xau_h1_ma_cross_bi_16_50_v2",
        "strategy_name": "ma_crossover",
        "timeframe": "H1",
        "params": {"fast_window": 16, "slow_window": 50, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G5_benchmark_comparison",
        "rationale": "Controlled exploration: bidirectional MA 16/50 baseline control with ATR stop/target.",
    },
    {
        "blueprint_id": "xau_h4_ma_cross_long_12_40_v2",
        "strategy_name": "ma_crossover",
        "timeframe": "H4",
        "params": {"fast_window": 12, "slow_window": 40, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.45, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G4_cost_stress_resilience",
        "rationale": "Controlled exploration: H4 long-only MA 12/40 testing low-frequency trend capture.",
    },
    {
        "blueprint_id": "xau_h1_bidir_struct_long_rsi58_v2",
        "strategy_name": "bidirectional_structure",
        "timeframe": "H1",
        "params": {"rsi_window": 14, "long_rsi_min": 58.0, "short_rsi_max": 42.0, "direction_mode": "long_only"},
        "risk": {"max_risk_per_trade_pct": 0.30, "stop_loss_atr_mult": 1.8, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "target_weakness": "G3_drawdown_control",
        "rationale": "Controlled exploration: long-only fractal BOS with strong RSI >= 58 filter and 0.30% risk cap.",
    },
]


def _normalize_validated_params(strategy_name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters through the real causal strategy class and return canonical normalized params."""
    strat = create_research_strategy(strategy_name, dict(params))
    return dict(strat.params)


def _normalize_risk_dict(risk: dict[str, Any]) -> dict[str, Any]:
    return {
        "max_risk_per_trade_pct": round(min(1.0, max(0.05, float(risk.get("max_risk_per_trade_pct", 0.5)))), 4),
        "stop_loss_atr_mult": round(float(risk.get("stop_loss_atr_mult", 2.0)), 4),
        "take_profit_atr_mult": round(float(risk.get("take_profit_atr_mult", 3.0)), 4),
        "max_drawdown_halt_pct": round(float(risk.get("max_drawdown_halt_pct", 12.0)), 4),
    }


def _raw_candidate_fingerprint(symbol: str, timeframe: str, strategy_name: str, params: dict[str, Any], risk: dict[str, Any]) -> str:
    raw = json.dumps(
        {
            "symbol": symbol.upper(),
            "timeframe": timeframe.upper(),
            "strategy_name": strategy_name.lower(),
            "params": params,
            "risk": risk,
            "cutoff": SEALED_HOLDOUT_CUTOFF_UTC,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _canonical_candidate_fingerprint(symbol: str, timeframe: str, strategy_name: str, params: dict[str, Any], risk: dict[str, Any]) -> str:
    """Compute canonical configuration fingerprint over validated strategy params & normalized risk."""
    try:
        norm_params = _normalize_validated_params(strategy_name, params)
    except Exception:
        norm_params = dict(params)
    norm_risk = _normalize_risk_dict(risk)
    return _raw_candidate_fingerprint(symbol, timeframe, strategy_name, norm_params, norm_risk)


def discover_approved_xauusd_datasets(
    storage: ResearchStorage,
    *,
    exclusive_cutoff_utc: str = SEALED_HOLDOUT_CUTOFF_UTC,
) -> dict[str, dict[str, Any]]:
    """Discover and verify pre-exposure XAUUSD Parquet datasets (M15, H1, H4) strictly < exclusive_cutoff_utc.

    Never reads or returns rows at or after `exclusive_cutoff_utc`.
    Selects the richest pre-exposure Parquet per timeframe (`H1`, `H4`, `M15`).
    """
    proc_dir = storage.resolve_safe_path(Path("market_data/processed"))
    if not proc_dir.is_dir():
        return {}

    cutoff_dt = pd.Timestamp(exclusive_cutoff_utc)
    if cutoff_dt.tzinfo is None:
        cutoff_dt = cutoff_dt.tz_localize("UTC")
    else:
        cutoff_dt = cutoff_dt.tz_convert("UTC")

    best_by_tf: dict[str, dict[str, Any]] = {}
    for p in sorted(proc_dir.glob("XAUUSD_*.parquet")):
        name_u = p.name.upper()
        matched_tf = None
        for tf in ("M15", "H1", "H4"):
            if f"XAUUSD_{tf}_" in name_u:
                matched_tf = tf
                break
        if matched_tf is None:
            continue
        try:
            df = pd.read_parquet(p)
            if df is None or len(df) < 120 or "timestamp_utc" not in df.columns:
                continue
            ts = pd.to_datetime(df["timestamp_utc"], utc=True)
            eligible = df.loc[ts < cutoff_dt]
            if len(eligible) < 120:
                continue
            sha = storage.compute_sha256(p)
            rel_path = p.relative_to(storage.root).as_posix()
            cand = {
                "symbol": "XAUUSD",
                "timeframe": matched_tf,
                "dataset_path": rel_path,
                "filename": p.name,
                "sha256": sha,
                "total_archive_bars": int(len(df)),
                "eligible_pre_exposure_bars": int(len(eligible)),
                "pre_exposure_bars": int(len(eligible)),
                "excluded_sealed_bars": int(len(df) - len(eligible)),
                "eligible_start_utc": pd.Timestamp(eligible["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
                "eligible_end_utc": pd.Timestamp(eligible["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
                "period_start_utc": pd.Timestamp(eligible["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat(),
                "period_end_utc": pd.Timestamp(eligible["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat(),
                "exclusive_cutoff_utc": exclusive_cutoff_utc,
            }
            prev = best_by_tf.get(matched_tf)
            if prev is None or cand["eligible_pre_exposure_bars"] > prev["eligible_pre_exposure_bars"]:
                best_by_tf[matched_tf] = cand
        except Exception:
            continue
    return best_by_tf


def planned_evaluations_for_preset(preset: str, target_minutes: int) -> int:
    key = (preset or "standard").strip().lower()
    if key in PRESET_PLANNED_EVALUATIONS:
        return PRESET_PLANNED_EVALUATIONS[key]
    return max(2, min(20, int(target_minutes) // 2 + 2))


def _infer_strategy_and_tf_from_memory(
    entry: ResearchMemoryEntry,
    ev: dict[str, Any],
    overlay_facts: dict[str, Any],
    cand_artifact: dict[str, Any],
) -> tuple[str | None, str | None]:
    strat = (
        overlay_facts.get("strategy_name")
        or cand_artifact.get("strategy_name")
        or ev.get("strategy_name")
        or (entry.experiment_config or {}).get("strategy_name")
    )
    if not strat and isinstance(entry.summary, str):
        low_sum = entry.summary.lower()
        for known in sorted(ALL_APPROVED_RESEARCH_STRATEGIES.keys(), key=len, reverse=True):
            if known in low_sum:
                strat = known
                break
    tf = (
        cand_artifact.get("timeframe")
        or entry.timeframe
        or ev.get("timeframe")
        or (entry.experiment_config or {}).get("timeframe")
    )
    return (str(strat).lower() if strat else None, str(tf).upper() if tf else None)


def analyze_prior_research_memory(
    storage: ResearchStorage,
    *,
    symbol: str = "XAUUSD",
) -> dict[str, Any]:
    """Retrieve and analyze ALL eligible non-holdout historical research memory before planning.

    Strictly applies:
      - Sealed holdout exclusion (`is_holdout_result`, `derived_from_holdout`, `holdout_direct`, `holdout_derived`).
      - Non-destructive `MemoryCorrectionRecord` overlays (respecting `retrieval_eligible=False` and applying
        verified `provenance_overlay` metadata cleanly in memory).
      - Cycle finalization exclusion (`finalized_incomplete`, unfinalized `provisional`).
      - Persisted candidate artifact enrichment when referenced by `session:{sid}` + `candidate:{cid}`.

    Returns structured diagnostics of promising patterns, rejected hypotheses, drawdown breaches,
    cost-stress fragility, statistical weaknesses, and exact `memory_entry_id` provenance.
    """
    mem_store = ResearchMemoryStore(storage)
    all_entries = mem_store.read_all()
    corrections_by_entry = mem_store.get_effective_corrections_by_entry()
    cycle_fins = mem_store.load_cycle_finalizations()

    sym_u = symbol.upper()
    holdout_excluded = 0
    quarantined_excluded = 0
    other_symbol_skipped = 0

    findings_utilized: list[dict[str, Any]] = []
    promising_patterns: list[dict[str, Any]] = []
    drawdown_problems: list[dict[str, Any]] = []
    cost_sensitivity_issues: list[dict[str, Any]] = []
    statistical_weaknesses: list[dict[str, Any]] = []
    rejected_patterns: list[dict[str, Any]] = []
    family_diagnostics: dict[str, dict[str, Any]] = {}
    evaluated_fingerprints_from_memory: set[str] = set()
    evaluated_specs_from_memory: set[str] = set()

    for entry in all_entries:
        if entry.is_holdout_result or entry.derived_from_holdout or entry.evidence_classification in (
            "holdout_direct",
            "holdout_derived",
        ):
            holdout_excluded += 1
            continue

        corrs = corrections_by_entry.get(entry.entry_id) or []
        if any(not c.retrieval_eligible for c in corrs):
            quarantined_excluded += 1
            continue

        cycle_key = entry.experiment_id or entry.cycle_id
        fin_rec = cycle_fins.get(cycle_key) if cycle_key else None
        if fin_rec is not None and fin_rec.get("final_state") == "finalized_incomplete":
            quarantined_excluded += 1
            continue
        if entry.cycle_finalization_state == "provisional" and (
            fin_rec is None or fin_rec.get("final_state") not in ("finalized_completed", "finalized_completed_degraded")
        ):
            quarantined_excluded += 1
            continue
        if entry.cycle_finalization_state == "finalized_incomplete" or entry.research_completeness == "incomplete_failed_cycle":
            quarantined_excluded += 1
            continue

        if (entry.symbol or "").upper() != sym_u:
            other_symbol_skipped += 1
            continue

        # Merge non-destructive provenance overlay facts in memory (never mutating memory_log.jsonl)
        overlay_facts: dict[str, Any] = {}
        for c in corrs:
            if isinstance(c.corrected_facts, dict):
                overlay_facts.update(c.corrected_facts)

        ev = entry.evidence if isinstance(entry.evidence, dict) else {}

        # Extract known evaluated fingerprints from memory references & overlays
        for ref in entry.evidence_references or []:
            if isinstance(ref, str) and ref.startswith("candidate_fp:"):
                evaluated_fingerprints_from_memory.add(ref.split("candidate_fp:", 1)[1].strip())
        if overlay_facts.get("canonical_fingerprint"):
            evaluated_fingerprints_from_memory.add(str(overlay_facts["canonical_fingerprint"]).strip())

        # Enrich from persisted candidate JSON when available
        cand_artifact: dict[str, Any] = {}
        sess_ref = ev.get("session_id") or entry.experiment_id
        cand_ref = ev.get("candidate_id")
        if sess_ref and cand_ref:
            cand_rel = SESSIONS_DIR_REL / str(sess_ref) / "candidates" / f"{cand_ref}.json"
            c_res = storage.read_json_safe(cand_rel)
            if c_res["ok"] and isinstance(c_res["data"], dict):
                cand_artifact = c_res["data"]
                if cand_artifact.get("canonical_fingerprint"):
                    evaluated_fingerprints_from_memory.add(str(cand_artifact["canonical_fingerprint"]))
                if cand_artifact.get("blueprint_id"):
                    evaluated_specs_from_memory.add(str(cand_artifact["blueprint_id"]))

        strat_name, tf = _infer_strategy_and_tf_from_memory(entry, ev, overlay_facts, cand_artifact)
        if not strat_name or strat_name not in ALL_APPROVED_RESEARCH_STRATEGIES:
            continue

        params = (
            cand_artifact.get("params")
            or overlay_facts.get("params")
            or ev.get("params")
            or (entry.experiment_config or {}).get("params")
            or {}
        )
        risk_cfg = (
            cand_artifact.get("risk_config")
            or overlay_facts.get("risk_config")
            or ev.get("risk_config")
            or (entry.experiment_config or {}).get("risk_config")
            or {}
        )
        if params and tf:
            evaluated_fingerprints_from_memory.add(
                _canonical_candidate_fingerprint(sym_u, tf, strat_name, params, risk_cfg)
            )
            evaluated_fingerprints_from_memory.add(
                _raw_candidate_fingerprint(sym_u, tf, strat_name, params, risk_cfg)
            )

        vm = cand_artifact.get("validation_metrics") if isinstance(cand_artifact.get("validation_metrics"), dict) else {}
        cs = cand_artifact.get("cost_stress") if isinstance(cand_artifact.get("cost_stress"), dict) else {}
        tm = cand_artifact.get("training_metrics") if isinstance(cand_artifact.get("training_metrics"), dict) else {}
        qual = cand_artifact.get("qualification") if isinstance(cand_artifact.get("qualification"), dict) else {}

        val_net = ev.get("val_net_usd", vm.get("net_profit_usd", ev.get("out_of_sample_net_profit")))
        val_15_net = ev.get("val_1_5x_net_usd", cs.get("1_5x_net_usd"))
        val_dd = ev.get(
            "val_max_dd_pct",
            vm.get("max_drawdown_pct", ev.get("max_drawdown_pct", ev.get("out_of_sample_max_drawdown_pct"))),
        )
        if val_dd is None and isinstance(entry.summary, str) and "maxdd=" in entry.summary.lower():
            try:
                seg = entry.summary.lower().split("maxdd=", 1)[1].split("%", 1)[0].strip()
                val_dd = float(seg)
            except Exception:
                val_dd = None
        val_trades = ev.get("val_trades", vm.get("trade_count"))
        train_trades = ev.get("train_trades", tm.get("trade_count"))
        failed_gates = list(ev.get("failed_gates") or qual.get("failed_gates") or [])
        q_status = str(ev.get("qualification_status") or qual.get("status") or "").upper() or None

        val_net_f = float(val_net) if val_net is not None else None
        val_15_f = float(val_15_net) if val_15_net is not None else None
        val_dd_f = float(val_dd) if val_dd is not None else None
        val_tr_i = int(val_trades) if val_trades is not None else None
        train_tr_i = int(train_trades) if train_trades is not None else None

        # Classify diagnostic signal from observed metrics & epistemic category
        is_promising = False
        is_drawdown_issue = False
        is_cost_issue = False
        is_stat_weakness = False
        is_strong_reject = False

        if val_dd_f is not None and val_dd_f >= 5.0:
            is_drawdown_issue = True
        if "G3_acceptable_risk_drawdown" in failed_gates or "drawdown" in (entry.summary or "").lower() and val_dd_f and val_dd_f >= 5.0:
            is_drawdown_issue = True

        if "G4_cost_stress_resilience" in failed_gates or (
            val_net_f is not None and val_net_f > 0 and val_15_f is not None and val_15_f <= 0
        ):
            is_cost_issue = True
        if tf == "M15" and val_15_f is not None and val_15_f < 0:
            is_cost_issue = True

        if "G6_statistical_reliability" in failed_gates or "G2_adequate_sample_size" in failed_gates:
            is_stat_weakness = True
        if (val_tr_i is not None and val_tr_i < 30) or (train_tr_i is not None and train_tr_i < 30):
            is_stat_weakness = True

        # Promising = positive 1.0x AND positive 1.5x cost-stress resilience with controlled drawdown (<5%),
        # OR explicitly recorded positive validated_lesson / outcome_status="positive" without drawdown breaches
        if (
            val_net_f is not None
            and val_net_f > 0.0
            and (val_15_f is None or val_15_f > 0.0)
            and (val_dd_f is None or val_dd_f < 5.0)
        ) or (
            val_net_f is None
            and (val_dd_f is None or val_dd_f < 5.0)
            and (entry.outcome_status == "positive" or entry.category == "validated_lesson")
        ):
            is_promising = True

        # Strong rejection = negative validation AND negative 1.5x stress, or severe DD >= 8% with non-positive return,
        # or explicitly recorded negative rejected_hypothesis without positive metrics
        if (
            (val_net_f is not None and val_net_f <= -100.0 and (val_15_f is None or val_15_f <= 0.0))
            or (val_net_f is not None and val_net_f < 0.0 and val_dd_f is not None and val_dd_f >= 7.0)
            or (
                val_net_f is None
                and entry.category in ("rejected_hypothesis", "strategy_weakness")
                and entry.outcome_status == "negative"
            )
        ):
            is_strong_reject = True

        finding_class = (
            "promising_near_threshold"
            if is_promising
            else (
                "rejected_negative_pattern"
                if is_strong_reject
                else (
                    "drawdown_problem"
                    if is_drawdown_issue
                    else (
                        "cost_sensitivity_issue"
                        if is_cost_issue
                        else ("statistical_weakness" if is_stat_weakness else "observed_neutral")
                    )
                )
            )
        )

        record_view = {
            "memory_entry_id": entry.entry_id,
            "experiment_id": entry.experiment_id,
            "strategy_name": strat_name,
            "timeframe": tf or "H1",
            "category": entry.category,
            "classification": finding_class,
            "qualification_status": q_status,
            "val_net_usd": val_net_f,
            "val_1_5x_net_usd": val_15_f,
            "val_max_dd_pct": val_dd_f,
            "val_trades": val_tr_i,
            "train_trades": train_tr_i,
            "failed_gates": failed_gates,
            "params": dict(params) if isinstance(params, dict) else {},
            "risk_config": dict(risk_cfg) if isinstance(risk_cfg, dict) else {},
            "summary": entry.summary[:260],
        }
        findings_utilized.append(record_view)

        if is_promising:
            promising_patterns.append(record_view)
        if is_drawdown_issue:
            drawdown_problems.append(record_view)
        if is_cost_issue:
            cost_sensitivity_issues.append(record_view)
        if is_stat_weakness:
            statistical_weaknesses.append(record_view)
        if is_strong_reject:
            rejected_patterns.append(record_view)

        key = f"{strat_name}:{tf or 'H1'}"
        diag = family_diagnostics.setdefault(
            key,
            {
                "strategy_name": strat_name,
                "timeframe": tf or "H1",
                "observations": 0,
                "promising_count": 0,
                "rejected_negative_count": 0,
                "drawdown_breach_count": 0,
                "cost_failure_count": 0,
                "sample_shortfall_count": 0,
                "best_val_net_usd": None,
                "worst_val_net_usd": None,
                "max_dd_observed_pct": None,
                "memory_entry_ids": [],
            },
        )
        diag["observations"] += 1
        diag["memory_entry_ids"].append(entry.entry_id)
        if is_promising:
            diag["promising_count"] += 1
        if is_strong_reject:
            diag["rejected_negative_count"] += 1
        if is_drawdown_issue:
            diag["drawdown_breach_count"] += 1
        if is_cost_issue:
            diag["cost_failure_count"] += 1
        if "G2_adequate_sample_size" in failed_gates or (val_tr_i is not None and val_tr_i < 30):
            diag["sample_shortfall_count"] += 1
        if val_net_f is not None:
            diag["best_val_net_usd"] = val_net_f if diag["best_val_net_usd"] is None else max(diag["best_val_net_usd"], val_net_f)
            diag["worst_val_net_usd"] = val_net_f if diag["worst_val_net_usd"] is None else min(diag["worst_val_net_usd"], val_net_f)
        if val_dd_f is not None:
            diag["max_dd_observed_pct"] = val_dd_f if diag["max_dd_observed_pct"] is None else max(diag["max_dd_observed_pct"], val_dd_f)

    # Identify explicitly avoided (strategy_name, timeframe) patterns where ALL observed evidence is strongly negative
    # with zero promising evidence (so we do NOT waste evaluations repeating failing families like negative mean_reversion_zscore H1!)
    avoided_patterns: list[dict[str, Any]] = []
    avoided_keys: set[tuple[str, str]] = set()
    for key, diag in sorted(family_diagnostics.items()):
        if diag["rejected_negative_count"] > 0 and diag["promising_count"] == 0:
            # Avoid if negative expectancy + zero positive signals (and either DD >= 7% or net <= -150 or explicit negative lesson)
            worst_net = diag["worst_val_net_usd"]
            max_dd = diag["max_dd_observed_pct"]
            should_avoid = (
                (worst_net is not None and worst_net <= -150.0)
                or (max_dd is not None and max_dd >= 7.0 and (worst_net is None or worst_net < 0.0))
                or (worst_net is None and diag["rejected_negative_count"] >= 1)
            )
            if should_avoid:
                avoided_keys.add((diag["strategy_name"], diag["timeframe"]))
                avoided_patterns.append(
                    {
                        "strategy_name": diag["strategy_name"],
                        "timeframe": diag["timeframe"],
                        "reason": (
                            f"Deprioritized/avoided based on prior eligible memory ({diag['rejected_negative_count']} negative "
                            f"observation(s), worst val net={worst_net if worst_net is not None else 'negative'}, "
                            f"max DD={f'{max_dd:.2f}%' if max_dd is not None else 'N/A'}, 0 promising observations)."
                        ),
                        "memory_entry_ids": list(diag["memory_entry_ids"]),
                    }
                )

    # Check whether M15 showed systematic cost/drawdown fragility
    m15_cost_weak = any(c["timeframe"] == "M15" for c in cost_sensitivity_issues) or any(
        d["timeframe"] == "M15" and (d["cost_failure_count"] > 0 or d["drawdown_breach_count"] > 0)
        for d in family_diagnostics.values()
    )
    m15_cost_mem_ids = [c["memory_entry_id"] for c in cost_sensitivity_issues if c["timeframe"] == "M15"]

    return {
        "symbol": sym_u,
        "eligible_memory_records_analyzed": len(findings_utilized),
        "holdout_records_excluded": holdout_excluded,
        "quarantined_or_ineligible_excluded": quarantined_excluded,
        "other_symbol_records_skipped": other_symbol_skipped,
        "findings_utilized": findings_utilized,
        "promising_patterns": promising_patterns,
        "drawdown_problems": drawdown_problems,
        "cost_sensitivity_issues": cost_sensitivity_issues,
        "statistical_weaknesses": statistical_weaknesses,
        "rejected_patterns": rejected_patterns,
        "avoided_patterns": avoided_patterns,
        "avoided_keys": sorted(f"{s}:{t}" for s, t in avoided_keys),
        "m15_cost_fragility_detected": m15_cost_weak,
        "m15_cost_memory_ids": m15_cost_mem_ids,
        "family_diagnostics": family_diagnostics,
        "evaluated_fingerprints_from_memory": sorted(evaluated_fingerprints_from_memory),
        "evaluated_specs_from_memory": sorted(evaluated_specs_from_memory),
    }


def _generate_refinements_for_seed(
    seed: dict[str, Any],
    *,
    available_timeframes: set[str],
    purpose: str,
) -> list[dict[str, Any]]:
    """Generate bounded, scientifically grounded parameter follow-ups for a specific observed memory seed.

    Uses ONLY exact validated parameter keys accepted by `create_research_strategy`.
    """
    sname = seed["strategy_name"]
    tf = seed["timeframe"]
    mem_id = seed["memory_entry_id"]
    raw_params = dict(seed.get("params") or {})
    raw_risk = dict(seed.get("risk_config") or {})
    dir_mode = str(raw_params.get("direction_mode") or "bidirectional").lower()
    alt_dir = "long_only" if dir_mode == "bidirectional" else "bidirectional"
    base_risk = _normalize_risk_dict(raw_risk or {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0})
    low_dd_risk = {**base_risk, "max_risk_per_trade_pct": min(0.30, base_risk["max_risk_per_trade_pct"]), "stop_loss_atr_mult": max(1.6, round(base_risk["stop_loss_atr_mult"] - 0.2, 2))}
    higher_rr_risk = {**base_risk, "max_risk_per_trade_pct": min(0.45, base_risk["max_risk_per_trade_pct"]), "take_profit_atr_mult": min(4.2, round(base_risk["take_profit_atr_mult"] + 0.5, 2))}

    val_net_s = f"${seed['val_net_usd']:+.2f}" if seed.get("val_net_usd") is not None else "positive"
    val_dd_s = f"{seed['val_max_dd_pct']:.2f}%" if seed.get("val_max_dd_pct") is not None else "controlled"
    failed_gates = seed.get("failed_gates") or []
    target_weak = (
        "G3_drawdown_control"
        if purpose == "drawdown_repair"
        else (
            "G4_cost_stress_resilience"
            if purpose == "cost_resilience"
            else (
                "G2_adequate_sample_size"
                if "G2_adequate_sample_size" in failed_gates
                else ("G6_statistical_reliability" if "G6_statistical_reliability" in failed_gates else "G5_benchmark_comparison")
            )
        )
    )

    out: list[dict[str, Any]] = []

    def _add(tag: str, target_tf: str, params: dict[str, Any], risk: dict[str, Any], rationale: str, origin: str) -> None:
        if target_tf not in available_timeframes:
            return
        try:
            norm_p = _normalize_validated_params(sname, params)
        except Exception:
            return
        out.append(
            {
                "blueprint_id": f"adapt_{sname}_{target_tf.lower()}_{tag}",
                "family": STRATEGY_FAMILY_LABELS.get(sname, sname),
                "strategy_name": sname,
                "timeframe": target_tf,
                "params": norm_p,
                "risk": _normalize_risk_dict(risk),
                "hypothesis_origin": origin,
                "target_weakness": target_weak,
                "parent_memory_ids": [mem_id],
                "rationale": rationale,
            }
        )

    origin = "memory_guided_counterfactual" if purpose in ("drawdown_repair", "cost_resilience") else "memory_guided_refinement"

    if sname == "breakout":
        ew = int(raw_params.get("entry_window", 24))
        xw = int(raw_params.get("exit_window", 12))
        if purpose == "drawdown_repair":
            _add(
                "lowdd_wider",
                tf,
                {"entry_window": min(48, ew + 8), "exit_window": min(24, xw + 4), "direction_mode": "long_only"},
                low_dd_risk,
                f"Drawdown-control counterfactual guided by memory {mem_id} (DD {val_dd_s}): slower breakout channel + 0.30% risk cap to keep drawdown < 5%.",
                origin,
            )
        else:
            _add(
                f"dir_{alt_dir}",
                tf,
                {"entry_window": ew, "exit_window": xw, "direction_mode": alt_dir},
                higher_rr_risk,
                f"Directional ablation guided by promising memory {mem_id} ({val_net_s}, DD {val_dd_s}): test {alt_dir} Donchian {ew}/{xw} with higher reward-to-risk targeting {target_weak}.",
                origin,
            )
            _add(
                f"slow_{min(48, ew + 8)}_{min(20, xw + 4)}",
                tf,
                {"entry_window": min(48, ew + 8), "exit_window": min(20, xw + 4), "direction_mode": dir_mode},
                higher_rr_risk,
                f"Variance-reduction refinement guided by memory {mem_id} ({val_net_s}): slower {min(48, ew + 8)}/{min(20, xw + 4)} channel to filter false breakouts and improve Holm/DSR stability.",
                origin,
            )
            _add(
                f"fast_{max(12, ew - 6)}_{max(6, xw - 4)}",
                tf,
                {"entry_window": max(12, ew - 6), "exit_window": max(6, xw - 4), "direction_mode": dir_mode},
                base_risk,
                f"Sample-density & responsiveness refinement guided by memory {mem_id}: test faster Donchian {max(12, ew - 6)}/{max(6, xw - 4)} with mandatory ATR stops.",
                origin,
            )
            if tf == "H1" and "H4" in available_timeframes:
                _add(
                    "htf_h4",
                    "H4",
                    {"entry_window": max(12, ew - 4), "exit_window": max(6, xw - 2), "direction_mode": dir_mode},
                    base_risk,
                    f"Higher-timeframe cost-resilience port guided by H1 memory {mem_id} ({val_net_s}): evaluate H4 breakout for lower spread drag.",
                    origin,
                )

    elif sname == "volatility_filtered_trend":
        fw = int(raw_params.get("fast_window", 14))
        sw = int(raw_params.get("slow_window", 48))
        vl = int(raw_params.get("vol_lookback", 100))
        lo_p = float(raw_params.get("min_vol_percentile", 0.35))
        hi_p = float(raw_params.get("max_vol_percentile", 0.90))
        if purpose == "drawdown_repair":
            _add(
                "lowdd_tightvol",
                tf,
                {"fast_window": min(24, fw + 4), "slow_window": min(72, sw + 12), "vol_lookback": 120, "min_vol_percentile": 0.40, "max_vol_percentile": 0.85, "direction_mode": "long_only"},
                low_dd_risk,
                f"Drawdown-control counterfactual guided by memory {mem_id} (DD {val_dd_s}): stricter ATR band [0.40, 0.85] + 0.30% risk to suppress tail drawdowns.",
                origin,
            )
        else:
            _add(
                f"dir_{alt_dir}_tightvol",
                tf,
                {"fast_window": fw, "slow_window": sw, "vol_lookback": 120, "min_vol_percentile": min(0.45, round(lo_p + 0.05, 2)), "max_vol_percentile": max(0.80, round(hi_p - 0.05, 2)), "direction_mode": alt_dir},
                higher_rr_risk,
                f"Directional & regime-band refinement guided by promising memory {mem_id} ({val_net_s}, DD {val_dd_s}): test {alt_dir} with narrower ATR percentile gate targeting {target_weak}.",
                origin,
            )
            _add(
                f"slow_{min(24, fw + 4)}_{min(80, sw + 12)}",
                tf,
                {"fast_window": min(24, fw + 4), "slow_window": min(80, sw + 12), "vol_lookback": vl, "min_vol_percentile": 0.35, "max_vol_percentile": 0.85, "direction_mode": dir_mode},
                higher_rr_risk,
                f"Lower-turnover refinement guided by memory {mem_id}: slower {min(24, fw + 4)}/{min(80, sw + 12)} MA trend capping top-15% volatility spikes.",
                origin,
            )
            if tf == "M15" and "H1" in available_timeframes:
                _add(
                    "tf_shift_h1",
                    "H1",
                    {"fast_window": 14, "slow_window": 48, "vol_lookback": 120, "min_vol_percentile": 0.38, "max_vol_percentile": 0.86, "direction_mode": "long_only"},
                    base_risk,
                    f"Cost-resilience timeframe shift guided by M15 memory {mem_id}: move volatility-filtered trend to H1 to cut spread turnover.",
                    "memory_guided_counterfactual",
                )

    elif sname == "mtf_confluence":
        hr = int(raw_params.get("htf_bar_ratio", 4))
        hf = int(raw_params.get("htf_fast_bars", 8))
        hs = int(raw_params.get("htf_slow_bars", 21))
        lf = int(raw_params.get("ltf_fast_window", 8))
        ls = int(raw_params.get("ltf_slow_window", 24))
        if purpose in ("drawdown_repair", "cost_resilience"):
            target_tf = "H1" if tf == "M15" and "H1" in available_timeframes else tf
            _add(
                "lowdd_cleaner_htf",
                target_tf,
                {"htf_bar_ratio": hr, "htf_fast_bars": max(6, hf), "htf_slow_bars": max(20, hs + 4), "ltf_fast_window": min(16, lf + 4), "ltf_slow_window": min(40, ls + 8), "direction_mode": "long_only"},
                low_dd_risk,
                f"Drawdown/cost counterfactual guided by memory {mem_id} (DD {val_dd_s}): shift to {target_tf} with slower LTF filter and 0.30% risk to reduce whipsaw & spread drag.",
                "memory_guided_counterfactual",
            )
        else:
            _add(
                f"dir_{alt_dir}",
                tf,
                {"htf_bar_ratio": hr, "htf_fast_bars": hf, "htf_slow_bars": hs, "ltf_fast_window": lf, "ltf_slow_window": ls, "direction_mode": alt_dir},
                higher_rr_risk,
                f"Directional ablation guided by promising memory {mem_id} ({val_net_s}, DD {val_dd_s}): test {alt_dir} H4-aligned confluence targeting {target_weak}.",
                origin,
            )
            _add(
                f"smooth_{hf}_{min(30, hs + 5)}",
                tf,
                {"htf_bar_ratio": hr, "htf_fast_bars": max(6, hf - 2), "htf_slow_bars": min(30, hs + 3), "ltf_fast_window": min(14, lf + 2), "ltf_slow_window": min(36, ls + 6), "direction_mode": dir_mode},
                higher_rr_risk,
                f"Signal-stability refinement guided by memory {mem_id}: smoother HTF/LTF confluence windows with higher ATR TP multiplier targeting Holm/DSR.",
                origin,
            )

    elif sname == "trend_continuation":
        fw = int(raw_params.get("fast_window", 12))
        sw = int(raw_params.get("slow_window", 36))
        mw = int(raw_params.get("macro_window", 96))
        band = float(raw_params.get("pullback_atr_band", 0.50))
        if purpose == "drawdown_repair":
            _add(
                "lowdd_tight_pullback",
                tf,
                {"fast_window": fw, "slow_window": sw, "macro_window": min(140, mw + 24), "pullback_atr_band": max(0.25, round(band - 0.15, 2)), "direction_mode": "long_only"},
                low_dd_risk,
                f"Drawdown-control counterfactual guided by memory {mem_id} (DD {val_dd_s}): tighter pullback band + slower macro trend + 0.30% risk.",
                origin,
            )
        else:
            _add(
                f"dir_{alt_dir}",
                tf,
                {"fast_window": fw, "slow_window": sw, "macro_window": mw, "pullback_atr_band": band, "direction_mode": alt_dir},
                higher_rr_risk,
                f"Directional ablation guided by promising memory {mem_id} ({val_net_s}, DD {val_dd_s}): compare {alt_dir} pullback continuation against baseline.",
                origin,
            )
            _add(
                "tighter_band",
                tf,
                {"fast_window": max(8, fw - 2), "slow_window": max(24, sw - 4), "macro_window": min(144, mw + 16), "pullback_atr_band": max(0.30, round(band - 0.15, 2)), "direction_mode": dir_mode},
                higher_rr_risk,
                f"Entry-selectivity refinement guided by memory {mem_id}: stricter {max(0.30, round(band - 0.15, 2))} ATR pullback band with broader macro filter targeting {target_weak}.",
                origin,
            )
            if tf == "H4" and "G2_adequate_sample_size" in failed_gates and "H1" in available_timeframes:
                _add(
                    "sample_density_h1",
                    "H1",
                    {"fast_window": 12, "slow_window": 36, "macro_window": 108, "pullback_atr_band": 0.50, "direction_mode": dir_mode},
                    base_risk,
                    f"Sample-adequacy port guided by H4 memory {mem_id} (<30 trades): port long-only pullback continuation to H1 for >=30 independent trades.",
                    origin,
                )

    elif sname == "breakout_retest":
        rw = int(raw_params.get("range_window", 24))
        rb = int(raw_params.get("retest_window_bars", 6))
        tol = float(raw_params.get("retest_tolerance_atr", 0.35))
        if purpose in ("drawdown_repair", "cost_resilience"):
            target_tf = "H1" if tf == "M15" and "H1" in available_timeframes else tf
            _add(
                "lowdd_selective",
                target_tf,
                {"range_window": min(40, rw + 8), "retest_window_bars": max(4, rb - 1), "retest_tolerance_atr": max(0.20, round(tol - 0.10, 2)), "direction_mode": "long_only"},
                low_dd_risk,
                f"Drawdown-control counterfactual guided by memory {mem_id} (DD {val_dd_s}): stricter range_window={min(40, rw + 8)}, tol={max(0.20, round(tol - 0.10, 2))} ATR, 0.30% risk to bring DD below 5%.",
                "memory_guided_counterfactual",
            )
            _add(
                "lowdd_bi_cap25",
                target_tf,
                {"range_window": min(36, rw + 4), "retest_window_bars": rb, "retest_tolerance_atr": max(0.25, round(tol - 0.05, 2)), "direction_mode": "bidirectional"},
                {**low_dd_risk, "max_risk_per_trade_pct": 0.25},
                f"Risk-sizing drawdown test guided by memory {mem_id} (DD {val_dd_s}): preserve bidirectional structure at 0.25% per-trade risk to test <5% DD containment.",
                "memory_guided_counterfactual",
            )
        else:
            _add(
                f"dir_{alt_dir}",
                tf,
                {"range_window": rw, "retest_window_bars": rb, "retest_tolerance_atr": tol, "direction_mode": alt_dir},
                higher_rr_risk,
                f"Directional ablation guided by promising memory {mem_id} ({val_net_s}): test {alt_dir} breakout-retest targeting {target_weak}.",
                origin,
            )

    elif sname == "bidirectional_structure":
        rw = int(raw_params.get("rsi_window", 14))
        lmin = float(raw_params.get("long_rsi_min", 52.0))
        smax = float(raw_params.get("short_rsi_max", 48.0))
        if purpose == "drawdown_repair":
            _add(
                "lowdd_strict_rsi",
                tf,
                {"rsi_window": min(21, rw + 4), "long_rsi_min": min(60.0, lmin + 4.0), "short_rsi_max": max(40.0, smax - 4.0), "direction_mode": "long_only"},
                {**low_dd_risk, "max_risk_per_trade_pct": 0.25},
                f"Drawdown-control counterfactual guided by memory {mem_id} (DD {val_dd_s}): stricter RSI BOS filter + 0.25% per-trade risk cap.",
                "memory_guided_counterfactual",
            )
        else:
            _add(
                f"dir_{alt_dir}_rsi",
                tf,
                {"rsi_window": rw, "long_rsi_min": min(58.0, lmin + 3.0), "short_rsi_max": max(42.0, smax - 3.0), "direction_mode": alt_dir},
                higher_rr_risk,
                f"BOS selectivity refinement guided by memory {mem_id} ({val_net_s}): test {alt_dir} fractal BOS with tighter momentum confirmation.",
                origin,
            )

    elif sname == "ma_crossover":
        fw = int(raw_params.get("fast_window", 20))
        sw = int(raw_params.get("slow_window", 60))
        _add(
            f"dir_{alt_dir}_{fw}_{sw}",
            tf,
            {"fast_window": fw, "slow_window": sw, "direction_mode": alt_dir},
            low_dd_risk if purpose == "drawdown_repair" else higher_rr_risk,
            f"MA crossover refinement guided by memory {mem_id}: test {alt_dir} MA {fw}/{sw} targeting {target_weak}.",
            origin,
        )

    elif sname == "rsi_signal":
        w = int(raw_params.get("window", 14))
        os_v = float(raw_params.get("oversold", 28.0))
        ob_v = float(raw_params.get("overbought", 72.0))
        _add(
            f"dir_{alt_dir}_ext",
            tf,
            {"window": min(21, w + 4), "oversold": max(20.0, os_v - 3.0), "overbought": min(80.0, ob_v + 3.0), "exit_mid": 50.0, "direction_mode": alt_dir},
            low_dd_risk if purpose == "drawdown_repair" else base_risk,
            f"RSI threshold refinement guided by memory {mem_id}: stricter extreme thresholds ({max(20.0, os_v - 3.0)}/{min(80.0, ob_v + 3.0)}) targeting {target_weak}.",
            origin,
        )

    elif sname == "mean_reversion_zscore":
        w = int(raw_params.get("window", 24))
        ez = float(raw_params.get("entry_z", 1.8))
        xz = float(raw_params.get("exit_z", 0.2))
        if purpose != "drawdown_repair":
            _add(
                f"dir_{alt_dir}_z",
                tf,
                {"window": min(48, w + 12), "entry_z": min(2.6, round(ez + 0.3, 2)), "exit_z": xz, "direction_mode": alt_dir},
                low_dd_risk,
                f"Mean-reversion refinement guided by memory {mem_id}: stricter {min(2.6, round(ez + 0.3, 2))}-sigma entry and tighter risk.",
                origin,
            )

    return out


def build_prioritized_candidate_plan(
    *,
    storage: ResearchStorage,
    available_datasets: dict[str, dict[str, Any]],
    planned_count: int,
    strategy_scope: str | None = None,
    objective: str | None = None,
    allow_explicit_replication: bool = False,
    replication_reason: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build an adaptive, memory-driven, strictly non-duplicate XAUUSD candidate plan.

    Key V2.1.3 guarantees:
      1. Retrieves and analyzes eligible non-holdout historical research memory BEFORE planning.
      2. Generates bounded, validated follow-up hypotheses & counterfactuals directly addressing
         observed weaknesses (statistical reliability, drawdown >5%, cost stress, sample size).
      3. Actively avoids/deprioritizes persistently negative patterns (with explicit memory citations).
      4. Expands beyond the 20 static blueprints via controlled validated exploration.
      5. NEVER repeats identical already-evaluated configurations unless `allow_explicit_replication=True`
         with an explicit `replication_reason` (strictly logs every prevented duplicate).
      6. Stops early (returning fewer than `planned_count`, or `[]` if 0 remain) when no scientifically
         justified unseen hypotheses remain.
    """
    trial_store = TrialRegistryStore(storage)
    prior_events = trial_store.read_all()
    prior_eval_events = [e for e in prior_events if e.event_type == "actual_strategy_evaluation"]
    seen_fingerprints: set[str] = {
        e.canonical_experiment_fingerprint for e in prior_eval_events if e.canonical_experiment_fingerprint
    }
    seen_spec_ids: set[str] = {
        e.strategy_spec_id for e in prior_eval_events if e.strategy_spec_id
    }

    # Also scan persisted prior session candidate JSONs so crash/partial runs never repeat
    sessions_root = storage.resolve_safe_path(SESSIONS_DIR_REL)
    if sessions_root.is_dir():
        for cand_json in sessions_root.glob("*/candidates/*.json"):
            try:
                cdoc = json.loads(cand_json.read_text(encoding="utf-8"))
                if not isinstance(cdoc, dict):
                    continue
                if cdoc.get("canonical_fingerprint"):
                    seen_fingerprints.add(str(cdoc["canonical_fingerprint"]))
                if cdoc.get("blueprint_id"):
                    seen_spec_ids.add(str(cdoc["blueprint_id"]))
                if cdoc.get("strategy_name") and cdoc.get("timeframe") and isinstance(cdoc.get("params"), dict):
                    seen_fingerprints.add(
                        _canonical_candidate_fingerprint(
                            str(cdoc.get("symbol") or "XAUUSD"),
                            str(cdoc["timeframe"]),
                            str(cdoc["strategy_name"]),
                            cdoc["params"],
                            cdoc.get("risk_config") or {},
                        )
                    )
            except Exception:
                continue

    # Analyze eligible non-holdout historical research memory BEFORE planning
    mem_analysis = analyze_prior_research_memory(storage, symbol="XAUUSD")
    seen_fingerprints.update(mem_analysis["evaluated_fingerprints_from_memory"])
    seen_spec_ids.update(mem_analysis["evaluated_specs_from_memory"])

    avoided_pairs: set[tuple[str, str]] = {
        (p["strategy_name"], p["timeframe"]) for p in mem_analysis["avoided_patterns"]
    }
    available_tfs = set(available_datasets.keys())
    scope_low = (strategy_scope or "").strip().lower()

    def _matches_scope(tf: str, strategy_name: str) -> bool:
        if tf not in available_tfs or strategy_name not in ALL_APPROVED_RESEARCH_STRATEGIES:
            return False
        if "m15 only" in scope_low and tf != "M15":
            return False
        if "h1 only" in scope_low and tf != "H1":
            return False
        if "h4 only" in scope_low and tf != "H4":
            return False
        for known in ALL_APPROVED_RESEARCH_STRATEGIES:
            if f"{known} only" in scope_low and strategy_name != known:
                return False
        return True

    # Build tiered candidate pools:
    # Tier 1: Memory-guided refinements from promising near-threshold patterns (round-robin across families!)
    tier1_by_family: dict[str, list[dict[str, Any]]] = {}
    promising_sorted = sorted(
        mem_analysis["promising_patterns"],
        key=lambda r: (
            # Prefer near-threshold structures with positive 1.5x cost survival & low DD rather than blindly chasing max profit
            1 if (r.get("val_1_5x_net_usd") is not None and r["val_1_5x_net_usd"] > 0) else 0,
            1 if (r.get("val_max_dd_pct") is not None and r["val_max_dd_pct"] < 4.5) else 0,
            float(r["val_net_usd"]) if r.get("val_net_usd") is not None else 0.0,
        ),
        reverse=True,
    )
    for seed in promising_sorted:
        refs = _generate_refinements_for_seed(seed, available_timeframes=available_tfs, purpose="promising_refinement")
        fam_key = f"{seed['strategy_name']}:{seed['timeframe']}"
        tier1_by_family.setdefault(fam_key, []).extend(refs)

    tier1_interleaved: list[dict[str, Any]] = []
    if tier1_by_family:
        fam_order = list(tier1_by_family.keys())
        max_len = max(len(v) for v in tier1_by_family.values())
        for idx in range(max_len):
            for fk in fam_order:
                if idx < len(tier1_by_family[fk]):
                    tier1_interleaved.append(tier1_by_family[fk][idx])

    # Tier 2: Memory-guided counterfactuals targeting observed drawdown (>5%) & cost-stress (G4/M15) weaknesses
    tier2_counterfactuals: list[dict[str, Any]] = []
    for dd_seed in mem_analysis["drawdown_problems"]:
        if (dd_seed["strategy_name"], dd_seed["timeframe"]) in avoided_pairs:
            # Skip DD counterfactuals on deeply negative losing families with zero positive evidence
            if dd_seed.get("val_net_usd") is not None and dd_seed["val_net_usd"] <= -300.0:
                continue
        tier2_counterfactuals.extend(
            _generate_refinements_for_seed(dd_seed, available_timeframes=available_tfs, purpose="drawdown_repair")
        )
    for cost_seed in mem_analysis["cost_sensitivity_issues"]:
        if (cost_seed["strategy_name"], cost_seed["timeframe"]) in avoided_pairs and (
            cost_seed.get("val_net_usd") is not None and cost_seed["val_net_usd"] <= -300.0
        ):
            continue
        tier2_counterfactuals.extend(
            _generate_refinements_for_seed(cost_seed, available_timeframes=available_tfs, purpose="cost_resilience")
        )

    # Tier 3: Unseen baseline blueprints (deprioritizing M15 if M15 cost-fragility was observed; excluding avoided negative patterns)
    tier3_non_m15: list[dict[str, Any]] = []
    tier3_m15: list[dict[str, Any]] = []
    for bp in XAUUSD_RESEARCH_CANDIDATE_BLUEPRINT:
        bp_item = {
            **bp,
            "hypothesis_origin": "unseen_baseline_blueprint",
            "target_weakness": "diversified_baseline_coverage",
            "parent_memory_ids": [],
        }
        if bp["timeframe"] == "M15" and mem_analysis["m15_cost_fragility_detected"]:
            bp_item["parent_memory_ids"] = list(mem_analysis["m15_cost_memory_ids"][:2])
            bp_item["rationale"] = (
                f"{bp['rationale']} (Deprioritized behind H1/H4 due to prior M15 cost-stress fragility observed in memory.)"
            )
            tier3_m15.append(bp_item)
        else:
            tier3_non_m15.append(bp_item)
    tier3_baselines = tier3_non_m15 + tier3_m15

    # Tier 4: Controlled exploration beyond the 20 static blueprints
    tier4_exploration: list[dict[str, Any]] = [
        {
            **ex,
            "family": STRATEGY_FAMILY_LABELS.get(ex["strategy_name"], ex["strategy_name"]),
            "hypothesis_origin": "bounded_parameter_exploration",
            "parent_memory_ids": [p["memory_entry_id"] for p in mem_analysis["promising_patterns"][:2]]
            if mem_analysis["promising_patterns"]
            else [],
        }
        for ex in CONTROLLED_ADAPTIVE_EXPLORATION_CATALOG
    ]

    # Assemble candidate stream in principled evidence-backed priority order:
    # When eligible memory exists, interleave first-pass promising refinements + drawdown/cost counterfactuals
    # so every adaptive session advances BOTH promising near-threshold structures AND concrete DD/cost repairs!
    if mem_analysis["eligible_memory_records_analyzed"] > 0:
        first_pass_cap = min(len(tier1_by_family), max(3, int(planned_count) // 2))
        tier1_primary = tier1_interleaved[:first_pass_cap]
        tier1_secondary = tier1_interleaved[first_pass_cap:]
        ordered_pool = tier1_primary + tier2_counterfactuals + tier1_secondary + tier3_baselines + tier4_exploration
    else:
        ordered_pool = tier3_baselines + tier4_exploration

    duplicates_prevented: list[dict[str, Any]] = []
    seen_dup_fps: set[str] = set()
    avoided_skipped: list[dict[str, Any]] = []
    selected_raw: list[dict[str, Any]] = []
    plan_fps: set[str] = set()
    plan_specs: set[str] = set()
    target_cap = max(1, int(planned_count))

    for item in ordered_pool:
        tf = str(item["timeframe"]).upper()
        sname = str(item["strategy_name"]).lower()
        if not _matches_scope(tf, sname):
            continue

        # Validate strategy parameters strictly against the actual causal strategy class
        try:
            norm_params = _normalize_validated_params(sname, dict(item["params"]))
        except Exception:
            continue
        norm_risk = _normalize_risk_dict(dict(item.get("risk") or {}))
        raw_fp = _raw_candidate_fingerprint("XAUUSD", tf, sname, dict(item["params"]), dict(item.get("risk") or {}))
        canon_fp = _canonical_candidate_fingerprint("XAUUSD", tf, sname, norm_params, norm_risk)
        bp_id = str(item["blueprint_id"])

        # Deduplicate strictly against previously evaluated configs across the full eligible pool
        already_evaluated = (
            canon_fp in seen_fingerprints
            or raw_fp in seen_fingerprints
            or bp_id in seen_spec_ids
        )
        if already_evaluated:
            if not (allow_explicit_replication and replication_reason):
                if canon_fp not in seen_dup_fps:
                    seen_dup_fps.add(canon_fp)
                    duplicates_prevented.append(
                        {
                            "blueprint_id": bp_id,
                            "strategy_name": sname,
                            "timeframe": tf,
                            "canonical_fingerprint": canon_fp,
                            "reason": "previously_evaluated_identical_configuration",
                        }
                    )
                continue

        if len(selected_raw) >= target_cap:
            # Continue auditing remaining catalog items solely for transparent duplicates_prevented accounting
            continue

        if canon_fp in plan_fps or bp_id in plan_specs:
            continue

        # Avoid persistently negative losing patterns for baseline/generic exploration (counterfactuals explicitly targeting DD/cost are handled above)
        if (sname, tf) in avoided_pairs and item.get("hypothesis_origin") in (
            "unseen_baseline_blueprint",
            "bounded_parameter_exploration",
        ):
            avoided_skipped.append(
                {
                    "blueprint_id": bp_id,
                    "strategy_name": sname,
                    "timeframe": tf,
                    "reason": f"Avoided based on prior negative {sname} {tf} memory findings.",
                }
            )
            continue

        plan_fps.add(canon_fp)
        plan_specs.add(bp_id)
        selected_raw.append(
            {
                **item,
                "timeframe": tf,
                "strategy_name": sname,
                "params": norm_params,
                "risk": norm_risk,
                "canonical_fingerprint": canon_fp,
                "previously_evaluated": already_evaluated,
                "explicit_replication_reason": replication_reason if already_evaluated else None,
            }
        )

    candidates: list[dict[str, Any]] = []
    for idx, bp in enumerate(selected_raw, start=1):
        ds = available_datasets[bp["timeframe"]]
        # Make blueprint_id unique and clean for adaptive variants, and keep candidate_id compact (Windows MAX_PATH safe!)
        spec_id = bp["blueprint_id"]
        if bp["hypothesis_origin"] in ("memory_guided_refinement", "memory_guided_counterfactual"):
            spec_id = f"{bp['blueprint_id']}_{bp['canonical_fingerprint'][:6]}"
        short_strat = bp["strategy_name"][:10]
        compact_cid = f"cand-{idx:02d}-{short_strat}-{bp['timeframe'].lower()}-{bp['canonical_fingerprint'][:8]}"
        candidates.append(
            {
                "candidate_id": compact_cid,
                "index": idx,
                "blueprint_id": spec_id,
                "family": bp.get("family") or STRATEGY_FAMILY_LABELS.get(bp["strategy_name"], bp["strategy_name"]),
                "symbol": "XAUUSD",
                "timeframe": bp["timeframe"],
                "strategy_name": bp["strategy_name"],
                "params": dict(bp["params"]),
                "risk": dict(bp["risk"]),
                "rationale": bp["rationale"],
                "hypothesis_origin": bp["hypothesis_origin"],
                "target_weakness": bp.get("target_weakness") or "diversified_baseline_coverage",
                "parent_memory_ids": list(bp.get("parent_memory_ids") or []),
                "dataset_path": ds["dataset_path"],
                "dataset_filename": ds["filename"],
                "dataset_sha256": ds["sha256"],
                "canonical_fingerprint": bp["canonical_fingerprint"],
                "previously_evaluated": bool(bp["previously_evaluated"]),
                "explicit_replication_reason": bp.get("explicit_replication_reason"),
                "status": "queued",
                "job_id": None,
                "result_path": None,
                "qualification_status": None,
                "validation_net_usd": None,
                "validation_trades": None,
                "backtests_executed": 0,
            }
        )

    referenced_memory_ids = sorted(
        {mid for c in candidates for mid in (c.get("parent_memory_ids") or [])}
        | {mid for ap in mem_analysis["avoided_patterns"] for mid in (ap.get("memory_entry_ids") or [])}
    )

    clean_objective_in = (objective or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    prior_context = {
        "adaptive_planner_version": "v2.1.3-memory-guided-v1",
        "objective_passed_to_planner": bool(clean_objective_in),
        "objective_char_count": len(clean_objective_in),
        "objective_interpretation_note": (
            "Research objective is recorded verbatim in manifest, session state, and report. "
            "Local Deterministic mode plans candidates via structured scope filters and eligible historical "
            "research memory (it does not interpret unrestricted natural-language prose like an LLM)."
        ),
        "prior_trial_events_total": len(prior_events),
        "prior_unique_eval_fingerprints": len(seen_fingerprints),
        "prior_eligible_xauusd_memory_records": mem_analysis["eligible_memory_records_analyzed"],
        "holdout_memory_records_excluded": mem_analysis["holdout_records_excluded"],
        "quarantined_memory_records_excluded": mem_analysis["quarantined_or_ineligible_excluded"],
        "memory_ids_referenced": referenced_memory_ids,
        "previous_findings_utilized": {
            "eligible_memory_records_analyzed": mem_analysis["eligible_memory_records_analyzed"],
            "promising_patterns_count": len(mem_analysis["promising_patterns"]),
            "drawdown_problems_count": len(mem_analysis["drawdown_problems"]),
            "cost_sensitivity_issues_count": len(mem_analysis["cost_sensitivity_issues"]),
            "statistical_weaknesses_count": len(mem_analysis["statistical_weaknesses"]),
            "rejected_patterns_count": len(mem_analysis["rejected_patterns"]),
            "findings": [
                {
                    "memory_entry_id": f["memory_entry_id"],
                    "strategy_name": f["strategy_name"],
                    "timeframe": f["timeframe"],
                    "classification": f["classification"],
                    "val_net_usd": f["val_net_usd"],
                    "val_1_5x_net_usd": f["val_1_5x_net_usd"],
                    "val_max_dd_pct": f["val_max_dd_pct"],
                    "val_trades": f["val_trades"],
                    "failed_gates": f["failed_gates"],
                    "summary": f["summary"],
                }
                for f in mem_analysis["findings_utilized"][:25]
            ],
        },
        "avoided_patterns": mem_analysis["avoided_patterns"],
        "avoided_candidates_skipped": avoided_skipped,
        "duplicates_prevented": {
            "count": len(duplicates_prevented),
            "prevented": duplicates_prevented,
        },
        "unseen_candidates_selected": sum(1 for c in candidates if not c["previously_evaluated"]),
        "memory_guided_candidates_selected": sum(
            1 for c in candidates if c["hypothesis_origin"] in ("memory_guided_refinement", "memory_guided_counterfactual")
        ),
        "exploration_beyond_20_blueprints_selected": sum(
            1
            for c in candidates
            if c["hypothesis_origin"] in ("memory_guided_refinement", "memory_guided_counterfactual", "bounded_parameter_exploration")
        ),
        "recheck_candidates_selected": sum(1 for c in candidates if c["previously_evaluated"]),
        "requested_planned_count": int(planned_count),
        "stopped_early_no_more_justified_hypotheses": bool(len(candidates) < int(planned_count)),
    }
    return candidates, prior_context


class ResearchSessionStore:
    """Durable, locked, atomic persistence for V2.1.3 dashboard-driven research sessions & detailed reports."""

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()

    def session_dir_rel(self, session_id: str) -> Path:
        return SESSIONS_DIR_REL / session_id

    def session_file_rel(self, session_id: str) -> Path:
        return self.session_dir_rel(session_id) / "session.json"

    def manifest_file_rel(self, session_id: str) -> Path:
        return self.session_dir_rel(session_id) / "manifest.json"

    def report_json_rel(self, session_id: str) -> Path:
        return self.session_dir_rel(session_id) / "report.json"

    def report_md_rel(self, session_id: str) -> Path:
        return self.session_dir_rel(session_id) / "report.md"

    def candidate_file_rel(self, session_id: str, candidate_id: str) -> Path:
        return self.session_dir_rel(session_id) / "candidates" / f"{candidate_id}.json"

    @contextmanager
    def _session_lock(self, session_id: str, timeout_seconds: float = 10.0) -> Iterator[None]:
        lock_path = self.storage.resolve_safe_path(self.session_dir_rel(session_id) / ".session.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("utf-8"))
                    os.fsync(fd)
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    if (time.time() - lock_path.stat().st_mtime) >= 20.0:
                        lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise TimeoutError(f"Timed out acquiring research session lock for [{session_id}].")
        try:
            yield
        finally:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def load_index(self) -> dict[str, Any]:
        res = self.storage.read_json_safe(SESSIONS_INDEX_REL)
        if res["ok"] and isinstance(res["data"], dict):
            return res["data"]
        return {
            "schema_version": V213_RESEARCH_SESSION_SCHEMA,
            "active_session_id": None,
            "sessions": [],
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def save_index(self, index: dict[str, Any]) -> dict[str, Any]:
        index["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(SESSIONS_INDEX_REL, index, overwrite=True)
        return index

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        res = self.storage.read_json_safe(self.session_file_rel(session_id))
        if res["ok"] and isinstance(res["data"], dict):
            return res["data"]
        return None

    def _write_session_and_index_unlocked(self, session: dict[str, Any]) -> dict[str, Any]:
        sid = str(session["session_id"])
        session["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.session_file_rel(sid), session, overwrite=True)

        # Keep compact summary index synchronized atomically
        idx = self.load_index()
        sessions = [s for s in (idx.get("sessions") or []) if s.get("session_id") != sid]
        summary = {
            "session_id": sid,
            "objective": session.get("objective"),
            "preset": session.get("preset"),
            "target_duration_minutes": session.get("target_duration_minutes"),
            "provider": session.get("provider"),
            "state": session.get("state"),
            "current_stage": session.get("current_stage"),
            "completed_evaluations": int(session.get("completed_evaluations") or 0),
            "planned_evaluations": int(session.get("planned_evaluations") or 0),
            "completed_backtests": int(session.get("completed_backtests") or 0),
            "qualified_count": int(session.get("qualified_count") or 0),
            "rejected_count": int(session.get("rejected_count") or 0),
            "inconclusive_count": int(session.get("inconclusive_count") or 0),
            "started_at_utc": session.get("started_at_utc"),
            "ended_at_utc": session.get("ended_at_utc"),
            "report_available": bool(session.get("report_available")),
            "outcome_summary": session.get("outcome_summary"),
            "failure_reason": session.get("failure_reason"),
            "updated_at_utc": session["updated_at_utc"],
        }
        sessions.append(summary)
        idx["sessions"] = sessions[-50:]
        if session.get("state") in ("QUEUED", "RUNNING", "PAUSED", "REVIEWING"):
            idx["active_session_id"] = sid
        elif idx.get("active_session_id") == sid:
            idx["active_session_id"] = None
        self.save_index(idx)
        return session

    def save_session(self, session: dict[str, Any]) -> dict[str, Any]:
        sid = str(session["session_id"])
        with self._session_lock(sid):
            return self._write_session_and_index_unlocked(session)

    def patch_session_worker_metadata(
        self,
        session_id: str,
        *,
        worker_pid: int | None = None,
        launcher_pid: int | None = None,
        worker_heartbeat_utc: str | None = None,
        latest_activity_if_queued: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically patch worker PID/heartbeat metadata onto the latest on-disk session.json.

        NEVER overwrites `candidates`, `state`, `completed_evaluations`, or `completed_backtests`,
        completely eliminating the V2.1.2 stale in-memory session overwrite race.
        """
        with self._session_lock(session_id):
            current = self.load_session(session_id)
            if current is None:
                return None
            if worker_pid is not None:
                current["worker_pid"] = int(worker_pid)
            if launcher_pid is not None:
                current["launcher_pid"] = int(launcher_pid)
            if worker_heartbeat_utc is not None:
                current["worker_heartbeat_utc"] = worker_heartbeat_utc
            if (
                latest_activity_if_queued is not None
                and current.get("state") == "QUEUED"
                and int(current.get("completed_evaluations") or 0) == 0
            ):
                current["latest_activity"] = latest_activity_if_queued
            return self._write_session_and_index_unlocked(current)

    def get_active_session(self) -> dict[str, Any] | None:
        idx = self.load_index()
        aid = idx.get("active_session_id")
        if aid:
            sess = self.load_session(str(aid))
            if sess and sess.get("state") in ("QUEUED", "RUNNING", "PAUSED", "REVIEWING"):
                return sess
        return None

    def load_report(self, session_id: str) -> dict[str, Any] | None:
        res = self.storage.read_json_safe(self.report_json_rel(session_id))
        if res["ok"] and isinstance(res["data"], dict):
            return res["data"]
        return None

    def list_session_summaries(self, limit: int = 25) -> list[dict[str, Any]]:
        idx = self.load_index()
        items = list(idx.get("sessions") or [])
        items.reverse()
        return items[:limit]


def _extract_trade_dicts(res: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tr in res.trades:
        holding_sec = None
        try:
            t0 = datetime.fromisoformat(str(tr.entry_time_utc).replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(str(tr.exit_time_utc).replace("Z", "+00:00"))
            holding_sec = max(0.0, (t1 - t0).total_seconds())
        except Exception:
            pass
        out.append(
            {
                "trade_id": tr.trade_id,
                "side": tr.direction,
                "net_pnl": float(tr.net_pnl_usd),
                "gross_pnl": float(tr.gross_pnl_usd),
                "holding_seconds": holding_sec,
            }
        )
    return out


def _safe_float(v: Any, ndigits: int = 4) -> float | None:
    if v is None:
        return None
    try:
        fv = float(v)
        if not math.isfinite(fv):
            return None
        return round(fv, ndigits)
    except Exception:
        return None


def evaluate_single_xauusd_candidate(
    *,
    storage: ResearchStorage,
    session_id: str,
    candidate: dict[str, Any],
    cumulative_n_trials_before: int,
    deadline_check: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Execute one genuine deterministic historical evaluation (train + val 1.0x/1.5x/2.0x + benchmarks + stats).

    Physically slices out all bars >= `2026-09-28T00:00:00Z` BEFORE running any indicator or backtest.
    Records the trial idempotently so crash/restart recovery never double-counts.
    """
    t0_wall = time.perf_counter()
    ds_path = storage.resolve_safe_path(Path(candidate["dataset_path"]))
    if not ds_path.is_file():
        raise FileNotFoundError(f"Approved historical dataset missing: {candidate['dataset_path']}")

    actual_sha = storage.compute_sha256(ds_path)
    if candidate.get("dataset_sha256") and actual_sha != candidate["dataset_sha256"]:
        raise RuntimeError(
            f"Dataset SHA-256 mismatch for {candidate['dataset_filename']}: "
            f"expected {candidate['dataset_sha256'][:12]}, observed {actual_sha[:12]}."
        )

    df_full = pd.read_parquet(ds_path)
    eligible_df, train_df, val_df, _holdout_df, eval_manifest = build_evaluation_manifest_and_slice(
        df_full,
        symbol=candidate["symbol"],
        timeframe=candidate["timeframe"],
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        storage=storage,
        dataset_id=candidate["dataset_filename"],
        dataset_sha256=actual_sha,
        end_utc=SEALED_HOLDOUT_CUTOFF_UTC,
        unlock_final_holdout=False,
        fail_on_holdout_exposure_overlap=False,
    )
    if train_df is None or val_df is None or len(train_df) < 50 or len(val_df) < 30:
        raise ValueError(
            f"Insufficient pre-exposure bars in {candidate['dataset_filename']} "
            f"(train={0 if train_df is None else len(train_df)}, val={0 if val_df is None else len(val_df)})."
        )

    # Strict holdout guarantee: verify ZERO rows >= 2026-09-28T00:00:00Z exist in train_df or val_df
    cutoff_ts = pd.Timestamp(SEALED_HOLDOUT_CUTOFF_UTC)
    assert pd.to_datetime(train_df["timestamp_utc"], utc=True).max() < cutoff_ts
    assert pd.to_datetime(val_df["timestamp_utc"], utc=True).max() < cutoff_ts

    spec = get_instrument_spec(candidate["symbol"])
    tester = DeterministicBacktester(instrument_spec=spec)
    strategy = create_research_strategy(candidate["strategy_name"], candidate["params"])

    risk_params = candidate.get("risk") or {}
    initial_equity = 10000.0
    risk_cfg = RiskConfig(
        initial_equity=initial_equity,
        sizing_mode="risk_fraction",
        fixed_lots=0.01,
        max_risk_per_trade_pct=min(1.0, float(risk_params.get("max_risk_per_trade_pct", 0.5))),
        max_position_lots=0.25,
        atr_period=14,
        stop_loss_atr_mult=float(risk_params.get("stop_loss_atr_mult", 2.0)),
        take_profit_atr_mult=float(risk_params.get("take_profit_atr_mult", 3.0)),
        max_drawdown_halt_pct=float(risk_params.get("max_drawdown_halt_pct", 12.0)),
    )

    def _cost_model(mult: float) -> CostModel:
        return CostModel(
            spread_mode="bar_spread",
            spread_multiplier=mult,
            slippage_points=float(spec.default_slippage_points) * mult,
            commission_per_lot_round_turn=float(spec.commission_per_lot_round_turn) * mult,
        )

    base_train_cfg = BacktestConfig(
        symbol=candidate["symbol"],
        timeframe=candidate["timeframe"],
        strategy_name=candidate["strategy_name"],
        strategy_params=candidate["params"],
        cost_model=_cost_model(1.0),
        risk_config=risk_cfg,
        random_seed=42,
        split_label="training_pre_exposure",
    )
    base_val_cfg = BacktestConfig(
        symbol=candidate["symbol"],
        timeframe=candidate["timeframe"],
        strategy_name=candidate["strategy_name"],
        strategy_params=candidate["params"],
        cost_model=_cost_model(1.0),
        risk_config=risk_cfg,
        random_seed=42,
        split_label="validation_pre_exposure_1_0x",
    )
    stress_15_cfg = BacktestConfig(
        symbol=candidate["symbol"],
        timeframe=candidate["timeframe"],
        strategy_name=candidate["strategy_name"],
        strategy_params=candidate["params"],
        cost_model=_cost_model(1.5),
        risk_config=risk_cfg,
        random_seed=42,
        split_label="validation_pre_exposure_1_5x",
    )
    stress_20_cfg = BacktestConfig(
        symbol=candidate["symbol"],
        timeframe=candidate["timeframe"],
        strategy_name=candidate["strategy_name"],
        strategy_params=candidate["params"],
        cost_model=_cost_model(2.0),
        risk_config=risk_cfg,
        random_seed=42,
        split_label="validation_pre_exposure_2_0x",
    )

    # Execute 4 genuine deterministic backtests (Train 1.0x, Val 1.0x, Val 1.5x, Val 2.0x)
    train_res = tester.run(train_df, base_train_cfg, strategy=strategy, deadline_check=deadline_check)
    val_10_res = tester.run(val_df, base_val_cfg, strategy=strategy, deadline_check=deadline_check)
    val_15_res = tester.run(val_df, stress_15_cfg, strategy=strategy, deadline_check=deadline_check)
    val_20_res = tester.run(val_df, stress_20_cfg, strategy=strategy, deadline_check=deadline_check)

    # Benchmark-relative evaluation on validation partition under identical costs
    benchmark_eval = evaluate_benchmark_relative(
        df=val_df,
        strategy_result=val_10_res,
        base_config=base_val_cfg,
        include_passive_short=True,
    )

    # Record genuine strategy evaluation idempotently in immutable cumulative trial registry
    trial_store = TrialRegistryStore(storage)
    trial_ev, _created = trial_store.record_evaluation_idempotent(
        symbol=candidate["symbol"],
        timeframe=candidate["timeframe"],
        evaluation_protocol=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
        strategy_spec_id=candidate["blueprint_id"],
        canonical_experiment_fingerprint=candidate["canonical_fingerprint"],
        experiment_id=session_id,
        dataset_sha256=actual_sha,
        touches_validation=True,
        touches_protected_holdout=False,
        notes=(
            f"V2.1.3 adaptive evaluation ({candidate['strategy_name']} {candidate['timeframe']}, "
            f"origin={candidate.get('hypothesis_origin', 'baseline')})"
        ),
    )

    val_trades_dicts = _extract_trade_dicts(val_10_res)
    val_trade_pnls = [t["net_pnl"] for t in val_trades_dicts]
    val_trade_returns = [p / initial_equity for p in val_trade_pnls]

    total_costs_val_10 = round(
        val_10_res.metrics.total_commission_usd
        + val_10_res.metrics.total_spread_cost_usd
        + val_10_res.metrics.total_slippage_cost_usd,
        2,
    )
    cand_evidence = evaluate_candidate_evidence(
        strategy_version=candidate["blueprint_id"],
        trades=val_trades_dicts,
        initial_equity=initial_equity,
        max_drawdown_pct=float(val_10_res.metrics.max_drawdown_pct),
        total_costs_usd=total_costs_val_10,
        validation_net_1_0x_usd=round(float(val_10_res.metrics.net_profit), 2),
        validation_net_1_5x_usd=round(float(val_15_res.metrics.net_profit), 2),
        trial_count=max(1, cumulative_n_trials_before + 1),
        holdout_touched=False,
    )
    bootstrap = moving_block_bootstrap_mean_ci(
        val_trade_pnls,
        block_len=FROZEN_RC3_QUALIFICATION_THRESHOLDS["block_bootstrap_block_len"],
        resamples=FROZEN_RC3_QUALIFICATION_THRESHOLDS["block_bootstrap_resamples"],
        seed=42,
        min_trades=10,
    )

    prelim_holm = compute_holm_adjusted_tests(
        {candidate["candidate_id"]: val_trade_returns},
        alpha=FROZEN_RC3_QUALIFICATION_THRESHOLDS["holm_bonferroni_alpha"],
        min_observations=FROZEN_RC3_QUALIFICATION_THRESHOLDS["min_closed_trades_validation"],
    )
    holm_row = prelim_holm["results"][0] if prelim_holm.get("results") else {}

    non_ann_sharpe = None
    if len(val_trade_returns) >= 2:
        arr = np.asarray(val_trade_returns, dtype=np.float64)
        std_r = float(np.std(arr, ddof=1))
        if math.isfinite(std_r) and std_r > 1e-12:
            non_ann_sharpe = round(float(np.mean(arr)) / std_r, 6)

    passive_long_block = (benchmark_eval.get("benchmarks") or {}).get("passive_long") or {}
    passive_long_net = float(passive_long_block.get("net_profit_usd", 0.0))
    exp_matched_block = (benchmark_eval.get("comparisons") or {}).get("exposure_matched_vs_passive_long") or {}
    exposure_scaled_net = float(
        exp_matched_block["exposure_matched_benchmark_net_usd"]
        if exp_matched_block.get("exposure_matched_benchmark_net_usd") is not None
        else passive_long_net
    )
    val_net_10 = round(float(val_10_res.metrics.net_profit), 2)
    val_net_15 = round(float(val_15_res.metrics.net_profit), 2)
    val_net_20 = round(float(val_20_res.metrics.net_profit), 2)
    benchmark_gate_passed = bool(val_net_10 > 0.0 and val_net_10 >= exposure_scaled_net)

    prelim_qual = classify_strategy_qualification(
        train_trades=int(train_res.metrics.trade_count),
        val_trades=int(val_10_res.metrics.trade_count),
        val_net_usd=val_net_10,
        val_1_5x_stressed_net_usd=val_net_15,
        train_dd_pct=float(train_res.metrics.max_drawdown_pct),
        val_dd_pct=float(val_10_res.metrics.max_drawdown_pct),
        holm_reject_null=bool(holm_row.get("reject_null", False)),
        boot_ci95_low=bootstrap.get("ci95_low"),
        dsr_probability=None,
        protective_stop_enabled=True,
        risk_per_trade_pct=risk_cfg.max_risk_per_trade_pct,
        benchmark_gate_passed=benchmark_gate_passed,
    )

    train_start = pd.Timestamp(train_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat()
    train_end = pd.Timestamp(train_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat()
    val_start = pd.Timestamp(val_df["timestamp_utc"].iloc[0]).tz_convert("UTC").isoformat()
    val_end = pd.Timestamp(val_df["timestamp_utc"].iloc[-1]).tz_convert("UTC").isoformat()

    duration_s = round(time.perf_counter() - t0_wall, 3)

    return {
        "schema_version": V213_RESEARCH_SESSION_SCHEMA,
        "session_id": session_id,
        "candidate_id": candidate["candidate_id"],
        "blueprint_id": candidate["blueprint_id"],
        "family": candidate["family"],
        "symbol": candidate["symbol"],
        "timeframe": candidate["timeframe"],
        "strategy_name": candidate["strategy_name"],
        "params": dict(strategy.params),
        "risk_config": {
            "initial_equity": initial_equity,
            "sizing_mode": risk_cfg.sizing_mode,
            "max_risk_per_trade_pct": risk_cfg.max_risk_per_trade_pct,
            "stop_loss_atr_mult": risk_cfg.stop_loss_atr_mult,
            "take_profit_atr_mult": risk_cfg.take_profit_atr_mult,
            "max_drawdown_halt_pct": risk_cfg.max_drawdown_halt_pct,
        },
        "rationale": candidate["rationale"],
        "hypothesis_origin": candidate.get("hypothesis_origin", "unseen_baseline_blueprint"),
        "target_weakness": candidate.get("target_weakness", "diversified_baseline_coverage"),
        "parent_memory_ids": list(candidate.get("parent_memory_ids") or []),
        "canonical_fingerprint": candidate["canonical_fingerprint"],
        "trial_event_id": trial_ev.trial_event_id,
        "dataset": {
            "filename": candidate["dataset_filename"],
            "path": candidate["dataset_path"],
            "sha256": actual_sha,
            "exclusive_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
            "holdout_rows_accessed": 0,
            "manifest_fingerprint": eval_manifest.get("evaluation_manifest_fingerprint"),
            "training_period": {"start_utc": train_start, "end_utc": train_end, "bars": int(len(train_df))},
            "validation_period": {"start_utc": val_start, "end_utc": val_end, "bars": int(len(val_df))},
        },
        "backtests_executed": 4,
        "training_metrics": {
            "trade_count": int(train_res.metrics.trade_count),
            "net_profit_usd": round(float(train_res.metrics.net_profit), 2),
            "win_rate_pct": _safe_float(train_res.metrics.win_rate_pct, 2),
            "profit_factor": _safe_float(train_res.metrics.profit_factor, 4),
            "expectancy_usd": _safe_float(train_res.metrics.expectancy_usd, 4),
            "max_drawdown_pct": round(float(train_res.metrics.max_drawdown_pct), 4),
            "drawdown_halted": bool(train_res.metrics.max_drawdown_pct >= risk_cfg.max_drawdown_halt_pct),
        },
        "validation_metrics": {
            "trade_count": int(val_10_res.metrics.trade_count),
            "net_profit_usd": val_net_10,
            "total_return_pct": _safe_float(val_10_res.metrics.total_return_pct, 4),
            "win_rate_pct": cand_evidence["win_rate_pct"],
            "profit_factor": cand_evidence["profit_factor"],
            "expectancy_usd": cand_evidence["net_expectancy_per_trade_usd"],
            "max_drawdown_pct": round(float(val_10_res.metrics.max_drawdown_pct), 4),
            "sharpe_ratio": cand_evidence["sharpe_ratio"],
            "non_annualized_trade_sharpe": non_ann_sharpe,
            "total_costs_usd": total_costs_val_10,
            "exposure_pct": _safe_float(val_10_res.metrics.exposure_pct, 2),
            "drawdown_halted": bool(val_10_res.metrics.max_drawdown_pct >= risk_cfg.max_drawdown_halt_pct),
            "exceeds_5pct_demo_halt": bool(val_10_res.metrics.max_drawdown_pct >= 5.0),
        },
        "cost_stress": {
            "1_0x_net_usd": val_net_10,
            "1_0x_dd_pct": round(float(val_10_res.metrics.max_drawdown_pct), 4),
            "1_5x_net_usd": val_net_15,
            "1_5x_dd_pct": round(float(val_15_res.metrics.max_drawdown_pct), 4),
            "1_5x_trades": int(val_15_res.metrics.trade_count),
            "2_0x_net_usd": val_net_20,
            "2_0x_dd_pct": round(float(val_20_res.metrics.max_drawdown_pct), 4),
            "2_0x_trades": int(val_20_res.metrics.trade_count),
            "survives_1_5x": bool(val_net_15 > 0.0),
            "survives_2_0x": bool(val_net_20 > 0.0),
        },
        "benchmark_comparison": {
            "passive_long_net_usd": round(passive_long_net, 2),
            "passive_long_dd_pct": passive_long_block.get("max_drawdown_pct"),
            "cash_net_usd": 0.0,
            "exposure_matched_net_usd": round(exposure_scaled_net, 2),
            "excess_vs_passive_long_usd": round(val_net_10 - passive_long_net, 2),
            "excess_vs_exposure_matched_usd": round(val_net_10 - exposure_scaled_net, 2),
            "benchmark_gate_passed": benchmark_gate_passed,
        },
        "statistical_validation": {
            "moving_block_bootstrap": bootstrap,
            "preliminary_holm": holm_row,
            "session_holm": None,
            "session_dsr": None,
            "validation_trade_returns": val_trade_returns,
        },
        "qualification": prelim_qual,
        "duration_seconds": duration_s,
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def _human_rejection_reasons(failed_gates: list[str], cand_result: dict[str, Any]) -> list[str]:
    vm = cand_result["validation_metrics"]
    tm = cand_result["training_metrics"]
    cs = cand_result["cost_stress"]
    bm = cand_result["benchmark_comparison"]
    mapping = {
        "G1_positive_oos_expectancy": f"Negative or zero out-of-sample validation net profit (${vm['net_profit_usd']:+.2f}).",
        "G2_adequate_sample_size": f"Insufficient closed trades (train={tm['trade_count']}, validation={vm['trade_count']}; requires >=30 in both).",
        "G3_acceptable_risk_drawdown": f"Drawdown breached 15% limit (train={tm['max_drawdown_pct']:.2f}%, val={vm['max_drawdown_pct']:.2f}%).",
        "G4_cost_stress_resilience": f"Failed 1.5x execution-aware cost stress (val 1.5x net=${cs['1_5x_net_usd']:+.2f}).",
        "G5_benchmark_comparison": f"Underperformed passive/exposure-matched benchmark (excess=${bm['excess_vs_exposure_matched_usd']:+.2f}).",
        "G6_statistical_reliability": "Did not pass combined Holm-Bonferroni (p<0.05), bootstrap 95% CI > 0, and Deflated Sharpe Ratio (>=0.95).",
        "G9_no_prohibited_risk_config": "Risk sizing or mandatory protective stop rule failed.",
    }
    reasons = [mapping.get(g, g) for g in failed_gates]
    if vm.get("exceeds_5pct_demo_halt"):
        reasons.append(f"Validation drawdown ({vm['max_drawdown_pct']:.2f}%) also exceeds the 5.0% demo session halt ceiling.")
    return reasons


def finalize_research_session(
    *,
    storage: ResearchStorage,
    session_store: ResearchSessionStore,
    session: dict[str, Any],
    terminal_state: str,
    outcome_note: str | None = None,
    admit_eligible_memory: bool = True,
) -> dict[str, Any]:
    """Perform session-wide Holm/DSR review, generate detailed adaptive report, record full-metadata memory, and finalize."""
    sid = str(session["session_id"])
    now_iso = datetime.now(timezone.utc).isoformat()

    # Load all persisted candidate results for this session (deduplicated by candidate_id)
    cand_results: list[dict[str, Any]] = []
    seen_cids: set[str] = set()
    for c in session.get("candidates") or []:
        cid_k = str(c.get("candidate_id") or "")
        if cid_k in seen_cids:
            continue
        rpath = c.get("result_path") or (
            session_store.candidate_file_rel(sid, cid_k).as_posix() if cid_k else None
        )
        if rpath:
            res = storage.read_json_safe(Path(rpath))
            if res["ok"] and isinstance(res["data"], dict):
                cand_results.append(res["data"])
                seen_cids.add(cid_k)

    # Anti-fake-completion invariant: NEVER claim COMPLETED if 0 genuine evaluations were executed!
    effective_terminal = terminal_state
    if len(cand_results) == 0 and effective_terminal in ("COMPLETED", "PARTIAL"):
        effective_terminal = "FAILED"
        outcome_note = outcome_note or "Session ended with zero completed historical evaluations; cannot be marked completed."

    # Joint session-wide Holm-Bonferroni HAC & Deflated Sharpe Ratio using real reconciled cumulative trial count
    trial_store = TrialRegistryStore(storage)
    trial_summary = trial_store.summarize_counts()
    xau_trial_summary = trial_store.summarize_counts(symbol="XAUUSD")
    cumulative_n_trials = max(1, int(trial_summary.get("statistical_n_trials") or len(cand_results) or 1))
    xauusd_n_trials = int(xau_trial_summary.get("statistical_n_trials") or 0)

    return_series_map: dict[str, list[float]] = {
        cr["candidate_id"]: list((cr.get("statistical_validation") or {}).get("validation_trade_returns") or [])
        for cr in cand_results
    }
    session_holm = (
        compute_holm_adjusted_tests(
            return_series_map,
            alpha=FROZEN_RC3_QUALIFICATION_THRESHOLDS["holm_bonferroni_alpha"],
            min_observations=FROZEN_RC3_QUALIFICATION_THRESHOLDS["min_closed_trades_validation"],
        )
        if return_series_map
        else {"results": [], "tested_candidates": 0}
    )
    holm_by_cid = {r["candidate_id"]: r for r in session_holm.get("results", [])}

    observed_sharpes = [
        float(cr["validation_metrics"]["non_annualized_trade_sharpe"])
        for cr in cand_results
        if cr["validation_metrics"].get("non_annualized_trade_sharpe") is not None
    ]
    cross_trial_std = (
        float(np.std(np.asarray(observed_sharpes, dtype=np.float64), ddof=1))
        if len(observed_sharpes) >= 2
        else None
    )
    if cross_trial_std is not None and (not math.isfinite(cross_trial_std) or cross_trial_std <= 1e-12):
        cross_trial_std = None

    qualified_count = 0
    rejected_count = 0
    inconclusive_count = 0
    total_backtests = 0

    for cr in cand_results:
        cid = cr["candidate_id"]
        h_row = holm_by_cid.get(cid, {})
        val_rets = list((cr.get("statistical_validation") or {}).get("validation_trade_returns") or [])
        dsr = compute_deflated_sharpe_ratio(
            val_rets,
            num_evaluated_trials=cumulative_n_trials,
            cross_trial_sharpe_std=cross_trial_std,
            min_observations=60,
        )
        cr["statistical_validation"]["session_holm"] = h_row
        cr["statistical_validation"]["session_dsr"] = dsr

        boot = (cr.get("statistical_validation") or {}).get("moving_block_bootstrap") or {}
        qual = classify_strategy_qualification(
            train_trades=int(cr["training_metrics"]["trade_count"]),
            val_trades=int(cr["validation_metrics"]["trade_count"]),
            val_net_usd=float(cr["validation_metrics"]["net_profit_usd"]),
            val_1_5x_stressed_net_usd=float(cr["cost_stress"]["1_5x_net_usd"]),
            train_dd_pct=float(cr["training_metrics"]["max_drawdown_pct"]),
            val_dd_pct=float(cr["validation_metrics"]["max_drawdown_pct"]),
            holm_reject_null=bool(h_row.get("reject_null", False)),
            boot_ci95_low=boot.get("ci95_low"),
            dsr_probability=dsr.get("dsr_probability"),
            protective_stop_enabled=True,
            risk_per_trade_pct=float(cr["risk_config"]["max_risk_per_trade_pct"]),
            benchmark_gate_passed=bool(cr["benchmark_comparison"]["benchmark_gate_passed"]),
        )
        qual["rejection_reasons"] = _human_rejection_reasons(qual.get("failed_gates", []), cr)
        cr["qualification"] = qual
        total_backtests += int(cr.get("backtests_executed") or 4)

        qst = qual["status"]
        if qst == "VALIDATION_CANDIDATE":
            qualified_count += 1
        elif qst == "INCONCLUSIVE":
            inconclusive_count += 1
        else:
            rejected_count += 1

        storage.atomic_write_json(session_store.candidate_file_rel(sid, cid), cr, overwrite=True)

        for sc in session.get("candidates") or []:
            if sc.get("candidate_id") == cid:
                sc["qualification_status"] = qst
                sc["validation_net_usd"] = cr["validation_metrics"]["net_profit_usd"]
                sc["validation_trades"] = cr["validation_metrics"]["trade_count"]

    # Apply existing evidence governance for Research Memory admission with COMPLETE top-level V2.1.3 metadata!
    memory_outcomes: list[dict[str, Any]] = []
    admitted_count = 0
    rejected_mem_count = 0
    mem_store = ResearchMemoryStore(storage)
    existing_mem = mem_store.read_all()
    existing_refs = {ref for m in existing_mem for ref in (m.evidence_references or [])}

    for cr in cand_results:
        cid = cr["candidate_id"]
        ref_key = f"candidate_fp:{cr['canonical_fingerprint']}"
        qst = cr["qualification"]["status"]
        vm = cr["validation_metrics"]
        tm = cr["training_metrics"]
        cs = cr["cost_stress"]
        ds_info = cr.get("dataset") or {}
        tp = ds_info.get("training_period") or {}
        vp = ds_info.get("validation_period") or {}

        reject_reasons: list[str] = []
        if ds_info.get("holdout_rows_accessed", 0) != 0:
            reject_reasons.append("holdout_contamination_detected")
        if ref_key in existing_refs:
            reject_reasons.append("duplicate_evidence_fingerprint_already_recorded")
        if tm["trade_count"] == 0 and vm["trade_count"] == 0:
            reject_reasons.append("zero_trades_insufficient_behavioral_evidence")
        if not admit_eligible_memory:
            reject_reasons.append("memory_admission_disabled_for_session")

        if reject_reasons:
            rejected_mem_count += 1
            memory_outcomes.append(
                {
                    "candidate_id": cid,
                    "strategy_name": cr["strategy_name"],
                    "timeframe": cr["timeframe"],
                    "decision": "REJECTED_MEMORY_ADMISSION",
                    "reasons": reject_reasons,
                }
            )
            continue

        if qst == "VALIDATION_CANDIDATE":
            cat = "backtest_outcome"
            outcome_st = "positive"
            summary_txt = (
                f"[{cr['symbol']} {cr['timeframe']} {cr['strategy_name']}] Passed offline validation gates "
                f"(val net ${vm['net_profit_usd']:+.2f}, {vm['trade_count']} trades, DD {vm['max_drawdown_pct']:.2f}%, "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}); remains pending independent confirmation (no auto-promotion)."
            )
        elif qst == "INCONCLUSIVE":
            cat = "backtest_outcome"
            outcome_st = "inconclusive"
            summary_txt = (
                f"[{cr['symbol']} {cr['timeframe']} {cr['strategy_name']}] Inconclusive sample "
                f"(train={tm['trade_count']}, val={vm['trade_count']} trades, val net ${vm['net_profit_usd']:+.2f}, "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}). More independent evidence required."
            )
        else:
            cat = "rejected_hypothesis"
            outcome_st = "positive" if (vm["net_profit_usd"] > 0 and cs["1_5x_net_usd"] > 0 and vm["max_drawdown_pct"] < 5.0) else "negative"
            top_reason = (cr["qualification"].get("rejection_reasons") or ["Failed qualification gates"])[0]
            summary_txt = (
                f"[{cr['symbol']} {cr['timeframe']} {cr['strategy_name']}] Rejected on pre-exposure validation "
                f"(val net ${vm['net_profit_usd']:+.2f}, {vm['trade_count']} trades, DD {vm['max_drawdown_pct']:.2f}%, "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}): {top_reason}"
            )

        train_bounds = (
            {"start_utc": str(tp["start_utc"]), "end_utc": str(tp["end_utc"])}
            if tp.get("start_utc") and tp.get("end_utc")
            else None
        )
        val_bounds = (
            {"start_utc": str(vp["start_utc"]), "end_utc": str(vp["end_utc"])}
            if vp.get("start_utc") and vp.get("end_utc")
            else None
        )
        actual_ev_period = (
            {
                "start_utc": str((train_bounds or val_bounds)["start_utc"]),
                "end_utc": str((val_bounds or train_bounds)["end_utc"]),
                "scope": "training_and_validation_pre_exposure",
            }
            if (train_bounds or val_bounds)
            else None
        )
        parent_ids = list(cr.get("parent_memory_ids") or [])

        entry = ResearchMemoryEntry(
            schema_version=2,
            entry_id=f"mem-{uuid.uuid4().hex[:10]}",
            category=cat,
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.3)",
            agent_id="local_deterministic_research_v213",
            symbol=cr["symbol"],
            timeframe=cr["timeframe"],
            experiment_id=sid,
            cycle_id=sid,
            summary=summary_txt,
            outcome_status=outcome_st,
            provider_mode="local_deterministic",
            requested_provider="local_deterministic",
            actual_provider="local_deterministic",
            provider="local_deterministic",
            execution_outcome="local_deterministic",
            execution_classification="deterministic_engine",
            cycle_finalization_state="finalized_completed" if effective_terminal == "COMPLETED" else "finalized_partial",
            research_completeness="completed_cycle" if effective_terminal == "COMPLETED" else "partial_cycle",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            evaluation_manifest_fingerprint=ds_info.get("manifest_fingerprint"),
            exclusive_cutoff_utc=SEALED_HOLDOUT_CUTOFF_UTC,
            dataset_id=ds_info.get("filename"),
            dataset_sha256=ds_info.get("sha256"),
            dataset_checksum=ds_info.get("sha256"),
            data_period_start_utc=actual_ev_period["start_utc"] if actual_ev_period else None,
            data_period_end_utc=actual_ev_period["end_utc"] if actual_ev_period else None,
            training_period=train_bounds,
            validation_period=val_bounds,
            actual_evidence_period=actual_ev_period,
            evidence_availability_utc=actual_ev_period["end_utc"] if actual_ev_period else None,
            evaluation_stage="post_experiment_archival",
            evidence_origin="deterministic_backtest",
            evidence_classification="in_sample_safe",
            partition_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            parent_evidence_refs=parent_ids,
            derived_evidence_references=parent_ids,
            evidence_references=[f"session:{sid}", f"candidate:{cid}", ref_key],
            experiment_config={
                "strategy_name": cr["strategy_name"],
                "timeframe": cr["timeframe"],
                "params": cr["params"],
                "risk_config": cr["risk_config"],
                "hypothesis_origin": cr.get("hypothesis_origin"),
                "target_weakness": cr.get("target_weakness"),
            },
            evidence={
                "session_id": sid,
                "candidate_id": cid,
                "strategy_name": cr["strategy_name"],
                "timeframe": cr["timeframe"],
                "params": cr["params"],
                "risk_config": cr["risk_config"],
                "hypothesis_origin": cr.get("hypothesis_origin"),
                "target_weakness": cr.get("target_weakness"),
                "parent_memory_ids": parent_ids,
                "qualification_status": qst,
                "train_trades": tm["trade_count"],
                "val_trades": vm["trade_count"],
                "val_net_usd": vm["net_profit_usd"],
                "val_1_5x_net_usd": cs["1_5x_net_usd"],
                "val_2_0x_net_usd": cs["2_0x_net_usd"],
                "val_max_dd_pct": vm["max_drawdown_pct"],
                "failed_gates": cr["qualification"].get("failed_gates", []),
                "dataset_sha256": ds_info.get("sha256"),
                "exclusive_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
                "holdout_rows_accessed": 0,
            },
        )
        mem_store.append(entry)
        existing_refs.add(ref_key)
        admitted_count += 1
        memory_outcomes.append(
            {
                "candidate_id": cid,
                "strategy_name": cr["strategy_name"],
                "timeframe": cr["timeframe"],
                "decision": "ADMITTED",
                "memory_entry_id": entry.entry_id,
                "category": cat,
                "epistemic_label": "backtest_result",
                "parent_memory_ids": parent_ids,
            }
        )

    # Extract adaptive planning context for transparent reporting (Objective 4)
    prior_ctx = session.get("prior_evidence_context") if isinstance(session.get("prior_evidence_context"), dict) else {}
    prev_utilized = prior_ctx.get("previous_findings_utilized") or {
        "eligible_memory_records_analyzed": int(prior_ctx.get("prior_eligible_xauusd_memory_records") or 0),
        "promising_patterns_count": 0,
        "drawdown_problems_count": 0,
        "cost_sensitivity_issues_count": 0,
        "statistical_weaknesses_count": 0,
        "rejected_patterns_count": 0,
        "findings": [],
    }
    dup_prevented = prior_ctx.get("duplicates_prevented") or {"count": 0, "prevented": []}
    avoided_patterns = list(prior_ctx.get("avoided_patterns") or [])

    newly_generated_hypotheses = [
        {
            "candidate_id": cr["candidate_id"],
            "blueprint_id": cr["blueprint_id"],
            "strategy_name": cr["strategy_name"],
            "timeframe": cr["timeframe"],
            "hypothesis_origin": cr.get("hypothesis_origin", "unseen_baseline_blueprint"),
            "target_weakness": cr.get("target_weakness", "diversified_baseline_coverage"),
            "rationale": cr.get("rationale", ""),
            "parent_memory_ids": list(cr.get("parent_memory_ids") or []),
            "params": cr["params"],
            "risk_config": cr["risk_config"],
        }
        for cr in cand_results
    ]

    # Synthesize concrete evidence-supported findings & structured lessons learned
    findings: list[str] = []
    lessons_learned: list[str] = []
    if cand_results:
        best_val = max(cand_results, key=lambda x: float(x["validation_metrics"]["net_profit_usd"]))
        worst_dd = max(cand_results, key=lambda x: float(x["validation_metrics"]["max_drawdown_pct"]))
        cost_survivors = [x for x in cand_results if x["cost_stress"]["survives_1_5x"]]
        dd_breachers = [x for x in cand_results if x["validation_metrics"]["exceeds_5pct_demo_halt"]]
        g6_only = [
            x
            for x in cand_results
            if x["qualification"].get("failed_gates") == ["G6_statistical_reliability"]
            and not x["validation_metrics"]["exceeds_5pct_demo_halt"]
        ]
        findings.append(
            f"Evaluated {len(cand_results)} non-duplicate XAUUSD configurations ({total_backtests} deterministic backtests) "
            f"strictly before {SEALED_HOLDOUT_CUTOFF_UTC} with 0 sealed holdout rows accessed "
            f"({dup_prevented.get('count', 0)} previously evaluated duplicate(s) prevented)."
        )
        findings.append(
            f"Highest validation net P&L observed in {best_val['strategy_name']} ({best_val['timeframe']}): "
            f"${best_val['validation_metrics']['net_profit_usd']:+.2f} across {best_val['validation_metrics']['trade_count']} trades "
            f"(status: {best_val['qualification']['status']}; profitable backtest is NOT automatic validation)."
        )
        findings.append(
            f"{len(cost_survivors)}/{len(cand_results)} configurations remained positive under 1.5x execution-aware cost stress; "
            f"highest validation drawdown was {worst_dd['validation_metrics']['max_drawdown_pct']:.2f}% ({worst_dd['strategy_name']} {worst_dd['timeframe']})."
        )
        findings.append(
            f"Qualification summary under unchanged frozen gates (reconciled cumulative N_trials={cumulative_n_trials}): "
            f"{qualified_count} validation candidates, {rejected_count} rejected, {inconclusive_count} inconclusive. "
            "Recorded research findings are distinct from demonstrated learning effectiveness or live profitability."
        )

        # Concrete lessons learned from observed metrics
        if g6_only:
            names = ", ".join(f"{x['strategy_name']} ({x['timeframe']})" for x in g6_only[:3])
            lessons_learned.append(
                f"Statistical power bottleneck (G6): {len(g6_only)} configuration(s) ({names}) cleared positive expectancy, "
                "1.5x cost stress, <5% drawdown, and benchmark comparison, failing only combined Holm/bootstrap/DSR thresholds under cumulative multiple testing."
            )
        if dd_breachers:
            names = ", ".join(f"{x['strategy_name']} {x['timeframe']} ({x['validation_metrics']['max_drawdown_pct']:.2f}%)" for x in dd_breachers[:3])
            lessons_learned.append(
                f"Drawdown ceiling alert (>5% demo limit): {len(dd_breachers)} configuration(s) breached 5% validation drawdown ({names}); "
                "require tighter per-trade risk sizing (0.25%–0.30%) or higher entry selectivity."
            )
        cost_fragile = [x for x in cand_results if x["validation_metrics"]["net_profit_usd"] > 0 and not x["cost_stress"]["survives_1_5x"]]
        if cost_fragile:
            names = ", ".join(f"{x['strategy_name']} ({x['timeframe']})" for x in cost_fragile[:3])
            lessons_learned.append(
                f"Cost-stress fragility: {len(cost_fragile)} profitable 1.0x configuration(s) turned negative at 1.5x costs ({names}); "
                "higher-timeframe or lower-turnover filtering is needed to preserve net edge after spread/slippage."
            )
        if not lessons_learned:
            lessons_learned.append(
                f"Across {len(cand_results)} evaluated configurations, {len(cost_survivors)} survived 1.5x cost stress while "
                f"{rejected_count} failed frozen statistical/benchmark/risk gates under cumulative N_trials={cumulative_n_trials}."
            )
        if avoided_patterns:
            ap_names = ", ".join(f"{a['strategy_name']} {a['timeframe']}" for a in avoided_patterns[:3])
            lessons_learned.append(
                f"Memory-guided pruning avoided {len(avoided_patterns)} previously negative pattern(s) ({ap_names}) rather than repeating losing setups."
            )
    else:
        findings.append("Zero candidate evaluations completed before termination; no strategy conclusions drawn.")
        lessons_learned.append("Session terminated before any candidate evaluation completed; verify worker health and eligible datasets.")

    if qualified_count > 0:
        next_direction = (
            "Subject any offline VALIDATION_CANDIDATE to parameter-neighborhood stability, walk-forward fold audit, "
            "and separately authorized independent confirmation before considering Strategy Lifecycle promotion."
        )
    elif cand_results and any(
        x["qualification"].get("failed_gates") == ["G6_statistical_reliability"]
        and not x["validation_metrics"]["exceeds_5pct_demo_halt"]
        for x in cand_results
    ):
        top_g6 = max(
            [
                x
                for x in cand_results
                if x["qualification"].get("failed_gates") == ["G6_statistical_reliability"]
                and not x["validation_metrics"]["exceeds_5pct_demo_halt"]
            ],
            key=lambda x: float(x["validation_metrics"]["net_profit_usd"]),
        )
        next_direction = (
            f"Prioritize variance-reducing refinements and regime-gated exit geometry around near-threshold "
            f"{top_g6['strategy_name']} ({top_g6['timeframe']}) — positive under 1.5x stress with {top_g6['validation_metrics']['max_drawdown_pct']:.2f}% DD — "
            "to raise risk-adjusted Sharpe stability above the Holm/DSR bar without relaxing qualification thresholds."
        )
    elif inconclusive_count > rejected_count:
        next_direction = (
            "Prioritize XAUUSD H1/M15 templates capable of generating >=30 independent validation trades under "
            "1.5x cost stress while preserving <5% drawdown discipline."
        )
    else:
        next_direction = (
            "Investigate volatility-regime filtering, tighter protective exit geometry, and lower-turnover XAUUSD H1/H4 "
            "designs to address cost-stress degradation, drawdown breaches, and benchmark underperformance."
        )

    report_candidates = []
    for cr in cand_results:
        sv = cr.get("statistical_validation") or {}
        report_candidates.append(
            {
                "candidate_id": cr["candidate_id"],
                "blueprint_id": cr["blueprint_id"],
                "canonical_fingerprint": cr["canonical_fingerprint"],
                "family": cr["family"],
                "symbol": cr["symbol"],
                "timeframe": cr["timeframe"],
                "strategy_name": cr["strategy_name"],
                "hypothesis_origin": cr.get("hypothesis_origin", "unseen_baseline_blueprint"),
                "target_weakness": cr.get("target_weakness", "diversified_baseline_coverage"),
                "parent_memory_ids": list(cr.get("parent_memory_ids") or []),
                "rationale": cr.get("rationale", ""),
                "params": cr["params"],
                "risk_config": cr["risk_config"],
                "dataset": cr["dataset"],
                "training_metrics": cr["training_metrics"],
                "validation_metrics": cr["validation_metrics"],
                "cost_stress": cr["cost_stress"],
                "benchmark_comparison": cr["benchmark_comparison"],
                "statistical_validation": {
                    "moving_block_bootstrap": sv.get("moving_block_bootstrap"),
                    "session_holm": sv.get("session_holm"),
                    "session_dsr": sv.get("session_dsr"),
                },
                "qualification": cr["qualification"],
                "duration_seconds": cr["duration_seconds"],
            }
        )

    outcome_summary = (
        outcome_note
        or f"{effective_terminal}: {len(cand_results)}/{session.get('planned_evaluations')} XAUUSD evaluations "
        f"({total_backtests} backtests, {dup_prevented.get('count', 0)} duplicates prevented) — "
        f"{qualified_count} qualified, {rejected_count} rejected, {inconclusive_count} inconclusive."
    )

    report = {
        "schema_version": V213_RESEARCH_SESSION_SCHEMA,
        "session_id": sid,
        "objective": session.get("objective"),
        "status": effective_terminal,
        "outcome_summary": outcome_summary,
        "provider_requested": session.get("provider"),
        "provider_actual": "local_deterministic",
        "provider_disclosure": (
            "Executed 100% locally via CONFLUENCE AI DeterministicBacktester and statistical modules. "
            "Zero external NVIDIA LLM inference calls were made; deterministic calculations are not LLM reasoning."
        ),
        "preset": session.get("preset"),
        "target_duration_minutes": session.get("target_duration_minutes"),
        "started_at_utc": session.get("started_at_utc"),
        "ended_at_utc": now_iso,
        "datasets_used": session.get("datasets_used") or {},
        "exclusive_holdout_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
        "holdout_rows_accessed": 0,
        "qualification_thresholds": dict(FROZEN_RC3_QUALIFICATION_THRESHOLDS),
        "multiple_testing": {
            "cumulative_n_trials": cumulative_n_trials,
            "xauusd_n_trials": xauusd_n_trials,
            "cross_trial_sharpe_std": _safe_float(cross_trial_std, 6),
            "session_tested_candidates": session_holm.get("tested_candidates", 0),
            "duplicate_evaluation_rows_collapsed": int(
                (trial_summary.get("counts") or {}).get("duplicate_evaluation_rows_collapsed") or 0
            ),
            "repeated_regression_checks_excluded": int(
                (trial_summary.get("counts") or {}).get("repeated_regression_checks") or 0
            ),
            "campaign_breakdown": trial_summary.get("campaign_breakdown") or [],
            "accounting_note": trial_summary.get("inflation_guard_note"),
        },
        "counts": {
            "planned_evaluations": int(session.get("planned_evaluations") or 0),
            "completed_evaluations": len(cand_results),
            "completed_backtests": total_backtests,
            "qualified_candidates": qualified_count,
            "rejected_candidates": rejected_count,
            "inconclusive_candidates": inconclusive_count,
            "memory_admitted": admitted_count,
            "memory_rejected": rejected_mem_count,
            "duplicates_prevented": int(dup_prevented.get("count") or 0),
            "memory_guided_hypotheses": sum(
                1 for h in newly_generated_hypotheses if h["hypothesis_origin"] in ("memory_guided_refinement", "memory_guided_counterfactual")
            ),
        },
        "previous_findings_utilized": {
            **prev_utilized,
            "memory_ids_referenced": list(prior_ctx.get("memory_ids_referenced") or []),
            "avoided_patterns": avoided_patterns,
        },
        "newly_generated_hypotheses": newly_generated_hypotheses,
        "duplicates_prevented": dup_prevented,
        "production_strategy_gate": "NO_VALIDATED_STRATEGY_AVAILABLE",
        "auto_promotion_permitted": False,
        "candidates": report_candidates,
        "lessons_learned": lessons_learned,
        "evidence_supported_findings": findings,
        "proposed_next_research_direction": next_direction,
        "memory_governance_outcomes": memory_outcomes,
        "generated_at_utc": now_iso,
    }

    report_json_rel = session_store.report_json_rel(sid)
    report_md_rel = session_store.report_md_rel(sid)
    storage.atomic_write_json(report_json_rel, report, overwrite=True)

    # Readable Markdown report alongside JSON covering ALL Objective 4 items
    raw_rep_obj = str(report.get("objective") or "")
    is_multiline_obj = "\n" in raw_rep_obj or len(raw_rep_obj) > 140
    md_lines = [
        f"# CONFLUENCE AI Research Session Report — `{sid}`",
        "",
    ]
    if not is_multiline_obj:
        md_lines.append(f"- **Objective:** {raw_rep_obj}")
    md_lines.extend([
        f"- **Final Status:** `{effective_terminal}`",
        f"- **Actual Provider:** `{report['provider_actual']}` *(zero external LLM requests)*",
        f"- **Preset / Max Duration:** `{report['preset']}` (`{report['target_duration_minutes']} min`)",
        f"- **Window:** `{report['started_at_utc']}` -> `{now_iso}`",
        f"- **Sealed Holdout Cutoff:** `< {SEALED_HOLDOUT_CUTOFF_UTC}` (`holdout_rows_accessed = 0`)",
        f"- **Evaluations / Backtests:** `{len(cand_results)}/{report['counts']['planned_evaluations']}` evaluations (`{total_backtests}` deterministic backtests)",
        f"- **Duplicates Prevented:** `{dup_prevented.get('count', 0)}` previously evaluated configuration(s) skipped",
        f"- **Qualification Counts:** `{qualified_count}` validation candidates · `{rejected_count}` rejected · `{inconclusive_count}` inconclusive",
        f"- **Cumulative Multiple-Testing (`N_trials`):** `{cumulative_n_trials}` unique configurations across all reconciled campaigns (`{xauusd_n_trials}` XAUUSD)",
        f"- **Memory Governance:** `{admitted_count}` admitted · `{rejected_mem_count}` rejected",
        "",
    ])
    if is_multiline_obj:
        md_lines.extend(["## Research Objective", "", raw_rep_obj, ""])
    md_lines.extend([
        "## Previous Research Findings Utilized",
        "",
        f"- Eligible prior XAUUSD memory records analyzed: `{prev_utilized.get('eligible_memory_records_analyzed', 0)}` "
        f"(holdout excluded: `{prior_ctx.get('holdout_memory_records_excluded', 0)}`, quarantined excluded: `{prior_ctx.get('quarantined_memory_records_excluded', 0)}`)",
    ])
    if avoided_patterns:
        md_lines.append(f"- Avoided negative patterns (`{len(avoided_patterns)}`):")
        for ap in avoided_patterns:
            md_lines.append(f"  - `{ap['strategy_name']} {ap['timeframe']}`: {ap['reason']} (memory IDs: `{', '.join(ap.get('memory_entry_ids', []))}`)")
    if prev_utilized.get("findings"):
        for pf in prev_utilized["findings"][:10]:
            md_lines.append(f"- `{pf['memory_entry_id']}` [{pf['classification']}] `{pf['strategy_name']} {pf['timeframe']}`: {pf['summary']}")
    else:
        md_lines.append("- No prior eligible XAUUSD memory records existed before this session; ran baseline diversification.")

    md_lines.extend(["", "## Newly Generated Hypotheses & Evidence Traceability", ""])
    for nh in newly_generated_hypotheses:
        pm = ", ".join(nh["parent_memory_ids"]) if nh["parent_memory_ids"] else "baseline_exploration"
        md_lines.append(
            f"- **`{nh['strategy_name']} ({nh['timeframe']})`** (`{nh['hypothesis_origin']}`, target=`{nh['target_weakness']}`, parent_memory=`{pm}`): {nh['rationale']}"
        )

    md_lines.extend([
        "",
        "## Evaluated XAUUSD Strategy Configurations",
        "",
        "| Candidate | TF | Origin | Tr/Val | Val 1.0x | Val 1.5x | Val 2.0x | WR | PF | Max DD | Status |",
        "| :--- | :---: | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ])
    for rc in report_candidates:
        tm = rc["training_metrics"]
        vm = rc["validation_metrics"]
        cs = rc["cost_stress"]
        wr = f"{vm['win_rate_pct']:.1f}%" if vm["win_rate_pct"] is not None else "N/A"
        pf = f"{vm['profit_factor']:.2f}" if vm["profit_factor"] is not None else "N/A"
        md_lines.append(
            f"| `{rc['strategy_name']}` | {rc['timeframe']} | `{rc['hypothesis_origin']}` | {tm['trade_count']}/{vm['trade_count']} "
            f"| ${vm['net_profit_usd']:+.2f} | ${cs['1_5x_net_usd']:+.2f} | ${cs['2_0x_net_usd']:+.2f} "
            f"| {wr} | {pf} | {vm['max_drawdown_pct']:.2f}% | `{rc['qualification']['status']}` |"
        )

    md_lines.extend(["", "## Cumulative Multiple-Testing Accounting", ""])
    for cb in report["multiple_testing"]["campaign_breakdown"]:
        md_lines.append(
            f"- **{cb['campaign']}**: `{cb['unique_configurations']}` unique configs "
            f"(`{cb['raw_evaluation_rows']}` rows, `{cb['duplicate_rows_collapsed']}` dup collapsed, symbols: `{', '.join(cb['symbols'])}`)"
        )

    md_lines.extend(["", "## Lessons Learned", ""])
    for l in lessons_learned:
        md_lines.append(f"- {l}")
    md_lines.extend(["", "## Evidence-Supported Findings", ""])
    for f in findings:
        md_lines.append(f"- {f}")
    md_lines.extend(["", "## Recommended Next Research Direction", "", next_direction, ""])
    storage.atomic_write_bytes(report_md_rel, "\n".join(md_lines).encode("utf-8"), overwrite=True)

    # Update durable session object
    session["state"] = effective_terminal
    session["current_stage"] = effective_terminal
    session["current_strategy"] = None
    session["current_candidate_id"] = None
    session["ended_at_utc"] = now_iso
    session["completed_evaluations"] = len(cand_results)
    session["completed_backtests"] = total_backtests
    session["qualified_count"] = qualified_count
    session["rejected_count"] = rejected_count
    session["inconclusive_count"] = inconclusive_count
    session["memory_admissions_count"] = admitted_count
    session["memory_rejections_count"] = rejected_mem_count
    session["report_available"] = True
    session["report_path"] = report_json_rel.as_posix()
    session["report_markdown_path"] = report_md_rel.as_posix()
    session["outcome_summary"] = outcome_summary
    session["latest_activity"] = outcome_summary
    session["latest_discovery"] = findings[1] if len(findings) > 1 else findings[0]
    if effective_terminal == "FAILED":
        session["failure_reason"] = outcome_summary
    session_store.save_session(session)

    return report
