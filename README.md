<p align="center">
  <img src="docs/assets/confluence-ai-banner.svg" alt="CONFLUENCE AI — Local-first adaptive market research laboratory. Imagine. Plan. Build." width="100%" />
</p>

<h1 align="center">CONFLUENCE AI</h1>

<p align="center">
  <strong>Local-first adaptive market research laboratory combining deterministic backtesting, five specialized AI agents, persistent research memory, and guarded MetaTrader 5 demo integration.</strong>
</p>

<p align="center">
  <em>Imagine. Plan. Build.</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-124c37?style=flat-square" alt="License: Apache 2.0" /></a>
  <img src="https://img.shields.io/badge/Version-V2.0.0--rc5.2-146043?style=flat-square" alt="Version V2.0.0-rc5.2" />
  <img src="https://img.shields.io/badge/Python-3.12-287353?style=flat-square" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Laravel-13-124c37?style=flat-square" alt="Laravel 13" />
  <img src="https://img.shields.io/badge/React-19_%2B_TypeScript-146043?style=flat-square" alt="React 19 + TypeScript" />
  <img src="https://img.shields.io/badge/Architecture-Local--First-515d55?style=flat-square" alt="Local-First Architecture" />
  <img src="https://img.shields.io/badge/Execution-Demo_Only_(Real_Prohibited)-8a5612?style=flat-square" alt="Demo Only — Real Money Prohibited" />
  <a href="https://github.com/ivanleedorillo-ops/CONFLUENCE-AI/actions/workflows/ci.yml"><img src="https://github.com/ivanleedorillo-ops/CONFLUENCE-AI/actions/workflows/ci.yml/badge.svg" alt="Offline CI" /></a>
</p>

<p align="center">
  <a href="https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/"><strong>Official Website</strong></a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#application-screenshots">Screenshots</a> ·
  <a href="#system-architecture">Architecture</a> ·
  <a href="#safety-and-governance">Safety</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="#founder-and-maintainer">Maintainer</a>
</p>

> **Experimental Research Software — Non-Negotiable Safety Boundary:** CONFLUENCE AI is open-source, locally operated market research and simulation software. **Real-money broker execution is permanently prohibited (`REAL_ACCOUNT_READ_ONLY` only).** Controlled native **demo** execution is isolated strictly inside `engine/execution/gateway.py` and the zero-DLL `mql5/ConfluenceAI_ExecutionBridge.mq5` under an explicit account-bound, boot-locked, time-limited `DemoSessionGrant`. AI agents never hold broker order APIs. Historical backtests and demo simulations never guarantee future returns.

---

## Executive Overview

**CONFLUENCE AI** is a local-first research workbench built to make disciplined quantitative market experimentation transparent, reproducible, and auditable on a single personal workstation.

It pairs a **Python 3.12 deterministic backtesting and risk engine** with a **five-agent structured reasoning pipeline** (100% offline deterministic by default, with optional budget-capped NVIDIA NIM support), an **isolated zero-DLL MetaTrader 5 demo bridge**, and a **14-page Laravel 13 + Inertia + React 19 + TypeScript Unified Intelligence Workspace**.

---

## Project Mission

Quantitative research tools are often opaque, unverified, or entangled with live execution risk. CONFLUENCE AI is designed for independent researchers, developers, students, and analytical traders who want scientific rigor first.

Every output explicitly separates five epistemic categories:

- **Historical facts:** SHA-256 checksummed Parquet OHLCV bars, gap/spread quality audits, and deterministic trade ledgers.
- **AI-generated hypotheses:** Falsifiable market statements bounded by strict Pydantic schemas and a Deterministic Evidence Guard.
- **Backtested simulation results:** Reproducible `next-bar-open` simulations with explicit spread, slippage, commission, and cost-stress sweeps.
- **Unverified assumptions & limitations:** Unmodeled overnight financing carry, broker timestamp conventions, and sample-size limits.
- **Future market uncertainty:** Negative and inconclusive findings are preserved as first-class scientific records.

---

## Core Capabilities

