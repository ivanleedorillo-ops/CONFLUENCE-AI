"""V1.9.5 Bounded Autonomous Native Demo Session Runtime & Shadow Strategy Replay Validator.

Implements the complete Section 8.1–8.7 bounded autonomous workflow and Experiment 3
shadow-vs-replay comparator:
- Enforces Section 8.2 initial demo policy bounds independently at the execution boundary:
  - Verified MetaQuotes-Demo only, XAUUSD only
  - $10,000 virtual capital allocation, 0.25% / $25 max planned risk per trade
  - 0.01 lots cap initially, 1 simultaneous position, max 3 entries per UTC day
  - >= 30-minute (1,800s) post-stop-out cooldown
  - 1.0% daily loss breaker, 2.5% weekly loss breaker, 4.0% peak drawdown breaker, 3 consecutive losses
  - 80-point spread ceiling, verified clock freshness, 0 automatic retries, mandatory protective SL
  - Strict NO_TRADE_INSUFFICIENT_RISK_BUDGET when 0.01 lot exceeds authorized risk budget
- Explicit SessionEndExposurePolicy: stopping local software NEVER auto-liquidates broker-hosted
  positions as an undocumented side effect.
- ShadowStrategyComparator: records hypothetical shadow decisions in MT5_SHADOW mode and audits
  differences against deterministic replay on identical bars (never mislabeled as broker fills).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.account import MT5AccountSnapshot
from engine.execution.gateway import DemoExecutionGateway
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.journal import BeforeEntryRecord, TradeJournalStore
from engine.execution.modes import ExecutionRecordClass, OperatingMode
from engine.execution.research_pipeline import InterEngineEventPipeline
from engine.execution.risk_gate import (
    BrokerSymbolSpec,
    DemoRiskConfig,
    SessionRiskLedger,
    evaluate_demo_entry_risk,
)
from engine.storage import ResearchStorage


class V195BoundedDemoPolicy(BaseModel):
    """Exact Section 8.2 bounded autonomous demo session risk & pacing policy."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_id: str = "v195_bounded_autonomous_demo_default"
    authorized_broker_server: str = "MetaQuotes-Demo"
    authorized_symbol: str = "XAUUSD"
    virtual_capital_allocation_usd: float = Field(default=10000.0, gt=0.0)
    max_planned_risk_pct: float = Field(default=0.25, gt=0.0, le=1.0)
    max_planned_risk_cash_usd: float = Field(default=25.0, gt=0.0)
    max_volume_lots: float = Field(default=0.01, gt=0.0, le=0.10)
    max_simultaneous_positions: int = Field(default=1, ge=1, le=1)
    max_entries_per_utc_day: int = Field(default=3, ge=1, le=5)
    post_stop_out_cooldown_seconds: int = Field(default=1800, ge=1800)
    daily_loss_breaker_pct: float = Field(default=1.0, gt=0.0, le=5.0)
    weekly_loss_breaker_pct: float = Field(default=2.5, gt=0.0, le=10.0)
    peak_drawdown_breaker_pct: float = Field(default=4.0, gt=0.0, le=15.0)
    consecutive_loss_breaker: int = Field(default=3, ge=1, le=10)
    max_spread_points: int = Field(default=80, ge=1, le=200)
    max_session_duration_seconds: int = Field(default=14400, ge=60, le=14400)
    automatic_retries: int = Field(default=0, ge=0, le=0)
    mandatory_protective_stop_loss: bool = True
    session_end_exposure_policy: Literal[
        "operator_manual_close_required",
        "preserve_broker_stops_supervise_until_manual_close",
    ] = "preserve_broker_stops_supervise_until_manual_close"
    auto_liquidate_on_emergency_stop: bool = False
    allow_unknown_broker_costs_with_buffer: bool = False
    unknown_cost_buffer_authorization_id: str | None = None
    unknown_commission_buffer_per_lot: float | None = None
    unknown_other_cost_buffer_per_lot: float | None = None
    unknown_slippage_buffer_points_each_way: float | None = None

    def to_demo_risk_config(self) -> DemoRiskConfig:
        return DemoRiskConfig(
            risk_per_position_pct=self.max_planned_risk_pct,
            ordinary_hard_cap_pct=1.0,
            aggregate_open_risk_pct=min(1.0, self.max_planned_risk_pct),
            daily_loss_limit_pct=self.daily_loss_breaker_pct,
            weekly_loss_limit_pct=self.weekly_loss_breaker_pct,
            peak_session_drawdown_limit_pct=self.peak_drawdown_breaker_pct,
            consecutive_loss_limit=self.consecutive_loss_breaker,
            max_concurrent_ai_positions=self.max_simultaneous_positions,
            allocated_strategy_budget_usd=self.virtual_capital_allocation_usd,
            max_spread_price=round(self.max_spread_points * 0.01, 4),
            allow_unknown_broker_costs_with_buffer=self.allow_unknown_broker_costs_with_buffer,
            unknown_cost_buffer_authorization_id=self.unknown_cost_buffer_authorization_id,
            unknown_commission_buffer_per_lot=self.unknown_commission_buffer_per_lot,
            unknown_other_cost_buffer_per_lot=self.unknown_other_cost_buffer_per_lot,
            unknown_slippage_buffer_points_each_way=self.unknown_slippage_buffer_points_each_way,
        )

    def risk_config_fingerprint(self) -> str:
        """Deterministic 64-char SHA-256 fingerprint of this bounded demo risk policy."""
        canonical = json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()


