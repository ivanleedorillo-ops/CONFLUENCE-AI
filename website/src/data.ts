export const REPO_URL = 'https://github.com/ivanleedorillo-ops/CONFLUENCE-AI';
export const PORTFOLIO_URL = 'https://ivanleedorillo-ops.github.io/Dorillo-Portfolio/';
export const GITHUB_PROFILE_URL = 'https://github.com/ivanleedorillo-ops';

export function assetUrl(path: string): string {
  const base = import.meta.env.BASE_URL || '/CONFLUENCE-AI/';
  return `${base}${path.replace(/^\//, '')}`;
}

export interface ProductPillar {
  title: string;
  tag: string;
  description: string;
}

export const PRODUCT_PILLARS: ProductPillar[] = [
  {
    title: 'Market Observation',
    tag: 'XAUUSD Focus',
    description:
      'Watch live gold prices, spreads, and multi-timeframe completed candlesticks from MetaTrader 5 locally without exposing execution authority.',
  },
  {
    title: 'Evidence-Based Research',
    tag: 'Five AI Roles',
    description:
      'Run timed local deterministic research sessions (5m to 60m) or separately authorized NVIDIA NIM sessions governed by strict evidence rules.',
  },
  {
    title: 'Deterministic Backtesting',
    tag: 'Reproducible Python',
    description:
      'Every numerical metric is calculated in Python with next-bar-open fills, explicit spreads, slippage, commissions, and 1x–3x cost stress.',
  },
  {
    title: 'Risk Management',
    tag: 'Fail-Closed Gate',
    description:
      'Caps strategy capital separately from demo balances, enforces strict 0.01-lot flooring without rounding upward, and requires protective stop-losses.',
  },
  {
    title: 'Controlled Demo Execution',
    tag: 'Demo-Only Bridge',
    description:
      'Native zero-DLL MQL5 bridge with HMAC-SHA256 verification, account-switch revocation, human override precedence, and permanent real-account blocking.',
  },
  {
    title: 'Research Memory',
    tag: 'Append-Only Ledger',
    description:
      'Preserves verified patterns, mistakes, rejected strategies, and correction overlays locally while keeping sealed holdouts strictly locked.',
  },
];

export interface WorkflowStep {
  step: number;
  title: string;
  summary: string;
  detail: string;
  safeguard: string;
}

