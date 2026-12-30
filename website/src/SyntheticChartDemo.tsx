import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  LineSeries,
  LineStyle,
  createChart,
  type CandlestickData,
  type IChartApi,
  type ISeriesApi,
  type LineData,
  type MouseEventParams,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';

type DemoTimeframe = 'M15' | 'H1' | 'H4';
type Theme = 'light' | 'dark';

interface SynthBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  tickVolume: number;
}

const TF_SEC: Record<DemoTimeframe, number> = {
  M15: 900,
  H1: 3600,
  H4: 14400,
};

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function generateSyntheticGoldSeries(tf: DemoTimeframe): SynthBar[] {
  const step = TF_SEC[tf];
  const seed = tf === 'M15' ? 914215 : tf === 'H1' ? 914260 : 914240;
  const rng = mulberry32(seed);
  const randNorm = () => {
    const u1 = Math.max(1e-7, rng());
    const u2 = rng();
    return Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
  };

  // Multi-regime stochastic market structure (zero sine waves):
  // consolidation -> breakout impulse -> pullback -> trend leg -> exhaustion reversal -> range -> trend
  const regimes: Array<{ len: number; drift: number; volMult: number }> = [
    { len: 24, drift: -0.02, volMult: 0.65 }, // quiet consolidation
    { len: 14, drift: 0.62, volMult: 1.35 },  // upside breakout impulse
    { len: 12, drift: -0.26, volMult: 0.85 }, // orderly pullback flag
    { len: 22, drift: 0.34, volMult: 1.05 },  // trend continuation
    { len: 16, drift: 0.04, volMult: 0.78 },  // upper distribution range
    { len: 18, drift: -0.52, volMult: 1.45 }, // sharp bearish reversal leg
    { len: 14, drift: 0.18, volMult: 0.90 },  // counter-trend bounce
    { len: 20, drift: -0.28, volMult: 1.10 }, // lower-low continuation
    { len: 18, drift: 0.05, volMult: 0.72 },  // base accumulation
    { len: 22, drift: 0.42, volMult: 1.20 },  // recovery impulse & retest
  ];

  const baseSigma = tf === 'M15' ? 1.55 : tf === 'H1' ? 3.2 : 6.4;
  const start = 1796000000;
  const out: SynthBar[] = [];
  let price = 3518.4;
  let garchVol = baseSigma;
  let barIndex = 0;

  for (const reg of regimes) {
    for (let j = 0; j < reg.len; j++) {
      const targetVol = baseSigma * reg.volMult;
      // GARCH-style volatility clustering
      const shock = randNorm();
      const rawRet = reg.drift * baseSigma * 0.42 + shock * garchVol;
      garchVol = Math.max(
        baseSigma * 0.42,
        Math.min(baseSigma * 2.4, 0.72 * garchVol + 0.22 * targetVol + 0.18 * Math.abs(rawRet))
      );

      const microGap = (rng() - 0.5) * (baseSigma * 0.06);
      const open = Number((price + (barIndex === 0 ? 0 : microGap)).toFixed(2));
      const close = Number(Math.max(3360, open + rawRet).toFixed(2));
      const body = Math.abs(close - open);
      const bodyFloor = Math.max(body, garchVol * 0.22);

      // Proportional upper/lower wicks (realistic body-to-range ratios, plus occasional pin/reversal bar)
      const isReversalPin = rng() < 0.085;
      let wickUp: number;
      let wickDown: number;
      if (isReversalPin) {
        if (close >= open) {
          wickDown = bodyFloor * (0.95 + rng() * 1.15);
          wickUp = bodyFloor * (0.08 + rng() * 0.25);
        } else {
          wickUp = bodyFloor * (0.95 + rng() * 1.15);
          wickDown = bodyFloor * (0.08 + rng() * 0.25);
        }
      } else {
        const upRatio = close >= open ? 0.12 + rng() * 0.38 : 0.18 + rng() * 0.52;
        const dnRatio = close >= open ? 0.18 + rng() * 0.52 : 0.12 + rng() * 0.38;
        wickUp = Math.min(garchVol * 0.95, bodyFloor * upRatio);
        wickDown = Math.min(garchVol * 0.95, bodyFloor * dnRatio);
      }

      const high = Number((Math.max(open, close) + wickUp).toFixed(2));
      const low = Number((Math.min(open, close) - wickDown).toFixed(2));
      const trueRange = high - low;
      const tickVolume = Math.round(Math.max(120, (trueRange / baseSigma) * 980 + rng() * 420));

      out.push({
        time: start + barIndex * step,
        open,
        high,
        low,
        close,
        tickVolume,
      });
      price = close;
      barIndex += 1;
    }
  }
  return out;
}

function computeSma20(bars: SynthBar[]): LineData<Time>[] {
  if (bars.length < 20) return [];
  const out: LineData<Time>[] = [];
  let sum = 0;
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].close;
    if (i >= 20) sum -= bars[i - 20].close;
    if (i >= 19) {
      out.push({ time: bars[i].time as UTCTimestamp, value: Number((sum / 20).toFixed(2)) });
    }
  }
  return out;
}

