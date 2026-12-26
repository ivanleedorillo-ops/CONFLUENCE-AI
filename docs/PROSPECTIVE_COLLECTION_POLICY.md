# CONFLUENCE AI — Prospective Out-of-Time Research Collection Policy (V1.5.2+)

**Status:** Documented Policy — **NOT ACTIVATED** (no production candidate freeze record exists, no collection is scheduled, and no additional production market data is acquired under this offline patch; requires separate explicit operator approval before enabling collection or prospective evaluation).  
**Scope:** Strictly historical and prospective read-only market-data simulation research. Live and demo broker order execution remain permanently prohibited.

---

## 1. Scientific Purpose

Historical partitions sealed prior to `2026-09-28T00:00:00Z` have no known prior strategy-development exposure *within CONFLUENCE AI*, but remain historical archives that cannot be certified as absent from external pretrained LLM corpora. Genuine **prospective out-of-time (OOT) evidence** requires collecting newly completed broker bars that occur strictly **after** both the research protocol and candidate strategy specification are atomically frozen.

## 2. Immutable Candidate Freeze Timestamp & Atomic Registration

Before any prospective bars are collected for a candidate hypothesis, an immutable **Candidate Freeze Record** must be registered atomically:

- **Actual Immutable Freeze Timestamp (`T_freeze_utc`):** Explicit UTC timestamp committed *before* any prospective bars are eligible (strictly later than the baseline archive upper boundary `2026-12-25T01:00:00Z`).
- **Frozen Candidate Contents:**
  - Approved baseline strategy template name and exact pinned parameters (zero post-freeze parameter tuning, direction edits, or filter additions).
  - Target instrument(s), timeframe(s), position sizing (`fixed_lots`), initial equity, risk limits (`max_drawdown_halt_pct`, simulated stop-loss/take-profit rules), cost model assumptions (`spread_mode`, fallback spread, slippage, simulated commission), and deterministic engine version.
  - Pre-registered evaluation dates and explicit falsification criteria (minimum trade count, benchmark-relative and cost-stressed thresholds, maximum drawdown limit).
- **Atomic Freeze Fingerprint Registration:** Canonical SHA-256 hash (`freeze_fingerprint`) computed over the complete freeze manifest and persisted atomically (temp file + `os.replace`) into an append-only freeze registry prior to `T_freeze_utc`. Post-freeze modification invalidates the freeze and disqualifies prospective OOT status.

## 3. Strictly Post-Freeze Bar Eligibility & Completed-Bar Requirements

