"""MT5 Account Awareness, Identity Verification, Account Switching & Equity Allocation (Phase 3).

NON-NEGOTIABLE RULES:
- Never infer demo status from account/server names containing the word "demo".
- Always verify official MT5 `ACCOUNT_TRADE_MODE` (`0=DEMO`, `1=CONTEST`, `2=REAL`).
- Never request, accept, log, or persist MT5 passwords.
- Mask account login identifiers in frontend views, audit logs, and external prompts.
- On account/server/terminal change or non-demo detection: immediately revoke grants,
  block new intents, cancel queued undispatched intents, switch to read-only, and require
  fresh authorization.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AccountTradeMode(str, Enum):
    """Official MetaTrader 5 ACCOUNT_TRADE_MODE values."""

    DEMO = "DEMO"
    CONTEST = "CONTEST"
    REAL = "REAL"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_mt5_int(cls, raw: int | None) -> "AccountTradeMode":
        # Official MQL5 enum ENUM_ACCOUNT_TRADE_MODE:
        # ACCOUNT_TRADE_MODE_DEMO = 0, ACCOUNT_TRADE_MODE_CONTEST = 1, ACCOUNT_TRADE_MODE_REAL = 2
        if raw == 0:
            return cls.DEMO
        if raw == 1:
            return cls.CONTEST
        if raw == 2:
            return cls.REAL
        return cls.UNKNOWN


class AccountMarginMode(str, Enum):
    """Official MetaTrader 5 ACCOUNT_MARGIN_MODE values."""

    RETAIL_NETTING = "RETAIL_NETTING"
    EXCHANGE = "EXCHANGE"
    RETAIL_HEDGING = "RETAIL_HEDGING"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_mt5_int(cls, raw: int | None) -> "AccountMarginMode":
        # ACCOUNT_MARGIN_MODE_RETAIL_NETTING = 0, EXCHANGE = 1, RETAIL_HEDGING = 2
        if raw == 0:
            return cls.RETAIL_NETTING
        if raw == 1:
            return cls.EXCHANGE
        if raw == 2:
            return cls.RETAIL_HEDGING
        return cls.UNKNOWN


def mask_login(login: int | str | None) -> str:
    """Return a non-reversible masked representation of an MT5 login ID."""
    if login is None:
        return "****"
    text = str(login).strip()
    if len(text) <= 2:
        return "*" * max(4, len(text))
    if len(text) <= 4:
        return "**" + text[-2:]
    return "*" * (len(text) - 4) + text[-4:]


def compute_account_fingerprint(
    *,
    login: int | str,
    server: str,
    trade_mode: AccountTradeMode,
    terminal_identity: str,
) -> str:
    """Compute a deterministic non-reversible SHA-256 account+terminal fingerprint."""
    canonical = json.dumps(
        {
            "login": str(login).strip(),
            "server": server.strip(),
            "trade_mode": trade_mode.value,
            "terminal_identity": terminal_identity.strip().lower(),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class MT5AccountSnapshot(BaseModel):
    """Immutable snapshot of connected MT5 account state (no raw passwords ever permitted)."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    masked_login: str = Field(min_length=2, max_length=32)
    account_fingerprint: str = Field(min_length=64, max_length=64)
    server: str = Field(min_length=1, max_length=128)
    terminal_identity: str = Field(min_length=1, max_length=256)
    trade_mode: AccountTradeMode
    margin_mode: AccountMarginMode = AccountMarginMode.UNKNOWN
    currency: str = Field(pattern="^[A-Z]{3}$")
    balance: float = Field(ge=0.0)
    equity: float = Field(ge=0.0)
    floating_pnl: float = 0.0
    credit: float = 0.0
    margin_used: float = Field(default=0.0, ge=0.0)
    free_margin: float = Field(default=0.0)
    margin_level: float | None = Field(default=None, ge=0.0)
    leverage: int = Field(ge=1, le=10000)
    trade_allowed: bool = False
    trade_expert_allowed: bool = False
    connected: bool = False
    snapshot_utc: str
    monotonic_ns: int = Field(ge=0)
    source: str = "mt5_bridge"

    @model_validator(mode="after")
    def validate_safety(self) -> "MT5AccountSnapshot":
        # Ensure snapshot_utc parses as timezone-aware ISO-8601
        dt = datetime.fromisoformat(self.snapshot_utc)
        if dt.tzinfo is None:
            raise ValueError("snapshot_utc must include explicit timezone information.")
        return self

    @property
    def is_authoritatively_demo(self) -> bool:
        """Authoritative check: ONLY official ENUM_ACCOUNT_TRADE_MODE_DEMO qualifies."""
        return (
            self.trade_mode is AccountTradeMode.DEMO
            and self.connected
            and bool(self.server.strip())
            and bool(self.terminal_identity.strip())
        )

    def age_seconds(self, now_utc: datetime | None = None) -> float:
        ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        snap = datetime.fromisoformat(self.snapshot_utc).astimezone(timezone.utc)
        return (ref - snap).total_seconds()

    def to_safe_public_dict(self) -> dict[str, Any]:
        """Safe serialization for UI, logs, and API responses (never contains raw login or secrets)."""
        return {
            "masked_login": self.masked_login,
            "account_fingerprint_short": self.account_fingerprint[:12],
            "account_fingerprint": self.account_fingerprint,
            "server": self.server,
            "terminal_identity": self.terminal_identity,
            "trade_mode": self.trade_mode.value,
            "is_authoritatively_demo": self.is_authoritatively_demo,
            "margin_mode": self.margin_mode.value,
            "currency": self.currency,
            "balance": round(self.balance, 2),
            "equity": round(self.equity, 2),
            "floating_pnl": round(self.floating_pnl, 2),
            "credit": round(self.credit, 2),
            "margin_used": round(self.margin_used, 2),
            "free_margin": round(self.free_margin, 2),
            "margin_level": round(self.margin_level, 2) if self.margin_level is not None else None,
            "leverage": self.leverage,
            "trade_allowed": self.trade_allowed,
            "trade_expert_allowed": self.trade_expert_allowed,
            "connected": self.connected,
            "snapshot_utc": self.snapshot_utc,
            "source": self.source,
        }


