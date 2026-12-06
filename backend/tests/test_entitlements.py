"""Reward identity, atomic redemption, expiry, idempotency and admin boundaries."""
from concurrent.futures import ThreadPoolExecutor
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import entitlements
from backend.app.core.db import get_connection, transaction
from backend.app.core.entitlement_schema import migrate_entitlements
from backend.app.routes.credits import CampaignInput, GrantInput


def setup_schema():
    from backend.app.core.credit_schema import migrate_credit_schema
    conn = get_connection()
    migrate_credit_schema(conn)
    migrate_entitlements(conn)
    conn.commit()


def account(owner, email=None, *, verified=True, eligible=True):
    email = email or owner + '@example.org'
    with transaction() as conn:
        conn.execute('INSERT INTO accounts(account_id,email,password_hash,full_name,phone,research_interests,verified,created_at) VALUES(?,?,?,?,?,?,?,?)',
                     (owner, email, '', 'Researcher', '', 'science', int(verified), time.time()))
        entitlements.prepare_signup(conn, owner, email)
        if not eligible:
            conn.execute('UPDATE accounts SET bonus_eligible=0 WHERE account_id=?', (owner,))


def test_canonical_and_disposable_welcome_once():
    setup_schema()
    assert entitlements.canonical_email('Research.Name+news@googlemail.com') == 'researchname@gmail.com'
    account('first', 'Research.Name+news@googlemail.com')
    with transaction() as conn:
        result = entitlements.claim_welcome(conn, 'first')
        assert result['credits'] == 500
        assert entitlements.claim_welcome(conn, 'first') is None
    account('alias', 'researchname@gmail.com')
    account('disposable', 'name@mailinator.com')
    with transaction() as conn:
        assert entitlements.claim_welcome(conn, 'alias') is None
        assert entitlements.claim_welcome(conn, 'disposable') is None
    assert get_connection().execute("SELECT COUNT(*) FROM credit_lots WHERE source_type='welcome'").fetchone()[0] == 1


def test_unverified_cannot_claim_and_disabled_welcome_does_not_block_verification():
    setup_schema()
    account('waiting', verified=False)
    with transaction() as conn:
        assert entitlements.claim_welcome(conn, 'waiting') is None
        conn.execute("UPDATE credit_campaigns SET enabled=0 WHERE campaign_id='welcome'")
        conn.execute("UPDATE accounts SET verified=1 WHERE account_id='waiting'")
        assert entitlements.claim_welcome(conn, 'waiting') is None
        assert conn.execute("SELECT verified FROM accounts WHERE account_id='waiting'").fetchone()[0] == 1


@pytest.mark.parametrize('first_email,alias_email', [
    ('Research.Name+one@googlemail.com', 'researchname+two@gmail.com'),
    ('research+one@outlook.com', 'research+two@outlook.com'),
    ('research+one@proton.me', 'research+two@proton.me'),
])
def test_gift_aliases_share_campaign_limit(first_email, alias_email):
    setup_schema()
    account('first', first_email)
    account('alias', alias_email)
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC', reward_credits=100))
    first = entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    assert entitlements.redeem_code('first', 'PUBLIC', 'first-request') == first
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('alias', 'PUBLIC', 'alias-request')
    assert exc.value.status_code == 409
    assert get_connection().execute("SELECT COUNT(*) FROM credit_lots WHERE source_type='promo'").fetchone()[0] == 1


@pytest.mark.parametrize('first_options,second_options', [
    ({'stacking_group': 'launch'}, {'stacking_group': 'launch'}),
    ({'stackable': False}, {}),
    ({}, {'stackable': False}),
])
def test_gift_stacking_rules_apply_across_alias_accounts(first_options, second_options):
    setup_schema()
    account('first', 'research+one@gmail.com')
    account('alias', 'research+two@gmail.com')
    for code, options in (('GROUPONE', first_options), ('GROUPTWO', second_options)):
        entitlements.save_campaign('admin', CampaignInput(name=code, code=code, **options))
    entitlements.redeem_code('first', 'GROUPONE', 'first-request')
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('alias', 'GROUPTWO', 'alias-request')
    assert exc.value.status_code == 409