export const HOW_IT_WORKS_STEPS: WorkflowStep[] = [
  {
    step: 1,
    title: 'Observe',
    summary: 'Connect MetaTrader 5 locally in read-only mode.',
    detail:
      'Engine A reads XAUUSD quotes, spreads, account verification, and completed candle bars through the local zero-DLL bridge while keeping broker orders disabled.',
    safeguard: 'Real-money accounts are permanently blocked to read-only observation.',
  },
  {
    step: 2,
    title: 'Research',
    summary: 'Generate falsifiable gold strategy hypotheses.',
    detail:
      'Five specialized research roles study gold regimes, select approved deterministic strategy templates, and critique exposure using training-scope memory only.',
    safeguard: 'AI agents never write arbitrary executable code or access sealed holdouts.',
  },
  {
    step: 3,
    title: 'Test',
    summary: 'Simulate deterministically with realistic execution costs.',
    detail:
      'Python evaluates every candidate across chronological training and validation windows under explicit spread, slippage, commission, and 1.5x–3.0x cost stress.',
    safeguard: 'All numerical calculations come from deterministic Python, never LLM guesses.',
  },
  {
    step: 4,
    title: 'Validate',
    summary: 'Apply strict statistical and drawdown gates.',
    detail:
      'Candidates must pass minimum sample size (>=30 train and >=30 validation trades), Holm-adjusted significance, Deflated Sharpe Ratio, and the 5% drawdown cap.',
    safeguard: 'Shorter research runs never weaken qualification thresholds.',
  },
  {
    step: 5,
    title: 'Execute when authorized',
    summary: 'Operate strictly on a verified MT5 demo account.',
    detail:
      'Only after a strategy earns independent validation and the operator explicitly reviews and signs a time-limited demo grant can bounded execution run.',
    safeguard: 'Auto Trading stays Unavailable whenever any safety or strategy gate is unmet.',
  },
  {
    step: 6,
    title: 'Review',
    summary: 'Audit outcomes and update structured memory.',
    detail:
      'Every trade records before-entry rationale, during-position events, manual overrides, and actual costs, keeping infrastructure tests separate from autonomous results.',
    safeguard: 'Negative findings and rejected ideas are preserved honestly as scientific evidence.',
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
    title: 'Overview',
    category: 'Daily Workspace',
    src: 'screenshots/overview-light.png',
    alt: 'CONFLUENCE AI V2.1 Overview workspace in Light Editorial theme showing four primary controls, XAUUSD chart, and plain-English AI activity (Synthetic Sandbox).',
    caption: 'Daily trader-first command screen with Power AI, Data Gathering, AI Research, Auto Trading status, XAUUSD chart, and live plain-English activity (Synthetic Sandbox).',
  },
  {
    id: 'trading-light',
    title: 'Trading',
    category: 'Gold Terminal',
    src: 'screenshots/trading-light.png',
    alt: 'CONFLUENCE AI V2.1 Trading workspace showing interactive XAUUSD candlestick chart with overlays and contextual Positions/History tabs (Synthetic Sandbox).',
    caption: 'Chart-first XAUUSD terminal with M1–D1 selector, SMA/EMA overlays, bid/ask/spread display, and click-to-open Trade Explanation Drawer (Synthetic Sandbox).',
  },
  {
    id: 'laboratory-research-light',
    title: 'Research',
    category: 'AI Laboratory',
    src: 'screenshots/laboratory-research-light.png',
    alt: 'CONFLUENCE AI V2.1 AI Laboratory Research tab with duration presets, progress tracking, and preserved scientific guardrails (Synthetic Sandbox).',
    caption: 'Timed research control (Quick 5m, Standard 15m, Deep 30m, Extended 60m, Custom) defaulting to local deterministic analysis (Synthetic Sandbox).',
  },
  {
    id: 'agents-light',
    title: 'AI Team',
    category: 'AI Laboratory',
    src: 'screenshots/agents-light.png',
    alt: 'CONFLUENCE AI V2.1 Five-Agent Research Team showing trader-friendly roles and honest idle/unavailable external inference states (Synthetic Sandbox).',
    caption: 'Five specialized research roles with plain-English duties and transparent Local Deterministic vs. grant-gated NVIDIA status (Synthetic Sandbox).',
  },
  {
    id: 'data-library-light',
    title: 'Data Library',
    category: 'AI Laboratory',
    src: 'screenshots/data-library-light.png',
    alt: 'CONFLUENCE AI V2.1 Data Library showing XAUUSD primary datasets, locked sealed holdouts, and 2,721 locked quarantined observations (Synthetic Sandbox).',
    caption: 'Checksummed gold historical library displaying locked sealed confirmation partitions and preserved read-only EURUSD archives (Synthetic Sandbox).',
  },
  {
    id: 'performance-light',
    title: 'Performance',
    category: 'Analytics',
    src: 'screenshots/performance-light.png',
    alt: 'CONFLUENCE AI V2.1 Performance workspace showing mandatory 5-bucket evidence separation and honest empty state for autonomous demo trades (Synthetic Sandbox).',
    caption: 'Independent performance filters separating Autonomous Demo Trades, Historical Backtests, Paper Simulation, Infrastructure Tests, and Manual Overrides (Synthetic Sandbox).',
  },
  {
    id: 'account-settings-light',
    title: 'Account Settings',
    category: 'Settings',
    src: 'screenshots/account-settings-light.png',
    alt: 'CONFLUENCE AI V2.1 Trading Account Settings showing masked MT5 demo details, allocated capital configuration, and small-balance lot-flooring table (Synthetic Sandbox).',
    caption: 'Password-free MT5 account detection, automatic switch protection, allocated capital cap, and small-balance sizing disclosure (Synthetic Sandbox).',
  },
  {
    id: 'advanced-diagnostics-light',
    title: 'Advanced Diagnostics',
    category: 'Governance',
    src: 'screenshots/advanced-diagnostics-light.png',
    alt: 'CONFLUENCE AI V2.1 Advanced Diagnostics showing activation gates, clock checks, bridge protocol identity, and durable audit trail (Synthetic Sandbox).',
    caption: 'Deep engineering visibility tucked cleanly into Settings — exposing gates, clock integrity, boot IDs, and audit logs without cluttering daily trading (Synthetic Sandbox).',
  },
];

