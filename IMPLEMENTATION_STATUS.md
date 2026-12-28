# Implementation status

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
