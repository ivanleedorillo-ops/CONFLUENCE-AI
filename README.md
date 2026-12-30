<p align="center">
  <img src="docs/assets/confluence-ai-banner.svg" alt="CONFLUENCE AI V2.1 — Imagine. Plan. Build." width="100%" />
</p>

<h1 align="center">CONFLUENCE AI</h1>
<p align="center"><strong>Imagine. Plan. Build.</strong></p>
<p align="center">
  A local-first, AI-assisted quantitative research laboratory focused on <strong>XAUUSD (Gold)</strong> market analysis and controlled MetaTrader 5 demo experimentation.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Release-V2.1.0_Trader--First-124C37?style=flat-square" alt="Release V2.1.0" />
  <img src="https://img.shields.io/badge/Instrument-XAUUSD_(Gold)-EAC27C?style=flat-square&labelColor=1E2923" alt="Primary Instrument XAUUSD" />
  <img src="https://img.shields.io/badge/Execution-Demo--Only_%7C_Real_Prohibited-9E2A2B?style=flat-square" alt="Demo Only Real Prohibited" />
  <img src="https://img.shields.io/badge/Strategy_Status-No_Validated_Strategy_Yet-8A5607?style=flat-square" alt="No Validated Strategy Yet" />
  <img src="https://img.shields.io/badge/License-Apache_2.0-146043?style=flat-square" alt="Apache 2.0 License" />
</p>

<p align="center">
  <a href="https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/">Public Website</a> ·
  <a href="#screenshots">Interface Gallery</a> ·
  <a href="#system-architecture">Architecture</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#experimental-roadmap">Six-Experiment Roadmap</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## 1. Project Introduction

**CONFLUENCE AI** is an open-source, locally operated quantitative market research and demo trading laboratory built for Windows workstations. It pairs a calm, trader-first desktop web workspace with a deterministic Python backtesting engine, five structured research agents, persistent append-only research memory, and a zero-DLL MetaTrader 5 demo execution bridge.

Instead of functioning as a black-box trading bot, CONFLUENCE AI treats trading research as an auditable scientific workflow: every number comes from reproducible Python simulations, negative and inconclusive trials are preserved honestly, and real-money execution is permanently prohibited.

---

## 2. Current Development Status

| Area | Current Verified Status |
|---|---|
| **Release** | **V2.1.0 — Trader-First Experience** (local verified; public push requires separate operator approval) |
| **Primary Instrument** | **XAUUSD (Gold)** (historical EURUSD archives preserved read-only; Experiment 7 removed) |
| **Experimental Status** | Experiments **1 & 2 Completed**; **Experiment 3 `NOT_READY`** (`NO_VALIDATED_STRATEGY_AVAILABLE`) |
| **Strategy Qualification** | **Zero validated XAUUSD strategies available** (`146` binding / `148` inclusive cumulative trials) |
| **Execution Safety** | **Demo-only** via explicit account-bound signed grants; **real-money accounts permanently blocked** |
| **External AI (NVIDIA NIM)** | Optional & disabled by default; local deterministic research is default; live 5-agent verification awaits separate operator authorization |

---

## 3. Screenshots

*All screenshots below are generated from an isolated synthetic sandbox containing zero real account numbers, zero private broker records, and zero private paths.*

### Daily Overview & Gold Trading Terminal

| Overview — Light Editorial | Overview — Deep Pine Dark |
| :---: | :---: |
| ![CONFLUENCE AI V2.1 Overview Light](docs/assets/screenshots/overview-light.png) | ![CONFLUENCE AI V2.1 Overview Dark](docs/assets/screenshots/overview-dark.png) |

| Trading — Interactive XAUUSD Chart | Performance — Separated Evidence Buckets |
| :---: | :---: |
| ![CONFLUENCE AI V2.1 Trading Terminal](docs/assets/screenshots/trading-light.png) | ![CONFLUENCE AI V2.1 Performance Analytics](docs/assets/screenshots/performance-light.png) |

### Research Laboratory, Knowledge & Account Governance

| AI Laboratory — Research | Five-Agent AI Team |
| :---: | :---: |
| ![CONFLUENCE AI V2.1 AI Laboratory Research](docs/assets/screenshots/laboratory-research-light.png) | ![CONFLUENCE AI V2.1 Five-Agent Team](docs/assets/screenshots/agents-light.png) |

