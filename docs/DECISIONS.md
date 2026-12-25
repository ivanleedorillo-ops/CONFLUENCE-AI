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