| Pillar | What CONFLUENCE AI Provides |
|---|---|
| **Historical Market Library** | Checksummed multi-year Parquet OHLCV archives, spread quality grades, weekend/maintenance gap classification, and cross-dataset overlap auditing. |
| **Deterministic Backtesting** | Reproducible `next-bar-open` execution, conservative intrabar SL/TP resolution, realized vs. mark-to-market curves, OOS benchmarks, and 1x–3x cost stress. |
| **Five-Agent Research Team** | Five specialized roles (`Market Analyst`, `Strategy Researcher`, `Risk Analyst`, `Backtest Reviewer`, `Research Coordinator`) with zero arbitrary code generation. |
| **Adaptive Research Memory** | Append-only JSONL memory with epistemic labels, holdout-leakage blocking, non-destructive correction overlays, and 2-axis failure classification. |
| **Guarded MT5 Demo Bridge** | Zero-DLL compiled MQL5 EA (`confluence-mt5-bridge-v1.9.2b`), `.cmd.txt` atomic IPC, canonical `bridge_secret.txt`, HMAC-SHA256 mutual handshakes, single-instance lock, and 5 distinct broker identifiers. |
| **Dual-Engine Local Runtime** | Independent OS processes separating live MT5 supervision (`Engine A`, 11-state lifecycle & passive disconnect recovery) from isolated historical research (`Engine B`, 13-state workload lifecycle, env allowlist, storage path guard, and 16 GB hardware Resource Guard). |
| **Deterministic Risk Gate** | Independent allocated strategy capital cap, `<= 1.0%` risk ceiling, strict `0.01`-lot flooring (`NO_TRADE_INSUFFICIENT_RISK_BUDGET`), mandatory protective SL, conservative cost-buffer retention, and human MT5 override precedence. |
| **Unified 14-Page Workspace** | Collapsible 3-group navigation, Light Editorial & Deep Pine Dark themes, `Ctrl+K` Global Search, 10-concept Operator Glossary, 6 separated performance buckets, interactive charts, and V2.0 Release Acceptance Matrix. |

### Why CONFLUENCE AI Is Not a Basic LLM-to-Broker Bot

- **Deterministic execution authority:** Live strategy evaluation, position sizing, risk breakers, and order dispatch are 100% deterministic Python + MQL5 code; no LLM holds broker APIs or execution credentials.
- **Persistent, leak-proof research memory:** Post-trade memory admission strictly requires `memory_eligible is True`; infrastructure tests and human-modified trades are logged in an idempotent rejection audit without contaminating learning memory.
- **Historical experiments & matched validation:** Supports configurable chronological curricula (`1M`–`MULTI_YEAR`) clamped at the sealed `2026-09-28` holdout cutoff, preserving falsified findings and matched V1.6.2 Arms A/B/C definitions.
- **Independent risk & human-override governance:** Human MT5 edits override AI within seconds (`MANUAL_TAKEOVER` / `MANUAL_OVERRIDE_SUSPENDED`), Emergency Stop revokes grants without silently auto-liquidating open exposure, and conservative broker cost buffers are never retired on small samples.
- **Evidence-based strategy lifecycle:** When no candidate passes out-of-sample and shadow criteria, the system explicitly reports `NO_VALIDATED_STRATEGY_AVAILABLE` while remaining safely operational in observation and shadow modes. See [docs/V2_0_INTEGRATED_RELEASE_REPORT.md](docs/V2_0_INTEGRATED_RELEASE_REPORT.md).

---

## Application Screenshots

*All screenshots below were captured directly from the CONFLUENCE AI V1.9.1 application running in an isolated **Synthetic Demo Sandbox** (zero real account identifiers, zero private filesystem paths, and honest mixed synthetic simulation metrics).*

<table>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/overview-light.png" alt="Unified Intelligence Overview (Light Editorial)" />
      <br /><strong>Unified Intelligence Overview</strong> — Command banner, 10-step onboarding, and separated broker vs. allocated capital.
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/terminal-light.png" alt="Trading Terminal" />
      <br /><strong>MT5 Trading Terminal</strong> — Interactive candlestick chart, feed quarantine disclosure, and guarded session controls.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/agents-light.png" alt="AI Research Team" />
      <br /><strong>AI Research Team</strong> — Five specialized roles distinguishing DB configuration from live worker runtime state.
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/learning-light.png" alt="Adaptive Learning Center" />
      <br /><strong>Adaptive Learning Center</strong> — Epistemic taxonomy, paginated memory archive, and non-destructive overlays.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/backtesting-light.png" alt="Historical Backtesting" />
      <br /><strong>Historical Backtesting</strong> — Reproducible archive with locked holdouts and honest negative/mixed synthetic runs.
    </td>
    <td width="50%">
      <img src="docs/assets/screenshots/risk-safety-light.png" alt="Risk and Safety Center" />
      <br /><strong>Risk &amp; Safety Center</strong> — Deterministic lot-flooring preview and 10-point activation gate diagnostics.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/assets/screenshots/overview-dark.png" alt="Deep Pine Dark Theme" />
      <br /><strong>Deep Pine Dark Theme</strong> — Harmonized low-glare palette aligned with Dorillo Portfolio.
    </td>
    <td width="50%" align="center">
      <img src="docs/assets/screenshots/mobile-overview.png" alt="Mobile Responsive Interface" width="230" />
      <br /><strong>Responsive Mobile View</strong> — Clean 390px layout with zero horizontal overflow.
    </td>
  </tr>
