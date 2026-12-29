export const REPO_URL = 'https://github.com/ivanleedorillo-ops/CONFLUENCE-AI';
export const PORTFOLIO_URL = 'https://ivanleedorillo-ops.github.io/Dorillo-Portfolio/';
export const GITHUB_PROFILE_URL = 'https://github.com/ivanleedorillo-ops';

export function assetUrl(path: string): string {
  const base = import.meta.env.BASE_URL || '/CONFLUENCE-AI/';
  return `${base}${path.replace(/^\//, '')}`;
}

export interface CapabilityItem {
  title: string;
  tag: string;
  description: string;
}

export const CAPABILITIES: CapabilityItem[] = [
  {
    title: 'Historical Market Analysis',
    tag: 'Read-Only Data',
    description:
      'Checksummed Parquet OHLCV archives with spread quality grading, maintenance/weekend gap classification, and cross-dataset overlap auditing.',
  },
  {
    title: 'Deterministic Backtesting',
    tag: 'Reproducible Python',
    description:
      'Next-bar-open execution engine with explicit bid/ask spread, slippage, round-turn commission, conservative intrabar SL/TP resolution, and cost sensitivity.',
  },
  {
    title: 'Five-Agent Collaboration',
    tag: 'Bounded Schemas',
    description:
      'Five specialized roles (Market, Strategy, Risk, Reviewer, Coordinator) backed by strict Pydantic schemas and a Deterministic Evidence Guard.',
  },
  {
    title: 'Adaptive Research Memory',
    tag: 'Append-Only JSONL',
    description:
      'Structured local memory with epistemic labels, holdout-leakage blocking, non-destructive correction overlays, and 2-axis failure classification.',
  },
  {
    title: 'Scientific Experiment Tracking',
    tag: '60/20/20 Protocol',
    description:
      'Chronological training/validation splits, sealed protected holdouts, passive benchmark comparisons, trial accounting, and honest negative-result retention.',
  },
  {
    title: 'Guarded MT5 Demo Integration',
    tag: 'Zero-DLL Bridge',
    description:
      'Isolated local file IPC with 21-field HMAC-SHA256 verification, single-instance EA lock, official ACCOUNT_TRADE_MODE_DEMO checks, and 5 distinct broker IDs.',
  },
  {
    title: 'Dual-Engine Local Operation',
    tag: 'Engine A + Engine B',
    description:
      'Engine A observes live MT5 markets and risk state while Engine B runs offline research, backtesting, and post-trade review without mutating frozen strategies.',
  },
  {
    title: 'Deterministic Risk Governance',
    tag: 'Fail-Closed Gate',
    description:
      'Independent allocated strategy capital cap, strict 0.01-lot volume flooring, mandatory protective stop-loss, human override precedence, and non-liquidating emergency stop.',
  },
];

export interface ScreenshotItem {
  id: string;
  title: string;
  category: string;
  src: string;
  alt: string;
  caption: string;
}

export const SCREENSHOTS: ScreenshotItem[] = [
  {
    id: 'overview-light',
    title: 'Unified Intelligence Overview',
    category: 'Workspace',
    src: 'screenshots/overview-light.png',
    alt: 'CONFLUENCE AI Unified Intelligence Overview workspace in Light Editorial theme showing synthetic demo sandbox telemetry and operator readiness sequence.',
    caption: 'Command center showing live non-executing status, 10-step operator onboarding, and separated broker vs. allocated capital (Synthetic Demo Sandbox).',
  },
  {
    id: 'terminal-light',
    title: 'MT5 Trading Terminal',
    category: 'Workspace',
    src: 'screenshots/terminal-light.png',
    alt: 'CONFLUENCE AI Trading Terminal workspace showing interactive XAUUSD candlestick chart, quarantined feed warning, and guarded session controls.',
    caption: 'Interactive candlestick chart with quarantine provenance banner and fail-closed session controls (Synthetic Demo Sandbox).',
  },
  {
    id: 'agents-light',
    title: 'AI Research Team',
    category: 'Research',
    src: 'screenshots/agents-light.png',
    alt: 'CONFLUENCE AI Research Team workspace separating configured roles from live runtime worker activity and showing the 7-stage pipeline.',
    caption: 'Five specialized research roles with honest DB Configured vs. live Runtime State separation and deterministic pipeline stages.',
  },
  {
    id: 'learning-light',
    title: 'Adaptive Learning Center',
    category: 'Research',
    src: 'screenshots/learning-light.png',
    alt: 'CONFLUENCE AI Adaptive Learning Center showing epistemic distinction guide, verified memory counts, and correction overlays.',
    caption: 'Epistemic taxonomy separating stored records, verified training-scope memory, unverified hypotheses, and quarantined evidence.',
  },
  {
    id: 'backtesting-light',
    title: 'Historical Backtesting',
    category: 'Simulation',
    src: 'screenshots/backtesting-light.png',
    alt: 'CONFLUENCE AI Historical Backtesting ledger displaying honest mixed synthetic runs with locked protected holdouts.',
    caption: 'Searchable deterministic simulation archive with locked protected holdouts and honest mixed/negative synthetic demonstration runs.',
  },
  {
    id: 'risk-safety-light',
    title: 'Risk & Safety Center',
    category: 'Governance',
    src: 'screenshots/risk-safety-light.png',
    alt: 'CONFLUENCE AI Risk and Safety Center featuring configured ceilings, read-only position sizing preview, and ten activation gates.',
    caption: 'Configured deterministic loss caps, interactive read-only lot-flooring calculator, and transparent 10-gate demo readiness board.',
  },
  {
    id: 'overview-dark',
    title: 'Deep Pine Dark Theme',
    category: 'Design System',
    src: 'screenshots/overview-dark.png',
    alt: 'CONFLUENCE AI Unified Intelligence Overview rendered in Deep Pine Dark theme.',
    caption: 'Cohesive Deep Pine dark mode harmonized with Dorillo Portfolio for extended low-glare local laboratory monitoring.',
  },
  {
    id: 'mobile-overview',
    title: 'Responsive Mobile Interface',
    category: 'Responsive',
    src: 'screenshots/mobile-overview.png',
    alt: 'CONFLUENCE AI Overview adapted cleanly for 390px mobile viewport with zero horizontal overflow.',
    caption: 'Single-column mobile layout with collapsible navigation drawer and accessible touch targets (390×844 verified).',
  },
];

