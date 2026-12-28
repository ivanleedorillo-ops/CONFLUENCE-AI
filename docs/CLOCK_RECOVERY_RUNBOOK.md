# Market clock recovery

Run the local read-only diagnostic from the repository with the virtual environment's Python.

```powershell
python -m engine.paper.clock
python -m engine.paper.clock --compare
```

The first command reads the timezone, Windows Time service, synchronization source, last success, leap indicator and stratum. The second also requests three independent offsets from time.windows.com. Retain raw status locally, especially for localized output or a failed query. Missing values mean unknown. No command modifies the clock, starts the service, contacts MT5 or normalizes source epochs.

1. Check the named source, recent successful synchronization, leap indicator, stratum and independent offsets. An unsynchronized PC requires operator review. When the comparison times out, check DNS and UDP 123 availability with the network administrator. [Windows Time tools and settings](https://learn.microsoft.com/en-us/windows-server/networking/windows-time-service/windows-time-service-tools-and-settings)
2. Obtain separate authorization before synchronizing. Follow the machine's configured time policy. A permitted operator can use **Settings → Time & language → Date & time → Sync now**. Repeat the checks and preserve both reports. Do not apply an assumed two-hour correction or change the timezone.
3. Obtain the broker's timestamp convention, trading calendar and seasonal transitions. Under a separate read-only diagnostic approval, match raw epochs to independently timed events and local UTC receipts. Include monotonic timing, latency, uncertainty and valid date ranges. [MT5 timestamp semantics](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py)
4. Reconcile completed H4 intervals with lower-timeframe OHLC and tick volumes. The 508 midnight intervals matched lower-timeframe aggregates. This supports a session-boundary explanation. Absolute UTC mapping remains unresolved.
5. Preserve raw epochs, receipts, monotonic stamps and quarantine flags. Keep unresolved records out of signals, day and week resets, memory and research execution. A proven mapping requires a new immutable child archive, parent digest, validity ranges, uncertainty, provenance and fresh exposure review.

A synchronized workstation alone cannot resolve broker time. No observation or production evaluation is authorized by these instructions.

## V1.8 10-Point Clock-Integrity Gate Enforcement

In V1.8, `ClockIntegrityGate` (`engine/execution/market_intelligence.py`, CLI `python -m engine.cli v18-clock-check`) enforces all 10 clock and market-data preconditions before any `DemoSessionGrant` can be issued:

1. Windows Time (`W32Time`) running and synchronized (non-CMOS source, leap != 3).
2. Independent NTP comparison offsets within tolerance (`<= 1.0s`).
3. Broker timestamp convention independently verified.
4. Historical and live UTC mapping & source lead verified (`|lead| <= 2.0s`; arbitrary `-2h` subtraction is permanently prohibited).
5. Seasonal DST offset behavior documented and verified.
6. Completed-bar boundaries verified across M1/M5/M15/H1/H4.
7. Live quote freshness verified.
8. Spread and broker contract metadata verified.
9. Live feed connected with no stale gaps.
10. All 2,721 historical quarantined observation samples (`7,201.656s` median lead) preserved untouched (never silently released).

While any blocker remains open, the dashboard displays `FEED QUARANTINED` or `DISCONNECTED` and `POST /research/v18/session/control` with `request_demo_authorization` fails closed with HTTP `409`.

## V1.8.1 Read-Only Clock Forensic Evidence (29 Dec 2026)

- **Windows System Event Log (`Microsoft-Windows-Time-Service`):** Event ID `37` (`11:07:53 PM`) and Event ID `35` (`11:07:55 PM` on `2026-12-28`) confirm `NtpClient` synced with `time.windows.com,0x9` (`20.189.79.72:123`, stratum `5`), immediately before Windows 11's default `Manual (Trigger Start)` policy stopped `W32Time` (explaining the prior `w32tm /resync` "shutting down" message and `0x80070426` status error).
- **Independent Read-Only NTP Stripchart (`00:13:00` PHT `2026-12-29`):** `w32tm /stripchart /computer:time.windows.com /dataonly /samples:3 /period:1` measured `+0.1247029s`, `+0.0813119s`, `+0.1116850s` — local PC clock offset dropped from `+2.33s` down to within `~0.12s` of UTC.
- **Quarantined MT5 Lead (`7,201.656s` across `2,721` preserved samples):** Strongly consistent with an unverified `+02:00` (`7,200s`) broker server clock convention plus the pre-sync `~1.66s–2.3s` local PC drift. No offset subtraction has been applied, and all `2,721` samples remain quarantined untouched pending explicit operator authorization for (1) running `W32Time` status verification and (2) one bounded 6-sample read-only MT5 broker timestamp diagnostic.

## V1.8.2 Broker UTC/DST Investigation & Prepared Bounded Read-Only Diagnostic

- **Connected Demo Broker Identified (Read-Only):** `MetaQuotes-Demo` (MetaQuotes Ltd., MT5 Build `6416`, `ACCOUNT_TRADE_MODE_DEMO`).
- **Documented Server Timezone / DST Convention:** `MetaQuotes-Demo` operates on **Eastern European Time (EET/EEST)** — **UTC+2** in standard winter time and **UTC+3** during European Daylight Saving Time (last Sunday of March forward to UTC+3; last Sunday of October back to UTC+2). MetaTrader 5 does not expose an official programmatic server timezone property, and `symbol_info_tick().time` / `time_msc` encode the broker server wall clock as a pseudo-Unix epoch rather than pure UTC.
- **Post-PC-Sync Single Read-Only Tick Observation (`2026-12-28T16:28:54.246Z`):** Live `XAUUSD` tick reported `2026-12-28T18:28:54+00:00` -> `delta_vs_local_utc_sec = +7,199.796s` (`+7,200s` EET winter offset minus `0.204s` quote age). This proves the `~2-hour` discrepancy was **NOT** eliminated by synchronizing the Windows PC clock (which only removed the `~1.7s–2.3s` local workstation drift).
- **Prepared Bounded Read-Only Diagnostic CLI (Gated, Zero Orders, Zero Clock/Data Mutation):**
  ```powershell
  .\.venv\Scripts\python.exe -m engine.cli v18-broker-clock-probe --symbol XAUUSD --samples 6 --interval 5 --confirm-readonly-clock-probe
  ```
  Hard-bounded to max `12` samples and `60s` wall clock; refuses to run without `--confirm-readonly-clock-probe`; never modifies Windows Time, never alters or releases the `2,721` quarantined samples, and never automatically subtracts an assumed offset.

## V1.9.0 Authorized Bounded Probe Results & Offline Normalizer (29 Dec 2026)

- **Executed Command:** `python -m engine.cli v18-broker-clock-probe --symbol XAUUSD --samples 6 --interval 5 --confirm-readonly-clock-probe` (archived at `E:\CONFLUENCE-DATA\reports\broker_clock_probe_v19.json`).
- **Empirical Measurements (`MetaQuotes-Demo`, `XAUUSD`, 6 samples over 25s):**
  - `delta_min_seconds`: `+7,199.581s`
  - `delta_median_seconds`: **`+7,199.807s`**
  - `delta_max_seconds`: `+7,199.934s`
  - `delta_dispersion_seconds`: **`0.353s`**
  - `nearest_integer_hour_offset_seconds`: `+7,200s` (EET winter `UTC+2`)
  - `residual_vs_nearest_hour_seconds`: **`-0.193s`** (`matches_documented_winter_offset: true`)
  - `auto_offset_applied: false`, `windows_clock_modified: false`, `quarantined_samples_modified: 0`, `broker_orders_submitted: 0`.
- **Windows Time Status (Read-Only):** `python -m engine.paper.clock --compare` measured NTP offsets `+0.1801s`, `+0.1844s`, `+0.1827s` against `time.windows.com`, while `sc.exe qc w32time` confirmed `START_TYPE: 3 DEMAND_START` (`Status: Stopped`).
- **Offline Seasonal Normalizer (`engine/execution/clock_normalizer.py`, `v1.9.1-offline`):** Implemented and unit-tested (`tests/test_v19_clock_and_readiness.py`) supporting winter `UTC+2` (`+7,200s`), summer `UTC+3` (`+10,800s`), March EU spring-forward nonexistent gap rejection, October fall-back ambiguous hour receipt disambiguation, unknown-broker fail-closed rejection, double-normalization blocking, account/terminal context drift blocking, stale/future observation rejection, monotonic receipt tracking, and completed bar boundaries. **`activated_in_production` remains `False` by default** until explicit operator approval is granted alongside Windows Time service recovery and seasonal DST verification. All `2,721` historical quarantined samples remain permanently untouched.

## V1.9.1 Operational Clock Audit, Timestamp Semantics & Completed-Bar Verification (29 Dec 2026)

1. **Windows Time (`W32Time`) Service State (Read-Only Audit — Non-Elevated Shell):**
   - Original configuration preserved untouched: Timezone `Singapore Standard Time` (`UTC+08:00`), `W32Time` `START_TYPE: 3 DEMAND_START` (`Manual`, Trigger Start), status `Running`.
   - `w32tm /query /status` still reports `Source: Local CMOS Clock`, `Leap Indicator: 3(not synchronized)`, `Stratum: 0 (unspecified)`, `Last Successful Sync Time: unspecified`.
   - `w32tm /query /configuration` returned `Access is denied (0x80070005)` because the agent shell is non-elevated (`Administrator = False`); per safety policy, permissions were NOT bypassed.
   - Independent NTP stripchart (`python -m engine.paper.clock --compare` against `time.windows.com [20.189.79.72:123]`): **`+0.2628s`, `+0.2675s`, `+0.2828s`** (Check #2 passes empirically `<= 1.0s`).
   - Exact elevated operator recovery commands (run in an Administrator PowerShell window):
     ```powershell
     Start-Service W32Time
     w32tm /resync /force
     sc.exe config w32time start= auto
     w32tm /query /status
     ```
2. **Independent Broker Timestamp Semantics Proof (`E:\CONFLUENCE-DATA\reports\v191_clock_and_bar_consistency_audit.json`):**
   - Simultaneous capture at `2026-12-28T17:55:47.706Z`:
     - MQL5 `TimeGMT()` (`ea_heartbeat.heartbeat_utc`): `2026-12-28T17:55:46+00:00` (`-1.706s` vs local UTC — **true OS UTC**).
     - MT5 Python `symbol_info_tick().time_msc`: `1798487747754` (`+7,200.048s` vs local UTC — **broker server wall-clock pseudo-epoch**).
     - EA `heartbeat.json` `"quote_time_utc"`: `"2026-12-28T19:55:45+00:00"` — **confirmed integration-layer labeling artifact**: `ConfluenceAI_ExecutionBridge.mq5` formats `latestTick.time` (broker server wall time) via `IsoUtcFromEpoch()` which appends `+00:00`. Python (`status_snapshot.py`) explicitly flags `ea_quote_time_utc_is_server_wall_clock_not_utc: true` and never treats it as UTC.
   - **Epistemic distinction:** Winter `UTC+2` (`+7,200s`) on `MetaQuotes-Demo` is **empirically verified** on live December ticks; summer `UTC+3` is **documented/inferred** (consistent with `00:00` server rollover in pre-2025 Jan & Jul H1 training data) and **offline-tested**, but **not directly live-tick verified** in summer. Gate #3 therefore remains **honestly BLOCKED** rather than weakened.
3. **Completed-Bar Consistency Across M1 / M5 / M15 / H1 / H4 (100.0% Exact):**
   - `0` duplicate timestamps and `100.0%` server-time boundary alignment across `1,500` M1, `600` M5, `400` M15, `200` H1, and `120` H4 bars (`H4` hours `[0, 4, 8, 12, 16, 20]`).
   - Exact cross-timeframe OHLC and tick-volume aggregation: **M1→M5 (`299/299`)**, **M5→M15 (`198/198`)**, **M15→H1 (`98/98`)**, **H1→H4 (`35/35`)**, with `0` mismatches and forming candles strictly excluded.
