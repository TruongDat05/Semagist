"""Admin-only metric definitions, Decimal economics and persistent reporting.

No billing writes, no content collection, no network calls. A provider attempt
is distinct from a question; retries remain separate when billed. Historical
costs are preserved as stored estimates without applying today's tariffs.
"""
from collections import defaultdict, OrderedDict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import math
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.telemetry.cost_reference import canonical_model, decimal_cost, token_parts, VERSION
from backend.app.telemetry.usage import KNOWN_COST_SQL

DEFINITION_VERSION = 'admin-v2'
DEFINITIONS = {
    'questions': 'One persisted user-submitted agent run, keyed by run_id; copied branch-history runs are excluded. Internal provider attempts are separate.',
    'provider_requests': 'One usage-ledger attempt; idempotency and billing-attempt unique keys remove duplicates. Billed retries remain.',
    'active_users': 'Distinct registered account IDs with a retained research fact or provider request; rolling 24h/7d/30d for live DAU/WAU/MAU.',
    'online_users': 'Active registered accounts with an unexpired session and last_active_at within 15 minutes; a presence estimate.',
    'tokens': 'Input + output. Cached input is a subset of input; reasoning is a subset of output.',
    'api_cost': 'Decimal tariff estimate from a stored historical snapshot, or an effective REFERENCE reference and provider-reported billable tokens. Missing prices remain unknown.',
    'credits': 'Negative debit credit_transactions only; reservations, releases and grants are excluded. 1 Credit = 1,000,000 microunits.',
    'nominal_service_charges': 'Settled credit_holds.service_charge_usd; not cash or recognized revenue.',
    'cash_collected': 'credit_transactions.revenue_vnd at transaction date. Payment orders are reconciliation evidence, never added a second time.',
    'effective_markup': 'Matched settled nominal service charges / matched known internal costs. Also shown excluding zero-charge exemptions. Ratio, not a margin percentage.',
    'nominal_inference_spread': 'Matched nominal charges minus internal tariff cost. Includes promotional spending; not recognized profit.',
    'paid_credits': 'Debit lot with revenue_vnd > 0. Zero-cash lots are promotional/noncash; unlinked lots are unknown.',
    'unique_papers': 'Distinct retained research paper identities. Canonical arXiv IDs where known; other key formats may overlap.',
    'retention': 'Exact-day research activity among registered users whose signup cohort has matured to D1/D7/D30. Retained history only.',
    'feedback': 'Latest vote per owner/run among answer-linked feedback, grouped by its last updated date in the selected timezone. Like/dislike first, then rating >=4 or <=2. Account reviews excluded; cleared votes are absent. This is a current-vote calendar, not an immutable vote-event history.',
    'snapshots': 'UTC daily/monthly retained-source aggregates; pre-collection history is a lower bound. Presence peaks are sampled, not exact concurrency.',
}
LIMITATIONS = [
    'History before admin collection may be incomplete because papers, runs or accounts were already deleted.',
    'Generic historical provider IDs (default/configured/gateway) are not proof of REFERENCE origin. Stored costs remain separate historical estimates.',
    'Undated retained conversations are counted only in lifetime totals; no creation date is fabricated.',
    'No provider invoice reconciliation, uptime monitor, TTFT, full page-view events or revenue-recognition schedule exists: these metrics are N/A.',
    'Research activity is observed activity, not every authenticated page view. Unique paper key formats may overlap.',
    'Current plan breakdown is a current membership attribution, not historical plan-at-request evidence.',
]
_cache = OrderedDict()
_cache_lock = threading.Lock()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def money(value):
    return float(value) if value is not None else None


def ratio(a, b, scale=1):
    return round(float(a/b)*scale, 4) if b else None


def period_bounds(range_name='30d', date_from=None, date_to=None, tz='UTC', conn=None):
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError('Unknown IANA timezone') from exc
    today = datetime.now(zone).date()
    if range_name == 'custom':
        if not date_from or not date_to:
            raise ValueError('Custom range requires both dates')
        start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
        if (end-start).days > 366:
            raise ValueError('Custom range cannot exceed 366 days')
    elif range_name == 'all':
        db = conn or get_connection()
        first = db.execute('''SELECT MIN(d) FROM (SELECT MIN(created_at) d FROM usage_ledger
            UNION ALL SELECT MIN(created_at) FROM admin_metric_facts)''').fetchone()[0]
        start, end = datetime.fromisoformat(first).astimezone(zone).date() if first else today, today
    elif range_name in ('today', '7d', '30d', '90d'):
        start, end = today-timedelta(days={'today':1,'7d':7,'30d':30,'90d':90}[range_name]-1), today
    else:
        raise ValueError('Unsupported date range')
    if start > end or end > today:
        raise ValueError('Dates must be ordered and cannot be in the future')
    begin = datetime.combine(start, datetime.min.time(), zone).astimezone(timezone.utc)
    finish = datetime.combine(end+timedelta(days=1), datetime.min.time(), zone).astimezone(timezone.utc)
    return zone, start, end, begin.isoformat(), finish.isoformat()


def model_catalog(conn):
    settings = get_settings()
    active = {canonical_model(v) for v in (settings.models.generator, settings.models.vision,
              settings.retrieval.embedding_model, settings.retrieval.reranker_model) if v}
    models = {canonical_model(r[0]) for r in conn.execute("SELECT DISTINCT COALESCE(NULLIF(admin_returned_model,''),model) FROM usage_ledger")} | active
    return {'active': sorted(active), 'archived': sorted(models-active),
            'providers': [r[0] for r in conn.execute('SELECT DISTINCT COALESCE(admin_provider_identity,provider) FROM usage_ledger ORDER BY 1')],
            'operations': [r[0] for r in conn.execute('SELECT DISTINCT operation FROM usage_ledger ORDER BY operation')],
            'roles': {'generator': settings.models.generator, 'vision': settings.models.vision,
                      'embedding': settings.retrieval.embedding_model, 'reranker': settings.retrieval.reranker_model}}


