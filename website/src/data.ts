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
    title: 'Real-Time Gold Charting',
    tag: 'Lightweight Charts v5',
    description:
      'Interactive TradingView Lightweight Charts powered by authoritative read-only MetaTrader 5 operational bars, forming candles, Bid/Ask lines, and honest 10-state feed status.',
  },
  {
    title: 'Adaptive & Hybrid Research',
    tag: 'Engine B V2.2.0-rc4',
    description:
      'Defaults to zero-cost Local Deterministic adaptive research with memory retrieval & duplicate prevention; includes opt-in NVIDIA Hybrid orchestration (1 model executing 5 specialized roles via JSON Object Mode, compact semantic contracts, deterministic v5.3 provenance assembly, hardened Evidence Guard, and two-step authorization — Phase B.2c live-verified 15/15; live Phase C/D pending bounded authorization).',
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
    title: 'Overview (Light)',
    category: 'Daily Workspace',
    src: 'screenshots/overview-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Overview workspace in Light Editorial theme with interactive TradingView Lightweight Charts gold chart, four primary controls, and AI activity (Synthetic Sandbox).',
    caption: 'Daily trader-first command screen with Power AI, Data Gathering, AI Research, Auto Trading status, live-capable XAUUSD Lightweight Chart, and plain-English AI activity (Synthetic Sandbox).',
  },
  {
    id: 'overview-dark',
    title: 'Overview (Dark)',
    category: 'Deep Pine Theme',
    src: 'screenshots/overview-dark.png',
    alt: 'CONFLUENCE AI V2.1.1 Overview workspace in Deep Pine dark theme with high-contrast TradingView Lightweight Charts candlestick view (Synthetic Sandbox).',
    caption: 'Deep Pine dark mode tuned for extended chart monitoring with calm gold and pine highlights (Synthetic Sandbox).',
  },
  {
    id: 'trading-light',
    title: 'Trading Workspace (Light)',
    category: 'Gold Terminal',
    src: 'screenshots/trading-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Trading workspace showing full-width TradingView Lightweight Charts XAUUSD candlestick terminal with Bid/Ask lines and contextual tabs (Synthetic Sandbox).',
    caption: 'Chart-first XAUUSD terminal featuring TradingView Lightweight Charts v5, M1–D1 selector, forming candle support, Go to Live button, and Positions/History/Risk tabs (Synthetic Sandbox).',
  },
  {
    id: 'trading-dark',
    title: 'Trading Workspace (Dark)',
    category: 'Gold Terminal',
    src: 'screenshots/trading-dark.png',
    alt: 'CONFLUENCE AI V2.1.1 Trading workspace in Deep Pine dark theme with interactive XAUUSD chart and bid/ask strip (Synthetic Sandbox).',
    caption: 'Dark-theme gold charting workspace with consistent bid-aligned price scale, OHLC crosshair readout, and honest feed status badge (Synthetic Sandbox).',
  },
  {
    id: 'trading-indicators',
    title: 'Interactive Indicator Chart',
    category: 'Technical Overlays',
    src: 'screenshots/trading-indicators.png',
    alt: 'CONFLUENCE AI V2.1.1 TradingView Lightweight Charts displaying SMA 20, EMA 50, broker tick volume histogram, and RSI 14 sub-pane on synthetic XAUUSD data (Synthetic Sandbox).',
    caption: 'Optional display-only overlays (SMA 20, EMA 50, Broker Tick Volume, RSI 14, ATR 14) derived from displayed bars without mutating frozen strategy parameters (Synthetic Sandbox).',
  },
  {
    id: 'laboratory-research-light',
    title: 'AI Laboratory',
    category: 'Research',
    src: 'screenshots/laboratory-research-light.png',
    alt: 'CONFLUENCE AI V2.1.1 AI Laboratory Research tab with duration presets, progress tracking, and preserved scientific guardrails (Synthetic Sandbox).',
    caption: 'Timed research control (Quick 5m, Standard 15m, Deep 30m, Extended 60m, Custom) defaulting to local deterministic analysis (Synthetic Sandbox).',
  },
  {
    id: 'agents-light',
    title: 'Five-Agent Team',
    category: 'AI Laboratory',
    src: 'screenshots/agents-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Five-Agent Research Team showing trader-friendly roles and honest idle/unavailable external inference states (Synthetic Sandbox).',
    caption: 'Five specialized research roles with plain-English duties and transparent Local Deterministic vs. grant-gated NVIDIA status (Synthetic Sandbox).',
  },
  {
    id: 'memory-light',
    title: 'Research Knowledge',
    category: 'AI Laboratory',
    src: 'screenshots/memory-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Research Knowledge memory archive showing preserved hypotheses, negative findings, and correction overlays (Synthetic Sandbox).',
    caption: 'Append-only structured research memory preserving verified observations, falsified hypotheses, and non-destructive correction overlays (Synthetic Sandbox).',
  },
  {
    id: 'performance-light',
    title: 'Performance',
    category: 'Analytics',
    src: 'screenshots/performance-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Performance workspace showing mandatory 5-bucket evidence separation and honest empty state for autonomous demo trades (Synthetic Sandbox).',
    caption: 'Independent performance filters separating Autonomous Demo Trades, Historical Backtests, Paper Simulation, Infrastructure Tests, and Manual Overrides (Synthetic Sandbox).',
  },
  {
    id: 'account-settings-light',
    title: 'Account Settings',
    category: 'Settings',
    src: 'screenshots/account-settings-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Trading Account Settings showing masked MT5 demo details, allocated capital configuration, and small-balance lot-flooring table (Synthetic Sandbox).',
    caption: 'Password-free MT5 account detection, automatic switch protection, allocated capital cap, and small-balance sizing disclosure (Synthetic Sandbox).',
  },
  {
    id: 'advanced-diagnostics-light',
    title: 'Advanced Diagnostics',
    category: 'Governance',
    src: 'screenshots/advanced-diagnostics-light.png',
    alt: 'CONFLUENCE AI V2.1.1 Advanced Diagnostics showing activation gates, clock checks, bridge protocol identity, and durable audit trail (Synthetic Sandbox).',
    caption: 'Deep engineering visibility tucked cleanly into Settings — exposing gates, clock integrity, boot IDs, and audit logs without cluttering daily trading (Synthetic Sandbox).',
  },
  {
    id: 'mobile-trading',
    title: 'Mobile Trading View',
    category: 'Responsive',
    src: 'screenshots/mobile-trading.png',
    alt: 'CONFLUENCE AI V2.1.1 responsive mobile Trading workspace showing touch-friendly Lightweight Charts XAUUSD view (Synthetic Sandbox).',
    caption: 'Responsive mobile viewport with zero horizontal overflow, touch-enabled panning/zooming, and compact quote/OHLC readout (Synthetic Sandbox).',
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
  { layer: 'Interactive Charting', stack: 'TradingView Lightweight Charts v5.4.0 (Apache 2.0, locally bundled) · MT5 Read-Only Operational Buffer' },
  { layer: 'Quantitative Engine', stack: 'Python 3.12 · Pandas · NumPy · PyArrow Parquet · Pydantic v2' },
  { layer: 'Native MT5 Bridge', stack: 'MQL5 Zero-DLL Expert Advisor · Local HMAC-SHA256 `.cmd.txt` IPC' },
  { layer: 'Storage & Memory', stack: 'MariaDB / SQLite · Atomic NTFS Checkpoints · Append-Only JSONL Ledgers' },
  { layer: 'Optional AI Reasoning', stack: 'Local Deterministic Default · Opt-In Two-Step Grant-Gated NVIDIA NIM (1 Model, 5 Specialized Roles · Nemotron Phase B.2c Live Verified 15/15 via JSON Object + Compact Contracts · Live Phase C/D Pending)' },
];

