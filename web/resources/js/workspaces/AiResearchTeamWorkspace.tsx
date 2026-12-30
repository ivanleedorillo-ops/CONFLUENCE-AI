import React, { useMemo } from 'react';
import {
    IconBrain,
    IconCandles,
    IconCheck,
    IconCompass,
    IconLineChart,
    IconShield,
    IconUsers,
} from '../design-system/icons';
import {
    MetricCard,
    PageHeader,
    SectionHeader,
    StatusBadge,
    TechnicalDetails,
    TimelineList,
    type StatusTone,
} from '../design-system/primitives';
import { formatUtcDate, type DashboardProps, type V19StatusPayload, type WorkspaceKey } from '../design-system/types';

const WORKFLOW_STAGES = [
    { key: 'market_analyst', label: 'Market Analyst', desc: 'Regime & falsifiable hypothesis' },
    { key: 'strategy_researcher', label: 'Strategy Researcher', desc: 'Approved template & parameters' },
    { key: 'risk_analyst', label: 'Risk Analyst', desc: 'Execution cost & exposure audit' },
    { key: 'deterministic_backtest', label: 'Deterministic Backtest', desc: 'Authoritative Python simulator' },
    { key: 'backtest_reviewer', label: 'Backtest Reviewer', desc: 'OOS & overfitting critique' },
    { key: 'research_coordinator', label: 'Research Coordinator', desc: 'Evidence-based conclusion' },
    { key: 'memory_proposal', label: 'Memory / Proposal', desc: 'Appended JSONL & proposal' },
];

function agentVisual(role: string) {
    const r = role.toLowerCase();
    if (r.includes('market')) return { icon: <IconCandles size={18} />, accent: 'var(--accent)', label: 'Market Regime & Hypothesis' };
    if (r.includes('strategy')) return { icon: <IconCompass size={18} />, accent: 'var(--info)', label: 'Template & Parameter Design' };
    if (r.includes('risk')) return { icon: <IconShield size={18} />, accent: 'var(--warning)', label: 'Exposure & Cost Challenge' };
    if (r.includes('review')) return { icon: <IconLineChart size={18} />, accent: 'var(--error)', label: 'Out-of-Sample Critique' };
    return { icon: <IconBrain size={18} />, accent: 'var(--accent-strong)', label: 'Synthesis & Governance' };
}

function runtimeStateBadge(state: string): { label: string; tone: StatusTone } {
    const s = (state || 'offline').toLowerCase();
    if (s === 'analyzing' || s === 'researching' || s === 'reviewing') return { label: s[0].toUpperCase() + s.slice(1), tone: 'success' };
    if (s === 'queued' || s === 'waiting_for_evidence' || s === 'waiting_for_authorization') return { label: s.replace(/_/g, ' '), tone: 'info' };
    if (s === 'standby') return { label: 'Standby', tone: 'brand' };
    if (s === 'degraded') return { label: 'Degraded', tone: 'warning' };
    if (s === 'failed') return { label: 'Failed', tone: 'error' };
    return { label: 'Offline (Worker Idle)', tone: 'neutral' };
}

