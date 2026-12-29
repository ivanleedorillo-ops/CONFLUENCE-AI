"""Versioned, local-only HMAC-SHA256 IPC contract between Python gateway and MQL5 EA (V1.9.2b Hardened).

V1.9.2b IPC TRANSPORT & HANDSHAKE HARDENING:
- Protocol version bumped explicitly to `confluence-mt5-bridge-v1.9.2b` so incompatible Python
  and EA binaries can NEVER communicate silently.
- Canonical command transport uses MT5-sandbox-safe `.cmd.txt` (`inbox/<command_id>.cmd.txt`)
  with atomic `.tmp` -> `.cmd.txt` publication; legacy `.cmd` files are NEVER processed.
- Canonical local shared secret migrated to `bridge_secret.txt` (unambiguous single source,
  strictly excluded from Git/telemetry/API, fail-closed on absence or mismatch).
- Adds a dedicated, mutually authenticated non-trading IPC handshake (`DiagnosticHandshakeEnvelope`
  / `DiagnosticHandshakeAck`) structurally incapable of representing a trading intent or calling
  broker order APIs, with fresh nonces, boot-ID binding, expiration, and replay protection.
- Preserves all 26 signed command fields, signed `max_volume_lots` grant enforcement, boot-bound
  grants, and independent 5-ID broker reconciliation.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

BRIDGE_PROTOCOL_VERSION = "confluence-mt5-bridge-v1.9.2b"
CANONICAL_COMMAND_EXTENSION = ".cmd.txt"
CANONICAL_BRIDGE_SECRET_FILENAME = "bridge_secret.txt"
CANONICAL_HANDSHAKE_MESSAGE_TYPE = "non_trading_ipc_handshake"
CANONICAL_HANDSHAKE_ACK_MESSAGE_TYPE = "non_trading_ipc_handshake_ack"

_UNSAFE_FIELD_CHARS = re.compile(r"[\r\n\x00|]")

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
    "submitted",
    "accepted",
    "filled",
    "partial_fill",
    "modified",
    "closed",
    "cancelled",
    "rejected",
    "malformed_rejected",
    "protocol_rejected",
    "duplicate_rejected",
    "expired_rejected",
    "auth_rejected",
    "grant_rejected",
    "stale_boot_grant_rejected",
    "account_mode_rejected",
    "netting_collision_rejected",
    "manual_takeover_rejected",
    "storage_fail_closed_rejected",
    "stale_quote_rejected",
    "drift_rejected",
    "spread_rejected",
    "risk_rejected",
    "margin_rejected",
    "emergency_acknowledged",
    "uncertain_outcome",
    "unknown_outcome",
]


def generate_bridge_secret() -> str:
    """Generate a cryptographically random 64-hex-character local shared secret."""
    return secrets.token_hex(32)


def load_canonical_bridge_secret(bridge_root: str | Path) -> str:
    """Load the unambiguous canonical local bridge secret from `bridge_secret.txt` (fail-closed)."""
    secret_path = Path(bridge_root).resolve() / CANONICAL_BRIDGE_SECRET_FILENAME
    if not secret_path.is_file():
        raise ValueError(
            f"Canonical bridge secret file [{CANONICAL_BRIDGE_SECRET_FILENAME}] is missing; failing closed without legacy fallback."
        )
    raw = secret_path.read_text(encoding="utf-8").strip()
    if len(raw) < 32 or any(ch.isspace() for ch in raw) or _UNSAFE_FIELD_CHARS.search(raw):
        raise ValueError(
            f"Canonical bridge secret [{CANONICAL_BRIDGE_SECRET_FILENAME}] is malformed or shorter than 32 characters."
        )
    return raw


def canonical_handshake_signing_string(payload: dict[str, Any]) -> str:
    """Deterministic canonical signing string for non-trading authenticated IPC handshake."""
    keys = (
        "protocol_version",
        "message_type",
        "handshake_id",
        "nonce",
        "expected_ea_boot_id",
        "run_sandbox_probe",
        "include_history_audit",
        "issued_at_utc",
        "expires_at_utc",
    )
    parts: list[str] = []
    for k in keys:
        val = payload.get(k)
        _assert_safe_canonical_value(k, val)
        if isinstance(val, bool):
            parts.append(f"{k}={'true' if val else 'false'}")
        elif val is None:
            parts.append(f"{k}=")
        else:
            parts.append(f"{k}={val}")
    return "|".join(parts)


def canonical_handshake_ack_signing_string(payload: dict[str, Any]) -> str:
    """Deterministic canonical signing string verified by Python on EA-signed handshake ACKs."""
    keys = (
        "protocol_version",
        "message_type",
        "handshake_id",
        "nonce",
        "ea_boot_id",
        "ea_version",
        "status",
        "error_code",
        "bridge_secret_loaded",
        "broker_order_api_called",
        "responded_at_utc",
    )
    parts: list[str] = []
    for k in keys:
        val = payload.get(k)
        _assert_safe_canonical_value(k, val)
        if isinstance(val, bool):
            parts.append(f"{k}={'true' if val else 'false'}")
        elif val is None:
            parts.append(f"{k}=")
        else:
            parts.append(f"{k}={val}")
    return "|".join(parts)


def _assert_safe_canonical_value(field_name: str, val: Any) -> None:
    if val is None:
        return
    text = str(val)
    if _UNSAFE_FIELD_CHARS.search(text):
        raise ValueError(f"Field [{field_name}] contains forbidden delimiter or control characters.")


def canonical_signing_string(payload: dict[str, Any]) -> str:
    """Deterministic canonical signing string covering ALL execution-relevant command fields."""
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
        "strategy_version",
        "signal_id",
        "volume",
        "stop_loss",
        "take_profit",
        "position_ticket",
        "position_identifier",
        "max_deviation_points",
        "signal_reference_price",
        "max_price_drift_price",
        "max_spread_price",
        "max_planned_risk_usd",
        "cost_buffer_per_lot_usd",
        "comment",
        "issued_at_utc",
        "expires_at_utc",
    )
    parts: list[str] = []
    for k in keys:
        val = payload.get(k)
        _assert_safe_canonical_value(k, val)
        if val is None:
            parts.append(f"{k}=")
        elif isinstance(val, float):
            parts.append(f"{k}={val:.6f}")
        else:
            parts.append(f"{k}={val}")
    return "|".join(parts)


def canonical_grant_signing_string(payload: dict[str, Any]) -> str:
    """Deterministic canonical signing string for EA-enforced `state/active_grant.txt` (includes ea_boot_id!)."""
    keys = (
        "protocol_version",
        "grant_id",
        "session_id",
        "ea_boot_id",
        "account_fingerprint",
        "terminal_identity",
        "authorized_symbol",
        "strategy_version",
        "strategy_fingerprint",
        "risk_config_fingerprint",
        "max_positions",
        "max_entries",
        "max_volume_lots",
        "permitted_actions_csv",
        "status",
        "issued_at_utc",
        "expires_at_utc",
    )
    parts: list[str] = []
    for k in keys:
        val = payload.get(k)
        _assert_safe_canonical_value(k, val)
        if val is None:
            parts.append(f"{k}=")
        elif isinstance(val, float):
            parts.append(f"{k}={val:.6f}")
        else:
            parts.append(f"{k}={val}")
    return "|".join(parts)


def _hmac_hex(message: str, secret: str) -> str:
    if not secret or len(secret.strip()) < 32:
        raise ValueError("Bridge signing secret must be at least 32 characters.")
    return hmac.new(secret.strip().encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def sign_command_payload(payload: dict[str, Any], secret: str) -> str:
    return _hmac_hex(canonical_signing_string(payload), secret)


def verify_command_signature(payload: dict[str, Any], signature: str, secret: str) -> bool:
    if not signature or not secret or len(secret.strip()) < 32:
        return False
    expected = sign_command_payload(payload, secret)
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


def sign_grant_payload(payload: dict[str, Any], secret: str) -> str:
    return _hmac_hex(canonical_grant_signing_string(payload), secret)


def verify_grant_signature(payload: dict[str, Any], signature: str, secret: str) -> bool:
    if not signature or not secret or len(secret.strip()) < 32:
        return False
    expected = sign_grant_payload(payload, secret)
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


def sign_handshake_payload(payload: dict[str, Any], secret: str) -> str:
    return _hmac_hex(canonical_handshake_signing_string(payload), secret)


def verify_handshake_signature(payload: dict[str, Any], signature: str, secret: str) -> bool:
    if not signature or not secret or len(secret.strip()) < 32:
        return False
    expected = sign_handshake_payload(payload, secret)
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


def sign_handshake_ack_payload(payload: dict[str, Any], secret: str) -> str:
    return _hmac_hex(canonical_handshake_ack_signing_string(payload), secret)


def verify_handshake_ack_signature(payload: dict[str, Any], signature: str, secret: str) -> bool:
    if not signature or not secret or len(secret.strip()) < 32:
        return False
    expected = sign_handshake_ack_payload(payload, secret)
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


class DiagnosticHandshakeEnvelope(BaseModel):
    """Dedicated authenticated non-trading IPC handshake (structurally incapable of trading).

    Contains ZERO trading fields (no action, symbol, volume, SL, TP, grant, or magic).
    Bound to fresh nonce, live `expected_ea_boot_id`, short expiration, and HMAC-SHA256.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    protocol_version: Literal["confluence-mt5-bridge-v1.9.2b"] = BRIDGE_PROTOCOL_VERSION
    message_type: Literal["non_trading_ipc_handshake"] = CANONICAL_HANDSHAKE_MESSAGE_TYPE
    handshake_id: str = Field(min_length=8, max_length=64)
    nonce: str = Field(min_length=16, max_length=128)
    expected_ea_boot_id: str = Field(min_length=4, max_length=96)
    run_sandbox_probe: bool = False
    include_history_audit: bool = False
    issued_at_utc: str
    expires_at_utc: str
    hmac_sha256: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def validate_handshake_envelope(self) -> "DiagnosticHandshakeEnvelope":
        for fname in ("handshake_id", "nonce", "expected_ea_boot_id", "issued_at_utc", "expires_at_utc"):
            _assert_safe_canonical_value(fname, getattr(self, fname))
        issued = datetime.fromisoformat(self.issued_at_utc)
        expires = datetime.fromisoformat(self.expires_at_utc)
        if issued.tzinfo is None or expires.tzinfo is None:
            raise ValueError("Handshake timestamps must be timezone-aware UTC ISO-8601.")
        if expires <= issued:
            raise ValueError("expires_at_utc must be strictly after issued_at_utc.")
        return self

    def verify_hmac(self, secret: str) -> bool:
        return verify_handshake_signature(self.model_dump(), self.hmac_sha256, secret)

    def to_pipe_record(self) -> str:
        data = self.model_dump()
        lines: list[str] = []
        for k, v in data.items():
            if isinstance(v, bool):
                lines.append(f"{k}={'true' if v else 'false'}")
            elif v is None:
                lines.append(f"{k}=")
            else:
                lines.append(f"{k}={v}")
        return "\n".join(lines) + "\n"


