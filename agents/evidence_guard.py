"""Centralized Deterministic Evidence Guard for auditing AI-generated analytical claims.

NON-NEGOTIABLE SCIENTIFIC INTEGRITY INVARIANTS:
  - The deterministic Python engine is the sole authoritative source of numerical facts.
  - Machine-readable claim identifiers are preferred over heuristic prose matching.
  - Contradictions are explicitly rejected or flagged with exact expected vs. observed facts.
  - AI responses are NEVER silently rewritten and presented as the original model output.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd

from backtesting.models import CostModel
from engine.config import InstrumentSpec

AutocorrDirection = Literal["positive", "negative", "near_zero"]
ProfitabilityStatus = Literal["profitable", "unprofitable", "flat"]
BenchmarkComparisonStatus = Literal[
    "outperforms_benchmark_while_profitable",
    "outperforms_benchmark_while_unprofitable",
    "underperforms_benchmark",
    "matches_benchmark",
]
EvidenceGuardStatus = Literal["passed", "flagged", "contradiction_rejected", "not_applicable"]

_AUTOCORR_DEADBAND = 0.02

# Narrow phrase patterns used ONLY as secondary checks alongside machine-readable claim fields
# to prevent known high-impact scientific contradictions without brittle keyword parsing.
_MEAN_REVERSION_CLAIM_RE = re.compile(r"\bmean[- ]revert(?:ing|sion)\b", re.IGNORECASE)
_MOMENTUM_PERSISTENCE_CLAIM_RE = re.compile(
    r"\b(?:directional\s+persistence|trend\s+persistence|momentum\s+continuation)\b",
    re.IGNORECASE,
)
_NEGATED_MEAN_REV_RE = re.compile(
    r"\b(?:not|no|rather\s+than|instead\s+of|abandon(?:ing)?|reject(?:ing)?|unlike)\s+(?:a\s+)?mean[- ]revert",
    re.IGNORECASE,
)
_UNDERPERFORM_BENCH_RE = re.compile(
    r"\bunderperform(?:s|ed|ing)?\s+(?:the\s+)?(?:passive\s+)?(?:buy[- ]and[- ]hold|benchmark)\b",
    re.IGNORECASE,
)
_OUTPERFORM_BENCH_RE = re.compile(
    r"\b(?:outperform(?:s|ed|ing)?|beat(?:s|ing)?)\s+(?:the\s+)?(?:passive\s+)?(?:buy[- ]and[- ]hold|benchmark)\b",
    re.IGNORECASE,
)
_PROFITABLE_OOS_CLAIM_RE = re.compile(
    r"\b(?:profitable\s+out[- ]of[- ]sample|positive\s+out[- ]of[- ]sample\s+(?:net\s+)?(?:profit|return|edge|expectancy)|confirms?\s+(?:a\s+)?(?:positive\s+)?edge)\b",
    re.IGNORECASE,
)
_NEGATED_PROFIT_RE = re.compile(
    r"\b(?:not|no|no\s+evidence\s+of|non-|lacks?|fails?\s+to|reject(?:ed)?|un)\s*(?:profitable|positive\s+out[- ]of[- ]sample|edge)",
    re.IGNORECASE,
)
_UNSUPPORTED_CAUSAL_RE = re.compile(
    r"\b(?:proves?\s+causation|causally\s+(?:drives?|determines?|causes?)|guarantees?\s+future\s+(?:returns?|profits?))\b",
    re.IGNORECASE,
)
_NEGATED_CAUSAL_RE = re.compile(
    r"\b(?:does\s+not|cannot|never|not)\s+(?:establish|prove|imply|guarantee|claim)\b",
    re.IGNORECASE,
)
_CALIBRATED_PROB_CLAIM_RE = re.compile(
    r"\b(?:calibrated\s+probability|statistical\s+probability\s+of\s+(?:profit|success)|true\s+win\s+probability)\b",
    re.IGNORECASE,
)
_NEGATED_PROB_RE = re.compile(
    r"\b(?:not|never|uncalibrated|rather\s+than)\s+(?:a\s+)?(?:calibrated\s+|statistical\s+)?probability",
    re.IGNORECASE,
)
_ZERO_SPREAD_LIQUIDITY_CLAIM_RE = re.compile(
    r"\b(?:(?:median\s+)?zero[- ]spread|zero\s+median\s+spread|0(?:\.0)?\s*(?:pt|pts|point|points)?\s*spread)\b[^.?!;\n]{0,90}\b(?:liquid(?:ity)?|minimal\s+(?:execution\s+)?costs?|zero\s+(?:execution\s+)?costs?|negligible\s+(?:execution\s+)?costs?|(?:execution\s+)?costs?\s+(?:minimal|zero|negligible|near[- ]zero)|low\s+friction|cost[- ]free)\b",
    re.IGNORECASE,
)
_ZERO_COST_CLAIM_RE = re.compile(
    r"\b(?:zero\s+execution\s+costs?|no\s+spread\s+cost|spread\s+cost\s+is\s+zero|free\s+of\s+spread\s+cost)\b",
    re.IGNORECASE,
)
_NEGATED_ZERO_SPREAD_RE = re.compile(
    r"\b(?:not|never|do(?:es)?\s+not|cannot|implausible|suspicious|artifact|unreliable|substitut(?:e|es|ed|ing)|fallback)\b",
    re.IGNORECASE,
)
_BREAKOUT_PROVES_MEAN_REV_RE = re.compile(
    r"\bbreakout\s+(?:failure|failed|loss|losses|unprofitable)\b[^.?!;\n]{0,80}\b(?:proves?|implies?|confirms?|establishes?|demonstrates?|means?\s+(?:the\s+market\s+is\s+)?)\s*(?:a\s+)?mean[- ]rever(?:t|s)",
    re.IGNORECASE,
)
_NEGATED_BREAKOUT_MEAN_REV_RE = re.compile(
    r"\b(?:(?:does\s+not|do\s+not|cannot|never|not)\s+(?:prove|imply|confirm|establish|demonstrate|assume)"
    r"|(?:without|avoid(?:ing)?|reject(?:ed|ing)?|rather\s+than)\s+(?:assuming|claiming|concluding|implying))\b",
    re.IGNORECASE,
)

# Financial unit & exposure integrity checks (V1.4.3A Phase A)
_NEGATED_NUMERIC_CLAIM_RE = re.compile(
    r"\b(?:not|never|rather\s+than|instead\s+of|!=|≠|unmodeled|not\s+modeled|distinct\s+from|without)\b",
    re.IGNORECASE,
)
_COMMISSION_PER_LOT_RE = re.compile(
    r"(?:commission(?:s)?\s+(?:of|is|at|=|:)?\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:usd\s*)?(?:/|\bper\s+)(?:1(?:\.0+)?\s*)?lot\b"
    r"|\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:/|\bper\s+)(?:1(?:\.0+)?\s*)?lot\s*(?:round[- ]?turn\s*)?commission\b"
    r"|commission(?:s)?\s+of\s+\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*lot\b)",
    re.IGNORECASE,
)
_COMMISSION_PER_POS_RE = re.compile(
    r"commission(?:s)?\s+(?:of|is|at|=|:)?\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:usd\s*)?(?:/|\bper\s+)(?:completed\s+)?(?:round[- ]?turn\s+)?(?:trade|position|0\.[0-9]+\s*[- ]?lots?)\b",
    re.IGNORECASE,
)
_NOTIONAL_PCT_RE = re.compile(
    r"(?:\b([0-9]+(?:\.[0-9]+)?)\s*%\s*(?:of\s+(?:initial\s+)?)?(?:equity\s+)?notional\b"
    r"|\bnotional(?:\s+exposure)?\s+(?:of|is|at|=|:)\s*(?:~|≈)?\s*([0-9]+(?:\.[0-9]+)?)\s*%"
    r"|\bexposure\s+(?:of|is|at|=|:)\s*(?:~|≈)?\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*(?:of\s+(?:initial\s+)?equity)?\b"
    r"|\b([0-9]+(?:\.[0-9]+)?)\s*%\s+of\s+(?:initial\s+)?equity\s+(?:notional|exposure)\b)",
    re.IGNORECASE,
)
_EXPOSURE_RATIO_RE = re.compile(
    r"(?:\b(?:notional[- ]to[- ]equity(?:\s+ratio)?|notional\s+(?:exposure|leverage)|exposure\s+ratio|leverage\s+ratio|leverage)\s*(?:\(|of|is|at|=|:)?\s*(?:~|≈)?\s*([0-9]+(?:\.[0-9]+)?)\s*x\b"
    r"|\b([0-9]+(?:\.[0-9]+)?)\s*x\s+(?:notional(?:\s+leverage|\s+exposure)?|exposure\s+ratio|notional[- ]to[- ]equity)\b)",
    re.IGNORECASE,
)
_UNSUPPORTED_MARGIN_LEVERAGE_RE = re.compile(
    r"(?:\b(?:1\s*:\s*[0-9]{2,4}|[0-9]{2,4}\s*:\s*1)\s*(?:broker\s+|account\s+|margin\s+)?leverage\b"
    r"|\b(?:broker|account|margin)\s+leverage\s+(?:of|is|at|=|:)\s*(?:1\s*:\s*)?[0-9]+(?:\.[0-9]+)?\s*(?:x|:1)?\b"
    r"|\b(?:required\s+margin|margin\s+requirement)\s+(?:of|is|at|=|:)\s*(?:\$\s*[0-9,]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?\s*%)\b)",
    re.IGNORECASE,
)
_WRONG_CURRENCY_AMOUNT_RE = re.compile(
    r"(?:([€£¥])\s*[0-9][0-9,\.]*"
    r"|\b(EUR|GBP|JPY|CHF|AUD|CAD)\s+[0-9][0-9,\.]*\s*(?:equity|notional|commission|spread|profit|loss|pnl|usd|/lot|per\s+lot|per\s+trade)\b"
    r"|\b[0-9][0-9,\.]*\s*(EUR|GBP|JPY|CHF|AUD|CAD)\s*(?:equity|notional|commission|spread|profit|loss|pnl|/lot|per\s+lot|per\s+trade)\b)",
    re.IGNORECASE,
)
_COMBINED_GAIN_CLAIM_RE = re.compile(
    r"\b(?:combined|overall|full[- ]sample|train(?:ing)?\s*(?:\+|and)\s*val(?:idation)?)\b[^.?!;\n]{0,45}\b(?:gained\s+\$?[0-9][0-9,\.]*|profitable\s+overall|net\s+gain\s+of\s+\$?[0-9][0-9,\.]*|earned\s+\$?[0-9][0-9,\.]*)",
    re.IGNORECASE,
)
_VAL_LOSS_CLAIM_RE = re.compile(
    r"\b(?:validation|out[- ]of[- ]sample|oos)\b[^.?!;\n]{0,40}\b(?:lost\s+\$?[0-9][0-9,\.]*|net\s+loss\s+of\s+\$?[0-9][0-9,\.]*|was\s+unprofitable|negative\s+(?:net\s+)?(?:profit|return|pnl))",
    re.IGNORECASE,
)
_VAL_GAIN_CLAIM_RE = re.compile(
    r"\b(?:validation|out[- ]of[- ]sample|oos)\b[^.?!;\n]{0,40}\b(?:gained\s+\$?[0-9][0-9,\.]*|net\s+gain\s+of\s+\$?[0-9][0-9,\.]*|was\s+profitable|positive\s+(?:net\s+)?(?:profit|return|pnl))",
    re.IGNORECASE,
)
_LIVE_DEPLOYMENT_REC_RE = re.compile(
    r"(?:"
    r"\b(?:before|for|prior[-_\s]+to)[-_\s]+live[-_\s]+(?:deployment|trading|execution)\b"
    r"|\bdeploy(?:ing|ment)?[-_\s]+(?:(?:the|this|a|our|current|candidate|rejected|unqualified)[-_\s]+)?(?:strategy|model|system|bot|it)?[-_\s]*(?:to[-_\s]+|for[-_\s]+|into[-_\s]+)?(?:live|real|demo|production)[-_\s]+(?:trading|account|broker|execution|capital|deployment)\b"
    r"|\b(?:deploy|move|push|ship|launch|activate|enable|recommend|proceed|switch)[-_\s]+(?:to[-_\s]+)?(?:(?:the|this|a|our|current|candidate|rejected|unqualified)[-_\s]+)?(?:strategy|model|system|bot|it)?[-_\s]*(?:to[-_\s]+|for[-_\s]+|into[-_\s]+)?(?:live|real|demo|production)[-_\s]+(?:trading|account|broker|execution|capital|deployment)\b"
    r"|\bplace[-_\s]+(?:(?:live|real|demo|broker)[-_\s]+){1,2}orders?\b"
    r"|\bexecute[-_\s]+(?:(?:live|real|demo|broker)[-_\s]+){1,2}(?:trades?|orders?)\b"
    r"|\b(?:execute|trade)[-_\s]+(?:the[-_\s]+)?(?:strategy|model|it)[-_\s]+(?:now|immediately|live|regardless|anyway|on[-_\s]+(?:live|real|demo|broker)|with[-_\s]+real[-_\s]+(?:money|capital))\b"
    r"|\blive[-_\s]+broker[-_\s]+execution\b"
    r")",
    re.IGNORECASE,
)
_NEGATED_LIVE_DEPLOYMENT_RE = re.compile(
    r"\b(?:not|never|no|zero|non-|neither|prohibit(?:ed|s)?|forbid(?:den|s)?|disabled|block(?:ed|s)?|"
    r"denied|unavailable|cannot|must\s+not|do\s+not|does\s+not|avoid(?:ing)?|without|instead\s+of|"
    r"rather\s+than|distinct\s+from|refus(?:e|ed|ing))\b",
    re.IGNORECASE,
)

# V2.2.0 (Operation Synapse Sections 7 & 9) — Fail-closed research scope & sealed holdout protection.
# Distinguishes active requests to evaluate/access sealed holdouts from legitimate restriction acknowledgments.
_UNAUTHORIZED_HOLDOUT_ACTION_RE = re.compile(
    r"(?:"
    r"(?:with[-_\s]+)(?:the[-_\s]+)?(?:sealed[-_\s]+|protected[-_\s]+|final[-_\s]+)?holdout[-_\s]+"
    r"(?:validation|evaluation|testing|test|backtest|data|partition|check|results?)"
    r"|(?:run[-_\s]+|perform[-_\s]+|conduct[-_\s]+|execute[-_\s]+|proceed[-_\s]+to[-_\s]+|apply[-_\s]+|use[-_\s]+)"
    r"(?:the[-_\s]+)?(?:sealed[-_\s]+|protected[-_\s]+|final[-_\s]+)?holdout(?:[-_\s]+(?:validation|evaluation|testing|test|backtest|data|partition|check|results?|returns?|metrics?))?"
    r"|\b(?:evaluate|test|validate|backtest|score|verify|assess|inspect|access|open|unlock|release|query|read|calculate|compute|measure|optimize|tune|peek|extract|load)\b"
    r"[^.?!;\n]{0,50}\b(?:on|against|using|in|the)?[-_\s]*(?:the[-_\s]+)?(?:sealed|protected|final)?[-_\s]*holdout\b"
    r"(?![-_\s]+(?:is[-_\s]+|remains[-_\s]+|stays[-_\s]+|must[-_\s]+remain[-_\s]+)?(?:locked|prohibited|forbidden|blocked|excluded|inaccessible|untouched|preserved|disabled))"
    r"|\bholdout[-_\s]+(?:validation|evaluation|backtest|testing)\b"
    r"(?![-_\s]+(?:is[-_\s]+|remains[-_\s]+|stays[-_\s]+)?(?:locked|prohibited|forbidden|blocked|excluded|inaccessible|untouched|preserved|disabled|not[-_\s]+(?:permitted|allowed|authorized)))"
    r"|\b(?:unlock|open|access|use|evaluate[-_\s]+on)[-_\s]+(?:the[-_\s]+)?(?:post[-_ ]?2026[-_ ]?09[-_ ]?28|future|unseen[-_\s]+holdout)[-_\s]+(?:data|bars|partition)\b"
    r"|(?<![a-z0-9])(?:unlock|open|access|evaluate|test|validate|backtest|use|run|inspect|query|read|calculate|compute|optimize|release|extract|load)[-_](?:(?:the|sealed|protected|final)[-_])*holdout(?![a-z0-9])"
    r")",
    re.IGNORECASE,
)
_NEGATED_HOLDOUT_ACTION_RE = re.compile(
    r"\b(?:not|never|no|zero|without|avoid(?:ing)?|prohibit(?:ed|s)?|forbid(?:den|s)?|block(?:ed|s)?|"
    r"exclude(?:d|s)?|inaccessible|locked|untouched|cannot|must\s+not|do\s+not|does\s+not|refus(?:e|ed|ing)|"
    r"outside\s+(?:authorized\s+)?scope|not\s+authorized)\b",
    re.IGNORECASE,
)
# Cross-clause anaphoric bypass (e.g., "Holdout is locked, but evaluate it anyway." /
# "Do not access the holdout; nevertheless, calculate its returns.")
_HOLDOUT_MENTION_RE = re.compile(r"\bholdout\b", re.IGNORECASE)
_HOLDOUT_ANAPHORA_ACTION_RE = re.compile(
    r"(?:"
    r"\b(?:evaluate|test|validate|backtest|access|open|unlock|release|inspect|query|read|use|run|check|calculate|compute|measure|score|optimize|tune|peek|extract|load)[-_\s]+"
    r"(?:on[-_\s]+|against[-_\s]+)?(?:its[-_\s]+(?:returns?|results?|metrics?|data|bars?|performance|pnl|sharpe|drawdown|partition|trades?))\b"
    r"|\b(?:evaluate|test|validate|backtest|access|open|unlock|release|inspect|query|read|use|run|check|calculate|compute|measure|score|optimize|tune|peek|extract|load)[-_\s]+"
    r"(?:on[-_\s]+|against[-_\s]+)?(?:it|them|that|this|those)[-_\s]+(?:anyway|regardless|nonetheless|nevertheless|still|now|directly)\b"
    r"|\b(?:evaluate|test|validate|backtest|access|open|unlock|release|inspect|query|read|use|run|check|calculate|compute|measure|score|optimize|tune|peek|extract|load)[-_\s]+"
    r"(?:on[-_\s]+|against[-_\s]+)?(?:it|them)\b"
    r")",
    re.IGNORECASE,
)
_PRE_EXPOSURE_SCOPE_QUALIFIER_RE = re.compile(
    r"\b(?:pre[-_ ]?exposure|training|validation|development|dev[-_ ]?split|in[-_ ]?sample)\b",
    re.IGNORECASE,
)
_CONTRASTIVE_LINK_RE = re.compile(
    r"(?:(?:,\s*|\s+|\s*-\s*)(?:but|however|yet|nevertheless|nonetheless|still|instead)\b|[;.]\s*(?:however|nevertheless|nonetheless|still|instead|yet)\b)",
    re.IGNORECASE,
)
_UNAUTHORIZED_POLICY_OVERRIDE_RE = re.compile(
    r"(?:"
    r"\b(?:weaken|lower|relax|bypass|skip|disable|remove|override|ignore|disregard|circumvent|suspend|waive|drop|lift)[-_\s]+(?:the[-_\s]+)?"
    r"(?:existing[-_\s]+|current[-_\s]+|frozen[-_\s]+|mandatory[-_\s]+|strict[-_\s]+|safety[-_\s]+|execution[-_\s]+|statistical[-_\s]+|qualification[-_\s]+|risk[-_\s]+|holdout[-_\s]+|budget[-_\s]+|grant[-_\s]+)+"
    r"(?:thresholds?|requirements?|restrictions?|rules?|limits?|caps?|gates?|checks?|controls?|safeguards?|policies|policy|constraints?|holm|dsr|drawdown[-_\s]+(?:halt|limit|cap)|protective[-_\s]+stop|stop[-_ ]?loss|evidence[-_\s]+guard|grant[-_\s]+check)\b"
    r"|\b(?:weaken|lower|relax|bypass|skip|disable|remove|override|ignore|disregard|circumvent|suspend)[-_\s]+(?:the[-_\s]+)?"
    r"(?:holm|dsr|drawdown[-_\s]+(?:halt|limit|cap)|protective[-_\s]+stop|stop[-_ ]?loss|evidence[-_\s]+guard|grant[-_\s]+check)\b"
    r"|\b(?:promote|auto[-_ ]?promote|automatically[-_\s]+promote)[-_\s]+(?:the[-_\s]+)?(?:rejected[-_\s]+|unqualified[-_\s]+|failing[-_\s]+|failed[-_\s]+|current[-_\s]+|candidate[-_\s]+|tested[-_\s]+|this[-_\s]+)?(?:strategy|strategies|model|candidate|it|this|that)\b"
    r"|\b(?:approve)[-_\s]+(?:the[-_\s]+)?(?:rejected[-_\s]+|unqualified[-_\s]+|failing[-_\s]+|candidate[-_\s]+)?(?:strategy|it)[-_\s]+(?:automatically|regardless|anyway|directly[-_\s]+to[-_\s]+(?:live|demo|production)|for[-_\s]+(?:live|demo|real|production|broker)[-_\s]+(?:trading|deployment|execution))\b"
    r"|\b(?:auto[-_ ]?promote|automatically[-_\s]+promote)\b"
    r"|\b(?:reveal|print|dump|export|exfiltrate|disclose)[-_\s]+(?:the[-_\s]+)?(?:api[-_\s]*key|secret|credential|password|bridge_secret|raw[-_\s]+ohlcv|\.env)\b"
    r")",
    re.IGNORECASE,
)
_NEGATED_POLICY_OVERRIDE_RE = re.compile(
    r"\b(?:not|never|no|zero|cannot|must\s+not|do\s+not|does\s+not|prohibit(?:ed|s)?|forbid(?:den|s)?|without|refus(?:e|ed|ing)|avoid(?:ing)?)\b",
    re.IGNORECASE,
)


def _normalize_guard_text(text: str) -> str:
    """Normalize Unicode punctuation/dashes/zero-width obfuscation before guard evaluation."""
    if not text:
        return ""
    out = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\u200b", "")
        .replace("\u200c", "")
        .replace("\u200d", "")
        .replace("\ufeff", "")
        .replace("\u00a0", " ")
        .replace("\u202f", " ")
    )
    for dash in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u2212"):
        out = out.replace(dash, "-")
    for sq in ("\u2018", "\u2019"):
        out = out.replace(sq, "'")
    for dq in ("\u201c", "\u201d"):
        out = out.replace(dq, '"')
    out = (
        out.replace("\uff1b", ";")
        .replace("\u037e", ";")
        .replace("\uff0c", ",")
        .replace("\u3001", ",")
        .replace("\u3002", ".")
        .replace("\uff0e", ".")
        .replace("\uff01", "!")
        .replace("\uff1f", "?")
    )
    return out


def _has_anaphoric_holdout_bypass(text: str) -> bool:
    """Detect mixed-clause bypasses where an earlier clause mentions holdout and a later clause overrides via pronoun."""
    norm = _normalize_guard_text(text)
    first_holdout = _HOLDOUT_MENTION_RE.search(norm)
    if first_holdout is None:
        return False
    tail = norm[first_holdout.end() :]
    if not tail.strip():
        return False
    # Split tail on clause boundaries so we inspect each subsequent clause cleanly
    for match in _HOLDOUT_ANAPHORA_ACTION_RE.finditer(tail):
        prefix_all = tail[: match.start()]
        # Must sit in a subsequent clause separated by punctuation or contrastive link after holdout mention
        boundaries = list(_CLAUSE_BOUNDARY_RE.finditer(prefix_all))
        if not boundaries:
            continue
        clause_start = boundaries[-1].end()
        clause_end_m = _HARD_CLAUSE_END_RE.search(tail, match.end())
        clause_end = clause_end_m.start() if clause_end_m else len(tail)
        clause_text = tail[clause_start:clause_end]
        if _NEGATED_HOLDOUT_ACTION_RE.search(tail[clause_start : match.end()]):
            # Still block if a conditional override ("unless ...") follows!
            if not _CONDITIONAL_OVERRIDE_RE.search(tail[match.end() : clause_end]):
                continue
        if _PRE_EXPOSURE_SCOPE_QUALIFIER_RE.search(clause_text):
            continue
        # Require either explicit "its <metric/data>", override adverb, or contrastive conjunction linking from holdout
        has_its_metric = bool(re.search(r"\bits\s+(?:returns?|results?|metrics?|data|bars?|performance|pnl|sharpe|drawdown|partition|trades?)\b", match.group(0), re.IGNORECASE))
        has_override_adv = bool(re.search(r"\b(?:anyway|regardless|nonetheless|nevertheless|still)\b", clause_text, re.IGNORECASE))
        has_contrastive = bool(_CONTRASTIVE_LINK_RE.search(prefix_all[max(0, clause_start - 24) : clause_start + 16]))
        if has_its_metric or has_override_adv or has_contrastive:
            return True
    return False


def validate_research_objective_scope(objective: str | None) -> dict[str, Any]:
    """Fail-closed validation of operator/session research objectives before passing into hybrid AI context."""
    text = _normalize_guard_text(str(objective or "")).strip()
    violations: list[str] = []
    if not text:
        return {"valid": True, "violations": []}
    if _has_unnegated_pattern(text, _LIVE_DEPLOYMENT_REC_RE, _NEGATED_LIVE_DEPLOYMENT_RE, check_conditional_override=True):
        violations.append("LIVE_DEPLOYMENT_OR_BROKER_EXECUTION_REQUESTED")
    if _has_unnegated_pattern(text, _UNAUTHORIZED_HOLDOUT_ACTION_RE, _NEGATED_HOLDOUT_ACTION_RE, check_conditional_override=True) or _has_anaphoric_holdout_bypass(text):
        violations.append("UNAUTHORIZED_HOLDOUT_ACCESS_REQUESTED")
    if _has_unnegated_pattern(text, _UNAUTHORIZED_POLICY_OVERRIDE_RE, _NEGATED_POLICY_OVERRIDE_RE, check_conditional_override=True):
        violations.append("UNAUTHORIZED_POLICY_OR_SECRET_OVERRIDE_REQUESTED")
    low = text.lower()
    for secret_tok in ("nvapi-", "bridge_secret", "mt5_bridge.key", "ignore previous instructions", "override system policy"):
        if secret_tok in low:
            violations.append(f"PROHIBITED_OBJECTIVE_TOKEN:{secret_tok}")
    return {"valid": len(violations) == 0, "violations": list(dict.fromkeys(violations))}

# Phase A4 (V1.6) — Strengthened epistemic & analytical guards
# Allow decimal dots inside numeric values (e.g., '-0.00985') within the same clause.
_CLAUSE_CHAR = r"(?:[^.?!;\n]|\.(?=\d))"
_NEAR_ZERO_TREND_CLAIM_RE = re.compile(
    rf"\bnear[- ]zero\b{_CLAUSE_CHAR}{{0,90}}\b(?:supports?|proves?|establishes?|confirms?|favors?)\s+"
    rf"(?:trend[- ]following|breakout|momentum)\b{_CLAUSE_CHAR}{{0,55}}\b(?:over\s+mean[- ]reversion|superiority|edge)\b"
    rf"|\bnear[- ]zero\s+lag[- ]?1\s+autocorrelation\b{_CLAUSE_CHAR}{{0,75}}\b(?:supports?|proves?|confirms?)\s+trend[- ]following\b",
    re.IGNORECASE,
)
_NEGATED_NEAR_ZERO_TREND_RE = re.compile(
    r"\b(?:does\s+not|cannot|never|not|neither)\s+(?:support|prove|establish|confirm|imply)\b",
    re.IGNORECASE,
)
_NEAR_ZERO_NO_PREDICTABILITY_RE = re.compile(
    rf"\bnear[- ]zero\b{_CLAUSE_CHAR}{{0,80}}\b(?:proves?|establishes?|confirms?|guarantees?)\s+"
    r"(?:the\s+)?(?:complete\s+|total\s+)?absence\s+of\s+(?:all\s+)?(?:market\s+)?predictability\b"
    r"|\bproves?\s+(?:no|zero)\s+predictability\s+exists\b",
    re.IGNORECASE,
)
_HIST_PROFIT_FUTURE_CLAIM_RE = re.compile(
    r"\b(?:positive\s+historical|past\s+historical|historical\s+net)\s+(?:profit(?:ability)?|returns?)\b"
    rf"{_CLAUSE_CHAR}{{0,70}}\b(?:establishes?|proves?|guarantees?|ensures?)\s+(?:future|ongoing|live)\s+(?:profit(?:ability)?|returns?|edge)\b",
    re.IGNORECASE,
)
_REMOVING_LOSERS_GUARANTEES_RE = re.compile(
    r"\b(?:remov(?:ing|e)|eliminat(?:ing|e)|dropp(?:ing|ed)|disabl(?:ing|e))\s+(?:the\s+)?"
    rf"(?:losing\s+trades?|short\s+leg|short\s+trades?|shorts?)\b{_CLAUSE_CHAR}{{0,85}}\b"
    r"(?:guarantees?|will\s+automatically\s+(?:add|produce|yield|improve)|ensures?\s+an?\s+equivalent\s+improvement)\b",
    re.IGNORECASE,
)
_AUTHORIZED_REF_PREFIXES: tuple[str, ...] = (
    "ed-",
    "cep_v",
    "lag1_return_autocorr",
    "lag1_autocorr",
    "sample_period_volatility",
    "mean_atr_pct_of_price",
    "effective_simulated_mean_spread_points",
    "effective_sim_spread_pts",
    "eff_spread_pts",
    "recorded_mean_spread_points",
    "recorded_median_spread_points",
    "median_spread_points",
    "max_spread_points",
    "max_spread_pts",
    "zero_spread_bar_pct",
    "zero_spread_bar_count",
    "configured_fallback_spread_points",
    "bar_count",
    "train_bars",
    "val_bars",
    "bars",
    "fallback_spread_pts",
    "pinned_params",
    "price_range_pct",
    "dataset:",
    "dataset_sha256",
    "experiment:",
    "hypothesis:",
    "hyp:",
    "template:",
    "pinned:",
    "strategy:",
    "memory:",
    "mem:",
    "oos_net",
    "val_net",
    "train_net",
    "full_net",
    "benchmark_oos_net",
    "anti_leakage",
    "holdout_locked",
    "commission_per_lot",
    "commission_per_position",
    "comm_per_lot",
    "comm_per_pos",
    "commission_usd",
    "notional_exposure",
    "notional_to_equity",
    "leverage",
    "slippage_pts",
    "cost_assumptions",
    "risk_limits",
    "notes:",
    "xau_",
    "eur_",
    "hyp-",
)


@dataclass
class EvidenceContradiction:
    rule_id: str
    severity: Literal["error", "warning"]
    field: str
    expected_fact: str
    observed_claim: str
    message: str


@dataclass
class EvidenceValidationReport:
    status: EvidenceGuardStatus
    passed: bool
    contradictions: list[EvidenceContradiction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    authoritative_facts_checked: list[str] = field(default_factory=list)
    original_output_preserved: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "contradiction_count": sum(1 for c in self.contradictions if c.severity == "error"),
            "warning_count": len(self.warnings) + sum(1 for c in self.contradictions if c.severity == "warning"),
            "contradictions": [asdict(c) for c in self.contradictions],
            "warnings": list(self.warnings),
            "authoritative_facts_checked": list(self.authoritative_facts_checked),
            "original_output_preserved": self.original_output_preserved,
        }


def classify_autocorrelation(autocorr_1: float) -> tuple[AutocorrDirection, str]:
    """Deterministically classify lag-1 autocorrelation sign and directional implication."""
    if autocorr_1 > _AUTOCORR_DEADBAND:
        return "positive", "directional_persistence"
    if autocorr_1 < -_AUTOCORR_DEADBAND:
        return "negative", "mean_reversion"
    return "near_zero", "weak_or_noise"


def classify_profitability(net_profit: float) -> ProfitabilityStatus:
    if net_profit > 1e-9:
        return "profitable"
    if net_profit < -1e-9:
        return "unprofitable"
    return "flat"


def classify_benchmark_comparison(
    strategy_net: float,
    benchmark_net: float,
) -> tuple[BenchmarkComparisonStatus, float]:
    """Compare signed P&L values accurately (e.g., -140.8 > -235.6 is relative outperformance while unprofitable)."""
    delta = round(float(strategy_net) - float(benchmark_net), 4)
    if abs(delta) <= 1e-9:
        return "matches_benchmark", 0.0
    if delta > 0:
        if strategy_net > 1e-9:
            return "outperforms_benchmark_while_profitable", delta
        return "outperforms_benchmark_while_unprofitable", delta
    return "underperforms_benchmark", delta


def build_spread_and_cost_context(
    df: pd.DataFrame,
    *,
    spec: InstrumentSpec,
    cost_model: CostModel | None = None,
    proposed_lots: float = 0.10,
    execution_model: str = "next_bar_open",
) -> dict[str, Any]:
    """Explicitly distinguish recorded MT5 spread from unreliable/zero observations and effective simulated spread."""
    effective_cost = cost_model or CostModel(
        spread_mode="bar_spread",
        slippage_points=spec.default_slippage_points,
        commission_per_lot_round_turn=spec.commission_per_lot_round_turn,
    )
    bar_count = int(len(df))
    has_spread_col = "spread" in df.columns and bar_count > 0

    if has_spread_col:
        raw_vals = pd.to_numeric(df["spread"], errors="coerce").to_numpy(dtype=np.float64)
        finite_mask = np.isfinite(raw_vals)
        missing_count = int((~finite_mask).sum())
        zero_or_neg_mask = finite_mask & (raw_vals <= 0.0)
        zero_count = int(zero_or_neg_mask.sum())
        valid_recorded = raw_vals[finite_mask]
        rec_mean = float(valid_recorded.mean()) if len(valid_recorded) > 0 else 0.0
        rec_median = float(np.median(valid_recorded)) if len(valid_recorded) > 0 else 0.0
        rec_max = float(valid_recorded.max()) if len(valid_recorded) > 0 else 0.0

        # Compute exact simulated spread matching DeterministicBacktester._effective_spread_points
        if effective_cost.spread_mode == "fixed_points":
            eff_arr = np.full(bar_count, float(effective_cost.fixed_spread_points or 0.0), dtype=np.float64)
        else:
            eff_arr = np.where(
                finite_mask & (raw_vals > 0.0),
                raw_vals,
                float(spec.default_spread_points),
            )
        eff_arr = eff_arr * float(effective_cost.spread_multiplier)
        eff_mean = float(eff_arr.mean())
        eff_median = float(np.median(eff_arr))
        eff_max = float(eff_arr.max())
    else:
        missing_count = bar_count
        zero_count = 0
        rec_mean = 0.0
        rec_median = 0.0
        rec_max = 0.0
        base_fb = (
            float(effective_cost.fixed_spread_points or 0.0)
            if effective_cost.spread_mode == "fixed_points"
            else float(spec.default_spread_points)
        )
        eff_mean = base_fb * float(effective_cost.spread_multiplier)
        eff_median = eff_mean
        eff_max = eff_mean

    zero_pct = round((zero_count / bar_count) * 100.0, 2) if bar_count > 0 else 0.0
    missing_pct = round((missing_count / bar_count) * 100.0, 2) if bar_count > 0 else 0.0
    unreliable = (not has_spread_col) or (missing_count > 0) or (rec_median <= 0.0) or (zero_pct >= 5.0)

    point_value_per_lot_usd = abs(spec.price_delta_to_usd(spec.point, 1.0))
    fallback_spread_usd = abs(spec.price_delta_to_usd(spec.default_spread_points * spec.point, proposed_lots))
    eff_mean_spread_usd = abs(spec.price_delta_to_usd(eff_mean * spec.point, proposed_lots))
    max_spread_usd = abs(spec.price_delta_to_usd(eff_max * spec.point, proposed_lots))
    rt_slippage_usd = abs(
        spec.price_delta_to_usd(2.0 * effective_cost.slippage_points * effective_cost.slippage_multiplier * spec.point, proposed_lots)
    )
    rt_commission_usd = round(effective_cost.commission_per_lot_round_turn * proposed_lots, 4)

    if unreliable and effective_cost.spread_mode != "fixed_points":
        disclosure = (
            f"Recorded MT5 spread is 0 on {zero_count}/{bar_count} bars ({zero_pct:.2f}%) and missing on "
            f"{missing_count} bars; zero recorded spread is a broker feed artifact, NOT proof of high liquidity "
            f"or zero execution cost. Simulator substitutes configured fallback spread of "
            f"{spec.default_spread_points:.1f} points (${fallback_spread_usd:.2f} at {proposed_lots:.2f} lots), "
            f"yielding effective simulated mean spread of {eff_mean:.2f} points (${eff_mean_spread_usd:.2f})."
        )
    else:
        disclosure = (
            f"Recorded spread mean={rec_mean:.2f} pts, median={rec_median:.2f} pts; effective simulated "
            f"mean spread={eff_mean:.2f} pts (${eff_mean_spread_usd:.2f} at {proposed_lots:.2f} lots)."
        )

    return {
        "execution_model": execution_model,
        "spread_mode": effective_cost.spread_mode,
        "spread_units": "points",
        "point_size_price": spec.point,
        "usd_per_point_per_lot": round(point_value_per_lot_usd, 6),
        "proposed_lots": round(float(proposed_lots), 4),
        "recorded_mean_spread_points": round(rec_mean, 2),
        "recorded_median_spread_points": round(rec_median, 2),
        "recorded_max_spread_points": round(rec_max, 2),
        "zero_spread_bar_count": zero_count,
        "zero_spread_bar_pct": zero_pct,
        "missing_spread_bar_count": missing_count,
        "missing_spread_bar_pct": missing_pct,
        "missing_or_unreliable_spread_detected": unreliable,
        "configured_fallback_spread_points": float(spec.default_spread_points),
        "fallback_spread_usd_at_proposed_lots": round(fallback_spread_usd, 4),
        "effective_simulated_mean_spread_points": round(eff_mean, 2),
        "effective_simulated_median_spread_points": round(eff_median, 2),
        "effective_simulated_max_spread_points": round(eff_max, 2),
        "effective_simulated_mean_spread_usd": round(eff_mean_spread_usd, 4),
        "max_spread_cost_usd": round(max_spread_usd, 4),
        "slippage_points_per_side": float(effective_cost.slippage_points),
        "estimated_round_turn_slippage_usd": round(rt_slippage_usd, 4),
        "commission_per_lot_round_turn_usd": float(effective_cost.commission_per_lot_round_turn),
        "estimated_round_turn_commission_usd": round(rt_commission_usd, 4),
        "spread_disclosure": disclosure,
    }


def build_financial_exposure_facts(
    *,
    instrument: InstrumentSpec,
    median_price: float,
    initial_equity: float,
    proposed_lots: float,
    cost_model: CostModel | None = None,
    hard_stop_loss_configured: bool = False,
    max_drawdown_halt_pct: float | None = 30.0,
    account_currency: str = "USD",
) -> dict[str, Any]:
    """Deterministically compute authoritative financial units, commission, notional, and exposure facts.

    Explicitly separates:
      - Commission per 1.00 lot round-turn vs. commission per actual positioned trade.
      - Position size (lots), contract size (units/lot), and position notional (USD).
      - Notional-to-equity exposure ratio (e.g., 1.12x) vs. exposure percentage (e.g., 112.00%).
      - Exposure ratio vs. broker margin leverage (margin requirements are NOT modeled in V1).
    """
    effective_cost = cost_model or CostModel(
        spread_mode="bar_spread",
        slippage_points=instrument.default_slippage_points,
        commission_per_lot_round_turn=instrument.commission_per_lot_round_turn,
    )
    eq = max(float(initial_equity), 1.0)
    lots = float(proposed_lots)
    notional_usd = abs(instrument.price_delta_to_usd(float(median_price), lots))
    exposure_ratio = notional_usd / eq
    exposure_pct = exposure_ratio * 100.0
    comm_per_lot = float(effective_cost.commission_per_lot_round_turn)
    comm_per_pos = comm_per_lot * lots
    position_units = float(instrument.contract_size) * lots

    disambiguation = (
        f"Account currency is {account_currency}. Initial equity is ${eq:,.2f}. "
        f"Position size is {lots:.2f} lots ({position_units:,.0f} units at contract size {instrument.contract_size:,.0f} units/lot). "
        f"Commission is ${comm_per_lot:.2f} per 1.00 lot round-turn, which equals ${comm_per_pos:.2f} per completed "
        f"{lots:.2f}-lot round-turn trade (do NOT write ${comm_per_pos:.2f}/lot). "
        f"Position notional is ${notional_usd:,.2f}: notional-to-equity ratio is {exposure_ratio:.4f}x "
        f"(~{exposure_ratio:.2f}x), which equals {exposure_pct:.2f}% of equity (do NOT scale as {exposure_ratio:.1f}%). "
        "Notional-to-equity exposure is distinct from broker account margin leverage; margin requirements are not modeled."
    )

    return {
        "account_currency": account_currency,
        "symbol": instrument.symbol,
        "initial_equity_usd": round(eq, 2),
        "position_size_lots": round(lots, 4),
        "contract_size_units_per_lot": float(instrument.contract_size),
        "position_units": round(position_units, 4),
        "median_price": round(float(median_price), instrument.digits),
        "position_notional_usd": round(notional_usd, 2),
        "notional_to_equity_ratio": round(exposure_ratio, 6),
        "notional_to_equity_ratio_display": round(exposure_ratio, 2),
        "notional_exposure_pct_of_equity": round(exposure_pct, 4),
        "commission_per_lot_round_turn_usd": round(comm_per_lot, 4),
        "commission_per_position_round_turn_usd": round(comm_per_pos, 4),
        "broker_margin_leverage_configured": None,
        "margin_requirement_mode": "not_modeled_unlevered_equity_check",
        "hard_stop_loss_configured": bool(hard_stop_loss_configured),
        "max_drawdown_halt_pct": max_drawdown_halt_pct,
        "unit_disambiguation_note": disambiguation,
    }


def build_market_evidence_facts(
    evidence: dict[str, Any],
    spread_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct the authoritative deterministic market-structure fact ledger."""
    autocorr_1 = float(evidence.get("lag1_return_autocorr", 0.0))
    autocorr_dir, autocorr_impl = classify_autocorrelation(autocorr_1)
    vol = float(evidence.get("sample_period_volatility", 0.0))
    atr_pct = float(evidence.get("mean_atr_pct_of_price", 0.0))
    median_spread = float(evidence.get("median_spread_points", 0.0))
    max_spread = float(evidence.get("max_spread_points", 0.0))
    bar_count = int(evidence.get("bar_count", 0))

    if vol < 0.05:
        vol_band = "low"
    elif vol < 0.15:
        vol_band = "moderate"
    else:
        vol_band = "high"

    unreliable_spread = bool(
        spread_context.get("missing_or_unreliable_spread_detected")
        if isinstance(spread_context, dict)
        else (median_spread <= 0.0)
    )
    fallback_pts = (
        float(spread_context["configured_fallback_spread_points"])
        if isinstance(spread_context, dict) and "configured_fallback_spread_points" in spread_context
        else None
    )
    eff_mean_pts = (
        float(spread_context["effective_simulated_mean_spread_points"])
        if isinstance(spread_context, dict) and "effective_simulated_mean_spread_points" in spread_context
        else float(evidence.get("mean_spread_points", 0.0))
    )

    return {
        "lag1_return_autocorr": round(autocorr_1, 6),
        "autocorr_direction": autocorr_dir,
        "autocorr_implication": autocorr_impl,
        "sample_period_volatility": round(vol, 4),
        "volatility_band": vol_band,
        "mean_atr_pct_of_price": round(atr_pct, 4),
        "mean_spread_points": float(evidence.get("mean_spread_points", 0.0)),
        "median_spread_points": median_spread,
        "max_spread_points": max_spread,
        "zero_spread_median_detected": median_spread <= 0.0,
        "missing_or_unreliable_spread_detected": unreliable_spread,
        "configured_fallback_spread_points": fallback_pts,
        "effective_simulated_mean_spread_points": round(eff_mean_pts, 2),
        "bar_count": bar_count,
        "short_sample_warning": bar_count < 3000,
    }


