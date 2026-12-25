"""Command-line entry point for the CONFLUENCE AI Python research engine."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from agents.memory import ResearchMemoryStore
from agents.roles import ResearchCoordinatorAgent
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

    rc = sub.add_parser("run-research-cycle", help="Run the 5-agent local deterministic research cycle and persist memory.")
    rc.add_argument("--dataset-path", required=True)
    rc.add_argument("--symbol", required=True)
    rc.add_argument("--timeframe", required=True)
    rc.add_argument("--experiment-id", default=None)
    rc.add_argument("--seed", type=int, default=42)

    args = parser.parse_args(argv)
    cfg = ResearchConfig.from_env(args.data_root)
    storage = ResearchStorage(cfg.data_root)

    if args.command == "diagnostics":
        storage_ok = storage.root.exists() and storage.root.is_dir()
        try:
            mt5_diag = MT5ReadOnlyAdapter().diagnostics(symbols=tuple(args.symbols))
        except Exception as exc:  # noqa: BLE001
            mt5_diag = {"connected": False, "read_only_enforced": True, "trading_enabled": False, "error": str(exc)}
        return _emit(
            {
                "ok": True,
                "engine_version": __version__,
                "research_only": True,
                "data_root": str(storage.root),
                "data_root_accessible": storage_ok,
                "mt5": mt5_diag,
            }
        )

    if args.command == "sync-mt5":
        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        adapter = MT5ReadOnlyAdapter()
        for sym in args.symbols:
            for tf in args.timeframes:
                try:
                    manifest = sync_mt5_dataset(
                        symbol=sym,
                        timeframe=tf,
                        days=args.days,
                        config=cfg,
                        adapter=adapter,
                    )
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
            base64.b64decode(args.params_b64).decode("utf-8")
            if args.params_b64
            else args.params_json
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
        risk_cfg = RiskConfig(
            initial_equity=args.initial_equity,
            fixed_lots=args.fixed_lots,
        )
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

    if args.command == "run-research-cycle":
        df = storage.read_parquet(Path(args.dataset_path))
        memory = ResearchMemoryStore(storage)
        coordinator = ResearchCoordinatorAgent(memory=memory)
        output = coordinator.run_cycle(
            df,
            symbol=args.symbol,
            timeframe=args.timeframe,
            dataset_ref=str(args.dataset_path),
            experiment_id=args.experiment_id,
            seed=args.seed,
        )
        return _emit({"ok": True, "engine_version": ENGINE_VERSION, **output})

    return 1


if __name__ == "__main__":
    sys.exit(main())
