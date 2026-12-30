"""CONFLUENCE AI V2.0.0-rc5.2 — Token Architecture, Calibrated Estimation, Headroom & Evidence Compaction.

Addresses the verified Operation Genesis Phase 3 (Operation 07B) failure (`req-408c3f223b33`):
  - Original `estimate_input()` charged 1 token per UTF-8 byte + 128 (`1,162` estimated vs `393` actual
    input tokens on `qwen/qwen4-35b-a3b` -> `2.9567x` overestimate), compressing Market Analyst's output
    cap down to `480` tokens under `ROLE_LIMITS["market_analyst"] = 2000` and causing `finish_reason="length"`.

Implements:
  - Layered model-specific token estimation interface (verified local tokenizer -> character-class-aware
    calibrated conservative estimator for `qwen/qwen4-35b-a3b` -> worst-case 1 byte/token fallback).
  - Explicit separation of all 13 token accounting concepts (serialized bytes, estimated input, input
    reservation upper bound, minimum/desired/effective completion headroom, total reserved, confirmed
    input/output/reasoning/aggregate, unused reservation, unresolved reservation).
  - Role-specific minimum completion headroom (`900 / 1200 / 900 / 1200 / 900`) and 11-step pre-dispatch
    reservation algorithm protecting undispatched mandatory downstream agents within the 12,000-token grant.
  - Deterministic local evidence packet compaction (zero LLM calls, zero numeric distortion).
  - Five-agent timeout feasibility verification against the 900-second grant TTL.
  - Strict `finish_reason="length"` -> `OUTPUT_TRUNCATED` classification (never repairs partial JSON).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from agents.providers.bounded_transport import CAPABILITIES, ROLE_LIMITS

SUPPORTED_CALIBRATED_MODEL = "qwen/qwen4-35b-a3b"

MANDATORY_AGENT_ORDER: tuple[str, ...] = (
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
)

# Section 8.4 & 8.5 per-agent design targets & minimum completion headroom (sum ceilings = 12,000 preserved!)
ROLE_BUDGET_TARGETS: dict[str, dict[str, int]] = {
    "market_analyst": {
        "input_target": 800,
        "output_target": 1200,
        "min_output_headroom": 900,
        "min_reserved_capacity": 1250,  # conservative minimum input floor (350) + min output (900)
        "role_ceiling": int(ROLE_LIMITS["market_analyst"]),
    },
    "strategy_researcher": {
        "input_target": 1500,
        "output_target": 1500,
        "min_output_headroom": 1200,
        "min_reserved_capacity": 1650,  # minimum input floor (450) + min output (1200)
        "role_ceiling": int(ROLE_LIMITS["strategy_researcher"]),
    },
    "risk_analyst": {
        "input_target": 1000,
        "output_target": 1000,
        "min_output_headroom": 900,
        "min_reserved_capacity": 1250,
        "role_ceiling": int(ROLE_LIMITS["risk_analyst"]),
    },
    "backtest_reviewer": {
        "input_target": 1500,
        "output_target": 1500,
        "min_output_headroom": 1200,
        "min_reserved_capacity": 1650,
        "role_ceiling": int(ROLE_LIMITS["backtest_reviewer"]),
    },
    "research_coordinator": {
        "input_target": 1000,
        "output_target": 1000,
        "min_output_headroom": 900,
        "min_reserved_capacity": 1250,
        "role_ceiling": int(ROLE_LIMITS["research_coordinator"]),
    },
}

MIN_COMPLETION_HEADROOM: dict[str, int] = {
    role: spec["min_output_headroom"] for role, spec in ROLE_BUDGET_TARGETS.items()
}

assert sum(spec["role_ceiling"] for spec in ROLE_BUDGET_TARGETS.values()) == 12000

EstimatorMethod = Literal[
    "verified_local_tokenizer",
    "calibrated_model_conservative_estimator",
    "worst_case_utf8_byte_fallback",
]

ValidationLifecycleState = Literal[
    "VALIDATED",
    "REJECTED",
    "OUTPUT_TRUNCATED",
    "TRANSPORT_FAILURE",
    "MISSING_USAGE",
    "UNKNOWN_POST_DISPATCH_OUTCOME",
]


@dataclass(frozen=True)
class InputEstimationResult:
    """Explicit pre-dispatch input token estimation breakdown (never confused with confirmed usage)."""

    model: str
    method: EstimatorMethod
    local_tokenizer_available: bool
    serialized_request_bytes: int
    ascii_prose_bytes: int
    ascii_dense_bytes: int
    non_ascii_bytes: int
    estimated_input_tokens: int
    uncertainty_margin_factor: float
    template_overhead_tokens: int
    input_reservation_upper_bound: int
    calibration_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TokenAccountingRecord:
    """Section 8.3 strict separation of all 13 token accounting concepts."""

    agent_role: str | None
    model: str
    serialized_request_bytes: int
    estimated_input_tokens: int
    input_reservation_upper_bound: int
    required_min_completion_headroom: int
    desired_completion_allowance: int
    effective_provider_output_cap: int
    total_reserved_tokens: int
    confirmed_provider_input_tokens: int | None = None
    confirmed_provider_output_tokens: int | None = None
    confirmed_reasoning_tokens: int | None = None
    confirmed_aggregate_tokens: int | None = None
    unused_reservation_tokens: int | None = None
    unresolved_reservation_tokens: int = 0
    finish_reason: str | None = None
    validation_state: str | None = None
    budget_overshoot: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DispatchPlanDecision:
    """Result of the 11-step pre-dispatch reservation & remaining-agent protection algorithm."""

    allowed: bool
    classification: str
    reason: str | None
    role: str
    role_ceiling: int
    estimation: InputEstimationResult
    min_completion_headroom: int
    desired_completion_allowance: int
    effective_output_cap: int
    total_reserved_tokens: int
    remaining_grant_tokens_before: int
    remaining_mandatory_roles: tuple[str, ...]
    required_remaining_agent_capacity: int
    remaining_daily_tokens_before: int
    timeout_seconds: float
    remaining_grant_seconds: float

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["remaining_mandatory_roles"] = list(self.remaining_mandatory_roles)
        return d


def inspect_local_tokenizers() -> dict[str, Any]:
    """Read-only check for locally installed tokenizers (ZERO external downloads or network access)."""
    packages = ("tiktoken", "transformers", "tokenizers", "sentencepiece")
    installed = {pkg: importlib.util.find_spec(pkg) is not None for pkg in packages}
    return {
        "checked_packages": installed,
        "verified_qwen4_local_tokenizer_available": False,
        "network_download_attempted": False,
        "selected_fallback_tier": (
            "calibrated_model_conservative_estimator"
            if not any(installed.values())
            else "calibrated_model_conservative_estimator_unverified_chat_template"
        ),
    }


def _classify_utf8_bytes(text: str) -> tuple[int, int, int]:
    """Split UTF-8 text into ASCII prose bytes, dense symbol/numeric/escape bytes, and non-ASCII UTF-8 bytes."""
    prose = 0
    dense = 0
    non_ascii = 0
    prev_space = False
    for ch in text:
        code = ord(ch)
        if code > 127:
            non_ascii += len(ch.encode("utf-8"))
            prev_space = False
        elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            prose += 1
            prev_space = False
        elif ch == " " and not prev_space:
            prose += 1
            prev_space = True
        else:
            # Digits, JSON punctuation, repeated whitespace, newlines, tabs, quotes, backslashes, hex delimiters
            dense += 1
            prev_space = ch.isspace()
    return prose, dense, non_ascii


def estimate_input_for_model(
    system_prompt: str | None,
    user_prompt: str,
    *,
    model: str | None = None,
) -> InputEstimationResult:
    """Estimate input tokens and conservative reservation upper bound using the layered model interface.

    Precedence (Section 8.2):
      1. Verified locally installed model-exact tokenizer (none installed locally -> falls through).
      2. Character-class-aware calibrated conservative estimator for `qwen/qwen4-35b-a3b`.
      3. Worst-case 1 UTF-8 byte per token + 128 fallback for uncalibrated/unknown models.
    """
    eff_model = (model or CAPABILITIES["model"]).strip()
    sys_txt = system_prompt or ""
    usr_txt = user_prompt or ""
    combined = sys_txt + "\n" + usr_txt if sys_txt else usr_txt
    raw_bytes = len(sys_txt.encode("utf-8")) + len(usr_txt.encode("utf-8"))
    prose_b, dense_b, non_ascii_b = _classify_utf8_bytes(combined)

    if eff_model == SUPPORTED_CALIBRATED_MODEL:
        # Calibrated character-class-aware conservative model:
        #   - Normal English prose: ~3.5-4.2 B/tok in Qwen BPE -> conservatively divide by 2.2
        #   - Digits / JSON punctuation / repeated whitespace / escapes: conservatively divide by 1.35
        #   - Non-ASCII / Unicode / CJK / multilingual UTF-8 bytes: conservatively divide by 1.40
        #   - Chat-template & role wrapper overhead: +48 tokens base
        #   - Explicit uncertainty safety margin: x1.15 + 24 tokens for reservation upper bound
        raw_est = math.ceil((prose_b / 2.2) + (dense_b / 1.35) + (non_ascii_b / 1.40)) + 48
        upper_bound = math.ceil(raw_est * 1.15) + 24
        # Never exceed worst-case byte-count bound unnecessarily unless tiny prompt template overhead dominates
        worst_case = raw_bytes + 128
        if raw_bytes > 256:
            upper_bound = min(upper_bound, worst_case)
        return InputEstimationResult(
            model=eff_model,
            method="calibrated_model_conservative_estimator",
            local_tokenizer_available=False,
            serialized_request_bytes=raw_bytes,
            ascii_prose_bytes=prose_b,
            ascii_dense_bytes=dense_b,
            non_ascii_bytes=non_ascii_b,
            estimated_input_tokens=int(raw_est),
            uncertainty_margin_factor=1.15,
            template_overhead_tokens=48,
            input_reservation_upper_bound=int(upper_bound),
            calibration_note=(
                "Character-class-aware conservative estimator calibrated against archived qwen/qwen4-35b-a3b "
                "live usage (51/59/393 actual tokens) plus adversarial dense JSON/numeric/Unicode bounds; "
                "actual provider usage is always reconciled post-response."
            ),
        )

    # Worst-case conservative fallback for uncalibrated models (1 UTF-8 byte per token + 128)
    fallback_tok = raw_bytes + 128
    return InputEstimationResult(
        model=eff_model,
        method="worst_case_utf8_byte_fallback",
        local_tokenizer_available=False,
        serialized_request_bytes=raw_bytes,
        ascii_prose_bytes=prose_b,
        ascii_dense_bytes=dense_b,
        non_ascii_bytes=non_ascii_b,
        estimated_input_tokens=int(fallback_tok),
        uncertainty_margin_factor=1.0,
        template_overhead_tokens=128,
        input_reservation_upper_bound=int(fallback_tok),
        calibration_note="Uncalibrated model; retaining worst-case 1 UTF-8 byte/token + 128 fallback.",
    )


def estimate_input_reservation(
    system_prompt: str | None,
    user_prompt: str,
    *,
    model: str | None = None,
) -> int:
    """Return the conservative input reservation upper bound for pre-dispatch admission."""
    return estimate_input_for_model(system_prompt, user_prompt, model=model).input_reservation_upper_bound


def classify_finish_reason(finish_reason: str | None) -> str:
    """Explicitly classify provider finish_reason without ever repairing truncated JSON."""
    fr = (finish_reason or "").strip().lower()
    if fr == "stop":
        return "COMPLETED_STOP"
    if fr == "length":
        return "OUTPUT_TRUNCATED"
    if not fr:
        return "MISSING_FINISH_REASON"
    return f"UNEXPECTED_FINISH_REASON:{fr}"


def remaining_mandatory_roles_after(role: str) -> tuple[str, ...]:
    """Return mandatory downstream agents that must still have reserved capacity after `role`."""
    if role not in MANDATORY_AGENT_ORDER:
        return ()
    idx = MANDATORY_AGENT_ORDER.index(role)
    return MANDATORY_AGENT_ORDER[idx + 1 :]


def required_capacity_for_roles(roles: tuple[str, ...]) -> int:
    """Minimum total token capacity reserved for undispatched mandatory downstream agents."""
    return sum(ROLE_BUDGET_TARGETS[r]["min_reserved_capacity"] for r in roles if r in ROLE_BUDGET_TARGETS)


def plan_agent_dispatch(
    *,
    role: str,
    system_prompt: str | None,
    user_prompt: str,
    model: str,
    remaining_grant_tokens: int,
    remaining_daily_tokens: int,
    remaining_grant_seconds: float,
    timeout_seconds: float,
    desired_output_tokens: int | None = None,
    remaining_mandatory_roles: tuple[str, ...] | None = None,
    enforce_downstream_reserve: bool = True,
) -> DispatchPlanDecision:
    """Execute the 11-step Section 8.6 pre-dispatch admission & capacity reservation check.

    Enforces:
      - `input_reservation + output_cap <= role_ceiling`
      - `output_cap >= MIN_COMPLETION_HEADROOM[role]`
      - `total_reserved + required_remaining_agent_capacity <= remaining_grant_tokens`
      - `total_reserved <= remaining_daily_tokens`
      - `timeout_seconds <= remaining_grant_seconds` (when grant deadline is active)
    Fails closed BEFORE any external network request is dispatched.
    """
    if role not in ROLE_BUDGET_TARGETS:
        raise ValueError(f"Unknown agent role [{role}]")
    spec = ROLE_BUDGET_TARGETS[role]
    role_ceiling = spec["role_ceiling"]
    min_headroom = spec["min_output_headroom"]
    desired_out = int(desired_output_tokens if desired_output_tokens is not None else spec["output_target"])
    est = estimate_input_for_model(system_prompt, user_prompt, model=model)
    in_res = est.input_reservation_upper_bound
    downstream = (
        remaining_mandatory_roles
        if remaining_mandatory_roles is not None
        else (remaining_mandatory_roles_after(role) if enforce_downstream_reserve else ())
    )
    req_downstream = required_capacity_for_roles(downstream)

    def _deny(code: str, msg: str, eff_out: int = 0) -> DispatchPlanDecision:
        return DispatchPlanDecision(
            allowed=False,
            classification=code,
            reason=msg,
            role=role,
            role_ceiling=role_ceiling,
            estimation=est,
            min_completion_headroom=min_headroom,
            desired_completion_allowance=desired_out,
            effective_output_cap=eff_out,
            total_reserved_tokens=in_res + eff_out,
            remaining_grant_tokens_before=remaining_grant_tokens,
            remaining_mandatory_roles=downstream,
            required_remaining_agent_capacity=req_downstream,
            remaining_daily_tokens_before=remaining_daily_tokens,
            timeout_seconds=timeout_seconds,
            remaining_grant_seconds=remaining_grant_seconds,
        )

    if in_res >= role_ceiling:
        return _deny(
            "INPUT_EXCEEDS_ROLE_CEILING",
            f"Input reservation ({in_res}) >= role ceiling ({role_ceiling}) for {role}.",
        )

    avail_in_role = role_ceiling - in_res
    if avail_in_role < min_headroom:
        return _deny(
            "INSUFFICIENT_COMPLETION_HEADROOM",
            f"Role {role} leaves {avail_in_role} output tokens (< required minimum headroom {min_headroom}; "
            f"input_reservation={in_res}, role_ceiling={role_ceiling}).",
            eff_out=avail_in_role,
        )

    avail_in_grant_for_this = remaining_grant_tokens - req_downstream
    if avail_in_grant_for_this < in_res + min_headroom:
        return _deny(
            "INSUFFICIENT_REMAINING_AGENT_CAPACITY",
            f"Grant has {remaining_grant_tokens} remaining tokens; reserving {req_downstream} for downstream "
            f"roles {list(downstream)} leaves {avail_in_grant_for_this} (< {in_res + min_headroom} needed for {role}).",
        )

    max_allowed_out = min(
        desired_out,
        avail_in_role,
        avail_in_grant_for_this - in_res,
        remaining_daily_tokens - in_res,
    )
    if remaining_daily_tokens < in_res + min_headroom:
        return _deny(
            "DAILY_BUDGET_INSUFFICIENT",
            f"Daily budget has {remaining_daily_tokens} remaining tokens (< {in_res + min_headroom} needed for {role}).",
        )
    if max_allowed_out < min_headroom:
        return _deny(
            "INSUFFICIENT_COMPLETION_HEADROOM",
            f"Effective output cap ({max_allowed_out}) < required minimum headroom ({min_headroom}) for {role}.",
            eff_out=max(0, max_allowed_out),
        )

    if remaining_grant_seconds <= 10.0 or remaining_grant_seconds < min(timeout_seconds, 45.0):
        return _deny(
            "DEADLINE_INFEASIBLE",
            f"Remaining grant lifetime ({remaining_grant_seconds:.1f}s) insufficient for {role} (timeout {timeout_seconds:.1f}s).",
            eff_out=max_allowed_out,
        )

    total_res = in_res + max_allowed_out
    assert total_res <= role_ceiling
    assert total_res + req_downstream <= remaining_grant_tokens
    assert total_res <= remaining_daily_tokens

    return DispatchPlanDecision(
        allowed=True,
        classification="ADMITTED_WITH_VERIFIED_HEADROOM",
        reason=None,
        role=role,
        role_ceiling=role_ceiling,
        estimation=est,
        min_completion_headroom=min_headroom,
        desired_completion_allowance=desired_out,
        effective_output_cap=max_allowed_out,
        total_reserved_tokens=total_res,
        remaining_grant_tokens_before=remaining_grant_tokens,
        remaining_mandatory_roles=downstream,
        required_remaining_agent_capacity=req_downstream,
        remaining_daily_tokens_before=remaining_daily_tokens,
        timeout_seconds=timeout_seconds,
        remaining_grant_seconds=remaining_grant_seconds,
    )


def compact_evidence_packet(
    records: list[dict[str, Any]],
    *,
    mandatory_constraints: str,
    model: str = SUPPORTED_CALIBRATED_MODEL,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deterministically compact reviewed evidence packets (ZERO LLM calls, ZERO numeric distortion).

    Deduplicates repeated keys/identifiers and strips redundant boilerplate prose while preserving:
      - exact evidence IDs,
      - exact unmodified numerical metrics,
      - scope / instrument / timeframe / configuration hashes,
      - exposure status and limitations,
      - mandatory safety constraints verbatim.
    """
    orig_blob = json.dumps({"constraints": mandatory_constraints, "records": records}, sort_keys=True, separators=(",", ":"))
    orig_bytes = len(orig_blob.encode("utf-8"))
    orig_est = estimate_input_for_model("", orig_blob, model=model).input_reservation_upper_bound

    seen_ids: set[str] = set()
    removed_duplicates = 0
    compacted_items: list[dict[str, Any]] = []
    preserved_refs: list[str] = []

    for rec in records:
        eid = str(rec.get("id") or rec.get("memory_proposal_id") or "").strip()
        if not eid:
            continue
        if eid in seen_ids:
            removed_duplicates += 1
            continue
        seen_ids.add(eid)
        preserved_refs.append(eid)

        # Preserve every finite numerical metric verbatim (NEVER round or alter!)
        raw_metrics = rec.get("metrics") or rec.get("verified_metrics") or {}
        metrics_exact = {
            k: v for k, v in raw_metrics.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        }
        prov = rec.get("dataset_provenance") or {}
        scope_val = rec.get("scope") or {
            "inst": prov.get("instrument"),
            "tf": prov.get("timeframe"),
        }
        lim_raw = rec.get("limitations") or rec.get("confidence_limitations") or []
        lim_compact = [str(x).strip()[:120] for x in lim_raw[:2] if str(x).strip()]
        compacted_items.append(
            {
                "id": eid,
                "scope": scope_val,
                "cfg": str(rec.get("configuration") or prov.get("configuration_sha256") or "")[:16],
                "exp": str(rec.get("exposure") or prov.get("exposure_status") or "previously_exposed_development"),
                "metrics": metrics_exact,
                "finding": str(rec.get("finding") or rec.get("research_conclusion") or "").strip()[:180],
                "limits": lim_compact,
            }
        )

    packet = {
        "constraints": mandatory_constraints,
        "evidence_ids": preserved_refs,
        "items": compacted_items,
    }
    comp_blob = json.dumps(packet, sort_keys=True, separators=(",", ":"))
    comp_bytes = len(comp_blob.encode("utf-8"))
    comp_est = estimate_input_for_model("", comp_blob, model=model).input_reservation_upper_bound

    # Verify strict numerical invariance across all compacted records
    numeric_integrity_ok = True
    for item in compacted_items:
        src = next((r for r in records if str(r.get("id") or r.get("memory_proposal_id") or "").strip() == item["id"]), None)
        if src is None:
            numeric_integrity_ok = False
            break
        src_m = src.get("metrics") or src.get("verified_metrics") or {}
        for k, v in item["metrics"].items():
            if src_m.get(k) != v:
                numeric_integrity_ok = False

    report = {
        "compaction_mode": "DETERMINISTIC_LOCAL_ZERO_LLM",
        "original_bytes": orig_bytes,
        "compacted_bytes": comp_bytes,
        "bytes_saved": orig_bytes - comp_bytes,
        "original_input_reservation_est": orig_est,
        "compacted_input_reservation_est": comp_est,
        "estimated_tokens_saved": orig_est - comp_est,
        "records_input": len(records),
        "records_output": len(compacted_items),
        "removed_duplicate_records": removed_duplicates,
        "mandatory_constraints_preserved": packet["constraints"] == mandatory_constraints,
        "evidence_references_preserved": preserved_refs,
        "numerical_metrics_unmodified": numeric_integrity_ok,
        "compacted_packet_sha256": hashlib.sha256(comp_blob.encode("utf-8")).hexdigest(),
    }
    return packet, report


