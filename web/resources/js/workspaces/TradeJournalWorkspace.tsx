import React, { useState } from 'react';
import { IconBook, IconChevronDown, IconChevronRight } from '../design-system/icons';
import {
    EmptyState,
    PageHeader,
    SectionHeader,
    StatusBadge,
    TimelineList,
} from '../design-system/primitives';
import { formatMoney, formatPercent, type V19JournalEntry, type V19StatusPayload, type WorkspaceKey } from '../design-system/types';

const BUCKET_META: Array<{ key: string; label: string; description: string; tone: 'success' | 'warning' | 'info' | 'neutral' }> = [
    {
        key: 'native_demo_pure_ai',
        label: 'Native Demo — Pure AI',
        description: 'MT5 demo executions managed end-to-end without human edits or infra-test tags.',
        tone: 'success',
    },
    {
        key: 'native_demo_infrastructure_test',
        label: 'Native Demo — Infrastructure Test',
        description: 'Isolated broker plumbing verification fills (strictly excluded from strategy performance & learning memory).',
        tone: 'info',
    },
    {
        key: 'native_demo_manually_modified',
        label: 'Native Demo — Manually Modified',
        description: 'Strategy trades altered or closed manually inside MT5 (separated from pure AI metrics).',
        tone: 'warning',
    },
    {
        key: 'paper_simulation',
        label: 'Internal Paper Simulation',
        description: 'Local replay sessions stored under E:\\CONFLUENCE-DATA\\forward.',
        tone: 'info',
    },
    {
        key: 'shadow_signal',
        label: 'MT5 Shadow Signals',
        description: 'Non-executing hypothetical signal evaluations logged in MT5_SHADOW mode.',
        tone: 'neutral',
    },
    {
        key: 'historical_simulation',
        label: 'Historical Backtest (Journaled)',
        description: 'Journal-scoped entries only (see Historical Backtesting for all MariaDB runs).',
        tone: 'neutral',
    },
];

function entryBucketKey(entry: V19JournalEntry): string {
    if (entry.record_class === 'native_demo_fill') {
        if (entry.after_exit?.infrastructure_test_trade) return 'native_demo_infrastructure_test';
        if (entry.after_exit?.manual_intervention_status || entry.after_exit?.manually_modified) return 'native_demo_manually_modified';
        return 'native_demo_pure_ai';
    }
    return entry.record_class;
}

