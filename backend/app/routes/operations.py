"""Admin operations reuse SQLite policy, wallet accounting and audit records."""
import json
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.db import get_connection, transaction
from backend.app.core.security import get_current_user, require_admin
from backend.app.retrieval.arxiv_gateway import ArxivPolicy
from backend.app.core.runtime import DEFAULTS, runtime_policy, runtime_overrides, resources

router = APIRouter(tags=['operations'])


class RuntimePolicy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    max_active_runs: int = Field(default=8, ge=1, le=512)
    max_runs_per_user: int = Field(default=2, ge=1, le=32)
    max_sse_per_user: int = Field(default=4, ge=1, le=32)
    sse_queue_size: int = Field(default=128, ge=8, le=1024)
    sse_history_size: int = Field(default=256, ge=8, le=2048)


class CachePolicy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ram_budget_bytes: int = Field(default=2*1024**3, ge=1024**2, le=2*1024**3)
    ssd_budget_bytes: int = Field(default=30*1024**3, ge=1024**2, le=30*1024**3)
    ttl_seconds: int = Field(default=604800, ge=60, le=365*86400)


class OperationsInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    runtime: RuntimePolicy | None = None
    cache: CachePolicy | None = None


@router.get('/admin/operations')
def get_operations(admin=Depends(require_admin)):
    from backend.app.cache.paper_store import cache_policy, cache_metrics
    return {'runtime':runtime_policy(), 'runtime_overrides':runtime_overrides(), 'cache':cache_policy(), 'cache_metrics':cache_metrics(), 'resources':resources()}


@router.get('/admin/operations/arxiv')
def arxiv_operations(admin=Depends(require_admin)):
    from backend.app.retrieval.arxiv_gateway import gateway
    return gateway().snapshot()


@router.put('/admin/operations/arxiv')
def configure_arxiv(value: ArxivPolicy, admin=Depends(require_admin)):
    from backend.app.retrieval.arxiv_gateway import gateway
    from backend.app.entitlements import audit
    with transaction() as conn:
        audit(conn, admin['account_id'], 'update_arxiv_policy', 'system', value.model_dump())
    gateway().configure(value)
    return gateway().snapshot()


@router.put('/admin/operations')
def update_operations(value: OperationsInput, admin=Depends(require_admin)):
    from backend.app.cache.paper_store import cache_policy, configure_cache
    from backend.app.entitlements import audit
    overrides = runtime_overrides()
    if value.runtime is not None:
        patch = value.runtime.model_dump(exclude_unset=True)
        if any(key in patch and patch[key] != configured for key, configured in overrides.items()):
            raise HTTPException(409, 'These runtime limits are set by deployment environment variables. Update the deployment configuration and restart.')
    if value.cache is not None:
        cache_patch = value.cache.model_dump(exclude_unset=True)
        if cache_patch:
            current_cache = cache_policy()
            configure_cache(
                ram_budget_bytes=cache_patch.get('ram_budget_bytes', current_cache['ram_budget_bytes']),
                ssd_budget_bytes=cache_patch.get('ssd_budget_bytes', current_cache['ssd_budget_bytes']),
                ttl_seconds=cache_patch.get('ttl_seconds', current_cache['ttl_seconds']),
            )
    with transaction() as conn:
        if value.runtime is not None:
            runtime_patch = {key: configured for key, configured in value.runtime.model_dump(exclude_unset=True).items()
                             if key not in overrides}
            if runtime_patch:
                row = conn.execute('SELECT value FROM runtime_settings WHERE id=1').fetchone()
                current_runtime = {**DEFAULTS, **(json.loads(row[0]) if row else {})}
                merged_runtime = {**current_runtime, **runtime_patch}
                conn.execute(
                    'INSERT INTO runtime_settings(id, value) VALUES(1, ?) '
                    'ON CONFLICT(id) DO UPDATE SET value=excluded.value',
                    (json.dumps(merged_runtime),),
                )
        audit(conn, admin['account_id'], 'update_runtime_policy', 'system', value.model_dump(exclude_unset=True, exclude_none=True))
    return get_operations(admin)


