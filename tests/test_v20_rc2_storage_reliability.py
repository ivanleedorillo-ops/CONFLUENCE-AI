"""V2.0.0-rc2 Storage Reliability, Bounded NTFS Atomic-Write Recovery & Safe Checkpoint Read Tests.

Covers all mandatory Section 5 regression scenarios:
1. Normal atomic replacement (zero retries, zero event-log spam).
2. Temporary WinError 5 followed by atomic recovery.
3. Temporary WinError 32 followed by atomic recovery.
4. Persistent permission denial (non-transient immediate propagation & persistent WinError 5 exhaustion).
5. Retry budget exhaustion (max 8 attempts, <= 500 ms cumulative sleep cap enforced even with oversized overrides).
6. Temporary file cleanup on all success/failure paths.
7. Byte-for-byte preservation of previous committed checkpoint on failure (never deletes destination or falls back to direct writes).
8. Real Windows file-sharing violation using controlled Win32 CreateFileW (dwShareMode=0) handles.
9. Concurrent checkpoint reading and writing integration stress test.
10. Invalid/corrupted checkpoint contents & exhausted transient reads in status_snapshot.py (fail-closed, no fabricated health, LKG age exposed).
11. Engine A supervision under transient storage contention & fail-closed execution authority halt (grant revocation + emergency stop + zero unauthorized execution) on permanent storage failure.
"""

from __future__ import annotations

import ctypes
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from engine.execution.account import AccountIdentityMonitor, AccountMarginMode, AccountTradeMode, MT5AccountSnapshot
from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, generate_bridge_secret
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import PositionOwnershipRegistry
from engine.execution.modes import OperatingModeMachine
from engine.execution.risk_gate import BrokerSymbolSpec, DemoRiskConfig, SessionRiskLedger
from engine.execution.runtime_workers import run_engine_a_process
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import (
    ATOMIC_REPLACE_MAX_ATTEMPTS,
    ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC,
    STORAGE_TELEMETRY_LOG_REL_PATH,
    ResearchStorage,
    is_transient_windows_storage_error,
)


def _win_perm_error(winerror: int, msg: str = "Simulated Windows transient error") -> PermissionError:
    err = PermissionError(13, msg)
    err.winerror = winerror  # type: ignore[attr-defined]
    return err


def _list_tmp_files(directory: Path) -> list[Path]:
    return [p for p in directory.glob("*.tmp")]


