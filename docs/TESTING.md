# Testing & Verification Guide (V1.1 + V1.2)

All automated tests run in isolated environments (SQLite `:memory:` for PHPUnit; `tmp_path` + `httpx.MockTransport` for Python `pytest`). Automated tests NEVER touch MariaDB `confluence_ai` or send real external NVIDIA API calls.

## Verification Commands (Windows PowerShell)

```powershell
# 1. Python pytest suite (V1 + V1.1 quantitative audit + V1.2 NVIDIA/agents/worker)
cd C:\xampp\htdocs\CONFLUENCE-AI
.\.venv\Scripts\python.exe -m pytest -v

# 2. Laravel PHPUnit suite (isolated SQLite :memory:)
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan test

# 3. Frontend TypeScript strict check & Vite production build
npx.cmd tsc --noEmit
npm.cmd run build
```

## Test Coverage Matrix

- **V1.1 Independent Verification (`tests/test_v11_verification_audit.py`, `tests/test_v11_agent_quality.py`)**:
  - Analytical full-sample Sortino downside semi-deviation check
  - Daily rollover maintenance gap vs unexpected gap vs weekend classification + zero-spread tracking
  - Post-stop-loss same-direction re-entry lockout
  - Intrabar SL/TP simultaneous hit ambiguity (conservative SL wins for both Long & Short)
  - Long & Short exact trade reconciliation (`gross - spread - slippage - commission == net`)
  - Walk-forward Fold 1 proportional training window
  - Agent verification on positive, negative, contradictory (leaky / IS>0 vs OOS<0), and incomplete evidence
- **V1.2 NVIDIA NIM, Multi-Agent & Worker (`tests/test_v12_nvidia_and_lab.py`, `web/tests/Feature/ResearchLabAndWorkerTest.php`)**:
  - Missing API key (`configuration_required`), unapproved transmission (`approval_required`), invalid key (401), invalid/unsupported model (format & 404), timeout retry exhaustion, rate limit (429 + `Retry-After`), malformed JSON, Pydantic schema rejection (blocking arbitrary code/unapproved strategies), request budget exhaustion, honest fallback labeling, secret/path redaction
  - Genuine mocked 5-agent NVIDIA NIM collaboration (`provider_mode="nvidia_nim"` across all 5 roles), token/latency accounting, anti-override guardrails, experiment cancellation
  - Temporal/holdout anti-leakage memory retrieval & provider comparison summary
  - Background worker disabled-by-default, bounded queue, duplicate-job rejection, stale-lock crash recovery, unauthorized external NVIDIA block, enable/pause/stop lifecycle
  - Laravel lab endpoints, async `RunLabExperimentJob` queue dispatch, duplicate active experiment guard, JSON export
- **V1.8 MT5 Integrated Adaptive Trading Laboratory (`tests/test_v18_mt5_trading_lab.py`, `tests/test_v18_research_and_integration.py`, `web/tests/Feature/Mt5LaboratoryV18Test.php`)**:
  - Account isolation: official `ACCOUNT_TRADE_MODE` enum check (rejecting `"demo"` substring on REAL accounts), REAL/CONTEST/UNKNOWN grant rejection, account switch mid-session and mid-flight EA race rejection forcing `REAL_ACCOUNT_READ_ONLY`, grant expiry, terminal mismatch, process-restart boot-ID revocation, `$1,000,000` balance allocation cap.
  - Risk management: multiple virtual balances, strict volume-step flooring (never rounding up to `volume_min`), EUR FX conversion, stale equity snapshot, insufficient margin, stops_level violation, daily/weekly/peak-DD/consecutive-loss breakers, stress mode >1% forbidden in demo, prohibited martingale/override rejection, entry vs. cost-adjusted breakeven.
  - Execution & Human Intervention: long/short intents, duplicate signal lockout, duplicate idempotency key, partial fill, broker rejection, timeout `unknown_outcome_quarantined` (no blind retry until explicit reconciliation), manual breakeven move, manual stop removal alert & entry suspension, manual partial close & manual close takeover precedence, netting manual-exposure collision block, HMAC-SHA256 signing & local file IPC, non-liquidating emergency stop, preserved `MT5ReadOnlyAdapter` read-only invariant.
  - Full Phase 17.2 end-to-end mock-broker lifecycle integration test, 8-stage Strategy Lifecycle + falsified promotion block + semantic parity check, MTF XAUUSD features + tick-volume disclaimer, 10-point Clock Integrity Gate, 13-category failure taxonomy + anti-overreaction guard, 5-agent post-trade review + prompt sanitizer, V1.6.2 status & V1.7.3 synthetic harness, all 15 V1.8 MariaDB tables + `RejectsCredentialsInJson` + loopback-only V1.8 APIs.
  - Local MQL5 compilation via `MetaEditor64.exe` verified `0 errors, 0 warnings` (`161,552`-byte V1.8.2 `ConfluenceAI_ExecutionBridge.ex5`).
