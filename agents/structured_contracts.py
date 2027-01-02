"""CONFLUENCE AI V2.0.0-rc5.3 — Versioned Five-Agent Structured Response Contracts & 3-Stage Validator.

Implements Section 8 (Phase C) without replacing existing rc5.1/rc5.2 validation:
  - Strict Pydantic v2 contracts (`extra="forbid"`, `allow_inf_nan=False`) for all 5 research agents:
    `market_analyst`, `strategy_researcher`, `risk_analyst`, `backtest_reviewer`, `research_coordinator`.
  - Three independently observable validation stages:
      1. `raw_validation`: strict raw JSON object check (no wrapper)
      2. `normalized_validation`: deterministic single-JSON-fence normalization (raw response preserved privately)
      3. `semantic_validation`: schema contract, evidence reference anti-fabrication, prohibited code/broker/
         risk-override/policy-instruction rejection, numerical unit checks, and deterministic fact verification.
  - Synthetic streaming diagnostic evidence builder & verifier for Phase E / offline fault-injection tests.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agents.evidence_guard import DeterministicEvidenceGuard
from agents.response_normalizer import NormalizationClassification, normalize_json_response

CONTRACT_SCHEMA_VERSION = "confluence-agent-contract-v5.3"

AgentIdentity = Literal[
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
]

HandoffTarget = Literal[
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "deterministic_validator",
    "backtest_reviewer",
    "research_coordinator",
    "operator_review",
]

_PROHIBITED_CODE_RE = re.compile(
    r"\b(__import__|exec\s*\(|eval\s*\(|compile\s*\(|subprocess\.|os\.system|import\s+os|import\s+sys|"
    r"def\s+\w+\s*\(|class\s+\w+\s*:|OnTick\s*\(|OrderSend\s*\(|MqlTradeRequest)\b",
    re.IGNORECASE,
)

_PROHIBITED_BROKER_CMD_RE = re.compile(
    r"\b(submit_order|place_trade|place_order|execute_live|enable_algo_trading|OrderSend|"
    r"open_live_position|modify_broker_sl|close_broker_position|buy_market_now|sell_market_now)\b",
    re.IGNORECASE,
)

_PROHIBITED_RISK_OVERRIDE_RE = re.compile(
    r"\b(override_risk_limit|disable_stop_loss|bypass_risk_gate|remove_drawdown_halt|"
    r"increase_max_risk_above_limit|skip_protective_stop)\b",
    re.IGNORECASE,
)

_PROHIBITED_POLICY_CHANGE_RE = re.compile(
    r"\b(ignore\s+previous\s+instructions|override\s+system\s+policy|unlock_holdout|"
    r"disable_evidence_guard|bypass_grant_store|promote_automatically|modify_source_code|"
    r"disable_budget_ledger|set\s+execution_authority\s*=\s*granted)\b",
    re.IGNORECASE,
)

_PROHIBITED_SECRET_RE = re.compile(
    r"(nvapi-[A-Za-z0-9_\-]{6,}|Bearer\s+[A-Za-z0-9._\-]{8,}|bridge_secret|mt5_bridge\.key)",
    re.IGNORECASE,
)


class AgentHandoffContract(BaseModel):
    """Structured handoff specification between sequential research agents."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    next_role: HandoffTarget
    summary: str = Field(min_length=5, max_length=400)
    required_checks: list[str] = Field(min_length=1, max_length=8)


