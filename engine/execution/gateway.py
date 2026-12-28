"""Isolated Demo-Only MT5 Execution Gateway (Phases 2, 3, 4, 5, 13).

NON-NEGOTIABLE SAFETY INVARIANTS:
- Completely isolated from `MT5ReadOnlyAdapter` (which remains strictly read-only).
- Never exposed to LLM agents directly.
- Rejects EVERY broker mutation on REAL, CONTEST, or UNKNOWN accounts.
- Requires active, matching, unexpired `DemoSessionGrant` + `OperatingMode.MT5_DEMO` +
  verified clock/feed integrity + deterministic `RiskGate` approval + live account re-check.
- Enforces durable idempotency, duplicate signal protection, single-writer execution locking,
  command expiration, preflight-vs-fill separation, and unknown-outcome quarantine (NEVER
  blindly retries after a timeout!).
- Distinguishes stopping new entries (emergency_stop) from explicit scoped AI-position closure.
"""

from __future__ import annotations

import json
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from agents.process_lock import WorkerLockManager
from engine.execution.account import (
    AccountIdentityMonitor,
    AccountTradeMode,
    MT5AccountSnapshot,
)
from engine.execution.bridge_protocol import (
    BridgeAck,
    BridgeCommandEnvelope,
    LocalBridgeFilesystem,
    build_signed_command,
    generate_bridge_secret,
)
from engine.execution.grants import (
    SUPPORTED_DEMO_ACTIONS,
    DemoGrantError,
    DemoSessionGrantStore,
)
from engine.execution.intervention import (
    BrokerPositionState,
    ExitOutcomeClass,
    OwnedPositionRecord,
    PositionOwnershipRegistry,
)
from engine.execution.modes import ExecutionRecordClass, OperatingMode, OperatingModeMachine
from engine.execution.risk_gate import (
    BrokerSymbolSpec,
    DemoRiskConfig,
    RiskDecision,
    SessionRiskLedger,
    evaluate_demo_entry_risk,
)
from engine.storage import ResearchStorage


class GatewayExecutionLock(WorkerLockManager):
    LOCK_REL_PATH = Path("checkpoints/demo_gateway.lock")


class BridgeTransport(ABC):
    """Abstract transport separating gateway logic from MQL5 file IPC and offline mocks."""

    @abstractmethod
    def preflight_check(self, env: BridgeCommandEnvelope) -> dict[str, Any]:
        """Broker-side preflight check (NEVER treated as proof of fill!)."""

    @abstractmethod
    def dispatch_and_wait(self, env: BridgeCommandEnvelope, *, timeout_seconds: float = 10.0) -> BridgeAck | None:
        """Send signed command and await broker ACK; return None on timeout (uncertain outcome)."""

    @abstractmethod
    def send_emergency_stop(self, *, reason: str) -> None:
        """Signal emergency stop to the bridge/EA."""

    @abstractmethod
    def current_account_snapshot(self) -> MT5AccountSnapshot | None:
        """Retrieve latest authoritative account snapshot from terminal/bridge."""

    @abstractmethod
    def current_broker_positions(self) -> list[BrokerPositionState]:
        """Retrieve authoritative live open positions from terminal/bridge."""


