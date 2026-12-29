# CONFLUENCE AI — Controlled Native Demo Execution Runbook (Phase 18 / V1.9.2b)

**Status:** Execution bridge (`v1.9.2b`, protocol `confluence-mt5-bridge-v1.9.2b`, MT5-sandbox-safe `.cmd.txt` IPC, canonical `bridge_secret.txt`, mutually authenticated non-trading handshake `10/10` live-verified) compiled (`0 errors, 0 warnings`) and live non-executing verified (`InpExecutionEnabled = false`, Algo Trading off, `0` broker orders, `0` active grants). **Zero live demo fills and zero real-money orders have been executed.** All **9 pre-grant readiness gates (`#1–#8, #10`) PASS live** under the locally authorized winter-only bounded clock policy (`metaquotes_demo_winter_only_bounded_v192_proposal`, `10/10` clock checks passing, `summer_utc_plus_3_empirically_verified = false`, hard auto-expiry `2027-03-28T00:00:00Z`, all `2,721` quarantined historical observations untouched). Native demo execution remains **BLOCKED** strictly on: (1) separate scoped authorization of conservative unknown-cost buffers (`allow_unknown_broker_costs_with_buffer = false` by default while broker commission/fees/slippage remain unexposed) and (2) explicit Gate #9 operator authorization bound to the final post-toggle `ea_boot_id`.

---

## 1. Non-Circular 10-Point Activation Gate Structure

CONFLUENCE AI enforces non-circular authorization: **Gate #9 does NOT need to pass before requesting operator authorization for Gate #9.**

