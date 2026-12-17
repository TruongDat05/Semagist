import asyncio
import json
import pytest


def test_bounded_sse_and_public_boundary():
    from backend.app.agent.runs import publish_run_event,register_run_listener,unregister_run_listener,_run_event_history
    from backend.app.core.db import transaction
    from backend.app.core.runtime import DEFAULTS
    with transaction() as conn:
        conn.execute('UPDATE runtime_settings SET value=? WHERE id=1',(json.dumps(DEFAULTS | {'sse_queue_size':8,'sse_history_size':8}),))
    q,_ = register_run_listener('owner','bounded')
    for i in range(30):
        publish_run_event('owner','bounded',{'type':'activity','state':'x','model':'secret-model','provider':'private','message':'working','index':i})
    assert q.qsize() <= 8
    assert len(_run_event_history['owner','bounded']) <= 8
    assert all('model' not in event and 'provider' not in event for event in _run_event_history['owner','bounded'])
    assert any(q.get_nowait()['type']=='resync' for _ in range(q.qsize()))
    unregister_run_listener('owner','bounded',q)
    _run_event_history.clear()


def test_wal_backup_and_portable_resources(tmp_path):
    from backend.app.core.db import backup_database,get_connection
    from backend.app.core.runtime import resources
    import sqlite3
    dest = tmp_path/'backup.sqlite3'
    backup_database(str(dest))
    with sqlite3.connect(dest) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    assert get_connection().execute('PRAGMA busy_timeout').fetchone()[0]==8000
    assert resources()['rss_bytes'] > 0


def test_new_thread_connection_skips_redundant_init_and_detects_new_migration(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.core import db as db_mod
    from backend.app.core.config import get_settings

    db_path = str(tmp_path / 'threaded.db')
    monkeypatch.setenv('DB_PATH', db_path)
    get_settings.cache_clear()
    db_mod.init_db(db_path)

    with db_mod.transaction(db_path) as conn:
        conn.execute(
            "INSERT INTO accounts(account_id,email,password_hash,full_name,phone,research_interests,verified,created_at) "
            "VALUES('acct_1','a@example.org','','A','','ml',1,1.0)"
        )

    init_calls = []
    original_init = db_mod.init_db

    def tracked_init(path=None):
        init_calls.append(path)
        return original_init(path)

    monkeypatch.setattr(db_mod, 'init_db', tracked_init)
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(lambda _: db_mod.get_connection(db_path).execute('SELECT COUNT(*) FROM accounts').fetchone()[0], range(2)))
    assert init_calls == []

    # Removing a migration row simulates an upgrade with a newly introduced migration.
    with db_mod.transaction(db_path) as conn:
        conn.execute("DELETE FROM schema_migrations WHERE name='phase4_runtime_v1'")

    monkeypatch.setattr(db_mod, 'init_db', original_init)
    applied = []
    new_conn = db_mod.sqlite3.connect(db_path, timeout=8.0, check_same_thread=False)
    try:
        assert db_mod._needs_init(new_conn) is True
    finally:
        new_conn.close()

    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(lambda: db_mod.get_connection(db_path)).result()
    row = db_mod.get_connection(db_path).execute("SELECT backup_path FROM schema_migrations WHERE name='phase4_runtime_v1'").fetchone()
    assert row is not None and row['backup_path']
    assert (tmp_path / '.semagist-backups').exists()


