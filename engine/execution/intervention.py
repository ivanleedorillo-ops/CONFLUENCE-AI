"""Human Intervention Precedence, Trade Ownership & Broker Reconciliation (Phase 4).

NON-NEGOTIABLE RULES:
- Human MT5 intervention ALWAYS overrides AI strategy intentions.
- Never rely solely on magic numbers or broker comments: bind durable local ownership records
  carrying magic_number, strategy_version, position_ticket, order_ticket, deal_ticket,
  intent_id, session_id, and signal_id.
- Never interfere with unrelated manually created positions or unmanaged positions.
- In NETTING accounts, if manual exposure exists in the target symbol, block AI from merging
  into or modifying that exposure.
- After manual close/partial close/SL edit/TP edit/breakeven move/pending cancel:
  1) Record original AI intention + actual human action + resulting broker state.
  2) Suspend further AI management of that position unless explicitly reauthorized.
  3) Consume signal_id / apply deterministic lockout so a manually closed trade is NEVER
     immediately reopened while the original signal remains active.
  4) If the owner removes a protective stop (`sl == 0`) or increases exposure, emit an
     operator alert and suspend new AI entries without modifying the manually controlled position.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from math import isclose
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.account import AccountMarginMode
from engine.storage import ResearchStorage


class ExitOutcomeClass(str, Enum):
    """Exact Phase 4.4 manual & automated trade outcome taxonomy."""

    AI_STRATEGY_EXIT = "AI_STRATEGY_EXIT"
    STOP_LOSS_EXIT = "STOP_LOSS_EXIT"
    TAKE_PROFIT_EXIT = "TAKE_PROFIT_EXIT"
    MANUAL_CLOSE = "MANUAL_CLOSE"
    MANUAL_PARTIAL_CLOSE = "MANUAL_PARTIAL_CLOSE"
    MANUAL_STOP_MODIFICATION = "MANUAL_STOP_MODIFICATION"
    MANUAL_TARGET_MODIFICATION = "MANUAL_TARGET_MODIFICATION"
    BROKER_FORCED_EXIT = "BROKER_FORCED_EXIT"
    UNKNOWN_EXIT = "UNKNOWN_EXIT"


PositionOwnershipType = Literal["AI_OWNED", "MANUAL_UNMANAGED", "MANUAL_TAKEOVER"]
ManagementStatus = Literal["AI_MANAGED", "MANUAL_OVERRIDE_SUSPENDED", "CLOSED"]


class BrokerPositionState(BaseModel):
    """Authoritative live open position observed from MT5 terminal/bridge."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    position_ticket: int = Field(ge=1)
    symbol: str
    side: Literal["BUY", "SELL"]
    magic_number: int = 0
    volume: float = Field(gt=0.0)
    entry_price: float = Field(gt=0.0)
    current_price: float = Field(gt=0.0)
    stop_loss: float = Field(default=0.0, ge=0.0)
    take_profit: float = Field(default=0.0, ge=0.0)
    floating_pnl: float = 0.0
    swap: float = 0.0
    comment: str = ""


class OwnedPositionRecord(BaseModel):
    """Durable local ownership record binding AI intent to broker tickets."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    position_ticket: int = Field(ge=1)
    order_ticket: int | None = None
    deal_ticket: int | None = None
    intent_id: str
    session_id: str
    signal_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    magic_number: int
    strategy_version: str
    ownership: PositionOwnershipType = "AI_OWNED"
    management_status: ManagementStatus = "AI_MANAGED"
    # Original AI intent preserved immutably
    original_volume: float = Field(gt=0.0)
    original_entry_price: float = Field(gt=0.0)
    original_stop_loss: float = Field(gt=0.0)
    original_take_profit: float | None = None
    planned_cash_risk: float = Field(ge=0.0)
    # Current observed broker state
    current_volume: float = Field(ge=0.0)
    current_stop_loss: float = Field(default=0.0, ge=0.0)
    current_take_profit: float = Field(default=0.0, ge=0.0)
    current_price: float = Field(default=0.0, ge=0.0)
    floating_pnl: float = 0.0
    opened_at_utc: str
    closed_at_utc: str | None = None
    exit_outcome: ExitOutcomeClass | None = None
    manual_intervention_detected: bool = False
    manual_reauthorized_at_utc: str | None = None


class ManualInterventionEvent(BaseModel):
    """Immutable audit record capturing exact AI intent vs. human MT5 action."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    event_id: str
    occurred_at_utc: str
    session_id: str
    position_ticket: int
    symbol: str
    intervention_type: ExitOutcomeClass
    moved_to_breakeven: bool = False
    protective_stop_removed: bool = False
    exposure_increased: bool = False
    original_ai_intention: dict[str, Any]
    actual_human_action: dict[str, Any]
    resulting_broker_state: dict[str, Any]
    ai_management_suspended: bool = True
    new_entries_suspended: bool = False
    consumed_signal_id: str | None = None
    operator_alert: str = ""