def build_signed_handshake(
    *,
    expected_ea_boot_id: str,
    secret: str,
    handshake_id: str | None = None,
    nonce: str | None = None,
    run_sandbox_probe: bool = False,
    include_history_audit: bool = False,
    ttl_seconds: int = 20,
    now_utc: datetime | None = None,
) -> DiagnosticHandshakeEnvelope:
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    exp = now + timedelta(seconds=max(5, min(60, int(ttl_seconds))))
    base = {
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "message_type": CANONICAL_HANDSHAKE_MESSAGE_TYPE,
        "handshake_id": handshake_id or f"hs-{secrets.token_hex(6)}",
        "nonce": nonce or secrets.token_hex(16),
        "expected_ea_boot_id": expected_ea_boot_id.strip(),
        "run_sandbox_probe": bool(run_sandbox_probe),
        "include_history_audit": bool(include_history_audit),
        "issued_at_utc": now.isoformat(),
        "expires_at_utc": exp.isoformat(),
    }
    sig = sign_handshake_payload(base, secret)
    return DiagnosticHandshakeEnvelope(**base, hmac_sha256=sig)


HandshakeAckStatus = Literal[
    "handshake_ok",
    "protocol_rejected",
    "auth_rejected",
    "boot_id_rejected",
    "expired_rejected",
    "replay_rejected",
    "malformed_rejected",
    "secret_unloaded_rejected",
]


