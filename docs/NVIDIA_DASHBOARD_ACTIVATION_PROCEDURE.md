# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure

**Status:** Phase A Complete · Phase B Confirmed (`6/6` Each for Qwen & Nemotron) · **V2.2.0-rc1 Hybrid Architecture & Phase D Dashboard Implemented & Offline-Verified (`R01–R40`)** · **Live Phase C & Live Phase D BLOCKED (`CB = 3/3`)**  
**Configured Production Default Model (`web/.env`):** `qwen/qwen4-35b-a3b` (preserved untouched; upstream `HTTP 529 Overloaded` observed during prior Phase C attempts)  
**Verified Alternative Streaming Model:** `nvidia/nemotron-3.5-lightning-30b-a3b` (independently verified `6/6` via `STREAMING_DIAGNOSTIC` on `2027-01-01`; scoped override only; Phase C workflow marker NOT issued)  
**Default Research Mode:** Local Deterministic (`0` external requests, `0` tokens — fully operational)  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Multi-Model Activation Status (`2027-01-01` / Operation Synapse)

| Component / Phase | Current Verified State | Status |
| :--- | :--- | :---: |
| **Phase A — Configuration & Ledger Alignment** | `web/.env` and `SharedBudgetLedger` V2 aligned to **`25` HTTP/inference requests/day**, **`50,000` tokens/day**, **`0` automatic retries**, `NVIDIA_NIM_REASONING_MODE=auto`, production default `CONFLUENCE_AI_PROVIDER=local` and `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b`. API key remains server-side only (never exposed to browser, JS bundles, logs, reports, or local Engine B workers). | **COMPLETE** |
| **Multi-Model Registry, Workflow Markers & Contract Derivation** | `agents/providers/bounded_transport.py` enforces an explicit `MODEL_CAPABILITIES` registry and isolates BOTH Phase B streaming markers (`checkpoints/streaming_verified/<org>__<model>.json`) and Phase C five-agent workflow markers (`checkpoints/workflow_verified/<org>__<model>.json`). `agents/phase_c_prompts.py` (`phase-c-prompts-v5.3.3`) derives fields, types, enums, and nested structures directly from Pydantic v5.3 schemas (`derive_v53_contract_spec`), eliminates Strategy Researcher's 104-token stress-case shortfall (`+147` tok margin without objective, `+93` tok with objective under untouched `worst_case_utf8_byte_fallback`), and pairs with hardened `DeterministicEvidenceGuard` holdout/scope enforcement (`agents/evidence_guard.py`). | **IMPLEMENTED & OFFLINE-VERIFIED** |
| **Phase B — Qwen (`qwen/qwen4-35b-a3b`)** | Passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`): `828 ms` first content, `34.56s` total, `502 + 679 = 1,181` tokens, `RAW_JSON_ACCEPTED`, legacy marker preserved byte-for-byte at `checkpoints/nvidia_streaming_verified.json`. Phase C workflow incomplete (`HTTP 529 Overloaded` upstream). | **DIAGNOSTIC PASSED · WORKFLOW INCOMPLETE** |
| **Phase B — Nemotron (`nvidia/nemotron-3.5-lightning-30b-a3b`)** | Independently passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`): `1,078 ms` first content, `5.25s` total, `307 + 316 = 623` tokens, `RAW_JSON_ACCEPTED`, model-isolated marker preserved byte-for-byte at `checkpoints/streaming_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json`. | **DIAGNOSTIC PASSED · WORKFLOW BLOCKED** |
| **Phase C — Production Hybrid Five-Agent Orchestrator (`agents/hybrid_orchestrator.py`)** | Promoted from scratch scripts into production `agents/hybrid_orchestrator.py` and `engine.cli phase-c-run` (all `R01–R40` offline gates & 5-agent mock SSE workflow passed). **Live Cycle 1 (`OP-SYNAPSE-V220-001`, `req-f4dec3d274e2`, `grantv2-f4cfc9b1a4be`):** Streamed HTTP `200` cleanly in `7.83s` (`186` SSE events, `184` content chunks, `0` reasoning-only events, `finish_reason="stop"`, authoritative provider usage `528 + 378 = 906` tokens), then halted fail-closed at Agent 1 (`MARKET_ANALYST`) on `Incomplete inference: invalid_structured_json` (`0` retries, `0` fallback, grant revoked cleanly, CB incremented `2/3 -> 3/3`). Subsequent offline hardening updated `bounded_transport.py`, `nvidia_nim.py`, and `hybrid_orchestrator.py` to preserve `normalization_classification` + `http_status=200` in diagnostics and classify `invalid_structured_json` as `schema_violation`. | **LIVE BLOCKED (`CB = 3/3`)** |
| **Phase D — Dashboard Hybrid Integration (`hybrid_auth.py`, `lab_controls.py`, `ControlDialogs.tsx`, `AiLaboratoryPage.tsx`)** | Fully implemented and offline-verified (Mode 1 Local Deterministic default vs. Mode 2 NVIDIA Hybrid, independent per-model Diagnostic + Workflow verification badges, server-enforced two-step single-use `confirm_token` bound to `config_fingerprint` with auto-invalidation on config drift, credential-scoped short-lived `engine-b-hybrid-run` worker, 10-stage live progress tracker, validated agent summaries without raw CoT, and 31-section trader-friendly report modal). **Live dashboard hybrid execution remains BLOCKED fail-closed** because no model holds a live Phase C workflow marker and CB is `3/3`. | **IMPLEMENTED & OFFLINE-VERIFIED · LIVE BLOCKED** |
| **Shared Budget Ledger V2 & Circuit Breaker** | Healthy (`shared-external-budget-ledger-v2`); `emergency_stop=false`; `0` active external grants, `0` active reservations, `0` in-flight requests, `0` budget violations; **`consecutive_failures = 3/3` (TRIPPED — zero unauthorized resets performed)**. All **`16,805` unresolved reservation tokens across 7 historical requests** (`14,805` prior across 6 requests + `2,000` conservative reservation for `req-f4dec3d274e2`) remain preserved untouched. Remaining UTC `2027-01-01` allowance: `15/25` requests, `34,409/50,000` tokens. | **TRIPPED (`3/3`) & RECONCILED** |
| **V2.1.3+ Local Deterministic Research & Isolation** | Fully operational as default mode (`160` reconciled cumulative unique trials, `93` research memory records, `0` sealed holdout rows accessed, `0` active MT5 execution grants, Auto Trading disabled). Dedicated least-privilege Windows OS account separation remains honestly disclosed as `PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY`. | **OPERATIONAL (DEFAULT)** |

