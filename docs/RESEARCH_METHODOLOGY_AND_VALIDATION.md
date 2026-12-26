# CONFLUENCE AI — Research Methodology & Historical Validation Summary

**Project:** CONFLUENCE AI (*Imagine. Plan. Build.*)  
**Version:** V1.6 (Experimental Research Preview)  
**Scope:** Historical market research and deterministic simulation only. Real-money trading, demo-account trading, and automated broker execution are permanently prohibited.

---

## 1. Scientific Research Philosophy

CONFLUENCE AI treats algorithmic strategy discovery as **empirical hypothesis testing**, not curve-fitting or profit marketing. Every artifact produced by the platform explicitly separates:

- **Historical facts** — deterministically computed OHLCV statistics, checksums, trade ledgers, and performance metrics.
- **AI-generated hypotheses** — falsifiable regime hypotheses, parameter proposals, and critiques subject to strict JSON schemas and deterministic contradiction guards.
- **Backtested simulation results** — reproducible, next-bar-open simulations under explicit transaction-cost assumptions.
- **Unverified assumptions & methodological limitations** — unmodeled financing carry, broker spread artifacts, sample size limits, and multiple-testing inflation.
- **Future market uncertainty** — historical profitability never guarantees future returns.

> **Important architectural clarification:** Adaptive learning in CONFLUENCE AI occurs strictly through **application-level verified research memory, structured failure taxonomies, append-only hypothesis ledgers, and controlled experimental comparison** — **NOT** through neural-network weight retraining or autonomous source-code modification.

---

## 2. End-to-End Research Workflow

```text
Historical Market Library (Immutable Parquet + SHA-256 + Exposure Registry)
  -> Verified Research Memory (Correction Overlays + Temporal/Holdout Isolation)
  -> Agent 1: Market Analyst (Training-only feature digest -> Falsifiable hypothesis)
  -> Agent 2: Strategy Researcher (Approved templates only -> Bounded parameters)
  -> Agent 3: Risk Analyst (Authoritative financial units & execution-cost audit)
  -> Deterministic Backtesting Engine (Python, next-bar-open, zero LLM math)
  -> Agent 4: Backtest Reviewer (Benchmark-relative & overfitting critique)
  -> Agent 5: Research Coordinator (Evidence synthesis & bounded next step)
  -> Scientific Evaluation (Benchmarks, Walk-Forward, Cost Stress, Multiple-Testing)
  -> Research Memory Finalization (Per-record eligibility & quarantine hygiene)
  -> Adaptive Hypothesis Generation (Append-only ledger; operator approval required)
```

### Separation of Deterministic Math vs. AI Reasoning

- **Deterministic Python Engine (`backtesting/`, `engine/`):** Owns all numerical calculations — OHLCV quality audits, bid/ask fills, spread substitution, slippage, commission, equity curves, drawdowns, profit factor, walk-forward splits, benchmark returns, financial unit exposure ratios, and multiple-testing diagnostics.
- **Five-Agent Reasoning Layer (`agents/`):** Operates on versioned Compact Evidence Digests (`cep_v1.5.2`), never receives raw Parquet files or protected holdouts, and is audited by the **Deterministic Evidence Guard** (`agents/evidence_guard.py`), which rejects numerical sign reversals, unit/scaling errors, invented evidence references, spread misinterpretations, and unsupported causal claims without silently rewriting model prose.

---

## 3. Historical Exposure & Protected Holdout Isolation

CONFLUENCE AI enforces physical chronological partitioning rather than metadata-only labels:

- **Protocol `chronological_pre_exposure_60_20_20`:** Physically truncates multi-year datasets strictly prior to the pre-exposure boundary (`timestamp_utc < 2026-09-28T00:00:00Z`) so previously inspected shorter archives cannot leak backward into an "unseen" partition.
- **60% Training / 20% Validation / 20% Protected Final Holdout:**
  - Agents 1–3 receive **training-only** digests (`actual_evidence_period` strictly bounded to training timestamps).
  - Agents 4–5 evaluate training + validation only.
  - The final 20% holdout partition is **physically excluded** from feature extraction, backtesting, charts, quality summaries, and research memory (`holdout_evaluated = false`).
