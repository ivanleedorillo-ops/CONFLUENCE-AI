# CONFLUENCE AI — Development Roadmap

**Motto:** Imagine. Plan. Build.  
**Permanent V1.8 Invariant:** CONFLUENCE AI remains a locally operated adaptive research and simulation platform. **Real-money broker trading and autonomous source-code modification by AI agents are permanently prohibited.** Controlled native **demo** execution is permitted exclusively on an authoritatively verified MT5 demo account through the isolated V1.8 `DemoExecutionGateway` and `ConfluenceAI_ExecutionBridge.mq5` under an explicit account-bound, time-limited `DemoSessionGrant` after clock verification.

---

## Completed Milestones

- **V1.0 — Core Research MVP:** Laravel 13 + React 19 + Python 3.12 local research architecture, deterministic `next_bar_open` backtesting engine, read-only MT5 historical ingestion, baseline strategy templates.
- **V1.1 — Research Reliability & Visual Intelligence:** Independent quantitative audit, spread/slippage/commission verification, gap classification, interactive SVG equity/drawdown/trade-marker/cost/OOS charts.
- **V1.2 — Opt-In NVIDIA NIM & Five-Agent Experimentation Lab:** Server-side credential isolation, five-agent structured workflow, temporal anti-leakage research memory, disabled-by-default background worker.
- **V1.3 – V1.3.2 — Reliability Hardening & Deterministic Evidence Guard:** 120s timeouts, `finish_reason="length"` truncation guards, hard pre-call token budgets, parameter pinning, thinking-control validation, and centralized `DeterministicEvidenceGuard`.
- **V1.4 – V1.4.3C — Autonomous Research Safety Hardening:** Single-job fingerprint-locked external grants, atomic cross-process queue & heartbeat locks, crash-safe shared budget ledger, immediate post-revocation halt, financial-unit contradiction guards, scope-aware proposals, and append-only correction overlays.
- **V1.5 – V1.5.3 — Multi-Year Historical Market Library & Compact Evidence Protocol:** Multi-year Parquet library, cross-dataset overlap auditing, `chronological_pre_exposure_60_20_20` physical partition enforcement, `cep_v1.5.2` compact digests, adaptive cycle token budget planner, and multi-year `XAUUSD H1` validation (`completed_degraded`, 4/5 genuine NVIDIA).
- **V1.6 — Adaptive Research Intelligence & Open-Source Publication:** V1.5.3 integrity corrections, Adaptive Research Memory Engine, 2-axis Failure Recognition Engine, append-only Hypothesis Ledger, 10-factor Deterministic Prioritizer, Strategy Lineage DAG, immutable directional modes, causal ATR stop-loss foundation, benchmark-relative evaluation, Trial Registry + DSR/Holm diagnostics, versioned financing sensitivity architecture, Adaptive Research dashboard, portable installation, synthetic zero-credential demo mode, Apache-2.0 open-source governance, and GitHub Actions CI.

---

## Implemented previews

- V1.6.1 completed the exploratory four-arm gold study. The retrospective V1.6.2 correction withdraws the ATR promotion.
- V1.6.2 freezes matched training evidence and scores offline transcripts. The three proposed tasks currently have no eligible memory treatment.
- V1.7 provides the local paper replay engine, observation-only adapter, loopback dashboard and recovery tooling. See [implementation status](IMPLEMENTATION_STATUS.md).

- V1.7.1 provides clock diagnostics, read-only observation reports, scoped offline event review and an approval-bound training proposal. [V1.7.1 scope](docs/V1_7_1_OBSERVATION_AND_RESEARCH.md)

- V1.7.2 completed a falsified training study and retained provisional findings.
- V1.7.3 adds deterministic stop-based sizing, protected bar replay, synthetic parity checks and three disabled proposals. See the [experiment registry](docs/EXPERIMENT_REGISTRY.md).
- **V1.8 – V1.8.2 — MT5 Integrated Adaptive Trading Laboratory & Execution Hardening:** Implemented explicit 6-mode operating state machine, isolated `DemoExecutionGateway`, native compiled zero-DLL MQL5 bridge (`ConfluenceAI_ExecutionBridge.mq5`, v1.82, `161,552` bytes `.ex5`) with 21-field HMAC-SHA256 local file IPC, `ea_boot_id` stale-grant invalidation, single-instance EA mutex, pre-dispatch grant entry reservations, 5 distinct MT5 identifiers, async/out-of-order manual intervention detection, broker-spec deterministic Risk Gate, 10-point Clock Integrity Gate, append-only Trade Journal, Dual-Engine headless OS workers (`engine-a-run`, `engine-b-run`), 15 additive MariaDB tables, loopback-only Laravel APIs, and PowerShell tree-kill supervisor scripts.
- **V1.9.0 – V1.9.2 — Unified Intelligence Workspace, Operational Validation, Live Public Website, Clock Recovery, Winter Policy Production Validation & Secure Publication:** Harmonized the entire frontend with the Dorillo Portfolio design language (`-70.4%` initial JS across 14 lazy-loaded workspaces), completed the bounded 6-sample clock probe (`+7,199.807s` median) and `100.0%` exact M1–H4 bar aggregation audit, verified live GitHub Actions Pages deployment (`https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/`, SHA `5fe28a2`, `19/19` assets HTTP `200`, `0` console errors), independently verified Windows Time (`W32Time`) recovery (`AUTO_START`, `Leap 0`, `Stratum 5`, reconciled `87` attempted / `85` valid multi-source NTP `<= 0.237s`), verified operator-owned MT5 continuity & process lifecycle, completed both the 15-minute shadow validation (`905.2s`) and the locally authorized 15-minute production winter-only clock normalization validation (`907.24s`, `10/10` clock checks, `9/9` pre-grant gates passing, `summer_utc_plus_3_empirically_verified = False`, `2,721` historical quarantined samples untouched, `0` orders), enforced contract vs. spread separation, non-double-counted risk sizing, fail-closed unknown execution costs, halt-first cleanup ordering, explicit `0.25%` planned-risk cap, and post-trade infrastructure-test isolation (`native_demo_infrastructure_test`), and published sanitized fast-forward V1.9.2 commits to `origin/main`.

## Outstanding work

1. Separately review and decide whether to authorize scoped conservative unknown-cost risk buffers (`$10/lot` commission, `$2/lot` broker fee, `25 pts/side` slippage; disabled by default) while broker commission/fees/slippage remain unexposed on MT5 `symbol_info`.
2. Review and decide whether to authorize Gate `#9` (bound to the final post-toggle `ea_boot_id` after enabling `InpExecutionEnabled = true` and Algo Trading) for the `0.25%`-capped (`0.01`-lot) single-intent native demo smoke test with mandatory 6-step halt-first cleanup.
3. Execute the separately authorized V1.7.3 proposals (21 arms) and V1.6.2 matched learning-effectiveness comparison when approved; re-verify seasonal DST behavior empirically prior to `2027-03-28T00:00:00Z` hard expiration. Real-money execution remains permanently prohibited.
