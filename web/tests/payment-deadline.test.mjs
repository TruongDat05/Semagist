import assert from 'node:assert/strict';
import { afterEach, beforeEach, mock, test } from 'node:test';

globalThis.location = { protocol: 'https:' };
globalThis.__SEMAGIST_BACKEND_URL__ = '';
const values = new Map();
globalThis.window = {
  sessionStorage: {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  },
};
const { persistAccountSession, clearAccountSession } = await import('../src/account-api.ts');
const { createPaymentOrder, cancelPaymentOrder, CreditsApiError } = await import('../src/credits-api.ts');

beforeEach(async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  await persistAccountSession({
    token: 'usage-refresh-test-session',
    user: { id: 'usage-test', email: 'usage@semagist.test', full_name: 'Usage Test',
      phone: '', personal_info: '', research_interests: 'AI' },
  });
});
afterEach(async () => {
  mock.restoreAll();
  mock.timers.reset();
  await clearAccountSession();
  values.clear();
});

for (const [name, request] of [
  ['create', () => createPaymentOrder('pro', 'stable-idempotency-key')],
  ['cancel', () => cancelPaymentOrder('fixture-order')],
]) {
  test(`stalled payment ${name} settles and aborts without accepting late success`, { timeout: 1000 }, async () => {
    let signal, finish;
    mock.method(globalThis, 'fetch', async (_, options) => {
      signal = options.signal;
      return new Promise(resolve => { finish = resolve; });
    });
    const result = request();
    await new Promise(resolve => setImmediate(resolve));
    const rejected = assert.rejects(result, error => error instanceof CreditsApiError && error.code === 'payment_timeout');
    mock.timers.tick(30000);
    await rejected;
    assert.equal(signal.aborted, true);
    finish(Response.json({ order: { status: 'paid' } }));
    await assert.rejects(result, CreditsApiError);
  });
}

test('repeated create uses the caller idempotency key and clears its deadline on success', async () => {
  const keys = [], signals = [];
  mock.method(globalThis, 'fetch', async (_, options) => {
    keys.push(JSON.parse(options.body).idempotency_key);
    signals.push(options.signal);
    return Response.json({ order: { order_id: 'fixture-order', status: 'pending' } });
  });
  await createPaymentOrder('pro', 'stable-idempotency-key');
  await createPaymentOrder('pro', 'stable-idempotency-key');
  assert.deepEqual(keys, ['stable-idempotency-key', 'stable-idempotency-key']);
  mock.timers.tick(30000);
  assert.ok(signals.every(signal => signal && !signal.aborted));
});
