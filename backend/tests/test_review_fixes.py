"""Focused regression tests for Phase 1/2/3 security and accounting review fixes."""
import asyncio
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from backend.app import credits, entitlements
from backend.app.agent.model_router import ModelRouter, generate_bounded, stream_bounded
from backend.app.cache import paper_store as store
from backend.app.core.config import get_settings
from backend.app.core.credit_schema import migrate_credit_schema
from backend.app.core.db import get_connection, transaction
from backend.app.core.entitlement_schema import migrate_entitlements
from backend.app.core.schemas import PaperIngestRequest
from backend.app.ingest import compute_content_hash, ingest_paper
from backend.app.providers import client as provider
from backend.app.retrieval.chunking import chunk_paper
from backend.app.retrieval.hybrid import retrieve_hybrid
from backend.app.routes.credits import CampaignInput, GrantInput


def _setup_billing():
    db = get_connection()
    migrate_credit_schema(db)
    migrate_entitlements(db)
    db.commit()


def _sample_request():
    return PaperIngestRequest.model_validate({
        'title': 'Review Fix Paper',
        'arxiv_id': '2402.00001',
        'version': 'v1',
        'canonical_url': 'https://arxiv.org/html/2402.00001v1',
        'parser_version': 'web-html-1.1',
        'sections': [{'id': 's1', 'heading': 'Method', 'path': 'Method', 'order': 0}],
        'paragraphs': [{
            'id': 'p1',
            'section_id': 's1',
            'section_path': 'Method',
            'order': 0,
            'text': 'Attention computes weighted sums of value vectors.',
            'source_locator': {'element_id': 'p1'},
        }],
    })


@pytest.mark.asyncio
async def test_cancelled_reserve_hold_and_mark_dispatched_release_cleanly(monkeypatch):
    _setup_billing()
    credits.grant_credits('user', 5000, 'topup', 'grant-1')
    entered = threading.Event()
    proceed = threading.Event()
    real_reserve = credits.reserve_hold

    def slow_reserve(*args, **kwargs):
        res = real_reserve(*args, **kwargs)
        entered.set()
        proceed.wait(timeout=2)
        return res

    monkeypatch.setattr(credits, 'reserve_hold', slow_reserve)
    c = provider.RetrievalClient(api_url='https://provider.test', api_key='k', owner_id='user', request_id='r1', mock=False)
    task = asyncio.create_task(c.get_embeddings(['hello']))
    while not entered.is_set():
        await asyncio.sleep(0.005)
    task.cancel()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert credits.wallet_summary('user')['held_credits'] == 0
    rows = get_connection().execute('SELECT status FROM credit_holds').fetchall()
    assert [r['status'] for r in rows] == ['released']
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 0

    # Cancel while mark_dispatched is blocked before HTTP dispatch
    monkeypatch.setattr(credits, 'reserve_hold', real_reserve)
    mark_entered = threading.Event()
    mark_proceed = threading.Event()
    real_mark = credits.mark_dispatched

    def slow_mark(*args, **kwargs):
        mark_entered.set()
        mark_proceed.wait(timeout=2)
        return real_mark(*args, **kwargs)

    monkeypatch.setattr(credits, 'mark_dispatched', slow_mark)
    task2 = asyncio.create_task(c.get_embeddings(['world']))
    while not mark_entered.is_set():
        await asyncio.sleep(0.005)
    task2.cancel()
    mark_proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task2
    assert credits.wallet_summary('user')['held_credits'] == 0
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status='uncertain'").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_shared_vector_singleflight_denial_allows_solvent_waiter_without_storm(monkeypatch):
    _setup_billing()
    credits.grant_credits('bob', 5000, 'topup', 'bob-grant')
    credits.grant_credits('carol', 5000, 'topup', 'carol-grant')
    req = _sample_request()
    chunks_a = chunk_paper(req.paragraphs, paper_id='pa')
    chunks_b = chunk_paper(req.paragraphs, paper_id='pb')
    chunks_c = chunk_paper(req.paragraphs, paper_id='pc')
    for pid, owner, ch in [('pa', 'alice', chunks_a), ('pb', 'bob', chunks_b), ('pc', 'carol', chunks_c)]:
        store.store_paper_and_chunks(pid, owner, req, compute_content_hash(req), ch, verified_source=SimpleNamespace(ingest=req))

    monkeypatch.setattr(get_settings(), 'mock_providers', False)
    passage_calls = []

    class FakeHttpClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            inputs = kwargs['json']['input']
            if any(t.startswith('passage: ') for t in inputs):
                passage_calls.append(inputs)
                await asyncio.sleep(0.02)
            vecs = [[1.0] + [0.0] * 1023 for _ in inputs]
            return httpx.Response(200, json={'usage': {'prompt_tokens': 10}, 'data': [{'index': i, 'embedding': v} for i, v in enumerate(vecs)]}, request=httpx.Request('POST', url))

    monkeypatch.setattr(provider.httpx, 'AsyncClient', lambda **kw: FakeHttpClient())

    # Alice (0 credits) enters first, then Bob and Carol join same shared artifact flight
    async def run_for(owner, pid, ch):
        return await retrieve_hybrid('attention', ch, mode='B2', paper_id=pid, owner_id=owner, request_id='req-' + owner)

    res_a, res_b, res_c = await asyncio.gather(
        run_for('alice', 'pa', chunks_a),
        run_for('bob', 'pb', chunks_b),
        run_for('carol', 'pc', chunks_c),
        return_exceptions=True,
    )
    assert isinstance(res_a, HTTPException) and res_a.status_code == 429 and getattr(res_a, 'admission_denied', False)
    assert res_b.retrieval_mode == 'B2' and res_c.retrieval_mode == 'B2'
    assert len(passage_calls) == 1  # Coalesced retry: no HTTP storm


