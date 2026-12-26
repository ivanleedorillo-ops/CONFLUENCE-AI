"""Transparent baseline research strategies (experimental benchmarks only, not advice)."""

from __future__ import annotations

from typing import Any, Literal

import numpy as np
import pandas as pd

from backtesting.strategies.base import StrategyBase
from engine.features.technical import rolling_high, rolling_low, rsi, sma

DirectionMode = Literal["bidirectional", "long_only", "short_only"]
VALID_DIRECTION_MODES: tuple[DirectionMode, ...] = ("bidirectional", "long_only", "short_only")


def resolve_direction_mode(params: dict[str, Any], *, default_allow_short: bool = True) -> tuple[DirectionMode, bool]:
    """Resolve immutable direction_mode cleanly while preserving legacy allow_short compatibility.

    Rejects any conflicting combination of direction_mode and allow_short instead of silently reinterpreting.
    """
    has_mode = "direction_mode" in params and params["direction_mode"] is not None
    has_allow = "allow_short" in params and params["allow_short"] is not None

    if has_mode:
        raw_mode = str(params["direction_mode"]).strip().lower()
        if raw_mode not in VALID_DIRECTION_MODES:
            raise ValueError(
                f"Invalid direction_mode [{params['direction_mode']}]. Allowed: {', '.join(VALID_DIRECTION_MODES)}."
            )
        mode: DirectionMode = raw_mode  # type: ignore[assignment]
        if has_allow:
            allow_short_bool = bool(params["allow_short"])
            if mode == "long_only" and allow_short_bool:
                raise ValueError("Conflicting strategy configuration: direction_mode='long_only' conflicts with allow_short=True.")
            if mode in ("bidirectional", "short_only") and not allow_short_bool:
                raise ValueError(
                    f"Conflicting strategy configuration: direction_mode='{mode}' conflicts with allow_short=False."
                )
        return mode, (mode != "long_only")

    allow_short_eff = bool(params["allow_short"]) if has_allow else bool(default_allow_short)
    return ("bidirectional" if allow_short_eff else "long_only"), allow_short_eff


class BuyAndHoldStrategy(StrategyBase):
    """Passive long-only (or explicitly simulated short-only) benchmark holding through the sample."""

    name = "buy_and_hold"
    version = "1.0.0"
    description = "Passive buy-and-hold benchmark entering on bar 0 open+1 and holding until sample close."

    def validate_params(self) -> None:
        if "direction_mode" in self.params and self.params["direction_mode"] is not None:
            raw = str(self.params["direction_mode"]).strip().lower()
            if raw not in ("long_only", "short_only"):
                raise ValueError("buy_and_hold supports only direction_mode='long_only' or 'short_only'.")
            self.params["direction_mode"] = raw

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        sig = -1 if self.params.get("direction_mode") == "short_only" else 1
        return pd.Series(sig, index=df.index, dtype="int8")


class MovingAverageCrossoverStrategy(StrategyBase):
    """Causal fast/slow simple moving average crossover benchmark with immutable direction_mode."""

    name = "ma_crossover"
    version = "1.0.0"
    description = "Simple moving average crossover research benchmark (causal SMA fast vs slow)."

    def validate_params(self) -> None:
        fast = int(self.params.get("fast_window", 10))
        slow = int(self.params.get("slow_window", 30))
        explicit_mode = "direction_mode" in self.params and self.params["direction_mode"] is not None
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if fast < 2 or slow <= fast:
            raise ValueError("MovingAverageCrossover requires 2 <= fast_window < slow_window.")
        self.params["fast_window"] = fast
        self.params["slow_window"] = slow
        self.params["allow_short"] = allow_short
        if explicit_mode:
            self.params["direction_mode"] = mode
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        fast = sma(df["close"], self.params["fast_window"])
        slow = sma(df["close"], self.params["slow_window"])
        mode = getattr(self, "_direction_mode", "bidirectional" if self.params["allow_short"] else "long_only")

        signals = np.zeros(len(df), dtype=np.int8)
        valid = fast.notna() & slow.notna()
        if mode in ("bidirectional", "long_only"):
            signals[valid & (fast > slow)] = 1
        if mode in ("bidirectional", "short_only"):
            signals[valid & (fast < slow)] = -1
        return pd.Series(signals, index=df.index, dtype="int8")


