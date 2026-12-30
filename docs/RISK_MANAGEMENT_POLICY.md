# Virtual risk policy

All money is simulated. The next entry draft uses USD 10,000 and 0.50% of current marked equity. Zero disables entries. Ordinary risk and aggregate limits cannot exceed 1% each. A separate stress configuration permits up to 5% per trade, still subject to every other limit. No sizing increase follows a loss.

| Default limit | Effect |
|---|---|
| Daily 2% | Last marked equity before 00:00 UTC anchors the new day. |
| Weekly 4% | Last marked equity before Monday 00:00 UTC anchors the new ISO week. |
| Session 5% | Peak marked equity to current marked equity, never reset by restart. |
| Three consecutive losses | Halt until reviewed. No automatic cooldown expiry. |
| One open position, five entries, four hours | Cap new admissions and liquidate at expiry on an eligible quote. |

A halt cancels pending entries and closes on the eligible liquidation side. A disconnect preserves the position as uncertain. Stops may be exceeded by gaps, costs or unmonitored intervals. A halt is terminal for that session. Recovery cannot clear it.

## Sizing

1. Reconcile positive contract size × tick size × quote-to-account conversion with account-currency tick value. Require USD profit currency, valid lot bounds and step, stop distance, explicit fees and adverse slippage. Non-USD fixture accounts need an explicit conversion. Automatic FX conversion is unavailable.
2. Reserve price distance × cash per price unit plus current spread, two slippages, round-trip commission and additional costs per lot. Reserve open risk including favorable marks that could be lost before reaching stops.
3. Cap equity × risk / 100 by remaining aggregate, daily, weekly and peak-loss headroom. Divide by loss per lot, cap at maximum volume, then floor to a decimal volume step.
4. Reject zero or subminimum size as `NO_TRADE_INSUFFICIENT_RISK_BUDGET`. Recheck on the subsequent fill quote. Invalid levels, costs consuming the target and impossible partial volumes also block admission.

For example, a synthetic USD 1,000 account has a USD 5 budget. With USD 237 modeled loss per lot and a 0.01 step it permits 0.02 lots, or USD 4.74 planned loss. A USD 100 account under identical assumptions permits none. The observation preset uses a USD 1,000 reference and fixes risk and entries to zero.

## V1.7.3 protected sizing

The shared `engine.paper.risk.size` function uses marked equity, positive virtual balance, available risk headroom, existing open risk, a verified contract, prices and a protective stop. The contract reconciles conversion, tick size and tick value. A rejected decision carries an explicit reason. Zero risk permits observation only. An explicit stress classification is required above 1%. The protected version permits one position and supports any positive initial balance, including USD 100, 500, 1,000, 2,000, 5,000 and 10,000.

Use the actual fill-to-stop distance times cash per price unit plus the friction reserve. The budget is the smallest of the per-trade amount, free headroom and the aggregate limit less open risk. Floor the number of complete volume steps with decimal arithmetic. Cap by the maximum volume and reject any result below the minimum. A fixed protected request must fit in full. Missing stops, invalid specifications, stale evidence or a risk halt block admission. No martingale, recovery sizing, automatic increase, removal of mandatory stops or stop widening is permitted.

A legacy fixed-lot trade has no percentage-risk classification. Volatility sizing without a stop uses ATR to scale a position and cannot bound the loss. Only percentage sizing with an actual stop is classified as planned stop-based percentage risk. The fixed protected control retains fixed volume with a risk ceiling. The conservative budget is an estimate. Gaps, slippage and execution uncertainty can produce larger losses.

The protected replay measures remaining risk from the liquidation mark to the active stop. All positions carry mark-to-market costs. A risk halt is terminal and persists with the loss streak, equity anchors and peak. The UTC day and ISO week reset only for verified replay. A new session needs a new freeze. Unverified observations never trigger calendar resets. The dashboard illustration uses a fresh synthetic account and cannot submit an order.

## V2.0.0-rc3 Versioned Research Risk Policy (`research-risk-v3` & `research-lifecycle-v3`)

Preserving legacy `ma20-60-protected-v2` untouched for Operation 05 archive parity, `engine/research/risk_accounting.py` introduces `research-risk-v3` with five distinct, auditable measurements:

1. **Initial Planned Risk (`initial_planned_risk_usd`):** Immutable entry-time expected loss to initial stop plus conservative modeled execution costs.
2. **Remaining Entry-Relative Capital Risk (`remaining_entry_relative_risk_usd`):** Remaining capital at risk relative to entry price on remaining volume (drops to `$0.00` once stop moves to break-even or into profit; increases if stop widens). Governs aggregate entry admission alongside pending and uncertain reservations so favorable price moves never trigger false aggregate entry-risk halts.
3. **Current Mark-to-Stop Exposure (`current_mark_to_stop_exposure_usd`):** Current marked equity at risk to the protective stop (observed transparently; optional explicit profit-protection cap supported).
4. **Unrealized Profit Giveback (`unrealized_profit_giveback_usd`):** Portion of positive unrealized gains surrendered before hitting stop.
5. **Mandatory Safety Violations:** Stop-loss removal (`CRITICAL_STOP_LOSS_REMOVED`), stop widening exceeding aggregate cap (`UNAUTHORIZED_STOP_WIDENING_EXCEEDS_AGGREGATE_RISK`), invalid contracts, and drawdown breaches remain fail-closed.

Under `research-lifecycle-v3` (`engine/research/lifecycle.py`), 3 consecutive losses trigger a temporary 30-minute simulated-time `COOLDOWN` (`NO_TRADE_COOLDOWN_ACTIVE`, never wall-clock time), while `DRAWDOWN_HALTED`, `EMERGENCY_HALTED`, and `DATA_QUARANTINED` remain permanent halts across restarts. Live demo execution risk ceilings in `engine/execution/risk_gate.py` remain unchanged and independent.

Under `V2.0.0-rc4`, external NVIDIA research budgets enforce dual per-category and aggregate ceilings (`1` catalog discovery + `5` chat-completion inference = `6` HTTP calls, `<= 12,000` aggregate tokens, `max_concurrency = 1`, `automatic_retries = 0`, `900s` TTL per single-job V2 grant; `25` HTTP / `25` inference / `50,000` tokens per UTC day) with zero broker execution authority (`DENIED`). Opt-in overnight financing sensitivity (`financing-policy-v1`) is labeled strictly as a conservative diagnostic rather than broker-verified historical carry.
