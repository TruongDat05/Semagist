"""Atomic verified rewards and manual plan grants, using the existing SQLite wallet."""
import hashlib
import json
import time
from datetime import datetime, timezone

from fastapi import HTTPException

from backend.app.core.db import get_connection, transaction
from backend.app.core.entitlement_schema import DEFAULTS


_PLUS_DOMAINS = frozenset({
    'outlook.com', 'hotmail.com', 'live.com',
    'proton.me', 'protonmail.com', 'pm.me',
    'icloud.com', 'me.com', 'mac.com',
    'fastmail.com', 'fastmail.fm',
})


def canonical_email(email):
    local, _, domain = email.strip().casefold().partition('@')
    if domain in ('gmail.com', 'googlemail.com'):
        local, domain = local.split('+', 1)[0].replace('.', ''), 'gmail.com'
    elif domain in _PLUS_DOMAINS:
        local = local.split('+', 1)[0]
    return local + '@' + domain


def settings(conn=None):
    db = conn or get_connection()
    row = db.execute('SELECT settings_json FROM entitlement_settings WHERE id=1').fetchone()
    return DEFAULTS | (json.loads(row['settings_json']) if row else {})


def is_disposable(email, conn=None):
    domain = email.rpartition('@')[2].lower()
    return any(domain == d or domain.endswith('.' + d) for d in settings(conn)['disposable_domains'])


def prepare_signup(conn, owner_id, email):
    """Identity hints come from validated email/verified OAuth, never client eligibility flags."""
    key = canonical_email(email)
    claimed = conn.execute('SELECT 1 FROM bonus_claims WHERE identity_key=?', ('email:' + key,)).fetchone()
    duplicate = conn.execute('SELECT 1 FROM accounts WHERE canonical_email=? AND verified=1 AND account_id!=?', (key, owner_id)).fetchone()
    eligible = not claimed and not duplicate and not is_disposable(email, conn)
    conn.execute('UPDATE accounts SET canonical_email=?,bonus_eligible=? WHERE account_id=?', (key, int(eligible), owner_id))


def _reward_identity_keys(conn, owner, email):
    # Only the account's proven email and stable, verified provider subjects.
    # A linked provider's email may not itself have been verified by its issuer.
    return ['email:' + canonical_email(email)] + [
        'oauth:' + row['provider'] + ':' + row['subject']
        for row in conn.execute(
            'SELECT provider,subject FROM identities WHERE owner_id=? AND verified=1', (owner,)
        ).fetchall()
    ]


def _record_reward_identities(conn, owner, identities):
    # Snapshot existing proofs as well as newly linked subjects. No account FK:
    # deleting an account must not make its rewards claimable again.
    for identity in identities:
        conn.execute('''INSERT OR IGNORE INTO credit_redemption_identities(redemption_id,identity_key)
            SELECT redemption_id,? FROM credit_redemptions WHERE owner_id=?''', (identity, owner))


def audit(conn, actor, action, target, details):
    conn.execute('INSERT INTO admin_audit_logs(actor_id,action,target_id,details_json,created_at) VALUES(?,?,?,?,?)',
                 (actor, action, target, json.dumps(details, sort_keys=True), datetime.now(timezone.utc).isoformat()))


def _campaign_result(row):
    result = dict(row)
    result['enabled'] = bool(result['enabled'])
    result['stackable'] = bool(result['stackable'])
    result['target_accounts'] = json.loads(result.pop('target_accounts_json'))
    return result


