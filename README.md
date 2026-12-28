<p align="center">
  <img src="docs/assets/confluence-ai-banner.svg" alt="CONFLUENCE AI — Imagine. Plan. Build." width="100%" />
</p>

# CONFLUENCE AI

**Imagine. Plan. Build.**

**Founder & Maintainer:** Ivan Lee Dorillo  
**License:** Apache License 2.0  
**Release classification:** V1.9.0 — Unified Intelligence Workspace & MT5 Adaptive Trading Laboratory (8/10 Activation Gates Passing Live Non-Executing; Native Demo Smoke Test Awaiting Clock Activation & Operator Authorization)

[V1.9 Design System & Report](docs/V1_9_DESIGN_SYSTEM_AND_MODERNIZATION_REPORT.md) · [Native MT5 integration](docs/MT5_INTEGRATION.md) · [Demo execution runbook](docs/DEMO_EXECUTION_RUNBOOK.md) · [Risk management](docs/RISK_MANAGEMENT.md) · [Manual intervention](docs/MANUAL_INTERVENTION.md) · [Clock recovery](docs/CLOCK_RECOVERY_RUNBOOK.md) · [Local operation guide](docs/LOCAL_OPERATION_GUIDE.md)

> **Non-Negotiable V1.8 Safety Restrictions:** CONFLUENCE AI is an open-source, locally operated adaptive market research and trading laboratory. **Real-money broker execution is permanently prohibited (`REAL_ACCOUNT_READ_ONLY` only).** `MT5ReadOnlyAdapter` remains strictly read-only. Controlled native **demo** execution is isolated exclusively inside `engine/execution/gateway.py` + `mql5/ConfluenceAI_ExecutionBridge.mq5` (zero DLL imports, HMAC-SHA256 local file IPC, official `ACCOUNT_TRADE_MODE_DEMO` verification, account-bound time-limited `DemoSessionGrant`, verified 10-point clock/feed integrity gate, deterministic risk sizing, human MT5 override precedence, and zero LLM broker access). Past backtested or demo results never guarantee future returns.

*V1.7.3 historical studies & protected replay preserved:* [Protected historical execution](docs/HISTORICAL_EXECUTION_MODEL.md) · [Risk policy](docs/RISK_MANAGEMENT_POLICY.md) · [Strategy parity](docs/STRATEGY_PARITY.md) · [Experiment registry](docs/EXPERIMENT_REGISTRY.md) · [V1.7.2 study](docs/V1_7_2_TRAINING_STUDY.md) · [Frozen V1.6.2 learning protocol](docs/V1_6_2_LEARNING_EFFECTIVENESS_PLAN.md). Run `python -m pytest` for the offline suite. Set `CF_ARCHIVED_REGRESSIONS=1` with local `CF_PRIVATE_FIXTURES` for archive-only verification.

---

## Table of Contents

