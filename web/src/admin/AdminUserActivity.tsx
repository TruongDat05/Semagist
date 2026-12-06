import { useEffect, useState } from 'react';
import { ArrowLeft, ChevronDown, Search } from 'lucide-react';
import { adminRequest, buildQueryString } from './admin-api.ts';
import { formatMoneyInline, type CurrencyView } from './AdminCharts.tsx';
import { number } from './InsightCharts.tsx';

type View = 'research' | 'requests';
interface TraceItem {
  run_id: string | null;
  created_at: string;
  question?: string;
  paper_title?: string;
  paper_key?: string;
  model?: string;
  status: string;
  requests?: number;
  tokens?: number;
  cost_usd: number | null;
  unknown_cost_requests?: number;
  id?: number;
  operation?: string;
  provider?: string;
  input_tokens?: number;
  output_tokens?: number;
  cached_tokens?: number;
  reasoning_tokens?: number;
  latency_ms?: number;
  error_type?: string;
  error_message?: string;
  usage_is_estimated?: boolean;
}
interface ActivityResponse {
  view:View;
  summary: { questions: number; requests: number; tokens: number; cost_usd: number | null; unknown_cost_requests: number };
  items: TraceItem[];
  total: number;
  offset: number;
  limit: number;
  period: { date_from: string; date_to: string; timezone: string };
}
interface Props {
  token: string; accountId: string; currency: CurrencyView; rate: number;
  range: string; dateFrom: string; dateTo: string; timezone: string;
}

const statusLabel = (status: string) => ({ completed: 'Complete', success: 'Success', success_estimated: 'Success', error: 'Failed', failed: 'Failed', queued: 'Queued', running: 'Running', failed_or_cancelled: 'Stopped', cancelled: 'Cancelled' }[status] ?? status.replace(/_/g, ' '));