def snapshot_from_raw_account(
    *,
    login: int | str,
    server: str,
    trade_mode_int: int | None,
    margin_mode_int: int | None,
    currency: str,
    balance: float,
    equity: float,
    floating_pnl: float,
    credit: float,
    margin_used: float,
    free_margin: float,
    margin_level: float | None,
    leverage: int,
    trade_allowed: bool,
    trade_expert_allowed: bool,
    connected: bool,
    terminal_identity: str,
    snapshot_utc: str | None = None,
    monotonic_ns: int = 0,
    source: str = "mt5_bridge",
) -> MT5AccountSnapshot:
    """Construct a validated, login-masked MT5AccountSnapshot from raw terminal fields."""
    tm = AccountTradeMode.from_mt5_int(trade_mode_int)
    mm = AccountMarginMode.from_mt5_int(margin_mode_int)
    fp = compute_account_fingerprint(
        login=login,
        server=server,
        trade_mode=tm,
        terminal_identity=terminal_identity,
    )
    ml = None if (margin_level is None or not math.isfinite(margin_level) or margin_level < 0) else float(margin_level)
    return MT5AccountSnapshot(
        masked_login=mask_login(login),
        account_fingerprint=fp,
        server=server.strip(),
        terminal_identity=terminal_identity.strip(),
        trade_mode=tm,
        margin_mode=mm,
        currency=currency.upper().strip(),
        balance=float(balance),
        equity=float(equity),
        floating_pnl=float(floating_pnl),
        credit=float(credit),
        margin_used=max(0.0, float(margin_used)),
        free_margin=float(free_margin),
        margin_level=ml,
        leverage=max(1, int(leverage)),
        trade_allowed=bool(trade_allowed),
        trade_expert_allowed=bool(trade_expert_allowed),
        connected=bool(connected),
        snapshot_utc=snapshot_utc or datetime.now(timezone.utc).isoformat(),
        monotonic_ns=max(0, int(monotonic_ns)),
        source=source,
    )


