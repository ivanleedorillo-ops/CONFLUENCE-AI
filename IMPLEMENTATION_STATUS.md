# Implementation status

## V1.8 — MT5 Integrated Adaptive Trading Laboratory

**Status:** All offline architecture, MQL5 bridge, MariaDB schema, Laravel APIs, Live MT5 Control Center UI, PowerShell runtime supervisor scripts, and automated offline + mock-broker integration tests are **Implemented and Verified**. **Zero live demo orders submitted; native demo smoke test remains Pending Authorization & Blocked on Windows/broker clock verification.**

| Capability | Verification State | Notes |
|---|---|---|
| Operating mode state machine (`HISTORICAL_RESEARCH`, `PAPER_SIMULATION`, `MT5_OBSERVATION`, `MT5_SHADOW`, `MT5_DEMO`, `REAL_ACCOUNT_READ_ONLY`) | Offline & Integration verified | Defaults to non-executing; UI mode alone cannot authorize execution |
| Native MQL5 bridge (`mql5/ConfluenceAI_ExecutionBridge.mq5`) | Implemented & MetaEditor64 compiled (`0 errors, 0 warnings`, `84,934 B` `.ex5`) | Zero DLL imports, RFC 2104 HMAC-SHA256 local file IPC, EA-side `ACCOUNT_TRADE_MODE_DEMO` re-check |
| Account isolation, switching & equity allocation (`engine/execution/account.py`) | Offline & Integration verified | Official `ACCOUNT_TRADE_MODE` enum only, masked logins, allocation cap independent of demo balance |
| Human MT5 intervention & trade ownership (`engine/execution/intervention.py`) | Offline & Integration verified | Durable ownership registry, hedging/netting collision guard, manual takeover precedence, 9-class exit taxonomy |
| Production deterministic Risk Gate (`engine/execution/risk_gate.py`) | Offline & Integration verified | Broker-specific specs, strict volume-step flooring, margin check, entry vs. cost-adjusted breakeven, prohibited behaviors rejected |
| XAUUSD MTF intelligence & 10-point Clock Integrity Gate (`engine/execution/market_intelligence.py`) | Offline verified | Preserves 2,721 quarantined samples & `7,201.656s` median lead; keeps demo execution blocked until clock verified |
| Complete Trade Journal, 13-category failure taxonomy & 5-agent post-trade review (`engine/execution/journal.py`, `agents/post_trade_agents.py`) | Offline & Integration verified | Anti-overreaction guard, separated performance buckets, zero LLM broker access |
| Dual-Engine coordinator, 8-stage Strategy Lifecycle, V1.6.2 & V1.7.3 integration (`engine/execution/dual_engine.py`, `agents/strategy_lifecycle.py`, `agents/v162_orchestrator.py`, `agents/v173_runner.py`) | Offline & Integration verified | Frozen Engine A strategy immutable to Engine B; V1.6.2 & V1.7.3 production runs remain gated `awaiting_authorization` |
| 15 V1.8 MariaDB tables, Eloquent models, Laravel loopback APIs & 13-tab Live MT5 Control Center UI | Migration, PHPUnit, TypeScript, Vite & Headless Chrome verified | Zero fake chart candles or fake agent timers; non-loopback requests return 403 |
| Local Windows supervisor scripts (`scripts/*.ps1`) | Implemented & read-only check verified | Auto-startup disabled by default |
| First controlled single-intent native demo smoke test (Phase 18) | **Pending authorization / Blocked on clock gate** | Never executed automatically during software implementation |

[MT5 integration](docs/MT5_INTEGRATION.md) · [Demo runbook](docs/DEMO_EXECUTION_RUNBOOK.md) · [Risk management](docs/RISK_MANAGEMENT.md) · [Manual intervention](docs/MANUAL_INTERVENTION.md) · [Local operation](docs/LOCAL_OPERATION_GUIDE.md)

## V1.7.3

The protected historical and journaled paper paths share the deterministic risk engine and completed-bar transition. Synthetic checks cover long and short execution, loss limits, gap stops, exits and restart recovery. Both dashboards show a synthetic preview and frozen proposals. The original study remains falsified and provisional. Production execution awaits clock verification, contract confirmation, a fresh exposure audit and separate operator authorization.

[Risk policy](docs/RISK_MANAGEMENT_POLICY.md) · [Execution](docs/HISTORICAL_EXECUTION_MODEL.md) · [Parity](docs/STRATEGY_PARITY.md) · [Registry](docs/EXPERIMENT_REGISTRY.md) · [Clock recovery](docs/CLOCK_RECOVERY_RUNBOOK.md)

## V1.7.2

The historical study now records fill-reconciled metrics, trial accounting, immutable selection and provisional evidence. The Paper Terminal includes a sortable candidate comparison. Clock verification and independent strategy evidence remain open. See [study and clock instructions](docs/V1_7_2_TRAINING_STUDY.md).

## V1.7.1

The read-only observer records source and receipt clocks, quarantines unresolved observations, tracks sampling reliability and produces a local report. Exact training preparation and a five-agent mock event workflow are available offline. The USD 10,000 entry draft is blocked pending verified timestamps, fees, evidence and approval. The current release adds 33 Python tests to the previous baseline. See [observation and research](docs/V1_7_1_OBSERVATION_AND_RESEARCH.md).

## V1.6.2 and V1.7 experimental preview

**Offline verified. Live entries disabled. Observation and inference require separate approvals.**

| Area | Verified scope | Gate or limitation |
|---|---|---|
| [Matched validation](docs/V1_6_2_LEARNING_EFFECTIVENESS_PLAN.md) | Frozen snapshots, A/B/C training parity, typed transcript scoring, selection barrier, paired endpoint and secondary metrics | All proposed tasks memory-empty. No external experiment or uplift claim. |
| [Paper account](docs/V1_7_LIVE_PAPER_TRADING_ARCHITECTURE.md) | Local replay, conservative risk and exit accounting, stop inbox, session reports, SQLite recovery | Only observation can use MT5. Broker execution permanently excluded. |
| [Learning](docs/POST_TRADE_LEARNING.md) | Isolated stop-distance proxy, manual approval, candidate lineage and separate finding stream | No automated strategy promotion or admission of forward evidence into historical training. |
| [Recovery](docs/LOCAL_AUTOMATION_AND_RECOVERY.md) | Transaction rollback, interruption review, disabled logon task integration | No automatic resumption or invented downtime prices. |
| [Operator console](docs/SESSION_OPERATOR_RUNBOOK.md) | Local dashboard, status polling, indicators, risk preview, position views and emergency stop | No forward entry candidate. Verify clock, data quality and session costs before revisiting. |

Local verification covered 161 Python tests including two private fixtures, 40 Laravel tests, TypeScript, Vite, a clean dependency installation, synthetic demo and loopback browser smoke tests. The checks do not establish independent profitability. No first session or external pilot was executed.

See [risk limits](docs/RISK_MANAGEMENT_POLICY.md), [execution semantics](docs/PAPER_EXECUTION_MODEL.md) and the [earlier release history](docs/IMPLEMENTATION_STATUS.md).
