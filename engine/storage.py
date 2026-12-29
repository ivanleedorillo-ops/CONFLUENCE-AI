"""Validated, atomic research artifact storage rooted on the E: research drive."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd

# V2.0.0-rc2 bounded Windows NTFS atomic-replace & safe-read parameters
ATOMIC_REPLACE_MAX_ATTEMPTS: int = 8
ATOMIC_REPLACE_RETRY_DELAYS_SEC: tuple[float, ...] = (0.015, 0.025, 0.040, 0.060, 0.080, 0.110, 0.150)  # sum = 0.480s <= 0.500s
ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC: float = 0.500
SAFE_READ_MAX_ATTEMPTS: int = 3
SAFE_READ_RETRY_DELAYS_SEC: tuple[float, ...] = (0.020, 0.050)  # sum = 0.070s <= 0.120s
SAFE_READ_MAX_SLEEP_BUDGET_SEC: float = 0.120
TRANSIENT_WINDOWS_WINERRORS: frozenset[int] = frozenset({5, 32, 33})  # ACCESS_DENIED, SHARING_VIOLATION, LOCK_VIOLATION
STORAGE_TELEMETRY_LOG_REL_PATH = Path("logs/storage_reliability_events.jsonl")


def is_transient_windows_storage_error(exc: BaseException) -> bool:
    """Return True ONLY for Windows transient sharing/access/lock errors (WinError 5, 32, 33).

    Permanent non-transient errors (e.g., ENOSPC, FileNotFoundError, IsADirectoryError,
    write-protect WinError 19, privilege WinError 1314, or POSIX PermissionError without
    a Windows sharing/access winerror) return False and are never retried.
    """
    if not isinstance(exc, OSError):
        return False
    winerr = getattr(exc, "winerror", None)
    return winerr in TRANSIENT_WINDOWS_WINERRORS


REQUIRED_SUBDIRECTORIES: tuple[str, ...] = (
    "market_data/raw",
    "market_data/processed",
    "market_data/manifests",
    "market_data/quality_reports",
    "market_data/acquisition_checkpoints",
    "market_data/exposure_registry",
    "market_data/quarantined",
    "research_memory",
    "experiments",
    "strategies",
    "backtest_results",
    "trading_sessions",
    "trade_journal",
    "execution_events",
    "risk_reports",
    "checkpoints",
    "logs",
    "reports",
    "backups",
)

_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+\-.]*://")


class UnsafeStoragePathError(ValueError):
    """Raised when a path escapes the configured research data root or uses unsafe patterns."""


class ResearchStorage:
    """Manages safe, atomic persistence under E:\\CONFLUENCE-DATA (or test root)."""

    def __init__(self, data_root: str | Path) -> None:
        raw = str(data_root).strip()
        if not raw:
            raise UnsafeStoragePathError("Research data_root cannot be empty.")
        self.root = Path(raw).resolve()
        self._telemetry_lock = threading.Lock()
        self._telemetry: dict[str, Any] = {
            "atomic_replace_retries_total": 0,
            "atomic_replace_retry_recoveries_total": 0,
            "atomic_replace_retry_exhausted_total": 0,
            "atomic_replace_max_retry_delay_ms": 0.0,
            "checkpoint_write_failures_total": 0,
            "checkpoint_read_failures_total": 0,
            "last_successful_checkpoint_utc": None,
        }

    def _is_checkpoint_path(self, resolved: Path) -> bool:
        try:
            rel = resolved.relative_to(self.root)
            return bool(rel.parts) and rel.parts[0].lower() == "checkpoints"
        except ValueError:
            return False

    def _sanitized_artifact_label(self, resolved: Path) -> str:
        """Return a safe relative label without host drive letters or user paths."""
        try:
            return resolved.relative_to(self.root).as_posix()
        except ValueError:
            return resolved.name

    def _record_telemetry_event(self, event: dict[str, Any]) -> None:
        """Append a compact sanitized event ONLY on retries or failures (zero spam on normal writes)."""
        try:
            log_path = self.root / STORAGE_TELEMETRY_LOG_REL_PATH
            log_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(
                {
                    "occurred_at_utc": datetime.now(timezone.utc).isoformat(),
                    "pid": os.getpid(),
                    **event,
                },
                sort_keys=True,
                default=str,
            )
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            # Telemetry logging must never break primary storage behavior or recurse.
            pass

    def storage_telemetry_snapshot(self) -> dict[str, Any]:
        """Return sanitized in-process storage reliability telemetry."""
        with self._telemetry_lock:
            return {
                "atomic_replace_max_attempts": ATOMIC_REPLACE_MAX_ATTEMPTS,
                "atomic_replace_max_sleep_budget_ms": int(ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC * 1000),
                **dict(self._telemetry),
            }

    def load_persisted_telemetry_summary(self, *, max_recent_events: int = 10) -> dict[str, Any]:
        """Aggregate sanitized durable retry/failure events written across Engine A, Engine B, and API readers."""
        log_path = self.root / STORAGE_TELEMETRY_LOG_REL_PATH
        summary: dict[str, Any] = {
            "atomic_replace_retries_total": 0,
            "atomic_replace_retry_recoveries_total": 0,
            "atomic_replace_retry_exhausted_total": 0,
            "atomic_replace_max_retry_delay_ms": 0.0,
            "checkpoint_write_failures_total": 0,
            "checkpoint_read_failures_total": 0,
            "recent_events": [],
        }
        if not log_path.is_file():
            return summary
        recent: list[dict[str, Any]] = []
        try:
            for raw_line in log_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                ev_type = str(ev.get("event_type") or "")
                retries_used = int(ev.get("retries_used") or 0)
                max_delay = float(ev.get("max_retry_delay_ms") or 0.0)
                if ev_type == "atomic_replace_retry_recovered":
                    summary["atomic_replace_retries_total"] += retries_used
                    summary["atomic_replace_retry_recoveries_total"] += 1
                    summary["atomic_replace_max_retry_delay_ms"] = max(
                        summary["atomic_replace_max_retry_delay_ms"], max_delay
                    )
                elif ev_type == "atomic_replace_retry_exhausted":
                    summary["atomic_replace_retries_total"] += retries_used
                    summary["atomic_replace_retry_exhausted_total"] += 1
                    summary["atomic_replace_max_retry_delay_ms"] = max(
                        summary["atomic_replace_max_retry_delay_ms"], max_delay
                    )
                    if ev.get("is_checkpoint"):
                        summary["checkpoint_write_failures_total"] += 1
                elif ev_type == "checkpoint_write_permanent_failure":
                    if ev.get("is_checkpoint"):
                        summary["checkpoint_write_failures_total"] += 1
                elif ev_type == "checkpoint_read_failure":
                    summary["checkpoint_read_failures_total"] += 1
                recent.append(ev)
        except Exception:
            pass
        summary["recent_events"] = recent[-max_recent_events:]
        return summary

    def _replace_with_bounded_retry(
        self,
        tmp_path: Path,
        dest: Path,
        *,
        max_attempts: int = ATOMIC_REPLACE_MAX_ATTEMPTS,
        retry_delays: tuple[float, ...] = ATOMIC_REPLACE_RETRY_DELAYS_SEC,
        max_sleep_budget_sec: float = ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC,
        sleep_fn: Callable[[float], None] | None = None,
        replace_fn: Callable[[Path, Path], None] | None = None,
    ) -> dict[str, Any]:
        """Atomically replace `dest` with `tmp_path`, retrying ONLY transient Windows sharing/access errors.

        NEVER deletes `dest`, NEVER falls back to non-atomic direct writes, NEVER exceeds
        8 attempts or 500 ms cumulative retry sleep, and ALWAYS propagates unrecovered errors.
        """
        eff_max_attempts = max(1, min(int(max_attempts), ATOMIC_REPLACE_MAX_ATTEMPTS))
        eff_budget_sec = max(0.0, min(float(max_sleep_budget_sec), ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC))
        sleeper = sleep_fn or time.sleep
        replacer = replace_fn or os.replace
        is_cp = self._is_checkpoint_path(dest)
        retries_used = 0
        cumulative_sleep_sec = 0.0
        max_delay_ms = 0.0
        last_winerror: int | None = None

        for attempt in range(1, eff_max_attempts + 1):
            try:
                replacer(tmp_path, dest)
                now_iso = datetime.now(timezone.utc).isoformat()
                with self._telemetry_lock:
                    if is_cp:
                        self._telemetry["last_successful_checkpoint_utc"] = now_iso
                    if retries_used > 0:
                        self._telemetry["atomic_replace_retry_recoveries_total"] += 1
                        self._telemetry["atomic_replace_max_retry_delay_ms"] = max(
                            float(self._telemetry["atomic_replace_max_retry_delay_ms"]),
                            max_delay_ms,
                        )
                if retries_used > 0:
                    self._record_telemetry_event(
                        {
                            "event_type": "atomic_replace_retry_recovered",
                            "artifact": self._sanitized_artifact_label(dest),
                            "is_checkpoint": is_cp,
                            "attempts": attempt,
                            "retries_used": retries_used,
                            "total_sleep_ms": round(cumulative_sleep_sec * 1000.0, 3),
                            "max_retry_delay_ms": round(max_delay_ms, 3),
                            "last_winerror": last_winerror,
                        }
                    )
                return {
                    "attempts": attempt,
                    "retries_used": retries_used,
                    "total_sleep_ms": round(cumulative_sleep_sec * 1000.0, 3),
                    "max_retry_delay_ms": round(max_delay_ms, 3),
                }
            except OSError as exc:
                if not is_transient_windows_storage_error(exc):
                    with self._telemetry_lock:
                        if is_cp:
                            self._telemetry["checkpoint_write_failures_total"] += 1
                    self._record_telemetry_event(
                        {
                            "event_type": "checkpoint_write_permanent_failure",
                            "artifact": self._sanitized_artifact_label(dest),
                            "is_checkpoint": is_cp,
                            "attempts": attempt,
                            "retries_used": retries_used,
                            "error_class": type(exc).__name__,
                            "winerror": getattr(exc, "winerror", None),
                            "errno": getattr(exc, "errno", None),
                        }
                    )
                    raise

                last_winerror = getattr(exc, "winerror", None)
                remaining_budget = eff_budget_sec - cumulative_sleep_sec
                if attempt >= eff_max_attempts or remaining_budget <= 1e-9:
                    with self._telemetry_lock:
                        self._telemetry["atomic_replace_retry_exhausted_total"] += 1
                        if is_cp:
                            self._telemetry["checkpoint_write_failures_total"] += 1
                        self._telemetry["atomic_replace_max_retry_delay_ms"] = max(
                            float(self._telemetry["atomic_replace_max_retry_delay_ms"]),
                            max_delay_ms,
                        )
                    self._record_telemetry_event(
                        {
                            "event_type": "atomic_replace_retry_exhausted",
                            "artifact": self._sanitized_artifact_label(dest),
                            "is_checkpoint": is_cp,
                            "attempts": attempt,
                            "retries_used": retries_used,
                            "total_sleep_ms": round(cumulative_sleep_sec * 1000.0, 3),
                            "max_retry_delay_ms": round(max_delay_ms, 3),
                            "last_winerror": last_winerror,
                        }
                    )
                    raise

                delay_idx = min(attempt - 1, len(retry_delays) - 1)
                planned_delay = max(0.0, float(retry_delays[delay_idx]))
                actual_delay = min(planned_delay, remaining_budget)
                actual_delay_ms = round(actual_delay * 1000.0, 3)
                retries_used += 1
                max_delay_ms = max(max_delay_ms, actual_delay_ms)
                with self._telemetry_lock:
                    self._telemetry["atomic_replace_retries_total"] += 1
                    self._telemetry["atomic_replace_max_retry_delay_ms"] = max(
                        float(self._telemetry["atomic_replace_max_retry_delay_ms"]),
                        actual_delay_ms,
                    )
                sleeper(actual_delay)
                cumulative_sleep_sec += actual_delay

        raise RuntimeError("Unreachable atomic replace retry state.")

    def ensure_structure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for rel in REQUIRED_SUBDIRECTORIES:
            (self.root / rel).mkdir(parents=True, exist_ok=True)

    def resolve_safe_path(self, candidate: str | Path) -> Path:
        raw = str(candidate).strip()
        if not raw:
            raise UnsafeStoragePathError("Path cannot be empty.")
        if "\x00" in raw:
            raise UnsafeStoragePathError("Path contains forbidden null byte.")
        if _URI_SCHEME_RE.match(raw):
            raise UnsafeStoragePathError("URI schemes are forbidden in storage paths.")
        if raw.startswith("\\\\") or raw.startswith("//"):
            raise UnsafeStoragePathError("UNC network paths are forbidden in storage paths.")

        parts = re.split(r"[\\/]+", raw)
        if ".." in parts:
            raise UnsafeStoragePathError("Directory traversal segments ('..') are forbidden.")

        path_obj = Path(raw)
        target_raw = path_obj if path_obj.is_absolute() else (self.root / path_obj)
        resolved = target_raw.resolve()

        # On Windows Python 3.12, Path.resolve() may return a local extended-length prefix (\\?\C:\...)
        # when another process holds an exclusive lock on the file, or C:\$Extend\$Deleted\<id> if a
        # cross-process lock/atomic-replace file is mid-unlink in NTFS. Handle both safely while still
        # resolving the parent directory and verifying strict containment under self.root.
        if os.name == "nt":
            r_str = str(resolved)
            root_str = str(self.root)
            if r_str.startswith("\\\\?\\") and not r_str.upper().startswith("\\\\?\\UNC\\") and not root_str.startswith("\\\\?\\"):
                resolved = Path(r_str[4:])
                r_str = str(resolved)
            if "\\$EXTEND\\$DELETED\\" in r_str.upper() and not target_raw.is_symlink():
                parent_res = target_raw.parent.resolve()
                p_str = str(parent_res)
                if p_str.startswith("\\\\?\\") and not p_str.upper().startswith("\\\\?\\UNC\\") and not root_str.startswith("\\\\?\\"):
                    parent_res = Path(p_str[4:])
                resolved = parent_res / target_raw.name

        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise UnsafeStoragePathError(
                f"Resolved path [{resolved}] escapes configured research data root [{self.root}]."
            ) from exc

        if resolved == self.root:
            raise UnsafeStoragePathError("Target file path cannot be the data root directory itself.")

        return resolved

    @staticmethod
    def compute_sha256(file_path: Path) -> str:
        digest = hashlib.sha256()
        with file_path.open("rb") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def atomic_write_bytes(
        self,
        target: str | Path,
        payload: bytes,
        overwrite: bool = False,
        *,
        max_attempts: int = ATOMIC_REPLACE_MAX_ATTEMPTS,
        retry_delays: tuple[float, ...] = ATOMIC_REPLACE_RETRY_DELAYS_SEC,
        max_sleep_budget_sec: float = ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC,
        sleep_fn: Callable[[float], None] | None = None,
        replace_fn: Callable[[Path, Path], None] | None = None,
    ) -> Path:
        dest = self.resolve_safe_path(target)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if dest.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite existing research artifact [{dest}]. Pass overwrite=True explicitly if intended."
            )

        tmp_path = dest.parent / f".{dest.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            with tmp_path.open("wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            self._replace_with_bounded_retry(
                tmp_path,
                dest,
                max_attempts=max_attempts,
                retry_delays=retry_delays,
                max_sleep_budget_sec=max_sleep_budget_sec,
                sleep_fn=sleep_fn,
                replace_fn=replace_fn,
            )
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        return dest

    def atomic_write_json(self, target: str | Path, data: Any, overwrite: bool = False) -> Path:
        encoded = json.dumps(data, indent=2, sort_keys=True, default=str).encode("utf-8")
        return self.atomic_write_bytes(target, encoded, overwrite=overwrite)

    def read_json_safe(
        self,
        target: str | Path,
        *,
        max_attempts: int = SAFE_READ_MAX_ATTEMPTS,
        retry_delays: tuple[float, ...] = SAFE_READ_RETRY_DELAYS_SEC,
        max_sleep_budget_sec: float = SAFE_READ_MAX_SLEEP_BUDGET_SEC,
        sleep_fn: Callable[[float], None] | None = None,
        read_fn: Callable[[Path], str] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Read a JSON checkpoint safely with bounded Windows transient-error retries.

        NEVER fabricates data on failure; distinguishes missing vs transient exhaustion vs
        corrupted JSON vs general IO errors, and exposes file age when available.
        """
        dest = self.resolve_safe_path(target)
        is_cp = self._is_checkpoint_path(dest)
        now_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        eff_max_attempts = max(1, min(int(max_attempts), SAFE_READ_MAX_ATTEMPTS))
        eff_budget_sec = max(0.0, min(float(max_sleep_budget_sec), SAFE_READ_MAX_SLEEP_BUDGET_SEC))
        sleeper = sleep_fn or time.sleep
        reader = read_fn or (lambda p: p.read_text(encoding="utf-8"))

        file_mtime_utc: str | None = None
        age_seconds: float | None = None
        try:
            if dest.is_file():
                st = dest.stat()
                mtime_dt = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
                file_mtime_utc = mtime_dt.isoformat()
                age_seconds = round(max(0.0, (now_dt - mtime_dt).total_seconds()), 3)
            else:
                return {
                    "ok": False,
                    "available": False,
                    "status": "missing",
                    "data": None,
                    "attempts": 1,
                    "retries_used": 0,
                    "file_mtime_utc": None,
                    "age_seconds": None,
                    "error_category": None,
                }
        except OSError:
            pass

        retries_used = 0
        cumulative_sleep_sec = 0.0
        for attempt in range(1, eff_max_attempts + 1):
            try:
                raw_text = reader(dest)
                parsed = json.loads(raw_text)
                if not isinstance(parsed, dict):
                    raise ValueError("checkpoint_json_not_object")
                # Prefer embedded timestamp if newer/present while retaining file mtime
                ts_age = age_seconds
                for ts_key in ("last_tick_utc", "updated_at_utc", "last_heartbeat_utc"):
                    raw_ts = parsed.get(ts_key)
                    if isinstance(raw_ts, str) and raw_ts.strip():
                        try:
                            parsed_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).astimezone(timezone.utc)
                            ts_age = round(max(0.0, (now_dt - parsed_dt).total_seconds()), 3)
                            break
                        except Exception:
                            pass
                return {
                    "ok": True,
                    "available": True,
                    "status": "ok",
                    "data": parsed,
                    "attempts": attempt,
                    "retries_used": retries_used,
                    "file_mtime_utc": file_mtime_utc,
                    "age_seconds": ts_age,
                    "error_category": None,
                }
            except FileNotFoundError:
                return {
                    "ok": False,
                    "available": False,
                    "status": "missing",
                    "data": None,
                    "attempts": attempt,
                    "retries_used": retries_used,
                    "file_mtime_utc": None,
                    "age_seconds": None,
                    "error_category": None,
                }
            except (json.JSONDecodeError, ValueError):
                with self._telemetry_lock:
                    if is_cp:
                        self._telemetry["checkpoint_read_failures_total"] += 1
                self._record_telemetry_event(
                    {
                        "event_type": "checkpoint_read_failure",
                        "artifact": self._sanitized_artifact_label(dest),
                        "is_checkpoint": is_cp,
                        "attempts": attempt,
                        "retries_used": retries_used,
                        "error_category": "corrupted_json",
                    }
                )
                return {
                    "ok": False,
                    "available": False,
                    "status": "corrupted_json",
                    "data": None,
                    "attempts": attempt,
                    "retries_used": retries_used,
                    "file_mtime_utc": file_mtime_utc,
                    "age_seconds": age_seconds,
                    "error_category": "corrupted_json",
                }
            except OSError as exc:
                if is_transient_windows_storage_error(exc):
                    remaining_budget = eff_budget_sec - cumulative_sleep_sec
                    if attempt < eff_max_attempts and remaining_budget > 1e-9:
                        delay_idx = min(attempt - 1, len(retry_delays) - 1)
                        actual_delay = min(max(0.0, float(retry_delays[delay_idx])), remaining_budget)
                        retries_used += 1
                        sleeper(actual_delay)
                        cumulative_sleep_sec += actual_delay
                        continue
                    err_cat = "transient_read_exhausted"
                else:
                    err_cat = "io_error"
                with self._telemetry_lock:
                    if is_cp:
                        self._telemetry["checkpoint_read_failures_total"] += 1
                self._record_telemetry_event(
                    {
                        "event_type": "checkpoint_read_failure",
                        "artifact": self._sanitized_artifact_label(dest),
                        "is_checkpoint": is_cp,
                        "attempts": attempt,
                        "retries_used": retries_used,
                        "error_category": err_cat,
                        "winerror": getattr(exc, "winerror", None),
                    }
                )
                return {
                    "ok": False,
                    "available": False,
                    "status": err_cat,
                    "data": None,
                    "attempts": attempt,
                    "retries_used": retries_used,
                    "file_mtime_utc": file_mtime_utc,
                    "age_seconds": age_seconds,
                    "error_category": err_cat,
                }

        return {
            "ok": False,
            "available": False,
            "status": "transient_read_exhausted",
            "data": None,
            "attempts": eff_max_attempts,
            "retries_used": retries_used,
            "file_mtime_utc": file_mtime_utc,
            "age_seconds": age_seconds,
            "error_category": "transient_read_exhausted",
        }

    def atomic_write_parquet(
        self,
        df: pd.DataFrame,
        target: str | Path,
        overwrite: bool = False,
        compression: str = "snappy",
    ) -> Path:
        dest = self.resolve_safe_path(target)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if dest.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite existing dataset artifact [{dest}]."
            )

        tmp_path = dest.parent / f".{dest.stem[:48]}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            df.to_parquet(tmp_path, engine="pyarrow", index=False, compression=compression)
            self._replace_with_bounded_retry(tmp_path, dest)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        return dest

    def directory_usage_bytes(self, subdir: str | Path | None = None) -> int:
        """Compute total recursive disk usage in bytes under data_root (or a safe subdirectory)."""
        base = self.root if subdir is None else self.resolve_safe_path(subdir)
        if not base.exists():
            return 0
        total = 0
        for item in base.rglob("*"):
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
        return total

    def check_storage_quota(self, *, quota_mb: int, additional_bytes: int = 0) -> dict[str, Any]:
        """Verify storage usage against an explicit quota without ever increasing the quota."""
        used_bytes = self.directory_usage_bytes()
        quota_bytes = max(1, int(quota_mb)) * 1024 * 1024
        projected_bytes = used_bytes + max(0, int(additional_bytes))
        return {
            "used_bytes": used_bytes,
            "used_mb": round(used_bytes / (1024 * 1024), 3),
            "projected_bytes": projected_bytes,
            "projected_mb": round(projected_bytes / (1024 * 1024), 3),
            "quota_mb": int(quota_mb),
            "within_quota": projected_bytes <= quota_bytes,
            "remaining_bytes": max(0, quota_bytes - used_bytes),
            "remaining_mb": round(max(0, quota_bytes - used_bytes) / (1024 * 1024), 3),
        }

    def read_parquet(self, path: str | Path) -> pd.DataFrame:
        safe = self.resolve_safe_path(path)
        if not safe.is_file():
            raise FileNotFoundError(f"Dataset file not found: {safe}")
        return pd.read_parquet(safe, engine="pyarrow")

    def save_market_dataset(
        self,
        *,
        raw_df: pd.DataFrame,
        processed_df: pd.DataFrame,
        symbol: str,
        timeframe: str,
        source: str,
        validation_report: dict[str, Any],
        provenance: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist raw and processed OHLCV Parquet datasets separately with checksums and metadata."""
        self.ensure_structure()
        sym = symbol.upper().strip()
        tf = timeframe.upper().strip()

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        period_start = pd.Timestamp(processed_df["timestamp_utc"].iloc[0]).tz_convert("UTC")
        period_end = pd.Timestamp(processed_df["timestamp_utc"].iloc[-1]).tz_convert("UTC")
        window_tag = f"{period_start.strftime('%Y%m%d')}_{period_end.strftime('%Y%m%d')}"

        base_name = f"{sym}_{tf}_{window_tag}_{stamp}"
        raw_parquet = self.atomic_write_parquet(raw_df, Path("market_data/raw") / f"{base_name}_raw.parquet")
        processed_parquet = self.atomic_write_parquet(
            processed_df, Path("market_data/processed") / f"{base_name}.parquet"
        )

        raw_sha256 = self.compute_sha256(raw_parquet)
        processed_sha256 = self.compute_sha256(processed_parquet)

        manifest: dict[str, Any] = {
            "symbol": sym,
            "timeframe": tf,
            "source": source,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "raw_bar_count": int(len(raw_df)),
            "bar_count": int(len(processed_df)),
            "raw_path": str(raw_parquet),
            "raw_sha256": raw_sha256,
            "storage_path": str(processed_parquet),
            "sha256": processed_sha256,
            "validation": validation_report,
            "provenance": provenance,
            "saved_at_utc": datetime.now(timezone.utc).isoformat(),
            "research_only": True,
        }

        raw_meta = self.atomic_write_json(Path("market_data/raw") / f"{base_name}_raw.meta.json", manifest)
        processed_meta = self.atomic_write_json(Path("market_data/processed") / f"{base_name}.meta.json", manifest)

        manifest["raw_meta_path"] = str(raw_meta)
        manifest["processed_meta_path"] = str(processed_meta)
        return manifest
