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
        description: 'MT5 demo executions managed end-to-end without human edits.',
        tone: 'success',
    },
    {
        key: 'native_demo_manually_modified',
        label: 'Native Demo — Manually Modified',
        description: 'Trades altered or closed manually inside MT5 (separated from pure AI metrics).',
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
        label: 'Shadow Signals',
        description: 'Non-executing live signal evaluations logged in MT5_SHADOW mode.',
        tone: 'neutral',
    },
    {
        key: 'historical_simulation',
        label: 'Journaled Historical Simulation',
        description: 'Journal-scoped entries only (does not aggregate MariaDB Historical Backtesting runs).',
        tone: 'neutral',
    },
];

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
    const filtered = selectedBucket === 'all'
        ? entries
        : entries.filter((e) => e.record_class === selectedBucket);

    const buildTimeline = (entry: V19JournalEntry) => {
        const items: Array<{ id: string; timestamp: string; title: string; detail: string; tone?: 'success' | 'warning' | 'info' | 'neutral' }> = [
            {
                id: `${entry.journal_id}-sig`,
                timestamp: `Rev ${entry.revision}`,
                title: `Signal & Planned Entry (${entry.before_entry.intended_direction} ${entry.symbol})`,
                detail: `${entry.before_entry.strategy_version} · Planned Entry ${entry.before_entry.planned_entry_price.toFixed(2)}, SL ${entry.before_entry.planned_stop_loss.toFixed(2)}, Vol ${entry.before_entry.planned_volume}, Planned Risk ${formatMoney(entry.before_entry.planned_cash_risk)}`,
                tone: 'info',
            },
        ];
        if (entry.after_exit) {
            items.push({
                id: `${entry.journal_id}-exit`,
                timestamp: entry.after_exit.exit_reason,
                title: `Trade Closed @ ${entry.after_exit.exit_price.toFixed(2)}`,
                detail: `Net P&L after costs: ${formatMoney(entry.after_exit.net_pnl_after_costs, true)} (Comm ${formatMoney(entry.after_exit.commission)}, Swap ${formatMoney(entry.after_exit.swap)})${entry.after_exit.manually_modified ? ' · Manually modified in MT5' : ''}`,
                tone: entry.after_exit.manually_modified ? 'warning' : entry.after_exit.net_pnl_after_costs >= 0 ? 'success' : 'neutral',
            });
            items.push({
                id: `${entry.journal_id}-rev`,
                timestamp: entry.memory_eligible ? 'Memory Eligible' : 'Quarantined',
                title: `Outcome Classification: ${entry.after_exit.failure_category ?? 'Normal Strategy Outcome'}`,
                detail: entry.memory_eligible
                    ? 'Eligible for post-trade deterministic review and verified research memory.'
                    : `Ineligible for memory admission: ${entry.memory_ineligibility_reasons.join(', ') || 'policy boundary'}`,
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

            {/* Separated Performance Overview Grid */}
            <section>
                <SectionHeader
                    title="Separated Performance Buckets"
                    subtitle="Historical simulated profits are never merged with native MT5 demo performance."
                />
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-5">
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
                                                {entry.after_exit ? formatMoney(entry.after_exit.net_pnl_after_costs, true) : entry.status}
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
                                                <strong>Rationale:</strong> {entry.before_entry.rationale_summary}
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
        </div>
    );
}
