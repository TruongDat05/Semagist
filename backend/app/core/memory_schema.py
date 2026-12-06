"""Add bounded research-memory metadata while preserving existing notes."""


def migrate_research_memory(conn):
    present = {row['name'] for row in conn.execute('PRAGMA table_info(memories)')}
    for name, definition in (
        ('topic', "TEXT NOT NULL DEFAULT ''"),
        ('tags_json', "TEXT NOT NULL DEFAULT '[]'"),
        ('is_active', 'INTEGER NOT NULL DEFAULT 1'),
        ('is_pinned', 'INTEGER NOT NULL DEFAULT 1'),
        ('paper_key', "TEXT NOT NULL DEFAULT ''"),
        ('paper_title', "TEXT NOT NULL DEFAULT ''"),
    ):
        if name not in present:
            conn.execute(f'ALTER TABLE memories ADD COLUMN {name} {definition}')
    for memory in conn.execute("SELECT * FROM memories WHERE paper_key=''").fetchall():
        paper = conn.execute('''SELECT arxiv_id,version,title,canonical_url FROM papers
            WHERE owner_id=? AND paper_id=COALESCE(?,
                (SELECT paper_id FROM runs WHERE run_id=? AND owner_id=?))''',
            (memory['owner_id'], memory['paper_id'], memory['source_run_id'], memory['owner_id'])).fetchone()
        if paper:
            conn.execute('''UPDATE memories SET paper_key=?,paper_title=?,source_url=COALESCE(source_url,?)
                WHERE memory_id=? AND owner_id=?''',
                (paper['arxiv_id'] + ':' + paper['version'], paper['title'], paper['canonical_url'],
                 memory['memory_id'], memory['owner_id']))