- **V1.8.1 Final Integration Hardening & Concurrent Dual-Engine Runtime (`tests/test_v181_bridge_hardening.py`, `tests/test_v181_runtime_supervision.py`)**:
  - Full-field HMAC authentication (tampering with `max_deviation_points`, `comment`, or `position_identifier` rejected), strict duplicate-key/delimiter/protocol-version validation.
  - Independent `order_ticket`/`deal_ticket`/`position_ticket` reconciliation, distinct `submitted`/`accepted`/`partial_fill`/`filled`/`rejected`/`uncertain_outcome` states, `None` preserved for unknown commission/swap, missing `position_ticket` fail-closed quarantine.
  - Restart-safe fail-closed emergency-stop persistence & corrupted-file fail-closed behavior, EA-side signed grant synchronization, heartbeat sequence monotonicity & staleness rejection, pending orders & deals ingestion, Phase C non-executing bridge setup & dashboard sync.
  - Phase D real OS child-process supervision (`subprocess.Popen` launching `engine-a-run` and `engine-b-run` concurrently with zero browser open): verified independent PIDs, synthetic observation + manual breakeven intervention detection (Engine A), bounded local historical backtesting + 5-agent post-trade review + persistent memory + durable checkpoints (Engine B), zero frozen-strategy mutation, zero external NVIDIA calls, and zero broker orders.
- **V1.8.2 Final Demo Readiness (`tests/test_v182_demo_readiness.py`, `web/tests/Feature/Mt5LaboratoryV18Test.php`)**:
  - Pre-dispatch grant entry capacity reservation (accepted-but-unfilled and uncertain orders hold slots & block over-capacity entries; clean rejections release slots; reconciliation transitions reserved -> used/released).
  - Durable in-flight marker retention until outcome, reservation, ownership & ACK all persist cleanly; persisted uncertain execution quarantine across restarts; fail-closed halting on storage corruption/errors.
  - Independent distinction of all 5 MT5 identifiers (`order_ticket`, `deal_ticket`, `position_ticket`, `position_identifier`, `deal_position_id`) across Python gateway, MQL5 EA, and additive MariaDB columns.
  - Stale-grant rejection across EA/terminal restarts (`ea_boot_id` HMAC binding), single executing EA instance lock verification, complete removal of `g_inAiMutation` in MQL5, asynchronous & out-of-order MT5 transaction stream classification, and bounded read-only broker clock probe summary & confirmation gate.
