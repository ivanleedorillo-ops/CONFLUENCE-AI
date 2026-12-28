import React, { useEffect, useMemo, useState } from 'react';
import {
    IconActivity,
    IconBell,
    IconBook,
    IconBrain,
    IconCandles,
    IconChevronDown,
    IconChevronRight,
    IconCompass,
    IconDashboard,
    IconDatabase,
    IconFileText,
    IconFlask,
    IconHelp,
    IconLayers,
    IconLineChart,
    IconMenu,
    IconMoon,
    IconOctagonStop,
    IconPanelCollapse,
    IconPanelExpand,
    IconSearch,
    IconSettings,
    IconShield,
    IconSun,
    IconUsers,
    IconX,
} from './icons';
import { ConfirmDialog, GlossaryDrawer, StatusBadge, badgeToneFromSystemStatus } from './primitives';
import type { DashboardProps, ThemeMode, V19StatusPayload, WorkspaceKey } from './types';

export interface NavItemDef {
    key: WorkspaceKey;
    label: string;
    shortLabel?: string;
    group: 'WORKSPACE' | 'RESEARCH & INTELLIGENCE' | 'SYSTEM & GOVERNANCE';
    icon: React.ReactNode;
    keywords: string;
}

export const NAV_GROUPS: Array<{
    id: 'WORKSPACE' | 'RESEARCH & INTELLIGENCE' | 'SYSTEM & GOVERNANCE';
    label: string;
    items: NavItemDef[];
}> = [
    {
        id: 'WORKSPACE',
        label: 'Workspace',
        items: [
            { key: 'overview', label: 'Overview', group: 'WORKSPACE', icon: <IconDashboard size={17} />, keywords: 'home command center summary status' },
            { key: 'terminal', label: 'Trading Terminal', group: 'WORKSPACE', icon: <IconCandles size={17} />, keywords: 'mt5 chart xauusd quotes session shadow demo' },
            { key: 'positions', label: 'Positions & Orders', group: 'WORKSPACE', icon: <IconLayers size={17} />, keywords: 'open trades pending deals manual takeover' },
            { key: 'journal', label: 'Trade Journal', group: 'WORKSPACE', icon: <IconBook size={17} />, keywords: 'performance buckets review entries' },
        ],
    },
    {
        id: 'RESEARCH & INTELLIGENCE',
        label: 'Research & Intelligence',
        items: [
            { key: 'agents', label: 'AI Research Team', group: 'RESEARCH & INTELLIGENCE', icon: <IconUsers size={17} />, keywords: 'five agents market analyst coordinator workflow' },
            { key: 'memory', label: 'Research Memory', group: 'RESEARCH & INTELLIGENCE', icon: <IconBrain size={17} />, keywords: 'adaptive learning findings hypotheses mistakes' },
            { key: 'lab', label: 'Experimentation Lab', group: 'RESEARCH & INTELLIGENCE', icon: <IconFlask size={17} />, keywords: 'wizard background worker queue nvidia budget' },
            { key: 'backtests', label: 'Historical Backtesting', group: 'RESEARCH & INTELLIGENCE', icon: <IconLineChart size={17} />, keywords: 'equity curve drawdown compare runs' },
            { key: 'strategies', label: 'Strategy Registry', group: 'RESEARCH & INTELLIGENCE', icon: <IconCompass size={17} />, keywords: 'templates versions lifecycle lineage' },
            { key: 'datasets', label: 'Market Data Library', group: 'RESEARCH & INTELLIGENCE', icon: <IconDatabase size={17} />, keywords: 'parquet xauusd eurusd acquisition coverage' },
        ],
    },
    {
        id: 'SYSTEM & GOVERNANCE',
        label: 'System & Governance',
        items: [
            { key: 'risk', label: 'Risk & Safety', group: 'SYSTEM & GOVERNANCE', icon: <IconShield size={17} />, keywords: 'clock gates limits sizing preview emergency' },
            { key: 'health', label: 'System Health', group: 'SYSTEM & GOVERNANCE', icon: <IconActivity size={17} />, keywords: 'mariadb python mt5 bridge engine a b' },
            { key: 'audit', label: 'Audit Logs', group: 'SYSTEM & GOVERNANCE', icon: <IconFileText size={17} />, keywords: 'events history security trail' },
            { key: 'settings', label: 'Settings', group: 'SYSTEM & GOVERNANCE', icon: <IconSettings size={17} />, keywords: 'theme preferences governance storage about' },
        ],
    },
];

