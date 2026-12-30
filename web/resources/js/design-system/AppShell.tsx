import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
    IconBell,
    IconCandles,
    IconDashboard,
    IconFlask,
    IconLineChart,
    IconMenu,
    IconMoon,
    IconOctagonStop,
    IconPanelCollapse,
    IconPanelExpand,
    IconSettings,
    IconSun,
    IconX,
} from './icons';
import { StatusBadge } from './primitives';
import type {
    DashboardProps,
    ThemeMode,
    UiComplexityMode,
    V19StatusPayload,
    V21PageKey,
} from './types';

export interface PrimaryNavItem {
    key: V21PageKey;
    label: string;
    subtitle: string;
    icon: React.ReactNode;
}

export const PRIMARY_NAV_ITEMS: PrimaryNavItem[] = [
    { key: 'overview', label: 'Overview', subtitle: 'Daily operating dashboard', icon: <IconDashboard size={18} /> },
    { key: 'trading', label: 'Trading', subtitle: 'Gold chart & positions', icon: <IconCandles size={18} /> },
    { key: 'laboratory', label: 'AI Laboratory', subtitle: 'Research, data & learning', icon: <IconFlask size={18} /> },
    { key: 'performance', label: 'Performance', subtitle: 'Results & statistics', icon: <IconLineChart size={18} /> },
    { key: 'settings', label: 'Settings', subtitle: 'Account, risk & setup', icon: <IconSettings size={18} /> },
];

