"""Additive entitlement migration; personal and historical records remain untouched."""
import json


DEFAULTS = {
    'pro_price_vnd': 50000, 'pro_days': 30, 'pro_credits': 5000,
    'max_price_vnd': 100000, 'max_days': 30, 'max_credits': 15000,
    'topup_lifetime_days': 365, 'signup_ip_limit': 8, 'signup_window_seconds': 3600,
    'disposable_domains': ['mailinator.com', 'guerrillamail.com', 'tempmail.com', '10minutemail.com', 'yopmail.com', 'trashmail.com'],
}


def migrate_reward_identities(conn):
    """Add reward identity snapshots without modifying balances or redemptions."""
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS credit_redemption_identities (
            redemption_id TEXT NOT NULL, identity_key TEXT NOT NULL,
            PRIMARY KEY (redemption_id, identity_key)
        );
        CREATE INDEX IF NOT EXISTS idx_redemption_identity
            ON credit_redemption_identities(identity_key,redemption_id);
        CREATE INDEX IF NOT EXISTS idx_redemptions_owner ON credit_redemptions(owner_id);
    ''')
    from backend.app.entitlements import _reward_identity_keys, _record_reward_identities
    owners = conn.execute('''SELECT DISTINCT a.account_id,a.email FROM accounts a
        JOIN credit_redemptions r ON r.owner_id=a.account_id WHERE a.verified=1''').fetchall()
    for owner in owners:
        identities = _reward_identity_keys(conn, owner['account_id'], owner['email'])
        _record_reward_identities(conn, owner['account_id'], identities)


def migrate_entitlements(conn):
    for table, column, definition in (
        ('accounts', 'canonical_email', "TEXT NOT NULL DEFAULT ''"),
        ('accounts', 'bonus_eligible', 'INTEGER NOT NULL DEFAULT 0'),
        ('identities', 'verified', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        if column not in {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    conn.executescript('''
        CREATE INDEX IF NOT EXISTS idx_accounts_canonical ON accounts(canonical_email);
        CREATE TABLE IF NOT EXISTS entitlement_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), settings_json TEXT NOT NULL,
            updated_at REAL NOT NULL DEFAULT 0, updated_by TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS credit_campaigns (
            campaign_id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            code TEXT UNIQUE, reward_credits INTEGER NOT NULL CHECK(reward_credits>0),
            credit_lifetime_days INTEGER NOT NULL CHECK(credit_lifetime_days>0),
            max_redemptions INTEGER NOT NULL CHECK(max_redemptions>=0),
            budget_credits INTEGER NOT NULL CHECK(budget_credits>=0),
            cost_budget_usd REAL, expires_at REAL, enabled INTEGER NOT NULL DEFAULT 1,
            per_account_limit INTEGER NOT NULL DEFAULT 1 CHECK(per_account_limit>0),
            audience TEXT NOT NULL DEFAULT 'all', target_accounts_json TEXT NOT NULL DEFAULT '[]',
            stacking_group TEXT NOT NULL DEFAULT '', stackable INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL, updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS credit_redemptions (
            redemption_id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            lot_id TEXT NOT NULL, credits INTEGER NOT NULL, idempotency_key TEXT UNIQUE NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_redemptions_campaign ON credit_redemptions(campaign_id,owner_id);
        CREATE TABLE IF NOT EXISTS bonus_claims (
            identity_key TEXT PRIMARY KEY, owner_id TEXT NOT NULL, campaign_id TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS account_plans (
            owner_id TEXT PRIMARY KEY, plan TEXT NOT NULL DEFAULT 'free', expires_at REAL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS entitlement_operations (
            idempotency_key TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
            fingerprint TEXT NOT NULL, result_json TEXT NOT NULL, created_at REAL NOT NULL
        );
    ''')
    conn.execute('INSERT OR IGNORE INTO entitlement_settings(id,settings_json) VALUES(1,?)', (json.dumps(DEFAULTS),))
    conn.execute("""INSERT OR IGNORE INTO credit_campaigns
        (campaign_id,name,kind,code,reward_credits,credit_lifetime_days,max_redemptions,budget_credits,created_at,updated_at)
        VALUES('welcome','Welcome bonus','welcome',NULL,500,30,1000,5000000,0,0)""")
    conn.execute("""INSERT OR IGNORE INTO credit_campaigns
        (campaign_id,name,kind,code,reward_credits,credit_lifetime_days,max_redemptions,budget_credits,enabled,per_account_limit,audience,target_accounts_json,stacking_group,stackable,created_at,updated_at)
        VALUES('early_access','Early Access','promo','EARLYACCESS',2000,30,50,100000,1,1,'all','[]','early_access',1,0,0)""")
    # Existing verified accounts are ineligible for an automatic retroactive grant.
    # Preserve their canonical identities so future aliases cannot claim a new-user award.
    from backend.app.entitlements import canonical_email
    for row in conn.execute("SELECT account_id,email,verified FROM accounts WHERE canonical_email=''").fetchall():
        key = canonical_email(row['email'])
        conn.execute('UPDATE accounts SET canonical_email=? WHERE account_id=?', (key, row['account_id']))
        if row['verified']:
            conn.execute("INSERT OR IGNORE INTO bonus_claims VALUES(?,?,'legacy',0)", ('email:' + key, row['account_id']))

    for row in conn.execute('SELECT i.provider,i.subject,i.owner_id FROM identities i JOIN accounts a ON a.account_id=i.owner_id WHERE a.verified=1 AND a.bonus_eligible=0').fetchall():
        conn.execute("INSERT OR IGNORE INTO bonus_claims VALUES(?,?,'legacy',0)", ('oauth:' + row['provider'] + ':' + row['subject'], row['owner_id']))
