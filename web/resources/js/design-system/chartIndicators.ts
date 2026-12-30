/**
 * Deterministic client-side indicator computations derived strictly from displayed chart bars.
 * Never mutates frozen backend strategy parameters and never fabricates volume.
 */

export interface ChartBar {
    time: number;
    raw_broker_time: number;
    normalized_utc_time: number | null;
    bar_close_time?: number;
    open: number;
    high: number;
    low: number;
    close: number;
    tick_volume: number;
    spread?: number;
    completed: boolean;
    forming: boolean;
    validation_state?: 'verified' | 'unverified';
}

export interface LinePoint {
    time: number;
    value: number;
}

export interface HistogramPoint {
    time: number;
    value: number;
    color: string;
}

export function computeSmaSeries(bars: ChartBar[], period: number): LinePoint[] {
    if (period <= 0 || bars.length < period) return [];
    const out: LinePoint[] = [];
    let sum = 0;
    for (let i = 0; i < bars.length; i++) {
        sum += bars[i].close;
        if (i >= period) sum -= bars[i - period].close;
        if (i >= period - 1) {
            out.push({ time: bars[i].time, value: Number((sum / period).toFixed(4)) });
        }
    }
    return out;
}

export function computeEmaSeries(bars: ChartBar[], period: number): LinePoint[] {
    if (period <= 0 || bars.length < period) return [];
    const out: LinePoint[] = [];
    const k = 2 / (period + 1);
    let ema = 0;
    for (let i = 0; i < period; i++) ema += bars[i].close;
    ema /= period;
    out.push({ time: bars[period - 1].time, value: Number(ema.toFixed(4)) });
    for (let i = period; i < bars.length; i++) {
        ema = bars[i].close * k + ema * (1 - k);
        out.push({ time: bars[i].time, value: Number(ema.toFixed(4)) });
    }
    return out;
}

export function computeRsiSeries(bars: ChartBar[], period = 14): LinePoint[] {
    if (period <= 0 || bars.length <= period) return [];
    const out: LinePoint[] = [];
    let avgGain = 0;
    let avgLoss = 0;
    for (let i = 1; i <= period; i++) {
        const diff = bars[i].close - bars[i - 1].close;
        if (diff >= 0) avgGain += diff;
        else avgLoss += -diff;
    }
    avgGain /= period;
    avgLoss /= period;
    const calc = (g: number, l: number) => (l === 0 ? (g > 0 ? 100 : 50) : 100 - 100 / (1 + g / l));
    out.push({ time: bars[period].time, value: Number(calc(avgGain, avgLoss).toFixed(2)) });
    for (let i = period + 1; i < bars.length; i++) {
        const diff = bars[i].close - bars[i - 1].close;
        const gain = diff > 0 ? diff : 0;
        const loss = diff < 0 ? -diff : 0;
        avgGain = (avgGain * (period - 1) + gain) / period;
        avgLoss = (avgLoss * (period - 1) + loss) / period;
        out.push({ time: bars[i].time, value: Number(calc(avgGain, avgLoss).toFixed(2)) });
    }
    return out;
}

export function computeAtrSeries(bars: ChartBar[], period = 14): LinePoint[] {
    if (period <= 0 || bars.length <= period) return [];
    const trs: number[] = [];
    for (let i = 1; i < bars.length; i++) {
        const h = bars[i].high;
        const l = bars[i].low;
        const prevC = bars[i - 1].close;
        trs.push(Math.max(h - l, Math.abs(h - prevC), Math.abs(l - prevC)));
    }
    const out: LinePoint[] = [];
    let atr = 0;
    for (let i = 0; i < period; i++) atr += trs[i];
    atr /= period;
    out.push({ time: bars[period].time, value: Number(atr.toFixed(4)) });
    for (let i = period; i < trs.length; i++) {
        atr = (atr * (period - 1) + trs[i]) / period;
        out.push({ time: bars[i + 1].time, value: Number(atr.toFixed(4)) });
    }
    return out;
}

export function buildTickVolumeSeries(
    bars: ChartBar[],
    bullColor: string,
    bearColor: string
): HistogramPoint[] {
    return bars.map((b) => ({
        time: b.time,
        value: Math.max(0, Number(b.tick_volume || 0)),
        color: b.close >= b.open ? bullColor : bearColor,
    }));
}