def row_cost(row, rates):
    """Never reinterpret a historical generic provider as current REFERENCE."""
    provider = row['admin_provider_identity'] or row['provider']
    model = canonical_model(row['model'])
    # Uncertain settlement is never a known cost. Effective REFERENCE references below
    # are separate from frozen credit tariffs; earlier attempts retain snapshots.
    if row['hold_status'] in ('uncertain','dispatched','reserved'):
        return None, 'uncertain'
    stored = row['known_cost']
    if row['admin_returned_model'] and canonical_model(row['admin_returned_model']) != model:
        # Preserve billing evidence, but never apply a requested-model tariff to another version.
        return (Decimal(str(stored)), 'stored_unverified') if stored is not None else (None, 'unknown')
    if provider == 'reference' and not row['usage_is_estimated']:
        for rate in rates.get(model, []):
            if rate['effective_from'] <= row['created_at'] and (not rate['effective_to'] or row['created_at'] < rate['effective_to']):
                return decimal_cost(row['input_tokens'], row['output_tokens'], row['cached_tokens'],
                                    rate['input_rate'], rate['cached_rate'], rate['output_rate']), 'reference_reference'
    if row['pricing_snapshot_id'] and stored is not None:
        return Decimal(str(stored)), 'reference_snapshot' if provider == 'reference' else 'historical_snapshot'
    if stored is not None:
        return Decimal(str(stored)), 'stored_unverified'
    return None, 'unknown'


def _bucket():
    return {'requests':0,'tokens':0,'cost':Decimal(0),'known_cost_requests':0,'unknown_cost_requests':0,
            'failed':0, 'parts':defaultdict(int)}


def _public_bucket(b):
    return {**{k:v for k,v in b.items() if k not in ('cost','parts','active','latencies')},
            'cost_usd':money(b['cost']) if b['known_cost_requests'] else (0.0 if not b['requests'] else None),
            'cost_usd_exact':str(b['cost']) if b['known_cost_requests'] else ('0' if not b['requests'] else None),
            'token_parts':dict(b['parts'])}


def _feedback(conn, begin, finish, zone, owner=''):
    # Deduplicate before date filtering, so edits are a current-vote view, not fake new votes.
    where = 'AND f.owner_id=?' if owner else ''
    rows = conn.execute(f'''SELECT f.*, COALESCE(r.serving_model,x.model,'unknown') model FROM user_feedback f
        LEFT JOIN runs r ON r.run_id=f.run_id
        LEFT JOIN admin_metric_facts x ON x.kind='question' AND x.fact_id=f.run_id
        WHERE f.run_id IS NOT NULL {where} AND NOT EXISTS (
          SELECT 1 FROM user_feedback n WHERE n.run_id=f.run_id AND n.owner_id=f.owner_id
          AND (COALESCE(n.updated_at,n.created_at)>COALESCE(f.updated_at,f.created_at)
           OR (COALESCE(n.updated_at,n.created_at)=COALESCE(f.updated_at,f.created_at) AND n.id>f.id)))''',
        [owner] if owner else []).fetchall()
    start_ts, end_ts = datetime.fromisoformat(begin).timestamp(), datetime.fromisoformat(finish).timestamp()
    likes=dislikes=0
    voters, answered = set(), set()
    daily = {}
    cursor=datetime.fromisoformat(begin).astimezone(zone).date()
    end_date=datetime.fromisoformat(finish).astimezone(zone).date()
    while cursor<end_date:
        daily[cursor.isoformat()]={'likes':0,'dislikes':0}
        cursor+=timedelta(days=1)
    models=defaultdict(lambda:{'likes':0,'dislikes':0})
    for r in rows:
        vote_at=r['updated_at'] if r['updated_at'] is not None else r['created_at']
        if not start_ts <= vote_at < end_ts:
            continue
        vote = r['vote'] or ('like' if r['rating'] >= 4 else 'dislike' if r['rating'] <= 2 else None)
        if vote not in ('like','dislike'):
            continue
        key = 'likes' if vote == 'like' else 'dislikes'
        likes += vote == 'like'; dislikes += vote == 'dislike'
        voters.add(r['owner_id']); answered.add(r['run_id'])
        d = datetime.fromtimestamp(vote_at,zone).date().isoformat()
        daily[d][key]+=1; models[canonical_model(r['model'])][key]+=1
    eligible = conn.execute("SELECT COUNT(*) FROM admin_metric_facts WHERE kind='question' AND status='completed' AND created_at>=? AND created_at<?" + (' AND owner_id=?' if owner else ''),
                            [begin,finish]+([owner] if owner else [])).fetchone()[0]
    covered = conn.execute("""SELECT COUNT(*) FROM admin_metric_facts x WHERE kind='question' AND status='completed'
        AND created_at>=? AND created_at<? AND EXISTS(SELECT 1 FROM user_feedback f WHERE f.run_id=x.fact_id AND f.owner_id=x.owner_id)""" + (' AND x.owner_id=?' if owner else ''),
        [begin,finish]+([owner] if owner else [])).fetchone()[0]
    return {'likes':likes,'dislikes':dislikes,'unique_voters':len(voters),'approval_pct':ratio(likes,likes+dislikes,100) if likes+dislikes else 0,
            'coverage_pct':ratio(covered,eligible,100) if eligible else 0,'eligible_answers':eligible,'covered_answers':covered,
            'daily':[{'date':d,**v} for d,v in sorted(daily.items())],
            'by_model':[{'label':m,**v,'approval_pct':ratio(v['likes'],v['likes']+v['dislikes'],100)} for m,v in models.items()]}


def build_report(*args, **kwargs):
    """Read all cards from one WAL snapshot, including concurrent settlements."""
    conn = get_connection()
    owns_transaction = not conn.in_transaction
    if owns_transaction:
        conn.execute('BEGIN')
    try:
        result = _build_report(*args, **kwargs)
        if owns_transaction:
            conn.commit()
        return result
    except Exception:
        if owns_transaction:
            conn.rollback()
        raise


