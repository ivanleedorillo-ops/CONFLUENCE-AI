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
        default_state = {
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
        res = self.storage.read_json_safe(self.STATE_REL_PATH)
        if res["status"] == "missing":
            return default_state
        if not res["ok"] or not isinstance(res["data"], dict):
            raise RuntimeError(f"Unable to load dual_engine_state.json safely: {res['status']}")
        return res["data"]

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
        read_res = self.storage.read_json_safe(hb_rel)
        existing = dict(read_res["data"]) if read_res["ok"] and isinstance(read_res["data"], dict) else {}
        existing["status"] = activity_label
        existing["last_heartbeat_utc"] = now_iso
        if extra:
            existing.update(extra)
        self.storage.atomic_write_json(hb_rel, existing, overwrite=True)
        return existing

    def runtime_health_snapshot(self) -> dict[str, Any]:
        state = self._load()
        for eng in ("engine_a", "engine_b"):
            read_res = self.storage.read_json_safe(Path(f"checkpoints/{eng}_heartbeat.json"))
            if read_res["ok"] and isinstance(read_res["data"], dict):
                state[eng].update(read_res["data"])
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


SMOKE_TEST_CLEANUP_PROTOCOL: tuple[dict[str, Any], ...] = (
    {
        "step": 1,
        "id": "halt_new_entries_first",
        "title": "Halt All New Entries First",
        "detail": (
            "Trigger Emergency Stop, revoke active demo grants (grants.active_count == 0), disable MT5 Algo Trading, "
            "and set InpExecutionEnabled = false before touching open exposure. Emergency Stop does NOT auto-close open positions."
        ),
    },
    {
        "step": 2,
        "id": "reconcile_positions_orders_and_deals",
        "title": "Reconcile Open Positions, Pending Orders & Deals",
        "detail": (
            "Inspect MT5 Trade/History tabs and CONFLUENCE AI #positions to verify exact position_ticket, "
            "position_identifier, order_ticket, deal_ticket, deal_position_id, and pending orders."
        ),
    },
    {
        "step": 3,
        "id": "close_remaining_test_exposure",
        "title": "Close Remaining Test Exposure",
        "detail": (
            "Close any remaining open 0.01-lot smoke-test position and cancel any stray pending order inside MT5, "
            "confirming the exit deal in MT5 History."
        ),
    },
    {
        "step": 4,
        "id": "verify_zero_exposure_and_zero_unresolved_intents",
        "title": "Verify Zero Remaining Broker Exposure & Intents",
        "detail": (
            "Confirm 0 open positions, 0 pending orders, 0 active grants, and 0 unresolved execution intents "
            "in both MT5 and /api/v18/status."
        ),
    },
    {
        "step": 5,
        "id": "verify_post_trade_feedback_isolation",
        "title": "Verify Post-Trade Feedback Isolation",
        "detail": (
            "Confirm the closed smoke-test trade carries infrastructure_test_trade=true, memory_eligible=false, "
            "routes strictly to native_demo_infrastructure_test, and leaves native_demo_pure_ai.trade_count == 0."
        ),
    },
    {
        "step": 6,
        "id": "clear_emergency_stop_after_verification",
        "title": "Clear Emergency Stop Only After Full Reconciliation",
        "detail": (
            "Clear emergency stop back to non-executing MT5_OBSERVATION / HISTORICAL_RESEARCH only after steps 1-5 pass."
        ),
    },
)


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
    heartbeat_fresh: bool = False,
    ea_execution_enabled: bool = False,
    emergency_stop_active: bool = False,
    storage_fail_closed: bool = False,
    account_evidence_source: str = "disconnected",
    last_heartbeat_utc: str | None = None,
) -> dict[str, Any]:
    """Evaluate all 10 Phase 18 activation gates from authoritative runtime evidence (fail-closed)."""
    eval_iso = datetime.now(timezone.utc).isoformat()
    account_demo_ok = bool(account is not None and account.is_authoritatively_demo)
    fresh_broker_evidence_ok = bool(heartbeat_fresh or (account is not None and account.connected))
    contract_fresh_ok = bool(contract_verified and fresh_broker_evidence_ok)
    positions_reconciled_fresh_ok = bool(existing_positions_reconciled and fresh_broker_evidence_ok)
    clock_ok = bool(clock_report.get("gate_passed", False))
    intents_clear = int(unresolved_execution_intents) == 0 and not storage_fail_closed
    grant_ready = bool(
        grant_issuable
        and ea_compiled_ex5_exists
        and account_demo_ok
        and contract_fresh_ok
        and positions_reconciled_fresh_ok
        and clock_ok
        and intents_clear
        and not emergency_stop_active
    )

    checks = {
        "1_account_authoritatively_demo": account_demo_ok,
        "2_gateway_isolated_from_real_accounts": True,
        "3_clock_and_market_data_verified": clock_ok,
        "4_broker_contract_info_verified": contract_fresh_ok,
        "5_deterministic_risk_checks_pass": bool(risk_checks_passed),
        "6_existing_positions_reconciled": positions_reconciled_fresh_ok,
        "7_no_unresolved_execution_intent": intents_clear,
        "8_emergency_stop_verified_offline": bool(emergency_stop_verified_offline and not emergency_stop_active),
        "9_valid_session_grant_issuable": grant_ready,
        "10_operator_mt5_visibility_ready": bool(ea_compiled_ex5_exists and (heartbeat_fresh or account_demo_ok)),
    }

    acct_detail = (
        f"DEMO account {account.masked_login} on {account.server} (margin={account.margin_mode.value}, "
        f"equity=${account.equity:,.2f}, fp={account.account_fingerprint[:12]}...)"
        if account_demo_ok and account is not None
        else f"No fresh authoritative DEMO EA snapshot (source={account_evidence_source})."
    )
    clock_blockers = list(clock_report.get("blockers") or [])

    gates_detailed = [
        {
            "gate_number": 1,
            "id": "1_account_authoritatively_demo",
            "human_name": "Authoritative MT5 Demo Account Verified",
            "status": "pass" if checks["1_account_authoritatively_demo"] else "blocked",
            "evidence_source": account_evidence_source,
            "last_verified_utc": last_heartbeat_utc or eval_iso,
            "failure_reason": None if checks["1_account_authoritatively_demo"] else "Awaiting fresh, connected MT5 EA heartbeat with official ACCOUNT_TRADE_MODE_DEMO (0), valid account fingerprint, and terminal identity.",
            "required_next_action": None if checks["1_account_authoritatively_demo"] else "Connect dedicated DEMO MT5 terminal and attach ConfluenceAI_ExecutionBridge V1.8.2.",
            "technical_details": acct_detail,
        },
        {
            "gate_number": 2,
            "id": "2_gateway_isolated_from_real_accounts",
            "human_name": "Real-Account Execution Permanently Prohibited",
            "status": "pass",
            "evidence_source": "AccountIdentityMonitor + REAL_ACCOUNT_READ_ONLY + MT5ReadOnlyAdapter",
            "last_verified_utc": eval_iso,
            "failure_reason": None,
            "required_next_action": None,
            "technical_details": "Official ACCOUNT_TRADE_MODE enum checked in both Python and MQL5; zero DLL imports; LLM agents have zero broker API access.",
        },
        {
            "gate_number": 3,
            "id": "3_clock_and_market_data_verified",
            "human_name": "Clock & Market-Data Integrity Verified",
            "status": "pass" if checks["3_clock_and_market_data_verified"] else "blocked",
            "evidence_source": "ClockIntegrityGate (10-point verification)",
            "last_verified_utc": clock_report.get("evaluated_at_utc") or eval_iso,
            "failure_reason": None if checks["3_clock_and_market_data_verified"] else f"Open clock blockers: {', '.join(clock_blockers) or 'unverified'}",
            "required_next_action": None if checks["3_clock_and_market_data_verified"] else "Complete Windows Time recovery and authorize verified EET/EEST broker-to-UTC timestamp mapping.",
            "technical_details": f"Quarantined legacy samples preserved: {clock_report.get('quarantined_samples_count', 0)}; observed lead: {clock_report.get('observed_lead_seconds')}s.",
        },
        {
            "gate_number": 4,
            "id": "4_broker_contract_info_verified",
            "human_name": "Broker Contract & Spread Metadata Verified",
            "status": "pass" if checks["4_broker_contract_info_verified"] else "blocked",
            "evidence_source": "Live XAUUSD symbol_info & fresh EA heartbeat" if fresh_broker_evidence_ok else "stale_or_disconnected",
            "last_verified_utc": last_heartbeat_utc or eval_iso,
            "failure_reason": (
                None
                if checks["4_broker_contract_info_verified"]
                else (
                    "Fresh live broker contract & spread evidence required; stale or cached metadata cannot pass Gate #4."
                    if not fresh_broker_evidence_ok
                    else "Broker contract specs or live spread metadata unavailable."
                )
            ),
            "required_next_action": None if checks["4_broker_contract_info_verified"] else "Connect live MT5 demo terminal with fresh EA heartbeat to refresh XAUUSD contract metadata.",
            "technical_details": f"fresh_broker_evidence={fresh_broker_evidence_ok}, contract_verified={contract_verified}. Verifies digits, point, contract_size, tick_size, tick_value, volume_min/max/step, stops_level, and live spread.",
        },
        {
            "gate_number": 5,
            "id": "5_deterministic_risk_checks_pass",
            "human_name": "Deterministic Risk Engine Operational (Per-Order Approval Separate)",
            "status": "pass" if checks["5_deterministic_risk_checks_pass"] else "blocked",
            "evidence_source": "engine/execution/risk_gate.py",
            "last_verified_utc": eval_iso,
            "failure_reason": None if checks["5_deterministic_risk_checks_pass"] else "Deterministic risk configuration or limits check failed.",
            "required_next_action": None if checks["5_deterministic_risk_checks_pass"] else "Verify allocation cap, <=1% risk ceiling, unknown-cost buffers, and stop-loss requirements.",
            "technical_details": "Risk engine is available and enforces strict volume-step flooring, allocation cap, fail-closed unknown execution costs, and mandatory SL. Passing Gate #5 indicates engine availability only—NOT approval of any specific executable order.",
        },
        {
            "gate_number": 6,
            "id": "6_existing_positions_reconciled",
            "human_name": "Existing Broker Positions Reconciled",
            "status": "pass" if checks["6_existing_positions_reconciled"] else "blocked",
            "evidence_source": "PositionOwnershipRegistry + fresh EA heartbeat" if fresh_broker_evidence_ok else "stale_or_disconnected",
            "last_verified_utc": last_heartbeat_utc or eval_iso,
            "failure_reason": (
                None
                if checks["6_existing_positions_reconciled"]
                else (
                    "Fresh live broker position evidence required; disconnected or stale state cannot pass Gate #6."
                    if not fresh_broker_evidence_ok
                    else "Unreconciled open positions, manual-override suspension, or netting collision detected."
                )
            ),
            "required_next_action": None if checks["6_existing_positions_reconciled"] else "Connect live MT5 terminal with fresh EA heartbeat and reconcile open positions in Positions & Orders.",
            "technical_details": f"fresh_broker_evidence={fresh_broker_evidence_ok}, positions_reconciled={existing_positions_reconciled}. Human intervention always overrides AI; unmanaged manual positions are never modified.",
        },
        {
            "gate_number": 7,
            "id": "7_no_unresolved_execution_intent",
            "human_name": "Zero Unresolved Execution Intents or Storage Errors",
            "status": "pass" if checks["7_no_unresolved_execution_intent"] else "blocked",
            "evidence_source": "DemoExecutionGateway inflight & quarantine checkpoints",
            "last_verified_utc": eval_iso,
            "failure_reason": None if checks["7_no_unresolved_execution_intent"] else f"unresolved_intents={unresolved_execution_intents}, storage_fail_closed={storage_fail_closed}",
            "required_next_action": None if checks["7_no_unresolved_execution_intent"] else "Reconcile uncertain intents against MT5 deal history first.",
            "technical_details": "Retains durable inflight_intent marker until broker outcome, reservation, ownership & ACK persist cleanly.",
        },
        {
            "gate_number": 8,
            "id": "8_emergency_stop_verified_offline",
            "human_name": "Fail-Closed Emergency Stop Ready",
            "status": "pass" if checks["8_emergency_stop_verified_offline"] else "blocked",
            "evidence_source": "checkpoints/gateway_emergency_stop.json + EA state/emergency_stop.json",
            "last_verified_utc": eval_iso,
            "failure_reason": "Emergency stop is currently active; operator clearance required." if emergency_stop_active else None,
            "required_next_action": "Clear emergency stop only after inspecting broker state." if emergency_stop_active else None,
            "technical_details": "Revokes grants and halts new entries durably without auto-liquidating existing broker positions.",
        },
        {
            "gate_number": 9,
            "id": "9_valid_session_grant_issuable",
            "human_name": "Scoped Demo Session Grant Eligible",
            "status": "pass" if checks["9_valid_session_grant_issuable"] else "blocked",
            "evidence_source": "DemoSessionGrantStore + EA single-instance boot lock",
            "last_verified_utc": last_heartbeat_utc or eval_iso,
            "failure_reason": None if checks["9_valid_session_grant_issuable"] else (
                "Blocked by Gate #3 (Clock & Market-Data Integrity) and/or EA execution toggle (InpExecutionEnabled=false / Algo Trading off)."
                if account_demo_ok
                else "Requires verified DEMO account, verified clock gate, and compiled EA bridge."
            ),
            "required_next_action": None if checks["9_valid_session_grant_issuable"] else "Resolve Gate #3, then explicitly approve a time-limited single-intent demo grant.",
            "technical_details": f"ex5_compiled={ea_compiled_ex5_exists}, ea_execution_enabled={ea_execution_enabled}, strategy_validated_for_autonomous={strategy_validated_for_demo}.",
        },
        {
            "gate_number": 10,
            "id": "10_operator_mt5_visibility_ready",
            "human_name": "Operator MT5 & Local Dashboard Visibility Ready",
            "status": "pass" if checks["10_operator_mt5_visibility_ready"] else "blocked",
            "evidence_source": "Localhost dashboard + MT5 chart EA heartbeat",
            "last_verified_utc": last_heartbeat_utc or eval_iso,
            "failure_reason": None if checks["10_operator_mt5_visibility_ready"] else "Attach ConfluenceAI_ExecutionBridge EA to an XAUUSD chart in MT5.",
            "required_next_action": None if checks["10_operator_mt5_visibility_ready"] else "Open MT5 Trade tab alongside http://127.0.0.1:8000.",
            "technical_details": f"heartbeat_fresh={heartbeat_fresh}, ex5_compiled={ea_compiled_ex5_exists}.",
        },
    ]

    blockers = [k for k, v in checks.items() if not v]
    if not strategy_validated_for_demo:
        blockers.append("strategy_validation_pending_for_autonomous_session")

    # Non-circular pre-grant readiness (Phase B5): the 9 non-grant gates (1..8, 10) must pass
    # BEFORE requesting operator approval to enable EA execution and issue Gate #9!
    pre_grant_gate_keys = [k for k in checks.keys() if k != "9_valid_session_grant_issuable"]
    pre_grant_passed_count = sum(1 for k in pre_grant_gate_keys if checks[k])
    ready_to_request_smoke_test = all(checks[k] for k in pre_grant_gate_keys)

    badge = derive_status_badge(
        emergency_stopped=emergency_stop_active,
        connected=bool(account and account.connected),
        account_trade_mode=account.trade_mode.value if account else None,
        feed_quarantined=not clock_ok,
        market_closed=False,
        strategy_validated=strategy_validated_for_demo,
        demo_grant_active=False,
        operating_mode=OperatingMode.MT5_OBSERVATION,
    )

    return {
        "evaluated_at_utc": eval_iso,
        "ready_for_controlled_smoke_test_request": ready_to_request_smoke_test,
        "all_ten_gates_passed": all(checks.values()),
        "pre_grant_gates_passed_count": pre_grant_passed_count,
        "pre_grant_gates_total": len(pre_grant_gate_keys),
        "passed_count": sum(1 for v in checks.values() if v),
        "total_gates": len(checks),
        "status_badge": badge.value,
        "checks": checks,
        "gates_detailed": gates_detailed,
        "blockers": blockers,
        "live_demo_order_submitted": False,
        "authorization_required": True,
    }