</table>

---

## System Architecture

CONFLUENCE AI separates historical research, live market observation, and guarded demo execution into clean, independently auditable layers.

```text
                OPERATOR (Localhost 127.0.0.1:8000 · 14 Workspaces)
                                        |
         +------------------------------+------------------------------+
         |                                                             |
  ENGINE A — Live Observation & Guarded Bridge               ENGINE B — Offline Research
  (Separate OS Process · Frozen Strategy)                    (Separate OS Process)
         |                                                             |
  MT5ReadOnlyAdapter + Zero-DLL MQL5 EA                      Checksummed Parquet Library
  (ConfluenceAI_ExecutionBridge.ex5 v1.8.2)                  (60/20/20 Sealed Holdouts)
         |                                                             |
  10-Point Clock & Feed Integrity Gate                       Five AI Research Agents
         |                                                   (Evidence Guard + Schemas)
  Deterministic Risk Gate (Floor Sizing + SL)                          |
         |                                                   Deterministic Backtester
  DemoSessionGrant + Isolated DemoExecutionGateway                     |
         |                                                   2-Axis Failure Recognition
  Human MT5 Override Precedence & Trade Journal ------------> Append-Only JSONL Memory
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for full component contracts and module diagrams.

---

## Five-Agent Research Workflow

Each research round runs in strict deterministic order:

1. **Market Analyst** — Inspects training-only regime features and proposes a falsifiable hypothesis.
2. **Strategy Researcher** — Selects an approved deterministic template and valid parameters (zero arbitrary code generation; respects pinned parameters).
3. **Risk Analyst** — Challenges spread, slippage, round-turn commission, notional exposure, and failure modes.
4. **Deterministic Backtester (Python)** — Computes the sole authoritative trade ledger, equity curve, drawdown, and benchmark comparison.
5. **Backtest Reviewer** — Evaluates out-of-sample evidence, cost sensitivity, and overfitting risks.
6. **Research Coordinator** — Synthesizes disagreements, records structured findings to local memory, and queues human-approval proposals.

Every AI response passes strict Pydantic schema validation and a centralized **Deterministic Evidence Guard** that catches financial-unit contradictions (such as confusing per-lot vs. per-position commission or positive autocorrelation vs. mean reversion).

---

## Dual-Engine Architecture

- **Engine A (`engine-a-run`):** Observes live MT5 EA heartbeats, monitors account identity (`ACCOUNT_TRADE_MODE`), computes completed-bar features, enforces deterministic risk ceilings, and serves as the sole path to the isolated demo gateway. Defaults strictly to non-executing `MT5_OBSERVATION`.
- **Engine B (`engine-b-run`):** Executes authorized local backtests, five-agent post-trade reviews, failure classification, and persistent memory updates. Engine B **cannot** mutate Engine A's frozen strategy or place broker orders.
- **Headless Operation:** Both engines run as independent local OS processes — closing the browser does not interrupt observation, and shutting down the workstation cleanly halts local processes while preserving durable checkpoints (prior-boot grants are automatically revoked on restart).

---

## Adaptive Research Memory

CONFLUENCE AI implements **application-level adaptive memory** — underlying foundation model weights are **never** retrained:

`Observe → Analyze → Test → Review → Remember → Propose → Validate`

- **Epistemic separation:** Distinguishes stored raw records (`65`), training-scope hypothesis-eligible records (`7`), validation meta records (`6`), quarantined legacy records (`52`), and append-only correction overlays (`19`).
- **2-Axis Failure Recognition:** Keeps infrastructure failures (e.g., provider HTTP 5xx, schema rejections) strictly separated from quantitative strategy weaknesses (negative OOS expectancy, walk-forward instability).
- **Honest scientific boundary:** Adaptive memory infrastructure is implemented and operational; formal controlled validation of memory-driven learning uplift (V1.6.2) and the 21 frozen V1.7.3 experimental arms remain **pending separate execution authorization**.

---

## Native MT5 Demo Integration

Unlike earlier V1.0–V1.7 paper-only milestones, V1.8+ introduces a strictly isolated **demo-only** MT5 bridge while keeping `MT5ReadOnlyAdapter` permanently read-only and real-money accounts permanently locked to `REAL_ACCOUNT_READ_ONLY`:

- **Zero DLL imports:** `mql5/ConfluenceAI_ExecutionBridge.mq5` uses built-in MQL5 SHA-256 for RFC 2104 HMAC-SHA256 authentication over local NTFS files (`inbox/`, `outbox/`, `state/`, `transactions/`). No network ports are opened for execution.
- **21-field command authentication & 5 distinct MT5 IDs:** Tracks `order_ticket`, `deal_ticket`, `position_ticket`, `position_identifier`, and `deal_position_id` independently.
- **Restart & single-instance safety:** Mints a fresh `ea_boot_id` on every `OnInit()`, deletes stale pre-restart grants, enforces a single executing EA mutex per symbol, reserves grant entry capacity pre-dispatch, and fails closed on storage errors or uncertain outcomes.
- **Human intervention precedence:** Manual SL/TP edits, partial closes, or full closes inside MetaTrader 5 immediately take authority and block further AI modification of that position.

See [docs/MT5_INTEGRATION.md](docs/MT5_INTEGRATION.md) and [docs/DEMO_EXECUTION_RUNBOOK.md](docs/DEMO_EXECUTION_RUNBOOK.md).

---

## Scientific Research Methodology

- **Chronological `60 / 20 / 20` pre-exposure protocol** (`2026-09-28T00:00:00Z` cutoff) physically isolates training, validation, and sealed final holdouts.
- **Look-ahead prevention:** Signals evaluate strictly on completed bars with next-bar-open fills; forming candles are never treated as closed signal candles.
- **Cost & benchmark realism:** Every experiment evaluates spread, slippage, round-turn commission, 1x–3x cost stress, and passive buy-and-hold excess.
- **Honest outcome reporting:** Prior historical breakout and MA crossover studies exhibited negative or falsified out-of-sample results; CONFLUENCE AI retains these findings openly rather than overfitting or cherry-picking.

See [docs/RESEARCH_METHODOLOGY.md](docs/RESEARCH_METHODOLOGY.md).

---

## Safety and Governance

1. **Real-money trading permanently prohibited** (`ACCOUNT_TRADE_MODE_REAL` forces `REAL_ACCOUNT_READ_ONLY`).
2. **Demo execution disabled by default** (`InpExecutionEnabled = false`; requires explicit single-intent grant after all 9 pre-grant activation gates pass).
3. **Localhost-only dashboard** (`127.0.0.1:8000` with `LoopbackOnly` middleware returning HTTP `403` to non-loopback requests; XAMPP Apache stopped).
4. **Zero LLM broker access** and zero autonomous modification of application source code.
5. **Protected data immutability:** Historical Parquet datasets, locked holdouts, and the `2,721` historical quarantined observation samples remain untouched.
6. **Public website isolation:** The GitHub Pages website is a 100% static showcase with zero broker controls, zero API keys, and zero connections to your local workstation.

See [docs/SECURITY.md](docs/SECURITY.md) and [docs/RISK_MANAGEMENT.md](docs/RISK_MANAGEMENT.md).

---

## Current Implementation Status

| Area | Verified State | Current Notes |
|---|---|---|
| Historical research, backtesting & 5-agent pipeline | **Implemented & Verified** | `12` registered datasets (`291,515` bars), deterministic backtester, Evidence Guard, `cep_v1.5.2`. |
| Unified 14-page V1.9+ Workspace | **Implemented & Verified** | Light/Dark Dorillo design system, `-70.4%` initial JS via lazy workspace chunks, `0` responsive overflows. |
| Official GitHub Pages Website & Remote CI | **Live & Verified (Distinct SHAs)** | Live website `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/` deployed via `.github/workflows/deploy-website.yml` (deployment `#8911248612`, **SHA `5fe28a2`**, `19/19` live assets HTTP `200`, `0` console errors); GitHub Actions CI `3/3` jobs green on `origin/main` (sanitized V1.9.2 fast-forward release verified locally and on remote CI). |
| Native MT5 Bridge (`v1.8.2` `.ex5`) & Dual-Engine Runtime | **Live Non-Executing Verified** | Verified continuously across 30-minute read-only, 15-minute shadow, and 15-minute production normalization sessions on operator-owned interactive MT5 (`InpExecutionEnabled = false`, Algo Trading off, `0` orders); fails closed (`DISCONNECTED`, Gates `#1/#4/#6/#10` blocked) whenever MT5 is closed or heartbeat is stale. |
| Phase 18 Activation Gates | **9 / 9 Pre-Grant Gates PASS · Gate #9 BLOCKED** | Windows Time (`W32Time`) recovery is **verified PASSED** (`AUTO_START`, `Leap 0`, `Stratum 5`, reconciled **`87` attempted / `85` valid / `2` timeouts** multi-source NTP `<= 0.237s`), and the locally authorized winter-only bounded clock policy (`metaquotes_demo_winter_only_bounded_v192_proposal`, hard expiry `2027-03-28T00:00:00Z`, **`summer_utc_plus_3_empirically_verified = False`**, `2,721` historical quarantined samples untouched, `0` grants, `0` orders) passed a genuine **15-minute (`907.24s`) live production validation** (`299/300` clean `10/10` clock & `9/9` pre-grant passes, `1/300` live fail-closed stale-quote rejection at `12.189s > 10s`, Engine A `468` permitted / `2` rejected). Gate `#5` indicates **risk-engine availability only**; **Gate `#9` remains BLOCKED** awaiting explicit operator approval bound to the final `ea_boot_id` + scoped unknown-cost buffer approval. |
| Controlled Single-Intent Demo Smoke Test | **Prepared / Blocked** | Explicit **`0.25%`** max planned-risk ceiling (*not* a guaranteed maximum realized loss), fail-closed unknown execution costs (`NO_TRADE_UNKNOWN_EXECUTION_COSTS`; default override disabled until separately approved), halt-first 6-step post-test cleanup protocol, strict post-trade isolation (`native_demo_infrastructure_test`); **zero** demo or real-money orders submitted. |
| V1.6.2 Matched Learning & V1.7.3 21-Arm Proposals | **Offline Verified / Pending Approval** | Ready in repository; awaiting separate execution authorization. |

