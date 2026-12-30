"""Phase C — V2.0.0-rc3 Cooldown & Safety-Halt Research Lifecycle (`research-lifecycle-v3`).

Resolves Operation 05's finding where 3 consecutive losses permanently terminated multi-year
historical replays under legacy `ma20-60-protected-v2`, while preserving permanent safety
halts for drawdown, emergency stop, state corruption, and unverified data quarantine.

Exact 8-state versioned research lifecycle:
  - `ACTIVE`
  - `COOLDOWN`              (temporary, strictly simulated historical time; default 3 losses -> 30 min)
  - `DAILY_LIMIT_REACHED`   (temporary entry lockout until documented daily session boundary)
  - `WEEKLY_LIMIT_REACHED`  (temporary entry lockout until documented weekly session boundary)
  - `DRAWDOWN_HALTED`       (PERMANENT — never auto-resets across bars or restarts)
  - `EMERGENCY_HALTED`      (PERMANENT — never auto-resets across bars or restarts)
  - `DATA_QUARANTINED`      (PERMANENT — invalid/corrupted data quarantine)
  - `COMPLETED`             (end-of-sample clean termination)

NON-NEGOTIABLE INVARIANTS:
  - NEVER uses wall-clock time (`time.time()` / `datetime.now()`) to advance historical cooldowns!
    All progression uses simulated historical event timestamps (`event_ms`).
  - During `COOLDOWN`, `DAILY_LIMIT_REACHED`, and `WEEKLY_LIMIT_REACHED`: new entries are blocked
    with explicit rejection reasons, market observation continues, and open positions continue
    being managed normally.
  - Cooldown expiration NEVER automatically authorizes an entry — all other risk gates must pass.
  - Permanent halts survive checkpoint save/restore and NEVER automatically resume.
  - Daily/weekly boundaries explicitly declare their historical timestamp convention
    (`mt5_archived_broker_time_unverified_utc` vs `verified_utc`), never pretending unverified
    broker timestamps are verified UTC.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ResearchLifecycleState(str, Enum):
    """Exact Phase C 8-state versioned research lifecycle."""

    ACTIVE = "ACTIVE"
    COOLDOWN = "COOLDOWN"
    DAILY_LIMIT_REACHED = "DAILY_LIMIT_REACHED"
    WEEKLY_LIMIT_REACHED = "WEEKLY_LIMIT_REACHED"
    DRAWDOWN_HALTED = "DRAWDOWN_HALTED"
    EMERGENCY_HALTED = "EMERGENCY_HALTED"
    DATA_QUARANTINED = "DATA_QUARANTINED"
    COMPLETED = "COMPLETED"


PERMANENT_HALT_STATES: frozenset[ResearchLifecycleState] = frozenset(
    {
        ResearchLifecycleState.DRAWDOWN_HALTED,
        ResearchLifecycleState.EMERGENCY_HALTED,
        ResearchLifecycleState.DATA_QUARANTINED,
        ResearchLifecycleState.COMPLETED,
    }
)


class ResearchLifecyclePolicy(BaseModel):
    """Frozen pre-registered cooldown, session-limit, and halt rules."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_version: Literal["research-lifecycle-v3", "legacy-permanent-cooldown-v2"] = "research-lifecycle-v3"
    consecutive_loss_trigger: int = Field(default=3, ge=1, le=20)
    cooldown_duration_seconds: int = Field(default=1800, ge=60, le=604800)  # Default: 30 min simulated time
    daily_loss_limit_pct: float = Field(default=2.0, gt=0.0, le=50.0)
    weekly_loss_limit_pct: float = Field(default=4.0, gt=0.0, le=50.0)
    max_drawdown_halt_pct: float = Field(default=5.0, gt=0.0, le=50.0)
    calendar_convention: Literal[
        "verified_utc",
        "mt5_archived_broker_time_unverified_utc",
        "unverified_calendar_disabled",
    ] = "mt5_archived_broker_time_unverified_utc"
    allow_calendar_limits_with_unverified_clock: bool = True


