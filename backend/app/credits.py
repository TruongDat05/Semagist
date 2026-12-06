"""SQLite wallet, FEFO lots and atomic reservations for physical API attempts.

Amounts use millionths of RC: 1,000 RC = $1 of service. Cash receipts are
recorded separately and are never inferred from promotional credit spending.
"""
from contextlib import contextmanager
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import math
import time

from fastapi import HTTPException
from backend.app.core.db import get_connection, transaction
from backend.app.core.credit_schema import DEFAULT_CREDIT_SETTINGS

MICRORC = 1_000_000
USD_MICRORC = 1_000 * MICRORC


@contextmanager
def _atomic(conn=None):
    if conn is not None:
        yield conn
    else:
        with transaction() as db:
            yield db


def _id(prefix, *parts):
    return prefix + hashlib.sha256(json.dumps(parts, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()[:40]


def _amount(value):
    amount = Decimal(str(value)) * MICRORC
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value() or amount > 10**18:
        raise ValueError('Credits must be positive with at most six decimal places')
    return int(amount)


def _deny(code, message, **extra):
    error = HTTPException(429, {'code': code, 'message': message, **extra})
    error.admission_denied = True
    raise error


def get_credit_settings(conn=None):
    db = conn or get_connection()
    row = db.execute('SELECT value_json FROM credit_settings WHERE id=1').fetchone()
    return {**DEFAULT_CREDIT_SETTINGS, **(json.loads(row[0]) if row else {})}


def update_credit_settings(actor_id, changes, conn=None):
    unknown = set(changes) - set(DEFAULT_CREDIT_SETTINGS)
    if unknown:
        raise ValueError('Unknown credit configuration fields: ' + ', '.join(sorted(unknown)))
    for key, value in changes.items():
        if not isinstance(value, (int,float)) or isinstance(value, bool) or not math.isfinite(value):
            raise ValueError('Credit settings must be finite numbers')
        if key == 'pricing_multiplier':
            if not 1 <= value <= 100:
                raise ValueError('Pricing multiplier must be between 1 and 100')
        elif value < 1 or value != int(value) or value > 10**12:
            raise ValueError('Credit limits must be positive integers')
    with _atomic(conn) as db:
        settings = {**get_credit_settings(db), **changes}
        if settings['free_tokens_5h'] > settings['pro_tokens_5h'] or settings['free_tokens_7d'] > settings['pro_tokens_7d']:
            raise ValueError('Free quota cannot exceed Research Pro quota')
        if 'max_tokens_5h' in changes or 'max_tokens_7d' in changes:
            if settings['pro_tokens_5h'] > settings['max_tokens_5h'] or settings['pro_tokens_7d'] > settings['max_tokens_7d']:
                raise ValueError('Research Pro quota cannot exceed Research Max quota')
        else:
            settings['max_tokens_5h'] = max(settings['max_tokens_5h'], settings['pro_tokens_5h'])
            settings['max_tokens_7d'] = max(settings['max_tokens_7d'], settings['pro_tokens_7d'])
        db.execute('UPDATE credit_settings SET value_json=? WHERE id=1', (json.dumps(settings),))
        db.execute('INSERT INTO admin_audit_logs(actor_id,action,target_id,details_json,created_at) VALUES(?,?,?,?,?)',
                   (actor_id,'update_credit_settings','system',json.dumps(changes),_iso(time.time())))
        return settings


def _iso(stamp):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def _lot(row):
    value = dict(row)
    for name in ('granted','remaining','reserved'):
        value[name+'_credits'] = value[name+'_microrc'] / MICRORC
    return value


def grant_credits(owner_id, credits, source_type, idempotency_key, *, expires_at=None,
                  campaign_id=None, revenue_vnd=0, transaction_kind='grant', conn=None):
    """Grant one immutable identity per issuance; callers may join an existing transaction."""
    amount, now = _amount(credits), time.time()
    if source_type not in {'welcome','promo','pro','max','topup','adjustment'} or not owner_id or not idempotency_key:
        raise ValueError('Invalid credit grant identity or source')
    if transaction_kind not in {'grant', 'adjustment'}:
        raise ValueError('Invalid transaction kind')
    if expires_at is not None and (not math.isfinite(expires_at) or expires_at <= now):
        raise ValueError('Credit expiry must be in the future')
    if not isinstance(revenue_vnd, int) or isinstance(revenue_vnd, bool) or revenue_vnd < 0:
        raise ValueError('Cash revenue must be a nonnegative integer in VND')
    with _atomic(conn) as db:
        previous = db.execute('SELECT * FROM credit_lots WHERE idempotency_key=?',(idempotency_key,)).fetchone()
        if previous:
            if (previous['owner_id'], previous['granted_microrc'], previous['source_type'], previous['campaign_id'],previous['revenue_vnd']) != (owner_id,amount,source_type,campaign_id,revenue_vnd):
                raise ValueError('Idempotency key was used for a different grant')
            return _lot(previous)
        lot_id = _id('lot_',owner_id,idempotency_key)
        db.execute('INSERT OR IGNORE INTO credit_wallets VALUES(?,?)',(owner_id,now))
        db.execute('INSERT INTO credit_lots VALUES(?,?,?,?,?,0,?,?,?,?,?)',
                   (lot_id,owner_id,source_type,amount,amount,expires_at,campaign_id,now,idempotency_key,revenue_vnd))
        db.execute('INSERT INTO credit_transactions VALUES(?,?,?,?,?,?,?,?,?)',
                   (_id('txn_',idempotency_key),owner_id,transaction_kind,amount,lot_id,None,idempotency_key,now,revenue_vnd))
        return _lot(db.execute('SELECT * FROM credit_lots WHERE lot_id=?',(lot_id,)).fetchone())


def is_admin_owner(owner_id, conn=None):
    """Return True when owner_id is an active admin or super_admin account."""
    if not owner_id:
        return False
    db = conn or get_connection()
    has_gov = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_governance'").fetchone()
    if not has_gov:
        return False
    row = db.execute(
        "SELECT role, is_active FROM account_governance WHERE account_id=?",
        (owner_id,),
    ).fetchone()
    return bool(row and row['role'] in ('admin', 'super_admin') and row['is_active'])


def chat_token_limit_for_plan(plan: str | None) -> int:
    from backend.app.core.config import CHAT_TOKEN_LIMIT, PAID_CHAT_TOKEN_LIMIT
    if str(plan or '').lower() in {'pro', 'max', 'ultimate', 'unlimited'}:
        return PAID_CHAT_TOKEN_LIMIT
    return CHAT_TOKEN_LIMIT


def plan_status(owner_id, conn=None, now=None):
    db, now = conn or get_connection(), time.time() if now is None else now
    if is_admin_owner(owner_id, db):
        return {'plan': 'ultimate', 'expires_at': None, 'unlimited': True}
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_plans'").fetchone()
    row = db.execute('SELECT plan,expires_at FROM account_plans WHERE owner_id=?',(owner_id,)).fetchone() if exists else None
    active = bool(row and row['plan'] in ('pro', 'max') and row['expires_at'] and row['expires_at'] > now)
    return {'plan': row['plan'] if active else 'free', 'expires_at': row['expires_at'] if row else None}


def _rolling(owner_id, seconds, db, now):
    cutoff = _iso(now-seconds)
    # Holds are the source of truth for new dispatched requests; legacy telemetry
    # remains included exactly once during migration.
    rows = db.execute('''SELECT created_at,input_tokens+output_tokens AS tokens FROM credit_holds
        WHERE owner_id=? AND created_at>? AND status='settled' ''',(owner_id,now-seconds)).fetchall()
    legacy = db.execute('''SELECT created_at,input_tokens+output_tokens AS tokens FROM usage_ledger
        WHERE owner_id=? AND created_at>? AND billing_attempt_id IS NULL''',(owner_id,cutoff)).fetchall()
    entries = [(r['created_at'],int(r['tokens'])) for r in rows]
    from datetime import datetime
    entries += [(datetime.fromisoformat(r['created_at']).timestamp(),int(r['tokens'])) for r in legacy]
    reserved = db.execute("SELECT COALESCE(SUM(reserved_tokens),0) FROM credit_holds WHERE owner_id=? AND status IN ('reserved','dispatched','uncertain')",(owner_id,)).fetchone()[0]
    return entries, int(reserved)


def rolling_quotas(owner_id, conn=None, now=None):
    db, now = conn or get_connection(), time.time() if now is None else now
    if is_admin_owner(owner_id, db):
        result = {}
        for label, seconds in [('5h', 5 * 3600), ('7d', 7 * 86400)]:
            entries, reserved = _rolling(owner_id, seconds, db, now)
            used = sum(tokens for _, tokens in entries)
            result[label] = {
                'limit': -1,
                'used': used,
                'held': reserved,
                'remaining': -1,
                'reset_at': None,
                'next_recovery_at': None,
                'unlimited': True,
            }
        return result
    plan = plan_status(owner_id,db,now)['plan']
    config = get_credit_settings(db)
    result = {}
    for label,seconds in [('5h',5*3600),('7d',7*86400)]:
        entries, reserved = _rolling(owner_id,seconds,db,now)
        used, limit = sum(tokens for _,tokens in entries),int(config[f'{plan}_tokens_{label}'])
        cumulative, reset = used+reserved, None
        for created,tokens in sorted(entries):
            cumulative -= tokens
            if cumulative < limit:
                reset = created + seconds
                break
        result[label] = {'limit':limit,'used':used,'held':reserved,'remaining':max(0,limit-used-reserved),
                         'reset_at':reset if used+reserved>=limit else None,
                         'next_recovery_at':min((stamp+seconds for stamp,tokens in entries if tokens>0),default=None)}
    return result


def _conversation_usage(owner_id, db):
    """Aggregate settled credit debits per conversation without double-counting multi-attempt ledgers."""
    tables = {
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('usage_ledger', 'runs')"
        ).fetchall()
    }
    if not {'usage_ledger', 'runs'}.issubset(tables):
        return []
    rows = db.execute(
        '''WITH resolved_debits AS (
               SELECT
                   t.transaction_id,
                   t.amount_microrc,
                   t.created_at,
                   COALESCE(
                       (
                           SELECT COALESCE(NULLIF(r.chat_id, ''), NULLIF(u.run_id, ''))
                           FROM usage_ledger u
                           LEFT JOIN runs r ON (
                               (u.run_id IS NOT NULL AND r.run_id = u.run_id)
                               OR (u.request_id IS NOT NULL AND r.request_id = u.request_id AND r.owner_id = t.owner_id)
                           )
                           WHERE t.hold_id IS NOT NULL AND u.billing_attempt_id = t.hold_id
                           ORDER BY r.chat_id IS NULL, u.id DESC
                           LIMIT 1
                       ),
                       NULLIF(t.hold_id, ''),
                       t.transaction_id
                   ) AS conversation_id
               FROM credit_transactions t
               WHERE t.owner_id = ? AND t.kind = 'debit' AND t.amount_microrc < 0
           )
           SELECT
               conversation_id,
               SUM(-amount_microrc) AS used_microrc,
               COUNT(*) AS debit_count,
               MAX(created_at) AS last_used_at
           FROM resolved_debits
           GROUP BY conversation_id
           ORDER BY last_used_at DESC
           LIMIT 100''',
        (owner_id,),
    ).fetchall()
    from backend.app.conversation_titles import conversation_metadata
    metadata=conversation_metadata(db,owner_id,[str(row['conversation_id']) for row in rows])
    return [
        {
            'conversation_id': str(r['conversation_id']),
            **metadata.get(str(r['conversation_id']),dict(title='',paper_title='',can_open=False)),
            'credits_used': r['used_microrc'] / MICRORC,
            'debit_count': int(r['debit_count']),
            'last_used_at': float(r['last_used_at']),
        }
        for r in rows
    ]


def wallet_summary(owner_id, conn=None):
    db, now = conn or get_connection(), time.time()
    lots = db.execute('SELECT * FROM credit_lots WHERE owner_id=? ORDER BY expires_at IS NULL,expires_at,created_at',(owner_id,)).fetchall()
    active = [r for r in lots if r['expires_at'] is None or r['expires_at']>now]
    total = sum(r['remaining_microrc'] for r in active)
    held = sum(r['reserved_microrc'] for r in lots)
    available = sum(r['remaining_microrc']-r['reserved_microrc'] for r in active)
    transactions = [dict(r) for r in db.execute('SELECT * FROM credit_transactions WHERE owner_id=? ORDER BY created_at DESC LIMIT 200',(owner_id,))]
    for item in transactions:
        item['credits'] = item['amount_microrc']/MICRORC
    admin_unlimited = is_admin_owner(owner_id, db)
    return {'balance_credits':total/MICRORC,'available_credits':available/MICRORC,'held_credits':held/MICRORC,
            'is_unlimited':admin_unlimited,
            'rc_per_service_usd':1000,'plan':plan_status(owner_id,db,now),'quotas':rolling_quotas(owner_id,db,now),
            'lots':[_lot(r) for r in lots],'transactions':transactions,
            'conversation_usage':_conversation_usage(owner_id,db)}


def _cost(pricing,input_tokens,output_tokens,cached_tokens=0,reasoning_tokens=0):
    """REFERENCE OpenAI-style counters: cached <= input, reasoning is part of output.

    reasoning_tokens is diagnostic only; never add it to completion/output a
    second time. Provider invoice reconciliation remains necessary for actuals.
    """
    incoming,outgoing = max(0,int(input_tokens)),max(0,int(output_tokens))
    cached = min(max(0,int(cached_tokens)),incoming)
    cache_rate = pricing.get('cached_input_usd_per_1m')
    total = (Decimal(incoming-cached)*Decimal(str(pricing['input_usd_per_1m'])) +
             Decimal(cached)*Decimal(str(cache_rate if cache_rate is not None else pricing['input_usd_per_1m'])) +
             Decimal(outgoing)*Decimal(str(pricing['output_usd_per_1m']))) / Decimal(1_000_000)
    return float(total)


def hold_price(hold, input_tokens, output_tokens, cached_tokens=0, reasoning_tokens=0):
    pricing = json.loads(hold['pricing_json'])
    cost = _cost(pricing,input_tokens,output_tokens,cached_tokens,reasoning_tokens)
    micro = int((Decimal(str(cost))*Decimal(str(hold['pricing_multiplier']))*USD_MICRORC).to_integral_value(rounding=ROUND_CEILING))
    return cost,micro


def _reconcile_uncollected_holds(db, owner_id, now, *, admin_unlimited=False):
    """Collect any prior uncollected overruns from available wallet lots; clear admin rows."""
    if admin_unlimited:
        db.execute('UPDATE credit_holds SET uncollected_microrc=0 WHERE owner_id=? AND uncollected_microrc>0', (owner_id,))
        return
    uncollected_holds = db.execute(
        'SELECT * FROM credit_holds WHERE owner_id=? AND uncollected_microrc>0 ORDER BY created_at, hold_id',
        (owner_id,),
    ).fetchall()
    if not uncollected_holds:
        return
    for hold in uncollected_holds:
        needed = int(hold['uncollected_microrc'])
        if needed <= 0:
            continue
        lots = db.execute(
            '''SELECT * FROM credit_lots WHERE owner_id=? AND remaining_microrc>reserved_microrc
               AND (expires_at IS NULL OR expires_at>?) ORDER BY expires_at IS NULL,expires_at,created_at,lot_id''',
            (owner_id, now),
        ).fetchall()
        collected = 0
        for lot in lots:
            if needed <= 0:
                break
            take = min(needed, lot['remaining_microrc'] - lot['reserved_microrc'])
            if take <= 0:
                continue
            db.execute('UPDATE credit_lots SET remaining_microrc=remaining_microrc-? WHERE lot_id=?', (take, lot['lot_id']))
            if not db.execute('SELECT 1 FROM credit_allocations WHERE hold_id=? AND lot_id=?', (hold['hold_id'], lot['lot_id'])).fetchone():
                total_charge_microrc = max(1, int(hold['charged_microrc'] or 0) + int(hold['uncollected_microrc'] or 0))
                fraction = take / total_charge_microrc
                db.execute(
                    'INSERT INTO credit_allocations VALUES(?,?,?,?,?,?,?)',
                    (
                        hold['hold_id'],
                        lot['lot_id'],
                        lot['campaign_id'],
                        take,
                        float(hold['actual_cost_usd'] or 0.0) * fraction,
                        float(hold['service_charge_usd'] or 0.0) * fraction,
                        now,
                    ),
                )
            db.execute(
                'INSERT INTO credit_transactions VALUES(?,?,?,?,?,?,?,?,0)',
                (
                    _id('txn_', hold['hold_id'], lot['lot_id'], 'reconcile', now),
                    owner_id,
                    'debit',
                    -take,
                    lot['lot_id'],
                    hold['hold_id'],
                    f"reconcile:{hold['hold_id']}:{lot['lot_id']}:{hold['uncollected_microrc']}:{int(now * 1000000)}",
                    now,
                ),
            )
            collected += take
            needed -= take
        if collected > 0:
            db.execute(
                'UPDATE credit_holds SET charged_microrc=charged_microrc+?,uncollected_microrc=uncollected_microrc-? WHERE hold_id=?',
                (collected, collected, hold['hold_id']),
            )


def reserve_hold(owner_id, operation_key, model, input_tokens, output_tokens=0, *, conn=None, new_attempt=False, cancel_event=None):
    """Atomically reserve wallet lots, rolling token quota and global API budget.

    Repeating a logical key returns its original hold. The provider adapter uses
    new_attempt=True only when making another physical API request.
    """
    from backend.app.telemetry.pricing import get_active_pricing_snapshot, get_billing_settings
    if (not operation_key or not owner_id or any(not isinstance(t,int) or isinstance(t,bool) or t<0 or t>10**12 for t in (input_tokens,output_tokens))):
        raise ValueError('Invalid hold identity or tokens')
    now = time.time()
    with _atomic(conn) as db:
        if cancel_event is not None and cancel_event.is_set():
            return None
        previous = db.execute('SELECT * FROM credit_holds WHERE owner_id=? AND operation_key=? ORDER BY attempt DESC LIMIT 1',(owner_id,operation_key)).fetchone()
        if previous and not new_attempt:
            if previous['model'] != model or previous['reserved_tokens'] != input_tokens+output_tokens:
                raise ValueError('Idempotency key was used for a different request')
            return dict(previous)
        attempt = previous['attempt']+1 if previous else 1
        admin_unlimited = is_admin_owner(owner_id, db)
        pricing = get_active_pricing_snapshot(model,conn=db)
        if not pricing:
            billing = get_billing_settings(db)
            capped = billing.get('enforce_hard_cap', True) and any(billing.get(w + '_budget_usd') is not None for w in ('daily', 'monthly'))
            if not admin_unlimited or capped:
                _deny('PRICING_UNAVAILABLE','This operation is temporarily unavailable. Please contact support.')
            pricing = {'provider': 'default', 'model': model, 'input_usd_per_1m': 0.0, 'output_usd_per_1m': 0.0}
        settings = get_credit_settings(db)
        cost = _cost(pricing,input_tokens,output_tokens)
        multiplier = settings['pricing_multiplier']
        tokens = input_tokens+output_tokens
        # Global provider budgets apply to every role, including zero-debit Admins.
        from backend.app.core.limits import get_user_limits
        user_limits = get_user_limits(owner_id,conn=db)
        billing = get_billing_settings(db)
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc)
        for window,start in [('daily',today.replace(hour=0,minute=0,second=0,microsecond=0)),
                             ('monthly',today.replace(day=1,hour=0,minute=0,second=0,microsecond=0))]:
            since = start.timestamp()
            for scope in (('global',) if admin_unlimited else ('global','user')):
                owner_clause,params = (' AND owner_id=?',[owner_id]) if scope=='user' else ('',[])
                old = db.execute(f'''SELECT COALESCE(SUM(cost_usd),0),COALESCE(SUM(input_tokens+output_tokens),0)
                    FROM usage_ledger WHERE created_at>=? AND billing_attempt_id IS NULL{owner_clause}''',[_iso(since),*params]).fetchone()
                spent = db.execute(f'''SELECT COALESCE(SUM(CASE WHEN status='settled' THEN actual_cost_usd ELSE reserved_cost_usd END),0),
                    COALESCE(SUM(CASE WHEN status='settled' THEN input_tokens+output_tokens ELSE reserved_tokens END),0)
                    FROM credit_holds WHERE (status IN ('reserved','dispatched','uncertain') OR (status='settled' AND settled_at>=?)){owner_clause}''',[since,*params]).fetchone()
                limit = billing.get(window+'_budget_usd') if scope=='global' and billing.get('enforce_hard_cap',True) else user_limits.get(window+'_cost_limit_usd') if scope=='user' else None
                if limit is not None and old[0]+spent[0]+cost > limit+1e-12:
                    _deny('SERVICE_BUDGET_REACHED','The current research budget has been reached. Please try later or contact support.')
                token_limit = user_limits.get(window+'_token_limit') if scope=='user' else None
                if token_limit is not None and old[1]+spent[1]+tokens > token_limit:
                    _deny('TOKEN_LIMIT_REACHED','Your current research token limit has been reached.')
        if admin_unlimited:
            _reconcile_uncollected_holds(db, owner_id, now, admin_unlimited=True)
            hold_id = _id('hold_',owner_id,operation_key,attempt)
            db.execute('''INSERT INTO credit_holds(hold_id,owner_id,operation_key,attempt,model,pricing_json,
                pricing_multiplier,reserved_microrc,reserved_cost_usd,reserved_tokens,status,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,'reserved',?)''',
                (hold_id,owner_id,operation_key,attempt,model,json.dumps(pricing),multiplier,0,cost,tokens,now))
            return dict(db.execute('SELECT * FROM credit_holds WHERE hold_id=?',(hold_id,)).fetchone())
        amount = int((Decimal(str(cost))*Decimal(str(multiplier))*USD_MICRORC).to_integral_value(rounding=ROUND_CEILING))
        active = db.execute("SELECT COUNT(*) FROM credit_holds WHERE owner_id=? AND status IN ('reserved','dispatched','uncertain')",(owner_id,)).fetchone()[0]
        if active >= settings['max_active_holds_per_user']:
            _deny('TOO_MANY_OPERATIONS','Please wait for your active research operations to finish.')
        _reconcile_uncollected_holds(db, owner_id, now, admin_unlimited=False)
        if db.execute('SELECT 1 FROM credit_holds WHERE owner_id=? AND uncollected_microrc>0 LIMIT 1',(owner_id,)).fetchone():
            _deny('INSUFFICIENT_CREDITS','Your Credits are exhausted. Please top up Credits or redeem a gift code to continue.')
        quotas = rolling_quotas(owner_id,db,now)
        for label in ('7d', '5h'):
            value = quotas.get(label)
            if not value or value.get('unlimited'):
                continue
            if value['remaining'] < tokens:
                if label == '7d':
                    _deny(
                        'ROLLING_TOKEN_LIMIT',
                        'You have reached your weekly token quota (7 days). Check Usage for recovery times or top up Credits.',
                        quota_window='7d',
                    )
                _deny(
                    'ROLLING_TOKEN_LIMIT',
                    'You have reached your token quota for the current 5-hour window. Check Usage for recovery times or top up Credits.',
                    quota_window='5h',
                )
        lots = db.execute('''SELECT * FROM credit_lots WHERE owner_id=? AND remaining_microrc>reserved_microrc
            AND (expires_at IS NULL OR expires_at>?) ORDER BY expires_at IS NULL,expires_at,created_at,lot_id''',(owner_id,now)).fetchall()
        if sum(r['remaining_microrc']-r['reserved_microrc'] for r in lots)<amount:
            _deny('INSUFFICIENT_CREDITS','You do not have enough Credits for this operation. Check Usage & Billing or redeem a gift code.')
        planned,remaining = [],amount
        for lot in lots:
            take = min(remaining,lot['remaining_microrc']-lot['reserved_microrc'])
            if not take:
                break
            planned.append((lot,take))
            remaining -= take
        campaigns = {}
        for lot,take in planned:
            if lot['campaign_id']:
                campaigns[lot['campaign_id']] = campaigns.get(lot['campaign_id'],0)+take
        if campaigns and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='credit_campaigns'").fetchone():
            for campaign,share in campaigns.items():
                config = db.execute('SELECT cost_budget_usd FROM credit_campaigns WHERE campaign_id=?',(campaign,)).fetchone()
                if config and config['cost_budget_usd'] is not None:
                    used = db.execute('SELECT COALESCE(SUM(actual_cost_usd),0) FROM credit_allocations WHERE campaign_id=?',(campaign,)).fetchone()[0]
                    pending = db.execute("""SELECT COALESCE(SUM(h.reserved_cost_usd*hl.reserved_microrc/MAX(1.0,h.reserved_microrc)),0)
                        FROM credit_holds h JOIN credit_hold_lots hl USING(hold_id) JOIN credit_lots l USING(lot_id)
                        WHERE l.campaign_id=? AND h.status IN ('reserved','dispatched','uncertain')""",(campaign,)).fetchone()[0]
                    if used+pending+cost*share/max(1,amount)>config['cost_budget_usd']+1e-12:
                        _deny('CAMPAIGN_BUDGET_REACHED','The credit campaign usage budget has been reached. Please contact support.')
        hold_id = _id('hold_',owner_id,operation_key,attempt)
        db.execute('''INSERT INTO credit_holds(hold_id,owner_id,operation_key,attempt,model,pricing_json,
            pricing_multiplier,reserved_microrc,reserved_cost_usd,reserved_tokens,status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,'reserved',?)''',
            (hold_id,owner_id,operation_key,attempt,model,json.dumps(pricing),multiplier,amount,cost,tokens,now))
        for lot,take in planned:
            db.execute('UPDATE credit_lots SET reserved_microrc=reserved_microrc+? WHERE lot_id=?',(take,lot['lot_id']))
            db.execute('INSERT INTO credit_hold_lots VALUES(?,?,?)',(hold_id,lot['lot_id'],take))
        db.execute('INSERT INTO credit_transactions VALUES(?,?,?,?,?,?,?,?,0)',
                   (_id('txn_',hold_id,'hold'),owner_id,'hold',-amount,None,hold_id,'hold:'+hold_id,now))
        return dict(db.execute('SELECT * FROM credit_holds WHERE hold_id=?',(hold_id,)).fetchone())


