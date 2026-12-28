"""Phase 10 V1.6.2 Matched Learning-Effectiveness Orchestrator.

Wraps `agents/matched.py` cleanly to expose full 3-group matched orchestration:
- Group A: Deterministic Control (no external inference, predeclared deterministic search)
- Group B: AI Without Persistent Memory (NVIDIA NIM / mocked offline transcripts, retrieval off)
- Group C: AI With Verified Persistent Memory (training-scoped verified memory enabled)

NON-NEGOTIABLE RULES:
- Preserves originally predeclared V1.6.2 tasks (`EURUSD_H1`, `EURUSD_H4`, `XAUUSD_H4`) while
  permitting additional registered XAUUSD tasks via separate experimental plans.
- Production V1.6.2 external allocation stays `awaiting_authorization` — NEVER spends live
  NVIDIA budget during offline implementation or tests.
- Never claims memory improves performance unless matched metrics demonstrate improvement.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.matched import (
    CUTOFF,
    GRID,
    GROUPS,
    PROTOCOL,
    ROLES,
    TASKS,
    compare,
    digest,
    snapshot,
    training_packet,
)
from engine.storage import ResearchStorage


REQUIRED_V162_METRICS: tuple[str, ...] = (
    "decision_quality_valid_hypothesis_rate",
    "schema_compliance_rate",
    "evidence_accuracy_rate",
    "contradiction_frequency",
    "repeated_mistakes_count",
    "duplicate_experiment_avoidance_rate",
    "token_efficiency_tokens_per_valid_hypothesis",
    "validation_excess_net_usd",
    "cost_stress_1_5x_net_usd",
    "validation_max_drawdown_pct",
    "benchmark_relative_delta_c_minus_b",
)


def build_offline_mock_transcripts(
    storage: ResearchStorage,
    task: str,
    *,
    group_b_candidate: int = 0,
    group_c_candidate: int = 0,
    group_b_tokens: int = 4200,
    group_c_tokens: int = 4100,
) -> tuple[str, dict[str, Any]]:
    """Build deterministic, protocol-compliant offline mock transcripts for Group B & Group C."""
    frozen, train, _ = snapshot(storage, task)
    snap_id = digest(frozen)
    packet = training_packet(train, task)

    def make_arm(arm: str, candidate_idx: int, tokens: int) -> dict[str, Any]:
        ctx = dict(packet, memory=frozen["memory"] if arm == "C" else [])
        net, _dd, _n = ctx["scores"][candidate_idx]
        mem_ref = [ctx["memory"][0]["ref"]] if (arm == "C" and ctx["memory"]) else []
        votes = [
            {
                "role": role,
                "candidate": candidate_idx,
                "evidence": [f"train:{candidate_idx}", *mem_ref],
                "training_net": net,
                "hypothesis": f"Offline matched fixture vote for {role} on candidate {candidate_idx}.",
            }
            for role in ROLES
        ]
        return {
            "arm": arm,
            "packet": digest(ctx),
            "tokens": tokens,
            "model": PROTOCOL["model"],
            "thinking": False,
            "retries": 0,
            "votes": votes,
        }

    return snap_id, {
        "B": make_arm("B", group_b_candidate, group_b_tokens),
        "C": make_arm("C", group_c_candidate, group_c_tokens),
    }


def run_offline_v162_comparison(
    storage: ResearchStorage,
    task: str,
    *,
    group_b_candidate: int = 0,
    group_c_candidate: int = 0,
) -> dict[str, Any]:
    """Execute one complete 3-group V1.6.2 comparison strictly offline using synthetic/archived fixtures."""
    snap_id, transcripts = build_offline_mock_transcripts(
        storage,
        task,
        group_b_candidate=group_b_candidate,
        group_c_candidate=group_c_candidate,
    )
    raw = compare(storage, task, snap_id, transcripts)
    telemetry = raw.get("telemetry", [])
    per_group: dict[str, Any] = {}
    for row in telemetry:
        calls = max(1, int(row.get("total_agent_calls", 0)))
        hyps = max(1, int(row.get("total_hypotheses_generated", 0)))
        refs = max(1, int(row.get("total_evidence_references", 0)))
        valid_hyps = int(row.get("valid_hypotheses_generated", 0))
        tokens = int(row.get("confirmed_tokens_used", 0))
        per_group[row["group"]] = {
            "completed": bool(row.get("completed", False)),
            "degraded": bool(row.get("degraded", False)),
            "decision_quality_valid_hypothesis_rate": round(valid_hyps / hyps, 4),
            "schema_compliance_rate": round(int(row.get("schema_compliant_calls", 0)) / calls, 4),
            "evidence_accuracy_rate": round(int(row.get("valid_evidence_references", 0)) / refs, 4),
            "contradiction_frequency": int(row.get("evidence_contradictions", 0)),
            "repeated_mistakes_count": int(row.get("repeated_mistakes_count", 0)),
            "duplicate_experiment_avoidance_rate": (
                round(int(row.get("duplicate_attempts_avoided", 0)) / max(1, int(row.get("duplicate_attempts_total", 0))), 4)
                if int(row.get("duplicate_attempts_total", 0)) > 0
                else 1.0
            ),
            "token_efficiency_tokens_per_valid_hypothesis": round(tokens / valid_hyps, 2) if valid_hyps > 0 else None,
            "validation_excess_net_usd": row.get("validation_excess_net_usd"),
            "cost_stress_1_5x_net_usd": row.get("cost_stress_1_5x_net_usd"),
            "confirmed_tokens_used": tokens,
        }

    return {
        "protocol_version": PROTOCOL["version"],
        "task": task,
        "snapshot_id": snap_id,
        "execution_mode": "offline_fixture_verification",
        "external_requests_consumed": 0,
        "groups": per_group,
        "selected_candidates": raw.get("selected"),
        "validation_risk": raw.get("validation_risk"),
        "delta_c_minus_b_usd": raw.get("delta_c_minus_b_usd"),
        "memory_improvement_claimed": False,
        "raw_result": raw,
    }


def inspect_v162_production_status(storage: ResearchStorage) -> dict[str, Any]:
    """Read-only inspection of V1.6.2 production readiness (never triggers external inference)."""
    matched_dir = storage.root / "experiments" / "matched"
    existing_snapshots: list[dict[str, Any]] = []
    if matched_dir.is_dir():
        for p in sorted(matched_dir.glob("*.json")):
            try:
                body = json.loads(p.read_text(encoding="utf-8"))
                sid = p.stem
                has_outcome = (matched_dir / sid / "outcome.json").is_file()
                existing_snapshots.append(
                    {
                        "snapshot_id": sid,
                        "task": body.get("task"),
                        "treatment": body.get("treatment"),
                        "memory_count": len(body.get("memory") or []),
                        "has_outcome": has_outcome,
                    }
                )
            except Exception:
                continue

    return {
        "protocol": PROTOCOL,
        "predeclared_tasks": list(TASKS),
        "groups": list(GROUPS),
        "grid_size": len(GRID),
        "cutoff_utc": CUTOFF,
        "production_status": "awaiting_authorization",
        "external_inference_consumed": 0,
        "registered_snapshots": existing_snapshots,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
    }