- **Append-Only Research Memory & Quarantine:** Original records are never silently edited. Corrections are stored as append-only overlays (`memory_corrections.jsonl`). Degraded cycles, fallback outputs, unverified records, and holdout-derived records are evaluated individually and quarantined from adaptive hypothesis retrieval.

---

## 4. Documented Historical Simulation Reference (Multi-Year XAUUSD H1)

To provide transparent, reproducible scientific evidence, below are the verified deterministic simulation results from the multi-year `XAUUSD H1` technical validation run (`chronological_pre_exposure_60_20_20`, cutoff `2026-09-28T00:00:00Z`, `ma_crossover` fast=20 / slow=60, `allow_short=true`, fixed `0.02` lots, initial simulated equity `$10,000`, seed `42`, fallback spread `25` points, slippage `5` points/side, commission `$7.00`/lot round-turn):

| Metric | Verified Historical Simulation Value |
| --- | --- |
| Instrument / Timeframe | `XAUUSD` / `H1` |
| Eligible Pre-Exposure Bars | `27,986` (`16,791` train / `5,597` validation / `5,598` locked holdout) |
| Evaluated Bars (Train + Validation) | `22,388` (`2021-12-27` to `2026-09-25`) |
| Initial Simulated Equity | `$10,000.00` |
| Combined Train + Validation Net Profit | `+$1,541.98` (`+15.42%` cumulative simulated return) |
| Completed Trades | `406` |
| Profit Factor | `1.1851` (`1.185082`) |
| Maximum Drawdown | `10.85%` (`10.8545%`) |
| Standalone Training Partition Net P&L | `-$79.98` |
| Standalone Validation Partition Net P&L | `+$1,571.44` |
| Validation Passive Buy-and-Hold Benchmark | `+$2,531.42` |
| Protected Holdout Evaluated | `false` (LOCKED) |

*(Note: The separate short-window `EURUSD H1` technical regression baseline — `breakout 20/10`, `0.10` lots, `1,537` bars — produces `-$323.60` net P&L, `48` trades, and profit factor `0.579303`, and is retained strictly as an immutable numerical regression fixture.)*

### 4B. V1.6.1 Controlled Exploratory Four-Arm Gold Ablation (`local_deterministic`, Holdout Locked)

Under the identical `XAUUSD H1` pre-exposure protocol (`22,388` train+validation bars, cutoff `2026-09-28T00:00:00Z`, `$10,000` equity, `0.02` lots, seed `42`, `0` external AI calls), four predeclared arms were evaluated sequentially after verifying Arm 1 reproduced the exact baseline regression:

| Arm | Strategy / Mode | Combined Net | Train Net | Val Net | Val vs Passive Long (`+$2,531.42`) | Comb. MaxDD | Trades | PF | Calmar | Exposure |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Arm 1** | MA 20/60 `bidirectional` (Baseline) | `+$1,541.98` | `-$79.98` | `+$1,571.44` | `-$959.98` (`-9.60%`) | `10.85%` | `406` | `1.185` | `0.36` | `99.7%` |
| **Arm 2** | MA 20/60 `long_only` | `+$2,971.84` | `+$896.80` | `+$2,015.62` | `-$515.80` (`-5.16%`) | `7.80%` | `203` | `1.788` | `0.91` | `54.7%` |
| **Arm 3** | MA 20/60 `short_only` | `-$1,429.86` | `-$976.78` | `-$444.18` | `-$2,975.60` | `14.44%` | `203` | `0.686` | `-0.28` | `45.0%` |
| **Arm 4** | MA 20/60 `long_only` + Causal ATR(14) `3.0x` SL* | `+$2,701.19` | `+$902.42` | `+$1,746.71` | `-$784.71` (`-7.85%`) | `6.79%` | `203` (`91` SL) | `1.767` | `0.96` | `49.0%` |

*\*Arm 4's `3.0x` ATR multiplier was selected strictly on the 60% training partition (`2021-12-27` to `2024-10-25`) from predeclared candidates `[2.0, 2.5, 3.0]` with zero validation access.*

