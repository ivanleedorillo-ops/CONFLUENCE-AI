# CONFLUENCE AI V1.8 — Controlled Native Demo Execution Runbook (Phase 18)

**Status:** Infrastructure implemented and offline/integration verified. **Zero live demo orders have been submitted.** Separate operator authorization and resolution of clock/feed blockers are required before executing the first controlled native demo smoke test.

---

## 1. Mandatory 10-Point Pre-Activation Gate

All 10 items MUST pass before requesting or activating a `DemoSessionGrant`:

1. **Authoritative Demo Account:** Connected MT5 terminal reports `ACCOUNT_TRADE_MODE == ACCOUNT_TRADE_MODE_DEMO (0)` with matching `account_fingerprint` and `terminal_identity`.
2. **Real-Account Isolation:** Dedicated demo terminal/session confirmed; `REAL_ACCOUNT_READ_ONLY` guard active and verified offline.
3. **Clock & Market-Data Integrity:** Windows Time (`W32Time`) synchronized, independent NTP comparison within tolerance, broker UTC/DST convention independently documented, and quote freshness verified (see `docs/CLOCK_RECOVERY_RUNBOOK.md`). Currently **BLOCKED** until clock recovery completes.
4. **Broker Contract Specifications:** Live `symbol_info("XAUUSD")` contract size, tick size, tick value, `volume_min`, `volume_max`, `volume_step`, `stops_level`, `freeze_level`, and commission confirmed.
5. **Deterministic Risk Checks:** `evaluate_demo_entry_risk()` passes with operator equity allocation cap and `<= 1.0%` ordinary risk ceiling.
6. **Existing Positions Reconciled:** Open broker positions reconciled in `PositionOwnershipRegistry`; zero unmanaged netting collisions on `XAUUSD`.
7. **Zero Unresolved Execution Intents:** No `unknown_outcome_quarantined` intent awaiting reconciliation.
8. **Emergency Stop Verified Offline:** `emergency_stop()` revokes grants and halts new entries without auto-liquidating existing positions.
9. **Valid Session Grant Issuable:** Compiled `ConfluenceAI_ExecutionBridge.ex5` attached, valid `bridge.key` present, fresh heartbeat received.
10. **Operator Visibility Ready:** Operator has the native MT5 Trade tab and XAUUSD chart open alongside `http://127.0.0.1:8000` (MT5 Trading Terminal tab).

---

## 2. Controlled Single-Intent Native Demo Smoke-Test Plan (Awaiting Approval)

*Purpose: Verify execution infrastructure, native MT5 trade visibility, manual intervention detection, and reconciliation — NOT strategy profitability.*

| Field | Controlled Smoke-Test Specification |
|---|---|
| Account | Operator's verified MT5 **DEMO** account (`ACCOUNT_TRADE_MODE_DEMO = 0`) |
| Instrument | `XAUUSD` |
| Equity Allocation Cap | Explicit operator cap (e.g., `$1,000`–`$10,000`, independent of large demo balance) |
| Risk / Exposure | Single educational test intent: `0.01` lots (or `<= 0.25%` allocated equity, strictly floored) |
| Mandatory Protective Stop | Validated broker-compliant SL (`distance >= max(stops_level, freeze_level) + spread + slippage`) |
| Max Positions / Entries | `max_positions = 1`, `max_entries = 1` |
| Max Session Duration | `900` seconds (15 minutes) |
| Expected MT5 Visibility | Native position appears in MT5 Trade tab, chart entry/SL/TP lines, floating P&L, and Deal History |
| Manual Intervention Test | Operator manually edits SL to breakeven (or partially closes / closes) inside MT5; dashboard reflects `HUMAN OVERRIDE` and blocks subsequent AI modification |
| Shutdown & Cleanup | Run `scripts/emergency-stop.ps1` or `scripts/stop-lab.ps1`; confirm grant revoked, zero open intents, journal & post-trade review recorded |

---

## 3. Observing the First Authorized Demo Session

1. Start localhost services via `.\scripts\start-lab.ps1`.
2. Open `http://127.0.0.1:8000` and select **MT5 Trading Terminal**.
3. Confirm the header badge transitions from `DISCONNECTED` / `FEED QUARANTINED` to `DEMO — EXECUTION DISABLED` once the EA heartbeat arrives and clock verification passes.
4. Confirm masked login, broker server, actual demo equity, and your configured **Allocation Cap (USD)**.
5. Issue one time-limited `DemoSessionGrant` only after explicit operator approval.
6. Observe the position simultaneously in the native MT5 Trade tab and the CONFLUENCE AI **Positions & Orders** tab.
7. Intervene directly inside MT5 whenever desired; CONFLUENCE AI immediately yields authority and logs the intervention.
8. When complete, stop the session via **Stop Session** / **Emergency Stop** and inspect **Trade Journal** and **AI Research Team** for the post-trade review.
