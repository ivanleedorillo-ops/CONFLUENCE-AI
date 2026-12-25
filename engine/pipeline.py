"""Historical market-data ingestion pipeline (read-only MT5 -> validate -> E: drive storage)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from engine.adapters.mt5_readonly import MT5ReadOnlyAdapter
from engine.config import ResearchConfig
from engine.data.normalization import normalize_mt5_rates
from engine.data.validation import validate_ohlcv
from engine.storage import ResearchStorage


def sync_mt5_dataset(
    *,
    symbol: str,
    timeframe: str,
    days: int = 90,
    config: ResearchConfig | None = None,
    adapter: MT5ReadOnlyAdapter | None = None,
    now_utc: datetime | None = None,
    drop_incomplete_latest: bool = True,
) -> dict[str, Any]:
    """Fetch, normalize, validate, and atomically persist a historical MT5 dataset.

    Refuses to mark invalid datasets as processed; raises ValueError if critical OHLCV
    integrity errors are detected.
    """
    cfg = config or ResearchConfig.from_env()
    storage = ResearchStorage(cfg.data_root)
    mt5_adapter = adapter or MT5ReadOnlyAdapter()

    raw_df, provenance = mt5_adapter.fetch_historical_bars(
        symbol=symbol,
        timeframe=timeframe,
        days=days,
    )
    normalized_df = normalize_mt5_rates(raw_df, symbol=symbol, timeframe=timeframe)
    processed_df, report = validate_ohlcv(
        normalized_df,
        symbol=symbol,
        timeframe=timeframe,
        now_utc=now_utc,
        drop_incomplete_latest=drop_incomplete_latest,
    )

    if not report.is_valid:
        raise ValueError(
            f"Validation failed for {symbol} {timeframe}: {'; '.join(report.errors)}"
        )

    manifest = storage.save_market_dataset(
        raw_df=raw_df,
        processed_df=processed_df,
        symbol=symbol,
        timeframe=timeframe,
        source="mt5",
        validation_report=report.to_dict(),
        provenance=provenance,
    )
    return manifest
