import React, { useState } from 'react';

export interface AdaptiveResearchOverviewState {
    ok?: boolean;
    schema_version?: string;
    research_only?: boolean;
    broker_orders_prohibited?: boolean;
    external_research_controls_disabled_by_default?: boolean;
    protected_holdouts_locked?: boolean;
    memory_summary?: {
        total_records: number;
        verified_hypothesis_eligible_count: number;
        verified_validation_meta_count: number;
        quarantined_count: number;
        counts_by_adaptive_category: Record<string, number>;
        verified_in_sample_recent: Array<{
            entry_id: string;
            experiment_id: string | null;
            symbol: string | null;
            timeframe: string | null;
            adaptive_category: string;
            partition_scope: string;
            finalization_state: string;
            actual_evidence_end_utc: string | null;
            summary: string;
            provider_mode: string;
            used_fallback: boolean;
            overlay_count: number;
        }>;
        quarantined_recent: Array<{
            entry_id: string;
            experiment_id: string | null;
            symbol: string | null;
            timeframe: string | null;
            adaptive_category: string;
            partition_scope: string;
            finalization_state: string;
            summary: string;
            reasons: string[];
        }>;
    };
    failure_taxonomy?: {
        infrastructure_failure_counts: Record<string, number>;
        quantitative_weakness_counts: Record<string, number>;
        recent_audits: Array<{
            experiment_id: string;
            cycle_status: string | null;
            infrastructure_failure_codes: string[];
            quantitative_weakness_codes: string[];
        }>;
        separation_note: string;
    };
    hypothesis_ledger?: {
        total_hypotheses: number;
        counts_by_status: Record<string, number>;
        pending_approval_count: number;
        hypotheses: Array<{
            hypothesis_uuid: string;
            symbol: string;
            timeframe: string;
            status: string;
            operator_approval_status: string;
            proposed_mechanism: string;
            falsification_criteria: string;
            failure_taxonomy_codes: string[];
            eligible_evidence_references: string[];
            evidence_availability_utc: string;
            exploratory_only: boolean;
        }>;
    };
    strategy_lineage?: {
        total_edges: number;
        unique_strategy_specs: number;
        unique_experiment_fingerprints: number;
        duplicate_reconsiderations_logged: number;
        counts_by_mutation: Record<string, number>;
        recent_edges: Array<{
            lineage_edge_id: string;
            parent_strategy_id: string | null;
            child_strategy_id: string;
            mutation_type: string;
            experiment_id: string;
            symbol: string;
            timeframe: string;
            reconsideration_reason: string | null;
        }>;
    };
    duplicate_prevention?: {
        canonical_fingerprinting_active: boolean;
        unique_strategy_specs: number;
        unique_experiment_fingerprints: number;
        duplicate_reconsiderations_logged: number;
    };
    prioritized_proposals?: {
        authorizes_execution: boolean;
        llm_confidence_used_as_probability: boolean;
        disclaimer: string;
        candidates: Array<{
            candidate_id: string;
            title: string;
            symbol: string;
            timeframe: string;
            strategy_name: string;
            direction_mode: string;
            heuristic_priority_score: number;
            recommendation: string;
            authorizes_execution: boolean;
            factor_scores: Record<string, number>;
            penalties: Record<string, number>;
            blocking_reasons: string[];
        }>;
    };
    four_arm_gold_plan?: {
        plan_id: string;
        execution_status: string;
        executed_in_production: boolean;
        epistemic_classification: string;
        protected_holdout_locked: boolean;
        epistemic_warning: string;
        arms: Array<{
            arm_id: string;
            title: string;
            mutation_type: string;
            status: string;
            notes: string;
            strategy_spec_id: string;
            canonical_experiment_fingerprint: string;
        }>;
    };
    learning_effectiveness?: {
        framework_id: string;
        execution_status: string;
        groups: Array<{
            id: string;
            label: string;
            external_ai_calls: string | number;
            memory_retrieval_enabled: boolean;
            candidate_generation: string;
        }>;
        parity_guarantees: string[];
        current_results?: {
            comparison_verdict: string;
            scientific_discipline_note: string;
            groups: Record<string, {
                status: string;
                run_count: number;
                outcome_dimensions: Record<string, unknown>;
            }>;
        };
    };
    trial_registry?: {
        counts: {
            proposed_candidates: number;
            attempted_experiments: number;
            actual_strategy_evaluations: number;
            unique_parameter_configurations: number;
            repeated_regression_checks: number;
            validation_queries: number;
            failed_infrastructure_attempts: number;
            protected_holdout_queries: number;
        };
        statistical_n_trials: number;
        inflation_guard_note: string;
    };
    historical_exposure_restrictions?: {
        total_exposure_records: number;
        cross_dataset_overlaps_count: number;
        protected_holdout_status: string;
        prospective_collection_status: string;
    };
    benchmark_relative_latest?: {
        experiment_id: string;
        symbol: string | null;
        timeframe: string | null;
        evaluation_mode: string | null;
        validation_net_usd: number;
        benchmark_net_usd: number;
        excess_net_usd: number;
        outperforms_benchmark: boolean;
        holdout_evaluated: boolean;
    } | null;
    research_limitations?: string[];
    error?: string;
}

