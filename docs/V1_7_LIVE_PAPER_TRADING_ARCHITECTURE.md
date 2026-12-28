# V1.7 local paper laboratory

**INTERNAL PAPER TRADING ONLY**
**REAL AND DEMO BROKER ORDERS DISABLED**

## Implemented boundary

The only runtime import of MetaTrader5 lives in the allowlisted read-only adapter. The paper package has no broker execution or external inference client. It accepts local replay events. The terminal sampler accepts only the observation source. Account creation refuses all forward entry strategies. No runtime agent can promote a candidate or submit orders. Static tests inspect Python imports and forbidden calls and dynamically challenge the adapter allowlist. These checks apply to this source tree. They cannot constrain another program on the PC.

| Component | Responsibility |
|---|---|
| `engine.paper.feed` | Exact XAUUSD or unique prefix/suffix discovery. Terminal connectivity, specifications, sampled bid/ask, raw milliseconds and receipt UTC. Position 1 onwards for 80 source bars per timeframe. |
| `engine.paper.account` | M15 completed bars, bounded 20/60 means, incremental ATR, pending signals, fill and exit checks, loss limits and immutable trade receipts. |
| `engine.paper.risk` | Frozen policy, contract consistency, conservative lot flooring and liquidation-side barriers. |
| `engine.paper.store` | Local forward SQLite WAL with a PID-verified writer lock, atomic event and state transitions, review queue and emergency stop inbox. |
| `engine.paper.research` | A separately invoked, limited historical process. Uses the historical worker lock and Parquet training slice. No automatic consumption. |
| Laravel and React | Loopback-only HTTP. Paper Terminal reads the bounded projection every two seconds and can post an idempotent stop request. No start, trading, grant or promotion endpoint. |

## Evidence and lifecycle

Diagnostic snapshots stay under `forward`. A stopped probe is a dated sample. A later session freezes actual UTC, source, strategy, execution rules, AI dependency, metrics, risk and account terms under a new ID. Earlier bars serve only as indicator warmup. Raw out-of-order, duplicate, stale or clock-skewed observations are flagged. Unverified source bars stay in a separate quarantine field. Never infer a timezone offset, opening schedule or missing trade path from a weekday. Read-only polling can miss ticks. Reconnect with a fresh diagnostic after interruption.

No historical holdout joins the journal. Historical training, exploratory validation, operational observations and future independent evaluation are distinct. Review marks operational data exposed. The independent process remains sealed and unimplemented for execution. A future study needs a separate untouched stream, pre-registration, isolated credentials and explicit evaluation authorization under [the prospective policy](PROSPECTIVE_COLLECTION_POLICY.md).

## Agent and resource boundaries

Historical market analysis, strategy specification, risk critique, backtest review and coordination remain in `agents.roles`. The forward engine accepts a structured decision only as a replay fixture. It verifies the completed-bar reference and side, then applies all deterministic gates. No-analysis, stale evidence or a veto cannot enter when AI is required. A blocked signal creates at most one review indication per configured interval. No backlog is dispatched. Monitoring and exits need no AI tokens.

The historical worker retains shared grants, daily reservations, unresolved charges and one external execution slot. The paper process uses its own lock and database. A manual post-trade investigation defaults to one core and 2,048 MiB under a Windows job limit. The core and memory switches apply to that process only. The legacy worker has its own controls. A separate process reduces contention without promising hard real-time deadlines.

## Remaining work

Only synthetic and historical replay are enabled for virtual entries. Tick-complete monitored execution, independent time calibration, verified session fees, a validated M15 strategy, an authorized event-driven five-agent provider workflow, automatic reconciliation from trusted downtime ticks, sealed evaluation execution and independent profitability remain unverified. The UI shows the latest chart and up to 600 equity events per selected session. Historical research widgets reflect the dashboard load and require a refresh for new worker results.