def _build_report(range_name='30d', date_from=None, date_to=None, tz='UTC', model='all', provider='all', operation='all', owner_id='', refresh=False):
    conn = get_connection()
    cache_key = (get_settings().db_path,range_name,date_from,date_to,tz,model,provider,operation,owner_id)
    with _cache_lock:
        cached = _cache.get(cache_key)
        if not refresh and cached and time.monotonic()-cached[0] < 10:
            return cached[1]
    zone,start,end,begin,finish = period_bounds(range_name,date_from,date_to,tz,conn)
    account_rows = conn.execute('''SELECT a.account_id,a.email,a.full_name,COALESCE(a.username,'') username,a.verified,a.created_at,COALESCE(g.last_active_at,0) last_active_at,
        COALESCE(g.registration_method,'email') method,COALESCE(g.is_active,1) is_active
        FROM accounts a LEFT JOIN account_governance g ON g.account_id=a.account_id''').fetchall()
    account_ids = {r['account_id'] for r in account_rows} | {r[0] for r in conn.execute("SELECT owner_id FROM admin_metric_facts WHERE kind='registration'")}
    catalog = model_catalog(conn)
    rates = defaultdict(list)
    for r in conn.execute('SELECT * FROM admin_cost_rates ORDER BY effective_from DESC'):
        rates[r['model']].append(r)
    clauses,params = ['u.created_at>=?','u.created_at<?'],[begin,finish]
    if model != 'all':
        from backend.app.telemetry.cost_reference import ALIASES
        names = [a for a,c in ALIASES.items() if c == canonical_model(model)] or [model.lower()]
        clauses.append("LOWER(COALESCE(NULLIF(u.admin_returned_model,''),u.model)) IN ("+','.join('?' for _ in names)+')');params+=names
    if provider != 'all':
        clauses.append('COALESCE(u.admin_provider_identity,u.provider)=?');params.append(provider)
    if operation != 'all':
        clauses.append('u.operation=?');params.append(operation)
    if owner_id:
        clauses.append('u.owner_id=?');params.append(owner_id)
    where = ' AND '.join(clauses)
    total = _bucket()
    dimensions = {k:defaultdict(_bucket) for k in ('model','provider','operation','user','plan')}
    days = {}
    cur = start
    while cur <= end:
        days[cur.isoformat()] = {**_bucket(),'questions':0,'conversations':0,'new_users':0,'active':set(),'latencies':[]}
        cur+=timedelta(days=1)
    parts = defaultdict(int);latencies=[];cost_types=defaultdict(Decimal);cost_type_counts=defaultdict(int)
    selected_activity=defaultdict(lambda:{'questions':0,'notes':0,'highlights':0,'last_activity_at':0})
    matched_cost=Decimal(0);matched_charges=Decimal(0);charged_cost=Decimal(0);charged_charges=Decimal(0)
    # Plan attribution explicitly current; never claim historical plan identity.
    plan_rows = conn.execute('SELECT owner_id,plan AS plan_id FROM account_plans').fetchall() if conn.execute("SELECT 1 FROM sqlite_master WHERE name='account_plans'").fetchone() else []
    plans = {r['owner_id']:r['plan_id'] for r in plan_rows}
    sql = f'''SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status,h.service_charge_usd nominal_charge,
              h.pricing_multiplier hold_multiplier,h.uncollected_microrc
              FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id WHERE {where}'''
    estimated_tokens=0;identity_mismatches=0;unverified_semantics=0;uncertain_exposure=Decimal(0);uncertain_count=0
    for r in conn.execute(sql,params):
        p = r['admin_provider_identity'] or r['provider'] or 'unknown'
        m = canonical_model(r['admin_returned_model'] or r['model'])
        cost,source = row_cost(r,rates)
        if source=='uncertain':
            uncertain_count+=1
            uncertain_exposure+=Decimal(str(r['known_cost'] or 0))
        selected_activity[r['owner_id']]['last_activity_at']=max(selected_activity[r['owner_id']]['last_activity_at'],datetime.fromisoformat(r['created_at']).timestamp())
        day = datetime.fromisoformat(r['created_at']).astimezone(zone).date().isoformat()
        token_mix = token_parts(r['input_tokens'],r['output_tokens'],r['cached_tokens'],r['reasoning_tokens'])
        n_tokens=sum(token_mix.values())
        failed = r['status'] not in ('success','success_estimated')
        targets = [total,days[day], dimensions['model'][(p,m)],dimensions['provider'][p],
                   dimensions['operation'][r['operation']], dimensions['user'][r['owner_id']], dimensions['plan'][plans.get(r['owner_id'],'unknown')]]
        for bucket in targets:
            bucket['requests']+=1;bucket['tokens']+=n_tokens;bucket['failed']+=int(failed)
            for k,v in token_mix.items(): bucket['parts'][k]+=v
            if cost is not None:
                bucket['cost']+=cost;bucket['known_cost_requests']+=1
            else: bucket['unknown_cost_requests']+=1
        for k,v in token_mix.items(): parts[k]+=v
        if r['owner_id'] in account_ids: days[day]['active'].add(r['owner_id'])
        cost_type_counts[source]+=1
        if cost is not None: cost_types[source]+=cost
        estimated_tokens += bool(r['usage_is_estimated'])
        unverified_semantics += p != 'reference'
        identity_mismatches += bool(r['admin_returned_model'] and canonical_model(r['admin_returned_model']) != canonical_model(r['model']))
        if r['latency_ms'] and r['latency_ms'] > 0:
            latencies.append(float(r['latency_ms']));days[day]['latencies'].append(float(r['latency_ms']))
        if r['billing_attempt_id']:
            if cost is not None and r['hold_status']=='settled' and r['nominal_charge'] is not None:
                charge = Decimal(str(r['nominal_charge']))
                matched_cost+=cost;matched_charges+=charge
                if charge > 0: charged_cost+=cost;charged_charges+=charge
    # Research facts do not inherit provider/model/operation filters: scope is explicit in response.
    fact_where = 'created_at>=? AND created_at<?'+(' AND owner_id=?' if owner_id else '')
    fact_params = [begin,finish]+([owner_id] if owner_id else [])
    activity=defaultdict(int);feature_users=defaultdict(set);unique_papers=set();research_owners=set();heat=defaultdict(int)
    for r in conn.execute('SELECT * FROM admin_metric_facts WHERE '+fact_where,fact_params):
        if r['kind']=='conversation_undated':continue
        day = datetime.fromisoformat(r['created_at']).astimezone(zone).date().isoformat()
        if r['kind']=='registration':
            days[day]['new_users']+=1;continue
        activity[r['kind']]+=1
        owner_activity=selected_activity[r['owner_id']]
        owner_activity['last_activity_at']=max(owner_activity['last_activity_at'],datetime.fromisoformat(r['created_at']).timestamp())
        if r['kind'] in ('question','note','highlight'):
            owner_activity[{'question':'questions','note':'notes','highlight':'highlights'}[r['kind']]]+=1
        if r['owner_id'] in account_ids:feature_users[r['kind']].add(r['owner_id'])
        if r['paper_key']: unique_papers.add(r['paper_key'])
        if r['owner_id'] in account_ids:
            research_owners.add(r['owner_id']);days[day]['active'].add(r['owner_id'])
        if r['kind']=='question':
            days[day]['questions']+=1
            dt=datetime.fromisoformat(r['created_at']).astimezone(zone)
            heat[(dt.weekday(),dt.hour)]+=1
        if r['kind']=='conversation':days[day]['conversations']+=1
    # Global financial window is reused across all cards and exports; usage filters cannot
    # assign a cash payment to a model. Match charges to usage only for markup comparisons.
    start_ts,end_ts = datetime.fromisoformat(begin).timestamp(),datetime.fromisoformat(finish).timestamp()
    owner_clause = ' AND t.owner_id=?' if owner_id else ''
    tx_params = [start_ts,end_ts]+([owner_id] if owner_id else [])
    debits=paid=promo=unknown=0;cash=0;gross_cash=0;refunds=0;paying=set()
    for r in conn.execute('''SELECT t.*,l.revenue_vnd lot_revenue FROM credit_transactions t
        LEFT JOIN credit_lots l ON l.lot_id=t.lot_id WHERE t.created_at>=? AND t.created_at<?'''+owner_clause,tx_params):
        receipt=int(r['revenue_vnd'] or 0) if r['kind'] in ('grant','adjustment','refund','revocation') else 0
        cash+=receipt;gross_cash+=max(0,receipt);refunds+=max(0,-receipt)
        if r['revenue_vnd']>0 and r['kind'] in ('grant','adjustment'):paying.add(r['owner_id'])
        if r['kind']=='debit' and r['amount_microrc']<0:
            amount=-r['amount_microrc'];debits+=amount
            if r['lot_revenue'] is None:unknown+=amount
            elif r['lot_revenue']>0:paid+=amount
            else:promo+=amount
    holds = conn.execute('''SELECT COALESCE(SUM(service_charge_usd),0) charges, COALESCE(SUM(uncollected_microrc),0) uncollected,
        COALESCE(SUM(charged_microrc),0) charged_microrc, COUNT(*) settled, SUM(CASE WHEN service_charge_usd=0 THEN 1 ELSE 0 END) exemptions
        FROM credit_holds WHERE status='settled' AND settled_at>=? AND settled_at<?'''+(' AND owner_id=?' if owner_id else ''),tx_params).fetchone()
    nominal_charges=sum((Decimal(str(r[0])) for r in conn.execute("SELECT service_charge_usd FROM credit_holds WHERE status='settled' AND settled_at>=? AND settled_at<?"+(' AND owner_id=?' if owner_id else ''),tx_params) if r[0] is not None),Decimal(0))
    reconciliation_gap = nominal_charges*1000 - Decimal(holds['charged_microrc']+holds['uncollected'])/Decimal(1_000_000)
    configured = json.loads(conn.execute('SELECT value_json FROM credit_settings WHERE id=1').fetchone()[0])['pricing_multiplier']
    rate = conn.execute('SELECT usd_to_vnd_rate FROM billing_settings WHERE id=1').fetchone()[0]
    # Matched cohort excludes unmatched/unknown costs; total partial cost is never a full margin denominator.
    effective = ratio(matched_charges,matched_cost)
    finance = {'estimated_api_cost_usd':money(total['cost']) if total['known_cost_requests'] or total['requests']==0 else None,
        'estimated_reference_cost_usd':money(cost_types['reference_reference']+cost_types['reference_snapshot']) if cost_type_counts['reference_reference']+cost_type_counts['reference_snapshot'] else None,
        'historical_snapshot_cost_usd':money(cost_types['historical_snapshot']),
        'stored_unverified_cost_usd':money(cost_types['stored_unverified']),
        'provider_confirmed_cost_usd':None,'invoiced_cost_usd':None,'recognized_revenue_usd':None,'contribution_profit_usd':None,
        'known_cost_requests':total['known_cost_requests'],'unknown_cost_requests':total['unknown_cost_requests'],
        'nominal_service_charges_usd':money(nominal_charges),'cash_collected_vnd':cash,'gross_cash_collected_vnd':gross_cash,'cash_refunded_vnd':refunds,'paid_customers':len(paying),
        'credits_consumed':debits/1_000_000,'paid_credits_consumed':paid/1_000_000,
        'promotional_credits_consumed':promo/1_000_000,'unknown_source_credits':unknown/1_000_000,'uncertain_attempts':uncertain_count,'uncertain_cost_exposure_usd':money(uncertain_exposure),
        'configured_markup':configured,'effective_markup':effective,'effective_markup_charged_only':ratio(charged_charges,charged_cost),
        'matched_api_cost_usd':money(matched_cost),'matched_nominal_charges_usd':money(matched_charges),
        'nominal_inference_spread_usd':money(matched_charges-matched_cost) if matched_cost else None,
        'settled_attempts':holds['settled'],'zero_charge_attempts':holds['exemptions'] or 0,
        'nominal_charge_reconciliation_gap_credits':money(reconciliation_gap),
        'uncollected_credits':holds['uncollected']/1_000_000,'usd_to_vnd_rate':rate,
        'scope':'Cash, credits and nominal charges: all operations in period. Markup: matched selected provider attempts.',
        'discrepancies': ([f'Effective {effective}× differs from configured {configured}×. Compare zero-charge exemptions, historical snapshots, token estimates and uncollected credits.'] if effective is not None and abs(effective-configured)>0.01 else [])}
    if abs(reconciliation_gap) > Decimal('0.000001'):
        finance['discrepancies'].append(f'Stored nominal charges minus settled debits and recorded uncollected amounts differ by {reconciliation_gap:+f} Credits. Historical inconsistency; no billing rows were changed.')
    latencies.sort()
    percentile=lambda q:latencies[max(0,math.ceil(q*len(latencies))-1)] if latencies else 0
    usage={**_public_bucket(total),'token_parts':dict(parts),'success_rate_pct':ratio(total['requests']-total['failed'],total['requests'],100) if total['requests'] else 0,
        'avg_latency_ms':sum(latencies)/len(latencies) if latencies else 0,
        'p50_latency_ms':percentile(.5),'p95_latency_ms':percentile(.95),'p99_latency_ms':percentile(.99),'ttft_ms':None,
        'latency_samples':len(latencies),'estimated_usage_requests':estimated_tokens,
        'model_identity_mismatches':identity_mismatches,'unverified_token_semantics_requests':unverified_semantics,
        'cache_efficiency_pct':ratio(parts['cached_input'],parts['uncached_input']+parts['cached_input'],100) if parts['uncached_input']+parts['cached_input'] else 0}
    dim_out={}
    for name,buckets in dimensions.items():
        dim_out[name]=sorted([{'label':k[1] if name=='model' else k,**({'provider':k[0]} if name=='model' else {}),**_public_bucket(v)} for k,v in buckets.items()],
                             key=lambda v:v['tokens'],reverse=True)
    # Rolling active sets only include registered accounts, not anonymous session IDs.
    now=time.time();live={}
    for name,seconds in [('dau',86400),('wau',7*86400),('mau',30*86400)]:
        since=datetime.fromtimestamp(now-seconds,timezone.utc).isoformat()
        active={r[0] for r in conn.execute("SELECT owner_id FROM admin_metric_facts WHERE kind NOT IN ('registration','conversation_undated') AND created_at>=? UNION SELECT owner_id FROM usage_ledger WHERE created_at>=?",(since,since))}
        live[name]=len(active & account_ids)
    live['online_users']=conn.execute('''SELECT COUNT(DISTINCT a.account_id) FROM accounts a JOIN account_governance g ON g.account_id=a.account_id
        WHERE g.is_active=1 AND g.last_active_at>=? AND EXISTS(SELECT 1 FROM account_sessions s WHERE s.account_id=a.account_id AND s.expires_at>?)''',(now-900,now)).fetchone()[0]
    live['observed_at']=iso_now()
    registered = conn.execute("SELECT COUNT(*) FROM admin_metric_facts WHERE kind='registration'").fetchone()[0]
    methods=defaultdict(int)
    for r in account_rows:
        if start_ts<=r['created_at']<end_ts: methods[r['method']]+=1
    growth=[];baseline=conn.execute("SELECT COUNT(*) FROM admin_metric_facts WHERE kind='registration' AND created_at<?",(begin,)).fetchone()[0]
    series=[]
    for d,b in days.items():
        baseline+=b['new_users']
        growth.append({'date':d,'new_users':b['new_users'],'cumulative_users':baseline,'active_users':len(b['active'])})
        day_lats=sorted(b['latencies'])
        series.append({'avg_latency_ms':sum(day_lats)/len(day_lats) if day_lats else None,
                       'p95_latency_ms':day_lats[max(0,math.ceil(.95*len(day_lats))-1)] if day_lats else None,
                       'date':d,**_public_bucket(b),'questions':b['questions'],'conversations':b['conversations'],'active_users':len(b['active'])})
        series[-1].pop('active',None)
    cohorts=_cohorts(conn,zone,start,end)
    selected_registered={r['owner_id'] for r in conn.execute("SELECT owner_id FROM admin_metric_facts WHERE kind='registration' AND "+fact_where,fact_params)}
    activated = {r[0] for r in conn.execute("SELECT DISTINCT owner_id FROM admin_metric_facts WHERE kind='question'")}
    lifetime_active={r[0] for r in conn.execute("SELECT owner_id FROM admin_metric_facts WHERE kind NOT IN ('registration','conversation_undated') UNION SELECT owner_id FROM usage_ledger")}
    usage_accounts={row['label']:row for row in dim_out['user']}
    accounts=[]
    for account in account_rows:
        uid=account['account_id']
        if owner_id and uid!=owner_id:
            continue
        account_usage=usage_accounts.get(uid,{})
        counts=selected_activity[uid]
        accounts.append({'account_id':uid,'name':account['full_name'] or account['username'] or account['email'],
                         'email':account['email'],'verified':bool(account['verified']),'is_active':bool(account['is_active']),
                         'last_active_at':max(float(account['last_active_at'] or 0),counts['last_activity_at']),
                         'questions':counts['questions'],'notes':counts['notes'],'highlights':counts['highlights'],
                         'requests':account_usage.get('requests',0),'tokens':account_usage.get('tokens',0),
                         'cost_usd':account_usage.get('cost_usd',0),'unknown_cost_requests':account_usage.get('unknown_cost_requests',0)})
    accounts.sort(key=lambda account:(account['requests'],account['questions'],account['last_active_at']),reverse=True)
    collection=conn.execute("SELECT value FROM admin_reporting_meta WHERE key='collection_started_at'").fetchone()[0]
    report={'definition_version':DEFINITION_VERSION,'definitions':DEFINITIONS,'limitations':LIMITATIONS,'collection_started_at':collection,
        'generated_at':iso_now(),'cache_seconds':10,'period':{'range':range_name,'date_from':start.isoformat(),'date_to':end.isoformat(),'timezone':tz,'utc_from':begin,'utc_to_exclusive':finish},
        'cost_reference':{'version':VERSION,'rates':[dict(r) for rows in rates.values() for r in rows],
            'formula':'((input - cached) * input_rate + cached * cached_rate + output * output_rate) / 1000000',
            'semantics_source':'https://github.com/reference-corp/ai-marketplace/blob/main/Responses%20API.md'},
        'filters':{'model':model,'provider':provider,'operation':operation,'owner_id':owner_id},'catalog':catalog,
        'users':{'lifetime_registered':registered,'retained_accounts':len(account_rows),'verified_users':sum(bool(r['verified']) for r in account_rows),
                 'new_users':sum(b['new_users'] for b in days.values()),'lifetime_active':len(lifetime_active & account_ids),
                 'selected_active':len(set().union(*(b['active'] for b in days.values()))),'registration_channels':dict(methods),'growth':growth},
        'accounts':accounts,'live':live,'usage':usage,'finance':finance,'dimensions':dim_out,'series':series,
        'research':{'questions':activity['question'],'agent_runs':activity['question'],'conversations':activity['conversation']+(conn.execute("SELECT COUNT(*) FROM admin_metric_facts WHERE kind='conversation_undated'"+(' AND owner_id=?' if owner_id else ''),[owner_id] if owner_id else []).fetchone()[0] if range_name=='all' else 0),
                    'undated_conversations':conn.execute("SELECT COUNT(*) FROM admin_metric_facts WHERE kind='conversation_undated'"+(' AND owner_id=?' if owner_id else ''),[owner_id] if owner_id else []).fetchone()[0],
                    'unique_papers':len(unique_papers),'paper_views':None,'highlights':activity['highlight'],'notes':activity['note'],
                    'notebooks':activity['notebook'],'scope':'Selected dates and account; independent of provider/model/operation filters. Undated retained conversations are included only in All Time totals.'},
        'engagement':{'features':[{'label':kind,'events':activity[kind],'users':len(feature_users[kind]),'adoption_pct':ratio(len(feature_users[kind]),len(research_owners),100)} for kind in ('question','highlight','note','notebook','paper_access')],
            'cohorts':cohorts,'returning_users':len(research_owners-selected_registered),
            'activation_funnel':[{'label':'Registered in period','value':len(selected_registered)},
                                 {'label':'Submitted first question','value':len(selected_registered & activated)}],
            'heatmap':[{'weekday':d,'hour':h,'questions':heat[(d,h)]} for d in range(7) for h in range(24)]},
        'feedback':_feedback(conn,begin,finish,zone,owner_id)}
    with _cache_lock:
        _cache[cache_key]=(time.monotonic(),report)
        while len(_cache)>16:_cache.popitem(last=False)
    return report


