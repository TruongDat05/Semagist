"""Additive payment and billing unification schema migration."""
import json
import time

from backend.app.core.config import get_settings


def migrate_payment_schema(conn) -> None:
    """Create payOS payment order & webhook log tables and align billing defaults once."""
    # Ensure credit_lots supports 'adjustment' source_type for positive manual adjustments first.
    from backend.app.core.credit_schema import migrate_credit_schema
    migrate_credit_schema(conn)

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS payment_orders (
            order_id TEXT PRIMARY KEY,
            order_code INTEGER NOT NULL UNIQUE,
            owner_id TEXT NOT NULL,
            item_type TEXT NOT NULL CHECK(item_type IN ('pro', 'max')),
            plan_id TEXT NOT NULL CHECK(plan_id IN ('pro', 'max')),
            amount_vnd INTEGER NOT NULL CHECK(amount_vnd > 0),
            currency TEXT NOT NULL DEFAULT 'VND',
            credits_to_grant INTEGER NOT NULL CHECK(credits_to_grant > 0),
            duration_days INTEGER NOT NULL CHECK(duration_days > 0),
            description TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT 'payos',
            payment_link_id TEXT UNIQUE,
            checkout_url TEXT NOT NULL DEFAULT '',
            qr_code TEXT NOT NULL DEFAULT '',
            bin TEXT NOT NULL DEFAULT '',
            account_number TEXT NOT NULL DEFAULT '',
            account_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN (
                'pending', 'processing', 'paid', 'expired', 'cancelled', 'failed', 'amount_mismatch', 'late_payment'
            )),
            paid_amount_vnd INTEGER NOT NULL DEFAULT 0,
            provider_status TEXT NOT NULL DEFAULT 'PENDING',
            provider_reference TEXT NOT NULL DEFAULT '',
            transaction_datetime TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT NOT NULL,
            granted_lot_id TEXT,
            plan_expires_at REAL,
            lot_expires_at REAL,
            failure_reason TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            paid_at REAL,
            fulfilled_at REAL,
            UNIQUE(owner_id, idempotency_key),
            FOREIGN KEY(owner_id) REFERENCES accounts(account_id)
        );
        CREATE INDEX IF NOT EXISTS idx_payment_orders_owner ON payment_orders(owner_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_payment_orders_status ON payment_orders(status, expires_at);
        CREATE INDEX IF NOT EXISTS idx_payment_orders_link ON payment_orders(payment_link_id);

        CREATE TABLE IF NOT EXISTS payment_webhook_logs (
            webhook_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL DEFAULT 'payos',
            order_code INTEGER,
            payment_link_id TEXT NOT NULL DEFAULT '',
            event_type TEXT NOT NULL DEFAULT 'payment_webhook',
            signature_valid INTEGER NOT NULL DEFAULT 0,
            processing_status TEXT NOT NULL,
            http_status INTEGER NOT NULL DEFAULT 200,
            code TEXT NOT NULL DEFAULT '',
            desc TEXT NOT NULL DEFAULT '',
            amount_vnd INTEGER,
            currency TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            raw_payload_json TEXT NOT NULL,
            error_message TEXT NOT NULL DEFAULT '',
            received_at REAL NOT NULL,
            processed_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_webhook_logs_received ON payment_webhook_logs(received_at DESC);
        CREATE INDEX IF NOT EXISTS idx_webhook_logs_order ON payment_webhook_logs(order_code, received_at DESC);
        """
    )

    now = time.time()

    # Align legacy free_tokens_5h=100000 -> 200000 if not yet aligned.
    cs_row = conn.execute("SELECT value_json FROM credit_settings WHERE id=1").fetchone()
    if cs_row:
        cs = json.loads(cs_row["value_json"])
        changed = False
        if cs.get("free_tokens_5h") == 100_000:
            cs["free_tokens_5h"] = 200_000
            changed = True
        if changed:
            conn.execute("UPDATE credit_settings SET value_json=? WHERE id=1", (json.dumps(cs),))

    # Align legacy hardcoded 26000 VND/USD rate with configured USD_TO_VND_RATE (default 25400).
    configured_rate = float(get_settings().usd_to_vnd_rate)
    bs_row = conn.execute("SELECT usd_to_vnd_rate FROM billing_settings WHERE id=1").fetchone()
    if bs_row and abs(float(bs_row["usd_to_vnd_rate"]) - 26000.0) < 1e-6 and abs(configured_rate - 26000.0) > 1e-6:
        conn.execute(
            "UPDATE billing_settings SET usd_to_vnd_rate=?, updated_by='payment_migration' WHERE id=1",
            (configured_rate,),
        )

    # Enable built-in 500-Credit welcome bonus and ensure 2,000-Credit Early Access campaign exists.
    conn.execute(
        "UPDATE credit_campaigns SET enabled=1, reward_credits=500, updated_at=? WHERE campaign_id='welcome' AND enabled=0",
        (now,),
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO credit_campaigns (
            campaign_id, name, kind, code, reward_credits, credit_lifetime_days,
            max_redemptions, budget_credits, cost_budget_usd, expires_at, enabled,
            per_account_limit, audience, target_accounts_json, stacking_group, stackable,
            created_at, updated_at
        ) VALUES (
            'early_access', 'Early Access', 'promo', 'EARLYACCESS', 2000, 30,
            50, 100000, NULL, NULL, 1,
            1, 'all', '[]', 'early_access', 1,
            ?, ?
        )
        """,
        (now, now),
    )
