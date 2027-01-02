"""Command-line entry point for the CONFLUENCE AI Python research engine (V1.1 + V1.2)."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from agents.budget_ledger import (
    BudgetLimitExceededError,
    ConcurrencyLimitExceededError,
    CorruptedBudgetLedgerError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.external_grants import ExternalGrantStore
from agents.memory import ResearchMemoryStore
from agents.providers.nvidia_nim import (
    DEFAULT_EXPERIMENT_DEADLINE_SECONDS,
    SUPPORTED_NVIDIA_MODELS,
    VALID_REASONING_MODES,
    ExperimentDeadlineExceededError,
    NvidiaNimConfig,
    NvidiaNimProvider,
    default_research_timeout_seconds,
)
from agents.research_registry import ResearchRegistryStore
from agents.roles import ResearchCoordinatorAgent, decode_pinned_params_b64
from agents.worker import BackgroundResearchWorker
from backtesting import ENGINE_VERSION
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from backtesting.validation import (
    run_cost_sensitivity,
    run_out_of_sample_evaluation,
    run_walk_forward_validation,
)
from engine import __version__
from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
from engine.config import PRIMARY_RESEARCH_TIMEFRAMES, ResearchConfig, get_instrument_spec
from engine.data.acquisition import HistoricalAcquisitionManager
from engine.data.market_library import HistoricalMarketLibrary
from engine.data.protocol import VALID_EVALUATION_PROTOCOLS, build_evaluation_manifest_and_slice
from engine.data.validation import validate_ohlcv
from engine.pipeline import sync_mt5_dataset
from engine.storage import ResearchStorage


def _emit(payload: dict[str, Any], exit_code: int = 0) -> int:
    print(json.dumps(payload, indent=2, default=str))
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="confluence-engine",
        description="CONFLUENCE AI local-first historical market research CLI (simulation only).",
    )
    parser.add_argument(
        "--data-root",
        default=None,
        help="Override research data root (defaults to CONFLUENCE_DATA_ROOT or E:\\CONFLUENCE-DATA)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    diag = sub.add_parser("diagnostics", help="Read-only diagnostics for Python runtime, E: storage, and MT5.")
    diag.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])

    sync = sub.add_parser("sync-mt5", help="Fetch and validate historical OHLCV bars from MT5 (read-only).")
    sync.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])
    sync.add_argument("--timeframes", nargs="+", default=list(PRIMARY_RESEARCH_TIMEFRAMES))
    sync.add_argument("--days", type=int, default=90)

    val = sub.add_parser("validate-dataset", help="Re-validate an existing processed Parquet dataset.")
    val.add_argument("--path", required=True)
    val.add_argument("--symbol", required=True)
    val.add_argument("--timeframe", required=True)

    bt = sub.add_parser("run-backtest", help="Execute a deterministic historical simulation.")
    bt.add_argument("--dataset-path", required=True)
    bt.add_argument("--symbol", required=True)
    bt.add_argument("--timeframe", required=True)
    bt.add_argument("--strategy", required=True, choices=["buy_and_hold", "ma_crossover", "rsi_signal", "breakout"])
    bt.add_argument("--params-json", default="{}")
    bt.add_argument("--params-b64", default=None)
    bt.add_argument("--initial-equity", type=float, default=10000.0)
    bt.add_argument("--fixed-lots", type=float, default=0.10)
    bt.add_argument("--slippage-points", type=float, default=None)
    bt.add_argument("--commission", type=float, default=None)
    bt.add_argument("--seed", type=int, default=42)
    bt.add_argument("--train-ratio", type=float, default=0.70)
    bt.add_argument("--run-id", default=None)
    bt.add_argument("--with-validation", action="store_true")
    bt.add_argument("--save-artifacts", action="store_true")

    rc = sub.add_parser("run-research-cycle", help="Run the 5-agent collaborative research cycle and persist memory.")
    rc.add_argument("--dataset-path", required=True)
    rc.add_argument("--dataset-id", default=None)
    rc.add_argument("--dataset-sha256", default=None)
    rc.add_argument("--symbol", required=True)
    rc.add_argument("--timeframe", required=True)
    rc.add_argument("--experiment-id", default=None)
    rc.add_argument("--seed", type=int, default=42)
    rc.add_argument("--provider", choices=["local_deterministic", "nvidia_nim"], default="local_deterministic")
    rc.add_argument("--model", default=None)
    rc.add_argument("--strategy-override", default=None)
    rc.add_argument("--pin-params-b64", default=None)
    rc.add_argument("--initial-equity", type=float, default=10000.0)
    rc.add_argument("--fixed-lots", type=float, default=0.10)
    rc.add_argument("--max-rounds", type=int, default=1)
    rc.add_argument("--max-api-requests", type=int, default=8)
    rc.add_argument("--token-budget", type=int, default=16000)
    rc.add_argument("--max-completion-tokens", type=int, default=None)
    rc.add_argument("--reasoning-mode", choices=list(VALID_REASONING_MODES), default=None)
    rc.add_argument("--reasoning-budget", type=int, default=None)
    rc.add_argument("--no-retries", action="store_true")
    rc.add_argument("--timeout-seconds", type=float, default=None)
    rc.add_argument("--experiment-deadline-seconds", type=float, default=DEFAULT_EXPERIMENT_DEADLINE_SECONDS)
    rc.add_argument("--evaluation-mode", choices=list(VALID_EVALUATION_PROTOCOLS), default="regression_70_30")
    rc.add_argument("--end-utc", default=None, help="Exclusive UTC upper cutoff timestamp (required for chronological_pre_exposure_60_20_20).")
    rc.add_argument("--unlock-holdout", action="store_true")
    rc.add_argument("--approve-external", action="store_true")
    rc.add_argument("--save-artifacts", action="store_true")

    tn = sub.add_parser("test-nvidia", help="Validate NVIDIA NIM configuration and optionally run a minimal ping.")
    tn.add_argument("--model", default=None)
    tn.add_argument("--approve-external", action="store_true")

    lm = sub.add_parser("list-nvidia-models", help="Run one read-only GET /models discovery check on NVIDIA NIM.")
    lm.add_argument("--approve-external", action="store_true")

    sub.add_parser("worker-status", help="Inspect optional background research worker state and queue.")

    wc = sub.add_parser("worker-control", help="Control the optional background worker and scheduling limits.")
    wc.add_argument(
        "--action",
        required=True,
        choices=["enable", "pause", "resume", "stop", "shutdown", "emergency_stop", "clear_emergency_stop"],
    )
    wc.add_argument("--max-experiments", type=int, default=None)
    wc.add_argument("--max-requests", type=int, default=None)
    wc.add_argument("--daily-budget", type=int, default=None)
    wc.add_argument("--daily-job-limit", type=int, default=None)
    wc.add_argument("--daily-token-limit", type=int, default=None)
    wc.add_argument("--token-budget", type=int, default=None)
    wc.add_argument("--schedule-seconds", type=int, default=None)
    wc.add_argument("--storage-quota-mb", type=int, default=None)
    wc.add_argument("--max-consecutive-failures", type=int, default=None)
    wc.add_argument("--reason", default=None)

    we = sub.add_parser("worker-enqueue", help="Enqueue an approved historical research job into the bounded queue.")
    we.add_argument("--dataset-path", required=True)
    we.add_argument("--dataset-id", default=None)
    we.add_argument("--dataset-sha256", default=None)
    we.add_argument("--experiment-name", default="")
    we.add_argument("--symbol", required=True)
    we.add_argument("--timeframe", required=True)
    we.add_argument("--strategy-override", default=None)
    we.add_argument("--pin-params-b64", default=None)
    we.add_argument("--provider", choices=["local_deterministic", "nvidia_nim"], default="local_deterministic")
    we.add_argument("--model", default=None)
    we.add_argument("--initial-equity", type=float, default=10000.0)
    we.add_argument("--fixed-lots", type=float, default=0.10)
    we.add_argument("--seed", type=int, default=42)
    we.add_argument("--max-rounds", type=int, default=1)
    we.add_argument("--max-completion-tokens", type=int, default=2048)
    we.add_argument("--reasoning-mode", choices=list(VALID_REASONING_MODES), default="auto")
    we.add_argument("--timeout-seconds", type=float, default=None)
    we.add_argument("--deadline-seconds", type=float, default=None)
    we.add_argument("--max-requests", type=int, default=None)
    we.add_argument("--token-budget", type=int, default=None)
    we.add_argument("--evaluation-mode", choices=list(VALID_EVALUATION_PROTOCOLS), default="research_60_20_20")
    we.add_argument("--end-utc", default=None, help="Exclusive UTC upper cutoff timestamp (required for chronological_pre_exposure_60_20_20).")
    we.add_argument("--unlock-holdout", action="store_true")
    we.add_argument("--reconsideration-reason", default=None)

    wcan = sub.add_parser("worker-cancel", help="Cancel a queued or non-terminal background job.")
    wcan.add_argument("--job-id", required=True)

    sub.add_parser("worker-recover", help="Run active-process-safe dead-lock and crash-recovery audit on worker queue.")
    wt = sub.add_parser("worker-tick", help="Process at most one approved queued research job if worker is enabled.")
    wt.add_argument("--grant-id", default=None, help="Explicit single-job external authorization grant ID (external jobs only).")
    wt.add_argument("--heartbeat-seconds", type=float, default=5.0)
    sub.add_parser("worker-grant-status", help="Inspect single-job external authorization grant status (read-only).")
    wig = sub.add_parser(
        "worker-issue-grant",
        help="Explicitly issue one non-reusable single-job external NVIDIA grant bound to a queued job's exact config.",
    )
    wig.add_argument("--job-id", required=True, help="Exact queued job UUID to authorize.")
    wig.add_argument(
        "--confirm-single-job-external",
        action="store_true",
        help="Required explicit operator confirmation flag for single-job external authorization.",
    )
    wig.add_argument("--config-fingerprint", default=None, help="Optional expected immutable SHA-256 config fingerprint.")
    wig.add_argument("--max-requests", type=int, default=5)
    wig.add_argument("--max-tokens", type=int, default=12000)
    wig.add_argument("--ttl-seconds", type=int, default=900, help="Finite grant TTL in seconds [60..3600].")
    wru = sub.add_parser(
        "worker-resolve-unresolved",
        help="Audited, idempotent operator-approved administrative write-off of an unresolved request reservation.",
    )
    wru.add_argument("--request-id", required=True)
    wru.add_argument("--job-id", required=True)
    wru.add_argument("--grant-id", default=None)
    wru.add_argument("--day-utc", required=True)
    wru.add_argument("--reason", required=True)
    wru.add_argument("--evidence", required=True)
    wru.add_argument("--operator", required=True)
    wru.add_argument("--confirm-operator-writeoff", action="store_true")
    sub.add_parser("worker-reconcile-budget", help="Idempotently reconcile same-day NVIDIA telemetry with SharedBudgetLedger.")
    sub.add_parser("market-library-report", help="Inspect Historical Market Library coverage and period overlaps (read-only).")
    sub.add_parser("market-library-inventory", help="Inspect full V1.5 Historical Market Library inventory with redacted protected stats.")
    mdc = sub.add_parser("mt5-discover-coverage", help="Read-only MT5 multi-year historical coverage discovery.")
    mdc.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])
    mdc.add_argument("--timeframes", nargs="+", default=list(PRIMARY_RESEARCH_TIMEFRAMES))
    mdc.add_argument("--years", type=int, default=5)
    ah = sub.add_parser("acquire-historical", help="Run chunked, resumable read-only MT5 historical dataset acquisition.")
    ah.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])
    ah.add_argument("--timeframes", nargs="+", default=list(PRIMARY_RESEARCH_TIMEFRAMES))
    ah.add_argument("--years", type=int, default=5)
    ah.add_argument("--job-id", default=None)
    ah.add_argument("--resume-job-id", default=None)
    ah.add_argument("--chunk-days-m15", type=int, default=90)
    ah.add_argument("--chunk-days-h1", type=int, default=180)
    ah.add_argument("--chunk-days-h4", type=int, default=365)
    ac = sub.add_parser("acquisition-control", help="Pause, cancel, or mark resumable an acquisition job.")
    ac.add_argument("--job-id", required=True)
    ac.add_argument("--action", required=True, choices=["pause", "cancel", "resume"])
    vd = sub.add_parser("verify-dataset", help="Re-verify SHA-256 checksum and OHLCV integrity of an existing dataset.")
    vd.add_argument("--path", required=True)
    vd.add_argument("--symbol", required=True)
    vd.add_argument("--timeframe", required=True)
    vd.add_argument("--expected-sha256", default=None)
    er = sub.add_parser("exposure-registry-report", help="Inspect (and optionally seed) V1.5 Historical Exposure Registry.")
    er.add_argument("--seed-existing", action="store_true")
    bm = sub.add_parser("build-evaluation-manifest", help="Inspect deterministic evaluation manifest & partition boundaries (read-only).")
    bm.add_argument("--dataset-path", required=True)
    bm.add_argument("--dataset-id", default=None)
    bm.add_argument("--symbol", required=True)
    bm.add_argument("--timeframe", required=True)
    bm.add_argument("--evaluation-mode", choices=list(VALID_EVALUATION_PROTOCOLS), default="chronological_pre_exposure_60_20_20")
    bm.add_argument("--end-utc", default=None)
    mcf = sub.add_parser(
        "memory-classify-failed-cycle",
        help="Idempotently apply append-only incomplete_failed_cycle overlays to an aborted cycle's memory records.",
    )
    mcf.add_argument("--experiment-id", required=True)
    mcf.add_argument("--terminal-status", default="failed")
    mcf.add_argument("--reason", required=True)
    mcf.add_argument("--source", action="append", default=[])
    sub.add_parser("research-proposals", help="Inspect structured research registry summary and pending follow-up proposals.")
    sub.add_parser("adaptive-overview", help="Inspect V1.6 Adaptive Research overview (verified memory, taxonomy, ledger, lineage, trials).")
    dr = sub.add_parser("demo-run", help="Run a zero-credential synthetic deterministic demonstration cycle.")
    dr.add_argument("--bars", type=int, default=1200)
    dr.add_argument("--seed", type=int, default=42)
    ma = sub.add_parser("memory-audit-v153", help="Idempotently apply V1.6 Phase A append-only correction overlays to V1.5.3 records.")
    ma.add_argument("--experiment-id", default="job-19ad1ece6e")
    v161 = sub.add_parser(
        "run-v161-ablation",
        help="Execute the authorized V1.6.1 deterministic 4-arm directional & causal ATR ablation (zero external AI calls).",
    )
    v161.add_argument("--dataset-path", required=True)
    v161.add_argument("--dataset-uuid", default="01a2b2dd-62da-7753-8baf-6b9eb401984a")
    v161.add_argument("--expected-sha256", default="26fbd6d8853f407e8f2c5d415f02df3dc8f7bf53d97618db15a319af703f58c7")
    v161.add_argument("--symbol", default="XAUUSD")
    v161.add_argument("--timeframe", default="H1")
    v161.add_argument("--end-utc", default="2026-09-28T00:00:00Z")
    v161.add_argument("--skip-baseline-regression-gate", action="store_true")

    v18s = sub.add_parser("v18-status", help="Read-only V1.8 MT5 Trading Laboratory snapshot (never submits orders).")
    v18s.add_argument("--bridge-root", default=None)
    v18s.add_argument("--live-clock-query", action="store_true")
    v18s.add_argument("--probe-mt5-readonly", action="store_true")
    v18c = sub.add_parser("v18-clock-check", help="Run read-only V1.8 10-point clock-integrity gate check.")
    v18c.add_argument("--live-windows-query", action="store_true")
    sub.add_parser(
        "v18-refresh-clock-evidence",
        help="Capture fresh read-only Windows Time + dual-source NTP evidence into local checkpoints (never mutates OS clock).",
    )
    v18awp = sub.add_parser(
        "v18-activate-winter-clock-policy",
        help="Persist or deactivate the separately authorized winter-only bounded clock policy locally (never enables trading or creates grants).",
    )
    v18awp.add_argument("--bridge-root", default=None)
    v18awp.add_argument("--operator-note", default="")
    v18awp.add_argument("--confirm-winter-clock-policy", action="store_true")
    v18awp.add_argument("--deactivate", action="store_true")
    v18awp.add_argument("--reason", default="operator_deactivation")
    v18bp = sub.add_parser(
        "v18-broker-clock-probe",
        help="Bounded read-only broker-vs-UTC clock diagnostic (max 12 samples / 60s; never modifies clock or data).",
    )
    v18bp.add_argument("--symbol", default="XAUUSD")
    v18bp.add_argument("--samples", type=int, default=6)
    v18bp.add_argument("--interval", type=float, default=5.0)
    v18bp.add_argument("--confirm-readonly-clock-probe", action="store_true")
    sub.add_parser("v18-v162-status", help="Inspect V1.6.2 matched learning-effectiveness production readiness.")
    sub.add_parser("v18-v173-status", help="Inspect V1.7.3 frozen proposal manifests (12+2+7=21 arms).")
    v18sd = sub.add_parser("v18-dual-engine-control", help="Control V1.8 dual-engine lifecycle (startup_reconcile|shutdown|emergency_stop).")
    v18sd.add_argument("--action", required=True, choices=["startup_reconcile", "shutdown", "emergency_stop"])
    v18sd.add_argument("--reason", default="operator_command")
    v18pb = sub.add_parser("v18-prepare-bridge", help="Verify or prepare non-executing MT5 local bridge config (never submits orders).")
    v18pb.add_argument("--bridge-root", required=True)
    v18pb.add_argument("--write-files", action="store_true")
    ea_run = sub.add_parser("engine-a-run", help="Run Engine A (non-executing observation/shadow monitor) as an independent headless process.")
    ea_run.add_argument("--mode", choices=["MT5_OBSERVATION", "MT5_SHADOW"], default="MT5_OBSERVATION")
    ea_run.add_argument("--bridge-root", default=None)
    ea_run.add_argument("--fixture-json", default=None)
    ea_run.add_argument("--poll-interval", type=float, default=0.5)
    ea_run.add_argument("--max-ticks", type=int, default=0)
    ea_run.add_argument("--clock-refresh-interval", type=float, default=540.0)
    eb_run = sub.add_parser("engine-b-run", help="Run Engine B (historical research, post-trade review & memory) as an independent headless process.")
    eb_run.add_argument("--poll-interval", type=float, default=0.5)
    eb_run.add_argument("--max-ticks", type=int, default=0)

    eb_hyb = sub.add_parser(
        "engine-b-hybrid-run",
        help="Run ONE authorized, grant-bound NVIDIA Hybrid five-agent research session inside an isolated Engine B process.",
    )
    eb_hyb.add_argument("--session-id", required=True)
    eb_hyb.add_argument("--grant-id", required=True)
    eb_hyb.add_argument("--model", required=True)
    eb_hyb.add_argument("--authorization-id", required=True)
    eb_hyb.add_argument("--pacing-seconds", type=float, default=3.0)

    pb2 = sub.add_parser(
        "phase-b2-diag",
        help="Execute one bounded Phase B.2 structured-schema diagnostic (1 req, <=2,500 tok, synthetic only).",
    )
    pb2.add_argument("--authorization-id", required=True)
    pb2.add_argument("--model", default="nvidia/nemotron-3.5-lightning-30b-a3b")
    pb2.add_argument("--job-id", default=None)
    pb2.add_argument("--max-tokens", type=int, default=2500)
    pb2.add_argument("--max-output-tokens", type=int, default=1200)
    pb2.add_argument("--ttl-seconds", type=int, default=300)
    pb2.add_argument(
        "--schema-charged-in-prompt",
        choices=["auto", "true", "false"],
        default="auto",
        help="Conservative pre-verification bound ('auto') or documented empirical override ('false'/'true').",
    )

    pb2c = sub.add_parser(
        "phase-b2c-diag",
        help="Execute one bounded Phase B.2c adaptive diagnostic (json_object + compact semantic contract, 1 req, <=2,500 tok).",
    )
    pb2c.add_argument("--authorization-id", required=True)
    pb2c.add_argument("--model", default="nvidia/nemotron-3.5-lightning-30b-a3b")
    pb2c.add_argument("--job-id", default=None)
    pb2c.add_argument("--max-tokens", type=int, default=2500)
    pb2c.add_argument("--max-output-tokens", type=int, default=1200)
    pb2c.add_argument("--ttl-seconds", type=int, default=300)

    cb_rst = sub.add_parser(
        "nvidia-cb-reset-audited",
        help="Perform one strictly audited circuit-breaker reset (3 -> 0) after verifying zero active grants/jobs.",
    )
    cb_rst.add_argument("--authorization-id", required=True)
    cb_rst.add_argument("--reason", required=True)
    cb_rst.add_argument("--previous-failure-summary", default=None)

    pc_run = sub.add_parser(
        "phase-c-run",
        help="Execute one bounded production five-agent hybrid research cycle (Phase C live verification).",
    )
    pc_run.add_argument("--authorization-id", required=True)
    pc_run.add_argument("--model", default="nvidia/nemotron-3.5-lightning-30b-a3b")
    pc_run.add_argument("--session-id", default=None)
    pc_run.add_argument("--job-id", default=None)
    pc_run.add_argument("--objective", default="Identify and deterministically evaluate one unseen pre-exposure XAUUSD strategy hypothesis.")
    pc_run.add_argument("--pacing-seconds", type=float, default=3.0)
    pc_run.add_argument(
        "--response-mode",
        default="auto",
        choices=[
            "auto",
            "response_format_json_object_compact_semantic_v1",
            "response_format_json_schema_strict",
        ],
    )
    pc_run.add_argument("--require-workflow-marker", action="store_true")
    pc_run.add_argument("--no-write-workflow-marker", action="store_true")

    eb_ctrl = sub.add_parser("engine-b-control", help="Control Engine B durable workload state (pause|resume|status).")
    eb_ctrl.add_argument("--action", required=True, choices=["pause", "resume", "status"])
    eb_ctrl.add_argument("--reason", default="operator_command")

    iso_cmd = sub.add_parser("v20-isolation-audit", help="Run read-only Engine B OS/filesystem isolation audit & optional subprocess boundary probe.")
    iso_cmd.add_argument("--bridge-root", default=None)
    iso_cmd.add_argument("--run-probe", action="store_true")

    sub.add_parser("v20-curriculum-status", help="Inspect validated historical research curriculum windows and holdout cutoffs.")

    v21c = sub.add_parser("v21-control", help="Allow-listed V2.1 operational control handler (never enables broker execution).")
    v21c.add_argument("--control", required=True, choices=["power_ai", "data_gathering", "ai_research", "auto_trading", "account", "emergency_stop"])
    v21c.add_argument("--action", required=True, choices=["start", "prepare_hybrid", "stop", "pause", "resume", "status", "refresh", "detect", "verify", "configure_allocation", "clear"])
    v21c.add_argument("--spawn-workers", action="store_true")
    v21c.add_argument("--objective", default=None)
    v21c.add_argument("--objective-b64", default=None)
    v21c.add_argument("--preset", default="standard", choices=["quick", "standard", "deep", "extended", "custom"])
    v21c.add_argument("--custom-minutes", type=int, default=None)
    v21c.add_argument("--provider", default="local_deterministic", choices=["local_deterministic", "nvidia_nim"])
    v21c.add_argument("--model", default=None)
    v21c.add_argument("--confirm-token", default=None)
    v21c.add_argument("--confirmed-operator-authorization", action="store_true")
    v21c.add_argument("--historical-period", default=None)
    v21c.add_argument("--strategy-scope", default=None)
    v21c.add_argument("--allocated-budget-usd", type=float, default=None)
    v21c.add_argument("--risk-per-trade-pct", type=float, default=None)
    v21c.add_argument("--reason", default="operator_ui_control")

    sub.add_parser("v21-plain-status-map", help="Emit centralized V2.1 plain-English status translation map.")

    sub.add_parser("v18-conditional-smoke-spec", help="Emit read-only frozen V1.9.2 conditional smoke policy and SHA-256 fingerprints.")
    cs_run = sub.add_parser("v18-conditional-smoke-run", help="Launch bounded V1.9.2 conditional demo smoke test inside Engine A (explicit confirmation required).")
    cs_run.add_argument("--confirm-conditional-smoke-phase-h", action="store_true")
    cs_run.add_argument("--operator-note", default="")
    cs_run.add_argument("--bridge-root", default=None)
    cs_run.add_argument("--poll-interval", type=float, default=2.0)
    cs_run.add_argument("--force-new-window", action="store_true")

    hs_cmd = sub.add_parser(
        "v18-ipc-handshake",
        help="Run bounded non-trading mutually authenticated IPC handshake(s) with live MT5 EA (0 orders, 0 grants).",
    )
    hs_cmd.add_argument("--bridge-root", default=None)
    hs_cmd.add_argument("--count", type=int, default=1)
    hs_cmd.add_argument("--run-sandbox-probe", action="store_true")
    hs_cmd.add_argument("--include-history-audit", action="store_true")
    hs_cmd.add_argument("--timeout", type=float, default=8.0)

    qrec_cmd = sub.add_parser(
        "v18-reconcile-quarantine",
        help="Explicit audit-logged reconciliation of an unexecuted uncertain-outcome quarantine (requires live broker history proof).",
    )
    qrec_cmd.add_argument("--confirm-evidence-reconciliation", action="store_true")
    qrec_cmd.add_argument("--intent-id", required=True)
    qrec_cmd.add_argument("--grant-id", required=True)
    qrec_cmd.add_argument("--command-id", required=True)
    qrec_cmd.add_argument("--operator-note", required=True)
    qrec_cmd.add_argument("--bridge-root", default=None)
    qrec_cmd.add_argument("--archive-dir", default=None)
    qrec_cmd.add_argument("--stale-inbox-filename", default=None)

    ch_snap = sub.add_parser(
        "chart-snapshot",
        help="Capture one bounded strictly read-only operational chart snapshot into chart_buffer/.",
    )
    ch_snap.add_argument("--symbol", default="XAUUSD")
    ch_snap.add_argument("--timeframe", default="M15")
    ch_snap.add_argument("--count", type=int, default=400)

    ch_hist = sub.add_parser(
        "chart-history",
        help="Paginate bounded read-only operational chart history before a given epoch (seconds).",
    )
    ch_hist.add_argument("--symbol", default="XAUUSD")
    ch_hist.add_argument("--timeframe", default="M15")
    ch_hist.add_argument("--before", type=int, required=True)
    ch_hist.add_argument("--limit", type=int, default=250)

    ch_daemon = sub.add_parser(
        "chart-daemon-run",
        help="Run the singleton read-only MT5 operational chart observer daemon (zero orders).",
    )
    ch_daemon.add_argument("--symbol", default="XAUUSD")
    ch_daemon.add_argument("--timeframe", default="M15")
    ch_daemon.add_argument("--poll-seconds", type=float, default=0.25)
    ch_daemon.add_argument("--reconcile-seconds", type=float, default=1.25)
    ch_daemon.add_argument("--idle-timeout", type=float, default=180.0)
    ch_daemon.add_argument("--max-ticks", type=int, default=0)

    args = parser.parse_args(argv)
    cfg = ResearchConfig.from_env(args.data_root)
    storage = ResearchStorage(cfg.data_root)

    if args.command == "diagnostics":
        storage_ok = storage.root.exists() and storage.root.is_dir()
        try:
            mt5_diag = MT5ReadOnlyAdapter().diagnostics(symbols=tuple(args.symbols))
        except Exception as exc:  # noqa: BLE001
            mt5_diag = {"connected": False, "read_only_enforced": True, "trading_enabled": False, "error": str(exc)}
        nim_cfg = NvidiaNimConfig.from_env(allow_external_transmission=False)
        nim = NvidiaNimProvider(config=nim_cfg, storage=storage)
        return _emit(
            {
                "ok": True,
                "engine_version": __version__,
                "research_only": True,
                "data_root": str(storage.root),
                "data_root_accessible": storage_ok,
                "mt5": mt5_diag,
                "nvidia_nim": {
                    "enabled": nim_cfg.enabled,
                    "api_key_configured": nim.has_api_key(),
                    "model": nim_cfg.model,
                    "supported_models": list(SUPPORTED_NVIDIA_MODELS),
                },
            }
        )

    if args.command == "sync-mt5":
        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        adapter = MT5ReadOnlyAdapter()
        for sym in args.symbols:
            for tf in args.timeframes:
                try:
                    manifest = sync_mt5_dataset(symbol=sym, timeframe=tf, days=args.days, config=cfg, adapter=adapter)
                    results.append(manifest)
                except Exception as exc:  # noqa: BLE001
                    errors.append({"symbol": sym, "timeframe": tf, "error": str(exc)})
        return _emit(
            {
                "ok": len(errors) == 0,
                "engine_version": __version__,
                "research_only": True,
                "synced": results,
                "errors": errors,
            },
            exit_code=0 if len(errors) == 0 else 1,
        )

    if args.command == "validate-dataset":
        df = storage.read_parquet(Path(args.path))
        _, report = validate_ohlcv(df, symbol=args.symbol, timeframe=args.timeframe, drop_incomplete_latest=False)
        return _emit({"ok": report.is_valid, "report": report.to_dict()}, exit_code=0 if report.is_valid else 1)

    if args.command == "run-backtest":
        df = storage.read_parquet(Path(args.dataset_path))
        spec = get_instrument_spec(args.symbol)
        raw_params = (
            base64.b64decode(args.params_b64).decode("utf-8") if args.params_b64 else args.params_json
        )
        params = json.loads(raw_params)
        if not isinstance(params, dict):
            return _emit({"ok": False, "error": "params-json must decode to a JSON object."}, exit_code=1)

        cost_model = CostModel(
            spread_mode="bar_spread",
            slippage_points=args.slippage_points if args.slippage_points is not None else spec.default_slippage_points,
            commission_per_lot_round_turn=(
                args.commission if args.commission is not None else spec.commission_per_lot_round_turn
            ),
        )
        risk_cfg = RiskConfig(initial_equity=args.initial_equity, fixed_lots=args.fixed_lots)
        bt_cfg = BacktestConfig(
            symbol=spec.symbol,
            timeframe=args.timeframe.upper(),
            strategy_name=args.strategy,
            strategy_params=params,
            cost_model=cost_model,
            risk_config=risk_cfg,
            random_seed=args.seed,
            split_label="full",
        )

        simulator = DeterministicBacktester(instrument_spec=spec)
        result = simulator.run(df, bt_cfg)

        artifacts: dict[str, str] | None = None
        if args.save_artifacts:
            run_id = args.run_id or f"{spec.symbol}_{args.timeframe.upper()}_{args.strategy}_{uuid.uuid4().hex[:8]}"
            artifacts = simulator.save_artifacts(result, storage, run_id)

        validation_bundle: dict[str, Any] | None = None
        if args.with_validation and len(df) >= 60:
            oos = run_out_of_sample_evaluation(df, bt_cfg, train_ratio=args.train_ratio)
            cost_sens = run_cost_sensitivity(df, bt_cfg)
            wf = run_walk_forward_validation(df, bt_cfg, n_folds=3) if len(df) >= 100 else None
            validation_bundle = {
                "out_of_sample_evaluation": oos,
                "cost_sensitivity": cost_sens,
                "walk_forward": wf,
            }

        return _emit(
            {
                "ok": True,
                "engine_version": ENGINE_VERSION,
                "research_only": True,
                "summary": result.to_summary_dict(),
                "artifacts": artifacts,
                "validation": validation_bundle,
            }
        )

    if args.command == "test-nvidia":
        nim_cfg = NvidiaNimConfig.from_env(
            allow_external_transmission=bool(args.approve_external),
            model_override=args.model,
        )
        nim = NvidiaNimProvider(config=nim_cfg, storage=storage)
        res = nim.test_connection(
            model=args.model,
            allow_external_transmission=bool(args.approve_external),
            allow_retries=False,
        )
        return _emit(res, exit_code=0)

    if args.command == "list-nvidia-models":
        nim_cfg = NvidiaNimConfig.from_env(allow_external_transmission=bool(args.approve_external))
        nim = NvidiaNimProvider(config=nim_cfg, storage=storage)
        res = nim.list_models(allow_external_transmission=bool(args.approve_external))
        return _emit(res, exit_code=0)

    if args.command == "run-research-cycle":
        if args.provider == "nvidia_nim":
            return _emit({"ok": False, "error": "External research requires a scoped worker grant."}, exit_code=1)
        pinned_params: dict[str, Any] | None = None
        if args.pin_params_b64 is not None:
            try:
                pinned_params = decode_pinned_params_b64(args.pin_params_b64)
            except ValueError as exc:
                return _emit({"ok": False, "error": str(exc)}, exit_code=1)

        df = storage.read_parquet(Path(args.dataset_path))
        memory = ResearchMemoryStore(storage)
        nim_cfg = NvidiaNimConfig.from_env(
            allow_external_transmission=bool(args.approve_external),
            model_override=args.model,
            max_requests_per_cycle=args.max_api_requests,
            token_budget_per_cycle=args.token_budget,
            max_completion_tokens=args.max_completion_tokens,
            reasoning_mode=args.reasoning_mode,
            reasoning_budget_tokens=args.reasoning_budget,
        )
        effective_req_timeout = (
            float(args.timeout_seconds)
            if args.timeout_seconds is not None
            else default_research_timeout_seconds(args.model or nim_cfg.model)
        )
        bounded_deadline = max(
            effective_req_timeout + 30.0,
            min(float(args.experiment_deadline_seconds), 900.0),
        )
        nim_cfg.timeout_seconds = effective_req_timeout
        nim_cfg.experiment_deadline_seconds = bounded_deadline
        if args.no_retries:
            nim_cfg.max_retries = 1
        if args.provider == "nvidia_nim" and args.approve_external:
            nim_cfg.enabled = True
        exp_job_id = args.experiment_id or f"manual-{uuid.uuid4().hex[:8]}"
        ledger = SharedBudgetLedger(storage)
        reservation_id: str | None = None
        try:
            res = ledger.reserve_job_budget(
                source="manual_lab",
                job_id=exp_job_id,
                requests_needed=args.max_api_requests if args.provider == "nvidia_nim" else 0,
                tokens_needed=args.token_budget if args.provider == "nvidia_nim" else 0,
                enforce_min_interval=False,
            )
            reservation_id = res.reservation_id
        except (
            BudgetLimitExceededError,
            ConcurrencyLimitExceededError,
            CorruptedBudgetLedgerError,
            EmergencyStopActiveError,
        ) as exc:
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

        nim = NvidiaNimProvider(
            config=nim_cfg,
            storage=storage,
            rng_seed=args.seed,
            budget_ledger=ledger if args.provider == "nvidia_nim" else None,
            budget_job_id=exp_job_id,
            budget_source="manual_lab",
        )
        coordinator = ResearchCoordinatorAgent(memory=memory, nim_provider=nim)

        try:
            output = coordinator.run_cycle(
                df,
                symbol=args.symbol,
                timeframe=args.timeframe,
                dataset_ref=str(args.dataset_path),
                dataset_id=args.dataset_id,
                dataset_sha256=args.dataset_sha256,
                experiment_id=args.experiment_id,
                seed=args.seed,
                requested_provider=args.provider,
                model_override=args.model,
                strategy_override=args.strategy_override,
                pinned_params=pinned_params,
                initial_equity=args.initial_equity,
                fixed_lots=args.fixed_lots,
                max_rounds=args.max_rounds,
                evaluation_mode=args.evaluation_mode,
                end_utc=args.end_utc,
                unlock_final_holdout=bool(args.unlock_holdout),
                experiment_deadline_seconds=bounded_deadline,
                storage=storage,
                save_artifacts=bool(args.save_artifacts),
            )
            api_u = output.get("api_usage") or {}
            ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=True,
                actual_requests=int(api_u.get("requests_used", 0)),
                actual_tokens=int(api_u.get("tokens_used", 0)),
                requests_already_reconciled_per_call=(args.provider == "nvidia_nim"),
            )
            reservation_id = None
        except ExperimentDeadlineExceededError as exc:
            ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                actual_requests=int(nim.budget.requests_used),
                actual_tokens=int(nim.budget.tokens_used),
                requests_already_reconciled_per_call=(args.provider == "nvidia_nim"),
                record_failure_streak=False,
            )
            return _emit({"ok": False, "deadline_exceeded": True, "error": str(exc)}, exit_code=1)
        except ValueError as exc:
            ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                actual_requests=int(nim.budget.requests_used),
                actual_tokens=int(nim.budget.tokens_used),
                requests_already_reconciled_per_call=(args.provider == "nvidia_nim"),
                record_failure_streak=False,
            )
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)
        except Exception:
            ledger.commit_job_outcome(
                reservation_id=reservation_id,
                succeeded=False,
                actual_requests=int(nim.budget.requests_used),
                actual_tokens=int(nim.budget.tokens_used),
                requests_already_reconciled_per_call=(args.provider == "nvidia_nim"),
                record_failure_streak=False,
            )
            raise
        return _emit({"ok": True, "engine_version": ENGINE_VERSION, **output})

    if args.command == "worker-status":
        worker = BackgroundResearchWorker(storage)
        return _emit({"ok": True, **worker.status_snapshot()})

    if args.command == "worker-control":
        worker = BackgroundResearchWorker(storage)
        try:
            st = worker.control(
                args.action,
                max_experiments_per_session=args.max_experiments,
                max_requests_per_experiment=args.max_requests,
                daily_request_budget=args.daily_budget,
                daily_job_limit=args.daily_job_limit,
                daily_token_limit=args.daily_token_limit,
                token_budget=args.token_budget,
                schedule_interval_seconds=args.schedule_seconds,
                storage_quota_mb=args.storage_quota_mb,
                max_consecutive_failures=args.max_consecutive_failures,
                reason=args.reason,
            )
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)
        return _emit({"ok": True, "state": asdict(st)})

    if args.command == "worker-enqueue":
        worker = BackgroundResearchWorker(storage)
        pinned_params_we: dict[str, Any] | None = None
        if args.pin_params_b64 is not None:
            try:
                pinned_params_we = decode_pinned_params_b64(args.pin_params_b64)
            except ValueError as exc:
                return _emit({"ok": False, "error": str(exc)}, exit_code=1)
        try:
            job = worker.enqueue(
                dataset_path=args.dataset_path,
                dataset_id=args.dataset_id,
                dataset_sha256=args.dataset_sha256,
                experiment_name=args.experiment_name,
                symbol=args.symbol,
                timeframe=args.timeframe,
                strategy_override=args.strategy_override,
                pinned_params=pinned_params_we,
                requested_provider=args.provider,
                model_override=args.model,
                initial_equity=args.initial_equity,
                fixed_lots=args.fixed_lots,
                random_seed=args.seed,
                max_rounds=args.max_rounds,
                max_completion_tokens=args.max_completion_tokens,
                reasoning_mode=args.reasoning_mode,
                timeout_seconds=args.timeout_seconds,
                deadline_seconds=args.deadline_seconds,
                max_requests=args.max_requests,
                token_budget=args.token_budget,
                evaluation_mode=args.evaluation_mode,
                end_utc=args.end_utc,
                unlock_final_holdout=bool(args.unlock_holdout),
                reconsideration_reason=args.reconsideration_reason,
            )
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)
        return _emit({"ok": True, "job": asdict(job)})

    if args.command == "worker-cancel":
        worker = BackgroundResearchWorker(storage)
        try:
            job = worker.cancel_job(args.job_id)
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)
        return _emit({"ok": True, "job": asdict(job)})

    if args.command == "worker-recover":
        worker = BackgroundResearchWorker(storage)
        return _emit({"ok": True, "recovery": worker.recover_stale_jobs_detailed()})

    if args.command == "worker-tick":
        worker = BackgroundResearchWorker(storage)
        res = worker.process_one(
            authorized_grant_id=args.grant_id,
            heartbeat_interval_seconds=float(args.heartbeat_seconds),
        )
        return _emit({"ok": True, **res})

    if args.command == "worker-grant-status":
        store = ExternalGrantStore(storage)
        return _emit({"ok": True, "external_authorization": store.snapshot()})

    if args.command == "worker-issue-grant":
        if not args.confirm_single_job_external:
            return _emit(
                {
                    "ok": False,
                    "error": "Refusing to issue external grant without explicit --confirm-single-job-external flag.",
                },
                exit_code=1,
            )
        worker = BackgroundResearchWorker(storage)
        try:
            grant = worker.issue_single_job_external_grant(
                args.job_id,
                ttl_seconds=args.ttl_seconds,
                expected_config_fingerprint=args.config_fingerprint,
                max_requests=args.max_requests,
                max_tokens=args.max_tokens,
            )
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)
        return _emit(
            {
                "ok": True,
                "grant": {
                    "grant_id": grant.grant_id,
                    "authorized_job_id": grant.authorized_job_id,
                    "config_fingerprint": grant.config_fingerprint,
                    "authorized_provider": grant.authorized_provider,
                    "authorized_model": grant.authorized_model,
                    "authorized_dataset_id": grant.authorized_dataset_id,
                    "authorized_dataset_sha256": grant.authorized_dataset_sha256,
                    "authorized_strategy": grant.authorized_strategy,
                    "authorized_params": grant.authorized_params,
                    "authorized_evaluation_mode": grant.authorized_evaluation_mode,
                    "authorized_end_utc": grant.authorized_end_utc,
                    "authorized_evaluation_manifest_fingerprint": grant.authorized_evaluation_manifest_fingerprint,
                    "authorized_eligible_subset_fingerprint": grant.authorized_eligible_subset_fingerprint,
                    "max_requests": grant.max_requests,
                    "max_tokens": grant.max_tokens,
                    "issued_at_utc": grant.issued_at_utc,
                    "expires_at_utc": grant.expires_at_utc,
                    "status": grant.status,
                },
            }
        )

    if args.command == "worker-resolve-unresolved":
        if not args.confirm_operator_writeoff:
            return _emit(
                {
                    "ok": False,
                    "error": "Refusing administrative unresolved write-off without --confirm-operator-writeoff.",
                },
                exit_code=1,
            )
        ledger = SharedBudgetLedger(storage)
        try:
            res = ledger.resolve_unresolved_request_administratively(
                request_id=args.request_id,
                job_id=args.job_id,
                grant_id=args.grant_id,
                day_utc=args.day_utc,
                resolution_reason=args.reason,
                supporting_evidence=args.evidence,
                operator_authorization=args.operator,
                confirm_operator_writeoff=True,
            )
            return _emit({"ok": True, **res})
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "worker-reconcile-budget":
        ledger = SharedBudgetLedger(storage)
        try:
            baselines = ledger.reconcile_historical_telemetry()
            return _emit({"ok": True, "reconciled_telemetry_baselines": baselines, "budget": ledger.snapshot()})
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "market-library-report":
        lib = HistoricalMarketLibrary(storage)
        return _emit({"ok": True, "library": lib.coverage_report()})

    if args.command == "market-library-inventory":
        lib = HistoricalMarketLibrary(storage)
        mgr = HistoricalAcquisitionManager(storage, adapter=MT5ReadOnlyAdapter.__new__(MT5ReadOnlyAdapter))
        return _emit(
            {
                "ok": True,
                "inventory": lib.library_inventory(
                    storage_quota_mb=mgr.effective_storage_quota_mb(),
                    include_protected_stats=False,
                ),
            }
        )

    if args.command == "mt5-discover-coverage":
        try:
            adapter = MT5ReadOnlyAdapter()
            discovery = adapter.discover_historical_coverage(
                symbols=tuple(args.symbols),
                timeframes=tuple(args.timeframes),
                max_years=args.years,
            )
            # Persist latest non-secret discovery snapshot for the Market Datasets dashboard
            storage.ensure_structure()
            storage.atomic_write_json(
                Path("market_data/acquisition_checkpoints/last_mt5_discovery.json"),
                discovery,
                overwrite=True,
            )
            return _emit(discovery)
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "acquire-historical":
        try:
            mgr = HistoricalAcquisitionManager(storage)
            res = mgr.acquire(
                symbols=tuple(args.symbols),
                timeframes=tuple(args.timeframes),
                target_years=args.years,
                chunk_days_overrides={
                    "M15": args.chunk_days_m15,
                    "H1": args.chunk_days_h1,
                    "H4": args.chunk_days_h4,
                },
                job_id=args.job_id,
                resume_job_id=args.resume_job_id,
            )
            return _emit(res, exit_code=0 if res.get("ok", False) else 1)
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "acquisition-control":
        try:
            mgr = HistoricalAcquisitionManager(storage, adapter=MT5ReadOnlyAdapter.__new__(MT5ReadOnlyAdapter))
            cp = mgr.control(args.job_id, args.action)
            return _emit({"ok": True, "checkpoint": cp})
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "verify-dataset":
        try:
            mgr = HistoricalAcquisitionManager(storage, adapter=MT5ReadOnlyAdapter.__new__(MT5ReadOnlyAdapter))
            res = mgr.verify_existing_dataset(
                storage_path=args.path,
                symbol=args.symbol,
                timeframe=args.timeframe,
                expected_sha256=args.expected_sha256,
            )
            return _emit(res, exit_code=0 if res.get("ok", False) else 1)
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "exposure-registry-report":
        lib = HistoricalMarketLibrary(storage)
        seed_res = lib.seed_exposure_registry_from_history() if args.seed_existing else None
        entries = [asdict(e) for e in lib.load_v15_exposure_registry()]
        return _emit(
            {
                "ok": True,
                "seeded": seed_res,
                "total_entries": len(entries),
                "entries": entries,
            }
        )

    if args.command == "build-evaluation-manifest":
        try:
            safe_p = storage.resolve_safe_path(Path(args.dataset_path))
            sha = storage.compute_sha256(safe_p)
            df_bm = storage.read_parquet(safe_p)
            _, _, _, _, man = build_evaluation_manifest_and_slice(
                df_bm,
                symbol=args.symbol,
                timeframe=args.timeframe,
                evaluation_mode=args.evaluation_mode,
                storage=storage,
                dataset_id=args.dataset_id,
                dataset_sha256=sha,
                end_utc=args.end_utc,
                unlock_final_holdout=False,
            )
            return _emit({"ok": True, "evaluation_manifest": man})
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "memory-classify-failed-cycle":
        mem = ResearchMemoryStore(storage)
        res = mem.finalize_cycle_memory(
            experiment_id=args.experiment_id,
            terminal_status=args.terminal_status,
            reason=args.reason,
            authoritative_sources=list(args.source or []),
        )
        return _emit(
            {
                "ok": True,
                "result": res,
                "total_memory_entries": len(mem.read_all()),
                "total_correction_overlays": len(mem.load_corrections()),
            }
        )

    if args.command == "research-proposals":
        reg = ResearchRegistryStore(storage)
        return _emit({"ok": True, "registry": reg.summarize()})

    if args.command == "adaptive-overview":
        from agents.adaptive_overview import build_adaptive_research_overview

        return _emit(build_adaptive_research_overview(storage))

    if args.command == "demo-run":
        from engine.demo import run_deterministic_demo

        return _emit(run_deterministic_demo(storage.root, bars=args.bars, seed=args.seed))

    if args.command == "memory-audit-v153":
        mem = ResearchMemoryStore(storage)
        res = mem.apply_v153_targeted_corrections(experiment_id=args.experiment_id)
        return _emit({"ok": True, **res})

    if args.command == "run-v161-ablation":
        from agents.directional_ablation import run_v161_four_arm_directional_ablation

        try:
            res = run_v161_four_arm_directional_ablation(
                storage=storage,
                dataset_path=Path(args.dataset_path),
                dataset_uuid=args.dataset_uuid,
                expected_dataset_sha256=args.expected_sha256 or None,
                symbol=args.symbol,
                timeframe=args.timeframe,
                exclusive_cutoff_utc=args.end_utc,
                enforce_xauusd_baseline_regression=not bool(args.skip_baseline_regression_gate),
                persist_ledgers=True,
            )
            return _emit(res)
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "v18-status":
        from engine.execution.status_snapshot import build_v18_laboratory_snapshot

        snap = build_v18_laboratory_snapshot(
            storage,
            bridge_root=Path(args.bridge_root) if args.bridge_root else None,
            run_live_clock_query=bool(args.live_clock_query),
            probe_mt5_readonly=bool(args.probe_mt5_readonly),
        )
        return _emit({"ok": True, **snap})

    if args.command == "v18-clock-check":
        from engine.execution.market_intelligence import ClockIntegrityGate
        from engine.execution.status_snapshot import _load_latest_observation_quarantine

        obs = _load_latest_observation_quarantine(storage)
        gate = ClockIntegrityGate().evaluate(
            quarantined_samples_count=obs["quarantined_samples_total"],
            observed_lead_seconds=obs["observed_median_lead_seconds"],
            run_live_windows_query=bool(args.live_windows_query),
            run_live_ntp_compare=bool(args.live_windows_query),
        )
        return _emit({"ok": True, "clock_gate": gate, "observation_preservation": obs})

    if args.command == "v18-refresh-clock-evidence":
        from engine.execution.clock_normalizer import capture_fresh_windows_clock_evidence

        ev = capture_fresh_windows_clock_evidence(data_root=storage.root)
        return _emit({"ok": True, "windows_clock_evidence": ev})

    if args.command == "v18-activate-winter-clock-policy":
        from engine.execution.bridge_protocol import LocalBridgeFilesystem
        from engine.execution.clock_normalizer import (
            WinterBoundedMappingPolicy,
            WinterClockPolicyAuthorizationStore,
            capture_fresh_windows_clock_evidence,
            evaluate_winter_only_bounded_policy,
        )
        from engine.execution.grants import DemoSessionGrantStore
        from engine.execution.status_snapshot import _discover_configured_bridge_root

        store = WinterClockPolicyAuthorizationStore(storage.root)
        audit_path = storage.root / "checkpoints" / "clock_policy_audit.jsonl"

        if args.deactivate:
            res = store.deactivate(reason=args.reason)
            audit_entry = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "action": "deactivate_winter_clock_policy",
                "reason": args.reason,
                "activated_in_production": False,
                "creates_execution_grant_or_enables_trading": False,
            }
            audit_path.parent.mkdir(parents=True, exist_ok=True)
            with audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(audit_entry) + "\n")
            return _emit({"ok": True, "deactivated": True, "audit": audit_entry})

        if not args.confirm_winter_clock_policy or len(str(args.operator_note or "").strip()) < 5:
            return _emit(
                {
                    "ok": False,
                    "error": "Refusing activation without --confirm-winter-clock-policy and explicit --operator-note.",
                    "activated_in_production": False,
                },
                exit_code=1,
            )

        b_root = Path(args.bridge_root) if args.bridge_root else _discover_configured_bridge_root(storage)
        if b_root is None or not b_root.is_dir():
            return _emit({"ok": False, "error": "MT5 bridge root unavailable; cannot verify live DEMO identity."}, exit_code=1)
        hb = LocalBridgeFilesystem(b_root).read_heartbeat()
        if hb is None or hb.age_seconds() > 15.0 or not hb.terminal_connected:
            return _emit({"ok": False, "error": "Fresh connected MT5 EA heartbeat required before activation."}, exit_code=1)
        if hb.account_trade_mode != "DEMO" or hb.broker_server.strip().lower() != "metaquotes-demo":
            return _emit({"ok": False, "error": f"Refusing activation on non-MetaQuotes-Demo account ({hb.broker_server}/{hb.account_trade_mode})."}, exit_code=1)
        if hb.expert_trade_allowed:
            return _emit({"ok": False, "error": "Refusing clock policy activation while EA Algo Trading is enabled."}, exit_code=1)
        if hb.open_positions or hb.pending_orders:
            return _emit({"ok": False, "error": "Refusing clock policy activation while broker positions or pending orders exist."}, exit_code=1)
        if DemoSessionGrantStore(storage).active_grants():
            return _emit({"ok": False, "error": "Refusing clock policy activation while an execution grant is active."}, exit_code=1)

        wc = capture_fresh_windows_clock_evidence(data_root=storage.root)
        offs = wc.get("offset_seconds") or []
        ntp_ok = bool(offs) and all(abs(float(x)) <= 1.0 for x in offs)
        w32_ok = (
            str(wc.get("service", "")).strip().lower() == "running"
            and "cmos" not in str(wc.get("source") or "").lower()
            and bool(wc.get("source"))
            and not str(wc.get("leap") or "").startswith("3")
            and ntp_ok
        )
        if not w32_ok:
            return _emit({"ok": False, "error": "Fresh Windows Time / NTP verification failed; policy NOT activated.", "windows_clock_evidence": wc}, exit_code=1)

        now_dt = datetime.now(timezone.utc)
        # Anchor activation slightly prior to current quote so the live tick itself is verified,
        # strictly forward-only after this authorization timestamp (zero retroactive quarantine release!).
        act_iso = (now_dt - timedelta(seconds=10)).isoformat()
        candidate = WinterBoundedMappingPolicy(
            broker_server_exact="MetaQuotes-Demo",
            account_fingerprint_exact=hb.account_fingerprint,
            terminal_identity_exact=hb.terminal_identity,
            winter_offset_seconds=7200,
            activated_at_utc=act_iso,
            activated_in_production=True,
        )
        if hb.quote_time_msc is None:
            return _emit({"ok": False, "error": "Live quote timestamp missing; policy NOT activated."}, exit_code=1)
        eval_check = evaluate_winter_only_bounded_policy(
            raw_broker_epoch_seconds=float(hb.quote_time_msc) / 1000.0,
            broker_server=hb.broker_server,
            local_receipt_utc=now_dt,
            windows_time_synchronized=True,
            ntp_offsets_within_1s=True,
            account_fingerprint=hb.account_fingerprint,
            terminal_identity=hb.terminal_identity,
            feed_connected=True,
            windows_sync_evidence_age_seconds=0.0,
            ntp_evidence_age_seconds=0.0,
            policy=candidate,
        )
        if not eval_check["permitted_for_forward_use"]:
            return _emit(
                {
                    "ok": False,
                    "error": f"Pre-activation live check failed closed: {eval_check['blockers']}",
                    "evaluation": eval_check,
                    "activated_in_production": False,
                },
                exit_code=1,
            )

        store.save_authorized_state(policy=candidate, operator_approval_note=str(args.operator_note).strip())
        audit_entry = {
            "timestamp_utc": now_dt.isoformat(),
            "action": "activate_winter_clock_policy",
            "policy_id": candidate.policy_id,
            "broker_server": candidate.broker_server_exact,
            "account_fingerprint_bound": bool(hb.account_fingerprint),
            "terminal_identity_bound": bool(hb.terminal_identity),
            "winter_offset_seconds": candidate.winter_offset_seconds,
            "activated_at_utc": candidate.activated_at_utc,
            "hard_expires_at_utc": candidate.hard_expires_at_utc,
            "summer_utc_plus_3_empirically_verified": False,
            "creates_execution_grant_or_enables_trading": False,
            "operator_note": str(args.operator_note).strip(),
            "ntp_accounting": wc.get("ntp_accounting"),
        }
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(audit_entry) + "\n")
        return _emit(
            {
                "ok": True,
                "activated_in_production": True,
                "policy_id": candidate.policy_id,
                "activated_at_utc": candidate.activated_at_utc,
                "hard_expires_at_utc": candidate.hard_expires_at_utc,
                "creates_execution_grant_or_enables_trading": False,
                "summer_utc_plus_3_empirically_verified": False,
                "pre_activation_eval": {
                    "quote_age_seconds": eval_check["quote_age_seconds"],
                    "raw_lead_seconds": eval_check["raw_lead_seconds"],
                    "normalized_utc": eval_check["candidate_normalized_utc"],
                },
                "ntp_accounting": wc.get("ntp_accounting"),
            }
        )

    if args.command == "v18-broker-clock-probe":
        if not args.confirm_readonly_clock_probe:
            return _emit(
                {
                    "ok": False,
                    "error": "Refusing bounded broker clock probe without explicit --confirm-readonly-clock-probe flag.",
                    "broker_orders_submitted": 0,
                    "windows_clock_modified": False,
                },
                exit_code=1,
            )
        from engine.execution.market_intelligence import run_bounded_broker_clock_probe

        res = run_bounded_broker_clock_probe(
            symbol=args.symbol,
            sample_count=args.samples,
            interval_seconds=args.interval,
        )
        return _emit(res, exit_code=0 if res.get("ok") else 1)

    if args.command == "v18-v162-status":
        from agents.v162_orchestrator import inspect_v162_production_status

        return _emit({"ok": True, **inspect_v162_production_status(storage)})

    if args.command == "v18-v173-status":
        from agents.v173_runner import summarize_v173_proposals_status

        return _emit({"ok": True, **summarize_v173_proposals_status(storage)})

    if args.command == "v18-dual-engine-control":
        from engine.execution.dual_engine import DualEngineCoordinator

        coord = DualEngineCoordinator(storage)
        if args.action == "startup_reconcile":
            return _emit({"ok": True, **coord.startup_reconcile()})
        if args.action == "shutdown":
            return _emit({"ok": True, **coord.graceful_shutdown(reason=args.reason)})
        if args.action == "emergency_stop":
            from engine.execution.grants import DemoSessionGrantStore

            revoked = DemoSessionGrantStore(storage).revoke_all_active(f"cli_emergency_stop:{args.reason}")
            res = coord.graceful_shutdown(reason=f"emergency_stop:{args.reason}")
            return _emit({"ok": True, "emergency_stop_active": True, "grants_revoked": revoked, **res})

    if args.command == "v18-prepare-bridge":
        from engine.execution.bridge_setup import prepare_mt5_bridge_config

        res = prepare_mt5_bridge_config(
            bridge_root=Path(args.bridge_root),
            storage=storage,
            write_files=bool(args.write_files),
        )
        return _emit({"ok": True, **res})

    if args.command == "engine-a-run":
        from engine.execution.runtime_workers import run_engine_a_process

        res = run_engine_a_process(
            storage=storage,
            mode=args.mode,
            bridge_root=Path(args.bridge_root) if args.bridge_root else None,
            fixture_path=Path(args.fixture_json) if args.fixture_json else None,
            poll_interval_seconds=args.poll_interval,
            max_ticks=args.max_ticks,
            clock_refresh_interval_seconds=args.clock_refresh_interval,
        )
        return _emit(res)

    if args.command == "v18-conditional-smoke-spec":
        from engine.execution.conditional_smoke import DEFAULT_CONDITIONAL_SMOKE_POLICY, ConditionalSmokeStateStore

        pol = DEFAULT_CONDITIONAL_SMOKE_POLICY
        st = ConditionalSmokeStateStore(storage).load()
        return _emit(
            {
                "ok": True,
                "policy": pol.model_dump(),
                "strategy_fingerprint": pol.strategy_fingerprint(),
                "risk_config_fingerprint": pol.risk_config_fingerprint(),
                "current_durable_state": st,
                "creates_grant_or_submits_order": False,
            }
        )

    if args.command == "v18-conditional-smoke-run":
        if not args.confirm_conditional_smoke_phase_h or len(str(args.operator_note or "").strip()) < 5:
            return _emit(
                {
                    "ok": False,
                    "error": "Refusing Phase H conditional smoke launch without --confirm-conditional-smoke-phase-h and explicit --operator-note.",
                    "grants_issued": 0,
                    "broker_orders_submitted": 0,
                },
                exit_code=1,
            )
        from engine.execution.conditional_smoke import launch_live_conditional_smoke_engine_a

        try:
            res = launch_live_conditional_smoke_engine_a(
                storage=storage,
                operator_approval_note=str(args.operator_note).strip(),
                bridge_root=Path(args.bridge_root) if args.bridge_root else None,
                poll_interval_seconds=float(args.poll_interval),
                force_new_window=bool(args.force_new_window),
            )
            return _emit(res)
        except Exception as exc:  # noqa: BLE001
            return _emit({"ok": False, "error": str(exc), "broker_orders_submitted": 0}, exit_code=1)

    if args.command == "v18-ipc-handshake":
        from engine.execution.bridge_protocol import (
            BRIDGE_PROTOCOL_VERSION,
            LocalBridgeFilesystem,
            load_canonical_bridge_secret,
        )
        from engine.execution.status_snapshot import _discover_configured_bridge_root

        broot = Path(args.bridge_root) if args.bridge_root else _discover_configured_bridge_root(storage)
        if broot is None or not broot.is_dir():
            return _emit({"ok": False, "error": "MT5 bridge root unavailable.", "broker_order_api_called": False}, exit_code=1)
        try:
            secret = load_canonical_bridge_secret(broot)
        except ValueError as exc:
            return _emit({"ok": False, "error": str(exc), "broker_order_api_called": False}, exit_code=1)

        fs = LocalBridgeFilesystem(broot)
        count = max(1, min(20, int(args.count)))
        results: list[dict[str, Any]] = []
        consecutive_ok = 0
        last_boot_id: str | None = None
        last_ok_utc: str | None = None

        for idx in range(count):
            # If requested on the first iteration, place synthetic harmless probe files for direct MT5 sandbox test
            run_probe = bool(args.run_sandbox_probe) and (idx == 0)
            if run_probe:
                probe_dir = broot / "state" / "diag_probe"
                probe_dir.mkdir(parents=True, exist_ok=True)
                (probe_dir / "probe_ext.cmd").write_text("CONFLUENCE_SANDBOX_PROBE_CMD_ONLY\n", encoding="utf-8")
                (probe_dir / "probe_ext.cmd.txt").write_text("CONFLUENCE_SANDBOX_PROBE_CMD_TXT_OK\n", encoding="utf-8")
            res = fs.run_authenticated_handshake(
                secret=secret,
                run_sandbox_probe=run_probe,
                include_history_audit=bool(args.include_history_audit) and (idx == count - 1),
                timeout_seconds=float(args.timeout),
            )
            results.append(res)
            if res.get("ok"):
                consecutive_ok += 1
                last_boot_id = res.get("ea_boot_id")
                last_ok_utc = res.get("responded_at_utc")
            else:
                consecutive_ok = 0
                break

        all_passed = consecutive_ok == count
        if all_passed and last_boot_id:
            storage.atomic_write_json(
                Path("checkpoints/ipc_handshake_state.json"),
                {
                    "protocol_version": BRIDGE_PROTOCOL_VERSION,
                    "verified": True,
                    "ea_boot_id": last_boot_id,
                    "consecutive_successes": consecutive_ok,
                    "last_successful_handshake_utc": last_ok_utc,
                    "broker_order_api_called": False,
                    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                },
                overwrite=True,
            )
        return _emit(
            {
                "ok": all_passed,
                "requested_count": count,
                "consecutive_successes": consecutive_ok,
                "protocol_version": BRIDGE_PROTOCOL_VERSION,
                "broker_order_api_called": False,
                "grants_issued": 0,
                "results": results,
            },
            exit_code=0 if all_passed else 1,
        )

    if args.command == "v18-reconcile-quarantine":
        if not args.confirm_evidence_reconciliation:
            return _emit(
                {"ok": False, "quarantine_retained": True, "error": "Explicit --confirm-evidence-reconciliation flag required."},
                exit_code=1,
            )
        from engine.execution.account import AccountIdentityMonitor
        from engine.execution.bridge_protocol import LocalBridgeFilesystem, load_canonical_bridge_secret
        from engine.execution.gateway import DemoExecutionGateway, LocalFileBridgeTransport
        from engine.execution.grants import DemoSessionGrantStore
        from engine.execution.intervention import PositionOwnershipRegistry
        from engine.execution.modes import OperatingModeMachine
        from engine.execution.status_snapshot import _discover_configured_bridge_root

        broot = Path(args.bridge_root) if args.bridge_root else _discover_configured_bridge_root(storage)
        if broot is None or not broot.is_dir():
            return _emit({"ok": False, "quarantine_retained": True, "error": "MT5 bridge root unavailable."}, exit_code=1)
        try:
            secret = load_canonical_bridge_secret(broot)
        except ValueError as exc:
            return _emit({"ok": False, "quarantine_retained": True, "error": str(exc)}, exit_code=1)

        fs = LocalBridgeFilesystem(broot)
        hs_audit = fs.run_authenticated_handshake(secret=secret, include_history_audit=True, timeout_seconds=8.0)
        if not hs_audit.get("ok") or not hs_audit.get("history_audit"):
            return _emit(
                {
                    "ok": False,
                    "quarantine_retained": True,
                    "error": "Authenticated live EA broker-history audit failed; quarantine retained fail-closed.",
                    "handshake": hs_audit,
                },
                exit_code=1,
            )

        gw = DemoExecutionGateway(
            storage=storage,
            transport=LocalFileBridgeTransport(broot),
            grant_store=DemoSessionGrantStore(storage),
            ownership_registry=PositionOwnershipRegistry(storage),
            mode_machine=OperatingModeMachine(),
            account_monitor=AccountIdentityMonitor(),
            bridge_secret=secret,
        )
        stale_path = (broot / "inbox" / args.stale_inbox_filename) if args.stale_inbox_filename else (broot / "inbox" / f"{args.command_id}.cmd")
        arch_dir = Path(args.archive_dir) if args.archive_dir else (storage.root / "archives" / f"reconciled_{args.intent_id}")
        rec_res = gw.reconcile_uncertain_quarantine_unexecuted(
            intent_id=args.intent_id,
            grant_id=args.grant_id,
            command_id=args.command_id,
            broker_history_audit=hs_audit["history_audit"],
            operator_note=args.operator_note,
            stale_command_inbox_path=stale_path,
            private_archive_dir=arch_dir,
        )
        return _emit(rec_res, exit_code=0 if rec_res.get("ok") else 1)

    if args.command == "engine-b-run":
        from engine.execution.runtime_workers import run_engine_b_process

        res = run_engine_b_process(
            storage=storage,
            poll_interval_seconds=args.poll_interval,
            max_ticks=args.max_ticks,
        )
        return _emit(res)

    if args.command == "engine-b-hybrid-run":
        import os as _os
        from agents.hybrid_orchestrator import run_hybrid_five_agent_session
        from engine.execution.research_sessions import ResearchSessionStore
        from engine.execution.runtime_workers import EngineBRuntimeLock

        lock = EngineBRuntimeLock(storage)
        acq = lock.acquire(role="engine_b_hybrid")
        if not acq.get("acquired"):
            return _emit(
                {"ok": False, "error": f"Unable to acquire Engine B lock for hybrid session: {acq}"},
                exit_code=1,
            )
        try:
            sess_store = ResearchSessionStore(storage)
            sess_rec = sess_store.load_session(args.session_id) or {}
            # Optional isolated acceptance namespace (server-side env var only; protects production memory & trials
            # while STILL reconciling live NVIDIA API spend accurately into production ledger & grant store!).
            iso_results_raw = _os.environ.get("CONFLUENCE_HYBRID_ACCEPTANCE_RESULTS_DIR", "").strip()
            results_storage = ResearchStorage(Path(iso_results_raw)) if iso_results_raw else storage
            allow_mem = _os.environ.get("CONFLUENCE_HYBRID_ACCEPTANCE_ALLOW_MEMORY", "true").strip().lower() != "false"

            report = run_hybrid_five_agent_session(
                storage=results_storage,
                ledger_storage=storage,
                dataset_storage=storage,
                session_store_root=storage,
                model=args.model,
                authorization_id=args.authorization_id,
                session_id=args.session_id,
                job_id=str(sess_rec.get("job_id") or f"job-{args.session_id}"),
                objective=str(sess_rec.get("objective") or ""),
                existing_grant_id=args.grant_id,
                is_mock=False,
                require_workflow_marker=True,
                write_workflow_marker=False,
                enforce_min_interval=True,
                pacing_seconds=max(3.0, float(args.pacing_seconds)),
                allow_memory_mutation=allow_mem,
                response_generation_mode="auto",
            )
            return _emit(
                {
                    "ok": report.get("verdict") == "PASSED",
                    "session_id": report.get("session_id"),
                    "verdict": report.get("verdict"),
                    "state": report.get("state"),
                    "requests_dispatched": (report.get("token_totals") or {}).get("requests_dispatched"),
                    "total_tokens": (report.get("token_totals") or {}).get("total_tokens"),
                },
                exit_code=0 if report.get("verdict") == "PASSED" else 1,
            )
        finally:
            lock.release()

    if args.command == "phase-b2-diag":
        from agents.hybrid_orchestrator import run_phase_b2_structured_diagnostic

        sc_override = (
            None
            if args.schema_charged_in_prompt == "auto"
            else (args.schema_charged_in_prompt == "true")
        )
        report = run_phase_b2_structured_diagnostic(
            storage=storage,
            model=args.model,
            authorization_id=args.authorization_id,
            job_id=args.job_id,
            is_mock=False,
            write_structured_output_marker=True,
            enforce_min_interval=True,
            max_tokens_budget=int(args.max_tokens),
            max_output_tokens=int(args.max_output_tokens),
            ttl_seconds=int(args.ttl_seconds),
            schema_charged_in_prompt_tokens_override=sc_override,
        )
        return _emit(report, exit_code=0 if report.get("all_10_gates_passed") else 1)

    if args.command == "phase-b2c-diag":
        from agents.hybrid_orchestrator import run_phase_b2c_adaptive_diagnostic

        report = run_phase_b2c_adaptive_diagnostic(
            storage=storage,
            model=args.model,
            authorization_id=args.authorization_id,
            job_id=args.job_id,
            is_mock=False,
            write_structured_output_marker=True,
            enforce_min_interval=True,
            max_tokens_budget=int(args.max_tokens),
            max_output_tokens=int(args.max_output_tokens),
            ttl_seconds=int(args.ttl_seconds),
        )
        return _emit(report, exit_code=0 if report.get("all_15_gates_passed") else 1)

    if args.command == "nvidia-cb-reset-audited":
        gs = ExternalGrantStore(storage)
        if gs.snapshot().get("active_grant") is not None:
            return _emit({"ok": False, "error": "Refusing CB reset: active external grant exists."}, exit_code=1)
        wk = BackgroundResearchWorker(storage)
        running_jobs = [j.job_id for j in wk.load_queue() if j.status == "running"]
        if running_jobs:
            return _emit({"ok": False, "error": f"Refusing CB reset: running queue jobs exist: {running_jobs}"}, exit_code=1)
        ledger = SharedBudgetLedger(storage)
        rec = ledger.reset_consecutive_failures_audited(
            authorization_id=args.authorization_id,
            reason=args.reason,
            previous_failure_summary=args.previous_failure_summary,
        )
        return _emit({"ok": True, "reset_record": rec})

    if args.command == "phase-c-run":
        from agents.hybrid_orchestrator import run_hybrid_five_agent_session

        report = run_hybrid_five_agent_session(
            storage=storage,
            model=args.model,
            authorization_id=args.authorization_id,
            session_id=args.session_id,
            job_id=args.job_id,
            objective=args.objective,
            is_mock=False,
            require_workflow_marker=bool(args.require_workflow_marker),
            write_workflow_marker=not bool(args.no_write_workflow_marker),
            enforce_min_interval=True,
            pacing_seconds=max(3.0, float(args.pacing_seconds)),
            response_generation_mode=args.response_mode,
        )
        return _emit(report, exit_code=0 if report.get("verdict") == "PASSED" else 1)

    if args.command == "engine-b-control":
        from engine.execution.engine_b_runtime import EngineBControlStore

        ctrl = EngineBControlStore(storage)
        if args.action == "pause":
            return _emit({"ok": True, "control": ctrl.pause(reason=args.reason)})
        if args.action == "resume":
            return _emit({"ok": True, "control": ctrl.resume(reason=args.reason)})
        return _emit({"ok": True, "control": ctrl.load()})

    if args.command == "v20-isolation-audit":
        from engine.execution.isolation import audit_engine_b_os_isolation
        from engine.execution.status_snapshot import _discover_configured_bridge_root

        broot = Path(args.bridge_root) if args.bridge_root else _discover_configured_bridge_root(storage)
        res = audit_engine_b_os_isolation(
            data_root=storage.root,
            bridge_root=broot,
            run_subprocess_probe=bool(args.run_probe),
        )
        return _emit({"ok": True, **res})

    if args.command == "v20-curriculum-status":
        from engine.data.curriculum import HistoricalResearchCurriculum

        res = HistoricalResearchCurriculum(storage).inspect_available_curriculum()
        return _emit({"ok": True, **res})

    if args.command == "v21-plain-status-map":
        from engine.execution.plain_status import export_plain_language_mapping

        return _emit({"ok": True, **export_plain_language_mapping()})

    if args.command == "v21-control":
        from engine.execution.account_manager import AccountRegistryStore
        from engine.execution.lab_controls import LabControlManager
        from engine.execution.status_snapshot import (
            _authoritative_account_from_fresh_heartbeat,
            _discover_configured_bridge_root,
            build_v18_laboratory_snapshot,
        )
        from engine.execution.bridge_protocol import LocalBridgeFilesystem

        ctrl = LabControlManager(storage)
        broot = _discover_configured_bridge_root(storage)

        if args.control == "power_ai":
            res = ctrl.power_ai_control(
                args.action,
                spawn_workers=bool(args.spawn_workers),
                bridge_root=broot,
            )
            return _emit(res, exit_code=0 if res.get("ok") else 1)

        if args.control == "data_gathering":
            snap = build_v18_laboratory_snapshot(storage, bridge_root=broot, probe_mt5_readonly=False)
            mt5_ok = bool(snap["account"]["connected"])
            clock_ok = bool(snap["clock_integrity"]["gate_passed"])
            live_feed = snap["clock_integrity"].get("live_ea_feed") or {}
            res = ctrl.data_gathering_control(
                args.action,
                mt5_connected=mt5_ok,
                market_closed_or_frozen=bool(mt5_ok and not live_feed.get("heartbeat_fresh", True)),
                data_quality_issue=bool(mt5_ok and not clock_ok and snap["mql5_bridge"].get("storage_fail_closed")),
            )
            return _emit(res, exit_code=0 if res.get("ok") else 1)

        if args.control == "ai_research":
            resolved_objective = args.objective
            if args.objective_b64 is not None:
                import base64 as _b64

                try:
                    resolved_objective = _b64.b64decode(str(args.objective_b64).encode("ascii"), validate=True).decode("utf-8")
                except Exception as exc:
                    return _emit({"ok": False, "code": "invalid_objective_encoding", "message": f"Invalid base64 objective payload: {exc}"}, exit_code=1)
            res = ctrl.ai_research_control(
                args.action,
                objective=resolved_objective,
                preset=args.preset,
                custom_minutes=args.custom_minutes,
                provider=args.provider,
                model=args.model,
                confirm_token=args.confirm_token,
                confirmed_operator_authorization=bool(args.confirmed_operator_authorization),
                historical_period=args.historical_period,
                strategy_scope=args.strategy_scope,
                spawn_worker=bool(args.spawn_workers),
            )
            return _emit(res, exit_code=0 if res.get("ok") else 1)

        if args.control == "auto_trading":
            if args.action != "status":
                return _emit(
                    {
                        "ok": False,
                        "code": "auto_trading_browser_bypass_blocked",
                        "message": "Auto Trading cannot be activated from a single browser toggle. Explicit multi-gate verification and signed operator authorization are required.",
                    },
                    exit_code=1,
                )
            snap = build_v18_laboratory_snapshot(storage, bridge_root=broot, probe_mt5_readonly=False)
            return _emit({"ok": True, "control": "auto_trading", **snap["v21_trader_workspace"]["controls"]["auto_trading"]})

        if args.control == "emergency_stop":
            if args.action == "clear":
                storage.atomic_write_json(
                    Path("checkpoints/gateway_emergency_stop.json"),
                    {
                        "emergency_stop_active": False,
                        "reason": f"operator_cleared:{args.reason}",
                        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                    },
                    overwrite=True,
                )
                return _emit(
                    {
                        "ok": True,
                        "control": "emergency_stop",
                        "action": "clear",
                        "emergency_stop_active": False,
                        "broker_execution_enabled": False,
                        "message": "Emergency Stop cleared. System remains in safe non-executing mode.",
                    }
                )
            from engine.execution.dual_engine import DualEngineCoordinator

            res = DualEngineCoordinator(storage).emergency_stop(args.reason)
            return _emit({"ok": True, "control": "emergency_stop", **res})

        if args.control == "account":
            reg = AccountRegistryStore(storage)
            hb_data = None
            hb_fresh = False
            if broot is not None and broot.is_dir():
                try:
                    hb = LocalBridgeFilesystem(broot).read_heartbeat()
                    if hb is not None:
                        hb_data = hb.model_dump()
                        hb_fresh = -5.0 <= hb.age_seconds() <= 15.0
                except Exception:
                    hb_data = None
            acct_snap = _authoritative_account_from_fresh_heartbeat(hb_data, heartbeat_fresh=hb_fresh)
            if args.action in ("refresh", "detect"):
                rec = reg.reconcile_observation(
                    acct_snap,
                    ea_boot_id=(hb_data.get("ea_boot_id") if hb_data else None),
                    heartbeat_fresh=hb_fresh,
                    persist=True,
                )
                return _emit({"ok": True, "control": "account", "action": args.action, **rec})
            if args.action == "verify":
                ver = reg.verify_current_account(acct_snap, heartbeat_fresh=hb_fresh)
                return _emit({"control": "account", "action": "verify", **ver}, exit_code=0 if ver.get("ok") else 1)
            if args.action == "configure_allocation":
                cfg_res = reg.configure_allocated_capital(
                    allocated_strategy_budget_usd=float(args.allocated_budget_usd or 10000.0),
                    risk_per_trade_pct=float(args.risk_per_trade_pct if args.risk_per_trade_pct is not None else 0.5),
                    broker_balance=(acct_snap.balance if acct_snap else None),
                    currency=(acct_snap.currency if acct_snap else "USD"),
                )
                return _emit({"control": "account", "action": "configure_allocation", **cfg_res}, exit_code=0 if cfg_res.get("ok") else 1)
            return _emit({"ok": False, "message": f"Unsupported account action: {args.action}"}, exit_code=1)

    if args.command == "chart-snapshot":
        from engine.execution.chart_feed import capture_chart_snapshot_once

        try:
            res = capture_chart_snapshot_once(
                storage=storage,
                symbol=args.symbol,
                timeframe=args.timeframe,
                count=args.count,
            )
            return _emit(res, exit_code=0 if res.get("ok") else 1)
        except ValueError as exc:
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "chart-history":
        from engine.execution.chart_feed import fetch_chart_history_once

        try:
            res = fetch_chart_history_once(
                storage=storage,
                symbol=args.symbol,
                timeframe=args.timeframe,
                before_time=args.before,
                limit=args.limit,
            )
            return _emit(res, exit_code=0 if res.get("ok") else 1)
        except ValueError as exc:
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    if args.command == "chart-daemon-run":
        from engine.execution.chart_feed import run_chart_feed_daemon

        try:
            res = run_chart_feed_daemon(
                storage=storage,
                symbol=args.symbol,
                initial_timeframe=args.timeframe,
                poll_interval_seconds=max(0.1, float(args.poll_seconds)),
                reconcile_interval_seconds=max(0.5, float(args.reconcile_seconds)),
                idle_timeout_seconds=max(0.0, float(args.idle_timeout)),
                max_ticks=max(0, int(args.max_ticks)),
            )
            return _emit(res, exit_code=0 if res.get("ok") else 1)
        except ValueError as exc:
            return _emit({"ok": False, "error": str(exc)}, exit_code=1)

    return 1


if __name__ == "__main__":
    sys.exit(main())
