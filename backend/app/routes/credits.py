"""User wallet, promo/Early Access, and administrator entitlement APIs."""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app import entitlements
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import get_current_user, require_admin
from backend.app.core.notebook_limits import NOTEBOOK_LIMITS

router = APIRouter(tags=['credits'])


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class RedeemInput(StrictInput):
    code: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=8, max_length=128)


class CampaignInput(StrictInput):
    name: str = Field(min_length=1, max_length=120)
    code: str | None = Field(default=None, max_length=64)
    reward_credits: int = Field(default=5000, gt=0, le=100000000)
    credit_lifetime_days: int = Field(default=30, ge=1, le=3650)
    max_redemptions: int = Field(default=50, ge=0, le=10000000)
    budget_credits: int = Field(default=250000, ge=0, le=100000000000)
    cost_budget_usd: float | None = Field(default=None, ge=0)
    expires_at: float | None = Field(default=None, gt=0)
    enabled: bool = True
    per_account_limit: int = Field(default=1, ge=1, le=1000)
    audience: Literal['all', 'free', 'pro', 'max', 'targeted'] = 'all'
    target_accounts: list[str] = Field(default_factory=list, max_length=10000)
    stacking_group: str = Field(default='', max_length=64)
    stackable: bool = True

    @field_validator('code')
    @classmethod
    def normalize_code(cls, value):
        if value is not None:
            value = value.strip().upper()
            if not re.fullmatch(r'[A-Z0-9_-]{1,64}', value):
                raise ValueError('Use letters, numbers, underscores or hyphens in gift codes.')
        return value

    @model_validator(mode='after')
    def targets_required(self):
        if self.audience == 'targeted' and not self.target_accounts:
            raise ValueError('Select at least one target account.')
        return self


class BatchCampaignInput(StrictInput):
    name_prefix: str = Field(min_length=1, max_length=100)
    code_prefix: str = Field(default='EARLY-', min_length=1, max_length=24)
    count: int = Field(default=10, ge=1, le=500)
    reward_credits: int = Field(default=2000, gt=0, le=100000000)
    credit_lifetime_days: int = Field(default=30, ge=1, le=3650)
    max_redemptions: int = Field(default=1, ge=1, le=10000000)
    cost_budget_usd: float | None = Field(default=None, ge=0)
    expires_at: float | None = Field(default=None, gt=0)
    enabled: bool = True
    per_account_limit: int = Field(default=1, ge=1, le=1000)
    audience: Literal['all', 'free', 'pro', 'max', 'targeted'] = 'all'
    target_accounts: list[str] = Field(default_factory=list, max_length=10000)
    stacking_group: str = Field(default='', max_length=64)
    stackable: bool = True

    @field_validator('code_prefix')
    @classmethod
    def normalize_prefix(cls, value: str) -> str:
        value = value.strip().upper()
        if not re.fullmatch(r'[A-Z0-9_-]{1,24}', value):
            raise ValueError('Use letters, numbers, underscores or hyphens in code prefixes.')
        return value

    @model_validator(mode='after')
    def batch_targets_required(self):
        if self.audience == 'targeted' and not self.target_accounts:
            raise ValueError('Select at least one target account.')
        return self


class AdjustCreditsInput(StrictInput):
    amount_credits: float = Field(ge=-100000000, le=100000000)
    kind: Literal['adjustment', 'refund', 'revocation'] = 'adjustment'
    reason: str = Field(min_length=3, max_length=1000)
    days: int | None = Field(default=None, ge=1, le=3650)
    revenue_vnd_delta: int = Field(default=0, ge=-10000000000, le=10000000000)
    order_id: str | None = Field(default=None, max_length=128)
    revoke_plan: bool = False
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator('reason')
    @classmethod
    def clean_adjust_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError('Provide an adjustment reason of at least 3 characters.')
        return cleaned


class GrantInput(StrictInput):
    source_type: Literal['pro', 'max', 'topup']
    credits: int | None = Field(default=None, gt=0, le=100000000)
    days: int | None = Field(default=None, ge=1, le=3650)
    expires_at: float | None = Field(default=None, gt=0)
    revenue_vnd: int = Field(default=0, ge=0, le=10000000000)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @model_validator(mode='after')
    def topup_requires_amount(self):
        if self.source_type == 'topup' and self.credits is None:
            raise ValueError('Enter the top-up credit amount.')
        if self.days is not None and self.expires_at is not None:
            raise ValueError('Specify either days or expires_at, not both.')
        return self


