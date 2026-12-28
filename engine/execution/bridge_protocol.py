"""Versioned, local-only HMAC-SHA256 IPC contract between Python gateway and MQL5 EA (Phase 2.2).

SECURITY & DESIGN NOTES:
- Uses local-only file exchange inside the dedicated MT5 terminal's `MQL5/Files/ConfluenceAI/`
  directory (or an isolated temp directory during offline tests).
- Zero network sockets exposed; zero DLL imports required in MetaTrader 5.
- Every command envelope is authenticated with HMAC-SHA256 over a canonical field string using
  a locally generated per-terminal shared key stored outside Git (`MQL5/Files/ConfluenceAI/bridge.key`
  and `E:\\CONFLUENCE-DATA\\checkpoints\\mt5_bridge.key`, never logged or returned to UI/LLMs).
- Commands carry unique `command_id`, `intent_id`, `expires_at_utc`, and `expected_account_fingerprint`
  plus `expected_trade_mode="DEMO"`.
- Duplicate `command_id` values are rejected on both Python and MQL5 sides.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

BRIDGE_PROTOCOL_VERSION = "confluence-mt5-bridge-v1"

BridgeAction = Literal[
    "market_buy",
    "market_sell",
    "modify_sl",
    "modify_tp",
    "close_position",
    "partial_close",
    "cancel_pending",
    "emergency_stop",
]

AckStatus = Literal[
    "filled",
    "partial_fill",
    "modified",
    "closed",
    "cancelled",
    "rejected",
    "duplicate_rejected",
    "expired_rejected",
    "auth_rejected",
    "account_mode_rejected",
    "emergency_acknowledged",
    "unknown_outcome",
]


def generate_bridge_secret() -> str:
    """Generate a high-entropy local-only hex shared secret for local IPC signing."""
    return secrets.token_hex(32)


def canonical_signing_string(payload: dict[str, Any]) -> str:
    """Build deterministic canonical string (excluding hmac_sha256) matching MQL5 verifier."""
    keys = (
        "protocol_version",
        "command_id",
        "intent_id",
        "session_id",
        "grant_id",
        "action",
        "symbol",
        "expected_trade_mode",
        "expected_account_fingerprint",
        "magic_number",
        "volume",
        "stop_loss",
        "take_profit",
        "position_ticket",
        "issued_at_utc",
        "expires_at_utc",
    )
    parts: list[str] = []
    for k in keys:
        val = payload.get(k)
        if val is None:
            parts.append(f"{k}=")
        elif isinstance(val, float):
            parts.append(f"{k}={val:.6f}")
        else:
            parts.append(f"{k}={val}")
    return "|".join(parts)


def sign_command_payload(payload: dict[str, Any], secret: str) -> str:
    if not secret or len(secret.strip()) < 16:
        raise ValueError("Bridge signing secret must be at least 16 characters.")
    msg = canonical_signing_string(payload).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_command_signature(payload: dict[str, Any], signature: str, secret: str) -> bool:
    if not signature or not secret:
        return False
    expected = sign_command_payload(payload, secret)
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


class BridgeCommandEnvelope(BaseModel):
    """Signed local IPC command sent from Python DemoExecutionGateway to MQL5 EA."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    protocol_version: str = BRIDGE_PROTOCOL_VERSION
    command_id: str = Field(min_length=8, max_length=64)
    intent_id: str = Field(min_length=8, max_length=64)
    session_id: str = Field(min_length=4, max_length=64)
    grant_id: str = Field(min_length=4, max_length=64)
    action: BridgeAction
    symbol: str = Field(min_length=3, max_length=32)
    expected_trade_mode: Literal["DEMO"] = "DEMO"
    expected_account_fingerprint: str = Field(min_length=64, max_length=64)
    magic_number: int = Field(ge=100000, le=2147483647)
    strategy_version: str = Field(min_length=1, max_length=128)
    signal_id: str | None = Field(default=None, max_length=128)
    volume: float = Field(default=0.0, ge=0.0, le=100.0)
    stop_loss: float = Field(default=0.0, ge=0.0)
    take_profit: float = Field(default=0.0, ge=0.0)
    position_ticket: int = Field(default=0, ge=0)
    max_deviation_points: int = Field(default=20, ge=1, le=200)
    comment: str = Field(default="", max_length=31)
    issued_at_utc: str
    expires_at_utc: str
    hmac_sha256: str = Field(min_length=64, max_length=64)

    def is_expired(self, now_utc: datetime | None = None) -> bool:
        ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        exp = datetime.fromisoformat(self.expires_at_utc).astimezone(timezone.utc)
        return ref >= exp

    def verify_hmac(self, secret: str) -> bool:
        return verify_command_signature(self.model_dump(), self.hmac_sha256, secret)

    def to_pipe_record(self) -> str:
        """Serialize to simple key=value lines so MQL5 parses reliably without fragile JSON nesting."""
        data = self.model_dump()
        lines = [f"{k}={data[k] if data[k] is not None else ''}" for k in data]
        return "\n".join(lines) + "\n"