export const SyntheticChartDemo: React.FC<{ theme: Theme }> = ({ theme }) => {
  const [timeframe, setTimeframe] = useState<DemoTimeframe>('M15');
  const [playing, setPlaying] = useState(false);
  const [showSma, setShowSma] = useState(true);
  const [cursor, setCursor] = useState(125);
  const [hovered, setHovered] = useState<SynthBar | null>(null);

  const fullSeries = useMemo(() => generateSyntheticGoldSeries(timeframe), [timeframe]);
  const visibleBars = useMemo(() => fullSeries.slice(0, cursor), [fullSeries, cursor]);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<'Candlestick', Time> | null>(null);
  const smaRef = useRef<ISeriesApi<'Line', Time> | null>(null);
  const barsMapRef = useRef<Map<number, SynthBar>>(new Map());

  const isDark = theme === 'dark';
  const palette = useMemo(
    () =>
      isDark
        ? {
            bg: '#1C2A23',
            text: '#FCF8ED',
            grid: 'rgba(252, 248, 237, 0.08)',
            border: 'rgba(252, 248, 237, 0.14)',
            crosshair: 'rgba(169, 223, 185, 0.5)',
            bull: '#22A679',
            bear: '#E06262',
            sma: '#EAC27C',
            accent: '#A9DFB9',
          }
        : {
            bg: '#FFFEFA',
            text: '#1E2923',
            grid: 'rgba(30, 41, 35, 0.08)',
            border: 'rgba(30, 41, 35, 0.14)',
            crosshair: 'rgba(18, 76, 55, 0.45)',
            bull: '#16835D',
            bear: '#C44B4B',
            sma: '#C6923A',
            accent: '#124C37',
          },
    [isDark]
  );

  useEffect(() => {
    const m = new Map<number, SynthBar>();
    for (const b of visibleBars) m.set(b.time, b);
    barsMapRef.current = m;
  }, [visibleBars]);

  // Mount chart once
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      width: Math.max(280, el.clientWidth || 640),
      height: 360,
      layout: {
        background: { type: ColorType.Solid, color: palette.bg },
        textColor: palette.text,
        fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
        fontSize: 11,
        attributionLogo: true,
      },
      grid: {
        vertLines: { color: palette.grid },
        horzLines: { color: palette.grid },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: palette.crosshair, style: LineStyle.Dashed, labelBackgroundColor: palette.accent },
        horzLine: { color: palette.crosshair, style: LineStyle.Dashed, labelBackgroundColor: palette.accent },
      },
      rightPriceScale: {
        borderColor: palette.border,
        scaleMargins: { top: 0.08, bottom: 0.1 },
      },
      timeScale: {
        borderColor: palette.border,
        rightOffset: 6,
        barSpacing: 9,
        minBarSpacing: 3,
        timeVisible: true,
      },
    });

    const candles = chart.addSeries(CandlestickSeries, {
      upColor: palette.bull,
      downColor: palette.bear,
      borderUpColor: palette.bull,
      borderDownColor: palette.bear,
      wickUpColor: palette.bull,
      wickDownColor: palette.bear,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });

    const sma = chart.addSeries(LineSeries, {
      color: palette.sma,
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });

    chartRef.current = chart;
    candleRef.current = candles;
    smaRef.current = sma;

    const onCrosshair = (p: MouseEventParams<Time>) => {
      if (!p.time || typeof p.time !== 'number') {
        setHovered(null);
        return;
      }
      setHovered(barsMapRef.current.get(p.time) ?? null);
    };
    chart.subscribeCrosshairMove(onCrosshair);

    const ro = new ResizeObserver((entries) => {
      for (const e of entries) {
        const w = Math.floor(e.contentRect.width);
        if (w > 120 && chartRef.current) chartRef.current.applyOptions({ width: w });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.unsubscribeCrosshairMove(onCrosshair);
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      smaRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Theme updates
  useEffect(() => {
    const chart = chartRef.current;
    const candles = candleRef.current;
    const sma = smaRef.current;
    if (!chart || !candles || !sma) return;
    chart.applyOptions({
      layout: { background: { type: ColorType.Solid, color: palette.bg }, textColor: palette.text, attributionLogo: true },
      grid: { vertLines: { color: palette.grid }, horzLines: { color: palette.grid } },
      crosshair: {
        vertLine: { color: palette.crosshair, labelBackgroundColor: palette.accent },
        horzLine: { color: palette.crosshair, labelBackgroundColor: palette.accent },
      },
      rightPriceScale: { borderColor: palette.border },
      timeScale: { borderColor: palette.border },
    });
    candles.applyOptions({
      upColor: palette.bull,
      downColor: palette.bear,
      borderUpColor: palette.bull,
      borderDownColor: palette.bear,
      wickUpColor: palette.bull,
      wickDownColor: palette.bear,
    });
    sma.applyOptions({ color: palette.sma });
  }, [palette]);

  // Reset dataset on timeframe switch
  useEffect(() => {
    setPlaying(false);
    setCursor(125);
    setHovered(null);
  }, [timeframe]);

  // Hydrate / incrementally advance synthetic bars
  useEffect(() => {
    const candles = candleRef.current;
    const sma = smaRef.current;
    const chart = chartRef.current;
    if (!candles || !sma || !chart) return;
    const data: CandlestickData<Time>[] = visibleBars.map((b) => ({
      time: b.time as UTCTimestamp,
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
    }));
    candles.setData(data);
    sma.setData(showSma ? computeSma20(visibleBars) : []);
    if (cursor === 125) {
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, visibleBars.length - 68), to: visibleBars.length + 5 });
    }
  }, [visibleBars, showSma, cursor]);

  // Deterministic playback timer
  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(() => {
      setCursor((prev) => {
        if (prev >= fullSeries.length) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 550);
    return () => window.clearInterval(id);
  }, [playing, fullSeries.length]);

  const handleReset = useCallback(() => {
    setPlaying(false);
    setCursor(125);
    setHovered(null);
    if (chartRef.current) {
      chartRef.current.timeScale().setVisibleLogicalRange({ from: 57, to: 130 });
    }
  }, []);

  const active = hovered ?? visibleBars[visibleBars.length - 1];

  return (
    <div className="card" style={{ padding: '1.25rem' }} data-testid="public-synthetic-chart-demo">
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', marginBottom: '0.75rem' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.5rem' }}>
          <strong style={{ fontSize: '0.96rem' }}>XAUUSD · Gold</strong>
          <span className="badge badge-warning">Simulated Market · Synthetic market data</span>
          <div style={{ display: 'inline-flex', gap: '0.2rem', padding: '0.15rem', borderRadius: '0.5rem', border: '1px solid var(--border-subtle)', background: 'var(--bg-surface-2)' }} role="group" aria-label="Demo timeframe">
            {(['M15', 'H1', 'H4'] as DemoTimeframe[]).map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setTimeframe(tf)}
                aria-pressed={tf === timeframe}
                style={{
                  border: 'none',
                  borderRadius: '0.35rem',
                  padding: '0.25rem 0.55rem',
                  fontSize: '0.74rem',
                  fontWeight: 700,
                  cursor: 'pointer',
                  background: tf === timeframe ? 'var(--bg-surface)' : 'transparent',
                  color: tf === timeframe ? 'var(--accent)' : 'var(--text-secondary)',
                }}
              >
                {tf}
              </button>
            ))}
          </div>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.4rem' }}>
          <button
            type="button"
            className="btn btn-primary"
            style={{ padding: '0.35rem 0.8rem', fontSize: '0.76rem' }}
            onClick={() => {
              if (cursor >= fullSeries.length) setCursor(125);
              setPlaying((p) => !p);
            }}
          >
            {playing ? 'Pause' : 'Play'}
          </button>
          <button
            type="button"
            className="btn btn-outline"
            style={{ padding: '0.35rem 0.7rem', fontSize: '0.76rem' }}
            onClick={() => setShowSma((v) => !v)}
            aria-pressed={showSma}
          >
            SMA 20 {showSma ? 'On' : 'Off'}
          </button>
          <button
            type="button"
            className="btn btn-outline"
            style={{ padding: '0.35rem 0.7rem', fontSize: '0.76rem' }}
            onClick={handleReset}
          >
            Reset
          </button>
        </div>
      </div>

      {active && (
        <div className="font-mono" style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: '0.6rem', fontSize: '0.76rem', color: 'var(--text-muted)', marginBottom: '0.65rem' }}>
          <span>
            Synthetic O <strong>{active.open.toFixed(2)}</strong> · H <strong>{active.high.toFixed(2)}</strong> · L{' '}
            <strong>{active.low.toFixed(2)}</strong> · C{' '}
            <strong style={{ color: active.close >= active.open ? palette.bull : palette.bear }}>{active.close.toFixed(2)}</strong>
          </span>
          <span>
            Bar {visibleBars.length} / {fullSeries.length} · Synthetic Demo Fixture (Not Live XAUUSD)
          </span>
        </div>
      )}

      <div
        ref={containerRef}
        style={{ width: '100%', height: 360, borderRadius: '0.65rem', overflow: 'hidden', border: '1px solid var(--border-subtle)' }}
        role="region"
        aria-label="Interactive synthetic XAUUSD demonstration chart powered by TradingView Lightweight Charts"
      />

      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: '0.6rem', marginTop: '0.65rem', fontSize: '0.76rem', color: 'var(--text-muted)' }}>
        <span>Scroll to zoom · Drag to pan · Hover for OHLC crosshair · Zero localhost or MetaTrader 5 connections.</span>
        <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" style={{ color: 'var(--accent)' }}>
          Powered by TradingView Lightweight Charts (Apache 2.0)
        </a>
      </div>
    </div>
  );
};
