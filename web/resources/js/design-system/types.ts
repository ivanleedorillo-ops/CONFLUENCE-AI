import { useCallback, useEffect, useRef, useState } from 'react';
import type { AdaptiveResearchOverviewState } from '../Components/AdaptiveResearchCenter';
import type { LabAndWorkerState } from '../Components/ExperimentationLab';
import type { MarketLibraryState } from '../Components/MarketLibraryPanel';

export type V21PageKey = 'overview' | 'trading' | 'laboratory' | 'performance' | 'settings';

export type UiComplexityMode = 'simple' | 'advanced';

export type WorkspaceKey =
    | V21PageKey
    | 'terminal'
    | 'positions'
    | 'journal'
    | 'agents'
    | 'memory'
    | 'lab'
    | 'backtests'
    | 'strategies'
    | 'datasets'
    | 'risk'
    | 'health'
    | 'audit';

export interface ResolvedV21Route {
    page: V21PageKey;
    tab?: string;
    openAdvanced?: boolean;
}

export const LEGACY_HASH_TO_V21: Record<string, ResolvedV21Route> = {
    overview: { page: 'overview' },
    trading: { page: 'trading' },
    laboratory: { page: 'laboratory' },
    performance: { page: 'performance' },
    settings: { page: 'settings', tab: 'account' },
    // Backward-compatible legacy 14-workspace deep links (V1.9 / V2.0)
    terminal: { page: 'trading', tab: 'positions' },
    positions: { page: 'trading', tab: 'positions' },
    journal: { page: 'trading', tab: 'history' },
    agents: { page: 'laboratory', tab: 'team' },
    memory: { page: 'laboratory', tab: 'knowledge' },
    lab: { page: 'laboratory', tab: 'research' },
    backtests: { page: 'performance', tab: 'historical_simulation' },
    strategies: { page: 'laboratory', tab: 'experiments' },
    datasets: { page: 'laboratory', tab: 'data' },
    risk: { page: 'settings', tab: 'risk' },
    health: { page: 'settings', tab: 'health' },
    audit: { page: 'settings', tab: 'diagnostics', openAdvanced: true },
};

