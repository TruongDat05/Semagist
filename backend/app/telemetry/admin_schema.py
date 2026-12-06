"""Additive admin-only reporting migration. Retain facts without answer content."""
from datetime import datetime, timezone
from backend.app.telemetry.cost_reference import REFERENCE_RATES, VERSION


def migrate_reading_fact_idempotency(conn):
    """An outer reading-state UPSERT can override a trigger's OR IGNORE policy.

    Filter existing facts before insertion so repeated same-day saves cannot
    abort the user's update. SQLite serializes writers within this transaction.
    Keep the first-observed fact and its timestamp unchanged.
    """
    conn.executescript('''
        DROP TRIGGER IF EXISTS admin_read_insert;
        DROP TRIGGER IF EXISTS admin_read_update;
        CREATE TRIGGER admin_read_insert AFTER INSERT ON reading_states BEGIN
            INSERT INTO admin_metric_facts
            SELECT 'paper_access',NEW.owner_id||':'||NEW.paper_key,NEW.owner_id,
                   NEW.paper_key,NEW.updated_at,NULL,NULL,'first_observed'
            WHERE NOT EXISTS (SELECT 1 FROM admin_metric_facts
                WHERE kind='paper_access' AND fact_id=NEW.owner_id||':'||NEW.paper_key);
        END;
        CREATE TRIGGER admin_read_update AFTER UPDATE ON reading_states BEGIN
            INSERT INTO admin_metric_facts
            SELECT 'reading_day',NEW.owner_id||':'||NEW.paper_key||':'||substr(NEW.updated_at,1,10),
                   NEW.owner_id,NEW.paper_key,NEW.updated_at,NULL,NULL,'daily_presence'
            WHERE NOT EXISTS (SELECT 1 FROM admin_metric_facts
                WHERE kind='reading_day'
                AND fact_id=NEW.owner_id||':'||NEW.paper_key||':'||substr(NEW.updated_at,1,10));
        END;
    ''')


