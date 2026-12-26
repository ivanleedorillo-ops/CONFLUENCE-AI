# CONFLUENCE AI V1.6 — Adaptive Research Intelligence

> **Release Classification:** **Experimental Research Preview / Prerelease (`v1.6.0-alpha.1`)**  
> **License:** Apache License 2.0 (`Copyright 2026 Ivan Lee Dorillo`)  
> **Important Notice:** CONFLUENCE AI is strictly a historical market research and deterministic simulation laboratory. Real-money trading, demo-account trading, automated broker order placement, and autonomous source-code self-modification are permanently prohibited. V1.6 is **not** a production-ready profitable trading system.

---

## 1. Implemented Functionality (V1.6)

- **V1.5.3 Integrity Corrections:**
  - 12-class `ProviderFailureClass` taxonomy separating HTTP 5xx/4xx, rate limits, connection errors, unresolved timeouts, invalid JSON, schema rejections, truncations, evidence contradictions, budget exhaustion, operator cancellation, and internal errors (`agents/failure_taxonomy.py`).
  - Terminal planner accounting in `CycleTokenBudgetPlanner` (`v1.6`) recording request ID, dispatch status, HTTP status, failure category, reserved/confirmed/unresolved/released tokens, and accounting basis (`agents/budget_planner.py`).
  - Explicit evidence-period provenance (`source_archive_period`, `actual_evidence_period`, `evidence_availability_utc`, `research_creation_utc`) and individual-record degraded-cycle quarantine hygiene (`agents/memory.py`).
  - Mandatory machine-readable `evidence_references` on Market Analyst outputs plus 5 strengthened unsupported-claim rules in `DeterministicEvidenceGuard` (`agents/evidence_guard.py`).
- **Adaptive Research Infrastructure:**
  - `AdaptiveResearchMemoryEngine` (`agents/adaptive_retrieval.py`) with overlay resolution, overlap awareness, holdout/quarantine exclusion, deduplication, deterministic ranking, and `cep_v1.5.2` digests.
  - Two-axis `FailureRecognitionEngine` separating 8 infrastructure failure codes from 13 quantitative strategy weakness codes (`agents/failure_taxonomy.py`).
  - Append-only `HypothesisLedgerStore` (`agents/hypothesis_ledger.py`) enforcing explicit operator approval before queuing.
  - Auditable 10-factor `DeterministicExperimentPrioritizer` (`agents/prioritizer.py`, `authorizes_execution=False`).
  - Acyclic `StrategyLineageRegistry` (`agents/strategy_lineage.py`) with canonical experiment fingerprinting and duplicate prevention.
- **Quantitative & Evaluation Upgrades:**
  - Immutable strategy directional modes (`bidirectional`, `long_only`, `short_only`) preserving legacy `allow_short` compatibility while rejecting conflicting configs (`backtesting/strategies/baselines.py`).
  - Optional strictly causal Wilder ATR stop-loss with gap-through fill pricing, `conservative_stop_first` same-bar ambiguity handling, and immediate post-stop re-entry suppression (`backtesting/models.py`, `backtesting/simulator.py`).
  - Predeclared 4-arm gold exploratory plan and 3-group learning-effectiveness comparison architecture + 14 separated evaluation metrics (`agents/learning_framework.py`).
  - Benchmark-relative evaluation (`backtesting/benchmarks.py`: passive long, cash, simulated short, exposure-matched), immutable `TrialRegistryStore` + Bailey–López de Prado Deflated Sharpe Ratio / Holm-adjusted HAC tests (`agents/multiple_testing.py`), and versioned overnight financing sensitivity module (`backtesting/financing.py`).
- **Adaptive Research Dashboard & Portable Open-Source Distribution:**
  - Read-only `GET /api/research/adaptive/overview` API and `AdaptiveResearchCenter.tsx` tab displaying verified memory, quarantined records, failure taxonomy, lineage, priority breakdowns, trial counters, exposure restrictions, and honest `"Not evaluated"` labels for unexecuted comparisons.
  - Portable `CONFLUENCE_DATA_ROOT` default (`<repo>/data` with automatic `E:\CONFLUENCE-DATA` compatibility), cross-platform Python/MT5 markers, zero-credential synthetic demo mode (`python -m engine.cli demo-run`), Apache-2.0 licensing, community templates, and safe offline GitHub Actions CI.

