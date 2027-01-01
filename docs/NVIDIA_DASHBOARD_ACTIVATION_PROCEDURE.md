# CONFLUENCE AI — NVIDIA NIM Dashboard Activation Procedure

**Status:** Phase A Complete · Phase B Confirmed (`6/6` Gates) · **Phase C Incomplete (Upstream NVIDIA `HTTP 529 Overloaded`)** · **Phase D Blocked**  
**Configured Provider / Model:** NVIDIA NIM · `qwen/qwen4-35b-a3b`  
**Default Research Mode:** Local Deterministic (`0` external requests, `0` tokens — fully operational)  
**Broker Execution Authority:** PERMANENTLY DENIED for all AI research paths  

---

## 1. Current Verified Activation Status (As of 2027-01-01 Stabilization)

| Component / Phase | Current Verified State | Status |
| :--- | :--- | :---: |
| **Phase A — Configuration & Ledger Alignment** | `web/.env` and `SharedBudgetLedger` V2 aligned to **`25` HTTP/inference requests/day**, **`50,000` tokens/day**, **`0` automatic retries**, `NVIDIA_NIM_REASONING_MODE=auto`. API key configured server-side only (never exposed to browser or Engine B local workers). | **COMPLETE** |
| **Phase B — Bounded Live Streaming Diagnostic** | Passed **`6/6` gates** under `STREAMING_DIAGNOSTIC` (`synth-stream-diag-v53-001`): HTTP `200`, `finish_reason="stop"`, `0` retries, `828 ms` first content (`< 90s`), `34.56s` total (`< 180s`), authoritative usage (`502` prompt + `679` completion = `1,181` tokens, `0` reasoning tokens via `chat_template_kwargs.enable_thinking=false` and `stream_options.include_usage=true`), `RAW_JSON_ACCEPTED` under `confluence-agent-contract-v5.3`, Evidence Guard clean, grant closed `consumed_completed`, marker persisted at `checkpoints/nvidia_streaming_verified.json`. *Note: Reassess marker compatibility with the updated sanitized SSE error transport before future live execution.* | **PASSED (Reassess After Micro-Patch)** |
| **Phase C — Bounded Live Five-Agent Collaboration** | **Attempt 1:** Agent 1 (`market_analyst`) passed 100% live (`34.92s`, `1,475` tokens, `RAW_JSON_ACCEPTED`, `4/4` numeric checks); halted fail-closed at Agent 2 on a 117-byte SSE `provider_error_event` (`0` retries, `0` fallback, grant revoked). **Attempt 2 (after observability micro-patch):** Halted fail-closed at Agent 1 in `734 ms` on explicitly reported NVIDIA **`HTTP 529 Overloaded ("Service temporarily overloaded")`** (`0` retries, `0` fallback, grant revoked). Full 5/5 live cycle has not yet completed. | **INCOMPLETE (Upstream Capacity Blocker)** |
| **Phase D — Dashboard Grant-Gated NVIDIA Wiring** | Intentionally **BLOCKED** until Phase C completes `5/5` cleanly and receives separate operator authorization. `LabControlManager.ai_research_control()` continues to reject `provider="nvidia_nim"` (`EXTERNAL_APPROVAL_REQUIRED`), `PythonEngineBridge.v21Control()` keeps `forwardNimEnv: false`, and `build_isolated_engine_b_env(allow_nvidia_key=False)` strips `NVIDIA_NIM_API_KEY`. | **BLOCKED** |
| **Sanitized SSE Error Observability & Pacing** | `agents/providers/bounded_transport.py` captures allowlisted, redacted (`<= 240`-char) SSE provider error details into `NimRequestDiagnosticsError.provider_error` and ledger `transport.provider_error_event`, and provides cancellation-aware & grant-expiry-aware `pace_between_sequential_requests()` (`>= 3.0s` inter-agent pacing; worst-case 5-agent workflow + pacing + replay = `857s <= 900s` TTL). `agents/research_context.py` provides explicit `spread_pts` vs. pips vs. price-unit disclosure (`MT5_SPREAD_UNIT_DISCLOSURE`). | **VERIFIED OFFLINE** |
| **Shared Budget Ledger V2 & Unresolved Accounting** | Healthy (`shared-external-budget-ledger-v2`); `emergency_stop=false`; `0` active external grants, `0` active reservations, `0` in-flight requests, `0` budget violations; `consecutive_failures = 2/3` (not manually reset; `max_consecutive_failures = 3` preserved). All **`12,805` unresolved reservation tokens across 5 requests** remain conservatively preserved on their originating UTC dates (`2026-12-26`: `4,162`; `2026-12-30`: `1,665` + `1,978`; `2027-01-01`: `3,000` + `2,000`). | **HEALTHY & RECONCILED** |
| **V2.1.3 Local Deterministic Research & Isolation** | Fully operational as default mode (`160` reconciled cumulative unique trials, `93` research memory records, `0` sealed holdout rows accessed, `0` active MT5 execution grants, Auto Trading disabled). Dedicated least-privilege Windows OS account separation remains honestly disclosed as `PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY`. | **OPERATIONAL (DEFAULT)** |