class LifecycleTransition(BaseModel):
    """Auditable simulated-time lifecycle transition record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_ms: int
    from_state: str
    to_state: str
    reason: str


class ResearchLifecycleManager:
    """Deterministic simulated-time lifecycle manager with checkpoint save/restore."""

    def __init__(
        self,
        *,
        policy: ResearchLifecyclePolicy,
        initial_equity: float,
        start_ms: int,
    ) -> None:
        if initial_equity <= 0.0:
            raise ValueError("initial_equity must be positive.")
        if start_ms <= 0:
            raise ValueError("start_ms must be positive epoch milliseconds.")
        self.policy = policy
        self.state: ResearchLifecycleState = ResearchLifecycleState.ACTIVE
        self.halt_reason: str | None = None
        self.last_event_ms: int = int(start_ms)
        self.daily_anchor_equity: float = float(initial_equity)
        self.weekly_anchor_equity: float = float(initial_equity)
        self.peak_equity: float = float(initial_equity)
        self.current_day_key: str = self._day_key(start_ms)
        self.current_week_key: str = self._week_key(start_ms)
        self.consecutive_losses: int = 0
        self.cooldown_until_ms: int | None = None
        self.cooldown_activations: int = 0
        self.daily_lockouts: int = 0
        self.weekly_lockouts: int = 0
        self.rejection_counts: dict[str, int] = {}
        self.transitions: list[LifecycleTransition] = []

    @staticmethod
    def _day_key(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")

    @staticmethod
    def _week_key(ms: int) -> str:
        iso = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"

    @property
    def is_permanently_halted(self) -> bool:
        return self.state in PERMANENT_HALT_STATES

    def _transition(self, next_state: ResearchLifecycleState, *, event_ms: int, reason: str) -> None:
        if self.state == next_state:
            return
        prev = self.state
        self.state = next_state
        if next_state in PERMANENT_HALT_STATES:
            self.halt_reason = self.halt_reason or reason
        self.transitions.append(
            LifecycleTransition(
                event_ms=int(event_ms),
                from_state=prev.value,
                to_state=next_state.value,
                reason=reason,
            )
        )

    def advance_time_and_evaluate(self, *, event_ms: int, equity: float) -> ResearchLifecycleState:
        """Advance simulated historical time, roll session anchors, expire temporary states, check halts."""
        if event_ms < self.last_event_ms:
            self.trigger_data_quarantine(event_ms=event_ms, reason="out_of_order_timestamp")
            return self.state
        self.last_event_ms = int(event_ms)

        if self.is_permanently_halted:
            return self.state

        if equity > self.peak_equity:
            self.peak_equity = float(equity)
        dd_pct = ((self.peak_equity - equity) / self.peak_equity) * 100.0 if self.peak_equity > 0.0 else 0.0

        # 1. Permanent maximum drawdown check (takes highest precedence!)
        if dd_pct >= self.policy.max_drawdown_halt_pct - 1e-9:
            self._transition(
                ResearchLifecycleState.DRAWDOWN_HALTED,
                event_ms=event_ms,
                reason=f"max_drawdown_breached:{dd_pct:.4f}%>={self.policy.max_drawdown_halt_pct:.2f}%",
            )
            return self.state

        # 2. Session boundary rollover using documented calendar convention
        day_k = self._day_key(event_ms)
        week_k = self._week_key(event_ms)
        day_rolled = day_k != self.current_day_key
        week_rolled = week_k != self.current_week_key

        if week_rolled:
            self.current_week_key = week_k
            self.weekly_anchor_equity = float(equity)
            if self.state is ResearchLifecycleState.WEEKLY_LIMIT_REACHED:
                self._transition(ResearchLifecycleState.ACTIVE, event_ms=event_ms, reason="new_session_week")
        if day_rolled:
            self.current_day_key = day_k
            self.daily_anchor_equity = float(equity)
            if self.state is ResearchLifecycleState.DAILY_LIMIT_REACHED:
                self._transition(ResearchLifecycleState.ACTIVE, event_ms=event_ms, reason="new_session_day")

        # 3. Temporary cooldown expiration strictly on simulated historical time
        if self.state is ResearchLifecycleState.COOLDOWN and self.cooldown_until_ms is not None:
            if event_ms >= self.cooldown_until_ms:
                self.cooldown_until_ms = None
                self.consecutive_losses = 0
                self._transition(ResearchLifecycleState.ACTIVE, event_ms=event_ms, reason="simulated_cooldown_expired")

        # 4. Weekly & daily equity loss limits (blocked if calendar convention explicitly disabled)
        if self.policy.calendar_convention != "unverified_calendar_disabled" and (
            self.policy.calendar_convention == "verified_utc" or self.policy.allow_calendar_limits_with_unverified_clock
        ):
            weekly_floor = self.weekly_anchor_equity * (1.0 - self.policy.weekly_loss_limit_pct / 100.0)
            daily_floor = self.daily_anchor_equity * (1.0 - self.policy.daily_loss_limit_pct / 100.0)
            if equity <= weekly_floor + 1e-9:
                if self.state is not ResearchLifecycleState.WEEKLY_LIMIT_REACHED:
                    self.weekly_lockouts += 1
                    self._transition(
                        ResearchLifecycleState.WEEKLY_LIMIT_REACHED,
                        event_ms=event_ms,
                        reason=f"weekly_loss_limit_reached:{self.policy.weekly_loss_limit_pct:.2f}%",
                    )
                return self.state
            if equity <= daily_floor + 1e-9:
                if self.state not in (
                    ResearchLifecycleState.DAILY_LIMIT_REACHED,
                    ResearchLifecycleState.WEEKLY_LIMIT_REACHED,
                ):
                    self.daily_lockouts += 1
                    self._transition(
                        ResearchLifecycleState.DAILY_LIMIT_REACHED,
                        event_ms=event_ms,
                        reason=f"daily_loss_limit_reached:{self.policy.daily_loss_limit_pct:.2f}%",
                    )
                return self.state

        return self.state

    def record_trade_outcome(self, *, event_ms: int, net_pnl_usd: float, equity: float) -> ResearchLifecycleState:
        """Update consecutive-loss streak and trigger temporary (or legacy permanent) cooldown."""
        self.advance_time_and_evaluate(event_ms=event_ms, equity=equity)
        if self.is_permanently_halted:
            return self.state

        if net_pnl_usd < 0.0:
            self.consecutive_losses += 1
        elif net_pnl_usd > 0.0:
            self.consecutive_losses = 0

        if self.consecutive_losses >= self.policy.consecutive_loss_trigger:
            self.cooldown_activations += 1
            if self.policy.policy_version == "legacy-permanent-cooldown-v2":
                self._transition(
                    ResearchLifecycleState.EMERGENCY_HALTED,
                    event_ms=event_ms,
                    reason=f"legacy_permanent_cooldown:{self.consecutive_losses}_losses",
                )
            elif self.state is ResearchLifecycleState.ACTIVE:
                self.cooldown_until_ms = int(event_ms) + self.policy.cooldown_duration_seconds * 1000
                self._transition(
                    ResearchLifecycleState.COOLDOWN,
                    event_ms=event_ms,
                    reason=f"consecutive_losses_cooldown:{self.consecutive_losses}_losses_for_{self.policy.cooldown_duration_seconds}s",
                )
        return self.state

    def trigger_emergency_halt(self, *, event_ms: int, reason: str) -> None:
        self._transition(ResearchLifecycleState.EMERGENCY_HALTED, event_ms=event_ms, reason=reason)

    def trigger_data_quarantine(self, *, event_ms: int, reason: str) -> None:
        self._transition(ResearchLifecycleState.DATA_QUARANTINED, event_ms=event_ms, reason=reason)

    def mark_completed(self, *, event_ms: int, reason: str = "end_of_sample") -> None:
        if not self.is_permanently_halted:
            self._transition(ResearchLifecycleState.COMPLETED, event_ms=event_ms, reason=reason)

    def check_entry_permitted(self, *, event_ms: int, equity: float, record_rejection: bool = True) -> tuple[bool, str | None]:
        """Evaluate whether a new entry is permitted under the lifecycle state (never bypasses other gates)."""
        self.advance_time_and_evaluate(event_ms=event_ms, equity=equity)
        if self.state is ResearchLifecycleState.ACTIVE:
            return True, None
        reason_map = {
            ResearchLifecycleState.COOLDOWN: "NO_TRADE_COOLDOWN_ACTIVE",
            ResearchLifecycleState.DAILY_LIMIT_REACHED: "NO_TRADE_DAILY_LOSS_LIMIT",
            ResearchLifecycleState.WEEKLY_LIMIT_REACHED: "NO_TRADE_WEEKLY_LOSS_LIMIT",
            ResearchLifecycleState.DRAWDOWN_HALTED: "NO_TRADE_DRAWDOWN_HALTED",
            ResearchLifecycleState.EMERGENCY_HALTED: "NO_TRADE_EMERGENCY_HALTED",
            ResearchLifecycleState.DATA_QUARANTINED: "NO_TRADE_DATA_QUARANTINED",
            ResearchLifecycleState.COMPLETED: "NO_TRADE_SESSION_COMPLETED",
        }
        code = reason_map[self.state]
        if record_rejection:
            self.rejection_counts[code] = self.rejection_counts.get(code, 0) + 1
        return False, code

    def to_checkpoint(self) -> dict[str, Any]:
        return {
            "policy": self.policy.model_dump(),
            "state": self.state.value,
            "halt_reason": self.halt_reason,
            "last_event_ms": self.last_event_ms,
            "daily_anchor_equity": self.daily_anchor_equity,
            "weekly_anchor_equity": self.weekly_anchor_equity,
            "peak_equity": self.peak_equity,
            "current_day_key": self.current_day_key,
            "current_week_key": self.current_week_key,
            "consecutive_losses": self.consecutive_losses,
            "cooldown_until_ms": self.cooldown_until_ms,
            "cooldown_activations": self.cooldown_activations,
            "daily_lockouts": self.daily_lockouts,
            "weekly_lockouts": self.weekly_lockouts,
            "rejection_counts": dict(self.rejection_counts),
            "transitions": [t.model_dump() for t in self.transitions],
        }

    @classmethod
    def from_checkpoint(cls, data: dict[str, Any]) -> "ResearchLifecycleManager":
        policy = ResearchLifecyclePolicy(**data["policy"])
        mgr = cls(
            policy=policy,
            initial_equity=float(data["peak_equity"]),
            start_ms=int(data["last_event_ms"]),
        )
        mgr.state = ResearchLifecycleState(data["state"])
        mgr.halt_reason = data.get("halt_reason")
        mgr.daily_anchor_equity = float(data["daily_anchor_equity"])
        mgr.weekly_anchor_equity = float(data["weekly_anchor_equity"])
        mgr.peak_equity = float(data["peak_equity"])
        mgr.current_day_key = str(data["current_day_key"])
        mgr.current_week_key = str(data["current_week_key"])
        mgr.consecutive_losses = int(data["consecutive_losses"])
        mgr.cooldown_until_ms = int(data["cooldown_until_ms"]) if data.get("cooldown_until_ms") is not None else None
        mgr.cooldown_activations = int(data.get("cooldown_activations", 0))
        mgr.daily_lockouts = int(data.get("daily_lockouts", 0))
        mgr.weekly_lockouts = int(data.get("weekly_lockouts", 0))
        mgr.rejection_counts = dict(data.get("rejection_counts") or {})
        mgr.transitions = [LifecycleTransition(**t) for t in (data.get("transitions") or [])]
        return mgr
