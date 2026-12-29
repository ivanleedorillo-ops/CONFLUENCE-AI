"""Explicit V1.8 operating mode state machine and backend-derived status taxonomy.

Default mode after installation, restart, failure, or account change is ALWAYS non-executing.
Selected UI mode alone NEVER authorizes broker execution; every broker mutation requires an
independent `DemoSessionGrant` and live account/clock verification.
Real-money execution is permanently prohibited in V1.8.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class OperatingMode(str, Enum):
    """Exact Phase 1.2 operating modes."""

    HISTORICAL_RESEARCH = "HISTORICAL_RESEARCH"
    PAPER_SIMULATION = "PAPER_SIMULATION"
    MT5_OBSERVATION = "MT5_OBSERVATION"
    MT5_SHADOW = "MT5_SHADOW"
    MT5_DEMO = "MT5_DEMO"
    REAL_ACCOUNT_READ_ONLY = "REAL_ACCOUNT_READ_ONLY"

    @property
    def allows_broker_mutations(self) -> bool:
        """Only MT5_DEMO can even request broker mutation evaluation (still requires grant)."""
        return self is OperatingMode.MT5_DEMO


class EngineALifecycleState(str, Enum):
    """V1.9.3 explicit 11-state Engine A supervisor lifecycle mapped cleanly onto OperatingMode."""

    STOPPED = "STOPPED"
    STARTING = "STARTING"
    OBSERVING = "OBSERVING"
    FEED_QUARANTINED = "FEED_QUARANTINED"
    AWAITING_AUTHORIZATION = "AWAITING_AUTHORIZATION"
    DEMO_SESSION_ACTIVE = "DEMO_SESSION_ACTIVE"
    POSITION_SUPERVISION = "POSITION_SUPERVISION"
    MANUAL_OVERRIDE = "MANUAL_OVERRIDE"
    EXECUTION_HALTED = "EXECUTION_HALTED"
    UNCERTAIN_QUARANTINE = "UNCERTAIN_QUARANTINE"
    RECOVERING = "RECOVERING"


LIFECYCLE_TO_OPERATING_MODE: dict[EngineALifecycleState, OperatingMode] = {
    EngineALifecycleState.STOPPED: OperatingMode.HISTORICAL_RESEARCH,
    EngineALifecycleState.STARTING: OperatingMode.HISTORICAL_RESEARCH,
    EngineALifecycleState.OBSERVING: OperatingMode.MT5_OBSERVATION,
    EngineALifecycleState.FEED_QUARANTINED: OperatingMode.HISTORICAL_RESEARCH,
    EngineALifecycleState.AWAITING_AUTHORIZATION: OperatingMode.MT5_OBSERVATION,
    EngineALifecycleState.DEMO_SESSION_ACTIVE: OperatingMode.MT5_DEMO,
    EngineALifecycleState.POSITION_SUPERVISION: OperatingMode.MT5_OBSERVATION,
    EngineALifecycleState.MANUAL_OVERRIDE: OperatingMode.MT5_OBSERVATION,
    EngineALifecycleState.EXECUTION_HALTED: OperatingMode.HISTORICAL_RESEARCH,
    EngineALifecycleState.UNCERTAIN_QUARANTINE: OperatingMode.HISTORICAL_RESEARCH,
    EngineALifecycleState.RECOVERING: OperatingMode.HISTORICAL_RESEARCH,
}


def derive_engine_a_lifecycle_state(
    *,
    running: bool,
    starting: bool = False,
    operating_mode: OperatingMode = OperatingMode.HISTORICAL_RESEARCH,
    emergency_stopped: bool = False,
    uncertain_quarantine: bool = False,
    feed_quarantined: bool = False,
    recovering: bool = False,
    manual_override_active: bool = False,
    open_positions_count: int = 0,
    active_demo_grant: bool = False,
    demo_session_active: bool = False,
) -> EngineALifecycleState:
    """Deterministically project authoritative runtime facts to the single V1.9.3 Engine A lifecycle."""
    if not running:
        return EngineALifecycleState.STOPPED
    if starting:
        return EngineALifecycleState.STARTING
    if emergency_stopped:
        return EngineALifecycleState.EXECUTION_HALTED
    if uncertain_quarantine:
        return EngineALifecycleState.UNCERTAIN_QUARANTINE
    if manual_override_active and open_positions_count > 0:
        return EngineALifecycleState.MANUAL_OVERRIDE
    if recovering:
        return EngineALifecycleState.RECOVERING
    if feed_quarantined:
        return EngineALifecycleState.FEED_QUARANTINED
    if demo_session_active and active_demo_grant and operating_mode is OperatingMode.MT5_DEMO:
        return EngineALifecycleState.DEMO_SESSION_ACTIVE
    if open_positions_count > 0:
        return EngineALifecycleState.POSITION_SUPERVISION
    if operating_mode in (OperatingMode.MT5_OBSERVATION, OperatingMode.MT5_SHADOW):
        return EngineALifecycleState.OBSERVING
    return EngineALifecycleState.AWAITING_AUTHORIZATION


class ExecutionRecordClass(str, Enum):
    """Strict separation between simulation, shadow, paper, and native demo records."""

    HISTORICAL_SIMULATION = "historical_simulation"
    SHADOW_SIGNAL = "shadow_signal"
    PAPER_SIMULATION = "paper_simulation"
    NATIVE_DEMO_FILL = "native_demo_fill"


class SystemStatusBadge(str, Enum):
    """Exact Phase 12.3 backend-derived status indicators."""

    DEMO_EXECUTION_DISABLED = "DEMO — EXECUTION DISABLED"
    DEMO_AUTHORIZED = "DEMO — AUTHORIZED"
    REAL_ACCOUNT_READ_ONLY = "REAL ACCOUNT — READ ONLY"
    FEED_QUARANTINED = "FEED QUARANTINED"
    MARKET_CLOSED = "MARKET CLOSED"
    DISCONNECTED = "DISCONNECTED"
    EMERGENCY_STOPPED = "EMERGENCY STOPPED"
    AWAITING_STRATEGY_VALIDATION = "AWAITING STRATEGY VALIDATION"


NON_EXECUTING_MODES: frozenset[OperatingMode] = frozenset(
    {
        OperatingMode.HISTORICAL_RESEARCH,
        OperatingMode.PAPER_SIMULATION,
        OperatingMode.MT5_OBSERVATION,
        OperatingMode.MT5_SHADOW,
        OperatingMode.REAL_ACCOUNT_READ_ONLY,
    }
)


@dataclass
class ModeTransition:
    from_mode: OperatingMode
    to_mode: OperatingMode
    reason: str
    occurred_at_utc: str
    actor: str = "system"
    grant_id: str | None = None


@dataclass
class OperatingModeMachine:
    """Authoritative runtime mode machine that always fails closed to non-executing."""

    current_mode: OperatingMode = OperatingMode.HISTORICAL_RESEARCH
    history: list[ModeTransition] = field(default_factory=list)

    def transition(
        self,
        target: OperatingMode,
        *,
        reason: str,
        actor: str = "operator",
        is_verified_demo_account: bool = False,
        has_valid_demo_grant: bool = False,
        clock_verified: bool = False,
        emergency_stopped: bool = False,
        grant_id: str | None = None,
    ) -> OperatingMode:
        """Transition operating mode with hard safety enforcement.

        UI selection of MT5_DEMO is rejected unless an independent demo grant,
        authoritative demo account, verified clock, and clear emergency state all hold.
        """
        if not reason or not reason.strip():
            raise ValueError("Mode transition requires a non-empty audit reason.")

        if target is OperatingMode.MT5_DEMO:
            if emergency_stopped:
                raise PermissionError("Cannot enter MT5_DEMO while emergency stop is active.")
            if not is_verified_demo_account:
                raise PermissionError(
                    "Cannot enter MT5_DEMO without an authoritatively verified MT5 demo account."
                )
            if not has_valid_demo_grant or not grant_id:
                raise PermissionError(
                    "UI mode selection cannot authorize MT5_DEMO; an active DemoSessionGrant is required."
                )
            if not clock_verified:
                raise PermissionError(
                    "Cannot enter MT5_DEMO while market clock integrity is unverified or quarantined."
                )

        prev = self.current_mode
        self.current_mode = target
        self.history.append(
            ModeTransition(
                from_mode=prev,
                to_mode=target,
                reason=reason.strip(),
                occurred_at_utc=datetime.now(timezone.utc).isoformat(),
                actor=actor,
                grant_id=grant_id if target is OperatingMode.MT5_DEMO else None,
            )
        )
        return self.current_mode

    def fail_closed(
        self,
        *,
        reason: str,
        real_account_detected: bool = False,
        actor: str = "safety_guard",
    ) -> OperatingMode:
        """Force immediate transition into a safe non-executing mode."""
        target = (
            OperatingMode.REAL_ACCOUNT_READ_ONLY
            if real_account_detected
            else OperatingMode.HISTORICAL_RESEARCH
        )
        prev = self.current_mode
        self.current_mode = target
        self.history.append(
            ModeTransition(
                from_mode=prev,
                to_mode=target,
                reason=reason.strip() or "fail_closed",
                occurred_at_utc=datetime.now(timezone.utc).isoformat(),
                actor=actor,
                grant_id=None,
            )
        )
        return self.current_mode

    def reset_on_restart(self, reason: str = "process_restart_default_non_executing") -> OperatingMode:
        """Guarantee non-executing default after process start or crash recovery."""
        return self.fail_closed(reason=reason, real_account_detected=False, actor="startup")


def derive_status_badge(
    *,
    emergency_stopped: bool,
    connected: bool,
    account_trade_mode: str | None,
    feed_quarantined: bool,
    market_closed: bool,
    strategy_validated: bool,
    demo_grant_active: bool,
    operating_mode: OperatingMode,
) -> SystemStatusBadge:
    """Derive the exact Phase 12.3 UI status badge strictly from authoritative backend state."""
    if emergency_stopped:
        return SystemStatusBadge.EMERGENCY_STOPPED
    if account_trade_mode in ("REAL", "CONTEST", "UNKNOWN"):
        return SystemStatusBadge.REAL_ACCOUNT_READ_ONLY
    if not connected:
        return SystemStatusBadge.DISCONNECTED
    if feed_quarantined:
        return SystemStatusBadge.FEED_QUARANTINED
    if market_closed:
        return SystemStatusBadge.MARKET_CLOSED
    if (
        operating_mode is OperatingMode.MT5_DEMO
        and account_trade_mode == "DEMO"
        and demo_grant_active
        and strategy_validated
    ):
        return SystemStatusBadge.DEMO_AUTHORIZED
    if not strategy_validated:
        return SystemStatusBadge.AWAITING_STRATEGY_VALIDATION
    return SystemStatusBadge.DEMO_EXECUTION_DISABLED


def serialize_mode_state(machine: OperatingModeMachine) -> dict[str, Any]:
    return {
        "current_mode": machine.current_mode.value,
        "allows_broker_mutations": machine.current_mode.allows_broker_mutations,
        "real_money_execution_prohibited": True,
        "recent_transitions": [
            {
                "from_mode": t.from_mode.value,
                "to_mode": t.to_mode.value,
                "reason": t.reason,
                "occurred_at_utc": t.occurred_at_utc,
                "actor": t.actor,
                "grant_id": t.grant_id,
            }
            for t in machine.history[-20:]
        ],
    }
