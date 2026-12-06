import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Download, FileText, Search, ArrowUpRight } from 'lucide-react';
import { fetchAdminOperations, formatBytes, type AdminOperationsState } from '../credits-api.ts';
import { downloadAdminCsv } from './admin-api.ts';
import { fetchInsights, fetchRecords, type InsightFilters, type InsightReport, type RecordsReport } from './insights-api.ts';
import { FeedbackVotesChart } from './FeedbackVotesChart.tsx';
import { Distribution, Trend, number, percent } from './InsightCharts.tsx';
import { formatCompactNumber, formatMoneyInline, formatVnd, UserGrowthChart, type CurrencyView } from './AdminCharts.tsx';

type Mode='overview'|'analytics'|'feedback'|'records'|'exports';
export function AdminInsights({token,mode,range,dateFrom,dateTo,timezone,currency,revision,onUser,onOpenUsers}:{onOpenUsers?:()=>void;token:string;mode:Mode;
  range:string;dateFrom:string;dateTo:string;timezone:string;currency:CurrencyView;revision:number;onUser:(id:string)=>void}) {
  const [data,setData]=useState<InsightReport|null>(null);
  const [ops,setOps]=useState<AdminOperationsState|null>(null);
  const [recordData,setRecordData]=useState<RecordsReport|null>(null);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');
  const [exportError,setExportError]=useState('');
  const [busy,setBusy]=useState(false);
  const [model,setModel]=useState('all');const [provider,setProvider]=useState('all');const [operation,setOperation]=useState('all');
  const [owner,setOwner]=useState('');const [archived,setArchived]=useState(false);const [recordOffset,setRecordOffset]=useState(0);
  const [section,setSection]=useState('AI Usage');
  const [accountSearch,setAccountSearch]=useState('');
  const [showUsageDetails,setShowUsageDetails]=useState(false);
  const content=useRef<HTMLDivElement>(null);
  const effectiveRange=mode==='records'?'all':range;
  useEffect(()=>{
    let controller:AbortController|undefined;
    const filters:InsightFilters={range:effectiveRange,timezone,model,provider,operation,owner_id:owner,
      ...(effectiveRange==='custom'?{date_from:dateFrom,date_to:dateTo}:{})};
    async function load(refresh=false) {
      controller?.abort();
      const current=new AbortController();controller=current;
      setLoading(true);setError('');
      try {
        const [report,operations]=await Promise.all([
          fetchInsights(token,filters,current.signal,refresh),
          fetchAdminOperations(token,current.signal).catch(()=>null),
        ]);
        if(current.signal.aborted)return;
        if(mode==='records') {
          const records=await fetchRecords(token,current.signal,recordOffset);
          if(current.signal.aborted)return;
          setRecordData(records);
        }
        setOps(operations);setData(report);
      } catch(error) {
        if(!current.signal.aborted)setError(error instanceof Error?error.message:'Could not load the dashboard. Please try again.');
      } finally {
        if(!current.signal.aborted)setLoading(false);
      }
    }
    void load(revision>0);
    const update=()=>{if(!document.hidden)void load(true);};
    const interval=window.setInterval(update,30_000);
    window.addEventListener('focus',update);
    return ()=>{controller?.abort();window.clearInterval(interval);window.removeEventListener('focus',update);};
  },[token,effectiveRange,dateFrom,dateTo,timezone,model,provider,operation,owner,revision,mode,recordOffset]);
  async function exportReport(format:'csv'|'json',kind:'report'|'records'='report') {
    setBusy(true);setExportError('');
    try{await downloadAdminCsv(token,kind,{range:effectiveRange,timezone,model,provider,operation,owner_id:owner,
      ...(effectiveRange==='custom'?{date_from:dateFrom,date_to:dateTo}:{})},format);}
    catch(e){setExportError(e instanceof Error?e.message:'Export failed.');}finally{setBusy(false);}
  }
  const displayMoney=(n:number|null)=>n==null?'Unpriced':formatMoneyInline(n,null,currency,data?.finance.usd_to_vnd_rate??25400);
  const kpi=(label:string,value:string,detail:string)=><article className="admin-kpi-card insight-kpi" key={label}>
    <div className="admin-kpi-toprow"><span className="admin-kpi-label">{label}</span></div>
    <strong className="admin-kpi-value" title={value}>{value}</strong><p className="admin-kpi-meta">{detail}</p></article>;
  if(!data&&loading)return <div className="insight-loading" role="status">Loading your workspace…<div className="insight-skeleton"/><div className="insight-skeleton"/></div>;
  if(!data)return <div className="admin-banner is-danger" role="alert"><div><strong>Dashboard unavailable</strong><p>{error||'Please refresh to try again.'}</p></div></div>;
  const f=data.finance,u=data.usage,r=data.research;
  const matchingAccounts=(data.accounts??[]).filter(account=>`${account.name} ${account.email}`.toLowerCase().includes(accountSearch.toLowerCase()));
  const currentProviderFilters=model!=='all'||provider!=='all'||operation!=='all';
  const rows=data.series.map(p=>({...p,cost_display:p.cost_usd==null?null:p.cost_usd*(currency==='vnd'?f.usd_to_vnd_rate:1)}));
  const moneyTick=(n:number|null)=>n==null?'0':currency==='vnd'?formatVnd(n):n===0?'$0':`$${n<.01?n.toPrecision(2):n.toFixed(2)}`;
  const summary=<section className="insight-grid insight-kpis" aria-label="Period key metrics">
    {kpi('Active users',number(data.users.selected_active),`${number(data.users.lifetime_registered)} registered · ${number(data.users.new_users)} new in period`)}
    {kpi('User questions',number(r.questions),`${number(r.conversations)} conversations in period`)}
    {kpi('Provider requests',number(u.requests),`${formatCompactNumber(u.tokens)} tokens processed`)}
    {kpi('Estimated API cost',currency==='both'&&f.estimated_api_cost_usd!=null?formatMoneyInline(f.estimated_api_cost_usd,null,'usd',f.usd_to_vnd_rate):displayMoney(f.estimated_api_cost_usd),`${currency==='both'&&f.estimated_api_cost_usd!=null?formatVnd(f.estimated_api_cost_usd*f.usd_to_vnd_rate)+' · ':''}${u.requests?`${f.known_cost_requests} priced · ${f.unknown_cost_requests} unpriced`:'No requests yet'}`)}
  </section>;
  const performance=<section className="insight-grid insight-performance" aria-label="Operational performance">
    {[
      ['DAU / WAU / MAU',`${number(data.live.dau)} / ${number(data.live.wau)} / ${number(data.live.mau)}`,'Research activity in the last 1 / 7 / 30 days'],
      ['Online users',number(data.live.online_users),'Seen within the last 15 minutes'],
      ['Average / P95 latency',`${u.avg_latency_ms==null?'0 ms':Math.round(u.avg_latency_ms)+' ms'} / ${u.p95_latency_ms==null?'0 ms':Math.round(u.p95_latency_ms)+' ms'}`,`${u.latency_samples} measured attempts · selected period`],
      ['Cache efficiency',percent(u.cache_efficiency_pct),'Input served from the provider cache'],
    ].map(([label,value,note])=><article className="insight-stat" key={label}><span>{label}</span><strong>{value}</strong><small>{note}</small></article>)}
  </section>;
  const distributions=<>
    <div className="insight-span-6"><Distribution title="Model distribution" rows={data.dimensions.model} currency={currency} rate={f.usd_to_vnd_rate} onSelect={row=>{setModel(row.label);setProvider(row.provider??'all');if(!data.catalog.active.includes(row.label))setArchived(true);}}/></div>
    <div className="insight-span-6"><Distribution title="Operation distribution" rows={data.dimensions.operation} currency={currency} rate={f.usd_to_vnd_rate} onSelect={row=>setOperation(row.label)}/></div>
  </>;
  const tokenRows=data.series.map(p=>({date:p.date,...p.token_parts}));
  const tokenTrend=<Trend title="Token composition" rows={tokenRows} stacked series={[
    {key:'uncached_input',label:'Uncached input'},{key:'cached_input',label:'Cached input'},
    {key:'visible_output',label:'Visible output'},{key:'reasoning_output',label:'Reasoning output'}]}/>;
  const finance=<section className="admin-card insight-economics"><div className="admin-card-head"><div><h3>API unit economics</h3><p>{f.scope}</p></div><span className="admin-pill">Admin only</span></div>
    <dl className="insight-definition-list">
      {[
        ['Estimated REFERENCE cost',displayMoney(f.estimated_reference_cost_usd)],['Historical snapshot cost',displayMoney(f.historical_snapshot_cost_usd)],
        ['Stored cost · origin unverified',displayMoney(f.stored_unverified_cost_usd)],['Provider-confirmed / invoiced cost','N/A'],
        ['Paid / promotional credits',`${number(f.paid_credits_consumed)} / ${number(f.promotional_credits_consumed)}`],
        ['Unknown credit source',number(f.unknown_source_credits)],['Effective markup · charged only',f.effective_markup_charged_only==null?'N/A':`${number(f.effective_markup_charged_only)}×`],
        ['Nominal inference spread',displayMoney(f.nominal_inference_spread_usd)],['Uncollected credits',number(f.uncollected_credits)],['Nominal / debit reconciliation gap',`${number(f.nominal_charge_reconciliation_gap_credits)} Credits`],['Uncertain cost exposure',`${displayMoney(f.uncertain_cost_exposure_usd)} · ${f.uncertain_attempts} attempts`],['Cash receipts / refunds (VND)',`${formatVnd(f.gross_cash_collected_vnd)} / ${formatVnd(f.cash_refunded_vnd)}`],
        ['Zero-charge settled attempts',number(f.zero_charge_attempts)],['Recognized revenue / contribution profit','N/A'],
      ].filter((_,i)=>mode!=='overview'||[0,1,2,4,6,7].includes(i)).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
    <p className="admin-hint">Nominal spread includes promotional credits. It is not recognized revenue or profit. Currency conversion uses {number(f.usd_to_vnd_rate)} VND/USD for display.</p>
    {f.discrepancies.map(d=><p className="insight-warning" key={d}>{d}</p>)}
  </section>;
  const feedback=<>
    <section className="insight-grid insight-kpis" aria-label="Answer feedback totals">
      {kpi('Approval rate',percent(data.feedback.approval_pct),`${data.feedback.likes} ${data.feedback.likes===1?'like':'likes'} · ${data.feedback.dislikes} ${data.feedback.dislikes===1?'dislike':'dislikes'}`)}
      {kpi('Answer votes',number(data.feedback.likes+data.feedback.dislikes),'Latest vote for each answer')}
      {kpi('Feedback coverage',percent(data.feedback.coverage_pct),`${data.feedback.covered_answers} of ${data.feedback.eligible_answers} completed answers`)}
      {kpi('Unique voters',number(data.feedback.unique_voters),'People who left answer feedback')}
    </section>
    <FeedbackVotesChart data={data.feedback.daily} timezone={timezone}/>
  </>;
  return <div className="admin-panel-stack insight-root" ref={content} aria-busy={loading}>
    <div className="insight-status"><span>{loading?'Updating…':`Updated ${new Date(data.generated_at).toLocaleTimeString('en-GB',{timeZone:timezone,hour:'2-digit',minute:'2-digit'})}`}</span><span className="insight-auto-refresh">Refreshes every 30 seconds</span>
      <span>{data.period.date_from} → {data.period.date_to} · {mode==='records'?'Lifetime records':timezone}</span>
      <button type="button" className="btn btn-secondary btn-sm" disabled={busy||loading||!!error} onClick={()=>void exportReport('csv',mode==='records'?'records':'report')}><Download size={13} aria-hidden="true"/> Export CSV</button>
    </div>
    {error&&<div className="admin-banner is-danger" role="alert">{error} · Showing previously loaded report; filters may differ.</div>}
    {exportError&&<div className="admin-banner is-danger" role="alert">{exportError}</div>}
    {(mode==='analytics'||mode==='exports')&&<section className="insight-filters admin-card" aria-label="Report filters">
      <label>Model<select value={model} onChange={e=>setModel(e.target.value)}><option value="all">All models</option>
        <optgroup label="Active runtime models">{data.catalog.active.map(m=><option key={m}>{m}</option>)}</optgroup>
        {archived&&<optgroup label="Archived models">{data.catalog.archived.map(m=><option key={m}>{m}</option>)}</optgroup>}</select></label>
      <label>Provider<select value={provider} onChange={e=>setProvider(e.target.value)}><option value="all">All providers</option>{data.catalog.providers.map(p=><option key={p}>{p}</option>)}</select></label>
      <label>Operation<select value={operation} onChange={e=>setOperation(e.target.value)}><option value="all">All operations</option>{data.catalog.operations.map(p=><option key={p}>{p}</option>)}</select></label>
      <label>Account ID<input type="search" value={owner} onChange={e=>setOwner(e.target.value)} placeholder="All accounts"/></label>
      <label className="insight-check"><input type="checkbox" checked={archived} onChange={e=>{setArchived(e.target.checked);if(!e.target.checked&&!data.catalog.active.includes(model))setModel('all');}}/> Include archived model filter</label>
      <button className="btn btn-secondary btn-sm" type="button" onClick={()=>{setModel('all');setProvider('all');setOperation('all');setOwner('');}}>Reset</button>
    </section>}
    {currentProviderFilters&&<p className="insight-warning">Usage is filtered. Research metrics use dates and account; cash, credits and nominal charges cover all operations. <button className="admin-link-btn" onClick={()=>{setModel('all');setProvider('all');setOperation('all');}}>Clear usage filters</button></p>}
    {mode==='overview'&&<>
      {summary}
      <div className="insight-grid insight-overview-primary">
        <div className="insight-span-7"><Trend title="Research activity" rows={rows} series={[{key:'questions',label:'Questions'},{key:'requests',label:'Provider requests',color:'var(--ink-muted)'}]}/></div>
        <section className="admin-card insight-span-5 insight-at-a-glance"><div className="admin-card-head"><h3>Workspace at a glance</h3><span className="insight-muted">Selected period</span></div>
          <dl className="insight-definition-list">
            {[
              ['Registered users',number(data.users.lifetime_registered)],['Verified accounts',number(data.users.verified_users)],
              ['Papers accessed',number(r.unique_papers)],['Notes & highlights',number(r.notes+r.highlights)],
              ['Online now',number(data.live.online_users)],['Successful requests',percent(u.success_rate_pct)],
            ].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
          </dl>
          <p className="insight-small-note">{number(data.live.dau)} daily · {number(data.live.wau)} weekly · {number(data.live.mau)} monthly active</p>
        </section>
      </div>
      <section className="admin-card insight-account-section">
        <div className="admin-card-head"><div><h3>Account activity</h3><p>Follow a person's questions, model requests and usage.</p></div>
          <label className="insight-account-search"><Search size={15} aria-hidden="true"/><input type="search" aria-label="Find account activity" placeholder="Find a person…" value={accountSearch} onChange={e=>setAccountSearch(e.target.value)}/></label>
        </div>
        <div className="admin-table-scroll"><table className="admin-table insight-account-table"><thead><tr><th>Account</th><th>Questions</th><th>Requests</th><th>Tokens</th><th>API cost</th><th>Last seen</th><th><span className="sr-only">Open account</span></th></tr></thead><tbody>
          {matchingAccounts.slice(0,8).map(account=><tr key={account.account_id}>
            <td><button className="insight-person" type="button" onClick={()=>onUser(account.account_id)}><span className="insight-avatar" aria-hidden="true">{account.name.trim().split(/\s+/).map(part=>part[0]).slice(0,2).join('').toUpperCase()}</span><span><strong>{account.name}</strong><small>{account.email}</small><small className="insight-mobile-usage">{number(account.questions)} questions · {number(account.requests)} requests</small></span></button></td>
            <td>{number(account.questions)}</td><td>{number(account.requests)}</td><td>{formatCompactNumber(account.tokens)}</td><td>{displayMoney(account.cost_usd)}{account.unknown_cost_requests>0&&<small>{account.unknown_cost_requests} unpriced</small>}</td>
            <td className="insight-last-seen">{account.last_active_at?new Date(account.last_active_at*1000).toLocaleString('en-GB',{timeZone:timezone,day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'}):'No activity yet'}</td>
            <td><button type="button" className="insight-open-account" aria-label={`View activity for ${account.name}`} onClick={()=>onUser(account.account_id)}>View activity <ArrowUpRight size={13} aria-hidden="true"/></button></td>
          </tr>)}
          {!matchingAccounts.length&&<tr><td colSpan={7} className="insight-empty-row">{accountSearch?'No accounts match this name or email.':'No accounts yet. New accounts and their activity will appear here automatically.'}</td></tr>}
        </tbody></table></div>
        {matchingAccounts.length>8&&<div className="insight-accounts-footer"><span>Showing 8 of {matchingAccounts.length} accounts</span>{onOpenUsers&&<button type="button" className="admin-link-btn" onClick={onOpenUsers}>View all accounts →</button>}</div>}
      </section>
      <section className="admin-card insight-finance-strip" aria-label="Period financial summary"><div className="admin-card-head"><h3>Billing &amp; service usage</h3><span className="insight-muted">Selected period · all operations</span></div>
        <dl>{[
          ['Service charges',displayMoney(f.nominal_service_charges_usd)],['Cash collected',currency==='vnd'?formatVnd(f.cash_collected_vnd):displayMoney(f.cash_collected_vnd/f.usd_to_vnd_rate)],
          ['Credits consumed',number(f.credits_consumed)],['Effective markup',f.effective_markup==null?'0×':`${number(f.effective_markup)}×`],
        ].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
        <p className="insight-small-note">Cash comes from payment receipts. Service charges also include promotional credits. {f.effective_markup==null?'No matched billed requests yet.':`Configured multiplier: ${f.configured_markup}×.`}</p>
        {f.discrepancies.length>0&&<details className="insight-data-notes"><summary>{f.discrepancies.length} reconciliation notes</summary>{f.discrepancies.map(note=><p key={note}>{note}</p>)}</details>}
      </section>
      <button type="button" className="insight-more-button" aria-expanded={showUsageDetails} onClick={()=>setShowUsageDetails(!showUsageDetails)}>{showUsageDetails?'Hide':'Explore'} model usage &amp; performance <span aria-hidden="true">{showUsageDetails?'−':'+'}</span></button>
      {showUsageDetails&&<>{performance}<div className="insight-grid">{distributions}<div className="insight-span-7">{tokenTrend}</div><section className="admin-card insight-span-5"><div className="admin-card-head"><h3>User growth</h3></div><UserGrowthChart data={data.users.growth} timezone={timezone}/></section></div>
        <section className="admin-card insight-health"><div className="admin-card-head"><h3>System health</h3><span className="insight-muted">{ops?'Current observation':'Waiting for telemetry'}</span></div><div className="insight-health-stats"><span>Active runs <strong>{number(ops?.resources.active_runs??0)}</strong></span><span>Connections <strong>{number(ops?.resources.sse_connections??0)}</strong></span><span>Memory <strong>{ops?formatBytes(ops.resources.rss_bytes):'0 B'}</strong></span><span>Database <strong>{ops?formatBytes(ops.resources.database_bytes):'0 B'}</strong></span></div></section>
      </>}
    </>}
    {mode==='analytics'&&<>
      <div className="insight-tabs" role="group" aria-label="Analytics category">{['AI Usage','User Growth','Research Activity','Engagement','Cost Analysis'].map(s=><button type="button" key={s} aria-pressed={section===s} className={section===s?'is-active':''} onClick={()=>setSection(s)}>{s}</button>)}</div>
      {section==='AI Usage'&&<>{performance}<div className="insight-grid">{distributions}<div className="insight-span-6"><Distribution title="Provider distribution" rows={data.dimensions.provider} currency={currency} rate={f.usd_to_vnd_rate} onSelect={row=>setProvider(row.label)}/></div>
        <section className="admin-card insight-span-6"><div className="admin-card-head"><h3>Latency &amp; token confidence</h3></div><dl className="insight-definition-list">
          {(['p50_latency_ms','p95_latency_ms','p99_latency_ms','ttft_ms'] as const).map(k=><div key={k}><dt>{k.replace(/_/g,' ').toUpperCase()}</dt><dd>{number(u[k])}{u[k]!=null?' ms':''}</dd></div>)}
          <div><dt>Provider token observations</dt><dd>{u.requests-u.estimated_usage_requests} / {u.requests}</dd></div><div><dt>Estimated token observations</dt><dd>{u.estimated_usage_requests}</dd></div><div><dt>Unverified token semantics</dt><dd>{u.unverified_token_semantics_requests}</dd></div><div><dt>Returned-model identity differences</dt><dd>{u.model_identity_mismatches}</dd></div>
        </dl><p className="admin-hint">Subset counters are never added to total tokens. Legacy provider semantics remain unverified; current REFERENCE pricing is not applied to an unverified model version. Unknown timing is N/A.</p></section>
        <div className="insight-span-12">{tokenTrend}</div></div></>}
      {section==='User Growth'&&<><section className="insight-grid insight-kpis">{kpi('New users',number(data.users.new_users),'Selected period')}{kpi('Returning users',number(data.engagement.returning_users),'Active research users registered before period')}{kpi('Active users',number(data.users.selected_active),'Unique registered accounts in period')}{kpi('Lifetime active',number(data.users.lifetime_active),'Retained evidence; may be a lower bound')}</section>
        <section className="admin-card"><div className="admin-card-head"><h3>Registration &amp; research activity</h3></div><UserGrowthChart data={data.users.growth} timezone={timezone}/></section>
        <section className="admin-card"><h3>Registration channels · selected period</h3><dl className="insight-definition-list">{Object.entries(data.users.registration_channels).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>{!Object.keys(data.users.registration_channels).length&&<p className="admin-hint">No registrations in this period.</p>}</section></>}
      {section==='Research Activity'&&<><section className="insight-grid insight-kpis">{Object.entries(r).filter(([k])=>k!=='scope'&&k!=='agent_runs').map(([k,v])=>kpi(k.replace(/_/g,' '),typeof v==='number'?number(v):'N/A','Selected period · retained evidence'))}</section>
        <Trend title="Research activity" rows={rows} series={[{key:'questions',label:'Questions'},{key:'conversations',label:'Conversations'},{key:'active_users',label:'Active users'}]}/>
        <section className="admin-card"><h3>Feature adoption · observed research users</h3><p className="admin-hint">Creation events and distinct users as a share of active research users in the period. {r.scope}</p><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>Feature</th><th>Events</th><th>Users</th><th>Adoption</th></tr></thead><tbody>{data.engagement.features.map(feature=><tr key={feature.label}><td>{feature.label.replace(/_/g,' ')}</td><td>{feature.events}</td><td>{feature.users}</td><td>{percent(feature.adoption_pct)}</td></tr>)}</tbody></table></div></section></>}
      {section==='Engagement'&&<><section className="admin-card"><div className="admin-card-head"><h3>Question activity heatmap</h3><p>Weekday / hour · {timezone} · darker cells represent more questions.</p></div>
        <div className="insight-heatmap" aria-label="Question activity by weekday and hour">{['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map((d,i)=><div key={d} className="insight-heat-row"><span>{d}</span>{data.engagement.heatmap.filter(h=>h.weekday===i).map(h=><span key={h.hour} tabIndex={0} className="insight-heat-cell" style={{background:`rgba(59,130,246,${h.questions?0.2+0.8*h.questions/Math.max(1,...data.engagement.heatmap.map(x=>x.questions)):0.05})`}} title={`${d} ${h.hour}:00 · ${h.questions} questions`} aria-label={`${d} ${h.hour}:00, ${h.questions} questions`}/>)}</div>)}</div>
        <div className="insight-heat-hours"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:00</span></div></section>
        <section className="admin-card"><h3>Activation funnel · signup cohort in selected period</h3>{data.engagement.activation_funnel.map(p=><div className="insight-funnel-row" key={p.label}><span>{p.label}</span><div><i style={{width:`${p.value/Math.max(1,data.engagement.activation_funnel[0].value)*100}%`}}/></div><strong>{p.value}</strong></div>)}</section>
        <section className="admin-card"><div className="admin-card-head"><h3>Retention cohorts</h3><p>Exact-day research retention; only fully matured days enter denominators. Incomplete retained history.</p></div><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>Signup week</th><th>Users</th><th>D1</th><th>D7</th><th>D30</th></tr></thead><tbody>
          {data.engagement.cohorts.map(c=><tr key={c.week}><td>{c.week}</td><td>{c.users}</td>{(['d1','d7','d30'] as const).map(d=><td key={d}>{percent(c[`${d}_pct`])}<small>{c[`${d}_eligible`]} eligible</small></td>)}</tr>)}
          {!data.engagement.cohorts.length&&<tr><td colSpan={5}>No signup cohorts in this period.</td></tr>}
        </tbody></table></div></section></>}
      {section==='Cost Analysis'&&<>{summary}
        <section className="admin-card"><div className="admin-card-head"><div><h3>REFERENCE internal cost reference</h3><p>USD / 1 million tokens · {data.cost_reference.version} · operator supplied</p></div><span className="admin-pill">Read only · admin</span></div>
          <div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>Model</th><th>Cached input</th><th>Input</th><th>Output</th><th>Effective from (UTC)</th></tr></thead><tbody>
            {data.cost_reference.rates.map(p=><tr key={p.model+p.effective_from}><td>{p.model}</td><td>{p.cached_rate==null?'N/A':`$${p.cached_rate}`}</td><td>${p.input_rate}</td><td>{Number(p.output_rate)===0?'N/A':`$${p.output_rate}`}</td><td>{p.effective_from.slice(0,19).replace('T',' ')}</td></tr>)}
          </tbody></table></div><p className="admin-hint">{data.cost_reference.formula}. These rates apply from adoption and never overwrite a historical charge or price snapshot.</p>
        </section><Trend title="Estimated API cost trend" integerAxis={false} rows={rows} series={[{key:'cost_display',label:currency==='vnd'?'VND · known cost':'USD · known cost'}]} format={moneyTick}/>{finance}
        <div className="insight-grid">{(['model','operation','user','plan'] as const).map(d=><div className="insight-span-6" key={d}><Distribution title={`Cost by ${d}${d==='plan'?' · current membership':''}`} initialMetric="cost_usd" rows={data.dimensions[d]} currency={currency} rate={f.usd_to_vnd_rate}/></div>)}</div></>}
    </>}
    {mode==='feedback'&&feedback}
    {mode==='records'&&recordData&&<>
      <div className="insight-grid insight-kpis">{Object.entries(recordData.records.latest_lifetime??{}).filter(([k,v])=>typeof v==='number'&&['registered_users','active_users','questions','provider_requests','tokens','unique_papers','cash_collected_vnd','paid_customers'].includes(k)).map(([k,v])=>kpi(k.replace(/_/g,' '),number(v as number),'Lifetime · retained evidence'))}</div>
      <section className="admin-card"><div className="admin-card-head"><h3>User milestones</h3><p>Achievement dates from retained registration history · definitions {recordData.definition_version}</p></div><div className="insight-milestones">{[10,50,100,500,1000,5000,10000].map(n=>{
        const m=recordData.milestones.find(x=>x.threshold===n);return <div className={m?'is-achieved':''} key={n}><CheckCircle2 size={18} aria-hidden="true"/><strong>{number(n)} users</strong><small>{m?new Date(m.achieved_at).toLocaleDateString('en-GB',{timeZone:timezone}):'Not recorded'}</small></div>;
      })}</div></section>
      <section className="admin-card"><h3>Persistent records</h3><dl className="insight-definition-list">{Object.entries(recordData.records).filter(([k])=>k!=='latest_lifetime').map(([k,v])=><div key={k}><dt>{k.replace(/_/g,' ')}</dt><dd>{number(typeof v?.value==='number'?v.value:null)}<small>{v?.observed_at?String(v.observed_at):v?.period_start?String(v.period_start):''}</small></dd></div>)}<div><dt>Uptime / measured cost optimization</dt><dd>N/A</dd></div></dl><p className="admin-hint">Online-user peaks are sampled presence estimates. DAU/WAU/MAU records begin with collection. No uptime or savings baseline has been instrumented.</p></section>
      <section className="admin-card"><div className="admin-card-head"><h3>Daily / monthly snapshots</h3><span className="admin-pill">UTC · persistent</span></div><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>Period</th><th>Type</th><th>Questions</th><th>Requests</th><th>Tokens</th><th>Known est. cost</th><th>Completeness</th></tr></thead><tbody>
        {recordData.snapshots.map(s=><tr key={s.period_kind+s.period_start}><td>{s.period_start}</td><td>{s.period_kind}</td><td>{number(s.metrics.questions)}</td><td>{number(s.metrics.requests)}</td><td>{number(s.metrics.tokens)}</td><td>{displayMoney(s.metrics.known_cost_usd)}</td><td><span className="admin-pill">Retained-source lower bound</span>{(s.period_start===data.period.date_to||(s.period_kind==='month'&&s.period_start===data.period.date_to.slice(0,7)))&&<small>Current period · provisional</small>}</td></tr>)}
        {!recordData.snapshots.length&&<tr><td colSpan={7}>Snapshots are collected by the background worker within 60 seconds.</td></tr>}
      </tbody></table></div><div className="admin-pagination"><span>{recordData.total_snapshots} snapshots</span><div className="admin-row-actions"><button className="btn btn-secondary btn-sm" disabled={!recordOffset} onClick={()=>setRecordOffset(Math.max(0,recordOffset-50))}>Previous</button><button className="btn btn-secondary btn-sm" disabled={recordOffset+50>=recordData.total_snapshots} onClick={()=>setRecordOffset(recordOffset+50)}>Next</button></div></div></section>
    </>}
    {mode==='exports'&&<section className="admin-card insight-export"><FileText size={28} aria-hidden="true"/><h3>Export reports</h3><p>Export the selected period and filters with metric definitions, scopes and completeness. JSON preserves the full structure. CSV uses metric/value rows.</p>
      <div className="admin-row-actions">{(['csv','json'] as const).map(format=><button className="btn btn-primary btn-sm" type="button" key={format} disabled={busy||loading||!!error} onClick={()=>void exportReport(format)}><Download size={14} aria-hidden="true"/>Report {format.toUpperCase()}</button>)}</div>
      <h3>Portfolio evidence archive</h3><p>Persistent UTC daily/monthly snapshots and milestone dates. Includes lower-bound labels; aggregate exports contain no question or answer text.</p><div className="admin-row-actions">{(['csv','json'] as const).map(format=><button className="btn btn-secondary btn-sm" type="button" key={format} disabled={busy} onClick={()=>void exportReport(format,'records')}>Records {format.toUpperCase()}</button>)}</div>
      <p className="admin-hint">Chart PNG export is available on trend cards. Cash and credits retain ledger semantics in every export.</p></section>}
    <details className="admin-card insight-definitions"><summary>Metric definitions &amp; data completeness</summary>
      <p className="admin-hint">Collection started {data.collection_started_at} · Definitions {data.definition_version}. Historic source retention limits apply.</p>
      <ul>{data.limitations.map(l=><li key={l}>{l}</li>)}</ul><dl>{Object.entries(data.definitions).map(([k,v])=><div key={k}><dt>{k.replace(/_/g,' ')}</dt><dd>{v}</dd></div>)}</dl>
    </details>
  </div>;
}
