import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    CandlestickSeries,
    ColorType,
    CrosshairMode,
    HistogramSeries,
    LineSeries,
    LineStyle,
    createChart,
    createSeriesMarkers,
    type CandlestickData,
    type HistogramData,
    type IChartApi,
    type IPriceLine,
    type ISeriesApi,
    type ISeriesMarkersPluginApi,
    type LineData,
    type MouseEventParams,
    type SeriesMarker,
    type Time,
    type UTCTimestamp,
} from 'lightweight-charts';
import {
    buildTickVolumeSeries,
    computeAtrSeries,
    computeEmaSeries,
    computeRsiSeries,
    computeSmaSeries,
    type ChartBar,
} from './chartIndicators';
import { IconCandles, IconMaximize, IconRefresh, IconX } from './icons';
import { EmptyState, StatusBadge } from './primitives';
import type { V19Bar, V19JournalEntry, V19Position } from './types';
import {
    useLiveGoldChart,
    type ChartFeedStatus,
    type ChartSnapshotResponse,
    type ChartTimeframe,
} from './useLiveGoldChart';

export type { ChartTimeframe };

const ALL_TIMEFRAMES: ChartTimeframe[] = ['M1', 'M5', 'M15', 'H1', 'H4', 'D1'];
const TF_SECONDS_MAP: Record<ChartTimeframe, number> = {
    M1: 60,
    M5: 300,
    M15: 900,
    H1: 3600,
    H4: 14400,
    D1: 86400,
};

interface ChartThemePalette {
    bg: string;
    text: string;
    muted: string;
    grid: string;
    border: string;
    crosshair: string;
    bull: string;
    bear: string;
    bullVol: string;
    bearVol: string;
    sma: string;
    ema: string;
    rsi: string;
    atr: string;
    accent: string;
}

function getThemePalette(dark: boolean): ChartThemePalette {
    if (dark) {
        return {
            bg: '#1C2A23',
            text: '#FCF8ED',
            muted: '#A8BCB0',
            grid: 'rgba(252, 248, 237, 0.08)',
            border: 'rgba(252, 248, 237, 0.14)',
            crosshair: 'rgba(169, 223, 185, 0.5)',
            bull: '#22A679',
            bear: '#E06262',
            bullVol: 'rgba(34, 166, 121, 0.28)',
            bearVol: 'rgba(224, 98, 98, 0.28)',
            sma: '#EAC27C',
            ema: '#6FB4E6',
            rsi: '#A9DFB9',
            atr: '#EAC27C',
            accent: '#A9DFB9',
        };
    }
    return {
        bg: '#FFFEFA',
        text: '#1E2923',
        muted: '#5D6E64',
        grid: 'rgba(30, 41, 35, 0.08)',
        border: 'rgba(30, 41, 35, 0.14)',
        crosshair: 'rgba(18, 76, 55, 0.45)',
        bull: '#16835D',
        bear: '#C44B4B',
        bullVol: 'rgba(22, 131, 93, 0.22)',
        bearVol: 'rgba(196, 75, 75, 0.22)',
        sma: '#C6923A',
        ema: '#2D6DA3',
        rsi: '#124C37',
        atr: '#B6822E',
        accent: '#124C37',
    };
}

function feedStatusTone(status: ChartFeedStatus): 'success' | 'warning' | 'error' | 'info' | 'neutral' {
    switch (status) {
        case 'LIVE':
            return 'success';
        case 'DELAYED':
        case 'STALE':
        case 'CLOCK_UNVERIFIED':
            return 'warning';
        case 'DISCONNECTED':
        case 'UNAVAILABLE':
            return 'error';
        case 'MAINTENANCE':
        case 'MARKET_CLOSED':
        case 'HISTORICAL_ONLY':
        case 'SIMULATED':
        case 'LOADING':
        default:
            return 'info';
    }
}

