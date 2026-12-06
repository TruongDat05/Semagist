"""Owner safety, verified sharing, codec/scoring and bounded concurrent indexing."""
import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

from backend.app.cache import paper_store as store
from backend.app.cache.runtime import DerivedCache, pool, singleflight
from backend.app.core.artifact_migration import VECTOR_MAGIC, decode_vector, encode_vector, migrate_artifacts
from backend.app.core.db import get_connection, transaction
from backend.app.core.schemas import PaperIngestRequest
from backend.app.ingest import compute_content_hash
from backend.app.retrieval.chunking import chunk_paper


def request():
    return PaperIngestRequest.model_validate({
        'title':'Artifact test','arxiv_id':'2401.12345','version':'v1',
        'canonical_url':'https://arxiv.org/html/2401.12345v1','parser_version':'web-html-1.1',
        'sections':[{'id':'s','heading':'Method','path':'Method','order':0}],
        'paragraphs':[{'id':'p','section_id':'s','section_path':'Method','order':0,
                       'text':'Attention uses query vectors and keys.','source_locator':{'element_id':'p'}}]})


def save(paper='paper',owner='alice',req=None,verified=False):
    req = req or request()
    chunks = chunk_paper(req.paragraphs,paper_id=paper)
    store.store_paper_and_chunks(paper,owner,req,compute_content_hash(req),chunks,
        verified_source=SimpleNamespace(ingest=req) if verified else None)
    return chunks


def personal_rows():
    conn = get_connection()
    return {table:[tuple(r) for r in conn.execute('SELECT * FROM '+table)]
            for table in ('conversations','memories','annotations','reading_states')}


def add_personal():
    with transaction() as conn:
        conn.execute("INSERT INTO conversations(chat_id,owner_id,paper_id) VALUES('chat','alice','paper')")
        conn.execute("""INSERT INTO memories(memory_id,owner_id,kind,text,paper_id,created_at,updated_at)
            VALUES('memory','alice','user_context','A personal note','paper','today','today')""")
        conn.execute("""INSERT INTO annotations(annotation_id,owner_id,paper_key,kind,created_at,updated_at)
            VALUES('annotation','alice','2401.12345v1','highlight','today','today')""")
        conn.execute("INSERT INTO reading_states(owner_id,paper_key,updated_at) VALUES('alice','2401.12345v1','today')")


def test_artifact_upsert_and_expiry_preserve_personal_data():
    save()
    add_personal()
    before = personal_rows()
    save()  # REPLACE used to delete conversations and paper-bound memories.
    assert personal_rows() == before
    store.store_paper_vectors('paper','alice',{'p':[1,0]},model_id='test')
    with transaction() as conn:
        conn.execute('UPDATE paper_artifacts SET expires_at=0')
    assert store.purge_derived_artifacts() == 1
    assert personal_rows() == before
    assert get_connection().execute('SELECT COUNT(*) FROM papers').fetchone()[0] == 1
    assert store.get_paper_chunks('paper','alice') == []
    assert not store.get_paper_status('paper','alice').lexical_ready
    save()
    assert personal_rows() == before
    assert store.get_paper_status('paper','alice').lexical_ready


def test_public_sharing_requires_exact_server_content_and_locators():
    req = request()
    save('alice-public','alice',req,True)
    save('bob-public','bob',req,True)
    save('client-only','eve',req,False)
    altered = req.model_copy(deep=True)
    altered.paragraphs[0].locator.element_id = 'poisoned-citation'
    assert compute_content_hash(req) != compute_content_hash(altered)
    store.store_paper_and_chunks('poison','mallory',altered,compute_content_hash(altered),
        chunk_paper(altered.paragraphs,paper_id='poison'),verified_source=SimpleNamespace(ingest=req))
    conn = get_connection()
    ids = dict(conn.execute('SELECT paper_id,artifact_id FROM papers'))
    assert ids['alice-public'] == ids['bob-public']
    assert ids['client-only'] != ids['alice-public']
    assert ids['poison'] != ids['alice-public']
    assert conn.execute('SELECT COUNT(*) FROM paper_artifacts WHERE public_verified=1').fetchone()[0] == 1
    assert store.get_paper_chunks('alice-public','bob') == []
    store.store_paper_vectors('alice-public','alice',{'p':[1,0]},'test')
    assert np.array_equal(store.get_paper_vectors('bob-public','bob',model_id='test')['p'],[1,0])
    assert store.get_paper_vectors('alice-public','bob',model_id='test') == {}
    assert store.get_paper_chunks('bob-public','bob')[0].paper_id == 'bob-public'


def test_legacy_migration_preserves_owners_and_personal_rows():
    req = request()
    chunks = save()
    add_personal()
    before = personal_rows()
    with transaction() as conn:
        artifact = conn.execute("SELECT artifact_id FROM papers WHERE paper_id='paper'").fetchone()[0]
        conn.execute("UPDATE papers SET artifact_id=NULL WHERE paper_id='paper'")
        conn.execute('DELETE FROM paper_artifacts WHERE artifact_id=?',(artifact,))
        c = chunks[0]
        conn.execute('INSERT INTO passages VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            (c.passage_id,c.parent_passage_id,'paper',c.section_id,c.section_path,c.paragraph_order,
             c.text,c.locator.model_dump_json(),c.offset_start,c.offset_end,c.fingerprint))
        conn.execute("INSERT INTO vectors VALUES('p','paper','alice','test',?,'today')",(b'[1.0,0.0]',))
        migrate_artifacts(conn)
    assert personal_rows() == before
    assert get_connection().execute('SELECT COUNT(*) FROM passages').fetchone()[0] == 0
    assert get_connection().execute('SELECT public_verified FROM paper_artifacts').fetchone()[0] == 0
    assert store.get_paper_chunks('paper','alice')[0].text == req.paragraphs[0].text
    assert np.array_equal(store.get_paper_vectors('paper','alice',model_id='test')['p'],[1,0])
    with transaction() as conn:
        migrate_artifacts(conn)
    assert get_connection().execute('SELECT COUNT(*) FROM paper_artifacts').fetchone()[0] == 1
    assert personal_rows() == before