@router.get('/admin/operations/finance')
def finance(admin=Depends(require_admin)):
    from backend.app.credits import MICRORC, get_credit_settings
    from backend.app.entitlements import list_campaigns
    from backend.app.telemetry.pricing import get_billing_settings
    db = get_connection()
    now = time.time()
    billing = get_billing_settings(db)
    credit_cfg = get_credit_settings(db)
    rate = float(billing['usd_to_vnd_rate'])
    multiplier = float(credit_cfg['pricing_multiplier'])

    from backend.app.telemetry.admin_reporting import legacy_finance_projection
    totals, groups = legacy_finance_projection(db)
    charge = db.execute("SELECT COALESCE(SUM(service_charge_usd),0) FROM credit_holds WHERE status='settled'").fetchone()[0]
    rev_totals = db.execute('''
        SELECT COALESCE(SUM(CASE WHEN revenue_vnd > 0 THEN revenue_vnd ELSE 0 END), 0) AS gross_revenue_vnd,
               COALESCE(SUM(CASE WHEN revenue_vnd < 0 THEN -revenue_vnd ELSE 0 END), 0) AS refunds_vnd,
               COALESCE(SUM(revenue_vnd), 0) AS net_revenue_vnd,
               COALESCE(SUM(CASE WHEN idempotency_key LIKE 'payos:%' AND revenue_vnd > 0 THEN revenue_vnd ELSE 0 END), 0) AS payos_revenue_vnd,
               COALESCE(SUM(CASE WHEN idempotency_key NOT LIKE 'payos:%' AND revenue_vnd > 0 THEN revenue_vnd ELSE 0 END), 0) AS manual_revenue_vnd
        FROM credit_transactions
        WHERE kind IN ('grant', 'adjustment', 'refund', 'revocation')
    ''').fetchone()
    revenue = int(rev_totals['net_revenue_vnd'])
    revenue_by_owner = {
        r['owner_id']: int(r['revenue_vnd'])
        for r in db.execute(
            "SELECT owner_id, COALESCE(SUM(revenue_vnd),0) AS revenue_vnd "
            "FROM credit_transactions WHERE kind IN ('grant', 'adjustment', 'refund', 'revocation') GROUP BY owner_id"
        )
    }

    actual_api_cost_usd = float(totals['actual_api_cost_usd'])
    actual_api_cost_vnd = round(actual_api_cost_usd * rate, 2)
    gross_margin_vnd = round(revenue - actual_api_cost_vnd, 2)

    exposure_rows = db.execute(
        '''SELECT source_type,
                  COALESCE(SUM(remaining_microrc), 0) AS remaining_microrc,
                  COALESCE(SUM(reserved_microrc), 0) AS reserved_microrc
           FROM credit_lots
           WHERE remaining_microrc > 0 AND (expires_at IS NULL OR expires_at > ?)
           GROUP BY source_type''',
        (now,),
    ).fetchall()
    outstanding_by_source = []
    outstanding_microrc = 0
    for er in exposure_rows:
        rem_micro = int(er['remaining_microrc'])
        res_micro = int(er['reserved_microrc'])
        outstanding_microrc += rem_micro
        credits_rem = rem_micro / MICRORC
        nominal_usd = credits_rem / 1000.0
        est_cost_usd = nominal_usd / max(1.0, multiplier)
        outstanding_by_source.append({
            'source_type': er['source_type'],
            'remaining_credits': credits_rem,
            'reserved_credits': res_micro / MICRORC,
            'nominal_usd': nominal_usd,
            'estimated_api_cost_usd': est_cost_usd,
            'estimated_api_cost_vnd': round(est_cost_usd * rate),
        })
    outstanding_credits = outstanding_microrc / MICRORC
    outstanding_nominal_usd = outstanding_credits / 1000.0
    outstanding_estimated_api_cost_usd = outstanding_nominal_usd / max(1.0, multiplier)
    outstanding_estimated_api_cost_vnd = round(outstanding_estimated_api_cost_usd * rate)

    for item in groups['owner_id']:
        item['revenue_vnd'] = revenue_by_owner.get(item['owner_id'],0)
    campaign_allocations = [
        dict(r)
        for r in db.execute('''
            SELECT a.campaign_id,
                   c.name AS campaign_name,
                   l.source_type,
                   COUNT(*) AS allocations,
                   COALESCE(SUM(a.charged_microrc), 0) / 1000000.0 AS charged_credits,
                   COALESCE(SUM(a.actual_cost_usd), 0.0) AS actual_api_cost_usd,
                   COALESCE(SUM(a.service_charge_usd), 0.0) AS service_charge_usd
            FROM credit_allocations a
            JOIN credit_lots l ON l.lot_id = a.lot_id
            LEFT JOIN credit_campaigns c ON c.campaign_id = a.campaign_id
            GROUP BY a.campaign_id, l.source_type
            ORDER BY actual_api_cost_usd DESC, allocations DESC
        ''')
    ]
    recent_transactions = [
        {
            **dict(r),
            'credits': float(r['amount_microrc']) / MICRORC,
        }
        for r in db.execute('''
            SELECT t.transaction_id, t.owner_id, a.email AS owner_email, t.kind,
                   t.amount_microrc, t.lot_id, t.hold_id, t.idempotency_key,
                   t.created_at, t.revenue_vnd
            FROM credit_transactions t
            LEFT JOIN accounts a ON a.account_id = t.owner_id
            ORDER BY t.created_at DESC
            LIMIT 100
        ''')
    ]
    payment_orders_summary = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='payment_orders'").fetchone():
        po_row = db.execute('''
            SELECT COUNT(*) AS total_orders,
                   COALESCE(SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END), 0) AS paid_orders,
                   COALESCE(SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END), 0) AS pending_orders,
                   COALESCE(SUM(CASE WHEN status IN ('amount_mismatch', 'late_payment') THEN 1 ELSE 0 END), 0) AS review_orders,
                   COALESCE(SUM(CASE WHEN status='paid' THEN paid_amount_vnd ELSE 0 END), 0) AS paid_vnd
            FROM payment_orders
        ''').fetchone()
        payment_orders_summary = dict(po_row) if po_row else {}
    errors = [dict(r) for r in db.execute(
        "SELECT id,owner_id,run_id,operation,error_type,status,usage_is_estimated,cost_is_estimated,created_at "
        "FROM usage_ledger WHERE error_type IS NOT NULL ORDER BY id DESC LIMIT 100"
    )]
    return dict(
        usd_to_vnd_rate=rate,
        pricing_multiplier=multiplier,
        credits_per_usd=1000,
        nominal_vnd_per_1k_credits=round(rate),
        estimated_api_cost_vnd_per_1k_credits=round(rate / max(1.0, multiplier)),
        actual_api_cost_usd=actual_api_cost_usd,
        actual_api_cost_vnd=actual_api_cost_vnd,
        provider_billed_cost_usd=float(totals['provider_billed_cost_usd']),
        estimated_api_cost_usd=float(totals['estimated_api_cost_usd']),
        estimated_usage_attempts=int(totals['estimated_usage_attempts']),
        estimated_cost_attempts=int(totals['estimated_cost_attempts']),
        unpriced_attempts=int(totals['unpriced_attempts']),
        total_attempts=int(totals['total_attempts']),
        service_charge_usd=float(charge),
        revenue_vnd=revenue,
        gross_revenue_vnd=int(rev_totals['gross_revenue_vnd']),
        refunds_vnd=int(rev_totals['refunds_vnd']),
        payos_revenue_vnd=int(rev_totals['payos_revenue_vnd']),
        manual_revenue_vnd=int(rev_totals['manual_revenue_vnd']),
        gross_margin_vnd=None,
        gross_margin_pct=None,
        cash_less_known_api_cost_vnd=gross_margin_vnd,
        provider_confirmed_cost_usd=None,
        recognized_revenue_usd=None,
        contribution_profit_usd=None,
        outstanding_credits=outstanding_credits,
        outstanding_nominal_usd=outstanding_nominal_usd,
        outstanding_estimated_api_cost_usd=outstanding_estimated_api_cost_usd,
        outstanding_estimated_api_cost_vnd=outstanding_estimated_api_cost_vnd,
        outstanding_by_source=outstanding_by_source,
        payment_orders_summary=payment_orders_summary,
        recent_transactions=recent_transactions,
        campaigns=list_campaigns(db),
        campaign_allocations=campaign_allocations,
        breakdown=groups,
        error_logs=errors,
        uncertain_attempts=[dict(r) for r in db.execute(
            "SELECT hold_id,owner_id,model,reserved_cost_usd,reserved_microrc,reserved_tokens,created_at "
            "FROM credit_holds WHERE status='uncertain' ORDER BY created_at DESC"
        )],
        cost_note='Known cost uses the shared admin estimate definition and excludes uncertain provider exposure. Legacy provider_billed fields mean stored reported cost, not invoice confirmation. Cash receipts come from the credit transaction ledger. Recognized revenue and contribution profit are unavailable.',
    )


