# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure

**Status:** Phase A Complete · Phase B Confirmed (`6/6` Each for Qwen & Nemotron) · **V2.2.0-rc3 Adaptive Response Architecture (`json_object` + Compact Semantic Contracts + Deterministic 4-Class Provenance Assembly + Mode-Isolated Markers + Honest 3-Badge UI) Implemented & Verified (`593` Python / `65` Laravel / 6-Viewport Chrome)** · **Live Phase B.2c (`req-949d41ecf09a`) Eliminated Nemotron Whitespace Loop (`229` comp tok, `11` newlines, `11.62%` ws, `RAW_JSON_ACCEPTED`, `100%` exact facts) but Halted on Local `evidence_guard.py:175` Passive-Lock False Positive (`CB = 3/3 TRIPPED`; Fixed Offline)**  
**Configured Production Default Model (`web/.env`):** `qwen/qwen4-35b-a3b` (preserved untouched; upstream `HTTP 529 Overloaded` observed during prior Phase C attempts)  
**Primary Adaptive Streaming Model:** `nvidia/nemotron-3.5-lightning-30b-a3b` (Phase B streaming verified `6/6`; preferred response mode: `response_format_json_object_compact_semantic_v1`; live Phase B.2c `req-949d41ecf09a` proved clean `stop` completion & compact JSON reliability; awaiting 1 separately authorized CB reset `3 -> 0` + Phase B.2c confirmation to issue marker & execute Phase C + Phase D)  
**Default Research Mode:** Local Deterministic (`0` external requests, `0` tokens — fully operational)  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Multi-Model Activation Status (`2027-01-02` / Operation Synapse IV — `V2.2.0-rc3`)

| Component / Phase | Current Verified State | Status |
| :--- | :--- | :---: |
| **Phase A — Configuration & Ledger Alignment** | `web/.env` and `SharedBudgetLedger` V2 aligned to **`25` HTTP/inference requests/day**, **`50,000` tokens/day**, **`0` automatic retries**, `NVIDIA_NIM_REASONING_MODE=auto`, production default `CONFLUENCE_AI_PROVIDER=local` and `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b`. API key remains server-side only. | **COMPLETE** |
| **Adaptive Response Architecture (`json_object` + Compact Semantic Contracts + Deterministic Provenance Assembly)** | `agents/compact_semantic_contracts.py` separates AI reasoning (`confluence-compact-semantic-v1`) from deterministic metadata/evidence, assembling complete `v5.3` contracts with explicit 4-class provenance (`AI_GENERATED`, `DETERMINISTIC_COMPUTED`, `TRUSTED_RUNTIME_METADATA`, `VERIFIED_HISTORICAL_EVIDENCE`) through a 9-stage fail-closed pipeline. `agents/providers/nvidia_nim.py` & `bounded_transport.py` enforce mode-and-model-isolated markers (`checkpoints/structured_output_verified/<slug>__json_object_compact_semantic_v1.json`) with zero silent fallback while preserving strict `json_schema` cleanly. | **IMPLEMENTED & OFFLINE-VERIFIED** |
| **Phase B — Qwen (`qwen/qwen4-35b-a3b`)** | Passed **`6/6` gates** (`828 ms` first content, `34.56s`, `1,181` tok, `RAW_JSON_ACCEPTED`); legacy marker preserved byte-for-byte (`checkpoints/nvidia_streaming_verified.json`). Phase B.2 & Phase C incomplete (`HTTP 529 Overloaded` upstream). | **DIAGNOSTIC PASSED · WORKFLOW INCOMPLETE** |
| **Phase B — Nemotron (`nvidia/nemotron-3.5-lightning-30b-a3b`)** | Independently passed **`6/6` gates** (`1,078 ms` first content, `5.25s`, `623` tok, `RAW_JSON_ACCEPTED`); marker preserved byte-for-byte (`checkpoints/streaming_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json`). | **DIAGNOSTIC PASSED** |
| **Phase B.2 / B.2b — Strict `json_schema` Diagnostics (`OP-SYNAPSE-II` & `III`)** | `req-494fa83a39bd` (`877/877` tok) & `req-d115759c31a8` (`1,200/1,200` tok, `411` newlines, `42.54%` ws, `finish_reason="length"`) confirmed HTTP `200`, `0` schema prompt billing, and clean separated accounting while showing severe whitespace truncation under strict `json_schema` on hosted Nemotron (consistent with authentic upstream vLLM issues `#38696`, `#48765`, `#19945`, `#15252`). | **FAILED (`4/10`) · SUPERSEDED BY `json_object`** |
| **Phase B.2c — Adaptive `json_object` + Compact Semantic Diagnostic (`OP-SYNAPSE-IV`, `req-949d41ecf09a`)** | **Empirical breakthrough:** Hosted Nemotron returned **HTTP `200`**, **`finish_reason="stop"`**, **`229` completion tokens** (`633` total tokens, `0` new unresolved), **`11` newlines** (`-97.3%`), **`11.62%` whitespace**, **`3.306 B/tok`**, **`RAW_JSON_ACCEPTED`**, **`100%` compact schema + exact synthetic numerical match (`28, 30, 535.48, 1.57`)**! Rejected (`12/15` gates, `CB 2/3 -> 3/3`) **solely** because its compliant passive statement `"Holdout validation locked; no live alpha deployment permitted"` hit a missing trailing-lock lookahead in `agents/evidence_guard.py:175` (now fixed and regression-tested offline!). | **RESPONSE RELIABILITY PROVEN · MARKER PENDING CB RESET** |
| **Phase C — Production Hybrid Five-Agent Orchestrator (`agents/hybrid_orchestrator.py`)** | Verified offline end-to-end across all 5 roles in `response_format_json_object_compact_semantic_v1` mode with genuine XAUUSD backtesting, `0` holdout rows, and 4-class provenance (`593` Python tests). Live Phase C not executed in Synapse IV due to `CB = 3/3` after Phase B.2c. | **OFFLINE-VERIFIED · LIVE PENDING CB RESET + B.2c** |
| **Phase D — Dashboard Hybrid Integration (`hybrid_auth.py`, `ControlDialogs.tsx`, `AiLaboratoryPage.tsx`)** | Verified via live headless Chrome CDP across 6 viewports (`0px` overflow, `0` errors, honest `"JSON Object Unverified"` badge, `Response mode` disclosure, `CB 3/3 (TRIPPED)` blocker, two-step single-use `confirm_token`). Live browser acceptance pending Phase B.2c + Phase C markers. | **IMPLEMENTED & OFFLINE-VERIFIED · LIVE PENDING** |
| **Shared Budget Ledger V2 & Circuit Breaker** | Healthy (`shared-external-budget-ledger-v2`); `emergency_stop=false`; `0` active grants/reservations/in-flight; **`consecutive_failures = 3/3 (TRIPPED; zero unauthorized resets)`**. All **`16,805` unresolved reservation tokens across 7 historical requests** preserved untouched (`0` new unresolved across Synapse II, III, and IV!). Remaining UTC `2027-01-02` allowance: **`22/25` requests, `46,708/50,000` tokens**. | **TRIPPED (`3/3`) · RECONCILED** |
| **V2.1.3+ Local Deterministic Research & Isolation** | Fully operational as default (`160` cumulative unique trials, `93` memory records, `0` sealed holdout access, `0` MT5 execution grants, Auto Trading disabled). | **OPERATIONAL (DEFAULT)** |

