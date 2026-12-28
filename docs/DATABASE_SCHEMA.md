# Database Schema

Database engine: MariaDB (`confluence_ai`), accessed by application account `confluence_app`.  
Automated tests NEVER touch `confluence_ai`; PHPUnit runs exclusively against isolated SQLite `:memory:` configured in `web/phpunit.xml`.

## Research Tables (6 Verified Migrations)

All 6 research tables preserve auto-incrementing unsigned BIGINT `id` primary keys for relational joins while using unique `uuid` (UUIDv7) columns for public-facing route binding (`getRouteKeyName() === 'uuid'`).

### 1. `market_datasets`
- Primary / Public IDs: `id`, `uuid` (unique)
- Columns: `symbol` (32), `timeframe` (16), `source` (64), `source_server` (128, nullable), `status` (32), `period_start` (datetime UTC), `period_end` (datetime UTC), `bar_count` (bigint unsigned), `storage_path` (1024), `sha256` (64, nullable), `metadata` (json, nullable), timestamps
- Indexes: `(symbol, timeframe, period_start)`, `status`

### 2. `research_agents`
- Primary / Public IDs: `id`, `uuid` (unique)
- Columns: `name` (100, unique), `role` (100), `provider` (64, nullable), `model` (128, nullable), `status` (32), `configuration` (json, nullable), `last_active_at` (timestamp, nullable), timestamps
- Indexes: `(role, status)`

### 3. `strategies`
- Primary / Public IDs: `id`, `uuid` (unique)
- Columns: `name` (150), `version` (int unsigned, default 1), `description` (text, nullable), `status` (32), `implementation_ref` (512, nullable), `code_sha256` (64, nullable), `parameters` (json, nullable), timestamps
- Constraints: unique `(name, version)` — enforces sequential immutable versioning; index `status`

### 4. `experiments`
- Primary / Public IDs: `id`, `uuid` (unique)
- Foreign keys:
  - `strategy_id` -> `strategies.id` (`RESTRICT ON DELETE`)
  - `market_dataset_id` -> `market_datasets.id` (`RESTRICT ON DELETE`)
  - `research_agent_id` -> `research_agents.id` (`NULL ON DELETE`, nullable)
- Columns: `name` (150), `status` (32: `pending|running|completed|failed|cancelled`), `random_seed` (bigint unsigned, nullable), `configuration` (json, nullable), `results_path` (1024, nullable), `started_at`, `finished_at`, timestamps
- Index: `(status, created_at)`

### 5. `backtest_runs`
- Primary / Public IDs: `id`, `uuid` (unique)
- Foreign key: `experiment_id` -> `experiments.id` (`RESTRICT ON DELETE`)
- Precision columns:
  - `initial_equity`, `final_equity`, `net_profit`: `DECIMAL(20, 4)` (nullable)
  - `max_drawdown_pct`, `win_rate_pct`: `DECIMAL(10, 4)` (nullable — stays `NULL` when uncomputable)
  - `profit_factor`: `DECIMAL(14, 6)` (nullable — stays `NULL` when 0 losses or 0 trades)
- Columns: `status` (32), `engine_version` (64, nullable), `trade_count` (int unsigned), `cost_assumptions` (json), `metrics` (json), `trades_path` (1024), `report_path` (1024), `error_message` (text), `started_at`, `finished_at`, timestamps
- Index: `(experiment_id, status)`

### 6. `audit_events`
- Primary / Public IDs: `id`, `uuid` (unique)
- Foreign key: `research_agent_id` -> `research_agents.id` (`NULL ON DELETE`, nullable)
- Columns: `event_type` (100), `severity` (20), `actor_type` (50), `actor_identifier` (150), `subject_type` (100), `subject_identifier` (150), `correlation_id` (100), `context` (json), `occurred_at` (timestamp), timestamps
- Indexes: `(event_type, occurred_at)`, `correlation_id`

---

## V1.8 MT5 Trading Laboratory Tables (15 Additive Tables)

Added non-destructively via `web/database/migrations/2026_12_28_235001_create_v18_mt5_trading_laboratory_tables.php`. Every table uses UUID public identifiers, explicit foreign keys, unique constraints for idempotency/ticket identity, and `RejectsCredentialsInJson` protection on JSON columns (no raw MT5 passwords or logins persisted).

1. `mt5_account_snapshots` — Masked login, `account_fingerprint` (SHA-256), server, `terminal_identity`, official `trade_mode` (`DEMO|CONTEST|REAL|UNKNOWN`), `margin_mode`, balance/equity/margin/leverage, connectivity.
2. `trading_sessions` — Operating mode (`HISTORICAL_RESEARCH`..`MT5_DEMO`..`REAL_ACCOUNT_READ_ONLY`), symbol, allocation cap, risk %, pause/emergency flags.
3. `session_authorizations` — Account-bound, terminal-bound, strategy-fingerprint-bound, risk-fingerprint-bound, boot-bound `DemoSessionGrant` records (`grant_id` unique).
4. `frozen_strategy_assignments` — Immutable Engine A strategy binding linked to `trading_sessions` and optional `strategies`.
5. `trade_signals` — Deterministic strategy signals (`signal_id` unique, `record_class`, `consumed` lockout flag).
6. `broker_execution_intents` — Durable execution intents with unique `intent_id`, unique `command_id`, unique `idempotency_key`, plus V1.8.2 distinct indexed broker identifier columns (`order_ticket`, `deal_ticket`, `position_ticket`, `position_identifier`, `deal_position_id`).
7. `broker_orders` — Broker-confirmed orders with unique `(account_fingerprint, broker_order_ticket)`.
8. `broker_deals` — Broker-confirmed fills/deals with unique `(account_fingerprint, broker_deal_ticket)`, plus V1.8.2 `position_identifier` and `deal_position_id`.
9. `position_ownerships` — Durable trade ownership (`AI_OWNED`, `MANUAL_UNMANAGED`, `MANUAL_TAKEOVER`), management status, original AI intent vs. live broker state, unique `(trading_session_id, broker_position_ticket)`, plus V1.8.2 `position_identifier` and `deal_position_id` (via additive migration `2026_12_29_003001_add_v182_distinct_mt5_identifiers.php`).
10. `manual_intervention_events` — Immutable human-override audit log (`event_id` unique, original AI intent, actual human action, resulting broker state, stop-removal/exposure alerts).
11. `risk_decisions` — Deterministic `RiskGate` sizing decisions, cash risk, margin estimates, entry vs. cost-adjusted breakeven levels.
12. `trade_journal_entries` — Append-only revision journal (`journal_id` unique, `before_entry`, `during_position`, `after_exit`, `memory_eligible`).
13. `post_trade_reviews` — 5-agent post-trade review results, 13-category failure taxonomy, anti-overreaction gate decision.
14. `performance_snapshots` — Strictly separated performance buckets (`record_class`, `manually_modified`, undefined metrics preserved as `NULL`).
15. `runtime_health_events` — Engine A/B heartbeats, disk headroom, active grant counts, clock gate status.

High-volume historical Parquet archives, JSONL research memory, execution event streams, and journal revisions remain stored under `E:\CONFLUENCE-DATA\` (`market_data/`, `research_memory/`, `experiments/`, `backtest_results/`, `trading_sessions/`, `trade_journal/`, `execution_events/`, `risk_reports/`, `checkpoints/`, `reports/`, `logs/`).
