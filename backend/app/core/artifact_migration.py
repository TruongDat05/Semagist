"""Derived paper storage, independent of owner records and their personal children."""
import json
import time
import numpy as np

VECTOR_MAGIC = b'PLF32\x01'


def encode_vector(values):
    vector = np.asarray(values, dtype='<f4')
    if vector.ndim != 1 or not vector.size or not np.isfinite(vector).all():
        raise ValueError('Invalid embedding')
    return VECTOR_MAGIC + vector.tobytes()


def decode_vector(blob):
    if isinstance(blob, str):
        values = np.asarray(json.loads(blob), dtype=np.float32)
    elif bytes(blob).startswith(VECTOR_MAGIC):
        raw = bytes(blob)[len(VECTOR_MAGIC):]
        if len(raw) % 4:
            raise ValueError('Invalid embedding bytes')
        values = np.frombuffer(raw, dtype='<f4')
    else:
        values = np.asarray(json.loads(bytes(blob).decode('utf-8')), dtype=np.float32)
    if values.ndim != 1 or not values.size or not np.isfinite(values).all():
        raise ValueError('Invalid embedding')
    return values


def migrate_artifacts(conn):
    """Add versioned artifacts; migrate legacy vectors without touching personal rows.

    Old tables remain readable for rollback. Legacy client content stays private.
    Invoke within init_db after the original schema, with the migration backup held.
    """
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS paper_artifacts (
            artifact_id TEXT PRIMARY KEY, public_verified INTEGER NOT NULL DEFAULT 0,
            owner_scope TEXT NOT NULL, arxiv_id TEXT NOT NULL, version TEXT NOT NULL,
            content_hash TEXT NOT NULL, parser_version TEXT NOT NULL,
            chunk_config TEXT NOT NULL, created_at REAL NOT NULL,
            accessed_at REAL NOT NULL, expires_at REAL NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            UNIQUE(owner_scope,arxiv_id,version,content_hash,parser_version,chunk_config)
        );
        CREATE INDEX IF NOT EXISTS artifact_expiry ON paper_artifacts(expires_at,accessed_at);
        CREATE TABLE IF NOT EXISTS artifact_sections (
            artifact_id TEXT NOT NULL REFERENCES paper_artifacts(artifact_id) ON DELETE CASCADE,
            section_id TEXT NOT NULL, heading TEXT NOT NULL, path TEXT NOT NULL,
            section_order INTEGER NOT NULL, section_type TEXT,
            PRIMARY KEY(artifact_id,section_id)
        );
        CREATE TABLE IF NOT EXISTS artifact_chunks (
            artifact_id TEXT NOT NULL REFERENCES paper_artifacts(artifact_id) ON DELETE CASCADE,
            passage_id TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(artifact_id,passage_id)
        );
        CREATE TABLE IF NOT EXISTS artifact_vectors (
            artifact_id TEXT NOT NULL REFERENCES paper_artifacts(artifact_id) ON DELETE CASCADE,
            model_id TEXT NOT NULL, passage_id TEXT NOT NULL, embedding BLOB NOT NULL,
            PRIMARY KEY(artifact_id,model_id,passage_id)
        );
        CREATE TABLE IF NOT EXISTS artifact_cache_policy (
            id INTEGER PRIMARY KEY CHECK(id=1), ram_budget_bytes INTEGER NOT NULL,
            ssd_budget_bytes INTEGER NOT NULL, ttl_seconds INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO artifact_cache_policy VALUES(1,2147483648,32212254720,604800);
    ''')
    columns = {r['name'] for r in conn.execute('PRAGMA table_info(papers)')}
    if 'artifact_id' not in columns:
        conn.execute('ALTER TABLE papers ADD COLUMN artifact_id TEXT REFERENCES paper_artifacts(artifact_id) ON DELETE SET NULL')
    conn.execute('CREATE INDEX IF NOT EXISTS papers_artifact ON papers(artifact_id)')
    # Float32 codec is backward compatible; malformed historic vectors stay unchanged
    # so an operator can investigate rather than silently lose their source data.
    for row in conn.execute('SELECT paper_id,passage_id,embedding FROM vectors').fetchall():
        blob = row['embedding']
        if isinstance(blob, bytes) and blob.startswith(VECTOR_MAGIC):
            continue
        try:
            binary = encode_vector(decode_vector(blob))
        except (ValueError, TypeError, UnicodeError):
            continue
        conn.execute('UPDATE vectors SET embedding=? WHERE paper_id=? AND passage_id=?',
                     (binary,row['paper_id'],row['passage_id']))
    now = time.time()
    ttl = conn.execute('SELECT ttl_seconds FROM artifact_cache_policy WHERE id=1').fetchone()[0]
    for paper in conn.execute('SELECT * FROM papers WHERE artifact_id IS NULL').fetchall():
        rows = conn.execute('SELECT * FROM passages WHERE paper_id=?',(paper['paper_id'],)).fetchall()
        if not rows:
            continue
        artifact_id = 'legacy_' + paper['paper_id']
        conn.execute('''INSERT OR IGNORE INTO paper_artifacts
            VALUES(?,0,?,?,?,?,?,'legacy',?,?,?,0)''',
            (artifact_id,paper['owner_id'],paper['arxiv_id'],paper['version'],paper['content_hash'],paper['parser_version'],now,now,now+ttl))
        size = 0
        for row in rows:
            chunk = dict(row)
            chunk.pop('paper_id',None)
            chunk['locator'] = json.loads(chunk.pop('source_locator'))
            payload = json.dumps(chunk,ensure_ascii=False)
            size += len(payload.encode())
            conn.execute('INSERT OR IGNORE INTO artifact_chunks VALUES(?,?,?)',(artifact_id,row['passage_id'],payload))
        for row in conn.execute('SELECT * FROM sections WHERE paper_id=?',(paper['paper_id'],)).fetchall():
            conn.execute('INSERT OR IGNORE INTO artifact_sections VALUES(?,?,?,?,?,?)',
                         (artifact_id,row['section_id'],row['heading'],row['path'],row['section_order'],row['section_type']))
        for row in conn.execute('SELECT * FROM vectors WHERE paper_id=?',(paper['paper_id'],)).fetchall():
            size += len(row['embedding'])
            conn.execute('INSERT OR IGNORE INTO artifact_vectors VALUES(?,?,?,?)',
                         (artifact_id,row['model_id'],row['passage_id'],row['embedding']))
        conn.execute('UPDATE paper_artifacts SET size_bytes=? WHERE artifact_id=?',(size,artifact_id))
        conn.execute('UPDATE papers SET artifact_id=? WHERE paper_id=?',(artifact_id,paper['paper_id']))
        conn.execute('DELETE FROM passages WHERE paper_id=?',(paper['paper_id'],))
        conn.execute('DELETE FROM vectors WHERE paper_id=?',(paper['paper_id'],))
