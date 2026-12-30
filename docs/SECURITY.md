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
3. **Deadlock-Free 4-Level Lock Acquisition Hierarchy (V1.4.1b)**:
   - **Level 1**: `checkpoints/worker.lock` (`WorkerLockManager` — active-process-safe worker ownership)
   - **Level 2**: `checkpoints/.worker_queue.lock` (`BackgroundResearchWorker` — atomic cross-process read-modify-write queue transactions; never held across HTTP calls or backtests; corrupted queue JSON fails closed via `CorruptedWorkerQueueError`)
   - **Level 3**: `checkpoints/.shared_budget.lock` (`SharedBudgetLedger` — global `max_concurrent_experiments = 1` across manual Lab, background worker, CLI, and Laravel queue jobs)
   - **Level 4**: `checkpoints/.external_grant.lock` (`ExternalGrantStore` — single-job scoped external grant persistence)
4. **Crash-Safe Budget Accounting & Late-Response Reconciliation (`agents/budget_ledger.py`)**:
   - Persists per-request `request_id` BEFORE HTTP dispatch; moves interrupted/timed-out calls into `unresolved_requests` (never assumed 0 tokens, never auto-released, never auto-retried).
   - `reconcile_external_request()` reconciles authoritative provider responses from both `in_flight_requests` and `unresolved_requests`, preserves originating UTC day across midnight rollover, deduplicates identical replays, logs `integrity_warnings` on conflicting duplicates or overshoots, rejects unknown request IDs, and keeps missing/invalid usage unresolved.
   - Reconciles `logs/nim_usage_telemetry.json` idempotently once per UTC day without modifying original telemetry files or double-counting.
   - Corrupted ledger JSON raises `CorruptedBudgetLedgerError` and blocks all new external execution until resolved.
5. **Authoritative Job-State Machine, Execution Fencing & Wall-Clock Deadline (V1.4.1b)**:
   - Terminal job states (`completed`, `completed_degraded`, `failed`, `cancelled`, `interrupted`, `budget_exhausted`) are authoritative and immutable to ordinary worker callbacks; late-arriving results are audited in `late_arrival_audit` without overwriting terminal states, promoting cancelled jobs to `ResearchRegistryStore`, reactivating grants, or enqueueing follow-up proposals.
   - Worker execution mutations require matching `(execution_owner_id, execution_generation)` fencing (`StaleWorkerFencingError`).
   - Overall monotonic wall-clock deadline (`660s`) is enforced before/after every agent, per chunk during HTTP response streaming (`client.stream`), cooperatively inside `DeterministicBacktester.run()`, and before review/coordination/registry/proposal stages while preserving essential accounting, grant revocation, and lock cleanup.
   - Explicit operator CLI `worker-issue-grant` requires `--job-id`, `--confirm-single-job-external`, finite `--ttl-seconds`, healthy ledger, free concurrency slot, and inactive emergency stop.
6. **Laravel Subprocess Timeout Hierarchy & Scoped Credential Isolation**:
   - Strict ordering: `120s` NVIDIA request < `660s` job deadline < `720s` Laravel subprocess < `780s` Laravel queued job (`RunLabExperimentJob`, `RunBackgroundWorkerTickJob`, `$tries = 1`) < `900s` database queue `retry_after`.
   - `NVIDIA_NIM_API_KEY` is forwarded to `worker-tick` ONLY when `hasValidSingleJobGrant()` confirms an active, unexpired, unstarted grant and non-stopped, healthy budget ledger; local ticks, status, recovery, enqueue, and control calls NEVER receive `NVIDIA_NIM_API_KEY`.
7. **Emergency-Stop Semantics**:
   - Blocks new external requests/jobs, revokes all active grants, pauses queued jobs, preserves confirmed spend, and moves in-flight requests to `unresolved_requests`.
   - Clearing emergency stop NEVER reactivates revoked grants, NEVER resets daily usage, NEVER erases unresolved spend, and NEVER resumes interrupted NVIDIA jobs.

## V1.8 Narrowly Scoped Demo Execution Isolation Invariants

