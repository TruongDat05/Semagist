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
const { fetchUsageWallet, UsageRefreshTimeout, USAGE_REFRESH_TIMEOUT_MS } = await import('../src/usage-refresh.ts');
const wallet = { balance_credits: 500, plan: { plan: 'free', pro_price_vnd: 50000 } };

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

test('a stalled wallet request times out and aborts its network operation', async () => {
  let requestSignal;
  mock.method(globalThis, 'fetch', async (_, options) => {
    requestSignal = options.signal;
    return new Promise(() => {}); // Deliberately ignores AbortSignal.
  });
  const result = fetchUsageWallet();
  await new Promise(resolve => setImmediate(resolve));
  const rejected = assert.rejects(result, UsageRefreshTimeout);
  mock.timers.tick(USAGE_REFRESH_TIMEOUT_MS);
  await rejected;
  assert.equal(requestSignal.aborted, true);
});

test('the deadline also bounds a stalled response body', async () => {
  mock.method(globalThis, 'fetch', async () => ({ ok: true, json: () => new Promise(() => {}) }));
  const result = fetchUsageWallet();
  await new Promise(resolve => setImmediate(resolve));
  const rejected = assert.rejects(result, UsageRefreshTimeout);
  mock.timers.tick(USAGE_REFRESH_TIMEOUT_MS);
  await rejected;
});

test('the dashboard can retry successfully after timeout without accepting the old late response', async () => {
  let finishOld;
  mock.method(globalThis, 'fetch', () => new Promise(resolve => { finishOld = resolve; }));
  const stale = fetchUsageWallet();
  await new Promise(resolve => setImmediate(resolve));
  const rejected = assert.rejects(stale, UsageRefreshTimeout);
  mock.timers.tick(USAGE_REFRESH_TIMEOUT_MS);
  await rejected;
  mock.restoreAll();
  mock.method(globalThis, 'fetch', async () => Response.json(wallet));
  assert.deepEqual(await fetchUsageWallet(), wallet);
  finishOld(Response.json({ ...wallet, balance_credits: 0 }));
  await assert.rejects(stale, UsageRefreshTimeout);
});

test('closing the dashboard cancels a stalled request immediately', async () => {
  let requestSignal;
  mock.method(globalThis, 'fetch', async (_, options) => {
    requestSignal = options.signal;
    return new Promise(() => {});
  });
  const controller = new AbortController();
  const result = fetchUsageWallet(controller.signal);
  await new Promise(resolve => setImmediate(resolve));
  const rejected = assert.rejects(result, { name: 'AbortError' });
  controller.abort();
  await rejected;
  assert.equal(requestSignal.aborted, true);
  mock.timers.tick(USAGE_REFRESH_TIMEOUT_MS);
});

test('a successful refresh clears its timer and cancellation listener', async () => {
  let requestSignal;
  mock.method(globalThis, 'fetch', async (_, options) => {
    requestSignal = options.signal;
    return Response.json(wallet);
  });
  const controller = new AbortController();
  assert.deepEqual(await fetchUsageWallet(controller.signal), wallet);
  mock.timers.tick(USAGE_REFRESH_TIMEOUT_MS);
  controller.abort();
  assert.equal(requestSignal.aborted, false);
});
