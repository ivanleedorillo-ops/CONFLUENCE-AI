# System Architecture (V1.1 + V1.2)

## End-to-End Multi-Agent Research Architecture

```text
          HISTORICAL MARKET DATA (Parquet on E:\CONFLUENCE-DATA)
                             |
                             v
             DATA VALIDATION (UTC, OHLC, Rollover vs Holiday Gaps)
                             |
                             v
           NON-LEAKING MEMORY RETRIEVAL (Excludes Holdout & Future)
                             |
                             v
       AGENT 1: MARKET ANALYST (Local Deterministic or NVIDIA NIM)
                             |
                             v
     AGENT 2: STRATEGY RESEARCHER (Approved Templates Only — Zero Eval)
                             |
                             v
       AGENT 3: RISK ANALYST (Pre-Backtest Leverage & Spread Audit)
                             |
                             v
      DETERMINISTIC BACKTESTING ENGINE (Authoritative — Never LLM)
                             |
                             v
      AGENT 4: BACKTEST REVIEWER (IS vs OOS, Leakage, Overfitting)
                             |
                             v
     AGENT 5: RESEARCH COORDINATOR (Synthesis, Disagreements, Next Step)
                             |
                             v
     PERSISTENT RESEARCH MEMORY (JSONL) + MARIADB + VISUAL DASHBOARD
```

## Provider Abstraction (`agents/providers/nvidia_nim.py`)

- **Mode 1 — `local_deterministic`**: Executes audited mathematical/statistical logic locally with 0 external calls, 0 tokens, and full reproducibility.
- **Mode 2 — `nvidia_nim`**: Invokes NVIDIA OpenAI-compatible `/chat/completions` strictly when `NVIDIA_NIM_ENABLED=true`, `NVIDIA_NIM_API_KEY` is present in server environment, `allow_external_transmission=True` is explicitly granted, and cycle/daily request & token budgets remain available.
- **Schema Guard & Honest Fallback**: Every NVIDIA response is parsed and validated against role-specific Pydantic v2 schemas (`MarketAnalystOutputSchema`, `StrategyResearcherOutputSchema`, `RiskAnalystOutputSchema`, `BacktestReviewerOutputSchema`, `ResearchCoordinatorOutputSchema`). Any HTTP failure, timeout, 429 exhaustion, malformed JSON, or schema rejection triggers a clean local fallback labeled transparently as `used_fallback=true`, `provider_mode="local_deterministic"`.

## Optional Background Research Worker (`agents/worker.py` + `RunLabExperimentJob`)

- Disabled by default (`enabled=false`, `status="stopped"`).
- Persists state and bounded queue (default max depth 20) to `E:\CONFLUENCE-DATA\checkpoints\worker_state.json` and `worker_queue.json`.
- Prevents duplicate jobs via SHA-256 `job_key`, recovers stale `running` locks after crashes, blocks unauthorized external NVIDIA calls (`allow_external_provider=false` by default), and stops cleanly whenever the local PC shuts down.
