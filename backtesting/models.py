"""Typed domain models for deterministic backtesting configurations and outputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class CostModel:
    spread_mode: Literal["bar_spread", "fixed_points"] = "bar_spread"
    fixed_spread_points: float | None = None
    slippage_points: float = 2.0
    commission_per_lot_round_turn: float = 7.0
    spread_multiplier: float = 1.0
    slippage_multiplier: float = 1.0

    def validate(self) -> None:
        if self.spread_mode not in ("bar_spread", "fixed_points"):
            raise ValueError(f"Unsupported spread_mode [{self.spread_mode}].")
        if self.spread_mode == "fixed_points" and (self.fixed_spread_points is None or self.fixed_spread_points < 0):
            raise ValueError("fixed_spread_points must be >= 0 when spread_mode == 'fixed_points'.")
        if self.slippage_points < 0:
            raise ValueError("slippage_points must be >= 0.")
        if self.commission_per_lot_round_turn < 0:
            raise ValueError("commission_per_lot_round_turn must be >= 0.")
        if self.spread_multiplier < 0:
            raise ValueError("spread_multiplier must be >= 0.")
        if self.slippage_multiplier < 0:
            raise ValueError("slippage_multiplier must be >= 0.")


@dataclass(frozen=True)
class RiskConfig:
    initial_equity: float = 10000.0
    sizing_mode: Literal["fixed_lots", "risk_fraction"] = "fixed_lots"
    fixed_lots: float = 0.10
    max_risk_per_trade_pct: float = 1.0
    stop_loss_atr_mult: float | None = None
    take_profit_atr_mult: float | None = None
    max_drawdown_halt_pct: float | None = 30.0
    max_position_lots: float = 1.0
    atr_period: int = 14
    same_bar_ambiguity_policy: Literal["conservative_stop_first"] = "conservative_stop_first"

    def validate(self) -> None:
        if self.initial_equity <= 0:
            raise ValueError("initial_equity must be > 0.")
        if self.fixed_lots <= 0:
            raise ValueError("fixed_lots must be > 0.")
        if self.max_position_lots <= 0:
            raise ValueError("max_position_lots must be > 0.")
        if self.max_risk_per_trade_pct <= 0 or self.max_risk_per_trade_pct > 100:
            raise ValueError("max_risk_per_trade_pct must be in (0, 100].")
        if self.atr_period < 2:
            raise ValueError("atr_period must be >= 2.")
        if self.same_bar_ambiguity_policy != "conservative_stop_first":
            raise ValueError("Only 'conservative_stop_first' same-bar ambiguity policy is permitted.")
        if self.stop_loss_atr_mult is not None and self.stop_loss_atr_mult <= 0:
            raise ValueError("stop_loss_atr_mult must be > 0.")
        if self.take_profit_atr_mult is not None and self.take_profit_atr_mult <= 0:
            raise ValueError("take_profit_atr_mult must be > 0.")
        if self.max_drawdown_halt_pct is not None and not (0 < self.max_drawdown_halt_pct <= 100):
            raise ValueError("max_drawdown_halt_pct must be in (0, 100].")


@dataclass(frozen=True)
class BacktestConfig:
    symbol: str
    timeframe: str
    strategy_name: str
    strategy_params: dict[str, Any] = field(default_factory=dict)
    cost_model: CostModel = field(default_factory=CostModel)
    risk_config: RiskConfig = field(default_factory=RiskConfig)
    random_seed: int = 42
    execution_model: Literal["next_bar_open"] = "next_bar_open"
    split_label: str = "full"

    def validate(self) -> None:
        if not self.symbol.strip():
            raise ValueError("symbol is required.")
        if not self.timeframe.strip():
            raise ValueError("timeframe is required.")
        if not self.strategy_name.strip():
            raise ValueError("strategy_name is required.")
        if self.random_seed < 0:
            raise ValueError("random_seed must be >= 0.")
        if self.execution_model != "next_bar_open":
            raise ValueError("Only next_bar_open execution model is supported in V1 to prevent look-ahead bias.")
        self.cost_model.validate()
        self.risk_config.validate()


@dataclass
class TradeRecord:
    trade_id: int
    symbol: str
    direction: Literal["long", "short"]
    lots: float
    signal_time_utc: str
    entry_time_utc: str
    exit_time_utc: str
    entry_price: float
    exit_price: float
    spread_cost_usd: float
    slippage_cost_usd: float
    commission_usd: float
    gross_pnl_usd: float
    net_pnl_usd: float
    exit_reason: str
    bars_held: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EquityPoint:
    timestamp_utc: str
    balance: float
    equity: float
    unrealized_pnl: float
    drawdown_pct: float
    position_direction: Literal["flat", "long", "short"]
    position_lots: float
    bar_close: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PerformanceMetrics:
    initial_equity: float
    final_equity: float
    net_profit: float
    total_return_pct: float
    trade_count: int
    winning_trades: int
    losing_trades: int
    flat_trades: int
    win_rate_pct: float | None
    profit_factor: float | None
    max_drawdown_pct: float
    max_drawdown_usd: float
    expectancy_usd: float | None
    avg_win_usd: float | None
    avg_loss_usd: float | None
    sharpe_ratio: float | None
    sortino_ratio: float | None
    total_commission_usd: float
    total_spread_cost_usd: float
    total_slippage_cost_usd: float
    exposure_pct: float
    bars_processed: int
    peak_notional_usd: float = 0.0
    peak_leverage_ratio: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestResult:
    engine_version: str
    research_only: bool
    split_label: str
    symbol: str
    timeframe: str
    strategy_name: str
    strategy_version: str
    strategy_params: dict[str, Any]
    random_seed: int
    execution_model: str
    period_start_utc: str
    period_end_utc: str
    cost_assumptions: dict[str, Any]
    risk_config: dict[str, Any]
    metrics: PerformanceMetrics
    trades: list[TradeRecord]
    equity_curve: list[EquityPoint]
    risk_halted: bool
    disclaimer: str = (
        "Historical backtest simulation only. Past simulated performance does not guarantee future results."
    )

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "engine_version": self.engine_version,
            "research_only": self.research_only,
            "split_label": self.split_label,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "strategy_name": self.strategy_name,
            "strategy_version": self.strategy_version,
            "strategy_params": self.strategy_params,
            "random_seed": self.random_seed,
            "execution_model": self.execution_model,
            "period_start_utc": self.period_start_utc,
            "period_end_utc": self.period_end_utc,
            "cost_assumptions": self.cost_assumptions,
            "risk_config": self.risk_config,
            "metrics": self.metrics.to_dict(),
            "trade_count": len(self.trades),
            "risk_halted": self.risk_halted,
            "disclaimer": self.disclaimer,
        }
