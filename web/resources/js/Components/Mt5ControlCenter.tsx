import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { PaperTerminal } from './PaperTerminal';
import type { LabAndWorkerState } from './ExperimentationLab';
import type { AdaptiveResearchOverviewState } from './AdaptiveResearchCenter';

export interface V18Bar {
    ms: number;
    open: number;
    high: number;
    low: number;
    close: number;
    spread?: number;
}

export interface V18Position {
    position_ticket: number;
    symbol: string;
    side: 'BUY' | 'SELL';
    magic_number: number;
    strategy_version: string;
    ownership: string;
    management_status: string;
    original_volume: number;
    original_entry_price: number;
    original_stop_loss: number;
    original_take_profit: number | null;
    current_volume: number;
    current_stop_loss: number;
    current_take_profit: number;
    current_price: number;
    floating_pnl: number;
    planned_cash_risk: number;
    exit_outcome: string | null;
    manual_intervention_detected: boolean;
    opened_at_utc: string;
}

export interface V18Intervention {
    event_id: string;
    occurred_at_utc: string;
    position_ticket: number;
    symbol: string;
    intervention_type: string;
    moved_to_breakeven: boolean;
    protective_stop_removed: boolean;
    exposure_increased: boolean;
    operator_alert: string;
}

export interface V18JournalEntry {
    journal_id: string;
    session_id: string;
    intent_id: string;
    symbol: string;
    record_class: string;
    status: string;
    revision: number;
    memory_eligible: boolean;
    memory_ineligibility_reasons: string[];
    updated_at_utc: string;
    before_entry: {
        strategy_version: string;
        signal_id: string;
        intended_direction: string;
        planned_entry: number;
        stop_loss: number;
        take_profit: number | null;
        planned_risk_cash: number;
        intended_volume: number;
        entry_rationale: string;
    };
    during_position: {
        position_ticket: number | null;
        actual_execution_price: number | null;
        slippage_price: number | null;
        mfe_cash: number | null;
        mae_cash: number | null;
    };
    after_exit: {
        actual_closing_price: number;
        gross_realized_pnl: number;
        net_realized_pnl: number;
        realized_r_multiple: number | null;
        exit_reason: string;
        manual_intervention_status: boolean;
        failure_category: string | null;
        failure_classification_basis: string | null;
        evidence_quality: string;
        review_findings: string[];
    } | null;
}

export interface V18PerfBucket {
    trade_count: number;
    realized_pnl: number | null;
    win_rate_pct: number | null;
    profit_factor: number | null;
    average_win: number | null;
    average_loss: number | null;
    expectancy: number | null;
    total_costs: number | null;
    manual_intervention_count: number;
}

