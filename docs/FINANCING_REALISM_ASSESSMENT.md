# CONFLUENCE AI — Financing Realism Assessment (V1.6 Phase N)

**Status:** Versioned sensitivity architecture implemented (`backtesting/financing.py`); authoritative multi-year historical broker swap series **unavailable** in local OHLCV archives.  
**Scope:** Historical research and simulation only. Real and demo broker execution remain permanently prohibited.

---

## 1. Why Financing Realism Matters

Multi-day positions in spot metals (such as `XAUUSD`) and foreign exchange pairs (such as `EURUSD`) incur **overnight financing / swap / rollover charges or credits** whenever a position is held across a broker's daily rollover boundary (commonly `22:00 UTC` / `17:00 New York` depending on daylight saving rules and broker server conventions).

Standard OHLCV candlestick exports from MetaTrader 5 include open, high, low, close, tick volume, and recorded bar spread—they do **not** include a historical time series of daily long and short swap rates. Consequently, any historical backtest that holds multi-day trades without financing costs omits a potentially material component of realized net P&L.

### Example sensitivity context (Multi-Year XAUUSD H1)

In the verified multi-year `XAUUSD H1` moving-average crossover baseline (`2021-12-27` to `2026-09-25`, 406 trades, 0.02 lots, combined simulated net P&L `+$1,541.98`):

- Average holding periods span multiple calendar days across nearly five years of shifting global interest rates (2021–2026).
- Gold (`XAUUSD`) long positions typically pay negative overnight financing carry during positive USD short-rate regimes, whereas short positions may receive smaller negative or positive carry depending on broker markup and prevailing central bank rates.
- Omitting financing carry can overstate long-direction profitability and distort directional comparisons between `bidirectional`, `long_only`, and `short_only` strategies.

---

## 2. Non-Negotiable Scientific Rules in V1.6

CONFLUENCE AI enforces four strict financing-realism rules in `backtesting/financing.py`:

1. **Preserve Deterministic Baselines:** Existing core backtest P&L calculations remain completely unchanged so historical regressions remain bit-for-bit reproducible.
2. **Never Apply Today's Swap Rate Retroactively as Historical Fact:** `FinancingScenarioConfig` explicitly rejects `rate_source="historical_rate_series"` unless a real historical time series is provided. Applying a single current broker swap quote backward across 2021–2026 would fabricate historical interest-rate regimes.
3. **Label Sensitivity Scenarios Transparently:** Until an authoritative historical swap dataset is acquired, financing analysis is run strictly as **labeled sensitivity scenarios** (`zero_financing_baseline`, `synthetic_sensitivity_assumption`), with explicit disclosure that figures are hypothetical stress bounds rather than realized broker charges.
4. **Never Fabricate Broker Margin Calls or Liquidations:** CONFLUENCE AI distinguishes notional-to-equity exposure (e.g., `0.39x` on `0.02` lots of gold at `$10,000` equity) from unmodeled broker margin requirements and stop-out rules. Margin calls and forced liquidations are **not** fabricated.

---

## 3. Versioned Financing Architecture (`backtesting/financing.py`)

`FinancingScenarioConfig` (schema `v1.6`) models:

- **Long vs. Short Asymmetry:** Separate `long_swap_usd_per_lot_per_night` and `short_swap_usd_per_lot_per_night` parameters.
- **Broker Rollover Rules:** Configurable `rollover_hour_utc` (default `22`) and `triple_swap_weekday` (default `2` = Wednesday triple-swap for weekend settlement).
- **Exact Rollover-Night Counting (`count_rollover_nights`):** Iterates strictly over UTC rollover instants falling inside `(entry_time_utc, exit_time_utc]`, counting `3` nights on the configured triple-swap day and `1` night on other trading days.
- **Currency Conversion Hook:** Explicit `quote_to_account_fx_rate` parameter (default `1.0` for USD-quoted instruments on USD accounts).
- **Sensitivity Suite (`evaluate_financing_sensitivity`):** Computes adjusted net P&L, financing drag in USD, total rollover nights (long vs. short separately), and whether profitability flips sign under stress, while returning explicit `authoritative_historical_data_available: false` and `margin_and_liquidation_modeled: false` flags.

---

## 4. Known Limitations & Future Work

- Authoritative historical daily broker swap/rollover tables are not included in MT5 candlestick bars.
- Broker holiday calendars, DST rollover shifts, and broker-specific financing markups vary across liquidity providers.
- Future milestones may ingest verified historical interest-rate differentials or broker-archived swap logs as a separate versioned data artifact; until then, all multi-day simulation results must disclose unmodeled financing carry prominently.
