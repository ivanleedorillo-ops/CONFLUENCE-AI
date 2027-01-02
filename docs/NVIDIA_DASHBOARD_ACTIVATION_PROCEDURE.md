# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure

**Status:** Phase A Complete · Phase B Confirmed (`6/6` Each for Qwen & Nemotron) · **Phase B.2c LIVE VERIFIED (`15/15` on Nemotron via JSON Object Mode + Compact Semantic Contracts v1 + Deterministic `v5.3` Provenance Assembly; `req-79173d62a126`, `663` tok, `4.92s`, Mode-Isolated Marker Issued & Live on Dashboard)** · **V2.2.0-rc4 Evidence Guard Hardened & Compact Prompts Upgraded Offline (`phase-c-compact-prompts-v1.1`) After Live Phase C Agent 1 `schema_violation` (`req-d3a3710b7250`; `CB = 1/3` Healthy)**  
**Configured Production Default Model (`web/.env`):** `qwen/qwen4-35b-a3b` (preserved untouched; upstream `HTTP 529 Overloaded` observed during prior Phase C attempts)  
**Primary Adaptive Streaming Model:** `nvidia/nemotron-3.5-lightning-30b-a3b` (Phase B streaming verified `6/6`; Phase B.2c structured output live-verified **`15/15`** in `response_format_json_object_compact_semantic_v1`; Phase C workflow & Phase D dashboard acceptance pending next bounded operator authorization using `phase-c-compact-prompts-v1.1` — **zero CB reset needed**, `CB = 1/3` healthy)  
**Default Research Mode:** Local Deterministic (`0` external requests, `0` tokens — fully operational)  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Multi-Model Activation Status (`2027-01-02` / Operation Synapse V — `V2.2.0-rc4`)

