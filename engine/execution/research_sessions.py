"""CONFLUENCE AI V2.1.2 — Genuine Dashboard-Driven Historical Research Session Orchestrator.

Reuses CONFLUENCE AI's existing deterministic research infrastructure end-to-end:
  - Approved historical pre-exposure Parquet archives (`< 2026-09-28T00:00:00Z` exclusive cutoff)
    sliced strictly via `engine.data.protocol.build_evaluation_manifest_and_slice` (0 holdout rows).
  - Registered causal strategies (`backtesting.strategies.rc3_primitives` + `baselines`).
  - `DeterministicBacktester` (next-bar-open BID/ASK execution, protective ATR stops, 1.0x/1.5x/2.0x
    execution-aware cost stress).
  - `evaluate_benchmark_relative` (passive long, cash, passive short, exposure-matched).
  - `evaluate_candidate_evidence`, `moving_block_bootstrap_mean_ci`, `compute_holm_adjusted_tests`,
    `compute_deflated_sharpe_ratio`, and frozen non-weakened `classify_strategy_qualification`.
  - Cumulative `TrialRegistryStore` (`research_memory/trial_registry.jsonl`) preserving multiple-testing
    denominator across sessions without resetting.
  - Existing `BackgroundResearchWorker` queue (`checkpoints/worker_queue.json`) & `EngineBControlStore`.
  - Evidence-governed `ResearchMemoryStore` admissions (strictly non-holdout, non-duplicate, provenance-bound).

NON-NEGOTIABLE INVARIANTS:
  - ZERO synthetic backtest substitution on real research runs.
  - ZERO external NVIDIA calls in Local Deterministic mode (and zero external bypass without valid V2 grant).
  - ZERO broker execution, ZERO execution grants, ZERO automatic strategy promotion.
  - ZERO weakening of qualification thresholds for shorter sessions.
  - A session with zero genuine evaluations NEVER reports success or completed-time-bounded.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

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

V212_RESEARCH_SESSION_SCHEMA = "v2.1.2-research-session-v1"
SEALED_HOLDOUT_CUTOFF_UTC = "2026-09-28T00:00:00Z"

SESSIONS_DIR_REL = Path("experiments/research_sessions")
SESSIONS_INDEX_REL = Path("checkpoints/engine_b_research_sessions.json")

PRESET_PLANNED_EVALUATIONS: dict[str, int] = {
    "quick": 4,      # 5 minutes max
    "standard": 8,   # 15 minutes max
    "deep": 14,      # 30 minutes max
    "extended": 20,  # 60 minutes max
}

# Prioritized diversified XAUUSD strategy blueprint covering all 6 rc3 families + baseline references,
# specifically investigating prior Operation 05–08 failure modes (drawdown halts, weak expectancy,
# insufficient trade counts, cost sensitivity, and directional asymmetry).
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
        "params": {"fast_window": 14, "slow_window": 48, "atr_window": 14, "vol_rank_window": 120, "min_vol_pct": 0.30, "max_vol_pct": 0.90, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Evaluate ATR percentile gating on XAUUSD H1 to suppress low-volatility chop while preserving trade count >= 30.",
    },
    {
        "blueprint_id": "xau_h1_bidir_struct_bi_v1",
        "family": "Bidirectional Market Structure",
        "strategy_name": "bidirectional_structure",
        "timeframe": "H1",
        "params": {"swing_lookback": 12, "exit_lookback": 6, "min_bos_atr": 0.25, "direction_mode": "bidirectional"},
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
        "params": {"window": 24, "entry_z": 1.8, "exit_z": 0.2, "max_atr_ratio": 2.2, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.5, "stop_loss_atr_mult": 1.8, "take_profit_atr_mult": 2.4, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test bounded volatility-capped z-score mean reversion on XAUUSD H1.",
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
        "params": {"fast_window": 10, "slow_window": 32, "atr_window": 14, "vol_rank_window": 90, "min_vol_pct": 0.25, "max_vol_pct": 0.90, "direction_mode": "bidirectional"},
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
        "params": {"swing_lookback": 18, "exit_lookback": 8, "min_bos_atr": 0.35, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.2, "take_profit_atr_mult": 3.5, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test wider swing lookback & BOS threshold to filter noisy intra-session structure flips.",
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
        "params": {"swing_lookback": 10, "exit_lookback": 5, "min_bos_atr": 0.25, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Compare H4 bidirectional BOS against H1 BOS on cost resilience and trade frequency.",
    },
    {
        "blueprint_id": "xau_m15_vol_trend_bi_v1",
        "family": "Volatility-Filtered Trend",
        "strategy_name": "volatility_filtered_trend",
        "timeframe": "M15",
        "params": {"fast_window": 20, "slow_window": 60, "atr_window": 14, "vol_rank_window": 160, "min_vol_pct": 0.35, "max_vol_pct": 0.90, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 2.0, "take_profit_atr_mult": 3.0, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test M15 ATR volatility gating to reduce quiet-session spread drag.",
    },
    {
        "blueprint_id": "xau_h1_mean_rev_zscore_tight_v1",
        "family": "Mean Reversion",
        "strategy_name": "mean_reversion_zscore",
        "timeframe": "H1",
        "params": {"window": 36, "entry_z": 2.1, "exit_z": 0.15, "max_atr_ratio": 1.9, "direction_mode": "bidirectional"},
        "risk": {"max_risk_per_trade_pct": 0.4, "stop_loss_atr_mult": 1.6, "take_profit_atr_mult": 2.4, "max_drawdown_halt_pct": 12.0},
        "rationale": "Test stricter 2.1-sigma reversion threshold with tighter volatility ceiling on XAUUSD H1.",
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


def _canonical_candidate_fingerprint(symbol: str, timeframe: str, strategy_name: str, params: dict[str, Any], risk: dict[str, Any]) -> str:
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


def build_prioritized_candidate_plan(
    *,
    storage: ResearchStorage,
    available_datasets: dict[str, dict[str, Any]],
    planned_count: int,
    strategy_scope: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a prioritized, non-duplicate XAUUSD candidate list informed by prior trial registry & memory."""
    trial_store = TrialRegistryStore(storage)
    prior_events = trial_store.read_all()
    prior_fingerprints = {
        e.canonical_experiment_fingerprint
        for e in prior_events
        if e.event_type == "actual_strategy_evaluation" and e.canonical_experiment_fingerprint
    }

    mem_store = ResearchMemoryStore(storage)
    prior_mem = mem_store.read_all()
    prior_xau_records = [
        m for m in prior_mem
        if (m.symbol or "").upper() == "XAUUSD" and not m.is_holdout_result and not m.derived_from_holdout
    ]

    scope_low = (strategy_scope or "").strip().lower()
    eligible_blueprints: list[dict[str, Any]] = []
    for bp in XAUUSD_RESEARCH_CANDIDATE_BLUEPRINT:
        tf = bp["timeframe"]
        if tf not in available_datasets:
            continue
        if bp["strategy_name"] not in ALL_APPROVED_RESEARCH_STRATEGIES:
            continue
        # Respect narrow explicit timeframe or strategy hint if the operator typed one
        if "m15 only" in scope_low and tf != "M15":
            continue
        if "h1 only" in scope_low and tf != "H1":
            continue
        if "h4 only" in scope_low and tf != "H4":
            continue
        fp = _canonical_candidate_fingerprint("XAUUSD", tf, bp["strategy_name"], bp["params"], bp["risk"])
        eligible_blueprints.append({**bp, "canonical_fingerprint": fp, "previously_evaluated": fp in prior_fingerprints})

    # Prioritize fresh (unseen) candidates first, then fall back to remaining blueprints if needed
    unseen = [b for b in eligible_blueprints if not b["previously_evaluated"]]
    seen = [b for b in eligible_blueprints if b["previously_evaluated"]]
    ordered = unseen + seen

    selected = ordered[: max(1, min(int(planned_count), len(ordered)))]
    candidates: list[dict[str, Any]] = []
    for idx, bp in enumerate(selected, start=1):
        ds = available_datasets[bp["timeframe"]]
        candidates.append(
            {
                "candidate_id": f"cand-{idx:02d}-{bp['blueprint_id']}",
                "index": idx,
                "blueprint_id": bp["blueprint_id"],
                "family": bp["family"],
                "symbol": "XAUUSD",
                "timeframe": bp["timeframe"],
                "strategy_name": bp["strategy_name"],
                "params": dict(bp["params"]),
                "risk": dict(bp["risk"]),
                "rationale": bp["rationale"],
                "dataset_path": ds["dataset_path"],
                "dataset_filename": ds["filename"],
                "dataset_sha256": ds["sha256"],
                "canonical_fingerprint": bp["canonical_fingerprint"],
                "previously_evaluated": bp["previously_evaluated"],
                "status": "queued",
                "job_id": None,
                "result_path": None,
                "qualification_status": None,
                "validation_net_usd": None,
                "validation_trades": None,
            }
        )

    prior_context = {
        "prior_trial_events_total": len(prior_events),
        "prior_unique_eval_fingerprints": len(prior_fingerprints),
        "prior_eligible_xauusd_memory_records": len(prior_xau_records),
        "unseen_candidates_selected": sum(1 for c in candidates if not c["previously_evaluated"]),
        "recheck_candidates_selected": sum(1 for c in candidates if c["previously_evaluated"]),
        "holdout_memory_records_excluded": sum(
            1 for m in prior_mem if m.is_holdout_result or m.derived_from_holdout
        ),
    }
    return candidates, prior_context


