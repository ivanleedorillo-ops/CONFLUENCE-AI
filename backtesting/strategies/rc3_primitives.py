"""Phase K — V2.0.0-rc3 Diversified Causal Strategy Primitives (`rc3-primitives-v1`).

Provides 6 mathematically explicit, strictly causal, parameter-bounded deterministic strategy
primitives spanning all 6 Phase K research families across XAUUSD & EURUSD (M15, H1, H4):

  - Family 1 (`trend_continuation`): Fast/slow SMA trend + longer-window causal trend alignment
    + pullback-to-fast-MA continuation entry.
  - Family 2 (`breakout_retest`): Causal prior-N-bar rolling range breakout followed by an
    objective retest holding above/below the broken range boundary.
  - Family 3 (`mean_reversion_zscore`): Causal rolling z-score deviation from local SMA with
    bounded entry threshold and midpoint reversion exit (plus optional volatility cap).
  - Family 4 (`volatility_filtered_trend`): Causal MA crossover gated by a predeclared rolling
    ATR volatility percentile band to filter low-volatility chop or extreme spikes.
  - Family 5 (`bidirectional_structure`): Causal 3-bar fractal confirmed Break-of-Structure (BOS)
    supporting independent long and short entry rules without bull-only bias.
  - Family 6 (`mtf_confluence`): Completed higher-timeframe trend proxy (non-overlapping block
    aggregation strictly aligned to completed higher-TF periods) confirming lower-TF pullback/breakout.

NON-NEGOTIABLE SCIENTIFIC INVARIANTS:
  - ZERO look-ahead bias: every signal at bar index `i` uses strictly bars `[0..i]` (completed
    bars only; 3-bar fractals at bar `k` are confirmed only at `k+1 <= i`).
  - Broker tick volume is NEVER misrepresented as centralized exchange volume.
  - These are testable research hypotheses, NOT validated or profitable trading strategies.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from backtesting.strategies.base import StrategyBase
from backtesting.strategies.baselines import STRATEGY_REGISTRY, DirectionMode, resolve_direction_mode
from engine.features.technical import atr as compute_atr
from engine.features.technical import rolling_high, rolling_low, rsi, sma

SUPPORTED_RC3_INSTRUMENTS: tuple[str, ...] = ("XAUUSD", "EURUSD")
SUPPORTED_RC3_TIMEFRAMES: tuple[str, ...] = ("M15", "H1", "H4")


class TrendContinuationStrategy(StrategyBase):
    """Family 1: Causal macro-trend aligned pullback continuation."""

    name = "trend_continuation"
    version = "1.0.0"
    description = "Causal fast/slow/macro SMA alignment with pullback-and-resume continuation trigger."

    def validate_params(self) -> None:
        fast = int(self.params.get("fast_window", 12))
        slow = int(self.params.get("slow_window", 36))
        macro = int(self.params.get("macro_window", 96))
        pullback_atr = float(self.params.get("pullback_atr_band", 0.5))
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if not (2 <= fast < slow < macro <= 400):
            raise ValueError("trend_continuation requires 2 <= fast_window < slow_window < macro_window <= 400.")
        if not (0.05 <= pullback_atr <= 3.0):
            raise ValueError("pullback_atr_band must lie in [0.05, 3.0].")
        self.params.update(
            fast_window=fast,
            slow_window=slow,
            macro_window=macro,
            pullback_atr_band=pullback_atr,
            allow_short=allow_short,
            direction_mode=mode,
        )
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].to_numpy(dtype=np.float64)
        low = df["low"].to_numpy(dtype=np.float64)
        high = df["high"].to_numpy(dtype=np.float64)
        fast = sma(df["close"], self.params["fast_window"]).to_numpy(dtype=np.float64)
        slow = sma(df["close"], self.params["slow_window"]).to_numpy(dtype=np.float64)
        macro = sma(df["close"], self.params["macro_window"]).to_numpy(dtype=np.float64)
        atr14 = compute_atr(df, 14).to_numpy(dtype=np.float64)
        band = self.params["pullback_atr_band"]
        allow_long = self._direction_mode in ("bidirectional", "long_only")
        allow_short = self._direction_mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0
        for i in range(1, len(df)):
            if not all(np.isfinite([fast[i], slow[i], macro[i], atr14[i]])) or atr14[i] <= 0:
                continue
            bull_trend = fast[i] > slow[i] and slow[i] > macro[i]
            bear_trend = fast[i] < slow[i] and slow[i] < macro[i]
            if pos == 0:
                # Causal pullback into fast MA band followed by bullish/bearish close resume
                if allow_long and bull_trend and low[i] <= fast[i] + band * atr14[i] and close[i] > fast[i]:
                    pos = 1
                elif allow_short and bear_trend and high[i] >= fast[i] - band * atr14[i] and close[i] < fast[i]:
                    pos = -1
            elif pos == 1:
                if close[i] < slow[i] or not bull_trend:
                    pos = 0
            elif pos == -1:
                if close[i] > slow[i] or not bear_trend:
                    pos = 0
            signals[i] = pos
        return pd.Series(signals, index=df.index, dtype="int8")


class BreakoutRetestStrategy(StrategyBase):
    """Family 2: Causal prior range breakout followed by objective boundary retest."""

    name = "breakout_retest"
    version = "1.0.0"
    description = "Prior rolling-range breakout confirmed by objective boundary retest within bounded bars."

    def validate_params(self) -> None:
        range_w = int(self.params.get("range_window", 24))
        retest_bars = int(self.params.get("retest_window_bars", 6))
        tol_atr = float(self.params.get("retest_tolerance_atr", 0.35))
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if not (5 <= range_w <= 200):
            raise ValueError("range_window must lie in [5, 200].")
        if not (1 <= retest_bars <= 24):
            raise ValueError("retest_window_bars must lie in [1, 24].")
        if not (0.05 <= tol_atr <= 2.0):
            raise ValueError("retest_tolerance_atr must lie in [0.05, 2.0].")
        self.params.update(
            range_window=range_w,
            retest_window_bars=retest_bars,
            retest_tolerance_atr=tol_atr,
            allow_short=allow_short,
            direction_mode=mode,
        )
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].to_numpy(dtype=np.float64)
        high = df["high"].to_numpy(dtype=np.float64)
        low = df["low"].to_numpy(dtype=np.float64)
        prior_hi = rolling_high(df["high"], self.params["range_window"]).shift(1).to_numpy(dtype=np.float64)
        prior_lo = rolling_low(df["low"], self.params["range_window"]).shift(1).to_numpy(dtype=np.float64)
        atr14 = compute_atr(df, 14).to_numpy(dtype=np.float64)
        retest_w = self.params["retest_window_bars"]
        tol = self.params["retest_tolerance_atr"]
        allow_long = self._direction_mode in ("bidirectional", "long_only")
        allow_short = self._direction_mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0
        pending_dir = 0
        pending_level = 0.0
        pending_age = 0

        for i in range(len(df)):
            if not all(np.isfinite([prior_hi[i], prior_lo[i], atr14[i]])) or atr14[i] <= 0:
                continue
            mid = 0.5 * (prior_hi[i] + prior_lo[i])
            if pos == 0:
                if pending_dir != 0:
                    pending_age += 1
                    if pending_age > retest_w:
                        pending_dir = 0
                    elif pending_dir == 1 and low[i] <= pending_level + tol * atr14[i] and close[i] > pending_level:
                        pos = 1
                        pending_dir = 0
                    elif pending_dir == -1 and high[i] >= pending_level - tol * atr14[i] and close[i] < pending_level:
                        pos = -1
                        pending_dir = 0
                if pos == 0 and pending_dir == 0:
                    if allow_long and close[i] > prior_hi[i]:
                        pending_dir = 1
                        pending_level = prior_hi[i]
                        pending_age = 0
                    elif allow_short and close[i] < prior_lo[i]:
                        pending_dir = -1
                        pending_level = prior_lo[i]
                        pending_age = 0
            elif pos == 1 and close[i] < mid:
                pos = 0
            elif pos == -1 and close[i] > mid:
                pos = 0
            signals[i] = pos
        return pd.Series(signals, index=df.index, dtype="int8")


class MeanReversionZScoreStrategy(StrategyBase):
    """Family 3: Causal rolling z-score deviation with bounded midpoint reversion exit."""

    name = "mean_reversion_zscore"
    version = "1.0.0"
    description = "Causal rolling z-score mean-reversion benchmark with strict entry/exit bounds."

    def validate_params(self) -> None:
        window = int(self.params.get("window", 20))
        entry_z = float(self.params.get("entry_z", 2.0))
        exit_z = float(self.params.get("exit_z", 0.2))
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if not (5 <= window <= 200):
            raise ValueError("window must lie in [5, 200].")
        if not (0.5 <= entry_z <= 4.0) or not (0.0 <= exit_z < entry_z):
            raise ValueError("Require 0 <= exit_z < entry_z <= 4.0 and entry_z >= 0.5.")
        self.params.update(
            window=window,
            entry_z=entry_z,
            exit_z=exit_z,
            allow_short=allow_short,
            direction_mode=mode,
        )
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        w = self.params["window"]
        entry_z = self.params["entry_z"]
        exit_z = self.params["exit_z"]
        mean = df["close"].rolling(w, min_periods=w).mean().to_numpy(dtype=np.float64)
        std = df["close"].rolling(w, min_periods=w).std(ddof=1).to_numpy(dtype=np.float64)
        close = df["close"].to_numpy(dtype=np.float64)
        allow_long = self._direction_mode in ("bidirectional", "long_only")
        allow_short = self._direction_mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0
        for i in range(len(df)):
            if not (np.isfinite(mean[i]) and np.isfinite(std[i]) and std[i] > 1e-12):
                continue
            z = (close[i] - mean[i]) / std[i]
            if pos == 0:
                if allow_long and z <= -entry_z:
                    pos = 1
                elif allow_short and z >= entry_z:
                    pos = -1
            elif pos == 1 and z >= -exit_z:
                pos = 0
            elif pos == -1 and z <= exit_z:
                pos = 0
            signals[i] = pos
        return pd.Series(signals, index=df.index, dtype="int8")


class VolatilityFilteredTrendStrategy(StrategyBase):
    """Family 4: Predeclared causal ATR volatility-percentile gate on MA trend entries."""

    name = "volatility_filtered_trend"
    version = "1.0.0"
    description = "Causal MA trend crossover gated by predeclared rolling ATR percentile band."

    def validate_params(self) -> None:
        fast = int(self.params.get("fast_window", 20))
        slow = int(self.params.get("slow_window", 60))
        vol_lookback = int(self.params.get("vol_lookback", 100))
        min_vol_pct = float(self.params.get("min_vol_percentile", 0.35))
        max_vol_pct = float(self.params.get("max_vol_percentile", 0.90))
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if not (2 <= fast < slow <= 300):
            raise ValueError("Require 2 <= fast_window < slow_window <= 300.")
        if not (20 <= vol_lookback <= 500):
            raise ValueError("vol_lookback must lie in [20, 500].")
        if not (0.0 <= min_vol_pct < max_vol_pct <= 1.0):
            raise ValueError("Require 0.0 <= min_vol_percentile < max_vol_percentile <= 1.0.")
        self.params.update(
            fast_window=fast,
            slow_window=slow,
            vol_lookback=vol_lookback,
            min_vol_percentile=min_vol_pct,
            max_vol_percentile=max_vol_pct,
            allow_short=allow_short,
            direction_mode=mode,
        )
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        fast = sma(df["close"], self.params["fast_window"]).to_numpy(dtype=np.float64)
        slow = sma(df["close"], self.params["slow_window"]).to_numpy(dtype=np.float64)
        atr_s = compute_atr(df, 14)
        lb = self.params["vol_lookback"]
        q_lo = atr_s.rolling(lb, min_periods=max(20, lb // 2)).quantile(self.params["min_vol_percentile"]).to_numpy(dtype=np.float64)
        q_hi = atr_s.rolling(lb, min_periods=max(20, lb // 2)).quantile(self.params["max_vol_percentile"]).to_numpy(dtype=np.float64)
        atr_v = atr_s.to_numpy(dtype=np.float64)
        allow_long = self._direction_mode in ("bidirectional", "long_only")
        allow_short = self._direction_mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0
        for i in range(len(df)):
            if not all(np.isfinite([fast[i], slow[i], atr_v[i], q_lo[i], q_hi[i]])):
                continue
            vol_ok = q_lo[i] <= atr_v[i] <= q_hi[i]
            if pos == 0:
                if vol_ok:
                    if allow_long and fast[i] > slow[i]:
                        pos = 1
                    elif allow_short and fast[i] < slow[i]:
                        pos = -1
            elif pos == 1 and fast[i] <= slow[i]:
                pos = 0
            elif pos == -1 and fast[i] >= slow[i]:
                pos = 0
            signals[i] = pos
        return pd.Series(signals, index=df.index, dtype="int8")


class BidirectionalStructureStrategy(StrategyBase):
    """Family 5: Strictly causal 3-bar fractal Break-of-Structure (independent long & short)."""

    name = "bidirectional_structure"
    version = "1.0.0"
    description = "Causal 3-bar fractal Break-of-Structure (BOS) supporting symmetric long and short entries."

    def validate_params(self) -> None:
        rsi_w = int(self.params.get("rsi_window", 14))
        long_rsi_min = float(self.params.get("long_rsi_min", 52.0))
        short_rsi_max = float(self.params.get("short_rsi_max", 48.0))
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if not (2 <= rsi_w <= 100):
            raise ValueError("rsi_window must lie in [2, 100].")
        if not (30.0 <= short_rsi_max <= 55.0 and 45.0 <= long_rsi_min <= 70.0):
            raise ValueError("RSI confirmation thresholds out of allowed bounds.")
        self.params.update(
            rsi_window=rsi_w,
            long_rsi_min=long_rsi_min,
            short_rsi_max=short_rsi_max,
            allow_short=allow_short,
            direction_mode=mode,
        )
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].to_numpy(dtype=np.float64)
        high = df["high"].to_numpy(dtype=np.float64)
        low = df["low"].to_numpy(dtype=np.float64)
        rsi_v = rsi(df["close"], self.params["rsi_window"]).to_numpy(dtype=np.float64)
        allow_long = self._direction_mode in ("bidirectional", "long_only")
        allow_short = self._direction_mode in ("bidirectional", "short_only")

        signals = np.zeros(len(df), dtype=np.int8)
        last_swing_high = np.nan
        last_swing_low = np.nan
        pos = 0

        for i in range(2, len(df)):
            # Bar i-1 is strictly confirmed as a 3-bar fractal ONLY at bar i close (zero look-ahead!)
            k = i - 1
            if high[k] > high[k - 1] and high[k] > high[i]:
                last_swing_high = high[k]
            if low[k] < low[k - 1] and low[k] < low[i]:
                last_swing_low = low[k]
            if not (np.isfinite(last_swing_high) and np.isfinite(last_swing_low) and np.isfinite(rsi_v[i])):
                continue
            if pos == 0:
                if allow_long and close[i] > last_swing_high and rsi_v[i] >= self.params["long_rsi_min"]:
                    pos = 1
                elif allow_short and close[i] < last_swing_low and rsi_v[i] <= self.params["short_rsi_max"]:
                    pos = -1
            elif pos == 1 and close[i] < last_swing_low:
                pos = 0
            elif pos == -1 and close[i] > last_swing_high:
                pos = 0
            signals[i] = pos
        return pd.Series(signals, index=df.index, dtype="int8")


class MtfConfluenceStrategy(StrategyBase):
    """Family 6: Completed higher-timeframe block trend confirming lower-timeframe entries."""

    name = "mtf_confluence"
    version = "1.0.0"
    description = "Completed higher-TF bar-block trend filter gating lower-TF causal RSI/MA confluence."

    def validate_params(self) -> None:
        htf_ratio = int(self.params.get("htf_bar_ratio", 4))  # e.g., 4 x M15 = H1, 4 x H1 = H4
        htf_fast = int(self.params.get("htf_fast_bars", 8))
        htf_slow = int(self.params.get("htf_slow_bars", 20))
        ltf_fast = int(self.params.get("ltf_fast_window", 10))
        ltf_slow = int(self.params.get("ltf_slow_window", 25))
        mode, allow_short = resolve_direction_mode(self.params, default_allow_short=True)
        if not (2 <= htf_ratio <= 16):
            raise ValueError("htf_bar_ratio must lie in [2, 16].")
        if not (2 <= htf_fast < htf_slow <= 100):
            raise ValueError("Require 2 <= htf_fast_bars < htf_slow_bars <= 100.")
        if not (2 <= ltf_fast < ltf_slow <= 200):
            raise ValueError("Require 2 <= ltf_fast_window < ltf_slow_window <= 200.")
        self.params.update(
            htf_bar_ratio=htf_ratio,
            htf_fast_bars=htf_fast,
            htf_slow_bars=htf_slow,
            ltf_fast_window=ltf_fast,
            ltf_slow_window=ltf_slow,
            allow_short=allow_short,
            direction_mode=mode,
        )
        self._direction_mode: DirectionMode = mode

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"].to_numpy(dtype=np.float64)
        ltf_f = sma(df["close"], self.params["ltf_fast_window"]).to_numpy(dtype=np.float64)
        ltf_s = sma(df["close"], self.params["ltf_slow_window"]).to_numpy(dtype=np.float64)
        r = self.params["htf_bar_ratio"]
        hf = self.params["htf_fast_bars"]
        hs = self.params["htf_slow_bars"]
        allow_long = self._direction_mode in ("bidirectional", "long_only")
        allow_short = self._direction_mode in ("bidirectional", "short_only")

        completed_htf_closes: list[float] = []
        htf_trend = 0  # +1 bull, -1 bear, 0 flat/unready
        signals = np.zeros(len(df), dtype=np.int8)
        pos = 0

        for i in range(len(df)):
            # Completed non-overlapping higher-TF bar closes ONLY at bar index (k*r - 1) -> zero look-ahead!
            if (i + 1) % r == 0:
                completed_htf_closes.append(close[i])
                if len(completed_htf_closes) >= hs:
                    h_fast_val = float(np.mean(completed_htf_closes[-hf:]))
                    h_slow_val = float(np.mean(completed_htf_closes[-hs:]))
                    htf_trend = 1 if h_fast_val > h_slow_val else (-1 if h_fast_val < h_slow_val else 0)
            if htf_trend == 0 or not (np.isfinite(ltf_f[i]) and np.isfinite(ltf_s[i])):
                continue
            if pos == 0:
                if allow_long and htf_trend == 1 and ltf_f[i] > ltf_s[i]:
                    pos = 1
                elif allow_short and htf_trend == -1 and ltf_f[i] < ltf_s[i]:
                    pos = -1
            elif pos == 1 and (htf_trend != 1 or ltf_f[i] <= ltf_s[i]):
                pos = 0
            elif pos == -1 and (htf_trend != -1 or ltf_f[i] >= ltf_s[i]):
                pos = 0
            signals[i] = pos
        return pd.Series(signals, index=df.index, dtype="int8")


RC3_PRIMITIVE_REGISTRY: dict[str, type[StrategyBase]] = {
    TrendContinuationStrategy.name: TrendContinuationStrategy,
    BreakoutRetestStrategy.name: BreakoutRetestStrategy,
    MeanReversionZScoreStrategy.name: MeanReversionZScoreStrategy,
    VolatilityFilteredTrendStrategy.name: VolatilityFilteredTrendStrategy,
    BidirectionalStructureStrategy.name: BidirectionalStructureStrategy,
    MtfConfluenceStrategy.name: MtfConfluenceStrategy,
}

ALL_APPROVED_RESEARCH_STRATEGIES: dict[str, type[StrategyBase]] = {
    **STRATEGY_REGISTRY,
    **RC3_PRIMITIVE_REGISTRY,
}


def create_research_strategy(name: str, params: dict[str, Any] | None = None) -> StrategyBase:
    """Safely instantiate any approved baseline or rc3 diversified primitive strategy."""
    key = name.strip().lower()
    if key not in ALL_APPROVED_RESEARCH_STRATEGIES:
        raise KeyError(
            f"Unknown strategy [{key}]. Approved strategies: {', '.join(sorted(ALL_APPROVED_RESEARCH_STRATEGIES))}"
        )
    return ALL_APPROVED_RESEARCH_STRATEGIES[key](params=params)
