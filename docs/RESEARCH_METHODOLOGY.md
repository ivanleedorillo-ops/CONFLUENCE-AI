# Quantitative Research Methodology

CONFLUENCE AI treats backtesting as scientific hypothesis falsification, never as curve-fitting for marketing curves.

## Core Principles

1. **Zero Look-Ahead Leakage (`next_bar_open` Execution)**
   - Every indicator and strategy signal at bar index `t` may read strictly from closed OHLCV rows `[0..t]`.
   - Orders triggered by `signal[t]` execute strictly at `bar[t+1].open`.
   - Automated prefix/future-perturbation testing (`backtesting.validation.check_no_lookahead_leakage`) perturbs bars `[k..N]` and verifies `signals[0..k-1]` remain identical.

2. **MT5 BID-Price Bar & Instrument-Specific Accounting**
   - MT5 historical candles represent **BID** prices.
   - Long entries and short exits fill at **ASK** (`bid + spread + slippage`).
   - Long exits and short entries fill at **BID** (`bid - slippage`).
   - Round-turn commission is split 50/50 across entry and exit.
   - Distinct contract specifications are enforced via `config/instruments.json`:
     - **XAUUSD**: `contract_size = 100`, `point = 0.01`, `digits = 2` ($1.00 per 0.01 move per 1.0 lot)
     - **EURUSD**: `contract_size = 100000`, `point = 0.00001`, `digits = 5` ($1.00 per 0.00001 move per 1.0 lot)

3. **Data Quality Without Silent Fabrication**
   - Timestamps are normalized to UTC and audited for duplicates, ordering, invalid OHLC relationships, negative volumes/spreads, and incomplete current forming candles.
   - Standard FX/Gold weekend closures are distinguished from non-weekend gaps (for example, Spot Gold `XAUUSD` exhibits a recurring ~1–2 hour daily rollover maintenance pause around `22:45–01:00 UTC`).
   - Missing candles are **reported transparently and never invented or forward-filled**.

4. **Anti-Overfitting Validation Suite**
   - **Chronological Train/Test Split (default 70/30)**: strict temporal ordering (`max(train_ts) < min(test_ts)`), explicitly labeled `in_sample` vs `out_of_sample`.
   - **Passive Baseline Comparison**: every OOS test is compared against `buy_and_hold` over the exact same OOS window.
   - **Transaction-Cost Sensitivity**: scales spread, slippage, and commission across `0.5x`, `1.0x`, `1.5x`, `2.0x`.
   - **Expanding-Window Walk-Forward**: evaluates consistency across multiple chronological folds.
   - **Anti-Cherry-Picking**: unsuccessful experiments, failed strategies, and negative hypotheses are permanently recorded in MariaDB and `E:\CONFLUENCE-DATA\research_memory\memory_log.jsonl`.

5. **Honest Metric Reporting**
   - Uncomputable statistics (`win_rate_pct` with 0 trades, `profit_factor` with 0 losing trades, Sharpe/Sortino with zero volatility) remain `null` / `N/A` and are never fabricated.
   - Historical profitability NEVER guarantees future returns.