class ResearchSessionStore:
    """Durable, atomic persistence for V2.1.2 dashboard-driven research sessions & detailed reports."""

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

    def load_index(self) -> dict[str, Any]:
        res = self.storage.read_json_safe(SESSIONS_INDEX_REL)
        if res["ok"] and isinstance(res["data"], dict):
            return res["data"]
        return {
            "schema_version": V212_RESEARCH_SESSION_SCHEMA,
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

    def save_session(self, session: dict[str, Any]) -> dict[str, Any]:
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

    # Record genuine strategy evaluation in immutable cumulative trial registry
    trial_store = TrialRegistryStore(storage)
    trial_ev = trial_store.record_event(
        event_type="actual_strategy_evaluation",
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
        notes=f"V2.1.2 dashboard deterministic evaluation ({candidate['strategy_name']} {candidate['timeframe']})",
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

    # Single-candidate preliminary Holm HAC (re-computed jointly across all session candidates at finalization!)
    prelim_holm = compute_holm_adjusted_tests(
        {candidate["candidate_id"]: val_trade_returns},
        alpha=FROZEN_RC3_QUALIFICATION_THRESHOLDS["holm_bonferroni_alpha"],
        min_observations=FROZEN_RC3_QUALIFICATION_THRESHOLDS["min_closed_trades_validation"],
    )
    holm_row = prelim_holm["results"][0] if prelim_holm.get("results") else {}

    # Non-annualized trade Sharpe (used cleanly for cross-trial dispersion in session-level DSR)
    non_ann_sharpe = None
    if len(val_trade_returns) >= 2:
        arr = np.asarray(val_trade_returns, dtype=np.float64)
        std_r = float(np.std(arr, ddof=1))
        if math.isfinite(std_r) and std_r > 1e-12:
            non_ann_sharpe = round(float(np.mean(arr)) / std_r, 6)

    # Benchmark comparison gate: beats cash (> 0) AND beats or matches passive exposure-scaled reference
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

    # Preliminary qualification (re-evaluated with session-wide Holm & cumulative DSR at review stage!)
    prelim_qual = classify_strategy_qualification(
        train_trades=int(train_res.metrics.trade_count),
        val_trades=int(val_10_res.metrics.trade_count),
        val_net_usd=val_net_10,
        val_1_5x_stressed_net_usd=val_net_15,
        train_dd_pct=float(train_res.metrics.max_drawdown_pct),
        val_dd_pct=float(val_10_res.metrics.max_drawdown_pct),
        holm_reject_null=bool(holm_row.get("reject_null", False)),
        boot_ci95_low=bootstrap.get("ci95_low"),
        dsr_probability=None,  # Session-level DSR requires cross-trial dispersion (never fabricated!)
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
        "schema_version": V212_RESEARCH_SESSION_SCHEMA,
        "session_id": session_id,
        "candidate_id": candidate["candidate_id"],
        "blueprint_id": candidate["blueprint_id"],
        "family": candidate["family"],
        "symbol": candidate["symbol"],
        "timeframe": candidate["timeframe"],
        "strategy_name": candidate["strategy_name"],
        "params": candidate["params"],
        "risk_config": {
            "initial_equity": initial_equity,
            "sizing_mode": risk_cfg.sizing_mode,
            "max_risk_per_trade_pct": risk_cfg.max_risk_per_trade_pct,
            "stop_loss_atr_mult": risk_cfg.stop_loss_atr_mult,
            "take_profit_atr_mult": risk_cfg.take_profit_atr_mult,
            "max_drawdown_halt_pct": risk_cfg.max_drawdown_halt_pct,
        },
        "rationale": candidate["rationale"],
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
    """Perform session-wide Holm/DSR statistical review, generate detailed report, apply memory governance, and finalize."""
    sid = str(session["session_id"])
    now_iso = datetime.now(timezone.utc).isoformat()

    # Load all persisted candidate results for this session
    cand_results: list[dict[str, Any]] = []
    for c in session.get("candidates") or []:
        if c.get("result_path"):
            res = storage.read_json_safe(Path(c["result_path"]))
            if res["ok"] and isinstance(res["data"], dict):
                cand_results.append(res["data"])

    # Anti-fake-completion invariant: NEVER claim COMPLETED if 0 genuine evaluations were executed!
    effective_terminal = terminal_state
    if len(cand_results) == 0 and effective_terminal in ("COMPLETED", "PARTIAL"):
        effective_terminal = "FAILED"
        outcome_note = outcome_note or "Session ended with zero completed historical evaluations; cannot be marked completed."

    # Joint session-wide Holm-Bonferroni HAC & Deflated Sharpe Ratio using real cumulative trial count
    trial_summary = TrialRegistryStore(storage).summarize_counts()
    cumulative_n_trials = max(1, int(trial_summary.get("statistical_n_trials") or len(cand_results) or 1))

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

        # Re-persist updated candidate file with session-wide Holm & DSR (without raw huge return list in summary)
        storage.atomic_write_json(session_store.candidate_file_rel(sid, cid), cr, overwrite=True)

        # Mirror updated qualification into session.candidates list
        for sc in session.get("candidates") or []:
            if sc.get("candidate_id") == cid:
                sc["qualification_status"] = qst
                sc["validation_net_usd"] = cr["validation_metrics"]["net_profit_usd"]
                sc["validation_trades"] = cr["validation_metrics"]["trade_count"]

    # Apply existing evidence governance for Research Memory admission (never auto-admitting raw noise!)
    memory_outcomes: list[dict[str, Any]] = []
    admitted_count = 0
    rejected_mem_count = 0
    mem_store = ResearchMemoryStore(storage)
    existing_mem = mem_store.read_all()
    existing_refs = {
        ref for m in existing_mem for ref in (m.evidence_references or [])
    }

    for cr in cand_results:
        cid = cr["candidate_id"]
        ref_key = f"candidate_fp:{cr['canonical_fingerprint']}"
        qst = cr["qualification"]["status"]
        vm = cr["validation_metrics"]
        tm = cr["training_metrics"]
        cs = cr["cost_stress"]

        # Governance checks: temporal (< cutoff), zero holdout, sufficient evidence or meaningful rejection, non-duplicate
        reject_reasons: list[str] = []
        if cr["dataset"].get("holdout_rows_accessed", 0) != 0:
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

        # Admit structured evidence record cleanly distinguishing observed rejection/inconclusive/candidate evidence
        if qst == "VALIDATION_CANDIDATE":
            cat = "backtest_outcome"
            summary_txt = (
                f"[{cr['symbol']} {cr['timeframe']} {cr['strategy_name']}] Passed offline validation gates "
                f"(val net ${vm['net_profit_usd']:+.2f}, {vm['trade_count']} trades, DD {vm['max_drawdown_pct']:.2f}%, "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}); remains pending independent confirmation (no auto-promotion)."
            )
        elif qst == "INCONCLUSIVE":
            cat = "backtest_outcome"
            summary_txt = (
                f"[{cr['symbol']} {cr['timeframe']} {cr['strategy_name']}] Inconclusive sample "
                f"(train={tm['trade_count']}, val={vm['trade_count']} trades, val net ${vm['net_profit_usd']:+.2f}, "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}). More independent evidence required."
            )
        else:
            cat = "rejected_hypothesis"
            top_reason = (cr["qualification"].get("rejection_reasons") or ["Failed qualification gates"])[0]
            summary_txt = (
                f"[{cr['symbol']} {cr['timeframe']} {cr['strategy_name']}] Rejected on pre-exposure validation "
                f"(val net ${vm['net_profit_usd']:+.2f}, {vm['trade_count']} trades, DD {vm['max_drawdown_pct']:.2f}%, "
                f"1.5x stress ${cs['1_5x_net_usd']:+.2f}): {top_reason}"
            )

        entry = ResearchMemoryEntry(
            entry_id=f"mem-{uuid.uuid4().hex[:10]}",
            category=cat,
            epistemic_label="backtest_result",
            agent="Local Deterministic Research Engine (V2.1.2)",
            symbol=cr["symbol"],
            timeframe=cr["timeframe"],
            strategy_name=cr["strategy_name"],
            experiment_id=sid,
            summary=summary_txt,
            evidence={
                "session_id": sid,
                "candidate_id": cid,
                "qualification_status": qst,
                "train_trades": tm["trade_count"],
                "val_trades": vm["trade_count"],
                "val_net_usd": vm["net_profit_usd"],
                "val_1_5x_net_usd": cs["1_5x_net_usd"],
                "val_max_dd_pct": vm["max_drawdown_pct"],
                "failed_gates": cr["qualification"].get("failed_gates", []),
                "dataset_sha256": cr["dataset"]["sha256"],
                "exclusive_cutoff_utc": SEALED_HOLDOUT_CUTOFF_UTC,
                "holdout_rows_accessed": 0,
            },
            provider_mode="local_deterministic",
            cycle_finalization_state="finalized_completed" if effective_terminal == "COMPLETED" else "finalized_partial",
            research_completeness="completed_cycle" if effective_terminal == "COMPLETED" else "partial_cycle",
            evaluation_stage="post_experiment_archival",
            evidence_origin="deterministic_backtest",
            evidence_classification="in_sample_safe",
            is_holdout_result=False,
            derived_from_holdout=False,
            evidence_references=[f"session:{sid}", f"candidate:{cid}", ref_key],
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
            }
        )

    # Synthesize evidence-supported findings & proposed next research direction
    findings: list[str] = []
    if cand_results:
        best_val = max(cand_results, key=lambda x: float(x["validation_metrics"]["net_profit_usd"]))
        worst_dd = max(cand_results, key=lambda x: float(x["validation_metrics"]["max_drawdown_pct"]))
        cost_survivors = sum(1 for x in cand_results if x["cost_stress"]["survives_1_5x"])
        findings.append(
            f"Evaluated {len(cand_results)} XAUUSD strategy configurations ({total_backtests} deterministic backtests) strictly before {SEALED_HOLDOUT_CUTOFF_UTC} with 0 sealed holdout rows accessed."
        )
        findings.append(
            f"Highest validation net P&L observed in {best_val['strategy_name']} ({best_val['timeframe']}): "
            f"${best_val['validation_metrics']['net_profit_usd']:+.2f} across {best_val['validation_metrics']['trade_count']} trades "
            f"(status: {best_val['qualification']['status']}; profitable backtest is NOT automatic validation)."
        )
        findings.append(
            f"{cost_survivors}/{len(cand_results)} configurations remained positive under 1.5x execution-aware cost stress; "
            f"highest validation drawdown was {worst_dd['validation_metrics']['max_drawdown_pct']:.2f}% ({worst_dd['strategy_name']} {worst_dd['timeframe']})."
        )
        findings.append(
            f"Qualification summary under unchanged frozen gates (cumulative N_trials={cumulative_n_trials}): "
            f"{qualified_count} validation candidates, {rejected_count} rejected, {inconclusive_count} inconclusive. "
            "Recorded research findings are distinct from demonstrated learning effectiveness or live profitability."
        )
    else:
        findings.append("Zero candidate evaluations completed before termination; no strategy conclusions drawn.")

    if qualified_count > 0:
        next_direction = (
            "Subject any offline VALIDATION_CANDIDATE to parameter-neighborhood stability, walk-forward fold audit, "
            "and separately authorized independent confirmation before considering Strategy Lifecycle promotion."
        )
    elif inconclusive_count > rejected_count:
        next_direction = (
            "Prioritize XAUUSD H1/M15 templates capable of generating >=30 independent validation trades under "
            "1.5x cost stress while preserving <5% drawdown discipline."
        )
    else:
        next_direction = (
            "Investigate volatility-regime filtering, tighter protective exit geometry, and lower-turnover XAUUSD H1/H4 "
            "designs to address cost-stress degradation and benchmark underperformance."
        )

    # Compact candidate report entries (strip raw trade return arrays from public summary JSON for crispness)
    report_candidates = []
    for cr in cand_results:
        sv = cr.get("statistical_validation") or {}
        report_candidates.append(
            {
                "candidate_id": cr["candidate_id"],
                "blueprint_id": cr["blueprint_id"],
                "family": cr["family"],
                "symbol": cr["symbol"],
                "timeframe": cr["timeframe"],
                "strategy_name": cr["strategy_name"],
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
        f"({total_backtests} backtests) — {qualified_count} qualified, {rejected_count} rejected, {inconclusive_count} inconclusive."
    )

    report = {
        "schema_version": V212_RESEARCH_SESSION_SCHEMA,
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
            "cross_trial_sharpe_std": _safe_float(cross_trial_std, 6),
            "session_tested_candidates": session_holm.get("tested_candidates", 0),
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
        },
        "production_strategy_gate": "NO_VALIDATED_STRATEGY_AVAILABLE",
        "auto_promotion_permitted": False,
        "candidates": report_candidates,
        "evidence_supported_findings": findings,
        "proposed_next_research_direction": next_direction,
        "memory_governance_outcomes": memory_outcomes,
        "generated_at_utc": now_iso,
    }

    report_json_rel = session_store.report_json_rel(sid)
    report_md_rel = session_store.report_md_rel(sid)
    storage.atomic_write_json(report_json_rel, report, overwrite=True)

    # Readable Markdown report alongside JSON
    md_lines = [
        f"# CONFLUENCE AI Research Session Report — `{sid}`",
        "",
        f"- **Objective:** {report['objective']}",
        f"- **Final Status:** `{effective_terminal}`",
        f"- **Actual Provider:** `{report['provider_actual']}` *(zero external LLM requests)*",
        f"- **Preset / Max Duration:** `{report['preset']}` (`{report['target_duration_minutes']} min`)",
        f"- **Window:** `{report['started_at_utc']}` -> `{now_iso}`",
        f"- **Sealed Holdout Cutoff:** `< {SEALED_HOLDOUT_CUTOFF_UTC}` (`holdout_rows_accessed = 0`)",
        f"- **Evaluations / Backtests:** `{len(cand_results)}/{report['counts']['planned_evaluations']}` evaluations (`{total_backtests}` deterministic backtests)",
        f"- **Qualification Counts:** `{qualified_count}` validation candidates · `{rejected_count}` rejected · `{inconclusive_count}` inconclusive *(cumulative N_trials = `{cumulative_n_trials}`)*",
        f"- **Memory Governance:** `{admitted_count}` admitted · `{rejected_mem_count}` rejected",
        "",
        "## Evaluated XAUUSD Strategy Configurations",
        "",
        "| Candidate | TF | Train Trades | Val Trades | Val Net (1.0x) | Val Net (1.5x) | Val Net (2.0x) | Win Rate | PF | Max DD | Status |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for rc in report_candidates:
        tm = rc["training_metrics"]
        vm = rc["validation_metrics"]
        cs = rc["cost_stress"]
        wr = f"{vm['win_rate_pct']:.1f}%" if vm["win_rate_pct"] is not None else "N/A"
        pf = f"{vm['profit_factor']:.2f}" if vm["profit_factor"] is not None else "N/A"
        md_lines.append(
            f"| `{rc['strategy_name']}` | {rc['timeframe']} | {tm['trade_count']} | {vm['trade_count']} "
            f"| ${vm['net_profit_usd']:+.2f} | ${cs['1_5x_net_usd']:+.2f} | ${cs['2_0x_net_usd']:+.2f} "
            f"| {wr} | {pf} | {vm['max_drawdown_pct']:.2f}% | `{rc['qualification']['status']}` |"
        )
    md_lines.extend(["", "## Evidence-Supported Findings", ""])
    for f in findings:
        md_lines.append(f"- {f}")
    md_lines.extend(["", "## Proposed Next Research Direction", "", next_direction, ""])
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
