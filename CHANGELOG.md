# Changelog

All notable milestones and verified engineering changes for **CONFLUENCE AI** are documented in this file.

---

## [V2.0.0-rc5.2] — Token Architecture Refinement, Headroom Protection & Genesis II Telemetry (2026-12-30)

- **Layered Token Estimation & Headroom Engine (`agents/token_architecture.py`):** Resolves the Operation Genesis Phase 3 truncation failure (`req-408c3f223b33`, where 1-byte/token pessimism estimated `393` input tokens as `1,162` and compressed Market Analyst `output_cap` to `480`). Introduces a model-specific layered interface (verified local tokenizer check -> character-class-aware conservative estimator for `qwen/qwen4-35b-a3b` -> `1 byte/token + 128` worst-case fallback), separates all 13 token accounting concepts, enforces role minimum completion headroom (`900/1200/900/1200/900`) and remaining-mandatory-agent capacity protection within the preserved `12,000`-token grant ceiling, and adds deterministic local evidence compaction.
- **Truncation Lifecycle & Timeout Feasibility (`agents/providers/bounded_transport.py`, `agents/providers/nvidia_nim.py`, `agents/budget_ledger.py`, `agents/research_workflow.py`):** Adds `RESEARCH_V52` (`connect=10s`, `write=10s`, `pool=5s`, `read_idle=150s`, `absolute=165s`, fitting 5 sequential agents inside the `900s` grant TTL), classifies `finish_reason="length"` strictly as `OUTPUT_TRUNCATED` without repairing partial JSON, and upgrades `SharedBudgetLedger.mark_structured_validation()` so truncated/failed responses record terminal validation states cleanly without masking secondary exceptions.
- **Operation Genesis II Telemetry (`engine/execution/operation_status.py`, `status_snapshot.py`, `AiResearchTeamWorkspace.tsx`):** Exposes persisted read-only `operation_genesis_ii_status` including per-agent estimated/reserved/confirmed token accounting, headroom, finish reasons, latency, research progress, and Experiment 3 readiness blockers without hardcoding success or leaking secrets.

---

## [V2.0.0-rc5.1] — Deterministic Structured Response Compatibility & Genesis Projections (2026-12-30)

- **Deterministic JSON Response Normalizer (`agents/response_normalizer.py`):** Accepts strictly one complete raw JSON object (`RAW_JSON_ACCEPTED`) or one complete Markdown JSON code fence encompassing the entire response (`SINGLE_JSON_FENCE_NORMALIZED`). Removes arbitrary-prose brace extraction (`find('{')`/`rfind('}')`) in `_extract_json_object()` and strictly rejects surrounding prose, nested/incomplete fences, duplicate keys, multiple objects, non-finite numeric constants (`NaN`/`Infinity`), top-level arrays, oversized responses, and excessive nesting.
- **Minimal Probe & Agent Validation (`agents/minimal_inference.py`, `agents/research_workflow.py`, `agents/budget_ledger.py`):** Refined minimal system prompt to forbid Markdown fences explicitly while deterministically validating fenced or raw JSON without semantic repair, preserving raw response hashes and normalization classifications on `SharedBudgetLedger`. Offline replay of archived Operation 07A response (`req-5b7531f32508`) verified `SINGLE_JSON_FENCE_NORMALIZED` + `STRUCTURED_RESPONSE_VALIDATED` while leaving original Operation 07A historical classification (`LIVE_INFERENCE_RESPONSE_INVALID`) untouched.
- **Persisted Dashboard Projections (`engine/execution/operation_status.py`, `status_snapshot.py`, `AiResearchTeamWorkspace.tsx`):** Added read-only `operation_07a_status` and `operation_genesis_status` projections surfacing persisted phase progression, HTTP/token consumption, validation outcomes, and blockers without hardcoding results or exposing secrets.

---

## [V2.0.0-rc5] — Inference Reliability & Research Integrity (2026-12-31)

- Added scoped request deadlines, conservative role budgets, structured response checks and bounded SSE parsing for offline verification. Live streaming requires capability evidence and explicit authorization.
- Preserved unknown usage after dispatch. A catalog listing confirms availability in the catalog only. Operation 07 ended partially completed after the first inference timed out.
- Fixed execution-aware cost stress to preserve all non-cost controls. Added canonical lineage checks, coverage reporting and dependence diagnostics.
- Added isolated evidence review and per-candidate retrieval diagnostics. The dashboard reads sealed operation records and reports the worker independently.
- Operation 07A awaits separate authorization. Operation 07B depends on a successful minimal verification. Execution authority remains denied.

## [V2.0.0-rc4] — Live AI Research Activation & Evidence Intelligence (2026-12-30)

### Motivation (Operation 06 Verified Findings & NVIDIA Catalog-Grant Blocker)
- Operation 06 (`operation06_diversified_ai_research_20261230T114000Z`) evaluated `26` primary trials (`21` rejected, `5` inconclusive, `0` validation candidates) plus `9` execution-aware stress reruns (`35` registered trials, `61` scored replay invocations + `1` determinism check = `62` total, `0` holdout accesses). Its approved bounded live NVIDIA five-agent pilot (`1` read-only `GET /v1/models` + `5` `POST /v1/chat/completions` = `6` HTTP calls, `<= 12,000` tokens) failed closed with `0` external calls because legacy `NvidiaNimProvider.list_models()` hard-blocked non-mock calls and V1 grants/ledgers lacked separate category-aware counters (`CATALOG_DISCOVERY` vs. `CHAT_COMPLETION_INFERENCE`).

### Added & Hardened
- **Category-Aware External Request Policy (`agents/external_request_policy.py`, `external-request-category-v2`):** Enumerates strictly `CATALOG_DISCOVERY` (`GET /v1/models`, max `1`/job, `0` inference tokens) and `CHAT_COMPLETION_INFERENCE` (`POST /v1/chat/completions`, max `5`/job, `<= 12,000` tokens) with zero generic HTTP category, strict URL/origin/scheme/port/method/path/encoding normalization, `follow_redirects=False` (HTTP 3xx blocked), 9 explicit `ModelAvailabilityStatus` states (`NOT_CHECKED` default), and 7 durable `RequestLifecycleState` values.
- **Single-Job External Grant V2 (`agents/external_grants.py`, `single-job-external-grant-v2`):** Adds `issue_grant_v2(...)` and `validate_v2_grant_consistency(...)` enforcing `max_catalog_requests <= 1`, `max_inference_requests <= 5`, `max_total_http_requests <= 6`, `max_tokens <= 12,000`, `max_concurrency = 1`, `automatic_retries = 0`, `ttl_seconds <= 900`, and `execution_authority = "DENIED"`. Preserves V1 grants read-only for audit (V1 grants NEVER acquire catalog authority; unknown grant schemas fail closed).
- **Shared Budget Ledger V2 & Scoped Provider (`agents/budget_ledger.py`, `agents/providers/nvidia_nim.py`):** Extends `SharedBudgetLedger` to `shared-external-budget-ledger-v2` with separate catalog, inference, total HTTP, input/output token, and unresolved counters (`25` HTTP / `25` inference / `50,000` tokens daily pilot cap; catalog counts toward daily HTTP with `0` inference tokens; duplicate `request_id` rejected; missing provider usage conservatively retained as unresolved; historical `req-91a85419926a` = `4,162` tokens on `2026-12-26` preserved untouched). Upgrades `NvidiaNimProvider.list_models()` to require a valid V2 grant + active worker job + ledger reservation + endpoint validation, while keeping `test_connection()` strictly blocked without scoped worker authorization.
- **Scoped Six-Request Mock Orchestration, Signal Semantics & Financing (`agents/research_workflow.py`, `engine/research/replay_v3.py`, `engine/research/financing.py`):** Added full 20-step `run_scoped_six_request_research_workflow()` (`1` mock catalog + `5` mock inference = `6` HTTP over real GrantStore/Ledger/Worker/Provider + `MockTransport`, `0` live external calls), opt-in versioned `ReplayV3Config.entry_mode` (`STATE_REENTRY` default, `EDGE_TRIGGERED_ENTRY`, `CONFIRMED_REARM_ENTRY`), and opt-in `FinancingScenarioPolicy` (`financing-policy-v1`, `unknown_disclosed` default vs. labeled `conservative_sensitivity_scenario`).
- **Operation 06 Reconciliation, 14-Proposal Review & Causal Evidence Retrieval (`agents/evidence_review_rc4.py`):** Reconciled Operation 06 reporting append-only without modifying original archives (`61` scored + `1` determinism check = `62` total invocations; confirmed `OP06-T23` received `ANALYTICAL_COST_SENSITIVITY` only), reviewed all `14` Operation 06 memory proposals individually in an isolated namespace (`1` eligible, `2` require correction/split, `9` scope-restricted, `2` insufficient evidence, `0` production memory mutations), and implemented `CausalReviewedEvidenceRetriever` enforcing anti-temporal-leakage filtering and side-by-side conflict preservation.
- **Dashboard Telemetry (`status_snapshot.py`, `types.ts`, `AiResearchTeamWorkspace.tsx`, `AdaptiveLearningWorkspace.tsx`, `ExperimentationLabWorkspace.tsx`, `SystemHealthWorkspace.tsx`):** Exposed `rc4_live_ai_activation` surfacing category-aware V2 ceilings, Grant V2 status, honest `NOT_CHECKED` model availability (never fabricating live NVIDIA connectivity or exposing credentials), Operation 06 review breakdown, and Operation 07 `PREPARED_NOT_AUTHORIZED` status.

