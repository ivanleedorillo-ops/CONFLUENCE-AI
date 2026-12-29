import React, { useMemo, useState } from 'react';
import {
    IconActivity,
    IconAlert,
    IconBrain,
    IconCandles,
    IconCheck,
    IconChevronDown,
    IconChevronRight,
    IconClock,
    IconDatabase,
    IconFlask,
    IconLayers,
    IconShield,
    IconUsers,
} from '../design-system/icons';
import {
    MetricCard,
    PageHeader,
    SectionHeader,
    StatusBadge,
    badgeToneFromSystemStatus,
} from '../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type DashboardProps,
    type V19StatusPayload,
    type WorkspaceKey,
} from '../design-system/types';

export default function OverviewWorkspace({
    props,
    v19,
    onNavigate,
    lastFetchedUtc,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    onNavigate: (page: WorkspaceKey) => void;
    lastFetchedUtc: string | null;
}) {
    const [showOnboarding, setShowOnboarding] = useState(true);

    const acct = v19?.account;
    const bridge = v19?.mql5_bridge;
    const clock = v19?.clock_integrity;
    const readiness = v19?.phase18_readiness;
    const engineA = v19?.dual_engine_health.engine_a as Record<string, unknown> | undefined;
    const engineB = v19?.dual_engine_health.engine_b as Record<string, unknown> | undefined;
    const budgetAcc = props.labState.worker.budget?.accounting;

    const openPositionsCount = useMemo(
        () => (v19?.positions ?? []).filter((p) => p.management_status !== 'CLOSED').length,
        [v19?.positions]
    );

    const eligibleMemoryCount = useMemo(() => {
        const fromAdaptive = props.adaptiveOverview?.memory_summary?.verified_hypothesis_eligible_count;
        if (typeof fromAdaptive === 'number') return fromAdaptive;
        return props.researchMemory.filter(
            (m) => !m.is_holdout_result && !m.derived_from_holdout && m.evidence_classification !== 'quarantined_legacy'
        ).length;
    }, [props.adaptiveOverview, props.researchMemory]);

    const quarantinedMemoryCount = Math.max(0, props.overview.memory_entries_total - eligibleMemoryCount);
    const totalBars = props.overview.total_historical_bars ?? props.marketLibrary.total_historical_bars ?? 0;
    const pendingProposals =
        (props.labState.worker.memory_growth?.pending_proposals ?? 0) +
        (v19?.v173_proposals.total_manifests ?? 0);

    // 10-step Guided Operator Onboarding derived strictly from live backend state (Phase 16)
    const onboardingSteps = useMemo(() => {
        const eaAttached = Boolean(bridge?.heartbeat_present && bridge?.heartbeat_fresh);
        const demoVerified = Boolean(readiness?.checks?.['1_account_authoritatively_demo']);
        const clockPassed = Boolean(clock?.gate_passed);
        const hasAllocation = Boolean((acct?.allocation.allocated_strategy_budget ?? 0) > 0);
        const hasOpenTrades = openPositionsCount > 0;
        const hasJournalReviews = (v19?.trade_journal.entries.length ?? 0) > 0 || props.overview.backtests_completed > 0;
        return [
            { step: 1, title: 'Start local laboratory', done: props.systemHealth.database_connected && props.systemHealth.python_venv_available, page: 'health' as WorkspaceKey },
            { step: 2, title: 'Connect MT5 terminal', done: Boolean(acct?.connected), page: 'terminal' as WorkspaceKey },
            { step: 3, title: 'Attach CONFLUENCE AI bridge', done: eaAttached, page: 'terminal' as WorkspaceKey },
            { step: 4, title: 'Verify DEMO account', done: demoVerified, page: 'risk' as WorkspaceKey },
            { step: 5, title: 'Verify market clock & feed', done: clockPassed, page: 'risk' as WorkspaceKey },
            { step: 6, title: 'Configure allocated capital', done: hasAllocation, page: 'risk' as WorkspaceKey },
            { step: 7, title: 'Review risk & readiness', done: Boolean(readiness && (readiness.passed_count ?? 0) >= 8), page: 'risk' as WorkspaceKey },
            { step: 8, title: 'Request demo authorization', done: Boolean(v19?.demo_execution_currently_active), page: 'terminal' as WorkspaceKey },
            { step: 9, title: 'Monitor native MT5 activity', done: hasOpenTrades || Boolean(v19?.demo_execution_currently_active), page: 'positions' as WorkspaceKey },
            { step: 10, title: 'Review research & outcomes', done: hasJournalReviews, page: 'memory' as WorkspaceKey },
        ];
    }, [acct, bridge, clock, openPositionsCount, props.overview.backtests_completed, props.systemHealth, readiness, v19]);

    const completedOnboarding = onboardingSteps.filter((s) => s.done).length;
    const nextActionGate = (readiness?.gates_detailed ?? []).find((g) => g.status !== 'pass');

    const recentVerifiedFindings = useMemo(
        () =>
            props.researchMemory
                .filter((m) => !m.is_holdout_result && !m.derived_from_holdout && m.summary)
                .slice(0, 4),
        [props.researchMemory]
    );

    const quote = v19?.market_intelligence.last_quote;

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Command Center"
                title="Unified Intelligence"
                italicAccent="Overview"
                subtitle="Live operational status across your local MT5 demo bridge, deterministic risk governance, dual-engine monitor, and persistent historical research memory."
                actions={
                    <>
                        <button type="button" onClick={() => onNavigate('terminal')} className="cf-btn cf-btn-primary">
                            <IconCandles size={16} />
                            <span>Open Trading Terminal</span>
                        </button>
                        <button type="button" onClick={() => onNavigate('risk')} className="cf-btn cf-btn-outline">
                            <IconShield size={16} />
                            <span>
                                Readiness ({readiness?.passed_count ?? 0}/{readiness?.total_gates ?? 10})
                            </span>
                        </button>
                    </>
                }
            />

            {/* Editorial Botanical Insight Banner — Answers the 9 key operator questions at a glance */}
            <section className="cf-insight-banner p-5 sm:p-6">
                <div className="flex flex-wrap items-start justify-between gap-4">
                    <div className="max-w-3xl">
                        <div className="flex flex-wrap items-center gap-2 mb-2">
                            <span
                                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-bold"
                                style={{ background: 'rgba(255,255,255,0.14)', color: 'var(--accent-gold)' }}
                            >
                                <IconActivity size={13} />
                                {v19?.operating_mode?.replace(/_/g, ' ') ?? 'HISTORICAL RESEARCH'}
                            </span>
                            <span
                                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                                style={{ background: 'rgba(255,255,255,0.10)', color: 'var(--bg-insight-heading)' }}
                            >
                                {acct?.connected
                                    ? `MT5 ${acct.trade_mode} Connected (${acct.masked_login ?? '****'})`
                                    : 'MT5 Disconnected'}
                            </span>
                            <span
                                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                                style={{ background: 'rgba(255,255,255,0.10)', color: 'var(--bg-insight-heading)' }}
                            >
                                {v19?.demo_execution_currently_active
                                    ? 'Demo Execution Authorized'
                                    : 'Execution Disabled (Safe Default)'}
                            </span>
                            {v19?.engine_a_lifecycle?.lifecycle_state && (
                                <span
                                    className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-mono font-semibold"
                                    style={{ background: 'rgba(255,255,255,0.10)', color: 'var(--bg-insight-heading)' }}
                                >
                                    Engine A: {v19.engine_a_lifecycle.lifecycle_state} · Engine B: {v19.engine_b_runtime?.workload_state ?? 'IDLE'}
                                </span>
                            )}
                            {v19?.strategy_eligibility && (
                                <span
                                    className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                                    style={{ background: 'rgba(255,255,255,0.10)', color: 'var(--accent-gold)' }}
                                >
                                    {v19.strategy_eligibility.eligibility_status.replace(/_/g, ' ')}
                                </span>
                            )}
                            {v19?.resource_guard?.ram_used_pct !== null && v19?.resource_guard?.ram_used_pct !== undefined && (
                                <span
                                    className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-mono"
                                    style={{ background: 'rgba(255,255,255,0.08)', color: 'var(--bg-insight-text)' }}
                                >
                                    RAM {v19.resource_guard.ram_used_pct}% ({v19.resource_guard.pressure_level})
                                </span>
                            )}
                        </div>
                        <h2 className="font-editorial text-xl sm:text-2xl break-words" style={{ color: 'var(--bg-insight-heading)' }}>
                            {nextActionGate
                                ? `Next Operator Gate: ${nextActionGate.human_name}`
                                : 'All ten activation gates passed — ready for explicit operator review'}
                        </h2>
                        <p className="mt-1.5 text-sm leading-relaxed break-words" style={{ color: 'var(--bg-insight-text)' }}>
                            {nextActionGate?.required_next_action ??
                                nextActionGate?.failure_reason ??
                                'Account isolation, risk limits, EA bridge, and research storage are healthy. Real-money execution remains permanently prohibited.'}
                        </p>
                    </div>
                    <div className="flex flex-col items-end gap-2">
                        <button
                            type="button"
                            onClick={() => onNavigate('risk')}
                            className="cf-btn text-xs font-bold"
                            style={{ background: 'var(--accent-gold)', color: '#14241c' }}
                        >
                            Inspect All 10 Gates
                        </button>
                        <span className="font-mono text-[11px] opacity-80">
                            Updated: {lastFetchedUtc ? formatUtcDate(lastFetchedUtc) : 'Connecting…'}
                        </span>
                    </div>
                </div>
            </section>

            {/* Collapsible 10-Step Guided Operator Onboarding (Phase 16) */}
            <section className="cf-card p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <button
                        type="button"
                        onClick={() => setShowOnboarding((v) => !v)}
                        className="flex items-center gap-2 text-left cursor-pointer"
                        aria-expanded={showOnboarding}
                    >
                        {showOnboarding ? <IconChevronDown size={16} /> : <IconChevronRight size={16} />}
                        <span className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                            Operator Readiness Sequence
                        </span>
                        <StatusBadge
                            label={`${completedOnboarding} / ${onboardingSteps.length} complete`}
                            tone={completedOnboarding >= 7 ? 'success' : 'info'}
                            compact
                        />
                    </button>
                    <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
                        Progress derived automatically from live backend checks
                    </span>
                </div>
                {showOnboarding && (
                    <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
                        {onboardingSteps.map((s) => (
                            <button
                                key={s.step}
                                type="button"
                                onClick={() => onNavigate(s.page)}
                                className="cf-card-soft flex items-center gap-2.5 px-3 py-2.5 text-left transition hover:border-[var(--accent)] cursor-pointer"
                            >
                                <span
                                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold"
                                    style={{
                                        background: s.done ? 'var(--success-bg)' : 'var(--bg-surface)',
                                        color: s.done ? 'var(--success)' : 'var(--text-muted)',
                                        border: `1px solid ${s.done ? 'var(--success-border)' : 'var(--border-subtle)'}`,
                                    }}
                                >
                                    {s.done ? <IconCheck size={13} /> : s.step}
                                </span>
                                <span
                                    className="text-xs font-semibold leading-snug"
                                    style={{ color: s.done ? 'var(--text-primary)' : 'var(--text-muted)' }}
                                >
                                    {s.title}
                                </span>
                            </button>
                        ))}
                    </div>
                )}
            </section>

            {/* Account Summary — Strictly separating Broker Balance from Allocated Strategy Capital */}
            <section>
                <SectionHeader
                    title="Account & Capital Allocation Summary"
                    subtitle="Full MT5 demo balance is strictly separated from your capped strategy allocation budget."
                    actions={
                        <StatusBadge
                            label={acct?.connected ? `${acct.trade_mode} · ${acct.broker_server ?? 'MT5'}` : 'Disconnected'}
                            tone={acct?.connected ? (acct.trade_mode === 'REAL' ? 'error' : 'success') : 'neutral'}
                        />
                    }
                />
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <MetricCard
                        label="Actual MT5 Balance"
                        value={acct?.balance !== null && acct?.balance !== undefined ? formatMoney(acct.balance) : 'Disconnected'}
                        sublabel={acct?.masked_login ? `Account ${acct.masked_login} (${acct.margin_mode ?? 'MT5'})` : 'Attach EA bridge to read'}
                        tone="neutral"
                    />
                    <MetricCard
                        label="Actual MT5 Equity / Free Margin"
                        value={acct?.equity !== null && acct?.equity !== undefined ? formatMoney(acct.equity) : '—'}
                        sublabel={
                            acct?.free_margin !== null && acct?.free_margin !== undefined
                                ? `Free Margin: ${formatMoney(acct.free_margin)} · Floating: ${formatMoney(acct.floating_pnl ?? 0, true)}`
                                : 'Awaiting live heartbeat'
                        }
                        tone={Number(acct?.floating_pnl ?? 0) >= 0 ? 'success' : 'error'}
                    />
                    <MetricCard
                        label="Allocated Strategy Capital"
                        value={formatMoney(acct?.allocation.allocated_strategy_budget ?? 10000)}
                        sublabel={`Planned risk/trade: ${formatMoney(acct?.allocation.planned_cash_risk_per_trade ?? 50)} (${acct?.allocation.risk_per_trade_pct ?? 0.5}%) · Remaining: ${formatMoney(acct?.allocation.remaining_permitted_exposure ?? 100)}`}
                        tone="brand"
                        onClick={() => onNavigate('risk')}
                    />
                    <MetricCard
                        label="Open Positions & Pending Orders"
                        value={`${openPositionsCount} / ${bridge?.pending_orders_count ?? 0}`}
                        sublabel={
                            openPositionsCount === 0
                                ? 'No active broker positions · 0 pending orders'
                                : `${openPositionsCount} open tracked position(s)`
                        }
                        tone="info"
                        icon={<IconLayers size={16} />}
                        onClick={() => onNavigate('positions')}
                    />
                </div>
            </section>

            {/* System Activity & Research Summary (2 Balanced Columns) */}
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                {/* System Activity Card */}
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Dual-Engine & System Activity"
                        subtitle="Live status of Engine A (Market/Execution), Engine B (Research), EA Bridge, and NVIDIA Budget."
                        actions={
                            <button type="button" onClick={() => onNavigate('health')} className="cf-btn cf-btn-ghost text-xs py-1 min-h-0">
                                System Health →
                            </button>
                        }
                    />
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                                Engine A (Market Monitor)
                            </div>
                            <div className="mt-1 text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                                {String(engineA?.status ?? 'idle').replace(/_/g, ' ')}
                            </div>
                            <div className="mt-0.5 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {engineA?.pid ? `PID ${engineA.pid} · Ticks: ${engineA.ticks_completed ?? 0}` : 'Not started via daemon'}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                                Engine B (Research &amp; Review)
                            </div>
                            <div className="mt-1 text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                                {String(engineB?.status ?? 'stopped').replace(/_/g, ' ')}
                            </div>
                            <div className="mt-0.5 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {engineB?.pid ? `PID ${engineB.pid} · Queue: ${props.labState.worker.queue_depth}` : `Worker: ${props.labState.worker.state.enabled ? 'enabled' : 'disabled'}`}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                                EA Bridge Heartbeat &amp; Feed
                            </div>
                            <div className="mt-1 flex items-center gap-2">
                                <StatusBadge
                                    label={bridge?.heartbeat_fresh ? `Fresh (#${bridge.heartbeat_seq ?? 0})` : 'Waiting'}
                                    tone={bridge?.heartbeat_fresh ? 'success' : 'warning'}
                                    compact
                                />
                                <StatusBadge
                                    label={clock?.gate_passed ? 'Clock Verified' : 'Clock Quarantined'}
                                    tone={clock?.gate_passed ? 'success' : 'warning'}
                                    compact
                                />
                            </div>
                            <div className="mt-1 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {acct?.heartbeat_utc ? formatUtcDate(acct.heartbeat_utc) : 'No heartbeat timestamp'}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                                NVIDIA Usage (Enforced Ledger)
                            </div>
                            <div className="mt-1 text-sm font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {budgetAcc?.confirmed_requests ?? 0} / {budgetAcc?.daily_api_request_limit ?? 50} req today
                            </div>
                            <div className="mt-0.5 font-mono text-[11px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                                {(budgetAcc?.confirmed_tokens ?? 0).toLocaleString()} / {(budgetAcc?.daily_token_limit ?? 60000).toLocaleString()} tokens
                            </div>
                        </div>
                    </div>
                </section>

                {/* Research Summary Card */}
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Research & Knowledge Summary"
                        subtitle="Verified historical datasets, backtests, adaptive memory counts, and pending proposals."
                        actions={
                            <button type="button" onClick={() => onNavigate('memory')} className="cf-btn cf-btn-ghost text-xs py-1 min-h-0">
                                Adaptive Learning →
                            </button>
                        }
                    />
                    <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                        <button type="button" onClick={() => onNavigate('datasets')} className="cf-card-soft p-3 text-left hover:border-[var(--accent)] cursor-pointer">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>Datasets / Bars</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {props.overview.datasets_validated}/{props.overview.datasets_total}
                            </div>
                            <div className="text-[11px] tabular-nums" style={{ color: 'var(--accent)' }}>
                                {totalBars.toLocaleString()} bars
                            </div>
                        </button>
                        <button type="button" onClick={() => onNavigate('backtests')} className="cf-card-soft p-3 text-left hover:border-[var(--accent)] cursor-pointer">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>Experiments</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {props.overview.experiments_completed}/{props.overview.experiments_total}
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {props.overview.backtests_completed} completed runs
                            </div>
                        </button>
                        <button type="button" onClick={() => onNavigate('memory')} className="cf-card-soft p-3 text-left hover:border-[var(--accent)] cursor-pointer">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>Research Memory</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {props.overview.memory_entries_total}
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {eligibleMemoryCount} eligible · {quarantinedMemoryCount} quarantined
                            </div>
                        </button>
                        <button type="button" onClick={() => onNavigate('strategies')} className="cf-card-soft p-3 text-left hover:border-[var(--accent)] cursor-pointer">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>Strategies</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {props.overview.strategies_total}
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                0 authorized demo
                            </div>
                        </button>
                        <button type="button" onClick={() => onNavigate('lab')} className="cf-card-soft p-3 text-left hover:border-[var(--accent)] cursor-pointer">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>Pending Proposals</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--warning)' }}>
                                {pendingProposals}
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {v19?.v173_proposals.total_proposed_arms ?? 0} V1.7.3 arms awaiting
                            </div>
                        </button>
                        <button type="button" onClick={() => onNavigate('agents')} className="cf-card-soft p-3 text-left hover:border-[var(--accent)] cursor-pointer">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>AI Workforce</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {props.agents.length} roles
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {props.labState.worker.state.enabled ? 'Standby' : 'Offline (idle)'}
                            </div>
                        </button>
                    </div>
                </section>
            </div>

            {/* Bottom 2-Column Command Grid: XAUUSD Market Preview & Recent Research Findings */}
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                {/* XAUUSD Live Preview + Readiness Compact View */}
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="XAUUSD Market Preview & Activation Readiness"
                        subtitle="Live read-only quote from your MT5 EA bridge alongside activation gate status."
                        actions={
                            <button type="button" onClick={() => onNavigate('terminal')} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">
                                Full Chart →
                            </button>
                        }
                    />
                    <div className="grid grid-cols-3 gap-3">
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>XAUUSD Bid</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--pnl-pos)' }}>
                                {quote?.bid !== undefined ? quote.bid.toFixed(2) : '—'}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>XAUUSD Ask</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--pnl-neg)' }}>
                                {quote?.ask !== undefined ? quote.ask.toFixed(2) : '—'}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>Live Spread</div>
                            <div className="mt-1 text-lg font-bold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {quote?.spread_points !== undefined ? `${quote.spread_points} pts` : '—'}
                            </div>
                        </div>
                    </div>

                    <div className="space-y-2">
                        <div className="flex items-center justify-between text-xs font-semibold">
                            <span style={{ color: 'var(--text-secondary)' }}>10-Point Activation Readiness</span>
                            <StatusBadge
                                label={`${readiness?.passed_count ?? 0} / ${readiness?.total_gates ?? 10} Passed`}
                                tone={readiness?.ready_for_controlled_smoke_test_request ? 'success' : 'warning'}
                                compact
                            />
                        </div>
                        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            {(readiness?.gates_detailed ?? []).slice(0, 6).map((g) => (
                                <div key={g.id} className="flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs" style={{ background: 'var(--bg-surface-2)' }}>
                                    <span className="truncate font-medium" style={{ color: 'var(--text-primary)' }}>
                                        {g.gate_number}. {g.human_name}
                                    </span>
                                    <StatusBadge
                                        label={g.status === 'pass' ? 'Pass' : 'Blocked'}
                                        tone={g.status === 'pass' ? 'success' : 'warning'}
                                        compact
                                    />
                                </div>
                            ))}
                        </div>
                    </div>
                </section>

                {/* Recent Verified Research Findings */}
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Recent Research Findings"
                        subtitle="Latest persisted findings from research memory (holdout-derived records strictly excluded)."
                        actions={
                            <button type="button" onClick={() => onNavigate('memory')} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">
                                Browse All {props.overview.memory_entries_total} →
                            </button>
                        }
                    />
                    {recentVerifiedFindings.length === 0 ? (
                        <div className="cf-card-soft p-5 text-xs" style={{ color: 'var(--text-muted)' }}>
                            No verified findings recorded yet. Run a deterministic experiment in Experimentation Lab to accumulate evidence.
                        </div>
                    ) : (
                        <div className="space-y-2.5">
                            {recentVerifiedFindings.map((m, idx) => (
                                <div key={m.entry_id ?? idx} className="cf-card-soft p-3">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="text-xs font-bold" style={{ color: 'var(--accent)' }}>
                                            {m.agent ?? 'Research Agent'}
                                        </span>
                                        <div className="flex items-center gap-1.5">
                                            <StatusBadge label={m.category ?? 'finding'} tone="neutral" compact />
                                            <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                {m.timestamp_utc ? m.timestamp_utc.slice(0, 10) : ''}
                                            </span>
                                        </div>
                                    </div>
                                    <p className="mt-1.5 text-xs leading-relaxed line-clamp-3" style={{ color: 'var(--text-secondary)' }}>
                                        {m.summary}
                                    </p>
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            </div>
        </div>
    );
}