class LocalFileBridgeTransport(BridgeTransport):
    """Production local-only file IPC transport talking to `ConfluenceAI_ExecutionBridge.mq5`."""

    def __init__(self, bridge_root: str | Path, *, poll_interval: float = 0.25) -> None:
        self.fs = LocalBridgeFilesystem(bridge_root)
        self.poll_interval = max(0.05, poll_interval)

    def preflight_check(self, env: BridgeCommandEnvelope) -> dict[str, Any]:
        hb = self.fs.read_heartbeat()
        if hb is None or not hb.terminal_connected:
            return {"ok": False, "preflight_only": True, "reason": "EA heartbeat missing or terminal disconnected"}
        if hb.account_trade_mode != "DEMO":
            return {"ok": False, "preflight_only": True, "reason": f"EA reports non-DEMO mode: {hb.account_trade_mode}"}
        if hb.emergency_stop_active:
            return {"ok": False, "preflight_only": True, "reason": "EA emergency stop is active"}
        return {"ok": True, "preflight_only": True, "reason": "EA heartbeat & DEMO preflight passed (not a fill)"}

    def dispatch_and_wait(self, env: BridgeCommandEnvelope, *, timeout_seconds: float = 10.0) -> BridgeAck | None:
        self.fs.write_command(env)
        deadline = time.monotonic() + max(1.0, timeout_seconds)
        while time.monotonic() < deadline:
            ack = self.fs.read_ack(env.command_id)
            if ack is not None:
                return ack
            time.sleep(self.poll_interval)
        return None  # Timeout -> unknown outcome quarantine!

    def send_emergency_stop(self, *, reason: str) -> None:
        self.fs.write_emergency_stop_flag(active=True, reason=reason)

    def current_account_snapshot(self) -> MT5AccountSnapshot | None:
        hb = self.fs.read_heartbeat()
        if hb is None:
            return None
        from engine.execution.account import AccountMarginMode

        return MT5AccountSnapshot(
            masked_login=hb.masked_login,
            account_fingerprint=hb.account_fingerprint or ("0" * 64),
            server=hb.broker_server or "unknown",
            terminal_identity=hb.terminal_identity or "unknown",
            trade_mode=AccountTradeMode(hb.account_trade_mode) if hb.account_trade_mode in AccountTradeMode._value2member_map_ else AccountTradeMode.UNKNOWN,
            margin_mode=AccountMarginMode(hb.account_margin_mode) if hb.account_margin_mode in AccountMarginMode._value2member_map_ else AccountMarginMode.UNKNOWN,
            currency=hb.currency if len(hb.currency) == 3 else "USD",
            balance=hb.balance,
            equity=hb.equity,
            floating_pnl=hb.floating_pnl,
            credit=hb.credit,
            margin_used=hb.margin_used,
            free_margin=hb.free_margin,
            margin_level=hb.margin_level,
            leverage=max(1, hb.leverage),
            trade_allowed=hb.trade_allowed,
            trade_expert_allowed=hb.expert_trade_allowed,
            connected=hb.terminal_connected,
            snapshot_utc=hb.heartbeat_utc,
            monotonic_ns=time.monotonic_ns(),
            source="mt5_ea_heartbeat",
        )

    def current_broker_positions(self) -> list[BrokerPositionState]:
        hb = self.fs.read_heartbeat()
        if hb is None:
            return []
        return [BrokerPositionState(**p) for p in hb.open_positions]


