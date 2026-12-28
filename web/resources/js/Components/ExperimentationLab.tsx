import React, { useState } from 'react';
import { router } from '@inertiajs/react';

export interface LabDatasetOption {
    uuid: string;
    symbol: string;
    timeframe: string;
    bar_count: number;
    status: string;
}

export interface LabStrategyOption {
    uuid: string;
    name: string;
    version: number;
    status: string;
}

export interface LabExperimentSummary {
    uuid: string;
    name: string;
    status: string;
    random_seed: number | null;
    lab_mode?: boolean;
    ai_provider?: string;
    ai_model?: string;
    cycle_status?: string | null;
    degraded?: boolean;
    degraded_reason?: string | null;
    evidence_validation_status?: string | null;
    evidence_contradiction_count?: number;
    parameters_pinned?: boolean;
    hard_budget_maintained?: boolean | null;
    holdout_previously_inspected?: boolean | null;
    agent_execution_summary?: {
        total_agents?: number;
        real_nvidia_count?: number;
        local_deterministic_count?: number;
        deterministic_fallback_count?: number;
        no_usable_output_count?: number;
        timeout_count?: number;
        schema_failure_count?: number;
        evidence_contradiction_count?: number;
        evidence_validation_status?: string;
        transport_clean?: boolean;
        analytical_integrity_passed?: boolean;
        parameters_pinned?: boolean;
    } | null;
    strategy: { uuid: string; name: string; version: number } | null;
    dataset: { uuid: string; symbol: string; timeframe: string; bar_count: number } | null;
    started_at: string | null;
    finished_at: string | null;
    latest_run: {
        uuid: string;
        status: string;
        net_profit: string | null;
        max_drawdown_pct: string | null;
        trade_count: number;
        out_of_sample_net_profit: number | null;
    } | null;
}

export interface ProviderComparisonBucket {
    entries_count: number;
    experiments_count: number;
    degraded_experiments_count?: number;
    clean_experiments_count?: number;
    real_nvidia_entries?: number;
    fallback_count: number;
    no_usable_output_count?: number;
    fallback_rate_pct: number | null;
    reviewer_rejection_rate_pct: number | null;
    total_tokens: number;
    avg_latency_ms: number | null;
    mean_oos_net_profit: number | null;
}

export interface CycleBudgetAgentRow {
    role: string;
    round_number: number;
    target_input_tokens: number;
    target_completion_tokens: number;
    min_completion_tokens: number;
    max_completion_cap: number;
    serialized_prompt_chars?: number | null;
    estimated_input_tokens?: number | null;
    completion_allowance?: number | null;
    conservative_reservation?: number | null;
    downstream_protected_floor?: number | null;
    actual_prompt_tokens?: number | null;
    actual_completion_tokens?: number | null;
    actual_total_tokens?: number | null;
    actual_tokens_authoritative?: boolean | null;
    unused_released_tokens?: number | null;
    remaining_after_call?: number | null;
    status: string;
    schema_rejection_reason?: string | null;
    fallback_category?: string | null;
}

export interface CycleBudgetPlan {
    planner_version?: string;
    cycle_token_budget: number;
    cycle_request_budget?: number;
    effective_starting_budget?: number;
    strict_coordinator_protection?: boolean;
    pre_cycle_feasible?: boolean;
    nominal_target_input_tokens?: number;
    nominal_target_completion_tokens?: number;
    nominal_target_total_tokens?: number;
    nominal_safety_margin_tokens?: number;
    estimated_input_tokens_so_far?: number;
    confirmed_tokens_used?: number;
    unused_reserved_tokens_released?: number;
    remaining_cycle_tokens: number;
    coordinator_budget?: {
        coordinator_capacity_available: boolean;
        status: string;
        coordinator_min_required_tokens: number;
        coordinator_target_tokens?: number;
        remaining_cycle_tokens: number;
    };
    budget_exhausted_reason?: string | null;
    estimation_disclaimer?: string;
    agents: CycleBudgetAgentRow[];
}

