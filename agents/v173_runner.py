"""Phase 11.2 V1.7.3 Frozen Proposals Integration & Offline Verification Harness.

Integrates the three existing V1.7.3 frozen manifests:
- Proposal A: 12 position-sizing comparison arms (3 balances x 4 sizing modes)
- Proposal B: 2 protective-stop comparison arms (legacy parent vs. +2.5x ATR stop)
- Proposal C: 7 protective-exit comparison arms (1R, 1.5R, 2R, 3R, trail, timeout, structure)
Total: 21 proposed arms.

NON-NEGOTIABLE RULES:
- Production historical evaluations remain gated (`status == "awaiting_approval"`,
  `execution_enabled == False`) until separately approved by the operator.
- Offline synthetic evaluation verifies complete configuration handling, parity, and scoring
  without touching production archives or unlocking final holdouts.
- Higher training return alone NEVER promotes a candidate automatically.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.matched import digest
from backtesting.models import BacktestConfig, CostModel, RiskConfig
from backtesting.simulator import DeterministicBacktester
from engine.paper.account import initial
from engine.paper.protected import PERIOD, Bar, step
from engine.paper.risk import PROTECTED, Contract, Policy
from engine.storage import ResearchStorage


def load_v173_proposals(storage: ResearchStorage) -> list[dict[str, Any]]:
    """Verify SHA-256 integrity and safety gates on all locally sealed V1.7.3 manifests."""
    folder = storage.root / "experiments" / "training_plans" / "proposals" / "v173"
    if not folder.is_dir():
        return []
    verified: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if path.stem != sha:
            continue
        plan = json.loads(raw.decode("utf-8"))
        if (
            plan.get("version") != "1.7.3"
            or plan.get("scope") != "training_only"
            or plan.get("execution_enabled") is not False
            or plan.get("holdout_runs") != 0
            or plan.get("validation_runs") != 0
            or plan.get("promotion") is not False
        ):
            continue
        verified.append(
            {
                "manifest_sha256": sha,
                "experiment": plan["experiment"],
                "arm_count": len(plan["arms"]),
                "evaluations": plan["evaluations"],
                "status": plan["status"],
                "execution_enabled": plan["execution_enabled"],
                "scope": plan["scope"],
                "hypothesis": plan["hypothesis"],
                "selection": plan["selection"],
                "arms": [
                    {
                        "name": a["name"],
                        "engine": a["engine"],
                        "mutation": a["mutation"],
                        "fingerprint": a["fingerprint"],
                    }
                    for a in plan["arms"]
                ],
                "raw_plan": plan,
            }
        )
    verified.sort(key=lambda item: item["experiment"])
    return verified


def evaluate_protected_arm_on_synthetic_bars(arm_config: dict[str, Any], bars: list[Bar]) -> dict[str, Any]:
    """Run one protected-v2 proposal arm deterministically on synthetic completed M15 bars."""
    policy = Policy(**arm_config["policy"])
    spec = Contract(**arm_config["spec"])
    if not bars:
        raise ValueError("Synthetic bars cannot be empty.")
    state = initial(f"synth-{digest(arm_config)[:10]}", policy, spec, bars[0].ms, "replay")
    closed_trades: list[dict[str, Any]] = []
    for idx, bar in enumerate(bars):
        closed = step(
            state,
            policy,
            spec,
            bar,
            received=bar.ms + PERIOD,
            final=(idx == len(bars) - 1),
        )
        closed_trades.extend(closed)
    net = round(state["equity"] - policy.balance, 2)
    costs = round(state["costs"], 2)
    return {
        "engine": PROTECTED,
        "initial_balance": policy.balance,
        "final_equity": round(state["equity"], 2),
        "net": net,
        "return_pct": round((net / policy.balance) * 100.0, 4),
        "drawdown_pct": round(state["max_dd"], 4),
        "trades": len(closed_trades),
        "costs": costs,
        "stressed_net": round(net - 0.5 * costs, 2),
        "halt": state["halt"],
        "rejections": state["rejected"],
        "promotion": False,
    }


def evaluate_legacy_stop_arm_on_synthetic_df(arm_config: dict[str, Any], df: Any) -> dict[str, Any]:
    """Run one Proposal B legacy-fixed arm on synthetic OHLCV DataFrame without altering legacy semantics."""
    rc_dict = dict(arm_config["risk_config"])
    if "initial_equity" not in rc_dict and "initial_equity" in arm_config:
        rc_dict["initial_equity"] = float(arm_config["initial_equity"])
    risk_cfg = RiskConfig(**rc_dict)
    cfg = BacktestConfig(
        symbol=arm_config["symbol"],
        timeframe=arm_config["timeframe"],
        strategy_name=arm_config["strategy_name"],
        strategy_params=arm_config["strategy_params"],
        cost_model=CostModel(**arm_config["cost_model"]),
        risk_config=risk_cfg,
    )
    res = DeterministicBacktester().run(df, cfg)
    m = res.metrics
    total_costs = round(m.total_commission_usd + m.total_spread_cost_usd + m.total_slippage_cost_usd, 2)
    return {
        "engine": "legacy_fixed",
        "initial_balance": risk_cfg.initial_equity,
        "final_equity": round(m.final_equity, 2),
        "net": round(m.net_profit, 2),
        "return_pct": round(m.total_return_pct, 4),
        "drawdown_pct": round(m.max_drawdown_pct, 4),
        "trades": m.trade_count,
        "costs": total_costs,
        "stressed_net": round(m.net_profit - 0.5 * total_costs, 2),
        "promotion": False,
    }


def summarize_v173_proposals_status(storage: ResearchStorage) -> dict[str, Any]:
    """Safe read-only status summary for Dashboard and CLI."""
    proposals = load_v173_proposals(storage)
    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_manifests": len(proposals),
        "total_proposed_arms": sum(p["arm_count"] for p in proposals),
        "production_execution_enabled": False,
        "all_awaiting_approval": all(p["status"] == "awaiting_approval" for p in proposals) if proposals else False,
        "proposals": [
            {k: v for k, v in p.items() if k != "raw_plan"}
            for p in proposals
        ],
    }
