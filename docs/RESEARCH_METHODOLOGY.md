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
- `ResearchMemoryStore.retrieve_prior_findings()` excludes `is_holdout_result=True` entries and enforces optional `before_utc` cutoffs so future holdout results never leak into earlier research stages.
- Deterministic risk and anti-leakage rejections CANNOT be overridden by an LLM agent.