def list_campaigns(conn=None):
    from backend.app.credits import get_credit_settings
    from backend.app.telemetry.pricing import get_billing_settings
    db = conn or get_connection()
    rate = float(get_billing_settings(db)['usd_to_vnd_rate'])
    multiplier = float(get_credit_settings(db)['pricing_multiplier'])
    result = []
    for row in db.execute('SELECT * FROM credit_campaigns ORDER BY created_at DESC').fetchall():
        campaign = _campaign_result(row)
        counts = db.execute('SELECT COUNT(*) AS received,COALESCE(SUM(credits),0) AS granted FROM credit_redemptions WHERE campaign_id=?', (row['campaign_id'],)).fetchone()
        lots = db.execute('SELECT COALESCE(SUM(remaining_microrc),0) AS remaining FROM credit_lots WHERE campaign_id=?', (row['campaign_id'],)).fetchone()
        granted_credits = counts['granted']
        remaining_credits = lots['remaining'] / 1000000
        campaign.update(redemptions=counts['received'], granted_credits=granted_credits, remaining_credits=remaining_credits)
        allocation = db.execute('SELECT COALESCE(SUM(charged_microrc),0) AS spent,COALESCE(SUM(actual_cost_usd),0) AS actual_cost,COALESCE(SUM(service_charge_usd),0) AS service_charge FROM credit_allocations WHERE campaign_id=?', (row['campaign_id'],)).fetchone()
        expired = db.execute('SELECT COALESCE(SUM(remaining_microrc-reserved_microrc),0) FROM credit_lots WHERE campaign_id=? AND expires_at<=?', (row['campaign_id'], time.time())).fetchone()[0]
        est_max_cost_usd = (granted_credits / 1000.0) / max(1.0, multiplier)
        est_budget_cost_usd = (int(campaign['budget_credits']) / 1000.0) / max(1.0, multiplier)
        actual_cost_usd = float(allocation['actual_cost'])
        campaign.update(
            used_credits=allocation['spent']/1000000,
            expired_credits=expired/1000000,
            actual_api_cost_usd=actual_cost_usd,
            actual_api_cost_vnd=round(actual_cost_usd * rate),
            service_charge_usd=float(allocation['service_charge']),
            estimated_api_cost_usd=est_max_cost_usd,
            estimated_api_cost_vnd=round(est_max_cost_usd * rate),
            estimated_budget_cost_usd=est_budget_cost_usd,
            estimated_budget_cost_vnd=round(est_budget_cost_usd * rate),
        )
        result.append(campaign)
    return result


def _check_campaign(conn, campaign, owner, now):
    if not campaign or not campaign['enabled'] or (campaign['expires_at'] is not None and campaign['expires_at'] <= now):
        raise HTTPException(400, 'This reward is unavailable or expired.')
    account = conn.execute('SELECT * FROM accounts WHERE account_id=? AND verified=1', (owner,)).fetchone()
    if not account:
        raise HTTPException(403, 'Verify your account before claiming a reward.')
    identities = _reward_identity_keys(conn, owner, account['email'])
    plan = conn.execute("SELECT plan FROM account_plans WHERE owner_id=? AND plan IN ('pro','max') AND expires_at>?", (owner, now)).fetchone()
    if campaign['audience'] == 'pro' and not plan:
        raise HTTPException(403, 'This reward requires an active Research Pro or Research Max plan.')
    if campaign['audience'] == 'max' and (not plan or plan['plan'] != 'max'):
        raise HTTPException(403, 'This reward requires an active Research Max plan.')
    if campaign['audience'] == 'free' and plan:
        raise HTTPException(403, 'This reward is available to Free accounts.')
    if campaign['audience'] == 'targeted' and owner not in json.loads(campaign['target_accounts_json']):
        raise HTTPException(403, 'This account is not eligible for this reward.')
    counts = conn.execute('SELECT COUNT(*) AS n,COALESCE(SUM(credits),0) AS credits FROM credit_redemptions WHERE campaign_id=?', (campaign['campaign_id'],)).fetchone()
    placeholders = ','.join('?' for _ in identities)
    prior = conn.execute('''SELECT r.campaign_id,c.stackable,c.stacking_group
        FROM credit_redemptions r JOIN credit_campaigns c USING(campaign_id)
        WHERE r.owner_id=? OR r.redemption_id IN (
            SELECT redemption_id FROM credit_redemption_identities
            WHERE identity_key IN (''' + placeholders + '))', (owner, *identities)).fetchall()
    own = sum(row['campaign_id'] == campaign['campaign_id'] for row in prior)
    if own >= campaign['per_account_limit']:
        raise HTTPException(409, 'You already claimed this reward.')
    if counts['n'] >= campaign['max_redemptions'] or counts['credits'] + campaign['reward_credits'] > campaign['budget_credits']:
        raise HTTPException(409, 'All rewards in this campaign have been claimed.')
    # Nonstackable campaigns exclude any campaign; a group excludes siblings in that group.
    if any(not campaign['stackable'] or not p['stackable'] or (campaign['stacking_group'] and campaign['stacking_group'] == p['stacking_group']) for p in prior):
        raise HTTPException(409, 'This reward cannot be combined with previously claimed campaigns.')
    return account


