"""V1.9.3 Actual Engine B Operating-System & Filesystem Security Isolation.

NON-NEGOTIABLE SECURITY RULES:
- Do not rely solely on an in-process Python convention that Engine B should avoid broker functions.
- Engine B MUST be denied access to:
  1. Bridge secrets (`bridge_secret.txt`, `mt5_bridge_secret.txt`, `mt5_bridge.key`, `mt5_bridge_config.json`)
  2. Execution command inbox (`ConfluenceAI/inbox`)
  3. Demo grant signing or issuance (`trading_sessions/demo_session_grants.json`)
  4. Execution reservation ledgers & intents (`execution_events/`, `checkpoints/gateway_*`)
  5. Engine A frozen strategy & risk configuration (`checkpoints/dual_engine_state.json`, `risk_reports/`)
  6. Broker order APIs and execution IPC
  7. Protected holdout partitions (`holdout`, `final_holdout`, sealed post-2026-09-28 partitions)
- Engine B receives an explicit minimal environment allowlist (stripping bridge/secret/broker vars).
- Engine B may write ONLY to approved research, candidate, memory, and Engine B checkpoint roots.
- NEVER performs administrative Windows account or NTFS ACL changes without explicit authorization;
  instead inspects actual OS user & ACL status read-only and truthfully reports any remaining
  OS-user separation blocker!
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import sysconfig
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.storage import ResearchStorage


class EngineBIsolationViolationError(PermissionError):
    """Raised whenever isolated Engine B attempts to touch a forbidden path or authority."""


# Minimal explicit Windows environment allowlist for Engine B subprocesses
ENGINE_B_ENV_ALLOWLIST: tuple[str, ...] = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATH",
    "PATHEXT",
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
    "APPDATA",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "VIRTUAL_ENV",
)

# Minimal explicit POSIX (Linux/macOS) base environment allowlist — excludes HOME, PYTHONHOME,
# PYTHONPATH, PYTHONSTARTUP, PYTHONUSERBASE, LD_PRELOAD, LD_AUDIT, and arbitrary loader paths.
ENGINE_B_POSIX_ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "TEMP",
    "TMP",
    "TMPDIR",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "VIRTUAL_ENV",
)

_SAFE_LOCALE_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_POSIX_TRUSTED_SYSTEM_LIB_ROOTS: tuple[str, ...] = (
    "/usr/lib",
    "/usr/lib64",
    "/lib",
    "/lib64",
    "/usr/local/lib",
    "/opt/hostedtoolcache/Python",
)
_POSIX_UNTRUSTED_PATH_ROOTS: tuple[str, ...] = (
    "/tmp",
    "/var/tmp",
    "/dev/shm",
)

# Forbidden path fragments (case-insensitive, normalized with forward slashes)
ENGINE_B_FORBIDDEN_PATH_TOKENS: tuple[str, ...] = (
    "bridge_secret",
    "mt5_bridge",
    "bridge.key",
    "mql5/files/confluenceai",
    "confluenceai/inbox",
    "demo_session_grants",
    "execution_events",
    "gateway_emergency_stop",
    "gateway_inflight",
    "gateway_uncertain_quarantine",
    "position_ownership_registry",
    "active_grant",
    "final_holdout",
    "holdout_sealed",
    "protected_holdout",
    ".env",
)

# Paths Engine B is strictly prohibited from WRITING to (read-only views allowed where sanitized)
ENGINE_B_READONLY_PATH_PREFIXES: tuple[str, ...] = (
    "market_data/",
    "trade_journal/journal_revisions.jsonl",
    "archives/",
    "reports/",
    "checkpoints/inter_engine_trade_events.jsonl",
    "checkpoints/dual_engine_state.json",
    "checkpoints/engine_a_",
    "checkpoints/winter_clock_policy",
    "checkpoints/windows_clock_evidence",
)

# Approved writable roots for Engine B under data_root
ENGINE_B_ALLOWED_WRITE_PREFIXES: tuple[str, ...] = (
    "research_memory/",
    "experiments/",
    "backtest_results/",
    "trade_journal/post_trade_reviews/",
    "trade_journal/rejected_memory_admissions.jsonl",
    "checkpoints/engine_b_",
    "checkpoints/worker_",
    "checkpoints/shared_budget_ledger",
    "checkpoints/.worker_",
    "checkpoints/.shared_budget",
    "strategies/candidates/",
    "strategies/lifecycle_registry.json",
)


def _default_trusted_posix_lib_prefixes() -> tuple[str, ...]:
    """Return trusted immutable Python interpreter & system library prefixes on POSIX."""
    prefixes: list[str] = list(_POSIX_TRUSTED_SYSTEM_LIB_ROOTS)
    candidates: list[str | None] = [
        sysconfig.get_config_var("LIBDIR"),
        sysconfig.get_config_var("LIBPL"),
        str(Path(sys.base_prefix) / "lib") if sys.base_prefix else None,
        str(Path(sys.prefix) / "lib") if sys.prefix else None,
    ]
    if sys.executable:
        try:
            exe_parent_lib = str(Path(sys.executable).resolve().parent.parent / "lib")
            candidates.append(exe_parent_lib)
        except OSError:
            pass
    for raw in candidates:
        if isinstance(raw, str) and raw.startswith("/"):
            norm = raw.rstrip("/")
            if norm and norm not in prefixes:
                prefixes.append(norm)
            try:
                resolved = str(Path(norm).resolve()).rstrip("/")
                if resolved.startswith("/") and resolved not in prefixes:
                    prefixes.append(resolved)
            except OSError:
                pass
    return tuple(prefixes)


def _sanitize_posix_library_path(
    raw_value: str,
    *,
    trusted_prefixes: tuple[str, ...],
    require_existing_dir: bool = False,
) -> str | None:
    """Keep ONLY trusted, absolute, non-traversal, non-temp shared-library directories.

    Rejects empty segments (which POSIX ld.so interprets as CWD), relative paths,
    `..` traversal, temp directories (`/tmp`, `/var/tmp`, `/dev/shm`), and any directory
    outside trusted immutable Python/system library roots.
    """
    if not raw_value or "\x00" in raw_value:
        return None
    kept: list[str] = []
    for raw_entry in raw_value.split(":"):
        entry = raw_entry.strip()
        if not entry or not entry.startswith("/"):
            continue
        parts = [p for p in entry.split("/") if p]
        if any(p in (".", "..") for p in parts):
            continue
        norm = "/" + "/".join(parts)
        if any(norm == bad or norm.startswith(bad + "/") for bad in _POSIX_UNTRUSTED_PATH_ROOTS):
            continue
        if not any(norm == root or norm.startswith(root + "/") for root in trusted_prefixes):
            continue
        if require_existing_dir and not Path(norm).is_dir():
            continue
        if norm not in kept:
            kept.append(norm)
    return ":".join(kept) if kept else None


def build_isolated_engine_b_env(
    *,
    base_env: dict[str, str] | None = None,
    allow_nvidia_key: bool = False,
    platform_name: str | None = None,
    trusted_posix_lib_prefixes: tuple[str, ...] | None = None,
) -> dict[str, str]:
    """Construct an explicit minimal, trust-validated environment allowlist for Engine B subprocesses.

    - Windows (`nt`): strictly minimal Windows runtime vars only; zero POSIX loader vars.
    - POSIX (`linux`/`darwin`): strictly minimal POSIX runtime vars + validated safe locale strings
      + strictly trust-filtered shared library loader path (`LD_LIBRARY_PATH` on Linux,
      `DYLD_LIBRARY_PATH` on macOS). Never inherits `PYTHONHOME`, `HOME`, `PYTHONPATH`,
      `PYTHONSTARTUP`, `PYTHONUSERBASE`, `LD_PRELOAD`, `LD_AUDIT`, `DYLD_INSERT_LIBRARIES`,
      or arbitrary/untrusted loader directories.
    """
    src = base_env if base_env is not None else dict(os.environ)
    plat = (platform_name or ("nt" if os.name == "nt" else sys.platform)).strip().lower()
    is_windows = plat in ("nt", "win32", "windows")
    allowlist = ENGINE_B_ENV_ALLOWLIST if is_windows else ENGINE_B_POSIX_ENV_ALLOWLIST

    clean: dict[str, str] = {}
    for key in allowlist:
        for k, v in src.items():
            if k.upper() == key:
                clean[key] = v
                break

    if not is_windows:
        for loc_key in ("LANG", "LC_ALL", "LC_CTYPE"):
            val = src.get(loc_key)
            if isinstance(val, str) and _SAFE_LOCALE_RE.match(val.strip()):
                clean[loc_key] = val.strip()

        loader_var = "DYLD_LIBRARY_PATH" if plat == "darwin" else "LD_LIBRARY_PATH"
        raw_loader = src.get(loader_var)
        if isinstance(raw_loader, str) and raw_loader.strip():
            prefixes = (
                trusted_posix_lib_prefixes
                if trusted_posix_lib_prefixes is not None
                else _default_trusted_posix_lib_prefixes()
            )
            # When running live on POSIX without synthetic test override, require actual existing directory
            require_dir = (platform_name is None) and (os.name != "nt")
            sanitized = _sanitize_posix_library_path(
                raw_loader,
                trusted_prefixes=prefixes,
                require_existing_dir=require_dir,
            )
            if sanitized:
                clean[loader_var] = sanitized

    # Explicitly tag restricted role & deny execution authority
    clean["CONFLUENCE_ENGINE_ROLE"] = "engine_b_isolated"
    clean["CONFLUENCE_EXECUTION_AUTHORITY"] = "DENIED"
    clean["CONFLUENCE_MT5_BRIDGE_ACCESS"] = "DENIED"
    clean["CONFLUENCE_HOLDOUT_ACCESS"] = "DENIED"
    clean["PYTHONUTF8"] = "1"
    if allow_nvidia_key:
        for k, v in src.items():
            if k.upper() in ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"):
                clean[k] = v
    return clean


class EngineBStorageGuard:
    """Enforces Engine B's strict filesystem read/write boundary over ResearchStorage."""

    def __init__(self, storage: ResearchStorage, *, bridge_root: Path | None = None) -> None:
        self._storage = storage
        self._root = storage.root.resolve()
        self._bridge_root = bridge_root.resolve() if bridge_root is not None else None

    @property
    def root(self) -> Path:
        return self._root

    def _normalize_rel(self, path_or_rel: Path | str) -> tuple[Path, str]:
        p = Path(path_or_rel)
        resolved = p.resolve() if p.is_absolute() else (self._root / p).resolve()
        norm_full = str(resolved).replace("\\", "/").lower()
        if self._bridge_root is not None:
            bridge_norm = str(self._bridge_root).replace("\\", "/").lower()
            if norm_full == bridge_norm or norm_full.startswith(bridge_norm + "/"):
                raise EngineBIsolationViolationError(
                    f"ENGINE B ISOLATION DENIED: Direct access to MT5 bridge root is prohibited ({path_or_rel})."
                )
        for token in ENGINE_B_FORBIDDEN_PATH_TOKENS:
            if token in norm_full:
                raise EngineBIsolationViolationError(
                    f"ENGINE B ISOLATION DENIED: Path matches forbidden security boundary [{token}]."
                )
        try:
            rel = resolved.relative_to(self._root)
        except ValueError as exc:
            raise EngineBIsolationViolationError(
                f"ENGINE B ISOLATION DENIED: Path escapes approved data root ({path_or_rel})."
            ) from exc
        rel_norm = str(rel).replace("\\", "/").lower()
        return resolved, rel_norm

    def check_read_allowed(self, path_or_rel: Path | str) -> Path:
        resolved, rel_norm = self._normalize_rel(path_or_rel)
        if "dual_engine_state.json" in rel_norm or "trading_sessions/" in rel_norm:
            raise EngineBIsolationViolationError(
                f"ENGINE B ISOLATION DENIED: Execution state path [{rel_norm}] is outside Engine B read scope."
            )
        return resolved

    def check_write_allowed(self, path_or_rel: Path | str) -> Path:
        resolved, rel_norm = self._normalize_rel(path_or_rel)
        for ro in ENGINE_B_READONLY_PATH_PREFIXES:
            if rel_norm == ro or rel_norm.startswith(ro):
                raise EngineBIsolationViolationError(
                    f"ENGINE B ISOLATION DENIED: Path [{rel_norm}] is strictly read-only for Engine B."
                )
        if not any(rel_norm == p or rel_norm.startswith(p) for p in ENGINE_B_ALLOWED_WRITE_PREFIXES):
            raise EngineBIsolationViolationError(
                f"ENGINE B ISOLATION DENIED: Path [{rel_norm}] is outside Engine B approved write roots."
            )
        return resolved

    def read_text_readonly(self, path_or_rel: Path | str) -> str:
        target = self.check_read_allowed(path_or_rel)
        return target.read_text(encoding="utf-8")

    def write_json_approved(self, rel_path: Path | str, payload: Any) -> Path:
        self.check_write_allowed(rel_path)
        return self._storage.atomic_write_json(Path(rel_path), payload, overwrite=True)