class PositionOwnershipRegistry:
    """Durable local registry for trade ownership, signal lockouts, and manual interventions."""

    REGISTRY_REL_PATH = Path("trading_sessions/position_ownership_registry.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.path = self.storage.resolve_safe_path(self.REGISTRY_REL_PATH)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schema_version": 1,
                "positions": {},
                "consumed_signal_ids": [],
                "interventions": [],
                "new_entries_suspended_reason": None,
            }
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, Any]) -> None:
        self.storage.atomic_write_json(self.REGISTRY_REL_PATH, data, overwrite=True)

    def register_ai_position(self, record: OwnedPositionRecord) -> OwnedPositionRecord:
        data = self._load()
        data["positions"][str(record.position_ticket)] = record.model_dump()
        if record.signal_id and record.signal_id not in data["consumed_signal_ids"]:
            data["consumed_signal_ids"].append(record.signal_id)
        self._save(data)
        return record

    def get_position(self, position_ticket: int) -> OwnedPositionRecord | None:
        data = self._load()
        raw = data["positions"].get(str(position_ticket))
        return OwnedPositionRecord(**raw) if raw else None

    def list_positions(self, *, only_open: bool = False) -> list[OwnedPositionRecord]:
        data = self._load()
        rows = [OwnedPositionRecord(**raw) for raw in data["positions"].values()]
        if only_open:
            rows = [r for r in rows if r.management_status != "CLOSED"]
        return rows

    def list_interventions(self) -> list[ManualInterventionEvent]:
        data = self._load()
        return [ManualInterventionEvent(**ev) for ev in data["interventions"]]

    def is_signal_consumed(self, signal_id: str) -> bool:
        data = self._load()
        return signal_id in data.get("consumed_signal_ids", [])

    def consume_signal(self, signal_id: str) -> None:
        data = self._load()
        if signal_id not in data["consumed_signal_ids"]:
            data["consumed_signal_ids"].append(signal_id)
            self._save(data)

    def new_entries_suspension_reason(self) -> str | None:
        return self._load().get("new_entries_suspended_reason")

    def clear_new_entries_suspension(self) -> None:
        data = self._load()
        data["new_entries_suspended_reason"] = None
        self._save(data)

    def can_ai_modify_position(self, position_ticket: int, *, expected_magic: int) -> tuple[bool, str]:
        """Strictly verify ownership and non-takeover before allowing any AI modification."""
        rec = self.get_position(position_ticket)
        if rec is None:
            return False, f"Position {position_ticket} is unmanaged (not in durable AI ownership registry)."
        if rec.magic_number != expected_magic:
            return False, f"Position {position_ticket} magic number mismatch ({rec.magic_number} != {expected_magic})."
        if rec.ownership != "AI_OWNED":
            return False, f"Position {position_ticket} ownership is {rec.ownership}; human authority overrides AI."
        if rec.management_status != "AI_MANAGED":
            return False, f"Position {position_ticket} management status is {rec.management_status}."
        return True, "ok"

    def check_netting_collision(
        self,
        *,
        symbol: str,
        margin_mode: AccountMarginMode,
        broker_positions: list[BrokerPositionState],
        ai_magic_number: int,
    ) -> tuple[bool, str]:
        """Phase 4.3: In netting mode, prevent AI from merging into manual exposure in same symbol."""
        sym = symbol.upper().strip()
        if margin_mode is AccountMarginMode.RETAIL_NETTING:
            for bp in broker_positions:
                if bp.symbol.upper().strip() != sym:
                    continue
                rec = self.get_position(bp.position_ticket)
                is_manual_or_unmanaged = (
                    rec is None
                    or rec.ownership != "AI_OWNED"
                    or bp.magic_number != ai_magic_number
                )
                if is_manual_or_unmanaged:
                    return (
                        True,
                        f"NETTING COLLISION BLOCKED: Manual/unmanaged exposure exists on {sym} "
                        f"(ticket={bp.position_ticket}, vol={bp.volume}). AI cannot merge into or modify manual netting exposure.",
                    )
        return False, "ok"

    def record_authorized_ai_mutation(
        self,
        *,
        position_ticket: int,
        new_sl: float | None = None,
        new_tp: float | None = None,
        new_volume: float | None = None,
        closed: bool = False,
        exit_outcome: ExitOutcomeClass | None = None,
    ) -> None:
        """Update expected broker state after an authorized AI action so reconciliation won't misclassify it as manual."""
        data = self._load()
        raw = data["positions"].get(str(position_ticket))
        if not raw:
            return
        if new_sl is not None:
            raw["current_stop_loss"] = float(new_sl)
        if new_tp is not None:
            raw["current_take_profit"] = float(new_tp)
        if new_volume is not None:
            raw["current_volume"] = float(new_volume)
        if closed:
            raw["current_volume"] = 0.0
            raw["management_status"] = "CLOSED"
            raw["closed_at_utc"] = datetime.now(timezone.utc).isoformat()
            raw["exit_outcome"] = (exit_outcome or ExitOutcomeClass.AI_STRATEGY_EXIT).value
        self._save(data)

    def reconcile_broker_snapshot(
        self,
        *,
        broker_positions: list[BrokerPositionState],
        recent_closed_deals: list[dict[str, Any]] | None = None,
        price_tolerance: float = 1e-4,
    ) -> dict[str, Any]:
        """Reconcile durable AI registry against live MT5 positions & deals, detecting human overrides."""
        data = self._load()
        now_iso = datetime.now(timezone.utc).isoformat()
        live_by_ticket = {bp.position_ticket: bp for bp in broker_positions}
        deals_by_pos: dict[int, dict[str, Any]] = {}
        for d in recent_closed_deals or []:
            pt = int(d.get("position_ticket") or 0)
            if pt > 0:
                deals_by_pos[pt] = d

        detected_events: list[ManualInterventionEvent] = []
        unmanaged_positions: list[dict[str, Any]] = []

        # 1. Identify unmanaged / manually opened broker positions (never touch them)
        for bp in broker_positions:
            if str(bp.position_ticket) not in data["positions"]:
                unmanaged_positions.append(
                    {
                        "position_ticket": bp.position_ticket,
                        "symbol": bp.symbol,
                        "side": bp.side,
                        "volume": bp.volume,
                        "magic_number": bp.magic_number,
                        "ownership": "MANUAL_UNMANAGED",
                    }
                )

        # 2. Reconcile every tracked non-closed AI position
        for ticket_str, raw in list(data["positions"].items()):
            rec = OwnedPositionRecord(**raw)
            if rec.management_status == "CLOSED":
                continue

            bp = live_by_ticket.get(rec.position_ticket)
            if bp is None:
                # Position disappeared from open broker positions -> closed!
                deal = deals_by_pos.get(rec.position_ticket, {})
                deal_reason = str(deal.get("deal_reason", "")).upper()
                if deal_reason in ("SL", "DEAL_REASON_SL", "STOP_LOSS"):
                    outcome = ExitOutcomeClass.STOP_LOSS_EXIT
                elif deal_reason in ("TP", "DEAL_REASON_TP", "TAKE_PROFIT"):
                    outcome = ExitOutcomeClass.TAKE_PROFIT_EXIT
                elif deal_reason in ("SO", "DEAL_REASON_SO", "STOP_OUT", "BROKER_FORCED"):
                    outcome = ExitOutcomeClass.BROKER_FORCED_EXIT
                elif deal_reason in ("CLIENT", "MOBILE", "WEB", "MANUAL", "DEAL_REASON_CLIENT"):
                    outcome = ExitOutcomeClass.MANUAL_CLOSE
                elif deal_reason in ("EXPERT", "AI"):
                    outcome = ExitOutcomeClass.AI_STRATEGY_EXIT
                else:
                    # Unknown closure without an authorized AI close record -> treat conservatively
                    outcome = ExitOutcomeClass.MANUAL_CLOSE if deal else ExitOutcomeClass.UNKNOWN_EXIT

                raw["current_volume"] = 0.0
                raw["management_status"] = "CLOSED"
                raw["closed_at_utc"] = now_iso
                raw["exit_outcome"] = outcome.value

                if outcome is ExitOutcomeClass.MANUAL_CLOSE:
                    raw["ownership"] = "MANUAL_TAKEOVER"
                    raw["manual_intervention_detected"] = True
                    if rec.signal_id and rec.signal_id not in data["consumed_signal_ids"]:
                        data["consumed_signal_ids"].append(rec.signal_id)
                    ev = ManualInterventionEvent(
                        event_id=f"mint-{uuid.uuid4().hex[:12]}",
                        occurred_at_utc=now_iso,
                        session_id=rec.session_id,
                        position_ticket=rec.position_ticket,
                        symbol=rec.symbol,
                        intervention_type=ExitOutcomeClass.MANUAL_CLOSE,
                        original_ai_intention={
                            "volume": rec.original_volume,
                            "stop_loss": rec.original_stop_loss,
                            "take_profit": rec.original_take_profit,
                            "signal_id": rec.signal_id,
                        },
                        actual_human_action={
                            "action": "manual_close",
                            "close_price": deal.get("price"),
                            "realized_pnl": deal.get("profit"),
                        },
                        resulting_broker_state={"open": False, "volume": 0.0},
                        ai_management_suspended=True,
                        new_entries_suspended=False,
                        consumed_signal_id=rec.signal_id,
                        operator_alert=(
                            f"Manual close detected on position {rec.position_ticket} ({rec.symbol}). "
                            f"Signal [{rec.signal_id}] locked so AI will not reopen."
                        ),
                    )
                    data["interventions"].append(ev.model_dump())
                    detected_events.append(ev)
                continue

            # Position is still open — inspect volume, SL, TP changes vs last AI-expected state
            raw["current_price"] = bp.current_price
            raw["floating_pnl"] = bp.floating_pnl

            # Check manual partial close or unexpected volume increase
            if not isclose(bp.volume, rec.current_volume, abs_tol=1e-6):
                increased = bp.volume > rec.current_volume
                alert = (
                    f"CRITICAL: Manual exposure increase detected on {rec.symbol} ticket {rec.position_ticket} "
                    f"({rec.current_volume} -> {bp.volume}). New AI entries suspended; AI will not touch position."
                    if increased
                    else f"Manual partial close detected on {rec.symbol} ticket {rec.position_ticket} "
                    f"({rec.current_volume} -> {bp.volume}). AI management suspended for this position."
                )
                ev = ManualInterventionEvent(
                    event_id=f"mint-{uuid.uuid4().hex[:12]}",
                    occurred_at_utc=now_iso,
                    session_id=rec.session_id,
                    position_ticket=rec.position_ticket,
                    symbol=rec.symbol,
                    intervention_type=ExitOutcomeClass.MANUAL_PARTIAL_CLOSE,
                    exposure_increased=increased,
                    original_ai_intention={"volume": rec.current_volume, "stop_loss": rec.current_stop_loss},
                    actual_human_action={"new_volume": bp.volume, "delta_volume": round(bp.volume - rec.current_volume, 6)},
                    resulting_broker_state=bp.model_dump(),
                    ai_management_suspended=True,
                    new_entries_suspended=increased,
                    consumed_signal_id=rec.signal_id,
                    operator_alert=alert,
                )
                raw["current_volume"] = bp.volume
                raw["ownership"] = "MANUAL_TAKEOVER"
                raw["management_status"] = "MANUAL_OVERRIDE_SUSPENDED"
                raw["manual_intervention_detected"] = True
                if increased:
                    data["new_entries_suspended_reason"] = alert
                data["interventions"].append(ev.model_dump())
                detected_events.append(ev)

            # Check manual SL modification (including breakeven move or protective stop removal!)
            if not isclose(bp.stop_loss, rec.current_stop_loss, abs_tol=price_tolerance):
                stop_removed = bp.stop_loss <= 0.0
                moved_be = (not stop_removed) and isclose(bp.stop_loss, bp.entry_price, abs_tol=max(price_tolerance * 10, 0.25))
                if stop_removed:
                    alert = (
                        f"CRITICAL: Protective stop-loss REMOVED manually on {rec.symbol} ticket {rec.position_ticket}! "
                        "New AI entries SUSPENDED. AI will NOT silently modify this manually controlled position."
                    )
                    data["new_entries_suspended_reason"] = alert
                elif moved_be:
                    alert = (
                        f"Manual breakeven stop move detected on {rec.symbol} ticket {rec.position_ticket} "
                        f"(SL -> {bp.stop_loss}). AI management suspended; human authority honored."
                    )
                else:
                    alert = (
                        f"Manual stop-loss modification detected on {rec.symbol} ticket {rec.position_ticket} "
                        f"({rec.current_stop_loss} -> {bp.stop_loss}). AI management suspended."
                    )
                ev = ManualInterventionEvent(
                    event_id=f"mint-{uuid.uuid4().hex[:12]}",
                    occurred_at_utc=now_iso,
                    session_id=rec.session_id,
                    position_ticket=rec.position_ticket,
                    symbol=rec.symbol,
                    intervention_type=ExitOutcomeClass.MANUAL_STOP_MODIFICATION,
                    moved_to_breakeven=moved_be,
                    protective_stop_removed=stop_removed,
                    original_ai_intention={"stop_loss": rec.current_stop_loss},
                    actual_human_action={"new_stop_loss": bp.stop_loss, "removed": stop_removed, "breakeven": moved_be},
                    resulting_broker_state=bp.model_dump(),
                    ai_management_suspended=True,
                    new_entries_suspended=stop_removed,
                    consumed_signal_id=rec.signal_id,
                    operator_alert=alert,
                )
                raw["current_stop_loss"] = bp.stop_loss
                raw["ownership"] = "MANUAL_TAKEOVER"
                raw["management_status"] = "MANUAL_OVERRIDE_SUSPENDED"
                raw["manual_intervention_detected"] = True
                data["interventions"].append(ev.model_dump())
                detected_events.append(ev)

            # Check manual TP modification
            if not isclose(bp.take_profit, rec.current_take_profit, abs_tol=price_tolerance):
                alert = (
                    f"Manual take-profit modification detected on {rec.symbol} ticket {rec.position_ticket} "
                    f"({rec.current_take_profit} -> {bp.take_profit}). AI management suspended."
                )
                ev = ManualInterventionEvent(
                    event_id=f"mint-{uuid.uuid4().hex[:12]}",
                    occurred_at_utc=now_iso,
                    session_id=rec.session_id,
                    position_ticket=rec.position_ticket,
                    symbol=rec.symbol,
                    intervention_type=ExitOutcomeClass.MANUAL_TARGET_MODIFICATION,
                    original_ai_intention={"take_profit": rec.current_take_profit},
                    actual_human_action={"new_take_profit": bp.take_profit},
                    resulting_broker_state=bp.model_dump(),
                    ai_management_suspended=True,
                    new_entries_suspended=False,
                    consumed_signal_id=rec.signal_id,
                    operator_alert=alert,
                )
                raw["current_take_profit"] = bp.take_profit
                raw["ownership"] = "MANUAL_TAKEOVER"
                raw["management_status"] = "MANUAL_OVERRIDE_SUSPENDED"
                raw["manual_intervention_detected"] = True
                data["interventions"].append(ev.model_dump())
                detected_events.append(ev)

        self._save(data)
        return {
            "reconciled_at_utc": now_iso,
            "detected_interventions": [ev.model_dump() for ev in detected_events],
            "unmanaged_positions": unmanaged_positions,
            "new_entries_suspended_reason": data.get("new_entries_suspended_reason"),
            "open_tracked_positions": len([p for p in data["positions"].values() if p.get("management_status") != "CLOSED"]),
        }
