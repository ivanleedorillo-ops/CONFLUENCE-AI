# Changelog

All notable milestones and verified engineering changes for **CONFLUENCE AI** are documented in this file.

---

## [1.6.0-alpha.1] — V1.6 Adaptive Research Intelligence & Open-Source Release Preparation (2026-12-27)

### Classification
Experimental Research Preview / Prerelease — Offline-verified implementation, strictly historical research & simulation only.

### Added
- **V1.5.3 Targeted Integrity Corrections (Phase A):**
  - 12-class `ProviderFailureClass` taxonomy distinguishing provider HTTP 5xx/4xx, rate limits, connection failures, unresolved timeouts, invalid JSON, schema rejections, truncations, evidence contradictions, budget exhaustion, operator cancellation, and internal errors (`agents/failure_taxonomy.py`).
  - Terminal planner accounting in `CycleTokenBudgetPlanner` (`v1.6`) recording request ID, dispatch status, HTTP status, failure category, reserved/confirmed/unresolved/released tokens, and accounting basis on every attempted agent (`agents/budget_planner.py`, `agents/providers/nvidia_nim.py`).
  - Separate memory provenance fields (`source_archive_period`, `actual_evidence_period`, `evidence_availability_utc`, `research_creation_utc`) and individual-record degraded-cycle quarantine hygiene (`agents/memory.py`, `agents/schemas.py`).
  - Mandatory valid machine-readable `evidence_references` on Market Analyst outputs plus 5 strengthened unsupported-claim guards in `DeterministicEvidenceGuard` (`agents/evidence_guard.py`).
