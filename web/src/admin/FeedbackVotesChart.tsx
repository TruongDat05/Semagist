import { useRef, useState } from 'react';
import { Download, ThumbsDown, ThumbsUp } from 'lucide-react';
import { computeAxisTicks } from './admin-metrics.ts';
import { chartPng } from './InsightCharts.tsx';

interface DayVotes { date: string; likes: number; dislikes: number }

/** Discrete daily vote counts. No interpolated values or fractional count axes. */
export function FeedbackVotesChart({ data, timezone }: { data: DayVotes[]; timezone: string }) {
  const svg = useRef<SVGSVGElement>(null);
  const [activeDate, setActiveDate] = useState<string | null>(null);
  const [showLikes, setShowLikes] = useState(true);
  const [showDislikes, setShowDislikes] = useState(true);
  const [exportError, setExportError] = useState('');
  const likes = data.reduce((sum, day) => sum + day.likes, 0);
  const dislikes = data.reduce((sum, day) => sum + day.dislikes, 0);
  const max = Math.max(1, ...data.flatMap(day => [showLikes ? day.likes : 0, showDislikes ? day.dislikes : 0]));
  const ticks = computeAxisTicks(max, 4, true);
  const topTick = ticks[ticks.length - 1] || 1;
  const plotWidth = 640;
  const slot = plotWidth / Math.max(1, data.length);
  const barWidth = Math.min(14, slot * .32);
  const y = (count: number) => 180 - count / topTick * 140;
  const active = data.find(day => day.date === activeDate);
  const stride = Math.max(1, Math.ceil(data.length / 6));
  return <section className="admin-card feedback-votes-chart" aria-label="Daily answer feedback">
    <div className="admin-card-head">
      <div><h3>Daily feedback</h3><p>Latest answer votes by day · {timezone}</p></div>
      <button type="button" className="btn btn-secondary btn-sm" aria-label="Export daily feedback PNG" onClick={() => {
        if (svg.current) void chartPng(svg.current).catch(() => setExportError('Could not export this chart. Please try again.'));
      }}><Download size={13} aria-hidden="true"/> PNG</button>
    </div>
    <div className="feedback-chart-toolbar">
      <div className="insight-legend" role="group" aria-label="Feedback chart series">
        <button type="button" aria-pressed={showLikes} onClick={() => setShowLikes(!showLikes)}><ThumbsUp size={13} aria-hidden="true"/><i className="feedback-likes-key"/>{likes} {likes === 1 ? 'like' : 'likes'}</button>
        <button type="button" aria-pressed={showDislikes} onClick={() => setShowDislikes(!showDislikes)}><ThumbsDown size={13} aria-hidden="true"/><i className="feedback-dislikes-key"/>{dislikes} {dislikes === 1 ? 'dislike' : 'dislikes'}</button>
      </div>
      <span className="insight-muted">{data.length} calendar {data.length === 1 ? 'day' : 'days'}</span>
    </div>
    <svg ref={svg} viewBox="0 0 720 232" role="img" aria-label={`Daily feedback: ${likes} likes and ${dislikes} dislikes. Exact daily counts are available below.`}>
      <title>Daily feedback · {data[0]?.date} to {data[data.length - 1]?.date} · {timezone}</title>
      {ticks.map(tick => <g key={tick} className="feedback-axis-tick"><line x1="48" x2="688" y1={y(tick)} y2={y(tick)} stroke="var(--border)" strokeDasharray={tick ? '3 5' : undefined}/><text x="36" y={y(tick) + 4} textAnchor="end" fill="var(--ink-muted)" fontSize="11">{tick}</text></g>)}
      {data.map((day, index) => {
        const centre = 48 + (index + .5) * slot;
        return <g key={day.date} className="feedback-day" data-date={day.date} data-likes={day.likes} data-dislikes={day.dislikes}
          tabIndex={0} role="img" aria-label={`${day.date}: ${day.likes} likes, ${day.dislikes} dislikes`}
          onMouseEnter={() => setActiveDate(day.date)} onMouseLeave={() => setActiveDate(null)} onFocus={() => setActiveDate(day.date)} onBlur={() => setActiveDate(null)}>
          {showLikes && <rect className="feedback-like-bar" x={centre - barWidth - 1} y={y(day.likes)} width={barWidth} height={180 - y(day.likes)} rx="2" fill="var(--admin-green)"><title>{day.date}: {day.likes} likes</title></rect>}
          {showDislikes && <rect className="feedback-dislike-bar" x={centre + 1} y={y(day.dislikes)} width={barWidth} height={180 - y(day.dislikes)} rx="2" fill="var(--admin-error)"><title>{day.date}: {day.dislikes} dislikes</title></rect>}
          {data.length <= 90 && showLikes && day.likes > 0 && <text x={centre - barWidth / 2 - 1} y={y(day.likes) - 8} textAnchor="middle" fontSize="11" fill="var(--admin-green)">{day.likes}</text>}
          {data.length <= 90 && showDislikes && day.dislikes > 0 && <text x={centre + barWidth / 2 + 1} y={y(day.dislikes) - 8} textAnchor="middle" fontSize="11" fill="var(--admin-error)">{day.dislikes}</text>}
          <rect x={48 + index * slot} y="24" width={slot} height="160" fill="transparent"><title>{day.date}: {day.likes} likes, {day.dislikes} dislikes</title></rect>
          {(index % stride === 0 || index === data.length - 1) && <text x={centre} y="211" textAnchor="middle" fontSize="11" fill="var(--ink-muted)">{day.date.slice(5)}</text>}
        </g>;
      })}
    </svg>
    <p className="feedback-chart-readout" aria-live="polite">{active ? `${active.date} · ${active.likes} ${active.likes === 1 ? 'like' : 'likes'} · ${active.dislikes} ${active.dislikes === 1 ? 'dislike' : 'dislikes'}` : likes + dislikes ? `${likes + dislikes} current ${likes + dislikes === 1 ? 'vote' : 'votes'} in this period. Updated votes use the day of their latest change.` : 'No votes in this period. Feedback will appear here automatically.'}</p>
    <details className="feedback-exact-counts"><summary>View exact daily counts</summary><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>Date ({timezone})</th><th>Likes</th><th>Dislikes</th><th>Total</th></tr></thead><tbody>
      {data.map(day => <tr key={day.date}><td>{day.date}</td><td>{day.likes}</td><td>{day.dislikes}</td><td>{day.likes + day.dislikes}</td></tr>)}
    </tbody></table></div></details>
    {exportError && <p role="alert" className="insight-warning">{exportError}</p>}
  </section>;
}
