# System Architecture (V1.1 + V1.2)

## End-to-End Multi-Agent Research Architecture

```text
          HISTORICAL MARKET DATA (Parquet on E:\CONFLUENCE-DATA)
                             |
                             v
             DATA VALIDATION (UTC, OHLC, Rollover vs Holiday Gaps)
                             |
                             v
           NON-LEAKING MEMORY RETRIEVAL (Excludes Holdout & Future)
                             |
                             v
       AGENT 1: MARKET ANALYST (Local Deterministic or NVIDIA NIM)
                             |
                             v
     AGENT 2: STRATEGY RESEARCHER (Approved Templates Only — Zero Eval)
                             |
                             v
       AGENT 3: RISK ANALYST (Pre-Backtest Leverage & Spread Audit)
                             |
                             v
      DETERMINISTIC BACKTESTING ENGINE (Authoritative — Never LLM)
                             |
                             v
      AGENT 4: BACKTEST REVIEWER (IS vs OOS, Leakage, Overfitting)
                             |
                             v
     AGENT 5: RESEARCH COORDINATOR (Synthesis, Disagreements, Next Step)
                             |
                             v
     PERSISTENT RESEARCH MEMORY (JSONL) + MARIADB + VISUAL DASHBOARD
```

## Provider Abstraction (`agents/providers/nvidia_nim.py`)

- **Mode 1 — `local_deterministic`**: Executes audited mathematical/statistical logic locally with 0 external calls, 0 tokens, and full reproducibility.
- **Mode 2 — `nvidia_nim`**: Invokes NVIDIA OpenAI-compatible `/chat/completions` strictly when `NVIDIA_NIM_ENABLED=true`, `NVIDIA_NIM_API_KEY` is present in server environment, `allow_external_transmission=True` is explicitly granted, and cycle/daily request & token budgets remain available.
- **Schema Guard & Honest Fallback**: Every NVIDIA response is parsed and validated against role-specific Pydantic v2 schemas (`MarketAnalystOutputSchema`, `StrategyResearcherOutputSchema`, `RiskAnalystOutputSchema`, `BacktestReviewerOutputSchema`, `ResearchCoordinatorOutputSchema`). Any HTTP failure, timeout, 429 exhaustion, malformed JSON, or schema rejection triggers a clean local fallback labeled transparently as `used_fallback=true`, `provider_mode="local_deterministic"`.

## Optional Background Research Worker (`agents/worker.py` + `RunLabExperimentJob`)

- Disabled by default (`enabled=false`, `status="stopped"`).
- Persists state and bounded queue (default max depth 20) to `E:\CONFLUENCE-DATA\checkpoints\worker_state.json` and `worker_queue.json`.
- Prevents duplicate jobs via SHA-256 `job_key`, recovers stale `running` locks after crashes, blocks unauthorized external NVIDIA calls (`allow_external_provider=false` by default), and stops cleanly whenever the local PC shuts down.

---

## V1.8 – V1.9.1 Integrated Dual-Engine, Unified Workspace & Static Website Architecture

```text
                 OWNER / OPERATOR (Localhost 127.0.0.1:8000)
                                    |
          CONFLUENCE AI UNIFIED WORKSPACE (3-Group / 14 Modular Pages)
          (Light Editorial + Deep Pine Dark · React.lazy Code Splitting)
                                    |
        +---------------------------+---------------------------+
        |                                                       |
   ENGINE A — Live Market & Execution                    ENGINE B — Historical Research
   (Separate OS Process · Frozen Strategy)               (Separate OS Process)
        |                                                       |
   MT5ReadOnlyAdapter (Read-Only Quotes/Bars)            Historical Parquet Library
        |                                                       |
   Clock Integrity Gate (10-Point Quarantine)            Five AI Research Agents
        |                                                       |
   Deterministic Signal Engine                           Deterministic Backtester
        |                                                       |
   Deterministic Risk Gate (Floor Sizing + SL)           V1.6.2 / V1.7.3 Studies
        |                                                       |
   DemoSessionGrant (Account/Terminal/Boot Bound)        Adaptive Research Memory
        |                                                       |
   Isolated DemoExecutionGateway (HMAC-SHA256 IPC)              |
        |                                                       |
   ConfluenceAI_ExecutionBridge.mq5 (Zero-DLL EA v1.8.2)        |
        |                                                       |
   MT5 Demo Positions & OnTradeTransaction                      |
        |                                                       |
   Human Intervention Precedence & Trade Journal -------> Post-Trade Review & Memory
```

