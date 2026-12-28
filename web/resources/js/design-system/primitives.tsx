import React, { useEffect, useState } from 'react';
import {
    IconAlert,
    IconCheck,
    IconChevronDown,
    IconChevronRight,
    IconHelp,
    IconLock,
    IconOctagonStop,
    IconX,
} from './icons';

export type StatusTone = 'success' | 'warning' | 'error' | 'info' | 'neutral' | 'brand';

export function StatusBadge({
    label,
    tone = 'neutral',
    compact = false,
}: {
    label: string;
    tone?: StatusTone;
    compact?: boolean;
}) {
    const palette: Record<StatusTone, { bg: string; fg: string; border: string; icon: React.ReactNode }> = {
        success: {
            bg: 'var(--success-bg)',
            fg: 'var(--success)',
            border: 'var(--success-border)',
            icon: <IconCheck size={13} />,
        },
        warning: {
            bg: 'var(--warning-bg)',
            fg: 'var(--warning)',
            border: 'var(--warning-border)',
            icon: <IconAlert size={13} />,
        },
        error: {
            bg: 'var(--error-bg)',
            fg: 'var(--error)',
            border: 'var(--error-border)',
            icon: <IconOctagonStop size={13} />,
        },
        info: {
            bg: 'var(--info-bg)',
            fg: 'var(--info)',
            border: 'var(--info-border)',
            icon: <IconHelp size={13} />,
        },
        brand: {
            bg: 'var(--accent-soft)',
            fg: 'var(--accent)',
            border: 'var(--border-strong)',
            icon: <IconLock size={13} />,
        },
        neutral: {
            bg: 'var(--bg-surface-2)',
            fg: 'var(--text-secondary)',
            border: 'var(--border-subtle)',
            icon: <span className="inline-block h-1.5 w-1.5 rounded-full bg-current" />,
        },
    };
    const p = palette[tone];
    return (
        <span
            className={`inline-flex items-center gap-1.5 rounded-full border font-semibold whitespace-nowrap ${
                compact ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs'
            }`}
            style={{ backgroundColor: p.bg, color: p.fg, borderColor: p.border }}
        >
            {p.icon}
            <span>{label}</span>
        </span>
    );
}

export function badgeToneFromSystemStatus(badge: string): StatusTone {
    const b = (badge || '').toUpperCase();
    if (b.includes('EMERGENCY') || b.includes('REAL')) return 'error';
    if (b.includes('QUARANTINED') || b.includes('CLOSED') || b.includes('UNVALIDATED')) return 'warning';
    if (b.includes('DEMO — EXECUTION ENABLED') || b.includes('PASS')) return 'success';
    if (b.includes('DEMO') || b.includes('SHADOW') || b.includes('OBSERVATION')) return 'info';
    return 'neutral';
}

export function PageHeader({
    eyebrow,
    title,
    italicAccent,
    subtitle,
    actions,
}: {
    eyebrow: string;
    title: string;
    italicAccent?: string;
    subtitle?: string;
    actions?: React.ReactNode;
}) {
    return (
        <div className="flex flex-wrap items-end justify-between gap-4 pb-5 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
            <div className="min-w-0">
                <div className="eyebrow-rule mb-2">{eyebrow}</div>
                <h1 className="font-editorial text-2xl sm:text-3xl tracking-tight" style={{ color: 'var(--text-primary)' }}>
                    {title}{' '}
                    {italicAccent && (
                        <em className="italic" style={{ color: 'var(--accent)' }}>
                            {italicAccent}
                        </em>
                    )}
                </h1>
                {subtitle && (
                    <p className="mt-1.5 max-w-3xl text-sm leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                        {subtitle}
                    </p>
                )}
            </div>
            {actions && <div className="flex flex-wrap items-center gap-2.5">{actions}</div>}
        </div>
    );
}