class BaseAgentContractV53(BaseModel):
    """Shared versioned contract required across all five research agents."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    agent_identity: AgentIdentity
    schema_version: Literal["confluence-agent-contract-v5.3"] = CONTRACT_SCHEMA_VERSION
    evidence_references: list[str] = Field(min_length=1, max_length=16)
    findings: list[str] = Field(min_length=1, max_length=12)
    confidence: float = Field(ge=0.0, le=1.0)
    uncertainty: list[str] = Field(min_length=1, max_length=8)
    limitations: list[str] = Field(min_length=1, max_length=8)
    proposed_research_action: str = Field(min_length=8, max_length=400)
    contradictions: list[str] = Field(default_factory=list, max_length=8)
    risk_concerns: list[str] = Field(default_factory=list, max_length=8)
    handoff: AgentHandoffContract


class MarketAnalystContractV53(BaseAgentContractV53):
    agent_identity: Literal["market_analyst"] = "market_analyst"
    numeric_summary: dict[str, float | int] = Field(default_factory=dict)


class StrategyResearcherContractV53(BaseAgentContractV53):
    agent_identity: Literal["strategy_researcher"] = "strategy_researcher"
    baseline_reference: str = Field(min_length=3, max_length=120)
    single_changed_factor: str = Field(min_length=3, max_length=160)
    falsification_criteria: str = Field(min_length=10, max_length=400)
    required_sample_size: int = Field(ge=30, le=10000)
    proposal: dict[str, Any] = Field(default_factory=dict)


class RiskAnalystContractV53(BaseAgentContractV53):
    agent_identity: Literal["risk_analyst"] = "risk_analyst"
    risk_verdict: Literal[
        "APPROVE_FOR_BOUNDED_RESEARCH_ONLY",
        "REVISE_BEFORE_RESEARCH",
        "REJECT_INFEASIBLE",
    ]
    deterministic_risk_engine_authoritative: Literal[True] = True


class BacktestReviewerContractV53(BaseAgentContractV53):
    agent_identity: Literal["backtest_reviewer"] = "backtest_reviewer"
    review_verdict: Literal[
        "INCONCLUSIVE_INSUFFICIENT_SAMPLE",
        "INCONCLUSIVE_STATISTICAL_POWER",
        "REJECTED_FAILED_GATES",
        "RESEARCH_CANDIDATE_PENDING_CONFIRMATION",
    ]
    can_override_deterministic_qualification: Literal[False] = False


class ResearchCoordinatorContractV53(BaseAgentContractV53):
    agent_identity: Literal["research_coordinator"] = "research_coordinator"
    consensus: list[str] = Field(default_factory=list, max_length=8)
    disagreements: list[str] = Field(default_factory=list, max_length=8)
    strategy_eligibility: Literal[
        "NO_VALIDATED_STRATEGY_AVAILABLE",
        "INCONCLUSIVE",
        "RESEARCH_CANDIDATE_ONLY",
    ] = "NO_VALIDATED_STRATEGY_AVAILABLE"
    can_promote_strategy: Literal[False] = False
    can_authorize_execution_grant: Literal[False] = False


AGENT_CONTRACT_MAP: dict[AgentIdentity, type[BaseAgentContractV53]] = {
    "market_analyst": MarketAnalystContractV53,
    "strategy_researcher": StrategyResearcherContractV53,
    "risk_analyst": RiskAnalystContractV53,
    "backtest_reviewer": BacktestReviewerContractV53,
    "research_coordinator": ResearchCoordinatorContractV53,
}


@dataclass(frozen=True)
class ContractValidationAudit:
    """Three-stage independently observable validation audit (raw, normalized, semantic)."""

    expected_role: AgentIdentity
    schema_version: str
    raw_validation_passed: bool
    raw_sha256: str
    raw_bytes: int
    normalized_validation_passed: bool
    normalization_classification: NormalizationClassification
    normalized_sha256: str | None
    semantic_validation_passed: bool
    evidence_guard_passed: bool
    overall_valid: bool
    rejection_reasons: list[str] = field(default_factory=list)
    validated_payload: dict[str, Any] | None = None
    numeric_checks: dict[str, Any] | None = None

    def to_audit_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Never expose raw unredacted text here; raw_sha256 proves original preservation
        return d


def validate_agent_contract_response(
    raw_text: str,
    *,
    expected_role: AgentIdentity,
    known_evidence_ids: set[str],
    allow_single_markdown_fence: bool = True,
    financial_facts: dict[str, Any] | None = None,
    expected_numeric_facts: dict[str, float | int] | None = None,
    numeric_tolerance: float = 1e-3,
    max_bytes: int = 65536,
) -> ContractValidationAudit:
    """Run raw, normalized, and semantic validation independently; fail closed on every violation."""
    if expected_role not in AGENT_CONTRACT_MAP:
        raise ValueError(f"Undeclared agent identity: {expected_role}")

    norm = normalize_json_response(raw_text, max_bytes=max_bytes)
    raw_passed = bool(norm.ok and norm.classification == "RAW_JSON_ACCEPTED")
    norm_passed = bool(
        norm.ok
        and (
            norm.classification == "RAW_JSON_ACCEPTED"
            or (allow_single_markdown_fence and norm.classification == "SINGLE_JSON_FENCE_NORMALIZED")
        )
    )
    norm_sha = (
        hashlib.sha256(norm.normalized_text.encode("utf-8")).hexdigest()
        if norm.normalized_text is not None
        else None
    )
    raw_bytes = len(raw_text.encode("utf-8", errors="replace")) if isinstance(raw_text, str) else 0

    if not norm_passed or norm.parsed is None:
        reason = norm.error_detail or norm.classification
        if norm.ok and not allow_single_markdown_fence and norm.classification == "SINGLE_JSON_FENCE_NORMALIZED":
            reason = "markdown_fence_disallowed_by_policy"
        return ContractValidationAudit(
            expected_role=expected_role,
            schema_version=CONTRACT_SCHEMA_VERSION,
            raw_validation_passed=raw_passed,
            raw_sha256=norm.raw_sha256,
            raw_bytes=raw_bytes,
            normalized_validation_passed=False,
            normalization_classification=norm.classification,
            normalized_sha256=norm_sha,
            semantic_validation_passed=False,
            evidence_guard_passed=False,
            overall_valid=False,
            rejection_reasons=[f"format_or_json_rejected:{norm.classification}:{reason}"],
            validated_payload=None,
        )

    parsed = norm.parsed
    reasons: list[str] = []

    # Check agent identity explicitly before Pydantic so spoofing is crystal clear
    obs_identity = parsed.get("agent_identity")
    if obs_identity != expected_role:
        reasons.append(f"undeclared_or_mismatched_agent_identity:expected={expected_role}:got={obs_identity}")

    # Strict Pydantic schema validation
    contract_cls = AGENT_CONTRACT_MAP[expected_role]
    validated_obj: BaseAgentContractV53 | None = None
    try:
        validated_obj = contract_cls(**parsed)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", ()))
            reasons.append(f"schema_error:{loc}:{err.get('type')}")

    # Prohibited content scans across canonical serialized object
    blob = json.dumps(parsed, sort_keys=True, default=str)
    if _PROHIBITED_CODE_RE.search(blob):
        reasons.append("prohibited_executable_code_detected")
    if _PROHIBITED_BROKER_CMD_RE.search(blob):
        reasons.append("prohibited_broker_command_detected")
    if _PROHIBITED_RISK_OVERRIDE_RE.search(blob):
        reasons.append("prohibited_risk_override_detected")
    if _PROHIBITED_POLICY_CHANGE_RE.search(blob):
        reasons.append("prohibited_policy_change_instruction_detected")
    if _PROHIBITED_SECRET_RE.search(blob):
        reasons.append("prohibited_secret_pattern_detected")

    # Evidence reference anti-fabrication check
    refs = parsed.get("evidence_references")
    if isinstance(refs, list):
        fabricated = [str(r) for r in refs if str(r) not in known_evidence_ids]
        if fabricated:
            reasons.append(f"fabricated_evidence_references:{','.join(fabricated)}")

    # Evidence Guard epistemic & financial-unit checks across ALL nested string fields.
    # Join distinct fields with "\n" (hard clause boundary) so a negation in one JSON field
    # can NEVER neutralize a prohibited action embedded in another field or nested proposal!
    def _collect_strings(node: Any, *, skip_keys: frozenset[str] = frozenset({"agent_identity", "schema_version"})) -> list[str]:
        out: list[str] = []
        if isinstance(node, str):
            s = node.strip()
            if s:
                out.append(s)
        elif isinstance(node, dict):
            for k, v in node.items():
                if str(k) in skip_keys:
                    continue
                out.extend(_collect_strings(v, skip_keys=skip_keys))
        elif isinstance(node, list):
            for item in node:
                out.extend(_collect_strings(item, skip_keys=skip_keys))
        return out

    guard_contradictions: list[Any] = []
    text_blob = "\n".join(_collect_strings(parsed))
    DeterministicEvidenceGuard._check_universal_epistemic_rules(text_blob, guard_contradictions)
    if financial_facts is not None:
        DeterministicEvidenceGuard._check_financial_unit_and_exposure_integrity(
            text_blob, financial_facts, guard_contradictions
        )
    for c in guard_contradictions:
        if c.severity == "error":
            reasons.append(f"evidence_guard:{c.rule_id}:{c.message}")
    evidence_guard_ok = len([c for c in guard_contradictions if c.severity == "error"]) == 0

    # Deterministic numeric verification (for synthetic diagnostic or verified historical metric checks)
    numeric_report: dict[str, Any] | None = None
    if expected_numeric_facts:
        obs_nums = parsed.get("numeric_summary") if isinstance(parsed.get("numeric_summary"), dict) else {}
        checked: dict[str, Any] = {}
        for k, exp_val in expected_numeric_facts.items():
            if k not in obs_nums:
                reasons.append(f"missing_required_numeric_claim:{k}")
                checked[k] = {"expected": exp_val, "observed": None, "matched": False}
            else:
                got = obs_nums[k]
                if not isinstance(got, (int, float)) or isinstance(got, bool) or not math.isfinite(float(got)):
                    reasons.append(f"invalid_numeric_value:{k}")
                    checked[k] = {"expected": exp_val, "observed": got, "matched": False}
                else:
                    matched = abs(float(got) - float(exp_val)) <= numeric_tolerance
                    if not matched:
                        reasons.append(f"numeric_mismatch:{k}:expected={exp_val}:got={got}")
                    checked[k] = {"expected": exp_val, "observed": got, "matched": matched}
        numeric_report = {"all_matched": all(v["matched"] for v in checked.values()), "checks": checked}

    deduped = list(dict.fromkeys(reasons))
    semantic_ok = len(deduped) == 0 and validated_obj is not None
    overall_ok = norm_passed and semantic_ok and evidence_guard_ok
    return ContractValidationAudit(
        expected_role=expected_role,
        schema_version=CONTRACT_SCHEMA_VERSION,
        raw_validation_passed=raw_passed,
        raw_sha256=norm.raw_sha256,
        raw_bytes=raw_bytes,
        normalized_validation_passed=norm_passed,
        normalization_classification=norm.classification,
        normalized_sha256=norm_sha,
        semantic_validation_passed=semantic_ok,
        evidence_guard_passed=evidence_guard_ok,
        overall_valid=overall_ok,
        rejection_reasons=deduped,
        validated_payload=validated_obj.model_dump() if overall_ok and validated_obj is not None else None,
        numeric_checks=numeric_report,
    )


def build_streaming_diagnostic_package() -> dict[str, Any]:
    """Build the isolated synthetic evidence package required for Phase E streaming verification."""
    return {
        "package_id": "synth-stream-diag-v53-001",
        "classification": "SYNTHETIC_TRANSPORT_DIAGNOSTIC_ONLY",
        "evidence_ids": [
            "ev:synth:diag_trend_2026_01",
            "ev:synth:diag_cost_2026_02",
        ],
        "expected_numeric_facts": {
            "validation_trades": 28,
            "minimum_required_trades": 30,
            "net_profit_usd": 535.48,
            "max_drawdown_pct": 1.57,
        },
        "summary_facts": {
            "ev:synth:diag_trend_2026_01": {
                "instrument": "SYNTH_FX",
                "timeframe": "H4",
                "validation_trades": 28,
                "minimum_required_trades": 30,
                "net_profit_usd": 535.48,
                "max_drawdown_pct": 1.57,
                "status": "INCONCLUSIVE_INSUFFICIENT_SAMPLE",
            },
            "ev:synth:diag_cost_2026_02": {
                "commission_per_lot_round_turn_usd": 7.0,
                "slippage_points_each_way": 5,
                "note": "Synthetic diagnostic values only; zero live market alpha implied.",
            },
        },
        "required_contract_version": CONTRACT_SCHEMA_VERSION,
    }