export interface AuthorityBoundary {
  component: string;
  role: string;
  permitted: string;
  prohibited: string;
}

export const AUTHORITY_BOUNDARIES: AuthorityBoundary[] = [
  {
    component: 'NVIDIA Research Agents (Optional)',
    role: 'Structured hypothesis & review reasoning',
    permitted: 'Propose hypotheses, select registered templates, critique risk, summarize evidence.',
    prohibited: 'Zero broker access, zero order submission, zero code execution, zero holdout reads.',
  },
  {
    component: 'Deterministic Backtesting (Python)',
    role: 'Sole numerical truth authority',
    permitted: 'Replay historical bars with explicit spread, slippage, commission, and statistical tests.',
    prohibited: 'Never fabricates candles, never accesses sealed holdouts without authorization.',
  },
  {
    component: 'Risk Engine',
    role: 'Fail-closed exposure & sizing gate',
    permitted: 'Enforce allocated capital cap, <=1% trade risk, strict 0.01-lot flooring, and 5% DD halt.',
    prohibited: 'Never rounds volume upward to force a trade on small demo balances.',
  },
  {
    component: 'Execution Gateway & MQL5 Bridge',
    role: 'Local-only authenticated demo transport',
    permitted: 'Verify DEMO account mode, boot-ID-bound signed grants, and 5 independent broker IDs.',
    prohibited: 'Real-money accounts permanently blocked; zero DLL imports; zero silent retries.',
  },
  {
    component: 'Human Operator',
    role: 'Final authority & manual precedence',
    permitted: 'Start/stop lab, switch MT5 accounts, approve bounded demo grants, override trades in MT5.',
    prohibited: 'Emergency Stop halts new entries cleanly without auto-liquidating open positions.',
  },
];

export interface ExperimentMilestone {
  number: number;
  title: string;
  objective: string;
  status: 'Completed' | 'Not Ready' | 'Planned';
  tone: 'success' | 'warning' | 'info';
  detail: string;
}

