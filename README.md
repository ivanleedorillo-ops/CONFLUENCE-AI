<p align="center">
  <img src="docs/assets/confluence-ai-banner.svg" alt="CONFLUENCE AI V2.1.3 — Adaptive Gold Research & MT5 Demo Laboratory. Imagine. Plan. Build." width="100%" />
</p>

<h1 align="center">CONFLUENCE AI</h1>
<p align="center"><strong>Imagine. Plan. Build.</strong></p>
<p align="center">
  A local-first, AI-assisted quantitative research laboratory and controlled MetaTrader 5 demo experimentation workspace specializing in <strong>XAUUSD (Gold)</strong>.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Release-V2.2.0--rc4_Phase_B.2c_Live_Verified_Prerelease-124C37?style=flat-square" alt="Release V2.2.0-rc4" />
  <img src="https://img.shields.io/badge/Instrument-XAUUSD_(Gold)-EAC27C?style=flat-square&labelColor=1E2923" alt="Primary Instrument XAUUSD" />
  <img src="https://img.shields.io/badge/Charting-TradingView_Lightweight_Charts_5.4-1F5A42?style=flat-square" alt="TradingView Lightweight Charts 5.4" />
  <img src="https://img.shields.io/badge/Execution-Demo--Only_%7C_Real_Prohibited-9E2A2B?style=flat-square" alt="Demo Only Real Prohibited" />
  <img src="https://img.shields.io/badge/Strategy_Status-No_Validated_Strategy_Yet-8A5607?style=flat-square" alt="No Validated Strategy Yet" />
  <img src="https://img.shields.io/badge/License-Apache_2.0-146043?style=flat-square" alt="Apache 2.0 License" />
</p>

<p align="center">
  <a href="https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/">Public Website</a> ·
  <a href="#3-product-screenshots">Interface Gallery</a> ·
  <a href="#5-system-architecture">Architecture</a> ·
  <a href="#6-installation-and-operation">Installation</a> ·
  <a href="#8-experimental-roadmap">Six-Experiment Roadmap</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## 1. Project Introduction

**CONFLUENCE AI** is an open-source, locally operated quantitative market research and MetaTrader 5 demo experimentation platform built for Windows workstations and specialized in **XAUUSD (Gold)**. It pairs a calm, five-page trader-first web workspace and real-time **TradingView Lightweight Charts** gold terminal with a deterministic Python backtesting engine, five structured research agents, persistent append-only research memory, and a zero-DLL MetaTrader 5 demo execution bridge.

Instead of acting as a black-box trading bot, CONFLUENCE AI treats strategy development as a transparent scientific workflow: all metrics are computed deterministically in Python, historical negative and inconclusive findings are preserved honestly, chart visualization stays strictly isolated from broker authority, and **real-money execution is permanently prohibited**.

---

## 2. Current Development Status