def test_linking_oauth_after_welcome_records_subject_without_extra_credits():
    setup_schema()
    account('first', 'first@example.org')
    with transaction() as conn:
        entitlements.claim_welcome(conn, 'first')
        conn.execute("INSERT INTO identities(provider,subject,owner_id,display_name,verified) VALUES('github','stable-subject','first','Researcher',1)")
        assert entitlements.claim_welcome(conn, 'first') is None
    assert get_connection().execute("SELECT 1 FROM bonus_claims WHERE identity_key='oauth:github:stable-subject'").fetchone()
    assert get_connection().execute("SELECT COUNT(*) FROM credit_lots WHERE source_type='welcome'").fetchone()[0] == 1


def test_gift_alias_race_has_one_winner_even_with_available_campaign_slots():
    setup_schema()
    account('first', 'research+one@gmail.com')
    account('alias', 'research+two@gmail.com')
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC', max_redemptions=50))
    def redeem(owner):
        try:
            return entitlements.redeem_code(owner, 'PUBLIC', 'same-request')
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(redeem, ('first', 'alias')))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert 409 in results
    assert get_connection().execute("SELECT COUNT(*) FROM credit_redemptions").fetchone()[0] == 1


def test_gift_limit_greater_than_one_is_preserved_across_aliases():
    setup_schema()
    account('first', 'research+one@gmail.com')
    account('alias', 'research+two@gmail.com')
    entitlements.save_campaign('admin', CampaignInput(name='Repeatable', code='REPEAT', per_account_limit=2))
    entitlements.redeem_code('first', 'REPEAT', 'first-request')
    entitlements.redeem_code('alias', 'REPEAT', 'alias-request')
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('alias', 'REPEAT', 'third-request')
    assert exc.value.status_code == 409


@pytest.mark.parametrize('first_email,second_email', [
    ('alice@gmail.com', 'bob@gmail.com'),
    ('research.name@school.edu', 'researchname@school.edu'),
    ('research+one@custom.org', 'research+two@custom.org'),
])
def test_gift_does_not_merge_distinct_mailboxes(first_email, second_email):
    setup_schema()
    account('first', first_email)
    account('second', second_email)
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
    entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    entitlements.redeem_code('second', 'PUBLIC', 'second-request')
    assert get_connection().execute("SELECT COUNT(*) FROM credit_redemptions").fetchone()[0] == 2


@pytest.mark.parametrize('provider', ['google', 'github'])
def test_gift_subject_claim_survives_deleted_account(provider):
    setup_schema()
    account('first', 'old@example.org')
    with transaction() as conn:
        conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name,verified) VALUES(?,?,?,?,1)',
                     (provider, 'stable-subject', 'first', 'Researcher'))
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
    entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    with transaction() as conn:
        conn.execute("DELETE FROM identities WHERE owner_id='first'")
        conn.execute("DELETE FROM accounts WHERE account_id='first'")
    account('replacement', 'new@example.org')
    with transaction() as conn:
        conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name,verified) VALUES(?,?,?,?,1)',
                     (provider, 'stable-subject', 'replacement', 'Researcher'))
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('replacement', 'PUBLIC', 'replacement-request')
    assert exc.value.status_code == 409


def test_linking_provider_after_gift_snapshots_existing_redemptions():
    setup_schema()
    account('first', 'first@example.org')
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
    entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    with transaction() as conn:
        conn.execute("INSERT INTO identities(provider,subject,owner_id,display_name,verified) VALUES('github','linked-later','first','Researcher',1)")
        entitlements.claim_welcome(conn, 'first')
        assert conn.execute('''SELECT 1 FROM credit_redemption_identities i
            JOIN credit_redemptions r USING(redemption_id)
            WHERE identity_key='oauth:github:linked-later' AND r.idempotency_key='redeem:first:first-request' ''').fetchone()


