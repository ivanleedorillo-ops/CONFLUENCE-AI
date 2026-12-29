# Implementation status

## V2.0.0-rc1 — Integrated V1.9.3, V1.9.4, V1.9.5 & V2.0 Release Candidate

**Status:** All non-restricted offline implementation phases (V1.9.3 Engine A lifecycle & passive recovery, Engine B process/storage isolation & strict `memory_eligible is True` gate; V1.9.4 13-state Engine B workload lifecycle, 16 GB local hardware Resource Guard, historical curriculum, extended causal MTF intelligence, 4-domain failure attribution; Scientific Strategy Validation & V1.9.5 bounded autonomous demo runtime, Broker Cost Calibration & Shadow Replay Comparator; V2.0 Unified Intelligence Workspace & PowerShell ops consolidation) are **Implemented and Offline Verified** (`326` Python tests passing / `2` skipped, `48` Laravel tests / `711` assertions passing, `tsc --noEmit` `0` errors, `web/` & `website/` production builds green, `240/240` protected data files SHA-256 preserved byte-for-byte).

### Section 16 Release Acceptance Matrix

| Capability | Verification Tier | Authoritative Evidence & Gate |
|---|---|---|
| V1.9.2b Native MT5 Demo Fill, 5-ID Reconciliation & Manual Override | `LIVE_DEMO_VERIFIED` | Single-trade `XAUUSD SELL 0.01` infrastructure test completed (`3573.38` → manual SL `3583.42` detected in `~0.31s` → halt-first manual close `3561.09`, `+$12.29`), classified strictly as `native_demo_infrastructure_test` (`memory_eligible = false`), `0` open exposure/grants/unresolved intents. Proves infrastructure only, not strategy profitability. |
| V1.9.3 Periodic W32Time/NTP Clock Maintenance & Winter Policy | `LIVE_READ_ONLY_VERIFIED` | `6/6` live periodic read-only refreshes succeeded (`max |offset| <= 0.16s`); winter-only `UTC+2` policy expires `2027-03-28T00:00:00Z`; summer `UTC+3` unverified. |
| V1.9.3 Engine A 11-State Lifecycle & Passive Disconnect Recovery | `OFFLINE_VERIFIED` | Multi-heartbeat passive recovery (`>= 3` heartbeats, observation-only, `0` grant reissue) verified in `test_v20_integrated_laboratory.py`; live 2-hour observation soak (Experiment 2) awaits separate authorization. |
| V1.9.3 Engine B Security Isolation Boundary | `BLOCKED` *(OS-User Tier)* / `OFFLINE_VERIFIED` *(Process/Storage Tier)* | Env allowlist & `EngineBStorageGuard` verified via live restricted subprocess probe (`8/8` denials, `2/2` approved writes, `bridge_secret.txt` owner-only NTFS ACL); dedicated least-privilege Windows user account awaits explicit admin authorization. |
| V1.9.3 Strict Post-Trade Memory Eligibility Gate & One-Way Event Queue | `OFFLINE_VERIFIED` | Hard `memory_eligible is True` gate & idempotent `rejected_memory_admissions.jsonl` verified; `$12.29` infrastructure trade permanently excluded (`65` records / `19` overlays untouched). |
| V1.9.4 Engine B 13-State Lifecycle, 16 GB Resource Guard & Causal MTF | `OFFLINE_VERIFIED` | Pause/resume/cancel, RAM/disk backpressure, `1M`–`MULTI_YEAR` curriculum clamped at `2026-09-28`, causal BOS/ATR/volatility features, and 4-domain failure attribution verified offline. |
| V1.9.5 Experiment 1 Offline Dual-Engine Simulation & Shadow Comparator | `MOCK_INTEGRATION_VERIFIED` | Complete 16-step deterministic bounded demo flow verified against HMAC-signed `MockBrokerTransport` (`0` live orders, `0` NVIDIA calls), including daily cap, 30m cooldown, `NO_TRADE_INSUFFICIENT_RISK_BUDGET`, and shadow-vs-replay audit. |
| V1.9.5 Autonomous Demo Cohort (Experiment 4) | `NOT_AUTHORIZED` | Blocked on validated strategy promotion (`NO_VALIDATED_STRATEGY_AVAILABLE`) and per-session operator authorization. |
| V1.6.2 Matched Learning-Effectiveness Comparison (Experiment 5) | `NOT_AUTHORIZED` | Original predeclared Arms A/B/C preserved untouched; production NVIDIA NIM run awaits separate budget authorization. |
| Strategy Profitability / Empirical Learning Uplift | `BLOCKED` | `NO_VALIDATED_STRATEGY_AVAILABLE`; prior negative & falsified historical XAUUSD findings preserved honestly. |

