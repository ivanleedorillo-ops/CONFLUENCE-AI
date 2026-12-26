# CONFLUENCE AI — Historical Market Library & Multi-Year Expansion Plan (V1.4)

## 1. Current Verified Inventory (Read-Only Audit — No Datasets Overwritten)

- **Local MT5 Terminal Status (Read-Only Diagnostics):**
  - Connected & initialized (`MT5 build 6416`, `read_only_enforced=true`, `trading_enabled=false`).
  - Verified symbol specifications:
    - `EURUSD`: `digits=5`, `point=0.00001`, `contract_size=100,000`, `currency_profit=USD`.
    - `XAUUSD`: `digits=2`, `point=0.01`, `contract_size=100`, `currency_profit=USD`.
- **Existing Validated Parquet Datasets (`E:\CONFLUENCE-DATA\market_data\processed`, 90-day window `2026-09-28` → `2026-12-25 UTC`):**
  - `EURUSD M15` (`6,142` bars), `EURUSD H1` (`1,537` bars), `EURUSD H4` (`385` bars)
  - `XAUUSD M15` (`5,633` bars), `XAUUSD H1` (`1,410` bars), `XAUUSD H4` (`385` bars)
- **Known Coverage Limitations:** All 6 existing datasets span ~88–90 calendar days (well below the 180-day multi-regime minimum), and `EURUSD H1` (`2026-09-28` → `2026-12-25`) has already been evaluated across 6 experiments (`holdout_previously_inspected=true`).

## 2. Target Multi-Year Coverage Matrix (Future Separately Approved Ingestion)

| Symbol | Timeframes | Target Span | Market Regimes Targeted |
|---|---|---|---|
| `EURUSD` | `M15`, `H1`, `H4` | 3–5 years (where broker history permits) | Low-volatility range, central-bank rate shifts, USD trend cycles |
| `XAUUSD` | `M15`, `H1`, `H4` | 3–5 years (where broker history permits) | Breakout rallies, high-ATR volatility spikes, consolidation pullbacks |

> **Important:** Zero large datasets were downloaded during V1.4. Future multi-year ingestion requires an explicit operator sync command and must preserve all existing validated files immutably.

## 3. Ingestion & Provenance Architecture

Every future ingestion cycle executed through `engine.pipeline.sync_mt5_dataset()` and indexed by `engine.data.market_library.HistoricalMarketLibrary` enforces:

1. **Immutable Raw Storage (`E:\CONFLUENCE-DATA\market_data\raw`):** Raw broker OHLCV bars saved via `atomic_write_parquet(..., overwrite=False)` with separate `raw_sha256` and `*_raw.meta.json`. Existing files are never overwritten.
2. **Versioned Processed Storage (`E:\CONFLUENCE-DATA\market_data\processed`):** Timestamp-normalized UTC Parquet files with unique window+UTC timestamp filenames, SHA-256 checksums, and `.meta.json` manifests.
3. **Validation & Quality Diagnostics:**
   - Duplicate timestamp rejection, strict chronological ordering, OHLC invariant verification, incomplete current-candle removal.
   - Gap classification separating weekend closures, daily CME/broker maintenance rollovers (`22:00–01:00 UTC`), holiday early closes, and unexpected missing data (never fabricating missing bars).
   - **Spread-Quality Diagnostics:** Explicitly counts `zero_spread_bar_count`, `zero_spread_bar_pct`, `missing_spread_bar_count`, and records configured simulator fallback spreads (`12.0` pts `EURUSD`, `25.0` pts `XAUUSD`) so zero broker feed ticks are never misinterpreted as zero cost.
4. **Cross-Dataset Overlap Detection & Holdout Exposure Registry:**
   - `HistoricalMarketLibrary.detect_dataset_overlaps()` compares UTC intervals across all processed manifests for each `(symbol, timeframe)`.
   - `research_memory/holdout_exposure_registry.json` persists exact `(symbol, timeframe, holdout_start_utc, holdout_end_utc, dataset_sha256, experiment_id)` tuples for every evaluated holdout.
   - `check_period_holdout_overlap()` flags any new dataset UUID whose holdout window overlaps an already-inspected historical period so newly ingested overlapping files can **never** masquerade as untouched independent holdouts.
5. **Evaluation Mode Discipline:**
   - New multi-year datasets should run in `evaluation_mode="research_60_20_20"` with `unlock_final_holdout=False` during hypothesis and validation iterations, unlocking the final 20% holdout partition strictly once per candidate strategy after validation criteria pass.
