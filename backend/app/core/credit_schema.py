"""Additive credit migration. No personal or historical billing rows are rewritten."""
import json

DEFAULT_CREDIT_SETTINGS = {
    'pricing_multiplier': 4.0,
    'free_tokens_5h': 200_000, 'free_tokens_7d': 1_000_000,
    'pro_tokens_5h': 1_000_000, 'pro_tokens_7d': 10_000_000,
    'max_tokens_5h': 3_000_000, 'max_tokens_7d': 30_000_000,
    'max_active_holds_per_user': 4,
}


def migrate_credit_schema(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS credit_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), value_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS credit_wallets (
            owner_id TEXT PRIMARY KEY, created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS credit_lots (
            lot_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
            source_type TEXT NOT NULL CHECK(source_type IN ('welcome','promo','pro','max','topup','adjustment')),
            granted_microrc INTEGER NOT NULL CHECK(granted_microrc>0),
            remaining_microrc INTEGER NOT NULL CHECK(remaining_microrc>=0),
            reserved_microrc INTEGER NOT NULL DEFAULT 0 CHECK(reserved_microrc>=0 AND reserved_microrc<=remaining_microrc),
            expires_at REAL, campaign_id TEXT, created_at REAL NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE, revenue_vnd INTEGER NOT NULL DEFAULT 0 CHECK(revenue_vnd>=0),
            FOREIGN KEY(owner_id) REFERENCES credit_wallets(owner_id)
        );
        CREATE INDEX IF NOT EXISTS credit_lots_fefo ON credit_lots(owner_id,expires_at,created_at);
        CREATE INDEX IF NOT EXISTS credit_lots_campaign ON credit_lots(campaign_id);
        CREATE TABLE IF NOT EXISTS credit_holds (
            hold_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, operation_key TEXT NOT NULL,
            attempt INTEGER NOT NULL, model TEXT NOT NULL, pricing_json TEXT NOT NULL,
            pricing_multiplier REAL NOT NULL, reserved_microrc INTEGER NOT NULL,
            reserved_cost_usd REAL NOT NULL, reserved_tokens INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            actual_cost_usd REAL, service_charge_usd REAL,
            charged_microrc INTEGER NOT NULL DEFAULT 0, uncollected_microrc INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL CHECK(status IN ('reserved','dispatched','uncertain','settled','released')),
            created_at REAL NOT NULL, dispatched_at REAL, settled_at REAL,
            UNIQUE(owner_id,operation_key,attempt)
        );
        CREATE INDEX IF NOT EXISTS credit_holds_owner_state ON credit_holds(owner_id,status,created_at);
        CREATE INDEX IF NOT EXISTS credit_holds_state ON credit_holds(status,created_at);
        CREATE TABLE IF NOT EXISTS credit_hold_lots (
            hold_id TEXT NOT NULL,lot_id TEXT NOT NULL,reserved_microrc INTEGER NOT NULL CHECK(reserved_microrc>0),
            PRIMARY KEY(hold_id,lot_id), FOREIGN KEY(hold_id) REFERENCES credit_holds(hold_id),
            FOREIGN KEY(lot_id) REFERENCES credit_lots(lot_id)
        );
        CREATE TABLE IF NOT EXISTS credit_transactions (
            transaction_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, kind TEXT NOT NULL,
            amount_microrc INTEGER NOT NULL, lot_id TEXT, hold_id TEXT,
            idempotency_key TEXT NOT NULL UNIQUE, created_at REAL NOT NULL,
            revenue_vnd INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS credit_transactions_owner ON credit_transactions(owner_id,created_at);
        CREATE TABLE IF NOT EXISTS credit_allocations (
            hold_id TEXT NOT NULL, lot_id TEXT NOT NULL, campaign_id TEXT,
            charged_microrc INTEGER NOT NULL CHECK(charged_microrc>=0),
            actual_cost_usd REAL NOT NULL, service_charge_usd REAL NOT NULL, created_at REAL NOT NULL,
            PRIMARY KEY(hold_id,lot_id), FOREIGN KEY(hold_id) REFERENCES credit_holds(hold_id),
            FOREIGN KEY(lot_id) REFERENCES credit_lots(lot_id)
        );
        CREATE INDEX IF NOT EXISTS credit_allocations_campaign ON credit_allocations(campaign_id);
        CREATE TRIGGER IF NOT EXISTS credit_transactions_no_update BEFORE UPDATE ON credit_transactions
            BEGIN SELECT RAISE(ABORT,'Credit transaction ledger is immutable'); END;
        CREATE TRIGGER IF NOT EXISTS credit_transactions_no_delete BEFORE DELETE ON credit_transactions
            BEGIN SELECT RAISE(ABORT,'Credit transaction ledger is immutable'); END;
        CREATE TRIGGER IF NOT EXISTS credit_allocations_no_update BEFORE UPDATE ON credit_allocations
            BEGIN SELECT RAISE(ABORT,'Credit allocation ledger is immutable'); END;
        CREATE TRIGGER IF NOT EXISTS credit_allocations_no_delete BEFORE DELETE ON credit_allocations
            BEGIN SELECT RAISE(ABORT,'Credit allocation ledger is immutable'); END;
    """)
    conn.execute('INSERT OR IGNORE INTO credit_settings VALUES(1,?)', (json.dumps(DEFAULT_CREDIT_SETTINGS),))
    lot_table = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='credit_lots'").fetchone()
    if lot_table and ("'max'" not in (lot_table['sql'] or '') or "'adjustment'" not in (lot_table['sql'] or '')):
        fk_was_on = conn.execute('PRAGMA foreign_keys').fetchone()[0]
        if conn.in_transaction:
            conn.commit()
        conn.execute('PRAGMA foreign_keys=OFF')
        try:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('DROP TABLE IF EXISTS credit_lots_new')
            conn.execute("""
                CREATE TABLE credit_lots_new (
                    lot_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                    source_type TEXT NOT NULL CHECK(source_type IN ('welcome','promo','pro','max','topup','adjustment')),
                    granted_microrc INTEGER NOT NULL CHECK(granted_microrc>0),
                    remaining_microrc INTEGER NOT NULL CHECK(remaining_microrc>=0),
                    reserved_microrc INTEGER NOT NULL DEFAULT 0 CHECK(reserved_microrc>=0 AND reserved_microrc<=remaining_microrc),
                    expires_at REAL, campaign_id TEXT, created_at REAL NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE, revenue_vnd INTEGER NOT NULL DEFAULT 0 CHECK(revenue_vnd>=0),
                    FOREIGN KEY(owner_id) REFERENCES credit_wallets(owner_id)
                )
            """)
            conn.execute('INSERT INTO credit_lots_new SELECT * FROM credit_lots')
            conn.execute('DROP TABLE credit_lots')
            conn.execute('ALTER TABLE credit_lots_new RENAME TO credit_lots')
            conn.execute('CREATE INDEX IF NOT EXISTS credit_lots_fefo ON credit_lots(owner_id,expires_at,created_at)')
            conn.execute('CREATE INDEX IF NOT EXISTS credit_lots_campaign ON credit_lots(campaign_id)')
            if conn.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('Foreign key integrity check failed after credit_lots migration')
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            if fk_was_on:
                conn.execute('PRAGMA foreign_keys=ON')
    present = {r['name'] for r in conn.execute('PRAGMA table_info(usage_ledger)')}
    for name, kind in [('billing_attempt_id','TEXT'), ('service_charge_usd','REAL'), ('credits_debited','REAL')]:
        if name not in present:
            conn.execute(f'ALTER TABLE usage_ledger ADD COLUMN {name} {kind}')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS usage_billing_attempt ON usage_ledger(billing_attempt_id) WHERE billing_attempt_id IS NOT NULL')
