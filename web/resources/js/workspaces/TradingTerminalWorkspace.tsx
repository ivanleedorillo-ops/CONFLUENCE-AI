import React, { useMemo, useRef, useState } from 'react';
import type { AdaptiveResearchOverviewState } from '../Components/AdaptiveResearchCenter';
import type { LabAndWorkerState } from '../Components/ExperimentationLab';
import { PaperTerminal } from '../Components/PaperTerminal';
import {
    IconAlert,
    IconCandles,
    IconClock,
    IconLock,
    IconMaximize,
    IconOctagonStop,
    IconRefresh,
    IconShield,
} from '../design-system/icons';
import {
    EmptyState,
    PageHeader,
    SectionHeader,
    SegmentedControl,
    StatusBadge,
    TechnicalDetails,
    badgeToneFromSystemStatus,
} from '../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type V19Bar,
    type V19StatusPayload,
    type WorkspaceKey,
} from '../design-system/types';

function InteractiveCandlestickChart({
    bars,
    timeframe,
    bid,
    ask,
    quarantined,
    positions,
}: {
    bars: V19Bar[];
    timeframe: string;
    bid?: number;
    ask?: number;
    quarantined: boolean;
    positions: V19StatusPayload['positions'];
}) {
    const [zoomCount, setZoomCount] = useState(60);
    const [panOffset, setPanOffset] = useState(0);
    const [hoverIndex, setHoverIndex] = useState<number | null>(null);
    const [fullscreen, setFullscreen] = useState(false);
    const dragRef = useRef<{ active: boolean; startX: number; startPan: number }>({
        active: false,
        startX: 0,
        startPan: 0,
    });

    const visibleBars = useMemo(() => {
        if (!bars.length) return [];
        const count = Math.max(15, Math.min(bars.length, zoomCount));
        const maxPan = Math.max(0, bars.length - count);
        const safePan = Math.max(0, Math.min(maxPan, panOffset));
        const end = bars.length - safePan;
        const start = Math.max(0, end - count);
        return bars.slice(start, end);
    }, [bars, zoomCount, panOffset]);

    const W = 940;
    const H = fullscreen ? 520 : 370;
    const padL = 16;
    const padR = 76;
    const padT = 22;
    const padB = 34;

    if (!visibleBars.length) {
        return (
            <EmptyState
                icon={<IconCandles size={22} />}
                title={`No ${timeframe} candles available in current observation buffer`}
                description="Live quotes are streaming from MT5, while completed bar history stays strictly segregated until clock verification completes. Never fabricating missing candles."
            />
        );
    }

    const openPos = positions.filter((p) => p.management_status !== 'CLOSED' && p.symbol === 'XAUUSD');
    const prices = [
        ...visibleBars.flatMap((b) => [b.high, b.low]),
        ...(bid ? [bid] : []),
        ...(ask ? [ask] : []),
        ...openPos.flatMap((p) => [p.original_entry_price, p.current_stop_loss, p.current_take_profit].filter((x) => x > 0)),
    ];
    const minP = Math.min(...prices);
    const maxP = Math.max(...prices);
    const span = Math.max(maxP - minP, 0.5);
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const stepX = plotW / Math.max(visibleBars.length, 1);
    const bodyW = Math.max(3, Math.min(12, stepX * 0.64));
    const yOf = (p: number) => padT + ((maxP - p) / span) * plotH;

    const hovered = hoverIndex !== null ? visibleBars[hoverIndex] : visibleBars[visibleBars.length - 1];

    return (
        <div
            className={`${
                fullscreen ? 'fixed inset-4 z-50 flex flex-col justify-between p-5' : 'p-4'
            } cf-card`}
            style={fullscreen ? { boxShadow: 'var(--shadow-elevated)' } : undefined}
        >
            {/* Chart Header & Controls */}
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-3 text-xs">
                    <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                        XAUUSD · {timeframe}
                    </span>
                    <StatusBadge
                        label={quarantined ? 'Quarantined Observation Bars (Read-Only)' : 'Verified Completed Candles'}
                        tone={quarantined ? 'warning' : 'success'}
                        compact
                    />
                    {hovered && (
                        <span className="font-mono text-[11px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                            O {hovered.open.toFixed(2)} · H {hovered.high.toFixed(2)} · L {hovered.low.toFixed(2)} · C{' '}
                            <strong style={{ color: hovered.close >= hovered.open ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}>
                                {hovered.close.toFixed(2)}
                            </strong>
                            {hovered.spread !== undefined ? ` · Spr ${hovered.spread}pt` : ''}
                        </span>
                    )}
                </div>
                <div className="flex items-center gap-1.5">
                    <button
                        type="button"
                        onClick={() => setZoomCount((z) => Math.max(15, Math.round(z * 0.75)))}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-xs"
                        title="Zoom in"
                    >
                        +
                    </button>
                    <button
                        type="button"
                        onClick={() => setZoomCount((z) => Math.min(bars.length, Math.round(z * 1.35)))}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-xs"
                        title="Zoom out"
                    >
                        −
                    </button>
                    <button
                        type="button"
                        onClick={() => {
                            setZoomCount(60);
                            setPanOffset(0);
                        }}
                        className="cf-btn cf-btn-outline px-2.5 py-1 min-h-0 text-xs"
                    >
                        Reset
                    </button>
                    <button
                        type="button"
                        onClick={() => setFullscreen((f) => !f)}
                        className="cf-btn cf-btn-outline p-1.5 min-h-0"
                        aria-label={fullscreen ? 'Exit expanded chart' : 'Expand chart'}
                        title={fullscreen ? 'Exit expanded chart' : 'Expand chart'}
                    >
                        <IconMaximize size={14} />
                    </button>
                </div>
            </div>

            {/* Interactive SVG Candlestick Canvas */}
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
                    aria-label={`Interactive XAUUSD ${timeframe} candlestick chart showing ${visibleBars.length} completed candles`}
                >
                    {/* Horizontal price grid + right price axis */}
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

                    {/* Live Bid / Ask lines */}
                    {bid !== undefined && bid >= minP && bid <= maxP && (
                        <g>
                            <line x1={padL} x2={W - padR} y1={yOf(bid)} y2={yOf(bid)} stroke="var(--chart-bull)" strokeDasharray="4 4" strokeWidth="1" />
                            <rect x={W - padR + 2} y={yOf(bid) - 9} width={70} height={17} rx={4} fill="var(--chart-bull)" />
                            <text x={W - padR + 8} y={yOf(bid) + 3} fill="#fffef4" fontSize="10" fontFamily="var(--font-mono)" fontWeight="700">
                                {bid.toFixed(2)}
                            </text>
                        </g>
                    )}

                    {/* Open native MT5 position overlays (Entry, SL, TP) */}
                    {openPos.map((pos) => (
                        <g key={pos.position_ticket}>
                            <line
                                x1={padL}
                                x2={W - padR}
                                y1={yOf(pos.original_entry_price)}
                                y2={yOf(pos.original_entry_price)}
                                stroke="var(--accent)"
                                strokeWidth="1.5"
                            />
                            {pos.current_stop_loss > 0 && (
                                <line
                                    x1={padL}
                                    x2={W - padR}
                                    y1={yOf(pos.current_stop_loss)}
                                    y2={yOf(pos.current_stop_loss)}
                                    stroke="var(--chart-sl)"
                                    strokeDasharray="6 3"
                                    strokeWidth="1.5"
                                />
                            )}
                            {pos.current_take_profit > 0 && (
                                <line
                                    x1={padL}
                                    x2={W - padR}
                                    y1={yOf(pos.current_take_profit)}
                                    y2={yOf(pos.current_take_profit)}
                                    stroke="var(--chart-tp)"
                                    strokeDasharray="6 3"
                                    strokeWidth="1.5"
                                />
                            )}
                        </g>
                    ))}

                    {/* Candlesticks */}
                    {visibleBars.map((b, i) => {
                        const cx = padL + i * stepX + stepX / 2;
                        const bull = b.close >= b.open;
                        const color = bull ? 'var(--chart-bull)' : 'var(--chart-bear)';
                        const topY = yOf(Math.max(b.open, b.close));
                        const botY = yOf(Math.min(b.open, b.close));
                        return (
                            <g key={b.ms}>
                                <line x1={cx} x2={cx} y1={yOf(b.high)} y2={yOf(b.low)} stroke={color} strokeWidth="1.2" />
                                <rect
                                    x={cx - bodyW / 2}
                                    y={topY}
                                    width={bodyW}
                                    height={Math.max(1.5, botY - topY)}
                                    fill={color}
                                    rx="1"
                                />
                            </g>
                        );
                    })}

                    {/* Interactive Crosshair */}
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

                    {/* Time axis labels */}
                    {[0, Math.floor(visibleBars.length / 2), visibleBars.length - 1].map((idx) => {
                        const bar = visibleBars[idx];
                        if (!bar) return null;
                        const cx = padL + idx * stepX + stepX / 2;
                        const label = new Date(bar.ms).toISOString().slice(5, 16).replace('T', ' ');
                        return (
                            <text
                                key={idx}
                                x={Math.min(W - padR - 45, Math.max(padL, cx - 35))}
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

            {/* Chart Legend — Visually distinguishing Native MT5 vs Shadow vs Historical */}
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                <div className="flex flex-wrap items-center gap-3">
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--chart-bull)' }} /> Bullish candle
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--chart-bear)' }} /> Bearish candle
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-0.5 w-4" style={{ background: 'var(--accent)' }} /> Native MT5 Entry
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-0.5 w-4 border-t-2 border-dashed" style={{ borderColor: 'var(--chart-sl)' }} /> Stop-Loss
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-0.5 w-4 border-t-2 border-dashed" style={{ borderColor: 'var(--chart-tp)' }} /> Take-Profit
                    </span>
                </div>
                <span>Drag to pan · Buttons to zoom · Broker tick volume ≠ exchange volume</span>
            </div>
        </div>
    );
}

export default function TradingTerminalWorkspace({
    v19,
    labState,
    adaptiveOverview,
    onRefresh,
    onNavigate,
    onSessionControl,
    controlBusy,
    controlNotice,
    onTriggerEmergencyStop,
}: {
    v19: V19StatusPayload | null;
    labState: LabAndWorkerState;
    adaptiveOverview?: AdaptiveResearchOverviewState | null;
    onRefresh: () => void;
    onNavigate: (page: WorkspaceKey) => void;
    onSessionControl: (action: string, extra?: Record<string, unknown>) => Promise<void>;
    controlBusy: boolean;
    controlNotice: { tone: 'success' | 'warning' | 'error'; message: string } | null;
    onTriggerEmergencyStop: () => Promise<void>;
}) {
    const [timeframe, setTimeframe] = useState<'M1' | 'M5' | 'M15' | 'H1' | 'H4'>('M15');
    const [bottomTab, setBottomTab] = useState<'positions' | 'orders' | 'deals' | 'commentary' | 'paper'>('positions');
    const [allocationUsd, setAllocationUsd] = useState(10000);
    const [riskPct, setRiskPct] = useState(0.5);
    const [maxEntries, setMaxEntries] = useState(1);
    const [sessionMins, setSessionMins] = useState(15);

    const acct = v19?.account;
    const bridge = v19?.mql5_bridge;
    const clock = v19?.clock_integrity;
    const quote = v19?.market_intelligence.last_quote;

    const verifiedBars = v19?.market_intelligence.frames?.[timeframe] ?? [];
    const quarantinedBars = v19?.market_intelligence.quarantined_frames?.[timeframe] ?? [];
    const activeBars = verifiedBars.length > 0 ? verifiedBars : quarantinedBars;
    const usingQuarantined = verifiedBars.length === 0 && quarantinedBars.length > 0;

    const clockPassed = Boolean(clock?.gate_passed);
    const isDemo = acct?.trade_mode === 'DEMO';
    const isReal = acct?.trade_mode === 'REAL';
    const demoEligible = Boolean(v19?.phase18_readiness.ready_for_controlled_smoke_test_request);
    const plannedCashRisk = Number(((allocationUsd * riskPct) / 100).toFixed(2));
    const openPositions = (v19?.positions ?? []).filter((p) => p.management_status !== 'CLOSED');

    return (
        <div className="space-y-5">
            <PageHeader
                eyebrow="MT5 Integrated Workspace"
                title="Trading"
                italicAccent="Terminal"
                subtitle="Complements native MetaTrader 5 with live read-only quotes, quarantined-vs-verified feed provenance, deterministic risk previews, and guarded session controls."
                actions={
                    <button type="button" onClick={onRefresh} className="cf-btn cf-btn-outline text-xs">
                        <IconRefresh size={14} />
                        <span>Refresh Snapshot</span>
                    </button>
                }
            />

            {/* Top Instrument & Connection Telemetry Bar */}
            <section className="cf-card p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-base font-extrabold tracking-tight" style={{ color: 'var(--text-primary)' }}>
                            XAUUSD
                        </span>
                        <StatusBadge
                            label={acct?.connected ? `${acct.trade_mode} · ${acct.masked_login ?? '****'}` : 'MT5 Disconnected'}
                            tone={isReal ? 'error' : isDemo ? 'success' : 'neutral'}
                            compact
                        />
                        <StatusBadge
                            label={acct?.broker_server ?? 'No server'}
                            tone="neutral"
                            compact
                        />
                        <StatusBadge
                            label={clockPassed ? 'Feed Verified UTC' : 'Feed Quarantined (Read-Only)'}
                            tone={clockPassed ? 'success' : 'warning'}
                            compact
                        />
                        <StatusBadge
                            label={v19?.demo_execution_currently_active ? 'Demo Authorized' : 'Execution Disabled'}
                            tone={v19?.demo_execution_currently_active ? 'success' : 'info'}
                            compact
                        />
                    </div>
                    <div className="flex flex-wrap items-center gap-4 font-mono text-xs tabular-nums">
                        <span>
                            <span style={{ color: 'var(--text-muted)' }}>BID </span>
                            <strong style={{ color: 'var(--pnl-pos)' }}>{quote?.bid !== undefined ? quote.bid.toFixed(2) : '—'}</strong>
                        </span>
                        <span>
                            <span style={{ color: 'var(--text-muted)' }}>ASK </span>
                            <strong style={{ color: 'var(--pnl-neg)' }}>{quote?.ask !== undefined ? quote.ask.toFixed(2) : '—'}</strong>
                        </span>
                        <span>
                            <span style={{ color: 'var(--text-muted)' }}>SPREAD </span>
                            <strong>{quote?.spread_points !== undefined ? `${quote.spread_points} pts` : '—'}</strong>
                        </span>
                        <span>
                            <span style={{ color: 'var(--text-muted)' }}>EA HB </span>
                            <strong>{bridge?.heartbeat_seq ? `#${bridge.heartbeat_seq}` : 'None'}</strong>
                        </span>
                    </div>
                </div>
            </section>

            {/* Unresolved Clock Integrity Banner */}
            {!clockPassed && (
                <div
                    className="rounded-xl border p-4 flex flex-wrap items-center justify-between gap-3"
                    style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}
                >
                    <div className="flex items-start gap-2.5 max-w-3xl">
                        <IconClock size={18} className="mt-0.5 shrink-0" />
                        <div className="text-xs leading-relaxed">
                            <div className="font-bold">Clock &amp; Feed Integrity Unresolved — Terminal Remains Strictly Read-Only</div>
                            <p className="mt-0.5">
                                Live EA ticks from {acct?.broker_server ?? 'MetaQuotes-Demo'} carry raw broker server timestamps (~+7,200s EET winter offset).
                                Native demo execution grants remain blocked until Windows Time and EET/EEST UTC normalization are explicitly approved.
                                All {v19?.observation_preservation.quarantined_samples_total ?? 2721} legacy quarantined samples stay untouched.
                            </p>
                        </div>
                    </div>
                    <button type="button" onClick={() => onNavigate('risk')} className="cf-btn cf-btn-outline text-xs">
                        Inspect Clock Checklist →
                    </button>
                </div>
            )}

            {controlNotice && (
                <div
                    className="rounded-xl border px-4 py-3 text-xs font-medium"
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
                    {controlNotice.message}
                </div>
            )}

            {/* Main Trading Desk: Large Chart (left ~70%) + Guarded Control Panel (right ~30%) */}
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
                <div className="xl:col-span-8 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <SegmentedControl
                            ariaLabel="Select chart timeframe"
                            value={timeframe}
                            onChange={setTimeframe}
                            options={[
                                { value: 'M1', label: 'M1' },
                                { value: 'M5', label: 'M5' },
                                { value: 'M15', label: 'M15' },
                                { value: 'H1', label: 'H1' },
                                { value: 'H4', label: 'H4' },
                            ]}
                        />
                        <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
                            MTF Alignment: <strong>{v19?.market_intelligence.verified_mtf.multi_timeframe_alignment ?? 'unavailable'}</strong>
                        </span>
                    </div>

                    <InteractiveCandlestickChart
                        bars={activeBars}
                        timeframe={timeframe}
                        bid={quote?.bid}
                        ask={quote?.ask}
                        quarantined={usingQuarantined}
                        positions={v19?.positions ?? []}
                    />

                    {/* Explicit Timestamp & Data Provenance Strip (Phase 4 requirement) */}
                    <div className="cf-card-soft p-3 grid grid-cols-2 gap-2 sm:grid-cols-5 text-[11px]">
                        <div>
                            <div style={{ color: 'var(--text-muted)' }}>Raw Broker Quote</div>
                            <div className="font-mono font-semibold" style={{ color: 'var(--text-primary)' }}>
                                {clock?.live_ea_feed?.raw_broker_quote_time_iso?.slice(11, 19) ?? quote?.quote_time_utc?.slice(11, 19) ?? '—'} (srv)
                            </div>
                        </div>
                        <div>
                            <div style={{ color: 'var(--text-muted)' }}>Local Receipt UTC</div>
                            <div className="font-mono font-semibold" style={{ color: 'var(--text-primary)' }}>
                                {acct?.heartbeat_utc ? acct.heartbeat_utc.slice(11, 19) + 'Z' : '—'}
                            </div>
                        </div>
                        <div>
                            <div style={{ color: 'var(--text-muted)' }}>Normalized UTC</div>
                            <div className="font-mono font-semibold" style={{ color: 'var(--warning)' }}>
                                {clock?.live_ea_feed?.normalized_utc_active ? 'Active' : 'Offline (Unapproved)'}
                            </div>
                        </div>
                        <div>
                            <div style={{ color: 'var(--text-muted)' }}>EA Heartbeat Age</div>
                            <div className="font-mono font-semibold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                                {clock?.live_ea_feed?.heartbeat_age_seconds !== null && clock?.live_ea_feed?.heartbeat_age_seconds !== undefined
                                    ? `${clock.live_ea_feed.heartbeat_age_seconds}s`
                                    : '—'}
                            </div>
                        </div>
                        <div>
                            <div style={{ color: 'var(--text-muted)' }}>Data Provenance</div>
                            <div className="font-semibold truncate" style={{ color: 'var(--accent)' }}>
                                {acct?.source === 'mt5_ea_heartbeat' ? 'Live EA IPC' : acct?.source ?? 'Legacy File'}
                            </div>
                        </div>
                    </div>
                </div>

                {/* Right-Hand Session & Risk Control Panel */}
                <aside className="xl:col-span-4 cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Session & Risk Controls"
                        subtitle="Broker-side order execution stays disabled until all 10 gates pass and you issue an explicit grant."
                    />

                    {/* Account vs Allocation Box */}
                    <div className="cf-card-soft p-3.5 space-y-1.5 text-xs">
                        <div className="flex justify-between">
                            <span style={{ color: 'var(--text-muted)' }}>Actual MT5 Equity</span>
                            <strong className="font-mono tabular-nums">{acct?.equity !== null && acct?.equity !== undefined ? formatMoney(acct.equity) : '—'}</strong>
                        </div>
                        <div className="flex justify-between">
                            <span style={{ color: 'var(--text-muted)' }}>Free Margin</span>
                            <strong className="font-mono tabular-nums">{acct?.free_margin !== null && acct?.free_margin !== undefined ? formatMoney(acct.free_margin) : '—'}</strong>
                        </div>
                        <div className="flex justify-between border-t pt-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <span style={{ color: 'var(--accent)' }}>Allocated Strategy Cap</span>
                            <strong className="font-mono tabular-nums" style={{ color: 'var(--accent)' }}>{formatMoney(allocationUsd)}</strong>
                        </div>
                        <div className="flex justify-between">
                            <span style={{ color: 'var(--text-muted)' }}>Planned Risk / Trade</span>
                            <strong className="font-mono tabular-nums">{formatMoney(plannedCashRisk)} ({riskPct}%)</strong>
                        </div>
                    </div>

                    {/* Risk Parameters */}
                    <div className="grid grid-cols-2 gap-2.5">
                        <label className="block text-xs">
                            <span className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Allocation Cap ($)</span>
                            <input
                                type="number"
                                min={100}
                                max={1000000}
                                step={500}
                                value={allocationUsd}
                                onChange={(e) => setAllocationUsd(Number(e.target.value) || 1000)}
                                className="cf-input mt-1 font-mono"
                            />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Risk / Trade (≤1%)</span>
                            <input
                                type="number"
                                min={0.1}
                                max={1}
                                step={0.05}
                                value={riskPct}
                                onChange={(e) => setRiskPct(Math.min(1, Math.max(0.1, Number(e.target.value) || 0.25)))}
                                className="cf-input mt-1 font-mono"
                            />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Max Entries</span>
                            <input
                                type="number"
                                min={1}
                                max={10}
                                value={maxEntries}
                                onChange={(e) => setMaxEntries(Math.max(1, Number(e.target.value) || 1))}
                                className="cf-input mt-1 font-mono"
                            />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Duration (min)</span>
                            <input
                                type="number"
                                min={5}
                                max={480}
                                value={sessionMins}
                                onChange={(e) => setSessionMins(Math.max(5, Number(e.target.value) || 15))}
                                className="cf-input mt-1 font-mono"
                            />
                        </label>
                    </div>

                    {/* Understandable Guarded Session Actions */}
                    <div className="space-y-2 pt-1">
                        <button
                            type="button"
                            disabled={controlBusy}
                            onClick={() =>
                                onSessionControl('start_observation', {
                                    symbol: 'XAUUSD',
                                    equity_allocation_usd: allocationUsd,
                                    risk_per_position_pct: riskPct,
                                    max_entries: maxEntries,
                                })
                            }
                            className="cf-btn cf-btn-primary w-full justify-between"
                        >
                            <span>Observe Market (Read-Only)</span>
                            <span className="text-[11px] opacity-85">0 orders</span>
                        </button>
                        <button
                            type="button"
                            disabled={controlBusy}
                            onClick={() =>
                                onSessionControl('start_shadow', {
                                    symbol: 'XAUUSD',
                                    equity_allocation_usd: allocationUsd,
                                    risk_per_position_pct: riskPct,
                                    max_entries: maxEntries,
                                })
                            }
                            className="cf-btn cf-btn-outline w-full justify-between"
                        >
                            <span>Start Shadow Session</span>
                            <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>Simulated</span>
                        </button>
                        <button
                            type="button"
                            disabled={controlBusy || !demoEligible}
                            title={
                                demoEligible
                                    ? 'Request explicit demo session authorization'
                                    : 'Disabled until all 10 activation gates pass (including Clock Integrity & EA execution toggle).'
                            }
                            onClick={() =>
                                onSessionControl('request_demo_authorization', {
                                    symbol: 'XAUUSD',
                                    equity_allocation_usd: allocationUsd,
                                    risk_per_position_pct: riskPct,
                                    max_entries: maxEntries,
                                })
                            }
                            className="cf-btn cf-btn-outline w-full justify-between"
                        >
                            <span className="inline-flex items-center gap-1.5">
                                <IconLock size={14} />
                                Request Demo Authorization
                            </span>
                            <span className="text-[11px]">{demoEligible ? 'Eligible' : 'Blocked'}</span>
                        </button>
                        {!demoEligible && (
                            <p className="text-[11px] leading-snug" style={{ color: 'var(--warning)' }}>
                                Blocked by: {(v19?.phase18_readiness.blockers ?? ['clock_integrity']).slice(0, 3).join(', ')}.
                            </p>
                        )}
                        <div className="grid grid-cols-2 gap-2 pt-1">
                            <button
                                type="button"
                                disabled={controlBusy}
                                onClick={() => onSessionControl('pause_entries')}
                                className="cf-btn cf-btn-outline text-xs"
                            >
                                Pause Entries
                            </button>
                            <button
                                type="button"
                                disabled={controlBusy}
                                onClick={() => onSessionControl('stop_session')}
                                className="cf-btn cf-btn-outline text-xs"
                            >
                                Stop Session
                            </button>
                        </div>
                        <button
                            type="button"
                            disabled={controlBusy}
                            onClick={() => void onTriggerEmergencyStop()}
                            className="cf-btn cf-btn-danger w-full text-xs"
                        >
                            <IconOctagonStop size={14} />
                            <span>Emergency Stop (No Auto-Liquidation)</span>
                        </button>
                    </div>

                    <TechnicalDetails summary="EA Bridge & Contract Metadata">
                        <dl className="space-y-1 font-mono text-[11px]">
                            <div className="flex justify-between">
                                <dt style={{ color: 'var(--text-muted)' }}>Protocol:</dt>
                                <dd>{bridge?.protocol_version ?? '—'}</dd>
                            </div>
                            <div className="flex justify-between">
                                <dt style={{ color: 'var(--text-muted)' }}>EA Boot ID:</dt>
                                <dd className="truncate max-w-[170px]">{bridge?.ea_boot_id ?? '—'}</dd>
                            </div>
                            <div className="flex justify-between">
                                <dt style={{ color: 'var(--text-muted)' }}>Single Instance:</dt>
                                <dd>{bridge?.single_instance_locked ? 'LOCKED' : 'No'}</dd>
                            </div>
                            <div className="flex justify-between">
                                <dt style={{ color: 'var(--text-muted)' }}>DLL Imports:</dt>
                                <dd>Disabled (Zero DLL)</dd>
                            </div>
                        </dl>
                    </TechnicalDetails>
                </aside>
            </div>

            {/* Bottom Tabbed Desk */}
            <section className="cf-card p-5 space-y-4">
                <SegmentedControl
                    ariaLabel="Trading terminal bottom desk tabs"
                    value={bottomTab}
                    onChange={setBottomTab}
                    options={[
                        { value: 'positions', label: 'Open Positions', badge: openPositions.length },
                        { value: 'orders', label: 'Pending Orders', badge: bridge?.pending_orders_count ?? 0 },
                        { value: 'deals', label: 'Recent Deals', badge: bridge?.recent_deals_count ?? 0 },
                        { value: 'commentary', label: 'AI Market Commentary' },
                        { value: 'paper', label: 'Paper Replay Inspector' },
                    ]}
                />

                {bottomTab === 'positions' && (
                    openPositions.length === 0 ? (
                        <EmptyState
                            title="No open broker positions"
                            description="When an authorized demo position or manual MT5 position is open, live entry, protective SL/TP, floating P&L, and ownership state will appear here."
                        />
                    ) : (
                        <div className="overflow-x-auto">
                            <table className="w-full text-left text-xs">
                                <thead className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    <tr>
                                        <th className="py-2 pr-3">Ticket</th>
                                        <th className="py-2 pr-3">Symbol</th>
                                        <th className="py-2 pr-3">Side</th>
                                        <th className="py-2 pr-3">Volume</th>
                                        <th className="py-2 pr-3">Entry / SL / TP</th>
                                        <th className="py-2 pr-3">Floating P&amp;L</th>
                                        <th className="py-2">Ownership</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {openPositions.map((p) => (
                                        <tr key={p.position_ticket} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                            <td className="py-2.5 pr-3 font-mono">{p.position_ticket}</td>
                                            <td className="py-2.5 pr-3 font-bold">{p.symbol}</td>
                                            <td className="py-2.5 pr-3">{p.side}</td>
                                            <td className="py-2.5 pr-3 font-mono tabular-nums">{p.current_volume}</td>
                                            <td className="py-2.5 pr-3 font-mono tabular-nums">
                                                {p.original_entry_price.toFixed(2)} / {p.current_stop_loss.toFixed(2)} / {p.current_take_profit.toFixed(2)}
                                            </td>
                                            <td
                                                className="py-2.5 pr-3 font-mono font-bold tabular-nums"
                                                style={{ color: p.floating_pnl >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                            >
                                                {formatMoney(p.floating_pnl, true)}
                                            </td>
                                            <td className="py-2.5">
                                                <StatusBadge
                                                    label={p.ownership.replace(/_/g, ' ')}
                                                    tone={p.manual_intervention_detected ? 'warning' : 'success'}
                                                    compact
                                                />
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )
                )}

                {bottomTab === 'orders' && (
                    <EmptyState
                        title={`${bridge?.pending_orders_count ?? 0} pending broker orders`}
                        description="Live pending orders are read directly from MT5 OrdersTotal() via the V1.8.2 EA heartbeat."
                    />
                )}

                {bottomTab === 'deals' && (
                    <EmptyState
                        title={`${bridge?.recent_deals_count ?? 0} recent broker deals (24h window)`}
                        description="Broker deal history tracks independent deal_ticket, order_ticket, deal_position_id, commission, swap, and fee without fabricating unknown costs."
                    />
                )}

                {bottomTab === 'commentary' && (
                    <div className="cf-card-soft p-4 text-xs space-y-2">
                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>
                            Deterministic Multi-Timeframe Context (No Fabricated News)
                        </div>
                        <p style={{ color: 'var(--text-secondary)' }}>
                            Verified MTF Alignment:{' '}
                            <strong>{v19?.market_intelligence.verified_mtf.multi_timeframe_alignment ?? 'unavailable'}</strong> · Available verified timeframes:{' '}
                            {(v19?.market_intelligence.verified_mtf.available_timeframes ?? []).join(', ') || 'None (feed quarantined)'}.
                        </p>
                        <p style={{ color: 'var(--text-muted)' }}>
                            External news / macro feeds: <code>{v19?.market_intelligence.verified_mtf.external_news_data ?? 'not_connected_never_fabricated'}</code>.
                            AI research agents never directly control broker order APIs.
                        </p>
                    </div>
                )}

                {bottomTab === 'paper' && (
                    <div className="cf-legacy-adapt">
                        <PaperTerminal lab={labState} research={adaptiveOverview} />
                    </div>
                )}
            </section>
        </div>
    );
}