- **Strict Lower Boundary:** Only bars with `bar_open_utc >= T_freeze_utc` are eligible for the prospective evaluation window. Any bar overlapping `<= 2026-12-25T01:00:00Z` or `< T_freeze_utc` is permanently excluded from prospective OOT scoring.
- **Completed-Bar Enforcement:** Every collected bar must satisfy `bar_close_utc <= T_collection_utc` (`completed_bars_only = true`). Partially formed or in-progress candles at the collection edge are strictly dropped and never persisted.
- **Immutable Dataset Versioning:** Stored separately under `E:\CONFLUENCE-DATA\market_data\processed\` with role tag `prospective_oot_archive` and monotonically incremented version numbers (`v3`, `v4`, …), atomic `zstd` Parquet writes, SHA-256 checksums, V1.5+ manifests, and quality reports (fatal failures quarantined).

## 4. Data Acquisition Cadence (Operator-Approved Only)

- **Default State:** Disabled (`continuous_prospective_collection = false`).
- **Cadence Once Explicitly Approved:** Bounded weekly or monthly operator-initiated (or explicitly scheduled) read-only MT5 delta fetches via `MT5ReadOnlyAdapter`, respecting `SharedBudgetLedger` storage quotas (`2,048 MB`) and disk headroom.
- **Strictly Decoupled from AI Inference:** Acquiring prospective bars MUST NEVER automatically trigger backtests, AI agents, or external NVIDIA inference requests.

## 5. Pre-Registered Evaluation Dates & Zero Interim Peeking

- **Pre-Registered Evaluation Dates:** Exact calendar evaluation milestones (e.g., `T_eval_1 = T_freeze + 90d` diagnostic gate; `T_eval_2 = T_freeze + 180d` / `T_freeze + 365d` multi-regime gate) are locked inside the Candidate Freeze Record before collection begins.
- **Zero Interim Performance Peeking:** Between `T_freeze_utc` and an authorized pre-registered evaluation date, NO agent, operator dashboard chart, summary statistic, PnL preview, Sharpe calculation, or trade-count inspection may peek at prospective performance or be used to decide when to stop or start evaluation.
- **Administrative Quality Only During Seal:** Only non-contaminating structural data-quality checks (OHLC invariants, timestamps, gap taxonomy, SHA-256 verification) are permitted during collection, logged strictly as `administrative_quality` in the exposure registry.

## 6. Trade-Count Sufficiency & `insufficient_evidence` Classification

- **Assessed ONLY at Authorized Evaluation:** Trade-count sufficiency (`>= 30` closed round-turn trades for H1/H4; `>= 50` for M15 under the frozen spec) is evaluated **only** when the pre-registered evaluation date arrives and operator authorization is granted — never by peeking early to wait for favorable trades or stop early on good runs.
- **Formal `insufficient_evidence` Outcome:** If an authorized prospective evaluation completes with fewer closed trades than pre-registered, excessive unexplained data gaps, or insufficient observed regime diversity, the run MUST be formally classified as **`insufficient_evidence`** (neither promoted as validated nor silently discarded/re-run until favorable).

## 7. Elapsed Calendar Duration vs. Observed Market-Regime Diversity

- **Explicit Methodological Distinction:** Elapsed calendar time (e.g., 90, 180, or 365 calendar days) is **not equivalent** to observed market-regime diversity. A 180-day prospective window dominated by a single directional bull trend (or prolonged low-volatility chop) tests only that realized regime and cannot certify multi-regime robustness.
- Every authorized prospective report must disclose both elapsed calendar duration and strictly causal descriptive regime distribution (volatility and trend buckets observed during the window) alongside unmodeled constraints (overnight swap/financing whose magnitude and direction depend on broker rates and side, margin requirements, and live liquidity).

## 8. Cross-Instrument & Cross-Timeframe Exposure Restrictions

- Evaluating a frozen prospective period on one timeframe (e.g., `XAUUSD H1`) or a strongly correlated instrument/timeframe permanently records exposure across that UTC interval in `market_data/exposure_registry/exposure_registry.json`.
- Cross-timeframe views of the same instrument over an evaluated prospective interval (`M15`, `H1`, `H4`) are **never** eligible to be labeled "untouched independent prospective data" after any timeframe over that interval has been evaluated for strategy decisions.
- Cross-instrument evaluations overlapping an evaluated prospective window must explicitly flag shared macro-regime correlation rather than claiming statistical independence.

## 9. Permanent Recording of Prospective Evaluation Attempts

- Every prospective evaluation attempt — whether positive, negative, `insufficient_evidence`, degraded, or failed — is permanently recorded in an append-only ledger (`exposure_registry.json`, research registry, and research memory with complete provenance metadata and `freeze_fingerprint`).
- Prospective evaluation records may never be deleted, overwritten, or re-labeled as unseen; unlocking a prospective window permanently transitions its interval classification to `previously_exposed_within_confluence_ai`.

## 10. Sealed Access Restrictions Prior to Evaluation

While sealed, prospective datasets are strictly excluded from:
- Agent 1–3 prompts (Market Analyst, Strategy Researcher, Risk Analyst).
- Ordinary dashboard market charts, price/volatility summaries, spread distributions, and calendar-year views (`protected_period_stats_redacted = true`, `protected_charts_available = false`).
- Ordinary hypothesis-generation research memory retrieval (`retrieve_prior_findings_with_audit`).
