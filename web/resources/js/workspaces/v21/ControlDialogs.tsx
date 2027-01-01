import React, { useEffect, useState } from 'react';
import { IconCheck, IconClock, IconFlask, IconLock, IconShield, IconX } from '../../design-system/icons';
import { StatusBadge } from '../../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type V19JournalEntry,
    type V212ResearchSessionReport,
    type V21TraderWorkspacePayload,
} from '../../design-system/types';

const MAX_RESEARCH_OBJECTIVE_CHARS = 5000;

export function StartResearchDialog({
    open,
    busy,
    onClose,
    onStart,
}: {
    open: boolean;
    busy: boolean;
    onClose: () => void;
    onStart: (payload: {
        objective: string;
        preset: 'quick' | 'standard' | 'deep' | 'extended' | 'custom';
        custom_minutes?: number;
        provider: 'local_deterministic' | 'nvidia_nim';
        historical_period: string;
        strategy_scope: string;
    }) => Promise<void>;
}) {
    const [objective, setObjective] = useState('Evaluate XAUUSD H1/M15 breakout & structure rules under 1.5x cost stress');
    const [preset, setPreset] = useState<'quick' | 'standard' | 'deep' | 'extended' | 'custom'>('standard');
    const [customMinutes, setCustomMinutes] = useState(20);
    const [provider, setProvider] = useState<'local_deterministic' | 'nvidia_nim'>('local_deterministic');
    const [historicalPeriod, setHistoricalPeriod] = useState('Pre-exposure XAUUSD training & validation (<= 2026-09-28 UTC)');
    const [strategyScope, setStrategyScope] = useState('XAUUSD approved deterministic strategy templates');

    useEffect(() => {
        if (!open) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [open, onClose]);

    if (!open) return null;

    const presets: Array<{ key: 'quick' | 'standard' | 'deep' | 'extended' | 'custom'; label: string; mins: string }> = [
        { key: 'quick', label: 'Quick', mins: '5 min' },
        { key: 'standard', label: 'Standard', mins: '15 min' },
        { key: 'deep', label: 'Deep', mins: '30 min' },
        { key: 'extended', label: 'Extended', mins: '60 min' },
        { key: 'custom', label: 'Custom', mins: '1–120m' },
    ];

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center p-4"
            style={{ background: 'rgba(14, 24, 19, 0.56)', backdropFilter: 'blur(3px)' }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="start-research-title"
        >
            <div className="cf-card w-full max-w-xl p-5 sm:p-6 max-h-[90vh] overflow-y-auto" style={{ boxShadow: 'var(--shadow-elevated)' }}>
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <span className="eyebrow-rule">AI Laboratory</span>
                        <h2 id="start-research-title" className="font-editorial text-2xl mt-1" style={{ color: 'var(--text-primary)' }}>
                            Start AI Research
                        </h2>
                    </div>
                    <button type="button" onClick={onClose} aria-label="Close Start Research dialog" className="cf-btn cf-btn-ghost p-1.5 min-h-0">
                        <IconX size={16} />
                    </button>
                </div>

                <div className="mt-4 space-y-4 text-xs">
                    <div>
                        <div className="flex items-center justify-between gap-2 mb-1">
                            <label htmlFor="res-objective" className="block font-bold" style={{ color: 'var(--text-primary)' }}>
                                Research objective
                            </label>
                            <span
                                id="res-objective-counter"
                                aria-live="polite"
                                className="font-mono text-[11px] tabular-nums"
                                style={{
                                    color:
                                        objective.length >= MAX_RESEARCH_OBJECTIVE_CHARS
                                            ? 'var(--warning)'
                                            : objective.length >= MAX_RESEARCH_OBJECTIVE_CHARS * 0.9
                                            ? 'var(--warning)'
                                            : 'var(--text-muted)',
                                }}
                            >
                                {objective.length.toLocaleString()} / {MAX_RESEARCH_OBJECTIVE_CHARS.toLocaleString()}
                            </span>
                        </div>
                        <textarea
                            id="res-objective"
                            rows={6}
                            value={objective}
                            onChange={(e) => setObjective(e.target.value)}
                            maxLength={MAX_RESEARCH_OBJECTIVE_CHARS}
                            aria-describedby="res-objective-counter res-objective-help"
                            placeholder="Describe the research objective, hypotheses to test, cost-stress focus, or failure modes to investigate…"
                            className="w-full rounded-lg border px-3 py-2 text-sm leading-relaxed resize-y overflow-y-auto whitespace-pre-wrap break-words min-h-[8.5rem] max-h-72"
                            style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                        />
                        <p id="res-objective-help" className="mt-1 mb-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            Paragraphs and line breaks are preserved verbatim in the session manifest and report. Local Deterministic mode plans evaluations using structured scope filters and eligible historical memory (it does not interpret unrestricted prose like an LLM).
                        </p>
                    </div>

                    <div>
                        <div className="font-bold mb-1.5" style={{ color: 'var(--text-primary)' }}>
                            Maximum duration preset
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-5 gap-1.5">
                            {presets.map((p) => {
                                const active = preset === p.key;
                                return (
                                    <button
                                        key={p.key}
                                        type="button"
                                        onClick={() => setPreset(p.key)}
                                        aria-pressed={active}
                                        className="rounded-lg border px-2.5 py-2 text-left transition cursor-pointer"
                                        style={{
                                            background: active ? 'var(--accent-soft)' : 'var(--bg-surface-2)',
                                            borderColor: active ? 'var(--accent)' : 'var(--border-subtle)',
                                            color: active ? 'var(--accent)' : 'var(--text-secondary)',
                                        }}
                                    >
                                        <div className="font-bold text-xs">{p.label}</div>
                                        <div className="text-[11px] opacity-85">{p.mins}</div>
                                    </button>
                                );
                            })}
                        </div>
                        {preset === 'custom' && (
                            <div className="mt-2 flex items-center gap-2">
                                <label htmlFor="res-custom-mins" style={{ color: 'var(--text-secondary)' }}>
                                    Custom duration (minutes, 1–120):
                                </label>
                                <input
                                    id="res-custom-mins"
                                    type="number"
                                    min={1}
                                    max={120}
                                    value={customMinutes}
                                    onChange={(e) => setCustomMinutes(Math.max(1, Math.min(120, Number(e.target.value) || 5)))}
                                    className="w-24 rounded-lg border px-2.5 py-1.5 font-mono text-xs"
                                    style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                                />
                            </div>
                        )}
                        <p className="mt-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            Presets set the maximum runtime — sessions finish early once all planned evaluations complete, or checkpoint safely at the deadline. Qualification thresholds never weaken.
                        </p>
                    </div>

                    <div>
                        <div className="font-bold mb-1.5" style={{ color: 'var(--text-primary)' }}>
                            Research provider
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                            <button
                                type="button"
                                onClick={() => setProvider('local_deterministic')}
                                aria-pressed={provider === 'local_deterministic'}
                                className="rounded-lg border p-3 text-left cursor-pointer"
                                style={{
                                    background: provider === 'local_deterministic' ? 'var(--accent-soft)' : 'var(--bg-surface-2)',
                                    borderColor: provider === 'local_deterministic' ? 'var(--accent)' : 'var(--border-subtle)',
                                }}
                            >
                                <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Local Deterministic (Default)</div>
                                <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Runs 100% locally. Zero external API requests or token cost.
                                </div>
                            </button>
                            <button
                                type="button"
                                onClick={() => setProvider('nvidia_nim')}
                                aria-pressed={provider === 'nvidia_nim'}
                                className="rounded-lg border p-3 text-left cursor-pointer"
                                style={{
                                    background: provider === 'nvidia_nim' ? 'var(--warning-bg)' : 'var(--bg-surface-2)',
                                    borderColor: provider === 'nvidia_nim' ? 'var(--warning-border)' : 'var(--border-subtle)',
                                }}
                            >
                                <div className="font-bold" style={{ color: 'var(--text-primary)' }}>NVIDIA NIM (Separate Grant Required)</div>
                                <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Blocked unless an explicit scoped external grant &amp; token budget are authorized.
                                </div>
                            </button>
                        </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div>
                            <label htmlFor="res-period" className="block font-bold mb-1" style={{ color: 'var(--text-primary)' }}>
                                Historical period
                            </label>
                            <input
                                id="res-period"
                                value={historicalPeriod}
                                onChange={(e) => setHistoricalPeriod(e.target.value)}
                                className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                                style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                            />
                        </div>
                        <div>
                            <label htmlFor="res-scope" className="block font-bold mb-1" style={{ color: 'var(--text-primary)' }}>
                                Strategy scope
                            </label>
                            <input
                                id="res-scope"
                                value={strategyScope}
                                onChange={(e) => setStrategyScope(e.target.value)}
                                className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                                style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                            />
                        </div>
                    </div>

                    <div className="cf-card-soft p-3 grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px]">
                        <div>
                            <span className="font-bold" style={{ color: 'var(--text-primary)' }}>Permitted evidence: </span>
                            <span style={{ color: 'var(--text-secondary)' }}>Training &amp; validation only (sealed holdout locked)</span>
                        </div>
                        <div>
                            <span className="font-bold" style={{ color: 'var(--text-primary)' }}>Estimated workstation usage: </span>
                            <span style={{ color: 'var(--text-secondary)' }}>Bounded 1 concurrent worker, low RAM</span>
                        </div>
                    </div>
                </div>

                <div className="mt-5 flex justify-end gap-2">
                    <button type="button" onClick={onClose} className="cf-btn cf-btn-outline text-xs">
                        Cancel
                    </button>
                    <button
                        type="button"
                        disabled={busy}
                        onClick={async () => {
                            await onStart({
                                objective,
                                preset,
                                custom_minutes: preset === 'custom' ? customMinutes : undefined,
                                provider,
                                historical_period: historicalPeriod,
                                strategy_scope: strategyScope,
                            });
                            onClose();
                        }}
                        className="cf-btn cf-btn-primary text-xs font-bold"
                    >
                        <IconFlask size={14} />
                        <span>{busy ? 'Starting…' : 'Start Research Session'}</span>
                    </button>
                </div>
            </div>
        </div>
    );
}

export function AutoTradingRequirementsModal({
    open,
    onClose,
    autoTrading,
}: {
    open: boolean;
    onClose: () => void;
    autoTrading?: V21TraderWorkspacePayload['controls']['auto_trading'] | null;
}) {
    useEffect(() => {
        if (!open) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [open, onClose]);

    if (!open) return null;

    const reqs = autoTrading?.pending_requirements ?? [
        'No validated XAUUSD strategy is currently available.',
        'Authoritative MetaTrader 5 DEMO account verification required.',
        'Windows Time and broker clock integrity verification required.',
        'Explicit operator session review and signed grant required.',
    ];

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center p-4"
            style={{ background: 'rgba(14, 24, 19, 0.56)', backdropFilter: 'blur(3px)' }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="auto-trading-req-title"
        >
            <div className="cf-card w-full max-w-xl p-5 sm:p-6 max-h-[90vh] overflow-y-auto" style={{ boxShadow: 'var(--shadow-elevated)' }}>
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <span className="eyebrow-rule">Execution Safety Gate</span>
                        <h2 id="auto-trading-req-title" className="font-editorial text-2xl mt-1" style={{ color: 'var(--text-primary)' }}>
                            Auto Trading Requirements
                        </h2>
                    </div>
                    <button type="button" onClick={onClose} aria-label="Close Auto Trading requirements" className="cf-btn cf-btn-ghost p-1.5 min-h-0">
                        <IconX size={16} />
                    </button>
                </div>

                <div
                    className="mt-4 rounded-xl border p-3.5 text-xs"
                    style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}
                >
                    <div className="font-extrabold flex items-center gap-1.5">
                        <IconLock size={14} />
                        <span>Auto Trading — {autoTrading?.status_label ?? 'Unavailable'}</span>
                    </div>
                    <p className="mt-1 mb-0">{autoTrading?.primary_reason ?? 'No validated XAUUSD strategy is currently available.'}</p>
                </div>

                <div className="mt-4 grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
                    {[
                        ['Qualified strategy', autoTrading?.qualified_strategy ?? 'None validated'],
                        ['Account verification', autoTrading?.account_verified ? 'Verified DEMO' : autoTrading?.account_trade_mode ?? 'Not verified'],
                        ['Allocated capital', formatMoney(autoTrading?.allocated_capital_usd ?? 10000)],
                        ['Risk limit / trade', `${autoTrading?.risk_limit_pct ?? 0.5}%`],
                        ['Max session duration', `${Math.round((autoTrading?.session_duration_max_seconds ?? 900) / 60)} minutes`],
                        ['Max entries / session', `${autoTrading?.max_entries_default ?? 1}`],
                        ['Active grants', `${autoTrading?.active_grants_count ?? 0}`],
                        ['MT5 EA permission', autoTrading?.execution_permission_state === 'ENABLED' ? 'Enabled in MT5' : 'Disabled (Safe Default)'],
                        ['Real-money accounts', 'Permanently Prohibited'],
                    ].map(([k, v]) => (
                        <div key={k} className="cf-card-soft px-3 py-2">
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>{k}</div>
                            <div className="font-bold mt-0.5 tabular-nums" style={{ color: 'var(--text-primary)' }}>{v}</div>
                        </div>
                    ))}
                </div>

                <div className="mt-4">
                    <div className="text-xs font-bold mb-2" style={{ color: 'var(--text-primary)' }}>
                        Pending safety requirements ({reqs.length})
                    </div>
                    <ul className="space-y-1.5 text-xs">
                        {reqs.map((r, i) => (
                            <li key={i} className="cf-card-soft flex items-start gap-2 px-3 py-2">
                                <IconShield size={14} className="shrink-0 mt-0.5" />
                                <span style={{ color: 'var(--text-secondary)' }}>{r}</span>
                            </li>
                        ))}
                    </ul>
                </div>

                <p className="mt-4 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                    A single browser toggle can never bypass MetaTrader 5 permissions, signed grant validation, clock integrity, risk limits, or operator approval.
                </p>

                <div className="mt-4 flex justify-end">
                    <button type="button" onClick={onClose} className="cf-btn cf-btn-primary text-xs">
                        Understood
                    </button>
                </div>
            </div>
        </div>
    );
}

export function TradeExplanationDrawer({
    entry,
    onClose,
}: {
    entry: V19JournalEntry | null;
    onClose: () => void;
}) {
    useEffect(() => {
        if (!entry) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [entry, onClose]);

    if (!entry) return null;

    const isInfra = Boolean(entry.after_exit?.infrastructure_test_trade);
    const isManual = Boolean(entry.after_exit?.manual_intervention_status || entry.after_exit?.manually_modified);
    const netPnl = entry.after_exit?.net_realized_pnl ?? entry.after_exit?.net_pnl_after_costs ?? entry.after_exit?.realized_pnl;

    return (
        <div
            className="fixed inset-0 z-50 flex justify-end"
            style={{ background: 'rgba(14, 24, 19, 0.48)', backdropFilter: 'blur(2px)' }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="trade-drawer-title"
        >
            <button type="button" aria-label="Close trade explanation drawer" className="flex-1" onClick={onClose} />
            <div
                className="h-full w-full max-w-lg overflow-y-auto border-l p-5 sm:p-6"
                style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)', boxShadow: 'var(--shadow-elevated)' }}
            >
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-xs font-bold" style={{ color: 'var(--accent)' }}>{entry.symbol}</span>
                            <StatusBadge label={entry.before_entry.intended_direction} tone={entry.before_entry.intended_direction === 'BUY' ? 'success' : 'error'} compact />
                            {isInfra && <StatusBadge label="Infrastructure Demo Test" tone="warning" compact />}
                            {isManual && <StatusBadge label="Manually Modified" tone="info" compact />}
                        </div>
                        <h2 id="trade-drawer-title" className="font-editorial text-2xl mt-1" style={{ color: 'var(--text-primary)' }}>
                            Trade Explanation
                        </h2>
                    </div>
                    <button type="button" onClick={onClose} aria-label="Close drawer" className="cf-btn cf-btn-ghost p-1.5 min-h-0">
                        <IconX size={16} />
                    </button>
                </div>

                {isInfra && (
                    <div
                        className="mt-3 rounded-xl border p-3 text-xs"
                        style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}
                    >
                        <strong>Infrastructure Test Trade:</strong> This trade verified native MT5 order routing, protective stops, and manual override precedence. It is permanently excluded from autonomous trading statistics and research memory.
                    </div>
                )}

                <div className="mt-4 space-y-3 text-xs">
                    <div className="cf-card-soft p-3.5">
                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Why this trade was opened</div>
                        <p className="mt-1 mb-0 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                            {entry.before_entry.entry_rationale ?? entry.before_entry.rationale_summary ?? 'Recorded trade entry.'}
                        </p>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5">
                        {[
                            ['Strategy', entry.before_entry.strategy_version],
                            ['Planned risk', formatMoney(entry.before_entry.planned_risk_cash ?? entry.before_entry.planned_cash_risk)],
                            ['Entry price', String(entry.before_entry.planned_entry ?? entry.before_entry.planned_entry_price ?? '—')],
                            ['Volume', `${entry.before_entry.intended_volume ?? entry.before_entry.planned_volume ?? '—'} lots`],
                            ['Stop-loss', String(entry.before_entry.stop_loss ?? entry.before_entry.planned_stop_loss ?? '—')],
                            ['Take-profit', String(entry.before_entry.take_profit ?? entry.before_entry.planned_take_profit ?? '—')],
                            ['Closing price', String(entry.after_exit?.actual_closing_price ?? entry.after_exit?.exit_price ?? 'Open')],
                            ['Realized result', formatMoney(netPnl, true)],
                        ].map(([k, v]) => (
                            <div key={k} className="cf-card-soft px-3 py-2">
                                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>{k}</div>
                                <div className="font-bold mt-0.5 tabular-nums" style={{ color: 'var(--text-primary)' }}>{v}</div>
                            </div>
                        ))}
                    </div>

                    <div className="cf-card-soft p-3.5 space-y-2">
                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>What happened &amp; exit</div>
                        <div style={{ color: 'var(--text-secondary)' }}>
                            <strong>Manual intervention:</strong> {isManual ? 'Yes — you took control inside MetaTrader 5 and AI respected your levels.' : 'None detected.'}
                        </div>
                        <div style={{ color: 'var(--text-secondary)' }}>
                            <strong>Exit reason:</strong> {entry.after_exit?.exit_reason ? entry.after_exit.exit_reason.replace(/_/g, ' ') : 'Still open'}
                        </div>
                        <div style={{ color: 'var(--text-secondary)' }}>
                            <strong>Actual broker costs:</strong> Commission {formatMoney(entry.after_exit?.commission_cash ?? entry.after_exit?.commission ?? 0)} · Swap {formatMoney(entry.after_exit?.swap_financing_cash ?? entry.after_exit?.swap ?? 0)} · Fees {formatMoney(entry.after_exit?.broker_fee_cash ?? 0)}
                        </div>
                    </div>

                    <div className="cf-card-soft p-3.5 space-y-1.5">
                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Research memory eligibility</div>
                        <div className="flex items-center gap-1.5">
                            {entry.memory_eligible ? <IconCheck size={14} /> : <IconClock size={14} />}
                            <span style={{ color: 'var(--text-secondary)' }}>
                                {entry.memory_eligible ? 'Eligible for reviewed research memory' : 'Excluded from autonomous strategy memory'}
                            </span>
                        </div>
                        {entry.memory_ineligibility_reasons?.length > 0 && (
                            <ul className="list-disc pl-4 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                {entry.memory_ineligibility_reasons.map((r, i) => (
                                    <li key={i}>{r.replace(/_/g, ' ')}</li>
                                ))}
                            </ul>
                        )}
                    </div>

                    <div className="text-[11px] font-mono pt-1" style={{ color: 'var(--text-muted)' }}>
                        Journal ID: {entry.journal_id} · Session: {entry.session_id} · Class: {entry.record_class}
                    </div>
                </div>
            </div>
        </div>
    );
}