See [V2.0 Integrated Release Report](docs/V2_0_INTEGRATED_RELEASE_REPORT.md).

## V1.9.2 — Secure Publication, Winter Clock Activation & Production Normalization Validation

**Status:**
- **Distinct Publication SHAs (Remote CI vs. Official GitHub Pages):**
  - **Remote GitHub Actions CI (`CONFLUENCE AI Offline CI`):** Prior pushed `origin/main` SHA `73d3b56` passed **3/3 jobs** (Run `#52360688616`: Python, Laravel/TS/Vite, Secret Scan). Sanitized V1.9.2 publication updates `origin/main` strictly via fast-forward; remote CI on the new HEAD SHA is verified separately after push.
  - **Official GitHub Pages Website Deployment (`#8911248612`, `.github/workflows/deploy-website.yml` Run `#52360646964`, SHA `5fe28a2`):** Live at `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/` (**`19/19` live assets HTTP `200`**, `0` console errors, `0` broken images).
- **Verified Live V1.9.2 Clock Recovery, Winter Policy Activation & Production Normalization:**
  - **Windows Time (`W32Time`) Recovery & Reconciled Multi-Source NTP (`22:08:20Z–23:47:28Z`):** `START_TYPE = 2 AUTO_START`, `STATE = 4 RUNNING`, `Leap Indicator: 0 (no warning)`, `Stratum: 5`, `Source: time.windows.com,0x9`; reconciled cumulative total **`87` attempted requests, `85` valid responses, `2` timeouts, `0` rejected, max `|offset| = 0.2368s`** (all valid responses strictly `<= 1.0s`).
  - **Shadow Validation (`905.2s`, `23:01:27Z–23:16:32Z`) & Authorized Local Production Validation (`907.24s`, `23:32:21Z–23:47:28Z`):** After passing the 15-minute shadow run (`449/449` heartbeats, `394` unique quotes, median raw lead `+7,197.768s`), `metaquotes_demo_winter_only_bounded_v192_proposal` was activated **locally only** outside Git (`E:\CONFLUENCE-DATA\checkpoints\winter_clock_policy_state.json`, code default remains `activated_in_production = False`, hard auto-expiry `2027-03-28T00:00:00Z`, **`summer_utc_plus_3_empirically_verified = False`**, all `2,721` quarantined observations untouched). The genuine 15-minute (`907.24s`) live non-executing production validation verified: `299/300` clean `10/10` clock & `9/9` pre-grant passes (`288` unique live quotes, spread `23 pts <= $0.80`), `1/300` genuine live fail-closed stale-quote rejection (`12.189s > 10.0s`) with seamless recovery, Engine A (`MT5_OBSERVATION`) `468` normalized ticks permitted / `2` stale rejected / `0` orders, `17/17` HTTP `200` Laravel `/api/v18/status` checks (`17/17` Gate `#9` blocked, `17/17` summer unverified), `0` console/network errors in headless Chrome CDP, and `20/20` (`100%`) aligned monotonic completed bars across M1/M5/M15/H1/H4.
  - **Pre-Execution Safety & Reporting Closure:** Derived `passed_count`/`blocked_count` on `ClockIntegrityGate`, separated contract metadata availability (Gate `#4`) from live spread eligibility (`<= $0.80`, Clock Check `#8`), fixed live future-lead vs. quote-age separation, fixed spread double-counting & slippage triple-counting in `risk_gate.py`, required scoped `unknown_cost_buffer_authorization_id` (`allow_unknown_broker_costs_with_buffer = False` by default), verified broker read-only `order_calc_margin` (`$35.91–$35.99`), enforced non-circular `require_bound_ea_boot_id` grant binding and halt-first cleanup, scrubbed private operational identifiers from all outgoing Git commits and public docs, and passed `297` Python + `46` Laravel tests + `web/` & `website/` TypeScript/Vite builds.
  - **Native demo execution remains BLOCKED** strictly on: (1) separate scoped authorization of conservative unknown-cost buffers (`allow_unknown_broker_costs_with_buffer = False` by default) and (2) explicit Gate `#9` single-intent demo smoke-test authorization bound to the final post-toggle `ea_boot_id`. **Zero demo or real orders submitted.** See [V1_9_2_PRE_EXECUTION_CLOSURE_REPORT.md](docs/V1_9_2_PRE_EXECUTION_CLOSURE_REPORT.md).

