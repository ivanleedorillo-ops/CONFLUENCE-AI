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

## V1.4.1 Autonomous Research Safety Hardening Invariants

1. **Single-Job Scoped External Authorization (`agents/external_grants.py`)**:
   - Unrestricted global `allow_external_provider` is permanently disabled (`False`).
   - External NVIDIA background execution requires a persistent, non-transferable, non-reusable `SingleJobExternalGrant` bound to one `job_id`, one immutable `config_fingerprint`, model, dataset SHA-256, strategy/params, request/token caps, and TTL.
   - Validated at all 6 checkpoints (before claim, before credential forwarding in Laravel, before provider init, before budget reservation, immediately before every HTTP request, and during crash recovery) and auto-revoked on completion, degraded completion, failure, cancellation, interruption, timeout, overshoot, expiry, config tamper, or emergency stop.
2. **Active-Process-Safe Worker Locking & PID-Reuse Defense (`agents/process_lock.py`)**:
   - `worker.lock` records `(owner_id, worker_id, hostname, pid, process_create_time, job_id, acquired_at_utc, heartbeat_utc)`.
   - Uses Win32 `OpenProcess` + `GetExitCodeProcess` + `GetProcessTimes` exact 100ns process creation timestamps to distinguish `alive`, `dead`, `pid_reused`, and `unverifiable`. Fails CLOSED when process identity is `alive` or `unverifiable`.
   - Independent daemon `LockHeartbeatThread` refreshes heartbeats during slow 120s HTTP calls; only the current `owner_id` may refresh or release the lock.
3. **Deadlock-Free Lock Acquisition Hierarchy**:
   - **Level 1**: `checkpoints/worker.lock` (`WorkerLockManager`)
   - **Level 2**: `checkpoints/.shared_budget.lock` (`SharedBudgetLedger` — global `max_concurrent_experiments = 1` across manual Lab, background worker, CLI, and Laravel queue jobs)
   - **Level 3**: `checkpoints/.external_grant.lock` (`ExternalGrantStore`)
4. **Crash-Safe Budget Accounting & Fail-Closed Ledger (`agents/budget_ledger.py`)**:
   - Persists per-request `request_id` BEFORE HTTP dispatch; moves interrupted/timed-out calls into `unresolved_requests` (never assumed 0 tokens, never auto-released, never auto-retried).
   - Reconciles `logs/nim_usage_telemetry.json` idempotently once per UTC day without modifying original telemetry files or double-counting.
   - Corrupted ledger JSON raises `CorruptedBudgetLedgerError` and blocks all new external execution until resolved.
5. **Laravel Subprocess Timeout Hierarchy & Scoped Credential Isolation**:
   - Strict ordering: `120s` NVIDIA request < `660s` job deadline < `720s` Laravel subprocess < `780s` Laravel queued job (`RunLabExperimentJob`, `RunBackgroundWorkerTickJob`, `$tries = 1`) < `900s` database queue `retry_after`.
   - `NVIDIA_NIM_API_KEY` is forwarded to `worker-tick` ONLY when `hasValidSingleJobGrant()` confirms an active, unexpired, unstarted grant and non-stopped, healthy budget ledger; local ticks, status, recovery, enqueue, and control calls NEVER receive `NVIDIA_NIM_API_KEY`.
6. **Emergency-Stop Semantics**:
   - Blocks new external requests/jobs, revokes all active grants, pauses queued jobs, preserves confirmed spend, and moves in-flight requests to `unresolved_requests`.
   - Clearing emergency stop NEVER reactivates revoked grants, NEVER resets daily usage, NEVER erases unresolved spend, and NEVER resumes interrupted NVIDIA jobs.