def migrate_admin_reporting(conn):
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS admin_cost_rates (
            rate_id TEXT PRIMARY KEY, version TEXT NOT NULL, provider TEXT NOT NULL,
            model TEXT NOT NULL, input_rate TEXT NOT NULL, cached_rate TEXT, output_rate TEXT NOT NULL,
            effective_from TEXT NOT NULL, effective_to TEXT, source TEXT NOT NULL,
            UNIQUE(version,provider,model)
        );
        CREATE INDEX IF NOT EXISTS admin_rates_lookup ON admin_cost_rates(provider,model,effective_from);
        CREATE TRIGGER IF NOT EXISTS admin_rates_immutable BEFORE UPDATE ON admin_cost_rates
            BEGIN SELECT RAISE(ABORT,'Admin cost rates are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS admin_rates_no_delete BEFORE DELETE ON admin_cost_rates
            BEGIN SELECT RAISE(ABORT,'Admin cost rates are immutable'); END;
        CREATE TABLE IF NOT EXISTS admin_metric_facts (
            kind TEXT NOT NULL, fact_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            paper_key TEXT, created_at TEXT NOT NULL, model TEXT, status TEXT, detail TEXT,
            PRIMARY KEY(kind,fact_id)
        );
        CREATE INDEX IF NOT EXISTS admin_facts_period ON admin_metric_facts(created_at,kind,owner_id);
        CREATE INDEX IF NOT EXISTS admin_facts_owner ON admin_metric_facts(owner_id,created_at);
        CREATE TABLE IF NOT EXISTS admin_metric_snapshots (
            period_kind TEXT NOT NULL, period_start TEXT NOT NULL,
            definition_version TEXT NOT NULL, metrics_json TEXT NOT NULL,
            completeness_json TEXT NOT NULL, observed_at TEXT NOT NULL,
            PRIMARY KEY(period_kind,period_start)
        );
        CREATE TABLE IF NOT EXISTS admin_milestones (
            metric TEXT NOT NULL, threshold INTEGER NOT NULL, achieved_at TEXT NOT NULL,
            definition_version TEXT NOT NULL, completeness TEXT NOT NULL,
            PRIMARY KEY(metric,threshold)
        );
        CREATE TABLE IF NOT EXISTS admin_reporting_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS admin_holds_settled ON credit_holds(settled_at,status);
        CREATE INDEX IF NOT EXISTS admin_transactions_period ON credit_transactions(created_at,kind);
        CREATE INDEX IF NOT EXISTS admin_allocations_period ON credit_allocations(created_at);
        CREATE INDEX IF NOT EXISTS admin_feedback_period ON user_feedback(created_at,run_id);
        CREATE INDEX IF NOT EXISTS admin_usage_dimensions ON usage_ledger(provider,model,created_at);
    ''')
    present = {r['name'] for r in conn.execute('PRAGMA table_info(usage_ledger)')}
    for column in ('admin_provider_identity','admin_returned_model'):
        if column not in present:
            conn.execute(f'ALTER TABLE usage_ledger ADD COLUMN {column} TEXT')
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("INSERT OR IGNORE INTO admin_reporting_meta VALUES('collection_started_at',?)", (now,))
    for model, cached, incoming, outgoing, _ in REFERENCE_RATES:
        conn.execute('INSERT OR IGNORE INTO admin_cost_rates VALUES(?,?,?,?,?,?,?,?,NULL,?)',
                     (VERSION+':'+model, VERSION, 'reference', model, incoming, cached, outgoing, now, 'operator_supplied'))
    # A run is one user-submitted question, regardless of internal retries/calls.
    # Paper keys use canonical arXiv identity when available across owner copies.
    paper = "COALESCE((SELECT NULLIF(arxiv_id,'') FROM papers WHERE paper_id=NEW.paper_id),NEW.paper_id)"
    conn.executescript(f'''
        CREATE TRIGGER IF NOT EXISTS admin_run_insert AFTER INSERT ON runs WHEN substr(NEW.request_id,1,7)!='branch_' BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES('question',NEW.run_id,NEW.owner_id,{paper},NEW.created_at,NEW.serving_model,NEW.status,NEW.chat_id);
        END;
        CREATE TRIGGER IF NOT EXISTS admin_run_update AFTER UPDATE OF status,serving_model ON runs BEGIN
            UPDATE admin_metric_facts SET status=NEW.status,model=NEW.serving_model WHERE kind='question' AND fact_id=NEW.run_id;
        END;
        CREATE TRIGGER IF NOT EXISTS admin_account_insert AFTER INSERT ON accounts BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES('registration',NEW.account_id,NEW.account_id,NULL,strftime('%Y-%m-%dT%H:%M:%f+00:00',NEW.created_at,'unixepoch'),NULL,NULL,'observed');
        END;
        CREATE TRIGGER IF NOT EXISTS admin_annotation_insert AFTER INSERT ON annotations BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES(NEW.kind,NEW.annotation_id,NEW.owner_id,NEW.paper_key,NEW.created_at,NULL,NULL,NULL);
        END;
        CREATE TRIGGER IF NOT EXISTS admin_notebook_insert AFTER INSERT ON paper_notebooks BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES('notebook',NEW.owner_id||':'||NEW.paper_key,NEW.owner_id,NEW.paper_key,NEW.created_at,NULL,NULL,NULL);
        END;
        CREATE TRIGGER IF NOT EXISTS admin_read_insert AFTER INSERT ON reading_states BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES('paper_access',NEW.owner_id||':'||NEW.paper_key,NEW.owner_id,NEW.paper_key,NEW.updated_at,NULL,NULL,'first_observed');
        END;
        CREATE TRIGGER IF NOT EXISTS admin_read_update AFTER UPDATE ON reading_states BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES('reading_day',NEW.owner_id||':'||NEW.paper_key||':'||substr(NEW.updated_at,1,10),NEW.owner_id,NEW.paper_key,NEW.updated_at,NULL,NULL,'daily_presence');
        END;
        CREATE TRIGGER IF NOT EXISTS admin_chat_insert AFTER INSERT ON conversations BEGIN
            INSERT OR IGNORE INTO admin_metric_facts VALUES('conversation',NEW.chat_id,NEW.owner_id,
                COALESCE((SELECT NULLIF(arxiv_id,'') FROM papers WHERE paper_id=NEW.paper_id),NEW.paper_id),
                strftime('%Y-%m-%dT%H:%M:%f+00:00','now'),NULL,NULL,'observed');
        END;
    ''')
    conn.execute('''INSERT OR IGNORE INTO admin_metric_facts
        SELECT 'question',r.run_id,r.owner_id,COALESCE(NULLIF(p.arxiv_id,''),r.paper_id),r.created_at,r.serving_model,r.status,r.chat_id
        FROM runs r LEFT JOIN papers p ON p.paper_id=r.paper_id WHERE substr(r.request_id,1,7)!='branch_'
        ''')
    conn.execute('''INSERT OR IGNORE INTO admin_metric_facts SELECT 'registration',account_id,account_id,NULL,
        strftime('%Y-%m-%dT%H:%M:%f+00:00',created_at,'unixepoch'),NULL,NULL,'retained_accounts' FROM accounts''')
    conn.execute('''INSERT OR IGNORE INTO admin_metric_facts SELECT kind,annotation_id,owner_id,paper_key,created_at,NULL,NULL,NULL FROM annotations''')
    conn.execute("INSERT OR IGNORE INTO admin_metric_facts SELECT 'notebook',owner_id||':'||paper_key,owner_id,paper_key,created_at,NULL,NULL,NULL FROM paper_notebooks")
    conn.execute("INSERT OR IGNORE INTO admin_metric_facts SELECT 'paper_access',owner_id||':'||paper_key,owner_id,paper_key,updated_at,NULL,NULL,'first_observed' FROM reading_states")
    conn.execute('''INSERT OR IGNORE INTO admin_metric_facts SELECT CASE WHEN EXISTS(SELECT 1 FROM runs WHERE chat_id=c.chat_id AND substr(request_id,1,7)!='branch_') THEN 'conversation' ELSE 'conversation_undated' END,c.chat_id,c.owner_id,
        COALESCE(NULLIF(p.arxiv_id,''),c.paper_id),COALESCE((SELECT MIN(created_at) FROM runs WHERE chat_id=c.chat_id AND substr(request_id,1,7)!='branch_'),?),NULL,NULL,'inferred_from_run_or_undated'
        FROM conversations c LEFT JOIN papers p ON p.paper_id=c.paper_id''', (now,))
