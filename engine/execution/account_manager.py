"""V2.1 Account Management, Automatic Account-Switch Separation & Small-Balance Feasibility (Section 14).

NON-NEGOTIABLE GUARANTEES:
- Detects accounts ONLY via authoritative MT5 bridge fingerprint, server, terminal identity,
  and official ENUM_ACCOUNT_TRADE_MODE (`DEMO`, `CONTEST`, `REAL`, `UNKNOWN`).
- NEVER requests, accepts, logs, or persists MT5 passwords or raw login numbers.
- NEVER infers account identity from masked login strings alone.
- On account switch: revokes previous execution grants, cancels undispatched intents,
  preserves uncertain outcomes for reconciliation, suspends autonomous trading, preserves
  previous account journals, preserves global research memory, and requires fresh broker,
  clock-policy, risk-allocation, and authorization review.
- Switching back to a previously seen account NEVER restores an expired or revoked grant.
- Explicitly labels legacy journal records lacking an account fingerprint as
  `unattributed_legacy` instead of guessing ownership.
- Supports demo balances of any size ($100..$1,000,000) without EVER rounding lot sizes upward.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.execution.account import AccountTradeMode, MT5AccountSnapshot, compute_equity_allocation
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.journal import TradeJournalEntry
from engine.storage import ResearchStorage

SUPPORTED_EXECUTION_CURRENCIES = frozenset({"USD"})
REFERENCE_BALANCE_TIERS_USD = (100.0, 500.0, 1000.0, 5000.0, 10000.0, 100000.0, 1000000.0)


def evaluate_small_balance_feasibility(
    *,
    broker_balance: float,
    allocated_strategy_budget: float,
    risk_per_trade_pct: float = 0.5,
    stop_distance_price: float = 15.0,
    contract_size: float = 100.0,
    volume_min: float = 0.01,
    volume_step: float = 0.01,
    currency: str = "USD",
) -> dict[str, Any]:
    """Deterministically check whether minimum broker lot size fits within the authorized risk cap.

    NEVER rounds lot size upward to force a trade!
    """
    cur = str(currency or "USD").upper().strip()
    if cur not in SUPPORTED_EXECUTION_CURRENCIES:
        return {
            "trade_available": False,
            "code": "NO_TRADE_UNSUPPORTED_CURRENCY",
            "user_title": "Trade unavailable",
            "user_message": f"Account currency ({cur}) is not currently supported for automated XAUUSD risk sizing.",
            "effective_capital_usd": 0.0,
            "planned_risk_cash": 0.0,
            "min_lot_risk_cash": None,
            "computed_volume_lots": 0.0,
            "rounded_up_prohibited": True,
        }

    if not all(
        math.isfinite(x) and x > 0
        for x in (stop_distance_price, contract_size, volume_min, volume_step)
    ):
        return {
            "trade_available": False,
            "code": "NO_TRADE_INVALID_CONTRACT",
            "user_title": "Trade unavailable",
            "user_message": "Broker symbol contract metadata is incomplete or invalid.",
            "effective_capital_usd": 0.0,
            "planned_risk_cash": 0.0,
            "min_lot_risk_cash": None,
            "computed_volume_lots": 0.0,
            "rounded_up_prohibited": True,
        }

    if not math.isfinite(broker_balance) or broker_balance <= 0 or not math.isfinite(allocated_strategy_budget) or allocated_strategy_budget <= 0:
        return {
            "trade_available": False,
            "code": "NO_TRADE_INSUFFICIENT_RISK_BUDGET",
            "user_title": "Trade unavailable",
            "user_message": "The minimum trade size exceeds your selected risk limit.",
            "effective_capital_usd": 0.0,
            "planned_risk_cash": 0.0,
            "min_lot_risk_cash": round(volume_min * contract_size * stop_distance_price, 2),
            "computed_volume_lots": 0.0,
            "rounded_up_prohibited": True,
        }

    alloc = compute_equity_allocation(
        broker_equity=broker_balance,
        allocated_strategy_budget=allocated_strategy_budget,
        risk_per_trade_pct=min(max(risk_per_trade_pct, 0.0), 1.0),
        aggregate_risk_cap_pct=min(max(risk_per_trade_pct * 2.0, risk_per_trade_pct), 1.0),
        currency=cur,
    )
    risk_per_one_lot = contract_size * stop_distance_price
    min_lot_risk_cash = round(volume_min * risk_per_one_lot, 2)
    planned_cash = alloc.planned_cash_risk_per_trade

    raw_lots = planned_cash / risk_per_one_lot if risk_per_one_lot > 0 else 0.0
    floored_steps = math.floor((raw_lots + 1e-12) / volume_step)
    floored_lots = round(floored_steps * volume_step, 4)

    if floored_lots < volume_min or planned_cash < min_lot_risk_cash:
        return {
            "trade_available": False,
            "code": "NO_TRADE_MINIMUM_VOLUME",
            "user_title": "Trade unavailable",
            "user_message": "The minimum trade size exceeds your selected risk limit.",
            "effective_capital_usd": alloc.effective_risk_capital,
            "planned_risk_cash": round(planned_cash, 2),
            "min_lot_risk_cash": min_lot_risk_cash,
            "computed_volume_lots": 0.0,
            "volume_min": volume_min,
            "stop_distance_price": stop_distance_price,
            "rounded_up_prohibited": True,
        }

    return {
        "trade_available": True,
        "code": "SIZING_FEASIBLE",
        "user_title": "Position size within risk limit",
        "user_message": f"Computed size {floored_lots:.2f} lots stays within your ${planned_cash:.2f} per-trade risk limit.",
        "effective_capital_usd": alloc.effective_risk_capital,
        "planned_risk_cash": round(planned_cash, 2),
        "min_lot_risk_cash": min_lot_risk_cash,
        "computed_volume_lots": floored_lots,
        "volume_min": volume_min,
        "stop_distance_price": stop_distance_price,
        "rounded_up_prohibited": True,
    }


def summarize_account_separated_journal(
    entries: list[TradeJournalEntry],
    *,
    active_account_fingerprint: str | None,
) -> dict[str, Any]:
    """Separate journal entries cleanly without ever guessing ownership of legacy records."""
    active_entries: list[TradeJournalEntry] = []
    other_account_entries: list[TradeJournalEntry] = []
    unattributed_legacy_entries: list[TradeJournalEntry] = []

    for e in entries:
        fp = getattr(e, "account_fingerprint", None)
        if not fp:
            unattributed_legacy_entries.append(e)
        elif active_account_fingerprint and fp == active_account_fingerprint:
            active_entries.append(e)
        else:
            other_account_entries.append(e)

    def _bucket_pnl(items: list[TradeJournalEntry]) -> float:
        return round(
            sum(
                float(x.after_exit.net_realized_pnl)
                for x in items
                if x.status == "closed" and x.after_exit is not None
            ),
            2,
        )

    return {
        "active_account_fingerprint_short": active_account_fingerprint[:12] if active_account_fingerprint else None,
        "active_account_count": len(active_entries),
        "active_account_realized_pnl_usd": _bucket_pnl(active_entries),
        "other_accounts_count": len(other_account_entries),
        "other_accounts_realized_pnl_usd": _bucket_pnl(other_account_entries),
        "unattributed_legacy_count": len(unattributed_legacy_entries),
        "unattributed_legacy_realized_pnl_usd": _bucket_pnl(unattributed_legacy_entries),
        "unattributed_legacy_note": (
            "Historical records created before multi-account attribution are preserved verbatim "
            "as unattributed legacy records; ownership is never guessed."
        ),
    }


class AccountRegistryStore:
    """Persistent, non-secret account registry & switch-enforcement store under checkpoints/account_registry.json."""

    REGISTRY_REL = Path("checkpoints/account_registry.json")
    INTENTS_REL = Path("execution_events/execution_intents.json")
    QUARANTINE_REL = Path("checkpoints/gateway_uncertain_quarantine.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()

    def _default_state(self) -> dict[str, Any]:
        return {
            "schema_version": "v2.1-account-registry-v1",
            "current_account_fingerprint": None,
            "current_ea_boot_id": None,
            "autonomous_trading_suspended": True,
            "suspension_reason": "no_verified_session",
            "fresh_broker_verification_required": True,
            "fresh_clock_policy_verification_required": True,
            "fresh_risk_allocation_review_required": True,
            "fresh_authorization_required": True,
            "accounts": {},
            "switch_history": [],
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def load(self) -> dict[str, Any]:
        res = self.storage.read_json_safe(self.REGISTRY_REL)
        if not res["ok"] or not isinstance(res["data"], dict):
            return self._default_state()
        merged = self._default_state()
        merged.update(res["data"])
        if not isinstance(merged.get("accounts"), dict):
            merged["accounts"] = {}
        if not isinstance(merged.get("switch_history"), list):
            merged["switch_history"] = []
        return merged

    def _save(self, state: dict[str, Any]) -> dict[str, Any]:
        state["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.REGISTRY_REL, state, overwrite=True)
        return state

    def _cancel_undispatched_intents_and_preserve_uncertain(self, reason: str) -> dict[str, int]:
        """Cancel undispatched queued intents while preserving uncertain/open broker outcomes intact."""
        cancelled = 0
        uncertain_preserved = 0
        res = self.storage.read_json_safe(self.INTENTS_REL)
        if res["ok"] and isinstance(res["data"], dict) and isinstance(res["data"].get("intents"), dict):
            data = dict(res["data"])
            intents = dict(data["intents"])
            mutated = False
            now_iso = datetime.now(timezone.utc).isoformat()
            for iid, rec in list(intents.items()):
                if not isinstance(rec, dict):
                    continue
                st = str(rec.get("status") or "")
                if st in ("queued", "pending", "approved_undispatched"):
                    rec_copy = dict(rec)
                    rec_copy["status"] = "cancelled_account_switch"
                    rec_copy["cancelled_reason"] = reason
                    rec_copy["cancelled_at_utc"] = now_iso
                    intents[iid] = rec_copy
                    cancelled += 1
                    mutated = True
                elif st in ("unknown_outcome_quarantined", "uncertain_outcome", "dispatched"):
                    uncertain_preserved += 1
            if mutated:
                data["intents"] = intents
                self.storage.atomic_write_json(self.INTENTS_REL, data, overwrite=True)

        q_res = self.storage.read_json_safe(self.QUARANTINE_REL)
        if q_res["ok"] and isinstance(q_res["data"], dict) and bool(q_res["data"].get("quarantine_active")):
            uncertain_preserved = max(1, uncertain_preserved)

        return {
            "undispatched_intents_cancelled": cancelled,
            "uncertain_outcomes_preserved": uncertain_preserved,
        }

    def reconcile_observation(
        self,
        snapshot: MT5AccountSnapshot | None,
        *,
        ea_boot_id: str | None = None,
        symbol_spec: dict[str, Any] | None = None,
        heartbeat_fresh: bool = True,
        open_positions_count: int = 0,
        grant_store: DemoSessionGrantStore | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Reconcile current authoritative MT5 observation and enforce all Section 14 switch rules."""
        state = self.load()
        grants = grant_store or DemoSessionGrantStore(self.storage)
        now_iso = datetime.now(timezone.utc).isoformat()

        # Disconnected or stale heartbeat -> never fabricate connected state; revoke grants if previously active
        if snapshot is None or not snapshot.connected or not heartbeat_fresh:
            reason = "stale_heartbeat" if (snapshot is not None and not heartbeat_fresh) else "disconnected_terminal"
            revoked = grants.revoke_all_active(reason) if persist else 0
            intent_res = self._cancel_undispatched_intents_and_preserve_uncertain(reason) if persist else {
                "undispatched_intents_cancelled": 0,
                "uncertain_outcomes_preserved": 0,
            }
            state["autonomous_trading_suspended"] = True
            state["suspension_reason"] = reason
            if persist:
                self._save(state)
            return {
                "connected": False,
                "verified_demo": False,
                "account_switched": False,
                "boot_rotated": False,
                "reason": reason,
                "grants_revoked": revoked,
                **intent_res,
                "unresolved_exposure_warning": open_positions_count > 0 or intent_res["uncertain_outcomes_preserved"] > 0,
                "current_account": None,
                "state": state,
            }

        prev_fp = state.get("current_account_fingerprint")
        prev_rec = (state.get("accounts") or {}).get(prev_fp) if prev_fp else None
        prev_boot = state.get("current_ea_boot_id")

        # Authoritative switch detection uses fingerprint + server + terminal_identity + trade_mode (NEVER masked_login!)
        switched = bool(
            prev_fp is not None
            and (
                prev_fp != snapshot.account_fingerprint
                or (prev_rec and prev_rec.get("broker_server") != snapshot.server)
                or (prev_rec and prev_rec.get("terminal_identity") != snapshot.terminal_identity)
                or (prev_rec and prev_rec.get("trade_mode") != snapshot.trade_mode.value)
            )
        )
        boot_rotated = bool(prev_boot and ea_boot_id and prev_boot != ea_boot_id)
        non_demo = snapshot.trade_mode is not AccountTradeMode.DEMO
        unsupported_currency = snapshot.currency.upper() not in SUPPORTED_EXECUTION_CURRENCIES

        invalid_symbol_meta = False
        if symbol_spec is not None:
            cs = float(symbol_spec.get("contract_size") or 0.0)
            vmin = float(symbol_spec.get("volume_min") or 0.0)
            vstep = float(symbol_spec.get("volume_step") or 0.0)
            if cs <= 0 or vmin <= 0 or vstep <= 0:
                invalid_symbol_meta = True

        # Determine if grant revocation / suspension must trigger
        revoke_reason: str | None = None
        if snapshot.trade_mode is AccountTradeMode.REAL:
            revoke_reason = "real_account_detected"
        elif non_demo:
            revoke_reason = f"non_demo_account_detected:{snapshot.trade_mode.value.lower()}"
        elif switched:
            revoke_reason = "account_or_server_or_terminal_switched"
        elif boot_rotated:
            revoke_reason = "ea_bridge_boot_rotated"
        elif unsupported_currency:
            revoke_reason = f"unsupported_account_currency:{snapshot.currency}"
        elif invalid_symbol_meta:
            revoke_reason = "invalid_symbol_metadata"

        grants_revoked = 0
        intent_res = {"undispatched_intents_cancelled": 0, "uncertain_outcomes_preserved": 0}
        if revoke_reason is not None:
            if persist:
                grants_revoked = grants.revoke_all_active(revoke_reason)
                intent_res = self._cancel_undispatched_intents_and_preserve_uncertain(revoke_reason)
            state["autonomous_trading_suspended"] = True
            state["suspension_reason"] = revoke_reason
            state["fresh_broker_verification_required"] = True
            state["fresh_clock_policy_verification_required"] = True
            state["fresh_risk_allocation_review_required"] = True
            state["fresh_authorization_required"] = True

        accounts = dict(state.get("accounts") or {})
        existing = dict(accounts.get(snapshot.account_fingerprint) or {})
        allocated_budget = float(existing.get("allocated_strategy_budget_usd") or min(snapshot.balance or 10000.0, 10000.0))
        if allocated_budget < 100.0:
            allocated_budget = min(max(snapshot.balance, 100.0), 10000.0)
        risk_pct = float(existing.get("risk_per_trade_pct") or 0.5)

        verification_state = "VERIFIED_DEMO"
        if snapshot.trade_mode is AccountTradeMode.REAL:
            verification_state = "REAL_ACCOUNT_PROHIBITED"
        elif non_demo:
            verification_state = f"NON_DEMO_BLOCKED_{snapshot.trade_mode.value}"
        elif unsupported_currency:
            verification_state = "UNSUPPORTED_CURRENCY"
        elif invalid_symbol_meta:
            verification_state = "INVALID_SYMBOL_METADATA"
        elif switched or boot_rotated or state.get("fresh_broker_verification_required"):
            verification_state = "DEMO_AWAITING_OPERATOR_REVIEW"

        rec = {
            "account_fingerprint": snapshot.account_fingerprint,
            "account_fingerprint_short": snapshot.account_fingerprint[:12],
            "masked_login": snapshot.masked_login,
            "broker_server": snapshot.server,
            "terminal_identity": snapshot.terminal_identity,
            "trade_mode": snapshot.trade_mode.value,
            "margin_mode": snapshot.margin_mode.value,
            "currency": snapshot.currency,
            "leverage": snapshot.leverage,
            "last_balance": round(snapshot.balance, 2),
            "last_equity": round(snapshot.equity, 2),
            "last_free_margin": round(snapshot.free_margin, 2),
            "allocated_strategy_budget_usd": round(allocated_budget, 2),
            "risk_per_trade_pct": round(risk_pct, 3),
            "verification_state": verification_state,
            "first_seen_utc": existing.get("first_seen_utc") or now_iso,
            "last_seen_utc": now_iso,
            "seen_count": int(existing.get("seen_count") or 0) + 1,
        }
        accounts[snapshot.account_fingerprint] = rec
        state["accounts"] = accounts
        state["current_account_fingerprint"] = snapshot.account_fingerprint
        if ea_boot_id:
            state["current_ea_boot_id"] = ea_boot_id

        unresolved_exposure_warning = bool(
            (switched or non_demo or boot_rotated)
            and (open_positions_count > 0 or intent_res["uncertain_outcomes_preserved"] > 0)
        )

        if switched or boot_rotated or (prev_fp is None and non_demo):
            ev = {
                "occurred_at_utc": now_iso,
                "previous_fingerprint_short": prev_fp[:12] if prev_fp else None,
                "previous_trade_mode": prev_rec.get("trade_mode") if prev_rec else None,
                "new_fingerprint_short": snapshot.account_fingerprint[:12],
                "new_trade_mode": snapshot.trade_mode.value,
                "new_broker_server": snapshot.server,
                "reason": revoke_reason or "account_observed",
                "grants_revoked": grants_revoked,
                "undispatched_intents_cancelled": intent_res["undispatched_intents_cancelled"],
                "uncertain_outcomes_preserved": intent_res["uncertain_outcomes_preserved"],
                "unresolved_exposure_warning": unresolved_exposure_warning,
                "previous_journal_preserved": True,
                "global_research_memory_preserved": True,
            }
            history = list(state.get("switch_history") or [])
            history.append(ev)
            state["switch_history"] = history[-50:]

        if persist:
            self._save(state)

        feasibility = evaluate_small_balance_feasibility(
            broker_balance=snapshot.balance,
            allocated_strategy_budget=allocated_budget,
            risk_per_trade_pct=risk_pct,
            stop_distance_price=15.0,
            contract_size=float((symbol_spec or {}).get("contract_size") or 100.0),
            volume_min=float((symbol_spec or {}).get("volume_min") or 0.01),
            volume_step=float((symbol_spec or {}).get("volume_step") or 0.01),
            currency=snapshot.currency,
        )

        return {
            "connected": True,
            "verified_demo": snapshot.is_authoritatively_demo and not unsupported_currency and not invalid_symbol_meta,
            "account_switched": switched,
            "boot_rotated": boot_rotated,
            "non_demo_blocked": non_demo,
            "unsupported_currency": unsupported_currency,
            "invalid_symbol_metadata": invalid_symbol_meta,
            "reason": revoke_reason,
            "grants_revoked": grants_revoked,
            **intent_res,
            "unresolved_exposure_warning": unresolved_exposure_warning,
            "previous_journal_preserved": True,
            "global_research_memory_preserved": True,
            "small_balance_feasibility": feasibility,
            "current_account": rec,
            "state": state,
        }

    def verify_current_account(self, snapshot: MT5AccountSnapshot | None, *, heartbeat_fresh: bool = True) -> dict[str, Any]:
        """Explicit operator action: Verify Account (never permits real accounts or enables trading)."""
        if snapshot is None or not snapshot.connected or not heartbeat_fresh:
            return {
                "ok": False,
                "verified": False,
                "status": "DISCONNECTED",
                "message": "Connect MetaTrader 5 with an active execution bridge heartbeat before verifying the account.",
            }
        if snapshot.trade_mode is AccountTradeMode.REAL:
            return {
                "ok": False,
                "verified": False,
                "status": "REAL_ACCOUNT_READ_ONLY",
                "message": "Verification refused: Real-money MT5 accounts are permanently prohibited.",
            }
        if snapshot.trade_mode is not AccountTradeMode.DEMO:
            return {
                "ok": False,
                "verified": False,
                "status": f"NON_DEMO_{snapshot.trade_mode.value}",
                "message": f"Verification refused: Only official MetaTrader 5 DEMO accounts are supported (detected {snapshot.trade_mode.value}).",
            }
        if snapshot.currency.upper() not in SUPPORTED_EXECUTION_CURRENCIES:
            return {
                "ok": False,
                "verified": False,
                "status": "UNSUPPORTED_CURRENCY",
                "message": f"Unsupported account currency ({snapshot.currency}). Supported currency: USD.",
            }

        state = self.load()
        rec = dict((state.get("accounts") or {}).get(snapshot.account_fingerprint) or {})
        rec.update(
            {
                "account_fingerprint": snapshot.account_fingerprint,
                "account_fingerprint_short": snapshot.account_fingerprint[:12],
                "masked_login": snapshot.masked_login,
                "broker_server": snapshot.server,
                "terminal_identity": snapshot.terminal_identity,
                "trade_mode": snapshot.trade_mode.value,
                "margin_mode": snapshot.margin_mode.value,
                "currency": snapshot.currency,
                "last_balance": round(snapshot.balance, 2),
                "last_equity": round(snapshot.equity, 2),
                "last_free_margin": round(snapshot.free_margin, 2),
                "verification_state": "VERIFIED_DEMO",
                "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            }
        )
        state.setdefault("accounts", {})[snapshot.account_fingerprint] = rec
        state["current_account_fingerprint"] = snapshot.account_fingerprint
        state["fresh_broker_verification_required"] = False
        self._save(state)
        return {
            "ok": True,
            "verified": True,
            "status": "VERIFIED_DEMO",
            "message": f"Demo account {snapshot.masked_login} on {snapshot.server} verified. Automatic trading remains disabled until all strategy and safety gates pass.",
            "account": rec,
        }

    def configure_allocated_capital(
        self,
        *,
        allocated_strategy_budget_usd: float,
        risk_per_trade_pct: float = 0.5,
        broker_balance: float | None = None,
        currency: str = "USD",
    ) -> dict[str, Any]:
        """Persist per-account allocated capital configuration and compute honest sizing feasibility."""
        if not math.isfinite(allocated_strategy_budget_usd) or not (100.0 <= allocated_strategy_budget_usd <= 1_000_000.0):
            return {
                "ok": False,
                "message": "Allocated strategy capital must be between $100 and $1,000,000.",
            }
        if not math.isfinite(risk_per_trade_pct) or not (0.05 <= risk_per_trade_pct <= 1.0):
            return {
                "ok": False,
                "message": "Risk per trade must be between 0.05% and 1.00%.",
            }

        state = self.load()
        fp = state.get("current_account_fingerprint")
        eff_balance = broker_balance if (broker_balance is not None and broker_balance > 0) else allocated_strategy_budget_usd
        if fp and fp in (state.get("accounts") or {}):
            state["accounts"][fp]["allocated_strategy_budget_usd"] = round(allocated_strategy_budget_usd, 2)
            state["accounts"][fp]["risk_per_trade_pct"] = round(risk_per_trade_pct, 3)
            eff_balance = float(state["accounts"][fp].get("last_balance") or eff_balance)
            currency = str(state["accounts"][fp].get("currency") or currency)
        state["default_allocated_strategy_budget_usd"] = round(allocated_strategy_budget_usd, 2)
        state["default_risk_per_trade_pct"] = round(risk_per_trade_pct, 3)
        state["fresh_risk_allocation_review_required"] = False
        self._save(state)

        feasibility = evaluate_small_balance_feasibility(
            broker_balance=eff_balance,
            allocated_strategy_budget=allocated_strategy_budget_usd,
            risk_per_trade_pct=risk_per_trade_pct,
            currency=currency,
        )
        return {
            "ok": True,
            "allocated_strategy_budget_usd": round(allocated_strategy_budget_usd, 2),
            "risk_per_trade_pct": round(risk_per_trade_pct, 3),
            "small_balance_feasibility": feasibility,
            "message": (
                f"Allocated strategy capital updated to ${allocated_strategy_budget_usd:,.2f} ({risk_per_trade_pct:.2f}% risk/trade)."
                + (f" Note: {feasibility['user_message']}" if not feasibility["trade_available"] else "")
            ),
        }

    def build_public_summary(
        self,
        *,
        active_snapshot: MT5AccountSnapshot | None,
        journal_entries: list[TradeJournalEntry],
        symbol_spec: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return safe, sanitized Settings -> Trading Account view model (zero secrets, zero raw logins)."""
        state = self.load()
        current_fp = active_snapshot.account_fingerprint if active_snapshot else state.get("current_account_fingerprint")
        accounts_map = state.get("accounts") or {}
        current_rec = accounts_map.get(current_fp) if current_fp else None

        allocated_budget = float(
            (current_rec or {}).get("allocated_strategy_budget_usd")
            or state.get("default_allocated_strategy_budget_usd")
            or 10000.0
        )
        risk_pct = float(
            (current_rec or {}).get("risk_per_trade_pct")
            or state.get("default_risk_per_trade_pct")
            or 0.5
        )
        balance_val = float(active_snapshot.balance) if active_snapshot else float((current_rec or {}).get("last_balance") or allocated_budget)
        cur_val = active_snapshot.currency if active_snapshot else str((current_rec or {}).get("currency") or "USD")

        feasibility = evaluate_small_balance_feasibility(
            broker_balance=balance_val,
            allocated_strategy_budget=allocated_budget,
            risk_per_trade_pct=risk_pct,
            stop_distance_price=15.0,
            contract_size=float((symbol_spec or {}).get("contract_size") or 100.0),
            volume_min=float((symbol_spec or {}).get("volume_min") or 0.01),
            volume_step=float((symbol_spec or {}).get("volume_step") or 0.01),
            currency=cur_val,
        )

        # Tier matrix showing exact feasibility across example balances ($100..$1,000,000)
        balance_tier_matrix = [
            {
                "balance_usd": tier,
                **evaluate_small_balance_feasibility(
                    broker_balance=tier,
                    allocated_strategy_budget=min(tier, allocated_budget),
                    risk_per_trade_pct=risk_pct,
                    stop_distance_price=15.0,
                    currency="USD",
                ),
            }
            for tier in REFERENCE_BALANCE_TIERS_USD
        ]

        previous_accounts = sorted(
            [
                {
                    "account_fingerprint_short": v.get("account_fingerprint_short") or k[:12],
                    "masked_login": v.get("masked_login") or "****",
                    "broker_server": v.get("broker_server") or "Unknown",
                    "trade_mode": v.get("trade_mode") or "UNKNOWN",
                    "currency": v.get("currency") or "USD",
                    "last_balance": v.get("last_balance"),
                    "allocated_strategy_budget_usd": v.get("allocated_strategy_budget_usd"),
                    "verification_state": v.get("verification_state") or "UNVERIFIED",
                    "first_seen_utc": v.get("first_seen_utc"),
                    "last_seen_utc": v.get("last_seen_utc"),
                    "is_current": (k == current_fp),
                }
                for k, v in accounts_map.items()
                if isinstance(v, dict)
            ],
            key=lambda x: str(x.get("last_seen_utc") or ""),
            reverse=True,
        )

        journal_sep = summarize_account_separated_journal(
            journal_entries,
            active_account_fingerprint=current_fp,
        )

        return {
            "schema_version": "v2.1-account-management-v1",
            "password_storage_prohibited": True,
            "real_account_execution_prohibited": True,
            "cent_account_execution_supported": False,
            "current_account_fingerprint_short": current_fp[:12] if current_fp else None,
            "verification_state": (current_rec or {}).get("verification_state") or ("DISCONNECTED" if active_snapshot is None else "DEMO_AWAITING_OPERATOR_REVIEW"),
            "allocated_strategy_budget_usd": round(allocated_budget, 2),
            "risk_per_trade_pct": round(risk_pct, 3),
            "fresh_broker_verification_required": bool(state.get("fresh_broker_verification_required", True)),
            "fresh_clock_policy_verification_required": bool(state.get("fresh_clock_policy_verification_required", True)),
            "fresh_risk_allocation_review_required": bool(state.get("fresh_risk_allocation_review_required", True)),
            "fresh_authorization_required": bool(state.get("fresh_authorization_required", True)),
            "small_balance_feasibility": feasibility,
            "balance_tier_examples": balance_tier_matrix,
            "previous_accounts": previous_accounts,
            "recent_switches": (state.get("switch_history") or [])[-10:],
            "journal_separation": journal_sep,
            "data_separation_policy": {
                "global_research_knowledge": [
                    "Historical market library (checksummed Parquet archives)",
                    "Reviewed research memory and correction overlays",
                    "Strategy development lineage and failure taxonomy",
                    "Archived experimental records (Operations 06–08, Genesis I–III)",
                ],
                "account_specific_evidence": [
                    "Broker trades, positions, deals, and realized P&L",
                    "Manual interventions and execution costs",
                    "Execution grants and account-specific incidents",
                ],
                "account_specific_configuration": [
                    "Allocated strategy capital and risk per trade",
                    "Account currency, leverage, margin, and contract specifications",
                    "Account-bound clock policy and approved session config",
                ],
            },
            "how_to_switch_accounts_steps": [
                "Open MetaTrader 5 directly on your computer and log into the desired DEMO account.",
                "Never enter your MetaTrader 5 password into CONFLUENCE AI.",
                "Ensure ConfluenceAI_ExecutionBridge is attached to an XAUUSD M1 chart with InpExecutionEnabled=false.",
                "Return here and click Detect Current Account — previous execution grants revoke automatically while your research knowledge and prior account history stay preserved.",
                "Click Verify Account and review your allocated strategy capital before requesting any future demo session.",
            ],
        }
