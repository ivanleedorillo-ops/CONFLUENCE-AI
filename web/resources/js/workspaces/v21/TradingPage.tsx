import React, { useEffect, useMemo, useState } from 'react';
import { CandlestickChart } from '../../design-system/CandlestickChart';
import { IconCandles, IconLayers, IconRefresh, IconShield } from '../../design-system/icons';
import { EmptyState, StatusBadge } from '../../design-system/primitives';
import {
    formatMoney,
    formatUtcDate,
    type UiComplexityMode,
    type V19JournalEntry,
    type V19Position,
    type V19StatusPayload,
} from '../../design-system/types';
import { TradeExplanationDrawer } from './ControlDialogs';

type TradingTab = 'positions' | 'history' | 'decisions' | 'orders' | 'risk';

export default function TradingPage({
    v19,
    uiMode,
    initialTab,
    onRefresh,
}: {
    v19: V19StatusPayload | null;
    uiMode: UiComplexityMode;
    initialTab?: string;
    onRefresh: () => void;
}) {
    const [tab, setTab] = useState<TradingTab>(() => {
        if (initialTab === 'history' || initialTab === 'decisions' || initialTab === 'orders' || initialTab === 'risk') {
            return initialTab;
        }
        return 'positions';
    });
    const [selectedTrade, setSelectedTrade] = useState<V19JournalEntry | null>(null);
    const [selectedPosition, setSelectedPosition] = useState<V19Position | null>(null);

    useEffect(() => {
        if (initialTab === 'positions' || initialTab === 'history' || initialTab === 'decisions' || initialTab === 'orders' || initialTab === 'risk') {
            setTab(initialTab);
        }
    }, [initialTab]);

    const acct = v19?.account;
    const quote = v19?.market_intelligence?.last_quote;
    const v21 = v19?.v21_trader_workspace;
    const openPositions = useMemo(
        () => (v19?.positions ?? []).filter((p) => p.management_status !== 'CLOSED'),
        [v19?.positions]
    );
    const journalEntries = v19?.trade_journal?.entries ?? [];
    const recentDecisions = v19?.v195_demo_policy?.recent_decisions ?? [];
    const riskDefaults = v19?.risk_defaults;
    const feasibility = v21?.account_management?.small_balance_feasibility;

    const tabs: Array<{ key: TradingTab; label: string; count?: number }> = [
        { key: 'positions', label: 'Positions', count: openPositions.length },
        { key: 'history', label: 'Trade History', count: journalEntries.length },
        { key: 'decisions', label: 'AI Decisions', count: recentDecisions.length },
        { key: 'orders', label: 'Orders', count: v19?.mql5_bridge?.pending_orders_count ?? 0 },
        { key: 'risk', label: 'Risk Details' },
    ];

    return (
        <div className="space-y-4">
            {/* Compact Top Instrument Strip */}
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    <h1 className="font-editorial text-2xl m-0" style={{ color: 'var(--text-primary)' }}>
                        XAUUSD <span style={{ color: 'var(--accent)' }}>Gold</span>
                    </h1>
                    <StatusBadge
                        label={acct?.connected ? `${acct.broker_server ?? 'MT5'} · ${acct.trade_mode}` : 'MT5 Offline'}
                        tone={acct?.trade_mode === 'REAL' ? 'error' : acct?.connected ? 'success' : 'neutral'}
                        compact
                    />
                    <StatusBadge
                        label={v21?.controls?.auto_trading?.active ? 'Auto Trading Active' : 'Observation Only'}
                        tone={v21?.controls?.auto_trading?.active ? 'success' : 'info'}
                        compact
                    />
                </div>
                <button type="button" onClick={onRefresh} className="cf-btn cf-btn-outline text-xs py-1.5 min-h-0">
                    <IconRefresh size={14} />
                    <span>Refresh</span>
                </button>
            </div>

            {/* Chart-First Dominant Element (Section 11.1) */}
            <CandlestickChart
                frames={v19?.market_intelligence?.frames}
                quarantinedFrames={v19?.market_intelligence?.quarantined_frames}
                bid={quote?.bid}
                ask={quote?.ask}
                spreadPoints={quote?.spread_points}
                positions={v19?.positions ?? []}
                journalEntries={journalEntries}
                initialTimeframe="M15"
                height={430}
            />

            {/* Contextual Tabs Below Chart (Section 11.2) */}
            <section className="cf-card overflow-hidden">
                <div
                    className="flex flex-wrap items-center gap-1 border-b px-3 pt-2.5"
                    style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)' }}
                    role="tablist"
                    aria-label="Trading workspace tabs"
                >
                    {tabs.map((t) => {
                        const active = tab === t.key;
                        return (
                            <button
                                key={t.key}
                                type="button"
                                role="tab"
                                aria-selected={active}
                                onClick={() => setTab(t.key)}
                                className="px-3.5 py-2 text-xs font-bold border-b-2 transition cursor-pointer flex items-center gap-1.5"
                                style={{
                                    borderColor: active ? 'var(--accent)' : 'transparent',
                                    color: active ? 'var(--accent)' : 'var(--text-secondary)',
                                    background: active ? 'var(--bg-surface)' : 'transparent',
                                    borderTopLeftRadius: '0.5rem',
                                    borderTopRightRadius: '0.5rem',
                                }}
                            >
                                <span>{t.label}</span>
                                {t.count !== undefined && (
                                    <span
                                        className="rounded-full px-1.5 py-0.5 text-[10px] tabular-nums"
                                        style={{ background: 'var(--bg-surface-2)', color: 'var(--text-muted)' }}
                                    >
                                        {t.count}
                                    </span>
                                )}
                            </button>
                        );
                    })}
                </div>

                <div className="p-4">
                    {tab === 'positions' && (
                        openPositions.length === 0 ? (
                            <EmptyState
                                icon={<IconLayers size={20} />}
                                title="No open positions"
                                description="There are currently zero open demo positions on XAUUSD. Automatic entries remain disabled until a strategy passes qualification and you authorize a session."
                            />
                        ) : (
                            <div className="overflow-x-auto">
                                <table className="w-full text-left text-xs tabular-nums">
                                    <thead>
                                        <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                            <th className="py-2 pr-3">Instrument</th>
                                            <th className="py-2 pr-3">Direction</th>
                                            <th className="py-2 pr-3">Volume</th>
                                            <th className="py-2 pr-3">Entry</th>
                                            <th className="py-2 pr-3">Current</th>
                                            <th className="py-2 pr-3">Stop Loss</th>
                                            <th className="py-2 pr-3">Take Profit</th>
                                            <th className="py-2 pr-3">Floating P&amp;L</th>
                                            <th className="py-2 pr-3">Opened</th>
                                            <th className="py-2">Management</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {openPositions.map((p) => (
                                            <tr
                                                key={p.position_ticket}
                                                onClick={() => setSelectedPosition(p)}
                                                className="border-b cursor-pointer hover:bg-[var(--bg-surface-2)]"
                                                style={{ borderColor: 'var(--border-subtle)' }}
                                            >
                                                <td className="py-2.5 pr-3 font-bold">{p.symbol}</td>
                                                <td className="py-2.5 pr-3">
                                                    <StatusBadge label={p.side} tone={p.side === 'BUY' ? 'success' : 'error'} compact />
                                                </td>
                                                <td className="py-2.5 pr-3 font-mono">{p.current_volume.toFixed(2)}</td>
                                                <td className="py-2.5 pr-3 font-mono">{p.original_entry_price.toFixed(2)}</td>
                                                <td className="py-2.5 pr-3 font-mono">{p.current_price.toFixed(2)}</td>
                                                <td className="py-2.5 pr-3 font-mono">{p.current_stop_loss > 0 ? p.current_stop_loss.toFixed(2) : '—'}</td>
                                                <td className="py-2.5 pr-3 font-mono">{p.current_take_profit > 0 ? p.current_take_profit.toFixed(2) : '—'}</td>
                                                <td
                                                    className="py-2.5 pr-3 font-mono font-bold"
                                                    style={{ color: p.floating_pnl >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                                >
                                                    {formatMoney(p.floating_pnl, true)}
                                                </td>
                                                <td className="py-2.5 pr-3 font-mono">{formatUtcDate(p.opened_at_utc).slice(5, 16)}</td>
                                                <td className="py-2.5">
                                                    <StatusBadge
                                                        label={p.manual_intervention_detected ? 'You took control' : p.management_status}
                                                        tone={p.manual_intervention_detected ? 'warning' : 'info'}
                                                        compact
                                                    />
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        )
                    )}

                    {tab === 'history' && (
                        journalEntries.length === 0 ? (
                            <EmptyState
                                icon={<IconCandles size={20} />}
                                title="No completed trades recorded"
                                description="Completed demo trades will appear here with full plain-English explanations and separate infrastructure vs. autonomous labels."
                            />
                        ) : (
                            <div className="space-y-2">
                                <p className="text-xs m-0 mb-2" style={{ color: 'var(--text-muted)' }}>
                                    Click any trade row to open its full plain-English Trade Explanation Drawer.
                                </p>
                                <div className="overflow-x-auto">
                                    <table className="w-full text-left text-xs tabular-nums">
                                        <thead>
                                            <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                                <th className="py-2 pr-3">Instrument</th>
                                                <th className="py-2 pr-3">Direction</th>
                                                <th className="py-2 pr-3">Classification</th>
                                                <th className="py-2 pr-3">Strategy</th>
                                                <th className="py-2 pr-3">Entry / Exit</th>
                                                <th className="py-2 pr-3">Exit Reason</th>
                                                <th className="py-2 text-right">Net Result</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {journalEntries.map((tr) => {
                                                const isInfra = Boolean(tr.after_exit?.infrastructure_test_trade);
                                                const isManual = Boolean(tr.after_exit?.manual_intervention_status || tr.after_exit?.manually_modified);
                                                const net = tr.after_exit?.net_realized_pnl ?? tr.after_exit?.realized_pnl;
                                                return (
                                                    <tr
                                                        key={tr.journal_id}
                                                        onClick={() => setSelectedTrade(tr)}
                                                        className="border-b cursor-pointer hover:bg-[var(--bg-surface-2)]"
                                                        style={{ borderColor: 'var(--border-subtle)' }}
                                                    >
                                                        <td className="py-2.5 pr-3 font-bold">{tr.symbol}</td>
                                                        <td className="py-2.5 pr-3">
                                                            <StatusBadge label={tr.before_entry.intended_direction} tone={tr.before_entry.intended_direction === 'BUY' ? 'success' : 'error'} compact />
                                                        </td>
                                                        <td className="py-2.5 pr-3">
                                                            <div className="flex flex-wrap gap-1">
                                                                {isInfra ? (
                                                                    <StatusBadge label="Infrastructure Test (Not Strategy)" tone="warning" compact />
                                                                ) : (
                                                                    <StatusBadge label={tr.record_class.replace(/_/g, ' ')} tone="info" compact />
                                                                )}
                                                                {isManual && <StatusBadge label="Manual Override" tone="neutral" compact />}
                                                            </div>
                                                        </td>
                                                        <td className="py-2.5 pr-3 font-mono">{tr.before_entry.strategy_version}</td>
                                                        <td className="py-2.5 pr-3 font-mono">
                                                            {tr.before_entry.planned_entry ?? tr.before_entry.planned_entry_price ?? '—'} → {tr.after_exit?.actual_closing_price ?? tr.after_exit?.exit_price ?? 'Open'}
                                                        </td>
                                                        <td className="py-2.5 pr-3">
                                                            {tr.after_exit?.exit_reason ? tr.after_exit.exit_reason.replace(/_/g, ' ') : 'Open'}
                                                        </td>
                                                        <td
                                                            className="py-2.5 text-right font-mono font-bold"
                                                            style={{ color: Number(net ?? 0) >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                                        >
                                                            {formatMoney(net, true)}
                                                        </td>
                                                    </tr>
                                                );
                                            })}
                                        </tbody>
                                    </table>
                                </div>
                            </div>
                        )
                    )}

                    {tab === 'decisions' && (
                        <div className="space-y-3 text-xs">
                            <div className="cf-card-soft p-3.5">
                                <div className="font-bold" style={{ color: 'var(--text-primary)' }}>Current AI Trader Posture</div>
                                <p className="mt-1 mb-0" style={{ color: 'var(--text-secondary)' }}>
                                    {v21?.controls?.auto_trading?.primary_reason ?? 'No validated XAUUSD strategy is currently available.'} Completed bars are observed passively with zero broker orders permitted.
                                </p>
                            </div>
                            {recentDecisions.length === 0 ? (
                                <p className="text-xs m-0" style={{ color: 'var(--text-muted)' }}>
                                    No live autonomous entry decisions have been evaluated in the current session.
                                </p>
                            ) : (
                                <div className="space-y-2">
                                    {recentDecisions.map((d, i) => (
                                        <div key={i} className="cf-card-soft p-3 flex items-center justify-between gap-2">
                                            <div>
                                                <div className="font-bold">{String(d.decision ?? d.action ?? 'Evaluated')}</div>
                                                <div style={{ color: 'var(--text-muted)' }}>{String(d.reason ?? '')}</div>
                                            </div>
                                            <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                {String(d.evaluated_at_utc ?? '').slice(0, 19)}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    )}

                    {tab === 'orders' && (
                        <EmptyState
                            icon={<IconShield size={20} />}
                            title={`${v19?.mql5_bridge?.pending_orders_count ?? 0} pending broker orders`}
                            description="CONFLUENCE AI enforces fail-closed execution permissions. No pending orders are active on MetaTrader 5."
                        />
                    )}

                    {tab === 'risk' && (
                        <div className="space-y-3 text-xs">
                            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                                {[
                                    ['Allocated Strategy Capital', formatMoney(v21?.account_management?.allocated_strategy_budget_usd ?? 10000)],
                                    ['Risk per Trade Limit', `${v21?.account_management?.risk_per_trade_pct ?? riskDefaults?.risk_per_position_pct ?? 0.5}%`],
                                    ['Daily Loss Limit', `${riskDefaults?.daily_loss_limit_pct ?? 2.0}%`],
                                    ['Peak Drawdown Halt', `${riskDefaults?.peak_session_drawdown_limit_pct ?? 5.0}%`],
                                ].map(([k, v]) => (
                                    <div key={k} className="cf-card-soft p-3">
                                        <div style={{ color: 'var(--text-muted)' }}>{k}</div>
                                        <div className="mt-1 text-base font-extrabold tabular-nums" style={{ color: 'var(--text-primary)' }}>{v}</div>
                                    </div>
                                ))}
                            </div>
                            {feasibility && (
                                <div
                                    className="rounded-xl border p-3.5"
                                    style={{
                                        background: feasibility.trade_available ? 'var(--success-bg)' : 'var(--warning-bg)',
                                        borderColor: feasibility.trade_available ? 'var(--success-border)' : 'var(--warning-border)',
                                        color: feasibility.trade_available ? 'var(--success)' : 'var(--warning)',
                                    }}
                                >
                                    <strong>{feasibility.user_title}: </strong>
                                    <span>{feasibility.user_message}</span>
                                </div>
                            )}
                            {uiMode === 'advanced' && (
                                <div className="cf-card-soft p-3 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                    Max spread: {riskDefaults?.max_spread_points ?? 80} pts · Max open positions: {riskDefaults?.max_open_positions ?? riskDefaults?.max_concurrent_ai_positions ?? 1} · Lot floor: 0.01 (never rounded upward)
                                </div>
                            )}
                        </div>
                    )}
                </div>
            </section>

            {/* Position Technical Details Drawer */}
            {selectedPosition && (
                <div className="fixed inset-0 z-50 flex justify-end" style={{ background: 'rgba(14,24,19,0.48)' }} role="dialog" aria-modal="true" aria-label="Position details">
                    <button type="button" aria-label="Close position details" className="flex-1" onClick={() => setSelectedPosition(null)} />
                    <div className="h-full w-full max-w-md overflow-y-auto border-l p-5" style={{ background: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}>
                        <div className="flex items-center justify-between">
                            <h2 className="font-editorial text-xl m-0">{selectedPosition.symbol} Position Details</h2>
                            <button type="button" onClick={() => setSelectedPosition(null)} className="cf-btn cf-btn-outline text-xs py-1 min-h-0">Close</button>
                        </div>
                        <div className="mt-4 space-y-2 text-xs font-mono">
                            <div>Position Ticket: {selectedPosition.position_ticket}</div>
                            <div>Position ID: {selectedPosition.position_identifier ?? '—'}</div>
                            <div>Order Ticket: {selectedPosition.order_ticket ?? '—'}</div>
                            <div>Deal Ticket: {selectedPosition.deal_ticket ?? '—'}</div>
                            <div>Intent ID: {selectedPosition.intent_id}</div>
                            <div>Ownership: {selectedPosition.ownership}</div>
                        </div>
                    </div>
                </div>
            )}

            <TradeExplanationDrawer entry={selectedTrade} onClose={() => setSelectedTrade(null)} />
        </div>
    );
}
