# CONFLUENCE AI — Controlled Native Demo Execution Runbook (Phase 18)

**Status:** Execution bridge (`v1.8.2`) attached and live non-executing verified on `XAUUSD M1` (`InpExecutionEnabled = false`). **Zero live demo orders and zero real-money orders have been submitted.** Native demo execution remains **BLOCKED on Gate #3 (Clock & Market-Data Integrity)** and requires separate explicit operator authorization before Gate #9 can be activated.

---

## 1. Non-Circular 10-Point Activation Gate Structure

CONFLUENCE AI strictly avoids circular authorization requirements: **Gate #9 does NOT need to pass before requesting operator authorization for Gate #9.**

Instead:
- **Stage 1 — Pre-Grant Gates (9 gates: #1, #2, #3, #4, #5, #6, #7, #8, #10):** ALL nine operational and safety preconditions MUST pass first (`ready_for_controlled_smoke_test_request = true`).
- **Stage 2 — Explicit Operator Authorization (Gate #9):** Only AFTER all nine pre-grant gates pass may the operator review the smoke-test approval summary below, toggle `InpExecutionEnabled = true` + MT5 Algo Trading inside the dedicated demo terminal, and issue one time-limited, single-intent `DemoSessionGrant`.

| Gate | Name | Required Pre-Grant Evidence |
|---|---|---|
| **1** | Authoritative MT5 Demo Account | Fresh connected EA heartbeat reporting `ACCOUNT_TRADE_MODE_DEMO (0)`, valid 64-hex `account_fingerprint`, and matching `terminal_identity`. |
| **2** | Real-Account Isolation | `REAL_ACCOUNT_READ_ONLY` enforced in both Python and MQL5; zero DLLs; zero LLM broker access. |
| **3** | Clock & Market-Data Integrity | Windows Time (`W32Time`) synchronized (non-CMOS, leap ≠ 3), independent NTP within `<= 1.0s`, verified broker UTC/DST convention, normalized quote freshness, completed-bar alignment, and `2,721` quarantined samples preserved untouched. **Currently BLOCKED.** |
| **4** | Broker Contract & Spread Metadata | Live `XAUUSD` contract size, digits, point, tick size/value, volume min/max/step, stops level, and live spread confirmed. |
| **5** | Deterministic Risk Engine Ready | `evaluate_demo_entry_risk()` passes with allocation cap, `<= 1.0%` risk ceiling, strict `0.01`-lot flooring, and mandatory SL. |
| **6** | Existing Positions Reconciled | Open broker positions reconciled in `PositionOwnershipRegistry`; zero unmanaged netting collisions. |
| **7** | Zero Unresolved Execution Intents | Zero `unknown_outcome_quarantined` or in-flight intents; `storage_fail_closed = false`. |
| **8** | Fail-Closed Emergency Stop Ready | Restart-safe emergency stop tested offline and currently inactive. |
| **10** | Operator MT5 & Dashboard Visibility | Compiled `ConfluenceAI_ExecutionBridge.ex5` attached on `XAUUSD` chart, streaming fresh heartbeats alongside `http://127.0.0.1:8000`. |
| **9** | *Scoped Demo Session Grant (Post-Approval)* | Issued ONLY after Gates 1–8 & 10 pass AND the operator explicitly approves the summary below + enables EA execution. |

---

## 2. Controlled Single-Intent Native Demo Smoke-Test Approval Summary (Prepared — Blocked on Gate #3)

*Purpose: Validate native MT5 demo execution plumbing, 5-ID broker reconciliation, chart visibility, manual human override precedence, and trade journaling — **NOT** strategy profitability.*

| Approval Field | Bounded Smoke-Test Specification |
|---|---|
| **Masked Demo Account** | `******8663` (`MetaQuotes-Demo`, `ACCOUNT_TRADE_MODE_DEMO = 0`, `RETAIL_HEDGING`) |
| **Instrument** | `XAUUSD` |
| **Intent Classification** | Infrastructure validation test (not an autonomous alpha signal; never pick an arbitrary unapproved trade) |
| **Proposed Direction & Rationale** | Operator-confirmed deterministic completed-bar direction aligned with live Risk Gate clearance at approval time |
| **Proposed Volume** | `0.01` lots (minimum broker lot step, strictly floored; rejected if `0.01` exceeds cash risk budget) |
| **Allocated Strategy Capital** | Explicit operator cap (e.g., `$1,000`–`$10,000`, completely independent of `$1,000,000` demo balance) |
| **Protective Stop-Loss** | Mandatory broker-compliant protective SL (`distance >= max(stops_level, freeze_level) + spread + slippage`) |
| **Estimated Planned Risk** | `<= 0.25%–0.50%` of allocated capital (e.g., `~$15–$25` at `0.01` lots including spread + `$0.07` RT commission) |
| **Max Permitted Entries** | `1` (pre-dispatch reserved in both Python and MQL5) |
| **Max Permitted Open Positions** | `1` |
| **Grant Duration** | `900` seconds (15 minutes), single-boot locked to current `ea_boot_id` |
| **Manual Intervention Verification** | Operator manually moves SL to breakeven or closes the position inside MT5; confirm `HUMAN OVERRIDE` is recorded and further AI mutations are rejected |
| **Cleanup Procedure** | Run `.\scripts\emergency-stop.ps1` or `.\scripts\stop-lab.ps1`; set `InpExecutionEnabled = false` in MT5; verify grant revoked, `0` unresolved intents, journal + post-trade review recorded |
| **Emergency-Stop Behavior** | Immediately revokes active grant and halts new entries durably across restarts; **never auto-liquidates existing broker positions** |

---

## 3. Observing an Authorized Demo Session

1. Confirm all 9 pre-grant gates (`#1–#8, #10`) show **Pass** in the **Risk & Safety Center** (`http://127.0.0.1:8000/#risk`).
2. Review and explicitly authorize the single-intent smoke test above, then enable MT5 Algo Trading and `InpExecutionEnabled = true` on the single `XAUUSD` chart instance.
3. Observe the live position simultaneously in the MT5 Trade tab and CONFLUENCE AI **Trading Terminal** / **Positions & Orders** (`#positions`), verifying all 5 distinct broker IDs (`order_ticket`, `deal_ticket`, `position_ticket`, `position_identifier`, `deal_position_id`).
4. Perform a manual MT5 edit/close to confirm immediate human precedence.
5. Trigger **Emergency Stop** or **Stop Session**, restore `InpExecutionEnabled = false`, and inspect **Trade Journal** (`#journal`) and **AI Research Team** (`#agents`) for the deterministic post-trade review.