export default function TradeJournalWorkspace({
    v19,
    completedBacktestsCount,
    onNavigate,
}: {
    v19: V19StatusPayload | null;
    completedBacktestsCount: number;
    onNavigate: (page: WorkspaceKey) => void;
}) {
    const [selectedBucket, setSelectedBucket] = useState<string>('all');
    const [expandedId, setExpandedId] = useState<string | null>(null);

    const perf = v19?.trade_journal.separated_performance ?? {};
    const entries = v19?.trade_journal.entries ?? [];
    const costCal = v19?.cost_calibration;
    const filtered = selectedBucket === 'all'
        ? entries
        : entries.filter((e) => entryBucketKey(e) === selectedBucket);

    const fmtPrice = (v: number | undefined | null) =>
        v !== undefined && v !== null && Number.isFinite(Number(v)) ? Number(v).toFixed(2) : 'N/A';

    const buildTimeline = (entry: V19JournalEntry) => {
        const plannedEntry = entry.before_entry.planned_entry ?? entry.before_entry.planned_entry_price;
        const plannedSl = entry.before_entry.stop_loss ?? entry.before_entry.planned_stop_loss;
        const plannedVol = entry.before_entry.intended_volume ?? entry.before_entry.planned_volume ?? 0;
        const plannedRisk = entry.before_entry.planned_risk_cash ?? entry.before_entry.planned_cash_risk;
        const items: Array<{ id: string; timestamp: string; title: string; detail: string; tone?: 'success' | 'warning' | 'info' | 'neutral' }> = [
            {
                id: `${entry.journal_id}-sig`,
                timestamp: `Rev ${entry.revision}`,
                title: `Signal & Planned Entry (${entry.before_entry.intended_direction} ${entry.symbol})`,
                detail: `${entry.before_entry.strategy_version} · Planned Entry ${fmtPrice(plannedEntry)}, SL ${fmtPrice(plannedSl)}, Vol ${plannedVol}, Planned Risk ${formatMoney(plannedRisk)}`,
                tone: 'info',
            },
        ];
        if (entry.after_exit) {
            const exitPrice = entry.after_exit.actual_closing_price ?? entry.after_exit.exit_price;
            const netPnl = entry.after_exit.net_realized_pnl ?? entry.after_exit.net_pnl_after_costs ?? 0;
            const comm = entry.after_exit.commission_cash ?? entry.after_exit.commission ?? 0;
            const swap = entry.after_exit.swap_financing_cash ?? entry.after_exit.swap ?? 0;
            const isManual = Boolean(entry.after_exit.manual_intervention_status ?? entry.after_exit.manually_modified);
            const isInfra = Boolean(entry.after_exit.infrastructure_test_trade);
            items.push({
                id: `${entry.journal_id}-exit`,
                timestamp: entry.after_exit.exit_reason,
                title: `Trade Closed @ ${fmtPrice(exitPrice)}`,
                detail: `Net P&L after costs: ${formatMoney(netPnl, true)} (Comm ${formatMoney(comm)}, Swap ${formatMoney(swap)})${isManual ? ' · Manual MT5 intervention' : ''}${isInfra ? ' · Infrastructure Test Only' : ''}`,
                tone: isInfra ? 'info' : isManual ? 'warning' : netPnl >= 0 ? 'success' : 'neutral',
            });
            items.push({
                id: `${entry.journal_id}-rev`,
                timestamp: entry.memory_eligible ? 'Memory Eligible' : 'Excluded from Memory',
                title: `Outcome Classification: ${entry.after_exit.failure_category ?? 'Normal Strategy Outcome'}`,
                detail: entry.memory_eligible
                    ? 'Eligible for post-trade deterministic review and verified research memory.'
                    : `Excluded from autonomous learning memory: ${entry.memory_ineligibility_reasons.join(', ') || 'policy boundary'}`,
                tone: entry.memory_eligible ? 'success' : 'warning',
            });
        }
        return items;
    };

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Separated Evidence & Accountability"
                title="Trade"
                italicAccent="Journal"
                subtitle="Strictly separates native demo pure-AI execution, manually modified trades, paper simulation, shadow signals, and historical simulation. Undefined metrics remain N/A."
                actions={
                    <button type="button" onClick={() => onNavigate('backtests')} className="cf-btn cf-btn-outline text-xs">
                        View {completedBacktestsCount} Historical Backtests →
                    </button>
                }
            />

            {/* Separated Performance Overview Grid (6 Strict Buckets) */}
            <section>
                <SectionHeader
                    title="Separated Performance Buckets (6 Isolated Categories)"
                    subtitle="Infrastructure-test profit, historical simulations, and manual interventions are NEVER merged with pure autonomous AI strategy performance."
                />
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                    {BUCKET_META.map((b) => {
                        const row = perf[b.key];
                        const count = row?.trade_count ?? 0;
                        return (
                            <div key={b.key} className="cf-card p-4 flex flex-col justify-between space-y-3">
                                <div>
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                                            {b.label}
                                        </span>
                                        <StatusBadge label={`${count}`} tone={b.tone} compact />
                                    </div>
                                    <p className="mt-1 text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                                        {b.description}
                                    </p>
                                </div>
                                <dl className="space-y-1 border-t pt-2.5 text-xs font-mono tabular-nums" style={{ borderColor: 'var(--border-subtle)' }}>
                                    <div className="flex justify-between">
                                        <dt style={{ color: 'var(--text-muted)' }}>Realized P&amp;L</dt>
                                        <dd className="font-bold">{row?.realized_pnl !== null && row?.realized_pnl !== undefined ? formatMoney(row.realized_pnl, true) : 'N/A'}</dd>
                                    </div>
                                    <div className="flex justify-between">
                                        <dt style={{ color: 'var(--text-muted)' }}>Win Rate</dt>
                                        <dd>{formatPercent(row?.win_rate_pct)}</dd>
                                    </div>
                                    <div className="flex justify-between">
                                        <dt style={{ color: 'var(--text-muted)' }}>Profit Factor</dt>
                                        <dd>{row?.profit_factor !== null && row?.profit_factor !== undefined ? Number(row.profit_factor).toFixed(2) : 'N/A'}</dd>
                                    </div>
                                    <div className="flex justify-between">
                                        <dt style={{ color: 'var(--text-muted)' }}>Expectancy</dt>
                                        <dd>{row?.expectancy !== null && row?.expectancy !== undefined ? formatMoney(row.expectancy, true) : 'N/A'}</dd>
                                    </div>
                                </dl>
                                {b.key === 'historical_simulation' && count === 0 && completedBacktestsCount > 0 && (
                                    <button
                                        type="button"
                                        onClick={() => onNavigate('backtests')}
                                        className="text-left text-[11px] font-semibold underline cursor-pointer"
                                        style={{ color: 'var(--accent)' }}
                                    >
                                        {completedBacktestsCount} completed runs in Historical Backtesting →
                                    </button>
                                )}
                            </div>
                        );
                    })}
                </div>
            </section>

            {/* Journal Entry Explorer */}
            <section className="cf-card p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <SectionHeader
                        title="Append-Only Trade Journal Entries"
                        subtitle="Before-entry intent, execution outcome, human intervention flag, and post-trade review timeline."
                    />
                    <select
                        aria-label="Filter journal by record class"
                        value={selectedBucket}
                        onChange={(e) => setSelectedBucket(e.target.value)}
                        className="cf-select w-auto min-w-[210px] text-xs"
                    >
                        <option value="all">All journal buckets ({entries.length})</option>
                        {BUCKET_META.map((b) => (
                            <option key={b.key} value={b.key}>
                                {b.label}
                            </option>
                        ))}
                    </select>
                </div>

                {filtered.length === 0 ? (
                    <EmptyState
                        icon={<IconBook size={20} />}
                        title="No journaled trades in this bucket yet"
                        description="Zero native demo orders have been submitted. Completed shadow, paper, or authorized demo trades will appear here with full signal-to-review timelines."
                        action={
                            <button type="button" onClick={() => onNavigate('backtests')} className="cf-btn cf-btn-outline text-xs">
                                Inspect Historical Backtest Results
                            </button>
                        }
                    />
                ) : (
                    <div className="space-y-2.5">
                        {filtered.map((entry) => {
                            const isOpen = expandedId === entry.journal_id;
                            return (
                                <div key={entry.journal_id} className="cf-card-soft overflow-hidden">
                                    <button
                                        type="button"
                                        onClick={() => setExpandedId(isOpen ? null : entry.journal_id)}
                                        className="flex w-full flex-wrap items-center justify-between gap-2 p-3.5 text-left cursor-pointer"
                                    >
                                        <div className="flex items-center gap-2">
                                            {isOpen ? <IconChevronDown size={15} /> : <IconChevronRight size={15} />}
                                            <span className="font-bold text-sm">{entry.symbol}</span>
                                            <StatusBadge label={entry.before_entry.intended_direction} tone="info" compact />
                                            <StatusBadge label={entry.record_class.replace(/_/g, ' ')} tone="neutral" compact />
                                            <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>
                                                {entry.journal_id}
                                            </span>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <span className="font-mono text-xs font-bold tabular-nums">
                                                {entry.after_exit
                                                    ? formatMoney(
                                                          entry.after_exit.net_realized_pnl ?? entry.after_exit.net_pnl_after_costs,
                                                          true
                                                      )
                                                    : entry.status}
                                            </span>
                                            <StatusBadge
                                                label={entry.memory_eligible ? 'Memory Eligible' : 'Quarantined'}
                                                tone={entry.memory_eligible ? 'success' : 'warning'}
                                                compact
                                            />
                                        </div>
                                    </button>
                                    {isOpen && (
                                        <div className="border-t p-4 space-y-4" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                            <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                                                <strong>Rationale:</strong> {entry.before_entry.entry_rationale ?? entry.before_entry.rationale_summary ?? 'Deterministic trade entry'}
                                            </p>
                                            <TimelineList items={buildTimeline(entry)} />
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>
                )}
            </section>

            {/* V1.9.5 Broker Cost Calibration & Buffer Retention */}
            {costCal && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="Broker Cost Calibration & Conservative Buffer Retention"
                        subtitle="Distinguishes verified broker deal costs from retained conservative buffers; small zero-commission samples never retire safety buffers."
                        actions={
                            <StatusBadge
                                label={costCal.conservative_buffers_retained ? 'Conservative Buffers Retained' : 'Operator Calibrated'}
                                tone="warning"
                                compact
                            />
                        }
                    />
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 font-mono text-xs tabular-nums">
                        <div className="cf-card-soft p-3">
                            <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Observed Native Fills</div>
                            <div className="mt-1 font-bold">{costCal.total_closed_native_demo_fills} / {costCal.min_sample_required_for_calibration} min</div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Mean Commission / Swap / Fee</div>
                            <div className="mt-1 font-bold">
                                {formatMoney(costCal.verified_actual_broker_costs.observed_commission_mean_usd)} / {formatMoney(costCal.verified_actual_broker_costs.observed_swap_mean_usd)} / {formatMoney(costCal.verified_actual_broker_costs.observed_fee_mean_usd)}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Mean Observed Entry Slippage</div>
                            <div className="mt-1 font-bold">
                                {costCal.observed_execution_friction.observed_entry_slippage_mean_price !== null
                                    ? `$${costCal.observed_execution_friction.observed_entry_slippage_mean_price.toFixed(4)}`
                                    : 'N/A'}
                            </div>
                        </div>
                        <div className="cf-card-soft p-3">
                            <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Infra Test vs Strategy Fills</div>
                            <div className="mt-1 font-bold">{costCal.infrastructure_test_fills_count} infra · {costCal.strategy_demo_fills_count} strategy</div>
                        </div>
                    </div>
                    <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                        {costCal.calibration_policy_note}
                    </p>
                </section>
            )}
        </div>
    );
}
