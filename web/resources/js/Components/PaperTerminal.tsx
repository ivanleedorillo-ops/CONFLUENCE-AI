import { TrainingResults, type Study } from './TrainingResults';
import React, { useEffect, useState } from 'react';
import axios from 'axios';
import type { LabAndWorkerState } from './ExperimentationLab';
import type { AdaptiveResearchOverviewState } from './AdaptiveResearchCenter';

type Bar = { ms: number; open: number; high: number; low: number; close: number; spread: number };
type Position = {
    side: number;
    lots: number;
    remaining: number;
    entry: number;
    entry_ms: number;
    stop: number;
    target: number;
    current: number;
    current_r: number;
    unrealized: number;
};
type Trade = Position & { net: number; realized_r: number; classification: string; reason: string; trade_id: number };
type Account = {
    session: string;
    entries?: number;
    chart?: Bar[];
    last_received?: number;
    ended_ms?: number;
    observations?: number;
    events?: number;
    quarantined?: number;
    elapsed_ns?: number;
    balance: number;
    equity: number;
    realized: number;
    unrealized: number;
    costs: number;
    dd: number;
    max_dd: number;
    losses: number;
    available: number;
    positions: Position[];
    freeze: number;
    last?: { ms: number };
    halt?: string;
    policy: {
        version: string;
        currency: string;
        risk: number;
        daily: number;
        weekly: number;
        drawdown: number;
        balance: number;
        duration: number;
        entries: number;
    };
    rejected: Record<string, number>;
    margins: Record<string, number>;
    last_ai?: { decision: string; evidence: string };
    pending?: unknown;
};
type Sample = {
    bid: number;
    ask: number;
    ms: number;
    received: number;
    age_ms: number;
    clock?: { normalized_utc: string | null; policy: string; uncertainty_ms: number | null };
};
type Data = {
    study?: Study;
    treatment?: Record<string, number>;
    worker?: string;
    candidate?: string;
    last_sample?: Sample;
    account?: Account;
    market?: {
        ended?: number;
        connected?: boolean;
        session?: string;
        status: string;
        warnings: string[];
        frames: Record<string, Bar[]>;
        samples: Sample[];
        quarantined_frames?: Record<string, Bar[]>;
        spec?: Record<string, number>;
    };
    curve: { equity: number; dd: number }[];
    trades: Trade[];
    sessions: { id: string; source: string; version: string }[];
};

const fmt = (x?: number | null, n = 2) =>
    x != null && Number.isFinite(x)
        ? x.toLocaleString('en-US', { minimumFractionDigits: n, maximumFractionDigits: n })
        : '—';
