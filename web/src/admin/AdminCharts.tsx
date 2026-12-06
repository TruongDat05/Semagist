import React, { useState } from 'react';
import { computeAxisTicks } from './admin-metrics.ts';

export {
  formatCurrencyDisplay, formatMoneyInline, formatUsd, formatVnd,
  type CurrencyView,
} from './admin-metrics.ts';

export interface GrowthPoint {
  date: string;
  new_users: number;
  cumulative_users: number;
  active_users: number;
}

export function formatCompactNumber(n: number): string {
  if (!Number.isFinite(n)) return '0';
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString('en-US');
}

export function formatShortDate(iso: string): string {
  if (!iso || iso.length < 10) return iso;
  return iso.slice(5, 10);
}

export const UserGrowthChart: React.FC<{ data: GrowthPoint[]; timezone?: string }> = ({ data, timezone = 'UTC' }) => {
  const [activeIdx, setActiveIdx] = useState<number | null>(null);
  if (!data.length) {
    return <p className="admin-empty-chart">No user registration data in this window.</p>;
  }

  const width = 560;
  const height = 195;
  const padL = 40;
  const padR = 16;
  const padT = 16;
  const padB = 30;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const maxCum = Math.max(1, ...data.map((d) => d.cumulative_users));
  const ticks = computeAxisTicks(maxCum, 4, true);
  const topTick = Math.max(1, ticks[ticks.length - 1] ?? maxCum);
  const stepX = data.length > 1 ? innerW / (data.length - 1) : innerW / 2;

  const points = data.map((d, idx) => {
    const x = padL + (data.length > 1 ? idx * stepX : innerW / 2);
    const y = padT + innerH - (d.cumulative_users / topTick) * innerH;
    const barH = (d.new_users / topTick) * innerH;
    return { x, y, barH, item: d };
  });

  const linePath = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
  const areaPath = `${linePath} L ${points[points.length - 1].x.toFixed(1)} ${(padT + innerH).toFixed(1)} L ${points[0].x.toFixed(1)} ${(padT + innerH).toFixed(1)} Z`;
  const hovered = activeIdx !== null ? points[activeIdx] : null;
  const labelStride = Math.max(1, Math.ceil(data.length / 6));

  return (
    <div className="admin-chart-wrap">
      {hovered && (
        <div className="admin-chart-tooltip" role="status">
          <strong>{hovered.item.date}</strong>
          <span>Total: {hovered.item.cumulative_users.toLocaleString()}</span>
          <span>New: +{hovered.item.new_users}</span>
          <span>AI active: {hovered.item.active_users}</span>
        </div>
      )}
      <svg viewBox={`0 0 ${width} ${height}`} className="admin-svg-chart" role="img" aria-label="User growth over time; exact counts in table below">
        {ticks.map((tick) => {
          const y = padT + innerH * (1 - tick / topTick);
          return (
            <g key={tick}>
              <line x1={padL} y1={y} x2={width - padR} y2={y} className="chart-grid-line" />
              <text x={padL - 6} y={y + 3} textAnchor="end" className="chart-axis-text">
                {tick.toLocaleString()}
              </text>
            </g>
          );
        })}

        <path d={areaPath} className="chart-area-accent" />
        <path d={linePath} className="chart-line-accent" fill="none" />

        {points.map((p, idx) => (
          <g
            key={p.item.date}
            tabIndex={0}
            aria-label={`${p.item.date}: ${p.item.cumulative_users} total users, +${p.item.new_users} new`}
            onMouseEnter={() => setActiveIdx(idx)}
            onMouseLeave={() => setActiveIdx(null)}
            onFocus={() => setActiveIdx(idx)}
            onBlur={() => setActiveIdx(null)}
          >
            <rect
              x={p.x - Math.max(2, Math.min(8, stepX * 0.35))}
              y={padT + innerH - p.barH}
              width={Math.max(4, Math.min(16, stepX * 0.7))}
              height={Math.max(1, p.barH)}
              rx={2}
              className="chart-bar-secondary"
            />
            <circle
              cx={p.x}
              cy={p.y}
              r={activeIdx === idx ? 4.5 : data.length > 60 ? 1.5 : 2.5}
              className="chart-dot-accent"
            />
            <rect
              x={p.x - Math.max(6, stepX / 2)}
              y={padT}
              width={Math.max(12, stepX)}
              height={innerH}
              fill="transparent"
            />
            {(idx % labelStride === 0 || idx === data.length - 1) && (
              <text x={p.x} y={height - 8} textAnchor="middle" className="chart-axis-text">
                {formatShortDate(p.item.date)}
              </text>
            )}
          </g>
        ))}
      </svg>
      <details className="admin-chart-data">
        <summary>View daily registration table ({timezone})</summary>
        <div className="admin-table-scroll">
          <table className="admin-table is-compact">
            <thead>
              <tr>
                <th>Date ({timezone})</th>
                <th>Cumulative</th>
                <th>New Signups</th>
                <th>Active AI Users</th>
              </tr>
            </thead>
            <tbody>
              {data.map((p) => (
                <tr key={p.date}>
                  <td className="admin-mono">{p.date}</td>
                  <td className="admin-mono">{p.cumulative_users.toLocaleString()}</td>
                  <td className="admin-mono">+{p.new_users.toLocaleString()}</td>
                  <td className="admin-mono">{p.active_users.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
};
