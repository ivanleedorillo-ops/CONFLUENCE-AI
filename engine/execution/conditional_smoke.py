"""CONFLUENCE AI V1.9.2 — Bounded Conditional Demo Infrastructure Smoke-Test Engine.

Implements the frozen, non-chasing, completed-bar deterministic conditional evaluator
(`v192_conditional_smoke_nonchasing_v1`), durable lifecycle state machine, automated
read-only clock evidence refresh, and Engine A integration for a single-intent bounded
native MT5 demo infrastructure smoke test (`v192-cond-smoke-auth-001`).

NON-NEGOTIABLE SAFETY & SCIENTIFIC INVARIANTS:
- Infrastructure test rules ONLY — NEVER treated as a validated profitable strategy.
- Real-money broker execution is permanently prohibited (`REAL_ACCOUNT_READ_ONLY`).
- Maintains ZERO active execution grants during passive observation until a fresh
  completed-bar signal passes ALL deterministic eligibility, clock, and pre-grant checks.
- Generates an immutable `signal_reference_price` ONLY when an eligible signal occurs
  and preserves the strict $5.00 signal-to-dispatch price-drift guard at BOTH the Python
  gateway boundary AND the MQL5 EA final execution boundary.
- Never forces a direction, never retries uncertain outcomes, never auto-reverses,
  never auto-extends the observation window across restarts, and never assumes grant or
  window expiration closes an existing broker position.
- Every resulting fill is classified strictly as `native_demo_infrastructure_test` with
  `infrastructure_test_trade = True` and `memory_eligible = False`.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.account import AccountTradeMode, MT5AccountSnapshot
from engine.execution.clock_normalizer import (
    EngineAClockMaintenanceManager,
    WinterClockPolicyAuthorizationStore,
    capture_fresh_windows_clock_evidence,
    evaluate_winter_only_bounded_policy,
    load_fresh_windows_clock_evidence,
    validate_windows_clock_evidence,
)
from engine.execution.gateway import DemoExecutionGateway
from engine.execution.grants import DemoGrantError, DemoSessionGrant, DemoSessionGrantStore, compute_fingerprint
from engine.execution.journal import (
    BeforeEntryRecord,
    DuringPositionRecord,
    TradeJournalStore,
)
from engine.execution.market_intelligence import ClockIntegrityGate, TF_SECONDS
from engine.execution.modes import ExecutionRecordClass, OperatingMode
from engine.execution.risk_gate import (
    BrokerSymbolSpec,
    DemoRiskConfig,
    SessionRiskLedger,
    evaluate_demo_entry_risk,
)
from engine.storage import ResearchStorage


class ConditionalSmokeLifecycleState(str, Enum):
    IDLE = "IDLE"
    AUTHORIZED = "AUTHORIZED"
    OBSERVING = "OBSERVING"
    SIGNAL_ELIGIBLE = "SIGNAL_ELIGIBLE"
    PREFLIGHT = "PREFLIGHT"
    GRANTED = "GRANTED"
    DISPATCHED = "DISPATCHED"
    RECONCILING = "RECONCILING"
    TERMINATED = "TERMINATED"


TerminalOutcome = Literal[
    "NONE",
    "NO_TRADE_OBSERVATION_WINDOW_EXPIRED",
    "NO_TRADE",
    "EXPIRED",
    "REJECTED",
    "EMERGENCY_STOP",
    "UNCERTAIN_QUARANTINE",
    "FILLED_INFRASTRUCTURE_TEST",
]


class ConditionalSmokePolicy(BaseModel):
    """Immutable frozen specification for `v192-cond-smoke-auth-001`."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_id: str = "v192-cond-smoke-auth-001"
    rule_set_id: str = "v192_conditional_smoke_nonchasing_v1"
    unknown_cost_buffer_authorization_id: str = "v192-smoke-unknown-cost-buf-001"
    broker_server_exact: str = "MetaQuotes-Demo"
    symbol: str = "XAUUSD"
    permitted_directions: tuple[Literal["BUY", "SELL"], ...] = ("BUY", "SELL")

    # Capital, risk & volume limits
    allocated_virtual_capital_usd: float = Field(default=10000.0, gt=0.0, le=10000.0)
    max_planned_risk_pct: float = Field(default=0.25, gt=0.0, le=0.25)
    max_planned_risk_usd: float = Field(default=25.0, gt=0.0, le=25.0)
    max_volume_lots: float = Field(default=0.01, gt=0.0, le=0.01)
    max_entries: int = Field(default=1, ge=1, le=1)
    max_open_positions: int = Field(default=1, ge=1, le=1)

    # Bounded windows & clock refresh cadence
    observation_window_seconds: int = Field(default=1800, ge=60, le=1800)
    max_grant_duration_seconds: int = Field(default=900, ge=60, le=900)
    clock_refresh_interval_seconds: int = Field(default=600, ge=60, le=720)

    # Market & execution-boundary limits
    max_spread_points: int = Field(default=80, ge=1, le=80)
    max_spread_price: float = Field(default=0.80, gt=0.0, le=0.80)
    max_signal_to_dispatch_drift_usd: float = Field(default=5.0, gt=0.0, le=5.0)
    max_quote_age_seconds: float = Field(default=10.0, gt=0.0, le=10.0)
    max_deviation_points: int = Field(default=20, ge=1, le=20)

    # Scoped conservative unknown-cost buffers (unverified assumptions, NOT confirmed broker charges)
    commission_buffer_per_lot_usd: float = Field(default=10.0, gt=0.0)
    other_fee_buffer_per_lot_usd: float = Field(default=2.0, gt=0.0)
    slippage_buffer_points_each_way: float = Field(default=25.0, gt=0.0)

    # Protective SL & TP geometry (min $12.00 ensures natural 0.01-lot flooring under $25 budget + $62/lot buffer)
    sl_atr_multiplier: float = Field(default=2.5, gt=0.0)
    sl_min_distance_usd: float = Field(default=12.0, gt=0.0)
    sl_max_distance_usd: float = Field(default=15.0, gt=0.0)
    tp_rr_ratio: float = Field(default=1.5, gt=0.0)

    # Frozen non-chasing deterministic rule parameters
    min_warmup_bars: int = Field(default=60, ge=60)
    sell_m1_rsi_min: float = 30.0
    sell_m1_rsi_max: float = 62.0
    sell_m5_rsi_min: float = 30.0
    buy_m1_rsi_min: float = 38.0
    buy_m1_rsi_max: float = 70.0
    buy_m5_rsi_max: float = 70.0
    max_ma20_atr_extension: float = 1.5
    max_m1_candle_atr_multiple: float = 2.5

    # Hard classification & prohibition invariants
    infrastructure_test_trade: Literal[True] = True
    memory_eligible: Literal[False] = False
    autonomous_strategy_eligible: Literal[False] = False
    zero_automatic_retries: Literal[True] = True
    zero_automatic_reversals: Literal[True] = True
    real_money_permanently_prohibited: Literal[True] = True

    def build_risk_config(self) -> DemoRiskConfig:
        return DemoRiskConfig(
            risk_per_position_pct=self.max_planned_risk_pct,
            allocated_strategy_budget_usd=self.allocated_virtual_capital_usd,
            max_spread_price=self.max_spread_price,
            allow_unknown_broker_costs_with_buffer=True,
            unknown_cost_buffer_authorization_id=self.unknown_cost_buffer_authorization_id,
            unknown_commission_buffer_per_lot=self.commission_buffer_per_lot_usd,
            unknown_other_cost_buffer_per_lot=self.other_fee_buffer_per_lot_usd,
            unknown_slippage_buffer_points_each_way=self.slippage_buffer_points_each_way,
        )

    def strategy_fingerprint(self) -> str:
        """Deterministic SHA-256 fingerprint of the complete frozen rule specification."""
        return compute_fingerprint(self.model_dump())

    def risk_config_fingerprint(self) -> str:
        """Deterministic SHA-256 fingerprint of the exact DemoRiskConfig."""
        return compute_fingerprint(self.build_risk_config().model_dump())