| Knowledge & Research Memory | Data Library (Locked Holdouts) |
| :---: | :---: |
| ![CONFLUENCE AI V2.1 Knowledge Browser](docs/assets/screenshots/knowledge-light.png) | ![CONFLUENCE AI V2.1 Data Library](docs/assets/screenshots/data-library-light.png) |

| Trading Account Management | Advanced Diagnostics |
| :---: | :---: |
| ![CONFLUENCE AI V2.1 Account Settings](docs/assets/screenshots/account-settings-light.png) | ![CONFLUENCE AI V2.1 Advanced Diagnostics](docs/assets/screenshots/advanced-diagnostics-light.png) |

---

## 4. Core Features — Simplified Four-Control Experience

V2.1 consolidates 14 legacy technical screens into **five calm destinations** (`Overview`, `Trading`, `AI Laboratory`, `Performance`, `Settings`) powered by **four real backend-wired operational controls**:

1. **Power AI:** Starts and stops local laboratory supervision cleanly in observation-only mode by default — never automatically enabling broker execution and never killing the persistent dashboard web server.
2. **Data Gathering:** Manages authorized read-only XAUUSD market observation (`OFF`, `STARTING`, `COLLECTING`, `WAITING_FOR_MARKET`, `PAUSED`, `DATA_QUALITY_ISSUE`, `DISCONNECTED`) while keeping sealed holdout partitions and `2,721` quarantined observations strictly locked.
3. **AI Research:** Starts timed research sessions (`Quick 5m`, `Standard 15m`, `Deep 30m`, `Extended 60m`, `Custom 1–120m`) with Pause, Resume, Stop, and progress tracking. Defaults to **Local Deterministic** research and enforces identical scientific qualification thresholds regardless of duration.
4. **Auto Trading:** Displays real-time eligibility transparently (`Unavailable — No validated XAUUSD strategy is currently available`) with a read-only requirements inspector. A browser toggle can never bypass MetaTrader 5 permissions, signed grants, clock integrity, or risk gates.

Additional trader-first capabilities:
- **Chart-First XAUUSD Terminal:** `M1 / M5 / M15 / H1 / H4 / D1` selector (genuine data only), zoom, pan, crosshair, Bid/Ask/Spread, SMA 20 / EMA 50 overlays, completed vs. forming candle distinction, fullscreen mode, and a click-to-open **Trade Explanation Drawer**.
- **Password-Free Account Switching:** Authoritative MT5 bridge detection (`ACCOUNT_TRADE_MODE` + SHA-256 fingerprint), automatic grant revocation on switch, preserved per-account journals and global research knowledge, explicit unattributed legacy labeling, and small demo balance support (`$100`–`$1,000,000`) with strict lot-flooring disclosure.
- **Simple Mode (Default) & Advanced Mode:** Keeps daily trading serene while tucking 10/18 activation gates, clock checks, boot IDs, IPC diagnostics, statistical ledgers, and audit trails neatly inside `Settings -> Advanced Diagnostics`.
- **Non-Liquidating Emergency Stop:** Always accessible in the global header; immediately blocks new entries and revokes grants while clearly disclosing that open MT5 positions remain under operator control.

---

## 5. System Architecture

```mermaid
flowchart LR
    OP["Human Operator\n(Final Authority · Manual Override)"]
    UI["Laravel + React V2.1 Dashboard\n(Localhost 127.0.0.1 ONLY · CSRF + Loopback)"]
    EA["Engine A\n(Live MT5 Observation & Risk Supervision)"]
    EB["Engine B\n(Isolated Research & Post-Trade Review)"]
    DATA[("Historical Market Library\nParquet · Sealed Holdout Locked")]
    MEM[("Append-Only Research Memory\nJSONL + Correction Overlays")]
    NIM["Optional NVIDIA NIM Provider\n(Disabled by Default · Scoped V2 Grant Only)"]
    RISK["Deterministic Risk Engine\n(<=1% Cap · 0.01-Lot Floor · 5% DD Halt)"]
    MT5["Zero-DLL MQL5 Bridge\n(HMAC-SHA256 .cmd.txt · DEMO ONLY)"]

    OP -->|"Control & Review"| UI
    OP -.->|"Direct Manual Override"| MT5
    UI -->|"Allow-listed Local Controls"| EA
    UI -->|"Bounded Timed Sessions"| EB
    EB -->|"Training & Validation Only\n(Holdout Denied)"| DATA
    EB -->|"Verified Findings"| MEM
    EB -.->|"Opt-In Grant Required\n(0 Broker Access)"| NIM
    EA -->|"Read-Only Quotes & Account State"| MT5
    EA -->|"Deterministic Sizing & Gate Check"| RISK
    RISK -->|"Signed Boot-Bound Demo Grant Required\n(Real Accounts Blocked)"| MT5
    EA -.->|"One-Way Sanitized Events"| EB
```

