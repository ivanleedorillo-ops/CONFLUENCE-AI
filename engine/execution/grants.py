"""Account-bound, terminal-bound, strategy-bound, time-limited Demo Session Grants (Phase 13).

NON-NEGOTIABLE RULES:
- Authorization is NEVER carried across account switches or permanent process restarts.
- UI operating mode alone NEVER authorizes demo execution.
- Every broker mutation must validate an active, unexpired, matching `DemoSessionGrant`.
- Emergency stop, account switch, terminal change, or restart revokes active grants permanently.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.execution.account import AccountTradeMode, MT5AccountSnapshot
from engine.storage import ResearchStorage

SUPPORTED_DEMO_ACTIONS: frozenset[str] = frozenset(
    {
        "market_buy",
        "market_sell",
        "modify_sl",
        "modify_tp",
        "close_position",
        "partial_close",
        "cancel_pending",
    }
)

GrantStatus = Literal["active", "revoked", "expired", "completed"]

# Unique identifier for the current OS process runtime so restarts invalidate old active grants
CURRENT_PROCESS_BOOT_ID: str = f"boot-{os.getpid()}-{uuid.uuid4().hex[:12]}"


def compute_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class DemoSessionGrant(BaseModel):
    """Immutable-binding single-session authorization grant for native MT5 demo execution."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    grant_id: str
    session_id: str
    account_fingerprint: str = Field(min_length=64, max_length=64)
    masked_login: str = Field(min_length=2, max_length=32)
    broker_server: str = Field(min_length=1, max_length=128)
    terminal_identity: str = Field(min_length=1, max_length=256)
    authorized_symbol: str = Field(min_length=3, max_length=32)
    strategy_version: str = Field(min_length=1, max_length=128)
    strategy_fingerprint: str = Field(min_length=64, max_length=64)
    risk_config_fingerprint: str = Field(min_length=64, max_length=64)
    equity_allocation_usd: float = Field(gt=0.0)
    max_positions: int = Field(default=1, ge=1, le=5)
    max_entries: int = Field(default=1, ge=1, le=100)
    max_volume_lots: float = Field(default=100.0, gt=0.0, le=100.0)
    entries_used: int = Field(default=0, ge=0)
    entries_reserved: int = Field(default=0, ge=0)
    reserved_intent_ids: list[str] = Field(default_factory=list)
    ea_boot_id: str = Field(default="", max_length=96)
    permitted_actions: list[str]
    issued_at_utc: str
    expires_at_utc: str
    process_boot_id: str
    operator_confirmation_note: str = Field(min_length=3, max_length=240)
    status: GrantStatus = "active"
    revoked_at_utc: str | None = None
    revocation_reason: str | None = None

    def is_expired(self, now_utc: datetime | None = None) -> bool:
        ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        exp = datetime.fromisoformat(self.expires_at_utc).astimezone(timezone.utc)
        return ref >= exp


class DemoGrantError(PermissionError):
    """Raised when a demo execution grant is absent, mismatched, expired, or revoked."""


