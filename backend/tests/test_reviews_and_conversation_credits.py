"""Tests for per-conversation credit usage aggregation, 1-per-user account reviews, and Admin /reviews endpoint."""
from datetime import datetime, timezone
import time

from fastapi.testclient import TestClient

from backend.app import credits
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import get_current_user, require_admin
from backend.app.main import app


def _seed_account(uid: str, full_name: str = '') -> None:
    now = time.time()
    with transaction() as db:
        db.execute(
            '''INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at)
               VALUES(?,?,?,?,?,'','',1,?)''',
            (uid, f'{uid}@example.test', 'unused', full_name or uid.title(), '', now),
        )


def test_wallet_summary_aggregates_conversation_usage_without_double_counting():
    _seed_account('u1', 'Reader One')
    credits.grant_credits('u1', 500, 'welcome', 'welcome:u1')
    hold1 = credits.reserve_hold('u1', 'op-conv-a-1', 'chat-model', 1000, 100)
    credits.mark_dispatched(hold1['hold_id'])
    s1 = credits.settle_hold(hold1['hold_id'], 1000, 100)

    hold2 = credits.reserve_hold('u1', 'op-conv-a-2', 'chat-model', 1000, 100)
    credits.mark_dispatched(hold2['hold_id'])
    s2 = credits.settle_hold(hold2['hold_id'], 1000, 100)

    hold3 = credits.reserve_hold('u1', 'op-conv-b-1', 'chat-model', 500, 50)
    credits.mark_dispatched(hold3['hold_id'])
    s3 = credits.settle_hold(hold3['hold_id'], 500, 50)

    now_iso = datetime.now(timezone.utc).isoformat()
    with transaction() as db:
        db.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,chat_id) VALUES('r1','u1','p1','req1','fp1','completed',?,?,?,'chat_alpha')", (now_iso, now_iso, now_iso))
        db.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,chat_id) VALUES('r2','u1','p1','req2','fp2','completed',?,?,?,'chat_alpha')", (now_iso, now_iso, now_iso))
        db.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,chat_id) VALUES('r3','u1','p1','req3','fp3','completed',?,?,?,'chat_beta')", (now_iso, now_iso, now_iso))
        db.execute("INSERT INTO usage_ledger(owner_id,run_id,request_id,operation,provider,model,status,billing_attempt_id,created_at) VALUES('u1','r1','req1','chat','reference','m','success',?,?)", (hold1['hold_id'], now_iso))
        db.execute("INSERT INTO usage_ledger(owner_id,run_id,request_id,operation,provider,model,status,billing_attempt_id,created_at) VALUES('u1','r2','req2','chat','reference','m','success',?,?)", (hold2['hold_id'], now_iso))
        db.execute("INSERT INTO usage_ledger(owner_id,run_id,request_id,operation,provider,model,status,billing_attempt_id,created_at) VALUES('u1','r3','req3','chat','reference','m','success',?,?)", (hold3['hold_id'], now_iso))

    summary = credits.wallet_summary('u1', conn=get_connection())
    by_conv = {row['conversation_id']: row for row in summary['conversation_usage']}
    assert set(by_conv.keys()) == {'chat_alpha', 'chat_beta'}
    expected_alpha = (s1['charged_microrc'] + s2['charged_microrc']) / credits.MICRORC
    expected_beta = s3['charged_microrc'] / credits.MICRORC
    assert abs(by_conv['chat_alpha']['credits_used'] - expected_alpha) < 1e-6
    assert abs(by_conv['chat_beta']['credits_used'] - expected_beta) < 1e-6


def test_account_feedback_one_review_per_user_and_admin_reviews_aggregation(monkeypatch):
    _seed_account('u1', 'Alice Researcher')
    _seed_account('u2', 'Bob Analyst')
    _seed_account('u3', 'Carol PhD')

    current_uid = {'id': 'u1'}
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: current_uid['id'])
    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: {'account_id': 'admin', 'email': 'admin@example.test', 'role': 'admin'})
    client = TestClient(app)

    # Initial state: not submitted
    r0 = client.get('/api/v1/account/feedback')
    assert r0.status_code == 200
    assert r0.json() == {'submitted': False, 'review': None}

    # First submission succeeds
    r1 = client.post('/api/v1/account/feedback', json={'rating': 5, 'comment': 'Super smooth credits and PDF reader!'})
    assert r1.status_code == 200
    assert r1.json()['status'] == 'saved'
    assert r1.json()['review']['rating'] == 5

    # Duplicate submission from same user returns 409 Conflict
    r_dup = client.post('/api/v1/account/feedback', json={'rating': 1, 'comment': 'Trying to vote twice'})
    assert r_dup.status_code == 409

    # GET reflects saved review
    r_after = client.get('/api/v1/account/feedback')
    assert r_after.status_code == 200
    assert r_after.json()['submitted'] is True
    assert r_after.json()['review']['comment'] == 'Super smooth credits and PDF reader!'

    # Other users submit 4-star and 3-star reviews
    current_uid['id'] = 'u2'
    assert client.post('/api/v1/account/feedback', json={'rating': 4, 'comment': 'Helpful citations.'}).status_code == 200
    current_uid['id'] = 'u3'
    assert client.post('/api/v1/account/feedback', json={'rating': 3, 'comment': ''}).status_code == 200

    # Admin reviews summary & star breakdown (average = (5+4+3)/3 = 4.0)
    res_all = client.get('/api/v1/admin/reviews').json()
    assert res_all['summary']['total_reviews'] == 3
    assert res_all['summary']['average_rating'] == 4.0
    assert res_all['summary']['with_comment_count'] == 2
    assert res_all['summary']['star_counts'] == {'5': 1, '4': 1, '3': 1, '2': 0, '1': 0}
    assert [item['rating'] for item in res_all['items']] == [5, 4, 3]

    # Filter by star & has_comment & search query
    res_4 = client.get('/api/v1/admin/reviews?star=4').json()
    assert res_4['total'] == 1
    assert res_4['items'][0]['full_name'] == 'Bob Analyst'

    res_comments = client.get('/api/v1/admin/reviews?has_comment=true').json()
    assert res_comments['total'] == 2

    res_search = client.get('/api/v1/admin/reviews?q=citations').json()
    assert res_search['total'] == 1
    assert res_search['items'][0]['owner_id'] == 'u2'