class SettingsInput(StrictInput):
    pricing_multiplier: float = Field(default=4, ge=1, le=100)
    usd_to_vnd_rate: float | None = Field(default=None, gt=0, le=1000000)
    free_tokens_5h: int = Field(default=200000, ge=1, le=10**12)
    free_tokens_7d: int = Field(default=1000000, ge=1, le=10**12)
    pro_tokens_5h: int = Field(default=1000000, ge=1, le=10**12)
    pro_tokens_7d: int = Field(default=10000000, ge=1, le=10**12)
    max_tokens_5h: int = Field(default=3000000, ge=1, le=10**12)
    max_tokens_7d: int = Field(default=30000000, ge=1, le=10**12)
    max_active_holds_per_user: int = Field(default=4, ge=1, le=1000)
    pro_price_vnd: int = Field(default=50000, ge=0, le=1000000000)
    pro_days: int = Field(default=30, ge=1, le=3650)
    pro_credits: int = Field(default=5000, ge=1, le=100000000)
    max_price_vnd: int = Field(default=100000, ge=0, le=1000000000)
    max_days: int = Field(default=30, ge=1, le=3650)
    max_credits: int = Field(default=15000, ge=1, le=100000000)
    topup_lifetime_days: int = Field(default=365, ge=1, le=3650)
    signup_ip_limit: int = Field(default=8, ge=1, le=1000)
    signup_window_seconds: int = Field(default=3600, ge=60, le=86400)
    disposable_domains: list[str] = Field(default_factory=lambda: list(entitlements.DEFAULTS['disposable_domains']), max_length=10000)

    @field_validator('disposable_domains')
    @classmethod
    def domains_only(cls, values):
        result = []
        for item in values:
            item = item.strip().lower()
            if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}', item):
                raise ValueError('Enter valid disposable email domains.')
            result.append(item)
        return sorted(set(result))


class ReconcileHoldInput(StrictInput):
    input_tokens: int = Field(default=0, ge=0, le=10**12)
    output_tokens: int = Field(default=0, ge=0, le=10**12)
    cached_tokens: int = Field(default=0, ge=0, le=10**12)
    reasoning_tokens: int = Field(default=0, ge=0, le=10**12)
    verified_zero_cost: bool = False
    evidence_ref: str = Field(min_length=3, max_length=256)
    reason: str = Field(min_length=3, max_length=1000)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator('evidence_ref', 'reason')
    @classmethod
    def non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError('Provide at least 3 non-whitespace characters.')
        return cleaned

    @model_validator(mode='after')
    def token_bounds(self):
        if self.cached_tokens > self.input_tokens:
            raise ValueError('Cached tokens cannot exceed input tokens.')
        if self.reasoning_tokens > self.output_tokens:
            raise ValueError('Reasoning tokens cannot exceed output tokens.')
        return self


def _sanitized_holds(conn, owner: str, limit: int = 50):
    return [
        dict(r)
        for r in conn.execute(
            '''SELECT hold_id, owner_id, operation_key, attempt, model, reserved_microrc,
                      reserved_cost_usd, reserved_tokens, input_tokens, output_tokens,
                      actual_cost_usd, service_charge_usd, charged_microrc, uncollected_microrc,
                      status, created_at, dispatched_at, settled_at
               FROM credit_holds WHERE owner_id=? ORDER BY created_at DESC LIMIT ?''',
            (owner, limit),
        ).fetchall()
    ]