class DiagnosticHandshakeAck(BaseModel):
    """Mutually authenticated non-trading ACK written by the EA to `outbox/<id>.handshake.ack.json`."""

    model_config = ConfigDict(frozen=True, extra="ignore", allow_inf_nan=False)

    protocol_version: str
    message_type: Literal["non_trading_ipc_handshake_ack"] = CANONICAL_HANDSHAKE_ACK_MESSAGE_TYPE
    handshake_id: str
    nonce: str
    ea_boot_id: str
    ea_version: str
    status: HandshakeAckStatus
    error_code: int = 0
    message: str = ""
    bridge_secret_loaded: bool = False
    broker_order_api_called: Literal[False] = False
    responded_at_utc: str
    hmac_sha256: str = ""
    sandbox_probe: dict[str, Any] | None = None
    history_audit: dict[str, Any] | None = None

    def verify_hmac(self, secret: str) -> bool:
        return verify_handshake_ack_signature(self.model_dump(), self.hmac_sha256, secret)


class BridgeCommandEnvelope(BaseModel):
    """Signed local IPC command sent from Python DemoExecutionGateway to MQL5 EA."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    protocol_version: Literal["confluence-mt5-bridge-v1.9.2b"] = BRIDGE_PROTOCOL_VERSION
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
    signal_id: str = Field(default="", max_length=128)
    volume: float = Field(default=0.0, ge=0.0, le=100.0)
    stop_loss: float = Field(default=0.0, ge=0.0)
    take_profit: float = Field(default=0.0, ge=0.0)
    position_ticket: int = Field(default=0, ge=0)
    position_identifier: int = Field(default=0, ge=0)
    max_deviation_points: int = Field(default=20, ge=1, le=200)
    signal_reference_price: float = Field(default=0.0, ge=0.0)
    max_price_drift_price: float = Field(default=0.0, ge=0.0)
    max_spread_price: float = Field(default=0.0, ge=0.0)
    max_planned_risk_usd: float = Field(default=0.0, ge=0.0)
    cost_buffer_per_lot_usd: float = Field(default=0.0, ge=0.0)
    comment: str = Field(default="", max_length=31)
    issued_at_utc: str
    expires_at_utc: str
    hmac_sha256: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def validate_envelope_integrity(self) -> "BridgeCommandEnvelope":
        if self.max_price_drift_price > 0.0 and self.signal_reference_price <= 0.0:
            raise ValueError("signal_reference_price must be > 0 whenever max_price_drift_price > 0.")
        for fname in (
            "command_id",
            "intent_id",
            "session_id",
            "grant_id",
            "symbol",
            "strategy_version",
            "signal_id",
            "comment",
            "issued_at_utc",
            "expires_at_utc",
        ):
            _assert_safe_canonical_value(fname, getattr(self, fname))
        issued = datetime.fromisoformat(self.issued_at_utc)
        expires = datetime.fromisoformat(self.expires_at_utc)
        if issued.tzinfo is None or expires.tzinfo is None:
            raise ValueError("Command timestamps must be timezone-aware UTC ISO-8601.")
        if expires <= issued:
            raise ValueError("expires_at_utc must be strictly after issued_at_utc.")
        return self

    def is_expired(self, now_utc: datetime | None = None) -> bool:
        ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        exp = datetime.fromisoformat(self.expires_at_utc).astimezone(timezone.utc)
        return ref >= exp

    def verify_hmac(self, secret: str) -> bool:
        return verify_command_signature(self.model_dump(), self.hmac_sha256, secret)

    def to_pipe_record(self) -> str:
        data = self.model_dump()
        lines: list[str] = []
        for k, v in data.items():
            if v is None:
                lines.append(f"{k}=")
            elif isinstance(v, float):
                lines.append(f"{k}={v:.6f}")
            else:
                lines.append(f"{k}={v}")
        return "\n".join(lines) + "\n"


def parse_pipe_record_strict(text: str) -> dict[str, str]:
    """Parse key=value command/grant text strictly, rejecting malformed lines or duplicate keys."""
    parsed: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip("\r")
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"Malformed IPC line without '=': {line!r}")
        key, val = line.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError("Empty key in IPC message.")
        if key in parsed:
            raise ValueError(f"Duplicate/ambiguous key [{key}] rejected.")
        parsed[key] = val
    return parsed


class SignedGrantEnvelope(BaseModel):
    """HMAC-SHA256 signed grant synced to MQL5 EA `state/active_grant.txt` (bound to ea_boot_id!)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    protocol_version: Literal["confluence-mt5-bridge-v1.9.2b"] = BRIDGE_PROTOCOL_VERSION
    grant_id: str = Field(min_length=4, max_length=64)
    session_id: str = Field(min_length=4, max_length=64)
    ea_boot_id: str = Field(min_length=4, max_length=96)
    account_fingerprint: str = Field(min_length=64, max_length=64)
    terminal_identity: str = Field(min_length=1, max_length=256)
    authorized_symbol: str = Field(min_length=3, max_length=32)
    strategy_version: str = Field(min_length=1, max_length=128)
    strategy_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config_fingerprint: str = Field(min_length=64, max_length=64)
    max_positions: int = Field(ge=1, le=5)
    max_entries: int = Field(ge=1, le=100)
    max_volume_lots: float = Field(default=100.0, gt=0.0, le=100.0)
    permitted_actions_csv: str = Field(min_length=3, max_length=256)
    status: Literal["active", "revoked", "expired", "completed"]
    issued_at_utc: str
    expires_at_utc: str
    hmac_sha256: str = Field(min_length=64, max_length=64)

    def verify_hmac(self, secret: str) -> bool:
        return verify_grant_signature(self.model_dump(), self.hmac_sha256, secret)

    def to_pipe_record(self) -> str:
        data = self.model_dump()
        lines: list[str] = []
        for k, v in data.items():
            if v is None:
                lines.append(f"{k}=")
            elif isinstance(v, float):
                lines.append(f"{k}={v:.6f}")
            else:
                lines.append(f"{k}={v}")
        return "\n".join(lines) + "\n"


