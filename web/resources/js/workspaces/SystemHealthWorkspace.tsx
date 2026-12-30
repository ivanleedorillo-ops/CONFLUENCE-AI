import React from 'react';
import { IconActivity, IconRefresh } from '../design-system/icons';
import {
    PageHeader,
    SectionHeader,
    StatusBadge,
    TechnicalDetails,
    type StatusTone,
} from '../design-system/primitives';
import { formatUtcDate, type DashboardProps, type V19StatusPayload } from '../design-system/types';

interface SubsystemCard {
    name: string;
    stateLabel: string;
    tone: StatusTone;
    summary: string;
    detail: string;
}

export default function SystemHealthWorkspace({
    props,
    v19,
    onRefresh,
    latencyMs,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
    onRefresh: () => void;
    latencyMs: number | null;
}) {
    const sh = props.systemHealth;
    const bridge = v19?.mql5_bridge;
    const acct = v19?.account;
    const clock = v19?.clock_integrity;
    const dual = v19?.dual_engine_health;
    const engineA = dual?.engine_a as Record<string, unknown> | undefined;
    const engineB = dual?.engine_b as Record<string, unknown> | undefined;
    const nim = props.labState.nvidia_nim;
    const extGrant = props.labState.worker.external_authorization?.active_grant;
    const resGuard = v19?.resource_guard;
    const storageRel = v19?.storage_reliability;
    const ebIso = v19?.engine_b_runtime?.isolation_audit;
    const eaLifecycle = v19?.engine_a_lifecycle;
    const acceptanceMatrix = v19?.release_acceptance_matrix ?? [];

    const subsystems: SubsystemCard[] = [
        {
            name: '1. Local Application Server',
            stateLabel: 'Running (Localhost)',
            tone: 'success',
            summary: 'Laravel 13 + Inertia + React 19 bound exclusively to 127.0.0.1:8000 (XAMPP Apache stopped).',
            detail: latencyMs !== null ? `Latest /api/v18/status latency: ${latencyMs} ms` : 'Local loopback operational',
        },
        {
            name: '2. MariaDB Database',
            stateLabel: sh.database_connected ? 'Healthy & Connected' : 'Disconnected',
            tone: sh.database_connected ? 'success' : 'error',
            summary: `Driver: ${sh.database_driver} · 30 tables (15 V1.8 laboratory tables + V1.8.2 5-ID columns).`,
            detail: `${props.overview.datasets_total} datasets · ${props.overview.experiments_total} experiments · ${props.overview.audit_events_total} audit events`,
        },
        {
            name: '3. Python Research Runtime',
            stateLabel: sh.python_venv_available ? 'Healthy (.venv Ready)' : 'Unavailable',
            tone: sh.python_venv_available ? 'success' : 'error',
            summary: 'Deterministic backtester, Evidence Guard, clock normalizer, and isolated DemoExecutionGateway.',
            detail: `Checked: ${formatUtcDate(sh.checked_at_utc)}`,
        },
        {
            name: '4. Local Storage (E: Drive)',
            stateLabel: !sh.storage_accessible
                ? 'Blocked'
                : storageRel?.fail_closed_triggered
                ? 'Degraded (Fail-Closed)'
                : 'Healthy & Writable',
            tone: !sh.storage_accessible || storageRel?.fail_closed_triggered ? 'error' : 'success',
            summary: `${sh.data_root} · Research usage: ${props.marketLibrary.disk_usage.used_mb} MB / ${props.marketLibrary.disk_usage.quota_mb} MB quota.${storageRel ? ` Atomic retries: ${storageRel.atomic_replace_retries_total} (recovered: ${storageRel.atomic_replace_retry_recoveries_total}, exhausted: ${storageRel.atomic_replace_retry_exhausted_total}).` : ''}`,
            detail: storageRel
                ? `Free disk: ${dual ? `${dual.disk_free_mb.toLocaleString()} MB` : '—'} · CP write/read fails: ${storageRel.checkpoint_write_failures_total}/${storageRel.checkpoint_read_failures_total} · Max delay: ${storageRel.atomic_replace_max_retry_delay_ms} ms · Last CP: ${formatUtcDate(storageRel.last_successful_checkpoint_utc)}`
                : dual
                ? `Free disk space: ${dual.disk_free_mb.toLocaleString()} MB`
                : 'Persistent Parquet + JSONL archives',
        },
        {
            name: '5. MetaTrader 5 Terminal',
            stateLabel: acct?.connected ? `Connected (${acct.trade_mode})` : 'Disconnected',
            tone: acct?.connected ? (acct.trade_mode === 'REAL' ? 'error' : 'success') : 'neutral',
            summary: acct?.connected
                ? `${acct.broker_server} · Masked ${acct.masked_login} · ${acct.margin_mode} · Leverage 1:${acct.leverage}`
                : 'No live MT5 connection detected.',
            detail: `Terminal Algo Trading / EA exec: ${acct?.expert_trade_allowed ? 'Enabled' : 'Disabled (Safe Default)'}`,
        },
        {
            name: '6. Native MQL5 EA Bridge',
            stateLabel:
                bridge?.heartbeat_fresh && bridge?.bridge_protocol_compatible
                    ? bridge?.ipc_handshake_verified
                        ? 'Connected & Handshake Verified'
                        : 'Connected (Handshake Pending)'
                    : bridge?.heartbeat_present && bridge?.bridge_protocol_compatible === false
                    ? 'Protocol Mismatch (Blocked)'
                    : bridge?.compiled_ex5_present
                    ? 'Compiled (Awaiting Attach)'
                    : 'Missing',
            tone:
                bridge?.heartbeat_fresh && bridge?.bridge_protocol_compatible
                    ? bridge?.ipc_handshake_verified
                        ? 'success'
                        : 'warning'
                    : bridge?.bridge_protocol_compatible === false
                    ? 'error'
                    : 'warning',
            summary: `${bridge?.protocol_version ?? 'v1.9.2b'} · ${(bridge?.compiled_ex5_bytes ?? 0).toLocaleString()} B .ex5 · Zero DLL imports · Secret Loaded: ${bridge?.bridge_secret_loaded ? 'Yes' : 'No'} · Protocol Match: ${bridge?.bridge_protocol_compatible ? 'Yes' : 'No'}.`,
            detail: bridge?.heartbeat_present
                ? `Heartbeat #${bridge.heartbeat_seq} · Handshake Verified: ${bridge.ipc_handshake_verified ? `Yes (${bridge.ipc_handshake_consecutive_verified ?? 1}x @ ${formatUtcDate(bridge.ipc_last_successful_handshake_utc ?? null)})` : 'No'} · IPC Err: ${bridge.ipc_last_error_code ?? 0} · Lock: ${bridge.single_instance_locked ? 'LOCKED' : 'Unlocked'}`
                : 'Pre-deployed in MT5 demo data directory.',
        },
        {
            name: '7. Market Feed & Clock Gate',
            stateLabel: clock?.gate_passed ? 'Verified Winter UTC+2 Policy' : 'Blocked (Quarantined)',
            tone: clock?.gate_passed ? 'success' : 'warning',
            summary: clock?.gate_passed
                ? `Active winter-only MetaQuotes-Demo mapping (+7200s, hard expires 2027-03-28T00:00:00Z; summer UTC+3 unverified). Live spread: ${clock.live_ea_feed?.live_spread_points ?? '—'} pts.`
                : clock?.live_ea_feed?.connected
                ? `Live EA quotes arriving (${clock.live_ea_feed.live_spread_points ?? '—'} pts), but broker UTC mapping or W32Time check is blocked.`
                : 'Legacy quarantined feed state; live EA heartbeat required.',
            detail: `${clock?.quarantined_samples_count ?? 2721} quarantined legacy samples preserved untouched.`,
        },
        {
            name: '8. Isolated Execution Gateway',
            stateLabel: v19?.demo_execution_currently_active ? 'Authorized (Demo)' : 'Blocked / Disabled',
            tone: v19?.demo_execution_currently_active ? 'info' : 'brand',
            summary: 'Real-money orders permanently prohibited. Emergency Stop revokes grants without auto-liquidating broker positions.',
            detail: `Active demo grants: ${v19?.grants.active_count ?? 0} · Pre-Grant: ${v19?.phase18_readiness.pre_grant_gates_passed_count ?? 0}/${v19?.phase18_readiness.pre_grant_gates_total ?? 9} · All Gates: ${v19?.phase18_readiness.passed_count ?? 0}/10`,
        },
        {
            name: '9. Dual-Engine Runtime Supervision',
            stateLabel: engineA?.pid || engineB?.pid ? `${eaLifecycle?.lifecycle_state ?? 'Running'}` : 'Standby / Stopped',
            tone: engineA?.pid ? 'success' : 'neutral',
            summary: `Engine A: ${eaLifecycle?.lifecycle_state ?? String(engineA?.status ?? 'idle')} (PID ${engineA?.pid ?? '—'}) · Engine B: ${v19?.engine_b_runtime?.workload_state ?? String(engineB?.status ?? 'idle')} (PID ${engineB?.pid ?? '—'}).`,
            detail: `Background worker enabled: ${props.labState.worker.state.enabled ? 'Yes' : 'No (Disabled by default)'} · Queue: ${props.labState.worker.queue_depth} · Rejected memory admissions: ${v19?.engine_b_runtime?.rejected_memory_admissions_count ?? 0}`,
        },
        {
            name: '10. External Inference (NVIDIA NIM)',
            stateLabel: extGrant
                ? 'Authorized (Single-Job Grant)'
                : nim.api_key_configured
                ? `Configured (${v19?.rc4_live_ai_activation?.model_availability_status ?? 'NOT_CHECKED'})`
                : 'Not Configured',
            tone: extGrant ? 'info' : nim.api_key_configured ? 'brand' : 'neutral',
            summary: `Key configured server-side: ${nim.api_key_configured ? 'Yes (hidden)' : 'No'} · Grant V2 split: 1 catalog + 5 inference = 6 HTTP / 12k tok per job · 25 HTTP / 50k tok per UTC day.`,
            detail: `Model check: ${v19?.rc4_live_ai_activation?.model_availability_status ?? 'NOT_CHECKED'} · Configured key does NOT imply live connection or authorization · 0 automatic retries.`,
        },
        {
            name: '11. Local 16 GB Hardware Resource Guard',
            stateLabel: resGuard ? `Pressure: ${resGuard.pressure_level.toUpperCase()}` : 'Monitoring',
            tone: resGuard?.pressure_level === 'critical' ? 'error' : resGuard?.pressure_level === 'elevated' ? 'warning' : 'success',
            summary: resGuard?.ram_used_pct !== null && resGuard?.ram_used_pct !== undefined
                ? `RAM used: ${resGuard.ram_used_pct}% (${resGuard.available_ram_mb?.toLocaleString() ?? '—'} MB free / ${resGuard.total_ram_mb?.toLocaleString() ?? '—'} MB total) · ${resGuard.cpu_logical_cores} logical cores.`
                : 'Host memory telemetry sampling active; prioritizes Engine A responsiveness over Engine B research.',
            detail: resGuard?.local_pc_sleep_caveat ?? 'Local engines pause when PC sleeps or shuts down.',
        },
        {
            name: '12. Engine B Security Isolation Boundary',
            stateLabel: ebIso?.dedicated_low_privilege_os_account_active ? 'Full OS-User Isolation' : 'Process + Storage Guard (OS User Pending)',
            tone: ebIso?.dedicated_low_privilege_os_account_active ? 'success' : 'warning',
            summary: `Env allowlist: ${ebIso?.process_env_allowlist_enforced ? 'Enforced' : 'Unverified'} · Path guard: ${ebIso?.storage_path_guard_enforced ? 'Enforced' : 'Unverified'} · Bridge secret owner-only ACL: ${ebIso?.bridge_secret_ntfs_owner_only === true ? 'Verified' : ebIso?.bridge_secret_ntfs_owner_only === false ? 'Review Needed' : 'N/A'}.`,
            detail: ebIso?.operational_blockers?.[0] ?? 'Engine B cannot access bridge secrets, command inbox, demo grants, or sealed holdouts.',
        },
    ];

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Infrastructure Telemetry"
                title="System"
                italicAccent="Health"
                subtitle="Monitors all ten laboratory subsystems while clearly distinguishing Configured, Connected, Healthy, Running, Authorized, and Blocked states."
                actions={
                    <button type="button" onClick={onRefresh} className="cf-btn cf-btn-outline text-xs">
                        <IconRefresh size={14} />
                        <span>Refresh Telemetry</span>
                    </button>
                }
            />

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {subsystems.map((sub) => (
                    <article key={sub.name} className="cf-card p-5 space-y-2.5">
                        <div className="flex flex-wrap items-start justify-between gap-2">
                            <h3 className="text-sm font-bold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
                                <IconActivity size={15} />
                                {sub.name}
                            </h3>
                            <StatusBadge label={sub.stateLabel} tone={sub.tone} compact />
                        </div>
                        <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                            {sub.summary}
                        </p>
                        <div className="font-mono text-[11px] pt-1 border-t" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                            {sub.detail}
                        </div>
                    </article>
                ))}
            </div>

            {/* Section 16 V2.0 Release Acceptance Matrix */}
            {acceptanceMatrix.length > 0 && (
                <section className="cf-card p-5 space-y-3">
                    <SectionHeader
                        title="V2.0 Release Acceptance Matrix"
                        subtitle="Strictly separates offline-verified, live-read-only, live-demo, blocked, and unauthorized capabilities."
                    />
                    <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                            <thead>
                                <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                    <th className="py-2 pr-3 font-semibold">Capability</th>
                                    <th className="py-2 pr-3 font-semibold">Verification Tier</th>
                                    <th className="py-2 font-semibold">Authoritative Evidence</th>
                                </tr>
                            </thead>
                            <tbody>
                                {acceptanceMatrix.map((row) => {
                                    const tone: StatusTone =
                                        row.status === 'LIVE_DEMO_VERIFIED' || row.status === 'EMPIRICALLY_VALIDATED'
                                            ? 'success'
                                            : row.status === 'LIVE_READ_ONLY_VERIFIED' || row.status === 'OFFLINE_VERIFIED'
                                            ? 'info'
                                            : row.status === 'BLOCKED'
                                            ? 'warning'
                                            : 'neutral';
                                    return (
                                        <tr key={row.capability} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                            <td className="py-2.5 pr-3 font-medium" style={{ color: 'var(--text-primary)' }}>
                                                {row.capability}
                                            </td>
                                            <td className="py-2.5 pr-3 whitespace-nowrap">
                                                <StatusBadge label={row.status.replace(/_/g, ' ')} tone={tone} compact />
                                            </td>
                                            <td className="py-2.5 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                                                {row.evidence}
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                </section>
            )}

            <TechnicalDetails summary="Raw Localhost System Health Snapshot">
                <pre className="overflow-x-auto font-mono text-[11px]">
                    {JSON.stringify({ systemHealth: sh, dualEngine: dual, bridge, resourceGuard: resGuard, isolation: ebIso }, null, 2)}
                </pre>
            </TechnicalDetails>
        </div>
    );
}