---

## 2. Exact Next Separately Authorized Step to Complete Live Activation (`V2.2.0`)

Because Operation Synapse IV empirically solved Nemotron's structured-output reliability (`req-949d41ecf09a`: `229` completion tokens, `11` newlines, `11.62%` whitespace, `RAW_JSON_ACCEPTED`, `100%` exact facts) and fixed the single local `evidence_guard.py:175` passive-lock false positive offline, completing full **`V2.2.0`** live activation now requires **only one explicitly authorized operation**:

1. **One Audited Circuit-Breaker Reset (`3 -> 0`):** `engine.cli nvidia-cb-reset-audited` (referencing `req-949d41ecf09a` and the offline `evidence_guard.py:175` fix).
2. **Phase B.2c Confirmation (`1` req, `<= 2,500` tok, `0` retries):** `engine.cli phase-b2c-diag` -> expected `15/15` PASS -> writes `checkpoints/structured_output_verified/nvidia__nemotron-3.5-lightning-30b-a3b__json_object_compact_semantic_v1.json`.
3. **Phase C Live Five-Role Workflow (`5` reqs, `<= 12,000` tok, `0` retries):** `engine.cli phase-c-run --response-mode response_format_json_object_compact_semantic_v1` -> writes mode-bound Phase C workflow marker.
4. **Phase D Live Browser Acceptance (`5` reqs, `<= 12,000` tok, `0` retries):** Execute one operator-confirmed live dashboard session in an isolated acceptance namespace -> promote honestly to stable **`V2.2.0`**!

---

## 3. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- One verified NVIDIA model executing five specialized roles is never misrepresented as five independent AI models.
- Local Deterministic mode always remains available as the zero-cost default (`0` external API requests, `0` token spend).
