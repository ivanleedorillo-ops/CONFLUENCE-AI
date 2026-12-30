import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { Head, usePage } from '@inertiajs/react';
import { AppShell, PRIMARY_NAV_ITEMS } from '../design-system/AppShell';
import { SkeletonBlock } from '../design-system/primitives';
import {
    resolveV21RouteFromHash,
    useV19LiveStatus,
    type DashboardProps,
    type FlashMessage,
    type ThemeMode,
    type UiComplexityMode,
    type V21PageKey,
} from '../design-system/types';
import OverviewPage, { type V21ControlActionFn } from '../workspaces/v21/OverviewPage';

// Lazy-loaded secondary trader-first workspaces keep initial JS payload minimal on 16 GB local workstations
const TradingPage = lazy(() => import('../workspaces/v21/TradingPage'));
const AiLaboratoryPage = lazy(() => import('../workspaces/v21/AiLaboratoryPage'));
const PerformancePage = lazy(() => import('../workspaces/v21/PerformancePage'));
const SettingsPage = lazy(() => import('../workspaces/v21/SettingsPage'));

function getCsrfToken(): string {
    const cookie = document.cookie
        .split('; ')
        .find((row) => row.startsWith('XSRF-TOKEN='));
    return cookie ? decodeURIComponent(cookie.split('=')[1]) : '';
}

export default function Dashboard(props: DashboardProps) {
    const page = usePage<{ flash?: FlashMessage | null }>();
    const flash = page.props.flash ?? null;

    const initialRoute = resolveV21RouteFromHash(typeof window !== 'undefined' ? window.location.hash : '');
    const [activePage, setActivePage] = useState<V21PageKey>(initialRoute.page);
    const [activeTab, setActiveTab] = useState<string | undefined>(initialRoute.tab);

    const [theme, setThemeState] = useState<ThemeMode>(() => {
        try {
            const saved = localStorage.getItem('confluence_theme');
            return saved === 'dark' || saved === 'light' ? saved : 'light';
        } catch {
            return 'light';
        }
    });

    const [uiMode, setUiModeState] = useState<UiComplexityMode>(() => {
        try {
            const saved = localStorage.getItem('confluence_ui_mode');
            if (saved === 'advanced' || saved === 'simple') return saved;
        } catch {
            // ignore
        }
        return initialRoute.openAdvanced ? 'advanced' : 'simple';
    });

    const [controlBusy, setControlBusy] = useState(false);
    const [controlNotice, setControlNotice] = useState<{ tone: 'success' | 'warning' | 'error'; message: string } | null>(null);

    const { status: v19, error: statusError, refresh: refreshV19 } = useV19LiveStatus(4000);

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

    const applyUiMode = useCallback((next: UiComplexityMode) => {
        setUiModeState(next);
        try {
            localStorage.setItem('confluence_ui_mode', next);
        } catch {
            // ignore
        }
    }, []);

    useEffect(() => {
        const onHash = () => {
            const resolved = resolveV21RouteFromHash(window.location.hash);
            setActivePage(resolved.page);
            setActiveTab(resolved.tab);
            if (resolved.openAdvanced) applyUiMode('advanced');
        };
        window.addEventListener('hashchange', onHash);
        return () => window.removeEventListener('hashchange', onHash);
    }, [applyUiMode]);

    const navigateTo = useCallback((nextPage: V21PageKey, nextTab?: string) => {
        setActivePage(nextPage);
        setActiveTab(nextTab);
        try {
            const targetHash = nextTab ? `#${nextPage}?tab=${encodeURIComponent(nextTab)}` : `#${nextPage}`;
            if (window.location.hash !== targetHash) {
                window.history.replaceState(null, '', targetHash);
            }
            window.scrollTo({ top: 0, behavior: 'auto' });
        } catch {
            // ignore
        }
    }, []);

    const handleControl: V21ControlActionFn = useCallback(
        async (control, action, extra = {}) => {
            setControlBusy(true);
            setControlNotice(null);
            try {
                const res = await fetch('/research/v21/control', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Accept: 'application/json',
                        'X-XSRF-TOKEN': getCsrfToken(),
                    },
                    body: JSON.stringify({ control, action, ...extra }),
                });
                const body = (await res.json()) as { ok?: boolean; message?: string };
                if (!res.ok || body.ok === false) {
                    setControlNotice({
                        tone: res.status === 403 ? 'error' : 'warning',
                        message: body.message ?? `Unable to apply ${control} (${action}).`,
                    });
                } else {
                    setControlNotice({
                        tone: 'success',
                        message: body.message ?? 'Laboratory state updated.',
                    });
                }
                await refreshV19(true);
            } catch (err) {
                setControlNotice({
                    tone: 'error',
                    message: err instanceof Error ? err.message : 'Unable to reach localhost laboratory control service.',
                });
            } finally {
                setControlBusy(false);
            }
        },
        [refreshV19]
    );

    const handleEmergencyStop = useCallback(async () => {
        await handleControl('emergency_stop', 'stop', { reason: 'operator_v21_emergency_stop' });
    }, [handleControl]);

    const activeLabel = PRIMARY_NAV_ITEMS.find((i) => i.key === activePage)?.label ?? 'Overview';

    return (
        <>
            <Head title={`${activeLabel} — CONFLUENCE AI`} />
            <AppShell
                activePage={activePage}
                onNavigate={navigateTo}
                theme={theme}
                onToggleTheme={() => applyTheme(theme === 'light' ? 'dark' : 'light')}
                uiMode={uiMode}
                onToggleUiMode={() => applyUiMode(uiMode === 'simple' ? 'advanced' : 'simple')}
                v19={v19}
                statusError={statusError}
                props={props}
                onEmergencyStop={handleEmergencyStop}
                emergencyBusy={controlBusy}
            >
                {flash && (
                    <div
                        className="mb-4 rounded-xl border px-4 py-2.5 text-xs font-semibold"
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

                <Suspense fallback={<SkeletonBlock rows={5} />}>
                    {activePage === 'overview' && (
                        <OverviewPage
                            props={props}
                            v19={v19}
                            uiMode={uiMode}
                            controlBusy={controlBusy}
                            controlNotice={controlNotice}
                            onControl={handleControl}
                            onNavigate={navigateTo}
                        />
                    )}
                    {activePage === 'trading' && (
                        <TradingPage
                            v19={v19}
                            uiMode={uiMode}
                            initialTab={activeTab}
                            onRefresh={() => void refreshV19(true)}
                        />
                    )}
                    {activePage === 'laboratory' && (
                        <AiLaboratoryPage
                            props={props}
                            v19={v19}
                            uiMode={uiMode}
                            initialTab={activeTab}
                            controlBusy={controlBusy}
                            controlNotice={controlNotice}
                            onControl={handleControl}
                        />
                    )}
                    {activePage === 'performance' && (
                        <PerformancePage props={props} v19={v19} initialBucket={activeTab} />
                    )}
                    {activePage === 'settings' && (
                        <SettingsPage
                            props={props}
                            v19={v19}
                            theme={theme}
                            onSetTheme={applyTheme}
                            uiMode={uiMode}
                            onSetUiMode={applyUiMode}
                            initialTab={activeTab}
                            controlBusy={controlBusy}
                            onControl={handleControl}
                            onRefresh={() => void refreshV19(true)}
                        />
                    )}
                </Suspense>
            </AppShell>
        </>
    );
}