| Verification Tier | Capabilities & Current State |
| :--- | :--- |
| **Implemented (`V2.2.0-rc4`)** | Five-page trader-first workspace (`Overview`, `Trading`, `AI Laboratory`, `Performance`, `Settings`), Local Deterministic adaptive memory-driven Engine B research (default, `0` external API calls), **adaptive response-generation architecture (`agents/compact_semantic_contracts.py`, `agents/phase_c_prompts.py`, `agents/hybrid_orchestrator.py`)** supporting **JSON Object Mode (`response_format={"type":"json_object"}`) + Compact Semantic Contracts (`confluence-compact-semantic-v1`, upgraded `phase-c-compact-prompts-v1.1` with explicit required top-level key counts and anti-merging directives) + Deterministic Full `v5.3` Contract Assembly with explicit 4-class field provenance (`AI_GENERATED`, `DETERMINISTIC_COMPUTED`, `TRUSTED_RUNTIME_METADATA`, `VERIFIED_HISTORICAL_EVIDENCE`)** alongside preserved strict `json_schema` support (`agents/providers/structured_schema.py`), single-model five-role sequential orchestration (explicitly disclosed as 1 model executing 5 specialized roles, never 5 separate models), mode-and-model-isolated Phase B / B.2 / B.2c / C markers (`checkpoints/streaming_verified/`, `checkpoints/structured_output_verified/`, `checkpoints/workflow_verified/`), zero-truncation `<=520`-byte hybrid objectives with fail-closed `OBJECTIVE_EXCEEDS_HYBRID_BUDGET` (Local Deterministic retains `5,000` chars), separated transport/usage accounting (`0` new unresolved on invalid HTTP `200`), non-secret whitespace-loop telemetry, **hardened `DeterministicEvidenceGuard` & nested JSON field isolation** (`agents/evidence_guard.py`, `agents/structured_contracts.py` — Unicode/em-dash/zero-width normalization, clause-isolated contrastive & `unless` conditional override detection, cross-clause holdout anaphora blocking, underscored/hyphenated identifier detection, newline-isolated nested proposal & cross-field checks), **Phase D server-enforced two-step operator authorization** (`HybridAuthorizationStore`, single-use config-bound `confirm_token`, credential-isolated `engine-b-hybrid-run`), honest 3-badge model readiness selector (never mislabeling JSON Object Mode as strict JSON Schema), 10-stage live progress tracker, 31-section Hybrid Research Report modal, TradingView Lightweight Charts v5.4.0 read-only MT5 chart pipeline, password-free multi-account switching, and 5-bucket Performance separation. |
| **Offline-Verified** | Complete Operation Synapse III–V offline acceptance suites (**`R01–R60`** + `test_synapse4_compact_semantic_and_json_object.py` + `test_synapse5_evidence_guard_and_preflight.py`: `8/8` compliant safety acknowledgments PASS, `7/7` prohibited actions BLOCKED, `26/26` adversarial mixed-clause/Unicode/nested-JSON/cross-field/firewall vectors BLOCKED, verbatim `req-949d41ecf09a` replay `8/8` PASS, `req-d3a3710b7250` merged-findings rejection & `v1.1` headroom verified), full regression suites (**`639` Python tests passed / `2` skipped**, **`65` Laravel tests / `950` assertions passed**), 5-role compact semantic mock SSE workflow + genuine isolated deterministic backtesting (`0` holdout rows accessed), real headless Chrome CDP 6-viewport UI audit (`1920×1080` to `390×844`, `0px` overflow, `0` console/HTTP errors, Light/Dark toggle, live **`"JSON Object + Compact Verified"`** + **`"Workflow Incomplete"`** + `CB = 1/3` disclosure), 15-minute non-executing operational soak (`0` NVIDIA calls, `0` broker orders), TypeScript/Vite builds (`web/` & `website/`), and static secret/exclusion scans. |
| **Live-Verified (Non-Executing / Infrastructure)** | Experiment 1 native MT5 demo fill, 5-ID reconciliation, 0.31s manual SL override, halt-first closure (`+$12.29` infrastructure test, excluded from strategy metrics); Experiment 2 120-min soak + Genesis III 30-min soak + Synapse III/IV/V 15-min soaks (`0` orders); V2.1.1 10-min active-market XAUUSD live chart verification (`399/399` exact OHLC parity); V2.1.3 Local Deterministic adaptive research (`160` reconciled cumulative unique trials, `93` memory records); Phase B live NVIDIA streaming diagnostics passed **`6/6`** for both `qwen/qwen4-35b-a3b` and `nvidia/nemotron-3.5-lightning-30b-a3b`; **Operation Synapse V Live Phase B.2c (`req-79173d62a126`, `grantv2-38e28f1362e7`) PASSED `15/15` GATES on hosted Nemotron (`HTTP 200`, `finish_reason="stop"`, `4.92s`, `404 + 259 = 663` confirmed tokens, `11` newlines, `11.88%` whitespace, `RAW_JSON_ACCEPTED`, exact numeric match `28 / 30 / 535.48 / 1.57`, `0` new unresolved, mode-isolated verification marker written & displayed live on the dashboard as `"JSON Object + Compact Verified"`!)**. |
| **Blocked / Pending Live AI Verification** | **Live Phase C five-role collaboration & Live Phase D browser-driven dashboard hybrid execution remain PENDING next bounded operator authorization** — Following the single authorized audited circuit-breaker reset (`cbreset-2a13941027`, `3/3 -> 0/3`) and `15/15` Live Phase B.2c pass, Live Phase C Agent 1 (`req-d3a3710b7250`, `grantv2-d2a895ace6be`) streamed cleanly (`HTTP 200`, `finish_reason="stop"`, `7.45s`, `391 + 180 = 571` confirmed tokens, `0` newlines, `10.65%` ws, `RAW_JSON_ACCEPTED`, `Evidence Guard = PASS`, `0` new unresolved) but was rejected fail-closed (`schema_violation`) because Agent 1 merged sections into a 7-item `findings` array while omitting the other 8 required top-level keys (`CB 0/3 -> 1/3`, still healthy). Per Section 25 mandatory stop rules, all subsequent live external inference halted immediately (`2/11` reqs used, `1,234/26,500` tok used, `0` retries, `0` second reset, `7` historical unresolved / `16,805` tok untouched, `20/25` reqs and `45,474/50,000` tok remaining). The prompt defect has been fixed offline (`phase-c-compact-prompts-v1.1`, adding explicit required top-level key counts and anti-merging directives) and regression-tested; live Phase C + Phase D confirmation awaits separate bounded authorization (no CB reset needed). |
| **Pending Research & Blocked Trading** | Statistical qualification of an XAUUSD strategy (`NO_VALIDATED_STRATEGY_AVAILABLE`) and independent confirmation remain pending. **Experiment 3 (Autonomous XAUUSD Demo Trading)** remains **`EXPERIMENT3_NOT_READY`** (`8/17` operational gates currently passing, `1/17` `NOT_VERIFIED` requiring fresh EA boot-ID handshake, `6/17` `EXPIRED`/`BLOCKED`, `2/17` `FAIL`, `E3-18 = PENDING_OPERATOR`) pending strategy qualification, fresh W32Time/NTP sync, live boot-ID IPC handshake, dedicated Windows OS isolation, and explicit operator demo authorization. **Real-money trading is permanently prohibited.** |
| **Planned Functionality** | Experiments 4 (repeated autonomous demo consistency), 5 (matched V1.6.2 learning-effectiveness study), and 6 (long-term XAUUSD reliability and broker cost calibration). |