- **Public Website Isolation (`website/`):** The official GitHub Pages site (`https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/`) is built independently from static files with zero Laravel, Python, MariaDB, MT5, or localhost dependencies. See [WEBSITE_GUIDE.md](WEBSITE_GUIDE.md).

- **Strict Isolation:** `MT5ReadOnlyAdapter` remains read-only (`READ_ONLY_ONLY = True`). `DemoExecutionGateway` (`engine/execution/gateway.py`) is the sole demo-order authority, never exposed to LLMs, and permanently rejects real-money accounts (`REAL_ACCOUNT_READ_ONLY`).
- **Frozen Strategy Immutability:** Engine B (`agents/worker.py`) can propose future candidates through `StrategyLifecycleRegistry` (`agents/strategy_lifecycle.py`), but raises `FrozenStrategyAssignmentError` if any research agent attempts to mutate Engine A's active frozen strategy.
- **Complete References:** See [MT5_INTEGRATION.md](MT5_INTEGRATION.md), [RISK_MANAGEMENT.md](RISK_MANAGEMENT.md), [MANUAL_INTERVENTION.md](MANUAL_INTERVENTION.md), [DEMO_EXECUTION_RUNBOOK.md](DEMO_EXECUTION_RUNBOOK.md), and [LOCAL_OPERATION_GUIDE.md](LOCAL_OPERATION_GUIDE.md).

---

## V2.0.0-rc3 Versioned Research Engine & Controlled AI Orchestration

- **Isolated Versioned Research Engine (`engine/research/`):** Introduces `risk_accounting.py` (`research-risk-v3`), `lifecycle.py` (`research-lifecycle-v3`), `market_sessions.py`, `feasibility.py`, `parity.py` (shared deterministic decision core verified against shadow inputs), `replay_v3.py`, and `cost_stress.py`, preserving legacy `engine/paper/protected.py` untouched.
- **Engine B Research Telemetry & Pause Provenance (`engine/execution/engine_b_runtime.py`, `runtime_workers.py`):** Distinguishes `session_cap_pause`, `operator_pause`, `resource_pause`, and `emergency_stop_pause` alongside 12-stage `ResearchOrchestrationPhase` and 10 `ResearchJobCategory` labels, preventing session-capped jobs from reporting `BACKTESTING`.
- **Structured Five-Agent Workflow & Proposal Firewall (`agents/research_workflow.py`):** Enforces 11-field `InterAgentMessage` envelopes and deterministic rejection of executable code, unauthorized holdout requests, broker order commands, and risk overrides before any synthetic or historical simulation runs.
- **Capability Maturity Distinction:**
  - *Live-Demo Verified:* V1.9.2b native MT5 demo fill, manual SL override detection, halt-first cleanup, and V2.0.0-rc2 120-minute non-executing dual-engine soak + V2.0.0-rc3 10-minute non-executing smoke test.
  - *Offline Verified:* `engine/research/*` (`R1–R10`), 6 diversified primitives, 5-agent mock workflow (`0` external calls), `8/8` restricted subprocess isolation probes, and `348` Python + `49` Laravel tests.
  - *Pending Separate Authorization:* Operation 07 deterministic research campaign (`12` primary + `6` stress = `18` trials), optional V2-granted live NVIDIA pilot on reserved slot `OP07-T12` (`1` catalog + `5` inference = `6` HTTP / `12k` tok), final holdout evaluation, Windows admin OS-user ACL setup, and Experiment 3 autonomous demo execution.

### V2.0.0-rc4 Category-Aware External Provider & Evidence Architecture
- **Category Policy (`agents/external_request_policy.py`):** Strictly separates `CATALOG_DISCOVERY` (`GET /v1/models`, `0` inference tokens) from `CHAT_COMPLETION_INFERENCE` (`POST /v1/chat/completions`, `<= 12,000` tokens) with strict origin/scheme/port/method/path normalization and `follow_redirects=False`.
- **Single-Job External Grant V2 (`agents/external_grants.py`) & Shared Budget Ledger V2 (`agents/budget_ledger.py`):** Enforces per-category and aggregate HTTP ceilings (`1 + 5 = 6` per job; `25` HTTP / `50,000` tokens per UTC day), durable 7-state request lifecycle transitions, zero automatic retries, and full V1 backward compatibility (V1 grants never gain catalog authority; historical `req-91a85419926a` preserved untouched).
- **Evidence Intelligence & Versioned Replay Enhancements (`agents/evidence_review_rc4.py`, `engine/research/replay_v3.py`, `engine/research/financing.py`):** Adds append-only Operation 06 reconciliation, isolated review of all 14 Operation 06 memory proposals without mutating production memory (`65` records), causal anti-temporal-leakage / conflict-preserving evidence retrieval, opt-in signal entry semantics (`STATE_REENTRY`, `EDGE_TRIGGERED_ENTRY`, `CONFIRMED_REARM_ENTRY`), and opt-in `financing-policy-v1`. External inference remains disabled by default and native demo execution remains blocked (`NO_VALIDATED_STRATEGY_AVAILABLE`).

