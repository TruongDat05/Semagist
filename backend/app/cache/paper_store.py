"""Owner paper records reference disposable artifacts; cache eviction never deletes users' work."""
from datetime import datetime, timezone
import hashlib
import json
import time

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.core.schemas import PassageChunk, PaperStatusResponse
from backend.app.core.artifact_migration import encode_vector, decode_vector
from backend.app.retrieval.bm25 import BM25Index
from backend.app.cache.runtime import DerivedCache, pool

_bm25_cache = DerivedCache('bm25')
_chunks_cache = DerivedCache('chunks')
_vectors_cache = DerivedCache('vectors')


def get_current_timestamp():
    return datetime.now(timezone.utc).isoformat()


def _db_key(db_path=None):
    return db_path or get_settings().db_path


def _owned(conn,paper_id,owner_id):
    return conn.execute('SELECT * FROM papers WHERE paper_id=? AND owner_id=?',(paper_id,owner_id)).fetchone()


def cache_policy(db_path=None):
    return dict(get_connection(db_path).execute('SELECT * FROM artifact_cache_policy WHERE id=1').fetchone())


def configure_cache(*,ram_budget_bytes,ssd_budget_bytes,ttl_seconds,db_path=None):
    if not 0 <= ram_budget_bytes <= 2*1024**3 or not 0 <= ssd_budget_bytes <= 30*1024**3 or not 1 <= ttl_seconds <= 365*86400:
        raise ValueError('Cache limits exceed permitted budgets')
    with transaction(db_path) as conn:
        conn.execute('UPDATE artifact_cache_policy SET ram_budget_bytes=?,ssd_budget_bytes=?,ttl_seconds=? WHERE id=1',
                     (ram_budget_bytes,ssd_budget_bytes,ttl_seconds))
    with pool.lock:
        pool.budget,pool.ttl = ram_budget_bytes,ttl_seconds
        pool.trim()
    return cache_policy(db_path)


def _retrieval_requests_bytes(conn) -> int:
    has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retrieval_requests'").fetchone()
    if not has_table:
        return 0
    return int(conn.execute(
        "SELECT COALESCE(SUM(LENGTH(CAST(response_json AS BLOB))),0) FROM retrieval_requests WHERE response_json != ''"
    ).fetchone()[0])


def cache_metrics(db_path=None):
    policy = cache_policy(db_path)
    conn = get_connection(db_path)
    with pool.lock:
        pool.trim()
        return {**policy,'ram_bytes':pool.bytes,'ram_entries':len(pool.items),
                'hits':pool.hits,'misses':pool.misses,
                'ssd_bytes':conn.execute('SELECT COALESCE(SUM(size_bytes),0) FROM paper_artifacts').fetchone()[0] + _retrieval_requests_bytes(conn),
                'artifacts':conn.execute('SELECT COUNT(*) FROM paper_artifacts').fetchone()[0]}


def _artifact(conn,paper):
    if not paper or not paper['artifact_id']:
        return None
    now = time.time()
    row = conn.execute('SELECT * FROM paper_artifacts WHERE artifact_id=? AND expires_at>?',
                       (paper['artifact_id'],now)).fetchone()
    if row:
        # Reads extend TTL via throttled short BEGIN IMMEDIATE writes when not nested.
        ttl = conn.execute('SELECT ttl_seconds FROM artifact_cache_policy WHERE id=1').fetchone()[0]
        interval = min(60.0, max(0.0, float(ttl) / 2.0))
        if now - float(row['accessed_at']) >= interval:
            if conn.in_transaction:
                conn.execute('UPDATE paper_artifacts SET accessed_at=?,expires_at=? WHERE artifact_id=?',
                             (now,now+ttl,row['artifact_id']))
            else:
                try:
                    conn.execute('BEGIN IMMEDIATE;')
                    conn.execute('UPDATE paper_artifacts SET accessed_at=?,expires_at=? WHERE artifact_id=?',
                                 (now,now+ttl,row['artifact_id']))
                    conn.commit()
                except Exception:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
    return row


