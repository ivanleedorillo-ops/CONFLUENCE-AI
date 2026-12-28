import React, { useMemo, useState } from 'react';
import { IconAlert, IconChevronDown, IconChevronRight, IconLayers, IconShield } from '../design-system/icons';
import {
    EmptyState,
    MetricCard,
    PageHeader,
    SectionHeader,
    SegmentedControl,
    StatusBadge,
    TechnicalDetails,
} from '../design-system/primitives';
import { formatMoney, formatUtcDate, type V19Position, type V19StatusPayload } from '../design-system/types';

function ownershipTone(pos: V19Position) {
    if (pos.manual_intervention_detected || pos.ownership === 'MANUAL_TAKEOVER') return 'warning' as const;
    if (pos.ownership === 'MANUAL_UNMANAGED') return 'info' as const;
    if (pos.management_status === 'CLOSED') return 'neutral' as const;
    return 'success' as const;
}

function ownershipLabel(pos: V19Position) {
    if (pos.manual_intervention_detected || pos.ownership === 'MANUAL_TAKEOVER') return 'Human Takeover';
    if (pos.ownership === 'MANUAL_UNMANAGED') return 'Manually Unmanaged';
    if (pos.management_status === 'CLOSED') return 'Closed';
    return 'AI-Managed';
}