def test_untrusted_provider_email_does_not_block_its_actual_owner():
    setup_schema()
    account('first', 'first@example.org')
    account('second', 'second@example.org')
    with transaction() as conn:
        conn.execute("INSERT INTO identities(provider,subject,owner_id,display_name,email,verified) VALUES('github','linked','first','Researcher','second@example.org',1)")
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
    entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    entitlements.redeem_code('second', 'PUBLIC', 'second-request')


def test_unverified_provider_subject_does_not_consume_someone_elses_reward():
    setup_schema()
    account('first', 'first@example.org')
    account('second', 'second@example.org')
    with transaction() as conn:
        conn.execute("INSERT INTO identities(provider,subject,owner_id,display_name,verified) VALUES('github','unproven','first','Researcher',0)")
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
    entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    with transaction() as conn:
        conn.execute("UPDATE identities SET owner_id='second',verified=1 WHERE subject='unproven'")
    entitlements.redeem_code('second', 'PUBLIC', 'second-request')


def test_reward_migration_backfills_old_redemptions_without_changing_wallets():
    from pathlib import Path
    from backend.app.core.db import init_db
    from backend.app.core.entitlement_schema import migrate_reward_identities
    setup_schema()
    account('first', 'Research.Name+one@gmail.com')
    account('alias', 'researchname+two@gmail.com')
    with transaction() as conn:
        conn.execute("INSERT INTO identities(provider,subject,owner_id,display_name,verified) VALUES('google','legacy-subject','first','Researcher',1)")
    entitlements.save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
    entitlements.redeem_code('first', 'PUBLIC', 'first-request')
    conn = get_connection()
    tables = ('accounts', 'bonus_claims', 'credit_redemptions', 'credit_lots', 'credit_transactions')
    before = {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table} ORDER BY rowid')] for table in tables}
    conn.execute('DROP TABLE credit_redemption_identities')
    conn.execute("DELETE FROM schema_migrations WHERE name='phase9_reward_identities_v1'")
    conn.commit()
    init_db()
    migrate_reward_identities(conn)
    conn.commit()
    assert before == {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table} ORDER BY rowid')] for table in tables}
    identities = {row[0] for row in conn.execute('SELECT identity_key FROM credit_redemption_identities')}
    assert identities == {'email:researchname@gmail.com', 'oauth:google:legacy-subject'}
    backup = conn.execute("SELECT backup_path FROM schema_migrations WHERE name='phase9_reward_identities_v1'").fetchone()[0]
    assert backup and Path(backup).is_file()
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('alias', 'PUBLIC', 'alias-request')
    assert exc.value.status_code == 409


def test_gift_atomic_slots_idempotency_and_stacking():
    setup_schema()
    for owner in ('one', 'two', 'three'):
        account(owner)
    campaign = entitlements.save_campaign('admin', CampaignInput(name='First gift', code='SEMAGIST50', max_redemptions=1, budget_credits=5000))
    def redeem(owner):
        try:
            return entitlements.redeem_code(owner, 'semagist50', 'request-one')
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(redeem, ('one', 'two')))
    winner = next(owner for owner, result in zip(('one', 'two'), results) if isinstance(result, dict))
    assert len([r for r in results if isinstance(r, dict)]) == 1
    assert 409 in results
    repeated = entitlements.redeem_code(winner, 'SEMAGIST50', 'request-one')
    assert repeated['credits'] == 5000
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code(winner, 'SEMAGIST50', 'request-two')
    assert exc.value.status_code == 409
    other = entitlements.save_campaign('admin', CampaignInput(name='Exclusive', code='EXCLUSIVE', stackable=False))
    with pytest.raises(HTTPException):
        entitlements.redeem_code(winner, other['code'], 'request-three')
    assert get_connection().execute('SELECT COUNT(*) FROM credit_redemptions WHERE campaign_id=?', (campaign['campaign_id'],)).fetchone()[0] == 1


