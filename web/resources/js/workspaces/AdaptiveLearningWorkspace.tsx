import React, { useMemo, useState } from 'react';
import { AdaptiveResearchCenter } from '../Components/AdaptiveResearchCenter';
import { IconBrain, IconChevronDown, IconChevronRight, IconSearch } from '../design-system/icons';
import {
    EmptyState,
    MetricCard,
    PageHeader,
    SectionHeader,
    SegmentedControl,
    StatusBadge,
    TechnicalDetails,
} from '../design-system/primitives';
import { formatUtcDate, type DashboardProps, type MemoryEntry, type V19StatusPayload } from '../design-system/types';

type LearningTab =
    | 'overview'
    | 'findings'
    | 'hypotheses'
    | 'mistakes'
    | 'evolution'
    | 'memory'
    | 'quarantined'
    | 'evaluation';

const PAGE_SIZE = 10;

export default function AdaptiveLearningWorkspace({
    props,
    v19,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
}) {
    const [tab, setTab] = useState<LearningTab>('overview');
    const [query, setQuery] = useState('');
    const [agentFilter, setAgentFilter] = useState('all');
    const [categoryFilter, setCategoryFilter] = useState('all');
    const [eligFilter, setEligFilter] = useState<'all' | 'eligible' | 'quarantined'>('all');
    const [sortOrder, setSortOrder] = useState<'newest' | 'oldest'>('newest');
    const [page, setPage] = useState(1);
    const [expandedKey, setExpandedKey] = useState<string | null>(null);

    const allMemory = props.researchMemory;
    const adaptive = props.adaptiveOverview;

    const isQuarantined = (m: MemoryEntry) =>
        Boolean(
            m.is_holdout_result ||
                m.derived_from_holdout ||
                m.evidence_classification === 'quarantined_legacy' ||
                m.evidence_validation_status === 'rejected'
        );

    const eligibleEntries = useMemo(() => allMemory.filter((m) => !isQuarantined(m)), [allMemory]);
    const quarantinedEntries = useMemo(() => allMemory.filter((m) => isQuarantined(m)), [allMemory]);
    const hypothesisEntries = useMemo(
        () => allMemory.filter((m) => (m.category || '').toLowerCase().includes('hypothes')),
        [allMemory]
    );
    const verifiedFindings = useMemo(
        () => eligibleEntries.filter((m) => ['reviewer_finding', 'coordinator_conclusion', 'strategy_evaluation'].includes(m.category || '')),
        [eligibleEntries]
    );

    const distinctAgents = useMemo(
        () => Array.from(new Set(allMemory.map((m) => m.agent).filter(Boolean) as string[])).sort(),
        [allMemory]
    );
    const distinctCategories = useMemo(
        () => Array.from(new Set(allMemory.map((m) => m.category).filter(Boolean) as string[])).sort(),
        [allMemory]
    );

    const filteredMemory = useMemo(() => {
        const q = query.trim().toLowerCase();
        let rows = allMemory.filter((m) => {
            if (eligFilter === 'eligible' && isQuarantined(m)) return false;
            if (eligFilter === 'quarantined' && !isQuarantined(m)) return false;
            if (agentFilter !== 'all' && m.agent !== agentFilter) return false;
            if (categoryFilter !== 'all' && m.category !== categoryFilter) return false;
            if (q) {
                const hay = `${m.summary ?? ''} ${m.agent ?? ''} ${m.category ?? ''} ${m.symbol ?? ''} ${m.experiment_id ?? ''}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });
        if (sortOrder === 'oldest') rows = [...rows].reverse();
        return rows;
    }, [allMemory, query, agentFilter, categoryFilter, eligFilter, sortOrder]);

    const totalPages = Math.max(1, Math.ceil(filteredMemory.length / PAGE_SIZE));
    const safePage = Math.min(page, totalPages);
    const pageRows = filteredMemory.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

    const failureCounts = props.labState.worker.failure_categories ?? {};

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Knowledge & Evidence Governance"
                title="Adaptive Learning"
                italicAccent="Center"
                subtitle="Application-level adaptive research, evidence retrieval, mistake classification, and strategy lineage. Underlying NVIDIA foundation model weights are never retrained."
            />

            <SegmentedControl
                ariaLabel="Adaptive learning center views"
                value={tab}
                onChange={(next) => {
                    setTab(next);
                    setPage(1);
                }}
                options={[
                    { value: 'overview', label: 'Knowledge Overview' },
                    { value: 'findings', label: 'Verified Findings', badge: verifiedFindings.length },
                    { value: 'hypotheses', label: 'Hypotheses', badge: hypothesisEntries.length },
                    { value: 'mistakes', label: 'Mistake & Failure Analysis' },
                    { value: 'evolution', label: 'Strategy Evolution' },
                    { value: 'memory', label: 'Research Memory', badge: props.overview.memory_entries_total },
                    { value: 'quarantined', label: 'Quarantined Evidence', badge: quarantinedEntries.length },
                    { value: 'evaluation', label: 'Learning Evaluation' },
                ]}
            />

            {/* 1. KNOWLEDGE OVERVIEW */}
            {tab === 'overview' && (
                <div className="space-y-5">
                    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                        <MetricCard
                            label="Total Memory Records"
                            value={props.overview.memory_entries_total}
                            sublabel="Append-only JSONL archive"
                            icon={<IconBrain size={16} />}
                        />
                        <MetricCard
                            label="Hypothesis-Eligible"
                            value={adaptive?.memory_summary?.verified_hypothesis_eligible_count ?? eligibleEntries.length}
                            sublabel="Safe for training-scope retrieval"
                            tone="success"
                        />
                        <MetricCard
                            label="Quarantined / Holdout-Guarded"
                            value={adaptive?.memory_summary?.quarantined_count ?? quarantinedEntries.length}
                            sublabel="Excluded from future hypotheses"
                            tone="warning"
                        />
                        <MetricCard
                            label="Correction Overlays"
                            value={props.overview.correction_overlays_total ?? 19}
                            sublabel={`Rejected memory admissions: ${v19?.engine_b_runtime?.rejected_memory_admissions_count ?? 0}`}
                            tone="info"
                        />
                    </div>

                    {/* Epistemic Distinction Guide */}
                    <section className="cf-card p-5 space-y-3">
                        <SectionHeader
                            title="Epistemic Distinction Guide"
                            subtitle="CONFLUENCE AI never confuses stored raw outputs with independently verified scientific conclusions."
                        />
                        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                            {[
                                { label: 'Stored Knowledge', desc: 'All immutable JSONL entries preserved for full auditability, including failed cycles and negative experiments.' },
                                { label: 'Verified & Retrievable', desc: 'Completed, Evidence-Guard-validated, training-only findings eligible for hypothesis generation without holdout leakage.' },
                                { label: 'Unverified Hypotheses', desc: 'AI-proposed falsifiable statements awaiting deterministic historical backtesting.' },
                                { label: 'Rejected Findings', desc: 'Ideas contradicted by deterministic metrics or Evidence Guard — retained so the lab does not repeat known failures.' },
                                { label: 'Quarantined Evidence', desc: 'Legacy pre-protocol, corrupted, incomplete, or holdout-derived records strictly excluded from retrieval.' },
                                { label: 'Application-Level Adaptation', desc: 'Learning occurs via curated memory retrieval, mistake taxonomy, and hypothesis refinement — NOT LLM weight retraining.' },
                            ].map((item) => (
                                <div key={item.label} className="cf-card-soft p-3.5">
                                    <div className="text-xs font-bold" style={{ color: 'var(--accent)' }}>{item.label}</div>
                                    <p className="mt-1 text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>{item.desc}</p>
                                </div>
                            ))}
                        </div>
                    </section>
                </div>
            )}

            {/* 2. VERIFIED FINDINGS */}
            {tab === 'findings' && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="Verified Research Findings"
                        subtitle="Completed reviewer and coordinator conclusions cleared by Evidence Guard."
                    />
                    {verifiedFindings.length === 0 ? (
                        <EmptyState title="No verified findings yet" description="Completed research cycles will append verified findings here." />
                    ) : (
                        <div className="space-y-2.5">
                            {verifiedFindings.slice(0, 15).map((m, i) => (
                                <div key={m.entry_id ?? i} className="cf-card-soft p-4 space-y-1.5">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="text-xs font-bold" style={{ color: 'var(--accent)' }}>{m.agent}</span>
                                        <div className="flex items-center gap-1.5">
                                            <StatusBadge label={m.category ?? 'finding'} tone="success" compact />
                                            <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                {formatUtcDate(m.timestamp_utc)}
                                            </span>
                                        </div>
                                    </div>
                                    <p className="text-xs leading-relaxed" style={{ color: 'var(--text-primary)' }}>{m.summary}</p>
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            )}

            {/* 3. HYPOTHESES */}
            {tab === 'hypotheses' && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="Falsifiable Hypotheses Ledger"
                        subtitle="Every hypothesis requires supporting observations, explicit assumptions, and falsification criteria."
                    />
                    {hypothesisEntries.length === 0 ? (
                        <EmptyState title="No standalone hypotheses found" description="New hypotheses generated by the Market Analyst will be tracked here." />
                    ) : (
                        <div className="space-y-2.5">
                            {hypothesisEntries.slice(0, 15).map((m, i) => (
                                <div key={m.entry_id ?? i} className="cf-card-soft p-4">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="text-xs font-bold">{m.agent ?? 'Market Analyst'}</span>
                                        <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>{formatUtcDate(m.timestamp_utc)}</span>
                                    </div>
                                    <p className="mt-1.5 text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>{m.summary}</p>
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            )}

            {/* 4. MISTAKE & FAILURE ANALYSIS */}
            {tab === 'mistakes' && (
                <section className="cf-card p-5 space-y-5">
                    <SectionHeader
                        title="Learning-From-Mistakes Pipeline"
                        subtitle="A losing trade is NOT automatically classified as a mistake. Normal strategy losses remain separated from execution failures, risk violations, and human interventions."
                    />
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7 text-center">
                        {[
                            'Outcome Recorded',
                            'Failure Taxonomy',
                            'Falsifiable Hypothesis',
                            'Historical Test',
                            'Evidence Review',
                            'Verified Finding',
                            'Candidate Proposal',
                        ].map((step, i) => (
                            <div key={step} className="cf-card-soft p-3">
                                <div className="font-mono text-[10px] font-bold" style={{ color: 'var(--accent)' }}>0{i + 1}</div>
                                <div className="mt-1 text-xs font-bold">{step}</div>
                            </div>
                        ))}
                    </div>
                    <div>
                        <h3 className="text-sm font-bold mb-2">Recorded Research Failure Categories</h3>
                        {Object.keys(failureCounts).length === 0 ? (
                            <EmptyState title="No failure category records indexed yet" description="Post-trade and historical failure classifications will aggregate here." />
                        ) : (
                            <div className="flex flex-wrap gap-2">
                                {Object.entries(failureCounts).map(([cat, count]) => (
                                    <StatusBadge key={cat} label={`${cat.replace(/_/g, ' ')}: ${count}`} tone="warning" />
                                ))}
                            </div>
                        )}
                    </div>
                </section>
            )}

            {/* 5. STRATEGY EVOLUTION */}
            {tab === 'evolution' && (
                <div className="space-y-4">
                    <div className="cf-card p-5 space-y-3">
                        <SectionHeader
                            title="Frozen V1.7.3 Proposals & Strategy Lineage"
                            subtitle="Strategies never auto-promote. All candidate mutations require explicit approval and out-of-sample evidence."
                        />
                        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                            {(v19?.v173_proposals.proposals ?? []).map((p) => (
                                <div key={p.experiment} className="cf-card-soft p-4 space-y-2">
                                    <div className="flex items-center justify-between">
                                        <span className="text-sm font-bold">Experiment {p.experiment}</span>
                                        <StatusBadge label={`${p.arm_count} arms · ${p.status.replace(/_/g, ' ')}`} tone="warning" compact />
                                    </div>
                                    <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>{p.hypothesis}</p>
                                    <div className="text-[11px] font-mono" style={{ color: 'var(--text-muted)' }}>
                                        Scope: {p.scope} · Execution enabled: {p.execution_enabled ? 'Yes' : 'No'}
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                    {adaptive && (
                        <div className="cf-legacy-adapt">
                            <AdaptiveResearchCenter initialState={adaptive} />
                        </div>
                    )}
                </div>
            )}

            {/* 6. PAGINATED RESEARCH MEMORY BROWSER (No more giant scrolling wall!) */}
            {tab === 'memory' && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Paginated Research Memory Browser"
                        subtitle={`Showing ${filteredMemory.length} matching records out of ${props.overview.memory_entries_total} persisted entries (${PAGE_SIZE} per page).`}
                    />

                    {/* Search & Filter Controls */}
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
                                placeholder="Search summaries, symbols, experiments…"
                                className="cf-input pl-9"
                            />
                        </div>
                        <select
                            aria-label="Filter by agent"
                            value={agentFilter}
                            onChange={(e) => {
                                setAgentFilter(e.target.value);
                                setPage(1);
                            }}
                            className="cf-select text-xs"
                        >
                            <option value="all">All agents</option>
                            {distinctAgents.map((a) => (
                                <option key={a} value={a}>{a}</option>
                            ))}
                        </select>
                        <select
                            aria-label="Filter by category"
                            value={categoryFilter}
                            onChange={(e) => {
                                setCategoryFilter(e.target.value);
                                setPage(1);
                            }}
                            className="cf-select text-xs"
                        >
                            <option value="all">All categories</option>
                            {distinctCategories.map((c) => (
                                <option key={c} value={c}>{c}</option>
                            ))}
                        </select>
                        <div className="flex gap-2">
                            <select
                                aria-label="Filter by eligibility"
                                value={eligFilter}
                                onChange={(e) => {
                                    setEligFilter(e.target.value as 'all' | 'eligible' | 'quarantined');
                                    setPage(1);
                                }}
                                className="cf-select text-xs"
                            >
                                <option value="all">All status</option>
                                <option value="eligible">Eligible</option>
                                <option value="quarantined">Quarantined</option>
                            </select>
                            <select
                                aria-label="Sort order"
                                value={sortOrder}
                                onChange={(e) => setSortOrder(e.target.value as 'newest' | 'oldest')}
                                className="cf-select text-xs w-28"
                            >
                                <option value="newest">Newest</option>
                                <option value="oldest">Oldest</option>
                            </select>
                        </div>
                    </div>

                    {/* Paginated Memory Cards */}
                    {pageRows.length === 0 ? (
                        <EmptyState title="No matching memory entries" description="Try broadening your search or clearing active filters." />
                    ) : (
                        <div className="space-y-2.5">
                            {pageRows.map((m, idx) => {
                                const key = m.entry_id ?? `${safePage}-${idx}`;
                                const open = expandedKey === key;
                                const quar = isQuarantined(m);
                                return (
                                    <div key={key} className="cf-card-soft overflow-hidden">
                                        <button
                                            type="button"
                                            onClick={() => setExpandedKey(open ? null : key)}
                                            className="flex w-full flex-wrap items-center justify-between gap-2 p-3.5 text-left cursor-pointer"
                                        >
                                            <div className="flex items-center gap-2 min-w-0">
                                                {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                                                <span className="text-xs font-bold" style={{ color: 'var(--accent)' }}>
                                                    {m.agent ?? 'Agent'}
                                                </span>
                                                <StatusBadge label={(m.category ?? 'memory').replace(/_/g, ' ')} tone="neutral" compact />
                                                <StatusBadge
                                                    label={quar ? 'Quarantined' : 'Eligible'}
                                                    tone={quar ? 'warning' : 'success'}
                                                    compact
                                                />
                                            </div>
                                            <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                {formatUtcDate(m.timestamp_utc)}
                                            </span>
                                        </button>
                                        <div className="px-4 pb-3 text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                                            {m.summary ?? '(No summary text)'}
                                        </div>
                                        {open && (
                                            <div className="border-t p-4 text-xs space-y-2" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface)' }}>
                                                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 font-mono text-[11px]">
                                                    <div><span style={{ color: 'var(--text-muted)' }}>Provider:</span> {m.provider_mode ?? 'local'}</div>
                                                    <div><span style={{ color: 'var(--text-muted)' }}>Model:</span> {m.model_used ?? '—'}</div>
                                                    <div><span style={{ color: 'var(--text-muted)' }}>Stage:</span> {m.evaluation_stage ?? '—'}</div>
                                                    <div><span style={{ color: 'var(--text-muted)' }}>Fallback:</span> {m.used_fallback ? 'Yes' : 'No'}</div>
                                                </div>
                                                <TechnicalDetails summary="Raw Provenance Evidence JSON">
                                                    <pre className="overflow-x-auto font-mono text-[11px]">{JSON.stringify(m.evidence ?? {}, null, 2)}</pre>
                                                </TechnicalDetails>
                                            </div>
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    )}

                    {/* Pagination Footer */}
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t text-xs" style={{ borderColor: 'var(--border-subtle)' }}>
                        <span style={{ color: 'var(--text-muted)' }}>
                            Page {safePage} of {totalPages} ({filteredMemory.length} records)
                        </span>
                        <div className="flex items-center gap-2">
                            <button
                                type="button"
                                disabled={safePage <= 1}
                                onClick={() => setPage((p) => Math.max(1, p - 1))}
                                className="cf-btn cf-btn-outline text-xs py-1 min-h-0"
                            >
                                Previous
                            </button>
                            <button
                                type="button"
                                disabled={safePage >= totalPages}
                                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                                className="cf-btn cf-btn-outline text-xs py-1 min-h-0"
                            >
                                Next
                            </button>
                        </div>
                    </div>
                </section>
            )}

            {/* 7. QUARANTINED EVIDENCE */}
            {tab === 'quarantined' && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="Quarantined & Holdout-Protected Records"
                        subtitle="Preserved immutably for audit transparency and permanently excluded from future hypothesis generation."
                    />
                    {quarantinedEntries.length === 0 ? (
                        <EmptyState title="No quarantined memory entries in loaded slice" description="Quarantined entries are isolated here whenever detected." />
                    ) : (
                        <div className="space-y-2.5">
                            {quarantinedEntries.slice(0, 15).map((m, i) => (
                                <div key={m.entry_id ?? i} className="cf-card-soft p-3.5">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="text-xs font-bold">{m.agent ?? 'Agent'}</span>
                                        <StatusBadge label={m.evidence_classification ?? 'quarantined'} tone="warning" compact />
                                    </div>
                                    <p className="mt-1 text-xs" style={{ color: 'var(--text-muted)' }}>
                                        {m.is_holdout_result ? '[Holdout-derived summary redacted from research view]' : m.summary}
                                    </p>
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            )}

            {/* 8. MATCHED LEARNING EVALUATION (V1.6.2) */}
            {tab === 'evaluation' && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="V1.6.2 Matched Learning-Effectiveness Protocol"
                        subtitle="Evaluates whether application-level adaptive memory improves validation excess return over deterministic and memory-free baselines."
                    />
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                        {[
                            { title: 'Group A — Deterministic Baseline', status: 'Not Evaluated (Awaiting Authorization)' },
                            { title: 'Group B — AI Without Adaptive Memory', status: 'Not Evaluated (Awaiting Authorization)' },
                            { title: 'Group C — AI With Verified Memory', status: 'Not Evaluated (Awaiting Authorization)' },
                        ].map((grp) => (
                            <div key={grp.title} className="cf-card-soft p-4 space-y-2">
                                <div className="text-sm font-bold">{grp.title}</div>
                                <StatusBadge label={grp.status} tone="info" compact />
                                <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                                    Predeclared tasks: {(v19?.v162_status.predeclared_tasks ?? ['EURUSD_H1', 'EURUSD_H4', 'XAUUSD_H4']).join(', ')} · Cutoff: {v19?.v162_status.cutoff_utc ?? '2026-09-28T00:00:00Z'}.
                                </p>
                            </div>
                        ))}
                    </div>
                </section>
            )}

            {/* Phase Q.22.5 — Evidence-Based Research Memory Schema v3 & Proposal Separation */}
            {v19?.rc3_research_intelligence?.research_memory_v3 && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title={`Evidence Memory Schema (${v19.rc3_research_intelligence.research_memory_v3.schema_version})`}
                        subtitle="Proposed memory admissions are strictly isolated from admitted production memory (65 records / 19 overlays / 2,721 quarantined samples preserved untouched)."
                        actions={<StatusBadge label="Proposals Isolated" tone="info" compact />}
                    />
                    <div className="flex flex-wrap gap-1.5 text-[11px] font-mono">
                        {v19.rc3_research_intelligence.research_memory_v3.categories.map((cat) => (
                            <span key={cat} className="cf-card-soft px-2.5 py-1" style={{ color: 'var(--text-primary)' }}>
                                {cat}
                            </span>
                        ))}
                    </div>
                    <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                        <strong>Learning Terminology:</strong> {v19.rc3_research_intelligence.research_memory_v3.learning_terminology.model_fine_tuning}
                    </p>
                </section>
            )}

            {/* Phase R — Operation 06 Reviewed Memory Proposals & Causal Evidence Retrieval */}
            {v19?.rc4_live_ai_activation?.reviewed_memory_summary && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="Operation 06 Memory Proposal Review & Causal Retrieval"
                        subtitle="All 14 Operation 06 proposals reviewed individually in an isolated namespace without mutating production memory (65 records / 19 overlays / 2,721 quarantined untouched)."
                        actions={<StatusBadge label="0 Production Mutations" tone="success" compact />}
                    />
                    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                        <MetricCard
                            label="Proposals Reviewed"
                            value={v19.rc4_live_ai_activation.reviewed_memory_summary.operation_06_proposals_total}
                            sublabel="1 eligible · 2 require correction · 9 scope-restricted · 2 insufficient"
                            tone="brand"
                        />
                        <MetricCard
                            label="Admitted to Production"
                            value={v19.rc4_live_ai_activation.reviewed_memory_summary.operation_06_review_breakdown.admitted_to_production ?? 0}
                            sublabel="Requires explicit separate operator admission"
                            tone="neutral"
                        />
                        <MetricCard
                            label="Causal Evidence Retrieval"
                            value={v19.rc4_live_ai_activation.reviewed_memory_summary.causal_retrieval_enabled ? 'Active (Anti-Leakage)' : 'Inactive'}
                            sublabel="Filters by scope, time boundary & review status"
                            tone="info"
                        />
                        <MetricCard
                            label="Conflict Preservation"
                            value={v19.rc4_live_ai_activation.reviewed_memory_summary.preserves_conflicting_evidence ? 'Enforced' : 'Disabled'}
                            sublabel="Never silently drops contradictory findings"
                            tone="success"
                        />
                    </div>
                </section>
            )}
        </div>
    );
}