def _cohorts(conn,zone,start,end):
    registration={r['owner_id']:datetime.fromisoformat(r['created_at']).astimezone(zone).date() for r in conn.execute("SELECT owner_id,created_at FROM admin_metric_facts WHERE kind='registration'") if start<=datetime.fromisoformat(r['created_at']).astimezone(zone).date()<=end}
    active=defaultdict(set)
    for r in conn.execute("SELECT owner_id,created_at FROM admin_metric_facts WHERE kind NOT IN ('registration','conversation_undated') UNION SELECT owner_id,created_at FROM usage_ledger"):
        if r['owner_id'] in registration:active[r['owner_id']].add(datetime.fromisoformat(r['created_at']).astimezone(zone).date())
    groups=defaultdict(list);today=datetime.now(zone).date()
    for uid,joined in registration.items():
        if start<=joined<=end:groups[(joined-timedelta(days=joined.weekday())).isoformat()].append((uid,joined))
    result=[]
    for week,users in sorted(groups.items()):
        row={'week':week,'users':len(users)}
        for d in (1,7,30):
            eligible=[(u,j) for u,j in users if j+timedelta(days=d)<today]
            retained=sum(j+timedelta(days=d) in active[u] for u,j in eligible)
            row['d'+str(d)+'_pct']=ratio(retained,len(eligible),100)
            row['d'+str(d)+'_eligible']=len(eligible)
        result.append(row)
    return result


