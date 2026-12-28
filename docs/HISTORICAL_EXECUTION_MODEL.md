# Historical execution model

The protected path uses `backtesting.protective.run_protected` with explicit completed M15 bars, a frozen policy and a reconciled XAUUSD contract. There is no dataset loader, broker interface, experiment scheduler or inference in this path. The offline caller must supply verified provenance. A bar defaults to unverified. Its open epoch must align to M15 and the receipt must be at or after completion within the allowed age. Bad data halts the session. Missing intervals cancel pending orders, close existing exposure at the first available open and reset indicator history.

## Processing order

1. Establish the day and week anchors before the new open. Resolve an existing stop or target already crossed at the open. A stop fills at the worse of the opening liquidation price and the stop. A favorable gap fills at the target. Apply adverse exit slippage in both cases.
2. Process any queued exit, then check risk and reprice a fresh pending entry at this open. Buy at ask plus slippage. Sell at bid less slippage. A reversal closes the old position before sizing its replacement. No entry uses the new bar's high, low or close.
3. Test the active barriers against this bar's liquidation-side range, including on the entry bar. Bid OHLC applies to longs. Add the bar spread for shorts. If both barriers are possible after the open, the stop wins. Record ambiguous intrabar execution at the bar end as the time the outcome became knowable.
4. Mark any survivor at the close. Apply risk limits and close at the last eligible mark at the declared sample end or expiry. Missing or stale evidence leaves unresolved positions uncertain.
5. Update the completed indicators. The ATR trail uses the closing liquidation price and can tighten only. The new stop applies from the following open. The structural exit queues a long close below the preceding ten completed lows or a short close above the preceding ten completed highs. The current bar is excluded from those levels. The 16-bar timeout counts the entry bar and queues an exit for the next open. Structure precedes timeout, then reversal. A fresh opposite cross may queue a replacement subject to direction and risk limits.

The initial protective stop is a fixed price, a fixed distance, a completed structure level or ATR(14) times a multiplier. The default ATR multiplier is 2.5. Targets are optional at 1, 1.5, 2 or 3 times initial stop distance. Positive recorded spread points convert using the instrument point. Zero points use a flagged 25-point fallback. A bar's spread is a constant simulation assumption. Reject negative spread and invalid units. The fill ledger charges spread once, adverse slippage on both sides and round-trip fees. The conservative sizing reserve includes additional friction even where the entry already embeds costs.

The journal retains initial and active stops, effective times, planned loss, gross and net reward-to-risk, modeled barrier R and realized net divided by initial planned loss. Realized losses can exceed the budget. Drawdown and excursion use observed marks and modeled fills. OHLC cannot reveal the true intrabar equity path.

The original simulator remains available for exact legacy regression. The protected path does not call its risk-fraction sizing function. See the [strategy comparison](STRATEGY_PARITY.md) and [risk policy](RISK_MANAGEMENT_POLICY.md).
