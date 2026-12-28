import React from 'react';
import { IconLock, IconMoon, IconSun } from '../design-system/icons';
import { PageHeader, SectionHeader, StatusBadge } from '../design-system/primitives';
import type { DashboardProps, ThemeMode, V19StatusPayload } from '../design-system/types';

export default function SettingsWorkspace({
    theme,
    onSetTheme,
    props,
    v19,
}: {
    theme: ThemeMode;
    onSetTheme: (t: ThemeMode) => void;
    props: DashboardProps;
    v19: V19StatusPayload | null;
}) {
    const nim = props.labState.nvidia_nim;
    const policy = props.labState.worker.budget?.policy;
    const bridge = v19?.mql5_bridge;

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Local Configuration & Governance"
                title="Workspace"
                italicAccent="Settings"
                subtitle="Appearance, MT5 bridge provenance, provider governance, resource caps, and local storage metadata. Secrets and execution-bypass toggles are strictly excluded."
            />

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                {/* 1. Appearance */}
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="1. Appearance & Dorillo Brand Theme"
                        subtitle="Default editorial warm paper palette harmonized with Dorillo Portfolio, plus Deep Pine dark mode persisted locally."
                    />
                    <div className="grid grid-cols-2 gap-3">
                        <button
                            type="button"
                            onClick={() => onSetTheme('light')}
                            className="cf-card-soft p-4 text-left transition cursor-pointer"
                            style={{ borderColor: theme === 'light' ? 'var(--accent)' : undefined }}
                        >
                            <div className="flex items-center justify-between">
                                <IconSun size={18} />
                                {theme === 'light' && <StatusBadge label="Active" tone="success" compact />}
                            </div>
                            <div className="mt-2 text-sm font-bold">Warm Editorial Paper</div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>#FAF9F3 · Forest #124C37 (Portfolio Default)</div>
                        </button>
                        <button
                            type="button"
                            onClick={() => onSetTheme('dark')}
                            className="cf-card-soft p-4 text-left transition cursor-pointer"
                            style={{ borderColor: theme === 'dark' ? 'var(--accent)' : undefined }}
                        >
                            <div className="flex items-center justify-between">
                                <IconMoon size={18} />
                                {theme === 'dark' && <StatusBadge label="Active" tone="success" compact />}
                            </div>
                            <div className="mt-2 text-sm font-bold">Deep Pine Night</div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>#141F1A · Cream #FCF8ED · Mint #A9DFB9</div>
                        </button>
                    </div>
                </section>

                {/* 2. Application Preferences */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="2. Application & Performance Preferences"
                        subtitle="Tuned for local Windows 11 (~16 GB RAM) with visibility-aware polling and reduced-motion support."
                    />
                    <dl className="space-y-2 text-xs">
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Active Tab Polling</dt>
                            <dd className="font-mono font-semibold">4.5s (non-overlapping, abortable)</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Hidden Tab Polling</dt>
                            <dd className="font-mono font-semibold">20s (backend engines unaffected)</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Sidebar Collapse State</dt>
                            <dd className="font-mono font-semibold">Persisted in localStorage</dd>
                        </div>
                        <div className="flex justify-between">
                            <dt style={{ color: 'var(--text-muted)' }}>Reduced Motion</dt>
                            <dd className="font-mono font-semibold">Honors OS prefers-reduced-motion</dd>
                        </div>
                    </dl>
                </section>

                {/* 3. MT5 Integration */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="3. MetaTrader 5 Integration"
                        subtitle="Zero-DLL local filesystem HMAC-SHA256 bridge. Bridge secret key is never exposed in UI or API payloads."
                    />
                    <dl className="space-y-2 text-xs">
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Bridge Protocol</dt>
                            <dd className="font-mono font-semibold">{bridge?.protocol_version ?? 'confluence-mt5-bridge-v1.8.2'}</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Compiled EX5 Binary</dt>
                            <dd className="font-mono font-semibold">{bridge?.compiled_ex5_present ? `${bridge.compiled_ex5_bytes.toLocaleString()} bytes` : 'Missing'}</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>DLL Imports</dt>
                            <dd className="font-mono font-semibold">Disabled (Zero DLL)</dd>
                        </div>
                        <div className="flex justify-between">
                            <dt style={{ color: 'var(--text-muted)' }}>EA Execution Flag</dt>
                            <dd><StatusBadge label={v19?.account.expert_trade_allowed ? 'Enabled in MT5' : 'Disabled (Safe Default)'} tone={v19?.account.expert_trade_allowed ? 'warning' : 'success'} compact /></dd>
                        </div>
                    </dl>
                </section>

                {/* 4. Research Provider */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="4. Research AI Provider"
                        subtitle="Server-side environment configuration only. API keys are never transmitted to the browser."
                    />
                    <dl className="space-y-2 text-xs">
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Default Provider</dt>
                            <dd className="font-mono font-semibold">{props.labState.default_provider}</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Verified NVIDIA Model</dt>
                            <dd className="font-mono font-semibold">{nim.default_model}</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>NVIDIA API Key</dt>
                            <dd><StatusBadge label={nim.api_key_configured ? 'Configured Server-Side (Redacted)' : 'Not Set'} tone={nim.api_key_configured ? 'brand' : 'neutral'} compact /></dd>
                        </div>
                        <div className="flex justify-between">
                            <dt style={{ color: 'var(--text-muted)' }}>Gateway Base URL</dt>
                            <dd className="font-mono text-[11px]">{nim.base_url}</dd>
                        </div>
                    </dl>
                </section>

                {/* 5. Resource Limits */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="5. Enforced Resource & Budget Limits"
                        subtitle="Shared Budget Ledger enforces strict hard caps across all manual and background runs."
                    />
                    <dl className="space-y-2 text-xs font-mono">
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt className="font-sans" style={{ color: 'var(--text-muted)' }}>Enforced Daily API Requests</dt>
                            <dd className="font-bold">{policy?.daily_api_request_limit ?? 50} req/day (env ceiling: {nim.daily_request_budget})</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt className="font-sans" style={{ color: 'var(--text-muted)' }}>Enforced Daily Token Limit</dt>
                            <dd className="font-bold">{(policy?.daily_token_limit ?? 60000).toLocaleString()} tok/day (env ceiling: {nim.daily_token_budget.toLocaleString()})</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt className="font-sans" style={{ color: 'var(--text-muted)' }}>Automatic External Retries</dt>
                            <dd className="font-bold">{policy?.automatic_external_retries ?? 0} (Zero-retry safeguard)</dd>
                        </div>
                        <div className="flex justify-between">
                            <dt className="font-sans" style={{ color: 'var(--text-muted)' }}>Max Job Wall Deadline</dt>
                            <dd className="font-bold">{policy?.max_job_duration_seconds ?? 660}s</dd>
                        </div>
                    </dl>
                </section>

                {/* 6 & 7. Local Storage + Startup & Recovery */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="6 & 7. Local Storage, Startup & Recovery"
                        subtitle="Local-first Windows architecture — no cloud migration or external database required."
                    />
                    <dl className="space-y-2 text-xs">
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Persistent Data Root</dt>
                            <dd className="font-mono font-semibold">{props.systemHealth.data_root}</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Windows Auto-Startup</dt>
                            <dd className="font-semibold">Disabled by default (manual supervisor scripts)</dd>
                        </div>
                        <div className="flex justify-between">
                            <dt style={{ color: 'var(--text-muted)' }}>Restart Grant Policy</dt>
                            <dd className="font-semibold">All prior-boot execution grants auto-revoked</dd>
                        </div>
                    </dl>
                </section>

                {/* 8. Execution Governance */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="8. Execution Governance (Non-Bypassable)"
                        subtitle="No UI toggle can bypass clock integrity, account verification, or scoped grant authorization."
                    />
                    <div className="cf-card-soft p-3.5 text-xs space-y-1.5">
                        <div className="flex items-center gap-2 font-bold" style={{ color: 'var(--error)' }}>
                            <IconLock size={14} /> Real-Money Broker Execution: Permanently Prohibited
                        </div>
                        <p style={{ color: 'var(--text-secondary)' }}>
                            Native MT5 demo execution requires passing all ten Phase 18 activation gates, explicit operator approval,
                            and matching `account_fingerprint` + `ea_boot_id` + single-instance lock.
                        </p>
                    </div>
                </section>

                {/* 9. About & Version Information */}
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="9. About CONFLUENCE AI"
                        subtitle="Imagine. Plan. Build."
                    />
                    <dl className="space-y-2 text-xs">
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Workspace Version</dt>
                            <dd className="font-mono font-bold">V1.9.0 — Unified Intelligence Workspace</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>Project Owner</dt>
                            <dd className="font-semibold">Ivan Lee Dorillo</dd>
                        </div>
                        <div className="flex justify-between border-b pb-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                            <dt style={{ color: 'var(--text-muted)' }}>License</dt>
                            <dd className="font-mono">Apache-2.0 Open Source</dd>
                        </div>
                        <div className="flex justify-between">
                            <dt style={{ color: 'var(--text-muted)' }}>Design System Family</dt>
                            <dd className="font-semibold" style={{ color: 'var(--accent)' }}>Dorillo Portfolio Harmonized</dd>
                        </div>
                    </dl>
                </section>
            </div>
        </div>
    );
}
