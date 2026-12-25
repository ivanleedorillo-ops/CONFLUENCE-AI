# CONFLUENCE AI — Documentation

**Motto:** Imagine. Plan. Build.  
**Version:** V1 Research & Historical Simulation MVP  
**Status:** Local-First Research Platform Only — Live Broker Trading Permanently Disabled

## Purpose

CONFLUENCE AI is a local-first, AI-assisted historical market research and reproducible backtesting platform built for Windows 11 / XAMPP / Laravel 13 / React 19 / MariaDB / Python 3.12 / read-only MetaTrader 5.

It enforces strict epistemic separation between:
- **Historical facts** (validated UTC OHLCV datasets with SHA-256 checksums)
- **AI-generated hypotheses** (structured agent proposals, never verified facts)
- **Backtested results** (deterministic next-bar-open simulation outcomes)
- **Unverified assumptions** (spread/slippage/regime stationarity)
- **Future market uncertainty** (past historical performance never guarantees future returns)

## Documentation Index

- [ARCHITECTURE.md](./ARCHITECTURE.md) — System layers, storage separation, and component boundaries
- [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md) — MariaDB research schema, UUID routing, and FK policies
- [RESEARCH_METHODOLOGY.md](./RESEARCH_METHODOLOGY.md) — Anti-leakage, chronological OOS splits, walk-forward, and cost sensitivity
- [SECURITY.md](./SECURITY.md) — Safety invariants, secret protection, path validation, and Apache exposure remediation
- [TESTING.md](./TESTING.md) — Automated Laravel, Python, and TypeScript verification commands
- [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md) — Verified implemented features vs planned future work
- [ROADMAP.md](./ROADMAP.md) — Completed milestones and post-MVP roadmap
- [DECISIONS.md](./DECISIONS.md) — Architectural Decision Records (ADRs)

## Quick Start on Windows (PowerShell)

> Note: On systems where `C:\xampp\php` is not on the global PATH or PowerShell blocks `npm.ps1`, prefix PHP with `$env:PATH = "C:\xampp\php;$env:PATH"` and use `npm.cmd` / `npx.cmd`.

### 1. Python Research Engine Setup (Project-Local `.venv`)
```powershell
cd C:\xampp\htdocs\CONFLUENCE-AI
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Read-Only MT5 Diagnostics & 90-Day Historical Sync
```powershell
.\.venv\Scripts\python.exe -m engine.cli diagnostics
.\.venv\Scripts\python.exe -m engine.cli sync-mt5 --symbols XAUUSD EURUSD --timeframes M15 H1 H4 --days 90
```

### 3. Bootstrap Strategies, Agents & Register Datasets in MariaDB
```powershell
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan confluence:bootstrap-catalog
php artisan confluence:import-local-datasets
```

### 4. Run a Reproducible Baseline Backtest
```powershell
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan confluence:run-baseline XAUUSD H1 ma_crossover
```

### 5. Run the Local Research Dashboard
```powershell
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
npm.cmd run build
php artisan serve --host=127.0.0.1 --port=8000
```
Open `http://127.0.0.1:8000` in your browser.
