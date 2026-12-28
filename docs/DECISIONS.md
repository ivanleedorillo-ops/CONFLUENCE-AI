# Architectural Decision Records (ADRs)

## ADR-001: Preserve `protected $guarded = ['*']` on Research Models
- **Decision**: Retain `protected $guarded = ['*']` across all 6 research Eloquent models and assign validated attributes explicitly inside Milestone 4C research services.
- **Rationale**: Prevents accidental mass-assignment vulnerabilities (including `id`/`uuid` spoofing) by failing closed on `fill()` / `create()`, while keeping service writes explicit and auditable.

## ADR-002: Reject Credentials in JSON Columns at the Persistence Layer
- **Decision**: Enforce `RejectsCredentialsInJson` on Eloquent `saving` events and `_assert_no_secrets` in `ResearchMemoryStore`, while explicitly allowing non-sensitive LLM telemetry keys (`max_tokens`, `prompt_tokens`, `completion_tokens`, `total_tokens`).
- **Rationale**: Prevents accidental credential leakage into `research_agents.configuration`, `audit_events.context`, or `memory_log.jsonl`.

## ADR-003: Isolated SQLite `:memory:` for Automated Laravel Tests
- **Decision**: Keep PHPUnit configured against SQLite `:memory:` with `foreign_key_constraints => true` and assert database driver/memory path in test `setUp()`.
- **Rationale**: Guarantees `RefreshDatabase` can never execute destructive migrations against the live MariaDB `confluence_ai` database while still enforcing real foreign-key and unique constraints.

## ADR-004: Separate MariaDB Metadata from E: Drive Parquet/JSON Artifacts
- **Decision**: Store candle histories as Parquet and trade/equity curves as JSON under `E:\CONFLUENCE-DATA`, storing only validated paths and SHA-256 checksums in MariaDB.
- **Rationale**: Keeps MariaDB compact and fast, prevents accidental overwriting of raw historical data, and ensures full cryptographic provenance.

## ADR-005: MT5 BID-Price `next_bar_open` Execution Model
- **Decision**: Model MT5 historical candles faithfully as BID prices (`ASK = BID + spread`), execute bar `t` signals strictly at bar `t+1` open, and evaluate intrabar stop-loss conservatively before take-profit.
- **Rationale**: Eliminates look-ahead bias and optimistic intrabar fill bias that invalidate naive vectorized backtests.

## ADR-006: Base64-Encoded JSON Parameters Across Windows PHP-to-Python Bridge
- **Decision**: Pass strategy parameters from `PythonEngineBridge` via `--params-b64` with explicit argument arrays (`Process::run([...])`), encoding empty PHP arrays as `{}`.
- **Rationale**: Avoids Windows command-line / PowerShell quote stripping issues and eliminates shell command-injection vectors.

## ADR-007: Local Deterministic Agent Fallback & Explicit External Transmission Gate
- **Decision**: Run all 5 research agents deterministically offline by default; keep NVIDIA NIM disabled unless both `NVIDIA_NIM_ENABLED=true` with env API key AND explicit `allow_external_transmission=True` are provided.
- **Rationale**: Guarantees the entire research and backtesting platform works cleanly with zero API keys and never sends local research data to external providers without explicit approval.

## ADR-008: Deliberate Narrowly Scoped Demo-Only Execution Gateway in V1.8
- **Decision**: Preserve `MT5ReadOnlyAdapter` strictly read-only (`READ_ONLY_ONLY = True`) and keep real-money broker execution permanently prohibited (`REAL_ACCOUNT_READ_ONLY`), while introducing a separately isolated `DemoExecutionGateway` (`engine/execution/gateway.py`) paired with a native MQL5 Expert Advisor (`mql5/ConfluenceAI_ExecutionBridge.mq5`) for explicitly authorized MT5 **demo** accounts only.
- **Rationale**: CONFLUENCE AI historically prohibited both real and demo broker orders. V1.8 evolves the platform into an integrated adaptive trading research laboratory where authorized demo positions can be observed natively inside MT5 and manually overridden by the operator, without weakening existing research-adapter isolation, without enabling real-money execution, and without granting LLM agents any direct broker access. Every demo mutation requires: (1) authoritative `ACCOUNT_TRADE_MODE == ACCOUNT_TRADE_MODE_DEMO (0)`, (2) matching `account_fingerprint` and `terminal_identity`, (3) an active time-limited `DemoSessionGrant` bound to strategy/risk fingerprints and process boot ID, (4) verified 10-point clock/feed integrity, (5) deterministic `RiskGate` sizing and mandatory protective stop-loss, and (6) local-only HMAC-SHA256 authentication with zero MT5 DLL imports.

## ADR-009: Human Intervention Precedence & Separated Outcome Attribution
- **Decision**: Any manual human action performed directly inside MT5 (close, partial close, SL/TP edit, breakeven move, stop removal, exposure increase) immediately overrides AI management, locks the originating `signal_id` against immediate reopening, alerts/suspends new entries on unsafe stop removal or exposure expansion, and classifies the trade separately (`native_demo_manually_modified`, `memory_eligible = false`).
- **Rationale**: Ensures the operator retains unconditional real-time authority in MT5 and prevents human interventions from distorting statistical evaluations of pure automated strategies.
