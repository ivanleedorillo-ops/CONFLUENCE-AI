# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure

**Status:** Phase A Complete · Phase B Confirmed for Both Models (`6/6` Gates Each) · **Phase C Ready for Bounded Nemotron Execution** · **Phase D Blocked**  
**Configured Production Model:** `qwen/qwen4-35b-a3b` (preserved in `web/.env`; upstream `HTTP 529 Overloaded` observed during prior Phase C attempts)  
**Verified Alternative Streaming Model:** `nvidia/nemotron-3.5-lightning-30b-a3b` (independently verified `6/6` via `STREAMING_DIAGNOSTIC` on `2027-01-01`; scoped job override only)  
**Default Research Mode:** Local Deterministic (`0` external requests, `0` tokens — fully operational)  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Multi-Model Activation Status (`2027-01-01`)

| Component / Phase | Current Verified State | Status |
| :--- | :--- | :---: |
| **Phase A — Configuration & Ledger Alignment** | `web/.env` and `SharedBudgetLedger` V2 aligned to **`25` HTTP/inference requests/day**, **`50,000` tokens/day**, **`0` automatic retries**, `NVIDIA_NIM_REASONING_MODE=auto`, production default `CONFLUENCE_AI_PROVIDER=local` and `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b`. API key configured server-side only (never exposed to browser or local Engine B workers). | **COMPLETE** |
| **Multi-Model Capability Registry & Marker Isolation** | `agents/providers/bounded_transport.py` defines an explicit `MODEL_CAPABILITIES` registry supporting `qwen/qwen4-35b-a3b` and `nvidia/nemotron-3.5-lightning-30b-a3b` while hard-blocking unapproved models. Model verification markers are isolated at `checkpoints/streaming_verified/<org>__<model>.json` (`nvidia-streaming-verified-v2`), preserving Qwen's legacy `checkpoints/nvidia_streaming_verified.json` strictly for Qwen. `NvidiaNimProvider` blocks live `STREAMING_RESEARCH` for any model lacking its own valid marker. | **IMPLEMENTED & VERIFIED** |
| **Phase B — Qwen (`qwen/qwen4-35b-a3b`)** | Passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`): HTTP `200`, `finish_reason="stop"`, `0` retries, `828 ms` first content, `34.56s` total, authoritative usage (`502 + 679 = 1,181` tokens, `0` reasoning tokens via `chat_template_kwargs.enable_thinking=false`), `RAW_JSON_ACCEPTED` under `confluence-agent-contract-v5.3`, Evidence Guard clean, grant closed `consumed_completed`, legacy marker preserved byte-for-byte at `checkpoints/nvidia_streaming_verified.json`. | **PASSED (`6/6`)** |
| **Phase B — Nemotron (`nvidia/nemotron-3.5-lightning-30b-a3b`)** | Independently passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`, `op-nvidia-nemotron-diag-20270101-001`): HTTP `200`, `finish_reason="stop"`, `0` retries, `1,078 ms` first content (`< 90s`), **`5.25s` total** (`< 180s`), authoritative usage (`307` prompt + `316` completion = **`623` tokens**, `0` reasoning-only events, `0` reasoning tokens via `chat_template_kwargs.enable_thinking=false` and `stream_options.include_usage=true`), `RAW_JSON_ACCEPTED` under `confluence-agent-contract-v5.3`, Evidence Guard clean (`4/4` exact numeric checks), grant closed `consumed_completed`, model-isolated marker persisted at `checkpoints/streaming_verified/nvidia__nemotron-3.5-lightning-30b-a3b.json`. Conservative `worst_case_utf8_byte_fallback` estimator preserved untouched. | **PASSED (`6/6`)** |
| **Phase C — Bounded Live Five-Agent Collaboration** | **Qwen Attempts 1–3:** Attempt 1 passed Agent 1 (`34.92s`, `1,475` tokens) then halted fail-closed at Agent 2 on SSE `provider_error_event`; Attempts 2 and 3 halted fail-closed at Agent 1 on upstream NVIDIA **`HTTP 529 Overloaded ("Service temporarily overloaded")`** (`0` retries, `0` fallback, grants revoked), tripping the local circuit breaker at `3/3`. **Nemotron Attempt 1 (`op-nvidia-nemotron-phasec-001`):** Transport, streaming (`1.015s` first content, `10.17s` total, `0` retries, `0` reasoning tokens), `4/4` numeric accuracy, and authoritative usage (`527 + 673 = 1,200` tokens) all succeeded without upstream overload; strict v5.3 schema + Evidence Guard halted fail-closed at Agent 1 (`schema_error:uncertainty:list_type` and `evidence_guard:LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED`; grant revoked, CB `1/3`). **Canonical v5.3 Prompt Refinements (`agents/phase_c_prompts.py`):** Clarified explicit JSON array types (`JSON arrays([...],never bare str)`), explicit offline research-only / no-deployment-recommendations scope, and concise minified single-line JSON across all five agents without weakening contracts, `DeterministicEvidenceGuard`, or conservative byte-fallback estimation. | **INCOMPLETE (Ready for Nemotron Attempt 2)** |
| **Phase D — Dashboard Grant-Gated NVIDIA Wiring** | Intentionally **BLOCKED** until Phase C completes `5/5` cleanly and receives separate operator authorization. `LabControlManager.ai_research_control()` continues to reject `provider="nvidia_nim"` (`EXTERNAL_APPROVAL_REQUIRED`), `PythonEngineBridge.v21Control()` keeps `forwardNimEnv: false`, and `build_isolated_engine_b_env(allow_nvidia_key=False)` strips `NVIDIA_NIM_API_KEY`. | **BLOCKED** |
| **Sanitized SSE Error Observability & Pacing** | `agents/providers/bounded_transport.py` captures allowlisted, redacted (`<= 240`-char) SSE provider error details into `NimRequestDiagnosticsError.provider_error` and ledger `transport.provider_error_event`, and provides cancellation-aware & grant-expiry-aware `pace_between_sequential_requests()` (`>= 3.0s` inter-agent pacing). `agents/research_context.py` provides explicit `spread_pts` vs. pips vs. price-unit disclosure (`MT5_SPREAD_UNIT_DISCLOSURE`). | **VERIFIED** |
| **Shared Budget Ledger V2 & Audited CB Reset** | Healthy (`shared-external-budget-ledger-v2`); `emergency_stop=false`; `0` active external grants, `0` active reservations, `0` in-flight requests, `0` budget violations; `consecutive_failures = 1/3` following Nemotron Phase C Attempt 1 fail-closed contract halt (no further CB reset; `max_consecutive_failures = 3` preserved). All **`14,805` historical unresolved reservation tokens across 6 requests** remain conservatively preserved on their originating UTC dates (`2026-12-26`: `4,162`; `2026-12-30`: `1,665` + `1,978`; `2027-01-01`: `3,000` + `2,000` + `2,000`). | **HEALTHY & RECONCILED** |
| **V2.1.3 Local Deterministic Research & Isolation** | Fully operational as default mode (`160` reconciled cumulative unique trials, `93` research memory records, `0` sealed holdout rows accessed, `0` active MT5 execution grants, Auto Trading disabled). Dedicated least-privilege Windows OS account separation remains honestly disclosed as `PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY`. | **OPERATIONAL (DEFAULT)** |

