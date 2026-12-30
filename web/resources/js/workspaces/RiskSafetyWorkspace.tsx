import React, { useMemo, useState } from 'react';
import { IconAlert, IconCheck, IconClock, IconOctagonStop, IconShield } from '../design-system/icons';
import {
    MetricCard,
    PageHeader,
    SectionHeader,
    StatusBadge,
    TechnicalDetails,
} from '../design-system/primitives';
import { formatMoney, formatUtcDate, type V19StatusPayload } from '../design-system/types';

export default function RiskSafetyWorkspace({
    v19,
    onTriggerEmergencyStop,
}: {
    v19: V19StatusPayload | null;
    onTriggerEmergencyStop: () => Promise<void>;
}) {
    const rd = v19?.risk_defaults;
    const alloc = v19?.account.allocation;
    const clock = v19?.clock_integrity;
    const readiness = v19?.phase18_readiness;

    // Interactive deterministic read-only position sizing preview (never submits orders!)
    const [simCapital, setSimCapital] = useState(10000);
    const [simRiskPct, setSimRiskPct] = useState(0.25);
    const [simStopUsd, setSimStopUsd] = useState(15.0);
    const [simSpreadPts, setSimSpreadPts] = useState(15);
    const [simSlippagePts] = useState(5);
    const [simCommPerLot] = useState(7.0);

    const sizingPreview = useMemo(() => {
        const contractSize = 100; // XAUUSD 100 oz/lot
        const point = 0.01;
        const volumeMin = 0.01;
        const volumeStep = 0.01;
        const leverage = v19?.account.leverage || 100;
        const refPrice = v19?.market_intelligence.last_quote?.ask || 3590.0;

        const authorizedCashRisk = (simCapital * simRiskPct) / 100;
        const spreadCostPerLot = simSpreadPts * point * contractSize;
        const slippageCostPerLot = simSlippagePts * 2 * point * contractSize;
        const frictionPerLot = spreadCostPerLot + slippageCostPerLot + simCommPerLot;
        const lossPerLot = simStopUsd * contractSize + frictionPerLot;
        const rawAffordableLots = lossPerLot > 0 ? authorizedCashRisk / lossPerLot : 0;
        const flooredLots = Math.floor(rawAffordableLots / volumeStep) * volumeStep;
        const roundedFloored = Number(flooredLots.toFixed(2));
        const approved = roundedFloored >= volumeMin;
        const plannedCashRisk = approved ? Number((roundedFloored * lossPerLot).toFixed(2)) : 0;
        const marginEstimate = approved ? Number(((roundedFloored * contractSize * refPrice) / leverage).toFixed(2)) : 0;
        const minLotRisk = Number((volumeMin * lossPerLot).toFixed(2));

        return {
            authorizedCashRisk: Number(authorizedCashRisk.toFixed(2)),
            frictionPerLot: Number(frictionPerLot.toFixed(2)),
            lossPerLot: Number(lossPerLot.toFixed(2)),
            rawAffordableLots: Number(rawAffordableLots.toFixed(4)),
            flooredLots: roundedFloored,
            volumeMin,
            approved,
            plannedCashRisk,
            marginEstimate,
            minLotRisk,
        };
    }, [simCapital, simRiskPct, simStopUsd, simSpreadPts, simSlippagePts, simCommPerLot, v19]);

    const gates = readiness?.gates_detailed ?? [];
    const clockChecks = clock?.checks_detailed ?? [];

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Operational Governance & Safeguards"
                title="Risk & Safety"
                italicAccent="Center"
                subtitle="Human-readable risk ceilings, deterministic sizing preview (strict volume-step flooring), 10-point clock integrity verification, and all ten Phase 18 activation gates."
                actions={
                    <button type="button" onClick={() => void onTriggerEmergencyStop()} className="cf-btn cf-btn-danger text-xs">
                        <IconOctagonStop size={14} />
                        <span>Emergency Stop</span>
                    </button>
                }
            />

            {/* Risk Limits & Session Safeguards */}
            <section>
                <SectionHeader
                    title="Configured Risk Ceilings & Loss Limits"
                    subtitle="Enforced deterministically inside engine/execution/risk_gate.py. Real-money execution is permanently prohibited."
                />
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                    <MetricCard
                        label="Allocated Budget Cap"
                        value={formatMoney(alloc?.allocated_strategy_budget ?? rd?.allocated_strategy_budget_usd ?? 10000)}
                        sublabel="Independent of broker demo balance"
                        tone="brand"
                    />
                    <MetricCard
                        label="Risk / Position"
                        value={`${rd?.risk_per_position_pct ?? 0.5}%`}
                        sublabel={`Aggregate cap: ${rd?.aggregate_open_risk_pct ?? 1.0}% (≤1% ceiling)`}
                    />
                    <MetricCard
                        label="Daily / Weekly Loss Cap"
                        value={`${rd?.daily_loss_limit_pct ?? 2.0}% / ${rd?.weekly_loss_limit_pct ?? 4.0}%`}
                        sublabel={`Peak DD halt: ${rd?.peak_session_drawdown_limit_pct ?? rd?.peak_equity_drawdown_limit_pct ?? 5.0}%`}
                        tone="warning"
                    />
                    <MetricCard
                        label="Consecutive Loss Halt"
                        value={`${rd?.consecutive_loss_limit ?? rd?.max_consecutive_losses ?? 3} losses`}
                        sublabel={`Max open positions: ${rd?.max_concurrent_ai_positions ?? rd?.max_open_positions ?? 1}`}
                    />
                    <MetricCard
                        label="Max Spread / Stop Rule"
                        value={`${rd?.max_spread_price ? Math.round(rd.max_spread_price * 100) : (rd?.max_spread_points ?? 80)} pts`}
                        sublabel="Mandatory protective SL · Emergency Stop never auto-liquidates"
                        tone="info"
                    />
                </div>
            </section>

            {/* Deterministic Read-Only Position Sizing Preview (Phase 13 requirement) */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Deterministic Position Sizing Preview (XAUUSD Read-Only)"
                    subtitle="Mirrors engine/execution/risk_gate.py: strictly floors to 0.01 lot increments and rejects trades if 0.01 lot exceeds your risk budget (never rounds up)."
                />
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
                    <div className="lg:col-span-5 grid grid-cols-2 gap-3">
                        <label className="block text-xs">
                            <span className="font-semibold">Allocated Capital ($)</span>
                            <input type="number" min={100} max={1000000} step={500} value={simCapital} onChange={(e) => setSimCapital(Number(e.target.value) || 1000)} className="cf-input mt-1 font-mono" />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold">Risk % (≤1.0%)</span>
                            <input type="number" min={0.05} max={1.0} step={0.05} value={simRiskPct} onChange={(e) => setSimRiskPct(Math.min(1, Math.max(0.05, Number(e.target.value) || 0.25)))} className="cf-input mt-1 font-mono" />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold">Stop Distance ($/oz)</span>
                            <input type="number" min={1} max={100} step={0.5} value={simStopUsd} onChange={(e) => setSimStopUsd(Math.max(1, Number(e.target.value) || 10))} className="cf-input mt-1 font-mono" />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold">Spread (points)</span>
                            <input type="number" min={0} max={100} value={simSpreadPts} onChange={(e) => setSimSpreadPts(Math.max(0, Number(e.target.value) || 15))} className="cf-input mt-1 font-mono" />
                        </label>
                    </div>
                    <div className="lg:col-span-7 cf-card-soft p-4 space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                                Deterministic Risk Gate Decision
                            </span>
                            <StatusBadge
                                label={sizingPreview.approved ? `APPROVED: ${sizingPreview.flooredLots.toFixed(2)} lots` : 'NO TRADE — Min Lot Exceeds Risk Budget'}
                                tone={sizingPreview.approved ? 'success' : 'error'}
                            />
                        </div>
                        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 font-mono text-xs tabular-nums">
                            <div>
                                <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Authorized Risk</div>
                                <div className="font-bold">{formatMoney(sizingPreview.authorizedCashRisk)}</div>
                            </div>
                            <div>
                                <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Costs / Lot</div>
                                <div className="font-bold">{formatMoney(sizingPreview.frictionPerLot)}</div>
                            </div>
                            <div>
                                <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Affordable → Floored</div>
                                <div className="font-bold">{sizingPreview.rawAffordableLots} → {sizingPreview.flooredLots.toFixed(2)}</div>
                            </div>
                            <div>
                                <div className="font-sans text-[11px]" style={{ color: 'var(--text-muted)' }}>Margin Est. (1:100)</div>
                                <div className="font-bold">{sizingPreview.approved ? formatMoney(sizingPreview.marginEstimate) : 'N/A'}</div>
                            </div>
                        </div>
                        <p className="text-xs leading-relaxed" style={{ color: sizingPreview.approved ? 'var(--text-secondary)' : 'var(--error)' }}>
                            {sizingPreview.approved
                                ? `Planned cash risk at ${sizingPreview.flooredLots.toFixed(2)} lots is ${formatMoney(sizingPreview.plannedCashRisk)} (within ${formatMoney(sizingPreview.authorizedCashRisk)} budget). Stop-loss is protective, not a guaranteed worst-case fill during gaps.`
                                : `Minimum broker lot (0.01) risks ${formatMoney(sizingPreview.minLotRisk)}, exceeding your ${formatMoney(sizingPreview.authorizedCashRisk)} budget. CONFLUENCE AI refuses to round up to 0.01 lots.`}
                        </p>
                    </div>
                </div>
            </section>

            {/* ALL TEN PHASE 18 ACTIVATION GATES (Authoritative Single Source of Truth) */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Ten Pre-Activation Gates (Phase 18 Demo Readiness)"
                    subtitle="Every gate must independently pass before requesting a time-limited single-intent demo grant."
                    actions={
                        <StatusBadge
                            label={`${readiness?.passed_count ?? 0} / ${readiness?.total_gates ?? 10} Passed`}
                            tone={readiness?.ready_for_controlled_smoke_test_request ? 'success' : 'warning'}
                        />
                    }
                />
                <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                    {gates.map((g) => (
                        <div key={g.id} className="cf-card-soft p-4 space-y-2">
                            <div className="flex items-start justify-between gap-2">
                                <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                                    {g.gate_number}. {g.human_name}
                                </div>
                                <StatusBadge
                                    label={g.status === 'pass' ? 'Pass' : g.status === 'pending' ? 'Pending' : 'Blocked'}
                                    tone={g.status === 'pass' ? 'success' : 'warning'}
                                    compact
                                />
                            </div>
                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                <strong>Evidence source:</strong> {g.evidence_source} · <strong>Verified:</strong> {formatUtcDate(g.last_verified_utc)}
                            </div>
                            {g.failure_reason && (
                                <p className="text-xs font-medium" style={{ color: 'var(--warning)' }}>
                                    <strong>Blocker:</strong> {g.failure_reason}
                                </p>
                            )}
                            {g.required_next_action && (
                                <p className="text-xs" style={{ color: 'var(--accent)' }}>
                                    <strong>Next action:</strong> {g.required_next_action}
                                </p>
                            )}
                            <TechnicalDetails summary={`Technical details (${g.id})`}>
                                <p className="font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>{g.technical_details}</p>
                            </TechnicalDetails>
                        </div>
                    ))}
                </div>
            </section>

            {/* HUMAN-READABLE 10-POINT CLOCK INTEGRITY CHECKLIST */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Market Clock & Feed Integrity Checklist"
                    subtitle="Plain-language diagnostics replacing raw internal keys. Preserves all 2,721 historical quarantined samples untouched."
                    actions={
                        <StatusBadge
                            label={clock?.gate_passed ? 'Clock Gate Passed' : 'Clock Gate Blocked'}
                            tone={clock?.gate_passed ? 'success' : 'warning'}
                        />
                    }
                />

                {clock?.latest_broker_clock_probe && (
                    <div className="cf-card-soft p-4 text-xs flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-start gap-2.5">
                            <IconClock size={16} className="mt-0.5 shrink-0" />
                            <div>
                                <div className="font-bold">Latest Bounded Read-Only Broker Clock Probe ({clock.latest_broker_clock_probe.broker_server})</div>
                                <p className="mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                                    {clock.latest_broker_clock_probe.sample_count} samples · Median raw delta:{' '}
                                    <strong className="font-mono">+{clock.latest_broker_clock_probe.delta_median_seconds}s</strong> · Dispersion:{' '}
                                    <strong className="font-mono">{clock.latest_broker_clock_probe.delta_dispersion_seconds}s</strong> · Residual vs +7,200s EET:{' '}
                                    <strong className="font-mono">{clock.latest_broker_clock_probe.residual_vs_nearest_hour_seconds}s</strong> · Auto-offset applied:{' '}
                                    <strong>No</strong>.
                                </p>
                            </div>
                        </div>
                        <StatusBadge label="EET +7,200s Observed (Unactivated)" tone="info" compact />
                    </div>
                )}

                <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                    {clockChecks.map((chk) => (
                        <div key={chk.id} className="cf-card-soft p-3.5 space-y-1.5">
                            <div className="flex items-start justify-between gap-2">
                                <span className="text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                                    {chk.human_name}
                                </span>
                                <StatusBadge label={chk.status === 'pass' ? 'Pass' : 'Blocked'} tone={chk.status === 'pass' ? 'success' : 'warning'} compact />
                            </div>
                            <p className="text-[11px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                                {chk.why_it_matters}
                            </p>
                            {chk.failure_reason && (
                                <p className="text-[11px]" style={{ color: 'var(--warning)' }}>
                                    <strong>Status note:</strong> {chk.failure_reason}
                                </p>
                            )}
                            {chk.suggested_action && (
                                <p className="text-[11px]" style={{ color: 'var(--accent)' }}>
                                    <strong>Diagnostic:</strong> {chk.suggested_action}
                                </p>
                            )}
                            <TechnicalDetails summary={`Internal key: ${chk.id}`}>
                                <div className="font-mono text-[11px]">
                                    Source: {chk.evidence_source} · Checked: {formatUtcDate(chk.last_verified_utc)}
                                </div>
                            </TechnicalDetails>
                        </div>
                    ))}
                </div>
            </section>

            {/* Phase Q.22.2 — Versioned rc3 Separated Research Risk Intelligence */}
            {v19?.rc3_research_intelligence?.risk_intelligence && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Research Risk Decomposition (research-risk-v3)"
                        subtitle="Explicitly separates entry-relative capital risk from mark-to-stop equity exposure and unrealized profit giveback. Legacy ma20-60-protected-v2 preserved independently."
                        actions={<StatusBadge label={v19.rc3_research_intelligence.risk_intelligence.policy_version} tone="brand" compact />}
                    />
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
                        <MetricCard
                            label="1. Initial Planned Risk"
                            value={`≤${v19.rc3_research_intelligence.risk_intelligence.max_risk_per_trade_pct}%`}
                            sublabel="Immutable entry-time stop + modeled costs"
                        />
                        <MetricCard
                            label="2. Entry-Relative Risk"
                            value={`≤${v19.rc3_research_intelligence.risk_intelligence.max_aggregate_entry_risk_pct}% agg`}
                            sublabel="Governs entry budget (gains never trigger false breach)"
                            tone="success"
                        />
                        <MetricCard
                            label="3. Mark-to-Stop Exposure"
                            value="Observed"
                            sublabel="Current marked equity at risk to protective stop"
                            tone="info"
                        />
                        <MetricCard
                            label="4. Profit Giveback"
                            value="Measured"
                            sublabel="Unrealized gains surrendered before stop"
                            tone="neutral"
                        />
                        <MetricCard
                            label="Simulated Cooldown"
                            value={`${v19.rc3_research_intelligence.risk_intelligence.cooldown_policy.consecutive_loss_trigger}L → ${Math.round(v19.rc3_research_intelligence.risk_intelligence.cooldown_policy.cooldown_duration_seconds / 60)}m`}
                            sublabel="Temporary simulated cooldown · Permanent DD halt intact"
                            tone="warning"
                        />
                    </div>
                    <div className="flex flex-wrap gap-1.5 text-[11px] font-mono">
                        {v19.rc3_research_intelligence.risk_intelligence.explicit_rejection_codes.map((code) => (
                            <span key={code} className="cf-card-soft px-2 py-1" style={{ color: 'var(--text-secondary)' }}>
                                {code}
                            </span>
                        ))}
                    </div>
                </section>
            )}
        </div>
    );
}
