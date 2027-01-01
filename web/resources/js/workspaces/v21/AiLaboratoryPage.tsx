import React, { useEffect, useMemo, useRef, useState } from 'react';
import { router } from '@inertiajs/react';
import {
    IconBrain,
    IconDatabase,
    IconFlask,
    IconLock,
    IconShield,
    IconUsers,
} from '../../design-system/icons';
import { EmptyState, StatusBadge, TechnicalDetails } from '../../design-system/primitives';
import {
    formatUtcDate,
    type DashboardProps,
    type UiComplexityMode,
    type V19StatusPayload,
} from '../../design-system/types';
import { ResearchSessionReportModal, StartResearchDialog } from './ControlDialogs';
import type { V21ControlActionFn } from './OverviewPage';

function fmtDurationMmSs(sec: number | null | undefined): string {
    if (sec === null || sec === undefined || !Number.isFinite(sec)) return '—';
    const total = Math.max(0, Math.round(sec));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}m ${String(s).padStart(2, '0')}s`;
}

function researchStateBadge(state?: string): { label: string; tone: 'success' | 'warning' | 'error' | 'info' | 'neutral' } {
    const up = (state ?? 'OFF').toUpperCase();
    if (up === 'QUEUED') return { label: 'Queued', tone: 'info' };
    if (up === 'RUNNING') return { label: 'Researching', tone: 'info' };
    if (up === 'REVIEWING') return { label: 'Reviewing', tone: 'info' };
    if (up === 'PAUSED') return { label: 'Paused', tone: 'warning' };
    if (up === 'COMPLETED') return { label: 'Completed', tone: 'success' };
    if (up === 'PARTIAL') return { label: 'Partial (Time Limit)', tone: 'warning' };
    if (up === 'FAILED') return { label: 'Failed', tone: 'error' };
    if (up === 'CANCELLED' || up === 'STOPPED') return { label: 'Cancelled', tone: 'neutral' };
    return { label: 'Standby', tone: 'neutral' };
}

type LabTab = 'research' | 'team' | 'data' | 'knowledge' | 'experiments';

const TRADER_AGENT_ROLES: Array<{ key: string; name: string; friendlyRole: string; description: string }> = [
    { key: 'market_analyst', name: 'Market Analyst', friendlyRole: 'Studies market behavior', description: 'Examines gold volatility, trend regimes, and trading sessions.' },
    { key: 'strategy_researcher', name: 'Strategy Researcher', friendlyRole: 'Develops trading ideas', description: 'Selects approved deterministic strategy templates and parameters.' },
    { key: 'risk_analyst', name: 'Risk Analyst', friendlyRole: 'Evaluates potential losses', description: 'Checks drawdown risk, spread sensitivity, and lot-sizing safety.' },
    { key: 'backtest_reviewer', name: 'Backtest Reviewer', friendlyRole: 'Checks historical results', description: 'Audits out-of-sample statistics, cost stress, and sample size.' },
    { key: 'research_coordinator', name: 'Research Coordinator', friendlyRole: 'Summarizes findings', description: 'Synthesizes verified evidence into research memory without broker access.' },
];

type KnowledgeCategory =
    | 'all'
    | 'discovered_patterns'
    | 'trading_mistakes'
    | 'rejected_strategies'
    | 'risk_findings'
    | 'research_hypotheses'
    | 'correction_records'
    | 'pending_review';

const KNOWLEDGE_CATEGORIES: Array<{ key: KnowledgeCategory; label: string }> = [
    { key: 'all', label: 'All Knowledge' },
    { key: 'discovered_patterns', label: 'Discovered patterns' },
    { key: 'trading_mistakes', label: 'Trading mistakes' },
    { key: 'rejected_strategies', label: 'Rejected strategies' },
    { key: 'risk_findings', label: 'Risk findings' },
    { key: 'research_hypotheses', label: 'Research hypotheses' },
    { key: 'correction_records', label: 'Correction records' },
    { key: 'pending_review', label: 'Pending review' },
];

function classifyMemoryCategory(category?: string, epistemic?: string): KnowledgeCategory {
    const c = (category ?? '').toLowerCase();
    const e = (epistemic ?? '').toLowerCase();
    if (c.includes('pattern') || c.includes('regime')) return 'discovered_patterns';
    if (c.includes('mistake') || c.includes('lesson') || c.includes('failure')) return 'trading_mistakes';
    if (c.includes('reject')) return 'rejected_strategies';
    if (c.includes('risk') || c.includes('cost') || c.includes('drawdown')) return 'risk_findings';
    if (c.includes('correct') || e.includes('overlay')) return 'correction_records';
    if (c.includes('pending') || e.includes('proposed')) return 'pending_review';
    return 'research_hypotheses';
}

export default function AiLaboratoryPage({
    props,
    v19,
    uiMode,
    initialTab,
    controlBusy,
    controlNotice,
    onControl,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    uiMode: UiComplexityMode;
    initialTab?: string;
    controlBusy: boolean;
    controlNotice?: { tone: 'success' | 'warning' | 'error'; message: string } | null;
    onControl: V21ControlActionFn;
}) {
    const [tab, setTab] = useState<LabTab>(() => {
        if (initialTab === 'team' || initialTab === 'data' || initialTab === 'knowledge' || initialTab === 'experiments') {
            return initialTab;
        }
        return 'research';
    });
    const [researchDialogOpen, setResearchDialogOpen] = useState(false);
    const [selectedReportSessionId, setSelectedReportSessionId] = useState<string | null>(null);
    const [knowledgeFilter, setKnowledgeFilter] = useState<KnowledgeCategory>('all');
    const [knowledgeQuery, setKnowledgeQuery] = useState('');

    useEffect(() => {
        if (initialTab === 'research' || initialTab === 'team' || initialTab === 'data' || initialTab === 'knowledge' || initialTab === 'experiments') {
            setTab(initialTab);
        }
    }, [initialTab]);

    const v21 = v19?.v21_trader_workspace;
    const resCtrl = v21?.controls?.ai_research;
    const resState = (resCtrl?.state ?? 'OFF').toUpperCase();
    const resActive = resState === 'QUEUED' || resState === 'RUNNING' || resState === 'REVIEWING';
    const resPaused = resState === 'PAUSED';
    const prevResActiveRef = useRef(false);

    useEffect(() => {
        if (prevResActiveRef.current && !resActive && !resPaused) {
            router.reload({ only: ['researchMemory', 'overview'] });
        }
        prevResActiveRef.current = resActive;
    }, [resActive, resPaused]);
    const resBadge = researchStateBadge(resState);
    const completedEvals = resCtrl?.completed_evaluations ?? 0;
    const plannedEvals = resCtrl?.planned_evaluations ?? 0;
    const progressPct = plannedEvals > 0 ? Math.min(100, Math.round((completedEvals / plannedEvals) * 100)) : 0;
    const genesisIii = v19?.rc4_live_ai_activation?.operation_genesis_iii_status;
    const reconciliation = v21?.genesis_iii_reconciliation;
    const roadmap = v21?.experiment_roadmap ?? [];

    const visibleMemory = useMemo(() => {
        const q = knowledgeQuery.trim().toLowerCase();
        return props.researchMemory
            .filter((m) => !m.is_holdout_result && !m.derived_from_holdout)
            .filter((m) => {
                const cat = classifyMemoryCategory(m.category, m.epistemic_label);
                if (knowledgeFilter !== 'all' && cat !== knowledgeFilter) return false;
                if (q && !(m.summary ?? '').toLowerCase().includes(q) && !(m.agent ?? '').toLowerCase().includes(q)) return false;
                return true;
            });
    }, [props.researchMemory, knowledgeFilter, knowledgeQuery]);

    const tabs: Array<{ key: LabTab; label: string; icon: React.ReactNode }> = [
        { key: 'research', label: 'Research', icon: <IconFlask size={14} /> },
        { key: 'team', label: 'AI Team', icon: <IconUsers size={14} /> },
        { key: 'data', label: 'Data Library', icon: <IconDatabase size={14} /> },
        { key: 'knowledge', label: 'Knowledge', icon: <IconBrain size={14} /> },
        { key: 'experiments', label: 'Experiments', icon: <IconShield size={14} /> },
    ];

    return (
        <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="font-editorial text-2xl sm:text-3xl m-0" style={{ color: 'var(--text-primary)' }}>
                        AI <span style={{ color: 'var(--accent)' }}>Laboratory</span>
                    </h1>
                    <p className="mt-1 mb-0 text-xs" style={{ color: 'var(--text-muted)' }}>
                        Evidence-based gold market research, five specialized AI roles, protected historical data, and structured research memory.
                    </p>
                </div>
                <button
                    type="button"
                    disabled={controlBusy || resActive || resPaused}
                    onClick={() => setResearchDialogOpen(true)}
                    className="cf-btn cf-btn-primary text-xs font-bold"
                >
                    <IconFlask size={14} />
                    <span>Start Research</span>
                </button>
            </div>

            {controlNotice && (
                <div
                    role="status"
                    className="rounded-xl border px-4 py-2.5 text-xs font-semibold"
                    style={{
                        background:
                            controlNotice.tone === 'success'
                                ? 'var(--success-bg)'
                                : controlNotice.tone === 'error'
                                ? 'var(--error-bg)'
                                : 'var(--warning-bg)',
                        borderColor:
                            controlNotice.tone === 'success'
                                ? 'var(--success-border)'
                                : controlNotice.tone === 'error'
                                ? 'var(--error-border)'
                                : 'var(--warning-border)',
                        color:
                            controlNotice.tone === 'success'
                                ? 'var(--success)'
                                : controlNotice.tone === 'error'
                                ? 'var(--error)'
                                : 'var(--warning)',
                    }}
                >
                    {controlNotice.message}
                </div>
            )}

            {/* Five Contextual Tabs (Section 12) */}
            <div
                className="flex flex-wrap gap-1.5 border-b pb-2"
                style={{ borderColor: 'var(--border-subtle)' }}
                role="tablist"
                aria-label="AI Laboratory sections"
            >
                {tabs.map((t) => {
                    const active = tab === t.key;
                    return (
                        <button
                            key={t.key}
                            type="button"
                            role="tab"
                            aria-selected={active}
                            onClick={() => setTab(t.key)}
                            className="cf-btn text-xs font-bold py-2 px-3.5 min-h-0"
                            style={{
                                background: active ? 'var(--accent-soft)' : 'transparent',
                                color: active ? 'var(--accent)' : 'var(--text-secondary)',
                                borderColor: active ? 'var(--accent)' : 'transparent',
                            }}
                        >
                            {t.icon}
                            <span>{t.label}</span>
                        </button>
                    );
                })}
            </div>

            {/* TAB 1: RESEARCH (V2.1.2 Authoritative Live Telemetry & Readable Reports) */}
            {tab === 'research' && (
                <div className="space-y-4">
                    <div className="cf-card p-5 space-y-4">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                            <div>
                                <div className="flex flex-wrap items-center gap-2">
                                    <h2 className="text-base font-extrabold m-0">Active Research Session</h2>
                                    <StatusBadge label={resBadge.label} tone={resBadge.tone} compact />
                                    {resCtrl?.session_id && (
                                        <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            {resCtrl.session_id}
                                        </span>
                                    )}
                                </div>
                                <p className="mt-1 mb-0 text-xs whitespace-pre-wrap break-words line-clamp-2 max-w-3xl" style={{ color: 'var(--text-secondary)' }}>
                                    {resCtrl?.objective ?? 'No active research session. Start a 5, 15, 30, or 60-minute local deterministic XAUUSD session.'}
                                </p>
                            </div>
                            <div className="flex flex-wrap gap-2">
                                {resCtrl?.report_available && resCtrl?.session_id && (
                                    <button
                                        type="button"
                                        onClick={() => setSelectedReportSessionId(resCtrl.session_id)}
                                        className="cf-btn cf-btn-outline text-xs font-bold"
                                    >
                                        View Session Report
                                    </button>
                                )}
                                {!resActive && !resPaused ? (
                                    <button type="button" disabled={controlBusy} onClick={() => setResearchDialogOpen(true)} className="cf-btn cf-btn-primary text-xs">
                                        Start Research
                                    </button>
                                ) : (
                                    <>
                                        <button
                                            type="button"
                                            disabled={controlBusy}
                                            onClick={() => void onControl('ai_research', resPaused ? 'resume' : 'pause')}
                                            className="cf-btn cf-btn-outline text-xs"
                                        >
                                            {resPaused ? 'Resume' : 'Pause'}
                                        </button>
                                        <button
                                            type="button"
                                            disabled={controlBusy}
                                            onClick={() => void onControl('ai_research', 'stop')}
                                            className="cf-btn cf-btn-outline text-xs"
                                        >
                                            Stop
                                        </button>
                                    </>
                                )}
                            </div>
                        </div>

                        {/* Genuine Evaluation Progress Bar */}
                        {(resActive || resPaused || plannedEvals > 0) && (
                            <div className="space-y-1.5">
                                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                                    <span style={{ color: 'var(--text-secondary)' }}>
                                        <strong>Stage:</strong> {(resCtrl?.current_stage ?? resState).replace(/_/g, ' ')}
                                        {resCtrl?.current_strategy ? ` · Evaluating ${resCtrl.current_strategy}` : ''}
                                    </span>
                                    <span className="font-mono tabular-nums font-bold" style={{ color: 'var(--text-primary)' }}>
                                        {completedEvals} / {plannedEvals} evaluations ({progressPct}%)
                                    </span>
                                </div>
                                <div className="h-2 w-full rounded-full overflow-hidden" style={{ background: 'var(--bg-surface-2)' }}>
                                    <div
                                        className="h-full rounded-full transition-all"
                                        style={{
                                            width: `${progressPct}%`,
                                            background: resState === 'FAILED' ? 'var(--error)' : resState === 'COMPLETED' ? 'var(--success)' : 'var(--accent)',
                                        }}
                                    />
                                </div>
                            </div>
                        )}

                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Preset / Max Duration</div>
                                <div className="mt-0.5 font-bold capitalize">{resCtrl?.preset ?? 'Standard'} ({resCtrl?.target_duration_minutes ?? 15}m)</div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Evaluations / Backtests</div>
                                <div className="mt-0.5 font-bold tabular-nums">
                                    {completedEvals} / {plannedEvals} ({resCtrl?.completed_backtests ?? 0} runs)
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Elapsed / Remaining</div>
                                <div className="mt-0.5 font-bold font-mono tabular-nums">
                                    {fmtDurationMmSs(resCtrl?.elapsed_seconds)} / {fmtDurationMmSs(resCtrl?.remaining_seconds)}
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Qualification Tally</div>
                                <div className="mt-0.5 font-bold tabular-nums">
                                    {resCtrl?.qualified_count ?? 0} Cand · {resCtrl?.rejected_count ?? 0} Rej · {resCtrl?.inconclusive_count ?? 0} Inc
                                </div>
                            </div>
                        </div>

                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Provider &amp; Worker Health</div>
                                <div className="mt-0.5 font-bold flex flex-wrap items-center gap-2">
                                    <span>
                                        {resCtrl?.research_mode === 'nvidia_hybrid' || resCtrl?.provider === 'nvidia_nim'
                                            ? `NVIDIA Hybrid (${resCtrl?.model ?? 'verified model'})`
                                            : 'Local Deterministic (0 LLM calls)'}
                                    </span>
                                    <StatusBadge
                                        label={resCtrl?.worker_alive ? `Engine B Active (PID ${resCtrl.worker_pid ?? '—'})` : 'Engine B Idle'}
                                        tone={resCtrl?.worker_alive ? 'success' : 'neutral'}
                                        compact
                                    />
                                </div>
                                {resCtrl?.worker_heartbeat_utc && (
                                    <div className="mt-1 font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                        Heartbeat: {formatUtcDate(resCtrl.worker_heartbeat_utc)}
                                    </div>
                                )}
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Latest Research Activity</div>
                                <div className="mt-0.5 text-[11px] leading-snug" style={{ color: 'var(--text-primary)' }}>
                                    {resCtrl?.latest_activity ?? resCtrl?.outcome_summary ?? 'Ready for operator-initiated historical XAUUSD research.'}
                                </div>
                            </div>
                        </div>

                        {/* Section 20: Live 10-Stage Hybrid Research Progress & Validated Agent Summaries */}
                        {(resCtrl?.research_mode === 'nvidia_hybrid' || (resCtrl?.stages?.length ?? 0) > 0) && (
                            <div data-testid="hybrid-live-progress-panel" className="cf-card-soft p-4 space-y-3 text-xs">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <div className="font-extrabold">
                                        Hybrid Five-Agent Workflow Progress (10 Live Stages)
                                    </div>
                                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] tabular-nums">
                                        <span>Requests: <strong>{resCtrl?.requests_consumed ?? 0}/{resCtrl?.max_requests || 5}</strong></span>
                                        <span>Tokens: <strong>{(resCtrl?.confirmed_tokens ?? 0).toLocaleString()}/{(resCtrl?.max_tokens || 12000).toLocaleString()}</strong></span>
                                        {(resCtrl?.unresolved_tokens ?? 0) > 0 && (
                                            <span style={{ color: 'var(--warning)' }}>Unresolved: {(resCtrl?.unresolved_tokens ?? 0).toLocaleString()}</span>
                                        )}
                                        {resCtrl?.current_strategy_family && (
                                            <span>Family: <strong>{resCtrl.current_strategy_family}</strong></span>
                                        )}
                                    </div>
                                </div>
                                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                                    {(resCtrl?.stages ?? []).map((st) => {
                                        const stTone: 'success' | 'warning' | 'error' | 'info' | 'neutral' =
                                            st.status === 'completed'
                                                ? 'success'
                                                : st.status === 'running'
                                                ? 'info'
                                                : st.status === 'rejected' || st.status === 'failed'
                                                ? 'error'
                                                : st.status === 'cancelled'
                                                ? 'warning'
                                                : 'neutral';
                                        return (
                                            <div
                                                key={st.id}
                                                className="rounded-lg border p-2 space-y-1"
                                                style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
                                            >
                                                <div className="flex items-center justify-between gap-1">
                                                    <span className="font-bold text-[11px] truncate">{st.label}</span>
                                                    <StatusBadge label={st.status} tone={stTone} compact />
                                                </div>
                                                {st.detail && (
                                                    <div className="text-[10px] leading-snug line-clamp-2" style={{ color: 'var(--text-muted)' }}>
                                                        {st.detail}
                                                    </div>
                                                )}
                                            </div>
                                        );
                                    })}
                                </div>

                                {(resCtrl?.agent_summaries?.length ?? 0) > 0 && (
                                    <div className="space-y-2 pt-1">
                                        <div className="font-bold text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            Validated Agent Summaries (Evidence-Supported Findings Only — Zero Raw Chain-of-Thought)
                                        </div>
                                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                                            {resCtrl!.agent_summaries!.map((ag) => (
                                                <div
                                                    key={ag.role}
                                                    className="rounded-lg border p-2.5 space-y-1"
                                                    style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}
                                                >
                                                    <div className="flex items-center justify-between gap-2">
                                                        <span className="font-bold">{ag.label}</span>
                                                        <div className="flex items-center gap-1.5">
                                                            {ag.verdict && <StatusBadge label={ag.verdict.replace(/_/g, ' ')} tone="info" compact />}
                                                            <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                                                {ag.total_tokens ?? 0} tok
                                                            </span>
                                                        </div>
                                                    </div>
                                                    <ul className="list-disc pl-4 m-0 space-y-0.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                                        {ag.findings.slice(0, 2).map((f, idx) => <li key={idx}>{f}</li>)}
                                                    </ul>
                                                    {ag.uncertainty.length > 0 && (
                                                        <div className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                                            <strong>Uncertainty:</strong> {ag.uncertainty[0]}
                                                        </div>
                                                    )}
                                                    {uiMode === 'advanced' && (
                                                        <div className="font-mono text-[10px] pt-1 border-t" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                                            Req: {ag.request_id ?? '—'} · First: {ag.first_content_ms ?? '—'}ms · Total: {ag.total_ms ?? '—'}ms · {ag.normalization_classification ?? '—'}
                                                        </div>
                                                    )}
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                )}
                            </div>
                        )}

                        {(resState === 'FAILED' || resCtrl?.worker_error) && (
                            <div className="rounded-lg border px-3.5 py-2.5 text-xs" style={{ background: 'var(--error-bg)', borderColor: 'var(--error-border)', color: 'var(--error)' }}>
                                <strong>Worker / Session Failure: </strong>
                                {resCtrl?.worker_error ?? resCtrl?.outcome_summary ?? 'Research session failed before completing evaluations.'}
                            </div>
                        )}

                        {resState !== 'FAILED' && resCtrl?.current_blocker && (
                            <div className="rounded-lg border px-3 py-2 text-xs" style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}>
                                <strong>Current note: </strong>{resCtrl.current_blocker}
                            </div>
                        )}

                        <TechnicalDetails summary="Expandable research guardrails & scientific thresholds">
                            <div className="space-y-1 text-xs">
                                <div>• Permitted evidence: {resCtrl?.permitted_evidence ?? 'Training & validation partitions only (sealed holdout locked)'}</div>
                                <div>• Scientific qualification thresholds stay identical regardless of duration: ≥30 train trades, ≥30 validation trades, Holm-adjusted p &lt; 0.05, DSR ≥ 0.95, 5% drawdown halt, 1.5x cost stress.</div>
                                <div>• Research runs in the isolated local Engine B process and continues even if you close this browser tab.</div>
                            </div>
                        </TechnicalDetails>
                    </div>

                    {/* Previous Research History */}
                    <div className="cf-card p-4">
                        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                            <h3 className="text-sm font-extrabold m-0">Research History</h3>
                            <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                Click any completed session to inspect its full evaluation report
                            </span>
                        </div>
                        {(resCtrl?.history?.length ?? 0) === 0 && props.experiments.length === 0 ? (
                            <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>No completed research sessions yet.</p>
                        ) : (
                            <div className="space-y-2 text-xs">
                                {(resCtrl?.history ?? []).slice().reverse().slice(0, 10).map((h, i) => {
                                    const hb = researchStateBadge(h.status);
                                    const canOpen = Boolean(h.session_id);
                                    return (
                                        <div
                                            key={h.session_id ?? i}
                                            className="cf-card-soft p-3 flex flex-wrap items-center justify-between gap-2"
                                        >
                                            <div className="min-w-0 flex-1">
                                                <div className="font-bold flex flex-wrap items-center gap-2">
                                                    <span className="line-clamp-2 whitespace-pre-wrap break-words">
                                                        {h.objective ?? 'Research session'}
                                                    </span>
                                                    {h.session_id && (
                                                        <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                                            {h.session_id}
                                                        </span>
                                                    )}
                                                </div>
                                                <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                    {h.preset} ({h.target_duration_minutes}m) · {h.provider === 'nvidia_nim' ? 'NVIDIA NIM' : 'Local Deterministic'} ·{' '}
                                                    {h.completed_evaluations}/{h.planned_evaluations ?? h.completed_evaluations} evaluations
                                                    {h.completed_backtests ? ` (${h.completed_backtests} backtests)` : ''}
                                                    {h.ended_at_utc ? ` · ${formatUtcDate(h.ended_at_utc).slice(0, 16)}` : ''}
                                                </div>
                                                {h.outcome_summary && (
                                                    <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                                        {h.outcome_summary}
                                                    </div>
                                                )}
                                            </div>
                                            <div className="flex items-center gap-2 shrink-0">
                                                <StatusBadge label={hb.label} tone={hb.tone} compact />
                                                {canOpen && (
                                                    <button
                                                        type="button"
                                                        onClick={() => setSelectedReportSessionId(h.session_id)}
                                                        className="cf-btn cf-btn-outline text-[11px] py-1 px-2.5 min-h-0 font-bold"
                                                    >
                                                        {h.report_available ? 'Open Report' : 'Inspect'}
                                                    </button>
                                                )}
                                            </div>
                                        </div>
                                    );
                                })}
                                {props.experiments.slice(0, 5).map((ex) => (
                                    <div key={ex.uuid} className="cf-card-soft p-3 flex flex-wrap items-center justify-between gap-2">
                                        <div>
                                            <div className="font-bold">{ex.name}</div>
                                            <div style={{ color: 'var(--text-muted)' }}>
                                                {ex.dataset?.symbol ?? 'XAUUSD'} {ex.dataset?.timeframe ?? 'H1'} · {ex.ai_provider === 'nvidia_nim' ? 'NVIDIA NIM' : 'Local Deterministic'}
                                            </div>
                                        </div>
                                        <StatusBadge label={ex.status} tone={ex.status === 'completed' ? 'success' : 'warning'} compact />
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* TAB 2: AI TEAM (Section 12.2 — Honest States, Zero Fake Animations) */}
            {tab === 'team' && (
                <div className="space-y-4">
                    <div className="cf-card-soft p-3.5 text-xs flex flex-wrap items-center justify-between gap-2">
                        <span>
                            <strong>Provider transparency:</strong> Local Deterministic research executes numerical backtesting and statistical validation offline (0 LLM calls; not live LLM reasoning). Live NVIDIA five-agent inference requires separate operator authorization and an active external grant.
                        </span>
                        <StatusBadge
                            label={genesisIii?.live_nvidia_active ? 'Live NVIDIA Active' : 'Local Numerical Engine · External LLM Off'}
                            tone={genesisIii?.live_nvidia_active ? 'success' : 'neutral'}
                            compact
                        />
                    </div>
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-5">
                        {TRADER_AGENT_ROLES.map((role) => {
                            const dbAgent = props.agents.find((a) => a.role === role.key || a.name === role.name);
                            const runtimeMode = resActive
                                ? 'Local Deterministic Pipeline (Numerical · 0 LLM calls)'
                                : 'Idle — Waiting for research';
                            return (
                                <div key={role.key} className="cf-card p-4 flex flex-col justify-between gap-3">
                                    <div>
                                        <div className="flex items-center justify-between gap-1.5">
                                            <span className="text-xs font-extrabold" style={{ color: 'var(--text-primary)' }}>{role.name}</span>
                                            <StatusBadge label={resActive ? 'Active (Local)' : 'Idle'} tone={resActive ? 'info' : 'neutral'} compact />
                                        </div>
                                        <div className="mt-1 text-xs font-semibold" style={{ color: 'var(--accent)' }}>
                                            {role.friendlyRole}
                                        </div>
                                        <p className="mt-1.5 mb-0 text-[11px] leading-snug" style={{ color: 'var(--text-secondary)' }}>
                                            {role.description}
                                        </p>
                                    </div>
                                    <div className="border-t pt-2.5 space-y-1 text-[11px]" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                        <div><strong>State:</strong> {runtimeMode}</div>
                                        <div><strong>Provider:</strong> {dbAgent?.provider === 'nvidia_nim' ? 'NVIDIA (Unavailable without grant)' : 'Local Deterministic'}</div>
                                        <div><strong>Last activity:</strong> {dbAgent?.last_active_at ? formatUtcDate(dbAgent.last_active_at).slice(0, 16) : 'Standby'}</div>
                                        <div><strong>Limit:</strong> Zero broker execution access</div>
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                </div>
            )}

            {/* TAB 3: DATA LIBRARY (Section 12.3 — Protected Partitions Locked) */}
            {tab === 'data' && (
                <div className="space-y-4">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                        <div className="cf-card p-4">
                            <div style={{ color: 'var(--text-muted)' }}>Primary Research Instrument</div>
                            <div className="mt-1 text-lg font-extrabold" style={{ color: 'var(--accent)' }}>XAUUSD — Gold</div>
                            <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>Historical EURUSD archives preserved read-only</div>
                        </div>
                        <div className="cf-card p-4">
                            <div className="flex items-center gap-1.5" style={{ color: 'var(--text-muted)' }}>
                                <IconLock size={13} /> Sealed Confirmation Holdout
                            </div>
                            <div className="mt-1 text-lg font-extrabold">Locked</div>
                            <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>Cutoff: 2026-09-28 UTC · 0 holdout rows loaded</div>
                        </div>
                        <div className="cf-card p-4">
                            <div style={{ color: 'var(--text-muted)' }}>Quarantined Observations</div>
                            <div className="mt-1 text-lg font-extrabold tabular-nums">2,721 locked</div>
                            <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>Never auto-released into clean research</div>
                        </div>
                    </div>

                    <div className="cf-card p-4 overflow-x-auto">
                        <table className="w-full text-left text-xs tabular-nums">
                            <thead>
                                <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    <th className="py-2 pr-3">Instrument</th>
                                    <th className="py-2 pr-3">Timeframe</th>
                                    <th className="py-2 pr-3">Date Range</th>
                                    <th className="py-2 pr-3">Candles</th>
                                    <th className="py-2 pr-3">Quality</th>
                                    <th className="py-2 pr-3">Holdout Partition</th>
                                    <th className="py-2">Eligibility</th>
                                </tr>
                            </thead>
                            <tbody>
                                {props.datasets.map((ds) => (
                                    <tr key={ds.uuid} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                        <td className="py-2.5 pr-3 font-bold">
                                            {ds.symbol}
                                            {ds.symbol === 'XAUUSD' && (
                                                <span className="ml-1.5 rounded px-1.5 py-0.5 text-[10px]" style={{ background: 'color-mix(in srgb, var(--accent-gold) 25%, transparent)', color: 'var(--accent-gold-ink)' }}>
                                                    Primary
                                                </span>
                                            )}
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono">{ds.timeframe}</td>
                                        <td className="py-2.5 pr-3 font-mono">
                                            {ds.period_start?.slice(0, 10) ?? '—'} → {ds.period_end?.slice(0, 10) ?? '—'}
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono">{ds.bar_count.toLocaleString()}</td>
                                        <td className="py-2.5 pr-3">
                                            <StatusBadge label={ds.validation?.is_valid === false ? 'Needs Review' : 'Validated'} tone={ds.validation?.is_valid === false ? 'warning' : 'success'} compact />
                                        </td>
                                        <td className="py-2.5 pr-3">
                                            <StatusBadge label="Sealed & Locked" tone="neutral" compact />
                                        </td>
                                        <td className="py-2.5">
                                            {ds.symbol === 'XAUUSD' ? 'Training & Validation Eligible' : 'Preserved Historical Archive'}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}

            {/* TAB 4: KNOWLEDGE (Section 12.4 — 7 Categories, Observed Evidence vs Hypotheses) */}
            {tab === 'knowledge' && (
                <div className="space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap gap-1.5">
                            {KNOWLEDGE_CATEGORIES.map((c) => {
                                const active = knowledgeFilter === c.key;
                                return (
                                    <button
                                        key={c.key}
                                        type="button"
                                        onClick={() => setKnowledgeFilter(c.key)}
                                        className="rounded-full border px-3 py-1 text-xs font-semibold cursor-pointer"
                                        style={{
                                            background: active ? 'var(--accent-soft)' : 'var(--bg-surface)',
                                            borderColor: active ? 'var(--accent)' : 'var(--border-subtle)',
                                            color: active ? 'var(--accent)' : 'var(--text-secondary)',
                                        }}
                                    >
                                        {c.label}
                                    </button>
                                );
                            })}
                        </div>
                        <input
                            type="search"
                            value={knowledgeQuery}
                            onChange={(e) => setKnowledgeQuery(e.target.value)}
                            placeholder="Filter findings…"
                            aria-label="Filter research knowledge"
                            className="rounded-lg border px-3 py-1.5 text-xs w-56 max-w-full"
                            style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
                        />
                    </div>

                    {visibleMemory.length === 0 ? (
                        <EmptyState
                            icon={<IconBrain size={20} />}
                            title="No knowledge entries match this filter"
                            description="Switch categories or clear the search text to browse verified findings, mistakes, and hypotheses."
                        />
                    ) : (
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                            {visibleMemory.slice(0, 24).map((m, i) => {
                                const isHypothesis =
                                    (m.evidence_classification ?? '').includes('hypothesis') ||
                                    (m.epistemic_label ?? '').includes('hypothesis') ||
                                    (m.epistemic_label ?? '').includes('proposed');
                                return (
                                    <div key={m.entry_id ?? i} className="cf-card p-4 space-y-2 text-xs">
                                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                                            <div className="flex flex-wrap items-center gap-1.5">
                                                <StatusBadge
                                                    label={isHypothesis ? 'Proposed Hypothesis (Unproven)' : 'Observed Evidence'}
                                                    tone={isHypothesis ? 'warning' : 'success'}
                                                    compact
                                                />
                                                <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                    {m.symbol ?? 'XAUUSD'} {m.timeframe ?? ''}
                                                </span>
                                            </div>
                                            <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>{m.agent ?? 'Research'}</span>
                                        </div>
                                        <p className="m-0 leading-relaxed" style={{ color: 'var(--text-primary)' }}>
                                            {m.summary}
                                        </p>
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </div>
            )}

            {/* TAB 5: EXPERIMENTS (Section 4 Six-Experiment Roadmap + Section 24 Reconciliations) */}
            {tab === 'experiments' && (
                <div className="space-y-4">
                    <div className="cf-card p-4">
                        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                            <div>
                                <h2 className="text-sm font-extrabold m-0">Official Six-Experiment XAUUSD Roadmap</h2>
                                <p className="m-0 mt-0.5 text-xs" style={{ color: 'var(--text-muted)' }}>
                                    CONFLUENCE AI specializes in XAUUSD. Multi-instrument Experiment 7 has been removed from the active roadmap while historical EURUSD archives remain preserved read-only.
                                </p>
                            </div>
                            <StatusBadge label="6 Active Experiments" tone="brand" compact />
                        </div>
                        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3 text-xs">
                            {roadmap.map((exp) => (
                                <div key={exp.experiment} className="cf-card-soft p-3.5 space-y-1.5">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="font-extrabold">{exp.name}</span>
                                        <StatusBadge
                                            label={exp.status.replace(/_/g, ' ')}
                                            tone={exp.status === 'COMPLETED' ? 'success' : exp.status === 'NOT_READY' ? 'warning' : 'neutral'}
                                            compact
                                        />
                                    </div>
                                    <div className="font-semibold" style={{ color: 'var(--accent)' }}>{exp.objective}</div>
                                    <p className="m-0 text-[11px] leading-snug" style={{ color: 'var(--text-secondary)' }}>{exp.summary}</p>
                                </div>
                            ))}
                        </div>
                    </div>

                    {/* Section 24 Reconciled Genesis III & Operation 08 Evidence */}
                    {reconciliation && (
                        <div className="cf-card p-4 space-y-3 text-xs">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <h3 className="text-sm font-extrabold m-0">Reconciled Operation 05–08 &amp; Research Trial Accounting</h3>
                                <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Live reconciled N_trials: {reconciliation.live_reconciled_n_trials ?? reconciliation.cumulative_trial_denominator_binding} unique configs
                                    {reconciliation.live_reconciled_xauusd_n_trials !== undefined ? ` (XAUUSD: ${reconciliation.live_reconciled_xauusd_n_trials})` : ''}
                                </span>
                            </div>

                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                                <div className="cf-card-soft p-3 space-y-1">
                                    <div className="font-bold">OP08-T04 Dual Finding (Drawdown + Sample)</div>
                                    <p className="m-0" style={{ color: 'var(--text-secondary)' }}>{reconciliation.op08_t04_dual_finding.note}</p>
                                </div>
                                <div className="cf-card-soft p-3 space-y-1">
                                    <div className="font-bold">Confirmation Duration Scope</div>
                                    <p className="m-0" style={{ color: 'var(--text-secondary)' }}>
                                        The ~{reconciliation.confirmation_duration_estimate_scope.estimated_days}-day sample estimate applies strictly to <strong>{reconciliation.confirmation_duration_estimate_scope.applies_strictly_to}</strong> — never to XAUUSD.
                                    </p>
                                </div>
                                <div className="cf-card-soft p-3 space-y-1">
                                    <div className="font-bold">Soak Continuity vs. Clock Health</div>
                                    <p className="m-0" style={{ color: 'var(--text-secondary)' }}>
                                        {reconciliation.soak_vs_clock_separation.soak_gate_id}: {reconciliation.soak_vs_clock_separation.soak_status} · {reconciliation.soak_vs_clock_separation.clock_gate_id}: {reconciliation.soak_vs_clock_separation.clock_status}
                                    </p>
                                </div>
                                <div className="cf-card-soft p-3 space-y-1">
                                    <div className="font-bold">Unresolved AI Token Reservations</div>
                                    <p className="m-0" style={{ color: 'var(--text-secondary)' }}>
                                        {reconciliation.historical_unresolved_nvidia_tokens_preserved.toLocaleString()} historical unresolved NVIDIA tokens preserved accurately as reservations (live 5-agent verification remains pending operator approval).
                                    </p>
                                </div>
                            </div>

                            {/* OP08-T01 Full-Policy vs Common-Window Comparison Table */}
                            <div className="overflow-x-auto">
                                <div className="font-bold mb-1.5">
                                    {reconciliation.op08_t01_stress_period_comparison.trial_id} — Full-Policy vs Common-Window ({reconciliation.op08_t01_stress_period_comparison.common_window_bars} bars ending {reconciliation.op08_t01_stress_period_comparison.common_window_end_utc.slice(0, 10)})
                                </div>
                                <table className="w-full text-left font-mono text-[11px] tabular-nums">
                                    <thead>
                                        <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                            <th className="py-1.5 pr-3">Cost Stress</th>
                                            <th className="py-1.5 pr-3">Full-Policy Bars</th>
                                            <th className="py-1.5 pr-3">Full-Policy Net</th>
                                            <th className="py-1.5 pr-3">Full-Policy DD</th>
                                            <th className="py-1.5 pr-3">Common-Window (3,585b) Net</th>
                                            <th className="py-1.5">Common-Window DD</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {reconciliation.op08_t01_stress_period_comparison.rows.map((r) => (
                                            <tr key={r.multiplier} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                                <td className="py-1.5 pr-3 font-bold">{r.multiplier}</td>
                                                <td className="py-1.5 pr-3">{r.full_policy_bars}</td>
                                                <td className="py-1.5 pr-3">+${r.full_policy_net_usd.toFixed(2)}</td>
                                                <td className="py-1.5 pr-3">{r.full_policy_dd_pct.toFixed(2)}%</td>
                                                <td className="py-1.5 pr-3">+${r.common_window_net_usd.toFixed(2)}</td>
                                                <td className="py-1.5">{r.common_window_dd_pct.toFixed(2)}%</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>

                            {uiMode === 'advanced' && (
                                <div className="text-[11px] font-mono" style={{ color: 'var(--text-muted)' }}>
                                    Archived IPC: {reconciliation.ipc_verification_separation.archived_live_proof} · Current boot handshake verified: {String(reconciliation.ipc_verification_separation.current_boot_id_handshake_verified)}
                                </div>
                            )}
                        </div>
                    )}
                </div>
            )}

            <StartResearchDialog
                open={researchDialogOpen}
                busy={controlBusy}
                hybridReadiness={resCtrl?.hybrid_readiness}
                onClose={() => setResearchDialogOpen(false)}
                onStart={async (payload) => {
                    await onControl('ai_research', 'start', payload);
                }}
            />
            <ResearchSessionReportModal
                sessionId={selectedReportSessionId}
                onClose={() => setSelectedReportSessionId(null)}
            />
        </div>
    );
}
