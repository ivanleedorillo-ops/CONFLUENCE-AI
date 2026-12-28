import React, { useState } from 'react';
import { router } from '@inertiajs/react';
import { IconCompass } from '../design-system/icons';
import {
    EmptyState,
    PageHeader,
    SectionHeader,
    StatusBadge,
    TechnicalDetails,
} from '../design-system/primitives';
import { formatUtcDate, type DashboardProps, type V19StatusPayload } from '../design-system/types';

export default function StrategyRegistryWorkspace({
    props,
    v19,
}: {
    props: DashboardProps;
    v19: V19StatusPayload | null;
}) {
    const [showCreate, setShowCreate] = useState(false);
    const [name, setName] = useState('ma_crossover');
    const [description, setDescription] = useState('');
    const [fastWindow, setFastWindow] = useState(20);
    const [slowWindow, setSlowWindow] = useState(60);
    const [saving, setSaving] = useState(false);

    const handleRegister = (e: React.FormEvent) => {
        e.preventDefault();
        setSaving(true);
        router.post(
            '/research/strategies',
            {
                name,
                description: description.trim() || 'Registered research strategy template',
                parameters: { fast_window: fastWindow, slow_window: slowWindow, allow_short: false },
            },
            {
                preserveScroll: true,
                onSuccess: () => setShowCreate(false),
                onFinish: () => setSaving(false),
            }
        );
    };

    const lifecycleRows = v19?.strategy_lifecycle ?? [];

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Catalog & Lifecycle Governance"
                title="Strategy"
                italicAccent="Registry"
                subtitle="Evaluated strategy versions are immutable. Registered research templates are explicitly distinguished from Demo Candidates and Authorized Demo Strategies."
                actions={
                    <button type="button" onClick={() => setShowCreate((v) => !v)} className="cf-btn cf-btn-primary text-xs">
                        {showCreate ? 'Cancel Registration' : 'Register New Version'}
                    </button>
                }
            />

            {showCreate && (
                <form onSubmit={handleRegister} className="cf-card p-5 space-y-4 max-w-2xl">
                    <SectionHeader
                        title="Register New Research Strategy Version"
                        subtitle="Creates a versioned immutable research template (never activates demo or live execution)."
                    />
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        <label className="block text-xs">
                            <span className="font-semibold">Template Family</span>
                            <select value={name} onChange={(e) => setName(e.target.value)} className="cf-select mt-1">
                                <option value="ma_crossover">ma_crossover</option>
                                <option value="breakout">breakout</option>
                                <option value="mean_reversion">mean_reversion</option>
                            </select>
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold">Fast / Entry Window</span>
                            <input type="number" min={2} max={200} value={fastWindow} onChange={(e) => setFastWindow(Number(e.target.value) || 20)} className="cf-input mt-1 font-mono" />
                        </label>
                        <label className="block text-xs">
                            <span className="font-semibold">Slow / Exit Window</span>
                            <input type="number" min={3} max={400} value={slowWindow} onChange={(e) => setSlowWindow(Number(e.target.value) || 60)} className="cf-input mt-1 font-mono" />
                        </label>
                    </div>
                    <label className="block text-xs">
                        <span className="font-semibold">Research Hypothesis / Description</span>
                        <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Describe intended market regime and falsification rule…" className="cf-input mt-1" />
                    </label>
                    <button type="submit" disabled={saving} className="cf-btn cf-btn-primary text-xs">
                        {saving ? 'Registering…' : 'Save Immutable Version'}
                    </button>
                </form>
            )}

            {/* Lifecycle Stage Legend (Clarifies Research Template vs Authorized Demo) */}
            <div className="cf-card-soft p-3.5 flex flex-wrap items-center gap-2 text-xs">
                <span className="font-bold mr-1" style={{ color: 'var(--text-primary)' }}>Lifecycle Stages:</span>
                <StatusBadge label="Registered Research Template" tone="neutral" compact />
                <StatusBadge label="Historically Evaluated" tone="info" compact />
                <StatusBadge label="Rejected / Falsified" tone="error" compact />
                <StatusBadge label="Demo Candidate" tone="warning" compact />
                <StatusBadge label="Authorized Demo Strategy (0 active)" tone="success" compact />
            </div>

            {/* Strategy Cards with Readable Parameter Tables (Raw JSON tucked into TechnicalDetails!) */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                {props.strategies.map((s) => {
                    const relatedRuns = props.backtestRuns.filter((r) => r.strategy_name === s.name && r.strategy_version === s.version);
                    const params = Object.entries(s.parameters ?? {});
                    const label = s.lifecycle_label ?? (s.experiments_count > 0 ? 'Historically Evaluated' : 'Registered Research Template');
                    return (
                        <article key={s.uuid} className="cf-card p-5 space-y-4">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                                <div className="flex items-center gap-2.5">
                                    <div className="flex h-9 w-9 items-center justify-center rounded-xl" style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}>
                                        <IconCompass size={18} />
                                    </div>
                                    <div>
                                        <h3 className="text-base font-bold" style={{ color: 'var(--text-primary)' }}>
                                            {s.name} <span className="font-mono text-xs" style={{ color: 'var(--accent)' }}>v{s.version}</span>
                                        </h3>
                                        <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                                            {s.experiments_count} linked experiment(s) · Registered {formatUtcDate(s.created_at).slice(0, 10)}
                                        </div>
                                    </div>
                                </div>
                                <StatusBadge label={label} tone={s.experiments_count > 0 ? 'info' : 'neutral'} compact />
                            </div>

                            <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                                {s.description || 'Deterministic historical research template. Requires formal validation and separate authorization before demo eligibility.'}
                            </p>

                            {/* Readable Parameter Table */}
                            {params.length > 0 && (
                                <div className="overflow-x-auto rounded-lg border" style={{ borderColor: 'var(--border-subtle)' }}>
                                    <table className="w-full text-left text-xs">
                                        <thead style={{ background: 'var(--bg-surface-2)', color: 'var(--text-muted)' }}>
                                            <tr>
                                                <th className="px-3 py-1.5">Parameter</th>
                                                <th className="px-3 py-1.5">Configured Value</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {params.map(([k, v]) => (
                                                <tr key={k} className="border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                                                    <td className="px-3 py-1.5 font-medium">{k.replace(/_/g, ' ')}</td>
                                                    <td className="px-3 py-1.5 font-mono font-semibold">{String(v)}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </div>
                            )}

                            {relatedRuns.length > 0 && (
                                <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                                    Latest historical run: <strong>{relatedRuns[0].experiment_name}</strong> ({relatedRuns[0].symbol} {relatedRuns[0].timeframe} · {relatedRuns[0].trade_count} trades)
                                </div>
                            )}

                            <TechnicalDetails summary="Technical Reference & Raw Parameter JSON">
                                <div className="space-y-1.5 font-mono text-[11px]">
                                    <div>Implementation Ref: {s.implementation_ref ?? 'built-in'}</div>
                                    <pre className="overflow-x-auto">{JSON.stringify(s.parameters, null, 2)}</pre>
                                </div>
                            </TechnicalDetails>
                        </article>
                    );
                })}
            </div>

            {/* V1.8+ Formal 8-Stage Lifecycle Registry */}
            <section className="cf-card p-5 space-y-3">
                <SectionHeader
                    title="Demo Lifecycle Registry (8-Stage Promotion Gate)"
                    subtitle="Shows candidates formally registered for shadow or demo progression. Currently 0 strategies hold authorized demo status."
                />
                {lifecycleRows.length === 0 ? (
                    <EmptyState
                        title="No strategy promoted to Demo Candidate yet"
                        description="Historical research templates remain in research scope until passing independent validation, cost sensitivity, and explicit operator approval."
                    />
                ) : (
                    <div className="space-y-2">
                        {lifecycleRows.map((row) => (
                            <div key={row.strategy_fingerprint} className="cf-card-soft p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                                <div>
                                    <strong>{row.strategy_version}</strong> ({row.symbol}) · {row.execution_semantics}
                                </div>
                                <StatusBadge label={row.falsified ? 'Falsified' : row.stage} tone={row.falsified ? 'error' : 'info'} compact />
                            </div>
                        ))}
                    </div>
                )}
            </section>
        </div>
    );
}
