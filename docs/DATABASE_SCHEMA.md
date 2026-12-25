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