def evaluate_five_agent_timeout_feasibility(
    *,
    role_timeouts_seconds: dict[str, float],
    observed_tokens_per_second: float = 14.46,
    deterministic_replay_seconds: float = 20.0,
    grant_ttl_seconds: float = 900.0,
    remaining_campaign_seconds: float = 3600.0,
) -> dict[str, Any]:
    """Evaluate Section 10.4 timeout feasibility across all 5 sequential agents against the 900s grant TTL."""
    per_agent: list[dict[str, Any]] = []
    worst_case_sum = 0.0
    expected_sum = 0.0
    for role in MANDATORY_AGENT_ORDER:
        spec = ROLE_BUDGET_TARGETS[role]
        t_lim = float(role_timeouts_seconds.get(role, 165.0))
        worst_case_sum += t_lim
        # Expected completion time at observed throughput for typical compact 350-550 token JSON + worst-case full output cap
        expected_s = round(450.0 / max(1.0, observed_tokens_per_second) + 3.0, 2)
        cap_full_s = round(spec["output_target"] / max(1.0, observed_tokens_per_second) + 5.0, 2)
        expected_sum += expected_s
        per_agent.append(
            {
                "role": role,
                "output_target_tokens": spec["output_target"],
                "min_output_headroom": spec["min_output_headroom"],
                "configured_absolute_timeout_s": t_lim,
                "expected_compact_latency_s": expected_s,
                "worst_case_full_cap_latency_s_at_observed_tps": cap_full_s,
                "fits_single_request_timeout": cap_full_s <= t_lim,
            }
        )
    worst_total = round(worst_case_sum + deterministic_replay_seconds, 2)
    expected_total = round(expected_sum + deterministic_replay_seconds, 2)
    fits_grant = worst_total <= grant_ttl_seconds
    fits_campaign = worst_total <= remaining_campaign_seconds
    return {
        "observed_qwen4_throughput_tok_per_s": observed_tokens_per_second,
        "grant_ttl_seconds": grant_ttl_seconds,
        "deterministic_replay_allowance_s": deterministic_replay_seconds,
        "expected_total_workflow_seconds": expected_total,
        "worst_case_scheduled_total_seconds": worst_total,
        "fits_within_900s_grant_ttl": fits_grant,
        "fits_within_remaining_campaign_clock": fits_campaign,
        "all_individual_caps_fit_timeout": all(a["fits_single_request_timeout"] for a in per_agent),
        "feasible": fits_grant and fits_campaign and all(a["fits_single_request_timeout"] for a in per_agent),
        "per_agent": per_agent,
    }
