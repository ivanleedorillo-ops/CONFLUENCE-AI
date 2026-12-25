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
