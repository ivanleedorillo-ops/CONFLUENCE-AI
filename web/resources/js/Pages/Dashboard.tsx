import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { Head, usePage } from '@inertiajs/react';
import { AppShell, ALL_NAV_ITEMS } from '../design-system/AppShell';
import { SkeletonBlock } from '../design-system/primitives';
import {
    useV19LiveStatus,
    type DashboardProps,
    type FlashMessage,
    type ThemeMode,
    type WorkspaceKey,
} from '../design-system/types';
import OverviewWorkspace from '../workspaces/OverviewWorkspace';

// Lazy-loaded workspaces keep initial bundle lean and responsive on 16 GB local PCs (Phase 18)
const TradingTerminalWorkspace = lazy(() => import('../workspaces/TradingTerminalWorkspace'));
const PositionsOrdersWorkspace = lazy(() => import('../workspaces/PositionsOrdersWorkspace'));
const TradeJournalWorkspace = lazy(() => import('../workspaces/TradeJournalWorkspace'));
const AiResearchTeamWorkspace = lazy(() => import('../workspaces/AiResearchTeamWorkspace'));
const AdaptiveLearningWorkspace = lazy(() => import('../workspaces/AdaptiveLearningWorkspace'));
const ExperimentationLabWorkspace = lazy(() => import('../workspaces/ExperimentationLabWorkspace'));
const HistoricalBacktestingWorkspace = lazy(() => import('../workspaces/HistoricalBacktestingWorkspace'));
const StrategyRegistryWorkspace = lazy(() => import('../workspaces/StrategyRegistryWorkspace'));
const MarketDataLibraryWorkspace = lazy(() => import('../workspaces/MarketDataLibraryWorkspace'));
const RiskSafetyWorkspace = lazy(() => import('../workspaces/RiskSafetyWorkspace'));
const SystemHealthWorkspace = lazy(() => import('../workspaces/SystemHealthWorkspace'));
const AuditLogsWorkspace = lazy(() => import('../workspaces/AuditLogsWorkspace'));
const SettingsWorkspace = lazy(() => import('../workspaces/SettingsWorkspace'));

const VALID_KEYS = new Set<WorkspaceKey>(ALL_NAV_ITEMS.map((i) => i.key));

