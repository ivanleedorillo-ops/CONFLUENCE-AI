import { PaperTerminal } from '../Components/PaperTerminal';
import React, { useMemo, useState } from 'react';
import { Head, router, usePage } from '@inertiajs/react';
import { AdaptiveResearchCenter, AdaptiveResearchOverviewState } from '../Components/AdaptiveResearchCenter';
import { BacktestDetailPayload, BacktestVisualizerPanel } from '../Components/BacktestCharts';
import { BackgroundResearchControlCenter } from '../Components/BackgroundResearchControlCenter';
import { ExperimentationLab, LabAndWorkerState } from '../Components/ExperimentationLab';
import { MarketLibraryPanel, MarketLibraryState } from '../Components/MarketLibraryPanel';
import {
    Mt5TradingTerminalView,
    PositionsAndOrdersView,
    RiskManagementV18View,
    TradeJournalAndPerformanceView,
    V18ReadinessAndSettingsPanel,
    statusBadgeStyle,
    useV18Status,
} from '../Components/Mt5ControlCenter';

interface FlashMessage {
    type: 'success' | 'warning' | 'error';
    message: string;
}

interface OverviewProps {
    datasets_total: number;
    datasets_validated: number;
    strategies_total: number;
    agents_total: number;
    experiments_total: number;
    experiments_completed: number;
    experiments_failed: number;
    backtests_completed: number;
    audit_events_total: number;
    memory_entries_total: number;
}

interface DatasetItem {
    uuid: string;
    symbol: string;
    timeframe: string;
    source: string;
    status: string;
    period_start: string | null;
    period_end: string | null;
    bar_count: number;
    sha256_short: string | null;
    validation: {
        is_valid?: boolean;
        weekend_gap_count?: number;
        unexpected_gap_count?: number;
        duplicate_timestamp_count?: number;
        invalid_ohlc_count?: number;
    } | null;
    created_at: string | null;
}

interface AgentItem {
    uuid: string;
    name: string;
    role: string;
    provider: string | null;
    model: string | null;
    status: string;
    last_active_at: string | null;
}

interface StrategyItem {
    uuid: string;
    name: string;
    version: number;
    description: string | null;
    status: string;
    implementation_ref: string | null;
    parameters: Record<string, unknown>;
    experiments_count: number;
    created_at: string | null;
}

interface RunSummary {
    uuid: string;
    status: string;
    engine_version: string | null;
    initial_equity: string | null;
    final_equity: string | null;
    net_profit: string | null;
    max_drawdown_pct: string | null;
    win_rate_pct: string | null;
    profit_factor: string | null;
    trade_count: number;
    risk_halted: boolean;
    anti_leakage_passed: boolean | null;
    in_sample_net_profit: number | null;
    out_of_sample_net_profit: number | null;
    benchmark_oos_net_profit: number | null;
    error_message: string | null;
    started_at: string | null;
    finished_at: string | null;
    experiment_uuid?: string | null;
    experiment_name?: string | null;
    strategy_name?: string | null;
    strategy_version?: number | null;
    symbol?: string | null;
    timeframe?: string | null;
}

interface ExperimentItem {
    uuid: string;
    name: string;
    status: string;
    random_seed: number | null;
    strategy: { uuid: string; name: string; version: number } | null;
    dataset: { uuid: string; symbol: string; timeframe: string; bar_count: number } | null;
    agent: { uuid: string; name: string; role: string } | null;
    started_at: string | null;
    finished_at: string | null;
    created_at: string | null;
    lab_mode?: boolean;
    ai_provider?: string;
    ai_model?: string;
    cycle_status?: string | null;
    degraded?: boolean;
    degraded_reason?: string | null;
    evidence_validation_status?: string | null;
    evidence_contradiction_count?: number;
    parameters_pinned?: boolean;
    hard_budget_maintained?: boolean | null;
    holdout_previously_inspected?: boolean | null;
    latest_run: RunSummary | null;
}

interface MemoryEntry {
    entry_id?: string;
    timestamp_utc?: string;
    category?: string;
    epistemic_label?: string;
    agent?: string;
    experiment_id?: string | null;
    summary?: string;
    confidence?: number | null;
    score_is_calibrated?: boolean;
    provider_mode?: string;
    requested_provider?: string;
    model_used?: string;
    execution_outcome?: string;
    finish_reason?: string | null;
    used_fallback?: boolean;
    fallback_category?: string | null;
    fallback_reason?: string | null;
    cycle_status?: string;
    degraded?: boolean;
    latency_ms?: number;
    reserved_tokens?: number;
    effective_max_tokens?: number;
    tokens_used?: number;
    outcome_status?: string;
    is_holdout_result?: boolean;
    derived_from_holdout?: boolean;
    evaluation_stage?: string;
    evidence_classification?: string;
    evidence_validation_status?: string;
    evidence_contradiction_count?: number;
    evidence?: Record<string, unknown>;
}

interface AuditEventItem {
    uuid: string;
    event_type: string;
    severity: string;
    actor_type: string;
    actor_identifier: string | null;
    subject_type: string | null;
    subject_identifier: string | null;
    context: Record<string, unknown>;
    occurred_at: string | null;
}

interface SystemHealth {
    research_only: boolean;
    live_trading_enabled: boolean;
    database_connected: boolean;
    database_driver: string;
    data_root: string;
    storage_accessible: boolean;
    python_venv_available: boolean;
    nvidia_nim_enabled: boolean;
    nvidia_nim_key_configured: boolean;
    checked_at_utc: string;
}

interface DashboardProps {
    overview: OverviewProps;
    datasets: DatasetItem[];
    marketLibrary: MarketLibraryState;
    agents: AgentItem[];
    strategies: StrategyItem[];
    experiments: ExperimentItem[];
    backtestRuns: RunSummary[];
    researchMemory: MemoryEntry[];
    auditEvents: AuditEventItem[];
    systemHealth: SystemHealth;
    labState: LabAndWorkerState;
    adaptiveOverview?: AdaptiveResearchOverviewState | null;
}

type TabKey =
    | 'overview'
    | 'paper'
    | 'positions'
    | 'agents'
    | 'backtests'
    | 'strategies'
    | 'memory'
    | 'journal'
    | 'risk'
    | 'lab'
    | 'health'
    | 'audit'
    | 'settings'
    | 'datasets'
    | 'experiments'
    | 'adaptive'
    | 'background';

const TABS: { key: TabKey; label: string }[] = [
    { key: 'overview', label: 'Overview' },
    { key: 'paper', label: 'MT5 Trading Terminal' },
    { key: 'positions', label: 'Positions & Orders' },
    { key: 'agents', label: 'AI Research Team' },
    { key: 'backtests', label: 'Historical Backtesting' },
    { key: 'strategies', label: 'Strategy Registry' },
    { key: 'memory', label: 'Research Memory' },
    { key: 'journal', label: 'Trade Journal' },
    { key: 'risk', label: 'Risk Management' },
    { key: 'lab', label: 'Experimentation Lab' },
    { key: 'health', label: 'System Health' },
    { key: 'audit', label: 'Audit Logs' },
    { key: 'settings', label: 'Settings' },
];

