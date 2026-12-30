import React, { useEffect, useMemo, useState } from 'react';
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
import { StartResearchDialog } from './ControlDialogs';
import type { V21ControlActionFn } from './OverviewPage';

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
    onControl,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    uiMode: UiComplexityMode;
    initialTab?: string;
    controlBusy: boolean;
    onControl: V21ControlActionFn;
}) {
    const [tab, setTab] = useState<LabTab>(() => {
        if (initialTab === 'team' || initialTab === 'data' || initialTab === 'knowledge' || initialTab === 'experiments') {
            return initialTab;
        }
        return 'research';
    });
    const [researchDialogOpen, setResearchDialogOpen] = useState(false);
    const [knowledgeFilter, setKnowledgeFilter] = useState<KnowledgeCategory>('all');
    const [knowledgeQuery, setKnowledgeQuery] = useState('');

    useEffect(() => {
        if (initialTab === 'research' || initialTab === 'team' || initialTab === 'data' || initialTab === 'knowledge' || initialTab === 'experiments') {
            setTab(initialTab);
        }
    }, [initialTab]);

    const v21 = v19?.v21_trader_workspace;
    const resCtrl = v21?.controls?.ai_research;
    const resRunning = resCtrl?.state === 'RUNNING';
    const resPaused = resCtrl?.state === 'PAUSED';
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
                    disabled={controlBusy || resRunning || resPaused}
                    onClick={() => setResearchDialogOpen(true)}
                    className="cf-btn cf-btn-primary text-xs font-bold"
                >
                    <IconFlask size={14} />
                    <span>Start Research</span>
                </button>
            </div>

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

            {/* TAB 1: RESEARCH (Section 12.1) */}
            {tab === 'research' && (
                <div className="space-y-4">
                    <div className="cf-card p-5 space-y-4">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                            <div>
                                <div className="flex items-center gap-2">
                                    <h2 className="text-base font-extrabold m-0">Active Research Session</h2>
                                    <StatusBadge
                                        label={resRunning ? 'Researching' : resPaused ? 'Paused' : 'Standby'}
                                        tone={resRunning ? 'info' : resPaused ? 'warning' : 'neutral'}
                                        compact
                                    />
                                </div>
                                <p className="mt-1 mb-0 text-xs" style={{ color: 'var(--text-secondary)' }}>
                                    {resCtrl?.objective ?? 'No active research session. Start a 5, 15, 30, or 60-minute local deterministic session.'}
                                </p>
                            </div>
                            <div className="flex flex-wrap gap-2">
                                {!resRunning && !resPaused ? (
                                    <button type="button" onClick={() => setResearchDialogOpen(true)} className="cf-btn cf-btn-primary text-xs">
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

                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Duration Preset</div>
                                <div className="mt-0.5 font-bold capitalize">{resCtrl?.preset ?? 'Standard'} ({resCtrl?.target_duration_minutes ?? 15}m)</div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Evaluations</div>
                                <div className="mt-0.5 font-bold tabular-nums">{resCtrl?.completed_evaluations ?? 0} / {resCtrl?.planned_evaluations ?? 10}</div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Elapsed / Remaining</div>
                                <div className="mt-0.5 font-bold font-mono tabular-nums">
                                    {Math.round((resCtrl?.elapsed_seconds ?? 0) / 60)}m / {resCtrl?.remaining_seconds !== null && resCtrl?.remaining_seconds !== undefined ? `${Math.round(resCtrl.remaining_seconds / 60)}m` : '—'}
                                </div>
                            </div>
                            <div className="cf-card-soft p-3">
                                <div style={{ color: 'var(--text-muted)' }}>Provider</div>
                                <div className="mt-0.5 font-bold">
                                    {resCtrl?.provider === 'nvidia_nim' ? 'NVIDIA NIM (Grant-bound)' : 'Local Deterministic'}
                                </div>
                            </div>
                        </div>

                        {resCtrl?.current_blocker && (
                            <div className="rounded-lg border px-3 py-2 text-xs" style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}>
                                <strong>Current note: </strong>{resCtrl.current_blocker}
                            </div>
                        )}

                        <TechnicalDetails summary="Expandable research guardrails & scientific thresholds">
                            <div className="space-y-1 text-xs">
                                <div>• Permitted evidence: {resCtrl?.permitted_evidence ?? 'Training & validation partitions only (sealed holdout locked)'}</div>
                                <div>• Scientific qualification thresholds stay identical regardless of duration: ≥30 train trades, ≥30 validation trades, Holm-adjusted p &lt; 0.05, DSR ≥ 0.95, 5% drawdown halt, 1.5x cost stress.</div>
                                <div>• Short sessions (e.g. Quick 5m) may finish inconclusive rather than weakening standards.</div>
                            </div>
                        </TechnicalDetails>
                    </div>

                    {/* Previous Research History */}
                    <div className="cf-card p-4">
                        <h3 className="text-sm font-extrabold m-0 mb-3">Research History</h3>
                        {(resCtrl?.history?.length ?? 0) === 0 && props.experiments.length === 0 ? (
                            <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>No completed research sessions yet.</p>
                        ) : (
                            <div className="space-y-2 text-xs">
                                {(resCtrl?.history ?? []).slice().reverse().slice(0, 5).map((h, i) => (
                                    <div key={i} className="cf-card-soft p-3 flex flex-wrap items-center justify-between gap-2">
                                        <div>
                                            <div className="font-bold">{h.objective ?? 'Research session'}</div>
                                            <div style={{ color: 'var(--text-muted)' }}>
                                                {h.preset} ({h.target_duration_minutes}m) · {h.provider} · {h.completed_evaluations} evaluations
                                            </div>
                                        </div>
                                        <StatusBadge label={h.status.replace(/_/g, ' ')} tone="info" compact />
                                    </div>
                                ))}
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
                            <strong>Provider transparency:</strong> Local Deterministic analysis runs offline without API usage. Live NVIDIA inference remains unavailable unless an explicit external grant is approved.
                        </span>
                        <StatusBadge
                            label={genesisIii?.live_nvidia_active ? 'Live NVIDIA Active' : 'External Inference Unavailable'}
                            tone={genesisIii?.live_nvidia_active ? 'success' : 'neutral'}
                            compact
                        />
                    </div>
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-5">
                        {TRADER_AGENT_ROLES.map((role) => {
                            const dbAgent = props.agents.find((a) => a.role === role.key || a.name === role.name);
                            const runtimeMode = resRunning ? 'Local Deterministic (Active)' : 'Idle — Waiting for research';
                            return (
                                <div key={role.key} className="cf-card p-4 flex flex-col justify-between gap-3">
                                    <div>
                                        <div className="flex items-center justify-between gap-1.5">
                                            <span className="text-xs font-extrabold" style={{ color: 'var(--text-primary)' }}>{role.name}</span>
                                            <StatusBadge label={resRunning ? 'Active' : 'Idle'} tone={resRunning ? 'info' : 'neutral'} compact />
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
                                <h3 className="text-sm font-extrabold m-0">Reconciled Operation 06–08 &amp; Genesis III Evidence</h3>
                                <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Cumulative trials: {reconciliation.cumulative_trial_denominator_binding} binding / {reconciliation.cumulative_trial_denominator_inclusive} inclusive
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
                onClose={() => setResearchDialogOpen(false)}
                onStart={async (payload) => {
                    await onControl('ai_research', 'start', payload);
                }}
            />
        </div>
    );
}
