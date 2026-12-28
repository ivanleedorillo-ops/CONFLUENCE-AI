# CONFLUENCE AI V1.9.2 — Secure Publication, Winter Clock Activation & Production Normalization Report

**Project:** CONFLUENCE AI — *Imagine. Plan. Build.*  
**Prior Pushed Remote CI Baseline (`origin/main`):** SHA `73d3b56` (`CONFLUENCE AI Offline CI` Run `#52360688616`: 3/3 jobs green; refreshed on push of this sanitized V1.9.2 release)  
**Official GitHub Pages Deployment:** SHA `5fe28a2` (`.github/workflows/deploy-website.yml` Run `#52360646964`, deployment `#8911248612`)  
**Scope:** Secure Git History Sanitization, Live Operator MT5 Continuity & Process-Lifecycle Proof, Reconciled Multi-Source NTP Verification, Genuine 15-Minute Shadow & 15-Minute Production Winter-Only Clock Normalization Validations, B1–B5 Reporting Integrity Closure, Audited Non-Double-Counted Smoke-Test Risk Sensitivity, and Pre-Grant Readiness Closure (**Zero Broker Orders · Zero Execution Grants**)

---

## 1. Distinct Publication SHAs: Remote CI vs. Official GitHub Pages

- **Remote GitHub Actions CI (`CONFLUENCE AI Offline CI`):** Prior pushed `origin/main` SHA `73d3b56` passed `3/3` jobs (Run `#52360688616`: `Static Secret & Exclusion Scan`, `Python Tests & Zero-Credential Demo`, `Laravel Tests, TypeScript & Vite Build`). Sanitized V1.9.2 publication updates `origin/main` strictly via fast-forward without force-push or rewriting published remote history; remote CI on the new HEAD SHA is verified separately after push.
- **Official GitHub Pages Website (`https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/`, SHA `5fe28a2`):**
  - Active Pages Deployment **`#8911248612`** (`state = success`, `.github/workflows/deploy-website.yml` Run `#52360646964`, `is_jekyll = false`, `is_react_vite_app = true`).
  - Live Asset & Chrome CDP Verification: **`19 / 19`** assets HTTP `200`, `10/10` visible images loaded, `0` failed requests, `0` console errors, `0` page exceptions, `scrollW === innerW === 1440`.

---

## 2. Phase A — Live Operator-Owned MT5 Continuity & Process-Lifecycle Proof

