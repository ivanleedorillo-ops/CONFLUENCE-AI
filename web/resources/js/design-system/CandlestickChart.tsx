import React, { useEffect, useMemo, useRef, useState } from 'react';
import { IconCandles, IconMaximize, IconX } from './icons';
import { EmptyState, StatusBadge } from './primitives';
import type { V19Bar, V19JournalEntry, V19Position } from './types';

export type ChartTimeframe = 'M1' | 'M5' | 'M15' | 'H1' | 'H4' | 'D1';
const ALL_TIMEFRAMES: ChartTimeframe[] = ['M1', 'M5', 'M15', 'H1', 'H4', 'D1'];

function computeSma(bars: V19Bar[], period: number): Array<number | null> {
    const out: Array<number | null> = [];
    let sum = 0;
    for (let i = 0; i < bars.length; i++) {
        sum += bars[i].close;
        if (i >= period) sum -= bars[i - period].close;
        out.push(i >= period - 1 ? sum / period : null);
    }
    return out;
}

function computeEma(bars: V19Bar[], period: number): Array<number | null> {
    const out: Array<number | null> = [];
    const k = 2 / (period + 1);
    let ema: number | null = null;
    for (let i = 0; i < bars.length; i++) {
        const c = bars[i].close;
        if (i < period - 1) {
            out.push(null);
        } else if (i === period - 1) {
            let s = 0;
            for (let j = 0; j < period; j++) s += bars[j].close;
            ema = s / period;
            out.push(ema);
        } else {
            ema = c * k + (ema as number) * (1 - k);
            out.push(ema);
        }
    }
    return out;
}