- **Stage 1 — Pre-Grant Gates (9 gates: `#1, #2, #3, #4, #5, #6, #7, #8, #10`):** ALL nine operational and safety preconditions MUST pass live (`ready_for_controlled_smoke_test_request = true`) before requesting approval.
- **Stage 2 — Non-Circular Operator Authorization & Final EA Boot-ID Binding (Gate #9):** Only AFTER all nine pre-grant gates pass with `InpExecutionEnabled = false` and Algo Trading off may the operator execute the exact non-circular authorization sequence:
  1. Explicitly approve the bounded single-intent smoke-test policy (and separate scoped unknown-cost buffer authorization ID if broker commission/fees/slippage remain unexposed).
  2. Toggle `InpExecutionEnabled = true` on the single `XAUUSD M1` chart instance (which triggers MQL5 `OnInit` and mints a **new `ea_boot_id`**) and enable MT5 Algo Trading.
  3. Confirm a fresh EA heartbeat reporting `expert_trade_allowed = true` and carrying that **final verified `ea_boot_id`**.
  4. Issue the `DemoSessionGrant` (`require_bound_ea_boot_id = True`) bound strictly to that **final verified `ea_boot_id`** (any subsequent change to EA inputs or permissions rotates `ea_boot_id` and automatically revokes the grant fail-closed).

| Gate | Name | Required Pre-Grant Evidence |
|---|---|---|
| **1** | Authoritative MT5 Demo Account | Running MT5 terminal with fresh connected EA heartbeat (`<= 15s` old) reporting `ACCOUNT_TRADE_MODE_DEMO (0)`, valid 64-hex `account_fingerprint`, and matching `terminal_identity`. Fails closed when MT5 is closed or heartbeat is stale. |
| **2** | Real-Account Isolation | `REAL_ACCOUNT_READ_ONLY` enforced in both Python and MQL5; zero DLLs; zero LLM broker access. |
| **3** | Clock & Market-Data Integrity | Windows Time (`W32Time`) synchronized (non-CMOS, leap ≠ 3), fresh independent NTP within `<= 1.0s` (`<= 900s` evidence age), verified broker UTC/DST convention (or locally authorized time-bounded winter-only policy with `summer_utc_plus_3_empirically_verified = false`), normalized quote freshness (`<= 10s`), live spread within entry ceiling (`<= $0.80`), completed-bar alignment, and all `2,721` quarantined historical samples preserved untouched. |
| **4** | Broker Contract Metadata Availability *(Spread Eligibility Checked on Gate #3 / Check #8)* | **Fresh live** `XAUUSD` broker specs (`digits`, `point`, `contract_size`, `tick_size`, `tick_value`, `volume_min/max/step`, `stops_level`, `freeze_level`) confirmed directly from a fresh connected MT5 heartbeat or live snapshot (stale/cached metadata fails closed). Live spread eligibility (`live_spread_price <= $0.80`) is evaluated independently and enforced on Clock Check `#8` (Gate `#3`) and inside `evaluate_demo_entry_risk()`. |
| **5** | Deterministic Risk Engine Operational *(Per-Order Approval Separate)* | Risk engine (`evaluate_demo_entry_risk()`) is available and enforces equity allocation cap, **`0.25%`** planned-risk smoke-test ceiling, strict `0.01`-lot flooring, fail-closed unknown execution costs (`NO_TRADE_UNKNOWN_EXECUTION_COSTS`; default override disabled), and mandatory protective SL. **Passing Gate #5 indicates risk-engine availability only—NOT approval of a specific executable order.** |
| **6** | Existing Positions Reconciled | **Fresh live** broker open positions reconciled in `PositionOwnershipRegistry` from a connected EA heartbeat (`<= 15s` old); zero unmanaged netting collisions and zero tracked-vs-broker mismatches (disconnected or stale state fails closed). |
| **7** | Zero Unresolved Execution Intents | Zero `unknown_outcome_quarantined` or in-flight intents; `storage_fail_closed = false`. |
| **8** | Fail-Closed Emergency Stop Ready | Restart-safe emergency stop verified offline and currently inactive. |
| **10** | Operator MT5 & Dashboard Visibility | Compiled `ConfluenceAI_ExecutionBridge.ex5` attached on `XAUUSD`, streaming fresh heartbeats alongside `http://127.0.0.1:8000`. |
| **9** | *Scoped Demo Session Grant (Post-Approval)* | Issued ONLY after Gates `#1–#8 & #10` pass AND the operator explicitly approves the smoke-test summary below and enables EA execution. |

---

## 2. Controlled Single-Intent Native Demo Smoke-Test Policy (Proposal Only — Blocked Until Pre-Grant Gates Pass)

*Purpose: Validate native MT5 demo execution plumbing, 5-ID broker reconciliation, chart visibility, manual human override precedence, cleanup, and post-trade journaling — **NOT** strategy profitability.*

| Approval Field | Bounded Smoke-Test Policy |
|---|---|
| **Verified Demo Account & Terminal** | Operator's dedicated MT5 **DEMO** terminal (`MetaQuotes-Demo`, `<redacted-demo-account>`, `ACCOUNT_TRADE_MODE_DEMO = 0`, `RETAIL_HEDGING`, exact `<verified-64-hex-account-fingerprint>` + `<verified-mt5-terminal-data-path>` + final verified `<ea_boot_id>` confirmed at approval time) |
| **Instrument** | `XAUUSD` |
| **Observed Broker Contract Specs (`MetaQuotes-Demo`)** | `digits = 2`, `point = 0.01`, `contract_size = 100.0`, `tick_size = 0.01`, `tick_value = 1.0`, `volume_min = 0.01`, `volume_max = 100.0`, `volume_step = 0.01`, `stops_level = 0`, `freeze_level = 0`, observed `M1` spread (`1,500` recent bars: `min/p50 = 15 pts`, `p90 = 19 pts`, `p95 = 23 pts`, `p99 = 84 pts` blocked by `max_spread_price = $0.80`, `max = 1,644 pts` rollover spike blocked), `swap_mode = 1` (`swap_long = -12.6 pts/lot`, `swap_short = -4.6 pts/lot`, Wed 3x), broker-verified read-only `order_calc_margin` = **`$35.94`** for `0.01` lots at `$3,593.82` (`margin_calculation_source = broker_order_calc_margin`, vs. `$35.9382` leverage fallback). **Commission, broker fees, and live fill slippage are NOT exposed by MT5 `symbol_info` (`None`/unknown) and MUST NEVER silently become `0.0`:** `evaluate_demo_entry_risk()` fails closed (`NO_TRADE_UNKNOWN_EXECUTION_COSTS`, `allow_unknown_broker_costs_with_buffer = False` by default) until separately approved conservative buffers with an explicit scoped `unknown_cost_buffer_authorization_id` are authorized. |
| **Proposed Conservative Unknown-Cost Buffers *(Proposal Only — Not Enabled)*** | Commission: **`$10.00/lot` round-turn** (`$0.10` at `0.01` lots; `1.43x` typical `$7/lot` ECN tier); Broker fees: **`$2.00/lot` round-turn** (`$0.02` at `0.01` lots); Slippage: **`25.0 pts` (`$0.25/oz`) each way** (`50 pts` = `$50/lot` round-turn = `3.33x` median spread, exceeding `p95` `23-pt` spread per side). *Strictly positive values alone do not prove conservatism; audited for zero spread/slippage double-counting across `1x/2x/3x` stress and `15/23/50-pt` spreads.* |
| **Intent Classification** | Infrastructure smoke test (`infrastructure_test_trade = true`) — strictly excluded from autonomous strategy performance metrics, `native_demo_pure_ai`, research memory admission, and strategy promotion |
| **Proposed Direction & Rationale** | Must be explicitly confirmed by operator from live completed-bar deterministic context at authorization time (no arbitrary forced trade) |
| **Explicit Maximum Planned-Risk Ceiling** | **`0.25%` of operator-authorized allocated capital** (conservative planned-risk hard ceiling — **NEVER widened**; **planned risk is NOT a guaranteed maximum realized loss**, as market gaps, spread spikes, or slippage can cause realized loss to exceed planned risk) |
| **Exact Allocated Capital & Volume Rule** | Minimum broker volume **`0.01` lots** strictly floored by `evaluate_demo_entry_risk()` with zero spread/slippage double counting (`loss_per_lot = (quote_stop_distance + 2*slip) * cash_per_unit + comm + fees == (counter_side_stop + spread + 2*slip) * cash_per_unit + comm + fees`). **Order is REJECTED (`NO_TRADE_INSUFFICIENT_RISK_BUDGET`) whenever `0.01` lots exceeds the `0.25%` planned-risk budget.** Exact sensitivity (`$15.00` Ask-to-SL protective stop, live ask `$3,593.82`, broker margin `$35.94`): at `$10,000` (`$25.00` budget), `0.01` lots planned risk is **`$15.62`** (`1x` buffers), **`$16.24`** (`2x` stress), and **`$16.86`** (`3x` stress) — or `$15.77–$17.36` for a `$15.00` Bid-to-SL stop across `15–50 pt` spreads — all within `$25.00`; at `$5,000` (`$12.50` budget), **ALL 9 scenarios REJECT (`0.0` lots)**. |
| **Mandatory Protective Stop-Loss** | Broker-compliant protective SL (`distance >= max(stops_level, freeze_level) + live_spread`); stop-loss is protective and not gap-immune |
| **Max Permitted Entries / Open Positions** | **`1` entry maximum**, **`1` open position maximum** (pre-dispatch reserved in both Python and MQL5) |
| **Max Grant Duration** | **`900` seconds (15 minutes)**, single-boot locked to current live `ea_boot_id` |
| **Manual Intervention Verification** | Operator manually modifies SL/TP or closes the test position inside MetaTrader 5; verify CONFLUENCE AI logs `HUMAN OVERRIDE` and blocks further AI mutation |

---

## 3. Mandatory Post-Test Cleanup & Position-Closure Verification Checklist

> **CRITICAL SAFETY FACT:** Triggering **Emergency Stop** revokes active grants and halts all new AI entries durably across restarts, **but does NOT automatically liquidate or close existing broker positions.** You MUST halt new entries **FIRST** before reconciling and closing remaining test exposure so no new intent can race with cleanup.

After every controlled demo smoke test, the operator MUST complete ALL 6 cleanup steps in strict order (enforced programmatically by `SMOKE_TEST_CLEANUP_PROTOCOL` in `engine/execution/dual_engine.py`):

1. **Halt All New Entries First:** Trigger **Emergency Stop** (or `.\scripts\emergency-stop.ps1`), revoke active demo grant (`grants.active_count == 0`), disable MT5 **Algo Trading**, and set **`InpExecutionEnabled = false`** on `ConfluenceAI_ExecutionBridge`; confirm `emergency_stop_active = true` and `expert_trade_allowed = false` before touching open exposure.
2. **Reconcile Open Positions, Pending Orders & Deals:** Inspect MT5 **Trade** / **History** tabs and CONFLUENCE AI **Positions & Orders** (`#positions`) to confirm the exact `position_ticket`, `position_identifier`, `order_ticket`, `deal_ticket`, `deal_position_id`, and any pending orders.
3. **Close Remaining Test Exposure:** Safely close any remaining open `0.01`-lot test position (and cancel any stray pending order) manually inside MetaTrader 5 and verify exit deal execution in MT5 **History**.
4. **Verify Zero Remaining Broker Exposure & Intents:** Confirm **`0` open positions**, **`0` pending orders**, **`0` active grants**, and **`0` unresolved execution intents** in BOTH the MetaTrader 5 terminal AND CONFLUENCE AI `/api/v18/status` (`open_positions = []`, `pending_orders = []`).
5. **Verify Post-Trade Feedback Isolation:** Inspect **Trade Journal** (`#journal`) and confirm the closed smoke-test trade carries `infrastructure_test_trade = true`, `memory_eligible = false`, actual broker deal `commission`/`fee`/`swap` (or explicit `available = false` when absent), and appears strictly in `native_demo_infrastructure_test` with **`native_demo_pure_ai.trade_count == 0`**.
6. **Clear Emergency Stop Only After Full Reconciliation:** Clear Emergency Stop back to non-executing `MT5_OBSERVATION` / `HISTORICAL_RESEARCH` ONLY after steps 1–5 are verified clean.