export function AppShell({
    activePage,
    onNavigate,
    theme,
    onToggleTheme,
    uiMode,
    onToggleUiMode,
    v19,
    statusError,
    props,
    onEmergencyStop,
    emergencyBusy,
    children,
}: {
    activePage: V21PageKey;
    onNavigate: (page: V21PageKey, tab?: string) => void;
    theme: ThemeMode;
    onToggleTheme: () => void;
    uiMode: UiComplexityMode;
    onToggleUiMode: () => void;
    v19: V19StatusPayload | null;
    statusError: string | null;
    props: DashboardProps;
    onEmergencyStop: () => Promise<void>;
    emergencyBusy: boolean;
    children: React.ReactNode;
}) {
    const [collapsed, setCollapsed] = useState<boolean>(() => {
        try {
            return localStorage.getItem('confluence_sidebar_collapsed') === '1';
        } catch {
            return false;
        }
    });
    const [mobileNavOpen, setMobileNavOpen] = useState(false);
    const [notifOpen, setNotifOpen] = useState(false);
    const [estopConfirmOpen, setEstopConfirmOpen] = useState(false);
    const estopTriggerRef = useRef<HTMLButtonElement | null>(null);

    const toggleCollapse = () => {
        setCollapsed((prev) => {
            const next = !prev;
            try {
                localStorage.setItem('confluence_sidebar_collapsed', next ? '1' : '0');
            } catch {
                // ignore
            }
            return next;
        });
    };

    useEffect(() => {
        const onKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                setNotifOpen(false);
                setMobileNavOpen(false);
                if (estopConfirmOpen) {
                    setEstopConfirmOpen(false);
                    estopTriggerRef.current?.focus();
                }
            }
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [estopConfirmOpen]);

    const v21 = v19?.v21_trader_workspace;
    const acct = v19?.account;
    const mt5Connected = Boolean(acct?.connected);
    const tradeMode = acct?.trade_mode ?? 'DISCONNECTED';
    const isReal = tradeMode === 'REAL';
    const isDemo = tradeMode === 'DEMO';
    const emergencyActive = Boolean(v21?.controls?.emergency_stop_active);
    const openPositions = useMemo(
        () => (v19?.positions ?? []).filter((p) => p.management_status !== 'CLOSED'),
        [v19?.positions]
    );
    const pendingOrdersCount = v19?.mql5_bridge?.pending_orders_count ?? 0;
    const activeGrantsCount = v19?.grants?.active_count ?? 0;
    const unresolvedCount = v19?.mql5_bridge?.uncertain_quarantine_active ? 1 : 0;

    const plainState = emergencyActive
        ? 'Emergency Stop active'
        : v21?.plain_status?.operating_mode?.label
        ?? (mt5Connected ? 'Observing market' : 'Research standby');

    const notifications = useMemo(() => {
        const list: Array<{
            id: string;
            tone: 'success' | 'warning' | 'error' | 'info' | 'neutral';
            title: string;
            what: string;
            action: string;
            targetPage: V21PageKey;
            targetTab?: string;
        }> = [];
        for (const w of v21?.plain_status?.active_warnings ?? []) {
            list.push({
                id: w.internal_code,
                tone: w.tone,
                title: w.label,
                what: w.what_happened,
                action: w.operator_action,
                targetPage: w.internal_code.includes('STRATEGY') ? 'laboratory' : 'settings',
                targetTab: w.internal_code.includes('STRATEGY') ? 'experiments' : 'health',
            });
        }
        if (statusError) {
            list.unshift({
                id: 'api-offline',
                tone: 'warning',
                title: 'Local status update delayed',
                what: statusError,
                action: 'Verify the local laboratory server is running on 127.0.0.1:8000.',
                targetPage: 'settings',
                targetTab: 'health',
            });
        }
        if (list.length === 0) {
            list.push({
                id: 'all-clear',
                tone: 'info',
                title: 'All safety guards active',
                what: 'CONFLUENCE AI is operating safely in non-executing mode.',
                action: 'No immediate operator action required.',
                targetPage: 'overview',
            });
        }
        return list.slice(0, 6);
    }, [v21?.plain_status?.active_warnings, statusError]);

    const activeNav = PRIMARY_NAV_ITEMS.find((i) => i.key === activePage) ?? PRIMARY_NAV_ITEMS[0];

    const renderSidebarBody = (isMobile = false) => (
        <div className="flex h-full flex-col">
            <div
                className={`flex items-center border-b px-3.5 ${collapsed && !isMobile ? 'justify-center py-4' : 'justify-between py-4'}`}
                style={{ borderColor: 'var(--border-subtle)' }}
            >
                <button
                    type="button"
                    onClick={() => {
                        onNavigate('overview');
                        setMobileNavOpen(false);
                    }}
                    className="flex items-center gap-2.5 text-left cursor-pointer"
                    aria-label="CONFLUENCE AI Home"
                >
                    <img src="/brand/brand-mark.svg" alt="" width={34} height={34} className="brand-mark-light shrink-0" />
                    <img src="/brand/brand-mark-dark.svg" alt="" width={34} height={34} className="brand-mark-dark shrink-0" />
                    {(!collapsed || isMobile) && (
                        <div className="min-w-0 leading-tight">
                            <div className="text-sm font-extrabold tracking-tight" style={{ color: 'var(--text-primary)' }}>
                                CONFLUENCE <span style={{ color: 'var(--accent)' }}>AI</span>
                            </div>
                            <div className="text-[11px] font-medium" style={{ color: 'var(--text-muted)' }}>
                                Imagine. Plan. Build.
                            </div>
                        </div>
                    )}
                </button>
                {isMobile && (
                    <button
                        type="button"
                        onClick={() => setMobileNavOpen(false)}
                        aria-label="Close navigation drawer"
                        className="cf-btn cf-btn-ghost p-1.5 min-h-0"
                    >
                        <IconX size={18} />
                    </button>
                )}
            </div>

            <nav className="flex-1 overflow-y-auto px-2.5 py-4" aria-label="Primary navigation">
                <ul className="space-y-1">
                    {PRIMARY_NAV_ITEMS.map((item) => {
                        const isActive = item.key === activePage;
                        return (
                            <li key={item.key}>
                                <button
                                    type="button"
                                    onClick={() => {
                                        onNavigate(item.key);
                                        setMobileNavOpen(false);
                                    }}
                                    title={collapsed && !isMobile ? `${item.label} — ${item.subtitle}` : undefined}
                                    aria-current={isActive ? 'page' : undefined}
                                    className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition cursor-pointer ${
                                        collapsed && !isMobile ? 'justify-center px-2' : ''
                                    }`}
                                    style={{
                                        backgroundColor: isActive ? 'var(--accent-soft)' : 'transparent',
                                        color: isActive ? 'var(--accent)' : 'var(--text-secondary)',
                                        fontWeight: isActive ? 700 : 500,
                                    }}
                                >
                                    <span style={{ color: isActive ? 'var(--accent)' : 'var(--text-muted)' }}>
                                        {item.icon}
                                    </span>
                                    {(!collapsed || isMobile) && (
                                        <span className="min-w-0 flex-1 text-left">
                                            <span className="block truncate leading-tight">{item.label}</span>
                                        </span>
                                    )}
                                </button>
                            </li>
                        );
                    })}
                </ul>
            </nav>

            <div className="border-t p-3 space-y-2.5" style={{ borderColor: 'var(--border-subtle)' }}>
                {(!collapsed || isMobile) && (
                    <div
                        className="rounded-xl border px-3 py-2 text-[11px] leading-snug"
                        style={{
                            background: 'var(--bg-surface-2)',
                            borderColor: 'var(--border-subtle)',
                            color: 'var(--text-secondary)',
                        }}
                    >
                        <div className="flex items-center justify-between gap-2 font-bold" style={{ color: 'var(--text-primary)' }}>
                            <span>Demo-Only Mode</span>
                            <span
                                className="rounded px-1.5 py-0.5 text-[10px] font-bold"
                                style={{ background: 'color-mix(in srgb, var(--accent-gold) 25%, transparent)', color: 'var(--accent-gold-ink)' }}
                            >
                                XAUUSD
                            </span>
                        </div>
                        <p className="mt-1 m-0" style={{ color: 'var(--text-muted)' }}>
                            Real-money trading is permanently disabled. Local workstation only.
                        </p>
                    </div>
                )}
                {!isMobile && (
                    <button
                        type="button"
                        onClick={toggleCollapse}
                        className="cf-btn cf-btn-ghost w-full justify-center text-xs py-1.5 min-h-0"
                        aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                    >
                        {collapsed ? <IconPanelExpand size={16} /> : <IconPanelCollapse size={16} />}
                        {!collapsed && <span>Collapse</span>}
                    </button>
                )}
            </div>
        </div>
    );

    return (
        <div className="min-h-screen flex" style={{ background: 'var(--bg-app)', color: 'var(--text-primary)' }}>
            <a
                href="#workspace-main"
                className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 cf-btn cf-btn-primary"
            >
                Skip to main content
            </a>

            {/* Desktop Collapsible Sidebar (5 destinations) */}
            <aside
                className={`hidden lg:flex lg:flex-col shrink-0 sticky top-0 h-screen border-r transition-[width] duration-200 ${
                    collapsed ? 'w-[72px]' : 'w-[228px]'
                }`}
                style={{
                    background: 'var(--bg-surface)',
                    borderColor: 'var(--border-subtle)',
                }}
            >
                {renderSidebarBody(false)}
            </aside>

            {/* Mobile Drawer */}
            {mobileNavOpen && (
                <div
                    className="fixed inset-0 z-50 flex lg:hidden"
                    style={{ background: 'rgba(14, 24, 19, 0.5)', backdropFilter: 'blur(2px)' }}
                    role="dialog"
                    aria-modal="true"
                    aria-label="Mobile navigation"
                >
                    <div
                        className="h-full w-[264px] max-w-[85vw] border-r"
                        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
                    >
                        {renderSidebarBody(true)}
                    </div>
                    <button
                        type="button"
                        aria-label="Close mobile menu overlay"
                        className="flex-1"
                        onClick={() => setMobileNavOpen(false)}
                    />
                </div>
            )}

            {/* Right Main Column */}
            <div className="flex min-w-0 flex-1 flex-col">
                {/* Streamlined Global Header — Clean & Usable at 1366x768 */}
                <header
                    className="sticky top-0 z-30 border-b backdrop-blur-sm"
                    style={{
                        backgroundColor: 'color-mix(in srgb, var(--bg-app) 94%, transparent)',
                        borderColor: 'var(--border-subtle)',
                    }}
                >
                    <div className="flex items-center justify-between gap-2 px-3 py-2.5 sm:px-5">
                        {/* Left: Mobile Menu + Page Identity + Gold Instrument + MT5 & Account */}
                        <div className="flex items-center gap-2 min-w-0">
                            <button
                                type="button"
                                onClick={() => setMobileNavOpen(true)}
                                aria-label="Open navigation menu"
                                className="cf-btn cf-btn-outline p-2 min-h-0 lg:hidden shrink-0"
                            >
                                <IconMenu size={18} />
                            </button>

                            <span className="font-bold text-sm truncate" style={{ color: 'var(--text-primary)' }}>
                                {activeNav.label}
                            </span>

                            <span
                                className="hidden sm:inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-extrabold tracking-wide shrink-0"
                                style={{
                                    borderColor: 'color-mix(in srgb, var(--accent-gold) 65%, var(--border-subtle))',
                                    background: 'color-mix(in srgb, var(--accent-gold) 18%, transparent)',
                                    color: 'var(--text-primary)',
                                }}
                            >
                                XAUUSD
                            </span>

                            <span
                                className="hidden md:inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold shrink-0"
                                style={{
                                    borderColor: mt5Connected ? 'var(--success-border)' : 'var(--border-subtle)',
                                    background: mt5Connected ? 'var(--success-bg)' : 'var(--bg-surface-2)',
                                    color: mt5Connected ? 'var(--success)' : 'var(--text-muted)',
                                }}
                            >
                                <span
                                    className="h-1.5 w-1.5 rounded-full"
                                    style={{ background: mt5Connected ? 'var(--success)' : 'var(--disabled-text)' }}
                                />
                                {mt5Connected ? 'MT5 Connected' : 'MT5 Offline'}
                            </span>

                            {acct?.masked_login && (
                                <span
                                    className="hidden xl:inline-flex items-center font-mono text-xs tabular-nums shrink-0"
                                    style={{ color: 'var(--text-muted)' }}
                                >
                                    {acct.masked_login}
                                </span>
                            )}

                            <span
                                className="inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-extrabold tracking-wide shrink-0"
                                style={{
                                    background: isReal ? 'var(--error-bg)' : 'var(--accent-soft)',
                                    borderColor: isReal ? 'var(--error-border)' : 'var(--success-border)',
                                    color: isReal ? 'var(--error)' : 'var(--accent)',
                                }}
                            >
                                {isReal ? 'REAL — BLOCKED' : isDemo ? 'DEMO' : 'DEMO LAB'}
                            </span>

                            <span
                                className="hidden lg:inline-flex items-center text-xs font-medium truncate max-w-[180px]"
                                style={{ color: emergencyActive ? 'var(--error)' : 'var(--text-secondary)' }}
                                title={plainState}
                            >
                                · {plainState}
                            </span>
                        </div>

                        {/* Right: Mode Toggle + Notifications + Theme + Visually Distinct Emergency Stop */}
                        <div className="flex items-center gap-1.5 shrink-0">
                            <button
                                type="button"
                                onClick={onToggleUiMode}
                                className="cf-btn cf-btn-outline px-2.5 py-1.5 min-h-0 text-[11px] font-bold hidden sm:inline-flex"
                                aria-pressed={uiMode === 'advanced'}
                                title="Switch between Simple Mode (default) and Advanced Mode (technical details)"
                            >
                                {uiMode === 'advanced' ? 'Advanced' : 'Simple'}
                            </button>

                            <div className="relative">
                                <button
                                    type="button"
                                    onClick={() => setNotifOpen((o) => !o)}
                                    aria-label="Notifications"
                                    aria-expanded={notifOpen}
                                    className="cf-btn cf-btn-outline p-2 min-h-0 relative"
                                >
                                    <IconBell size={15} />
                                    {notifications.length > 0 && (
                                        <span
                                            className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-bold"
                                            style={{
                                                background: emergencyActive ? 'var(--error)' : 'var(--accent)',
                                                color: 'var(--text-inverse)',
                                            }}
                                        >
                                            {notifications.length}
                                        </span>
                                    )}
                                </button>
                                {notifOpen && (
                                    <div
                                        className="cf-card absolute right-0 mt-2 w-80 max-w-[90vw] p-3 z-40"
                                        style={{ boxShadow: 'var(--shadow-elevated)' }}
                                    >
                                        <div className="mb-2 flex items-center justify-between">
                                            <span className="text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                                                Attention &amp; Alerts
                                            </span>
                                            <button
                                                type="button"
                                                onClick={() => setNotifOpen(false)}
                                                className="text-xs font-semibold cursor-pointer"
                                                style={{ color: 'var(--accent)' }}
                                            >
                                                Close
                                            </button>
                                        </div>
                                        <div className="space-y-2 max-h-72 overflow-y-auto">
                                            {notifications.map((n) => (
                                                <button
                                                    key={n.id}
                                                    type="button"
                                                    onClick={() => {
                                                        onNavigate(n.targetPage, n.targetTab);
                                                        setNotifOpen(false);
                                                    }}
                                                    className="cf-card-soft w-full p-2.5 text-left transition hover:border-[var(--accent)] cursor-pointer"
                                                >
                                                    <div className="flex items-center justify-between gap-2">
                                                        <span className="text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                                                            {n.title}
                                                        </span>
                                                        <StatusBadge label={n.tone} tone={n.tone} compact />
                                                    </div>
                                                    <p className="mt-1 text-[11px] leading-snug" style={{ color: 'var(--text-secondary)' }}>
                                                        {n.what}
                                                    </p>
                                                    <p className="mt-1 text-[11px] font-medium" style={{ color: 'var(--accent)' }}>
                                                        Next: {n.action}
                                                    </p>
                                                </button>
                                            ))}
                                        </div>
                                    </div>
                                )}
                            </div>

                            <button
                                type="button"
                                onClick={onToggleTheme}
                                aria-label={theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme'}
                                title={theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme'}
                                className="cf-btn cf-btn-outline p-2 min-h-0"
                            >
                                {theme === 'light' ? <IconMoon size={15} /> : <IconSun size={15} />}
                            </button>

                            <button
                                ref={estopTriggerRef}
                                type="button"
                                onClick={() => setEstopConfirmOpen(true)}
                                disabled={emergencyBusy}
                                className="cf-btn cf-btn-danger px-2.5 sm:px-3 py-1.5 min-h-0 text-xs font-extrabold whitespace-nowrap"
                                aria-label="Emergency Stop"
                            >
                                <IconOctagonStop size={14} />
                                <span className="hidden sm:inline">{emergencyActive ? 'Emergency Active' : 'Emergency Stop'}</span>
                                <span className="sm:hidden">E-Stop</span>
                            </button>
                        </div>
                    </div>
                </header>

                {/* Real-Account / Emergency Stop Critical Banner (Visible in BOTH Simple & Advanced Modes!) */}
                {(isReal || emergencyActive) && (
                    <div
                        className="border-b px-4 py-2.5 text-xs font-semibold flex flex-wrap items-center justify-between gap-2"
                        style={{
                            background: 'var(--error-bg)',
                            borderColor: 'var(--error-border)',
                            color: 'var(--error)',
                        }}
                        role="alert"
                    >
                        <span>
                            {isReal
                                ? 'Real-money MetaTrader 5 account detected — broker order execution is permanently blocked. Switch to a DEMO account inside MetaTrader 5.'
                                : 'Emergency Stop is active — new automated entries are blocked and execution authority is revoked. Existing broker positions are NOT automatically closed.'}
                        </span>
                        <button
                            type="button"
                            onClick={() => onNavigate('settings', isReal ? 'account' : 'risk')}
                            className="underline font-bold cursor-pointer"
                        >
                            {isReal ? 'Account Settings' : 'Review Safety Status'}
                        </button>
                    </div>
                )}

                <main id="workspace-main" className="flex-1 px-4 py-5 sm:px-6 max-w-[1600px] w-full mx-auto">
                    {children}
                </main>
            </div>

            {/* Section 18 — Clear Non-Liquidating Emergency Stop Modal */}
            {estopConfirmOpen && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center p-4"
                    style={{ background: 'rgba(14, 24, 19, 0.56)', backdropFilter: 'blur(3px)' }}
                    role="dialog"
                    aria-modal="true"
                    aria-labelledby="estop-dialog-title"
                >
                    <div className="cf-card w-full max-w-lg p-5 sm:p-6" style={{ boxShadow: 'var(--shadow-elevated)' }}>
                        <div className="flex items-start justify-between gap-3">
                            <div>
                                <div className="text-xs font-extrabold uppercase tracking-wider" style={{ color: 'var(--error)' }}>
                                    Safety Control
                                </div>
                                <h2 id="estop-dialog-title" className="font-editorial text-xl mt-0.5" style={{ color: 'var(--text-primary)' }}>
                                    Activate Emergency Stop?
                                </h2>
                            </div>
                            <button
                                type="button"
                                onClick={() => {
                                    setEstopConfirmOpen(false);
                                    estopTriggerRef.current?.focus();
                                }}
                                aria-label="Close Emergency Stop dialog"
                                className="cf-btn cf-btn-ghost p-1 min-h-0"
                            >
                                <IconX size={16} />
                            </button>
                        </div>

                        <p className="mt-3 text-sm leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                            Emergency Stop prevents new automated entries and revokes execution authority. Existing broker positions may remain open and require manual attention.
                        </p>

                        {/* 7 Separate Safety Status Rows (Section 18) */}
                        <div className="mt-4 grid grid-cols-2 gap-2 text-xs">
                            {[
                                ['New entries', emergencyActive ? 'Blocked' : 'Will block immediately'],
                                ['Execution grants', activeGrantsCount > 0 ? `${activeGrantsCount} will revoke` : '0 active'],
                                ['Existing positions', `${openPositions.length} open (NOT auto-closed)`],
                                ['Pending orders', `${pendingOrdersCount}`],
                                ['Unresolved intents', `${unresolvedCount}`],
                                ['Remaining exposure', openPositions.length > 0 ? 'Manage in MT5' : '$0.00'],
                                ['Monitoring availability', 'Dashboard stays online'],
                            ].map(([k, v]) => (
                                <div key={k} className="cf-card-soft px-3 py-2">
                                    <div style={{ color: 'var(--text-muted)' }}>{k}</div>
                                    <div className="font-bold mt-0.5" style={{ color: 'var(--text-primary)' }}>{v}</div>
                                </div>
                            ))}
                        </div>

                        <div className="mt-5 flex justify-end gap-2">
                            <button
                                type="button"
                                onClick={() => {
                                    setEstopConfirmOpen(false);
                                    estopTriggerRef.current?.focus();
                                }}
                                className="cf-btn cf-btn-outline text-xs"
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                disabled={emergencyBusy}
                                onClick={async () => {
                                    await onEmergencyStop();
                                    setEstopConfirmOpen(false);
                                    estopTriggerRef.current?.focus();
                                }}
                                className="cf-btn cf-btn-danger text-xs font-extrabold"
                            >
                                {emergencyBusy ? 'Activating…' : 'Activate Emergency Stop'}
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