export function SectionHeader({
    title,
    subtitle,
    actions,
}: {
    title: string;
    subtitle?: string;
    actions?: React.ReactNode;
}) {
    return (
        <div className="flex flex-wrap items-start justify-between gap-3 mb-3">
            <div>
                <h2 className="text-base font-bold tracking-tight" style={{ color: 'var(--text-primary)' }}>
                    {title}
                </h2>
                {subtitle && (
                    <p className="mt-0.5 text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                        {subtitle}
                    </p>
                )}
            </div>
            {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
    );
}

export function MetricCard({
    label,
    value,
    sublabel,
    tone = 'neutral',
    icon,
    onClick,
}: {
    label: string;
    value: string | number;
    sublabel?: string;
    tone?: StatusTone;
    icon?: React.ReactNode;
    onClick?: () => void;
}) {
    const accentColor =
        tone === 'success'
            ? 'var(--success)'
            : tone === 'warning'
            ? 'var(--warning)'
            : tone === 'error'
            ? 'var(--error)'
            : tone === 'brand'
            ? 'var(--accent)'
            : tone === 'info'
            ? 'var(--info)'
            : 'var(--text-primary)';

    const Tag = onClick ? 'button' : 'div';
    return (
        <Tag
            type={onClick ? 'button' : undefined}
            onClick={onClick}
            className={`cf-card p-4 text-left transition ${
                onClick ? 'hover:border-[var(--accent)] cursor-pointer' : ''
            }`}
        >
            <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                    {label}
                </span>
                {icon && <span style={{ color: 'var(--accent)' }}>{icon}</span>}
            </div>
            <div className="mt-2 text-2xl font-bold tabular-nums tracking-tight" style={{ color: accentColor }}>
                {value}
            </div>
            {sublabel && (
                <div className="mt-1 text-xs leading-snug" style={{ color: 'var(--text-muted)' }}>
                    {sublabel}
                </div>
            )}
        </Tag>
    );
}

export function SegmentedControl<T extends string>({
    options,
    value,
    onChange,
    ariaLabel,
}: {
    options: Array<{ value: T; label: string; badge?: string | number }>;
    value: T;
    onChange: (next: T) => void;
    ariaLabel: string;
}) {
    return (
        <div className="cf-segmented flex-wrap" role="group" aria-label={ariaLabel}>
            {options.map((opt) => (
                <button
                    key={opt.value}
                    type="button"
                    aria-pressed={value === opt.value}
                    onClick={() => onChange(opt.value)}
                    className="cf-segmented-btn inline-flex items-center gap-1.5"
                >
                    <span>{opt.label}</span>
                    {opt.badge !== undefined && (
                        <span
                            className="rounded-full px-1.5 py-0.5 text-[10px] font-bold tabular-nums"
                            style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}
                        >
                            {opt.badge}
                        </span>
                    )}
                </button>
            ))}
        </div>
    );
}

export function EmptyState({
    title,
    description,
    action,
    icon,
}: {
    title: string;
    description: string;
    action?: React.ReactNode;
    icon?: React.ReactNode;
}) {
    return (
        <div className="cf-card-soft flex flex-col items-center justify-center p-8 text-center">
            {icon && (
                <div
                    className="mb-3 flex h-11 w-11 items-center justify-center rounded-full"
                    style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}
                >
                    {icon}
                </div>
            )}
            <h3 className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                {title}
            </h3>
            <p className="mt-1 max-w-md text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                {description}
            </p>
            {action && <div className="mt-4">{action}</div>}
        </div>
    );
}

export function ErrorState({
    title = 'Unable to load section',
    message,
    onRetry,
}: {
    title?: string;
    message: string;
    onRetry?: () => void;
}) {
    return (
        <div
            className="rounded-xl border p-4 text-sm"
            style={{ background: 'var(--error-bg)', borderColor: 'var(--error-border)', color: 'var(--error)' }}
            role="alert"
        >
            <div className="flex items-start justify-between gap-3">
                <div className="flex items-start gap-2.5">
                    <IconAlert size={18} className="mt-0.5" />
                    <div>
                        <div className="font-bold">{title}</div>
                        <p className="mt-0.5 text-xs">{message}</p>
                    </div>
                </div>
                {onRetry && (
                    <button type="button" onClick={onRetry} className="cf-btn cf-btn-outline text-xs">
                        Retry
                    </button>
                )}
            </div>
        </div>
    );
}

export function SkeletonBlock({ rows = 3 }: { rows?: number }) {
    return (
        <div className="cf-card p-5 space-y-3" aria-busy="true" aria-label="Loading workspace content">
            {Array.from({ length: rows }).map((_, i) => (
                <div
                    key={i}
                    className="h-4 rounded animate-pulse"
                    style={{
                        background: 'var(--bg-surface-2)',
                        width: i === 0 ? '40%' : i === rows - 1 ? '75%' : '100%',
                    }}
                />
            ))}
        </div>
    );
}

