import React, { useEffect, useState } from 'react';
import { DualEngineDiagram, FiveAgentShowcase } from './components/ArchitectureVisuals';
import { InteractiveDemo } from './components/InteractiveDemo';
import {
  assetUrl,
  CAPABILITIES,
  DOC_LINKS,
  GITHUB_PROFILE_URL,
  LEARNING_STEPS,
  PORTFOLIO_URL,
  REPO_URL,
  ROADMAP_ITEMS,
  SCREENSHOTS,
  type ScreenshotItem,
} from './data';

type Theme = 'light' | 'dark';

const NAV_ITEMS = [
  { label: 'Overview', href: '#overview' },
  { label: 'Features', href: '#features' },
  { label: 'Architecture', href: '#architecture' },
  { label: 'Research', href: '#research' },
  { label: 'Safety', href: '#safety' },
  { label: 'Documentation', href: '#documentation' },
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
  const [lightbox, setLightbox] = useState<ScreenshotItem | null>(null);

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
        setLightbox(null);
        setMobileOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const toggleTheme = () => setTheme((prev) => (prev === 'light' ? 'dark' : 'light'));

  return (
    <>
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      {/* Sticky Editorial Navigation */}
      <header className="site-header">
        <div className="container nav-bar">
          <a href="#overview" className="brand-link" aria-label="CONFLUENCE AI Home">
            <img
              src={assetUrl('brand/brand-mark.svg')}
              alt=""
              width={32}
              height={32}
              className="brand-light"
            />
            <img
              src={assetUrl('brand/brand-mark-dark.svg')}
              alt=""
              width={32}
              height={32}
              className="brand-dark"
            />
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
            <a href={REPO_URL} target="_blank" rel="noreferrer">
              GitHub ↗
            </a>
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
            <a href={REPO_URL} target="_blank" rel="noreferrer" className="btn btn-primary nav-cta-desktop" style={{ padding: '0.52rem 0.95rem', fontSize: '0.82rem' }}>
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
              GitHub Repository ↗
            </a>
          </nav>
        )}
      </header>

      <main id="main-content">
        {/* 1. HERO SECTION */}
        <section id="overview" className="hero">
          <div className="container hero-grid">
            <div>
              <span className="eyebrow">Open-Source Experimental Research Software</span>
              <h1 className="font-editorial hero-title">
                Intelligence built on <em>evidence</em>.
              </h1>
              <p className="hero-lead">
                CONFLUENCE AI is a local-first, open-source market research laboratory combining deterministic
                quantitative analysis, specialized AI agents, adaptive research memory, and guarded MetaTrader 5 demo
                integration.
              </p>
              <div className="hero-actions">
                <a href="#features" className="btn btn-primary">
                  Explore the Project
                </a>
                <a href={REPO_URL} target="_blank" rel="noreferrer" className="btn btn-outline">
                  View on GitHub ↗
                </a>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
                <span className="badge badge-brand">Local-First Architecture</span>
                <span className="badge badge-warning">Real-Money Execution Prohibited</span>
                <span className="badge">Apache 2.0 License</span>
              </div>
            </div>

            <div className="hero-frame">
              <img
                src={assetUrl(theme === 'dark' ? 'screenshots/overview-dark.png' : 'screenshots/overview-light.png')}
                alt="CONFLUENCE AI Unified Intelligence Overview showing synthetic demo sandbox telemetry, operator onboarding, and separated broker vs allocated capital."
              />
              <div className="hero-caption">
                <span>Actual CONFLUENCE AI V1.9.1 interface (Synthetic Demo Sandbox)</span>
                <span className="font-mono">14 Workspaces · Read-Only Default</span>
              </div>
            </div>
          </div>
        </section>

        {/* 2. PROJECT MISSION */}
        <section className="section section-alt">
          <div className="container">
            <div className="insight-band">
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'flex-end', gap: '1.5rem' }}>
                <div style={{ maxWidth: '720px' }}>
                  <div className="font-mono" style={{ fontSize: '0.74rem', letterSpacing: '0.12em', textTransform: 'uppercase', color: 'var(--accent-gold)', marginBottom: '0.55rem' }}>
                    MISSION &amp; SCIENTIFIC PHILOSOPHY
                  </div>
                  <h2 className="font-editorial" style={{ margin: '0 0 0.85rem', fontSize: 'clamp(1.7rem, 3vw, 2.3rem)' }}>
                    Making disciplined quantitative research transparent, reproducible, and accessible.
                  </h2>
                  <p style={{ margin: 0, fontSize: '0.98rem', lineHeight: 1.65 }}>
                    Built for independent researchers, developers, students, and analytical traders, CONFLUENCE AI separates
                    historical facts, AI-generated hypotheses, deterministic simulation outcomes, and future market uncertainty.
                    Negative and inconclusive experiments are preserved as first-class scientific evidence rather than hidden.
                  </p>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.45rem', minWidth: '220px' }}>
                  <div style={{ fontSize: '0.82rem', color: 'var(--accent-gold)', fontWeight: 700 }}>Core Epistemic Rule</div>
                  <div style={{ fontSize: '0.85rem' }}>
                    Historical simulation never guarantees future returns. CONFLUENCE AI is research software, not an
                    automated profit machine or financial advisor.
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 3. CORE CAPABILITIES */}
        <section id="features" className="section">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Core Capabilities</span>
              <h2 className="font-editorial section-title">
                Eight pillars of an <em>evidence-driven</em> laboratory
              </h2>
              <p className="section-lead">
                Every workflow runs locally on your workstation with deterministic Python calculations as the sole numerical
                authority and strict boundaries around AI reasoning and broker interaction.
              </p>
            </div>
            <div className="grid-4">
              {CAPABILITIES.map((cap) => (
                <article key={cap.title} className="card">
                  <span className="badge badge-brand" style={{ marginBottom: '0.75rem' }}>
                    {cap.tag}
                  </span>
                  <h3 style={{ margin: '0 0 0.5rem', fontSize: '1.02rem', fontWeight: 700 }}>{cap.title}</h3>
                  <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{cap.description}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* 4. PRODUCT SHOWCASE GALLERY */}
        <section className="section section-alt">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Application Interface</span>
              <h2 className="font-editorial section-title">
                Actual workspaces, rendered in <em>synthetic sandbox</em> mode
              </h2>
              <p className="section-lead">
                Inspect authentic screenshots of the V1.9.1 workspace across Light Editorial, Deep Pine Dark, and mobile
                viewports. Click any screenshot to inspect it full-size.
              </p>
            </div>
            <div className="grid-4">
              {SCREENSHOTS.map((shot) => (
                <button
                  key={shot.id}
                  type="button"
                  className="card shot-card"
                  onClick={() => setLightbox(shot)}
                  aria-label={`Inspect ${shot.title} screenshot`}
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

        {/* 5. FIVE-AGENT INTELLIGENCE & 6. DUAL-ENGINE ARCHITECTURE */}
        <section id="architecture" className="section">
          <div className="container" style={{ display: 'grid', gap: '3.25rem' }}>
            <div>
              <div className="section-head">
                <span className="eyebrow">Multi-Agent Reasoning Pipeline</span>
                <h2 className="font-editorial section-title">
                  Five specialized agents bounded by <em>deterministic verification</em>
                </h2>
                <p className="section-lead">
                  Select any stage below to inspect its inputs, structured outputs, and non-negotiable guardrails. Agents
                  run offline deterministically or optionally via budget-capped NVIDIA NIM — and never receive broker API access.
                </p>
              </div>
              <FiveAgentShowcase />
            </div>

            <div>
              <div className="section-head">
                <span className="eyebrow">Dual-Engine Local Architecture</span>
                <h2 className="font-editorial section-title">
                  Two independent OS processes, <em>zero cross-contamination</em>
                </h2>
                <p className="section-lead">
                  Market observation and guarded demo connectivity run cleanly separated from historical research and
                  post-trade learning. Closing your browser never stops either local process.
                </p>
              </div>
              <DualEngineDiagram />
            </div>
          </div>
        </section>

        {/* 7. ADAPTIVE LEARNING LOOP & 8. INTERACTIVE SYNTHETIC DEMO */}
        <section id="research" className="section section-alt">
          <div className="container" style={{ display: 'grid', gap: '3.25rem' }}>
            <div>
              <div className="section-head">
                <span className="eyebrow">Adaptive Research Learning</span>
                <h2 className="font-editorial section-title">
                  Structured local memory — <em>not</em> neural-network retraining
                </h2>
                <p className="section-lead">
                  CONFLUENCE AI adapts at the application layer by curating verified findings, classifying mistakes, and
                  preserving falsified ideas in append-only JSONL ledgers. Underlying model weights are never retrained,
                  and controlled learning-effectiveness validation (V1.6.2) remains separately gated.
                </p>
              </div>
              <div className="loop-row">
                {LEARNING_STEPS.map((st) => (
                  <div key={st.step} className="loop-step">
                    <div className="font-mono" style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--accent)' }}>
                      {st.step}
                    </div>
                    <div style={{ fontWeight: 700, fontSize: '0.94rem', margin: '0.2rem 0 0.35rem' }}>{st.name}</div>
                    <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>{st.desc}</div>
                  </div>
                ))}
              </div>
            </div>

            <div>
              <div className="section-head">
                <span className="eyebrow">Public-Safe Interactive Preview</span>
                <h2 className="font-editorial section-title">
                  Explore deterministic mechanics with <em>synthetic data</em>
                </h2>
                <p className="section-lead">
                  Test the exact lot-flooring risk formula, hover over a synthetic candlestick series, or inspect the
                  8-stage strategy governance lifecycle. This static page makes zero broker, API, or localhost connections.
                </p>
              </div>
              <InteractiveDemo />
            </div>

            {/* 9. SCIENTIFIC RESEARCH METHODOLOGY */}
            <div className="card" style={{ padding: '1.75rem' }}>
              <span className="eyebrow">Scientific Methodology</span>
              <h3 className="font-editorial" style={{ margin: '0.6rem 0 1rem', fontSize: '1.65rem' }}>
                Honest negative findings are valued equally with positive discoveries
              </h3>
              <div className="grid-3">
                <div className="card-soft">
                  <strong>Chronological 60/20/20 &amp; Sealed Holdouts</strong>
                  <p style={{ margin: '0.35rem 0 0', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    Physical timestamp cutoffs isolate training, validation, and locked final holdouts so agents cannot peek
                    forward or leak out-of-sample statistics into memory.
                  </p>
                </div>
                <div className="card-soft">
                  <strong>Realistic Costs &amp; Passive Benchmarks</strong>
                  <p style={{ margin: '0.35rem 0 0', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    Every run evaluates spread, slippage, round-turn commission, 1x–3x cost stress, and passive buy-and-hold
                    excess so negative or fragile strategies are surfaced immediately.
                  </p>
                </div>
                <div className="card-soft">
                  <strong>2-Axis Failure Recognition</strong>
                  <p style={{ margin: '0.35rem 0 0', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    Infrastructure errors (provider HTTP 5xx, schema rejections) are separated strictly from quantitative
                    weaknesses (negative OOS expectancy, walk-forward instability).
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 10. SAFETY & GOVERNANCE */}
        <section id="safety" className="section">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Safety &amp; Governance</span>
              <h2 className="font-editorial section-title">
                Hard architectural boundaries enforced in <em>code, not prose</em>
              </h2>
              <p className="section-lead">
                Every safety invariant is verified across Python, Laravel, and MQL5 regression suites and cannot be bypassed
                through UI toggles or AI prompts.
              </p>
            </div>
            <div className="grid-4">
              {[
                ['Real-Money Prohibited', 'Real MT5 accounts are permanently locked to REAL_ACCOUNT_READ_ONLY using official ACCOUNT_TRADE_MODE enums.'],
                ['Explicit Demo Grants', 'Native demo execution requires an account-bound, boot-ID-locked, time-limited grant after pre-activation gates pass.'],
                ['Local-First Privacy', 'Runs on localhost (127.0.0.1); this public website has zero remote-control or local-PC access.'],
                ['Zero LLM Broker Access', 'AI agents generate structured research text only; they never hold order-submission references.'],
                ['Deterministic Risk Gate', 'Independent capital cap, ≤1% risk ceiling, strict 0.01-lot flooring, and mandatory protective stop-loss.'],
                ['Human Override Precedence', 'Manual edits or closes inside MetaTrader 5 immediately take authority and halt AI mutation of that trade.'],
                ['Protected Evidence', 'Historical Parquet archives, 2,721 quarantined observation samples, and locked holdouts are never silently mutated.'],
                ['Fail-Closed Emergency Stop', 'Revokes grants and halts new entries durably across restarts without auto-liquidating existing positions.'],
              ].map(([title, desc]) => (
                <div key={title} className="card">
                  <h3 style={{ margin: '0 0 0.45rem', fontSize: '0.95rem', fontWeight: 700, color: 'var(--accent)' }}>{title}</h3>
                  <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-secondary)' }}>{desc}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 11. HONEST DEVELOPMENT ROADMAP */}
        <section className="section section-alt">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Development Status &amp; Roadmap</span>
              <h2 className="font-editorial section-title">
                Transparent milestone verification — <em>zero inflated claims</em>
              </h2>
              <p className="section-lead">
                Infrastructure implementation is distinguished cleanly from live non-executing verification, pending operator
                authorizations, and future scientific validation.
              </p>
            </div>
            <div style={{ display: 'grid', gap: '0.85rem' }}>
              {ROADMAP_ITEMS.map((item) => (
                <div
                  key={item.version}
                  className="card"
                  style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '1rem' }}
                >
                  <div style={{ maxWidth: '820px' }}>
                    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.55rem', marginBottom: '0.3rem' }}>
                      <span className="font-mono" style={{ fontWeight: 700, fontSize: '0.82rem', color: 'var(--accent)' }}>
                        {item.version}
                      </span>
                      <strong style={{ fontSize: '1rem' }}>{item.title}</strong>
                    </div>
                    <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{item.detail}</p>
                  </div>
                  <span className={`badge badge-${item.tone}`}>{item.status}</span>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 12. DOCUMENTATION HUB */}
        <section id="documentation" className="section">
          <div className="container">
            <div className="section-head">
              <span className="eyebrow">Technical Documentation</span>
              <h2 className="font-editorial section-title">
                Runbooks, architecture specs, and <em>reproducibility guides</em>
              </h2>
              <p className="section-lead">
                Every engineering decision, clock forensic report, risk formula, and test matrix is documented openly in the
                repository.
              </p>
            </div>
            <div className="grid-2">
              {DOC_LINKS.map((doc) => (
                <a
                  key={doc.title}
                  href={doc.href}
                  target="_blank"
                  rel="noreferrer"
                  className="card"
                  style={{ textDecoration: 'none', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem' }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: '0.96rem', marginBottom: '0.25rem' }}>{doc.title}</div>
                    <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)' }}>{doc.desc}</div>
                  </div>
                  <span style={{ color: 'var(--accent)', fontWeight: 700, flexShrink: 0 }} aria-hidden="true">
                    ↗
                  </span>
                </a>
              ))}
            </div>
          </div>
        </section>

        {/* 13. OPEN-SOURCE COLLABORATION & 14. FOUNDER */}
        <section className="section section-alt">
          <div className="container grid-2">
            <div className="card" style={{ padding: '1.75rem' }}>
              <span className="eyebrow">Open-Source Collaboration</span>
              <h2 className="font-editorial" style={{ margin: '0.6rem 0 0.75rem', fontSize: '1.75rem' }}>
                Built in the open under Apache 2.0
              </h2>
              <p style={{ margin: '0 0 1.25rem', fontSize: '0.92rem', color: 'var(--text-secondary)' }}>
                Contributions, audits, bug reports, and research critiques are welcome from software developers,
                quantitative researchers, AI systems engineers, students, and open-source contributors. All contributions
                must uphold the real-money prohibition and scientific reproducibility standards.
              </p>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.65rem' }}>
                <a href={REPO_URL} target="_blank" rel="noreferrer" className="btn btn-primary">
                  Browse Source Code ↗
                </a>
                <a href={`${REPO_URL}/issues`} target="_blank" rel="noreferrer" className="btn btn-outline">
                  Issue Tracker ↗
                </a>
                <a href={`${REPO_URL}/blob/main/CONTRIBUTING.md`} target="_blank" rel="noreferrer" className="btn btn-outline">
                  Contributing Guide ↗
                </a>
              </div>
            </div>

            <div className="card" style={{ padding: '1.75rem', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
              <div>
                <span className="eyebrow">Founder &amp; Maintainer</span>
                <h2 className="font-editorial" style={{ margin: '0.6rem 0 0.35rem', fontSize: '1.75rem' }}>
                  Ivan Lee Dorillo
                </h2>
                <p style={{ margin: '0 0 1rem', fontSize: '0.92rem', color: 'var(--text-secondary)' }}>
                  Founder &amp; Maintainer of CONFLUENCE AI — designing local-first quantitative research systems,
                  reproducible simulation tools, and human-centered technical workspaces under the guiding motto{' '}
                  <em>Imagine. Plan. Build.</em>
                </p>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.65rem' }}>
                <a href={PORTFOLIO_URL} target="_blank" rel="noreferrer" className="btn btn-primary">
                  Dorillo Portfolio ↗
                </a>
                <a href={GITHUB_PROFILE_URL} target="_blank" rel="noreferrer" className="btn btn-outline">
                  GitHub Profile ↗
                </a>
              </div>
            </div>
          </div>
        </section>
      </main>

      {/* 15. FOOTER */}
      <footer className="site-footer">
        <div className="container">
          <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '1.25rem', paddingBottom: '1.5rem', borderBottom: '1px solid var(--border-subtle)' }}>
            <div>
              <strong style={{ fontSize: '1rem', letterSpacing: '0.04em' }}>CONFLUENCE AI</strong>
              <span style={{ marginLeft: '0.65rem', fontStyle: 'italic', fontFamily: 'var(--font-serif)', color: 'var(--accent)' }}>
                Imagine. Plan. Build.
              </span>
              <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginTop: '0.25rem' }}>
                Apache License 2.0 · Maintained by Ivan Lee Dorillo
              </div>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '1.15rem', fontSize: '0.86rem', fontWeight: 600 }}>
              <a href={REPO_URL} target="_blank" rel="noreferrer">GitHub</a>
              <a href="#documentation">Documentation</a>
              <a href={PORTFOLIO_URL} target="_blank" rel="noreferrer">Portfolio</a>
              <a href={`${REPO_URL}/blob/main/LICENSE`} target="_blank" rel="noreferrer">Apache 2.0</a>
            </div>
          </div>
          <p style={{ margin: '1.25rem 0 0', fontSize: '0.78rem', color: 'var(--text-muted)', maxWidth: '92ch' }}>
            <strong>Experimental Software &amp; Financial Disclaimer:</strong> CONFLUENCE AI is open-source experimental
            research and simulation software provided &ldquo;as is&rdquo; under the Apache License 2.0. It is not
            investment advice, a trading signal service, or a proven profitable trading system. Historical backtests,
            synthetic demonstrations, and demo simulations never guarantee future returns. Real-money broker execution is
            permanently prohibited by architecture.
          </p>
        </div>
      </footer>

      {/* Screenshot Lightbox Modal */}
      {lightbox && (
        <div
          className="lightbox-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={lightbox.title}
          onClick={() => setLightbox(null)}
        >
          <div className="lightbox-modal" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', marginBottom: '0.85rem' }}>
              <div>
                <strong style={{ fontSize: '1.05rem' }}>{lightbox.title}</strong>
                <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>{lightbox.caption}</div>
              </div>
              <button type="button" className="btn btn-outline" onClick={() => setLightbox(null)}>
                Close (Esc)
              </button>
            </div>
            <img
              src={assetUrl(lightbox.src)}
              alt={lightbox.alt}
              style={{ width: '100%', borderRadius: '12px', border: '1px solid var(--border-subtle)' }}
            />
          </div>
        </div>
      )}
    </>
  );
};
