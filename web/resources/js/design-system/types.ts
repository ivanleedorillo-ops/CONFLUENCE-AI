import { useCallback, useEffect, useRef, useState } from 'react';
import type { AdaptiveResearchOverviewState } from '../Components/AdaptiveResearchCenter';
import type { LabAndWorkerState } from '../Components/ExperimentationLab';
import type { MarketLibraryState } from '../Components/MarketLibraryPanel';

export type WorkspaceKey =
    | 'overview'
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
    | 'audit'
    | 'settings';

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
        planned_entry_price: number;
        planned_stop_loss: number;
        planned_take_profit?: number | null;
        planned_volume: number;
        planned_cash_risk: number;
        rationale_summary: string;
    };
    after_exit?: {
        exit_price: number;
        exit_reason: string;
        realized_pnl: number;
        net_pnl_after_costs: number;
        commission: number;
        swap: number;
        manually_modified: boolean;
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
    manual_interventions: number;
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
        peak_equity_drawdown_limit_pct: number;
        max_consecutive_losses: number;
        max_open_positions: number;
        allocated_strategy_budget_usd: number;
        max_spread_points: number;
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
        strategy_fingerprint: string;
    }>;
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
    phase18_readiness: {
        ready_for_controlled_smoke_test_request: boolean;
        passed_count?: number;
        total_gates?: number;
        status_badge: string;
        checks: Record<string, boolean>;
        gates_detailed?: ActivationGateDetail[];
        blockers: string[];
        live_demo_order_submitted: boolean;
        authorization_required: boolean;
    };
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
export function useV19LiveStatus(pollMs = 4500) {
    const [status, setStatus] = useState<V19StatusPayload | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [lastFetchedUtc, setLastFetchedUtc] = useState<string | null>(null);
    const [latencyMs, setLatencyMs] = useState<number | null>(null);
    const inFlightRef = useRef(false);
    const abortRef = useRef<AbortController | null>(null);

    const refresh = useCallback(async () => {
        if (inFlightRef.current) return;
        inFlightRef.current = true;
        abortRef.current?.abort();
        const ctrl = new AbortController();
        abortRef.current = ctrl;
        const t0 = performance.now();
        try {
            const res = await fetch('/api/v18/status', {
                headers: { Accept: 'application/json' },
                cache: 'no-store',
                signal: ctrl.signal,
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const body = (await res.json()) as V19StatusPayload;
            setStatus(body);
            setError(null);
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
        void refresh();
        let timerId: number | null = null;

        const schedule = () => {
            if (timerId !== null) window.clearTimeout(timerId);
            const interval = document.hidden ? Math.max(pollMs * 4, 20000) : pollMs;
            timerId = window.setTimeout(async () => {
                await refresh();
                schedule();
            }, interval);
        };

        schedule();
        const onVis = () => {
            if (!document.hidden) void refresh();
            schedule();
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
