"""CONFLUENCE AI V1.9.2 — Clock Refresh Race & Periodic Engine A Clock Maintenance Tests.

Covers every required scenario from the V1.9.2 Final Experimental Closure Directive:
1. Configuration safety bounds (<= 600s refresh, <= 900s TTL, <= 1.0s NTP offset, <= 2.0s future skew).
2. Normal periodic read-only W32Time/NTP refresh (zero OS clock mutation, zero grants, zero policy renewal).
3. Blocking NTP timestamp race fix (6-second blocking refresh advances UTC/monotonic + live quote;
   zero false `future_dated_observation_rejected` / `clock_policy_blocked` events).
4. NTP timeout, delayed response, backoff, and hard 900-second TTL fail-closed enforcement.
5. Stale, invalid, excessive-offset (> 1.0s), future-dated (< -2.0s), and OS-mutation evidence rejection.
6. Forward and backward OS wall-clock jumps (fail-closed until verified NTP recovery; backward jump
   NEVER extends an authorized observation window thanks to monotonic elapsed deadline).
7. Session expiration DURING a blocking NTP refresh (terminates immediately as
   NO_TRADE_OBSERVATION_WINDOW_EXPIRED; never extends window or issues grant even on eligible signal).
8. Winter clock policy expiration DURING a blocking NTP refresh (fails closed, zero auto-renewal,
   zero UTC+3 transition).
9. Process restart behavior (honors persisted evidence age & original hard window expiration).
10. Engine A headless process (`run_engine_a_process`) periodic clock maintenance integration.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

import pytest

from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, BridgeHeartbeat, LocalBridgeFilesystem
from engine.execution.clock_normalizer import (
    WINDOWS_CLOCK_EVIDENCE_REL_PATH,
    EngineAClockMaintenanceManager,
    WinterBoundedMappingPolicy,
    WinterClockPolicyAuthorizationStore,
    load_fresh_windows_clock_evidence,
    validate_windows_clock_evidence,
)
from engine.execution.conditional_smoke import (
    ConditionalDemoSmokeController,
    ConditionalSmokeLifecycleState,
)
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.runtime_workers import run_engine_a_process
from engine.storage import ResearchStorage
from tests.test_v192_conditional_smoke import (
    DEMO_FP,
    DEMO_TERM,
    _build_valid_sell_frames,
    _setup_isolated_lab,
    _xau_spec,
)


class _MutableClock:
    """Deterministic paired UTC wall-clock + monotonic clock for simulating blocking refreshes & jumps."""

    def __init__(self, start_utc: datetime, start_mono: float = 1000.0) -> None:
        self.wall = start_utc.astimezone(timezone.utc)
        self.mono = float(start_mono)

    def now_utc(self) -> datetime:
        return self.wall

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.wall = self.wall + timedelta(seconds=seconds)
        self.mono += float(seconds)

    def jump_wall_only(self, delta_seconds: float) -> None:
        self.wall = self.wall + timedelta(seconds=delta_seconds)


def _write_clock_evidence(
    data_root: Path,
    captured_utc: datetime,
    *,
    offsets: list[float] | None = None,
    service: str = "Running",
    source: str = "time.windows.com,0x9",
    leap: str = "0(no warning)",
    correction_applied: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "v1.9.2-windows-clock-evidence",
        "captured_at_utc": captured_utc.astimezone(timezone.utc).isoformat(),
        "utc": captured_utc.astimezone(timezone.utc).isoformat(),
        "service": service,
        "source": source,
        "leap": leap,
        "offset_seconds": list(offsets) if offsets is not None else [-0.04, -0.05, -0.03],
        "correction_applied": correction_applied,
    }
    target = data_root / WINDOWS_CLOCK_EVIDENCE_REL_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def _activate_winter_policy(data_root: Path, *, activated_at: datetime) -> WinterClockPolicyAuthorizationStore:
    store = WinterClockPolicyAuthorizationStore(data_root)
    pol = WinterBoundedMappingPolicy(
        broker_server_exact="MetaQuotes-Demo",
        account_fingerprint_exact=DEMO_FP,
        terminal_identity_exact=DEMO_TERM,
        winter_offset_seconds=7200,
        activated_at_utc=activated_at.astimezone(timezone.utc).isoformat(),
        activated_in_production=True,
    )
    store.save_authorized_state(policy=pol, operator_approval_note="V1.9.2 clock hardening test")
    return store


def test_clock_maintenance_config_bounds_reject_unsafe_limits(tmp_path: Path):
    with pytest.raises(ValueError, match="refresh_interval_seconds"):
        EngineAClockMaintenanceManager(data_root=tmp_path, refresh_interval_seconds=601.0)
    with pytest.raises(ValueError, match="refresh_interval_seconds"):
        EngineAClockMaintenanceManager(data_root=tmp_path, refresh_interval_seconds=0.0)
    with pytest.raises(ValueError, match="evidence_ttl_seconds"):
        EngineAClockMaintenanceManager(data_root=tmp_path, evidence_ttl_seconds=901.0)
    with pytest.raises(ValueError, match="max_ntp_offset_seconds"):
        EngineAClockMaintenanceManager(data_root=tmp_path, max_ntp_offset_seconds=1.5)
    with pytest.raises(ValueError, match="max_future_skew_seconds"):
        EngineAClockMaintenanceManager(data_root=tmp_path, max_future_skew_seconds=2.5)


def test_clock_maintenance_normal_operation_resamples_and_never_mutates_os_or_grants(tmp_path: Path):
    t0 = datetime(2026, 12, 29, 14, 0, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    store = _activate_winter_policy(tmp_path, activated_at=t0 - timedelta(hours=1))
    pol_bytes_before = store.path.read_bytes()
    storage = ResearchStorage(tmp_path)
    grants = DemoSessionGrantStore(storage)

    calls = {"n": 0}

    def _capture() -> dict[str, Any]:
        calls["n"] += 1
        clk.advance(5.0)  # Realistic 5s blocking w32tm stripchart latency
        return _write_clock_evidence(tmp_path, clk.now_utc())

    mgr = EngineAClockMaintenanceManager(
        data_root=tmp_path,
        refresh_interval_seconds=540.0,
        capture_fn=_capture,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )

    # First tick: missing evidence -> triggers read-only refresh, re-samples now_utc = t0 + 5s!
    r1 = mgr.maybe_refresh_and_load(policy_store=store)
    assert calls["n"] == 1
    assert r1["refreshed"] is True
    assert r1["now_utc"] == t0 + timedelta(seconds=5)
    assert r1["refresh_duration_sec"] == 5.0
    assert r1["fail_closed_reason"] is None
    assert r1["validation"]["valid"] is True
    assert r1["evidence_age_seconds"] == 0.0
    assert r1["telemetry"]["modifies_os_clock"] is False
    assert r1["telemetry"]["auto_renews_policy"] is False
    assert r1["telemetry"]["issues_execution_grants"] is False

    # Second tick 300s later: still well within 540s interval -> zero redundant refresh!
    clk.advance(300.0)
    r2 = mgr.maybe_refresh_and_load(policy_store=store)
    assert calls["n"] == 1
    assert r2["refresh_attempted"] is False
    assert r2["fail_closed_reason"] is None
    assert r2["evidence_age_seconds"] == 300.0

    # Third tick at +545s total since last refresh -> triggers periodic refresh cleanly!
    clk.advance(245.0)
    r3 = mgr.maybe_refresh_and_load(policy_store=store)
    assert calls["n"] == 2
    assert r3["refreshed"] is True
    assert r3["evidence_age_seconds"] == 0.0
    assert r3["fail_closed_reason"] is None

    # Winter policy file untouched, zero execution grants ever created!
    assert store.path.read_bytes() == pol_bytes_before
    assert grants.list_grants() == []


def test_blocking_ntp_refresh_race_fixed_resamples_now_without_false_future_block(tmp_path: Path):
    """Exact Phase H bug reproduction: a 6-second blocking NTP refresh writes captured_at_utc = t0+6s
    and live EA quote advances to t0+6s. Controller MUST re-sample now = t0+6s after refresh,
    emit ZERO clock_policy_blocked events, and evaluate the M1 bar cleanly on the same tick!"""
    t0 = datetime(2026, 12, 29, 14, 10, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    frames = _build_valid_sell_frames(now_utc=t0 + timedelta(seconds=6))
    # Force non-chasing rejection (bullish M1 bar inside bearish M5) so we test clean bar evaluation
    frames["M1"][-1]["close"] = frames["M1"][-1]["open"] + 0.05
    bid = frames["M1"][-1]["close"]

    storage, transport, grants, _, gateway, journal, _ = _setup_isolated_lab(
        tmp_path, now=t0, bid=bid, ask=bid + 0.15
    )
    # Remove existing evidence so tick 1 MUST perform a blocking refresh
    (storage.root / WINDOWS_CLOCK_EVIDENCE_REL_PATH).unlink(missing_ok=True)

    def _blocking_refresh() -> dict[str, Any]:
        # Simulate 6s blocking NTP probe during which MT5 EA also emits a fresh quote at t0 + 6s!
        clk.advance(6.0)
        transport.sim_now = clk.now_utc()
        transport.account = transport.account.model_copy(update={"snapshot_utc": clk.now_utc().isoformat()})
        return _write_clock_evidence(storage.root, clk.now_utc())

    ctrl = ConditionalDemoSmokeController(
        storage=storage,
        gateway=gateway,
        grant_store=grants,
        journal_store=journal,
        clock_refresh_fn=_blocking_refresh,
        margin_calc_fn=lambda s, v, p: 3600.0,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )
    ctrl.initialize_authorization(operator_approval_note="Blocking NTP race fix test", now_utc=t0)

    st = ctrl.step(frames=frames, spec=_xau_spec())
    assert st["lifecycle_state"] == ConditionalSmokeLifecycleState.OBSERVING.value
    assert st["bars_evaluated_count"] == 1  # Evaluated cleanly on the VERY SAME tick!
    assert st["last_clock_refresh_utc"] == (t0 + timedelta(seconds=6)).isoformat()

    eval_lines = [
        json.loads(ln)
        for ln in (storage.root / "checkpoints" / "conditional_smoke_evaluations.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    events = [e["event"] for e in eval_lines]
    assert "clock_policy_blocked" not in events  # ZERO false future_dated_observation_rejected!
    assert "clock_refresh_succeeded" in events
    assert "bar_rejected" in events


def test_ntp_timeout_backoff_and_900s_ttl_fail_closed(tmp_path: Path):
    t0 = datetime(2026, 12, 29, 14, 20, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    store = _activate_winter_policy(tmp_path, activated_at=t0 - timedelta(hours=1))
    _write_clock_evidence(tmp_path, t0)

    attempts = {"n": 0}

    def _timeout_capture() -> dict[str, Any]:
        attempts["n"] += 1
        clk.advance(15.0)
        raise TimeoutError("w32tm NTP probe timed out after 15s")

    mgr = EngineAClockMaintenanceManager(
        data_root=tmp_path,
        refresh_interval_seconds=540.0,
        retry_backoff_seconds=60.0,
        capture_fn=_timeout_capture,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )

    # At +550s: refresh attempted, times out (+15s -> age=565s <= 900s TTL -> still valid during headroom!)
    clk.advance(550.0)
    r1 = mgr.maybe_refresh_and_load(policy_store=store)
    assert attempts["n"] == 1
    assert r1["refreshed"] is False
    assert r1["fail_closed_reason"] is None  # Still within 900s TTL headroom
    assert r1["evidence_age_seconds"] == 565.0
    assert "TimeoutError" in str(r1["telemetry"]["last_error"])

    # 10s later: retry backoff prevents hammering NTP!
    clk.advance(10.0)
    r2 = mgr.maybe_refresh_and_load(policy_store=store)
    assert attempts["n"] == 1
    assert r2["refresh_attempted"] is False

    # Advance past 900s TTL (total age > 900s) with NTP still timing out -> HARD FAIL CLOSED!
    clk.advance(340.0)
    r3 = mgr.maybe_refresh_and_load(policy_store=store)
    assert attempts["n"] == 2
    assert r3["refreshed"] is False
    assert r3["evidence"] is None
    assert r3["validation"]["valid"] is False
    assert r3["fail_closed_reason"] == "clock_evidence_stale_or_missing"


def test_stale_excessive_offset_future_dated_and_mutation_evidence_rejected_fail_closed(tmp_path: Path):
    t0 = datetime(2026, 12, 29, 14, 30, 0, tzinfo=timezone.utc)

    # 1. Excessive NTP offset (> 1.0s)
    v_off = validate_windows_clock_evidence({"service": "Running", "source": "time.windows.com", "leap": "0", "offset_seconds": [0.1, 1.25], "correction_applied": False})
    assert v_off["valid"] is False
    assert v_off["ntp_offsets_within_1s"] is False

    # 2. Local CMOS / Stopped service / Leap 3 / OS clock mutation prohibited
    assert validate_windows_clock_evidence({"service": "Stopped", "source": "time.windows.com", "leap": "0", "offset_seconds": [0.02], "correction_applied": False})["valid"] is False
    assert validate_windows_clock_evidence({"service": "Running", "source": "Local CMOS Clock", "leap": "0", "offset_seconds": [0.02], "correction_applied": False})["valid"] is False
    assert validate_windows_clock_evidence({"service": "Running", "source": "time.windows.com", "leap": "3(not synchronized)", "offset_seconds": [0.02], "correction_applied": False})["valid"] is False
    assert validate_windows_clock_evidence({"service": "Running", "source": "time.windows.com", "leap": "0", "offset_seconds": [0.02], "correction_applied": True})["valid"] is False

    # 3. Future-dated clock evidence (> 2.0s ahead of local UTC) rejected fail-closed!
    _write_clock_evidence(tmp_path, t0 + timedelta(seconds=3.5))
    ev, age = load_fresh_windows_clock_evidence(tmp_path, max_age_seconds=900.0, max_future_skew_seconds=2.0, now_utc=t0)
    assert ev is None
    assert age is not None and age < -2.0


def test_forward_and_backward_os_clock_jumps_fail_closed_and_monotonic_prevents_extension(tmp_path: Path):
    t0 = datetime(2026, 12, 29, 14, 40, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    store = _activate_winter_policy(tmp_path, activated_at=t0 - timedelta(hours=1))
    _write_clock_evidence(tmp_path, t0)

    allow_ntp = {"ok": False}

    def _cond_capture() -> dict[str, Any]:
        clk.advance(1.0)
        if not allow_ntp["ok"]:
            raise OSError("NTP unreachable during clock jump")
        return _write_clock_evidence(tmp_path, clk.now_utc())

    mgr = EngineAClockMaintenanceManager(
        data_root=tmp_path,
        refresh_interval_seconds=540.0,
        retry_backoff_seconds=5.0,
        capture_fn=_cond_capture,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )

    # Tick 1: baseline healthy (age=0s)
    r0 = mgr.maybe_refresh_and_load(policy_store=store)
    assert r0["fail_closed_reason"] is None

    # Forward OS wall-clock jump (+120s wall while monotonic only +1s!) AND NTP unreachable ->
    # MUST fail closed (`unverified_clock_jump_fail_closed`) even though pre-jump file age is only 121s < 900s!
    clk.advance(1.0)
    clk.jump_wall_only(120.0)
    r_jump = mgr.maybe_refresh_and_load(policy_store=store)
    assert r_jump["clock_jump_detected"] is True
    assert mgr.clock_jumps_detected == 1
    assert r_jump["evidence"] is None
    assert r_jump["validation"]["valid"] is False
    assert r_jump["fail_closed_reason"] == "unverified_clock_jump_fail_closed"

    # Once fresh read-only NTP verification succeeds -> recovers cleanly!
    allow_ntp["ok"] = True
    clk.advance(10.0)
    r_rec = mgr.maybe_refresh_and_load(policy_store=store)
    assert r_rec["refreshed"] is True
    assert r_rec["fail_closed_reason"] is None
    assert r_rec["validation"]["valid"] is True

    # Backward OS wall-clock jump during active ConditionalDemoSmokeController window MUST NOT extend deadline!
    t_b = datetime(2026, 12, 29, 15, 0, 0, tzinfo=timezone.utc)
    clk_b = _MutableClock(t_b)
    frames = _build_valid_sell_frames(now_utc=t_b)
    frames["M1"][-1]["close"] = frames["M1"][-1]["open"] + 0.05
    bid = frames["M1"][-1]["close"]
    storage, transport, grants, _, gateway, journal, _ = _setup_isolated_lab(
        tmp_path / "backward", now=t_b, bid=bid, ask=bid + 0.15
    )
    ctrl = ConditionalDemoSmokeController(
        storage=storage,
        gateway=gateway,
        grant_store=grants,
        journal_store=journal,
        clock_refresh_fn=lambda: _write_clock_evidence(storage.root, clk_b.now_utc()),
        utc_now_fn=clk_b.now_utc,
        monotonic_fn=clk_b.monotonic,
    )
    ctrl.initialize_authorization(operator_approval_note="Backward clock jump monotonic guard", now_utc=t_b)
    st1 = ctrl.step(frames=frames, spec=_xau_spec())
    assert st1["lifecycle_state"] == ConditionalSmokeLifecycleState.OBSERVING.value

    # Monotonic advances full 1,805s (> 1,800s window), while OS wall clock jumps BACKWARD by -600s!
    clk_b.advance(1805.0)
    clk_b.jump_wall_only(-600.0)
    assert clk_b.now_utc() < datetime.fromisoformat(st1["window_expires_at_utc"])
    st_exp = ctrl.step(frames=frames, spec=_xau_spec())
    assert st_exp["lifecycle_state"] == ConditionalSmokeLifecycleState.TERMINATED.value
    assert st_exp["terminal_outcome"] == "NO_TRADE_OBSERVATION_WINDOW_EXPIRED"
    assert "monotonic_elapsed_deadline_reached" in str(st_exp["terminal_reason"])
    assert len(st_exp["issued_grant_ids"]) == 0


def test_session_expiration_during_blocking_ntp_refresh_never_extends_window_or_issues_grant(tmp_path: Path):
    """If only 4s remain in the observation window when a blocking NTP refresh takes 8s,
    controller MUST immediately terminate with NO_TRADE_OBSERVATION_WINDOW_EXPIRED and 0 grants
    even if an eligible SELL signal is present!"""
    t0 = datetime(2026, 12, 29, 15, 30, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    frames_start = _build_valid_sell_frames(now_utc=t0)
    bid = frames_start["M1"][-1]["close"]
    storage, transport, grants, _, gateway, journal, _ = _setup_isolated_lab(
        tmp_path, now=t0, bid=bid, ask=bid + 0.15
    )

    def _slow_refresh() -> dict[str, Any]:
        clk.advance(8.0)  # Crosses t0 + 1800s window boundary DURING blocking refresh!
        transport.sim_now = clk.now_utc()
        transport.account = transport.account.model_copy(update={"snapshot_utc": clk.now_utc().isoformat()})
        return _write_clock_evidence(storage.root, clk.now_utc())

    ctrl = ConditionalDemoSmokeController(
        storage=storage,
        gateway=gateway,
        grant_store=grants,
        journal_store=journal,
        clock_refresh_fn=_slow_refresh,
        margin_calc_fn=lambda s, v, p: 3600.0,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )
    ctrl.initialize_authorization(operator_approval_note="Expiry during blocking NTP test", now_utc=t0)

    # Jump to 4s before window expiration (t0 + 1796s) with stale evidence forcing a blocking refresh
    clk.advance(1796.0)
    transport.sim_now = clk.now_utc()
    transport.account = transport.account.model_copy(update={"snapshot_utc": clk.now_utc().isoformat()})
    frames_late = _build_valid_sell_frames(now_utc=clk.now_utc())  # Perfectly eligible SELL signal!

    st = ctrl.step(frames=frames_late, spec=_xau_spec())
    assert st["lifecycle_state"] == ConditionalSmokeLifecycleState.TERMINATED.value
    assert st["terminal_outcome"] == "NO_TRADE_OBSERVATION_WINDOW_EXPIRED"
    assert len(st["issued_grant_ids"]) == 0
    assert len(grants.list_grants()) == 0
    assert len(transport.dispatched_commands) == 0


def test_winter_policy_expiration_during_blocking_refresh_fails_closed_no_auto_renewal(tmp_path: Path):
    """If the winter-only clock policy hits hard_expires_at_utc (2027-03-28T00:00:00Z) DURING
    a blocking NTP refresh, manager MUST immediately fail closed with zero auto-renewal!"""
    t_pre_dst = datetime(2027, 3, 27, 23, 59, 57, tzinfo=timezone.utc)
    clk = _MutableClock(t_pre_dst)
    store = _activate_winter_policy(tmp_path, activated_at=datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc))
    pol_bytes_before = store.path.read_bytes()

    def _crossing_refresh() -> dict[str, Any]:
        clk.advance(6.0)  # Now 2027-03-28T00:00:03Z -> past hard expiry!
        return _write_clock_evidence(tmp_path, clk.now_utc())

    mgr = EngineAClockMaintenanceManager(
        data_root=tmp_path,
        refresh_interval_seconds=540.0,
        capture_fn=_crossing_refresh,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )
    res = mgr.maybe_refresh_and_load(policy_store=store)
    assert res["policy_active"] is False
    assert res["effective_policy"].activated_in_production is False
    assert res["evidence"] is None
    assert res["fail_closed_reason"] == "winter_clock_policy_expired_during_refresh"
    assert store.path.read_bytes() == pol_bytes_before  # Zero automatic policy renewal!


def test_process_restart_honors_persisted_evidence_age_and_refreshes_if_stale(tmp_path: Path):
    t0 = datetime(2026, 12, 29, 16, 0, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    store = _activate_winter_policy(tmp_path, activated_at=t0 - timedelta(hours=2))
    # Persist stale evidence (950s old) simulating a long process downtime before restart
    _write_clock_evidence(tmp_path, t0 - timedelta(seconds=950))

    refreshes = {"n": 0}

    def _capture() -> dict[str, Any]:
        refreshes["n"] += 1
        clk.advance(3.0)
        return _write_clock_evidence(tmp_path, clk.now_utc())

    restarted_mgr = EngineAClockMaintenanceManager(
        data_root=tmp_path,
        refresh_interval_seconds=540.0,
        capture_fn=_capture,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )
    res = restarted_mgr.maybe_refresh_and_load(policy_store=store)
    assert refreshes["n"] == 1
    assert res["refreshed"] is True
    assert res["fail_closed_reason"] is None
    assert res["evidence_age_seconds"] == 0.0


def test_engine_a_headless_process_periodic_clock_maintenance_integration(tmp_path: Path):
    """Verify run_engine_a_process() performs bounded periodic read-only clock maintenance,
    re-samples UTC after blocking refresh, permits winter-normalized ticks cleanly, and NEVER
    issues execution grants or submits broker orders."""
    t0 = datetime(2026, 12, 29, 16, 15, 0, tzinfo=timezone.utc)
    clk = _MutableClock(t0)
    data_root = tmp_path / "data"
    bridge_root = tmp_path / "bridge"
    storage = ResearchStorage(data_root)
    storage.ensure_structure()
    _activate_winter_policy(data_root, activated_at=t0 - timedelta(hours=2))

    LocalBridgeFilesystem(bridge_root)
    (bridge_root / "state").mkdir(parents=True, exist_ok=True)
    (bridge_root / "inbox").mkdir(parents=True, exist_ok=True)

    def _write_live_hb(at_utc: datetime, seq: int) -> None:
        raw_server_epoch = int(at_utc.timestamp()) + 7200
        hb = BridgeHeartbeat(
            protocol_version=BRIDGE_PROTOCOL_VERSION,
            ea_version="1.9.2",
            ea_boot_id="eaboot-maint-test-001",
            heartbeat_seq=seq,
            heartbeat_utc=at_utc.isoformat(),
            terminal_connected=True,
            trade_allowed=True,
            expert_trade_allowed=False,
            account_trade_mode="DEMO",
            account_margin_mode="RETAIL_HEDGING",
            masked_login="******0001",
            account_fingerprint=DEMO_FP,
            broker_server="MetaQuotes-Demo",
            terminal_identity=DEMO_TERM,
            balance=1000000.0,
            equity=1000000.0,
            free_margin=1000000.0,
            bid=3600.00,
            ask=3600.15,
            spread_points=15,
            quote_time_msc=raw_server_epoch * 1000,
            quote_time_utc=datetime.fromtimestamp(raw_server_epoch, tz=timezone.utc).isoformat(),
            server_time_epoch=raw_server_epoch,
            gmt_time_epoch=int(at_utc.timestamp()),
            quote_age_server_sec=0,
        )
        (bridge_root / "state" / "heartbeat.json").write_text(hb.model_dump_json(), encoding="utf-8")

    # Seed initial heartbeat before blocking refresh
    _write_live_hb(t0, 1)
    ref_calls = {"n": 0}

    def _blocking_capture() -> dict[str, Any]:
        ref_calls["n"] += 1
        clk.advance(6.0)
        _write_live_hb(clk.now_utc(), 1 + ref_calls["n"])
        return _write_clock_evidence(data_root, clk.now_utc())

    # Start 6s prior to real wall-clock so after the simulated 6s blocking refresh completes,
    # the live EA heartbeat lands at exact real UTC (0s age in LocalBridgeFilesystem.read_heartbeat).
    real_t0 = datetime.now(timezone.utc) - timedelta(seconds=6.0)
    clk.wall = real_t0
    _activate_winter_policy(data_root, activated_at=real_t0 - timedelta(hours=2))
    _write_live_hb(real_t0, 1)

    res = run_engine_a_process(
        storage=storage,
        mode="MT5_OBSERVATION",
        bridge_root=bridge_root,
        poll_interval_seconds=0.05,
        max_ticks=3,
        clock_refresh_interval_seconds=540.0,
        clock_refresh_fn=_blocking_capture,
        utc_now_fn=clk.now_utc,
        monotonic_fn=clk.monotonic,
    )
    assert res["ok"] is True
    assert res["ticks_completed"] == 3
    assert res["broker_orders_submitted"] == 0
    assert ref_calls["n"] == 1  # Refreshed once on tick 1, reused fresh evidence on ticks 2 & 3!

    cp = json.loads((data_root / "checkpoints" / "engine_a_checkpoint.json").read_text(encoding="utf-8"))
    assert cp["normalized_ticks_permitted"] == 3
    assert cp["normalized_ticks_rejected"] == 0
    assert cp["clock_maintenance"]["enabled"] is True
    assert cp["clock_maintenance"]["read_only"] is True
    assert cp["clock_maintenance"]["modifies_os_clock"] is False
    assert cp["clock_maintenance"]["auto_renews_policy"] is False
    assert cp["clock_maintenance"]["issues_execution_grants"] is False
    assert cp["clock_maintenance"]["refreshes_succeeded"] == 1
    assert cp["clock_maintenance"]["fail_closed_reason"] is None
    assert DemoSessionGrantStore(storage).list_grants() == []
    assert list((bridge_root / "inbox").glob("*")) == []