See [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) and [docs/V1_9_2_PRE_EXECUTION_CLOSURE_REPORT.md](docs/V1_9_2_PRE_EXECUTION_CLOSURE_REPORT.md).

---

## Technology Stack

- **Quantitative Engine & Agents:** Python 3.12, Pandas, PyArrow (Parquet), Pydantic v2, pytest
- **Web Application:** Laravel 13 (PHP 8.3), Inertia.js, React 19, TypeScript, Tailwind CSS 4, Vite 7, MariaDB (or SQLite for portable/CI setups)
- **Native MT5 Bridge:** MQL5 (`MetaEditor64`), zero DLLs, pure-MQL5 RFC 2104 HMAC-SHA256
- **Public Website:** Standalone Vite 6 + React 19 + TypeScript static build deployed via GitHub Actions to GitHub Pages

---

## Quick Start

### 1. Clone & install Python environment
```powershell
git clone https://github.com/ivanleedorillo-ops/CONFLUENCE-AI.git
cd CONFLUENCE-AI
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Try Zero-Credential Synthetic Demo Mode (no MT5, MariaDB, or NVIDIA key required)
```powershell
.\.venv\Scripts\python.exe -m engine.cli --data-root .\data demo-run --bars 400 --seed 42
```

### 3. Install & build the local web workspace
```powershell
cd web
copy .env.example .env
composer install
php artisan key:generate
php artisan migrate
npm ci
npm run build
php artisan serve --host=127.0.0.1 --port=8000
```
Open **`http://127.0.0.1:8000`** in your local browser.