def purge_derived_artifacts(db_path=None,now=None):
    """TTL + LRU SSD trimming. NEVER delete papers, runs, conversations or personal rows."""
    now = time.time() if now is None else now
    policy = cache_policy(db_path)
    with transaction(db_path) as conn:
        has_ret = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retrieval_requests'").fetchone()
        ret_rows = conn.execute(
            "SELECT owner_id, request_id, created_at, LENGTH(CAST(response_json AS BLOB)) AS size_bytes "
            "FROM retrieval_requests WHERE response_json != ''"
        ).fetchall() if has_ret else []
        cutoff = now - policy['ttl_seconds']
        ret_tombstones = []
        active_ret = []
        for row in ret_rows:
            try:
                created_ts = datetime.fromisoformat(row['created_at']).timestamp()
            except ValueError:
                created_ts = 0.0
            if created_ts <= cutoff:
                ret_tombstones.append((row['owner_id'], row['request_id']))
            else:
                active_ret.append((created_ts, row['owner_id'], row['request_id'], int(row['size_bytes'] or 0)))

        rows = conn.execute('SELECT artifact_id,size_bytes,expires_at,accessed_at FROM paper_artifacts ORDER BY accessed_at,artifact_id').fetchall()
        expired = {row['artifact_id'] for row in rows if row['expires_at'] <= now}
        artifact_total = sum(row['size_bytes'] for row in rows if row['artifact_id'] not in expired)
        ret_total = sum(item[3] for item in active_ret)
        total = artifact_total + ret_total

        if total > policy['ssd_budget_bytes']:
            candidates = [
                (float(row['accessed_at']), 1, row['artifact_id'], None, int(row['size_bytes']))
                for row in rows if row['artifact_id'] not in expired
            ] + [
                (created_ts, 0, owner_id, req_id, size_bytes)
                for created_ts, owner_id, req_id, size_bytes in active_ret
            ]
            candidates.sort()
            for _, kind, key1, key2, size_bytes in candidates:
                if total <= policy['ssd_budget_bytes']:
                    break
                if kind == 0:
                    ret_tombstones.append((key1, key2))
                else:
                    expired.add(key1)
                total -= size_bytes

        if ret_tombstones:
            conn.executemany(
                "UPDATE retrieval_requests SET response_json='' WHERE owner_id=? AND request_id=?",
                ret_tombstones,
            )
        for artifact_id in sorted(expired):
            ids = [row['paper_id'] for row in conn.execute('SELECT paper_id FROM papers WHERE artifact_id=?',(artifact_id,))]
            conn.execute('UPDATE papers SET artifact_id=NULL,lexical_ready=0,semantic_ready=0 WHERE artifact_id=?',(artifact_id,))
            # Legacy section mirrors support older clients' source outline queries.
            conn.executemany('DELETE FROM sections WHERE paper_id=?',[(pid,) for pid in ids])
            conn.execute('DELETE FROM paper_artifacts WHERE artifact_id=?',(artifact_id,))
    if expired:
        _bm25_cache.clear(); _chunks_cache.clear(); _vectors_cache.clear()
    return len(expired)


def find_existing_paper(owner_id,arxiv_id,version,content_hash,db_path=None):
    row = get_connection(db_path).execute('SELECT paper_id FROM papers WHERE owner_id=? AND arxiv_id=? AND version=? AND content_hash=?',
                                        (owner_id,arxiv_id,version,content_hash)).fetchone()
    return row['paper_id'] if row else None


def artifact_identity(paper_req,content_hash,owner_id,public_verified=False):
    config = f'chunk-v1:{get_settings().retrieval.max_passage_tokens}'
    scope = '' if public_verified else owner_id
    key = [scope,paper_req.arxiv_id,paper_req.version,content_hash,paper_req.parser_version,config]
    return 'artifact_'+hashlib.sha256(json.dumps(key).encode()).hexdigest(),scope,config