def capture_snapshots():
    """Off streaming path; periodic UTC snapshots plus durable achievement dates."""
    report=build_report('all',refresh=True)
    observed=iso_now();complete={'history':'retained_source_lower_bound','collection_started_at':report['collection_started_at'],
                              'unavailable':['uptime','ttft','invoices','recognized_revenue','paper_views']}
    conn=get_connection()
    daily_finance=defaultdict(lambda:{'cash_collected_vnd':0,'credits_consumed':0})
    for t in conn.execute('SELECT created_at,kind,revenue_vnd,amount_microrc FROM credit_transactions'):
        d=datetime.fromtimestamp(t['created_at'],timezone.utc).date().isoformat()
        if t['kind'] in ('grant','adjustment','refund','revocation'):daily_finance[d]['cash_collected_vnd']+=int(t['revenue_vnd'] or 0)
        if t['kind']=='debit':daily_finance[d]['credits_consumed']+=max(0,-t['amount_microrc'])/1_000_000
    # Keep rolling activity peaks even when source facts are later removed.
    with transaction() as db:
        for key in ('dau','wau','mau','online_users'):
            name='peak_'+key
            old=db.execute('SELECT value FROM admin_reporting_meta WHERE key=?',(name,)).fetchone()
            prior=json.loads(old[0]) if old else {'value':-1}
            if report['live'][key]>prior['value']:
                db.execute('INSERT OR REPLACE INTO admin_reporting_meta VALUES(?,?)',(name,json.dumps({'value':report['live'][key],'observed_at':observed,'sampling':'60-second presence / rolling activity observations'})))
        growth={r['date']:r for r in report['users']['growth']}
        monthly=defaultdict(lambda: {'requests':0,'tokens':0,'questions':0,'conversations':0,'new_users':0,'known_cost_usd':Decimal(0),'failed':0,'cached_input':0,'input_tokens':0,'likes':0,'dislikes':0,'cash_collected_vnd':0,'credits_consumed':0})
        for row in report['series']:
            data={k:row[k] for k in ('requests','tokens','questions','conversations','active_users')}
            data.update({'known_cost_usd':row['cost_usd'],'unknown_cost_requests':row['unknown_cost_requests'],
                         'new_users':growth[row['date']]['new_users'],
                         'failed':row['failed'],'cached_input':row['token_parts'].get('cached_input',0),
                         'input_tokens':row['token_parts'].get('cached_input',0)+row['token_parts'].get('uncached_input',0),
                         'success_rate_pct':ratio(row['requests']-row['failed'],row['requests'],100),
                         'cache_efficiency_pct':ratio(row['token_parts'].get('cached_input',0),row['token_parts'].get('cached_input',0)+row['token_parts'].get('uncached_input',0),100),
                         'likes':next((f['likes'] for f in report['feedback']['daily'] if f['date']==row['date']),0),
                         'dislikes':next((f['dislikes'] for f in report['feedback']['daily'] if f['date']==row['date']),0),
                         'registered_to_date':growth[row['date']]['cumulative_users']})
            data.update(daily_finance[row['date']])
            data['avg_latency_ms']=row['avg_latency_ms'];data['p95_latency_ms']=row['p95_latency_ms']
            data['approval_pct']=ratio(data['likes'],data['likes']+data['dislikes'],100)
            db.execute('''INSERT INTO admin_metric_snapshots VALUES(?,?,?,?,?,?) ON CONFLICT(period_kind,period_start) DO UPDATE
                SET metrics_json=excluded.metrics_json,completeness_json=excluded.completeness_json,observed_at=excluded.observed_at
                WHERE period_start>=date('now','-1 day')''',
                       ('day',row['date'],DEFINITION_VERSION,json.dumps(data),json.dumps(complete),observed))
            bucket=monthly[row['date'][:7]]
            for k in ('requests','tokens','questions','conversations','new_users','failed','cached_input','input_tokens','likes','dislikes','cash_collected_vnd','credits_consumed'):bucket[k]+=data[k]
            bucket['known_cost_usd']+=Decimal(row['cost_usd_exact'] or '0')
            bucket['registered_to_date']=data['registered_to_date']
        for month,data in monthly.items():
            data['known_cost_usd']=money(data['known_cost_usd'])
            data['success_rate_pct']=ratio(data['requests']-data['failed'],data['requests'],100)
            data['cache_efficiency_pct']=ratio(data['cached_input'],data['input_tokens'],100)
            data['approval_pct']=ratio(data['likes'],data['likes']+data['dislikes'],100)
            db.execute('''INSERT INTO admin_metric_snapshots VALUES(?,?,?,?,?,?) ON CONFLICT(period_kind,period_start) DO UPDATE
                SET metrics_json=excluded.metrics_json,completeness_json=excluded.completeness_json,observed_at=excluded.observed_at
                WHERE period_start>=strftime('%Y-%m','now','-1 day')''',
                       ('month',month,DEFINITION_VERSION,json.dumps(data),json.dumps(complete),observed))
        registrations=db.execute("SELECT created_at FROM admin_metric_facts WHERE kind='registration' ORDER BY created_at").fetchall()
        for n in (10,50,100,500,1000,5000,10000):
            if len(registrations)>=n:
                db.execute('INSERT OR IGNORE INTO admin_milestones VALUES(?,?,?,?,?)',('registered_users',n,registrations[n-1][0],DEFINITION_VERSION,'retained_source_lower_bound'))
        db.execute("INSERT OR REPLACE INTO admin_reporting_meta VALUES('latest_lifetime',?)",(json.dumps({
            'registered_users':report['users']['lifetime_registered'],'active_users':report['users']['lifetime_active'],
            **report['research'],'provider_requests':report['usage']['requests'],'tokens':report['usage']['tokens'],
            'success_rate_pct':report['usage']['success_rate_pct'],'cache_efficiency_pct':report['usage']['cache_efficiency_pct'],
            'p95_latency_ms':report['usage']['p95_latency_ms'],'approval_pct':report['feedback']['approval_pct'],
            'cash_collected_vnd':report['finance']['cash_collected_vnd'],'paid_customers':report['finance']['paid_customers'],
            'uptime':None,'measured_cost_optimization_usd':None,'observed_at':observed}),))
    return records(conn)