## V1.9.1 — Operational Validation, Public Identity & GitHub Pages

**Status:** Headless **30-minute (`1,801.47s`) live non-executing MT5 integration & dual-engine validation** completed (`897/897` OK EA heartbeats, `871` unique quotes, `31` M1 / `7` M5 / `3` M15 completed bars, `30/30` HTTP 200 dashboard checks, `1` real transient disconnect handled fail-closed, Engine A `PID 3188` vs. Engine B `PID 12960` concurrent verification, **`0` broker orders**); `100.0%` exact M1–H4 OHLC & tick-volume aggregation verified; `clock_normalizer.py` hardened (`v1.9.1-offline`, `activated_in_production = False`); Linux CI `LD_LIBRARY_PATH` fix verified; new `1600×420` editorial banner + 8 sanitized synthetic screenshots + modernized `README.md` + standalone static GitHub Pages website (`website/`, verified under `/CONFLUENCE-AI/` across 6 viewports) + `.github/workflows/deploy-website.yml` implemented and verified (`290` Python tests passed, `46` Laravel tests / `649` assertions passed). **Gate #3 (Clock) & Gate #9 (Demo Grant) remain honestly blocked; zero demo or real orders submitted.** See [V1.9.1 Operational Validation & Public Identity Report](docs/V1_9_1_OPERATIONAL_VALIDATION_AND_PUBLIC_IDENTITY_REPORT.md).

## V1.9.0 — Unified Intelligence Workspace & V1.8.2 Functional Recovery

**Status:** Complete Dorillo Portfolio UI/UX modernization (3-group / 14-page `AppShell`, Light Editorial & Deep Pine Dark themes, self-hosted OFL `Newsreader` + `DM Sans` fonts, lazy-loaded workspaces cutting initial JS by 70.4%, `Ctrl+K` Global Search, 10-concept Operator Glossary, interactive SVG candlestick chart, read-only Deterministic Position Sizing Preview), bounded read-only 6-sample `MetaQuotes-Demo` clock probe (`+7,199.807s` median), offline-verified seasonal EET/EEST normalizer (`activated_in_production = False`), live `status_snapshot.py` Gate #1 readiness wiring (**`8 / 10` gates passing**), human-readable 10-gate & 10-clock-check metadata, and all 6 backend operational status fixes are **Implemented and Verified**. Live `ConfluenceAI_ExecutionBridge` v1.8.2 EA is attached and streaming fresh heartbeats (`InpExecutionEnabled = false`, `0` broker orders). See [V1.9 Design System & Modernization Report](docs/V1_9_DESIGN_SYSTEM_AND_MODERNIZATION_REPORT.md).

## Historical Milestone Record: V1.8 / V1.8.1 / V1.8.2 (Superseded by V1.9.x Operational Status Above)

> *Note: The table below preserves the verified V1.8.2 pre-attachment milestone snapshot for historical auditability. In V1.9.0–V1.9.2, the EA was attached and verified across a live 30-minute read-only session, the 13-tab prototype UI was modernized into the 14-page Unified Intelligence Workspace, and live readiness dynamically reflects current MT5/clock state.*

**Status:** All offline architecture, V1.8.2 hardened MQL5 bridge (`confluence-mt5-bridge-v1.8.2`), pre-deployed non-executing demo terminal files (`MetaQuotes-Demo`), live read-only demo account/quote ingestion, headless Engine A/B OS runtime processes & tree-kill supervisor scripts, additive MariaDB distinct identifier columns, Laravel APIs, Live MT5 Control Center UI, and automated offline + mock-broker + concurrent OS subprocess tests are **Implemented and Verified**. **Zero live demo orders submitted; native demo smoke test remains Pending Authorization & Blocked on final clock & chart-attachment gates.**

