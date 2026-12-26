# CONFLUENCE AI — Prospective Out-of-Time Research Collection Policy (V1.5.1+)

**Status:** Documented Policy — **NOT ACTIVATED** (requires separate explicit operator approval before enabling scheduled collection or prospective evaluation).  
**Scope:** Strictly historical and prospective read-only market-data simulation research. Live or demo broker order execution remains permanently prohibited.

---

## 1. Scientific Purpose

Historical partitions sealed prior to `2026-09-28T00:00:00Z` have no known prior strategy-development exposure *within CONFLUENCE AI*, but remain historical archives that cannot be certified as absent from external pretrained LLM corpora. Genuine **prospective out-of-time (OOT) evidence** requires collecting newly completed broker bars that occur strictly **after** both the research protocol and candidate strategy specification are frozen.

## 2. Collection Start Timestamp & Temporal Boundary

- **Baseline Archive Upper Boundary:** `2026-12-25T01:00:00Z` (latest completed bar across V1.5 `XAUUSD` and `EURUSD` archives).
- **Prospective Collection Start Timestamp:** Strictly **after** the timestamp of the immutable Candidate Strategy Freeze manifest (`T_freeze_utc > 2026-12-25T01:00:00Z`), using an exclusive lower filter `bar_open_utc >= T_freeze_utc` and completed-bar enforcement `bar_close_utc <= T_collection_utc`.
- Any bar overlapping `<= 2026-12-25T01:00:00Z` is permanently ineligible for prospective OOT classification.

## 3. Immutable Prospective Dataset Versions

- Stored separately under `E:\CONFLUENCE-DATA\market_data\processed\` with explicit role tag `prospective_oot_archive` and monotonically incremented version numbers (`v3`, `v4`, …).
- Every prospective release snapshot produces:
  - Raw + processed `zstd`-compressed Parquet artifacts (atomic write, never overwriting prior archives).
  - SHA-256 checksum verified prior to MariaDB registration.
  - V1.5+ manifest under `market_data/manifests/` recording `prospective_freeze_id`, `collection_window_start_utc`, `collection_window_end_utc`, `completed_bars_only = true`, and `quality_status`.
  - Quality report under `market_data/quality_reports/` verifying OHLC invariants, 4-category gap classification, spread completeness, and contract metadata consistency (quarantining fatal failures).

## 4. Data Acquisition Cadence (Operator-Approved Only)

- **Default state:** Disabled (`continuous_prospective_collection = false`).
- **Proposed cadence once approved:** Bounded weekly or monthly operator-initiated (or explicitly scheduled) read-only MT5 delta fetches via `MT5ReadOnlyAdapter`, strictly respecting existing `SharedBudgetLedger` storage quotas (`2,048 MB`) and physical disk headroom without altering MT5 settings or credentials.
- **Strictly decoupled from AI research:** Acquiring prospective bars MUST NEVER automatically trigger backtests, AI agents, or external NVIDIA inference calls.

## 5. Exposure Registration

- Every prospective collection event records an `administrative_quality` entry in `market_data/exposure_registry/exposure_registry.json` (non-contaminating).
- Strategy evaluation on a prospective dataset is recorded as `prospective_oot_evaluation` with exact UTC interval, dataset SHA-256, frozen strategy version, and experiment UUID — preventing any prospective window from ever being evaluated twice and still called "unseen prospective evidence."

## 6. Candidate Strategy Freeze

Before any prospective bars are collected for a candidate hypothesis, an immutable **Candidate Freeze Record** must be committed containing:
- Approved baseline strategy template name and exact pinned parameters (zero post-freeze parameter tuning).
- Target instrument(s), timeframe(s), position sizing (`fixed_lots`), initial equity, risk limits (`max_drawdown_halt_pct`, stop-loss/take-profit rules), cost model assumptions (`spread_mode`, fallback spread, slippage, simulated commission), and deterministic engine version.
- Explicit falsification criteria (minimum trade count, minimum benchmark-relative and cost-stressed thresholds, maximum drawdown limit).
- SHA-256 freeze fingerprint recorded prior to `T_freeze_utc`.

## 7. Evaluation Schedule & Minimum Evidence Requirements

- Prospective data remains **sealed** (zero peeking, zero interim parameter updates) until pre-registered minimum evidence gates are satisfied:
  - **Minimum prospective duration:** `>= 90` calendar days for initial diagnostic review; `>= 180–365` calendar days for multi-regime prospective assessment.
  - **Minimum completed trade sample:** `>= 30` closed round-turn trades for H1/H4 strategies (`>= 50` for M15) under the frozen specification.
  - **Data completeness gate:** Validated (`non-quarantined`) prospective archive with disclosed unexplained gaps and recorded vs fallback spread percentage.
- Evaluation runs ONLY upon explicit operator approval and single-job authorization.

## 8. Protected Data Access Restrictions

- While sealed, prospective datasets are strictly excluded from:
  - Agent 1–3 prompts (Market Analyst, Strategy Researcher, Risk Analyst).
  - Ordinary dashboard market charts, volatility statistics, spread distributions, and yearly summaries (`protected_period_stats_redacted = true`, `protected_charts_available = false`).
  - Research memory retrieval (`retrieve_prior_findings_with_audit`).
- Unlocking a prospective dataset for final evaluation requires an explicit operator authorization flag and permanently transitions that interval in the Historical Exposure Registry to `previously_exposed_within_confluence_ai`.