export function CandlestickChart({
    frames,
    quarantinedFrames,
    bid,
    ask,
    spreadPoints,
    positions = [],
    journalEntries = [],
    initialTimeframe = 'M15',
    height = 380,
    compact = false,
}: {
    frames?: Record<string, V19Bar[]>;
    quarantinedFrames?: Record<string, V19Bar[]>;
    bid?: number;
    ask?: number;
    spreadPoints?: number;
    positions?: V19Position[];
    journalEntries?: V19JournalEntry[];
    initialTimeframe?: ChartTimeframe;
    height?: number;
    compact?: boolean;
}) {
    const [timeframe, setTimeframe] = useState<ChartTimeframe>(initialTimeframe);
    const [zoomCount, setZoomCount] = useState(compact ? 56 : 72);
    const [panOffset, setPanOffset] = useState(0);
    const [hoverIndex, setHoverIndex] = useState<number | null>(null);
    const [showSma20, setShowSma20] = useState(true);
    const [showEma50, setShowEma50] = useState(false);
    const [fullscreen, setFullscreen] = useState(false);
    const dragRef = useRef<{ active: boolean; startX: number; startPan: number }>({
        active: false,
        startX: 0,
        startPan: 0,
    });

    useEffect(() => {
        if (!fullscreen) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') setFullscreen(false);
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [fullscreen]);

    const verifiedBars = frames?.[timeframe] ?? [];
    const quarantinedBars = quarantinedFrames?.[timeframe] ?? [];
    const bars = verifiedBars.length > 0 ? verifiedBars : quarantinedBars;
    const isQuarantined = verifiedBars.length === 0 && quarantinedBars.length > 0;

    const availableMap = useMemo(() => {
        const out: Record<ChartTimeframe, boolean> = {
            M1: false,
            M5: false,
            M15: false,
            H1: false,
            H4: false,
            D1: false,
        };
        for (const tf of ALL_TIMEFRAMES) {
            out[tf] = ((frames?.[tf]?.length ?? 0) + (quarantinedFrames?.[tf]?.length ?? 0)) > 0;
        }
        return out;
    }, [frames, quarantinedFrames]);

    const smaAll = useMemo(() => computeSma(bars, 20), [bars]);
    const emaAll = useMemo(() => computeEma(bars, 50), [bars]);

    const { visibleBars, startIdx } = useMemo(() => {
        if (!bars.length) return { visibleBars: [] as V19Bar[], startIdx: 0 };
        const count = Math.max(16, Math.min(bars.length, zoomCount));
        const maxPan = Math.max(0, bars.length - count);
        const safePan = Math.max(0, Math.min(maxPan, panOffset));
        const end = bars.length - safePan;
        const start = Math.max(0, end - count);
        return { visibleBars: bars.slice(start, end), startIdx: start };
    }, [bars, zoomCount, panOffset]);

    const W = 960;
    const H = fullscreen ? 540 : height;
    const padL = 14;
    const padR = 78;
    const padT = 22;
    const padB = 34;

    const openPos = useMemo(
        () => positions.filter((p) => p.management_status !== 'CLOSED' && p.symbol === 'XAUUSD'),
        [positions]
    );

    const tradeMarkers = useMemo(() => {
        if (!visibleBars.length) return [];
        const firstMs = visibleBars[0].ms;
        const lastMs = visibleBars[visibleBars.length - 1].ms;
        const out: Array<{ idx: number; price: number; side: string; label: string }> = [];
        for (const tr of journalEntries) {
            if (tr.symbol !== 'XAUUSD') continue;
            const price = tr.before_entry.planned_entry ?? tr.before_entry.planned_entry_price;
            if (!price) continue;
            // Match timestamp if within visible window
            const rawUtc = (tr as unknown as { updated_at_utc?: string }).updated_at_utc;
            const tMs = rawUtc ? Date.parse(rawUtc) : NaN;
            if (!Number.isFinite(tMs) || tMs < firstMs || tMs > lastMs) continue;
            let bestIdx = 0;
            let bestDiff = Infinity;
            for (let i = 0; i < visibleBars.length; i++) {
                const diff = Math.abs(visibleBars[i].ms - tMs);
                if (diff < bestDiff) {
                    bestDiff = diff;
                    bestIdx = i;
                }
            }
            out.push({
                idx: bestIdx,
                price,
                side: tr.before_entry.intended_direction,
                label: tr.after_exit?.infrastructure_test_trade ? 'Infra Test' : tr.before_entry.intended_direction,
            });
        }
        return out;
    }, [visibleBars, journalEntries]);

    const hovered = hoverIndex !== null ? visibleBars[hoverIndex] : visibleBars[visibleBars.length - 1];

    const renderBody = () => {
        if (!visibleBars.length) {
            return (
                <div className="py-6">
                    <EmptyState
                        icon={<IconCandles size={22} />}
                        title={`No genuine ${timeframe} gold candles available yet`}
                        description="CONFLUENCE AI never fabricates missing candles. Switch to an available timeframe or start Data Gathering while MetaTrader 5 is connected."
                    />
                </div>
            );
        }

        const prices = [
            ...visibleBars.flatMap((b) => [b.high, b.low]),
            ...(bid !== undefined ? [bid] : []),
            ...(ask !== undefined ? [ask] : []),
            ...openPos.flatMap((p) => [p.original_entry_price, p.current_stop_loss, p.current_take_profit].filter((x) => x > 0)),
        ];
        const minP = Math.min(...prices);
        const maxP = Math.max(...prices);
        const span = Math.max(maxP - minP, 0.5);
        const plotW = W - padL - padR;
        const plotH = H - padT - padB;
        const stepX = plotW / Math.max(visibleBars.length, 1);
        const bodyW = Math.max(3, Math.min(12, stepX * 0.62));
        const yOf = (p: number) => padT + ((maxP - p) / span) * plotH;

        const buildLinePath = (series: Array<number | null>) => {
            let d = '';
            for (let i = 0; i < visibleBars.length; i++) {
                const v = series[startIdx + i];
                if (v === null || v === undefined) continue;
                const x = padL + i * stepX + stepX / 2;
                const y = yOf(v);
                d += d ? ` L ${x.toFixed(1)} ${y.toFixed(1)}` : `M ${x.toFixed(1)} ${y.toFixed(1)}`;
            }
            return d;
        };

        const smaPath = showSma20 ? buildLinePath(smaAll) : '';
        const emaPath = showEma50 ? buildLinePath(emaAll) : '';

        return (
            <div
                className="relative overflow-hidden rounded-lg border select-none cursor-grab active:cursor-grabbing"
                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)' }}
                onMouseDown={(e) => {
                    dragRef.current = { active: true, startX: e.clientX, startPan: panOffset };
                }}
                onMouseUp={() => {
                    dragRef.current.active = false;
                }}
                onMouseLeave={() => {
                    dragRef.current.active = false;
                    setHoverIndex(null);
                }}
                onMouseMove={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    const relX = ((e.clientX - rect.left) / rect.width) * W;
                    const idx = Math.floor((relX - padL) / stepX);
                    if (idx >= 0 && idx < visibleBars.length) setHoverIndex(idx);
                    if (dragRef.current.active) {
                        const dxBars = Math.round((e.clientX - dragRef.current.startX) / 14);
                        const maxPan = Math.max(0, bars.length - Math.min(bars.length, zoomCount));
                        setPanOffset(Math.max(0, Math.min(maxPan, dragRef.current.startPan + dxBars)));
                    }
                }}
            >
                <svg
                    viewBox={`0 0 ${W} ${H}`}
                    className="w-full h-auto block"
                    role="img"
                    aria-label={`Interactive XAUUSD ${timeframe} candlestick chart displaying ${visibleBars.length} candles`}
                >
                    {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                        const p = maxP - t * span;
                        const y = padT + t * plotH;
                        return (
                            <g key={t}>
                                <line x1={padL} x2={W - padR} y1={y} y2={y} stroke="var(--chart-grid)" strokeDasharray="3 3" />
                                <text
                                    x={W - padR + 8}
                                    y={y + 4}
                                    fill="var(--chart-axis)"
                                    fontSize="10.5"
                                    fontFamily="var(--font-mono)"
                                >
                                    {p.toFixed(2)}
                                </text>
                            </g>
                        );
                    })}

                    {/* Optional deterministic indicator overlays */}
                    {smaPath && <path d={smaPath} fill="none" stroke="var(--accent-gold)" strokeWidth="1.6" opacity="0.9" />}
                    {emaPath && <path d={emaPath} fill="none" stroke="var(--info)" strokeWidth="1.5" strokeDasharray="5 3" opacity="0.85" />}

                    {/* Ask & Bid price lines */}
                    {ask !== undefined && ask >= minP && ask <= maxP && (
                        <line x1={padL} x2={W - padR} y1={yOf(ask)} y2={yOf(ask)} stroke="var(--chart-bear)" strokeDasharray="2 4" strokeWidth="1" opacity="0.7" />
                    )}
                    {bid !== undefined && bid >= minP && bid <= maxP && (
                        <g>
                            <line x1={padL} x2={W - padR} y1={yOf(bid)} y2={yOf(bid)} stroke="var(--chart-bull)" strokeDasharray="4 3" strokeWidth="1.2" />
                            <rect x={W - padR + 2} y={yOf(bid) - 9} width={72} height={18} rx={4} fill="var(--chart-bull)" />
                            <text x={W - padR + 8} y={yOf(bid) + 3.5} fill="#fffef4" fontSize="10" fontFamily="var(--font-mono)" fontWeight="700">
                                {bid.toFixed(2)}
                            </text>
                        </g>
                    )}

                    {/* Open native MT5 position Entry / SL / TP lines */}
                    {openPos.map((pos) => (
                        <g key={pos.position_ticket}>
                            <line x1={padL} x2={W - padR} y1={yOf(pos.original_entry_price)} y2={yOf(pos.original_entry_price)} stroke="var(--accent)" strokeWidth="1.6" />
                            {pos.current_stop_loss > 0 && (
                                <line x1={padL} x2={W - padR} y1={yOf(pos.current_stop_loss)} y2={yOf(pos.current_stop_loss)} stroke="var(--chart-sl)" strokeDasharray="6 3" strokeWidth="1.5" />
                            )}
                            {pos.current_take_profit > 0 && (
                                <line x1={padL} x2={W - padR} y1={yOf(pos.current_take_profit)} y2={yOf(pos.current_take_profit)} stroke="var(--chart-tp)" strokeDasharray="6 3" strokeWidth="1.5" />
                            )}
                        </g>
                    ))}

                    {/* Candlesticks (visually distinguishing completed vs forming latest candle) */}
                    {visibleBars.map((b, i) => {
                        const cx = padL + i * stepX + stepX / 2;
                        const bull = b.close >= b.open;
                        const color = bull ? 'var(--chart-bull)' : 'var(--chart-bear)';
                        const topY = yOf(Math.max(b.open, b.close));
                        const botY = yOf(Math.min(b.open, b.close));
                        const isForming = Boolean(b.forming);
                        return (
                            <g key={b.ms}>
                                <line x1={cx} x2={cx} y1={yOf(b.high)} y2={yOf(b.low)} stroke={color} strokeWidth="1.2" opacity={isForming ? 0.75 : 1} />
                                <rect
                                    x={cx - bodyW / 2}
                                    y={topY}
                                    width={bodyW}
                                    height={Math.max(1.8, botY - topY)}
                                    fill={isForming ? 'transparent' : color}
                                    stroke={color}
                                    strokeWidth={isForming ? 1.5 : 0}
                                    strokeDasharray={isForming ? '2 1' : undefined}
                                    rx="1"
                                />
                            </g>
                        );
                    })}

                    {/* Historical trade markers */}
                    {tradeMarkers.map((tm, idx) => {
                        const cx = padL + tm.idx * stepX + stepX / 2;
                        const cy = yOf(tm.price);
                        const isBuy = tm.side === 'BUY';
                        return (
                            <g key={idx}>
                                <circle cx={cx} cy={cy} r={5} fill={isBuy ? 'var(--chart-bull)' : 'var(--chart-bear)'} stroke="var(--bg-surface)" strokeWidth="1.5" />
                            </g>
                        );
                    })}

                    {/* Crosshair */}
                    {hoverIndex !== null && visibleBars[hoverIndex] && (
                        <g>
                            <line
                                x1={padL + hoverIndex * stepX + stepX / 2}
                                x2={padL + hoverIndex * stepX + stepX / 2}
                                y1={padT}
                                y2={H - padB}
                                stroke="var(--border-strong)"
                                strokeDasharray="3 3"
                            />
                            <line
                                x1={padL}
                                x2={W - padR}
                                y1={yOf(visibleBars[hoverIndex].close)}
                                y2={yOf(visibleBars[hoverIndex].close)}
                                stroke="var(--border-strong)"
                                strokeDasharray="3 3"
                            />
                        </g>
                    )}

                    {/* Time labels */}
                    {[0, Math.floor(visibleBars.length / 3), Math.floor((visibleBars.length * 2) / 3), visibleBars.length - 1].map((idx, k) => {
                        const bar = visibleBars[idx];
                        if (!bar) return null;
                        const cx = padL + idx * stepX + stepX / 2;
                        const label = new Date(bar.ms).toISOString().slice(5, 16).replace('T', ' ');
                        return (
                            <text
                                key={k}
                                x={Math.min(W - padR - 58, Math.max(padL, cx - 34))}
                                y={H - 10}
                                fill="var(--chart-axis)"
                                fontSize="10"
                                fontFamily="var(--font-mono)"
                            >
                                {label}
                            </text>
                        );
                    })}
                </svg>
            </div>
        );
    };

    return (
        <div
            className={`${fullscreen ? 'fixed inset-3 sm:inset-5 z-50 flex flex-col justify-between p-4 sm:p-5 overflow-auto' : 'p-4'} cf-card`}
            style={fullscreen ? { boxShadow: 'var(--shadow-elevated)' } : undefined}
        >
            {/* Top Toolbar: Gold Identity + Timeframes + Overlays + Zoom/Fullscreen */}
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    <span
                        className="inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-extrabold tracking-tight"
                        style={{
                            borderColor: 'color-mix(in srgb, var(--accent-gold) 65%, var(--border-subtle))',
                            background: 'color-mix(in srgb, var(--accent-gold) 16%, transparent)',
                            color: 'var(--text-primary)',
                        }}
                    >
                        XAUUSD
                    </span>
                    <div className="inline-flex rounded-lg border p-0.5" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)' }} role="group" aria-label="Chart timeframe selector">
                        {ALL_TIMEFRAMES.map((tf) => {
                            const active = tf === timeframe;
                            const hasData = availableMap[tf];
                            return (
                                <button
                                    key={tf}
                                    type="button"
                                    onClick={() => {
                                        setTimeframe(tf);
                                        setPanOffset(0);
                                        setHoverIndex(null);
                                    }}
                                    className="rounded-md px-2 py-1 text-[11px] font-bold transition cursor-pointer"
                                    style={{
                                        background: active ? 'var(--bg-surface)' : 'transparent',
                                        color: active ? 'var(--accent)' : hasData ? 'var(--text-secondary)' : 'var(--disabled-text)',
                                    }}
                                    title={hasData ? `${tf} candles available` : `${tf} — no candles loaded`}
                                    aria-pressed={active}
                                >
                                    {tf}
                                </button>
                            );
                        })}
                    </div>
                    {isQuarantined && <StatusBadge label="Read-Only Observation" tone="warning" compact />}
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                    <button
                        type="button"
                        onClick={() => setShowSma20((v) => !v)}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-[11px]"
                        style={showSma20 ? { borderColor: 'var(--accent-gold)', color: 'var(--text-primary)' } : undefined}
                        aria-pressed={showSma20}
                    >
                        SMA 20
                    </button>
                    <button
                        type="button"
                        onClick={() => setShowEma50((v) => !v)}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-[11px]"
                        style={showEma50 ? { borderColor: 'var(--info)', color: 'var(--info)' } : undefined}
                        aria-pressed={showEma50}
                    >
                        EMA 50
                    </button>
                    <button
                        type="button"
                        onClick={() => setZoomCount((z) => Math.max(16, Math.round(z * 0.75)))}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-xs"
                        aria-label="Zoom in chart"
                        title="Zoom in"
                    >
                        +
                    </button>
                    <button
                        type="button"
                        onClick={() => setZoomCount((z) => Math.min(Math.max(bars.length, 16), Math.round(z * 1.35)))}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-xs"
                        aria-label="Zoom out chart"
                        title="Zoom out"
                    >
                        −
                    </button>
                    <button
                        type="button"
                        onClick={() => {
                            setZoomCount(compact ? 56 : 72);
                            setPanOffset(0);
                        }}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-[11px]"
                    >
                        Reset
                    </button>
                    <button
                        type="button"
                        onClick={() => setFullscreen((f) => !f)}
                        className="cf-btn cf-btn-outline p-1.5 min-h-0"
                        aria-label={fullscreen ? 'Close expanded chart' : 'Expand chart'}
                        title={fullscreen ? 'Close expanded chart' : 'Expand chart'}
                    >
                        {fullscreen ? <IconX size={14} /> : <IconMaximize size={14} />}
                    </button>
                </div>
            </div>

            {/* Live Quote & OHLC Strip */}
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
                <div className="flex flex-wrap items-center gap-3 font-mono">
                    <span>
                        <span style={{ color: 'var(--text-muted)' }}>Bid </span>
                        <strong style={{ color: 'var(--pnl-pos)' }}>{bid !== undefined ? bid.toFixed(2) : '—'}</strong>
                    </span>
                    <span>
                        <span style={{ color: 'var(--text-muted)' }}>Ask </span>
                        <strong style={{ color: 'var(--pnl-neg)' }}>{ask !== undefined ? ask.toFixed(2) : '—'}</strong>
                    </span>
                    <span>
                        <span style={{ color: 'var(--text-muted)' }}>Spread </span>
                        <strong>{spreadPoints !== undefined ? `${spreadPoints} pts` : '—'}</strong>
                    </span>
                </div>
                {hovered && (
                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        <span>O {hovered.open.toFixed(2)}</span>
                        <span>H {hovered.high.toFixed(2)}</span>
                        <span>L {hovered.low.toFixed(2)}</span>
                        <span>
                            C{' '}
                            <strong style={{ color: hovered.close >= hovered.open ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}>
                                {hovered.close.toFixed(2)}
                            </strong>
                        </span>
                        <span className="rounded px-1.5 py-0.5 text-[10px] font-sans font-semibold" style={{ background: 'var(--bg-surface-2)', color: 'var(--text-secondary)' }}>
                            {hovered.forming ? 'Forming candle' : 'Completed candle'}
                        </span>
                    </div>
                )}
            </div>

            {renderBody()}

            {/* Compact Legend */}
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                <div className="flex flex-wrap items-center gap-3">
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--chart-bull)' }} /> Up (completed)
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-2.5 w-2.5 rounded-sm border border-dashed" style={{ borderColor: 'var(--chart-bull)' }} /> Forming
                    </span>
                    {showSma20 && (
                        <span className="inline-flex items-center gap-1.5">
                            <span className="h-0.5 w-3.5" style={{ background: 'var(--accent-gold)' }} /> SMA 20
                        </span>
                    )}
                    {showEma50 && (
                        <span className="inline-flex items-center gap-1.5">
                            <span className="h-0.5 w-3.5 border-t-2 border-dashed" style={{ borderColor: 'var(--info)' }} /> EMA 50
                        </span>
                    )}
                </div>
                <span>Drag chart to pan · Completed candles only for strategy signals</span>
            </div>
        </div>
    );
}
