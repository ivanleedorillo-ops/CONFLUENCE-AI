# System Architecture

CONFLUENCE AI enforces a clean boundary between web presentation, structured metadata persistence, deterministic numerical simulation, read-only market data acquisition, and optional AI reasoning.

## High-Level Topology

```
+-------------------------------------------------------------------+
|  React 19 + TypeScript + Tailwind CSS 4 + Inertia.js (web/)       |
|  Dark Research Terminal — Read/Trigger Only, Zero Business Logic  |
+-------------------------------+-----------------------------------+
                                | HTTP + CSRF (UUID route keys)
+-------------------------------v-----------------------------------+
|  Laravel 13 Application (web/app/)                                |
|  - Research Controllers (DashboardController, ResearchActions)    |
|  - Research Services (Registries, State Machines, Audit, Path)    |
|  - 6 Eloquent Models (guarded='*', HasUuids, Secret-in-JSON Guard)|
|  - PythonEngineBridge (arg-array Process::run, Base64 JSON params)|
+----------------+--------------------------------+-----------------+
                 |                                |
                 v                                v
+--------------------------------+  +-------------------------------+
| MariaDB (`confluence_ai`)      |  | Python 3.12 (.venv)           |
| 15 tables (6 research tables)  |  | - engine/ (MT5 RO, Validator) |
| Structured metadata & audit    |  | - backtesting/ (Simulator)    |
| NEVER stores raw candle blobs  |  | - agents/ (5 Agents + Memory) |
+--------------------------------+  +---------------+---------------+
                                                    |
                                                    v
                                    +-------------------------------+
                                    | E:\CONFLUENCE-DATA            |
                                    | - market_data/raw (Parquet)   |
                                    | - market_data/processed       |
                                    | - backtest_results (JSON)     |
                                    | - research_memory (JSONL)     |
                                    | - experiments / reports / etc |
                                    +-------------------------------+
```

## Directory Ownership

| Directory | Purpose |
|---|---|
| `web/` | Laravel 13 backend, Eloquent models, research services, Inertia/React UI |
| `config/` | Instrument contract specifications (`instruments.json` — XAUUSD vs EURUSD) |
| `engine/` | Read-only MT5 adapter, UTC OHLCV normalization, validation, causal features, atomic storage, CLI |
| `backtesting/` | Deterministic next-bar-open simulator, 4 baseline strategies, metrics, OOS/walk-forward validation |
| `agents/` | 5 modular research agents, Pydantic schemas, optional NVIDIA NIM adapter, persistent memory store |
| `tests/` | Python `pytest` test suite |
| `docs/` | Maintained architecture, security, methodology, testing, and ADR documentation |
| `E:\CONFLUENCE-DATA` | External research storage root for Parquet candle histories, backtest artifacts, and memory logs |
