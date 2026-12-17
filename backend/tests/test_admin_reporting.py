"""Financial boundaries and persistent evidence for the admin reporting upgrade."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import csv
import io
import json
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from backend.app import credits
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, init_db, transaction
from backend.app.core.security import require_admin
from backend.app.main import app
from backend.app.telemetry.admin_reporting import build_report, capture_snapshots, period_bounds
from backend.app.telemetry.cost_reference import canonical_model, decimal_cost, token_parts
from backend.app.telemetry.usage import record_usage


def add_account(uid='researcher',days=0):
    with transaction() as db:
        db.execute('''INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at)
            VALUES(?,?,?,'','','','',1,?)''',(uid,uid+'@example.test','unused',time.time()-days*86400))


def report(**kwargs):
    return build_report('all',refresh=True,**kwargs)


def test_exact_decimal_rates_and_token_subsets():
    assert decimal_cost(1_000_000,1_000_000,200_000,'0.28','0.003','1.20') == Decimal('1.4246')
    assert decimal_cost(1,0,0,'0.022',None,'0') == Decimal('0.000000022')
    parts=token_parts(100,40,30,25)
    assert parts=={'uncached_input':70,'cached_input':30,'visible_output':15,'reasoning_output':25}
    assert sum(parts.values())==140
    assert sum(token_parts(-1,3,500,80).values())==3
    assert canonical_model('chat-model')=='chat-model'
    assert canonical_model('other/chat-model')=='other/chat-model'


def test_reference_effective_dates_unknown_identity_and_version_boundaries():
    add_account()
    old=(datetime.now(timezone.utc)-timedelta(days=3)).isoformat()
    for provider,model in [('reference','chat-model'),('gateway','chat-model'),('anthropic','chat-model'),('reference','chat-model-v2')]:
        record_usage('researcher','chat',provider,model,1_000_000,1000)
    with transaction() as db:
        db.execute('UPDATE usage_ledger SET created_at=? WHERE id=1',(old,))
    r=report()
    assert r['usage']['requests']==4
    assert r['finance']['unknown_cost_requests']==4  # no backwards tariff / provider / version guessing
    record_usage('researcher','embedding','reference','embedding-model',1_000_000)
    r=report()
    assert r['finance']['estimated_reference_cost_usd']==.022
    assert r['finance']['unknown_cost_requests']==4
    assert r['finance']['provider_confirmed_cost_usd'] is None
    assert r['finance']['contribution_profit_usd'] is None
    # Endpoint evidence is captured on new telemetry; old generic rows remain untouched.
    record_usage('researcher','chat','default','chat-model',1_000_000,provider_endpoint='https://reference-provider.example.test/v1')
    record_usage('researcher','chat','default','chat-model',1_000_000,provider_endpoint='https://provider.example/v1')
    assert report()['finance']['estimated_reference_cost_usd']==.472
    assert get_connection().execute('SELECT provider FROM usage_ledger WHERE id=6').fetchone()[0]=='default'


def test_historical_snapshots_are_preserved_not_repriced():
    record_usage('researcher','embedding','default','embedding-model',1_000_000,cost_usd=.02)
    with transaction() as db:
        snapshot=db.execute("SELECT snapshot_id FROM model_pricing_snapshots WHERE model='embedding-model'").fetchone()[0]
        db.execute('UPDATE usage_ledger SET pricing_snapshot_id=?,cost_is_estimated=1 WHERE id=1',(snapshot,))
    r=report()
    assert r['finance']['estimated_api_cost_usd']==.02
    assert r['finance']['historical_snapshot_cost_usd']==.02
    assert r['finance']['estimated_reference_cost_usd'] is None
    assert get_connection().execute('SELECT cost_usd FROM usage_ledger').fetchone()[0]==.02
    rate=get_connection().execute('SELECT input_rate FROM admin_cost_rates WHERE model=?',('embedding-model',)).fetchone()[0]
    assert rate=='0.022'


def test_credit_ledger_cash_promotions_billed_retries_and_exemptions():
    add_account()
    credits.grant_credits('researcher',1000,'topup','paid',revenue_vnd=25400)
    credits.grant_credits('researcher',1000,'promo','gift')
    # All billing logic and CEILING behavior remain the existing implementation.
    for attempt,status in [(0,'error'),(1,'success')]:
        hold=credits.reserve_hold('researcher',f'question-attempt-{attempt}','chat-model',10000,1000)
        credits.mark_dispatched(hold['hold_id'])
        record_usage('researcher','chat','default','chat-model',10000,1000,cached_tokens=1000,reasoning_tokens=400,
            billing_attempt_id=hold['hold_id'],idempotency_key=f'attempt-{attempt}',status=status,
            provider_endpoint='https://reference-provider.example.test')
        # Replayed telemetry cannot debit again.
        record_usage('researcher','chat','default','chat-model',10000,1000,cached_tokens=1000,
            billing_attempt_id=hold['hold_id'],idempotency_key=f'attempt-{attempt}',status=status)
    db=get_connection()
    tx=db.execute("SELECT -SUM(amount_microrc) FROM credit_transactions WHERE kind='debit'").fetchone()[0]
    holds=db.execute("SELECT SUM(service_charge_usd),SUM(actual_cost_usd) FROM credit_holds WHERE status='settled'").fetchone()
    before={t:list(map(tuple,db.execute('SELECT * FROM '+t))) for t in ('credit_settings','credit_transactions','credit_holds','credit_lots')}
    r=report()
    assert r['usage']['requests']==2
    assert r['usage']['tokens']==22000
    assert sum(r['usage']['token_parts'].values())==22000
    assert r['finance']['credits_consumed']==tx/1_000_000
    assert r['finance']['paid_credits_consumed']+r['finance']['promotional_credits_consumed']==tx/1_000_000
    assert r['finance']['cash_collected_vnd']==25400
    assert r['finance']['nominal_service_charges_usd']==holds[0]
    assert r['finance']['effective_markup']==pytest.approx(4,abs=1e-4)
    assert r['finance']['estimated_api_cost_usd']==pytest.approx(holds[1])
    assert r['usage']['success_rate_pct']==50
    capture_snapshots()
    for t,rows in before.items():assert list(map(tuple,db.execute('SELECT * FROM '+t)))==rows


def test_facts_milestones_snapshots_survive_deletion_and_reinitialization():
    for n in range(10):add_account('user'+str(n),days=3)
    now=datetime.now(timezone.utc).isoformat()
    with transaction() as db:
        db.execute('''INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,question)
           VALUES('run','user0','paper','request','fp','completed',?,?,?,'question')''',(now,now,now))
    first=capture_snapshots()
    assert first['milestones'][0]['threshold']==10
    assert first['records']['latest_lifetime']['questions']==1
    with transaction() as db:db.execute("DELETE FROM runs WHERE run_id='run'")
    init_db(get_settings().db_path)
    second=capture_snapshots()
    assert second['milestones']==first['milestones']
    assert second['records']['latest_lifetime']['questions']==1
    assert get_connection().execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert not get_connection().execute('PRAGMA foreign_key_check').fetchall()
    assert get_connection().execute('PRAGMA journal_mode').fetchone()[0]=='wal'
    with pytest.raises(sqlite3.IntegrityError):
        get_connection().execute("UPDATE admin_cost_rates SET input_rate='99'")
    get_connection().rollback()


def test_timezone_dst_and_invalid_ranges():
    zone,start,end,begin,finish=period_bounds('custom','2026-11-01','2026-11-01','America/New_York')
    assert datetime.fromisoformat(finish)-datetime.fromisoformat(begin)==timedelta(hours=25)
    with pytest.raises(ValueError):period_bounds('custom','2026-12-04','2026-12-01')
    with pytest.raises(ValueError):period_bounds(tz='not/a_zone')
    with pytest.raises(ValueError):period_bounds('custom')
    add_account()
    record_usage('researcher','chat','reference','chat-model',10)
    with transaction() as db:
        db.execute("UPDATE usage_ledger SET created_at='2026-12-01T18:30:00+00:00'")
    local=build_report('custom','2026-12-02','2026-12-02','Asia/Ho_Chi_Minh',refresh=True)
    utc=build_report('custom','2026-12-02','2026-12-02','UTC',refresh=True)
    assert local['usage']['requests']==1 and utc['usage']['requests']==0


def test_api_cards_exports_filters_and_authorization(monkeypatch):
    client=TestClient(app)
    for path in ('insights','records','cost-reference','export/report.csv','export/report.json','export/records.csv','export/records.json'):
        assert client.get('/api/v1/admin/'+path).status_code==401
    monkeypatch.setitem(app.dependency_overrides,require_admin,lambda:{'account_id':'admin','email':'admin@example.test','role':'admin'})
    add_account()
    for model,operation,tokens in [('chat-model','chat',100),('embedding-model','embedding',50)]:
        record_usage('researcher',operation,'reference',model,tokens)
    r=client.get('/api/v1/admin/insights?range=all&refresh=true').json()
    exported=client.get('/api/v1/admin/export/report.json?range=all').json()
    assert r['usage']==exported['usage']
    rows=dict(csv.reader(io.StringIO(client.get('/api/v1/admin/export/report.csv?range=all').text)))
    assert rows['usage.tokens']=='150'
    assert rows['finance.invoiced_cost_usd']=='N/A'
    assert r['usage']['tokens']==sum(v['tokens'] for v in r['dimensions']['model'])
    assert r['usage']['tokens']==sum(v['tokens'] for v in r['series'])
    filtered=client.get('/api/v1/admin/insights?range=all&operation=embedding').json()
    assert filtered['usage']['tokens']==50
    assert r['catalog']['active']==sorted(set(r['catalog']['roles'].values()))
    assert client.get('/api/v1/admin/insights?timezone=bad').status_code==400
    assert client.get('/api/v1/admin/records?limit=501').status_code==422


def test_feedback_latest_answer_vote_vs_account_review_and_pagination(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides,require_admin,lambda:{'account_id':'admin','email':'admin@example.test','role':'admin'})
    add_account()
    now=time.time()
    with transaction() as db:
        db.execute("INSERT INTO admin_metric_facts VALUES('question','run','researcher','paper',?,'chat-model','completed',NULL)",(datetime.now(timezone.utc).isoformat(),))
        for vote,rating,updated in [('like',5,now),('dislike',1,now+1)]:
            db.execute('INSERT INTO user_feedback(owner_id,run_id,rating,comment,vote,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',('researcher','run',rating,'',vote,now,updated))
        # Account reviews do not enter answer approval or coverage.
        db.execute("INSERT INTO user_feedback(owner_id,rating,comment,vote,created_at) VALUES('researcher',5,'account review','like',?)",(now,))
    r=report()
    assert r['feedback']['likes']==0 and r['feedback']['dislikes']==1
    assert r['feedback']['unique_voters']==1 and r['feedback']['coverage_pct']==100
    client=TestClient(app)
    page=client.get('/api/v1/admin/feedback?limit=1').json()
    assert page['total']==2 and len(page['items'])==1
    assert client.get('/api/v1/admin/feedback?limit=1&offset=1').json()['items'][0]['id']!=page['items'][0]['id']


def test_uncertain_provider_exposure_is_not_known_cost_or_a_second_debit():
    add_account()
    credits.grant_credits('researcher',1000,'promo','gift')
    hold=credits.reserve_hold('researcher','uncertain','chat-model',1000,100)
    credits.mark_dispatched(hold['hold_id'])
    record_usage('researcher','chat','default','chat-model',1000,100,
                 billing_attempt_id=hold['hold_id'],settlement_uncertain=True,usage_is_estimated=True,
                 provider_endpoint='https://reference-provider.example.test')
    r=report()
    assert r['finance']['estimated_api_cost_usd'] is None
    assert r['finance']['unknown_cost_requests']==1
    assert r['finance']['uncertain_cost_exposure_usd']>0
    assert r['finance']['credits_consumed']==0


def test_returned_model_version_does_not_inherit_requested_model_tariff():
    record_usage('researcher','chat','reference','chat-model',1_000_000,returned_model='chat-model-v2')
    r=report()
    assert r['finance']['estimated_reference_cost_usd'] is None
    assert r['usage']['model_identity_mismatches']==1
    assert r['dimensions']['model'][0]['label']=='chat-model-v2'
    assert 'chat-model-v2' in r['catalog']['archived']
    assert report(model='chat-model-v2')['usage']['requests']==1
    assert report(model='chat-model')['usage']['requests']==0


def test_closed_snapshots_and_undated_history_are_not_rewritten():
    add_account(days=10)
    old=(datetime.now(timezone.utc)-timedelta(days=5)).isoformat()
    now=datetime.now(timezone.utc).isoformat()
    record_usage('researcher','chat','reference','chat-model',50,cost_usd=.01)
    with transaction() as db:
        db.execute('UPDATE usage_ledger SET created_at=?',(old,))
        db.execute("INSERT INTO admin_metric_facts VALUES('conversation_undated','chat','researcher','paper',?,NULL,NULL,'undated')",(now,))
    assert report()['research']['conversations']==1
    assert build_report('today',refresh=True)['research']['conversations']==0
    first=capture_snapshots()
    snapshot=next(s for s in first['snapshots'] if s['period_kind']=='day' and s['period_start']==old[:10])
    with transaction() as db:db.execute('DELETE FROM usage_ledger')
    second=capture_snapshots()
    kept=next(s for s in second['snapshots'] if s['period_kind']=='day' and s['period_start']==old[:10])
    assert kept['metrics']==snapshot['metrics']


def test_branch_history_copies_are_not_new_user_questions():
    now=datetime.now(timezone.utc).isoformat()
    with transaction() as db:
        for run,request in [('original','request-1'),('copied','branch_copied')]:
            db.execute('''INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline)
                VALUES(?,?,?,?,?,'completed',?,?,?)''',(run,'researcher','paper',request,'fp',now,now,now))
    assert report()['research']['questions']==1
    assert report()['research']['agent_runs']==1


def test_old_admin_finance_ledgers_share_report_costs(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides,require_admin,lambda:{'account_id':'admin','email':'admin@example.test','role':'admin'})
    add_account()
    credits.grant_credits('researcher',1000,'promo','gift')
    hold=credits.reserve_hold('researcher','uncertain-compat','chat-model',1000,100)
    credits.mark_dispatched(hold['hold_id'])
    record_usage('researcher','chat','default','chat-model',1000,100,
                 billing_attempt_id=hold['hold_id'],settlement_uncertain=True,usage_is_estimated=True)
    record_usage('researcher','embedding','reference','embedding-model',1_000_000)
    client=TestClient(app)
    insight=client.get('/api/v1/admin/insights?range=all&refresh=true').json()
    overview=client.get('/api/v1/admin/overview?range=all&scope=all').json()
    finance=client.get('/api/v1/admin/operations/finance').json()
    requests=client.get('/api/v1/admin/requests?scope=all').json()
    assert insight['finance']['estimated_api_cost_usd']==overview['cost']['total_cost_usd']==finance['actual_api_cost_usd']==.022
    assert finance['gross_margin_vnd'] is None and finance['provider_confirmed_cost_usd'] is None
    assert finance['unpriced_attempts']==insight['finance']['unknown_cost_requests']==1
    assert next(r for r in requests['items'] if r['operation']=='chat')['cost_usd'] is None
    user=client.get('/api/v1/admin/users/researcher').json()
    assert user['today_usage']['cost_usd']==.022 and user['user']['cost_usd']==.022


def test_startup_keeps_existing_credit_pricing():
    from backend.app.telemetry.pricing import seed_default_pricing
    with transaction() as db:
        db.execute("UPDATE model_pricing_snapshots SET input_usd_per_1m=0.02 WHERE model IN ('embedding-model','reranker-model') AND is_active=1")
        before=list(map(tuple,db.execute('SELECT * FROM model_pricing_snapshots ORDER BY snapshot_id')))
        seed_default_pricing(db)
        assert list(map(tuple,db.execute('SELECT * FROM model_pricing_snapshots ORDER BY snapshot_id')))==before


def test_admin_reference_cost_can_differ_from_frozen_credit_tariff():
    add_account()
    credits.grant_credits('researcher',1000,'promo','separate-costs')
    with transaction() as db:
        db.execute("UPDATE model_pricing_snapshots SET input_usd_per_1m=0.02 WHERE model='embedding-model' AND is_active=1")
    hold=credits.reserve_hold('researcher','embedding-price','embedding-model',1000,0)
    credits.mark_dispatched(hold['hold_id'])
    record_usage('researcher','embedding','default','embedding-model',1000,
                 billing_attempt_id=hold['hold_id'],provider_endpoint='https://reference-provider.example.test',usage_is_estimated=False)
    r=report()
    assert r['finance']['estimated_reference_cost_usd']==pytest.approx(.000022)
    assert r['finance']['credits_consumed']==pytest.approx(.08)
    assert get_connection().execute('SELECT cost_usd FROM usage_ledger').fetchone()[0]==pytest.approx(.00002)


def test_empty_activity_is_zero_and_updates_with_real_records():
    empty=report()
    assert empty['usage']['requests']==empty['usage']['tokens']==0
    assert empty['usage']['success_rate_pct']==empty['usage']['cache_efficiency_pct']==0
    assert empty['usage']['avg_latency_ms']==empty['usage']['p95_latency_ms']==0
    assert empty['finance']['estimated_api_cost_usd']==0
    assert empty['feedback']['approval_pct']==empty['feedback']['coverage_pct']==0
    add_account('active-person')
    record_usage('active-person','embedding','reference','embedding-model',1000)
    updated=report()
    assert updated['usage']['requests']==1
    assert updated['usage']['tokens']==1000
    assert updated['accounts'][0]['email']=='active-person@example.test'
    assert updated['accounts'][0]['requests']==1
    assert updated['finance']['estimated_api_cost_usd']==pytest.approx(.000022)


def test_account_trace_paginates_scopes_and_preserves_token_cost_semantics(monkeypatch):
    client=TestClient(app)
    assert client.get('/api/v1/admin/users/researcher/activity').status_code==401
    monkeypatch.setitem(app.dependency_overrides,require_admin,lambda:{'account_id':'admin','email':'admin@example.test','role':'admin'})
    add_account('researcher');add_account('other')
    now=datetime.now(timezone.utc).isoformat()
    with transaction() as db:
        for n in range(3):
            db.execute('''INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,question)
                VALUES(?,?,?,?,?,'completed',?,?,?,?)''',(f'trace-{n}','researcher','paper',f'req-{n}','fp',now,now,now,f'Explain result {n}'))
    for n in range(2):
        record_usage('researcher','draft','reference','chat-model',100,50,cached_tokens=30,reasoning_tokens=20,run_id='trace-0')
    record_usage('other','draft','reference','chat-model',999,run_id='trace-0')
    base='/api/v1/admin/users/researcher/activity?range=all'
    first=client.get(base+'&limit=1').json()
    second=client.get(base+'&limit=1&offset=1').json()
    assert first['total']==3 and first['items'][0]['run_id']!=second['items'][0]['run_id']
    research=client.get(base+'&q=Explain%20result%200').json()
    assert research['items'][0]['requests']==2
    assert research['items'][0]['tokens']==300  # cache/reasoning remain subsets
    calls=client.get(base+'&view=requests&run_id=trace-0').json()
    assert calls['total']==2
    assert sum(row['input_tokens']+row['output_tokens'] for row in calls['items'])==300
    assert client.get('/api/v1/admin/users/missing/activity').status_code==404
    assert client.get(base+'&limit=101').status_code==422


def test_feedback_uses_latest_vote_day_in_selected_timezone_and_excludes_reviews(monkeypatch):
    add_account()
    created=datetime(2026,11,30,12,tzinfo=timezone.utc).timestamp()
    updated=datetime(2026,12,1,18,30,tzinfo=timezone.utc).timestamp()  # 02 Dec in Vietnam
    with transaction() as db:
        db.execute("INSERT INTO user_feedback(owner_id,run_id,rating,comment,vote,created_at,updated_at) VALUES('researcher','run',5,'','like',?,?)",(created,updated))
        db.execute("INSERT INTO user_feedback(owner_id,rating,comment,vote,created_at,updated_at) VALUES('researcher',1,'Account review','dislike',?,?)",(created,updated))
    r=build_report('custom','2026-12-02','2026-12-02','Asia/Ho_Chi_Minh',refresh=True)
    assert r['feedback']['likes']==1 and r['feedback']['dislikes']==0
    assert r['feedback']['daily']==[{'date':'2026-12-02','likes':1,'dislikes':0}]
    monkeypatch.setitem(app.dependency_overrides,require_admin,lambda:{'account_id':'admin','email':'admin@example.test','role':'admin'})
    records=TestClient(app).get('/api/v1/admin/feedback?range=custom&date_from=2026-12-02&date_to=2026-12-02&timezone=Asia/Ho_Chi_Minh&answer_only=true').json()
    assert records['total']==1 and records['summary']['likes']==1 and records['summary']['dislikes']==0


def test_feedback_calendar_keeps_zero_days_and_single_vote_exact():
    add_account()
    now=time.time()
    with transaction() as db:
        db.execute("INSERT INTO user_feedback(owner_id,run_id,rating,comment,vote,created_at,updated_at) VALUES('researcher','single',5,'','like',?,?)",(now,now))
    feedback=build_report('30d',refresh=True)['feedback']
    assert len(feedback['daily'])==30
    assert sum(day['likes'] for day in feedback['daily'])==feedback['likes']==1
    assert sum(day['dislikes'] for day in feedback['daily'])==feedback['dislikes']==0
    assert sum(day['likes']==0 for day in feedback['daily'])==29
    assert all(isinstance(day['likes'],int) and isinstance(day['dislikes'],int) for day in feedback['daily'])