- **Operator-Owned Terminal Continuity:** Dedicated interactive desktop `terminal64.exe` (child of `explorer.exe`) remained running continuously across all read-only diagnostics, the 15-minute shadow validation, and the 15-minute production normalization validation.
- **Authoritative Account & Non-Executing Bridge Verified:** `MetaQuotes-Demo`, `<redacted-demo-account>`, `ACCOUNT_TRADE_MODE_DEMO (0)`, `RETAIL_HEDGING`, exact `<verified-64-hex-account-fingerprint>` and `<verified-mt5-terminal-data-path>` verified locally (strictly excluded from tracked Git history and public documentation; archived privately in `E:\CONFLUENCE-DATA\reports\`), `ConfluenceAI_ExecutionBridge` (`v1.8.2`) attached on `XAUUSD M1` with unbroken fresh heartbeats, `InpExecutionEnabled = false`, Algo Trading disabled (`expert_trade_allowed = false`), `0` active grants, `0` open positions, `0` pending orders, `0` deals, `0` broker orders.
- **Empirical Process-Lifecycle Proof (`logs\20261229.log` + Live PID Check):** Read-only `MT5ReadOnlyAdapter.read_only_session()` (`mt5.initialize()` + `mt5.shutdown()`) and `calc_margin_readonly()` executed cleanly without terminating or restarting the operator-owned interactive `terminal64.exe`.

---

## 3. Reconciled Post-Recovery Windows Time & Multi-Source NTP Accounting (B2)

Windows Time (`W32Time`) remained `START_TYPE = 2 AUTO_START`, `STATE = 4 RUNNING`, `Leap Indicator: 0 (no warning)`, `Stratum: 5`, `Source: time.windows.com,0x9` continuously across all post-recovery checks. Every attempted NTP request, valid response, timeout, and rejected response is reconciled separately below (`2026-12-28T22:08:20Z` → `2026-12-28T23:47:28Z`, `06:08:20–07:47:28 PHT`):

| Capture Window (UTC) | NTP Sources | Attempted | Valid | Timeouts | Rejected | Max `\|Offset\|` |
|---|---|---:|---:|---:|---:|---:|
| `22:08:20–22:17:00Z` (6 initial rounds) | `time.windows.com` | 18 | 18 | 0 | 0 | `0.0681s` |
| `22:30:38–22:30:44Z` (3-source check) | `time.windows.com`, `time.cloudflare.com`, `pool.ntp.org` | 9 | 9 | 0 | 0 | `0.0313s` |
| `22:34Z` (live `v18-status` check) | `time.windows.com` | 3 | 2 | 1 | 0 | `0.0062s` |
| `22:40:08–22:40:12Z` (Phase A pre-shadow) | `time.windows.com`, `time.cloudflare.com` | 6 | 6 | 0 | 0 | `0.0705s` |
| `23:01Z / 23:09Z / 23:16Z` (15-min shadow) | `time.windows.com`, `time.cloudflare.com` | 18 | 17 | 1 (`0x800705B4`) | 0 | `0.1959s` |
| `23:18Z` (live `v18-status` check) | `time.windows.com` | 3 | 3 | 0 | 0 | `0.1188s` |
| `23:23:27–23:23:32Z` (Phase A recheck) | `time.windows.com`, `time.cloudflare.com` | 6 | 6 | 0 | 0 | `0.1841s` |
| `23:28:47Z` (Phase C activation check) | `time.windows.com`, `time.cloudflare.com` | 6 | 6 | 0 | 0 | `0.1748s` |
| `23:32Z / 23:40Z / 23:47Z` (Phase D 15-min prod) | `time.windows.com`, `time.cloudflare.com` | 18 | 18 | 0 | 0 | `0.2368s` |
| **Grand Cumulative Total (`22:08:20–23:47:28Z`)** | **Multi-Source (`<= 1.0s` tolerance)** | **87** | **85** | **2** | **0** | **`0.2368s`** |

---

## 4. Active-Market Shadow Validation vs. Production Winter-Only Normalization Validation

### 4.1 Genuine 15-Minute Shadow Validation (`905.2s`, `23:01:27Z–23:16:32Z`, Inactive Default)
Private report: `E:\CONFLUENCE-DATA\reports\v192_active_15min_shadow_validation.json` (`activated_in_production = False`, `broker_orders_submitted = 0`, `active_grants = 0`).
- `449/449` fresh EA heartbeats (`394` unique live `XAUUSD` quotes + `55` normal duplicate quiet-second polls), `0` disconnects, `1` unchanged EA boot identity.
- Default non-activated policy blocked `449/449` polls; isolated shadow winter `UTC+2` accepted `445/449` (`99.11%`) and rejected `4/449` thin-open polls (`stale_observation_rejected`, max age `14.355s > 10.0s`); `0/449` future skew `> 2.0s`; median raw lead `+7,197.768s` (`p50` quote age `2.232s`).
- Live post-reopen spread compressed from `175 pts` (max spike `1,299 pts`) to `23 pts` (`p50 = 92 pts`), proving `DemoRiskConfig.max_spread_price = $0.80` (`80 pts`) naturally blocks wide post-reopen liquidity.

### 4.2 Authorized Local Winter-Only Activation & Genuine 15-Minute Production Validation (`907.24s`, `23:32:21Z–23:47:28Z`)
Following explicit operator authorization, `metaquotes_demo_winter_only_bounded_v192_proposal` was activated **locally only** in `E:\CONFLUENCE-DATA\checkpoints\winter_clock_policy_state.json` (outside Git; repository code default remains `activated_in_production = False`), with audit provenance appended to `E:\CONFLUENCE-DATA\checkpoints\clock_policy_audit.jsonl`:
- **Activated At:** `2026-12-28T23:28:47.534291+00:00` (**forward-only**; all `2,721` historical quarantined samples remain permanently isolated & untouched).
- **Automatic Hard Expiration:** `2027-03-28T00:00:00+00:00` (fails closed 1 hour prior to EU spring-forward DST transition; `no_auto_transition_to_utc_plus_3 = True`, `no_auto_renewal = True`, **`summer_utc_plus_3_empirically_verified = False`**).
- **Zero Execution Side Effects:** `creates_execution_grant_or_enables_trading = False`, `active_grants = 0`, `broker_orders_submitted = 0`, `InpExecutionEnabled = false`, Algo Trading disabled.
- **15-Minute Production Validation Evidence (`E:\CONFLUENCE-DATA\reports\v192_production_15min_normalization_validation.json`):**
  - **Polling Continuity (`300` polls, `907.24s`, `288` unique live quotes):** **`299/300` (`99.67%`)** clean passes (`10/10` derived clock checks, `9/9` pre-grant gates, `normalized_utc_active = True`) and **`1/300`** genuine live fail-closed rejection when a quiet tick gap reached `12.189s > 10.0s` (`stale_observation_rejected` → `LIVE_FEED_DISCONNECTED_OR_STALE`), immediately recovering on the next fresh quote. Quote age: `min 0.530s`, `p50 1.832s`, `p95 3.753s`, `max 12.189s`; live spread `23 pts` (`$0.23 <= $0.80`) throughout.
  - **Engine A Headless Continuity (`MT5_OBSERVATION`):** `445` ticks elapsed (`21 → 466`), `468` normalized ticks permitted, `2` stale ticks rejected fail-closed, `0` broker orders.
  - **Laravel `/api/v18/status` & React Dashboard:** `17/17` HTTP `200` (`16/17` `9/9` pre-grant & normalized active, `1/17` capturing the live transient fail-closed tick, `17/17` Gate `#9` blocked, `17/17` `summer_utc_plus_3_empirically_verified = False`), headless Chrome CDP verified `0` console errors, `0` failed requests, `0` page exceptions.
  - **Completed-Bar Alignment (`M1/M5/M15/H1/H4`):** `20/20` bars per timeframe `100%` server-boundary aligned and strictly monotonic under winter `UTC+2`.
  - **Safety Counters Across All 300 Polls:** `algo_enabled_polls = 0`, `grants_nonzero_polls = 0`, `positions_nonzero_polls = 0`, `gate_9_blocked_polls = 300/300`, `summer_utc_plus_3_unverified_polls = 300/300`, `boot_ids_count = 1`, `quarantined_samples_preserved = 2,721`.

---

## 5. Reporting Integrity & Safety Hardening Closure (B1–B5 & Phase C)

1. **B1 — Derived Clock Check Counting (`market_intelligence.py`):** `ClockIntegrityGate.evaluate()` derives and emits `passed_count`, `blocked_count`, and `total_checks` directly from `checks.values()` so summary counts can never drift from check tables.
2. **B2 — Reconciled NTP Accounting (`clock_normalizer.py`):** `capture_fresh_windows_clock_evidence()` persists exact `attempted_requests`, `valid_responses`, `timeouts`, `rejected_responses`, and `max_abs_offset_seconds` into `checkpoints/windows_clock_evidence.json` (`<= 900s` max age, fail-closed on expiry).
3. **B3 — Clear Historical vs. Current Status:** Separated historical pre-recovery V1.8.2/V1.9.1 snapshots from current live V1.9.2 status (`W32Time` recovered, EA attached, local winter policy active, `10/10` clock checks, `9/9` pre-grant gates, Gate `#9` blocked).
4. **B4 — Contract Availability vs. Live Spread Eligibility (`status_snapshot.py`):** Separated `contract_metadata_fresh` (Gate `#4`: fresh connected broker quote metadata) from `spread_within_entry_limit` (`live_spread_price <= $0.80`, enforced on Clock Check `#8` so excessive spreads fail Gate `#3` closed even when metadata is fresh). Also fixed live `observed_lead_seconds` to measure future lead (`max(0.0, -quote_age_seconds) <= 2.0s`) separately from fresh quote age (`0.0s..10.0s`).
5. **B5 — Honest Winter Scope vs. Unverified Summer `UTC+3`:** `summer_utc_plus_3_empirically_verified = False` is surfaced explicitly on every snapshot, Engine A checkpoint, audit entry, and report.
6. **Non-Double-Counted Risk, Scoped Unknown-Cost Buffers, Broker Margin & Non-Circular Boot-ID Binding (`risk_gate.py`, `mt5_readonly.py`, `grants.py`):** Zero spread/slippage double-counting (`loss_per_lot = (quote_stop_distance + 2*slip) * cash_per_unit + comm + fees`), `allow_unknown_broker_costs_with_buffer = False` by default (requires explicit `unknown_cost_buffer_authorization_id`), live read-only `order_calc_margin` (`$35.91–$35.99` for `0.01` lots), and `require_bound_ea_boot_id = True` binding live grants strictly to the final post-toggle `ea_boot_id`.

---

## 6. Quantitative Smoke-Test Cost Audit & Sensitivity (Not Authorized — Gate #9 Blocked)

- **Unknown (`None`, preserved null):** `commission` (`has_commission_attr = false`), `broker fees` (`has_fee_attr = false`), `live fill slippage` (`0` fills observed).
- **Proposed Conservative Unknown-Cost Buffers (Disabled by Default — Separate Scoped Approval Required):** Commission **`$10.00/lot`** round-turn (`$0.10` at `0.01` lots), Broker fees **`$2.00/lot`** round-turn (`$0.02` at `0.01` lots), Slippage **`25.0 pts` (`$0.25/oz`) each way** (`$50.00/lot` round-turn = `3.33x` median normal spread).
- **Audited Non-Double-Counted Sensitivity (`$15.00` Ask-to-SL Protective Stop, `0.25%` Planned-Risk Ceiling — *Not* a Guaranteed Maximum Realized Loss):**
  - `$10,000` allocation (`$25.00` budget): `0.01` lots planned risk = **`$15.62`** (`1x`), **`$16.24`** (`2x`), **`$16.86`** (`3x`) — or `$15.77–$17.36` for a `$15.00` Bid-to-SL stop across `15–50 pt` spreads — all within `$25.00` (broker margin `$35.91–$35.99`).
  - `$5,000` allocation (`$12.50` budget): **ALL 9 scenarios REJECT (`NO_TRADE_INSUFFICIENT_RISK_BUDGET`, `0.0` lots)**.

---

## 7. Automated Verification, Security & Preservation Summary

- **Python (`pytest -q`):** `297 passed, 2 skipped, 0 failed` (including all 7 synthetic fail-closed production winter-policy regression cases + 4.5s fresh quote age verification).
- **Laravel (`php artisan test`):** `46 passed (649 assertions), 0 failed`.
- **TypeScript & Production Builds:** `web/` `tsc --noEmit` (`0` errors) + `vite build` (`0` errors); `website/` `tsc --noEmit` (`0` errors) + `vite build` (`0` errors).
- **Static Secret & Outgoing Git Object Privacy Audit:** `PASS` across every outgoing commit and reachable Git object in `origin/main..HEAD` (`0` raw account fingerprints, `0` personal logins, `0` private Windows terminal paths, `0` live EA boot IDs, `0` bridge keys, `0` API credentials, `0` private reports/DB/Parquet/screenshots).
- **Protected Evidence `SHA-256` Preservation:** `0` diffs across all `9` core ledgers/reports and all `12` processed Parquet archives; all **`2,721` quarantined observations** preserved untouched.
- **Safety Counters:** `0` real-money orders, `0` demo orders, `0` active grants, `0` NVIDIA calls, `0` holdout queries, `0` frozen arm executions, `allow_unknown_broker_costs_with_buffer = False`.