class MockBrokerTransport(BridgeTransport):
    """Deterministic in-memory mock broker for offline/integration testing (Phase 17)."""

    def __init__(
        self,
        *,
        account: MT5AccountSnapshot,
        secret: str,
        bid: float = 2650.00,
        ask: float = 2650.25,
    ) -> None:
        self.account = account
        self.secret = secret
        self.bid = bid
        self.ask = ask
        self.positions: dict[int, BrokerPositionState] = {}
        self.closed_deals: list[dict[str, Any]] = []
        self.dispatched_commands: list[BridgeCommandEnvelope] = []
        self.seen_command_ids: set[str] = set()
        self.emergency_stopped: bool = False
        self._next_ticket: int = 900001
        # Injectable failure modes for comprehensive Phase 17 tests
        self.next_outcome_override: Literal["normal", "partial_fill", "rejected", "timeout", "disconnect", "switch_to_real_mid_flight"] = "normal"
        self.partial_fill_ratio: float = 0.5
        self.simulated_slippage_price: float = 0.0

    def preflight_check(self, env: BridgeCommandEnvelope) -> dict[str, Any]:
        if not self.account.connected:
            return {"ok": False, "preflight_only": True, "reason": "Mock terminal disconnected"}
        if self.account.trade_mode is not AccountTradeMode.DEMO:
            return {"ok": False, "preflight_only": True, "reason": f"Mock account is {self.account.trade_mode.value}"}
        return {"ok": True, "preflight_only": True, "reason": "Mock preflight OK (not a fill)"}

    def dispatch_and_wait(self, env: BridgeCommandEnvelope, *, timeout_seconds: float = 10.0) -> BridgeAck | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        if env.command_id in self.seen_command_ids:
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="duplicate_rejected",
                broker_retcode=-1,
                broker_message="Duplicate command_id rejected by mock bridge",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )
        self.seen_command_ids.add(env.command_id)

        if not env.verify_hmac(self.secret):
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="auth_rejected",
                broker_retcode=-2,
                broker_message="Invalid HMAC signature",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        if env.is_expired():
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="expired_rejected",
                broker_retcode=-14,
                broker_message="Command expired",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        mode = self.next_outcome_override
        self.next_outcome_override = "normal"

        if mode == "switch_to_real_mid_flight":
            # Simulate account-switch race where EA catches REAL account immediately before OrderSend!
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="account_mode_rejected",
                broker_retcode=-3,
                broker_message="EA caught REAL account immediately before OrderSend",
                account_trade_mode="REAL",
                account_fingerprint="r" * 64,
                received_at_utc=now_iso,
            )

        if mode == "disconnect":
            self.account = self.account.model_copy(update={"connected": False})
            return None

        if mode == "timeout":
            return None

        if self.account.trade_mode is not AccountTradeMode.DEMO or env.expected_account_fingerprint != self.account.account_fingerprint:
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="account_mode_rejected",
                broker_retcode=-3,
                broker_message="Non-demo or mismatched account rejected by EA",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        if mode == "rejected":
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="rejected",
                broker_retcode=10018,
                broker_message="TRADE_RETCODE_MARKET_CLOSED (simulated)",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        self.dispatched_commands.append(env)

        if env.action in ("market_buy", "market_sell"):
            ticket = self._next_ticket
            self._next_ticket += 1
            side: Literal["BUY", "SELL"] = "BUY" if env.action == "market_buy" else "SELL"
            base_price = self.ask if side == "BUY" else self.bid
            fill_price = round(base_price + (self.simulated_slippage_price if side == "BUY" else -self.simulated_slippage_price), 2)
            filled_vol = round(env.volume * self.partial_fill_ratio, 4) if mode == "partial_fill" else env.volume
            status = "partial_fill" if mode == "partial_fill" else "filled"
            self.positions[ticket] = BrokerPositionState(
                position_ticket=ticket,
                symbol=env.symbol,
                side=side,
                magic_number=env.magic_number,
                volume=filled_vol,
                entry_price=fill_price,
                current_price=self.bid if side == "BUY" else self.ask,
                stop_loss=env.stop_loss,
                take_profit=env.take_profit,
                floating_pnl=0.0,
                comment=env.comment,
            )
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status=status,
                broker_retcode=10010 if status == "partial_fill" else 10009,
                broker_message="TRADE_RETCODE_DONE_PARTIAL" if status == "partial_fill" else "TRADE_RETCODE_DONE",
                order_ticket=ticket,
                deal_ticket=ticket + 100000,
                position_ticket=ticket,
                executed_price=fill_price,
                executed_volume=filled_vol,
                requested_volume=env.volume,
                stop_loss=env.stop_loss,
                take_profit=env.take_profit,
                commission=round(-7.0 * filled_vol, 2),
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        if env.action in ("modify_sl", "modify_tp"):
            bp = self.positions.get(env.position_ticket)
            if bp is None:
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="rejected",
                    broker_retcode=10036,
                    broker_message="Position not found",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            updated = bp.model_copy(
                update={
                    "stop_loss": env.stop_loss if env.action == "modify_sl" else bp.stop_loss,
                    "take_profit": env.take_profit if env.action == "modify_tp" else bp.take_profit,
                }
            )
            self.positions[env.position_ticket] = updated
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="modified",
                broker_retcode=10009,
                broker_message="Position modified",
                position_ticket=env.position_ticket,
                stop_loss=updated.stop_loss,
                take_profit=updated.take_profit,
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        if env.action in ("close_position", "partial_close"):
            bp = self.positions.get(env.position_ticket)
            if bp is None:
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="rejected",
                    broker_retcode=10036,
                    broker_message="Position not found",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            close_price = self.bid if bp.side == "BUY" else self.ask
            if env.action == "partial_close" and env.volume < bp.volume:
                rem = round(bp.volume - env.volume, 6)
                self.positions[env.position_ticket] = bp.model_copy(update={"volume": rem})
                closed_vol = env.volume
            else:
                del self.positions[env.position_ticket]
                closed_vol = bp.volume
                self.closed_deals.append(
                    {
                        "position_ticket": env.position_ticket,
                        "deal_reason": "EXPERT",
                        "price": close_price,
                        "volume": closed_vol,
                    }
                )
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="closed",
                broker_retcode=10009,
                broker_message="Position closed",
                position_ticket=env.position_ticket,
                deal_ticket=env.position_ticket + 200000,
                executed_price=close_price,
                executed_volume=closed_vol,
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        return BridgeAck(
            command_id=env.command_id,
            intent_id=env.intent_id,
            status="rejected",
            broker_retcode=-13,
            broker_message=f"Unsupported action: {env.action}",
            account_trade_mode=self.account.trade_mode.value,
            account_fingerprint=self.account.account_fingerprint,
            received_at_utc=now_iso,
        )

    def send_emergency_stop(self, *, reason: str) -> None:
        self.emergency_stopped = True

    def current_account_snapshot(self) -> MT5AccountSnapshot | None:
        return self.account

    def current_broker_positions(self) -> list[BrokerPositionState]:
        return list(self.positions.values())

    # Helpers for simulating human manual MT5 interventions in integration tests
    def simulate_human_manual_close(self, ticket: int, *, close_price: float | None = None, profit: float = 15.0) -> None:
        bp = self.positions.pop(ticket)
        self.closed_deals.append(
            {
                "position_ticket": ticket,
                "deal_reason": "CLIENT",
                "price": close_price or (self.bid if bp.side == "BUY" else self.ask),
                "profit": profit,
                "volume": bp.volume,
            }
        )

    def simulate_human_modify_sl(self, ticket: int, new_sl: float) -> None:
        bp = self.positions[ticket]
        self.positions[ticket] = bp.model_copy(update={"stop_loss": new_sl})

    def simulate_human_modify_tp(self, ticket: int, new_tp: float) -> None:
        bp = self.positions[ticket]
        self.positions[ticket] = bp.model_copy(update={"take_profit": new_tp})

    def simulate_human_partial_close(self, ticket: int, remaining_volume: float) -> None:
        bp = self.positions[ticket]
        self.positions[ticket] = bp.model_copy(update={"volume": remaining_volume})