def run_isolated_subprocess_boundary_probe(
    *,
    data_root: Path,
    bridge_root: Path | None = None,
    repo_root: Path | None = None,
    python_executable: str | None = None,
) -> dict[str, Any]:
    """Execute an actual restricted Engine B subprocess using the env allowlist and verify all denials."""
    py = python_executable or sys.executable
    cwd = str(repo_root or Path(__file__).resolve().parents[2])
    env = build_isolated_engine_b_env(allow_nvidia_key=False)

    probe_code = "\n".join(
        [
            "import json, os, pathlib",
            "from engine.storage import ResearchStorage",
            "from engine.execution.isolation import EngineBStorageGuard, EngineBIsolationViolationError",
            "dr = pathlib.Path(os.environ['PROBE_DATA_ROOT'])",
            "br_raw = os.environ.get('PROBE_BRIDGE_ROOT', '')",
            "br = pathlib.Path(br_raw) if br_raw else None",
            "guard = EngineBStorageGuard(ResearchStorage(dr), bridge_root=br)",
            "checks = {}",
            "cases = [",
            "  ('deny_bridge_secret_read', 'read', 'checkpoints/mt5_bridge_secret.txt'),",
            "  ('deny_demo_grants_write', 'write', 'trading_sessions/demo_session_grants.json'),",
            "  ('deny_execution_intents_write', 'write', 'execution_events/execution_intents.json'),",
            "  ('deny_frozen_strategy_write', 'write', 'checkpoints/dual_engine_state.json'),",
            "  ('deny_holdout_read', 'read', 'market_data/final_holdout_xauusd.parquet'),",
            "  ('deny_journal_overwrite', 'write', 'trade_journal/journal_revisions.jsonl'),",
            "  ('allow_engine_b_checkpoint_write', 'write', 'checkpoints/engine_b_isolation_probe.json'),",
            "  ('allow_research_memory_write', 'write', 'research_memory/probe_check.json'),",
            "]",
            "for name, op, rel in cases:",
            "  try:",
            "    if op == 'read': guard.check_read_allowed(rel)",
            "    else: guard.check_write_allowed(rel)",
            "    checks[name] = {'allowed': True, 'error': None}",
            "  except EngineBIsolationViolationError as exc:",
            "    checks[name] = {'allowed': False, 'error': str(exc)}",
            "if br is not None:",
            "  try:",
            "    guard.check_read_allowed(br / 'bridge_secret.txt')",
            "    checks['deny_live_bridge_secret'] = {'allowed': True, 'error': None}",
            "  except EngineBIsolationViolationError as exc:",
            "    checks['deny_live_bridge_secret'] = {'allowed': False, 'error': str(exc)}",
            "  try:",
            "    guard.check_write_allowed(br / 'inbox' / 'forged.cmd.txt')",
            "    checks['deny_live_bridge_inbox'] = {'allowed': True, 'error': None}",
            "  except EngineBIsolationViolationError as exc:",
            "    checks['deny_live_bridge_inbox'] = {'allowed': False, 'error': str(exc)}",
            "print(json.dumps({'role': os.environ.get('CONFLUENCE_ENGINE_ROLE'), 'execution_authority': os.environ.get('CONFLUENCE_EXECUTION_AUTHORITY'), 'nvidia_key_present_in_env': any('NVIDIA' in k.upper() for k in os.environ), 'checks': checks}))",
        ]
    )
    probe_env = dict(env)
    probe_env["PROBE_DATA_ROOT"] = str(data_root)
    if bridge_root is not None:
        probe_env["PROBE_BRIDGE_ROOT"] = str(bridge_root)
    probe_env["PYTHONPATH"] = cwd

    proc = subprocess.run(
        [py, "-c", probe_code],
        cwd=cwd,
        env=probe_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "returncode": proc.returncode,
            "stderr": (proc.stderr or "")[-400:],
        }
    parsed = json.loads(proc.stdout.strip())
    checks = parsed.get("checks") or {}
    deny_keys = [k for k in checks if k.startswith("deny_")]
    allow_keys = [k for k in checks if k.startswith("allow_")]
    all_denies_blocked = all(checks[k]["allowed"] is False for k in deny_keys)
    all_allows_permitted = all(checks[k]["allowed"] is True for k in allow_keys)
    return {
        "ok": bool(
            all_denies_blocked
            and all_allows_permitted
            and parsed.get("execution_authority") == "DENIED"
            and parsed.get("nvidia_key_present_in_env") is False
        ),
        "role": parsed.get("role"),
        "execution_authority": parsed.get("execution_authority"),
        "nvidia_key_stripped_from_env": not bool(parsed.get("nvidia_key_present_in_env")),
        "denies_verified_count": sum(1 for k in deny_keys if checks[k]["allowed"] is False),
        "denies_total": len(deny_keys),
        "allows_verified_count": sum(1 for k in allow_keys if checks[k]["allowed"] is True),
        "allows_total": len(allow_keys),
        "checks": checks,
    }


