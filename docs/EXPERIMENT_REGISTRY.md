# V1.7.3 experiment registry

The local `agents.protective_plans.prepare` function verifies a sealed study and writes three immutable proposals under the local training-plan proposal directory. Each filename is the SHA-256 of its canonical JSON. The original proposals, trial records, candidate configurations and falsified study remain historical evidence. A proposal records the parent configuration hash, study and outcome digests, source and training hashes, availability, exact arm configurations and separate fingerprints. Creating a proposal consumes zero trials.

| Study | Controls and mutations | Proposed evaluations |
|---|---|---:|
| A | Within each of USD 1,000, 5,000 and 10,000 compare 0.02 fixed with 0.25%, 0.50% and 1% marked-equity sizing | 12 |
| B | Original unstopped fixed parent and the same legacy configuration with a 2.5× ATR initial stop | 2 |
| C | Fixed 1, 1.5, 2 and 3R targets, 2.5× ATR trail, 16 bars or prior-ten-bar structure | 7 |

A and C use protected M15 long-only MA 20/60 crossovers, ATR(14) × 2.5 initial stops, next-open execution and one position. A uses reversal and protection only. C uses USD 10,000 and fixed 0.02 lots. Fixed arms reject orders above the 1% ceiling. All protected arms use 1% aggregate, 2% daily, 4% weekly, 5% peak and three consecutive losses. The training length is the entry ceiling. The replay duration ceiling is ten years with explicit termination at the frozen sample end. Proposed terms include USD 100 per price unit per lot, 0.01 steps and minimum, 1 lot maximum, recorded spread or 25 points, five points adverse slippage per side, USD 7 round turn and a 0.50 entry spread ceiling. These assumptions require verification before use.

B preserves the legacy target state, 0.02 lots, USD 10,000, original cost model and 30% drawdown halt. Only the initial ATR stop changes. This isolates the stop under historical rules. Its fixed size has no percentage-risk claim. A and C investigate a different strategy version.

## Selection and falsification

Require complete comparisons, at least 30 closed trades per arm and drawdown below 20%. Otherwise classify the comparison as inconclusive. Use the following rules for adequate samples.

- A requires an improvement within every balance stratum. A qualifying dynamic arm must beat the fixed control on net and stressed net with no greater drawdown. Never pool the balances.
- B requires strictly lower drawdown than the concurrent parent with positive net and positive stressed net.
- C requires higher net and lower drawdown than full passive long with positive stressed net.
- Rank qualifying alternatives by return divided by drawdown, then net and frozen order. A zero drawdown leaves the ratio undefined. Failure to meet the registered condition falsifies that hypothesis.

The total ceiling is 21 proposed evaluations. No retries, extra benchmark runs, stress reruns, validation, holdout, external requests or promotion. Each proposal needs its own explicit approval and ledger reservation after clock, cost and exposure checks. A changed source or policy requires a new manifest.

## Benchmarks

Use zero-yield cash, the archived passive long and the original fixed parent on the identical training window. Exposure-scaled passive net equals passive net times the strategy's fraction of occupied bars. It is an analytical comparison with paired exposure, without matching entry times or simulating a second portfolio. Show the exposure gap and raw excess alongside it. Compare risk directly only with comparable stop protection and budgets. The original unstopped reference cannot support a matched stop-risk claim.

Report net, return, peak drawdown, return divided by drawdown, costs, turnover, trades per thousand sample bars, exposure, capital utilization and realized R when defined. Exposure counts a bar with any active position, including entry and intrabar exit. Capital utilization uses entry notional weighted by occupied bars divided by initial equity times sample length. Sensitivity deducts another half of recorded costs from net with unchanged fills. It does not simulate different admissions. These proposals are retrospective and retain training-only status.
