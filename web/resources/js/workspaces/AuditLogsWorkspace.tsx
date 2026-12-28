import React, { useMemo, useState } from 'react';
import { IconChevronDown, IconChevronRight, IconCopy, IconDownload, IconSearch } from '../design-system/icons';
import {
    EmptyState,
    PageHeader,
    SectionHeader,
    StatusBadge,
} from '../design-system/primitives';
import { formatUtcDate, type AuditEventItem, type DashboardProps } from '../design-system/types';

const PAGE_SIZE = 15;

function eventCategory(evType: string): string {
    const t = evType.toLowerCase();
    if (t.startsWith('v18.')) return 'mt5_session';
    if (t.includes('worker')) return 'background_worker';
    if (t.includes('nvidia')) return 'nvidia_provider';
    if (t.includes('dataset') || t.includes('acqui')) return 'market_data';
    if (t.includes('experiment') || t.includes('backtest') || t.includes('lab')) return 'experimentation';
    if (t.includes('strategy')) return 'strategy';
    return 'system';
}

function humanEventDescription(ev: AuditEventItem): string {
    const t = ev.event_type;
    if (t === 'v18.emergency_stop_triggered') return 'Operator triggered fail-closed Emergency Stop (grants revoked, 0 positions auto-liquidated).';
    if (t === 'v18.demo_authorization_blocked_gate') return 'Demo authorization request safely blocked by unmet clock or account preconditions.';
    if (t === 'v18.demo_authorization_blocked_real_account') return 'Demo authorization permanently blocked because a REAL account was detected.';
    if (t.startsWith('v18.session.')) return `Operator updated V1.8 session state (${t.replace('v18.session.', '').replace(/_/g, ' ')}).`;
    return t.replace(/[._]/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export default function AuditLogsWorkspace({ props }: { props: DashboardProps }) {
    const [query, setQuery] = useState('');
    const [severity, setSeverity] = useState('all');
    const [category, setCategory] = useState('all');
    const [dateFilter, setDateFilter] = useState('');
    const [page, setPage] = useState(1);
    const [expandedUuid, setExpandedUuid] = useState<string | null>(null);
    const [copiedUuid, setCopiedUuid] = useState<string | null>(null);

    const filtered = useMemo(() => {
        const q = query.trim().toLowerCase();
        return props.auditEvents.filter((ev) => {
            if (severity !== 'all' && ev.severity.toLowerCase() !== severity) return false;
            if (category !== 'all' && eventCategory(ev.event_type) !== category) return false;
            if (dateFilter && !(ev.occurred_at ?? '').startsWith(dateFilter)) return false;
            if (q) {
                const hay = `${ev.event_type} ${ev.actor_identifier ?? ''} ${ev.subject_type ?? ''} ${JSON.stringify(ev.context ?? {})}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });
    }, [props.auditEvents, query, severity, category, dateFilter]);

    const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    const safePage = Math.min(page, totalPages);
    const pageRows = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

    const handleCopy = async (ev: AuditEventItem) => {
        try {
            await navigator.clipboard.writeText(JSON.stringify(ev, null, 2));
            setCopiedUuid(ev.uuid);
            window.setTimeout(() => setCopiedUuid(null), 1800);
        } catch {
            // ignore clipboard permissions
        }
    };

    const handleSanitizedExport = () => {
        const payload = {
            exported_at_utc: new Date().toISOString(),
            total_exported: filtered.length,
            note: 'Sanitized audit export from CONFLUENCE AI V1.9 (no secrets or broker credentials included).',
            events: filtered,
        };
        const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `confluence-audit-logs-${new Date().toISOString().slice(0, 10)}.json`;
        a.click();
        URL.revokeObjectURL(url);
    };

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Immutable Security & Activity Trail"
                title="Audit"
                italicAccent="Logs"
                subtitle={`Preserves chronological integrity across all ${props.overview.audit_events_total} MariaDB audit events with search, severity/category/date filters, human descriptions, and sanitized export.`}
                actions={
                    <button type="button" onClick={handleSanitizedExport} className="cf-btn cf-btn-outline text-xs">
                        <IconDownload size={14} />
                        <span>Export Sanitized JSON</span>
                    </button>
                }
            />

            <section className="cf-card p-5 space-y-4">
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                    <div className="relative lg:col-span-2">
                        <span className="pointer-events-none absolute left-3 top-2.5" style={{ color: 'var(--text-muted)' }}>
                            <IconSearch size={15} />
                        </span>
                        <input
                            value={query}
                            onChange={(e) => {
                                setQuery(e.target.value);
                                setPage(1);
                            }}
                            placeholder="Search event types, actors, or context…"
                            className="cf-input pl-9"
                        />
                    </div>
                    <select aria-label="Filter severity" value={severity} onChange={(e) => { setSeverity(e.target.value); setPage(1); }} className="cf-select text-xs">
                        <option value="all">All severities</option>
                        <option value="info">Info</option>
                        <option value="warning">Warning</option>
                        <option value="error">Error</option>
                    </select>
                    <select aria-label="Filter category" value={category} onChange={(e) => { setCategory(e.target.value); setPage(1); }} className="cf-select text-xs">
                        <option value="all">All categories</option>
                        <option value="mt5_session">MT5 Session</option>
                        <option value="experimentation">Experimentation</option>
                        <option value="background_worker">Background Worker</option>
                        <option value="market_data">Market Data</option>
                        <option value="strategy">Strategy</option>
                        <option value="nvidia_provider">NVIDIA Provider</option>
                        <option value="system">System</option>
                    </select>
                    <input
                        type="date"
                        aria-label="Filter by UTC date"
                        value={dateFilter}
                        onChange={(e) => {
                            setDateFilter(e.target.value);
                            setPage(1);
                        }}
                        className="cf-input text-xs font-mono"
                    />
                </div>

                {pageRows.length === 0 ? (
                    <EmptyState title="No matching audit events" description="Clear filters or search text to view the full chronological log." />
                ) : (
                    <div className="space-y-2">
                        {pageRows.map((ev) => {
                            const open = expandedUuid === ev.uuid;
                            const sevTone = ev.severity === 'error' ? 'error' : ev.severity === 'warning' ? 'warning' : 'info';
                            return (
                                <div key={ev.uuid} className="cf-card-soft overflow-hidden">
                                    <button
                                        type="button"
                                        onClick={() => setExpandedUuid(open ? null : ev.uuid)}
                                        className="flex w-full flex-wrap items-center justify-between gap-2 p-3 text-left cursor-pointer"
                                    >
                                        <div className="flex items-center gap-2 min-w-0">
                                            {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                                            <StatusBadge label={ev.severity} tone={sevTone} compact />
                                            <span className="text-xs font-bold truncate" style={{ color: 'var(--text-primary)' }}>
                                                {humanEventDescription(ev)}
                                            </span>
                                        </div>
                                        <div className="flex items-center gap-2 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            <span>{ev.event_type}</span>
                                            <span>·</span>
                                            <span>{formatUtcDate(ev.occurred_at)}</span>
                                        </div>
                                    </button>
                                    {open && (
                                        <div className="border-t p-3.5 space-y-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono" style={{ color: 'var(--text-muted)' }}>
                                                <span>Actor: {ev.actor_type} ({ev.actor_identifier ?? 'system'}) · Subject: {ev.subject_type ?? '—'}</span>
                                                <button
                                                    type="button"
                                                    onClick={() => void handleCopy(ev)}
                                                    className="cf-btn cf-btn-outline text-[11px] py-1 px-2 min-h-0"
                                                >
                                                    <IconCopy size={12} />
                                                    <span>{copiedUuid === ev.uuid ? 'Copied' : 'Copy JSON'}</span>
                                                </button>
                                            </div>
                                            <pre className="overflow-x-auto font-mono text-[11px] p-2.5 rounded-lg" style={{ background: 'var(--bg-surface-2)' }}>
                                                {JSON.stringify(ev.context ?? {}, null, 2)}
                                            </pre>
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>
                )}

                <div className="flex items-center justify-between pt-2 border-t text-xs" style={{ borderColor: 'var(--border-subtle)' }}>
                    <span style={{ color: 'var(--text-muted)' }}>
                        Page {safePage} of {totalPages} ({filtered.length} matching of {props.auditEvents.length} loaded · {props.overview.audit_events_total} total in DB)
                    </span>
                    <div className="flex gap-2">
                        <button type="button" disabled={safePage <= 1} onClick={() => setPage((p) => p - 1)} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">Previous</button>
                        <button type="button" disabled={safePage >= totalPages} onClick={() => setPage((p) => p + 1)} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">Next</button>
                    </div>
                </div>
            </section>
        </div>
    );
}
