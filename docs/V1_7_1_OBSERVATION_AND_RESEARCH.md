# V1.7.1 observation and training preparation

**INTERNAL PAPER TRADING ONLY**
**REAL AND DEMO BROKER ORDERS DISABLED**

## Observation

Use an explicit path to the installed terminal when automatic discovery fails. The separately authorized observation command accepts `--terminal-path` with an absolute path to terminal64.exe. Each launch gets a new ID. See [the operator runbook](SESSION_OPERATOR_RUNBOOK.md) for manual approval and shutdown. The observer uses one-second snapshots with incomplete tick coverage. Position 1 is the first completed bar. Each minute refresh keeps up to 80 source bars on each of M1, M5, M15, H1 and H4. A gap may indicate a closure, a maintenance interval or missing data.

The UTC deadline and the elapsed monotonic limit both apply. Disconnect, interruption, a stop request, insufficient storage or expiry ends collection. SQLite commits raw receipts with state. The session checks a 256 MiB receipt cap and 128 MiB free-space floor. The report in the local reports directory includes time, unique quote counts, quarantine, spread statistics, polling delays, resource use and stored bytes. Repeated bar warnings count affected polls. A single closure can appear across many polls. A bounded diagnostic can sample up to 256 ticks from three seconds before the last source tick. This is a separate read-only diagnostic. No backfilling occurs.

## Clock policy

`mt5-utc-v1` stores the source epoch in milliseconds, its UTC rendering, local receipt UTC, monotonic nanoseconds, observed polling latency, method, evidence and uncertainty. A null normalized timestamp and null uncertainty indicate unresolved evidence. The definitive event time requires independent synchronization and a verified source convention. Do not infer a constant offset from the difference between two clocks. The local timezone is for display only. UTC and Philippine time use explicit timezone-aware conversion.

MetaQuotes describes UTC inputs and tick and bar-open epochs in the Python API. Position zero is the current bar. The MQL5 server-time APIs describe the last quote and an estimate calculated by the terminal. These descriptions alone cannot establish a particular account's offset or historical daylight-saving schedule. Local clock health is distinct from service status. [Tick history](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksfrom_py) · [Bar ranges](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py) · [Bar indexing](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py) · [Server time](https://www.mql5.com/en/docs/dateandtime/timecurrent) · [Terminal estimate](https://www.mql5.com/en/docs/dateandtime/timetradeserver) · [Windows Time](https://learn.microsoft.com/en-us/windows-server/networking/windows-time-service/windows-time-service-tools-and-settings)

Historical acquisition converted source seconds directly to UTC. Archive hashes and index equality establish reproducibility in source time. Treat absolute session timing, daily boundaries, financing at 21:00 UTC, cross-timeframe joins, exposure cutoffs and evidence availability as conditional on source-clock integrity. If a correction is independently established, register a new immutable child archive with parent checksum, effective intervals, mapping method, corroborating observations and uncertainty. Recalculate partitions, exposures and memory eligibility before separately authorized reevaluation. Preserve original results.

## Historical preparation

`python -m agents.training_plan <absolute-root>` runs an offline audit under the historical lock with one core and a 2,048 MiB process ceiling on Windows. It checks raw and processed hashes, the timestamp index and exposure registry, and reads only training price rows for the quality audit. The exclusive cutoff is 2026-09-28T00:00:00Z. The split uses row counts after applying the cutoff filter. A full-archive split would include known prior exposure. The last 20% stays locked.

The four-task audit uses exact instrument and timeframe, verified in-sample evidence and a strict training boundary. An empty treatment blocks the matched pilot. The audit and proposed study are local files under `experiments/training_plans`. No production evaluations are part of preparation.

The proposed XAUUSD M15 v2 study uses the 36 configurations in the [matched plan](V1_6_2_LEARNING_EFFECTIVENESS_PLAN.md), adding 2R take-profit variants to all 27 ATR-stop configurations. Each original configuration precedes its target variant. The budget is 63 training evaluations, one passive long benchmark and one 1.5× cost stress on the training winner, at most 65 evaluations. The simulator uses USD 10,000 initial equity, fixed 0.02 lots, recorded spread with 25-point fallback, five points slippage per side, USD 7 round-trip commission per lot, no financing, next-bar open, stop-first ambiguity, seed 42 and 30% drawdown halt. This historical proxy has different sizing and execution from the draft forward account.

Require at least 30 trades and drawdown below 20%. Select highest training excess USD vs passive long, ties by grid order. No eligible candidate is inconclusive. A winner with nonpositive benchmark excess or stressed net falsifies the hypothesis. Positive results support further research only. Validation, holdout and external inference budgets are zero. Run `python -m agents.training_study --root <absolute-root> --approve <full-plan-digest>` only after explicit approval. Recheck all fingerprints. A start marker prevents a repeat even after interruption. Each evaluation has a trial record.

A separate memory finalization requires a completed, integrity-checked study and an independently reviewed clock verification record bound to the exact archive and training hash. The evidence records failure classifications, provenance, actual training bounds and the date the result became available. Retrospective evidence cannot be cited at earlier decision timestamps. No synthetic transcript or forward observation enters this path. A memory entry never promotes a strategy.

## Offline event review

The replay event gate supports approved signals, material regime changes, closed trades, suspected execution defects, hypothesis reviews and checkpoints. Only the signal route derives an event from a fresh deterministic crossover. The other five categories accept explicit verified replay events. Each requires a scope-bound mock grant, a fresh ordered five-role transcript and matching references. A claim persists even after a malformed transcript. The configured interval and duplicate key block repeated dispatch. Each role has a 2,400-token cap. A veto blocks entry. All five must support a signal, followed by deterministic sizing, risk and subsequent-quote checks. Mock records have zero real requests.

Real provider dispatch requires the existing single-job grant, an active worker reservation, a matching running job and matching configuration and data fingerprints. Manual inference and unscoped connection checks are blocked. The worker enforces one concurrent execution, up to five requests and 12,000 tokens per cycle, daily limits of 50 requests and 60,000 tokens, and zero retries. No live event inference is enabled.

## Proposed next entry experiment

The draft is a new USD 10,000 virtual account. Custom balances remain available. Use MA 20/60 on completed M15, H1/H4 context, ATR(14) × 2.5, gross 2R, no partials, trailing or break-even changes, and no inference. Risk is 0.50% of marked equity, capped at 1% per trade and in aggregate. The day, week and session loss limits are 2%, 4% and 5%. Halt after three consecutive losses. One position, five entries, four hours. Stress above 1% needs separate authorization. No loss recovery sizing.

Freeze the exact configuration before any future approved session. Evaluate quality, missed events, risk breaches, execution costs, equity drawdown and net results vs cash. A halt or uncertain fill requires review. Zero trades is a valid observation. A single session cannot establish profitability. Entry approval remains blocked pending verified time and session fees, sufficient tick coverage, matching M15 evidence, risk feasibility and a separately approved strategy.