def mark_dispatched(hold_id, conn=None, *, cancel_event=None):
    with _atomic(conn) as db:
        if cancel_event is not None and cancel_event.is_set():
            return False
        cur = db.execute("UPDATE credit_holds SET status='dispatched',dispatched_at=? WHERE hold_id=? AND status='reserved'",(time.time(),hold_id))
        return bool(cur.rowcount)


def settle_hold(hold_id, input_tokens, output_tokens, cached_tokens=0, reasoning_tokens=0, status='success', *, conn=None):
    """Settle once; release unused reservations without losing campaign attribution."""
    with _atomic(conn) as db:
        hold = db.execute('SELECT * FROM credit_holds WHERE hold_id=?',(hold_id,)).fetchone()
        if not hold:
            raise ValueError('Unknown hold')
        if hold['status'] in ('settled','released'):
            return dict(hold)
        actual_cost,charge = hold_price(hold,input_tokens,output_tokens,cached_tokens,reasoning_tokens)
        admin_unlimited = is_admin_owner(hold['owner_id'], db) and hold['reserved_microrc'] == 0
        now,remaining = time.time(),min(charge,hold['reserved_microrc'])
        charged = 0 if admin_unlimited else remaining
        lot_debits = {}
        rows = db.execute('''SELECT h.*,l.campaign_id FROM credit_hold_lots h JOIN credit_lots l USING(lot_id)
            WHERE hold_id=? ORDER BY l.expires_at IS NULL,l.expires_at,l.created_at,l.lot_id''',(hold_id,)).fetchall()
        for lot in rows:
            take = min(remaining,lot['reserved_microrc'])
            db.execute('UPDATE credit_lots SET reserved_microrc=reserved_microrc-?,remaining_microrc=remaining_microrc-? WHERE lot_id=?',
                       (lot['reserved_microrc'],take,lot['lot_id']))
            if take:
                prev_campaign, prev_take = lot_debits.get(lot['lot_id'], (lot['campaign_id'], 0))
                lot_debits[lot['lot_id']] = (prev_campaign, prev_take + take)
            remaining -= take
        if not admin_unlimited and charge > charged:
            overrun = charge - charged
            extra_lots = db.execute('''SELECT * FROM credit_lots WHERE owner_id=? AND remaining_microrc>reserved_microrc
                AND (expires_at IS NULL OR expires_at>?) ORDER BY expires_at IS NULL,expires_at,created_at,lot_id''',
                (hold['owner_id'], now)).fetchall()
            for extra_lot in extra_lots:
                if overrun <= 0:
                    break
                take_extra = min(overrun, extra_lot['remaining_microrc'] - extra_lot['reserved_microrc'])
                if take_extra <= 0:
                    continue
                db.execute('UPDATE credit_lots SET remaining_microrc=remaining_microrc-? WHERE lot_id=?', (take_extra, extra_lot['lot_id']))
                prev_campaign, prev_take = lot_debits.get(extra_lot['lot_id'], (extra_lot['campaign_id'], 0))
                lot_debits[extra_lot['lot_id']] = (prev_campaign, prev_take + take_extra)
                charged += take_extra
                overrun -= take_extra
        for lot_id, (campaign_id, take_total) in lot_debits.items():
            # Allocate the complete provider cost across held + overrun-collected lots.
            fraction = take_total/charged if charged else 0
            db.execute('INSERT INTO credit_allocations VALUES(?,?,?,?,?,?,?)',
                       (hold_id,lot_id,campaign_id,take_total,actual_cost*fraction,charge/USD_MICRORC*fraction,now))
            db.execute('INSERT INTO credit_transactions VALUES(?,?,?,?,?,?,?,?,0)',
                       (_id('txn_',hold_id,lot_id),hold['owner_id'],'debit',-take_total,lot_id,hold_id,'settle:'+hold_id+':'+lot_id,now))
        uncollected = 0 if admin_unlimited else max(0,charge-charged)
        service_charge = 0.0 if admin_unlimited else charge/USD_MICRORC
        db.execute("""UPDATE credit_holds SET status='settled',input_tokens=?,output_tokens=?,actual_cost_usd=?,
            service_charge_usd=?,charged_microrc=?,uncollected_microrc=?,settled_at=? WHERE hold_id=?""",
            (max(0,int(input_tokens)),max(0,int(output_tokens)),actual_cost,service_charge,charged,uncollected,now,hold_id))
        return dict(db.execute('SELECT * FROM credit_holds WHERE hold_id=?',(hold_id,)).fetchone())