@pytest.mark.asyncio
async def test_hybrid_propagates_admission_denied_and_model_router_counts_zero_tokens(monkeypatch):
    _setup_billing()
    req = _sample_request()
    chunks = chunk_paper(req.paragraphs, paper_id='p1')
    store.store_paper_and_chunks('p1', 'empty-user', req, compute_content_hash(req), chunks)
    monkeypatch.setattr(get_settings(), 'mock_providers', False)

    with pytest.raises(HTTPException) as exc:
        await retrieve_hybrid('attention', chunks, mode='B2', paper_id='p1', owner_id='empty-user', request_id='req-1')
    assert exc.value.status_code == 429 and exc.value.detail['code'] == 'INSUFFICIENT_CREDITS'

    gateway = provider.LLMClient(api_url='https://provider.test', api_key='k', mock=False)
    gateway.owner_id, gateway.request_id, gateway.run_id = 'empty-user', 'r-gen', 'r-gen'
    router = ModelRouter()
    with pytest.raises(HTTPException):
        await generate_bounded(router, gateway, [{'role': 'user', 'content': 'Hi'}], None, time.monotonic() + 10, stage='draft0')
    assert len(router.attempts) == 1
    att = router.attempts[0]
    assert att.error_type == 'budget_or_cancelled'
    assert att.admission_denied is True
    assert att.input_tokens == 0 and att.output_tokens == 0
    assert att.usage_estimated is False and router.usage_estimated is False

    with pytest.raises(HTTPException):
        await stream_bounded(router, gateway, [{'role': 'user', 'content': 'Hi'}], time.monotonic() + 10, stage='stream')
    assert router.attempts[1].error_type == 'budget_or_cancelled'
    assert router.attempts[1].input_tokens == 0 and router.attempts[1].output_tokens == 0


