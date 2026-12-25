# Testing Guide

All automated tests run in isolated environments and NEVER modify or reset the MariaDB `confluence_ai` database.

## 1. Laravel Automated Tests (PHPUnit on SQLite `:memory:`)
```powershell
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan test
```
Test suites included:
- `tests/Unit/ResearchModelsTest.php` — instantiation, table mapping, integer PK + UUID config, relationships, mass-assignment lockout
- `tests/Feature/ResearchModelsPersistenceTest.php` — UUIDv7 generation, full relationship graph persistence, JSON/timestamp/decimal precision casts, nullable metric preservation, SQLite FK `restrictOnDelete`/`nullOnDelete`, unique constraints, credential-in-JSON blocking
- `tests/Feature/ResearchServicesTest.php` — path traversal rejection, checksum validation, versioned strategy immutability, experiment state machine & duplicate execution prevention, backtest arithmetic consistency, audit logging
- `tests/Feature/ResearchDashboardAndApiTest.php` — Inertia dashboard rendering, `/api/research/health`, strategy creation, mocked `PythonEngineBridge` end-to-end execution, UUID route resolution & 404 on invalid UUIDs

## 2. Python Automated Tests (`pytest` in Project `.venv`)
```powershell
cd C:\xampp\htdocs\CONFLUENCE-AI
.\.venv\Scripts\python.exe -m pytest -v
```
Test suites included:
- `tests/test_storage.py` — directory layout, atomic writes, overwrite protection, traversal/UNC/scheme blocking, raw vs processed separation
- `tests/test_data_validation.py` — UTC normalization, incomplete forming bar exclusion, duplicate/ordering/OHLC/timezone detection, non-fabricated gap reporting
- `tests/test_mt5_adapter.py` — read-only allowlist enforcement, forbidden trading call lockout, diagnostics without credentials
- `tests/test_features.py` — causal zero-future-leakage verification on SMA, EMA, RSI, ATR, Donchian, log returns
- `tests/test_backtesting_determinism.py` — bit-for-bit reproducibility, distinct XAUUSD vs EURUSD contract PnL arithmetic, nullable zero-trade/all-win metrics, drawdown risk halt
- `tests/test_strategies_and_leakage.py` — all 4 baselines verified causal + intentional leaky strategy caught
- `tests/test_validation_and_sensitivity.py` — chronological splits, OOS + benchmark comparison, cost sensitivity, walk-forward, full non-cherry-picked parameter scan, artifact persistence
- `tests/test_agents_and_memory.py` — NIM safety gate & retry/backoff, secret rejection in research memory, full 5-agent coordinator cycle

## 3. Frontend TypeScript & Production Build Verification
```powershell
cd C:\xampp\htdocs\CONFLUENCE-AI\web
npx.cmd tsc --noEmit
npm.cmd run build
```
