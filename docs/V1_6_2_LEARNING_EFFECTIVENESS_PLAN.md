# CONFLUENCE AI — V1.6.2 Bounded Learning-Effectiveness Validation Plan

**Status:** Predeclared experimental blueprint — **NOT EXECUTED** (awaiting explicit operator authorization).  
**Scope:** Strictly historical simulation research only. Protected 20% holdouts remain LOCKED; real/demo broker execution remains permanently prohibited.

---

## 1. Scientific Objective

Empirically test whether **verified application-level adaptive research memory** improves research decisions, analytical hygiene, or bounded strategy discovery compared against (1) an identical five-agent AI workflow with persistent memory disabled and (2) a purely deterministic local baseline—**without** assuming positive uplift in advance.

> **Epistemic Discipline:** Adaptive learning in CONFLUENCE AI refers strictly to structured retrieval over verified research memory, failure taxonomies, lineage deduplication, and deterministic prioritization—never LLM weight retraining. If memory-enabled research fails to outperform deterministic or memory-disabled controls, the negative finding will be reported transparently.

---

## 2. Matched Three-Group Design

| Arm | Group | Provider / Model | Persistent Memory Retrieval | Candidate Generation | External AI Budget Cap |
| --- | --- | --- | --- | --- | --- |
| **Group A** | Deterministic Control | `local_deterministic` (0 external calls) | Disabled | Bounded deterministic grid / rule search over the exact predeclared search space | `0` requests / `0` tokens |
| **Group B** | AI Without Persistent Memory | `nvidia_nim` (`qwen/qwen4-35b-a3b`, thinking off, `cep_v1.5.2`) | **Disabled** (stateless per task) | Five-agent structured workflow bounded to the exact same templates & parameter grids | Identical per-task cap (`5` req / `12,000` tok per cycle, `0` retries) |
| **Group C** | AI With Verified Persistent Memory | `nvidia_nim` (`qwen/qwen4-35b-a3b`, thinking off, `cep_v1.5.2`) | **Enabled** (`AdaptiveResearchMemoryEngine` + `FailureRecognitionEngine` + `StrategyLineageRegistry` + `DeterministicExperimentPrioritizer`) | Identical five-agent structured workflow with verified training-scoped memory digests | Identical per-task cap (`5` req / `12,000` tok per cycle, `0` retries) |

---

## 3. Strict Parity & Anti-Leakage Guarantees

All three groups share identical experimental constraints:

1. **Matched Research Tasks (Multi-Instrument & Multi-Timeframe):**
   - **Task 1:** `EURUSD H1 v2` (`chronological_pre_exposure_60_20_20`, cutoff `2026-09-28T00:00:00Z`, holdout LOCKED).
   - **Task 2:** `EURUSD H4 v2` (`chronological_pre_exposure_60_20_20`, cutoff `2026-09-28T00:00:00Z`, holdout LOCKED).
   - **Task 3:** `XAUUSD H4 v2` (`chronological_pre_exposure_60_20_20`, cutoff `2026-09-28T00:00:00Z`, holdout LOCKED).
   *(Deliberately selects previously less-inspected multi-year archives rather than repeating only `XAUUSD H1`.)*
2. **Identical Approved Search Space:**
   - Templates: `ma_crossover`, `breakout`, `rsi_signal`.
   - Direction modes: `bidirectional`, `long_only`, `short_only`.
   - Optional causal ATR(14) stop multipliers: `{None, 2.0, 2.5, 3.0}`.
3. **Equal Strategy-Evaluation Budgets:**
   - Exactly `K = 3` sequential research rounds (maximum `3` deterministic validation evaluations per task per group), seed `42`, identical transaction costs, sizing, execution semantics (`next_bar_open`), and benchmark definitions.
   - Repeated runs: `R = 2` independent matched trials per task for stochastic external arms (Groups B and C) under single-job fingerprint-locked grants, if authorized by the operator.
4. **Hard Anti-Leakage Boundary for Group C (Verified Memory):**
   - Group C's `AdaptiveResearchMemoryEngine` runs strictly at `stage="hypothesis_development"` with `exclude_after_evidence_utc = training_partition.end_utc`.
   - **Zero Unauthorized Validation Access:** All `validation_only`, `holdout_direct`, `holdout_derived`, quarantined, unverified, and degraded-fallback records are physically excluded before digest assembly. Group C can ONLY read verified `in_sample_safe` training-scope evidence whose `actual_evidence_period.end_utc <= training_partition.end_utc`—matching the exact temporal information boundary available to Groups A and B.

---

## 4. Predeclared Evaluation Metrics (14 Metrics Across 6 Separated Dimensions)

Implemented in `agents/learning_framework.py` (`compute_learning_effectiveness_metrics`):

1. **Application Reliability:** Schema compliance rate, successful experiment completion rate, infrastructure failure rate (tracked separately from strategy quality).
2. **Analytical Communication:** Valid hypothesis generation rate, evidence-reference accuracy, Evidence Guard contradiction rate.
3. **Memory Retrieval Hygiene:** Duplicate experiment avoidance rate, repeated mistake frequency, zero holdout/validation leakage audit count.
4. **Research Decision Efficiency:** Hypothesis falsification rate, valid research outcomes per 10,000 confirmed tokens, elapsed wall-clock time & token usage (reported separately).
5. **Historical Strategy Quality (Validation Partition, Exploratory):** Candidate quality, benchmark-relative excess return (vs. passive long, cash, exposure-matched), risk-adjusted Calmar/Sharpe, `1.5x` cost-stress robustness, walk-forward fold consistency.
6. **Independent Strategy Performance:** Explicitly remains **`Not evaluated`** until a formally governed untouched holdout or prospective forward-only evaluation is separately authorized.

---

## 5. Authorization & Safety Gate

- Execution of V1.6.2 requires explicit separate operator approval and per-job scoped external grants for Groups B and C.
- Background worker remains disabled by default; `0` automatic external retries; shared daily request/token caps remain strictly enforced; all protected holdouts remain locked.
