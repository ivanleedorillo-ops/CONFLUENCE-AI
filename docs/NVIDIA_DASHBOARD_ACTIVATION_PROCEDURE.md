# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure

**Status:** Phase A Complete · Phase B Confirmed (`6/6` Each for Qwen & Nemotron) · **V2.2.0-rc1 Structured-Schema Adapter, Separated Accounting & Phase D Dashboard Implemented & Offline-Verified (`585` Python / `65` Laravel)** · **Live Phase B.2 Truncated (`4/10`, `finish_reason="length"`) · Live Phase C & Phase D BLOCKED (`CB = 1/3`)**  
**Configured Production Default Model (`web/.env`):** `qwen/qwen4-35b-a3b` (preserved untouched; upstream `HTTP 529 Overloaded` observed during prior Phase C attempts)  
**Verified Alternative Streaming Model:** `nvidia/nemotron-3.5-lightning-30b-a3b` (Phase B streaming verified `6/6`; Phase B.2 confirmed HTTP `200` `json_schema` acceptance with `0` schema prompt-token billing but truncated at `877/877` completion tokens; Phase B.2 & Phase C markers NOT issued)  
**Default Research Mode:** Local Deterministic (`0` external requests, `0` tokens — fully operational)  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Multi-Model Activation Status (`2027-01-02` / Operation Synapse II)

| Component / Phase | Current Verified State | Status |
| :--- | :--- | :---: |
| **Phase A — Configuration & Ledger Alignment** | `web/.env` and `SharedBudgetLedger` V2 aligned to **`25` HTTP/inference requests/day**, **`50,000` tokens/day**, **`0` automatic retries**, `NVIDIA_NIM_REASONING_MODE=auto`, production default `CONFLUENCE_AI_PROVIDER=local` and `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b`. API key remains server-side only (never exposed to browser, JS bundles, logs, reports, or local Engine B workers). | **COMPLETE** |
| **Multi-Model Registry, Pydantic `json_schema` Adapter & Separated Accounting** | `agents/providers/structured_schema.py` compiles Pydantic v5.3 contracts programmatically into strict NVIDIA NIM/XGrammar `response_format={"type":"json_schema","json_schema":{"strict":true,"schema":...}}` across all 5 roles with zero silent downgrade and zero retries. `agents/providers/bounded_transport.py` isolates Phase B (`checkpoints/streaming_verified/`), Phase B.2 (`checkpoints/structured_output_verified/`), and Phase C (`checkpoints/workflow_verified/`) markers per model, separates transport completion & authoritative usage accounting from strict JSON validation (`defer_structured_json_validation=True`), and records safe non-secret numeric assembly/whitespace telemetry on truncation. | **IMPLEMENTED & OFFLINE-VERIFIED** |
| **Phase B — Qwen (`qwen/qwen4-35b-a3b`)** | Passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`): `828 ms` first content, `34.56s` total, `502 + 679 = 1,181` tokens, `RAW_JSON_ACCEPTED`, legacy marker preserved byte-for-byte at `checkpoints/nvidia_streaming_verified.json`. Phase B.2 & Phase C incomplete (`HTTP 529 Overloaded` upstream). | **DIAGNOSTIC PASSED · WORKFLOW INCOMPLETE** |
| **Phase B — Nemotron (`nvidia/nemotron-3.5-lightning-30b-a3b`)** | Independently passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`): `1,078 ms` first content, `5.25s` total, `307 + 316 = 623` tokens, `RAW_JSON_ACCEPTED`, model-isolated marker preserved byte-for-byte at `checkpoints/streaming_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json`. | **DIAGNOSTIC PASSED** |
| **Phase B.2 — Live `response_format={"type":"json_schema"}` Diagnostic (`OP-SYNAPSE-II-V220-001`)** | After audited CB reset `cbreset-feaffb46fb` (`3 -> 0`), executed 1 synthetic request (`req-494fa83a39bd`, `grantv2-45205e28f88f`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `1,556`-byte strict `market_analyst` schema). **Empirical findings:** Hosted NIM accepted `json_schema` with **HTTP `200`**, `1,078 ms` first content, `8.42s` total, `328` SSE events, **`prompt_tokens = 282`** (proving **`0` prompt-token schema billing** by XGrammar), and clean separated reconciliation (**`1,159` confirmed tokens, `0` new unresolved requests**). However, completion hit **`finish_reason="length"` (`877/877` tokens)** under conservative pre-verification headroom (`4/10` gates passed; `CB = 1/3`; grant cleanly revoked; structured-output marker NOT written). All further live requests halted immediately per Part 9 stop rule. | **PARTIAL EMPIRICAL WIN · TRUNCATED (`4/10`)** |
| **Phase C — Production Hybrid Five-Agent Orchestrator (`agents/hybrid_orchestrator.py`)** | Verified offline across all 5 roles transmitting Pydantic-derived `response_format={"type":"json_schema"}` (`R01–R40` + Synapse II suites). Live Phase C remains **NOT EXECUTED / BLOCKED** under Operation Synapse II because Phase B.2 did not pass `10/10`. | **LIVE BLOCKED (AWAITING PHASE B.2b)** |
| **Phase D — Dashboard Hybrid Integration (`hybrid_auth.py`, `lab_controls.py`, `ControlDialogs.tsx`, `AiLaboratoryPage.tsx`)** | Fully implemented and offline-verified (Mode 1 Local Deterministic default vs. Mode 2 NVIDIA Hybrid, independent per-model Diagnostic + Schema + Workflow verification badges, server-enforced two-step single-use `confirm_token` bound to `config_fingerprint`, credential-scoped short-lived `engine-b-hybrid-run` worker, 10-stage live progress tracker, validated agent summaries without raw CoT, and 31-section report modal). **Live dashboard hybrid execution remains BLOCKED fail-closed** because no model holds live Phase B.2 + Phase C markers. | **IMPLEMENTED & OFFLINE-VERIFIED · LIVE BLOCKED** |
| **Shared Budget Ledger V2 & Circuit Breaker** | Healthy (`shared-external-budget-ledger-v2`); `emergency_stop=false`; `0` active external grants, `0` active reservations, `0` in-flight requests, `0` budget violations; **`consecutive_failures = 1/3` (NOT tripped)** after `cbreset-feaffb46fb` + `req-494fa83a39bd`. All **`16,805` unresolved reservation tokens across 7 historical requests** remain preserved untouched (`0` new unresolved added by Phase B.2!). Remaining UTC `2027-01-02` allowance: **`24/25` requests, `48,841/50,000` tokens**. | **HEALTHY (`1/3`) & RECONCILED** |
| **V2.1.3+ Local Deterministic Research & Isolation** | Fully operational as default mode (`160` reconciled cumulative unique trials, `93` research memory records, `0` sealed holdout rows accessed, `0` active MT5 execution grants, Auto Trading disabled). Dedicated least-privilege Windows OS account separation remains honestly disclosed as `PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY`. | **OPERATIONAL (DEFAULT)** |

