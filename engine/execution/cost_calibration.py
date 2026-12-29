"""V1.9.5 Section 8.3 Broker Cost Calibration & Execution Fidelity Tracker.

NON-NEGOTIABLE SCIENTIFIC RULES:
- Never generalize a single observed zero-commission demo fill into a universal zero-cost policy.
- Maintain nullable values for unknown costs — never coerce unknown to zero.
- Explicitly distinguish:
  1. Verified actual broker costs (commission, swap, fee)
  2. Observed spread
  3. Realized entry slippage
  4. Realized exit slippage
  5. Conservative estimated cost buffers
  6. Unverified cost assumptions
- Require statistically meaningful observed fill counts (`MIN_SAMPLE_FOR_CALIBRATION = 20`)
  before even surfacing a buffer-recalibration proposal for operator approval.
"""

from __future__ import annotations

from datetime import datetime, timezone
from statistics import fmean
from typing import Any

from engine.execution.journal import TradeJournalEntry, TradeJournalStore
from engine.execution.modes import ExecutionRecordClass


MIN_SAMPLE_FOR_BUFFER_RECALIBRATION = 20


def summarize_broker_cost_calibration(
    entries: list[TradeJournalEntry],
    *,
    conservative_commission_buffer_per_lot: float = 10.0,
    conservative_other_fee_buffer_per_lot: float = 2.0,
    conservative_slippage_buffer_points_each_way: float = 25.0,
    min_sample_size: int = MIN_SAMPLE_FOR_BUFFER_RECALIBRATION,
) -> dict[str, Any]:
    """Build honest execution-fidelity and cost-calibration summary from closed native demo trades."""
    closed_native = [
        e
        for e in entries
        if e.status == "closed"
        and e.after_exit is not None
        and e.record_class is ExecutionRecordClass.NATIVE_DEMO_FILL
    ]
    infra_fills = [e for e in closed_native if e.after_exit and e.after_exit.infrastructure_test_trade]
    strategy_fills = [e for e in closed_native if e.after_exit and not e.after_exit.infrastructure_test_trade]

    commissions: list[float] = []
    swaps: list[float] = []
    fees: list[float] = []
    spreads: list[float] = []
    entry_slips: list[float] = []
    unknown_cost_trade_count = 0

    for e in closed_native:
        ae = e.after_exit
        if ae is None:
            continue
        if ae.commission_available:
            commissions.append(float(ae.commission_cash))
        else:
            unknown_cost_trade_count += 1
        if ae.swap_available:
            swaps.append(float(ae.swap_financing_cash))
        if ae.broker_fee_cash is not None:
            fees.append(float(ae.broker_fee_cash))
        spreads.append(float(ae.spread_cost_cash))
        if e.during_position.slippage_price is not None:
            entry_slips.append(float(e.during_position.slippage_price))

    n_total = len(closed_native)
    sufficient_sample = n_total >= min_sample_size

    return {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_closed_native_demo_fills": n_total,
        "infrastructure_test_fills_count": len(infra_fills),
        "strategy_demo_fills_count": len(strategy_fills),
        "min_sample_required_for_calibration": min_sample_size,
        "sufficient_sample_for_buffer_retirement": sufficient_sample,
        "conservative_buffers_retained": True,
        "buffer_retirement_permitted": False,
        "verified_actual_broker_costs": {
            "observed_commission_mean_usd": round(fmean(commissions), 4) if commissions else None,
            "observed_commission_count": len(commissions),
            "observed_swap_mean_usd": round(fmean(swaps), 4) if swaps else None,
            "observed_swap_count": len(swaps),
            "observed_fee_mean_usd": round(fmean(fees), 4) if fees else None,
            "observed_fee_count": len(fees),
            "unknown_cost_trade_count": unknown_cost_trade_count,
        },
        "observed_execution_friction": {
            "observed_spread_cost_mean_usd": round(fmean(spreads), 4) if spreads else None,
            "observed_entry_slippage_mean_price": round(fmean(entry_slips), 5) if entry_slips else None,
            "observed_exit_slippage_mean_price": None,
        },
        "conservative_estimated_buffers": {
            "commission_per_lot_round_turn_usd": conservative_commission_buffer_per_lot,
            "other_fee_per_lot_round_turn_usd": conservative_other_fee_buffer_per_lot,
            "slippage_points_each_way": conservative_slippage_buffer_points_each_way,
            "classification": "unverified_conservative_buffer_retained",
        },
        "calibration_policy_note": (
            f"Only {n_total} closed native demo fill(s) observed (minimum {min_sample_size} required). "
            "Observed zero commission on a small sample MUST NOT be generalized into a zero-cost policy; "
            "conservative buffers remain active."
            if not sufficient_sample
            else f"{n_total} fills observed; operator may review calibration data (buffers never retired automatically)."
        ),
    }


def load_broker_cost_calibration(journal_store: TradeJournalStore) -> dict[str, Any]:
    return summarize_broker_cost_calibration(journal_store.list_latest_entries())
