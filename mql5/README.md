# CONFLUENCE AI V1.9.2b — Native MetaTrader 5 Execution Bridge (`ConfluenceAI_ExecutionBridge.mq5`)

## Architecture & Security Model

- **Protocol `confluence-mt5-bridge-v1.9.2b`:** Strict version enforcement on both sides so incompatible Python and EA binaries can never communicate silently.
- **MT5-sandbox-safe `.cmd.txt` IPC & canonical `bridge_secret.txt`:** Commands are atomically published to `MQL5/Files/ConfluenceAI/inbox/<command_id>.cmd.txt` (legacy `.cmd` files are never processed) and mutually authenticated using a single canonical local secret at `MQL5/Files/ConfluenceAI/bridge_secret.txt` (zero DLL imports, zero network ports, strictly excluded from Git and API responses).
- **Dedicated non-trading authenticated handshake:** Supports `non_trading_ipc_handshake` round-trip verification (`outbox/<id>.handshake.ack.json` signed by the EA) while global Algo Trading is OFF, `InpExecutionEnabled = false`, zero grants exist, and quarantine is active; structurally incapable of invoking broker order APIs.
- **Authoritative DEMO-only check inside MT5:** Revalidates `AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO`, exact `account_fingerprint`, active boot-bound `SignedGrantEnvelope` (including signed `max_volume_lots`), and Gate 6B live quote/drift/spread/risk/margin checks immediately before EVERY `OrderSend`.
- **Safe defaults:** `InpExecutionEnabled = false` by default. Simply compiling or attaching the EA does NOT authorize or execute orders.
- **Mandatory protective stop & human intervention telemetry:** Any `market_buy` or `market_sell` command with `stop_loss <= 0` is rejected inside the EA. `OnTradeTransaction` emits structured transaction events and updates `state/heartbeat.json` with all five distinct broker IDs and non-secret IPC health telemetry (`bridge_secret_loaded`, `ipc_handshake_verified`, `ipc_last_error_code`, `ipc_last_successful_handshake_utc`).

## Local Compilation (MetaEditor64)

```powershell
& "C:\Program Files\MetaTrader 5\MetaEditor64.exe" `
  /compile:"C:\xampp\htdocs\CONFLUENCE-AI\mql5\ConfluenceAI_ExecutionBridge.mq5" `
  /log:"E:\CONFLUENCE-DATA\logs\mql5_compile.log"
```

## Attachment Procedure (Operator-Controlled)

1. Copy `ConfluenceAI_ExecutionBridge.ex5` into your dedicated **demo** MT5 terminal's `MQL5\Experts\ConfluenceAI\` folder.
2. Run `python -m engine.cli --data-root "E:\CONFLUENCE-DATA" v18-prepare-bridge --bridge-root "<MT5_DATA_PATH>\MQL5\Files\ConfluenceAI" --write-files` to generate/verify the canonical local-only `bridge_secret.txt` with restrictive local permissions (never commit it).
3. Attach `ConfluenceAI_ExecutionBridge` to an `XAUUSD` chart on your verified **DEMO** account.
4. Keep **Allow DLL imports** **UNCHECKED**.
5. Keep `InpExecutionEnabled = false` and global MT5 Algo Trading **OFF** while verifying heartbeats and running `python -m engine.cli --data-root "E:\CONFLUENCE-DATA" v18-ipc-handshake --count 10`.
6. Only enable `InpExecutionEnabled = true` and MT5 Algo Trading for a separately authorized demo session after all safety gates and mutual IPC handshakes pass.