def build_signed_grant_envelope(
    *,
    grant_id: str,
    session_id: str,
    ea_boot_id: str,
    account_fingerprint: str,
    terminal_identity: str,
    authorized_symbol: str,
    strategy_version: str,
    strategy_fingerprint: str,
    risk_config_fingerprint: str,
    max_positions: int,
    max_entries: int,
    max_volume_lots: float = 100.0,
    permitted_actions: list[str],
    status: Literal["active", "revoked", "expired", "completed"],
    issued_at_utc: str,
    expires_at_utc: str,
    secret: str,
) -> SignedGrantEnvelope:
    base = {
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "grant_id": grant_id,
        "session_id": session_id,
        "ea_boot_id": ea_boot_id,
        "account_fingerprint": account_fingerprint,
        "terminal_identity": terminal_identity,
        "authorized_symbol": authorized_symbol.upper().strip(),
        "strategy_version": strategy_version,
        "strategy_fingerprint": strategy_fingerprint,
        "risk_config_fingerprint": risk_config_fingerprint,
        "max_positions": int(max_positions),
        "max_entries": int(max_entries),
        "max_volume_lots": round(float(max_volume_lots), 6),
        "permitted_actions_csv": ",".join(sorted(set(permitted_actions))),
        "status": status,
        "issued_at_utc": issued_at_utc,
        "expires_at_utc": expires_at_utc,
    }
    sig = sign_grant_payload(base, secret)
    return SignedGrantEnvelope(**base, hmac_sha256=sig)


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
    position_identifier: int = 0,
    max_deviation_points: int = 20,
    signal_reference_price: float = 0.0,
    max_price_drift_price: float = 0.0,
    max_spread_price: float = 0.0,
    max_planned_risk_usd: float = 0.0,
    cost_buffer_per_lot_usd: float = 0.0,
    comment: str | None = None,
    ttl_seconds: int = 30,
    now_utc: datetime | None = None,
) -> BridgeCommandEnvelope:
    if action in ("market_buy", "market_sell"):
        if volume <= 0:
            raise ValueError("Market entry requires positive volume.")
        if stop_loss <= 0:
            raise ValueError("Mandatory protective stop_loss required for every demo market entry.")
    if max_price_drift_price > 0.0 and signal_reference_price <= 0.0:
        raise ValueError("signal_reference_price must be > 0 whenever max_price_drift_price > 0.")
    if ttl_seconds < 5 or ttl_seconds > 120:
        raise ValueError("Command TTL must be between 5s and 120s.")

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    exp = now + timedelta(seconds=ttl_seconds)
    safe_comment = (comment if comment is not None else f"CAI:{intent_id[:16]}")[:31]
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
        "signal_id": signal_id or "",
        "volume": round(float(volume), 6),
        "stop_loss": round(float(stop_loss), 6),
        "take_profit": round(float(take_profit), 6),
        "position_ticket": int(position_ticket),
        "position_identifier": int(position_identifier),
        "max_deviation_points": int(max_deviation_points),
        "signal_reference_price": round(float(signal_reference_price), 6),
        "max_price_drift_price": round(float(max_price_drift_price), 6),
        "max_spread_price": round(float(max_spread_price), 6),
        "max_planned_risk_usd": round(float(max_planned_risk_usd), 6),
        "cost_buffer_per_lot_usd": round(float(cost_buffer_per_lot_usd), 6),
        "comment": safe_comment,
        "issued_at_utc": now.isoformat(),
        "expires_at_utc": exp.isoformat(),
    }
    sig = sign_command_payload(base, secret)
    return BridgeCommandEnvelope(**base, hmac_sha256=sig)


