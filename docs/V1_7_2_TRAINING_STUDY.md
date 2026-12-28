# V1.7.2 historical study and clock investigation

**INTERNAL PAPER TRADING ONLY**
**REAL AND DEMO BROKER ORDERS DISABLED**

## Study scope

The local study accepts the full approved manifest digest. The worker checks dataset identity, raw and processed checksums, training fingerprint, registry fingerprint, exclusive cutoff and locked partitions. Only training price rows enter the simulator. The chronological index determines boundaries. The study uses a single core and 2,048 MiB ceiling on Windows. The existing start marker and trial history prevent duplicate execution.

The grid contains MA 20/60, breakout 20/10 and RSI 14/30/70/50, each in three directions. Each direction has a no-stop baseline, three ATR(14) stops and three corresponding 2R variants. A single passive-long benchmark and at most one 1.5× cost rerun bring the cap to 65. Candidate IDs are zero-based. At least 30 trades and drawdown strictly below 20% are required. Rank by training excess USD with earlier IDs winning ties. A nonpositive excess or stressed net falsifies the hypothesis. The study has zero validation, holdout and inference allocations.

The simulator uses USD 10,000, fixed 0.02 lots, recorded spread with 25 points as fallback, 5 points adverse slippage per side and USD 7 commission per lot round trip. It uses next-bar opens, stop-first ambiguity, no financing and a 30% drawdown halt. Costs are modeled assumptions. The report sums gross bid-reference P&L, spread, slippage, commissions and directional net results from the same fills. Average duration is measured in M15 bars. Calmar uses geometric annualized return over the stored span divided by maximum drawdown. Undefined ratios remain empty.

Each successful evaluation has a local checkpoint. The worker freezes selection before stress, seals the outcome, and records a provisional finding with actual availability. The Paper Terminal displays the sealed study and sortable training metrics. All data and outcome files belong outside Git. The study is exploratory. Related configurations share observations, and selection inflates the apparent quality of the best score. No significance or independent profitability claim follows.

## Offline evidence

Only a completed, digest-checked study can produce compact retrospective packets for the five mock roles. They receive aggregate metrics and an evidence reference after the recorded availability time. No raw prices, future data or protected evidence enter a packet. The mock workflow rejects study evidence as a signal and retains deterministic risk authority. Any adaptive memory admission requires independent clock verification and the existing eligibility controls.

For an unstopped parent the proposed dynamic comparison has 12 arms, covering USD 1,000, 5,000 and 10,000 with 0.02 fixed lots or 0.25%, 0.50% and 1% equity sizing. ATR(14) × 2.5 is a proposed sizing reference only. It cannot cap loss. The parent retains its original signal exits. The proposals require verified volume and clock data, a safe sizing engine with step flooring and zero subminimum trades, shared daily 2%, weekly 4%, peak 5%, aggregate 1% and three-loss limits, and separate authorization. The legacy risk-fraction sizing path does not meet these requirements.

A separate seven-arm exit proposal uses 2.5× ATR initial stops. Fixed targets of 1, 1.5, 2 and 3R are supported in the historical simulator. A 2.5× ATR trail, 16-bar timeout and prior-ten-low structure exit are proposals only. Both study proposals remain disabled. The replay crossover needs 60 completed bars for its first valid mean and a further bar to detect a crossing. A missing interval resets this warmup. The historical MA strategy uses a target position state, so equivalence to the forward crossover needs testing.

## Clock recovery instructions

1. Record the local time, timezone and Windows Time status with `Get-TimeZone`, `Get-Service W32Time` and `w32tm /query /status`. Check `w32tm /query /source` and `w32tm /query /peers` in an elevated terminal if access is denied. Retain the diagnostics and the original reports.
2. Check the approved time source with `w32tm /stripchart /computer:time.windows.com /dataonly /samples:5` or use the configured organization time server. A timeout requires checking DNS and UDP 123 reachability with the network administrator. The strip chart and Windows Time client use different source ports.
3. Only with explicit operator authorization for synchronization, use **Settings → Time & language → Date & time → Sync now** or run `w32tm /resync /rediscover` in an elevated terminal. Follow the configured domain policy. Do not set an estimated offset or change the timezone to align a quote.
4. Repeat the status and offset checks. Confirm a named time source, a recent successful sync, a synchronized leap indicator and a stable independent offset. HTTP dates have coarse resolution and variable latency. A synchronized PC alone cannot establish the broker's timestamp convention. [Windows Time commands](https://learn.microsoft.com/en-us/windows-server/networking/windows-time-service/windows-time-service-tools-and-settings)
5. Obtain the actual broker's session calendar, source epoch convention and seasonal offset intervals. A separately authorized diagnostic must compare independent event timestamps to raw source epochs and local UTC receipts. Keep unresolved observations quarantined. [MT5 range semantics](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py) · [Server time](https://www.mql5.com/en/docs/dateandtime/timecurrent)

For cross-timeframe joins use completed intervals and their availability timestamps. Test aggregation of lower-timeframe OHLC and tick counts inside each H4 interval. A valid aggregate can begin before the first lower-timeframe open. The stored clock convention qualifies calendar-year returns, daily and weekly limits, financing rollover, exposure cutoff and memory eligibility. A verified correction requires a new immutable child archive with parent hash, effective time ranges, provenance, uncertainty and a fresh exposure audit.

## Verification

The full offline suite runs with `python -m pytest`. For an operator-private run with production evaluation prohibited, set `CF_PRIVATE_FIXTURES` to the local root and `CF_ARCHIVED_REGRESSIONS=1`. This checks the exact archived H1 configurations, metrics and fill totals without rerunning production validation. Synthetic fixtures exercise the simulator and scope controls. The standard private replay mode remains available under separate authorization.
