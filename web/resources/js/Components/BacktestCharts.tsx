import React, { useMemo, useState } from 'react';

export interface EquityPointData {
    timestamp_utc: string;
    balance: number;
    equity: number;
    unrealized_pnl: number;
    drawdown_pct: number;
    position_direction: 'flat' | 'long' | 'short';
    position_lots: number;
    bar_close?: number | null;
}

export interface TradeRecordData {
    trade_id: number;
    symbol: string;
    direction: 'long' | 'short';
    lots: number;
    signal_time_utc: string;
    entry_time_utc: string;
    exit_time_utc: string;
    entry_price: number;
    exit_price: number;
    spread_cost_usd: number;
    slippage_cost_usd: number;
    commission_usd: number;
    gross_pnl_usd: number;
    net_pnl_usd: number;
    exit_reason: string;
    bars_held: number;
}

export interface CostSensitivityRow {
    cost_multiplier: number;
    net_profit: number;
    total_return_pct: number;
    max_drawdown_pct: number;
    profit_factor: number | null;
    trade_count: number;
    total_costs_usd: number;
}

export interface WalkForwardFold {
    fold: number;
    train_bars: number;
    test_bars: number;
    in_sample_net_profit: number;
    out_of_sample_net_profit: number;
    out_of_sample_max_drawdown_pct: number;
    out_of_sample_trade_count: number;
    out_of_sample_win_rate_pct: number | null;
    out_of_sample_profit_factor: number | null;
}

export interface BacktestDetailPayload {
    uuid: string;
    status: string;
    engine_version: string | null;
    experiment_name: string | null;
    strategy_name: string | null;
    strategy_version: number | null;
    symbol: string | null;
    timeframe: string | null;
    initial_equity: string | null;
    final_equity: string | null;
    net_profit: string | null;
    max_drawdown_pct: string | null;
    win_rate_pct: string | null;
    profit_factor: string | null;
    trade_count: number;
    cost_assumptions: Record<string, unknown> | null;
    metrics: {
        summary?: Record<string, unknown>;
        risk_halted?: boolean;
        execution_model?: string;
        disclaimer?: string;
        validation?: {
            out_of_sample_evaluation?: {
                train_ratio?: number;
                anti_leakage_check?: { passed?: boolean; probes_checked?: number };
                in_sample?: { metrics?: { net_profit?: number; max_drawdown_pct?: number; trade_count?: number; sharpe_ratio?: number | null } };
                out_of_sample?: { metrics?: { net_profit?: number; max_drawdown_pct?: number; trade_count?: number; sharpe_ratio?: number | null } };
                out_of_sample_benchmark?: { metrics?: { net_profit?: number; max_drawdown_pct?: number; trade_count?: number } };
                outperforms_passive_oos?: boolean;
            };
            cost_sensitivity?: CostSensitivityRow[];
            walk_forward?: {
                n_folds?: number;
                positive_oos_folds?: number;
                mean_oos_net_profit?: number | null;
                folds?: WalkForwardFold[];
            } | null;
        } | null;
    } | null;
    error_message: string | null;
    trades: TradeRecordData[];
    equity_curve: EquityPointData[];
}