---

## 3. Product Screenshots

*Every screenshot below was captured from an isolated synthetic sandbox containing zero real account identifiers, zero private broker history, and zero local filesystem paths. All synthetic charts are explicitly labeled `Simulated Market` (never `Live market`); the real local application uses genuine unmodified MetaTrader 5 broker OHLC data.*

### Full-Width Gold Trading Workspace (TradingView Lightweight Charts v5.4.0)

<p align="center">
  <img src="docs/assets/screenshots/trading-light.png" alt="CONFLUENCE AI V2.1.1 Trading Workspace with TradingView Lightweight Charts (Synthetic Sandbox)" width="100%" />
</p>

### Daily Trader-First Overview (Four Controls, Account Summary & Gold Chart)

<p align="center">
  <img src="docs/assets/screenshots/overview-light.png" alt="CONFLUENCE AI V2.1.1 Overview Workspace in Light Editorial Theme (Synthetic Sandbox)" width="100%" />
</p>

### Deep Pine Dark Mode & Interactive Display-Only Indicators

| Trading Workspace — Deep Pine Dark | Interactive Indicator Chart (SMA 20 · EMA 50 · Tick Volume · RSI 14) |
| :---: | :---: |
| ![CONFLUENCE AI V2.1.1 Trading Dark](docs/assets/screenshots/trading-dark.png) | ![CONFLUENCE AI V2.1.1 Interactive Indicator Chart](docs/assets/screenshots/trading-indicators.png) |

### AI Research Laboratory, Five-Agent Team, Knowledge & Performance Separation

| AI Laboratory — Timed Research Control | Five-Agent Research Team |
| :---: | :---: |
| ![CONFLUENCE AI V2.1.1 AI Laboratory](docs/assets/screenshots/laboratory-research-light.png) | ![CONFLUENCE AI V2.1.1 Five-Agent Team](docs/assets/screenshots/agents-light.png) |

| Research Knowledge (Append-Only Memory) | Performance — Five Separated Evidence Buckets |
| :---: | :---: |
| ![CONFLUENCE AI V2.1.1 Research Knowledge](docs/assets/screenshots/memory-light.png) | ![CONFLUENCE AI V2.1.1 Performance Analytics](docs/assets/screenshots/performance-light.png) |

<details>
<summary><strong>Expand Additional V2.1.1 Screenshots (Overview Dark · Account Settings · Advanced Diagnostics · Mobile Trading)</strong></summary>
<br />

| Overview — Deep Pine Dark | Trading Account Settings (Password-Free Detection) |
| :---: | :---: |
| ![CONFLUENCE AI V2.1.1 Overview Dark](docs/assets/screenshots/overview-dark.png) | ![CONFLUENCE AI V2.1.1 Account Settings](docs/assets/screenshots/account-settings-light.png) |

