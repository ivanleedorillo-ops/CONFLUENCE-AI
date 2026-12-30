"""Strictly read-only MetaTrader 5 historical market-data adapter.

NON-NEGOTIABLE V1 SAFETY INVARIANT:
This adapter ONLY invokes approved read-only MT5 market-data and diagnostic APIs.
Order placement, position modification, and broker account mutation are strictly forbidden.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pandas as pd

from engine.config import ALLOWED_RESEARCH_TIMEFRAMES, PRIMARY_RESEARCH_TIMEFRAMES

ALLOWED_OPERATIONAL_CHART_TIMEFRAMES: tuple[str, ...] = ("M1", "M5", "M15", "H1", "H4", "D1")
ALLOWED_OPERATIONAL_CHART_SYMBOLS: tuple[str, ...] = ("XAUUSD",)


APPROVED_READ_ONLY_MT5_CALLS: frozenset[str] = frozenset(
    {
        "initialize",
        "shutdown",
        "version",
        "terminal_info",
        "account_info",
        "symbol_info",
        "symbol_info_tick",
        "symbols_get",
        "symbol_select",
        "copy_rates_range",
        "copy_rates_from_pos",
        "copy_ticks_from",
        "order_calc_margin",
        "last_error",
    }
)

FORBIDDEN_TRADING_MT5_CALLS: frozenset[str] = frozenset(
    {
        "order_send",
        "order_check",
        "order_calc_profit",
        "orders_get",
        "positions_get",
        "orders_total",
        "positions_total",
        "history_orders_get",
        "history_deals_get",
        "login",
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

    def _resolve_chart_timeframe_constant(self, timeframe: str) -> int:
        tf = timeframe.upper().strip()
        if tf not in ALLOWED_OPERATIONAL_CHART_TIMEFRAMES:
            raise ValueError(
                f"Unsupported chart timeframe [{tf}]. Allowed: {', '.join(ALLOWED_OPERATIONAL_CHART_TIMEFRAMES)}"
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

    @contextmanager
    def read_only_session(self, path: str | None = None) -> Iterator["MT5ReadOnlyAdapter"]:
        """Open a single read-only MT5 terminal session and guarantee shutdown on exit."""
        connected = self._call("initialize", path, timeout=10000) if path else self._call("initialize")
        if not connected:
            err = self._call("last_error")
            raise MT5ReadOnlyError(f"Failed to initialize MT5 terminal: {err}")
        try:
            yield self
        finally:
            self._call("shutdown")

    def _safe_terminal_and_account_metadata(self) -> dict[str, Any]:
        """Collect strictly non-secret read-only terminal and broker server metadata."""
        ver = self._call("version")
        ti = self._call("terminal_info")
        acct = self._call("account_info") if hasattr(self._mt5, "account_info") else None
        return {
            "mt5_version": list(ver) if ver is not None else None,
            "terminal": {
                "name": getattr(ti, "name", None),
                "company": getattr(ti, "company", None),
                "build": int(getattr(ti, "build", 0)) if ti is not None else None,
                "maxbars": int(getattr(ti, "maxbars", 0)) if ti is not None else None,
                "connected": bool(getattr(ti, "connected", False)) if ti is not None else False,
                "trade_allowed": bool(getattr(ti, "trade_allowed", False)) if ti is not None else False,
            }
            if ti is not None
            else None,
            "broker_account": {
                "server": getattr(acct, "server", None),
                "currency": getattr(acct, "currency", None),
                "leverage": int(getattr(acct, "leverage", 0)) if acct is not None else None,
                "trade_mode": int(getattr(acct, "trade_mode", -1)) if acct is not None else None,
            }
            if acct is not None
            else None,
        }

    def _symbol_spec_dict(self, sym: str, info: Any) -> dict[str, Any]:
        return {
            "symbol": sym,
            "broker_symbol": str(getattr(info, "name", sym) or sym),
            "path": getattr(info, "path", None),
            "visible": bool(getattr(info, "visible", False)),
            "digits": int(getattr(info, "digits", 0)),
            "point": float(getattr(info, "point", 0.0)),
            "contract_size": float(getattr(info, "trade_contract_size", 0.0)),
            "tick_size": float(getattr(info, "trade_tick_size", 0.0)),
            "tick_value": float(getattr(info, "trade_tick_value", 0.0)),
            "currency_base": str(getattr(info, "currency_base", "")),
            "currency_profit": str(getattr(info, "currency_profit", "")),
            "volume_min": float(getattr(info, "volume_min", 0.0)),
            "volume_max": float(getattr(info, "volume_max", 0.0)),
            "volume_step": float(getattr(info, "volume_step", 0.0)),
        }

    def fetch_rates_chunk_in_session(
        self,
        *,
        symbol: str,
        timeframe: str,
        start_utc: datetime,
        end_utc: datetime,
    ) -> dict[str, Any]:
        """Fetch one bounded UTC chunk within an already-initialized read-only MT5 session.

        Explicitly filters out MT5's `maxbars` boundary anchor artifact where copy_rates_range
        returns a single bar whose timestamp lies strictly AFTER end_utc (or before start_utc).
        """
        sym = symbol.upper().strip()
        tf = timeframe.upper().strip()
        tf_const = self._resolve_timeframe_constant(tf)

        s_utc = start_utc.astimezone(timezone.utc)
        e_utc = end_utc.astimezone(timezone.utc)
        if e_utc <= s_utc:
            raise ValueError("end_utc must be strictly after start_utc.")

        info = self._call("symbol_info", sym)
        if info is None:
            raise MT5ReadOnlyError(f"Symbol [{sym}] not found in MT5 terminal.")
        if not getattr(info, "visible", False):
            if not self._call("symbol_select", sym, True):
                raise MT5ReadOnlyError(f"Unable to select symbol [{sym}] in MT5 Market Watch.")

        rates = self._call("copy_rates_range", sym, tf_const, s_utc, e_utc)
        if rates is None or len(rates) == 0:
            err = self._call("last_error")
            return {
                "df": pd.DataFrame(),
                "raw_rows": 0,
                "in_window_rows": 0,
                "out_of_window_anchor_detected": False,
                "last_error": str(err) if err is not None else None,
                "symbol_spec": self._symbol_spec_dict(sym, info),
            }

        raw_df = pd.DataFrame(rates)
        ts_sec = pd.to_numeric(raw_df["time"], errors="coerce")
        start_epoch = int(s_utc.timestamp())
        end_epoch = int(e_utc.timestamp())
        in_window_mask = (ts_sec >= start_epoch) & (ts_sec <= end_epoch)
        filtered = raw_df.loc[in_window_mask].reset_index(drop=True)
        out_of_window_anchor = len(raw_df) > 0 and len(filtered) == 0

        return {
            "df": filtered,
            "raw_rows": int(len(raw_df)),
            "in_window_rows": int(len(filtered)),
            "out_of_window_anchor_detected": out_of_window_anchor,
            "last_error": None,
            "symbol_spec": self._symbol_spec_dict(sym, info),
        }

    def discover_historical_coverage(
        self,
        *,
        symbols: tuple[str, ...] = ("XAUUSD", "EURUSD"),
        timeframes: tuple[str, ...] = PRIMARY_RESEARCH_TIMEFRAMES,
        max_years: int = 5,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Discover actual read-only MT5 historical coverage without modifying terminal settings."""
        if max_years < 1 or max_years > 10:
            raise ValueError("max_years must be between 1 and 10.")

        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        target_start = ref_now - timedelta(days=int(round(max_years * 365.25)) + 2)

        with self.read_only_session():
            meta = self._safe_terminal_and_account_metadata()
            maxbars = (meta.get("terminal") or {}).get("maxbars")
            coverage: dict[str, Any] = {}

            for raw_sym in symbols:
                sym = raw_sym.upper().strip()
                info = self._call("symbol_info", sym)
                aliases: list[str] = []
                if hasattr(self._mt5, "symbols_get"):
                    try:
                        matched = self._call("symbols_get", f"*{sym}*") or []
                        aliases = sorted(
                            {str(getattr(m, "name", "")) for m in matched if getattr(m, "name", None)}
                        )[:15]
                    except Exception:  # noqa: BLE001
                        aliases = []

                if info is None:
                    coverage[sym] = {
                        "available": False,
                        "aliases_detected": aliases,
                        "timeframes": {},
                    }
                    continue

                if not getattr(info, "visible", False):
                    self._call("symbol_select", sym, True)
                    info = self._call("symbol_info", sym) or info

                sym_entry: dict[str, Any] = {
                    "available": True,
                    "aliases_detected": aliases,
                    "symbol_spec": self._symbol_spec_dict(sym, info),
                    "timeframes": {},
                }

                for raw_tf in timeframes:
                    tf = raw_tf.upper().strip()
                    tf_const = self._resolve_timeframe_constant(tf)
                    # Probe chunked backward for M15 or when single-shot range hits terminal maxbars limit
                    chunk_days = 90 if tf == "M15" else (180 if tf == "H1" else 365)
                    cursor = ref_now
                    earliest_epoch: int | None = None
                    latest_epoch: int | None = None
                    unique_times: set[int] = set()
                    maxbars_cap_reached = False
                    last_err: str | None = None
                    chunks_probed = 0

                    while cursor > target_start and chunks_probed < 40:
                        chunks_probed += 1
                        c_start = max(target_start, cursor - timedelta(days=chunk_days))
                        rates = self._call("copy_rates_range", sym, tf_const, c_start, cursor)
                        if rates is None or len(rates) == 0:
                            err = self._call("last_error")
                            last_err = str(err) if err is not None else None
                            if earliest_epoch is not None:
                                break
                            cursor = c_start
                            continue

                        s_ep = int(c_start.timestamp())
                        e_ep = int(cursor.timestamp())
                        in_win = [int(r["time"]) for r in rates if s_ep <= int(r["time"]) <= e_ep]
                        if not in_win:
                            # MT5 returned only an anchor bar newer than cursor -> terminal maxbars/broker history floor reached
                            maxbars_cap_reached = bool(maxbars and len(unique_times) >= int(maxbars) - 50)
                            break

                        for t_val in in_win:
                            unique_times.add(t_val)
                        c_min, c_max = min(in_win), max(in_win)
                        earliest_epoch = c_min if earliest_epoch is None else min(earliest_epoch, c_min)
                        latest_epoch = c_max if latest_epoch is None else max(latest_epoch, c_max)

                        if maxbars and len(unique_times) >= int(maxbars):
                            maxbars_cap_reached = True
                            break

                        cursor = c_start

                    if earliest_epoch is not None and latest_epoch is not None:
                        t0 = datetime.fromtimestamp(earliest_epoch, tz=timezone.utc)
                        t1 = datetime.fromtimestamp(latest_epoch, tz=timezone.utc)
                        span_days = round((t1 - t0).total_seconds() / 86400.0, 2)
                        span_years = round(span_days / 365.25, 2)
                        tier = (
                            "extended_5y"
                            if span_years >= 4.5
                            else ("preferred_3y" if span_years >= 3.0 else ("minimum_1y" if span_years >= 1.0 else "sub_1y"))
                        )
                        limitation_note = None
                        if maxbars_cap_reached:
                            limitation_note = (
                                f"Reached MT5 terminal maxbars cap ({maxbars} bars). "
                                "Manual operator action required in MT5 (Tools -> Options -> Charts -> Max bars in chart -> Unlimited) "
                                "if deeper history beyond this cap is needed; CONFLUENCE AI does not modify MT5 settings."
                            )
                        sym_entry["timeframes"][tf] = {
                            "available": True,
                            "estimated_bars": len(unique_times),
                            "earliest_utc": t0.isoformat(),
                            "latest_utc": t1.isoformat(),
                            "span_days": span_days,
                            "span_years": span_years,
                            "coverage_tier": tier,
                            "requested_years": max_years,
                            "maxbars_cap_reached": maxbars_cap_reached,
                            "limitation_note": limitation_note,
                            "chunks_probed": chunks_probed,
                        }
                    else:
                        sym_entry["timeframes"][tf] = {
                            "available": False,
                            "estimated_bars": 0,
                            "earliest_utc": None,
                            "latest_utc": None,
                            "span_days": 0.0,
                            "span_years": 0.0,
                            "coverage_tier": "unavailable",
                            "requested_years": max_years,
                            "maxbars_cap_reached": False,
                            "last_error": last_err,
                            "chunks_probed": chunks_probed,
                        }

                coverage[sym] = sym_entry

            return {
                "ok": True,
                "read_only_enforced": True,
                "trading_enabled": False,
                "discovered_at_utc": ref_now.isoformat(),
                "requested_max_years": max_years,
                **meta,
                "coverage": coverage,
            }

    def snapshot_account_and_quote_readonly(self, symbol: str = "XAUUSD") -> dict[str, Any] | None:
        """Strictly read-only masked account, equity, and live quote snapshot (ZERO orders)."""
        if not bool(self._call("initialize")):
            return None
        try:
            tinfo = self._call("terminal_info")
            ainfo = self._call("account_info")
            if tinfo is None or ainfo is None:
                return None
            trade_mode_map = {0: "DEMO", 1: "CONTEST", 2: "REAL"}
            margin_mode_map = {0: "RETAIL_NETTING", 1: "EXCHANGE", 2: "RETAIL_HEDGING"}
            ls = str(getattr(ainfo, "login", ""))
            masked = f"****{ls[-4:]}" if len(ls) >= 4 else "****"
            sym_name = symbol.upper().strip()
            tick = self._call("symbol_info_tick", sym_name)
            sym = self._call("symbol_info", sym_name)
            now_iso = datetime.now(timezone.utc).isoformat()
            return {
                "source": "mt5_python_readonly_adapter",
                "connected": bool(getattr(tinfo, "connected", False)),
                "trade_mode": trade_mode_map.get(int(getattr(ainfo, "trade_mode", -1)), "UNKNOWN"),
                "margin_mode": margin_mode_map.get(int(getattr(ainfo, "margin_mode", -1)), "UNKNOWN"),
                "masked_login": masked,
                "broker_server": str(getattr(ainfo, "server", "")),
                "currency": str(getattr(ainfo, "currency", "USD")),
                "balance": float(getattr(ainfo, "balance", 0.0)),
                "equity": float(getattr(ainfo, "equity", 0.0)),
                "floating_pnl": float(getattr(ainfo, "profit", 0.0)),
                "margin_used": float(getattr(ainfo, "margin", 0.0)),
                "free_margin": float(getattr(ainfo, "margin_free", 0.0)),
                "margin_level": float(getattr(ainfo, "margin_level", 0.0)),
                "leverage": int(getattr(ainfo, "leverage", 1)),
                "trade_allowed": bool(getattr(ainfo, "trade_allowed", False)),
                "expert_trade_allowed": bool(getattr(tinfo, "trade_allowed", False)),
                "dlls_allowed": bool(getattr(tinfo, "dlls_allowed", False)),
                "observed_utc": now_iso,
                "quote": {
                    "symbol": sym_name,
                    "bid": float(tick.bid),
                    "ask": float(tick.ask),
                    "spread_points": int(getattr(sym, "spread", 0)) if sym is not None else None,
                    "quote_time_msc": int(tick.time_msc),
                    "quote_time_utc": datetime.fromtimestamp(tick.time, tz=timezone.utc).isoformat(),
                }
                if tick is not None
                else None,
            }
        finally:
            self._call("shutdown")

    def sample_broker_clock_ticks_readonly(
        self,
        *,
        symbol: str = "XAUUSD",
        sample_count: int = 6,
        interval_seconds: float = 5.0,
        max_wall_seconds: float = 60.0,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Bounded read-only tick timestamp sampling via approved MT5ReadOnlyAdapter calls only."""
        import time as _time

        bounded_samples = max(1, min(12, int(sample_count)))
        bounded_interval = max(0.5, min(15.0, float(interval_seconds)))
        bounded_wall = max(5.0, min(60.0, float(max_wall_seconds)))
        sym_name = symbol.upper().strip()

        if not bool(self._call("initialize")):
            raise MT5ReadOnlyError(f"mt5.initialize failed: {self._call('last_error')}")
        try:
            ainfo = self._call("account_info")
            broker_server = str(getattr(ainfo, "server", "unknown")) if ainfo is not None else "unknown"
            captured: list[dict[str, Any]] = []
            deadline = _time.monotonic() + bounded_wall
            for i in range(bounded_samples):
                if _time.monotonic() > deadline:
                    break
                now_utc = datetime.now(timezone.utc)
                tick = self._call("symbol_info_tick", sym_name)
                if tick is not None:
                    captured.append(
                        {
                            "sample_index": i + 1,
                            "local_utc_iso": now_utc.isoformat(),
                            "broker_tick_time_epoch": int(tick.time),
                            "broker_tick_time_msc": int(tick.time_msc),
                            "broker_tick_as_utc_iso": datetime.fromtimestamp(tick.time, tz=timezone.utc).isoformat(),
                            "bid": float(tick.bid),
                            "ask": float(tick.ask),
                            "delta_vs_local_utc_sec": round((tick.time_msc / 1000.0) - now_utc.timestamp(), 3),
                        }
                    )
                if i + 1 < bounded_samples and (_time.monotonic() + bounded_interval) <= deadline:
                    _time.sleep(bounded_interval)
            return broker_server, captured
        finally:
            self._call("shutdown")

    def calc_margin_readonly(
        self,
        *,
        symbol: str,
        side: str,
        volume: float,
        price: float,
    ) -> dict[str, Any]:
        """Strictly read-only MT5 broker margin calculation via `order_calc_margin` (ZERO orders/mutations)."""
        sym = symbol.upper().strip()
        side_u = side.upper().strip()
        if side_u not in ("BUY", "SELL"):
            raise ValueError("side must be 'BUY' or 'SELL'.")
        if float(volume) <= 0 or float(price) <= 0:
            raise ValueError("volume and price must be strictly positive.")
        if not bool(self._call("initialize")):
            return {"ok": False, "error": str(self._call("last_error")), "required_margin": None}
        try:
            order_type = int(
                getattr(
                    self._mt5,
                    "ORDER_TYPE_BUY" if side_u == "BUY" else "ORDER_TYPE_SELL",
                    0 if side_u == "BUY" else 1,
                )
            )
            margin = self._call("order_calc_margin", order_type, sym, float(volume), float(price))
            if margin is None:
                return {"ok": False, "error": str(self._call("last_error")), "required_margin": None}
            return {
                "ok": True,
                "symbol": sym,
                "side": side_u,
                "volume": float(volume),
                "price": float(price),
                "required_margin": round(float(margin), 4),
                "margin_rate_per_lot": round(float(margin) / float(volume), 4),
                "source": "broker_order_calc_margin",
                "read_only_enforced": True,
            }
        finally:
            self._call("shutdown")

    def inspect_operational_chart_context_in_session(self, symbol: str = "XAUUSD") -> dict[str, Any]:
        """Collect sanitized account, terminal, and symbol chart metadata inside an open read-only session.

        NEVER returns raw MT5 account login IDs or credentials.
        """
        import hashlib
        import math

        sym = symbol.upper().strip()
        if sym not in ALLOWED_OPERATIONAL_CHART_SYMBOLS:
            raise ValueError(f"Unsupported operational chart symbol [{sym}].")

        tinfo = self._call("terminal_info")
        ainfo = self._call("account_info")
        connected = bool(getattr(tinfo, "connected", False)) if tinfo is not None else False
        trade_mode_map = {0: "DEMO", 1: "CONTEST", 2: "REAL"}
        margin_mode_map = {0: "RETAIL_NETTING", 1: "EXCHANGE", 2: "RETAIL_HEDGING"}

        login_str = str(getattr(ainfo, "login", "")) if ainfo is not None else ""
        masked_login = f"****{login_str[-4:]}" if len(login_str) >= 4 else "****"
        broker_server = str(getattr(ainfo, "server", "") or "") if ainfo is not None else ""
        term_data_path = str(getattr(tinfo, "data_path", "") or "") if tinfo is not None else ""
        term_path = str(getattr(tinfo, "path", "") or "") if tinfo is not None else ""
        terminal_id = term_data_path or term_path
        trade_mode_str = (
            trade_mode_map.get(int(getattr(ainfo, "trade_mode", -1)), "UNKNOWN")
            if ainfo is not None
            else "DISCONNECTED"
        )
        from engine.execution.account import AccountTradeMode, compute_account_fingerprint

        tm_enum = (
            AccountTradeMode(trade_mode_str)
            if trade_mode_str in AccountTradeMode._value2member_map_
            else AccountTradeMode.UNKNOWN
        )
        account_fp = (
            compute_account_fingerprint(
                login=login_str,
                server=broker_server,
                trade_mode=tm_enum,
                terminal_identity=terminal_id,
            )
            if (login_str and broker_server and terminal_id)
            else ""
        )

        info = self._call("symbol_info", sym)
        if info is not None and not getattr(info, "visible", False):
            self._call("symbol_select", sym, True)
            info = self._call("symbol_info", sym) or info

        if info is None:
            symbol_meta = None
        else:
            raw_chart_mode = int(getattr(info, "chart_mode", 0))
            digits = int(getattr(info, "digits", 2))
            point = float(getattr(info, "point", 0.01))
            if not math.isfinite(point) or point <= 0:
                point = 10.0 ** (-digits)
            symbol_meta = {
                "symbol": sym,
                "broker_symbol": str(getattr(info, "name", sym) or sym),
                "visible": bool(getattr(info, "visible", False)),
                "digits": digits,
                "point": point,
                "spread_points": int(getattr(info, "spread", 0)),
                "chart_mode": raw_chart_mode,
                "chart_price_basis": "LAST" if raw_chart_mode == 1 else "BID",
                "symbol_trade_mode": int(getattr(info, "trade_mode", 4)),
                "contract_size": float(getattr(info, "trade_contract_size", 100.0)),
                "currency_profit": str(getattr(info, "currency_profit", "USD") or "USD"),
            }

        return {
            "connected": connected,
            "account_fingerprint": account_fp,
            "masked_login": masked_login,
            "broker_server": broker_server,
            "terminal_identity": terminal_id,
            "trade_mode": trade_mode_map.get(int(getattr(ainfo, "trade_mode", -1)), "UNKNOWN") if ainfo is not None else "DISCONNECTED",
            "margin_mode": margin_mode_map.get(int(getattr(ainfo, "margin_mode", -1)), "UNKNOWN") if ainfo is not None else "UNKNOWN",
            "symbol_meta": symbol_meta,
            "read_only_enforced": True,
        }

    def fetch_operational_chart_rates_in_session(
        self,
        *,
        symbol: str = "XAUUSD",
        timeframe: str = "M15",
        start_pos: int = 0,
        count: int = 400,
    ) -> list[dict[str, Any]]:
        """Retrieve bounded recent operational OHLCV bars (including forming bar when start_pos=0).

        Strictly read-only via `copy_rates_from_pos`. Filters invalid/non-finite rows and enforces
        strictly ascending broker timestamps.
        """
        import math

        sym = symbol.upper().strip()
        if sym not in ALLOWED_OPERATIONAL_CHART_SYMBOLS:
            raise ValueError(f"Unsupported operational chart symbol [{sym}].")
        tf = timeframe.upper().strip()
        tf_const = self._resolve_chart_timeframe_constant(tf)
        pos = max(0, min(int(start_pos), 5000))
        cnt = max(1, min(int(count), 1000))

        rates = self._call("copy_rates_from_pos", sym, tf_const, pos, cnt)
        if rates is None or len(rates) == 0:
            return []

        dedup: dict[int, dict[str, Any]] = {}
        for row in rates:
            try:
                raw_t = int(row["time"])
                o = float(row["open"])
                h = float(row["high"])
                l = float(row["low"])
                c = float(row["close"])
                tv = int(row["tick_volume"]) if "tick_volume" in row.dtype.names else int(row.get("tick_volume", 0))
                sp = int(row["spread"]) if "spread" in row.dtype.names else int(row.get("spread", 0))
            except Exception:
                try:
                    raw_t = int(row["time"])
                    o = float(row["open"])
                    h = float(row["high"])
                    l = float(row["low"])
                    c = float(row["close"])
                    tv = int(row["tick_volume"])
                    sp = int(row["spread"])
                except Exception:
                    continue

            if raw_t <= 0:
                continue
            if not all(math.isfinite(x) for x in (o, h, l, c)):
                continue
            if not (0.0 < l <= min(o, c) <= max(o, c) <= h):
                continue
            dedup[raw_t] = {
                "raw_broker_time": raw_t,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "tick_volume": max(0, tv),
                "spread": max(0, sp),
            }

        ordered = [dedup[k] for k in sorted(dedup.keys())]
        return ordered

    def fetch_operational_chart_tick_in_session(self, symbol: str = "XAUUSD") -> dict[str, Any] | None:
        """Retrieve a single read-only operational tick inside an already-open MT5 session."""
        import math

        sym = symbol.upper().strip()
        if sym not in ALLOWED_OPERATIONAL_CHART_SYMBOLS:
            raise ValueError(f"Unsupported operational chart symbol [{sym}].")
        tinfo = self._call("terminal_info")
        connected = bool(getattr(tinfo, "connected", False)) if tinfo is not None else False
        tick = self._call("symbol_info_tick", sym)
        info = self._call("symbol_info", sym)
        if tick is None:
            return {"connected": connected, "tick_available": False}
        bid = float(getattr(tick, "bid", 0.0))
        ask = float(getattr(tick, "ask", 0.0))
        last = float(getattr(tick, "last", 0.0))
        if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0.0 and ask >= bid):
            return {"connected": connected, "tick_available": False}
        digits = int(getattr(info, "digits", 2)) if info is not None else 2
        point = float(getattr(info, "point", 0.01)) if info is not None else 0.01
        if not math.isfinite(point) or point <= 0.0:
            point = 10.0 ** (-digits)
        spread_pts = int(round((ask - bid) / point)) if point > 0 else int(getattr(info, "spread", 0) or 0)
        raw_chart_mode = int(getattr(info, "chart_mode", 0)) if info is not None else 0
        return {
            "connected": connected,
            "tick_available": True,
            "symbol": sym,
            "bid": round(bid, digits),
            "ask": round(ask, digits),
            "last": round(last, digits) if math.isfinite(last) and last > 0 else 0.0,
            "spread_points": max(0, spread_pts),
            "digits": digits,
            "point": point,
            "chart_mode": raw_chart_mode,
            "chart_price_basis": "LAST" if raw_chart_mode == 1 else "BID",
            "symbol_trade_mode": int(getattr(info, "trade_mode", 4)) if info is not None else 4,
            "quote_time_s": int(getattr(tick, "time", 0)),
            "quote_time_msc": int(getattr(tick, "time_msc", 0)),
        }