export function AdminUserActivity({ token, accountId, currency, rate, range, dateFrom, dateTo, timezone }: Props) {
  const [view, setView] = useState<View>('research');
  const [runId, setRunId] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<ActivityResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState<number | null>(null);
  useEffect(() => {
    let controller: AbortController | undefined;
    async function load() {
      controller?.abort();
      const current = new AbortController();
      controller = current;
      setLoading(true); setError('');
      try {
        const response = await adminRequest<ActivityResponse>(`/users/${encodeURIComponent(accountId)}/activity${buildQueryString({ range, timezone, view, run_id: runId || undefined, q: search, offset, limit: 20, ...(range === 'custom' ? { date_from: dateFrom, date_to: dateTo } : {}) })}`, token, { signal: current.signal });
        if (!current.signal.aborted) setData(response);
      } catch (error) {
        if (!current.signal.aborted) setError(error instanceof Error ? error.message : 'Could not load account activity.');
      } finally {
        if (!current.signal.aborted) setLoading(false);
      }
    }
    const debounce = window.setTimeout(() => void load(), search ? 250 : 0);
    const interval = window.setInterval(() => { if (!document.hidden) void load(); }, 30_000);
    return () => { controller?.abort(); window.clearTimeout(debounce); window.clearInterval(interval); };
  }, [token, accountId, range, dateFrom, dateTo, timezone, view, runId, search, offset]);
  const items=data?.view===view?data.items:[];
  const money = (value: number | null) => value == null ? 'Unpriced' : formatMoneyInline(value, null, currency, rate);
  const changeView = (next: View) => { setView(next); setOffset(0); setRunId(''); setExpanded(null); setSearch(''); };
  const time = (iso: string) => new Date(iso).toLocaleString('en-GB', { timeZone: timezone, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  return <section className="admin-user-activity" aria-label="Account research activity" aria-busy={loading}>
    <div className="insight-account-metrics">
      <div><span>Questions</span><strong>{number(data?.summary.questions ?? 0)}</strong></div>
      <div><span>Provider requests</span><strong>{number(data?.summary.requests ?? 0)}</strong></div>
      <div><span>Tokens</span><strong>{number(data?.summary.tokens ?? 0)}</strong></div>
      <div><span>API cost</span><strong>{money(data?data.summary.cost_usd:0)}</strong></div>
    </div>
    <div className="insight-trace-toolbar">
      <div className="insight-tabs" role="group" aria-label="Activity type">
        <button type="button" aria-pressed={view === 'research'} className={view === 'research' ? 'is-active' : ''} onClick={() => changeView('research')}>Research questions</button>
        <button type="button" aria-pressed={view === 'requests'} className={view === 'requests' ? 'is-active' : ''} onClick={() => changeView('requests')}>Provider requests</button>
      </div>
      <label className="insight-account-search"><Search size={14} aria-hidden="true"/><input type="search" aria-label="Search account activity" placeholder={view === 'research' ? 'Find a question or paper…' : 'Find an operation or model…'} value={search} onChange={event => { setSearch(event.target.value); setOffset(0); }}/></label>
    </div>
    <p className="insight-small-note">{runId?'Complete provider trace for this question':data ? `${data.period.date_from} – ${data.period.date_to} · ${timezone}` : 'Selected period'}{loading ? ' · Updating…' : ''}</p>
    {runId && <button type="button" className="insight-trace-back" onClick={() => { setRunId(''); setOffset(0); }}><ArrowLeft size={14} aria-hidden="true"/>All provider requests <small>{runId}</small></button>}
    {error && <div className="admin-banner is-danger" role="alert">{error}</div>}
    {!error && !loading && items.length === 0 && <div className="insight-quiet-empty"><strong>{search ? 'No matching activity' : view === 'research' ? 'No questions yet' : 'No provider requests yet'}</strong><p>{search ? 'Try another question, paper or model.' : 'Activity will appear here automatically as this person uses Semagist.'}</p></div>}
    {view === 'research' ? <div className="insight-timeline">{items.map(item => <article className="insight-timeline-item" key={item.run_id}>
      <div className="insight-timeline-heading"><time dateTime={item.created_at}>{time(item.created_at)}</time><span className={`insight-status-label ${['completed', 'success'].includes(item.status) ? 'is-success' : ''}`}>{statusLabel(item.status)}</span></div>
      <h4>{item.question || 'Research question · content no longer retained'}</h4>
      <p className="insight-paper-title">{item.paper_title || item.paper_key || 'Paper details unavailable'}</p>
      <div className="insight-run-meta"><span>{number(item.requests ?? 0)} provider calls</span><span>{number(item.tokens ?? 0)} tokens</span><span>{money(item.cost_usd)}</span>{item.model && <span>{item.model}</span>}</div>
      <div className="insight-run-actions"><code title="Run ID">{item.run_id}</code><button type="button" className="admin-link-btn" onClick={() => { setView('requests'); setRunId(item.run_id ?? ''); setOffset(0); setSearch(''); }}>Trace requests →</button></div>
      {item.error_message && <p className="insight-warning">{item.error_message}</p>}
    </article>)}</div> : <div className="insight-request-list">{items.map(item => <article className="insight-request-item" key={item.id}>
      <button type="button" className="insight-request-summary" aria-expanded={expanded === item.id} onClick={() => setExpanded(expanded === item.id ? null : item.id ?? null)}>
        <span><strong>{item.operation?.replace(/_/g, ' ')}</strong><small>{item.model}</small></span><span><strong>{money(item.cost_usd)}</strong><small className={['error','failed','failed_or_cancelled'].includes(item.status)?'insight-status-error':''}>{statusLabel(item.status)} · {time(item.created_at)}</small></span><ChevronDown size={15} aria-hidden="true"/>
      </button>
      {expanded === item.id && <div className="insight-request-details"><dl className="insight-definition-list">
        {[['Status', statusLabel(item.status)], ['Provider', item.provider ?? ''], ['Input tokens', number(item.input_tokens ?? 0)], ['Output tokens', number(item.output_tokens ?? 0)], ['Cached input', number(item.cached_tokens ?? 0)], ['Reasoning output', number(item.reasoning_tokens ?? 0)], ['Latency', `${number(item.latency_ms ?? 0)} ms`], ['Usage source', item.usage_is_estimated ? 'Estimated tokens' : 'Provider-reported tokens']].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        <div><dt>Run ID</dt><dd><code>{item.run_id || 'Standalone operation'}</code></dd></div>
      </dl>{item.error_type && <p className="insight-warning">{item.error_type}</p>}</div>}
    </article>)}</div>}
    {data && data.total > 20 && <div className="admin-pagination"><span>{offset + 1}–{Math.min(offset + 20, data.total)} of {data.total}</span><div className="admin-row-actions"><button type="button" className="btn btn-secondary btn-sm" disabled={loading || !offset} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous</button><button type="button" className="btn btn-secondary btn-sm" disabled={loading || offset + 20 >= data.total} onClick={() => setOffset(offset + 20)}>Next</button></div></div>}
  </section>;
}