DEFAULT_CONDITIONAL_SMOKE_POLICY = ConditionalSmokePolicy()


def _finite(val: Any) -> bool:
    try:
        return math.isfinite(float(val))
    except Exception:
        return False


def _compute_sma(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    window = values[-period:]
    if not all(_finite(x) for x in window):
        return None
    return sum(window) / float(period)


def _compute_atr_14(bars: list[dict[str, Any]]) -> float | None:
    if len(bars) < 15:
        return None
    trs: list[float] = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        if not (_finite(h) and _finite(l) and _finite(pc)) or h < l:
            return None
        tr = max(h - l, abs(h - pc), abs(l - pc))
        trs.append(tr)
    if len(trs) < 14:
        return None
    val = sum(trs[-14:]) / 14.0
    return val if _finite(val) and val > 0.0 else None


def _compute_rsi_14(closes: list[float]) -> float | None:
    if len(closes) < 15:
        return None
    diffs = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    if not all(_finite(d) for d in diffs):
        return None
    recent = diffs[-14:]
    gains = [max(0.0, d) for d in recent]
    losses = [max(0.0, -d) for d in recent]
    avg_gain = sum(gains) / 14.0
    avg_loss = sum(losses) / 14.0
    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0.0 else 50.0
    rs = avg_gain / avg_loss
    val = 100.0 - (100.0 / (1.0 + rs))
    return val if _finite(val) else None


def _validate_completed_bars(
    bars: list[dict[str, Any]],
    *,
    tf: str,
    min_bars: int,
    reference_utc_ms: int,
) -> tuple[bool, list[str]]:
    """Validate warm-up length, finite OHLC, monotonicity, and strict forming-candle exclusion."""
    reasons: list[str] = []
    if not isinstance(bars, list) or len(bars) < min_bars:
        reasons.append(f"INSUFFICIENT_WARMUP_{tf}:{len(bars) if isinstance(bars, list) else 0}<{min_bars}")
        return False, reasons

    tf_ms = TF_SECONDS[tf] * 1000
    prev_ms: int | None = None
    for idx, b in enumerate(bars):
        if not isinstance(b, dict):
            reasons.append(f"INVALID_BAR_ROW_{tf}:{idx}")
            return False, reasons
        ms = b.get("ms")
        if ms is None or not isinstance(ms, (int, float)) or not math.isfinite(ms):
            reasons.append(f"MISSING_BAR_TIMESTAMP_{tf}:{idx}")
            return False, reasons
        ms_int = int(ms)
        if prev_ms is not None and ms_int <= prev_ms:
            reasons.append(f"NON_MONOTONIC_BARS_{tf}:{idx}")
            return False, reasons
        prev_ms = ms_int
        for fld in ("open", "high", "low", "close"):
            if fld not in b or not _finite(b[fld]) or float(b[fld]) <= 0.0:
                reasons.append(f"INVALID_OHLC_{tf}:{fld}:{idx}")
                return False, reasons
        if float(b["high"]) < float(b["low"]) or float(b["high"]) < max(float(b["open"]), float(b["close"])) or float(b["low"]) > min(float(b["open"]), float(b["close"])):
            reasons.append(f"INCONSISTENT_OHLC_BOUNDS_{tf}:{idx}")
            return False, reasons

    # Forming-candle exclusion (look-ahead prevention): latest bar MUST have already closed!
    last_bar_end_ms = int(bars[-1]["ms"]) + tf_ms
    if last_bar_end_ms > reference_utc_ms + 1000:  # 1s clock jitter grace; never accept active forming bar!
        reasons.append(f"FORMING_CANDLE_EXCLUDED_{tf}:bar_end_ms={last_bar_end_ms}>ref_ms={reference_utc_ms}")
        return False, reasons
    return True, []


def evaluate_conditional_smoke_eligibility(
    *,
    frames: dict[str, list[dict[str, Any]]],
    bid: float,
    ask: float,
    quote_utc: datetime,
    policy: ConditionalSmokePolicy = DEFAULT_CONDITIONAL_SMOKE_POLICY,
    evaluated_m1_bar_ids: set[str] | None = None,
    stops_level_points: int = 0,
    freeze_level_points: int = 0,
    point: float = 0.01,
    digits: int = 2,
) -> dict[str, Any]:
    """Evaluate frozen non-chasing deterministic BUY/SELL eligibility on newly completed M1 bar.

    Pure deterministic function with ZERO broker side effects and ZERO LLM calls.
    """
    ref_utc = quote_utc.astimezone(timezone.utc)
    ref_ms = int(ref_utc.timestamp() * 1000)
    rejections: list[str] = []

    if not (_finite(bid) and _finite(ask)) or bid <= 0.0 or ask <= 0.0 or ask < bid:
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": None,
            "rejection_reasons": ["INVALID_LIVE_QUOTE"],
            "indicators": {},
        }

    live_spread = round(ask - bid, 6)
    if live_spread > policy.max_spread_price + 1e-9:
        rejections.append(f"SPREAD_EXCEEDS_LIMIT:{live_spread:.2f}>{policy.max_spread_price:.2f}")

    for tf in ("M1", "M5", "M15", "H1"):
        ok_tf, tf_reasons = _validate_completed_bars(
            frames.get(tf, []),
            tf=tf,
            min_bars=policy.min_warmup_bars,
            reference_utc_ms=ref_ms,
        )
        if not ok_tf:
            rejections.extend(tf_reasons)

    if rejections:
        m1_rows = frames.get("M1") or []
        m1_id = str(int(m1_rows[-1]["ms"])) if m1_rows and isinstance(m1_rows[-1], dict) and m1_rows[-1].get("ms") is not None else None
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": m1_id,
            "rejection_reasons": rejections,
            "indicators": {},
        }

    m1_bars = frames["M1"]
    m5_bars = frames["M5"]
    m15_bars = frames["M15"]
    h1_bars = frames["H1"]

    m1_last = m1_bars[-1]
    m1_prev = m1_bars[-2]
    m1_bar_ms = int(m1_last["ms"])
    m1_bar_id = str(m1_bar_ms)
    m1_bar_iso = datetime.fromtimestamp(m1_bar_ms / 1000.0, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    if evaluated_m1_bar_ids is not None and m1_bar_id in evaluated_m1_bar_ids:
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": m1_bar_id,
            "rejection_reasons": ["DUPLICATE_M1_CANDLE_ALREADY_EVALUATED"],
            "indicators": {},
        }

    # Compute required indicators deterministically (reject if any missing/invalid)
    m1_closes = [float(b["close"]) for b in m1_bars]
    m5_closes = [float(b["close"]) for b in m5_bars]
    h1_closes = [float(b["close"]) for b in h1_bars]

    m1_ma20 = _compute_sma(m1_closes, 20)
    m1_atr14 = _compute_atr_14(m1_bars)
    m1_rsi14 = _compute_rsi_14(m1_closes)
    m5_ma20 = _compute_sma(m5_closes, 20)
    m5_ma60 = _compute_sma(m5_closes, 60)
    m5_rsi14 = _compute_rsi_14(m5_closes)
    m15_atr14 = _compute_atr_14(m15_bars)
    h1_ma20 = _compute_sma(h1_closes, 20)
    h1_ma60 = _compute_sma(h1_closes, 60)

    indicators = {
        "m1_bar_ms": m1_bar_ms,
        "m1_bar_iso": m1_bar_iso,
        "m1_open": float(m1_last["open"]),
        "m1_high": float(m1_last["high"]),
        "m1_low": float(m1_last["low"]),
        "m1_close": float(m1_last["close"]),
        "m1_prev_high": float(m1_prev["high"]),
        "m1_prev_low": float(m1_prev["low"]),
        "m1_ma20": round(m1_ma20, 4) if m1_ma20 is not None else None,
        "m1_atr14": round(m1_atr14, 5) if m1_atr14 is not None else None,
        "m1_rsi14": round(m1_rsi14, 2) if m1_rsi14 is not None else None,
        "m5_close": float(m5_bars[-1]["close"]),
        "m5_ma20": round(m5_ma20, 4) if m5_ma20 is not None else None,
        "m5_ma60": round(m5_ma60, 4) if m5_ma60 is not None else None,
        "m5_rsi14": round(m5_rsi14, 2) if m5_rsi14 is not None else None,
        "m15_atr14": round(m15_atr14, 5) if m15_atr14 is not None else None,
        "h1_ma20": round(h1_ma20, 4) if h1_ma20 is not None else None,
        "h1_ma60": round(h1_ma60, 4) if h1_ma60 is not None else None,
        "live_bid": bid,
        "live_ask": ask,
        "live_spread": live_spread,
    }
    required_vals = (m1_ma20, m1_atr14, m1_rsi14, m5_ma20, m5_ma60, m5_rsi14, m15_atr14, h1_ma20, h1_ma60)
    if any(v is None or not _finite(v) for v in required_vals):
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": m1_bar_id,
            "rejection_reasons": ["INVALID_OR_MISSING_INDICATORS"],
            "indicators": indicators,
        }

    assert m1_ma20 is not None and m1_atr14 is not None and m1_rsi14 is not None
    assert m5_ma20 is not None and m5_ma60 is not None and m5_rsi14 is not None
    assert m15_atr14 is not None and h1_ma20 is not None and h1_ma60 is not None

    m1_o = float(m1_last["open"])
    m1_h = float(m1_last["high"])
    m1_l = float(m1_last["low"])
    m1_c = float(m1_last["close"])
    m1_prev_h = float(m1_prev["high"])
    m1_prev_l = float(m1_prev["low"])
    m5_c = float(m5_bars[-1]["close"])
    m1_range = m1_h - m1_l

    sell_reasons: list[str] = []
    if "SELL" not in policy.permitted_directions:
        sell_reasons.append("SELL_NOT_PERMITTED")
    if not (m5_c < m5_ma20 and m5_ma20 < m5_ma60):
        sell_reasons.append("SELL_M5_TREND_NOT_BEARISH")
    if not (h1_ma20 < h1_ma60):
        sell_reasons.append("SELL_H1_TREND_NOT_BEARISH")
    if not (m1_c < m1_o):
        sell_reasons.append("SELL_M1_BAR_NOT_BEARISH")
    if not (m1_c < m1_ma20):
        sell_reasons.append("SELL_M1_CLOSE_ABOVE_MA20")
    if not (m1_c < m1_prev_l):
        sell_reasons.append("SELL_M1_NO_BREAK_BELOW_PREV_LOW")
    if m1_rsi14 < policy.sell_m1_rsi_min:
        sell_reasons.append(f"SELL_M1_RSI_OVERSOLD_CHASE_BLOCKED:{m1_rsi14:.2f}<{policy.sell_m1_rsi_min}")
    if m1_rsi14 > policy.sell_m1_rsi_max:
        sell_reasons.append(f"SELL_M1_RSI_TOO_HIGH:{m1_rsi14:.2f}>{policy.sell_m1_rsi_max}")
    if m5_rsi14 < policy.sell_m5_rsi_min:
        sell_reasons.append(f"SELL_M5_RSI_OVERSOLD_CHASE_BLOCKED:{m5_rsi14:.2f}<{policy.sell_m5_rsi_min}")
    if (m1_ma20 - m1_c) > policy.max_ma20_atr_extension * m1_atr14 + 1e-9:
        sell_reasons.append(f"SELL_EXCESSIVE_ATR_EXTENSION:{m1_ma20 - m1_c:.3f}>{policy.max_ma20_atr_extension * m1_atr14:.3f}")
    if m1_range > policy.max_m1_candle_atr_multiple * m1_atr14 + 1e-9:
        sell_reasons.append(f"SELL_SPIKE_CANDLE_BLOCKED:{m1_range:.3f}>{policy.max_m1_candle_atr_multiple * m1_atr14:.3f}")

    buy_reasons: list[str] = []
    if "BUY" not in policy.permitted_directions:
        buy_reasons.append("BUY_NOT_PERMITTED")
    if not (m5_c > m5_ma20 and m5_ma20 > m5_ma60):
        buy_reasons.append("BUY_M5_TREND_NOT_BULLISH")
    if not (h1_ma20 > h1_ma60):
        buy_reasons.append("BUY_H1_TREND_NOT_BULLISH")
    if not (m1_c > m1_o):
        buy_reasons.append("BUY_M1_BAR_NOT_BULLISH")
    if not (m1_c > m1_ma20):
        buy_reasons.append("BUY_M1_CLOSE_BELOW_MA20")
    if not (m1_c > m1_prev_h):
        buy_reasons.append("BUY_M1_NO_BREAK_ABOVE_PREV_HIGH")
    if m1_rsi14 < policy.buy_m1_rsi_min:
        buy_reasons.append(f"BUY_M1_RSI_TOO_LOW:{m1_rsi14:.2f}<{policy.buy_m1_rsi_min}")
    if m1_rsi14 > policy.buy_m1_rsi_max:
        buy_reasons.append(f"BUY_M1_RSI_OVERBOUGHT_CHASE_BLOCKED:{m1_rsi14:.2f}>{policy.buy_m1_rsi_max}")
    if m5_rsi14 > policy.buy_m5_rsi_max:
        buy_reasons.append(f"BUY_M5_RSI_OVERBOUGHT_CHASE_BLOCKED:{m5_rsi14:.2f}>{policy.buy_m5_rsi_max}")
    if (m1_c - m1_ma20) > policy.max_ma20_atr_extension * m1_atr14 + 1e-9:
        buy_reasons.append(f"BUY_EXCESSIVE_ATR_EXTENSION:{m1_c - m1_ma20:.3f}>{policy.max_ma20_atr_extension * m1_atr14:.3f}")
    if m1_range > policy.max_m1_candle_atr_multiple * m1_atr14 + 1e-9:
        buy_reasons.append(f"BUY_SPIKE_CANDLE_BLOCKED:{m1_range:.3f}>{policy.max_m1_candle_atr_multiple * m1_atr14:.3f}")

    sell_ok = len(sell_reasons) == 0
    buy_ok = len(buy_reasons) == 0
    if sell_ok and buy_ok:
        # Mathematically impossible because M5/H1 trend alignment is strictly mutually exclusive; fail closed regardless.
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": m1_bar_id,
            "rejection_reasons": ["MUTUAL_EXCLUSIVITY_VIOLATION_FAIL_CLOSED"],
            "indicators": indicators,
        }
    if not sell_ok and not buy_ok:
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": m1_bar_id,
            "rejection_reasons": sell_reasons + buy_reasons,
            "sell_rejection_reasons": sell_reasons,
            "buy_rejection_reasons": buy_reasons,
            "indicators": indicators,
        }

    side: Literal["BUY", "SELL"] = "BUY" if buy_ok else "SELL"
    signal_reference_price = round(ask if side == "BUY" else bid, digits)
    raw_sl_dist = round(policy.sl_atr_multiplier * m15_atr14, digits)
    sl_distance = round(max(policy.sl_min_distance_usd, min(policy.sl_max_distance_usd, raw_sl_dist)), digits)
    min_broker_dist = max(stops_level_points, freeze_level_points) * point + live_spread
    if sl_distance < min_broker_dist:
        return {
            "eligible": False,
            "side": None,
            "m1_bar_id": m1_bar_id,
            "rejection_reasons": [f"SL_BELOW_BROKER_MIN_DISTANCE:{sl_distance:.2f}<{min_broker_dist:.2f}"],
            "indicators": indicators,
        }

    stop_loss = round(
        signal_reference_price - sl_distance if side == "BUY" else signal_reference_price + sl_distance,
        digits,
    )
    take_profit = round(
        signal_reference_price + (policy.tp_rr_ratio * sl_distance)
        if side == "BUY"
        else signal_reference_price - (policy.tp_rr_ratio * sl_distance),
        digits,
    )
    signal_id = f"sig-v192smoke-{side.lower()}-{m1_bar_iso}"
    idempotency_key = f"idem-{policy.policy_id}-{signal_id}"

    return {
        "eligible": True,
        "side": side,
        "m1_bar_id": m1_bar_id,
        "m1_bar_iso": m1_bar_iso,
        "signal_id": signal_id,
        "idempotency_key": idempotency_key,
        "signal_reference_price": signal_reference_price,
        "signal_generated_at_utc": ref_utc.isoformat(),
        "sl_distance_usd": sl_distance,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "rejection_reasons": [],
        "indicators": indicators,
        "rationale": (
            f"Infrastructure smoke test ({policy.rule_set_id}): completed {side} pullback-resumption on "
            f"M1 {m1_bar_iso} aligned with bearish/bullish M5 & H1 trend "
            f"(M1 RSI={m1_rsi14:.1f}, M5 RSI={m5_rsi14:.1f}, M15 ATR=${m15_atr14:.2f}, SL=${sl_distance:.2f})."
        ),
    }


