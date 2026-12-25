"""Abstract base class for strictly causal CONFLUENCE AI research strategies."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import pandas as pd


class StrategyBase(ABC):
    """Base interface for transparent, deterministic historical research strategies.

    Strategies MUST be strictly causal: signal at index t may only depend on rows [0..t].
    Target signal convention:
        +1 -> desire long position (executed at bar t+1 open)
        -1 -> desire short position (executed at bar t+1 open)
         0 -> desire flat (no open position)
    """

    name: str = "base"
    version: str = "1.0.0"
    description: str = ""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self.params: dict[str, Any] = dict(params or {})
        self.validate_params()

    def validate_params(self) -> None:
        """Validate parameter ranges and types."""

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        """Return an integer Series of target positions in {-1, 0, +1} aligned with df.index."""
