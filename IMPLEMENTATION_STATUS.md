# Implementation status

## V1.9.1 — Operational Validation, Public Identity & GitHub Pages

**Status:** Headless **30-minute (`1,801.47s`) live non-executing MT5 integration & dual-engine validation** completed (`897/897` OK EA heartbeats, `871` unique quotes, `31` M1 / `7` M5 / `3` M15 completed bars, `30/30` HTTP 200 dashboard checks, `1` real transient disconnect handled fail-closed, Engine A `PID 3188` vs. Engine B `PID 12960` concurrent verification, **`0` broker orders**); `100.0%` exact M1–H4 OHLC & tick-volume aggregation verified; `clock_normalizer.py` hardened (`v1.9.1-offline`, `activated_in_production = False`); Linux CI `LD_LIBRARY_PATH` fix verified; new `1600×420` editorial banner + 8 sanitized synthetic screenshots + modernized `README.md` + standalone static GitHub Pages website (`website/`, verified under `/CONFLUENCE-AI/` across 6 viewports) + `.github/workflows/deploy-website.yml` implemented and verified (`290` Python tests passed, `46` Laravel tests / `649` assertions passed). **Gate #3 (Clock) & Gate #9 (Demo Grant) remain honestly blocked; zero demo or real orders submitted.** See [V1.9.1 Operational Validation & Public Identity Report](docs/V1_9_1_OPERATIONAL_VALIDATION_AND_PUBLIC_IDENTITY_REPORT.md).

## V1.9.0 — Unified Intelligence Workspace & V1.8.2 Functional Recovery

**Status:** Complete Dorillo Portfolio UI/UX modernization (3-group / 14-page `AppShell`, Light Editorial & Deep Pine Dark themes, self-hosted OFL `Newsreader` + `DM Sans` fonts, lazy-loaded workspaces cutting initial JS by 70.4%, `Ctrl+K` Global Search, 10-concept Operator Glossary, interactive SVG candlestick chart, read-only Deterministic Position Sizing Preview), bounded read-only 6-sample `MetaQuotes-Demo` clock probe (`+7,199.807s` median), offline-verified seasonal EET/EEST normalizer (`activated_in_production = False`), live `status_snapshot.py` Gate #1 readiness wiring (**`8 / 10` gates passing**), human-readable 10-gate & 10-clock-check metadata, and all 6 backend operational status fixes are **Implemented and Verified**. Live `ConfluenceAI_ExecutionBridge` v1.8.2 EA is attached and streaming fresh heartbeats (`InpExecutionEnabled = false`, `0` broker orders). See [V1.9 Design System & Modernization Report](docs/V1_9_DESIGN_SYSTEM_AND_MODERNIZATION_REPORT.md).

## V1.8 / V1.8.1 / V1.8.2 — MT5 Integrated Adaptive Trading Laboratory & Final Demo Readiness

**Status:** All offline architecture, V1.8.2 hardened MQL5 bridge (`confluence-mt5-bridge-v1.8.2`), pre-deployed non-executing demo terminal files (`MetaQuotes-Demo`), live read-only demo account/quote ingestion, headless Engine A/B OS runtime processes & tree-kill supervisor scripts, additive MariaDB distinct identifier columns, Laravel APIs, Live MT5 Control Center UI, and automated offline + mock-broker + concurrent OS subprocess tests are **Implemented and Verified**. **Zero live demo orders submitted; native demo smoke test remains Pending Authorization & Blocked on final clock & chart-attachment gates.**

| Capability | Verification State | Notes |
|---|---|---|
| Operating mode state machine (`HISTORICAL_RESEARCH`, `PAPER_SIMULATION`, `MT5_OBSERVATION`, `MT5_SHADOW`, `MT5_DEMO`, `REAL_ACCOUNT_READ_ONLY`) | Offline & Integration verified | Defaults to non-executing; UI mode alone cannot authorize execution |
| Hardened Native MQL5 bridge (`mql5/ConfluenceAI_ExecutionBridge.mq5`, v1.82) | Implemented, MetaEditor64 compiled (`0 errors, 0 warnings`, `161,552 B` `.ex5`) & pre-deployed to verified demo terminal | Zero DLL imports, 21-field HMAC-SHA256, single executing EA instance mutex (`INIT_FAILED` on duplicate), `ea_boot_id` stale-grant restart invalidation, pre-dispatch grant reservations, durable in-flight marker + fail-closed storage quarantine, 5 distinct broker IDs, zero `g_inAiMutation` reliance, `InpExecutionEnabled = false` |
| Account isolation, switching & equity allocation (`engine/execution/account.py`) | Live non-executing verified (`MetaQuotes-Demo`, `****8663`, `DEMO`, `RETAIL_HEDGING`, `$1,000,000`) + Offline verified | Official `ACCOUNT_TRADE_MODE` enum only, continuous EA `OnTimer` switch detection, masked logins, allocation cap independent of demo balance |
| Human MT5 intervention & async/out-of-order transaction reconciliation (`engine/execution/intervention.py`) | Offline & Integration verified | Verified against async & out-of-order MT5 deals/positions using broker evidence (`DEAL_REASON`, correlated order/deal IDs) without `g_inAiMutation` |
| Production deterministic Risk Gate (`engine/execution/risk_gate.py`) | Offline & Integration verified | Broker-specific specs, strict volume-step flooring, margin check, entry vs. cost-adjusted breakeven, prohibited behaviors rejected |
| XAUUSD MTF intelligence, broker UTC/DST investigation & 10-point Clock Integrity Gate (`engine/execution/market_intelligence.py`) | Live read-only evidence + Offline verified | PC synced to `+0.081s–+0.125s` UTC; `MetaQuotes-Demo` documented EET/EEST (`UTC+2` winter / `UTC+3` summer) confirmed by live tick delta `+7,199.796s`; bounded `v18-broker-clock-probe` CLI prepared; all 2,721 quarantined samples preserved untouched; demo gate stays blocked pending authorized UTC mapping |
| Complete Trade Journal, 13-category failure taxonomy & 5-agent post-trade review (`engine/execution/journal.py`, `agents/post_trade_agents.py`) | Offline & Integration verified | Anti-overreaction guard, separated performance buckets, zero LLM broker access |
| Dual-Engine headless OS runtime processes (`engine/execution/runtime_workers.py`, `engine-a-run`, `engine-b-run`) & 8-stage Strategy Lifecycle | Offline, Integration & Supervisor end-to-end verified | Real `start-lab.ps1 -WithEngineA -WithEngineB` → `lab-status.ps1` → `stop-lab.ps1` (`taskkill /T /F`) verified clean start & zero leftover PIDs/listeners |
| V1.6.2 matched 3-group orchestration & V1.7.3 21-arm proposals (`agents/v162_orchestrator.py`, `agents/v173_runner.py`) | Offline verified / Production **Pending authorization** | Confirmed `awaiting_authorization` / `awaiting_approval` (3 manifests, 21 arms, `execution_enabled=false`), 0 production executions |
| Actual MT5 demo terminal bridge preparation (`engine/execution/bridge_setup.py`, `scripts/prepare-mt5-bridge.ps1`) | Live non-executing deployed & verified | Pre-deployed `.ex5`, IPC directories & local-only 64-hex `bridge.key` in verified demo data path; `/api/v18/status` receives live `MetaQuotes-Demo` account, equity & XAUUSD quotes; awaiting operator drag-onto-chart (`InpExecutionEnabled = false`) for live EA heartbeat |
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