- **Adaptive Research Memory Engine (Phase B):** Structured retrieval resolving overlays, actual evidence-period boundaries, cross-dataset overlaps, holdout/quarantine exclusions, deduplication, deterministic ranking, and `cep_v1.5.2` digests (`agents/adaptive_retrieval.py`).
- **Two-Axis Failure Recognition Engine (Phase C):** Strict separation of 8 infrastructure failure codes from 13 quantitative strategy weakness codes (`agents/failure_taxonomy.py`).
- **Append-Only Hypothesis Ledger (Phase D):** Full lifecycle (`proposed -> approved -> queued -> tested -> falsified / inconclusive / candidate_for_extended_validation`) with mandatory operator approval (`agents/hypothesis_ledger.py`).
- **Deterministic Experiment Prioritizer (Phase E):** Auditable 10-factor scoring breakdown (`authorizes_execution=False`, never treating LLM scores as probabilities; `agents/prioritizer.py`).
- **Strategy Lineage DAG & Duplicate Prevention (Phase F):** Acyclic parent/child lineage across 7 mutation types, separate strategy spec vs. experiment fingerprint vs. execution attempt IDs (`agents/strategy_lineage.py`).
- **Immutable Directional Modes (Phase G):** `bidirectional`, `long_only`, and `short_only` across supported strategy templates with legacy `allow_short` compatibility and conflict rejection (`backtesting/strategies/baselines.py`).
- **Causal ATR Stop-Loss Foundation (Phase H):** Optional Wilder ATR stop-loss derived strictly from prior bars with conservative gap-through execution, `conservative_stop_first` same-bar ambiguity handling, and post-stop re-entry suppression (`backtesting/models.py`, `backtesting/simulator.py`).
- **Predeclared Exploratory & Learning-Effectiveness Frameworks (Phases I–K):** Four-arm gold exploratory plan (not executed), three-group learning-effectiveness comparison architecture (Deterministic vs. Memory-Off AI vs. Memory-On AI), and 14 separated evaluation metrics (`agents/learning_framework.py`).
- **Benchmark-Relative Evaluation (Phase L):** Passive long, cash/zero-return, simulated passive short, and exposure-matched benchmark comparisons with explicit zero-denominator/short-span handling (`backtesting/benchmarks.py`).
- **Multiple-Testing & Overfitting Controls (Phase M):** Immutable Trial Registry separating statistical trials from infrastructure failures, Bailey–López de Prado Deflated Sharpe Ratio, Holm-adjusted HAC tests, walk-forward degradation, and parameter-neighborhood stability (`agents/multiple_testing.py`).
- **Versioned Financing Sensitivity Architecture (Phase N):** Long/short overnight swap sensitivity with Wednesday triple-swap rollover counting, blocking retroactive fake historical swap claims (`backtesting/financing.py`, `docs/FINANCING_REALISM_ASSESSMENT.md`).
- **Adaptive Research Dashboard & API (Phase O):** Read-only `GET /api/research/adaptive/overview` endpoint and `AdaptiveResearchCenter.tsx` dashboard tab with 15 panels and honest `"Not evaluated"` states for unexecuted comparisons.
- **Portable Installation & Zero-Credential Demo Mode:** Configurable `CONFLUENCE_DATA_ROOT` defaulting cleanly to `<repo>/data` while retaining `E:\CONFLUENCE-DATA` compatibility, cross-platform Python/MT5 dependency markers, and `python -m engine.cli demo-run` synthetic demonstration mode (`engine/demo.py`).
- **Open-Source Governance, Documentation & CI:** Apache License 2.0 (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`), 30-section `README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `ROADMAP.md`, `SUPPORT.md`, GitHub issue/PR templates, safe offline `.github/workflows/ci.yml`, and `docs/RELEASE_NOTES_V1_6.md`.

### Verified
- `126` Python tests + `38` Laravel tests (`433` assertions) = `164` automated tests passing offline; `0` TypeScript errors; clean Vite build.
- Exact legacy deterministic regressions preserved (`EURUSD H1`: `-$323.60` / `48` trades / PF `0.579303`; multi-year `XAUUSD H1 v2`: `+$1,541.98` / `406` trades / PF `1.185082` / MaxDD `10.8545%` / `holdout_evaluated=false`).

---

## [V1.5.2 – V1.5.3] — Compact Evidence Protocol & Multi-Year Validation (2026-12-26)
- Implemented `cep_v1.5.2` Compact Evidence Protocol, adaptive cycle token budget planner with Coordinator capacity reservation, provisional memory finalization, and dashboard budget telemetry.
- Executed controlled multi-year `XAUUSD H1 v2` validation (`completed_degraded`: 4/5 genuine NVIDIA completions, 5,878/12,000 tokens, Agent 4 HTTP 502 fallback, exact deterministic replay).

## [V1.5 – V1.5.1] — Multi-Year Historical Market Library & Pre-Exposure Protocol (2026-12-26)
- Implemented read-only multi-year historical archival, dataset quality engine, cross-dataset overlap detection, exposure registry, causal regime features, and `chronological_pre_exposure_60_20_20` physical cutoff enforcement with immutable evaluation manifests.

## [V1.4 – V1.4.3C] — Bounded Background Worker, Scoped Grants & Analytical Hygiene (2026-12-26)
- Implemented single-job fingerprint-locked external grants, cross-process queue & worker heartbeat locks, crash-safe shared budget ledger with unresolved-request tracking, immediate post-revocation halt, financial-unit Evidence Guard, scope-aware proposals, and append-only memory correction overlays.

## [V1.3 – V1.3.2] — Multi-Agent Reliability, Token Efficiency & Deterministic Evidence Guard (2026-12-25 – 2026-12-26)
- Configured 120s Qwen request timeouts, `finish_reason="length"` truncation detection, hard pre-call token budget enforcement, strategy parameter pinning, `chat_template_kwargs.enable_thinking=false` verification, and centralized `DeterministicEvidenceGuard`.

## [V1.0 – V1.2] — Core Research Engine, Visual Intelligence & Opt-In NVIDIA NIM (2026-12-25)
- Built Laravel 13 + React 19 + Python 3.12 local research platform, deterministic `next_bar_open` backtesting engine, independent V1.1 math/gap audit, SVG equity/drawdown/trade-marker/cost/OOS charts, opt-in NVIDIA NIM adapter, five-agent Experimentation Lab, and research memory.