export interface V18StatusPayload {
    ok: boolean;
    version: string;
    generated_at_utc?: string;
    operating_mode: string;
    status_badge: string;
    real_money_execution_prohibited: boolean;
    demo_execution_currently_active: boolean;
    account?: {
        connected: boolean;
        trade_mode: string;
        masked_login: string | null;
        broker_server: string | null;
        margin_mode: string | null;
        currency: string;
        balance: number | null;
        equity: number | null;
        floating_pnl: number | null;
        margin_used: number | null;
        free_margin: number | null;
        margin_level: number | null;
        leverage: number | null;
        trade_allowed: boolean;
        expert_trade_allowed: boolean;
        heartbeat_utc: string | null;
        allocation: {
            currency: string;
            broker_account_equity: number;
            allocated_strategy_budget: number;
            effective_risk_capital: number;
            risk_per_trade_pct: number;
            aggregate_risk_cap_pct: number;
            planned_cash_risk_per_trade: number;
            current_total_open_risk: number;
            remaining_permitted_exposure: number;
            capped_by_allocation: boolean;
        };
    };
    mql5_bridge?: {
        ea_name: string;
        source_present: boolean;
        compiled_ex5_present: boolean;
        compiled_ex5_bytes: number;
        dll_imports_required: boolean;
        ipc_transport: string;
        heartbeat_present: boolean;
    };
    clock_integrity?: {
        gate_passed: boolean;
        native_demo_execution_permitted_by_clock_gate: boolean;
        checks: Record<string, boolean>;
        blockers: string[];
        quarantined_samples_count: number;
        observed_lead_seconds: number | null;
    };
    observation_preservation?: {
        observation_sessions: number;
        quarantined_samples_total: number;
        observed_median_lead_seconds: number | null;
    };
    market_intelligence?: {
        symbol: string;
        verified_mtf?: {
            available_timeframes: string[];
            missing_timeframes: string[];
            multi_timeframe_alignment: string;
            timeframes: Record<string, Record<string, unknown>>;
        };
        quarantined_mtf_present?: boolean;
        last_quote?: { bid: number; ask: number; ms: number; received?: number } | null;
        frames?: Record<string, V18Bar[]>;
        quarantined_frames?: Record<string, V18Bar[]>;
        spec?: Record<string, unknown> | null;
    };
    risk_defaults?: Record<string, unknown>;
    grants?: {
        active_count: number;
        total_count: number;
        active: Array<Record<string, unknown>>;
    };
    positions?: V18Position[];
    manual_interventions?: V18Intervention[];
    new_entries_suspended_reason?: string | null;
    trade_journal?: {
        entries: V18JournalEntry[];
        separated_performance: Record<string, V18PerfBucket>;
    };
    strategy_lifecycle?: Array<{
        strategy_version: string;
        template: string;
        symbol: string;
        timeframe: string;
        execution_semantics: string;
        stage: string;
        falsified: boolean;
        holdout_locked: boolean;
    }>;
    v162_status?: {
        production_status: string;
        predeclared_tasks: string[];
        groups: string[];
        grid_size: number;
        cutoff_utc: string;
        external_inference_consumed: number;
    };
    v173_proposals?: {
        total_manifests: number;
        total_proposed_arms: number;
        production_execution_enabled: boolean;
        all_awaiting_approval: boolean;
        proposals: Array<{
            manifest_sha256: string;
            experiment: string;
            arm_count: number;
            status: string;
            hypothesis: string;
        }>;
    };
    dual_engine_health?: {
        engine_a: Record<string, unknown>;
        engine_b: Record<string, unknown>;
        disk_free_mb: number;
        active_demo_grants: number;
        open_tracked_positions: number;
        auto_startup_enabled: boolean;
    };
    phase18_readiness?: {
        ready_for_controlled_smoke_test_request: boolean;
        status_badge: string;
        checks: Record<string, boolean>;
        blockers: string[];
        live_demo_order_submitted: boolean;
    };
    db_sessions?: Array<{
        uuid: string;
        session_key: string;
        operating_mode: string;
        symbol: string;
        status: string;
        equity_allocation_usd: number;
        risk_per_position_pct: number;
        entries_paused: boolean;
        emergency_stopped: boolean;
        started_at: string | null;
    }>;
}

const fmtNum = (v: number | null | undefined, digits = 2): string =>
    v !== null && v !== undefined && Number.isFinite(v)
        ? v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
        : 'N/A';

export function statusBadgeStyle(badge: string): string {
    if (badge.includes('REAL ACCOUNT') || badge.includes('EMERGENCY')) {
        return 'border-rose-700 bg-rose-950/80 text-rose-200';
    }
    if (badge.includes('QUARANTINED') || badge.includes('AWAITING')) {
        return 'border-amber-700 bg-amber-950/80 text-amber-200';
    }
    if (badge === 'DEMO — AUTHORIZED') {
        return 'border-emerald-700 bg-emerald-950/80 text-emerald-200';
    }
    return 'border-cyan-800 bg-cyan-950/80 text-cyan-200';
}