export default function AiResearchTeamWorkspace({
    props,
    v19,
    onNavigate,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    onNavigate: (page: WorkspaceKey) => void;
}) {
    const worker = props.labState.worker;
    const workerEnabled = Boolean(worker.state.enabled);
    const currentJobId = worker.state.current_job_id;
    const currentStage = String(worker.state.current_stage ?? '');
    const completedAgents = new Set((worker.state.completed_agents ?? []).map((x) => x.toLowerCase()));

    const memoryByAgent = useMemo(() => {
        const map = new Map<string, typeof props.researchMemory>();
        for (const m of props.researchMemory) {
            if (m.is_holdout_result || m.derived_from_holdout) continue;
            const k = (m.agent || 'Unknown').toLowerCase();
            const arr = map.get(k) ?? [];
            arr.push(m);
            map.set(k, arr);
        }
        return map;
    }, [props.researchMemory]);

    // Real chronological activity timeline from actual research memory & experiments (zero fabricated dialogue!)
    const activityTimeline = useMemo(() => {
        const items: Array<{ id: string; timestamp: string; title: string; detail: string; tone: StatusTone; meta?: string }> = [];
        for (const exp of props.experiments.slice(0, 6)) {
            items.push({
                id: `exp-${exp.uuid}`,
                timestamp: formatUtcDate(exp.finished_at ?? exp.created_at),
                title: `Experiment ${exp.status}: ${exp.name}`,
                detail: `${exp.dataset?.symbol ?? ''} ${exp.dataset?.timeframe ?? ''} · Provider: ${exp.ai_provider ?? 'local_deterministic'} (${exp.ai_model ?? 'local'})${exp.degraded ? ` · Degraded: ${exp.degraded_reason ?? 'fallback'}` : ''}`,
                tone: exp.status === 'failed' ? 'error' : exp.degraded ? 'warning' : 'success',
                meta: exp.latest_run ? `Trades: ${exp.latest_run.trade_count} · Net: ${exp.latest_run.net_profit ?? 'N/A'}` : undefined,
            });
        }
        for (const mem of props.researchMemory.filter((m) => !m.is_holdout_result && !m.derived_from_holdout).slice(0, 8)) {
            items.push({
                id: `mem-${mem.entry_id ?? Math.random()}`,
                timestamp: formatUtcDate(mem.timestamp_utc),
                title: `${mem.agent ?? 'Research Agent'} — ${(mem.category ?? 'finding').replace(/_/g, ' ')}`,
                detail: (mem.summary ?? '').slice(0, 220),
                tone: mem.used_fallback ? 'warning' : 'info',
                meta: `${mem.provider_mode ?? 'local'}${mem.model_used ? ` · ${mem.model_used}` : ''}${mem.tokens_used ? ` · ${mem.tokens_used} tok` : ''}`,
            });
        }
        return items.sort((a, b) => b.timestamp.localeCompare(a.timestamp)).slice(0, 14);
    }, [props.experiments, props.researchMemory]);

    const engineB = v19?.dual_engine_health.engine_b as Record<string, unknown> | undefined;

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Multi-Agent Workforce"
                title="AI Research"
                italicAccent="Team"
                subtitle="Monitors all five specialized research roles with honest runtime state separation (Configured vs Executing), real workflow progression, and evidence-backed activity timelines."
                actions={
                    <button type="button" onClick={() => onNavigate('lab')} className="cf-btn cf-btn-primary text-xs">
                        Launch Controlled Experiment →
                    </button>
                }
            />

            {/* Top Workforce Status Metrics */}
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <MetricCard
                    label="Configured Roles"
                    value={props.agents.length}
                    sublabel="Registered in MariaDB (never auto-executes)"
                    icon={<IconUsers size={16} />}
                />
                <MetricCard
                    label="Runtime Workforce State"
                    value={currentJobId ? 'Executing' : workerEnabled ? 'Standby' : 'Offline (Idle)'}
                    sublabel={currentJobId ? `Active Job: ${currentJobId}` : `Engine B: ${v19?.engine_b_runtime?.workload_state ?? String(engineB?.status ?? 'IDLE')}`}
                    tone={currentJobId ? 'success' : workerEnabled ? 'brand' : 'neutral'}
                />
                <MetricCard
                    label="External Provider Policy"
                    value={props.labState.nvidia_nim.enabled ? 'NVIDIA NIM Ready' : 'Local Deterministic'}
                    sublabel={`Ceiling: 5 req / 12k tok per job · 25 req / 50k tok/UTC day · 0 retries`}
                    tone="info"
                />
                <MetricCard
                    label="Verified Memory Entries"
                    value={props.overview.memory_entries_total}
                    sublabel="Append-only evidence (0 hidden chain-of-thought exposed)"
                    tone="brand"
                />
            </div>

            {/* 7-Stage Research Pipeline Visualization */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Evidence-Driven Research Pipeline"
                    subtitle="Deterministic backtesting remains the authoritative source of all performance metrics. Agents never place broker orders."
                />
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-7">
                    {WORKFLOW_STAGES.map((stage, idx) => {
                        const isDone = completedAgents.has(stage.key) || (!currentJobId && props.overview.experiments_completed > 0);
                        const isActive = currentJobId && currentStage.toLowerCase().includes(stage.key.split('_')[0]);
                        return (
                            <div
                                key={stage.key}
                                className="cf-card-soft p-3 flex flex-col justify-between"
                                style={{
                                    borderColor: isActive ? 'var(--accent)' : undefined,
                                    background: isActive ? 'var(--accent-soft)' : undefined,
                                }}
                            >
                                <div className="flex items-center justify-between gap-1">
                                    <span className="font-mono text-[10px] font-bold" style={{ color: 'var(--text-muted)' }}>
                                        0{idx + 1}
                                    </span>
                                    {isActive ? (
                                        <StatusBadge label="Running" tone="success" compact />
                                    ) : isDone && currentJobId ? (
                                        <IconCheck size={14} className="text-[var(--success)]" />
                                    ) : (
                                        <span className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                                            {currentJobId ? 'Pending' : 'Ready'}
                                        </span>
                                    )}
                                </div>
                                <div className="mt-2 text-xs font-bold leading-snug" style={{ color: 'var(--text-primary)' }}>
                                    {stage.label}
                                </div>
                                <div className="mt-0.5 text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                                    {stage.desc}
                                </div>
                            </div>
                        );
                    })}
                </div>
            </section>

            {/* Five Specialized Agent Cards */}
            <section>
                <SectionHeader
                    title="Five Research Agent Profiles"
                    subtitle="Distinguishes database configuration ('Configured') from real runtime execution ('Offline', 'Standby', 'Analyzing', 'Researching', 'Reviewing')."
                />
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                    {props.agents.map((agent) => {
                        const vis = agentVisual(agent.role || agent.name);
                        const rt = runtimeStateBadge(agent.runtime_activity_state ?? 'offline');
                        const entries = memoryByAgent.get(agent.name.toLowerCase()) ?? [];
                        const latest = entries[0];
                        return (
                            <article key={agent.uuid} className="cf-card p-5 flex flex-col justify-between space-y-4">
                                <div className="space-y-3">
                                    <div className="flex items-start justify-between gap-3">
                                        <div className="flex items-center gap-2.5">
                                            <div
                                                className="flex h-10 w-10 items-center justify-center rounded-xl"
                                                style={{ background: 'var(--accent-soft)', color: vis.accent }}
                                            >
                                                {vis.icon}
                                            </div>
                                            <div>
                                                <h3 className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                                                    {agent.name}
                                                </h3>
                                                <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                                                    {vis.label}
                                                </div>
                                            </div>
                                        </div>
                                        <StatusBadge label={rt.label} tone={rt.tone} compact />
                                    </div>

                                    <dl className="grid grid-cols-2 gap-2 rounded-lg p-3 text-xs" style={{ background: 'var(--bg-surface-2)' }}>
                                        <div>
                                            <dt className="text-[11px]" style={{ color: 'var(--text-muted)' }}>DB Config</dt>
                                            <dd className="font-semibold capitalize">{agent.configured_status ?? agent.status}</dd>
                                        </div>
                                        <div>
                                            <dt className="text-[11px]" style={{ color: 'var(--text-muted)' }}>Logged Outputs</dt>
                                            <dd className="font-mono font-bold tabular-nums">{entries.length}</dd>
                                        </div>
                                        <div>
                                            <dt className="text-[11px]" style={{ color: 'var(--text-muted)' }}>Provider</dt>
                                            <dd className="truncate font-mono text-[11px]">{agent.provider ?? 'local_deterministic'}</dd>
                                        </div>
                                        <div>
                                            <dt className="text-[11px]" style={{ color: 'var(--text-muted)' }}>Model</dt>
                                            <dd className="truncate font-mono text-[11px]">{agent.model ?? 'local-v1'}</dd>
                                        </div>
                                    </dl>

                                    {latest && (
                                        <div className="text-xs">
                                            <div className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--text-muted)' }}>
                                                Latest Structured Finding ({latest.timestamp_utc?.slice(0, 10)})
                                            </div>
                                            <p className="leading-relaxed line-clamp-3" style={{ color: 'var(--text-secondary)' }}>
                                                {latest.summary}
                                            </p>
                                        </div>
                                    )}
                                </div>

                                <div className="border-t pt-2.5 flex items-center justify-between text-[11px]" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    <span>Last active: {formatUtcDate(agent.last_active_at)}</span>
                                    <span className="font-semibold" style={{ color: 'var(--accent)' }}>No broker API access</span>
                                </div>
                            </article>
                        );
                    })}
                </div>
            </section>

            {/* Real Chronological Research Activity Timeline */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Chronological Workforce Activity Timeline"
                    subtitle="Actual persisted experiment events and agent outputs (never fabricated chat transcripts or private reasoning traces)."
                />
                <TimelineList items={activityTimeline} />
                <TechnicalDetails summary="Agent Safety & Evidence Guardrails">
                    <ul className="list-disc pl-4 space-y-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
                        <li>All five agents pass outputs through strict Pydantic schema validation and Deterministic Evidence Guard before archival.</li>
                        <li>Hidden model chain-of-thought is never stored or displayed (`enable_thinking=false` for Qwen 4 research calls).</li>
                        <li>LLM agents never receive a reference to `DemoExecutionGateway` or MT5 broker order APIs.</li>
                    </ul>
                </TechnicalDetails>
            </section>

            {/* Phase Q.22.3 — rc3 AI Research Intelligence & Mock vs Live Budget Governance */}
            {v19?.rc3_research_intelligence?.ai_research_intelligence && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="AI Research Governance & Mock-vs-Live Inference Boundary"
                        subtitle="Structured 11-field inter-agent messaging, deterministic proposal firewall, and conservative pilot inference ceilings."
                        actions={
                            <StatusBadge
                                label={
                                    v19.rc3_research_intelligence.ai_research_intelligence.external_inference_active
                                        ? 'Live External Active'
                                        : 'Offline / Mock Deterministic Only'
                                }
                                tone={v19.rc3_research_intelligence.ai_research_intelligence.external_inference_active ? 'warning' : 'info'}
                                compact
                            />
                        }
                    />
                    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                        <MetricCard
                            label="Configured Model"
                            value={v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.configured_model}
                            sublabel="Requires separate live grant before external calls"
                        />
                        <MetricCard
                            label="Per-Cycle Ceiling"
                            value={`${v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_requests_per_cycle} req / ${(v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_tokens_per_cycle / 1000).toFixed(0)}k tok`}
                            sublabel={`Concurrency: ${v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_concurrency} · Retries: ${v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.automatic_retries}`}
                            tone="brand"
                        />
                        <MetricCard
                            label="Daily Pilot Ceiling"
                            value={`${v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_requests_per_day} req / ${(v19.rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_tokens_per_day / 1000).toFixed(0)}k tok`}
                            sublabel="No uncontrolled model fallback or loops"
                            tone="info"
                        />
                        <MetricCard
                            label="Proposal Firewall"
                            value={v19.rc3_research_intelligence.ai_research_intelligence.proposal_firewall_active ? 'Active' : 'Inactive'}
                            sublabel="Blocks code exec, holdout access & broker orders"
                            tone="success"
                        />
                    </div>
                </section>
            )}

            {/* Scoped provider usage and archived operation evidence */}
            {v19?.rc4_live_ai_activation && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title={v19.version + " · NVIDIA NIM · " + v19.rc4_live_ai_activation.configured_model}
                        subtitle={v19.rc4_live_ai_activation.model_availability_note}
                        actions={
                            <StatusBadge
                                label={`Model Check: ${v19.rc4_live_ai_activation.model_availability_status}`}
                                tone="neutral"
                                compact
                            />
                        }
                    />
                    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                        <MetricCard
                            label="Grant V2 Per-Job Split"
                            value={`${v19.rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_catalog_requests} cat + ${v19.rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_inference_requests} inf`}
                            sublabel={`Max ${v19.rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_total_http_requests} HTTP · ${(v19.rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_tokens / 1000).toFixed(0)}k tok · ${v19.rc4_live_ai_activation.grant_v2_status.per_job_ceilings.grant_ttl_seconds}s TTL`}
                            tone="brand"
                        />
                        <MetricCard
                            label="Active V2 Grant"
                            value={v19.rc4_live_ai_activation.grant_v2_status.active_grant_present ? 'Active' : 'None (Disabled)'}
                            sublabel={`Default external inference: ${v19.rc4_live_ai_activation.external_inference_enabled_by_default ? 'ON' : 'OFF'}`}
                            tone={v19.rc4_live_ai_activation.grant_v2_status.active_grant_present ? 'warning' : 'neutral'}
                        />
                        <MetricCard
                            label="Confirmed HTTP responses"
                            value={`${v19.rc4_live_ai_activation.budget_ledger_v2.catalog_requests_confirmed} cat / ${v19.rc4_live_ai_activation.budget_ledger_v2.inference_requests_confirmed} inf`}
                            sublabel={`Total HTTP: ${v19.rc4_live_ai_activation.budget_ledger_v2.total_http_requests_confirmed}/${v19.rc4_live_ai_activation.budget_ledger_v2.daily_http_limit} · Unresolved: ${v19.rc4_live_ai_activation.budget_ledger_v2.historical_unresolved_requests_total}`}
                            tone="info"
                        />
                        <MetricCard
                            label="Operation 07 AI Pilot"
                            value={v19.rc4_live_ai_activation.operation_07_status.status.replace('OPERATION_', '').replaceAll('_', ' ').toLowerCase()}
                            sublabel={`Grant ${v19.rc4_live_ai_activation.operation_07_status.grant_closed ? 'closed' : 'see current status'} · Broker: ${v19.rc4_live_ai_activation.broker_execution_authority}`}
                            tone="warning"
                        />
                    </div>
                    <OperationEvidence data={v19.rc4_live_ai_activation} />
                </section>
            )}
        </div>
    );
}

