import React, { useState } from 'react';

type Row = {
    candidate: number;
    net: number;
    gross: number;
    costs: number;
    dd: number;
    trades: number;
    excess: number;
    win_rate: number | null;
    profit_factor: number | null;
    sharpe: number | null;
    sortino: number | null;
    calmar: number | null;
    exposure: number;
    average_bars: number | null;
    long_net: number;
    short_net: number;
    stops: number;
    targets: number;
    config: {
        strategy_name: string;
        strategy_params: { direction_mode: string };
        risk_config: { stop_loss_atr_mult: number | null; take_profit_atr_mult: number | null };
    };
};
export type Study = {
    id: string;
    planned: number;
    limit: number;
    status: string;
    clock: string;
    memory?: string;
    completed?: number;
    failed?: number;
    counts?: { completed: number; failed: number; qualifying: number; total: number };
    outcome?: string;
    rows: Row[];
    selected?: Row;
    benchmark?: number;
    stress_net?: number;
};
const columns = [
    ['candidate', 'ID'],
    ['net', 'Net USD'],
    ['excess', 'Excess USD'],
    ['dd', 'DD %'],
    ['trades', 'Trades'],
    ['gross', 'Gross USD'],
    ['costs', 'Costs USD'],
    ['win_rate', 'Win %'],
    ['profit_factor', 'PF'],
    ['sharpe', 'Sharpe'],
    ['sortino', 'Sortino'],
    ['calmar', 'Calmar'],
    ['exposure', 'Exposure %'],
    ['average_bars', 'Mean bars'],
    ['long_net', 'Long USD'],
    ['short_net', 'Short USD'],
    ['stops', 'SL exits'],
    ['targets', 'TP exits'],
] as const;
type Metric = (typeof columns)[number][0];
const number = (v?: number | null) => (v == null ? '—' : v.toLocaleString('en-US', { maximumFractionDigits: 4 }));

export function TrainingResults({ study }: { study: Study }) {
    const [metric, setMetric] = useState<Metric>('excess');
    const [ascending, setAscending] = useState(false);
    const [expanded, expand] = useState(false);
    const rows = [...study.rows].sort((a, b) => {
        const x = a[metric],
            y = b[metric];
        if (x == null || y == null) return x == null ? (y == null ? a.candidate - b.candidate : 1) : -1;
        return (ascending ? x - y : y - x) || a.candidate - b.candidate;
    });
    const complete = study.counts?.completed ?? study.completed ?? 0;
    return (
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <h3 className="text-sm font-semibold">XAUUSD M15 · historical training only</h3>
            <p className="mt-2 break-all font-mono text-slate-400">{study.id}</p>
            <div className="my-3 grid grid-cols-2 gap-3 md:grid-cols-4">
                <div>
                    Completed {complete}/{study.planned} · Failed {study.counts?.failed ?? study.failed ?? 0}
                </div>
                <div>
                    Qualified {study.counts?.qualifying ?? '—'} · Evaluations {study.counts?.total ?? '—'}/{study.limit}
                </div>
                <div>Passive long USD {number(study.benchmark)}</div>
                <div>1.5× stress USD {number(study.stress_net)}</div>
            </div>
            <p className="text-amber-300">
                {study.outcome ? 'Hypothesis ' + study.outcome : study.status}
                {study.selected &&
                    ' · Selected #' + study.selected.candidate + ' · Excess USD ' + number(study.selected.excess)}
                {' · Clock ' + study.clock + ' · Memory ' + (study.memory ?? 'pending')}
            </p>
            <p className="mt-2 text-slate-400">
                Retrospective selection across {study.planned} configurations. Entry blocked by unresolved time, costs
                and strategy validation.
            </p>
            {!!rows.length && (
                <>
                    <button
                        className="my-3 rounded border border-cyan-800 px-3 py-2 text-cyan-300"
                        onClick={() => expand(!expanded)}
                        aria-expanded={expanded}
                    >
                        {expanded ? 'Hide' : 'Compare'} {rows.length} candidates
                    </button>
                    {expanded && (
                        <div className="max-h-[28rem] overflow-auto">
                            <table className="w-full whitespace-nowrap text-right text-xs">
                                <thead className="sticky top-0 bg-slate-950">
                                    <tr>
                                        <th className="px-3 text-left">Strategy / direction / ATR stop / target R</th>
                                        {columns.map(([key, label]) => (
                                            <th
                                                key={key}
                                                aria-sort={
                                                    key === metric ? (ascending ? 'ascending' : 'descending') : 'none'
                                                }
                                            >
                                                <button
                                                    className="p-3 text-cyan-200"
                                                    onClick={() => {
                                                        setAscending(key === metric ? !ascending : key === 'candidate');
                                                        setMetric(key);
                                                    }}
                                                >
                                                    {label}
                                                    {key === metric ? (ascending ? ' ↑' : ' ↓') : ''}
                                                </button>
                                            </th>
                                        ))}
                                    </tr>
                                </thead>
                                <tbody>
                                    {rows.map((row) => {
                                        const risk = row.config.risk_config;
                                        return (
                                            <tr
                                                key={row.candidate}
                                                className={
                                                    row.candidate === study.selected?.candidate
                                                        ? 'bg-cyan-950'
                                                        : 'border-b border-slate-800'
                                                }
                                            >
                                                <td className="px-3 text-left">
                                                    {row.config.strategy_name} /{' '}
                                                    {row.config.strategy_params.direction_mode} /{' '}
                                                    {risk.stop_loss_atr_mult ?? '—'} /{' '}
                                                    {risk.take_profit_atr_mult && risk.stop_loss_atr_mult
                                                        ? risk.take_profit_atr_mult / risk.stop_loss_atr_mult
                                                        : '—'}
                                                </td>
                                                {columns.map(([key]) => (
                                                    <td key={key} className="p-3 font-mono">
                                                        {number(row[key])}
                                                    </td>
                                                ))}
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )}
                </>
            )}
        </section>
    );
}