def _public_plan_catalog(conn):
    """Sanitized 3-plan catalog synchronized with backend & admin config (zero internal cost/model fields)."""
    from backend.app.core.config import CHAT_TOKEN_LIMIT, PAID_CHAT_TOKEN_LIMIT
    from backend.app.credits import get_credit_settings
    config = entitlements.settings(conn)
    credit_cfg = get_credit_settings(conn)
    welcome_row = conn.execute(
        "SELECT reward_credits, enabled FROM credit_campaigns WHERE campaign_id='welcome'"
    ).fetchone()
    welcome_credits = int(welcome_row['reward_credits']) if welcome_row and welcome_row['enabled'] else 500
    return [
        {
            'id': 'free',
            'notebook_limit': NOTEBOOK_LIMITS['free'],
            'name': 'Free',
            'price_vnd': 0,
            'duration_days': None,
            'credits': welcome_credits,
            'welcome_bonus': True,
            'tokens_5h': int(credit_cfg['free_tokens_5h']),
            'tokens_7d': int(credit_cfg['free_tokens_7d']),
            'chat_token_limit': CHAT_TOKEN_LIMIT,
            'auto_renew': False,
        },
        {
            'id': 'pro',
            'notebook_limit': NOTEBOOK_LIMITS['pro'],
            'name': 'Research Pro',
            'price_vnd': int(config['pro_price_vnd']),
            'duration_days': int(config['pro_days']),
            'credits': int(config['pro_credits']),
            'welcome_bonus': False,
            'tokens_5h': int(credit_cfg['pro_tokens_5h']),
            'tokens_7d': int(credit_cfg['pro_tokens_7d']),
            'chat_token_limit': PAID_CHAT_TOKEN_LIMIT,
            'auto_renew': False,
        },
        {
            'id': 'max',
            'notebook_limit': NOTEBOOK_LIMITS['max'],
            'name': 'Research Max',
            'price_vnd': int(config['max_price_vnd']),
            'duration_days': int(config['max_days']),
            'credits': int(config['max_credits']),
            'welcome_bonus': False,
            'tokens_5h': int(credit_cfg['max_tokens_5h']),
            'tokens_7d': int(credit_cfg['max_tokens_7d']),
            'chat_token_limit': PAID_CHAT_TOKEN_LIMIT,
            'auto_renew': False,
        },
    ]


@router.get('/credits/plans')
def public_plans():
    from backend.app.payments import is_payments_active
    from backend.app.telemetry.pricing import get_billing_settings
    conn = get_connection()
    rate = float(get_billing_settings(conn)['usd_to_vnd_rate'])
    return {
        'plans': _public_plan_catalog(conn),
        'auto_renew': False,
        'payments_enabled': is_payments_active(),
        'usd_to_vnd_rate': rate,
        'credits_per_usd': 1000,
    }


@router.get('/credits')
def wallet(owner: str = Depends(get_current_user)):
    from backend.app.credits import wallet_summary
    from backend.app.payments import is_payments_active
    from backend.app.telemetry.pricing import get_billing_settings
    conn = get_connection()
    summary = wallet_summary(owner, conn=conn)
    config = entitlements.settings(conn)
    rate = float(get_billing_settings(conn)['usd_to_vnd_rate'])
    payments_enabled = is_payments_active()
    summary['plan'] = {
        **summary['plan'],
        'pro_price_vnd': config['pro_price_vnd'],
        'pro_days': config['pro_days'],
        'pro_credits': config['pro_credits'],
        'max_price_vnd': config['max_price_vnd'],
        'max_days': config['max_days'],
        'max_credits': config['max_credits'],
        'plans': _public_plan_catalog(conn),
        'auto_renew': False,
        'payments_enabled': payments_enabled,
        'usd_to_vnd_rate': rate,
        'message': (
            'Administrator account with Ultimate Credits and unlimited research quotas.'
            if summary.get('is_unlimited')
            else (
                'Upgrade anytime with instant VietQR checkout via payOS. Plans last 30 days with no automatic renewal.'
                if payments_enabled
                else 'Research Pro and Research Max are activated manually by an administrator. Token quotas and Research Credits are enforced together.'
            )
        ),
    }
    # Public wallet details never expose provider pricing or model metadata.
    # Filter before LIMIT so newer settled attempts cannot hide an active hold.
    summary['holds'] = [dict(row) for row in conn.execute(
        "SELECT hold_id, reserved_microrc, reserved_tokens, status, created_at "
        "FROM credit_holds WHERE owner_id=? AND status IN ('reserved','dispatched','uncertain') "
        "ORDER BY created_at DESC LIMIT 25", (owner,),
    )]
    return summary


@router.post('/credits/redeem')
def redeem(value: RedeemInput, owner: str = Depends(get_current_user)):
    return entitlements.redeem_code(owner, value.code, value.idempotency_key)


