"""V1.9.4 Local Hardware Resource Guard for 16 GB Windows PC Operation (Section 10).

NON-NEGOTIABLE DESIGN RULES:
- Targets a local Windows PC (~16 GB RAM) without Docker, cloud DBs, VPS, or local LLMs.
- Prioritizes Engine A market supervision and broker reconciliation responsiveness.
- Applies bounded Engine B workloads (configurable CPU concurrency, bounded RAM, bounded
  queue depth, chunked Parquet processing).
- Under excessive resource pressure:
  1. Pause/throttle Engine B historical research workloads.
  2. Preserve Engine A observation and reconciliation responsiveness.
  3. Preserve journals and durable checkpoints.
  4. Reject new execution if runtime integrity cannot be maintained.
- Never claims continuous operation while the PC is sleeping, shut down, or disconnected.
"""

from __future__ import annotations

import ctypes
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def sample_host_memory_mb() -> dict[str, float | None]:
    """Read real Windows physical RAM telemetry via kernel32 GlobalMemoryStatusEx (zero external deps)."""
    if os.name == "nt":
        try:
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total_mb = round(stat.ullTotalPhys / (1024 * 1024), 1)
                avail_mb = round(stat.ullAvailPhys / (1024 * 1024), 1)
                used_pct = round(float(stat.dwMemoryLoad), 1)
                return {
                    "total_ram_mb": total_mb,
                    "available_ram_mb": avail_mb,
                    "ram_used_pct": used_pct,
                }
        except Exception:
            pass
    # POSIX / Linux CI fallback via /proc/meminfo
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            vals: dict[str, float] = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                parts = line.split(":")
                if len(parts) == 2:
                    num = parts[1].strip().split()[0]
                    vals[parts[0].strip()] = float(num) / 1024.0
            total = vals.get("MemTotal")
            avail = vals.get("MemAvailable") or vals.get("MemFree")
            if total and avail is not None:
                used_pct = round(((total - avail) / total) * 100.0, 1)
                return {
                    "total_ram_mb": round(total, 1),
                    "available_ram_mb": round(avail, 1),
                    "ram_used_pct": used_pct,
                }
        except Exception:
            pass
    return {"total_ram_mb": None, "available_ram_mb": None, "ram_used_pct": None}


@dataclass(frozen=True)
class LocalResourcePolicy:
    """Bounded local-hardware execution caps tuned for 16 GB Windows PCs."""

    pause_engine_b_ram_pct: float = 82.0
    reject_execution_ram_pct: float = 92.0
    min_available_ram_mb_engine_b: float = 1536.0
    min_available_ram_mb_execution: float = 768.0
    min_free_disk_mb: float = 1024.0
    max_engine_b_cpu_workers: int = 1
    max_research_queue_depth: int = 20
    parquet_chunk_rows: int = 50000


class LocalHardwareResourceGuard:
    """Evaluates live host RAM/disk pressure and enforces Engine A priority over Engine B."""

    def __init__(
        self,
        *,
        data_root: Path,
        policy: LocalResourcePolicy | None = None,
        memory_sampler: Any | None = None,
    ) -> None:
        self.data_root = Path(data_root)
        self.policy = policy or LocalResourcePolicy()
        self._sample_mem = memory_sampler or sample_host_memory_mb

    def evaluate(self) -> dict[str, Any]:
        mem = self._sample_mem()
        ram_pct = mem.get("ram_used_pct")
        avail_mb = mem.get("available_ram_mb")
        total_mb = mem.get("total_ram_mb")

        disk_free_mb: float | None = None
        try:
            target = self.data_root if self.data_root.exists() else self.data_root.parent
            du = shutil.disk_usage(target)
            disk_free_mb = round(du.free / (1024 * 1024), 1)
        except Exception:
            disk_free_mb = None

        reasons_pause_b: list[str] = []
        reasons_reject_exec: list[str] = []

        if ram_pct is not None and ram_pct >= self.policy.pause_engine_b_ram_pct:
            reasons_pause_b.append(
                f"ram_used_pct_high:{ram_pct:.1f}%>={self.policy.pause_engine_b_ram_pct:.1f}%"
            )
        if avail_mb is not None and avail_mb < self.policy.min_available_ram_mb_engine_b:
            reasons_pause_b.append(
                f"available_ram_low_for_research:{avail_mb:.1f}MB<{self.policy.min_available_ram_mb_engine_b:.1f}MB"
            )
        if ram_pct is not None and ram_pct >= self.policy.reject_execution_ram_pct:
            reasons_reject_exec.append(
                f"ram_critical_runtime_integrity:{ram_pct:.1f}%>={self.policy.reject_execution_ram_pct:.1f}%"
            )
        if avail_mb is not None and avail_mb < self.policy.min_available_ram_mb_execution:
            reasons_reject_exec.append(
                f"available_ram_critical:{avail_mb:.1f}MB<{self.policy.min_available_ram_mb_execution:.1f}MB"
            )
        if disk_free_mb is not None and disk_free_mb < self.policy.min_free_disk_mb:
            reasons_pause_b.append(f"disk_free_low:{disk_free_mb:.1f}MB<{self.policy.min_free_disk_mb:.1f}MB")
            reasons_reject_exec.append(f"disk_free_critical:{disk_free_mb:.1f}MB<{self.policy.min_free_disk_mb:.1f}MB")

        pressure_level = "normal"
        if reasons_reject_exec:
            pressure_level = "critical"
        elif reasons_pause_b:
            pressure_level = "elevated"

        return {
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "cpu_logical_cores": os.cpu_count() or 1,
            "total_ram_mb": total_mb,
            "available_ram_mb": avail_mb,
            "ram_used_pct": ram_pct,
            "disk_free_mb": disk_free_mb,
            "pressure_level": pressure_level,
            "pause_engine_b_recommended": len(reasons_pause_b) > 0,
            "reject_new_execution": len(reasons_reject_exec) > 0,
            "engine_b_pause_reasons": reasons_pause_b,
            "execution_rejection_reasons": reasons_reject_exec,
            "policy": {
                "pause_engine_b_ram_pct": self.policy.pause_engine_b_ram_pct,
                "reject_execution_ram_pct": self.policy.reject_execution_ram_pct,
                "min_available_ram_mb_engine_b": self.policy.min_available_ram_mb_engine_b,
                "min_available_ram_mb_execution": self.policy.min_available_ram_mb_execution,
                "min_free_disk_mb": self.policy.min_free_disk_mb,
                "max_engine_b_cpu_workers": self.policy.max_engine_b_cpu_workers,
                "max_research_queue_depth": self.policy.max_research_queue_depth,
                "parquet_chunk_rows": self.policy.parquet_chunk_rows,
            },
            "local_pc_sleep_caveat": (
                "Local engines do NOT continue executing while the Windows PC is asleep, shut down, or disconnected."
            ),
        }
