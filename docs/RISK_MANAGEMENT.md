# CONFLUENCE AI V1.8 — Production-Quality Deterministic Risk Management

**Module:** `engine/execution/risk_gate.py` (extending `engine/paper/risk.py`)

---

## 1. Core Design Principle

All position sizing, risk budgets, margin verification, protective stops, and circuit breakers execute **100% deterministically in Python**. AI agents (including the Risk Analyst agent) may critique proposed trades and warn of exposure risks, but **no LLM can override deterministic risk limits or calculate authoritative order volume**.

The default outcome of any stale, ambiguous, unverified, or unsafe state is `NO_TRADE`.

---

## 2. Experimental Demo Risk Defaults (Phase 5.1)

| Parameter | Default / Cap | Notes |
|---|---|---|
| Risk per position | `0.50%` (recommended `0.25%–0.50%`) | `0%` disables new entries |
| Ordinary per-position hard cap | `1.00%` | Values `> 1%` (up to `5%`) restricted to isolated historical stress tests ONLY |
| Aggregate planned open risk | `1.00%` | Sum of open AI positions' modeled risk |
| Daily loss circuit breaker | `2.00%` | Relative to verified UTC daily anchor equity |
| Weekly loss circuit breaker | `4.00%` | Relative to ISO week anchor equity |
| Peak-to-current session drawdown | `5.00%` | Halts session on breach |
| Consecutive loss circuit breaker | `3` losses | Halts further entries |
| Max concurrent AI positions | `1` | Initial demo testing default |
| Equity allocation cap | Operator-defined USD cap | Effective risk base = `min(broker_equity, allocated_strategy_budget)` |

*Disclaimer: These limits are experimental engineering controls, not a guarantee of account safety or profitability.*

---

## 3. Dynamic Position Sizing Pipeline

1. **Allocation Capping:** `effective_capital = min(broker_equity, allocated_strategy_budget)` so a `$1,000,000` demo balance never auto-scales exposure beyond operator intent.
2. **Budget Bounding:** `authorized_budget = min(effective_capital * risk_pct, remaining_aggregate_risk, daily_headroom, weekly_headroom, peak_dd_headroom)`.
3. **Broker-Specific Loss Per Lot:** Uses live broker `contract_size`, `tick_size`, `tick_value`, `profit_to_account_fx`, `spread`, 2-way `slippage_points`, `commission_per_lot_round_turn`, and `other_cost_per_lot`. Never hardcodes one broker's XAUUSD specs across all brokers.
4. **Strict Volume-Step Flooring:** Floors affordable lots to exact `volume_step` multiples using high-precision `Decimal` arithmetic. **NEVER rounds up to `volume_min`.** If `volume_min * loss_per_lot > authorized_budget`, returns `NO_TRADE_INSUFFICIENT_RISK_BUDGET`.
5. **Margin & Free-Margin Buffer Check:** Verifies estimated margin against broker `free_margin * (1 - buffer_ratio)`.
6. **Mandatory Protective Stop:** Rejects any entry without `stop_loss > 0` or violating broker `stops_level` / `freeze_level` + spread + slippage clearance.
7. **Breakeven Accounting:** Separately computes `entry_breakeven_price` vs. `cost_adjusted_breakeven_price` (accounting for commission + exit slippage).

---

## 4. Prohibited Risk Behaviors

Explicitly rejected in `PROHIBITED_RISK_BEHAVIORS`:

- Martingale sizing
- Loss-recovery doubling
- Unlimited grid averaging
- Automatic leverage increases
- Automatic risk escalation after losing trades
- Removing protective stops to avoid realizing a loss
- Unbounded position accumulation
- AI-directed overrides of deterministic risk limits

**Important Realized-Loss Caveat:** A stop-loss is a protective instruction, NOT a guaranteed maximum realized loss. Market gaps, liquidity thinning, slippage, and broker execution delays may cause realized losses to exceed planned risk.