@router.get('/credits/plan')
def plan(owner: str = Depends(get_current_user)):
    from backend.app.credits import chat_token_limit_for_plan, plan_status
    from backend.app.payments import is_payments_active
    from backend.app.telemetry.pricing import get_billing_settings
    conn = get_connection()
    config = entitlements.settings(conn)
    status = plan_status(owner, conn=conn)
    rate = float(get_billing_settings(conn)['usd_to_vnd_rate'])
    payments_enabled = is_payments_active()
    return {
        **status,
        'chat_token_limit': chat_token_limit_for_plan(status.get('plan')),
        'pro_price_vnd': config['pro_price_vnd'],
        'pro_days': config['pro_days'],
        'pro_credits': config['pro_credits'],
        'max_price_vnd': config['max_price_vnd'],
        'max_days': config['max_days'],
        'max_credits': config['max_credits'],
        'plans': _public_plan_catalog(conn),
        'auto_renew': False,
        'payments_enabled': payments_enabled,
        'usd_to_vnd_rate': rate,
        'message': (
            'Administrator account with Ultimate Credits and unlimited research quotas.'
            if status.get('unlimited')
            else (
                'Upgrade anytime with instant VietQR checkout via payOS. Plans last 30 days with no automatic renewal.'
                if payments_enabled
                else 'Research Pro and Research Max are activated manually by an administrator. Token quotas and Research Credits are enforced together.'
            )
        ),
    }


@router.get('/admin/credits/settings')
def get_settings(admin=Depends(require_admin)):
    from backend.app.credits import get_credit_settings
    from backend.app.telemetry.pricing import get_billing_settings
    conn = get_connection()
    credit_cfg = get_credit_settings(conn)
    billing_cfg = get_billing_settings(conn)
    rate = float(billing_cfg['usd_to_vnd_rate'])
    multiplier = float(credit_cfg['pricing_multiplier'])
    return entitlements.settings(conn) | credit_cfg | {
        'usd_to_vnd_rate': rate,
        'credits_per_usd': 1000,
        'nominal_vnd_per_1k_credits': round(rate),
        'estimated_api_cost_vnd_per_1k_credits': round(rate / max(1.0, multiplier)),
    }


@router.put('/admin/credits/settings')
def put_settings(value: SettingsInput, admin=Depends(require_admin)):
    from backend.app.credits import update_credit_settings
    from backend.app.core.credit_schema import DEFAULT_CREDIT_SETTINGS
    from backend.app.telemetry.pricing import get_billing_settings
    payload = value.model_dump()
    rate_override = payload.pop('usd_to_vnd_rate', None)
    credit_changes = {key: payload.pop(key) for key in DEFAULT_CREDIT_SETTINGS}
    with transaction() as conn:
        try:
            credit_settings = update_credit_settings(admin['account_id'], credit_changes, conn=conn)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if rate_override is not None:
            now_iso = datetime.now(timezone.utc).isoformat()
            current_billing = get_billing_settings(conn)
            conn.execute(
                """INSERT INTO billing_settings (
                       id, usd_to_vnd_rate, daily_budget_usd, monthly_budget_usd,
                       alert_threshold_pct, enforce_hard_cap, updated_at, updated_by
                   ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       usd_to_vnd_rate=excluded.usd_to_vnd_rate,
                       updated_at=excluded.updated_at,
                       updated_by=excluded.updated_by""",
                (
                    float(rate_override),
                    current_billing['daily_budget_usd'],
                    current_billing['monthly_budget_usd'],
                    current_billing['alert_threshold_pct'],
                    1 if current_billing['enforce_hard_cap'] else 0,
                    now_iso,
                    admin['account_id'],
                ),
            )
            entitlements.audit(conn, admin['account_id'], 'update_usd_to_vnd_rate', 'system', {'usd_to_vnd_rate': float(rate_override)})
        conn.execute('UPDATE entitlement_settings SET settings_json=?,updated_at=?,updated_by=? WHERE id=1',
                     (json.dumps(payload), time.time(), admin['account_id']))
        entitlements.audit(conn, admin['account_id'], 'update_entitlement_settings', 'settings', payload)
        rate = float(get_billing_settings(conn)['usd_to_vnd_rate'])
    multiplier = float(credit_settings['pricing_multiplier'])
    return payload | credit_settings | {
        'usd_to_vnd_rate': rate,
        'credits_per_usd': 1000,
        'nominal_vnd_per_1k_credits': round(rate),
        'estimated_api_cost_vnd_per_1k_credits': round(rate / max(1.0, multiplier)),
    }