def test_normal_atomic_replacement_zero_retries_and_no_log_spam(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/engine_a_checkpoint.json")

    storage.atomic_write_json(target, {"tick": 1, "state": "ok"}, overwrite=True)
    storage.atomic_write_json(target, {"tick": 2, "state": "ok"}, overwrite=True)

    loaded = json.loads((tmp_path / target).read_text(encoding="utf-8"))
    assert loaded == {"tick": 2, "state": "ok"}
    assert _list_tmp_files(tmp_path / "checkpoints") == []

    snap = storage.storage_telemetry_snapshot()
    assert snap["atomic_replace_retries_total"] == 0
    assert snap["atomic_replace_retry_recoveries_total"] == 0
    assert snap["atomic_replace_retry_exhausted_total"] == 0
    assert snap["checkpoint_write_failures_total"] == 0
    assert snap["last_successful_checkpoint_utc"] is not None
    # Normal 1st-attempt writes MUST NOT spam the telemetry event log
    assert not (tmp_path / STORAGE_TELEMETRY_LOG_REL_PATH).exists()


@pytest.mark.parametrize("winerror_code", [5, 32])
def test_temporary_winerror_5_and_32_recover_atomically(tmp_path: Path, winerror_code: int) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/engine_a_checkpoint.json")
    storage.atomic_write_json(target, {"version": "prev"}, overwrite=True)

    calls = 0
    sleeps: list[float] = []

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise _win_perm_error(winerror_code, f"Transient WinError {winerror_code}")
        os.replace(src, dst)

    storage.atomic_write_bytes(
        target,
        json.dumps({"version": "recovered", "code": winerror_code}).encode("utf-8"),
        overwrite=True,
        sleep_fn=sleeps.append,
        replace_fn=flaky_replace,
    )

    assert calls == 4
    assert len(sleeps) == 3
    assert sum(sleeps) <= ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC
    assert _list_tmp_files(tmp_path / "checkpoints") == []
    assert json.loads((tmp_path / target).read_text(encoding="utf-8")) == {
        "version": "recovered",
        "code": winerror_code,
    }

    snap = storage.storage_telemetry_snapshot()
    assert snap["atomic_replace_retries_total"] == 3
    assert snap["atomic_replace_retry_recoveries_total"] == 1
    assert snap["atomic_replace_retry_exhausted_total"] == 0
    assert snap["checkpoint_write_failures_total"] == 0
    assert snap["atomic_replace_max_retry_delay_ms"] > 0.0

    # Persisted telemetry event log must be sanitized (no raw host paths)
    persisted = storage.load_persisted_telemetry_summary()
    assert persisted["atomic_replace_retries_total"] == 3
    assert persisted["atomic_replace_retry_recoveries_total"] == 1
    assert len(persisted["recent_events"]) == 1
    assert persisted["recent_events"][0]["artifact"] == "checkpoints/engine_a_checkpoint.json"
    assert str(tmp_path) not in json.dumps(persisted)


def test_persistent_permission_denial_and_non_transient_errors(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/engine_a_checkpoint.json")
    original_bytes = b'{"committed":"previous_good_checkpoint"}'
    storage.atomic_write_bytes(target, original_bytes, overwrite=True)

    # 1. Non-transient PermissionError (winerror=19 write-protected or None) MUST NOT be retried
    non_transient_calls = 0
    sleeps_nt: list[float] = []

    def perm_denied_non_transient(_src: Path, _dst: Path) -> None:
        nonlocal non_transient_calls
        non_transient_calls += 1
        err = PermissionError(13, "Write protected media")
        err.winerror = 19  # type: ignore[attr-defined]
        raise err

    assert is_transient_windows_storage_error(_win_perm_error(5)) is True
    assert is_transient_windows_storage_error(_win_perm_error(32)) is True
    assert is_transient_windows_storage_error(PermissionError(13, "POSIX EACCES")) is False

    with pytest.raises(PermissionError):
        storage.atomic_write_bytes(
            target,
            b'{"committed":"should_never_overwrite"}',
            overwrite=True,
            sleep_fn=sleeps_nt.append,
            replace_fn=perm_denied_non_transient,
        )

    assert non_transient_calls == 1
    assert sleeps_nt == []
    assert (tmp_path / target).read_bytes() == original_bytes
    assert _list_tmp_files(tmp_path / "checkpoints") == []

    # 2. Persistent WinError 5 exhausts exactly 8 attempts within <= 500 ms, preserves previous file, cleans .tmp
    persistent_calls = 0
    sleeps_p: list[float] = []

    def always_winerror_5(_src: Path, _dst: Path) -> None:
        nonlocal persistent_calls
        persistent_calls += 1
        raise _win_perm_error(5, "Persistent Access Denied")

    with pytest.raises(PermissionError):
        storage.atomic_write_bytes(
            target,
            b'{"committed":"should_never_overwrite_2"}',
            overwrite=True,
            # Attempt to pass oversized bounds — implementation MUST clamp to 8 attempts and <= 500 ms!
            max_attempts=99,
            max_sleep_budget_sec=9.0,
            sleep_fn=sleeps_p.append,
            replace_fn=always_winerror_5,
        )

    assert persistent_calls == ATOMIC_REPLACE_MAX_ATTEMPTS == 8
    assert len(sleeps_p) == 7
    assert sum(sleeps_p) <= ATOMIC_REPLACE_MAX_SLEEP_BUDGET_SEC + 1e-9
    assert (tmp_path / target).read_bytes() == original_bytes
    assert _list_tmp_files(tmp_path / "checkpoints") == []

    snap = storage.storage_telemetry_snapshot()
    assert snap["atomic_replace_retries_total"] == 7
    assert snap["atomic_replace_retry_exhausted_total"] == 1
    assert snap["checkpoint_write_failures_total"] == 2  # 1 non-transient + 1 exhausted


def test_retry_sleep_budget_exhaustion_enforced_strictly(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/budget_test.json")
    storage.atomic_write_bytes(target, b'{"ok":true}', overwrite=True)

    sleeps: list[float] = []
    attempts = 0

    def always_32(_src: Path, _dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise _win_perm_error(32, "Sharing violation")

    with pytest.raises(PermissionError):
        storage.atomic_write_bytes(
            target,
            b'{"ok":false}',
            overwrite=True,
            retry_delays=(0.300, 0.300, 0.300),
            max_sleep_budget_sec=0.500,
            sleep_fn=sleeps.append,
            replace_fn=always_32,
        )

    # First sleep 0.300s, second sleep clamped to 0.200s (total 0.500s), third attempt hits budget=0 and exits!
    assert attempts == 3
    assert len(sleeps) == 2
    assert round(sum(sleeps), 6) <= 0.500
    assert (tmp_path / target).read_bytes() == b'{"ok":true}'
    assert _list_tmp_files(tmp_path / "checkpoints") == []


@pytest.mark.skipif(os.name != "nt", reason="Real Win32 CreateFileW file-sharing violation test is Windows-only")
def test_real_windows_createfilew_sharing_violation_recovery_and_exhaustion(tmp_path: Path) -> None:
    """Reproduce an actual Windows NTFS sharing violation using Win32 CreateFileW(dwShareMode=0)."""
    kernel32 = ctypes.windll.kernel32
    GENERIC_READ = 0x80000000
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/engine_a_checkpoint.json")
    dest_path = storage.atomic_write_json(target, {"step": "initial_committed"}, overwrite=True)

    # 1. Hold exclusive non-shared Win32 handle (dwShareMode=0) for 110ms -> bounded retry MUST recover!
    handle_ready = threading.Event()
    holder_error: list[str] = []

    def hold_exclusive_lock(duration_sec: float) -> None:
        h = kernel32.CreateFileW(
            str(dest_path),
            GENERIC_READ,
            0,  # dwShareMode = 0 -> exclusive lock causing genuine Win32 sharing/access denial!
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if h == INVALID_HANDLE_VALUE or not h:
            holder_error.append(f"CreateFileW failed: {ctypes.GetLastError()}")
            handle_ready.set()
            return
        try:
            handle_ready.set()
            time.sleep(duration_sec)
        finally:
            kernel32.CloseHandle(h)

    t1 = threading.Thread(target=hold_exclusive_lock, args=(0.11,), daemon=True)
    t1.start()
    assert handle_ready.wait(timeout=2.0)
    assert holder_error == []

    storage.atomic_write_json(target, {"step": "recovered_after_real_ntfs_lock"}, overwrite=True)
    t1.join(timeout=2.0)

    assert json.loads(dest_path.read_text(encoding="utf-8")) == {"step": "recovered_after_real_ntfs_lock"}
    assert _list_tmp_files(tmp_path / "checkpoints") == []
    snap1 = storage.storage_telemetry_snapshot()
    assert snap1["atomic_replace_retries_total"] >= 1
    assert snap1["atomic_replace_retry_recoveries_total"] >= 1
    assert snap1["atomic_replace_retry_exhausted_total"] == 0

    # 2. Hold exclusive handle for 0.85s (> 500ms budget) -> MUST fail cleanly, preserve previous file & clean .tmp!
    handle_ready.clear()
    t2 = threading.Thread(target=hold_exclusive_lock, args=(0.85,), daemon=True)
    t2.start()
    assert handle_ready.wait(timeout=2.0)
    assert holder_error == []

    t0 = time.monotonic()
    with pytest.raises(PermissionError) as exc_info:
        storage.atomic_write_json(target, {"step": "must_fail_cleanly"}, overwrite=True)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    t2.join(timeout=2.0)

    assert getattr(exc_info.value, "winerror", None) in (5, 32)
    assert elapsed_ms >= 400.0
    assert elapsed_ms < 1500.0
    assert json.loads(dest_path.read_text(encoding="utf-8")) == {"step": "recovered_after_real_ntfs_lock"}
    assert _list_tmp_files(tmp_path / "checkpoints") == []
    snap2 = storage.storage_telemetry_snapshot()
    assert snap2["atomic_replace_retry_exhausted_total"] == 1
    assert snap2["checkpoint_write_failures_total"] == 1


def test_concurrent_checkpoint_reading_and_writing_stress(tmp_path: Path) -> None:
    """Real multi-threaded concurrent writer + readers + status_snapshot polling on NTFS/filesystem."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/engine_a_checkpoint.json")
    storage.atomic_write_json(
        target,
        {
            "engine": "engine_a",
            "ticks_completed": 0,
            "lifecycle_state": "OBSERVING",
            "last_tick_utc": datetime.now(timezone.utc).isoformat(),
        },
        overwrite=True,
    )

    stop_evt = threading.Event()
    writer_errors: list[str] = []
    reader_corruptions: list[str] = []
    writes_ok = 0
    reads_ok = 0

    def writer_loop() -> None:
        nonlocal writes_ok
        for i in range(1, 121):
            try:
                storage.atomic_write_json(
                    target,
                    {
                        "engine": "engine_a",
                        "ticks_completed": i,
                        "lifecycle_state": "OBSERVING",
                        "last_tick_utc": datetime.now(timezone.utc).isoformat(),
                        "storage_reliability": storage.storage_telemetry_snapshot(),
                    },
                    overwrite=True,
                )
                writes_ok += 1
            except Exception as exc:
                writer_errors.append(f"write {i}: {type(exc).__name__}: {exc}")
                break
            time.sleep(0.004)
        stop_evt.set()

    def reader_loop() -> None:
        nonlocal reads_ok
        reader_storage = ResearchStorage(tmp_path)
        while not stop_evt.is_set():
            res = reader_storage.read_json_safe(target)
            if res["ok"]:
                assert isinstance(res["data"], dict)
                assert res["data"].get("engine") == "engine_a"
                reads_ok += 1
            elif res["status"] == "corrupted_json":
                reader_corruptions.append(f"corrupted_json: {res}")
            time.sleep(0.002)

    threads = [
        threading.Thread(target=writer_loop, daemon=True),
        threading.Thread(target=reader_loop, daemon=True),
        threading.Thread(target=reader_loop, daemon=True),
        threading.Thread(target=reader_loop, daemon=True),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)

    assert writer_errors == []
    assert reader_corruptions == []
    assert writes_ok == 120
    assert reads_ok > 20
    assert _list_tmp_files(tmp_path / "checkpoints") == []

    snap = build_v18_laboratory_snapshot(storage)
    assert snap["version"] == "2.0.0-rc5.1"
    assert snap["storage_reliability"]["engine_a_checkpoint"]["available"] is True
    assert snap["storage_reliability"]["engine_a_checkpoint"]["status"] == "ok"
    assert snap["storage_reliability"]["fail_closed_triggered"] is False


def test_corrupted_and_unreadable_checkpoints_fail_closed_without_fabricating_health(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    # Seed an older last-known-good heartbeat (60s old) so LKG age can be honestly exposed
    lkg_utc = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    storage.atomic_write_json(
        Path("checkpoints/engine_a_heartbeat.json"),
        {"pid": 12345, "status": "observing_mt5_observation", "last_heartbeat_utc": lkg_utc},
        overwrite=True,
    )
    # Write genuinely corrupted JSON into engine_a_checkpoint.json and engine_b_checkpoint.json
    (tmp_path / "checkpoints" / "engine_a_checkpoint.json").write_text("{corrupted_json_partial", encoding="utf-8")
    (tmp_path / "checkpoints" / "engine_b_checkpoint.json").write_text("[]", encoding="utf-8")

    snap = build_v18_laboratory_snapshot(storage)
    assert snap["version"] == "2.0.0-rc5.1"

    # Engine A checkpoint availability MUST be honestly reported as unavailable & degraded
    ea_meta = snap["storage_reliability"]["engine_a_checkpoint"]
    assert ea_meta["available"] is False
    assert ea_meta["status"] == "corrupted_json"
    assert ea_meta["degraded"] is True
    assert ea_meta["age_seconds"] is None  # Never present stale age as current!
    assert ea_meta["last_known_good_utc"] == lkg_utc
    assert ea_meta["last_known_good_age_seconds"] is not None
    assert ea_meta["last_known_good_age_seconds"] >= 55.0

    # MUST fail closed — never fabricate healthy OBSERVING status or grant eligibility!
    assert snap["engine_a_lifecycle"]["lifecycle_state"] == "EXECUTION_HALTED"
    assert snap["status_badge"] == "EMERGENCY STOPPED"
    assert snap["storage_reliability"]["fail_closed_triggered"] is True
    assert snap["storage_reliability"]["checkpoint_read_failures_total"] >= 2
    assert snap["phase18_readiness"]["checks"]["7_no_unresolved_execution_intent"] is False
    assert snap["phase18_readiness"]["checks"]["9_valid_session_grant_issuable"] is False
    assert snap["phase18_readiness"]["ready_for_controlled_smoke_test_request"] is False

    # Engine B must also NOT fabricate healthy IDLE state when checkpoint is corrupted
    eb_meta = snap["storage_reliability"]["engine_b_checkpoint"]
    assert eb_meta["available"] is False
    assert eb_meta["status"] == "corrupted_json"
    assert snap["engine_b_runtime"]["workload_state"] == "CHECKPOINT_UNAVAILABLE"


def test_read_json_safe_transient_retry_and_exhaustion(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    target = Path("checkpoints/engine_a_checkpoint.json")
    storage.atomic_write_json(target, {"engine": "engine_a", "ticks_completed": 7}, overwrite=True)

    # 1. Transient WinError 32 on attempt 1 -> recovers on attempt 2
    calls = 0
    sleeps: list[float] = []

    def flaky_read(p: Path) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _win_perm_error(32, "Transient read sharing violation")
        return p.read_text(encoding="utf-8")

    res_ok = storage.read_json_safe(target, sleep_fn=sleeps.append, read_fn=flaky_read)
    assert res_ok["ok"] is True
    assert res_ok["available"] is True
    assert res_ok["attempts"] == 2
    assert res_ok["retries_used"] == 1
    assert res_ok["data"]["ticks_completed"] == 7

    # 2. Persistent WinError 5 -> exhausts 3 attempts and reports transient_read_exhausted
    sleeps2: list[float] = []

    def always_denied(_p: Path) -> str:
        raise _win_perm_error(5, "Locked for reading")

    res_fail = storage.read_json_safe(target, sleep_fn=sleeps2.append, read_fn=always_denied)
    assert res_fail["ok"] is False
    assert res_fail["available"] is False
    assert res_fail["status"] == "transient_read_exhausted"
    assert res_fail["attempts"] == 3
    assert res_fail["retries_used"] == 2
    assert res_fail["file_mtime_utc"] is not None
    assert storage.storage_telemetry_snapshot()["checkpoint_read_failures_total"] == 1


def test_engine_a_supervision_recovers_from_transient_contention(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    orig_replace = os.replace
    injected = {"count": 0}

    def flaky_checkpoint_replace(src: Any, dst: Any) -> None:
        if str(dst).endswith("engine_a_checkpoint.json") and injected["count"] < 2:
            injected["count"] += 1
            raise _win_perm_error(5, "Transient NTFS contention on engine_a_checkpoint.json")
        orig_replace(src, dst)

    with patch("engine.storage.os.replace", side_effect=flaky_checkpoint_replace):
        result = run_engine_a_process(
            storage=storage,
            mode="MT5_OBSERVATION",
            poll_interval_seconds=0.05,
            max_ticks=3,
            enable_periodic_clock_maintenance=False,
        )

    assert result["ok"] is True
    assert result["ticks_completed"] == 3
    assert result["execution_authority_halted"] is False
    assert result["broker_orders_submitted"] == 0
    assert result["storage_reliability"]["atomic_replace_retries_total"] >= 2
    assert result["storage_reliability"]["atomic_replace_retry_recoveries_total"] >= 1
    assert result["storage_reliability"]["atomic_replace_retry_exhausted_total"] == 0


def test_engine_a_permanent_storage_failure_halts_execution_authority_and_blocks_orders(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()

    # Seed an active demo session grant to verify it is revoked on critical checkpoint write failure
    grant_store = DemoSessionGrantStore(storage)
    acct_fp = "a" * 64
    strat_fp = "b" * 64
    risk_fp = "c" * 64
    demo_account = MT5AccountSnapshot(
        masked_login="******0001",
        account_fingerprint=acct_fp,
        server="MetaQuotes-Demo",
        terminal_identity="term-test-01",
        trade_mode=AccountTradeMode.DEMO,
        margin_mode=AccountMarginMode.RETAIL_HEDGING,
        currency="USD",
        balance=10000.0,
        equity=10000.0,
        floating_pnl=0.0,
        credit=0.0,
        margin_used=0.0,
        free_margin=10000.0,
        margin_level=None,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=True,
        connected=True,
        snapshot_utc=datetime.now(timezone.utc).isoformat(),
        monotonic_ns=time.monotonic_ns(),
        source="mt5_ea_heartbeat",
    )
    issued = grant_store.issue(
        session_id="sess-storage-fail-test",
        account=demo_account,
        authorized_symbol="XAUUSD",
        strategy_version="v192_test",
        strategy_fingerprint=strat_fp,
        risk_config_fingerprint=risk_fp,
        equity_allocation_usd=10000.0,
        max_entries=1,
        max_positions=1,
        max_volume_lots=0.01,
        ea_boot_id="eaboot-test-01",
        duration_seconds=300,
        clock_verified=True,
        strategy_approved_for_demo=True,
    )
    assert len(grant_store.active_grants()) == 1

    orig_replace = os.replace

    def permanent_checkpoint_failure(src: Any, dst: Any) -> None:
        if str(dst).endswith("engine_a_checkpoint.json"):
            raise _win_perm_error(5, "Permanent ACL failure on engine_a_checkpoint.json")
        orig_replace(src, dst)

    # Patch startup_reconcile to leave the active grant in place so we specifically prove
    # _halt_execution_authority_on_storage_failure revokes active grants during live failure!
    with patch("engine.execution.runtime_workers.DualEngineCoordinator.startup_reconcile", return_value={}), patch(
        "engine.storage.os.replace", side_effect=permanent_checkpoint_failure
    ):
        result = run_engine_a_process(
            storage=storage,
            mode="MT5_OBSERVATION",
            poll_interval_seconds=0.05,
            max_ticks=5,
            enable_periodic_clock_maintenance=False,
        )

    assert result["ok"] is False
    assert result["execution_authority_halted"] is True
    assert result["stop_reason"] == "critical_checkpoint_write_failure"
    assert result["operating_mode"] == "HISTORICAL_RESEARCH"
    assert result["ticks_completed"] == 1  # Halted immediately on tick 1 — did NOT silently continue!
    assert result["broker_orders_submitted"] == 0
    assert result["critical_storage_failure"] is not None
    assert result["critical_storage_failure"]["grants_revoked"] == 1
    assert result["critical_storage_failure"]["emergency_stop_persisted"] is True

    # Active grant MUST now be revoked and emergency stop persisted on disk!
    assert grant_store.active_grants() == []
    revoked_grant = grant_store.get(issued.grant_id)
    assert revoked_grant is not None and revoked_grant.status == "revoked"
    estop = json.loads((tmp_path / "checkpoints" / "gateway_emergency_stop.json").read_text(encoding="utf-8"))
    assert estop["emergency_stop_active"] is True

    # Verify NO unauthorized execution can follow a storage failure via DemoExecutionGateway!
    secret = generate_bridge_secret()
    transport = MockBrokerTransport(
        account=demo_account,
        secret=secret,
        bid=3560.0,
        ask=3560.20,
        ea_boot_id="eaboot-test-01",
    )
    gw = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grant_store,
        ownership_registry=PositionOwnershipRegistry(storage),
        mode_machine=OperatingModeMachine(),
        account_monitor=AccountIdentityMonitor(),
        bridge_secret=secret,
    )
    assert gw.emergency_stop_active is True
    blocked = gw.submit_entry_intent(
        session_id="sess-storage-fail-test",
        grant_id=issued.grant_id,
        signal_id="sig-after-storage-failure",
        idempotency_key="idem-after-storage-failure",
        symbol="XAUUSD",
        side="SELL",
        strategy_version="v192_test",
        strategy_fingerprint=strat_fp,
        risk_config=DemoRiskConfig(),
        risk_config_fingerprint=risk_fp,
        spec=BrokerSymbolSpec(
            symbol="XAUUSD",
            digits=2,
            point=0.01,
            contract_size=100.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            stops_level_points=0,
            freeze_level_points=0,
            tick_size=0.01,
            tick_value=1.0,
            currency_profit="USD",
            account_currency="USD",
        ),
        ledger=SessionRiskLedger(
            daily_anchor_equity=10000.0,
            weekly_anchor_equity=10000.0,
            session_peak_equity=10000.0,
        ),
        bid=3560.0,
        ask=3560.20,
        stop_loss=3575.0,
        take_profit=3537.5,
        clock_verified=True,
    )
    assert blocked["ok"] is False
    assert blocked["decision_code"] == "BLOCKED_EMERGENCY_STOP"
    assert transport.positions == {}

    snap = build_v18_laboratory_snapshot(storage)
    assert snap["status_badge"] == "EMERGENCY STOPPED"
    assert snap["grants"]["active_count"] == 0
    assert snap["phase18_readiness"]["ready_for_controlled_smoke_test_request"] is False
    assert snap["storage_reliability"]["atomic_replace_retry_exhausted_total"] >= 1
    assert snap["storage_reliability"]["checkpoint_write_failures_total"] >= 1