function fmtUsd(val: number | string | null | undefined): string {
    if (val === null || val === undefined || val === '') return 'N/A';
    const num = Number(val);
    if (!Number.isFinite(num)) return 'N/A';
    return `${num > 0 ? '+' : ''}$${num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtShortTs(iso: string): string {
    return iso.replace('T', ' ').slice(5, 16);
}

export function BacktestVisualizerPanel({
    detail,
    onClose,
}: {
    detail: BacktestDetailPayload;
    onClose: () => void;
}) {
    const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
    const [tradeFilter, setTradeFilter] = useState<'all' | 'wins' | 'losses'>('all');

    const eq = detail.equity_curve;
    const trades = detail.trades;
    const initEq = Number(detail.initial_equity ?? 10000);

    // Map trades onto nearest equity curve index for overlay markers
    const tradeMarkers = useMemo(() => {
        if (eq.length === 0 || trades.length === 0) return [];
        const eqTimes = eq.map((p) => Date.parse(p.timestamp_utc));

        const findNearestIndex = (targetIso: string): number => {
            const target = Date.parse(targetIso);
            let lo = 0;
            let hi = eqTimes.length - 1;
            while (lo < hi) {
                const mid = (lo + hi) >> 1;
                if (eqTimes[mid] < target) lo = mid + 1;
                else hi = mid;
            }
            return lo;
        };

        return trades.map((t) => ({
            trade: t,
            entryIdx: findNearestIndex(t.entry_time_utc),
            exitIdx: findNearestIndex(t.exit_time_utc),
        }));
    }, [eq, trades]);

    const filteredTrades = useMemo(() => {
        if (tradeFilter === 'wins') return trades.filter((t) => t.net_pnl_usd > 0);
        if (tradeFilter === 'losses') return trades.filter((t) => t.net_pnl_usd < 0);
        return trades;
    }, [trades, tradeFilter]);

    const summary = (detail.metrics?.summary ?? {}) as Record<string, unknown>;
    const oosEval = detail.metrics?.validation?.out_of_sample_evaluation;
    const costSens = detail.metrics?.validation?.cost_sensitivity ?? [];
    const walkForward = detail.metrics?.validation?.walk_forward;
    const riskHaltPct = 30.0;

    // Locate risk-halt index and longest underwater drawdown duration
    const riskHaltIdx = useMemo(() => {
        if (!detail.metrics?.risk_halted || eq.length === 0) return null;
        const haltTrade = trades.find((t) => t.exit_reason === 'risk_halt');
        if (haltTrade) {
            const target = Date.parse(haltTrade.exit_time_utc);
            const idx = eq.findIndex((p) => Date.parse(p.timestamp_utc) >= target);
            if (idx >= 0) return idx;
        }
        const ddIdx = eq.findIndex((p) => p.drawdown_pct >= riskHaltPct);
        return ddIdx >= 0 ? ddIdx : null;
    }, [detail.metrics?.risk_halted, eq, trades]);

    const maxDrawdownDurationBars = useMemo(() => {
        let best = 0;
        let cur = 0;
        for (const pt of eq) {
            if (pt.drawdown_pct > 0) {
                cur += 1;
                if (cur > best) best = cur;
            } else {
                cur = 0;
            }
        }
        return best;
    }, [eq]);

    const maxAbsCostNet = useMemo(
        () => Math.max(...costSens.map((r) => Math.abs(r.net_profit)), 1),
        [costSens]
    );

    // SVG dimensions
    const W = 760;
    const H_EQ = 220;
    const H_DD = 130;
    const PAD = { left: 64, right: 20, top: 16, bottom: 26 };
    const plotW = W - PAD.left - PAD.right;

    const eqGeom = useMemo(() => {
        if (eq.length < 2) return null;
        const vals = eq.map((p) => p.equity);
        const minV = Math.min(...vals, initEq);
        const maxV = Math.max(...vals, initEq);
        const span = Math.max(maxV - minV, 1.0);
        const padV = span * 0.08;
        const yMin = minV - padV;
        const yMax = maxV + padV;

        const xAt = (idx: number) => PAD.left + (idx / (eq.length - 1)) * plotW;
        const yAt = (v: number) => PAD.top + ((yMax - v) / (yMax - yMin)) * (H_EQ - PAD.top - PAD.bottom);

        const linePath = eq
            .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xAt(i).toFixed(1)} ${yAt(p.equity).toFixed(1)}`)
            .join(' ');
        const baselineY = yAt(initEq);
        const areaPath = `${linePath} L ${xAt(eq.length - 1).toFixed(1)} ${(H_EQ - PAD.bottom).toFixed(1)} L ${xAt(0).toFixed(1)} ${(H_EQ - PAD.bottom).toFixed(1)} Z`;

        return { xAt, yAt, yMin, yMax, linePath, areaPath, baselineY };
    }, [eq, initEq, plotW]);

    const ddGeom = useMemo(() => {
        if (eq.length < 2) return null;
        const maxDd = Math.max(...eq.map((p) => p.drawdown_pct), 1.0);
        const yMax = Math.ceil(maxDd * 1.15);
        const xAt = (idx: number) => PAD.left + (idx / (eq.length - 1)) * plotW;
        const yAt = (dd: number) => PAD.top + (dd / yMax) * (H_DD - PAD.top - PAD.bottom);

        const linePath = eq
            .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xAt(i).toFixed(1)} ${yAt(p.drawdown_pct).toFixed(1)}`)
            .join(' ');
        const areaPath = `M ${xAt(0).toFixed(1)} ${yAt(0).toFixed(1)} ${eq
            .map((p, i) => `L ${xAt(i).toFixed(1)} ${yAt(p.drawdown_pct).toFixed(1)}`)
            .join(' ')} L ${xAt(eq.length - 1).toFixed(1)} ${yAt(0).toFixed(1)} Z`;

        return { xAt, yAt, yMax, linePath, areaPath };
    }, [eq, plotW]);

    const hoveredPoint = hoveredIdx !== null && eq[hoveredIdx] ? eq[hoveredIdx] : null;

    // OOS comparison bars
    const oosBars = useMemo(() => {
        if (!oosEval) return [];
        return [
            { label: 'In-Sample', value: Number(oosEval.in_sample?.metrics?.net_profit ?? 0), color: 'bg-cyan-500' },
            { label: 'Out-of-Sample', value: Number(oosEval.out_of_sample?.metrics?.net_profit ?? 0), color: 'bg-emerald-500' },
            { label: 'OOS Buy & Hold', value: Number(oosEval.out_of_sample_benchmark?.metrics?.net_profit ?? 0), color: 'bg-slate-400' },
        ];
    }, [oosEval]);
    const maxAbsOos = Math.max(...oosBars.map((b) => Math.abs(b.value)), 1);

    return (
        <div className="rounded-xl border border-cyan-800/80 bg-slate-900 p-6 space-y-6">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-4">
                <div>
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded border border-cyan-800 bg-cyan-950 px-2 py-0.5 text-[11px] font-semibold text-cyan-300">
                            V1.1 VERIFIED VISUAL INSPECTOR
                        </span>
                        {detail.metrics?.risk_halted && (
                            <span className="rounded border border-amber-700 bg-amber-950 px-2 py-0.5 text-[11px] font-semibold text-amber-300">
                                DRAWDOWN RISK HALT TRIGGERED
                            </span>
                        )}
                        {oosEval?.anti_leakage_check?.passed === true && (
                            <span className="rounded border border-emerald-700 bg-emerald-950 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
                                ANTI-LEAKAGE PASS
                            </span>
                        )}
                    </div>
                    <h2 className="mt-2 text-xl font-bold text-slate-100">
                        {detail.experiment_name ?? detail.uuid.slice(0, 8)} — {detail.symbol} {detail.timeframe}
                    </h2>
                    <p className="text-xs text-slate-400">
                        Strategy: <span className="text-slate-200">{detail.strategy_name} v{detail.strategy_version}</span> ·
                        Execution: <span className="text-slate-200">{detail.metrics?.execution_model ?? 'next_bar_open'}</span> ·
                        Engine: <span className="text-slate-200">{detail.engine_version ?? '0.1.0'}</span>
                    </p>
                </div>
                <button
                    type="button"
                    onClick={onClose}
                    className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
                >
                    Close Inspector
                </button>
            </div>

            {/* Key Verified Metrics Strip */}
            <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
                {[
                    ['Net Profit', fmtUsd(detail.net_profit)],
                    ['Max Drawdown', detail.max_drawdown_pct !== null ? `${Number(detail.max_drawdown_pct).toFixed(2)}%` : 'N/A'],
                    ['Win Rate', detail.win_rate_pct !== null ? `${Number(detail.win_rate_pct).toFixed(2)}%` : 'N/A'],
                    ['Profit Factor', detail.profit_factor !== null ? Number(detail.profit_factor).toFixed(3) : 'N/A'],
                    ['Sharpe / Sortino', `${summary.sharpe_ratio ?? 'N/A'} / ${summary.sortino_ratio ?? 'N/A'}`],
                    ['Peak Leverage', summary.peak_leverage_ratio ? `${Number(summary.peak_leverage_ratio).toFixed(2)}x` : 'N/A'],
                ].map(([label, val]) => (
                    <div key={label} className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                        <div className="text-[11px] text-slate-400">{label}</div>
                        <div className="mt-1 font-mono text-sm font-semibold text-slate-100">{val}</div>
                    </div>
                ))}
            </div>

            {/* Equity Curve + Trade Markers */}
            <section className="rounded-xl border border-slate-800 bg-slate-950 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                    <div>
                        <h3 className="text-sm font-semibold text-slate-100">Equity Curve &amp; Trade Markers</h3>
                        <p className="text-[11px] text-slate-400">
                            ▲ Long Entry · ▼ Short Entry · Emerald/Rose circles mark trade exit realized equity
                        </p>
                    </div>
                    {hoveredPoint && (
                        <div className="rounded border border-slate-700 bg-slate-900 px-3 py-1 text-[11px] font-mono text-slate-200">
                            {fmtShortTs(hoveredPoint.timestamp_utc)} UTC · Eq: ${hoveredPoint.equity.toFixed(2)} · DD: -{hoveredPoint.drawdown_pct.toFixed(2)}%
                            {hoveredPoint.bar_close !== null && hoveredPoint.bar_close !== undefined ? ` · Px: ${hoveredPoint.bar_close}` : ''}
                        </div>
                    )}
                </div>

                {!eqGeom ? (
                    <p className="py-8 text-center text-xs text-slate-500">
                        Equity curve artifact unavailable for this run.
                    </p>
                ) : (
                    <svg
                        viewBox={`0 0 ${W} ${H_EQ}`}
                        className="w-full h-auto select-none"
                        onMouseLeave={() => setHoveredIdx(null)}
                        onMouseMove={(e) => {
                            const rect = e.currentTarget.getBoundingClientRect();
                            const relX = ((e.clientX - rect.left) / rect.width) * W;
                            const frac = Math.max(0, Math.min(1, (relX - PAD.left) / plotW));
                            setHoveredIdx(Math.round(frac * (eq.length - 1)));
                        }}
                    >
                        <defs>
                            <linearGradient id="eqFill" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="0%" stopColor="#22d3ee" stopOpacity="0.28" />
                                <stop offset="100%" stopColor="#22d3ee" stopOpacity="0.02" />
                            </linearGradient>
                        </defs>

                        {/* Horizontal grid lines */}
                        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                            const v = eqGeom.yMax - t * (eqGeom.yMax - eqGeom.yMin);
                            const y = eqGeom.yAt(v);
                            return (
                                <g key={t}>
                                    <line x1={PAD.left} x2={W - PAD.right} y1={y} y2={y} stroke="#1e293b" strokeWidth="1" />
                                    <text x={PAD.left - 8} y={y + 3} textAnchor="end" fill="#64748b" fontSize="10">
                                        ${v.toFixed(0)}
                                    </text>
                                </g>
                            );
                        })}

                        {/* Initial equity baseline */}
                        <line
                            x1={PAD.left}
                            x2={W - PAD.right}
                            y1={eqGeom.baselineY}
                            y2={eqGeom.baselineY}
                            stroke="#475569"
                            strokeDasharray="4 4"
                            strokeWidth="1"
                        />

                        {/* Equity area & line */}
                        <path d={eqGeom.areaPath} fill="url(#eqFill)" />
                        <path d={eqGeom.linePath} fill="none" stroke="#22d3ee" strokeWidth="2" />

                        {/* Trade Entry & Exit Markers */}
                        {tradeMarkers.map(({ trade, entryIdx, exitIdx }) => {
                            const ex = eqGeom.xAt(entryIdx);
                            const ey = eqGeom.yAt(eq[entryIdx].equity);
                            const xx = eqGeom.xAt(exitIdx);
                            const xy = eqGeom.yAt(eq[exitIdx].equity);
                            const isLong = trade.direction === 'long';
                            const isWin = trade.net_pnl_usd >= 0;
                            return (
                                <g key={trade.trade_id}>
                                    <polygon
                                        points={
                                            isLong
                                                ? `${ex},${ey - 5} ${ex - 4},${ey + 3} ${ex + 4},${ey + 3}`
                                                : `${ex},${ey + 5} ${ex - 4},${ey - 3} ${ex + 4},${ey - 3}`
                                        }
                                        fill={isLong ? '#38bdf8' : '#f59e0b'}
                                        opacity="0.9"
                                    >
                                        <title>{`#${trade.trade_id} ${trade.direction.toUpperCase()} entry @ ${trade.entry_price}`}</title>
                                    </polygon>
                                    <circle
                                        cx={xx}
                                        cy={xy}
                                        r="3.2"
                                        fill={isWin ? '#10b981' : '#f43f5e'}
                                        stroke="#0f172a"
                                        strokeWidth="1"
                                    >
                                        <title>{`#${trade.trade_id} exit (${trade.exit_reason}): ${fmtUsd(trade.net_pnl_usd)}`}</title>
                                    </circle>
                                </g>
                            );
                        })}

                        {/* Risk-Halt Annotation Line */}
                        {riskHaltIdx !== null && eq[riskHaltIdx] && (
                            <g>
                                <line
                                    x1={eqGeom.xAt(riskHaltIdx)}
                                    x2={eqGeom.xAt(riskHaltIdx)}
                                    y1={PAD.top}
                                    y2={H_EQ - PAD.bottom}
                                    stroke="#f59e0b"
                                    strokeDasharray="4 3"
                                    strokeWidth="1.5"
                                />
                                <rect
                                    x={Math.min(W - PAD.right - 74, Math.max(PAD.left, eqGeom.xAt(riskHaltIdx) - 34))}
                                    y={PAD.top + 2}
                                    width="68"
                                    height="16"
                                    rx="3"
                                    fill="#451a03"
                                    stroke="#f59e0b"
                                    strokeWidth="0.8"
                                />
                                <text
                                    x={Math.min(W - PAD.right - 40, Math.max(PAD.left + 34, eqGeom.xAt(riskHaltIdx)))}
                                    y={PAD.top + 13}
                                    textAnchor="middle"
                                    fill="#fcd34d"
                                    fontSize="9"
                                    fontWeight="600"
                                >
                                    RISK HALT
                                </text>
                            </g>
                        )}

                        {/* Hover Crosshair */}
                        {hoveredIdx !== null && eq[hoveredIdx] && (
                            <g>
                                <line
                                    x1={eqGeom.xAt(hoveredIdx)}
                                    x2={eqGeom.xAt(hoveredIdx)}
                                    y1={PAD.top}
                                    y2={H_EQ - PAD.bottom}
                                    stroke="#94a3b8"
                                    strokeDasharray="3 3"
                                    strokeWidth="1"
                                />
                                <circle
                                    cx={eqGeom.xAt(hoveredIdx)}
                                    cy={eqGeom.yAt(eq[hoveredIdx].equity)}
                                    r="4"
                                    fill="#22d3ee"
                                    stroke="#0f172a"
                                    strokeWidth="1.5"
                                />
                            </g>
                        )}

                        {/* X-axis start/mid/end dates */}
                        {[0, Math.floor(eq.length / 2), eq.length - 1].map((idx) => (
                            <text
                                key={idx}
                                x={eqGeom.xAt(idx)}
                                y={H_EQ - 6}
                                textAnchor={idx === 0 ? 'start' : idx === eq.length - 1 ? 'end' : 'middle'}
                                fill="#64748b"
                                fontSize="10"
                            >
                                {fmtShortTs(eq[idx].timestamp_utc)}
                            </text>
                        ))}
                    </svg>
                )}
            </section>

            {/* Failed Run Diagnostic Banner */}
            {detail.status === 'failed' && (
                <section className="rounded-xl border border-rose-800 bg-rose-950/40 p-4 space-y-2">
                    <h3 className="text-sm font-semibold text-rose-200">Failed Experiment Diagnostics</h3>
                    <p className="font-mono text-xs text-rose-300">
                        {detail.error_message ?? 'No error message recorded.'}
                    </p>
                    <p className="text-[11px] text-rose-200/80">
                        Failed runs are preserved permanently in MariaDB for audit lineage. No synthetic equity curve or metrics are fabricated.
                    </p>
                </section>
            )}

            {/* Underwater Drawdown Chart */}
            <section className="rounded-xl border border-slate-800 bg-slate-950 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                    <h3 className="text-sm font-semibold text-slate-100">Underwater Drawdown Curve (%)</h3>
                    <span className="text-[11px] font-mono text-slate-400">
                        Longest underwater span: {maxDrawdownDurationBars} bar(s) · Halt threshold ref: -{riskHaltPct.toFixed(0)}%
                    </span>
                </div>
                {!ddGeom ? (
                    <p className="py-6 text-center text-xs text-slate-500">Drawdown data unavailable.</p>
                ) : (
                    <svg viewBox={`0 0 ${W} ${H_DD}`} className="w-full h-auto select-none">
                        {[0, 0.5, 1].map((t) => {
                            const dd = t * ddGeom.yMax;
                            const y = ddGeom.yAt(dd);
                            return (
                                <g key={t}>
                                    <line x1={PAD.left} x2={W - PAD.right} y1={y} y2={y} stroke="#1e293b" strokeWidth="1" />
                                    <text x={PAD.left - 8} y={y + 3} textAnchor="end" fill="#64748b" fontSize="10">
                                        -{dd.toFixed(1)}%
                                    </text>
                                </g>
                            );
                        })}
                        {riskHaltPct <= ddGeom.yMax && (
                            <line
                                x1={PAD.left}
                                x2={W - PAD.right}
                                y1={ddGeom.yAt(riskHaltPct)}
                                y2={ddGeom.yAt(riskHaltPct)}
                                stroke="#f59e0b"
                                strokeDasharray="4 4"
                                strokeWidth="1"
                            />
                        )}
                        <path d={ddGeom.areaPath} fill="#f43f5e" fillOpacity="0.22" />
                        <path d={ddGeom.linePath} fill="none" stroke="#fb7185" strokeWidth="1.8" />
                        {riskHaltIdx !== null && eq[riskHaltIdx] && (
                            <line
                                x1={ddGeom.xAt(riskHaltIdx)}
                                x2={ddGeom.xAt(riskHaltIdx)}
                                y1={PAD.top}
                                y2={H_DD - PAD.bottom}
                                stroke="#f59e0b"
                                strokeDasharray="4 3"
                                strokeWidth="1.5"
                            />
                        )}
                        {hoveredIdx !== null && eq[hoveredIdx] && (
                            <line
                                x1={ddGeom.xAt(hoveredIdx)}
                                x2={ddGeom.xAt(hoveredIdx)}
                                y1={PAD.top}
                                y2={H_DD - PAD.bottom}
                                stroke="#94a3b8"
                                strokeDasharray="3 3"
                                strokeWidth="1"
                            />
                        )}
                    </svg>
                )}
            </section>

            {/* Out-of-Sample Comparison + Cost Sensitivity + Walk-Forward */}
            <div className="grid gap-4 lg:grid-cols-2">
                <section className="rounded-xl border border-slate-800 bg-slate-950 p-4 space-y-3">
                    <h3 className="text-sm font-semibold text-slate-100">
                        In-Sample vs Out-of-Sample vs Passive Benchmark
                    </h3>
                    {oosBars.length === 0 ? (
                        <p className="text-xs text-slate-500">No out-of-sample validation report stored for this run.</p>
                    ) : (
                        <div className="space-y-3">
                            {oosBars.map((bar) => {
                                const widthPct = Math.max(4, Math.round((Math.abs(bar.value) / maxAbsOos) * 100));
                                return (
                                    <div key={bar.label} className="space-y-1">
                                        <div className="flex justify-between text-xs">
                                            <span className="text-slate-300">{bar.label}</span>
                                            <span className={`font-mono font-semibold ${bar.value >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                                {fmtUsd(bar.value)}
                                            </span>
                                        </div>
                                        <div className="h-2.5 w-full rounded-full bg-slate-800 overflow-hidden">
                                            <div
                                                className={`h-full rounded-full ${bar.value >= 0 ? bar.color : 'bg-rose-500'}`}
                                                style={{ width: `${widthPct}%` }}
                                            />
                                        </div>
                                    </div>
                                );
                            })}
                            <p className="text-[11px] text-slate-500 pt-1">
                                Chronological split ({Math.round((oosEval?.train_ratio ?? 0.7) * 100)}% train / {Math.round((1 - (oosEval?.train_ratio ?? 0.7)) * 100)}% holdout).
                                Outperforms passive OOS: <strong className="text-slate-300">{oosEval?.outperforms_passive_oos ? 'Yes' : 'No'}</strong>.
                            </p>
                        </div>
                    )}
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-950 p-4 space-y-3">
                    <h3 className="text-sm font-semibold text-slate-100">
                        Transaction Cost Sensitivity &amp; Walk-Forward Folds
                    </h3>
                    {costSens.length > 0 && (
                        <>
                            <div className="space-y-2">
                                {costSens.map((row) => {
                                    const pct = Math.max(4, Math.round((Math.abs(row.net_profit) / maxAbsCostNet) * 100));
                                    return (
                                        <div key={`bar-${row.cost_multiplier}`} className="flex items-center gap-2 text-[11px] font-mono">
                                            <span className="w-8 text-cyan-300">{row.cost_multiplier}x</span>
                                            <div className="flex-1 h-2 rounded bg-slate-800 overflow-hidden">
                                                <div
                                                    className={`h-full rounded ${row.net_profit >= 0 ? 'bg-emerald-500' : 'bg-rose-500'}`}
                                                    style={{ width: `${pct}%` }}
                                                />
                                            </div>
                                            <span className={`w-24 text-right ${row.net_profit >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                                {fmtUsd(row.net_profit)}
                                            </span>
                                        </div>
                                    );
                                })}
                            </div>
                            <table className="w-full text-left text-[11px] font-mono pt-1">
                                <thead className="border-b border-slate-800 text-slate-400">
                                    <tr>
                                        <th className="py-1">Cost Mult</th>
                                        <th className="py-1">Total Costs</th>
                                        <th className="py-1">Net Profit</th>
                                        <th className="py-1">Max DD</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-slate-800/70">
                                    {costSens.map((row) => (
                                        <tr key={row.cost_multiplier}>
                                            <td className="py-1 text-cyan-300">{row.cost_multiplier}x</td>
                                            <td className="py-1 text-slate-300">${row.total_costs_usd.toFixed(2)}</td>
                                            <td className={`py-1 ${row.net_profit >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                                {fmtUsd(row.net_profit)}
                                            </td>
                                            <td className="py-1 text-slate-300">{row.max_drawdown_pct.toFixed(2)}%</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </>
                    )}
                    {walkForward?.folds && walkForward.folds.length > 0 && (
                        <div className="pt-2 border-t border-slate-800">
                            <div className="text-[11px] text-slate-400 mb-1">
                                Walk-Forward OOS Folds ({walkForward.positive_oos_folds}/{walkForward.n_folds} positive · mean OOS {fmtUsd(walkForward.mean_oos_net_profit)})
                            </div>
                            <div className="grid grid-cols-3 gap-2">
                                {walkForward.folds.map((f) => (
                                    <div key={f.fold} className="rounded border border-slate-800 bg-slate-900 p-2 text-[11px] font-mono">
                                        <div className="text-slate-400">Fold {f.fold} ({f.test_bars}b)</div>
                                        <div className={f.out_of_sample_net_profit >= 0 ? 'text-emerald-300 font-semibold' : 'text-rose-300 font-semibold'}>
                                            {fmtUsd(f.out_of_sample_net_profit)}
                                        </div>
                                        <div className="text-slate-500">DD {f.out_of_sample_max_drawdown_pct.toFixed(1)}%</div>
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </section>
            </div>

            {/* Trade Ledger */}
            <section className="rounded-xl border border-slate-800 bg-slate-950 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                    <h3 className="text-sm font-semibold text-slate-100">Simulated Trade Ledger ({filteredTrades.length})</h3>
                    <div className="flex gap-1 text-xs">
                        {(['all', 'wins', 'losses'] as const).map((f) => (
                            <button
                                key={f}
                                type="button"
                                onClick={() => setTradeFilter(f)}
                                className={`rounded px-2.5 py-1 capitalize ${
                                    tradeFilter === f
                                        ? 'bg-cyan-950 text-cyan-300 border border-cyan-700'
                                        : 'bg-slate-900 text-slate-400 border border-slate-800'
                                }`}
                            >
                                {f}
                            </button>
                        ))}
                    </div>
                </div>
                {filteredTrades.length === 0 ? (
                    <p className="text-xs text-slate-500 py-4 text-center">No simulated trades match this filter.</p>
                ) : (
                    <div className="max-h-64 overflow-y-auto">
                        <table className="w-full text-left text-[11px] font-mono">
                            <thead className="sticky top-0 bg-slate-950 border-b border-slate-800 text-slate-400">
                                <tr>
                                    <th className="py-1.5 pr-2">#</th>
                                    <th className="py-1.5 pr-2">Dir</th>
                                    <th className="py-1.5 pr-2">Entry (UTC)</th>
                                    <th className="py-1.5 pr-2">Exit (UTC)</th>
                                    <th className="py-1.5 pr-2">Px In → Out</th>
                                    <th className="py-1.5 pr-2">Costs</th>
                                    <th className="py-1.5 pr-2">Net PnL</th>
                                    <th className="py-1.5">Reason</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-800/60">
                                {filteredTrades.map((t) => (
                                    <tr key={t.trade_id} className="hover:bg-slate-900/80">
                                        <td className="py-1.5 pr-2 text-slate-400">{t.trade_id}</td>
                                        <td className={`py-1.5 pr-2 uppercase ${t.direction === 'long' ? 'text-sky-300' : 'text-amber-300'}`}>
                                            {t.direction}
                                        </td>
                                        <td className="py-1.5 pr-2 text-slate-300">{fmtShortTs(t.entry_time_utc)}</td>
                                        <td className="py-1.5 pr-2 text-slate-300">{fmtShortTs(t.exit_time_utc)}</td>
                                        <td className="py-1.5 pr-2 text-slate-300">
                                            {t.entry_price} → {t.exit_price}
                                        </td>
                                        <td className="py-1.5 pr-2 text-slate-400">
                                            ${(t.spread_cost_usd + t.slippage_cost_usd + t.commission_usd).toFixed(2)}
                                        </td>
                                        <td className={`py-1.5 pr-2 font-semibold ${t.net_pnl_usd >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                            {fmtUsd(t.net_pnl_usd)}
                                        </td>
                                        <td className="py-1.5 text-slate-400">{t.exit_reason}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </section>
        </div>
    );
}
