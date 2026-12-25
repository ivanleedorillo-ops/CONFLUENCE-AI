# CONFLUENCE AI — Documentation (V1.1 + V1.2)

**Motto:** Imagine. Plan. Build.  
**Version:** V1.1 Research Reliability + V1.2 NVIDIA NIM Multi-Agent Laboratory  
**Status:** Local-First Historical Research & Simulation Platform Only — Broker Trading Permanently Disabled

## Distinct Capabilities (Never Conflated)

CONFLUENCE AI explicitly separates six distinct capabilities:
1. **Deterministic Research**: Authoritative Python backtesting (`next_bar_open`), causal technical indicators, statistical validation, and rule-based local agents. Operates 100% offline with zero API keys.
2. **LLM-Assisted Research (Optional NVIDIA NIM)**: Opt-in structured reasoning via server-side environment credentials with strict Pydantic validation, request/token budgets, and honest fallback labeling.
3. **Persistent Research Memory**: Retrieval-guided append-only evidence ledger (`E:\CONFLUENCE-DATA\research_memory\memory_log.jsonl`) with temporal/holdout anti-leakage filtering.
4. **Model Training**: **Not performed.** Storing evidence in research memory does NOT update or fine-tune NVIDIA LLM weights.
5. **Optional Background Scheduling**: Disabled-by-default local bounded queue worker (`agents/worker.py`) and Laravel async queue (`RunLabExperimentJob`). Runs only while local PC and services remain powered on.
6. **Broker Execution**: **Permanently disabled.** Real and demo broker orders are strictly prohibited; MetaTrader 5 is locked to read-only market-data retrieval.

## Quick Start on Windows (PowerShell)

### 1. Python Virtual Environment & Tests
```powershell
cd C:\xampp\htdocs\CONFLUENCE-AI
.\.venv\Scripts\python.exe -m pytest -v
```

### 2. Laravel Tests, TypeScript Check & Production Build
```powershell
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan test
npx.cmd tsc --noEmit
npm.cmd run build
```

### 3. Serve Local Dashboard (Localhost Only)
```powershell
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan serve --host=127.0.0.1 --port=8000
```

### 4. Optional Async Laravel Queue & Local Background Worker (Manual Start Only)
```powershell
# Terminal A — Optional Laravel async queue worker (processes RunLabExperimentJob)
$env:PATH = "C:\xampp\php;$env:PATH"
cd C:\xampp\htdocs\CONFLUENCE-AI\web
php artisan queue:work --tries=1 --timeout=300

# Terminal B — Optional Python bounded worker (must first be enabled via UI or CLI)
cd C:\xampp\htdocs\CONFLUENCE-AI
.\.venv\Scripts\python.exe -m engine.cli worker-status
.\.venv\Scripts\python.exe -m engine.cli worker-tick
```

### 5. Optional NVIDIA NIM Configuration (Local `.env` Only — Never Commit!)
Add to `web/.env` locally only when ready to opt in:
```env
CONFLUENCE_AI_PROVIDER=local
NVIDIA_NIM_ENABLED=false
NVIDIA_NIM_API_KEY=
NVIDIA_NIM_BASE_URL=https://integrate.api.nvidia.com/v1
NVIDIA_NIM_MODEL=meta/llama-3.1-70b-instruct
NVIDIA_NIM_DAILY_REQUEST_BUDGET=200
NVIDIA_NIM_DAILY_TOKEN_BUDGET=250000
```
Set `NVIDIA_NIM_ENABLED=true` and populate `NVIDIA_NIM_API_KEY` locally, then use **AI Experimentation Lab → Test NVIDIA Connection** with explicit user consent.

## Documentation Index

- [ARCHITECTURE.md](./ARCHITECTURE.md)
- [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md)
- [RESEARCH_METHODOLOGY.md](./RESEARCH_METHODOLOGY.md)
- [SECURITY.md](./SECURITY.md)
- [TESTING.md](./TESTING.md)
- [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md)
- [ROADMAP.md](./ROADMAP.md)
- [DECISIONS.md](./DECISIONS.md)
