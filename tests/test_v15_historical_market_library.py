"""V1.5 Offline Regression Tests — Historical Market Library Expansion (Section 20).

Strict offline guarantees:
  - Uses synthetic OHLCV fixtures and isolated pytest tmp_path roots ONLY.
  - Zero live MT5 terminal dependency, zero NVIDIA network calls, zero modifications to E:\\CONFLUENCE-DATA.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
from engine.data.acquisition import AcquisitionQuotaExceededError, HistoricalAcquisitionManager
from engine.data.market_library import HistoricalExposureEntry, HistoricalMarketLibrary
from engine.data.normalization import normalize_mt5_rates
from engine.data.validation import evaluate_historical_quality
from engine.features.regime_features import extract_causal_regime_features, verify_strict_causality
from engine.storage import ResearchStorage


def _make_mt5_rates(
    start_utc: datetime,
    bars: int,
    step_seconds: int = 3600,
    *,
    base_price: float = 1.1000,
    spread_val: int = 12,
    skip_weekdays: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ts = start_utc
    price = base_price
    rng = np.random.default_rng(42)
    while len(rows) < bars:
        if skip_weekdays and ts.weekday() in (5, 6):
            ts += timedelta(seconds=step_seconds)
            continue
        delta = float(rng.normal(0.0, 0.0012 if base_price < 10 else 2.5))
        o = price
        c = max(0.0001, o + delta)
        h = max(o, c) + abs(delta) * 0.4 + (0.0002 if base_price < 10 else 0.5)
        l = max(0.0001, min(o, c) - abs(delta) * 0.4 - (0.0002 if base_price < 10 else 0.5))
        rows.append(
            {
                "time": int(ts.timestamp()),
                "open": round(o, 5 if base_price < 10 else 2),
                "high": round(h, 5 if base_price < 10 else 2),
                "low": round(l, 5 if base_price < 10 else 2),
                "close": round(c, 5 if base_price < 10 else 2),
                "tick_volume": 120 + (len(rows) % 30),
                "spread": int(spread_val),
                "real_volume": 0,
            }
        )
        price = c
        ts += timedelta(seconds=step_seconds)
    return rows


class FakeMT5Module:
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408

    def __init__(
        self,
        rates_by_key: dict[tuple[str, int], list[dict[str, Any]]],
        *,
        maxbars: int = 100000,
        simulate_maxbars_anchor: bool = False,
        symbol_spec_overrides: dict[str, dict[str, Any]] | None = None,
        duplicate_boundary_bar: bool = False,
    ) -> None:
        self.rates_by_key = rates_by_key
        self.maxbars = maxbars
        self.simulate_maxbars_anchor = simulate_maxbars_anchor
        self.symbol_spec_overrides = symbol_spec_overrides or {}
        self.duplicate_boundary_bar = duplicate_boundary_bar
        self.copy_range_calls: list[tuple[str, int, int, int]] = []
        self._initialized = False

    def initialize(self) -> bool:
        self._initialized = True
        return True

    def shutdown(self) -> None:
        self._initialized = False

    def version(self) -> tuple[int, int, str]:
        return (500, 4800, "FakeMT5")

    def last_error(self) -> tuple[int, str]:
        return (1, "Success")

    def terminal_info(self) -> Any:
        return SimpleNamespace(
            name="MetaTrader 5",
            company="MetaQuotes Ltd.",
            build=4800,
            maxbars=self.maxbars,
            connected=True,
            trade_allowed=False,
        )

    def account_info(self) -> Any:
        return SimpleNamespace(
            server="FakeBroker-Demo",
            currency="USD",
            leverage=100,
            trade_mode=0,
        )

    def symbols_get(self, pattern: str = "*") -> list[Any]:
        return [SimpleNamespace(name=sym) for sym in sorted({k[0] for k in self.rates_by_key})]

    def symbol_info(self, symbol: str) -> Any:
        sym = symbol.upper()
        if sym == "XAUUSD":
            base = dict(
                name="XAUUSD",
                path="Metals\\XAUUSD",
                visible=True,
                digits=2,
                point=0.01,
                trade_contract_size=100.0,
                trade_tick_size=0.01,
                trade_tick_value=1.0,
                currency_base="XAU",
                currency_profit="USD",
                volume_min=0.01,
                volume_max=100.0,
                volume_step=0.01,
            )
        else:
            base = dict(
                name=sym,
                path=f"Forex\\{sym}",
                visible=True,
                digits=5,
                point=1e-5,
                trade_contract_size=100000.0,
                trade_tick_size=1e-5,
                trade_tick_value=1.0,
                currency_base="EUR",
                currency_profit="USD",
                volume_min=0.01,
                volume_max=500.0,
                volume_step=0.01,
            )
        base.update(self.symbol_spec_overrides.get(sym, {}))
        return SimpleNamespace(**base)

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        return True

    def copy_rates_range(self, symbol: str, tf: int, start_dt: datetime, end_dt: datetime) -> list[dict[str, Any]]:
        s_ep = int(start_dt.timestamp())
        e_ep = int(end_dt.timestamp())
        self.copy_range_calls.append((symbol, tf, s_ep, e_ep))
        all_rows = self.rates_by_key.get((symbol.upper(), tf), [])
        in_win = [r for r in all_rows if s_ep <= int(r["time"]) <= e_ep]
        if in_win and self.duplicate_boundary_bar:
            # Deliberately emit a duplicate timestamp inside the returned chunk
            in_win = in_win + [dict(in_win[-1])]
        if not in_win and self.simulate_maxbars_anchor and all_rows:
            # Emulate MT5's real behavior when requesting older than terminal maxbars:
            # returns the single earliest available bar whose time > end_dt!
            return [dict(all_rows[0])]
        return in_win

    # Forbidden methods present on real MT5 module — must NEVER be callable via adapter
    def order_send(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("FORBIDDEN order_send invoked!")

    def login(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("FORBIDDEN login invoked!")


# ------------------------------------------------------------------
# 1. Read-Only MT5 Adapter Restrictions
# ------------------------------------------------------------------
def test_mt5_readonly_adapter_blocks_trading_and_login() -> None:
    fake = FakeMT5Module({})
    adapter = MT5ReadOnlyAdapter(mt5_module=fake)

    for forbidden in ("order_send", "order_check", "positions_get", "orders_get", "login", "history_deals_get", "unknown_mutate"):
        with pytest.raises(PermissionError):
            adapter._call(forbidden)

    # Read-only coverage discovery works safely
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    rows = _make_mt5_rates(now - timedelta(days=400), bars=400, step_seconds=14400)
    fake.rates_by_key[("EURUSD", FakeMT5Module.TIMEFRAME_H4)] = rows
    disc = adapter.discover_historical_coverage(symbols=("EURUSD",), timeframes=("H4",), max_years=2, now_utc=now)
    assert disc["ok"] is True
    assert disc["read_only_enforced"] is True
    assert disc["trading_enabled"] is False
    assert disc["broker_account"]["server"] == "FakeBroker-Demo"
    assert disc["coverage"]["EURUSD"]["timeframes"]["H4"]["estimated_bars"] == 400


# ------------------------------------------------------------------
# 2, 3, 4, 5, 6, 11. Chunked Acquisition, Duplicates, Interruption Recovery,
# Atomic Publication, Checksum Verification & Dataset Version Preservation
# ------------------------------------------------------------------
def test_chunked_acquisition_dedup_interruption_recovery_version_preservation_and_checksum(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    # Seed an existing v1 88-day regression dataset first and record its exact SHA-256
    v1_rows = _make_mt5_rates(datetime(2026, 9, 28, 0, 0, tzinfo=timezone.utc), bars=200, step_seconds=3600, spread_val=0)
    v1_raw = pd.DataFrame(v1_rows)
    v1_norm = normalize_mt5_rates(v1_raw, symbol="EURUSD", timeframe="H1")
    v1_proc, v1_q = evaluate_historical_quality(v1_norm, symbol="EURUSD", timeframe="H1", now_utc=now)
    v1_manifest = storage.save_market_dataset(
        raw_df=v1_raw,
        processed_df=v1_proc,
        symbol="EURUSD",
        timeframe="H1",
        source="mt5",
        validation_report=v1_q["base_validation"],
        provenance={"adapter": "test"},
    )
    v1_sha_before = storage.compute_sha256(Path(v1_manifest["storage_path"]))

    # Prepare a multi-chunk (~400-day) H1 archive with deliberate chunk-boundary duplicate bars + maxbars anchor
    h1_start = now - timedelta(days=420)
    h1_rows = _make_mt5_rates(h1_start, bars=2400, step_seconds=3600, spread_val=0)
    fake = FakeMT5Module(
        {("EURUSD", FakeMT5Module.TIMEFRAME_H1): h1_rows},
        simulate_maxbars_anchor=True,
        duplicate_boundary_bar=True,
    )
    adapter = MT5ReadOnlyAdapter(mt5_module=fake)
    mgr = HistoricalAcquisitionManager(storage, adapter=adapter, storage_quota_mb=2048, retry_backoff_seconds=0.0)

    # First run: deliberately interrupt after 2 chunks
    res_part = mgr.acquire(
        symbols=("EURUSD",),
        timeframes=("H1",),
        target_years=2,
        chunk_days_overrides={"H1": 90},
        job_id="acq-resume-test",
        now_utc=now,
        stop_after_chunks=2,
    )
    assert res_part["interrupted_for_resume"] is True
    assert res_part["checkpoint"]["status"] == "interrupted"
    assert len(res_part["checkpoint"]["published_datasets"]) == 0
    # Verify NO partial dataset was promoted to market_data/processed
    processed_parquets_mid = list((tmp_path / "market_data" / "processed").glob("*.parquet"))
    assert len(processed_parquets_mid) == 1  # only the original v1 baseline!

    # Test pause -> resume control signal
    cp_paused = mgr.control("acq-resume-test", "pause")
    assert cp_paused["status"] == "paused"
    cp_resumable = mgr.control("acq-resume-test", "resume")
    assert cp_resumable["status"] == "resumable"

    calls_before_resume = len(fake.copy_range_calls)
    res_full = mgr.acquire(
        symbols=("EURUSD",),
        timeframes=("H1",),
        target_years=2,
        chunk_days_overrides={"H1": 90},
        resume_job_id="acq-resume-test",
        now_utc=now,
    )
    assert res_full["ok"] is True
    assert res_full["status"] == "completed"
    assert res_full["published_count"] == 1
    assert res_full["auto_research_triggered"] is False
    # Resumed run did NOT re-download the first 2 completed chunks
    assert len(fake.copy_range_calls) > calls_before_resume
    assert len(fake.copy_range_calls) < calls_before_resume + 10

    pub = res_full["published_datasets"][0]
    assert pub["dataset_version"] == 2
    assert v1_sha_before in pub["parent_dataset_sha256s"]
    assert pub["bar_count"] == 2400
    assert pub["deduplicated_chunk_overlap_rows"] > 0
    assert pub["spread_quality_grade"] == "all_zero_fallback_required"
    assert pub["compression"] == "zstd"

    # Original v1 dataset preserved byte-for-byte untouched
    assert storage.compute_sha256(Path(v1_manifest["storage_path"])) == v1_sha_before
    # No leftover .tmp files in processed/
    assert list((tmp_path / "market_data" / "processed").glob("*.tmp*")) == []

    # Re-running identical acquisition detects duplicate SHA-256 and refuses duplicate registration
    res_dup = mgr.acquire(
        symbols=("EURUSD",),
        timeframes=("H1",),
        target_years=2,
        chunk_days_overrides={"H1": 90},
        now_utc=now,
    )
    assert res_dup["ok"] is True
    assert res_dup["published_count"] == 0
    assert res_dup["duplicate_skipped_count"] == 1

    # Checksum verification succeeds on intact dataset and fails on tampered bytes
    v_ok = mgr.verify_existing_dataset(
        storage_path=pub["storage_path"],
        symbol="EURUSD",
        timeframe="H1",
        expected_sha256=pub["sha256"],
    )
    assert v_ok["ok"] is True
    assert v_ok["checksum_verified"] is True

    v_bad = mgr.verify_existing_dataset(
        storage_path=pub["storage_path"],
        symbol="EURUSD",
        timeframe="H1",
        expected_sha256="0" * 64,
    )
    assert v_bad["ok"] is False
    assert v_bad["checksum_verified"] is False


# ------------------------------------------------------------------
# 7, 8, 9, 10. Invalid OHLC Quarantine, Missing-Data No Forward-Fill,
# Spread Quality Classification, and 4-Category Gap Classification
# ------------------------------------------------------------------
def test_invalid_ohlc_and_metadata_mismatch_quarantined_never_promoted(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    bad_rows = _make_mt5_rates(now - timedelta(days=30), bars=100, step_seconds=3600, base_price=2600.0, spread_val=35)
    # Corrupt bar 10: high < low
    bad_rows[10]["high"] = 2500.0
    bad_rows[10]["low"] = 2700.0

    fake = FakeMT5Module({("XAUUSD", FakeMT5Module.TIMEFRAME_H1): bad_rows})
    mgr = HistoricalAcquisitionManager(storage, adapter=MT5ReadOnlyAdapter(mt5_module=fake), retry_backoff_seconds=0.0)
    res = mgr.acquire(symbols=("XAUUSD",), timeframes=("H1",), target_years=1, now_utc=now)

    assert res["published_count"] == 0
    assert res["quarantined_count"] == 1
    assert res["quarantined_datasets"][0]["quality_status"] == "quarantined"
    assert res["quarantined_datasets"][0]["research_eligibility"] == "quarantined"
    # Verify quarantined file is NOT in market_data/processed!
    assert list((tmp_path / "market_data" / "processed").glob("*.parquet")) == []
    assert len(list((tmp_path / "market_data" / "quarantined").glob("*.parquet"))) == 1

    # Also test instrument metadata mismatch causes fatal quarantine
    good_rows = _make_mt5_rates(now - timedelta(days=30), bars=50, step_seconds=3600, base_price=2600.0, spread_val=35)
    fake_bad_spec = FakeMT5Module(
        {("XAUUSD", FakeMT5Module.TIMEFRAME_H1): good_rows},
        symbol_spec_overrides={"XAUUSD": {"trade_contract_size": 999.0}},
    )
    mgr2 = HistoricalAcquisitionManager(storage, adapter=MT5ReadOnlyAdapter(mt5_module=fake_bad_spec), retry_backoff_seconds=0.0)
    res2 = mgr2.acquire(symbols=("XAUUSD",), timeframes=("H1",), target_years=1, now_utc=now)
    assert res2["published_count"] == 0
    assert res2["quarantined_count"] == 1
    assert "contract_size" in res2["quarantined_datasets"][0]["quarantine_reason"]


def test_gap_classification_spread_integrity_and_no_forward_fill() -> None:
    # Build H1 bars containing:
    #  - normal hourly steps
    #  - daily rollover gap (22:00 UTC -> 00:00 UTC next day = 2h)
    #  - weekend closure gap (Fri 21:00 UTC -> Sun 22:00 UTC = 49h)
    #  - Christmas holiday gap (Thu 2025-12-24 18:00 -> Fri 2025-12-26 01:00 = 31h)
    #  - unexplained mid-week intraday gap (Tue 2025-12-09 10:00 -> Tue 2025-12-09 15:00 = 5h)
    timestamps = [
        datetime(2025, 12, 8, 21, 0, tzinfo=timezone.utc),
        datetime(2025, 12, 8, 22, 0, tzinfo=timezone.utc),
        datetime(2025, 12, 9, 0, 0, tzinfo=timezone.utc),   # daily rollover (2h)
        datetime(2025, 12, 9, 9, 0, tzinfo=timezone.utc),   # unexplained (9h)
        datetime(2025, 12, 9, 10, 0, tzinfo=timezone.utc),
        datetime(2025, 12, 9, 15, 0, tzinfo=timezone.utc),  # unexplained (5h)
        datetime(2025, 12, 12, 21, 0, tzinfo=timezone.utc), # unexplained multi-day (3d)
        datetime(2025, 12, 14, 22, 0, tzinfo=timezone.utc), # weekend gap (49h Fri->Sun)
        datetime(2025, 12, 24, 18, 0, tzinfo=timezone.utc), # unexplained
        datetime(2025, 12, 26, 1, 0, tzinfo=timezone.utc),  # holiday closure (Christmas Dec 25)
    ]
    spreads = [25, 220, 35, 30, 32, 260, 28, 30, 35, 40]  # 220 at rollover 22:00, 260 intraday at 15:00
    raw = pd.DataFrame(
        [
            {
                "time": int(ts.timestamp()),
                "open": 2650.0,
                "high": 2655.0,
                "low": 2645.0,
                "close": 2652.0,
                "tick_volume": 100,
                "real_volume": 0,
                "spread": sp,
            }
            for ts, sp in zip(timestamps, spreads)
        ]
    )
    norm = normalize_mt5_rates(raw, symbol="XAUUSD", timeframe="H1")
    proc, q = evaluate_historical_quality(
        norm,
        symbol="XAUUSD",
        timeframe="H1",
        raw_df=raw,
        now_utc=datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc),
    )

    assert q["is_valid"] is True
    assert q["missing_bars_fabricated"] is False
    assert q["prices_forward_filled"] is False
    # Exact input row count preserved (zero fabricated/forward-filled bars!)
    assert len(proc) == len(timestamps)
    gc = q["gap_classification"]
    assert gc["weekend_gap_count"] == 1
    assert gc["holiday_gap_count"] == 1
    assert gc["daily_rollover_gap_count"] == 1
    assert gc["unexplained_gap_count"] >= 2

    # Extreme spreads preserved and split between rollover vs intraday
    si = q["spread_integrity"]
    assert si["spread_quality_grade"] == "recorded_with_extreme_observations"
    assert si["extreme_spread_bar_count"] == 2
    assert si["rollover_window_extreme_spread_count"] == 1
    assert si["intraday_extreme_spread_count"] == 1
    assert si["extreme_observations_preserved"] is True
    assert int(proc["spread"].max()) == 260  # never clipped or deleted!


# ------------------------------------------------------------------
# 12 & 13. Overlapping Historical Exposure & Cross-Timeframe / Cross-Instrument Protection
# ------------------------------------------------------------------
def test_overlapping_exposure_cross_timeframe_and_cross_instrument_protection(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    lib = HistoricalMarketLibrary(storage)

    # Record prior EURUSD H1 holdout/research exposure on 2026-09-28..2026-12-25
    lib.record_exposure_entry(
        HistoricalExposureEntry(
            exposure_id="exp-eurusd-h1-baseline",
            symbol="EURUSD",
            timeframe="H1",
            broker_source="mt5:MetaQuotes-Demo",
            period_start_utc="2026-09-28T00:00:00+00:00",
            period_end_utc="2026-12-25T00:00:00+00:00",
            dataset_id="old-uuid",
            dataset_sha256="a" * 64,
            experiment_id="exp-v132",
            evidence_origin="v132_regression_70_30",
            exposure_types=["training", "validation", "holdout", "derived_evidence"],
            human_or_model_access="ai_and_operator",
        )
    )

    # 1) Brand-new EURUSD H1 5-year archive with DIFFERENT SHA-256 ending 2026-12-25
    eval_same = lib.evaluate_protected_partition_eligibility(
        symbol="EURUSD",
        timeframe="H1",
        period_start_utc="2021-12-27T00:00:00+00:00",
        period_end_utc="2026-12-25T00:00:00+00:00",
        bar_count=31000,
        dataset_sha256="b" * 64,
    )
    assert eval_same["naive_final_20pct_independent"] is False
    assert eval_same["naive_final_20pct_overlaps_prior_exposure"] is True
    assert eval_same["research_eligibility"] == "research_ready_overlapping_tail_requires_protocol"
    assert eval_same["pre_exposure_chronological_alternative"] is not None
    assert eval_same["pre_exposure_chronological_alternative"]["confluence_ai_unexposed_holdout"] is True
    assert eval_same["pre_exposure_chronological_alternative"]["requires_operator_approval"] is True

    # 2) Cross-timeframe check: EURUSD M15 ending 2026-12-25 MUST detect EURUSD H1 overlap!
    eval_m15 = lib.evaluate_protected_partition_eligibility(
        symbol="EURUSD",
        timeframe="M15",
        period_start_utc="2022-12-15T10:00:00+00:00",
        period_end_utc="2026-12-25T00:00:00+00:00",
        bar_count=100000,
        dataset_sha256="c" * 64,
    )
    assert eval_m15["naive_final_20pct_overlaps_prior_exposure"] is True
    assert eval_m15["naive_holdout_exposure_audit"]["cross_timeframe_same_symbol_overlap"] is True

    # 3) Conservative cross-instrument check: XAUUSD H4 ending 2026-12-25 flags shared USD macro window!
    eval_xau = lib.evaluate_protected_partition_eligibility(
        symbol="XAUUSD",
        timeframe="H4",
        period_start_utc="2021-12-27T00:00:00+00:00",
        period_end_utc="2026-12-25T00:00:00+00:00",
        bar_count=7744,
        dataset_sha256="d" * 64,
    )
    assert eval_xau["naive_final_20pct_overlaps_prior_exposure"] is True
    assert eval_xau["naive_holdout_exposure_audit"]["conservative_cross_instrument_overlap"] is True


# ------------------------------------------------------------------
# 14. Future-Data Leakage Prevention in Causal Market-Regime Features
# ------------------------------------------------------------------
def test_causal_regime_features_prevent_future_data_leakage() -> None:
    rows = _make_mt5_rates(datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc), bars=250, step_seconds=3600, base_price=2600.0, spread_val=30)
    df = normalize_mt5_rates(pd.DataFrame(rows), symbol="XAUUSD", timeframe="H1")

    causality = verify_strict_causality(df, symbol="XAUUSD", timeframe="H1", split_index=180)
    assert causality["causality_verified"] is True
    assert causality["mismatched_columns"] == []

    # Verify training_end_utc hard boundary excludes all future bars before feature extraction
    cutoff = df["timestamp_utc"].iloc[149].isoformat()
    extracted = extract_causal_regime_features(df, symbol="XAUUSD", timeframe="H1", training_end_utc=cutoff)
    assert extracted["summary"]["bars_processed"] == 150
    assert extracted["summary"]["excluded_future_bars_after_cutoff"] == 100
    assert extracted["summary"]["inferred_regime_distribution_heuristic_only"]["heuristic_descriptive_only"] is True
    assert extracted["summary"]["inferred_regime_distribution_heuristic_only"]["predictive_advantage_unproven"] is True


# ------------------------------------------------------------------
# 15. Storage Quota Enforcement (Fail-Closed, Never Silently Increased)
# ------------------------------------------------------------------
def test_storage_quota_enforcement_fails_closed(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    # Write a 2 MB dummy blob inside data root
    (tmp_path / "logs" / "dummy.bin").write_bytes(b"0" * (2 * 1024 * 1024))

    fake = FakeMT5Module({})
    # Explicit tiny quota of 1 MB -> must refuse acquisition immediately without increasing quota!
    mgr = HistoricalAcquisitionManager(storage, adapter=MT5ReadOnlyAdapter(mt5_module=fake), storage_quota_mb=1)
    with pytest.raises(AcquisitionQuotaExceededError):
        mgr.acquire(symbols=("EURUSD",), timeframes=("H4",), target_years=1)
    assert mgr.effective_storage_quota_mb() == 1