def release_hold(hold_id,conn=None):
    """Only undispatched reservations can be released without upstream reconciliation."""
    with _atomic(conn) as db:
        hold = db.execute('SELECT * FROM credit_holds WHERE hold_id=?',(hold_id,)).fetchone()
        if not hold or hold['status'] == 'released':
            return
        if hold['status'] != 'reserved':
            raise ValueError('Dispatched usage needs reconciliation before funds can be released')
        for lot in db.execute('SELECT * FROM credit_hold_lots WHERE hold_id=?',(hold_id,)):
            db.execute('UPDATE credit_lots SET reserved_microrc=reserved_microrc-? WHERE lot_id=?',(lot['reserved_microrc'],lot['lot_id']))
        db.execute("UPDATE credit_holds SET status='released',settled_at=? WHERE hold_id=?",(time.time(),hold_id))
        db.execute('INSERT INTO credit_transactions VALUES(?,?,?,?,?,?,?,?,0)',
                   (_id('txn_',hold_id,'release'),hold['owner_id'],'release',hold['reserved_microrc'],None,hold_id,'release:'+hold_id,time.time()))


def reconcile_holds(*,older_than_seconds=900,conn=None):
    """Crash recovery is conservative: uncertain dispatched requests retain funds/budget."""
    with _atomic(conn) as db:
        stale = db.execute("SELECT * FROM credit_holds WHERE status IN ('reserved','dispatched') AND created_at<?",(time.time()-older_than_seconds,)).fetchall()
        released,uncertain = 0,0
        for hold in stale:
            if hold['status']=='reserved':
                release_hold(hold['hold_id'],conn=db)
                released+=1
            else:
                db.execute("UPDATE credit_holds SET status='uncertain' WHERE hold_id=?",(hold['hold_id'],))
                uncertain+=1
        return {'released':released,'uncertain':uncertain}