def test_targeted_and_expired_gifts():
    setup_schema()
    account('one'); account('two')
    entitlements.save_campaign('admin', CampaignInput(name='Target', code='TARGET', audience='targeted', target_accounts=['one']))
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('two', 'TARGET', 'target-redeem')
    assert exc.value.status_code == 403
    entitlements.save_campaign('admin', CampaignInput(name='Old', code='EXPIRED', expires_at=time.time()-10))
    with pytest.raises(HTTPException) as exc:
        entitlements.redeem_code('one', 'EXPIRED', 'expired-redeem')
    assert exc.value.status_code == 400


def test_pro_and_topup_manual_idempotency_and_audit():
    setup_schema()
    account('one')
    value = GrantInput(source_type='pro', idempotency_key='paid-order-one', revenue_vnd=50000)
    result = entitlements.grant_plan('admin', 'one', value)
    assert result == entitlements.grant_plan('admin', 'one', value)
    assert result['credits'] == 5000
    assert 29*86400 < result['expires_at'] - time.time() <= 30*86400
    row = get_connection().execute("SELECT * FROM account_plans WHERE owner_id='one'").fetchone()
    assert row['plan'] == 'pro'
    with pytest.raises(HTTPException) as exc:
        entitlements.grant_plan('admin', 'one', GrantInput(source_type='pro', idempotency_key='paid-order-one', credits=6000))
    assert exc.value.status_code == 409
    entitlements.grant_plan('admin', 'one', GrantInput(source_type='topup', credits=1000, idempotency_key='paid-order-two'))
    assert get_connection().execute("SELECT COUNT(*) FROM credit_lots WHERE owner_id='one'").fetchone()[0] == 2
    assert get_connection().execute('SELECT COUNT(*) FROM admin_audit_logs').fetchone()[0] == 2


def test_admin_routes_require_verified_admin():
    setup_schema()
    from backend.app.main import app
    with TestClient(app) as client:
        assert client.get('/api/v1/admin/credits/campaigns').status_code == 401
        assert client.post('/api/v1/admin/credits/users/one/grant', headers={'Authorization': 'Bearer ordinary'},
                           json={'source_type': 'pro', 'idempotency_key': 'not-an-admin'}).status_code == 401


def test_campaign_validation_and_legacy_identity_preservation():
    setup_schema()
    with pytest.raises(HTTPException) as exc:
        entitlements.save_campaign('admin', CampaignInput(name='Missing code'))
    assert exc.value.status_code == 422
    account('legacy', 'research.name@gmail.com', eligible=False)
    conn = get_connection()
    conn.execute("INSERT INTO identities(provider,subject,owner_id,display_name) VALUES('google','stable-id','legacy','Researcher')")
    conn.execute("UPDATE accounts SET canonical_email='' WHERE account_id='legacy'")
    migrate_entitlements(conn)
    conn.commit()
    assert conn.execute("SELECT 1 FROM bonus_claims WHERE identity_key='email:researchname@gmail.com'").fetchone()
    assert conn.execute("SELECT 1 FROM bonus_claims WHERE identity_key='oauth:google:stable-id'").fetchone()
    assert conn.execute("SELECT bonus_eligible FROM accounts WHERE account_id='legacy'").fetchone()[0] == 0