---

## 2. Recommended Next Engineering & Operator Path to Unblock Live Phase C & Phase D

Three live prompt-only Nemotron Phase C attempts (`Attempt 1`, `Attempt 2`, and `Operation Synapse Cycle 1`) demonstrated fast, reliable streaming transport (`5–28s`, `0` upstream `529` errors) while proving that prompt-only formatting without schema-constrained decoding (Option D) remains vulnerable to intermittent JSON wrapper/formatting drift on complex 12–16-key contracts.

To unblock live Phase C reliably without weakening validation or adding silent JSON repair:

1. **Separately Authorized Phase B.2 Constrained-Schema Diagnostic (`1` Request, Audited CB Reset):**
   - Authorize one audited circuit-breaker reset (`3 -> 0`) and one isolated single-request `STREAMING_DIAGNOSTIC` (`<= 2,500` tokens, `0` retries) testing NVIDIA NIM's documented OpenAI-compatible `response_format={"type": "json_schema", "json_schema": {"name": "...", "strict": true, "schema": ...}}` generated programmatically from `MarketAnalystContractV53.model_json_schema()` on `nvidia/nemotron-3.5-lightning-30b-a3b`.
   - Verify HTTP `200`, `finish_reason="stop"`, authoritative `usage`, `RAW_JSON_ACCEPTED`, strict Pydantic + Evidence Guard compliance, and zero `HTTP 400` / streaming incompatibilities before updating the model's verification marker.
2. **Fresh Bounded Live Phase C (`<= 5` Requests / `<= 12,000` Tokens):**
   - Run `python -m engine.cli --data-root E:\CONFLUENCE-DATA phase-c-run --authorization-id <ID> --model nvidia/nemotron-3.5-lightning-30b-a3b` once schema-constrained decoding is independently verified.
   - Upon passing all 15 Phase C criteria, `checkpoints/workflow_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json` is written automatically, unlocking Nemotron in the Phase D dashboard selector while keeping Qwen honestly flagged as `Workflow Incomplete`.
3. **Browser-Driven Live Phase D Acceptance (`<= 5` Requests / `<= 12,000` Tokens):**
   - Execute one operator-confirmed hybrid session through the live dashboard UI (`AI Laboratory -> Start Research -> NVIDIA Hybrid Research -> Step 1 Prepare -> Step 2 Confirm`) in an isolated acceptance namespace.

---

## 3. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- One verified NVIDIA model executing five specialized roles is never misrepresented as five independent AI models.
- Local Deterministic mode always remains available as the zero-cost default (`0` external API requests, `0` token spend).
