import React, { useMemo, useState } from 'react';
import { BacktestVisualizerPanel, type BacktestDetailPayload } from '../Components/BacktestCharts';
import { IconLineChart, IconSearch } from '../design-system/icons';
import {
    EmptyState,
    ErrorState,
    MetricCard,
    PageHeader,
    SectionHeader,
    SkeletonBlock,
    StatusBadge,
} from '../design-system/primitives';
import { formatMoney, formatPercent, formatUtcDate, type DashboardProps, type RunSummary } from '../design-system/types';

const PAGE_SIZE = 10;

export default function HistoricalBacktestingWorkspace({ props }: { props: DashboardProps }) {
    const [search, setSearch] = useState('');
    const [symbolFilter, setSymbolFilter] = useState('all');
    const [tfFilter, setTfFilter] = useState('all');
    const [statusFilter, setStatusFilter] = useState('all');
    const [page, setPage] = useState(1);

    const [selectedRunUuid, setSelectedRunUuid] = useState<string | null>(null);
    const [detail, setDetail] = useState<BacktestDetailPayload | null>(null);
    const [detailLoading, setDetailLoading] = useState(false);
    const [detailError, setDetailError] = useState<string | null>(null);

    const [compareA, setCompareA] = useState<string>(props.backtestRuns[0]?.uuid ?? '');
    const [compareB, setCompareB] = useState<string>(props.backtestRuns[1]?.uuid ?? '');

    const symbols = useMemo(() => Array.from(new Set(props.backtestRuns.map((r) => r.symbol).filter(Boolean) as string[])).sort(), [props.backtestRuns]);
    const timeframes = useMemo(() => Array.from(new Set(props.backtestRuns.map((r) => r.timeframe).filter(Boolean) as string[])).sort(), [props.backtestRuns]);

    const filtered = useMemo(() => {
        const q = search.trim().toLowerCase();
        return props.backtestRuns.filter((r) => {
            if (symbolFilter !== 'all' && r.symbol !== symbolFilter) return false;
            if (tfFilter !== 'all' && r.timeframe !== tfFilter) return false;
            if (statusFilter !== 'all' && r.status !== statusFilter) return false;
            if (q) {
                const hay = `${r.experiment_name ?? ''} ${r.strategy_name ?? ''} ${r.symbol ?? ''} ${r.timeframe ?? ''}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });
    }, [props.backtestRuns, search, symbolFilter, tfFilter, statusFilter]);

    const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    const safePage = Math.min(page, totalPages);
    const pageRows = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

    const inspectRun = async (runUuid: string) => {
        setSelectedRunUuid(runUuid);
        setDetailLoading(true);
        setDetailError(null);
        try {
            const res = await fetch(`/api/research/backtests/${runUuid}`, {
                headers: { Accept: 'application/json' },
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const payload = (await res.json()) as BacktestDetailPayload;
            setDetail(payload);
        } catch (err) {
            setDetailError(err instanceof Error ? err.message : 'Unable to load backtest details.');
            setDetail(null);
        } finally {
            setDetailLoading(false);
        }
    };

    const runA = props.backtestRuns.find((r) => r.uuid === compareA);
    const runB = props.backtestRuns.find((r) => r.uuid === compareB);

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Deterministic Simulation Archive"
                title="Historical"
                italicAccent="Backtesting"
                subtitle="Reproducible historical runs with realized exit vs mark-to-market transparency, out-of-sample evaluation, cost sensitivity, and side-by-side comparison. Protected holdouts stay locked."
            />

            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <MetricCard label="Total Backtest Runs" value={props.backtestRuns.length} sublabel="Immutable persisted archive" icon={<IconLineChart size={16} />} />
                <MetricCard label="Completed Runs" value={props.overview.backtests_completed} sublabel="Deterministic Python engine" tone="success" />
                <MetricCard label="Protected Holdouts" value="LOCKED" sublabel="Zero holdout leakage permitted" tone="brand" />
                <MetricCard label="Accounting Basis" value="Realized vs MtM" sublabel="Clearly separated in charts" tone="info" />
            </div>

            {/* Filterable & Paginated Results Table */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Backtest Results Ledger"
                    subtitle="Click Inspect on any run to load full equity curve, drawdown curve, trade markers, benchmark comparison, and walk-forward folds."
                />
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                    <div className="relative lg:col-span-2">
                        <span className="pointer-events-none absolute left-3 top-2.5" style={{ color: 'var(--text-muted)' }}>
                            <IconSearch size={15} />
                        </span>
                        <input
                            value={search}
                            onChange={(e) => {
                                setSearch(e.target.value);
                                setPage(1);
                            }}
                            placeholder="Search experiments, strategies, instruments…"
                            className="cf-input pl-9"
                        />
                    </div>
                    <select aria-label="Filter symbol" value={symbolFilter} onChange={(e) => { setSymbolFilter(e.target.value); setPage(1); }} className="cf-select text-xs">
                        <option value="all">All instruments</option>
                        {symbols.map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                    <select aria-label="Filter timeframe" value={tfFilter} onChange={(e) => { setTfFilter(e.target.value); setPage(1); }} className="cf-select text-xs">
                        <option value="all">All timeframes</option>
                        {timeframes.map((t) => <option key={t} value={t}>{t}</option>)}
                    </select>
                    <select aria-label="Filter status" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} className="cf-select text-xs">
                        <option value="all">All statuses</option>
                        <option value="completed">Completed</option>
                        <option value="failed">Failed</option>
                    </select>
                </div>

                {pageRows.length === 0 ? (
                    <EmptyState title="No matching backtest runs" description="Adjust your filters to view historical backtest records." />
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                            <thead className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                <tr>
                                    <th className="py-2 pr-3">Experiment &amp; Strategy</th>
                                    <th className="py-2 pr-3">Instrument</th>
                                    <th className="py-2 pr-3">Status</th>
                                    <th className="py-2 pr-3">Trades</th>
                                    <th className="py-2 pr-3">Net Profit</th>
                                    <th className="py-2 pr-3">Max DD</th>
                                    <th className="py-2 pr-3">Win Rate</th>
                                    <th className="py-2 pr-3">OOS Net</th>
                                    <th className="py-2">Charts</th>
                                </tr>
                            </thead>
                            <tbody>
                                {pageRows.map((run: RunSummary) => (
                                    <tr
                                        key={run.uuid}
                                        className="border-b hover:bg-[var(--bg-surface-2)]"
                                        style={{
                                            borderColor: 'var(--border-subtle)',
                                            background: selectedRunUuid === run.uuid ? 'var(--accent-soft)' : undefined,
                                        }}
                                    >
                                        <td className="py-2.5 pr-3">
                                            <div className="font-bold">{run.experiment_name ?? 'Historical Run'}</div>
                                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                {run.strategy_name ?? '—'} {run.strategy_version ? `v${run.strategy_version}` : ''}
                                            </div>
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono">{run.symbol ?? '—'} {run.timeframe ?? ''}</td>
                                        <td className="py-2.5 pr-3">
                                            <StatusBadge label={run.status} tone={run.status === 'completed' ? 'success' : 'error'} compact />
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">{run.trade_count}</td>
                                        <td
                                            className="py-2.5 pr-3 font-mono font-bold tabular-nums"
                                            style={{ color: Number(run.net_profit ?? 0) >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                        >
                                            {formatMoney(run.net_profit, true)}
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">{formatPercent(run.max_drawdown_pct)}</td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">{formatPercent(run.win_rate_pct)}</td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">{formatMoney(run.out_of_sample_net_profit, true)}</td>
                                        <td className="py-2.5">
                                            <button
                                                type="button"
                                                onClick={() => void inspectRun(run.uuid)}
                                                className="cf-btn cf-btn-outline text-xs py-1 px-2.5 min-h-0"
                                            >
                                                Inspect
                                            </button>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}

                <div className="flex items-center justify-between pt-2 border-t text-xs" style={{ borderColor: 'var(--border-subtle)' }}>
                    <span style={{ color: 'var(--text-muted)' }}>Page {safePage} of {totalPages}</span>
                    <div className="flex gap-2">
                        <button type="button" disabled={safePage <= 1} onClick={() => setPage((p) => p - 1)} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">Previous</button>
                        <button type="button" disabled={safePage >= totalPages} onClick={() => setPage((p) => p + 1)} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">Next</button>
                    </div>
                </div>
            </section>

            {/* Detailed Visual Inspection Panel */}
            {detailLoading && <SkeletonBlock rows={5} />}
            {detailError && <ErrorState message={detailError} onRetry={() => selectedRunUuid && void inspectRun(selectedRunUuid)} />}
            {detail && !detailLoading && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title={`Detailed Backtest Inspection — ${detail.experiment_name ?? detail.uuid}`}
                        subtitle="Realized trade-exit P&L and marked equity curves shown alongside out-of-sample benchmark and cost sensitivity."
                    />
                    <div className="cf-legacy-adapt">
                        <BacktestVisualizerPanel
                            detail={detail}
                            onClose={() => {
                                setDetail(null);
                                setSelectedRunUuid(null);
                            }}
                        />
                    </div>
                </section>
            )}

            {/* Side-by-Side Comparison of Compatible Strategy Versions */}
            {props.backtestRuns.length >= 2 && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Side-by-Side Run Comparison"
                        subtitle="Compare two persisted runs directly across return, drawdown, win rate, profit factor, and out-of-sample net P&L."
                    />
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                        <select aria-label="Select run A" value={compareA} onChange={(e) => setCompareA(e.target.value)} className="cf-select text-xs">
                            {props.backtestRuns.map((r) => (
                                <option key={r.uuid} value={r.uuid}>
                                    A: {r.experiment_name} ({r.symbol} {r.timeframe})
                                </option>
                            ))}
                        </select>
                        <select aria-label="Select run B" value={compareB} onChange={(e) => setCompareB(e.target.value)} className="cf-select text-xs">
                            {props.backtestRuns.map((r) => (
                                <option key={r.uuid} value={r.uuid}>
                                    B: {r.experiment_name} ({r.symbol} {r.timeframe})
                                </option>
                            ))}
                        </select>
                    </div>
                    {runA && runB && (
                        <div className="overflow-x-auto">
                            <table className="w-full text-left text-xs font-mono tabular-nums">
                                <thead className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    <tr>
                                        <th className="py-2 pr-3 font-sans">Metric</th>
                                        <th className="py-2 pr-3 font-sans">Run A ({runA.symbol} {runA.timeframe})</th>
                                        <th className="py-2 font-sans">Run B ({runB.symbol} {runB.timeframe})</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {[
                                        ['Strategy', `${runA.strategy_name ?? '—'} v${runA.strategy_version ?? ''}`, `${runB.strategy_name ?? '—'} v${runB.strategy_version ?? ''}`],
                                        ['Trade Count', String(runA.trade_count), String(runB.trade_count)],
                                        ['Net Profit', formatMoney(runA.net_profit, true), formatMoney(runB.net_profit, true)],
                                        ['Max Drawdown', formatPercent(runA.max_drawdown_pct), formatPercent(runB.max_drawdown_pct)],
                                        ['Win Rate', formatPercent(runA.win_rate_pct), formatPercent(runB.win_rate_pct)],
                                        ['Profit Factor', runA.profit_factor ?? 'N/A', runB.profit_factor ?? 'N/A'],
                                        ['OOS Net Profit', formatMoney(runA.out_of_sample_net_profit, true), formatMoney(runB.out_of_sample_net_profit, true)],
                                        ['Completed At', formatUtcDate(runA.finished_at), formatUtcDate(runB.finished_at)],
                                    ].map(([k, a, b]) => (
                                        <tr key={k} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                            <td className="py-2 pr-3 font-sans font-semibold" style={{ color: 'var(--text-muted)' }}>{k}</td>
                                            <td className="py-2 pr-3">{a}</td>
                                            <td className="py-2">{b}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </section>
            )}
        </div>
    );
}
