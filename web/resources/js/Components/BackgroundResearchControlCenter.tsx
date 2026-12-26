import React, { useState } from 'react';
import { router } from '@inertiajs/react';
import { LabAndWorkerState, LabDatasetOption } from './ExperimentationLab';

function formatUtc(iso: string | null | undefined): string {
    if (!iso) return 'None recorded';
    return iso.replace('T', ' ').slice(0, 19) + ' UTC';
}

function jobStatusBadge(status: string): string {
    switch (status) {
        case 'completed':
            return 'border-emerald-700 bg-emerald-950 text-emerald-200';
        case 'completed_degraded':
            return 'border-amber-700 bg-amber-950 text-amber-200';
        case 'running':
        case 'validating':
            return 'border-cyan-700 bg-cyan-950 text-cyan-200';
        case 'queued':
        case 'recoverable':
            return 'border-slate-700 bg-slate-900 text-slate-200';
        case 'paused':
            return 'border-amber-800 bg-amber-950/60 text-amber-300';
        case 'budget_exhausted':
        case 'interrupted':
        case 'failed':
            return 'border-rose-700 bg-rose-950 text-rose-200';
        case 'cancelled':
            return 'border-slate-700 bg-slate-950 text-slate-400';
        default:
            return 'border-slate-700 bg-slate-950 text-slate-300';
    }
}

