import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { ADMIN_REAUTH_EVENT, fetchWithAdminReauth } from '../src/admin-security.ts';

const originalFetch = globalThis.fetch;
const originalWindow = globalThis.window;
afterEach(() => { globalThis.fetch = originalFetch; globalThis.window = originalWindow; });
const denied = () => Response.json({ detail: { code: 'ADMIN_REAUTH_REQUIRED', message: 'Verify identity' } }, { status: 403 });

test('Admin requests wait for explicit verification and retry only once with the same payload', async () => {
  globalThis.window = new EventTarget();
  let calls = 0;
  let verification;
  window.addEventListener(ADMIN_REAUTH_EVENT, event => { event.preventDefault(); verification = event.detail; });
  const init = { method: 'POST', body: '{"idempotency_key":"same-key"}' };
  globalThis.fetch = async (url, actual) => { assert.equal(actual, init); calls++; return calls === 1 ? denied() : Response.json({ ok: true }); };
  const result = fetchWithAdminReauth('/api/v1/admin/action', init, 'test-session');
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(calls, 1);
  verification.resolve();
  assert.equal((await result).status, 200);
  assert.equal(calls, 2);
});

test('cancellation or a missing dialog never retries an Admin mutation', async () => {
  for (const cancel of [false, true]) {
    globalThis.window = new EventTarget();
    let calls = 0;
    if (cancel) window.addEventListener(ADMIN_REAUTH_EVENT, event => { event.preventDefault(); event.detail.reject(); });
    globalThis.fetch = async () => { calls++; return denied(); };
    assert.equal((await fetchWithAdminReauth('/api/v1/admin/action', { method: 'PATCH' }, 'test-session')).status, 403);
    assert.equal(calls, 1);
  }
});

test('unrelated permission failures do not request reauthentication', async () => {
  globalThis.window = new EventTarget();
  window.addEventListener(ADMIN_REAUTH_EVENT, () => assert.fail('Unexpected reauthentication'));
  globalThis.fetch = async () => Response.json({ detail: 'Administrator privileges required.' }, { status: 403 });
  assert.equal((await fetchWithAdminReauth('/api/v1/admin/action', {}, 'test-session')).status, 403);
});