function readWorkspaceFromHash(): WorkspaceKey {
    try {
        const raw = window.location.hash.replace(/^#/, '').trim() as WorkspaceKey;
        if (VALID_KEYS.has(raw)) return raw;
    } catch {
        // ignore SSR / restricted window
    }
    return 'overview';
}

function getCsrfToken(): string {
    const cookie = document.cookie
        .split('; ')
        .find((row) => row.startsWith('XSRF-TOKEN='));
    return cookie ? decodeURIComponent(cookie.split('=')[1]) : '';
}

export default function Dashboard(props: DashboardProps) {
    const page = usePage<{ flash?: FlashMessage | null }>();
    const flash = page.props.flash ?? null;

    const [activePage, setActivePage] = useState<WorkspaceKey>(() => readWorkspaceFromHash());
    const [theme, setThemeState] = useState<ThemeMode>(() => {
        try {
            const saved = localStorage.getItem('confluence_theme');
            return saved === 'dark' || saved === 'light' ? saved : 'light';
        } catch {
            return 'light';
        }
    });
    const [controlBusy, setControlBusy] = useState(false);
    const [controlNotice, setControlNotice] = useState<{ tone: 'success' | 'warning' | 'error'; message: string } | null>(null);

    const { status: v19, refresh: refreshV19, lastFetchedUtc, latencyMs } = useV19LiveStatus(4500);

    const applyTheme = useCallback((next: ThemeMode) => {
        setThemeState(next);
        try {
            localStorage.setItem('confluence_theme', next);
            document.documentElement.dataset.theme = next;
            const meta = document.querySelector('meta[name="theme-color"]');
            if (meta) meta.setAttribute('content', next === 'dark' ? '#141f1a' : '#faf9f3');
        } catch {
            // ignore
        }
    }, []);

    useEffect(() => {
        const onHash = () => setActivePage(readWorkspaceFromHash());
        window.addEventListener('hashchange', onHash);
        return () => window.removeEventListener('hashchange', onHash);
    }, []);

    const navigateTo = useCallback((next: WorkspaceKey) => {
        setActivePage(next);
        try {
            if (window.location.hash !== `#${next}`) {
                window.history.replaceState(null, '', `#${next}`);
            }
            window.scrollTo({ top: 0, behavior: 'auto' });
        } catch {
            // ignore
        }
    }, []);

    const handleSessionControl = useCallback(
        async (action: string, extra: Record<string, unknown> = {}) => {
            setControlBusy(true);
            setControlNotice(null);
            try {
                const res = await fetch('/research/v18/session/control', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Accept: 'application/json',
                        'X-XSRF-TOKEN': getCsrfToken(),
                    },
                    body: JSON.stringify({ action, ...extra }),
                });
                const body = (await res.json()) as { ok?: boolean; message?: string; operating_mode?: string };
                if (!res.ok || body.ok === false) {
                    setControlNotice({
                        tone: res.status === 403 ? 'error' : 'warning',
                        message: body.message ?? `Action [${action}] blocked (HTTP ${res.status}).`,
                    });
                } else {
                    setControlNotice({
                        tone: 'success',
                        message: body.message ?? `Session action [${action}] applied (${body.operating_mode ?? 'non-executing'}).`,
                    });
                }
                await refreshV19();
            } catch (err) {
                setControlNotice({
                    tone: 'error',
                    message: err instanceof Error ? err.message : 'Unable to reach session control API.',
                });
            } finally {
                setControlBusy(false);
            }
        },
        [refreshV19]
    );

    const handleEmergencyStop = useCallback(async () => {
        await handleSessionControl('emergency_stop', { reason: 'operator_v19_emergency_stop' });
    }, [handleSessionControl]);

    const activeLabel = ALL_NAV_ITEMS.find((i) => i.key === activePage)?.label ?? 'Overview';

    return (
        <>
            <Head title={`${activeLabel} — Unified Intelligence Workspace`} />
            <AppShell
                activePage={activePage}
                onNavigate={navigateTo}
                theme={theme}
                onToggleTheme={() => applyTheme(theme === 'light' ? 'dark' : 'light')}
                v19={v19}
                props={props}
                onEmergencyStop={handleEmergencyStop}
                emergencyBusy={controlBusy}
            >
                {flash && (
                    <div
                        className="mb-5 rounded-xl border px-4 py-3 text-xs font-semibold"
                        style={{
                            background:
                                flash.type === 'success'
                                    ? 'var(--success-bg)'
                                    : flash.type === 'error'
                                    ? 'var(--error-bg)'
                                    : 'var(--warning-bg)',
                            borderColor:
                                flash.type === 'success'
                                    ? 'var(--success-border)'
                                    : flash.type === 'error'
                                    ? 'var(--error-border)'
                                    : 'var(--warning-border)',
                            color:
                                flash.type === 'success'
                                    ? 'var(--success)'
                                    : flash.type === 'error'
                                    ? 'var(--error)'
                                    : 'var(--warning)',
                        }}
                        role="status"
                    >
                        {flash.message}
                    </div>
                )}

                <Suspense fallback={<SkeletonBlock rows={6} />}>
                    {activePage === 'overview' && (
                        <OverviewWorkspace
                            props={props}
                            v19={v19}
                            onNavigate={navigateTo}
                            lastFetchedUtc={lastFetchedUtc}
                        />
                    )}
                    {activePage === 'terminal' && (
                        <TradingTerminalWorkspace
                            v19={v19}
                            labState={props.labState}
                            adaptiveOverview={props.adaptiveOverview}
                            onRefresh={() => void refreshV19()}
                            onNavigate={navigateTo}
                            onSessionControl={handleSessionControl}
                            controlBusy={controlBusy}
                            controlNotice={controlNotice}
                            onTriggerEmergencyStop={handleEmergencyStop}
                        />
                    )}
                    {activePage === 'positions' && <PositionsOrdersWorkspace v19={v19} />}
                    {activePage === 'journal' && (
                        <TradeJournalWorkspace
                            v19={v19}
                            completedBacktestsCount={props.overview.backtests_completed}
                            onNavigate={navigateTo}
                        />
                    )}
                    {activePage === 'agents' && (
                        <AiResearchTeamWorkspace props={props} v19={v19} onNavigate={navigateTo} />
                    )}
                    {activePage === 'memory' && <AdaptiveLearningWorkspace props={props} v19={v19} />}
                    {activePage === 'lab' && (
                        <ExperimentationLabWorkspace
                            props={props}
                            v19={v19}
                            onNavigate={(p) => navigateTo(p)}
                        />
                    )}
                    {activePage === 'backtests' && <HistoricalBacktestingWorkspace props={props} />}
                    {activePage === 'strategies' && <StrategyRegistryWorkspace props={props} v19={v19} />}
                    {activePage === 'datasets' && <MarketDataLibraryWorkspace props={props} />}
                    {activePage === 'risk' && (
                        <RiskSafetyWorkspace v19={v19} onTriggerEmergencyStop={handleEmergencyStop} />
                    )}
                    {activePage === 'health' && (
                        <SystemHealthWorkspace
                            props={props}
                            v19={v19}
                            onRefresh={() => void refreshV19()}
                            latencyMs={latencyMs}
                        />
                    )}
                    {activePage === 'audit' && <AuditLogsWorkspace props={props} />}
                    {activePage === 'settings' && (
                        <SettingsWorkspace
                            theme={theme}
                            onSetTheme={applyTheme}
                            props={props}
                            v19={v19}
                        />
                    )}
                </Suspense>
            </AppShell>
        </>
    );
}
