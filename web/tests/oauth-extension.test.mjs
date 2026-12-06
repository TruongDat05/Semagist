import assert from 'node:assert/strict';
import { afterEach, test, mock } from 'node:test';

const origin = 'chrome-extension://' + 'a'.repeat(32);
const redirect = 'https://' + 'a'.repeat(32) + '.chromiumapp.org/oauth';
const data = new Map();
let reloaded = false;
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
globalThis.location = { protocol: 'chrome-extension:', origin, pathname: '/workspace/index.html' };
globalThis.window = { location: { ...globalThis.location, hash: '', reload() { reloaded = true; } },
  sessionStorage: { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key) } };
globalThis.chrome = { identity: {
  getRedirectURL(suffix) { assert.equal(suffix, 'oauth'); return redirect; },
  async launchWebAuthFlow(options) { assert.ok(options.interactive); assert.match(options.url, /^https:\/\/github.com\//); return redirect + '#state=server-state&oauth_ticket=browser-ticket'; },
} };
const api = await import('../src/account-api.ts');
afterEach(() => { mock.restoreAll(); data.clear(); reloaded = false; });

test('extension opens Chrome identity flow and returns only fragment ticket to local workspace', async () => {
  mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, 'http://127.0.0.1:8000/api/v1/auth/github/start');
    const body = JSON.parse(options.body);
    assert.equal(body.redirect_uri, redirect);
    assert.ok(body.client_nonce.length >= 43);
    return Response.json({ state: 'server-state', authorization_url: 'https://github.com/login/oauth/authorize?state=server-state' });
  });
  await api.launchOAuthFlow('github', 'login');
  assert.equal(reloaded, true);
  assert.equal(window.location.hash, '#state=server-state&oauth_ticket=browser-ticket');
  assert.equal(api.consumePendingOAuthState().state, 'server-state');
});

test('extension rejects a popup callback from an unrelated redirect', async () => {
  mock.method(globalThis, 'fetch', async () => Response.json({ state: 'server-state', authorization_url: 'https://github.com/login/oauth/authorize' }));
  mock.method(chrome.identity, 'launchWebAuthFlow', async () => 'https://attacker.example/#oauth_ticket=forged');
  await assert.rejects(api.launchOAuthFlow('github', 'login'), /could not be verified/);
  assert.equal(reloaded, false);
  assert.equal(api.consumePendingOAuthState(), null);
});

test('browser OAuth fails closed if cryptographic randomness is unavailable', () => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
  try {
    Object.defineProperty(globalThis, 'crypto', { configurable: true, value: undefined });
    assert.throws(api.generateClientNonce, /Secure browser randomness is unavailable/);
  } finally { Object.defineProperty(globalThis, 'crypto', descriptor); }
});

test('transactional email action links open their intended authentication form', () => {
  for (const mode of ['login', 'register', 'forgot', 'verify']) {
    assert.deepEqual(api.parseAuthUrlAction('?auth=' + mode, ''), { kind: 'auth-mode', mode });
  }
});
