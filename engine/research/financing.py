"""Phase O — V2.0.0-rc4 Versioned Historical Financing Scenario & Data Limitations (`financing-policy-v1`).

Honest scientific invariant:
  - Historical MT5 Parquet archives do NOT include historical daily broker swap/financing rate tables.
  - CONFLUENCE AI NEVER invents historical broker swap rates and NEVER assumes current MetaQuotes-Demo
    swap rates applied unchanged across 2021-2026 archives.
  - Default mode (`unknown_disclosed`) preserves bit-for-bit parity with Operation 05 / Operation 06
    while explicitly labeling financing as unmodeled (`financing_known = False`).
  - Opt-in `conservative_sensitivity_scenario` applies pre-registered hypothetical daily financing
    sensitivity charges across UTC day rollovers (including optional Wednesday triple-swap) strictly
    as a labeled sensitivity diagnostic — never mislabeled as broker-verified historical carry!
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

FINANCING_POLICY_VERSION = "financing-policy-v1"


class FinancingScenarioPolicy(BaseModel):
    """Opt-in versioned research-only financing assumption specification."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_version: Literal["financing-policy-v1"] = FINANCING_POLICY_VERSION
    mode: Literal["unknown_disclosed", "conservative_sensitivity_scenario"] = "unknown_disclosed"
    # USD per 1.00 standard lot per overnight rollover (negative = debit/cost, positive = credit)
    long_swap_usd_per_lot_day: float = Field(default=0.0, ge=-500.0, le=500.0)
    short_swap_usd_per_lot_day: float = Field(default=0.0, ge=-500.0, le=500.0)
    triple_swap_weekday: int = Field(default=2, ge=0, le=6)  # 2 = Wednesday (standard FX/CFD convention)
    provenance_label: str = "unverified_historical_financing_disclosed"

    def compute_rollover_financing_usd(
        self,
        *,
        prev_ms: int,
        curr_ms: int,
        side: int,
        lots: float,
    ) -> float:
        """Compute conservative sensitivity financing impact when an open position crosses UTC calendar days."""
        if self.mode != "conservative_sensitivity_scenario" or lots <= 0.0 or curr_ms <= prev_ms:
            return 0.0
        prev_dt = datetime.fromtimestamp(prev_ms / 1000.0, tz=timezone.utc)
        curr_dt = datetime.fromtimestamp(curr_ms / 1000.0, tz=timezone.utc)
        day_diff = (curr_dt.date() - prev_dt.date()).days
        if day_diff <= 0:
            return 0.0
        rate = self.long_swap_usd_per_lot_day if side == 1 else self.short_swap_usd_per_lot_day
        # Count crossed calendar boundaries (including Wednesday triple-swap multiplier when crossed)
        rollover_units = 0
        for d_step in range(day_diff):
            wd = (prev_dt.weekday() + d_step) % 7
            # Skip Saturday/Sunday non-trading rollovers; Wednesday applies 3x weekend carry
            if wd == self.triple_swap_weekday:
                rollover_units += 3
            elif wd in (0, 1, 3, 4):
                rollover_units += 1
        return round(float(rate) * float(lots) * rollover_units, 6)


def assess_historical_financing_availability(data_root: Path) -> dict[str, Any]:
    """Inspect local archives honestly to determine whether verified historical swap schedules exist."""
    md_dir = data_root / "market_data"
    swap_files = [
        str(p.relative_to(data_root))
        for p in md_dir.rglob("*")
        if p.is_file() and any(tok in p.name.lower() for tok in ("swap", "financing", "rollover_rate", "carry"))
    ] if md_dir.is_dir() else []
    return {
        "policy_version": FINANCING_POLICY_VERSION,
        "historical_financing_data_available_locally": len(swap_files) > 0,
        "detected_financing_files": swap_files,
        "historical_clock_convention": "source_clock = unverified (live winter-only UTC+2 policy NEVER retrospectively applied)",
        "invented_historical_swap_rates_permitted": False,
        "current_broker_swap_extrapolation_permitted": False,
        "recommended_conservative_sensitivity_scenarios": {
            "XAUUSD": {
                "long_swap_usd_per_lot_day_sensitivity": [-15.0, -30.0],
                "short_swap_usd_per_lot_day_sensitivity": [-10.0, 5.0],
                "note": "Hypothetical sensitivity bounds ONLY; NOT confirmed MetaQuotes-Demo historical rates.",
            },
            "EURUSD": {
                "long_swap_usd_per_lot_day_sensitivity": [-8.0, -15.0],
                "short_swap_usd_per_lot_day_sensitivity": [-5.0, 3.0],
                "note": "Hypothetical sensitivity bounds ONLY; NOT confirmed MetaQuotes-Demo historical rates.",
            },
        },
        "qualification_limitation": (
            "Any multi-day strategy evaluated without verified historical financing must disclose unmodeled carry "
            "and pass conservative financing sensitivity analysis before independent confirmation."
        ),
    }