export interface LabAndWorkerState {
    default_provider: string;
    nvidia_nim: {
        enabled: boolean;
        api_key_configured: boolean;
        base_url: string;
        default_model: string;
        supported_models: string[];
        daily_request_budget: number;
        daily_token_budget: number;
    };
    today_api_usage: {
        requests: number;
        tokens: number;
        rate_limits: number;
        errors: number;
    };
    provider_comparison: {
        local_deterministic?: ProviderComparisonBucket;
        nvidia_nim?: ProviderComparisonBucket;
    } | null;
    worker: {
        queue_healthy?: boolean;
        queue_corrupted?: boolean;
        queue_error?: string | null;
        state: {
            enabled: boolean;
            status: string;
            max_concurrent_experiments?: number;
            max_experiments_per_session: number;
            max_requests_per_experiment: number;
            daily_request_budget: number;
            token_budget: number;
            max_job_duration_seconds?: number;
            automatic_external_retries?: number;
            max_queue_depth: number;
            schedule_interval_seconds: number;
            allow_external_provider: boolean;
            broker_orders_prohibited?: boolean;
            emergency_stop?: boolean;
            emergency_stop_reason?: string | null;
            shutdown_requested?: boolean;
            session_completed_count: number;
            failed_job_count: number;
            recovered_job_count: number;
            interrupted_job_count?: number;
            current_job_id: string | null;
            current_stage?: string | null;
            current_agent?: string | null;
            completed_agents?: string[];
            worker_heartbeat_utc?: string | null;
            last_successful_cycle_utc: string | null;
            next_scheduled_cycle_utc: string | null;
        };
        lock?: {
            locked: boolean;
            age_seconds?: number;
            process_state?: string | null;
            details: {
                owner_id?: string;
                worker_id?: string;
                pid?: number;
                hostname?: string;
                job_id?: string | null;
                acquired_at_utc?: string;
                heartbeat_utc?: string;
            } | null;
        };
        external_authorization?: {
            healthy: boolean;
            error: string | null;
            active_grant: {
                grant_id: string;
                authorized_job_id: string;
                authorized_model: string;
                authorized_strategy: string | null;
                config_fingerprint_short: string;
                status: string;
                expires_at_utc: string;
                max_requests: number;
                consumed_requests: number;
                remaining_requests: number;
                max_tokens: number;
                consumed_tokens: number;
                remaining_tokens: number;
                ever_started: boolean;
            } | null;
            recent_grants: Array<{
                grant_id: string;
                authorized_job_id: string;
                authorized_model: string;
                config_fingerprint_short: string;
                status: string;
                issued_at_utc?: string | null;
                expires_at_utc?: string | null;
                revoked_at_utc?: string | null;
                revocation_reason?: string | null;
                consumed_requests: number;
                max_requests: number;
                consumed_tokens: number;
                max_tokens: number;
            }>;
        };
        queue_depth: number;
        counts_by_status?: Record<string, number>;
        recent_jobs: Array<{
            job_id: string;
            experiment_name?: string;
            symbol: string;
            timeframe: string;
            strategy_override: string | null;
            requested_provider: string;
            model_override?: string | null;
            evaluation_mode?: string;
            end_utc?: string | null;
            evaluation_manifest_fingerprint?: string | null;
            evaluation_manifest?: {
                eligible_start_utc?: string;
                eligible_end_utc?: string;
                eligible_bar_count?: number;
                excluded_tail_bar_count?: number;
                protected_holdout_locked?: boolean;
                training_partition?: { start_utc: string; end_utc: string; bar_count: number };
                validation_partition?: { start_utc: string; end_utc: string; bar_count: number };
                protected_holdout_partition?: { start_utc: string; end_utc: string; bar_count: number };
            } | null;
            result_summary?: {
                cycle_status?: string;
                research_status?: string;
                research_completeness?: string;
                evidence_digest_version?: string | null;
                cycle_budget_plan?: CycleBudgetPlan | null;
                schema_rejection_reasons?: Array<{ role?: string; fallback_category?: string; reason?: string }>;
                net_profit?: number;
                max_drawdown_pct?: number;
                trade_count?: number;
                grant_id?: string | null;
                multi_year_summary?: {
                    combined_span_years?: number;
                    combined_annualized_return_pct?: number | null;
                    standalone_training_net_usd?: number;
                    standalone_validation_net_usd?: number;
                    validation_benchmark_net_usd?: number;
                } | null;
                api_usage?: { requests_used?: number; tokens_used?: number } | null;
            } | null;
            evidence_digest_version?: string | null;
            cycle_budget_plan?: CycleBudgetPlan | null;
            research_completeness?: string | null;
            partial_cycle_memory_overlays_count?: number;
            partial_cycle_memory_classification?: string | null;
            schema_rejection_reasons?: Array<{ role?: string; fallback_category?: string; reason?: string }>;
            completed_agents?: string[];
            current_stage?: string | null;
            status: string;
            deadline_exceeded?: boolean;
            execution_owner_id?: string | null;
            execution_generation?: number;
            late_arrival_audit?: Array<{
                event: string;
                authoritative_terminal_status: string;
                recorded_at_utc: string;
            }>;
            error_message: string | null;
            created_at_utc: string;
        }>;
        budget?: {
            healthy?: boolean;
            corrupted?: boolean;
            error?: string | null;
            policy: {
                max_concurrent_experiments?: number;
                daily_job_limit: number;
                min_interval_between_experiments_seconds: number;
                daily_api_request_limit: number;
                daily_token_limit: number;
                storage_quota_mb: number;
                max_consecutive_failures: number;
                max_requests_per_job: number;
                max_tokens_per_job: number;
                max_job_duration_seconds: number;
                automatic_external_retries: number;
                broker_orders_prohibited: boolean;
            };
            emergency_stop: boolean;
            emergency_stop_reason: string | null;
            consecutive_failures: number;
            global_concurrency?: {
                max_concurrent_experiments: number;
                active_executions_count: number;
                locked: boolean;
                active_executions: Array<{
                    source: string;
                    job_id: string | null;
                    pid: number | null;
                    created_at_utc: string | null;
                }>;
            };
            unresolved_requests_count?: number;
            unresolved_requests?: Array<{
                request_id: string;
                job_id: string;
                model: string;
                reserved_tokens: number;
                unresolved_reason?: string;
                unresolved_at_utc?: string;
            }>;
            reconciled_requests_count?: number;
            late_reconciliations_count?: number;
            late_reconciliations?: Array<{
                request_id: string;
                job_id: string;
                day_utc: string;
                confirmed_tokens: number;
                released_unused_tokens: number;
                reconciled_at_utc: string;
            }>;
            integrity_warnings?: Array<{
                type: string;
                request_id?: string;
                message?: string;
                recorded_at_utc?: string;
            }>;
            budget_violations?: Array<Record<string, unknown>>;
            accounting?: {
                date_utc: string;
                baseline_imported_requests: number;
                baseline_imported_tokens: number;
                confirmed_requests: number;
                confirmed_tokens: number;
                reserved_requests: number;
                reserved_tokens: number;
                unresolved_requests: number;
                unresolved_tokens: number;
                released_unused_tokens: number;
                available_requests: number;
                available_tokens: number;
                daily_api_request_limit: number;
                daily_token_limit: number;
                budget_violation_count: number;
            };
            today: {
                date_utc: string;
                jobs_started: number;
                jobs_completed: number;
                jobs_failed: number;
                manual_jobs: number;
                background_jobs: number;
                api_requests: number;
                api_tokens: number;
            };
            storage?: {
                used_bytes: number;
                used_mb: number;
                quota_mb: number;
                within_quota: boolean;
            };
        };
        memory_growth?: {
            total_memory_entries: number;
            total_correction_overlays?: number;
            incomplete_failed_cycle_overlays?: number;
            ineligible_memory_entries?: number;
            finalized_incomplete_cycles?: number;
            evidence_digest_version?: string;
            cycle_budget_targets?: {
                cycle_cap_tokens: number;
                nominal_target_input_tokens: number;
                nominal_target_completion_tokens: number;
                nominal_target_total_tokens: number;
                nominal_safety_margin_tokens: number;
                agents: Array<{
                    role: string;
                    target_input: number;
                    target_completion: number;
                    max_completion_cap: number;
                }>;
            };
            registry_records: number;
            holdout_inspections?: number;
            pending_proposals: number;
        };
        failure_categories?: Record<string, number>;
        recent_findings?: Array<{
            record_id: string;
            symbol: string;
            timeframe: string;
            strategy_family: string;
            evaluation_mode: string;
            research_status: string;
            failure_categories: string[];
        }>;
        recent_proposals?: Array<{
            proposal_id: string;
            symbol: string;
            timeframe: string;
            proposed_strategy_family: string;
            reason_for_testing: string;
            status: string;
        }>;
        holdout_integrity_warnings?: string[];
    };
}

interface EvidenceContradictionRecord {
    rule_id: string;
    severity: string;
    field: string;
    expected_fact: string;
    observed_claim: string;
    message: string;
}

interface EvidenceValidationRecord {
    status: 'passed' | 'flagged' | 'contradiction_rejected' | 'not_applicable';
    passed: boolean;
    contradiction_count: number;
    warning_count: number;
    contradictions?: EvidenceContradictionRecord[];
    warnings?: string[];
    original_output_preserved?: boolean;
}

interface AgentMessageRecord {
    agent: string;
    role: string;
    task: string;
    epistemic_label: string;
    hypothesis_or_result: string;
    confidence: number;
    score_is_calibrated: boolean;
    requested_provider: string;
    provider_mode: string;
    requested_model?: string;
    model_used: string;
    execution_outcome?: 'real_nvidia' | 'local_deterministic' | 'deterministic_fallback' | 'no_usable_output';
    request_id?: string | null;
    external_request_state?: string;
    finish_reason?: string | null;
    schema_validation_passed?: boolean;
    evidence_validation?: EvidenceValidationRecord | null;
    used_fallback: boolean;
    fallback_category?: string | null;
    fallback_reason: string | null;
    latency_ms: number;
    reserved_tokens?: number;
    effective_max_tokens?: number;
    prompt_tokens?: number;
    completion_tokens?: number;
    tokens_used: number;
    evidence_digest_version?: string | null;
    evidence_digest_id?: string | null;
    round_number: number;
    structured_payload: Record<string, unknown>;
    uncertainty_notes: string[];
}

