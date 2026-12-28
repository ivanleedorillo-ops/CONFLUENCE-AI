# CONFLUENCE AI V1.8 — Native MetaTrader 5 Execution Bridge (`ConfluenceAI_ExecutionBridge.mq5`)

## Architecture & Security Model

- **Zero DLL imports required:** Uses pure built-in MQL5 `CryptEncode(CRYPT_HASH_SHA256, ...)` for RFC 2104 HMAC-SHA256 command authentication and native `FileOpen` / `FileFindFirst` IPC inside `MQL5/Files/ConfluenceAI/`.
- **Zero open network ports:** All communication occurs strictly through local filesystem atomic files on the operator's Windows machine.
- **Authoritative DEMO-only check inside MT5:** Revalidates `AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO` and the SHA-256 `account_fingerprint` immediately before EVERY `OrderSend`, `PositionModify`, `PositionClose`, `PositionClosePartial`, or `OrderDelete`. Real, contest, and unknown accounts are rejected with `account_mode_rejected`.
- **Safe defaults:** `InpExecutionEnabled = false` by default. Simply compiling or attaching the EA does NOT authorize or execute orders.
- **Mandatory protective stop:** Any `market_buy` or `market_sell` command with `stop_loss <= 0` is rejected inside the EA.
- **Human intervention telemetry:** `OnTradeTransaction` writes structured transaction events into `MQL5/Files/ConfluenceAI/transactions/` and updates `state/heartbeat.json` so CONFLUENCE AI immediately detects manual closes, partial closes, SL/TP changes, and breakeven moves.

## Local Compilation (MetaEditor64)

```powershell
& "C:\Program Files\MetaTrader 5\MetaEditor64.exe" `
  /compile:"C:\xampp\htdocs\CONFLUENCE-AI\mql5\ConfluenceAI_ExecutionBridge.mq5" `
  /log:"E:\CONFLUENCE-DATA\logs\mql5_compile.log"
```

## Attachment Procedure (Operator-Controlled)

1. Copy `ConfluenceAI_ExecutionBridge.ex5` into your dedicated **demo** MT5 terminal's `MQL5\Experts\ConfluenceAI\` folder.
2. Generate a local-only shared secret file at `<MT5_DATA_PATH>\MQL5\Files\ConfluenceAI\bridge.key` and mirror the same secret at `E:\CONFLUENCE-DATA\checkpoints\mt5_bridge.key` (never commit either file).
3. Attach `ConfluenceAI_ExecutionBridge` to an `XAUUSD` chart on your verified **DEMO** account.
4. Keep **Allow DLL imports** **UNCHECKED**.
5. Keep `InpExecutionEnabled = false` while verifying heartbeats in `MQL5\Files\ConfluenceAI\state\heartbeat.json`.
6. Only enable `InpExecutionEnabled = true` and MT5 Algo Trading for a separately authorized demo session after all 10 Phase 18 readiness checks pass (including Windows clock & broker UTC verification).
