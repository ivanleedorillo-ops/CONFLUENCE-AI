# Paper execution and accounting

The measured-session proposal is observation only. These entry rules apply to replay.

- The quote replay template is `ma20-60-v1`. A fresh M15 close must cross the previous 20 and 60 bar averages. Missing intervals reset warmup. H1 and H4 are context only. No high, low or close from an unfinished bar enters the features.
- A signal can create one pending entry after policy checks. The first eligible subsequent quote within 10 seconds is repriced and resized. A stale, missed, abnormal or interrupted entry cannot be recreated later.
- Buy at ask plus slippage and sell at bid less slippage. Long liquidation uses bid and short liquidation uses ask. Carry full modeled round-trip costs in unrealized marks. Actual fills already embed spread and slippage, so subtract only cash fees from fill P&L. Gross is the reference result before these frictions.
- Use fixed distance, causal Wilder ATR(14) times the declared multiplier, or the last completed low/high for the initial stop. Use a fixed 1, 1.5, 2 or 3R target or the opposing structure level. Long requires stop < entry < target and short requires target < entry < stop. Reject invalid relationships. Optional partial halves at 1R, ATR trailing can only tighten, and the time limit exits at an observed price.
- Gross R:R uses nominal distances. Conservative net R:R deducts the friction reserve from reward and adds it to loss. Realized R uses actual net divided by initial planned loss on the rounded size. A gap through a stop uses the worse quote. Favorable gaps are capped at the target. For historical liquidation-side OHLC with both barriers reached, the stop wins. OHLC cannot reconstruct missing live ticks.

The cash benchmark is starting virtual equity with zero yield. Profit factor and averages are undefined without the required observations. Each report keeps its own version, equity curve and downside events. No single outcome establishes a repeatable edge.

## Protected bar replay

The separate `ma20-60-protected-v2` version consumes verified completed M15 bars through the journal. It shares historical rules for sizing, signal timing, fills, stops and exits. The receipt includes the input bar, decision, rejections and halt status. A repeated identical bar creates no second fill. A conflicting timestamp or stale receipt interrupts the session. Recovery retains position uncertainty until reconciliation. An emergency stop is durable.

See [historical execution](HISTORICAL_EXECUTION_MODEL.md) and [parity](STRATEGY_PARITY.md). The production observer remains read-only with zero entry capacity. There is no forward activation path in this version.