@router.get('/admin/operations/export/{kind}')
def export_operations(kind: str, admin=Depends(require_admin)):
    from backend.app.routes.admin import _csv_response
    tables = {'transactions':'credit_transactions','lots':'credit_lots','allocations':'credit_allocations',
              'feedback':'user_feedback','audit':'admin_audit_logs',
              'payments':'payment_orders','webhooks':'payment_webhook_logs'}
    if kind not in tables:
        raise HTTPException(404,'Export not found.')
    cursor = get_connection().execute('SELECT * FROM '+tables[kind]+' ORDER BY rowid DESC LIMIT 10000')
    return _csv_response('semagist_'+kind+'.csv',[c[0] for c in cursor.description],[list(r) for r in cursor])


class FeedbackInput(BaseModel):
    rating: int = Field(ge=1,le=5)
    comment: str = Field(default='',max_length=2000)
    run_id: str | None = Field(default=None,max_length=100)


@router.get('/account/feedback')
def get_account_feedback(owner: str = Depends(get_current_user)):
    row = get_connection().execute(
        'SELECT id, rating, comment, created_at FROM user_feedback '
        'WHERE owner_id=? AND run_id IS NULL ORDER BY id ASC LIMIT 1',
        (owner,),
    ).fetchone()
    if not row:
        return {'submitted': False, 'review': None}
    return {
        'submitted': True,
        'review': {
            'id': int(row['id']),
            'rating': int(row['rating']),
            'comment': str(row['comment'] or ''),
            'created_at': float(row['created_at']),
        },
    }