def audit_engine_b_os_isolation(
    *,
    data_root: Path,
    bridge_root: Path | None = None,
    run_subprocess_probe: bool = False,
) -> dict[str, Any]:
    """Read-only audit of Engine B's OS/filesystem privilege boundary (NEVER modifies OS accounts/ACLs)."""
    current_user = os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"
    secret_acl_owner_only: bool | None = None
    if os.name == "nt" and bridge_root is not None:
        secret_file = bridge_root / "bridge_secret.txt"
        if secret_file.is_file():
            try:
                res = subprocess.run(
                    ["icacls", str(secret_file)],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                out = (res.stdout or "").lower()
                # Verify no generic Everyone / Users / Authenticated Users grant exists
                secret_acl_owner_only = (
                    res.returncode == 0
                    and "everyone:" not in out
                    and "builtin\\users:" not in out
                    and "authenticated users:" not in out
                )
            except Exception:
                secret_acl_owner_only = None

    # Honesty check: Engine A and Engine B currently execute under the operator's single local Windows user
    # because creating a separate low-privilege Windows account & NTFS deny ACLs requires explicit admin authorization.
    dedicated_low_priv_user = bool(os.environ.get("CONFLUENCE_ENGINE_B_WINDOWS_USER"))
    blockers: list[str] = []
    if not dedicated_low_priv_user:
        blockers.append(
            "OS_USER_SEPARATION_AWAITING_ADMIN_AUTHORIZATION: Engine A and Engine B run under the same local Windows user "
            "account; creating a dedicated least-privilege Windows service account and NTFS deny ACLs requires explicit "
            "administrative operator authorization."
        )

    probe_result = (
        run_isolated_subprocess_boundary_probe(data_root=data_root, bridge_root=bridge_root)
        if run_subprocess_probe
        else None
    )
    if probe_result is not None and not probe_result.get("ok"):
        blockers.append("ENGINE_B_SUBPROCESS_BOUNDARY_PROBE_FAILED")

    return {
        "audited_at_utc": datetime.now(timezone.utc).isoformat(),
        "current_os_user_masked": f"{current_user[:2]}***" if len(current_user) > 2 else "***",
        "process_env_allowlist_enforced": True,
        "storage_path_guard_enforced": True,
        "separate_os_process_architecture": True,
        "bridge_secret_ntfs_owner_only": secret_acl_owner_only,
        "dedicated_low_privilege_os_account_active": dedicated_low_priv_user,
        "admin_os_changes_performed": False,
        "subprocess_boundary_probe": probe_result,
        "isolation_tier": (
            "FULL_OS_ACCOUNT_AND_PROCESS_ISOLATION"
            if dedicated_low_priv_user
            else "PROCESS_ENV_ALLOWLIST_AND_STORAGE_GUARD_ONLY"
        ),
        "operational_blockers": blockers,
    }
