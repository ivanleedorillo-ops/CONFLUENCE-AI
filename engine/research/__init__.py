"""CONFLUENCE AI V2.0.0-rc3 Versioned Quantitative Research Engine (`research-v3`).

Preserves all legacy `ma20-60-protected-v2` and `legacy_fixed` semantics intact in
`engine/paper/` and `backtesting/`, while introducing explicitly versioned research
modules addressing Operation 05 root causes:
  - Phase B: Explicit 4-component risk accounting (`risk_accounting.py`)
  - Phase C: 8-state simulated-time cooldown & halt lifecycle (`lifecycle.py`)
  - Phase D: 6-class market session & gap intelligence (`market_sessions.py`)
  - Phase E: Pre-registration position-sizing feasibility (`feasibility.py`)
  - Phase F: Unified research replay & shadow parity (`replay_v3.py`, `parity.py`)
  - Phase M: Analytical vs. execution-aware cost stress (`cost_stress.py`)

Strictly historical/simulation research only — zero broker order authority, zero
access to MT5 bridge secrets, grants, or IPC commands.
"""

from __future__ import annotations

RESEARCH_POLICY_VERSION_V3 = "research-v3"
LEGACY_PROTECTED_POLICY_VERSION = "ma20-60-protected-v2"

__all__ = [
    "RESEARCH_POLICY_VERSION_V3",
    "LEGACY_PROTECTED_POLICY_VERSION",
]