def _redeem(conn, campaign, owner, key, now):
    from backend.app.credits import grant_credits
    account = _check_campaign(conn, campaign, owner, now)
    digest = hashlib.sha256(key.encode()).hexdigest()
    lot = grant_credits(owner, campaign['reward_credits'], campaign['kind'], 'campaign:' + digest,
                        expires_at=now + campaign['credit_lifetime_days'] * 86400, campaign_id=campaign['campaign_id'], conn=conn)
    conn.execute('INSERT INTO credit_redemptions VALUES(?,?,?,?,?,?,?)',
                 ('red_' + digest, campaign['campaign_id'], owner, lot['lot_id'], campaign['reward_credits'], key, now))
    _record_reward_identities(conn, owner, _reward_identity_keys(conn, owner, account['email']))
    return {'campaign_id': campaign['campaign_id'], 'credits': campaign['reward_credits'], 'lot_id': lot['lot_id'], 'expires_at': now + campaign['credit_lifetime_days'] * 86400}


def claim_welcome(conn, owner):
    """Run within the verification transaction; canonical and OAuth claims survive account deletion."""
    account = conn.execute('SELECT * FROM accounts WHERE account_id=? AND verified=1', (owner,)).fetchone()
    if not account:
        return None
    identities = _reward_identity_keys(conn, owner, account['email'])
    _record_reward_identities(conn, owner, identities)
    claimed = any(conn.execute('SELECT 1 FROM bonus_claims WHERE identity_key=?', (key,)).fetchone() for key in identities)
    if claimed:
        # Linking after a welcome claim consumes the new subject too, without
        # granting anything or depending on a future migration/server restart.
        for key in identities:
            conn.execute('INSERT OR IGNORE INTO bonus_claims VALUES(?,?,?,?)', (key, owner, 'welcome', time.time()))
    if claimed or is_disposable(account['email'], conn):
        conn.execute('UPDATE accounts SET bonus_eligible=0 WHERE account_id=?', (owner,))
        return None
    if not account['bonus_eligible']:
        return None
    campaign = conn.execute("SELECT * FROM credit_campaigns WHERE campaign_id='welcome'").fetchone()
    now = time.time()
    try:
        result = _redeem(conn, campaign, owner, 'welcome:' + owner, now)
    except HTTPException as error:
        # Disabled/exhausted campaigns never block verification. Eligibility is consumed once.
        if error.status_code not in (400, 403, 409):
            raise
        result = None
    for key in identities:
        conn.execute('INSERT OR IGNORE INTO bonus_claims VALUES(?,?,?,?)', (key, owner, 'welcome', now))
    conn.execute('UPDATE accounts SET bonus_eligible=0 WHERE account_id=?', (owner,))
    return result


def redeem_code(owner, code, idempotency_key):
    from backend.app.routes.accounts import throttle
    throttle('redeem-owner:' + owner, 20, 900)
    code = code.strip().upper()
    key = 'redeem:' + owner + ':' + idempotency_key
    with transaction() as conn:
        prior = conn.execute('SELECT * FROM credit_redemptions WHERE idempotency_key=?', (key,)).fetchone()
        campaign = conn.execute("SELECT * FROM credit_campaigns WHERE code=? AND kind='promo'", (code,)).fetchone()
        if prior:
            if not campaign or prior['campaign_id'] != campaign['campaign_id']:
                raise HTTPException(409, 'This request identifier was already used for a different reward.')
            lot = conn.execute('SELECT expires_at FROM credit_lots WHERE lot_id=?', (prior['lot_id'],)).fetchone()
            return {'campaign_id': prior['campaign_id'], 'credits': prior['credits'], 'lot_id': prior['lot_id'], 'expires_at': lot['expires_at']}
        return _redeem(conn, campaign, owner, key, time.time())


