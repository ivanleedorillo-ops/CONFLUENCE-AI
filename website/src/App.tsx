import React, { useEffect, useState } from 'react';
import { SyntheticChartDemo } from './SyntheticChartDemo';
import {
  assetUrl,
  AUTHORITY_BOUNDARIES,
  DOC_LINKS,
  GITHUB_PROFILE_URL,
  HOW_IT_WORKS_STEPS,
  PORTFOLIO_URL,
  PRODUCT_PILLARS,
  REPO_URL,
  SCREENSHOTS,
  SIX_EXPERIMENT_ROADMAP,
  TECH_STACK,
} from './data';

type Theme = 'light' | 'dark';

const NAV_ITEMS = [
  { label: 'Overview', href: '#features' },
  { label: 'How It Works', href: '#how-it-works' },
  { label: 'Interface', href: '#interface' },
  { label: 'Architecture', href: '#architecture' },
  { label: 'Safety', href: '#safety' },
  { label: 'Roadmap', href: '#roadmap' },
  { label: 'Install', href: '#install' },
];

export const App: React.FC = () => {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      const saved = localStorage.getItem('confluence_site_theme');
      return saved === 'dark' ? 'dark' : 'light';
    } catch {
      return 'light';
    }
  });
  const [mobileOpen, setMobileOpen] = useState(false);
  const [activeStep, setActiveStep] = useState(0);
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('confluence_site_theme', theme);
    } catch {
      // ignore storage errors
    }
  }, [theme]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setLightboxIndex(null);
        setMobileOpen(false);
      } else if (lightboxIndex !== null && e.key === 'ArrowRight') {
        setLightboxIndex((prev) => (prev === null ? null : (prev + 1) % SCREENSHOTS.length));
      } else if (lightboxIndex !== null && e.key === 'ArrowLeft') {
        setLightboxIndex((prev) => (prev === null ? null : (prev - 1 + SCREENSHOTS.length) % SCREENSHOTS.length));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [lightboxIndex]);

  const toggleTheme = () => setTheme((prev) => (prev === 'light' ? 'dark' : 'light'));
  const currentStep = HOW_IT_WORKS_STEPS[activeStep] ?? HOW_IT_WORKS_STEPS[0];
  const activeLightboxShot = lightboxIndex !== null ? SCREENSHOTS[lightboxIndex] : null;

  return (
    <>
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      {/* Sticky Editorial Navigation */}
      <header className="site-header">
        <div className="container nav-bar">
          <a href="#hero" className="brand-link" aria-label="CONFLUENCE AI Home">
            <img src={assetUrl('brand/brand-mark.svg')} alt="" width={32} height={32} className="brand-light" />
            <img src={assetUrl('brand/brand-mark-dark.svg')} alt="" width={32} height={32} className="brand-dark" />
            <span>
              <span className="brand-title">CONFLUENCE AI</span>
              <span className="brand-motto">Imagine. Plan. Build.</span>
            </span>
          </a>

          <nav className="nav-links" aria-label="Primary navigation">
            {NAV_ITEMS.map((item) => (
              <a key={item.href} href={item.href}>
                {item.label}
              </a>
            ))}
          </nav>

          <div className="nav-actions">
            <button
              type="button"
              className="btn btn-outline btn-icon"
              onClick={toggleTheme}
              aria-label={theme === 'light' ? 'Switch to Deep Pine dark theme' : 'Switch to Light Editorial theme'}
              title={theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme'}
            >
              {theme === 'light' ? (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                  <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
                </svg>
              ) : (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                  <circle cx="12" cy="12" r="4" />
                  <path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32l1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32l1.41-1.41" />
                </svg>
              )}
            </button>
            <a
              href={REPO_URL}
              target="_blank"
              rel="noreferrer"
              className="btn btn-primary nav-cta-desktop"
              style={{ padding: '0.52rem 0.95rem', fontSize: '0.82rem' }}
            >
              View on GitHub
            </a>
            <button
              type="button"
              className="btn btn-outline btn-icon mobile-toggle"
              onClick={() => setMobileOpen((v) => !v)}
              aria-expanded={mobileOpen}
              aria-label="Toggle mobile navigation"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                {mobileOpen ? <path d="M18 6L6 18M6 6l12 12" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
              </svg>
            </button>
          </div>
        </div>

        {mobileOpen && (
          <nav className="mobile-menu" aria-label="Mobile navigation">
            {NAV_ITEMS.map((item) => (
              <a key={item.href} href={item.href} onClick={() => setMobileOpen(false)}>
                {item.label}
              </a>
            ))}
            <a href={REPO_URL} target="_blank" rel="noreferrer" onClick={() => setMobileOpen(false)}>
              View on GitHub ↗
            </a>
          </nav>
        )}
      </header>

      <main id="main-content">
        {/* 1. HERO SECTION */}
        <section id="hero" className="hero">
          <div className="container hero-grid">
            <div>
              <span className="eyebrow">V2.1.3 Adaptive Research &amp; Gold Workspace · XAUUSD</span>
              <h1 className="font-editorial hero-title">
                CONFLUENCE <em>AI</em>
              </h1>
              <p className="font-mono" style={{ fontSize: '0.82rem', fontWeight: 700, color: 'var(--accent)', margin: '0 0 0.75rem', letterSpacing: '0.06em' }}>
                Imagine. Plan. Build.
              </p>
              <p className="hero-lead">
                A local-first, AI-assisted quantitative research laboratory focused on gold market analysis and
                controlled MT5 demo experimentation.
              </p>
              <div className="hero-actions">
                <a href={REPO_URL} target="_blank" rel="noreferrer" className="btn btn-primary">
                  View on GitHub ↗
                </a>
                <a href="#features" className="btn btn-outline">
                  Explore Features
                </a>
                <a href="#interface" className="btn btn-outline">
                  View Interface
                </a>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
                <span className="badge badge-brand">XAUUSD Primary Focus</span>
                <span className="badge badge-warning">Demo-Only · Real-Money Prohibited</span>
                <span className="badge">Apache 2.0 Open Source</span>
              </div>
            </div>

            <div className="hero-frame">
              <img
                src={assetUrl(theme === 'dark' ? 'screenshots/trading-dark.png' : 'screenshots/trading-light.png')}
                alt="CONFLUENCE AI V2.1.3 Adaptive Gold Research Workspace featuring TradingView Lightweight Charts rendered in Synthetic Demo Sandbox mode."
              />
              <div className="hero-caption">
                <span>CONFLUENCE AI V2.1.3 Trading Workspace (Synthetic Sandbox)</span>
                <span className="font-mono">TradingView Lightweight Charts · 5 Pages</span>
              </div>
            </div>
          </div>
        </section>

        {/* 2. PRODUCT OVERVIEW */}
        <section id="features" className="section section-alt">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Product Overview</span>
              <h2 className="font-editorial section-title">
                Trading clarity on the surface, <em>scientific rigor</em> underneath
              </h2>
              <p className="section-lead">
                Operate market observation, timed historical research, risk sizing, and performance auditing from five
                calm destinations — backed by deterministic Python calculations and strict MetaTrader 5 demo safeguards.
              </p>
            </div>
            <div className="grid-3">
              {PRODUCT_PILLARS.map((pillar) => (
                <article key={pillar.title} className="card">
                  <span className="badge badge-brand" style={{ marginBottom: '0.7rem' }}>
                    {pillar.tag}
                  </span>
                  <h3 style={{ margin: '0 0 0.45rem', fontSize: '1.02rem', fontWeight: 700 }}>{pillar.title}</h3>
                  <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{pillar.description}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* 3. HOW IT WORKS (INTERACTIVE 6-STEP SECTION) */}
        <section id="how-it-works" className="section">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">How It Works</span>
              <h2 className="font-editorial section-title">
                Six disciplined stages from <em>observation</em> to verified review
              </h2>
              <p className="section-lead">
                Select any stage below to inspect how CONFLUENCE AI moves from live gold observation to reproducible
                validation without blurring research hypotheses into broker authority.
              </p>
            </div>

            <div className="grid-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '0.6rem', marginBottom: '1.25rem' }} role="tablist" aria-label="How CONFLUENCE AI works">
              {HOW_IT_WORKS_STEPS.map((s, idx) => {
                const selected = idx === activeStep;
                return (
                  <button
                    key={s.step}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => setActiveStep(idx)}
                    className="card"
                    style={{
                      textAlign: 'left',
                      cursor: 'pointer',
                      padding: '0.85rem 1rem',
                      borderColor: selected ? 'var(--accent)' : 'var(--border-subtle)',
                      background: selected ? 'var(--accent-soft)' : 'var(--bg-surface)',
                    }}
                  >
                    <div className="font-mono" style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--accent)' }}>
                      0{s.step}
                    </div>
                    <div style={{ fontWeight: 700, fontSize: '0.9rem', marginTop: '0.2rem', color: 'var(--text-primary)' }}>
                      {s.title}
                    </div>
                  </button>
                );
              })}
            </div>

            <div className="card" style={{ padding: '1.5rem' }} role="tabpanel">
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', marginBottom: '0.65rem' }}>
                <h3 className="font-editorial" style={{ margin: 0, fontSize: '1.5rem' }}>
                  {currentStep.step}. {currentStep.title} — {currentStep.summary}
                </h3>
                <span className="badge badge-brand">Local-First Stage</span>
              </div>
              <p style={{ margin: '0 0 0.85rem', fontSize: '0.92rem', color: 'var(--text-secondary)', lineHeight: 1.65 }}>
                {currentStep.detail}
              </p>
              <div className="card-soft" style={{ fontSize: '0.84rem' }}>
                <strong style={{ color: 'var(--accent)' }}>Built-in Safeguard: </strong>
                <span style={{ color: 'var(--text-secondary)' }}>{currentStep.safeguard}</span>
              </div>
            </div>
          </div>
        </section>

        {/* 4. INTERFACE GALLERY (12 SANITIZED SCREENSHOTS + INTERACTIVE SYNTHETIC CHART DEMO + LIGHTBOX) */}
        <section id="interface" className="section section-alt">
          <div className="container" style={{ display: 'grid', gap: '2rem' }}>
            <div className="section-head" style={{ marginBottom: 0 }}>
              <span className="eyebrow">Interface &amp; Interactive Chart</span>
              <h2 className="font-editorial section-title">
                Professional gold charting and <em>twelve sanitized views</em>
              </h2>
              <p className="section-lead">
                Try the locally bundled TradingView Lightweight Charts demonstration below using deterministic synthetic
                data, or browse all twelve V2.1.3 workspace screenshots captured from an isolated sandbox with zero
                private accounts or real broker history.
              </p>
            </div>

            <SyntheticChartDemo theme={theme} />

            <div className="grid-4">
              {SCREENSHOTS.map((shot, idx) => (
                <button
                  key={shot.id}
                  type="button"
                  className="card shot-card"
                  onClick={() => setLightboxIndex(idx)}
                  aria-label={`Open ${shot.title} screenshot in lightbox`}
                >
                  <img src={assetUrl(shot.src)} alt={shot.alt} className="shot-thumb" loading="lazy" />
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.4rem', marginBottom: '0.35rem' }}>
                    <strong style={{ fontSize: '0.9rem' }}>{shot.title}</strong>
                    <span className="badge" style={{ fontSize: '0.68rem', padding: '0.12rem 0.45rem' }}>
                      {shot.category}
                    </span>
                  </div>
                  <p style={{ margin: 0, fontSize: '0.78rem', color: 'var(--text-muted)' }}>{shot.caption}</p>
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* 5. RESEARCH ARCHITECTURE (ENGINE A / ENGINE B & AUTHORITY BOUNDARIES) */}
        <section id="architecture" className="section">
          <div className="container" style={{ display: 'grid', gap: '2rem' }}>
            <div className="section-head" style={{ marginBottom: 0 }}>
              <span className="eyebrow">Research Architecture</span>
              <h2 className="font-editorial section-title">
                Dual-engine separation with <em>explicit authority boundaries</em>
              </h2>
              <p className="section-lead">
                Engine A supervises live MetaTrader 5 observation and account verification independently from Engine B&apos;s
                offline historical research, deterministic backtesting, and post-trade memory updates.
              </p>
            </div>

            <div className="grid-2">
              <div className="card">
                <span className="badge badge-brand" style={{ marginBottom: '0.6rem' }}>Engine A · Market &amp; Execution Observation</span>
                <h3 style={{ margin: '0 0 0.45rem', fontSize: '1.08rem' }}>Live XAUUSD Monitoring &amp; Risk Supervision</h3>
                <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                  Defaults strictly to non-executing observation mode (`MT5_OBSERVATION`). Verifies official MT5 DEMO
                  account status, monitors clock integrity, detects account switches and manual overrides, and enforces
                  durable fail-closed emergency stops.
                </p>
              </div>
              <div className="card">
                <span className="badge badge-brand" style={{ marginBottom: '0.6rem' }}>Engine B · Historical Research &amp; Memory</span>
                <h3 style={{ margin: '0 0 0.45rem', fontSize: '1.08rem' }}>Deterministic Backtesting &amp; Evidence Synthesis</h3>
                <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                  Runs in an isolated process environment with zero broker secrets, zero execution authority, and strict
                  storage guards. Evaluates XAUUSD strategy templates chronologically and writes reviewed findings to
                  append-only JSONL memory without mutating Engine A&apos;s state.
                </p>
              </div>
            </div>

            <div className="card" style={{ padding: '1.25rem', overflowX: 'auto' }}>
              <h3 style={{ margin: '0 0 0.85rem', fontSize: '1rem' }}>Strict Component Authority Boundaries</h3>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.84rem', textAlign: 'left' }}>
                <thead>
                  <tr style={{ borderBottom: '1px solid var(--border-subtle)', color: 'var(--text-muted)' }}>
                    <th style={{ padding: '0.6rem 0.75rem 0.6rem 0' }}>Component</th>
                    <th style={{ padding: '0.6rem 0.75rem' }}>Role</th>
                    <th style={{ padding: '0.6rem 0.75rem' }}>Permitted</th>
                    <th style={{ padding: '0.6rem 0 0.6rem 0.75rem' }}>Strictly Prohibited</th>
                  </tr>
                </thead>
                <tbody>
                  {AUTHORITY_BOUNDARIES.map((b) => (
                    <tr key={b.component} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                      <td style={{ padding: '0.7rem 0.75rem 0.7rem 0', fontWeight: 700 }}>{b.component}</td>
                      <td style={{ padding: '0.7rem 0.75rem', color: 'var(--text-secondary)' }}>{b.role}</td>
                      <td style={{ padding: '0.7rem 0.75rem', color: 'var(--text-secondary)' }}>{b.permitted}</td>
                      <td style={{ padding: '0.7rem 0 0.7rem 0.75rem', color: 'var(--error)' }}>{b.prohibited}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* 6. SAFETY AND TRANSPARENCY */}
        <section id="safety" className="section section-alt">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Safety &amp; Transparency</span>
              <h2 className="font-editorial section-title">
                Honest boundaries — <em>zero inflated claims</em>
              </h2>
              <p className="section-lead">
                CONFLUENCE AI is experimental local research software. Every limitation and safety control is disclosed
                openly before any user installs or runs the platform.
              </p>
            </div>
            <div className="grid-4">
              {[
                ['Demo-Only Scope', 'Built exclusively for historical simulation and explicitly authorized MetaTrader 5 demo experimentation.'],
                ['Real-Money Prohibited', 'Real MT5 accounts are detected via official ACCOUNT_TRADE_MODE enums and permanently locked read-only.'],
                ['No Guaranteed Profit', 'Historical backtesting never guarantees future performance. CONFLUENCE AI is not financial advice.'],
                ['No Validated Strategy Yet', 'Current status is NO_VALIDATED_STRATEGY_AVAILABLE; Auto Trading stays Unavailable until independent evidence exists.'],
                ['Experimental Outcomes', 'Prior Operations 05–08 produced zero qualified strategies and preserved every negative finding honestly.'],
                ['Local-First Architecture', 'Runs strictly on localhost (127.0.0.1). This public static site never connects to localhost or MT5.'],
                ['Optional External AI', 'Local deterministic research is the default. External NVIDIA NIM reasoning requires explicit scoped grants.'],
                ['Human Precedence', 'Manual overrides in MT5 immediately take control; Emergency Stop blocks new entries without auto-liquidation.'],
              ].map(([title, body]) => (
                <div key={title} className="card">
                  <h3 style={{ margin: '0 0 0.45rem', fontSize: '0.94rem', fontWeight: 700, color: 'var(--accent)' }}>{title}</h3>
                  <p style={{ margin: 0, fontSize: '0.83rem', color: 'var(--text-secondary)' }}>{body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 7. DEVELOPMENT ROADMAP (OFFICIAL 6 EXPERIMENTS — EXPERIMENT 7 REMOVED) */}
        <section id="roadmap" className="section">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Development Roadmap</span>
              <h2 className="font-editorial section-title">
                Six official experiments specialized in <em>XAUUSD</em>
              </h2>
              <p className="section-lead">
                Active development focuses exclusively on gold (XAUUSD) across six sequential validation experiments.
                Historical multi-instrument research archives remain preserved read-only without silently transferring
                strategies across instruments.
              </p>
            </div>
            <div style={{ display: 'grid', gap: '0.85rem' }}>
              {SIX_EXPERIMENT_ROADMAP.map((exp) => (
                <div
                  key={exp.number}
                  className="card"
                  style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '1rem' }}
                >
                  <div style={{ maxWidth: '820px' }}>
                    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.55rem', marginBottom: '0.3rem' }}>
                      <span className="font-mono" style={{ fontSize: '0.78rem', fontWeight: 700, color: 'var(--accent)' }}>
                        {exp.title}
                      </span>
                      <strong style={{ fontSize: '0.98rem' }}>{exp.objective}</strong>
                    </div>
                    <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--text-secondary)' }}>{exp.detail}</p>
                  </div>
                  <span className={`badge badge-${exp.tone}`}>{exp.status}</span>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 8. INSTALLATION & SOURCE */}
        <section id="install" className="section section-alt">
          <div className="container" style={{ display: 'grid', gap: '2rem' }}>
            <div className="section-head" style={{ marginBottom: 0 }}>
              <span className="eyebrow">Installation &amp; Source</span>
              <h2 className="font-editorial section-title">
                Reproducible local setup with a <em>zero-credential</em> demo mode
              </h2>
              <p className="section-lead">
                Explore CONFLUENCE AI locally in minutes using synthetic data before connecting MetaTrader 5 or
                configuring optional external AI providers.
              </p>
            </div>

            <div className="grid-2">
              <div className="card">
                <h3 style={{ margin: '0 0 0.75rem', fontSize: '1rem' }}>Quick Synthetic Demo (Zero Credentials)</h3>
                <pre
                  className="font-mono"
                  style={{
                    margin: 0,
                    padding: '0.95rem',
                    borderRadius: '0.65rem',
                    background: 'var(--bg-surface-2)',
                    fontSize: '0.78rem',
                    overflowX: 'auto',
                    color: 'var(--text-primary)',
                  }}
                >{`git clone ${REPO_URL}.git
cd CONFLUENCE-AI
python -m venv .venv
.\\.venv\\Scripts\\python.exe -m pip install -e .
.\\.venv\\Scripts\\python.exe -m engine.cli demo-run --bars 1200 --seed 42`}</pre>
                <p style={{ margin: '0.75rem 0 0', fontSize: '0.82rem', color: 'var(--text-muted)' }}>
                  Runs completely offline on deterministic synthetic gold data with zero broker credentials and zero external API keys.
                </p>
              </div>

              <div className="card">
                <h3 style={{ margin: '0 0 0.75rem', fontSize: '1rem' }}>Verified Technology Stack</h3>
                <div style={{ display: 'grid', gap: '0.55rem', fontSize: '0.83rem' }}>
                  {TECH_STACK.map((row) => (
                    <div key={row.layer} className="card-soft" style={{ padding: '0.65rem 0.8rem' }}>
                      <strong style={{ color: 'var(--accent)' }}>{row.layer}: </strong>
                      <span style={{ color: 'var(--text-secondary)' }}>{row.stack}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            <div className="grid-3">
              {DOC_LINKS.map((doc) => (
                <a key={doc.title} href={doc.href} target="_blank" rel="noreferrer" className="card" style={{ textDecoration: 'none', color: 'inherit' }}>
                  <strong style={{ fontSize: '0.92rem', color: 'var(--accent)' }}>{doc.title} ↗</strong>
                  <p style={{ margin: '0.35rem 0 0', fontSize: '0.82rem', color: 'var(--text-secondary)' }}>{doc.desc}</p>
                </a>
              ))}
            </div>
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="site-footer">
        <div className="container" style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', fontSize: '0.83rem' }}>
          <div>
            <strong>CONFLUENCE AI V2.1.3</strong> · Imagine. Plan. Build. · Apache 2.0 License
            <div style={{ color: 'var(--text-muted)', marginTop: '0.2rem' }}>
              Maintained by <a href={PORTFOLIO_URL} target="_blank" rel="noreferrer" style={{ color: 'var(--accent)' }}>Ivan Lee Dorillo</a> · Charting powered by{' '}
              <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" style={{ color: 'var(--accent)' }}>TradingView Lightweight Charts™</a> (Apache 2.0) · Static showcase site (zero localhost or broker connections).
            </div>
          </div>
          <div style={{ display: 'flex', gap: '1rem' }}>
            <a href={REPO_URL} target="_blank" rel="noreferrer" style={{ color: 'var(--accent)' }}>GitHub Repository</a>
            <a href={GITHUB_PROFILE_URL} target="_blank" rel="noreferrer" style={{ color: 'var(--accent)' }}>GitHub Profile</a>
            <a href={PORTFOLIO_URL} target="_blank" rel="noreferrer" style={{ color: 'var(--accent)' }}>Portfolio</a>
          </div>
        </div>
      </footer>

      {/* Keyboard-Accessible Lightbox Modal (ArrowLeft / ArrowRight / Escape) */}
      {activeLightboxShot && lightboxIndex !== null && (
        <div
          className="lightbox-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={`Screenshot lightbox: ${activeLightboxShot.title}`}
          onClick={() => setLightboxIndex(null)}
        >
          <div className="lightbox-dialog" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', marginBottom: '0.75rem' }}>
              <div>
                <strong style={{ fontSize: '1rem' }}>{activeLightboxShot.title}</strong>
                <span className="font-mono" style={{ marginLeft: '0.6rem', fontSize: '0.76rem', color: 'var(--text-muted)' }}>
                  {lightboxIndex + 1} / {SCREENSHOTS.length} · Synthetic Sandbox
                </span>
              </div>
              <div style={{ display: 'flex', gap: '0.4rem' }}>
                <button
                  type="button"
                  className="btn btn-outline"
                  style={{ padding: '0.35rem 0.7rem', fontSize: '0.78rem' }}
                  onClick={() => setLightboxIndex((lightboxIndex - 1 + SCREENSHOTS.length) % SCREENSHOTS.length)}
                  aria-label="Previous screenshot"
                >
                  ← Prev
                </button>
                <button
                  type="button"
                  className="btn btn-outline"
                  style={{ padding: '0.35rem 0.7rem', fontSize: '0.78rem' }}
                  onClick={() => setLightboxIndex((lightboxIndex + 1) % SCREENSHOTS.length)}
                  aria-label="Next screenshot"
                >
                  Next →
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ padding: '0.35rem 0.75rem', fontSize: '0.78rem' }}
                  onClick={() => setLightboxIndex(null)}
                  aria-label="Close lightbox"
                >
                  Close
                </button>
              </div>
            </div>
            <img
              src={assetUrl(activeLightboxShot.src)}
              alt={activeLightboxShot.alt}
              style={{ width: '100%', height: 'auto', borderRadius: '0.65rem', border: '1px solid var(--border-subtle)' }}
            />
            <p style={{ margin: '0.75rem 0 0', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
              {activeLightboxShot.caption}
            </p>
          </div>
        </div>
      )}
    </>
  );
};