| Capability | Verification State | Notes |
|---|---|---|
| Operating mode state machine (`HISTORICAL_RESEARCH`, `PAPER_SIMULATION`, `MT5_OBSERVATION`, `MT5_SHADOW`, `MT5_DEMO`, `REAL_ACCOUNT_READ_ONLY`) | Offline & Integration verified | Defaults to non-executing; UI mode alone cannot authorize execution |
| Hardened Native MQL5 bridge (`mql5/ConfluenceAI_ExecutionBridge.mq5`, v1.82) | Implemented, MetaEditor64 compiled (`0 errors, 0 warnings`, `161,552 B` `.ex5`) & pre-deployed to verified demo terminal | Zero DLL imports, 21-field HMAC-SHA256, single executing EA instance mutex (`INIT_FAILED` on duplicate), `ea_boot_id` stale-grant restart invalidation, pre-dispatch grant reservations, durable in-flight marker + fail-closed storage quarantine, 5 distinct broker IDs, zero `g_inAiMutation` reliance, `InpExecutionEnabled = false` |
| Account isolation, switching & equity allocation (`engine/execution/account.py`) | Live non-executing verified (`MetaQuotes-Demo`, `<redacted-demo-account>`, `DEMO`, `RETAIL_HEDGING`, `$1,000,000`) + Offline verified | Official `ACCOUNT_TRADE_MODE` enum only, continuous EA `OnTimer` switch detection, masked logins, allocation cap independent of demo balance |
| Human MT5 intervention & async/out-of-order transaction reconciliation (`engine/execution/intervention.py`) | Offline & Integration verified | Verified against async & out-of-order MT5 deals/positions using broker evidence (`DEAL_REASON`, correlated order/deal IDs) without `g_inAiMutation` |
| Production deterministic Risk Gate (`engine/execution/risk_gate.py`) | Offline & Integration verified | Broker-specific specs, strict volume-step flooring, margin check, entry vs. cost-adjusted breakeven, prohibited behaviors rejected |
| XAUUSD MTF intelligence, broker UTC/DST investigation & 10-point Clock Integrity Gate (`engine/execution/market_intelligence.py`) | Live read-only evidence + Offline verified | PC synced to `+0.081s–+0.125s` UTC; `MetaQuotes-Demo` winter `UTC+2` (`+7,200s`) empirically supported by live tick delta `+7,199.796s` (summer `UTC+3` documented/unverified); bounded `v18-broker-clock-probe` CLI prepared; all 2,721 quarantined samples preserved untouched; demo gate stays blocked pending authorized UTC mapping |
| Complete Trade Journal, 13-category failure taxonomy & 5-agent post-trade review (`engine/execution/journal.py`, `agents/post_trade_agents.py`) | Offline & Integration verified | Anti-overreaction guard, separated performance buckets, zero LLM broker access |
| Dual-Engine headless OS runtime processes (`engine/execution/runtime_workers.py`, `engine-a-run`, `engine-b-run`) & 8-stage Strategy Lifecycle | Offline, Integration & Supervisor end-to-end verified | Real `start-lab.ps1 -WithEngineA -WithEngineB` → `lab-status.ps1` → `stop-lab.ps1` (`taskkill /T /F`) verified clean start & zero leftover PIDs/listeners |
| V1.6.2 matched 3-group orchestration & V1.7.3 21-arm proposals (`agents/v162_orchestrator.py`, `agents/v173_runner.py`) | Offline verified / Production **Pending authorization** | Confirmed `awaiting_authorization` / `awaiting_approval` (3 manifests, 21 arms, `execution_enabled=false`), 0 production executions |
| Actual MT5 demo terminal bridge preparation (`engine/execution/bridge_setup.py`, `scripts/prepare-mt5-bridge.ps1`) | Live non-executing deployed & verified *(EA subsequently attached & live-verified in V1.9.0–V1.9.2)* | Pre-deployed `.ex5`, IPC directories & local-only 64-hex `bridge.key` in verified demo data path; historical V1.8.2 snapshot prior to V1.9.0 chart attachment (`InpExecutionEnabled = false`) |
| 15 V1.8 MariaDB tables + V1.8.2 distinct identifier columns, Eloquent models, Laravel loopback APIs & 13-tab Live MT5 Control Center UI | Migration, PHPUnit, TypeScript, Vite & Live localhost verified | Additive migration `2026_12_29_003001_add_v182_distinct_mt5_identifiers` applied; non-loopback requests return 403 |
| First controlled single-intent native demo smoke test (Phase 18) | **Pending authorization / Blocked on clock & EA chart attachment gates** | Never executed automatically during software implementation |