| Advanced Diagnostics (Activation Gates & Clock Integrity) | Mobile Trading View (`390×844` Touch-Responsive) |
| :---: | :---: |
| ![CONFLUENCE AI V2.1.1 Advanced Diagnostics](docs/assets/screenshots/advanced-diagnostics-light.png) | <img src="docs/assets/screenshots/mobile-trading.png" alt="CONFLUENCE AI V2.1.1 Mobile Trading View" width="320" /> |

</details>

---

## 4. Core Features

### Professional Real-Time Gold Charting (V2.1.1)
- **TradingView Lightweight Charts v5.4.0:** Locally bundled HTML5 canvas candlestick rendering (`#16835D` bullish / `#C44B4B` bearish in Light mode; calibrated high-contrast colors in Deep Pine Dark mode) with smooth mouse-wheel zoom, drag-to-pan, touch support, crosshair OHLC/tick-volume readout, fullscreen mode, and Reset View.
- **Authoritative MT5 Operational Feed:** Driven exclusively by read-only MetaTrader 5 operational rates (`copy_rates_from_pos(pos=0)`) and live ticks (`symbol_info_tick`) through a single persistent read-only observer daemon (`engine/execution/chart_feed.py`) writing to an isolated ephemeral buffer (`chart_buffer/`) served in milliseconds by `GET /api/v21/chart/snapshot`, `/updates`, and `/history`.
- **Forming Candle & Broker-Aligned Rollover:** Preserves established bar open, updates Bid-based high/low/close (`SYMBOL_CHART_MODE_BID` verified on MetaQuotes-Demo; never uses Ask to construct Bid candles and never fabricates tick volume), reconciles intra-interval extremes against authoritative MT5 rates every ~1.25s, and preserves broker-aligned `M1 / M5 / M15 / H1 / H4 / D1` boundaries without blind UTC modulo corruption.
- **Historical Panning & `Go to Live`:** Scrolling backward keeps your historical viewing position steady while background updates continue; a compact **Go to Live →** button restores live follow on demand. Bounded history pagination loads older operational bars without touching sealed research holdouts.
- **Display-Only Indicator Overlays:** Preserves `SMA 20` and `EMA 50`, plus optional `Tick Volume (Broker)`, `RSI 14`, `ATR 14`, and optional read-only `Show Trades` overlay — derived strictly from displayed candles and structurally unable to alter frozen strategy parameters or submit orders.
- **Honest 10-State Feed Freshness:** Explicitly distinguishes `Live market`, `Delayed prices`, `Market closed`, `Market maintenance`, `Market data outdated`, `MT5 disconnected`, `Market time unverified`, `Historical chart`, `Loading market data`, and `Market data unavailable`, alongside explicit candle labels (`Forming`, `Completed`, `Historical`, `Unverified`, `Delayed`). Context-bound caching prevents cross-account or cross-server candle mixing.

### Trader-First Operations & Adaptive Research Engine (V2.1.2 – V2.1.3)
- **Four Primary Operational Controls:** `Power AI` (safe observation-only start/stop preserving the web server), `Data Gathering` (read-only market observation keeping sealed holdouts locked), `AI Research` (`Quick 5m`, `Standard 15m`, `Deep 30m`, `Extended 60m`, `Custom 1–120m` maximum duration presets defaulting to Local Deterministic and dispatching real bounded background jobs to Engine B), and gate-enforced read-only `Auto Trading` (browser toggle bypass structurally rejected HTTP 403).
- **Evidence-Driven Adaptive Research & Readable Session Reports (V2.1.3):** Before planning each session, Engine B retrieves and synthesizes eligible non-holdout historical memory (`ResearchMemoryStore` + `MemoryCorrectionRecord` overlays) to identify promising near-threshold patterns, drawdown breaches (`>5%`), cost-stress fragility, and persistently negative families. It generates bounded unseen hypotheses beyond the original 20 static blueprints, traces every new hypothesis to explicit `parent_memory_ids`, prevents repeating identical already-evaluated configurations, stops early when no justified unseen hypotheses remain, reconciles cumulative `N_trials` across Operations 05–08 and prior sessions without hardcoding or double-counting, and renders complete **Research Session Reports** (`GET /api/v21/research/sessions/{sessionId}`). Sessions with zero evaluations can never report completion; NVIDIA NIM activation remains safely documented in [docs/NVIDIA_DASHBOARD_ACTIVATION_PROCEDURE.md](docs/NVIDIA_DASHBOARD_ACTIVATION_PROCEDURE.md) behind separate V2 grants.
- **Five-Agent Research & Append-Only Memory:** Structured Market Analyst, Strategy Researcher, Risk Analyst, Backtest Reviewer, and Research Coordinator roles writing reviewed findings and non-destructive correction overlays into local JSONL memory.
- **Password-Free Account Switching & Separation:** Detects MT5 account/server/terminal switches via `ACCOUNT_TRADE_MODE` and SHA-256 fingerprints, revokes grants automatically, preserves global research knowledge separately from per-account journals, and discloses small-balance `0.01`-lot flooring feasibility (`$100`–`$1,000,000`) without upward rounding.
- **Five-Bucket Performance Separation:** Independently isolates `Autonomous Demo Trades`, `Historical Backtests`, `Paper Simulation`, `Infrastructure Tests`, and `Manual Overrides`.
- **Non-Liquidating Emergency Stop:** Always reachable in the global header; immediately blocks new entries and revokes active grants while keeping open MT5 positions under human operator control.

