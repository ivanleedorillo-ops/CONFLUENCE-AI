import { useCallback, useEffect, useRef, useState } from 'react';
import type { ChartBar } from './chartIndicators';

export type ChartTimeframe = 'M1' | 'M5' | 'M15' | 'H1' | 'H4' | 'D1';

export type ChartFeedStatus =
    | 'LIVE'
    | 'DELAYED'
    | 'MARKET_CLOSED'
    | 'MAINTENANCE'
    | 'STALE'
    | 'DISCONNECTED'
    | 'CLOCK_UNVERIFIED'
    | 'HISTORICAL_ONLY'
    | 'SIMULATED'
    | 'LOADING'
    | 'UNAVAILABLE';

export interface ChartQuote {
    symbol: string;
    bid: number;
    ask: number;
    last?: number | null;
    spread_points: number;
    chart_price_basis?: 'BID' | 'LAST';
    raw_broker_time_s?: number;
    raw_broker_time_msc?: number;
    normalized_utc?: string | null;
    received_at_utc?: string | null;
}

export interface ChartSnapshotResponse {
    ok: boolean;
    symbol: string;
    timeframe: ChartTimeframe;
    timeframe_seconds?: number;
    source: string;
    feed_status: ChartFeedStatus;
    feed_status_label: string;
    feed_status_detail?: string;
    connected: boolean;
    clock_integrity_verified: boolean;
    strategy_eligible?: boolean;
    time_basis?: 'normalized_utc' | 'raw_broker_unverified' | string;
    applied_offset_seconds?: number | null;
    context_id: string | null;
    connection_generation?: number;
    account_context?: {
        masked_login?: string | null;
        broker_server?: string | null;
        trade_mode?: string | null;
        account_fingerprint_short?: string | null;
    } | null;
    sequence: number;
    price_digits: number;
    price_point?: number;
    chart_price_basis?: 'BID' | 'LAST';
    volume_basis?: string;
    quote: ChartQuote | null;
    quote_consistent_with_bars: boolean;
    quote_consistency_reason?: string;
    forming_bar: ChartBar | null;
    bars_count: number;
    bars: ChartBar[];
    updated_at_utc: string;
    clock_blockers?: string[];
}

export interface ChartUpdateResponse {
    ok: boolean;
    symbol: string;
    timeframe: ChartTimeframe;
    timeframe_seconds?: number | null;
    source: string;
    feed_status: ChartFeedStatus;
    feed_status_label: string;
    feed_status_detail?: string;
    connected: boolean;
    clock_integrity_verified: boolean;
    strategy_eligible?: boolean;
    time_basis?: string;
    applied_offset_seconds?: number | null;
    context_id: string | null;
    connection_generation?: number;
    account_context?: ChartSnapshotResponse['account_context'];
    context_changed?: boolean;
    requires_snapshot?: boolean;
    has_update?: boolean;
    sequence: number;
    price_digits: number;
    chart_price_basis?: 'BID' | 'LAST';
    quote: ChartQuote | null;
    quote_consistent_with_bars: boolean;
    forming_bar: ChartBar | null;
    previous_completed_bar: ChartBar | null;
    buffer_age_seconds?: number | null;
    updated_at_utc: string;
    clock_blockers?: string[];
}

export interface IncrementalBarDelta {
    sequence: number;
    contextId: string | null;
    previousCompletedBar: ChartBar | null;
    formingBar: ChartBar | null;
    rolledOver: boolean;
}

interface SharedCacheEntry {
    snapshot: ChartSnapshotResponse;
    bars: ChartBar[];
    cachedAtMs: number;
    hasMoreHistory: boolean;
}

// Module-level context-bound cache shared cleanly between Overview and Trading pages
const SHARED_CHART_CACHE = new Map<string, SharedCacheEntry>();
let LAST_KNOWN_CONTEXT_ID: string | null = null;

function cacheKey(symbol: string, timeframe: ChartTimeframe): string {
    return `${symbol}:${timeframe}`;
}

export function clearSharedChartCache(): void {
    SHARED_CHART_CACHE.clear();
    LAST_KNOWN_CONTEXT_ID = null;
}