interface LabReportDetail {
    uuid: string;
    name: string;
    status: string;
    cycle_status?: string | null;
    degraded?: boolean;
    degraded_reason?: string | null;
    budget_violation_detected?: boolean;
    hard_budget_maintained?: boolean;
    parameters_pinned?: boolean;
    evidence_digest_version?: string | null;
    cycle_budget_plan?: CycleBudgetPlan | null;
    research_completeness?: string | null;
    memory_completeness?: {
        final_state?: string;
        research_completeness?: string;
        overlays_created?: number;
    } | null;
    evidence_contradiction_count?: number;
    evidence_validation_summary?: {
        status?: string;
        passed?: boolean;
        agents_checked?: number;
        passed_count?: number;
        flagged_count?: number;
        contradiction_rejected_count?: number;
        total_contradictions?: number;
        total_warnings?: number;
        flagged_roles?: string[];
    } | null;
    holdout_exposure?: {
        prior_holdout_evaluations_count?: number;
        holdout_previously_inspected?: boolean;
        is_untouched_independent_holdout?: boolean;
        warning?: string | null;
    } | null;
    memory_retrieval_audit?: {
        scanned_matching_symbol_timeframe?: number;
        retrieved_count?: number;
        excluded_total_count?: number;
        excluded_holdout_direct_count?: number;
        excluded_holdout_derived_count?: number;
        excluded_legacy_quarantined_count?: number;
        excluded_temporal_count?: number;
        holdout_protection_enforced?: boolean;
        legacy_quarantine_enforced?: boolean;
    } | null;
    research_integrity_warnings?: string[];
    latest_run_uuid: string | null;
    lab_report: {
        requested_provider?: string;
        evidence_digest_version?: string | null;
        cycle_budget_plan?: CycleBudgetPlan | null;
        research_completeness?: string | null;
        memory_completeness?: {
            final_state?: string;
            research_completeness?: string;
            overlays_created?: number;
        } | null;
        cycle_status?: string;
        degraded?: boolean;
        degraded_reason?: string | null;
        agent_execution_summary?: {
            total_agents?: number;
            real_nvidia_count?: number;
            local_deterministic_count?: number;
            deterministic_fallback_count?: number;
            no_usable_output_count?: number;
            timeout_count?: number;
            truncated_count?: number;
            schema_failure_count?: number;
            budget_violation_detected?: boolean;
            hard_budget_maintained?: boolean;
            parameters_pinned?: boolean;
            transport_clean?: boolean;
            analytical_integrity_passed?: boolean;
            evidence_validation_status?: string;
            evidence_contradiction_count?: number;
        };
        evidence_validation_summary?: {
            status?: string;
            passed?: boolean;
            total_contradictions?: number;
            total_warnings?: number;
            flagged_roles?: string[];
        };
        holdout_exposure?: {
            prior_holdout_evaluations_count?: number;
            holdout_previously_inspected?: boolean;
            is_untouched_independent_holdout?: boolean;
            warning?: string | null;
        };
        memory_retrieval_audit?: {
            retrieved_count?: number;
            excluded_total_count?: number;
            excluded_holdout_direct_count?: number;
            excluded_holdout_derived_count?: number;
            excluded_legacy_quarantined_count?: number;
            holdout_protection_enforced?: boolean;
        };
        research_integrity_warnings?: string[];
        rounds_completed?: number;
        messages?: AgentMessageRecord[];
        api_usage?: {
            requests_used?: number;
            max_requests?: number;
            tokens_used?: number;
            token_budget?: number;
            hard_budget_maintained?: boolean;
            budget_violation_detected?: boolean;
        };
        backtest_summary?: { metrics?: Record<string, unknown> };
    } | null;
}

interface ConnectionTestResult {
    ok: boolean;
    status: string;
    requested_model?: string;
    model?: string;
    response_text?: string | null;
    http_status?: number | null;
    latency_ms?: number | null;
    usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number; estimated?: boolean } | null;
    rate_limit_hits?: number;
    provider_error?: Record<string, unknown> | null;
    diagnostics?: {
        hostname?: string | null;
        http_status?: number | null;
        request_stage?: string;
        error_category?: string;
        windows_systemroot_present?: boolean;
        proxy_env_detected?: boolean;
        tls_verify_enabled?: boolean;
    };
    message: string;
}

function getCsrfToken(): string {
    const cookieMatch = document.cookie.match(/XSRF-TOKEN=([^;]+)/);
    return cookieMatch ? decodeURIComponent(cookieMatch[1]) : '';
}

function providerBadge(mode: string, usedFallback: boolean, executionOutcome?: string): string {
    if (executionOutcome === 'no_usable_output') return 'border-rose-700 bg-rose-950 text-rose-200';
    if (usedFallback || executionOutcome === 'deterministic_fallback') return 'border-amber-700 bg-amber-950 text-amber-200';
    if (executionOutcome === 'real_nvidia' || mode === 'nvidia_nim') return 'border-emerald-700 bg-emerald-950 text-emerald-200';
    return 'border-cyan-800 bg-cyan-950 text-cyan-200';
}

function outcomeBadgeLabel(m: AgentMessageRecord): string {
    if (m.execution_outcome === 'no_usable_output') return `NO USABLE OUTPUT (${m.model_used})`;
    if (m.used_fallback || m.execution_outcome === 'deterministic_fallback') {
        return `FALLBACK → LOCAL DETERMINISTIC (${m.model_used})`;
    }
    if (m.execution_outcome === 'real_nvidia' || m.provider_mode === 'nvidia_nim') {
        return `REAL NVIDIA (${m.model_used})`;
    }
    return `LOCAL DETERMINISTIC (${m.model_used})`;
}

