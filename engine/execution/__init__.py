"""Isolated V1.8 MT5 Demo Execution & Adaptive Trading Laboratory package.

NON-NEGOTIABLE SAFETY BOUNDARIES:
- `MT5ReadOnlyAdapter` remains strictly read-only and untouched.
- Real-money broker execution is permanently prohibited in V1.8 (`REAL_ACCOUNT_READ_ONLY` only).
- Native demo execution requires an explicit, account-bound, terminal-bound, strategy-bound,
  risk-bound, time-limited `DemoSessionGrant` AND verified clock/market-data integrity.
- LLM agents never receive direct access to broker execution functions.
"""

from engine.execution.modes import (
    ExecutionRecordClass,
    OperatingMode,
    OperatingModeMachine,
    SystemStatusBadge,
)

__all__ = [
    "ExecutionRecordClass",
    "OperatingMode",
    "OperatingModeMachine",
    "SystemStatusBadge",
]