export function useV18Status() {
    const [status, setStatus] = useState<V18StatusPayload | null>(null);
    const [loading, setLoading] = useState<boolean>(true);
    const [error, setError] = useState<string | null>(null);

    const refresh = useCallback(async () => {
        try {
            const resp = await axios.get<V18StatusPayload>('/api/v18/status', { timeout: 8000 });
            setStatus(resp.data);
            setError(null);
        } catch {
            setError('Unable to reach /api/v18/status (local backend check required).');
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        void refresh();
        const id = window.setInterval(() => {
            void refresh();
        }, 10000);
        return () => window.clearInterval(id);
    }, [refresh]);

    return { status, loading, error, refresh };
}

function XauusdChart({
    bars,
    positions,
    quarantined,
    timeframe,
}: {
    bars: V18Bar[];
    positions: V18Position[];
    quarantined: boolean;
    timeframe: string;
}) {
    if (!bars.length) {
        return (
            <div className="grid h-56 place-items-center rounded-lg border border-slate-800 bg-slate-950 px-4 text-center text-xs text-slate-400">
                <div>
                    <div className="font-semibold text-slate-200">
                        No verified {timeframe} XAUUSD completed bars currently loaded
                    </div>
                    <div className="mt-1 text-slate-500">
                        CONFLUENCE AI never fabricates synthetic candles in the live terminal view.
                    </div>
                </div>
            </div>
        );
    }

    const activePos = positions.filter((p) => p.management_status !== 'CLOSED');
    const overlayLevels = activePos
        .flatMap((p) => [p.original_entry_price, p.current_stop_loss, p.current_take_profit])
        .filter((n) => Number.isFinite(n) && n > 0);
    const lo = Math.min(...bars.map((b) => b.low), ...overlayLevels);
    const hi = Math.max(...bars.map((b) => b.high), ...overlayLevels);
    const y = (v: number) => 246 - ((v - lo) * 224) / (hi - lo || 1);
    const w = 700 / bars.length;

    return (
        <div className="space-y-2">
            {quarantined && (
                <div className="rounded-lg border border-amber-700 bg-amber-950/60 px-3 py-2 text-[11px] text-amber-200">
                    QUARANTINED OBSERVATION SNAPSHOT ({timeframe}) — Clock lead unresolved; read-only inspection only, execution blocked.
                </div>
            )}
            <svg
                className="w-full rounded-lg border border-slate-800 bg-slate-950"
                viewBox="0 0 800 280"
                role="img"
                aria-label={`XAUUSD ${timeframe} candlestick chart`}
            >
                {[0, 0.25, 0.5, 0.75, 1].map((f) => {
                    const v = lo + f * (hi - lo);
                    return (
                        <g key={f}>
                            <line x2="704" y1={y(v)} y2={y(v)} stroke="#1e293b" />
                            <text x="712" y={y(v) + 4} fill="#94a3b8" fontSize="12">
                                {fmtNum(v)}
                            </text>
                        </g>
                    );
                })}
                {bars.map((b, i) => {
                    const color = b.close >= b.open ? '#2dd4bf' : '#fb7185';
                    return (
                        <g key={b.ms} transform={`translate(${w * (i + 0.5)} 0)`}>
                            <line y1={y(b.high)} y2={y(b.low)} stroke={color} />
                            <rect
                                x={-w * 0.32}
                                width={Math.max(1.5, w * 0.64)}
                                y={y(Math.max(b.open, b.close))}
                                height={Math.max(1, Math.abs(y(b.close) - y(b.open)))}
                                fill={color}
                            />
                        </g>
                    );
                })}
                {activePos.map((p) => (
                    <g key={p.position_ticket}>
                        <line x2="700" y1={y(p.original_entry_price)} y2={y(p.original_entry_price)} stroke="#22d3ee" strokeDasharray="5 4" />
                        {p.current_stop_loss > 0 && (
                            <line x2="700" y1={y(p.current_stop_loss)} y2={y(p.current_stop_loss)} stroke="#fb7185" strokeDasharray="3 3" />
                        )}
                        {p.current_take_profit > 0 && (
                            <line x2="700" y1={y(p.current_take_profit)} y2={y(p.current_take_profit)} stroke="#34d399" strokeDasharray="3 3" />
                        )}
                    </g>
                ))}
            </svg>
        </div>
    );
}

export function Mt5TradingTerminalView({
    v18,
    onRefresh,
    lab,
    research,
}: {
    v18: V18StatusPayload | null;
    onRefresh: () => void;
    lab: LabAndWorkerState;
    research?: AdaptiveResearchOverviewState | null;
}) {
    const [tf, setTf] = useState<'M1' | 'M5' | 'M15' | 'H1' | 'H4'>('M15');
    const [showPaperArchive, setShowPaperArchive] = useState(false);
    const [allocationUsd, setAllocationUsd] = useState('10000');
    const [riskPct, setRiskPct] = useState('0.50');
    const [actionMessage, setActionMessage] = useState<{ type: 'ok' | 'warn'; text: string } | null>(null);
    const [busy, setBusy] = useState(false);

    const runControl = async (action: string) => {
        setBusy(true);
        setActionMessage(null);
        try {
            const resp = await axios.post('/research/v18/session/control', {
                action,
                symbol: 'XAUUSD',
                equity_allocation_usd: Number(allocationUsd),
                risk_per_position_pct: Number(riskPct),
                max_positions: 1,
                max_entries: 1,
            });
            setActionMessage({
                type: 'ok',
                text: resp.data?.message || `Action [${action}] recorded (mode: ${resp.data?.operating_mode ?? 'updated'}).`,
            });
            onRefresh();
        } catch (err: unknown) {
            const msg =
                axios.isAxiosError(err) && err.response?.data?.message
                    ? String(err.response.data.message)
                    : `Action [${action}] blocked or failed.`;
            setActionMessage({ type: 'warn', text: msg });
            onRefresh();
        } finally {
            setBusy(false);
        }
    };

    const badge = v18?.status_badge ?? 'DISCONNECTED';
    const verifiedBars = v18?.market_intelligence?.frames?.[tf] ?? [];
    const quarantinedBars = v18?.market_intelligence?.quarantined_frames?.[tf] ?? [];
    const displayBars = verifiedBars.length > 0 ? verifiedBars : quarantinedBars;
    const isQuarantinedView = verifiedBars.length === 0 && quarantinedBars.length > 0;
    const quote = v18?.market_intelligence?.last_quote;
    const acct = v18?.account;
    const alloc = acct?.allocation;

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900 p-4">
                <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusBadgeStyle(badge)}`}>
                            {badge}
                        </span>
                        <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 font-mono text-[11px] text-slate-300">
                            MODE: {v18?.operating_mode ?? 'HISTORICAL_RESEARCH'}
                        </span>
                        <span className="rounded-full border border-rose-900 bg-rose-950/60 px-2.5 py-0.5 text-[11px] text-rose-300">
                            REAL-MONEY EXECUTION: PROHIBITED
                        </span>
                    </div>
                    <p className="text-xs text-slate-400">
                        Native MT5 demo integration complements the MT5 desktop terminal. Human intervention inside MT5 always overrides AI intentions.
                    </p>
                </div>
                <button
                    type="button"
                    onClick={() => setShowPaperArchive((s) => !s)}
                    className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
                >
                    {showPaperArchive ? 'Hide V1.7.3 Paper & Training Archive' : 'Show V1.7.3 Paper & Training Archive'}
                </button>
            </div>

            {actionMessage && (
                <div
                    role="status"
                    className={`rounded-xl border px-4 py-3 text-xs ${
                        actionMessage.type === 'ok'
                            ? 'border-emerald-700 bg-emerald-950/60 text-emerald-200'
                            : 'border-amber-700 bg-amber-950/60 text-amber-200'
                    }`}
                >
                    {actionMessage.text}
                </div>
            )}

            {/* Account Overview & Allocation Split */}
            <div className="grid gap-4 lg:grid-cols-2">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                    <h2 className="text-sm font-semibold text-slate-100">Connected MT5 Account Overview</h2>
                    <dl className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
                        <div>
                            <dt className="text-slate-400">Account Type</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{acct?.trade_mode ?? 'DISCONNECTED'}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Masked Login</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{acct?.masked_login ?? '—'}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Broker Server</dt>
                            <dd className="mt-0.5 break-all font-mono text-slate-100">{acct?.broker_server ?? '—'}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Broker Balance</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{fmtNum(acct?.balance)}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Broker Equity</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{fmtNum(acct?.equity)}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Floating P&amp;L</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{fmtNum(acct?.floating_pnl)}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Free Margin</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{fmtNum(acct?.free_margin)}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Margin Mode</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">{acct?.margin_mode ?? '—'}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">EA Permission</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">
                                {acct?.expert_trade_allowed ? 'Enabled' : 'Disabled'}
                            </dd>
                        </div>
                    </dl>
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                    <h2 className="text-sm font-semibold text-slate-100">Equity Allocation &amp; Session Controls</h2>
                    <dl className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
                        <div>
                            <dt className="text-slate-400">Allocated Budget</dt>
                            <dd className="mt-0.5 font-mono text-cyan-300">
                                ${fmtNum(alloc?.allocated_strategy_budget)}
                            </dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Planned Risk / Trade</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">
                                ${fmtNum(alloc?.planned_cash_risk_per_trade)}
                            </dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Remaining Exposure</dt>
                            <dd className="mt-0.5 font-mono text-slate-100">
                                ${fmtNum(alloc?.remaining_permitted_exposure)}
                            </dd>
                        </div>
                    </dl>

                    <div className="mt-4 grid grid-cols-2 gap-2 text-xs">
                        <label className="block">
                            <span className="text-slate-400">Allocation Cap (USD)</span>
                            <input
                                type="number"
                                min={100}
                                max={1000000}
                                value={allocationUsd}
                                onChange={(e) => setAllocationUsd(e.target.value)}
                                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-100"
                            />
                        </label>
                        <label className="block">
                            <span className="text-slate-400">Risk / Trade % (cap 1%)</span>
                            <input
                                type="number"
                                min={0}
                                max={1}
                                step={0.05}
                                value={riskPct}
                                onChange={(e) => setRiskPct(e.target.value)}
                                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-100"
                            />
                        </label>
                    </div>

                    <div className="mt-4 flex flex-wrap gap-2">
                        <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runControl('start_observation')}
                            className="rounded-lg border border-cyan-700 bg-cyan-950 px-2.5 py-1.5 text-xs text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                        >
                            Start Observation
                        </button>
                        <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runControl('start_shadow')}
                            className="rounded-lg border border-indigo-700 bg-indigo-950 px-2.5 py-1.5 text-xs text-indigo-200 hover:bg-indigo-900 disabled:opacity-50"
                        >
                            Start Shadow
                        </button>
                        <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runControl('request_demo_authorization')}
                            className="rounded-lg border border-amber-700 bg-amber-950 px-2.5 py-1.5 text-xs text-amber-200 hover:bg-amber-900 disabled:opacity-50"
                        >
                            Request Demo Auth
                        </button>
                        <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runControl('pause_entries')}
                            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                            Pause Entries
                        </button>
                        <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runControl('stop_session')}
                            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                            Stop Session
                        </button>
                        <button
                            type="button"
                            disabled={busy}
                            onClick={() => void runControl('emergency_stop')}
                            className="rounded-lg border border-rose-700 bg-rose-950 px-2.5 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-900 disabled:opacity-50"
                        >
                            Emergency Stop
                        </button>
                    </div>
                    <p className="mt-2 text-[11px] text-slate-500">
                        Emergency Stop halts new entries and revokes grants immediately; it never auto-liquidates existing or manually controlled positions.
                    </p>
                </section>
            </div>

            {/* Live / Verified XAUUSD Candlestick Chart */}
            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <h2 className="text-sm font-semibold text-slate-100">XAUUSD Multi-Timeframe Chart &amp; Trade Levels</h2>
                        <p className="text-xs text-slate-400">
                            Bid: <span className="font-mono text-slate-200">{fmtNum(quote?.bid)}</span> · Ask:{' '}
                            <span className="font-mono text-slate-200">{fmtNum(quote?.ask)}</span> · Spread:{' '}
                            <span className="font-mono text-slate-200">
                                {quote ? fmtNum(quote.ask - quote.bid, 3) : 'N/A'}
                            </span>{' '}
                            · Clock Gate:{' '}
                            <span className={v18?.clock_integrity?.gate_passed ? 'text-emerald-300' : 'text-amber-300'}>
                                {v18?.clock_integrity?.gate_passed ? 'VERIFIED' : 'QUARANTINED'}
                            </span>
                        </p>
                    </div>
                    <div className="flex gap-1">
                        {(['M1', 'M5', 'M15', 'H1', 'H4'] as const).map((frame) => (
                            <button
                                key={frame}
                                type="button"
                                onClick={() => setTf(frame)}
                                className={`rounded px-2.5 py-1 font-mono text-xs ${
                                    tf === frame
                                        ? 'border border-cyan-600 bg-cyan-950 text-cyan-200'
                                        : 'border border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200'
                                }`}
                            >
                                {frame}
                            </button>
                        ))}
                    </div>
                </div>
                <XauusdChart
                    bars={displayBars}
                    positions={v18?.positions ?? []}
                    quarantined={isQuarantinedView}
                    timeframe={tf}
                />
            </section>

            {showPaperArchive && (
                <div className="pt-2">
                    <PaperTerminal lab={lab} research={research} />
                </div>
            )}
        </div>
    );
}

export function PositionsAndOrdersView({ v18 }: { v18: V18StatusPayload | null }) {
    const positions = v18?.positions ?? [];
    const interventions = v18?.manual_interventions ?? [];

    return (
        <div className="space-y-6">
            <div>
                <h1 className="text-2xl font-bold">Positions, Orders &amp; Human Intervention</h1>
                <p className="text-sm text-slate-400">
                    Native broker-confirmed positions are tracked independently of internal paper/shadow records. Manual MT5 actions always override AI management.
                </p>
            </div>

            {v18?.new_entries_suspended_reason && (
                <div className="rounded-xl border border-rose-700 bg-rose-950/70 p-4 text-xs text-rose-200">
                    NEW AI ENTRIES SUSPENDED: {v18.new_entries_suspended_reason}
                </div>
            )}

            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <h2 className="text-sm font-semibold text-slate-100">Tracked Broker Positions</h2>
                {positions.length === 0 ? (
                    <p className="mt-3 text-xs text-slate-400">
                        No open or historical native demo positions recorded yet. Native demo execution remains disabled until separately authorized.
                    </p>
                ) : (
                    <div className="mt-3 overflow-x-auto">
                        <table className="w-full text-left text-xs">
                            <thead className="border-b border-slate-800 text-slate-400">
                                <tr>
                                    <th className="py-2 pr-3">Ticket</th>
                                    <th className="py-2 pr-3">Symbol / Side</th>
                                    <th className="py-2 pr-3">Strategy</th>
                                    <th className="py-2 pr-3">Lots</th>
                                    <th className="py-2 pr-3">Entry / Current</th>
                                    <th className="py-2 pr-3">SL / TP</th>
                                    <th className="py-2 pr-3">Floating P&amp;L</th>
                                    <th className="py-2 pr-3">Ownership</th>
                                    <th className="py-2">Manual Takeover</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-800/70">
                                {positions.map((p) => (
                                    <tr key={p.position_ticket}>
                                        <td className="py-2 pr-3 font-mono">{p.position_ticket}</td>
                                        <td className="py-2 pr-3">{p.symbol} {p.side}</td>
                                        <td className="py-2 pr-3 font-mono text-slate-300">{p.strategy_version}</td>
                                        <td className="py-2 pr-3 font-mono">{p.current_volume}</td>
                                        <td className="py-2 pr-3 font-mono">
                                            {fmtNum(p.original_entry_price)} / {fmtNum(p.current_price)}
                                        </td>
                                        <td className="py-2 pr-3 font-mono">
                                            {fmtNum(p.current_stop_loss)} / {fmtNum(p.current_take_profit)}
                                        </td>
                                        <td className="py-2 pr-3 font-mono">{fmtNum(p.floating_pnl)}</td>
                                        <td className="py-2 pr-3">{p.ownership} ({p.management_status})</td>
                                        <td className="py-2">
                                            {p.manual_intervention_detected ? (
                                                <span className="rounded border border-amber-700 bg-amber-950 px-2 py-0.5 text-[11px] text-amber-200">
                                                    HUMAN OVERRIDE
                                                </span>
                                            ) : (
                                                <span className="text-slate-500">None</span>
                                            )}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </section>

            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <h2 className="text-sm font-semibold text-slate-100">Manual Intervention Reconciliation Events</h2>
                {interventions.length === 0 ? (
                    <p className="mt-3 text-xs text-slate-400">No manual intervention events recorded.</p>
                ) : (
                    <div className="mt-3 space-y-2">
                        {interventions.map((ev) => (
                            <div key={ev.event_id} className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
                                <div className="flex flex-wrap justify-between gap-2">
                                    <span className="font-mono text-amber-300">
                                        {ev.intervention_type} · Ticket #{ev.position_ticket} ({ev.symbol})
                                    </span>
                                    <span className="text-slate-500">{ev.occurred_at_utc}</span>
                                </div>
                                <p className="mt-1 text-slate-300">{ev.operator_alert}</p>
                            </div>
                        ))}
                    </div>
                )}
            </section>
        </div>
    );
}

export function TradeJournalAndPerformanceView({ v18 }: { v18: V18StatusPayload | null }) {
    const entries = v18?.trade_journal?.entries ?? [];
    const perf = v18?.trade_journal?.separated_performance ?? {};

    return (
        <div className="space-y-6">
            <div>
                <h1 className="text-2xl font-bold">Trade Journal &amp; Separated Performance</h1>
                <p className="text-sm text-slate-400">
                    Strict separation between historical simulation, shadow signals, internal paper, pure AI native demo, and manually modified demo positions. Undefined metrics remain N/A.
                </p>
            </div>

            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                {Object.entries(perf).map(([bucket, m]) => (
                    <div key={bucket} className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-xs">
                        <div className="font-semibold uppercase tracking-wide text-cyan-300">
                            {bucket.replace(/_/g, ' ')}
                        </div>
                        <dl className="mt-3 grid grid-cols-2 gap-2">
                            <div>
                                <dt className="text-slate-400">Trades</dt>
                                <dd className="font-mono text-slate-100">{m.trade_count}</dd>
                            </div>
                            <div>
                                <dt className="text-slate-400">Realized P&amp;L</dt>
                                <dd className="font-mono text-slate-100">{fmtNum(m.realized_pnl)}</dd>
                            </div>
                            <div>
                                <dt className="text-slate-400">Win Rate %</dt>
                                <dd className="font-mono text-slate-100">{fmtNum(m.win_rate_pct)}</dd>
                            </div>
                            <div>
                                <dt className="text-slate-400">Profit Factor</dt>
                                <dd className="font-mono text-slate-100">{fmtNum(m.profit_factor, 3)}</dd>
                            </div>
                            <div>
                                <dt className="text-slate-400">Expectancy</dt>
                                <dd className="font-mono text-slate-100">{fmtNum(m.expectancy)}</dd>
                            </div>
                            <div>
                                <dt className="text-slate-400">Manual Edits</dt>
                                <dd className="font-mono text-slate-100">{m.manual_intervention_count}</dd>
                            </div>
                        </dl>
                    </div>
                ))}
            </div>

            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <h2 className="text-sm font-semibold text-slate-100">Append-Only Trade Journal Entries</h2>
                {entries.length === 0 ? (
                    <p className="mt-3 text-xs text-slate-400">
                        No native demo trade journal entries recorded yet. All historical backtest results remain preserved under Historical Backtesting.
                    </p>
                ) : (
                    <div className="mt-3 space-y-3">
                        {entries.map((e) => (
                            <div key={e.journal_id} className="rounded-lg border border-slate-800 bg-slate-950 p-4 text-xs">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-mono text-cyan-300">
                                        {e.journal_id} · {e.symbol} {e.before_entry.intended_direction} · {e.record_class}
                                    </span>
                                    <span className="text-slate-400">
                                        Rev {e.revision} · {e.status.toUpperCase()} · Memory: {e.memory_eligible ? 'ELIGIBLE' : 'QUARANTINED'}
                                    </span>
                                </div>
                                <p className="mt-1 text-slate-300">{e.before_entry.entry_rationale}</p>
                                {e.after_exit && (
                                    <div className="mt-2 flex flex-wrap gap-3 font-mono text-[11px] text-slate-300">
                                        <span>Net: {fmtNum(e.after_exit.net_realized_pnl)}</span>
                                        <span>R: {fmtNum(e.after_exit.realized_r_multiple)}</span>
                                        <span>Exit: {e.after_exit.exit_reason}</span>
                                        {e.after_exit.failure_category && (
                                            <span className="text-amber-300">
                                                Category: {e.after_exit.failure_category} ({e.after_exit.failure_classification_basis})
                                            </span>
                                        )}
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                )}
            </section>
        </div>
    );
}

export function RiskManagementV18View({ v18 }: { v18: V18StatusPayload | null }) {
    const risk = v18?.risk_defaults ?? {};
    const clock = v18?.clock_integrity;

    return (
        <div className="space-y-6">
            <div>
                <h1 className="text-2xl font-bold">Deterministic Risk Management &amp; Clock Gate</h1>
                <p className="text-sm text-slate-400">
                    All position sizing, circuit breakers, stop validation, and clock checks run deterministically in Python. AI agents cannot override risk limits.
                </p>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 text-xs">
                    <h2 className="text-sm font-semibold text-slate-100">Conservative Demo Risk Defaults (Phase 5.1)</h2>
                    <dl className="mt-3 grid grid-cols-2 gap-3">
                        <div>
                            <dt className="text-slate-400">Risk / Position</dt>
                            <dd className="font-mono text-slate-100">{String(risk.risk_per_position_pct ?? 0.5)}% (ordinary cap 1%)</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Aggregate Open Risk</dt>
                            <dd className="font-mono text-slate-100">{String(risk.aggregate_open_risk_pct ?? 1.0)}%</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Daily Loss Limit</dt>
                            <dd className="font-mono text-slate-100">{String(risk.daily_loss_limit_pct ?? 2.0)}%</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Weekly Loss Limit</dt>
                            <dd className="font-mono text-slate-100">{String(risk.weekly_loss_limit_pct ?? 4.0)}%</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Peak Session DD</dt>
                            <dd className="font-mono text-slate-100">{String(risk.peak_session_drawdown_limit_pct ?? 5.0)}%</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Consecutive Loss Halt</dt>
                            <dd className="font-mono text-slate-100">{String(risk.consecutive_loss_limit ?? 3)} losses</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Max Concurrent AI Pos</dt>
                            <dd className="font-mono text-slate-100">{String(risk.max_concurrent_ai_positions ?? 1)}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Lot Flooring Rule</dt>
                            <dd className="font-mono text-emerald-300">Floor strictly; NEVER round up</dd>
                        </div>
                    </dl>
                    <p className="mt-3 text-[11px] text-slate-500">
                        Prohibited: martingale, loss-recovery doubling, unlimited grid, auto leverage/risk escalation, stop removal, and AI risk overrides. A stop-loss does not guarantee realized loss during market gaps or slippage.
                    </p>
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                        <h2 className="text-sm font-semibold text-slate-100">10-Point Clock &amp; Feed Integrity Gate</h2>
                        <span
                            className={`rounded-full border px-2.5 py-0.5 font-mono text-[11px] ${
                                clock?.gate_passed
                                    ? 'border-emerald-700 bg-emerald-950 text-emerald-300'
                                    : 'border-amber-700 bg-amber-950 text-amber-200'
                            }`}
                        >
                            {clock?.gate_passed ? 'VERIFIED' : 'BLOCKED / QUARANTINED'}
                        </span>
                    </div>
                    <p className="mt-2 text-slate-400">
                        Quarantined samples preserved: <span className="font-mono text-slate-100">{clock?.quarantined_samples_count ?? 0}</span> ·
                        Observed median lead: <span className="font-mono text-slate-100">{clock?.observed_lead_seconds ?? 'N/A'}s</span>
                    </p>
                    <ul className="mt-3 space-y-1.5">
                        {Object.entries(clock?.checks ?? {}).map(([key, ok]) => (
                            <li key={key} className="flex items-center justify-between gap-2 font-mono text-[11px]">
                                <span className="truncate text-slate-300">{key}</span>
                                <span className={ok ? 'text-emerald-300' : 'text-amber-300'}>{ok ? 'PASS' : 'PENDING'}</span>
                            </li>
                        ))}
                    </ul>
                </section>
            </div>
        </div>
    );
}

export function V18ReadinessAndSettingsPanel({
    v18,
    systemHealth,
}: {
    v18: V18StatusPayload | null;
    systemHealth: {
        nvidia_nim_enabled: boolean;
        nvidia_nim_key_configured: boolean;
        data_root: string;
        database_driver: string;
    };
}) {
    const bridge = v18?.mql5_bridge;
    const readiness = v18?.phase18_readiness;
    const dual = v18?.dual_engine_health;

    return (
        <div className="space-y-6">
            <div className="grid gap-4 md:grid-cols-2">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 text-xs">
                    <h2 className="text-sm font-semibold text-slate-100">Native MQL5 Bridge &amp; Dual-Engine Runtime</h2>
                    <dl className="mt-3 grid grid-cols-2 gap-3">
                        <div>
                            <dt className="text-slate-400">Bridge Source</dt>
                            <dd className="font-mono text-slate-100">{bridge?.source_present ? 'Present (.mq5)' : 'Missing'}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Compiled Binary (.ex5)</dt>
                            <dd className="font-mono text-emerald-300">
                                {bridge?.compiled_ex5_present ? `Compiled (${bridge.compiled_ex5_bytes} B)` : 'Not compiled'}
                            </dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">MT5 DLL Imports</dt>
                            <dd className="font-mono text-emerald-300">NOT REQUIRED (OFF)</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">IPC Security</dt>
                            <dd className="font-mono text-slate-100">Local File + HMAC-SHA256</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Engine A (Live/Exec)</dt>
                            <dd className="font-mono text-slate-100">{String(dual?.engine_a?.status ?? 'idle')}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Engine B (Research)</dt>
                            <dd className="font-mono text-slate-100">{String(dual?.engine_b?.status ?? 'stopped')}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Windows Auto-Startup</dt>
                            <dd className="font-mono text-slate-100">DISABLED (Default)</dd>
                        </div>
                        <div>
                            <dt className="text-slate-400">Storage Free</dt>
                            <dd className="font-mono text-slate-100">{fmtNum(dual?.disk_free_mb, 1)} MB</dd>
                        </div>
                    </dl>
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 text-xs">
                    <h2 className="text-sm font-semibold text-slate-100">Phase 18 Controlled Demo Smoke-Test Checklist</h2>
                    <ul className="mt-3 space-y-1.5">
                        {Object.entries(readiness?.checks ?? {}).map(([k, ok]) => (
                            <li key={k} className="flex items-center justify-between gap-2 font-mono text-[11px]">
                                <span className="truncate text-slate-300">{k}</span>
                                <span className={ok ? 'text-emerald-300' : 'text-amber-300'}>{ok ? 'READY' : 'BLOCKED'}</span>
                            </li>
                        ))}
                    </ul>
                    <p className="mt-3 text-[11px] text-slate-400">
                        Live demo orders submitted during development: <span className="font-mono text-slate-100">0</span> (separate operator authorization required).
                    </p>
                </section>
            </div>

            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 text-xs">
                <h2 className="text-sm font-semibold text-slate-100">V1.8 Local Configuration &amp; Scientific Research Queues</h2>
                <div className="mt-3 grid gap-4 md:grid-cols-3">
                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                        <div className="font-semibold text-cyan-300">NVIDIA NIM Configuration</div>
                        <div className="mt-1 text-slate-400">
                            Model: <span className="font-mono text-slate-200">qwen/qwen4-35b-a3b</span>
                        </div>
                        <div className="mt-1 text-slate-400">
                            Key Status:{' '}
                            <span className="font-mono text-slate-200">
                                {systemHealth.nvidia_nim_key_configured ? 'Configured server-side (masked)' : 'Not configured'}
                            </span>
                        </div>
                        <div className="mt-1 text-slate-500">Secrets are never returned to the browser.</div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                        <div className="font-semibold text-cyan-300">V1.6.2 Matched Learning Study</div>
                        <div className="mt-1 text-slate-400">
                            Status: <span className="font-mono text-amber-200">{v18?.v162_status?.production_status ?? 'awaiting_authorization'}</span>
                        </div>
                        <div className="mt-1 text-slate-400">
                            Tasks: {(v18?.v162_status?.predeclared_tasks ?? ['EURUSD_H1', 'EURUSD_H4', 'XAUUSD_H4']).join(', ')}
                        </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                        <div className="font-semibold text-cyan-300">V1.7.3 Frozen Proposal Manifests</div>
                        <div className="mt-1 text-slate-400">
                            Manifests: <span className="font-mono text-slate-200">{v18?.v173_proposals?.total_manifests ?? 0}</span> ·
                            Arms: <span className="font-mono text-slate-200">{v18?.v173_proposals?.total_proposed_arms ?? 0}</span>
                        </div>
                        <div className="mt-1 text-slate-500">
                            Execution gated until explicit operator manifest approval.
                        </div>
                    </div>
                </div>
            </section>
        </div>
    );
}
