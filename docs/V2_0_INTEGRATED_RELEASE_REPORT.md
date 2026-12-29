# CONFLUENCE AI — V2.0 Integrated Architecture, Security Boundaries & Release Criteria

**Version:** `2.0.0-rc2` (Integrating V1.9.3, V1.9.4, V1.9.5, V2.0, and V2.0.0-rc2 Windows NTFS Concurrency Hardening)  
**Motto:** Imagine. Plan. Build.  
**Scope:** Local-first adaptive market research and guarded MetaTrader 5 demo trading laboratory (`REAL_ACCOUNT_READ_ONLY` permanently enforced).

> **V2.0.0-rc2 Hardening Note:** `ResearchStorage.atomic_write_bytes()` and `atomic_write_parquet()` now enforce bounded Windows transient sharing/access retry (`<= 8` attempts, `<= 500 ms` total sleep, pure `os.replace()` atomicity, `.tmp` cleanup, previous checkpoint preservation, and permanent error propagation). `status_snapshot.py` performs bounded safe checkpoint reads (`read_json_safe`), exposes `storage_reliability` telemetry without fabricating health on unreadable/corrupted checkpoints, and `runtime_workers.py` halts execution authority (revoking active grants and persisting emergency stop) if critical checkpoint persistence exhausts bounded retries.

---

## 1. Autonomous Engine A Runtime (`engine/execution/engine_a_supervisor.py`)

Engine A operates as a dedicated, high-priority, browser-independent OS process responsible for market connectivity, authoritative demo account verification, EA heartbeat checks, quote normalization, completed-bar ingestion, deterministic signal & risk evaluation, scoped demo execution, broker reconciliation, manual intervention detection, and periodic read-only clock maintenance.

- **11-State Lifecycle Mapping (`EngineALifecycleState`):** `STOPPED`, `STARTING`, `OBSERVING`, `FEED_QUARANTINED`, `AWAITING_AUTHORIZATION`, `DEMO_SESSION_ACTIVE`, `POSITION_SUPERVISION`, `MANUAL_OVERRIDE`, `EXECUTION_HALTED`, `UNCERTAIN_QUARANTINE`, and `RECOVERING` project deterministically onto `OperatingModeMachine` with zero parallel contradictory state machines.
- **Fail-Closed Passive Recovery (`PassiveRecoveryTracker`):** Transient MT5 disconnects drop Engine A safely to `HISTORICAL_RESEARCH` (`RECOVERING`) and append an immutable record to `checkpoints/engine_a_incidents.jsonl`. Recovery restores passive `MT5_OBSERVATION` **only** after `>= 3` consecutive advancing fresh EA heartbeats pass account-fingerprint, terminal-identity, `DEMO` mode, `confluence-mt5-bridge-v1.9.2b` protocol, clock-integrity, quote-freshness, reconciliation, zero-unresolved-intent, zero-quarantine, and zero-emergency-stop checks. Recovery **never** reissues grants, replays stale commands, extends expired sessions, resumes autonomous entries, or clears uncertain quarantine.
- **Continuous Clock Maintenance:** Preserves the post-refresh UTC/monotonic race fix (`<= 600s` read-only W32Time/NTP refresh, `900s` evidence TTL, `<= 1.0s` NTP cap) and the bounded winter-only MetaQuotes-Demo mapping (`+7200s`, `summer_utc_plus_3_empirically_verified = false`, hard auto-expiry `2027-03-28T00:00:00Z`, no auto-renewal or seasonal switch).

---

## 2. Isolated Engine B Research Runtime (`engine/execution/isolation.py`, `engine_b_runtime.py`)

Engine B executes concurrently as a separate bounded OS process for historical research, multi-window curriculum backtesting, deterministic post-trade reviews, failure recognition, and evidence-grounded memory maintenance.

- **13-State Observable Workload Lifecycle (`EngineBWorkloadState`):** `IDLE`, `QUEUED`, `PREPARING_DATA`, `VALIDATING_DATA`, `BACKTESTING`, `ANALYZING`, `REVIEWING`, `RECORDING_EVIDENCE`, `PROPOSING_HYPOTHESIS`, `CHECKPOINTING`, `COMPLETED`, `FAILED`, and `PAUSED`, controlled durably through `EngineBControlStore` (`engine-b-control`).
- **Security Isolation Boundary:**
  - **Enforced Now (`PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY`):** `build_isolated_engine_b_env()` strips bridge paths, bridge secrets, and unauthorized NVIDIA keys and sets `CONFLUENCE_ENGINE_ROLE=engine_b_isolated` / `CONFLUENCE_EXECUTION_AUTHORITY=DENIED`. `EngineBStorageGuard` denies access to `bridge_secret*`, `ConfluenceAI/inbox`, `demo_session_grants*`, `execution_events/`, `gateway_*`, `dual_engine_state.json`, and sealed holdouts (`final_holdout`, `2026-09-28`), verified via live restricted subprocess probing (`8/8` denials, `2/2` approved write paths) and owner-only NTFS ACL checks on `bridge_secret.txt`.
  - **Disclosed OS-User Limitation:** Because administrative Windows account/ACL changes require explicit operator authorization, Engine A and Engine B currently execute under the same local Windows user account. Full OS-account isolation remains an explicit operational blocker until separately authorized.