def test_vector_cache_copy_all_model_invalidation_and_malformed_skip():
    req = _sample_request()
    chunks = chunk_paper(req.paragraphs, paper_id='p1')
    store.store_paper_and_chunks('p1', 'alice', req, compute_content_hash(req), chunks)
    store.store_paper_vectors('p1', 'alice', {'p1': [1.0, 0.0]}, model_id='m1')

    all_models = store.get_paper_vectors('p1', 'alice', model_id='')
    all_models['poison'] = [9.0, 9.0]  # Mutating returned dict must not pollute cache
    assert 'poison' not in store.get_paper_vectors('p1', 'alice', model_id='')

    # Updating one model must invalidate both model-specific and all-model ('') keys
    store.store_paper_vectors('p1', 'alice', {'p1': [0.0, 1.0]}, model_id='m1')
    assert list(store.get_paper_vectors('p1', 'alice', model_id='')['p1']) == [0.0, 1.0]

    # Malformed legacy vector in artifact_vectors is skipped so reindex repairs it
    with transaction() as conn:
        art = conn.execute("SELECT artifact_id FROM papers WHERE paper_id='p1'").fetchone()[0]
        conn.execute('UPDATE artifact_vectors SET embedding=? WHERE artifact_id=?', (b'corrupt-blob', art))
    store._vectors_cache.clear()
    assert store.get_paper_vectors('p1', 'alice', model_id='m1') == {}


@pytest.mark.asyncio
async def test_ingest_reports_actual_readiness_after_ssd_trim_and_throttled_ttl():
    req = _sample_request()
    with transaction() as conn:
        conn.execute('UPDATE artifact_cache_policy SET ssd_budget_bytes=0, ttl_seconds=600 WHERE id=1')
    resp = await ingest_paper(req, 'alice')
    assert resp.lexical_ready is False
    assert resp.index_status == 'indexing'

    with transaction() as conn:
        conn.execute('UPDATE artifact_cache_policy SET ssd_budget_bytes=1073741824, ttl_seconds=600 WHERE id=1')
    resp2 = await ingest_paper(req, 'alice')
    assert resp2.lexical_ready is True

    db = get_connection()
    before = db.execute('SELECT accessed_at, expires_at FROM paper_artifacts').fetchone()
    # Rapid read within 60s throttles access touch
    assert store.get_paper_status(resp2.paper_id, 'alice').lexical_ready is True
    mid = db.execute('SELECT accessed_at, expires_at FROM paper_artifacts').fetchone()
    assert mid['accessed_at'] == before['accessed_at']

    # Read after >=60s uses BEGIN IMMEDIATE and extends TTL
    with transaction() as conn:
        conn.execute('UPDATE paper_artifacts SET accessed_at=?', (time.time() - 120,))
    assert store.get_paper_status(resp2.paper_id, 'alice').lexical_ready is True
    after = db.execute('SELECT accessed_at, expires_at FROM paper_artifacts').fetchone()
    assert after['accessed_at'] > before['accessed_at']
    assert after['expires_at'] > before['expires_at']


