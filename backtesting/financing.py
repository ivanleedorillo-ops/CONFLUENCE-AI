"""CONFLUENCE AI V1.6 Versioned Simulated Financing-Cost Architecture (Phase N).

NON-NEGOTIABLE SCIENTIFIC & FINANCIAL REALISM INVARIANTS:
  - Preserves ALL existing deterministic baseline calculations untouched when mode='disabled_baseline'.
  - NEVER applies today's spot broker swap rate retroactively as if it were authoritative multi-year history!
  - Clearly distinguishes:
      1. `disabled_baseline` (current V1.5 deterministic baseline; unmodeled financing explicitly disclosed)
      2. `sensitivity_scenario` (clearly labeled hypothetical carry-stress scenarios across trade hold nights)
      3. `historical_rate_series` (permitted ONLY when an externally verified historical daily swap table is provided)
  - NEVER fabricates broker margin requirements, stop-out liquidation curves, or real order execution.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import pandas as pd

from backtesting.models import TradeRecord

FinancingMode = Literal["disabled_baseline", "sensitivity_scenario", "historical_rate_series"]


@dataclass(frozen=True)
class FinancingScenarioConfig:
    schema_version: str = "v1.6"
    mode: FinancingMode = "disabled_baseline"
    scenario_label: str = "baseline_unmodeled_financing"
    long_daily_swap_usd_per_lot: float = 0.0
    short_daily_swap_usd_per_lot: float = 0.0
    rollover_hour_utc: int = 21  # Typical FX/CFD 21:00/22:00 UTC server rollover
    triple_swap_weekday: int = 2  # Wednesday (Monday=0 .. Sunday=6)
    account_currency: str = "USD"
    historical_rate_data_available: bool = False
    authoritative_historical_claim: Literal[False] = False

    def validate(self) -> None:
        if self.mode not in ("disabled_baseline", "sensitivity_scenario", "historical_rate_series"):
            raise ValueError(f"Unsupported financing mode [{self.mode}].")
        if self.mode == "historical_rate_series" and not self.historical_rate_data_available:
            raise ValueError(
                "Refusing mode='historical_rate_series' without authoritative historical daily swap series; "
                "never apply current broker swap rates retroactively as historical truth."
            )
        if not (0 <= int(self.rollover_hour_utc) <= 23):
            raise ValueError("rollover_hour_utc must be in [0, 23].")
        if not (0 <= int(self.triple_swap_weekday) <= 6):
            raise ValueError("triple_swap_weekday must be in [0, 6].")


DEFAULT_FINANCING_SENSITIVITY_SCENARIOS: tuple[FinancingScenarioConfig, ...] = (
    FinancingScenarioConfig(
        mode="disabled_baseline",
        scenario_label="baseline_unmodeled_0_swap",
        long_daily_swap_usd_per_lot=0.0,
        short_daily_swap_usd_per_lot=0.0,
    ),
    FinancingScenarioConfig(
        mode="sensitivity_scenario",
        scenario_label="hypothetical_moderate_negative_carry_long",
        long_daily_swap_usd_per_lot=-18.0,
        short_daily_swap_usd_per_lot=4.0,
    ),
    FinancingScenarioConfig(
        mode="sensitivity_scenario",
        scenario_label="hypothetical_adverse_two_sided_carry",
        long_daily_swap_usd_per_lot=-30.0,
        short_daily_swap_usd_per_lot=-10.0,
    ),
)


def count_rollover_nights(
    entry_time_utc: str,
    exit_time_utc: str,
    *,
    rollover_hour_utc: int = 21,
    triple_swap_weekday: int = 2,
) -> tuple[int, int]:
    """Count exact overnight rollover events and triple-swap-adjusted billing days between entry and exit."""
    t_in = pd.Timestamp(entry_time_utc).tz_convert("UTC").to_pydatetime()
    t_out = pd.Timestamp(exit_time_utc).tz_convert("UTC").to_pydatetime()
    if t_out <= t_in:
        return 0, 0

    # Walk day-by-day checking rollover_hour_utc crossing strictly inside (t_in, t_out]
    cur = datetime(t_in.year, t_in.month, t_in.day, rollover_hour_utc, 0, 0, tzinfo=timezone.utc)
    if cur <= t_in:
        cur += timedelta(days=1)

    rollover_events = 0
    billing_days = 0
    while cur <= t_out:
        rollover_events += 1
        billing_days += 3 if cur.weekday() == triple_swap_weekday else 1
        cur += timedelta(days=1)

    return rollover_events, billing_days


def evaluate_financing_sensitivity(
    trades: list[TradeRecord],
    *,
    symbol: str,
    scenarios: tuple[FinancingScenarioConfig, ...] = DEFAULT_FINANCING_SENSITIVITY_SCENARIOS,
) -> dict[str, Any]:
    """Post-process closed trades under clearly labeled hypothetical financing sensitivity scenarios.

    Does NOT alter the baseline simulation or claim retroactive historical swap accuracy.
    """
    baseline_net = round(sum(t.net_pnl_usd for t in trades), 4)
    results: list[dict[str, Any]] = []

    for sc in scenarios:
        sc.validate()
        total_swap_usd = 0.0
        long_swap_usd = 0.0
        short_swap_usd = 0.0
        total_rollovers = 0
        total_billing_days = 0

        if sc.mode != "disabled_baseline":
            for tr in trades:
                evs, bdays = count_rollover_nights(
                    tr.entry_time_utc,
                    tr.exit_time_utc,
                    rollover_hour_utc=sc.rollover_hour_utc,
                    triple_swap_weekday=sc.triple_swap_weekday,
                )
                total_rollovers += evs
                total_billing_days += bdays
                rate = (
                    sc.long_daily_swap_usd_per_lot
                    if tr.direction == "long"
                    else sc.short_daily_swap_usd_per_lot
                )
                swap_pnl = rate * tr.lots * bdays
                total_swap_usd += swap_pnl
                if tr.direction == "long":
                    long_swap_usd += swap_pnl
                else:
                    short_swap_usd += swap_pnl

        adj_net = round(baseline_net + total_swap_usd, 4)
        results.append(
            {
                "config": asdict(sc),
                "baseline_net_profit_usd": baseline_net,
                "simulated_financing_pnl_usd": round(total_swap_usd, 4),
                "long_financing_pnl_usd": round(long_swap_usd, 4),
                "short_financing_pnl_usd": round(short_swap_usd, 4),
                "financing_adjusted_net_profit_usd": adj_net,
                "total_rollover_events": total_rollovers,
                "total_triple_adjusted_billing_days": total_billing_days,
                "sign_flipped_by_financing": (baseline_net > 0 and adj_net <= 0),
            }
        )

    return {
        "schema_version": "v1.6",
        "symbol": symbol.upper(),
        "trade_count": len(trades),
        "historical_swap_data_available": False,
        "broker_margin_liquidation_modeled": False,
        "scenarios": results,
        "methodology_disclosure": (
            "Authoritative multi-year historical broker swap-rate tables are NOT available in MT5 OHLCV bars. "
            "These outputs are hypothetical financing-sensitivity scenarios ONLY — never retroactive historical "
            "swap accounting, never fabricated margin/liquidation modeling, and never live execution estimates."
        ),
    }