def store_paper_and_chunks(paper_id,owner_id,paper_req,content_hash,chunks,lexical_ready=True,semantic_ready=False,db_path=None,*,verified_source=None):
    """Persist owner metadata with UPSERT, avoiding REPLACE's personal-data cascades.

    verified_source is an INTERNAL server ReaderDocument, never a client field.
    Sharing requires its exact canonical hash, ID, version and parser to match.
    """
    from backend.app.ingest import compute_content_hash
    import re
    public_verified = (verified_source is not None and
        re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})',paper_req.arxiv_id) is not None and
        re.fullmatch(r'v[1-9]\d*',paper_req.version) is not None and
        compute_content_hash(verified_source.ingest) == content_hash == compute_content_hash(paper_req) and
        verified_source.ingest.arxiv_id == paper_req.arxiv_id and verified_source.ingest.version == paper_req.version)
    artifact_id,scope,config = artifact_identity(paper_req,content_hash,owner_id,public_verified)
    now,stamp = time.time(),get_current_timestamp()
    ttl = cache_policy(db_path)['ttl_seconds']
    with transaction(db_path) as conn:
        old = conn.execute('SELECT owner_id FROM papers WHERE paper_id=?',(paper_id,)).fetchone()
        if old and old['owner_id'] != owner_id:
            raise ValueError('Paper ownership cannot change')
        conn.execute("""INSERT INTO paper_artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,0)
            ON CONFLICT(artifact_id) DO UPDATE SET accessed_at=excluded.accessed_at,expires_at=excluded.expires_at""",
            (artifact_id,int(public_verified),scope,paper_req.arxiv_id,paper_req.version,content_hash,paper_req.parser_version,config,now,now,now+ttl))
        conn.execute('''INSERT INTO papers(paper_id,owner_id,arxiv_id,version,canonical_url,title,content_hash,parser_version,
            lexical_ready,semantic_ready,created_at,updated_at,artifact_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(paper_id) DO UPDATE SET title=excluded.title,canonical_url=excluded.canonical_url,
            lexical_ready=excluded.lexical_ready,semantic_ready=excluded.semantic_ready,updated_at=excluded.updated_at,
            artifact_id=excluded.artifact_id''',
            (paper_id,owner_id,paper_req.arxiv_id,paper_req.version,paper_req.canonical_url,paper_req.title,
             content_hash,paper_req.parser_version,int(lexical_ready),int(semantic_ready),stamp,stamp,artifact_id))

        for sec in paper_req.sections:
            conn.execute('INSERT OR IGNORE INTO artifact_sections VALUES(?,?,?,?,?,?)',
                         (artifact_id,sec.id,sec.heading,sec.path,sec.order,sec.section_type))
            conn.execute('''INSERT INTO sections VALUES(?,?,?,?,?,?) ON CONFLICT(paper_id,section_id)
                DO UPDATE SET heading=excluded.heading,path=excluded.path,section_order=excluded.section_order,section_type=excluded.section_type''',
                         (sec.id,paper_id,sec.heading,sec.path,sec.order,sec.section_type))
        for chunk in chunks:
            payload = chunk.model_dump(exclude={'paper_id'})
            conn.execute('INSERT OR IGNORE INTO artifact_chunks VALUES(?,?,?)',
                         (artifact_id,chunk.passage_id,json.dumps(payload,ensure_ascii=False)))
        _update_artifact_size(conn,artifact_id)
        count = conn.execute('SELECT COUNT(*) FROM artifact_vectors WHERE artifact_id=? AND model_id=?',
                             (artifact_id,get_settings().retrieval.embedding_model)).fetchone()[0]
        if count and count == len(chunks):
            conn.execute('UPDATE papers SET semantic_ready=1 WHERE paper_id=?',(paper_id,))
    purge_derived_artifacts(db_path)
    status_after = get_paper_status(paper_id, owner_id, db_path)
    if status_after and status_after.lexical_ready:
        key = (_db_key(db_path),owner_id,paper_id)
        _chunks_cache[key] = chunks
        if lexical_ready:
            _bm25_cache[key] = BM25Index(chunks)