export function TechnicalDetails({
    summary = 'Technical details',
    children,
    defaultOpen = false,
}: {
    summary?: string;
    children: React.ReactNode;
    defaultOpen?: boolean;
}) {
    const [open, setOpen] = useState(defaultOpen);
    return (
        <div className="rounded-lg border" style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-surface-2)' }}>
            <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen((o) => !o)}
                className="flex w-full items-center justify-between gap-2 px-3 py-2 text-xs font-semibold cursor-pointer"
                style={{ color: 'var(--text-secondary)' }}
            >
                <span className="inline-flex items-center gap-1.5">
                    {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                    {summary}
                </span>
                <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                    {open ? 'Hide' : 'Inspect'}
                </span>
            </button>
            {open && (
                <div className="border-t px-3 py-2.5 text-xs" style={{ borderColor: 'var(--border-subtle)' }}>
                    {children}
                </div>
            )}
        </div>
    );
}

export function ConfirmDialog({
    open,
    title,
    description,
    confirmLabel = 'Confirm',
    cancelLabel = 'Cancel',
    tone = 'danger',
    busy = false,
    onConfirm,
    onClose,
    children,
}: {
    open: boolean;
    title: string;
    description: string;
    confirmLabel?: string;
    cancelLabel?: string;
    tone?: 'danger' | 'primary';
    busy?: boolean;
    onConfirm: () => void;
    onClose: () => void;
    children?: React.ReactNode;
}) {
    useEffect(() => {
        if (!open) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [open, onClose]);

    if (!open) return null;
    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center p-4"
            style={{ background: 'rgba(14, 24, 19, 0.56)', backdropFilter: 'blur(3px)' }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="cf-confirm-title"
        >
            <div
                className="cf-card w-full max-w-lg p-6"
                style={{ boxShadow: 'var(--shadow-elevated)' }}
            >
                <div className="flex items-start justify-between gap-3">
                    <h2 id="cf-confirm-title" className="font-editorial text-xl" style={{ color: 'var(--text-primary)' }}>
                        {title}
                    </h2>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="Close dialog"
                        className="cf-btn cf-btn-ghost p-1.5 min-h-0"
                    >
                        <IconX size={18} />
                    </button>
                </div>
                <p className="mt-2 text-sm leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                    {description}
                </p>
                {children && <div className="mt-4">{children}</div>}
                <div className="mt-6 flex flex-wrap justify-end gap-2.5">
                    <button type="button" onClick={onClose} className="cf-btn cf-btn-outline" disabled={busy}>
                        {cancelLabel}
                    </button>
                    <button
                        type="button"
                        onClick={onConfirm}
                        disabled={busy}
                        className={`cf-btn ${tone === 'danger' ? 'cf-btn-danger' : 'cf-btn-primary'}`}
                    >
                        {busy ? 'Processing…' : confirmLabel}
                    </button>
                </div>
            </div>
        </div>
    );
}

export function TimelineList({
    items,
}: {
    items: Array<{
        id: string;
        timestamp: string;
        title: string;
        detail?: string;
        tone?: StatusTone;
        meta?: string;
    }>;
}) {
    if (items.length === 0) {
        return <EmptyState title="No events recorded yet" description="Verified operational and research events will appear here chronologically." />;
    }
    return (
        <ol className="relative space-y-3 border-l pl-5 ml-2" style={{ borderColor: 'var(--border-strong)' }}>
            {items.map((item) => {
                const dotColor =
                    item.tone === 'success'
                        ? 'var(--success)'
                        : item.tone === 'warning'
                        ? 'var(--warning)'
                        : item.tone === 'error'
                        ? 'var(--error)'
                        : item.tone === 'info'
                        ? 'var(--info)'
                        : 'var(--accent)';
                return (
                    <li key={item.id} className="relative">
                        <span
                            className="absolute -left-[25px] top-1.5 h-2.5 w-2.5 rounded-full ring-4"
                            style={{ backgroundColor: dotColor, boxShadow: '0 0 0 3px var(--bg-surface)' }}
                        />
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                            <span className="text-sm font-semibold" style={{ color: 'var(--text-primary)' }}>
                                {item.title}
                            </span>
                            <span className="font-mono text-[11px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                                {item.timestamp}
                            </span>
                        </div>
                        {item.detail && (
                            <p className="mt-0.5 text-xs leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                                {item.detail}
                            </p>
                        )}
                        {item.meta && (
                            <div className="mt-1 font-mono text-[11px]" style={{ color: 'var(--accent)' }}>
                                {item.meta}
                            </div>
                        )}
                    </li>
                );
            })}
        </ol>
    );
}

export const OPERATOR_GLOSSARY: Array<{ term: string; summary: string; safetyNote: string }> = [
    {
        term: 'Shadow Trading',
        summary: 'Evaluates live market signals deterministically and logs simulated entries without sending any order to MT5.',
        safetyNote: 'Zero broker orders are submitted in MT5_SHADOW mode.',
    },
    {
        term: 'Paper Simulation',
        summary: 'Local deterministic trade replay against historical or isolated paper ledgers inside E:\\CONFLUENCE-DATA.',
        safetyNote: 'Completely separated from native MT5 demo performance metrics.',
    },
    {
        term: 'Native Demo Execution',
        summary: 'Narrowly scoped order execution inside your dedicated MT5 DEMO terminal via the signed zero-DLL MQL5 bridge.',
        safetyNote: 'Requires all 10 activation gates to pass plus explicit time-limited grant authorization. Real-money execution is permanently prohibited.',
    },
    {
        term: 'Adaptive Research',
        summary: 'Application-level multi-agent research cycle that forms hypotheses, runs deterministic backtests, reviews evidence, and logs structured findings.',
        safetyNote: 'Does NOT retrain or modify NVIDIA model weights and NEVER auto-modifies live strategies.',
    },
    {
        term: 'Research Memory',
        summary: 'Append-only local JSONL evidence archive storing verified findings, hypotheses, correction overlays, and rejection history.',
        safetyNote: 'Quarantined and holdout-derived records are strictly filtered out from hypothesis retrieval.',
    },
    {
        term: 'Protected Holdout',
        summary: 'Sealed final chronological 20% slice of historical archives kept strictly locked to prevent overfitting and data leakage.',
        safetyNote: 'Holdout metrics and distribution statistics are never surfaced in search or research prompts.',
    },
    {
        term: 'Strategy Validation',
        summary: 'Multi-stage lifecycle verifying deterministic historical performance, out-of-sample stability, and cost sensitivity before a template can become a Demo Candidate.',
        safetyNote: 'Registered research templates are never auto-promoted into live or demo execution.',
    },
    {
        term: 'Human Override',
        summary: 'Any manual edit (SL/TP move, breakeven, partial close, or full close) made directly inside MetaTrader 5.',
        safetyNote: 'Human authority ALWAYS overrides AI. CONFLUENCE AI immediately suspends AI management on that position and locks the consumed signal.',
    },
    {
        term: 'Execution Grant',
        summary: 'Short-lived, HMAC-signed, account-bound, terminal-bound, and EA-boot-bound authorization limiting symbol, positions, and max entries.',
        safetyNote: 'Automatically revoked on restart, account switch, expiry, or Emergency Stop.',
    },
    {
        term: 'Feed Quarantine',
        summary: 'Safety state triggered when workstation time or broker-to-UTC timestamp alignment has not been independently certified.',
        safetyNote: 'Blocks demo execution grants while preserving raw quarantined records untouched for auditability.',
    },
];

export function GlossaryDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
    useEffect(() => {
        if (!open) return;
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [open, onClose]);

    if (!open) return null;
    return (
        <div
            className="fixed inset-0 z-50 flex justify-end"
            style={{ background: 'rgba(14, 24, 19, 0.45)', backdropFilter: 'blur(2px)' }}
            role="dialog"
            aria-modal="true"
            aria-label="Operator concept guide"
        >
            <div className="h-full w-full max-w-md overflow-y-auto p-6" style={{ background: 'var(--bg-surface)', borderLeft: '1px solid var(--border-subtle)' }}>
                <div className="flex items-center justify-between gap-3 pb-4 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                    <div>
                        <div className="eyebrow-rule mb-1">Operator Reference</div>
                        <h2 className="font-editorial text-xl" style={{ color: 'var(--text-primary)' }}>
                            Key Laboratory Concepts
                        </h2>
                    </div>
                    <button type="button" onClick={onClose} aria-label="Close glossary" className="cf-btn cf-btn-ghost p-2 min-h-0">
                        <IconX size={18} />
                    </button>
                </div>
                <div className="mt-4 space-y-3">
                    {OPERATOR_GLOSSARY.map((item) => (
                        <div key={item.term} className="cf-card-soft p-3.5">
                            <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                                {item.term}
                            </div>
                            <p className="mt-1 text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                                {item.summary}
                            </p>
                            <p className="mt-1.5 text-[11px] font-medium" style={{ color: 'var(--accent)' }}>
                                Safeguard: {item.safetyNote}
                            </p>
                        </div>
                    ))}
                </div>
            </div>
        </div>
    );
}
