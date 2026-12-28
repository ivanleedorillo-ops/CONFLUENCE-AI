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
- **Versioned signed contract (`confluence-mt5-bridge-v1`):**
  - `inbox/<command_id>.cmd` — Python → EA signed command envelope containing `command_id`, `intent_id`, `session_id`, `grant_id`, `action`, `symbol`, `expected_trade_mode=DEMO`, `expected_account_fingerprint`, `magic_number`, `volume`, `stop_loss`, `take_profit`, `position_ticket`, `issued_at_utc`, `expires_at_utc`, and `hmac_sha256`.
  - `outbox/<command_id>.ack.json` — EA → Python authoritative broker retcode, order/deal/position ticket, executed price/volume, and live account trade-mode confirmation.
  - `state/heartbeat.json` — EA → Python periodic terminal/account/quote/open-position snapshot (masked login only).
  - `transactions/tx_<epoch>_<seq>.json` — EA `OnTradeTransaction` stream for immediate human-intervention detection.
  - `state/emergency_stop.json` — Immediate halt signal.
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

### Attach to dedicated DEMO MT5 terminal
1. Copy `C:\xampp\htdocs\CONFLUENCE-AI\mql5\ConfluenceAI_ExecutionBridge.ex5` to `<MT5_DATA_PATH>\MQL5\Experts\ConfluenceAI\`.
2. Create a 64-hex-character shared key in `<MT5_DATA_PATH>\MQL5\Files\ConfluenceAI\bridge.key` and mirror it in `E:\CONFLUENCE-DATA\checkpoints\mt5_bridge.key`.
3. Open a dedicated **DEMO** MT5 account (`XAUUSD` chart) and drag `ConfluenceAI_ExecutionBridge` onto the chart.
4. Confirm **Allow DLL imports** is **OFF**, `InpAuthorizedSymbol = "XAUUSD"`, `InpStrategyMagic = 180001`, and `InpExecutionEnabled = false` initially.
5. Verify heartbeats appear in `MQL5\Files\ConfluenceAI\state\heartbeat.json` with `"account_trade_mode":"DEMO"` before requesting any separately authorized demo session.
