import os
from pathlib import Path

import pandas as pd
import pytest
from test_v161_directional_ablation import _make_synthetic_gold_df

from agents import matched as study
from agents.directional_ablation import atr_verdict
from backtesting.validation import run_cost_sensitivity
from engine.storage import ResearchStorage


def test_validation_veto():
    base = dict(
        validation_metrics=dict(
            max_drawdown_pct=4, net_profit_usd=2000, profit_factor=2
        ),
        combined_metrics=dict(calmar_ratio=1, profit_factor=2),
    )
    for key, value in [
        ("net_profit_usd", 1800),
        ("max_drawdown_pct", 5),
        ("profit_factor", 0.9),
    ]:
        test = dict(
            validation_metrics=dict(
                max_drawdown_pct=3, net_profit_usd=2100, profit_factor=2
            ),
            combined_metrics=dict(calmar_ratio=2, profit_factor=2),
        )
        assert atr_verdict(base, test)[0] == "candidate_for_extended_validation"
        test["validation_metrics"][key] = value
        assert atr_verdict(base, test)[0] == "inconclusive"


def test_matched_freeze_and_isolation(tmp_path, monkeypatch):
    s = ResearchStorage(tmp_path)
    d = _make_synthetic_gold_df(1800)
    train, val = d.iloc[:1200], d.iloc[1200:].reset_index(drop=True)
    frozen = dict(memory=[], treatment="memory-empty")
    monkeypatch.setattr(study, "snapshot", lambda *_: (frozen, train, val))
    task = "XAUUSD_H4"
    packet = study.training_packet(train, task)
    vote = dict(
        candidate=0,
        training_net=packet["scores"][0][0],
        evidence=["train:0"],
        hypothesis="MA beats passive long",
    )
    tr = {
        arm: dict(
            arm=arm,
            packet=study.digest(packet),
            tokens=100,
            votes=[dict(vote, role=r) for r in study.ROLES],
        )
        for arm in "BC"
    }
    monkeypatch.setattr(study, "training_packet", lambda *_: packet)
    result = study.compare(s, task, study.digest(frozen), tr)
    assert result["comparison_verdict"] == "inconclusive" and result["paired_usd"] == 0
    assert not result["holdout_evaluated"]
    assert study.compare(s, task, study.digest(frozen), tr) == result
    tr["B"]["votes"][0]["evidence"] = ["memory:secret"]
    with pytest.raises(ValueError, match="Frozen"):
        study.compare(s, task, study.digest(frozen), tr)
    with pytest.raises(ValueError, match="Unsupported"):
        study.select(
            packet,
            tr["B"]["votes"],
            study.GroupTrialTelemetry(study.GROUPS[1], "test", False, False),
        )
    monkeypatch.undo()
    with pytest.raises(ValueError):
        study.snapshot(s, "XAUUSD_H1")


@pytest.mark.skipif(
    not os.getenv("CF_PRIVATE_FIXTURES"),
    reason="local, operator supplied legacy fixtures",
)
def test_legacy_replay():
    storage = ResearchStorage(Path(os.environ["CF_PRIVATE_FIXTURES"]))
    (eur,) = [
        p
        for p in storage.root.glob("market_data/processed/EURUSD_H1_*.parquet")
        if "_v2_" not in p.name
    ]
    engine = study.DeterministicBacktester()
    m = engine.run(pd.read_parquet(eur), study.config("EURUSD_H1", 12)).metrics
    assert (m.net_profit, m.trade_count, m.profit_factor) == (-323.60, 48, 0.579303)
    train, val, _ = study.partitions(storage, "XAUUSD_H1")
    combined = pd.concat([train, val], ignore_index=True)
    m = engine.run(combined, study.config("XAUUSD_H1", 0)).metrics
    assert (m.net_profit, m.trade_count, m.profit_factor, m.max_drawdown_pct) == (
        1541.98,
        406,
        1.185082,
        10.8545,
    )
    for df in [combined, val]:
        rows = run_cost_sensitivity(df, study.config("XAUUSD_H1", 7))
        print(
            [
                (
                    r["cost_multiplier"],
                    r["gross_bid_reference_usd"],
                    r["total_costs_usd"],
                    r["fill_net_usd"],
                )
                for r in rows
            ]
        )
        for row in rows:
            assert row["fill_net_usd"] == pytest.approx(row["net_profit"], abs=0.01)