export const DOC_LINKS = [
  { title: 'README & Quick Start', desc: 'Complete V2.2.0-rc4 prerelease status, installation steps, and synthetic demonstration guide.', href: `${REPO_URL}#readme` },
  { title: 'System Architecture', desc: 'Engine A / Engine B separation, real-time chart pipeline, and local storage design.', href: `${REPO_URL}/blob/main/docs/ARCHITECTURE.md` },
  { title: 'Research Methodology', desc: 'Chronological splits, locked holdouts, statistical qualification, and cost realism.', href: `${REPO_URL}/blob/main/docs/RESEARCH_METHODOLOGY.md` },
  { title: 'Native MT5 Integration', desc: 'Zero-DLL MQL5 bridge, authenticated local IPC, and 5-ID reconciliation.', href: `${REPO_URL}/blob/main/docs/MT5_INTEGRATION.md` },
  { title: 'Risk Management Policy', desc: 'Allocated capital cap, strict 0.01-lot flooring, and manual override precedence.', href: `${REPO_URL}/blob/main/docs/RISK_MANAGEMENT.md` },
  { title: 'Roadmap & Changelog', desc: 'Verified milestones through V2.2.0-rc4 and the six-experiment XAUUSD roadmap.', href: `${REPO_URL}/blob/main/ROADMAP.md` },
];
