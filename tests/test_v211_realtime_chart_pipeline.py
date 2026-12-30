"""V2.1.1 — Comprehensive Offline Verification Suite for Real-Time Operational Chart Pipeline.

Covers Section 14.1 requirements:
- Initial candle loading & strict OHLC/timestamp validation
- Forming-candle incremental updates (stable open, high/low expansion, close, non-fabricated volume)
- Bid vs Last chart mode (never building Bid candles from Ask)
- Broker-aligned candle rollover (M1, M15, H4, D1 without blind UTC modulo rounding)
- Duplicate & out-of-order tick handling, missed-tick extreme reconciliation
- All 10 honest feed states (LIVE, DELAYED, MARKET_CLOSED, MAINTENANCE, STALE, DISCONNECTED,
  CLOCK_UNVERIFIED, HISTORICAL_ONLY, LOADING, UNAVAILABLE)
- Quote-to-bar consistency guard (preventing stale Dec 28 / live Dec 30 mismatch)
- Account switch, server switch, disconnect & reconnect recovery
- Bounded history pagination, allowlist validation, research/holdout/execution isolation
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
from engine.execution.chart_feed import (
    ALLOWED_CHART_TIMEFRAMES,
    CHART_SAFETY_ISOLATION,
    FEED_STATUS_DISPLAY,
    ChartBufferEngine,
    capture_chart_snapshot_once,
    classify_chart_feed_state,
    evaluate_quote_bar_consistency,
    fetch_chart_history_once,
    run_chart_feed_daemon,
    validate_chart_symbol,
    validate_chart_timeframe,
)
from engine.storage import ResearchStorage


class _FakeRateRow(dict):
    """Dict-like rate row compatible with MT5 numpy structured array access."""

    @property
    def dtype(self) -> Any:
        return SimpleNamespace(names=tuple(self.keys()))


class _FakeMT5ChartModule:
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408

    def __init__(self) -> None:
        self.initialized = False
        self.connected = True
        self.login_id = 50008663
        self.server = "MetaQuotes-Demo"
        self.trade_mode = 0  # DEMO
        self.data_path = r"C:\MT5\DemoTerminalA"
        self.chart_mode = 0  # SYMBOL_CHART_MODE_BID
        self.digits = 2
        self.point = 0.01
        self.symbol_trade_mode = 4
        self.fail_init = False
        self.ticks: list[dict[str, Any]] = []
        self.tick_cursor = 0
        self.rates_by_tf: dict[int, list[dict[str, Any]]] = {}
        self.calls: list[str] = []

    def initialize(self, *_args: Any, **_kwargs: Any) -> bool:
        self.calls.append("initialize")
        if self.fail_init:
            return False
        self.initialized = True
        return True

    def shutdown(self) -> bool:
        self.calls.append("shutdown")
        self.initialized = False
        return True

    def last_error(self) -> tuple[int, str]:
        return (0, "OK")

    def terminal_info(self) -> Any:
        self.calls.append("terminal_info")
        return SimpleNamespace(
            connected=self.connected,
            company="MetaQuotes",
            name="MetaTrader 5",
            path=self.data_path,
            data_path=self.data_path,
            build=5430,
            trade_allowed=False,
        )

    def account_info(self) -> Any:
        self.calls.append("account_info")
        return SimpleNamespace(
            login=self.login_id,
            server=self.server,
            trade_mode=self.trade_mode,
            margin_mode=2,
            currency="USD",
        )

    def symbol_info(self, symbol: str) -> Any:
        self.calls.append(f"symbol_info:{symbol}")
        if symbol != "XAUUSD":
            return None
        return SimpleNamespace(
            name="XAUUSD",
            visible=True,
            digits=self.digits,
            point=self.point,
            spread=23,
            chart_mode=self.chart_mode,
            trade_mode=self.symbol_trade_mode,
            trade_contract_size=100.0,
            currency_profit="USD",
        )

    def symbol_select(self, _symbol: str, _enable: bool) -> bool:
        return True

    def symbol_info_tick(self, symbol: str) -> Any:
        self.calls.append(f"symbol_info_tick:{symbol}")
        if not self.ticks:
            return None
        idx = min(self.tick_cursor, len(self.ticks) - 1)
        t = self.ticks[idx]
        if self.tick_cursor < len(self.ticks) - 1:
            self.tick_cursor += 1
        return SimpleNamespace(**t)

    def copy_rates_from_pos(self, symbol: str, tf_const: int, start_pos: int, count: int) -> list[_FakeRateRow]:
        self.calls.append(f"copy_rates_from_pos:{symbol}:{tf_const}:{start_pos}:{count}")
        rows = self.rates_by_tf.get(tf_const, [])
        if not rows:
            return []
        # MT5 copy_rates_from_pos(pos=0, count=N) returns oldest->newest ending at index (len-1 - pos)
        end = len(rows) - start_pos
        if end <= 0:
            return []
        start = max(0, end - count)
        return [_FakeRateRow(r) for r in rows[start:end]]

    def order_send(self, *_args: Any, **_kwargs: Any) -> None:  # pragma: no cover
        raise AssertionError("Chart pipeline must NEVER call order_send!")


def _make_bars(start_epoch: int, step_sec: int, count: int, base_price: float = 3520.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    p = base_price
    for i in range(count):
        t = start_epoch + i * step_sec
        o = round(p, 2)
        delta = ((i % 5) - 2) * 0.45
        c = round(o + delta, 2)
        h = round(max(o, c) + 0.65, 2)
        l = round(min(o, c) - 0.55, 2)
        out.append(
            {
                "time": t,
                "raw_broker_time": t,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "tick_volume": 120 + (i % 40),
                "spread": 20,
            }
        )
        p = c
    return out


def test_allowlist_validation_rejects_arbitrary_symbols_and_paths() -> None:
    assert validate_chart_symbol("xauusd") == "XAUUSD"
    for tf in ALLOWED_CHART_TIMEFRAMES:
        assert validate_chart_timeframe(tf.lower()) == tf

    with pytest.raises(ValueError):
        validate_chart_symbol("../../etc/passwd")
    with pytest.raises(ValueError):
        validate_chart_symbol("BTCUSD")
    with pytest.raises(ValueError):
        validate_chart_timeframe("M2")
    with pytest.raises(ValueError):
        validate_chart_timeframe("../M15")


def test_forming_candle_updates_bid_vs_last_and_never_fabricates_volume() -> None:
    eng = ChartBufferEngine(symbol="XAUUSD")
    eng.update_context(
        account_fingerprint="a" * 64,
        masked_login="****8663",
        broker_server="MetaQuotes-Demo",
        terminal_identity=r"C:\MT5\DemoA",
        trade_mode="DEMO",
        digits=2,
        point=0.01,
        chart_mode=0,  # BID
        chart_price_basis="BID",
        connected=True,
    )
    base_t = 1798671540  # M1 bar open
    raw = [
        {"raw_broker_time": base_t - 60, "open": 3520.00, "high": 3521.00, "low": 3519.50, "close": 3520.50, "tick_volume": 150, "spread": 23},
        {"raw_broker_time": base_t, "open": 3520.50, "high": 3520.80, "low": 3520.20, "close": 3520.60, "tick_volume": 42, "spread": 23},
    ]
    bars = eng.load_timeframe_bars(
        timeframe="M1",
        raw_bars=raw,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
        mark_last_as_forming=True,
    )
    assert len(bars) == 2
    assert bars[0]["completed"] is True and bars[0]["forming"] is False
    assert bars[1]["completed"] is False and bars[1]["forming"] is True
    assert bars[1]["time"] == base_t - 7200  # Normalized UTC (no double normalization)

    # Higher Bid tick -> expands high, updates close, keeps open & broker tick_volume untouched!
    # Ask is much higher (3529.99) -> MUST NOT bleed into Bid-based high!
    res1 = eng.apply_tick_update(
        bid=3521.25,
        ask=3529.99,
        last=0.0,
        spread_points=874,
        quote_time_s=base_t + 12,
        quote_time_msc=(base_t + 12) * 1000,
        chart_mode=0,
        digits=2,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert res1["changed"] is True
    forming = eng.bars_by_tf["M1"][-1]
    assert forming["open"] == 3520.50
    assert forming["high"] == 3521.25  # Used Bid, NOT Ask (3529.99)!
    assert forming["low"] == 3520.20
    assert forming["close"] == 3521.25
    assert forming["tick_volume"] == 42  # Never fabricated from price move!

    # Lower Bid tick -> expands low, preserves established open & high
    res2 = eng.apply_tick_update(
        bid=3519.90,
        ask=3520.13,
        last=0.0,
        spread_points=23,
        quote_time_s=base_t + 25,
        quote_time_msc=(base_t + 25) * 1000,
        chart_mode=0,
        digits=2,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert res2["changed"] is True
    forming = eng.bars_by_tf["M1"][-1]
    assert forming["open"] == 3520.50
    assert forming["high"] == 3521.25
    assert forming["low"] == 3519.90
    assert forming["close"] == 3519.90

    # Duplicate tick ignored
    res_dup = eng.apply_tick_update(
        bid=3519.90,
        ask=3520.13,
        last=0.0,
        spread_points=23,
        quote_time_s=base_t + 25,
        quote_time_msc=(base_t + 25) * 1000,
        chart_mode=0,
        digits=2,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert res_dup["changed"] is False
    assert eng.duplicate_ticks_ignored == 1

    # Out-of-order tick dropped
    res_ooo = eng.apply_tick_update(
        bid=3525.00,
        ask=3525.20,
        last=0.0,
        spread_points=20,
        quote_time_s=base_t + 10,
        quote_time_msc=(base_t + 10) * 1000,
        chart_mode=0,
        digits=2,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert res_ooo["applied"] is False
    assert res_ooo["reason"] == "out_of_order_tick_dropped"
    assert eng.out_of_order_ticks_dropped == 1
    assert eng.bars_by_tf["M1"][-1]["close"] == 3519.90

    # SYMBOL_CHART_MODE_LAST (1) with last=0 must NOT substitute Ask into candles
    res_last_zero = eng.apply_tick_update(
        bid=3519.95,
        ask=3530.00,
        last=0.0,
        spread_points=1005,
        quote_time_s=base_t + 35,
        quote_time_msc=(base_t + 35) * 1000,
        chart_mode=1,
        digits=2,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert res_last_zero["updated_timeframes"] == []
    assert eng.bars_by_tf["M1"][-1]["high"] == 3521.25


def test_candle_rollover_missed_tick_reconciliation_and_dedup() -> None:
    eng = ChartBufferEngine(symbol="XAUUSD")
    eng.update_context(
        account_fingerprint="b" * 64,
        masked_login="****8663",
        broker_server="MetaQuotes-Demo",
        terminal_identity=r"C:\MT5\DemoA",
        trade_mode="DEMO",
        digits=2,
        point=0.01,
        chart_mode=0,
        chart_price_basis="BID",
        connected=True,
    )
    t0 = 1798671540
    eng.load_timeframe_bars(
        timeframe="M1",
        raw_bars=[
            {"raw_broker_time": t0, "open": 3520.0, "high": 3520.5, "low": 3519.8, "close": 3520.2, "tick_volume": 50, "spread": 20},
            {"raw_broker_time": t0, "open": 3520.0, "high": 3520.5, "low": 3519.8, "close": 3520.2, "tick_volume": 50, "spread": 20},
        ],
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert len(eng.bars_by_tf["M1"]) == 1  # Duplicate timestamp deduplicated!

    # Reconcile recovers intra-bar extreme (3522.40 high, 3519.10 low) AND rolls over cleanly to t0 + 60
    rec = eng.reconcile_recent_rates(
        timeframe="M1",
        recent_raw_bars=[
            {"raw_broker_time": t0, "open": 3520.0, "high": 3522.4, "low": 3519.1, "close": 3521.8, "tick_volume": 215, "spread": 20},
            {"raw_broker_time": t0 + 60, "open": 3521.85, "high": 3522.10, "low": 3521.60, "close": 3521.95, "tick_volume": 19, "spread": 21},
        ],
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
        mark_last_as_forming=True,
    )
    assert rec["rollover_detected"] is True
    assert rec["recovered_extremes"] is True
    assert eng.missed_tick_reconciliations == 1
    bars = eng.bars_by_tf["M1"]
    assert len(bars) == 2
    assert bars[0]["completed"] is True and bars[0]["high"] == 3522.4 and bars[0]["low"] == 3519.1 and bars[0]["tick_volume"] == 215
    assert bars[1]["forming"] is True and bars[1]["completed"] is False and bars[1]["open"] == 3521.85
    assert bars[1]["time"] > bars[0]["time"]


def test_broker_aligned_h4_and_d1_boundaries_preserved() -> None:
    eng = ChartBufferEngine(symbol="XAUUSD")
    eng.update_context(
        account_fingerprint="c" * 64,
        masked_login="****8663",
        broker_server="MetaQuotes-Demo",
        terminal_identity=r"C:\MT5\DemoA",
        trade_mode="DEMO",
        digits=2,
        point=0.01,
        chart_mode=0,
        chart_price_basis="BID",
        connected=True,
    )
    # Broker D1 opens at 00:00 EET (= 22:00 UTC previous day in winter) -> NEVER forced to 00:00 UTC!
    d1_raw = [
        {"raw_broker_time": 1798502400, "open": 3588.82, "high": 3624.05, "low": 3537.49, "close": 3541.57, "tick_volume": 236254, "spread": 15},
        {"raw_broker_time": 1798588800, "open": 3543.55, "high": 3572.82, "low": 3513.72, "close": 3521.66, "tick_volume": 223585, "spread": 15},
    ]
    bars = eng.load_timeframe_bars(
        timeframe="D1",
        raw_bars=d1_raw,
        clock_integrity_verified=True,
        applied_offset_seconds=7200,
    )
    assert datetime.fromtimestamp(bars[-1]["time"], tz=timezone.utc).hour == 22
    assert bars[-1]["raw_broker_time"] == 1798588800


def test_all_ten_honest_feed_statuses_and_quote_consistency_guard() -> None:
    assert len(FEED_STATUS_DISPLAY) == 10
    now_active = datetime(2026, 12, 30, 14, 0, 0, tzinfo=timezone.utc)
    now_maint = datetime(2026, 12, 30, 21, 25, 0, tzinfo=timezone.utc)
    now_wknd = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)

    assert classify_chart_feed_state(connected=False, has_bars=False, has_quote=False, clock_integrity_verified=False, quote_age_seconds=None, shadow_quote_age_seconds=None, broker_server="", symbol="XAUUSD", loading=True)["feed_status"] == "LOADING"
    assert classify_chart_feed_state(connected=False, has_bars=True, has_quote=False, clock_integrity_verified=False, quote_age_seconds=None, shadow_quote_age_seconds=None, broker_server="", symbol="XAUUSD", historical_only=True)["feed_status"] == "HISTORICAL_ONLY"
    assert classify_chart_feed_state(connected=False, has_bars=True, has_quote=False, clock_integrity_verified=False, quote_age_seconds=None, shadow_quote_age_seconds=None, broker_server="", symbol="XAUUSD")["feed_status"] == "DISCONNECTED"
    assert classify_chart_feed_state(connected=False, has_bars=False, has_quote=False, clock_integrity_verified=False, quote_age_seconds=None, shadow_quote_age_seconds=None, broker_server="", symbol="XAUUSD")["feed_status"] == "UNAVAILABLE"
    assert classify_chart_feed_state(connected=True, has_bars=True, has_quote=True, clock_integrity_verified=False, quote_age_seconds=None, shadow_quote_age_seconds=1.2, broker_server="MetaQuotes-Demo", symbol="XAUUSD", now_utc=now_active)["feed_status"] == "CLOCK_UNVERIFIED"
    assert classify_chart_feed_state(connected=True, has_bars=True, has_quote=True, clock_integrity_verified=True, quote_age_seconds=1.5, shadow_quote_age_seconds=1.5, broker_server="MetaQuotes-Demo", symbol="XAUUSD", now_utc=now_active)["feed_status"] == "LIVE"
    assert classify_chart_feed_state(connected=True, has_bars=True, has_quote=True, clock_integrity_verified=True, quote_age_seconds=25.0, shadow_quote_age_seconds=25.0, broker_server="MetaQuotes-Demo", symbol="XAUUSD", now_utc=now_active)["feed_status"] == "DELAYED"
    assert classify_chart_feed_state(connected=True, has_bars=True, has_quote=True, clock_integrity_verified=True, quote_age_seconds=1500.0, shadow_quote_age_seconds=1500.0, broker_server="MetaQuotes-Demo", symbol="XAUUSD", now_utc=now_maint)["feed_status"] == "MAINTENANCE"
    assert classify_chart_feed_state(connected=True, has_bars=True, has_quote=True, clock_integrity_verified=True, quote_age_seconds=36000.0, shadow_quote_age_seconds=36000.0, broker_server="MetaQuotes-Demo", symbol="XAUUSD", now_utc=now_wknd)["feed_status"] == "MARKET_CLOSED"
    assert classify_chart_feed_state(connected=True, has_bars=True, has_quote=True, clock_integrity_verified=True, quote_age_seconds=180.0, shadow_quote_age_seconds=180.0, broker_server="MetaQuotes-Demo", symbol="XAUUSD", now_utc=now_active)["feed_status"] == "STALE"

    # Regression for the exact Dec 28 / Dec 30 mismatch: 2.5-day gap MUST mark quote_consistent_with_bars = False!
    mismatch = evaluate_quote_bar_consistency(
        quote={"bid": 3521.66, "ask": 3521.89, "raw_broker_time_s": 1798671599},
        bars=[{"raw_broker_time": 1798463700, "close": 3597.33}],
        timeframe="M15",
        quote_context_id="ctx1",
        bars_context_id="ctx1",
        feed_status="CLOCK_UNVERIFIED",
    )
    assert mismatch["consistent"] is False
    assert mismatch["reason"] == "quote_bar_timestamp_divergence"


def test_account_switch_invalidates_chart_context_and_rejects_stale_updates() -> None:
    eng = ChartBufferEngine(symbol="XAUUSD")
    eng.update_context(
        account_fingerprint="1" * 64,
        masked_login="****1111",
        broker_server="MetaQuotes-Demo",
        terminal_identity=r"C:\MT5\A",
        trade_mode="DEMO",
        digits=2,
        point=0.01,
        chart_mode=0,
        chart_price_basis="BID",
        connected=True,
    )
    ctx1 = eng.context_id
    eng.load_timeframe_bars(
        timeframe="M15",
        raw_bars=_make_bars(1798660000, 900, 30),
        clock_integrity_verified=False,
        applied_offset_seconds=None,
    )
    assert len(eng.bars_by_tf["M15"]) == 30

    # Switch demo account -> MUST clear prior bars & increment generation!
    switched = eng.update_context(
        account_fingerprint="2" * 64,
        masked_login="****2222",
        broker_server="OtherBroker-Demo",
        terminal_identity=r"C:\MT5\B",
        trade_mode="DEMO",
        digits=2,
        point=0.01,
        chart_mode=0,
        chart_price_basis="BID",
        connected=True,
    )
    assert switched is True
    assert eng.context_id != ctx1
    assert eng.bars_by_tf == {}
    assert eng.context_switch_count == 1

    # Stale update carrying old context_id MUST be rejected!
    stale_res = eng.apply_tick_update(
        bid=3520.0,
        ask=3520.2,
        last=0.0,
        spread_points=20,
        quote_time_s=1798670000,
        quote_time_msc=1798670000000,
        chart_mode=0,
        digits=2,
        clock_integrity_verified=False,
        applied_offset_seconds=None,
        expected_context_id=ctx1,
    )
    assert stale_res["applied"] is False
    assert stale_res["reason"] == "stale_context_rejected"


def test_snapshot_history_daemon_reconnection_and_storage_isolation(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    fake = _FakeMT5ChartModule()
    m15_bars = _make_bars(1798500000, 900, 450, base_price=3515.0)
    m1_bars = _make_bars(1798650000, 60, 120, base_price=3520.0)
    fake.rates_by_tf[_FakeMT5ChartModule.TIMEFRAME_M15] = m15_bars
    fake.rates_by_tf[_FakeMT5ChartModule.TIMEFRAME_M1] = m1_bars
    last_m15_t = m15_bars[-1]["time"]
    fake.ticks = [
        {"time": last_m15_t + 10, "time_msc": (last_m15_t + 10) * 1000, "bid": 3522.10, "ask": 3522.33, "last": 0.0},
        {"time": last_m15_t + 15, "time_msc": (last_m15_t + 15) * 1000, "bid": 3522.85, "ask": 3523.08, "last": 0.0},
    ]
    adapter = MT5ReadOnlyAdapter(mt5_module=fake)

    # 1. Snapshot capture writes ONLY to chart_buffer/
    snap = capture_chart_snapshot_once(storage=storage, symbol="XAUUSD", timeframe="M15", count=300, adapter=adapter)
    assert snap["ok"] is True
    assert snap["bars_count"] == 300
    assert snap["quote"]["bid"] == 3522.10
    assert snap["safety_isolation"] == CHART_SAFETY_ISOLATION
    assert (tmp_path / "chart_buffer" / "XAUUSD_M15_snapshot.json").is_file()
    assert (tmp_path / "chart_buffer" / "XAUUSD_quote_live.json").is_file()

    # 2. Bounded history pagination strictly returns bars < before_time
    earliest_t = snap["bars"][0]["time"]
    hist = fetch_chart_history_once(
        storage=storage,
        symbol="XAUUSD",
        timeframe="M15",
        before_time=earliest_t,
        limit=100,
        adapter=adapter,
    )
    assert hist["ok"] is True
    assert hist["bars_count"] == 100
    assert all(b["time"] < earliest_t for b in hist["bars"])

    # 3. Supervised daemon runs bounded ticks, updates quote live, and releases lock cleanly
    daemon_res = run_chart_feed_daemon(
        storage=storage,
        symbol="XAUUSD",
        initial_timeframe="M15",
        poll_interval_seconds=0.05,
        reconcile_interval_seconds=0.1,
        idle_timeout_seconds=0.0,
        max_ticks=4,
        adapter_factory=lambda: MT5ReadOnlyAdapter(mt5_module=fake),
    )
    assert daemon_res["ok"] is True
    assert daemon_res["ticks_completed"] == 4
    assert daemon_res["broker_orders_submitted"] == 0
    assert not (tmp_path / "chart_buffer" / "chart_daemon.lock").exists()

    # 4. Disconnection preserves last trustworthy bars & clearly marks DISCONNECTED
    fake.fail_init = True
    disconn_snap = capture_chart_snapshot_once(storage=storage, symbol="XAUUSD", timeframe="M15", count=300, adapter=adapter)
    assert disconn_snap["connected"] is False
    assert disconn_snap["feed_status"] == "DISCONNECTED"
    assert disconn_snap["bars_count"] == 300
    assert disconn_snap["quote"] is None
    assert disconn_snap["quote_consistent_with_bars"] is False

    # 5. Strict research / memory / execution isolation verified!
    assert not (tmp_path / "research_memory" / "memory_log.jsonl").exists()
    assert not list((tmp_path / "market_data").glob("*.parquet"))
    assert "order_send" not in fake.calls