export function ResearchSessionReportModal({
    sessionId,
    onClose,
}: {
    sessionId: string | null;
    onClose: () => void;
}) {
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [report, setReport] = useState<V212ResearchSessionReport | null>(null);
    const [liveSession, setLiveSession] = useState<Record<string, unknown> | null>(null);

    useEffect(() => {
        if (!sessionId) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [sessionId, onClose]);

    useEffect(() => {
        if (!sessionId) {
            setReport(null);
            setLiveSession(null);
            setError(null);
            return;
        }
        let cancelled = false;
        setLoading(true);
        setError(null);
        fetch(`/api/v21/research/sessions/${encodeURIComponent(sessionId)}`, {
            headers: { Accept: 'application/json' },
            cache: 'no-store',
        })
            .then(async (res) => {
                const body = (await res.json()) as {
                    ok?: boolean;
                    report_ready?: boolean;
                    report?: V212ResearchSessionReport;
                    session?: Record<string, unknown>;
                    error?: string;
                };
                if (!res.ok || body.ok === false) {
                    throw new Error(body.error ?? `HTTP ${res.status}`);
                }
                if (!cancelled) {
                    setReport(body.report_ready && body.report ? body.report : null);
                    setLiveSession(!body.report_ready && body.session ? body.session : null);
                }
            })
            .catch((err) => {
                if (!cancelled) {
                    setError(err instanceof Error ? err.message : 'Unable to load research session report.');
                }
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        return () => {
            cancelled = true;
        };
    }, [sessionId]);

    if (!sessionId) return null;

    const statusTone = (st?: string): 'success' | 'warning' | 'error' | 'info' | 'neutral' => {
        const up = (st ?? '').toUpperCase();
        if (up === 'COMPLETED' || up === 'VALIDATION_CANDIDATE') return 'success';
        if (up === 'FAILED' || up === 'REJECTED') return 'error';
        if (up === 'PARTIAL' || up === 'INCONCLUSIVE' || up === 'PAUSED') return 'warning';
        if (up === 'RUNNING' || up === 'QUEUED' || up === 'REVIEWING') return 'info';
        return 'neutral';
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-5"
            style={{ background: 'rgba(14, 24, 19, 0.58)', backdropFilter: 'blur(3px)' }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="research-report-title"
        >
            <div
                className="cf-card w-full max-w-5xl max-h-[92vh] overflow-y-auto p-5 sm:p-6 space-y-5"
                style={{ boxShadow: 'var(--shadow-elevated)' }}
            >
                {(() => {
                    const fullObj = (report?.objective ?? (liveSession?.objective ? String(liveSession.objective) : '')).trim();
                    const firstLine = fullObj.split(/\r?\n/).find((ln) => ln.trim().length > 0)?.trim() ?? '';
                    const isLongOrMultiline = fullObj.includes('\n') || fullObj.length > 140;
                    const headingText = !fullObj
                        ? `Session ${sessionId}`
                        : isLongOrMultiline
                        ? firstLine.length > 120
                            ? `${firstLine.slice(0, 120)}…`
                            : firstLine
                        : fullObj;
                    return (
                        <>
                            <div className="flex items-start justify-between gap-3">
                                <div className="min-w-0">
                                    <span className="eyebrow-rule">Research Session Report</span>
                                    <h2 id="research-report-title" className="font-editorial text-2xl mt-1 m-0 break-words" style={{ color: 'var(--text-primary)' }}>
                                        {headingText}
                                    </h2>
                                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs font-mono" style={{ color: 'var(--text-muted)' }}>
                                        <span>ID: {sessionId}</span>
                                        {report && <StatusBadge label={report.status} tone={statusTone(report.status)} compact />}
                                        {!report && liveSession && (
                                            <StatusBadge label={String(liveSession.state ?? 'IN PROGRESS')} tone={statusTone(String(liveSession.state ?? ''))} compact />
                                        )}
                                    </div>
                                </div>
                                <button type="button" onClick={onClose} aria-label="Close session report" className="cf-btn cf-btn-ghost p-1.5 min-h-0">
                                    <IconX size={16} />
                                </button>
                            </div>
                            {fullObj && isLongOrMultiline && (
                                <div className="cf-card-soft p-3.5 space-y-1.5 text-xs">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                            Complete Research Objective
                                        </span>
                                        <span className="font-mono text-[11px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                                            {fullObj.length.toLocaleString()} chars
                                        </span>
                                    </div>
                                    <div
                                        data-testid="report-full-objective"
                                        className="whitespace-pre-wrap break-words leading-relaxed max-h-60 overflow-y-auto pr-1"
                                        style={{ color: 'var(--text-secondary)' }}
                                    >
                                        {fullObj}
                                    </div>
                                </div>
                            )}
                        </>
                    );
                })()}

                {loading && (
                    <div className="cf-card-soft p-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                        Loading persisted research session evidence…
                    </div>
                )}

                {error && (
                    <div className="rounded-xl border p-4 text-xs" style={{ background: 'var(--error-bg)', borderColor: 'var(--error-border)', color: 'var(--error)' }}>
                        {error}
                    </div>
                )}

                {!loading && !error && !report && liveSession && (
                    <div className="space-y-3 text-xs">
                        <div className="cf-card-soft p-4 space-y-1.5">
                            <div className="font-bold">Session still in progress — live checkpoint snapshot</div>
                            <div style={{ color: 'var(--text-secondary)' }}>
                                Stage: <strong>{String(liveSession.current_stage ?? liveSession.state)}</strong> · Evaluations:{' '}
                                <strong>{Number(liveSession.completed_evaluations ?? 0)}/{Number(liveSession.planned_evaluations ?? 0)}</strong> · Backtests:{' '}
                                <strong>{Number(liveSession.completed_backtests ?? 0)}</strong>
                            </div>
                            <div style={{ color: 'var(--text-muted)' }}>{String(liveSession.latest_activity ?? 'Executing deterministic historical backtests…')}</div>
                        </div>
                    </div>
                )}

                {!loading && !error && report && (
                    <div className="space-y-5 text-xs">
                        {/* Provider & Integrity Disclosure */}
                        <div className="cf-card-soft p-3.5 space-y-1">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                    Provider: {report.provider_actual === 'local_deterministic' ? 'Local Deterministic Engine (0 External LLM Requests)' : report.provider_actual}
                                </span>
                                <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    {report.preset} ({report.target_duration_minutes}m max) · {formatUtcDate(report.started_at_utc)} → {formatUtcDate(report.ended_at_utc)}
                                </span>
                            </div>
                            <p className="m-0 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                {report.provider_disclosure}
                            </p>
                        </div>

                        {/* KPI Summary Grid */}
                        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 tabular-nums">
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Evaluations / Backtests</div>
                                <div className="mt-0.5 text-base font-extrabold">
                                    {report.counts.completed_evaluations}/{report.counts.planned_evaluations} ({report.counts.completed_backtests} runs)
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Qualification Outcome</div>
                                <div className="mt-0.5 text-sm font-extrabold">
                                    {report.counts.qualified_candidates} Cand · {report.counts.rejected_candidates} Rej · {report.counts.inconclusive_candidates} Inc
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Duplicates Prevented</div>
                                <div className="mt-0.5 text-sm font-extrabold">
                                    {report.duplicates_prevented?.count ?? report.counts.duplicates_prevented ?? 0} skipped
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Sealed Holdout Integrity</div>
                                <div className="mt-0.5 text-sm font-extrabold">
                                    0 rows (&lt; {report.exclusive_holdout_cutoff_utc.slice(0, 10)})
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Cumulative Multiple-Testing</div>
                                <div className="mt-0.5 text-sm font-extrabold font-mono">
                                    N_trials = {report.multiple_testing.cumulative_n_trials}
                                </div>
                            </div>
                        </div>

                        {/* V2.1.3 Adaptive Research: Previous Findings Utilized & Duplicates Prevented */}
                        {report.previous_findings_utilized && (
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                                <div className="cf-card-soft p-3.5 space-y-2">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                            Previous Research Findings Utilized
                                        </span>
                                        <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            {report.previous_findings_utilized.eligible_memory_records_analyzed} eligible records analyzed
                                        </span>
                                    </div>
                                    <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                                        <StatusBadge label={`${report.previous_findings_utilized.promising_patterns_count ?? 0} promising`} tone="success" compact />
                                        <StatusBadge label={`${report.previous_findings_utilized.drawdown_problems_count ?? 0} DD >5%`} tone="warning" compact />
                                        <StatusBadge label={`${report.previous_findings_utilized.cost_sensitivity_issues_count ?? 0} cost issues`} tone="warning" compact />
                                        <StatusBadge label={`${report.previous_findings_utilized.rejected_patterns_count ?? 0} rejected`} tone="error" compact />
                                    </div>
                                    {(report.previous_findings_utilized.avoided_patterns?.length ?? 0) > 0 && (
                                        <div className="space-y-1 text-[11px]">
                                            <div className="font-bold" style={{ color: 'var(--warning)' }}>Patterns avoided from memory:</div>
                                            {report.previous_findings_utilized.avoided_patterns!.map((ap, i) => (
                                                <div key={i} className="rounded border px-2 py-1" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                                    <span className="font-mono font-bold">{ap.strategy_name} ({ap.timeframe})</span>: {ap.reason}
                                                    {ap.memory_entry_ids && ap.memory_entry_ids.length > 0 && (
                                                        <span className="font-mono text-[10px] ml-1" style={{ color: 'var(--text-muted)' }}>
                                                            [{ap.memory_entry_ids.join(', ')}]
                                                        </span>
                                                    )}
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                    {(report.previous_findings_utilized.findings?.length ?? 0) > 0 ? (
                                        <ul className="list-disc pl-4 space-y-1 m-0 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                            {report.previous_findings_utilized.findings!.slice(0, 6).map((f) => (
                                                <li key={f.memory_entry_id}>
                                                    <span className="font-mono font-bold">{f.memory_entry_id}</span> ({f.strategy_name} {f.timeframe} · {f.classification.replace(/_/g, ' ')}): {f.summary}
                                                </li>
                                            ))}
                                        </ul>
                                    ) : (
                                        <p className="m-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            No prior eligible XAUUSD memory records existed before this session; ran baseline diversification.
                                        </p>
                                    )}
                                </div>

                                <div className="cf-card-soft p-3.5 space-y-2">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                            Duplicate Configurations Prevented ({report.duplicates_prevented?.count ?? 0})
                                        </span>
                                        <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            {report.counts.memory_guided_hypotheses ?? 0} memory-guided new hypotheses
                                        </span>
                                    </div>
                                    {(report.duplicates_prevented?.prevented?.length ?? 0) > 0 ? (
                                        <div className="space-y-1 max-h-40 overflow-y-auto text-[11px]">
                                            {report.duplicates_prevented!.prevented.slice(0, 12).map((d, idx) => (
                                                <div key={idx} className="rounded border px-2 py-1 flex items-center justify-between gap-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                                    <span className="font-mono truncate">{d.strategy_name} ({d.timeframe}) · {d.blueprint_id}</span>
                                                    <span className="text-[10px] shrink-0" style={{ color: 'var(--text-muted)' }}>Skipped</span>
                                                </div>
                                            ))}
                                        </div>
                                    ) : (
                                        <p className="m-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            All selected hypotheses were brand-new configurations with zero prior evaluations in this namespace.
                                        </p>
                                    )}
                                </div>
                            </div>
                        )}

                        {/* V2.1.3 Newly Generated Hypotheses & Evidence Traceability */}
                        {(report.newly_generated_hypotheses?.length ?? 0) > 0 && (
                            <div className="cf-card-soft p-3.5 space-y-2">
                                <div className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                    Newly Generated Hypotheses &amp; Rationale ({report.newly_generated_hypotheses!.length})
                                </div>
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px]">
                                    {report.newly_generated_hypotheses!.map((h) => (
                                        <div key={h.candidate_id} className="rounded border p-2.5 space-y-1" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                                                <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                                    {h.strategy_name} <span className="font-mono text-[10px]">({h.timeframe})</span>
                                                </span>
                                                <StatusBadge
                                                    label={h.hypothesis_origin.replace(/_/g, ' ')}
                                                    tone={h.hypothesis_origin.startsWith('memory_guided') ? 'info' : 'neutral'}
                                                    compact
                                                />
                                            </div>
                                            <p className="m-0 leading-snug" style={{ color: 'var(--text-secondary)' }}>{h.rationale}</p>
                                            <div className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                                Target: {h.target_weakness} · Parents: {h.parent_memory_ids.length > 0 ? h.parent_memory_ids.join(', ') : 'baseline_exploration'}
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}

                        {/* Datasets Verified */}
                        <div>
                            <h3 className="text-xs font-extrabold uppercase tracking-wide mb-2" style={{ color: 'var(--text-muted)' }}>
                                Approved Pre-Exposure XAUUSD Datasets Used
                            </h3>
                            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                                {Object.entries(report.datasets_used ?? {}).map(([tf, ds]) => (
                                    <div key={tf} className="cf-card-soft p-2.5 font-mono text-[11px]">
                                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                            XAUUSD {tf} · {(ds.pre_exposure_bars ?? 0).toLocaleString()} pre-exposure bars
                                        </div>
                                        <div className="truncate" style={{ color: 'var(--text-muted)' }} title={ds.filename}>
                                            {ds.filename}
                                        </div>
                                        <div style={{ color: 'var(--text-muted)' }}>
                                            {ds.period_start_utc?.slice(0, 10)} → {ds.period_end_utc?.slice(0, 10)}
                                        </div>
                                    </div>
                                ))}
                            </div>
                        </div>

                        {/* Complete Candidate Evaluation Table */}
                        <div>
                            <h3 className="text-xs font-extrabold uppercase tracking-wide mb-2" style={{ color: 'var(--text-muted)' }}>
                                Evaluated Strategy Configurations ({report.candidates.length})
                            </h3>
                            {report.candidates.length === 0 ? (
                                <p className="m-0 text-xs" style={{ color: 'var(--text-muted)' }}>
                                    No strategy candidates completed evaluation in this session.
                                </p>
                            ) : (
                                <div className="overflow-x-auto rounded-lg border" style={{ borderColor: 'var(--border-subtle)' }}>
                                    <table className="w-full text-left font-mono text-[11px] tabular-nums">
                                        <thead>
                                            <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)', color: 'var(--text-muted)' }}>
                                                <th className="py-2 px-2.5">Strategy / TF</th>
                                                <th className="py-2 px-2">Tr/Val</th>
                                                <th className="py-2 px-2">Val 1.0x</th>
                                                <th className="py-2 px-2">1.5x Stress</th>
                                                <th className="py-2 px-2">2.0x Stress</th>
                                                <th className="py-2 px-2">WR / PF</th>
                                                <th className="py-2 px-2">Exp</th>
                                                <th className="py-2 px-2">Max DD</th>
                                                <th className="py-2 px-2">vs Bench</th>
                                                <th className="py-2 px-2">Holm / DSR</th>
                                                <th className="py-2 px-2.5">Status</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {report.candidates.map((c) => {
                                                const holmP =
                                                    c.statistical_validation?.session_holm?.holm_adjusted_p_value ??
                                                    c.statistical_validation?.session_holm?.holm_adjusted_p;
                                                const dsrP = c.statistical_validation?.session_dsr?.dsr_probability;
                                                return (
                                                    <React.Fragment key={c.candidate_id}>
                                                        <tr className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                                            <td className="py-2 px-2.5 font-sans">
                                                                <div className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                                                    {c.strategy_name} <span className="font-mono text-[10px]">({c.timeframe})</span>
                                                                </div>
                                                                <div className="text-[10px] font-mono truncate max-w-[200px]" style={{ color: 'var(--text-muted)' }} title={JSON.stringify(c.params)}>
                                                                    {Object.entries(c.params).map(([k, v]) => `${k}=${String(v)}`).join(' · ')}
                                                                </div>
                                                            </td>
                                                            <td className="py-2 px-2">{c.training_metrics.trade_count}/{c.validation_metrics.trade_count}</td>
                                                            <td className="py-2 px-2 font-bold" style={{ color: c.validation_metrics.net_profit_usd >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}>
                                                                {formatMoney(c.validation_metrics.net_profit_usd, true)}
                                                            </td>
                                                            <td className="py-2 px-2" style={{ color: c.cost_stress['1_5x_net_usd'] >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}>
                                                                {formatMoney(c.cost_stress['1_5x_net_usd'], true)}
                                                            </td>
                                                            <td className="py-2 px-2" style={{ color: c.cost_stress['2_0x_net_usd'] >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}>
                                                                {formatMoney(c.cost_stress['2_0x_net_usd'], true)}
                                                            </td>
                                                            <td className="py-2 px-2">
                                                                {c.validation_metrics.win_rate_pct !== null ? `${c.validation_metrics.win_rate_pct.toFixed(1)}%` : 'N/A'} /{' '}
                                                                {c.validation_metrics.profit_factor !== null ? c.validation_metrics.profit_factor.toFixed(2) : 'N/A'}
                                                            </td>
                                                            <td className="py-2 px-2">
                                                                {c.validation_metrics.expectancy_usd !== null ? formatMoney(c.validation_metrics.expectancy_usd, true) : 'N/A'}
                                                            </td>
                                                            <td className="py-2 px-2" style={{ color: c.validation_metrics.exceeds_5pct_demo_halt ? 'var(--warning)' : 'var(--text-primary)' }}>
                                                                {c.validation_metrics.max_drawdown_pct.toFixed(2)}%
                                                            </td>
                                                            <td className="py-2 px-2">
                                                                {formatMoney(c.benchmark_comparison.excess_vs_exposure_matched_usd, true)}
                                                            </td>
                                                            <td className="py-2 px-2">
                                                                {holmP !== null && holmP !== undefined ? `p=${Number(holmP).toFixed(3)}` : 'p=N/A'} ·{' '}
                                                                {dsrP !== null && dsrP !== undefined ? `DSR=${Number(dsrP).toFixed(2)}` : 'DSR=N/A'}
                                                            </td>
                                                            <td className="py-2 px-2.5">
                                                                <StatusBadge label={c.qualification.status.replace(/_/g, ' ')} tone={statusTone(c.qualification.status)} compact />
                                                            </td>
                                                        </tr>
                                                        {(c.qualification.rejection_reasons?.length ?? 0) > 0 && (
                                                            <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)' }}>
                                                                <td colSpan={11} className="py-1.5 px-3 font-sans text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                                                    <strong>Gate review:</strong> {c.qualification.rejection_reasons!.join(' · ')}
                                                                </td>
                                                            </tr>
                                                        )}
                                                    </React.Fragment>
                                                );
                                            })}
                                        </tbody>
                                    </table>
                                </div>
                            )}
                        </div>

                        {/* Lessons Learned, Findings & Next Research Direction */}
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                            <div className="cf-card-soft p-3.5 space-y-2">
                                {(report.lessons_learned?.length ?? 0) > 0 && (
                                    <div className="space-y-1">
                                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Lessons Learned</div>
                                        <ul className="list-disc pl-4 space-y-1 m-0" style={{ color: 'var(--text-secondary)' }}>
                                            {report.lessons_learned!.map((l, i) => (
                                                <li key={i}>{l}</li>
                                            ))}
                                        </ul>
                                    </div>
                                )}
                                <div className="space-y-1 pt-1">
                                    <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Evidence-Supported Findings</div>
                                    <ul className="list-disc pl-4 space-y-1 m-0" style={{ color: 'var(--text-secondary)' }}>
                                        {report.evidence_supported_findings.map((f, i) => (
                                            <li key={i}>{f}</li>
                                        ))}
                                    </ul>
                                </div>
                            </div>
                            <div className="cf-card-soft p-3.5 space-y-2.5">
                                <div className="space-y-1">
                                    <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Recommended Next Research Direction</div>
                                    <p className="m-0 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                                        {report.proposed_next_research_direction}
                                    </p>
                                </div>
                                {(report.multiple_testing.campaign_breakdown?.length ?? 0) > 0 && (
                                    <div className="pt-2 border-t space-y-1.5" style={{ borderColor: 'var(--border-subtle)' }}>
                                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                            Cumulative Trial Accounting (N_trials = {report.multiple_testing.cumulative_n_trials}
                                            {report.multiple_testing.xauusd_n_trials !== undefined ? ` · XAUUSD: ${report.multiple_testing.xauusd_n_trials}` : ''})
                                        </div>
                                        <div className="grid grid-cols-2 gap-1 font-mono text-[10px]">
                                            {report.multiple_testing.campaign_breakdown!.map((cb) => (
                                                <div key={cb.campaign} className="rounded border px-2 py-1 flex items-center justify-between gap-1" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                                    <span className="truncate font-bold">{cb.campaign}</span>
                                                    <span>{cb.unique_configurations}</span>
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                )}
                                <div className="pt-2 border-t text-[11px]" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    <strong>Production gate:</strong> {report.production_strategy_gate} · Auto-promotion: Disabled
                                </div>
                            </div>
                        </div>

                        {/* Memory Governance Outcomes */}
                        <div className="cf-card-soft p-3.5 space-y-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                    Research Memory Governance ({report.counts.memory_admitted} admitted · {report.counts.memory_rejected} rejected)
                                </span>
                            </div>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[11px]">
                                {report.memory_governance_outcomes.map((m, idx) => (
                                    <div key={idx} className="rounded border px-2.5 py-1.5 flex items-center justify-between gap-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="min-w-0">
                                            <span className="font-bold">{m.strategy_name}</span> <span className="font-mono">({m.timeframe})</span>
                                            {m.reasons && m.reasons.length > 0 && (
                                                <div className="text-[10px] truncate" style={{ color: 'var(--text-muted)' }}>{m.reasons.join(', ')}</div>
                                            )}
                                        </div>
                                        <StatusBadge
                                            label={m.decision === 'ADMITTED' ? 'Admitted' : 'Skipped'}
                                            tone={m.decision === 'ADMITTED' ? 'success' : 'neutral'}
                                            compact
                                        />
                                    </div>
                                ))}
                            </div>
                        </div>
                    </div>
                )}

                <div className="flex justify-end pt-1">
                    <button type="button" onClick={onClose} className="cf-btn cf-btn-primary text-xs">
                        Close Report
                    </button>
                </div>
            </div>
        </div>
    );
}
