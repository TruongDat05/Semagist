import { useRef, useState } from 'react';
import { Download } from 'lucide-react';
import type { MetricBucket } from './insights-api.ts';
import { computeAxisTicks } from './admin-metrics.ts';
import { formatCompactNumber, formatUsd, formatVnd, type CurrencyView } from './AdminCharts.tsx';

const COLORS = ['var(--admin-blue)','var(--admin-green)','var(--admin-amber)','var(--admin-violet)','var(--admin-cyan)','var(--admin-error)','var(--admin-chart-pink)','var(--ink-muted)'];
export const number = (n:number|null|undefined) => (n ?? 0).toLocaleString('en-US',{maximumFractionDigits:3});
export const percent = (n:number|null) => `${(n ?? 0).toFixed(1)}%`;


export function Distribution({title,rows,currency,rate,onSelect,initialMetric='requests'}:{initialMetric?:'requests'|'tokens'|'cost_usd';title:string;rows:MetricBucket[];currency:CurrencyView;rate:number;onSelect?:(row:MetricBucket)=>void}) {
  const [metric,setMetric]=useState<'requests'|'tokens'|'cost_usd'>(initialMetric);
  const total=rows.reduce((sum,r)=>sum+(r[metric]??0),0);
  let offset=0;
  const display=(v:number|null)=>v==null?'N/A':metric==='cost_usd'?(currency==='vnd'?formatVnd(v*rate):formatUsd(v)):formatCompactNumber(v);
  return <section className="admin-card insight-distribution">
    <div className="admin-card-head"><h3>{title}</h3><select aria-label={`${title} distribution measure`} value={metric} onChange={e=>setMetric(e.target.value as typeof metric)}>
      <option value="requests">Requests</option><option value="tokens">Tokens</option><option value="cost_usd">Est. cost</option></select></div>
    <div className="insight-distribution-body">
      <svg viewBox="0 0 160 160" role="img" aria-label={`${title}, ${display(total)} ${metric==='cost_usd'?'estimated cost':metric}`}>
        <circle cx="80" cy="80" r="58" fill="none" stroke="var(--border)" strokeWidth="17" />
        {rows.map((r,i)=>{const share=total>0?(r[metric]??0)/total:0;const previous=offset;offset+=share;
          return <circle key={r.label+(r.provider??'')} cx="80" cy="80" r="58" fill="none" stroke={COLORS[i%COLORS.length]} strokeWidth="17"
            pathLength="100" strokeDasharray={`${share*100} ${100-share*100}`} strokeDashoffset={-previous*100} transform="rotate(-90 80 80)">
            <title>{r.label}: {display(r[metric])} ({(share*100).toFixed(1)}%)</title></circle>;})}
        <text x="80" y="78" textAnchor="middle" fill="var(--ink)" fontSize="19" fontWeight="650">{display(total)}</text>
        <text x="80" y="98" textAnchor="middle" fill="var(--ink-muted)" fontSize="10">{metric==='cost_usd'?'known est. cost':metric}</text>
      </svg>
      <div className="insight-compact-table"><table className="admin-table"><thead><tr><th>Distribution</th><th>Value</th><th>Share</th></tr></thead><tbody>
        {rows.map((r,i)=><tr key={r.label+(r.provider??'')}><td><span className="insight-dot" style={{background:COLORS[i%COLORS.length]}} />
          {onSelect?<button type="button" className="admin-link-btn" onClick={()=>onSelect(r)}>{r.label}</button>:r.label}
          {r.provider&&<small>{r.provider}</small>}</td><td>{display(r[metric])}{metric==='cost_usd'&&currency==='both'&&r.cost_usd!=null&&<small>{formatVnd(r.cost_usd*rate)}</small>}{metric==='cost_usd'&&r.unknown_cost_requests>0&&<small>partial · {r.unknown_cost_requests} unknown</small>}</td>
          <td>{total?`${(((r[metric]??0)/total)*100).toFixed(1)}%`:'0.0%'}</td></tr>)}
        {!rows.length&&<tr><td colSpan={3}>No requests yet. Usage will appear here automatically.</td></tr>}
      </tbody></table></div>
    </div>
    {metric==='cost_usd'&&<p className="admin-hint">Shares use known estimates. {currency==='both'?'USD; VND conversion is available in unit economics. ':''}Unknown costs are excluded.</p>}
  </section>;
}

export async function chartPng(svg:SVGSVGElement) {
  const clone=svg.cloneNode(true) as SVGSVGElement;
  const originals=[svg,...svg.querySelectorAll('*')];
  [clone,...clone.querySelectorAll('*')].forEach((el,i)=>{
    const styles=getComputedStyle(originals[i]);
    for(const key of ['fill','stroke','font-family','font-size','font-weight']) el.setAttribute(key,styles.getPropertyValue(key));
  });
  clone.setAttribute('xmlns','http://www.w3.org/2000/svg');clone.setAttribute('width','1200');clone.setAttribute('height','400');
  const blob=new Blob([new XMLSerializer().serializeToString(clone)],{type:'image/svg+xml'});
  const url=URL.createObjectURL(blob);
  try {
    const img=new Image();img.src=url;await img.decode();
    const canvas=document.createElement('canvas');canvas.width=1200;canvas.height=400;
    const ctx=canvas.getContext('2d');if(!ctx)throw new Error('Canvas unavailable');
    ctx.fillStyle=getComputedStyle(svg.closest('.admin-shell')!).getPropertyValue('--bg-surface');ctx.fillRect(0,0,1200,400);ctx.drawImage(img,0,0,1200,400);
    const png=await new Promise<Blob>((resolve,reject)=>canvas.toBlob(b=>b?resolve(b):reject(new Error('PNG unavailable'))));
    const pngUrl=URL.createObjectURL(png);const a=document.createElement('a');a.href=pngUrl;a.download='semagist-chart.png';a.click();setTimeout(()=>URL.revokeObjectURL(pngUrl),1000);
  } finally {URL.revokeObjectURL(url);}
}

