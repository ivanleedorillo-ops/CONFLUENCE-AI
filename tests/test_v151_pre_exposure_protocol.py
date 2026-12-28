"""V1.5.1 Phase A Mandatory Offline Verification Tests (Section 11).

Covers:
  1. Exact exclusive cutoff enforcement (< 2026-09-28T00:00:00Z).
  2. Deterministic partition construction (60/20/20 on eligible subset).
  3. Immutable evaluation manifest fingerprint & subset fingerprint.
  4. Authorization invalidation & revocation after cutoff/manifest/subset tampering.
  5. Rejection of unauthorized full-dataset execution (missing/malformed end_utc).
  6. Protected holdout perturbation invariance (bit-for-bit identical train/val/prompts).
  7. Excluded-tail perturbation invariance (bit-for-bit identical eligible subset/train/val/prompts).
  8. Training feature causality.
  9. Temporal memory retrieval using underlying market evidence intervals (not creation time alone).
  10. Derived-evidence, validation-only, legacy, and failed-cycle memory exclusion.
  11. Cross-timeframe & conservative cross-instrument exposure protection (admin checks non-contaminating).
  12. Actual constructed agent prompt verification via offline capturing provider (zero holdout/tail/admin leakage).
  13. Multi-year backtest scalability & Section 10 multi-year reporting (CAGR, vol, long/short, calendar-year,
      causal regime, non-additivity disclosure, omitted-constraints disclosure, protected_holdout_published=False).
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from agents.external_grants import ExternalGrantError
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import NvidiaNimConfig, NvidiaNimProvider, StructuredCompletionOutcome
from agents.roles import ResearchCoordinatorAgent
from agents.worker import BackgroundResearchWorker
from engine.data.market_library import HistoricalExposureEntry, HistoricalMarketLibrary
from engine.data.protocol import (
    PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
    EvaluationProtocolError,
    build_evaluation_manifest_and_slice,
)
from engine.features.regime_features import verify_strict_causality
from engine.storage import ResearchStorage


def _make_multi_year_xauusd_h1(
    *,
    start_utc: datetime = datetime(2023, 1, 2, 0, 0, tzinfo=timezone.utc),
    bars: int = 3600,
    tail_bars_after_cutoff: int = 240,
    cutoff_utc: datetime = datetime(2026, 9, 28, 0, 0, tzinfo=timezone.utc),
    seed: int = 123,
) -> pd.DataFrame:
    """Build synthetic chronological XAUUSD H1 data spanning pre-cutoff + post-cutoff tail."""
    rng = np.random.default_rng(seed)
    # Build bars strictly before cutoff
    pre_start = cutoff_utc - timedelta(hours=bars + 48)
    # Keep chronological hourly timestamps ending cleanly before cutoff
    pre_times = [pre_start + timedelta(hours=i) for i in range(bars)]
    assert pre_times[-1] < cutoff_utc
    tail_times = [cutoff_utc + timedelta(hours=i) for i in range(tail_bars_after_cutoff)]
    all_times = pre_times + tail_times

    price = 2100.0
    rows: list[dict[str, Any]] = []
    for idx, ts in enumerate(all_times):
        drift = 0.12 if (idx // 300) % 2 == 0 else -0.05
        delta = float(rng.normal(drift, 3.2))
        o = price
        c = max(500.0, o + delta)
        h = max(o, c) + abs(delta) * 0.35 + 1.1
        l = max(500.0, min(o, c) - abs(delta) * 0.35 - 1.1)
        spread = 0 if (idx % 12 == 0) else 18
        rows.append(
            {
                "timestamp_utc": pd.Timestamp(ts),
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "tick_volume": 150 + (idx % 40),
                "real_volume": 0,
                "spread": spread,
                "symbol": "XAUUSD",
                "timeframe": "H1",
            }
        )
        price = c
    return pd.DataFrame(rows)


class PromptCapturingProvider(NvidiaNimProvider):
    """Offline mock provider that captures every exact agent context_payload and returns deterministic schema output."""

    def __init__(self, storage: ResearchStorage) -> None:
        super().__init__(
            config=NvidiaNimConfig(enabled=False),
            storage=storage,
            rng_seed=42,
        )
        self.captured_calls: list[dict[str, Any]] = []

    def complete_structured(
        self,
        *,
        requested_provider: str,
        system_prompt: str,
        context_payload: dict[str, Any],
        schema_cls: Any,
        fallback_fn: Any,
        model_override: str | None = None,
    ) -> StructuredCompletionOutcome:
        self.captured_calls.append(
            {
                "schema": getattr(schema_cls, "__name__", str(schema_cls)),
                "system_prompt": system_prompt,
                "context_payload": json.loads(json.dumps(context_payload, default=str)),
            }
        )
        return super().complete_structured(
            requested_provider="local_deterministic",
            system_prompt=system_prompt,
            context_payload=context_payload,
            schema_cls=schema_cls,
            fallback_fn=fallback_fn,
            model_override=None,
        )


# ------------------------------------------------------------------
# 1, 2, 3, 5, 11. Exclusive Cutoff, Deterministic Partitions, Manifest Fingerprint,
# Rejection of Full-Dataset Fallback, and Cross-Timeframe Exposure Gate
# ------------------------------------------------------------------
def test_pre_exposure_protocol_cutoff_manifest_and_exposure_gate(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    lib = HistoricalMarketLibrary(storage)
    df = _make_multi_year_xauusd_h1(bars=500, tail_bars_after_cutoff=100)
    parquet_path = storage.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_synth.parquet")
    orig_sha = storage.compute_sha256(parquet_path)

    # Seed prior strategy-development exposure ONLY in the >= 2026-09-28 tail
    lib.record_exposure_entry(
        HistoricalExposureEntry(
            exposure_id="prior-tail-exposure",
            symbol="XAUUSD",
            timeframe="M15",  # Cross-timeframe!
            broker_source="mt5",
            period_start_utc="2026-09-28T00:00:00+00:00",
            period_end_utc="2026-12-25T00:00:00+00:00",
            dataset_id="old-m15",
            dataset_sha256="1" * 64,
            experiment_id="exp-old",
            evidence_origin="prior_88d_baseline",
            exposure_types=["training", "validation", "holdout"],
        )
    )
    # Seed an administrative-only quality record covering the whole archive (must NOT trigger contamination!)
    lib.record_exposure_entry(
        HistoricalExposureEntry(
            exposure_id="admin-quality-full",
            symbol="XAUUSD",
            timeframe="H1",
            broker_source="mt5",
            period_start_utc="2021-01-01T00:00:00+00:00",
            period_end_utc="2026-12-25T00:00:00+00:00",
            dataset_id="new-h1",
            dataset_sha256=orig_sha,
            experiment_id=None,
            evidence_origin="v15_acquisition_quality_validation",
            exposure_types=["administrative_quality"],
        )
    )

    # Reject missing or malformed end_utc — NEVER silently fall back to full dataset!
    with pytest.raises(EvaluationProtocolError):
        build_evaluation_manifest_and_slice(
            df,
            symbol="XAUUSD",
            timeframe="H1",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            storage=storage,
            dataset_sha256=orig_sha,
            end_utc=None,
        )
    with pytest.raises(EvaluationProtocolError):
        build_evaluation_manifest_and_slice(
            df,
            symbol="XAUUSD",
            timeframe="H1",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            storage=storage,
            dataset_sha256=orig_sha,
            end_utc="2026-09-28T00:00:00",  # naive timestamp rejected!
        )

    # Valid exclusive cutoff < 2026-09-28T00:00:00Z succeeds cleanly
    elig_df, train_df, val_df, holdout_df, man1 = build_evaluation_manifest_and_slice(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        storage=storage,
        dataset_id="ds-xau-v2",
        dataset_sha256=orig_sha,
        end_utc="2026-09-28T00:00:00Z",
    )
    assert len(elig_df) == 500
    assert man1["excluded_tail_bar_count"] == 100
    assert pd.Timestamp(elig_df["timestamp_utc"].iloc[-1]) < pd.Timestamp("2026-09-28T00:00:00Z")
    assert len(train_df) == 300 and len(val_df) == 100 and len(holdout_df) == 100
    assert man1["protected_holdout_locked"] is True
    assert man1["protected_holdout_exposure_classification"] == "no_known_prior_strategy_development_exposure_within_confluence_ai"
    assert man1["llm_pretraining_independence_claimed"] is False
    # Original Parquet untouched
    assert storage.compute_sha256(parquet_path) == orig_sha

    # Deterministic repeatability: identical call produces identical manifest & subset fingerprints
    _, _, _, _, man2 = build_evaluation_manifest_and_slice(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        storage=storage,
        dataset_id="ds-xau-v2",
        dataset_sha256=orig_sha,
        end_utc="2026-09-28T00:00:00Z",
    )
    assert man1["evaluation_manifest_fingerprint"] == man2["evaluation_manifest_fingerprint"]
    assert man1["eligible_subset_fingerprint"] == man2["eligible_subset_fingerprint"]

    # If cutoff extends into previously exposed tail (e.g. 2026-10-15Z), cross-timeframe exposure check FAILS CLOSED!
    with pytest.raises(EvaluationProtocolError, match="overlaps prior strategy-development exposure"):
        build_evaluation_manifest_and_slice(
            df,
            symbol="XAUUSD",
            timeframe="H1",
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            storage=storage,
            dataset_id="ds-xau-v2",
            dataset_sha256=orig_sha,
            end_utc="2026-10-15T00:00:00Z",
        )


# ------------------------------------------------------------------
# 4. Authorization Invalidation After Cutoff or Manifest Tampering
# ------------------------------------------------------------------
def test_cutoff_tampering_invalidates_and_revokes_single_job_external_grant(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    df = _make_multi_year_xauusd_h1(bars=300, tail_bars_after_cutoff=50)
    ds_path = storage.atomic_write_parquet(df, "market_data/processed/XAUUSD_H1_grant.parquet")
    ds_sha = storage.compute_sha256(ds_path)

    worker = BackgroundResearchWorker(storage)
    job = worker.enqueue(
        dataset_path=str(ds_path),
        dataset_id="ds-uuid-1",
        dataset_sha256=ds_sha,
        experiment_name="V1.5.1 Tamper Test",
        symbol="XAUUSD",
        timeframe="H1",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
        requested_provider="nvidia_nim",
        model_override="qwen/qwen4-35b-a3b",
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        end_utc="2026-09-28T00:00:00Z",
    )
    assert job.evaluation_manifest_fingerprint is not None
    assert job.eligible_subset_fingerprint is not None

    grant = worker.issue_single_job_external_grant(job.job_id, ttl_seconds=600)
    assert grant.authorized_end_utc == "2026-09-28T00:00:00Z"
    assert grant.authorized_evaluation_manifest_fingerprint == job.evaluation_manifest_fingerprint
    assert grant.authorized_eligible_subset_fingerprint == job.eligible_subset_fingerprint

    # Tamper with the persisted job's end_utc cutoff directly on disk!
    q_path = storage.resolve_safe_path("checkpoints/worker_queue.json")
    raw_q = json.loads(q_path.read_text(encoding="utf-8"))
    raw_q[0]["end_utc"] = "2026-09-27T00:00:00Z"
    q_path.write_text(json.dumps(raw_q, indent=2), encoding="utf-8")

    worker.control("enable")
    tick_res = worker.process_one(authorized_grant_id=grant.grant_id)
    assert tick_res["status"] == "failed"
    assert "mismatch" in str(tick_res.get("error", "")).lower()

    revoked_grant = worker.grant_store.get_grant(grant.grant_id)
    assert revoked_grant is not None
    assert revoked_grant.status == "revoked"
    assert "tampered" in (revoked_grant.revocation_reason or "") or "mismatch" in (revoked_grant.revocation_reason or "")


# ------------------------------------------------------------------
# 6, 7, 12. Perturbation Invariance (Protected Holdout & Excluded Tail)
# + Actual Constructed Agent Prompt Verification
# ------------------------------------------------------------------
def test_holdout_and_excluded_tail_perturbation_invariance_and_prompt_boundaries(tmp_path: Path) -> None:
    df_base = _make_multi_year_xauusd_h1(bars=600, tail_bars_after_cutoff=120, seed=77)
    cutoff = "2026-09-28T00:00:00Z"

    def _run_isolated(df_in: pd.DataFrame, sub_name: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        st = ResearchStorage(tmp_path / sub_name)
        mem = ResearchMemoryStore(st)
        cap_provider = PromptCapturingProvider(st)
        coord = ResearchCoordinatorAgent(memory=mem, nim_provider=cap_provider)
        out = coord.run_cycle(
            df_in,
            symbol="XAUUSD",
            timeframe="H1",
            dataset_ref="XAUUSD_H1_perturbation.parquet",
            dataset_id="ds-pert",
            dataset_sha256="a" * 64,
            experiment_id=f"exp-{sub_name}",
            seed=42,
            requested_provider="local_deterministic",
            strategy_override="ma_crossover",
            pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
            initial_equity=10000.0,
            fixed_lots=0.02,
            evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
            end_utc=cutoff,
            unlock_final_holdout=False,
        )
        return out, cap_provider.captured_calls

    base_out, base_prompts = _run_isolated(df_base, "base")

    # 1) Perturb EXCLUDED TAIL (>= 2026-09-28T00:00:00Z) violently (prices x 9.0, spread = 9999)
    df_tail_pert = df_base.copy()
    tail_mask = pd.to_datetime(df_tail_pert["timestamp_utc"], utc=True) >= pd.Timestamp(cutoff)
    assert int(tail_mask.sum()) == 120
    df_tail_pert.loc[tail_mask, ["open", "high", "low", "close"]] = (
        df_tail_pert.loc[tail_mask, ["open", "high", "low", "close"]] * 9.0 + 7777.0
    )
    df_tail_pert.loc[tail_mask, "spread"] = 9999
    tail_out, tail_prompts = _run_isolated(df_tail_pert, "tail_pert")

    # Eligible subset fingerprint, manifest, backtest metrics, multi-year report & ALL 5 agent prompts MUST match!
    assert base_out["evaluation_manifest"]["eligible_subset_fingerprint"] == tail_out["evaluation_manifest"]["eligible_subset_fingerprint"]
    assert base_out["backtest_summary"]["metrics"] == tail_out["backtest_summary"]["metrics"]
    assert base_out["out_of_sample_evaluation"]["in_sample"]["metrics"] == tail_out["out_of_sample_evaluation"]["in_sample"]["metrics"]
    assert base_out["out_of_sample_evaluation"]["validation"]["metrics"] == tail_out["out_of_sample_evaluation"]["validation"]["metrics"]
    assert base_out["multi_year_report"] == tail_out["multi_year_report"]
    assert base_prompts[0]["context_payload"]["statistics"] == tail_prompts[0]["context_payload"]["statistics"]
    assert base_prompts[2]["context_payload"]["authoritative_financial_facts"] == tail_prompts[2]["context_payload"]["authoritative_financial_facts"]
    assert base_prompts[3]["context_payload"] == tail_prompts[3]["context_payload"]

    # 2) Perturb PROTECTED HOLDOUT (final 20% of eligible subset: bars 480..599) violently!
    df_holdout_pert = df_base.copy()
    df_holdout_pert.loc[480:599, ["open", "high", "low", "close"]] = (
        df_holdout_pert.loc[480:599, ["open", "high", "low", "close"]] * 8.0 + 8888.0
    )
    df_holdout_pert.loc[480:599, "spread"] = 8888
    ho_out, ho_prompts = _run_isolated(df_holdout_pert, "holdout_pert")

    # Eligible subset fingerprint SHOULD change (since holdout bars changed inside eligible slice),
    # BUT every single training/validation metric, walk-forward, cost sensitivity, multi-year report,
    # AND every constructed agent prompt MUST be bit-for-bit identical!
    assert base_out["evaluation_manifest"]["eligible_subset_fingerprint"] != ho_out["evaluation_manifest"]["eligible_subset_fingerprint"]
    assert base_out["backtest_summary"]["metrics"] == ho_out["backtest_summary"]["metrics"]
    assert base_out["out_of_sample_evaluation"]["in_sample"]["metrics"] == ho_out["out_of_sample_evaluation"]["in_sample"]["metrics"]
    assert base_out["out_of_sample_evaluation"]["validation"]["metrics"] == ho_out["out_of_sample_evaluation"]["validation"]["metrics"]
    assert base_out["out_of_sample_evaluation"]["protected_holdout"] is None
    assert base_out["cost_sensitivity"] == ho_out["cost_sensitivity"]
    assert base_out["walk_forward"] == ho_out["walk_forward"]
    assert base_prompts[0]["context_payload"]["statistics"] == ho_prompts[0]["context_payload"]["statistics"]
    assert base_prompts[0]["context_payload"]["statistics"]["bar_count"] == 360  # Strictly 60% training of 600 eligible bars!
    assert base_prompts[2]["context_payload"]["authoritative_financial_facts"] == ho_prompts[2]["context_payload"]["authoritative_financial_facts"]
    assert base_prompts[3]["context_payload"] == ho_prompts[3]["context_payload"]
    # Verify neither 8888 nor 9999 nor protected holdout values leaked into ANY agent prompt!
    for p in ho_prompts:
        # A digest ID can contain the same digits by chance. Ignore only the
        # exact 12-digit hexadecimal ID format, never the underlying fields.
        serialized = re.sub(r"\bed-[0-9a-f]{12}\b", "", json.dumps(p["context_payload"]))
        assert "8888" not in serialized
        assert "9999" not in serialized


# ------------------------------------------------------------------
# 9, 10, 12. Temporal Memory Retrieval, Failed-Cycle & Derived Exclusion
# ------------------------------------------------------------------
def test_temporal_and_correction_aware_memory_retrieval_blocks_tail_and_failed_cycles(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    mem = ResearchMemoryStore(storage)

    # 1) Valid early pre-2025 training-safe entry (should be retrieved)
    e_valid = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="exp-early",
        summary="Early 2024 training-only observation.",
        data_period_start_utc="2022-01-01T00:00:00+00:00",
        data_period_end_utc="2024-06-01T00:00:00+00:00",
        evidence_classification="in_sample_safe",
    )

    # 2) Excluded-tail entry (Sept-Dec 2026) — MUST be excluded even if record timestamp were earlier!
    mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="exp-tail-2026",
        summary="Observation from excluded Sept-Dec 2026 tail.",
        data_period_start_utc="2026-09-28T00:00:00+00:00",
        data_period_end_utc="2026-12-25T00:00:00+00:00",
        evidence_classification="in_sample_safe",
    )

    # 3) Failed-cycle entry marked ineligible via V1.4.3C overlay (like job-326b689f5d)
    e_fail = mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="job-326b689f5d",
        summary="Failed cycle partial record.",
        data_period_start_utc="2023-01-01T00:00:00+00:00",
        data_period_end_utc="2023-06-01T00:00:00+00:00",
        evidence_classification="in_sample_safe",
    )
    mem.classify_failed_cycle_memory_entries(experiment_id="job-326b689f5d", reason="Failed cycle overlay test")

    # 4) Validation-only & holdout-derived entries
    mem.record(
        category="reviewer_finding",
        epistemic_label="reviewer_finding",
        agent="backtest-reviewer-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="exp-val-only",
        summary="Validation-only reviewer note.",
        data_period_start_utc="2023-01-01T00:00:00+00:00",
        data_period_end_utc="2024-01-01T00:00:00+00:00",
        evidence_classification="validation_only",
    )

    # 5) Missing temporal provenance entry (must fail closed when temporal barrier active!)
    mem.record(
        category="hypothesis",
        epistemic_label="ai_hypothesis",
        agent="market-analyst-agent",
        symbol="XAUUSD",
        timeframe="H1",
        experiment_id="exp-no-dates",
        summary="Entry lacking underlying period dates.",
        evidence_classification="in_sample_safe",
    )

    retrieved, audit = mem.retrieve_prior_findings_with_audit(
        symbol="XAUUSD",
        timeframe="H1",
        exclude_after_evidence_utc=datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc),
        exclude_tail_from_utc=datetime(2026, 9, 28, 0, 0, tzinfo=timezone.utc),
        exclude_holdout=True,
        quarantine_legacy=True,
    )
    assert [e.entry_id for e in retrieved] == [e_valid.entry_id]
    assert audit["excluded_corrected_ineligible_count"] == 1
    assert audit["excluded_tail_overlap_count"] == 1
    assert audit["excluded_validation_count"] == 1
    assert audit["excluded_missing_temporal_provenance_count"] == 1
    assert audit["underlying_interval_temporal_isolation_enforced"] is True


# ------------------------------------------------------------------
# 8 & 13. Multi-Year Backtest Scalability, Causal Features & Multi-Year Reporting
# ------------------------------------------------------------------
def test_multi_year_scalability_causal_features_and_section10_reporting(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    df = _make_multi_year_xauusd_h1(bars=6000, tail_bars_after_cutoff=200, seed=99)

    # Verify strict training feature causality
    causality = verify_strict_causality(df.iloc[:600].copy(), symbol="XAUUSD", timeframe="H1", split_index=400)
    assert causality["causality_verified"] is True

    mem = ResearchMemoryStore(storage)
    cap = PromptCapturingProvider(storage)
    coord = ResearchCoordinatorAgent(memory=mem, nim_provider=cap)

    t0 = time.perf_counter()
    out = coord.run_cycle(
        df,
        symbol="XAUUSD",
        timeframe="H1",
        dataset_ref="XAUUSD_H1_multiyear.parquet",
        dataset_id="ds-my",
        dataset_sha256="b" * 64,
        experiment_id="exp-multiyear-scale",
        seed=42,
        requested_provider="local_deterministic",
        strategy_override="ma_crossover",
        pinned_params={"fast_window": 20, "slow_window": 60, "allow_short": True},
        initial_equity=10000.0,
        fixed_lots=0.02,
        evaluation_mode=PROTOCOL_CHRONOLOGICAL_PRE_EXPOSURE,
        end_utc="2026-09-28T00:00:00Z",
        unlock_final_holdout=False,
    )
    elapsed_s = time.perf_counter() - t0
    assert elapsed_s < 15.0  # Well inside 660s deadline!

    myr = out["multi_year_report"]
    assert myr is not None
    assert myr["protected_holdout_published"] is False
    assert myr["protected_holdout_status"] == "locked"
    assert "long" in myr["combined_training_and_validation"]["long_short_breakdown"]
    assert "short" in myr["combined_training_and_validation"]["long_short_breakdown"]
    assert len(myr["calendar_year_breakdown"]) >= 1
    assert myr["calendar_year_breakdown"][0]["summary_type"] == "calendar_year"
    assert myr["causal_regime_performance"]["strictly_causal"] is True
    assert "non_additivity_disclosure" in myr and "warm-up" in myr["non_additivity_disclosure"]
    assert "swap" in myr["omitted_execution_constraints_disclosure"].lower()
