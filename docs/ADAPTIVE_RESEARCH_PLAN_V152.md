# CONFLUENCE AI — Future Controlled Exploratory Comparison Plan (V1.5.2 Section 21)

**Status:** Documented Future Research Design — **NOT EXECUTED** (zero production jobs enqueued, zero parameters optimized, zero external NVIDIA requests made, and final protected holdout remains **LOCKED**).

---

## 1. Epistemic Classification (Mandatory Disclosure)

- **Classification:** **Exploratory Historical Research ONLY — NOT Independent Validation.**
- **Origin of Hypothesis:** Generated *after* inspecting V1.5.1 multi-year `XAUUSD H1` validation results (`job-d47cbe4f6e`), which revealed severe directional asymmetry across the combined authorized training+validation window (`2021-12-27T01:00:00Z` → `2025-10-08T02:00:00Z`):
  - Combined bidirectional (`ma_crossover 20/60`, `allow_short=true`, `0.02` lots): `+\$1,541.98` (`406` trades, PF `1.1851`, max DD `10.85%`).
  - Standalone training (`2021-12` → `2024-10`): `-\$79.98` (`307` trades, PF `0.9857`).
  - Standalone validation (`2024-10` → `2025-10`): `+\$1,571.44` (`99` trades, PF `1.5683`) vs passive buy-and-hold benchmark `+\$2,531.42` (`-\$959.98` relative drag).
  - Combined trade-ledger directional decomposition: Long trades `+\$2,971.84` (`203` trades, PF `1.7876`) vs Short trades `-\$1,429.86` (`203` trades, PF `0.6863`).
- Because this comparison inspects the **same already-exposed historical training and validation period**, any positive difference observed in this comparison is **strictly exploratory** and cannot be claimed as out-of-sample confirmation.

## 2. Controlled Four-Arm Strategy Matrix (Future Execution Only Upon Approval)

All four arms must execute on identical authorized data and simulation assumptions:

- **Dataset:** `XAUUSD H1 v2` (`01a2b2dd-62da-7753-8baf-6b9eb401984a`, SHA-256 `26fbd6d8853f407e8f2c5d415f02df3dc8f7bf53d97618db15a319af703f58c7`)
- **Evaluation Protocol:** `chronological_pre_exposure_60_20_20` with exclusive cutoff `< 2026-09-28T00:00:00Z`
- **Authorized Partitions:** Training (`16,791` bars: `2021-12-27T01:00:00Z` → `2024-10-25T04:00:00Z`) and Validation (`5,597` bars: `2024-10-25T05:00:00Z` → `2025-10-08T02:00:00Z`)
- **Protected Final Holdout:** `5,598` bars (`2025-10-08T03:00:00Z` → `2026-09-25T22:00:00Z`) — **REMAINS STRICTLY LOCKED**
- **Position Sizing & Risk:** Initial equity `\$10,000.00`, fixed `0.02` lots (`2` oz XAUUSD), random seed `42`, `next_bar_open` execution, `30%` max drawdown circuit breaker
- **Consistent Cost Model:** Recorded MT5 bar spread with `25.0`-point fallback on zero-spread bars (`10.68%` of training bars), `5.0` pts/side slippage, `\$7.00`/lot (`\$0.14`/round-turn at `0.02` lots) simulated commission

| Arm | Strategy Specification | Implementation Status | Scientific Question |
|---|---|---|---|
| **Arm 1** | `ma_crossover` (`fast=20, slow=60, allow_short=true`) | Existing baseline (`V1.5.1` reference) | Bidirectional reference (`+\$1,541.98` combined, `-\$79.98` train, `+\$1,571.44` val). |
| **Arm 2** | `ma_crossover` (`fast=20, slow=60, allow_short=false`) | Existing baseline (`allow_short=false` already supported) | Measure actual long-only return, flat-cash drawdown, and benchmark-relative drag during 2022–2025 without assuming equivalence to `+\$2,971.84`. |
| **Arm 3** | `ma_crossover` short-only (`fast=20, slow=60`, short entries only) | *Requires future bounded causal template option (`direction_mode="short_only"`), NOT implemented in V1.5.2* | Isolate standalone short-only performance, bear/chop behavior (`2022`), and drawdown without long-leg interaction. |
| **Arm 4** | `buy_and_hold` (passive `0.02`-lot long benchmark) | Existing baseline | Passive exposure reference across combined, standalone training, standalone validation, and calendar years. |

## 3. Mandatory Methodological Caveats

1. **Non-Equivalence of Directional Decomposition:** Removing short trades from a bidirectional reversal strategy does **not** automatically produce `+\$2,971.84` in a separate long-only simulation because position state transitions, mark-to-market equity compounding/drawdown paths, and exit timing differ when flat instead of short.
2. **Unmodeled Financing & Execution Constraints:** Overnight swap/rollover financing charges (whose magnitude and direction — positive carry or negative charge — depend on broker rates and position direction and are **not modeled**), broker margin requirements, and live liquidity/partial fills materially affect multi-day gold holdings and passive buy-and-hold comparisons.
3. **Zero Parameter Optimization:** Windows (`20/60`) remain pinned; no grid search or threshold tuning is permitted across this exposed period.
4. **Independent Evidence Path:** Any hypothesis selected from this exploratory comparison must be independently tested on an unexposed historical instrument/timeframe or a strictly post-freeze prospective OOT window under [PROSPECTIVE_COLLECTION_POLICY.md](file:///c:/xampp/htdocs/CONFLUENCE-AI/docs/PROSPECTIVE_COLLECTION_POLICY.md) before unlocking the protected gold holdout.