def test_entitlement_fixes_campaign_conflict_pro_extend_canonical_and_redeem_throttle():
    _setup_billing()
    with transaction() as conn:
        for owner, email in [
            ('p1', 'User.One+a@proton.me'), ('p2', 'User.One+b@proton.me'),
            ('i1', 'alice+1@icloud.com'), ('i2', 'alice+2@icloud.com'),
            ('f1', 'bob+1@fastmail.com'), ('f2', 'bob+2@fastmail.com'),
            ('c1', 'carol+1@custom.org'), ('c2', 'carol+2@custom.org'),
        ]:
            conn.execute('INSERT INTO accounts(account_id,email,password_hash,full_name,phone,research_interests,verified,created_at) VALUES(?,?,?,?,?,?,1,?)',
                         (owner, email, '', 'R', '', 'AI', time.time()))
            entitlements.prepare_signup(conn, owner, email)

    assert entitlements.canonical_email('User.One+a@proton.me') == 'user.one@proton.me'
    assert entitlements.canonical_email('alice+1@icloud.com') == 'alice@icloud.com'
    assert entitlements.canonical_email('bob+1@fastmail.com') == 'bob@fastmail.com'
    assert entitlements.canonical_email('carol+1@custom.org') == 'carol+1@custom.org'

    with transaction() as conn:
        assert entitlements.claim_welcome(conn, 'p1')['credits'] == 500
        assert entitlements.claim_welcome(conn, 'p2') is None
        assert entitlements.claim_welcome(conn, 'i1')['credits'] == 500
        assert entitlements.claim_welcome(conn, 'i2') is None
        assert entitlements.claim_welcome(conn, 'f1')['credits'] == 500
        assert entitlements.claim_welcome(conn, 'f2') is None
        assert entitlements.claim_welcome(conn, 'c1')['credits'] == 500
        assert entitlements.claim_welcome(conn, 'c2')['credits'] == 500

    # Same admin POST duplicate gift code -> 409 rather than overwriting
    entitlements.save_campaign('admin-1', CampaignInput(name='First', code='DUPCODE', reward_credits=100))
    with pytest.raises(HTTPException) as exc:
        entitlements.save_campaign('admin-1', CampaignInput(name='Overwrite', code='DUPCODE', reward_credits=999))
    assert exc.value.status_code == 409

    # Pro days extends from max(now, existing_expiry), explicit expires_at is preserved, conflicting days+expires_at -> 422
    first = entitlements.grant_plan('admin-1', 'p1', GrantInput(source_type='pro', days=10, idempotency_key='pro-grant-1'))
    second = entitlements.grant_plan('admin-1', 'p1', GrantInput(source_type='pro', days=5, idempotency_key='pro-grant-2'))
    assert second['expires_at'] - first['expires_at'] == pytest.approx(5 * 86400, abs=2)

    explicit = time.time() + 1000
    adjusted = entitlements.grant_plan('admin-1', 'p1', GrantInput(source_type='pro', expires_at=explicit, idempotency_key='pro-grant-3'))
    assert adjusted['expires_at'] == pytest.approx(explicit, abs=1)

    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        GrantInput(source_type='pro', days=5, expires_at=time.time() + 5000, idempotency_key='pro-grant-4')
    with pytest.raises(HTTPException) as exc2:
        entitlements.grant_plan('admin-1', 'p1', SimpleNamespace(
            source_type='pro', credits=None, days=5, expires_at=time.time() + 5000,
            revenue_vnd=0, idempotency_key='pro-grant-4',
            model_dump=lambda: {'source_type': 'pro', 'days': 5},
        ))
    assert exc2.value.status_code == 422

    # Redeem throttling outside transaction
    for i in range(20):
        with pytest.raises(HTTPException) as r_exc:
            entitlements.redeem_code('p1', f'NOPE{i}', f'idem-throttle-{i}')
        assert r_exc.value.status_code == 400
    with pytest.raises(HTTPException) as t_exc:
        entitlements.redeem_code('p1', 'NOPE20', 'idem-throttle-20')
    assert t_exc.value.status_code == 429


