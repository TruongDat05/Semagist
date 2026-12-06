"""Offline money-boundary regression tests; all data lives in pytest's temporary DB."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import time

import httpx
import pytest
from fastapi import HTTPException

from backend.app import credits
from backend.app.core.credit_schema import migrate_credit_schema
from backend.app.core.db import get_connection, transaction
from backend.app.telemetry.usage import record_usage


@pytest.fixture(autouse=True)
def wallet_schema():
    db = get_connection()
    migrate_credit_schema(db)
    db.commit()


def grant(owner='user',amount=5000,key='grant',**kwargs):
    return credits.grant_credits(owner,amount,'topup',key,**kwargs)


def test_fefo_settlement_expiry_and_immutable_ledger():
    early=grant(amount=1,key='early',expires_at=time.time()+3600,campaign_id='promo')
    late=grant(amount=100,key='late')
    hold=credits.reserve_hold('user','query','chat-model',1000,1000)
    assert credits.wallet_summary('user')['available_credits'] < 101
    settled=credits.settle_hold(hold['hold_id'],1000,1000)
    assert settled['service_charge_usd'] == pytest.approx(0.0146)
    db=get_connection()
    used=db.execute('SELECT remaining_microrc FROM credit_lots WHERE lot_id=?',(early['lot_id'],)).fetchone()[0]
    assert used==0
    assert db.execute('SELECT remaining_microrc FROM credit_lots WHERE lot_id=?',(late['lot_id'],)).fetchone()[0] < 100*credits.MICRORC
    before=credits.wallet_summary('user')['available_credits']
    credits.settle_hold(hold['hold_id'],1000,1000)
    assert credits.wallet_summary('user')['available_credits']==before
    with pytest.raises(sqlite3.IntegrityError,match='immutable'):
        with transaction() as conn:
            conn.execute('DELETE FROM credit_transactions')
    assert db.execute('SELECT SUM(actual_cost_usd) FROM credit_allocations').fetchone()[0] == pytest.approx(0.00365)
    assert db.execute('SELECT COUNT(*) FROM credit_transactions WHERE kind=\'debit\'').fetchone()[0]==2


def test_grants_and_holds_have_deterministic_idempotency():
    first=grant()
    assert grant()['lot_id']==first['lot_id']
    with pytest.raises(ValueError,match='different grant'):
        grant(amount=5001)
    h=credits.reserve_hold('user','same','chat-model',100,100)
    assert credits.reserve_hold('user','same','chat-model',100,100)['hold_id']==h['hold_id']
    assert credits.reserve_hold('user','same','chat-model',100,100,new_attempt=True)['attempt']==2
    with pytest.raises(ValueError,match='different request'):
        credits.reserve_hold('user','same','chat-model',101,100)


def test_expired_lots_never_fund_new_requests():
    lot=grant(expires_at=time.time()+3600)
    with transaction() as conn:
        conn.execute('UPDATE credit_lots SET expires_at=? WHERE lot_id=?',(time.time()-1,lot['lot_id']))
    with pytest.raises(HTTPException) as exc:
        credits.reserve_hold('user','expired','chat-model',100,100)
    assert exc.value.detail['code']=='INSUFFICIENT_CREDITS'
    assert credits.wallet_summary('user')['balance_credits']==0


def test_reasoning_and_cached_tokens_never_double_charge():
    grant()
    h=credits.reserve_hold('user','reasoning','chat-model',10000,1000)
    settled=credits.settle_hold(h['hold_id'],1000,100,100,50)
    expected=(900*.45+100*.05+100*3.2)/1e6
    assert settled['actual_cost_usd']==pytest.approx(expected)
    assert settled['charged_microrc']/credits.USD_MICRORC==pytest.approx(expected*4)
    from backend.app.providers.client import _extract_usage_details
    assert _extract_usage_details({'prompt_tokens':10,'completion_tokens':20,'cached_tokens':30,'reasoning_tokens':50}) == {
        'input_tokens':10,'output_tokens':20,'cached_tokens':10,'reasoning_tokens':20}


def test_pin_tariff_and_multiplier_until_settled():
    grant()
    h=credits.reserve_hold('user','pin','chat-model',1000,1000)
    credits.update_credit_settings('admin',{'pricing_multiplier':8})
    with transaction() as db:
        db.execute("UPDATE model_pricing_snapshots SET input_usd_per_1m=99 WHERE model='chat-model'")
    settled=credits.settle_hold(h['hold_id'],1000,1000)
    assert settled['actual_cost_usd']==pytest.approx(.00365)
    assert settled['service_charge_usd']==pytest.approx(.0146)


def test_crash_recovery_keeps_uncertain_dispatched_holds():
    grant()
    unstarted=credits.reserve_hold('user','unstarted','chat-model',100,100)
    dispatched=credits.reserve_hold('user','sent','chat-model',100,100)
    credits.mark_dispatched(dispatched['hold_id'])
    report=credits.reconcile_holds(older_than_seconds=0)
    assert report=={'released':1,'uncertain':1}
    assert get_connection().execute('SELECT status FROM credit_holds WHERE hold_id=?',(unstarted['hold_id'],)).fetchone()[0]=='released'
    with pytest.raises(ValueError,match='reconciliation'):
        credits.release_hold(dispatched['hold_id'])
    assert credits.wallet_summary('user')['held_credits']>0
    credits.settle_hold(dispatched['hold_id'],0,0)
    assert credits.wallet_summary('user')['held_credits']==0


def test_global_budget_reservation_race_has_one_winner():
    for owner in ('a','b'):
        grant(owner=owner,key=owner)
    with transaction() as db:
        db.execute('UPDATE billing_settings SET daily_budget_usd=.004 WHERE id=1')
    def reserve(owner):
        try:
            return credits.reserve_hold(owner,'race','chat-model',1000,1000)['hold_id']
        except HTTPException:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(reserve,['a','b']))
    assert sum(value is not None for value in result)==1


def test_same_wallet_race_cannot_overspend():
    grant(amount=20)
    def reserve(key):
        try:
            return credits.reserve_hold('user',key,'chat-model',1000,1000)['hold_id']
        except HTTPException:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(reserve,['first','second']))
    assert sum(value is not None for value in result)==1
    assert credits.wallet_summary('user')['available_credits']>=0


def test_token_quota_counts_holds_and_plan_expiry():
    grant()
    credits.update_credit_settings('admin',{'free_tokens_5h':300})
    credits.reserve_hold('user','one','chat-model',100,100)
    with pytest.raises(HTTPException) as exc:
        credits.reserve_hold('user','two','chat-model',100,100)
    assert exc.value.detail['code']=='ROLLING_TOKEN_LIMIT'
    assert exc.value.detail['quota_window']=='5h'
    assert credits.rolling_quotas('user')['5h']['held']==200
    from backend.app.agent.model_router import public_run_error
    assert 'khung giờ hiện tại' in public_run_error('budget_limited', exc.value, language='vi')
    assert '5-hour' in public_run_error('budget_limited', exc.value, language='en')
    db=get_connection()
    db.execute('CREATE TABLE IF NOT EXISTS account_plans(owner_id TEXT PRIMARY KEY,plan TEXT,expires_at REAL,updated_at REAL)')
    db.execute("INSERT INTO account_plans VALUES('user','pro',?,0)",(time.time()+100,))
    db.commit()
    assert credits.plan_status('user')['plan']=='pro'
    credits.reserve_hold('user','pro','chat-model',100,100)
    db.execute("UPDATE account_plans SET expires_at=0 WHERE owner_id='user'")
    db.commit()
    assert credits.plan_status('user')['plan']=='free'
    with pytest.raises(HTTPException):
        credits.reserve_hold('user','post-expiry','chat-model',1,1)
    credits.update_credit_settings('admin',{'free_tokens_5h':1000,'free_tokens_7d':250})
    with pytest.raises(HTTPException) as weekly_exc:
        credits.reserve_hold('user','weekly','chat-model',100,100)
    assert weekly_exc.value.detail['code']=='ROLLING_TOKEN_LIMIT'
    assert weekly_exc.value.detail['quota_window']=='7d'
    assert 'tuần hiện tại' in public_run_error('budget_limited', weekly_exc.value, language='vi')
    assert 'weekly' in public_run_error('budget_limited', weekly_exc.value, language='en').lower()


def test_telemetry_and_settlement_atomic_and_replay_safe():
    grant(revenue_vnd=50000)
    h=credits.reserve_hold('user','atomic','chat-model',1000,1000)
    for _ in range(2):
        record_usage('user','draft0','default','chat-model',1000,1000,
                     idempotency_key='funded:'+h['hold_id'],billing_attempt_id=h['hold_id'],auto_price=True)
    db=get_connection()
    assert db.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM credit_transactions WHERE kind='debit'").fetchone()[0]==1
    row=db.execute('SELECT * FROM usage_ledger').fetchone()
    assert row['cost_usd']==pytest.approx(.00365)
    assert row['service_charge_usd']==pytest.approx(.0146)
    assert db.execute('SELECT SUM(revenue_vnd) FROM credit_transactions').fetchone()[0]==50000


@pytest.mark.asyncio
async def test_physical_embedding_attempts_are_stable_and_both_counted(monkeypatch):
    from backend.app.providers import client as provider
    grant()
    physical=[]
    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def post(self,url,**kwargs):
            physical.append(kwargs)
            return httpx.Response(200,json={'usage':{'prompt_tokens':10},'data':[{'index':0,'embedding':[0.]*1024}]},request=httpx.Request('POST',url))
    monkeypatch.setattr(provider.httpx,'AsyncClient',lambda **kwargs:FakeClient())
    c=provider.RetrievalClient(api_url='https://provider.test',api_key='test',owner_id='user',request_id='request',mock=False)
    await c.get_embeddings(['paper'])
    await c.get_embeddings(['paper'])
    rows=get_connection().execute('SELECT * FROM usage_ledger ORDER BY id').fetchall()
    assert len(physical)==len(rows)==2
    assert all(row['idempotency_key'].startswith('funded:hold_') for row in rows)
    assert rows[0]['idempotency_key']!=rows[1]['idempotency_key']
    holds=get_connection().execute('SELECT * FROM credit_holds ORDER BY attempt').fetchall()
    assert holds[0]['operation_key']==holds[1]['operation_key']
    assert [h['attempt'] for h in holds]==[1,2]
    assert all(h['status']=='settled' for h in holds)


@pytest.mark.asyncio
async def test_preflight_denial_makes_no_upstream_attempt(monkeypatch):
    from backend.app.providers import client as provider
    def forbidden(**kwargs):
        pytest.fail('No network client may be opened before wallet admission')
    monkeypatch.setattr(provider.httpx,'AsyncClient',forbidden)
    c=provider.RetrievalClient(api_url='https://provider.test',api_key='test',owner_id='empty',request_id='denied',mock=False)
    with pytest.raises(HTTPException) as exc:
        await c.get_embeddings(['paper'])
    assert exc.value.admission_denied
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0]==0


def test_campaign_budget_includes_inflight_allocations():
    db=get_connection()
    db.execute('CREATE TABLE IF NOT EXISTS credit_campaigns(campaign_id TEXT PRIMARY KEY,cost_budget_usd REAL)')
    columns={r['name'] for r in db.execute('PRAGMA table_info(credit_campaigns)')}
    if 'name' in columns:
        db.execute("INSERT INTO credit_campaigns(campaign_id,name,kind,reward_credits,credit_lifetime_days,max_redemptions,budget_credits,created_at,updated_at,cost_budget_usd) VALUES('campaign','Campaign','gift',5000,30,50,250000,0,0,.004)")
    else:
        db.execute("INSERT INTO credit_campaigns VALUES('campaign',.004)")
    db.commit()
    grant(owner='a',key='a',campaign_id='campaign')
    grant(owner='b',key='b',campaign_id='campaign')
    credits.reserve_hold('a','one','chat-model',1000,1000)
    with pytest.raises(HTTPException) as exc:
        credits.reserve_hold('b','two','chat-model',1000,1000)
    assert exc.value.detail['code']=='CAMPAIGN_BUDGET_REACHED'


@pytest.mark.asyncio
async def test_chat_adapter_and_router_ledger_count_once(monkeypatch):
    from backend.app.providers import client as provider
    from backend.app.agent.model_router import ModelRouter,generate_bounded
    from backend.app.telemetry.usage import record_router_attempts
    grant()
    class FakeClient:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kwargs):
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'answer_draft':{'claims':[{'claim_id':'c1','text':'Verified source text.','evidence_ids':['p1']}],'disposition':'answered'}})}}],
                'usage':{'prompt_tokens':10,'completion_tokens':20,'prompt_tokens_details':{'cached_tokens':2},'completion_tokens_details':{'reasoning_tokens':5}}},request=httpx.Request('POST',url))
    monkeypatch.setattr(provider.httpx,'AsyncClient',lambda **kwargs:FakeClient())
    gateway=provider.LLMClient(api_url='https://provider.test',api_key='test',mock=False)
    gateway.owner_id,gateway.run_id,gateway.request_id='user','run_test','run_test'
    router=ModelRouter()
    await generate_bounded(router,gateway,[{'role':'user','content':'A source question'}],None,time.monotonic()+10,stage='draft0',output_token_cap=500)
    assert router.attempts[0].billing_attempt_id
    record_router_attempts('user','run_test','run_test','draft0',router.attempts)
    db=get_connection()
    assert db.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM credit_holds WHERE status='settled'").fetchone()[0]==1
    assert db.execute('SELECT reasoning_tokens FROM usage_ledger').fetchone()[0]==5


@pytest.mark.asyncio
async def test_timeout_keeps_uncertain_reservation_and_deduplicates_router(monkeypatch):
    from backend.app.providers import client as provider
    from backend.app.agent.model_router import ModelRouter,generate_bounded
    from backend.app.telemetry.usage import record_router_attempts
    grant()
    class FakeClient:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kwargs):
            await asyncio.Event().wait()
    monkeypatch.setattr(provider.httpx,'AsyncClient',lambda **kwargs:FakeClient())
    gateway=provider.LLMClient(api_url='https://provider.test',api_key='test',mock=False)
    gateway.owner_id,gateway.run_id,gateway.request_id='user','run_timeout','run_timeout'
    router=ModelRouter()
    with pytest.raises(TimeoutError):
        await generate_bounded(router,gateway,[{'role':'user','content':'A source question'}],None,time.monotonic()+.2,stage='draft0',output_token_cap=500)
    record_router_attempts('user','run_timeout','run_timeout','draft0',router.attempts)
    db=get_connection()
    assert router.attempts[0].billing_attempt_id
    assert db.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM credit_holds WHERE status='uncertain'").fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM credit_transactions WHERE kind='debit'").fetchone()[0]==0
    assert credits.wallet_summary('user')['held_credits']>0


def test_responses_api_usage_details_normalize_and_price_once():
    from backend.app.providers.client import _extract_usage_details

    sample_usage = {
        "input_tokens": 76,
        "input_tokens_details": {
            "audio_tokens": None,
            "cached_tokens": 48,
            "text_tokens": None,
        },
        "output_tokens": 163,
        "output_tokens_details": {
            "reasoning_tokens": 48,
            "text_tokens": None,
            "tool_output_tokens": 0,
        },
        "total_tokens": 239,
    }
    normalized = _extract_usage_details(sample_usage)
    assert normalized == {
        "input_tokens": 76,
        "output_tokens": 163,
        "cached_tokens": 48,
        "reasoning_tokens": 48,
    }
    assert _extract_usage_details({
        **sample_usage,
        "prompt_tokens_details": {"cached_tokens": 12},
        "completion_tokens_details": {"reasoning_tokens": 7},
        "cached_tokens": 99,
        "reasoning_tokens": 99,
    }) == {
        "input_tokens": 76,
        "output_tokens": 163,
        "cached_tokens": 12,
        "reasoning_tokens": 7,
    }

    grant()
    hold = credits.reserve_hold("user", "responses-usage", "chat-model", 1000, 1000)
    settled = credits.settle_hold(
        hold["hold_id"],
        normalized["input_tokens"],
        normalized["output_tokens"],
        normalized["cached_tokens"],
        normalized["reasoning_tokens"],
    )
    expected = (28 * 0.45 + 48 * 0.05 + 163 * 3.2) / 1e6
    assert settled["actual_cost_usd"] == pytest.approx(expected)
    assert settled["charged_microrc"] / credits.USD_MICRORC == pytest.approx(expected * 4)
