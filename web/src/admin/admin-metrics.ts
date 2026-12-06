export type Granularity = 'day' | 'week' | 'month';

export interface TokenDayPoint {
  date: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  requests: number;
  failed_requests: number;
  cost_usd: number;
  cost_vnd: number;
}

export function groupUsageSeries(data: TokenDayPoint[], granularity: Granularity): TokenDayPoint[] {
  if (granularity === 'day') return data;
  const buckets = new Map<string, TokenDayPoint>();
  for (const point of data) {
    const date = new Date(`${point.date}T00:00:00Z`);
    if (granularity === 'month') date.setUTCDate(1);
    else date.setUTCDate(date.getUTCDate() - (date.getUTCDay() + 6) % 7);
    const key = date.toISOString().slice(0, 10);
    const bucket = buckets.get(key);
    if (!bucket) buckets.set(key, { ...point, date: key });
    else {
      for (const field of Object.keys(point) as (keyof TokenDayPoint)[]) {
        if (field !== 'date') bucket[field] += point[field];
      }
    }
  }
  return [...buckets.values()].sort((a, b) => a.date.localeCompare(b.date));
}

/** Generate clean, deduplicated Y-axis ticks from 0 up to maxValue. */
export function computeAxisTicks(maxValue: number, tickCount = 4, integerOnly = false): number[] {
  const safeMax = Number.isFinite(maxValue) && maxValue > 0 ? maxValue : 1;
  if (integerOnly && safeMax < tickCount) {
    const top = Math.max(1, Math.ceil(safeMax));
    return Array.from({ length: top + 1 }, (_, i) => i);
  }
  const steps = Math.max(1, tickCount);
  const ticks: number[] = [];
  for (let i = 0; i <= steps; i += 1) {
    const val = (safeMax * i) / steps;
    ticks.push(integerOnly ? Math.round(val) : val);
  }
  return Array.from(new Set(ticks));
}

/** Format USD values for chart axes without collapsing small API costs to $0.000. */
export function formatAxisUsd(usd: number): string {
  if (!Number.isFinite(usd) || usd <= 0) return '$0';
  if (usd < 0.0001) return `$${usd.toFixed(6)}`;
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  if (usd < 1) return `$${usd.toFixed(3)}`;
  return `$${usd.toFixed(2)}`;
}

/** Compute share of total (%) and relative bar width (%) safely without NaN. */
export function computeComparisonShare(
  value: number,
  total: number,
  maxValue: number,
): { sharePct: number; barPct: number } {
  const safeVal = Number.isFinite(value) && value > 0 ? value : 0;
  const sharePct = total > 0 && Number.isFinite(total) ? Math.round((safeVal / total) * 1000) / 10 : 0;
  const barPct = maxValue > 0 && Number.isFinite(maxValue) ? Math.min(100, Math.round((safeVal / maxValue) * 1000) / 10) : 0;
  return { sharePct, barPct };
}

export type CurrencyView = 'both' | 'usd' | 'vnd';

export function formatExactUsd(usd: number | null | undefined): string {
  if (usd === null || usd === undefined || !Number.isFinite(usd)) return 'Unpriced';
  if (usd === 0) return '$0.00';
  return `$${usd.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 10 })}`;
}

export function formatUsd(usd: number | null | undefined): string {
  if (usd === null || usd === undefined || !Number.isFinite(usd)) return '—';
  if (usd === 0) return '$0.00';
  const abs = Math.abs(usd);
  if (abs < 0.000001) return usd > 0 ? '<$0.000001' : '-<$0.000001';
  if (abs < 0.0001) return `$${usd.toFixed(6)}`;
  if (abs < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
}

export function formatVnd(vnd: number | null | undefined): string {
  if (vnd === null || vnd === undefined || !Number.isFinite(vnd)) return '—';
  if (vnd === 0) return '0 ₫';
  const abs = Math.abs(vnd);
  if (abs < 0.01) return vnd > 0 ? '<0.01 ₫' : '-<0.01 ₫';
  if (abs < 1) return `${vnd.toFixed(2)} ₫`;
  return `${Math.round(vnd).toLocaleString('en-US')} ₫`;
}

export function formatCurrencyDisplay(
  usd: number | null | undefined,
  vnd: number | null | undefined,
  currency: CurrencyView,
  usdToVndRate = 25400,
): { primary: string; secondary: string | null; title: string } {
  if (usd === null || usd === undefined || !Number.isFinite(usd)) {
    return { primary: 'Unpriced', secondary: null, title: 'Unpriced' };
  }
  const resolvedVnd = vnd !== null && vnd !== undefined && Number.isFinite(vnd) ? vnd : usd * usdToVndRate;
  const usdStr = formatUsd(usd);
  const vndStr = formatVnd(resolvedVnd);
  const title = `${formatExactUsd(usd)} (${Math.round(resolvedVnd).toLocaleString('en-US')} VND)`;
  if (currency === 'usd') return { primary: usdStr, secondary: null, title };
  if (currency === 'vnd') return { primary: vndStr, secondary: null, title };
  return { primary: usdStr, secondary: vndStr, title };
}

export function formatMoneyInline(
  usd: number | null | undefined,
  vnd: number | null | undefined,
  currency: CurrencyView,
  usdToVndRate = 25400,
): string {
  const { primary, secondary } = formatCurrencyDisplay(usd, vnd, currency, usdToVndRate);
  return secondary ? `${primary} (${secondary})` : primary;
}
