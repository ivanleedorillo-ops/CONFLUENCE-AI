# CONFLUENCE AI V1.8 — Human Intervention & Trade Ownership

**Module:** `engine/execution/intervention.py` (`PositionOwnershipRegistry`) + `mql5/ConfluenceAI_ExecutionBridge.mq5` (`OnTradeTransaction`)

---

## 1. Fundamental Principle: Human Authority Always Overrides AI

The owner can manage any AI-created demo position directly inside the native MetaTrader 5 desktop or mobile interface at any time. CONFLUENCE AI treats manual human actions as authoritative overrides and NEVER fights, reverts, or reopens a human-managed trade.

---

## 2. Durable Trade Ownership Registry

CONFLUENCE AI never relies solely on magic numbers or broker comments. Every AI-opened position is persisted in `E:\CONFLUENCE-DATA\trading_sessions\position_ownership_registry.json` and MariaDB `position_ownerships` with:

- Dedicated `magic_number` (`180001`)
- `strategy_version`
- `position_ticket`, `order_ticket`, `deal_ticket`
- `intent_id`, `session_id`, `signal_id`
- Immutable `original_ai_intention` (volume, entry, SL, TP, planned risk)
- Live `ownership` (`AI_OWNED`, `MANUAL_UNMANAGED`, `MANUAL_TAKEOVER`)
- Live `management_status` (`AI_MANAGED`, `MANUAL_OVERRIDE_SUSPENDED`, `CLOSED`)

Unrelated manually created positions (not in the durable registry) are classified as `MANUAL_UNMANAGED` and are NEVER modified or closed by CONFLUENCE AI.

---

## 3. Supported Manual Interventions & System Responses

| Manual MT5 Action | Detection & Response |
|---|---|
| **Manual Close / Take Profit** | Classifies exit as `MANUAL_CLOSE`, records original AI intent vs. human action, marks `signal_id` consumed so the active signal NEVER immediately reopens the trade. |
| **Manual Partial Close** | Classifies `MANUAL_PARTIAL_CLOSE`, sets `ownership = MANUAL_TAKEOVER` & `management_status = MANUAL_OVERRIDE_SUSPENDED`; AI stops modifying the position. |
| **Manual Stop-Loss Edit / Breakeven Move** | Classifies `MANUAL_STOP_MODIFICATION` (flags `moved_to_breakeven = true` when moved to entry), suspends AI management to honor human stop placement. |
| **Manual Take-Profit Edit** | Classifies `MANUAL_TARGET_MODIFICATION`, suspends AI management of the position. |
| **Manual Protective Stop Removal (`SL = 0`)** | Emits CRITICAL operator alert and **suspends new AI entries**, while refusing to silently re-add or modify the human-controlled position. |
| **Manual Exposure Increase** | Emits CRITICAL operator alert and **suspends new AI entries** without touching the human-controlled position. |

---

## 4. Hedging vs. Netting Accounts

- **Hedging (`ACCOUNT_MARGIN_MODE_RETAIL_HEDGING`):** Each AI ticket is tracked independently alongside manual positions.
- **Netting (`ACCOUNT_MARGIN_MODE_RETAIL_NETTING`):** Before submitting any AI entry on `XAUUSD`, `check_netting_collision()` inspects open broker positions. If manual/unmanaged exposure already exists on the symbol, AI entry is **BLOCKED** (`BLOCKED_NETTING_MANUAL_EXPOSURE`) so AI never merges into or alters manual exposure.

---

## 5. Outcome Attribution & Performance Separation

Outcomes are categorized across 9 distinct classes (`AI_STRATEGY_EXIT`, `STOP_LOSS_EXIT`, `TAKE_PROFIT_EXIT`, `MANUAL_CLOSE`, `MANUAL_PARTIAL_CLOSE`, `MANUAL_STOP_MODIFICATION`, `MANUAL_TARGET_MODIFICATION`, `BROKER_FORCED_EXIT`, `UNKNOWN_EXIT`). Manually intervened trades are reported in a dedicated **`native_demo_manually_modified`** bucket and marked `memory_eligible = false` so human decisions are never falsely credited or blamed on pure AI strategy rules.