@router.get('/admin/credits/campaigns')
def campaigns(admin=Depends(require_admin)):
    return {'items': entitlements.list_campaigns()}


@router.post('/admin/credits/campaigns')
def create_campaign(value: CampaignInput, admin=Depends(require_admin)):
    return entitlements.save_campaign(admin['account_id'], value)


@router.post('/admin/credits/campaigns/batch')
def create_campaign_batch(value: BatchCampaignInput, admin=Depends(require_admin)):
    return entitlements.create_campaign_batch(admin['account_id'], value)


@router.put('/admin/credits/campaigns/{campaign_id}')
def edit_campaign(campaign_id: str, value: CampaignInput, admin=Depends(require_admin)):
    if not get_connection().execute('SELECT 1 FROM credit_campaigns WHERE campaign_id=?', (campaign_id,)).fetchone():
        raise HTTPException(404, 'Campaign not found.')
    return entitlements.save_campaign(admin['account_id'], value, campaign_id)


@router.delete('/admin/credits/campaigns/{campaign_id}')
def remove_campaign(campaign_id: str, admin=Depends(require_admin)):
    return entitlements.delete_campaign(admin['account_id'], campaign_id)


@router.post('/admin/credits/users/{owner}/grant')
def grant(owner: str, value: GrantInput, admin=Depends(require_admin)):
    return entitlements.grant_plan(admin['account_id'], owner, value)


@router.post('/admin/credits/users/{owner}/adjust')
def adjust_user_credits(owner: str, value: AdjustCreditsInput, admin=Depends(require_admin)):
    return entitlements.adjust_credits(admin['account_id'], owner, value)


@router.get('/admin/credits/users/{owner}/entitlements')
def user_entitlements(owner: str, admin=Depends(require_admin)):
    from backend.app.credits import wallet_summary
    conn = get_connection()
    row = conn.execute('SELECT * FROM account_plans WHERE owner_id=?', (owner,)).fetchone()
    wallet = wallet_summary(owner, conn=conn)
    return {
        'owner_id': owner,
        'plan': dict(row) if row else None,
        'lots': wallet['lots'],
        'transactions': wallet['transactions'],
        'wallet': wallet,
        'holds': _sanitized_holds(conn, owner, limit=50),
    }