def records(conn=None,limit=100,offset=0):
    db=conn or get_connection()
    snapshots=db.execute('SELECT * FROM admin_metric_snapshots ORDER BY period_start DESC,period_kind LIMIT ? OFFSET ?',(limit,offset)).fetchall()
    meta={r['key']:json.loads(r['value']) for r in db.execute("SELECT * FROM admin_reporting_meta WHERE key LIKE 'peak_%' OR key='latest_lifetime'")}
    peak_day=db.execute("SELECT period_start,json_extract(metrics_json,'$.questions') value FROM admin_metric_snapshots WHERE period_kind='day' ORDER BY value DESC LIMIT 1").fetchone()
    meta['peak_daily_questions']=dict(peak_day) if peak_day else None
    return {'definitions':DEFINITIONS,'definition_version':DEFINITION_VERSION,'limitations':LIMITATIONS,
            'records':meta,'milestones':[dict(r) for r in db.execute('SELECT * FROM admin_milestones ORDER BY threshold')],
            'snapshots':[{**dict(r),'metrics':json.loads(r['metrics_json']),'completeness':json.loads(r['completeness_json'])} for r in snapshots],
            'total_snapshots':db.execute('SELECT COUNT(*) FROM admin_metric_snapshots').fetchone()[0], 'limit':limit,'offset':offset}