export default function PositionsOrdersWorkspace({ v19 }: { v19: V19StatusPayload | null }) {
    const [tab, setTab] = useState<'open' | 'pending' | 'deals' | 'closed' | 'intents'>('open');
    const [expandedTicket, setExpandedTicket] = useState<number | null>(null);

    const allPositions = v19?.positions ?? [];
    const openPositions = useMemo(() => allPositions.filter((p) => p.management_status !== 'CLOSED'), [allPositions]);
    const closedPositions = useMemo(() => allPositions.filter((p) => p.management_status === 'CLOSED'), [allPositions]);
    const interventions = v19?.manual_interventions ?? [];

    const renderPositionTable = (rows: V19Position[], emptyTitle: string) => {
        if (rows.length === 0) {
            return (
                <EmptyState
                    icon={<IconLayers size={20} />}
                    title={emptyTitle}
                    description="CONFLUENCE AI never fabricates open positions or deals. Any live MT5 demo or manually opened positions are synchronized through the V1.8.2 EA heartbeat."
                />
            );
        }
        return (
            <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                    <thead className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                        <tr>
                            <th className="py-2.5 pr-2 w-8" />
                            <th className="py-2.5 pr-3">Symbol / Side</th>
                            <th className="py-2.5 pr-3">Volume</th>
                            <th className="py-2.5 pr-3">Entry → Current</th>
                            <th className="py-2.5 pr-3">SL / TP</th>
                            <th className="py-2.5 pr-3">Floating P&amp;L</th>
                            <th className="py-2.5 pr-3">Planned Risk</th>
                            <th className="py-2.5 pr-3">Strategy</th>
                            <th className="py-2.5">Ownership</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((p) => {
                            const isOpen = expandedTicket === p.position_ticket;
                            return (
                                <React.Fragment key={p.position_ticket}>
                                    <tr
                                        className="border-b hover:bg-[var(--bg-surface-2)] cursor-pointer"
                                        style={{ borderColor: 'var(--border-subtle)' }}
                                        onClick={() => setExpandedTicket(isOpen ? null : p.position_ticket)}
                                    >
                                        <td className="py-2.5 pr-2">
                                            {isOpen ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                                        </td>
                                        <td className="py-2.5 pr-3">
                                            <span className="font-bold">{p.symbol}</span>{' '}
                                            <StatusBadge label={p.side} tone={p.side === 'BUY' ? 'success' : 'error'} compact />
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">{p.current_volume}</td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">
                                            {p.original_entry_price.toFixed(2)} → {p.current_price.toFixed(2)}
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">
                                            {p.current_stop_loss.toFixed(2)} / {p.current_take_profit.toFixed(2)}
                                        </td>
                                        <td
                                            className="py-2.5 pr-3 font-mono font-bold tabular-nums"
                                            style={{ color: p.floating_pnl >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                        >
                                            {formatMoney(p.floating_pnl, true)}
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">{formatMoney(p.planned_cash_risk)}</td>
                                        <td className="py-2.5 pr-3">{p.strategy_version}</td>
                                        <td className="py-2.5">
                                            <StatusBadge label={ownershipLabel(p)} tone={ownershipTone(p)} compact />
                                        </td>
                                    </tr>
                                    {isOpen && (
                                        <tr style={{ background: 'var(--bg-surface-2)' }}>
                                            <td colSpan={9} className="p-4">
                                                <div className="grid grid-cols-2 gap-3 sm:grid-cols-5 font-mono text-[11px]">
                                                    <div>
                                                        <div style={{ color: 'var(--text-muted)' }}>POSITION_TICKET</div>
                                                        <div className="font-bold">{p.position_ticket}</div>
                                                    </div>
                                                    <div>
                                                        <div style={{ color: 'var(--text-muted)' }}>POSITION_IDENTIFIER</div>
                                                        <div className="font-bold">{p.position_identifier ?? '—'}</div>
                                                    </div>
                                                    <div>
                                                        <div style={{ color: 'var(--text-muted)' }}>DEAL_POSITION_ID</div>
                                                        <div className="font-bold">{p.deal_position_id ?? '—'}</div>
                                                    </div>
                                                    <div>
                                                        <div style={{ color: 'var(--text-muted)' }}>Order / Deal Ticket</div>
                                                        <div className="font-bold">
                                                            {p.order_ticket ?? '—'} / {p.deal_ticket ?? '—'}
                                                        </div>
                                                    </div>
                                                    <div>
                                                        <div style={{ color: 'var(--text-muted)' }}>Signal / Intent</div>
                                                        <div className="truncate font-bold">{p.signal_id} · {p.intent_id}</div>
                                                    </div>
                                                </div>
                                                <div className="mt-2 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                    Opened: {formatUtcDate(p.opened_at_utc)}
                                                    {p.closed_at_utc ? ` · Closed: ${formatUtcDate(p.closed_at_utc)} (${p.exit_outcome ?? 'unknown'})` : ''}
                                                    {' · '}Magic: {p.magic_number} · Status: {p.management_status}
                                                </div>
                                            </td>
                                        </tr>
                                    )}
                                </React.Fragment>
                            );
                        })}
                    </tbody>
                </table>
            </div>
        );
    };

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Execution Oversight"
                title="Positions &"
                italicAccent="Orders"
                subtitle="Reconciles all five distinct MT5 broker identifiers and enforces strict human intervention precedence over AI management."
            />

            {/* Human Precedence Invariant Callout */}
            <div className="cf-card-soft p-4 flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-2.5 max-w-3xl">
                    <IconShield size={18} className="mt-0.5 shrink-0" />
                    <div className="text-xs leading-relaxed">
                        <div className="font-bold" style={{ color: 'var(--text-primary)' }}>
                            Human Authority Always Overrides AI Management
                        </div>
                        <p className="mt-0.5" style={{ color: 'var(--text-muted)' }}>
                            Manual edits made inside MetaTrader 5 (SL/TP adjustments, breakeven moves, partial closes, or full closes) immediately
                            suspend AI management on that position and lock the consumed signal ID so AI will never reopen or fight your action.
                        </p>
                    </div>
                </div>
                <StatusBadge
                    label={v19?.new_entries_suspended_reason ? 'Entries Suspended by Override' : 'No Active Override Lock'}
                    tone={v19?.new_entries_suspended_reason ? 'warning' : 'success'}
                />
            </div>

            {v19?.new_entries_suspended_reason && (
                <div
                    className="rounded-xl border p-4 text-xs flex items-start gap-2.5"
                    style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}
                >
                    <IconAlert size={16} className="mt-0.5 shrink-0" />
                    <div>
                        <div className="font-bold">New AI Entries Suspended</div>
                        <p className="mt-0.5">{v19.new_entries_suspended_reason}</p>
                    </div>
                </div>
            )}

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <MetricCard label="Open Positions" value={openPositions.length} sublabel="Tracked + broker reconciled" />
                <MetricCard label="Pending Orders" value={v19?.mql5_bridge.pending_orders_count ?? 0} sublabel="Live MT5 OrdersTotal()" />
                <MetricCard label="Recent Deals (24h)" value={v19?.mql5_bridge.recent_deals_count ?? 0} sublabel="Distinct deal_position_id" />
                <MetricCard
                    label="Confirmed Human Overrides"
                    value={interventions.length}
                    sublabel="Backend-verified events only"
                    tone={interventions.length > 0 ? 'warning' : 'neutral'}
                />
            </div>

            <section className="cf-card p-5 space-y-4">
                <SegmentedControl
                    ariaLabel="Positions and orders views"
                    value={tab}
                    onChange={setTab}
                    options={[
                        { value: 'open', label: 'Open Positions', badge: openPositions.length },
                        { value: 'pending', label: 'Pending Orders', badge: v19?.mql5_bridge.pending_orders_count ?? 0 },
                        { value: 'deals', label: 'Recent Deals', badge: v19?.mql5_bridge.recent_deals_count ?? 0 },
                        { value: 'closed', label: 'Closed Positions', badge: closedPositions.length },
                        { value: 'intents', label: 'Execution Intents' },
                    ]}
                />

                {tab === 'open' && renderPositionTable(openPositions, 'No open positions')}
                {tab === 'closed' && renderPositionTable(closedPositions, 'No closed demo positions yet')}
                {tab === 'pending' && (
                    <EmptyState
                        title={`${v19?.mql5_bridge.pending_orders_count ?? 0} active pending orders`}
                        description="Pending orders reported by the connected MT5 terminal appear here automatically."
                    />
                )}
                {tab === 'deals' && (
                    <EmptyState
                        title={`${v19?.mql5_bridge.recent_deals_count ?? 0} broker deals in the past 24 hours`}
                        description="Verified broker deals include exact commission, swap, fee, and deal_reason metadata (unknown fees stay null, never fabricated as 0.0)."
                    />
                )}
                {tab === 'intents' && (
                    <EmptyState
                        title={
                            v19?.mql5_bridge.uncertain_quarantine_active
                                ? 'Uncertain Execution Outcome Quarantine Active'
                                : 'Zero unresolved or uncertain execution intents'
                        }
                        description="Pre-dispatch grant reservations and durable inflight_intent markers are retained until broker outcome, ownership, and ACK all persist cleanly."
                    />
                )}
            </section>

            {/* Backend-Confirmed Human Intervention Audit Comparison */}
            <section className="cf-card p-5 space-y-4">
                <SectionHeader
                    title="Detected Human Interventions (MT5 Native Overrides)"
                    subtitle="Shows original AI intention side-by-side with actual verified human modification. Never displays unconfirmed detections."
                />
                {interventions.length === 0 ? (
                    <EmptyState
                        title="No manual interventions recorded"
                        description="When you manually modify SL/TP, move to breakeven, or partially/fully close an AI-owned position in MT5, the verified comparison will appear here."
                    />
                ) : (
                    <div className="space-y-3">
                        {interventions.map((iv) => (
                            <div key={iv.event_id} className="cf-card-soft p-4 space-y-2.5">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <div className="flex items-center gap-2">
                                        <StatusBadge label={iv.intervention_type.replace(/_/g, ' ')} tone="warning" compact />
                                        <span className="font-bold text-xs">{iv.symbol} · Ticket #{iv.position_ticket}</span>
                                        {iv.moved_to_breakeven && <StatusBadge label="Breakeven Move" tone="info" compact />}
                                        {iv.protective_stop_removed && <StatusBadge label="Protective Stop Removed" tone="error" compact />}
                                    </div>
                                    <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                        {formatUtcDate(iv.occurred_at_utc)}
                                    </span>
                                </div>
                                <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>{iv.operator_alert}</p>
                                <TechnicalDetails summary="Compare Original AI Intention vs Human Modification">
                                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 font-mono text-[11px]">
                                        <div>
                                            <div className="font-bold mb-1" style={{ color: 'var(--accent)' }}>Original AI Intention</div>
                                            <pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(iv.original_ai_intention ?? {}, null, 2)}</pre>
                                        </div>
                                        <div>
                                            <div className="font-bold mb-1" style={{ color: 'var(--warning)' }}>Actual Human Action</div>
                                            <pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(iv.actual_human_action ?? {}, null, 2)}</pre>
                                        </div>
                                    </div>
                                </TechnicalDetails>
                            </div>
                        ))}
                    </div>
                )}
            </section>
        </div>
    );
}
