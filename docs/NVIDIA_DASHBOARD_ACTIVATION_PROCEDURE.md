# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure (V2.1.3 Preparation)

**Status:** Prepared Offline — Live Activation Pending Separate Explicit Operator Authorization  
**Configured Provider / Model:** NVIDIA NIM · `qwen/qwen4-35b-a3b`  
**External Calls Consumed During V2.1.3 Preparation:** `0` requests · `0` tokens  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Readiness Audit (As of V2.1.3)

| Component | Current Verified State | Ready for Dashboard Live NVIDIA? |
| :--- | :--- | :---: |
| `web/.env` credentials & model | `NVIDIA_NIM_ENABLED=true`, API key configured server-side (never exposed to browser), `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b`, `NVIDIA_NIM_REASONING_MODE=auto` | Partially — align `.env` ceilings to pilot caps |
| Bounded SSE Streaming Transport (`V2.0.0-rc5.3`) | Implemented & offline-verified (35-scenario fault injection: `connect=15s`, `write=15s`, `pool=5s`, `first_content=90s`, `read_idle=45s`, `absolute=180s`, `0` automatic retries) | Offline-verified; **1 live bounded probe still required** |
| External Grant Store V2 (`checkpoints/external_grants.json`) | Healthy; `active_grant = null`; enforces category-aware caps (`1` catalog + `5` inference = `6` max HTTP, `12,000` tokens/cycle, `0` retries, `900s` TTL) | Ready (`ExternalGrantStore` V2 enforced) |
| Shared Budget Ledger V2 (`checkpoints/shared_budget_ledger.json`) | Healthy; `0/50` daily HTTP requests & `0/60,000` daily tokens used today; `7,805` historical unresolved reservation tokens preserved untouched across 3 prior requests (`req-91a85419926a`, `req-72f2dcde21ec`, `req-3b653e611ded`) | Ready |
| Dashboard Request Handler (`engine/execution/lab_controls.py`) | Hard-blocks `provider="nvidia_nim"` unless an active V2 grant exists AND currently keeps the Genesis III live-streaming gate active (`EXTERNAL_APPROVAL_REQUIRED` / HTTP `403`) | **Requires controlled wiring after Step 1 live probe** |
| Laravel Bridge (`web/app/Services/Research/PythonEngineBridge.php`) | `v21Control()` sets `forwardNimEnv: false` so NVIDIA credentials are NEVER leaked into Local Deterministic control calls | Ready (must only forward NVIDIA env strictly when a valid V2 grant is verified for the exact session) |
| Engine B Worker (`engine/execution/runtime_workers.py`) | `build_isolated_engine_b_env(allow_nvidia_key=False)` strips `NVIDIA_NIM_API_KEY` by default; `run_engine_b_process()` currently executes only `provider == "local_deterministic"` sessions | **Requires grant-bound `nvidia_nim` session executor wiring** |
| Dedicated Windows OS Account Isolation | Process env allowlist & `EngineBStorageGuard` active; dedicated least-privilege Windows OS account still pending operator admin setup | Disclosed honestly as `PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY` |

---

## 2. Mandatory Pre-Activation Code & Configuration Gates (No Live Tokens Yet)

Before enabling the **NVIDIA NIM** option inside the AI Laboratory's *Start Research* modal, complete these four bounded engineering steps under a dedicated V2.1.4 authorization:

1. **Align `web/.env` Pilot Ceilings:**
   - Reduce `NVIDIA_NIM_MAX_RETRIES=3` -> `0` (strict zero automatic retries).
   - Reduce `NVIDIA_NIM_DAILY_REQUEST_BUDGET=200` -> `25` and `NVIDIA_NIM_DAILY_TOKEN_BUDGET=250000` -> `50000` to match the RC4/Genesis III pilot budget policy.
