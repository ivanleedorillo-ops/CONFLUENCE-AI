# CONFLUENCE AI V1.9.1 — Operational Validation & Public Identity Report

**Project:** CONFLUENCE AI — *Imagine. Plan. Build.*  
**Founder & Maintainer:** Ivan Lee Dorillo  
**Baseline Commit:** `f23f9db` (V1.9.0)  
**Target Milestone:** V1.9.1 — Operational Validation, Public Identity, Documentation Synchronization & GitHub Pages  
**Expected Public Website:** `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/`

---

## 1. Executive Summary

V1.9.1 validates real operational interoperability under live MetaTrader 5 demo market conditions while establishing a cohesive public brand identity, modernized documentation, CI portability fix, and an independently buildable static GitHub Pages website:

- **Live Non-Executing Market Validation Completed:** Conducted a genuine **30-minute (`1,801.47s`) headless read-only observation session** (`MT5_OBSERVATION`) over live `XAUUSD` ticks from `MetaQuotes-Demo` (`******8663`) with `InpExecutionEnabled = false`, Engine A (`PID 3188`) and Engine B (`PID 12960`) running as independent OS processes, a concurrent isolated offline synthetic Engine B fixture, `897/897` OK EA heartbeats, `871` unique quotes, `31` completed M1 / `7` M5 / `3` M15 bar rollovers, `30/30` consistent HTTP 200 dashboard API checks, and **`0` broker orders**. Even caught and handled `1` real transient MT5 `terminal_disconnected` event cleanly (fail-closed transition to `HISTORICAL_RESEARCH`)!
- **Clock Semantics & Completed-Bar Consistency Independently Verified:** Confirmed `100.0%` exact cross-timeframe OHLC and tick-volume aggregation (`M1→M5 299/299`, `M5→M15 198/198`, `M15→H1 98/98`, `H1→H4 35/35`), identified the MQL5 `quote_time_utc` server-wall-clock labeling artifact vs. `TimeGMT()`, hardened `engine/execution/clock_normalizer.py` (`v1.9.1-offline`, `activated_in_production = False`), and kept **Gate #3 honestly BLOCKED** (awaiting administrator Windows Time sync and seasonal summer DST verification — never weakening any safety gate).
- **Linux CI Root Cause Resolved:** Identified that GitHub Actions Ubuntu CI failed `Run Laravel automated test suite` on `f23f9db` because `PythonEngineBridge::buildSubprocessEnvironment()` stripped `LD_LIBRARY_PATH` required by `actions/setup-python@v5`'s dynamically linked `libpython3.12.so.1.0`. Fixed and covered with a dedicated PHPUnit regression test.
- **Public Identity, Modernized README & Official GitHub Pages Website:** Replaced the outdated V1.6 cyan banner with a `1600×420` Dorillo-harmonized editorial vector banner (`docs/assets/confluence-ai-banner.svg`) + `1200×630` Open Graph preview, captured 8 real sanitized screenshots from an isolated Synthetic Demo Sandbox (`docs/assets/screenshots/` & `website/public/screenshots/`), reorganized `README.md`, synchronized all core docs (including fixing circular Gate #9 wording), and built the standalone static website (`website/`) + `.github/workflows/deploy-website.yml` verified live under `/CONFLUENCE-AI/` across 6 desktop/tablet/mobile viewports.

---

## 2. Phase A — Clock Integrity, Timestamp Semantics & Completed-Bar Audit

### A1. Windows Time (`W32Time`) Audit
- **Elevation:** Shell runs non-elevated (`Administrator = False`); `w32tm /query /configuration` returned `Access is denied (0x80070005)`. Security policies and admin boundaries were strictly respected.
- **Original Configuration Preserved:** Timezone `Singapore Standard Time` (`UTC+08:00`), `W32Time` `START_TYPE = 3 DEMAND_START` (`Manual`, Trigger Start), status `Running`.
- **Service Status (`w32tm /query /status`):** `Source: Local CMOS Clock`, `Leap Indicator: 3(not synchronized)`, `Stratum: 0 (unspecified)`, `Last Successful Sync Time: unspecified`.
- **Independent NTP Offsets (`python -m engine.paper.clock --compare` vs. `time.windows.com [20.189.79.72:123]`):** `+0.2628s`, `+0.2675s`, `+0.2828s` (all `<= 1.0s` tolerance).
- **Required Administrator Recovery Commands:**
  ```powershell
  Start-Service W32Time
  w32tm /resync /force
  sc.exe config w32time start= auto
  w32tm /query /status
  ```

### A2 & A3. Independent Broker Timestamp Semantics & Hardened Offline Normalizer
Simultaneous read-only capture at `2026-12-28T17:55:47.706Z` (`E:\CONFLUENCE-DATA\reports\v191_clock_and_bar_consistency_audit.json`):
- MQL5 `TimeGMT()` (`heartbeat_utc`): `2026-12-28T17:55:46+00:00` (`-1.706s` vs. local UTC → genuine OS UTC).
- MT5 Python `symbol_info_tick().time_msc`: `1798487747754` (`+7,200.048s` vs. local UTC → broker server wall-clock pseudo-epoch).
- Integration-layer artifact identified: `ConfluenceAI_ExecutionBridge.mq5` serializes `latestTick.time` (broker server time) under JSON key `"quote_time_utc"` via `IsoUtcFromEpoch()` (`+00:00` suffix). `status_snapshot.py` now explicitly flags `ea_quote_time_utc_is_server_wall_clock_not_utc: true`.
- **Epistemic Status:** Winter `UTC+2` (`+7,200s`) is **empirically verified** on live December `MetaQuotes-Demo` ticks; summer `UTC+3` is **documented/inferred** (consistent with `00:00` rollover alignment in pre-2025 Jan & Jul H1 training partitions) and **offline-tested**, NOT directly live-tick verified.
- `engine/execution/clock_normalizer.py` (`v1.9.1-offline`) now enforces double-normalization rejection, account/terminal context drift rejection, stale/future observation rejection, monotonic receipt tracking, source field & validity window provenance, and uncertainty quantification, while staying **`activated_in_production = False`**.

### A4. Completed-Bar Consistency (Live `MetaQuotes-Demo` `XAUUSD`)
- **Boundary Alignment & Duplicates:** `0` duplicates and `100.0%` server-time boundary alignment across `M1 (1,500)`, `M5 (600)`, `M15 (400)`, `H1 (200)`, and `H4 (120; hours [0, 4, 8, 12, 16, 20])`.
- **Cross-Timeframe Exact OHLC & Tick-Volume Aggregation:** `M1→M5: 299/299`, `M5→M15: 198/198`, `M15→H1: 98/98`, `H1→H4: 35/35` (`0` mismatches; forming candles strictly excluded).

### A5. Ten-Point Clock Integrity Checklist (Before vs. After)

| # | Check Identifier | V1.9.0 Before | V1.9.1 After | Evidence & Remaining Action |
|---|---|---|---|---|
| 1 | `1_windows_time_synchronized` | Blocked | **Blocked** | `w32tm /query /status` reports `Local CMOS Clock / Leap 3`; requires elevated admin resync. |
| 2 | `2_independent_ntp_comparison_within_1s` | Unverified in snapshot | **Empirically Pass (`+0.26s–+0.28s`)** | Verified live via `python -m engine.paper.clock --compare`; stays uncached in non-live snapshot calls. |
| 3 | `3_broker_timestamp_convention_verified` | Blocked | **Blocked (Winter Verified; Summer Pending)** | Winter `+7,200s` empirically confirmed; explicit operator sign-off required. |
| 4 | `4_utc_mapping_and_lead_verified` | Blocked | **Blocked** | Normalizer `v1.9.1-offline` tested (`median 1.691s` offline age), inactive in production (`activated_in_production = False`). |
| 5 | `5_seasonal_dst_behavior_verified` | Blocked | **Blocked** | Summer `UTC+3` & EU DST transitions offline-tested, not live-tick verified in summer. |
| 6 | `6_completed_bar_boundaries_verified` | Blocked | **Server-Time Exact (UTC Pending)** | `100%` exact M1–H4 boundaries & OHLC/tick-vol aggregation verified; UTC-normalized stream pending sign-off. |
| 7 | `7_quote_freshness_verified` | Blocked | **Blocked (Offline Verified)** | Offline EET quote age `median 1.691s`, `p95 2.654s`; production UTC mapping inactive. |
| 8 | `8_spread_and_contract_metadata_verified` | Pass | **Pass** | Live XAUUSD contract specs & `15`-pt spread verified. |
| 9 | `9_feed_connected_and_no_stale_gaps` | Pass | **Pass** | Live EA heartbeats fresh (`median 1.717s`, `max 2.198s` across 30 min). |
| 10 | `10_quarantined_samples_preserved_not_silently_released` | Pass | **Pass** | All `2,721` quarantined samples preserved untouched (`SHA-256` verified identical). |

---

## 3. Phase B — Live 30-Minute Market Integration & Dual-Engine Validation

Archive: `E:\CONFLUENCE-DATA\reports\v191_live_observation_30min.json`

- **Window:** `2026-12-28T17:57:40.804Z` → `2026-12-28T18:27:42.277Z` (**`1,801.47s`** = 30m 01.47s), headless (no browser open).
- **Identities:** Single `ea_boot_id` (`eaboot-1798476860-29539500-135724790794777`), `******8663` (`MetaQuotes-Demo`, `DEMO`), Engine A `PID 3188` vs. Engine B `PID 12960` (independent OS processes).
- **Sampling Telemetry (2s periodic EA snapshots — NOT raw tick capture):**
  - `897 / 897` heartbeat reads OK (`0` read errors, `0` stale/gap events), `heartbeat_seq: 1902 → 2800` (`+898`).
  - `871` unique XAUUSD quote observations (`26` duplicates); live bid range `$3,585.05 – $3,592.09`; spread `15` points.
  - `1` genuine transient `terminal_disconnected` event observed (with `5` elevated offline quote-age samples peaking at `18.871s`), triggering clean fail-closed mode transition (`MT5_OBSERVATION` → `HISTORICAL_RESEARCH`) with zero orders or crashes.
  - Completed-bar rollovers observed (forming bars excluded): **M1 `31`**, **M5 `7`**, **M15 `3`**.
- **Dashboard Consistency:** `30 / 30` HTTP `200` checks to `GET /api/v18/status` (`100%` consistent `account_connected = true`, `passed_count = 8`, `status_badge = FEED QUARANTINED`, median latency `1,377.8 ms`).
- **Concurrent Engine B Synthetic Check:** Ran isolated `demo-run` inside a temporary directory (`SYNTHETIC_ISOLATED_OFFLINE_FIXTURE_ONLY`, `exit_code = 0`, `1,157.8 ms`, `0` NVIDIA calls, `0` production memory mutations) with zero interruption to Engine A.
- **Resource Usage:** Engine A `+6.77s` CPU / `36.35 MB` RSS; Engine B `+2.16s` CPU / `45.54 MB` RSS; `E:\CONFLUENCE-DATA` disk growth `+5.63 KB`.
- **Safety Invariants:** `InpExecutionEnabled` observed `true`: **`false`**; max active grants: **`0`**; broker orders submitted: **`0`**; real-money orders: **`0`**.

---

## 4. Phase C — Adaptive Learning Integrity Audit

| Layer | Verified Status |
|---|---|
| Adaptive memory & 5-agent review infrastructure | **Implemented & Operational** (`65` total records, `7` training-scope hypothesis-eligible, `6` validation meta, `52` quarantined, `19` append-only overlays) |
| 2-axis failure separation | **Verified** (`5` infra failures strictly separated from `38` quantitative weakness tags) |
| Controlled learning-effectiveness uplift (V1.6.2) | **Not Yet Experimentally Demonstrated** (`3` predeclared tasks `EURUSD_H1`, `EURUSD_H4`, `XAUUSD_H4` currently `memory-empty`, `awaiting_authorization`) |
| V1.7.3 21-arm experimental proposals (`A:12, B:2, C:7`) | **Frozen / Awaiting Approval** (`execution_enabled = false`) |
| Independent live trading profitability | **Not Demonstrated** (never claimed) |

---

## 5. Phases D–K — Public Identity, Website, CI & Verification Summary

- **Brand & Screenshots:** New `1600×420` `docs/assets/confluence-ai-banner.svg`, `1200×630` `docs/assets/confluence-ai-social-preview.svg` + `website/public/og-preview.png`, and 8 real sanitized synthetic sandbox screenshots in `docs/assets/screenshots/` and `website/public/screenshots/`.
- **Public Static Website (`website/`):** Built cleanly in `621 ms` (`base: '/CONFLUENCE-AI/'`, `22` files in `website/dist/`). Live subpath preview (`http://127.0.0.1:4173/CONFLUENCE-AI/`) verified via Chrome CDP across **`1920×1080`, `1440×900`, `1366×768`, `768×1024`, `390×844`, `360×800`** with **`0` overflows**, **`0` broken images/fonts**, **`0` console errors**, **`0` page exceptions**, working Light/Dark theme switch, Lightbox Escape handling, and live lot-flooring `APPROVED` → `NO TRADE` verification.
- **Automated Regression Suites:**
  - Python `pytest`: **`290` passed, `2` skipped (private fixtures), `0` failed** (including `30/30` V1.8–V1.9.1 bridge/clock/recovery tests).
  - Laravel `php artisan test`: **`46` passed (`649` assertions), `0` failed** (including `LD_LIBRARY_PATH` Linux CI preservation test).
  - Web app (`web/`): `tsc --noEmit` `0` errors, Vite build clean (`2.30s`).
  - Website (`website/`): `tsc --noEmit` `0` errors, Vite build clean (`621 ms`), static artifact audit `22` files / `0` hits.
  - Repository secret scan (`v18_secret_scan.py`): **`377` files scanned, `0` secrets, `0` forbidden files**.
  - Protected data preservation: **`9 / 9` core ledgers/reports and `12 / 12` Parquet archives verified identical SHA-256 digests (`0` unexpected mutations)**; MariaDB intact (`12` datasets, `291,515` bars, `0` broker orders, `0` active grants).