[MT5 integration](docs/MT5_INTEGRATION.md) · [Demo runbook](docs/DEMO_EXECUTION_RUNBOOK.md) · [Risk management](docs/RISK_MANAGEMENT.md) · [Manual intervention](docs/MANUAL_INTERVENTION.md) · [Local operation](docs/LOCAL_OPERATION_GUIDE.md)

## V1.7.3

The protected historical and journaled paper paths share the deterministic risk engine and completed-bar transition. Synthetic checks cover long and short execution, loss limits, gap stops, exits and restart recovery. Both dashboards show a synthetic preview and frozen proposals. The original study remains falsified and provisional. Production execution awaits clock verification, contract confirmation, a fresh exposure audit and separate operator authorization.

[Risk policy](docs/RISK_MANAGEMENT_POLICY.md) · [Execution](docs/HISTORICAL_EXECUTION_MODEL.md) · [Parity](docs/STRATEGY_PARITY.md) · [Registry](docs/EXPERIMENT_REGISTRY.md) · [Clock recovery](docs/CLOCK_RECOVERY_RUNBOOK.md)

## V1.7.2

The historical study now records fill-reconciled metrics, trial accounting, immutable selection and provisional evidence. The Paper Terminal includes a sortable candidate comparison. Clock verification and independent strategy evidence remain open. See [study and clock instructions](docs/V1_7_2_TRAINING_STUDY.md).

## V1.7.1

The read-only observer records source and receipt clocks, quarantines unresolved observations, tracks sampling reliability and produces a local report. Exact training preparation and a five-agent mock event workflow are available offline. The USD 10,000 entry draft is blocked pending verified timestamps, fees, evidence and approval. The current release adds 33 Python tests to the previous baseline. See [observation and research](docs/V1_7_1_OBSERVATION_AND_RESEARCH.md).

## V1.6.2 and V1.7 experimental preview

**Offline verified. Live entries disabled. Observation and inference require separate approvals.**

| Area | Verified scope | Gate or limitation |
|---|---|---|
| [Matched validation](docs/V1_6_2_LEARNING_EFFECTIVENESS_PLAN.md) | Frozen snapshots, A/B/C training parity, typed transcript scoring, selection barrier, paired endpoint and secondary metrics | All proposed tasks memory-empty. No external experiment or uplift claim. |
| [Paper account](docs/V1_7_LIVE_PAPER_TRADING_ARCHITECTURE.md) | Local replay, conservative risk and exit accounting, stop inbox, session reports, SQLite recovery | Only observation can use MT5. Broker execution permanently excluded. |
| [Learning](docs/POST_TRADE_LEARNING.md) | Isolated stop-distance proxy, manual approval, candidate lineage and separate finding stream | No automated strategy promotion or admission of forward evidence into historical training. |
| [Recovery](docs/LOCAL_AUTOMATION_AND_RECOVERY.md) | Transaction rollback, interruption review, disabled logon task integration | No automatic resumption or invented downtime prices. |
| [Operator console](docs/SESSION_OPERATOR_RUNBOOK.md) | Local dashboard, status polling, indicators, risk preview, position views and emergency stop | No forward entry candidate. Verify clock, data quality and session costs before revisiting. |

Local verification covered 161 Python tests including two private fixtures, 40 Laravel tests, TypeScript, Vite, a clean dependency installation, synthetic demo and loopback browser smoke tests. The checks do not establish independent profitability. No first session or external pilot was executed.

See [risk limits](docs/RISK_MANAGEMENT_POLICY.md), [execution semantics](docs/PAPER_EXECUTION_MODEL.md) and the [earlier release history](docs/IMPLEMENTATION_STATUS.md).