- **16 GB Local Hardware Resource Guard (`engine/execution/resource_guard.py`):** Monitors live physical RAM (`GlobalMemoryStatusEx`) and disk headroom without Docker or cloud dependencies, pausing Engine B research workloads under elevated pressure (`>= 82%` RAM) and rejecting new execution under critical pressure (`>= 92%` RAM). Local engines do not execute while the Windows PC sleeps or shuts down.

---

## 3. Adaptive Learning Semantics & Research Memory Hygiene

- **Application-Level Adaptation Only:** CONFLUENCE AI improves operationally through structured evidence accumulation, deterministic retrieval, failure attribution, and falsifiable hypothesis testing — **not** by retraining foundation model weights.
- **Strict Post-Trade Memory Eligibility (`engine/execution/research_pipeline.py`):** Every post-trade admission requires `entry.memory_eligible is True`, verified observed closed native demo evidence, `infrastructure_test_trade == False`, and `manual_intervention_status == False`. Rejected candidates (including the verified V1.9.2b `+$12.29` infrastructure trade) are recorded once per revision in `trade_journal/rejected_memory_admissions.jsonl` with zero mutation to `research_memory/memory_log.jsonl`.
- **4-Domain Failure Attribution (`agents/failure_taxonomy.py`):** Separates `strategy_related`, `execution_related`, `infrastructure_related`, and `human_related` outcomes. A single loss never modifies a strategy; a single win never promotes a strategy.
- **Provider Governance:** Defaults strictly to `local_deterministic`. Proposed NVIDIA NIM governance ceilings (`5 req / 12,000 tok` per job, `25 req / 50,000 tok` per UTC day, `0` automatic retries) remain disabled until explicitly authorized per job.

---

## 4. Strategy Promotion Requirements & Controlled Experiments

- **Lifecycle & Eligibility (`agents/strategy_lifecycle.py`, `agents/candidate_evaluator.py`):** Strategies must progress through immutable versioned stages with deterministic net expectancy, drawdown, cost-stress (`1.0x`/`1.5x`), walk-forward stability, trial accounting, Deflated Sharpe Ratio, and Holm diagnostics — keeping undefined metrics `None` and sealed holdouts (`2026-09-28`) untouched. When zero strategies qualify, the system explicitly reports `NO_VALIDATED_STRATEGY_AVAILABLE` and keeps observation and shadow modes operational while blocking autonomous demo entries.
- **V1.9.5 Bounded Demo Policy & Cost Calibration (`autonomous_session.py`, `cost_calibration.py`):** Enforces `$10,000` virtual allocation, `0.25%` / `$25` max planned risk, `0.01`-lot cap, `1` simultaneous position, `3` entries/UTC day, `>= 30m` post-stop-out cooldown, `1.0%`/`2.5%`/`4.0%` loss breakers, `80`-pt spread cap, `0` retries, mandatory protective SL, and `NO_TRADE_INSUFFICIENT_RISK_BUDGET`. Conservative broker cost buffers are never retired on small zero-commission samples (`>= 20` observed fills required before operator calibration review).
- **Controlled Experiment Sequence (Pending Separate Authorizations):**
  - **Experiment 1 (Isolated Offline Simulation):** Verified (`MOCK_INTEGRATION_VERIFIED`).
  - **Experiment 2 (2-Hour Active-Market Observation):** Ready for operator read-only authorization (`0` grants, `0` broker orders).
  - **Experiment 3 (Shadow Strategy Validation):** Comparator implemented (`compare_shadow_vs_deterministic_replay`); awaits eligible candidate & authorization.
  - **Experiment 4 (5-Day Bounded Autonomous Demo Cohort):** Blocked on validated strategy promotion & fresh per-session authorization.
  - **Experiment 5 (V1.6.2 Matched Arms A/B/C):** Original predeclared definitions preserved untouched; awaits separate NVIDIA budget authorization.