export function resolveV21RouteFromHash(rawHash: string): ResolvedV21Route {
    const cleaned = rawHash.replace(/^#/, '').trim();
    if (!cleaned) return { page: 'overview' };
    const [rawKey, query] = cleaned.split('?');
    const key = rawKey.toLowerCase();
    const mapped = LEGACY_HASH_TO_V21[key] ?? { page: 'overview' as V21PageKey };
    if (query) {
        const params = new URLSearchParams(query);
        const tab = params.get('tab') || params.get('bucket') || undefined;
        if (tab) return { ...mapped, tab };
    }
    return mapped;
}

export type ThemeMode = 'light' | 'dark';

export interface FlashMessage {
    type: 'success' | 'warning' | 'error';
    message: string;
}

export interface OverviewProps {
    datasets_total: number;
    datasets_validated: number;
    total_historical_bars?: number;
    strategies_total: number;
    agents_total: number;
    experiments_total: number;
    experiments_completed: number;
    experiments_failed: number;
    backtests_completed: number;
    audit_events_total: number;
    memory_entries_total: number;
    memory_entries_loaded?: number;
    correction_overlays_total?: number;
}

export interface DatasetItem {
    uuid: string;
    symbol: string;
    timeframe: string;
    source: string;
    status: string;
    period_start: string | null;
    period_end: string | null;
    bar_count: number;
    sha256_short: string | null;
    validation: {
        is_valid?: boolean;
        weekend_gap_count?: number;
        unexpected_gap_count?: number;
        duplicate_timestamp_count?: number;
        invalid_ohlc_count?: number;
    } | null;
    created_at: string | null;
}

export interface AgentItem {
    uuid: string;
    name: string;
    role: string;
    provider: string | null;
    model: string | null;
    status: string;
    configured_status?: string;
    runtime_activity_state?: string;
    worker_enabled?: boolean;
    current_job_id?: string | null;
    last_active_at: string | null;
}

export interface StrategyItem {
    uuid: string;
    name: string;
    version: number;
    description: string | null;
    status: string;
    lifecycle_label?: string;
    authorized_for_demo?: boolean;
    implementation_ref: string | null;
    parameters: Record<string, unknown>;
    experiments_count: number;
    created_at: string | null;
}

export interface RunSummary {
    uuid: string;
    status: string;
    engine_version: string | null;
    initial_equity: string | null;
    final_equity: string | null;
    net_profit: string | null;
    max_drawdown_pct: string | null;
    win_rate_pct: string | null;
    profit_factor: string | null;
    trade_count: number;
    risk_halted: boolean;
    anti_leakage_passed: boolean | null;
    in_sample_net_profit: number | null;
    out_of_sample_net_profit: number | null;
    benchmark_oos_net_profit: number | null;
    error_message: string | null;
    started_at: string | null;
    finished_at: string | null;
    experiment_uuid?: string | null;
    experiment_name?: string | null;
    strategy_name?: string | null;
    strategy_version?: number | null;
    symbol?: string | null;
    timeframe?: string | null;
}

export interface ExperimentItem {
    uuid: string;
    name: string;
    status: string;
    random_seed: number | null;
    strategy: { uuid: string; name: string; version: number } | null;
    dataset: { uuid: string; symbol: string; timeframe: string; bar_count: number } | null;
    agent: { uuid: string; name: string; role: string } | null;
    started_at: string | null;
    finished_at: string | null;
    created_at: string | null;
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
    latest_run: RunSummary | null;
}

export interface MemoryEntry {
    entry_id?: string;
    timestamp_utc?: string;
    category?: string;
    epistemic_label?: string;
    agent?: string;
    symbol?: string;
    timeframe?: string;
    experiment_id?: string | null;
    summary?: string;
    confidence?: number | null;
    score_is_calibrated?: boolean;
    provider_mode?: string;
    requested_provider?: string;
    model_used?: string;
    execution_outcome?: string;
    finish_reason?: string | null;
    used_fallback?: boolean;
    fallback_category?: string | null;
    fallback_reason?: string | null;
    cycle_status?: string;
    degraded?: boolean;
    latency_ms?: number;
    reserved_tokens?: number;
    effective_max_tokens?: number;
    tokens_used?: number;
    outcome_status?: string;
    is_holdout_result?: boolean;
    derived_from_holdout?: boolean;
    evaluation_stage?: string;
    evidence_classification?: string;
    evidence_validation_status?: string;
    evidence_contradiction_count?: number;
    evidence?: Record<string, unknown>;
}

export interface AuditEventItem {
    uuid: string;
    event_type: string;
    severity: string;
    actor_type: string;
    actor_identifier: string | null;
    subject_type: string | null;
    subject_identifier: string | null;
    context: Record<string, unknown>;
    occurred_at: string | null;
}

export interface SystemHealth {
    research_only: boolean;
    live_trading_enabled: boolean;
    database_connected: boolean;
    database_driver: string;
    data_root: string;
    storage_accessible: boolean;
    python_venv_available: boolean;
    nvidia_nim_enabled: boolean;
    nvidia_nim_key_configured: boolean;
    checked_at_utc: string;
}

export interface ActivationGateDetail {
    gate_number: number;
    id: string;
    human_name: string;
    status: 'pass' | 'blocked' | 'pending';
    evidence_source: string;
    last_verified_utc: string | null;
    failure_reason: string | null;
    required_next_action: string | null;
    technical_details: string;
}

export interface ClockCheckDetail {
    id: string;
    human_name: string;
    status: 'pass' | 'blocked';
    why_it_matters: string;
    evidence_source: string;
    last_verified_utc: string | null;
    failure_reason: string | null;
    suggested_action: string | null;
}

export interface V19Bar {
    ms: number;
    open: number;
    high: number;
    low: number;
    close: number;
    spread?: number;
    tick_volume?: number;
    volume?: number;
    forming?: boolean;
}

export interface V21PlainStatus {
    internal_code: string;
    known: boolean;
    label: string;
    tone: 'success' | 'warning' | 'error' | 'info' | 'neutral';
    what_happened: string;
    affected_functionality: string;
    operator_action: string;
    technical_detail: string;
}

export interface V21SmallBalanceFeasibility {
    trade_available: boolean;
    code: string;
    user_title: string;
    user_message: string;
    effective_capital_usd: number;
    planned_risk_cash: number;
    min_lot_risk_cash: number | null;
    computed_volume_lots: number;
    volume_min?: number;
    stop_distance_price?: number;
    rounded_up_prohibited: boolean;
}

export interface V212ResearchCandidateReport {
    candidate_id: string;
    blueprint_id: string;
    family: string;
    symbol: string;
    timeframe: string;
    strategy_name: string;
    hypothesis_origin?: string;
    target_weakness?: string;
    parent_memory_ids?: string[];
    rationale?: string;
    params: Record<string, unknown>;
    risk_config: Record<string, unknown>;
    dataset: {
        filename: string;
        path: string;
        sha256: string;
        exclusive_cutoff_utc: string;
        holdout_rows_accessed: number;
        manifest_fingerprint?: string | null;
        training_period: { start_utc: string; end_utc: string; bars: number };
        validation_period: { start_utc: string; end_utc: string; bars: number };
    };
    training_metrics: {
        trade_count: number;
        net_profit_usd: number;
        win_rate_pct: number | null;
        profit_factor: number | null;
        expectancy_usd: number | null;
        max_drawdown_pct: number;
        drawdown_halted: boolean;
    };
    validation_metrics: {
        trade_count: number;
        net_profit_usd: number;
        total_return_pct: number | null;
        win_rate_pct: number | null;
        profit_factor: number | null;
        expectancy_usd: number | null;
        max_drawdown_pct: number;
        sharpe_ratio: number | null;
        total_costs_usd: number;
        exposure_pct: number | null;
        drawdown_halted: boolean;
        exceeds_5pct_demo_halt: boolean;
    };
    cost_stress: {
        '1_0x_net_usd': number;
        '1_0x_dd_pct': number;
        '1_5x_net_usd': number;
        '1_5x_dd_pct': number;
        '1_5x_trades': number;
        '2_0x_net_usd': number;
        '2_0x_dd_pct': number;
        '2_0x_trades': number;
        survives_1_5x: boolean;
        survives_2_0x: boolean;
    };
    benchmark_comparison: {
        passive_long_net_usd: number;
        passive_long_dd_pct: number | null;
        cash_net_usd: number;
        exposure_matched_net_usd: number;
        excess_vs_passive_long_usd: number;
        excess_vs_exposure_matched_usd: number;
        benchmark_gate_passed: boolean;
    };
    statistical_validation: {
        moving_block_bootstrap?: {
            ci95_low?: number | null;
            ci95_high?: number | null;
            mean_pnl?: number | null;
            status?: string;
            reason?: string;
        } | null;
        session_holm?: {
            raw_p_value?: number | null;
            holm_adjusted_p_value?: number | null;
            holm_adjusted_p?: number | null;
            reject_null?: boolean;
            status?: string;
            reason?: string;
        } | null;
        session_dsr?: {
            dsr_probability?: number | null;
            status?: string;
            reason?: string;
        } | null;
    };
    qualification: {
        status: string;
        failed_gates: string[];
        rejection_reasons?: string[];
    };
    duration_seconds: number;
}

export interface V22HybridModelReadiness {
    model: string;
    display_name: string;
    provider: string;
    response_generation_mode?: string;
    response_mode_label?: string;
    diagnostic_verified: boolean;
    diagnostic_status_label: string;
    diagnostic_reason: string;
    diagnostic_verified_at_utc: string | null;
    diagnostic_request_id: string | null;
    structured_output_verified?: boolean;
    structured_output_status_label?: string;
    structured_output_reason?: string;
    structured_output_verified_at_utc?: string | null;
    schema_charged_in_prompt_tokens?: boolean | null;
    workflow_verified: boolean;
    workflow_status_label: string;
    workflow_reason: string;
    workflow_verified_at_utc: string | null;
    workflow_session_id: string | null;
    eligible_for_dashboard_hybrid: boolean;
    blockers: string[];
    max_requests: number;
    max_tokens: number;
    grant_ttl_seconds: number;
    automatic_retries: number;
    availability_note: string;
    documented_context_limit?: string | null;
}

export interface V22HybridReadinessCatalog {
    schema_version: string;
    evaluated_at_utc: string;
    default_provider: string;
    any_model_eligible: boolean;
    recommended_model: string;
    models: V22HybridModelReadiness[];
    daily_budget: {
        date_utc: string;
        daily_request_limit: number;
        daily_token_limit: number;
        confirmed_requests_today: number;
        confirmed_tokens_today: number;
        available_requests: number;
        available_tokens: number;
        unresolved_requests_total: number;
        unresolved_tokens_total: number;
        session_max_requests: number;
        session_max_tokens: number;
        session_grant_ttl_seconds: number;
    };
    circuit_breaker: {
        consecutive_failures: number;
        threshold: number;
        tripped: boolean;
        emergency_stop: boolean;
    };
    expected_stages: string[];
    architecture_disclosure: string;
    research_only_notice: string;
    api_key_configured_server_side: boolean;
}

export interface V22HybridStageItem {
    id: string;
    label: string;
    status: 'waiting' | 'running' | 'completed' | 'rejected' | 'failed' | 'skipped' | 'cancelled';
    started_at_utc: string | null;
    ended_at_utc: string | null;
    detail: string | null;
}

export interface V22HybridAgentSummary {
    role: string;
    label: string;
    status: string;
    request_id: string | null;
    returned_model: string | null;
    findings: string[];
    evidence_references: string[];
    uncertainty: string[];
    limitations: string[];
    risk_concerns: string[];
    proposed_research_action: string | null;
    confidence: number | null;
    verdict: string | null;
    handoff_next_role: string | null;
    handoff_summary: string | null;
    handoff_checks: string[];
    prompt_tokens: number | null;
    completion_tokens: number | null;
    total_tokens: number | null;
    first_content_ms: number | null;
    total_ms: number | null;
    normalization_classification: string | null;
    evidence_guard_passed: boolean | null;
    rejection_reasons: string[];
}

export interface V22HybridConfirmationSummary {
    authorization_id: string;
    session_id: string;
    job_id: string;
    provider: string;
    model: string;
    model_display_name: string;
    objective: string;
    historical_period: string;
    strategy_scope: string;
    permitted_evidence_scope: string;
    config_fingerprint: string;
    max_requests: number;
    max_tokens: number;
    remaining_daily_requests: number;
    remaining_daily_tokens: number;
    grant_ttl_seconds: number;
    confirmation_expires_at_utc: string;
    automatic_retries: number;
    broker_execution_authority: string;
    sealed_holdout_restriction: string;
    diagnostic_verified: boolean;
    workflow_verified: boolean;
}

export interface V22HybridResearchReport {
    schema_version: string;
    orchestrator_version: string;
    report_type: 'nvidia_hybrid_five_agent';
    authorization_id: string;
    session_id: string;
    job_id: string;
    grant_id: string;
    objective: string;
    provider: string;
    model: string;
    is_mock: boolean;
    prompt_contract_version: string;
    transport_profile: string;
    state: string;
    verdict: string;
    failure_classification: string | null;
    halted_stage: string | null;
    halted_error: Record<string, unknown> | null;
    started_at_utc: string;
    completed_at_utc: string;
    total_wall_seconds: number;
    outcome_summary: string;
    stages: V22HybridStageItem[];
    agent_summaries: V22HybridAgentSummary[];
    sections_31: Record<string, unknown>;
    pass_criteria_15?: Record<string, boolean>;
    all_15_pass_criteria_met?: boolean;
    research_only_notice: string;
}

export interface V212ResearchSessionReport {
    schema_version: string;
    session_id: string;
    objective: string;
    status: string;
    outcome_summary: string;
    provider_requested: string;
    provider_actual: string;
    provider_disclosure: string;
    preset: string;
    target_duration_minutes: number;
    started_at_utc: string | null;
    ended_at_utc: string | null;
    datasets_used: Record<
        string,
        {
            filename?: string;
            timeframe?: string;
            pre_exposure_bars?: number;
            period_start_utc?: string;
            period_end_utc?: string;
            sha256?: string;
        }
    >;
    exclusive_holdout_cutoff_utc: string;
    holdout_rows_accessed: number;
    qualification_thresholds: Record<string, unknown>;
    multiple_testing: {
        cumulative_n_trials: number;
        xauusd_n_trials?: number;
        cross_trial_sharpe_std: number | null;
        session_tested_candidates: number;
        duplicate_evaluation_rows_collapsed?: number;
        repeated_regression_checks_excluded?: number;
        campaign_breakdown?: Array<{
            campaign: string;
            raw_evaluation_rows: number;
            unique_configurations: number;
            duplicate_rows_collapsed: number;
            symbols: string[];
        }>;
        accounting_note?: string;
    };
    counts: {
        planned_evaluations: number;
        completed_evaluations: number;
        completed_backtests: number;
        qualified_candidates: number;
        rejected_candidates: number;
        inconclusive_candidates: number;
        memory_admitted: number;
        memory_rejected: number;
        duplicates_prevented?: number;
        memory_guided_hypotheses?: number;
    };
    previous_findings_utilized?: {
        eligible_memory_records_analyzed: number;
        promising_patterns_count?: number;
        drawdown_problems_count?: number;
        cost_sensitivity_issues_count?: number;
        statistical_weaknesses_count?: number;
        rejected_patterns_count?: number;
        memory_ids_referenced?: string[];
        findings?: Array<{
            memory_entry_id: string;
            strategy_name: string;
            timeframe: string;
            classification: string;
            val_net_usd?: number | null;
            val_1_5x_net_usd?: number | null;
            val_max_dd_pct?: number | null;
            val_trades?: number | null;
            failed_gates?: string[];
            summary: string;
        }>;
        avoided_patterns?: Array<{
            strategy_name: string;
            timeframe: string;
            reason: string;
            memory_entry_ids?: string[];
        }>;
    };
    newly_generated_hypotheses?: Array<{
        candidate_id: string;
        blueprint_id: string;
        strategy_name: string;
        timeframe: string;
        hypothesis_origin: string;
        target_weakness: string;
        rationale: string;
        parent_memory_ids: string[];
        params: Record<string, unknown>;
        risk_config: Record<string, unknown>;
    }>;
    duplicates_prevented?: {
        count: number;
        prevented: Array<{
            blueprint_id: string;
            strategy_name: string;
            timeframe: string;
            canonical_fingerprint: string;
            reason: string;
        }>;
    };
    production_strategy_gate: string;
    auto_promotion_permitted: boolean;
    candidates: V212ResearchCandidateReport[];
    lessons_learned?: string[];
    evidence_supported_findings: string[];
    proposed_next_research_direction: string;
    memory_governance_outcomes: Array<{
        candidate_id: string;
        strategy_name: string;
        timeframe: string;
        decision: string;
        memory_entry_id?: string;
        category?: string;
        epistemic_label?: string;
        parent_memory_ids?: string[];
        reasons?: string[];
    }>;
    generated_at_utc: string;
}

export interface V21TraderWorkspacePayload {
    primary_instrument: string;
    experiment_7_removed_from_active_roadmap: boolean;
    historical_eurusd_archives_preserved: boolean;
    plain_status: {
        operating_mode: V21PlainStatus;
        system_badge: V21PlainStatus;
        strategy_eligibility: V21PlainStatus;
        active_warnings: V21PlainStatus[];
    };
    controls: {
        schema_version: string;
        emergency_stop_active: boolean;
        power_ai: {
            powered_on: boolean;
            state: string;
            operating_mode: string;
            started_at_utc: string | null;
            stopped_at_utc: string | null;
            engine_a_alive: boolean;
            engine_b_alive: boolean;
            open_positions_count: number;
            persistent_dashboard_protected: boolean;
            open_position_disclosure: string | null;
            plain_status: V21PlainStatus;
        };
        data_gathering: {
            state: 'OFF' | 'STARTING' | 'COLLECTING' | 'WAITING_FOR_MARKET' | 'PAUSED' | 'DATA_QUALITY_ISSUE' | 'DISCONNECTED';
            instrument: string;
            mode: string;
            dataset_acquisition_authorized: boolean;
            quarantined_observations_locked: number;
            sealed_holdout_locked: boolean;
            holdout_cutoff_utc: string;
            started_at_utc: string | null;
            paused_at_utc: string | null;
            last_sync_utc: string | null;
            reason: string | null;
            plain_status: V21PlainStatus;
        };
        ai_research: {
            state: string;
            session_id: string | null;
            objective: string | null;
            preset: string;
            target_duration_minutes: number;
            target_duration_seconds: number;
            elapsed_seconds: number;
            remaining_seconds: number | null;
            provider: string;
            model?: string | null;
            research_mode?: 'local_deterministic' | 'nvidia_hybrid' | string;
            grant_id?: string | null;
            stages?: V22HybridStageItem[];
            agent_summaries?: V22HybridAgentSummary[];
            requests_consumed?: number;
            max_requests?: number;
            confirmed_tokens?: number;
            unresolved_tokens?: number;
            max_tokens?: number;
            current_strategy_family?: string | null;
            failure_classification?: string | null;
            hybrid_readiness?: V22HybridReadinessCatalog | null;
            historical_period: string;
            strategy_scope: string;
            permitted_evidence: string;
            started_at_utc: string | null;
            paused_at_utc: string | null;
            deadline_utc: string | null;
            ended_at_utc?: string | null;
            current_stage?: string | null;
            current_strategy?: string | null;
            current_candidate_id?: string | null;
            completed_evaluations: number;
            planned_evaluations: number;
            completed_backtests?: number;
            qualified_count?: number;
            rejected_count?: number;
            inconclusive_count?: number;
            worker_pid?: number | null;
            worker_alive?: boolean;
            worker_heartbeat_utc?: string | null;
            worker_error?: string | null;
            latest_activity?: string | null;
            latest_discovery: string | null;
            current_blocker: string | null;
            report_available?: boolean;
            report_path?: string | null;
            memory_admissions_count?: number;
            memory_rejections_count?: number;
            outcome_summary?: string | null;
            scientific_thresholds_preserved: boolean;
            presets: Record<string, number>;
            history: Array<{
                session_id: string | null;
                objective: string | null;
                preset: string;
                target_duration_minutes: number;
                provider: string;
                status: string;
                completed_evaluations: number;
                planned_evaluations?: number;
                completed_backtests?: number;
                qualified_count?: number;
                rejected_count?: number;
                inconclusive_count?: number;
                report_available?: boolean;
                outcome_summary?: string | null;
                ended_at_utc: string;
            }>;
            plain_status: V21PlainStatus;
        };
        auto_trading: {
            available: boolean;
            active: boolean;
            status_label: string;
            headline: string;
            primary_reason: string;
            qualified_strategy: string | null;
            account_verified: boolean;
            account_trade_mode: string;
            allocated_capital_usd: number;
            risk_limit_pct: number;
            session_duration_max_seconds: number;
            max_entries_default: number;
            active_grants_count: number;
            execution_permission_state: string;
            pending_requirements: string[];
            browser_toggle_bypass_impossible: boolean;
            requires_explicit_session_review: boolean;
        };
    };
    account_management: {
        schema_version: string;
        password_storage_prohibited: boolean;
        real_account_execution_prohibited: boolean;
        cent_account_execution_supported: boolean;
        current_account_fingerprint_short: string | null;
        verification_state: string;
        allocated_strategy_budget_usd: number;
        risk_per_trade_pct: number;
        fresh_broker_verification_required: boolean;
        fresh_clock_policy_verification_required: boolean;
        fresh_risk_allocation_review_required: boolean;
        fresh_authorization_required: boolean;
        small_balance_feasibility: V21SmallBalanceFeasibility;
        balance_tier_examples: Array<V21SmallBalanceFeasibility & { balance_usd: number }>;
        previous_accounts: Array<{
            account_fingerprint_short: string;
            masked_login: string;
            broker_server: string;
            trade_mode: string;
            currency: string;
            last_balance: number | null;
            allocated_strategy_budget_usd: number | null;
            verification_state: string;
            first_seen_utc: string | null;
            last_seen_utc: string | null;
            is_current: boolean;
        }>;
        recent_switches: Array<Record<string, unknown>>;
        journal_separation: {
            active_account_fingerprint_short: string | null;
            active_account_count: number;
            active_account_realized_pnl_usd: number;
            other_accounts_count: number;
            other_accounts_realized_pnl_usd: number;
            unattributed_legacy_count: number;
            unattributed_legacy_realized_pnl_usd: number;
            unattributed_legacy_note: string;
        };
        data_separation_policy: {
            global_research_knowledge: string[];
            account_specific_evidence: string[];
            account_specific_configuration: string[];
        };
        how_to_switch_accounts_steps: string[];
    };
    experiment_roadmap: Array<{
        experiment: number;
        name: string;
        objective: string;
        instrument: string;
        status: 'COMPLETED' | 'NOT_READY' | 'PENDING' | 'IN_PROGRESS';
        summary: string;
    }>;
    genesis_iii_reconciliation: {
        non_destructive: boolean;
        cumulative_trial_denominator_binding: number;
        cumulative_trial_denominator_inclusive: number;
        live_reconciled_n_trials?: number;
        live_reconciled_xauusd_n_trials?: number;
        live_duplicate_evaluation_rows_collapsed?: number;
        live_campaign_breakdown?: Array<{
            campaign: string;
            raw_evaluation_rows: number;
            unique_configurations: number;
            duplicate_rows_collapsed: number;
            symbols: string[];
        }>;
        op08_t04_dual_finding: {
            trial_id: string;
            statistical_classification: string;
            validation_trades: number;
            required_validation_trades: number;
            drawdown_halt_reached: boolean;
            validation_max_drawdown_pct: number;
            drawdown_halt_threshold_pct: number;
            note: string;
        };
        op08_t01_stress_period_comparison: {
            trial_id: string;
            instrument: string;
            timeframe: string;
            common_window_bars: number;
            common_window_end_utc: string;
            rows: Array<{
                multiplier: string;
                full_policy_bars: number;
                full_policy_net_usd: number;
                common_window_net_usd: number;
                full_policy_dd_pct: number;
                common_window_dd_pct: number;
            }>;
        };
        confirmation_duration_estimate_scope: {
            estimated_days: number;
            applies_strictly_to: string;
            applies_to_xauusd: boolean;
        };
        soak_vs_clock_separation: {
            soak_gate_id: string;
            soak_status: string;
            clock_gate_id: string;
            clock_status: string;
        };
        ipc_verification_separation: {
            archived_live_proof: string;
            current_boot_id_handshake_verified: boolean;
        };
        historical_unresolved_nvidia_tokens_preserved: number;
        live_five_agent_verification_complete: boolean;
        offline_contract_tests_distinct_from_live_nvidia: boolean;
        live_mt5_sampling_distinct_from_isolated_engine_a: boolean;
    };
}

export interface V19Position {
    position_ticket: number;
    position_identifier?: number | null;
    deal_position_id?: number | null;
    order_ticket?: number | null;
    deal_ticket?: number | null;
    intent_id: string;
    session_id: string;
    signal_id: string;
    symbol: string;
    side: 'BUY' | 'SELL';
    magic_number: number;
    strategy_version: string;
    ownership: string;
    management_status: string;
    original_volume: number;
    original_entry_price: number;
    original_stop_loss: number;
    original_take_profit?: number | null;
    planned_cash_risk: number;
    current_volume: number;
    current_stop_loss: number;
    current_take_profit: number;
    current_price: number;
    floating_pnl: number;
    opened_at_utc: string;
    closed_at_utc?: string | null;
    exit_outcome?: string | null;
    manual_intervention_detected: boolean;
}

export interface V19Intervention {
    event_id: string;
    occurred_at_utc: string;
    position_ticket: number;
    symbol: string;
    intervention_type: string;
    moved_to_breakeven: boolean;
    protective_stop_removed: boolean;
    exposure_increased: boolean;
    original_ai_intention?: Record<string, unknown>;
    actual_human_action?: Record<string, unknown>;
    resulting_broker_state?: Record<string, unknown>;
    operator_alert: string;
    consumed_signal_id?: string | null;
}

export interface V19JournalEntry {
    journal_id: string;
    session_id: string;
    intent_id: string;
    symbol: string;
    record_class: string;
    status: string;
    revision: number;
    memory_eligible: boolean;
    memory_ineligibility_reasons: string[];
    before_entry: {
        strategy_version: string;
        intended_direction: string;
        planned_entry?: number;
        planned_entry_price?: number;
        stop_loss?: number;
        planned_stop_loss?: number;
        take_profit?: number | null;
        planned_take_profit?: number | null;
        intended_volume?: number;
        planned_volume?: number;
        planned_risk_cash?: number;
        planned_cash_risk?: number;
        entry_rationale?: string;
        rationale_summary?: string;
    };
    after_exit?: {
        actual_closing_price?: number;
        exit_price?: number;
        exit_reason: string;
        gross_realized_pnl?: number;
        realized_pnl?: number;
        net_realized_pnl?: number;
        net_pnl_after_costs?: number;
        commission_cash?: number;
        commission?: number;
        broker_fee_cash?: number | null;
        swap_financing_cash?: number;
        swap?: number;
        manual_intervention_status?: boolean;
        manually_modified?: boolean;
        infrastructure_test_trade?: boolean;
        holding_duration_seconds?: number;
        failure_category?: string | null;
    } | null;
}

export interface V19PerfBucket {
    trade_count: number;
    realized_pnl: number | null;
    win_rate_pct: number | null;
    profit_factor: number | null;
    average_win: number | null;
    average_loss: number | null;
    expectancy: number | null;
    total_costs: number | null;
    manual_intervention_count?: number;
    manual_interventions?: number;
}

export interface V19StatusPayload {
    ok: boolean;
    version: string;
    generated_at_utc?: string;
    operating_mode: string;
    status_badge: string;
    real_money_execution_prohibited: boolean;
    demo_execution_currently_active: boolean;
    error?: string;
    account: {
        connected: boolean;
        source?: string;
        trade_mode: string;
        masked_login: string | null;
        broker_server: string | null;
        margin_mode: string | null;
        currency: string;
        balance: number | null;
        equity: number | null;
        floating_pnl: number | null;
        margin_used: number | null;
        free_margin: number | null;
        margin_level: number | null;
        leverage: number | null;
        trade_allowed: boolean;
        expert_trade_allowed: boolean;
        heartbeat_utc: string | null;
        allocation: {
            currency: string;
            broker_account_equity: number;
            allocated_strategy_budget: number;
            effective_risk_capital: number;
            risk_per_trade_pct: number;
            aggregate_risk_cap_pct: number;
            planned_cash_risk_per_trade: number;
            current_total_open_risk: number;
            remaining_permitted_exposure: number;
            capped_by_allocation: boolean;
        };
    };
    mql5_bridge: {
        ea_name: string;
        protocol_version: string;
        ea_reported_protocol_version?: string | null;
        ea_version?: string | null;
        bridge_protocol_compatible?: boolean;
        bridge_secret_loaded?: boolean;
        ipc_handshake_verified?: boolean;
        ipc_handshake_consecutive_verified?: number;
        ipc_last_error_code?: number;
        ipc_last_successful_handshake_utc?: string | null;
        bridge_root_configured?: boolean;
        source_present: boolean;
        compiled_ex5_present: boolean;
        compiled_ex5_bytes: number;
        dll_imports_required: boolean;
        ipc_transport: string;
        heartbeat_present: boolean;
        heartbeat_fresh: boolean;
        heartbeat_seq?: number | null;
        ea_boot_id?: string | null;
        ea_chart_id?: number | null;
        single_instance_locked?: boolean;
        storage_fail_closed?: boolean;
        quote_time_msc?: number | null;
        quote_time_utc?: string | null;
        pending_orders_count?: number;
        recent_deals_count?: number;
        uncertain_quarantine_active?: boolean;
        heartbeat_error?: string | null;
    };
    clock_integrity: {
        evaluated_at_utc?: string;
        gate_passed: boolean;
        native_demo_execution_permitted_by_clock_gate: boolean;
        checks: Record<string, boolean>;
        checks_detailed?: ClockCheckDetail[];
        blockers: string[];
        quarantined_samples_count: number;
        observed_lead_seconds: number | null;
        arbitrary_offset_subtraction_prohibited: boolean;
        live_ea_feed?: {
            connected: boolean;
            heartbeat_fresh: boolean;
            heartbeat_age_seconds: number | null;
            live_spread_points: number | null;
            raw_broker_quote_time_msc: number | null;
            raw_broker_quote_time_iso: string | null;
            normalized_utc_active: boolean;
        };
        legacy_observation_quarantine?: {
            legacy_market_json_connected: boolean;
            legacy_market_json_status: string;
            quarantined_samples_total: number;
            observed_median_lead_seconds: number | null;
            quarantined_frames_present: boolean;
        };
        latest_broker_clock_probe?: {
            probed_at_utc?: string;
            broker_server?: string;
            sample_count?: number;
            delta_median_seconds?: number;
            delta_dispersion_seconds?: number;
            residual_vs_nearest_hour_seconds?: number;
            matches_documented_winter_offset?: boolean;
            auto_offset_applied?: boolean;
        } | null;
    };
    observation_preservation: {
        observation_sessions: number;
        quarantined_samples_total: number;
        observed_median_lead_seconds: number | null;
    };
    market_intelligence: {
        symbol: string;
        verified_mtf: {
            multi_timeframe_alignment: string;
            available_timeframes: string[];
            missing_timeframes: string[];
            timeframes: Record<string, Record<string, unknown>>;
            external_news_data: string;
        };
        quarantined_mtf_present: boolean;
        last_quote: {
            bid?: number;
            ask?: number;
            spread_points?: number;
            quote_time_msc?: number;
            quote_time_utc?: string;
            source?: string;
        } | null;
        frames: Record<string, V19Bar[]>;
        quarantined_frames: Record<string, V19Bar[]>;
        spec: Record<string, unknown> | null;
    };
    risk_defaults: {
        risk_per_position_pct: number;
        aggregate_open_risk_pct: number;
        daily_loss_limit_pct: number;
        weekly_loss_limit_pct: number;
        peak_session_drawdown_limit_pct?: number;
        peak_equity_drawdown_limit_pct?: number;
        consecutive_loss_limit?: number;
        max_consecutive_losses?: number;
        max_concurrent_ai_positions?: number;
        max_open_positions?: number;
        allocated_strategy_budget_usd: number;
        max_spread_price?: number;
        max_spread_points?: number;
    };
    grants: {
        active_count: number;
        total_count: number;
        active: Array<Record<string, unknown>>;
    };
    positions: V19Position[];
    manual_interventions: V19Intervention[];
    new_entries_suspended_reason: string | null;
    trade_journal: {
        entries: V19JournalEntry[];
        separated_performance: Record<string, V19PerfBucket>;
    };
    strategy_lifecycle: Array<{
        strategy_version: string;
        symbol: string;
        stage: string;
        falsified: boolean;
        execution_semantics: string;
        strategy_fingerprint?: string;
        parameter_fingerprint?: string;
    }>;
    strategy_eligibility?: {
        eligibility_status: string;
        total_registered: number;
        eligible_for_demo_count: number;
        shadow_candidate_count: number;
        falsified_count: number;
        eligible_strategy_versions: string[];
        falsified_strategy_versions: string[];
        frozen_active_strategy_version: string | null;
        observation_and_shadow_permitted: boolean;
        autonomous_demo_entry_permitted: boolean;
    };
    v162_status: {
        production_status: string;
        predeclared_tasks: string[];
        grid_size: number;
        cutoff_utc: string;
        external_inference_consumed: number;
        registered_snapshots: Array<{ task: string; treatment: string; memory_count: number; has_outcome: boolean }>;
    };
    v173_proposals: {
        total_manifests: number;
        total_proposed_arms: number;
        production_execution_enabled: boolean;
        all_awaiting_approval: boolean;
        proposals: Array<{
            experiment: string;
            arm_count: number;
            status: string;
            execution_enabled: boolean;
            scope: string;
            hypothesis: string;
        }>;
    };
    dual_engine_health: {
        engine_a: Record<string, unknown>;
        engine_b: Record<string, unknown>;
        storage_root: string;
        disk_free_mb: number;
        disk_total_mb: number;
        active_demo_grants: number;
        open_tracked_positions: number;
        auto_startup_enabled: boolean;
    };
    engine_a_lifecycle?: {
        lifecycle_state: string;
        operating_mode: string;
        passive_recovery?: Record<string, unknown> | null;
        clock_maintenance?: Record<string, unknown> | null;
        recent_incidents?: Array<Record<string, unknown>>;
    };
    engine_b_runtime?: {
        workload_state: string;
        research_phase?: string;
        pause_category?: string;
        paused: boolean;
        pause_reason: string | null;
        active_task_id: string | null;
        last_completed_task_id: string | null;
        isolation_audit?: {
            isolation_tier: string;
            process_env_allowlist_enforced: boolean;
            storage_path_guard_enforced: boolean;
            separate_os_process_architecture: boolean;
            bridge_secret_ntfs_owner_only: boolean | null;
            dedicated_low_privilege_os_account_active: boolean;
            operational_blockers: string[];
        };
        provider_governance?: Record<string, unknown>;
        rejected_memory_admissions_count: number;
        recent_rejected_memory_admissions: Array<Record<string, unknown>>;
        inter_engine_pipeline?: Record<string, unknown>;
        curriculum_summary?: {
            holdout_cutoff_utc: string;
            supported_windows: string[];
            eligible_archive_count: number;
        };
    };
    storage_reliability?: {
        atomic_replace_max_attempts: number;
        atomic_replace_max_sleep_budget_ms: number;
        atomic_replace_retries_total: number;
        atomic_replace_retry_recoveries_total: number;
        atomic_replace_retry_exhausted_total: number;
        atomic_replace_max_retry_delay_ms: number;
        checkpoint_write_failures_total: number;
        checkpoint_read_failures_total: number;
        last_successful_checkpoint_utc: string | null;
        fail_closed_triggered: boolean;
        engine_a_checkpoint?: {
            available: boolean;
            status: string;
            degraded: boolean;
            age_seconds: number | null;
            last_known_good_utc: string | null;
            last_known_good_age_seconds: number | null;
            attempts: number;
            retries_used: number;
            error_category: string | null;
        };
        engine_b_checkpoint?: {
            available: boolean;
            status: string;
            degraded: boolean;
            age_seconds: number | null;
            last_known_good_utc: string | null;
            last_known_good_age_seconds: number | null;
            attempts: number;
            retries_used: number;
            error_category: string | null;
        };
        recent_events?: Array<Record<string, unknown>>;
    };
    resource_guard?: {
        checked_at_utc: string;
        cpu_logical_cores: number;
        total_ram_mb: number | null;
        available_ram_mb: number | null;
        ram_used_pct: number | null;
        disk_free_mb: number | null;
        pressure_level: 'normal' | 'elevated' | 'critical';
        pause_engine_b_recommended: boolean;
        reject_new_execution: boolean;
        engine_b_pause_reasons: string[];
        execution_rejection_reasons: string[];
        local_pc_sleep_caveat: string;
    };
    cost_calibration?: {
        total_closed_native_demo_fills: number;
        infrastructure_test_fills_count: number;
        strategy_demo_fills_count: number;
        min_sample_required_for_calibration: number;
        sufficient_sample_for_buffer_retirement: boolean;
        conservative_buffers_retained: boolean;
        buffer_retirement_permitted: boolean;
        verified_actual_broker_costs: {
            observed_commission_mean_usd: number | null;
            observed_swap_mean_usd: number | null;
            observed_fee_mean_usd: number | null;
            unknown_cost_trade_count: number;
        };
        observed_execution_friction: {
            observed_spread_cost_mean_usd: number | null;
            observed_entry_slippage_mean_price: number | null;
        };
        calibration_policy_note: string;
    };
    v195_demo_policy?: {
        policy: Record<string, unknown>;
        entries_today_utc: number;
        cooldown_remaining_seconds: number;
        recent_decisions: Array<Record<string, unknown>>;
    };
    release_acceptance_matrix?: Array<{
        capability: string;
        status: string;
        evidence: string;
    }>;
    rc3_research_intelligence?: {
        policy_version: string;
        research_laboratory: {
            engine_b_workload_state: string;
            research_phase: string;
            pause_category: string;
            pause_reason: string | null;
            active_job_category: string | null;
            active_task_id: string | null;
            session_experiment_ceiling: number;
            supported_instruments: string[];
            supported_timeframes: string[];
            diversified_strategy_primitives: string[];
        };
        risk_intelligence: {
            policy_version: string;
            legacy_policy_preserved: string;
            separated_measurements: string[];
            max_risk_per_trade_pct: number;
            max_aggregate_entry_risk_pct: number;
            daily_loss_limit_pct: number;
            weekly_loss_limit_pct: number;
            max_drawdown_halt_pct: number;
            cooldown_policy: {
                consecutive_loss_trigger: number;
                cooldown_duration_seconds: number;
                simulated_time_enforced: boolean;
                calendar_convention: string;
            };
            explicit_rejection_codes: string[];
        };
        ai_research_intelligence: {
            inference_mode_default: string;
            external_inference_active: boolean;
            nvidia_budget_policy: {
                configured_model: string;
                external_inference_enabled_by_default: boolean;
                max_requests_per_cycle: number;
                max_tokens_per_cycle: number;
                max_requests_per_day: number;
                max_tokens_per_day: number;
                max_concurrency: number;
                automatic_retries: number;
            };
            proposal_firewall_active: boolean;
            arbitrary_code_execution_blocked: boolean;
            agent_roles: string[];
        };
        strategy_comparison_and_exposure: {
            qualification_thresholds: Record<string, unknown>;
            cost_stress_modes: string[];
            production_strategy_status: string;
            data_exposure: {
                recorded_access_events: number;
                holdout_access_events: number;
                known_prior_exposures: Array<{
                    dataset_filename: string;
                    symbol: string;
                    timeframe: string;
                    training_status: string;
                    validation_status: string;
                    protected_holdout_status: string;
                }>;
            };
        };
        research_memory_v3: {
            schema_version: string;
            categories: string[];
            loss_attribution_categories: string[];
            production_baseline_preserved: {
                production_memory_records: number;
                correction_overlays: number;
                quarantined_observations: number;
                mutated_by_rc3: boolean;
            };
            proposed_admissions_distinct_from_production: boolean;
            learning_terminology: Record<string, string>;
        };
    };
    rc4_live_ai_activation?: {
        schema_version: string;
        provider: string;
        configured_model: string;
        model_availability_status: string;
        model_availability_note: string;
        external_inference_enabled_by_default: boolean;
        live_external_calls_permitted_without_grant: boolean;
        broker_execution_authority: string;
        dedicated_os_isolation_pending: boolean;
        governance_schemas: {
            request_category_policy: string;
            grant_schema_version: string;
            ledger_schema_version: string;
            budget_policy_version: string;
        };
        grant_v2_status: {
            healthy: boolean;
            active_grant_present: boolean;
            active_grant: Record<string, unknown> | null;
            recent_grants_count: number;
            per_job_ceilings: {
                max_catalog_requests: number;
                max_inference_requests: number;
                max_total_http_requests: number;
                max_tokens: number;
                max_concurrency: number;
                automatic_retries: number;
                grant_ttl_seconds: number;
            };
        };
        budget_ledger_v2: {
            healthy: boolean;
            corrupted: boolean;
            emergency_stop: boolean;
            daily_http_limit: number;
            daily_inference_limit: number;
            daily_token_limit: number;
            catalog_requests_confirmed: number;
            inference_requests_confirmed: number;
            total_http_requests_confirmed: number;
            catalog_requests_reserved: number;
            inference_requests_reserved: number;
            unresolved_catalog_requests: number;
            unresolved_inference_requests: number;
            confirmed_tokens: number;
            reserved_tokens: number;
            unresolved_tokens: number;
            historical_unresolved_requests_total: number;
            current_agent?: string | null;
            historical_unresolved_tokens: number;
            available_daily_http_requests: number;
            available_daily_inference_tokens: number;
        };
        reviewed_memory_summary: {
            production_memory_records: number;
            production_correction_overlays: number;
            quarantined_observations: number;
            production_memory_mutated_by_rc4: boolean;
            operation_06_proposals_total: number;
            operation_06_review_breakdown: Record<string, number>;
            causal_retrieval_enabled: boolean;
            preserves_conflicting_evidence: boolean;
        };
        operation_06_status: {
            operation_id: string;
            status: string;
            primary_trials: number;
            execution_aware_stress_trials: number;
            scored_replay_invocations: number;
            determinism_verification_invocations: number;
            total_replay_invocations: number;
            validation_candidates: number;
            op06_t23_cost_stress_mode: string;
            reporting_reconciled_append_only: boolean;
        };
        operation_07_status: {
            source: string;
            timestamp: string | null;
            primary_completed?: number;
            stress_completed?: number;
            replays?: number;
            trades?: number;
            rejected?: number;
            inconclusive?: number;
            qualified?: number;
            proposals?: number;
            catalog_verified?: boolean;
            validated_responses?: number;
            inference?: string;
            latency_ms?: number;
            error?: string;
            current_agent?: string | null;
            grant_closed?: boolean;
            unresolved_tokens?: number;
            t12_untouched?: boolean;
            original_stress_gap?: boolean;
            transport?: string;
            timeout_profile?: string;
            operation_id: string;
            status: string;
            authorized_for_execution: boolean;
            planned_hypotheses: number;
            planned_primary_trials: number;
            planned_execution_aware_stress_trials: number;
            planned_total_trials: number;
            planned_sessions: number;
            planned_max_duration_minutes: number;
            proposed_inference_grant: {
                grant_schema_version: string;
                max_catalog_requests: number;
                max_inference_requests: number;
                max_total_http_requests: number;
                max_tokens: number;
                automatic_retries: number;
                grant_ttl_seconds: number;
                activated: boolean;
            };
            protected_holdout_access: string;
        };
        operation_07a_status?: {
            present: boolean;
            archive_id?: string;
            status?: string;
            live_inference?: string;
            response_integrity?: string;
            usage_status?: string;
            authorization_status?: string;
            failure_classification?: string | null;
            http_requests?: number;
            inference_requests?: number;
            http_status?: number | null;
            latency_ms?: number | null;
            confirmed_tokens?: number | null;
            grant_status?: string | null;
            generated_at_utc?: string | null;
        };
        operation_genesis_status?: {
            present: boolean;
            archive_id?: string;
            overall_status: string;
            current_phase: string | null;
            completed_phases: string[];
            remaining_phases: string[];
            elapsed_seconds?: number;
            remaining_budget_seconds?: number;
            http_requests_used: number;
            http_requests_ceiling: number;
            tokens_confirmed: number;
            tokens_ceiling: number;
            current_blocker?: string | null;
            op07a_followup?: Record<string, unknown>;
            op07b?: Record<string, unknown>;
            op08?: Record<string, unknown>;
            independent_confirmation?: Record<string, unknown>;
            experiment3_readiness?: Record<string, unknown>;
        };
        operation_genesis_ii_status?: {
            present: boolean;
            archive_id?: string;
            overall_status: string;
            current_phase: string | null;
            last_checkpoint_utc?: string | null;
            completed_phases: string[];
            blocked_phases: string[];
            remaining_phases: string[];
            elapsed_seconds?: number;
            remaining_budget_seconds?: number;
            catalog_requests_used: number;
            inference_requests_used: number;
            http_requests_used: number;
            http_requests_ceiling: number;
            tokens_confirmed: number;
            tokens_ceiling: number;
            current_blocker?: string | null;
            agent_token_accounting?: Array<{
                agent_role: string;
                role_ceiling: number;
                estimated_input_tokens: number;
                input_reservation_upper_bound: number;
                required_min_completion_headroom: number;
                effective_provider_output_cap: number;
                confirmed_provider_input_tokens: number | null;
                confirmed_provider_output_tokens: number | null;
                confirmed_aggregate_tokens: number | null;
                finish_reason: string | null;
                validation_state: string | null;
                latency_ms?: number | null;
            }>;
            op07b_attempt2?: Record<string, unknown>;
            op08?: Record<string, unknown>;
            independent_confirmation?: Record<string, unknown>;
            windows_isolation?: Record<string, unknown>;
            experiment3_readiness?: Record<string, unknown>;
        };
        operation_genesis_iii_status?: {
            present: boolean;
            archive_id?: string;
            release?: string;
            overall_status: string;
            external_authorization_status: string;
            streaming_support_status: string;
            live_nvidia_active: boolean;
            execution_authority: string;
            nvidia_reliability?: {
                provider: string;
                model: string;
                genesis_iii_http_requests: number;
                genesis_iii_confirmed_tokens: number;
                historical_unresolved_tokens_preserved: number;
                historical_unresolved_requests: number;
                streaming_diagnostic_status: string;
                five_agent_live_status: string;
                offline_fault_injection_tests_passed: number;
                first_content_timeout_policy_s: number;
                read_idle_timeout_policy_s: number;
                absolute_diagnostic_deadline_s: number;
                automatic_retries: number;
            };
            agent_runtime_matrix?: Array<{
                role: string;
                provider: string;
                model: string;
                execution_mode: 'LOCAL_DETERMINISTIC' | 'MOCK' | 'LIVE_NVIDIA' | 'UNAVAILABLE' | 'DEGRADED';
                streaming_status: string;
                validation_status: string;
                handoff_status: string;
                failure_reason: string | null;
            }>;
            operation_08?: {
                status: string;
                overall_qualification?: string;
                primary_trials?: number;
                stress_trials?: number;
                replay_invocations?: number;
                max_replay_invocations?: number;
                cumulative_trial_denominator?: number;
                classification_counts?: Record<string, number>;
                op06_t23_stress_gap_resolved?: boolean;
                op07_t11_matched_completed?: boolean;
                op07_t11_sample_status?: string | null;
                wall_seconds?: number | null;
            };
            strategy_qualification_matrix?: Array<{
                trial_id: string;
                strategy_name: string;
                instrument: string;
                timeframe: string;
                direction: string;
                entry_mode: string;
                train_trades: number;
                val_trades: number;
                val_net_usd: number | null;
                val_expectancy_usd: number | null;
                val_max_dd_pct: number | null;
                excess_vs_scaled_long: number | null;
                stress_1_5x_net_usd: number | null;
                holm_adj_p: number | null;
                dsr_probability: number | null;
                statistical_qualification: string;
                independent_confirmation: string;
                shadow_parity: string;
                final_eligibility: string;
                failed_gates: string[];
            }>;
            independent_confirmation?: {
                primary_classification: string;
                data_classification: string;
                sealed_holdout_rows_accessed: number;
            };
            research_shadow_parity?: {
                offline_fixture_parity: string;
                candidate_forward_shadow_parity: string;
            };
            windows_os_isolation?: {
                status: string;
                admin_changes_applied: boolean;
            };
            operational_soak?: {
                status: string;
                mode?: string | null;
                duration_minutes?: number | null;
                broker_orders_submitted: number;
            };
            experiment3_readiness?: {
                overall_status: string;
                execution_authority: string;
                gates_passed_of_17_operational: number;
                gates_total_operational: number;
                e3_18_operator_authorization: string;
            };
            experiment3_18_gates?: Array<{
                gate_id: string;
                requirement: string;
                status: 'PASS' | 'FAIL' | 'BLOCKED' | 'PENDING_OPERATOR' | 'NOT_TESTED' | 'EXPIRED';
                evidence_freshness?: string | null;
                failure_reason?: string | null;
                required_corrective_action?: string | null;
            }>;
            baseline_verified?: boolean;
        };
        signal_and_financing_enhancements: {
            signal_entry_modes: string[];
            default_signal_entry_mode: string;
            financing_policy_modes: string[];
            default_financing_policy_mode: string;
        };
    };
    phase18_readiness: {
        ready_for_controlled_smoke_test_request: boolean;
        pre_grant_gates_passed_count?: number;
        pre_grant_gates_total?: number;
        passed_count?: number;
        total_gates?: number;
        status_badge: string;
        checks: Record<string, boolean>;
        gates_detailed?: ActivationGateDetail[];
        blockers: string[];
        live_demo_order_submitted: boolean;
        authorization_required: boolean;
    };
    v21_trader_workspace?: V21TraderWorkspacePayload;
    db_sessions?: Array<Record<string, unknown>>;
}

export interface DashboardProps {
    overview: OverviewProps;
    datasets: DatasetItem[];
    marketLibrary: MarketLibraryState;
    agents: AgentItem[];
    strategies: StrategyItem[];
    experiments: ExperimentItem[];
    backtestRuns: RunSummary[];
    researchMemory: MemoryEntry[];
    auditEvents: AuditEventItem[];
    systemHealth: SystemHealth;
    labState: LabAndWorkerState;
    adaptiveOverview?: AdaptiveResearchOverviewState | null;
}

export function formatUtcDate(iso: string | null | undefined): string {
    if (!iso) return '—';
    return iso.replace('T', ' ').slice(0, 19) + ' UTC';
}

export function formatMoney(val: string | number | null | undefined, signed = false): string {
    if (val === null || val === undefined || val === '') return 'N/A';
    const num = Number(val);
    if (!Number.isFinite(num)) return 'N/A';
    const sign = signed && num > 0 ? '+' : num < 0 ? '-' : '';
    return `${sign}$${Math.abs(num).toLocaleString('en-US', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    })}`;
}

export function formatPercent(val: string | number | null | undefined, digits = 2): string {
    if (val === null || val === undefined || val === '') return 'N/A';
    const num = Number(val);
    if (!Number.isFinite(num)) return 'N/A';
    return `${num.toFixed(digits)}%`;
}

/**
 * Controlled, visibility-aware, non-overlapping V1.9 live status poller.
 * - Cancels in-flight requests cleanly via AbortController on unmount or refresh.
 * - Reduces polling frequency when browser tab is hidden (4s active -> 20s hidden)
 *   without affecting headless Engine A or Engine B backend processes.
 */
export function useV19LiveStatus(pollMs = 6000) {
    const [status, setStatus] = useState<V19StatusPayload | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [lastFetchedUtc, setLastFetchedUtc] = useState<string | null>(null);
    const [latencyMs, setLatencyMs] = useState<number | null>(null);
    const inFlightRef = useRef(false);
    const abortRef = useRef<AbortController | null>(null);

    const refresh = useCallback(async (forceFresh = false) => {
        if (inFlightRef.current && !forceFresh) return;
        inFlightRef.current = true;
        abortRef.current?.abort();
        const ctrl = new AbortController();
        abortRef.current = ctrl;
        const t0 = performance.now();
        try {
            const url = forceFresh ? '/api/v18/status?fresh=1' : '/api/v18/status';
            const res = await fetch(url, {
                headers: { Accept: 'application/json' },
                cache: 'no-store',
                signal: ctrl.signal,
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const body = (await res.json()) as V19StatusPayload;
            if (body && body.ok !== false && body.account && body.clock_integrity) {
                setStatus(body);
                setError(null);
            } else {
                setError(body?.error ?? 'Laboratory status snapshot temporarily unavailable.');
            }
            setLastFetchedUtc(new Date().toISOString());
            setLatencyMs(Math.round(performance.now() - t0));
        } catch (err) {
            if ((err as Error).name !== 'AbortError') {
                setError(err instanceof Error ? err.message : 'Unable to reach localhost laboratory API.');
            }
        } finally {
            inFlightRef.current = false;
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        void refresh(false);
        let timerId: number | null = null;

        const schedule = () => {
            if (timerId !== null) window.clearTimeout(timerId);
            if (document.hidden) return; // Zero idle polling when browser tab is hidden
            timerId = window.setTimeout(async () => {
                if (!document.hidden) {
                    await refresh(false);
                }
                schedule();
            }, pollMs);
        };

        schedule();
        const onVis = () => {
            if (!document.hidden) {
                void refresh(false);
                schedule();
            } else if (timerId !== null) {
                window.clearTimeout(timerId);
                timerId = null;
            }
        };
        document.addEventListener('visibilitychange', onVis);

        return () => {
            if (timerId !== null) window.clearTimeout(timerId);
            document.removeEventListener('visibilitychange', onVis);
            abortRef.current?.abort();
        };
    }, [refresh, pollMs]);

    return { status, loading, error, refresh, lastFetchedUtc, latencyMs };
}
