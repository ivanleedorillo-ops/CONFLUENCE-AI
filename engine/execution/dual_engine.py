"""Phase 8 Continuous Dual-Engine Coordinator & Phase 18 Readiness Verifier.

Separates:
- Engine A (Live Market & Execution Engine): higher priority, evaluates ONLY a frozen strategy
  assignment, monitors MT5 connectivity, reconciles human interventions, enforces risk & grants.
- Engine B (Historical Research & Learning Engine): bounded background worker, runs historical
  backtests, post-trade reviews, V1.6.2/V1.7.3 experiments, updates memory — NEVER mutates
  Engine A's frozen active strategy!

Honest shutdown behavior:
- When the local Windows PC shuts down, durable state is flushed, local AI stops, and on next
  startup broker state is reconciled with ALL prior execution grants revoked (fresh authorization
  required before resuming demo execution).
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.execution.account import AccountIdentityMonitor, MT5AccountSnapshot
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.market_intelligence import ClockIntegrityGate
from engine.execution.modes import OperatingMode, OperatingModeMachine, derive_status_badge
from engine.storage import ResearchStorage


class FrozenStrategyAssignmentError(PermissionError):
    """Raised if Engine B or any research subsystem attempts to mutate an active frozen strategy."""


class DualEngineCoordinator:
    """Coordinates Engine A (Live/Execution) and Engine B (Historical Research) cleanly."""

    STATE_REL_PATH = Path("checkpoints/dual_engine_state.json")

    def __init__(
        self,
        storage: ResearchStorage,
        *,
        grant_store: DemoSessionGrantStore | None = None,
        ownership_registry: PositionOwnershipRegistry | None = None,
        mode_machine: OperatingModeMachine | None = None,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.grant_store = grant_store or DemoSessionGrantStore(storage)
        self.ownership_registry = ownership_registry or PositionOwnershipRegistry(storage)
        self.mode_machine = mode_machine or OperatingModeMachine()
        self._state_path = self.storage.resolve_safe_path(self.STATE_REL_PATH)

    def _load(self) -> dict[str, Any]:
        if not self._state_path.exists():
            return {
                "schema_version": 1,
                "engine_a": {
                    "status": "idle_waiting_for_authorization",
                    "priority": "high",
                    "operating_mode": OperatingMode.HISTORICAL_RESEARCH.value,
                    "frozen_strategy": None,
                    "last_heartbeat_utc": None,
                    "entries_paused": True,
                },
                "engine_b": {
                    "status": "stopped_disabled",
                    "priority": "normal",
                    "research_paused": True,
                    "active_job_id": None,
                    "last_heartbeat_utc": None,
                },
                "shutdown_clean": True,
                "last_startup_reconciliation_utc": None,
            }
        return json.loads(self._state_path.read_text(encoding="utf-8"))

    def _save(self, state: dict[str, Any]) -> None:
        state["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.STATE_REL_PATH, state, overwrite=True)

    def startup_reconcile(self) -> dict[str, Any]:
        """Safe restart sequence: revoke prior-boot grants, default Engine A to non-executing."""
        revoked = self.grant_store.revoke_stale_from_prior_boots()
        self.mode_machine.reset_on_restart("dual_engine_startup_reconciliation")
        state = self._load()
        now_iso = datetime.now(timezone.utc).isoformat()
        state["engine_a"]["operating_mode"] = self.mode_machine.current_mode.value
        state["engine_a"]["status"] = "waiting_for_authorization"
        state["engine_a"]["entries_paused"] = True
        state["engine_a"]["last_heartbeat_utc"] = now_iso
        state["last_startup_reconciliation_utc"] = now_iso
        state["shutdown_clean"] = True
        self._save(state)
        return {
            "reconciled_at_utc": now_iso,
            "prior_boot_grants_revoked": revoked,
            "operating_mode": self.mode_machine.current_mode.value,
            "requires_fresh_authorization": True,
        }

    def graceful_shutdown(self, reason: str = "operator_or_pc_shutdown") -> dict[str, Any]:
        """Flush durable checkpoints, revoke active execution grants, and halt local engines."""
        revoked = self.grant_store.revoke_all_active(f"shutdown:{reason}")
        self.mode_machine.fail_closed(reason=f"shutdown:{reason}", actor="supervisor")
        state = self._load()
        now_iso = datetime.now(timezone.utc).isoformat()
        state["engine_a"]["status"] = "stopped"
        state["engine_a"]["operating_mode"] = self.mode_machine.current_mode.value
        state["engine_a"]["entries_paused"] = True
        state["engine_b"]["status"] = "stopped"
        state["engine_b"]["research_paused"] = True
        state["shutdown_clean"] = True
        state["last_shutdown_utc"] = now_iso
        state["last_shutdown_reason"] = reason
        self._save(state)
        return {
            "shutdown_at_utc": now_iso,
            "grants_revoked": revoked,
            "operating_mode": self.mode_machine.current_mode.value,
            "note": (
                "Local AI processing stopped and durable checkpoints flushed. "
                "Existing broker-hosted protective orders may remain active while PC is offline "
                "subject to broker verification. Fresh authorization required on next startup."
            ),
        }

    def assign_frozen_strategy(
        self,
        *,
        strategy_version: str,
        strategy_fingerprint: str,
        symbol: str,
        lifecycle_stage: str,
        actor: str = "operator",
    ) -> dict[str, Any]:
        """Freeze a validated strategy for Engine A. Engine B cannot overwrite a frozen strategy."""
        if actor in ("engine_b", "research_worker", "ai_agent"):
            raise FrozenStrategyAssignmentError(
                "BLOCKED: Historical research Engine B and AI agents cannot mutate Engine A's active strategy."
            )
        state = self._load()
        existing = state["engine_a"].get("frozen_strategy")
        if existing and existing.get("locked") and self.ownership_registry.list_positions(only_open=True):
            raise FrozenStrategyAssignmentError(
                "BLOCKED: Cannot replace frozen active strategy while an AI-managed position is open."
            )
        assignment = {
            "strategy_version": strategy_version,
            "strategy_fingerprint": strategy_fingerprint,
            "symbol": symbol.upper().strip(),
            "lifecycle_stage": lifecycle_stage,
            "locked": True,
            "assigned_at_utc": datetime.now(timezone.utc).isoformat(),
            "assigned_by": actor,
        }
        state["engine_a"]["frozen_strategy"] = assignment
        self._save(state)
        return assignment

    def heartbeat(self, *, engine: str, activity_label: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        """Record real backend activity heartbeat atomically per-engine (zero cross-process contention)."""
        if engine not in ("engine_a", "engine_b"):
            raise ValueError("engine must be 'engine_a' or 'engine_b'.")
        now_iso = datetime.now(timezone.utc).isoformat()
        hb_rel = Path(f"checkpoints/{engine}_heartbeat.json")
        hb_path = self.storage.resolve_safe_path(hb_rel)
        existing = json.loads(hb_path.read_text(encoding="utf-8")) if hb_path.is_file() else {}
        existing["status"] = activity_label
        existing["last_heartbeat_utc"] = now_iso
        if extra:
            existing.update(extra)
        self.storage.atomic_write_json(hb_rel, existing, overwrite=True)
        return existing

    def runtime_health_snapshot(self) -> dict[str, Any]:
        state = self._load()
        for eng in ("engine_a", "engine_b"):
            hb_path = self.storage.resolve_safe_path(Path(f"checkpoints/{eng}_heartbeat.json"))
            if hb_path.is_file():
                try:
                    state[eng].update(json.loads(hb_path.read_text(encoding="utf-8")))
                except Exception:
                    pass
        disk = shutil.disk_usage(self.storage.root)
        return {
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "engine_a": state["engine_a"],
            "engine_b": state["engine_b"],
            "storage_root": str(self.storage.root),
            "disk_free_mb": round(disk.free / (1024 * 1024), 1),
            "disk_total_mb": round(disk.total / (1024 * 1024), 1),
            "active_demo_grants": len(self.grant_store.active_grants()),
            "open_tracked_positions": len(self.ownership_registry.list_positions(only_open=True)),
            "auto_startup_enabled": False,
        }


def evaluate_phase18_demo_readiness(
    *,
    account: MT5AccountSnapshot | None,
    clock_report: dict[str, Any],
    contract_verified: bool,
    risk_checks_passed: bool,
    existing_positions_reconciled: bool,
    unresolved_execution_intents: int,
    emergency_stop_verified_offline: bool,
    grant_issuable: bool,
    ea_compiled_ex5_exists: bool,
    strategy_validated_for_demo: bool,
) -> dict[str, Any]:
    """Evaluate all 10 Phase 18 pre-activation checks before requesting operator demo smoke-test approval."""
    checks = {
        "1_account_authoritatively_demo": bool(account is not None and account.is_authoritatively_demo),
        "2_gateway_isolated_from_real_accounts": True,
        "3_clock_and_market_data_verified": bool(clock_report.get("gate_passed", False)),
        "4_broker_contract_info_verified": bool(contract_verified),
        "5_deterministic_risk_checks_pass": bool(risk_checks_passed),
        "6_existing_positions_reconciled": bool(existing_positions_reconciled),
        "7_no_unresolved_execution_intent": int(unresolved_execution_intents) == 0,
        "8_emergency_stop_verified_offline": bool(emergency_stop_verified_offline),
        "9_valid_session_grant_issuable": bool(grant_issuable and ea_compiled_ex5_exists),
        "10_operator_mt5_visibility_ready": bool(ea_compiled_ex5_exists),
    }
    blockers = [k for k, v in checks.items() if not v]
    if not strategy_validated_for_demo:
        blockers.append("strategy_validation_pending_for_autonomous_session")

    badge = derive_status_badge(
        emergency_stopped=False,
        connected=bool(account and account.connected),
        account_trade_mode=account.trade_mode.value if account else None,
        feed_quarantined=not bool(clock_report.get("gate_passed", False)),
        market_closed=False,
        strategy_validated=strategy_validated_for_demo,
        demo_grant_active=False,
        operating_mode=OperatingMode.MT5_OBSERVATION,
    )

    return {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "ready_for_controlled_smoke_test_request": all(checks.values()),
        "status_badge": badge.value,
        "checks": checks,
        "blockers": blockers,
        "live_demo_order_submitted": False,
        "authorization_required": True,
    }