def _update_artifact_size(conn,artifact_id):
    conn.execute('''UPDATE paper_artifacts SET size_bytes=
        COALESCE((SELECT SUM(LENGTH(CAST(payload AS BLOB))) FROM artifact_chunks WHERE artifact_id=?),0)+
        COALESCE((SELECT SUM(LENGTH(embedding)) FROM artifact_vectors WHERE artifact_id=?),0)+
        COALESCE((SELECT SUM(LENGTH(CAST(heading||path AS BLOB))+128) FROM artifact_sections WHERE artifact_id=?),0)+512
        WHERE artifact_id=?''',(artifact_id,artifact_id,artifact_id,artifact_id))


def get_paper_status(paper_id,owner_id,db_path=None):
    conn = get_connection(db_path)
    row = _owned(conn,paper_id,owner_id)
    if not row:
        return None
    artifact = _artifact(conn,row)
    return PaperStatusResponse(paper_id=paper_id,title=row['title'],arxiv_id=row['arxiv_id'],version=row['version'],
        lexical_ready=bool(row['lexical_ready'] and artifact),semantic_ready=bool(row['semantic_ready'] and artifact),
        indexing_error=row['indexing_error'])


def list_owned_ready_papers(owner_id, *, exclude_paper_ids=(), limit=20, db_path=None):
    """Return bounded owner-authorized ready papers whose cached artifacts are unexpired."""
    conn = get_connection(db_path)
    now = time.time()
    excluded = set(exclude_paper_ids or ())
    rows = conn.execute(
        '''SELECT p.paper_id, p.title, p.arxiv_id, p.version, p.canonical_url,
                  p.lexical_ready, p.semantic_ready, p.indexing_error, p.artifact_id,
                  a.expires_at
           FROM papers p
           JOIN paper_artifacts a ON p.artifact_id = a.artifact_id
           WHERE p.owner_id = ? AND p.lexical_ready = 1 AND a.expires_at > ?
           ORDER BY a.accessed_at DESC, p.updated_at DESC, p.paper_id ASC''',
        (owner_id, now),
    ).fetchall()
    items = []
    for row in rows:
        if row['paper_id'] in excluded:
            continue
        items.append({
            'status': PaperStatusResponse(
                paper_id=row['paper_id'],
                title=row['title'],
                arxiv_id=row['arxiv_id'],
                version=row['version'],
                lexical_ready=bool(row['lexical_ready']),
                semantic_ready=bool(row['semantic_ready']),
                indexing_error=row['indexing_error'],
            ),
            'canonical_url': row['canonical_url'] or '',
            'artifact_id': row['artifact_id'],
        })
        if len(items) >= limit:
            break
    return items


def delete_paper(paper_id,owner_id,db_path=None):
    """Explicit owner deletion retains existing semantics; automatic eviction never calls it."""
    from backend.app.agent.runs import cancel_paper_runs
    cancel_paper_runs(paper_id,owner_id,db_path)
    with transaction(db_path) as conn:
        if not _owned(conn,paper_id,owner_id):
            return False
        conn.execute('DELETE FROM runs WHERE paper_id=? AND owner_id=?',(paper_id,owner_id))
        conn.execute('DELETE FROM papers WHERE paper_id=? AND owner_id=?',(paper_id,owner_id))
    _bm25_cache.clear(); _chunks_cache.clear(); _vectors_cache.clear()
    return True


def get_paper_chunks(paper_id,owner_id,db_path=None):
    from backend.app import policy
    owned = _owned(get_connection(db_path), paper_id, owner_id)
    if owned:
        policy.require(owned["arxiv_id"] + owned["version"], "cache", "index")
    conn = get_connection(db_path)
    paper = _owned(conn,paper_id,owner_id)
    artifact = _artifact(conn,paper)
    if not artifact:
        return []
    key = (_db_key(db_path),owner_id,paper_id)
    cached = _chunks_cache.get(key)
    if cached is not None:
        return cached
    rows = conn.execute('SELECT payload FROM artifact_chunks WHERE artifact_id=?',(artifact['artifact_id'],)).fetchall()
    chunks = [PassageChunk(**{**json.loads(row['payload']),'paper_id':paper_id}) for row in rows]
    chunks.sort(key=lambda chunk:(chunk.paragraph_order,chunk.offset_start))
    _chunks_cache[key] = chunks
    return chunks


