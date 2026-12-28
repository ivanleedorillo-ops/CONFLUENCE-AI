# CONFLUENCE AI V1.8 — Native MetaTrader 5 Integration

**Motto:** Imagine. Plan. Build.  
**Scope:** Local-first historical research + narrowly scoped, account-bound native MT5 **demo** execution via an isolated bridge. **Real-money execution is permanently prohibited in V1.8.**

---

## 1. Architectural Separation

CONFLUENCE AI enforces a strict two-layer separation between read-only market observation and demo execution:

1. **`MT5ReadOnlyAdapter` (`engine/adapters/mt5_readonly.py`):**
   - Strictly read-only (`READ_ONLY_ONLY = True`).
   - Used exclusively for historical data sync, coverage discovery, symbol metadata, quotes, and read-only diagnostics.
   - `order_send`, `order_check`, `positions_get`, `login`, and all account-mutating APIs remain permanently blocked in `FORBIDDEN_TRADING_MT5_CALLS`.
2. **Isolated Demo Execution Gateway + MQL5 Expert Advisor:**
   - Python side: `engine/execution/gateway.py` (`DemoExecutionGateway`), `engine/execution/bridge_protocol.py`, `engine/execution/grants.py`, `engine/execution/account.py`.
   - Terminal side: `mql5/ConfluenceAI_ExecutionBridge.mq5` (compiled locally with `MetaEditor64.exe` into `ConfluenceAI_ExecutionBridge.ex5`).
   - LLM agents NEVER receive a reference to `DemoExecutionGateway` or MT5 order APIs.

---

## 2. Native MQL5 Bridge & Local-Only IPC Security Model

`ConfluenceAI_ExecutionBridge.mq5` operates inside the dedicated demo MT5 terminal as the final execution authority:

- **Zero DLL imports:** Uses pure built-in MQL5 `CryptEncode(CRYPT_HASH_SHA256, ...)` implementing RFC 2104 HMAC-SHA256 and native `FileOpen`/`FileFindFirst` I/O inside `<MT5_DATA_PATH>\MQL5\Files\ConfluenceAI\`. Leave **Allow DLL imports** UNCHECKED.
- **Zero open network sockets:** No TCP/HTTP trading endpoint is exposed locally or remotely.
- **Versioned signed contract (`confluence-mt5-bridge-v1.8.2`):**
  - `inbox/<command_id>.cmd` — Python → EA full-field HMAC-SHA256 signed command covering ALL 21 execution-relevant fields (including `position_identifier`, `max_deviation_points`, `comment`, `strategy_version`, `signal_id`). Strict parser rejects protocol mismatches, duplicate keys, malformed lines, forbidden `|` delimiters, and expired or future-dated timestamps.
  - `state/active_grant.txt` — Python → EA HMAC-SHA256 signed active/revoked grant enforced directly inside the EA at the final execution boundary (`grant_id`, `session_id`, `ea_boot_id`, `account_fingerprint`, `authorized_symbol`, `permitted_actions_csv`, `expires_at_utc`, `max_positions`, `max_entries`). Every EA `OnInit()` mints a fresh `g_eaBootId`, deletes any pre-restart `active_grant.txt` (writing `state/grant_invalidated_on_restart.json`), and rejects stale-boot grants (`stale_boot_grant_rejected`).
  - `state/ea_instance.lock` + terminal-wide `GlobalVariableTemp("CAI_V182_LOCK_<SYMBOL>")` — Enforces a single executing EA instance per symbol; duplicate attachments fail immediately with `INIT_FAILED` (`state/duplicate_instance_blocked.json`).
  - `state/grant_reservations_<grant_id>.log` — Pre-dispatch durable entry capacity reservation ledger (`RESERVED` written BEFORE broker send; `accepted`/`submitted`/`uncertain_outcome` orders keep capacity reserved; only explicit clean rejections release slots).
  - `state/processed_intents.log`, `state/inflight_intent.txt`, `state/uncertain_quarantine.json`, `state/ea_positions.tsv`, `state/ea_ai_orders.log`, `state/consumed_signals.log` — Durable restart-safe EA ledgers enforcing duplicate `command_id`/`intent_id` rejection, retention of `inflight_intent.txt` until broker outcome + reservation + ownership + processed log + ACK all persist cleanly, persisted uncertain-outcome quarantine across restarts, fail-closed storage error halting (`g_storageFailClosed` / `storage_fail_closed_rejected`), durable AI position ownership, broker-evidence transaction correlation (replacing `g_inAiMutation`), netting collision rejection (`netting_collision_rejected`), and manual-takeover blocking (`manual_takeover_rejected`).
  - `outbox/<command_id>.ack.json` — EA → Python independently distinguishing ALL FIVE MT5 identifiers: `order_ticket`, `deal_ticket`, `position_ticket` (`POSITION_TICKET`), `position_identifier` (`POSITION_IDENTIFIER`), and `deal_position_id` (`DEAL_POSITION_ID`), explicit `submitted`/`accepted`/`partial_fill`/`filled`/`rejected`/`uncertain_outcome` states, and actual deal `commission`/`swap`/`fee` (or `null` when unknown — never fabricated `0.0`).
  - `state/heartbeat.json` — EA → Python periodic snapshot carrying `ea_boot_id`, `ea_chart_id`, `single_instance_locked`, `storage_fail_closed`, monotonic `heartbeat_seq`, `session_id`, `active_grant_id`, `heartbeat_utc` (from `TimeGMT()`, true OS UTC), raw `quote_time_msc` / `quote_time_utc` (**note V1.9.1 timestamp finding:** `latestTick.time` / `time_msc` encode broker server wall-clock time as a pseudo-Unix epoch; the legacy JSON key `quote_time_utc` appends `+00:00` onto server time and is explicitly treated as raw server wall-clock time in Python rather than true UTC), `open_positions` (both `position_ticket` and `position_identifier`), `pending_orders`, last 20 `recent_deals`, `emergency_stop_active`, and `uncertain_quarantine_active`.
  - `transactions/tx_<epoch>_<seq>.json` — Broker-evidence `OnTradeTransaction` stream (`deal_reason`, `deal_entry`, `correlated_ai_order`, `classification`, all 5 distinct IDs) and `account_switched` events.
  - `state/emergency_stop.json` — Fail-closed, restart-safe halt signal (unreadable/corrupted file fails closed to halted).
- **Known Security Limitations (Disclosed Honestly):**
  - Shared secret `bridge.key` relies on local Windows NTFS user permissions inside the operator's profile; anyone with local admin/user filesystem access to `MQL5/Files/ConfluenceAI/` could inspect it. Never share or commit `bridge.key`.
  - Account-switch race condition: Checking account state in Python before writing a command file is NOT atomic with `OrderSend`. CONFLUENCE AI mitigates this by revalidating `AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO` and `ComputeCurrentAccountFingerprint()` inside `ConfluenceAI_ExecutionBridge.mq5` immediately prior to every broker call AND recommends running a dedicated demo-only MT5 terminal instance.

---

## 3. Supported Broker Actions (Narrowly Scoped)

Only these explicit actions on AI-owned demo positions are permitted:

- `market_buy` (mandatory protective `stop_loss > 0` required)
- `market_sell` (mandatory protective `stop_loss > 0` required)
- `modify_sl` (cannot remove stop-loss; blocked if human took over position)
- `modify_tp` (blocked if human took over position)
- `close_position` (exact AI-owned ticket + magic only)
- `partial_close` (exact AI-owned ticket + magic only)
- `cancel_pending` (AI-owned pending order only)

Blanket account liquidation, arbitrary order types, and unmanaged position modifications are explicitly rejected on both Python and MQL5 sides.

---

## 4. Account Awareness & Continuous Switching Protection

- Demo status is NEVER inferred from account or server strings containing `"demo"`.
- Only official `ACCOUNT_TRADE_MODE_DEMO (0)` with verified connectivity and matching `account_fingerprint` + `terminal_identity` qualifies.
- Detection of `REAL (2)`, `CONTEST (1)`, `UNKNOWN`, server mismatch, or terminal switch immediately revokes all active `DemoSessionGrant` records, cancels queued undispatched intents, forces `REAL_ACCOUNT_READ_ONLY` (or non-executing mode), and requires fresh operator authorization.
- MT5 login passwords are NEVER requested, accepted, or stored; login numbers are masked (`****3456`) in UI and logs.

---

## 5. Exact Compilation & Attachment Procedure

### Compile locally with MetaEditor64
```powershell
& "C:\Program Files\MetaTrader 5\MetaEditor64.exe" `
  /compile:"C:\xampp\htdocs\CONFLUENCE-AI\mql5\ConfluenceAI_ExecutionBridge.mq5" `
  /log:"E:\CONFLUENCE-DATA\logs\mql5_compile.log"