1. [Executive Overview](#1-executive-overview)
2. [Mission & Research Philosophy](#2-mission--research-philosophy)
3. [Problems CONFLUENCE AI Addresses](#3-problems-confluence-ai-addresses)
4. [Core Features](#4-core-features)
5. [Five-Agent Architecture](#5-five-agent-architecture)
6. [Adaptive Research Memory](#6-adaptive-research-memory)
7. [Historical Market Library](#7-historical-market-library)
8. [Deterministic Backtesting Engine](#8-deterministic-backtesting-engine)
9. [Scientific Research Methodology](#9-scientific-research-methodology)
10. [Historical Exposure & Holdout Protection](#10-historical-exposure--holdout-protection)
11. [Technology Stack](#11-technology-stack)
12. [System Architecture Diagrams](#12-system-architecture-diagrams)
13. [Application Interface & Synthetic Demo Mode](#13-application-interface--synthetic-demo-mode)
14. [System Requirements](#14-system-requirements)
15. [Windows Installation Guide](#15-windows-installation-guide)
16. [Environment Configuration](#16-environment-configuration)
17. [Database Setup](#17-database-setup)
18. [Python Environment Setup](#18-python-environment-setup)
19. [Optional NVIDIA NIM Provider Configuration](#19-optional-nvidia-nim-provider-configuration)
20. [Optional Read-Only MetaTrader 5 Configuration](#20-optional-read-only-metatrader-5-configuration)
21. [Running the Application](#21-running-the-application)
22. [Running Automated Tests](#22-running-automated-tests)
23. [Research Safety Controls](#23-research-safety-controls)
24. [Known Limitations](#24-known-limitations)
25. [Development Roadmap](#25-development-roadmap)
26. [Contribution Guidelines](#26-contribution-guidelines)
27. [Sponsorship & Collaboration Opportunities](#27-sponsorship--collaboration-opportunities)
28. [License & Financial Disclaimer](#28-license--financial-disclaimer)

---

## 1. Executive Overview

**CONFLUENCE AI** is an open-source, local-first, multi-agent AI market research laboratory designed for historical market analysis, deterministic backtesting, adaptive research memory, strategy experimentation, and scientific evaluation.

The platform combines a **Python 3.12 deterministic quantitative backtesting engine** with a **five-agent structured reasoning pipeline** (capable of running 100% offline deterministically or optionally connecting to NVIDIA NIM under strict per-job authorization grants and hard token budgets) and a **Laravel 13 + Inertia.js + React 19 + TypeScript** local research dashboard.

---

## 2. Mission & Research Philosophy

CONFLUENCE AI's core mission is **to make sophisticated AI-assisted quantitative market research more accessible to independent traders, researchers, students, and developers**—without sacrificing scientific discipline, reproducibility, or safety.

Every output in CONFLUENCE AI explicitly separates five epistemic categories:

- **Historical facts:** Checksummed OHLCV bars, data quality findings, trade ledgers, and deterministic simulation statistics.
- **AI-generated hypotheses:** Falsifiable market hypotheses and critiques bounded by strict Pydantic JSON schemas.
- **Backtested simulation results:** Reproducible `next-bar-open` simulations with explicit spread, slippage, and commission modeling.
- **Unverified assumptions & limitations:** Unmodeled overnight swap/financing carry, broker spread artifacts, multiple-testing risk, and sample limits.
- **Future market uncertainty:** Historical simulation metrics never prove live trading profitability.

CONFLUENCE AI is **not** a proven profitable trading bot, an investment advisory service, or an automated broker execution platform.

---

## 3. Problems CONFLUENCE AI Addresses

Independent quantitative research and LLM-assisted trading experiments routinely fail for predictable reasons:

1. **Silent Look-Ahead & Holdout Leakage:** Iterating repeatedly over the same historical window until a strategy looks profitable, then treating that window as "out-of-sample."
2. **LLM Hallucinated Mathematics:** Allowing language models to calculate P&L, drawdowns, exposure percentages, or commission costs—or to reverse benchmark comparisons in prose.
3. **Conflating Infrastructure Errors with Strategy Failure:** Treating an API timeout, HTTP 502 error, or schema rejection as evidence about market behavior.
4. **Unbounded AI Spending & Silent Retries:** Runaway token loops, hidden retries, or leaked credentials in browser APIs and logs.
5. **Lack of Reproducibility:** Unpinned seeds, undocumented transaction-cost assumptions, and mutable experiment histories that overwrite prior failures.

---

## 4. Core Features

- **100% Offline Deterministic Mode & Portable Synthetic Demo:** Run the entire research workflow, backtester, evidence guard, and adaptive memory engine with zero API keys and zero broker connections (`python -m engine.cli demo-run`).
- **Deterministic Next-Bar-Open Backtesting:** Bid/ask spread execution, configured fallback spreads on unreliable zero-spread bars, slippage, round-turn commission, immutable directional modes (`bidirectional`, `long_only`, `short_only`), and optional strictly causal ATR stop-loss.
- **Five-Agent Research Workflow & Deterministic Evidence Guard:** Structured schemas with contradiction rejection for numerical sign reversals, unit/scaling mistakes, spread-artifact misinterpretations, invented evidence references, and unsupported causal claims.
- **Compact Evidence Protocol (`cep_v1.5.2`) & Adaptive Cycle Budget Planner (`v1.6`):** Compact agent-facing digests with hard pre-call token reservations, zero automatic external retries, and explicit terminal planner accounting.
- **Adaptive Research Intelligence (V1.6):**
  - Append-only research memory with correction overlays and per-record quarantine hygiene (`agents/adaptive_retrieval.py`).
  - Two-axis Failure Recognition Engine separating 8 infrastructure failure codes from 13 quantitative weakness codes (`agents/failure_taxonomy.py`).
  - Append-only Hypothesis Ledger requiring explicit operator approval (`agents/hypothesis_ledger.py`).
  - Auditable 10-factor Deterministic Experiment Prioritizer (`agents/prioritizer.py`).
  - Directed Acyclic Strategy Lineage Registry with canonical experiment fingerprinting and duplicate prevention (`agents/strategy_lineage.py`).
  - Benchmark-relative evaluation suite (`backtesting/benchmarks.py`), immutable Trial Registry + Deflated Sharpe Ratio / Holm-adjusted diagnostics (`agents/multiple_testing.py`), and versioned Financing Sensitivity Architecture (`backtesting/financing.py`).
  - Three-group Learning-Effectiveness comparison framework (`agents/learning_framework.py`) and read-only Adaptive Research Dashboard (`AdaptiveResearchCenter.tsx`).
- **Scoped Single-Job External Authorization & Bounded Background Worker:** Disabled by default; requires an explicit single-job cryptographic fingerprint grant, global concurrency lock, cross-process queue lock, and emergency stop support.

---

## 5. Five-Agent Architecture

CONFLUENCE AI enforces a strict separation between **deterministic quantitative calculation** (Python) and **structured analytical reasoning** (local deterministic agents or opt-in NVIDIA NIM LLM calls):

| Step | Component | Responsibility | Data Access Boundary |
| --- | --- | --- | --- |
| 1 | **Agent 1 — Market Analyst** | Analyzes training-partition statistical features to propose a falsifiable hypothesis with valid machine-readable evidence references. | Training partition only (plus verified eligible prior memory). |
| 2 | **Agent 2 — Strategy Researcher** | Maps the hypothesis onto an **approved strategy template** (`ma_crossover`, `breakout`, `rsi_signal`, `buy_and_hold`) with bounded parameters (or pinned parameters). Zero arbitrary code generation. | Training-only digest + Analyst digest. |
| 3 | **Agent 3 — Risk Analyst** | Audits position sizing, notional-to-equity exposure, per-lot vs. per-position commission, spread artifacts, stop-loss absence, and tail-risk assumptions using authoritative Python financial facts. | Training-only digest + authoritative financial exposure facts. |
| 4 | **Deterministic Backtesting Engine** | Computes all fills, spreads, slippage, commissions, equity curves, drawdowns, walk-forward folds, cost sensitivity, and benchmark comparisons in pure Python. | Authorized training + validation partitions (**holdout physically excluded**). |
| 5 | **Agent 4 — Backtest Reviewer** | Critiques validation outcomes relative to benchmarks, flags overfitting and walk-forward instability, and rejects unsupported claims. | Training + validation compact evidence digest only. |
| 6 | **Agent 5 — Research Coordinator** | Synthesizes cross-agent evidence and disagreements into an auditable decision and bounded next research recommendation. | Compact digests across Agents 1–4 + deterministic metrics. |

> **Critical Clarification:** Adaptive learning in CONFLUENCE AI happens through **application-level structured research memory, failure taxonomies, lineage tracking, and controlled experimental feedback**—**never** by retraining or fine-tuning neural-network weights, and **never** by allowing agents to modify application source code.

---

## 6. Adaptive Research Memory

Research memory is stored locally in append-only JSONL ledgers (`research_memory/memory_log.jsonl`, `research_memory/memory_corrections.jsonl`, `research_memory/hypotheses.jsonl`, `research_memory/lineage.jsonl`, `research_memory/trial_registry.jsonl`):

- **Original Records Preserved Byte-for-Byte:** Corrections never silently mutate history; instead, append-only correction overlays refine provenance, reclassify provider errors, or quarantine defective findings.
- **Individual Record Eligibility:** Even inside a degraded cycle, every record is audited individually across 7 rules (complete provenance, valid evidence references, analytical validity, compatible partition scope, authoritative finalization, zero unresolved contradictions, explicit fallback provenance).
- **Separate Evidence Provenance Timestamps:** Distinguishes `source_archive_period`, `actual_evidence_period` (so training-only findings never inherit archive end dates), `evidence_availability_utc`, and `research_creation_utc`.
- **10 Distinct Adaptive Categories:** `verified_observation`, `research_hypothesis`, `strategy_specification`, `risk_finding`, `deterministic_outcome`, `infrastructure_failure`, `strategy_weakness`, `rejected_hypothesis`, `validated_research_lesson`, and `research_decision`.

---

## 7. Historical Market Library

The Historical Market Library (`engine/data/market_library.py`) manages immutable Parquet archives with SHA-256 checksums, dataset quality diagnostics, scheduled closure vs. unexpected gap classification, spread-reliability audits (flagging zero-spread broker feed artifacts), cross-dataset overlap detection, causal regime indicators, and a persistent Historical Exposure Registry.

*Note: Proprietary broker Parquet archives are excluded from this repository via `.gitignore`. Use the built-in synthetic demo generator or import your own permitted local historical data via read-only MT5.*

---

## 8. Deterministic Backtesting Engine

Implemented in `backtesting/simulator.py`, `backtesting/strategies/baselines.py`, `backtesting/validation.py`, `backtesting/benchmarks.py`, and `backtesting/financing.py`:

- **Execution Semantics:** Strictly `next_bar_open` (bar `t` causal signals execute at bar `t+1` open; verified by look-ahead mutation probes).
- **Bid/Ask & Costs:** Longs enter at `ASK` (`open + spread + slippage`) and exit at `BID - slippage`; shorts enter at `BID - slippage` and cover at `ASK`. Zero-spread bars automatically substitute the configured fallback spread and disclose the substitution to all agents.
- **Immutable Directional Modes:** `bidirectional`, `long_only`, and `short_only` (preserving backward compatibility with legacy `allow_short`, while explicitly rejecting conflicting configs).
- **Optional Causal ATR Stop-Loss:** Wilder ATR computed strictly from bars `<= t-1`, conservative gap-through fill pricing, deterministic `conservative_stop_first` same-bar SL/TP ambiguity resolution, and immediate post-stop re-entry suppression. Legacy results remain unchanged when disabled.
- **Benchmark-Relative & Financing Sensitivity Modules:** Evaluates passive long, cash/zero-return, simulated passive short, and exposure-matched benchmarks alongside versioned overnight-rollover sensitivity scenarios without retroactively fabricating historical broker swap rates.

---

## 9. Scientific Research Methodology

Detailed validation results and limitations are documented in [docs/RESEARCH_METHODOLOGY_AND_VALIDATION.md](docs/RESEARCH_METHODOLOGY_AND_VALIDATION.md) and [docs/FINANCING_REALISM_ASSESSMENT.md](docs/FINANCING_REALISM_ASSESSMENT.md).

### Verified Historical Reference (Multi-Year `XAUUSD H1` MA Crossover 20/60)

Under protocol `chronological_pre_exposure_60_20_20` (cutoff `2026-09-28T00:00:00Z`, `22,388` evaluated bars, fixed `0.02` lots, `$10,000` initial simulated equity, seed `42`):

- **Combined Train + Validation Net Profit:** `+$1,541.98` (`+15.42%` cumulative simulated return)
- **Completed Trades:** `406` | **Profit Factor:** `1.1851` | **Maximum Drawdown:** `10.85%`
- **Standalone Training Net P&L:** `-$79.98` | **Standalone Validation Net P&L:** `+$1,571.44`
- **Validation Passive Buy-and-Hold Benchmark:** `+$2,531.42` (strategy **underperformed benchmark by `-$959.98`**)
- **Protected Final Holdout (`5,598` bars):** `holdout_evaluated = false` (**LOCKED**)

> **Equally Prominent Caveats:** This is previously evaluated historical evidence, not independent profitability proof. Standalone training was negative (`-$79.98`), validation trailed passive long gold by `-$959.98`, historical overnight financing/swap costs are unmodeled, the final 20% holdout remains locked, and full 5/5 external multi-agent reliability remains unestablished (`V1.5.3` completed degraded at 4/5 due to a transient HTTP 502 error).

---

## 10. Historical Exposure & Holdout Protection

- **Physical Partition Enforcement:** `chronological_pre_exposure_60_20_20` slices DataFrames strictly before feature extraction, backtesting, and digest generation—never merely tagging metadata.
- **Locked Protected Holdouts:** Protected holdout partitions are excluded from charts, quality summaries, backtests, and memory retrieval until a separate formally governed validation protocol authorizes a single-use unlock.
- **Cross-Dataset Overlap Detection:** Distinct dataset UUIDs covering overlapping date ranges are explicitly flagged so previously inspected periods can never be relabeled as "unseen."

---

## 11. Technology Stack

- **Quantitative Engine & Multi-Agent Runtime:** Python 3.12, NumPy, pandas, PyArrow (Parquet), Pydantic v2, httpx, pytest
- **Web Application & Orchestration:** Laravel 13, PHP 8.3, MariaDB / SQLite (portable default for local & CI), Inertia.js v3
- **Frontend Dashboard:** React 19, TypeScript, Tailwind CSS 4, Vite 7
- **Optional Integrations (Disabled by Default):** NVIDIA NIM OpenAI-compatible HTTPS API (server-side opt-in), MetaTrader 5 Python API (Windows-only, strictly read-only)

---

## 12. System Architecture Diagrams

### End-to-End Scientific Research Workflow

```mermaid
flowchart LR
    HML["Historical Market Library<br/>(Immutable Parquet + SHA-256)"] --> MEM["Verified Research Memory<br/>(Overlays + Temporal/Holdout Guard)"]
    MEM --> A1["Agent 1: Market Analyst<br/>(Training-Only Digest)"]
    A1 --> A2["Agent 2: Strategy Researcher<br/>(Approved Templates Only)"]
    A2 --> A3["Agent 3: Risk Analyst<br/>(Authoritative Financial Facts)"]
    A3 --> BT["Deterministic Backtesting Engine<br/>(Python next-bar-open; Holdout Locked)"]
    BT --> A4["Agent 4: Backtest Reviewer<br/>(Benchmark & Overfitting Audit)"]
    A4 --> A5["Agent 5: Research Coordinator<br/>(Evidence Synthesis)"]
    A5 --> EVAL["Scientific Evaluation<br/>(Benchmarks, Walk-Forward, DSR/Holm)"]
    EVAL --> FIN["Research Memory Finalization<br/>(Per-Record Quarantine Hygiene)"]
    FIN --> HYP["Adaptive Hypothesis Ledger<br/>(Append-Only; Approval Required)"]
```

### Local-First Safety & Authorization Boundary

```mermaid
flowchart TD
    UI["Localhost Dashboard<br/>(127.0.0.1:8000 • React 19 + Inertia)"] --> LAR["Laravel 13 Services<br/>(SafePathValidator + Secret Redaction)"]
    LAR --> BRIDGE["PythonEngineBridge<br/>(Bounded Timeouts • Minimal Env)"]
    BRIDGE --> DET["100% Offline Deterministic Engine<br/>(Default Mode • Zero External Calls)"]
    BRIDGE --> GATE{"Scoped External Grant +<br/>Hard Budget Ledger +<br/>Emergency Stop Inactive?"}
    GATE -- "No (Default)" --> DET
    GATE -- "Explicit Single-Job Grant Only" --> NIM["Opt-In NVIDIA NIM HTTPS<br/>(Zero Retries • Compact Digests Only)"]
    DET --> STORE["Configurable Local Data Root<br/>(CONFLUENCE_DATA_ROOT or ./data)"]
    MT5["Optional Read-Only MT5<br/>(Windows Historical Bars Only)"] -. "NO Orders Ever" .-> STORE
```

---

## 13. Application Interface & Synthetic Demo Mode

The local dashboard (`http://127.0.0.1:8000`) provides dedicated tabs for **Overview & Visualizations** (SVG equity curves, drawdown charts, trade markers, cost sensitivity, out-of-sample comparisons), **Historical Market Library**, **AI Experimentation Lab**, **Background Control Center**, and **Adaptive Research** (V1.6).

To inspect the complete research workflow **without any API key, broker terminal, or proprietary dataset**, run the built-in deterministic synthetic demonstration mode:

```powershell
# Runs a complete 5-agent local deterministic cycle on synthetic OHLCV data
# inside an isolated temporary data root (zero external network calls)
.\.venv\Scripts\python.exe -m engine.cli --data-root .\demo_data demo-run --bars 400 --seed 42
```

On Linux / macOS:

```bash
./.venv/bin/python -m engine.cli --data-root ./demo_data demo-run --bars 400 --seed 42
```

The command generates synthetic XAUUSD-like H1 OHLCV bars, enforces locked 60/20/20 chronological boundaries, executes all five local deterministic agents + deterministic backtesting, writes verified research memory, and prints the JSON Adaptive Research overview summary (with unexecuted AI comparisons transparently marked `"Not evaluated"`).

---

## 14. System Requirements

- **Operating System:** Windows 11 / 10 (primary; required for optional read-only MT5) or Linux / macOS (full Python engine, Laravel web app, synthetic demo, and tests supported without MT5)
- **Python:** 3.12+
- **PHP:** 8.3+ with Composer 2.x
- **Node.js:** 20+ (with npm)
- **Database:** SQLite (zero-config portable default) or MariaDB / MySQL (e.g., via XAMPP on Windows)
- **Git:** 2.40+

---

## 15. Windows Installation Guide

```powershell
# 1. Clone the repository
git clone https://github.com/ivanleedorillo-ops/CONFLUENCE-AI.git
cd CONFLUENCE-AI

# 2. Set up the Python 3.12 virtual environment
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Configure and install the Laravel + React web application
cd web
copy .env.example .env
composer install
php artisan key:generate
npm install
npm run build
```

> **Existing Windows / XAMPP Installations:** CONFLUENCE AI automatically preserves compatibility with `C:\xampp\htdocs\CONFLUENCE-AI` and `E:\CONFLUENCE-DATA` when `CONFLUENCE_DATA_ROOT` is set or `E:\CONFLUENCE-DATA` exists locally, while defaulting cleanly to `<repo-root>/data` on fresh portable checkouts.

---

## 16. Environment Configuration

Copy `.env.example` (root reference) and `web/.env.example` to `web/.env`. Key settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `CONFLUENCE_DATA_ROOT` | *(blank -> `<repo>/data`)* | Portable directory for local datasets, memory, experiments, and checkpoints |
| `CONFLUENCE_PYTHON_BIN` | *(auto-detected `.venv`)* | Explicit path to the Python 3.12 executable |
| `CONFLUENCE_AI_PROVIDER` | `local` | Default research provider (`local` = 100% offline deterministic) |
| `CONFLUENCE_BACKGROUND_WORKER_ENABLED` | `false` | Keeps the background worker disabled unless explicitly enabled |
| `CONFLUENCE_STORAGE_QUOTA_MB` | `2048` | Local research storage quota guard |
| `NVIDIA_NIM_ENABLED` | `false` | Master switch for optional external NVIDIA NIM requests |
| `NVIDIA_NIM_API_KEY` | *(empty)* | Server-side only secret; never exposed to browser/React/logs |
| `NVIDIA_NIM_MODEL` | `qwen/qwen4-35b-a3b` | Configured model identifier when external mode is opted in |
| `NVIDIA_NIM_TIMEOUT_SECONDS` | `120` | Per-request HTTPS timeout |
| `NVIDIA_NIM_MAX_RETRIES` | `0` | Zero automatic external retries |
| `NVIDIA_NIM_DAILY_REQUEST_BUDGET` | `50` | Daily request cap in the shared budget ledger |
| `NVIDIA_NIM_DAILY_TOKEN_BUDGET` | `60000` | Daily token cap in the shared budget ledger |

---

## 17. Database Setup

### Option A — Portable SQLite (Default)

```powershell
cd web
New-Item -ItemType File -Path database\database.sqlite -Force | Out-Null
php artisan migrate
```

### Option B — MariaDB / MySQL (e.g., XAMPP)

Create a local database (e.g., `confluence_ai`) and dedicated non-root user, update `DB_CONNECTION=mariadb`, `DB_HOST=127.0.0.1`, `DB_PORT=3306`, `DB_DATABASE`, `DB_USERNAME`, and `DB_PASSWORD` in `web/.env`, then run:

```powershell
cd web
php artisan migrate
```

---

## 18. Python Environment Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m engine.cli --data-root .\demo_data demo-run
```

`requirements.txt` and `pyproject.toml` scope `MetaTrader5` to `sys_platform == "win32"`, allowing clean installation on Linux and macOS without Windows-only wheels.

---

## 19. Optional NVIDIA NIM Provider Configuration

External LLM inference is **disabled by default** and is strictly optional:

1. Obtain your own NVIDIA NIM API key directly from NVIDIA.
2. Add `NVIDIA_NIM_API_KEY` to your local (untracked) `web/.env` and set `NVIDIA_NIM_ENABLED=true`.
3. Never commit `.env` files or expose keys in browser assets, logs, or screenshots.
4. Background external research additionally requires an explicit single-job scoped grant (`worker-issue-grant --confirm-single-job-external-grant`) bound to the exact job UUID, configuration fingerprint, model, request cap, token cap, and TTL.

---

## 20. Optional Read-Only MetaTrader 5 Configuration

On Windows, users with a locally installed MetaTrader 5 terminal may use CONFLUENCE AI's read-only historical ingestion module (`engine/data/mt5_adapter.py`):

- Only permitted read-only historical bar/symbol inspection calls are implemented.
- Order placement (`order_send`), order modification, position closing, and live/demo trading functions are **absent and guarded by automated regression tests**.
- Broker datasets remain strictly inside your local `CONFLUENCE_DATA_ROOT` and are never committed to Git.

---

## 21. Running the Application

Serve the dashboard on **localhost only** (`127.0.0.1`)—do not expose local research servers to LAN or public interfaces (and keep Apache/public listeners stopped on local Windows setups):

```powershell
cd web
php artisan serve --host=127.0.0.1 --port=8000
```

Open `http://127.0.0.1:8000` in your browser.

---

## 22. Running Automated Tests

All automated tests run **100% offline** using synthetic fixtures and mocked HTTP transports (zero live NVIDIA API calls, zero broker connections):

```powershell
# Python quantitative, multi-agent, safety, and V1.6 test suite (126 tests verified)
.\.venv\Scripts\python.exe -m pytest -v

# Laravel feature & unit test suite (38 tests, 433 assertions verified)
cd web
php artisan test

# TypeScript static validation & Vite production bundle
npx tsc --noEmit
npm run build
```

Verified local baseline at V1.6 publication: **164 automated tests passing (`126` Python + `38` Laravel)**, `0` TypeScript errors, clean Vite production build.

---

## 23. Research Safety Controls

- **Research & Simulation Only:** Broker execution permanently prohibited across Python engine, Laravel controllers, React UI, and Evidence Guard prose checks.
- **Scoped Single-Job Grants:** External background inference requires non-reusable, fingerprint-locked grants revoked automatically upon completion, degradation, error, timeout, cancellation, or emergency stop.
- **Hard Token & Request Budgets:** Shared cross-process budget ledger with pre-call reservation, zero automatic retries, unresolved-timeout tracking, and late-response reconciliation.
- **Atomic Concurrency & Queue Locks:** Cross-process file locking with active-PID heartbeat fencing prevents overlapping jobs or stale queue overwrites.
- **Emergency Stop:** One-click/CLI kill switch blocks all subsequent external requests and worker claims immediately.
- **Strict Secret Redaction:** API keys are rejected from database JSON columns, stripped from outbound payloads, redacted from error logs, and never serialized to Inertia/React props.

---

## 24. Known Limitations

- **Independent Profitability Unestablished:** No strategy has passed untouched holdout validation or prospective out-of-sample live-data evaluation.
- **Unmodeled Historical Financing / Swap Carry:** Multi-day overnight rollover charges are not present in MT5 OHLCV bars (modeled only via labeled sensitivity scenarios in `backtesting/financing.py`).
- **Broker Spread Artifacts & Simplified Microstructure:** Zero-spread bar artifacts require configured fallback spread substitution; order-book depth, partial fills, requotes, and broker margin liquidations are not modeled.
- **External LLM Reliability:** Multi-agent external runs depend on upstream gateway availability and strict schema adherence (V1.5.3 completed `completed_degraded` at 4/5 due to a transient provider HTTP 502).
- **Adaptive Learning Effectiveness Not Yet Empirically Proven:** The three-group comparison (Deterministic vs. Memory-Off AI vs. Memory-On AI) and four-arm gold directional ablation are implemented and predeclared, but **Not evaluated** in production yet.
- **Local-First Single-Host Architecture:** Designed for local developer/researcher workstations rather than multi-tenant cloud hosting.

---

## 25. Development Roadmap

See [ROADMAP.md](ROADMAP.md) for completed milestones and outstanding validation gates.

---

## 26. Contribution Guidelines

Contributions from researchers, engineers, and reviewers are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and [SECURITY.md](SECURITY.md) before opening an issue or pull request.

Pull requests must preserve all deterministic regressions, maintain 100% offline test execution, and uphold the permanent ban on broker order execution.

---

## 27. Sponsorship & Collaboration Opportunities

CONFLUENCE AI invites collaboration from:

- Independent traders
- Quantitative researchers
- Software developers
- AI engineers
- Data scientists
- Academic researchers
- Open-source contributors
- Potential research sponsors

> CONFLUENCE AI welcomes collaboration and sponsorship to support open-source AI research infrastructure, historical market-data acquisition, computational resources, software reliability, and scientific strategy evaluation.

Any future sponsorship or collaboration is strictly intended for **open-source software development and scientific research infrastructure**—never for pooled trading capital, managed accounts, investment solicitations, or promised financial returns. To discuss research collaboration or open-source sponsorship, please open an issue or discussion in this GitHub repository.

---

## 28. License & Financial Disclaimer

### License

Copyright 2026 **Ivan Lee Dorillo**.

CONFLUENCE AI is licensed under the **Apache License, Version 2.0**. See [LICENSE](LICENSE), [NOTICE](NOTICE), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for complete terms and third-party dependency attributions.

### Financial & Scientific Disclaimer

CONFLUENCE AI is provided strictly for **educational, scientific, and historical simulation research purposes** under the Apache License 2.0 ("AS IS", without warranty of any kind). Nothing in this repository, its documentation, its simulated backtests, or its AI-generated hypotheses constitutes financial advice, investment advice, trading recommendations, or a solicitation to buy or sell any financial instrument. Simulated historical performance is subject to hindsight bias, unmodeled costs, regime change, and statistical noise, and **does not guarantee future results**. Users assume sole responsibility for compliance with all applicable laws, broker terms, and data licenses.