### Verified (Offline, Regression & 10-Minute Non-Executing Operational Smoke Test)
- Passed comprehensive **R1–R15** suite (`tests/test_v20_rc4_live_ai_activation.py`, `30` tests), full Python regression (**`378` passed, `2` skipped**), full Laravel regression (**`50` passed, `769` assertions**), `web/` `tsc --noEmit` (`0` errors) + Vite production build (`680` modules), repository secret scan (`0` hits), and a genuine **10-continuous-minute (`603.52s`) non-executing operational smoke test** (`LIVE_PASSIVE_OBSERVATION_PLUS_ISOLATED_SYNTHETIC_AND_MOCK_SIX_REQ`, `38/38` HTTP `200` `/api/v18/status` polls, `20`-step mock six-request workflow `6/6` HTTP / `consumed_completed` / `0` live calls, `5` sandbox jobs -> `PAUSED / session_cap_pause`, `0` broker orders, `0` live NVIDIA calls, `492/492` protected files SHA-256 unchanged). Prepared Operation 07 (`6` hypotheses, `12` primary + `6` stress = `18` trials, `4` sessions, `30` min, untouched reserved AI slot `OP07-T12`, proposed V2 grant NOT activated) awaiting separate operator authorization.

---

## [V2.0.0-rc3] — Research Integrity, Adaptive Strategy Intelligence & Quantitative Validation (2026-12-30)

### Motivation (Operation 05 Authoritative Findings Preserved Untouched)
- Operation 05 evaluated all 21 frozen V1.7.3 experimental arms (`OPERATION_COMPLETED`, `NO_VALIDATED_STRATEGY_AVAILABLE`, `ADDITIONAL_RESEARCH_REQUIRED`, `0` validation candidates, `2` rejected, `19` inconclusive, `0` holdout accesses). It confirmed four research-harness root causes inside legacy `ma20-60-protected-v2` and frozen manifests without weakening statistical gates: (1) mark-to-stop profit giveback breaching the 1% `aggregate` cap on winning trades; (2) 3 consecutive losses permanently halting multi-year replays; (3) scheduled XAUUSD daily rollovers triggering `"missing_bar"` closures and indicator resets; and (4) `$1,000` / `0.02`-lot Family C exit manifests rejecting `60/60` validation signals. Legacy `ma20-60-protected-v2`, Operation 05 results, and production research memory (`65` records / `19` overlays / `2,721` quarantined observations) remain preserved untouched.

### Added (Versioned `engine/research/` Engine, AI Proposal Firewall, Diversified Primitives & Memory v3)
- **Explicit 4-Component Risk Accounting (`engine/research/risk_accounting.py`, `research-risk-v3`):** Separates `initial_planned_risk_usd`, `remaining_entry_relative_risk_usd`, `current_mark_to_stop_exposure_usd`, `unrealized_profit_giveback_usd`, and `portfolio_aggregate_risk`. Favorable price moves no longer cause false aggregate entry-risk halts, while stop removal (`CRITICAL_STOP_LOSS_REMOVED`), stop widening above aggregate caps (`UNAUTHORIZED_STOP_WIDENING_EXCEEDS_AGGREGATE_RISK`), and drawdown halts remain strictly fail-closed.
- **8-State Simulated-Time Lifecycle (`engine/research/lifecycle.py`, `research-lifecycle-v3`):** Implements `ACTIVE`, `COOLDOWN` (default 3 losses → 30 min strictly simulated time), `DAILY_LIMIT_REACHED`, `WEEKLY_LIMIT_REACHED`, `DRAWDOWN_HALTED`, `EMERGENCY_HALTED`, `DATA_QUARANTINED`, and `COMPLETED` with restart-safe checkpoints and explicit historical timestamp-convention disclosure.
- **6-Class Market Session & Gap Intelligence (`engine/research/market_sessions.py`):** Distinguishes `CONTINUOUS_MARKET`, `SCHEDULED_SESSION_BREAK`, `SCHEDULED_WEEKEND_CLOSURE`, `KNOWN_HOLIDAY_CLOSURE`, `UNEXPECTED_DATA_GAP`, and `UNKNOWN_GAP`, supports per-strategy `OvernightPositionPolicy`, preserves indicators only across corroborated scheduled closures without synthesizing candles or retroactively shifting timestamps, and resolves reopening gap-through-stop fills conservatively at the reopening open.
- **Pre-Registration Sizing Feasibility & Shared Shadow Parity (`engine/research/feasibility.py`, `parity.py`, `replay_v3.py`):** Implements training-only feasibility screening with 7 explicit rejection codes (strict floor-to-step, never rounding up to `min_lot`) and shared deterministic entry/sizing/rejection calculations verified across synthetic research-vs-shadow parity tests while keeping research completely isolated from MT5 credentials/grants/IPC.
- **Execution-Aware Cost Stress (`engine/research/cost_stress.py`):** Explicitly separates `ANALYTICAL_COST_SENSITIVITY` (`0` extra reruns) from `EXECUTION_AWARE_COST_STRESS` (full `1.0x/1.5x/2.0x/3.0x` deterministic reruns capturing actual lot-flooring, feasibility, cooldown, and drawdown divergence).
- **Engine B Telemetry Fix & Research Lifecycle (`engine/execution/engine_b_runtime.py`, `runtime_workers.py`):** Fixed the verified defect where session-cap deferred jobs displayed `BACKTESTING` instead of `PAUSED`; now accurately reports `PAUSED` with explicit `pause_category = "session_cap_pause"` (distinct from `operator_pause` and `resource_pause`), 12-stage `ResearchOrchestrationPhase`, and 10 `ResearchJobCategory` values.
- **Structured Five-Agent Workflow, AI Firewall & Budget Governance (`agents/research_workflow.py`):** Added 11-field `InterAgentMessage` envelopes, deterministic `validate_ai_research_proposal()` firewall blocking executable code, holdout requests, broker orders, fabricated evidence refs, and `>1%` risk overrides, conservative `NvidiaBudgetPolicyRc3` pilot ceilings (`5 req / 12k tok` per cycle, `25 req / 50k tok` per day, `0` retries, disabled by default), 8-category non-retrying failure handler, and offline 9-step mock five-agent cycle (`0` external calls).
- **Diversified Causal Strategy Primitives, Exposure Ledger, Statistical Audit & Evidence Memory v3 (`backtesting/strategies/rc3_primitives.py`, `engine/data/exposure_ledger.py`, `agents/statistical_audit.py`, `agents/evidence_memory_v3.py`):** Added 6 strictly causal strategy primitives (`trend_continuation`, `breakout_retest`, `mean_reversion_zscore`, `volatility_filtered_trend`, `bidirectional_structure`, `mtf_confluence`) across `XAUUSD`/`EURUSD` (`M15`/`H1`/`H4`), append-only analytical exposure tracking blocking sealed holdouts, preserved frozen Operation 05 statistical qualification thresholds (`DSR >= 0.95`, Holm `alpha = 0.05`), and 15-field `research-evidence-memory-v3.0` schema (6 memory categories, 7 loss-attribution categories, sandbox-verified without mutating production memory).
- **Additive Dashboard Upgrades (`status_snapshot.py`, `types.ts`, `RiskSafetyWorkspace.tsx`, `AiResearchTeamWorkspace.tsx`, `ExperimentationLabWorkspace.tsx`, `AdaptiveLearningWorkspace.tsx`):** Exposed `rc3_research_intelligence` telemetry (separated 4-component risk measurements, Engine B pause provenance, mock-vs-live AI budget governance, strategy exposure status, and isolated evidence memory proposals) while preserving the Dorillo Portfolio design system.

