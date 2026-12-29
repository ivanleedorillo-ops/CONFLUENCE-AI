"""V1.9.3 Engine A Supervisor Lifecycle, Incident Log & Safe Passive Disconnect Recovery.

NON-NEGOTIABLE RULES:
- Maps all 11 V1.9.3 Engine A lifecycle states directly onto OperatingModeMachine with
  zero parallel contradictory state machines.
- Passive recovery following a transient MT5 disconnect requires multiple consecutive fresh,
  valid EA heartbeats with matching account fingerprint, terminal identity, DEMO account mode,
  compatible bridge protocol, valid clock integrity, fresh quotes, reconciled positions/orders,
  zero unresolved intents, and zero emergency stop / uncertain quarantine.
- Recovery restores passive MT5_OBSERVATION (`OBSERVING`) ONLY.
- Recovery NEVER reissues a prior grant, replays a stale command, extends an expired session,
  resumes autonomous entries, or clears an uncertain quarantine.
- Every disconnect, quarantine, and recovery transition is appended durably to
  `checkpoints/engine_a_incidents.jsonl`.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION
from engine.execution.modes import (
    EngineALifecycleState,
    OperatingMode,
    OperatingModeMachine,
    derive_engine_a_lifecycle_state,
)
from engine.storage import ResearchStorage


class EngineAIncidentLog:
    """Append-only durable incident log for disconnects, quarantines, and passive recovery."""

    LOG_REL_PATH = Path("checkpoints/engine_a_incidents.jsonl")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.LOG_REL_PATH)

    def record(
        self,
        *,
        event_type: str,
        severity: str = "info",
        lifecycle_from: str | None = None,
        lifecycle_to: str | None = None,
        operating_mode: str | None = None,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "incident_id": f"inc-{uuid.uuid4().hex[:12]}",
            "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "severity": severity,
            "lifecycle_from": lifecycle_from,
            "lifecycle_to": lifecycle_to,
            "operating_mode": operating_mode,
            "reason": reason,
            "details": details or {},
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
        return entry

    def tail(self, limit: int = 25) -> list[dict[str, Any]]:
        if not self._path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        for ln in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                continue
        return rows[-max(1, limit):]


@dataclass
class PassiveRecoveryEvidence:
    """Single-tick health evidence evaluated for passive MT5_OBSERVATION recovery."""

    heartbeat_fresh: bool
    heartbeat_seq: int | None
    terminal_connected: bool
    account_trade_mode: str
    account_fingerprint: str
    terminal_identity: str
    protocol_version: str
    clock_integrity_ok: bool
    quote_fresh_ok: bool
    positions_reconciled: bool
    pending_orders_reconciled: bool
    unresolved_execution_intents: int
    uncertain_quarantine_active: bool
    emergency_stop_active: bool
    ipc_authenticated_ok: bool = True


@dataclass
class PassiveRecoveryTracker:
    """Enforces multi-heartbeat, fail-closed passive recovery to MT5_OBSERVATION only."""

    required_consecutive_heartbeats: int = 3
    expected_protocol_version: str = BRIDGE_PROTOCOL_VERSION
    baseline_account_fingerprint: str | None = None
    baseline_terminal_identity: str | None = None
    in_disconnect_recovery: bool = False
    consecutive_healthy_heartbeats: int = 0
    last_counted_heartbeat_seq: int | None = None
    disconnect_events_total: int = 0
    recoveries_completed_total: int = 0
    last_disconnect_utc: str | None = None
    last_disconnect_reason: str | None = None
    last_recovery_utc: str | None = None
    last_recovery_blockers: list[str] = field(default_factory=list)

    def lock_baseline_identity(self, *, account_fingerprint: str, terminal_identity: str) -> None:
        """Bind expected demo account & terminal identity on first valid observation."""
        if not self.baseline_account_fingerprint and len(account_fingerprint) == 64:
            self.baseline_account_fingerprint = account_fingerprint
        if not self.baseline_terminal_identity and terminal_identity:
            self.baseline_terminal_identity = terminal_identity

    def mark_disconnected(
        self,
        *,
        reason: str,
        mode_machine: OperatingModeMachine,
        incident_log: EngineAIncidentLog | None = None,
        current_lifecycle: EngineALifecycleState = EngineALifecycleState.OBSERVING,
    ) -> EngineALifecycleState:
        """Transition safely into RECOVERING / HISTORICAL_RESEARCH upon transient MT5 disconnect."""
        now_iso = datetime.now(timezone.utc).isoformat()
        if not self.in_disconnect_recovery:
            self.disconnect_events_total += 1
            self.last_disconnect_utc = now_iso
            self.last_disconnect_reason = reason
            if mode_machine.current_mode is not OperatingMode.HISTORICAL_RESEARCH:
                mode_machine.fail_closed(reason=f"transient_mt5_disconnect:{reason}", actor="engine_a_supervisor")
            if incident_log is not None:
                incident_log.record(
                    event_type="engine_a_transient_disconnect",
                    severity="warning",
                    lifecycle_from=current_lifecycle.value,
                    lifecycle_to=EngineALifecycleState.RECOVERING.value,
                    operating_mode=mode_machine.current_mode.value,
                    reason=reason,
                    details={"disconnect_events_total": self.disconnect_events_total},
                )
        self.in_disconnect_recovery = True
        self.consecutive_healthy_heartbeats = 0
        self.last_counted_heartbeat_seq = None
        return EngineALifecycleState.RECOVERING

    def evaluate_recovery_tick(
        self,
        evidence: PassiveRecoveryEvidence,
        *,
        mode_machine: OperatingModeMachine,
        target_passive_mode: OperatingMode = OperatingMode.MT5_OBSERVATION,
        incident_log: EngineAIncidentLog | None = None,
    ) -> dict[str, Any]:
        """Evaluate whether passive observation may safely resume (NEVER authorizes execution)."""
        if target_passive_mode.allows_broker_mutations:
            raise PermissionError("Passive recovery can NEVER target executing MT5_DEMO mode.")

        blockers: list[str] = []
        if evidence.emergency_stop_active:
            blockers.append("emergency_stop_active")
        if evidence.uncertain_quarantine_active:
            blockers.append("uncertain_quarantine_active")
        if evidence.unresolved_execution_intents > 0:
            blockers.append(f"unresolved_execution_intents:{evidence.unresolved_execution_intents}")
        if not evidence.heartbeat_fresh:
            blockers.append("heartbeat_stale_or_missing")
        if not evidence.terminal_connected:
            blockers.append("terminal_disconnected")
        if evidence.account_trade_mode != "DEMO":
            blockers.append(f"non_demo_account:{evidence.account_trade_mode}")
        if len(evidence.account_fingerprint) != 64:
            blockers.append("invalid_account_fingerprint")
        elif self.baseline_account_fingerprint and evidence.account_fingerprint != self.baseline_account_fingerprint:
            blockers.append("account_fingerprint_mismatch")
        if not evidence.terminal_identity:
            blockers.append("missing_terminal_identity")
        elif self.baseline_terminal_identity and evidence.terminal_identity != self.baseline_terminal_identity:
            blockers.append("terminal_identity_mismatch")
        if evidence.protocol_version != self.expected_protocol_version:
            blockers.append(f"protocol_mismatch:{evidence.protocol_version}")
        if not evidence.ipc_authenticated_ok:
            blockers.append("ipc_authentication_unverified")
        if not evidence.clock_integrity_ok:
            blockers.append("clock_integrity_unverified")
        if not evidence.quote_fresh_ok:
            blockers.append("quote_not_fresh")
        if not evidence.positions_reconciled:
            blockers.append("positions_not_reconciled")
        if not evidence.pending_orders_reconciled:
            blockers.append("pending_orders_not_reconciled")

        self.last_recovery_blockers = blockers
        if blockers:
            self.consecutive_healthy_heartbeats = 0
            return {
                "recovered": False,
                "in_disconnect_recovery": self.in_disconnect_recovery,
                "consecutive_healthy_heartbeats": self.consecutive_healthy_heartbeats,
                "required_consecutive_heartbeats": self.required_consecutive_heartbeats,
                "blockers": blockers,
                "grants_reissued": 0,
                "stale_commands_replayed": 0,
                "autonomous_entries_resumed": False,
            }

        # Require genuinely distinct advancing heartbeat sequence numbers when seq is available
        if evidence.heartbeat_seq is None or evidence.heartbeat_seq != self.last_counted_heartbeat_seq:
            self.consecutive_healthy_heartbeats += 1
            self.last_counted_heartbeat_seq = evidence.heartbeat_seq

        if self.consecutive_healthy_heartbeats >= self.required_consecutive_heartbeats:
            self.in_disconnect_recovery = False
            self.recoveries_completed_total += 1
            self.last_recovery_utc = datetime.now(timezone.utc).isoformat()
            if mode_machine.current_mode is not target_passive_mode:
                mode_machine.transition(
                    target_passive_mode,
                    reason=(
                        f"passive_recovery_verified_{self.consecutive_healthy_heartbeats}_heartbeats_"
                        "no_grants_reissued"
                    ),
                    actor="engine_a_passive_recovery",
                )
            if incident_log is not None:
                incident_log.record(
                    event_type="engine_a_passive_recovery_completed",
                    severity="info",
                    lifecycle_from=EngineALifecycleState.RECOVERING.value,
                    lifecycle_to=EngineALifecycleState.OBSERVING.value,
                    operating_mode=mode_machine.current_mode.value,
                    reason=(
                        f"Restored passive {target_passive_mode.value} after "
                        f"{self.consecutive_healthy_heartbeats} consecutive verified heartbeats."
                    ),
                    details={
                        "recoveries_completed_total": self.recoveries_completed_total,
                        "grants_reissued": 0,
                        "stale_commands_replayed": 0,
                        "autonomous_entries_resumed": False,
                        "uncertain_quarantine_cleared": False,
                    },
                )
            return {
                "recovered": True,
                "in_disconnect_recovery": False,
                "consecutive_healthy_heartbeats": self.consecutive_healthy_heartbeats,
                "required_consecutive_heartbeats": self.required_consecutive_heartbeats,
                "blockers": [],
                "restored_mode": mode_machine.current_mode.value,
                "grants_reissued": 0,
                "stale_commands_replayed": 0,
                "autonomous_entries_resumed": False,
            }

        return {
            "recovered": False,
            "in_disconnect_recovery": True,
            "consecutive_healthy_heartbeats": self.consecutive_healthy_heartbeats,
            "required_consecutive_heartbeats": self.required_consecutive_heartbeats,
            "blockers": [
                f"awaiting_consecutive_heartbeats:{self.consecutive_healthy_heartbeats}/{self.required_consecutive_heartbeats}"
            ],
            "grants_reissued": 0,
            "stale_commands_replayed": 0,
            "autonomous_entries_resumed": False,
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "in_disconnect_recovery": self.in_disconnect_recovery,
            "consecutive_healthy_heartbeats": self.consecutive_healthy_heartbeats,
            "required_consecutive_heartbeats": self.required_consecutive_heartbeats,
            "disconnect_events_total": self.disconnect_events_total,
            "recoveries_completed_total": self.recoveries_completed_total,
            "last_disconnect_utc": self.last_disconnect_utc,
            "last_disconnect_reason": self.last_disconnect_reason,
            "last_recovery_utc": self.last_recovery_utc,
            "last_recovery_blockers": list(self.last_recovery_blockers),
            "baseline_bound": bool(self.baseline_account_fingerprint and self.baseline_terminal_identity),
            "restores_observation_only": True,
            "never_reissues_grants": True,
            "never_replays_stale_commands": True,
            "never_resumes_autonomous_entries": True,
        }


def compute_engine_a_lifecycle_snapshot(
    *,
    running: bool,
    starting: bool,
    operating_mode: OperatingMode,
    emergency_stopped: bool,
    uncertain_quarantine: bool,
    feed_quarantined: bool,
    recovery_tracker: PassiveRecoveryTracker,
    manual_override_active: bool,
    open_positions_count: int,
    active_demo_grant: bool,
    demo_session_active: bool,
) -> dict[str, Any]:
    state = derive_engine_a_lifecycle_state(
        running=running,
        starting=starting,
        operating_mode=operating_mode,
        emergency_stopped=emergency_stopped,
        uncertain_quarantine=uncertain_quarantine,
        feed_quarantined=feed_quarantined,
        recovering=recovery_tracker.in_disconnect_recovery,
        manual_override_active=manual_override_active,
        open_positions_count=open_positions_count,
        active_demo_grant=active_demo_grant,
        demo_session_active=demo_session_active,
    )
    return {
        "lifecycle_state": state.value,
        "operating_mode": operating_mode.value,
        "passive_recovery": recovery_tracker.snapshot(),
    }
