# Session operator runbook

**INTERNAL PAPER TRADING ONLY**
**REAL AND DEMO BROKER ORDERS DISABLED**

Run commands at the project root using the project virtual environment. The examples use the operator's local Windows data path. No credentials belong in command lines, logs or Git.

## Before approval

1. Confirm storage and local databases, no competing listener, worker or incomplete recovery. Use the recovery procedure if necessary. Keep Apache stopped. For the UI, run `php artisan serve --host=127.0.0.1` from web with the local database configured. The Paper Terminal tab never starts a session.
2. With the intended terminal already connected, a separately authorized read-only diagnostic is `python -m engine.paper probe --root E:\CONFLUENCE-DATA`. It samples six quotes about a second apart and disconnects. Inspect symbol, prices, terminal and receipt times, completed bars, gaps, spread and specification consistency. Verify timestamps independently before treating data as current. Resolve any UTC disagreement without guessing a broker offset.
3. Freeze the proposal below only with explicit session approval. The approval does not cover NVIDIA, a historical investigation, protected partitions, startup or strategy changes.

## Observation preset

V1.7.1 supports an explicit installed terminal path via `--terminal-path "C:\Program Files\MetaTrader 5\terminal64.exe"`. The diagnostic also attempts a bounded tick-history query. For an authorized observation the local report is written to `reports/observation-<session-id>.json`. An interrupted session requires separate approval for another launch. See [observation and research](V1_7_1_OBSERVATION_AND_RESEARCH.md).

| Field | Value |
|---|---|
| Instrument and source | XAUUSD, MT5 read-only, one sample per second with bar refresh each minute |
| Version | observe-v1, no entry strategy |
| Clock | Actual UTC freeze on authorized start, maximum four hours |
| Virtual account | USD 1,000, 0% per entry, zero new entries, zero fills |
| Context | M15 primary, H1 and H4 context, M1 and M5 diagnostics |
| Quality | 10 seconds maximum age, no future timestamps, USD 0.50 spread warning, separate quarantine |
| Limits | 1% aggregate ceiling, 2% UTC day, 4% ISO week, 5% peak drawdown, one position ceiling, three-loss halt |
| AI and outcomes | AI off, zero requests, cash benchmark, receipt counts and quality warnings, no independent evaluation |
| End | Four hours, emergency stop, terminal disconnect or process interruption |

The USD 10,000 dormant replay alternative uses MA 20/60, ATR(14) × 2.5, gross 2R, no trailing or partial, 0.50% per trade, ordinary ceiling 1%, maximum five entries. It lacks validated M15 evidence and verified session fees. It cannot be activated against MT5.

## Only after separate approval

Pass the exact operator-approved confirmation to `python -m engine.paper observe --root E:\CONFLUENCE-DATA --approve APPROVE-OBSERVATION-4H`. This is a manual confirmation, not a reusable external grant. Record the session ID from the dashboard. A quarantine-only session can have zero usable observations. Keep it separate from sealed studies.

Use the emergency stop button or `python -m engine.paper stop --root E:\CONFLUENCE-DATA --session ID`. Verify the monitor acknowledged the stop. If unavailable, use recovery and inspect unresolved exposure. Obtain the JSON report with `python -m engine.paper report --root E:\CONFLUENCE-DATA --session ID`.

For offline review only, `python -m engine.paper review --root E:\CONFLUENCE-DATA --session ID --trade N` registers an exposed proposal. Only after scoped approval, pass its exact digest via `--approve DIGEST`. Default review limits are `--cores 1 --memory 2048` in MiB. No autonomous retry is permitted.

## Verification

Use `python -m pytest`. To include the two operator-private regression and replay fixtures set `$env:CF_PRIVATE_FIXTURES='E:\CONFLUENCE-DATA'` first. CI uses only synthetic fixtures. In web run `php artisan test`, `npx tsc --noEmit` and `npm run build`. Never upload probes, transcripts, local ledgers, grants or journals.
