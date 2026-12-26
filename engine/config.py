"""Central configuration for the CONFLUENCE AI Python research engine."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"

TIMEFRAME_SECONDS: dict[str, int] = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}

PRIMARY_RESEARCH_TIMEFRAMES: tuple[str, ...] = ("M15", "H1", "H4")
ALLOWED_RESEARCH_TIMEFRAMES: tuple[str, ...] = ("M15", "H1", "H4", "D1")


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    asset_class: str
    description: str
    digits: int
    point: float
    contract_size: float
    tick_size: float
    tick_value: float
    base_currency: str
    quote_currency: str
    profit_currency: str
    min_lot: float
    max_lot: float
    lot_step: float
    default_spread_points: float
    default_slippage_points: float
    commission_per_lot_round_turn: float

    def price_delta_to_usd(self, price_delta: float, lots: float) -> float:
        """Convert a signed price move in instrument quote units into USD PnL for given lots.

        For quote_currency == USD (e.g. XAUUSD, EURUSD):
          PnL_USD = price_delta * contract_size * lots
          Equivalently: (price_delta / tick_size) * tick_value * lots
        """
        if self.profit_currency.upper() != "USD":
            raise NotImplementedError(
                f"Non-USD profit currency [{self.profit_currency}] requires explicit FX conversion rate."
            )
        return float(price_delta) * float(self.contract_size) * float(lots)


@dataclass(frozen=True)
class ResearchConfig:
    data_root: Path
    research_only: bool = True

    @classmethod
    def from_env(cls, data_root: str | Path | None = None) -> "ResearchConfig":
        if data_root is not None:
            return cls(data_root=Path(data_root), research_only=True)
        env_root = os.environ.get("CONFLUENCE_DATA_ROOT", "").strip()
        if env_root:
            return cls(data_root=Path(env_root), research_only=True)
        legacy_win = Path(r"E:\CONFLUENCE-DATA")
        if os.name == "nt" and legacy_win.exists():
            return cls(data_root=legacy_win, research_only=True)
        return cls(data_root=REPO_ROOT / "data", research_only=True)


def load_instruments_catalog(catalog_path: Path | None = None) -> dict[str, InstrumentSpec]:
    path = catalog_path or (CONFIG_DIR / "instruments.json")
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    specs: dict[str, InstrumentSpec] = {}
    for sym, entry in raw.get("instruments", {}).items():
        specs[sym.upper()] = InstrumentSpec(**entry)
    return specs


def get_instrument_spec(symbol: str, catalog_path: Path | None = None) -> InstrumentSpec:
    catalog = load_instruments_catalog(catalog_path)
    key = symbol.upper().strip()
    if key not in catalog:
        raise KeyError(f"Instrument specification not configured for symbol [{key}].")
    return catalog[key]