---

## 6. Technology Stack

- **Web Workspace:** Laravel 13, Inertia.js, React 19, TypeScript 5, Tailwind CSS 4, Vite 7, locally hosted `DM Sans` + `Newsreader` typography.
- **Quantitative Engine:** Python 3.12, Pandas, NumPy, PyArrow Parquet, Pydantic v2, HTTPX.
- **Native Broker Bridge:** MQL5 Zero-DLL Expert Advisor (`ConfluenceAI_ExecutionBridge.mq5`), local filesystem HMAC-SHA256 `.cmd.txt` IPC (`confluence-mt5-bridge-v1.9.2b`).
- **Persistence:** MariaDB (local XAMPP) / SQLite (isolated testing), bounded NTFS atomic checkpoint writes, append-only JSONL memory & journal ledgers.
- **Optional External AI:** OpenAI-compatible NVIDIA NIM abstraction (`qwen/qwen4-35b-a3b`), strictly disabled by default with hard category-aware request/token caps and zero automatic retries.

---

## 7. Installation

CONFLUENCE AI separates four clear operating modes so you never need credentials or a broker terminal just to explore the software.

### Mode A — Synthetic Zero-Credential Demonstration
```powershell
git clone https://github.com/ivanleedorillo-ops/CONFLUENCE-AI.git
cd CONFLUENCE-AI
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m engine.cli demo-run --bars 1200 --seed 42
```

### Mode B — Local Web Workspace & Deterministic Research
```powershell
cd web
composer install
npm install
npm run build
php artisan migrate
php artisan serve --host=127.0.0.1 --port=8000
```
Open `http://127.0.0.1:8000` in your browser. Never expose the laboratory via XAMPP Apache or non-loopback bindings.

### Mode C — Read-Only MetaTrader 5 Observation
1. Log into a **MetaTrader 5 DEMO account** inside MetaTrader 5.
2. Attach `ConfluenceAI_ExecutionBridge` (`v1.9.2b`) to an `XAUUSD M1` chart with `InpExecutionEnabled = false` and Algo Trading OFF.
3. Click **Start CONFLUENCE AI** on Overview and **Detect Current Account** under `Settings -> Trading Account`.

### Mode D — Separately Authorized Demo Execution (Currently Unavailable)
Requires a statistically validated XAUUSD strategy, fresh Windows Time & clock integrity, verified current boot-ID mutual HMAC IPC handshake, and an explicit operator-signed, time-limited `DemoSessionGrant`. Real-money execution is permanently prohibited.

---

## 8. Research Methodology

- **Chronological Partitioning:** Strict pre-exposure `60/20/20` splits keep training, validation, and locked confirmation holdout (`>= 2026-09-28T00:00:00Z`) physically separated.
- **Cost-Aware Deterministic Simulation:** Next-bar-open execution with explicit spreads, slippage, commissions, and `1.0x / 1.5x / 2.0x / 3.0x` execution-aware cost stress.
- **Statistical Qualification Gates:** Minimum `>= 30` training and `>= 30` validation trades, Holm-adjusted significance (`p < 0.05`), cumulative-trial Deflated Sharpe Ratio (`DSR >= 0.95` across `146` binding / `148` inclusive trials), and hard `5.0%` max drawdown halt.
- **Evidence-First Research Memory:** Verified training observations, trading mistakes, rejected strategies, and non-destructive correction overlays are preserved separately from unreviewed hypotheses.

---

## 9. Experimental Roadmap (Six Active XAUUSD Experiments)