export const SIX_EXPERIMENT_ROADMAP: ExperimentMilestone[] = [
  {
    number: 1,
    title: 'Experiment 1',
    objective: 'Native demo execution and human override',
    status: 'Completed',
    tone: 'success',
    detail:
      'Verified end-to-end native XAUUSD demo fill, 5-ID reconciliation, 0.31s manual stop-loss override detection, and halt-first manual closure (+$12.29 infrastructure test, permanently excluded from strategy metrics).',
  },
  {
    number: 2,
    title: 'Experiment 2',
    objective: 'Dual-engine operational reliability',
    status: 'Completed',
    tone: 'success',
    detail:
      'Completed 120 continuous minutes of concurrent Engine A + Engine B operation with NTFS atomic recovery plus a 30-minute live passive soak (179/179 live heartbeats, 0 broker orders).',
  },
  {
    number: 3,
    title: 'Experiment 3',
    objective: 'Autonomous XAUUSD demo trading',
    status: 'Not Ready',
    tone: 'warning',
    detail:
      'Currently blocked: zero XAUUSD strategies have passed statistical qualification yet (NO_VALIDATED_STRATEGY_AVAILABLE), alongside pending clock synchronization, boot-ID handshake, and explicit operator approval.',
  },
  {
    number: 4,
    title: 'Experiment 4',
    objective: 'Repeated autonomous trading consistency',
    status: 'Planned',
    tone: 'info',
    detail: 'Evaluate repeatable bounded XAUUSD demo behavior across multiple authorized sessions after Experiment 3 completes.',
  },
  {
    number: 5,
    title: 'Experiment 5',
    objective: 'Controlled learning-effectiveness measurement',
    status: 'Planned',
    tone: 'info',
    detail: 'Predeclared matched Arms A/B/C study comparing memory-assisted research vs. baseline under identical compute and data bounds.',
  },
  {
    number: 6,
    title: 'Experiment 6',
    objective: 'Long-term system reliability and performance',
    status: 'Planned',
    tone: 'info',
    detail: 'Extended XAUUSD reliability, broker cost calibration, and long-horizon risk governance verification.',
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
  { id: 'market', step: '01', name: 'Market Analyst', focus: 'Studies market behavior', inputs: 'XAUUSD training-only OHLCV features & spread quality.', outputs: 'Falsifiable gold regime hypothesis.', guardrail: 'Cannot access sealed holdouts.' },
  { id: 'strategy', step: '02', name: 'Strategy Researcher', focus: 'Develops trading ideas', inputs: 'Hypothesis + verified training-scope memory.', outputs: 'Approved deterministic template parameters.', guardrail: 'Zero arbitrary code execution.' },
  { id: 'risk', step: '03', name: 'Risk Analyst', focus: 'Evaluates potential losses', inputs: 'Contract size, lot floor, stop rules, cost stress.', outputs: 'Adversarial exposure critique.', guardrail: 'Cannot override risk caps.' },
  { id: 'reviewer', step: '04', name: 'Backtest Reviewer', focus: 'Checks historical results', inputs: 'Deterministic Python IS/OOS & stress digest.', outputs: 'Statistical & drawdown qualification audit.', guardrail: 'Cannot fabricate metrics.' },
  { id: 'coordinator', step: '05', name: 'Research Coordinator', focus: 'Summarizes findings', inputs: 'All agent outputs & deterministic metrics.', outputs: 'Append-only memory entry & follow-up proposal.', guardrail: 'Zero broker execution authority.' },
];

export const TECH_STACK = [
  { layer: 'Web Workspace', stack: 'Laravel 13 · Inertia · React 19 · TypeScript · Tailwind CSS 4 · Vite 7' },
  { layer: 'Quantitative Engine', stack: 'Python 3.12 · Pandas · NumPy · PyArrow Parquet · Pydantic v2' },
  { layer: 'Native MT5 Bridge', stack: 'MQL5 Zero-DLL Expert Advisor · Local HMAC-SHA256 `.cmd.txt` IPC' },
  { layer: 'Storage & Memory', stack: 'MariaDB / SQLite · Atomic NTFS Checkpoints · Append-Only JSONL Ledgers' },
  { layer: 'Optional AI Reasoning', stack: 'Local Deterministic Default · Opt-In Grant-Gated NVIDIA NIM (Qwen 4)' },
];

export const DOC_LINKS = [
  { title: 'README & Quick Start', desc: 'Complete V2.1 overview, installation steps, and synthetic demonstration guide.', href: `${REPO_URL}#readme` },
  { title: 'System Architecture', desc: 'Engine A / Engine B separation, authority boundaries, and local storage design.', href: `${REPO_URL}/blob/main/docs/ARCHITECTURE.md` },
  { title: 'Research Methodology', desc: 'Chronological splits, locked holdouts, statistical qualification, and cost realism.', href: `${REPO_URL}/blob/main/docs/RESEARCH_METHODOLOGY.md` },
  { title: 'Native MT5 Integration', desc: 'Zero-DLL MQL5 bridge, authenticated local IPC, and 5-ID reconciliation.', href: `${REPO_URL}/blob/main/docs/MT5_INTEGRATION.md` },
  { title: 'Risk Management Policy', desc: 'Allocated capital cap, strict 0.01-lot flooring, and manual override precedence.', href: `${REPO_URL}/blob/main/docs/RISK_MANAGEMENT.md` },
  { title: 'Roadmap & Changelog', desc: 'Verified milestones through V2.1 and the six-experiment XAUUSD roadmap.', href: `${REPO_URL}/blob/main/ROADMAP.md` },
];