---

## 2. Requirements for Bounded Phase C Execution

Do not work around upstream `HTTP 529 Overloaded` congestion via local retries, silent deterministic fallbacks, or automatic model switching. Any separately authorized Phase C run must enforce:

1. **Verified Model-Isolated Marker:** Verify the target model's dedicated marker (`checkpoints/streaming_verified/<org>__<model>.json` or Qwen's legacy marker strictly for Qwen) before live `STREAMING_RESEARCH`.
2. **Conservative Prompt-Byte & Output-Headroom Preflight:** For uncalibrated models such as `nvidia/nemotron-3.5-lightning-30b-a3b`, preserve `worst_case_utf8_byte_fallback` (`raw_bytes + 128`) and verify offline across all five agents (including worst-case valid handoffs and deterministic backtest summaries) that every role retains sufficient output headroom within `ROLE_LIMITS` (`2,000 / 3,000 / 2,000 / 3,000 / 2,000`) and the `12,000`-token grant cap.
3. **Strict Safety, Pacing, and Accounting Bounds:**
   - Keep all `14,805` historical unresolved token reservations preserved on their originating UTC dates.
   - Keep `0` automatic retries, `0` silent fallback, `0` automatic model switching, `>= 3.0s` cancellation/expiry-aware inter-agent pacing, `<= 5` inference requests / `<= 12,000` tokens / `900s` TTL, and strict `confluence-agent-contract-v5.3` + deterministic proposal firewall enforcement.
   - Keep `CONFLUENCE_AI_PROVIDER=local` and `NVIDIA_NIM_MODEL=qwen/qwen4-35b-a3b` unchanged in `web/.env`, using scoped job-level overrides for alternative verified models.

---

## 3. Mandatory Pre-Activation Gates for Future Phase D (Blocked Until Phase C Passes)

Only after Phase C completes `5/5` live agents + deterministic backtesting + memory governance cleanly and separate operator authorization is granted:

1. **Add Explicit Two-Step Scoped V2 Grant Confirmation in UI & Controller:**
   - Never allow a single click on *Start Research* to mint an external grant silently.
   - Display the selected verified model (`qwen/qwen4-35b-a3b` or `nvidia/nemotron-3.5-lightning-30b-a3b`), exact per-session cap (`<= 5` inference requests, `<= 12,000` tokens, `0` retries, `<= 900s` TTL), live remaining daily ledger allowance (`X / 25` requests, `Y / 50,000` tokens), and non-execution / holdout-locked attestation (`< 2026-09-28T00:00:00Z`).
2. **Wire Grant-Verified `nvidia_nim` Execution in `lab_controls.py` & `runtime_workers.py`:**
   - Require BOTH a valid unexpired V2 `ExternalGrant` matching `session_id` & model AND a valid model-isolated verification marker for that exact model.
   - Forward `NVIDIA_NIM_API_KEY` via `build_isolated_engine_b_env(allow_nvidia_key=True)` ONLY for the grant-verified Engine B research invocation; revoke/close the grant automatically on completion, cancellation, timeout, or error without ever silently falling back to Local Deterministic output.
   - Keep **Local Deterministic** as the zero-cost default and keep continuous unattended NVIDIA polling permanently disabled (`external_inference_enabled_by_default = false`).

---

## 4. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- Local Deterministic mode always remains available with `0` external API requests and `0` token spend.
