"""Active-process-safe worker locking, Windows PID-reuse detection, and independent heartbeat thread.

SAFETY INVARIANTS:
  - Lock ownership requires (owner_id, hostname, pid, process_create_time).
  - Stale-lock reclamation verifies OS process identity (NOT merely elapsed heartbeat age).
  - Accounts for Windows PID reuse via Win32 GetProcessTimes() exact 100ns creation timestamps.
  - Fails CLOSED when process liveness/identity cannot be reliably verified (never steals a potentially active lock).
  - Only the current owner_id can refresh or release a lock (an old worker can never overwrite or delete a newer owner's lock).
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

if os.name == "nt":
    import ctypes.wintypes

from engine.storage import ResearchStorage

ProcessIdentityState = Literal["alive", "dead", "pid_reused", "unverifiable"]

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_INVALID_PARAMETER = 87
_ERROR_ACCESS_DENIED = 5

if os.name == "nt":
    class _FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", ctypes.wintypes.DWORD),
            ("dwHighDateTime", ctypes.wintypes.DWORD),
        ]

    def _filetime_to_int(ft: _FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def get_process_creation_time(pid: int) -> tuple[bool | None, int | None]:
    """Query OS for process liveness and exact creation timestamp.

    Returns (is_alive, creation_time_ticks):
      - (True, ticks): verified alive with exact creation identity.
      - (False, None): verified dead / exited.
      - (None, None): unverifiable (e.g. access denied or unsupported OS error -> caller MUST fail closed!).
    """
    if pid <= 0:
        return False, None

    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.get_last_error()
            if err == _ERROR_INVALID_PARAMETER:
                return False, None
            if err == _ERROR_ACCESS_DENIED:
                # Process exists under higher privilege; we cannot verify creation time -> fail closed!
                return None, None
            return None, None
        try:
            exit_code = ctypes.wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return None, None
            if int(exit_code.value) != _STILL_ACTIVE:
                return False, None

            ct = _FILETIME()
            et = _FILETIME()
            kt = _FILETIME()
            ut = _FILETIME()
            if not kernel32.GetProcessTimes(
                handle,
                ctypes.byref(ct),
                ctypes.byref(et),
                ctypes.byref(kt),
                ctypes.byref(ut),
            ):
                return None, None
            return True, _filetime_to_int(ct)
        finally:
            kernel32.CloseHandle(handle)

    # POSIX fallback
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False, None
    except PermissionError:
        return None, None
    except OSError:
        return None, None

    proc_stat = Path(f"/proc/{pid}/stat")
    if proc_stat.is_file():
        try:
            fields = proc_stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()
            return True, int(fields[19])  # starttime in clock ticks
        except Exception:  # noqa: BLE001
            return None, None
    return None, None


def get_current_process_identity() -> tuple[str, int, int | None]:
    """Return (hostname, pid, process_create_time) for the current Python process."""
    pid = os.getpid()
    alive, create_time = get_process_creation_time(pid)
    return socket.gethostname(), pid, create_time if alive else None


def verify_process_ownership(
    *,
    hostname: str | None,
    pid: int | None,
    expected_create_time: int | None,
    probe_fn: Callable[[int], tuple[bool | None, int | None]] = get_process_creation_time,
) -> ProcessIdentityState:
    """Verify whether the process recorded in a lock is still the exact same live owner.

    Handles Windows PID reuse: if `pid` is alive but its OS creation timestamp differs from
    `expected_create_time`, returns `'pid_reused'` (original owner is confirmed dead).
    If identity cannot be established (remote host, missing creation time on a live PID, or OS
    access error), returns `'unverifiable'` so callers FAIL CLOSED.
    """
    if pid is None or int(pid) <= 0:
        return "unverifiable"
    local_host = socket.gethostname()
    if hostname and hostname != local_host:
        return "unverifiable"

    is_alive, actual_create_time = probe_fn(int(pid))
    if is_alive is False:
        return "dead"
    if is_alive is None:
        return "unverifiable"

    # Process PID is currently alive -> must verify exact creation time to defeat PID reuse!
    if expected_create_time is None or actual_create_time is None:
        return "unverifiable"
    if int(actual_create_time) != int(expected_create_time):
        return "pid_reused"
    return "alive"


@dataclass
class WorkerLockRecord:
    owner_id: str
    worker_id: str
    hostname: str
    pid: int
    process_create_time: int | None
    job_id: str | None
    acquired_at_utc: str
    heartbeat_utc: str


class LockOwnershipError(RuntimeError):
    """Raised when a lock is held by a live/unverifiable owner or an outdated owner tries to modify it."""


class WorkerLockManager:
    """Owner-verified, PID-reuse-safe single-worker lock manager."""

    LOCK_REL_PATH = Path("checkpoints/worker.lock")

    def __init__(
        self,
        storage: ResearchStorage,
        *,
        probe_fn: Callable[[int], tuple[bool | None, int | None]] = get_process_creation_time,
    ) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self._probe_fn = probe_fn
        self._thread_lock = threading.Lock()

    def lock_path(self) -> Path:
        return self.storage.resolve_safe_path(self.LOCK_REL_PATH)

    def _read_lock_unlocked(self) -> dict[str, Any] | None:
        lp = self.lock_path()
        if not lp.is_file():
            return None
        try:
            raw = json.loads(lp.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def inspect(self, *, stale_after_seconds: float = 120.0) -> dict[str, Any]:
        lp = self.lock_path()
        if not lp.is_file():
            return {
                "locked": False,
                "stale_heartbeat": False,
                "reclaimable": False,
                "process_state": None,
                "age_seconds": 0.0,
                "details": None,
            }
        details = self._read_lock_unlocked() or {}
        hb_raw = details.get("heartbeat_utc") or details.get("acquired_at_utc")
        age_s = 0.0
        if isinstance(hb_raw, str) and hb_raw:
            try:
                hb_dt = datetime.fromisoformat(hb_raw.replace("Z", "+00:00"))
                age_s = max(0.0, (datetime.now(timezone.utc) - hb_dt).total_seconds())
            except Exception:  # noqa: BLE001
                age_s = max(0.0, time.time() - lp.stat().st_mtime)
        else:
            age_s = max(0.0, time.time() - lp.stat().st_mtime)

        proc_state = verify_process_ownership(
            hostname=details.get("hostname"),
            pid=details.get("pid"),
            expected_create_time=details.get("process_create_time"),
            probe_fn=self._probe_fn,
        )
        stale_hb = age_s >= float(stale_after_seconds)
        # Reclaim ONLY when the recorded owner process is proven dead or PID-reused!
        # An active live process (even with a stale heartbeat) or an unverifiable process is NEVER reclaimed.
        reclaimable = proc_state in ("dead", "pid_reused")
        return {
            "locked": True,
            "stale_heartbeat": stale_hb,
            "reclaimable": reclaimable,
            "process_state": proc_state,
            "age_seconds": round(age_s, 2),
            "details": details,
        }

    def try_reclaim_dead_lock(self, *, stale_after_seconds: float = 120.0) -> tuple[bool, dict[str, Any]]:
        """Reclaim a lock ONLY if its recorded process identity is proven dead or PID-reused. Fails closed otherwise."""
        with self._thread_lock:
            info = self.inspect(stale_after_seconds=stale_after_seconds)
            if not info["locked"]:
                return False, info
            if not info["reclaimable"]:
                return False, info
            # Double-check owner_id hasn't swapped before removing
            expected_owner = (info.get("details") or {}).get("owner_id")
            cur = self._read_lock_unlocked()
            if cur is None:
                return False, info
            if expected_owner is not None and cur.get("owner_id") != expected_owner:
                return False, self.inspect(stale_after_seconds=stale_after_seconds)
            try:
                self.lock_path().unlink(missing_ok=True)
                return True, info
            except OSError:
                return False, info

    def acquire(
        self,
        *,
        worker_id: str,
        job_id: str | None = None,
        owner_id: str | None = None,
        stale_after_seconds: float = 120.0,
    ) -> WorkerLockRecord:
        """Atomically acquire single-worker lock. Fails closed if an active or unverifiable owner holds it."""
        lp = self.lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        resolved_owner = owner_id or f"own-{uuid.uuid4().hex[:12]}"
        hostname, pid, create_time = get_current_process_identity()
        now_iso = datetime.now(timezone.utc).isoformat()
        rec = WorkerLockRecord(
            owner_id=resolved_owner,
            worker_id=worker_id,
            hostname=hostname,
            pid=pid,
            process_create_time=create_time,
            job_id=job_id,
            acquired_at_utc=now_iso,
            heartbeat_utc=now_iso,
        )

        for _ in range(2):
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, json.dumps(asdict(rec), indent=2, sort_keys=True).encode("utf-8"))
                    os.fsync(fd)
                finally:
                    os.close(fd)
                return rec
            except FileExistsError:
                reclaimed, info = self.try_reclaim_dead_lock(stale_after_seconds=stale_after_seconds)
                if reclaimed:
                    continue
                proc_state = info.get("process_state")
                age_s = info.get("age_seconds")
                existing_owner = (info.get("details") or {}).get("owner_id")
                raise LockOwnershipError(
                    f"Single-worker lock held by owner [{existing_owner}] "
                    f"(process_state={proc_state}, heartbeat_age={age_s}s); refusing to steal active/unverifiable lock."
                )

        raise LockOwnershipError("Failed to acquire single-worker lock after reclaiming dead lock.")

    def refresh_heartbeat(self, owner_id: str, *, job_id: str | None = None) -> str | None:
        """Refresh lock heartbeat ONLY if `owner_id` still owns the lock (old owners can never clobber new owners)."""
        with self._thread_lock:
            cur = self._read_lock_unlocked()
            if not cur or cur.get("owner_id") != owner_id:
                return None
            now_iso = datetime.now(timezone.utc).isoformat()
            cur["heartbeat_utc"] = now_iso
            if job_id is not None:
                cur["job_id"] = job_id
            # Re-verify ownership right before atomic replacement
            cur_check = self._read_lock_unlocked()
            if not cur_check or cur_check.get("owner_id") != owner_id:
                return None
            self.storage.atomic_write_json(self.LOCK_REL_PATH, cur, overwrite=True)
            return now_iso

    def release(self, owner_id: str) -> bool:
        """Release lock ONLY if `owner_id` is the current lock owner."""
        with self._thread_lock:
            cur = self._read_lock_unlocked()
            if not cur or cur.get("owner_id") != owner_id:
                return False
            try:
                self.lock_path().unlink(missing_ok=True)
                return True
            except OSError:
                return False


class LockHeartbeatThread:
    """Lightweight daemon heartbeat loop that keeps lock & worker heartbeat fresh during slow HTTP calls."""

    def __init__(
        self,
        *,
        lock_manager: WorkerLockManager,
        owner_id: str,
        job_id: str | None = None,
        interval_seconds: float = 5.0,
        on_beat: Callable[[str], None] | None = None,
    ) -> None:
        self._lock_manager = lock_manager
        self._owner_id = owner_id
        self._job_id = job_id
        self._interval = max(0.05, float(interval_seconds))
        self._on_beat = on_beat
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.beat_count: int = 0

    def _run(self) -> None:
        while not self._stop_event.wait(self._interval):
            try:
                hb = self._lock_manager.refresh_heartbeat(self._owner_id, job_id=self._job_id)
                if hb is None:
                    # Lock lost or released -> terminate heartbeat immediately
                    break
                self.beat_count += 1
                if self._on_beat is not None:
                    self._on_beat(hb)
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"confluence-hb-{self._owner_id[-6:]}",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout_seconds: float = 3.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout_seconds)

    def is_alive(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())