### V2.0.0-rc5 inference and research integrity

The scoped provider reserves a request in the shared V2 ledger before dispatch. The bounded HTTP transport applies separate connection, write, pool and idle limits. The earliest request, job, campaign or grant deadline bounds the operation. Only verified completion and structured validation can advance the research workflow. An ambiguous post-dispatch failure retains the reservation and closes the grant. The model profile records unverified live streaming and usage capabilities as unknown.

The dashboard reads local operation records and validates final report digests. A separate worker snapshot describes current activity. The existing API field names preserve compatibility with older clients. The local release label tracks the application version independently of the bridge protocol.

Research replays record both intended and actual intervals. Cost stress derives a complete configuration and checks the changed fields before execution. The lineage registry distinguishes exact matches, controlled changes and descriptive comparisons. Reviewed evidence stays isolated until explicitly admitted.

---

### V2.1.1 — Read-Only Real-Time Operational Chart Pipeline

- **Visualization Isolation:** The operational charting layer (`engine/execution/chart_feed.py` -> `<data_root>/chart_buffer/` -> `ChartDataController` -> `GET /api/v21/chart/{snapshot,updates,history}` -> `useLiveGoldChart.ts` -> locally bundled `lightweight-charts@5.4.0`) is strictly read-only. Forming candles are permitted exclusively for visual display (`chart_forming_candle_display = permitted_when_valid`) while strategies remain restricted to completed bars (`forming_candle_strategy_input = prohibited`), broker orders remain impossible (`chart_to_broker_execution = prohibited`), and sealed holdout archives / research memory remain physically isolated.
- **Persistent Single-Session Read-Only Observer:** `run_chart_feed_daemon()` holds one read-only `MT5ReadOnlyAdapter` session (zero per-poll Python spawns, zero repeated `mt5.initialize()`/`shutdown()` calls, auto-exit on idle), observes `symbol_info_tick` (~250 ms), reconciles forming bars & broker-aligned `M1–D1` rollovers via `copy_rates_from_pos(pos=0, count=3)` (~1.25 s), preserves `SYMBOL_CHART_MODE_BID` vs. `LAST` conventions without fabricating volume, enforces quote-bar session consistency, and invalidates caches automatically on account/server/terminal switches via SHA-256 `context_id`.

---

### V2.1.2 — Dashboard-Driven Functional Research Session Architecture

- **End-to-End Execution Pipeline:** `OverviewPage / AiLaboratoryPage` → `POST /research/v21/control` → `Mt5LaboratoryController::controlV21` (`spawn_workers = ! app()->runningUnitTests()`) → `engine/cli.py v21-control` → `LabControlManager.ai_research_control()` → `ResearchSessionStore` (`experiments/research_sessions/<session_id>/manifest.json`, `session.json`, `candidates/*.json`, `report.json`, `report.md`; summary index at `checkpoints/engine_b_research_sessions.json`) + `BackgroundResearchWorker` (`checkpoints/worker_queue.json`, `worker_state.json`) → single verified isolated `Engine B` OS process (`run_engine_b_process`) → `DeterministicBacktester` (`next_bar_open`, Train `1.0x` + Val `1.0x`/`1.5x`/`2.0x`) + `evaluate_benchmark_relative` + cumulative `TrialRegistryStore` + joint Holm-Bonferroni / moving-block bootstrap / Deflated Sharpe Ratio review + evidence-governed `ResearchMemoryStore` admissions.
- **Anti-Fake-Completion & Fail-Closed Guarantees:** Empty or unverified datasets fail closed (`no_eligible_xauusd_datasets`); failed or unexpectedly exited Engine B workers report explicit `FAILED` states with `worker_error` and roll back queued jobs; sessions with zero completed evaluations are structurally prevented from reporting `COMPLETED` or `PARTIAL`; sealed holdout rows (`>= 2026-09-28T00:00:00Z`) are physically sliced out before any indicator or backtest runs (`holdout_rows_accessed == 0`); and readable reports are served loopback-only via `GET /api/v21/research/sessions` and `GET /api/v21/research/sessions/{sessionId}` guarded by `SafePathValidator`.