def test_real_verification_grants_once_and_admin_rbac(monkeypatch):
    from backend.app.routes import accounts
    from backend.app.main import app
    setup_schema()
    sent = []
    monkeypatch.setattr(accounts, 'deliver_code', lambda email, code: sent.append(code))
    with TestClient(app) as client:
        payload = dict(email='new.researcher+paper@gmail.com', full_name='New Researcher', research_interests='retrieval', password='a long research passphrase')
        response = client.post('/api/v1/auth/register', json=payload)
        assert response.status_code == 200
        challenge = response.json()['registration_id']
        assert not get_connection().execute('SELECT 1 FROM credit_lots').fetchone()
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=sent[-1])).status_code == 200
        owner = get_connection().execute('SELECT account_id FROM accounts WHERE email=?', (payload['email'],)).fetchone()[0]
        assert get_connection().execute('SELECT COUNT(*) FROM credit_lots WHERE owner_id=?', (owner,)).fetchone()[0] == 1
        with transaction() as conn:
            token = accounts.issue_session(conn, owner)
        headers = {'Authorization': 'Bearer ' + token}
        assert client.get('/api/v1/admin/credits/campaigns', headers=headers).status_code == 403
        assert client.get('/api/v1/credits', headers=headers).json()['balance_credits'] == 500
        with transaction() as conn:
            accounts.ensure_governance(conn, owner, role='admin')
        assert client.get('/api/v1/admin/credits/campaigns', headers=headers).status_code == 200
        response = client.post('/api/v1/admin/credits/campaigns', headers=headers, json=dict(name='Gift', code='SEMAGIST50'))
        assert response.status_code == 200
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=sent[-1])).status_code == 400
        assert get_connection().execute('SELECT COUNT(*) FROM credit_lots WHERE owner_id=?', (owner,)).fetchone()[0] == 1


def test_admin_account_has_ultimate_unlimited_credits_and_isolated_controls():
    from backend.app import credits
    from backend.app.core.limits import check_budget_or_raise, check_quota_or_raise, get_remaining_quotas
    from backend.app.routes import accounts
    from backend.app.main import app

    setup_schema()
    account('adm', 'adm@example.org', eligible=False)
    account('usr', 'usr@example.org', eligible=False)
    with transaction() as conn:
        accounts.ensure_governance(conn, 'adm', role='super_admin', is_active=1)
        accounts.ensure_governance(conn, 'usr', role='user', is_active=1)
        adm_token = accounts.issue_session(conn, 'adm')
        usr_token = accounts.issue_session(conn, 'usr')

    # Admin bypasses daily quotas, budget limits, and zero-lot credit checks cleanly
    check_budget_or_raise('adm')
    check_quota_or_raise('adm', 'agent_turns')
    assert get_remaining_quotas('adm')['agent_turns'] is None
    hold = credits.reserve_hold('adm', 'adm-op-1', 'nonexistent-model', 1000, 500)
    assert hold['reserved_microrc'] == 0
    settled = credits.settle_hold(hold['hold_id'], 800, 200)
    assert settled['charged_microrc'] == 0
    assert settled['uncollected_microrc'] == 0

    with TestClient(app) as client:
        adm_wallet = client.get('/api/v1/credits', headers={'Authorization': 'Bearer ' + adm_token})
        assert adm_wallet.status_code == 200
        assert adm_wallet.json()['is_unlimited'] is True
        assert adm_wallet.json()['plan']['plan'] == 'ultimate'
        assert adm_wallet.json()['plan']['unlimited'] is True

        usr_wallet = client.get('/api/v1/credits', headers={'Authorization': 'Bearer ' + usr_token})
        assert usr_wallet.status_code == 200
        assert usr_wallet.json()['is_unlimited'] is False
        assert usr_wallet.json()['plan']['plan'] == 'free'
        # Regular registered users are strictly blocked from admin endpoints
        assert client.get('/api/v1/admin/overview', headers={'Authorization': 'Bearer ' + usr_token}).status_code == 403
        assert client.get('/api/v1/admin/users', headers={'Authorization': 'Bearer ' + usr_token}).status_code == 403
        assert client.get('/api/v1/admin/credits/settings', headers={'Authorization': 'Bearer ' + usr_token}).status_code == 403