- **V1.9.0 Unified Intelligence Workspace & Functional Recovery (`tests/test_v19_clock_and_readiness.py`, `web/tests/Feature/UnifiedWorkspaceV19Test.php`)**:
  - Offline seasonal EET/EEST broker-server-to-UTC timestamp normalizer: winter `UTC+2` (`+7,200s`), summer `UTC+3` (`+10,800s`), March spring-forward nonexistent gap rejection, October fall-back ambiguous hour receipt disambiguation, unknown-broker fail-closed rejection, probe evaluation, and `activated_in_production = False` production guard.
  - Live `status_snapshot.py` Gate #1 wiring from fresh authoritative `DEMO` EA heartbeats (failing closed on stale, disconnected, invalid-fingerprint, or `REAL` heartbeats), 10-item `gates_detailed` and `checks_detailed` human-readable metadata, and separation of live EA feed vs. legacy observation quarantine.
  - Laravel Inertia `DashboardController` operational consistency: accurate `memory_entries_total` (> 40 rows without truncation), separated agent `configured_status` vs. `runtime_activity_state`, explicit strategy `lifecycle_label` (never plain `"Active"`), local OFL font & Dorillo brand SVG asset presence, and zero secret exposure in `/api/v18/status`.
  - Headless Chrome CDP verification across all 14 workspaces (`1440×900`, `1366×768`, `390×844`, `360×800`), Light Editorial and Dark Pine themes, `Ctrl+K` Global Search, zero JS console errors, zero page exceptions, and zero horizontal overflow.
- **V1.9.1 Operational Validation, Public Website & CI Hardening (`tests/test_v19_clock_and_readiness.py`, `web/tests/Feature/UnifiedWorkspaceV19Test.php`, `website/`)**:
  - Offline normalizer hardening (`v1.9.1-offline`): double-normalization rejection, account/terminal context drift rejection, stale/future observation rejection, monotonic receipt tracking, validity interval metadata, and non-circular pre-grant readiness (`pre_grant_gates_passed_count` vs. Gate #9).
  - Linux/macOS CI subprocess environment preservation (`LD_LIBRARY_PATH`, `DYLD_LIBRARY_PATH`, `PYTHONHOME`, `VIRTUAL_ENV`) alongside strict secret stripping (`APP_KEY`, `DB_PASSWORD`, unauthorized `NVIDIA_NIM_API_KEY`).
  - Live non-executing 30-minute MT5 observation validation, M1–H4 completed-bar OHLC & tick-volume aggregation audit (`100.0%` exact across M1→M5, M5→M15, M15→H1, H1→H4), isolated Engine B synthetic concurrency check, and headless browser-free persistence.
  - Public static website (`website/`): `npm run typecheck`, `npm run build` under `/CONFLUENCE-AI/`, live subpath preview verification across 6 viewports (`1920×1080`, `1440×900`, `1366×768`, `768×1024`, `390×844`, `360×800`), zero broken images/fonts, zero horizontal overflow, Light/Dark switching, interactive risk sizing & lightbox tests, and automated static artifact secret/path audit.
- **V1.9.2 Pre-Execution Closure & Post-Trade Feedback Isolation (`tests/test_v192_pre_execution_closure.py`, `tests/test_v19_clock_and_readiness.py`)**:
  - Stale EA heartbeat fail-closed honesty (`account.connected = False`, `account.source = "mt5_ea_heartbeat_stale"`).
  - Time-bounded winter-only mapping policy & production wiring (`activated_in_production = False` default, hard automatic fail-closed expiration at `2027-03-28T00:00:00Z` 1h prior to EU spring-forward DST, derived `passed_count`/`blocked_count`, contract metadata vs. live spread eligibility separation, 4.5s fresh quote age vs. future lead, and all 7 synthetic fail-closed cases: excessive spread, stale quote, expired NTP `> 900s`, account mismatch, disconnect, unexpected `UTC+3` jump, and safe deactivation).
  - Explicit `0.25%` smoke-test risk ceiling enforcement against observed `MetaQuotes-Demo` `XAUUSD` contract specs without invented commission assumptions (`0.01` lots approved at `$10,000` / `$25` budget, rejected `NO_TRADE_INSUFFICIENT_RISK_BUDGET` at `$5,000` / `$12.50` budget).
  - Full 11-field post-trade journal and 5-agent deterministic review proving a manually intervened infrastructure-test trade stays `memory_eligible = False`, enters `native_demo_infrastructure_test` (never `native_demo_pure_ai`), and keeps `proposal_eligible = False` and `can_auto_promote = False`.
