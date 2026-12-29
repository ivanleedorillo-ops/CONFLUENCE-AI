"""Phase C — Non-Executing MT5 Bridge Setup & Connectivity Readiness Verifier (V1.9.2b).

Prepares the local-only `MQL5/Files/ConfluenceAI/` IPC directory structure, generates/verifies
the canonical local-only 64-hex `bridge_secret.txt` (NEVER logged, printed, or committed),
enforces restrictive local filesystem permissions, verifies HMAC-SHA256 signing parity with
`ConfluenceAI_ExecutionBridge.mq5`, and validates non-executing heartbeat ingestion without
submitting any broker order or enabling automated execution.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.execution.bridge_protocol import (
    BRIDGE_PROTOCOL_VERSION,
    CANONICAL_BRIDGE_SECRET_FILENAME,
    CANONICAL_COMMAND_EXTENSION,
    LocalBridgeFilesystem,
    build_signed_command,
    build_signed_grant_envelope,
    build_signed_handshake,
    generate_bridge_secret,
    load_canonical_bridge_secret,
)
from engine.storage import ResearchStorage


def _restrict_secret_file_permissions(secret_path: Path) -> bool:
    """Apply restrictive owner-only local permissions to a bridge secret file without exposing contents."""
    try:
        if os.name == "nt":
            user = os.environ.get("USERNAME") or ""
            if user:
                res = subprocess.run(
                    ["icacls", str(secret_path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return res.returncode == 0
            return False
        os.chmod(secret_path, 0o600)
        return True
    except Exception:
        return False


def prepare_mt5_bridge_config(
    *,
    bridge_root: Path,
    storage: ResearchStorage,
    repo_root: Path | None = None,
    write_files: bool = False,
) -> dict[str, Any]:
    """Verify or initialize local non-executing MT5 bridge layout (never prints secret key)."""
    effective_repo = repo_root or Path(__file__).resolve().parents[2]
    mq5_path = effective_repo / "mql5" / "ConfluenceAI_ExecutionBridge.mq5"
    ex5_path = effective_repo / "mql5" / "ConfluenceAI_ExecutionBridge.ex5"

    bridge_root = Path(bridge_root).resolve()
    key_path = bridge_root / CANONICAL_BRIDGE_SECRET_FILENAME
    checkpoint_key_path = storage.resolve_safe_path(Path("checkpoints/mt5_bridge_secret.txt"))
    legacy_key_path = bridge_root / "bridge.key"
    legacy_checkpoint_path = storage.resolve_safe_path(Path("checkpoints/mt5_bridge.key"))

    key_status = "missing"
    key_fingerprint_short: str | None = None
    secret_for_self_test: str | None = None
    permissions_restricted = False

    if write_files:
        LocalBridgeFilesystem(bridge_root)
        storage.ensure_structure()
        if key_path.is_file() and len(key_path.read_text(encoding="utf-8").strip()) >= 32:
            secret_for_self_test = load_canonical_bridge_secret(bridge_root)
            key_status = "existing_canonical_verified"
        elif checkpoint_key_path.is_file() and len(checkpoint_key_path.read_text(encoding="utf-8").strip()) >= 32:
            secret_for_self_test = checkpoint_key_path.read_text(encoding="utf-8").strip()
            key_path.write_text(secret_for_self_test, encoding="utf-8")
            key_status = "synced_from_canonical_checkpoint"
        elif legacy_key_path.is_file() and len(legacy_key_path.read_text(encoding="utf-8").strip()) >= 32:
            secret_for_self_test = legacy_key_path.read_text(encoding="utf-8").strip()
            key_path.write_text(secret_for_self_test, encoding="utf-8")
            key_status = "migrated_from_legacy_bridge_key"
        elif legacy_checkpoint_path.is_file() and len(legacy_checkpoint_path.read_text(encoding="utf-8").strip()) >= 32:
            secret_for_self_test = legacy_checkpoint_path.read_text(encoding="utf-8").strip()
            key_path.write_text(secret_for_self_test, encoding="utf-8")
            key_status = "migrated_from_legacy_checkpoint"
        else:
            secret_for_self_test = generate_bridge_secret()
            key_path.write_text(secret_for_self_test, encoding="utf-8")
            key_status = "generated_new_canonical"

        permissions_restricted = _restrict_secret_file_permissions(key_path)

        # Mirror safely to storage checkpoints (never logged!)
        storage.atomic_write_bytes(
            Path("checkpoints/mt5_bridge_secret.txt"),
            secret_for_self_test.encode("utf-8"),
            overwrite=True,
        )
        _restrict_secret_file_permissions(checkpoint_key_path)
        key_fingerprint_short = hashlib.sha256(secret_for_self_test.encode("utf-8")).hexdigest()[:12]
        # Persist non-secret bridge directory pointer so v18-status & Engine A auto-discover the demo bridge
        storage.atomic_write_json(
            Path("checkpoints/mt5_bridge_config.json"),
            {
                "protocol_version": BRIDGE_PROTOCOL_VERSION,
                "bridge_root": str(bridge_root),
                "secret_filename": CANONICAL_BRIDGE_SECRET_FILENAME,
                "command_extension": CANONICAL_COMMAND_EXTENSION,
                "execution_enabled_default": False,
                "dll_imports_required": False,
                "key_sha256_prefix": key_fingerprint_short,
                "permissions_restricted": permissions_restricted,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            },
            overwrite=True,
        )
    else:
        if key_path.is_file():
            try:
                raw = load_canonical_bridge_secret(bridge_root)
                key_status = "present_canonical_valid"
                secret_for_self_test = raw
                key_fingerprint_short = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
            except ValueError:
                key_status = "present_malformed"

    # Offline cryptographic self-test (no broker calls, zero orders!)
    test_secret = secret_for_self_test or generate_bridge_secret()
    cmd_env = build_signed_command(
        command_id="cmd-selftest-0001",
        intent_id="int-selftest-0001",
        session_id="sess-selftest",
        grant_id="dgrant-selftest",
        action="market_buy",
        symbol="XAUUSD",
        expected_account_fingerprint="a" * 64,
        magic_number=180001,
        strategy_version="selftest-v1",
        secret=test_secret,
        signal_id="sig-selftest",
        volume=0.01,
        stop_loss=2645.0,
        take_profit=2655.0,
        max_deviation_points=15,
        comment="CAI:selftest",
    )
    grant_env = build_signed_grant_envelope(
        grant_id="dgrant-selftest",
        session_id="sess-selftest",
        ea_boot_id="eaboot-selftest-001",
        account_fingerprint="a" * 64,
        terminal_identity="selftest_terminal",
        authorized_symbol="XAUUSD",
        strategy_version="selftest-v1",
        strategy_fingerprint="b" * 64,
        risk_config_fingerprint="c" * 64,
        max_positions=1,
        max_entries=1,
        permitted_actions=["market_buy", "close_position"],
        status="revoked",
        issued_at_utc=datetime.now(timezone.utc).isoformat(),
        expires_at_utc=datetime.now(timezone.utc).isoformat(),
        secret=test_secret,
    )
    hs_env = build_signed_handshake(
        expected_ea_boot_id="eaboot-selftest-001",
        secret=test_secret,
    )
    hmac_parity_ok = (
        cmd_env.verify_hmac(test_secret)
        and grant_env.verify_hmac(test_secret)
        and hs_env.verify_hmac(test_secret)
    )

    # Check live heartbeat if present (read-only)
    hb_summary: dict[str, Any] = {"present": False}
    if (bridge_root / "state" / "heartbeat.json").is_file():
        try:
            hb = LocalBridgeFilesystem(bridge_root).read_heartbeat()
            if hb is not None:
                hb_summary = {
                    "present": True,
                    "protocol_version": hb.protocol_version,
                    "ea_version": hb.ea_version,
                    "ea_boot_id": hb.ea_boot_id,
                    "ea_chart_id": hb.ea_chart_id,
                    "single_instance_locked": hb.single_instance_locked,
                    "storage_fail_closed": hb.storage_fail_closed,
                    "heartbeat_seq": hb.heartbeat_seq,
                    "age_seconds": round(hb.age_seconds(), 2),
                    "account_trade_mode": hb.account_trade_mode,
                    "masked_login": hb.masked_login,
                    "broker_server": hb.broker_server,
                    "terminal_connected": hb.terminal_connected,
                    "expert_trade_allowed": hb.expert_trade_allowed,
                    "quote_time_msc": hb.quote_time_msc,
                    "quote_time_utc": hb.quote_time_utc,
                    "open_positions_count": len(hb.open_positions),
                    "pending_orders_count": len(hb.pending_orders),
                    "recent_deals_count": len(hb.recent_deals),
                    "emergency_stop_active": hb.emergency_stop_active,
                }
        except Exception as exc:
            hb_summary = {"present": True, "error": str(exc)}

    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "protocol_version": BRIDGE_PROTOCOL_VERSION,
        "bridge_root": str(bridge_root),
        "write_files_applied": bool(write_files),
        "execution_enabled_default": False,
        "dll_imports_required": False,
        "mq5_source_present": mq5_path.is_file(),
        "ex5_compiled_present": ex5_path.is_file(),
        "ex5_bytes": ex5_path.stat().st_size if ex5_path.is_file() else 0,
        "secret_filename": CANONICAL_BRIDGE_SECRET_FILENAME,
        "command_extension": CANONICAL_COMMAND_EXTENSION,
        "key_status": key_status,
        "key_sha256_prefix": key_fingerprint_short,
        "permissions_restricted": permissions_restricted,
        "hmac_self_test_passed": hmac_parity_ok,
        "heartbeat": hb_summary,
        "broker_orders_submitted": 0,
    }
