"""Tests for strictly read-only MetaTrader 5 adapter invariants."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from engine.adapters.mt5_readonly import FORBIDDEN_TRADING_MT5_CALLS, MT5ReadOnlyAdapter


class _FakeMT5:
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408

    def __init__(self) -> None:
        self.calls: list[str] = []

    def initialize(self) -> bool:
        self.calls.append("initialize")
        return True

    def shutdown(self) -> bool:
        self.calls.append("shutdown")
        return True

    def version(self) -> tuple[int, int, str]:
        self.calls.append("version")
        return (500, 6416, "19 Dec 2026")

    def terminal_info(self) -> SimpleNamespace:
        self.calls.append("terminal_info")
        return SimpleNamespace(connected=True, build=6416)

    def symbol_info(self, symbol: str) -> SimpleNamespace | None:
        self.calls.append(f"symbol_info:{symbol}")
        if symbol == "XAUUSD":
            return SimpleNamespace(
                visible=True,
                digits=2,
                point=0.01,
                trade_contract_size=100.0,
                trade_tick_size=0.01,
                trade_tick_value=1.0,
                currency_profit="USD",
            )
        return None

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        self.calls.append(f"symbol_select:{symbol}:{enable}")
        return True

    def copy_rates_range(self, symbol: str, tf: int, start: datetime, end: datetime) -> np.ndarray:
        self.calls.append(f"copy_rates_range:{symbol}:{tf}")
        dtype = [
            ("time", "i8"),
            ("open", "f8"),
            ("high", "f8"),
            ("low", "f8"),
            ("close", "f8"),
            ("tick_volume", "i8"),
            ("spread", "i4"),
            ("real_volume", "i8"),
        ]
        return np.array(
            [
                (1760000000, 2650.0, 2655.0, 2648.0, 2652.0, 250, 20, 0),
                (1760003600, 2652.0, 2658.0, 2651.0, 2657.0, 310, 22, 0),
            ],
            dtype=dtype,
        )

    def last_error(self) -> tuple[int, str]:
        return (1, "Success")

    def order_send(self, *_args, **_kwargs) -> None:
        raise AssertionError("order_send must NEVER be invoked!")


def test_mt5_adapter_blocks_all_trading_methods() -> None:
    fake = _FakeMT5()
    adapter = MT5ReadOnlyAdapter(mt5_module=fake)

    for forbidden in FORBIDDEN_TRADING_MT5_CALLS:
        with pytest.raises(PermissionError):
            adapter._call(forbidden)


def test_mt5_adapter_fetch_and_diagnostics_only_use_read_only_calls() -> None:
    fake = _FakeMT5()
    adapter = MT5ReadOnlyAdapter(mt5_module=fake)

    diag = adapter.diagnostics(symbols=("XAUUSD",))
    assert diag["connected"] is True
    assert diag["read_only_enforced"] is True
    assert diag["trading_enabled"] is False
    assert diag["symbols"]["XAUUSD"]["contract_size"] == 100.0

    df, provenance = adapter.fetch_historical_bars(
        "XAUUSD",
        "H1",
        start_utc=datetime(2026, 10, 1, tzinfo=timezone.utc),
        end_utc=datetime(2026, 10, 2, tzinfo=timezone.utc),
    )
    assert len(df) == 2
    assert provenance["read_only_enforced"] is True
    assert "shutdown" in fake.calls
    assert all(not c.startswith("order_") for c in fake.calls)
