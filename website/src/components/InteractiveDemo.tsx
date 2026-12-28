import React, { useMemo, useState } from 'react';

interface SynthBar {
  label: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

const SYNTHETIC_BARS: SynthBar[] = (() => {
  const deltas = [
    1.8, -1.1, 2.2, 1.4, -2.0, -0.9, 2.5, 1.3, -1.6, 2.1, -2.4, 1.2,
    2.0, 0.9, -1.7, -1.5, 1.4, 2.3, 1.6, -1.3, -2.1, 0.8, 2.4, 1.5,
    -1.1, -1.8, 1.9, 1.2, -2.2, 1.6,
  ];
  let p = 2630.0;
  return deltas.map((d, i) => {
    const o = Number(p.toFixed(2));
    const c = Number((p + d).toFixed(2));
    const h = Number((Math.max(o, c) + 0.85 + (i % 3) * 0.35).toFixed(2));
    const l = Number((Math.min(o, c) - 0.75 - ((i + 1) % 3) * 0.3).toFixed(2));
    p = c;
    return { label: `Bar ${String(i + 1).padStart(2, '0')}`, open: o, high: h, low: l, close: c };
  });
})();

const LIFECYCLE_STAGES = [
  { stage: '1. Hypothesis', state: 'Research', note: 'Falsifiable mechanism with explicit disconfirmation criteria.' },
  { stage: '2. Backtest Candidate', state: 'Deterministic', note: 'Approved template evaluated chronologically on training + validation.' },
  { stage: '3. Cost & OOS Audit', state: 'Evidence Guard', note: 'Tested across 1x–3x transaction costs and passive benchmark excess.' },
  { stage: '4. Paper Replay', state: 'Isolated Local', note: 'Completed-bar replay verifying risk sizing and restart recovery.' },
  { stage: '5. MT5 Observation', state: 'Read-Only', note: 'Live quote and spread tracking with InpExecutionEnabled = false.' },
  { stage: '6. Shadow Mode', state: 'Simulated', note: 'Live deterministic signal logging without submitting broker orders.' },
  { stage: '7. Demo Candidate', state: 'Operator Gate', note: 'Requires 9 pre-grant gates + explicit operator review; zero auto-promotion.' },
  { stage: '8. Authorized Demo', state: 'Time-Limited', note: 'Account/boot-bound single-session grant; real-money permanently prohibited.' },
];

export const InteractiveDemo: React.FC = () => {
  const [tab, setTab] = useState<'risk' | 'chart' | 'lifecycle'>('risk');
  const [hoverIdx, setHoverIdx] = useState<number>(SYNTHETIC_BARS.length - 1);

  // Deterministic Position Sizing preview (mirrors engine/execution/risk_gate.py!)
  const [allocatedUsd, setAllocatedUsd] = useState(10000);
  const [riskPct, setRiskPct] = useState(0.5);
  const [stopDistance, setStopDistance] = useState(15);
  const [spreadPts, setSpreadPts] = useState(15);

  const sizing = useMemo(() => {
    const safeAlloc = Math.max(100, Math.min(100000, Number(allocatedUsd) || 1000));
    const safeRiskPct = Math.max(0.05, Math.min(1.0, Number(riskPct) || 0.25));
    const safeStop = Math.max(0.5, Number(stopDistance) || 10);
    const safeSpread = Math.max(0, Number(spreadPts) || 15);
    const cashRiskCap = safeAlloc * (safeRiskPct / 100);
    // XAUUSD: contract_size = 100 oz/lot, $100 per $1 move per 1.00 lot + spread ($1/pt per lot) + $7 RT commission
    const costPerLot = safeStop * 100 + safeSpread * 1.0 + 7.0;
    const rawLots = cashRiskCap / costPerLot;
    // Strict floor to 0.01 lot step (NEVER rounds up to volume_min!)
    const flooredLots = Math.floor(rawLots * 100) / 100;
    const rejected = flooredLots < 0.01;
    const plannedRisk = rejected ? 0 : flooredLots * costPerLot;
    return {
      cashRiskCap,
      costPerLot,
      rawLots,
      flooredLots,
      rejected,
      plannedRisk,
    };
  }, [allocatedUsd, riskPct, stopDistance, spreadPts]);

  // SVG chart bounds
  const W = 760;
  const H = 260;
  const padL = 16;
  const padR = 64;
  const padT = 18;
  const padB = 28;
  const minP = Math.min(...SYNTHETIC_BARS.map((b) => b.low));
  const maxP = Math.max(...SYNTHETIC_BARS.map((b) => b.high));
  const span = Math.max(maxP - minP, 1);
  const stepX = (W - padL - padR) / SYNTHETIC_BARS.length;
  const yOf = (p: number) => padT + ((maxP - p) / span) * (H - padT - padB);
  const activeBar = SYNTHETIC_BARS[hoverIdx] ?? SYNTHETIC_BARS[SYNTHETIC_BARS.length - 1];

  return (
    <div className="card" style={{ padding: '1.6rem' }}>
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '0.85rem',
          marginBottom: '1.25rem',
        }}
      >
        <div className="segmented" role="tablist" aria-label="Interactive synthetic demonstrations">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'risk'}
            className="seg-btn"
            onClick={() => setTab('risk')}
          >
            Deterministic Risk Sizing
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'chart'}
            className="seg-btn"
            onClick={() => setTab('chart')}
          >
            Synthetic Candlestick Inspector
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'lifecycle'}
            className="seg-btn"
            onClick={() => setTab('lifecycle')}
          >
            8-Stage Strategy Lifecycle
          </button>
        </div>
        <span className="badge badge-warning">Synthetic Public Demo · Zero Broker Connection</span>
      </div>

      {tab === 'risk' && (
        <div className="grid-2" style={{ alignItems: 'start' }}>
          <div className="card-soft" style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '0.85rem' }}>
            <div>
              <label className="field-label" htmlFor="demo-alloc">
                Allocated Cap (USD)
              </label>
              <input
                id="demo-alloc"
                type="number"
                className="input"
                min={100}
                max={100000}
                step={500}
                value={allocatedUsd}
                onChange={(e) => setAllocatedUsd(Number(e.target.value))}
              />
            </div>
            <div>
              <label className="field-label" htmlFor="demo-risk">
                Risk / Trade (≤ 1.0%)
              </label>
              <input
                id="demo-risk"
                type="number"
                className="input"
                min={0.05}
                max={1.0}
                step={0.05}
                value={riskPct}
                onChange={(e) => setRiskPct(Number(e.target.value))}
              />
            </div>
            <div>
              <label className="field-label" htmlFor="demo-stop">
                Stop Distance ($/oz)
              </label>
              <input
                id="demo-stop"
                type="number"
                className="input"
                min={1}
                max={200}
                step={1}
                value={stopDistance}
                onChange={(e) => setStopDistance(Number(e.target.value))}
              />
            </div>
            <div>
              <label className="field-label" htmlFor="demo-spread">
                Spread (points)
              </label>
              <input
                id="demo-spread"
                type="number"
                className="input"
                min={0}
                max={100}
                step={1}
                value={spreadPts}
                onChange={(e) => setSpreadPts(Number(e.target.value))}
              />
            </div>
            <p style={{ gridColumn: '1 / -1', margin: 0, fontSize: '0.8rem', color: 'var(--text-muted)' }}>
              Try setting <strong>Allocated Cap = 1000</strong> and <strong>Stop Distance = 20</strong> to see strict{' '}
              <code>NO TRADE</code> rejection when <code>0.01</code> lots exceeds your cash risk budget.
            </p>
          </div>

          <div className="card-soft" style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
              <strong style={{ fontSize: '0.88rem' }}>Deterministic Risk Gate Decision</strong>
              <span className={`badge ${sizing.rejected ? 'badge-warning' : 'badge-success'}`}>
                {sizing.rejected ? 'NO TRADE (Budget Too Small for 0.01 lot)' : `APPROVED: ${sizing.flooredLots.toFixed(2)} lots`}
              </span>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '0.65rem', fontSize: '0.84rem' }}>
              <div>
                <div style={{ color: 'var(--text-muted)', fontSize: '0.74rem' }}>Authorized Risk Budget</div>
                <div className="font-mono" style={{ fontWeight: 700 }}>${sizing.cashRiskCap.toFixed(2)}</div>
              </div>
              <div>
                <div style={{ color: 'var(--text-muted)', fontSize: '0.74rem' }}>Worst-Case Cost / 1.00 Lot</div>
                <div className="font-mono" style={{ fontWeight: 700 }}>${sizing.costPerLot.toFixed(2)}</div>
              </div>
              <div>
                <div style={{ color: 'var(--text-muted)', fontSize: '0.74rem' }}>Raw → Strictly Floored Lots</div>
                <div className="font-mono" style={{ fontWeight: 700 }}>
                  {sizing.rawLots.toFixed(4)} → {sizing.flooredLots.toFixed(2)}
                </div>
              </div>
              <div>
                <div style={{ color: 'var(--text-muted)', fontSize: '0.74rem' }}>Planned Cash Risk (w/ Costs)</div>
                <div className="font-mono" style={{ fontWeight: 700 }}>${sizing.plannedRisk.toFixed(2)}</div>
              </div>
            </div>
            <p style={{ margin: 0, fontSize: '0.78rem', color: 'var(--text-muted)' }}>
              Mirrors <code>engine/execution/risk_gate.py</code>: never rounds up to <code>volume_min</code>, enforces a
              maximum 1.0% ceiling on allocated strategy capital, and treats stop-losses as protective (not gap-immune).
            </p>
          </div>
        </div>
      )}

      {tab === 'chart' && (
        <div>
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              justifyContent: 'space-between',
              gap: '0.5rem',
              marginBottom: '0.75rem',
              fontSize: '0.82rem',
            }}
          >
            <strong>SYN-XAUUSD · Synthetic M15 Series (Illustrative Only)</strong>
            <span className="font-mono" style={{ color: 'var(--text-muted)' }}>
              {activeBar.label} · O {activeBar.open.toFixed(2)} · H {activeBar.high.toFixed(2)} · L {activeBar.low.toFixed(2)} · C{' '}
              <strong style={{ color: activeBar.close >= activeBar.open ? 'var(--chart-bull)' : 'var(--chart-bear)' }}>
                {activeBar.close.toFixed(2)}
              </strong>
            </span>
          </div>
          <div className="card-soft" style={{ padding: '0.75rem', overflowX: 'auto' }}>
            <svg
              viewBox={`0 0 ${W} ${H}`}
              width="100%"
              role="img"
              aria-label="Interactive synthetic candlestick illustration"
              style={{ display: 'block', minWidth: '520px' }}
              onMouseLeave={() => setHoverIdx(SYNTHETIC_BARS.length - 1)}
            >
              {[0, 0.5, 1].map((f) => {
                const p = maxP - f * span;
                const y = yOf(p);
                return (
                  <g key={f}>
                    <line x1={padL} x2={W - padR} y1={y} y2={y} stroke="var(--border-subtle)" strokeDasharray="3 4" />
                    <text x={W - padR + 8} y={y + 4} fontSize="10.5" fill="var(--text-muted)" className="font-mono">
                      {p.toFixed(2)}
                    </text>
                  </g>
                );
              })}

              {SYNTHETIC_BARS.map((b, idx) => {
                const cx = padL + idx * stepX + stepX / 2;
                const bull = b.close >= b.open;
                const col = bull ? 'var(--chart-bull)' : 'var(--chart-bear)';
                const top = yOf(Math.max(b.open, b.close));
                const bot = yOf(Math.min(b.open, b.close));
                const isHover = idx === hoverIdx;
                return (
                  <g
                    key={b.label}
                    onMouseEnter={() => setHoverIdx(idx)}
                    style={{ cursor: 'crosshair' }}
                  >
                    <rect
                      x={padL + idx * stepX}
                      y={padT}
                      width={stepX}
                      height={H - padT - padB}
                      fill={isHover ? 'var(--accent-soft)' : 'transparent'}
                      opacity={isHover ? 0.45 : 0}
                    />
                    <line x1={cx} x2={cx} y1={yOf(b.high)} y2={yOf(b.low)} stroke={col} strokeWidth="1.6" />
                    <rect
                      x={cx - 5.5}
                      y={top}
                      width={11}
                      height={Math.max(2, bot - top)}
                      rx="1.5"
                      fill={col}
                    />
                  </g>
                );
              })}
            </svg>
          </div>
          <p style={{ margin: '0.65rem 0 0', fontSize: '0.78rem', color: 'var(--text-muted)' }}>
            Hover over candles to inspect OHLC values. Data shown here is 100% deterministic synthetic math generated in the browser — never live market quotes.
          </p>
        </div>
      )}

      {tab === 'lifecycle' && (
        <div className="grid-4">
          {LIFECYCLE_STAGES.map((item) => (
            <div key={item.stage} className="card-soft">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.4rem', marginBottom: '0.4rem' }}>
                <strong style={{ fontSize: '0.84rem' }}>{item.stage}</strong>
                <span className="badge badge-brand" style={{ fontSize: '0.66rem', padding: '0.15rem 0.45rem' }}>
                  {item.state}
                </span>
              </div>
              <p style={{ margin: 0, fontSize: '0.8rem', color: 'var(--text-secondary)' }}>{item.note}</p>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
