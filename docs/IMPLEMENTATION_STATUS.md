# Implementation Status (V1 + V1.1 + V1.2)

## Verified Implemented

| Release | Module | Verified Status |
|---|---|---|
| **V1** | 6 Eloquent models, 6 Research Services, Read-Only MT5 Adapter, 6 validated 90-day Parquet datasets (`XAUUSD`/`EURUSD` × `M15`/`H1`/`H4`), Deterministic Simulator, 4 Baseline Strategies | Complete & verified |
| **V1.1** | Independent mathematical audit, 6 MariaDB SHA-256 checksum checks, XAUUSD drawdown & 52-gap root-cause investigation, 5 confirmed defect fixes (Sortino, rollover classification, SL cooldown, WF Fold 1, CostModel slippage multiplier) | Complete & verified |
| **V1.1** | Visual Intelligence Dashboard (`BacktestCharts.tsx`): Interactive SVG Equity Curve with Trade Markers & Risk-Halt Annotations, Underwater Drawdown Chart with duration & threshold line, IS vs OOS vs Buy-and-Hold Chart, Cost Sensitivity Bar Chart + Table, Walk-Forward Folds, Failed-Run Diagnostics Inspector | Complete & verified |
| **V1.1** | Agent falsifiability audit & explicit `heuristic_uncalibrated` score labeling | Complete & verified |
| **V1.2** | Secure NVIDIA NIM provider (`NvidiaNimProvider`), `Test NVIDIA Connection` endpoint & UI, outbound context redaction/minimization, per-cycle & daily request/token budgets, backoff + jitter | Complete & verified (mocked; live external calls remain **disabled pending user API key & approval**) |
| **V1.2** | All 5 agents upgraded (`MarketAnalyst`, `StrategyResearcher`, `RiskAnalyst` pre-backtest critique, `BacktestReviewer`, `ResearchCoordinator`) supporting both Local Deterministic and NVIDIA NIM with strict Pydantic schemas and honest fallback | Complete & verified |
| **V1.2** | **AI Experimentation Lab** dashboard tab, 5-agent execution timeline, provider/model/fallback badges, JSON report export, Controlled Provider Comparison table, async `RunLabExperimentJob` | Complete & verified |
| **V1.2** | Enhanced persistent `ResearchMemoryStore` with temporal/holdout anti-leakage retrieval & provider comparison index | Complete & verified |
| **V1.2** | Optional disabled-by-default `BackgroundResearchWorker` with bounded queue, duplicate guard, crash recovery, pause/stop/enable/tick controls | Complete & verified |
| **V1.3–V1.3.2** | 120s Qwen timeout, hard pre-call token-budget reservation, `enable_thinking=false` auto mode, exact `--pin-params-b64` locking, Deterministic Evidence Guard, holdout provenance & legacy memory quarantine (`5/5` genuine NVIDIA validation on `qwen/qwen4-35b-a3b`) | Complete & verified |
| **V1.4** | Actual `60/20/20` chronological isolation, zero-spread 12pt fallback disclosure & guard, hypothesis discipline, structured `ResearchRegistryStore`, 10-category failure taxonomy, `HistoricalMarketLibrary` overlap registry, Background Research Control Center | Complete & verified |
| **V1.4.1** | Offline safety hardening resolving all 6 preflight audit blockers: `SingleJobExternalGrant` (6-checkpoint validation & auto-revocation), Win32 `GetProcessTimes` PID-reuse-safe `WorkerLockManager` + `LockHeartbeatThread`, global `max_concurrent_experiments=1` gate, crash-safe `SharedBudgetLedger` with `unresolved_requests` & idempotent `2026-12-26` (`10 req / 12,135 tok`) reconciliation & fail-closed corruption handling, full job config parity, Laravel `retry_after=900` + `RunBackgroundWorkerTickJob` + scoped credential forwarding, and Control Center transparency (`83` Python + `32` Laravel = `115` tests passing) | Complete & verified (offline; zero live external calls) |

## Pending User Action / Not Yet Activated

- **Live NVIDIA NIM Smoke Test**: Pending user configuring `NVIDIA_NIM_API_KEY` locally in `web/.env`, setting `NVIDIA_NIM_ENABLED=true`, and explicitly approving an outbound test request.
- **Host Apache VirtualHost Hardening**: Pending admin approval (documented in [SECURITY.md](./SECURITY.md)).
- **Multi-Year Historical Datasets**: Current MT5 archive covers ~90 days; multi-year retrieval (1–5 years) is recommended before drawing strong statistical conclusions.