function formatCountdown(secondsLeft: number): string {
    const s = Math.max(0, Math.floor(secondsLeft));
    const hrs = Math.floor(s / 3600);
    const mins = Math.floor((s % 3600) / 60);
    const secs = s % 60;
    if (hrs > 0) {
        return `${String(hrs).padStart(2, '0')}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function formatChartTimestamp(epochSec: number, timeBasis: string): string {
    const d = new Date(epochSec * 1000);
    const iso = d.toISOString().replace('T', ' ').slice(0, 16);
    return timeBasis === 'normalized_utc' ? `${iso} UTC` : `${iso} Broker`;
}

function deriveCandleStateLabel(
    bar: ChartBar | null,
    feedStatus: ChartFeedStatus,
    clockVerified: boolean
): { label: 'Forming' | 'Completed' | 'Historical' | 'Unverified' | 'Delayed' | 'Simulated'; tone: 'success' | 'warning' | 'info' | 'neutral' } {
    if (!bar) return { label: 'Historical', tone: 'neutral' };
    if (feedStatus === 'SIMULATED') return { label: 'Simulated', tone: 'info' };
    if (feedStatus === 'HISTORICAL_ONLY') return { label: 'Historical', tone: 'neutral' };
    if (!clockVerified || bar.validation_state === 'unverified') {
        return { label: 'Unverified', tone: 'warning' };
    }
    if (feedStatus === 'DELAYED' && bar.forming) {
        return { label: 'Delayed', tone: 'warning' };
    }
    if (bar.forming && !bar.completed) {
        return { label: 'Forming', tone: 'info' };
    }
    return { label: 'Completed', tone: 'success' };
}

function toLwcCandle(bar: ChartBar): CandlestickData<Time> {
    return {
        time: bar.time as UTCTimestamp,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
    };
}

export function CandlestickChart({
    positions = [],
    journalEntries = [],
    initialTimeframe = 'M15',
    height = 380,
    compact = false,
    fixtureSnapshot,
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
    fixtureSnapshot?: ChartSnapshotResponse | null;
}) {
    const [timeframe, setTimeframe] = useState<ChartTimeframe>(initialTimeframe);
    const [isDark, setIsDark] = useState<boolean>(() =>
        typeof document !== 'undefined' ? document.documentElement.dataset.theme === 'dark' : false
    );
    const [fullscreen, setFullscreen] = useState(false);
    const [indicatorsOpen, setIndicatorsOpen] = useState(false);
    const [showSma20, setShowSma20] = useState(true);
    const [showEma50, setShowEma50] = useState(false);
    const [showTickVolume, setShowTickVolume] = useState(false);
    const [showRsi14, setShowRsi14] = useState(false);
    const [showAtr14, setShowAtr14] = useState(false);
    const [showTrades, setShowTrades] = useState(false);
    const [hoveredBar, setHoveredBar] = useState<ChartBar | null>(null);
    const [viewingHistory, setViewingHistory] = useState(false);
    const [countdownLabel, setCountdownLabel] = useState<string | null>(null);

    const live = useLiveGoldChart({
        symbol: 'XAUUSD',
        timeframe,
        initialCount: compact ? 300 : 400,
        pollIntervalMs: 500,
        enabled: !fixtureSnapshot,
    });

    const bars = fixtureSnapshot ? fixtureSnapshot.bars : live.bars;
    const snapshotVersion = fixtureSnapshot ? 1 : live.snapshotVersion;
    const lastDelta = fixtureSnapshot ? null : live.lastDelta;
    const quote = fixtureSnapshot ? fixtureSnapshot.quote : live.quote;
    const feedStatus: ChartFeedStatus = fixtureSnapshot ? fixtureSnapshot.feed_status : live.feedStatus;
    const feedStatusLabel = fixtureSnapshot ? fixtureSnapshot.feed_status_label : live.feedStatusLabel;
    const feedStatusDetail = fixtureSnapshot
        ? fixtureSnapshot.feed_status_detail ?? ''
        : live.feedStatusDetail;
    const clockVerified = fixtureSnapshot
        ? fixtureSnapshot.clock_integrity_verified
        : live.clockVerified;
    const timeBasis = fixtureSnapshot
        ? fixtureSnapshot.time_basis ?? 'raw_broker_unverified'
        : live.timeBasis;
    const priceDigits = fixtureSnapshot ? fixtureSnapshot.price_digits ?? 2 : live.priceDigits;
    const quoteConsistent = fixtureSnapshot
        ? fixtureSnapshot.quote_consistent_with_bars
        : live.quoteConsistent;
    const updatedAtUtc = fixtureSnapshot ? fixtureSnapshot.updated_at_utc : live.updatedAtUtc;

    const palette = useMemo(() => getThemePalette(isDark), [isDark]);

    const containerRef = useRef<HTMLDivElement | null>(null);
    const chartRef = useRef<IChartApi | null>(null);
    const candleSeriesRef = useRef<ISeriesApi<'Candlestick', Time> | null>(null);
    const smaSeriesRef = useRef<ISeriesApi<'Line', Time> | null>(null);
    const emaSeriesRef = useRef<ISeriesApi<'Line', Time> | null>(null);
    const volSeriesRef = useRef<ISeriesApi<'Histogram', Time> | null>(null);
    const rsiSeriesRef = useRef<ISeriesApi<'Line', Time> | null>(null);
    const atrSeriesRef = useRef<ISeriesApi<'Line', Time> | null>(null);
    const bidLineRef = useRef<IPriceLine | null>(null);
    const askLineRef = useRef<IPriceLine | null>(null);
    const tradeLinesRef = useRef<IPriceLine[]>([]);
    const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
    const barsMapRef = useRef<Map<number, ChartBar>>(new Map());
    const barsLenRef = useRef<number>(0);
    const lastHistoryReqRef = useRef<number>(0);
    const loadMoreHistoryRef = useRef(live.loadMoreHistory);
    loadMoreHistoryRef.current = live.loadMoreHistory;
    const hasMoreHistoryRef = useRef(live.hasMoreHistory);
    hasMoreHistoryRef.current = !fixtureSnapshot && live.hasMoreHistory;

    const hasSubPane = showRsi14 || showAtr14;
    const effectiveHeight = fullscreen
        ? Math.max(460, (typeof window !== 'undefined' ? window.innerHeight : 820) - 210)
        : hasSubPane
        ? height + 90
        : height;

    // Observe global theme attribute changes cleanly (Dorillo Light <-> Dark)
    useEffect(() => {
        if (typeof document === 'undefined') return;
        const sync = () => setIsDark(document.documentElement.dataset.theme === 'dark');
        sync();
        const obs = new MutationObserver(sync);
        obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
        return () => obs.disconnect();
    }, []);

    // Escape closes fullscreen or indicator menu
    useEffect(() => {
        if (!fullscreen && !indicatorsOpen) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                if (indicatorsOpen) setIndicatorsOpen(false);
                else if (fullscreen) setFullscreen(false);
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [fullscreen, indicatorsOpen]);

    // Keep bar lookup map synced for O(1) crosshair OHLC inspection
    useEffect(() => {
        const m = new Map<number, ChartBar>();
        for (const b of bars) m.set(b.time, b);
        barsMapRef.current = m;
        barsLenRef.current = bars.length;
    }, [bars]);

    // Reliable candle countdown timer (only shown when feed is LIVE with verified UTC bar close)
    useEffect(() => {
        const latest = bars.length > 0 ? bars[bars.length - 1] : null;
        if (!latest || feedStatus !== 'LIVE' || !clockVerified) {
            setCountdownLabel(null);
            return;
        }
        const closeEpoch = latest.bar_close_time ?? latest.time + TF_SECONDS_MAP[timeframe];
        const tick = () => {
            const left = closeEpoch - Math.floor(Date.now() / 1000);
            if (left >= 0 && left <= TF_SECONDS_MAP[timeframe]) {
                setCountdownLabel(formatCountdown(left));
            } else {
                setCountdownLabel(null);
            }
        };
        tick();
        const id = window.setInterval(tick, 1000);
        return () => window.clearInterval(id);
    }, [bars, feedStatus, clockVerified, timeframe]);

    // 1. Initialize TradingView Lightweight Charts instance ONCE per mounted container (React Strict Mode safe)
    useEffect(() => {
        const el = containerRef.current;
        if (!el) return;

        const pal = getThemePalette(document.documentElement.dataset.theme === 'dark');
        const chart = createChart(el, {
            width: Math.max(280, el.clientWidth || 640),
            height: effectiveHeight,
            layout: {
                background: { type: ColorType.Solid, color: pal.bg },
                textColor: pal.text,
                fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                fontSize: 11,
                attributionLogo: true,
            },
            grid: {
                vertLines: { color: pal.grid },
                horzLines: { color: pal.grid },
            },
            crosshair: {
                mode: CrosshairMode.Normal,
                vertLine: { color: pal.crosshair, width: 1, style: LineStyle.Dashed, labelBackgroundColor: pal.accent },
                horzLine: { color: pal.crosshair, width: 1, style: LineStyle.Dashed, labelBackgroundColor: pal.accent },
            },
            rightPriceScale: {
                borderColor: pal.border,
                autoScale: true,
                scaleMargins: { top: 0.08, bottom: 0.12 },
            },
            timeScale: {
                borderColor: pal.border,
                rightOffset: 6,
                barSpacing: compact ? 8 : 9,
                minBarSpacing: 3,
                timeVisible: true,
                secondsVisible: timeframe === 'M1',
                shiftVisibleRangeOnNewBar: true,
            },
            handleScroll: {
                mouseWheel: true,
                pressedMouseMove: true,
                horzTouchDrag: true,
                vertTouchDrag: false,
            },
            handleScale: {
                axisPressedMouseMove: true,
                mouseWheel: true,
                pinch: true,
            },
        });

        const candleSeries = chart.addSeries(CandlestickSeries, {
            upColor: pal.bull,
            downColor: pal.bear,
            borderUpColor: pal.bull,
            borderDownColor: pal.bear,
            wickUpColor: pal.bull,
            wickDownColor: pal.bear,
            lastValueVisible: true,
            priceLineVisible: false,
            priceFormat: {
                type: 'price',
                precision: 2,
                minMove: 0.01,
            },
        });

        chartRef.current = chart;
        candleSeriesRef.current = candleSeries;

        const onCrosshair = (param: MouseEventParams<Time>) => {
            if (!param.time || typeof param.time !== 'number') {
                setHoveredBar(null);
                return;
            }
            const found = barsMapRef.current.get(param.time) ?? null;
            setHoveredBar(found);
        };
        chart.subscribeCrosshairMove(onCrosshair);

        const onRange = (range: { from: number; to: number } | null) => {
            if (!range) return;
            const total = barsLenRef.current;
            if (total > 0) {
                const distFromRight = total - 1 - range.to;
                setViewingHistory(distFromRight > 2.5);
                if (
                    range.from < 12 &&
                    hasMoreHistoryRef.current &&
                    Date.now() - lastHistoryReqRef.current > 2500
                ) {
                    lastHistoryReqRef.current = Date.now();
                    void loadMoreHistoryRef.current();
                }
            }
        };
        chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);

        const ro = new ResizeObserver((entries) => {
            for (const entry of entries) {
                const w = Math.floor(entry.contentRect.width);
                if (w > 120 && chartRef.current) {
                    chartRef.current.applyOptions({ width: w });
                }
            }
        });
        ro.observe(el);

        return () => {
            ro.disconnect();
            chart.unsubscribeCrosshairMove(onCrosshair);
            chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
            if (markersPluginRef.current) {
                try {
                    markersPluginRef.current.detach();
                } catch {
                    // ignore
                }
                markersPluginRef.current = null;
            }
            bidLineRef.current = null;
            askLineRef.current = null;
            tradeLinesRef.current = [];
            smaSeriesRef.current = null;
            emaSeriesRef.current = null;
            volSeriesRef.current = null;
            rsiSeriesRef.current = null;
            atrSeriesRef.current = null;
            candleSeriesRef.current = null;
            chartRef.current = null;
            chart.remove();
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    // 2. Apply theme, height, digits & timeframe options dynamically WITHOUT recreating chart
    useEffect(() => {
        const chart = chartRef.current;
        const candles = candleSeriesRef.current;
        if (!chart || !candles) return;
        const minMove = Number((10 ** -priceDigits).toFixed(priceDigits));

        chart.applyOptions({
            height: effectiveHeight,
            layout: {
                background: { type: ColorType.Solid, color: palette.bg },
                textColor: palette.text,
                attributionLogo: true,
            },
            grid: {
                vertLines: { color: palette.grid },
                horzLines: { color: palette.grid },
            },
            crosshair: {
                vertLine: { color: palette.crosshair, labelBackgroundColor: palette.accent },
                horzLine: { color: palette.crosshair, labelBackgroundColor: palette.accent },
            },
            rightPriceScale: {
                borderColor: palette.border,
                scaleMargins: { top: 0.08, bottom: showTickVolume ? 0.22 : 0.1 },
            },
            timeScale: {
                borderColor: palette.border,
                secondsVisible: timeframe === 'M1',
            },
        });

        candles.applyOptions({
            upColor: palette.bull,
            downColor: palette.bear,
            borderUpColor: palette.bull,
            borderDownColor: palette.bear,
            wickUpColor: palette.bull,
            wickDownColor: palette.bear,
            priceFormat: { type: 'price', precision: priceDigits, minMove },
        });

        if (smaSeriesRef.current) smaSeriesRef.current.applyOptions({ color: palette.sma });
        if (emaSeriesRef.current) emaSeriesRef.current.applyOptions({ color: palette.ema });
        if (rsiSeriesRef.current) rsiSeriesRef.current.applyOptions({ color: palette.rsi });
        if (atrSeriesRef.current) atrSeriesRef.current.applyOptions({ color: palette.atr });
    }, [palette, effectiveHeight, priceDigits, timeframe, showTickVolume]);

    // 3. Helper to synchronize all enabled indicator series cleanly
    const syncIndicators = useCallback(
        (currentBars: ChartBar[]) => {
            const chart = chartRef.current;
            if (!chart) return;

            // SMA 20
            if (showSma20 && currentBars.length >= 20) {
                if (!smaSeriesRef.current) {
                    smaSeriesRef.current = chart.addSeries(LineSeries, {
                        color: palette.sma,
                        lineWidth: 2,
                        priceLineVisible: false,
                        lastValueVisible: false,
                        crosshairMarkerVisible: false,
                    });
                }
                const pts: LineData<Time>[] = computeSmaSeries(currentBars, 20).map((p) => ({
                    time: p.time as UTCTimestamp,
                    value: p.value,
                }));
                smaSeriesRef.current.setData(pts);
            } else if (smaSeriesRef.current) {
                chart.removeSeries(smaSeriesRef.current);
                smaSeriesRef.current = null;
            }

            // EMA 50
            if (showEma50 && currentBars.length >= 50) {
                if (!emaSeriesRef.current) {
                    emaSeriesRef.current = chart.addSeries(LineSeries, {
                        color: palette.ema,
                        lineWidth: 2,
                        lineStyle: LineStyle.Dashed,
                        priceLineVisible: false,
                        lastValueVisible: false,
                        crosshairMarkerVisible: false,
                    });
                }
                const pts: LineData<Time>[] = computeEmaSeries(currentBars, 50).map((p) => ({
                    time: p.time as UTCTimestamp,
                    value: p.value,
                }));
                emaSeriesRef.current.setData(pts);
            } else if (emaSeriesRef.current) {
                chart.removeSeries(emaSeriesRef.current);
                emaSeriesRef.current = null;
            }

            // Broker Tick Volume histogram (overlay on lower 16% of pane 0)
            if (showTickVolume && currentBars.length > 0) {
                if (!volSeriesRef.current) {
                    volSeriesRef.current = chart.addSeries(HistogramSeries, {
                        priceScaleId: 'tick_volume',
                        priceFormat: { type: 'volume' },
                        priceLineVisible: false,
                        lastValueVisible: false,
                    });
                    volSeriesRef.current.priceScale().applyOptions({
                        scaleMargins: { top: 0.84, bottom: 0 },
                    });
                }
                const hpts: HistogramData<Time>[] = buildTickVolumeSeries(
                    currentBars,
                    palette.bullVol,
                    palette.bearVol
                ).map((p) => ({
                    time: p.time as UTCTimestamp,
                    value: p.value,
                    color: p.color,
                }));
                volSeriesRef.current.setData(hpts);
            } else if (volSeriesRef.current) {
                chart.removeSeries(volSeriesRef.current);
                volSeriesRef.current = null;
            }

            // RSI 14 (dedicated lower pane 1)
            if (showRsi14 && currentBars.length > 15) {
                if (!rsiSeriesRef.current) {
                    rsiSeriesRef.current = chart.addSeries(
                        LineSeries,
                        {
                            color: palette.rsi,
                            lineWidth: 2,
                            priceLineVisible: false,
                            lastValueVisible: true,
                            title: 'RSI 14',
                        },
                        1
                    );
                }
                const pts: LineData<Time>[] = computeRsiSeries(currentBars, 14).map((p) => ({
                    time: p.time as UTCTimestamp,
                    value: p.value,
                }));
                rsiSeriesRef.current.setData(pts);
            } else if (rsiSeriesRef.current) {
                chart.removeSeries(rsiSeriesRef.current);
                rsiSeriesRef.current = null;
            }

            // ATR 14 (pane 1 if RSI off, else pane 2)
            const atrPane = showRsi14 ? 2 : 1;
            if (showAtr14 && currentBars.length > 15) {
                if (!atrSeriesRef.current) {
                    atrSeriesRef.current = chart.addSeries(
                        LineSeries,
                        {
                            color: palette.atr,
                            lineWidth: 2,
                            priceLineVisible: false,
                            lastValueVisible: true,
                            title: 'ATR 14',
                        },
                        atrPane
                    );
                }
                const pts: LineData<Time>[] = computeAtrSeries(currentBars, 14).map((p) => ({
                    time: p.time as UTCTimestamp,
                    value: p.value,
                }));
                atrSeriesRef.current.setData(pts);
            } else if (atrSeriesRef.current) {
                chart.removeSeries(atrSeriesRef.current);
                atrSeriesRef.current = null;
            }
        },
        [showSma20, showEma50, showTickVolume, showRsi14, showAtr14, palette]
    );

    // 4. Load full snapshot data ONLY when snapshotVersion increments (initial load, TF switch, history prepend, context reset)
    useEffect(() => {
        const candles = candleSeriesRef.current;
        const chart = chartRef.current;
        if (!candles || !chart) return;
        if (bars.length === 0) {
            candles.setData([]);
            syncIndicators([]);
            return;
        }
        const prevRange = viewingHistory ? chart.timeScale().getVisibleLogicalRange() : null;
        candles.setData(bars.map(toLwcCandle));
        syncIndicators(bars);
        if (prevRange && viewingHistory) {
            chart.timeScale().setVisibleLogicalRange(prevRange);
        } else {
            const visibleCount = compact ? 70 : 100;
            const from = Math.max(0, bars.length - visibleCount);
            chart.timeScale().setVisibleLogicalRange({ from, to: bars.length + 5 });
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [snapshotVersion]);

    // 5. Re-sync indicator series when user toggles an indicator on/off or switches theme
    useEffect(() => {
        syncIndicators(bars);
    }, [syncIndicators, bars.length]);

    // 6. Apply live incremental updates via `.update(...)` (NEVER replacing full candle dataset or snapping zoom/pan!)
    useEffect(() => {
        const candles = candleSeriesRef.current;
        if (!candles || !lastDelta) return;
        try {
            if (lastDelta.previousCompletedBar) {
                candles.update(toLwcCandle(lastDelta.previousCompletedBar));
            }
            if (lastDelta.formingBar) {
                candles.update(toLwcCandle(lastDelta.formingBar));
            }
        } catch {
            // If an out-of-order transition ever occurs, resync safely
            if (bars.length > 0) candles.setData(bars.map(toLwcCandle));
        }

        // Incrementally refresh tail of active indicator series
        if (showSma20 && smaSeriesRef.current && bars.length >= 20) {
            const tail = computeSmaSeries(bars.slice(-25), 20);
            const last = tail[tail.length - 1];
            if (last) {
                try {
                    smaSeriesRef.current.update({ time: last.time as UTCTimestamp, value: last.value });
                } catch {
                    syncIndicators(bars);
                }
            }
        }
        if (showEma50 && emaSeriesRef.current && bars.length >= 50) {
            const tail = computeEmaSeries(bars, 50);
            const last = tail[tail.length - 1];
            if (last) {
                try {
                    emaSeriesRef.current.update({ time: last.time as UTCTimestamp, value: last.value });
                } catch {
                    syncIndicators(bars);
                }
            }
        }
        if (showTickVolume && volSeriesRef.current && lastDelta.formingBar) {
            const b = lastDelta.formingBar;
            try {
                volSeriesRef.current.update({
                    time: b.time as UTCTimestamp,
                    value: Math.max(0, b.tick_volume || 0),
                    color: b.close >= b.open ? palette.bullVol : palette.bearVol,
                });
            } catch {
                syncIndicators(bars);
            }
        }
        if ((showRsi14 || showAtr14) && lastDelta.rolledOver) {
            syncIndicators(bars);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [lastDelta]);

    // 7. Live Bid / Ask price lines — ONLY plotted when quote belongs to the same context & session as bars!
    useEffect(() => {
        const candles = candleSeriesRef.current;
        if (!candles) return;

        const clearLines = () => {
            if (bidLineRef.current) {
                candles.removePriceLine(bidLineRef.current);
                bidLineRef.current = null;
            }
            if (askLineRef.current) {
                candles.removePriceLine(askLineRef.current);
                askLineRef.current = null;
            }
        };

        if (!quoteConsistent || !quote || !Number.isFinite(quote.bid) || quote.bid <= 0) {
            clearLines();
            return;
        }

        if (!bidLineRef.current) {
            bidLineRef.current = candles.createPriceLine({
                price: quote.bid,
                color: palette.bull,
                lineWidth: 1,
                lineStyle: LineStyle.Dashed,
                axisLabelVisible: false,
                title: 'Bid',
            });
        } else {
            bidLineRef.current.applyOptions({ price: quote.bid, color: palette.bull });
        }

        if (Number.isFinite(quote.ask) && quote.ask >= quote.bid) {
            if (!askLineRef.current) {
                askLineRef.current = candles.createPriceLine({
                    price: quote.ask,
                    color: palette.bear,
                    lineWidth: 1,
                    lineStyle: LineStyle.Dotted,
                    axisLabelVisible: false,
                    title: 'Ask',
                });
            } else {
                askLineRef.current.applyOptions({ price: quote.ask, color: palette.bear });
            }
        }
    }, [quote, quoteConsistent, palette]);

    // 8. Optional Show Trades overlay (Section 10 — read-only visualization ONLY; zero order buttons!)
    useEffect(() => {
        const candles = candleSeriesRef.current;
        if (!candles) return;

        for (const line of tradeLinesRef.current) {
            try {
                candles.removePriceLine(line);
            } catch {
                // ignore
            }
        }
        tradeLinesRef.current = [];
        if (markersPluginRef.current) {
            try {
                markersPluginRef.current.setMarkers([]);
            } catch {
                // ignore
            }
        }

        if (!showTrades || bars.length === 0) return;

        const openPos = positions.filter(
            (p) => p.management_status !== 'CLOSED' && p.symbol === 'XAUUSD'
        );
        for (const pos of openPos) {
            tradeLinesRef.current.push(
                candles.createPriceLine({
                    price: pos.original_entry_price,
                    color: palette.accent,
                    lineWidth: 1,
                    lineStyle: LineStyle.Solid,
                    axisLabelVisible: true,
                    title: `${pos.side} Entry`,
                })
            );
            if (pos.current_stop_loss > 0) {
                tradeLinesRef.current.push(
                    candles.createPriceLine({
                        price: pos.current_stop_loss,
                        color: palette.bear,
                        lineWidth: 1,
                        lineStyle: LineStyle.Dashed,
                        axisLabelVisible: true,
                        title: 'SL',
                    })
                );
            }
            if (pos.current_take_profit > 0) {
                tradeLinesRef.current.push(
                    candles.createPriceLine({
                        price: pos.current_take_profit,
                        color: palette.bull,
                        lineWidth: 1,
                        lineStyle: LineStyle.Dashed,
                        axisLabelVisible: true,
                        title: 'TP',
                    })
                );
            }
        }

        const firstT = bars[0].time;
        const lastT = bars[bars.length - 1].time;
        const markers: SeriesMarker<Time>[] = [];
        for (const tr of journalEntries) {
            if (tr.symbol !== 'XAUUSD') continue;
            const rawUtc = (tr as unknown as { updated_at_utc?: string }).updated_at_utc;
            const tSec = rawUtc ? Math.floor(Date.parse(rawUtc) / 1000) : NaN;
            if (!Number.isFinite(tSec) || tSec < firstT || tSec > lastT) continue;
            let best = bars[0];
            let bestDiff = Infinity;
            for (const b of bars) {
                const diff = Math.abs(b.time - tSec);
                if (diff < bestDiff) {
                    bestDiff = diff;
                    best = b;
                }
            }
            const isBuy = tr.before_entry.intended_direction === 'BUY';
            markers.push({
                time: best.time as UTCTimestamp,
                position: isBuy ? 'belowBar' : 'aboveBar',
                color: isBuy ? palette.bull : palette.bear,
                shape: isBuy ? 'arrowUp' : 'arrowDown',
                text: tr.after_exit?.infrastructure_test_trade ? 'Infra Test' : tr.before_entry.intended_direction,
            });
        }
        markers.sort((a, b) => Number(a.time) - Number(b.time));
        if (markers.length > 0) {
            if (!markersPluginRef.current) {
                markersPluginRef.current = createSeriesMarkers(candles, markers);
            } else {
                markersPluginRef.current.setMarkers(markers);
            }
        }
    }, [showTrades, positions, journalEntries, bars, palette]);

    const handleResetView = useCallback(() => {
        const chart = chartRef.current;
        if (!chart || bars.length === 0) return;
        const visibleCount = compact ? 70 : 100;
        chart.timeScale().setVisibleLogicalRange({
            from: Math.max(0, bars.length - visibleCount),
            to: bars.length + 6,
        });
        chart.priceScale('right').applyOptions({ autoScale: true });
        setViewingHistory(false);
    }, [bars.length, compact]);

    const handleGoToLive = useCallback(() => {
        const chart = chartRef.current;
        if (!chart) return;
        chart.timeScale().scrollToRealTime();
        chart.priceScale('right').applyOptions({ autoScale: true });
        setViewingHistory(false);
    }, []);

    const activeBar = hoveredBar ?? (bars.length > 0 ? bars[bars.length - 1] : null);
    const candleState = deriveCandleStateLabel(activeBar, feedStatus, clockVerified);
    const activeIndicatorCount =
        (showSma20 ? 1 : 0) +
        (showEma50 ? 1 : 0) +
        (showTickVolume ? 1 : 0) +
        (showRsi14 ? 1 : 0) +
        (showAtr14 ? 1 : 0);

    return (
        <div
            className={`${fullscreen ? 'fixed inset-3 sm:inset-5 z-50 flex flex-col justify-between p-4 sm:p-5 overflow-auto' : 'p-4'} cf-card`}
            style={fullscreen ? { boxShadow: 'var(--shadow-elevated)' } : undefined}
            data-testid="confluence-live-chart"
            data-feed-status={feedStatus}
            data-timeframe={timeframe}
            data-bars-count={bars.length}
            data-render-updates={live.renderUpdateCount}
        >
            {/* Compact Header Row 1: Instrument · Timeframes · Status · Indicators · Actions */}
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    <span
                        className="inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-extrabold tracking-tight"
                        style={{
                            borderColor: 'color-mix(in srgb, var(--accent-gold) 65%, var(--border-subtle))',
                            background: 'color-mix(in srgb, var(--accent-gold) 16%, transparent)',
                            color: 'var(--text-primary)',
                        }}
                    >
                        XAUUSD <span style={{ color: 'var(--text-muted)', fontWeight: 600 }}>· Gold</span>
                    </span>

                    <div
                        className="inline-flex rounded-lg border p-0.5"
                        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)' }}
                        role="group"
                        aria-label="Chart timeframe selector"
                    >
                        {ALL_TIMEFRAMES.map((tf) => {
                            const active = tf === timeframe;
                            return (
                                <button
                                    key={tf}
                                    type="button"
                                    onClick={() => {
                                        setTimeframe(tf);
                                        setHoveredBar(null);
                                        setViewingHistory(false);
                                    }}
                                    className="rounded-md px-2 py-1 text-[11px] font-bold transition cursor-pointer"
                                    style={{
                                        background: active ? 'var(--bg-surface)' : 'transparent',
                                        color: active ? 'var(--accent)' : 'var(--text-secondary)',
                                    }}
                                    aria-pressed={active}
                                >
                                    {tf}
                                </button>
                            );
                        })}
                    </div>

                    <StatusBadge
                        label={feedStatusLabel}
                        tone={feedStatusTone(feedStatus)}
                        compact
                    />

                    {countdownLabel && (
                        <span
                            className="rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums"
                            style={{ background: 'var(--bg-surface-2)', color: 'var(--text-secondary)' }}
                            title="Time remaining until current candle closes"
                        >
                            {countdownLabel}
                        </span>
                    )}
                </div>

                <div className="flex flex-wrap items-center gap-1.5 relative">
                    <div className="relative">
                        <button
                            type="button"
                            onClick={() => setIndicatorsOpen((v) => !v)}
                            className="cf-btn cf-btn-outline px-2.5 py-1 min-h-0 text-[11px]"
                            aria-expanded={indicatorsOpen}
                            aria-haspopup="menu"
                        >
                            Indicators ({activeIndicatorCount})
                        </button>
                        {indicatorsOpen && (
                            <div
                                role="menu"
                                className="absolute right-0 mt-1.5 z-30 w-60 rounded-xl border p-2.5 text-xs space-y-1.5"
                                style={{
                                    background: 'var(--bg-surface)',
                                    borderColor: 'var(--border-subtle)',
                                    boxShadow: 'var(--shadow-elevated)',
                                }}
                            >
                                <div className="text-[10px] font-bold uppercase tracking-wider px-1" style={{ color: 'var(--text-muted)' }}>
                                    Overlays (Display Only)
                                </div>
                                {[
                                    ['SMA 20', showSma20, () => setShowSma20((v) => !v), palette.sma],
                                    ['EMA 50', showEma50, () => setShowEma50((v) => !v), palette.ema],
                                    ['Tick Volume (Broker)', showTickVolume, () => setShowTickVolume((v) => !v), palette.bull],
                                    ['RSI 14 (Sub-pane)', showRsi14, () => setShowRsi14((v) => !v), palette.rsi],
                                    ['ATR 14 (Sub-pane)', showAtr14, () => setShowAtr14((v) => !v), palette.atr],
                                    ['Show Trades Overlay', showTrades, () => setShowTrades((v) => !v), palette.accent],
                                ].map(([label, checked, toggle, swatch]) => (
                                    <label
                                        key={String(label)}
                                        className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 cursor-pointer hover:bg-[var(--bg-surface-2)]"
                                    >
                                        <span className="flex items-center gap-2">
                                            <span
                                                className="h-2.5 w-2.5 rounded-full shrink-0"
                                                style={{ background: String(swatch) }}
                                            />
                                            <span style={{ color: 'var(--text-primary)' }}>{String(label)}</span>
                                        </span>
                                        <input
                                            type="checkbox"
                                            checked={Boolean(checked)}
                                            onChange={toggle as () => void}
                                            className="accent-[var(--accent)]"
                                        />
                                    </label>
                                ))}
                                <p className="text-[10px] px-1 pt-1 m-0 border-t" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    Derived from displayed candles only. Never modifies frozen strategy parameters.
                                </p>
                            </div>
                        )}
                    </div>

                    <button
                        type="button"
                        onClick={handleResetView}
                        className="cf-btn cf-btn-outline px-2 py-1 min-h-0 text-[11px]"
                        title="Reset zoom and price scale"
                    >
                        Reset
                    </button>

                    {!fixtureSnapshot && (
                        <button
                            type="button"
                            onClick={() => void live.refreshSnapshot()}
                            className="cf-btn cf-btn-outline p-1.5 min-h-0"
                            aria-label="Reload chart bars"
                            title="Reload operational chart bars"
                        >
                            <IconRefresh size={13} />
                        </button>
                    )}

                    <button
                        type="button"
                        onClick={() => setFullscreen((f) => !f)}
                        className="cf-btn cf-btn-outline p-1.5 min-h-0"
                        aria-label={fullscreen ? 'Exit fullscreen chart' : 'Fullscreen chart'}
                        title={fullscreen ? 'Exit fullscreen chart' : 'Fullscreen chart'}
                    >
                        {fullscreen ? <IconX size={14} /> : <IconMaximize size={14} />}
                    </button>
                </div>
            </div>

            {/* Compact Row 2: Live Quote (Bid / Ask / Spread) + Contextual OHLC & Candle State */}
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
                <div className="flex flex-wrap items-center gap-3 font-mono">
                    <span>
                        <span style={{ color: 'var(--text-muted)' }}>Bid </span>
                        <strong style={{ color: 'var(--pnl-pos)' }}>
                            {quote ? quote.bid.toFixed(priceDigits) : '—'}
                        </strong>
                    </span>
                    <span>
                        <span style={{ color: 'var(--text-muted)' }}>Ask </span>
                        <strong style={{ color: 'var(--pnl-neg)' }}>
                            {quote ? quote.ask.toFixed(priceDigits) : '—'}
                        </strong>
                    </span>
                    <span>
                        <span style={{ color: 'var(--text-muted)' }}>Spread </span>
                        <strong>{quote ? `${quote.spread_points} pts` : '—'}</strong>
                    </span>
                </div>

                {activeBar && (
                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        <span>{formatChartTimestamp(activeBar.time, timeBasis)}</span>
                        <span>O {activeBar.open.toFixed(priceDigits)}</span>
                        <span>H {activeBar.high.toFixed(priceDigits)}</span>
                        <span>L {activeBar.low.toFixed(priceDigits)}</span>
                        <span>
                            C{' '}
                            <strong style={{ color: activeBar.close >= activeBar.open ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}>
                                {activeBar.close.toFixed(priceDigits)}
                            </strong>
                        </span>
                        <span title="Broker tick volume (not centralized exchange volume)">
                            Ticks {activeBar.tick_volume.toLocaleString('en-US')}
                        </span>
                        <StatusBadge label={candleState.label} tone={candleState.tone} compact />
                    </div>
                )}
            </div>

            {/* Main TradingView Lightweight Charts Canvas Container */}
            <div
                className="relative overflow-hidden rounded-lg border"
                style={{ borderColor: 'var(--border-subtle)', background: palette.bg, minHeight: effectiveHeight }}
            >
                <div
                    ref={containerRef}
                    className="w-full"
                    style={{ height: effectiveHeight }}
                    role="region"
                    aria-label={`Interactive XAUUSD ${timeframe} financial candlestick chart powered by TradingView Lightweight Charts`}
                />

                {/* Empty / Loading overlay when zero bars exist */}
                {bars.length === 0 && (
                    <div
                        className="absolute inset-0 flex items-center justify-center p-4"
                        style={{ background: palette.bg }}
                    >
                        <EmptyState
                            icon={<IconCandles size={22} />}
                            title={
                                feedStatus === 'LOADING'
                                    ? `Loading XAUUSD ${timeframe} candles from MetaTrader 5…`
                                    : `No operational XAUUSD ${timeframe} candles available`
                            }
                            description={
                                feedStatusDetail ||
                                'CONFLUENCE AI never fabricates candles. Ensure MetaTrader 5 is running and connected.'
                            }
                        />
                    </div>
                )}

                {/* Non-intrusive Go to Live button when user scrolls backward into history */}
                {viewingHistory && bars.length > 0 && (
                    <button
                        type="button"
                        onClick={handleGoToLive}
                        className="cf-btn cf-btn-primary absolute bottom-10 right-16 z-20 px-3 py-1.5 min-h-0 text-[11px] font-bold shadow-md"
                    >
                        Go to Live →
                    </button>
                )}

                {/* Loading older history indicator */}
                {live.loadingHistory && (
                    <div
                        className="absolute top-2 left-3 z-20 rounded-md px-2 py-1 text-[10px] font-semibold"
                        style={{ background: 'var(--bg-surface)', color: 'var(--text-secondary)', border: '1px solid var(--border-subtle)' }}
                    >
                        Loading earlier bars…
                    </div>
                )}
            </div>

            {/* Compact Footer: Honest Feed Detail + Safety Notice + Required TradingView Apache 2.0 Attribution */}
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                <div className="flex flex-wrap items-center gap-2.5 min-w-0">
                    <span className="truncate" title={feedStatusDetail}>
                        {feedStatusDetail || 'MT5 read-only operational market feed.'}
                    </span>
                    {updatedAtUtc && (
                        <span className="font-mono text-[10px] shrink-0">
                            Updated {updatedAtUtc.replace('T', ' ').slice(11, 19)} UTC
                        </span>
                    )}
                </div>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span>Completed candles only for strategy signals</span>
                    <a
                        href="https://www.tradingview.com/"
                        target="_blank"
                        rel="noopener noreferrer"
                        className="underline hover:opacity-80"
                        style={{ color: 'var(--text-secondary)' }}
                    >
                        TradingView Lightweight Charts
                    </a>
                </div>
            </div>
        </div>
    );
}