@router.post('/admin/credits/holds/{hold_id}/reconcile')
def reconcile_uncertain_hold(hold_id: str, value: ReconcileHoldInput, admin=Depends(require_admin)):
    from backend.app.credits import MICRORC, hold_price, settle_hold
    payload = value.model_dump()
    fingerprint = hashlib.sha256(
        json.dumps({'hold_id': hold_id, **payload}, sort_keys=True).encode()
    ).hexdigest()
    op_key = f"admin-reconcile:{hold_id}:{value.idempotency_key}"
    now = time.time()

    with transaction() as conn:
        prior = conn.execute(
            'SELECT * FROM entitlement_operations WHERE idempotency_key=?',
            (op_key,),
        ).fetchone()
        if prior:
            if prior['fingerprint'] != fingerprint:
                raise HTTPException(409, 'This request identifier was already used for a different reconciliation.')
            return json.loads(prior['result_json'])

        hold = conn.execute('SELECT * FROM credit_holds WHERE hold_id=?', (hold_id,)).fetchone()
        if not hold:
            raise HTTPException(404, 'Credit hold not found.')
        if hold['status'] in ('settled', 'released'):
            raise HTTPException(409, 'This credit hold is already finalized.')
        if hold['status'] not in ('uncertain', 'dispatched'):
            raise HTTPException(409, f"Credit hold status '{hold['status']}' cannot be reconciled here.")
        if value.input_tokens == 0 and value.output_tokens == 0 and not value.verified_zero_cost:
            raise HTTPException(
                422,
                'Releasing dispatched or uncertain usage with zero tokens requires explicit verified_zero_cost confirmation and evidence.',
            )

        pricing = json.loads(hold['pricing_json'])
        actual_cost, _ = hold_price(
            hold,
            value.input_tokens,
            value.output_tokens,
            value.cached_tokens,
            value.reasoning_tokens,
        )
        usd_to_vnd_rate = pricing.get('usd_to_vnd_rate')
        cost_vnd = round(float(actual_cost) * float(usd_to_vnd_rate), 4) if usd_to_vnd_rate is not None else None
        snapshot_id = pricing.get('snapshot_id')
        reconciled_status = 'reconciled_zero_cost' if (value.input_tokens == 0 and value.output_tokens == 0) else 'reconciled'

        settled = settle_hold(
            hold_id,
            value.input_tokens,
            value.output_tokens,
            value.cached_tokens,
            value.reasoning_tokens,
            reconciled_status,
            conn=conn,
        )
        service_charge = float(settled['service_charge_usd'] or 0.0)
        credits_debited = settled['charged_microrc'] / MICRORC
        uncollected_credits = settled['uncollected_microrc'] / MICRORC

        existing_usage = conn.execute(
            'SELECT id FROM usage_ledger WHERE billing_attempt_id=?',
            (hold_id,),
        ).fetchone()
        if existing_usage:
            conn.execute(
                '''UPDATE usage_ledger
                   SET input_tokens=?, output_tokens=?, cached_tokens=?, reasoning_tokens=?,
                       cost_usd=?, cost_vnd=?, usd_to_vnd_rate=?, pricing_snapshot_id=?,
                       usage_is_estimated=0, cost_is_estimated=1, status=?, error_type=NULL,
                       service_charge_usd=?, credits_debited=?
                   WHERE id=?''',
                (
                    value.input_tokens,
                    value.output_tokens,
                    value.cached_tokens,
                    value.reasoning_tokens,
                    actual_cost,
                    cost_vnd,
                    usd_to_vnd_rate,
                    snapshot_id,
                    reconciled_status,
                    service_charge,
                    credits_debited,
                    existing_usage['id'],
                ),
            )
        else:
            conn.execute(
                '''INSERT INTO usage_ledger (
                       owner_id, run_id, request_id, operation, provider, model,
                       input_tokens, output_tokens, cached_tokens, reasoning_tokens,
                       latency_ms, cost_usd, cost_vnd, usd_to_vnd_rate, pricing_snapshot_id,
                       usage_is_estimated, cost_is_estimated, status, error_type, idempotency_key,
                       created_at, billing_attempt_id, service_charge_usd, credits_debited
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    hold['owner_id'],
                    None,
                    hold['operation_key'],
                    'reconcile',
                    str(pricing.get('provider') or 'default'),
                    hold['model'],
                    value.input_tokens,
                    value.output_tokens,
                    value.cached_tokens,
                    value.reasoning_tokens,
                    0.0,
                    actual_cost,
                    cost_vnd,
                    usd_to_vnd_rate,
                    snapshot_id,
                    0,
                    1,
                    reconciled_status,
                    None,
                    f'funded:{hold_id}',
                    datetime.now(timezone.utc).isoformat(),
                    hold_id,
                    service_charge,
                    credits_debited,
                ),
            )

        result = {
            'hold_id': hold_id,
            'owner_id': hold['owner_id'],
            'status': settled['status'],
            'usage_status': reconciled_status,
            'input_tokens': value.input_tokens,
            'output_tokens': value.output_tokens,
            'cached_tokens': value.cached_tokens,
            'reasoning_tokens': value.reasoning_tokens,
            'verified_zero_cost': value.verified_zero_cost,
            'actual_cost_usd': float(settled['actual_cost_usd'] or 0.0),
            'service_charge_usd': service_charge,
            'credits_debited': credits_debited,
            'uncollected_credits': uncollected_credits,
            'evidence_ref': value.evidence_ref,
            'reason': value.reason,
        }
        conn.execute(
            'INSERT INTO entitlement_operations VALUES(?,?,?,?,?)',
            (op_key, hold['owner_id'], fingerprint, json.dumps(result), now),
        )
        entitlements.audit(conn, admin['account_id'], 'reconcile_credit_hold', hold_id, result)
        return result