class BridgeAck(BaseModel):
    """Transaction acknowledgement distinguishing all 5 MT5 broker IDs independently."""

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
    position_identifier: int | None = None
    deal_position_id: int | None = None
    executed_price: float | None = None
    executed_volume: float | None = None
    requested_volume: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    commission: float | None = None
    swap: float | None = None
    fee: float | None = None
    account_trade_mode: str = "UNKNOWN"
    account_fingerprint: str = ""
    received_at_utc: str
    preflight_only: bool = False


class BridgeHeartbeat(BaseModel):
    """Periodic EA heartbeat carrying ea_boot_id, single-instance lock, distinct IDs, orders & deals."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    protocol_version: str = BRIDGE_PROTOCOL_VERSION
    ea_name: str = "ConfluenceAI_ExecutionBridge"
    ea_version: str = "1.9.2"
    ea_boot_id: str = ""
    ea_chart_id: int = 0
    single_instance_locked: bool = False
    storage_fail_closed: bool = False
    trade_exemode: str | None = None
    heartbeat_seq: int = Field(default=0, ge=0)
    session_id: str = ""
    active_grant_id: str = ""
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
    quote_time_msc: int | None = None
    quote_time_utc: str | None = None
    server_time_epoch: int | None = None
    gmt_time_epoch: int | None = None
    quote_age_server_sec: int | None = None
    open_positions: list[dict[str, Any]] = Field(default_factory=list)
    pending_orders: list[dict[str, Any]] = Field(default_factory=list)
    recent_deals: list[dict[str, Any]] = Field(default_factory=list)
    emergency_stop_active: bool = False
    uncertain_quarantine_active: bool = False
    bridge_secret_loaded: bool = False
    ipc_handshake_verified: bool = False
    ipc_last_error_code: int = 0
    ipc_last_successful_handshake_utc: str | None = None

    def age_seconds(self, now_utc: datetime | None = None) -> float:
        ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        hb = datetime.fromisoformat(self.heartbeat_utc).astimezone(timezone.utc)
        return (ref - hb).total_seconds()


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
        self._last_seen_seq: int = -1

    def _atomic_write_text(self, target: Path, content: str) -> Path:
        tmp = target.parent / f".{target.name}.tmp"
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(target)
        return target

    def write_command(self, env: BridgeCommandEnvelope) -> Path:
        """Atomically publish signed command using MT5-sandbox-safe `.cmd.txt` extension."""
        target = self.inbox / f"{env.command_id}{CANONICAL_COMMAND_EXTENSION}"
        return self._atomic_write_text(target, env.to_pipe_record())

    def write_handshake(self, env: DiagnosticHandshakeEnvelope) -> Path:
        """Atomically publish signed non-trading diagnostic handshake to `inbox/<id>.cmd.txt`."""
        target = self.inbox / f"{env.handshake_id}{CANONICAL_COMMAND_EXTENSION}"
        return self._atomic_write_text(target, env.to_pipe_record())

    def read_handshake_ack(self, handshake_id: str) -> DiagnosticHandshakeAck | None:
        ack_path = self.outbox / f"{handshake_id}.handshake.ack.json"
        if not ack_path.exists():
            return None
        raw = json.loads(ack_path.read_text(encoding="utf-8"))
        return DiagnosticHandshakeAck(**raw)

    def run_authenticated_handshake(
        self,
        *,
        secret: str,
        expected_ea_boot_id: str | None = None,
        run_sandbox_probe: bool = False,
        include_history_audit: bool = False,
        timeout_seconds: float = 8.0,
        poll_interval: float = 0.2,
    ) -> dict[str, Any]:
        """Execute ONE mutually authenticated non-trading IPC handshake against live/mock EA.

        NEVER invokes broker order APIs, NEVER creates execution grants, NEVER requires Algo Trading ON.
        """
        t0 = time.monotonic()
        hb = self.read_heartbeat(max_age_seconds=15.0)
        if hb is None:
            return {
                "ok": False,
                "status": "heartbeat_missing",
                "reason": "No fresh EA heartbeat available for boot-bound handshake.",
                "broker_order_api_called": False,
            }
        boot_id = (expected_ea_boot_id or hb.ea_boot_id or "").strip()
        if not boot_id:
            return {
                "ok": False,
                "status": "boot_id_missing",
                "reason": "EA heartbeat missing ea_boot_id.",
                "broker_order_api_called": False,
            }
        env = build_signed_handshake(
            expected_ea_boot_id=boot_id,
            secret=secret,
            run_sandbox_probe=run_sandbox_probe,
            include_history_audit=include_history_audit,
        )
        published_path = self.write_handshake(env)
        deadline = time.monotonic() + max(1.0, float(timeout_seconds))
        ack: DiagnosticHandshakeAck | None = None
        while time.monotonic() < deadline:
            try:
                ack = self.read_handshake_ack(env.handshake_id)
            except Exception as exc:
                return {
                    "ok": False,
                    "status": "ack_parse_failed",
                    "handshake_id": env.handshake_id,
                    "reason": f"Malformed handshake ACK: {exc}",
                    "broker_order_api_called": False,
                }
            if ack is not None:
                break
            time.sleep(max(0.05, float(poll_interval)))

        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if ack is None:
            return {
                "ok": False,
                "status": "handshake_timeout",
                "handshake_id": env.handshake_id,
                "file_still_in_inbox": published_path.is_file(),
                "latency_ms": latency_ms,
                "reason": "Timed out awaiting EA handshake ACK.",
                "broker_order_api_called": False,
            }

        ack_hmac_valid = ack.verify_hmac(secret)
        protocol_ok = ack.protocol_version == BRIDGE_PROTOCOL_VERSION
        nonce_ok = ack.nonce == env.nonce
        boot_ok = ack.ea_boot_id == boot_id
        consumed_from_inbox = not published_path.is_file()
        verified = (
            ack.status == "handshake_ok"
            and ack_hmac_valid
            and protocol_ok
            and nonce_ok
            and boot_ok
            and ack.bridge_secret_loaded
            and ack.broker_order_api_called is False
        )
        return {
            "ok": verified,
            "status": ack.status if verified else f"verification_failed:{ack.status}",
            "handshake_id": env.handshake_id,
            "ea_boot_id": ack.ea_boot_id,
            "ea_version": ack.ea_version,
            "protocol_version": ack.protocol_version,
            "protocol_compatible": protocol_ok,
            "ack_hmac_valid": ack_hmac_valid,
            "nonce_matched": nonce_ok,
            "boot_id_matched": boot_ok,
            "bridge_secret_loaded": ack.bridge_secret_loaded,
            "consumed_from_inbox": consumed_from_inbox,
            "error_code": ack.error_code,
            "message": ack.message,
            "responded_at_utc": ack.responded_at_utc,
            "latency_ms": latency_ms,
            "broker_order_api_called": False,
            "sandbox_probe": ack.sandbox_probe,
            "history_audit": ack.history_audit,
        }

    def write_signed_grant(self, grant_env: SignedGrantEnvelope) -> Path:
        target = self.state / "active_grant.txt"
        return self._atomic_write_text(target, grant_env.to_pipe_record())

    def read_ack(self, command_id: str) -> BridgeAck | None:
        ack_path = self.outbox / f"{command_id}.ack.json"
        if not ack_path.exists():
            return None
        raw = json.loads(ack_path.read_text(encoding="utf-8"))
        return BridgeAck(**raw)

    def read_heartbeat(self, *, max_age_seconds: float | None = None, require_monotonic_seq: bool = False) -> BridgeHeartbeat | None:
        hb_path = self.state / "heartbeat.json"
        if not hb_path.exists():
            return None
        raw = json.loads(hb_path.read_text(encoding="utf-8"))
        hb = BridgeHeartbeat(**raw)
        if hb.protocol_version != BRIDGE_PROTOCOL_VERSION:
            raise ValueError(
                f"Heartbeat protocol version mismatch: expected {BRIDGE_PROTOCOL_VERSION}, got {hb.protocol_version}."
            )
        if max_age_seconds is not None:
            age = hb.age_seconds()
            if age < -5.0 or age > max_age_seconds:
                raise ValueError(f"Stale or future-skewed EA heartbeat ({age:.2f}s > {max_age_seconds}s).")
        if require_monotonic_seq and hb.heartbeat_seq <= self._last_seen_seq:
            raise ValueError(
                f"Non-monotonic heartbeat sequence detected (seq={hb.heartbeat_seq} <= last={self._last_seen_seq})."
            )
        if hb.heartbeat_seq > self._last_seen_seq:
            self._last_seen_seq = hb.heartbeat_seq
        return hb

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