function OperationEvidence({ data }: { data: NonNullable<V19StatusPayload['rc4_live_ai_activation']> }) {
    const op = data.operation_07_status;
    const op7a = data.operation_07a_status;
    const gen = data.operation_genesis_status;
    const gen2 = data.operation_genesis_ii_status;
    const gen3 = data.operation_genesis_iii_status;
    const daily = data.budget_ledger_v2;
    return (
        <div className="space-y-3 text-sm break-words">
            {gen3?.present && (
                <div className="cf-card-soft p-4 space-y-3 text-xs border" style={{ borderColor: 'var(--border-subtle)' }}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="font-bold text-sm" style={{ color: 'var(--text-primary)' }}>
                            Operation Genesis III · {gen3.release ?? '2.0.0-rc5.3'} · {gen3.overall_status}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                            <StatusBadge
                                label={gen3.live_nvidia_active ? 'LIVE_NVIDIA' : 'UNAVAILABLE (External Pending Approval)'}
                                tone={gen3.live_nvidia_active ? 'success' : 'neutral'}
                                compact
                            />
                            <StatusBadge label={`Execution: ${gen3.execution_authority}`} tone="error" compact />
                        </div>
                    </div>

                    {gen3.nvidia_reliability && (
                        <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                            <MetricCard
                                label="Streaming Transport"
                                value={gen3.streaming_support_status.replaceAll('_', ' ')}
                                sublabel={`First-content ${gen3.nvidia_reliability.first_content_timeout_policy_s}s · Idle ${gen3.nvidia_reliability.read_idle_timeout_policy_s}s · Abs ${gen3.nvidia_reliability.absolute_diagnostic_deadline_s}s · 0 retries`}
                                tone="info"
                            />
                            <MetricCard
                                label="Genesis III Live Calls"
                                value={`${gen3.nvidia_reliability.genesis_iii_http_requests} HTTP / ${gen3.nvidia_reliability.genesis_iii_confirmed_tokens} tok`}
                                sublabel={`Status: ${gen3.external_authorization_status} · ${gen3.nvidia_reliability.offline_fault_injection_tests_passed} offline tests passed`}
                                tone="neutral"
                            />
                            <MetricCard
                                label="Historical Unresolved"
                                value={`${gen3.nvidia_reliability.historical_unresolved_tokens_preserved.toLocaleString()} tok`}
                                sublabel={`${gen3.nvidia_reliability.historical_unresolved_requests} archived requests preserved intact`}
                                tone="warning"
                            />
                            <MetricCard
                                label="Operation 08 Deterministic"
                                value={gen3.operation_08?.overall_qualification ?? 'NO_VALIDATED_STRATEGY_AVAILABLE'}
                                sublabel={`${gen3.operation_08?.primary_trials ?? 0} primary · ${gen3.operation_08?.stress_trials ?? 0} stress · ${gen3.operation_08?.replay_invocations ?? 0}/${gen3.operation_08?.max_replay_invocations ?? 48} replays · N=${gen3.operation_08?.cumulative_trial_denominator ?? 142}`}
                                tone="brand"
                            />
                        </div>
                    )}

                    <div style={{ color: 'var(--text-secondary)' }}>
                        OP06-T23 Stress Gap: <strong>{gen3.operation_08?.op06_t23_stress_gap_resolved ? 'RESOLVED' : 'UNRESOLVED'}</strong> · OP07-T11 Matched: <strong>{gen3.operation_08?.op07_t11_sample_status ?? 'PENDING'}</strong> · Confirmation: <strong>{gen3.independent_confirmation?.primary_classification ?? 'BLOCKED'}</strong> (0 holdout rows) · Parity: <strong>Offline {gen3.research_shadow_parity?.offline_fixture_parity ?? '—'} / Candidate {gen3.research_shadow_parity?.candidate_forward_shadow_parity ?? '—'}</strong> · OS Isolation: <strong>{gen3.windows_os_isolation?.status ?? '—'}</strong>
                    </div>

                    {gen3.strategy_qualification_matrix && gen3.strategy_qualification_matrix.length > 0 && (
                        <div className="space-y-1.5">
                            <div className="font-semibold uppercase tracking-wider text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                Strategy Qualification Center (Operation 08 — Previously Exposed Pre-Seal Partitions)
                            </div>
                            <div className="overflow-x-auto">
                                <table className="w-full text-left font-mono text-[11px]">
                                    <thead>
                                        <tr style={{ color: 'var(--text-muted)' }}>
                                            <th className="pr-2 py-1">Trial</th>
                                            <th className="pr-2 py-1">Strategy / Scope</th>
                                            <th className="pr-2 py-1">Tr/Val N</th>
                                            <th className="pr-2 py-1">Val Net / Exp</th>
                                            <th className="pr-2 py-1">1.5x Stress</th>
                                            <th className="pr-2 py-1">Max DD</th>
                                            <th className="pr-2 py-1">Holm p / DSR</th>
                                            <th className="pr-2 py-1">Classification</th>
                                            <th className="py-1">Block Reason</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {gen3.strategy_qualification_matrix.map((row) => (
                                            <tr key={row.trial_id} className="border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                                                <td className="pr-2 py-1 font-semibold">{row.trial_id}</td>
                                                <td className="pr-2 py-1">{row.instrument} {row.timeframe} · {row.strategy_name} ({row.entry_mode})</td>
                                                <td className="pr-2 py-1">{row.train_trades}/{row.val_trades}</td>
                                                <td className="pr-2 py-1">
                                                    {row.val_net_usd != null ? `$${row.val_net_usd.toFixed(2)}` : '—'} / {row.val_expectancy_usd != null ? `$${row.val_expectancy_usd.toFixed(2)}` : '—'}
                                                </td>
                                                <td className="pr-2 py-1">{row.stress_1_5x_net_usd != null ? `$${row.stress_1_5x_net_usd.toFixed(2)}` : '—'}</td>
                                                <td className="pr-2 py-1">{row.val_max_dd_pct != null ? `${row.val_max_dd_pct.toFixed(2)}%` : '—'}</td>
                                                <td className="pr-2 py-1">
                                                    {row.holm_adj_p != null ? row.holm_adj_p.toFixed(4) : 'N/A'} / {row.dsr_probability != null ? row.dsr_probability.toFixed(3) : 'N/A'}
                                                </td>
                                                <td className="pr-2 py-1 font-semibold">{row.statistical_qualification}</td>
                                                <td className="py-1">{row.failed_gates.join(', ') || 'None'}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>
                    )}

                    {gen3.experiment3_18_gates && gen3.experiment3_18_gates.length > 0 && (
                        <TechnicalDetails summary={`Read-Only Experiment 3 Readiness Checklist (${gen3.experiment3_readiness?.gates_passed_of_17_operational ?? 0}/17 Operational Gates Passed · E3-18 ${gen3.experiment3_readiness?.e3_18_operator_authorization ?? 'PENDING_OPERATOR'} · Execution DENIED)`}>
                            <div className="overflow-x-auto pt-1">
                                <table className="w-full text-left font-mono text-[11px]">
                                    <thead>
                                        <tr style={{ color: 'var(--text-muted)' }}>
                                            <th className="pr-2 py-1">Gate</th>
                                            <th className="pr-2 py-1">Requirement</th>
                                            <th className="pr-2 py-1">Status</th>
                                            <th className="py-1">Detail / Action</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {gen3.experiment3_18_gates.map((g) => (
                                            <tr key={g.gate_id} className="border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                                                <td className="pr-2 py-1 font-semibold">{g.gate_id}</td>
                                                <td className="pr-2 py-1">{g.requirement}</td>
                                                <td className="pr-2 py-1 font-semibold">{g.status}</td>
                                                <td className="py-1">{g.failure_reason ?? g.required_corrective_action ?? 'Verified'}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </TechnicalDetails>
                    )}
                </div>
            )}
            <p>{op.source} · {op.timestamp ?? 'No timestamp'}</p>
            {op.primary_completed !== undefined && (
                <>
                    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                        <MetricCard label="Primary trials" value={op.primary_completed + '/' + op.planned_primary_trials}
                            sublabel={op.stress_completed + '/' + op.planned_execution_aware_stress_trials + ' stress trials'} />
                        <MetricCard label="Historical replays" value={String(op.replays)} sublabel={op.trades + ' closed trades'} />
                        <MetricCard label="Qualified" value={String(op.qualified)}
                            sublabel={op.rejected + ' rejected · ' + op.inconclusive + ' inconclusive'} />
                        <MetricCard label="Isolated proposals" value={String(op.proposals)}
                            sublabel={op.t12_untouched ? 'T12 untouched' : 'See trial records'} />
                    </div>
                    <p>{op.catalog_verified ? 'Catalog verified' : 'Catalog unverified'} · {op.error === 'timeout' ? 'First inference timed out' : op.inference}
                        {' · '}{op.latency_ms != null ? (op.latency_ms / 1000).toFixed(3) + ' s' : 'Latency unavailable'}
                        {' · '}{op.validated_responses} validated live responses</p>
                    <p>{op.transport} · {op.timeout_profile} · {op.unresolved_tokens} unresolved tokens in Operation 07
                        {op.original_stress_gap && ' · OP06-T23 stress gap unresolved'}</p>
                </>
            )}
            {op7a?.present && (
                <p>
                    Original Op 07A · {op7a.live_inference ?? op7a.status} · {op7a.response_integrity ?? 'unvalidated'} · HTTP {op7a.http_status ?? '—'} ·{' '}
                    {op7a.latency_ms != null ? `${(op7a.latency_ms / 1000).toFixed(2)} s` : '—'} · {op7a.confirmed_tokens ?? 0} tok · Grant {op7a.grant_status ?? '—'}
                </p>
            )}
            {gen?.present && (
                <div className="cf-card-soft p-3 space-y-1 text-xs">
                    <div className="font-bold">
                        Operation Genesis · {gen.overall_status} (Phase: {gen.current_phase ?? '—'})
                    </div>
                    <div>
                        Phases passed: {gen.completed_phases.length}/{gen.completed_phases.length + gen.remaining_phases.length} · HTTP {gen.http_requests_used}/{gen.http_requests_ceiling} · Tokens {gen.tokens_confirmed}/{gen.tokens_ceiling}
                        {gen.elapsed_seconds != null ? ` · Elapsed ${gen.elapsed_seconds.toFixed(1)} s` : ''}
                    </div>
                    <div>
                        07A Follow-up: {String(gen.op07a_followup?.status ?? 'NOT_STARTED')} · 07B: {String(gen.op07b?.status ?? 'NOT_STARTED')} · Op 08: {String(gen.op08?.status ?? 'NOT_STARTED')} · Exp 3: {String(gen.experiment3_readiness?.status ?? 'NOT_STARTED')}
                    </div>
                </div>
            )}
            {gen2?.present && (
                <div className="cf-card-soft p-3 space-y-2 text-xs">
                    <div className="font-bold">
                        Operation Genesis II · {gen2.overall_status} (Phase: {gen2.current_phase ?? '—'})
                    </div>
                    <div>
                        Completed: {gen2.completed_phases.length} · Blocked: {gen2.blocked_phases.length} · Remaining: {gen2.remaining_phases.length} · HTTP {gen2.http_requests_used}/{gen2.http_requests_ceiling} ({gen2.inference_requests_used} inf, {gen2.catalog_requests_used} cat) · Confirmed {gen2.tokens_confirmed}/{gen2.tokens_ceiling} tok
                        {gen2.remaining_budget_seconds != null ? ` · Time left ${Math.round(gen2.remaining_budget_seconds / 60)}m` : ''}
                    </div>
                    <div>
                        07B Attempt 2: {String(gen2.op07b_attempt2?.status ?? 'NOT_STARTED')} · Op 08: {String(gen2.op08?.status ?? 'NOT_STARTED')} · Confirmation: {String(gen2.independent_confirmation?.status ?? 'NOT_STARTED')} · OS Isolation: {String(gen2.windows_isolation?.status ?? 'NOT_STARTED')} · Exp 3: {String(gen2.experiment3_readiness?.status ?? 'NOT_STARTED')}
                    </div>
                    {gen2.current_blocker && <div style={{ color: 'var(--warning)' }}>Blocker: {gen2.current_blocker}</div>}
                    {gen2.agent_token_accounting && gen2.agent_token_accounting.length > 0 && (
                        <div className="overflow-x-auto pt-1">
                            <table className="w-full text-left font-mono text-[11px]">
                                <thead>
                                    <tr style={{ color: 'var(--text-muted)' }}>
                                        <th className="pr-2">Agent</th>
                                        <th className="pr-2">Est/Res In</th>
                                        <th className="pr-2">Min/Cap Out</th>
                                        <th className="pr-2">Confirmed (In+Out=Tot)</th>
                                        <th className="pr-2">Finish / State</th>
                                        <th>Latency</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {gen2.agent_token_accounting.map((r) => (
                                        <tr key={r.agent_role}>
                                            <td className="pr-2 font-semibold">{r.agent_role}</td>
                                            <td className="pr-2">{r.estimated_input_tokens}/{r.input_reservation_upper_bound}</td>
                                            <td className="pr-2">{r.required_min_completion_headroom}/{r.effective_provider_output_cap}</td>
                                            <td className="pr-2">
                                                {r.confirmed_provider_input_tokens ?? '—'}+{r.confirmed_provider_output_tokens ?? '—'}={r.confirmed_aggregate_tokens ?? '—'}
                                            </td>
                                            <td className="pr-2">{r.finish_reason ?? '—'} / {r.validation_state ?? '—'}</td>
                                            <td>{r.latency_ms != null ? `${(r.latency_ms / 1000).toFixed(1)}s` : '—'}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </div>
            )}
            <p>UTC today · {daily.daily_http_limit - daily.available_daily_http_requests} of {daily.daily_http_limit} HTTP slots used or reserved
                {' · '}{daily.confirmed_tokens} confirmed · {daily.reserved_tokens} reserved · {daily.unresolved_tokens} unresolved tokens</p>
            <p>Daily limits · {daily.daily_inference_limit} inference requests · {daily.daily_token_limit} tokens · {daily.available_daily_inference_tokens} tokens available</p>
            <p>All dates · {daily.historical_unresolved_tokens} unresolved tokens · Current agent {daily.current_agent ?? 'none'}</p>
        </div>
    );
}