---

## 2. Requirements Before Next Separately Authorized Phase C Attempt

Do not attempt to work around upstream NVIDIA `HTTP 529 Overloaded` congestion via local retries, silent deterministic fallbacks, or architectural redesign. Before requesting operator authorization for **Phase C Attempt 3**:

1. **Wait for Upstream NVIDIA NIM Capacity Recovery:** Confirm operator timing window away from `HTTP 529 Overloaded` load spikes.
2. **Reassess Phase B Marker Compatibility:** Verify `checkpoints/nvidia_streaming_verified.json` provenance against the updated `bounded_transport.py` observability micro-patch (re-run a bounded Phase B probe only if operator requests fresh transport confirmation).
3. **Account for Circuit-Breaker Headroom (`2/3`):** `consecutive_failures` is preserved at `2/3` without manual reset. One further consecutive failure will automatically trip the `3/3` circuit breaker (requiring explicit operator review before any subsequent external attempt). A passing `5/5` cycle organically resets `consecutive_failures` to `0`.
4. **Preserve All Scientific & Safety Invariants:**
   - Keep `12,805` unresolved token reservations preserved on their originating UTC dates.
   - Keep `160` existing trials and `93` memory records intact.
   - Keep `0` automatic retries, `0` silent fallback, `>= 3.0s` cancellation/expiry-aware inter-agent pacing, `<= 5` inference requests / `<= 12,000` tokens / `900s` TTL (`857s` worst-case bound), and strict `confluence-agent-contract-v5.3` + deterministic proposal firewall enforcement.

---

## 3. Mandatory Pre-Activation Gates for Future Phase D (Blocked Until Phase C Passes)

Only after Phase C completes `5/5` live agents + deterministic backtesting + memory governance cleanly and separate operator authorization is granted:

1. **Add Explicit Two-Step Scoped V2 Grant Confirmation in UI & Controller:**
   - Never allow a single click on *Start Research* to mint an external grant silently.
   - Display model (`qwen/qwen4-35b-a3b`), exact per-session cap (`<= 5` inference requests, `<= 12,000` tokens, `0` retries, `<= 900s` TTL), live remaining daily ledger allowance (`X / 25` requests, `Y / 50,000` tokens), and non-execution / holdout-locked attestation (`< 2026-09-28T00:00:00Z`).
2. **Wire Grant-Verified `nvidia_nim` Execution in `lab_controls.py` & `runtime_workers.py`:**
   - Require BOTH a valid unexpired V2 `ExternalGrant` matching `session_id` & model AND verified `checkpoints/nvidia_streaming_verified.json`.
   - Forward `NVIDIA_NIM_API_KEY` via `build_isolated_engine_b_env(allow_nvidia_key=True)` ONLY for the grant-verified Engine B research invocation; revoke/close the grant automatically on completion, cancellation, timeout, or error without ever silently falling back to Local Deterministic output.
   - Keep **Local Deterministic** as the zero-cost default and keep continuous unattended NVIDIA polling permanently disabled (`external_inference_enabled_by_default = false`).

---

## 4. Non-Negotiable Safeguards

- Real-money broker execution remains **permanently prohibited**.
- AI research agents never receive broker order authority, MT5 bridge secrets, or sealed holdout data (`>= 2026-09-28T00:00:00Z`).
- Local Deterministic mode always remains available with `0` external API requests and `0` token spend.