### 4. Run automated offline test suites
```powershell
# Python test suite
.\.venv\Scripts\python.exe -m pytest -q

# Laravel test suite (isolated SQLite :memory:)
cd web
php artisan test
npx.cmd tsc --noEmit
```

For full Windows 11, XAMPP MariaDB, optional NVIDIA NIM, and read-only MT5 bridge instructions, see [docs/LOCAL_OPERATION_GUIDE.md](docs/LOCAL_OPERATION_GUIDE.md) and [docs/MT5_INTEGRATION.md](docs/MT5_INTEGRATION.md).

---

## Documentation

| Document | Description |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Dual-engine architecture, provider abstraction, and data boundaries |
| [docs/RESEARCH_METHODOLOGY.md](docs/RESEARCH_METHODOLOGY.md) | Chronological splits, holdout protection, benchmarks, and cost sensitivity |
| [docs/MT5_INTEGRATION.md](docs/MT5_INTEGRATION.md) | Zero-DLL MQL5 bridge, 21-field HMAC-SHA256 IPC, and 5-ID tracking |
| [docs/DEMO_EXECUTION_RUNBOOK.md](docs/DEMO_EXECUTION_RUNBOOK.md) | Non-circular 10-point activation gates and controlled smoke-test procedure |
| [docs/CLOCK_RECOVERY_RUNBOOK.md](docs/CLOCK_RECOVERY_RUNBOOK.md) | Windows Time diagnostics, broker timestamp semantics, and DST policy |
| [docs/RISK_MANAGEMENT.md](docs/RISK_MANAGEMENT.md) | Deterministic sizing, strict volume-step flooring, and circuit breakers |
| [docs/MANUAL_INTERVENTION.md](docs/MANUAL_INTERVENTION.md) | Human MT5 override precedence and position ownership reconciliation |
| [docs/LOCAL_OPERATION_GUIDE.md](docs/LOCAL_OPERATION_GUIDE.md) | PowerShell supervisor scripts, headless operation, and shutdown behavior |
| [docs/WEBSITE_GUIDE.md](docs/WEBSITE_GUIDE.md) | Official GitHub Pages static website build, preview, and deployment guide |
| [docs/TESTING.md](docs/TESTING.md) | Complete Python, Laravel, frontend, and website verification guide |
| [docs/SECURITY.md](docs/SECURITY.md) | Credential isolation, loopback enforcement, and secret scanning |
| [CHANGELOG.md](CHANGELOG.md) | Full milestone changelog from V1.0 through V1.9.2 |