export function ExperimentationLab({
    datasets,
    strategies,
    experiments,
    labState,
    onInspectBacktest,
}: {
    datasets: LabDatasetOption[];
    strategies: LabStrategyOption[];
    experiments: LabExperimentSummary[];
    labState: LabAndWorkerState;
    onInspectBacktest: (runUuid: string) => void;
}) {
    const validDatasets = datasets.filter((d) => d.status !== 'invalid');
    const activeStrategies = strategies.filter((s) => s.status === 'active' || s.status === 'draft');

    // NVIDIA Connection Test state
    const [testModel, setTestModel] = useState(labState.nvidia_nim.default_model || 'qwen/qwen4-35b-a3b');
    const [approvePing, setApprovePing] = useState(false);
    const [testingConn, setTestingConn] = useState(false);
    const [connResult, setConnResult] = useState<ConnectionTestResult | null>(null);

    // Lab Experiment Launcher state
    const [expName, setExpName] = useState('5-Agent Research Lab Cycle');
    const [datasetUuid, setDatasetUuid] = useState(validDatasets[0]?.uuid ?? '');
    const [strategyUuid, setStrategyUuid] = useState(activeStrategies[0]?.uuid ?? '');
    const [provider, setProvider] = useState<'local_deterministic' | 'nvidia_nim'>('local_deterministic');
    const [model, setModel] = useState(labState.nvidia_nim.default_model || 'qwen/qwen4-35b-a3b');
    const [initialEquity, setInitialEquity] = useState('10000');
    const [fixedLots, setFixedLots] = useState('0.10');
    const [randomSeed, setRandomSeed] = useState('42');
    const [maxRounds, setMaxRounds] = useState('1');
    const [maxApiRequests, setMaxApiRequests] = useState('8');
    const [tokenBudget, setTokenBudget] = useState('16000');
    const [executionMode, setExecutionMode] = useState<'sync' | 'async'>('sync');
    const [pinParams, setPinParams] = useState(false);
    const [approveExternalRun, setApproveExternalRun] = useState(false);
    const [busy, setBusy] = useState<string | null>(null);

    // Inspected 5-agent timeline
    const [inspectedLab, setInspectedLab] = useState<LabReportDetail | null>(null);
    const [loadingTimeline, setLoadingTimeline] = useState(false);

    // Worker enqueue form state
    const [workerDsUuid, setWorkerDsUuid] = useState(validDatasets[0]?.uuid ?? '');
    const [workerStrat, setWorkerStrat] = useState('ma_crossover');
    const [workerSeed, setWorkerSeed] = useState('42');

    const handleTestNvidiaConnection = async () => {
        setTestingConn(true);
        setConnResult(null);
        try {
            const resp = await fetch('/research/nvidia/test-connection', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Accept: 'application/json',
                    'X-XSRF-TOKEN': getCsrfToken(),
                },
                body: JSON.stringify({ model: testModel, approve_external: approvePing }),
            });
            const data = (await resp.json()) as ConnectionTestResult;
            setConnResult(data);
        } catch (err) {
            setConnResult({
                ok: false,
                status: 'connection_failed',
                message: err instanceof Error ? err.message : 'Unable to reach local server endpoint.',
            });
        } finally {
            setTestingConn(false);
        }
    };

    const handleStartLabExperiment = (e: React.FormEvent) => {
        e.preventDefault();
        const ds = datasetUuid || validDatasets[0]?.uuid;
        const st = strategyUuid || activeStrategies[0]?.uuid;
        if (!ds || !st) return;

        setBusy('start-lab');
        router.post(
            '/research/lab/experiments',
            {
                name: expName,
                dataset_uuid: ds,
                strategy_uuid: st,
                provider,
                model,
                initial_equity: Number(initialEquity),
                fixed_lots: Number(fixedLots),
                random_seed: Number(randomSeed),
                max_rounds: Number(maxRounds),
                max_api_requests: Number(maxApiRequests),
                token_budget: Number(tokenBudget),
                pin_strategy: true,
                pin_params: pinParams,
                approve_external: provider === 'nvidia_nim' ? approveExternalRun : false,
                execution_mode: executionMode,
            },
            { preserveScroll: true, onFinish: () => setBusy(null) }
        );
    };

    const handleInspectTimeline = async (uuid: string) => {
        setLoadingTimeline(true);
        try {
            const resp = await fetch(`/api/research/lab/experiments/${encodeURIComponent(uuid)}`, {
                headers: { Accept: 'application/json' },
            });
            if (resp.ok) {
                setInspectedLab((await resp.json()) as LabReportDetail);
            }
        } finally {
            setLoadingTimeline(false);
        }
    };

    const handleWorkerAction = (action: 'enable' | 'pause' | 'stop' | 'tick') => {
        setBusy(`worker-${action}`);
        router.post('/research/worker/control', { action }, { preserveScroll: true, onFinish: () => setBusy(null) });
    };

    const handleWorkerEnqueue = (e: React.FormEvent) => {
        e.preventDefault();
        const ds = workerDsUuid || validDatasets[0]?.uuid;
        if (!ds) return;
        setBusy('worker-enqueue');
        router.post(
            '/research/worker/enqueue',
            {
                dataset_uuid: ds,
                strategy_name: workerStrat,
                provider: 'local_deterministic',
                random_seed: Number(workerSeed),
                max_rounds: 1,
            },
            { preserveScroll: true, onFinish: () => setBusy(null) }
        );
    };

    const nim = labState.nvidia_nim;
    const usage = labState.today_api_usage;
    const wState = labState.worker.state;

    return (
        <div className="space-y-6">
            <div>
                <p className="text-xs font-semibold uppercase tracking-widest text-cyan-400">
                    V1.2 Multi-Agent Research Laboratory
                </p>
                <h1 className="text-2xl font-bold">AI Experimentation Lab</h1>
                <p className="mt-1 text-sm text-slate-400">
                    Run controlled 5-agent experiments (Market Analyst → Strategy Researcher → Risk Analyst → Deterministic Backtest → Backtest Reviewer → Research Coordinator). Deterministic math remains authoritative; broker execution is permanently disabled.
                </p>
            </div>

            {/* 1. NVIDIA NIM Provider Status, API Budget & Test Connection */}
            <div className="grid gap-4 lg:grid-cols-3">
                <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                            <h2 className="text-base font-semibold text-slate-100">NVIDIA NIM Provider Status &amp; Connection Test</h2>
                            <p className="text-xs text-slate-400">
                                API keys are read strictly from server environment (.env) and are never sent to the browser.
                            </p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                            <span
                                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                                    nim.api_key_configured
                                        ? 'border-emerald-700 bg-emerald-950 text-emerald-300'
                                        : 'border-amber-700 bg-amber-950 text-amber-300'
                                }`}
                            >
                                {nim.api_key_configured ? 'API Key Configured (Env)' : 'Configuration Required (No Key)'}
                            </span>
                            <span
                                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                                    nim.enabled
                                        ? 'border-cyan-700 bg-cyan-950 text-cyan-300'
                                        : 'border-slate-700 bg-slate-950 text-slate-400'
                                }`}
                            >
                                {nim.enabled ? 'NVIDIA Provider Enabled' : 'Local Deterministic Default'}
                            </span>
                        </div>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                        <div>
                            <label className="block text-xs text-slate-400">Target NVIDIA Model</label>
                            <select
                                value={testModel}
                                onChange={(e) => setTestModel(e.target.value)}
                                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-mono"
                            >
                                {nim.supported_models.map((m) => (
                                    <option key={m} value={m}>
                                        {m}
                                    </option>
                                ))}
                            </select>
                        </div>
                        <div className="flex flex-col justify-end gap-2">
                            <label className="flex items-center gap-2 text-xs text-slate-300">
                                <input
                                    type="checkbox"
                                    disabled
                                    checked={approvePing}
                                    onChange={(e) => setApprovePing(e.target.checked)}
                                    className="rounded border-slate-600 bg-slate-950"
                                />
                                External requests require a scoped worker grant
                            </label>
                            <button
                                type="button"
                                disabled
                                onClick={handleTestNvidiaConnection}
                                className="rounded-lg border border-cyan-700 bg-cyan-950 px-4 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                            >
                                {testingConn ? 'Checking provider settings...' : 'Unscoped connection test disabled'}
                            </button>
                        </div>
                    </div>

                    {connResult && (
                        <div
                            className={`rounded-lg border p-3 text-xs ${
                                connResult.ok
                                    ? 'border-emerald-700 bg-emerald-950/50 text-emerald-200'
                                    : 'border-amber-700 bg-amber-950/50 text-amber-200'
                            }`}
                        >
                            <div className="font-semibold uppercase tracking-wide">
                                Status: {connResult.status}
                                {connResult.http_status ? ` · HTTP ${connResult.http_status}` : ''}
                                {connResult.latency_ms ? ` · ${connResult.latency_ms} ms` : ''}
                                {connResult.usage?.total_tokens
                                    ? ` · ${connResult.usage.total_tokens} tok (${connResult.usage.prompt_tokens ?? 0} in / ${connResult.usage.completion_tokens ?? 0} out)`
                                    : ''}
                            </div>
                            <p className="mt-1">{connResult.message}</p>
                            {connResult.response_text && (
                                <p className="mt-1 font-mono text-[11px] text-emerald-100">
                                    Response: {connResult.response_text}
                                </p>
                            )}
                            {connResult.provider_error && (
                                <p className="mt-1 font-mono text-[11px] text-amber-100">
                                    Provider detail: {JSON.stringify(connResult.provider_error)}
                                </p>
                            )}
                            {connResult.diagnostics && (
                                <p className="mt-1 font-mono text-[11px] opacity-85">
                                    host={connResult.diagnostics.hostname ?? 'none'} · stage={connResult.diagnostics.request_stage} · category={connResult.diagnostics.error_category} · tls={connResult.diagnostics.tls_verify_enabled ? 'on' : 'off'}
                                </p>
                            )}
                        </div>
                    )}
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3">
                    <h2 className="text-base font-semibold text-slate-100">Daily API Usage &amp; Budgets</h2>
                    <div className="space-y-2 text-xs font-mono">
                        <div className="flex justify-between">
                            <span className="text-slate-400">Requests Today</span>
                            <span className="text-slate-100">
                                {usage.requests} / {nim.daily_request_budget}
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">Tokens Today</span>
                            <span className="text-slate-100">
                                {usage.tokens.toLocaleString()} / {nim.daily_token_budget.toLocaleString()}
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">Rate Limit (429) Hits</span>
                            <span className={usage.rate_limits > 0 ? 'text-amber-300' : 'text-slate-300'}>
                                {usage.rate_limits}
                            </span>
                        </div>
                        <div className="flex justify-between">
                            <span className="text-slate-400">Provider Errors</span>
                            <span className={usage.errors > 0 ? 'text-rose-300' : 'text-slate-300'}>{usage.errors}</span>
                        </div>
                    </div>
                    <p className="text-[11px] text-slate-500 pt-2 border-t border-slate-800">
                        Budgets halt external requests before exceeding configured caps. Usage counters reflect local telemetry, not billing invoices.
                    </p>
                </section>
            </div>

            {/* 2. Lab Launcher + Experiment History */}
            <div className="grid gap-6 lg:grid-cols-3">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                    <h2 className="text-base font-semibold text-slate-100">Configure Lab Experiment</h2>
                    {validDatasets.length === 0 || activeStrategies.length === 0 ? (
                        <p className="mt-3 text-xs text-amber-300">
                            Register at least one validated dataset and baseline strategy first.
                        </p>
                    ) : (
                        <form onSubmit={handleStartLabExperiment} className="mt-4 space-y-3 text-xs">
                            <div>
                                <label className="block text-slate-400">Experiment Name</label>
                                <input
                                    type="text"
                                    required
                                    value={expName}
                                    onChange={(e) => setExpName(e.target.value)}
                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm"
                                />
                            </div>
                            <div className="grid grid-cols-2 gap-2">
                                <div>
                                    <label className="block text-slate-400">Historical Dataset</label>
                                    <select
                                        value={datasetUuid || validDatasets[0]?.uuid}
                                        onChange={(e) => setDatasetUuid(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    >
                                        {validDatasets.map((d) => (
                                            <option key={d.uuid} value={d.uuid}>
                                                {d.symbol} {d.timeframe}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                                <div>
                                    <label className="block text-slate-400">Strategy Template</label>
                                    <select
                                        value={strategyUuid || activeStrategies[0]?.uuid}
                                        onChange={(e) => setStrategyUuid(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    >
                                        {activeStrategies.map((s) => (
                                            <option key={s.uuid} value={s.uuid}>
                                                {s.name} v{s.version}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                            </div>
                            <div className="grid grid-cols-2 gap-2">
                                <div>
                                    <label className="block text-slate-400">AI Provider</label>
                                    <select
                                        value={provider}
                                        onChange={(e) => setProvider(e.target.value as 'local_deterministic' | 'nvidia_nim')}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    >
                                        <option value="local_deterministic">Local Deterministic</option>
                                        <option value="nvidia_nim" disabled>NVIDIA NIM (scoped worker only)</option>
                                    </select>
                                </div>
                                <div>
                                    <label className="block text-slate-400">Model</label>
                                    <select
                                        value={model}
                                        disabled={provider !== 'nvidia_nim'}
                                        onChange={(e) => setModel(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 disabled:opacity-50"
                                    >
                                        {nim.supported_models.map((m) => (
                                            <option key={m} value={m}>
                                                {m}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                            </div>
                            <div className="grid grid-cols-3 gap-2">
                                <div>
                                    <label className="block text-slate-400">Capital ($)</label>
                                    <input
                                        type="number"
                                        value={initialEquity}
                                        onChange={(e) => setInitialEquity(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                                <div>
                                    <label className="block text-slate-400">Lots</label>
                                    <input
                                        type="number"
                                        step="0.01"
                                        value={fixedLots}
                                        onChange={(e) => setFixedLots(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                                <div>
                                    <label className="block text-slate-400">Seed</label>
                                    <input
                                        type="number"
                                        value={randomSeed}
                                        onChange={(e) => setRandomSeed(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                            </div>
                            <div className="grid grid-cols-3 gap-2">
                                <div>
                                    <label className="block text-slate-400">Max Rounds</label>
                                    <input
                                        type="number"
                                        min={1}
                                        max={3}
                                        value={maxRounds}
                                        onChange={(e) => setMaxRounds(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                                <div>
                                    <label className="block text-slate-400">Max API Req</label>
                                    <input
                                        type="number"
                                        min={1}
                                        max={20}
                                        value={maxApiRequests}
                                        onChange={(e) => setMaxApiRequests(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                                <div>
                                    <label className="block text-slate-400">Token Cap</label>
                                    <input
                                        type="number"
                                        min={500}
                                        step={500}
                                        value={tokenBudget}
                                        onChange={(e) => setTokenBudget(e.target.value)}
                                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                    />
                                </div>
                            </div>
                            <div>
                                <label className="block text-slate-400">Execution Mode</label>
                                <select
                                    value={executionMode}
                                    onChange={(e) => setExecutionMode(e.target.value as 'sync' | 'async')}
                                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                                >
                                    <option value="sync">Run Immediately (Bounded)</option>
                                    <option value="async">Queue Asynchronous Laravel Job</option>
                                </select>
                            </div>
                            <label className="flex items-center gap-2 text-[11px] text-slate-300">
                                <input
                                    type="checkbox"
                                    checked={pinParams}
                                    onChange={(e) => setPinParams(e.target.checked)}
                                    className="rounded border-slate-600 bg-slate-950"
                                />
                                Lock exact strategy parameters (controlled comparison mode)
                            </label>
                            {provider === 'nvidia_nim' && (
                                <label className="flex items-start gap-2 rounded-lg border border-amber-800 bg-amber-950/40 p-2.5 text-[11px] text-amber-200">
                                    <input
                                        type="checkbox"
                                        checked={approveExternalRun}
                                        onChange={(e) => setApproveExternalRun(e.target.checked)}
                                        className="mt-0.5 rounded border-amber-600 bg-slate-950"
                                    />
                                    I explicitly authorize sending minimized summary statistics (no raw datasets) to NVIDIA NIM within configured budgets.
                                </label>
                            )}
                            <button
                                type="submit"
                                disabled={busy !== null}
                                className="w-full rounded-lg border border-cyan-700 bg-cyan-950 px-4 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                            >
                                {busy === 'start-lab' ? 'Running 5-Agent Cycle...' : 'Start Lab Experiment'}
                            </button>
                        </form>
                    )}
                </section>

                <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                    <h2 className="text-base font-semibold text-slate-100">Experimentation Lab History &amp; Agent Timeline</h2>
                    {experiments.length === 0 ? (
                        <p className="text-xs text-slate-400">No experiments recorded yet.</p>
                    ) : (
                        <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                            {experiments.map((exp) => (
                                <div key={exp.uuid} className="rounded-lg border border-slate-800 bg-slate-950 p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                                    <div>
                                        <div className="font-semibold text-slate-100">{exp.name}</div>
                                        <div className="text-[11px] text-slate-400">
                                            {exp.dataset ? `${exp.dataset.symbol} ${exp.dataset.timeframe}` : '—'} ·{' '}
                                            {exp.strategy ? `${exp.strategy.name} v${exp.strategy.version}` : '—'} ·{' '}
                                            <span className="text-cyan-300">{exp.ai_provider ?? 'local_deterministic'}</span>
                                        </div>
                                    </div>
                                    <div className="flex flex-wrap items-center gap-1.5">
                                        {exp.evidence_contradiction_count && exp.evidence_contradiction_count > 0 ? (
                                            <span className="rounded-full border border-rose-700 bg-rose-950 px-2 py-0.5 text-[10px] font-semibold uppercase text-rose-200">
                                                EVIDENCE CONTRADICTION ({exp.evidence_contradiction_count})
                                            </span>
                                        ) : null}
                                        {exp.parameters_pinned && (
                                            <span className="rounded-full border border-cyan-800 bg-cyan-950 px-2 py-0.5 text-[10px] font-mono uppercase text-cyan-200">
                                                PINNED
                                            </span>
                                        )}
                                        {exp.degraded && (
                                            <span
                                                title={exp.degraded_reason ?? 'One or more agent calls fell back or failed evidence validation.'}
                                                className="rounded-full border border-amber-700 bg-amber-950 px-2 py-0.5 text-[10px] font-semibold uppercase text-amber-200"
                                            >
                                                DEGRADED
                                            </span>
                                        )}
                                        <span className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] uppercase text-slate-300">
                                            {exp.status}
                                        </span>
                                        <button
                                            type="button"
                                            onClick={() => handleInspectTimeline(exp.uuid)}
                                            className="rounded border border-cyan-700 bg-cyan-950 px-2.5 py-1 text-[11px] text-cyan-200 hover:bg-cyan-900"
                                        >
                                            Agent Timeline
                                        </button>
                                        {exp.latest_run && (
                                            <button
                                                type="button"
                                                onClick={() => onInspectBacktest(exp.latest_run!.uuid)}
                                                className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
                                            >
                                                Charts
                                            </button>
                                        )}
                                        <a
                                            href={`/api/research/lab/experiments/${encodeURIComponent(exp.uuid)}/export`}
                                            className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                                        >
                                            Export JSON
                                        </a>
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}

                    {loadingTimeline && (
                        <div className="rounded-lg border border-cyan-800 bg-cyan-950/40 p-3 text-xs text-cyan-200">
                            Loading 5-agent execution timeline...
                        </div>
                    )}

                    {inspectedLab && (() => {
                        const execSum = inspectedLab.lab_report?.agent_execution_summary;
                        const evSum = inspectedLab.evidence_validation_summary ?? inspectedLab.lab_report?.evidence_validation_summary;
                        const memAudit = inspectedLab.memory_retrieval_audit ?? inspectedLab.lab_report?.memory_retrieval_audit;
                        const hoExp = inspectedLab.holdout_exposure ?? inspectedLab.lab_report?.holdout_exposure;
                        const warnings = inspectedLab.research_integrity_warnings ?? inspectedLab.lab_report?.research_integrity_warnings ?? [];
                        const usageObj = inspectedLab.lab_report?.api_usage;
                        const digestVer = inspectedLab.evidence_digest_version ?? inspectedLab.lab_report?.evidence_digest_version;
                        const budgetPlan = inspectedLab.cycle_budget_plan ?? inspectedLab.lab_report?.cycle_budget_plan;
                        const completeness = inspectedLab.research_completeness ?? inspectedLab.lab_report?.research_completeness;
                        const memComp = inspectedLab.memory_completeness ?? inspectedLab.lab_report?.memory_completeness;
                        const totalAgents = execSum?.total_agents ?? inspectedLab.lab_report?.messages?.length ?? 0;
                        const realNimCount = execSum?.real_nvidia_count ?? 0;
                        const fbCount = execSum?.deterministic_fallback_count ?? 0;
                        const evContradictions = inspectedLab.evidence_contradiction_count ?? evSum?.total_contradictions ?? 0;
                        const transportClean = execSum?.transport_clean ?? (fbCount === 0 && !inspectedLab.budget_violation_detected);
                        const paramsPinned = inspectedLab.parameters_pinned ?? execSum?.parameters_pinned ?? false;

                        return (
                        <div className="rounded-xl border border-cyan-800/80 bg-slate-950 p-4 space-y-3">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-2">
                                    <h3 className="text-sm font-semibold text-cyan-300">
                                        Agent Timeline: {inspectedLab.name}
                                    </h3>
                                    {inspectedLab.lab_report?.messages?.length ? (
                                        <>
                                            <span
                                                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                                                    transportClean
                                                        ? 'border-emerald-700 bg-emerald-950 text-emerald-200'
                                                        : 'border-amber-700 bg-amber-950 text-amber-200'
                                                }`}
                                            >
                                                {transportClean ? 'TRANSPORT CLEAN' : `TRANSPORT DEGRADED (${fbCount} FB)`}
                                            </span>
                                            <span
                                                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                                                    evContradictions > 0
                                                        ? 'border-rose-700 bg-rose-950 text-rose-200'
                                                        : evSum?.status === 'flagged'
                                                        ? 'border-amber-700 bg-amber-950 text-amber-200'
                                                        : 'border-emerald-700 bg-emerald-950 text-emerald-200'
                                                }`}
                                            >
                                                {evContradictions > 0
                                                    ? `EVIDENCE CONTRADICTIONS: ${evContradictions}`
                                                    : evSum?.status === 'flagged'
                                                    ? 'EVIDENCE FLAGGED'
                                                    : 'EVIDENCE GUARD: PASS'}
                                            </span>
                                        </>
                                    ) : null}
                                </div>
                                <button
                                    type="button"
                                    onClick={() => setInspectedLab(null)}
                                    className="text-xs text-slate-400 hover:text-slate-200"
                                >
                                    Close
                                </button>
                            </div>

                            {inspectedLab.lab_report?.messages?.length ? (
                                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4 text-[11px] font-mono">
                                    <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
                                        <div className="text-slate-500">Provider / Execution</div>
                                        <div className="text-slate-200">
                                            NVIDIA {realNimCount}/{totalAgents} · Fallback {fbCount}/{totalAgents}
                                        </div>
                                    </div>
                                    <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
                                        <div className="text-slate-500">Params &amp; Token Budget</div>
                                        <div className="text-slate-200">
                                            {paramsPinned ? 'PARAMS PINNED' : 'FREE PARAMS'} ·{' '}
                                            <span className={inspectedLab.budget_violation_detected ? 'text-rose-300' : 'text-emerald-300'}>
                                                {inspectedLab.budget_violation_detected ? 'BUDGET VIOLATION' : 'BUDGET OK'}
                                            </span>
                                            {usageObj?.tokens_used !== undefined && usageObj?.token_budget !== undefined
                                                ? ` (${usageObj.tokens_used}/${usageObj.token_budget})`
                                                : ''}
                                        </div>
                                    </div>
                                    <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
                                        <div className="text-slate-500">Holdout Protection</div>
                                        <div className={hoExp?.holdout_previously_inspected ? 'text-amber-300' : 'text-emerald-300'}>
                                            {memAudit?.holdout_protection_enforced ? 'PROTECTED' : 'UNVERIFIED'} ·{' '}
                                            {hoExp
                                                ? hoExp.holdout_previously_inspected
                                                    ? `REPEATED (${hoExp.prior_holdout_evaluations_count ?? 0} prior)`
                                                    : 'UNTOUCHED HOLDOUT'
                                                : 'LEGACY RUN'}
                                        </div>
                                    </div>
                                    <div className="rounded border border-slate-800 bg-slate-900/80 p-2">
                                        <div className="text-slate-500">Prior Memory Filter &amp; Digest</div>
                                        <div className="text-slate-200">
                                            {memAudit
                                                ? `${memAudit.retrieved_count ?? 0} ret · ${memAudit.excluded_total_count ?? 0} excl`
                                                : 'Not recorded'}
                                            {digestVer ? ` · ${digestVer}` : ''}
                                            {completeness ? ` · ${completeness}` : ''}
                                            {memComp?.final_state ? ` (${memComp.final_state})` : ''}
                                        </div>
                                    </div>
                                </div>
                            ) : null}

                            {budgetPlan && budgetPlan.agents && budgetPlan.agents.length > 0 && (
                                <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3 space-y-2 text-[11px] font-mono">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="font-sans text-xs font-semibold text-cyan-300">
                                            Cycle Token Budget Allocation ({budgetPlan.planner_version ?? 'v1.5.2'})
                                            {digestVer ? ` · Digest ${digestVer}` : ''}
                                        </span>
                                        <span className="text-slate-300">
                                            Remaining: {budgetPlan.remaining_cycle_tokens.toLocaleString()} / {budgetPlan.cycle_token_budget.toLocaleString()} tok ·{' '}
                                            Coordinator:{' '}
                                            <span
                                                className={
                                                    budgetPlan.coordinator_budget?.coordinator_capacity_available
                                                        ? 'text-emerald-300'
                                                        : 'text-rose-300'
                                                }
                                            >
                                                {budgetPlan.coordinator_budget?.status ?? 'unknown'}
                                            </span>{' '}
                                            (floor {budgetPlan.coordinator_budget?.coordinator_min_required_tokens ?? 0})
                                        </span>
                                    </div>
                                    <p className="font-sans text-[10px] text-slate-400">
                                        Estimates (Est. Input / Allowance) are conservative pre-call reservations and are explicitly separated from Confirmed Actual provider token counts.
                                    </p>
                                    <div className="overflow-x-auto">
                                        <table className="w-full text-left text-[10px]">
                                            <thead className="border-b border-slate-800 text-slate-400">
                                                <tr>
                                                    <th className="py-1 pr-2">Agent</th>
                                                    <th className="py-1 pr-2">Est. Input (Est.)</th>
                                                    <th className="py-1 pr-2">Comp. Allowance</th>
                                                    <th className="py-1 pr-2">Confirmed Actual (In/Out/Tot)</th>
                                                    <th className="py-1 pr-2">Rem. After</th>
                                                    <th className="py-1">Status / Schema Note</th>
                                                </tr>
                                            </thead>
                                            <tbody className="divide-y divide-slate-800/60">
                                                {budgetPlan.agents.map((row, rIdx) => (
                                                    <tr key={`${row.role}-${row.round_number}-${rIdx}`}>
                                                        <td className="py-1 pr-2 text-slate-200">{row.role}</td>
                                                        <td className="py-1 pr-2 text-amber-200">
                                                            {row.estimated_input_tokens ?? `~${row.target_input_tokens}`}
                                                        </td>
                                                        <td className="py-1 pr-2 text-cyan-200">
                                                            {row.completion_allowance ?? row.max_completion_cap}
                                                        </td>
                                                        <td className="py-1 pr-2 text-emerald-200">
                                                            {row.actual_total_tokens !== null && row.actual_total_tokens !== undefined
                                                                ? `${row.actual_prompt_tokens ?? 0}/${row.actual_completion_tokens ?? 0}/${row.actual_total_tokens}`
                                                                : 'Not confirmed'}
                                                        </td>
                                                        <td className="py-1 pr-2 text-slate-300">
                                                            {row.remaining_after_call !== null && row.remaining_after_call !== undefined
                                                                ? row.remaining_after_call.toLocaleString()
                                                                : '—'}
                                                        </td>
                                                        <td className="py-1 text-slate-300">
                                                            {row.status}
                                                            {row.schema_rejection_reason ? (
                                                                <span className="ml-1 text-rose-300">· {row.schema_rejection_reason.slice(0, 90)}</span>
                                                            ) : null}
                                                        </td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                </div>
                            )}

                            <p className="text-[11px] text-slate-400">
                                Scientific notice: Transport completion (HTTP 200 / schema pass) is independent from analytical validity and NEVER implies strategy profitability or future edge.
                            </p>

                            {inspectedLab.degraded && inspectedLab.degraded_reason && (
                                <div className="rounded-lg border border-amber-800 bg-amber-950/40 px-3 py-2 text-xs text-amber-200">
                                    Degraded cycle notice: {inspectedLab.degraded_reason}
                                </div>
                            )}
                            {inspectedLab.budget_violation_detected && (
                                <div className="rounded-lg border border-rose-800 bg-rose-950/50 px-3 py-2 text-xs text-rose-200">
                                    Hard token budget violation recorded: provider-reported usage exceeded reserved allowance; subsequent NVIDIA calls were halted.
                                </div>
                            )}
                            {warnings.length > 0 && (
                                <div className="rounded-lg border border-amber-800/80 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200 space-y-1">
                                    <div className="font-semibold uppercase tracking-wide text-amber-300">
                                        Research-Integrity Warnings ({warnings.length})
                                    </div>
                                    <ul className="list-disc pl-4 space-y-0.5">
                                        {warnings.map((w, wIdx) => (
                                            <li key={wIdx}>{w}</li>
                                        ))}
                                    </ul>
                                </div>
                            )}
                            {!inspectedLab.lab_report?.messages?.length ? (
                                <p className="text-xs text-slate-400">
                                    This experiment ran in standalone backtest mode (no 5-agent lab timeline attached). Launch via AI Experimentation Lab above to record all 5 agents.
                                </p>
                            ) : (
                                <div className="space-y-2.5">
                                    {inspectedLab.lab_report.messages.map((m, idx) => (
                                        <div key={`${m.role}-${idx}`} className="rounded-lg border border-slate-800 bg-slate-900 p-3 text-xs space-y-1.5">
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <div className="flex flex-wrap items-center gap-1.5">
                                                    <span className="font-semibold uppercase text-cyan-300">
                                                        R{m.round_number} · {m.role.replace(/_/g, ' ')}
                                                    </span>
                                                    <span className={`rounded border px-1.5 py-0.5 text-[10px] font-mono ${providerBadge(m.provider_mode, m.used_fallback, m.execution_outcome)}`}>
                                                        {outcomeBadgeLabel(m)}
                                                    </span>
                                                    {m.request_id ? (
                                                        <span className="rounded border border-cyan-900 bg-slate-950 px-1.5 py-0.5 text-[10px] font-mono text-cyan-300">
                                                            {m.request_id}
                                                        </span>
                                                    ) : m.external_request_state && m.external_request_state !== 'not_attempted' ? (
                                                        <span className="rounded border border-amber-900 bg-slate-950 px-1.5 py-0.5 text-[10px] font-mono text-amber-300">
                                                            {m.external_request_state}
                                                        </span>
                                                    ) : null}
                                                    {m.finish_reason && (
                                                        <span
                                                            className={`rounded border px-1.5 py-0.5 text-[10px] font-mono ${
                                                                m.finish_reason === 'length'
                                                                    ? 'border-rose-800 bg-rose-950/70 text-rose-200'
                                                                    : 'border-slate-700 bg-slate-950 text-slate-300'
                                                            }`}
                                                        >
                                                            {m.finish_reason === 'length' ? 'TRUNCATED (length)' : `finish:${m.finish_reason}`}
                                                        </span>
                                                    )}
                                                    {m.schema_validation_passed !== undefined && (
                                                        <span
                                                            className={`rounded border px-1.5 py-0.5 text-[10px] font-mono ${
                                                                m.schema_validation_passed
                                                                    ? 'border-emerald-800 bg-emerald-950/60 text-emerald-300'
                                                                    : 'border-rose-800 bg-rose-950/60 text-rose-300'
                                                            }`}
                                                        >
                                                            {m.schema_validation_passed ? 'SCHEMA PASS' : 'SCHEMA FAIL'}
                                                        </span>
                                                    )}
                                                    {m.evidence_validation && (
                                                        <span
                                                            className={`rounded border px-1.5 py-0.5 text-[10px] font-mono ${
                                                                m.evidence_validation.status === 'contradiction_rejected'
                                                                    ? 'border-rose-700 bg-rose-950 text-rose-200'
                                                                    : m.evidence_validation.status === 'flagged'
                                                                    ? 'border-amber-700 bg-amber-950 text-amber-200'
                                                                    : 'border-emerald-800 bg-emerald-950/60 text-emerald-300'
                                                            }`}
                                                        >
                                                            {m.evidence_validation.status === 'contradiction_rejected'
                                                                ? `EVIDENCE CONTRADICTION (${m.evidence_validation.contradiction_count})`
                                                                : m.evidence_validation.status === 'flagged'
                                                                ? `EVIDENCE FLAGGED (${m.evidence_validation.warning_count})`
                                                                : 'EVIDENCE PASS'}
                                                        </span>
                                                    )}
                                                </div>
                                                <span className="font-mono text-[11px] text-slate-400">
                                                    {m.latency_ms}ms ·{' '}
                                                    {m.reserved_tokens ? `res ${m.reserved_tokens} (max ${m.effective_max_tokens ?? 0}) · ` : ''}
                                                    {m.prompt_tokens || m.completion_tokens
                                                        ? `${m.tokens_used} tok (${m.prompt_tokens ?? 0} in / ${m.completion_tokens ?? 0} out)`
                                                        : `${m.tokens_used} tok`}{' '}
                                                    · Heuristic {(m.confidence * 100).toFixed(0)}% (Uncalibrated)
                                                </span>
                                            </div>
                                            <p className="text-slate-200">{m.hypothesis_or_result}</p>
                                            {m.evidence_validation?.contradictions && m.evidence_validation.contradictions.length > 0 && (
                                                <div className="rounded border border-rose-800/80 bg-rose-950/40 p-2 text-[11px] text-rose-200 space-y-1">
                                                    {m.evidence_validation.contradictions.map((c, cIdx) => (
                                                        <div key={cIdx}>
                                                            <span className="font-mono font-semibold">[{c.rule_id}]</span> {c.message}
                                                        </div>
                                                    ))}
                                                </div>
                                            )}
                                            {m.fallback_reason && (
                                                <p className="text-[11px] text-amber-300">
                                                    {m.fallback_category ? `[${m.fallback_category}] ` : ''}
                                                    Fallback note: {m.fallback_reason}
                                                </p>
                                            )}
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                        );
                    })()}
                </section>
            </div>

            {/* 3. Controlled Provider Comparison + Optional Background Research Worker */}
            <div className="grid gap-6 lg:grid-cols-2">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3">
                    <h2 className="text-base font-semibold text-slate-100">
                        Controlled Provider Comparison (Local vs NVIDIA NIM)
                    </h2>
                    <p className="text-xs text-slate-400">
                        Metrics computed strictly from recorded research-memory runs. Zero fabricated NVIDIA activity.
                    </p>
                    <table className="w-full text-left text-xs font-mono">
                        <thead className="border-b border-slate-800 text-slate-400">
                            <tr>
                                <th className="py-2">Metric</th>
                                <th className="py-2">Local Deterministic</th>
                                <th className="py-2">NVIDIA NIM</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70">
                            {[
                                ['Experiments', labState.provider_comparison?.local_deterministic?.experiments_count ?? 0, labState.provider_comparison?.nvidia_nim?.experiments_count ?? 0],
                                ['Degraded Experiments', labState.provider_comparison?.local_deterministic?.degraded_experiments_count ?? 0, labState.provider_comparison?.nvidia_nim?.degraded_experiments_count ?? 0],
                                ['Memory Entries', labState.provider_comparison?.local_deterministic?.entries_count ?? 0, labState.provider_comparison?.nvidia_nim?.entries_count ?? 0],
                                ['Fallback Rate', labState.provider_comparison?.local_deterministic?.fallback_rate_pct !== null && labState.provider_comparison?.local_deterministic?.fallback_rate_pct !== undefined ? `${labState.provider_comparison.local_deterministic.fallback_rate_pct}%` : 'N/A', labState.provider_comparison?.nvidia_nim?.fallback_rate_pct !== null && labState.provider_comparison?.nvidia_nim?.fallback_rate_pct !== undefined ? `${labState.provider_comparison.nvidia_nim.fallback_rate_pct}%` : 'N/A'],
                                ['Reviewer Rejection %', labState.provider_comparison?.local_deterministic?.reviewer_rejection_rate_pct !== null && labState.provider_comparison?.local_deterministic?.reviewer_rejection_rate_pct !== undefined ? `${labState.provider_comparison.local_deterministic.reviewer_rejection_rate_pct}%` : 'N/A', labState.provider_comparison?.nvidia_nim?.reviewer_rejection_rate_pct !== null && labState.provider_comparison?.nvidia_nim?.reviewer_rejection_rate_pct !== undefined ? `${labState.provider_comparison.nvidia_nim.reviewer_rejection_rate_pct}%` : 'N/A'],
                                ['Total Tokens', labState.provider_comparison?.local_deterministic?.total_tokens ?? 0, labState.provider_comparison?.nvidia_nim?.total_tokens ?? 0],
                                ['Avg Latency (ms)', labState.provider_comparison?.local_deterministic?.avg_latency_ms ?? 'N/A', labState.provider_comparison?.nvidia_nim?.avg_latency_ms ?? 'N/A'],
                                ['Mean OOS Net ($)', labState.provider_comparison?.local_deterministic?.mean_oos_net_profit ?? 'N/A', labState.provider_comparison?.nvidia_nim?.mean_oos_net_profit ?? 'N/A'],
                            ].map(([label, loc, nimVal]) => (
                                <tr key={String(label)}>
                                    <td className="py-1.5 text-slate-400">{label}</td>
                                    <td className="py-1.5 text-cyan-200">{String(loc)}</td>
                                    <td className="py-1.5 text-emerald-200">{String(nimVal)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </section>

                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                            <h2 className="text-base font-semibold text-slate-100">Optional Background Research Worker</h2>
                            <p className="text-[11px] text-slate-400">
                                Disabled by default. Processes approved local jobs while local services and PC remain running (stops on PC shutdown).
                            </p>
                        </div>
                        <span
                            className={`rounded-full border px-2.5 py-0.5 text-[11px] uppercase font-medium ${
                                wState.enabled && wState.status === 'running'
                                    ? 'border-emerald-700 bg-emerald-950 text-emerald-300'
                                    : wState.status === 'paused'
                                    ? 'border-amber-700 bg-amber-950 text-amber-300'
                                    : 'border-slate-700 bg-slate-950 text-slate-400'
                            }`}
                        >
                            {wState.status}
                        </span>
                    </div>

                    <div className="grid grid-cols-3 gap-2 text-xs font-mono">
                        <div className="rounded border border-slate-800 bg-slate-950 p-2">
                            <div className="text-slate-500">Queue Depth</div>
                            <div className="text-slate-100 font-semibold">{labState.worker.queue_depth} / {wState.max_queue_depth}</div>
                        </div>
                        <div className="rounded border border-slate-800 bg-slate-950 p-2">
                            <div className="text-slate-500">Session Done</div>
                            <div className="text-slate-100 font-semibold">{wState.session_completed_count} / {wState.max_experiments_per_session}</div>
                        </div>
                        <div className="rounded border border-slate-800 bg-slate-950 p-2">
                            <div className="text-slate-500">Failed / Recov</div>
                            <div className="text-slate-100 font-semibold">{wState.failed_job_count} / {wState.recovered_job_count}</div>
                        </div>
                    </div>

                    <div className="flex flex-wrap gap-2">
                        <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => handleWorkerAction('enable')}
                            className="rounded border border-emerald-700 bg-emerald-950 px-3 py-1.5 text-xs text-emerald-200 hover:bg-emerald-900 disabled:opacity-50"
                        >
                            Enable Worker
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => handleWorkerAction('pause')}
                            className="rounded border border-amber-700 bg-amber-950 px-3 py-1.5 text-xs text-amber-200 hover:bg-amber-900 disabled:opacity-50"
                        >
                            Pause
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => handleWorkerAction('stop')}
                            className="rounded border border-rose-700 bg-rose-950 px-3 py-1.5 text-xs text-rose-200 hover:bg-rose-900 disabled:opacity-50"
                        >
                            Stop
                        </button>
                        <button
                            type="button"
                            disabled={busy !== null || !wState.enabled}
                            onClick={() => handleWorkerAction('tick')}
                            className="rounded border border-cyan-700 bg-cyan-950 px-3 py-1.5 text-xs text-cyan-200 hover:bg-cyan-900 disabled:opacity-50"
                        >
                            Process 1 Queued Job
                        </button>
                    </div>

                    {validDatasets.length > 0 && (
                        <form onSubmit={handleWorkerEnqueue} className="flex flex-wrap items-end gap-2 pt-2 border-t border-slate-800 text-xs">
                            <select
                                value={workerDsUuid || validDatasets[0]?.uuid}
                                onChange={(e) => setWorkerDsUuid(e.target.value)}
                                className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                            >
                                {validDatasets.map((d) => (
                                    <option key={d.uuid} value={d.uuid}>
                                        {d.symbol} {d.timeframe}
                                    </option>
                                ))}
                            </select>
                            <select
                                value={workerStrat}
                                onChange={(e) => setWorkerStrat(e.target.value)}
                                className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                            >
                                <option value="ma_crossover">ma_crossover</option>
                                <option value="rsi_signal">rsi_signal</option>
                                <option value="breakout">breakout</option>
                                <option value="buy_and_hold">buy_and_hold</option>
                            </select>
                            <input
                                type="number"
                                value={workerSeed}
                                onChange={(e) => setWorkerSeed(e.target.value)}
                                className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                                title="Random seed"
                            />
                            <button
                                type="submit"
                                disabled={busy !== null}
                                className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 text-slate-200 hover:bg-slate-700"
                            >
                                Enqueue Local Job
                            </button>
                        </form>
                    )}
                </section>
            </div>
        </div>
    );
}