function mergeDeltaIntoBars(
    existing: ChartBar[],
    prevCompleted: ChartBar | null,
    forming: ChartBar | null
): { bars: ChartBar[]; rolledOver: boolean; changed: boolean } {
    if (!forming && !prevCompleted) return { bars: existing, rolledOver: false, changed: false };
    const next = existing.slice();
    let rolledOver = false;
    let changed = false;

    const upsert = (bar: ChartBar | null) => {
        if (!bar || !Number.isFinite(bar.time)) return;
        if (next.length === 0) {
            next.push(bar);
            changed = true;
            return;
        }
        const last = next[next.length - 1];
        if (bar.time === last.time) {
            next[next.length - 1] = bar;
            changed = true;
        } else if (bar.time > last.time) {
            next[next.length - 1] = { ...last, completed: true, forming: false };
            next.push(bar);
            rolledOver = true;
            changed = true;
        } else {
            const idx = next.findIndex((x) => x.time === bar.time);
            if (idx >= 0) {
                next[idx] = bar;
                changed = true;
            }
        }
    };

    if (prevCompleted) upsert({ ...prevCompleted, completed: true, forming: false });
    if (forming) upsert(forming);

    if (next.length > 1500) {
        return { bars: next.slice(-1500), rolledOver, changed };
    }
    return { bars: next, rolledOver, changed };
}