def build_signed_command(
    *,
    command_id: str,
    intent_id: str,
    session_id: str,
    grant_id: str,
    action: BridgeAction,
    symbol: str,
    expected_account_fingerprint: str,
    magic_number: int,
    strategy_version: str,
    secret: str,
    signal_id: str | None = None,
    volume: float = 0.0,
    stop_loss: float = 0.0,
    take_profit: float = 0.0,
    position_ticket: int = 0,
    max_deviation_points: int = 20,
    ttl_seconds: int = 30,
    now_utc: datetime | None = None,
) -> BridgeCommandEnvelope:
    if action in ("market_buy", "market_sell"):
        if volume <= 0:
            raise ValueError("Market entry requires positive volume.")
        if stop_loss <= 0:
            raise ValueError("Mandatory protective stop_loss required for every demo market entry.")
    if ttl_seconds < 5 or ttl_seconds > 120:
        raise ValueError("Command TTL must be between 5s and 120s.")

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    exp = now + timedelta(seconds=ttl_seconds)
    # Compact broker comment carrying truncated intent ID (<= 31 chars MT5 limit)
    comment = f"CAI:{intent_id[:16]}"[:31]
    base: dict[str, Any] = {
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "command_id": command_id,
        "intent_id": intent_id,
        "session_id": session_id,
        "grant_id": grant_id,
        "action": action,
        "symbol": symbol.upper().strip(),
        "expected_trade_mode": "DEMO",
        "expected_account_fingerprint": expected_account_fingerprint,
        "magic_number": int(magic_number),
        "strategy_version": strategy_version,
        "signal_id": signal_id,
        "volume": round(float(volume), 6),
        "stop_loss": round(float(stop_loss), 6),
        "take_profit": round(float(take_profit), 6),
        "position_ticket": int(position_ticket),
        "max_deviation_points": int(max_deviation_points),
        "comment": comment,
        "issued_at_utc": now.isoformat(),
        "expires_at_utc": exp.isoformat(),
    }
    sig = sign_command_payload(base, secret)
    return BridgeCommandEnvelope(**base, hmac_sha256=sig)


class BridgeAck(BaseModel):
    """Transaction acknowledgement returned by the MQL5 EA (or mock transport)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    protocol_version: str = BRIDGE_PROTOCOL_VERSION
    command_id: str
    intent_id: str
    status: AckStatus
    broker_retcode: int = 0
    broker_message: str = ""
    order_ticket: int | None = None
    deal_ticket: int | None = None
    position_ticket: int | None = None
    executed_price: float | None = None
    executed_volume: float | None = None
    requested_volume: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    commission: float = 0.0
    swap: float = 0.0
    account_trade_mode: str = "UNKNOWN"
    account_fingerprint: str = ""
    received_at_utc: str
    preflight_only: bool = False


class BridgeHeartbeat(BaseModel):
    """Periodic EA heartbeat carrying authoritative terminal, account, quote, and position state."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    protocol_version: str = BRIDGE_PROTOCOL_VERSION
    ea_name: str = "ConfluenceAI_ExecutionBridge"
    ea_version: str = "1.8.0"
    heartbeat_utc: str
    terminal_connected: bool = False
    trade_allowed: bool = False
    expert_trade_allowed: bool = False
    account_trade_mode: str = "UNKNOWN"
    account_margin_mode: str = "UNKNOWN"
    masked_login: str = "****"
    account_fingerprint: str = ""
    broker_server: str = ""
    terminal_identity: str = ""
    currency: str = "USD"
    balance: float = 0.0
    equity: float = 0.0
    floating_pnl: float = 0.0
    credit: float = 0.0
    margin_used: float = 0.0
    free_margin: float = 0.0
    margin_level: float | None = None
    leverage: int = 1
    symbol: str = "XAUUSD"
    bid: float | None = None
    ask: float | None = None
    spread_points: float | None = None
    open_positions: list[dict[str, Any]] = Field(default_factory=list)
    pending_orders: list[dict[str, Any]] = Field(default_factory=list)
    emergency_stop_active: bool = False


class LocalBridgeFilesystem:
    """Atomic file-based local IPC transport for `ConfluenceAI_ExecutionBridge.mq5`."""

    def __init__(self, bridge_root: str | Path) -> None:
        self.root = Path(bridge_root).resolve()
        self.inbox = self.root / "inbox"
        self.outbox = self.root / "outbox"
        self.state = self.root / "state"
        self.transactions = self.root / "transactions"
        for d in (self.inbox, self.outbox, self.state, self.transactions):
            d.mkdir(parents=True, exist_ok=True)

    def write_command(self, env: BridgeCommandEnvelope) -> Path:
        target = self.inbox / f"{env.command_id}.cmd"
        tmp = self.inbox / f".{env.command_id}.tmp"
        tmp.write_text(env.to_pipe_record(), encoding="utf-8")
        tmp.replace(target)
        return target

    def read_ack(self, command_id: str) -> BridgeAck | None:
        ack_path = self.outbox / f"{command_id}.ack.json"
        if not ack_path.exists():
            return None
        raw = json.loads(ack_path.read_text(encoding="utf-8"))
        return BridgeAck(**raw)

    def read_heartbeat(self) -> BridgeHeartbeat | None:
        hb_path = self.state / "heartbeat.json"
        if not hb_path.exists():
            return None
        raw = json.loads(hb_path.read_text(encoding="utf-8"))
        return BridgeHeartbeat(**raw)

    def write_emergency_stop_flag(self, *, active: bool, reason: str) -> Path:
        flag_path = self.state / "emergency_stop.json"
        tmp = self.state / ".emergency_stop.tmp"
        payload = {
            "protocol_version": BRIDGE_PROTOCOL_VERSION,
            "emergency_stop_active": bool(active),
            "reason": reason,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(flag_path)
        return flag_path

    def drain_transaction_events(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for path in sorted(self.transactions.glob("tx_*.json")):
            try:
                events.append(json.loads(path.read_text(encoding="utf-8")))
                archived = self.transactions / "processed"
                archived.mkdir(exist_ok=True)
                path.replace(archived / path.name)
            except Exception:
                continue
        return events
