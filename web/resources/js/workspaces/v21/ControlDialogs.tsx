import React, { useEffect, useState } from 'react';
import { IconCheck, IconClock, IconFlask, IconLock, IconShield, IconX } from '../../design-system/icons';
import { StatusBadge } from '../../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type V19JournalEntry,
    type V212ResearchSessionReport,
    type V21TraderWorkspacePayload,
    type V22HybridConfirmationSummary,
    type V22HybridReadinessCatalog,
    type V22HybridResearchReport,
} from '../../design-system/types';

const MAX_RESEARCH_OBJECTIVE_CHARS = 5000;
const MAX_HYBRID_OBJECTIVE_BYTES = 520;

function getCookieCsrfToken(): string {
    if (typeof document === 'undefined') return '';
    const cookie = document.cookie
        .split('; ')
        .find((row) => row.startsWith('XSRF-TOKEN='));
    return cookie ? decodeURIComponent(cookie.split('=')[1]) : '';
}

export function StartResearchDialog({
    open,
    busy,
    hybridReadiness,
    onClose,
    onStart,
}: {
    open: boolean;
    busy: boolean;
    hybridReadiness?: V22HybridReadinessCatalog | null;
    onClose: () => void;
    onStart: (payload: {
        objective: string;
        preset: 'quick' | 'standard' | 'deep' | 'extended' | 'custom';
        custom_minutes?: number;
        provider: 'local_deterministic' | 'nvidia_nim';
        model?: string;
        confirm_token?: string;
        confirmed_operator_authorization?: boolean;
        historical_period: string;
        strategy_scope: string;
    }) => Promise<void>;
}) {
    const [objective, setObjective] = useState('Evaluate XAUUSD H1/M15 breakout & structure rules under 1.5x cost stress');
    const [preset, setPreset] = useState<'quick' | 'standard' | 'deep' | 'extended' | 'custom'>('standard');
    const [customMinutes, setCustomMinutes] = useState(20);
    const [provider, setProvider] = useState<'local_deterministic' | 'nvidia_nim'>('local_deterministic');
    const [selectedModel, setSelectedModel] = useState<string>(
        hybridReadiness?.recommended_model ?? 'nvidia/nemotron-3.5-lightning-30b-a3b'
    );
    const [historicalPeriod, setHistoricalPeriod] = useState('Pre-exposure XAUUSD training & validation (<= 2026-09-28 UTC)');
    const [strategyScope, setStrategyScope] = useState('XAUUSD approved deterministic strategy templates');

    // Section 18: Two-step server-enforced confirmation state (auto-invalidated on ANY config edit!)
    const [preparingHybrid, setPreparingHybrid] = useState(false);
    const [prepareError, setPrepareError] = useState<string | null>(null);
    const [confirmToken, setConfirmToken] = useState<string | null>(null);
    const [confirmSummary, setConfirmSummary] = useState<V22HybridConfirmationSummary | null>(null);
    const [operatorConfirmed, setOperatorConfirmed] = useState(false);

    const invalidateHybridConfirmation = () => {
        setConfirmToken(null);
        setConfirmSummary(null);
        setOperatorConfirmed(false);
        setPrepareError(null);
    };

    useEffect(() => {
        if (hybridReadiness?.recommended_model) {
            setSelectedModel((prev) => prev || hybridReadiness.recommended_model);
        }
    }, [hybridReadiness?.recommended_model]);

    useEffect(() => {
        if (!open) {
            invalidateHybridConfirmation();
            return;
        }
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

    const models = hybridReadiness?.models ?? [];
    const activeModelInfo = models.find((m) => m.model === selectedModel) ?? models[0] ?? null;
    const budget = hybridReadiness?.daily_budget;
    const cb = hybridReadiness?.circuit_breaker;

    const handlePrepareHybrid = async () => {
        setPreparingHybrid(true);
        setPrepareError(null);
        setConfirmToken(null);
        setConfirmSummary(null);
        setOperatorConfirmed(false);
        try {
            const res = await fetch('/research/v21/control', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Accept: 'application/json',
                    'X-XSRF-TOKEN': getCookieCsrfToken(),
                },
                body: JSON.stringify({
                    control: 'ai_research',
                    action: 'prepare_hybrid',
                    provider: 'nvidia_nim',
                    model: selectedModel,
                    objective,
                    historical_period: historicalPeriod,
                    strategy_scope: strategyScope,
                }),
            });
            const body = (await res.json()) as {
                ok?: boolean;
                confirm_token?: string;
                confirmation_summary?: V22HybridConfirmationSummary;
                message?: string;
            };
            if (!res.ok || body.ok === false || !body.confirm_token || !body.confirmation_summary) {
                setPrepareError(body.message ?? `Unable to prepare NVIDIA Hybrid authorization (HTTP ${res.status}).`);
                return;
            }
            setConfirmToken(body.confirm_token);
            setConfirmSummary(body.confirmation_summary);
        } catch (err) {
            setPrepareError(err instanceof Error ? err.message : 'Unable to reach localhost authorization endpoint.');
        } finally {
            setPreparingHybrid(false);
        }
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center p-4"
            style={{ background: 'rgba(14, 24, 19, 0.56)', backdropFilter: 'blur(3px)' }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="start-research-title"
        >
            <div className="cf-card w-full max-w-2xl p-5 sm:p-6 max-h-[92vh] overflow-y-auto" style={{ boxShadow: 'var(--shadow-elevated)' }}>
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
                    {/* Provider Mode Selector (Section 17: Mode 1 Local Deterministic Default vs Mode 2 NVIDIA Hybrid) */}
                    <div>
                        <div className="font-bold mb-1.5" style={{ color: 'var(--text-primary)' }}>
                            Research provider mode
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                            <button
                                type="button"
                                data-testid="provider-local-btn"
                                onClick={() => {
                                    setProvider('local_deterministic');
                                    invalidateHybridConfirmation();
                                }}
                                aria-pressed={provider === 'local_deterministic'}
                                className="rounded-lg border p-3 text-left cursor-pointer"
                                style={{
                                    background: provider === 'local_deterministic' ? 'var(--accent-soft)' : 'var(--bg-surface-2)',
                                    borderColor: provider === 'local_deterministic' ? 'var(--accent)' : 'var(--border-subtle)',
                                }}
                            >
                                <div className="flex items-center justify-between gap-2">
                                    <span className="font-bold" style={{ color: 'var(--text-primary)' }}>Local Deterministic</span>
                                    <StatusBadge label="Default · 0 API" tone="success" compact />
                                </div>
                                <div className="mt-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Programmed adaptive research, historical backtesting, statistical evaluation &amp; memory retrieval. Zero external requests.
                                </div>
                            </button>
                            <button
                                type="button"
                                data-testid="provider-nvidia-btn"
                                onClick={() => {
                                    setProvider('nvidia_nim');
                                    invalidateHybridConfirmation();
                                }}
                                aria-pressed={provider === 'nvidia_nim'}
                                className="rounded-lg border p-3 text-left cursor-pointer"
                                style={{
                                    background: provider === 'nvidia_nim' ? 'var(--warning-bg)' : 'var(--bg-surface-2)',
                                    borderColor: provider === 'nvidia_nim' ? 'var(--warning-border)' : 'var(--border-subtle)',
                                }}
                            >
                                <div className="flex items-center justify-between gap-2">
                                    <span className="font-bold" style={{ color: 'var(--text-primary)' }}>NVIDIA Hybrid Research</span>
                                    <StatusBadge
                                        label={hybridReadiness?.any_model_eligible ? 'NVIDIA Ready' : 'Verification Required'}
                                        tone={hybridReadiness?.any_model_eligible ? 'success' : 'warning'}
                                        compact
                                    />
                                </div>
                                <div className="mt-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Five specialized AI roles + deterministic backtesting + governed memory. Max 5 requests / 12,000 tokens; explicit confirmation required.
                                </div>
                            </button>
                        </div>
                    </div>

                    {/* Mode 2 Model Selector & Budget/Safety Panel (Sections 17 & 18) */}
                    {provider === 'nvidia_nim' && (
                        <div className="cf-card-soft p-3.5 space-y-3 border" style={{ borderColor: 'var(--border-subtle)' }}>
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                    Select verified NVIDIA model
                                </span>
                                <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Circuit breaker: {cb ? `${cb.consecutive_failures}/${cb.threshold}` : '—'}
                                    {cb?.tripped ? ' (TRIPPED)' : ''}
                                </span>
                            </div>

                            {models.length > 0 ? (
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                    {models.map((m) => {
                                        const isSelected = selectedModel === m.model;
                                        return (
                                            <button
                                                key={m.model}
                                                type="button"
                                                data-testid={`hybrid-model-${m.model.replace(/[^a-z0-9]/gi, '-')}`}
                                                onClick={() => {
                                                    setSelectedModel(m.model);
                                                    invalidateHybridConfirmation();
                                                }}
                                                aria-pressed={isSelected}
                                                className="rounded-lg border p-2.5 text-left cursor-pointer space-y-1.5"
                                                style={{
                                                    background: isSelected ? 'var(--bg-surface)' : 'var(--bg-surface-2)',
                                                    borderColor: isSelected
                                                        ? m.eligible_for_dashboard_hybrid
                                                            ? 'var(--accent)'
                                                            : 'var(--warning)'
                                                        : 'var(--border-subtle)',
                                                }}
                                            >
                                                <div className="font-bold text-xs" style={{ color: 'var(--text-primary)' }}>
                                                    {m.display_name}
                                                </div>
                                                <div className="font-mono text-[10px] truncate" style={{ color: 'var(--text-muted)' }}>
                                                    {m.model}
                                                </div>
                                                <div className="flex flex-wrap gap-1">
                                                    <StatusBadge
                                                        label={m.diagnostic_status_label}
                                                        tone={m.diagnostic_verified ? 'success' : 'neutral'}
                                                        compact
                                                    />
                                                    <StatusBadge
                                                        label={m.structured_output_status_label ?? 'Response Mode Unverified'}
                                                        tone={m.structured_output_verified ? 'success' : 'warning'}
                                                        compact
                                                    />
                                                    <StatusBadge
                                                        label={m.workflow_status_label}
                                                        tone={m.workflow_verified ? 'success' : 'warning'}
                                                        compact
                                                    />
                                                </div>
                                                <div className="text-[10px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                                                    {m.availability_note}
                                                </div>
                                            </button>
                                        );
                                    })}
                                </div>
                            ) : (
                                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Loading model verification catalog…
                                </div>
                            )}

                            {/* Remaining daily budget & session ceiling strip */}
                            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] tabular-nums">
                                <div className="rounded border px-2.5 py-1.5" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                    <div style={{ color: 'var(--text-muted)' }}>Remaining Requests</div>
                                    <div className="font-mono font-bold">
                                        {budget ? `${budget.available_requests} / ${budget.daily_request_limit}` : '—'}
                                    </div>
                                </div>
                                <div className="rounded border px-2.5 py-1.5" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                    <div style={{ color: 'var(--text-muted)' }}>Remaining Tokens</div>
                                    <div className="font-mono font-bold">
                                        {budget ? `${budget.available_tokens.toLocaleString()} / ${budget.daily_token_limit.toLocaleString()}` : '—'}
                                    </div>
                                </div>
                                <div className="rounded border px-2.5 py-1.5" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                    <div style={{ color: 'var(--text-muted)' }}>Max Session Cost</div>
                                    <div className="font-mono font-bold">5 req · 12,000 tok</div>
                                </div>
                                <div className="rounded border px-2.5 py-1.5" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                    <div style={{ color: 'var(--text-muted)' }}>Grant TTL / Retries</div>
                                    <div className="font-mono font-bold">15m · 0 retries</div>
                                </div>
                            </div>

                            {activeModelInfo && activeModelInfo.blockers.length > 0 && (
                                <div
                                    className="rounded-lg border px-3 py-2 text-[11px] space-y-1"
                                    style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}
                                >
                                    <div className="font-bold">Model not currently eligible for dashboard hybrid research:</div>
                                    {activeModelInfo.blockers.map((b, idx) => (
                                        <div key={idx}>• {b}</div>
                                    ))}
                                </div>
                            )}

                            <div className="text-[11px] space-y-1" style={{ color: 'var(--text-secondary)' }}>
                                <div>• <strong>Architecture:</strong> {hybridReadiness?.architecture_disclosure ?? 'One verified NVIDIA model executes five specialized sequential roles (not five separate AI models).'}</div>
                                {activeModelInfo?.response_mode_label && (
                                    <div>• <strong>Response mode:</strong> {activeModelInfo.response_mode_label}</div>
                                )}
                                <div>• <strong>Stages (10):</strong> Preparing evidence → Market Analyst → Strategy Researcher → Risk Analyst → Deterministic validation → Historical backtesting → Backtest Reviewer → Research Coordinator → Memory review → Final reconciliation.</div>
                                <div>• <strong>Safety notice:</strong> {hybridReadiness?.research_only_notice ?? 'Research-only authorization; zero broker execution and sealed holdouts remain locked.'}</div>
                            </div>
                        </div>
                    )}

                    {/* Research Objective (5,000 chars multiline preserved) */}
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
                                        objective.length >= MAX_RESEARCH_OBJECTIVE_CHARS * 0.9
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
                            onChange={(e) => {
                                setObjective(e.target.value);
                                if (provider === 'nvidia_nim') invalidateHybridConfirmation();
                            }}
                            maxLength={MAX_RESEARCH_OBJECTIVE_CHARS}
                            aria-describedby="res-objective-counter res-objective-help"
                            placeholder="Describe the research objective, hypotheses to test, cost-stress focus, or failure modes to investigate…"
                            className="w-full rounded-lg border px-3 py-2 text-sm leading-relaxed resize-y overflow-y-auto whitespace-pre-wrap break-words min-h-[7.5rem] max-h-64"
                            style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                        />
                        <p id="res-objective-help" className="mt-1 mb-0 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            {provider === 'nvidia_nim'
                                ? `In NVIDIA Hybrid Research mode, your complete research objective (up to ${MAX_HYBRID_OBJECTIVE_BYTES} bytes) is passed verbatim after scope validation without silent truncation. Objectives cannot request broker execution, sealed holdout access, secret disclosure, or threshold changes.`
                                : 'Paragraphs and line breaks are preserved verbatim in the session manifest and report. Local Deterministic mode plans evaluations using structured scope filters and eligible historical memory (it does not interpret unrestricted prose like an LLM).'}
                        </p>
                        {provider === 'nvidia_nim' && new TextEncoder().encode(objective.replace(/\s+/g, ' ').trim()).length > MAX_HYBRID_OBJECTIVE_BYTES && (
                            <div
                                data-testid="hybrid-objective-budget-warning"
                                className="mt-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold"
                                style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}
                            >
                                Objective ({new TextEncoder().encode(objective.replace(/\s+/g, ' ').trim()).length} bytes) exceeds the {MAX_HYBRID_OBJECTIVE_BYTES}-byte NVIDIA Hybrid inference budget allowance. Shorten your objective (it will not be silently truncated) or use Local Deterministic mode (up to 5,000 characters).
                            </div>
                        )}
                    </div>

                    {/* Local Deterministic duration presets (only needed in Mode 1) */}
                    {provider === 'local_deterministic' && (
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
                    )}

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div>
                            <label htmlFor="res-period" className="block font-bold mb-1" style={{ color: 'var(--text-primary)' }}>
                                Historical period
                            </label>
                            <input
                                id="res-period"
                                value={historicalPeriod}
                                onChange={(e) => {
                                    setHistoricalPeriod(e.target.value);
                                    if (provider === 'nvidia_nim') invalidateHybridConfirmation();
                                }}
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
                                onChange={(e) => {
                                    setStrategyScope(e.target.value);
                                    if (provider === 'nvidia_nim') invalidateHybridConfirmation();
                                }}
                                className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                                style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                            />
                        </div>
                    </div>

                    {prepareError && (
                        <div
                            data-testid="hybrid-prepare-error"
                            className="rounded-lg border px-3 py-2 text-xs font-semibold"
                            style={{ background: 'var(--error-bg)', borderColor: 'var(--error-border)', color: 'var(--error)' }}
                        >
                            {prepareError}
                        </div>
                    )}

                    {/* Section 18 Step 2 Confirmation Review Panel */}
                    {provider === 'nvidia_nim' && confirmToken && confirmSummary && (
                        <div
                            data-testid="hybrid-step2-confirmation"
                            className="rounded-xl border p-4 space-y-2.5 text-xs"
                            style={{ background: 'var(--bg-surface-2)', borderColor: 'var(--accent)' }}
                        >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-extrabold flex items-center gap-1.5" style={{ color: 'var(--accent)' }}>
                                    <IconShield size={14} /> Step 2 — Explicit Operator Authorization Summary
                                </span>
                                <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                    FP: {confirmSummary.config_fingerprint.slice(0, 14)} · Expires {formatUtcDate(confirmSummary.confirmation_expires_at_utc).slice(11, 19)} UTC
                                </span>
                            </div>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[11px]">
                                <div><strong>Model:</strong> <span className="font-mono">{confirmSummary.model}</span></div>
                                <div><strong>Session / Job:</strong> <span className="font-mono">{confirmSummary.session_id}</span></div>
                                <div><strong>Max Requests:</strong> {confirmSummary.max_requests} inference (0 catalog, 0 retries)</div>
                                <div><strong>Max Tokens:</strong> {confirmSummary.max_tokens.toLocaleString()} tokens</div>
                                <div><strong>Remaining Daily:</strong> {confirmSummary.remaining_daily_requests} req · {confirmSummary.remaining_daily_tokens.toLocaleString()} tok</div>
                                <div><strong>Grant Expiration:</strong> {Math.round(confirmSummary.grant_ttl_seconds / 60)} min ({confirmSummary.grant_ttl_seconds}s TTL)</div>
                                <div><strong>Broker Authority:</strong> {confirmSummary.broker_execution_authority}</div>
                                <div><strong>Holdout Lock:</strong> {confirmSummary.sealed_holdout_restriction}</div>
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                <strong>Permitted evidence:</strong> {confirmSummary.permitted_evidence_scope}
                            </div>
                            <label className="flex items-start gap-2 pt-1 cursor-pointer select-none">
                                <input
                                    type="checkbox"
                                    data-testid="hybrid-confirm-checkbox"
                                    checked={operatorConfirmed}
                                    onChange={(e) => setOperatorConfirmed(e.target.checked)}
                                    className="mt-0.5"
                                />
                                <span className="text-[11px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                                    I explicitly authorize this single bounded NVIDIA Hybrid Research session ({confirmSummary.model}, max {confirmSummary.max_requests} requests / {confirmSummary.max_tokens.toLocaleString()} tokens, 0 retries, research-only, no broker orders).
                                </span>
                            </label>
                        </div>
                    )}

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
                    {provider === 'local_deterministic' ? (
                        <button
                            type="button"
                            data-testid="start-local-research-btn"
                            disabled={busy}
                            onClick={async () => {
                                await onStart({
                                    objective,
                                    preset,
                                    custom_minutes: preset === 'custom' ? customMinutes : undefined,
                                    provider: 'local_deterministic',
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
                    ) : !confirmToken ? (
                        <button
                            type="button"
                            data-testid="prepare-hybrid-auth-btn"
                            disabled={busy || preparingHybrid || !(activeModelInfo?.eligible_for_dashboard_hybrid ?? false)}
                            onClick={() => void handlePrepareHybrid()}
                            className="cf-btn cf-btn-primary text-xs font-bold"
                        >
                            <IconShield size={14} />
                            <span>{preparingHybrid ? 'Validating…' : 'Review & Prepare Authorization'}</span>
                        </button>
                    ) : (
                        <button
                            type="button"
                            data-testid="confirm-start-hybrid-btn"
                            disabled={busy || !operatorConfirmed}
                            onClick={async () => {
                                await onStart({
                                    objective,
                                    preset: 'standard',
                                    provider: 'nvidia_nim',
                                    model: selectedModel,
                                    confirm_token: confirmToken,
                                    confirmed_operator_authorization: true,
                                    historical_period: historicalPeriod,
                                    strategy_scope: strategyScope,
                                });
                                onClose();
                            }}
                            className="cf-btn cf-btn-primary text-xs font-bold"
                        >
                            <IconFlask size={14} />
                            <span>{busy ? 'Authorizing…' : 'Confirm & Start Hybrid Research'}</span>
                        </button>
                    )}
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
    const [hybridReport, setHybridReport] = useState<V22HybridResearchReport | null>(null);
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
            setHybridReport(null);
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
                    report?: (V212ResearchSessionReport & { report_type?: string }) | V22HybridResearchReport;
                    session?: Record<string, unknown>;
                    error?: string;
                };
                if (!res.ok || body.ok === false) {
                    throw new Error(body.error ?? `HTTP ${res.status}`);
                }
                if (!cancelled) {
                    if (body.report_ready && body.report && (body.report as { report_type?: string }).report_type === 'nvidia_hybrid_five_agent') {
                        setHybridReport(body.report as V22HybridResearchReport);
                        setReport(null);
                        setLiveSession(null);
                    } else {
                        setHybridReport(null);
                        setReport(body.report_ready && body.report ? (body.report as V212ResearchSessionReport) : null);
                        setLiveSession(!body.report_ready && body.session ? body.session : null);
                    }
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
                    const fullObj = (
                        hybridReport?.objective ??
                        report?.objective ??
                        (liveSession?.objective ? String(liveSession.objective) : '')
                    ).trim();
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
                                    <span className="eyebrow-rule">
                                        {hybridReport ? 'NVIDIA Hybrid Five-Agent Research Report' : 'Research Session Report'}
                                    </span>
                                    <h2 id="research-report-title" className="font-editorial text-2xl mt-1 m-0 break-words" style={{ color: 'var(--text-primary)' }}>
                                        {headingText}
                                    </h2>
                                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs font-mono" style={{ color: 'var(--text-muted)' }}>
                                        <span>ID: {sessionId}</span>
                                        {hybridReport && <StatusBadge label={`${hybridReport.verdict} (${hybridReport.state})`} tone={statusTone(hybridReport.state)} compact />}
                                        {report && <StatusBadge label={report.status} tone={statusTone(report.status)} compact />}
                                        {!report && !hybridReport && liveSession && (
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

                {!loading && !error && !report && !hybridReport && liveSession && (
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

                {/* Section 22: Full 31-Section Trader-Friendly Hybrid Research Report */}
                {!loading && !error && hybridReport && (() => {
                    const s31 = (hybridReport.sections_31 ?? {}) as Record<string, any>;
                    const provMod = s31['02_provider_and_model'] ?? {};
                    const scope = s31['03_research_scope'] ?? {};
                    const histPer = s31['04_historical_period'] ?? {};
                    const prevEv = s31['05_previous_evidence_utilized'] ?? {};
                    const handoffs = (s31['07_inter_agent_handoff_summaries'] ?? []) as Array<Record<string, any>>;
                    const propStrat = s31['08_proposed_strategy'] ?? {};
                    const stratRat = s31['09_strategy_rationale'] ?? {};
                    const fw = s31['10_deterministic_firewall_decision'] ?? {};
                    const baseCost = s31['13_baseline_transaction_costs'] ?? {};
                    const stress15 = s31['14_cost_stress_1_5x'] ?? {};
                    const stress20 = s31['15_cost_stress_2_0x'] ?? {};
                    const tCount = s31['16_trade_count'] ?? {};
                    const netPnl = s31['17_net_simulation_pnl_usd'] ?? {};
                    const pf = s31['18_profit_factor'] ?? {};
                    const wr = s31['19_win_rate'] ?? {};
                    const exp = s31['20_expectancy_usd'] ?? {};
                    const dd = s31['21_maximum_drawdown_pct'] ?? {};
                    const bench = s31['22_benchmark_comparison'] ?? {};
                    const statsQual = s31['23_statistical_qualification_results'] ?? {};
                    const trials = s31['24_cumulative_trial_count'] ?? {};
                    const lims = (s31['25_research_limitations'] ?? []) as string[];
                    const lessons = (s31['26_lessons_learned'] ?? []) as string[];
                    const memDec = s31['27_memory_admission_decisions'] ?? {};
                    const nextDir = String(s31['28_recommended_next_research_direction'] ?? '');
                    const tokTotals = s31['29_confirmed_token_consumption'] ?? {};
                    const remBud = s31['30_remaining_budget'] ?? {};
                    const resStatus = s31['31_research_only_and_qualification_status'] ?? {};
                    const fmtOptMoney = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? formatMoney(v, true) : 'N/A');
                    const fmtOptNum = (v: unknown, suffix = '', digits = 2) =>
                        typeof v === 'number' && Number.isFinite(v) ? `${v.toFixed(digits)}${suffix}` : 'N/A';

                    return (
                        <div data-testid="hybrid-31-section-report" className="space-y-4 text-xs">
                            <div className="cf-card-soft p-3.5 space-y-1.5">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-bold" style={{ color: 'var(--text-primary)' }}>
                                        {provMod.provider ?? hybridReport.provider} · <span className="font-mono">{provMod.model ?? hybridReport.model}</span>
                                    </span>
                                    <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        Grant: {hybridReport.grant_id} · {hybridReport.total_wall_seconds}s · {formatUtcDate(hybridReport.completed_at_utc)}
                                    </span>
                                </div>
                                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                    {provMod.architecture_disclosure}
                                </div>
                                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    <strong>Scope:</strong> {scope.instrument ?? 'XAUUSD'} · {histPer.summary} · Holdout rows accessed: <strong>{scope.holdout_rows_accessed ?? 0}</strong> · Broker authority: <strong>{scope.broker_execution_authority ?? 'DENIED'}</strong>
                                </div>
                            </div>

                            {/* KPI Strip: Tokens, Budget, Trials, Qualification */}
                            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 tabular-nums">
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Requests / Tokens</div>
                                    <div className="mt-0.5 font-mono font-extrabold">
                                        {tokTotals.requests_dispatched ?? 0}/5 · {Number(tokTotals.total_tokens ?? 0).toLocaleString()} tok
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Remaining Daily Budget</div>
                                    <div className="mt-0.5 font-mono font-extrabold">
                                        {remBud.available_requests_after ?? '—'} req · {typeof remBud.available_tokens_after === 'number' ? remBud.available_tokens_after.toLocaleString() : '—'} tok
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Cumulative Trials</div>
                                    <div className="mt-0.5 font-mono font-extrabold">
                                        N = {trials.n_trials_before ?? '—'} → {trials.n_trials_after ?? '—'}
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Qualification</div>
                                    <div className="mt-0.5 font-extrabold">
                                        {String(resStatus.deterministic_qualification_status ?? 'NOT_EVALUATED')}
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Memory Decision</div>
                                    <div className="mt-0.5 font-extrabold">
                                        {String(memDec.decision ?? 'NOT_ADMITTED')}
                                    </div>
                                </div>
                            </div>

                            {/* Proposed Strategy, Rationale & Firewall Decision (Sections 8–10) */}
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                                <div className="cf-card-soft p-3.5 space-y-1.5">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="font-bold">Proposed Strategy (AI Hypothesis)</span>
                                        <StatusBadge label="AI Hypothesis" tone="info" compact />
                                    </div>
                                    <div className="font-mono font-bold">
                                        {propStrat.strategy_name ?? 'None'} ({propStrat.timeframe ?? '—'}) · {propStrat.research_family ?? '—'}
                                    </div>
                                    <p className="m-0 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                        <strong>Rationale:</strong> {stratRat.rationale ?? 'N/A'}
                                    </p>
                                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        <strong>Single changed factor:</strong> {stratRat.single_changed_factor ?? 'N/A'} · <strong>Falsification:</strong> {stratRat.falsification_criteria ?? 'N/A'}
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3.5 space-y-1.5">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="font-bold">Deterministic Firewall &amp; Prior Evidence</span>
                                        <StatusBadge label={fw.accepted ? 'Accepted' : 'Rejected'} tone={fw.accepted ? 'success' : 'error'} compact />
                                    </div>
                                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                        Eligible prior memory analyzed: <strong>{prevEv.eligible_memory_records_analyzed ?? 0}</strong> · Historical fingerprints checked: <strong>{prevEv.historical_fingerprints_checked ?? 0}</strong>
                                    </div>
                                    <div className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                        Manifest SHA-256: {String(propStrat.manifest_sha256 ?? 'N/A').slice(0, 16)} · Duplicate: {String(fw.duplicate_check?.is_duplicate ?? false)}
                                    </div>
                                    {(prevEv.parent_memory_ids?.length ?? 0) > 0 && (
                                        <div className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                            Parent memory IDs: {(prevEv.parent_memory_ids as string[]).join(', ')}
                                        </div>
                                    )}
                                </div>
                            </div>

                            {/* Authoritative Deterministic Performance & Cost Stress (Sections 11–23) */}
                            <div className="cf-card-soft p-3.5 space-y-2.5">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-bold">Deterministic Backtest, Cost Stress, Benchmark &amp; Statistical Qualification</span>
                                    <StatusBadge label="Deterministic Authority" tone="brand" compact />
                                </div>
                                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px] tabular-nums">
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Trade Count (Train / Val)</div>
                                        <div className="font-bold">{tCount.training_trades ?? 'N/A'} / {tCount.validation_trades ?? 'N/A'} (min {tCount.minimum_required_validation_trades ?? 30})</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Net Sim P&amp;L (Train / Val 1.0x)</div>
                                        <div className="font-bold">{fmtOptMoney(netPnl.training_net_usd)} / {fmtOptMoney(baseCost.net_profit_usd_1_0x)}</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Cost Stress (1.5x / 2.0x)</div>
                                        <div className="font-bold">{fmtOptMoney(stress15.net_profit_usd)} / {fmtOptMoney(stress20.net_profit_usd)}</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Max DD (Train / Val)</div>
                                        <div className="font-bold">{fmtOptNum(dd.training_max_dd_pct, '%')} / {fmtOptNum(dd.validation_max_dd_pct, '%')}</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Profit Factor (Train / Val)</div>
                                        <div className="font-bold">{fmtOptNum(pf.training_profit_factor)} / {fmtOptNum(pf.validation_profit_factor)}</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Win Rate (Train / Val)</div>
                                        <div className="font-bold">{fmtOptNum(wr.training_win_rate_pct, '%', 1)} / {fmtOptNum(wr.validation_win_rate_pct, '%', 1)}</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Expectancy (Train / Val)</div>
                                        <div className="font-bold">{fmtOptMoney(exp.training_expectancy_usd)} / {fmtOptMoney(exp.validation_expectancy_usd)}</div>
                                    </div>
                                    <div className="rounded border p-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                        <div className="font-sans text-[10px]" style={{ color: 'var(--text-muted)' }}>Benchmark / Holm / DSR</div>
                                        <div className="font-bold">
                                            {bench?.benchmark_gate_passed ? 'PASS' : 'FAIL'} · p={fmtOptNum(statsQual.preliminary_holm?.p_value_holm, '', 3)} · DSR={fmtOptNum(statsQual.deflated_sharpe_ratio?.dsr_probability, '', 3)}
                                        </div>
                                    </div>
                                </div>
                            </div>

                            {/* Individual AI Agent Findings & Inter-Agent Handoffs (Sections 6 & 7) */}
                            <div className="space-y-2">
                                <div className="font-bold uppercase tracking-wide text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Individual Validated Agent Findings ({hybridReport.agent_summaries.length}) — Zero Raw Chain-of-Thought
                                </div>
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                                    {hybridReport.agent_summaries.map((ag) => (
                                        <div key={ag.role} className="cf-card-soft p-3 space-y-1.5">
                                            <div className="flex items-center justify-between gap-2">
                                                <span className="font-bold">{ag.label}</span>
                                                <div className="flex items-center gap-1.5">
                                                    {ag.verdict && <StatusBadge label={ag.verdict.replace(/_/g, ' ')} tone="info" compact />}
                                                    <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>{ag.total_tokens ?? 0} tok</span>
                                                </div>
                                            </div>
                                            <ul className="list-disc pl-4 space-y-0.5 m-0 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                                {ag.findings.map((f, idx) => <li key={idx}>{f}</li>)}
                                            </ul>
                                            {ag.handoff_summary && (
                                                <div className="text-[10px] pt-1 border-t" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                                    <strong>Handoff → {ag.handoff_next_role}:</strong> {ag.handoff_summary}
                                                </div>
                                            )}
                                        </div>
                                    ))}
                                </div>
                                {handoffs.length > 0 && (
                                    <div className="cf-card-soft p-3 space-y-1">
                                        <div className="font-bold text-[11px]">Traceable Inter-Agent Handoff Trail ({handoffs.length})</div>
                                        {handoffs.map((h, i) => (
                                            <div key={i} className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                                <span className="font-mono font-bold">{h.sender} → {h.recipient}</span>: {h.summary}
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </div>

                            {/* Limitations, Lessons, Next Direction & Epistemic Separation (Sections 25–31) */}
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                                <div className="cf-card-soft p-3.5 space-y-2">
                                    <div className="font-bold">Lessons Learned &amp; Limitations</div>
                                    <ul className="list-disc pl-4 space-y-1 m-0 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                        {lessons.map((l, i) => <li key={`l-${i}`}>{l}</li>)}
                                        {lims.slice(0, 4).map((l, i) => <li key={`m-${i}`}>{l}</li>)}
                                    </ul>
                                </div>
                                <div className="cf-card-soft p-3.5 space-y-2">
                                    <div className="font-bold">Recommended Next Research Direction</div>
                                    <p className="m-0 text-[11px]" style={{ color: 'var(--text-secondary)' }}>{nextDir}</p>
                                    <div className="pt-2 border-t text-[11px] space-y-0.5" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                        <div><strong>Research-only notice:</strong> {hybridReport.research_only_notice}</div>
                                        <div><strong>Independent confirmation:</strong> {String(resStatus.epistemic_separation?.independent_confirmation ?? 'NOT_PERFORMED')}</div>
                                        <div><strong>Approved trading strategies:</strong> {String(resStatus.epistemic_separation?.approved_trading_strategies ?? 'NONE')}</div>
                                    </div>
                                </div>
                            </div>
                        </div>
                    );
                })()}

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
