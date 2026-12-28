import React, { useState } from 'react';
import { AGENT_ROLES } from '../data';

export const FiveAgentShowcase: React.FC = () => {
  const [selectedId, setSelectedId] = useState<string>(AGENT_ROLES[0].id);
  const active = AGENT_ROLES.find((a) => a.id === selectedId) ?? AGENT_ROLES[0];

  return (
    <div className="card" style={{ padding: '1.6rem' }}>
      <div
        role="tablist"
        aria-label="CONFLUENCE AI research pipeline stages"
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
          gap: '0.65rem',
          marginBottom: '1.25rem',
        }}
      >
        {AGENT_ROLES.map((role) => {
          const isSelected = role.id === active.id;
          return (
            <button
              key={role.id}
              type="button"
              role="tab"
              aria-selected={isSelected}
              onClick={() => setSelectedId(role.id)}
              style={{
                textAlign: 'left',
                padding: '0.85rem',
                borderRadius: '12px',
                border: `1.5px solid ${isSelected ? 'var(--accent)' : 'var(--border-subtle)'}`,
                background: isSelected ? 'var(--accent-soft)' : 'var(--bg-surface-2)',
                color: 'var(--text-primary)',
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              <div className="font-mono" style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--accent)' }}>
                STAGE {role.step}
              </div>
              <div style={{ fontWeight: 700, fontSize: '0.88rem', marginTop: '0.2rem' }}>{role.name}</div>
              <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)', marginTop: '0.2rem' }}>{role.focus}</div>
            </button>
          );
        })}
      </div>

      <div className="card-soft" style={{ padding: '1.25rem' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', marginBottom: '0.85rem' }}>
          <h3 className="font-editorial" style={{ margin: 0, fontSize: '1.45rem' }}>
            {active.step}. {active.name}
          </h3>
          <span className="badge badge-info">Zero Direct Broker API Access</span>
        </div>
        <div className="grid-3">
          <div>
            <div className="field-label">Authoritative Inputs</div>
            <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{active.inputs}</p>
          </div>
          <div>
            <div className="field-label">Structured Output</div>
            <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{active.outputs}</p>
          </div>
          <div>
            <div className="field-label">Enforced Safeguard</div>
            <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{active.guardrail}</p>
          </div>
        </div>
      </div>
    </div>
  );
};

export const DualEngineDiagram: React.FC = () => (
  <div className="grid-2">
    <div className="card" style={{ borderTop: '4px solid var(--accent)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.65rem' }}>
        <span className="badge badge-brand">ENGINE A · LIVE OBSERVATION &amp; GUARDED GATEWAY</span>
        <span className="font-mono" style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>OS Process #1</span>
      </div>
      <h3 className="font-editorial" style={{ margin: '0.3rem 0 0.6rem', fontSize: '1.4rem' }}>
        Market Observation &amp; Controlled Demo Execution
      </h3>
      <ul style={{ margin: 0, paddingLeft: '1.15rem', fontSize: '0.88rem', color: 'var(--text-secondary)', display: 'grid', gap: '0.4rem' }}>
        <li>Streams read-only heartbeats, quotes, spreads, and positions from the zero-DLL MQL5 EA bridge.</li>
        <li>Computes deterministic M1/M5/M15/H1/H4 features strictly on completed candles.</li>
        <li>Monitors account identity continuously (official <code>ACCOUNT_TRADE_MODE</code> enum only).</li>
        <li>Enforces deterministic Risk Gate, human MT5 override precedence, and fail-closed emergency stop.</li>
        <li>Defaults to non-executing <code>MT5_OBSERVATION</code>; native demo orders stay blocked without explicit operator grant.</li>
      </ul>
    </div>

    <div className="card" style={{ borderTop: '4px solid var(--accent-gold)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.65rem' }}>
        <span className="badge badge-warning">ENGINE B · HISTORICAL RESEARCH &amp; MEMORY</span>
        <span className="font-mono" style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>OS Process #2</span>
      </div>
      <h3 className="font-editorial" style={{ margin: '0.3rem 0 0.6rem', fontSize: '1.4rem' }}>
        Backtesting, Post-Trade Review &amp; Adaptive Learning
      </h3>
      <ul style={{ margin: 0, paddingLeft: '1.15rem', fontSize: '0.88rem', color: 'var(--text-secondary)', display: 'grid', gap: '0.4rem' }}>
        <li>Executes reproducible historical backtests over checksummed Parquet archives.</li>
        <li>Runs five-agent reviews (local deterministic or budget-capped opt-in NVIDIA NIM).</li>
        <li>Separates infrastructure failures from quantitative strategy weaknesses.</li>
        <li>Appends findings and non-destructive correction overlays to persistent local JSONL memory.</li>
        <li><strong>Hard isolation:</strong> Engine B can never mutate Engine A&apos;s frozen active strategy or place orders.</li>
      </ul>
    </div>
  </div>
);
