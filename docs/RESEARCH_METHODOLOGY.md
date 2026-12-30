# Quantitative Research Methodology & V1.1 Verification Findings

## V1.1 Independent Quantitative Audit Findings

1. **Accounting Verification**: All 4 completed baseline runs reconciled with `0.000000` drift between `reported net_profit` and `sum(trade.net_pnl_usd)` and `0.000000` max per-trade reconciliation error (`gross_pnl - spread - slippage - commission == net_pnl`).
2. **XAUUSD >30% Drawdown Root Cause (Verified Real Market Physics)**:
   - Over Sep–Dec 2026, Spot Gold (`XAUUSD`) traded between `$3,435.90` and `$4,268.41/oz` (`24.23%` 90-day range, single H1 candle range up to `$184.13/oz`).
   - At median `$3,935/oz`, `0.10 lot` (`10 oz`) carries `$39,350` notional exposure on a `$10,000` test account (`3.93x` leverage) vs `EURUSD` `0.10 lot` (`$11,125` notional = `1.11x` leverage). Without a stop-loss, normal Gold volatility pushed drawdowns past the `30%` circuit breaker.
3. **52 XAUUSD Data Gaps Root Cause (Verified Market Schedule)**:
   - `50 / 52` non-weekend gaps in `XAUUSD M15/H1` are recurring daily CME/broker maintenance rollovers (`22:00/22:45 → 00:00/01:00 UTC`).
   - `2 / 52` gaps are holiday early closes (`2026-11-26` US Thanksgiving, `2026-12-24` Christmas Eve).
   - `XAUUSD H4` and `EURUSD M15/H1/H4` exhibit **0** unexpected gaps (`12` normal weekend closures each).
   - `EURUSD` MT5 feed reports `0` spread on median bars; the simulator explicitly falls back to `default_spread_points` (`12 pts`) on zero-spread bars rather than assuming zero cost.
4. **Confirmed V1.1 Defects Fixed**:
   - **Sortino Ratio**: Migrated from negative-subset std to true full-sample downside semi-deviation (`sqrt(mean(min(r_t, 0)^2))`).
   - **Daily Rollover Classification**: Separated `daily_rollover_gap_count` from `weekend_gap_count` and true `unexpected_gap_count`, plus added `zero_spread_bar_count`, `max_spread_points`, `sample_span_days`, and `max_open_gap_pct`.
   - **Post-Stop-Loss Cooldown**: Blocked same-direction immediate next-bar re-entry after intrabar `stop_loss` until the strategy signal resets.
   - **Walk-Forward Fold 1 Sizing**: Scaled initial training window to `max(min_train_bars, 35% of dataset)` instead of fixed 40 bars.
   - **CostModel Slippage Multiplier**: Decoupled `slippage_multiplier` from `spread_multiplier`, added `bar_close` to `EquityPoint` and `peak_leverage_ratio` to `PerformanceMetrics`.
   - **Heuristic Scores**: Explicitly labeled all agent confidence scores as `score_is_calibrated = false` (`heuristic_uncalibrated`).
5. **90-Day Sample Limitation**: Any sample under `180` days triggers an explicit data-validation warning because ~90 days spans too few macro regimes to validate long-term robustness.

## Anti-Overfitting & Memory Retrieval Guardrails

- Chronological train/test separation (`70/30`), untouched holdout comparison against `buy_and_hold`, cost sensitivity (`0.5x–2.0x`), walk-forward folds, and future-perturbation anti-leakage verification.
- Deterministic risk and anti-leakage rejections CANNOT be overridden by an LLM agent.

## V1.3.2 Research Integrity, Evaluation Separation & Evidence Guard

### Five-Stage Research Evaluation Separation

Every multi-agent research cycle explicitly tags artifacts and memory entries across five separated stages:

1. **`hypothesis_development`**: Market Analyst inspects historical market statistics and **strictly in-sample-safe** prior memory only.
2. **`in_sample_evaluation`**: Strategy Researcher and Risk Analyst define declarative baseline specifications and pre-backtest exposure audits without access to any holdout results or derived summaries.
3. **`validation_selection`**: Parameter selection and walk-forward/validation comparisons are supported by `chronological_three_way_split()` (`60%` train / `20%` validation / `20%` holdout) so parameter iteration does not contaminate the final holdout partition.
4. **`protected_holdout`**: Deterministic backtesting executes the final out-of-sample simulation; all resulting `backtest_outcome` entries are classified `holdout_direct` (`is_holdout_result=True`, `derived_from_holdout=True`).
5. **`post_experiment_archival`**: Backtest Reviewer (`reviewer_finding`) and Research Coordinator (`research_decision`) inspect the current experiment's results and archive lessons with `derived_from_holdout=True`, `evidence_classification="holdout_derived"`, and explicit `parent_evidence_refs` tracing back to the originating backtest record.

### Holdout Contamination Prevention & Legacy Quarantine

- **Indirect Holdout Leakage Blocked**: Previous `exclude_holdout=True` filtering only excluded `backtest_outcome` records, allowing `reviewer_finding` or `research_decision` prose containing OOS dollar outcomes to flow into subsequent Market Analyst prompts. V1.3.2 propagates `derived_from_holdout=True` and `evidence_classification="holdout_derived"` automatically across `reviewer_finding`, `research_decision`, and any entry whose `parent_evidence_refs` reference a holdout record.
- **Conservative Legacy Quarantine**: Existing pre-V1.3.2 entries in `E:\CONFLUENCE-DATA\research_memory\memory_log.jsonl` are preserved untouched on disk (never rewritten or deleted) and load with `evidence_classification="quarantined_legacy"`. Strategy-generation memory retrieval (`retrieve_prior_findings_with_audit(..., exclude_holdout=True, quarantine_legacy=True)`) excludes `holdout_direct`, `holdout_derived`, AND `quarantined_legacy` records, recording exact retrieved vs. excluded counts.
- **Repeated Holdout Exposure Tracking**: `assess_dataset_holdout_exposure()` counts distinct prior experiments that evaluated a dataset/period. Once a dataset's holdout has been inspected even once, subsequent cycles mark `holdout_previously_inspected=True` and `is_untouched_independent_holdout=False`, emitting an explicit research-integrity warning so repeatedly tested periods are never misrepresented as untouched independent tests.

### Deterministic Evidence Guard (`agents/evidence_guard.py`)

- Authoritative numerical facts (autocorrelation sign, volatility, signed net P&L, signed benchmark delta, profit factor, max drawdown, win rate, total transaction costs, walk-forward consistency, risk halts, anti-leakage status) are computed deterministically and audited against machine-readable agent claim fields (`autocorrelation_direction`, `oos_profitability_status`, `benchmark_comparison_status`, `evidence_references`).
- Explicitly rejects:
  - Positive lag-1 autocorrelation mislabeled as mean reversion (and negative mislabeled as directional persistence).
  - Reversed signed benchmark comparisons (e.g., claiming `-140.80` underperforms `-235.60`).
  - Relative benchmark outperformance conflated with absolute profitability when `oos_net_profit <= 0`.
  - Unsupported causal/future-guarantee claims and uncalibrated heuristic scores misrepresented as statistical probabilities.
- **No Silent Rewriting**: Original model prose is preserved intact (`original_output_preserved=True`); contradictions are surfaced transparently as `contradiction_rejected` and downgrade cycle health to `completed_degraded`, separating transport success (`HTTP 200`) from analytical validity.

### Explicit Limitations of the Current 1,537-Bar `EURUSD H1` Dataset