---

## Development Roadmap

- **Completed (V1.0 – V1.9.2):** Deterministic backtester, 5-agent Evidence Guard pipeline, multi-year Parquet library, adaptive memory + correction overlays, zero-DLL MQL5 bridge (`v1.8.2`), headless Engine A/B processes, 14-page Dorillo-aligned Unified Workspace, live GitHub Actions Pages website (SHA `5fe28a2`, `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/`), verified Windows Time recovery (`W32Time AUTO_START`, reconciled `87` attempted / `85` valid multi-source NTP `<= 0.237s`), genuine 15-minute shadow & 15-minute production winter-only clock normalization validations (`10/10` clock checks, `9/9` pre-grant gates passing, `summer_utc_plus_3_empirically_verified = False`, `2,721` historical quarantined samples untouched), fail-closed unknown execution costs, audited non-double-counted risk sizing, halt-first cleanup ordering, `0.25%` planned-risk cap, and Phase E post-trade infrastructure-test isolation.
- **Pending Operator Authorization:**
  1. Separate scoped authorization of conservative unknown-cost risk buffers (`$10/lot` commission, `$2/lot` broker fee, `25 pts/side` slippage; disabled by default) while broker commission/fees/slippage remain unexposed on MT5 `symbol_info`.
  2. Controlled single-intent native MT5 demo execution smoke test (Gate `#9` bound to the final post-toggle `ea_boot_id`, `0.25%` planned-risk cap, `0.01` lots, halt-first cleanup) — zero orders submitted until explicitly authorized.
  3. Execution of the frozen V1.7.3 (21-arm) and V1.6.2 matched learning-effectiveness proposals.

See [ROADMAP.md](ROADMAP.md) for detailed milestone history.

---

## Contribution and Collaboration

Contributions, independent quantitative audits, security reviews, and bug reports are welcome from software engineers, quantitative researchers, AI engineers, and students. Please review [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) before opening pull requests.

---

## Founder and Maintainer

**Ivan Lee Dorillo** — Founder & Maintainer of CONFLUENCE AI

- **Portfolio:** https://ivanleedorillo-ops.github.io/Dorillo-Portfolio/
- **GitHub:** https://github.com/ivanleedorillo-ops
- **Official Project Website:** https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/

---

## License and Financial Disclaimer

Licensed under the [Apache License 2.0](LICENSE).

> **Disclaimer:** CONFLUENCE AI is experimental, educational, and scientific research software provided "AS IS" without warranties of any kind. Nothing in this repository, application, or website constitutes financial advice, investment recommendations, or a guarantee of trading performance. Historical simulations, synthetic demonstrations, and demo-account tests do not predict or guarantee future market results. Real-money trading is permanently disabled by design.
