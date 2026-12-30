import React, { useEffect, useState } from 'react';
import {
    IconActivity,
    IconDatabase,
    IconFlask,
    IconOctagonStop,
    IconRefresh,
    IconSettings,
    IconShield,
    IconUsers,
} from '../../design-system/icons';
import { StatusBadge, TechnicalDetails } from '../../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type DashboardProps,
    type ThemeMode,
    type UiComplexityMode,
    type V19StatusPayload,
} from '../../design-system/types';
import type { V21ControlActionFn } from './OverviewPage';

type SettingsSection =
    | 'account'
    | 'risk'
    | 'ai'
    | 'storage'
    | 'appearance'
    | 'health'
    | 'diagnostics';

const SECTIONS: Array<{ key: SettingsSection; label: string; icon: React.ReactNode }> = [
    { key: 'account', label: 'Trading Account', icon: <IconUsers size={15} /> },
    { key: 'risk', label: 'Risk Management', icon: <IconShield size={15} /> },
    { key: 'ai', label: 'AI and Research', icon: <IconFlask size={15} /> },
    { key: 'storage', label: 'Data Storage', icon: <IconDatabase size={15} /> },
    { key: 'appearance', label: 'Appearance', icon: <IconSettings size={15} /> },
    { key: 'health', label: 'System Health', icon: <IconActivity size={15} /> },
    { key: 'diagnostics', label: 'Advanced Diagnostics', icon: <IconOctagonStop size={15} /> },
];