@dataclass(frozen=True)
class CandidateSignal:
    """Deterministic completed-bar candidate produced by a frozen strategy evaluator."""

    signal_id: str
    bar_ms: int
    symbol: str
    side: Literal["BUY", "SELL"]
    stop_loss: float
    take_profit: float | None
    rationale: str
    market_regime: str
    strategy_version: str
    strategy_fingerprint: str
    indicator_values: dict[str, float | None]


class AutonomousSessionStateStore:
    """Durable state for UTC daily entry counts, post-stop-out cooldown, and session decisions."""

    STATE_REL_PATH = Path("checkpoints/v195_autonomous_session_state.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.STATE_REL_PATH)

    def load(self) -> dict[str, Any]:
        if not self._path.is_file():
            return {
                "schema_version": 1,
                "entries_by_utc_day": {},
                "last_stop_out_utc": None,
                "recent_decisions": [],
                "updated_at_utc": None,
            }
        return json.loads(self._path.read_text(encoding="utf-8"))

    def save(self, data: dict[str, Any]) -> None:
        data["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.STATE_REL_PATH, data, overwrite=True)

    def entries_today(self, now_utc: datetime) -> int:
        day_key = now_utc.astimezone(timezone.utc).strftime("%Y-%m-%d")
        return int((self.load().get("entries_by_utc_day") or {}).get(day_key, 0))

    def record_entry_dispatched(self, now_utc: datetime) -> int:
        data = self.load()
        day_key = now_utc.astimezone(timezone.utc).strftime("%Y-%m-%d")
        counts = dict(data.get("entries_by_utc_day") or {})
        counts[day_key] = int(counts.get(day_key, 0)) + 1
        data["entries_by_utc_day"] = counts
        self.save(data)
        return counts[day_key]

    def record_stop_out(self, stopped_at_utc: datetime) -> None:
        data = self.load()
        data["last_stop_out_utc"] = stopped_at_utc.astimezone(timezone.utc).isoformat()
        self.save(data)

    def cooldown_remaining_seconds(self, now_utc: datetime, cooldown_seconds: int) -> float:
        raw = self.load().get("last_stop_out_utc")
        if not raw:
            return 0.0
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc)
        elapsed = (now_utc.astimezone(timezone.utc) - dt).total_seconds()
        return max(0.0, round(cooldown_seconds - elapsed, 2))

    def append_decision(self, record: dict[str, Any]) -> None:
        data = self.load()
        hist = list(data.get("recent_decisions") or [])
        hist.append(record)
        data["recent_decisions"] = hist[-50:]
        self.save(data)


class BoundedAutonomousDemoRuntime:
    """Section 8.1 16-step deterministic bounded demo execution evaluator & supervisor.

    NEVER forces a trade, NEVER bypasses risk or grant gates, NEVER runs LLM inference
    in the execution path, and defaults strictly to non-executing observation/shadow unless
    an active account-bound DemoSessionGrant and verified strategy exist.
    """

    def __init__(
        self,
        *,
        storage: ResearchStorage,
        policy: V195BoundedDemoPolicy,
        gateway: DemoExecutionGateway,
        grant_store: DemoSessionGrantStore,
        ownership_registry: PositionOwnershipRegistry,
        journal_store: TradeJournalStore,
        strategy_evaluator: Callable[[dict[str, Any]], CandidateSignal | None],
    ) -> None:
        self.storage = storage
        self.policy = policy
        self.gateway = gateway
        self.grant_store = grant_store
        self.ownership = ownership_registry
        self.journal = journal_store
        self.strategy_evaluator = strategy_evaluator
        self.state_store = AutonomousSessionStateStore(storage)
        self.pipeline = InterEngineEventPipeline(storage)

    def evaluate_completed_bar(
        self,
        *,
        mode: OperatingMode,
        session_id: str,
        grant_id: str | None,
        ea_boot_id: str,
        account: MT5AccountSnapshot,
        spec: BrokerSymbolSpec,
        bid: float,
        ask: float,
        clock_integrity_ok: bool,
        feed_continuous_ok: bool,
        resource_reject_execution: bool,
        strategy_eligible_for_demo: bool,
        ledger: SessionRiskLedger,
        completed_bar_context: dict[str, Any],
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute one deterministic completed-bar evaluation across all Section 8.1 gates."""
        now_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_iso = now_dt.isoformat()

        def _reject(code: str, reason: str, **extra: Any) -> dict[str, Any]:
            rec = {
                "evaluated_at_utc": now_iso,
                "mode": mode.value,
                "session_id": session_id,
                "outcome": code,
                "reason": reason,
                "broker_order_submitted": False,
                **extra,
            }
            self.state_store.append_decision(rec)
            return rec

        # Gate 1–2: Clock, feed, and resource integrity
        if not clock_integrity_ok or not feed_continuous_ok:
            return _reject("NO_TRADE_CLOCK_OR_FEED_UNVERIFIED", "Clock integrity or live market feed failed validation.")
        if resource_reject_execution:
            return _reject("NO_TRADE_RESOURCE_PRESSURE", "Local host resource guard rejected new execution.")

        # Gate 3: Account mode & symbol scope
        if not account.is_authoritatively_demo:
            return _reject("NO_TRADE_NON_DEMO_ACCOUNT", f"Account trade_mode={account.trade_mode.value}; real money permanently prohibited.")
        if account.server.strip().lower() != self.policy.authorized_broker_server.strip().lower():
            return _reject("NO_TRADE_BROKER_MISMATCH", f"Server {account.server} != {self.policy.authorized_broker_server}.")

        # Gate 4: Deterministic frozen strategy evaluation on completed bar
        signal = self.strategy_evaluator(completed_bar_context)
        if signal is None:
            return _reject("NO_TRADE_NO_ELIGIBLE_SIGNAL", "Frozen deterministic strategy found no eligible setup on completed bar.")
        if signal.symbol.upper().strip() != self.policy.authorized_symbol.upper().strip():
            return _reject("NO_TRADE_SYMBOL_OUT_OF_SCOPE", f"Signal symbol {signal.symbol} != {self.policy.authorized_symbol}.")
        if self.ownership.is_signal_consumed(signal.signal_id):
            return _reject("NO_TRADE_SIGNAL_ALREADY_CONSUMED", f"Signal [{signal.signal_id}] already consumed (reopen lockout).")

        # Gate 5: Pacing & cooldown bounds
        entries_today = self.state_store.entries_today(now_dt)
        if entries_today >= self.policy.max_entries_per_utc_day:
            return _reject(
                "NO_TRADE_DAILY_ENTRY_CAP_REACHED",
                f"UTC daily entry cap reached ({entries_today}/{self.policy.max_entries_per_utc_day}).",
            )
        cd_rem = self.state_store.cooldown_remaining_seconds(now_dt, self.policy.post_stop_out_cooldown_seconds)
        if cd_rem > 0:
            return _reject(
                "NO_TRADE_POST_STOP_OUT_COOLDOWN",
                f"Post-stop-out cooldown active ({cd_rem:.0f}s remaining).",
            )
        open_positions = self.ownership.list_positions(only_open=True)
        if len(open_positions) >= self.policy.max_simultaneous_positions:
            return _reject("NO_TRADE_MAX_SIMULTANEOUS_POSITIONS", "Maximum simultaneous position cap reached.")

        # Gate 6: Deterministic risk evaluation (including strict lot flooring & unknown-cost check)
        risk_cfg = self.policy.to_demo_risk_config()
        risk_dec = evaluate_demo_entry_risk(
            account=account,
            spec=spec,
            config=risk_cfg,
            ledger=ledger,
            side=signal.side,
            bid=bid,
            ask=ask,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            clock_verified=clock_integrity_ok,
            now_utc=now_dt,
        )
        if not risk_dec.approved:
            return _reject(
                risk_dec.decision_code,
                risk_dec.reason,
                signal_id=signal.signal_id,
                risk_decision=risk_dec.model_dump(),
            )
        if risk_dec.approved_volume > self.policy.max_volume_lots + 1e-9:
            approved_vol = self.policy.max_volume_lots
        else:
            approved_vol = risk_dec.approved_volume
        if risk_dec.planned_cash_risk > self.policy.max_planned_risk_cash_usd + 1e-6:
            return _reject(
                "NO_TRADE_EXCEEDS_MAX_CASH_RISK_CAP",
                f"Planned cash risk ${risk_dec.planned_cash_risk:.2f} exceeds ${self.policy.max_planned_risk_cash_usd:.2f} cap.",
                signal_id=signal.signal_id,
            )

        # Gate 7: Shadow / Observation modes NEVER submit broker orders!
        if mode is OperatingMode.MT5_SHADOW:
            shadow_entry = self.journal.open_entry(
                session_id=session_id,
                intent_id=f"shadow-{uuid.uuid4().hex[:10]}",
                symbol=signal.symbol,
                record_class=ExecutionRecordClass.SHADOW_SIGNAL,
                before_entry=BeforeEntryRecord(
                    strategy_version=signal.strategy_version,
                    signal_id=signal.signal_id,
                    market_conditions={"mode": "MT5_SHADOW", "regime": signal.market_regime, "broker_order_submitted": False},
                    entry_rationale=signal.rationale,
                    indicator_values=signal.indicator_values,
                    intended_direction=signal.side,
                    planned_entry=ask if signal.side == "BUY" else bid,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit,
                    planned_risk_cash=risk_dec.planned_cash_risk,
                    intended_volume=approved_vol,
                    estimated_costs_cash=round(risk_dec.estimated_friction_per_lot * approved_vol, 2),
                    risk_decision=risk_dec.model_dump(),
                    recorded_at_utc=now_iso,
                ),
            )
            return _reject(
                "SHADOW_SIGNAL_RECORDED_NO_BROKER_ORDER",
                "Recorded hypothetical MT5_SHADOW decision only (zero broker orders submitted).",
                signal_id=signal.signal_id,
                journal_id=shadow_entry.journal_id,
                hypothetical_side=signal.side,
                hypothetical_volume=approved_vol,
                hypothetical_entry=ask if signal.side == "BUY" else bid,
            )

        if mode is not OperatingMode.MT5_DEMO:
            return _reject("NO_TRADE_NON_EXECUTING_MODE", f"Operating mode {mode.value} prohibits broker orders.")
        if not strategy_eligible_for_demo:
            return _reject("NO_VALIDATED_STRATEGY_AVAILABLE", "Strategy has not satisfied demo promotion gates.")
        if not grant_id:
            return _reject("NO_TRADE_MISSING_DEMO_GRANT", "Explicit active DemoSessionGrant is required.")

        # Gate 8: Submit authenticated command through isolated DemoExecutionGateway (zero retries!)
        idem_key = f"v195:{session_id}:{signal.signal_id}"
        ref_px = ask if signal.side == "BUY" else bid
        gw_res = self.gateway.submit_entry_intent(
            session_id=session_id,
            grant_id=grant_id,
            signal_id=signal.signal_id,
            idempotency_key=idem_key,
            symbol=signal.symbol,
            side=signal.side,
            strategy_version=signal.strategy_version,
            strategy_fingerprint=signal.strategy_fingerprint,
            risk_config=risk_cfg,
            risk_config_fingerprint=self.policy.risk_config_fingerprint(),
            spec=spec,
            ledger=ledger,
            bid=bid,
            ask=ask,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            clock_verified=clock_integrity_ok,
            max_deviation_points=20,
            signal_reference_price=ref_px,
            max_price_drift_price=5.0,
            quote_age_seconds=1.0,
            max_quote_age_seconds=10.0,
        )
        if not gw_res.get("ok"):
            return _reject(
                "NO_TRADE_GATEWAY_REJECTED",
                str(gw_res.get("error") or gw_res.get("status") or "gateway_rejected"),
                signal_id=signal.signal_id,
                gateway_result=gw_res,
            )

        entries_after = self.state_store.record_entry_dispatched(now_dt)
        self.ownership.consume_signal(signal.signal_id)
        jrn_entry = self.journal.open_entry(
            session_id=session_id,
            intent_id=str(gw_res.get("intent_id") or idem_key),
            symbol=signal.symbol,
            record_class=ExecutionRecordClass.NATIVE_DEMO_FILL,
            before_entry=BeforeEntryRecord(
                strategy_version=signal.strategy_version,
                signal_id=signal.signal_id,
                market_conditions={"mode": "MT5_DEMO", "regime": signal.market_regime, "policy_id": self.policy.policy_id},
                entry_rationale=signal.rationale,
                indicator_values=signal.indicator_values,
                intended_direction=signal.side,
                planned_entry=ask if signal.side == "BUY" else bid,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
                planned_risk_cash=risk_dec.planned_cash_risk,
                intended_volume=approved_vol,
                estimated_costs_cash=round(risk_dec.estimated_friction_per_lot * approved_vol, 2),
                risk_decision=risk_dec.model_dump(),
                recorded_at_utc=now_iso,
            ),
        )
        out = {
            "evaluated_at_utc": now_iso,
            "mode": mode.value,
            "session_id": session_id,
            "outcome": "DEMO_ENTRY_EXECUTED",
            "broker_order_submitted": True,
            "signal_id": signal.signal_id,
            "journal_id": jrn_entry.journal_id,
            "entries_today": entries_after,
            "gateway_result": gw_res,
        }
        self.state_store.append_decision(out)
        return out


def compare_shadow_vs_deterministic_replay(
    *,
    shadow_decisions: list[dict[str, Any]],
    replay_decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Experiment 3 audit comparing MT5_SHADOW hypothetical decisions against deterministic replay."""
    by_bar_shadow = {int(d["bar_ms"]): d for d in shadow_decisions if "bar_ms" in d}
    by_bar_replay = {int(d["bar_ms"]): d for d in replay_decisions if "bar_ms" in d}
    all_bars = sorted(set(by_bar_shadow) | set(by_bar_replay))

    exact_matches = 0
    direction_mismatches = 0
    shadow_only = 0
    replay_only = 0
    entry_price_deltas: list[float] = []
    discrepancies: list[dict[str, Any]] = []

    for ms in all_bars:
        s = by_bar_shadow.get(ms)
        r = by_bar_replay.get(ms)
        if s and not r:
            shadow_only += 1
            discrepancies.append({"bar_ms": ms, "type": "shadow_only", "shadow": s})
        elif r and not s:
            replay_only += 1
            discrepancies.append({"bar_ms": ms, "type": "replay_only", "replay": r})
        elif s and r:
            if s.get("side") == r.get("side"):
                exact_matches += 1
                if s.get("entry_price") is not None and r.get("entry_price") is not None:
                    entry_price_deltas.append(abs(float(s["entry_price"]) - float(r["entry_price"])))
            else:
                direction_mismatches += 1
                discrepancies.append({"bar_ms": ms, "type": "direction_mismatch", "shadow": s, "replay": r})

    total = len(all_bars)
    agreement_rate = round(exact_matches / total, 4) if total > 0 else 1.0
    return {
        "compared_bars": total,
        "exact_direction_matches": exact_matches,
        "direction_mismatches": direction_mismatches,
        "shadow_only_signals": shadow_only,
        "replay_only_signals": replay_only,
        "agreement_rate": agreement_rate,
        "mean_abs_entry_price_delta": round(sum(entry_price_deltas) / len(entry_price_deltas), 5) if entry_price_deltas else None,
        "discrepancies": discrepancies[:20],
        "shadow_fills_are_broker_confirmed": False,
        "note": "Shadow signals represent hypothetical non-executing decisions, never broker-confirmed fills.",
    }