const LIFECYCLE_BADGE_MAP: Record<string, { label: string; cls: string }> = {
    proposed: { label: 'Proposed', cls: 'border-sky-700 bg-sky-950 text-sky-300' },
    approved: { label: 'Approved', cls: 'border-indigo-700 bg-indigo-950 text-indigo-300' },
    running: { label: 'Running', cls: 'border-cyan-700 bg-cyan-950 text-cyan-300' },
    completed: { label: 'Completed', cls: 'border-emerald-700 bg-emerald-950 text-emerald-300' },
    completed_degraded: { label: 'Degraded', cls: 'border-amber-700 bg-amber-950 text-amber-300' },
    degraded: { label: 'Degraded', cls: 'border-amber-700 bg-amber-950 text-amber-300' },
    failed: { label: 'Failed', cls: 'border-rose-700 bg-rose-950 text-rose-300' },
    budget_exhausted: { label: 'Failed (Budget)', cls: 'border-rose-700 bg-rose-950 text-rose-300' },
    falsified: { label: 'Falsified', cls: 'border-fuchsia-700 bg-fuchsia-950 text-fuchsia-300' },
    inconclusive: { label: 'Inconclusive', cls: 'border-slate-600 bg-slate-800 text-slate-300' },
    infrastructure_inconclusive: { label: 'Inconclusive (Infra)', cls: 'border-amber-700 bg-amber-950 text-amber-200' },
    not_executed_awaiting_authorization: { label: 'Awaiting authorization', cls: 'border-amber-600 bg-amber-950/70 text-amber-200' },
    not_executed_planned: { label: 'Awaiting authorization', cls: 'border-amber-600 bg-amber-950/70 text-amber-200' },
    not_evaluated: { label: 'Not evaluated', cls: 'border-slate-700 bg-slate-900 text-slate-400' },
};