@pytest.mark.asyncio
async def test_graceful_shutdown_calls_shutdown_cache(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.cache import runtime as cache_runtime
    from backend.app.main import app

    called = []
    original_shutdown = cache_runtime.shutdown_cache

    async def tracked_shutdown():
        called.append(True)
        await original_shutdown()

    monkeypatch.setattr(cache_runtime, 'shutdown_cache', tracked_shutdown)
    from backend.app.core.db import transaction
    with transaction() as conn:
        conn.execute('UPDATE artifact_cache_policy SET ram_budget_bytes=16777216,ttl_seconds=600 WHERE id=1')
    monkeypatch.setattr(cache_runtime.pool, 'budget', 2147483648)
    monkeypatch.setattr(cache_runtime.pool, 'ttl', 604800)
    with TestClient(app) as client:
        assert client.get('/api/v1/health').status_code == 200
        assert cache_runtime.pool.budget == 16777216 and cache_runtime.pool.ttl == 600
    assert called == [True]


@pytest.mark.asyncio
async def test_sse_reconnect_recovers_durable_blocks_without_draft_leakage_and_sanitizes_retrieve(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from backend.app.agent import runs
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.db import transaction
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput
    from backend.app.main import app
    from backend.app.providers.client import RetrievalClient
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.user_state import conversation_detail, profile

    latex_text = r'Scaled attention uses \(\frac{QK^T}{\sqrt{d_k}}\) on chat model-style benchmarks.'
    paper_req = PaperIngestRequest(
        title='Latex Paper',
        arxiv_id='2401.77777',
        version='v1',
        canonical_url='https://arxiv.org/html/2401.77777v1',
        sections=[SectionInput(id='S1', heading='Method', path='Method', order=0)],
        paragraphs=[ParagraphInput(id='S1.p1', section_id='S1', section_path='Method', order=0, text=latex_text)],
    )
    chunks = chunk_paper(paper_req.paragraphs, paper_id='paper_sse')
    store_paper_and_chunks('paper_sse', 'owner_sse', paper_req, 'hash_sse', chunks)

    # Draft deltas never enter reconnect history, while durable verified answer_blocks survive resync/reconnect.
    runs.publish_run_event('owner_sse', 'run_sse', {'type': 'delta', 'delta': 'UNVERIFIED DRAFT', 'text': 'UNVERIFIED DRAFT'})
    assert runs._run_event_history[('owner_sse', 'run_sse')] == []

    with transaction() as conn:
        conn.execute("INSERT INTO conversations(chat_id, owner_id, paper_id) VALUES('chat_sse', 'owner_sse', 'paper_sse')")
        conn.execute(
            """INSERT INTO runs(run_id, owner_id, paper_id, request_id, request_fingerprint, status,
               retrieval_fallback_reason, serving_model, fallback_reason, answer_blocks, evidence_ids,
               error_message, created_at, updated_at, deadline, chat_id, question)
               VALUES('run_sse', 'owner_sse', 'paper_sse', 'req_sse', 'fp', 'completed',
               'https://internal.provider/fail', 'chat-model', 'upstream 500', ?, ?, NULL,
               '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:01+00:00', '2026-12-01T00:05:00+00:00', 'chat_sse', 'Explain formula')""",
            (
                json.dumps([{'text': latex_text, 'evidence_ids': ['S1.p1'], 'kind': 'finding'}]),
                json.dumps([{'passage_id': 'S1.p1', 'parent_passage_id': 'S1.p1', 'rank': 1, 'score': 1.0,
                             'section_heading': 'Method', 'section_path': 'Method', 'text': latex_text,
                             'locator': {'element_id': 'S1.p1'}}]),
            ),
        )
        conn.execute("INSERT INTO identities(provider, subject, owner_id, display_name) VALUES('google', 'sub_1', 'owner_sse', 'Dr. Researcher')")

    # OAuth provider identity UX preserved.
    assert profile('owner_sse')['identities'] == [{'provider': 'google', 'display_name': 'Dr. Researcher'}]

    # Queue overflow -> resync recovers durable completed answer blocks with LaTeX intact and no serving_model.
    q, _ = runs.register_run_listener('owner_sse', 'run_sse')
    with transaction() as conn:
        conn.execute("UPDATE runs SET status='running', answer_blocks=NULL WHERE run_id='run_sse'")
    for i in range(200):
        runs.publish_run_event('owner_sse', 'run_sse', {'type': 'delta', 'delta': 'DRAFT', 'text': f'DRAFT {i}'})
    with transaction() as conn:
        conn.execute(
            "UPDATE runs SET status='completed', answer_blocks=? WHERE run_id='run_sse'",
            (json.dumps([{'text': latex_text, 'evidence_ids': ['S1.p1'], 'kind': 'finding'}]),),
        )
    assert any(q.get_nowait()['type'] == 'resync' for _ in range(q.qsize()))
    runs.unregister_run_listener('owner_sse', 'run_sse', q)
    runs._run_event_history.clear()

    async def broken_embed(self, *args, **kwargs):
        raise RuntimeError('https://internal.provider/v1/embeddings 401 secret-key')

    monkeypatch.setattr(RetrievalClient, 'get_embeddings', broken_embed)

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        headers = {'Authorization': 'Bearer owner_sse'}
        sse = await client.get('/api/v1/agent/runs/run_sse/events', headers=headers)
        assert sse.status_code == 200
        assert 'UNVERIFIED DRAFT' not in sse.text
        assert 'chat-model' not in sse.text
        assert 'internal.provider' not in sse.text
        done_payload = json.loads(sse.text.removeprefix('data: ').strip())
        assert done_payload['answer_blocks'][0]['text'] == latex_text

        ret = await client.post('/api/v1/retrieve', json={
            'request_id': 'ret_san', 'paper_id': 'paper_sse', 'question': 'attention formula', 'mode': 'B2'
        }, headers=headers)
        assert ret.status_code == 200
        rdata = ret.json()
        assert rdata['provider_operations'] == []
        assert 'internal.provider' not in (rdata['fallback_reason'] or '')
        assert 'secret-key' not in (rdata['fallback_reason'] or '')
        assert latex_text in rdata['evidence'][0]['text']

    hist = conversation_detail('owner_sse', 'chat_sse')
    assert hist['messages'][-1]['answerBlocks'][0]['text'] == latex_text


@pytest.mark.asyncio
async def test_run_admission_concurrency_race_enforces_limit_without_wasting_quota():
    from backend.app.agent import runs
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.db import get_connection, transaction
    from backend.app.core.limits import get_remaining_quotas
    from backend.app.core.runtime import DEFAULTS
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput
    from backend.app.retrieval.chunking import chunk_paper

    paper_req = PaperIngestRequest(
        title='Concurrency Paper',
        arxiv_id='2401.88888',
        version='v1',
        canonical_url='https://arxiv.org/html/2401.88888v1',
        sections=[SectionInput(id='S1', heading='Intro', path='Intro', order=0)],
        paragraphs=[ParagraphInput(id='S1.p1', section_id='S1', section_path='Intro', order=0, text='Concurrent admission test.')],
    )
    store_paper_and_chunks('paper_race', 'owner_race', paper_req, 'hash_race', chunk_paper(paper_req.paragraphs, paper_id='paper_race'))
    with transaction() as conn:
        conn.execute('UPDATE runtime_settings SET value=? WHERE id=1', (json.dumps(DEFAULTS | {'max_runs_per_user': 1}),))

    results = await asyncio.gather(
        runs.create_or_get_run(AgentRunRequest(request_id='race_1', paper_id='paper_race', question='First?'), 'owner_race'),
        runs.create_or_get_run(AgentRunRequest(request_id='race_2', paper_id='paper_race', question='Second?'), 'owner_race'),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, Exception)]
    assert len(successes) == 1
    assert len(failures) == 1 and failures[0].status_code == 429
    assert get_remaining_quotas('owner_race')['agent_turns'] == 4

    run_id = successes[0][0].run_id
    runs.cancel_run(run_id, 'owner_race')
    task = runs._active_run_tasks.get(('owner_race', run_id))
    if task:
        await asyncio.gather(task, return_exceptions=True)


def test_partial_operations_merge_and_finance_distinctions(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.core.admin_bootstrap import bootstrap_super_admin
    from backend.tests.conftest import TEST_ADMIN_EMAIL
    from backend.app.core.config import get_settings
    from backend.app.core.db import get_connection, transaction
    from backend.app.credits import grant_credits, reserve_hold
    from backend.app.main import app
    from backend.app.routes.accounts import issue_session
    from backend.app.telemetry.usage import record_usage

    monkeypatch.setenv('ADMIN_INITIAL_PASSWORD', 'SuperAdminInit!2026')
    monkeypatch.setenv('AUTH_REQUIRED', 'true')
    get_settings.cache_clear()
    bootstrap_super_admin()
    with transaction() as conn:
        admin_id = conn.execute('SELECT account_id FROM accounts WHERE email=?', (TEST_ADMIN_EMAIL,)).fetchone()[0]
        conn.execute('UPDATE account_governance SET must_change_password=0 WHERE account_id=?', (admin_id,))
        token = issue_session(conn, admin_id)
        conn.execute(
            "INSERT INTO accounts(account_id,email,password_hash,full_name,phone,research_interests,verified,created_at) "
            "VALUES('user_fin','fin@example.org','','Fin','','ml',1,1.0)"
        )
        conn.execute(
            "INSERT INTO credit_campaigns(campaign_id,name,kind,code,reward_credits,credit_lifetime_days,max_redemptions,budget_credits,created_at,updated_at) "
            "VALUES('camp_fin','Spring Promo','promo','SPRING',500,30,10,5000,0,0)"
        )

    headers = {'Authorization': f'Bearer {token}'}
    with TestClient(app) as client:
        # First set custom runtime + cache values.
        res1 = client.put('/api/v1/admin/operations', headers=headers, json={
            'runtime': {'max_active_runs': 16, 'sse_queue_size': 64},
            'cache': {'ttl_seconds': 3600},
        })
        assert res1.status_code == 200
        # Partial update on a single field must preserve previously customized fields.
        res2 = client.put('/api/v1/admin/operations', headers=headers, json={
            'runtime': {'max_runs_per_user': 5},
            'cache': {'ram_budget_bytes': 64 * 1024 * 1024},
        })
        assert res2.status_code == 200
        ops = res2.json()
        assert ops['runtime']['max_active_runs'] == 16
        assert ops['runtime']['sse_queue_size'] == 64
        assert ops['runtime']['max_runs_per_user'] == 5
        assert ops['cache']['ttl_seconds'] == 3600
        assert ops['cache']['ram_budget_bytes'] == 64 * 1024 * 1024

        grant_credits('user_fin', 100, 'promo', 'fin-promo', campaign_id='camp_fin', revenue_vnd=0)
        grant_credits('user_fin', 200, 'topup', 'fin-topup', revenue_vnd=50000)
        hold = reserve_hold('user_fin', 'fin-op', 'chat-model', 1000, 1000)
        record_usage('user_fin', 'draft0', 'default', 'chat-model', 1000, 1000,
                     idempotency_key='funded:' + hold['hold_id'], billing_attempt_id=hold['hold_id'], auto_price=True)
        record_usage('user_fin', 'legacy', 'default', 'chat-model', 100, 50, cost_usd=0.25,
                     usage_is_estimated=False, idempotency_key='exact-billed')

        fin = client.get('/api/v1/admin/operations/finance', headers=headers)
        assert fin.status_code == 200
        data = fin.json()
        assert data['revenue_vnd'] == 50000
        assert data['provider_billed_cost_usd'] == pytest.approx(0.25)
        assert data['estimated_api_cost_usd'] == pytest.approx(0.00365)
        assert data['actual_api_cost_usd'] == pytest.approx(0.25365)
        assert data['service_charge_usd'] == pytest.approx(0.0146)
        assert data['estimated_cost_attempts'] == 1
        assert len(data['campaign_allocations']) == 1
        assert data['campaign_allocations'][0]['campaign_id'] == 'camp_fin'
        assert data['campaign_allocations'][0]['actual_api_cost_usd'] == pytest.approx(0.00365)


@pytest.mark.asyncio
async def test_retrieve_request_id_idempotency_singleflight_conflict_and_settle_admission_denied(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from backend.app.agent import runs
    from backend.app.agent.model_router import AttemptRecord, ModelRouter
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.db import get_connection, transaction
    from backend.app.core.limits import get_remaining_quotas
    from backend.app.core.schemas import EvidenceItem, EvidenceResult, PaperIngestRequest, ParagraphInput, SectionInput, SourceLocation
    from backend.app.main import app
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.routes import retrieve as retrieve_route

    paper_req = PaperIngestRequest(
        title='Idempotent Retrieve Paper',
        arxiv_id='2401.66666',
        version='v1',
        canonical_url='https://arxiv.org/html/2401.66666v1',
        sections=[SectionInput(id='S1', heading='Intro', path='Intro', order=0)],
        paragraphs=[ParagraphInput(id='S1.p1', section_id='S1', section_path='Intro', order=0, text='Retrieval idempotency body.')],
    )
    store_paper_and_chunks('paper_idem', 'owner_idem', paper_req, 'hash_idem', chunk_paper(paper_req.paragraphs, paper_id='paper_idem'))

    calls = 0
    entered = asyncio.Event()
    release = asyncio.Event()

    async def fake_retrieve_hybrid(**kwargs):
        nonlocal calls
        calls += 1
        if kwargs['mode'] == 'B2':
            entered.set()
            await release.wait()
        return EvidenceResult(
            request_id=kwargs['request_id'],
            paper_id=kwargs['paper_id'],
            status='ok',
            retrieval_mode=kwargs['mode'],
            evidence=[EvidenceItem(
                passage_id='S1.p1', parent_passage_id='S1.p1', rank=1, score=1.0,
                section_heading='Intro', section_path='Intro', text='Retrieval idempotency body.',
                locator=SourceLocation(element_id='S1.p1'),
            )],
            provider_operations=[{'model': 'secret-embed'}],
        )

    monkeypatch.setattr(retrieve_route, 'retrieve_hybrid', fake_retrieve_hybrid)

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        headers = {'Authorization': 'Bearer owner_idem'}
        b2_payload = {'request_id': 'ret_b2_1', 'paper_id': 'paper_idem', 'question': 'idempotency', 'mode': 'B2'}
        t1 = asyncio.create_task(client.post('/api/v1/retrieve', json=b2_payload, headers=headers))
        await entered.wait()
        t2 = asyncio.create_task(client.post('/api/v1/retrieve', json=b2_payload, headers=headers))
        conflict_inflight = await client.post(
            '/api/v1/retrieve',
            json={**b2_payload, 'question': 'different question'},
            headers=headers,
        )
        assert conflict_inflight.status_code == 409
        release.set()
        r1, r2 = await asyncio.gather(t1, t2)
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json() == r2.json()
        assert calls == 1
        assert get_remaining_quotas('owner_idem')['semantic_retrievals'] == 19

        # Durable replay does not re-execute retrieval or consume quota again.
        replay = await client.post('/api/v1/retrieve', json=b2_payload, headers=headers)
        assert replay.status_code == 200
        assert replay.json() == r1.json()
        assert calls == 1
        assert get_remaining_quotas('owner_idem')['semantic_retrievals'] == 19

        # Same request_id with different payload conflicts even after completion.
        conflict_done = await client.post(
            '/api/v1/retrieve',
            json={**b2_payload, 'mode': 'B3'},
            headers=headers,
        )
        assert conflict_done.status_code == 409

        # B1 remains free lexical and still deduplicates on request_id.
        b1_payload = {'request_id': 'ret_b1_1', 'paper_id': 'paper_idem', 'question': 'lexical', 'mode': 'B1'}
        b1_res = await client.post('/api/v1/retrieve', json=b1_payload, headers=headers)
        assert b1_res.status_code == 200
        assert calls == 2
        assert get_remaining_quotas('owner_idem')['semantic_retrievals'] == 19
        b1_replay = await client.post('/api/v1/retrieve', json=b1_payload, headers=headers)
        assert b1_replay.status_code == 200
        assert calls == 2

        # Simultaneous conflicting payloads via asyncio.gather -> ONE upstream call + 409.
        entered.clear()
        release.clear()
        calls_before_gather = calls
        gather_p1 = {'request_id': 'ret_gather_race', 'paper_id': 'paper_idem', 'question': 'race one', 'mode': 'B2'}
        gather_p2 = {'request_id': 'ret_gather_race', 'paper_id': 'paper_idem', 'question': 'race two', 'mode': 'B2'}
        g1_task = asyncio.create_task(client.post('/api/v1/retrieve', json=gather_p1, headers=headers))
        g2_task = asyncio.create_task(client.post('/api/v1/retrieve', json=gather_p2, headers=headers))
        await entered.wait()
        release.set()
        g1_res, g2_res = await asyncio.gather(g1_task, g2_task)
        assert sorted([g1_res.status_code, g2_res.status_code]) == [200, 409]
        assert calls == calls_before_gather + 1

        # TTL/SSD tombstoning retains request key/fingerprint, rejects replay with 409, and never re-executes.
        from backend.app.cache import paper_store
        assert paper_store.cache_metrics()['ssd_bytes'] > 0
        with transaction() as conn:
            conn.execute(
                "INSERT INTO annotations(annotation_id,owner_id,paper_key,kind,created_at,updated_at) "
                "VALUES('ann_keep','owner_idem','2401.66666v1','highlight','2026-12-01','2026-12-01')"
            )
            conn.execute(
                "UPDATE retrieval_requests SET created_at='2020-01-01T00:00:00+00:00' "
                "WHERE owner_id='owner_idem' AND request_id='ret_b2_1'"
            )
        paper_store.purge_derived_artifacts()
        tomb_row = get_connection().execute(
            "SELECT request_fingerprint, response_json FROM retrieval_requests WHERE owner_id='owner_idem' AND request_id='ret_b2_1'"
        ).fetchone()
        assert tomb_row is not None and tomb_row['request_fingerprint'] and tomb_row['response_json'] == ''
        assert get_connection().execute("SELECT COUNT(*) FROM annotations WHERE annotation_id='ann_keep'").fetchone()[0] == 1
        calls_before_expired = calls
        expired_replay = await client.post('/api/v1/retrieve', json=b2_payload, headers=headers)
        assert expired_replay.status_code == 409
        assert 'new request ID' in expired_replay.json()['detail']
        assert calls == calls_before_expired

        # Cached replay revalidates paper existence after explicit paper deletion.
        assert paper_store.delete_paper('paper_idem', 'owner_idem') is True
        deleted_replay = await client.post('/api/v1/retrieve', json=b1_payload, headers=headers)
        assert deleted_replay.status_code == 404
        assert calls == calls_before_expired

    # settle_run_usage ignores admission_denied attempts.
    store_paper_and_chunks('paper_idem', 'owner_idem', paper_req, 'hash_idem', chunk_paper(paper_req.paragraphs, paper_id='paper_idem'))
    with transaction() as conn:
        conn.execute("INSERT INTO conversations(chat_id, owner_id, paper_id) VALUES('chat_denied', 'owner_idem', 'paper_idem')")
        conn.execute(
            "INSERT INTO runs(run_id, owner_id, paper_id, request_id, request_fingerprint, status, created_at, updated_at, deadline, chat_id) "
            "VALUES('run_denied', 'owner_idem', 'paper_idem', 'req_denied', 'fp', 'failed', '2026-12-01', '2026-12-01', '2026-12-01', 'chat_denied')"
        )
    router = ModelRouter()
    router.usage_estimated = True
    router.attempts = [
        AttemptRecord(model='chat-model', input_tokens=500, output_tokens=200, usage_estimated=True, success=False, admission_denied=True),
        AttemptRecord(model='chat-model', input_tokens=120, output_tokens=30, usage_estimated=False, success=True, admission_denied=False),
    ]
    runs.settle_run_usage('run_denied', 'owner_idem', router)
    chat_state = runs.get_chat_state('chat_denied', 'owner_idem')
    assert chat_state['tokens_used'] == 150
    assert chat_state['usage_estimated'] is False
