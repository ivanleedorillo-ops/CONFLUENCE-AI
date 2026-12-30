import React, { useEffect, useState } from 'react';
import { IconCheck, IconClock, IconFlask, IconLock, IconShield, IconX } from '../../design-system/icons';
import { StatusBadge } from '../../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type V19JournalEntry,
    type V21TraderWorkspacePayload,
} from '../../design-system/types';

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
                        <label htmlFor="res-objective" className="block font-bold mb-1" style={{ color: 'var(--text-primary)' }}>
                            Research objective
                        </label>
                        <input
                            id="res-objective"
                            value={objective}
                            onChange={(e) => setObjective(e.target.value)}
                            maxLength={200}
                            className="w-full rounded-lg border px-3 py-2 text-sm"
                            style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                        />
                    </div>

                    <div>
                        <div className="font-bold mb-1.5" style={{ color: 'var(--text-primary)' }}>
                            Duration preset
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
                            Shorter sessions preserve identical scientific qualification thresholds and may finish as inconclusive rather than lowering standards.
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
