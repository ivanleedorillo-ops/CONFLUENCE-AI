"""Isolated Demo-Only MT5 Execution Gateway (V1.8.1 Hardened).

V1.8.1 HARDENING IMPROVEMENTS:
- Restart-safe fail-closed durable emergency-stop persistence (`checkpoints/gateway_emergency_stop.json`
  plus mandatory propagation to bridge `state/emergency_stop.json`).
- Syncs HMAC-SHA256 signed `state/active_grant.txt` directly to the MQL5 bridge on issue/revocation so
  the EA independently enforces active account-bound grants, session identity, expiration, entry caps,
  and permitted actions at the final execution boundary.
- Authenticates ALL 20 execution-relevant command fields including `max_deviation_points` and `comment`.
- Distinguishes `submitted`, `accepted`, `partial_fill`, `filled`, `rejected`, and `uncertain_outcome`
  broker outcomes explicitly.
- Reconciles `order_ticket`, `deal_ticket`, and `position_ticket` independently — NEVER assumes
  `order_ticket == position_ticket`. Missing `position_ticket` on a fill triggers fail-closed quarantine.
- Preserves unknown `commission` / `swap` / `fee` strictly as `None` (never fabricated `0.0`).
- Verifies heartbeat sequence monotonicity, freshness, and raw broker quote timestamps.
- Strictly isolated from `MT5ReadOnlyAdapter` and completely inaccessible to LLM agents.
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
    AccountMarginMode,
    AccountTradeMode,
    MT5AccountSnapshot,
)
from engine.execution.bridge_protocol import (
    BRIDGE_PROTOCOL_VERSION,
    BridgeAck,
    BridgeCommandEnvelope,
    BridgeHeartbeat,
    LocalBridgeFilesystem,
    SignedGrantEnvelope,
    build_signed_command,
    build_signed_grant_envelope,
    generate_bridge_secret,
)
from engine.execution.grants import (
    SUPPORTED_DEMO_ACTIONS,
    DemoGrantError,
    DemoSessionGrant,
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
        """Mandatory fail-closed emergency stop propagation to the bridge/EA."""

    @abstractmethod
    def sync_signed_grant(self, grant_env: SignedGrantEnvelope) -> None:
        """Propagate HMAC-signed active/revoked grant state to the final EA execution boundary."""

    @abstractmethod
    def current_account_snapshot(self) -> MT5AccountSnapshot | None:
        """Retrieve latest authoritative account snapshot from terminal/bridge."""

    @abstractmethod
    def current_broker_positions(self) -> list[BrokerPositionState]:
        """Retrieve authoritative live open positions from terminal/bridge."""

    def current_pending_orders(self) -> list[dict[str, Any]]:
        return []

    def current_recent_deals(self) -> list[dict[str, Any]]:
        return []

    def current_heartbeat(self) -> BridgeHeartbeat | None:
        return None


class LocalFileBridgeTransport(BridgeTransport):
    """Production local-only file IPC transport talking to `ConfluenceAI_ExecutionBridge.mq5`."""

    def __init__(
        self,
        bridge_root: str | Path,
        *,
        poll_interval: float = 0.25,
        max_heartbeat_age_seconds: float = 15.0,
    ) -> None:
        self.fs = LocalBridgeFilesystem(bridge_root)
        self.poll_interval = max(0.05, poll_interval)
        self.max_heartbeat_age_seconds = max(2.0, float(max_heartbeat_age_seconds))

    def current_heartbeat(self) -> BridgeHeartbeat | None:
        return self.fs.read_heartbeat(max_age_seconds=self.max_heartbeat_age_seconds)

    def preflight_check(self, env: BridgeCommandEnvelope) -> dict[str, Any]:
        try:
            hb = self.fs.read_heartbeat(max_age_seconds=self.max_heartbeat_age_seconds)
        except ValueError as exc:
            return {"ok": False, "preflight_only": True, "reason": f"Heartbeat check failed: {exc}"}
        if hb is None or not hb.terminal_connected:
            return {"ok": False, "preflight_only": True, "reason": "EA heartbeat missing or terminal disconnected"}
        if hb.account_trade_mode != "DEMO":
            return {"ok": False, "preflight_only": True, "reason": f"EA reports non-DEMO mode: {hb.account_trade_mode}"}
        if hb.emergency_stop_active:
            return {"ok": False, "preflight_only": True, "reason": "EA emergency stop is active"}
        if hb.uncertain_quarantine_active:
            return {"ok": False, "preflight_only": True, "reason": "EA uncertain-outcome quarantine is active"}
        if hb.storage_fail_closed:
            return {"ok": False, "preflight_only": True, "reason": "EA storage fail-closed state is active"}
        if hb.session_id and hb.session_id != env.session_id:
            return {"ok": False, "preflight_only": True, "reason": "EA session_id mismatch"}
        return {"ok": True, "preflight_only": True, "reason": "EA heartbeat & DEMO preflight passed (not a fill)"}

    def dispatch_and_wait(self, env: BridgeCommandEnvelope, *, timeout_seconds: float = 10.0) -> BridgeAck | None:
        self.fs.write_command(env)
        deadline = time.monotonic() + max(1.0, timeout_seconds)
        while time.monotonic() < deadline:
            ack = self.fs.read_ack(env.command_id)
            if ack is not None:
                return ack
            time.sleep(self.poll_interval)
        return None  # Timeout -> uncertain outcome quarantine!

    def send_emergency_stop(self, *, reason: str) -> None:
        self.fs.write_emergency_stop_flag(active=True, reason=reason)

    def sync_signed_grant(self, grant_env: SignedGrantEnvelope) -> None:
        self.fs.write_signed_grant(grant_env)

    def current_account_snapshot(self) -> MT5AccountSnapshot | None:
        try:
            hb = self.fs.read_heartbeat(max_age_seconds=self.max_heartbeat_age_seconds)
        except ValueError:
            return None
        if hb is None:
            return None
        return MT5AccountSnapshot(
            masked_login=hb.masked_login,
            account_fingerprint=hb.account_fingerprint or ("0" * 64),
            server=hb.broker_server or "unknown",
            terminal_identity=hb.terminal_identity or "unknown",
            trade_mode=AccountTradeMode(hb.account_trade_mode)
            if hb.account_trade_mode in AccountTradeMode._value2member_map_
            else AccountTradeMode.UNKNOWN,
            margin_mode=AccountMarginMode(hb.account_margin_mode)
            if hb.account_margin_mode in AccountMarginMode._value2member_map_
            else AccountMarginMode.UNKNOWN,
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
        try:
            hb = self.fs.read_heartbeat(max_age_seconds=self.max_heartbeat_age_seconds)
        except ValueError:
            return []
        if hb is None:
            return []
        return [BrokerPositionState(**p) for p in hb.open_positions]

    def current_pending_orders(self) -> list[dict[str, Any]]:
        try:
            hb = self.fs.read_heartbeat(max_age_seconds=self.max_heartbeat_age_seconds)
        except ValueError:
            return []
        return list(hb.pending_orders) if hb else []

    def current_recent_deals(self) -> list[dict[str, Any]]:
        try:
            hb = self.fs.read_heartbeat(max_age_seconds=self.max_heartbeat_age_seconds)
        except ValueError:
            return []
        return list(hb.recent_deals) if hb else []


class MockBrokerTransport(BridgeTransport):
    """Deterministic in-memory mock broker mirroring V1.8.2 EA verification rules.

    Generates DISTINCT broker identifiers across all 5 MT5 spaces:
    - order_ticket (800001+)
    - deal_ticket (700001+)
    - position_ticket (900001+)
    - position_identifier (600001+)
    - deal_position_id (matches position_identifier, distinct from order_ticket & position_ticket!)
    """

    def __init__(
        self,
        *,
        account: MT5AccountSnapshot,
        secret: str,
        bid: float = 2650.00,
        ask: float = 2650.25,
        ea_boot_id: str = "eaboot-mock-001",
    ) -> None:
        self.account = account
        self.secret = secret
        self.bid = bid
        self.ask = ask
        self.ea_boot_id = ea_boot_id
        self.ea_chart_id: int = 10001
        self.single_instance_locked: bool = True
        self.storage_fail_closed: bool = False
        self.trade_exemode: str = "MARKET"
        self.quote_age_seconds: float = 0.5
        self.cash_per_price_unit_per_lot: float = 100.0
        self.margin_rate_per_lot: float | None = None
        self.positions: dict[int, BrokerPositionState] = {}
        self.pending_orders: list[dict[str, Any]] = []
        self.closed_deals: list[dict[str, Any]] = []
        self.dispatched_commands: list[BridgeCommandEnvelope] = []
        self.seen_command_ids: set[str] = set()
        self.seen_intent_ids: set[str] = set()
        self.synced_grant: SignedGrantEnvelope | None = None
        self.ea_grant_entries_used: dict[str, int] = {}
        self.ea_grant_reserved_intents: dict[str, set[str]] = {}
        self.emergency_stopped: bool = False
        self._next_order_ticket: int = 800001
        self._next_deal_ticket: int = 700001
        self._next_position_ticket: int = 900001
        self._next_position_identifier: int = 600001
        self._hb_seq: int = 0
        self.next_outcome_override: Literal[
            "normal",
            "submitted",
            "accepted",
            "partial_fill",
            "rejected",
            "timeout",
            "disconnect",
            "switch_to_real_mid_flight",
            "missing_position_ticket",
            "unknown_commission_swap",
        ] = "normal"
        self.partial_fill_ratio: float = 0.5
        self.simulated_slippage_price: float = 0.0

    def simulate_ea_restart(self, *, new_boot_id: str | None = None) -> str:
        """Simulate EA or terminal restart: mints fresh ea_boot_id and invalidates prior active grant."""
        self.ea_boot_id = new_boot_id or f"eaboot-mock-restarted-{uuid.uuid4().hex[:8]}"
        self.synced_grant = None
        return self.ea_boot_id

    def sync_signed_grant(self, grant_env: SignedGrantEnvelope) -> None:
        if not grant_env.verify_hmac(self.secret):
            raise ValueError("Invalid grant HMAC rejected by mock EA.")
        self.synced_grant = grant_env

    def current_heartbeat(self) -> BridgeHeartbeat:
        self._hb_seq += 1
        now = datetime.now(timezone.utc)
        return BridgeHeartbeat(
            protocol_version=BRIDGE_PROTOCOL_VERSION,
            ea_version="1.9.2b",
            ea_boot_id=self.ea_boot_id,
            ea_chart_id=self.ea_chart_id,
            single_instance_locked=self.single_instance_locked,
            storage_fail_closed=self.storage_fail_closed,
            trade_exemode=self.trade_exemode,
            heartbeat_seq=self._hb_seq,
            session_id=self.synced_grant.session_id if self.synced_grant else "",
            active_grant_id=self.synced_grant.grant_id if self.synced_grant else "",
            heartbeat_utc=now.isoformat(),
            terminal_connected=self.account.connected,
            trade_allowed=self.account.trade_allowed,
            expert_trade_allowed=self.account.trade_expert_allowed,
            account_trade_mode=self.account.trade_mode.value,
            account_margin_mode=self.account.margin_mode.value,
            masked_login=self.account.masked_login,
            account_fingerprint=self.account.account_fingerprint,
            broker_server=self.account.server,
            terminal_identity=self.account.terminal_identity,
            currency=self.account.currency,
            balance=self.account.balance,
            equity=self.account.equity,
            floating_pnl=self.account.floating_pnl,
            margin_used=self.account.margin_used,
            free_margin=self.account.free_margin,
            margin_level=self.account.margin_level,
            leverage=self.account.leverage,
            symbol="XAUUSD",
            bid=self.bid,
            ask=self.ask,
            spread_points=round((self.ask - self.bid) * 100.0, 2),
            quote_time_msc=int(now.timestamp() * 1000),
            quote_time_utc=now.isoformat(),
            open_positions=[p.model_dump() for p in self.positions.values()],
            pending_orders=list(self.pending_orders),
            recent_deals=list(self.closed_deals[-20:]),
            emergency_stop_active=self.emergency_stopped,
            bridge_secret_loaded=bool(self.secret),
            ipc_handshake_verified=bool(self.secret),
            ipc_last_error_code=0,
        )

    def preflight_check(self, env: BridgeCommandEnvelope) -> dict[str, Any]:
        if not self.account.connected:
            return {"ok": False, "preflight_only": True, "reason": "Mock terminal disconnected"}
        if self.account.trade_mode is not AccountTradeMode.DEMO:
            return {"ok": False, "preflight_only": True, "reason": f"Mock account is {self.account.trade_mode.value}"}
        if self.emergency_stopped:
            return {"ok": False, "preflight_only": True, "reason": "Mock EA emergency stop active"}
        return {"ok": True, "preflight_only": True, "reason": "Mock preflight OK (not a fill)"}

    def dispatch_and_wait(self, env: BridgeCommandEnvelope, *, timeout_seconds: float = 10.0) -> BridgeAck | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        if env.protocol_version != BRIDGE_PROTOCOL_VERSION:
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="protocol_rejected",
                broker_retcode=-103,
                broker_message="Protocol version mismatch",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        if env.command_id in self.seen_command_ids or env.intent_id in self.seen_intent_ids:
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="duplicate_rejected",
                broker_retcode=-1,
                broker_message="Duplicate command_id or intent_id rejected by mock bridge",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )
        self.seen_command_ids.add(env.command_id)
        self.seen_intent_ids.add(env.intent_id)

        if not env.verify_hmac(self.secret):
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="auth_rejected",
                broker_retcode=-2,
                broker_message="Full-field HMAC-SHA256 verification failed",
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

        if self.storage_fail_closed:
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status="storage_fail_closed_rejected",
                broker_retcode=-21,
                broker_message="Mock EA storage fail-closed active",
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        # EA-side signed grant validation including ea_boot_id & pre-dispatch reservation cap
        if self.synced_grant is not None:
            g = self.synced_grant
            if g.ea_boot_id != self.ea_boot_id:
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="stale_boot_grant_rejected",
                    broker_retcode=-20,
                    broker_message="Stale grant from prior EA boot rejected",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            if (
                g.status != "active"
                or g.grant_id != env.grant_id
                or g.session_id != env.session_id
                or g.account_fingerprint != self.account.account_fingerprint
                or env.action not in g.permitted_actions_csv.split(",")
            ):
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="grant_rejected",
                    broker_retcode=-15,
                    broker_message="EA signed grant mismatch or revoked",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            if env.action in ("market_buy", "market_sell"):
                if env.volume > g.max_volume_lots + 1e-9:
                    return BridgeAck(
                        command_id=env.command_id,
                        intent_id=env.intent_id,
                        status="grant_rejected",
                        broker_retcode=-15,
                        broker_message=f"Submitted volume ({env.volume:.4f}) exceeds signed grant max_volume_lots ({g.max_volume_lots:.4f})",
                        account_trade_mode=self.account.trade_mode.value,
                        account_fingerprint=self.account.account_fingerprint,
                        received_at_utc=now_iso,
                    )
                used = self.ea_grant_entries_used.get(g.grant_id, 0)
                reserved = self.ea_grant_reserved_intents.setdefault(g.grant_id, set())
                if (used + len(reserved)) >= g.max_entries:
                    return BridgeAck(
                        command_id=env.command_id,
                        intent_id=env.intent_id,
                        status="grant_rejected",
                        broker_retcode=-15,
                        broker_message="EA grant max_entries (used + reserved) reached",
                        account_trade_mode=self.account.trade_mode.value,
                        account_fingerprint=self.account.account_fingerprint,
                        received_at_utc=now_iso,
                    )
                reserved.add(env.intent_id)

        mode = self.next_outcome_override
        self.next_outcome_override = "normal"

        if mode == "switch_to_real_mid_flight":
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
            if self.synced_grant is not None:
                self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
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

        if mode in ("submitted", "accepted"):
            ord_t = self._next_order_ticket
            self._next_order_ticket += 1
            # NOTE: pre-dispatch slot STAYS RESERVED for accepted/submitted orders!
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status=mode,
                broker_retcode=10008,
                broker_message=f"Order {mode} pending broker fill confirmation",
                order_ticket=ord_t,
                deal_ticket=None,
                position_ticket=None,
                position_identifier=None,
                deal_position_id=None,
                requested_volume=env.volume,
                stop_loss=env.stop_loss,
                take_profit=env.take_profit,
                commission=None,
                swap=None,
                account_trade_mode=self.account.trade_mode.value,
                account_fingerprint=self.account.account_fingerprint,
                received_at_utc=now_iso,
            )

        self.dispatched_commands.append(env)

        if env.action in ("market_buy", "market_sell"):
            # Mirror MQL5 EA Gate 6B final execution-boundary checks immediately before broker fill!
            if self.bid <= 0.0 or self.ask <= 0.0 or self.ask < self.bid or self.quote_age_seconds > 10.0 or self.quote_age_seconds < -2.0:
                if self.synced_grant is not None:
                    self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="stale_quote_rejected",
                    broker_retcode=-23,
                    broker_message=f"EA final-boundary stale quote rejected ({self.quote_age_seconds:.2f}s)",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            side: Literal["BUY", "SELL"] = "BUY" if env.action == "market_buy" else "SELL"
            live_exec_price = self.ask if side == "BUY" else self.bid
            live_spread = round(self.ask - self.bid, 6)
            if env.max_price_drift_price > 0.0:
                if env.signal_reference_price <= 0.0 or abs(live_exec_price - env.signal_reference_price) > env.max_price_drift_price + 1e-9:
                    if self.synced_grant is not None:
                        self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
                    return BridgeAck(
                        command_id=env.command_id,
                        intent_id=env.intent_id,
                        status="drift_rejected",
                        broker_retcode=-24,
                        broker_message=f"EA final-boundary drift rejected: live={live_exec_price:.2f} vs ref={env.signal_reference_price:.2f} > max={env.max_price_drift_price:.2f}",
                        account_trade_mode=self.account.trade_mode.value,
                        account_fingerprint=self.account.account_fingerprint,
                        received_at_utc=now_iso,
                    )
            if env.max_spread_price > 0.0 and live_spread > env.max_spread_price + 1e-9:
                if self.synced_grant is not None:
                    self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="spread_rejected",
                    broker_retcode=-25,
                    broker_message=f"EA final-boundary spread rejected: liveSpread={live_spread:.2f} > max={env.max_spread_price:.2f}",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            stop_dist = (live_exec_price - env.stop_loss) if side == "BUY" else (env.stop_loss - live_exec_price)
            tp_invalid = env.take_profit > 0.0 and (
                (side == "BUY" and env.take_profit <= live_exec_price)
                or (side == "SELL" and env.take_profit >= live_exec_price)
            )
            live_planned_risk = ((stop_dist * self.cash_per_price_unit_per_lot) + env.cost_buffer_per_lot_usd) * env.volume
            if stop_dist <= 0.0 or stop_dist + 1e-9 < live_spread or tp_invalid or (env.max_planned_risk_usd > 0.0 and live_planned_risk > env.max_planned_risk_usd + 1e-6):
                if self.synced_grant is not None:
                    self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="risk_rejected",
                    broker_retcode=-26,
                    broker_message=f"EA final-boundary planned risk/SL rejected: livePlannedRisk=${live_planned_risk:.2f} > max=${env.max_planned_risk_usd:.2f}",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )
            req_margin = (
                self.margin_rate_per_lot * env.volume
                if self.margin_rate_per_lot is not None
                else (live_exec_price * self.cash_per_price_unit_per_lot * env.volume) / max(1, self.account.leverage)
            )
            if self.account.free_margin < req_margin * 1.20:
                if self.synced_grant is not None:
                    self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="margin_rejected",
                    broker_retcode=-27,
                    broker_message=f"EA final-boundary insufficient free margin: free=${self.account.free_margin:.2f} < 1.2x reqMargin=${req_margin * 1.20:.2f}",
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )

            ord_t = self._next_order_ticket
            self._next_order_ticket += 1
            deal_t = self._next_deal_ticket
            self._next_deal_ticket += 1
            pos_t = self._next_position_ticket
            self._next_position_ticket += 1
            pos_id = self._next_position_identifier
            self._next_position_identifier += 1

            if mode == "missing_position_ticket":
                # Simulate EA unable to resolve DEAL_POSITION_ID -> MUST NOT substitute ord_t! Slot stays reserved!
                return BridgeAck(
                    command_id=env.command_id,
                    intent_id=env.intent_id,
                    status="uncertain_outcome",
                    broker_retcode=10009,
                    broker_message="DEAL_POSITION_ID unresolved; refusing to equate order_ticket with position_ticket",
                    order_ticket=ord_t,
                    deal_ticket=deal_t,
                    position_ticket=None,
                    position_identifier=None,
                    deal_position_id=None,
                    requested_volume=env.volume,
                    commission=None,
                    swap=None,
                    account_trade_mode=self.account.trade_mode.value,
                    account_fingerprint=self.account.account_fingerprint,
                    received_at_utc=now_iso,
                )

            base_price = live_exec_price
            fill_price = round(base_price + (self.simulated_slippage_price if side == "BUY" else -self.simulated_slippage_price), 2)
            filled_vol = round(env.volume * self.partial_fill_ratio, 4) if mode == "partial_fill" else env.volume
            status = "partial_fill" if mode == "partial_fill" else "filled"
            if self.synced_grant is not None:
                self.ea_grant_reserved_intents.get(self.synced_grant.grant_id, set()).discard(env.intent_id)
                self.ea_grant_entries_used[self.synced_grant.grant_id] = self.ea_grant_entries_used.get(self.synced_grant.grant_id, 0) + 1
            self.positions[pos_t] = BrokerPositionState(
                position_ticket=pos_t,
                position_identifier=pos_id,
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
            comm = None if mode == "unknown_commission_swap" else round(-7.0 * filled_vol, 2)
            swp = None if mode == "unknown_commission_swap" else 0.0
            return BridgeAck(
                command_id=env.command_id,
                intent_id=env.intent_id,
                status=status,
                broker_retcode=10010 if status == "partial_fill" else 10009,
                broker_message="TRADE_RETCODE_DONE_PARTIAL" if status == "partial_fill" else "TRADE_RETCODE_DONE",
                order_ticket=ord_t,
                deal_ticket=deal_t,
                position_ticket=pos_t,
                position_identifier=pos_id,
                deal_position_id=pos_id,
                executed_price=fill_price,
                executed_volume=filled_vol,
                requested_volume=env.volume,
                stop_loss=env.stop_loss,
                take_profit=env.take_profit,
                commission=comm,
                swap=swp,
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
            deal_t = self._next_deal_ticket
            self._next_deal_ticket += 1
            if env.action == "partial_close" and env.volume < bp.volume:
                rem = round(bp.volume - env.volume, 6)
                self.positions[env.position_ticket] = bp.model_copy(update={"volume": rem})
                closed_vol = env.volume
            else:
                del self.positions[env.position_ticket]
                closed_vol = bp.volume
                self.closed_deals.append(
                    {
                        "deal_ticket": deal_t,
                        "position_ticket": env.position_ticket,
                        "position_identifier": bp.position_identifier,
                        "deal_position_id": bp.position_identifier,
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
                position_identifier=bp.position_identifier,
                deal_position_id=bp.position_identifier,
                deal_ticket=deal_t,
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

    def current_pending_orders(self) -> list[dict[str, Any]]:
        return list(self.pending_orders)

    def current_recent_deals(self) -> list[dict[str, Any]]:
        return list(self.closed_deals)

    def simulate_human_manual_close(self, ticket: int, *, close_price: float | None = None, profit: float = 15.0) -> None:
        bp = self.positions.pop(ticket)
        self.closed_deals.append(
            {
                "deal_ticket": self._next_deal_ticket,
                "position_ticket": ticket,
                "position_identifier": bp.position_identifier,
                "deal_position_id": bp.position_identifier,
                "deal_reason": "CLIENT",
                "price": close_price or (self.bid if bp.side == "BUY" else self.ask),
                "profit": profit,
                "volume": bp.volume,
            }
        )
        self._next_deal_ticket += 1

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
    """Single isolated authority for authorized MT5 demo broker mutations (V1.8.2 Final Demo Readiness).

    LLM agents NEVER receive a reference to this class.
    """

    INTENTS_REL_PATH = Path("execution_events/execution_intents.json")
    EVENTS_REL_PATH = Path("execution_events/gateway_events.jsonl")
    ESTOP_REL_PATH = Path("checkpoints/gateway_emergency_stop.json")
    QUARANTINE_REL_PATH = Path("checkpoints/gateway_uncertain_quarantine.json")
    INFLIGHT_REL_PATH = Path("checkpoints/gateway_inflight_intent.json")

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
        self.entries_paused: bool = False
        self.storage_fail_closed: bool = False
        self.storage_fail_reason: str | None = None
        self._intents_path = self.storage.resolve_safe_path(self.INTENTS_REL_PATH)
        self._events_path = self.storage.resolve_safe_path(self.EVENTS_REL_PATH)
        self._estop_path = self.storage.resolve_safe_path(self.ESTOP_REL_PATH)
        self._quarantine_path = self.storage.resolve_safe_path(self.QUARANTINE_REL_PATH)
        self._inflight_path = self.storage.resolve_safe_path(self.INFLIGHT_REL_PATH)

        # Restart-safe fail-closed emergency stop & uncertain-outcome quarantine restoration!
        self.emergency_stop_active, self.emergency_stop_reason = self._load_emergency_stop_fail_closed()
        self.unknown_outcome_quarantined, self.unknown_outcome_intent_id = self._load_uncertain_quarantine_from_disk()

    def _trip_storage_fail_closed(self, reason: str) -> None:
        self.storage_fail_closed = True
        self.storage_fail_reason = reason
        self.unknown_outcome_quarantined = True

    def _load_emergency_stop_fail_closed(self) -> tuple[bool, str | None]:
        if not self._estop_path.exists():
            return False, None
        try:
            raw = json.loads(self._estop_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or "emergency_stop_active" not in raw:
                return True, "corrupted_emergency_stop_file_fail_closed"
            return bool(raw["emergency_stop_active"]), raw.get("reason")
        except Exception:
            return True, "unreadable_emergency_stop_file_fail_closed"

    def _persist_emergency_stop(self, *, active: bool, reason: str | None) -> None:
        try:
            self.storage.atomic_write_json(
                self.ESTOP_REL_PATH,
                {
                    "protocol_version": BRIDGE_PROTOCOL_VERSION,
                    "emergency_stop_active": bool(active),
                    "reason": reason,
                    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                },
                overwrite=True,
            )
        except Exception as exc:
            self._trip_storage_fail_closed(f"emergency_stop_persist_failed:{exc}")

    def _persist_uncertain_quarantine(
        self,
        *,
        active: bool,
        intent_id: str | None,
        reason: str | None,
    ) -> None:
        try:
            self.storage.atomic_write_json(
                self.QUARANTINE_REL_PATH,
                {
                    "protocol_version": BRIDGE_PROTOCOL_VERSION,
                    "quarantine_active": bool(active),
                    "intent_id": intent_id,
                    "reason": reason,
                    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                },
                overwrite=True,
            )
        except Exception as exc:
            self._trip_storage_fail_closed(f"uncertain_quarantine_persist_failed:{exc}")

    def _write_inflight_marker(self, payload: dict[str, Any]) -> None:
        try:
            self.storage.atomic_write_json(self.INFLIGHT_REL_PATH, payload, overwrite=True)
        except Exception as exc:
            self._trip_storage_fail_closed(f"inflight_marker_write_failed:{exc}")
            raise

    def _clear_inflight_marker(self, *, expected_intent_id: str | None = None) -> None:
        if not self._inflight_path.exists():
            return
        try:
            if expected_intent_id is not None:
                cur = json.loads(self._inflight_path.read_text(encoding="utf-8"))
                if cur.get("intent_id") != expected_intent_id:
                    return
            self._inflight_path.unlink(missing_ok=True)
        except Exception as exc:
            self._trip_storage_fail_closed(f"inflight_marker_clear_failed:{exc}")

    def _load_uncertain_quarantine_from_disk(self) -> tuple[bool, str | None]:
        # 1. Explicit durable quarantine checkpoint (fail-closed if unreadable/corrupted!)
        if self._quarantine_path.exists():
            try:
                qraw = json.loads(self._quarantine_path.read_text(encoding="utf-8"))
                if not isinstance(qraw, dict) or "quarantine_active" not in qraw:
                    self._trip_storage_fail_closed("corrupted_uncertain_quarantine_file")
                    return True, "corrupted_quarantine_checkpoint"
                if bool(qraw.get("quarantine_active")):
                    return True, str(qraw.get("intent_id") or "persisted_quarantine")
            except Exception as exc:
                self._trip_storage_fail_closed(f"unreadable_uncertain_quarantine_file:{exc}")
                return True, "unreadable_quarantine_checkpoint"

        # 2. Unreconciled durable in-flight marker (fail-closed across restarts!)
        if self._inflight_path.exists():
            try:
                iraw = json.loads(self._inflight_path.read_text(encoding="utf-8"))
                if not isinstance(iraw, dict):
                    self._trip_storage_fail_closed("corrupted_inflight_marker")
                    return True, "corrupted_inflight_marker"
                if iraw.get("status") not in ("accepted", "submitted"):
                    return True, str(iraw.get("intent_id") or "unreconciled_inflight")
            except Exception as exc:
                self._trip_storage_fail_closed(f"unreadable_inflight_marker:{exc}")
                return True, "unreadable_inflight_marker"

        # 3. Intent ledger check (fail-closed on JSON corruption!)
        try:
            data = self._load_intents()
        except Exception as exc:
            self._trip_storage_fail_closed(f"unreadable_intents_ledger:{exc}")
            return True, "unreadable_intents_ledger"
        for intent_id, rec in data["intents"].items():
            if rec.get("status") in ("unknown_outcome_quarantined", "uncertain_outcome", "dispatched"):
                return True, intent_id
        return False, None

    def _load_intents(self) -> dict[str, Any]:
        if not self._intents_path.exists():
            return {"schema_version": 3, "intents": {}, "idempotency_keys": {}}
        raw = json.loads(self._intents_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("intents"), dict):
            raise ValueError("Corrupted execution_intents.json structure.")
        return raw

    def _save_intents(self, data: dict[str, Any]) -> None:
        try:
            self.storage.atomic_write_json(self.INTENTS_REL_PATH, data, overwrite=True)
        except Exception as exc:
            self._trip_storage_fail_closed(f"intents_persist_failed:{exc}")
            raise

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

    def sync_grant_to_bridge(
        self,
        grant: DemoSessionGrant,
        *,
        ea_boot_id: str | None = None,
    ) -> SignedGrantEnvelope:
        """Sign and propagate grant state bound to live ea_boot_id to the final EA execution boundary."""
        hb = self.transport.current_heartbeat()
        live_boot = (ea_boot_id or (hb.ea_boot_id if hb and hb.ea_boot_id else "") or grant.ea_boot_id or "eaboot-unbound").strip()
        if grant.status == "active" and live_boot and live_boot != "eaboot-unbound":
            grant = self.grant_store.bind_ea_boot_id(grant.grant_id, live_boot)
        env = build_signed_grant_envelope(
            grant_id=grant.grant_id,
            session_id=grant.session_id,
            ea_boot_id=live_boot,
            account_fingerprint=grant.account_fingerprint,
            terminal_identity=grant.terminal_identity,
            authorized_symbol=grant.authorized_symbol,
            strategy_version=grant.strategy_version,
            strategy_fingerprint=grant.strategy_fingerprint,
            risk_config_fingerprint=grant.risk_config_fingerprint,
            max_positions=grant.max_positions,
            max_entries=grant.max_entries,
            max_volume_lots=grant.max_volume_lots,
            permitted_actions=grant.permitted_actions,
            status=grant.status,
            issued_at_utc=grant.issued_at_utc,
            expires_at_utc=grant.expires_at_utc,
            secret=self.bridge_secret,
        )
        self.transport.sync_signed_grant(env)
        return env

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

    def _revoke_and_sync_grants(self, reason: str) -> int:
        active = self.grant_store.active_grants()
        revoked = self.grant_store.revoke_all_active(reason)
        for g in active:
            revoked_obj = self.grant_store.get(g.grant_id)
            if revoked_obj is not None:
                try:
                    self.sync_grant_to_bridge(revoked_obj)
                except Exception:
                    pass
        return revoked

    def emergency_stop(self, *, reason: str, actor: str = "operator") -> dict[str, Any]:
        """Mandatory, restart-safe, fail-closed emergency stop (never auto-liquidates positions)."""
        self.emergency_stop_active = True
        self.emergency_stop_reason = reason
        self.entries_paused = True
        self._persist_emergency_stop(active=True, reason=reason)
        revoked = self._revoke_and_sync_grants(f"emergency_stop:{reason}")
        cancelled = self._cancel_queued_undispatched_intents(f"emergency_stop:{reason}")
        self.mode_machine.fail_closed(reason=f"emergency_stop:{reason}", actor=actor)
        # Mandatory propagation to EA bridge!
        self.transport.send_emergency_stop(reason=reason)
        result = {
            "emergency_stop_active": True,
            "persisted_fail_closed": True,
            "propagated_to_bridge": True,
            "reason": reason,
            "grants_revoked": revoked,
            "queued_intents_cancelled": cancelled,
            "positions_auto_liquidated": 0,
            "note": "New entries halted and demo grants revoked durably. Existing open positions were NOT automatically liquidated.",
        }
        self._append_event("gateway.emergency_stop", result)
        return result

    def check_account_and_reconcile(self) -> dict[str, Any]:
        """Refresh authoritative account snapshot, positions & deals, enforcing switch/manual precedence."""
        snap = self.transport.current_account_snapshot()
        account_check: dict[str, Any] = {"connected": False}
        if snap is not None:
            account_check = self.account_monitor.observe(
                snap,
                on_revoke_grants=lambda r: self._revoke_and_sync_grants(r),
                on_cancel_queued_intents=lambda r: self._cancel_queued_undispatched_intents(r),
                on_force_read_only=lambda r, is_real: self.mode_machine.fail_closed(
                    reason=r, real_account_detected=is_real
                ),
            )
        positions = self.transport.current_broker_positions()
        deals = self.transport.current_recent_deals()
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
        position_identifier: int | None = None,
        deal_position_id: int | None = None,
        operator_note: str,
    ) -> dict[str, Any]:
        """Reconcile a previously timed-out, accepted-pending, or uncertain intent using broker evidence."""
        data = self._load_intents()
        intent = data["intents"].get(intent_id)
        if not intent:
            raise ValueError(f"Unknown intent_id [{intent_id}].")
        grant_id = intent.get("grant_id")
        if grant_id:
            try:
                if broker_confirmed_filled:
                    self.grant_store.confirm_entry_reservation(grant_id, intent_id)
                else:
                    self.grant_store.release_entry_reservation(grant_id, intent_id)
            except DemoGrantError:
                pass
        intent["status"] = "reconciled_filled" if broker_confirmed_filled else "reconciled_not_filled"
        intent["reconciliation_note"] = operator_note
        intent["reconciled_position_ticket"] = position_ticket
        intent["reconciled_position_identifier"] = position_identifier
        intent["reconciled_deal_position_id"] = deal_position_id
        intent["reconciled_at_utc"] = datetime.now(timezone.utc).isoformat()
        self._save_intents(data)
        self._clear_inflight_marker(expected_intent_id=intent_id)
        # Clear quarantine checkpoint if no other uncertain/dispatched intents remain
        still_uncertain = any(
            rec.get("status") in ("unknown_outcome_quarantined", "uncertain_outcome", "dispatched")
            for rec in data["intents"].values()
        )
        if not still_uncertain:
            self._persist_uncertain_quarantine(active=False, intent_id=None, reason="reconciled_by_operator")
        self.unknown_outcome_quarantined, self.unknown_outcome_intent_id = self._load_uncertain_quarantine_from_disk()
        self._append_event(
            "gateway.unknown_outcome_reconciled",
            {
                "intent_id": intent_id,
                "filled": broker_confirmed_filled,
                "position_ticket": position_ticket,
                "position_identifier": position_identifier,
                "deal_position_id": deal_position_id,
            },
        )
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
        max_deviation_points: int = 20,
        timeout_seconds: float = 10.0,
        broker_margin_required_for_one_lot: float | None = None,
        signal_reference_price: float | None = None,
        max_price_drift_price: float = 5.0,
        quote_age_seconds: float | None = None,
        max_quote_age_seconds: float = 10.0,
    ) -> dict[str, Any]:
        """Submit ONE narrowly scoped market buy/sell demo intent through every V1.8.1 safety gate."""
        lock = GatewayExecutionLock(self.storage)
        lock.try_reclaim_dead_lock()
        token = lock.acquire(worker_id="demo_gateway")
        try:
            # Re-check durable fail-closed emergency stop, storage health & quarantine before proceeding
            estop_disk, estop_reason = self._load_emergency_stop_fail_closed()
            if estop_disk:
                self.emergency_stop_active = True
                self.emergency_stop_reason = estop_reason
            q_disk, q_intent = self._load_uncertain_quarantine_from_disk()
            if q_disk:
                self.unknown_outcome_quarantined = True
                self.unknown_outcome_intent_id = q_intent
            if self.storage_fail_closed:
                return self._reject_intent(
                    signal_id, idempotency_key, "BLOCKED_STORAGE_FAIL_CLOSED",
                    f"Gateway storage fail-closed active ({self.storage_fail_reason}).",
                )
            if self.emergency_stop_active:
                return self._reject_intent(
                    signal_id, idempotency_key, "BLOCKED_EMERGENCY_STOP",
                    f"Emergency stop active ({self.emergency_stop_reason}).",
                )
            if self.entries_paused:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_ENTRIES_PAUSED", "New entries are paused by operator.")
            if self.unknown_outcome_quarantined:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_UNKNOWN_OUTCOME_QUARANTINE",
                    f"Prior intent [{self.unknown_outcome_intent_id}] has uncertain broker outcome; reconcile first. Never blind retry.",
                )

            susp = self.ownership_registry.new_entries_suspension_reason()
            if susp:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_MANUAL_INTERVENTION_SUSPENSION", susp)

            if self.mode_machine.current_mode is not OperatingMode.MT5_DEMO:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_NON_EXECUTING_MODE",
                    f"Operating mode is {self.mode_machine.current_mode.value}; MT5_DEMO required.",
                )

            if not clock_verified:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_CLOCK_QUARANTINED",
                    "Clock/market-data integrity is unverified or quarantined.",
                )

            self.check_account_and_reconcile()
            account = self.transport.current_account_snapshot()
            if account is None:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_DISCONNECTED", "No live MT5 account snapshot.")

            hb = self.transport.current_heartbeat()
            if hb is not None and hb.storage_fail_closed:
                return self._reject_intent(
                    signal_id, idempotency_key, "BLOCKED_EA_STORAGE_FAIL_CLOSED",
                    "EA reported storage_fail_closed=True; refusing execution.",
                )
            live_ea_boot_id = hb.ea_boot_id if (hb is not None and hb.ea_boot_id) else None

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
                    expected_ea_boot_id=live_ea_boot_id,
                )
            except DemoGrantError as exc:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_GRANT_VALIDATION", str(exc))

            # Sync signed grant bound to live ea_boot_id to EA final execution boundary before dispatching!
            try:
                self.sync_grant_to_bridge(grant, ea_boot_id=live_ea_boot_id)
            except DemoGrantError as exc:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_STALE_EA_BOOT_GRANT", str(exc))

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

            broker_positions = self.transport.current_broker_positions()
            netting_blocked, netting_msg = self.ownership_registry.check_netting_collision(
                symbol=symbol,
                margin_mode=account.margin_mode,
                broker_positions=broker_positions,
                ai_magic_number=self.magic_number,
            )
            if netting_blocked:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_NETTING_MANUAL_EXPOSURE", netting_msg)

            # Phase D: Do NOT silently weaken existing EA deviation restriction (InpMaxDeviationPoints = 20)!
            if max_deviation_points < 1 or max_deviation_points > 20:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_DEVIATION_CEILING_EXCEEDED",
                    f"Requested max_deviation_points ({max_deviation_points}) exceeds strict EA ceiling (20).",
                )

            # Phase D: Quote freshness & immutable signal-to-dispatch price-drift enforcement ([-2s, +10s] & $5 cap!)
            if quote_age_seconds is not None and (quote_age_seconds < -2.0 or quote_age_seconds > max_quote_age_seconds):
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_STALE_QUOTE",
                    f"Live quote age ({quote_age_seconds:.2f}s) outside allowed [-2.0s, {max_quote_age_seconds:.2f}s] window.",
                )
            live_exec_price = ask if side == "BUY" else bid
            if signal_reference_price is not None:
                if signal_reference_price <= 0.0 or max_price_drift_price <= 0.0:
                    return self._reject_intent(
                        signal_id,
                        idempotency_key,
                        "BLOCKED_INVALID_SIGNAL_REFERENCE",
                        "Immutable signal_reference_price and max_price_drift_price must both be positive.",
                    )
                observed_drift = abs(live_exec_price - signal_reference_price)
                if observed_drift > max_price_drift_price + 1e-9:
                    return self._reject_intent(
                        signal_id,
                        idempotency_key,
                        "BLOCKED_SIGNAL_PRICE_DRIFT_EXCEEDED",
                        f"Signal-to-dispatch price drift (${observed_drift:.2f}: live={live_exec_price:.2f} vs signal_ref={signal_reference_price:.2f}) exceeds max allowed (${max_price_drift_price:.2f}).",
                    )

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
                broker_margin_required_for_one_lot=broker_margin_required_for_one_lot,
            )
            if not risk_decision.approved:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    risk_decision.decision_code,
                    risk_decision.reason,
                    risk_decision=risk_decision.model_dump(),
                )
            if risk_decision.approved_volume > grant.max_volume_lots + 1e-9:
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "BLOCKED_VOLUME_EXCEEDS_GRANT_LIMIT",
                    f"Sized volume ({risk_decision.approved_volume:.4f}) exceeds signed grant max_volume_lots ({grant.max_volume_lots:.4f}).",
                    risk_decision=risk_decision.model_dump(),
                )

            try:
                self.account_monitor.assert_matches_authorized_demo(
                    current_snapshot=self.transport.current_account_snapshot(),
                    expected_account_fingerprint=grant.account_fingerprint,
                    expected_terminal_identity=grant.terminal_identity,
                    max_snapshot_age_seconds=risk_config.max_equity_snapshot_age_seconds,
                )
            except PermissionError as exc:
                self._revoke_and_sync_grants(f"pre_dispatch_account_check_failed:{exc}")
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_PRE_DISPATCH_IDENTITY", str(exc))

            # Authenticate immutable signal reference, $5 drift cap, spread cap, max planned risk & cost buffer per lot!
            eff_sig_ref = float(signal_reference_price) if signal_reference_price is not None else float(live_exec_price)
            eff_max_drift = float(max_price_drift_price) if signal_reference_price is not None else 0.0
            cost_buf_per_lot = max(
                0.0,
                round(
                    risk_decision.estimated_loss_per_lot
                    - (risk_decision.stop_distance_price * spec.cash_per_price_unit_per_lot),
                    6,
                ),
            )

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
                max_deviation_points=max_deviation_points,
                signal_reference_price=eff_sig_ref,
                max_price_drift_price=eff_max_drift,
                max_spread_price=risk_config.max_spread_price,
                max_planned_risk_usd=risk_decision.authorized_risk_budget,
                cost_buffer_per_lot_usd=cost_buf_per_lot,
            )

            # PRE-DISPATCH ENTRY CAPACITY RESERVATION (covers accepted-but-unfilled & uncertain orders!)
            try:
                self.grant_store.reserve_entry_slot(grant_id, intent_id)
            except DemoGrantError as exc:
                return self._reject_intent(signal_id, idempotency_key, "BLOCKED_GRANT_CAPACITY_RESERVATION", str(exc))

            intents_data["idempotency_keys"][idempotency_key] = intent_id
            intents_data["intents"][intent_id] = {
                "intent_id": intent_id,
                "command_id": command_id,
                "idempotency_key": idempotency_key,
                "session_id": session_id,
                "grant_id": grant_id,
                "ea_boot_id": live_ea_boot_id,
                "signal_id": signal_id,
                "action": action,
                "symbol": symbol,
                "requested_volume": risk_decision.approved_volume,
                "stop_loss": risk_decision.stop_loss,
                "take_profit": risk_decision.take_profit,
                "planned_cash_risk": risk_decision.planned_cash_risk,
                "reservation_state": "reserved",
                "status": "queued",
                "record_class": ExecutionRecordClass.NATIVE_DEMO_FILL.value,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            try:
                self._save_intents(intents_data)
            except Exception as exc:
                return self._reject_intent(
                    signal_id, idempotency_key, "BLOCKED_STORAGE_FAIL_CLOSED",
                    f"Failed persisting intent pre-dispatch (fail-closed): {exc}",
                    intent_id=intent_id,
                )

            preflight = self.transport.preflight_check(env)
            if not preflight.get("ok"):
                self.grant_store.release_entry_reservation(grant_id, intent_id)
                intents_data["intents"][intent_id]["status"] = "preflight_rejected"
                intents_data["intents"][intent_id]["reservation_state"] = "released"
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

            # Persist durable in-flight marker BEFORE dispatch; retain until outcome, reservation, ownership & ACK reconcile!
            dispatched_at = datetime.now(timezone.utc).isoformat()
            intents_data["intents"][intent_id]["status"] = "dispatched"
            intents_data["intents"][intent_id]["dispatched_at_utc"] = dispatched_at
            try:
                self._write_inflight_marker(
                    {
                        "protocol_version": BRIDGE_PROTOCOL_VERSION,
                        "intent_id": intent_id,
                        "command_id": command_id,
                        "grant_id": grant_id,
                        "ea_boot_id": live_ea_boot_id,
                        "action": action,
                        "symbol": symbol,
                        "status": "dispatched",
                        "dispatched_at_utc": dispatched_at,
                    }
                )
                self._save_intents(intents_data)
            except Exception as exc:
                return self._reject_intent(
                    signal_id, idempotency_key, "BLOCKED_STORAGE_FAIL_CLOSED",
                    f"Failed writing durable in-flight marker before dispatch (fail-closed): {exc}",
                    intent_id=intent_id,
                )

            ack = self.transport.dispatch_and_wait(env, timeout_seconds=timeout_seconds)

            if ack is None or ack.status in ("uncertain_outcome", "unknown_outcome"):
                # KEEP entry slot RESERVED, KEEP inflight marker, AND persist durable uncertain quarantine!
                self.unknown_outcome_quarantined = True
                self.unknown_outcome_intent_id = intent_id
                intents_data["intents"][intent_id]["status"] = "unknown_outcome_quarantined"
                intents_data["intents"][intent_id]["reservation_state"] = "reserved_pending_reconciliation"
                intents_data["intents"][intent_id]["quarantined_at_utc"] = datetime.now(timezone.utc).isoformat()
                if ack is not None:
                    intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                self._persist_uncertain_quarantine(
                    active=True,
                    intent_id=intent_id,
                    reason="timeout_or_uncertain_broker_outcome",
                )
                self._save_intents(intents_data)
                self._append_event(
                    "gateway.intent_uncertain_quarantined",
                    {"intent_id": intent_id, "command_id": command_id, "signal_id": signal_id},
                )
                return {
                    "ok": False,
                    "status": "unknown_outcome_quarantined",
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "ack": ack.model_dump() if ack else None,
                    "reason": "Broker outcome uncertain or timed out. Entry capacity remains reserved and quarantine persisted until reconciled.",
                    "risk_decision": risk_decision.model_dump(),
                }

            if ack.preflight_only:
                self.grant_store.release_entry_reservation(grant_id, intent_id)
                intents_data["intents"][intent_id]["status"] = "rejected_preflight_not_fill"
                intents_data["intents"][intent_id]["reservation_state"] = "released"
                self._save_intents(intents_data)
                self._clear_inflight_marker(expected_intent_id=intent_id)
                return self._reject_intent(
                    signal_id,
                    idempotency_key,
                    "PREFLIGHT_NOT_FILL",
                    "Bridge returned preflight_only=True; never treated as proof of fill.",
                    intent_id=intent_id,
                )

            if ack.status == "account_mode_rejected":
                self.grant_store.release_entry_reservation(grant_id, intent_id)
                self._revoke_and_sync_grants("ea_caught_non_demo_account")
                self.mode_machine.fail_closed(
                    reason="ea_caught_non_demo_account",
                    real_account_detected=(ack.account_trade_mode == "REAL"),
                )
                intents_data["intents"][intent_id]["status"] = "account_mode_rejected"
                intents_data["intents"][intent_id]["reservation_state"] = "released"
                intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                self._save_intents(intents_data)
                self._clear_inflight_marker(expected_intent_id=intent_id)
                self._append_event("gateway.account_mode_rejected_by_ea", {"intent_id": intent_id, "ack": ack.model_dump()})
                return {
                    "ok": False,
                    "status": "account_mode_rejected",
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "ack": ack.model_dump(),
                    "reason": ack.broker_message,
                }

            if ack.status == "stale_boot_grant_rejected":
                self.grant_store.release_entry_reservation(grant_id, intent_id)
                self._revoke_and_sync_grants("ea_restarted_stale_grant")
                intents_data["intents"][intent_id]["status"] = "stale_boot_grant_rejected"
                intents_data["intents"][intent_id]["reservation_state"] = "released"
                intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                self._save_intents(intents_data)
                self._clear_inflight_marker(expected_intent_id=intent_id)
                return {
                    "ok": False,
                    "status": "stale_boot_grant_rejected",
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "ack": ack.model_dump(),
                    "reason": ack.broker_message,
                }

            # Explicitly distinguish submitted / accepted (NOT filled yet — KEEP entry slot RESERVED & marker retained!)
            if ack.status in ("submitted", "accepted"):
                intents_data["intents"][intent_id]["status"] = ack.status
                intents_data["intents"][intent_id]["reservation_state"] = "reserved_pending_fill"
                intents_data["intents"][intent_id]["order_ticket"] = ack.order_ticket
                intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                self._write_inflight_marker(
                    {
                        "protocol_version": BRIDGE_PROTOCOL_VERSION,
                        "intent_id": intent_id,
                        "command_id": command_id,
                        "grant_id": grant_id,
                        "order_ticket": ack.order_ticket,
                        "status": ack.status,
                        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                    }
                )
                self._save_intents(intents_data)
                self._append_event("gateway.order_accepted_pending_fill", {"intent_id": intent_id, "ack": ack.model_dump()})
                return {
                    "ok": True,
                    "status": ack.status,
                    "filled": False,
                    "entry_capacity_reserved": True,
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "order_ticket": ack.order_ticket,
                    "deal_ticket": ack.deal_ticket,
                    "position_ticket": ack.position_ticket,
                    "position_identifier": ack.position_identifier,
                    "deal_position_id": ack.deal_position_id,
                    "ack": ack.model_dump(),
                    "risk_decision": risk_decision.model_dump(),
                }

            # Fill confirmation MUST carry an independently resolved position_ticket (never assume order == position!)
            if ack.status in ("filled", "partial_fill"):
                if not ack.position_ticket:
                    self.unknown_outcome_quarantined = True
                    self.unknown_outcome_intent_id = intent_id
                    intents_data["intents"][intent_id]["status"] = "unknown_outcome_quarantined"
                    intents_data["intents"][intent_id]["reservation_state"] = "reserved_pending_reconciliation"
                    intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                    self._persist_uncertain_quarantine(
                        active=True,
                        intent_id=intent_id,
                        reason="fill_ack_missing_independent_position_ticket",
                    )
                    self._save_intents(intents_data)
                    return {
                        "ok": False,
                        "status": "unknown_outcome_quarantined",
                        "intent_id": intent_id,
                        "reason": "Fill ACK omitted independent position_ticket; refusing to equate order_ticket with position_ticket.",
                    }

                # Confirm pre-dispatch reservation -> entries_used, register ownership with all 5 IDs, persist ACK, THEN clear inflight marker!
                try:
                    self.grant_store.confirm_entry_reservation(grant_id, intent_id)
                    self.ownership_registry.register_ai_position(
                        OwnedPositionRecord(
                            position_ticket=ack.position_ticket,
                            position_identifier=ack.position_identifier,
                            deal_position_id=ack.deal_position_id,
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
                    intents_data["intents"][intent_id]["reservation_state"] = "confirmed_used"
                    intents_data["intents"][intent_id]["order_ticket"] = ack.order_ticket
                    intents_data["intents"][intent_id]["deal_ticket"] = ack.deal_ticket
                    intents_data["intents"][intent_id]["position_ticket"] = ack.position_ticket
                    intents_data["intents"][intent_id]["position_identifier"] = ack.position_identifier
                    intents_data["intents"][intent_id]["deal_position_id"] = ack.deal_position_id
                    intents_data["intents"][intent_id]["ack"] = ack.model_dump()
                    self._save_intents(intents_data)
                    self._clear_inflight_marker(expected_intent_id=intent_id)
                except Exception as exc:
                    self._trip_storage_fail_closed(f"post_fill_reconciliation_storage_failed:{exc}")
                    return {
                        "ok": False,
                        "status": "storage_fail_closed",
                        "intent_id": intent_id,
                        "reason": f"Storage error during post-fill reconciliation; fail-closed active: {exc}",
                    }

                self._append_event(
                    "gateway.demo_position_opened",
                    {
                        "intent_id": intent_id,
                        "order_ticket": ack.order_ticket,
                        "deal_ticket": ack.deal_ticket,
                        "position_ticket": ack.position_ticket,
                        "position_identifier": ack.position_identifier,
                        "deal_position_id": ack.deal_position_id,
                        "status": ack.status,
                        "executed_volume": ack.executed_volume,
                        "executed_price": ack.executed_price,
                        "commission": ack.commission,
                        "swap": ack.swap,
                    },
                )
                return {
                    "ok": True,
                    "status": ack.status,
                    "filled": True,
                    "intent_id": intent_id,
                    "command_id": command_id,
                    "order_ticket": ack.order_ticket,
                    "deal_ticket": ack.deal_ticket,
                    "position_ticket": ack.position_ticket,
                    "position_identifier": ack.position_identifier,
                    "deal_position_id": ack.deal_position_id,
                    "ack": ack.model_dump(),
                    "risk_decision": risk_decision.model_dump(),
                    "record_class": ExecutionRecordClass.NATIVE_DEMO_FILL.value,
                }

            # Explicit clean non-fill rejection -> release pre-dispatch reservation & clear inflight marker!
            self.grant_store.release_entry_reservation(grant_id, intent_id)
            intents_data["intents"][intent_id]["status"] = ack.status
            intents_data["intents"][intent_id]["reservation_state"] = "released"
            intents_data["intents"][intent_id]["ack"] = ack.model_dump()
            self._save_intents(intents_data)
            self._clear_inflight_marker(expected_intent_id=intent_id)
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

        allowed, own_msg = self.ownership_registry.can_ai_modify_position(
            position_ticket, expected_magic=self.magic_number
        )
        if not allowed:
            return {"ok": False, "status": "blocked_human_takeover_or_unmanaged", "reason": own_msg}

        account = self.transport.current_account_snapshot()
        if account is None:
            return {"ok": False, "status": "disconnected", "reason": "No live account snapshot."}

        hb = self.transport.current_heartbeat()
        live_ea_boot_id = hb.ea_boot_id if (hb is not None and hb.ea_boot_id) else None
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
                expected_ea_boot_id=live_ea_boot_id,
            )
            self.sync_grant_to_bridge(grant, ea_boot_id=live_ea_boot_id)
        except DemoGrantError as exc:
            return {"ok": False, "status": "blocked_grant_validation", "reason": str(exc)}

        owned_rec = self.ownership_registry.get_position(position_ticket)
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
            position_identifier=(owned_rec.position_identifier or 0) if owned_rec else 0,
        )
        ack = self.transport.dispatch_and_wait(env)
        if ack is None or ack.status in ("uncertain_outcome", "unknown_outcome"):
            self.unknown_outcome_quarantined = True
            self.unknown_outcome_intent_id = intent_id
            self._persist_uncertain_quarantine(
                active=True,
                intent_id=intent_id,
                reason="position_mutation_uncertain_outcome",
            )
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

    def reconcile_uncertain_quarantine_unexecuted(
        self,
        *,
        intent_id: str,
        grant_id: str,
        command_id: str,
        broker_history_audit: dict[str, Any],
        operator_note: str,
        reconciliation_status: str = "reconciled_unexecuted_ipc_sandbox_blocked",
        stale_command_inbox_path: Path | None = None,
        private_archive_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Explicit audit-logged reconciliation clearing quarantine ONLY when non-execution is conclusively proven.

        FAIL-CLOSED: Retains quarantine if ANY required proof fails:
        - Explicit operator note required (>= 5 chars).
        - Original grant must be inactive/revoked AND zero active grants may exist.
        - Live EA heartbeat must confirm 0 open positions and 0 pending orders.
        - Broker order & deal history audit must confirm history_queried=True, 0 matching orders, 0 matching deals.
        - Stale inbox command (if present) must be archived with verified SHA-256 BEFORE inbox removal.
        - Original uncertain-outcome intent record is NEVER erased; reconciliation metadata is appended durably.
        """
        import hashlib
        import shutil

        if len(str(operator_note or "").strip()) < 5:
            return {"ok": False, "quarantine_retained": True, "reason": "Explicit operator_note (>= 5 chars) required."}

        blockers: list[str] = []
        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Verify original grant is revoked/inactive AND zero active grants exist
        g_orig = self.grant_store.get(grant_id)
        if g_orig is None:
            blockers.append(f"original_grant_not_found:{grant_id}")
        elif g_orig.status == "active":
            blockers.append(f"original_grant_still_active:{grant_id}")
        if self.grant_store.active_grants():
            blockers.append("active_grants_nonzero")

        # 2. Verify live broker state is strictly flat (0 open positions, 0 pending orders)
        hb = self.transport.current_heartbeat()
        if hb is None or not hb.terminal_connected:
            blockers.append("live_ea_heartbeat_unavailable_or_disconnected")
        else:
            if len(hb.open_positions) != 0:
                blockers.append(f"open_positions_nonzero:{len(hb.open_positions)}")
            if len(hb.pending_orders) != 0:
                blockers.append(f"pending_orders_nonzero:{len(hb.pending_orders)}")

        # 3. Verify complete broker order & deal history covering the attempted execution window
        if not isinstance(broker_history_audit, dict) or not broker_history_audit.get("history_queried"):
            blockers.append("broker_history_audit_not_queried")
        else:
            if int(broker_history_audit.get("matching_magic_orders", -1)) != 0:
                blockers.append(f"matching_broker_orders_found:{broker_history_audit.get('matching_magic_orders')}")
            if int(broker_history_audit.get("matching_magic_deals", -1)) != 0:
                blockers.append(f"matching_broker_deals_found:{broker_history_audit.get('matching_magic_deals')}")
            if int(broker_history_audit.get("open_positions_total", -1)) != 0:
                blockers.append("history_audit_open_positions_nonzero")
            if int(broker_history_audit.get("pending_orders_total", -1)) != 0:
                blockers.append("history_audit_pending_orders_nonzero")

        # 4. Verify quarantined intent exists in durable ledger
        intents_data = self._load_intents()
        rec = intents_data["intents"].get(intent_id)
        if not isinstance(rec, dict):
            blockers.append(f"intent_not_found:{intent_id}")
        elif rec.get("command_id") and rec.get("command_id") != command_id:
            blockers.append(f"command_id_mismatch:{rec.get('command_id')}!={command_id}")

        if blockers:
            return {
                "ok": False,
                "quarantine_retained": True,
                "intent_id": intent_id,
                "blockers": blockers,
                "reason": "Conclusive non-execution proof incomplete; quarantine retained fail-closed.",
            }

        # 5. Archive stale inbox command with verified SHA-256 BEFORE deleting from active inbox
        archived_cmd_path: str | None = None
        archived_cmd_sha256: str | None = None
        stale_removed = False
        if stale_command_inbox_path is not None:
            src = Path(stale_command_inbox_path)
            if src.is_file():
                if private_archive_dir is None:
                    return {
                        "ok": False,
                        "quarantine_retained": True,
                        "reason": "private_archive_dir required before removing stale inbox command.",
                    }
                arch_dir = Path(private_archive_dir)
                arch_dir.mkdir(parents=True, exist_ok=True)
                raw_bytes = src.read_bytes()
                src_sha = hashlib.sha256(raw_bytes).hexdigest()
                dst = arch_dir / f"{src.name}.archived"
                shutil.copy2(src, dst)
                dst_sha = hashlib.sha256(dst.read_bytes()).hexdigest()
                if dst_sha != src_sha:
                    return {
                        "ok": False,
                        "quarantine_retained": True,
                        "reason": "Archive SHA-256 verification failed; stale command NOT removed and quarantine retained.",
                    }
                src.unlink()
                if src.exists():
                    return {
                        "ok": False,
                        "quarantine_retained": True,
                        "reason": "Failed to remove stale command from active inbox; quarantine retained.",
                    }
                archived_cmd_path = str(dst)
                archived_cmd_sha256 = dst_sha
                stale_removed = True

        # 6. Preserve original uncertain-outcome record verbatim & record reconciliation audit
        audit_id = f"qrec-{uuid.uuid4().hex[:12]}"
        original_snapshot = dict(rec)
        rec["original_uncertain_record"] = original_snapshot
        rec["status"] = reconciliation_status
        rec["reservation_state"] = "reconciled_unexecuted"
        rec["reconciled_at_utc"] = now_iso
        rec["reconciliation_audit_id"] = audit_id
        rec["reconciliation_operator_note"] = operator_note.strip()
        rec["reconciliation_broker_history_audit"] = broker_history_audit
        rec["archived_stale_command_sha256"] = archived_cmd_sha256
        intents_data["intents"][intent_id] = rec
        self._save_intents(intents_data)

        # Release reservation slot without ever re-activating the revoked grant
        try:
            self.grant_store.release_entry_reservation(grant_id, intent_id)
        except Exception:
            pass

        # Clear in-flight marker ONLY for this exact reconciled intent
        self._clear_inflight_marker(expected_intent_id=intent_id)

        # Persist explicit cleared quarantine state & append immutable audit log
        self.unknown_outcome_quarantined = False
        self.unknown_outcome_intent_id = None
        self.storage.atomic_write_json(
            self.QUARANTINE_REL_PATH,
            {
                "protocol_version": BRIDGE_PROTOCOL_VERSION,
                "quarantine_active": False,
                "intent_id": intent_id,
                "reason": reconciliation_status,
                "reconciliation_audit_id": audit_id,
                "reconciled_at_utc": now_iso,
                "updated_at_utc": now_iso,
            },
            overwrite=True,
        )
        audit_record = {
            "audit_id": audit_id,
            "reconciled_at_utc": now_iso,
            "intent_id": intent_id,
            "command_id": command_id,
            "grant_id": grant_id,
            "reconciliation_status": reconciliation_status,
            "operator_note": operator_note.strip(),
            "stale_command_archived_and_removed": stale_removed,
            "archived_command_path": archived_cmd_path,
            "archived_command_sha256": archived_cmd_sha256,
            "broker_history_audit": broker_history_audit,
            "quarantine_cleared": True,
            "original_grant_remains_revoked": True,
        }
        audit_path = self.storage.resolve_safe_path(Path("checkpoints/quarantine_reconciliation_audit.jsonl"))
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(audit_record, sort_keys=True, default=str) + "\n")
        self._append_event("gateway.quarantine_reconciled_unexecuted", audit_record)
        return {"ok": True, "quarantine_retained": False, **audit_record}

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