export function Trend({title,rows,series,format=number,stacked=false,integerAxis=true}:{title:string;rows:Array<{date:string;[key:string]:unknown}>;
  series:Array<{key:string;label:string;color?:string}>;format?:(n:number|null)=>string;stacked?:boolean;integerAxis?:boolean}) {
  const ref=useRef<SVGSVGElement>(null);
  const [active,setActive]=useState<number|null>(null);
  const [hidden,setHidden]=useState<string[]>([]);
  const [error,setError]=useState('');
  const hovered=active===null?undefined:rows[active];
  const visible=series.filter(s=>!hidden.includes(s.key));
  const rawMax=Math.max(0,...rows.map(r=>stacked?visible.reduce((n,s)=>n+Number(r[s.key]??0),0):Math.max(...visible.map(s=>Number(r[s.key]??0)),0)));
  const ticks=integerAxis?computeAxisTicks(rawMax,4,true):[0,rawMax/2||.5,rawMax||1];
  const max=ticks[ticks.length-1]||1;
  const x=(i:number)=>44+(i/Math.max(1,rows.length-1))*610;
  const y=(v:number)=>170-v/max*138;
  return <section className="admin-card insight-trend">
    <div className="admin-card-head"><h3>{title}</h3><button className="btn btn-secondary btn-sm" type="button" aria-label={`Export ${title} PNG`}
      onClick={()=>ref.current&&void chartPng(ref.current).catch(()=>setError('Unable to export chart.'))}><Download size={13} aria-hidden="true"/> PNG</button></div>
    <div className="insight-legend" role="group" aria-label={`${title} legend`}>{series.map((s,i)=><button key={s.key} type="button" aria-pressed={!hidden.includes(s.key)}
      onClick={()=>setHidden(hidden.includes(s.key)?hidden.filter(k=>k!==s.key):[...hidden,s.key])}>
      <i style={{background:s.color??COLORS[i%COLORS.length]}}/>{s.label}</button>)}</div>
    <svg ref={ref} viewBox="0 0 680 215" role="img" aria-label={title}>
      <title>{title} · {rows[0]?.date} to {rows[rows.length-1]?.date}</title>
      {ticks.map(tick=><g key={tick}><line x1="44" y1={y(tick)} x2="654" y2={y(tick)} stroke="var(--border)" strokeDasharray="3 4"/><text x="38" y={y(tick)+4} textAnchor="end" fill="var(--ink-muted)" fontSize="10">{format(tick)}</text></g>)}
      {stacked?rows.map((r,i)=>{let base=0;return <g key={r.date}>{visible.map((s,j)=>{const v=Number(r[s.key]??0);const start=base;base+=v;
        return <rect key={s.key} x={x(i)-Math.min(7,250/Math.max(1,rows.length))} y={y(base)} width={Math.min(14,500/Math.max(1,rows.length))} height={(v/max)*138}
          fill={s.color??COLORS[j%COLORS.length]}><title>{r.date} · {s.label}: {format(v)} · from {format(start)}</title></rect>;})}</g>;}):visible.map((s,j)=>{
        let path='';let open=false;
        rows.forEach((r,i)=>{if(r[s.key]==null){open=false;return;}path+=`${open?'L':'M'}${x(i)},${y(Number(r[s.key]))} `;open=true;});
        return <g key={s.key}>{visible.length===1&&path&&rows.every(r=>r[s.key]!=null)&&<path d={`${path} L${x(rows.length-1)},170 L${x(0)},170 Z`} fill={s.color??COLORS[j%COLORS.length]} opacity=".09"/>}
          <path d={path} fill="none" stroke={s.color??COLORS[j%COLORS.length]} strokeWidth="2.3" vectorEffect="non-scaling-stroke"/>
          {rows.length===1&&<circle cx={x(0)} cy={y(Number(rows[0][s.key]??0))} r="3" fill={s.color??COLORS[j%COLORS.length]}/>}</g>;
      })}
      {rows.map((r,i)=><g key={r.date}><rect x={x(i)-Math.max(3,305/Math.max(1,rows.length))} y="28" width={Math.max(6,610/Math.max(1,rows.length))} height="147" fill="transparent"
        tabIndex={0} role="button" aria-label={`${r.date}: ${visible.map(s=>`${s.label} ${format(r[s.key]==null?null:Number(r[s.key]))}`).join(', ')}`}
        onClick={()=>setActive(i)} onFocus={()=>setActive(i)} onBlur={()=>setActive(null)} onMouseEnter={()=>setActive(i)} onMouseLeave={()=>setActive(null)} onKeyDown={e=>{if(e.key==='Escape')setActive(null);if(e.key==='Enter'||e.key===' '){e.preventDefault();setActive(i);}}}>
        <title>{r.date}: {visible.map(s=>`${s.label} ${format(r[s.key]==null?null:Number(r[s.key]))}`).join(', ')}</title></rect>
        {(i===0||i===rows.length-1||i===Math.floor(rows.length/2))&&<text x={x(i)} y="201" textAnchor="middle" fill="var(--ink-muted)" fontSize="10">{r.date.slice(5)}</text>}</g>)}
    </svg>
    <p className="insight-chart-readout" aria-live="polite">{hovered?`${hovered.date} · ${visible.map(s=>`${s.label}: ${format(hovered[s.key]==null?null:Number(hovered[s.key]))}`).join(' · ')}`:'Move across the chart to see the daily breakdown.'}</p>
    {error&&<p role="alert">{error}</p>}
  </section>;
}
