"""CONFLUENCE AI V1.6 Directed Acyclic Strategy Lineage & Duplicate Prevention Registry (Phase F).

Storage: `E:\\CONFLUENCE-DATA\\research_memory\\lineage.jsonl` (relative to configured data_root).

NON-NEGOTIABLE SCIENTIFIC INVARIANTS:
  - Strictly enforces a Directed Acyclic Graph (DAG): cycles in parent -> child lineage are rejected.
  - Maintains SEPARATE canonical identities for:
      1. Strategy specification (`strategy_spec_id`)
      2. Canonical experiment configuration (`canonical_experiment_fingerprint`)
      3. Individual execution attempt (`execution_attempt_id`)
  - Prevents unauthorized duplicate research while permitting explicitly documented regression /
    reproducibility checks when a non-empty `reconsideration_reason` is supplied.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from pydantic import BaseModel, Field

from backtesting import ENGINE_VERSION
from engine.storage import ResearchStorage

MutationType = Literal[
    "baseline_root",
    "directional_ablation",
    "window_adjustment",
    "simulated_stop_loss_addition",
    "simulated_take_profit_addition",
    "causal_regime_filter",
    "position_sizing_adjustment",
    "strategy_family_change",
    "execution_cost_sensitivity",
]

ALL_MUTATION_TYPES: tuple[MutationType, ...] = (
    "baseline_root",
    "directional_ablation",
    "window_adjustment",
    "simulated_stop_loss_addition",
    "simulated_take_profit_addition",
    "causal_regime_filter",
    "position_sizing_adjustment",
    "strategy_family_change",
    "execution_cost_sensitivity",
)


def normalize_strategy_params(params: dict[str, Any] | None, *, direction_mode: str | None = None) -> dict[str, Any]:
    """Canonicalize strategy parameters and direction_mode deterministically for hashing."""
    clean: dict[str, Any] = {}
    for k, v in sorted((params or {}).items()):
        if isinstance(v, float):
            clean[str(k)] = round(v, 8)
        else:
            clean[str(k)] = v
    if direction_mode is not None:
        clean["direction_mode"] = str(direction_mode).strip().lower()
    elif "direction_mode" not in clean and "allow_short" in clean:
        clean["direction_mode"] = "bidirectional" if bool(clean["allow_short"]) else "long_only"
    return clean


def compute_strategy_spec_id(
    *,
    strategy_name: str,
    strategy_params: dict[str, Any] | None,
    direction_mode: str | None = None,
    risk_config: dict[str, Any] | None = None,
) -> str:
    """Compute immutable identity for a strategy specification (independent of dataset/attempt)."""
    norm_params = normalize_strategy_params(strategy_params, direction_mode=direction_mode)
    sl_cfg = {
        "atr_period": (risk_config or {}).get("atr_period", 14),
        "stop_loss_atr_mult": (risk_config or {}).get("stop_loss_atr_mult"),
        "take_profit_atr_mult": (risk_config or {}).get("take_profit_atr_mult"),
    }
    payload = {
        "strategy_name": strategy_name.strip().lower(),
        "params": norm_params,
        "stop_tp": sl_cfg,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
    return f"strat-{strategy_name.strip().lower()}-{digest}"


def compute_canonical_experiment_fingerprint(
    *,
    strategy_name: str,
    strategy_params: dict[str, Any] | None,
    direction_mode: str | None = None,
    engine_version: str = ENGINE_VERSION,
    dataset_sha256: str,
    symbol: str,
    timeframe: str,
    evaluation_protocol: str,
    exclusive_cutoff_utc: str | None = None,
    cost_model: dict[str, Any] | None = None,
    risk_config: dict[str, Any] | None = None,
    random_seed: int = 42,
) -> str:
    """Compute canonical SHA-256 fingerprint identifying an exact scientific experiment specification."""
    payload = {
        "strategy_name": strategy_name.strip().lower(),
        "strategy_params": normalize_strategy_params(strategy_params, direction_mode=direction_mode),
        "engine_version": str(engine_version),
        "dataset_sha256": str(dataset_sha256).strip().lower(),
        "symbol": symbol.strip().upper(),
        "timeframe": timeframe.strip().upper(),
        "evaluation_protocol": str(evaluation_protocol).strip(),
        "exclusive_cutoff_utc": str(exclusive_cutoff_utc or ""),
        "cost_model": dict(sorted((cost_model or {}).items())),
        "risk_config": dict(sorted((risk_config or {}).items())),
        "random_seed": int(random_seed),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class StrategyLineageNode(BaseModel):
    schema_version: int = 1
    lineage_edge_id: str = Field(default_factory=lambda: f"lin-{uuid.uuid4().hex[:12]}")
    execution_attempt_id: str = Field(default_factory=lambda: f"att-{uuid.uuid4().hex[:12]}")
    parent_strategy_id: str | None = None
    child_strategy_id: str
    mutation_type: MutationType
    parameter_changes: dict[str, Any] = Field(default_factory=dict)
    motivating_evidence_refs: list[str] = Field(default_factory=list)
    experiment_id: str
    canonical_experiment_fingerprint: str
    dataset_sha256: str
    symbol: str
    timeframe: str
    engine_version: str = ENGINE_VERSION
    evaluation_protocol: str
    exclusive_cutoff_utc: str | None = None
    cost_model: dict[str, Any] = Field(default_factory=dict)
    risk_config: dict[str, Any] = Field(default_factory=dict)
    random_seed: int = 42
    outcome_delta: dict[str, Any] = Field(default_factory=dict)
    reconsideration_reason: str | None = None
    recorded_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class StrategyLineageRegistry:
    """Append-only, cross-process locked DAG registry of strategy mutations and duplicate checks."""

    LINEAGE_REL_PATH = Path("research_memory/lineage.jsonl")
    LOCK_REL_PATH = Path("research_memory/.lineage.lock")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.lineage_path = self.storage.resolve_safe_path(self.LINEAGE_REL_PATH)
        self.lock_path = self.storage.resolve_safe_path(self.LOCK_REL_PATH)

    @contextmanager
    def _lock(self, timeout_seconds: float = 10.0) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("utf-8"))
                    os.fsync(fd)
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    if (time.time() - self.lock_path.stat().st_mtime) >= 30.0:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise TimeoutError(f"Timed out acquiring strategy lineage lock [{self.lock_path}].")
        try:
            yield
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _read_all_unlocked(self) -> list[StrategyLineageNode]:
        if not self.lineage_path.is_file():
            return []
        out: list[StrategyLineageNode] = []
        with self.lineage_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                s = line.strip()
                if s:
                    out.append(StrategyLineageNode(**json.loads(s)))
        return out

    @staticmethod
    def _creates_cycle(nodes: list[StrategyLineageNode], parent_id: str | None, child_id: str) -> bool:
        if parent_id is None:
            return False
        if parent_id == child_id:
            return True
        # Build adjacency parent -> children; cycle exists if parent_id is reachable from child_id
        adj: dict[str, set[str]] = {}
        for n in nodes:
            if n.parent_strategy_id:
                adj.setdefault(n.parent_strategy_id, set()).add(n.child_strategy_id)
        visited: set[str] = set()
        stack = [child_id]
        while stack:
            cur = stack.pop()
            if cur == parent_id:
                return True
            if cur in visited:
                continue
            visited.add(cur)
            stack.extend(adj.get(cur, set()))
        return False

    def check_duplicate(
        self,
        canonical_experiment_fingerprint: str,
        *,
        reconsideration_reason: str | None = None,
    ) -> dict[str, Any]:
        """Check whether an exact canonical experiment already exists and enforce reconsideration governance."""
        with self._lock():
            nodes = self._read_all_unlocked()
        prior = [n for n in nodes if n.canonical_experiment_fingerprint == canonical_experiment_fingerprint]
        is_dup = len(prior) > 0
        has_reason = bool(reconsideration_reason and reconsideration_reason.strip())
        allowed = (not is_dup) or has_reason
        return {
            "is_duplicate": is_dup,
            "prior_attempts_count": len(prior),
            "prior_experiment_ids": [n.experiment_id for n in prior],
            "allowed": allowed,
            "reconsideration_reason": reconsideration_reason.strip() if has_reason else None,
            "reason": (
                "Approved duplicate reconsideration check."
                if (is_dup and has_reason)
                else ("Blocked unauthorized duplicate experiment; supply explicit reconsideration_reason." if is_dup else "Novel canonical experiment.")
            ),
        }

    def record_edge(
        self,
        *,
        parent_strategy_id: str | None,
        child_strategy_id: str,
        mutation_type: MutationType,
        parameter_changes: dict[str, Any],
        motivating_evidence_refs: list[str],
        experiment_id: str,
        canonical_experiment_fingerprint: str,
        dataset_sha256: str,
        symbol: str,
        timeframe: str,
        evaluation_protocol: str,
        exclusive_cutoff_utc: str | None = None,
        cost_model: dict[str, Any] | None = None,
        risk_config: dict[str, Any] | None = None,
        random_seed: int = 42,
        outcome_delta: dict[str, Any] | None = None,
        reconsideration_reason: str | None = None,
        allow_duplicate_with_reason: bool = True,
    ) -> StrategyLineageNode:
        """Append a verified DAG lineage edge, rejecting graph cycles and unauthorized duplicates."""
        with self._lock():
            existing = self._read_all_unlocked()
            if self._creates_cycle(existing, parent_strategy_id, child_strategy_id):
                raise ValueError(
                    f"Refusing lineage edge [{parent_strategy_id} -> {child_strategy_id}]: would introduce a cycle in strategy DAG."
                )
            prior_dups = [n for n in existing if n.canonical_experiment_fingerprint == canonical_experiment_fingerprint]
            if prior_dups:
                if not (allow_duplicate_with_reason and reconsideration_reason and reconsideration_reason.strip()):
                    raise ValueError(
                        f"Unauthorized duplicate experiment fingerprint [{canonical_experiment_fingerprint[:16]}] "
                        f"(already recorded in {[n.experiment_id for n in prior_dups]}). Provide reconsideration_reason."
                    )

            node = StrategyLineageNode(
                parent_strategy_id=parent_strategy_id,
                child_strategy_id=child_strategy_id,
                mutation_type=mutation_type,
                parameter_changes=dict(parameter_changes),
                motivating_evidence_refs=list(motivating_evidence_refs),
                experiment_id=experiment_id,
                canonical_experiment_fingerprint=canonical_experiment_fingerprint,
                dataset_sha256=dataset_sha256,
                symbol=symbol.upper(),
                timeframe=timeframe.upper(),
                engine_version=ENGINE_VERSION,
                evaluation_protocol=evaluation_protocol,
                exclusive_cutoff_utc=exclusive_cutoff_utc,
                cost_model=dict(cost_model or {}),
                risk_config=dict(risk_config or {}),
                random_seed=int(random_seed),
                outcome_delta=dict(outcome_delta or {}),
                reconsideration_reason=reconsideration_reason.strip() if reconsideration_reason else None,
            )
            self.lineage_path.parent.mkdir(parents=True, exist_ok=True)
            with self.lineage_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(node.model_dump(), sort_keys=True, default=str) + "\n")
                handle.flush()
            return node

    def list_nodes(self, *, symbol: str | None = None) -> list[StrategyLineageNode]:
        with self._lock():
            nodes = self._read_all_unlocked()
        if symbol:
            sym = symbol.upper()
            nodes = [n for n in nodes if n.symbol == sym]
        return nodes

    def summary_snapshot(self) -> dict[str, Any]:
        nodes = self.list_nodes()
        by_mutation: dict[str, int] = {}
        unique_specs: set[str] = set()
        unique_fingerprints: set[str] = set()
        duplicate_reconsiderations = 0
        seen_fp: set[str] = set()
        for n in nodes:
            by_mutation[n.mutation_type] = by_mutation.get(n.mutation_type, 0) + 1
            unique_specs.add(n.child_strategy_id)
            if n.canonical_experiment_fingerprint in seen_fp:
                duplicate_reconsiderations += 1
            seen_fp.add(n.canonical_experiment_fingerprint)
            unique_fingerprints.add(n.canonical_experiment_fingerprint)
        return {
            "total_edges": len(nodes),
            "unique_strategy_specs": len(unique_specs),
            "unique_experiment_fingerprints": len(unique_fingerprints),
            "duplicate_reconsiderations_logged": duplicate_reconsiderations,
            "counts_by_mutation": by_mutation,
            "recent_edges": [n.model_dump() for n in reversed(nodes[-15:])],
        }