export default function SettingsPage({
    props,
    v19,
    theme,
    onSetTheme,
    uiMode,
    onSetUiMode,
    initialTab,
    controlBusy,
    onControl,
    onRefresh,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    theme: ThemeMode;
    onSetTheme: (t: ThemeMode) => void;
    uiMode: UiComplexityMode;
    onSetUiMode: (m: UiComplexityMode) => void;
    initialTab?: string;
    controlBusy: boolean;
    onControl: V21ControlActionFn;
    onRefresh: () => void;
}) {
    const [section, setSection] = useState<SettingsSection>(() => {
        if (
            initialTab === 'risk' ||
            initialTab === 'ai' ||
            initialTab === 'storage' ||
            initialTab === 'appearance' ||
            initialTab === 'health' ||
            initialTab === 'diagnostics'
        ) {
            return initialTab;
        }
        return 'account';
    });

    const v21 = v19?.v21_trader_workspace;
    const acct = v19?.account;
    const acctMgmt = v21?.account_management;
    const bridge = v19?.mql5_bridge;
    const clock = v19?.clock_integrity;
    const readiness = v19?.phase18_readiness;
    const genesisIii = v19?.rc4_live_ai_activation?.operation_genesis_iii_status;

    const [allocInput, setAllocInput] = useState<number>(acctMgmt?.allocated_strategy_budget_usd ?? 10000);
    const [riskInput, setRiskInput] = useState<number>(acctMgmt?.risk_per_trade_pct ?? 0.5);
    const [showPreviousAccounts, setShowPreviousAccounts] = useState(false);
    const [showSwitchGuide, setShowSwitchGuide] = useState(false);

    useEffect(() => {
        if (
            initialTab === 'account' ||
            initialTab === 'risk' ||
            initialTab === 'ai' ||
            initialTab === 'storage' ||
            initialTab === 'appearance' ||
            initialTab === 'health' ||
            initialTab === 'diagnostics'
        ) {
            setSection(initialTab);
        }
    }, [initialTab]);

    useEffect(() => {
        if (acctMgmt?.allocated_strategy_budget_usd) {
            setAllocInput(acctMgmt.allocated_strategy_budget_usd);
        }
        if (acctMgmt?.risk_per_trade_pct) {
            setRiskInput(acctMgmt.risk_per_trade_pct);
        }
    }, [acctMgmt?.allocated_strategy_budget_usd, acctMgmt?.risk_per_trade_pct]);

    const emergencyActive = Boolean(v21?.controls?.emergency_stop_active);

    return (
        <div className="space-y-5">
            <div>
                <h1 className="font-editorial text-2xl sm:text-3xl m-0" style={{ color: 'var(--text-primary)' }}>
                    Laboratory <span style={{ color: 'var(--accent)' }}>Settings</span>
                </h1>
                <p className="mt-1 mb-0 text-xs" style={{ color: 'var(--text-muted)' }}>
                    Manage your MetaTrader 5 demo account, risk limits, research preferences, appearance, and advanced system diagnostics.
                </p>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
                {/* Left 7-Category Menu */}
                <nav className="lg:col-span-3 flex lg:flex-col gap-1 overflow-x-auto pb-1 lg:pb-0" aria-label="Settings categories">
                    {SECTIONS.map((s) => {
                        const active = section === s.key;
                        return (
                            <button
                                key={s.key}
                                type="button"
                                onClick={() => setSection(s.key)}
                                aria-current={active ? 'page' : undefined}
                                className="flex items-center gap-2.5 rounded-xl px-3 py-2.5 text-xs font-bold whitespace-nowrap transition cursor-pointer text-left"
                                style={{
                                    background: active ? 'var(--accent-soft)' : 'var(--bg-surface)',
                                    color: active ? 'var(--accent)' : 'var(--text-secondary)',
                                    border: `1px solid ${active ? 'var(--accent)' : 'var(--border-subtle)'}`,
                                }}
                            >
                                {s.icon}
                                <span>{s.label}</span>
                            </button>
                        );
                    })}
                </nav>

                {/* Right Content Area */}
                <div className="lg:col-span-9 space-y-4 min-w-0">
                    {/* 1. TRADING ACCOUNT (Section 14.1–14.4) */}
                    {section === 'account' && (
                        <div className="space-y-4">
                            <div className="cf-card p-5 space-y-4">
                                <div className="flex flex-wrap items-start justify-between gap-3">
                                    <div>
                                        <h2 className="text-base font-extrabold m-0">Trading Account</h2>
                                        <p className="mt-1 mb-0 text-xs" style={{ color: 'var(--text-muted)' }}>
                                            Detected directly from your local MetaTrader 5 bridge. CONFLUENCE AI never asks for or stores MetaTrader 5 passwords.
                                        </p>
                                    </div>
                                    <StatusBadge
                                        label={acct?.connected ? `${acct.trade_mode} · ${acctMgmt?.verification_state ?? 'Connected'}` : 'Disconnected'}
                                        tone={acct?.trade_mode === 'REAL' ? 'error' : acct?.connected ? 'success' : 'neutral'}
                                    />
                                </div>

                                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs tabular-nums">
                                    {[
                                        ['Masked account', acct?.masked_login ?? '—'],
                                        ['Broker / Server', acct?.broker_server ?? 'Not connected'],
                                        ['Account type', acct?.trade_mode ?? 'DISCONNECTED'],
                                        ['Currency', acct?.currency ?? 'USD'],
                                        ['Broker balance', acct?.balance !== null && acct?.balance !== undefined ? formatMoney(acct.balance) : '—'],
                                        ['Broker equity', acct?.equity !== null && acct?.equity !== undefined ? formatMoney(acct.equity) : '—'],
                                        ['Free margin', acct?.free_margin !== null && acct?.free_margin !== undefined ? formatMoney(acct.free_margin) : '—'],
                                        ['Allocated strategy capital', formatMoney(acctMgmt?.allocated_strategy_budget_usd ?? 10000)],
                                        ['Last sync', acct?.heartbeat_utc ? formatUtcDate(acct.heartbeat_utc) : 'Waiting for MT5'],
                                    ].map(([k, v]) => (
                                        <div key={k} className="cf-card-soft px-3 py-2.5">
                                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>{k}</div>
                                            <div className="font-bold mt-0.5 truncate" style={{ color: 'var(--text-primary)' }}>{v}</div>
                                        </div>
                                    ))}
                                </div>

                                {/* Required Account Action Buttons (Section 14.1) */}
                                <div className="flex flex-wrap gap-2">
                                    <button type="button" onClick={onRefresh} className="cf-btn cf-btn-outline text-xs py-1.5 min-h-0">
                                        <IconRefresh size={14} />
                                        <span>Refresh Connection</span>
                                    </button>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('account', 'detect')}
                                        className="cf-btn cf-btn-outline text-xs py-1.5 min-h-0"
                                    >
                                        Detect Current Account
                                    </button>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('account', 'verify')}
                                        className="cf-btn cf-btn-primary text-xs py-1.5 min-h-0"
                                    >
                                        Verify Account
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setShowPreviousAccounts((v) => !v)}
                                        className="cf-btn cf-btn-outline text-xs py-1.5 min-h-0"
                                    >
                                        View Previous Accounts ({acctMgmt?.previous_accounts?.length ?? 0})
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setShowSwitchGuide((v) => !v)}
                                        className="cf-btn cf-btn-outline text-xs py-1.5 min-h-0"
                                    >
                                        How to Switch Accounts
                                    </button>
                                </div>
                            </div>

                            {/* Configure Allocated Capital + Small Demo Balance Feasibility (Section 14.4) */}
                            <div className="cf-card p-5 space-y-3 text-xs">
                                <h3 className="text-sm font-extrabold m-0">Configure Allocated Capital &amp; Small-Balance Safety</h3>
                                <p className="m-0" style={{ color: 'var(--text-muted)' }}>
                                    Caps how much virtual capital strategies can size against regardless of a large broker demo balance. Minimum broker lot sizes are never rounded upward.
                                </p>
                                <div className="flex flex-wrap items-end gap-3">
                                    <label className="block">
                                        <span className="block font-bold mb-1">Allocated capital (USD, $100–$1,000,000)</span>
                                        <input
                                            type="number"
                                            min={100}
                                            max={1000000}
                                            step={100}
                                            value={allocInput}
                                            onChange={(e) => setAllocInput(Number(e.target.value) || 100)}
                                            className="rounded-lg border px-3 py-1.5 font-mono text-xs w-44"
                                            style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                                        />
                                    </label>
                                    <label className="block">
                                        <span className="block font-bold mb-1">Risk per trade (0.05%–1.00%)</span>
                                        <input
                                            type="number"
                                            min={0.05}
                                            max={1.0}
                                            step={0.05}
                                            value={riskInput}
                                            onChange={(e) => setRiskInput(Number(e.target.value) || 0.5)}
                                            className="rounded-lg border px-3 py-1.5 font-mono text-xs w-32"
                                            style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                                        />
                                    </label>
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() =>
                                            void onControl('account', 'configure_allocation', {
                                                allocated_budget_usd: allocInput,
                                                risk_per_trade_pct: riskInput,
                                            })
                                        }
                                        className="cf-btn cf-btn-primary text-xs py-1.5 min-h-0"
                                    >
                                        Save Allocation
                                    </button>
                                </div>

                                {acctMgmt?.small_balance_feasibility && (
                                    <div
                                        className="rounded-xl border p-3"
                                        style={{
                                            background: acctMgmt.small_balance_feasibility.trade_available ? 'var(--success-bg)' : 'var(--warning-bg)',
                                            borderColor: acctMgmt.small_balance_feasibility.trade_available ? 'var(--success-border)' : 'var(--warning-border)',
                                            color: acctMgmt.small_balance_feasibility.trade_available ? 'var(--success)' : 'var(--warning)',
                                        }}
                                    >
                                        <strong>{acctMgmt.small_balance_feasibility.user_title}: </strong>
                                        <span>{acctMgmt.small_balance_feasibility.user_message}</span>
                                    </div>
                                )}

                                {acctMgmt?.balance_tier_examples && (
                                    <div className="overflow-x-auto pt-1">
                                        <table className="w-full text-left font-mono text-[11px] tabular-nums">
                                            <thead>
                                                <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                                    <th className="py-1.5 pr-3">Demo Balance</th>
                                                    <th className="py-1.5 pr-3">Planned Risk</th>
                                                    <th className="py-1.5 pr-3">Min 0.01 Lot Risk ($15 SL)</th>
                                                    <th className="py-1.5">Sizing Status</th>
                                                </tr>
                                            </thead>
                                            <tbody>
                                                {acctMgmt.balance_tier_examples.map((row) => (
                                                    <tr key={row.balance_usd} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                                        <td className="py-1.5 pr-3 font-bold">{formatMoney(row.balance_usd)}</td>
                                                        <td className="py-1.5 pr-3">{formatMoney(row.planned_risk_cash)}</td>
                                                        <td className="py-1.5 pr-3">{formatMoney(row.min_lot_risk_cash)}</td>
                                                        <td className="py-1.5 font-sans">
                                                            {row.trade_available
                                                                ? `Feasible (${row.computed_volume_lots.toFixed(2)} lots)`
                                                                : 'Trade unavailable — minimum size exceeds risk limit'}
                                                        </td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                )}
                            </div>

                            {showPreviousAccounts && (
                                <div className="cf-card p-4 space-y-2 text-xs">
                                    <h3 className="text-sm font-extrabold m-0">Previously Seen Accounts &amp; Data Separation</h3>
                                    {(acctMgmt?.previous_accounts?.length ?? 0) === 0 ? (
                                        <p className="m-0" style={{ color: 'var(--text-muted)' }}>No prior accounts recorded in this workspace yet.</p>
                                    ) : (
                                        <div className="space-y-1.5">
                                            {acctMgmt?.previous_accounts.map((a) => (
                                                <div key={a.account_fingerprint_short} className="cf-card-soft p-2.5 flex flex-wrap justify-between gap-2">
                                                    <div>
                                                        <strong>{a.masked_login}</strong> · {a.broker_server} ({a.trade_mode})
                                                    </div>
                                                    <StatusBadge label={a.is_current ? 'Current' : 'Preserved History'} tone={a.is_current ? 'success' : 'neutral'} compact />
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                    {acctMgmt?.journal_separation && (
                                        <div className="cf-card-soft p-3 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                            Active account records: <strong>{acctMgmt.journal_separation.active_account_count}</strong> · Other accounts preserved: <strong>{acctMgmt.journal_separation.other_accounts_count}</strong> · Unattributed legacy records: <strong>{acctMgmt.journal_separation.unattributed_legacy_count}</strong>.
                                            <div className="mt-1" style={{ color: 'var(--text-muted)' }}>{acctMgmt.journal_separation.unattributed_legacy_note}</div>
                                        </div>
                                    )}
                                </div>
                            )}

                            {showSwitchGuide && (
                                <div className="cf-card p-4 space-y-2 text-xs">
                                    <h3 className="text-sm font-extrabold m-0">How to Switch Demo Accounts Safely</h3>
                                    <ol className="list-decimal pl-5 space-y-1.5 m-0" style={{ color: 'var(--text-secondary)' }}>
                                        {(acctMgmt?.how_to_switch_accounts_steps ?? []).map((step, i) => (
                                            <li key={i}>{step}</li>
                                        ))}
                                    </ol>
                                </div>
                            )}
                        </div>
                    )}

                    {/* 2. RISK MANAGEMENT & EMERGENCY STOP */}
                    {section === 'risk' && (
                        <div className="space-y-4 text-xs">
                            <div className="cf-card p-5 space-y-3">
                                <h2 className="text-base font-extrabold m-0">Risk Management Ceilings</h2>
                                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                                    {[
                                        ['Per-trade risk cap', `${v19?.risk_defaults?.risk_per_position_pct ?? 0.5}%`],
                                        ['Aggregate open risk cap', `${v19?.risk_defaults?.aggregate_open_risk_pct ?? 1.0}%`],
                                        ['Daily loss limit', `${v19?.risk_defaults?.daily_loss_limit_pct ?? 2.0}%`],
                                        ['Weekly loss limit', `${v19?.risk_defaults?.weekly_loss_limit_pct ?? 5.0}%`],
                                        ['Peak drawdown halt', `${v19?.risk_defaults?.peak_session_drawdown_limit_pct ?? 5.0}%`],
                                        ['Protective stop-loss', 'Mandatory on every entry'],
                                    ].map(([k, v]) => (
                                        <div key={k} className="cf-card-soft p-3">
                                            <div style={{ color: 'var(--text-muted)' }}>{k}</div>
                                            <div className="font-bold mt-0.5">{v}</div>
                                        </div>
                                    ))}
                                </div>
                            </div>

                            <div className="cf-card p-5 space-y-3">
                                <div className="flex items-center justify-between gap-2">
                                    <h3 className="text-sm font-extrabold m-0">Emergency Stop Status</h3>
                                    <StatusBadge label={emergencyActive ? 'Emergency Stop Active' : 'Standby (Ready)'} tone={emergencyActive ? 'error' : 'success'} compact />
                                </div>
                                <p className="m-0" style={{ color: 'var(--text-secondary)' }}>
                                    Emergency Stop prevents new automated entries and revokes execution authority. Existing broker positions may remain open and require manual attention inside MetaTrader 5.
                                </p>
                                {emergencyActive && (
                                    <button
                                        type="button"
                                        disabled={controlBusy}
                                        onClick={() => void onControl('emergency_stop', 'clear')}
                                        className="cf-btn cf-btn-outline text-xs py-1.5 min-h-0"
                                    >
                                        Clear Emergency Stop (Stay Non-Executing)
                                    </button>
                                )}
                            </div>
                        </div>
                    )}

                    {/* 3. AI AND RESEARCH */}
                    {section === 'ai' && (
                        <div className="cf-card p-5 space-y-3 text-xs">
                            <h2 className="text-base font-extrabold m-0">AI &amp; Research Governance</h2>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                <div className="cf-card-soft p-3.5">
                                    <div style={{ color: 'var(--text-muted)' }}>Default Research Mode</div>
                                    <div className="font-bold mt-0.5">Local Deterministic (Offline)</div>
                                </div>
                                <div className="cf-card-soft p-3.5">
                                    <div style={{ color: 'var(--text-muted)' }}>External NVIDIA NIM Provider</div>
                                    <div className="font-bold mt-0.5">
                                        {props.systemHealth.nvidia_nim_key_configured ? 'Configured (Requires Explicit Grant)' : 'Not configured'}
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3.5">
                                    <div style={{ color: 'var(--text-muted)' }}>Historical Unresolved Token Reservations</div>
                                    <div className="font-bold mt-0.5 font-mono">
                                        {(v21?.genesis_iii_reconciliation?.historical_unresolved_nvidia_tokens_preserved ?? 7805).toLocaleString()} tokens preserved
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3.5">
                                    <div style={{ color: 'var(--text-muted)' }}>Qualification Thresholds</div>
                                    <div className="font-bold mt-0.5">≥30 trades · Holm p&lt;0.05 · DSR ≥0.95 · 5% DD · 1.5x cost</div>
                                </div>
                            </div>
                        </div>
                    )}

                    {/* 4. DATA STORAGE */}
                    {section === 'storage' && (
                        <div className="cf-card p-5 space-y-3 text-xs">
                            <h2 className="text-base font-extrabold m-0">Local Data Storage</h2>
                            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Storage Accessible</div>
                                    <div className="font-bold mt-0.5">{props.systemHealth.storage_accessible ? 'Healthy' : 'Unavailable'}</div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Free Disk Space</div>
                                    <div className="font-bold mt-0.5 font-mono tabular-nums">
                                        {v19?.dual_engine_health?.disk_free_mb ? `${Math.round(v19.dual_engine_health.disk_free_mb / 1024)} GB` : '—'}
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Protected Research Memory</div>
                                    <div className="font-bold mt-0.5 tabular-nums">{props.overview.memory_entries_total} records</div>
                                </div>
                            </div>
                            <p className="m-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                All checkpoints use bounded atomic replacement on Windows NTFS. Sealed holdout archives (&gt;= 2026-09-28 UTC) and 2,721 quarantined observations stay strictly protected.
                            </p>
                        </div>
                    )}

                    {/* 5. APPEARANCE + SIMPLE / ADVANCED MODE (Section 15) */}
                    {section === 'appearance' && (
                        <div className="cf-card p-5 space-y-4 text-xs">
                            <h2 className="text-base font-extrabold m-0">Appearance &amp; Complexity Mode</h2>

                            <div>
                                <div className="font-bold mb-2">Color Theme</div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                    <button
                                        type="button"
                                        onClick={() => onSetTheme('light')}
                                        aria-pressed={theme === 'light'}
                                        className="rounded-xl border p-3.5 text-left cursor-pointer"
                                        style={{
                                            background: '#FAF9F3',
                                            color: '#1E2923',
                                            borderColor: theme === 'light' ? '#124C37' : '#D7DBCF',
                                            borderWidth: theme === 'light' ? 2 : 1,
                                        }}
                                    >
                                        <div className="font-extrabold">Light Editorial (Default)</div>
                                        <div className="mt-0.5 text-[11px] opacity-80">Warm ivory paper (#FAF9F3) &amp; forest pine (#124C37).</div>
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => onSetTheme('dark')}
                                        aria-pressed={theme === 'dark'}
                                        className="rounded-xl border p-3.5 text-left cursor-pointer"
                                        style={{
                                            background: '#141F1A',
                                            color: '#FCF8ED',
                                            borderColor: theme === 'dark' ? '#A9DFB9' : '#33463C',
                                            borderWidth: theme === 'dark' ? 2 : 1,
                                        }}
                                    >
                                        <div className="font-extrabold">Deep Pine Dark</div>
                                        <div className="mt-0.5 text-[11px] opacity-80">Deep pine forest (#141F1A) &amp; soft mint (#A9DFB9).</div>
                                    </button>
                                </div>
                            </div>

                            <div>
                                <div className="font-bold mb-2">Presentation Mode</div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                    <button
                                        type="button"
                                        onClick={() => onSetUiMode('simple')}
                                        aria-pressed={uiMode === 'simple'}
                                        className="cf-card-soft p-3.5 text-left cursor-pointer"
                                        style={{ borderColor: uiMode === 'simple' ? 'var(--accent)' : 'var(--border-subtle)', borderWidth: uiMode === 'simple' ? 2 : 1 }}
                                    >
                                        <div className="font-extrabold">Simple Mode (Default)</div>
                                        <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            Clean trader-first workspace hiding low-level engineering IDs while keeping every safety alert visible.
                                        </div>
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => onSetUiMode('advanced')}
                                        aria-pressed={uiMode === 'advanced'}
                                        className="cf-card-soft p-3.5 text-left cursor-pointer"
                                        style={{ borderColor: uiMode === 'advanced' ? 'var(--accent)' : 'var(--border-subtle)', borderWidth: uiMode === 'advanced' ? 2 : 1 }}
                                    >
                                        <div className="font-extrabold">Advanced Mode</div>
                                        <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            Exposes boot IDs, clock diagnostics, gate matrices, and raw identifiers. Never grants additional execution authority.
                                        </div>
                                    </button>
                                </div>
                            </div>
                        </div>
                    )}

                    {/* 6. SYSTEM HEALTH */}
                    {section === 'health' && (
                        <div className="cf-card p-5 space-y-3 text-xs">
                            <div className="flex items-center justify-between gap-2">
                                <h2 className="text-base font-extrabold m-0">System Health</h2>
                                <button type="button" onClick={onRefresh} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">
                                    Refresh Health
                                </button>
                            </div>
                            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                                {[
                                    ['Local Database', props.systemHealth.database_connected ? 'Connected' : 'Offline', props.systemHealth.database_connected],
                                    ['Python Research Engine', props.systemHealth.python_venv_available ? 'Ready' : 'Unavailable', props.systemHealth.python_venv_available],
                                    ['MetaTrader 5 Bridge', bridge?.heartbeat_fresh ? 'Fresh Heartbeat' : 'Waiting for MT5', Boolean(bridge?.heartbeat_fresh)],
                                    ['Windows Clock Integrity', clock?.gate_passed ? 'Verified' : 'Sync Required', Boolean(clock?.gate_passed)],
                                    ['Workstation Memory', v19?.resource_guard?.ram_used_pct ? `${v19.resource_guard.ram_used_pct}% (${v19.resource_guard.pressure_level})` : 'Monitored', v19?.resource_guard?.pressure_level !== 'critical'],
                                    ['Real-Money Guard', 'Permanently Disabled', true],
                                ].map(([k, v, ok]) => (
                                    <div key={String(k)} className="cf-card-soft p-3">
                                        <div style={{ color: 'var(--text-muted)' }}>{String(k)}</div>
                                        <div className="mt-1 flex items-center justify-between gap-1">
                                            <strong style={{ color: 'var(--text-primary)' }}>{String(v)}</strong>
                                            <StatusBadge label={ok ? 'OK' : 'Check'} tone={ok ? 'success' : 'warning'} compact />
                                        </div>
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}

                    {/* 7. ADVANCED DIAGNOSTICS (Houses all technical gates, clock checks, IPC, boot ID, audit trail) */}
                    {section === 'diagnostics' && (
                        <div className="space-y-4 text-xs">
                            <div className="cf-card p-5 space-y-3">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <h2 className="text-base font-extrabold m-0">Advanced Diagnostics</h2>
                                    <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        Release V{v19?.version ?? '2.1.0'} · Localhost 127.0.0.1 only
                                    </span>
                                </div>

                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 font-mono text-[11px]">
                                    <div className="cf-card-soft p-3">
                                        <div className="font-sans font-bold mb-1">Bridge &amp; IPC Identity</div>
                                        <div>Protocol: {bridge?.protocol_version ?? '—'}</div>
                                        <div>EA Version: {bridge?.ea_version ?? '—'}</div>
                                        <div>EA Boot ID: {bridge?.ea_boot_id ?? 'none'}</div>
                                        <div>Current Boot Handshake: {String(bridge?.ipc_handshake_verified ?? false)}</div>
                                    </div>
                                    <div className="cf-card-soft p-3">
                                        <div className="font-sans font-bold mb-1">Engine A / B &amp; Storage Reliability</div>
                                        <div>Engine A: {v19?.engine_a_lifecycle?.lifecycle_state ?? 'STOPPED'}</div>
                                        <div>Engine B: {v19?.engine_b_runtime?.workload_state ?? 'IDLE'}</div>
                                        <div>NTFS Retries: {v19?.storage_reliability?.atomic_replace_retries_total ?? 0}</div>
                                        <div>Active Grants: {v19?.grants?.active_count ?? 0}</div>
                                    </div>
                                </div>

                                {/* 10 Phase 18 Activation Gates */}
                                <TechnicalDetails summary={`Activation Gates (${readiness?.passed_count ?? 0}/${readiness?.total_gates ?? 10} passed)`} defaultOpen>
                                    <div className="space-y-1.5 mt-2">
                                        {(readiness?.gates_detailed ?? []).map((g) => (
                                            <div key={g.id} className="flex items-center justify-between gap-2 border-b pb-1" style={{ borderColor: 'var(--border-subtle)' }}>
                                                <span>{g.gate_number}. {g.human_name}</span>
                                                <StatusBadge label={g.status} tone={g.status === 'pass' ? 'success' : 'warning'} compact />
                                            </div>
                                        ))}
                                    </div>
                                </TechnicalDetails>

                                {/* 10 Clock Integrity Checks */}
                                <TechnicalDetails summary={`Clock Integrity Checks (${(clock?.checks_detailed ?? []).filter((c) => c.status === 'pass').length}/10 passed)`}>
                                    <div className="space-y-1.5 mt-2">
                                        {(clock?.checks_detailed ?? []).map((c) => (
                                            <div key={c.id} className="flex items-center justify-between gap-2 border-b pb-1" style={{ borderColor: 'var(--border-subtle)' }}>
                                                <span>{c.human_name}</span>
                                                <StatusBadge label={c.status} tone={c.status === 'pass' ? 'success' : 'warning'} compact />
                                            </div>
                                        ))}
                                    </div>
                                </TechnicalDetails>

                                {/* Experiment 3 18-Gate Readiness */}
                                {(genesisIii?.experiment3_18_gates?.length ?? 0) > 0 && (
                                    <TechnicalDetails summary={`Experiment 3 Readiness (${genesisIii?.experiment3_readiness?.gates_passed_of_17_operational ?? 0}/17 operational gates)`}>
                                        <div className="space-y-1.5 mt-2">
                                            {(genesisIii?.experiment3_18_gates ?? []).map((g) => (
                                                <div key={g.gate_id} className="flex items-center justify-between gap-2 border-b pb-1" style={{ borderColor: 'var(--border-subtle)' }}>
                                                    <span><strong>{g.gate_id}</strong> · {g.requirement}</span>
                                                    <StatusBadge label={g.status} tone={g.status === 'PASS' ? 'success' : 'warning'} compact />
                                                </div>
                                            ))}
                                        </div>
                                    </TechnicalDetails>
                                )}

                                {/* Durable Audit Trail */}
                                <TechnicalDetails summary={`Audit Trail (${props.auditEvents.length} recent events)`}>
                                    <div className="space-y-1.5 mt-2 max-h-64 overflow-y-auto font-mono text-[11px]">
                                        {props.auditEvents.slice(0, 30).map((ev) => (
                                            <div key={ev.uuid} className="flex items-center justify-between gap-2 border-b pb-1" style={{ borderColor: 'var(--border-subtle)' }}>
                                                <span className="truncate">{ev.event_type}</span>
                                                <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                                                    {ev.occurred_at?.slice(0, 19) ?? ''}
                                                </span>
                                            </div>
                                        ))}
                                    </div>
                                </TechnicalDetails>
                            </div>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
