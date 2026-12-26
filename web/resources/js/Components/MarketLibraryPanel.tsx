import React, { useState } from 'react';
import { router } from '@inertiajs/react';

export interface GapSummary {
    weekend_gap_count: number;
    holiday_gap_count: number;
    daily_rollover_gap_count: number;
    unexplained_gap_count: number;
}

export interface LibraryDatasetItem {
    uuid: string;
    manifest_uuid: string | null;
    dataset_version: number;
    dataset_role: 'existing_regression_baseline' | 'expanded_historical_archive' | string;
    symbol: string;
    timeframe: string;
    source: string;
    source_server: string | null;
    status: string;
    quality_status: string;
    period_start: string | null;
    period_end: string | null;
    span_days: number;
    span_years: number;
    coverage_tier: string;
    maxbars_cap_reached: boolean;
    bar_count: number;
    file_size_bytes: number;
    file_size_mb: number;
    sha256: string | null;
    sha256_short: string | null;
    spread_quality_grade: string | null;
    gap_summary: GapSummary;
    exposure_status: string;
    protected_period_status: string;
    naive_final_20pct_overlaps_prior_exposure: boolean;
    naive_final_20pct_independent: boolean;
    final_holdout_locked: boolean;
    research_eligibility: string;
    has_quality_report: boolean;
    protected_period_stats_redacted: boolean;
}

export interface QuarantinedDatasetItem {
    dataset_uuid: string | null;
    symbol: string | null;
    timeframe: string | null;
    dataset_version: number;
    quality_status: string;
    quarantine_reason: string;
    sha256_short: string | null;
    acquired_at_utc: string | null;
    research_eligibility: string;
}

export interface AcquisitionCheckpointSummary {
    job_id: string;
    status: string;
    target_years: number;
    created_at_utc: string | null;
    updated_at_utc: string | null;
    completed_at_utc: string | null;
    published_count: number;
    quarantined_count: number;
    duplicate_skipped_count: number;
    error_count: number;
    series: {
        series_key: string;
        symbol: string;
        timeframe: string;
        status: string;
        chunks_done: number;
        chunks_total: number;
        maxbars_cap_reached: boolean;
        quality_status: string | null;
        research_eligibility: string | null;
    }[];
}

export interface MarketLibraryState {
    schema_version: string;
    total_datasets: number;
    existing_regression_count: number;
    expanded_archive_count: number;
    quarantined_count: number;
    unregistered_manifests_count: number;
    instruments: string[];
    timeframes: string[];
    total_historical_bars: number;
    disk_usage: {
        used_bytes: number;
        used_mb: number;
        quota_mb: number;
        within_quota: boolean;
        market_data_bytes: number;
        market_data_mb: number;
    };
    exposure_registry_entries_count: number;
    datasets: LibraryDatasetItem[];
    quarantined_datasets: QuarantinedDatasetItem[];
    acquisition_checkpoints: AcquisitionCheckpointSummary[];
    last_discovery: Record<string, unknown> | null;
    protected_period_stats_redacted: boolean;
    separate_from_ai_research_grants: boolean;
    auto_research_on_acquisition_complete: boolean;
}

interface QualityModalPayload {
    uuid: string;
    symbol: string;
    timeframe: string;
    status: string;
    bar_count: number;
    period_start: string | null;
    period_end: string | null;
    sha256: string | null;
    dataset_version: number;
    dataset_role: string;
    exposure_status: string | null;
    research_eligibility: string | null;
    quality_report: Record<string, unknown> | null;
    protected_period_stats_redacted: boolean;
    protected_charts_available: boolean;
}

function fmtDate(iso: string | null | undefined): string {
    if (!iso) return '—';
    return iso.replace('T', ' ').slice(0, 19) + ' UTC';
}

function eligibilityBadge(elig: string): { label: string; cls: string } {
    switch (elig) {
        case 'research_ready_unexposed_confluence_window':
            return {
                label: 'Research-Ready (Unexposed Local Window)',
                cls: 'border-emerald-700 bg-emerald-950 text-emerald-300',
            };
        case 'research_ready_overlapping_tail_requires_protocol':
            return {
                label: 'Research-Ready (Tail Overlaps Prior Exposure)',
                cls: 'border-amber-700 bg-amber-950 text-amber-300',
            };
        case 'regression_baseline_only':
            return {
                label: 'Regression Baseline Only (Previously Inspected)',
                cls: 'border-slate-700 bg-slate-900 text-slate-300',
            };
        case 'quarantined':
            return {
                label: 'Quarantined (Ineligible)',
                cls: 'border-rose-700 bg-rose-950 text-rose-300',
            };
        default:
            return {
                label: elig,
                cls: 'border-cyan-800 bg-cyan-950 text-cyan-300',
            };
    }
}