class RsiSignalStrategy(StrategyBase):
    """Causal Wilder RSI mean-reversion benchmark with explicit entry, midpoint exit, and direction_mode."""

    name = "rsi_signal"
    version = "1.0.0"
    description = "Causal Wilder RSI threshold entry and midpoint exit benchmark."

    def validate_params(self) -> None:
        window = int(self.params.get("window", 14))
        oversold = float(self.params.get("oversold", 30.0))
        overbought = float(self.params.get("overbought", 70.0))
        exit_mid = float(self.params.get("exit_mid", 50.0))
        explicit_mode = "direction_mode" in self.params and self.params["direction_mode"] is not None
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if window < 2:
            raise ValueError("RSI window must be >= 2.")
        if not (0.0 < oversold < exit_mid < overbought < 100.0):
            raise ValueError("RSI thresholds must satisfy 0 < oversold < exit_mid < overbought < 100.")
        self.params["window"] = window
        self.params["oversold"] = oversold
        self.params["overbought"] = overbought
        self.params["exit_mid"] = exit_mid
        self.params["allow_short"] = allow_short
        if explicit_mode:
            self.params["direction_mode"] = mode
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        rsi_vals = rsi(df["close"], self.params["window"]).to_numpy(dtype=np.float64)
        oversold = self.params["oversold"]
        overbought = self.params["overbought"]
        exit_mid = self.params["exit_mid"]
        mode = getattr(self, "_direction_mode", "bidirectional" if self.params["allow_short"] else "long_only")
        allow_long = mode in ("bidirectional", "long_only")
        allow_short = mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0
        for i, val in enumerate(rsi_vals):
            if not np.isfinite(val):
                signals[i] = 0
                continue
            if pos == 0:
                if allow_long and val < oversold:
                    pos = 1
                elif allow_short and val > overbought:
                    pos = -1
            elif pos == 1:
                if val >= exit_mid:
                    pos = 0
            elif pos == -1:
                if val <= exit_mid:
                    pos = 0
            signals[i] = pos

        return pd.Series(signals, index=df.index, dtype="int8")


class BreakoutStrategy(StrategyBase):
    """Causal Donchian channel breakout benchmark using strictly prior high/low channels and direction_mode."""

    name = "breakout"
    version = "1.0.0"
    description = "Causal Donchian channel breakout using prior-bar rolling highs/lows."

    def validate_params(self) -> None:
        entry_window = int(self.params.get("entry_window", 20))
        exit_window = int(self.params.get("exit_window", 10))
        explicit_mode = "direction_mode" in self.params and self.params["direction_mode"] is not None
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if entry_window < 2 or exit_window < 2:
            raise ValueError("Breakout entry_window and exit_window must be >= 2.")
        self.params["entry_window"] = entry_window
        self.params["exit_window"] = exit_window
        self.params["allow_short"] = allow_short
        if explicit_mode:
            self.params["direction_mode"] = mode
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        # Shift by 1 so bar t compares close[t] strictly against prior bars [t-w .. t-1].
        entry_hi = rolling_high(df["high"], self.params["entry_window"]).shift(1).to_numpy(dtype=np.float64)
        entry_lo = rolling_low(df["low"], self.params["entry_window"]).shift(1).to_numpy(dtype=np.float64)
        exit_lo = rolling_low(df["low"], self.params["exit_window"]).shift(1).to_numpy(dtype=np.float64)
        exit_hi = rolling_high(df["high"], self.params["exit_window"]).shift(1).to_numpy(dtype=np.float64)
        closes = df["close"].to_numpy(dtype=np.float64)
        mode = getattr(self, "_direction_mode", "bidirectional" if self.params["allow_short"] else "long_only")
        allow_long = mode in ("bidirectional", "long_only")
        allow_short = mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0
        for i in range(len(df)):
            if not (
                np.isfinite(entry_hi[i])
                and np.isfinite(entry_lo[i])
                and np.isfinite(exit_lo[i])
                and np.isfinite(exit_hi[i])
            ):
                signals[i] = 0
                continue

            c = closes[i]
            if pos == 0:
                if allow_long and c > entry_hi[i]:
                    pos = 1
                elif allow_short and c < entry_lo[i]:
                    pos = -1
            elif pos == 1:
                if c < exit_lo[i]:
                    pos = 0
            elif pos == -1:
                if c > exit_hi[i]:
                    pos = 0

            signals[i] = pos

        return pd.Series(signals, index=df.index, dtype="int8")


STRATEGY_REGISTRY: dict[str, type[StrategyBase]] = {
    BuyAndHoldStrategy.name: BuyAndHoldStrategy,
    MovingAverageCrossoverStrategy.name: MovingAverageCrossoverStrategy,
    RsiSignalStrategy.name: RsiSignalStrategy,
    BreakoutStrategy.name: BreakoutStrategy,
}


def create_strategy(name: str, params: dict[str, Any] | None = None) -> StrategyBase:
    """Safely instantiate an approved baseline strategy by registered name."""
    key = name.strip().lower()
    if key not in STRATEGY_REGISTRY:
        raise KeyError(
            f"Unknown strategy [{key}]. Registered strategies: {', '.join(sorted(STRATEGY_REGISTRY))}"
        )
    return STRATEGY_REGISTRY[key](params=params)