---

## 2. Offline-Tested Functionality

All verification tests ran 100% offline with synthetic fixtures and mocked HTTP transports (zero live NVIDIA requests, zero broker execution):

- **Python Test Suite (`pytest`):** `128` passing tests (`0` failures) covering V1.0 through V1.6.1.
- **Laravel Test Suite (`php artisan test`):** `38` passing tests (`433` assertions, `0` failures).
- **Frontend Validation:** `npx tsc --noEmit` (`0` errors) and `npm run build` (clean production bundle).
- **Exact Deterministic Regressions Verified:**
  - `EURUSD H1` legacy baseline: Net P&L `-$323.60`, `48` trades, PF `0.579303`.
  - Multi-year `XAUUSD H1` (`chronological_pre_exposure_60_20_20`, cutoff `2026-09-28T00:00:00Z`): Combined Net `+$1,541.98`, `406` trades, PF `1.185082`, MaxDD `10.8545%`, Standalone Training `-$79.98`, Standalone Validation `+$1,571.44`, Validation Benchmark `+$2,531.42`, `holdout_evaluated = false`.
- **Clean Local Checkout Verification:** Tested cloning into an isolated directory and executing `demo-run` + offline tests with zero credentials and no external data root.

---

## 3. Production-Validated vs. Degraded / Incomplete Experiments

- **Previously Production-Validated Components (V1.3.2 – V1.5.3):** Single-job scoped external authorization grants, atomic cross-process locking, crash-safe shared budget ledger, Compact Evidence Protocol (`cep_v1.5.2`), adaptive cycle budget planner, and multi-year deterministic backtesting on local historical archives.
- **Deterministic Exploratory Execution (`V1.6.1`):** Four-arm `XAUUSD H1` directional & training-only causal ATR(14) ablation completed deterministically (`0` external AI calls, protected holdout locked). Arm 1 reproduced the exact baseline (`+$1,541.98`, `406` trades); Arm 2 `long_only` improved combined net (`+$2,971.84`) and reduced MaxDD (`7.80%` vs `10.85%`) yet still trailed raw passive long gold on validation (`+$2,015.62` vs `+$2,531.42`); Arm 3 `short_only` was negative across all years (`-$1,429.86`); Arm 4 `long_only` + training-selected `3.0x` ATR stop cut combined MaxDD (`6.79%`) but degraded validation net (`+$1,746.71`) and validation MaxDD (`4.88%` vs `4.30%`).
- **Degraded / Incomplete & Unexecuted Experiments:**
  - `V1.5.3` multi-year external validation (`job-19ad1ece6e`) completed with status `completed_degraded` (`4/5` genuine NVIDIA completions; Agent 4 experienced a transient HTTP `502` gateway error and fell back deterministically; `5,878 / 12,000` cycle tokens consumed).
  - Earlier `V1.4.3B` (`job-326b689f5d`) terminated cleanly on a timeout with 1 preserved historical unresolved request (`req-91a85419926a`, `4,162` tokens).
  - **The three-group learning-effectiveness comparison (Deterministic vs. Memory-Off AI vs. Memory-On AI) has NOT been executed** (`Not evaluated`).

---

## 4. Known Limitations

- Independent strategy profitability is **not** established.
- Multi-year `XAUUSD H1` validation (`+$1,571.44`) underperformed a passive buy-and-hold gold benchmark (`+$2,531.42`) by `-$959.98`, while standalone training was negative (`-$79.98`).
- Historical overnight swap/financing carry across multi-day positions is unmodeled in core baseline P&L (sensitivity scenarios only in `backtesting/financing.py`).
- All protected 20% holdout partitions remain locked and unevaluated.
- Sustained 5/5 external multi-agent completion reliability under upstream gateway jitter remains unestablished.
- Adaptive learning occurs via structured memory and experimentation—never via LLM weight retraining.

---

## 5. Upcoming Research Milestones

- **V1.6.1:** Controlled exploratory 4-arm gold directional & causal ATR stop-loss ablation (deterministic baseline first, holdouts kept locked).
- **V1.6.2:** Matched 3-group learning-effectiveness comparison (Deterministic vs. Memory-Off AI vs. Memory-On AI) with transparent negative-result reporting.
- **V1.7+:** Authoritative historical financing data integration, expanded multi-instrument regime coverage, and governed single-use holdout validation protocols.
