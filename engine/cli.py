"""Command-line entry point for the CONFLUENCE AI Python research engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from engine import __version__
from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
from engine.config import PRIMARY_RESEARCH_TIMEFRAMES, ResearchConfig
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
    parser.add_argument("--data-root", default=None, help="Override research data root (defaults to CONFLUENCE_DATA_ROOT or E:\\CONFLUENCE-DATA)")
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

    return 1


if __name__ == "__main__":
    sys.exit(main())
