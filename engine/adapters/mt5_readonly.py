"""Strictly read-only MetaTrader 5 historical market-data adapter.

NON-NEGOTIABLE V1 SAFETY INVARIANT:
This adapter ONLY invokes approved read-only MT5 market-data and diagnostic APIs.
Order placement, position modification, and broker account mutation are strictly forbidden.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from engine.config import ALLOWED_RESEARCH_TIMEFRAMES


APPROVED_READ_ONLY_MT5_CALLS: frozenset[str] = frozenset(
    {
        "initialize",
        "shutdown",
        "version",
        "terminal_info",
        "symbol_info",
        "symbol_select",
        "copy_rates_range",
        "copy_rates_from_pos",
        "last_error",
    }
)

FORBIDDEN_TRADING_MT5_CALLS: frozenset[str] = frozenset(
    {
        "order_send",
        "order_check",
        "order_calc_margin",
        "order_calc_profit",
        "orders_get",
        "positions_get",
    }
)


class MT5ReadOnlyError(RuntimeError):
    """Raised when read-only MT5 access fails or is misconfigured."""


class MT5ReadOnlyAdapter:
    """Read-only facade over the MetaTrader5 Python package."""

    READ_ONLY_ONLY: bool = True

    def __init__(self, mt5_module: Any | None = None) -> None:
        if mt5_module is not None:
            self._mt5 = mt5_module
        else:
            try:
                import MetaTrader5 as mt5_pkg
            except ImportError as exc:
                raise MT5ReadOnlyError(
                    "MetaTrader5 Python package is not installed in the active virtual environment."
                ) from exc
            self._mt5 = mt5_pkg

    def _call(self, method_name: str, *args: Any, **kwargs: Any) -> Any:
        if method_name in FORBIDDEN_TRADING_MT5_CALLS or method_name not in APPROVED_READ_ONLY_MT5_CALLS:
            raise PermissionError(
                f"Blocked unapproved MT5 call [{method_name}]. CONFLUENCE AI V1 allows read-only calls only."
            )
        fn = getattr(self._mt5, method_name)
        return fn(*args, **kwargs)

    def _resolve_timeframe_constant(self, timeframe: str) -> int:
        tf = timeframe.upper().strip()
        if tf not in ALLOWED_RESEARCH_TIMEFRAMES:
            raise ValueError(
                f"Unsupported timeframe [{tf}]. Allowed: {', '.join(ALLOWED_RESEARCH_TIMEFRAMES)}"
            )
        attr = f"TIMEFRAME_{tf}"
        if not hasattr(self._mt5, attr):
            raise MT5ReadOnlyError(f"MT5 module missing timeframe constant [{attr}].")
        return int(getattr(self._mt5, attr))

    def diagnostics(self, symbols: tuple[str, ...] = ("XAUUSD", "EURUSD")) -> dict[str, Any]:
        """Collect non-sensitive read-only diagnostics from the local MT5 terminal."""
        initialized = bool(self._call("initialize"))
        if not initialized:
            return {
                "connected": False,
                "initialized": False,
                "read_only_enforced": True,
                "trading_enabled": False,
                "error": str(self._call("last_error")),
                "symbols": {},
            }

        try:
            ver = self._call("version")
            ti = self._call("terminal_info")
            symbol_status: dict[str, Any] = {}
            for raw_sym in symbols:
                sym = raw_sym.upper().strip()
                info = self._call("symbol_info", sym)
                if info is None:
                    symbol_status[sym] = {"available": False}
                else:
                    symbol_status[sym] = {
                        "available": True,
                        "visible": bool(getattr(info, "visible", False)),
                        "digits": int(getattr(info, "digits", 0)),
                        "point": float(getattr(info, "point", 0.0)),
                        "contract_size": float(getattr(info, "trade_contract_size", 0.0)),
                        "tick_size": float(getattr(info, "trade_tick_size", 0.0)),
                        "tick_value": float(getattr(info, "trade_tick_value", 0.0)),
                        "currency_profit": str(getattr(info, "currency_profit", "")),
                    }

            return {
                "connected": bool(getattr(ti, "connected", False)) if ti is not None else False,
                "initialized": True,
                "mt5_version": list(ver) if ver is not None else None,
                "build": int(getattr(ti, "build", 0)) if ti is not None else None,
                "read_only_enforced": True,
                "trading_enabled": False,
                "symbols": symbol_status,
            }
        finally:
            self._call("shutdown")

    def fetch_historical_bars(
        self,
        symbol: str,
        timeframe: str,
        *,
        days: int = 90,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        """Retrieve historical OHLCV bars from MT5 in strictly read-only mode."""
        if days < 1 or days > 3650:
            raise ValueError("days must be between 1 and 3650.")

        sym = symbol.upper().strip()
        tf = timeframe.upper().strip()
        tf_const = self._resolve_timeframe_constant(tf)

        effective_end = end_utc.astimezone(timezone.utc) if end_utc else datetime.now(timezone.utc)
        effective_start = (
            start_utc.astimezone(timezone.utc)
            if start_utc
            else effective_end - timedelta(days=days)
        )
        if effective_end <= effective_start:
            raise ValueError("end_utc must be strictly after start_utc.")

        if not self._call("initialize"):
            err = self._call("last_error")
            raise MT5ReadOnlyError(f"Failed to initialize MT5 terminal: {err}")

        try:
            info = self._call("symbol_info", sym)
            if info is None:
                raise MT5ReadOnlyError(f"Symbol [{sym}] not found in MT5 terminal.")

            if not getattr(info, "visible", False):
                if not self._call("symbol_select", sym, True):
                    raise MT5ReadOnlyError(f"Unable to select symbol [{sym}] in MT5 Market Watch.")

            rates = self._call("copy_rates_range", sym, tf_const, effective_start, effective_end)
            if rates is None or len(rates) == 0:
                err = self._call("last_error")
                raise MT5ReadOnlyError(
                    f"MT5 returned no historical bars for {sym} {tf} ({effective_start.isoformat()}..{effective_end.isoformat()}). Last error: {err}"
                )

            raw_df = pd.DataFrame(rates)
            ver = self._call("version")

            provenance: dict[str, Any] = {
                "adapter": "MT5ReadOnlyAdapter",
                "read_only_enforced": True,
                "mt5_version": list(ver) if ver is not None else None,
                "requested_start_utc": effective_start.isoformat(),
                "requested_end_utc": effective_end.isoformat(),
                "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
                "symbol_spec": {
                    "symbol": sym,
                    "digits": int(getattr(info, "digits", 0)),
                    "point": float(getattr(info, "point", 0.0)),
                    "contract_size": float(getattr(info, "trade_contract_size", 0.0)),
                    "tick_size": float(getattr(info, "trade_tick_size", 0.0)),
                    "tick_value": float(getattr(info, "trade_tick_value", 0.0)),
                    "currency_profit": str(getattr(info, "currency_profit", "")),
                },
            }

            return raw_df, provenance
        finally:
            self._call("shutdown")