---

## 2. Recommended Next Engineering & Operator Path to Unblock Live Phase B.2, Phase C & Phase D

Phase B.2 (`req-494fa83a39bd`) retired two major unknowns: hosted NVIDIA NIM supports strict `response_format={"type":"json_schema"}` on `nvidia/nemotron-3.5-lightning-30b-a3b` with **HTTP `200` and `0` prompt-token schema billing**, and CONFLUENCE AI's separated accounting cleanly reconciles exact usage with **`0` new unresolved requests**. The sole remaining blocker before live Phase C is verifying complete non-truncated structured generation (`finish_reason="stop"`) under `json_schema`:

1. **Separately Authorized Phase B.2b Confirmation Diagnostic (`1` Request, `0` CB Reset Needed since `CB = 1/3`):**
   - Run one single-request `STREAMING_DIAGNOSTIC` (`<= 2,500` tokens, `0` retries) using the documented empirical finding (`--schema-charged-in-prompt false`, unlocking full **`1,200`** output tokens instead of `877`) combined with the hardened single-line no-whitespace prompt and safe numeric `assembled_whitespace_ratio` telemetry:
     `python -m engine.cli --data-root E:\CONFLUENCE-DATA phase-b2-diag --authorization-id <ID> --model nvidia/nemotron-3.5-lightning-30b-a3b --schema-charged-in-prompt false`
   - If `finish_reason="stop"` and `10/10` gates pass, `checkpoints/structured_output_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json` is written automatically and CB organically resets `1 -> 0`. If `finish_reason="length"` recurs, the new numeric `assembled_whitespace_ratio` and `assembled_newline_count` telemetry will definitively prove whether XGrammar whitespace looping requires a server-side/model-level adjustment or alternative hosted model.
2. **Fresh Bounded Live Phase C (`<= 5` Requests / `<= 12,000` Tokens):**
   - Run `python -m engine.cli --data-root E:\CONFLUENCE-DATA phase-c-run --authorization-id <ID> --model nvidia/nemotron-3.5-lightning-30b-a3b` ONLY after Phase B.2b passes `10/10`.
   - Upon passing all 15 Phase C criteria, `checkpoints/workflow_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json` is written automatically, unlocking Nemotron in the Phase D dashboard selector while keeping Qwen honestly flagged as `Workflow Incomplete`.
3. **Browser-Driven Live Phase D Acceptance (`<= 5` Requests / `<= 12,000` Tokens):**
   - Execute one operator-confirmed hybrid session through the live dashboard UI (`AI Laboratory -> Start Research -> NVIDIA Hybrid Research -> Step 1 Prepare -> Step 2 Confirm`) in an isolated acceptance namespace.

---

## 3. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- One verified NVIDIA model executing five specialized roles is never misrepresented as five independent AI models.
- Local Deterministic mode always remains available as the zero-cost default (`0` external API requests, `0` token spend).