export const ALL_NAV_ITEMS: NavItemDef[] = NAV_GROUPS.flatMap((g) => g.items);

interface SearchResultItem {
    id: string;
    category: 'Page' | 'Strategy' | 'Experiment' | 'Finding' | 'Trade' | 'Dataset' | 'Audit';
    title: string;
    subtitle: string;
    target: WorkspaceKey;
}

export function AppShell({
    activePage,
    onNavigate,
    theme,
    onToggleTheme,
    v19,
    props,
    onEmergencyStop,
    emergencyBusy,
    children,
}: {
    activePage: WorkspaceKey;
    onNavigate: (page: WorkspaceKey) => void;
    theme: ThemeMode;
    onToggleTheme: () => void;
    v19: V19StatusPayload | null;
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
    const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({
        WORKSPACE: true,
        'RESEARCH & INTELLIGENCE': true,
        'SYSTEM & GOVERNANCE': true,
    });
    const [mobileNavOpen, setMobileNavOpen] = useState(false);
    const [searchOpen, setSearchOpen] = useState(false);
    const [searchQuery, setSearchQuery] = useState('');
    const [notifOpen, setNotifOpen] = useState(false);
    const [glossaryOpen, setGlossaryOpen] = useState(false);
    const [estopConfirmOpen, setEstopConfirmOpen] = useState(false);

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
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
                e.preventDefault();
                setSearchOpen((prev) => !prev);
            }
            if (e.key === 'Escape') {
                setSearchOpen(false);
                setNotifOpen(false);
                setMobileNavOpen(false);
            }
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, []);

    const activeMeta = ALL_NAV_ITEMS.find((n) => n.key === activePage) ?? ALL_NAV_ITEMS[0];

    // Global search across all 7 allowed categories (strictly excludes credentials & holdout internals!)
    const searchResults = useMemo<SearchResultItem[]>(() => {
        const q = searchQuery.trim().toLowerCase();
        const out: SearchResultItem[] = [];

        for (const nav of ALL_NAV_ITEMS) {
            if (!q || nav.label.toLowerCase().includes(q) || nav.keywords.includes(q)) {
                out.push({
                    id: `page-${nav.key}`,
                    category: 'Page',
                    title: nav.label,
                    subtitle: nav.group,
                    target: nav.key,
                });
            }
        }
        if (q.length >= 2) {
            for (const s of props.strategies) {
                if (s.name.toLowerCase().includes(q) || (s.description || '').toLowerCase().includes(q)) {
                    out.push({
                        id: `strat-${s.uuid}`,
                        category: 'Strategy',
                        title: `${s.name} v${s.version}`,
                        subtitle: s.lifecycle_label ?? 'Registered Research Template',
                        target: 'strategies',
                    });
                }
            }
            for (const ex of props.experiments) {
                if (ex.name.toLowerCase().includes(q) || (ex.dataset?.symbol || '').toLowerCase().includes(q)) {
                    out.push({
                        id: `exp-${ex.uuid}`,
                        category: 'Experiment',
                        title: ex.name,
                        subtitle: `${ex.status} · ${ex.dataset?.symbol ?? ''} ${ex.dataset?.timeframe ?? ''}`,
                        target: 'lab',
                    });
                }
            }
            for (const m of props.researchMemory) {
                // Never surface holdout-derived private records in global search
                if (m.is_holdout_result || m.derived_from_holdout) continue;
                const summary = m.summary || '';
                if (summary.toLowerCase().includes(q) || (m.agent || '').toLowerCase().includes(q)) {
                    out.push({
                        id: `mem-${m.entry_id || summary.slice(0, 12)}`,
                        category: 'Finding',
                        title: summary.slice(0, 78) + (summary.length > 78 ? '…' : ''),
                        subtitle: `${m.agent || 'Agent'} · ${m.category || 'memory'}`,
                        target: 'memory',
                    });
                }
            }
            for (const tr of v19?.trade_journal.entries ?? []) {
                if (tr.symbol.toLowerCase().includes(q) || tr.journal_id.toLowerCase().includes(q)) {
                    out.push({
                        id: `tr-${tr.journal_id}`,
                        category: 'Trade',
                        title: `${tr.symbol} ${tr.before_entry.intended_direction} (${tr.journal_id})`,
                        subtitle: `${tr.record_class} · ${tr.status}`,
                        target: 'journal',
                    });
                }
            }
            for (const ds of props.datasets) {
                if (ds.symbol.toLowerCase().includes(q) || ds.timeframe.toLowerCase().includes(q)) {
                    out.push({
                        id: `ds-${ds.uuid}`,
                        category: 'Dataset',
                        title: `${ds.symbol} ${ds.timeframe}`,
                        subtitle: `${ds.bar_count.toLocaleString()} bars · ${ds.status}`,
                        target: 'datasets',
                    });
                }
            }
            for (const ev of props.auditEvents.slice(0, 80)) {
                if (ev.event_type.toLowerCase().includes(q)) {
                    out.push({
                        id: `aud-${ev.uuid}`,
                        category: 'Audit',
                        title: ev.event_type,
                        subtitle: `${ev.severity} · ${ev.occurred_at?.slice(0, 19) ?? ''}`,
                        target: 'audit',
                    });
                }
            }
        }
        return out.slice(0, 24);
    }, [searchQuery, props.strategies, props.experiments, props.researchMemory, props.datasets, props.auditEvents, v19]);

    // Real backend-derived notifications (never fabricated!)
    const notifications = useMemo(() => {
        const list: Array<{ id: string; tone: 'warning' | 'error' | 'info' | 'success'; title: string; body: string; target: WorkspaceKey }> = [];
        if (v19 && !v19.clock_integrity.gate_passed) {
            list.push({
                id: 'clock-quarantine',
                tone: 'warning',
                title: 'Clock & Feed Quarantine Active',
                body: `${v19.clock_integrity.blockers.length} open clock blocker(s). Native demo execution remains safely disabled.`,
                target: 'risk',
            });
        }
        if (v19?.mql5_bridge.heartbeat_present && v19.mql5_bridge.heartbeat_fresh) {
            list.push({
                id: 'ea-connected',
                tone: 'success',
                title: `MT5 EA Bridge Connected (${v19.account.trade_mode})`,
                body: `${v19.account.broker_server ?? 'MT5'} · ${v19.account.masked_login ?? '****'} · Heartbeat #${v19.mql5_bridge.heartbeat_seq ?? 0}`,
                target: 'terminal',
            });
        } else {
            list.push({
                id: 'ea-disconnected',
                tone: 'info',
                title: 'EA Bridge Heartbeat Waiting',
                body: 'Attach ConfluenceAI_ExecutionBridge V1.8.2 inside MT5 with InpExecutionEnabled=false.',
                target: 'terminal',
            });
        }
        for (const iv of (v19?.manual_interventions ?? []).slice(-3)) {
            list.push({
                id: iv.event_id,
                tone: 'warning',
                title: `Human Intervention: ${iv.intervention_type}`,
                body: iv.operator_alert,
                target: 'positions',
            });
        }
        if ((props.labState.worker.budget?.unresolved_requests_count ?? 0) > 0) {
            list.push({
                id: 'unresolved-api',
                tone: 'info',
                title: 'Preserved Unresolved API Reservation',
                body: `${props.labState.worker.budget?.unresolved_requests_count ?? 0} historical unresolved request(s) preserved in shared budget ledger.`,
                target: 'lab',
            });
        }
        return list;
    }, [v19, props.labState.worker.budget?.unresolved_requests_count]);

    const mt5Connected = Boolean(v19?.account.connected);
    const tradeMode = v19?.account.trade_mode ?? 'DISCONNECTED';
    const operatingMode = v19?.operating_mode ?? 'HISTORICAL_RESEARCH';
    const statusBadge = v19?.status_badge ?? 'DISCONNECTED';

    const renderNavContent = (isMobile = false) => (
        <div className="flex h-full flex-col">
            {/* Brand header following Dorillo Portfolio BRAND_GUIDELINES.md */}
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
                    aria-label="CONFLUENCE AI — Overview"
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
                        aria-label="Close navigation menu"
                        className="cf-btn cf-btn-ghost p-1.5 min-h-0"
                    >
                        <IconX size={18} />
                    </button>
                )}
            </div>

            {/* Grouped Navigation */}
            <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-4" aria-label="Main workspace navigation">
                {NAV_GROUPS.map((group) => {
                    const isOpen = openGroups[group.id] !== false;
                    return (
                        <div key={group.id}>
                            {(!collapsed || isMobile) ? (
                                <button
                                    type="button"
                                    onClick={() => setOpenGroups((g) => ({ ...g, [group.id]: !isOpen }))}
                                    className="mb-1.5 flex w-full items-center justify-between px-2 text-[11px] font-bold uppercase tracking-wider cursor-pointer"
                                    style={{ color: 'var(--text-muted)' }}
                                    aria-expanded={isOpen}
                                >
                                    <span>{group.label}</span>
                                    {isOpen ? <IconChevronDown size={13} /> : <IconChevronRight size={13} />}
                                </button>
                            ) : (
                                <div className="my-2 border-t" style={{ borderColor: 'var(--border-subtle)' }} />
                            )}

                            {(isOpen || (collapsed && !isMobile)) && (
                                <ul className="space-y-0.5">
                                    {group.items.map((item) => {
                                        const isActive = item.key === activePage;
                                        return (
                                            <li key={item.key}>
                                                <button
                                                    type="button"
                                                    onClick={() => {
                                                        onNavigate(item.key);
                                                        setMobileNavOpen(false);
                                                    }}
                                                    title={collapsed && !isMobile ? `${item.label} (${group.label})` : undefined}
                                                    aria-current={isActive ? 'page' : undefined}
                                                    className={`group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium transition cursor-pointer ${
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
                                                    {(!collapsed || isMobile) && <span className="truncate">{item.label}</span>}
                                                </button>
                                            </li>
                                        );
                                    })}
                                </ul>
                            )}
                        </div>
                    );
                })}
            </nav>

            {/* Sidebar Footer: Collapse toggle & safety banner */}
            <div className="border-t p-3 space-y-2" style={{ borderColor: 'var(--border-subtle)' }}>
                {(!collapsed || isMobile) && (
                    <div
                        className="rounded-lg border px-2.5 py-2 text-[11px] leading-snug"
                        style={{
                            background: 'var(--error-bg)',
                            borderColor: 'var(--error-border)',
                            color: 'var(--error)',
                        }}
                    >
                        <div className="font-bold">Real Orders Permanently Prohibited</div>
                        <div className="mt-0.5 opacity-90">Local-first research &amp; gated demo only.</div>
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
                        {!collapsed && <span>Collapse sidebar</span>}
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
                Skip to main workspace
            </a>

            {/* Desktop Persistent Collapsible Sidebar */}
            <aside
                className={`hidden lg:flex lg:flex-col shrink-0 sticky top-0 h-screen border-r transition-[width] duration-200 ${
                    collapsed ? 'w-[72px]' : 'w-[258px]'
                }`}
                style={{
                    background: 'var(--bg-surface)',
                    borderColor: 'var(--border-subtle)',
                }}
            >
                {renderNavContent(false)}
            </aside>

            {/* Mobile Slide-Over Navigation Drawer */}
            {mobileNavOpen && (
                <div
                    className="fixed inset-0 z-50 flex lg:hidden"
                    style={{ background: 'rgba(14, 24, 19, 0.5)', backdropFilter: 'blur(2px)' }}
                    role="dialog"
                    aria-modal="true"
                    aria-label="Mobile navigation drawer"
                >
                    <div
                        className="h-full w-[280px] max-w-[85vw] border-r"
                        style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
                    >
                        {renderNavContent(true)}
                    </div>
                    <button
                        type="button"
                        aria-label="Close mobile menu overlay"
                        className="flex-1"
                        onClick={() => setMobileNavOpen(false)}
                    />
                </div>
            )}

            {/* Main Right Column: Top Bar + Workspace Canvas */}
            <div className="flex min-w-0 flex-1 flex-col">
                <header
                    className="sticky top-0 z-30 border-b backdrop-blur-sm"
                    style={{
                        backgroundColor: 'color-mix(in srgb, var(--bg-app) 92%, transparent)',
                        borderColor: 'var(--border-subtle)',
                    }}
                >
                    <div className="flex items-center justify-between gap-2 px-3 py-2.5 sm:px-6">
                        {/* Left: Mobile menu button + Breadcrumb */}
                        <div className="flex items-center gap-2 min-w-0">
                            <button
                                type="button"
                                onClick={() => setMobileNavOpen(true)}
                                aria-label="Open navigation menu"
                                className="cf-btn cf-btn-outline p-2 min-h-0 lg:hidden shrink-0"
                            >
                                <IconMenu size={18} />
                            </button>
                            <div className="min-w-0">
                                <div className="flex items-center gap-1.5 text-xs whitespace-nowrap" style={{ color: 'var(--text-muted)' }}>
                                    <span className="hidden sm:inline">{activeMeta.group}</span>
                                    <span className="hidden sm:inline">/</span>
                                    <span className="font-bold truncate" style={{ color: 'var(--text-primary)' }}>
                                        {activeMeta.label}
                                    </span>
                                </div>
                            </div>
                        </div>

                        {/* Center/Right: Global Search + Live Status Badges + Utility Controls + Emergency Stop */}
                        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
                            <button
                                type="button"
                                onClick={() => setSearchOpen(true)}
                                className="cf-btn cf-btn-outline px-2 sm:px-2.5 py-1.5 min-h-0 text-xs"
                                aria-label="Open global search (Ctrl+K)"
                            >
                                <IconSearch size={14} />
                                <span className="hidden lg:inline" style={{ color: 'var(--text-muted)' }}>
                                    Search…
                                </span>
                                <kbd
                                    className="hidden lg:inline rounded border px-1 py-0.5 font-mono text-[10px]"
                                    style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
                                >
                                    Ctrl K
                                </kbd>
                            </button>

                            <div className="hidden xl:flex items-center gap-1.5">
                                <StatusBadge label={operatingMode.replace(/_/g, ' ')} tone="info" compact />
                                <StatusBadge
                                    label={mt5Connected ? `MT5 ${tradeMode}` : 'MT5 Disconnected'}
                                    tone={mt5Connected ? (tradeMode === 'REAL' ? 'error' : 'success') : 'neutral'}
                                    compact
                                />
                                <StatusBadge label={statusBadge} tone={badgeToneFromSystemStatus(statusBadge)} compact />
                            </div>

                            {/* Notifications popover */}
                            <div className="relative">
                                <button
                                    type="button"
                                    onClick={() => setNotifOpen((o) => !o)}
                                    aria-label="Notifications"
                                    className="cf-btn cf-btn-outline p-2 min-h-0 relative"
                                >
                                    <IconBell size={15} />
                                    {notifications.length > 0 && (
                                        <span
                                            className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-bold"
                                            style={{ background: 'var(--accent)', color: 'var(--text-inverse)' }}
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
                                            <span className="text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                                                Live Laboratory Alerts
                                            </span>
                                            <button
                                                type="button"
                                                onClick={() => setNotifOpen(false)}
                                                className="text-xs cursor-pointer"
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
                                                        onNavigate(n.target);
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
                                                    <p className="mt-1 text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                                                        {n.body}
                                                    </p>
                                                </button>
                                            ))}
                                        </div>
                                    </div>
                                )}
                            </div>

                            {/* Operator Glossary */}
                            <button
                                type="button"
                                onClick={() => setGlossaryOpen(true)}
                                aria-label="Open operator concept glossary"
                                title="Operator glossary"
                                className="cf-btn cf-btn-outline p-2 min-h-0"
                            >
                                <IconHelp size={15} />
                            </button>

                            {/* Theme switcher */}
                            <button
                                type="button"
                                onClick={onToggleTheme}
                                aria-label={theme === 'light' ? 'Switch to dark pine theme' : 'Switch to light editorial theme'}
                                title={theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme'}
                                className="cf-btn cf-btn-outline p-2 min-h-0"
                            >
                                {theme === 'light' ? <IconMoon size={15} /> : <IconSun size={15} />}
                            </button>

                            {/* Settings shortcut */}
                            <button
                                type="button"
                                onClick={() => onNavigate('settings')}
                                aria-label="Open settings"
                                title="Settings"
                                className="cf-btn cf-btn-outline p-2 min-h-0 hidden sm:inline-flex"
                            >
                                <IconSettings size={15} />
                            </button>

                            {/* Always-discoverable Emergency Stop */}
                            <button
                                type="button"
                                onClick={() => setEstopConfirmOpen(true)}
                                disabled={emergencyBusy}
                                className="cf-btn cf-btn-danger px-2.5 sm:px-3 py-1.5 min-h-0 text-xs font-bold whitespace-nowrap"
                                aria-label="Emergency Stop"
                            >
                                <IconOctagonStop size={14} />
                                <span className="hidden sm:inline">Emergency Stop</span>
                                <span className="sm:hidden">Stop</span>
                            </button>
                        </div>
                    </div>
                </header>

                {/* Main Page Workspace */}
                <main id="workspace-main" className="flex-1 px-4 py-6 sm:px-6 lg:px-8 max-w-[1680px] w-full mx-auto">
                    {children}
                </main>
            </div>

            {/* Global Search Modal (Ctrl+K) */}
            {searchOpen && (
                <div
                    className="fixed inset-0 z-50 flex items-start justify-center pt-16 p-4"
                    style={{ background: 'rgba(14, 24, 19, 0.5)', backdropFilter: 'blur(3px)' }}
                    role="dialog"
                    aria-modal="true"
                    aria-label="Global workspace search"
                >
                    <div className="cf-card w-full max-w-2xl overflow-hidden" style={{ boxShadow: 'var(--shadow-elevated)' }}>
                        <div className="flex items-center gap-2.5 border-b px-4 py-3" style={{ borderColor: 'var(--border-subtle)' }}>
                            <IconSearch size={18} />
                            <input
                                autoFocus
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                                placeholder="Search pages, strategies, experiments, verified findings, trades, datasets, or audit events…"
                                className="flex-1 bg-transparent text-sm outline-none"
                                style={{ color: 'var(--text-primary)' }}
                            />
                            <button
                                type="button"
                                onClick={() => setSearchOpen(false)}
                                className="cf-btn cf-btn-ghost p-1 min-h-0"
                                aria-label="Close search"
                            >
                                <IconX size={16} />
                            </button>
                        </div>
                        <div className="max-h-[60vh] overflow-y-auto p-2">
                            {searchResults.length === 0 ? (
                                <div className="p-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                                    No matching items found. Protected holdout data and secrets are excluded from search.
                                </div>
                            ) : (
                                <ul className="space-y-1">
                                    {searchResults.map((res) => (
                                        <li key={res.id}>
                                            <button
                                                type="button"
                                                onClick={() => {
                                                    onNavigate(res.target);
                                                    setSearchOpen(false);
                                                    setSearchQuery('');
                                                }}
                                                className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left transition hover:bg-[var(--bg-surface-2)] cursor-pointer"
                                            >
                                                <div className="min-w-0">
                                                    <div className="truncate text-sm font-semibold" style={{ color: 'var(--text-primary)' }}>
                                                        {res.title}
                                                    </div>
                                                    <div className="truncate text-xs" style={{ color: 'var(--text-muted)' }}>
                                                        {res.subtitle}
                                                    </div>
                                                </div>
                                                <StatusBadge label={res.category} tone="brand" compact />
                                            </button>
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </div>
                        <div
                            className="flex items-center justify-between border-t px-4 py-2 text-[11px]"
                            style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
                        >
                            <span>Protected holdout contents and credentials are strictly excluded.</span>
                            <span>ESC to close</span>
                        </div>
                    </div>
                </div>
            )}

            {/* Operator Concept Glossary Drawer */}
            <GlossaryDrawer open={glossaryOpen} onClose={() => setGlossaryOpen(false)} />

            {/* Global Emergency Stop Confirmation Dialog */}
            <ConfirmDialog
                open={estopConfirmOpen}
                title="Trigger Laboratory Emergency Stop?"
                description="This immediately revokes all active demo session grants, halts new entries, pauses background research, and writes a durable fail-closed emergency-stop flag to the local MT5 EA bridge. Existing open broker positions are NOT automatically liquidated — you retain full control inside MetaTrader 5."
                confirmLabel="Activate Emergency Stop"
                tone="danger"
                busy={emergencyBusy}
                onClose={() => setEstopConfirmOpen(false)}
                onConfirm={async () => {
                    await onEmergencyStop();
                    setEstopConfirmOpen(false);
                }}
            />
        </div>
    );
}
