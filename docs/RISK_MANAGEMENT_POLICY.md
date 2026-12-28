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