---

## 5. System Architecture

```mermaid
flowchart TB
    OP["Human Operator\n(Final Authority · Manual Override)"]
    UI["Laravel + React V2.1.1 Workspace\n(127.0.0.1 ONLY · CSRF + Loopback)"]
    LWC["TradingView Lightweight Charts v5.4.0\n(Read-Only Canvas Visualization · Zero Execution)"]
    CAPI["Local Chart API\n(/api/v21/chart/snapshot · /updates · /history)"]
    CBUF[("Isolated Operational Chart Buffer\n(chart_buffer/ · Ephemeral Display Only)")]
    MT5RO["Read-Only MT5 Adapter & Chart Observer\n(MT5ReadOnlyAdapter · copy_rates_from_pos + ticks)"]
    MT5["MetaTrader 5 Terminal\n(Authoritative XAUUSD Market & DEMO Bridge)"]

    EA["Engine A\n(Live Supervision · Completed-Bar Only · Risk Gate)"]
    RISK["Deterministic Risk Engine\n(<=1% Cap · 0.01-Lot Floor · 5% DD Halt)"]
    BRIDGE["Native Demo Execution Bridge\n(Zero-DLL MQL5 EA · HMAC-SHA256 · DEMO ONLY)"]

    EB["Engine B\n(Isolated Historical Research & Post-Trade Review)"]
    LIB[("Historical Market Library\n(Parquet · Sealed Holdout Locked)")]
    MEM[("Append-Only Research Memory\n(JSONL + Correction Overlays)")]
    NIM["Optional NVIDIA NIM Provider\n(Disabled by Default · Scoped V2 Grant Only)"]

    OP -->|"Operate & Inspect"| UI
    OP -.->|"Direct Manual Override"| MT5
    MT5 -->|"Read-Only Quotes & Rates"| MT5RO
    MT5RO -->|"Atomic Buffer Writes"| CBUF
    CBUF -->|"Non-Blocking Buffer Read (0 Python Spawns)"| CAPI
    CAPI -->|"Incremental .update()"| LWC
    LWC --- UI

    UI -->|"Allow-Listed Local Controls"| EA
    UI -->|"Bounded Timed Sessions"| EB
    EA -->|"Read-Only Heartbeat & Completed Bars"| MT5
    EA -->|"Sizing & Gate Verification"| RISK
    RISK -->|"Signed Boot-Bound Demo Grant Required\n(Real Accounts Permanently Blocked)"| BRIDGE
    BRIDGE -->|"Authorized Demo Only"| MT5

    EB -->|"Training & Validation Only\n(Holdout Denied)"| LIB
    EB -->|"Reviewed Findings"| MEM
    EB -.->|"Opt-In Grant Required\n(0 Broker Access)"| NIM
    EA -.->|"One-Way Sanitized Events"| EB
```

**Strict Visualization vs. Strategy/Execution Isolation:**
- `chart_forming_candle_display = permitted_when_valid`
- `forming_candle_strategy_input = prohibited` (strategies evaluate completed bars only)
- `chart_to_broker_execution = prohibited`
- `chart_to_strategy_mutation = prohibited`
- `chart_to_research_memory = prohibited`