---

### V2.1.3 — Adaptive Memory-Driven Planning, Execution Integrity & Reconciled Trial Accounting

- **Windows Launcher PID Resolution & Locked Session Patching:** `_ensure_engine_b_worker()` resolves Windows `.venv` launcher-stub child PIDs via `CreateToolhelp32Snapshot` and `EngineBRuntimeLock.inspect()["details"]["pid"]`, while `ResearchSessionStore.patch_session_worker_metadata()` updates worker metadata under a per-session file lock without ever overwriting live candidate progress. `run_engine_b_process()` reconciles already-persisted `candidates/*.json` files on startup/restart and records trials via `TrialRegistryStore.record_evaluation_idempotent()` so recovery never duplicates evaluations or trial counts.
- **Adaptive Hypothesis Generation & Non-Destructive Reconciliation:** Before each session, `analyze_prior_research_memory()` loads eligible non-holdout memory (with `MemoryCorrectionRecord` overlays applied and sealed holdouts/quarantined entries excluded) to guide bounded parameter refinements, drawdown/cost counterfactuals, negative-pattern avoidance, strict anti-repetition deduplication, parent-memory lineage (`parent_evidence_refs`), and early stop (`no_new_hypotheses_remaining`). `reconcile_historical_campaigns_into_trial_registry()` and union-find deduplicated `TrialRegistryStore.summarize_counts()` compute cumulative `N_trials` dynamically across Operations 05–08 and prior sessions without hardcoding or double-counting. See [NVIDIA Dashboard Activation Procedure](NVIDIA_DASHBOARD_ACTIVATION_PROCEDURE.md) for the gated external-inference activation checklist.

---

### V2.2.0-rc4 — Adaptive Hybrid Research Architecture, Compact Semantic Contracts & Hardened Evidence Guard

- **Local Deterministic Default vs. Opt-In NVIDIA Hybrid Research:** Local Deterministic research remains the default (`0` external calls, `0` tokens). Opt-in NVIDIA Hybrid Research uses **one verified NVIDIA NIM model executing five specialized sequential roles** (`market_analyst` -> `strategy_researcher` -> `risk_analyst` -> deterministic proposal firewall & 4-replay XAUUSD backtesting -> `backtest_reviewer` -> `research_coordinator`), never five separate models, behind server-enforced two-step operator authorization (`HybridAuthorizationStore`, single-use config-bound `confirm_token`, credential-isolated short-lived `engine-b-hybrid-run` worker).
- **JSON Object Mode + Compact Semantic Contracts + Deterministic Provenance Assembly:** `agents/compact_semantic_contracts.py` pairs OpenAI-compatible `response_format={"type":"json_object"}` with flat `confluence-compact-semantic-v1` Pydantic contracts (`phase-c-compact-prompts-v1.1` with explicit required top-level key counts and anti-merging directives), deterministically reconstructing full `confluence-agent-contract-v5.3` payloads with explicit 4-class field provenance (`AI_GENERATED`, `DETERMINISTIC_COMPUTED`, `TRUSTED_RUNTIME_METADATA`, `VERIFIED_HISTORICAL_EVIDENCE`). Strict `json_schema` support (`agents/providers/structured_schema.py`) is preserved cleanly without silent downgrade, and verification markers are strictly isolated by model and response mode (`checkpoints/streaming_verified/`, `checkpoints/structured_output_verified/`, `checkpoints/workflow_verified/`).
- **Hardened Deterministic Evidence Guard & Proposal Firewall:** `agents/evidence_guard.py` and `agents/structured_contracts.py` normalize Unicode punctuation/dashes/zero-width obfuscation, isolate clause boundaries across contrastive conjunctions and `unless` conditional overrides, block cross-clause holdout anaphora and underscored/hyphenated unauthorized actions, and recursively inspect all nested JSON fields (`proposal.*`, `handoff.*`, `consensus`, `disagreements`, `contradictions`) separated by hard newline boundaries so negation in one field can never neutralize a prohibited instruction in another. Live verification status: Phase B streaming (`6/6`) and Phase B.2c (`15/15` on Nemotron via JSON Object Mode) are live-verified; live Phase C five-agent collaboration and live Phase D dashboard acceptance remain pending separate bounded authorization.