CONFLUENCE AI specializes in **XAUUSD (Gold)**. Multi-instrument Experiment 7 has been removed from the active development roadmap while preserving prior EURUSD research archives read-only.

| Experiment | Objective | Instrument | Current Status |
| :---: | :--- | :---: | :--- |
| **1** | Native demo execution and human override | XAUUSD | **Completed** (`+$12.29` infra test verified; excluded from strategy stats) |
| **2** | Dual-engine operational reliability | XAUUSD | **Completed** (120m uninterrupted soak + 30m live passive soak) |
| **3** | Autonomous XAUUSD demo trading | XAUUSD | **Not Ready** (`NO_VALIDATED_STRATEGY_AVAILABLE` + pending gates) |
| **4** | Repeated autonomous trading consistency | XAUUSD | **Planned** |
| **5** | Controlled learning-effectiveness measurement | XAUUSD | **Planned** (predeclared V1.6.2 matched Arms A/B/C) |
| **6** | Long-term system reliability and performance | XAUUSD | **Planned** |

---

## 10. Honest Limitations

- **No Proven Profitability:** CONFLUENCE AI has not demonstrated profitable autonomous trading performance and makes no profit claims.
- **No Validated XAUUSD Strategy Yet:** Operations 05–08 produced zero qualified strategies (`NO_VALIDATED_STRATEGY_AVAILABLE`). Notably, `OP08-T04` hit the `5.05%` drawdown halt while remaining statistically underpowered (`21/30` validation trades), and `OP08-T01` (`OP06-T23`) breached the `5%` drawdown cap across `1.0x–3.0x` cost stress (full-policy vs. common `3,585`-bar window explicitly reconciled).
- **Confirmation Duration Scope:** The `~373`-day sample sufficiency estimate applies strictly to `EURUSD H4 (OP07-T11)`, never to XAUUSD.
- **Pending Live External AI Verification:** Offline v5.3 streaming and contract tests pass, while live five-agent NVIDIA streaming verification remains pending separate operator authorization (`7,805` historical unresolved tokens preserved accurately as reservations).
- **Pending Windows OS Account Isolation:** Process environment allowlists and storage path guards are active; dedicated non-admin OS account isolation (`confluence_engine_b`) requires operator admin execution.
- **Broker & Host Clock Dependencies:** Demo execution requires synchronized Windows Time (`W32Time`, `NTP <= 1.0s`), an unexpired winter-only UTC+2 clock policy (summer UTC+3 remains empirically unverified), and current `ea_boot_id` IPC handshake binding.
- **Manual Intervention Precedence:** Manual edits in MetaTrader 5 immediately take control and suspend AI mutations; Emergency Stop never auto-liquidates existing broker positions.

---

## 11. Security and Privacy

- **Localhost-Only Access:** Laravel `LoopbackOnly` middleware rejects non-`127.0.0.1` traffic; state-changing actions require CSRF tokens and fixed allow-listed action parameters.
- **Credential Isolation:** MT5 passwords are never requested or stored; `bridge_secret.txt`, `.env`, API keys, private data roots, and raw account numbers are strictly excluded from Git, frontend bundles, logs, and the public website.
- **Protected Archives:** Private datasets, trade journals, execution grants, and research archives remain outside the repository (`E:\CONFLUENCE-DATA`).

---

## 12. Documentation Index

- [System Architecture](docs/ARCHITECTURE.md)
- [Research Methodology](docs/RESEARCH_METHODOLOGY.md)
- [Native MT5 Integration](docs/MT5_INTEGRATION.md)
- [Risk Management Policy](docs/RISK_MANAGEMENT.md)
- [Clock Recovery Runbook](docs/CLOCK_RECOVERY_RUNBOOK.md)
- [Local Operation Guide](docs/LOCAL_OPERATION_GUIDE.md)
- [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Security Policy](docs/SECURITY.md)

---

## 13. License and Maintainer

- **License:** [Apache License 2.0](LICENSE)
- **Maintainer:** [Ivan Lee Dorillo](https://ivanleedorillo-ops.github.io/Dorillo-Portfolio/) ([@ivanleedorillo-ops](https://github.com/ivanleedorillo-ops))
- **Disclaimer:** Experimental local research and simulation software only. Not financial advice. Real-money execution is permanently prohibited.