- **Sample Span (~90 Calendar Days)**: `1,537` H1 bars span roughly three months of trading (a single macro/volatility regime). This sample is sufficient for deterministic engine verification, anti-leakage auditing, and controlled pipeline comparisons, **not** for validating multi-year statistical robustness or parameter generalization.
- **Zero-Spread Median Feed Behavior**: Broker MT5 historical bars report `0` spread on median `EURUSD` candles; the simulator substitutes `default_spread_points` (`12 pts`) on zero-spread bars rather than assuming zero execution cost, which remains an approximation of real intrabar bid/ask dynamics.
- **Repeated Holdout Evaluation**: Because the same 1,537-bar `EURUSD H1` file has already been evaluated across V1.1, V1.2, V1.3, and V1.3.1 experiments, its 30% OOS tail is **no longer an untouched independent holdout**. Future adaptive research must acquire genuinely unseen historical periods before claiming independent out-of-sample validation.

## V1.8 Adaptive Trading Laboratory Methodology Extensions

- **8-Stage Strategy Lifecycle (`agents/strategy_lifecycle.py`):** Every strategy progresses strictly through `PROPOSED -> TRAINING_EVALUATION -> VALIDATION_CANDIDATE -> RESEARCH_APPROVED -> SHADOW_OBSERVATION -> DEMO_CANDIDATE -> AUTHORIZED_DEMO -> REVIEWED / SUSPENDED / RETIRED`. Falsified historical strategies (including V1.7.2 XAUUSD M15 Candidate #7) are programmatically blocked from promotion.
- **Execution-Semantic Parity Enforcement:** Legacy target-position backtests (`legacy_target_position`) and forward completed-bar crossover implementations (`forward_completed_crossover`, `protected_bar_replay_v2`) are explicitly tagged and never assumed equivalent merely because indicator parameters match.
- **Separated Performance Attribution:** Historical simulation, shadow signals, internal paper, pure AI native demo, and manually modified demo positions are stored and summarized in distinct buckets; undefined statistics remain `null` / `N/A`.
- **Anti-Overreaction Discipline (`AntiOverreactionPolicy`):** Single-trade losses never trigger automatic parameter edits; winning streaks never trigger automatic frequency or risk escalation; adaptive learning occurs strictly through verified persistent research memory, never LLM weight retraining.
- **Pending Scientific Studies Preserved:** V1.6.2 matched 3-group learning-effectiveness comparison (`EURUSD_H1`, `EURUSD_H4`, `XAUUSD_H4`) and V1.7.3 frozen proposals (`A`: 12 sizing arms, `B`: 2 stop arms, `C`: 7 exit arms = 21 arms) remain registered as `awaiting_authorization` / `awaiting_approval` with protected holdouts permanently locked.

## V2.0.0-rc3 Quantitative Research Integrity Extensions

- **Operation 05 Authoritative Result Preserved:** All 21 frozen V1.7.3 arms completed deterministically (`0` candidates, `2` rejected, `19` inconclusive, `0` holdout accesses). `V173-B-02-atr-stop` passed 9/10 gates but failed `G6_statistical_reliability` (Holm `p = 0.0613 > 0.05`, `DSR(N=21) = 0.0450`, Top-3 concentration `65.18%`, low-volatility regime inversion). Qualification thresholds (`>= 30` trades, Holm `alpha = 0.05`, block bootstrap 95% CI `> 0`, `DSR >= 0.95`, DD `< 15%`) are strictly preserved in `agents/statistical_audit.py`.
- **Market Session & Gap Classification (`engine/research/market_sessions.py`):** Explicitly separates `CONTINUOUS_MARKET`, `SCHEDULED_SESSION_BREAK`, `SCHEDULED_WEEKEND_CLOSURE`, `KNOWN_HOLIDAY_CLOSURE`, `UNEXPECTED_DATA_GAP`, and `UNKNOWN_GAP` without fabricating candles or retroactively applying live winter clock shifts to unverified historical archives; models reopening gap stops conservatively at reopening open.
- **Training-Only Sizing Feasibility (`engine/research/feasibility.py`):** Pre-screens capital/lot feasibility strictly on training partitions (refusing validation/holdout) with 7 explicit rejection codes and strict floor-to-step volume sizing.
- **Analytical vs. Execution-Aware Cost Stress (`engine/research/cost_stress.py`):** Distinguishes `ANALYTICAL_COST_SENSITIVITY` (fixed executions, `0` extra reruns) from `EXECUTION_AWARE_COST_STRESS` (full `1.0x/1.5x/2.0x/3.0x` deterministic reruns counted toward trial budgets).
- **Diversified Causal Primitives & Exposure Tracking (`backtesting/strategies/rc3_primitives.py`, `engine/data/exposure_ledger.py`):** Adds 6 causal strategy primitives (`trend_continuation`, `breakout_retest`, `mean_reversion_zscore`, `volatility_filtered_trend`, `bidirectional_structure`, `mtf_confluence`) across `XAUUSD`/`EURUSD` (`M15`/`H1`/`H4`) with explicit prior-exposure tracking (`XAUUSD_M15` training/validation permanently marked `PREVIOUSLY_EXPOSED_RESEARCH_DATA`).
- **Evidence-Based Research Memory Schema v3 (`agents/evidence_memory_v3.py`):** Separates 6 evidence categories (`VERIFIED_RESEARCH_FINDING`, `REJECTED_HYPOTHESIS`, `INCONCLUSIVE_FINDING`, `OPERATIONAL_LESSON`, `PROPOSED_HYPOTHESIS`, `INVALIDATED_FINDING`) and 7 loss-attribution classes, keeping proposed admissions strictly separate from admitted production memory (`65` records / `19` overlays / `2,721` quarantined observations untouched). Application-level memory never retrains NVIDIA model weights.
- **V2.0.0-rc4 Operation 06 Append-Only Reconciliation, Isolated 14-Proposal Review & Causal Retrieval (`agents/evidence_review_rc4.py`):** Reconciles Operation 06 reporting discrepancies without mutating original archives (`61` scored + `1` determinism verification = `62` total replay invocations; `OP06-T23` confirmed `ANALYTICAL_COST_SENSITIVITY` only), reviews all `14` Operation 06 proposals individually in an isolated review namespace (`1` eligible, `2` requiring correction/split, `9` scope-restricted to tested configurations, `2` insufficient evidence, `0` production mutations), and enforces causal anti-temporal-leakage & conflict-preserving retrieval.
- **V2.0.0-rc4 Signal Entry Semantics & Financing Limitations (`engine/research/replay_v3.py`, `engine/research/financing.py`):** Introduces opt-in `entry_mode` (`STATE_REENTRY` default preserving Operation 05/06 parity vs. `EDGE_TRIGGERED_ENTRY` and `CONFIRMED_REARM_ENTRY`) and opt-in `FinancingScenarioPolicy` (`unknown_disclosed` default vs. clearly labeled hypothetical `conservative_sensitivity_scenario`) because historical MT5 Parquet archives lack verified daily swap tables. The original proposal reserved six hypotheses and up to 18 trials. Operation 07 subsequently closed with 11 primary trials, three stress scenarios and an untouched reserved slot.

### V2.0.0-rc5 research accounting

The conservative cumulative count includes 84 registry events, 21 Operation 05 primary arms, 26 Operation 06 primary arms and 11 executed Operation 07 primary configurations. This yields 142. Count paired partitions, reproducibility checks, stress and benchmarks separately. Disclose failed and adaptive selection attempts. The original reserved slot contributes zero executions.

A replay ending at the drawdown halt reports its actual endpoint and coverage. Preserve the frozen exposure-scaled benchmark, and label any additional observed-period or exposure-matched comparisons. Report directional concentration, holding times, repeated episodes, serial dependence and profit concentration alongside sample size.

The original XAUUSD H1 structure configuration still lacks execution-aware stress. The EURUSD H4 breakout comparison has different entry rules and data. The EURUSD volatility-filtered trend lead remains inconclusive with 28 validation trades, missing stress evidence and insufficient statistical support.