def legacy_finance_projection(conn):
    """Reuse the cost definition for the existing Credits & Billing read API.

    Historical field names remain API-compatible. `provider_billed_cost_usd`
    means stored reported cost here, and is explicitly not invoice evidence.
    Debited credits come from immutable credit_transactions, not usage counters.
    """
    rates = defaultdict(list)
    for rate in conn.execute('SELECT * FROM admin_cost_rates ORDER BY effective_from DESC'):
        rates[rate['model']].append(rate)
    debits = {r['hold_id']: r['debit'] / 1_000_000 for r in conn.execute(
        "SELECT hold_id,-SUM(amount_microrc) debit FROM credit_transactions WHERE kind='debit' AND amount_microrc<0 GROUP BY hold_id")}
    totals = {'actual_api_cost_usd': Decimal(0), 'provider_billed_cost_usd': Decimal(0),
              'estimated_api_cost_usd': Decimal(0), 'estimated_usage_attempts': 0,
              'estimated_cost_attempts': 0, 'unpriced_attempts': 0, 'total_attempts': 0}
    groups = {name: {} for name in ('owner_id', 'model', 'run_id')}
    rows = conn.execute(f'''SELECT u.*, {KNOWN_COST_SQL} known_cost,
        h.status hold_status,h.service_charge_usd nominal_charge
        FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id''')
    for row in rows:
        cost, _ = row_cost(row, rates)
        for bucket, count_key in [(totals, 'total_attempts'), *[
            (groups[column].setdefault(row[column], {
                column:row[column], 'attempts':0, 'actual_api_cost_usd':Decimal(0),
                'provider_billed_cost_usd':Decimal(0), 'estimated_api_cost_usd':Decimal(0),
                'service_charge_usd':Decimal(0), 'credits_debited':0,
                'estimated_usage_attempts':0, 'estimated_cost_attempts':0, 'unpriced_attempts':0}), 'attempts')
            for column in groups]]:
            bucket[count_key] += 1
            bucket['estimated_usage_attempts'] += bool(row['usage_is_estimated'])
            bucket['estimated_cost_attempts'] += bool(row['cost_is_estimated'])
            bucket['unpriced_attempts'] += cost is None
            if cost is not None:
                bucket['actual_api_cost_usd'] += cost
                bucket['estimated_api_cost_usd' if row['cost_is_estimated'] else 'provider_billed_cost_usd'] += cost
            if count_key == 'attempts':
                if row['hold_status'] == 'settled' and row['nominal_charge'] is not None:
                    bucket['service_charge_usd'] += Decimal(str(row['nominal_charge']))
                bucket['credits_debited'] += debits.get(row['billing_attempt_id'],0)
    def public(bucket):
        return {key:float(value) if isinstance(value,Decimal) else value for key,value in bucket.items()}
    for dimension, buckets in groups.items():
        groups[dimension] = sorted([{
            **public(bucket), 'has_estimated_usage':bool(bucket['estimated_usage_attempts']),
            'has_estimated_cost':bool(bucket['estimated_cost_attempts'])} for bucket in buckets.values()],
            key=lambda b:b['actual_api_cost_usd'],reverse=True)[:200]
    return public(totals), groups