@pytest.mark.asyncio
async def test_pre_call_mark_dispatched_cancel_and_double_cancel_no_fake_usage(monkeypatch, caplog):
    _setup_billing()
    credits.grant_credits('user', 5000, 'topup', 'grant-pre')
    monkeypatch.setattr(provider.httpx, 'AsyncClient', lambda **kw: pytest.fail('No HTTP client before entry'))
    c = provider.RetrievalClient(api_url='https://provider.test', api_key='k', owner_id='user', request_id='r-pre', mock=False)
    real_mark = credits.mark_dispatched

    # 1) Cancel BEFORE mark_dispatched DB commit -> release_hold, no usage row
    entered = threading.Event()
    proceed = threading.Event()
    def pre_commit_mark(*args, **kwargs):
        entered.set()
        proceed.wait(timeout=2)
        return real_mark(*args, **kwargs)
    monkeypatch.setattr(credits, 'mark_dispatched', pre_commit_mark)
    t1 = asyncio.create_task(c.get_embeddings(['alpha']))
    while not entered.is_set():
        await asyncio.sleep(0.005)
    t1.cancel()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await t1
    assert credits.wallet_summary('user')['held_credits'] == 0
    assert credits.wallet_summary('user')['available_credits'] == 5000
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status IN ('reserved','dispatched','uncertain')").fetchone()[0] == 0
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 0

    # 2) Cancel AFTER mark_dispatched DB commit + DOUBLE cancel while cleanup awaits thread -> settle_hold(0,0), no TypeError
    committed = threading.Event()
    release_thread = threading.Event()
    def post_commit_mark(*args, **kwargs):
        res = real_mark(*args, **kwargs)
        committed.set()
        release_thread.wait(timeout=2)
        return res
    monkeypatch.setattr(credits, 'mark_dispatched', post_commit_mark)
    t2 = asyncio.create_task(c.get_embeddings(['beta']))
    while not committed.is_set():
        await asyncio.sleep(0.005)
    t2.cancel()
    await asyncio.sleep(0)
    t2.cancel()  # Double cancellation while cleanup awaits mark_task
    with pytest.raises(asyncio.CancelledError):
        await t2
    release_thread.set()
    for _ in range(40):
        if credits.wallet_summary('user')['held_credits'] == 0:
            break
        await asyncio.sleep(0.01)

    assert credits.wallet_summary('user')['held_credits'] == 0
    assert credits.wallet_summary('user')['available_credits'] == 5000
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status IN ('reserved','dispatched','uncertain')").fetchone()[0] == 0
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status='settled' AND charged_microrc=0").fetchone()[0] == 1
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 0

    # 3) DB failure during pre-call cleanup is logged instead of silently swallowed
    def failing_settle(*args, **kwargs):
        raise RuntimeError('db cleanup failure')
    monkeypatch.setattr(credits, 'settle_hold', failing_settle)
    committed.clear()
    release_thread.clear()
    with caplog.at_level('ERROR', logger=provider.__name__):
        t3 = asyncio.create_task(c.get_embeddings(['gamma']))
        while not committed.is_set():
            await asyncio.sleep(0.005)
        t3.cancel()
        release_thread.set()
        with pytest.raises(asyncio.CancelledError):
            await t3
    assert 'Failed to clean up pre-call hold' in caplog.text
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status='dispatched'").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_post_entry_http_cancellation_remains_uncertain(monkeypatch):
    _setup_billing()
    credits.grant_credits('user', 5000, 'topup', 'grant-post')
    http_entered = asyncio.Event()

    class HangingHttpClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            http_entered.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(provider.httpx, 'AsyncClient', lambda **kw: HangingHttpClient())
    c = provider.RetrievalClient(api_url='https://provider.test', api_key='k', owner_id='user', request_id='r-post', mock=False)
    task = asyncio.create_task(c.get_embeddings(['hanging']))
    await http_entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert credits.wallet_summary('user')['held_credits'] > 0
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status='uncertain'").fetchone()[0] == 1
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('use_stream', [False, True])
async def test_llm_post_entry_cancellation_preserves_billing_and_uncertain_usage(monkeypatch, use_stream):
    from backend.app.telemetry.usage import record_router_attempts

    _setup_billing()
    credits.grant_credits('user', 5000, 'topup', 'grant-llm-post')
    http_entered = asyncio.Event()

    class HangingStream:
        async def __aenter__(self):
            http_entered.set()
            await asyncio.Event().wait()

        async def __aexit__(self, *args): pass

    class HangingHttpClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass

        async def post(self, url, **kwargs):
            http_entered.set()
            await asyncio.Event().wait()

        def stream(self, *args, **kwargs):
            return HangingStream()

    monkeypatch.setattr(provider.httpx, 'AsyncClient', lambda **kw: HangingHttpClient())
    gateway = provider.LLMClient(api_url='https://provider.test', api_key='k', mock=False)
    gateway.owner_id, gateway.request_id = 'user', 'req-llm-post'
    router = ModelRouter()
    messages = [{'role': 'user', 'content': 'Explain attention.'}]
    stage = 'stream' if use_stream else 'draft0'
    coro = (
        stream_bounded(router, gateway, messages, time.monotonic() + 10, stage=stage, output_token_cap=256)
        if use_stream else
        generate_bounded(router, gateway, messages, None, time.monotonic() + 10, stage=stage, output_token_cap=256)
    )
    task = asyncio.create_task(coro)
    await asyncio.wait_for(http_entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    attempt = router.attempts[-1]
    assert attempt.admission_denied is False
    assert attempt.error_type == 'cancelled'
    assert attempt.input_tokens > 0 and attempt.output_tokens == 256
    assert attempt.usage_estimated is True and router.usage_estimated is True
    hold = get_connection().execute('SELECT * FROM credit_holds').fetchone()
    assert hold['status'] == 'uncertain'
    assert attempt.billing_attempt_id == hold['hold_id']
    assert credits.wallet_summary('user')['held_credits'] > 0
    usage = get_connection().execute('SELECT * FROM usage_ledger').fetchall()
    assert len(usage) == 1
    assert usage[0]['billing_attempt_id'] == hold['hold_id']
    assert usage[0]['input_tokens'] >= attempt.input_tokens
    assert usage[0]['output_tokens'] == attempt.output_tokens
    assert usage[0]['usage_is_estimated'] == 1

    # The adapter already recorded the physical attempt; router persistence must skip it.
    for _ in range(2):
        record_router_attempts('user', None, 'req-llm-post', stage, router.attempts)
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 1


@pytest.mark.asyncio
async def test_retrieve_evicted_empty_chunks_returns_409_without_consuming_semantic_quota(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from backend.app.core.limits import get_remaining_quotas
    from backend.app.core.schemas import PaperStatusResponse
    from backend.app.main import app
    from backend.app.routes import retrieve as retrieve_route

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        headers = {'Authorization': 'Bearer quota-evict-user'}
        ingest_res = await client.post('/api/v1/papers/ingest', json={
            'title': 'Evicted Paper',
            'arxiv_id': '2402.00009',
            'version': 'v1',
            'canonical_url': 'https://arxiv.org/html/2402.00009v1',
            'parser_version': '1.0.0',
            'sections': [{'id': 'S1', 'heading': 'Sec', 'path': 'Sec', 'order': 0}],
            'paragraphs': [{'id': 'p1', 'section_id': 'S1', 'section_path': 'Sec', 'order': 0, 'text': 'Usable passage content.', 'locator': {'element_id': 'p1'}}],
        }, headers=headers)
        assert ingest_res.status_code == 200
        paper_id = ingest_res.json()['paper_id']

        before_quota = get_remaining_quotas('quota-evict-user')['semantic_retrievals']
        monkeypatch.setattr(retrieve_route, 'get_paper_status', lambda pid, uid, db_path=None: PaperStatusResponse(
            paper_id=pid, title='Evicted Paper', arxiv_id='2402.00009', version='v1', lexical_ready=True, semantic_ready=False))
        monkeypatch.setattr(retrieve_route, 'get_paper_chunks', lambda pid, uid, db_path=None: [])
        monkeypatch.setattr(retrieve_route, 'get_bm25_index', lambda pid, uid, db_path=None: None)
        async def forbid_hybrid(*args, **kwargs):
            raise AssertionError('retrieve_hybrid must not run on empty chunks')
        monkeypatch.setattr(retrieve_route, 'retrieve_hybrid', forbid_hybrid)

        res = await client.post('/api/v1/retrieve', json={
            'request_id': 'req_evicted_1',
            'paper_id': paper_id,
            'question': 'What does it show?',
            'top_k': 3,
            'mode': 'B3',
        }, headers=headers)
        assert res.status_code == 409
        assert get_remaining_quotas('quota-evict-user')['semantic_retrievals'] == before_quota


@pytest.mark.asyncio
@pytest.mark.parametrize('use_stream', [False, True])
async def test_llm_pre_call_cancel_and_timeout_record_zero_usage_and_chat_tokens(monkeypatch, use_stream):
    from backend.app.agent.runs import settle_run_usage
    from backend.app.telemetry.usage import record_router_attempts

    _setup_billing()
    credits.grant_credits('user', 5000, 'topup', 'grant-llm-pre')
    monkeypatch.setattr(provider.httpx, 'AsyncClient', lambda **kw: pytest.fail('No HTTP client before entry'))

    with transaction() as conn:
        conn.execute("INSERT INTO papers(paper_id,owner_id,arxiv_id,version,canonical_url,title,content_hash,parser_version,created_at,updated_at) VALUES('p1','user','2402.00001','v1','https://arxiv.org/abs/2402.00001v1','T','h','1.0','now','now')")
        conn.execute("INSERT INTO conversations(chat_id,owner_id,paper_id) VALUES('chat1','user','p1')")
        conn.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,chat_id) VALUES('run1','user','p1','req1','fp','running','now','now','now','chat1')")

    real_mark = credits.mark_dispatched
    entered = threading.Event()
    proceed = threading.Event()

    def blocked_mark(*args, **kwargs):
        entered.set()
        proceed.wait(timeout=2)
        return real_mark(*args, **kwargs)

    monkeypatch.setattr(credits, 'mark_dispatched', blocked_mark)

    gateway = provider.LLMClient(api_url='https://provider.test', api_key='k', mock=False)
    gateway.owner_id, gateway.request_id, gateway.run_id = 'user', 'req1', 'run1'
    router = ModelRouter()
    messages = [{'role': 'user', 'content': 'Explain attention.'}]

    # 1) Explicit cancellation while mark_dispatched thread is blocked before HTTP
    coro = (
        stream_bounded(router, gateway, messages, time.monotonic() + 10, stage='stream')
        if use_stream else
        generate_bounded(router, gateway, messages, None, time.monotonic() + 10, stage='draft0')
    )
    task = asyncio.create_task(coro)
    while not entered.is_set():
        await asyncio.sleep(0.005)
    task.cancel()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    att = router.attempts[-1]
    assert att.admission_denied is True
    assert att.error_type == 'budget_or_cancelled'
    assert att.billing_attempt_id is None
    assert att.input_tokens == 0 and att.output_tokens == 0
    assert att.usage_estimated is False and router.usage_estimated is False

    record_router_attempts('user', 'run1', 'req1', 'stream' if use_stream else 'draft0', router.attempts)
    settle_run_usage('run1', 'user', router)
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 0
    assert get_connection().execute("SELECT tokens_used FROM conversations WHERE chat_id='chat1'").fetchone()[0] == 0
    assert credits.wallet_summary('user')['held_credits'] == 0
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status IN ('reserved','dispatched','uncertain')").fetchone()[0] == 0

    # 2) Deadline TimeoutError while mark_dispatched is blocked before HTTP
    entered.clear()
    proceed.clear()
    gateway.request_id = 'req2'
    router2 = ModelRouter()
    deadline = time.monotonic() + 0.05
    with pytest.raises(TimeoutError):
        if use_stream:
            await stream_bounded(router2, gateway, messages, deadline, stage='stream')
        else:
            await generate_bounded(router2, gateway, messages, None, deadline, stage='draft0')
    proceed.set()
    for _ in range(40):
        if credits.wallet_summary('user')['held_credits'] == 0:
            break
        await asyncio.sleep(0.01)

    att2 = router2.attempts[-1]
    assert att2.admission_denied is True
    assert att2.error_type == 'budget_or_cancelled'
    assert att2.billing_attempt_id is None
    assert att2.input_tokens == 0 and att2.output_tokens == 0
    assert att2.usage_estimated is False and router2.usage_estimated is False

    record_router_attempts('user', 'run1', 'req2', 'stream' if use_stream else 'draft0', router2.attempts)
    settle_run_usage('run1', 'user', router2)
    assert get_connection().execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 0
    assert get_connection().execute("SELECT tokens_used FROM conversations WHERE chat_id='chat1'").fetchone()[0] == 0
    assert credits.wallet_summary('user')['held_credits'] == 0
    assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status IN ('reserved','dispatched','uncertain')").fetchone()[0] == 0


def test_error_normalization_accepts_strings_and_wrapped_denials():
    from backend.app.agent.model_router import normalize_provider_error, _billing_attempt_id
    assert normalize_provider_error('upstream returned 429') == 'rate_limit_429'
    assert normalize_provider_error('endpoint returned 404') == 'endpoint_not_found'
    assert _billing_attempt_id('plain error') is None
    denied = RuntimeError('cancelled before HTTP')
    denied.admission_denied = True
    wrapped = TimeoutError()
    wrapped.__cause__ = denied
    assert normalize_provider_error(wrapped) == 'budget_or_cancelled'


@pytest.mark.asyncio
async def test_embedding_track_operation_uses_token_bounds_and_preserves_admission_denials(monkeypatch):
    from fastapi import HTTPException
    from backend.app.agent.self_healing import _find_admission_denial
    import backend.app.credits as credits_mod
    from backend.app.core.public import public_payload
    from backend.app.providers.client import RetrievalClient

    # 1) Token-scale bound for large embedding batch (~200KB) stays well under 100k tokens
    captured_bounds = []

    def fake_reserve(owner_id, operation_key, model, input_bound, output_bound, **kwargs):
        captured_bounds.append((model, input_bound, output_bound))
        return {'hold_id': 'hold-1'}

    monkeypatch.setattr(credits_mod, 'reserve_hold', fake_reserve)
    monkeypatch.setattr(credits_mod, 'mark_dispatched', lambda *a, **k: True)
    monkeypatch.setattr(credits_mod, 'release_hold', lambda *a, **k: None)
    monkeypatch.setattr(credits_mod, 'settle_hold', lambda *a, **k: None)

    rc = RetrievalClient(api_url='http://mock', api_key='k', owner_id='acct_test')
    rc.mock = False

    async def fake_embed(self, texts, prefix='passage: ', mock=None):
        return [[0.0] * 1024 for _ in texts]

    # Stop right after admission check inside track_operation by raising sentinel or mocking HTTP

    class _FakeResp:
        def raise_for_status(self): pass
        def json(self):
            return {'usage': {'prompt_tokens': 42000}, 'data': [{'index': 0, 'embedding': [0.1] * 1024}]}

    class _FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return _FakeResp()

    import backend.app.providers.client as client_mod
    monkeypatch.setattr(client_mod, '_provider_http_client', lambda *a, **k: _FakeClient())
    import backend.app.telemetry.usage as usage_mod
    monkeypatch.setattr(usage_mod, 'record_usage', lambda **k: None)

    big_text = 'token ' * 35000  # ~210 KB
    vecs = await rc.get_embeddings([big_text], mock=False)
    assert len(vecs) == 1
    assert captured_bounds
    _, bound, out_bound = captured_bounds[0]
    assert out_bound == 0
    assert bound < 100_000

    # 2) Public payload preserves safe admission denial message while still redacting secrets
    safe = public_payload({'error': 'Insufficient Credits.', 'error_message': 'The current request exceeds available credits.', 'retrieval_fallback_reason': 'internal.provider failure'})
    assert safe['error_message'] == 'The current request exceeds available credits.'
    assert safe['retrieval_fallback_reason'] == 'The request could not be completed. Please try again.'
    secret = public_payload({'error_message': 'Traceback sk-1234567890 leaked'})
    assert 'sk-1234567890' not in secret['error_message']

    # 3) ExceptionGroup with HTTPException(429) surfaces via _find_admission_denial
    exc = HTTPException(status_code=429, detail={'code': 'INSUFFICIENT_CREDITS', 'message': 'No credits'})
    eg = ExceptionGroup('taskgroup', [exc])
    found = _find_admission_denial(eg)
    assert found is exc
