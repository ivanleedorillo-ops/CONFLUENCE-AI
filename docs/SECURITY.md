# Security & Safety Architecture (V1.1 + V1.2)

## Permanent V1.1 + V1.2 Invariants

1. **Strictly Research & Simulation Only**: Real broker orders, demo broker orders, live account mutation, and autonomous trading are permanently prohibited.
2. **Read-Only MT5 Enforcement**: `MT5ReadOnlyAdapter` allows only approved read-only APIs and raises `PermissionError` on any trading method (`order_send`, `order_check`, etc.).
3. **No Arbitrary AI Code Execution**: `StrategyResearcherAgent` selects exclusively from `STRATEGY_REGISTRY` (`buy_and_hold`, `ma_crossover`, `rsi_signal`, `breakout`) validated through Pydantic literals and parameter bounds.
4. **Zero Credential Exposure**:
   - `NVIDIA_NIM_API_KEY` is read strictly from server-side environment (`web/.env`) and passed to Python only via child process environment (`Process::env`), never via CLI arguments, browser props, logs, research memory, or audit events.
   - `RejectsCredentialsInJson` (Laravel), `_assert_no_secrets` (Python memory), `redact_outbound_payload`, and `sanitize_error_text` strip API keys, Bearer tokens, PEM keys, passwords, and local Windows file paths.
5. **Outbound Context Minimization & Approval Gate**:
   - External NVIDIA transmission is disabled by default (`CONFLUENCE_AI_PROVIDER=local`, `NVIDIA_NIM_ENABLED=false`).
   - Outbound calls require explicit user authorization (`allow_external_transmission=True`) and enforce a 16 KB context cap + array truncation so full historical candle histories are never sent externally.
6. **Path Traversal & Overwrite Protection**: `SafePathValidator` (PHP) and `ResearchStorage` (Python) reject `..`, null bytes, URI schemes, UNC paths, and paths escaping `E:\CONFLUENCE-DATA`.
7. **Background Worker Safety**: Disabled by default (`enabled=false`), refuses external NVIDIA calls (`allow_external_provider=false`), enforces bounded queue depth and session/daily budgets, and does NOT silently install Windows Task Scheduler tasks.

## Audited Host Security Finding — Apache / XAMPP Root Exposure

`C:\xampp\apache\conf\httpd.conf` sets `DocumentRoot "C:/xampp/htdocs"`. Because this repository resides under `C:\xampp\htdocs\CONFLUENCE-AI`, keep Apache stopped when running `php artisan serve --host=127.0.0.1 --port=8000`, OR obtain admin approval to configure a localhost-only VirtualHost pointing `DocumentRoot` strictly to `C:/xampp/htdocs/CONFLUENCE-AI/web/public` (never exposing `web/.env` or `.git`).
