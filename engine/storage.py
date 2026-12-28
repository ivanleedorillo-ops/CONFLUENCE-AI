"""Validated, atomic research artifact storage rooted on the E: research drive."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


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

    def atomic_write_bytes(self, target: str | Path, payload: bytes, overwrite: bool = False) -> Path:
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
            os.replace(tmp_path, dest)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

        return dest

    def atomic_write_json(self, target: str | Path, data: Any, overwrite: bool = False) -> Path:
        encoded = json.dumps(data, indent=2, sort_keys=True, default=str).encode("utf-8")
        return self.atomic_write_bytes(target, encoded, overwrite=overwrite)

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
            os.replace(tmp_path, dest)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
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