@router.post('/account/feedback')
def feedback(value: FeedbackInput, owner: str = Depends(get_current_user)):
    now = time.time()
    comment_clean = value.comment.strip()
    with transaction() as conn:
        if value.run_id:
            if not conn.execute('SELECT 1 FROM runs WHERE run_id=? AND owner_id=?',(value.run_id,owner)).fetchone():
                raise HTTPException(404,'Research request not found.')
        else:
            existing = conn.execute(
                'SELECT id FROM user_feedback WHERE owner_id=? AND run_id IS NULL LIMIT 1',
                (owner,),
            ).fetchone()
            if existing:
                raise HTTPException(409, 'You have already submitted feedback for your account.')
        if conn.execute('SELECT COUNT(*) FROM user_feedback WHERE owner_id=? AND created_at>?',(owner,now-3600)).fetchone()[0]>=20:
            raise HTTPException(429,'Please try submitting feedback later.')
        cur = conn.execute(
            'INSERT INTO user_feedback(owner_id,run_id,rating,comment,created_at,updated_at) VALUES(?,?,?,?,?,?)',
            (owner, value.run_id, value.rating, comment_clean, now, now),
        )
        review_id = int(cur.lastrowid)
    return {
        'status': 'saved',
        'review': {
            'id': review_id,
            'rating': value.rating,
            'comment': comment_clean,
            'created_at': now,
        },
    }