export interface AgentRole {
  id: string;
  step: string;
  name: string;
  focus: string;
  inputs: string;
  outputs: string;
  guardrail: string;
}

export const AGENT_ROLES: AgentRole[] = [
  {
    id: 'market',
    step: '01',
    name: 'Market Analyst',
    focus: 'Regime diagnostics & falsifiable hypotheses',
    inputs: 'Training-only OHLCV summary features, autocorrelation, volatility, and spread quality grade.',
    outputs: 'Structured falsifiable hypothesis with explicit assumptions and disconfirmation criteria.',
    guardrail: 'Cannot read protected holdouts; Evidence Guard blocks contradictory autocorrelation claims.',
  },
  {
    id: 'strategy',
    step: '02',
    name: 'Strategy Researcher',
    focus: 'Approved template & parameter specification',
    inputs: 'Market Analyst hypothesis plus verified training-scope research memory.',
    outputs: 'Strict Pydantic selection from registered deterministic templates (no arbitrary code generation).',
    guardrail: 'Cannot invent executable code or silently override operator-pinned experiment parameters.',
  },
  {
    id: 'risk',
    step: '03',
    name: 'Risk Analyst',
    focus: 'Execution-cost, exposure & failure-mode critique',
    inputs: 'Deterministic contract size, per-lot vs. per-position commission, notional ratio, and stop rules.',
    outputs: 'Adversarial risk critique challenging leverage, spread sensitivity, and regime fragility.',
    guardrail: 'Evidence Guard checks unit accuracy; never overrides deterministic risk ceilings.',
  },
  {
    id: 'backtester',
    step: '04',
    name: 'Deterministic Backtester (Python)',
    focus: 'Sole authoritative numerical evaluator',
    inputs: 'Checksummed Parquet series, pinned strategy parameters, spread/slippage/commission config.',
    outputs: 'Exact trade ledger, realized & marked equity curves, drawdown, benchmark OOS excess, cost stress.',
    guardrail: '100% deterministic Python simulation — LLM agents never compute or modify performance numbers.',
  },
  {
    id: 'reviewer',
    step: '05',
    name: 'Backtest Reviewer',
    focus: 'Out-of-sample scrutiny & overfitting detection',
    inputs: 'Compact deterministic digest (cep_v1.5.2) with IS/OOS splits, walk-forward folds, and costs.',
    outputs: 'Structured audit classifying weaknesses vs. infrastructure errors without cherry-picking.',
    guardrail: 'Explicitly distinguishes negative profitability from relative benchmark outperformance.',
  },
  {
    id: 'coordinator',
    step: '06',
    name: 'Research Coordinator',
    focus: 'Evidence synthesis & next-step governance',
    inputs: 'All agent outputs, Evidence Guard report, and authoritative deterministic simulation metrics.',
    outputs: 'Final evidence-based conclusion persisted to append-only JSONL memory and human-approval queue.',
    guardrail: 'Zero broker execution access; cannot auto-promote candidates or launch unattended runs.',
  },
];

export const LEARNING_STEPS = [
  { step: '01', name: 'Observe', desc: 'Collect checksummed historical archives or read-only MT5 market diagnostics.' },
  { step: '02', name: 'Analyze', desc: 'Compute deterministic market features, spread quality, and regime statistics.' },
  { step: '03', name: 'Test', desc: 'Run reproducible next-bar-open backtests with explicit execution-cost sensitivity.' },
  { step: '04', name: 'Review', desc: 'Audit results across all five roles and classify failures vs. strategy weaknesses.' },
  { step: '05', name: 'Remember', desc: 'Append verified findings and correction overlays to local JSONL research memory.' },
  { step: '06', name: 'Propose', desc: 'Generate falsifiable follow-up hypotheses scoped strictly to training partitions.' },
  { step: '07', name: 'Validate', desc: 'Require explicit operator approval before running new tests or advancing stages.' },
];

