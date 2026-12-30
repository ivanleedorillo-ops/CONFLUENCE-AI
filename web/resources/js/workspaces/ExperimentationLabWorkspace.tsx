import React, { useState } from 'react';
import { router } from '@inertiajs/react';
import { BackgroundResearchControlCenter } from '../Components/BackgroundResearchControlCenter';
import { ExperimentationLab } from '../Components/ExperimentationLab';
import { IconCheck, IconFlask, IconLock } from '../design-system/icons';
import {
    EmptyState,
    MetricCard,
    PageHeader,
    SectionHeader,
    SegmentedControl,
    StatusBadge,
} from '../design-system/primitives';
import { formatMoney, formatUtcDate, type DashboardProps, type V19StatusPayload } from '../design-system/types';

type LabSection = 'wizard' | 'history' | 'queue' | 'background' | 'provider';

export default function ExperimentationLabWorkspace({
    props,
    v19,
    onNavigate,
}: {
    props: DashboardProps;
    v19?: V19StatusPayload | null;
    onNavigate?: (page: 'backtests') => void;
}) {
    const [section, setSection] = useState<LabSection>('wizard');
    const [step, setStep] = useState(1);

    // 6-step Guided Wizard state (strictly bounded to authorized backend fields!)
    const [experimentName, setExperimentName] = useState('Controlled Local Research Cycle');
    const [datasetUuid, setDatasetUuid] = useState(props.datasets[0]?.uuid ?? '');
    const [strategyUuid, setStrategyUuid] = useState(props.strategies[0]?.uuid ?? '');
    const [evalProtocol, setEvalProtocol] = useState('chronological_pre_exposure_60_20_20');
    const [initialEquity, setInitialEquity] = useState(10000);
    const [fixedLots, setFixedLots] = useState(0.1);
    const [seed, setSeed] = useState(42);
    const [provider, setProvider] = useState<'local_deterministic' | 'nvidia_nim'>('local_deterministic');
    const [model, setModel] = useState(props.labState.nvidia_nim.default_model || 'qwen/qwen4-35b-a3b');
    const [executionMode, setExecutionMode] = useState<'sync' | 'async'>('async');
    const [submitting, setSubmitting] = useState(false);

    const selectedDataset = props.datasets.find((d) => d.uuid === datasetUuid);
    const selectedStrategy = props.strategies.find((s) => s.uuid === strategyUuid);
    const accounting = props.labState.worker.budget?.accounting;
    const workerState = props.labState.worker.state;

    const handleLaunchGuidedExperiment = () => {
        if (!datasetUuid || !strategyUuid) return;
        setSubmitting(true);
        router.post(
            '/research/lab/experiments',
            {
                name: experimentName.trim() || 'Guided Research Experiment',
                market_dataset_uuid: datasetUuid,
                strategy_uuid: strategyUuid,
                ai_provider: provider,
                ai_model: provider === 'nvidia_nim' ? model : 'local-deterministic-v1',
                execution_mode: executionMode,
                evaluation_mode: evalProtocol,
                initial_equity: initialEquity,
                fixed_lots: fixedLots,
                random_seed: seed,
                external_approved: false, // Never silently bypass external approval!
            },
            {
                preserveScroll: true,
                onFinish: () => setSubmitting(false),
            }
        );
    };

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Scientific Experimentation"
                title="Experimentation"
                italicAccent="Lab"
                subtitle="Guided six-step experiment design cleanly separated from experiment history, background worker operations, and enforced API budget governance."
            />

            {/* Phase Q.22.1 & Q.22.4 — Research Laboratory Lifecycle, Pause Telemetry & Exposure Overview */}
            {v19?.rc3_research_intelligence && (
                <section className="cf-card p-4 space-y-3">
                    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                        <MetricCard
                            label="Engine B State & Pause"
                            value={v19.rc3_research_intelligence.research_laboratory.engine_b_workload_state}
                            sublabel={`Phase: ${v19.rc3_research_intelligence.research_laboratory.research_phase} · Pause: ${v19.rc3_research_intelligence.research_laboratory.pause_category}`}
                            tone={v19.rc3_research_intelligence.research_laboratory.engine_b_workload_state === 'PAUSED' ? 'warning' : 'info'}
                        />
                        <MetricCard
                            label="Diversified Primitives"
                            value={`${v19.rc3_research_intelligence.research_laboratory.diversified_strategy_primitives.length} families`}
                            sublabel={`${v19.rc3_research_intelligence.research_laboratory.supported_instruments.join('/')} · ${v19.rc3_research_intelligence.research_laboratory.supported_timeframes.join('/')}`}
                            tone="brand"
                        />
                        <MetricCard
                            label="Cost-Stress Modes"
                            value="Analytical + Exec"
                            sublabel="1.0x / 1.5x / 2.0x / 3.0x rerun-aware"
                        />
                        <MetricCard
                            label="Qualification Gate"
                            value={v19.rc3_research_intelligence.strategy_comparison_and_exposure.production_strategy_status === 'NO_VALIDATED_STRATEGY_AVAILABLE' ? 'No Candidate Yet' : 'Review Required'}
                            sublabel={`Holdout accesses: ${v19.rc3_research_intelligence.strategy_comparison_and_exposure.data_exposure.holdout_access_events} (Sealed)`}
                            tone="warning"
                        />
                    </div>
                </section>
            )}

            <SegmentedControl
                ariaLabel="Experimentation Lab sections"
                value={section}
                onChange={setSection}
                options={[
                    { value: 'wizard', label: 'New Experiment (6-Step)' },
                    { value: 'history', label: 'Experiment History', badge: props.experiments.length },
                    { value: 'queue', label: 'Research Queue', badge: props.labState.worker.queue_depth },
                    { value: 'background', label: 'Background Research' },
                    { value: 'provider', label: 'Provider & Budget' },
                ]}
            />

            {/* 1. GUIDED 6-STEP EXPERIMENT WIZARD */}
            {section === 'wizard' && (
                <section className="cf-card p-5 sm:p-6 space-y-6">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
                        {[
                            { n: 1, label: 'Objective' },
                            { n: 2, label: 'Strategy' },
                            { n: 3, label: 'Evaluation' },
                            { n: 4, label: 'AI Config' },
                            { n: 5, label: 'Review' },
                            { n: 6, label: 'Execute' },
                        ].map((s) => (
                            <button
                                key={s.n}
                                type="button"
                                onClick={() => setStep(s.n)}
                                className="cf-card-soft px-3 py-2 text-left transition cursor-pointer"
                                style={{
                                    borderColor: step === s.n ? 'var(--accent)' : undefined,
                                    background: step === s.n ? 'var(--accent-soft)' : undefined,
                                }}
                            >
                                <div className="font-mono text-[10px] font-bold" style={{ color: 'var(--accent)' }}>
                                    Step {s.n}
                                </div>
                                <div className="text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                                    {s.label}
                                </div>
                            </button>
                        ))}
                    </div>

                    {step === 1 && (
                        <div className="space-y-4 max-w-2xl">
                            <SectionHeader title="Step 1 — Research Objective & Dataset" subtitle="Select a validated historical archive. Protected holdouts remain strictly locked." />
                            <label className="block text-xs">
                                <span className="font-semibold">Experiment Name</span>
                                <input value={experimentName} onChange={(e) => setExperimentName(e.target.value)} className="cf-input mt-1" />
                            </label>
                            <label className="block text-xs">
                                <span className="font-semibold">Validated Dataset</span>
                                <select value={datasetUuid} onChange={(e) => setDatasetUuid(e.target.value)} className="cf-select mt-1">
                                    {props.datasets.map((d) => (
                                        <option key={d.uuid} value={d.uuid}>
                                            {d.symbol} {d.timeframe} — {d.bar_count.toLocaleString()} bars ({d.status})
                                        </option>
                                    ))}
                                </select>
                            </label>
                        </div>
                    )}

                    {step === 2 && (
                        <div className="space-y-4 max-w-2xl">
                            <SectionHeader title="Step 2 — Strategy Template & Version" subtitle="Only approved registered strategy templates can be evaluated." />
                            <label className="block text-xs">
                                <span className="font-semibold">Strategy Version</span>
                                <select value={strategyUuid} onChange={(e) => setStrategyUuid(e.target.value)} className="cf-select mt-1">
                                    {props.strategies.map((s) => (
                                        <option key={s.uuid} value={s.uuid}>
                                            {s.name} v{s.version} ({s.lifecycle_label ?? 'Research Template'})
                                        </option>
                                    ))}
                                </select>
                            </label>
                            {selectedStrategy && (
                                <div className="cf-card-soft p-3.5 text-xs">
                                    <div className="font-bold">Default Parameters</div>
                                    <pre className="mt-1 font-mono text-[11px] overflow-x-auto">{JSON.stringify(selectedStrategy.parameters, null, 2)}</pre>
                                </div>
                            )}
                        </div>
                    )}

                    {step === 3 && (
                        <div className="space-y-4 max-w-2xl">
                            <SectionHeader title="Step 3 — Evaluation Protocol, Capital & Seed" subtitle="Chronological partitions enforce strict temporal separation." />
                            <label className="block text-xs">
                                <span className="font-semibold">Evaluation Protocol</span>
                                <select value={evalProtocol} onChange={(e) => setEvalProtocol(e.target.value)} className="cf-select mt-1">
                                    <option value="chronological_pre_exposure_60_20_20">chronological_pre_exposure_60_20_20 (Holdout Locked)</option>
                                    <option value="research_60_20_20">research_60_20_20 (Training / Validation / Locked Holdout)</option>
                                    <option value="regression_70_30">regression_70_30 (Legacy Regression Baseline)</option>
                                </select>
                            </label>
                            <div className="grid grid-cols-3 gap-3">
                                <label className="block text-xs">
                                    <span className="font-semibold">Initial Equity ($)</span>
                                    <input type="number" min={1000} max={1000000} value={initialEquity} onChange={(e) => setInitialEquity(Number(e.target.value) || 10000)} className="cf-input mt-1 font-mono" />
                                </label>
                                <label className="block text-xs">
                                    <span className="font-semibold">Fixed Lots</span>
                                    <input type="number" min={0.01} max={10} step={0.01} value={fixedLots} onChange={(e) => setFixedLots(Number(e.target.value) || 0.1)} className="cf-input mt-1 font-mono" />
                                </label>
                                <label className="block text-xs">
                                    <span className="font-semibold">Random Seed</span>
                                    <input type="number" min={1} value={seed} onChange={(e) => setSeed(Number(e.target.value) || 42)} className="cf-input mt-1 font-mono" />
                                </label>
                            </div>
                        </div>
                    )}

                    {step === 4 && (
                        <div className="space-y-4 max-w-2xl">
                            <SectionHeader title="Step 4 — AI Provider & Execution Mode" subtitle="Local Deterministic consumes zero external API tokens. NVIDIA NIM requires separate scoped authorization." />
                            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                                <label className="block text-xs">
                                    <span className="font-semibold">AI Reasoning Provider</span>
                                    <select value={provider} onChange={(e) => setProvider(e.target.value as 'local_deterministic' | 'nvidia_nim')} className="cf-select mt-1">
                                        <option value="local_deterministic">Local Deterministic (0 external tokens)</option>
                                        <option value="nvidia_nim">NVIDIA NIM (Requires separate external approval)</option>
                                    </select>
                                </label>
                                <label className="block text-xs">
                                    <span className="font-semibold">Execution Mode</span>
                                    <select value={executionMode} onChange={(e) => setExecutionMode(e.target.value as 'sync' | 'async')} className="cf-select mt-1">
                                        <option value="async">Asynchronous Queue (Recommended)</option>
                                        <option value="sync">Synchronous Request</option>
                                    </select>
                                </label>
                            </div>
                            {provider === 'nvidia_nim' && (
                                <div className="rounded-lg border p-3 text-xs" style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-border)', color: 'var(--warning)' }}>
                                    <strong>External Inference Safeguard:</strong> NVIDIA NIM requests remain blocked unless explicitly approved server-side with a single-job scoped grant (`external_approved=false` enforced here).
                                </div>
                            )}
                        </div>
                    )}

                    {step === 5 && (
                        <div className="space-y-4 max-w-2xl">
                            <SectionHeader title="Step 5 — Configuration & Provenance Review" subtitle="Verify every parameter before submitting to the authorized backend workflow." />
                            <dl className="cf-card-soft p-4 grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
                                <div><dt style={{ color: 'var(--text-muted)' }}>Experiment Name</dt><dd className="font-bold">{experimentName}</dd></div>
                                <div><dt style={{ color: 'var(--text-muted)' }}>Dataset</dt><dd className="font-bold">{selectedDataset ? `${selectedDataset.symbol} ${selectedDataset.timeframe} (${selectedDataset.bar_count.toLocaleString()} bars)` : 'None'}</dd></div>
                                <div><dt style={{ color: 'var(--text-muted)' }}>Strategy</dt><dd className="font-bold">{selectedStrategy ? `${selectedStrategy.name} v${selectedStrategy.version}` : 'None'}</dd></div>
                                <div><dt style={{ color: 'var(--text-muted)' }}>Protocol &amp; Holdout</dt><dd className="font-mono">{evalProtocol} (Holdout LOCKED)</dd></div>
                                <div><dt style={{ color: 'var(--text-muted)' }}>Capital / Sizing / Seed</dt><dd className="font-mono">${initialEquity.toLocaleString()} · {fixedLots} lots · Seed {seed}</dd></div>
                                <div><dt style={{ color: 'var(--text-muted)' }}>Provider &amp; Estimated Cost</dt><dd className="font-mono">{provider === 'local_deterministic' ? 'Local Deterministic (0 tokens)' : `NVIDIA ${model} (Approval Required)`}</dd></div>
                            </dl>
                        </div>
                    )}

                    {step === 6 && (
                        <div className="space-y-4 max-w-2xl">
                            <SectionHeader title="Step 6 — Authorized Submission" subtitle="Submits strictly through Laravel validation and deterministic Python execution. Zero broker orders." />
                            <div className="cf-card-soft p-4 flex flex-wrap items-center justify-between gap-3">
                                <div className="text-xs">
                                    <div className="font-bold">{experimentName}</div>
                                    <div style={{ color: 'var(--text-muted)' }}>
                                        {selectedDataset?.symbol} {selectedDataset?.timeframe} · {selectedStrategy?.name} v{selectedStrategy?.version} · {provider}
                                    </div>
                                </div>
                                <button
                                    type="button"
                                    disabled={submitting || !datasetUuid || !strategyUuid || provider === 'nvidia_nim'}
                                    onClick={handleLaunchGuidedExperiment}
                                    className="cf-btn cf-btn-primary text-xs"
                                >
                                    {provider === 'nvidia_nim' ? <IconLock size={14} /> : <IconFlask size={14} />}
                                    <span>
                                        {provider === 'nvidia_nim'
                                            ? 'External Approval Required'
                                            : submitting
                                            ? 'Submitting…'
                                            : 'Run Local Deterministic Experiment'}
                                    </span>
                                </button>
                            </div>
                        </div>
                    )}

                    <div className="flex justify-between pt-3 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                        <button type="button" disabled={step <= 1} onClick={() => setStep((s) => Math.max(1, s - 1))} className="cf-btn cf-btn-outline text-xs">
                            ← Previous Step
                        </button>
                        <button type="button" disabled={step >= 6} onClick={() => setStep((s) => Math.min(6, s + 1))} className="cf-btn cf-btn-primary text-xs">
                            Next Step →
                        </button>
                    </div>
                </section>
            )}

            {/* 2. EXPERIMENT HISTORY */}
            {section === 'history' && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Complete Experiment History"
                        subtitle="All completed, degraded, and failed experiments remain permanently visible — negative results are never hidden."
                    />
                    <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                            <thead className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                                <tr>
                                    <th className="py-2 pr-3">Experiment</th>
                                    <th className="py-2 pr-3">Dataset</th>
                                    <th className="py-2 pr-3">Provider / Model</th>
                                    <th className="py-2 pr-3">Status</th>
                                    <th className="py-2 pr-3">Net Profit</th>
                                    <th className="py-2 pr-3">Max DD</th>
                                    <th className="py-2">Finished</th>
                                </tr>
                            </thead>
                            <tbody>
                                {props.experiments.map((ex) => (
                                    <tr key={ex.uuid} className="border-b hover:bg-[var(--bg-surface-2)]" style={{ borderColor: 'var(--border-subtle)' }}>
                                        <td className="py-2.5 pr-3">
                                            <div className="font-bold">{ex.name}</div>
                                            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                                {ex.strategy ? `${ex.strategy.name} v${ex.strategy.version}` : '—'}
                                            </div>
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono">{ex.dataset ? `${ex.dataset.symbol} ${ex.dataset.timeframe}` : '—'}</td>
                                        <td className="py-2.5 pr-3 font-mono text-[11px]">{ex.ai_provider ?? 'local'} / {ex.ai_model ?? '—'}</td>
                                        <td className="py-2.5 pr-3">
                                            <StatusBadge
                                                label={ex.degraded ? 'Degraded' : ex.status}
                                                tone={ex.status === 'failed' ? 'error' : ex.degraded ? 'warning' : ex.status === 'completed' ? 'success' : 'info'}
                                                compact
                                            />
                                        </td>
                                        <td
                                            className="py-2.5 pr-3 font-mono font-bold tabular-nums"
                                            style={{ color: Number(ex.latest_run?.net_profit ?? 0) >= 0 ? 'var(--pnl-pos)' : 'var(--pnl-neg)' }}
                                        >
                                            {formatMoney(ex.latest_run?.net_profit, true)}
                                        </td>
                                        <td className="py-2.5 pr-3 font-mono tabular-nums">
                                            {ex.latest_run?.max_drawdown_pct ? `${ex.latest_run.max_drawdown_pct}%` : '—'}
                                        </td>
                                        <td className="py-2.5 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                                            {formatUtcDate(ex.finished_at ?? ex.created_at)}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </section>
            )}

            {/* 3. RESEARCH QUEUE */}
            {section === 'queue' && (
                <section className="cf-card p-5 space-y-4">
                    <SectionHeader
                        title="Bounded Background Research Queue"
                        subtitle={`Queue depth: ${props.labState.worker.queue_depth} · Concurrency cap: ${props.labState.worker.budget?.policy?.max_concurrent_experiments ?? 1}`}
                    />
                    {(props.labState.worker.recent_jobs ?? []).length === 0 ? (
                        <EmptyState title="Research queue is empty" description="Queued background research jobs appear here with live stage tracking." />
                    ) : (
                        <div className="space-y-2">
                            {(props.labState.worker.recent_jobs ?? []).map((j) => (
                                <div key={j.job_id} className="cf-card-soft p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                                    <div>
                                        <span className="font-mono font-bold">{j.job_id}</span> · {j.experiment_name} ({j.symbol} {j.timeframe})
                                    </div>
                                    <StatusBadge
                                        label={j.status}
                                        tone={j.status === 'completed' ? 'success' : j.status.includes('fail') || j.status.includes('exhaust') ? 'error' : 'warning'}
                                        compact
                                    />
                                </div>
                            ))}
                        </div>
                    )}
                </section>
            )}

            {/* 4. DEDICATED BACKGROUND RESEARCH OPERATIONS */}
            {section === 'background' && (
                <div className="cf-legacy-adapt">
                    <BackgroundResearchControlCenter
                        labState={props.labState}
                        datasets={props.datasets.map((d) => ({
                            uuid: d.uuid,
                            symbol: d.symbol,
                            timeframe: d.timeframe,
                            bar_count: d.bar_count,
                            status: d.status,
                        }))}
                    />
                </div>
            )}

            {/* 5. PROVIDER & ENFORCED BUDGET MANAGEMENT */}
            {section === 'provider' && (
                <div className="space-y-5">
                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                        <div className="cf-card p-5 space-y-2">
                            <div className="flex items-center justify-between">
                                <h3 className="text-sm font-bold">Enforced Shared Budget Ledger (Authoritative)</h3>
                                <StatusBadge label="Enforced Limit" tone="brand" compact />
                            </div>
                            <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                                Strict operational limit enforced across both manual Lab and Background Worker runs.
                            </p>
                            <div className="grid grid-cols-2 gap-3 pt-2 font-mono text-xs tabular-nums">
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Daily Requests</div>
                                    <div className="text-base font-bold mt-0.5">
                                        {accounting?.confirmed_requests ?? 0} / {accounting?.daily_api_request_limit ?? 50}
                                    </div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Daily Tokens</div>
                                    <div className="text-base font-bold mt-0.5">
                                        {(accounting?.confirmed_tokens ?? 0).toLocaleString()} / {(accounting?.daily_token_limit ?? 60000).toLocaleString()}
                                    </div>
                                </div>
                            </div>
                            {v19?.rc4_live_ai_activation && (
                                <div className="grid grid-cols-2 gap-2 pt-2 text-[11px] font-mono" style={{ color: 'var(--text-secondary)' }}>
                                    <div className="cf-card-soft p-2.5">
                                        <div>RC4 Category Split (Today)</div>
                                        <div className="font-bold mt-0.5">
                                            {v19.rc4_live_ai_activation.budget_ledger_v2.catalog_requests_confirmed} cat +{' '}
                                            {v19.rc4_live_ai_activation.budget_ledger_v2.inference_requests_confirmed} inf /{' '}
                                            {v19.rc4_live_ai_activation.budget_ledger_v2.daily_http_limit} HTTP cap
                                        </div>
                                    </div>
                                    <div className="cf-card-soft p-2.5">
                                        <div>Op07 Campaign Status</div>
                                        <div className="font-bold mt-0.5">
                                            {v19.rc4_live_ai_activation.operation_07_status.status} (
                                            {v19.rc4_live_ai_activation.operation_07_status.primary_completed ?? 0} primary · {v19.rc4_live_ai_activation.operation_07_status.stress_completed ?? 0} stress)
                                        </div>
                                    </div>
                                </div>
                            )}
                        </div>
                        <div className="cf-card p-5 space-y-2">
                            <div className="flex items-center justify-between">
                                <h3 className="text-sm font-bold">Provider Environment Ceiling (config/confluence.php)</h3>
                                <StatusBadge label="Upper Ceiling" tone="neutral" compact />
                            </div>
                            <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                                Legacy V1.2 `.env` provider ceiling — lower Shared Budget Ledger policy always takes precedence.
                            </p>
                            <div className="grid grid-cols-2 gap-3 pt-2 font-mono text-xs tabular-nums">
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Env Request Cap</div>
                                    <div className="text-base font-bold mt-0.5">{props.labState.nvidia_nim.daily_request_budget}</div>
                                </div>
                                <div className="cf-card-soft p-3">
                                    <div style={{ color: 'var(--text-muted)' }}>Env Token Cap</div>
                                    <div className="text-base font-bold mt-0.5">{props.labState.nvidia_nim.daily_token_budget.toLocaleString()}</div>
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* Full interactive provider connection test & detailed lab controls */}
                    <div className="cf-legacy-adapt">
                        <ExperimentationLab
                            labState={props.labState}
                            datasets={props.datasets.map((d) => ({
                                uuid: d.uuid,
                                symbol: d.symbol,
                                timeframe: d.timeframe,
                                bar_count: d.bar_count,
                                status: d.status,
                            }))}
                            strategies={props.strategies.map((s) => ({
                                uuid: s.uuid,
                                name: s.name,
                                version: s.version,
                                status: s.status,
                            }))}
                            experiments={props.experiments}
                            onInspectBacktest={() => {
                                if (onNavigate) onNavigate('backtests');
                                else window.location.hash = 'backtests';
                            }}
                        />
                    </div>
                </div>
            )}
        </div>
    );
}