const field = 'rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100';
function Panel({ title, children }: { title: string; children: React.ReactNode }) {
    return (
        <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <h3 className="mb-3 text-sm font-semibold text-slate-100">{title}</h3>
            {children}
        </section>
    );
}
function Stats({ items }: { items: Record<string, React.ReactNode> }) {
    return (
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {Object.entries(items).map(([k, v]) => (
                <div key={k}>
                    <dt className="text-slate-400">{k}</dt>
                    <dd className="mt-1 break-words font-mono text-sm text-slate-100">{v ?? '—'}</dd>
                </div>
            ))}
        </dl>
    );
}
function Curve({ xs, color }: { xs: number[]; color: string }) {
    if (!xs.length) return null;
    const lo = Math.min(...xs),
        range = Math.max(...xs) - lo || 1;
    return (
        <svg viewBox="0 0 500 54" className="mt-1 w-full bg-slate-950">
            <polyline
                stroke={color}
                fill="none"
                strokeWidth="1.5"
                points={xs
                    .map((x, i) => [(i * 500) / (xs.length - 1 || 1), 49 - (44 * (x - lo)) / range].join(','))
                    .join(' ')}
            />
        </svg>
    );
}
function Chart({ bars, positions }: { bars: Bar[]; positions: Position[] }) {
    if (!bars.length)
        return <div className="grid h-52 place-items-center text-slate-400">No completed bars received</div>;
    const levels = positions.flatMap((p) => [p.entry, p.stop, p.target]);
    const lo = Math.min(...bars.map((b) => b.low), ...levels),
        hi = Math.max(...bars.map((b) => b.high), ...levels);
    const y = (v: number) => 256 - ((v - lo) * 236) / (hi - lo || 1),
        w = 700 / bars.length;
    return (
        <svg
            className="my-4 w-full rounded-lg bg-slate-950"
            viewBox="0 0 800 310"
            role="img"
            aria-label="Completed bid candles and open virtual levels"
        >
            {[0, 0.25, 0.5, 0.75, 1].map((f) => {
                const v = lo + f * (hi - lo);
                return (
                    <g key={f}>
                        <line x2="704" y1={y(v)} y2={y(v)} stroke="#1e293b" />
                        <text x="714" y={y(v) + 4} fill="#94a3b8" fontSize="13">
                            {fmt(v)}
                        </text>
                    </g>
                );
            })}
            {bars.map((b, i) => {
                const c = b.close >= b.open ? '#2dd4bf' : '#fb7185';
                return (
                    <g key={b.ms} transform={'translate(' + w * (i + 0.5) + ' 0)'}>
                        <title>
                            {new Date(b.ms).toISOString()} · {b.open} / {b.high} / {b.low} / {b.close} · {b.spread} pts
                        </title>
                        <line y1={y(b.high)} y2={y(b.low)} stroke={c} />
                        <rect
                            x={-w * 0.32}
                            width={w * 0.64}
                            y={y(Math.max(b.open, b.close))}
                            height={Math.max(1, Math.abs(y(b.close) - y(b.open)))}
                            fill={c}
                        />
                        {i % 16 === 0 && (
                            <text y="290" fontSize="12" fill="#94a3b8">
                                {new Date(b.ms).toISOString().slice(5, 16).replace('T', ' ')}
                            </text>
                        )}
                    </g>
                );
            })}
            {levels.map((v, i) => (
                <line
                    key={i}
                    x2="700"
                    y1={y(v)}
                    y2={y(v)}
                    stroke={['#22d3ee', '#fb7185', '#34d399'][i % 3]}
                    strokeDasharray="5 4"
                />
            ))}
        </svg>
    );
}
export function PaperTerminal({
    lab,
    research,
}: {
    lab: LabAndWorkerState;
    research?: AdaptiveResearchOverviewState | null;
}) {
    const [data, set] = useState<Data>(),
        [tf, frame] = useState('M15'),
        [id, select] = useState(''),
        [error, status] = useState('');
    const [balance, fund] = useState(10000),
        [risk, size] = useState(0.5),
        [requested, stop] = useState('');
    useEffect(() => {
        let live = true,
            timer: number;
        async function poll() {
            try {
                const r = await axios.get<Data>('/api/paper', { params: { id }, timeout: 4000 });
                if (live) {
                    set(r.data);
                    status('');
                }
            } catch {
                if (live) status('Monitor unavailable · last values may be stale');
            } finally {
                if (live) timer = window.setTimeout(poll, 2000);
            }
        }
        void poll();
        return () => {
            live = false;
            window.clearTimeout(timer);
        };
    }, [id]);
    const a = data?.account,
        session = data?.sessions.find((x) => x.id === a?.session),
        replay = session?.source === 'replay',
        replayChart = replay && tf === 'M15' && !!a?.chart?.length,
        observing = session?.source === 'mt5-observation',
        m = observing && data?.market?.session !== a?.session ? undefined : data?.market,
        q = observing ? data?.last_sample : m?.samples.at(-1),
        spec = m?.spec,
        bars = replayChart ? (a?.chart ?? []) : (m?.quarantined_frames?.[tf] ?? m?.frames[tf] ?? []),
        trades = data?.trades ?? [];
    const stale = !q || Date.now() - q.received > 10000 || Date.now() < q.received;
    const active = observing && !a?.halt && m?.session === a?.session && m?.connected && !stale;
    const quarantine =
        !!m?.quarantined_frames || (a?.quarantined ?? 0) > 0 || (q != null && (q.age_ms < 0 || q.age_ms > 10000));
    const elapsed = a ? (a.ended_ms ? a.ended_ms - a.freeze : (a.elapsed_ns ?? 0) / 1e6) / 1000 : 0;
    const spread = q ? q.ask - q.bid : NaN;
    let atr = 0;
    bars.forEach((b, i) => {
        const prev = bars[i - 1]?.close ?? b.close;
        atr += (Math.max(b.high, prev) - Math.min(b.low, prev) - atr) / Math.min(i + 1, 14);
    });
    const m15 = m?.quarantined_frames?.M15 ?? m?.frames.M15 ?? [];
    let draftAtr = 0,
        count = 0;
    m15.forEach((bar, i) => {
        const last = m15[i - 1];
        if (!last || bar.ms - last.ms !== 900000) {
            count = 0;
            draftAtr = 0;
        }
        const prev = count ? last.close : bar.close;
        draftAtr += (Math.max(bar.high, prev) - Math.min(bar.low, prev) - draftAtr) / Math.min(++count, 14);
    });
    const perLot =
        !replayChart &&
        spec &&
        count >= 14 &&
        spread > 0 &&
        spread <= 0.5 &&
        String(spec.currency) === 'USD' &&
        spec.value > 0 &&
        spec.tick > 0 &&
        spec.value === spec.profit_value &&
        Math.abs(spec.contract * spec.tick - spec.value) < 1e-5 &&
        spec.step > 0 &&
        spec.minimum > 0 &&
        spec.maximum >= spec.minimum &&
        2.5 * draftAtr > spec.stop_distance + spread + 5 * spec.point
            ? ((2.5 * draftAtr + spread + 10 * spec.point) * spec.value) / spec.tick + 7
            : NaN;
    const budget = balance > 0 && risk >= 0 && risk <= 1 ? (balance * risk) / 100 : NaN;
    const lots = spec ? Math.floor(Math.min(spec.maximum, budget / perLot) / spec.step) * spec.step : NaN;
    const tokens = lab.worker.budget?.accounting,
        w = lab.worker,
        mem = research?.memory_summary,
        h = research?.hypothesis_ledger;
    const total = (f: (t: Trade) => number) => trades.reduce((s, t) => s + f(t), 0),
        wins = total((t) => Math.max(t.net, 0)),
        loss = total((t) => Math.max(-t.net, 0));

    const duration = (start: number) => fmt(((a?.last_received ?? a?.last?.ms ?? start) - start) / 60000, 1) + ' min';
    async function emergency() {
        if (!a) return;
        try {
            await axios.post('/research/paper/' + a.session + '/stop');
            stop(a.session);
        } catch {
            stop('failed');
        }
    }
    return (
        <div className="space-y-4 text-xs text-slate-300">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-cyan-800 bg-cyan-950/50 p-4">
                <div className="font-semibold tracking-wider text-cyan-300">
                    INTERNAL PAPER TRADING ONLY{' '}
                    <span className="ml-3 text-slate-200">REAL AND DEMO BROKER ORDERS DISABLED</span>
                </div>
                <select className={field} aria-label="Session" value={id} onChange={(e) => select(e.target.value)}>
                    <option value="">Latest session</option>
                    {data?.sessions.map((x) => (
                        <option key={x.id} value={x.id}>
                            {x.source} · {x.version} · {x.id.slice(0, 8)}
                        </option>
                    ))}
                </select>
            </div>
            {data?.study && <TrainingResults study={data.study} />}
            {error && (
                <p role="alert" className="text-rose-300">
                    {error}
                </p>
            )}
            <Panel
                title={
                    'Session overview · ' +
                    (replay ? 'REPLAY / ' : observing ? 'OBSERVATION_ONLY / ' : '') +
                    (a?.halt ?? a?.policy.version ?? 'Awaiting observation approval') +
                    ' · Virtual ' +
                    (a?.policy.currency ?? 'USD')
                }
            >
                <Stats
                    items={
                        observing
                            ? {
                                  'Virtual reference': fmt(a?.policy.balance),
                                  'Entry risk': '0%',
                                  'Entries / fills':
                                      (a?.entries ?? 0) + ' / ' + (trades.length + (a?.positions.length ?? 0)),
                                  Samples: a?.observations ?? 0,
                                  Accepted: a?.events ?? 0,
                                  Quarantined: a?.quarantined ?? 0,
                                  Elapsed: fmt(elapsed, 1) + ' s',
                                  Remaining: a?.halt
                                      ? 'Ended'
                                      : fmt(Math.max(0, (a?.policy.duration ?? 14400) - elapsed), 0) + ' s',
                                  Strategy: a?.policy.version,
                              }
                            : {
                                  Balance: fmt(a?.balance),
                                  Equity: fmt(a?.equity),
                                  'Realized P&L': fmt(a?.realized),
                                  'Open P&L': fmt(a?.unrealized),
                                  'Drawdown %': fmt(a?.dd),
                                  'Daily headroom': fmt(a?.margins.daily),
                                  Duration: a ? duration(a.freeze) : '—',
                                  Feed: m?.ended ? 'Snapshot · stopped' : stale ? 'Offline or stale' : m?.status,
                                  Strategy: a?.policy.version,
                              }
                    }
                />
            </Panel>
            <div className="grid gap-4 lg:grid-cols-[1.8fr_1fr]">
                <Panel title={replayChart ? 'XAUUSD / replay levels and bars' : 'XAUUSD / MT5 read-only'}>
                    <Stats
                        items={{
                            'MT5 connection':
                                active || (!observing && m?.connected && !stale)
                                    ? 'Connected'
                                    : m?.connected && !stale
                                      ? 'Separate monitor'
                                      : 'Disconnected',
                            'Receipt freshness': stale
                                ? 'Stale or unavailable'
                                : fmt((Date.now() - (q?.received ?? 0)) / 1000, 1) + ' s',
                            Integrity: quarantine
                                ? 'FEED_QUARANTINED'
                                : q?.clock?.normalized_utc
                                  ? 'Verified'
                                  : 'Unverified',
                            'Source epoch': q ? new Date(q.ms).toISOString() : null,
                            'Local receipt UTC': q ? new Date(q.received).toISOString() : null,
                            'Normalized UTC': q?.clock?.normalized_utc ?? 'Unverified',
                        }}
                    />
                    <div className="my-4 flex flex-wrap gap-1">
                        {['M1', 'M5', 'M15', 'H1', 'H4'].map((x) => (
                            <button
                                key={x}
                                className={field + (tf === x ? ' border-cyan-400 text-cyan-300' : '')}
                                onClick={() => frame(x)}
                            >
                                {x}
                            </button>
                        ))}
                    </div>
                    {!replayChart && <Stats items={{ Bid: fmt(q?.bid), Ask: fmt(q?.ask), Spread: fmt(spread) }} />}
                    {!replayChart && m?.quarantined_frames && (
                        <p className="mt-3 text-amber-300">
                            Quarantined · chart uses unverified terminal time. Excluded from session evidence.
                        </p>
                    )}
                    <Chart
                        bars={bars}
                        positions={replayChart || session?.source === 'mt5-observation' ? (a?.positions ?? []) : []}
                    />
                    <Stats
                        items={{
                            'ATR 14':
                                tf === 'M15' && !replayChart
                                    ? count >= 14
                                        ? fmt(draftAtr)
                                        : '—'
                                    : bars.length >= 14
                                      ? fmt(atr)
                                      : '—',
                            'SMA 20':
                                bars.length >= 20 ? fmt(bars.slice(-20).reduce((s, b) => s + b.close, 0) / 20) : '—',
                            'SMA 60':
                                bars.length >= 60 ? fmt(bars.slice(-60).reduce((s, b) => s + b.close, 0) / 60) : '—',
                        }}
                    />
                    <p className="mt-3 text-slate-400">
                        {q
                            ? 'Received ' +
                              new Date(q.received).toISOString() +
                              ' · ' +
                              new Date(q.received).toLocaleString('en-PH', { timeZone: 'Asia/Manila' }) +
                              ' PHT · clock difference ' +
                              fmt(-q.age_ms / 1000) +
                              ' s'
                            : 'Waiting for diagnostic sample'}
                    </p>
                    <p className="mt-2 text-amber-300">{m?.warnings.join(' · ')}</p>
                </Panel>
                <Panel title="Risk control · draft only">
                    <div className="mb-4 grid grid-cols-2 gap-2">
                        <label>
                            Virtual USD
                            <input
                                className={field + ' mt-1 w-full'}
                                type="number"
                                min="1"
                                list="balances"
                                value={balance}
                                onChange={(e) => fund(+e.target.value)}
                            />
                        </label>
                        <datalist id="balances">
                            {[100, 500, 1000, 2000, 5000, 10000].map((x) => (
                                <option key={x}>{x}</option>
                            ))}
                        </datalist>
                        <label>
                            Risk %
                            <input
                                className={field + ' mt-1 w-full'}
                                type="number"
                                min="0"
                                max="1"
                                step=".05"
                                value={risk}
                                onChange={(e) => size(+e.target.value)}
                            />
                        </label>
                    </div>
                    <Stats
                        items={{
                            'Draft USD': fmt(budget),
                            'Modeled lots': spec && lots >= spec.minimum ? fmt(lots, 3) : 'Blocked',
                            'Minimum loss': fmt(spec ? perLot * spec.minimum : null),
                            'Modeled risk': fmt(lots >= (spec?.minimum ?? Infinity) ? lots * perLot : null),
                            'Session available': fmt(observing ? 0 : a?.available),
                            'Daily %': a?.policy.daily ?? 2,
                            'Weekly %': a?.policy.weekly ?? 4,
                            'Session %': a?.policy.drawdown ?? 5,
                            'Loss streak': a?.losses,
                            Pending: a?.pending ? 1 : 0,
                            'Session risk %': a?.policy.risk,
                        }}
                    />
                    <p className="my-3 leading-relaxed text-slate-400">
                        Illustration only · M15 ATR × 2.5 · 5 points per side · $7 round trip per lot. Costs unverified.
                        Gaps can exceed planned loss.
                    </p>
                    <p className="text-amber-300">
                        {!Number.isFinite(budget)
                            ? 'Invalid draft'
                            : spec && lots < spec.minimum
                              ? 'INSUFFICIENT_RISK_BUDGET'
                              : !Number.isFinite(lots)
                                ? 'Missing verified sizing inputs'
                                : 'Illustrative size only'}
                        <br />
                        {quarantine ? 'FEED_QUARANTINED · ' : ''}
                        {stale ? 'Stale quote · ' : ''}
                        STRATEGY_NOT_VALIDATED · AWAITING_OPERATOR_APPROVAL
                    </p>
                    {Object.entries(a?.rejected ?? {}).map(([r, n]) => (
                        <p key={r}>
                            {r} × {n}
                        </p>
                    ))}
                    <button
                        disabled={!a || !!a.halt}
                        onClick={emergency}
                        className="mt-4 w-full rounded-md border border-rose-700 bg-rose-950 p-2 font-semibold text-rose-200 disabled:opacity-50"
                    >
                        {requested === 'failed'
                            ? 'Stop failed · retry'
                            : requested && requested === a?.session
                              ? 'Stop requested'
                              : 'Emergency stop'}
                    </button>
                </Panel>
            </div>
            <Panel title="Virtual positions">
                {!a?.positions.length
                    ? 'No open virtual positions'
                    : a.positions.map((p) => (
                          <Stats
                              key={p.entry_ms}
                              items={{
                                  Direction: p.side === 1 ? 'Long' : 'Short',
                                  Lots: p.remaining,
                                  Entry: fmt(p.entry),
                                  Mark: fmt(p.current),
                                  Stop: fmt(p.stop),
                                  Target: fmt(p.target),
                                  R: fmt(p.current_r),
                                  'Open P&L': fmt(p.unrealized),
                                  Age: duration(p.entry_ms),
                              }}
                          />
                      ))}
            </Panel>
            <div className="grid gap-4 lg:grid-cols-2">
                <Panel title="AI workforce">
                    <p className="mb-3 break-words text-amber-300">EXTERNAL_INFERENCE_DISABLED</p>
                    <Stats
                        items={{
                            Provider: !tokens
                                ? 'Unverified'
                                : !tokens.available_requests || !tokens.available_tokens
                                  ? 'Exhausted'
                                  : 'Forward AI off',
                            'UTC tokens': tokens?.confirmed_tokens,
                            Remaining: tokens?.available_tokens,
                            Decision: a?.last_ai?.decision,
                            Evidence: a?.last_ai?.evidence,
                            Task: w.state.current_stage,
                        }}
                    />
                    <div className="mt-3 flex flex-wrap gap-2">
                        {['Market', 'Strategy', 'Risk', 'Backtest', 'Coordinator'].map((x) => (
                            <span className={field} key={x}>
                                {x} · idle
                            </span>
                        ))}
                    </div>
                </Panel>
                <Panel title="Historical research laboratory">
                    <Stats
                        items={{
                            Worker: data?.worker ?? w.state.status,
                            Candidate: data?.candidate ?? 'STRATEGY_NOT_VALIDATED',
                            Queue: w.queue_depth,
                            Stage: w.state.current_stage,
                            Proposals: h?.pending_approval_count,
                            Versions: research?.strategy_lineage?.unique_strategy_specs,
                            Rejected: h?.counts_by_status.rejected ?? 0,
                        }}
                    />
                    {research?.strategy_lineage?.recent_edges.slice(0, 2).map((e) => (
                        <p key={e.lineage_edge_id} className="mt-2 truncate">
                            {e.mutation_type} · {e.child_strategy_id}
                        </p>
                    ))}
                </Panel>
                <Panel title="Learning center">
                    <Stats
                        items={{
                            Eligible: mem?.verified_hypothesis_eligible_count,
                            Quarantined: mem?.quarantined_count,
                            Reviews: trades.length,
                        }}
                    />
                    <div className="mt-3 text-slate-400">Eligible training memory by task</div>
                    <Stats
                        items={Object.fromEntries(
                            Object.entries(data?.treatment ?? {}).map(([task, n]) => [task.replace('_', ' '), n]),
                        )}
                    />
                    {!data?.treatment && <p>Audit unavailable</p>}
                    <p className="mt-3">{mem?.verified_in_sample_recent[0]?.summary}</p>
                    {trades.slice(0, 5).map((t) => (
                        <p className="mt-2" key={t.trade_id}>
                            #{t.trade_id} · {t.classification} / {t.reason} · {fmt(t.realized_r)}R
                        </p>
                    ))}
                    {Object.entries(research?.failure_taxonomy?.quantitative_weakness_counts ?? {})
                        .filter(([, n]) => n > 1)
                        .slice(0, 4)
                        .map(([k, n]) => (
                            <p key={k}>
                                {k} × {n}
                            </p>
                        ))}
                </Panel>
                {replay && (
                    <Panel title="Performance · selected session">
                        <Stats
                            items={{
                                'Win %': fmt((total((t) => Number(t.net > 0)) * 100) / trades.length),
                                'Profit factor': loss ? fmt(wins / loss) : '—',
                                'Average R': fmt(total((t) => t.realized_r) / trades.length),
                                Expectancy: fmt((wins - loss) / trades.length),
                                Costs: fmt(a?.costs),
                                'vs cash': fmt(a ? a.equity - a.policy.balance : null),
                            }}
                        />
                        <p className="mt-3">Equity / drawdown % · last 600 events</p>
                        <Curve xs={data?.curve.map((x) => x.equity) ?? []} color="#22d3ee" />
                        <Curve xs={data?.curve.map((x) => x.dd) ?? []} color="#fb7185" />
                    </Panel>
                )}
            </div>
        </div>
    );
}