def save_campaign(actor, value, campaign_id=None):
    import secrets
    now = time.time()
    payload = value.model_dump()
    code = payload.pop('code')
    payload['target_accounts_json'] = json.dumps(payload.pop('target_accounts'))
    payload['enabled'] = int(payload['enabled'])
    payload['stackable'] = int(payload['stackable'])
    creating = campaign_id is None
    if creating and not code:
        raise HTTPException(422, 'Enter a gift code.')
    with transaction() as conn:
        if creating:
            if conn.execute('SELECT 1 FROM credit_campaigns WHERE code=?', (code,)).fetchone():
                raise HTTPException(409, 'This gift code already exists.')
            campaign_id = 'camp_' + hashlib.sha256((actor + ':' + code + ':' + secrets.token_hex(8)).encode()).hexdigest()[:24]
            payload.update(campaign_id=campaign_id, kind='promo', code=code, created_at=now, updated_at=now)
            conn.execute('INSERT INTO credit_campaigns(' + ','.join(payload) + ') VALUES(' + ','.join('?' for _ in payload) + ')', tuple(payload.values()))
        else:
            existing = conn.execute('SELECT * FROM credit_campaigns WHERE campaign_id=?', (campaign_id,)).fetchone()
            if not existing:
                raise HTTPException(404, 'Campaign not found.')
            if existing['kind'] == 'welcome':
                code = None
            elif not code:
                raise HTTPException(422, 'Enter a gift code.')
            if code is not None and conn.execute('SELECT campaign_id FROM credit_campaigns WHERE code=? AND campaign_id!=?', (code, campaign_id)).fetchone():
                raise HTTPException(409, 'This gift code already exists.')
            payload['code'] = code
            conn.execute('UPDATE credit_campaigns SET ' + ','.join(k + '=?' for k in payload) + ',updated_at=? WHERE campaign_id=?', (*payload.values(), now, campaign_id))
        audit(conn, actor, 'save_credit_campaign', campaign_id, value.model_dump())
        return _campaign_result(conn.execute('SELECT * FROM credit_campaigns WHERE campaign_id=?', (campaign_id,)).fetchone())


def delete_campaign(actor, campaign_id):
    with transaction() as conn:
        existing = conn.execute('SELECT * FROM credit_campaigns WHERE campaign_id=?', (campaign_id,)).fetchone()
        if not existing:
            raise HTTPException(404, 'Campaign not found.')
        if existing['kind'] == 'welcome' or campaign_id == 'welcome':
            raise HTTPException(422, 'The built-in welcome bonus campaign cannot be deleted; disable it instead.')
        conn.execute('DELETE FROM credit_campaigns WHERE campaign_id=?', (campaign_id,))
        audit(conn, actor, 'delete_credit_campaign', campaign_id, {'code': existing['code'], 'name': existing['name']})
    return {'status': 'deleted', 'campaign_id': campaign_id}


def grant_plan(actor, owner, value):
    from backend.app.credits import grant_credits
    if value.days is not None and value.expires_at is not None:
        raise HTTPException(422, 'Specify either days or an explicit expiry timestamp, not both.')
    now = time.time()
    payload = value.model_dump()
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    key = 'admin-grant:' + actor + ':' + value.idempotency_key
    with transaction() as conn:
        old = conn.execute('SELECT * FROM entitlement_operations WHERE idempotency_key=?', (key,)).fetchone()
        if old:
            if old['owner_id'] != owner or old['fingerprint'] != fingerprint:
                raise HTTPException(409, 'This request identifier was already used for a different grant.')
            return json.loads(old['result_json'])
        if not conn.execute('SELECT 1 FROM accounts WHERE account_id=? AND verified=1', (owner,)).fetchone():
            raise HTTPException(404, 'Verified account not found.')
        config = settings(conn)
        if value.expires_at is not None:
            plan_expires = value.expires_at
            lot_expires = value.expires_at
        elif value.source_type in ('pro', 'max'):
            existing_plan = conn.execute("SELECT plan,expires_at FROM account_plans WHERE owner_id=?", (owner,)).fetchone()
            base = max(now, float(existing_plan['expires_at'])) if existing_plan and existing_plan['plan'] == value.source_type and existing_plan['expires_at'] else now
            days_key = 'max_days' if value.source_type == 'max' else 'pro_days'
            duration_days = value.days or config[days_key]
            plan_expires = base + duration_days * 86400
            lot_expires = now + duration_days * 86400
        else:
            plan_expires = now + (value.days or config['topup_lifetime_days']) * 86400
            lot_expires = plan_expires
        if plan_expires <= now or lot_expires <= now:
            raise HTTPException(422, 'Choose an expiry in the future.')
        credits_key = 'max_credits' if value.source_type == 'max' else 'pro_credits'
        credits = value.credits if value.credits is not None else config[credits_key]
        if value.source_type in ('pro', 'max'):
            conn.execute("INSERT INTO account_plans VALUES(?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET plan=excluded.plan,expires_at=excluded.expires_at,updated_at=excluded.updated_at", (owner, value.source_type, plan_expires, now))
        lot = grant_credits(owner, credits, value.source_type, key, expires_at=lot_expires, revenue_vnd=value.revenue_vnd, conn=conn)
        result = {'owner_id': owner, 'lot_id': lot['lot_id'], 'credits': credits, 'source_type': value.source_type, 'expires_at': plan_expires, 'lot_expires_at': lot_expires}
        conn.execute('INSERT INTO entitlement_operations VALUES(?,?,?,?,?)', (key, owner, fingerprint, json.dumps(result), now))
        audit(conn, actor, 'grant_' + value.source_type, owner, result | {'revenue_vnd': value.revenue_vnd})
        return result


