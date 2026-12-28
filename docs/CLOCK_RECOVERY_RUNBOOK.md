# Market clock recovery

Run the local read-only diagnostic from the repository with the virtual environment's Python.

```powershell
python -m engine.paper.clock
python -m engine.paper.clock --compare
```

The first command reads the timezone, Windows Time service, synchronization source, last success, leap indicator and stratum. The second also requests three independent offsets from time.windows.com. Retain raw status locally, especially for localized output or a failed query. Missing values mean unknown. No command modifies the clock, starts the service, contacts MT5 or normalizes source epochs.

1. Check the named source, recent successful synchronization, leap indicator, stratum and independent offsets. An unsynchronized PC requires operator review. When the comparison times out, check DNS and UDP 123 availability with the network administrator. [Windows Time tools and settings](https://learn.microsoft.com/en-us/windows-server/networking/windows-time-service/windows-time-service-tools-and-settings)
2. Obtain separate authorization before synchronizing. Follow the machine's configured time policy. A permitted operator can use **Settings → Time & language → Date & time → Sync now**. Repeat the checks and preserve both reports. Do not apply an assumed two-hour correction or change the timezone.
3. Obtain the broker's timestamp convention, trading calendar and seasonal transitions. Under a separate read-only diagnostic approval, match raw epochs to independently timed events and local UTC receipts. Include monotonic timing, latency, uncertainty and valid date ranges. [MT5 timestamp semantics](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py)
4. Reconcile completed H4 intervals with lower-timeframe OHLC and tick volumes. The 508 midnight intervals matched lower-timeframe aggregates. This supports a session-boundary explanation. Absolute UTC mapping remains unresolved.
5. Preserve raw epochs, receipts, monotonic stamps and quarantine flags. Keep unresolved records out of signals, day and week resets, memory and research execution. A proven mapping requires a new immutable child archive, parent digest, validity ranges, uncertainty, provenance and fresh exposure review.

A synchronized workstation alone cannot resolve broker time. No observation or production evaluation is authorized by these instructions.

## V1.8 10-Point Clock-Integrity Gate Enforcement

In V1.8, `ClockIntegrityGate` (`engine/execution/market_intelligence.py`, CLI `python -m engine.cli v18-clock-check`) enforces all 10 clock and market-data preconditions before any `DemoSessionGrant` can be issued:

1. Windows Time (`W32Time`) running and synchronized (non-CMOS source, leap != 3).
2. Independent NTP comparison offsets within tolerance (`<= 1.0s`).
3. Broker timestamp convention independently verified.
4. Historical and live UTC mapping & source lead verified (`|lead| <= 2.0s`; arbitrary `-2h` subtraction is permanently prohibited).
5. Seasonal DST offset behavior documented and verified.
6. Completed-bar boundaries verified across M1/M5/M15/H1/H4.
7. Live quote freshness verified.
8. Spread and broker contract metadata verified.
9. Live feed connected with no stale gaps.
10. All 2,721 historical quarantined observation samples (`7,201.656s` median lead) preserved untouched (never silently released).

While any blocker remains open, the dashboard displays `FEED QUARANTINED` or `DISCONNECTED` and `POST /research/v18/session/control` with `request_demo_authorization` fails closed with HTTP `409`.
