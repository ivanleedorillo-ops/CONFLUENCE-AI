"""Phase D — Independent OS Subprocess Verification of Continuous Dual-Engine Architecture.

Spawns REAL independent Python OS processes (`engine-a-run` AND `engine-b-run`) concurrently
against an isolated temporary data root with ZERO browser open, proving:
1. Engine A runs headless, observes synthetic MT5 account & quotes, reconciles human manual
   interventions, updates durable checkpoints & dual-engine heartbeats, and submits 0 orders.
2. Engine B runs concurrently as a separate OS process, executes a queued bounded offline
   historical research job (local deterministic), executes deterministic 5-agent post-trade
   reviews on closed journal entries, appends persistent research memory, persists durable
   checkpoints, consumes 0 external NVIDIA calls, and NEVER mutates Engine A's frozen strategy.
3. Pending V1.6.2 matched experiments and V1.7.3 frozen proposals remain available & unexecuted.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from agents.v162_orchestrator import inspect_v162_production_status
from agents.v173_runner import summarize_v173_proposals_status
from agents.worker import BackgroundResearchWorker
from engine.execution.account import snapshot_from_raw_account
from engine.execution.dual_engine import DualEngineCoordinator
from engine.execution.intervention import ExitOutcomeClass, OwnedPositionRecord, PositionOwnershipRegistry
from engine.execution.journal import BeforeEntryRecord, TradeJournalStore
from engine.storage import ResearchStorage


def _write_synthetic_parquet(storage: ResearchStorage) -> Path:
    n = 300
    ts = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    prices = 2600.0 + np.cumsum(np.sin(np.arange(n) / 6.0) * 2.5)
    df = pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": prices,
            "high": prices + 3.0,
            "low": prices - 3.0,
            "close": prices + 0.5,
            "tick_volume": [150] * n,
            "spread": [20] * n,
        }
    )
    rel = Path("market_data/processed/SYNTH_XAUUSD_H1.parquet")
    return storage.atomic_write_parquet(df, rel, overwrite=True)


def test_engine_a_and_engine_b_run_concurrently_as_real_headless_os_processes(tmp_path: Path):
    """Spawn Engine A and Engine B as two separate real OS child processes (zero browser required)."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    ds_path = _write_synthetic_parquet(storage)

    # 1. Freeze active strategy on Engine A (must stay untouched by Engine B!)
    coord = DualEngineCoordinator(storage)
    frozen = coord.assign_frozen_strategy(
        strategy_version="ma20-60-protected-v2-frozen",
        strategy_fingerprint="f" * 64,
        symbol="XAUUSD",
        lifecycle_stage="DEMO_CANDIDATE",
        actor="operator",
    )

    # 2. Register an AI-owned position & create synthetic fixture simulating a human breakeven move
    ownership = PositionOwnershipRegistry(storage)
    ownership.register_ai_position(
        OwnedPositionRecord(
            position_ticket=910001,
            order_ticket=810001,
            deal_ticket=710001,
            intent_id="int-proc-01",
            session_id="sess-proc-01",
            signal_id="sig-proc-01",
            symbol="XAUUSD",
            side="BUY",
            magic_number=180001,
            strategy_version="ma20-60-protected-v2-frozen",
            original_volume=0.02,
            original_entry_price=2650.0,
            original_stop_loss=2647.5,
            original_take_profit=2655.0,
            planned_cash_risk=5.74,
            current_volume=0.02,
            current_stop_loss=2647.5,
            current_take_profit=2655.0,
            current_price=2650.5,
            opened_at_utc=datetime.now(timezone.utc).isoformat(),
        )
    )
    demo_acct = snapshot_from_raw_account(
        login=50888111, server="Demo-Subproc", trade_mode_int=0, margin_mode_int=2,
        currency="USD", balance=10000.0, equity=10025.0, floating_pnl=25.0, credit=0.0,
        margin_used=50.0, free_margin=9975.0, margin_level=20000.0, leverage=100,
        trade_allowed=True, trade_expert_allowed=False, connected=True,
        terminal_identity="C:\\MT5_Demo", snapshot_utc=datetime.now(timezone.utc).isoformat(),
    )
    fixture_path = tmp_path / "engine_a_fixture.json"
    fixture_path.write_text(
        json.dumps(
            {
                "account": demo_acct.model_dump(),
                "open_positions": [
                    {
                        "position_ticket": 910001,
                        "symbol": "XAUUSD",
                        "side": "BUY",
                        "magic_number": 180001,
                        "volume": 0.02,
                        "entry_price": 2650.0,
                        "current_price": 2652.0,
                        "stop_loss": 2650.0,  # Human moved SL to breakeven!
                        "take_profit": 2655.0,
                        "floating_pnl": 4.0,
                    }
                ],
                "recent_deals": [],
            }
        ),
        encoding="utf-8",
    )

    # 3. Enqueue one local deterministic historical research job & record one closed trade for Engine B
    worker = BackgroundResearchWorker(storage)
    worker.control("enable")
    worker.enqueue(
        dataset_path=str(ds_path),
        symbol="XAUUSD",
        timeframe="H1",
        requested_provider="local_deterministic",
        experiment_name="Phase D Headless Engine B Historical Job",
        strategy_override="ma_crossover",
        evaluation_mode="research_60_20_20",
    )
    journal = TradeJournalStore(storage)
    je = journal.open_entry(
        session_id="sess-proc-01",
        intent_id="int-proc-00",
        symbol="XAUUSD",
        before_entry=BeforeEntryRecord(
            strategy_version="ma20-60-protected-v2-frozen",
            signal_id="sig-proc-00",
            entry_rationale="Headless Engine B post-trade review fixture",
            intended_direction="BUY",
            planned_entry=2640.0,
            stop_loss=2638.0,
            take_profit=2644.0,
            planned_risk_cash=4.74,
            intended_volume=0.02,
            estimated_costs_cash=0.74,
            recorded_at_utc=datetime.now(timezone.utc).isoformat(),
        ),
    )
    journal.close_entry(
        je.journal_id,
        actual_closing_price=2638.0,
        gross_realized_pnl=-4.0,
        net_realized_pnl=-4.74,
        commission_cash=0.14,
        holding_duration_seconds=900.0,
        exit_reason=ExitOutcomeClass.STOP_LOSS_EXIT,
        manual_intervention_status=False,
        evidence_quality="verified_observed",
    )

    # 4. Launch Engine A AND Engine B concurrently as real OS child processes!
    repo_root = Path(__file__).resolve().parents[1]
    proc_a = subprocess.Popen(
        [
            sys.executable, "-m", "engine.cli",
            "--data-root", str(tmp_path),
            "engine-a-run",
            "--mode", "MT5_OBSERVATION",
            "--fixture-json", str(fixture_path),
            "--poll-interval", "0.1",
            "--max-ticks", "3",
        ],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    proc_b = subprocess.Popen(
        [
            sys.executable, "-m", "engine.cli",
            "--data-root", str(tmp_path),
            "engine-b-run",
            "--poll-interval", "0.1",
            "--max-ticks", "2",
        ],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    out_a, err_a = proc_a.communicate(timeout=45)
    out_b, err_b = proc_b.communicate(timeout=45)
    assert proc_a.returncode == 0, f"Engine A failed: {err_a}\n{out_a}"
    assert proc_b.returncode == 0, f"Engine B failed: {err_b}\n{out_b}"

    res_a = json.loads(out_a)
    res_b = json.loads(out_b)

    # Verify Engine A ran as distinct PID, observed fixture, detected human breakeven intervention, 0 broker orders!
    assert res_a["ok"] is True
    assert res_a["pid"] != res_b["pid"]
    assert res_a["ticks_completed"] == 3
    assert res_a["interventions_detected_total"] == 1
    assert res_a["broker_orders_submitted"] == 0
    assert (tmp_path / "checkpoints" / "engine_a_checkpoint.json").is_file()

    # Verify Engine B ran independently, executed historical research job + post-trade review + memory, 0 NVIDIA calls!
    assert res_b["ok"] is True
    assert res_b["ticks_completed"] == 2
    assert res_b["research_jobs_processed"] == 1
    assert res_b["post_trade_reviews_completed"] == 1
    assert res_b["memory_records_appended"] == 1
    assert res_b["external_nvidia_requests_used"] == 0
    assert (tmp_path / "checkpoints" / "engine_b_checkpoint.json").is_file()
    assert (tmp_path / "trade_journal" / "post_trade_reviews" / f"{je.journal_id}.json").is_file()

    # Verify Engine A's frozen strategy assignment remained completely untouched by Engine B!
    health = coord.runtime_health_snapshot()
    assert health["engine_a"]["frozen_strategy"]["strategy_version"] == frozen["strategy_version"]
    assert health["engine_a"]["frozen_strategy"]["strategy_fingerprint"] == frozen["strategy_fingerprint"]


def test_v162_and_v173_production_status_never_falsely_report_executed(tmp_path: Path):
    """Verify pending V1.6.2 & V1.7.3 plans stay cleanly awaiting authorization/approval."""
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    v162 = inspect_v162_production_status(storage)
    assert v162["production_status"] == "awaiting_authorization"
    assert v162["external_inference_consumed"] == 0

    v173 = summarize_v173_proposals_status(storage)
    assert v173["production_execution_enabled"] is False