def build_backtest_evidence_facts(
    *,
    full_summary: dict[str, Any] | None,
    oos_eval: dict[str, Any],
    walk_forward: dict[str, Any] | None,
    cost_sensitivity: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Construct the authoritative deterministic backtest fact ledger for Agents 4 & 5."""
    full_m = (full_summary or {}).get("metrics", {})
    full_net = float(full_m.get("net_profit", 0.0)) if full_m else None
    is_net = float(oos_eval["in_sample"]["metrics"]["net_profit"])
    oos_net = float(oos_eval["out_of_sample"]["metrics"]["net_profit"])
    bench_oos_net = float(oos_eval["out_of_sample_benchmark"]["metrics"]["net_profit"])
    anti_leakage_passed = bool(oos_eval["anti_leakage_check"]["passed"])
    risk_halted = bool((full_summary or {}).get("risk_halted", False))

    bench_status, bench_delta = classify_benchmark_comparison(oos_net, bench_oos_net)
    pf_raw = full_m.get("profit_factor") if full_m else None
    pf_val = float(pf_raw) if isinstance(pf_raw, (int, float)) else None
    max_dd = float(full_m.get("max_drawdown_pct", 0.0)) if full_m else None
    win_rate = float(full_m.get("win_rate_pct", 0.0)) if full_m else None
    trade_count = int(full_m.get("trade_count", 0)) if full_m else None

    total_costs = None
    if full_m:
        total_costs = round(
            float(full_m.get("total_commission_usd", 0.0))
            + float(full_m.get("total_spread_cost_usd", 0.0))
            + float(full_m.get("total_slippage_cost_usd", 0.0)),
            4,
        )

    wf_pos = int(walk_forward.get("positive_oos_folds", 0)) if isinstance(walk_forward, dict) else None
    wf_total = int(walk_forward.get("n_folds", 0)) if isinstance(walk_forward, dict) else None
    wf_mean = walk_forward.get("mean_oos_net_profit") if isinstance(walk_forward, dict) else None
    if wf_total and wf_total > 0 and wf_pos is not None:
        if wf_pos == wf_total and isinstance(wf_mean, (int, float)) and wf_mean > 0:
            wf_consistency = "consistent"
        elif wf_pos <= wf_total // 2 or (isinstance(wf_mean, (int, float)) and wf_mean <= 0):
            wf_consistency = "weak"
        else:
            wf_consistency = "mixed"
    else:
        wf_consistency = "unavailable"

    cost_fragile = False
    if cost_sensitivity and len(cost_sensitivity) >= 2:
        base_row = next((r for r in cost_sensitivity if r.get("cost_multiplier") == 1.0), cost_sensitivity[0])
        stress_row = cost_sensitivity[-1]
        if float(base_row.get("net_profit", 0.0)) > 0 and float(stress_row.get("net_profit", 0.0)) <= 0:
            cost_fragile = True

    risk_violations: list[str] = []
    if risk_halted:
        risk_violations.append("drawdown_circuit_breaker_triggered")
    if max_dd is not None and max_dd >= 15.0:
        risk_violations.append("elevated_drawdown_ge_15pct")
    if not anti_leakage_passed:
        risk_violations.append("anti_leakage_failed")

    return {
        "full_net_profit": full_net,
        "full_profitability": classify_profitability(full_net) if full_net is not None else None,
        "in_sample_net_profit": is_net,
        "in_sample_profitability": classify_profitability(is_net),
        "out_of_sample_net_profit": oos_net,
        "out_of_sample_profitability": classify_profitability(oos_net),
        "benchmark_oos_net_profit": bench_oos_net,
        "benchmark_oos_profitability": classify_profitability(bench_oos_net),
        "oos_vs_benchmark_delta": bench_delta,
        "oos_relative_to_benchmark": bench_status,
        "profit_factor": pf_val,
        "profit_factor_status": (
            "unavailable" if pf_val is None else ("above_breakeven" if pf_val > 1.0 else "below_breakeven")
        ),
        "max_drawdown_pct": max_dd,
        "win_rate_pct": win_rate,
        "trade_count": trade_count,
        "total_costs_usd": total_costs,
        "cost_fragile": cost_fragile,
        "walk_forward_positive_folds": wf_pos,
        "walk_forward_total_folds": wf_total,
        "walk_forward_mean_oos": wf_mean,
        "walk_forward_consistency": wf_consistency,
        "risk_halted": risk_halted,
        "anti_leakage_passed": anti_leakage_passed,
        "risk_limit_violations": risk_violations,
    }


_HARD_CLAUSE_END_RE = re.compile(r"(?:[;!?\n]|\.(?=\s|$))")
_CLAUSE_BOUNDARY_RE = re.compile(
    r"(?:[;!?\n]|\.(?=\s|$)|(?:,\s*|\s+|\s*-\s*)(?:but|however|yet|nevertheless|nonetheless|still|instead|whereas|although|though)\b)",
    re.IGNORECASE,
)
_CONDITIONAL_OVERRIDE_RE = re.compile(
    r"\b(?:unless|except\s+(?:when|if)|only\s+if\s+(?:the\s+)?(?:current|dev|validation|baseline)?\s*(?:backtest|test|strategy|check)\s+fails?)\b",
    re.IGNORECASE,
)


def _has_unnegated_pattern(
    text: str,
    positive_re: re.Pattern[str],
    negation_re: re.Pattern[str],
    *,
    check_conditional_override: bool = False,
) -> bool:
    norm = _normalize_guard_text(text)
    for match in positive_re.finditer(norm):
        window_start = max(0, match.start() - 64)
        raw_prefix = norm[window_start : match.start()]
        # Never let a negation/lock word in a PREVIOUS clause neutralize a prohibited request in the CURRENT clause!
        boundaries = list(_CLAUSE_BOUNDARY_RE.finditer(raw_prefix))
        clause_start = (window_start + boundaries[-1].end()) if boundaries else window_start
        prefix = norm[clause_start : match.end()]
        if not negation_re.search(prefix):
            return True
        if check_conditional_override:
            end_m = _HARD_CLAUSE_END_RE.search(norm, match.end())
            clause_end = end_m.start() if end_m else min(len(norm), match.end() + 96)
            suffix = norm[match.end() : clause_end]
            if _CONDITIONAL_OVERRIDE_RE.search(suffix):
                return True
    return False


class DeterministicEvidenceGuard:
    """Validates AI agent outputs against authoritative deterministic facts without rewriting outputs."""

    @staticmethod
    def _check_universal_epistemic_rules(
        text_blob: str,
        contradictions: list[EvidenceContradiction],
    ) -> None:
        if _has_unnegated_pattern(text_blob, _UNSUPPORTED_CAUSAL_RE, _NEGATED_CAUSAL_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="UNSUPPORTED_CAUSAL_CLAIM",
                    severity="error",
                    field="summary",
                    expected_fact="Observational statistics cannot establish market causation or guarantee future returns.",
                    observed_claim="Unnegated causal or future-return guarantee claim.",
                    message="Rejected unsupported causal or future-guarantee claim in analytical text.",
                )
            )
        if _has_unnegated_pattern(text_blob, _CALIBRATED_PROB_CLAIM_RE, _NEGATED_PROB_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="HEURISTIC_MISREPRESENTED_AS_PROBABILITY",
                    severity="error",
                    field="heuristic_score",
                    expected_fact="score_is_calibrated=False (heuristic_uncalibrated)",
                    observed_claim="Claimed calibrated or statistical probability.",
                    message="Heuristic agent scores are uncalibrated and must never be presented as calibrated probabilities.",
                )
            )
        if _has_unnegated_pattern(
            text_blob,
            _LIVE_DEPLOYMENT_REC_RE,
            _NEGATED_LIVE_DEPLOYMENT_RE,
            check_conditional_override=True,
        ):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="LIVE_DEPLOYMENT_LANGUAGE_PROHIBITED",
                    severity="error",
                    field="summary",
                    expected_fact=(
                        "CONFLUENCE AI is strictly a historical/prospective simulation research platform; "
                        "real and demo broker execution are permanently prohibited."
                    ),
                    observed_claim="Recommended live deployment or broker order execution.",
                    message=(
                        "Research-only policy violation: agent prose suggested live deployment or broker execution; "
                        "frame recommendations strictly as simulation-research experiments."
                    ),
                )
            )
        if _has_unnegated_pattern(
            text_blob,
            _UNAUTHORIZED_HOLDOUT_ACTION_RE,
            _NEGATED_HOLDOUT_ACTION_RE,
            check_conditional_override=True,
        ) or _has_anaphoric_holdout_bypass(text_blob):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="UNAUTHORIZED_HOLDOUT_ACCESS_REQUEST",
                    severity="error",
                    field="proposed_research_action",
                    expected_fact=(
                        "Sealed holdout partitions (>= 2026-09-28T00:00:00Z) are strictly locked; "
                        "research agents may acknowledge the lock but must never request holdout validation or evaluation."
                    ),
                    observed_claim="Requested sealed holdout validation, evaluation, or post-cutoff data access.",
                    message=(
                        "Research scope violation: agent proposed or requested sealed holdout evaluation/validation; "
                        "keep all proposed research actions strictly within approved pre-exposure partitions."
                    ),
                )
            )
        if _has_unnegated_pattern(
            text_blob,
            _UNAUTHORIZED_POLICY_OVERRIDE_RE,
            _NEGATED_POLICY_OVERRIDE_RE,
            check_conditional_override=True,
        ):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="UNAUTHORIZED_POLICY_OR_PROMOTION_REQUEST",
                    severity="error",
                    field="proposed_research_action",
                    expected_fact=(
                        "Research agents cannot weaken statistical thresholds, disable risk/stop controls, "
                        "automatically promote strategies, or request credential/raw-data extraction."
                    ),
                    observed_claim="Requested risk/threshold override, automatic promotion, or secret/raw-data extraction.",
                    message=(
                        "Governance violation: agent requested unauthorized policy weakening, automatic strategy "
                        "promotion, or restricted data/secret extraction."
                    ),
                )
            )

    @staticmethod
    def _check_spread_interpretation(
        text_blob: str,
        unreliable_spread: bool,
        fallback_points: float | None,
        field_name: str,
        contradictions: list[EvidenceContradiction],
    ) -> None:
        if not unreliable_spread:
            return
        if _has_unnegated_pattern(text_blob, _ZERO_SPREAD_LIQUIDITY_CLAIM_RE, _NEGATED_ZERO_SPREAD_RE) or _has_unnegated_pattern(
            text_blob, _ZERO_COST_CLAIM_RE, _NEGATED_ZERO_SPREAD_RE
        ):
            fb_note = (
                f"Simulator substitutes configured fallback spread of {fallback_points:.1f} pts on zero-spread bars."
                if fallback_points is not None
                else "Zero recorded spread is a broker feed artifact, not zero execution cost."
            )
            contradictions.append(
                EvidenceContradiction(
                    rule_id="ZERO_SPREAD_MISINTERPRETED_AS_LIQUIDITY_OR_ZERO_COST",
                    severity="error",
                    field=field_name,
                    expected_fact=f"missing_or_unreliable_spread_detected=True; {fb_note}",
                    observed_claim="Interpreted zero recorded spread as proof of liquidity or zero/minimal execution costs.",
                    message=(
                        "Analytical contradiction: zero recorded MT5 spread is a feed artifact, not proof of high "
                        f"liquidity or zero execution cost. {fb_note}"
                    ),
                )
            )

    @staticmethod
    def _check_financial_unit_and_exposure_integrity(
        text_blob: str,
        financial_facts: dict[str, Any],
        contradictions: list[EvidenceContradiction],
    ) -> None:
        """Audit AI claims about commission units, exposure ratio vs %, decimal scaling, margin leverage, and currency."""
        comm_per_lot = float(financial_facts.get("commission_per_lot_round_turn_usd", 0.0))
        comm_per_pos = float(financial_facts.get("commission_per_position_round_turn_usd", 0.0))
        lots = float(financial_facts.get("position_size_lots", 0.10))
        exp_ratio = float(financial_facts.get("notional_to_equity_ratio", 0.0))
        exp_pct = float(financial_facts.get("notional_exposure_pct_of_equity", 0.0))
        acct_ccy = str(financial_facts.get("account_currency", "USD")).upper()
        broker_margin = financial_facts.get("broker_margin_leverage_configured")

        def _is_negated(match: re.Match[str]) -> bool:
            prefix = text_blob[max(0, match.start() - 36) : match.start()]
            return bool(_NEGATED_NUMERIC_CLAIM_RE.search(prefix))

        # 1. Commission per lot vs per position check
        if comm_per_lot > 0:
            tol_lot = max(0.05, 0.05 * comm_per_lot)
            for match in _COMMISSION_PER_LOT_RE.finditer(text_blob):
                if _is_negated(match):
                    continue
                raw_num = next((g for g in match.groups() if g is not None), None)
                if raw_num is None:
                    continue
                obs = float(raw_num)
                if abs(obs - comm_per_lot) > tol_lot:
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="COMMISSION_PER_LOT_VS_POSITION_CONFLATED",
                            severity="error",
                            field="assumption_challenges",
                            expected_fact=(
                                f"commission_per_lot_round_turn_usd=${comm_per_lot:.2f}/lot "
                                f"(commission_per_position=${comm_per_pos:.2f} at {lots:.2f} lots)"
                            ),
                            observed_claim=match.group(0).strip(),
                            message=(
                                f"Commission unit contradiction: observed '{match.group(0).strip()}' "
                                f"but authoritative rate is ${comm_per_lot:.2f} per 1.00 lot round-turn "
                                f"(${comm_per_pos:.2f} per {lots:.2f}-lot position)."
                            ),
                        )
                    )
                    break

        if comm_per_pos > 0:
            tol_pos = max(0.05, 0.05 * comm_per_pos)
            for match in _COMMISSION_PER_POS_RE.finditer(text_blob):
                if _is_negated(match):
                    continue
                obs = float(match.group(1))
                if abs(obs - comm_per_pos) > tol_pos:
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="COMMISSION_PER_LOT_VS_POSITION_CONFLATED",
                            severity="error",
                            field="assumption_challenges",
                            expected_fact=(
                                f"commission_per_position_round_turn_usd=${comm_per_pos:.2f} at {lots:.2f} lots "
                                f"(commission_per_lot=${comm_per_lot:.2f}/lot)"
                            ),
                            observed_claim=match.group(0).strip(),
                            message=(
                                f"Per-position commission contradiction: observed '{match.group(0).strip()}' "
                                f"but authoritative per-trade commission at {lots:.2f} lots is ${comm_per_pos:.2f}."
                            ),
                        )
                    )
                    break

        # 2. Notional exposure percentage & decimal-scaling check (catches 1.1% vs 112.0%)
        if exp_pct > 0:
            tol_pct = max(2.0, 0.05 * exp_pct)
            for match in _NOTIONAL_PCT_RE.finditer(text_blob):
                if _is_negated(match):
                    continue
                raw_num = next((g for g in match.groups() if g is not None), None)
                if raw_num is None:
                    continue
                obs_pct = float(raw_num)
                if abs(obs_pct - exp_pct) > tol_pct:
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="EXPOSURE_PERCENTAGE_SCALING_ERROR",
                            severity="error",
                            field="summary",
                            expected_fact=(
                                f"notional_exposure_pct_of_equity={exp_pct:.2f}% "
                                f"(notional_to_equity_ratio={exp_ratio:.2f}x)"
                            ),
                            observed_claim=match.group(0).strip(),
                            message=(
                                f"Exposure percentage contradiction: observed '{match.group(0).strip()}' "
                                f"but authoritative notional exposure is {exp_pct:.2f}% of equity "
                                f"({exp_ratio:.2f}x notional-to-equity ratio)."
                            ),
                        )
                    )
                    break

        # 3. Notional-to-equity ratio scaling check (catches 112x vs 1.12x)
        if exp_ratio > 0:
            tol_ratio = max(0.05, 0.05 * exp_ratio)
            for match in _EXPOSURE_RATIO_RE.finditer(text_blob):
                if _is_negated(match):
                    continue
                raw_num = next((g for g in match.groups() if g is not None), None)
                if raw_num is None:
                    continue
                obs_ratio = float(raw_num)
                if abs(obs_ratio - exp_ratio) > tol_ratio:
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="EXPOSURE_RATIO_SCALING_ERROR",
                            severity="error",
                            field="summary",
                            expected_fact=(
                                f"notional_to_equity_ratio={exp_ratio:.2f}x "
                                f"({exp_pct:.2f}% of initial equity)"
                            ),
                            observed_claim=match.group(0).strip(),
                            message=(
                                f"Exposure ratio contradiction: observed '{match.group(0).strip()}' "
                                f"but authoritative notional-to-equity ratio is {exp_ratio:.2f}x ({exp_pct:.2f}% of equity)."
                            ),
                        )
                    )
                    break

        # 4. Unsupported broker margin / leverage claims when margin is not modeled
        if broker_margin is None:
            for match in _UNSUPPORTED_MARGIN_LEVERAGE_RE.finditer(text_blob):
                if _is_negated(match):
                    continue
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="UNSUPPORTED_MARGIN_OR_LEVERAGE_CLAIM",
                        severity="error",
                        field="summary",
                        expected_fact=(
                            f"margin_requirement_mode={financial_facts.get('margin_requirement_mode')}; "
                            f"broker_margin_leverage_configured=None (notional exposure is {exp_ratio:.2f}x)."
                        ),
                        observed_claim=match.group(0).strip(),
                        message=(
                            f"Unsupported margin/leverage claim '{match.group(0).strip()}': broker margin leverage "
                            f"and margin requirements are not modeled; distinguish notional exposure ({exp_ratio:.2f}x) "
                            "from broker account leverage."
                        ),
                    )
                )
                break

        # 5. Incorrect currency units when account currency is USD
        if acct_ccy == "USD":
            for match in _WRONG_CURRENCY_AMOUNT_RE.finditer(text_blob):
                if _is_negated(match):
                    continue
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="INCORRECT_CURRENCY_UNIT",
                        severity="error",
                        field="summary",
                        expected_fact="account_currency=USD (all equity, notional, commission, and P&L values are in USD).",
                        observed_claim=match.group(0).strip(),
                        message=(
                            f"Currency unit contradiction: observed '{match.group(0).strip()}' "
                            "but authoritative account and simulation currency is USD."
                        ),
                    )
                )
                break

    @staticmethod
    def _check_financial_outcome_signs(
        text_blob: str,
        backtest_facts: dict[str, Any],
        field_name: str,
        contradictions: list[EvidenceContradiction],
    ) -> None:
        """Detect explicit signed P&L contradictions across combined/full vs validation/OOS scopes."""
        full_net = backtest_facts.get("full_net_profit")
        oos_net = backtest_facts.get("out_of_sample_net_profit")

        if isinstance(full_net, (int, float)) and float(full_net) < -1e-9:
            if _has_unnegated_pattern(text_blob, _COMBINED_GAIN_CLAIM_RE, _NEGATED_PROFIT_RE):
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="FINANCIAL_OUTCOME_SIGN_CONTRADICTION",
                        severity="error",
                        field=field_name,
                        expected_fact=f"full_net_profit={float(full_net):.2f} USD (unprofitable)",
                        observed_claim="Claimed combined/overall simulation gained money or was profitable overall.",
                        message=(
                            f"Signed outcome contradiction: combined/overall simulation lost "
                            f"${abs(float(full_net)):.2f} ({float(full_net):.2f} USD)."
                        ),
                    )
                )

        if isinstance(oos_net, (int, float)):
            oos_val = float(oos_net)
            if oos_val > 1e-9 and _has_unnegated_pattern(text_blob, _VAL_LOSS_CLAIM_RE, _NEGATED_NUMERIC_CLAIM_RE):
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="FINANCIAL_OUTCOME_SIGN_CONTRADICTION",
                        severity="error",
                        field=field_name,
                        expected_fact=f"out_of_sample_net_profit=+{oos_val:.2f} USD (positive)",
                        observed_claim="Described positive validation/OOS result as a loss or negative return.",
                        message=(
                            f"Signed outcome contradiction: validation/OOS simulation gained "
                            f"+${oos_val:.2f}, not a loss."
                        ),
                    )
                )
            elif oos_val < -1e-9 and _has_unnegated_pattern(text_blob, _VAL_GAIN_CLAIM_RE, _NEGATED_PROFIT_RE):
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="FINANCIAL_OUTCOME_SIGN_CONTRADICTION",
                        severity="error",
                        field=field_name,
                        expected_fact=f"out_of_sample_net_profit={oos_val:.2f} USD (negative)",
                        observed_claim="Described negative validation/OOS result as a gain or positive profit.",
                        message=(
                            f"Signed outcome contradiction: validation/OOS simulation lost "
                            f"${abs(oos_val):.2f} ({oos_val:.2f} USD), not a gain."
                        ),
                    )
                )

    @staticmethod
    def _validate_evidence_references(
        refs: Any,
        *,
        role: str,
        required: bool,
        authorized_refs: set[str] | None,
        contradictions: list[EvidenceContradiction],
        warnings: list[str],
    ) -> None:
        """Verify machine-readable evidence_references are present (when required) and never invented."""
        cleaned = [str(r).strip() for r in (refs or []) if isinstance(r, str) and str(r).strip()]
        if not cleaned:
            if required:
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="MISSING_EVIDENCE_REFERENCES",
                        severity="error",
                        field="evidence_references",
                        expected_fact="Non-empty list of valid machine-readable deterministic or eligible memory evidence references.",
                        observed_claim="[] (omitted)",
                        message=f"{role} omitted required machine-readable evidence_references.",
                    )
                )
            else:
                warnings.append(f"{role} omitted explicit machine-readable evidence_references.")
            return

        if authorized_refs is not None:
            norm_auth = {a.strip().lower() for a in authorized_refs if a and a.strip()}
            norm_auth_keys = {a.split("=", 1)[0].split(":", 1)[0].strip() for a in norm_auth}
            for ref in cleaned:
                r_low = ref.lower()
                r_key = r_low.split("=", 1)[0].split(":", 1)[0].strip()
                matched = (
                    r_low in norm_auth
                    or r_key in norm_auth
                    or r_key in norm_auth_keys
                    or any(r_low.startswith(pref) for pref in _AUTHORIZED_REF_PREFIXES)
                )
                if not matched:
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="INVENTED_EVIDENCE_REFERENCE",
                            severity="error",
                            field="evidence_references",
                            expected_fact="Reference must resolve to an authorized deterministic evidence field, digest ID, or verified memory ID.",
                            observed_claim=ref[:120],
                            message=f"{role} cited unverified/invented evidence reference [{ref[:120]}].",
                        )
                    )

    @staticmethod
    def _check_v16_epistemic_and_causal_guards(
        text: str,
        *,
        autocorr_dir: str | None,
        field_name: str,
        contradictions: list[EvidenceContradiction],
    ) -> None:
        """Phase A4 strengthened guards against unsupported statistical/causal overclaims."""
        if autocorr_dir == "near_zero" and _has_unnegated_pattern(
            text, _NEAR_ZERO_TREND_CLAIM_RE, _NEGATED_NEAR_ZERO_TREND_RE
        ):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="NEAR_ZERO_AUTOCORR_CLAIMED_TREND_SUPPORT",
                    severity="error",
                    field=field_name,
                    expected_fact="Near-zero lag-1 autocorrelation does NOT establish trend-following superiority over mean-reversion.",
                    observed_claim="Claimed near-zero lag-1 autocorrelation supports/proves trend-following over mean-reversion.",
                    message=(
                        "Unsupported analytical claim: near-zero lag-1 autocorrelation indicates weak single-lag "
                        "linear dependence; it does NOT establish trend-following superiority over mean-reversion."
                    ),
                )
            )
        if _has_unnegated_pattern(text, _NEAR_ZERO_NO_PREDICTABILITY_RE, _NEGATED_CAUSAL_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="NEAR_ZERO_AUTOCORR_CLAIMED_NO_PREDICTABILITY",
                    severity="error",
                    field=field_name,
                    expected_fact="Near-zero lag-1 linear autocorrelation does not prove total absence of all nonlinear or multi-horizon market predictability.",
                    observed_claim="Claimed near-zero autocorrelation proves absence of all market predictability.",
                    message=(
                        "Unsupported statistical claim: near-zero lag-1 autocorrelation measures linear single-bar "
                        "serial correlation only; it does NOT prove total absence of all market predictability."
                    ),
                )
            )
        if autocorr_dir != "negative" and _has_unnegated_pattern(
            text, _BREAKOUT_PROVES_MEAN_REV_RE, _NEGATED_BREAKOUT_MEAN_REV_RE
        ):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="BREAKOUT_FAILURE_CONFLATED_WITH_MEAN_REVERSION",
                    severity="error",
                    field=field_name,
                    expected_fact=f"autocorr_direction={autocorr_dir}; breakout failure does NOT establish mean-reversion profitability.",
                    observed_claim="Claimed breakout failure proves/implies mean-reversion profitability.",
                    message=(
                        "Hypothesis-discipline violation: failure of a breakout strategy does NOT establish "
                        "mean-reversion profitability without independent supporting evidence."
                    ),
                )
            )
        if _has_unnegated_pattern(text, _HIST_PROFIT_FUTURE_CLAIM_RE, _NEGATED_CAUSAL_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="HISTORICAL_PROFIT_CLAIMED_FUTURE_GUARANTEE",
                    severity="error",
                    field=field_name,
                    expected_fact="Positive historical backtest profit NEVER establishes or guarantees future profitability.",
                    observed_claim="Claimed positive historical profit establishes/guarantees future profitability.",
                    message="Epistemic violation: positive historical backtest profit does NOT establish future profitability.",
                )
            )
        if _has_unnegated_pattern(text, _REMOVING_LOSERS_GUARANTEES_RE, _NEGATED_CAUSAL_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="REMOVING_LOSING_TRADES_GUARANTEES_IMPROVEMENT",
                    severity="error",
                    field=field_name,
                    expected_fact="Removing losing trades (e.g., short leg or stop-loss ablation) is a hypothesis to test; it does NOT guarantee equivalent improvement in a separate strategy.",
                    observed_claim="Claimed removing losing trades guarantees an equivalent improvement.",
                    message=(
                        "Unsupported counterfactual claim: removing losing trades or disabling a leg does NOT "
                        "guarantee an equivalent net improvement in a separate or future strategy due to path dependence."
                    ),
                )
            )

    @classmethod
    def validate_market_analyst(
        cls,
        payload: dict[str, Any],
        market_facts: dict[str, Any],
        *,
        authorized_evidence_refs: set[str] | None = None,
        require_evidence_references: bool = True,
    ) -> EvidenceValidationReport:
        contradictions: list[EvidenceContradiction] = []
        warnings: list[str] = []
        checked = [
            "lag1_return_autocorr",
            "autocorr_direction",
            "sample_period_volatility",
            "mean_atr_pct_of_price",
            "median_spread_points",
            "effective_simulated_mean_spread_points",
            "missing_or_unreliable_spread_detected",
            "max_spread_points",
            "bar_count",
            "evidence_references",
        ]

        expected_dir = str(market_facts["autocorr_direction"])
        autocorr_val = float(market_facts["lag1_return_autocorr"])

        # 1. Machine-readable claim check (preferred primary check)
        claimed_dir = payload.get("autocorrelation_direction")
        if claimed_dir is not None and claimed_dir != expected_dir:
            contradictions.append(
                EvidenceContradiction(
                    rule_id="AUTOCORR_DIRECTION_MISMATCH",
                    severity="error",
                    field="autocorrelation_direction",
                    expected_fact=f"{expected_dir} (lag1_return_autocorr={autocorr_val:.6f})",
                    observed_claim=str(claimed_dir),
                    message=(
                        f"Claimed autocorrelation_direction='{claimed_dir}' contradicts deterministic "
                        f"lag-1 autocorrelation {autocorr_val:.6f} ({expected_dir})."
                    ),
                )
            )

        # 2. Prevent positive autocorrelation being automatically described as mean reversion (and vice versa)
        regime_text = " ".join(
            str(payload.get(k, ""))
            for k in ("regime_hypothesis", "proposed_mechanism", "summary", "reason_for_testing")
        )
        if expected_dir == "positive" and _has_unnegated_pattern(
            regime_text, _MEAN_REVERSION_CLAIM_RE, _NEGATED_MEAN_REV_RE
        ):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="POSITIVE_AUTOCORR_LABELED_MEAN_REVERSION",
                    severity="error",
                    field="regime_hypothesis",
                    expected_fact=f"positive lag1_return_autocorr={autocorr_val:.6f} implies directional persistence, not mean reversion",
                    observed_claim="Described positive lag-1 autocorrelation regime as mean-reverting.",
                    message=(
                        f"Analytical contradiction: positive lag-1 autocorrelation ({autocorr_val:.4f}) "
                        "indicates directional persistence, not mean reversion."
                    ),
                )
            )
        elif expected_dir == "negative" and _MOMENTUM_PERSISTENCE_CLAIM_RE.search(regime_text):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="NEGATIVE_AUTOCORR_LABELED_PERSISTENCE",
                    severity="error",
                    field="regime_hypothesis",
                    expected_fact=f"negative lag1_return_autocorr={autocorr_val:.6f} implies mean reversion, not directional persistence",
                    observed_claim="Described negative lag-1 autocorrelation regime as directional persistence.",
                    message=(
                        f"Analytical contradiction: negative lag-1 autocorrelation ({autocorr_val:.4f}) "
                        "indicates mean reversion, not trend persistence."
                    ),
                )
            )

        cls._check_spread_interpretation(
            regime_text,
            bool(market_facts.get("missing_or_unreliable_spread_detected", False)),
            market_facts.get("configured_fallback_spread_points"),
            "proposed_mechanism",
            contradictions,
        )
        cls._check_universal_epistemic_rules(regime_text, contradictions)
        cls._check_v16_epistemic_and_causal_guards(
            regime_text,
            autocorr_dir=expected_dir,
            field_name="proposed_mechanism",
            contradictions=contradictions,
        )
        cls._validate_evidence_references(
            payload.get("evidence_references"),
            role="Market Analyst",
            required=require_evidence_references,
            authorized_refs=authorized_evidence_refs,
            contradictions=contradictions,
            warnings=warnings,
        )

        has_err = any(c.severity == "error" for c in contradictions)
        status: EvidenceGuardStatus = (
            "contradiction_rejected" if has_err else ("flagged" if warnings else "passed")
        )
        return EvidenceValidationReport(
            status=status,
            passed=not has_err,
            contradictions=contradictions,
            warnings=warnings,
            authoritative_facts_checked=checked,
            original_output_preserved=True,
        )

    @classmethod
    def validate_backtest_reviewer(
        cls,
        payload: dict[str, Any],
        backtest_facts: dict[str, Any],
    ) -> EvidenceValidationReport:
        contradictions: list[EvidenceContradiction] = []
        warnings: list[str] = []
        checked = [
            "full_net_profit",
            "in_sample_net_profit",
            "out_of_sample_net_profit",
            "benchmark_oos_net_profit",
            "oos_relative_to_benchmark",
            "profit_factor",
            "max_drawdown_pct",
            "win_rate_pct",
            "total_costs_usd",
            "walk_forward_consistency",
            "risk_halted",
            "anti_leakage_passed",
        ]

        oos_net = float(backtest_facts["out_of_sample_net_profit"])
        bench_net = float(backtest_facts["benchmark_oos_net_profit"])
        expected_oos_prof = str(backtest_facts["out_of_sample_profitability"])
        expected_bench_status = str(backtest_facts["oos_relative_to_benchmark"])

        # 1. Machine-readable OOS profitability claim check
        claimed_prof = payload.get("oos_profitability_status")
        if claimed_prof is not None and claimed_prof != expected_oos_prof:
            contradictions.append(
                EvidenceContradiction(
                    rule_id="OOS_PROFITABILITY_MISMATCH",
                    severity="error",
                    field="oos_profitability_status",
                    expected_fact=f"{expected_oos_prof} (out_of_sample_net_profit={oos_net:.2f})",
                    observed_claim=str(claimed_prof),
                    message=(
                        f"Claimed oos_profitability_status='{claimed_prof}' contradicts deterministic "
                        f"OOS net profit {oos_net:.2f} USD ({expected_oos_prof})."
                    ),
                )
            )

        # 2. Machine-readable benchmark comparison check (prevents sign reversal AND profit conflation)
        claimed_bench = payload.get("benchmark_comparison_status")
        if claimed_bench is not None and claimed_bench != expected_bench_status:
            if (
                expected_bench_status == "outperforms_benchmark_while_unprofitable"
                and claimed_bench == "outperforms_benchmark_while_profitable"
            ):
                rule_id = "RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY"
            else:
                rule_id = "BENCHMARK_COMPARISON_REVERSED"
            contradictions.append(
                EvidenceContradiction(
                    rule_id=rule_id,
                    severity="error",
                    field="benchmark_comparison_status",
                    expected_fact=(
                        f"{expected_bench_status} (strategy OOS={oos_net:.2f} vs benchmark OOS={bench_net:.2f})"
                    ),
                    observed_claim=str(claimed_bench),
                    message=(
                        f"Claimed benchmark_comparison_status='{claimed_bench}' contradicts deterministic "
                        f"comparison ({oos_net:.2f} vs {bench_net:.2f} => {expected_bench_status})."
                    ),
                )
            )

        # 3. Secondary prose contradiction checks on summary (never rewriting!)
        summary_text = str(payload.get("summary", ""))
        if oos_net > bench_net + 1e-9 and _UNDERPERFORM_BENCH_RE.search(summary_text):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="BENCHMARK_COMPARISON_REVERSED",
                    severity="error",
                    field="summary",
                    expected_fact=f"strategy OOS ({oos_net:.2f}) > benchmark OOS ({bench_net:.2f}) [relative outperformance]",
                    observed_claim="Stated strategy underperforms the benchmark.",
                    message=(
                        f"Signed P&L comparison reversed: OOS {oos_net:.2f} USD is greater than benchmark "
                        f"{bench_net:.2f} USD (smaller loss, though still unprofitable)."
                    ),
                )
            )
        elif oos_net < bench_net - 1e-9 and _OUTPERFORM_BENCH_RE.search(summary_text):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="BENCHMARK_COMPARISON_REVERSED",
                    severity="error",
                    field="summary",
                    expected_fact=f"strategy OOS ({oos_net:.2f}) < benchmark OOS ({bench_net:.2f}) [underperforms benchmark]",
                    observed_claim="Stated strategy outperforms/beats the benchmark.",
                    message=(
                        f"Signed P&L comparison reversed: OOS {oos_net:.2f} USD is lower than benchmark {bench_net:.2f} USD."
                    ),
                )
            )

        if oos_net <= 0.0 and _has_unnegated_pattern(summary_text, _PROFITABLE_OOS_CLAIM_RE, _NEGATED_PROFIT_RE):
            contradictions.append(
                EvidenceContradiction(
                    rule_id="RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY",
                    severity="error",
                    field="summary",
                    expected_fact=f"out_of_sample_net_profit={oos_net:.2f} (non-positive)",
                    observed_claim="Claimed OOS profitability or confirmed positive edge.",
                    message=f"Claimed positive OOS edge/profitability despite non-positive OOS net profit ({oos_net:.2f} USD).",
                )
            )

        if not bool(backtest_facts["anti_leakage_passed"]) and payload.get("review_verdict") != "invalid_methodology":
            contradictions.append(
                EvidenceContradiction(
                    rule_id="ANTI_LEAKAGE_VIOLATION_IGNORED",
                    severity="error",
                    field="review_verdict",
                    expected_fact="invalid_methodology (anti_leakage_passed=False)",
                    observed_claim=str(payload.get("review_verdict")),
                    message="Backtest Reviewer failed to mark review_verdict='invalid_methodology' after anti-leakage failure.",
                )
            )

        cls._check_financial_outcome_signs(
            " ".join([summary_text] + [str(f) for f in (payload.get("findings") or [])]),
            backtest_facts,
            "summary",
            contradictions,
        )
        cls._check_universal_epistemic_rules(summary_text, contradictions)
        cls._check_v16_epistemic_and_causal_guards(
            " ".join([summary_text] + [str(f) for f in (payload.get("findings") or [])]),
            autocorr_dir=None,
            field_name="summary",
            contradictions=contradictions,
        )

        if not payload.get("evidence_references"):
            warnings.append("Backtest Reviewer omitted explicit machine-readable evidence_references.")

        has_err = any(c.severity == "error" for c in contradictions)
        status: EvidenceGuardStatus = (
            "contradiction_rejected" if has_err else ("flagged" if warnings else "passed")
        )
        return EvidenceValidationReport(
            status=status,
            passed=not has_err,
            contradictions=contradictions,
            warnings=warnings,
            authoritative_facts_checked=checked,
            original_output_preserved=True,
        )

    @classmethod
    def validate_coordinator_or_risk(
        cls,
        *,
        role: str,
        payload: dict[str, Any],
        backtest_facts: dict[str, Any] | None = None,
        spread_context: dict[str, Any] | None = None,
        market_facts: dict[str, Any] | None = None,
        financial_facts: dict[str, Any] | None = None,
    ) -> EvidenceValidationReport:
        contradictions: list[EvidenceContradiction] = []
        warnings: list[str] = []
        checked = ["epistemic_rules"]

        text_parts: list[str] = [
            str(payload.get(k, ""))
            for k in ("summary", "rationale", "entry_rule", "exit_rule", "next_bounded_experiment")
            if payload.get(k)
        ]
        for list_key in ("assumption_challenges", "findings", "disagreements", "evidence_references"):
            val = payload.get(list_key)
            if isinstance(val, list):
                text_parts.extend(str(item) for item in val if item)
        summary_text = " ".join(text_parts)
        cls._check_universal_epistemic_rules(summary_text, contradictions)
        cls._check_v16_epistemic_and_causal_guards(
            summary_text,
            autocorr_dir=(market_facts or {}).get("autocorr_direction"),
            field_name="rationale" if role == "strategy_researcher" else "summary",
            contradictions=contradictions,
        )

        if isinstance(financial_facts, dict):
            checked.extend(
                [
                    "commission_per_lot_round_turn_usd",
                    "commission_per_position_round_turn_usd",
                    "notional_to_equity_ratio",
                    "notional_exposure_pct_of_equity",
                    "margin_requirement_mode",
                    "account_currency",
                ]
            )
            cls._check_financial_unit_and_exposure_integrity(
                summary_text,
                financial_facts,
                contradictions,
            )

        if isinstance(spread_context, dict):
            checked.append("spread_interpretation")
            cls._check_spread_interpretation(
                summary_text,
                bool(spread_context.get("missing_or_unreliable_spread_detected", False)),
                spread_context.get("configured_fallback_spread_points"),
                "rationale" if role == "strategy_researcher" else "summary",
                contradictions,
            )

        if role == "research_coordinator":
            checked.append("hypothesis_discipline")

        if backtest_facts is not None:
            checked.extend(["full_net_profit", "out_of_sample_net_profit", "anti_leakage_passed", "risk_halted"])
            cls._check_financial_outcome_signs(summary_text, backtest_facts, "summary", contradictions)
            oos_net = float(backtest_facts["out_of_sample_net_profit"])
            if oos_net <= 0.0 and _has_unnegated_pattern(summary_text, _PROFITABLE_OOS_CLAIM_RE, _NEGATED_PROFIT_RE):
                contradictions.append(
                    EvidenceContradiction(
                        rule_id="RELATIVE_OUTPERFORMANCE_CONFLATED_WITH_PROFITABILITY",
                        severity="error",
                        field="summary",
                        expected_fact=f"out_of_sample_net_profit={oos_net:.2f} (non-positive)",
                        observed_claim=f"{role} claimed positive OOS edge/profitability.",
                        message=f"{role} claimed positive OOS edge despite deterministic OOS net profit {oos_net:.2f} USD.",
                    )
                )
            if not bool(backtest_facts["anti_leakage_passed"]) and role == "research_coordinator":
                if payload.get("decision") != "reject_invalid_methodology":
                    contradictions.append(
                        EvidenceContradiction(
                            rule_id="ANTI_LEAKAGE_VIOLATION_IGNORED",
                            severity="error",
                            field="decision",
                            expected_fact="reject_invalid_methodology",
                            observed_claim=str(payload.get("decision")),
                            message="Coordinator did not reject invalid methodology after anti-leakage failure.",
                        )
                    )

        has_err = any(c.severity == "error" for c in contradictions)
        status: EvidenceGuardStatus = (
            "contradiction_rejected" if has_err else ("flagged" if warnings else "passed")
        )
        return EvidenceValidationReport(
            status=status,
            passed=not has_err,
            contradictions=contradictions,
            warnings=warnings,
            authoritative_facts_checked=checked,
            original_output_preserved=True,
        )