### Verified (Offline, Regression & 10-Minute Bounded Smoke Test — Zero External Calls / Zero Orders)
- Passed **R1–R10** validation campaign (`tests/test_v20_rc3_research_intelligence.py`), full Python regression (**`348` passed, `2` skipped**), full Laravel regression (**`49` passed, `746` assertions**), `web/` `tsc --noEmit` (`0` errors) + Vite build (`680` modules), restricted-process isolation probe (`8/8` denies, `2/2` allows), and a genuine **10-continuous-minute (`601.7s`) non-executing operational smoke test** (`LIVE_PASSIVE_OBSERVATION_PLUS_ISOLATED_SYNTHETIC_RESEARCH`, `38/38` HTTP `200` `/api/v18/status` checks, `5/6` sandbox jobs executed with live `PAUSED / session_cap_pause` telemetry verified, `0` broker orders, `0` grants, `0` NVIDIA calls, `379/379` protected files SHA-256 unchanged). Prepared Operation 06 (`12` primary hypotheses, `35` total trials) awaiting separate operator authorization.

---

## [V2.0.0-rc2] — Windows NTFS Atomic-Write Recovery, Safe Checkpoint Reads & Storage Reliability Telemetry (2026-12-30)

### Defect Confirmed & Repaired
- **Confirmed Root Cause:** During the initial Experiment 2 startup on `V2.0.0-rc1`, Engine A exited after 34 seconds with `PermissionError: [WinError 5] Access is denied` inside `ResearchStorage.atomic_write_bytes()` (`os.replace(tmp_path, dest)`) while replacing `checkpoints/engine_a_checkpoint.json` under concurrent dashboard `/api/v18/status` checkpoint reads on Windows NTFS.
- **Bounded Atomic-Write Recovery (`engine/storage.py`):** Added `_replace_with_bounded_retry()` (shared by `atomic_write_bytes` and `atomic_write_parquet`) retrying **only** Windows transient sharing/access/lock errors (`WinError 5, 32, 33`) up to a hard maximum of **8 attempts** within a strict **500 ms cumulative sleep budget** (`(15, 25, 40, 60, 80, 110, 150) ms = 480 ms`), preserving pure `os.replace()` atomicity, never deleting destinations, never falling back to non-atomic writes, cleaning `.tmp` files on failure, and propagating permanent/exhausted errors. Also hardened `BackgroundResearchWorker._queue_lock()` (`agents/worker.py`) lock-file unlink release against Windows NTFS transient sharing contention.
- **Fail-Closed Critical Checkpoint Halt (`engine/execution/runtime_workers.py`):** If critical checkpoint persistence fails after bounded retries, Engine A immediately revokes active demo grants, fails closed `OperatingModeMachine`, persists emergency stop and sanitized incident evidence, and exits cleanly instead of continuing with uncertain durable state.
- **Safe Checkpoint Reads & Storage Reliability Telemetry (`engine/storage.py`, `engine/execution/dual_engine.py`, `engine/execution/status_snapshot.py`, `SystemHealthWorkspace.tsx`):** Added `read_json_safe()` (up to 3 bounded attempts, `<= 120 ms` cap) for checkpoints and safety-critical gateway ledgers. Unreadable/corrupted checkpoints report exact availability and last-known-good age separately without fabricating healthy status, force fail-closed `EXECUTION_HALTED` / `EMERGENCY STOPPED` / `grant_issuable = false`, and expose sanitized `storage_reliability` telemetry (`atomic_replace_retries_total`, `atomic_replace_retry_recoveries_total`, `atomic_replace_retry_exhausted_total`, `atomic_replace_max_retry_delay_ms`, `checkpoint_write_failures_total`, `checkpoint_read_failures_total`, `last_successful_checkpoint_utc`) with zero log spam on normal first-attempt writes.
- **Verification:** Added `tests/test_v20_rc2_storage_reliability.py` (11 tests including real Win32 `CreateFileW(dwShareMode=0)` file-sharing violation and multi-threaded concurrent NTFS stress). Passed **`337` Python tests (`2` skipped)**, **`48` Laravel tests (`728` assertions)**, `web/` & `website/` TypeScript + Vite builds, **`227/227` protected files SHA-256 unchanged**, and a separate **5-minute (`300.19s`) live concurrent NTFS pre-soak** (`5,796` concurrent reads, `574` checkpoint writes, `52/52` HTTP `200` `/api/v18/status` polls, `2/2` sandbox jobs, `0` unexpected exits, `0` corruptions, `0` `.tmp` leaks, `0` orphans, `0` broker orders, `0` grants, `0` NVIDIA calls — including live recovery from a genuine Windows `WinError 5` on `engine_b_checkpoint.json` in `15.0 ms` on attempt #2).

---

## [V2.0.0-rc1] — Integrated V1.9.3, V1.9.4, V1.9.5 & V2.0 Autonomous Research & Demo Laboratory Release Candidate (2026-12-30)

### V1.9.2b Native Execution Infrastructure Verification Closure
- Completed the first verified single-trade native MT5 demo infrastructure test (`XAUUSD SELL 0.01`, entry `3573.38`, initial SL `3588.42` → manually modified SL `3583.42`, TP `3550.92`, halt-first disable before manual client close at `3561.09`, realized `+$12.29`, distinct opening/closing order & deal tickets reconciled, manual-override detection confirmed in `~0.31s`, post-closure `0` open positions / `0` pending orders / `0` active grants / `0` unresolved intents, `0` research memory changes). Classified exclusively as `native_demo_infrastructure_test` (`infrastructure_test_trade = true`, `memory_eligible = false`, `autonomous_strategy_eligible = false`). Proves infrastructure reliability only, not strategy profitability.

### V1.9.3 — Autonomous Dual-Engine Lifecycle, Passive Recovery, OS/Storage Isolation & Research Eligibility Guard
- Added explicit 11-state `EngineALifecycleState` (`STOPPED` through `RECOVERING`) mapped cleanly onto `OperatingModeMachine` in `engine/execution/modes.py` and `engine/execution/engine_a_supervisor.py` with append-only incident logging (`checkpoints/engine_a_incidents.jsonl`).
- Added fail-closed `PassiveRecoveryTracker` requiring `>= 3` consecutive advancing fresh EA heartbeats with verified demo account/terminal/protocol/clock/reconciliation state before restoring passive `MT5_OBSERVATION` only (never reissuing grants, replaying commands, extending sessions, resuming entries, or clearing uncertain quarantine).
- Added real Engine B security isolation (`engine/execution/isolation.py`, CLI `v20-isolation-audit`): minimal environment allowlist (`CONFLUENCE_ENGINE_ROLE=engine_b_isolated`, `CONFLUENCE_EXECUTION_AUTHORITY=DENIED`), `EngineBStorageGuard` denying bridge secrets/inbox/grants/intents/frozen-strategy/holdouts, verified live restricted subprocess boundary probe (`8/8` denials, `2/2` approved writes, `bridge_secret.txt` NTFS owner-only verified), and transparent reporting of the remaining non-admin OS-user separation blocker.
- Added strict post-trade `evaluate_post_trade_memory_eligibility()` gate (`memory_eligible is True`), idempotent `RejectedMemoryAdmissionLog` (`trade_journal/rejected_memory_admissions.jsonl`), and schema-versioned one-way `InterEngineEventPipeline` (`engine/execution/research_pipeline.py`) wired directly into Engine A and Engine B (`engine/execution/runtime_workers.py`).

### V1.9.4 — Continuous Engine B Lifecycle, 16 GB Local Resource Guard, Curriculum & Causal Multi-Dimensional MTF
- Added observable 13-state `EngineBWorkloadState`, durable `EngineBControlStore` (pause/resume/cancel/checkpoint via CLI `engine-b-control` and Laravel controller), and V1.9.4 provider governance ceilings (`5 req / 12k tok` per job, `25 req / 50k tok` per UTC day, `0` retries; external NVIDIA disabled by default) in `engine/execution/engine_b_runtime.py`.
- Added real host RAM/disk `LocalHardwareResourceGuard` (`engine/execution/resource_guard.py`, Win32 `GlobalMemoryStatusEx` + POSIX fallback) prioritizing Engine A responsiveness by pausing Engine B under elevated pressure and rejecting new execution under critical pressure.
- Added `HistoricalResearchCurriculum` (`engine/data/curriculum.py`, CLI `v20-curriculum-status`) supporting `1M`/`3M`/`6M`/`1Y`/`MULTI_YEAR` chronological windows across validated XAUUSD/EURUSD archives strictly clamped at sealed holdout cutoff `2026-09-28T00:00:00Z`.
- Extended `engine/execution/market_intelligence.py` with causal confirmed break-of-structure (`confirmed_bos_state`), `trend_regime_phase`, `price_extension_atr`, `volatility_regime`, `abnormal_candle_flag`, `is_rollover_or_maintenance_window`, and explicitly labeled `broker_tick_volume_not_exchange_volume` liquidity proxy.
- Added 4-domain trade failure attribution (`strategy_related`, `execution_related`, `infrastructure_related`, `human_related`) to `agents/failure_taxonomy.py` blocking single-trade automatic strategy modification or promotion.

### Scientific Strategy Validation & V1.9.5 — Bounded Autonomous Demo Runtime & Broker Cost Calibration
- Added V2.0 stage equivalence mapping, provenance metadata, and authoritative `NO_VALIDATED_STRATEGY_AVAILABLE` eligibility summary to `agents/strategy_lifecycle.py` plus consolidated `evaluate_candidate_evidence()` (DSR, Holm adjustment, `None` for undefined metrics, holdout guard) in `agents/candidate_evaluator.py`.
- Added `BrokerCostCalibrationTracker` (`engine/execution/cost_calibration.py`) retaining conservative cost buffers until statistically sufficient observed fill samples (`>= 20`) exist.
- Added `V195BoundedDemoPolicy`, `BoundedAutonomousDemoRuntime` (16-step deterministic workflow, UTC daily entry cap `3/day`, `>= 30m` post-stop-out cooldown, `NO_TRADE_INSUFFICIENT_RISK_BUDGET`, explicit non-liquidating `SessionEndExposurePolicy`), and Experiment 3 `compare_shadow_vs_deterministic_replay()` in `engine/execution/autonomous_session.py`.

### V2.0 — Unified Intelligence Workspace Completion & Operations Consolidation
- Upgraded `/api/v18/status` snapshot (`version: "2.0.0-rc1"`) with Engine A/B lifecycle telemetry, Resource Guard, OS Isolation Audit, Cost Calibration, Strategy Eligibility, V1.9.5 bounded policy state, and Section 16 Release Acceptance Matrix.
- Updated `TradeJournalWorkspace.tsx` (6 isolated performance buckets including `Native Demo — Infrastructure Test`, Broker Cost Calibration card, fixed Python schema field bindings), `SystemHealthWorkspace.tsx` (12 subsystems + V2.0 Release Acceptance Matrix), `RiskSafetyWorkspace.tsx` (exact `80 pts` / risk limit alignment), `OverviewWorkspace.tsx`, `AdaptiveLearningWorkspace.tsx`, `AiResearchTeamWorkspace.tsx`, and consolidated PowerShell launchers (`scripts/start-lab.ps1`, `scripts/lab-status.ps1`).
- Verified offline: `326` Python tests passing (`2` skipped), `48` Laravel tests (`711` assertions), `tsc --noEmit` `0` errors, `web/` & `website/` Vite builds green, `240/240` protected files SHA-256 identical before/after, and live localhost HTTP `200` API & HTML verified.

---

## [V1.9.2b] — Live MT5 IPC Extension Repair, Mutually Authenticated Non-Trading Handshake & Evidence-Based Quarantine Reconciliation (2026-12-29)

### Root Cause Established Live & Fixed
- **MT5 File Sandbox `.cmd` Restriction Directly Reproduced Live:** During controlled live infrastructure testing, MetaTrader 5 Build 6416 failed every MQL5 file operation (`FileFindFirst` exact, `FileFindFirst` wildcard `*.cmd`, `FileOpen`, `FileDelete`) on `.cmd` files with **`GetLastError() = 5002` (`ERR_WRONG_FILENAME`)**, while `.cmd.txt` in the identical sandbox directory succeeded across all five operations with **`GetLastError() = 0`**.
- **Protocol Bump (`confluence-mt5-bridge-v1.9.2b`):** Explicitly bumped the Python/MQL5 bridge protocol version so incompatible binaries fail closed (`bridge_protocol_compatible = false`) and can never communicate silently.
- **Canonical Command & Secret Paths:** Migrated command transport to atomic `.tmp` → **`inbox/<command_id>.cmd.txt`** (legacy `.cmd` files are never processed) and migrated the local shared HMAC secret to unambiguous **`bridge_secret.txt`** with restrictive owner-only filesystem permissions (strictly excluded from Git, `.gitignore`, CI scans, heartbeats, and API responses).
- **Mutually Authenticated Non-Trading IPC Handshake:** Added `DiagnosticHandshakeEnvelope` / `DiagnosticHandshakeAck` (`engine/execution/bridge_protocol.py`, CLI `v18-ipc-handshake`) and `ProcessNonTradingHandshake` (`mql5/ConfluenceAI_ExecutionBridge.mq5`, `#property version "1.93"`, `ea_version = "1.9.2b"`), structurally incapable of invoking broker order APIs, bound to fresh random nonces, live `ea_boot_id`, short TTL expiration, and replay protection. Verified **`10 / 10` consecutive live handshakes** (`203–610 ms`) while Global Algo Trading was OFF, `InpExecutionEnabled = false`, `0` grants existed, and execution quarantine remained active.
- **Non-Secret IPC Observability & Dashboard Health:** Added bounded sanitized IPC diagnostics (`LogIpcDiagnostic`) and surfaced `bridge_secret_loaded`, `bridge_protocol_compatible`, `ipc_handshake_verified` (requiring Python verification of an EA-signed ACK for the current live `ea_boot_id`, never `bridge_secret_loaded` alone), `ipc_last_error_code`, and `ipc_last_successful_handshake_utc` in `status_snapshot.py` and `SystemHealthWorkspace.tsx`.
- **Evidence-Based Durable Quarantine Reconciliation:** Added fail-closed `DemoExecutionGateway.reconcile_uncertain_quarantine_unexecuted()` and CLI `v18-reconcile-quarantine` requiring live 24-hour broker order & deal history confirmation (`0` matching orders/deals, `0` positions, `0` pending orders), revoked original grant verification, SHA-256 archival of stale inbox commands prior to removal, immutable preservation of the original uncertain-outcome record, and append-only reconciliation audit logging (`reconciled_unexecuted_ipc_sandbox_blocked`).
- **Clock Maintenance & Phase H Closure (prior commit `13bf84b`):** Fixed blocking NTP timestamp race with post-refresh UTC + monotonic re-sampling and added bounded periodic read-only W32Time/NTP maintenance (`EngineAClockMaintenanceManager`, `<= 600s` interval, `900s` TTL, clock-jump fail-closed) to Engine A.

---

## [V1.9.2] — Secure Publication, Winter Clock Activation & Production Normalization Validation (2026-12-29)

### Verified (Distinct Remote CI & Pages SHAs, Clock Recovery, Shadow & Production Normalization)
- **Distinct Publication SHAs:** Prior pushed `origin/main` SHA `73d3b56` passed `3/3` remote GitHub Actions CI jobs (Run `#52360688616`); Official GitHub Pages Website deployment (`#8911248612`, `.github/workflows/deploy-website.yml` Run `#52360646964`, SHA `5fe28a2`) verified live at `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/` (`19/19` live assets HTTP `200`, `0` console errors). Sanitized V1.9.2 release published via clean fast-forward commit(s) on top of `73d3b56` with zero force-push and zero private operational identifiers across all outgoing Git objects.
- **Independent Windows Time Recovery & Reconciled Multi-Source NTP (`22:08:20Z–23:47:28Z`):** Confirmed `W32Time` `START_TYPE = 2 AUTO_START`, `STATE = 4 RUNNING`, `Leap Indicator: 0 (no warning)`, `Stratum: 5`, `Source: time.windows.com,0x9`; reconciled cumulative total **`87` attempted requests, `85` valid responses, `2` timeouts, `0` rejected, max `|offset| = 0.2368s`** (all valid responses strictly `<= 1.0s`).
- **Genuine 15-Minute Active-Market `XAUUSD` Shadow Validation (`905.2s`) & 15-Minute Production Normalization Validation (`907.24s`):** Completed the 15-minute shadow run (`449/449` heartbeats, `394` unique quotes, median raw lead `+7,197.768s`, `445/449` shadow accepted, `4/449` thin-open stale polls rejected, `0` orders), then activated `metaquotes_demo_winter_only_bounded_v192_proposal` locally outside Git (`hard_expires_at_utc = 2027-03-28T00:00:00Z`, `summer_utc_plus_3_empirically_verified = False`, `2,721` historical quarantined samples untouched, `0` grants, `0` orders) and verified a genuine 15-minute (`907.24s`) live production normalization run (`299/300` clean `10/10` clock & `9/9` pre-grant passes, `1/300` live fail-closed stale-quote rejection at `12.189s > 10.0s` with immediate recovery, Engine A `MT5_OBSERVATION` `468` normalized ticks permitted / `2` stale rejected / `0` orders, `17/17` HTTP `200` Laravel `/api/v18/status` checks, `17/17` Gate `#9` blocked, `20/20` M1–H4 bars `100%` aligned & monotonic).
- **Hardened Phase B/C/D Production Clock, Risk, Freshness, Margin & Boot-ID Controls:** Added derived `passed_count`/`blocked_count` on `ClockIntegrityGate`, separated contract metadata availability (Gate `#4`) from live spread eligibility (`<= $0.80`, Clock Check `#8`), fixed live future-lead vs. quote-age separation, wired restart-safe local `WinterClockPolicyAuthorizationStore` + fresh `windows_clock_evidence.json` (`<= 900s` expiry) + CLI `v18-refresh-clock-evidence` / `v18-activate-winter-clock-policy` (`--deactivate` supported) + Engine A per-tick normalization checkpoints, fixed spread double-counting & slippage triple-counting in `risk_gate.py`, required scoped `unknown_cost_buffer_authorization_id` (`allow_unknown_broker_costs_with_buffer = False` by default), added strictly read-only `MT5ReadOnlyAdapter.calc_margin_readonly()` (`$35.91–$35.99` for `0.01` lots), and enforced `require_bound_ea_boot_id` on live grants in `grants.py` (`297` Python + `46` Laravel tests passed).

### Hardened (Pre-Execution Safety, 13-Constraint Winter Policy, Risk-Cost Honesty, Cleanup Ordering & Post-Trade Isolation)
- Hardened `engine/execution/status_snapshot.py` (`version: "1.9.2"`) and `engine/execution/dual_engine.py` so stale EA heartbeats force `account.connected = false` / `DISCONNECTED`, **Gates #4 (Contract & Spread) and #6 (Existing Positions Reconciled) strictly require fresh live broker evidence**, and **Gate #5 explicitly distinguishes risk-engine availability from per-order executable approval**.
- Hardened `engine/execution/risk_gate.py` so unknown broker commission, fees, and slippage (`None`) **never silently coerce to `0.0`** — `evaluate_demo_entry_risk()` fails closed (`NO_TRADE_UNKNOWN_EXECUTION_COSTS`, `allow_unknown_broker_costs_with_buffer = False` by default) unless strictly positive (`> 0.0`) conservative risk buffers are explicitly authorized and disclosed on `RiskDecision`.
- Hardened all 13 constraints on non-activated `WinterBoundedMappingPolicy` and added restart-safe `WinterClockPolicyAuthorizationStore` in `engine/execution/clock_normalizer.py` (exact account/terminal binding, winter `UTC+2` only, forward-only after activation, no retroactive quarantine release, fresh Windows/NTP evidence, `<= 10s` age / `<= 2s` future lead, auto-expiry `2027-03-28T00:00:00Z`, no auto UTC+3 transition or renewal, immediate drift/disconnect fail-closed, and zero grant/trading side effects; `activated_in_production = False`).
- Enforced halt-first cleanup ordering in `SMOKE_TEST_CLEANUP_PROTOCOL` (`engine/execution/dual_engine.py`) and `docs/DEMO_EXECUTION_RUNBOOK.md`: halt all new entries FIRST (Emergency Stop + revoke grant + disable Algo Trading + `InpExecutionEnabled = false`) BEFORE reconciling and closing remaining test exposure.
- Hardened `engine/execution/journal.py` and `agents/post_trade_agents.py` with all 5 distinct broker execution IDs, entry timestamp, execution anomalies, nullable unknown commission/fee/swap flags, and `infrastructure_test_trade` isolation (`native_demo_infrastructure_test` bucket, `memory_eligible = false`, `proposal_eligible = false`, `can_auto_promote = false`).
- Added comprehensive regression coverage in `tests/test_v192_pre_execution_closure.py` and `tests/test_v19_clock_and_readiness.py` and updated `docs/V1_9_2_PRE_EXECUTION_CLOSURE_REPORT.md` (verified locally; remote CI pending push).

---

## [V1.9.1] — Operational Validation, Public Identity & GitHub Pages (2026-12-29)

### Verified (Live Non-Executing Market Integration & Clock Forensics)
- Completed a genuine headless **30-minute (`1,801.47s`) live read-only MT5 observation session** (`MT5_OBSERVATION`) on `XAUUSD` (`MetaQuotes-Demo`, `<redacted-demo-account>`, `InpExecutionEnabled = false`) with Engine A (`PID 3188`) and Engine B (`PID 12960`) running as separate OS processes: `897/897` OK EA heartbeats (`seq 1902 → 2800`), `871` unique quotes (`$3,585.05–$3,592.09`, `15`-pt spread), `31` M1 / `7` M5 / `3` M15 completed bar rollovers, `30/30` HTTP `200` dashboard checks (`8/10` gates, `FEED QUARANTINED`), `1` real transient `terminal_disconnected` event handled fail-closed, concurrent isolated synthetic Engine B verification (`exit_code = 0`, `0` production memory contamination), and **`0` broker orders**.
- Independently verified `100.0%` exact M1–H4 completed-bar boundaries and cross-timeframe OHLC & tick-volume aggregation (`M1→M5 299/299`, `M5→M15 198/198`, `M15→H1 98/98`, `H1→H4 35/35`), audited Windows Time (`W32Time` non-elevated read-only; NTP `+0.26s–+0.28s`), and identified the MQL5 `quote_time_utc` server-wall-clock labeling artifact vs. `TimeGMT()`.
- Hardened `engine/execution/clock_normalizer.py` (`v1.9.1-offline`, `activated_in_production = False`) with double-normalization blocking, account/terminal drift rejection, stale/future skew rejection, monotonic receipt tracking, and validity metadata; resolved circular Gate #9 readiness logic in `engine/execution/dual_engine.py` (`pre_grant_gates_passed_count` vs. Gate #9) and `docs/DEMO_EXECUTION_RUNBOOK.md`.
- Fixed GitHub Actions Linux Laravel test failure by preserving `LD_LIBRARY_PATH`, `DYLD_LIBRARY_PATH`, `PYTHONHOME`, and `VIRTUAL_ENV` in `web/app/Services/Research/PythonEngineBridge.php` (added regression test in `UnifiedWorkspaceV19Test.php`).

### Added (Public Brand Identity, Modernized README & Official GitHub Pages Website)
- Replaced outdated V1.6 README banner with editorial `1600×420` `docs/assets/confluence-ai-banner.svg` + `1200×630` `docs/assets/confluence-ai-social-preview.svg` (`website/public/og-preview.png`) harmonized with the V1.9 Dorillo design language.
- Captured 8 sanitized real-application screenshots from an isolated Synthetic Demo Sandbox (`docs/assets/screenshots/` & `website/public/screenshots/`) with zero real identifiers or private filesystem paths.
- Modernized root `README.md`, synchronized all core operational/architecture/security/clock documentation, and added `docs/WEBSITE_GUIDE.md` and `docs/V1_9_1_OPERATIONAL_VALIDATION_AND_PUBLIC_IDENTITY_REPORT.md`.
- Built standalone static GitHub Pages website in `website/` (`base: '/CONFLUENCE-AI/'`, self-hosted OFL fonts, Light Editorial & Deep Pine Dark themes, interactive risk sizing & candlestick demos, lightbox gallery, SEO/OG/sitemap/robots) and added `.github/workflows/deploy-website.yml` with automated static artifact auditing.

---

## [V1.9.0] — Unified Intelligence Workspace & V1.8.2 Functional Recovery (2026-12-29)

### Added (Dorillo Portfolio Design System & 14-Page Unified Workspace)
- Adopted authentic Dorillo Portfolio visual tokens (`#faf9f3` warm editorial paper, `#124c37` deep pine forest, `#eac27c` warm gold, Deep Pine `#141f1a` dark mode), self-hosted OFL `Newsreader` + `DM Sans` fonts (`web/public/fonts/`), and authorized Dorillo spark brand marks (`web/public/brand/`).
- Built reusable frontend design system (`web/resources/js/design-system/{types,icons,primitives,AppShell}.tsx`) featuring a collapsible 3-group / 14-page sidebar with persistent state, single-row `54px` desktop top bar, `Ctrl+K` Global Search across 7 categories (excluding holdouts and secrets), 10-concept Operator Glossary drawer, visibility-aware abortable polling (`useV19LiveStatus`), and confirmation-guarded Emergency Stop.
- Modernized and modularized all 14 operational workspaces in `web/resources/js/workspaces/` with `React.lazy` code-splitting, cutting initial application JS bundle size by **70.4%** (`215.43 kB` -> `63.83 kB`), including an interactive SVG XAUUSD candlestick chart (zoom/pan/crosshair/fullscreen/native overlays), 10-step live Guided Onboarding, interactive read-only Deterministic Position Sizing Preview (strict volume-step flooring & `NO TRADE` guard), human-readable 10-gate Activation & 10-point Clock Integrity checklists, and paginated Research Memory (65 entries) and Audit Logs browsers.
- Added comprehensive V1.9 modernization report (`docs/V1_9_DESIGN_SYSTEM_AND_MODERNIZATION_REPORT.md`).

### Fixed & Verified (V1.8.2 Functional Recovery, Clock Normalizer & Operational Transparency)
- Executed authorized bounded 6-sample read-only broker clock probe (`v18-broker-clock-probe`) on live `MetaQuotes-Demo` (`XAUUSD`): `delta_median = +7,199.807s`, `dispersion = 0.353s`, `residual_vs_nearest_hour = -0.193s` (`+7,200s` EET winter convention), with `0` broker orders, `0` Windows clock edits, and all `2,721` quarantined samples preserved untouched.
- Implemented offline-tested seasonal EET/EEST broker-server-to-UTC timestamp normalizer (`engine/execution/clock_normalizer.py`, `v1.9.0-offline`, `activated_in_production = False` by default) handling winter `UTC+2`, summer `UTC+3`, March spring-forward gap rejection, October fall-back ambiguous hour disambiguation, and unknown-broker fail-closed behavior.
- Fixed `engine/execution/status_snapshot.py` (`version: "1.9.0"`) Phase 18 readiness wiring (`_authoritative_account_from_fresh_heartbeat()` replacing hardcoded `account=None` / `grant_issuable=False`), added rich `gates_detailed` (10 items) and `checks_detailed` (10 items), and separated live EA feed status from legacy observation quarantine (`8 / 10` activation gates now truthfully passing; Gate #3 Clock & Gate #9 Demo Grant accurately blocked).
- Fixed all operational status inconsistencies in `web/app/Http/Controllers/Research/DashboardController.php`: exact `memory_entries_total` (65 instead of truncated 40), exact `correction_overlays_total` (19), separated agent `configured_status` vs. `runtime_activity_state`, and explicit strategy `lifecycle_label` (`Registered Research Template` / `Historically Evaluated` instead of ambiguous `"Active"`).
- Added `tests/test_v19_clock_and_readiness.py` and `web/tests/Feature/UnifiedWorkspaceV19Test.php`; verified `289` Python tests passing (`2` skipped), `45` Laravel tests passing (`645` assertions), `0` TypeScript errors, clean Vite build, zero console errors, and zero horizontal overflow across `1440×900`, `1366×768`, `390×844`, and `360×800` viewports in Chrome CDP.

---

## [V1.8.2] — Final Demo Readiness & Execution-Integrity Closure (2026-12-29)

### Hardened (Execution Integrity — Gateway, MQL5 Bridge & MariaDB)
- Upgraded local IPC protocol to `confluence-mt5-bridge-v1.8.2` (21-field command HMAC including `position_identifier`; `ea_boot_id` authenticated inside `SignedGrantEnvelope`).
- Enforced pre-dispatch grant entry capacity reservation (`reserve_entry_slot` / `confirm_entry_reservation` / `release_entry_reservation` in Python; `state/grant_reservations_<grant_id>.log` in MQL5) so accepted-but-unfilled and uncertain orders hold capacity while explicit clean rejections release slots.
- Retained durable in-flight markers (`checkpoints/gateway_inflight_intent.json`, `state/inflight_intent.txt`) until broker outcome, entry reservation, ownership registration, processed log, and ACK persistence all succeed cleanly.
- Persisted uncertain execution outcomes across restarts (`checkpoints/gateway_uncertain_quarantine.json`, `state/uncertain_quarantine.json`) and enforced fail-closed halting (`storage_fail_closed` / `g_storageFailClosed`) on storage errors or corruption.
- Distinguished all five MT5 broker identifiers (`order_ticket`, `deal_ticket`, `position_ticket`, `position_identifier`, `deal_position_id`) across `bridge_protocol.py`, `intervention.py`, `gateway.py`, `ConfluenceAI_ExecutionBridge.mq5`, and additive MariaDB migration `2026_12_29_003001_add_v182_distinct_mt5_identifiers.php`.
- Completely removed temporary `g_inAiMutation` flag from `ConfluenceAI_ExecutionBridge.mq5`, replacing it with durable broker order/deal correlation (`state/ea_ai_orders.log`), verified `DEAL_REASON` inspection, expected AI SL/TP/vol comparison, and `reconcile_transaction_stream()` for asynchronous & out-of-order MT5 transactions.
- Prevented stale grants from resuming after EA or terminal restarts (`g_eaBootId` minted on every `OnInit()`, pre-restart `active_grant.txt` deleted on startup, `stale_boot_grant_rejected` enforced on mismatch) and enforced a single executing EA instance (`GlobalVariableTemp` mutex + `state/ea_instance.lock`, duplicate attachment returns `INIT_FAILED`).
- Recompiled `mql5/ConfluenceAI_ExecutionBridge.mq5` (`v1.82`) with `MetaEditor64.exe` (`0 errors, 0 warnings`, `161,552` bytes `.ex5`).

### Added & Verified (Actual Demo Connectivity, Clock Investigation & Supervisor Shutdown)
- Discovered live `MetaQuotes-Demo` terminal data directory read-only, pre-deployed compiled V1.8.2 `.ex5` (`InpExecutionEnabled = false`) and local-only `bridge.key`, and wired read-only live demo account/equity/quote visibility into `/api/v18/status` (zero broker orders submitted).
- Documented `MetaQuotes-Demo` EET/EEST (`UTC+2` winter / `UTC+3` summer) convention, confirmed live post-PC-sync tick delta `+7,199.796s`, and added gated bounded read-only CLI diagnostic `v18-broker-clock-probe` (preserving all `2,721` quarantined samples untouched).
- Fixed Windows process-tree shutdown in `scripts/stop-lab.ps1` using `taskkill.exe /PID ... /T /F` after live end-to-end verification caught an orphaned `php -S` child listener from `artisan serve`; re-verified clean start and zero leftover listeners/PIDs for Engine A, Engine B, and Laravel.
- Added `tests/test_v182_demo_readiness.py` and expanded `web/tests/Feature/Mt5LaboratoryV18Test.php`.

---

## [V1.8.1] — Final Integration Hardening & MT5 Activation Readiness (2026-12-29)

### Hardened (Phase A — Native Execution Bridge & Python Gateway)
- Upgraded local IPC protocol to `confluence-mt5-bridge-v1.8.1` authenticating ALL 20 execution-relevant command fields (including `max_deviation_points`, `comment`, `strategy_version`, `signal_id`) with strict duplicate-key/delimiter/protocol rejection in both `engine/execution/bridge_protocol.py` and `mql5/ConfluenceAI_ExecutionBridge.mq5`.
- Replaced RAM-only EA duplicate tracking with durable restart-safe ledgers (`state/processed_intents.log`, `state/inflight_intent.txt`, `state/ea_positions.tsv`, `state/consumed_signals.log`, `state/grant_usage_<grant_id>.txt`).
- Added HMAC-SHA256 signed `state/active_grant.txt` enforcement directly inside `ConfluenceAI_ExecutionBridge.mq5` (validating account fingerprint, session ID, expiration, revocation, symbol, permitted actions, max positions, and durable max entries at the final execution boundary).
- Enforced durable AI position ownership, netting collision blocking (`netting_collision_rejected`), and manual intervention precedence on outstanding commands (`manual_takeover_rejected`) directly inside the EA.
- Distinguished `submitted`, `accepted`, `partial_fill`, `filled`, `rejected`, and `uncertain_outcome` broker outcomes; resolved `order_ticket`, `deal_ticket`, and `position_ticket` (`DEAL_POSITION_ID`) independently; emitted actual pending orders (`OrdersTotal`), recent deals, original raw `quote_time_msc`/`quote_time_utc`, monotonic `heartbeat_seq`, and `null` (never fabricated `0.0`) for unknown commission/swap.
- Enforced restart-safe fail-closed emergency-stop persistence (`checkpoints/gateway_emergency_stop.json` + bridge `state/emergency_stop.json`) and continuous EA `OnTimer()` account-switch monitoring.
- Recompiled `mql5/ConfluenceAI_ExecutionBridge.mq5` via local `MetaEditor64.exe` (`0 errors, 0 warnings`, `130,018` bytes `.ex5`).

### Added (Phases B, C & D — Clock Diagnostics, Non-Executing Setup & Headless Dual-Engine Processes)
- Added Phase C non-executing bridge setup verifier (`engine/execution/bridge_setup.py`, CLI `v18-prepare-bridge`, `scripts/prepare-mt5-bridge.ps1`).
- Added Phase D real headless OS runtime processes for Engine A (`engine-a-run`) and Engine B (`engine-b-run`) in `engine/execution/runtime_workers.py`, zero-contention per-engine heartbeat files in `engine/execution/dual_engine.py`, and supervisor integration (`-WithEngineA`, `-WithEngineB`) in `scripts/start-lab.ps1` / `stop-lab.ps1` / `lab-status.ps1`.
- Added V1.8.1 regression & concurrent dual-OS-process tests (`tests/test_v181_bridge_hardening.py`, `tests/test_v181_runtime_supervision.py`) and updated clock forensic evidence in `docs/CLOCK_RECOVERY_RUNBOOK.md`.

---

## [V1.8] — MT5 Integrated Adaptive Trading Laboratory (2026-12-28)

### Added
- **Operating Modes & Isolated Demo Gateway (`engine/execution/`):** Added 6-mode state machine (`HISTORICAL_RESEARCH`, `PAPER_SIMULATION`, `MT5_OBSERVATION`, `MT5_SHADOW`, `MT5_DEMO`, `REAL_ACCOUNT_READ_ONLY`), continuous account identity & switching monitor using official `ACCOUNT_TRADE_MODE` enums, operator equity allocation capping, account/terminal/strategy/risk/boot-bound `DemoSessionGrant`, versioned local-only HMAC-SHA256 bridge protocol, and isolated `DemoExecutionGateway` with durable idempotency, partial-fill handling, timeout unknown-outcome quarantine (no blind retries), and non-liquidating emergency stop. Preserved `MT5ReadOnlyAdapter` strictly read-only and permanently prohibited real-money execution.
- **Native MQL5 Expert Advisor (`mql5/ConfluenceAI_ExecutionBridge.mq5`):** Zero-DLL native MQL5 EA implementing pure-MQL5 RFC 2104 HMAC-SHA256 verification, EA-side `ACCOUNT_TRADE_MODE_DEMO` & fingerprint checks before every mutation, mandatory protective stop enforcement, duplicate/expiry rejection, periodic heartbeats, and `OnTradeTransaction` streaming for manual intervention detection. Compiled cleanly via local `MetaEditor64.exe` (`0 errors, 0 warnings`, `84,934` bytes `.ex5`).
- **Human Intervention Precedence & Trade Ownership (`engine/execution/intervention.py`):** Durable ownership registry, hedging & netting collision protection, manual close/partial/SL/TP/breakeven/stop-removal/exposure-increase detection, signal-ID lockout preventing immediate reopening, and 9-category exit outcome taxonomy.
- **Production Deterministic Risk Gate & XAUUSD MTF Intelligence (`engine/execution/risk_gate.py`, `engine/execution/market_intelligence.py`):** Broker-spec dynamic sizing with strict volume-step flooring (never rounding up to `volume_min`), margin verification, entry vs. cost-adjusted breakeven, prohibited-behavior guard, M1/M5/M15/H1/H4 deterministic features (tick volume disclosed), and 10-point `ClockIntegrityGate` preserving all 2,721 quarantined samples.
- **Trade Journal, Dual-Engine Coordinator, Strategy Lifecycle, V1.6.2 & V1.7.3 Integration:** Append-only before/during/after `TradeJournalStore`, 13-category failure taxonomy, `AntiOverreactionPolicy`, 5-agent post-trade review & prompt sanitizer (`agents/post_trade_agents.py`), `DualEngineCoordinator` enforcing frozen Engine A strategy immutability, 8-stage `StrategyLifecycleRegistry`, `agents/v162_orchestrator.py`, and `agents/v173_runner.py`.
- **Database, Laravel APIs, Live Control Center UI & Local Supervisor:** 15 additive MariaDB tables (`2026_12_28_235001_create_v18_mt5_trading_laboratory_tables.php`), Eloquent models with `RejectsCredentialsInJson`, loopback-only `GET /api/v18/status` and `POST /research/v18/session/control`, 13-section Live MT5 Control Center UI (`Mt5ControlCenter.tsx`, `Dashboard.tsx`), and 6 PowerShell supervisor scripts in `scripts/`.
- **Comprehensive Offline & Integration Tests + Full V1.8 Documentation:** Added `tests/test_v18_mt5_trading_lab.py`, `tests/test_v18_research_and_integration.py`, `web/tests/Feature/Mt5LaboratoryV18Test.php`, and updated all 15 repository documentation files.

### Verified
- `273` Python tests passing (`2` private-fixture skipped), `42` Laravel tests passing (`477` assertions), `0` TypeScript errors, clean Vite production build, clean `MetaEditor64.exe` compilation (`0 errors, 0 warnings`), localhost HTTP 200 & headless Chrome desktop/mobile layout verification, zero secrets/excluded artifacts tracked, and 100% preservation of all historical datasets, memories, overlays, trials, quarantined samples, and unresolved API accounting (`req-91a85419926a`, `4,162` tokens). Zero live demo orders submitted.

---

## V1.7.3

- Added stop-based sizing with decimal flooring, explicit rejections and shared marked-equity limits.
- Added protected M15 replay with gap handling, fixed targets, causal trailing, timeout, structural exits and journal parity checks.
- Added three frozen training proposals, deterministic trade investigation, prospective availability filtering and scoped mock study review.
- Added a read-only Windows clock diagnostic and synthetic risk previews on the two research dashboards.
- Preserved the legacy simulator and archived regression verification. Production evaluations, inference and forward entries remain disabled.

## V1.7.2

- Added training-only evaluation checkpoints, candidate metrics, provisional evidence and a sortable local study table.
- Added retrospective mock review, bounded sizing and exit proposals, and clock investigation instructions.
- Added archived regression verification for restricted production scopes.

## V1.7.1 experimental preview

- Added explicit terminal selection, source and receipt-clock evidence, bounded tick diagnostics, quarantine reporting and session-level reliability metrics.
- Added a USD 10,000 draft account, training-only preparation, nine candidate variants and a five-agent synthetic event gate.
- Restricted real inference dispatch to the fingerprint-bound worker path. Updated Paper Terminal states and local evidence views.

## V1.7 and V1.6.2 experimental previews, 2026-12-28

- Added offline matched training scores, immutable selection and a paired exploratory endpoint. All three proposed tasks were memory-empty.
- Withdrew the pooled-metric ATR promotion, separated realized annual trades from marked returns and reconciled stress costs against fills.
- Added XAUUSD read-only diagnostics, quarantine, observation-only confirmation, local replay, equity-based sizing, trade journals, recovery and bounded review.
- Added a loopback-only Paper Terminal and optional disabled-by-default Windows logon recovery. No terminal entry path or external learning run.

## [1.6.1-alpha.1] — V1.6.1 Controlled Directional Research & Cross-Platform CI Repair (2026-12-27)

### Fixed (Cross-Platform Linux GitHub Actions CI)
- Guarded Windows-only `ctypes.wintypes` and `_FILETIME` declarations inside `if os.name == "nt":` in `agents/process_lock.py` (restoring Linux POSIX `/proc/{pid}/stat` import safety).
- Updated `web/app/Services/Research/SafePathValidator.php` to normalize and compare paths using `DIRECTORY_SEPARATOR` instead of Windows-only backslashes.
- Fixed empty-string env fallbacks in `web/config/confluence.php`, added PATH binary resolution + `HOME`/`PYTHONPATH` preservation in `web/app/Services/Research/PythonEngineBridge.php`, mocked `os.name == "nt"` in the Windows SystemRoot diagnostic regression test, and ordered Vite asset build ahead of `php artisan test` in `.github/workflows/ci.yml`.

### Added
- Deterministic 4-arm directional & causal ATR ablation orchestrator (`agents/directional_ablation.py`, CLI `run-v161-ablation`) with mandatory baseline regression gate, predeclared training-only ATR selection, full annual/regime/walk-forward/benchmark/cost/financing sensitivity reporting, Strategy Lineage & Trial Registry logging, and training-vs-validation memory separation.
- Interactive V1.6.1 four-arm comparison tables and SVG equity/drawdown curves in `AdaptiveResearchCenter.tsx` (keeping the 3-group learning-effectiveness comparison strictly `"Not evaluated"`).
- Offline V1.6.1 unit & isolation test suite (`tests/test_v161_directional_ablation.py`) and bounded V1.6.2 learning-effectiveness experimental plan (`docs/V1_6_2_LEARNING_EFFECTIVENESS_PLAN.md`).

### Executed (Deterministic Local Research — 0 External AI Calls, Holdout Locked)
- Executed V1.6.1 4-arm exploratory `XAUUSD H1` ablation (`chronological_pre_exposure_60_20_20`, cutoff `2026-09-28T00:00:00Z`): Arm 1 reproduced baseline bit-for-bit (`+$1,541.98`, `406` trades); Arm 2 `long_only` (`+$2,971.84` combined / `+$2,015.62` val vs `+$2,531.42` passive long); Arm 3 `short_only` (`-$1,429.86`); Arm 4 `long_only` + training-selected `3.0x` ATR stop (`+$2,701.19` combined, `6.79%` combined MaxDD vs `7.80%`, but `4.88%` vs `4.30%` validation MaxDD).

---

## [1.6.0-alpha.1] — V1.6 Adaptive Research Intelligence & Open-Source Release Preparation (2026-12-27)

### Classification
Experimental Research Preview / Prerelease — Offline-verified implementation, strictly historical research & simulation only.

### Added
- **V1.5.3 Targeted Integrity Corrections (Phase A):**
  - 12-class `ProviderFailureClass` taxonomy distinguishing provider HTTP 5xx/4xx, rate limits, connection failures, unresolved timeouts, invalid JSON, schema rejections, truncations, evidence contradictions, budget exhaustion, operator cancellation, and internal errors (`agents/failure_taxonomy.py`).
  - Terminal planner accounting in `CycleTokenBudgetPlanner` (`v1.6`) recording request ID, dispatch status, HTTP status, failure category, reserved/confirmed/unresolved/released tokens, and accounting basis on every attempted agent (`agents/budget_planner.py`, `agents/providers/nvidia_nim.py`).
  - Separate memory provenance fields (`source_archive_period`, `actual_evidence_period`, `evidence_availability_utc`, `research_creation_utc`) and individual-record degraded-cycle quarantine hygiene (`agents/memory.py`, `agents/schemas.py`).
  - Mandatory valid machine-readable `evidence_references` on Market Analyst outputs plus 5 strengthened unsupported-claim guards in `DeterministicEvidenceGuard` (`agents/evidence_guard.py`).
- **Adaptive Research Memory Engine (Phase B):** Structured retrieval resolving overlays, actual evidence-period boundaries, cross-dataset overlaps, holdout/quarantine exclusions, deduplication, deterministic ranking, and `cep_v1.5.2` digests (`agents/adaptive_retrieval.py`).
- **Two-Axis Failure Recognition Engine (Phase C):** Strict separation of 8 infrastructure failure codes from 13 quantitative strategy weakness codes (`agents/failure_taxonomy.py`).
- **Append-Only Hypothesis Ledger (Phase D):** Full lifecycle (`proposed -> approved -> queued -> tested -> falsified / inconclusive / candidate_for_extended_validation`) with mandatory operator approval (`agents/hypothesis_ledger.py`).
- **Deterministic Experiment Prioritizer (Phase E):** Auditable 10-factor scoring breakdown (`authorizes_execution=False`, never treating LLM scores as probabilities; `agents/prioritizer.py`).
- **Strategy Lineage DAG & Duplicate Prevention (Phase F):** Acyclic parent/child lineage across 7 mutation types, separate strategy spec vs. experiment fingerprint vs. execution attempt IDs (`agents/strategy_lineage.py`).
- **Immutable Directional Modes (Phase G):** `bidirectional`, `long_only`, and `short_only` across supported strategy templates with legacy `allow_short` compatibility and conflict rejection (`backtesting/strategies/baselines.py`).
- **Causal ATR Stop-Loss Foundation (Phase H):** Optional Wilder ATR stop-loss derived strictly from prior bars with conservative gap-through execution, `conservative_stop_first` same-bar ambiguity handling, and post-stop re-entry suppression (`backtesting/models.py`, `backtesting/simulator.py`).
- **Predeclared Exploratory & Learning-Effectiveness Frameworks (Phases I–K):** Four-arm gold exploratory plan (not executed), three-group learning-effectiveness comparison architecture (Deterministic vs. Memory-Off AI vs. Memory-On AI), and 14 separated evaluation metrics (`agents/learning_framework.py`).
- **Benchmark-Relative Evaluation (Phase L):** Passive long, cash/zero-return, simulated passive short, and exposure-matched benchmark comparisons with explicit zero-denominator/short-span handling (`backtesting/benchmarks.py`).
- **Multiple-Testing & Overfitting Controls (Phase M):** Immutable Trial Registry separating statistical trials from infrastructure failures, Bailey–López de Prado Deflated Sharpe Ratio, Holm-adjusted HAC tests, walk-forward degradation, and parameter-neighborhood stability (`agents/multiple_testing.py`).
- **Versioned Financing Sensitivity Architecture (Phase N):** Long/short overnight swap sensitivity with Wednesday triple-swap rollover counting, blocking retroactive fake historical swap claims (`backtesting/financing.py`, `docs/FINANCING_REALISM_ASSESSMENT.md`).
- **Adaptive Research Dashboard & API (Phase O):** Read-only `GET /api/research/adaptive/overview` endpoint and `AdaptiveResearchCenter.tsx` dashboard tab with 15 panels and honest `"Not evaluated"` states for unexecuted comparisons.
- **Portable Installation & Zero-Credential Demo Mode:** Configurable `CONFLUENCE_DATA_ROOT` defaulting cleanly to `<repo>/data` while retaining `E:\CONFLUENCE-DATA` compatibility, cross-platform Python/MT5 dependency markers, and `python -m engine.cli demo-run` synthetic demonstration mode (`engine/demo.py`).
- **Open-Source Governance, Documentation & CI:** Apache License 2.0 (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`), 30-section `README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `ROADMAP.md`, `SUPPORT.md`, GitHub issue/PR templates, safe offline `.github/workflows/ci.yml`, and `docs/RELEASE_NOTES_V1_6.md`.

### Verified
- `126` Python tests + `38` Laravel tests (`433` assertions) = `164` automated tests passing offline; `0` TypeScript errors; clean Vite build.
- Exact legacy deterministic regressions preserved (`EURUSD H1`: `-$323.60` / `48` trades / PF `0.579303`; multi-year `XAUUSD H1 v2`: `+$1,541.98` / `406` trades / PF `1.185082` / MaxDD `10.8545%` / `holdout_evaluated=false`).

---

## [V1.5.2 – V1.5.3] — Compact Evidence Protocol & Multi-Year Validation (2026-12-26)
- Implemented `cep_v1.5.2` Compact Evidence Protocol, adaptive cycle token budget planner with Coordinator capacity reservation, provisional memory finalization, and dashboard budget telemetry.
- Executed controlled multi-year `XAUUSD H1 v2` validation (`completed_degraded`: 4/5 genuine NVIDIA completions, 5,878/12,000 tokens, Agent 4 HTTP 502 fallback, exact deterministic replay).

## [V1.5 – V1.5.1] — Multi-Year Historical Market Library & Pre-Exposure Protocol (2026-12-26)
- Implemented read-only multi-year historical archival, dataset quality engine, cross-dataset overlap detection, exposure registry, causal regime features, and `chronological_pre_exposure_60_20_20` physical cutoff enforcement with immutable evaluation manifests.

## [V1.4 – V1.4.3C] — Bounded Background Worker, Scoped Grants & Analytical Hygiene (2026-12-26)
- Implemented single-job fingerprint-locked external grants, cross-process queue & worker heartbeat locks, crash-safe shared budget ledger with unresolved-request tracking, immediate post-revocation halt, financial-unit Evidence Guard, scope-aware proposals, and append-only memory correction overlays.

## [V1.3 – V1.3.2] — Multi-Agent Reliability, Token Efficiency & Deterministic Evidence Guard (2026-12-25 – 2026-12-26)
- Configured 120s Qwen request timeouts, `finish_reason="length"` truncation detection, hard pre-call token budget enforcement, strategy parameter pinning, `chat_template_kwargs.enable_thinking=false` verification, and centralized `DeterministicEvidenceGuard`.

## [V1.0 – V1.2] — Core Research Engine, Visual Intelligence & Opt-In NVIDIA NIM (2026-12-25)
- Built Laravel 13 + React 19 + Python 3.12 local research platform, deterministic `next_bar_open` backtesting engine, independent V1.1 math/gap audit, SVG equity/drawdown/trade-marker/cost/OOS charts, opt-in NVIDIA NIM adapter, five-agent Experimentation Lab, and research memory.