function formatDate(iso: string | null | undefined): string {
    if (!iso) return '—';
    return iso.replace('T', ' ').slice(0, 19) + ' UTC';
}

function formatMoney(val: string | number | null | undefined): string {
    if (val === null || val === undefined || val === '') return 'N/A';
    const num = Number(val);
    if (!Number.isFinite(num)) return 'N/A';
    const sign = num > 0 ? '+' : '';
    return `${sign}$${num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function formatPct(val: string | number | null | undefined): string {
    if (val === null || val === undefined || val === '') return 'N/A';
    const num = Number(val);
    if (!Number.isFinite(num)) return 'N/A';
    return `${num.toFixed(2)}%`;
}

function statusBadgeClass(status: string): string {
    switch (status) {
        case 'validated':
        case 'completed':
        case 'active':
            return 'border-emerald-700 bg-emerald-950 text-emerald-300';
        case 'running':
        case 'registered':
        case 'pending':
            return 'border-cyan-700 bg-cyan-950 text-cyan-300';
        case 'failed':
        case 'invalid':
        case 'error':
            return 'border-rose-700 bg-rose-950 text-rose-300';
        default:
            return 'border-amber-700 bg-amber-950 text-amber-300';
    }
}

export default function Dashboard({
    overview,
    datasets,
    marketLibrary,
    agents,
    strategies,
    experiments,
    backtestRuns,
    researchMemory,
    auditEvents,
    systemHealth,
    labState,
    adaptiveOverview = null,
}: DashboardProps) {
    const page = usePage<{ flash?: FlashMessage | null }>();
    const flash = page.props.flash ?? null;

    const [activeTab, setActiveTab] = useState<TabKey>('overview');
    const [busyAction, setBusyAction] = useState<string | null>(null);
    const [inspectedRun, setInspectedRun] = useState<BacktestDetailPayload | null>(null);
    const [inspectLoadingUuid, setInspectLoadingUuid] = useState<string | null>(null);
    const [inspectError, setInspectError] = useState<string | null>(null);
    const { status: v18Status, refresh: refreshV18Status } = useV18Status();

    const handleInspectBacktest = async (uuid: string) => {
        setInspectLoadingUuid(uuid);
        setInspectError(null);
        setActiveTab('backtests');
        try {
            const resp = await fetch(`/api/research/backtests/${encodeURIComponent(uuid)}`, {
                headers: { Accept: 'application/json' },
            });
            if (!resp.ok) {
                throw new Error(`HTTP ${resp.status}`);
            }
            const data = (await resp.json()) as BacktestDetailPayload;
            setInspectedRun(data);
        } catch (err) {
            setInspectError(err instanceof Error ? err.message : 'Unable to load backtest artifacts.');
        } finally {
            setInspectLoadingUuid(null);
        }
    };

    // Form state: Run Experiment
    const validDatasets = useMemo(
        () => datasets.filter((d) => d.status !== 'invalid'),
        [datasets]
    );
    const activeStrategies = useMemo(
        () => strategies.filter((s) => s.status === 'active' || s.status === 'draft'),
        [strategies]
    );

    const [expName, setExpName] = useState('Historical Baseline Experiment');
    const [selectedDataset, setSelectedDataset] = useState(validDatasets[0]?.uuid ?? '');
    const [selectedStrategy, setSelectedStrategy] = useState(activeStrategies[0]?.uuid ?? '');
    const [initialEquity, setInitialEquity] = useState('10000');
    const [fixedLots, setFixedLots] = useState('0.10');
    const [randomSeed, setRandomSeed] = useState('42');

    // Form state: New Strategy Version
    const [newStratName, setNewStratName] = useState<'ma_crossover' | 'rsi_signal' | 'breakout' | 'buy_and_hold'>('ma_crossover');
    const [newStratDesc, setNewStratDesc] = useState('Parameterized baseline research benchmark');
    const [paramFast, setParamFast] = useState('10');
    const [paramSlow, setParamSlow] = useState('30');

    const handleMt5Sync = () => {
        setBusyAction('sync');
        router.post(
            '/research/datasets/sync',
            { symbols: ['XAUUSD', 'EURUSD'], timeframes: ['M15', 'H1', 'H4'], days: 90 },
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleCreateStrategy = (e: React.FormEvent) => {
        e.preventDefault();
        setBusyAction('strategy');
        const parameters: Record<string, number | boolean | string> =
            newStratName === 'ma_crossover'
                ? { fast_window: Number(paramFast), slow_window: Number(paramSlow), allow_short: true }
                : newStratName === 'rsi_signal'
                ? { window: 14, oversold: 30, overbought: 70, exit_mid: 50, allow_short: true }
                : newStratName === 'breakout'
                ? { entry_window: 20, exit_window: 10, allow_short: true }
                : {};

        router.post(
            '/research/strategies',
            { name: newStratName, description: newStratDesc, parameters },
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleRunExperiment = (e: React.FormEvent) => {
        e.preventDefault();
        const dsUuid = selectedDataset || validDatasets[0]?.uuid;
        const stUuid = selectedStrategy || activeStrategies[0]?.uuid;
        if (!dsUuid || !stUuid) return;

        setBusyAction('experiment');
        router.post(
            '/research/experiments',
            {
                name: expName,
                dataset_uuid: dsUuid,
                strategy_uuid: stUuid,
                initial_equity: Number(initialEquity),
                fixed_lots: Number(fixedLots),
                random_seed: Number(randomSeed),
                run_immediately: true,
            },
            { preserveScroll: true, onFinish: () => setBusyAction(null) }
        );
    };

    const handleRunPending = (uuid: string) => {
        setBusyAction(`run-${uuid}`);
        router.post(`/research/experiments/${uuid}/run`, {}, { preserveScroll: true, onFinish: () => setBusyAction(null) });
    };

    const handleCancelExp = (uuid: string) => {
        setBusyAction(`cancel-${uuid}`);
        router.post(`/research/experiments/${uuid}/cancel`, {}, { preserveScroll: true, onFinish: () => setBusyAction(null) });
    };

    return (
        <>
            <Head title="Control Center" />
            <div className="min-h-screen overflow-x-hidden bg-slate-950 text-slate-100">
                <header className="border-b border-slate-800 bg-slate-950/95 px-4 sm:px-6 py-4 sticky top-0 z-20 backdrop-blur">
                    <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
                        <div>
                            <div className="text-xl font-bold tracking-wide">
                                CONFLUENCE <span className="text-cyan-400">AI</span>
                            </div>
                            <div className="text-xs text-slate-400">
                                Imagine. Plan. Build.
                            </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                            <span
                                className={`rounded-full border px-3 py-1 text-xs font-medium ${statusBadgeStyle(
                                    v18Status?.status_badge ?? 'DISCONNECTED'
                                )}`}
                            >
                                {v18Status?.status_badge ?? 'DISCONNECTED'}
                            </span>
                            <span className="rounded-full border border-rose-800 bg-rose-950 px-3 py-1 text-xs font-medium text-rose-300">
                                REAL ORDERS: PROHIBITED
                            </span>
                        </div>
                    </div>

                    <nav className="mx-auto mt-4 flex max-w-7xl flex-wrap gap-1 border-t border-slate-800/80 pt-3">
                        {TABS.map((tab) => (
                            <button
                                key={tab.key}
                                type="button"
                                onClick={() => setActiveTab(tab.key)}
                                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                                    activeTab === tab.key
                                        ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-700'
                                        : 'text-slate-400 hover:bg-slate-900 hover:text-slate-200 border border-transparent'
                                }`}
                            >
                                {tab.label}
                            </button>
                        ))}
                    </nav>
                </header>

                <main className="mx-auto max-w-7xl px-4 sm:px-6 py-6 sm:py-8">
                    {flash && (
                        <div
                            className={`mb-6 rounded-xl border px-4 py-3 text-sm ${
                                flash.type === 'success'
                                    ? 'border-emerald-700 bg-emerald-950/60 text-emerald-200'
                                    : flash.type === 'warning'
                                    ? 'border-amber-700 bg-amber-950/60 text-amber-200'
                                    : 'border-rose-700 bg-rose-950/60 text-rose-200'
                            }`}
                        >
                            {flash.message}
                        </div>
                    )}

                    {/* OVERVIEW TAB */}
                    {activeTab === 'overview' && (
                        <div className="space-y-8">
                            <div className="flex flex-wrap items-end justify-between gap-4">
                                <div>
                                    <p className="mb-2 text-xs font-semibold uppercase tracking-widest text-cyan-400">
                                        Autonomous Market Intelligence · Research Terminal
                                    </p>
                                    <h1 className="text-3xl font-bold">Control Center</h1>
                                    <p className="mt-2 max-w-2xl text-sm text-slate-400">
                                        Evidence-driven historical market research, reproducible simulation,
                                        and anti-overfitting validation. All displayed counts and metrics originate
                                        strictly from persisted MariaDB records and E: drive research artifacts.
                                    </p>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                    <button
                                        type="button"
                                        disabled={busyAction !== null}
                                        onClick={handleMt5Sync}
                                        className="rounded-lg border border-cyan-700 bg-cyan-950 px-4 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                                    >
                                        {busyAction === 'sync' ? 'Syncing MT5 (Read-Only)...' : 'Sync MT5 90d Data (Read-Only)'}
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setActiveTab('experiments')}
                                        className="rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-800"
                                    >
                                        New Backtest Experiment
                                    </button>
                                </div>
                            </div>

                            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                                {[
                                    ['Validated Datasets', `${overview.datasets_validated} / ${overview.datasets_total}`, 'XAUUSD & EURUSD Parquet'],
                                    ['Versioned Strategies', String(overview.strategies_total), 'Immutable evaluated versions'],
                                    ['Completed Backtests', String(overview.backtests_completed), `${overview.experiments_total} total experiments`],
                                    ['Research Memory & Audit', `${overview.memory_entries_total} / ${overview.audit_events_total}`, `${overview.agents_total} research agents`],
                                ].map(([label, value, sub]) => (
                                    <div key={label} className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                                        <p className="text-xs text-slate-400">{label}</p>
                                        <p className="mt-2 text-2xl font-bold text-slate-100">{value}</p>
                                        <p className="mt-1 text-xs text-slate-500">{sub}</p>
                                    </div>
                                ))}
                            </div>

                            <div className="grid gap-4 sm:grid-cols-3">
                                {[
                                    ['Operating mode (V1.8)', v18Status?.operating_mode ?? 'HISTORICAL_RESEARCH'],
                                    ['Real-money / Demo orders', v18Status?.demo_execution_currently_active ? 'Real PROHIBITED · Demo AUTHORIZED' : 'Real PROHIBITED · Demo DISABLED'],
                                    ['Storage & Runtime', systemHealth.storage_accessible && systemHealth.python_venv_available ? 'E: Drive + Python .venv Ready' : 'Check System Health'],
                                ].map(([label, value]) => (
                                    <div key={label} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
                                        <p className="text-xs text-slate-400">{label}</p>
                                        <p className="mt-1 text-base font-semibold text-cyan-300">{value}</p>
                                    </div>
                                ))}
                            </div>

                            <section className="rounded-xl border border-slate-800 bg-slate-900 p-6">
                                <h2 className="text-lg font-semibold">Latest Verified Backtest Runs</h2>
                                {backtestRuns.length === 0 ? (
                                    <p className="mt-3 text-sm text-slate-400">
                                        No backtest runs recorded yet. Open the Experiments tab to run a deterministic simulation.
                                    </p>
                                ) : (
                                    <div className="mt-4 overflow-x-auto">
                                        <table className="w-full text-left text-xs">
                                            <thead className="border-b border-slate-800 text-slate-400">
                                                <tr>
                                                    <th className="py-2 pr-4">Experiment</th>
                                                    <th className="py-2 pr-4">Instrument</th>
                                                    <th className="py-2 pr-4">Status</th>
                                                    <th className="py-2 pr-4">Trades</th>
                                                    <th className="py-2 pr-4">Net Profit</th>
                                                    <th className="py-2 pr-4">Max DD</th>
                                                    <th className="py-2 pr-4">Win Rate</th>
                                                    <th className="py-2 pr-4">OOS Net</th>
                                                    <th className="py-2">Charts</th>
                                                </tr>
                                            </thead>
                                            <tbody className="divide-y divide-slate-800/70">
                                                {backtestRuns.slice(0, 8).map((r) => (
                                                    <tr key={r.uuid} className="hover:bg-slate-800/40">
                                                        <td className="py-2.5 pr-4 font-medium text-slate-200">
                                                            {r.experiment_name ?? r.uuid.slice(0, 8)}
                                                            <div className="text-[11px] text-slate-500">
                                                                {r.strategy_name} v{r.strategy_version}
                                                            </div>
                                                        </td>
                                                        <td className="py-2.5 pr-4 text-slate-300">
                                                            {r.symbol} {r.timeframe}
                                                        </td>
                                                        <td className="py-2.5 pr-4">
                                                            <span className={`rounded-full border px-2 py-0.5 text-[11px] ${statusBadgeClass(r.status)}`}>
                                                                {r.status}
                                                            </span>
                                                        </td>
                                                        <td className="py-2.5 pr-4">{r.trade_count}</td>
                                                        <td className={`py-2.5 pr-4 font-mono ${Number(r.net_profit) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                                            {formatMoney(r.net_profit)}
                                                        </td>
                                                        <td className="py-2.5 pr-4 font-mono">{formatPct(r.max_drawdown_pct)}</td>
                                                        <td className="py-2.5 pr-4 font-mono">{formatPct(r.win_rate_pct)}</td>
                                                        <td className="py-2.5 pr-4 font-mono text-slate-300">
                                                            {formatMoney(r.out_of_sample_net_profit)}
                                                        </td>
                                                        <td className="py-2.5">
                                                            {r.status === 'completed' && (
                                                                <button
                                                                    type="button"
                                                                    onClick={() => handleInspectBacktest(r.uuid)}
                                                                    className="rounded border border-cyan-700 bg-cyan-950 px-2.5 py-1 text-[11px] text-cyan-200 hover:bg-cyan-900"
                                                                >
                                                                    Inspect
                                                                </button>
                                                            )}
                                                        </td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                )}
                            </section>
                        </div>
                    )}

                    {/* MT5 TRADING TERMINAL TAB (V1.8 + V1.7.3 Paper Archive) */}
                    {activeTab === 'paper' && (
                        <Mt5TradingTerminalView
                            v18={v18Status}
                            onRefresh={() => void refreshV18Status()}
                            lab={labState}
                            research={adaptiveOverview}
                        />
                    )}
                    {activeTab === 'positions' && <PositionsAndOrdersView v18={v18Status} />}
                    {activeTab === 'journal' && <TradeJournalAndPerformanceView v18={v18Status} />}
                    {activeTab === 'risk' && <RiskManagementV18View v18={v18Status} />}
                    {activeTab === 'settings' && (
                        <div className="space-y-6">
                            <div>
                                <h1 className="text-2xl font-bold">Settings &amp; Execution Governance</h1>
                                <p className="text-sm text-slate-400">
                                    Local-only V1.8 configuration, MQL5 bridge status, NVIDIA NIM secret-safe status, and startup controls (auto-startup disabled by default).
                                </p>
                            </div>
                            <V18ReadinessAndSettingsPanel v18={v18Status} systemHealth={systemHealth} />
                        </div>
                    )}
                    {activeTab === 'lab' && (
                        <div className="space-y-8">
                            <ExperimentationLab
                                datasets={datasets}
                                strategies={strategies}
                                experiments={experiments}
                                labState={labState}
                                onInspectBacktest={handleInspectBacktest}
                            />
                            <BackgroundResearchControlCenter
                                datasets={datasets}
                                labState={labState}
                            />
                        </div>
                    )}

                    {/* BACKGROUND RESEARCH CONTROL CENTER TAB (V1.4) */}
                    {activeTab === 'background' && (
                        <BackgroundResearchControlCenter
                            datasets={datasets}
                            labState={labState}
                        />
                    )}

                    {/* MARKET DATASETS TAB (V1.5 Historical Market Library) */}
                    {activeTab === 'datasets' && (
                        <MarketLibraryPanel
                            marketLibrary={marketLibrary}
                            busyAction={busyAction}
                            setBusyAction={setBusyAction}
                        />
                    )}

                    {/* STRATEGIES TAB */}
                    {activeTab === 'strategies' && (
                        <div className="grid gap-6 lg:grid-cols-3">
                            <section className="rounded-xl border border-slate-800 bg-slate-900 p-6">
                                <h2 className="text-lg font-semibold">Register Strategy Version</h2>
                                <p className="mt-1 text-xs text-slate-400">
                                    Evaluated versions are immutable. Submitting an existing strategy name automatically mints the next version.
                                </p>
                                <form onSubmit={handleCreateStrategy} className="mt-4 space-y-4">
                                    <div>
                                        <label className="block text-xs text-slate-400">Baseline Implementation</label>
                                        <select
                                            value={newStratName}
                                            onChange={(e) => setNewStratName(e.target.value as typeof newStratName)}
                                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                        >
                                            <option value="ma_crossover">ma_crossover (SMA Crossover)</option>
                                            <option value="rsi_signal">rsi_signal (Wilder RSI)</option>
                                            <option value="breakout">breakout (Donchian Channel)</option>
                                            <option value="buy_and_hold">buy_and_hold (Passive Benchmark)</option>
                                        </select>
                                    </div>
                                    <div>
                                        <label className="block text-xs text-slate-400">Description</label>
                                        <input
                                            type="text"
                                            value={newStratDesc}
                                            onChange={(e) => setNewStratDesc(e.target.value)}
                                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                        />
                                    </div>
                                    {newStratName === 'ma_crossover' && (
                                        <div className="grid grid-cols-2 gap-3">
                                            <div>
                                                <label className="block text-xs text-slate-400">Fast SMA</label>
                                                <input
                                                    type="number"
                                                    min={2}
                                                    value={paramFast}
                                                    onChange={(e) => setParamFast(e.target.value)}
                                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                                />
                                            </div>
                                            <div>
                                                <label className="block text-xs text-slate-400">Slow SMA</label>
                                                <input
                                                    type="number"
                                                    min={3}
                                                    value={paramSlow}
                                                    onChange={(e) => setParamSlow(e.target.value)}
                                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                                />
                                            </div>
                                        </div>
                                    )}
                                    <button
                                        type="submit"
                                        disabled={busyAction !== null}
                                        className="w-full rounded-lg border border-cyan-700 bg-cyan-950 px-4 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                                    >
                                        {busyAction === 'strategy' ? 'Saving Version...' : 'Create Strategy Version'}
                                    </button>
                                </form>
                            </section>

                            <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900 p-6">
                                <h2 className="text-lg font-semibold">Versioned Strategy Catalog</h2>
                                {strategies.length === 0 ? (
                                    <p className="mt-4 text-sm text-slate-400">No strategies registered yet.</p>
                                ) : (
                                    <div className="mt-4 space-y-3">
                                        {strategies.map((s) => (
                                            <div key={s.uuid} className="rounded-lg border border-slate-800 bg-slate-950 p-4">
                                                <div className="flex flex-wrap items-center justify-between gap-2">
                                                    <div className="font-semibold text-slate-100">
                                                        {s.name}{' '}
                                                        <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-cyan-300">
                                                            v{s.version}
                                                        </span>
                                                    </div>
                                                    <div className="flex items-center gap-2">
                                                        <span className="text-xs text-slate-500">
                                                            {s.experiments_count} experiment(s)
                                                        </span>
                                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] ${statusBadgeClass(s.status)}`}>
                                                            {s.status}
                                                        </span>
                                                    </div>
                                                </div>
                                                {s.description && (
                                                    <p className="mt-1 text-xs text-slate-400">{s.description}</p>
                                                )}
                                                <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-300">
                                                    {JSON.stringify(s.parameters)}
                                                </pre>
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </section>
                        </div>
                    )}

                    {/* EXPERIMENTS TAB */}
                    {activeTab === 'experiments' && (
                        <div className="grid gap-6 lg:grid-cols-3">
                            <section className="rounded-xl border border-slate-800 bg-slate-900 p-6">
                                <h2 className="text-lg font-semibold">Launch Reproducible Experiment</h2>
                                <p className="mt-1 text-xs text-slate-400">
                                    Executes deterministic next-bar-open simulation with chronological In-Sample / Out-of-Sample checks.
                                </p>
                                {validDatasets.length === 0 || activeStrategies.length === 0 ? (
                                    <p className="mt-4 rounded-lg border border-amber-800 bg-amber-950/40 p-3 text-xs text-amber-200">
                                        Register at least one validated Market Dataset and one Strategy first.
                                    </p>
                                ) : (
                                    <form onSubmit={handleRunExperiment} className="mt-4 space-y-3">
                                        <div>
                                            <label className="block text-xs text-slate-400">Experiment Name</label>
                                            <input
                                                type="text"
                                                required
                                                value={expName}
                                                onChange={(e) => setExpName(e.target.value)}
                                                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                            />
                                        </div>
                                        <div>
                                            <label className="block text-xs text-slate-400">Market Dataset</label>
                                            <select
                                                value={selectedDataset || validDatasets[0]?.uuid}
                                                onChange={(e) => setSelectedDataset(e.target.value)}
                                                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                            >
                                                {validDatasets.map((d) => (
                                                    <option key={d.uuid} value={d.uuid}>
                                                        {d.symbol} {d.timeframe} ({d.bar_count} bars)
                                                    </option>
                                                ))}
                                            </select>
                                        </div>
                                        <div>
                                            <label className="block text-xs text-slate-400">Strategy Version</label>
                                            <select
                                                value={selectedStrategy || activeStrategies[0]?.uuid}
                                                onChange={(e) => setSelectedStrategy(e.target.value)}
                                                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                                            >
                                                {activeStrategies.map((s) => (
                                                    <option key={s.uuid} value={s.uuid}>
                                                        {s.name} v{s.version}
                                                    </option>
                                                ))}
                                            </select>
                                        </div>
                                        <div className="grid grid-cols-3 gap-2">
                                            <div>
                                                <label className="block text-xs text-slate-400">Equity ($)</label>
                                                <input
                                                    type="number"
                                                    value={initialEquity}
                                                    onChange={(e) => setInitialEquity(e.target.value)}
                                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm"
                                                />
                                            </div>
                                            <div>
                                                <label className="block text-xs text-slate-400">Lots</label>
                                                <input
                                                    type="number"
                                                    step="0.01"
                                                    value={fixedLots}
                                                    onChange={(e) => setFixedLots(e.target.value)}
                                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm"
                                                />
                                            </div>
                                            <div>
                                                <label className="block text-xs text-slate-400">Seed</label>
                                                <input
                                                    type="number"
                                                    value={randomSeed}
                                                    onChange={(e) => setRandomSeed(e.target.value)}
                                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm"
                                                />
                                            </div>
                                        </div>
                                        <button
                                            type="submit"
                                            disabled={busyAction !== null}
                                            className="w-full rounded-lg border border-cyan-700 bg-cyan-950 px-4 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                                        >
                                            {busyAction === 'experiment' ? 'Running Deterministic Backtest...' : 'Create & Run Backtest'}
                                        </button>
                                    </form>
                                )}
                            </section>

                            <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900 p-6">
                                <h2 className="text-lg font-semibold">Experiment Ledger</h2>
                                {experiments.length === 0 ? (
                                    <p className="mt-4 text-sm text-slate-400">No experiments recorded yet.</p>
                                ) : (
                                    <div className="mt-4 space-y-3">
                                        {experiments.map((exp) => (
                                            <div key={exp.uuid} className="rounded-lg border border-slate-800 bg-slate-950 p-4">
                                                <div className="flex flex-wrap items-center justify-between gap-2">
                                                    <div>
                                                        <div className="font-semibold text-slate-100">{exp.name}</div>
                                                        <div className="text-xs text-slate-400">
                                                            {exp.strategy ? `${exp.strategy.name} v${exp.strategy.version}` : '—'} ·{' '}
                                                            {exp.dataset ? `${exp.dataset.symbol} ${exp.dataset.timeframe}` : '—'} · seed={exp.random_seed ?? 'none'}
                                                        </div>
                                                    </div>
                                                    <div className="flex items-center gap-2">
                                                        {exp.degraded && (
                                                            <span
                                                                title={exp.degraded_reason ?? 'Degraded via fallback'}
                                                                className="rounded-full border border-amber-700 bg-amber-950 px-2 py-0.5 text-[10px] font-semibold uppercase text-amber-200"
                                                            >
                                                                degraded
                                                            </span>
                                                        )}
                                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] ${statusBadgeClass(exp.status)}`}>
                                                            {exp.status}
                                                        </span>
                                                        {exp.status === 'pending' && (
                                                            <>
                                                                <button
                                                                    type="button"
                                                                    disabled={busyAction !== null}
                                                                    onClick={() => handleRunPending(exp.uuid)}
                                                                    className="rounded border border-cyan-700 bg-cyan-950 px-2.5 py-1 text-[11px] text-cyan-200 hover:bg-cyan-900"
                                                                >
                                                                    Run
                                                                </button>
                                                                <button
                                                                    type="button"
                                                                    disabled={busyAction !== null}
                                                                    onClick={() => handleCancelExp(exp.uuid)}
                                                                    className="rounded border border-amber-700 bg-amber-950 px-2.5 py-1 text-[11px] text-amber-200 hover:bg-amber-900"
                                                                >
                                                                    Cancel
                                                                </button>
                                                            </>
                                                        )}
                                                    </div>
                                                </div>
                                                {exp.latest_run && (
                                                    <div className="mt-3 grid grid-cols-2 gap-2 border-t border-slate-800 pt-3 text-xs sm:grid-cols-5">
                                                        <div>
                                                            <span className="text-slate-500">Net Profit</span>
                                                            <div className="font-mono font-semibold">{formatMoney(exp.latest_run.net_profit)}</div>
                                                        </div>
                                                        <div>
                                                            <span className="text-slate-500">Max DD</span>
                                                            <div className="font-mono">{formatPct(exp.latest_run.max_drawdown_pct)}</div>
                                                        </div>
                                                        <div>
                                                            <span className="text-slate-500">Trades</span>
                                                            <div className="font-mono">{exp.latest_run.trade_count}</div>
                                                        </div>
                                                        <div>
                                                            <span className="text-slate-500">OOS Net</span>
                                                            <div className="font-mono">{formatMoney(exp.latest_run.out_of_sample_net_profit)}</div>
                                                        </div>
                                                        <div>
                                                            <span className="text-slate-500">Anti-Leak</span>
                                                            <div className="font-mono">
                                                                {exp.latest_run.anti_leakage_passed === true
                                                                    ? 'PASS'
                                                                    : exp.latest_run.anti_leakage_passed === false
                                                                    ? 'FAIL'
                                                                    : 'N/A'}
                                                            </div>
                                                        </div>
                                                    </div>
                                                )}
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </section>
                        </div>
                    )}

                    {/* BACKTEST RESULTS TAB */}
                    {activeTab === 'backtests' && (
                        <div className="space-y-4">
                            <div>
                                <h1 className="text-2xl font-bold">Backtest Results &amp; Visual Verification</h1>
                                <p className="text-sm text-slate-400">
                                    Full historical simulation outcomes including unsuccessful runs (no cherry-picking). Click any completed run to inspect its equity curve, drawdown, trade markers, and OOS comparison.
                                </p>
                            </div>
                            {inspectLoadingUuid && (
                                <div className="rounded-lg border border-cyan-800 bg-cyan-950/40 px-4 py-2.5 text-xs text-cyan-200">
                                    Loading persisted backtest artifacts from E:\CONFLUENCE-DATA...
                                </div>
                            )}
                            {inspectError && (
                                <div className="rounded-lg border border-rose-700 bg-rose-950/60 px-4 py-2.5 text-xs text-rose-200">
                                    Unable to load backtest visualization artifacts: {inspectError}
                                </div>
                            )}
                            {inspectedRun && (
                                <BacktestVisualizerPanel
                                    detail={inspectedRun}
                                    onClose={() => setInspectedRun(null)}
                                />
                            )}
                            {backtestRuns.length === 0 ? (
                                <div className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">
                                    No backtest runs stored yet.
                                </div>
                            ) : (
                                <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900">
                                    <table className="w-full text-left text-xs">
                                        <thead className="border-b border-slate-800 text-slate-400">
                                            <tr>
                                                <th className="p-3">Strategy / Instrument</th>
                                                <th className="p-3">Status</th>
                                                <th className="p-3">Equity</th>
                                                <th className="p-3">Net Profit</th>
                                                <th className="p-3">Trades / Win%</th>
                                                <th className="p-3">PF / MaxDD</th>
                                                <th className="p-3">In-Sample vs OOS</th>
                                                <th className="p-3">OOS B&amp;H</th>
                                                <th className="p-3">Visualize</th>
                                            </tr>
                                        </thead>
                                        <tbody className="divide-y divide-slate-800/70">
                                            {backtestRuns.map((r) => (
                                                <tr key={r.uuid} className="hover:bg-slate-800/40">
                                                    <td className="p-3">
                                                        <div className="font-semibold text-slate-100">
                                                            {r.strategy_name} v{r.strategy_version}
                                                        </div>
                                                        <div className="text-slate-400">
                                                            {r.symbol} {r.timeframe} · eng {r.engine_version ?? '—'}
                                                        </div>
                                                        {r.risk_halted && (
                                                            <span className="mt-1 inline-block rounded bg-amber-950 px-1.5 py-0.5 text-[10px] text-amber-300 border border-amber-800">
                                                                RISK HALT TRIGGERED
                                                            </span>
                                                        )}
                                                    </td>
                                                    <td className="p-3">
                                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] ${statusBadgeClass(r.status)}`}>
                                                            {r.status}
                                                        </span>
                                                    </td>
                                                    <td className="p-3 font-mono">
                                                        {r.initial_equity ? `$${Number(r.initial_equity).toFixed(0)} → $${Number(r.final_equity).toFixed(2)}` : 'N/A'}
                                                    </td>
                                                    <td className={`p-3 font-mono font-semibold ${Number(r.net_profit) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                                        {formatMoney(r.net_profit)}
                                                    </td>
                                                    <td className="p-3 font-mono">
                                                        {r.trade_count} / {formatPct(r.win_rate_pct)}
                                                    </td>
                                                    <td className="p-3 font-mono">
                                                        {r.profit_factor !== null ? Number(r.profit_factor).toFixed(3) : 'N/A'} / {formatPct(r.max_drawdown_pct)}
                                                    </td>
                                                    <td className="p-3 font-mono">
                                                        <div>IS: {formatMoney(r.in_sample_net_profit)}</div>
                                                        <div>OOS: {formatMoney(r.out_of_sample_net_profit)}</div>
                                                    </td>
                                                    <td className="p-3 font-mono text-slate-300">
                                                        {formatMoney(r.benchmark_oos_net_profit)}
                                                    </td>
                                                    <td className="p-3">
                                                        {r.status === 'completed' || r.status === 'failed' ? (
                                                            <button
                                                                type="button"
                                                                disabled={inspectLoadingUuid === r.uuid}
                                                                onClick={() => handleInspectBacktest(r.uuid)}
                                                                className={`rounded border px-2.5 py-1 text-[11px] font-medium disabled:opacity-50 ${
                                                                    r.status === 'failed'
                                                                        ? 'border-rose-700 bg-rose-950 text-rose-200 hover:bg-rose-900'
                                                                        : 'border-cyan-700 bg-cyan-950 text-cyan-200 hover:bg-cyan-900'
                                                                }`}
                                                            >
                                                                {inspectLoadingUuid === r.uuid
                                                                    ? 'Loading...'
                                                                    : r.status === 'failed'
                                                                    ? 'Diagnostics'
                                                                    : 'Charts'}
                                                            </button>
                                                        ) : (
                                                            <span className="text-slate-500">—</span>
                                                        )}
                                                    </td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </div>
                            )}
                        </div>
                    )}

                    {/* RESEARCH AGENTS & HONEST AI ACTIVITY TIMELINE TAB */}
                    {activeTab === 'agents' && (
                        <div className="space-y-6">
                            <div>
                                <h1 className="text-2xl font-bold">AI Research Team &amp; Activity Timeline</h1>
                                <p className="text-sm text-slate-400">
                                    Five-agent research workforce strictly separated from deterministic order execution. All statuses below reflect actual backend state — no simulated timers.
                                </p>
                            </div>
                            <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 text-xs">
                                <h2 className="text-sm font-semibold text-slate-100">Live Subsystem Activity (Backend-Derived)</h2>
                                <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                                        <div className="text-slate-400">Engine A (Live / Execution)</div>
                                        <div className="mt-1 font-mono text-cyan-300">
                                            {String(v18Status?.dual_engine_health?.engine_a?.status ?? 'waiting_for_authorization')}
                                        </div>
                                        <div className="mt-1 text-[11px] text-slate-500">
                                            Heartbeat: {formatDate(String(v18Status?.dual_engine_health?.engine_a?.last_heartbeat_utc ?? ''))}
                                        </div>
                                    </div>
                                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                                        <div className="text-slate-400">Engine B (Background Worker)</div>
                                        <div className="mt-1 font-mono text-slate-200">
                                            {labState.worker.state.enabled ? labState.worker.state.status : 'Paused / Disabled by operator'}
                                        </div>
                                        <div className="mt-1 text-[11px] text-slate-500">
                                            Stage: {labState.worker.state.current_stage ?? 'idle'}
                                        </div>
                                    </div>
                                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                                        <div className="text-slate-400">Market Feed / Clock</div>
                                        <div className="mt-1 font-mono text-amber-300">
                                            {v18Status?.clock_integrity?.gate_passed ? 'Verified & Connected' : 'Feed Quarantined / Disconnected'}
                                        </div>
                                        <div className="mt-1 text-[11px] text-slate-500">
                                            Quarantined samples: {v18Status?.clock_integrity?.quarantined_samples_count ?? 0}
                                        </div>
                                    </div>
                                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                                        <div className="text-slate-400">Daily NVIDIA Budget</div>
                                        <div className="mt-1 font-mono text-slate-200">
                                            {labState.today_api_usage.requests} req · {labState.today_api_usage.tokens} tok
                                        </div>
                                        <div className="mt-1 text-[11px] text-slate-500">
                                            Broker access by LLMs: PROHIBITED
                                        </div>
                                    </div>
                                </div>
                            </section>
                            {agents.length === 0 ? (
                                <div className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">
                                    No research agents registered yet.
                                </div>
                            ) : (
                                <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                                    {agents.map((a) => (
                                        <div key={a.uuid} className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                                            <div className="flex items-center justify-between gap-2">
                                                <h3 className="font-semibold text-slate-100">{a.name}</h3>
                                                <span className={`rounded-full border px-2 py-0.5 text-[11px] ${statusBadgeClass(a.status)}`}>
                                                    {a.status}
                                                </span>
                                            </div>
                                            <p className="mt-1 text-xs uppercase tracking-wider text-cyan-400">
                                                {a.role.replace(/_/g, ' ')}
                                            </p>
                                            <div className="mt-4 space-y-1 text-xs text-slate-400">
                                                <div>Provider: <span className="text-slate-200">{a.provider ?? 'local_deterministic'}</span></div>
                                                <div>Model: <span className="text-slate-200">{a.model ?? 'deterministic-v1'}</span></div>
                                                <div>Last active: <span className="text-slate-300">{formatDate(a.last_active_at)}</span></div>
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    )}

                    {/* RESEARCH MEMORY TAB */}
                    {activeTab === 'memory' && (
                        <div className="space-y-4">
                            <div>
                                <h1 className="text-2xl font-bold">Persistent Research Memory</h1>
                                <p className="text-sm text-slate-400">
                                    Evidence ledger stored on E:\CONFLUENCE-DATA\research_memory. Every entry explicitly distinguishes historical facts, AI hypotheses, backtest results, and reviewer findings.
                                </p>
                            </div>
                            {researchMemory.length === 0 ? (
                                <div className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">
                                    No persistent research memory records stored yet. Run the AI research workflow to record hypotheses and reviewer findings.
                                </div>
                            ) : (
                                <div className="space-y-3">
                                    {researchMemory.map((m, idx) => (
                                        <div key={m.entry_id ?? idx} className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <div className="flex flex-wrap items-center gap-2">
                                                    <span className="rounded border border-cyan-800 bg-cyan-950 px-2 py-0.5 text-[11px] text-cyan-300">
                                                        {m.epistemic_label ?? 'hypothesis'}
                                                    </span>
                                                    <span
                                                        className={`rounded border px-2 py-0.5 text-[10px] font-mono ${
                                                            m.execution_outcome === 'no_usable_output'
                                                                ? 'border-rose-700 bg-rose-950 text-rose-200'
                                                                : m.used_fallback || m.execution_outcome === 'deterministic_fallback'
                                                                ? 'border-amber-700 bg-amber-950 text-amber-200'
                                                                : m.execution_outcome === 'real_nvidia' || m.provider_mode === 'nvidia_nim'
                                                                ? 'border-emerald-700 bg-emerald-950 text-emerald-200'
                                                                : 'border-slate-700 bg-slate-950 text-slate-300'
                                                        }`}
                                                    >
                                                        {m.execution_outcome === 'no_usable_output'
                                                            ? 'NO USABLE OUTPUT'
                                                            : m.used_fallback || m.execution_outcome === 'deterministic_fallback'
                                                            ? 'FALLBACK → LOCAL'
                                                            : m.execution_outcome === 'real_nvidia' || m.provider_mode === 'nvidia_nim'
                                                            ? `REAL NVIDIA (${m.model_used ?? 'nim'})`
                                                            : (m.provider_mode ?? 'local_deterministic')}
                                                    </span>
                                                    {m.finish_reason === 'length' && (
                                                        <span className="rounded border border-rose-800 bg-rose-950/70 px-1.5 py-0.5 text-[10px] font-mono text-rose-200">
                                                            TRUNCATED
                                                        </span>
                                                    )}
                                                    {m.degraded && (
                                                        <span className="rounded border border-amber-800 bg-amber-950/60 px-1.5 py-0.5 text-[10px] font-mono text-amber-300">
                                                            DEGRADED CYCLE
                                                        </span>
                                                    )}
                                                    <span
                                                        className={`rounded border px-1.5 py-0.5 text-[10px] font-mono ${
                                                            m.evidence_classification === 'holdout_direct' || m.evidence_classification === 'holdout_derived' || m.derived_from_holdout || m.is_holdout_result
                                                                ? 'border-purple-700 bg-purple-950/70 text-purple-200'
                                                                : m.evidence_classification === 'in_sample_safe'
                                                                ? 'border-emerald-800 bg-emerald-950/60 text-emerald-300'
                                                                : 'border-slate-700 bg-slate-950 text-slate-400'
                                                        }`}
                                                    >
                                                        {m.evidence_classification ?? 'quarantined_legacy'}
                                                    </span>
                                                    {m.evidence_validation_status && m.evidence_validation_status !== 'not_applicable' && (
                                                        <span
                                                            className={`rounded border px-1.5 py-0.5 text-[10px] font-mono ${
                                                                m.evidence_validation_status === 'contradiction_rejected'
                                                                    ? 'border-rose-700 bg-rose-950 text-rose-200'
                                                                    : m.evidence_validation_status === 'flagged'
                                                                    ? 'border-amber-700 bg-amber-950 text-amber-200'
                                                                    : 'border-emerald-800 bg-emerald-950/60 text-emerald-300'
                                                            }`}
                                                        >
                                                            {m.evidence_validation_status === 'contradiction_rejected'
                                                                ? `EVIDENCE CONTRADICTION (${m.evidence_contradiction_count ?? 1})`
                                                                : `EVIDENCE ${m.evidence_validation_status.toUpperCase()}`}
                                                        </span>
                                                    )}
                                                    <span className="text-xs font-semibold text-slate-200">{m.agent ?? 'system'}</span>
                                                    <span className="text-xs text-slate-500">
                                                        · {m.category ?? 'note'}
                                                        {m.evaluation_stage && m.evaluation_stage !== 'legacy_unclassified'
                                                            ? ` (${m.evaluation_stage})`
                                                            : ''}
                                                    </span>
                                                </div>
                                                <span className="text-xs text-slate-500">
                                                    {m.latency_ms ? `${m.latency_ms}ms · ` : ''}
                                                    {m.reserved_tokens ? `res ${m.reserved_tokens} · ` : ''}
                                                    {m.tokens_used ? `${m.tokens_used} tok · ` : ''}
                                                    {formatDate(m.timestamp_utc)}
                                                </span>
                                            </div>
                                            <p className="mt-2 text-sm text-slate-200">{m.summary}</p>
                                            {m.fallback_reason && (
                                                <p className="mt-1 text-xs text-amber-300">
                                                    {m.fallback_category ? `[${m.fallback_category}] ` : ''}
                                                    {m.fallback_reason}
                                                </p>
                                            )}
                                            {m.confidence !== null && m.confidence !== undefined && (
                                                <p className="mt-1 text-xs text-slate-400">
                                                    Heuristic score (uncalibrated): {(m.confidence * 100).toFixed(0)}% — not a calibrated probability or guarantee of future returns
                                                </p>
                                            )}
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    )}

                    {/* ADAPTIVE RESEARCH SUB-SECTION INSIDE MEMORY */}
                    {activeTab === 'memory' && (
                        <div className="mt-8">
                            <AdaptiveResearchCenter initialState={adaptiveOverview} />
                        </div>
                    )}
                    {activeTab === 'backtests' && (
                        <div className="mt-8">
                            <MarketLibraryPanel
                                marketLibrary={marketLibrary}
                                busyAction={busyAction}
                                setBusyAction={setBusyAction}
                            />
                        </div>
                    )}

                    {/* ADAPTIVE RESEARCH TAB (V1.6) */}
                    {activeTab === 'adaptive' && (
                        <AdaptiveResearchCenter initialState={adaptiveOverview} />
                    )}

                    {/* AUDIT ACTIVITY TAB */}
                    {activeTab === 'audit' && (
                        <div className="space-y-4">
                            <div>
                                <h1 className="text-2xl font-bold">Audit Activity</h1>
                                <p className="text-sm text-slate-400">
                                    Chronological immutable event log across datasets, strategies, experiments, backtests, and research agents.
                                </p>
                            </div>
                            {auditEvents.length === 0 ? (
                                <div className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">
                                    No audit events recorded yet.
                                </div>
                            ) : (
                                <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900">
                                    <table className="w-full text-left text-xs">
                                        <thead className="border-b border-slate-800 text-slate-400">
                                            <tr>
                                                <th className="p-3">Time (UTC)</th>
                                                <th className="p-3">Event</th>
                                                <th className="p-3">Severity</th>
                                                <th className="p-3">Subject</th>
                                                <th className="p-3">Context</th>
                                            </tr>
                                        </thead>
                                        <tbody className="divide-y divide-slate-800/70">
                                            {auditEvents.map((ev) => (
                                                <tr key={ev.uuid} className="hover:bg-slate-800/40">
                                                    <td className="p-3 whitespace-nowrap text-slate-400">{formatDate(ev.occurred_at)}</td>
                                                    <td className="p-3 font-mono text-cyan-300">{ev.event_type}</td>
                                                    <td className="p-3">
                                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] ${statusBadgeClass(ev.severity === 'info' ? 'active' : ev.severity)}`}>
                                                            {ev.severity}
                                                        </span>
                                                    </td>
                                                    <td className="p-3 text-slate-300">
                                                        {ev.subject_type ?? '—'} {ev.subject_identifier ? `(${ev.subject_identifier.slice(0, 8)})` : ''}
                                                    </td>
                                                    <td className="p-3 font-mono text-[11px] text-slate-400 max-w-md truncate">
                                                        {JSON.stringify(ev.context)}
                                                    </td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </div>
                            )}
                        </div>
                    )}

                    {/* SYSTEM HEALTH TAB */}
                    {activeTab === 'health' && (
                        <div className="space-y-4">
                            <div>
                                <h1 className="text-2xl font-bold">System Health &amp; Safety Invariants</h1>
                                <p className="text-sm text-slate-400">
                                    Live runtime verification without exposing credentials or secrets. Checked: {formatDate(systemHealth.checked_at_utc)}
                                </p>
                            </div>
                            <div className="grid gap-4 md:grid-cols-2">
                                {[
                                    ['Research-Only Invariant (V1)', systemHealth.research_only ? 'ENFORCED (Simulation Only)' : 'VIOLATION', systemHealth.research_only],
                                    ['Broker Live Order Execution', systemHealth.live_trading_enabled ? 'ENABLED' : 'DISABLED', !systemHealth.live_trading_enabled],
                                    [`Database (${systemHealth.database_driver})`, systemHealth.database_connected ? 'Connected' : 'Disconnected', systemHealth.database_connected],
                                    [`Research Data Storage (${systemHealth.data_root})`, systemHealth.storage_accessible ? 'Accessible & Writable' : 'Unavailable', systemHealth.storage_accessible],
                                    ['Python Project Virtualenv (.venv)', systemHealth.python_venv_available ? 'Ready' : 'Not Detected', systemHealth.python_venv_available],
                                    ['NVIDIA NIM Optional Provider', systemHealth.nvidia_nim_enabled ? (systemHealth.nvidia_nim_key_configured ? 'Enabled (Env Key Present)' : 'Enabled (No Key — Local Fallback)') : 'Disabled (Deterministic Local Mode)', true],
                                ].map(([title, status, ok]) => (
                                    <div key={String(title)} className="rounded-xl border border-slate-800 bg-slate-900 p-5 flex items-center justify-between gap-4">
                                        <div>
                                            <div className="text-sm font-semibold text-slate-100">{title}</div>
                                            <div className="mt-1 text-xs text-slate-400">{status}</div>
                                        </div>
                                        <span className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${ok ? 'border-emerald-700 bg-emerald-950 text-emerald-300' : 'border-rose-700 bg-rose-950 text-rose-300'}`}>
                                            {ok ? 'OK' : 'CHECK'}
                                        </span>
                                    </div>
                                ))}
                            </div>
                            <V18ReadinessAndSettingsPanel v18={v18Status} systemHealth={systemHealth} />
                        </div>
                    )}

                    <footer className="mt-12 border-t border-slate-800 pt-6 text-xs text-slate-500 flex flex-wrap justify-between gap-2">
                        <span>
                            CONFLUENCE AI V1.8 — Local Adaptive Trading Research Laboratory. Real-money execution is permanently prohibited.
                        </span>
                        <span>
                            Historical backtests and demo tests do not guarantee future market returns.
                        </span>
                    </footer>
                </main>
            </div>
        </>
    );
}