class DemoExecutionGateway:
    """Single isolated authority for authorized MT5 demo broker mutations.

    LLM agents NEVER receive a reference to this class.
    """

    INTENTS_REL_PATH = Path("execution_events/execution_intents.json")
    EVENTS_REL_PATH = Path("execution_events/gateway_events.jsonl")

    def __init__(
        self,
        *,
        storage: ResearchStorage,
        transport: BridgeTransport,
        grant_store: DemoSessionGrantStore,
        ownership_registry: PositionOwnershipRegistry,
        mode_machine: OperatingModeMachine,
        account_monitor: AccountIdentityMonitor,
        bridge_secret: str | None = None,
        magic_number: int = 180001,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.transport = transport
        self.grant_store = grant_store
        self.ownership_registry = ownership_registry
        self.mode_machine = mode_machine
        self.account_monitor = account_monitor
        self.bridge_secret = bridge_secret or generate_bridge_secret()
        self.magic_number = int(magic_number)
        self.emergency_stop_active: bool = False
        self.emergency_stop_reason: str | None = None
        self.entries_paused: bool = False
        self.unknown_outcome_quarantined: bool = False
        self.unknown_outcome_intent_id: str | None = None
        self._intents_path = self.storage.resolve_safe_path(self.INTENTS_REL_PATH)
        self._events_path = self.storage.resolve_safe_path(self.EVENTS_REL_PATH)

    def _load_intents(self) -> dict[str, Any]:
        if not self._intents_path.exists():
            return {"schema_version": 1, "intents": {}, "idempotency_keys": {}}
        return json.loads(self._intents_path.read_text(encoding="utf-8"))

    def _save_intents(self, data: dict[str, Any]) -> None:
        self.storage.atomic_write_json(self.INTENTS_REL_PATH, data, overwrite=True)

    def _append_event(self, event_type: str, payload: dict[str, Any]) -> None:
        self._events_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "event_id": f"gev-{uuid.uuid4().hex[:12]}",
            "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "record_class": ExecutionRecordClass.NATIVE_DEMO_FILL.value,
            **payload,
        }
        with self._events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True, default=str) + "\n")

    def _cancel_queued_undispatched_intents(self, reason: str) -> int:
        data = self._load_intents()
        cancelled = 0
        now_iso = datetime.now(timezone.utc).isoformat()
        for intent in data["intents"].values():
            if intent.get("status") == "queued":
                intent["status"] = "cancelled"
                intent["cancelled_at_utc"] = now_iso
                intent["cancel_reason"] = reason
                cancelled += 1
        if cancelled:
            self._save_intents(data)
        return cancelled

    def emergency_stop(self, *, reason: str, actor: str = "operator") -> dict[str, Any]:
        """Immediately halt new entries, revoke active demo grants, cancel queued intents.

        IMPORTANT (Phase 13.2): Stopping new entries NEVER automatically liquidates existing
        positions or touches manually controlled positions.
        """
        self.emergency_stop_active = True
        self.emergency_stop_reason = reason
        self.entries_paused = True
        revoked = self.grant_store.revoke_all_active(f"emergency_stop:{reason}")
        cancelled = self._cancel_queued_undispatched_intents(f"emergency_stop:{reason}")
        self.mode_machine.fail_closed(reason=f"emergency_stop:{reason}", actor=actor)
        self.transport.send_emergency_stop(reason=reason)
        result = {
            "emergency_stop_active": True,
            "reason": reason,
            "grants_revoked": revoked,
            "queued_intents_cancelled": cancelled,
            "positions_auto_liquidated": 0,
            "note": "New entries halted and demo grants revoked. Existing open positions were NOT automatically liquidated.",
        }
        self._append_event("gateway.emergency_stop", result)
        return result

    def check_account_and_reconcile(self) -> dict[str, Any]:
        """Refresh authoritative account snapshot & positions, enforcing switch/manual precedence."""
        snap = self.transport.current_account_snapshot()
        account_check: dict[str, Any] = {"connected": False}
        if snap is not None:
            account_check = self.account_monitor.observe(
                snap,
                on_revoke_grants=lambda r: self.grant_store.revoke_all_active(r),
                on_cancel_queued_intents=lambda r: self._cancel_queued_undispatched_intents(r),
                on_force_read_only=lambda r, is_real: self.mode_machine.fail_closed(
                    reason=r, real_account_detected=is_real
                ),
            )
        positions = self.transport.current_broker_positions()
        deals = getattr(self.transport, "closed_deals", [])
        reconcile = self.ownership_registry.reconcile_broker_snapshot(
            broker_positions=positions,
            recent_closed_deals=deals,
        )
        return {"account_check": account_check, "reconciliation": reconcile}

    def resolve_unknown_outcome_quarantine(
        self,
        *,
        intent_id: str,
        broker_confirmed_filled: bool,
        position_ticket: int | None = None,
        operator_note: str,
    ) -> dict[str, Any]:
        """Reconcile a previously timed-out intent using authoritative broker evidence."""
        data = self._load_intents()
        intent = data["intents"].get(intent_id)
        if not intent:
            raise ValueError(f"Unknown intent_id [{intent_id}].")
        intent["status"] = "reconciled_filled" if broker_confirmed_filled else "reconciled_not_filled"
        intent["reconciliation_note"] = operator_note
        intent["reconciled_position_ticket"] = position_ticket
        intent["reconciled_at_utc"] = datetime.now(timezone.utc).isoformat()
        self._save_intents(data)
        if self.unknown_outcome_intent_id == intent_id:
            self.unknown_outcome_quarantined = False
            self.unknown_outcome_intent_id = None
        self._append_event("gateway.unknown_outcome_reconciled", {"intent_id": intent_id, "filled": broker_confirmed_filled})
        return intent

    def submit_entry_intent(
        self,
        *,
        session_id: str,
        grant_id: str,
        signal_id: str,
        idempotency_key: str,
        symbol: str,
        side: Literal["BUY", "SELL"],
        strategy_version: str,
        strategy_fingerprint: str,
        risk_config: DemoRiskConfig,
        risk_config_fingerprint: str,
        spec: BrokerSymbolSpec,
        ledger: SessionRiskLedger,
        bid: float,
        ask: float,
        stop_loss: float,
        take_profit: float | None = None,
        clock_verified: bool = False,
        timeout_seconds: float = 10.0,
    ) -> dict[str, Any]:
        """Submit ONE narrowly scoped market buy/sell demo intent through every safety gate."""
        lock = GatewayExecutionLock(self.storage)
        lock.try_reclaim_dead_lock()
        token = lock.acquire(worker_id="demo_gateway")
        try:
            # 1. Fail closed on emergency stop, pause, or unknown-outcome quarantine
            if self.emergency_stop_active:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_EMERGENCY_STOP", "Emergency stop active.")
            if self.entries_paused:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_ENTRIES_PAUSED", "New entries are paused by operator.")
            if self.unknown_outcome_quarantined:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_UNKNOWN_OUTCOME_QUARANTINE",
                    f"Prior intent [{self.unknown_outcome_intent_id}] timed out with uncertain broker outcome; reconcile first. Never blind retry.",
                )

            # 2. Check manual intervention entry suspension
            susp = self.ownership_registry.new_entries_suspension_reason()
            if susp:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_MANUAL_INTERVENTION_SUSPENSION", susp)

            # 3. Operating mode check
            if self.mode_machine.current_mode is not OperatingMode.MT5_DEMO:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_NON_EXECUTING_MODE",
                    f"Operating mode is {self.mode_machine.current_mode.value}; MT5_DEMO required.",
                )

            # 4. Clock & feed integrity gate
            if not clock_verified:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_CLOCK_QUARANTINED",
                    "Clock/market-data integrity is unverified or quarantined.",
                )

            # 5. Live account snapshot + continuous switch detection + manual reconciliation
            self.check_account_and_reconcile()
            account = self.transport.current_account_snapshot()
            if account is None:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_DISCONNECTED", "No live MT5 account snapshot.")

            # 6. Validate account-bound, strategy-bound, risk-bound DemoSessionGrant
            action = "market_buy" if side == "BUY" else "market_sell"
            try:
                grant = self.grant_store.validate_for_mutation(
                    grant_id=grant_id,
                    session_id=session_id,
                    account=account,
                    symbol=symbol,
                    action=action,
                    strategy_fingerprint=strategy_fingerprint,
                    risk_config_fingerprint=risk_config_fingerprint,
                    emergency_stopped=self.emergency_stop_active,
                    is_new_entry=True,
                )
            except DemoGrantError as exc:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_GRANT_VALIDATION", str(exc))

            # 7. Duplicate signal & idempotency guard
            if self.ownership_registry.is_signal_consumed(signal_id):
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_DUPLICATE_OR_CONSUMED_SIGNAL",
                    f"Signal [{signal_id}] was already consumed or manually closed; refusing to reopen.",
                )
            intents_data = self._load_intents()
            if idempotency_key in intents_data["idempotency_keys"]:
                existing_id = intents_data["idempotency_keys"][idempotency_key]
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_DUPLICATE_IDEMPOTENCY_KEY",
                    f"Duplicate idempotency_key [{idempotency_key}] already mapped to intent [{existing_id}].",
                )

            # 8. Netting account manual-exposure collision check
            broker_positions = self.transport.current_broker_positions()
            netting_blocked, netting_msg = self.ownership_registry.check_netting_collision(
                symbol=symbol,
                margin_mode=account.margin_mode,
                broker_positions=broker_positions,
                ai_magic_number=self.magic_number,
            )
            if netting_blocked:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_NETTING_MANUAL_EXPOSURE", netting_msg)

            # 9. Deterministic Risk Gate sizing & protective-stop check
            risk_decision: RiskDecision = evaluate_demo_entry_risk(
                config=risk_config,
                spec=spec,
                account=account,
                ledger=ledger,
                side=side,
                bid=bid,
                ask=ask,
                stop_loss=stop_loss,
                take_profit=take_profit,
                clock_verified=clock_verified,
            )
            if not risk_decision.approved:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    risk_decision.decision_code,
                    risk_decision.reason,
                    risk_decision=risk_decision.model_dump(),
                )

            # 10. Revalidate live account identity immediately before signing/dispatching
            try:
                self.account_monitor.assert_matches_authorized_demo(
                    current_snapshot=self.transport.current_account_snapshot(),
                    expected_account_fingerprint=grant.account_fingerprint,
                    expected_terminal_identity=grant.terminal_identity,
                    max_snapshot_age_seconds=risk_config.max_equity_snapshot_age_seconds,
                )
            except PermissionError as exc:
                self.grant_store.revoke(grant_id, f"pre_dispatch_account_check_failed:{exc}")
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_PRE_DISPATCH_IDENTITY", str(exc))

            # 11. Build HMAC-signed command envelope & persist queued intent
            intent_id = f"int-{uuid.uuid4().hex[:12]}"
            command_id = f"cmd-{uuid.uuid4().hex[:12]}"
            env = build_signed_command(
                command_id=command_id,
                intent_id=intent_id,
                session_id=session_id,
                grant_id=grant_id,
                action=action,
                symbol=symbol,
                expected_account_fingerprint=grant.account_fingerprint,
                magic_number=self.magic_number,
                strategy_version=strategy_version,
                secret=self.bridge_secret,
                signal_id=signal_id,
                volume=risk_decision.approved_volume,
                stop_loss=risk_decision.stop_loss,
                take_profit=risk_decision.take_profit or 0.0,
            )

            intents_data["idempotency_keys"][idempotency_key] = intent_id
            intents_data["intents"][intent_id] = {
                "intent_id": intent_id,
                "command_id": command_id,
                "idempotency_key": idempotency_key,
                "session_id": session_id,
                "grant_id": grant_id,
                "signal_id": signal_id,
                "action": action,
                "symbol": symbol,
                "requested_volume": risk_decision.approved_volume,
                "stop_loss": risk_decision.stop_loss,
                "take_profit": risk_decision.take_profit,
                "planned_cash_risk": risk_decision.planned_cash_risk,
                "status": "queued",
                "record_class": ExecutionRecordClass.NATIVE_DEMO_FILL.value,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            self._save_intents(intents_data)

            # 12. Preflight check (NEVER treated as fill!)
            preflight = self.transport.preflight_check(env)
            if not preflight.get("ok"):
                intents_data["intents"][intent_id]["status"] = "preflight_rejected"
                intents_data["intents"][intent_id]["preflight"] = preflight
                self._save_intents(intents_data)
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "PREFLIGHT_REJECTED",
                    str(preflight.get("reason", "Broker preflight failed")),
                    intent_id=intent_id,
                    risk_decision=risk_decision.model_dump(),
                )

            # 13. Dispatch signed command & wait for authoritative broker ACK
            intents_data["intents"][intent_id]["status"] = "dispatched"
            intents_data["intents"][intent_id]["dispatched_at_utc"] = datetime.now(timezone.utc).isoformat()
            self._save_intents(intents_data)

            ack = self.transport.dispatch_and_wait(env, timeout_seconds=timeout_seconds)

            if ack is None:
                # CRITICAL (Phase 13.3): Timeout -> uncertain outcome! Quarantine & block new entries!
                self.unknown_outcome_quarantined = True
                self.unknown_outcome_intent_id = intent_id
                intents_data["intents"][intent_id]["status"] = "unknown_outcome_quarantined"
                intents_data["intents"][intent_id]["quarantined_at_utc"] = datetime.now(timezone.utc).isoformat()
                self._save_intents(intents_data)
                self._append_event(
                    "gateway.intent_timeout_quarantined",
                    {"intent_id": intent_id, "command_id": command_id, "signal_id": signal_id},
                )
                return {
                    "ok": False,
                    "status": "unknown_outcome_quarantined",
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "reason": "Broker ACK timed out; outcome uncertain. Further entries suspended until reconciled. Never blind retry.",
                    "risk_decision": risk_decision.model_dump(),
                }

            if ack.preflight_only:
                intents_data["intents"][intent_id]["status"] = "rejected_preflight_not_fill"
                self._save_intents(intents_data)
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "PREFLIGHT_NOT_FILL",
                    "Bridge returned preflight_only=True; never treated as proof of fill.",
                    intent_id=intent_id,
                )

            if ack.status == "account_mode_rejected":
                # Account switch race caught inside EA! Immediately revoke grants & force read-only!
                self.grant_store.revoke_all_active("ea_caught_non_demo_account")
                self.mode_machine.fail_closed(
                    reason="ea_caught_non_demo_account",
                    real_account_detected=(ack.account_trade_mode == "REAL"),
                )
                intents_data["intents"][intent_id]["status"] = "account_mode_rejected"
                intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                self._save_intents(intents_data)
                self._append_event("gateway.account_mode_rejected_by_ea", {"intent_id": intent_id, "ack": ack.model_dump()})
                return {
                    "ok": False,
                    "status": "account_mode_rejected",
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "ack": ack.model_dump(),
                    "reason": ack.broker_message,
                }

            if ack.status in ("filled", "partial_fill") and ack.position_ticket:
                self.grant_store.record_entry_used(grant_id)
                self.ownership_registry.register_ai_position(
                    OwnedPositionRecord(
                        position_ticket=ack.position_ticket,
                        order_ticket=ack.order_ticket,
                        deal_ticket=ack.deal_ticket,
                        intent_id=intent_id,
                        session_id=session_id,
                        signal_id=signal_id,
                        symbol=symbol.upper().strip(),
                        side=side,
                        magic_number=self.magic_number,
                        strategy_version=strategy_version,
                        ownership="AI_OWNED",
                        management_status="AI_MANAGED",
                        original_volume=ack.executed_volume or risk_decision.approved_volume,
                        original_entry_price=ack.executed_price or risk_decision.planned_entry_price,
                        original_stop_loss=ack.stop_loss or risk_decision.stop_loss,
                        original_take_profit=ack.take_profit or risk_decision.take_profit,
                        planned_cash_risk=risk_decision.planned_cash_risk,
                        current_volume=ack.executed_volume or risk_decision.approved_volume,
                        current_stop_loss=ack.stop_loss or risk_decision.stop_loss,
                        current_take_profit=ack.take_profit or (risk_decision.take_profit or 0.0),
                        current_price=ack.executed_price or risk_decision.planned_entry_price,
                        opened_at_utc=ack.received_at_utc,
                    )
                )
                intents_data["intents"][intent_id]["status"] = ack.status
                intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                self._save_intents(intents_data)
                self._append_event(
                    "gateway.demo_position_opened",
                    {
                        "intent_id": intent_id,
                        "position_ticket": ack.position_ticket,
                        "status": ack.status,
                        "executed_volume": ack.executed_volume,
                        "executed_price": ack.executed_price,
                    },
                )
                return {
                    "ok": True,
                    "status": ack.status,
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "position_ticket": ack.position_ticket,
                    "ack": ack.model_dump(),
                    "risk_decision": risk_decision.model_dump(),
                    "record_class": ExecutionRecordClass.NATIVE_DEMO_FILL.value,
                }

            # Rejected / expired / auth_rejected / duplicate_rejected
            intents_data["intents"][intent_id]["status"] = ack.status
            intents_data["intents"][intent_id]["ack"] = ack.model_dump()
            self._save_intents(intents_data)
            self._append_event("gateway.intent_rejected", {"intent_id": intent_id, "ack": ack.model_dump()})
            return {
                "ok": False,
                "status": ack.status,
                "intent_id": intent_id,
                "command_id": command_id,
                "ack": ack.model_dump(),
                "reason": ack.broker_message,
                "risk_decision": risk_decision.model_dump(),
            }
        finally:
            lock.release(token.owner_id)

    def submit_position_mutation(
        self,
        *,
        session_id: str,
        grant_id: str,
        position_ticket: int,
        action: Literal["modify_sl", "modify_tp", "close_position", "partial_close"],
        symbol: str,
        strategy_version: str,
        strategy_fingerprint: str,
        risk_config_fingerprint: str,
        new_stop_loss: float = 0.0,
        new_take_profit: float = 0.0,
        close_volume: float = 0.0,
        explicit_flatten_confirmation: str | None = None,
    ) -> dict[str, Any]:
        """Execute a narrowly scoped mutation on an AI-owned, non-takeover demo position only."""
        if action not in SUPPORTED_DEMO_ACTIONS:
            return {"ok": False, "status": "unsupported_action", "reason": f"Unsupported action [{action}]."}
        if action == "modify_sl" and new_stop_loss <= 0:
            return {"ok": False, "status": "prohibited_stop_removal", "reason": "Removing protective stop-loss is prohibited."}

        # Enforce ownership & manual intervention precedence BEFORE contacting broker!
        allowed, own_msg = self.ownership_registry.can_ai_modify_position(
            position_ticket, expected_magic=self.magic_number
        )
        if not allowed:
            return {"ok": False, "status": "blocked_human_takeover_or_unmanaged", "reason": own_msg}

        account = self.transport.current_account_snapshot()
        if account is None:
            return {"ok": False, "status": "disconnected", "reason": "No live account snapshot."}

        # Allow explicit confirmed close of an AI-owned position even after emergency_stop if confirmation matches
        allow_during_estop = (
            action == "close_position"
            and explicit_flatten_confirmation == f"CONFIRM-CLOSE-AI-POSITION-{position_ticket}"
        )
        try:
            grant = self.grant_store.validate_for_mutation(
                grant_id=grant_id,
                session_id=session_id,
                account=account,
                symbol=symbol,
                action=action,
                strategy_fingerprint=strategy_fingerprint,
                risk_config_fingerprint=risk_config_fingerprint,
                emergency_stopped=(False if allow_during_estop else self.emergency_stop_active),
                is_new_entry=False,
            )
        except DemoGrantError as exc:
            return {"ok": False, "status": "blocked_grant_validation", "reason": str(exc)}

        command_id = f"cmd-{uuid.uuid4().hex[:12]}"
        intent_id = f"mut-{uuid.uuid4().hex[:12]}"
        env = build_signed_command(
            command_id=command_id,
            intent_id=intent_id,
            session_id=session_id,
            grant_id=grant_id,
            action=action,
            symbol=symbol,
            expected_account_fingerprint=grant.account_fingerprint,
            magic_number=self.magic_number,
            strategy_version=strategy_version,
            secret=self.bridge_secret,
            volume=close_volume,
            stop_loss=new_stop_loss,
            take_profit=new_take_profit,
            position_ticket=position_ticket,
        )
        ack = self.transport.dispatch_and_wait(env)
        if ack is None:
            self.unknown_outcome_quarantined = True
            self.unknown_outcome_intent_id = intent_id
            return {"ok": False, "status": "unknown_outcome_quarantined", "intent_id": intent_id}

        if ack.status in ("modified", "closed"):
            rec = self.ownership_registry.get_position(position_ticket)
            rem_vol = None
            if action == "partial_close" and rec is not None:
                rem_vol = max(0.0, round(rec.current_volume - (ack.executed_volume or close_volume), 6))
            self.ownership_registry.record_authorized_ai_mutation(
                position_ticket=position_ticket,
                new_sl=new_stop_loss if action == "modify_sl" else None,
                new_tp=new_take_profit if action == "modify_tp" else None,
                new_volume=rem_vol,
                closed=(action == "close_position"),
                exit_outcome=ExitOutcomeClass.AI_STRATEGY_EXIT if action == "close_position" else None,
            )
            return {"ok": True, "status": ack.status, "ack": ack.model_dump()}

        return {"ok": False, "status": ack.status, "ack": ack.model_dump(), "reason": ack.broker_message}

    def _reject_intent(
        self,
        signal_id: str,
        idempotency_key: str,
        code: str,
        reason: str,
        *,
        intent_id: str | None = None,
        risk_decision: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "status": "rejected",
            "decision_code": code,
            "reason": reason,
            "signal_id": signal_id,
            "idempotency_key": idempotency_key,
            "intent_id": intent_id,
            "risk_decision": risk_decision,
        }
        self._append_event("gateway.intent_blocked", payload)
        return payload