function LifecycleBadge({ status }: { status: string }) {
    const item = LIFECYCLE_BADGE_MAP[status] ?? {
        label: status.replace(/_/g, ' '),
        cls: 'border-slate-700 bg-slate-900 text-slate-300',
    };
    return (
        <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${item.cls}`}>
            {item.label}
        </span>
    );
}

export function AdaptiveResearchCenter({
    initialState,
}: {
    initialState: AdaptiveResearchOverviewState | null;
}) {
    const [state, setState] = useState<AdaptiveResearchOverviewState | null>(initialState);
    const [loading, setLoading] = useState(false);
    const [refreshErr, setRefreshErr] = useState<string | null>(null);

    const handleRefresh = async () => {
        setLoading(true);
        setRefreshErr(null);
        try {
            const resp = await fetch('/api/research/adaptive/overview', {
                headers: { Accept: 'application/json' },
            });
            if (!resp.ok) {
                throw new Error(`HTTP ${resp.status}`);
            }
            const data = (await resp.json()) as AdaptiveResearchOverviewState;
            setState(data);
        } catch (err) {
            setRefreshErr(err instanceof Error ? err.message : 'Unable to refresh adaptive research overview.');
        } finally {
            setLoading(false);
        }
    };

    const mem = state?.memory_summary;
    const tax = state?.failure_taxonomy;
    const hyp = state?.hypothesis_ledger;
    const lin = state?.strategy_lineage;
    const prio = state?.prioritized_proposals;
    const plan = state?.four_arm_gold_plan;
    const learn = state?.learning_effectiveness;
    const trials = state?.trial_registry;
    const exp = state?.historical_exposure_restrictions;
    const bench = state?.benchmark_relative_latest;

    return (
        <div className="space-y-6">
            {/* Header & Safety Invariants */}
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <div className="flex flex-wrap items-center gap-2">
                        <h1 className="text-2xl font-bold text-slate-100">Adaptive Research Intelligence (V1.6)</h1>
                        <LifecycleBadge status="not_executed_awaiting_authorization" />
                    </div>
                    <p className="mt-1 text-sm text-slate-400">
                        Verified adaptive memory, separated infrastructure vs. quantitative failure taxonomy, append-only
                        hypothesis ledger, strategy DAG lineage, trial counters, and controlled comparison protocols.
                        External research controls remain disabled unless explicitly authorized.
                    </p>
                </div>
                <button
                    type="button"
                    onClick={handleRefresh}
                    disabled={loading}
                    className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                >
                    {loading ? 'Refreshing…' : 'Refresh Snapshot'}
                </button>
            </div>

            {refreshErr && (
                <div className="rounded-lg border border-rose-800 bg-rose-950/60 px-4 py-2.5 text-xs text-rose-200">
                    Refresh failed: {refreshErr}
                </div>
            )}

            {/* Status Taxonomy Legend */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
                <div className="text-xs font-semibold uppercase tracking-wide text-slate-400 mb-2">
                    Research Lifecycle States
                </div>
                <div className="flex flex-wrap gap-2">
                    {['proposed', 'approved', 'running', 'completed', 'degraded', 'failed', 'falsified', 'inconclusive', 'not_executed_awaiting_authorization'].map(
                        (s) => (
                            <LifecycleBadge key={s} status={s} />
                        )
                    )}
                </div>
            </div>

            {/* Top Summary Cards */}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <div className="text-xs text-slate-400">Verified Memory (Hypothesis-Eligible)</div>
                    <div className="mt-1 text-2xl font-bold text-emerald-300">
                        {mem ? mem.verified_hypothesis_eligible_count : '—'}
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">
                        Validation meta: {mem?.verified_validation_meta_count ?? 0} | Quarantined: {mem?.quarantined_count ?? 0} | Total: {mem?.total_records ?? 0}
                    </div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <div className="text-xs text-slate-400">Hypothesis Ledger &amp; Lineage</div>
                    <div className="mt-1 text-2xl font-bold text-sky-300">
                        {hyp?.total_hypotheses ?? 0} <span className="text-sm font-normal text-slate-400">hypotheses</span>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">
                        Lineage edges: {lin?.total_edges ?? 0} | Unique specs: {lin?.unique_strategy_specs ?? 0}
                    </div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <div className="text-xs text-slate-400">Multiple-Testing Trial Registry</div>
                    <div className="mt-1 text-2xl font-bold text-cyan-300">
                        N = {trials?.statistical_n_trials ?? 0}
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">
                        Actual evals: {trials?.counts.actual_strategy_evaluations ?? 0} | Infra failures (excluded): {trials?.counts.failed_infrastructure_attempts ?? 0}
                    </div>
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
                    <div className="text-xs text-slate-400">Exposure &amp; Holdout Guard</div>
                    <div className="mt-1 text-lg font-bold text-emerald-300">ALL HOLDOUTS LOCKED</div>
                    <div className="mt-1 text-[11px] text-slate-500">
                        Exposure records: {exp?.total_exposure_records ?? 0} | Dataset overlaps: {exp?.cross_dataset_overlaps_count ?? 0} | Prospective: Inactive
                    </div>
                </div>
            </div>

            {/* Verified vs Quarantined Memory */}
            <div className="grid gap-4 lg:grid-cols-2">
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
                    <div className="flex items-center justify-between">
                        <h2 className="text-sm font-semibold text-emerald-300">Verified Hypothesis-Eligible Memory</h2>
                        <span className="text-xs text-slate-400">{mem?.verified_hypothesis_eligible_count ?? 0} record(s)</span>
                    </div>
                    {!mem || mem.verified_in_sample_recent.length === 0 ? (
                        <div className="text-xs text-slate-400">No verified in-sample records currently eligible.</div>
                    ) : (
                        <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                            {mem.verified_in_sample_recent.map((r) => (
                                <div key={r.entry_id} className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-xs">
                                    <div className="flex flex-wrap items-center justify-between gap-1">
                                        <span className="font-mono text-emerald-300">
                                            {r.symbol} {r.timeframe} · {r.adaptive_category}
                                        </span>
                                        <span className="text-[11px] text-slate-400">
                                            ev_end: {r.actual_evidence_end_utc ? r.actual_evidence_end_utc.slice(0, 10) : '—'}
                                        </span>
                                    </div>
                                    <p className="mt-1 text-slate-300">{r.summary}</p>
                                </div>
                            ))}
                        </div>
                    )}
                </div>

                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
                    <div className="flex items-center justify-between">
                        <h2 className="text-sm font-semibold text-amber-300">Quarantined / Non-Eligible Findings</h2>
                        <span className="text-xs text-slate-400">{mem?.quarantined_count ?? 0} record(s)</span>
                    </div>
                    {!mem || mem.quarantined_recent.length === 0 ? (
                        <div className="text-xs text-slate-400">No quarantined records.</div>
                    ) : (
                        <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                            {mem.quarantined_recent.slice(0, 8).map((r) => (
                                <div key={r.entry_id} className="rounded-lg border border-amber-900/40 bg-slate-950/70 p-2.5 text-xs">
                                    <div className="flex flex-wrap items-center justify-between gap-1">
                                        <span className="font-mono text-amber-300">
                                            {r.symbol ?? '—'} {r.timeframe ?? ''} · {r.adaptive_category}
                                        </span>
                                        <span className="text-[11px] text-slate-500">{r.experiment_id ?? r.entry_id.slice(0, 8)}</span>
                                    </div>
                                    <div className="mt-1 flex flex-wrap gap-1">
                                        {r.reasons.map((rs, idx) => (
                                            <span key={idx} className="rounded bg-amber-950/80 px-1.5 py-0.5 text-[10px] text-amber-200">
                                                {rs}
                                            </span>
                                        ))}
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            </div>

            {/* Failure Taxonomy + Benchmark-Relative Performance */}
            <div className="grid gap-4 lg:grid-cols-2">
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
                    <h2 className="text-sm font-semibold text-slate-100">Structured Failure Taxonomy (2-Axis Separation)</h2>
                    <p className="text-[11px] text-slate-400">{tax?.separation_note}</p>
                    <div className="grid grid-cols-2 gap-3 text-xs">
                        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                            <div className="font-semibold text-rose-300 mb-1">Infrastructure Failures</div>
                            {tax && Object.keys(tax.infrastructure_failure_counts).length > 0 ? (
                                Object.entries(tax.infrastructure_failure_counts).map(([k, v]) => (
                                    <div key={k} className="flex justify-between py-0.5 text-slate-300">
                                        <span className="font-mono text-[11px]">{k}</span>
                                        <span className="font-semibold">{v}</span>
                                    </div>
                                ))
                            ) : (
                                <div className="text-slate-500">None logged</div>
                            )}
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                            <div className="font-semibold text-amber-300 mb-1">Quantitative Weaknesses</div>
                            {tax && Object.keys(tax.quantitative_weakness_counts).length > 0 ? (
                                Object.entries(tax.quantitative_weakness_counts).map(([k, v]) => (
                                    <div key={k} className="flex justify-between py-0.5 text-slate-300">
                                        <span className="font-mono text-[11px]">{k}</span>
                                        <span className="font-semibold">{v}</span>
                                    </div>
                                ))
                            ) : (
                                <div className="text-slate-500">None logged</div>
                            )}
                        </div>
                    </div>
                </div>

                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
                    <h2 className="text-sm font-semibold text-slate-100">Latest Benchmark-Relative Performance &amp; Duplicate Guard</h2>
                    {bench ? (
                        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-1.5">
                            <div className="flex items-center justify-between">
                                <span className="font-mono text-cyan-300">
                                    {bench.experiment_id} · {bench.symbol} {bench.timeframe}
                                </span>
                                <span className={`font-semibold ${bench.outperforms_benchmark ? 'text-emerald-300' : 'text-amber-300'}`}>
                                    {bench.outperforms_benchmark ? 'Outperforms Benchmark' : 'Underperforms Benchmark'}
                                </span>
                            </div>
                            <div className="grid grid-cols-3 gap-2 pt-1">
                                <div>
                                    <div className="text-slate-500">Validation Net</div>
                                    <div className="font-mono text-slate-100">${bench.validation_net_usd.toFixed(2)}</div>
                                </div>
                                <div>
                                    <div className="text-slate-500">Passive Benchmark</div>
                                    <div className="font-mono text-slate-100">${bench.benchmark_net_usd.toFixed(2)}</div>
                                </div>
                                <div>
                                    <div className="text-slate-500">Excess Return</div>
                                    <div className={`font-mono ${bench.excess_net_usd >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                        {bench.excess_net_usd >= 0 ? '+' : ''}${bench.excess_net_usd.toFixed(2)}
                                    </div>
                                </div>
                            </div>
                            <div className="text-[11px] text-slate-500">
                                Protocol: {bench.evaluation_mode} · Holdout Evaluated: {bench.holdout_evaluated ? 'YES' : 'NO (Locked)'}
                            </div>
                        </div>
                    ) : (
                        <div className="text-xs text-slate-400">Not evaluated.</div>
                    )}
                    <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs">
                        <div className="font-semibold text-slate-200 mb-1">Duplicate Prevention &amp; Trial Counters</div>
                        <div className="grid grid-cols-2 gap-1 text-[11px] text-slate-400">
                            <span>Proposed candidates: {trials?.counts.proposed_candidates ?? 0}</span>
                            <span>Attempted runs: {trials?.counts.attempted_experiments ?? 0}</span>
                            <span>Strategy evaluations: {trials?.counts.actual_strategy_evaluations ?? 0}</span>
                            <span>Unique configs: {trials?.counts.unique_parameter_configurations ?? 0}</span>
                            <span>Regression checks: {trials?.counts.repeated_regression_checks ?? 0}</span>
                            <span>Validation queries: {trials?.counts.validation_queries ?? 0}</span>
                        </div>
                        <p className="mt-1.5 text-[10px] text-slate-500">{trials?.inflation_guard_note}</p>
                    </div>
                </div>
            </div>

            {/* Prioritized Proposals (Four-Arm Exploratory Plan — Awaiting Authorization) */}
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <h2 className="text-sm font-semibold text-slate-100">
                            Deterministic Experiment Priority Breakdown &amp; Four-Arm Exploratory Plan
                        </h2>
                        <p className="text-[11px] text-slate-400">{prio?.disclaimer}</p>
                    </div>
                    <LifecycleBadge status={plan?.execution_status ?? 'not_executed_awaiting_authorization'} />
                </div>
                {plan?.epistemic_warning && (
                    <div className="rounded-lg border border-amber-800/60 bg-amber-950/40 px-3 py-2 text-xs text-amber-200">
                        {plan.epistemic_warning}
                    </div>
                )}
                <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                        <thead className="border-b border-slate-800 text-slate-400">
                            <tr>
                                <th className="p-2">Candidate</th>
                                <th className="p-2">Direction</th>
                                <th className="p-2">Heuristic Score</th>
                                <th className="p-2">Factor Breakdown</th>
                                <th className="p-2">Status</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70">
                            {(prio?.candidates ?? []).map((c) => (
                                <tr key={c.candidate_id}>
                                    <td className="p-2">
                                        <div className="font-medium text-slate-200">{c.title}</div>
                                        <div className="font-mono text-[10px] text-slate-500">{c.candidate_id}</div>
                                    </td>
                                    <td className="p-2 font-mono text-cyan-300">{c.direction_mode}</td>
                                    <td className="p-2 font-mono font-semibold text-slate-100">
                                        {c.heuristic_priority_score.toFixed(3)}
                                    </td>
                                    <td className="p-2 font-mono text-[10px] text-slate-400">
                                        nov={c.factor_scores.structural_novelty}, fail={c.factor_scores.targeted_failure_mode},
                                        cost={c.factor_scores.estimated_research_cost}, dupPen=-{c.penalties.duplicate_penalty},
                                        expPen=-{c.penalties.exposure_restriction_penalty}
                                    </td>
                                    <td className="p-2">
                                        <LifecycleBadge status="not_executed_planned" />
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            </div>

            {/* Controlled Three-Group Learning Effectiveness Comparison (Not Evaluated) */}
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <h2 className="text-sm font-semibold text-slate-100">
                            Learning-Effectiveness Controlled Comparison (Deterministic vs. Memory-Disabled vs. Memory-Enabled)
                        </h2>
                        <p className="text-[11px] text-slate-400">
                            {learn?.current_results?.scientific_discipline_note}
                        </p>
                    </div>
                    <LifecycleBadge status={learn?.execution_status ?? 'not_executed_awaiting_authorization'} />
                </div>
                <div className="grid gap-3 md:grid-cols-3">
                    {(learn?.groups ?? []).map((g) => {
                        const res = learn?.current_results?.groups?.[g.id];
                        return (
                            <div key={g.id} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-1.5">
                                <div className="font-semibold text-slate-100">{g.label}</div>
                                <div className="text-[11px] text-slate-400">{g.candidate_generation}</div>
                                <div className="flex items-center justify-between pt-1">
                                    <span className="text-slate-500">Memory retrieval:</span>
                                    <span className="font-mono text-slate-200">{g.memory_retrieval_enabled ? 'Enabled' : 'Disabled'}</span>
                                </div>
                                <div className="flex items-center justify-between">
                                    <span className="text-slate-500">Evaluation status:</span>
                                    <LifecycleBadge status={res?.status ?? 'not_evaluated'} />
                                </div>
                                <div className="text-[11px] text-slate-500 pt-1">
                                    Historical &amp; prospective metrics: <strong className="text-slate-300">Not evaluated</strong>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>

            {/* Hypothesis Ledger & Strategy Lineage Tables */}
            <div className="grid gap-4 lg:grid-cols-2">
                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-2">
                    <h2 className="text-sm font-semibold text-slate-100">Append-Only Hypothesis Ledger</h2>
                    {!hyp || hyp.hypotheses.length === 0 ? (
                        <div className="text-xs text-slate-400">
                            No production hypotheses logged yet (offline ledger verified; awaiting operator-approved experiments).
                        </div>
                    ) : (
                        <div className="space-y-2">
                            {hyp.hypotheses.map((h) => (
                                <div key={h.hypothesis_uuid} className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs">
                                    <div className="flex items-center justify-between">
                                        <span className="font-mono text-sky-300">{h.hypothesis_uuid} ({h.symbol} {h.timeframe})</span>
                                        <LifecycleBadge status={h.status} />
                                    </div>
                                    <p className="mt-1 text-slate-300">{h.proposed_mechanism}</p>
                                </div>
                            ))}
                        </div>
                    )}
                </div>

                <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-2">
                    <h2 className="text-sm font-semibold text-slate-100">Directed Acyclic Strategy Lineage</h2>
                    {!lin || lin.recent_edges.length === 0 ? (
                        <div className="text-xs text-slate-400">
                            No production mutation lineage edges logged yet (DAG registry ready; awaiting approved ablations).
                        </div>
                    ) : (
                        <div className="space-y-2">
                            {lin.recent_edges.map((e) => (
                                <div key={e.lineage_edge_id} className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs">
                                    <div className="font-mono text-cyan-300">
                                        {e.parent_strategy_id ?? 'ROOT'} → {e.child_strategy_id}
                                    </div>
                                    <div className="text-[11px] text-slate-400">
                                        {e.mutation_type} · {e.symbol} {e.timeframe} · {e.experiment_id}
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            </div>

            {/* Explicit Research Limitations */}
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-2">
                <h2 className="text-sm font-semibold text-slate-200">Scientific Research Limitations</h2>
                <ul className="list-disc pl-5 text-xs text-slate-400 space-y-1">
                    {(state?.research_limitations ?? []).map((lim, idx) => (
                        <li key={idx}>{lim}</li>
                    ))}
                </ul>
            </div>
        </div>
    );
}