export interface RoadmapMilestone {
  version: string;
  title: string;
  status: 'Implemented' | 'Offline Verified' | 'Live Non-Executing Verified' | 'Live Demo Infra Verified' | 'Pending Authorization';
  tone: 'success' | 'info' | 'warning';
  detail: string;
}

export const ROADMAP_ITEMS: RoadmapMilestone[] = [
  {
    version: 'V1.0 – V1.5',
    title: 'Deterministic Engine, Evidence Guard & Multi-Year Library',
    status: 'Implemented',
    tone: 'success',
    detail: 'Reproducible backtesting, 5-agent schemas, hard token budgets, pre-exposure 60/20/20 partitions, and 291,515 registered historical bars.',
  },
  {
    version: 'V1.6 – V1.7.3',
    title: 'Adaptive Memory, Trial Accounting & Protected Paper Replay',
    status: 'Offline Verified',
    tone: 'success',
    detail: 'Append-only memory with correction overlays, failure taxonomy, V1.6.2 matched learning harness, and 21 frozen V1.7.3 experimental arms (awaiting separate run approval).',
  },
  {
    version: 'V1.8 – V1.9.2b',
    title: 'Unified Workspace, Clock Verification & Native Demo Infrastructure Proof',
    status: 'Live Demo Infra Verified',
    tone: 'info',
    detail: '14-page Dorillo-aligned workspace, winter-only UTC+2 clock normalization, `.cmd.txt` authenticated IPC, and verified single-trade native demo fill + manual SL override + halt-first closure (classified exclusively as infrastructure test; not strategy profitability).',
  },
  {
    version: 'V1.9.3 – V2.0-rc1',
    title: 'Autonomous Dual-Engine Supervision, Isolation & Bounded Demo Runtime',
    status: 'Offline Verified',
    tone: 'success',
    detail: 'Engine A 11-state lifecycle & passive disconnect recovery, Engine B 13-state workload & storage/env isolation, 16 GB local Resource Guard, hard memory_eligible gate, 6 separated performance buckets, and V1.9.5 bounded autonomous demo runtime.',
  },
  {
    version: 'Next Gate',
    title: '2-Hour Live Observation, Strategy Validation & Matched Learning Benchmark',
    status: 'Pending Authorization',
    tone: 'warning',
    detail: 'Awaits separate operator authorizations for 2-hour read-only soak, V1.7.3/V1.6.2 historical studies, and supervised demo cohorts once a strategy passes validation. Real-money execution remains permanently prohibited.',
  },
];

export const DOC_LINKS = [
  { title: 'Installation & Quick Start', desc: 'Windows 11 / XAMPP / Python 3.12 setup and zero-credential synthetic demo.', href: `${REPO_URL}#quick-start` },
  { title: 'V2.0 Release Architecture & Acceptance', desc: 'Engine A/B lifecycles, isolation boundaries, learning semantics, and release criteria.', href: `${REPO_URL}/blob/main/docs/V2_0_INTEGRATED_RELEASE_REPORT.md` },
  { title: 'System Architecture', desc: 'Dual-engine separation, local storage boundaries, and component contracts.', href: `${REPO_URL}/blob/main/docs/ARCHITECTURE.md` },
  { title: 'Research Methodology', desc: 'Chronological splits, protected holdouts, benchmark discipline, and cost realism.', href: `${REPO_URL}/blob/main/docs/RESEARCH_METHODOLOGY.md` },
  { title: 'Native MT5 Integration', desc: 'Zero-DLL MQL5 bridge, `.cmd.txt` HMAC-SHA256 IPC, and 5-ID reconciliation.', href: `${REPO_URL}/blob/main/docs/MT5_INTEGRATION.md` },
  { title: 'Demo Execution Runbook', desc: 'Non-circular 10-point activation gates and halt-first verification procedures.', href: `${REPO_URL}/blob/main/docs/DEMO_EXECUTION_RUNBOOK.md` },
  { title: 'Risk Management Policy', desc: 'Allocated capital cap, strict 0.01-lot flooring, loss breakers, and manual override.', href: `${REPO_URL}/blob/main/docs/RISK_MANAGEMENT.md` },
  { title: 'Clock Recovery Runbook', desc: 'Windows Time diagnostics, MetaQuotes-Demo winter policy, and DST rules.', href: `${REPO_URL}/blob/main/docs/CLOCK_RECOVERY_RUNBOOK.md` },
  { title: 'Local Operation Guide', desc: 'Headless Engine A & Engine B PowerShell supervision and clean shutdown.', href: `${REPO_URL}/blob/main/docs/LOCAL_OPERATION_GUIDE.md` },
  { title: 'Changelog', desc: 'Versioned history of verified engineering milestones from V1.0 through V2.0.0-rc1.', href: `${REPO_URL}/blob/main/CHANGELOG.md` },
  { title: 'Roadmap & Status', desc: 'Honest separation of implemented, verified, and pending-authorization work.', href: `${REPO_URL}/blob/main/ROADMAP.md` },
];