def test_binary_codec_and_vectorized_scores_match_scalar():
    from backend.app.retrieval.dense import rank_passages_dense,cosine_similarity
    rng = np.random.default_rng(43)
    vectors = {str(i):rng.normal(size=64).tolist() for i in range(50)}
    vectors['zero'] = [0.0]*64
    query = rng.normal(size=64).tolist()
    binary = encode_vector(query)
    assert binary.startswith(VECTOR_MAGIC)
    assert np.array_equal(decode_vector(binary),np.asarray(query,dtype=np.float32))
    assert np.array_equal(decode_vector(json.dumps(query)),decode_vector(binary))
    expected = sorted([(pid,cosine_similarity(query,v)) for pid,v in vectors.items()],key=lambda row:(-row[1],row[0]))
    actual = rank_passages_dense(query,vectors,top_k=51)
    assert [pid for pid,_ in actual] == [pid for pid,_ in expected]
    assert np.allclose([s for _,s in actual],[s for _,s in expected],atol=1e-6)
    assert rank_passages_dense([0,0],{'z':[1,0],'a':[1,0]}) == [('a',0),('z',0)]
    with pytest.raises(ValueError):
        encode_vector([float('nan')])
    with pytest.raises(ValueError):
        rank_passages_dense([1],{'a':[1,2]})


def test_ram_lru_ttl_and_ssd_budget(monkeypatch):
    cache = DerivedCache('test')
    cache.clear()
    monkeypatch.setattr(pool,'budget',1400)
    monkeypatch.setattr(pool,'ttl',60)
    cache['a'] = b'a'*300
    cache['b'] = b'b'*300
    assert cache['a'] == b'a'*300  # a becomes newest
    cache['c'] = b'c'*300
    assert 'b' not in cache and 'a' in cache and 'c' in cache
    assert pool.bytes <= pool.budget
    monkeypatch.setattr(pool,'ttl',-1)
    cache['expired'] = b'x'
    assert 'expired' not in cache
    save()
    add_personal()
    before = personal_rows()
    with transaction() as conn:
        conn.execute('UPDATE artifact_cache_policy SET ssd_budget_bytes=0')
    assert store.purge_derived_artifacts() == 1
    assert personal_rows() == before
    cache.clear()


@pytest.mark.asyncio
async def test_singleflight_cancellation_and_concurrent_embedding():
    started,release = asyncio.Event(),asyncio.Event()
    calls = 0
    async def build():
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return 7
    first = asyncio.create_task(singleflight('key',build))
    second = asyncio.create_task(singleflight('key',build))
    await started.wait()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await second == 7 and calls == 1

    from backend.app.retrieval.hybrid import retrieve_hybrid
    from backend.app.core.config import get_settings
    req = request()
    alice = save('a','alice',req,True)
    bob = save('b','bob',req,True)
    class Provider:
        passage_calls = 0
        async def get_embeddings(self,texts,prefix):
            if prefix == 'passage: ':
                self.passage_calls += 1
                await asyncio.sleep(.03)
            return [[1.0,0.0] for _ in texts]
    client = Provider()
    results = await asyncio.gather(*[
        retrieve_hybrid('attention',chunks,mode='B2',paper_id=paper,owner_id=owner,retrieval_client=client)
        for paper,owner,chunks in [('a','alice',alice),('b','bob',bob)]])
    assert client.passage_calls == 1
    assert all(result.retrieval_mode == 'B2' for result in results)
    assert [result.evidence[0].paper_id for result in results] == ['a','b']
    model = get_settings().retrieval.embedding_model
    assert store.get_paper_vectors('b','bob',model_id=model)


@pytest.mark.asyncio
async def test_server_verification_rejects_wrong_edition(monkeypatch):
    import backend.app.catalog_reader as reader_module
    from backend.app.core.config import get_settings
    from backend.app.ingest import _verified_public_source
    monkeypatch.setattr(get_settings(),'mock_providers',False)
    req = request()
    async def wrong_version(_):
        return SimpleNamespace(paper=SimpleNamespace(id='2401.12345v2'),ingest=req)
    monkeypatch.setattr(reader_module,'get_reader',wrong_version)
    assert await _verified_public_source(req) is None
    async def exact_version(_):
        return SimpleNamespace(paper=SimpleNamespace(id='2401.12345v1'),ingest=req)
    monkeypatch.setattr(reader_module,'get_reader',exact_version)
    assert await _verified_public_source(req) is not None


@pytest.mark.asyncio
async def test_simultaneous_ingest_creates_one_owner_record_and_last_waiter_cancels():
    from backend.app.ingest import ingest_paper
    req = request()
    results = await asyncio.gather(*[ingest_paper(req,'alice') for _ in range(5)])
    assert len({result.paper_id for result in results}) == 1
    assert get_connection().execute('SELECT COUNT(*) FROM papers').fetchone()[0] == 1
    entered,cancelled = asyncio.Event(),asyncio.Event()
    async def build():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    task = asyncio.create_task(singleflight('cancel-last',build))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(cancelled.wait(),1)