class ConditionalSmokeStateStore:
    """Durable restart-safe persistence for bounded conditional smoke-test execution."""

    STATE_REL_PATH = Path("checkpoints/conditional_smoke_state.json")
    EVAL_LOG_REL_PATH = Path("checkpoints/conditional_smoke_evaluations.jsonl")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.state_path = self.storage.resolve_safe_path(self.STATE_REL_PATH)
        self.eval_log_path = self.storage.resolve_safe_path(self.EVAL_LOG_REL_PATH)

    def load(self) -> dict[str, Any] | None:
        if not self.state_path.exists():
            return None
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Invalid conditional_smoke_state.json")
            return raw
        except Exception as exc:
            raise RuntimeError(f"Fail-closed: corrupted conditional smoke state: {exc}") from exc

    def save(self, state: dict[str, Any]) -> None:
        self.storage.atomic_write_json(self.STATE_REL_PATH, state, overwrite=True)

    def append_evaluation(self, entry: dict[str, Any]) -> None:
        self.eval_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.eval_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True, default=str) + "\n")


class ConditionalDemoSmokeController:
    """Bounded Phase E lifecycle controller integrating with Engine A, Gateway, Grants & Journal.

    Lifecycle:
      IDLE -> AUTHORIZED -> OBSERVING -> SIGNAL_ELIGIBLE -> PREFLIGHT -> GRANTED
      -> DISPATCHED -> RECONCILING -> TERMINATED
    Terminal outcomes:
      NO_TRADE_OBSERVATION_WINDOW_EXPIRED | NO_TRADE | EXPIRED | REJECTED |
      EMERGENCY_STOP | UNCERTAIN_QUARANTINE | FILLED_INFRASTRUCTURE_TEST
    """

    def __init__(
        self,
        *,
        storage: ResearchStorage,
        gateway: DemoExecutionGateway,
        grant_store: DemoSessionGrantStore,
        journal_store: TradeJournalStore,
        policy: ConditionalSmokePolicy = DEFAULT_CONDITIONAL_SMOKE_POLICY,
        clock_refresh_fn: Callable[[], dict[str, Any]] | None = None,
        margin_calc_fn: Callable[[str, float, float], float | None] | None = None,
        symbol_spec_fn: Callable[[], BrokerSymbolSpec] | None = None,
        session_id: str | None = None,
        utc_now_fn: Callable[[], datetime] | None = None,
        monotonic_fn: Callable[[], float] | None = None,
        clock_retry_backoff_seconds: float = 30.0,
    ) -> None:
        self.storage = storage
        self.gateway = gateway
        self.grant_store = grant_store
        self.journal_store = journal_store
        self.policy = policy
        self.store = ConditionalSmokeStateStore(storage)
        self.clock_refresh_fn = clock_refresh_fn or (lambda: capture_fresh_windows_clock_evidence(data_root=storage.root))
        self.margin_calc_fn = margin_calc_fn
        self.symbol_spec_fn = symbol_spec_fn
        self.session_id = session_id or f"sess-v192-cond-{uuid.uuid4().hex[:8]}"
        self.utc_now_fn = utc_now_fn or (lambda: datetime.now(timezone.utc))
        self.monotonic_fn = monotonic_fn or __import__("time").monotonic
        self._session_mono_start: float | None = None
        self._session_mono_budget_sec: float | None = None
        self._clock_maintainer = EngineAClockMaintenanceManager(
            data_root=storage.root,
            refresh_interval_seconds=float(policy.clock_refresh_interval_seconds),
            evidence_ttl_seconds=900.0,
            max_ntp_offset_seconds=1.0,
            max_future_skew_seconds=2.0,
            retry_backoff_seconds=clock_retry_backoff_seconds,
            capture_fn=self.clock_refresh_fn,
            utc_now_fn=self.utc_now_fn,
            monotonic_fn=self.monotonic_fn,
        )

    def initialize_authorization(
        self,
        *,
        operator_approval_note: str,
        now_utc: datetime | None = None,
        force_new_window: bool = False,
    ) -> dict[str, Any]:
        """Persist bounded authorization window (NEVER extends an existing window on restart!)."""
        existing = self.store.load()
        if existing is not None and not force_new_window:
            # Restart safety: NEVER silently extend an existing observation window!
            return existing

        if len(operator_approval_note.strip()) < 5:
            raise ValueError("Explicit operator_approval_note required to authorize conditional smoke window.")
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        expires = now + timedelta(seconds=self.policy.observation_window_seconds)
        state: dict[str, Any] = {
            "schema_version": "v1.9.2-conditional-smoke-state",
            "policy_id": self.policy.policy_id,
            "rule_set_id": self.policy.rule_set_id,
            "unknown_cost_buffer_authorization_id": self.policy.unknown_cost_buffer_authorization_id,
            "strategy_fingerprint": self.policy.strategy_fingerprint(),
            "risk_config_fingerprint": self.policy.risk_config_fingerprint(),
            "session_id": self.session_id,
            "lifecycle_state": ConditionalSmokeLifecycleState.AUTHORIZED.value,
            "terminal_outcome": "NONE",
            "terminal_reason": None,
            "operator_approval_note": operator_approval_note.strip(),
            "authorized_at_utc": now.isoformat(),
            "window_expires_at_utc": expires.isoformat(),
            "last_clock_refresh_utc": None,
            "evaluated_m1_bar_ids": [],
            "bars_evaluated_count": 0,
            "signals_rejected_count": 0,
            "active_grant_id": None,
            "issued_grant_ids": [],
            "signal_record": None,
            "dispatch_result": None,
            "journal_id": None,
            "existing_exposure_requires_manual_reconciliation": False,
            "transitions": [
                {"to": ConditionalSmokeLifecycleState.IDLE.value, "at_utc": now.isoformat(), "note": "init"},
                {"to": ConditionalSmokeLifecycleState.AUTHORIZED.value, "at_utc": now.isoformat(), "note": "operator_authorized"},
            ],
        }
        self.store.save(state)
        return state

    def _transition(self, state: dict[str, Any], to_state: ConditionalSmokeLifecycleState, now: datetime, note: str) -> None:
        state["lifecycle_state"] = to_state.value
        state["transitions"].append({"to": to_state.value, "at_utc": now.isoformat(), "note": note})
        self.store.save(state)

    def _terminate(
        self,
        state: dict[str, Any],
        *,
        outcome: TerminalOutcome,
        reason: str,
        now: datetime,
        open_positions_present: bool = False,
    ) -> dict[str, Any]:
        # Revoke any active grant immediately on terminal state; NEVER auto-close existing positions!
        if state.get("active_grant_id"):
            try:
                self.grant_store.revoke(state["active_grant_id"], f"conditional_smoke_terminated:{outcome}", now_utc=now)
                g_rev = self.grant_store.get(state["active_grant_id"])
                if g_rev is not None:
                    self.gateway.sync_grant_to_bridge(g_rev)
            except Exception:
                pass
            state["active_grant_id"] = None
        state["terminal_outcome"] = outcome
        state["terminal_reason"] = reason
        state["terminated_at_utc"] = now.isoformat()
        if open_positions_present:
            state["existing_exposure_requires_manual_reconciliation"] = True
        self._transition(state, ConditionalSmokeLifecycleState.TERMINATED, now, f"{outcome}:{reason}")
        return state

    def _is_window_expired(self, *, cur_now: datetime, cur_mono: float, win_exp: datetime) -> tuple[bool, str]:
        if cur_now >= win_exp:
            return True, "wall_clock_deadline_reached"
        if self._session_mono_start is not None and self._session_mono_budget_sec is not None:
            if (cur_mono - self._session_mono_start) >= self._session_mono_budget_sec:
                return True, "monotonic_elapsed_deadline_reached"
        return False, ""

    def step(
        self,
        *,
        frames: dict[str, list[dict[str, Any]]],
        spec: BrokerSymbolSpec,
        now_utc: datetime | None = None,
        live_quote_override: tuple[float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Execute ONE bounded evaluation/lifecycle tick against fresh MT5/bridge state."""
        pinned_now = now_utc is not None
        now = (now_utc or self.utc_now_fn()).astimezone(timezone.utc)
        mono_now = float(self.monotonic_fn())
        state = self.store.load()
        if state is None:
            return {"lifecycle_state": ConditionalSmokeLifecycleState.IDLE.value, "terminal_outcome": "NONE"}
        if state["lifecycle_state"] == ConditionalSmokeLifecycleState.TERMINATED.value:
            return state

        # Anchor in-process monotonic deadline once so backward OS clock jumps can NEVER extend the window
        win_exp = datetime.fromisoformat(state["window_expires_at_utc"]).astimezone(timezone.utc)
        if self._session_mono_start is None:
            self._session_mono_start = mono_now
            self._session_mono_budget_sec = max(0.0, (win_exp - now).total_seconds())

        # 0. Durable single-intent restart guard: inspect BOTH state["issued_grant_ids"] AND durable
        #    DemoSessionGrantStore records for this session_id so even a crash between grant_store.issue()
        #    and conditional_smoke_state.json write can NEVER generate an additional execution grant!
        persisted_session_grants = [
            g.grant_id for g in self.grant_store.list_grants() if g.session_id == state.get("session_id")
        ]
        all_session_grants = sorted(set((state.get("issued_grant_ids") or []) + persisted_session_grants))
        if len(all_session_grants) >= self.policy.max_entries:
            state["issued_grant_ids"] = all_session_grants
            pos = self.gateway.transport.current_broker_positions()
            return self._terminate(
                state,
                outcome="UNCERTAIN_QUARANTINE",
                reason="Prior execution grant already persisted for this authorization session; refusing additional grant across restart.",
                now=now,
                open_positions_present=len(pos) > 0,
            )

        # 1. Check durable Emergency Stop & Uncertain Quarantine FIRST (fail closed!)
        if self.gateway.emergency_stop_active or self.gateway._load_emergency_stop_fail_closed()[0]:
            pos = self.gateway.transport.current_broker_positions()
            return self._terminate(
                state,
                outcome="EMERGENCY_STOP",
                reason="Emergency stop active; bounded conditional observation halted.",
                now=now,
                open_positions_present=len(pos) > 0,
            )
        if self.gateway.unknown_outcome_quarantined or self.gateway._load_uncertain_quarantine_from_disk()[0]:
            pos = self.gateway.transport.current_broker_positions()
            return self._terminate(
                state,
                outcome="UNCERTAIN_QUARANTINE",
                reason="Uncertain broker outcome quarantine active; manual reconciliation required.",
                now=now,
                open_positions_present=len(pos) > 0,
            )

        # 2. Enforce hard observation window expiration (NEVER auto-extend!)
        expired_pre, exp_reason_pre = self._is_window_expired(cur_now=now, cur_mono=mono_now, win_exp=win_exp)
        if expired_pre:
            pos = self.gateway.transport.current_broker_positions()
            return self._terminate(
                state,
                outcome="NO_TRADE_OBSERVATION_WINDOW_EXPIRED",
                reason=(
                    f"Bounded {self.policy.observation_window_seconds}s observation window elapsed ({exp_reason_pre}) "
                    f"without an eligible non-chasing signal ({state['bars_evaluated_count']} M1 bars evaluated)."
                ),
                now=now,
                open_positions_present=len(pos) > 0,
            )

        if state["lifecycle_state"] == ConditionalSmokeLifecycleState.AUTHORIZED.value:
            self._transition(state, ConditionalSmokeLifecycleState.OBSERVING, now, "entered_bounded_observation")

        # 3. Verify ZERO active grants exist during passive observation
        if self.grant_store.active_grants(now_utc=now):
            return self._terminate(
                state,
                outcome="REJECTED",
                reason="Unexpected pre-existing active grant detected during passive observation.",
                now=now,
            )

        # 4. Automated read-only clock evidence refresh before expiry (every <= 600s)
        #    CRITICAL V1.9.2 FIX: Re-sample UTC & monotonic timestamps IMMEDIATELY after blocking
        #    NTP refresh and re-validate observation window expiration, grant state, quote freshness,
        #    NTP freshness, future skew, account identity, and EA boot identity!
        pol_store = WinterClockPolicyAuthorizationStore(self.storage.root)
        if pinned_now:
            last_ref_iso = state.get("last_clock_refresh_utc")
            need_refresh = last_ref_iso is None or (
                (now - datetime.fromisoformat(last_ref_iso).astimezone(timezone.utc)).total_seconds()
                >= self.policy.clock_refresh_interval_seconds
            )
            if need_refresh:
                ref_mono_start = float(self.monotonic_fn())
                try:
                    self.clock_refresh_fn()
                    state["last_clock_refresh_utc"] = now.isoformat()
                    self.store.save(state)
                except Exception as exc:
                    self.store.append_evaluation({"at_utc": now.isoformat(), "event": "clock_refresh_failed", "error": str(exc)})
                mono_now = float(self.monotonic_fn())
                expired_post, exp_reason_post = self._is_window_expired(cur_now=now, cur_mono=mono_now, win_exp=win_exp)
                if expired_post:
                    pos = self.gateway.transport.current_broker_positions()
                    return self._terminate(
                        state,
                        outcome="NO_TRADE_OBSERVATION_WINDOW_EXPIRED",
                        reason=(
                            f"Observation window expired during blocking clock refresh ({exp_reason_post}, "
                            f"refresh_sec={round(max(0.0, mono_now - ref_mono_start), 3)})."
                        ),
                        now=now,
                        open_positions_present=len(pos) > 0,
                    )
            eff_winter = pol_store.load_effective_policy(now_utc=now)
            wc_ev, wc_age = load_fresh_windows_clock_evidence(
                self.storage.root,
                max_age_seconds=eff_winter.max_clock_evidence_age_seconds,
                max_future_skew_seconds=2.0,
                now_utc=now,
            )
            wc_val = validate_windows_clock_evidence(wc_ev, max_ntp_offset_seconds=1.0)
        else:
            maint = self._clock_maintainer.maybe_refresh_and_load(policy_store=pol_store)
            now = maint["now_utc"]
            mono_now = float(maint["monotonic_sec"])
            if maint["refresh_attempted"]:
                if maint["refreshed"]:
                    state["last_clock_refresh_utc"] = now.isoformat()
                    self.store.save(state)
                    self.store.append_evaluation({
                        "at_utc": now.isoformat(),
                        "event": "clock_refresh_succeeded",
                        "refresh_duration_sec": maint["refresh_duration_sec"],
                        "clock_jump_detected": maint["clock_jump_detected"],
                    })
                else:
                    self.store.append_evaluation({
                        "at_utc": now.isoformat(),
                        "event": "clock_refresh_failed",
                        "refresh_duration_sec": maint["refresh_duration_sec"],
                        "error": maint["telemetry"].get("last_error") or maint["fail_closed_reason"],
                        "clock_jump_detected": maint["clock_jump_detected"],
                    })

            # Revalidate hard observation window expiration IMMEDIATELY after blocking refresh!
            # A blocking refresh must NEVER extend an authorized observation window.
            expired_post, exp_reason_post = self._is_window_expired(cur_now=now, cur_mono=mono_now, win_exp=win_exp)
            if expired_post:
                pos = self.gateway.transport.current_broker_positions()
                return self._terminate(
                    state,
                    outcome="NO_TRADE_OBSERVATION_WINDOW_EXPIRED",
                    reason=(
                        f"Bounded {self.policy.observation_window_seconds}s observation window elapsed after clock refresh "
                        f"({exp_reason_post}, {state['bars_evaluated_count']} M1 bars evaluated)."
                    ),
                    now=now,
                    open_positions_present=len(pos) > 0,
                )

            # Revalidate zero active grants using post-refresh UTC timestamp!
            if self.grant_store.active_grants(now_utc=now):
                return self._terminate(
                    state,
                    outcome="REJECTED",
                    reason="Unexpected pre-existing active grant detected after clock refresh.",
                    now=now,
                )

            eff_winter = maint["effective_policy"]
            wc_ev = maint["evidence"]
            wc_age = maint["evidence_age_seconds"]
            wc_val = maint["validation"]

        # 5. Live account, heartbeat, winter clock policy & market-freshness checks (read AFTER refresh!)
        hb = self.gateway.transport.current_heartbeat()
        acct = self.gateway.transport.current_account_snapshot()
        if hb is None or acct is None or not acct.connected:
            self.store.append_evaluation({"at_utc": now.isoformat(), "event": "skip_disconnected"})
            return state
        try:
            hb_dt = datetime.fromisoformat(hb.heartbeat_utc).astimezone(timezone.utc)
            hb_age_sec = round((now - hb_dt).total_seconds(), 3)
        except Exception:
            hb_age_sec = 9999.0
        if hb_age_sec < -2.0 or hb_age_sec > 15.0:
            self.store.append_evaluation({
                "at_utc": now.isoformat(),
                "event": "heartbeat_stale_or_future_dated",
                "heartbeat_age_sec": hb_age_sec,
            })
            return state
        if acct.trade_mode is AccountTradeMode.REAL:
            self.gateway.mode_machine.fail_closed(reason="real_account_detected_during_observation", real_account_detected=True)
            return self._terminate(
                state,
                outcome="REJECTED",
                reason="PROHIBITED: Real account detected during observation; permanently halted.",
                now=now,
            )
        if not acct.is_authoritatively_demo or acct.server.strip().lower() != self.policy.broker_server_exact.lower():
            return self._terminate(
                state,
                outcome="REJECTED",
                reason=f"Non-MetaQuotes-Demo account detected ({acct.server}/{acct.trade_mode.value}).",
                now=now,
            )

        wc_ntp_ok = bool(wc_val["ntp_offsets_within_1s"])
        wc_sync_ok = bool(wc_val["windows_time_synchronized"])

        raw_q_msc = hb.quote_time_msc
        if not eff_winter.activated_in_production or raw_q_msc is None:
            self.store.append_evaluation({"at_utc": now.isoformat(), "event": "clock_policy_inactive_or_missing_quote"})
            return state

        winter_eval = evaluate_winter_only_bounded_policy(
            raw_broker_epoch_seconds=float(raw_q_msc) / 1000.0,
            broker_server=hb.broker_server,
            local_receipt_utc=now,
            windows_time_synchronized=wc_sync_ok,
            ntp_offsets_within_1s=wc_ntp_ok,
            account_fingerprint=hb.account_fingerprint,
            terminal_identity=hb.terminal_identity,
            feed_connected=hb.terminal_connected,
            windows_sync_evidence_age_seconds=wc_age,
            ntp_evidence_age_seconds=wc_age,
            policy=eff_winter,
        )
        if not winter_eval.get("permitted_for_forward_use"):
            self.store.append_evaluation({
                "at_utc": now.isoformat(),
                "event": "clock_policy_blocked",
                "blockers": winter_eval.get("blockers"),
            })
            return state

        # Fresh quote from EA heartbeat (or explicit test override)
        bid = float(hb.bid) if hb.bid is not None else 0.0
        ask = float(hb.ask) if hb.ask is not None else 0.0
        quote_age_sec = float(winter_eval["quote_age_seconds"])
        if live_quote_override is not None:
            bid, ask, quote_age_sec = live_quote_override

        # 6. Evaluate latest completed M1 candle strictly once
        evaluated_set = set(state.get("evaluated_m1_bar_ids") or [])
        sig = evaluate_conditional_smoke_eligibility(
            frames=frames,
            bid=bid,
            ask=ask,
            quote_utc=now,
            policy=self.policy,
            evaluated_m1_bar_ids=evaluated_set,
            stops_level_points=spec.stops_level_points,
            freeze_level_points=spec.freeze_level_points,
            point=spec.point,
            digits=spec.digits,
        )
        m1_bar_id = sig.get("m1_bar_id")
        if sig["rejection_reasons"] == ["DUPLICATE_M1_CANDLE_ALREADY_EVALUATED"]:
            return state

        if m1_bar_id is not None and m1_bar_id not in evaluated_set:
            state["evaluated_m1_bar_ids"].append(m1_bar_id)
            state["bars_evaluated_count"] = int(state.get("bars_evaluated_count", 0)) + 1

        if not sig["eligible"]:
            state["signals_rejected_count"] = int(state.get("signals_rejected_count", 0)) + 1
            self.store.save(state)
            self.store.append_evaluation({
                "at_utc": now.isoformat(),
                "event": "bar_rejected",
                "m1_bar_id": m1_bar_id,
                "rejection_reasons": sig["rejection_reasons"],
            })
            return state

        # 7. SIGNAL_ELIGIBLE -> capture immutable signal_reference_price!
        self._transition(state, ConditionalSmokeLifecycleState.SIGNAL_ELIGIBLE, now, f"{sig['side']}@{sig['signal_reference_price']}")
        state["signal_record"] = sig
        self.store.save(state)

        # 8. PREFLIGHT -> revalidate 10/10 clock checks, exposure, broker margin, & risk gate
        self._transition(state, ConditionalSmokeLifecycleState.PREFLIGHT, now, "revalidating_10_clock_and_9_gates")
        clock_gate = ClockIntegrityGate().evaluate(
            windows_clock=wc_ev or {},
            quarantined_samples_count=2721,
            observed_lead_seconds=round(max(0.0, -quote_age_sec), 3),
            quote_age_seconds=max(0.0, quote_age_sec),
            broker_utc_verified=True,
            seasonal_dst_verified=False,
            forward_only_winter_policy_active=True,
            approved_seasonal_scope=f"winter_eet_utc_plus_2_bounded_until_{eff_winter.hard_expires_at_utc}",
            summer_utc_plus_3_empirically_verified=False,
            active_policy_id=eff_winter.policy_id,
            active_policy_hard_expires_at_utc=eff_winter.hard_expires_at_utc,
            feed_connected=hb.terminal_connected,
            spread_valid=(ask - bid) <= self.policy.max_spread_price + 1e-9,
            contract_spec_verified=True,
            completed_bars_aligned=True,
        )
        if not clock_gate["gate_passed"]:
            return self._terminate(
                state,
                outcome="REJECTED",
                reason=f"Clock integrity gate failed pre-dispatch: {clock_gate['blockers']}",
                now=now,
            )

        open_pos = self.gateway.transport.current_broker_positions()
        pend_ord = self.gateway.transport.current_pending_orders()
        if open_pos or pend_ord:
            return self._terminate(
                state,
                outcome="REJECTED",
                reason=f"Existing exposure present before entry (positions={len(open_pos)}, pending={len(pend_ord)}).",
                now=now,
                open_positions_present=len(open_pos) > 0,
            )
        if not hb.expert_trade_allowed:
            return self._terminate(
                state,
                outcome="REJECTED",
                reason="EA expert_trade_allowed is False; refusing to issue execution grant.",
                now=now,
            )
        if not hb.ea_boot_id:
            return self._terminate(
                state,
                outcome="REJECTED",
                reason="Missing live ea_boot_id; cannot bind single-intent grant.",
                now=now,
            )

        risk_cfg = self.policy.build_risk_config()
        ledger = SessionRiskLedger(
            daily_anchor_equity=acct.equity,
            weekly_anchor_equity=acct.equity,
            session_peak_equity=acct.equity,
        )
        margin_per_lot: float | None = None
        if self.margin_calc_fn is not None:
            margin_per_lot = self.margin_calc_fn(sig["side"], self.policy.max_volume_lots, sig["signal_reference_price"])
        preflight_risk = evaluate_demo_entry_risk(
            config=risk_cfg,
            spec=spec,
            account=acct,
            ledger=ledger,
            side=sig["side"],
            bid=bid,
            ask=ask,
            stop_loss=sig["stop_loss"],
            take_profit=sig["take_profit"],
            clock_verified=True,
            now_utc=now,
            broker_margin_required_for_one_lot=margin_per_lot,
        )
        if not preflight_risk.approved or preflight_risk.approved_volume > self.policy.max_volume_lots:
            return self._terminate(
                state,
                outcome="REJECTED",
                reason=f"Preflight risk gate rejected: {preflight_risk.decision_code} ({preflight_risk.reason})",
                now=now,
            )

        # 9. GRANTED -> Re-check observation window & EA boot identity before issuing single-intent grant!
        if not pinned_now:
            now = self.utc_now_fn().astimezone(timezone.utc)
        mono_now = float(self.monotonic_fn())
        expired_grant, exp_reason_grant = self._is_window_expired(cur_now=now, cur_mono=mono_now, win_exp=win_exp)
        if expired_grant:
            return self._terminate(
                state,
                outcome="EXPIRED",
                reason=f"Observation window expired before grant issuance ({exp_reason_grant}).",
                now=now,
            )
        hb_pre_grant = self.gateway.transport.current_heartbeat() or hb
        if hb_pre_grant.ea_boot_id != hb.ea_boot_id or not hb_pre_grant.expert_trade_allowed:
            return self._terminate(
                state,
                outcome="REJECTED",
                reason="EA boot identity or trading permission changed before grant issuance; refusing grant.",
                now=now,
            )
        remaining_sec = int(max(0.0, (win_exp - now).total_seconds()))
        if self._session_mono_start is not None and self._session_mono_budget_sec is not None:
            mono_rem = int(max(0.0, self._session_mono_budget_sec - (mono_now - self._session_mono_start)))
            remaining_sec = min(remaining_sec, mono_rem)
        grant_duration = min(self.policy.max_grant_duration_seconds, remaining_sec)
        if grant_duration < 60:
            return self._terminate(
                state,
                outcome="EXPIRED",
                reason=f"Remaining observation window ({remaining_sec}s) below minimum 60s grant duration.",
                now=now,
            )

        action_name = "market_buy" if sig["side"] == "BUY" else "market_sell"
        try:
            grant: DemoSessionGrant = self.grant_store.issue(
                session_id=state["session_id"],
                account=acct,
                authorized_symbol=self.policy.symbol,
                strategy_version=self.policy.rule_set_id,
                strategy_fingerprint=self.policy.strategy_fingerprint(),
                risk_config_fingerprint=self.policy.risk_config_fingerprint(),
                equity_allocation_usd=self.policy.allocated_virtual_capital_usd,
                duration_seconds=grant_duration,
                max_positions=self.policy.max_open_positions,
                max_entries=self.policy.max_entries,
                max_volume_lots=self.policy.max_volume_lots,
                ea_boot_id=hb.ea_boot_id,
                require_bound_ea_boot_id=True,
                permitted_actions=[action_name],
                operator_confirmation_note=state["operator_approval_note"],
                clock_verified=True,
                strategy_approved_for_demo=True,
                emergency_stopped=False,
                now_utc=now,
            )
            self.gateway.sync_grant_to_bridge(grant, ea_boot_id=hb.ea_boot_id)
        except (DemoGrantError, ValueError) as exc:
            return self._terminate(state, outcome="REJECTED", reason=f"Grant issuance failed: {exc}", now=now)

        state["active_grant_id"] = grant.grant_id
        state["issued_grant_ids"].append(grant.grant_id)
        self._transition(state, ConditionalSmokeLifecycleState.GRANTED, now, f"grant={grant.grant_id};dur={grant_duration}s")

        # 10. DISPATCHED -> Re-read fresh live quote immediately before dispatch & submit at most ONE order!
        if self.gateway.mode_machine.current_mode is not OperatingMode.MT5_DEMO:
            self.gateway.mode_machine.transition(
                OperatingMode.MT5_DEMO,
                reason=f"conditional_smoke_dispatch:{grant.grant_id}",
                actor="conditional_smoke_controller",
                is_verified_demo_account=True,
                has_valid_demo_grant=True,
                clock_verified=True,
                emergency_stopped=False,
                grant_id=grant.grant_id,
            )
        hb_disp = self.gateway.transport.current_heartbeat() or hb
        disp_bid = float(hb_disp.bid) if hb_disp.bid is not None else bid
        disp_ask = float(hb_disp.ask) if hb_disp.ask is not None else ask
        if live_quote_override is not None:
            disp_bid, disp_ask, quote_age_sec = live_quote_override

        self._transition(state, ConditionalSmokeLifecycleState.DISPATCHED, now, f"signal_id={sig['signal_id']}")
        dispatch_res = self.gateway.submit_entry_intent(
            session_id=state["session_id"],
            grant_id=grant.grant_id,
            signal_id=sig["signal_id"],
            idempotency_key=sig["idempotency_key"],
            symbol=self.policy.symbol,
            side=sig["side"],
            strategy_version=self.policy.rule_set_id,
            strategy_fingerprint=self.policy.strategy_fingerprint(),
            risk_config=risk_cfg,
            risk_config_fingerprint=self.policy.risk_config_fingerprint(),
            spec=spec,
            ledger=ledger,
            bid=disp_bid,
            ask=disp_ask,
            stop_loss=sig["stop_loss"],
            take_profit=sig["take_profit"],
            clock_verified=True,
            max_deviation_points=self.policy.max_deviation_points,
            broker_margin_required_for_one_lot=margin_per_lot,
            signal_reference_price=sig["signal_reference_price"],
            max_price_drift_price=self.policy.max_signal_to_dispatch_drift_usd,
            quote_age_seconds=quote_age_sec,
            max_quote_age_seconds=self.policy.max_quote_age_seconds,
        )
        state["dispatch_result"] = dispatch_res
        self.store.save(state)

        # 11. RECONCILING -> Persist strict native_demo_infrastructure_test journal & terminate cleanly!
        self._transition(state, ConditionalSmokeLifecycleState.RECONCILING, now, f"dispatch_status={dispatch_res.get('status')}")
        if dispatch_res.get("status") == "unknown_outcome_quarantined":
            return self._terminate(
                state,
                outcome="UNCERTAIN_QUARANTINE",
                reason=str(dispatch_res.get("reason") or "Uncertain broker outcome; never auto-retried."),
                now=now,
                open_positions_present=len(self.gateway.transport.current_broker_positions()) > 0,
            )

        if dispatch_res.get("ok") and dispatch_res.get("filled"):
            ack = dispatch_res.get("ack") or {}
            rd = dispatch_res.get("risk_decision") or {}
            entry = self.journal_store.open_entry(
                session_id=state["session_id"],
                intent_id=str(dispatch_res["intent_id"]),
                symbol=self.policy.symbol,
                record_class=ExecutionRecordClass.NATIVE_DEMO_FILL,
                before_entry=BeforeEntryRecord(
                    strategy_version=self.policy.rule_set_id,
                    signal_id=sig["signal_id"],
                    research_references=[
                        f"policy:{self.policy.policy_id}",
                        f"cost_auth:{self.policy.unknown_cost_buffer_authorization_id}",
                    ],
                    market_conditions={
                        "infrastructure_test_trade": True,
                        "signal_reference_price": sig["signal_reference_price"],
                        "indicators": sig["indicators"],
                    },
                    entry_rationale=sig["rationale"],
                    indicator_values={
                        k: float(v)
                        for k, v in (sig.get("indicators") or {}).items()
                        if isinstance(v, (int, float))
                    },
                    intended_direction=sig["side"],
                    planned_entry=float(rd.get("planned_entry_price") or sig["signal_reference_price"]),
                    stop_loss=sig["stop_loss"],
                    take_profit=sig["take_profit"],
                    planned_risk_cash=float(rd.get("planned_cash_risk") or 0.0),
                    intended_volume=float(rd.get("approved_volume") or self.policy.max_volume_lots),
                    estimated_costs_cash=round(float(rd.get("estimated_friction_per_lot") or 0.0) * float(rd.get("approved_volume") or 0.01), 4),
                    risk_decision=rd,
                    recorded_at_utc=now.isoformat(),
                ),
                during_position=DuringPositionRecord(
                    position_ticket=dispatch_res.get("position_ticket"),
                    position_identifier=dispatch_res.get("position_identifier"),
                    deal_position_id=dispatch_res.get("deal_position_id"),
                    order_ticket=dispatch_res.get("order_ticket"),
                    deal_ticket=dispatch_res.get("deal_ticket"),
                    entry_timestamp_utc=ack.get("received_at_utc") or now.isoformat(),
                    actual_execution_price=ack.get("executed_price"),
                    executed_volume=ack.get("executed_volume"),
                    protective_stop_status="broker_placed_active",
                ),
            )
            state["journal_id"] = entry.journal_id
            return self._terminate(
                state,
                outcome="FILLED_INFRASTRUCTURE_TEST",
                reason=f"Single-intent infrastructure smoke test filled (pos_ticket={dispatch_res.get('position_ticket')}); grant revoked, ready for Phase F human intervention & Phase G cleanup.",
                now=now,
                open_positions_present=True,
            )

        return self._terminate(
            state,
            outcome="REJECTED",
            reason=f"Gateway/EA rejected entry fail-closed: {dispatch_res.get('status')} ({dispatch_res.get('reason') or (dispatch_res.get('ack') or {}).get('broker_message')})",
            now=now,
            open_positions_present=len(self.gateway.transport.current_broker_positions()) > 0,
        )


def launch_live_conditional_smoke_engine_a(
    *,
    storage: ResearchStorage,
    operator_approval_note: str,
    bridge_root: Path | None = None,
    poll_interval_seconds: float = 2.0,
    policy: ConditionalSmokePolicy = DEFAULT_CONDITIONAL_SMOKE_POLICY,
    force_new_window: bool = False,
) -> dict[str, Any]:
    """Actual launchable Engine A runtime wiring ConditionalDemoSmokeController to live MT5 IPC.

    Refuses to run unless:
    - Live EA heartbeat matches `confluence-mt5-bridge-v1.9.2` and `expert_trade_allowed == True`.
    - Authoritative `MetaQuotes-Demo` account matches the active winter clock policy.
    - Explicit operator approval note is provided.
    """
    from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
    from engine.execution.account import AccountIdentityMonitor
    from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, LocalBridgeFilesystem
    from engine.execution.gateway import LocalFileBridgeTransport
    from engine.execution.intervention import PositionOwnershipRegistry
    from engine.execution.modes import OperatingModeMachine
    from engine.execution.runtime_workers import run_engine_a_process
    from engine.execution.status_snapshot import _discover_configured_bridge_root

    broot = Path(bridge_root) if bridge_root is not None else _discover_configured_bridge_root(storage)
    if broot is None or not broot.is_dir():
        raise RuntimeError("MT5 bridge root unavailable; cannot launch conditional smoke Engine A.")

    key_path = broot / "bridge.key"
    if not key_path.is_file():
        raise RuntimeError("Local bridge.key missing; cannot authenticate IPC commands.")
    bridge_secret = key_path.read_text(encoding="utf-8").strip()

    fs = LocalBridgeFilesystem(broot)
    hb = fs.read_heartbeat(max_age_seconds=15.0)
    if hb is None or hb.protocol_version != BRIDGE_PROTOCOL_VERSION:
        raise RuntimeError(f"Fresh {BRIDGE_PROTOCOL_VERSION} EA heartbeat required before launching Phase H.")
    if not hb.expert_trade_allowed:
        raise RuntimeError("EA expert_trade_allowed is False; enable InpExecutionEnabled=true & MT5 Algo Trading first.")
    if hb.account_trade_mode != "DEMO" or hb.broker_server.strip().lower() != policy.broker_server_exact.lower():
        raise RuntimeError(f"Refusing launch on non-{policy.broker_server_exact} DEMO account.")

    transport = LocalFileBridgeTransport(broot, poll_interval=0.25, max_heartbeat_age_seconds=15.0)
    grants = DemoSessionGrantStore(storage)
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    gateway = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mode_machine,
        account_monitor=monitor,
        bridge_secret=bridge_secret,
    )
    journal = TradeJournalStore(storage)
    adapter = MT5ReadOnlyAdapter()

    def _fetch_live_completed_frames() -> dict[str, list[dict[str, Any]]]:
        frames: dict[str, list[dict[str, Any]]] = {}
        with adapter.read_only_session():
            for tf in ("M1", "M5", "M15", "H1"):
                tf_const = int(getattr(adapter._mt5, f"TIMEFRAME_{tf}"))
                rates = adapter._call("copy_rates_from_pos", policy.symbol, tf_const, 1, 120)
                rows: list[dict[str, Any]] = []
                if rates is not None and len(rates) > 0:
                    for r in rates:
                        # Verified active winter UTC+2 convention (checked by WinterClockPolicy on every step!)
                        utc_sec = int(r["time"]) - 7200
                        rows.append(
                            {
                                "ms": utc_sec * 1000,
                                "open": float(r["open"]),
                                "high": float(r["high"]),
                                "low": float(r["low"]),
                                "close": float(r["close"]),
                                "tick_volume": int(r["tick_volume"]),
                                "spread": int(r["spread"]),
                            }
                        )
                frames[tf] = rows
        return frames

    def _fetch_live_spec() -> BrokerSymbolSpec:
        with adapter.read_only_session():
            si = adapter._call("symbol_info", policy.symbol)
            return BrokerSymbolSpec(
                symbol=policy.symbol,
                digits=int(si.digits),
                point=float(si.point),
                contract_size=float(si.trade_contract_size),
                tick_size=float(si.trade_tick_size),
                tick_value=float(si.trade_tick_value),
                volume_min=float(si.volume_min),
                volume_max=float(si.volume_max),
                volume_step=float(si.volume_step),
                stops_level_points=int(si.trade_stops_level),
                freeze_level_points=int(si.trade_freeze_level),
                currency_profit=str(si.currency_profit),
                account_currency="USD",
                commission_per_lot_round_turn=None,
                other_cost_per_lot=None,
                slippage_points_each_way=None,
            )

    def _calc_live_margin_per_lot(side: str, vol: float, price: float) -> float | None:
        m = adapter.calc_margin_readonly(symbol=policy.symbol, side=side, volume=vol, price=price)
        return float(m["margin_rate_per_lot"]) if m.get("ok") and m.get("margin_rate_per_lot") else None

    controller = ConditionalDemoSmokeController(
        storage=storage,
        gateway=gateway,
        grant_store=grants,
        journal_store=journal,
        policy=policy,
        margin_calc_fn=_calc_live_margin_per_lot,
    )
    controller.initialize_authorization(
        operator_approval_note=operator_approval_note,
        force_new_window=force_new_window,
    )

    eng_res = run_engine_a_process(
        storage=storage,
        mode="MT5_OBSERVATION",
        bridge_root=broot,
        poll_interval_seconds=poll_interval_seconds,
        max_ticks=0,
        conditional_controller=controller,
        conditional_frames_fn=_fetch_live_completed_frames,
        conditional_spec_fn=_fetch_live_spec,
    )
    final_state = ConditionalSmokeStateStore(storage).load()
    return {"ok": True, "engine_a_result": eng_res, "conditional_smoke_state": final_state}