export function useLiveGoldChart({
    symbol = 'XAUUSD',
    timeframe,
    initialCount = 400,
    pollIntervalMs = 500,
    enabled = true,
}: {
    symbol?: string;
    timeframe: ChartTimeframe;
    initialCount?: number;
    pollIntervalMs?: number;
    enabled?: boolean;
}) {
    const key = cacheKey(symbol, timeframe);
    const cached = SHARED_CHART_CACHE.get(key);

    const [bars, setBars] = useState<ChartBar[]>(cached?.bars ?? []);
    const [snapshotVersion, setSnapshotVersion] = useState(cached ? 1 : 0);
    const [lastDelta, setLastDelta] = useState<IncrementalBarDelta | null>(null);
    const [quote, setQuote] = useState<ChartQuote | null>(cached?.snapshot.quote ?? null);
    const [feedStatus, setFeedStatus] = useState<ChartFeedStatus>(
        cached?.snapshot.feed_status ?? 'LOADING'
    );
    const [feedStatusLabel, setFeedStatusLabel] = useState<string>(
        cached?.snapshot.feed_status_label ?? 'Loading market data'
    );
    const [feedStatusDetail, setFeedStatusDetail] = useState<string>(
        cached?.snapshot.feed_status_detail ?? 'Connecting to MetaTrader 5 read-only feed.'
    );
    const [connected, setConnected] = useState<boolean>(cached?.snapshot.connected ?? false);
    const [clockVerified, setClockVerified] = useState<boolean>(
        cached?.snapshot.clock_integrity_verified ?? false
    );
    const [timeBasis, setTimeBasis] = useState<string>(
        cached?.snapshot.time_basis ?? 'raw_broker_unverified'
    );
    const [priceDigits, setPriceDigits] = useState<number>(cached?.snapshot.price_digits ?? 2);
    const [chartPriceBasis, setChartPriceBasis] = useState<'BID' | 'LAST'>(
        cached?.snapshot.chart_price_basis ?? 'BID'
    );
    const [quoteConsistent, setQuoteConsistent] = useState<boolean>(
        cached?.snapshot.quote_consistent_with_bars ?? false
    );
    const [contextId, setContextId] = useState<string | null>(cached?.snapshot.context_id ?? null);
    const [accountContext, setAccountContext] = useState<ChartSnapshotResponse['account_context']>(
        cached?.snapshot.account_context ?? null
    );
    const [updatedAtUtc, setUpdatedAtUtc] = useState<string | null>(
        cached?.snapshot.updated_at_utc ?? null
    );
    const [loadingHistory, setLoadingHistory] = useState(false);
    const [hasMoreHistory, setHasMoreHistory] = useState<boolean>(cached?.hasMoreHistory ?? true);
    const [lastPollLatencyMs, setLastPollLatencyMs] = useState<number | null>(null);
    const [renderUpdateCount, setRenderUpdateCount] = useState<number>(0);

    const sequenceRef = useRef<number>(cached?.snapshot.sequence ?? 0);
    const contextIdRef = useRef<string | null>(cached?.snapshot.context_id ?? null);
    const barsRef = useRef<ChartBar[]>(cached?.bars ?? []);
    const activeSymbolRef = useRef<string>(symbol);
    const activeTimeframeRef = useRef<ChartTimeframe>(timeframe);
    activeSymbolRef.current = symbol;
    activeTimeframeRef.current = timeframe;
    const requestGenRef = useRef<number>(0);
    const snapshotAbortRef = useRef<AbortController | null>(null);
    const pollAbortRef = useRef<AbortController | null>(null);
    const historyInFlightRef = useRef<boolean>(false);
    const pollInFlightRef = useRef<boolean>(false);

    const loadSnapshot = useCallback(
        async (forceReload = false) => {
            if (!enabled) return;
            const myGen = ++requestGenRef.current;
            snapshotAbortRef.current?.abort();
            const ctrl = new AbortController();
            snapshotAbortRef.current = ctrl;

            const existingCache = SHARED_CHART_CACHE.get(cacheKey(symbol, timeframe));
            if (!forceReload && existingCache && Date.now() - existingCache.cachedAtMs < 4000) {
                barsRef.current = existingCache.bars;
                sequenceRef.current = existingCache.snapshot.sequence;
                contextIdRef.current = existingCache.snapshot.context_id;
                setBars(existingCache.bars);
                setQuote(existingCache.snapshot.quote);
                setFeedStatus(existingCache.snapshot.feed_status);
                setFeedStatusLabel(existingCache.snapshot.feed_status_label);
                setFeedStatusDetail(existingCache.snapshot.feed_status_detail ?? '');
                setConnected(existingCache.snapshot.connected);
                setClockVerified(existingCache.snapshot.clock_integrity_verified);
                setTimeBasis(existingCache.snapshot.time_basis ?? 'raw_broker_unverified');
                setPriceDigits(existingCache.snapshot.price_digits ?? 2);
                setChartPriceBasis(existingCache.snapshot.chart_price_basis ?? 'BID');
                setQuoteConsistent(Boolean(existingCache.snapshot.quote_consistent_with_bars));
                setContextId(existingCache.snapshot.context_id);
                setAccountContext(existingCache.snapshot.account_context ?? null);
                setUpdatedAtUtc(existingCache.snapshot.updated_at_utc);
                setHasMoreHistory(existingCache.hasMoreHistory);
                setSnapshotVersion((v) => v + 1);
                return;
            }

            if (!existingCache) {
                setFeedStatus('LOADING');
                setFeedStatusLabel('Loading market data');
            }

            const t0 = performance.now();
            try {
                const url = `/api/v21/chart/snapshot?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&count=${initialCount}`;
                const res = await fetch(url, {
                    headers: { Accept: 'application/json' },
                    cache: 'no-store',
                    signal: ctrl.signal,
                });
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                const data = (await res.json()) as ChartSnapshotResponse;
                if (myGen !== requestGenRef.current) return; // Ignore stale response

                if (
                    data.context_id &&
                    LAST_KNOWN_CONTEXT_ID &&
                    data.context_id !== LAST_KNOWN_CONTEXT_ID
                ) {
                    SHARED_CHART_CACHE.clear();
                }
                if (data.context_id) {
                    LAST_KNOWN_CONTEXT_ID = data.context_id;
                }

                const cleanBars = Array.isArray(data.bars) ? data.bars : [];
                barsRef.current = cleanBars;
                sequenceRef.current = data.sequence ?? 0;
                contextIdRef.current = data.context_id ?? null;

                SHARED_CHART_CACHE.set(cacheKey(symbol, timeframe), {
                    snapshot: data,
                    bars: cleanBars,
                    cachedAtMs: Date.now(),
                    hasMoreHistory: cleanBars.length >= 50,
                });

                setBars(cleanBars);
                setQuote(data.quote ?? null);
                setFeedStatus(data.feed_status);
                setFeedStatusLabel(data.feed_status_label);
                setFeedStatusDetail(data.feed_status_detail ?? '');
                setConnected(Boolean(data.connected));
                setClockVerified(Boolean(data.clock_integrity_verified));
                setTimeBasis(data.time_basis ?? 'raw_broker_unverified');
                setPriceDigits(data.price_digits ?? 2);
                setChartPriceBasis(data.chart_price_basis ?? 'BID');
                setQuoteConsistent(Boolean(data.quote_consistent_with_bars));
                setContextId(data.context_id ?? null);
                setAccountContext(data.account_context ?? null);
                setUpdatedAtUtc(data.updated_at_utc ?? null);
                setHasMoreHistory(cleanBars.length >= 50);
                setLastPollLatencyMs(Math.round(performance.now() - t0));
                setSnapshotVersion((v) => v + 1);
            } catch (err) {
                if ((err as Error).name === 'AbortError' || myGen !== requestGenRef.current) return;
                setConnected(false);
                setQuoteConsistent(false);
                setFeedStatus(barsRef.current.length > 0 ? 'DISCONNECTED' : 'UNAVAILABLE');
                setFeedStatusLabel(
                    barsRef.current.length > 0 ? 'MT5 disconnected' : 'Market data unavailable'
                );
                setFeedStatusDetail(
                    'Unable to reach local chart endpoint; preserving last trustworthy bars without implying live prices.'
                );
            }
        },
        [symbol, timeframe, initialCount, enabled]
    );

    const pollUpdates = useCallback(async () => {
        if (
            !enabled ||
            document.hidden ||
            pollInFlightRef.current ||
            activeSymbolRef.current !== symbol ||
            activeTimeframeRef.current !== timeframe
        ) {
            return;
        }
        pollInFlightRef.current = true;
        const myGen = requestGenRef.current;
        pollAbortRef.current?.abort();
        const ctrl = new AbortController();
        pollAbortRef.current = ctrl;
        const t0 = performance.now();

        try {
            const params = new URLSearchParams({
                symbol,
                timeframe,
                since_sequence: String(sequenceRef.current),
            });
            if (contextIdRef.current) params.set('context_id', contextIdRef.current);

            const res = await fetch(`/api/v21/chart/updates?${params.toString()}`, {
                headers: { Accept: 'application/json' },
                cache: 'no-store',
                signal: ctrl.signal,
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const upd = (await res.json()) as ChartUpdateResponse;
            if (
                myGen !== requestGenRef.current ||
                activeSymbolRef.current !== symbol ||
                activeTimeframeRef.current !== timeframe
            ) {
                return;
            }

            setLastPollLatencyMs(Math.round(performance.now() - t0));

            if (upd.context_changed || (upd.requires_snapshot && upd.feed_status !== 'LOADING')) {
                if (upd.context_changed) {
                    SHARED_CHART_CACHE.clear();
                    LAST_KNOWN_CONTEXT_ID = upd.context_id ?? null;
                }
                pollInFlightRef.current = false;
                await loadSnapshot(true);
                return;
            }

            setFeedStatus(upd.feed_status);
            setFeedStatusLabel(upd.feed_status_label);
            setFeedStatusDetail(upd.feed_status_detail ?? '');
            setConnected(Boolean(upd.connected));
            setClockVerified(Boolean(upd.clock_integrity_verified));
            if (upd.time_basis) setTimeBasis(upd.time_basis);
            if (upd.price_digits) setPriceDigits(upd.price_digits);
            if (upd.chart_price_basis) setChartPriceBasis(upd.chart_price_basis);
            setQuoteConsistent(Boolean(upd.quote_consistent_with_bars));
            if (upd.account_context) setAccountContext(upd.account_context);
            if (upd.updated_at_utc) setUpdatedAtUtc(upd.updated_at_utc);
            if (upd.quote) setQuote(upd.quote);

            if (upd.has_update && (upd.forming_bar || upd.previous_completed_bar)) {
                sequenceRef.current = upd.sequence;
                if (upd.context_id) contextIdRef.current = upd.context_id;
                const merged = mergeDeltaIntoBars(
                    barsRef.current,
                    upd.previous_completed_bar,
                    upd.forming_bar
                );
                if (merged.changed) {
                    barsRef.current = merged.bars;
                    const cacheEntry = SHARED_CHART_CACHE.get(cacheKey(symbol, timeframe));
                    if (cacheEntry) {
                        cacheEntry.bars = merged.bars;
                        cacheEntry.cachedAtMs = Date.now();
                        cacheEntry.snapshot = {
                            ...cacheEntry.snapshot,
                            sequence: upd.sequence,
                            quote: upd.quote ?? cacheEntry.snapshot.quote,
                            feed_status: upd.feed_status,
                            feed_status_label: upd.feed_status_label,
                            connected: upd.connected,
                            clock_integrity_verified: upd.clock_integrity_verified,
                            quote_consistent_with_bars: upd.quote_consistent_with_bars,
                            forming_bar: upd.forming_bar,
                            updated_at_utc: upd.updated_at_utc,
                        };
                    }
                    setBars(merged.bars);
                    setLastDelta({
                        sequence: upd.sequence,
                        contextId: upd.context_id,
                        previousCompletedBar: upd.previous_completed_bar,
                        formingBar: upd.forming_bar,
                        rolledOver: merged.rolledOver,
                    });
                    setRenderUpdateCount((c) => c + 1);
                }
            }
        } catch (err) {
            if ((err as Error).name !== 'AbortError' && myGen === requestGenRef.current) {
                setConnected(false);
                setQuoteConsistent(false);
                if (barsRef.current.length > 0) {
                    setFeedStatus('DISCONNECTED');
                    setFeedStatusLabel('MT5 disconnected');
                }
            }
        } finally {
            pollInFlightRef.current = false;
        }
    }, [enabled, symbol, timeframe, loadSnapshot]);

    const loadMoreHistory = useCallback(async () => {
        if (!enabled || historyInFlightRef.current || !hasMoreHistory) return;
        const earliest = barsRef.current[0];
        if (!earliest) return;
        historyInFlightRef.current = true;
        setLoadingHistory(true);
        const myGen = requestGenRef.current;

        try {
            const url = `/api/v21/chart/history?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&before=${earliest.time}&limit=250`;
            const res = await fetch(url, { headers: { Accept: 'application/json' }, cache: 'no-store' });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const body = (await res.json()) as { ok: boolean; bars?: ChartBar[]; has_more?: boolean };
            if (myGen !== requestGenRef.current) return;

            const older = Array.isArray(body.bars) ? body.bars : [];
            if (older.length > 0) {
                const seen = new Set(barsRef.current.map((b) => b.time));
                const filtered = older.filter((b) => !seen.has(b.time));
                if (filtered.length > 0) {
                    const combined = [...filtered, ...barsRef.current].sort((a, b) => a.time - b.time);
                    barsRef.current = combined;
                    const ce = SHARED_CHART_CACHE.get(cacheKey(symbol, timeframe));
                    if (ce) {
                        ce.bars = combined;
                        ce.hasMoreHistory = Boolean(body.has_more);
                    }
                    setBars(combined);
                    setSnapshotVersion((v) => v + 1);
                }
            }
            setHasMoreHistory(Boolean(body.has_more) && older.length > 0);
        } catch {
            // Bounded non-fatal pagination error
        } finally {
            historyInFlightRef.current = false;
            setLoadingHistory(false);
        }
    }, [enabled, hasMoreHistory, symbol, timeframe]);

    useEffect(() => {
        if (!enabled) return;
        let cancelled = false;
        void loadSnapshot(false);

        let timerId: number | null = null;
        const schedule = () => {
            if (cancelled) return;
            if (timerId !== null) window.clearTimeout(timerId);
            if (document.hidden) return; // Suspend chart polling when tab hidden (Section 8)
            timerId = window.setTimeout(async () => {
                if (cancelled) return;
                if (!document.hidden) {
                    await pollUpdates();
                }
                if (!cancelled) {
                    schedule();
                }
            }, pollIntervalMs);
        };

        schedule();
        const onVis = () => {
            if (cancelled) return;
            if (!document.hidden) {
                // Immediate bounded resynchronization when browser focus is restored!
                void loadSnapshot(true);
                schedule();
            } else if (timerId !== null) {
                window.clearTimeout(timerId);
                timerId = null;
                pollAbortRef.current?.abort();
            }
        };
        document.addEventListener('visibilitychange', onVis);

        return () => {
            cancelled = true;
            if (timerId !== null) window.clearTimeout(timerId);
            document.removeEventListener('visibilitychange', onVis);
            snapshotAbortRef.current?.abort();
            pollAbortRef.current?.abort();
            pollInFlightRef.current = false;
        };
    }, [enabled, loadSnapshot, pollUpdates, pollIntervalMs]);

    return {
        bars,
        snapshotVersion,
        lastDelta,
        quote,
        feedStatus,
        feedStatusLabel,
        feedStatusDetail,
        connected,
        clockVerified,
        timeBasis,
        priceDigits,
        chartPriceBasis,
        quoteConsistent,
        contextId,
        accountContext,
        updatedAtUtc,
        loadingHistory,
        hasMoreHistory,
        lastPollLatencyMs,
        renderUpdateCount,
        refreshSnapshot: () => loadSnapshot(true),
        loadMoreHistory,
    };
}
