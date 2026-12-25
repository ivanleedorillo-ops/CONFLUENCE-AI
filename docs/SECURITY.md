# Security & Safety Architecture

## Non-Negotiable V1 Invariants

1. **Research & Simulation Only**: Live order execution, demo order placement, broker trade modification, and account mutation are permanently disabled.
2. **Strict MT5 Read-Only Allowlist**: `MT5ReadOnlyAdapter` enforces an explicit method allowlist (`initialize`, `shutdown`, `version`, `terminal_info`, `symbol_info`, `symbol_select`, `copy_rates_range`, `copy_rates_from_pos`, `last_error`) and raises `PermissionError` for any trading method (`order_send`, `order_check`, etc.). Diagnostics omit account logins, passwords, and balances.
3. **No Arbitrary AI Code Execution**: Research agents select exclusively from audited baseline strategy identifiers registered in `STRATEGY_REGISTRY`; untrusted AI-generated Python code is never executed.
4. **No Credentials in Database JSON or Research Memory**:
   - All 6 Eloquent models enforce `protected $guarded = ['*']` (strict protection against mass assignment).
   - `RejectsCredentialsInJson` blocks credential-like keys (`password`, `api_key`, `secret`, `private_key`, `token`, `authorization`) and secret value patterns (`nvapi-`, `sk-`, `ghp_`, `Bearer `, PEM keys, credentialed DSNs) on save while allowing safe metric keys (`max_tokens`, `total_tokens`).
   - `ResearchMemoryStore` enforces the same secret-rejection guard before appending to `memory_log.jsonl`.
5. **Path Traversal & Overwrite Protection**:
   - Both PHP (`SafePathValidator`) and Python (`ResearchStorage`) reject `..`, null bytes, URI schemes (`file://`, `phar://`), UNC network shares, and any resolved path escaping `E:\CONFLUENCE-DATA`.
   - Historical research files use atomic write-via-temp + `os.replace()` and refuse silent overwrites by default.
6. **External LLM Authorization Gate**:
   - `NvidiaNimProvider` is disabled by default (`NVIDIA_NIM_ENABLED=false`) and refuses external transmission unless `allow_external_transmission=True` is explicitly granted.
   - Credentials are read strictly from environment variables and never logged.
7. **Command Injection Prevention**:
   - `PythonEngineBridge` invokes `.venv\Scripts\python.exe` with explicit argument arrays (`Process::run([...])`) — never interpolated shell strings — and passes JSON parameters Base64-encoded (`--params-b64`).

## Audited Host Security Finding — Apache / XAMPP Root Exposure

During Phase 0 audit, `C:\xampp\apache\conf\httpd.conf` was found configured with:
```apache
DocumentRoot "C:/xampp/htdocs"
```
Because this repository resides at `C:\xampp\htdocs\CONFLUENCE-AI`, running XAMPP Apache with the default `DocumentRoot` would expose the Laravel project root (including `web/.env` and `.git`) over `http://localhost/CONFLUENCE-AI/...`.

### Recommended Remediation (Requires Host Admin Approval)
1. **Preferred**: Serve the local app exclusively via `php artisan serve --host=127.0.0.1 --port=8000` while keeping Apache stopped, **OR** configure an explicit localhost-only Apache `<VirtualHost 127.0.0.1:80>` pointing `DocumentRoot` strictly to `C:/xampp/htdocs/CONFLUENCE-AI/web/public` (and move the repo outside `htdocs` or deny direct access to `C:/xampp/htdocs/CONFLUENCE-AI` outside `web/public`).
2. Never expose the Laravel project root or `.env` through Apache on any network interface.