class EquityAllocationSummary(BaseModel):
    """Phase 3.3 explicit separation of broker equity vs. approved strategy allocation."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    currency: str = Field(pattern="^[A-Z]{3}$")
    broker_account_equity: float = Field(ge=0.0)
    allocated_strategy_budget: float = Field(ge=0.0)
    effective_risk_capital: float = Field(ge=0.0)
    risk_per_trade_pct: float = Field(ge=0.0, le=1.0)
    aggregate_risk_cap_pct: float = Field(ge=0.0, le=1.0)
    planned_cash_risk_per_trade: float = Field(ge=0.0)
    current_total_open_risk: float = Field(ge=0.0)
    remaining_permitted_exposure: float = Field(ge=0.0)
    capped_by_allocation: bool = False


def compute_equity_allocation(
    *,
    broker_equity: float,
    allocated_strategy_budget: float,
    risk_per_trade_pct: float,
    aggregate_risk_cap_pct: float,
    current_total_open_risk: float = 0.0,
    currency: str = "USD",
) -> EquityAllocationSummary:
    """Compute approved risk capital without letting large demo balances auto-scale exposure."""
    if not all(
        math.isfinite(x)
        for x in (
            broker_equity,
            allocated_strategy_budget,
            risk_per_trade_pct,
            aggregate_risk_cap_pct,
            current_total_open_risk,
        )
    ):
        raise ValueError("Non-finite equity allocation inputs.")
    if broker_equity < 0 or allocated_strategy_budget < 0 or current_total_open_risk < 0:
        raise ValueError("Negative equity, allocation, or open risk is invalid.")
    if not (0.0 <= risk_per_trade_pct <= 1.0) or not (0.0 <= aggregate_risk_cap_pct <= 1.0):
        raise ValueError("Ordinary demo allocation limits cannot exceed 1.0%.")

    effective_capital = min(broker_equity, allocated_strategy_budget)
    max_aggregate_cash = effective_capital * (aggregate_risk_cap_pct / 100.0)
    remaining = max(0.0, max_aggregate_cash - current_total_open_risk)
    planned_per_trade = min(effective_capital * (risk_per_trade_pct / 100.0), remaining)
    return EquityAllocationSummary(
        currency=currency.upper().strip(),
        broker_account_equity=round(broker_equity, 2),
        allocated_strategy_budget=round(allocated_strategy_budget, 2),
        effective_risk_capital=round(effective_capital, 2),
        risk_per_trade_pct=risk_per_trade_pct,
        aggregate_risk_cap_pct=aggregate_risk_cap_pct,
        planned_cash_risk_per_trade=round(planned_per_trade, 4),
        current_total_open_risk=round(current_total_open_risk, 4),
        remaining_permitted_exposure=round(remaining, 4),
        capped_by_allocation=broker_equity > allocated_strategy_budget,
    )


@dataclass
class AccountSwitchEvent:
    occurred_at_utc: str
    previous_fingerprint: str | None
    previous_trade_mode: str | None
    new_fingerprint: str
    new_trade_mode: str
    new_server: str
    new_terminal_identity: str
    reason: str
    grants_revoked: int = 0
    queued_intents_cancelled: int = 0
    operator_warning: str = ""


@dataclass
class AccountIdentityMonitor:
    """Continuous Phase 3.2 account identity monitor with immediate fail-closed revocation."""

    last_snapshot: MT5AccountSnapshot | None = None
    switch_events: list[AccountSwitchEvent] = field(default_factory=list)
    active_operator_warning: str | None = None

    def observe(
        self,
        snapshot: MT5AccountSnapshot,
        *,
        on_revoke_grants: Callable[[str], int] | None = None,
        on_cancel_queued_intents: Callable[[str], int] | None = None,
        on_force_read_only: Callable[[str, bool], None] | None = None,
    ) -> dict[str, Any]:
        """Evaluate an updated MT5 account snapshot and enforce immediate isolation on changes."""
        prev = self.last_snapshot
        switched = prev is not None and (
            prev.account_fingerprint != snapshot.account_fingerprint
            or prev.server != snapshot.server
            or prev.terminal_identity != snapshot.terminal_identity
            or prev.trade_mode != snapshot.trade_mode
        )
        non_demo = not snapshot.is_authoritatively_demo
        triggered_revocation = False
        revoked_count = 0
        cancelled_count = 0
        warning = None

        if switched or non_demo:
            if non_demo and snapshot.trade_mode is AccountTradeMode.REAL:
                reason = "real_account_detected"
                warning = (
                    "REAL ACCOUNT DETECTED — All broker mutations blocked. Grants revoked. "
                    "Application forced into REAL ACCOUNT — READ ONLY mode."
                )
            elif non_demo and snapshot.trade_mode in (AccountTradeMode.CONTEST, AccountTradeMode.UNKNOWN):
                reason = f"non_demo_account_detected:{snapshot.trade_mode.value.lower()}"
                warning = (
                    f"NON-DEMO ACCOUNT ({snapshot.trade_mode.value}) DETECTED — Execution disabled "
                    "and switched to read-only mode."
                )
            elif not snapshot.connected:
                reason = "terminal_disconnected"
                warning = "MT5 terminal disconnected — Execution suspended and grants revoked."
            else:
                reason = "account_or_terminal_switched"
                warning = (
                    "MT5 account or terminal identity changed — Previous demo grants revoked and "
                    "queued undispatched intents cancelled. Fresh authorization required."
                )

            if on_revoke_grants is not None:
                revoked_count = int(on_revoke_grants(reason))
            if on_cancel_queued_intents is not None:
                cancelled_count = int(on_cancel_queued_intents(reason))
            if on_force_read_only is not None:
                on_force_read_only(reason, snapshot.trade_mode is AccountTradeMode.REAL)

            triggered_revocation = True
            self.active_operator_warning = warning
            self.switch_events.append(
                AccountSwitchEvent(
                    occurred_at_utc=datetime.now(timezone.utc).isoformat(),
                    previous_fingerprint=prev.account_fingerprint if prev else None,
                    previous_trade_mode=prev.trade_mode.value if prev else None,
                    new_fingerprint=snapshot.account_fingerprint,
                    new_trade_mode=snapshot.trade_mode.value,
                    new_server=snapshot.server,
                    new_terminal_identity=snapshot.terminal_identity,
                    reason=reason,
                    grants_revoked=revoked_count,
                    queued_intents_cancelled=cancelled_count,
                    operator_warning=warning,
                )
            )
        else:
            self.active_operator_warning = None

        self.last_snapshot = snapshot
        return {
            "account_switched": switched,
            "is_authoritatively_demo": snapshot.is_authoritatively_demo,
            "trade_mode": snapshot.trade_mode.value,
            "revocation_triggered": triggered_revocation,
            "grants_revoked": revoked_count,
            "queued_intents_cancelled": cancelled_count,
            "operator_warning": warning,
            "account_fingerprint": snapshot.account_fingerprint,
        }

    def assert_matches_authorized_demo(
        self,
        *,
        current_snapshot: MT5AccountSnapshot | None,
        expected_account_fingerprint: str,
        expected_terminal_identity: str,
        max_snapshot_age_seconds: float = 15.0,
        now_utc: datetime | None = None,
    ) -> None:
        """Revalidate live demo account identity immediately before any broker mutation."""
        if current_snapshot is None:
            raise PermissionError("No verified MT5 account snapshot available; blocking mutation.")
        if current_snapshot.trade_mode is AccountTradeMode.REAL:
            raise PermissionError("BLOCKED: Connected account is REAL. Real-money execution is prohibited.")
        if current_snapshot.trade_mode is not AccountTradeMode.DEMO:
            raise PermissionError(
                f"BLOCKED: Connected account trade_mode is {current_snapshot.trade_mode.value}, not DEMO."
            )
        if not current_snapshot.connected:
            raise PermissionError("BLOCKED: MT5 terminal is disconnected.")
        if current_snapshot.account_fingerprint != expected_account_fingerprint:
            raise PermissionError(
                "BLOCKED: Account fingerprint mismatch (account changed since authorization)."
            )
        if current_snapshot.terminal_identity.strip().lower() != expected_terminal_identity.strip().lower():
            raise PermissionError(
                "BLOCKED: Terminal identity mismatch (different MT5 terminal/session)."
            )
        age = current_snapshot.age_seconds(now_utc)
        if age < -5.0 or age > max_snapshot_age_seconds:
            raise PermissionError(
                f"BLOCKED: Account snapshot is stale or future-skewed ({age:.2f}s > {max_snapshot_age_seconds}s)."
            )