class DemoSessionGrantStore:
    """Persistent, atomic store for V1.8 demo execution session grants."""

    STORE_REL_PATH = Path("trading_sessions/demo_session_grants.json")

    def __init__(
        self,
        storage: ResearchStorage,
        *,
        boot_id: str | None = None,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.boot_id = boot_id or CURRENT_PROCESS_BOOT_ID
        self.path = self.storage.resolve_safe_path(self.STORE_REL_PATH)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": 1, "grants": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("grants"), list):
                raise ValueError("Corrupted demo grant store structure.")
            return raw
        except Exception as exc:
            raise DemoGrantError(f"Fail-closed: unable to read demo grant store: {exc}") from exc

    def _save(self, payload: dict[str, Any]) -> None:
        self.storage.atomic_write_json(self.STORE_REL_PATH, payload, overwrite=True)

    def list_grants(self) -> list[DemoSessionGrant]:
        data = self._load()
        return [DemoSessionGrant(**item) for item in data["grants"]]

    def get(self, grant_id: str) -> DemoSessionGrant | None:
        for g in self.list_grants():
            if g.grant_id == grant_id:
                return g
        return None

    def active_grants(self, now_utc: datetime | None = None) -> list[DemoSessionGrant]:
        return [
            g
            for g in self.list_grants()
            if g.status == "active" and not g.is_expired(now_utc) and g.process_boot_id == self.boot_id
        ]

    def issue(
        self,
        *,
        session_id: str,
        account: MT5AccountSnapshot,
        authorized_symbol: str,
        strategy_version: str,
        strategy_fingerprint: str,
        risk_config_fingerprint: str,
        equity_allocation_usd: float,
        duration_seconds: int = 3600,
        max_positions: int = 1,
        max_entries: int = 1,
        max_volume_lots: float = 100.0,
        ea_boot_id: str = "",
        require_bound_ea_boot_id: bool = False,
        permitted_actions: list[str] | None = None,
        operator_confirmation_note: str = "Explicit operator demo authorization",
        clock_verified: bool = False,
        strategy_approved_for_demo: bool = False,
        emergency_stopped: bool = False,
        now_utc: datetime | None = None,
    ) -> DemoSessionGrant:
        """Issue one narrowly scoped, account-bound demo grant after validating every gate."""
        if emergency_stopped:
            raise DemoGrantError("Cannot issue demo grant while emergency stop is active.")
        if account.trade_mode is AccountTradeMode.REAL:
            raise DemoGrantError("PROHIBITED: Cannot issue execution grant for a REAL account.")
        if not account.is_authoritatively_demo:
            raise DemoGrantError(
                f"Cannot issue demo grant: account trade_mode={account.trade_mode.value}, connected={account.connected}."
            )
        if not clock_verified:
            raise DemoGrantError(
                "Cannot issue demo grant while market clock integrity is unverified or quarantined."
            )
        if not strategy_approved_for_demo:
            raise DemoGrantError(
                "Cannot issue demo grant: strategy has not passed required DEMO_CANDIDATE lifecycle validation."
            )
        if require_bound_ea_boot_id and not ea_boot_id.strip():
            raise DemoGrantError(
                "Cannot issue live demo grant without final verified ea_boot_id (enable EA inputs/permissions first, then bind grant to the resulting ea_boot_id)."
            )
        if duration_seconds < 60 or duration_seconds > 28800:
            raise ValueError("Demo grant duration must be between 60s and 28,800s (8 hours).")

        actions = list(permitted_actions or ["market_buy", "market_sell", "modify_sl", "modify_tp", "close_position"])
        invalid_actions = set(actions) - SUPPORTED_DEMO_ACTIONS
        if invalid_actions or not actions:
            raise ValueError(f"Unsupported permitted actions: {sorted(invalid_actions)}")

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        data = self._load()

        # Prevent overlapping active grants for the same session or account
        for existing in data["grants"]:
            if existing.get("status") == "active":
                existing["status"] = "revoked"
                existing["revoked_at_utc"] = now.isoformat()
                existing["revocation_reason"] = "superseded_by_new_grant"

        grant = DemoSessionGrant(
            grant_id=f"dgrant-{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            account_fingerprint=account.account_fingerprint,
            masked_login=account.masked_login,
            broker_server=account.server,
            terminal_identity=account.terminal_identity,
            authorized_symbol=authorized_symbol.upper().strip(),
            strategy_version=strategy_version,
            strategy_fingerprint=strategy_fingerprint,
            risk_config_fingerprint=risk_config_fingerprint,
            equity_allocation_usd=round(float(equity_allocation_usd), 2),
            max_positions=max_positions,
            max_entries=max_entries,
            max_volume_lots=round(float(max_volume_lots), 6),
            entries_used=0,
            entries_reserved=0,
            reserved_intent_ids=[],
            ea_boot_id=ea_boot_id.strip(),
            permitted_actions=sorted(set(actions)),
            issued_at_utc=now.isoformat(),
            expires_at_utc=(now + timedelta(seconds=duration_seconds)).isoformat(),
            process_boot_id=self.boot_id,
            operator_confirmation_note=operator_confirmation_note.strip(),
            status="active",
        )
        data["grants"].append(grant.model_dump())
        self._save(data)
        return grant

    def validate_for_mutation(
        self,
        *,
        grant_id: str,
        session_id: str,
        account: MT5AccountSnapshot,
        symbol: str,
        action: str,
        strategy_fingerprint: str,
        risk_config_fingerprint: str,
        emergency_stopped: bool = False,
        is_new_entry: bool = False,
        requested_volume: float | None = None,
        expected_ea_boot_id: str | None = None,
        now_utc: datetime | None = None,
    ) -> DemoSessionGrant:
        """Validate all bindings immediately before a broker mutation. Fails closed on any mismatch."""
        if emergency_stopped:
            self.revoke_all_active("emergency_stop_active", now_utc=now_utc)
            raise DemoGrantError("BLOCKED: Emergency stop is active; all demo grants revoked.")

        if account.trade_mode is AccountTradeMode.REAL:
            self.revoke_all_active("real_account_detected", now_utc=now_utc)
            raise DemoGrantError("BLOCKED: Real account detected; real-money execution is prohibited.")

        if not account.is_authoritatively_demo:
            self.revoke_all_active(f"non_demo_account:{account.trade_mode.value}", now_utc=now_utc)
            raise DemoGrantError(f"BLOCKED: Account is not authoritatively DEMO ({account.trade_mode.value}).")

        grant = self.get(grant_id)
        if grant is None:
            raise DemoGrantError(f"BLOCKED: Demo grant [{grant_id}] does not exist.")
        if grant.status != "active":
            raise DemoGrantError(f"BLOCKED: Demo grant [{grant_id}] status is [{grant.status}].")
        if grant.process_boot_id != self.boot_id:
            self.revoke(grant_id, "process_restarted_authorization_invalidated", now_utc=now_utc)
            raise DemoGrantError(
                f"BLOCKED: Demo grant [{grant_id}] was issued in a previous process lifetime; fresh authorization required."
            )
        if expected_ea_boot_id is not None and expected_ea_boot_id.strip() != "":
            if grant.ea_boot_id and grant.ea_boot_id != expected_ea_boot_id.strip():
                self.revoke(grant_id, "ea_restarted_stale_grant", now_utc=now_utc)
                raise DemoGrantError(
                    f"BLOCKED: EA or terminal restarted (grant ea_boot_id={grant.ea_boot_id} != live {expected_ea_boot_id}); stale grant revoked."
                )
        if grant.is_expired(now_utc):
            self._mark_expired(grant_id, now_utc=now_utc)
            raise DemoGrantError(f"BLOCKED: Demo grant [{grant_id}] has expired.")
        if grant.session_id != session_id:
            raise DemoGrantError("BLOCKED: Grant session_id mismatch.")
        if grant.account_fingerprint != account.account_fingerprint:
            self.revoke(grant_id, "account_fingerprint_mismatch", now_utc=now_utc)
            raise DemoGrantError("BLOCKED: Account fingerprint mismatch; grant revoked.")
        if grant.terminal_identity.strip().lower() != account.terminal_identity.strip().lower():
            self.revoke(grant_id, "terminal_identity_mismatch", now_utc=now_utc)
            raise DemoGrantError("BLOCKED: Terminal identity mismatch; grant revoked.")
        if grant.authorized_symbol != symbol.upper().strip():
            raise DemoGrantError(
                f"BLOCKED: Symbol [{symbol}] not authorized by grant [{grant.authorized_symbol}]."
            )
        if grant.strategy_fingerprint != strategy_fingerprint:
            self.revoke(grant_id, "strategy_fingerprint_drift", now_utc=now_utc)
            raise DemoGrantError("BLOCKED: Frozen strategy fingerprint changed; grant revoked.")
        if grant.risk_config_fingerprint != risk_config_fingerprint:
            self.revoke(grant_id, "risk_config_fingerprint_drift", now_utc=now_utc)
            raise DemoGrantError("BLOCKED: Risk configuration fingerprint changed; grant revoked.")
        if action not in SUPPORTED_DEMO_ACTIONS or action not in grant.permitted_actions:
            raise DemoGrantError(f"BLOCKED: Action [{action}] is not permitted by grant [{grant_id}].")
        if is_new_entry and (grant.entries_used + grant.entries_reserved) >= grant.max_entries:
            raise DemoGrantError(
                f"BLOCKED: Grant [{grant_id}] reached maximum permitted entries "
                f"(used={grant.entries_used} + reserved={grant.entries_reserved} >= max={grant.max_entries})."
            )
        if requested_volume is not None and float(requested_volume) > grant.max_volume_lots + 1e-9:
            raise DemoGrantError(
                f"BLOCKED: Requested volume ({float(requested_volume):.4f}) exceeds signed grant max_volume_lots ({grant.max_volume_lots:.4f})."
            )
        return grant

    def bind_ea_boot_id(
        self,
        grant_id: str,
        ea_boot_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> DemoSessionGrant:
        """Bind a live EA boot identity once; revoke immediately if a restart changed ea_boot_id."""
        boot = ea_boot_id.strip()
        if not boot:
            raise DemoGrantError("Cannot bind empty ea_boot_id.")
        data = self._load()
        for item in data["grants"]:
            if item["grant_id"] == grant_id:
                existing = str(item.get("ea_boot_id") or "").strip()
                if existing and existing != boot:
                    self.revoke(grant_id, "ea_restarted_stale_grant", now_utc=now_utc)
                    raise DemoGrantError(
                        f"BLOCKED: EA restarted (bound={existing} != live={boot}); stale grant [{grant_id}] revoked."
                    )
                if not existing:
                    item["ea_boot_id"] = boot
                    self._save(data)
                return DemoSessionGrant(**item)
        raise DemoGrantError(f"Grant [{grant_id}] not found.")

    def reserve_entry_slot(self, grant_id: str, intent_id: str) -> DemoSessionGrant:
        """Reserve entry capacity BEFORE broker dispatch (covers accepted-but-unfilled & uncertain orders)."""
        data = self._load()
        for item in data["grants"]:
            if item["grant_id"] == grant_id:
                if item.get("status") != "active":
                    raise DemoGrantError(f"Cannot reserve slot: grant [{grant_id}] is {item.get('status')}.")
                reserved_ids = list(item.get("reserved_intent_ids") or [])
                if intent_id in reserved_ids:
                    return DemoSessionGrant(**item)
                used = int(item.get("entries_used", 0))
                max_ent = int(item.get("max_entries", 1))
                if used + len(reserved_ids) >= max_ent:
                    raise DemoGrantError(
                        f"BLOCKED: Grant [{grant_id}] entry capacity exhausted "
                        f"(used={used}, reserved={len(reserved_ids)}, max={max_ent})."
                    )
                reserved_ids.append(intent_id)
                item["reserved_intent_ids"] = reserved_ids
                item["entries_reserved"] = len(reserved_ids)
                updated = DemoSessionGrant(**item)
                self._save(data)
                return updated
        raise DemoGrantError(f"Grant [{grant_id}] not found.")

    def confirm_entry_reservation(self, grant_id: str, intent_id: str) -> DemoSessionGrant:
        """Convert a pre-dispatch reservation into a confirmed used entry upon fill/partial fill."""
        data = self._load()
        for item in data["grants"]:
            if item["grant_id"] == grant_id:
                reserved_ids = list(item.get("reserved_intent_ids") or [])
                if intent_id in reserved_ids:
                    reserved_ids.remove(intent_id)
                item["reserved_intent_ids"] = reserved_ids
                item["entries_reserved"] = len(reserved_ids)
                item["entries_used"] = int(item.get("entries_used", 0)) + 1
                updated = DemoSessionGrant(**item)
                self._save(data)
                return updated
        raise DemoGrantError(f"Grant [{grant_id}] not found.")

    def release_entry_reservation(self, grant_id: str, intent_id: str) -> DemoSessionGrant:
        """Release a pre-dispatch reservation ONLY after explicit non-fill rejection or reconciliation."""
        data = self._load()
        for item in data["grants"]:
            if item["grant_id"] == grant_id:
                reserved_ids = list(item.get("reserved_intent_ids") or [])
                if intent_id in reserved_ids:
                    reserved_ids.remove(intent_id)
                    item["reserved_intent_ids"] = reserved_ids
                    item["entries_reserved"] = len(reserved_ids)
                    self._save(data)
                return DemoSessionGrant(**item)
        raise DemoGrantError(f"Grant [{grant_id}] not found.")

    def record_entry_used(self, grant_id: str) -> DemoSessionGrant:
        data = self._load()
        updated = None
        for item in data["grants"]:
            if item["grant_id"] == grant_id:
                item["entries_used"] = int(item.get("entries_used", 0)) + 1
                updated = DemoSessionGrant(**item)
                break
        if updated is None:
            raise DemoGrantError(f"Grant [{grant_id}] not found.")
        self._save(data)
        return updated

    def revoke(self, grant_id: str, reason: str, *, now_utc: datetime | None = None) -> bool:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        data = self._load()
        changed = False
        for item in data["grants"]:
            if item["grant_id"] == grant_id and item.get("status") == "active":
                item["status"] = "revoked"
                item["revoked_at_utc"] = now
                item["revocation_reason"] = reason
                changed = True
        if changed:
            self._save(data)
        return changed

    def _mark_expired(self, grant_id: str, *, now_utc: datetime | None = None) -> None:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        data = self._load()
        for item in data["grants"]:
            if item["grant_id"] == grant_id and item.get("status") == "active":
                item["status"] = "expired"
                item["revoked_at_utc"] = now
                item["revocation_reason"] = "grant_expired"
        self._save(data)

    def revoke_all_active(self, reason: str, *, now_utc: datetime | None = None) -> int:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        data = self._load()
        count = 0
        for item in data["grants"]:
            if item.get("status") == "active":
                item["status"] = "revoked"
                item["revoked_at_utc"] = now
                item["revocation_reason"] = reason
                count += 1
        if count:
            self._save(data)
        return count

    def revoke_stale_from_prior_boots(self, *, now_utc: datetime | None = None) -> int:
        """Called on process startup so prior-process grants can NEVER survive restarts."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        data = self._load()
        count = 0
        for item in data["grants"]:
            if item.get("status") == "active" and item.get("process_boot_id") != self.boot_id:
                item["status"] = "revoked"
                item["revoked_at_utc"] = now
                item["revocation_reason"] = "process_restart_revocation"
                count += 1
        if count:
            self._save(data)
        return count
