# CONFLUENCE AI Roadmap

## Completed Foundations & V1 MVP

- **Phase 0**: Full workspace, Git, database, runtime, and security audit
- **Milestone 4B**: Complete 6 Eloquent research models with UUID public keys, decimal precision, mass-assignment lockout, JSON secret guard, and isolated model tests
- **Milestone 4C**: Research service layer (registries, strategy versioning, experiment state machine, backtest accounting validation, audit trail, safe path validator)
- **Milestone 5A**: Project-local Python `.venv`, strictly read-only MT5 adapter, UTC OHLCV normalization/validation, atomic Parquet storage on `E:\CONFLUENCE-DATA`, real 90-day `XAUUSD`/`EURUSD` (`M15`/`H1`/`H4`) ingestion
- **Milestone 5B**: Deterministic `next_bar_open` simulator, instrument-specific contract accounting, 4 baseline strategies, chronological OOS/walk-forward/cost-sensitivity/anti-leakage validation
- **Phase 5**: Laravel-to-Python bridge, Artisan commands, UUID APIs, and 9-module real-data React/Inertia dashboard
- **Phase 6**: 5-agent modular research workflow, optional NVIDIA NIM adapter with local deterministic fallback, persistent JSONL research memory, and complete documentation

## Planned Post-MVP Milestones

- **Milestone 6B — Visual Analytics**: Interactive equity curve, underwater drawdown plot, trade distribution histogram, and side-by-side experiment comparison UI
- **Milestone 7 — Extended Multi-Year Research**: Multi-year historical archiving, session-segmented diagnostics (London/NY/Asian), volatility-regime conditional analysis, and Monte Carlo bootstrap confidence intervals
- **Milestone 8 — Async Research Orchestration**: Laravel queued experiment batches, progress streaming, and reproducible multi-symbol benchmark suites
- **Hard Boundary (Permanent for V1)**: No broker trade execution or live account management
