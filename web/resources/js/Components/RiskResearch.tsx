import React, { useEffect, useState } from 'react';
import type { Study } from './TrainingResults';

export type ResearchSnapshot = {
    study?: Study;
    proposals?: { id: string; experiment: string; count: number; status: string; hypothesis: string }[];
    account?: {
        equity: number;
        daily: number;
        weekly: number;
        dd: number;
        losses: number;
        open_risk?: number;
        available: number;
        policy: { risk: number; currency: string };
        rejected: Record<string, number>;
        halt?: string;
    };
};

const money = (n?: number) => (n != null && Number.isFinite(n) ? n.toFixed(2) : '—');

export function RiskResearch({ data }: { data?: ResearchSnapshot }) {
    const [balance, setBalance] = useState(10000);
    const [risk, setRisk] = useState(0.5);
    const [distance, setDistance] = useState(2);
    const [target, setTarget] = useState(2);
    const [stress, setStress] = useState(false);
    const a = data?.account;
    const study = data?.study;
    const budget = (balance * risk) / 100;
    const loss = distance * 100 + 37;
    const steps = Math.min(10000, Math.floor((budget * 100) / loss));
    const valid =
        balance > 0 &&
        risk > 0 &&
        risk <= (stress ? 5 : 1) &&
        distance >= 0.3 &&
        Number.isFinite(loss) &&
        Number.isFinite(budget) &&
        distance * target * 100 > 37;
    const feasible = valid && steps >= 1 && (steps * loss) / 100 <= budget;
    const reason = !valid
        ? risk === 0
            ? 'Observation only'
            : 'Invalid budget, stop or target'
        : feasible
          ? 'Minimum lot feasible'
          : 'NO_TRADE_INSUFFICIENT_RISK_BUDGET';
    const items = [
        ['Virtual equity ' + (a?.policy?.currency ?? ''), money(a?.equity)],
        ['Session risk %', money(a?.policy?.risk)],
        ['Open risk', money(a?.open_risk ?? (a?.policy?.risk === 0 ? 0 : undefined))],
        ['Available risk', money(a && (a.halt || !a.policy?.risk) ? 0 : a?.available)],
        ['Daily loss %', money(a?.daily ? Math.max(0, 100 * (1 - a.equity / a.daily)) : undefined)],
        ['Weekly loss %', money(a?.weekly ? Math.max(0, 100 * (1 - a.equity / a.weekly)) : undefined)],
        ['Drawdown %', money(a?.dd)],
        ['Consecutive losses', a?.losses ?? '—'],
    ];
    const draft = [
        ['Budget USD', money(budget)],
        ['Loss per lot USD', money(loss)],
        ['Minimum loss USD', money(loss / 100)],
        ['Rounded lots', feasible ? money(steps / 100) : 'Blocked'],
        ['Planned risk USD', feasible ? money((steps * loss) / 100) : '—'],
        ['Gross R:R', valid ? money(target) : '—'],
        ['Net R:R', valid ? money((distance * target * 100 - 37) / loss) : '—'],
    ];
    const input = 'mt-1 block w-full rounded border border-slate-700 bg-slate-950 p-2 text-slate-100';
    return (
        <div className="space-y-3 text-xs text-slate-300">
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {items.map(([label, value]) => (
                    <div key={label}>
                        <dt className="text-slate-400">{label}</dt>
                        <dd className="text-sm font-medium text-white">{value}</dd>
                    </div>
                ))}
            </dl>
            <p className="text-amber-300">
                Market clock unverified · Feed quarantined · {a?.halt ?? 'Entries disabled'}
            </p>
            {Object.entries(a?.rejected ?? {}).map(([reason, n]) => (
                <p className="break-words" key={reason}>
                    {reason} × {n}
                </p>
            ))}
            <h3 className="text-sm font-semibold text-cyan-200">Virtual position sizing preview</h3>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <label>
                    Virtual USD
                    <input
                        className={input}
                        type="number"
                        min="0"
                        list="balances"
                        value={balance}
                        onChange={(e) => setBalance(+e.target.value)}
                    />
                </label>
                <datalist id="balances">
                    {[100, 500, 1000, 2000, 5000, 10000].map((x) => (
                        <option key={x} value={x} />
                    ))}
                </datalist>
                <label>
                    Risk %
                    <input
                        className={input}
                        type="number"
                        min="0"
                        max={stress ? 5 : 1}
                        step=".05"
                        value={risk}
                        onChange={(e) => setRisk(+e.target.value)}
                    />
                </label>
                <label>
                    Stop distance
                    <input
                        className={input}
                        type="number"
                        min=".30"
                        step=".01"
                        value={distance}
                        onChange={(e) => setDistance(+e.target.value)}
                    />
                </label>
                <label>
                    Target R
                    <select className={input} value={target} onChange={(e) => setTarget(+e.target.value)}>
                        {[1, 1.5, 2, 3].map((n) => (
                            <option key={n}>{n}</option>
                        ))}
                    </select>
                </label>
            </div>
            <label className="flex items-center gap-2">
                <input type="checkbox" checked={stress} onChange={(e) => setStress(e.target.checked)} />
                Stress test · 5% aggregate ceiling
            </label>
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {draft.map(([label, value]) => (
                    <div key={label}>
                        <dt className="text-slate-400">{label}</dt>
                        <dd className="text-sm text-white">{value}</dd>
                    </div>
                ))}
            </dl>
            <p className="break-words text-amber-300">{reason}</p>
            <p className="leading-relaxed text-slate-400">
                Synthetic XAUUSD · 100 oz per lot · 0.01 step and minimum · 100 maximum · 0.20 spread · 0.05 slippage
                per side · USD 7 round trip. Fresh account, no open risk. Gaps can exceed the planned loss.
            </p>
            <h3 className="font-semibold text-cyan-200">Execution parity</h3>
            <p>
                Protected M15 crossover · historical and paper replay share completed bars. Forward execution blocked.
            </p>
            <p>Replay exits · fixed or ATR stop, 1–3R target, ATR trail, 16 bars, prior ten bars.</p>
            <p>Proposal only · matched legacy stop comparison and regime filter.</p>
            {study?.selected && (
                <p className="text-amber-200">
                    Provisional · {study.outcome} · #{study.selected.candidate} · passive excess USD{' '}
                    {money(study.selected.excess)}
                    {' · '}
                    {study.rows.filter((r) => r.excess > 0).length}/{study.rows.length} beat passive
                </p>
            )}
            <h3 className="font-semibold text-cyan-200">Frozen experiments · awaiting approval</h3>
            {data?.proposals?.length ? (
                data.proposals.map((p) => (
                    <p key={p.id} title={p.id}>
                        {p.experiment} · {p.count} arms · {p.hypothesis}
                    </p>
                ))
            ) : (
                <p>No verified proposals loaded</p>
            )}
        </div>
    );
}

export function ResearchRiskPanel() {
    const [data, setData] = useState<ResearchSnapshot>();
    const [error, setError] = useState(false);
    useEffect(() => {
        const controller = new AbortController();
        fetch('/api/paper', { signal: controller.signal })
            .then((response) => {
                if (!response.ok) throw new Error();
                return response.json();
            })
            .then(setData)
            .catch(() => {
                if (!controller.signal.aborted) setError(true);
            });
        return () => controller.abort();
    }, []);
    return (
        <section className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
            <p className="mb-3 text-xs font-semibold text-cyan-300">
                INTERNAL PAPER TRADING ONLY · REAL AND DEMO BROKER ORDERS DISABLED
            </p>
            {error && <p role="alert">Paper snapshot unavailable</p>}
            <RiskResearch data={data} />
        </section>
    );
}