| Component / Phase | Current Verified State | Status |
| :--- | :--- | :---: |
| **Phase A — Configuration & Ledger Alignment** | `web/.env` and `SharedBudgetLedger` V2 aligned to **`25` HTTP/inference requests/day**, **`50,000` tokens/day**, **`0` automatic retries**, `NVIDIA_NIM_REASONING_MODE=auto`, production default `CONFLUENCE_AI_PROVIDER=local` and `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b`. API key remains server-side only. | **COMPLETE** |
| **Adaptive Response Architecture & Hardened Evidence Guard (`V2.2.0-rc4`)** | `agents/compact_semantic_contracts.py` separates AI reasoning (`confluence-compact-semantic-v1`) from deterministic metadata/evidence, assembling complete `v5.3` contracts with explicit 4-class provenance (`AI_GENERATED`, `DETERMINISTIC_COMPUTED`, `TRUSTED_RUNTIME_METADATA`, `VERIFIED_HISTORICAL_EVIDENCE`) through a 9-stage fail-closed pipeline. `agents/evidence_guard.py` & `agents/structured_contracts.py` hardened against mixed-clause, conditional (`unless`), anaphoric, Unicode, underscored/hyphenated, and nested-JSON bypasses (`8/8` compliant PASS, `7/7` prohibited BLOCKED, `26/26` adversarial BLOCKED). | **IMPLEMENTED & VERIFIED** |
| **Phase B — Qwen (`qwen/qwen4-35b-a3b`)** | Passed **`6/6` gates** (`828 ms` first content, `34.56s`, `1,181` tok, `RAW_JSON_ACCEPTED`); legacy marker preserved byte-for-byte (`checkpoints/nvidia_streaming_verified.json`). Phase B.2 & Phase C incomplete (`HTTP 529 Overloaded` upstream). | **DIAGNOSTIC PASSED · WORKFLOW INCOMPLETE** |
| **Phase B — Nemotron (`nvidia/nemotron-3.5-lightning-30b-a3b`)** | Independently passed **`6/6` gates** (`1,078 ms` first content, `5.25s`, `623` tok, `RAW_JSON_ACCEPTED`); marker preserved byte-for-byte (`checkpoints/streaming_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json`). | **DIAGNOSTIC PASSED** |
| **Phase B.2 / B.2b — Strict `json_schema` Diagnostics (`OP-SYNAPSE-II` & `III`)** | `req-494fa83a39bd` (`877/877` tok) & `req-d115759c31a8` (`1,200/1,200` tok, `411` newlines, `42.54%` ws, `finish_reason="length"`) confirmed HTTP `200`, `0` schema prompt billing, and clean separated accounting while showing severe whitespace truncation under strict `json_schema` on hosted Nemotron. | **FAILED (`4/10`) · SUPERSEDED BY `json_object`** |
| **Phase B.2c — Adaptive `json_object` + Compact Semantic Diagnostic (`OP-SYNAPSE-V`, `req-79173d62a126`)** | **LIVE VERIFIED `15/15` GATES PASSED:** Hosted Nemotron returned **HTTP `200`**, **`finish_reason="stop"`**, **`1,109 ms` first content**, **`4.92s` total**, **`404 + 259 = 663` confirmed tokens** (`0` new unresolved), **`11` newlines**, **`11.88%` whitespace**, **`3.282 B/tok`**, **`RAW_JSON_ACCEPTED`**, **`100%` exact synthetic facts (`28, 30, 535.48, 1.57`)**, and **Evidence Guard PASSED**. Issued mode-isolated live verification marker `checkpoints/structured_output_verified/nvidia__nemotron-3.5-lightning-30b-a3b__json_object_compact_semantic_v1.json` (verified live on dashboard as `"JSON Object + Compact Verified"`). | **LIVE VERIFIED (`15/15`)** |
| **Phase C — Production Hybrid Five-Agent Orchestrator (`OP-SYNAPSE-V`, `req-d3a3710b7250`)** | Verified offline end-to-end across all 5 roles (`639` Python tests). In Live Phase C (`grantv2-d2a895ace6be`), Agent 1 streamed cleanly (`HTTP 200`, `finish_reason="stop"`, `7.45s`, `391 + 180 = 571` confirmed tokens, `0` newlines, `10.65%` ws, `RAW_JSON_ACCEPTED`, `Evidence Guard = PASS`, `0` new unresolved) but halted fail-closed (`schema_violation`) because Agent 1 merged sections into a 7-item `findings` array omitting the other 8 keys. All 5 compact prompts upgraded offline (`phase-c-compact-prompts-v1.1`) with explicit required top-level key counts and anti-merging directives; live Phase C re-run pending next bounded authorization. | **OFFLINE-VERIFIED · LIVE HALTED AT AGENT 1 (PROMPT FIXED OFFLINE)** |
| **Phase D — Dashboard Hybrid Integration (`hybrid_auth.py`, `ControlDialogs.tsx`, `AiLaboratoryPage.tsx`)** | Verified via live headless Chrome CDP across 6 viewports (`0px` overflow, `0` errors, live `"JSON Object + Compact Verified"` badge, `"Workflow Incomplete"` fail-closed gate, `Response mode` disclosure, `CB 1/3` healthy, `20 / 25` reqs & `45,474` tok remaining, two-step single-use `confirm_token`). Live browser acceptance halted per Section 25 pending Phase C workflow marker. | **IMPLEMENTED & OFFLINE-VERIFIED · LIVE PENDING PHASE C** |
| **Shared Budget Ledger V2 & Circuit Breaker** | Healthy (`shared-external-budget-ledger-v2`); `emergency_stop=false`; `0` active grants/reservations/in-flight; **`consecutive_failures = 1/3 (HEALTHY; 1/1 authorized reset cbreset-2a13941027 completed prior to Phase B.2c)`**. All **`16,805` unresolved reservation tokens across 7 historical requests** preserved untouched (`0` new unresolved across Synapse II, III, IV, and V!). Remaining UTC `2027-01-02` allowance: **`20/25` requests, `45,474/50,000` tokens**. | **HEALTHY (`1/3`) · RECONCILED** |
| **V2.1.3+ Local Deterministic Research & Isolation** | Fully operational as default (`160` cumulative unique trials, `93` memory records, `0` sealed holdout access, `0` MT5 execution grants, Auto Trading disabled). | **OPERATIONAL (DEFAULT)** |

---

## 2. Exact Next Separately Authorized Step to Complete Live Activation (`V2.2.0`)

Because **Phase B.2c is now LIVE VERIFIED (`15/15`)**, the mode-isolated structured-output marker is active, the circuit breaker is **healthy at `1/3`** (requiring **ZERO** circuit-breaker reset), and all 5 compact prompts have been hardened offline (`phase-c-compact-prompts-v1.1` with explicit required top-level key counts and anti-merging rules), completing full **`V2.2.0`** stable activation requires **only one bounded authorization (`<= 10` requests, `<= 24,000` tokens, `0` retries, `0` CB resets)**:

1. **Phase C Live Five-Role Workflow (`5` reqs, `<= 12,000` tok, `0` retries):** `engine.cli phase-c-run --response-mode response_format_json_object_compact_semantic_v1` using `phase-c-compact-prompts-v1.1` -> writes mode-bound Phase C workflow marker (`checkpoints/workflow_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json`).
2. **Phase D Live Browser Acceptance (`5` reqs, `<= 12,000` tok, `0` retries):** Execute one operator-confirmed live dashboard session in an isolated acceptance namespace (with background close/reopen continuity check) -> promote honestly to stable **`V2.2.0`**!

---

## 3. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- One verified NVIDIA model executing five specialized roles is never misrepresented as five independent AI models.
- Local Deterministic mode always remains available as the zero-cost default (`0` external API requests, `0` token spend).
