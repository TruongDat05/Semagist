"""Create a local browser-test account only in an isolated disposable database."""
from pathlib import Path
import secrets
import time

from backend.app.core.config import get_settings
from backend.app.core.db import init_db, transaction
from backend.app.routes.accounts import ensure_governance, password_hash


def provision(email: str, password: str) -> str:
    path = Path(get_settings().db_path).resolve()
    if not any(part.startswith('semagist-sh-browser-') for part in path.parts):
        raise RuntimeError('Provisioning requires a disposable browser-test database')
    init_db(str(path))
    account_id = 'acct_' + secrets.token_hex(16)
    now = time.time()
    with transaction(str(path)) as conn:
        conn.execute('''INSERT INTO accounts
            (account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at)
            VALUES (?,?,?,?,?,?,?,1,?)''',
            (account_id,email,password_hash(password),'Browser test user','','','Research',now))
        ensure_governance(conn,account_id,registration_method='browser_test',last_active_at=now)
        conn.execute('INSERT INTO profiles (owner_id,name,research_area) VALUES (?,?,?)',
                     (account_id,'Browser test user','Research'))
    return account_id
