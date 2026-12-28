# V1.6.2 matched learning experiment

**Offline protocol verified. No external pilot has run.** This one-round pilot supersedes the earlier three-round proposal. Data, votes and outcomes stay on the operator's PC.

## Endpoint and tasks

The primary endpoint in USD is (C validation net − passive long net) − (B validation net − passive long net). Require at least five closed trades and maximum drawdown strictly below 20% for each selected strategy in training and standalone validation. A missing pair, risk failure, no treatment or tie is inconclusive. Preserve a negative difference. A positive result is exploratory. Report A separately. No claim of independent profitability follows.

Use the v2 archive matching each row, SHA-256 checked, chronological 60/20/20 after physically excluding timestamps at or after 2026-09-28T00:00:00Z. Keep the final 20% locked and enforce the existing exposure gate. The following audit describes eligibility counts. Private snapshot contents remain outside Git.

| Pilot priority | Task | Training end UTC | Training bars | Validation bars | Eligible C |
|---|---|---|---:|---:|---:|
| 1 | EURUSD H1 | 2024-10-30 04:00 | 17,736 | 5,912 | 0 |
| 2 | EURUSD H4 | 2024-10-30 04:00 | 4,440 | 1,480 | 0 |
| 3 | XAUUSD H4 | 2024-10-30 16:00 | 4,415 | 1,472 | 0 |

All three are **memory-empty**. Five EURUSD H1 entries exceeded the temporal barrier. Neither H4 task matched a record. Do not substitute H1 gold, change boundaries, fabricate records or use validation to create treatment. A new audit and separate authorization are required when an eligible task exists.

Run `python -m agents.matched <absolute-data-root>` for an offline audit only. The immutable content-addressed snapshots under `experiments/matched` bind the source checksum, boundary, grid, protocol, eligibility audit and up to eight deduplicated findings. Retrieval uses hypothesis development, exact instrument and timeframe, finalized eligible in-sample evidence and a strictly earlier evidence end. Recomputing from changed memory cannot consume a previous snapshot ID.

## One task, one round

1. Take the first eligible task by table order. Generate the shared training score table once. Give each arm the same 36 results. Training returns, drawdowns and counts are the only strategy results in that packet.
2. A takes the highest eligible net, breaking ties by ascending grid ID. No AI or persistent memory.
3. B and C each have one stateless five-role cycle in market, strategy, risk, backtest and coordinator order. Only C gets the frozen memory field. Identical policy, templates, role order, typed vote schema, duplicate handling, training risk filters, reference and numeric checks apply. No mutable lineage, trial history, prior arm messages, outcomes or validation data enter either prompt. Each vote needs a grid ID, falsifiable hypothesis text, exact training net and a matching training reference. Memory references must be in the packet. The coordinator chooses one eligible ID. Free-text truth and causality still require review. A change to other components makes this an architecture comparison.
4. Seal all three IDs and transcript digest together before validation. One primary standalone validation per arm, one shared passive long benchmark, one fixed 1.5× cost rerun and three expanding walk-forward folds for each selected configuration. Each fold runs once in sample and once out of sample. No retuning or feedback. A started validation without an outcome blocks retries. A finished identical request reads its cached outcome.
5. Report schema compliance, valid hypotheses, evidence accuracy, contradictions, repeated ineligible choices, avoided duplicate evaluations, excess net, benchmark wins, Sharpe, stressed profit, positive folds, completions per 10k confirmed tokens, elapsed local processing and reliability. Account for provider latency separately. No observations imply no estimate.

## Exact grid

Zero-based IDs iterate template first, direction second, ATR last. MA crossover 20/60, breakout entry 20 exit 10, RSI 14 with 30/70 and midpoint 50. Each uses bidirectional, long-only and short-only in that order, crossed with no stop or Wilder ATR(14) × 2, 2.5 or 3. No profit target. USD 10,000 initial, fixed 0.10 EURUSD or 0.02 XAUUSD lots, 1 lot cap, 30% simulator halt, seed 42, next-bar open, stop first. Recorded spreads with catalog fallback 12/25 points, 2/5 points slippage per side respectively, USD 7 per lot round trip, no financing. Stress scales spread, slippage and commission.

## Inference gate

Proposed NVIDIA NIM model `qwen/qwen4-35b-a3b`, thinking disabled. B and C require separate single-use scoped grants, each capped at five requests and 12,000 total tokens, zero retries, global concurrency one. Entire proposal ≤10 requests and ≤24,000 tokens. Keep the existing shared daily limits of 50 requests and 60,000 tokens. No model availability claim is made.

`agents.matched.compare` is an offline scorer for isolated transcripts. Tests supply synthetic transcripts. It cannot dispatch requests or attest to externally produced transcript provenance. A grant-bound production runner and independent provenance checks must be verified before an external pilot. Do not use the general historical agent cycle as a substitute because it can include validation review.

## Integrity correction

The earlier gold ATR promotion used a pooled drawdown improvement despite standalone validation profit falling from USD 2,015.62 to 1,746.71 and drawdown rising from 4.3005% to 4.8779%. The original artifact remains unchanged. An appended ledger transition records the revised inconclusive verdict. The new conservative promotion rule requires lower validation drawdown, no validation net deterioration, validation and pooled profit factors above one, and improved pooled Calmar. This correction is retrospective. It cannot turn the prior study into a prospective test.

Annual trade P&L groups by UTC exit year. Calendar returns use consecutive year-end marked equity, including open risk and partial first/last years. Cost sensitivity reruns the simulator and reconciles gross bid-reference P&L less actual fill frictions with trade net and account net. ATR triggers can move with entry prices, so subtracting a constant fee from the original profit gives a different result.
