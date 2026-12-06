"""Public wallet holds stay useful without exposing administrator billing details."""
import time

from fastapi.testclient import TestClient

from backend.app import credits
from backend.app.core.db import get_connection, transaction
from backend.app.main import app
from backend.app.routes import accounts


def test_wallet_active_hold_projection_and_admin_details_are_separate():
    with transaction() as db:
        for owner, role in [('public-wallet', 'user'), ('wallet-admin', 'admin')]:
            db.execute(
                'INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                (owner, owner + '@example.org', '', owner, '', '', '', 1, time.time()),
            )
            accounts.ensure_governance(db, owner, role=role)
        user_token = accounts.issue_session(db, 'public-wallet')
        admin_token = accounts.issue_session(db, 'wallet-admin')
    credits.grant_credits('public-wallet', 5000, 'topup', 'public-wallet-seed')
    hold = credits.reserve_hold('public-wallet', 'private-operation', 'chat-model', 1000, 500)
    credits.mark_dispatched(hold['hold_id'])
    credits.reconcile_holds(older_than_seconds=0)
    # More recent completed attempts must not push the outstanding hold off the page.
    for index in range(30):
        attempt = credits.reserve_hold('public-wallet', f'completed-{index}', 'chat-model', 10)
        credits.settle_hold(attempt['hold_id'], 0, 0)
    with TestClient(app) as client:
        response = client.get('/api/v1/credits', headers={'Authorization': 'Bearer ' + user_token})
        assert response.status_code == 200
        public_holds = response.json()['holds']
        assert len(public_holds) == 1
        assert public_holds[0]['hold_id'] == hold['hold_id']
        assert public_holds[0]['status'] == 'uncertain'
        assert public_holds[0]['reserved_microrc'] > 0
        assert set(public_holds[0]) == {'hold_id', 'reserved_microrc', 'reserved_tokens', 'status', 'created_at'}
        private = client.get('/api/v1/admin/credits/users/public-wallet/entitlements',
                             headers={'Authorization': 'Bearer ' + admin_token})
        assert private.status_code == 200
        admin_hold = next(item for item in private.json()['holds'] if item['hold_id'] == hold['hold_id'])
        assert admin_hold['model'] == 'chat-model'
        assert 'actual_cost_usd' in admin_hold
        assert get_connection().execute("SELECT COUNT(*) FROM credit_holds WHERE status='settled'").fetchone()[0] == 30
