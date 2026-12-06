"""Offline database maintenance. Stop the app before upgrade or changing its DB path.

Compatibility export preserves current personal/billing rows while materializing
derived artifacts in legacy tables. Point an older checkout at that NEW snapshot;
the working database is never overwritten. Raw pre-migration backups are also
retained under .semagist-backups for disaster recovery.
"""
import argparse
import json
import sqlite3

from backend.app.core.config import get_settings
from backend.app.core.db import backup_database, init_db


def compatibility_export(destination):
    backup_database(destination)
    from backend.app.core.artifact_migration import decode_vector
    with sqlite3.connect(destination) as conn:
        conn.row_factory = sqlite3.Row
        for paper in conn.execute('SELECT paper_id,owner_id,artifact_id FROM papers WHERE artifact_id IS NOT NULL').fetchall():
            for row in conn.execute('SELECT payload FROM artifact_chunks WHERE artifact_id=?',(paper['artifact_id'],)).fetchall():
                c = json.loads(row['payload'])
                conn.execute('''INSERT OR REPLACE INTO passages(passage_id,parent_passage_id,paper_id,section_id,
                    section_path,paragraph_order,text,source_locator,offset_start,offset_end,fingerprint)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                    (c['passage_id'],c['parent_passage_id'],paper['paper_id'],c['section_id'],c['section_path'],
                     c['paragraph_order'],c['text'],json.dumps(c['locator']),c.get('offset_start',0),c.get('offset_end',0),c.get('fingerprint')))
            for row in conn.execute('SELECT * FROM artifact_vectors WHERE artifact_id=?',(paper['artifact_id'],)).fetchall():
                conn.execute('''INSERT OR REPLACE INTO vectors(passage_id,paper_id,owner_id,model_id,embedding,created_at)
                    VALUES(?,?,?,?,?,datetime('now'))''',(row['passage_id'],paper['paper_id'],paper['owner_id'],row['model_id'],json.dumps(decode_vector(row['embedding']).tolist()).encode()))
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['backup','upgrade','compatibility-export','check'])
    parser.add_argument('--output')
    args = parser.parse_args()
    if args.command in ('backup','compatibility-export') and not args.output:
        parser.error('--output must be a new file')
    if args.command == 'backup':
        print(backup_database(args.output))
    elif args.command == 'compatibility-export':
        print(compatibility_export(args.output))
    elif args.command == 'upgrade':
        init_db()
        print('Migrations complete; preimages recorded in schema_migrations.')
    else:
        with sqlite3.connect('file:'+get_settings().db_path+'?mode=ro',uri=True) as conn:
            print('integrity:',conn.execute('PRAGMA integrity_check').fetchone()[0])
            print('foreign key violations:',len(conn.execute('PRAGMA foreign_key_check').fetchall()))


if __name__ == '__main__':
    main()