def test_credit_overrun_auto_reconciles_gift_code_delete_and_user_handle_search():
    from fastapi import HTTPException
    from backend.app import credits
    from backend.app.agent.model_router import public_run_error
    from backend.app.agent.scope import detect_question_language
    from backend.app.routes import accounts
    from backend.app.main import app

    setup_schema()
    account('adm2', 'adm2@example.org', eligible=False)
    account('usr2', 'usr2@example.org', eligible=False)
    credits.grant_credits('usr2', 50, 'topup', 'grant-usr2')
    with transaction() as conn:
        accounts.ensure_governance(conn, 'adm2', role='admin', is_active=1)
        accounts.ensure_governance(conn, 'usr2', role='user', is_active=1)
        adm_token = accounts.issue_session(conn, 'adm2')

    # Overrun settles automatically from available lots without leaving uncollected debt.
    h1 = credits.reserve_hold('usr2', 'overrun-1', 'chat-model', 100, 100)
    s1 = credits.settle_hold(h1['hold_id'], 100, 1000)
    assert s1['uncollected_microrc'] == 0
    assert s1['charged_microrc'] > h1['reserved_microrc']

    # Legacy stale uncollected_microrc auto-reconciles from wallet lots on reserve_hold;
    # if wallet cannot cover it, raise INSUFFICIENT_CREDITS (not ACCOUNT_RECONCILIATION_REQUIRED).
    h2 = credits.reserve_hold('usr2', 'overrun-2', 'chat-model', 100, 100)
    credits.settle_hold(h2['hold_id'], 100, 100)
    with transaction() as conn:
        conn.execute('UPDATE credit_holds SET uncollected_microrc=? WHERE hold_id=?', (1000, h2['hold_id']))
    h3 = credits.reserve_hold('usr2', 'overrun-3', 'chat-model', 100, 100)
    credits.settle_hold(h3['hold_id'], 100, 100)
    assert get_connection().execute('SELECT uncollected_microrc FROM credit_holds WHERE hold_id=?', (h2['hold_id'],)).fetchone()[0] == 0

    with transaction() as conn:
        conn.execute('UPDATE credit_holds SET uncollected_microrc=? WHERE hold_id=?', (999_999_999_999, h2['hold_id']))
    with pytest.raises(HTTPException) as exc:
        credits.reserve_hold('usr2', 'overrun-empty', 'chat-model', 100, 100)
    assert exc.value.detail['code'] == 'INSUFFICIENT_CREDITS'

    # Query language detection & localized credit error messages
    assert detect_question_language('Giải thích cơ chế attention là gì?') == 'vi'
    assert detect_question_language('Expliquez ce modèle en français ?') == 'fr'
    assert detect_question_language('解释一下注意力机制') == 'zh'
    vi_msg = public_run_error('budget_limited', exc.value, language='vi')
    en_msg = public_run_error('budget_limited', exc.value, language='en')
    assert 'hết Credit' in vi_msg
    assert 'Credits are exhausted' in en_msg

    with TestClient(app) as client:
        headers = {'Authorization': 'Bearer ' + adm_token}
        created = client.post('/api/v1/admin/credits/campaigns', headers=headers, json=dict(name='Temp Promo', code='DELME99'))
        assert created.status_code == 200
        cid = created.json()['campaign_id']
        assert client.delete(f'/api/v1/admin/credits/campaigns/{cid}', headers=headers).status_code == 200
        assert client.delete('/api/v1/admin/credits/campaigns/welcome', headers=headers).status_code == 422

        prof = client.patch('/api/v1/admin/users/usr2/profile', headers=headers, json=dict(full_name='Minh Nguyễn', username='@minh_nguyen'))
        assert prof.status_code == 200
        assert prof.json()['username'] == 'minh_nguyen'

        search_by_handle = client.get('/api/v1/admin/users?q=@minh_nguyen', headers=headers)
        assert search_by_handle.status_code == 200
        assert [u['account_id'] for u in search_by_handle.json()['items']] == ['usr2']

        search_folded = client.get('/api/v1/admin/users?q=minh nguyen', headers=headers)
        assert search_folded.status_code == 200
        assert [u['account_id'] for u in search_folded.json()['items']] == ['usr2']
