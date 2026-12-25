"""Structured Pydantic schemas for CONFLUENCE AI research agent messages and memory."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

AgentRole = Literal[
    "market_analyst",
    "strategy_researcher",
    "risk_analyst",
    "backtest_reviewer",
    "research_coordinator",
]

EpistemicLabel = Literal[
    "historical_fact",
    "ai_hypothesis",
    "backtest_result",
    "unverified_assumption",
    "reviewer_finding",
]


class AgentMessage(BaseModel):
    """Structured, validated output emitted by every research agent."""

    agent: str = Field(..., min_length=1, max_length=100)
    role: AgentRole
    task: str = Field(..., min_length=1, max_length=200)
    epistemic_label: EpistemicLabel
    input_references: list[str] = Field(default_factory=list)
    hypothesis_or_result: str = Field(..., min_length=1)
    structured_payload: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(..., ge=0.0, le=1.0)
    uncertainty_notes: list[str] = Field(default_factory=list)
    timestamp_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    experiment_id: str | None = None
    provider_mode: Literal["local_deterministic", "nvidia_nim"] = "local_deterministic"
    disclaimer: str = (
        "Agent output represents a research hypothesis or analytical review — never a verified guarantee of future market returns."
    )

    @field_validator("uncertainty_notes")
    @classmethod
    def ensure_uncertainty_present(cls, value: list[str]) -> list[str]:
        if not value:
            return ["Future market regimes are uncertain and may differ materially from historical samples."]
        return value


class ResearchMemoryEntry(BaseModel):
    """Persistent research evidence record stored on E:\\CONFLUENCE-DATA\\research_memory."""

    entry_id: str
    timestamp_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    category: Literal[
        "hypothesis",
        "strategy_spec",
        "backtest_outcome",
        "data_quality",
        "risk_review",
        "reviewer_finding",
        "research_decision",
    ]
    epistemic_label: EpistemicLabel
    agent: str
    symbol: str | None = None
    timeframe: str | None = None
    experiment_id: str | None = None
    summary: str
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    outcome_status: Literal["positive", "negative", "inconclusive", "informational"] = "informational"
    evidence: dict[str, Any] = Field(default_factory=dict)
    learning_note: str = (
        "Retained in structured research memory to guide future hypothesis selection; does not retrain LLM weights."
    )