**Key Balanced Findings (Exploratory Only):**
- Removing the short leg (`Arm 2`) improved combined net profit (`+$2,971.84` vs `+$1,541.98`), flipped training positive (`+$896.80`), cut combined MaxDD (`7.80%` vs `10.85%`), halved transaction costs (`$107.70` vs `$215.40`), and beat an exposure-matched passive benchmark (`+$578.17` combined / `+$535.68` validation), **yet still underperformed raw passive long gold on both combined (`-$1,401.72`) and validation (`-$515.80`)**.
- Adding the training-selected `3.0x` causal ATR stop (`Arm 4`) reduced combined MaxDD (`6.79%` vs `7.80%`) and raised combined Calmar (`0.96` vs `0.91`), **but degraded standalone validation performance relative to Arm 2 (`+$1,746.71` vs `+$2,015.62` net; `4.88%` vs `4.30%` validation MaxDD)**—demonstrating why stop-loss benefits cannot be generalized from training data alone.
- All four arms remain strictly **exploratory** (motivated by previously inspected gold data), subject to unmodeled historical overnight carry, and have **not** been tested on the locked 20% final holdout (`5,598` bars).

---

## 5. Equally Prominent Limitations & Scientific Disclaimers

The historical simulation figures above are **NOT** actual trading earnings, **NOT** guaranteed future returns, and **NOT** proof of a profitable autonomous AI system. Every reader and contributor must weigh the following verified limitations equally:

1. **Previously Evaluated Historical Evidence:** This dataset window has already been inspected during technical validation; any follow-up hypothesis derived from it (such as directional ablation) is strictly **exploratory**, not independent out-of-sample confirmation.
2. **Validation Benchmark Underperformance:** During the validation window, the strategy earned `+$1,571.44` while a simple passive long gold benchmark returned `+$2,531.42` — meaning the strategy **underperformed buy-and-hold by `-$959.98`**.
3. **Negative Standalone Training Result:** Over the 60% training partition (`2021-12-27` to `2024-10-25`), standalone simulated P&L was negative (`-$79.98`), indicating regime dependence rather than uniform historical edge.
4. **Unmodeled Historical Financing Costs:** Overnight swap/rollover fees across 2021–2026 are absent from MT5 OHLCV bars and are not deducted from the baseline net P&L (see [FINANCING_REALISM_ASSESSMENT.md](FINANCING_REALISM_ASSESSMENT.md)).
5. **Protected Holdout Not Evaluated:** The final 20% holdout partition (`5,598` bars) remains locked and untouched.
6. **Independent Profitability Not Established:** No strategy in CONFLUENCE AI has passed independent out-of-sample or prospective forward validation.
7. **External Provider Reliability Limitations:** In controlled multi-year external validation (`V1.5.3` using NVIDIA NIM `qwen/qwen4-35b-a3b`), 4/5 agents completed via genuine external inference while Agent 4 encountered a transient HTTP `502` gateway error and fell back deterministically (`completed_degraded`). Full sustained 5/5 external reliability and adaptive learning uplift (Groups A vs. B vs. C) remain **Not evaluated** in production.

---

## 6. Multiple-Testing & Overfitting Controls (V1.6)

To prevent selection bias and p-hacking as the research library grows, V1.6 introduces:

- **Immutable Trial Registry (`agents/multiple_testing.py`):** Tracks proposed candidates, attempted experiments, actual strategy evaluations, unique parameter configurations, regression checks, validation queries, and infrastructure failures separately so transient API errors never corrupt statistical trial counts.
- **Deflated Sharpe Ratio (DSR) & Holm-Adjusted Testing:** Returns explicit `unavailable` or `insufficient_evidence` status whenever sample length, moment inputs, or independent-trial assumptions are unmet — never fabricating effective independent trial counts (`N_eff`).
- **Walk-Forward Degradation & Parameter-Neighborhood Stability:** Measures in-sample vs. out-of-sample decay and sensitivity across adjacent parameter grids before any candidate is considered for extended validation.