---

## 6. Installation and Operation

### Prerequisites
- Windows 10/11 workstation (16 GB RAM recommended)
- Python 3.12+, PHP 8.3+, Composer 2, Node.js 22+, npm 10+
- Optional: Local MariaDB/MySQL (e.g., XAMPP) and MetaTrader 5 Desktop (Demo account only)

### Step 1 — Clone & Install Python Engine
```powershell
git clone https://github.com/ivanleedorillo-ops/CONFLUENCE-AI.git
cd CONFLUENCE-AI
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
```

### Step 2 — Run Zero-Credential Synthetic Demonstration
Verify the deterministic backtesting engine offline with zero credentials or broker installation:
```powershell
.\.venv\Scripts\python.exe -m engine.cli demo-run --bars 1200 --seed 42
```

### Step 3 — Install Frontend Dependencies (Including `lightweight-charts@5.4.0`) & Launch Local Dashboard
```powershell
cd web
composer install
npm ci
npm run build
php artisan migrate
php artisan serve --host=127.0.0.1 --port=8000
```
Open **`http://127.0.0.1:8000`** in your browser. Never bind the application to public interfaces or expose it via Apache.

### Step 4 — Read-Only MetaTrader 5 Observation & Live Chart Connectivity
1. Launch MetaTrader 5 logged into a **DEMO account** (real-money accounts are permanently locked read-only).
2. Ensure `XAUUSD` is visible in Market Watch and attach `ConfluenceAI_ExecutionBridge` (`v1.9.2b`) to an `XAUUSD M1` chart with **`InpExecutionEnabled = false`** and **Algo Trading OFF**.
3. Open **Trading** or **Overview** in CONFLUENCE AI — the supervised read-only chart observer automatically opens a single read-only MT5 session, buffers recent operational candles, and streams updates to TradingView Lightweight Charts without submitting orders.
4. **Account Switching:** Switch demo accounts inside MetaTrader 5, then click **Detect Current Account** in `Settings -> Trading Account`. CONFLUENCE AI automatically invalidates incompatible chart caches, revokes any grants, and separates per-account journals.
5. **Timed Research Operation:** Click **Start Research** on Overview or in `AI Laboratory -> Research` (defaults to Local Deterministic with `5m–60m` or Custom duration).
6. **Safe Shutdown:** Click **Stop Laboratory** (or run `.\scripts\stop-lab.ps1`) to stop supervised background workers cleanly; the read-only chart observer also auto-exits after 3 minutes of browser inactivity.

---

## 7. Quantitative Research Progress (Operation Genesis III Verified Evidence)

CONFLUENCE AI preserves verified negative and inconclusive results honestly rather than curating favorable curves:

- **Operation 08 Deterministic Campaign (`genesis_iii_20261230T181823Z`, 0 external calls, 0 sealed holdout rows accessed):**
  - `6` preregistered primary configurations (`2` exact reproductions + `4` new single-factor controls)
  - `12` execution-aware cost-stress trials (`1.5x / 2.0x / 3.0x`)
  - `29` logged replay invocations (`<= 48` cap)
  - `1,189` recorded primary train/validation trades
  - `146` binding cumulative statistical selection denominator (`148` inclusive)
  - **`0` qualified strategies** (`NO_VALIDATED_STRATEGY_AVAILABLE`)
- **Explicit Evidence Disclaimers:**
  - Historical net profit figures inside backtest reports (such as `OP06-T23` / `OP08-T01`, which breached the `5.0%` drawdown halt and failed Holm `p < 0.05` and `DSR >= 0.95`) are **not evidence of deployable profitability**.
  - `OP08-T04` both breached the `5.0%` drawdown halt (`5.05%`) and remained underpowered (`21/30` validation trades).
  - The `~373`-day sample sufficiency estimate applies strictly to `EURUSD H4 (OP07-T11)`, never to `XAUUSD`.

---

## 8. Experimental Roadmap

CONFLUENCE AI maintains a focused **six-experiment XAUUSD roadmap** (multi-instrument Experiment 7 has been permanently removed from the active roadmap while historical EURUSD archives remain preserved read-only):