def get_bm25_index(paper_id,owner_id,db_path=None):
    # Always check ownership and TTL before consulting the warm cache.
    chunks = get_paper_chunks(paper_id,owner_id,db_path)
    if not chunks:
        return None
    key = (_db_key(db_path),owner_id,paper_id)
    cached = _bm25_cache.get(key)
    if cached is None:
        cached = BM25Index(chunks)
        _bm25_cache[key] = cached
    return cached


def vector_flight_key(paper_id,owner_id,model_id,db_path=None):
    conn = get_connection(db_path)
    paper = _owned(conn,paper_id,owner_id)
    # Public artifacts share the same provider work; private ones are owner scoped.
    return (_db_key(db_path),'vectors',paper['artifact_id'] if paper else (owner_id,paper_id),model_id)


def store_paper_vectors(paper_id,owner_id,vectors,model_id='',db_path=None):
    from backend.app import policy
    owned = _owned(get_connection(db_path), paper_id, owner_id)
    if owned:
        policy.require(owned["arxiv_id"] + owned["version"], "cache", "embed")
    with transaction(db_path) as conn:
        paper = _owned(conn,paper_id,owner_id)
        if not paper or not paper['artifact_id']:
            return
        artifact_id = paper['artifact_id']
        valid_ids = {r[0] for r in conn.execute('SELECT passage_id FROM artifact_chunks WHERE artifact_id=?',(artifact_id,))}
        if not set(vectors) <= valid_ids:
            raise ValueError('Embedding references an unknown passage')
        binary = [(artifact_id,model_id,pid,encode_vector(vec)) for pid,vec in vectors.items()]
        dimensions = {len(blob) for _,_,_,blob in binary}
        if len(dimensions)>1:
            raise ValueError('Embedding dimensions do not match')
        conn.executemany('''INSERT INTO artifact_vectors VALUES(?,?,?,?) ON CONFLICT(artifact_id,model_id,passage_id)
            DO UPDATE SET embedding=excluded.embedding''',binary)
        count = conn.execute('SELECT COUNT(*) FROM artifact_vectors WHERE artifact_id=? AND model_id=?',(artifact_id,model_id)).fetchone()[0]
        if count == len(valid_ids) and count:
            conn.execute('UPDATE papers SET semantic_ready=1,updated_at=? WHERE artifact_id=?',(get_current_timestamp(),artifact_id))
        _update_artifact_size(conn,artifact_id)
    db_key = _db_key(db_path)
    for cached_key in [k for k in list(_vectors_cache) if k[:2] == (db_key, artifact_id)]:
        _vectors_cache.pop(cached_key, None)
    purge_derived_artifacts(db_path)


def get_paper_vectors(paper_id,owner_id,db_path=None,model_id=''):
    from backend.app import policy
    owned = _owned(get_connection(db_path), paper_id, owner_id)
    if owned:
        policy.require(owned["arxiv_id"] + owned["version"], "cache", "embed")
    conn = get_connection(db_path)
    artifact = _artifact(conn,_owned(conn,paper_id,owner_id))
    if not artifact:
        return {}
    key = (_db_key(db_path),artifact['artifact_id'],model_id or '')
    cached = _vectors_cache.get(key)
    if cached is not None:
        return dict(cached)
    sql = 'SELECT passage_id,embedding FROM artifact_vectors WHERE artifact_id=?'
    params = [artifact['artifact_id']]
    if model_id:
        sql += ' AND model_id=?'
        params.append(model_id)
    rows = conn.execute(sql,params).fetchall()
    vectors = {}
    for row in rows:
        try:
            vectors[row['passage_id']] = decode_vector(row['embedding'])
        except (ValueError, TypeError, UnicodeError):
            continue
    if vectors:
        _vectors_cache[key] = vectors
    return dict(vectors)