export function BackgroundResearchControlCenter({
    datasets,
    labState,
}: {
    datasets: LabDatasetOption[];
    labState: LabAndWorkerState;
}) {
    const validDatasets = datasets.filter((d) => d.status !== 'invalid');
    const [busy, setBusy] = useState<string | null>(null);
    const [dsUuid, setDsUuid] = useState(validDatasets[0]?.uuid ?? '');
    const [strategyName, setStrategyName] = useState('ma_crossover');
    const [evalMode, setEvalMode] = useState<'chronological_pre_exposure_60_20_20' | 'research_60_20_20' | 'regression_70_30'>('chronological_pre_exposure_60_20_20');
    const [endUtc, setEndUtc] = useState('2026-09-28T00:00:00Z');
    const [seed, setSeed] = useState('42');
    const [reconsiderationReason, setReconsiderationReason] = useState('');

    const worker = labState.worker;
    const wState = worker.state;
    const lock = worker.lock;
    const extAuth = worker.external_authorization;
    const activeGrant = extAuth?.active_grant ?? null;
    const recentGrants = extAuth?.recent_grants ?? [];
    const budget = worker.budget;
    const accounting = budget?.accounting;
    const globalConc = budget?.global_concurrency;
    const unresolvedReqs = budget?.unresolved_requests ?? [];
    const lateReconciliations = budget?.late_reconciliations ?? [];
    const integrityWarnings = budget?.integrity_warnings ?? [];
    const memGrowth = worker.memory_growth;
    const failureCats = worker.failure_categories ?? {};
    const recentFindings = worker.recent_findings ?? [];
    const recentProposals = worker.recent_proposals ?? [];
    const holdoutWarnings = worker.holdout_integrity_warnings ?? [];
    const ledgerCorrupted = Boolean(budget?.corrupted);
    const queueCorrupted = Boolean(worker.queue_corrupted);
    const emergencyActive = Boolean(wState.emergency_stop || budget?.emergency_stop);
    const interruptedCount = worker.counts_by_status?.interrupted ?? wState.interrupted_job_count ?? 0;

    const runAction = (
        action:
            | 'enable'
            | 'pause'
            | 'resume'
            | 'stop'
            | 'shutdown'
            | 'emergency_stop'
            | 'clear_emergency_stop'
            | 'tick'
            | 'recover',
        executionMode?: 'sync' | 'async'
    ) => {
        setBusy(executionMode ? `${action}-${executionMode}` : action);
        router.post(
            '/research/worker/control',
            {
                action,
                execution_mode: executionMode,
                reason: action === 'emergency_stop' ? 'Operator emergency stop via Background Research Control Center.' : undefined,
            },
            { preserveScroll: true, onFinish: () => setBusy(null) }
        );
    };

    const handleCancelJob = (jobId: string) => {
        setBusy(`cancel-${jobId}`);
        router.post(
            '/research/worker/cancel',
            { job_id: jobId },
            { preserveScroll: true, onFinish: () => setBusy(null) }
        );
    };

    const handleEnqueue = (e: React.FormEvent) => {
        e.preventDefault();
        const chosenDs = dsUuid || validDatasets[0]?.uuid;
        if (!chosenDs) return;
        setBusy('enqueue');
        router.post(
            '/research/worker/enqueue',
            {
                dataset_uuid: chosenDs,
                strategy_name: strategyName,
                provider: 'local_deterministic',
                random_seed: Number(seed),
                max_rounds: 1,
                evaluation_mode: evalMode,
                end_utc: evalMode === 'chronological_pre_exposure_60_20_20' ? endUtc.trim() : undefined,
                reconsideration_reason: reconsiderationReason.trim() || undefined,
            },
            {
                preserveScroll: true,
                onFinish: () => {
                    setBusy(null);
                    setReconsiderationReason('');
                },
            }
        );
    };

    const completedAgents = wState.completed_agents ?? [];
    const failureEntries = Object.entries(failureCats);

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-widest text-cyan-400">
                        V1.4.1 Hardened Autonomous Research Foundation
                    </p>
                    <h1 className="text-2xl font-bold">Background Research Control Center</h1>
                    <p className="mt-1 text-sm text-slate-400 max-w-3xl">
                        Active-process-locked, crash-recoverable local research orchestration. Disabled by default; external NVIDIA background execution requires a single-job scoped authorization grant. Broker order execution is permanently prohibited.
                    </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    <span
                        className={`rounded-full border px-3 py-1 text-xs font-semibold uppercase ${
                            emergencyActive
                                ? 'border-rose-700 bg-rose-950 text-rose-200'
                                : wState.enabled && wState.status === 'running'
                                ? 'border-emerald-700 bg-emerald-950 text-emerald-200'
                                : wState.status === 'paused'
                                ? 'border-amber-700 bg-amber-950 text-amber-200'
                                : 'border-slate-700 bg-slate-900 text-slate-300'
                        }`}
                    >
                        Worker: {emergencyActive ? 'EMERGENCY STOPPED' : wState.status}
                    </span>
                    <span
                        className={`rounded-full border px-3 py-1 text-xs font-mono ${
                            activeGrant
                                ? 'border-amber-700 bg-amber-950 text-amber-200'
                                : 'border-slate-700 bg-slate-900 text-slate-300'
                        }`}
                    >
                        External Grant: {activeGrant ? `SCOPED (${activeGrant.authorized_job_id})` : 'NONE ACTIVE (DEFAULT)'}
                    </span>
                    <span
                        className={`rounded-full border px-3 py-1 text-xs font-mono ${
                            globalConc?.locked
                                ? 'border-cyan-700 bg-cyan-950 text-cyan-200'
                                : 'border-slate-700 bg-slate-900 text-slate-300'
                        }`}
                    >
                        Global Lock: {globalConc?.locked ? `OCCUPIED (${globalConc.active_executions_count}/1)` : 'FREE (0/1)'}
                    </span>
                </div>
            </div>

            {(ledgerCorrupted || queueCorrupted) && (
                <div className="rounded-xl border border-rose-600 bg-rose-950/80 p-4 text-xs text-rose-100 space-y-1">
                    <div className="font-semibold uppercase tracking-wide">Fail-Closed Integrity Alert</div>
                    {ledgerCorrupted && (
                        <p>{budget?.error ?? 'Shared budget ledger is unreadable; all external execution is blocked until resolved.'}</p>
                    )}
                    {queueCorrupted && (
                        <p>{worker.queue_error ?? 'Worker queue file is unreadable; queue mutations fail closed until resolved.'}</p>
                    )}
                </div>
            )}

            {emergencyActive && !ledgerCorrupted && (
                <div className="rounded-xl border border-rose-700 bg-rose-950/60 p-4 flex flex-wrap items-center justify-between gap-3 text-xs text-rose-200">
                    <div>
                        <div className="font-semibold uppercase tracking-wide">Emergency Stop Active</div>
                        <p className="mt-1">
                            {wState.emergency_stop_reason || budget?.emergency_stop_reason || 'All background and manual research scheduling is halted.'}
                        </p>
                        <p className="mt-1 text-[11px] text-rose-300/80">
                            Clearing emergency stop will NOT reactivate revoked grants, reset daily spend, erase unresolved reservations, or resume interrupted NVIDIA jobs.
                        </p>
                    </div>
                    <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => runAction('clear_emergency_stop')}
                        className="rounded-lg border border-rose-600 bg-rose-900 px-3 py-1.5 font-semibold text-rose-100 hover:bg-rose-800 disabled:opacity-50"
                    >
                        Clear Emergency Stop
                    </button>
                </div>
            )}

            {/* 1. Primary Operator Controls + Live Heartbeat / Stage Inspector */}
            <div className="grid gap-4 lg:grid-cols-3">
                <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <h2 className="text-base font-semibold text-slate-100">Operator Controls &amp; Safety Gates</h2>
                        <span className="text-[11px] font-mono text-slate-400">
                            Worker Lock:{' '}
                            {lock?.locked
                                ? `HELD owner=${lock.details?.owner_id ?? 'unknown'} pid=${lock.details?.pid ?? '?'} (${lock.age_seconds ?? 0}s)`
                                : 'Free'}{' '}
                            · Global Concurrency: {globalConc?.active_executions_count ?? 0}/1
                        </span>
                    </div>

                    <div className="flex flex-wrap gap-2">
                        <button
                            type="button"
                            disabled={busy !== null || emergencyActive}
                            onClick={() => runAction('enable')}
                            className="rounded-lg border border-emerald-700 bg-emerald-950 px-3 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-900 disabled:opacity-50"
                        >
                            Start Local Deterministic Research
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null || emergencyActive}
                            onClick={() => runAction('pause')}
                            className="rounded-lg border border-amber-700 bg-amber-950 px-3 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-900 disabled:opacity-50"
                        >
                            Pause Scheduling
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null || emergencyActive}
                            onClick={() => runAction('resume')}
                            className="rounded-lg border border-cyan-700 bg-cyan-950 px-3 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                        >
                            Resume Scheduling
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null || !wState.enabled || emergencyActive}
                            onClick={() => runAction('tick', 'async')}
                            className="rounded-lg border border-cyan-800 bg-slate-950 px-3 py-2 text-xs font-semibold text-cyan-300 hover:bg-slate-800 disabled:opacity-50"
                        >
                            Queue 1 Job (Async)
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null || !wState.enabled || emergencyActive}
                            onClick={() => runAction('tick', 'sync')}
                            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                            Process 1 Local Job (Sync)
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => runAction('recover')}
                            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                        >
                            Crash-Recovery Audit
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => runAction('shutdown')}
                            className="rounded-lg border border-slate-600 bg-slate-800 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                        >
                            Graceful Worker Shutdown
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => runAction('emergency_stop')}
                            className="rounded-lg border border-rose-700 bg-rose-950 px-3 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-900 disabled:opacity-50"
                        >
                            Emergency Stop
                        </button>
                    </div>

                    {/* Real Stage, Agent, Lock Ownership & Heartbeat Telemetry (ZERO fabricated progress percentages!) */}
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs font-mono pt-2 border-t border-slate-800">
                        <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                            <div className="text-slate-500">Worker Heartbeat</div>
                            <div className="mt-0.5 text-slate-200">{formatUtc(wState.worker_heartbeat_utc)}</div>
                            {lock?.locked && (
                                <div className="mt-0.5 text-[10px] text-cyan-400">
                                    age={lock.age_seconds ?? 0}s · host={lock.details?.hostname ?? 'local'}
                                </div>
                            )}
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                            <div className="text-slate-500">Current Job / Owner</div>
                            <div className="mt-0.5 text-cyan-300">{wState.current_job_id ?? 'Idle (None)'}</div>
                            {lock?.locked && lock.details?.owner_id && (
                                <div className="mt-0.5 text-[10px] text-slate-400">
                                    {lock.details.owner_id} (PID {lock.details.pid ?? '?'})
                                </div>
                            )}
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                            <div className="text-slate-500">Current Stage</div>
                            <div className="mt-0.5 text-slate-200">{wState.current_stage ?? 'idle'}</div>
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                            <div className="text-slate-500">Current Agent / Interrupted</div>
                            <div className="mt-0.5 text-slate-200">{wState.current_agent ?? 'None'}</div>
                            {interruptedCount > 0 && (
                                <div className="mt-0.5 text-[10px] text-rose-300">
                                    Interrupted jobs: {interruptedCount} (no auto-retry)
                                </div>
                            )}
                        </div>
                    </div>

                    {/* Single-Job Scoped External Authorization Status (Zero Secrets) */}
                    <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs space-y-1.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-semibold text-slate-200">
                                Single-Job External Authorization (NVIDIA NIM)
                            </span>
                            <span className="font-mono text-[10px] text-slate-400">
                                {extAuth?.healthy === false
                                    ? 'STORE CORRUPTED (FAIL-CLOSED)'
                                    : activeGrant
                                    ? `ACTIVE · fp=${activeGrant.config_fingerprint_short}`
                                    : 'NO ACTIVE GRANT (DEFAULT SAFE)'}
                            </span>
                        </div>
                        {activeGrant ? (
                            <div className="grid gap-2 sm:grid-cols-3 font-mono text-[11px] text-amber-200">
                                <div>
                                    job={activeGrant.authorized_job_id} · model={activeGrant.authorized_model}
                                </div>
                                <div>
                                    rem: {activeGrant.remaining_requests}/{activeGrant.max_requests} req ·{' '}
                                    {activeGrant.remaining_tokens.toLocaleString()}/{activeGrant.max_tokens.toLocaleString()} tok
                                </div>
                                <div>expires: {formatUtc(activeGrant.expires_at_utc)}</div>
                            </div>
                        ) : (
                            <p className="text-[11px] text-slate-400">
                                External background NVIDIA calls remain blocked until an explicit single-job grant bound to one job ID and immutable configuration fingerprint is issued.
                            </p>
                        )}
                        {recentGrants.length > 0 && (
                            <div className="pt-1.5 border-t border-slate-800/80 space-y-1">
                                <div className="text-[10px] uppercase tracking-wide text-slate-500">Recent Grant Audit</div>
                                {recentGrants.slice(0, 3).map((g) => (
                                    <div key={g.grant_id} className="flex flex-wrap justify-between gap-2 font-mono text-[10px] text-slate-400">
                                        <span>
                                            {g.grant_id} · job={g.authorized_job_id} · {g.status}
                                        </span>
                                        <span>
                                            {g.consumed_requests}/{g.max_requests} req · {g.consumed_tokens.toLocaleString()} tok
                                            {g.revocation_reason ? ` · ${g.revocation_reason}` : ''}
                                        </span>
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>

                    <div className="text-xs">
                        <span className="text-slate-400">Completed Agents (Current Job): </span>
                        {completedAgents.length === 0 ? (
                            <span className="font-mono text-slate-500">None yet (no fabricated progress bars)</span>
                        ) : (
                            <span className="inline-flex flex-wrap gap-1 ml-1">
                                {completedAgents.map((role) => (
                                    <span
                                        key={role}
                                        className="rounded border border-emerald-800 bg-emerald-950/60 px-2 py-0.5 font-mono text-[10px] text-emerald-300"
                                    >
                                        {role}
                                    </span>
                                ))}
                            </span>
                        )}
                    </div>
                </section>

                {/* 2. Centralized Crash-Safe Budgets, Storage & Memory Growth */}
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3 text-xs font-mono">
                    <h2 className="text-base font-sans font-semibold text-slate-100">Crash-Safe Shared Budgets &amp; Memory</h2>
                    <div className="space-y-1.5">
                        <div className="flex justify-between">
                            <span className="text-slate-400">Daily Jobs (Started / Cap)</span>
                            <span className="text-slate-100">
                                {budget?.today?.jobs_started ?? 0} / {budget?.policy?.daily_job_limit ?? 20}
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">Jobs Done / Failed / Interr.</span>
                            <span className="text-slate-100">
                                {budget?.today?.jobs_completed ?? 0} / {budget?.today?.jobs_failed ?? 0} / {interruptedCount}
                            </span>
                        </div>
                        <div className="pt-1.5 border-t border-slate-800 space-y-1">
                            <div className="flex justify-between">
                                <span className="text-slate-400">Confirmed API Spend</span>
                                <span className="text-emerald-300">
                                    {accounting?.confirmed_requests ?? labState.today_api_usage.requests} req ·{' '}
                                    {(accounting?.confirmed_tokens ?? labState.today_api_usage.tokens).toLocaleString()} tok
                                </span>
                            </div>
                            <div className="flex justify-between">
                                <span className="text-slate-400">Reserved (Active)</span>
                                <span className="text-cyan-300">
                                    {accounting?.reserved_requests ?? 0} req · {(accounting?.reserved_tokens ?? 0).toLocaleString()} tok
                                </span>
                            </div>
                            <div className="flex justify-between">
                                <span className="text-slate-400">Unresolved Potential</span>
                                <span
                                    className={
                                        (accounting?.unresolved_requests ?? 0) > 0 ? 'text-rose-300' : 'text-slate-400'
                                    }
                                >
                                    {accounting?.unresolved_requests ?? 0} req ·{' '}
                                    {(accounting?.unresolved_tokens ?? 0).toLocaleString()} tok
                                </span>
                            </div>
                            <div className="flex justify-between">
                                <span className="text-slate-400">Available Daily Cap</span>
                                <span className="text-slate-100">
                                    {accounting?.available_requests ??
                                        Math.max(0, (budget?.policy?.daily_api_request_limit ?? 50) - labState.today_api_usage.requests)}{' '}
                                    / {accounting?.daily_api_request_limit ?? budget?.policy?.daily_api_request_limit ?? 50} req ·{' '}
                                    {(
                                        accounting?.available_tokens ??
                                        Math.max(0, (budget?.policy?.daily_token_limit ?? 60000) - labState.today_api_usage.tokens)
                                    ).toLocaleString()}{' '}
                                    tok
                                </span>
                            </div>
                            <div className="flex justify-between">
                                <span className="text-slate-400">Reconciled Late Responses</span>
                                <span className={lateReconciliations.length > 0 ? 'text-amber-300' : 'text-slate-400'}>
                                    {budget?.late_reconciliations_count ?? lateReconciliations.length}
                                </span>
                            </div>
                            {(accounting?.budget_violation_count ?? 0) > 0 && (
                                <div className="flex justify-between text-rose-300">
                                    <span>Budget Violations</span>
                                    <span>{accounting?.budget_violation_count}</span>
                                </div>
                            )}
                            {integrityWarnings.length > 0 && (
                                <div className="flex justify-between text-rose-300">
                                    <span>Accounting Integrity Warnings</span>
                                    <span>{integrityWarnings.length}</span>
                                </div>
                            )}
                        </div>
                        <div className="flex justify-between pt-1.5 border-t border-slate-800">
                            <span className="text-slate-400">Consecutive Failures</span>
                            <span
                                className={
                                    (budget?.consecutive_failures ?? 0) > 0 ? 'text-amber-300' : 'text-emerald-300'
                                }
                            >
                                {budget?.consecutive_failures ?? 0} / {budget?.policy?.max_consecutive_failures ?? 3}
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">E: Drive Storage Usage</span>
                            <span className={budget?.storage?.within_quota === false ? 'text-rose-300' : 'text-slate-100'}>
                                {budget?.storage?.used_mb ?? 0} MB / {budget?.storage?.quota_mb ?? 2048} MB
                            </span>
                        </div>
                        <div className="flex justify-between pt-1.5 border-t border-slate-800">
                            <span className="text-slate-400">Memory Entries / Registry</span>
                            <span className="text-cyan-300">
                                {memGrowth?.total_memory_entries ?? 0} / {memGrowth?.registry_records ?? 0}
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">Overlays (Incomplete-Cycle)</span>
                            <span className="text-amber-300">
                                {memGrowth?.total_correction_overlays ?? 0} ({memGrowth?.incomplete_failed_cycle_overlays ?? 0} partial)
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">Evidence Digest Protocol</span>
                            <span className="text-cyan-200">{memGrowth?.evidence_digest_version ?? 'cep_v1.5.2'}</span>
                        </div>
                        {memGrowth?.cycle_budget_targets && (
                            <div className="flex justify-between">
                                <span className="text-slate-400">5-Agent Cycle Target (Est.)</span>
                                <span className="text-slate-200">
                                    {memGrowth.cycle_budget_targets.nominal_target_total_tokens.toLocaleString()} /{' '}
                                    {memGrowth.cycle_budget_targets.cycle_cap_tokens.toLocaleString()} tok (+
                                    {memGrowth.cycle_budget_targets.nominal_safety_margin_tokens.toLocaleString()} margin)
                                </span>
                            </div>
                        )}
                        <div className="flex justify-between">
                            <span className="text-slate-400">Pending Follow-Up Proposals</span>
                            <span className="text-slate-200">{memGrowth?.pending_proposals ?? 0}</span>
                        </div>
                    </div>
                    {unresolvedReqs.length > 0 && (
                        <div className="pt-2 border-t border-rose-900/60 text-[10px] text-rose-300 space-y-1">
                            <div className="font-semibold uppercase">Unresolved Interrupted Requests ({unresolvedReqs.length})</div>
                            {unresolvedReqs.slice(0, 3).map((u) => (
                                <div key={u.request_id}>
                                    {u.request_id} · job={u.job_id} · {u.reserved_tokens} tok ({u.unresolved_reason ?? 'interrupted'})
                                </div>
                            ))}
                        </div>
                    )}
                    {lateReconciliations.length > 0 && (
                        <div className="pt-2 border-t border-amber-900/60 text-[10px] text-amber-200 space-y-1">
                            <div className="font-semibold uppercase">
                                Late Responses Reconciled ({lateReconciliations.length}) · Accounting Finalized Separately
                            </div>
                            {lateReconciliations.slice(0, 3).map((lr) => (
                                <div key={lr.request_id}>
                                    {lr.request_id} · job={lr.job_id} · {lr.confirmed_tokens} tok confirmed ({lr.released_unused_tokens} unused released)
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            </div>

            {/* 3. Enqueue Bounded Local Job + Queue & Job Lifecycle Table */}
            <div className="grid gap-6 lg:grid-cols-3">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3">
                    <h2 className="text-base font-semibold text-slate-100">Enqueue Local Deterministic Job</h2>
                    <p className="text-[11px] text-slate-400">
                        Defaults to strict 60/20/20 evaluation with protected holdout locked. Duplicate evaluated experiments require a documented reconsideration reason.
                    </p>
                    {validDatasets.length === 0 ? (
                        <p className="text-xs text-amber-300">No validated datasets available.</p>
                    ) : (
                        <form onSubmit={handleEnqueue} className="space-y-3 text-xs">
                            <div>
                                <label className="block text-slate-400">Dataset</label>
                                <select
                                    value={dsUuid || validDatasets[0]?.uuid}
                                    onChange={(e) => setDsUuid(e.target.value)}
                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5"
                                >
                                    {validDatasets.map((d) => (
                                        <option key={d.uuid} value={d.uuid}>
                                            {d.symbol} {d.timeframe} ({d.bar_count} bars)
                                        </option>
                                    ))}
                                </select>
                            </div>
                            <div className="grid grid-cols-2 gap-2">
                                <div>
                                    <label className="block text-slate-400">Baseline Strategy</label>
                                    <select
                                        value={strategyName}
                                        onChange={(e) => setStrategyName(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    >
                                        <option value="ma_crossover">ma_crossover</option>
                                        <option value="rsi_signal">rsi_signal</option>
                                        <option value="breakout">breakout</option>
                                        <option value="buy_and_hold">buy_and_hold</option>
                                    </select>
                                </div>
                                <div>
                                    <label className="block text-slate-400">Seed</label>
                                    <input
                                        type="number"
                                        value={seed}
                                        onChange={(e) => setSeed(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                            </div>
                            <div>
                                <label className="block text-slate-400">Evaluation Protocol</label>
                                <select
                                    value={evalMode}
                                    onChange={(e) => setEvalMode(e.target.value as 'chronological_pre_exposure_60_20_20' | 'research_60_20_20' | 'regression_70_30')}
                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                >
                                    <option value="chronological_pre_exposure_60_20_20">Pre-Exposure 60/20/20 (Exclusive Cutoff + Holdout Locked)</option>
                                    <option value="research_60_20_20">Strict 60/20/20 (Holdout Locked)</option>
                                    <option value="regression_70_30">Legacy 70/30 Regression</option>
                                </select>
                            </div>
                            {evalMode === 'chronological_pre_exposure_60_20_20' && (
                                <div>
                                    <label className="block text-slate-400">Exclusive Upper Cutoff (UTC)</label>
                                    <input
                                        type="text"
                                        required
                                        value={endUtc}
                                        onChange={(e) => setEndUtc(e.target.value)}
                                        placeholder="2026-09-28T00:00:00Z"
                                        className="mt-1 w-full rounded-lg border border-cyan-800 bg-slate-950 px-2.5 py-1.5 font-mono text-cyan-200"
                                    />
                                </div>
                            )}
                            <div>
                                <label className="block text-slate-400">Reconsideration Reason (Optional)</label>
                                <input
                                    type="text"
                                    placeholder="Required only if re-running an already evaluated fingerprint"
                                    value={reconsiderationReason}
                                    onChange={(e) => setReconsiderationReason(e.target.value)}
                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5"
                                />
                            </div>
                            <button
                                type="submit"
                                disabled={busy !== null || emergencyActive}
                                className="w-full rounded-lg border border-cyan-700 bg-cyan-950 px-3 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                            >
                                Enqueue Local Research Job
                            </button>
                        </form>
                    )}
                </section>

                <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <h2 className="text-base font-semibold text-slate-100">
                            Persistent Job Queue ({worker.queue_depth} queued / {wState.max_queue_depth} max)
                        </h2>
                        <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                            <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-300">
                                Session Done: {wState.session_completed_count}/{wState.max_experiments_per_session}
                            </span>
                            <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-300">
                                Recovered: {wState.recovered_job_count}
                            </span>
                            <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-300">
                                Failed: {wState.failed_job_count}
                            </span>
                        </div>
                    </div>

                    {worker.recent_jobs.length === 0 ? (
                        <p className="text-xs text-slate-400">No background research jobs queued or executed yet.</p>
                    ) : (
                        <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
                            {worker.recent_jobs.map((j) => (
                                <div
                                    key={j.job_id}
                                    className="rounded-lg border border-slate-800 bg-slate-950 p-3 flex flex-wrap items-center justify-between gap-2 text-xs"
                                >
                                    <div className="space-y-0.5">
                                        <div className="font-mono font-semibold text-slate-100">
                                            {j.job_id} · {j.symbol} {j.timeframe} · {j.strategy_override ?? 'auto'}
                                            {j.execution_generation ? (
                                                <span className="ml-1.5 text-[10px] text-slate-500">gen={j.execution_generation}</span>
                                            ) : null}
                                        </div>
                                        <div className="text-[11px] text-slate-400">
                                            provider={j.requested_provider}{j.model_override ? ` (${j.model_override})` : ''} · mode={j.evaluation_mode ?? 'research_60_20_20'}
                                            {j.end_utc ? ` · cutoff<${j.end_utc}` : ''} ·{' '}
                                            {j.current_stage ? `stage=${j.current_stage}` : formatUtc(j.created_at_utc)}
                                        </div>
                                        {j.evaluation_manifest && (
                                            <div className="text-[10px] font-mono text-slate-400">
                                                eligible={j.evaluation_manifest.eligible_bar_count?.toLocaleString()} bars
                                                ({j.evaluation_manifest.eligible_start_utc?.slice(0, 10)} → {j.evaluation_manifest.eligible_end_utc?.slice(0, 10)})
                                                · excluded_tail={j.evaluation_manifest.excluded_tail_bar_count?.toLocaleString()}
                                                · holdout={j.evaluation_manifest.protected_holdout_locked ? 'LOCKED' : 'unlocked'}
                                                {j.evaluation_manifest_fingerprint ? ` · mf=${j.evaluation_manifest_fingerprint.slice(0, 10)}` : ''}
                                            </div>
                                        )}
                                        {j.result_summary && (
                                            <div className="text-[10px] font-mono text-emerald-300/90">
                                                verdict={j.result_summary.research_status ?? j.result_summary.cycle_status}
                                                · combined={j.result_summary.net_profit?.toFixed(2)} USD ({j.result_summary.trade_count} trades, maxDD {j.result_summary.max_drawdown_pct?.toFixed(2)}%)
                                                {j.result_summary.multi_year_summary ? (
                                                    <>
                                                        {' '}· train={j.result_summary.multi_year_summary.standalone_training_net_usd?.toFixed(2)}
                                                        {' '}· val={j.result_summary.multi_year_summary.standalone_validation_net_usd?.toFixed(2)}
                                                        {' '}· bench={j.result_summary.multi_year_summary.validation_benchmark_net_usd?.toFixed(2)}
                                                    </>
                                                ) : null}
                                                {j.result_summary.api_usage ? ` · ${j.result_summary.api_usage.requests_used ?? 0} req / ${j.result_summary.api_usage.tokens_used ?? 0} tok` : ''}
                                            </div>
                                        )}
                                        {j.error_message && (
                                            <div className="text-[11px] text-amber-300">{j.error_message}</div>
                                        )}
                                        <div className="text-[10px] font-mono text-slate-400">
                                            completeness={j.research_completeness ?? j.status}
                                            {j.evidence_digest_version ? ` · digest=${j.evidence_digest_version}` : ''}
                                            {j.partial_cycle_memory_classification
                                                ? ` · memory=${j.partial_cycle_memory_classification}`
                                                : ''}
                                            {j.partial_cycle_memory_overlays_count
                                                ? ` (${j.partial_cycle_memory_overlays_count} overlay(s))`
                                                : ''}
                                        </div>
                                        {j.cycle_budget_plan && (
                                            <div className="text-[10px] font-mono text-cyan-300/90">
                                                cycle_budget: confirmed={(j.cycle_budget_plan.confirmed_tokens_used ?? 0).toLocaleString()} /{' '}
                                                {j.cycle_budget_plan.cycle_token_budget.toLocaleString()} tok · rem=
                                                {j.cycle_budget_plan.remaining_cycle_tokens.toLocaleString()} · est_in=
                                                {(j.cycle_budget_plan.estimated_input_tokens_so_far ?? 0).toLocaleString()} (est) ·
                                                coord={j.cycle_budget_plan.coordinator_budget?.status ?? 'unknown'}
                                            </div>
                                        )}
                                        {j.schema_rejection_reasons && j.schema_rejection_reasons.length > 0 && (
                                            <div className="text-[10px] font-mono text-rose-300">
                                                schema_rejection:{' '}
                                                {j.schema_rejection_reasons
                                                    .map((r) => `${r.role ?? 'agent'} (${r.reason?.slice(0, 100) ?? r.fallback_category})`)
                                                    .join(' | ')}
                                            </div>
                                        )}
                                        {j.late_arrival_audit && j.late_arrival_audit.length > 0 && (
                                            <div className="text-[10px] font-mono text-cyan-300">
                                                Late response received after terminal [{j.status}] · job state preserved ({j.late_arrival_audit.length} audit note(s))
                                            </div>
                                        )}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-1.5">
                                        {j.deadline_exceeded && (
                                            <span className="rounded-full border border-rose-700 bg-rose-950 px-2 py-0.5 text-[10px] font-mono uppercase text-rose-200">
                                                DEADLINE EXCEEDED
                                            </span>
                                        )}
                                        <span
                                            className={`rounded-full border px-2 py-0.5 text-[10px] font-mono uppercase ${jobStatusBadge(
                                                j.status
                                            )}`}
                                        >
                                            {j.status}
                                        </span>
                                        {(j.status === 'queued' || j.status === 'paused' || j.status === 'recoverable') && (
                                            <button
                                                type="button"
                                                disabled={busy !== null}
                                                onClick={() => handleCancelJob(j.job_id)}
                                                className="rounded border border-rose-800 bg-rose-950/70 px-2 py-0.5 text-[10px] text-rose-200 hover:bg-rose-900"
                                            >
                                                Cancel
                                            </button>
                                        )}
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            </div>

            {/* 4. Failure Taxonomy, Holdout Warnings, Recent Registry Findings & Pending Follow-Up Proposals */}
            <div className="grid gap-6 lg:grid-cols-2">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                    <h2 className="text-base font-semibold text-slate-100">Failure Taxonomy &amp; Holdout Integrity Warnings</h2>
                    <div>
                        <div className="text-xs font-semibold text-slate-400 mb-2">
                            Failure Categories (Infrastructure failures never falsify hypotheses)
                        </div>
                        {failureEntries.length === 0 ? (
                            <p className="text-xs text-slate-500">No structured registry failure categories recorded yet.</p>
                        ) : (
                            <div className="flex flex-wrap gap-1.5">
                                {failureEntries.map(([cat, count]) => (
                                    <span
                                        key={cat}
                                        className="rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[11px] text-slate-200"
                                    >
                                        {cat}: <span className="text-cyan-300">{count}</span>
                                    </span>
                                ))}
                            </div>
                        )}
                    </div>
                    <div className="pt-3 border-t border-slate-800">
                        <div className="text-xs font-semibold text-amber-300 mb-1.5">
                            Holdout &amp; Data Coverage Warnings ({holdoutWarnings.length})
                        </div>
                        {holdoutWarnings.length === 0 ? (
                            <p className="text-xs text-slate-500">No holdout or data-window warnings.</p>
                        ) : (
                            <ul className="list-disc pl-4 space-y-1 text-xs text-amber-200/90">
                                {holdoutWarnings.map((w, idx) => (
                                    <li key={idx}>{w}</li>
                                ))}
                            </ul>
                        )}
                    </div>
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                    <h2 className="text-base font-semibold text-slate-100">
                        Recent Structured Findings &amp; Follow-Up Proposals
                    </h2>
                    <div className="space-y-2 max-h-44 overflow-y-auto pr-1">
                        {recentFindings.length === 0 ? (
                            <p className="text-xs text-slate-500">No structured registry findings recorded yet.</p>
                        ) : (
                            recentFindings.map((f) => (
                                <div key={f.record_id} className="rounded border border-slate-800 bg-slate-950 p-2.5 text-xs">
                                    <div className="flex flex-wrap justify-between gap-1">
                                        <span className="font-semibold text-slate-100">
                                            {f.symbol} {f.timeframe} · {f.strategy_family}
                                        </span>
                                        <span className="font-mono text-[10px] text-cyan-300">{f.research_status}</span>
                                    </div>
                                    <div className="mt-1 text-[11px] text-slate-400">
                                        mode={f.evaluation_mode} · categories={(f.failure_categories ?? []).join(', ') || 'none'}
                                    </div>
                                </div>
                            ))
                        )}
                    </div>
                    <div className="pt-3 border-t border-slate-800 space-y-2">
                        <div className="text-xs font-semibold text-slate-300">
                            Bounded Follow-Up Proposals (Pending Approval — Never Auto-Executed)
                        </div>
                        {recentProposals.length === 0 ? (
                            <p className="text-xs text-slate-500">No follow-up research proposals queued for review.</p>
                        ) : (
                            recentProposals.map((p) => (
                                <div key={p.proposal_id} className="rounded border border-cyan-900/70 bg-slate-950 p-2.5 text-xs">
                                    <div className="flex justify-between gap-2">
                                        <span className="font-mono font-semibold text-cyan-300">
                                            {p.symbol} {p.timeframe} · {p.proposed_strategy_family}
                                        </span>
                                        <span className="rounded border border-amber-800 bg-amber-950 px-1.5 py-0.5 text-[10px] font-mono text-amber-200">
                                            PENDING APPROVAL
                                        </span>
                                    </div>
                                    <p className="mt-1 text-[11px] text-slate-300">{p.reason_for_testing}</p>
                                </div>
                            ))
                        )}
                    </div>
                </section>
            </div>
        </div>
    );
}
