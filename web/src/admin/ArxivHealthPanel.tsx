import { useEffect, useState, type FormEvent } from 'react';
import { RefreshCw } from 'lucide-react';
import { apiUrl } from '../environment';
import { fetchWithAdminReauth } from '../admin-security';
import { useI18n } from '../i18n';

interface ArxivPolicy {
  api_interval_seconds: number; html_interval_seconds: number; queue_limit: number;
  queue_timeout_seconds: number; search_timeout_seconds: number;
  metadata_ttl_seconds: number; page_ttl_seconds: number;
}
const INTERACTIVE_PROFILE: ArxivPolicy = { api_interval_seconds:3,html_interval_seconds:1,queue_limit:24,
  queue_timeout_seconds:6,search_timeout_seconds:20,metadata_ttl_seconds:21600,page_ttl_seconds:600 };
interface ArxivMetrics {
  policy?: ArxivPolicy;
  requests: number; cache_hits: number; cache_misses: number; cache_hit_rate: number | null;
  queue_length: number; deduplicated: number; stale_served: number; api_interval_seconds: number;
  queue_limit_per_scope: number; http_statuses: Record<string,number>;
  scopes: {scope: string; open_until: number; last_status: string | null; queue_length: number; active: number}[];
}

export function ArxivHealthPanel({ token }: { token: string }) {
  const { t, locale } = useI18n();
  const [data, setData] = useState<ArxivMetrics | null>(null);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<ArxivPolicy | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveStatus, setSaveStatus] = useState<'ok'|'error'|null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      if (document.visibilityState === 'hidden') return;
      setBusy(true);
      try {
        const response = await fetchWithAdminReauth(apiUrl('/api/v1/admin/operations/arxiv'), {
          headers: { Authorization: `Bearer ${token}` }, signal: controller.signal,
        }, token);
        if (!response.ok) throw new Error('Unavailable');
        const result: ArxivMetrics = await response.json();
        if (!controller.signal.aborted) { setData(result); setDraft(previous=>previous??result.policy??null); setError(false); }
      } catch { if (!controller.signal.aborted) setError(true); }
      finally { if (!controller.signal.aborted) setBusy(false); }
    };
    void load();
    const timer = window.setInterval(() => void load(), 15000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [token, revision]);
  const number = (value: number) => value.toLocaleString(locale);
  const save = async (event: FormEvent) => {
    event.preventDefault(); if (!draft || saving) return;
    setSaving(true); setSaveStatus(null);
    try {
      const response=await fetchWithAdminReauth(apiUrl('/api/v1/admin/operations/arxiv'),{
        method:'PUT',headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/json'},body:JSON.stringify(draft),
      },token);
      if(!response.ok) throw new Error('Rejected');
      const next:ArxivMetrics=await response.json();setData(next);setDraft(next.policy??draft);setSaveStatus('ok');
    } catch { setSaveStatus('error'); } finally {setSaving(false);}
  };

  return <section className="admin-card arxiv-health-panel" aria-busy={busy}>
    <div className="admin-card-head admin-card-head-row">
      <div><h3>{t('arxivOps.title')}</h3><p>{t('arxivOps.subtitle')}</p></div>
      <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => setRevision(v=>v+1)}>
        <RefreshCw size={14} aria-hidden="true" />{t('usage.refresh')}
      </button>
    </div>
    {error && <p className="admin-banner is-warn" role="status">{t('arxivOps.error')}</p>}
    {data && <>
      <div className="admin-meta-grid">
        {[
          [t('arxivOps.requests'),number(data.requests)],
          [t('arxivOps.cache'),data.cache_hit_rate == null ? '—' : new Intl.NumberFormat(locale,{style:'percent',maximumFractionDigits:1}).format(data.cache_hit_rate)],
          [t('arxivOps.queue'),number(data.queue_length)],
          [t('arxivOps.dedup'),number(data.deduplicated)],
        ].map(([label,value])=><div className="admin-meta-cell" key={label}><span className="admin-meta-label">{label}</span><strong>{value}</strong></div>)}
      </div>
      <p className="admin-hint">{t('arxivOps.cacheDetail',{hits:number(data.cache_hits),misses:number(data.cache_misses),stale:number(data.stale_served)})}</p>
      <p className="admin-hint">{t('arxivOps.capacity',{seconds:data.api_interval_seconds,limit:data.queue_limit_per_scope})}</p>
      <div className="admin-table-scroll"><table className="admin-table"><thead><tr>
        <th>{t('arxivOps.source')}</th><th>{t('arxivOps.circuit')}</th><th>{t('arxivOps.queue')}</th><th>{t('arxivOps.status')}</th><th>{t('arxivOps.retry')}</th>
      </tr></thead><tbody>{data.scopes.map(source=><tr key={source.scope}>
        <td>{source.scope === 'api' ? 'arXiv API' : source.scope === 'search' ? 'arXiv Search' : 'arXiv HTML'}</td>
        <td><span className={`admin-pill ${source.open_until>Date.now()/1000?'is-warn':'is-ok'}`}>{t(source.open_until>Date.now()/1000?'arxivOps.open':'arxivOps.closed')}</span></td>
        <td>{number(source.queue_length)}</td><td>{source.last_status??'—'}</td>
        <td>{source.open_until>Date.now()/1000?new Date(source.open_until*1000).toLocaleTimeString(locale):'—'}</td>
      </tr>)}</tbody></table></div>
      <div className="admin-row-actions" aria-label={t('arxivOps.status')}>
        {Object.entries(data.http_statuses).map(([status,count])=><span key={status} className="admin-pill">{status}: {number(count)}</span>)}
        {Object.keys(data.http_statuses).length===0&&<span className="admin-hint">{t('arxivOps.empty')}</span>}
      </div>
    </>}
    {draft && <form className="arxiv-policy-form" onSubmit={event=>void save(event)}>
      <h4>{t('arxivOps.policy')}</h4><p className="admin-hint">{t('arxivOps.policyHint')}</p>
      <div className="admin-limits-grid">
        {([
          ['api_interval_seconds','arxivOps.apiInterval',3,60],
          ['html_interval_seconds','arxivOps.htmlInterval',1,10],
          ['queue_limit','arxivOps.queueLimit',4,128],
          ['queue_timeout_seconds','arxivOps.queueWait',1,25],
          ['search_timeout_seconds','arxivOps.searchDeadline',5,45],
          ['metadata_ttl_seconds','arxivOps.metadataTtl',300,86400],
          ['page_ttl_seconds','arxivOps.pageTtl',60,1800],
        ] as const).map(([key,label,min,max])=><label key={key}>
          <span>{t(label)} ({min}–{max})</span>
          <input name={key} type="number" required min={min} max={max} step={['queue_limit','metadata_ttl_seconds','page_ttl_seconds'].includes(key)?1:0.1} value={draft[key]} disabled={saving}
            onChange={event=>{setDraft({...draft,[key]:Number(event.target.value)});setSaveStatus(null);}} />
        </label>)}
      </div>
      <div className="admin-row-actions">
        <button type="button" className="btn btn-secondary btn-sm" disabled={saving} onClick={()=>{setDraft(INTERACTIVE_PROFILE);setSaveStatus(null);}}>{t('arxivOps.applyProfile')}</button>
        <button type="submit" className="btn btn-primary btn-sm" disabled={saving}>{saving?t('auth.saving'):t('arxivOps.save')}</button>
      </div>
      {saveStatus && <p role={saveStatus==='error'?'alert':'status'} className={`admin-banner ${saveStatus==='error'?'is-error':'is-success'}`}>{t(saveStatus==='ok'?'arxivOps.saved':'arxivOps.saveError')}</p>}
    </form>}
  </section>;
}