2. **Add Explicit Scoped V2 Grant Issuance Step in UI & Controller:**
   - Never allow a single click on *Start Research* to mint an external grant silently.
   - Require an explicit two-step operator confirmation modal displaying:
     - Model (`qwen/qwen4-35b-a3b`),
     - Exact ceiling (`1` catalog + `5` inference = `6` max HTTP requests, `<= 12,000` tokens, `0` retries, `<= 900s` TTL),
     - Current remaining daily budget from `SharedBudgetLedger`,
     - Permanent non-execution & holdout-locked attestation (`< 2026-09-28T00:00:00Z`).
   - Issue a single-session V2 grant bound to `session_id` in `ExternalGrantStore` only upon explicit confirmation.
3. **Wire Grant-Verified `nvidia_nim` Execution in `lab_controls.py` & `runtime_workers.py`:**
   - Replace the unconditional Genesis III block in `LabControlManager.ai_research_control()` ONLY after Step 3 below passes, checking:
     - Valid, unexpired, unrevoked V2 `ExternalGrant` matching `session_id` & `qwen/qwen4-35b-a3b`,
     - Verified live streaming capability marker recorded in `checkpoints/nvidia_streaming_verified.json`,
     - Sufficient remaining daily allowance in `SharedBudgetLedger`.
   - Pass `allow_nvidia_key=True` to `build_isolated_engine_b_env()` ONLY for the scoped grant-verified worker invocation, and revoke/close the grant automatically upon session completion, error, cancellation, or expiration.
   - In `run_engine_b_process()`, route grant-verified `nvidia_nim` sessions through the existing five-agent `CollaborativeResearchCycle` + deterministic `DeterministicBacktester` + Evidence Guard + `ProposalFirewall`, while preserving `local_deterministic` as the zero-cost default.
4. **Preserve Historical Unresolved Reservations & Strict Epistemic Tagging:**
   - Keep the `7,805` historical unresolved reservation tokens intact and separate from new usage.
   - Tag every AI-assisted proposal as `ai_hypothesis` (distinct from deterministic `backtest_result`) and NEVER auto-promote strategies or bypass frozen statistical thresholds.

---

## 3. Authorized Live Activation Sequence (When Operator Approves Spend)

Execute strictly in order, halting immediately if any gate fails:

1. **Step 1 — Bounded Live Streaming Diagnostic Probe (`<= 2` HTTP requests, `<= 2,500` tokens):**
   - Operator authorizes one single-grant streaming diagnostic probe against `qwen/qwen4-35b-a3b` via the V2.0.0-rc5.3 SSE transport.
   - Verify: HTTP 200, valid structured JSON under `v5.3` contracts, first-content latency `< 90s`, total latency `< 180s`, `0` retries, exact token reconciliation in `SharedBudgetLedger`, and automatic grant closure.
2. **Step 2 — Single Live Five-Agent Research Cycle (`<= 6` HTTP requests, `<= 12,000` tokens):**
   - Operator authorizes one complete five-agent cycle (`Market Analyst -> Strategy Researcher -> Risk Analyst -> Deterministic Backtester -> Backtest Reviewer -> Research Coordinator`) using pre-exposure XAUUSD data (`< 2026-09-28T00:00:00Z`) and V2.1.3 adaptive memory retrieval.
   - Verify: `5/5` schema-valid responses, `0` Evidence Guard contradictions, `0` unauthorized retries, `0` holdout rows accessed, accurate `SharedBudgetLedger` reconciliation, and clean grant closure.
3. **Step 3 — Enable Dashboard NVIDIA Mode Behind Explicit Per-Session Grant Confirmation:**
   - Record verified streaming status and enable the dashboard's two-step grant-gated NVIDIA option while keeping **Local Deterministic** as the default mode.
   - Keep continuous unattended NVIDIA polling permanently disabled (`external_inference_enabled_by_default = false`).

---

## 4. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- Local Deterministic mode always remains available with `0` external API requests and `0` token spend.