def create_campaign_batch(actor, value):
    """Create a batch of unique promo codes atomically in one transaction."""
    import secrets
    now = time.time()
    prefix = (value.code_prefix or 'PL').strip().upper()
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    created = []
    with transaction() as conn:
        for idx in range(value.count):
            code = None
            for _ in range(16):
                suffix = ''.join(secrets.choice(alphabet) for _ in range(8))
                candidate = f"{prefix}{suffix}"[:64]
                if not conn.execute('SELECT 1 FROM credit_campaigns WHERE code=?', (candidate,)).fetchone():
                    code = candidate
                    break
            if not code:
                raise HTTPException(500, 'Unable to generate unique promo codes.')
            campaign_id = 'camp_' + hashlib.sha256((actor + ':' + code + ':' + secrets.token_hex(8)).encode()).hexdigest()[:24]
            campaign_name = f"{value.name_prefix.strip()} #{idx + 1}"[:120]
            budget_credits = value.reward_credits * value.max_redemptions
            conn.execute(
                '''INSERT INTO credit_campaigns(
                    campaign_id, name, kind, code, reward_credits, credit_lifetime_days,
                    max_redemptions, budget_credits, cost_budget_usd, expires_at, enabled,
                    per_account_limit, audience, target_accounts_json, stacking_group, stackable,
                    created_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (
                    campaign_id, campaign_name, 'promo', code,
                    value.reward_credits, value.credit_lifetime_days,
                    value.max_redemptions, budget_credits, value.cost_budget_usd,
                    value.expires_at, int(value.enabled),
                    value.per_account_limit, value.audience, json.dumps(value.target_accounts),
                    value.stacking_group, int(value.stackable),
                    now, now,
                ),
            )
            created.append(_campaign_result(conn.execute('SELECT * FROM credit_campaigns WHERE campaign_id=?', (campaign_id,)).fetchone()))
        audit(conn, actor, 'create_promo_batch', prefix, {
            'count': len(created),
            'reward_credits': value.reward_credits,
            'max_redemptions': value.max_redemptions,
            'codes': [c['code'] for c in created],
        })
    return {'items': created, 'count': len(created)}


def adjust_credits(actor, owner, value):
    """Atomically apply a positive or negative manual Credit adjustment with audit trail."""
    from decimal import Decimal
    from backend.app.credits import MICRORC, _id, grant_credits, wallet_summary
    now = time.time()
    payload = value.model_dump()
    fingerprint = hashlib.sha256(json.dumps({'owner': owner, **payload}, sort_keys=True).encode()).hexdigest()
    op_key = f"admin-adjust:{owner}:{value.idempotency_key}"
    delta_decimal = Decimal(str(value.amount_credits)) * MICRORC
    if not delta_decimal.is_finite() or delta_decimal == 0 or delta_decimal != delta_decimal.to_integral_value():
        raise HTTPException(422, 'Credit adjustment must be non-zero with at most 6 decimal places.')
    delta_microrc = int(delta_decimal)
    reason = value.reason.strip()
    if len(reason) < 3:
        raise HTTPException(422, 'Provide an adjustment reason of at least 3 characters.')

    with transaction() as conn:
        prior = conn.execute('SELECT * FROM entitlement_operations WHERE idempotency_key=?', (op_key,)).fetchone()
        if prior:
            if prior['owner_id'] != owner or prior['fingerprint'] != fingerprint:
                raise HTTPException(409, 'This request identifier was already used for a different adjustment.')
            return json.loads(prior['result_json'])
        if not conn.execute('SELECT 1 FROM accounts WHERE account_id=?', (owner,)).fetchone():
            raise HTTPException(404, 'Account not found.')

        before_wallet = wallet_summary(owner, conn=conn)
        affected_lots = []

        if delta_microrc > 0:
            if value.revenue_vnd_delta < 0:
                raise HTTPException(422, 'Positive credit adjustments cannot record negative VND revenue.')
            days = value.days or settings(conn)['topup_lifetime_days']
            expires_at = now + days * 86400
            lot = grant_credits(
                owner,
                value.amount_credits,
                'adjustment',
                op_key,
                expires_at=expires_at,
                revenue_vnd=int(value.revenue_vnd_delta),
                transaction_kind='adjustment',
                conn=conn,
            )
            affected_lots.append({'lot_id': lot['lot_id'], 'delta_credits': float(value.amount_credits)})
        else:
            if value.revenue_vnd_delta > 0:
                raise HTTPException(422, 'Negative credit deductions cannot record positive VND revenue.')
            needed = abs(delta_microrc)
            lots = conn.execute(
                '''SELECT * FROM credit_lots
                   WHERE owner_id=? AND remaining_microrc > reserved_microrc
                     AND (expires_at IS NULL OR expires_at > ?)
                   ORDER BY expires_at IS NULL, expires_at, created_at, lot_id''',
                (owner, now),
            ).fetchall()
            available_microrc = sum(int(r['remaining_microrc']) - int(r['reserved_microrc']) for r in lots)
            if available_microrc < needed:
                raise HTTPException(
                    409,
                    f"Cannot deduct {needed / MICRORC:g} Credits: only {available_microrc / MICRORC:g} available unheld Credits remain.",
                )
            remaining = needed
            first_row = True
            for lot in lots:
                if remaining <= 0:
                    break
                take = min(remaining, int(lot['remaining_microrc']) - int(lot['reserved_microrc']))
                if take <= 0:
                    continue
                conn.execute('UPDATE credit_lots SET remaining_microrc=remaining_microrc-? WHERE lot_id=?', (take, lot['lot_id']))
                row_rev = int(value.revenue_vnd_delta) if first_row else 0
                first_row = False
                txn_idempotency = f"{op_key}:{lot['lot_id']}"
                conn.execute(
                    'INSERT INTO credit_transactions VALUES(?,?,?,?,?,?,?,?,?)',
                    (_id('txn_', txn_idempotency), owner, value.kind, -take, lot['lot_id'], None, txn_idempotency, now, row_rev),
                )
                affected_lots.append({'lot_id': lot['lot_id'], 'delta_credits': -(take / MICRORC)})
                remaining -= take

            if value.revoke_plan:
                conn.execute(
                    "INSERT INTO account_plans VALUES(?,?,NULL,?) ON CONFLICT(owner_id) DO UPDATE SET plan='free',expires_at=NULL,updated_at=excluded.updated_at",
                    (owner, 'free', now),
                )

        after_wallet = wallet_summary(owner, conn=conn)
        result = {
            'owner_id': owner,
            'kind': value.kind,
            'amount_credits': delta_microrc / MICRORC,
            'revenue_vnd_delta': int(value.revenue_vnd_delta),
            'reason': reason,
            'order_id': value.order_id,
            'revoke_plan': value.revoke_plan,
            'before_available_credits': before_wallet['available_credits'],
            'after_available_credits': after_wallet['available_credits'],
            'affected_lots': affected_lots,
        }
        conn.execute('INSERT INTO entitlement_operations VALUES(?,?,?,?,?)', (op_key, owner, fingerprint, json.dumps(result), now))
        audit(conn, actor, f"manual_{value.kind}", owner, result)
        return result