| Experiment | Objective | Instrument | Status |
| :---: | :--- | :---: | :--- |
| **1** | Native demo execution and human override | XAUUSD | **Completed** (`+$12.29` infra test verified; excluded from strategy stats) |
| **2** | Dual-engine operational reliability | XAUUSD | **Completed** (120m uninterrupted soak + 30m live passive soak) |
| **3** | Autonomous XAUUSD demo trading | XAUUSD | **Pending qualification** (`NO_VALIDATED_STRATEGY_AVAILABLE` + pending gates) |
| **4** | Repeated autonomous trading consistency | XAUUSD | **Planned** |
| **5** | Controlled learning-effectiveness measurement | XAUUSD | **Planned** (predeclared V1.6.2 matched Arms A/B/C) |
| **6** | Long-term system reliability and performance | XAUUSD | **Planned** |

---

## 9. Honest Limitations

- **No Validated Strategy & No Guaranteed Profitability:** Zero XAUUSD strategies currently pass statistical qualification (`NO_VALIDATED_STRATEGY_AVAILABLE`). Past simulation never guarantees future performance.
- **Live External AI Limitations:** One NVIDIA model executes five specialized sequential roles (never five independent models). Phase B streaming (`6/6` for Qwen & Nemotron) and Phase B.2c (`15/15` for Nemotron under JSON Object Mode + compact semantic contracts + deterministic `v5.3` assembly) are live-verified, while live Phase C five-agent collaboration (halted at Agent 1 `schema_violation`, fixed offline in `phase-c-compact-prompts-v1.1`) and live Phase D dashboard hybrid execution await separate bounded operator authorization (`16,805` historical unresolved tokens across 7 prior requests preserved transparently). Local Deterministic research remains operational as the zero-cost default.
- **Clock Integrity Requirements:** Strategy eligibility and demo execution require synchronized Windows Time (`W32Time`, `Leap=0`, NTP offset `<= 1.0s`) and an unexpired winter-only UTC+2 clock policy (summer UTC+3 remains empirically unverified). When clock integrity fails, the chart honestly displays `Market time unverified` and keeps strategy execution blocked.
- **Market-Feed & Rollover Behavior:** Operational chart freshness depends on an active local MetaTrader 5 terminal and broker session. During XAUUSD daily maintenance breaks (`21:00–22:00 UTC`) or weekend closures, the chart preserves authentic broker bars without fabricating ticks or artificial price motion.
- **Windows OS Account Isolation:** Process environment allowlists and storage path guards are active; dedicated non-admin OS account isolation (`confluence_engine_b`) requires operator admin execution.
- **Experimental Demo Execution Boundaries:** Native execution is strictly bounded to explicitly authorized MetaQuotes/MT5 DEMO accounts (`<= 0.01` lots initial phase, mandatory stop-loss, zero automatic retries, immediate human manual-override precedence, non-liquidating Emergency Stop).

---

## 10. Third-Party Acknowledgments

- **TradingView Lightweight Charts™ (`lightweight-charts@5.4.0`):** Licensed under the [Apache License, Version 2.0](https://www.apache.org/licenses/LICENSE-2.0) (`Copyright 2023 TradingView, Inc.`). Charting visualization is powered by [TradingView](https://www.tradingview.com/) Lightweight Charts™, bundled locally with official attribution preserved. Incorporates portions of `tslib` (BSD Zero Clause License, © Microsoft Corporation) and `fancy-canvas@2.1.0` (Apache-2.0).
- See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for complete dependency attribution and notices.

---

## 11. Documentation Index & License

- [System Architecture](docs/ARCHITECTURE.md) · [Research Methodology](docs/RESEARCH_METHODOLOGY.md) · [Native MT5 Integration](docs/MT5_INTEGRATION.md)
- [Risk Management Policy](docs/RISK_MANAGEMENT.md) · [Clock Recovery Runbook](docs/CLOCK_RECOVERY_RUNBOOK.md) · [Local Operation Guide](docs/LOCAL_OPERATION_GUIDE.md)
- [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Implementation Status](IMPLEMENTATION_STATUS.md) · [Security Policy](docs/SECURITY.md) · [Third-Party Notices](THIRD_PARTY_NOTICES.md)
- **License:** [Apache License 2.0](LICENSE) · **Maintainer:** [Ivan Lee Dorillo](https://ivanleedorillo-ops.github.io/Dorillo-Portfolio/) ([@ivanleedorillo-ops](https://github.com/ivanleedorillo-ops))
- **Disclaimer:** Experimental local quantitative research and demo simulation software only. Not financial advice. Real-money trading is permanently prohibited.