function spreadBadge(grade: string | null): { label: string; cls: string } {
    switch (grade) {
        case 'complete_recorded':
            return { label: 'Recorded Spread', cls: 'border-emerald-800 bg-emerald-950/70 text-emerald-300' };
        case 'recorded_with_extreme_observations':
            return { label: 'Recorded + Extreme Spikes Preserved', cls: 'border-cyan-800 bg-cyan-950/70 text-cyan-300' };
        case 'all_zero_fallback_required':
            return { label: 'Zero Spread (Fallback Active)', cls: 'border-amber-800 bg-amber-950/70 text-amber-300' };
        case 'partial_zero_fallback_required':
            return { label: 'Partial Zero Spread (Fallback)', cls: 'border-amber-800 bg-amber-950/70 text-amber-300' };
        case 'missing_spread_column':
            return { label: 'Missing Spread Column', cls: 'border-rose-800 bg-rose-950/70 text-rose-300' };
        default:
            return { label: grade ?? 'Legacy Audit', cls: 'border-slate-700 bg-slate-900 text-slate-400' };
    }
}

export function MarketLibraryPanel({
    marketLibrary,
    busyAction,
    setBusyAction,
}: {
    marketLibrary: MarketLibraryState;
    busyAction: string | null;
    setBusyAction: (action: string | null) => void;
}) {
    const [selectedSymbols, setSelectedSymbols] = useState<string[]>(['XAUUSD', 'EURUSD']);
    const [selectedTimeframes, setSelectedTimeframes] = useState<string[]>(['M15', 'H1', 'H4']);
    const [targetYears, setTargetYears] = useState<number>(5);
    const [roleFilter, setRoleFilter] = useState<'all' | 'expanded_historical_archive' | 'existing_regression_baseline'>('all');
    const [inspectedQuality, setInspectedQuality] = useState<QualityModalPayload | null>(null);
    const [qualityLoadingUuid, setQualityLoadingUuid] = useState<string | null>(null);
    const [qualityError, setQualityError] = useState<string | null>(null);

    const toggleItem = (list: string[], val: string, setter: (next: string[]) => void) => {
        if (list.includes(val)) {
            if (list.length > 1) setter(list.filter((x) => x !== val));
        } else {
            setter([...list, val]);
        }
    };

    const handleDiscoverCoverage = () => {
        setBusyAction('mt5-discover');
        router.post(
            '/research/datasets/discover',
            { symbols: selectedSymbols, timeframes: selectedTimeframes, years: targetYears },
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleAcquire = (resumeJobId?: string) => {
        setBusyAction(resumeJobId ? `resume-${resumeJobId}` : 'mt5-acquire');
        router.post(
            '/research/datasets/acquire',
            {
                symbols: selectedSymbols,
                timeframes: selectedTimeframes,
                years: targetYears,
                ...(resumeJobId ? { resume_job_id: resumeJobId } : {}),
            },
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleAcquisitionControl = (jobId: string, action: 'pause' | 'cancel' | 'resume') => {
        setBusyAction(`acq-${action}-${jobId}`);
        router.post(
            '/research/datasets/acquisition/control',
            { job_id: jobId, action },
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleVerifyDataset = (uuid: string) => {
        setBusyAction(`verify-${uuid}`);
        router.post(
            `/research/datasets/${uuid}/verify`,
            {},
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleInspectQuality = async (uuid: string) => {
        setQualityLoadingUuid(uuid);
        setQualityError(null);
        try {
            const resp = await fetch(`/api/research/datasets/${encodeURIComponent(uuid)}/quality`, {
                headers: { Accept: 'application/json' },
            });
            if (!resp.ok) {
                throw new Error(`HTTP ${resp.status}`);
            }
            const data = (await resp.json()) as QualityModalPayload;
            setInspectedQuality(data);
        } catch (err) {
            setQualityError(err instanceof Error ? err.message : 'Unable to load dataset quality report.');
        } finally {
            setQualityLoadingUuid(null);
        }
    };

    const filteredDatasets = marketLibrary.datasets.filter((d) =>
        roleFilter === 'all' ? true : d.dataset_role === roleFilter
    );

    return (
        <div className="space-y-6">
            {/* Header & Boundary Banner */}
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-widest text-cyan-400">
                        V1.5 Historical Market Library · Read-Only MT5 Acquisition
                    </p>
                    <h1 className="text-2xl font-bold">Market Datasets & Exposure Registry</h1>
                    <p className="mt-1 max-w-3xl text-xs text-slate-400">
                        Immutable versioned OHLCV Parquet archives on <code className="text-slate-300">E:\CONFLUENCE-DATA</code> with
                        SHA-256 verification, four-category gap auditing, spread integrity, and cross-version historical exposure tracking.
                        Historical acquisition is strictly separate from external AI research grants and never auto-launches research.
                    </p>
                </div>
                <div className="flex flex-wrap gap-2">
                    <span className="rounded-full border border-emerald-800 bg-emerald-950 px-3 py-1 text-[11px] text-emerald-300">
                        MT5 READ-ONLY ONLY
                    </span>
                    <span className="rounded-full border border-cyan-800 bg-cyan-950 px-3 py-1 text-[11px] text-cyan-300">
                        PROTECTED HOLDOUT STATS REDACTED
                    </span>
                </div>
            </div>

            {/* Summary KPI Grid */}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <p className="text-xs text-slate-400">Registered Datasets</p>
                    <p className="mt-1 text-2xl font-bold text-slate-100">{marketLibrary.total_datasets}</p>
                    <p className="mt-1 text-[11px] text-slate-500">
                        {marketLibrary.expanded_archive_count} expanded · {marketLibrary.existing_regression_count} regression · {marketLibrary.quarantined_count} quarantined
                    </p>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <p className="text-xs text-slate-400">Instruments & Timeframes</p>
                    <p className="mt-1 text-lg font-bold text-cyan-300">
                        {marketLibrary.instruments.length > 0 ? marketLibrary.instruments.join(', ') : 'None'}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">
                        Timeframes: {marketLibrary.timeframes.length > 0 ? marketLibrary.timeframes.join(', ') : '—'}
                    </p>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <p className="text-xs text-slate-400">Total Historical Bars</p>
                    <p className="mt-1 text-2xl font-bold font-mono text-slate-100">
                        {marketLibrary.total_historical_bars.toLocaleString()}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">Completed UTC bars only</p>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <p className="text-xs text-slate-400">Library Disk Usage</p>
                    <p className="mt-1 text-2xl font-bold font-mono text-slate-100">
                        {marketLibrary.disk_usage.market_data_mb.toFixed(2)} MB
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">
                        Total root: {marketLibrary.disk_usage.used_mb.toFixed(2)} / {marketLibrary.disk_usage.quota_mb} MB quota
                    </p>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <p className="text-xs text-slate-400">Exposure Registry</p>
                    <p className="mt-1 text-2xl font-bold font-mono text-amber-300">
                        {marketLibrary.exposure_registry_entries_count}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">Tracked historical intervals</p>
                </div>
            </div>

            {/* Safe Operator Acquisition Control Panel (Section 19) */}
            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                        <h2 className="text-sm font-semibold text-slate-100">
                            Operator Historical Acquisition Controls (Read-Only MT5)
                        </h2>
                        <p className="text-xs text-slate-400">
                            Discover broker archive depth or start a bounded, chunked, resumable download. Separate from AI grants; never executes research upon completion.
                        </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                        <button
                            type="button"
                            disabled={busyAction !== null}
                            onClick={handleDiscoverCoverage}
                            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                            {busyAction === 'mt5-discover' ? 'Discovering MT5 Coverage...' : 'Discover MT5 Coverage'}
                        </button>
                        <button
                            type="button"
                            disabled={busyAction !== null}
                            onClick={() => handleAcquire()}
                            className="rounded-lg border border-cyan-700 bg-cyan-950 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                        >
                            {busyAction === 'mt5-acquire' ? 'Acquiring Historical Data...' : `Start Approved ${targetYears}Y Acquisition`}
                        </button>
                    </div>
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-6 border-t border-slate-800 pt-4 text-xs">
                    <div className="flex items-center gap-2">
                        <span className="text-slate-400">Instruments:</span>
                        {['XAUUSD', 'EURUSD'].map((sym) => (
                            <button
                                key={sym}
                                type="button"
                                onClick={() => toggleItem(selectedSymbols, sym, setSelectedSymbols)}
                                className={`rounded border px-2.5 py-1 font-mono ${
                                    selectedSymbols.includes(sym)
                                        ? 'border-cyan-600 bg-cyan-950 text-cyan-200'
                                        : 'border-slate-700 bg-slate-950 text-slate-500'
                                }`}
                            >
                                {sym}
                            </button>
                        ))}
                    </div>
                    <div className="flex items-center gap-2">
                        <span className="text-slate-400">Timeframes:</span>
                        {['M15', 'H1', 'H4'].map((tf) => (
                            <button
                                key={tf}
                                type="button"
                                onClick={() => toggleItem(selectedTimeframes, tf, setSelectedTimeframes)}
                                className={`rounded border px-2.5 py-1 font-mono ${
                                    selectedTimeframes.includes(tf)
                                        ? 'border-cyan-600 bg-cyan-950 text-cyan-200'
                                        : 'border-slate-700 bg-slate-950 text-slate-500'
                                }`}
                            >
                                {tf}
                            </button>
                        ))}
                    </div>
                    <div className="flex items-center gap-2">
                        <span className="text-slate-400">Target Depth:</span>
                        <select
                            value={targetYears}
                            onChange={(e) => setTargetYears(Number(e.target.value))}
                            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
                        >
                            <option value={1}>1 Year (Minimum)</option>
                            <option value={3}>3 Years (Preferred)</option>
                            <option value={5}>5 Years (Extended Target)</option>
                        </select>
                    </div>
                </div>

                {/* Recent Acquisition Progress / Checkpoints */}
                {marketLibrary.acquisition_checkpoints.length > 0 && (
                    <div className="mt-4 space-y-2 border-t border-slate-800 pt-4">
                        <p className="text-xs font-semibold text-slate-300">Acquisition Jobs & Resumable Checkpoints</p>
                        {marketLibrary.acquisition_checkpoints.slice(0, 4).map((cp) => (
                            <div
                                key={cp.job_id}
                                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs"
                            >
                                <div>
                                    <span className="font-mono font-semibold text-cyan-300">{cp.job_id}</span>
                                    <span className="ml-2 rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] uppercase text-slate-300">
                                        {cp.status}
                                    </span>
                                    <span className="ml-2 text-slate-400">
                                        Target {cp.target_years}Y · Published: {cp.published_count} · Quarantined: {cp.quarantined_count} · Dup Skipped: {cp.duplicate_skipped_count}
                                    </span>
                                    <div className="mt-1 flex flex-wrap gap-1.5 text-[11px] text-slate-400">
                                        {cp.series.map((s) => (
                                            <span key={s.series_key} className="rounded bg-slate-900 px-2 py-0.5 font-mono">
                                                {s.series_key}: {s.status} ({s.chunks_done}/{s.chunks_total} chunks{s.maxbars_cap_reached ? ' · maxbars cap' : ''})
                                            </span>
                                        ))}
                                    </div>
                                </div>
                                {cp.status !== 'completed' && cp.status !== 'cancelled' && (
                                    <div className="flex gap-1.5">
                                        <button
                                            type="button"
                                            disabled={busyAction !== null}
                                            onClick={() => handleAcquisitionControl(cp.job_id, 'pause')}
                                            className="rounded border border-amber-700 bg-amber-950 px-2 py-1 text-[11px] text-amber-200 hover:bg-amber-900"
                                        >
                                            Pause
                                        </button>
                                        <button
                                            type="button"
                                            disabled={busyAction !== null}
                                            onClick={() => handleAcquire(cp.job_id)}
                                            className="rounded border border-cyan-700 bg-cyan-950 px-2 py-1 text-[11px] text-cyan-200 hover:bg-cyan-900"
                                        >
                                            Resume
                                        </button>
                                        <button
                                            type="button"
                                            disabled={busyAction !== null}
                                            onClick={() => handleAcquisitionControl(cp.job_id, 'cancel')}
                                            className="rounded border border-rose-700 bg-rose-950 px-2 py-1 text-[11px] text-rose-200 hover:bg-rose-900"
                                        >
                                            Cancel
                                        </button>
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                )}
            </section>

            {/* Dataset Filter Tabs */}
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex gap-1.5 text-xs">
                    {[
                        ['all', `All Registered (${marketLibrary.total_datasets})`],
                        ['expanded_historical_archive', `New Multi-Year Archives (${marketLibrary.expanded_archive_count})`],
                        ['existing_regression_baseline', `Existing 88d Regression Baselines (${marketLibrary.existing_regression_count})`],
                    ].map(([key, label]) => (
                        <button
                            key={key}
                            type="button"
                            onClick={() => setRoleFilter(key as typeof roleFilter)}
                            className={`rounded-lg border px-3 py-1.5 font-medium ${
                                roleFilter === key
                                    ? 'border-cyan-700 bg-cyan-950/60 text-cyan-200'
                                    : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200'
                            }`}
                        >
                            {label}
                        </button>
                    ))}
                </div>
                {qualityError && (
                    <span className="text-xs text-rose-300">Quality report error: {qualityError}</span>
                )}
            </div>

            {/* Main Registered Datasets Table */}
            {filteredDatasets.length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">
                    No datasets match the current filter. Use the acquisition panel above to discover or acquire read-only MT5 historical archives.
                </div>
            ) : (
                <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900">
                    <table className="w-full text-left text-xs">
                        <thead className="border-b border-slate-800 text-slate-400">
                            <tr>
                                <th className="p-3">Instrument & Version</th>
                                <th className="p-3">Actual Coverage (UTC)</th>
                                <th className="p-3">Bars & Size</th>
                                <th className="p-3">Quality & Spread</th>
                                <th className="p-3">Gap Classification</th>
                                <th className="p-3">Exposure & Eligibility</th>
                                <th className="p-3">SHA-256 / Actions</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70">
                            {filteredDatasets.map((d) => {
                                const elig = eligibilityBadge(d.research_eligibility);
                                const sp = spreadBadge(d.spread_quality_grade);
                                return (
                                    <tr key={d.uuid} className="hover:bg-slate-800/40 align-top">
                                        <td className="p-3">
                                            <div className="font-semibold text-slate-100">
                                                {d.symbol} <span className="text-cyan-400">{d.timeframe}</span>{' '}
                                                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                                    v{d.dataset_version}
                                                </span>
                                            </div>
                                            <div className="mt-1">
                                                <span
                                                    className={`inline-block rounded-full border px-2 py-0.5 text-[10px] ${
                                                        d.dataset_role === 'expanded_historical_archive'
                                                            ? 'border-cyan-700 bg-cyan-950/70 text-cyan-200'
                                                            : 'border-slate-700 bg-slate-950 text-slate-400'
                                                    }`}
                                                >
                                                    {d.dataset_role === 'expanded_historical_archive'
                                                        ? 'Expanded Archive'
                                                        : 'Existing Regression'}
                                                </span>
                                            </div>
                                            {d.source_server && (
                                                <div className="mt-1 text-[10px] text-slate-500">{d.source_server}</div>
                                            )}
                                        </td>
                                        <td className="p-3 text-slate-300">
                                            <div>{fmtDate(d.period_start)}</div>
                                            <div className="text-slate-500">→ {fmtDate(d.period_end)}</div>
                                            <div className="mt-1 font-mono text-[11px] text-cyan-300">
                                                {d.span_years.toFixed(2)}y ({d.span_days.toFixed(0)}d · {d.coverage_tier})
                                            </div>
                                            {d.maxbars_cap_reached && (
                                                <div className="mt-0.5 text-[10px] text-amber-300">
                                                    MT5 maxbars cap reached
                                                </div>
                                            )}
                                        </td>
                                        <td className="p-3 font-mono">
                                            <div className="text-slate-100">{d.bar_count.toLocaleString()}</div>
                                            <div className="text-[11px] text-slate-500">{d.file_size_mb.toFixed(2)} MB</div>
                                        </td>
                                        <td className="p-3 space-y-1">
                                            <div>
                                                <span className="rounded-full border border-emerald-700 bg-emerald-950 px-2 py-0.5 text-[10px] text-emerald-300">
                                                    {d.quality_status}
                                                </span>
                                            </div>
                                            <div>
                                                <span className={`inline-block rounded border px-1.5 py-0.5 text-[10px] ${sp.cls}`}>
                                                    {sp.label}
                                                </span>
                                            </div>
                                        </td>
                                        <td className="p-3 font-mono text-[11px] text-slate-300">
                                            <div>wknd: {d.gap_summary.weekend_gap_count}</div>
                                            <div>hol: {d.gap_summary.holiday_gap_count}</div>
                                            <div>roll: {d.gap_summary.daily_rollover_gap_count}</div>
                                            <div className={d.gap_summary.unexplained_gap_count > 0 ? 'text-amber-300' : 'text-slate-400'}>
                                                unexp: {d.gap_summary.unexplained_gap_count}
                                            </div>
                                        </td>
                                        <td className="p-3 space-y-1">
                                            <div>
                                                <span className={`inline-block rounded-full border px-2 py-0.5 text-[10px] ${elig.cls}`}>
                                                    {elig.label}
                                                </span>
                                            </div>
                                            <div className="text-[10px] text-slate-400">
                                                Protected: <span className="text-slate-200">{d.protected_period_status}</span>
                                            </div>
                                            {d.naive_final_20pct_overlaps_prior_exposure && (
                                                <div className="text-[10px] text-amber-300">
                                                    Final 20% overlaps prior exposure (NOT independent)
                                                </div>
                                            )}
                                        </td>
                                        <td className="p-3 space-y-1.5">
                                            <div className="font-mono text-[11px] text-slate-400" title={d.sha256 ?? ''}>
                                                {d.sha256_short ?? '—'}
                                            </div>
                                            <div className="flex flex-wrap gap-1.5">
                                                <button
                                                    type="button"
                                                    disabled={busyAction !== null}
                                                    onClick={() => handleVerifyDataset(d.uuid)}
                                                    className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                                                >
                                                    {busyAction === `verify-${d.uuid}` ? 'Verifying...' : 'Verify'}
                                                </button>
                                                <button
                                                    type="button"
                                                    disabled={qualityLoadingUuid === d.uuid}
                                                    onClick={() => handleInspectQuality(d.uuid)}
                                                    className="rounded border border-cyan-800 bg-cyan-950 px-2 py-0.5 text-[11px] text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                                                >
                                                    {qualityLoadingUuid === d.uuid ? 'Loading...' : 'Quality'}
                                                </button>
                                            </div>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}

            {/* Quarantined Datasets Section (Strictly separated from Research-Ready) */}
            {marketLibrary.quarantined_datasets.length > 0 && (
                <section className="rounded-xl border border-rose-900/70 bg-rose-950/20 p-5">
                    <h2 className="text-sm font-semibold text-rose-300">
                        Quarantined Datasets ({marketLibrary.quarantined_datasets.length}) — Ineligible for Research
                    </h2>
                    <div className="mt-3 space-y-2 text-xs">
                        {marketLibrary.quarantined_datasets.map((q, idx) => (
                            <div key={q.dataset_uuid ?? idx} className="rounded border border-rose-900/60 bg-slate-950 p-3">
                                <span className="font-semibold text-rose-200">
                                    {q.symbol} {q.timeframe} v{q.dataset_version}
                                </span>{' '}
                                <span className="font-mono text-slate-400">({q.sha256_short})</span>
                                <div className="mt-1 text-rose-300">{q.quarantine_reason}</div>
                            </div>
                        ))}
                    </div>
                </section>
            )}

            {/* Redacted Quality Report Drawer */}
            {inspectedQuality && (
                <section className="rounded-xl border border-cyan-800 bg-slate-900 p-5">
                    <div className="flex items-start justify-between gap-4">
                        <div>
                            <h3 className="text-sm font-semibold text-cyan-300">
                                Quality & Exposure Audit — {inspectedQuality.symbol} {inspectedQuality.timeframe} v{inspectedQuality.dataset_version}
                            </h3>
                            <p className="text-[11px] text-slate-400">
                                SHA-256: <code className="text-slate-300">{inspectedQuality.sha256}</code> · Protected holdout charts & distribution statistics strictly redacted.
                            </p>
                        </div>
                        <button
                            type="button"
                            onClick={() => setInspectedQuality(null)}
                            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800"
                        >
                            Close
                        </button>
                    </div>
                    <pre className="mt-3 max-h-96 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
                        {JSON.stringify(
                            inspectedQuality.quality_report ?? {
                                exposure_status: inspectedQuality.exposure_status,
                                research_eligibility: inspectedQuality.research_eligibility,
                                protected_period_stats_redacted: inspectedQuality.protected_period_stats_redacted,
                                protected_charts_available: inspectedQuality.protected_charts_available,
                                note: 'Legacy V1 baseline dataset; run Verify to perform live V1.5 integrity audit.',
                            },
                            null,
                            2
                        )}
                    </pre>
                </section>
            )}
        </div>
    );
}