1. **Permanent Real-Money Prohibition (`REAL_ACCOUNT_READ_ONLY`):** No real-money execution path exists in V1.8. Both Python (`DemoExecutionGateway`, `AccountIdentityMonitor`, `DemoSessionGrantStore`) and MQL5 (`ConfluenceAI_ExecutionBridge.mq5`) enforce `ACCOUNT_TRADE_MODE == ACCOUNT_TRADE_MODE_DEMO (0)` immediately prior to any broker mutation.
2. **Read-Only Adapter Untouched:** `MT5ReadOnlyAdapter` retains `READ_ONLY_ONLY = True` and permanently blocks `order_send` and all account-mutating MT5 calls.
3. **Zero MT5 DLL Imports & Zero Network Trading Ports:** `ConfluenceAI_ExecutionBridge.mq5` communicates strictly via local atomic files inside `MQL5/Files/ConfluenceAI/` authenticated with pure-MQL5 RFC 2104 HMAC-SHA256 (`CryptEncode(CRYPT_HASH_SHA256)`).
4. **Account/Terminal/Strategy/Risk/Boot Grant Binding:** `DemoSessionGrant` binds every demo session to account fingerprint, terminal identity, strategy fingerprint, risk config fingerprint, symbol, permitted actions, TTL, and `process_boot_id`. Restarts, account switches, and emergency stops permanently revoke active grants.
5. **Zero LLM Broker Access & Prompt Sanitization:** LLM agents have no reference to `DemoExecutionGateway` or MT5 order APIs. `assert_prompt_payload_sanitized()` rejects passwords, API keys, tokens, logins, or raw trade dumps from external prompts.
6. **Non-Liquidating Emergency Stop:** `emergency_stop` halts new entries and revokes grants without automatically liquidating existing or manually controlled positions.

## V1.9.1 Public Website & CI Isolation Invariants

1. **Zero Local-Workstation Coupling:** The static public website (`website/`) is built independently with Vite + React + TypeScript, requires zero Laravel/Python/MariaDB/MT5/NVIDIA credentials, and makes zero requests to `127.0.0.1:8000` or any local broker service.
2. **Sanitized Public Visual Assets:** Public screenshots in `docs/assets/screenshots/` and `website/public/screenshots/` are captured strictly from an isolated temporary SQLite + synthetic data sandbox (`Synthetic-Demo-Sandbox`, `****0000`) with automated DOM leak assertions blocking private account identifiers, real broker names, and local filesystem paths.
3. **Automated Static Artifact Audit:** `.github/workflows/deploy-website.yml` audits every file in `website/dist/` prior to Pages upload, blocking `.env`, `.key`, `.pem`, `.parquet`, `.sqlite`, `.jsonl`, `.ex5`, secret patterns, `127.0.0.1:8000` URLs, and private Windows paths while running under minimal workflow permissions (`contents: read`, `pages: write`, `id-token: write`).
4. **Linux CI Subprocess Safety:** `PythonEngineBridge::buildSubprocessEnvironment()` preserves `LD_LIBRARY_PATH`, `DYLD_LIBRARY_PATH`, `PYTHONHOME`, and `VIRTUAL_ENV` for dynamically linked Linux/macOS Python toolchains while continuing to strip `APP_KEY`, `DB_PASSWORD`, and unauthorized `NVIDIA_NIM_API_KEY`.

## V2.0.0-rc3 AI Proposal Firewall, Inference Ceilings & OS Isolation Disclosure

1. **Deterministic AI Proposal Firewall (`agents/research_workflow.py::validate_ai_research_proposal`):** Strictly rejects invalid JSON, missing mandatory fields, unknown strategy/instrument/timeframe identifiers, excessive trial counts (`>5`), missing protective stops, fabricated evidence references, holdout access requests, Python/MQL5 executable code patterns, broker order directives, and `>1.0%` risk overrides.
2. **Proposed NVIDIA Pilot Ceilings (`NvidiaBudgetPolicyRc3`):** External NVIDIA inference (`qwen/qwen4-35b-a3b`) remains disabled by default and requires a separate explicit grant; proposed pilot bounds enforce `<= 5` requests and `<= 12,000` tokens per cycle, `<= 25` requests and `<= 50,000` tokens per UTC day, concurrency `1`, `0` automatic retries, and no uncontrolled fallback. Free-tier rate allowances are never treated as guaranteed.
3. **Restricted-Process Isolation & Same-User Limitation:** `run_isolated_subprocess_boundary_probe()` verifies `8/8` security denials and `2/2` approved research writes with `NVIDIA_API_KEY` stripped from Engine B's environment. However, same-user Windows process isolation is explicitly documented as **not** equivalent to a dedicated Windows OS security principal; full OS-level isolation awaits separate administrative operator authorization to create a dedicated least-privilege `confluence_engine_b` service account with explicit NTFS deny ACLs.
4. **V2.0.0-rc4 External Request Endpoint Hardening & Grant V2 Isolation:** All external NVIDIA requests (`CATALOG_DISCOVERY` and `CHAT_COMPLETION_INFERENCE`) pass fail-closed endpoint validation rejecting unapproved hosts, plaintext HTTP, non-443 ports, wrong HTTP methods, unapproved paths, embedded credentials, query parameters, encoded path traversal, and HTTP 3xx redirects (`follow_redirects=False`). External inference is disabled by default (`external_inference_enabled_by_default = false`), `test_connection()` remains blocked without scoped worker authorization, historical V1 grants cannot acquire catalog authority, unknown grant schema versions fail closed, and missing/unknown provider token usage is conservatively retained in `unresolved_requests` rather than treated as zero. Native demo broker execution remains blocked (`DENIED`) and real-money execution remains permanently prohibited.
