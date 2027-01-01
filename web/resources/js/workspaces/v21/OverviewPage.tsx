import React, { useMemo, useState } from 'react';
import { CandlestickChart } from '../../design-system/CandlestickChart';
import {
    IconActivity,
    IconAlert,
    IconBrain,
    IconCandles,
    IconDatabase,
    IconFlask,
    IconLock,
    IconShield,
} from '../../design-system/icons';
import { StatusBadge, TechnicalDetails } from '../../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type DashboardProps,
    type UiComplexityMode,
    type V19JournalEntry,
    type V19StatusPayload,
    type V21PageKey,
} from '../../design-system/types';
import {
    AutoTradingRequirementsModal,
    StartResearchDialog,
    TradeExplanationDrawer,
} from './ControlDialogs';

export type V21ControlActionFn = (
    control: 'power_ai' | 'data_gathering' | 'ai_research' | 'auto_trading' | 'account' | 'emergency_stop',
    action: string,
    extra?: Record<string, unknown>
) => Promise<void>;

function fmtDuration(sec: number | null | undefined): string {
    if (sec === null || sec === undefined || !Number.isFinite(sec)) return '—';
    const total = Math.max(0, Math.round(sec));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}m ${String(s).padStart(2, '0')}s`;
}

export default function OverviewPage({
    props,
    v19,
    uiMode,
    controlBusy,
    controlNotice,
    onControl,
    onNavigate,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    uiMode: UiComplexityMode;
    controlBusy: boolean;
    controlNotice: { tone: 'success' | 'warning' | 'error'; message: string } | null;
    onControl: V21ControlActionFn;
    onNavigate: (page: V21PageKey, tab?: string) => void;
}) {
    const [researchDialogOpen, setResearchDialogOpen] = useState(false);
    const [autoReqOpen, setAutoReqOpen] = useState(false);
    const [selectedTrade, setSelectedTrade] = useState<V19JournalEntry | null>(null);

    const v21 = v19?.v21_trader_workspace;
    const controls = v21?.controls;
    const acct = v19?.account;
    const acctMgmt = v21?.account_management;
    const quote = v19?.market_intelligence?.last_quote;

    const powerOn = Boolean(controls?.power_ai?.powered_on);
    const dgState = controls?.data_gathering?.state ?? 'OFF';
    const resCtrl = controls?.ai_research;
    const resState = (resCtrl?.state ?? 'OFF').toUpperCase();
    const resRunning = resState === 'QUEUED' || resState === 'RUNNING' || resState === 'REVIEWING';
    const resPaused = resState === 'PAUSED';
    const resFailed = resState === 'FAILED';
    const resBadgeLabel =
        resState === 'QUEUED'
            ? 'Queued'
            : resState === 'RUNNING'
            ? 'Researching'
            : resState === 'REVIEWING'
            ? 'Reviewing'
            : resState === 'PAUSED'
            ? 'Paused'
            : resState === 'COMPLETED'
            ? 'Completed'
            : resState === 'PARTIAL'
            ? 'Partial'
            : resState === 'FAILED'
            ? 'Failed'
            : resState === 'CANCELLED'
            ? 'Cancelled'
            : 'Standby';
    const resBadgeTone: 'success' | 'warning' | 'error' | 'info' | 'neutral' =
        resRunning
            ? 'info'
            : resPaused || resState === 'PARTIAL'
            ? 'warning'
            : resState === 'COMPLETED'
            ? 'success'
            : resFailed
            ? 'error'
            : 'neutral';
    const autoCtrl = controls?.auto_trading;

    const openPositions = useMemo(
        () => (v19?.positions ?? []).filter((p) => p.management_status !== 'CLOSED'),
        [v19?.positions]
    );

    const allocatedCapital = acctMgmt?.allocated_strategy_budget_usd ?? acct?.allocation?.allocated_strategy_budget ?? 10000;
    const pureAiBucket = v19?.trade_journal?.separated_performance?.native_demo_pure_ai;
    const todayRealizedAutonomous = pureAiBucket && pureAiBucket.trade_count > 0 ? pureAiBucket.realized_pnl : null;

    const latestTrades = useMemo(() => (v19?.trade_journal?.entries ?? []).slice(0, 4), [v19?.trade_journal?.entries]);
    const latestExperiment = props.experiments[0] ?? null;

    // Plain-English recent events (never raw technical event streams!)
    const meaningfulEvents = useMemo(() => {
        const out: Array<{ id: string; title: string; detail: string; time: string }> = [];
        for (const ev of props.auditEvents.slice(0, 12)) {
            const t = ev.event_type;
            let title = 'Laboratory update';
            let detail = 'Routine local safety verification recorded.';
            if (t.includes('emergency_stop')) {
                title = 'Emergency Stop updated';
                detail = 'Execution authority safety state was changed.';
            } else if (t.includes('startup') || t.includes('reconcil')) {
                title = 'Startup safety check completed';
                detail = 'Laboratory started in safe non-executing observation mode.';
            } else if (t.includes('account')) {
                title = 'MetaTrader 5 account verified';
                detail = `Connected account ${String(ev.context?.masked_login ?? acct?.masked_login ?? 'DEMO')} checked.`;
            } else if (t.includes('power_ai')) {
                title = 'Power AI state changed';
                detail = 'Local laboratory workers updated safely.';
            } else if (t.includes('data_gathering')) {
                title = 'Data Gathering updated';
                detail = 'Market observation collection state changed.';
            } else if (t.includes('ai_research') || t.includes('research')) {
                title = 'Research activity recorded';
                detail = 'Bounded historical research step logged locally.';
            } else if (t.includes('auto_trading')) {
                title = 'Auto Trading safeguard enforced';
                detail = 'Blocked unauthorized activation because requirements are unmet.';
            } else {
                continue;
            }
            out.push({
                id: ev.uuid,
                title,
                detail,
                time: ev.occurred_at ? formatUtcDate(ev.occurred_at) : 'Recent',
            });
            if (out.length >= 4) break;
        }
        return out;
    }, [props.auditEvents, acct?.masked_login]);

    const activeWarnings = v21?.plain_status?.active_warnings ?? [];

    return (
        <div className="space-y-5">
            {/* Instant feedback notice for operational control actions */}
            {controlNotice && (
                <div
                    role="status"
                    className="rounded-xl border px-4 py-2.5 text-xs font-semibold flex items-center justify-between gap-2"
                    style={{
                        background:
                            controlNotice.tone === 'success'
                                ? 'var(--success-bg)'
                                : controlNotice.tone === 'error'
                                ? 'var(--error-bg)'
                                : 'var(--warning-bg)',
                        borderColor:
                            controlNotice.tone === 'success'
                                ? 'var(--success-border)'
                                : controlNotice.tone === 'error'
                                ? 'var(--error-border)'
                                : 'var(--warning-border)',
                        color:
                            controlNotice.tone === 'success'
                                ? 'var(--success)'
                                : controlNotice.tone === 'error'
                                ? 'var(--error)'
                                : 'var(--warning)',
                    }}
                >
                    <span>{controlNotice.message}</span>
                </div>
            )}

            {/* ROW 1 — FOUR PRIMARY OPERATIONAL CONTROLS (Section 9 & 10) */}
            <section aria-label="Primary operational controls">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
                    {/* 1. Power AI */}
                    <div className="cf-card p-4 flex flex-col justify-between gap-3">
                        <div className="flex items-start justify-between gap-2">
                            <div className="flex items-center gap-2">
                                <span
                                    className="flex h-8 w-8 items-center justify-center rounded-lg"
                                    style={{ background: powerOn ? 'var(--success-bg)' : 'var(--bg-surface-2)', color: powerOn ? 'var(--success)' : 'var(--text-muted)' }}
                                >
                                    <IconActivity size={16} />
                                </span>
                                <div>
                                    <h1 className="text-sm font-extrabold leading-tight m-0" style={{ color: 'var(--text-primary)' }}>
                                        Power AI
                                    </h1>
                                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        Local laboratory
                                    </div>
                                </div>
                            </div>
                            <StatusBadge
                                label={powerOn ? 'Observing' : 'Off'}
                                tone={powerOn ? 'success' : 'neutral'}
                                compact
                            />
                        </div>
                        <p className="text-xs leading-snug m-0" style={{ color: 'var(--text-secondary)' }}>
                            {powerOn
                                ? 'Running in safe observation mode. Broker execution stays disabled.'
                                : 'Start local services and enter safe observation-only mode.'}
                        </p>
                        <div className="flex items-center gap-2">
                            {powerOn ? (
                                <button
                                    type="button"
                                    disabled={controlBusy}
                                    onClick={() => void onControl('power_ai', 'stop')}
                                    className="cf-btn cf-btn-outline w-full text-xs font-bold py-2 min-h-0"
                                >
                                    Stop Laboratory
                                </button>
                            ) : (
                                <button
                                    type="button"
                                    disabled={controlBusy}
                                    onClick={() => void onControl('power_ai', 'start')}
                                    className="cf-btn cf-btn-primary w-full text-xs font-bold py-2 min-h-0"
                                >
                                    Start CONFLUENCE AI
                                </button>
                            )}
                        </div>
                    </div>

                    {/* 2. Data Gathering */}
                    <div className="cf-card p-4 flex flex-col justify-between gap-3">
                        <div className="flex items-start justify-between gap-2">
                            <div className="flex items-center gap-2">
                                <span
                                    className="flex h-8 w-8 items-center justify-center rounded-lg"
                                    style={{
                                        background: dgState === 'COLLECTING' ? 'var(--success-bg)' : 'var(--bg-surface-2)',
                                        color: dgState === 'COLLECTING' ? 'var(--success)' : 'var(--text-muted)',
                                    }}
                                >
                                    <IconDatabase size={16} />
                                </span>
                                <div>
                                    <h2 className="text-sm font-extrabold leading-tight m-0" style={{ color: 'var(--text-primary)' }}>
                                        Data Gathering
                                    </h2>
                                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        XAUUSD · {props.overview.datasets_validated} validated sets
                                    </div>
                                </div>
                            </div>
                            <StatusBadge
                                label={controls?.data_gathering?.plain_status?.label ?? dgState}
                                tone={
                                    dgState === 'COLLECTING'
                                        ? 'success'
                                        : dgState === 'PAUSED' || dgState === 'DATA_QUALITY_ISSUE'
                                        ? 'warning'
                                        : dgState === 'WAITING_FOR_MARKET'
                                        ? 'info'
                                        : 'neutral'
                                }
                                compact
                            />
                        </div>
                        <p className="text-xs leading-snug m-0" style={{ color: 'var(--text-secondary)' }}>
                            {controls?.data_gathering?.reason ??
                                'Read-only gold market observation. Sealed holdout archives stay locked.'}
                        </p>
                        <div className="flex items-center gap-1.5">
                            {dgState !== 'COLLECTING' ? (
                                <button
                                    type="button"
                                    disabled={controlBusy}
                                    onClick={() => void onControl('data_gathering', 'start')}
                                    className="cf-btn cf-btn-primary flex-1 text-xs font-bold py-2 min-h-0"
                                >
                                    Start Gathering
                                </button>
                            ) : (
                                <>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('data_gathering', 'pause')}
                                        className="cf-btn cf-btn-outline flex-1 text-xs font-bold py-2 min-h-0"
                                    >
                                        Pause
                                    </button>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('data_gathering', 'stop')}
                                        className="cf-btn cf-btn-outline flex-1 text-xs font-bold py-2 min-h-0"
                                    >
                                        Stop
                                    </button>
                                </>
                            )}
                        </div>
                    </div>

                    {/* 3. AI Research */}
                    <div className="cf-card p-4 flex flex-col justify-between gap-3">
                        <div className="flex items-start justify-between gap-2">
                            <div className="flex items-center gap-2">
                                <span
                                    className="flex h-8 w-8 items-center justify-center rounded-lg"
                                    style={{
                                        background: resRunning ? 'var(--info-bg)' : 'var(--bg-surface-2)',
                                        color: resRunning ? 'var(--info)' : 'var(--text-muted)',
                                    }}
                                >
                                    <IconFlask size={16} />
                                </span>
                                <div>
                                    <h2 className="text-sm font-extrabold leading-tight m-0" style={{ color: 'var(--text-primary)' }}>
                                        AI Research
                                    </h2>
                                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        {resRunning || resPaused
                                            ? `${resCtrl?.completed_evaluations ?? 0}/${resCtrl?.planned_evaluations ?? 0} evals · ${fmtDuration(resCtrl?.remaining_seconds)} left`
                                            : resCtrl?.completed_backtests
                                            ? `${resCtrl.completed_evaluations}/${resCtrl.planned_evaluations} evals (${resCtrl.completed_backtests} runs)`
                                            : 'Local deterministic default'}
                                    </div>
                                </div>
                            </div>
                            <StatusBadge label={resBadgeLabel} tone={resBadgeTone} compact />
                        </div>
                        <p
                            className="text-xs leading-snug m-0 truncate"
                            style={{ color: resFailed ? 'var(--error)' : 'var(--text-secondary)' }}
                            title={resCtrl?.worker_error ?? resCtrl?.latest_activity ?? resCtrl?.objective?.split(/\r?\n/)[0] ?? undefined}
                        >
                            {resFailed
                                ? resCtrl?.worker_error ?? 'Research session failed — open AI Laboratory for details.'
                                : resRunning || resPaused
                                ? resCtrl?.current_strategy
                                    ? `Evaluating ${resCtrl.current_strategy}…`
                                    : resCtrl?.latest_activity ?? resCtrl?.objective?.split(/\r?\n/)[0] ?? 'Evaluating XAUUSD candidate rules.'
                                : resCtrl?.outcome_summary ?? 'Run timed research (5m–60m) with strict validation rules.'}
                        </p>
                        <div className="flex items-center gap-1.5">
                            {!resRunning && !resPaused ? (
                                <button
                                    type="button"
                                    disabled={controlBusy}
                                    onClick={() => setResearchDialogOpen(true)}
                                    className="cf-btn cf-btn-primary w-full text-xs font-bold py-2 min-h-0"
                                >
                                    Start Research
                                </button>
                            ) : (
                                <>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('ai_research', resPaused ? 'resume' : 'pause')}
                                        className="cf-btn cf-btn-outline flex-1 text-xs font-bold py-2 min-h-0"
                                    >
                                        {resPaused ? 'Resume' : 'Pause'}
                                    </button>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('ai_research', 'stop')}
                                        className="cf-btn cf-btn-outline flex-1 text-xs font-bold py-2 min-h-0"
                                    >
                                        Stop
                                    </button>
                                </>
                            )}
                        </div>
                    </div>

                    {/* 4. Auto Trading (Strictly Disabled Whenever Requirements Unmet) */}
                    <div
                        className="cf-card p-4 flex flex-col justify-between gap-3"
                        style={{ background: 'var(--bg-surface-2)' }}
                    >
                        <div className="flex items-start justify-between gap-2">
                            <div className="flex items-center gap-2">
                                <span
                                    className="flex h-8 w-8 items-center justify-center rounded-lg"
                                    style={{ background: 'var(--disabled-bg)', color: 'var(--disabled-text)' }}
                                >
                                    <IconLock size={16} />
                                </span>
                                <div>
                                    <h2 className="text-sm font-extrabold leading-tight m-0" style={{ color: 'var(--text-primary)' }}>
                                        Auto Trading
                                    </h2>
                                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        Bounded XAUUSD demo
                                    </div>
                                </div>
                            </div>
                            <StatusBadge
                                label={autoCtrl?.status_label ?? 'Unavailable'}
                                tone={autoCtrl?.available ? 'success' : 'warning'}
                                compact
                            />
                        </div>
                        <p className="text-xs leading-snug m-0" style={{ color: 'var(--text-secondary)' }}>
                            {autoCtrl?.primary_reason ?? 'No validated XAUUSD strategy is currently available.'}
                        </p>
                        <button
                            type="button"
                            onClick={() => setAutoReqOpen(true)}
                            className="cf-btn cf-btn-outline w-full text-xs font-bold py-2 min-h-0"
                        >
                            View Requirements
                        </button>
                    </div>
                </div>
            </section>

            {/* ROW 2 — FOUR ESSENTIAL ACCOUNT METRICS (Section 10) */}
            <section aria-label="Essential account metrics">
                <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                    <button
                        type="button"
                        onClick={() => onNavigate('settings', 'account')}
                        className="cf-card p-4 text-left transition hover:border-[var(--accent)] cursor-pointer"
                    >
                        <div className="text-xs font-semibold" style={{ color: 'var(--text-muted)' }}>
                            Allocated Capital
                        </div>
                        <div className="mt-1.5 text-xl sm:text-2xl font-extrabold tabular-nums" style={{ color: 'var(--accent)' }}>
                            {formatMoney(allocatedCapital)}
                        </div>
                        <div className="mt-1 text-[11px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                            {acct?.balance !== null && acct?.balance !== undefined
                                ? `Broker demo balance: ${formatMoney(acct.balance)}`
                                : 'Capped strategy allocation'}
                        </div>
                    </button>

                    <button
                        type="button"
                        onClick={() => onNavigate('performance')}
                        className="cf-card p-4 text-left transition hover:border-[var(--accent)] cursor-pointer"
                    >
                        <div className="text-xs font-semibold" style={{ color: 'var(--text-muted)' }}>
                            Today&apos;s Realized Demo P&amp;L
                        </div>
                        <div
                            className="mt-1.5 text-xl sm:text-2xl font-extrabold tabular-nums"
                            style={{
                                color:
                                    todayRealizedAutonomous === null
                                        ? 'var(--text-primary)'
                                        : todayRealizedAutonomous >= 0
                                        ? 'var(--pnl-pos)'
                                        : 'var(--pnl-neg)',
                            }}
                        >
                            {todayRealizedAutonomous !== null ? formatMoney(todayRealizedAutonomous, true) : '—'}
                        </div>
                        <div className="mt-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            {todayRealizedAutonomous !== null ? 'Autonomous demo trades' : 'No autonomous demo trades yet'}
                        </div>
                    </button>

                    <button
                        type="button"
                        onClick={() => onNavigate('trading', 'positions')}
                        className="cf-card p-4 text-left transition hover:border-[var(--accent)] cursor-pointer"
                    >
                        <div className="text-xs font-semibold" style={{ color: 'var(--text-muted)' }}>
                            Floating Demo P&amp;L
                        </div>
                        <div
                            className="mt-1.5 text-xl sm:text-2xl font-extrabold tabular-nums"
                            style={{
                                color:
                                    Number(acct?.floating_pnl ?? 0) > 0
                                        ? 'var(--pnl-pos)'
                                        : Number(acct?.floating_pnl ?? 0) < 0
                                        ? 'var(--pnl-neg)'
                                        : 'var(--text-primary)',
                            }}
                        >
                            {acct?.floating_pnl !== null && acct?.floating_pnl !== undefined
                                ? formatMoney(acct.floating_pnl, true)
                                : '$0.00'}
                        </div>
                        <div className="mt-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            {acct?.connected ? 'Live MT5 demo equity' : 'MT5 disconnected'}
                        </div>
                    </button>

                    <button
                        type="button"
                        onClick={() => onNavigate('trading', 'positions')}
                        className="cf-card p-4 text-left transition hover:border-[var(--accent)] cursor-pointer"
                    >
                        <div className="text-xs font-semibold" style={{ color: 'var(--text-muted)' }}>
                            Open Positions
                        </div>
                        <div className="mt-1.5 text-xl sm:text-2xl font-extrabold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                            {openPositions.length}
                        </div>
                        <div className="mt-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            {openPositions.length > 0 ? 'Click to monitor in Trading' : 'No open XAUUSD exposure'}
                        </div>
                    </button>
                </div>
            </section>

            {/* ROW 3 — MAIN TRADING WORKSPACE (67% Gold Chart + 33% Plain-English AI Activity) */}
            <section className="grid grid-cols-1 gap-4 xl:grid-cols-12" aria-label="Gold chart and AI activity">
                <div className="xl:col-span-8 min-w-0">
                    <CandlestickChart
                        frames={v19?.market_intelligence?.frames}
                        quarantinedFrames={v19?.market_intelligence?.quarantined_frames}
                        bid={quote?.bid}
                        ask={quote?.ask}
                        spreadPoints={quote?.spread_points}
                        positions={v19?.positions ?? []}
                        journalEntries={v19?.trade_journal?.entries ?? []}
                        initialTimeframe="M15"
                        height={365}
                        compact
                    />
                </div>

                <div className="xl:col-span-4 flex flex-col gap-3 min-w-0">
                    {/* AI Trader Card */}
                    <div className="cf-card p-4">
                        <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                                <IconCandles size={16} />
                                <h2 className="text-sm font-extrabold m-0" style={{ color: 'var(--text-primary)' }}>
                                    AI Trader
                                </h2>
                            </div>
                            <StatusBadge
                                label={acct?.connected ? 'Observing XAUUSD' : 'Waiting for MT5'}
                                tone={acct?.connected ? 'info' : 'neutral'}
                                compact
                            />
                        </div>
                        <p className="mt-2.5 text-xs leading-relaxed m-0" style={{ color: 'var(--text-secondary)' }}>
                            {acct?.connected
                                ? 'The system is monitoring gold prices in real time. Automatic trading is unavailable because no XAUUSD strategy has passed statistical qualification yet.'
                                : 'Waiting for MetaTrader 5 bridge connection. Historical research and backtesting remain available offline.'}
                        </p>
                        {uiMode === 'advanced' && v19 && (
                            <div className="mt-2.5 pt-2.5 border-t text-[11px] font-mono space-y-1" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                <div>Mode: {v19.operating_mode} · Engine A: {v19.engine_a_lifecycle?.lifecycle_state ?? 'STOPPED'}</div>
                                <div>Boot ID: {v19.mql5_bridge?.ea_boot_id ?? 'none'}</div>
                            </div>
                        )}
                    </div>

                    {/* AI Researcher Card */}
                    <div className="cf-card p-4">
                        <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                                <IconBrain size={16} />
                                <h2 className="text-sm font-extrabold m-0" style={{ color: 'var(--text-primary)' }}>
                                    AI Researcher
                                </h2>
                            </div>
                            <StatusBadge label={resBadgeLabel} tone={resBadgeTone} compact />
                        </div>
                        <p className="mt-2.5 text-xs leading-relaxed m-0" style={{ color: resFailed ? 'var(--error)' : 'var(--text-secondary)' }}>
                            {resFailed
                                ? resCtrl?.worker_error ?? 'Last research session failed before completing evaluations.'
                                : resRunning
                                ? `${resCtrl?.current_strategy ? `Evaluating ${resCtrl.current_strategy}` : resCtrl?.objective ?? 'Comparing gold strategy candidates.'} (${resCtrl?.completed_evaluations ?? 0}/${resCtrl?.planned_evaluations ?? 0} evals · ${resCtrl?.completed_backtests ?? 0} backtests)`
                                : resPaused
                                ? `Research session paused at ${resCtrl?.completed_evaluations ?? 0} of ${resCtrl?.planned_evaluations ?? 0} evaluations. Resume whenever ready.`
                                : resCtrl?.outcome_summary
                                ? resCtrl.outcome_summary
                                : `Waiting for you to start a research session. ${props.overview.memory_entries_total} research findings and ${props.overview.backtests_completed} backtests preserved locally.`}
                        </p>
                        {(resRunning || resPaused) && (
                            <div className="mt-3">
                                <div className="h-1.5 w-full rounded-full overflow-hidden" style={{ background: 'var(--bg-surface-2)' }}>
                                    <div
                                        className="h-full rounded-full transition-all"
                                        style={{
                                            width: `${Math.min(100, Math.round(((resCtrl?.completed_evaluations ?? 0) / Math.max(1, resCtrl?.planned_evaluations ?? 1)) * 100))}%`,
                                            background: 'var(--accent)',
                                        }}
                                    />
                                </div>
                            </div>
                        )}
                    </div>

                    {/* Attention Needed Card (Plain English with expandable technical detail) */}
                    <div className="cf-card p-4 flex-1">
                        <div className="flex items-center justify-between gap-2 mb-2">
                            <div className="flex items-center gap-2">
                                <IconAlert size={16} />
                                <h2 className="text-sm font-extrabold m-0" style={{ color: 'var(--text-primary)' }}>
                                    Needs Attention
                                </h2>
                            </div>
                            <span className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>
                                {activeWarnings.length} item{activeWarnings.length === 1 ? '' : 's'}
                            </span>
                        </div>
                        {activeWarnings.length === 0 ? (
                            <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>
                                No immediate blockers detected.
                            </p>
                        ) : (
                            <div className="space-y-2">
                                {activeWarnings.slice(0, 2).map((w) => (
                                    <div key={w.internal_code} className="cf-card-soft p-2.5 text-xs">
                                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>{w.label}</div>
                                        <p className="mt-1 mb-0 text-[11px] leading-snug" style={{ color: 'var(--text-secondary)' }}>
                                            {w.what_happened}
                                        </p>
                                        <p className="mt-1 mb-0 text-[11px] font-semibold" style={{ color: 'var(--accent)' }}>
                                            Action: {w.operator_action}
                                        </p>
                                        {uiMode === 'advanced' && (
                                            <TechnicalDetails summary={`Technical details (${w.internal_code})`}>
                                                {w.technical_detail}
                                            </TechnicalDetails>
                                        )}
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                </div>
            </section>

            {/* ROW 4 — RECENT ACTIVITY (Trades, Meaningful Events, Last Research Result) */}
            <section className="grid grid-cols-1 gap-4 lg:grid-cols-3" aria-label="Recent activity">
                {/* Latest Completed Trades */}
                <div className="cf-card p-4">
                    <div className="flex items-center justify-between gap-2 mb-3">
                        <h2 className="text-sm font-extrabold m-0" style={{ color: 'var(--text-primary)' }}>
                            Latest Completed Trades
                        </h2>
                        <button
                            type="button"
                            onClick={() => onNavigate('trading', 'history')}
                            className="text-xs font-bold cursor-pointer"
                            style={{ color: 'var(--accent)' }}
                        >
                            View All
                        </button>
                    </div>
                    {latestTrades.length === 0 ? (
                        <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>
                            No demo trades recorded yet.
                        </p>
                    ) : (
                        <div className="space-y-2">
                            {latestTrades.map((tr) => {
                                const pnl = tr.after_exit?.net_realized_pnl ?? tr.after_exit?.realized_pnl;
                                const isInfra = Boolean(tr.after_exit?.infrastructure_test_trade);
                                return (
                                    <button
                                        key={tr.journal_id}
                                        type="button"
                                        onClick={() => setSelectedTrade(tr)}
                                        className="cf-card-soft w-full p-2.5 text-left transition hover:border-[var(--accent)] cursor-pointer flex items-center justify-between gap-2"
                                    >
                                        <div className="min-w-0">
                                            <div className="flex items-center gap-1.5 text-xs font-bold">
                                                <span>{tr.symbol} {tr.before_entry.intended_direction}</span>
                                                {isInfra && <StatusBadge label="Infra Test" tone="warning" compact />}
                                            </div>
                                            <div className="text-[11px] truncate" style={{ color: 'var(--text-muted)' }}>
                                                {tr.after_exit?.exit_reason ? tr.after_exit.exit_reason.replace(/_/g, ' ') : tr.status}
                                            </div>
                                        </div>
                                        <span
                                            className="font-mono text-xs font-bold tabular-nums shrink-0"
                                            style={{ color: Number(pnl ?? 0) >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                        >
                                            {formatMoney(pnl, true)}
                                        </span>
                                    </button>
                                );
                            })}
                        </div>
                    )}
                </div>

                {/* Recent Meaningful System Events */}
                <div className="cf-card p-4">
                    <div className="flex items-center justify-between gap-2 mb-3">
                        <h2 className="text-sm font-extrabold m-0" style={{ color: 'var(--text-primary)' }}>
                            Recent System Events
                        </h2>
                        <button
                            type="button"
                            onClick={() => onNavigate('settings', 'diagnostics')}
                            className="text-xs font-bold cursor-pointer"
                            style={{ color: 'var(--accent)' }}
                        >
                            View All
                        </button>
                    </div>
                    {meaningfulEvents.length === 0 ? (
                        <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>
                            No recent system events yet.
                        </p>
                    ) : (
                        <div className="space-y-2">
                            {meaningfulEvents.map((ev) => (
                                <div key={ev.id} className="cf-card-soft p-2.5 text-xs">
                                    <div className="flex items-center justify-between gap-2">
                                        <strong style={{ color: 'var(--text-primary)' }}>{ev.title}</strong>
                                        <span className="text-[10px] font-mono shrink-0" style={{ color: 'var(--text-muted)' }}>
                                            {ev.time.slice(5, 16)}
                                        </span>
                                    </div>
                                    <p className="mt-0.5 mb-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        {ev.detail}
                                    </p>
                                </div>
                            ))}
                        </div>
                    )}
                </div>

                {/* Last Research Result */}
                <div className="cf-card p-4">
                    <div className="flex items-center justify-between gap-2 mb-3">
                        <h2 className="text-sm font-extrabold m-0" style={{ color: 'var(--text-primary)' }}>
                            Last Research Result
                        </h2>
                        <button
                            type="button"
                            onClick={() => onNavigate('laboratory', 'research')}
                            className="text-xs font-bold cursor-pointer"
                            style={{ color: 'var(--accent)' }}
                        >
                            View All
                        </button>
                    </div>
                    {(resCtrl?.history?.length ?? 0) > 0 ? (
                        (() => {
                            const lastSess = resCtrl!.history[resCtrl!.history.length - 1];
                            return (
                                <div className="cf-card-soft p-3 space-y-2 text-xs">
                                    <div className="flex items-center justify-between gap-2">
                                        <strong className="truncate" style={{ color: 'var(--text-primary)' }}>
                                            {lastSess.objective ?? lastSess.session_id}
                                        </strong>
                                        <StatusBadge label={lastSess.status.replace(/_/g, ' ')} tone={lastSess.status === 'completed' ? 'success' : lastSess.status === 'failed' ? 'error' : 'info'} compact />
                                    </div>
                                    <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono tabular-nums" style={{ color: 'var(--text-secondary)' }}>
                                        <span>XAUUSD · {lastSess.preset} ({lastSess.target_duration_minutes}m)</span>
                                        <span>{lastSess.completed_evaluations}/{lastSess.planned_evaluations ?? lastSess.completed_evaluations} evals</span>
                                        {lastSess.completed_backtests ? <span>{lastSess.completed_backtests} backtests</span> : null}
                                    </div>
                                    <p className="m-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        {lastSess.outcome_summary ?? 'Open AI Laboratory -> Research to inspect the full session report.'}
                                    </p>
                                </div>
                            );
                        })()
                    ) : latestExperiment ? (
                        <div className="cf-card-soft p-3 space-y-2 text-xs">
                            <div className="flex items-center justify-between gap-2">
                                <strong className="truncate" style={{ color: 'var(--text-primary)' }}>
                                    {latestExperiment.name}
                                </strong>
                                <StatusBadge label={latestExperiment.status} tone={latestExperiment.status === 'completed' ? 'info' : 'warning'} compact />
                            </div>
                            <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono tabular-nums" style={{ color: 'var(--text-secondary)' }}>
                                <span>{latestExperiment.dataset?.symbol ?? 'XAUUSD'} {latestExperiment.dataset?.timeframe ?? 'H1'}</span>
                                {latestExperiment.latest_run && (
                                    <>
                                        <span>Net: {formatMoney(latestExperiment.latest_run.net_profit, true)}</span>
                                        <span>Trades: {latestExperiment.latest_run.trade_count}</span>
                                    </>
                                )}
                            </div>
                            <p className="m-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                Strategy qualification: No validated XAUUSD candidate ready for automatic demo trading.
                            </p>
                        </div>
                    ) : (
                        <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>
                            No completed research runs yet. Click Start Research above to begin.
                        </p>
                    )}
                </div>
            </section>

            {/* Shared Dialogs & Drawers */}
            <StartResearchDialog
                open={researchDialogOpen}
                busy={controlBusy}
                hybridReadiness={resCtrl?.hybrid_readiness}
                onClose={() => setResearchDialogOpen(false)}
                onStart={async (payload) => {
                    await onControl('ai_research', 'start', payload);
                }}
            />
            <AutoTradingRequirementsModal
                open={autoReqOpen}
                onClose={() => setAutoReqOpen(false)}
                autoTrading={autoCtrl}
            />
            <TradeExplanationDrawer entry={selectedTrade} onClose={() => setSelectedTrade(null)} />
        </div>
    );
}