def admin_usage_rows(conn, query, params=()):
    """Adapt older admin ledgers to the same costs without rewriting stored rows.

    Callers select u.*, known_cost and hold_status. Public and billing readers
    continue using the original immutable ledger and reservation semantics.
    """
    rates = defaultdict(list)
    for rate in conn.execute('SELECT * FROM admin_cost_rates ORDER BY effective_from DESC'):
        rates[rate['model']].append(rate)
    for raw in conn.execute(query, params):
        row = dict(raw)
        cost, source = row_cost(row, rates)
        row['cost_usd'] = money(cost)
        if cost is None:
            row['cost_vnd'] = None
        elif row['known_cost'] != money(cost):
            exchange = row['usd_to_vnd_rate'] or get_settings().usd_to_vnd_rate
            row['cost_vnd'] = money(cost * Decimal(str(exchange)))
        row['admin_cost_source'] = source
        if source in ('reference_reference', 'reference_snapshot', 'historical_snapshot'):
            row['cost_is_estimated'] = 1
        yield row


def admin_usage_window(owner_id, window, conn):
    """Admin-only day/month costs; quota and billing budget readers stay intact."""
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0,minute=0,second=0,microsecond=0)
    if window=='month':
        start=start.replace(day=1)
        finish=(start+timedelta(days=32)).replace(day=1)
    else:
        finish=start+timedelta(days=1)
    rows = admin_usage_rows(conn, f'''SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status
        FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id
        WHERE u.owner_id=? AND u.created_at>=? AND u.created_at<?''', (owner_id,start.isoformat(),finish.isoformat()))
    result = dict(calls=0,unpriced_requests=0,input_tokens=0,output_tokens=0,cached_tokens=0,reasoning_tokens=0)
    cost = Decimal(0)
    vnd = Decimal(0)
    for row in rows:
        result['calls'] += 1
        result['unpriced_requests'] += row['cost_usd'] is None
        for key in ('input_tokens','output_tokens','cached_tokens','reasoning_tokens'):
            result[key] += int(row[key] or 0)
        if row['cost_usd'] is not None:
            cost += Decimal(str(row['cost_usd']))
            vnd += Decimal(str(row['cost_vnd'] if row['cost_vnd'] is not None else row['cost_usd']*get_settings().usd_to_vnd_rate))
    result.update(total_tokens=result['input_tokens']+result['output_tokens'],cost_usd=money(cost),cost_vnd=money(vnd))
    return result
