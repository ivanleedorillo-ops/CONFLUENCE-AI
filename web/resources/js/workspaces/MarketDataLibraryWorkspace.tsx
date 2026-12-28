import React, { useState } from 'react';
import { MarketLibraryPanel } from '../Components/MarketLibraryPanel';
import { IconAlert, IconDatabase } from '../design-system/icons';
import { MetricCard, PageHeader } from '../design-system/primitives';
import type { DashboardProps } from '../design-system/types';

export default function MarketDataLibraryWorkspace({ props }: { props: DashboardProps }) {
    const lib = props.marketLibrary;
    const [busyAction, setBusyAction] = useState<string | null>(null);

    return (
        <div className="space-y-6">
            <PageHeader
                eyebrow="Historical Data Foundation"
                title="Market Data"
                italicAccent="Library"
                subtitle="Manages registered Parquet OHLCV archives, SHA-256 checksum verification, spread quality grades, gap audits, exposure tracking, and strictly read-only MT5 historical acquisition."
            />

            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <MetricCard
                    label="Registered Datasets"
                    value={lib.total_datasets}
                    sublabel={`${lib.expanded_archive_count} expanded · ${lib.existing_regression_count} regression`}
                    icon={<IconDatabase size={16} />}
                />
                <MetricCard
                    label="Total Historical Bars"
                    value={lib.total_historical_bars.toLocaleString()}
                    sublabel={`${lib.instruments.join(', ')} · ${lib.timeframes.join(', ')}`}
                    tone="brand"
                />
                <MetricCard
                    label="Storage Consumed"
                    value={`${lib.disk_usage.used_mb} MB`}
                    sublabel={`Quota: ${lib.disk_usage.quota_mb} MB (${lib.disk_usage.within_quota ? 'Within quota' : 'Over quota'})`}
                    tone={lib.disk_usage.within_quota ? 'success' : 'error'}
                />
                <MetricCard
                    label="Exposure Registry"
                    value={lib.exposure_registry_entries_count}
                    sublabel="Protected tail stats strictly redacted"
                    tone="info"
                />
            </div>

            {/* Scientific Non-Independence Notice (Phase 10 requirement) */}
            <div
                className="rounded-xl border p-4 flex items-start gap-2.5 text-xs"
                style={{ background: 'var(--info-bg)', borderColor: 'var(--info-border)', color: 'var(--info)' }}
            >
                <IconAlert size={16} className="mt-0.5 shrink-0" />
                <div>
                    <div className="font-bold">Overlapping Archives Are Not Independent Observations</div>
                    <p className="mt-0.5 leading-relaxed">
                        Expanded multi-year archives share historical calendar spans with earlier 88-day regression baselines. CONFLUENCE AI enforces the
                        chronological pre-exposure boundary (`2026-09-28T00:00:00Z`) and keeps protected-period distribution statistics redacted from this view.
                        No new MT5 acquisitions start automatically.
                    </p>
                </div>
            </div>

            {/* Full Interactive Market Library Panel (preserves 100% of existing acquisition, verify & quality report routes!) */}
            <div className="cf-legacy-adapt">
                <MarketLibraryPanel
                    marketLibrary={lib}
                    busyAction={busyAction}
                    setBusyAction={setBusyAction}
                />
            </div>
        </div>
    );
}