```

### Live Non-Executing Demo Terminal Attachment Status (Verified V1.8.2 – V1.9.1)
Verified local DEMO terminal data directory (`MetaQuotes-Demo`, Build `6416`, `ACCOUNT_TRADE_MODE_DEMO`, `RETAIL_HEDGING`, `dlls_allowed = false`):
- Data path: `<MT5_DATA_PATH>` (dedicated local MetaQuotes-Demo profile)
- Deployed & attached EA: `MQL5\Experts\ConfluenceAI\ConfluenceAI_ExecutionBridge.ex5` (`161,552` bytes, `v1.8.2`, attached on `XAUUSD M1`, **`InpExecutionEnabled = false`**, `single_instance_locked = true`)
- Local IPC directory & key: `MQL5\Files\ConfluenceAI\` (`inbox\`, `outbox\`, `state\`, `transactions\`, local-only 64-hex `bridge.key` — never printed or committed)

Attachment / re-attachment procedure for operators:
1. Open the dedicated MetaTrader 5 **DEMO** terminal (`ACCOUNT_TRADE_MODE_DEMO = 0`).
2. Confirm **Tools → Options → Expert Advisors → Allow DLL imports** remains **UNCHECKED**.
3. In **Navigator → Expert Advisors → Refresh**, drag `ConfluenceAI\ConfluenceAI_ExecutionBridge` onto a single `XAUUSD` chart (duplicate instances are rejected with `INIT_FAILED`).
4. Verify `InpBridgeSubdir = "ConfluenceAI"`, `InpAuthorizedSymbol = "XAUUSD"`, `InpStrategyMagic = 180001`, and **`InpExecutionEnabled = false`**.
5. Verify live non-executing heartbeats and masked account synchronization via `.\scripts\lab-status.ps1` and `http://127.0.0.1:8000/#terminal`.
6. Do **not** set `InpExecutionEnabled = true` until all 9 pre-grant activation gates (including Gate #3 Clock & Market-Data Integrity) pass and a separate controlled Phase 18 demo smoke-test authorization is granted.
