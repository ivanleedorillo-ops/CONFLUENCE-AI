# Implementation Status

Distinction between **Verified Implemented** (tested and executed in this workspace) and **Planned Future Work**.

## Verified Implemented (V1 MVP Complete)

| Area | Verification Evidence |
|---|---|
| **Milestone 4B — Eloquent Models** | 6 models completed (`MarketDataset`, `ResearchAgent`, `Strategy`, `Experiment`, `BacktestRun`, `AuditEvent`), `RejectsCredentialsInJson` trait, 13 model tests passing on SQLite `:memory:` |
| **Milestone 4C — Research Services** | `SafePathValidator`, `AuditEventService`, `MarketDatasetRegistry`, `ResearchAgentRegistry`, `StrategyRegistry`, `ExperimentService`, `BacktestResultService`, 6 service integration test suites passing |
| **Milestone 5A — Python Research Engine & MT5 Read-Only Data** | Project-local `.venv` with pinned `requirements.txt`; read-only `MT5ReadOnlyAdapter`; UTC OHLCV normalizer & validator; causal technical features; atomic `E:\CONFLUENCE-DATA` Parquet storage; 6 real 90-day datasets (`XAUUSD` & `EURUSD` × `M15`, `H1`, `H4`) synced, validated, and registered in MariaDB |
| **Milestone 5B — Deterministic Backtesting & Validation** | `DeterministicBacktester` (`next_bar_open`, MT5 BID-bar spread/slippage/commission, distinct XAUUSD/EURUSD specs, drawdown circuit breaker); 4 baselines (`buy_and_hold`, `ma_crossover`, `rsi_signal`, `breakout`); chronological OOS + passive benchmark + cost sensitivity + walk-forward + anti-leakage verification; real baseline backtests executed & persisted to MariaDB + `E:\CONFLUENCE-DATA\backtest_results` |
| **Phase 5 — Laravel + React Dashboard Integration** | `PythonEngineBridge`, `DashboardController`, `ResearchActionController`, Artisan commands, dynamic Inertia page resolver, Tailwind CSS 4 TSX source scanning, strict `tsconfig.json`, 9-module dark research terminal backed strictly by real DB/storage records; 22 PHPUnit tests + `tsc --noEmit` + Vite production build passing |
| **Phase 6 — Modular AI Research Layer & Memory** | 5 research agents (`MarketAnalyst`, `StrategyResearcher`, `RiskAnalyst`, `BacktestReviewer`, `ResearchCoordinator`), Pydantic `AgentMessage` schemas, optional `NvidiaNimProvider` (disabled by default, explicit external transmission gate), persistent JSONL `ResearchMemoryStore`; 26 pytest tests passing; 2 live research cycles recorded to `E:\CONFLUENCE-DATA\research_memory` |

## Planned / Not Yet Implemented (Post-MVP)

- Interactive equity-curve & drawdown SVG/Canvas charts rendered from `equity_curve.json` inside the Backtest Results detail drawer
- Background Laravel Queue workers for long-running multi-year parameter sweeps / walk-forward batch jobs
- Multi-year historical data archival beyond the initial 90-day window (1–5 years)
- User authentication & role-based access control if deployed beyond single-user localhost
- Automated browser E2E test suite (Playwright) against the live dashboard
- Optional human-approved NVIDIA NIM interactive analysis panel when the user explicitly opts in and supplies `NVIDIA_NIM_API_KEY`
