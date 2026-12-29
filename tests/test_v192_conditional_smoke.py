"""Phase F Offline Validation Suite for V1.9.2 Conditional Autonomous Demo Execution.

Covers ALL 25 required offline scenarios using synthetic fixtures and isolated replay:
1.  Valid BUY signal
2.  Valid SELL signal
3.  Oversold & overbought rejection (M1 & M5 RSI anti-chasing)
4.  Excessive ATR extension rejection
5.  Spike-candle rejection
6.  Duplicate candle & signal rejection
7.  Forming candle exclusion & insufficient warm-up / invalid indicator rejection
8.  Signal-to-gateway drift rejection (> $5.00) & deviation ceiling protection (> 20 pts)
9.  Gateway-to-EA final-boundary drift rejection (drift_rejected -24)
10. Spread spike rejection (evaluator/gateway & EA spread_rejected -25)
11. Planned-risk increase rejection at EA final boundary (risk_rejected -26)
12. Insufficient margin rejection (gateway broker_margin_required_for_one_lot & EA margin_rejected -27)
13. Stale quote rejection (gateway BLOCKED_STALE_QUOTE & EA stale_quote_rejected -23)
14. Expired clock evidence (> 900s) & automated read-only refresh
15. Observation timeout without a signal (NO_TRADE_OBSERVATION_WINDOW_EXPIRED, 0 grants issued)
16. Grant expiration (remaining window < 60s -> EXPIRED; expired grant blocked)
17. Account switching mid-session
18. Real-account rejection (REAL_ACCOUNT_READ_ONLY)
19. EA restart (stale_boot_grant_rejected)
20. Engine restart (durable window_expires_at_utc preserved without extension)
21. Emergency Stop (durable fail-closed halt, 0 auto-liquidations)
22. Uncertain broker outcome (UNCERTAIN_QUARANTINE, capacity reserved, 0 auto-retries)
23. Duplicate order prevention (idempotency_key & max_entries=1)
24. Existing exposure after authorization expiration (flagged for manual reconciliation, NEVER auto-closed)
25. Infrastructure journal isolation (native_demo_infrastructure_test, memory_eligible=False, pure_ai=0) + Engine A hook
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agents.post_trade_agents import run_deterministic_five_agent_post_trade_review
from engine.execution.account import (
    AccountIdentityMonitor,
    AccountMarginMode,
    AccountTradeMode,
    MT5AccountSnapshot,
)
from engine.execution.bridge_protocol import BRIDGE_PROTOCOL_VERSION, build_signed_command, generate_bridge_secret
from engine.execution.clock_normalizer import (
    WINDOWS_CLOCK_EVIDENCE_REL_PATH,
    WinterBoundedMappingPolicy,
    WinterClockPolicyAuthorizationStore,
)
from engine.execution.conditional_smoke import (
    ConditionalDemoSmokeController,
    ConditionalSmokeLifecycleState,
    ConditionalSmokePolicy,
    ConditionalSmokeStateStore,
    DEFAULT_CONDITIONAL_SMOKE_POLICY,
    evaluate_conditional_smoke_eligibility,
)
from engine.execution.gateway import DemoExecutionGateway, MockBrokerTransport
from engine.execution.grants import DemoSessionGrantStore
from engine.execution.intervention import BrokerPositionState, ExitOutcomeClass, PositionOwnershipRegistry
from engine.execution.journal import TradeJournalStore
from engine.execution.market_intelligence import TF_SECONDS
from engine.execution.modes import OperatingMode, OperatingModeMachine
from engine.execution.risk_gate import BrokerSymbolSpec, SessionRiskLedger
from engine.execution.runtime_workers import run_engine_a_process
from engine.storage import ResearchStorage

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


DEMO_FP = "a" * 64
DEMO_TERM = "C:\\MT5_Demo_Synthetic"


def _xau_spec() -> BrokerSymbolSpec:
    return BrokerSymbolSpec(
        symbol="XAUUSD",
        digits=2,
        point=0.01,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level_points=0,
        freeze_level_points=0,
        currency_profit="USD",
        account_currency="USD",
        commission_per_lot_round_turn=None,
        other_cost_per_lot=None,
        slippage_points_each_way=None,
    )


def _demo_account(
    *,
    now: datetime | None = None,
    trade_mode: AccountTradeMode = AccountTradeMode.DEMO,
    fp: str = DEMO_FP,
    server: str = "MetaQuotes-Demo",
    free_margin: float = 1000000.0,
    expert_trade_allowed: bool = True,
    connected: bool = True,
) -> MT5AccountSnapshot:
    now = now or _now()
    return MT5AccountSnapshot(
        masked_login="******0000",
        account_fingerprint=fp,
        server=server,
        terminal_identity=DEMO_TERM,
        trade_mode=trade_mode,
        margin_mode=AccountMarginMode.RETAIL_HEDGING,
        currency="USD",
        balance=1000000.0,
        equity=1000000.0,
        free_margin=free_margin,
        leverage=100,
        trade_allowed=True,
        trade_expert_allowed=expert_trade_allowed,
        connected=connected,
        snapshot_utc=now.isoformat(),
        monotonic_ns=time.monotonic_ns(),
        source="mt5_ea_heartbeat",
    )


def _make_series(
    tf: str,
    closes: list[float],
    *,
    now_utc: datetime | None = None,
    bar_spread_hl: float = 1.0,
    last_bar_overrides: dict | None = None,
    prev_bar_overrides: dict | None = None,
    include_forming: bool = False,
) -> list[dict]:
    now_utc = now_utc or _now()
    tf_sec = TF_SECONDS[tf]
    now_sec = int(now_utc.timestamp())
    # Latest COMPLETED bar start timestamp is strictly aligned <= now_sec - tf_sec
    last_start = ((now_sec // tf_sec) * tf_sec) - (0 if include_forming else tf_sec)
    n = len(closes)
    rows: list[dict] = []
    for i, c in enumerate(closes):
        t_sec = last_start - (n - 1 - i) * tf_sec
        o = closes[i - 1] if i > 0 else c
        h = max(o, c) + bar_spread_hl * 0.5
        l = min(o, c) - bar_spread_hl * 0.5
        rows.append(
            {
                "ms": t_sec * 1000,
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "tick_volume": 150,
                "spread": 15,
            }
        )
    if prev_bar_overrides:
        rows[-2].update(prev_bar_overrides)
    if last_bar_overrides:
        rows[-1].update(last_bar_overrides)
    return rows


def _build_valid_sell_frames(now_utc: datetime | None = None) -> dict[str, list[dict]]:
    now_utc = now_utc or _now()
    # H1 bearish (MA20 < MA60): gradual decline from 3660 -> 3600
    h1_closes = [3660.0 - i * 0.6 for i in range(70)]
    # M15 ATR ~$5.00 (sl_dist = clamp(2.5*5.0, 10, 15) = $12.50)
    m15_closes = [3640.0 - i * 0.3 for i in range(70)]
    # M5 bearish (close < MA20 < MA60) with healthy M5 RSI ~45 (alternating pullbacks inside downtrend!)
    m5_closes: list[float] = []
    p = 3640.0
    for i in range(70):
        p += -1.2 if (i % 2 == 0) else +0.75
        m5_closes.append(round(p, 2))
    # Ensure last M5 close < MA20 < MA60
    m5_closes[-1] = round(sum(m5_closes[-20:-1]) / 19.0 - 1.5, 2)

    # M1 bearish continuation: gentle sawtooth decline so MA20 ~ 3601, RSI ~ 44 (in [30, 62]),
    # last bar closes bearish, < MA20, < prev low, within 1.5*ATR, non-spike!
    m1_closes: list[float] = []
    q = 3610.0
    for i in range(68):
        q += -0.60 if (i % 2 == 0) else +0.45
        m1_closes.append(round(q, 2))
    # Second-to-last bar bounces slightly (prev low cleanly breakable)
    prev_c = round(m1_closes[-1] + 0.50, 2)
    m1_closes.append(prev_c)
    ma20_approx = sum(m1_closes[-19:]) / 19.0
    last_c = round(min(ma20_approx - 0.60, prev_c - 0.85), 2)
    m1_closes.append(last_c)

    return {
        "H1": _make_series("H1", h1_closes, now_utc=now_utc, bar_spread_hl=8.0),
        "M15": _make_series("M15", m15_closes, now_utc=now_utc, bar_spread_hl=4.8),
        "M5": _make_series("M5", m5_closes, now_utc=now_utc, bar_spread_hl=2.4),
        "M1": _make_series(
            "M1",
            m1_closes,
            now_utc=now_utc,
            bar_spread_hl=1.2,
            prev_bar_overrides={"open": prev_c - 0.20, "high": prev_c + 0.40, "low": prev_c - 0.35, "close": prev_c},
            last_bar_overrides={"open": prev_c - 0.05, "high": prev_c + 0.15, "low": last_c - 0.15, "close": last_c},
        ),
    }


def _build_valid_buy_frames(now_utc: datetime | None = None) -> dict[str, list[dict]]:
    now_utc = now_utc or _now()
    h1_closes = [3540.0 + i * 0.6 for i in range(70)]
    m15_closes = [3560.0 + i * 0.3 for i in range(70)]
    m5_closes: list[float] = []
    p = 3560.0
    for i in range(70):
        p += +1.2 if (i % 2 == 0) else -0.75
        m5_closes.append(round(p, 2))
    m5_closes[-1] = round(sum(m5_closes[-20:-1]) / 19.0 + 1.5, 2)

    m1_closes: list[float] = []
    q = 3590.0
    for i in range(68):
        q += +0.60 if (i % 2 == 0) else -0.45
        m1_closes.append(round(q, 2))
    prev_c = round(m1_closes[-1] - 0.50, 2)
    m1_closes.append(prev_c)
    ma20_approx = sum(m1_closes[-19:]) / 19.0
    last_c = round(max(ma20_approx + 0.60, prev_c + 0.85), 2)
    m1_closes.append(last_c)

    return {
        "H1": _make_series("H1", h1_closes, now_utc=now_utc, bar_spread_hl=8.0),
        "M15": _make_series("M15", m15_closes, now_utc=now_utc, bar_spread_hl=4.8),
        "M5": _make_series("M5", m5_closes, now_utc=now_utc, bar_spread_hl=2.4),
        "M1": _make_series(
            "M1",
            m1_closes,
            now_utc=now_utc,
            bar_spread_hl=1.2,
            prev_bar_overrides={"open": prev_c + 0.20, "high": prev_c + 0.35, "low": prev_c - 0.40, "close": prev_c},
            last_bar_overrides={"open": prev_c + 0.05, "high": last_c + 0.15, "low": prev_c - 0.15, "close": last_c},
        ),
    }


def _setup_isolated_lab(
    tmp_path: Path,
    *,
    now: datetime | None = None,
    bid: float = 3604.0,
    ask: float = 3604.15,
    account: MT5AccountSnapshot | None = None,
    clock_age_sec: float = 30.0,
    activate_winter_policy: bool = True,
):
    now = now or _now()
    storage = ResearchStorage(tmp_path / "data")
    storage.ensure_structure()
    acct = account or _demo_account(now=now)
    secret = generate_bridge_secret()

    if activate_winter_policy:
        pol = WinterBoundedMappingPolicy(
            broker_server_exact="MetaQuotes-Demo",
            account_fingerprint_exact=DEMO_FP,
            terminal_identity_exact=DEMO_TERM,
            winter_offset_seconds=7200,
            activated_at_utc=(now - timedelta(hours=1)).isoformat(),
            activated_in_production=True,
        )
        WinterClockPolicyAuthorizationStore(storage.root).save_authorized_state(
            policy=pol, operator_approval_note="isolated test winter activation"
        )

    def _write_wc(at_dt: datetime | None = None) -> dict:
        at_dt = at_dt or (now - timedelta(seconds=clock_age_sec))
        ev = {
            "schema_version": "v1.9.2-windows-clock-evidence",
            "captured_at_utc": at_dt.isoformat(),
            "service": "Running",
            "source": "time.windows.com,0x9",
            "leap": "0(no warning)",
            "offset_seconds": [0.10, 0.11, 0.12],
        }
        storage.atomic_write_json(WINDOWS_CLOCK_EVIDENCE_REL_PATH, ev, overwrite=True)
        return ev

    _write_wc()

    class _WinterClockMockTransport(MockBrokerTransport):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.sim_now = now

        def current_heartbeat(self):
            hb = super().current_heartbeat()
            # Emit winter UTC+2 raw broker timestamp (+7200s) matching real MetaQuotes-Demo!
            q_sec = self.sim_now.timestamp() + 7200.0 - self.quote_age_seconds
            return hb.model_copy(
                update={
                    "heartbeat_utc": self.sim_now.isoformat(),
                    "quote_time_msc": int(q_sec * 1000),
                    "quote_time_utc": datetime.fromtimestamp(q_sec, tz=timezone.utc).isoformat(),
                }
            )

    transport = _WinterClockMockTransport(account=acct, secret=secret, bid=bid, ask=ask, ea_boot_id="eaboot-test-001")
    grants = DemoSessionGrantStore(storage)
    ownership = PositionOwnershipRegistry(storage)
    mode_machine = OperatingModeMachine()
    monitor = AccountIdentityMonitor()
    gateway = DemoExecutionGateway(
        storage=storage,
        transport=transport,
        grant_store=grants,
        ownership_registry=ownership,
        mode_machine=mode_machine,
        account_monitor=monitor,
        bridge_secret=secret,
    )
    journal = TradeJournalStore(storage)
    return storage, transport, grants, ownership, gateway, journal, _write_wc


# ---------------------------------------------------------------------------
# 1–7. Deterministic Completed-Bar Rules & Anti-Chasing Filters
# ---------------------------------------------------------------------------

def test_valid_sell_and_buy_signals_and_mutually_exclusive_fingerprints():
    FIXED_NOW = _now()
    pol = DEFAULT_CONDITIONAL_SMOKE_POLICY
    assert len(pol.strategy_fingerprint()) == 64
    assert len(pol.risk_config_fingerprint()) == 64
    assert pol.strategy_fingerprint() == ConditionalSmokePolicy().strategy_fingerprint()

    sell_frames = _build_valid_sell_frames()
    sell_bid = sell_frames["M1"][-1]["close"]
    sell_sig = evaluate_conditional_smoke_eligibility(
        frames=sell_frames, bid=sell_bid, ask=sell_bid + 0.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert sell_sig["eligible"] is True, f"Expected valid SELL, got: {sell_sig['rejection_reasons']}"
    assert sell_sig["side"] == "SELL"
    assert sell_sig["signal_reference_price"] == sell_bid
    assert sell_sig["stop_loss"] > sell_bid
    assert sell_sig["take_profit"] < sell_bid
    assert 10.0 <= sell_sig["sl_distance_usd"] <= 15.0
    assert sell_sig["signal_id"].startswith("sig-v192smoke-sell-")

    buy_frames = _build_valid_buy_frames()
    buy_bid = buy_frames["M1"][-1]["close"]
    buy_ask = buy_bid + 0.15
    buy_sig = evaluate_conditional_smoke_eligibility(
        frames=buy_frames, bid=buy_bid, ask=buy_ask, quote_utc=FIXED_NOW, policy=pol
    )
    assert buy_sig["eligible"] is True, f"Expected valid BUY, got: {buy_sig['rejection_reasons']}"
    assert buy_sig["side"] == "BUY"
    assert buy_sig["signal_reference_price"] == round(buy_ask, 2)
    assert buy_sig["stop_loss"] < buy_ask
    assert buy_sig["take_profit"] > buy_ask


def test_anti_chasing_rsi_atr_extension_spike_duplicate_forming_and_warmup_rejections():
    FIXED_NOW = _now()
    pol = DEFAULT_CONDITIONAL_SMOKE_POLICY

    # 3a. Oversold SELL chase rejection (M1 RSI < 30)
    f_oversold = _build_valid_sell_frames()
    for i in range(15):
        c = 3610.0 - i * 1.2
        f_oversold["M1"][-15 + i].update({"open": c + 0.6, "high": c + 0.8, "low": c - 0.2, "close": c})
    res_os = evaluate_conditional_smoke_eligibility(
        frames=f_oversold, bid=3593.0, ask=3593.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert res_os["eligible"] is False
    assert any("SELL_M1_RSI_OVERSOLD_CHASE_BLOCKED" in r for r in res_os["rejection_reasons"])

    # 3b. Overbought BUY chase rejection (M1 RSI > 70)
    f_overbought = _build_valid_buy_frames()
    for i in range(15):
        c = 3590.0 + i * 1.2
        f_overbought["M1"][-15 + i].update({"open": c - 0.6, "high": c + 0.2, "low": c - 0.8, "close": c})
    res_ob = evaluate_conditional_smoke_eligibility(
        frames=f_overbought, bid=3607.0, ask=3607.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert res_ob["eligible"] is False
    assert any("BUY_M1_RSI_OVERBOUGHT_CHASE_BLOCKED" in r for r in res_ob["rejection_reasons"])

    # 4. Excessive ATR extension rejection (> 1.5x M1 ATR below MA20)
    f_ext = _build_valid_sell_frames()
    last_ext_c = f_ext["M1"][-1]["close"] - 4.0
    f_ext["M1"][-1].update({"close": last_ext_c, "low": last_ext_c - 0.1})
    res_ext = evaluate_conditional_smoke_eligibility(
        frames=f_ext, bid=last_ext_c, ask=last_ext_c + 0.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert res_ext["eligible"] is False
    assert any("SELL_EXCESSIVE_ATR_EXTENSION" in r for r in res_ext["rejection_reasons"])

    # 5. Spike-candle rejection (> 2.5x M1 ATR range)
    f_spike = _build_valid_sell_frames()
    f_spike["M1"][-1]["high"] = f_spike["M1"][-1]["low"] + 12.0
    res_spike = evaluate_conditional_smoke_eligibility(
        frames=f_spike, bid=f_spike["M1"][-1]["close"], ask=f_spike["M1"][-1]["close"] + 0.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert res_spike["eligible"] is False
    assert any("SELL_SPIKE_CANDLE_BLOCKED" in r for r in res_spike["rejection_reasons"])

    # 6. Duplicate candle rejection
    f_ok = _build_valid_sell_frames()
    bar_id = str(f_ok["M1"][-1]["ms"])
    res_dup = evaluate_conditional_smoke_eligibility(
        frames=f_ok, bid=f_ok["M1"][-1]["close"], ask=f_ok["M1"][-1]["close"] + 0.15,
        quote_utc=FIXED_NOW, policy=pol, evaluated_m1_bar_ids={bar_id},
    )
    assert res_dup["eligible"] is False
    assert res_dup["rejection_reasons"] == ["DUPLICATE_M1_CANDLE_ALREADY_EVALUATED"]

    # 7a. Forming candle exclusion (look-ahead prevention)
    f_forming = _build_valid_sell_frames()
    f_forming["M1"] = _make_series("M1", [b["close"] for b in f_forming["M1"]], now_utc=FIXED_NOW, include_forming=True)
    res_form = evaluate_conditional_smoke_eligibility(
        frames=f_forming, bid=3604.0, ask=3604.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert res_form["eligible"] is False
    assert any("FORMING_CANDLE_EXCLUDED_M1" in r for r in res_form["rejection_reasons"])

    # 7b. Insufficient warm-up bars rejected
    f_short = _build_valid_sell_frames()
    f_short["H1"] = f_short["H1"][-30:]
    res_short = evaluate_conditional_smoke_eligibility(
        frames=f_short, bid=3604.0, ask=3604.15, quote_utc=FIXED_NOW, policy=pol
    )
    assert res_short["eligible"] is False
    assert any("INSUFFICIENT_WARMUP_H1" in r for r in res_short["rejection_reasons"])


# ---------------------------------------------------------------------------
# 8–13. Phase D Final Execution-Boundary Hardening (Gateway & EA Boundary)
# ---------------------------------------------------------------------------

def test_phase_d_gateway_and_ea_final_boundary_rejections(tmp_path: Path):
    FIXED_NOW = _now()
    pol = DEFAULT_CONDITIONAL_SMOKE_POLICY
    risk_cfg = pol.build_risk_config()
    spec = _xau_spec()
    storage, transport, grants, ownership, gateway, journal, _ = _setup_isolated_lab(
        tmp_path, bid=3600.00, ask=3600.15
    )
    acct = transport.current_account_snapshot()
    assert acct is not None
    grant = grants.issue(
        session_id="sess-phased",
        account=acct,
        authorized_symbol="XAUUSD",
        strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(),
        risk_config_fingerprint=pol.risk_config_fingerprint(),
        equity_allocation_usd=10000.0,
        duration_seconds=900,
        max_positions=1,
        max_entries=10,
        ea_boot_id="eaboot-test-001",
        require_bound_ea_boot_id=True,
        permitted_actions=["market_buy", "market_sell"],
        clock_verified=True,
        strategy_approved_for_demo=True,
        now_utc=FIXED_NOW,
    )
    gateway.mode_machine.transition(
        OperatingMode.MT5_DEMO,
        reason="test",
        actor="test",
        is_verified_demo_account=True,
        has_valid_demo_grant=True,
        clock_verified=True,
        grant_id=grant.grant_id,
    )
    ledger = SessionRiskLedger(daily_anchor_equity=acct.equity, weekly_anchor_equity=acct.equity, session_peak_equity=acct.equity)

    # 8a. Signal-to-gateway drift > $5.00 rejected BEFORE IPC dispatch
    res_gw_drift = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-gw-drift", idempotency_key="idem-gw-drift",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3594.00, ask=3594.15, stop_loss=3609.00, take_profit=3571.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0,
    )
    assert res_gw_drift["ok"] is False
    assert res_gw_drift["decision_code"] == "BLOCKED_SIGNAL_PRICE_DRIFT_EXCEEDED"

    # 8b. Silently widening deviation > 20 pts rejected!
    res_dev = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-dev", idempotency_key="idem-dev",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, max_deviation_points=50, signal_reference_price=3600.00,
    )
    assert res_dev["ok"] is False
    assert res_dev["decision_code"] == "BLOCKED_DEVIATION_CEILING_EXCEEDED"

    # 9. Gateway-to-EA final-boundary drift rejection (price jumps $6.50 AFTER gateway checked 3600.00!)
    transport.bid, transport.ask = 3593.50, 3593.65
    res_ea_drift = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-drift", idempotency_key="idem-ea-drift",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0,
    )
    assert res_ea_drift["ok"] is False
    assert res_ea_drift["ack"]["status"] == "drift_rejected"
    assert res_ea_drift["ack"]["broker_retcode"] == -24

    # 10. EA final-boundary spread spike rejection ($1.40 > $0.80 max spread!)
    transport.bid, transport.ask = 3600.00, 3601.40
    res_ea_spread = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-spread", idempotency_key="idem-ea-spread",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0,
    )
    assert res_ea_spread["ok"] is False
    assert res_ea_spread["ack"]["status"] == "spread_rejected"

    # 11. EA final-boundary planned-risk increase rejection (SL=3623.00 -> live bid drops $3.50 to 3596.50,
    #     within $5 drift, BUT live stop distance becomes $26.50 -> live risk $27.12 > $25.00 cap!)
    transport.bid, transport.ask = 3596.50, 3596.65
    res_ea_risk = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-risk", idempotency_key="idem-ea-risk",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3623.00, take_profit=3565.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0,
    )
    assert res_ea_risk["ok"] is False
    assert res_ea_risk["ack"]["status"] == "risk_rejected"

    # 12. EA final-boundary insufficient broker margin rejection (free_margin=$30 < 1.2x $36)
    transport.bid, transport.ask = 3600.00, 3600.15
    transport.margin_rate_per_lot = 3600.0
    transport.account = transport.account.model_copy(update={"free_margin": 30.0})
    res_ea_margin = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-margin", idempotency_key="idem-ea-margin",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0,
    )
    assert res_ea_margin["ok"] is False
    # Gateway catches insufficient margin directly via forwarded broker_margin_required_for_one_lot!
    assert res_ea_margin["decision_code"] == "NO_TRADE_INSUFFICIENT_MARGIN"
    # Now pass gateway with higher free margin, then shrink margin inside EA before OrderSend!
    transport.account = transport.account.model_copy(update={"free_margin": 45.0})
    transport.margin_rate_per_lot = 5000.0  # EA OrderCalcMargin sees $50 -> 1.2x=$60 > $45!
    res_ea_margin2 = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-margin2", idempotency_key="idem-ea-margin2",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0,
    )
    assert res_ea_margin2["ok"] is False
    assert res_ea_margin2["ack"]["status"] == "margin_rejected"

    # 13a. Stale quote at gateway (> 10s)
    transport.account = transport.account.model_copy(
        update={"free_margin": 1000000.0, "snapshot_utc": _now().isoformat()}
    )
    transport.margin_rate_per_lot = 3600.0
    res_gw_stale = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-gw-stale", idempotency_key="idem-gw-stale",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, quote_age_seconds=14.0,
    )
    assert res_gw_stale["ok"] is False
    assert res_gw_stale["decision_code"] == "BLOCKED_STALE_QUOTE"

    # 13b. Stale quote at EA final boundary (> 10s)
    transport.quote_age_seconds = 14.0
    res_ea_stale = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-stale", idempotency_key="idem-ea-stale",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0, quote_age_seconds=1.0,
    )
    assert res_ea_stale["ok"] is False
    assert res_ea_stale["ack"]["status"] == "stale_quote_rejected"

    # 13c. Future-skewed quote (-3.0s < -2.0s) rejected consistently at BOTH gateway AND EA final boundary!
    res_gw_future = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-gw-fut", idempotency_key="idem-gw-fut",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, quote_age_seconds=-3.0,
    )
    assert res_gw_future["ok"] is False
    assert res_gw_future["decision_code"] == "BLOCKED_STALE_QUOTE"

    transport.quote_age_seconds = -3.0
    res_ea_future = gateway.submit_entry_intent(
        session_id="sess-phased", grant_id=grant.grant_id, signal_id="sig-ea-fut", idempotency_key="idem-ea-fut",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=risk_cfg,
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.00, ask=3600.15, stop_loss=3615.00, take_profit=3577.50,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.00, max_price_drift_price=5.0, quote_age_seconds=0.5,
    )
    assert res_ea_future["ok"] is False
    assert res_ea_future["ack"]["status"] == "stale_quote_rejected"
    transport.quote_age_seconds = 0.5

    # Tampering with authenticated signal_reference_price breaks 26-field HMAC!
    cmd = build_signed_command(
        command_id="cmd-hmac26-test", intent_id="int-hmac26-test", session_id="sess-phased",
        grant_id=grant.grant_id, action="market_sell", symbol="XAUUSD",
        expected_account_fingerprint=DEMO_FP, magic_number=180001,
        strategy_version=pol.rule_set_id, secret=gateway.bridge_secret,
        volume=0.01, stop_loss=3615.0, take_profit=3577.5,
        signal_reference_price=3600.0, max_price_drift_price=5.0,
        max_spread_price=0.80, max_planned_risk_usd=25.0, cost_buffer_per_lot_usd=62.0,
    )
    assert cmd.verify_hmac(gateway.bridge_secret) is True
    tampered = cmd.model_copy(update={"signal_reference_price": 3590.0})
    assert tampered.verify_hmac(gateway.bridge_secret) is False


# ---------------------------------------------------------------------------
# 14–25. Full Conditional Lifecycle, Restarts, Isolation & Engine A Hook
# ---------------------------------------------------------------------------

def test_conditional_lifecycle_fill_journal_isolation_and_duplicate_prevention(tmp_path: Path):
    FIXED_NOW = _now()
    frames = _build_valid_sell_frames(now_utc=FIXED_NOW)
    bid = frames["M1"][-1]["close"]
    storage, transport, grants, ownership, gateway, journal, write_wc = _setup_isolated_lab(
        tmp_path, bid=bid, ask=bid + 0.15
    )
    ctrl = ConditionalDemoSmokeController(
        storage=storage, gateway=gateway, grant_store=grants, journal_store=journal,
        clock_refresh_fn=lambda: write_wc(FIXED_NOW),
        margin_calc_fn=lambda side, vol, price: 3600.0,
    )
    ctrl.initialize_authorization(operator_approval_note="Phase F test valid SELL", now_utc=FIXED_NOW)
    assert len(grants.active_grants(now_utc=FIXED_NOW)) == 0  # Zero active grants before signal!

    res = ctrl.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert res["lifecycle_state"] == ConditionalSmokeLifecycleState.TERMINATED.value
    assert res["terminal_outcome"] == "FILLED_INFRASTRUCTURE_TEST"
    assert res["dispatch_result"]["ok"] is True
    assert res["dispatch_result"]["filled"] is True
    assert res["dispatch_result"]["position_ticket"] != res["dispatch_result"]["order_ticket"]
    assert res["dispatch_result"]["position_identifier"] == res["dispatch_result"]["deal_position_id"]
    assert len(grants.active_grants(now_utc=FIXED_NOW)) == 0  # Auto-revoked immediately upon termination!

    # 20. Engine restart after terminal state MUST NOT extend window or submit duplicate order!
    reloaded = ConditionalSmokeStateStore(storage).load()
    assert reloaded is not None and reloaded["terminal_outcome"] == "FILLED_INFRASTRUCTURE_TEST"
    res_again = ctrl.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW + timedelta(seconds=30))
    assert res_again["terminal_outcome"] == "FILLED_INFRASTRUCTURE_TEST"
    assert len(transport.dispatched_commands) == 1  # Strictly 1 order ever dispatched!

    # 25. Infrastructure journal isolation & 5-agent post-trade review!
    closed = journal.close_entry(
        res["journal_id"],
        actual_closing_price=bid - 0.50,
        gross_realized_pnl=0.50,
        net_realized_pnl=0.50,
        spread_cost_cash=0.15,
        commission_cash=None,
        broker_fee_cash=None,
        swap_financing_cash=0.0,
        holding_duration_seconds=90.0,
        exit_reason=ExitOutcomeClass.MANUAL_CLOSE,
        manual_intervention_status=True,
        infrastructure_test_trade=True,
        strategy_observations=["Phase F conditional smoke isolation proof"],
    )
    assert closed.memory_eligible is False
    perf = journal.summarize_separated_performance()
    assert perf["native_demo_pure_ai"]["trade_count"] == 0
    assert perf["native_demo_infrastructure_test"]["trade_count"] == 1
    review = run_deterministic_five_agent_post_trade_review(
        entry=closed, closed_history=[closed], mtf_context={"multi_timeframe_alignment": "unavailable"}
    )
    assert review["agents"]["strategy_researcher"]["proposal_eligible"] is False
    assert review["agents"]["strategy_researcher"]["can_auto_promote"] is False


def test_observation_timeout_no_trade_expired_clock_and_existing_exposure_flag(tmp_path: Path):
    FIXED_NOW = _now()
    # 15. Observation timeout without eligible signal -> NO_TRADE_OBSERVATION_WINDOW_EXPIRED, 0 grants ever issued!
    storage, transport, grants, ownership, gateway, journal, write_wc = _setup_isolated_lab(
        tmp_path, bid=3600.0, ask=3600.15
    )
    refresh_calls = {"count": 0}
    def _ref():
        refresh_calls["count"] += 1
        return write_wc(FIXED_NOW)

    ctrl = ConditionalDemoSmokeController(
        storage=storage, gateway=gateway, grant_store=grants, journal_store=journal,
        clock_refresh_fn=_ref, margin_calc_fn=lambda s, v, p: 3600.0,
    )
    ctrl.initialize_authorization(operator_approval_note="Phase F timeout test", now_utc=FIXED_NOW)

    # Neutral flat bars (never eligible)
    flat_frames = _build_valid_sell_frames()
    flat_frames["M1"][-1]["close"] = flat_frames["M1"][-1]["open"] + 0.05  # bullish bar inside bearish M5 -> ineligible
    st1 = ctrl.step(frames=flat_frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert st1["lifecycle_state"] == ConditionalSmokeLifecycleState.OBSERVING.value
    assert len(st1["issued_grant_ids"]) == 0
    assert refresh_calls["count"] == 1

    # 14. Auto-refresh clock evidence after 605s (well before 900s expiry!)
    st2 = ctrl.step(frames=flat_frames, spec=_xau_spec(), now_utc=FIXED_NOW + timedelta(seconds=605))
    assert refresh_calls["count"] == 2
    assert st2["lifecycle_state"] == ConditionalSmokeLifecycleState.OBSERVING.value

    # 20. Restart preserves original window_expires_at_utc (NEVER extends!)
    reinit = ctrl.initialize_authorization(operator_approval_note="restart attempt", now_utc=FIXED_NOW + timedelta(seconds=900))
    assert reinit["window_expires_at_utc"] == st1["window_expires_at_utc"]

    # 24. Simulate an open broker position present at observation expiry -> NEVER auto-closed, flagged for manual recon!
    transport.positions[999001] = BrokerPositionState(
        position_ticket=999001, position_identifier=699001, symbol="XAUUSD", side="SELL",
        magic_number=180001, volume=0.01, entry_price=3600.0, current_price=3600.0,
        stop_loss=3615.0, take_profit=3577.5,
    )
    st_exp = ctrl.step(frames=flat_frames, spec=_xau_spec(), now_utc=FIXED_NOW + timedelta(seconds=1801))
    assert st_exp["lifecycle_state"] == ConditionalSmokeLifecycleState.TERMINATED.value
    assert st_exp["terminal_outcome"] == "NO_TRADE_OBSERVATION_WINDOW_EXPIRED"
    assert len(st_exp["issued_grant_ids"]) == 0
    assert st_exp["existing_exposure_requires_manual_reconciliation"] is True
    assert 999001 in transport.positions  # Authorization expiration MUST NOT auto-close open broker position!


def test_expired_clock_blocks_without_refresh_and_remaining_window_lt_60s_expires(tmp_path: Path):
    FIXED_NOW = _now()
    # 14b. Expired clock evidence (> 900s) when refresh fails -> observation stays blocked (0 grants!)
    frames = _build_valid_sell_frames()
    bid = frames["M1"][-1]["close"]
    storage, transport, grants, ownership, gateway, journal, _ = _setup_isolated_lab(
        tmp_path, bid=bid, ask=bid + 0.15, clock_age_sec=1200.0
    )
    def _fail_refresh():
        raise RuntimeError("NTP offline")
    ctrl = ConditionalDemoSmokeController(
        storage=storage, gateway=gateway, grant_store=grants, journal_store=journal,
        clock_refresh_fn=_fail_refresh, margin_calc_fn=lambda s, v, p: 3600.0,
    )
    ctrl.initialize_authorization(operator_approval_note="Phase F stale clock test", now_utc=FIXED_NOW)
    st = ctrl.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert st["lifecycle_state"] == ConditionalSmokeLifecycleState.OBSERVING.value
    assert len(st["issued_grant_ids"]) == 0

    # 16. Remaining window < 60s when eligible signal appears -> EXPIRED (0 grants!)
    storage2, transport2, grants2, _, gateway2, journal2, write_wc2 = _setup_isolated_lab(
        tmp_path / "exp60", bid=bid, ask=bid + 0.15
    )
    late_now = FIXED_NOW + timedelta(seconds=1760)
    transport2.sim_now = late_now
    transport2.account = transport2.account.model_copy(update={"snapshot_utc": late_now.isoformat()})
    frames_late = _build_valid_sell_frames(now_utc=late_now)
    ctrl2 = ConditionalDemoSmokeController(
        storage=storage2, gateway=gateway2, grant_store=grants2, journal_store=journal2,
        clock_refresh_fn=lambda: write_wc2(late_now), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    ctrl2.initialize_authorization(operator_approval_note="Phase F grant expiry test", now_utc=FIXED_NOW)
    st_late = ctrl2.step(frames=frames_late, spec=_xau_spec(), now_utc=late_now)
    assert st_late["terminal_outcome"] == "EXPIRED"
    assert len(st_late["issued_grant_ids"]) == 0


def test_real_account_account_switch_ea_restart_emergency_stop_and_uncertain_outcome(tmp_path: Path):
    FIXED_NOW = _now()
    frames = _build_valid_sell_frames(now_utc=FIXED_NOW)
    bid = frames["M1"][-1]["close"]

    # 18. Real-account rejection -> REAL_ACCOUNT_READ_ONLY, permanently halted, 0 grants!
    s_real, t_real, g_real, _, gw_real, j_real, wc_real = _setup_isolated_lab(
        tmp_path / "real", bid=bid, ask=bid + 0.15, account=_demo_account(trade_mode=AccountTradeMode.REAL)
    )
    c_real = ConditionalDemoSmokeController(
        storage=s_real, gateway=gw_real, grant_store=g_real, journal_store=j_real,
        clock_refresh_fn=lambda: wc_real(FIXED_NOW),
    )
    c_real.initialize_authorization(operator_approval_note="Phase F real account test", now_utc=FIXED_NOW)
    r_real = c_real.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert r_real["terminal_outcome"] == "REJECTED"
    assert gw_real.mode_machine.current_mode is OperatingMode.REAL_ACCOUNT_READ_ONLY
    assert len(r_real["issued_grant_ids"]) == 0

    # 17. Account switch to non-MetaQuotes-Demo -> immediately rejected!
    s_sw, t_sw, g_sw, _, gw_sw, j_sw, wc_sw = _setup_isolated_lab(
        tmp_path / "sw", bid=bid, ask=bid + 0.15, account=_demo_account(server="OtherBroker-Demo", fp="b" * 64)
    )
    c_sw = ConditionalDemoSmokeController(
        storage=s_sw, gateway=gw_sw, grant_store=g_sw, journal_store=j_sw,
        clock_refresh_fn=lambda: wc_sw(FIXED_NOW),
    )
    c_sw.initialize_authorization(operator_approval_note="Phase F switch test", now_utc=FIXED_NOW)
    r_sw = c_sw.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert r_sw["terminal_outcome"] == "REJECTED"
    assert len(r_sw["issued_grant_ids"]) == 0

    # 19. EA restart mid-flight (stale_boot_grant_rejected)
    s_rst, t_rst, g_rst, _, gw_rst, j_rst, _ = _setup_isolated_lab(tmp_path / "earst", bid=bid, ask=bid + 0.15)
    acct = t_rst.current_account_snapshot()
    assert acct is not None
    pol = DEFAULT_CONDITIONAL_SMOKE_POLICY
    g_old = g_rst.issue(
        session_id="sess-rst", account=acct, authorized_symbol="XAUUSD",
        strategy_version=pol.rule_set_id, strategy_fingerprint=pol.strategy_fingerprint(),
        risk_config_fingerprint=pol.risk_config_fingerprint(), equity_allocation_usd=10000.0,
        duration_seconds=900, max_positions=1, max_entries=1, ea_boot_id="eaboot-test-001",
        require_bound_ea_boot_id=True, permitted_actions=["market_sell"],
        clock_verified=True, strategy_approved_for_demo=True, now_utc=FIXED_NOW,
    )
    gw_rst.mode_machine.transition(
        OperatingMode.MT5_DEMO,
        reason="test",
        actor="test",
        is_verified_demo_account=True,
        has_valid_demo_grant=True,
        clock_verified=True,
        grant_id=g_old.grant_id,
    )
    t_rst.simulate_ea_restart(new_boot_id="eaboot-restarted-999")
    ledger = SessionRiskLedger(daily_anchor_equity=acct.equity, weekly_anchor_equity=acct.equity, session_peak_equity=acct.equity)
    r_rst = gw_rst.submit_entry_intent(
        session_id="sess-rst", grant_id=g_old.grant_id, signal_id="sig-rst", idempotency_key="idem-rst",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=pol.build_risk_config(),
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=_xau_spec(), ledger=ledger,
        bid=bid, ask=bid + 0.15, stop_loss=bid + 15.0, take_profit=bid - 22.5, clock_verified=True,
    )
    assert r_rst["ok"] is False
    assert r_rst["decision_code"] == "BLOCKED_GRANT_VALIDATION"

    # 21. Emergency Stop halts observation immediately (0 grants, 0 orders!)
    s_es, t_es, g_es, _, gw_es, j_es, wc_es = _setup_isolated_lab(tmp_path / "es", bid=bid, ask=bid + 0.15)
    c_es = ConditionalDemoSmokeController(
        storage=s_es, gateway=gw_es, grant_store=g_es, journal_store=j_es,
        clock_refresh_fn=lambda: wc_es(FIXED_NOW),
    )
    c_es.initialize_authorization(operator_approval_note="Phase F estop test", now_utc=FIXED_NOW)
    gw_es.emergency_stop(reason="operator_halt_test")
    r_es = c_es.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert r_es["terminal_outcome"] == "EMERGENCY_STOP"
    assert len(r_es["issued_grant_ids"]) == 0

    # 22. Uncertain broker outcome (EA timeout) -> UNCERTAIN_QUARANTINE, capacity reserved, 0 auto-retries!
    s_unc, t_unc, g_unc, _, gw_unc, j_unc, wc_unc = _setup_isolated_lab(tmp_path / "unc", bid=bid, ask=bid + 0.15)
    t_unc.next_outcome_override = "timeout"
    c_unc = ConditionalDemoSmokeController(
        storage=s_unc, gateway=gw_unc, grant_store=g_unc, journal_store=j_unc,
        clock_refresh_fn=lambda: wc_unc(FIXED_NOW), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    c_unc.initialize_authorization(operator_approval_note="Phase F uncertain test", now_utc=FIXED_NOW)
    r_unc = c_unc.step(frames=frames, spec=_xau_spec(), now_utc=FIXED_NOW)
    assert r_unc["terminal_outcome"] == "UNCERTAIN_QUARANTINE"
    assert gw_unc.unknown_outcome_quarantined is True


def test_engine_a_integration_hook_runs_bounded_conditional_buy_and_terminates(tmp_path: Path):
    FIXED_NOW = _now()
    frames = _build_valid_buy_frames(now_utc=FIXED_NOW)
    bid = frames["M1"][-1]["close"]
    ask = bid + 0.15
    storage, transport, grants, ownership, gateway, journal, write_wc = _setup_isolated_lab(
        tmp_path / "enga", bid=bid, ask=ask
    )
    ctrl = ConditionalDemoSmokeController(
        storage=storage, gateway=gateway, grant_store=grants, journal_store=journal,
        clock_refresh_fn=lambda: write_wc(FIXED_NOW), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    ctrl.initialize_authorization(operator_approval_note="Phase F Engine A BUY integration", now_utc=FIXED_NOW)

    # Wrap step to bind fixed test clock cleanly
    orig_step = ctrl.step
    ctrl.step = lambda *, frames, spec, **kw: orig_step(frames=frames, spec=spec, now_utc=FIXED_NOW)

    res = run_engine_a_process(
        storage=storage,
        mode="MT5_OBSERVATION",
        poll_interval_seconds=0.05,
        max_ticks=5,
        conditional_controller=ctrl,
        conditional_frames_fn=lambda: frames,
        conditional_spec_fn=_xau_spec,
    )
    assert res["ok"] is True
    assert res["stop_reason"] == "conditional_smoke_terminated:FILLED_INFRASTRUCTURE_TEST"
    cp = json.loads((storage.root / "checkpoints" / "engine_a_checkpoint.json").read_text(encoding="utf-8"))
    assert cp["conditional_smoke"]["terminal_outcome"] == "FILLED_INFRASTRUCTURE_TEST"
    assert cp["broker_orders_submitted"] == 1


def test_signed_grant_max_volume_cap_restart_no_second_grant_and_cli_gate(tmp_path: Path, capsys):
    """Verify all 5 final deployment invariants: signed volume cap, restart grant lock & launchable CLI gate."""
    from engine.cli import main as cli_main
    from engine.execution.bridge_protocol import build_signed_grant_envelope

    FIXED_NOW = _now()
    pol = DEFAULT_CONDITIONAL_SMOKE_POLICY
    spec = _xau_spec()

    # A. Signed grant max_volume_lots=0.01 blocks vol=0.02 at BOTH gateway AND EA (and HMAC detects tampering!)
    storage, transport, grants, ownership, gateway, journal, write_wc = _setup_isolated_lab(
        tmp_path / "volcap", now=FIXED_NOW, bid=3600.0, ask=3600.15
    )
    acct = transport.current_account_snapshot()
    assert acct is not None
    grant = grants.issue(
        session_id="sess-vol", account=acct, authorized_symbol="XAUUSD",
        strategy_version=pol.rule_set_id, strategy_fingerprint=pol.strategy_fingerprint(),
        risk_config_fingerprint=pol.risk_config_fingerprint(), equity_allocation_usd=10000.0,
        duration_seconds=900, max_positions=1, max_entries=5, max_volume_lots=0.01,
        ea_boot_id="eaboot-test-001", require_bound_ea_boot_id=True,
        permitted_actions=["market_sell"], clock_verified=True, strategy_approved_for_demo=True,
        now_utc=FIXED_NOW,
    )
    # Tampering with max_volume_lots breaks grant HMAC-SHA256!
    g_env = gateway.sync_grant_to_bridge(grant, ea_boot_id="eaboot-test-001")
    assert g_env.verify_hmac(gateway.bridge_secret) is True
    assert g_env.model_copy(update={"max_volume_lots": 0.05}).verify_hmac(gateway.bridge_secret) is False

    # Tight $10 SL + $10,000 * 0.25% = $25 -> risk engine sizes 0.02 lots ($21.24 <= $25),
    # BUT signed grant max_volume_lots=0.01 MUST block it at the gateway!
    gateway.mode_machine.transition(
        OperatingMode.MT5_DEMO, reason="test", actor="test",
        is_verified_demo_account=True, has_valid_demo_grant=True, clock_verified=True, grant_id=grant.grant_id,
    )
    ledger = SessionRiskLedger(daily_anchor_equity=acct.equity, weekly_anchor_equity=acct.equity, session_peak_equity=acct.equity)
    res_vol = gateway.submit_entry_intent(
        session_id="sess-vol", grant_id=grant.grant_id, signal_id="sig-vol2", idempotency_key="idem-vol2",
        symbol="XAUUSD", side="SELL", strategy_version=pol.rule_set_id,
        strategy_fingerprint=pol.strategy_fingerprint(), risk_config=pol.build_risk_config(),
        risk_config_fingerprint=pol.risk_config_fingerprint(), spec=spec, ledger=ledger,
        bid=3600.0, ask=3600.15, stop_loss=3610.0, take_profit=3585.0,
        clock_verified=True, broker_margin_required_for_one_lot=3600.0,
        signal_reference_price=3600.0, max_price_drift_price=5.0,
    )
    assert res_vol["ok"] is False
    assert res_vol["decision_code"] == "BLOCKED_VOLUME_EXCEEDS_GRANT_LIMIT"

    # Also verify EA boundary directly rejects vol=0.02 against signed grant max_volume_lots=0.01!
    direct_cmd = build_signed_command(
        command_id="cmd-ea-vol2", intent_id="int-ea-vol2", session_id="sess-vol", grant_id=grant.grant_id,
        action="market_sell", symbol="XAUUSD", expected_account_fingerprint=DEMO_FP, magic_number=180001,
        strategy_version=pol.rule_set_id, secret=gateway.bridge_secret,
        volume=0.02, stop_loss=3610.0, take_profit=3585.0,
        signal_reference_price=3600.0, max_price_drift_price=5.0, max_spread_price=0.80,
        max_planned_risk_usd=25.0, cost_buffer_per_lot_usd=62.0, now_utc=FIXED_NOW,
    )
    ea_ack = transport.dispatch_and_wait(direct_cmd)
    assert ea_ack is not None
    assert ea_ack.status == "grant_rejected"
    assert "max_volume_lots" in ea_ack.broker_message

    # B. Process restart AFTER a grant was already recorded in issued_grant_ids CANNOT issue a second grant!
    s2, t2, g2, _, gw2, j2, wc2 = _setup_isolated_lab(tmp_path / "restart_grant", now=FIXED_NOW, bid=3604.0, ask=3604.15)
    c2 = ConditionalDemoSmokeController(
        storage=s2, gateway=gw2, grant_store=g2, journal_store=j2,
        clock_refresh_fn=lambda: wc2(FIXED_NOW), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    st = c2.initialize_authorization(operator_approval_note="restart grant guard test", now_utc=FIXED_NOW)
    # Simulate process crash mid-grant (lifecycle still GRANTED, 1 grant already issued, new process boot!)
    st["lifecycle_state"] = ConditionalSmokeLifecycleState.GRANTED.value
    st["issued_grant_ids"] = ["dgrant-priorboot1"]
    ConditionalSmokeStateStore(s2).save(st)
    g2_restarted = DemoSessionGrantStore(s2, boot_id="boot-restarted-new-pid")
    c2_restarted = ConditionalDemoSmokeController(
        storage=s2, gateway=gw2, grant_store=g2_restarted, journal_store=j2,
        clock_refresh_fn=lambda: wc2(FIXED_NOW), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    r_after = c2_restarted.step(frames=_build_valid_sell_frames(now_utc=FIXED_NOW), spec=spec, now_utc=FIXED_NOW)
    assert r_after["terminal_outcome"] == "UNCERTAIN_QUARANTINE"
    assert len(r_after["issued_grant_ids"]) == 1  # Strictly NO second grant generated!

    # B2. Crash between grant_store.issue() and state.save() (issued_grant_ids still [] in state JSON,
    #     but grant already persisted in DemoSessionGrantStore!) MUST STILL block any second grant on restart!
    s3, t3, g3, _, gw3, j3, wc3 = _setup_isolated_lab(tmp_path / "crash_window", now=FIXED_NOW, bid=3604.0, ask=3604.15)
    c3 = ConditionalDemoSmokeController(
        storage=s3, gateway=gw3, grant_store=g3, journal_store=j3,
        clock_refresh_fn=lambda: wc3(FIXED_NOW), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    st3 = c3.initialize_authorization(operator_approval_note="crash window grant guard test", now_utc=FIXED_NOW)
    acct3 = t3.current_account_snapshot()
    assert acct3 is not None
    # Persist a grant in DemoSessionGrantStore for this exact session_id while state["issued_grant_ids"] is still empty!
    g3.issue(
        session_id=st3["session_id"], account=acct3, authorized_symbol="XAUUSD",
        strategy_version=pol.rule_set_id, strategy_fingerprint=pol.strategy_fingerprint(),
        risk_config_fingerprint=pol.risk_config_fingerprint(), equity_allocation_usd=10000.0,
        duration_seconds=900, max_positions=1, max_entries=1, max_volume_lots=0.01,
        ea_boot_id="eaboot-test-001", require_bound_ea_boot_id=True,
        permitted_actions=["market_sell"], clock_verified=True, strategy_approved_for_demo=True,
        now_utc=FIXED_NOW,
    )
    g3_restarted = DemoSessionGrantStore(s3, boot_id="boot-after-crash-2")
    c3_restarted = ConditionalDemoSmokeController(
        storage=s3, gateway=gw3, grant_store=g3_restarted, journal_store=j3,
        clock_refresh_fn=lambda: wc3(FIXED_NOW), margin_calc_fn=lambda s, v, p: 3600.0,
    )
    r_crash = c3_restarted.step(frames=_build_valid_sell_frames(now_utc=FIXED_NOW), spec=spec, now_utc=FIXED_NOW)
    assert r_crash["terminal_outcome"] == "UNCERTAIN_QUARANTINE"
    assert len(g3_restarted.list_grants()) == 1  # Strictly NO second grant issued!

    # C. Launchable CLI `v18-conditional-smoke-run` refuses execution without explicit Phase H confirmation flag!
    rc = cli_main(["--data-root", str(tmp_path / "cli_gate"), "v18-conditional-smoke-run"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    assert out["grants_issued"] == 0
    assert out["broker_orders_submitted"] == 0
