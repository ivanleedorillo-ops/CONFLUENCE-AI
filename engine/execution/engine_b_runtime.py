"""V1.9.4 Observable Engine B 13-State Workload Lifecycle & Operator Control Store.

Implements the exact Section 6.1 Engine B workload lifecycle:
  IDLE | QUEUED | PREPARING_DATA | VALIDATING_DATA | BACKTESTING | ANALYZING |
  REVIEWING | RECORDING_EVIDENCE | PROPOSING_HYPOTHESIS | CHECKPOINTING |
  COMPLETED | FAILED | PAUSED

Provides durable pause, resume, cancel, checkpoint, and crash-recovery metadata
while keeping Engine B strictly bounded and isolated from broker execution.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from engine.storage import ResearchStorage


class EngineBWorkloadState(str, Enum):
    """Exact V1.9.4 Section 6.1 observable Engine B workload lifecycle."""

    IDLE = "IDLE"
    QUEUED = "QUEUED"
    PREPARING_DATA = "PREPARING_DATA"
    VALIDATING_DATA = "VALIDATING_DATA"
    BACKTESTING = "BACKTESTING"
    ANALYZING = "ANALYZING"
    REVIEWING = "REVIEWING"
    RECORDING_EVIDENCE = "RECORDING_EVIDENCE"
    PROPOSING_HYPOTHESIS = "PROPOSING_HYPOTHESIS"
    CHECKPOINTING = "CHECKPOINTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"


# V1.9.4 Section 6.5 proposed provider governance ceilings (governance bounds, NOT external approval)
V194_PROVIDER_GOVERNANCE_CEILINGS: dict[str, Any] = {
    "default_provider": "local_deterministic",
    "supported_providers": ["local_deterministic", "nvidia_nim"],
    "external_nvidia_enabled_by_default": False,
    "max_requests_per_authorized_job": 5,
    "max_tokens_per_authorized_job": 12000,
    "max_requests_per_utc_day": 25,
    "max_tokens_per_utc_day": 50000,
    "automatic_retries": 0,
    "requires_single_job_grant": True,
    "requires_explicit_data_transmission_approval": True,
    "prohibits_protected_holdout_transmission": True,
    "prohibits_secret_transmission": True,
}


class EngineBControlStore:
    """Durable control & lifecycle state for Engine B (pause, resume, cancel, checkpoint)."""

    CONTROL_REL_PATH = Path("checkpoints/engine_b_control.json")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._path = self.storage.resolve_safe_path(self.CONTROL_REL_PATH)

    def load(self) -> dict[str, Any]:
        if not self._path.is_file():
            return {
                "schema_version": 1,
                "paused": False,
                "pause_reason": None,
                "cancel_requested_job_id": None,
                "workload_state": EngineBWorkloadState.IDLE.value,
                "active_task_id": None,
                "active_task_summary": None,
                "last_completed_task_id": None,
                "last_completed_at_utc": None,
                "last_failure_reason": None,
                "transition_history": [],
                "updated_at_utc": None,
            }
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {
            "schema_version": 1,
            "paused": True,
            "pause_reason": "corrupted_control_file_fail_closed",
            "cancel_requested_job_id": None,
            "workload_state": EngineBWorkloadState.PAUSED.value,
            "active_task_id": None,
            "active_task_summary": None,
            "last_completed_task_id": None,
            "last_completed_at_utc": None,
            "last_failure_reason": "corrupted_control_file_fail_closed",
            "transition_history": [],
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def _save(self, data: dict[str, Any]) -> dict[str, Any]:
        data["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.storage.atomic_write_json(self.CONTROL_REL_PATH, data, overwrite=True)
        return data

    def set_state(
        self,
        state: EngineBWorkloadState,
        *,
        task_id: str | None = None,
        summary: str | None = None,
        failure_reason: str | None = None,
    ) -> dict[str, Any]:
        data = self.load()
        now_iso = datetime.now(timezone.utc).isoformat()
        prev = data.get("workload_state", EngineBWorkloadState.IDLE.value)
        data["workload_state"] = state.value
        if task_id is not None:
            data["active_task_id"] = task_id
        if summary is not None:
            data["active_task_summary"] = summary
        if state is EngineBWorkloadState.COMPLETED:
            data["last_completed_task_id"] = task_id or data.get("active_task_id")
            data["last_completed_at_utc"] = now_iso
            data["active_task_id"] = None
            data["last_failure_reason"] = None
        elif state is EngineBWorkloadState.FAILED:
            data["last_failure_reason"] = failure_reason or "unspecified_error"
            data["active_task_id"] = None
        elif state is EngineBWorkloadState.IDLE:
            data["active_task_id"] = None

        if prev != state.value:
            hist = list(data.get("transition_history") or [])
            hist.append(
                {
                    "from": prev,
                    "to": state.value,
                    "task_id": task_id,
                    "at_utc": now_iso,
                    "summary": summary,
                }
            )
            data["transition_history"] = hist[-40:]
        return self._save(data)

    def pause(self, reason: str = "operator_paused") -> dict[str, Any]:
        data = self.load()
        data["paused"] = True
        data["pause_reason"] = reason
        data["workload_state"] = EngineBWorkloadState.PAUSED.value
        hist = list(data.get("transition_history") or [])
        hist.append({"from": data.get("workload_state"), "to": "PAUSED", "at_utc": datetime.now(timezone.utc).isoformat(), "summary": reason})
        data["transition_history"] = hist[-40:]
        return self._save(data)

    def resume(self, reason: str = "operator_resumed") -> dict[str, Any]:
        data = self.load()
        data["paused"] = False
        data["pause_reason"] = None
        data["workload_state"] = EngineBWorkloadState.IDLE.value
        hist = list(data.get("transition_history") or [])
        hist.append({"from": "PAUSED", "to": "IDLE", "at_utc": datetime.now(timezone.utc).isoformat(), "summary": reason})
        data["transition_history"] = hist[-40:]
        return self._save(data)

    def request_cancel(self, job_id: str) -> dict[str, Any]:
        data = self.load()
        data["cancel_requested_job_id"] = job_id
        return self._save(data)

    def clear_cancel(self) -> dict[str, Any]:
        data = self.load()
        data["cancel_requested_job_id"] = None
        return self._save(data)
