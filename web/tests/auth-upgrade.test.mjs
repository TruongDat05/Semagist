import assert from 'node:assert/strict';
import { afterEach, test, mock } from 'node:test';

let assignedUrl = null;
const storageValues = new Map();

globalThis.location = {
  protocol: 'http:',
  origin: 'http://127.0.0.1:5173',
  pathname: '/app',
};
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
globalThis.window = {
  location: {
    origin: 'http://127.0.0.1:5173',
    pathname: '/app',
    assign(url) {
      assignedUrl = url;
    },
  },
  sessionStorage: {
    getItem: (key) => storageValues.get(key) ?? null,
    setItem: (key, value) => storageValues.set(key, value),
    removeItem: (key) => storageValues.delete(key),
  },
};

const api = await import('../src/account-api.ts');

afterEach(async () => {
  mock.restoreAll();
  await api.clearAccountSession();
  storageValues.clear();
  assignedUrl = null;
});

test('generateClientNonce produces URL-safe secret with length >= 43', () => {
  const n1 = api.generateClientNonce();
  const n2 = api.generateClientNonce();
  assert.ok(n1.length >= 43, `expected >= 43 chars, got ${n1.length}`);
  assert.match(n1, /^[A-Za-z0-9_-]+$/);
  assert.notEqual(n1, n2);
});

test('fetchAuthProviders reads google and github booleans', async () => {
  mock.method(globalThis, 'fetch', async (url) => {
    assert.equal(url, '/api/v1/auth/providers');
    return Response.json({ google: true, github: false });
  });
  const providers = await api.fetchAuthProviders();
  assert.deepEqual(providers, { google: true, github: false });
});

test('launchOAuthFlow stores nonce+state and assigns authorization_url for login (no bearer) and link (with bearer)', async () => {
  const calls = [];
  mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push({ url, init });
    return Response.json({
      authorization_url: String(url).includes('/github/') ? 'https://github.com/login/oauth/authorize?state=srv-state-1' : 'https://accounts.google.com/o/oauth2/v2/auth?state=srv-state-1',
      state: 'srv-state-1',
    });
  });

  await api.launchOAuthFlow('google', 'login');
  assert.equal(calls[0].url, '/api/v1/auth/google/start');
  assert.equal(calls[0].init.headers.Authorization, undefined);
  const loginBody = JSON.parse(calls[0].init.body);
  assert.equal(loginBody.redirect_uri, 'http://127.0.0.1:5173/app');
  assert.equal(loginBody.intent, 'login');
  assert.ok(loginBody.client_nonce.length >= 43);
  assert.equal(assignedUrl, 'https://accounts.google.com/o/oauth2/v2/auth?state=srv-state-1');

  const pendingLogin = api.consumePendingOAuthState();
  assert.deepEqual(pendingLogin, {
    state: 'srv-state-1',
    client_nonce: loginBody.client_nonce,
    provider: 'google',
    intent: 'login',
  });
  assert.equal(api.consumePendingOAuthState(), null);

  await api.launchOAuthFlow('github', 'link', 'session-tok-1');
  assert.equal(calls[1].url, '/api/v1/auth/github/start');
  assert.equal(calls[1].init.headers.Authorization, 'Bearer session-tok-1');
  const linkBody = JSON.parse(calls[1].init.body);
  assert.equal(linkBody.intent, 'link');
});

test('parseAuthUrlAction extracts oauth callback and password reset fragments', () => {
  assert.deepEqual(
    api.parseAuthUrlAction('', '#oauth_ticket=t-123&state=s-456'),
    { kind: 'oauth-callback', state: 's-456', ticket: 't-123' },
  );
  assert.deepEqual(
    api.parseAuthUrlAction('', '#oauth_error=access_denied&state=s-789'),
    { kind: 'oauth-callback', state: 's-789', error: 'access_denied' },
  );
  assert.deepEqual(
    api.parseAuthUrlAction('?auth=reset', '#reset_token=rst-abc'),
    { kind: 'reset-password', resetToken: 'rst-abc' },
  );
  assert.equal(api.parseAuthUrlAction('?q=transformers', ''), null);
});

test('completeOAuth handles authenticated user, verification_required, and email_required responses', async () => {
  const oauthUser = {
    id: 'u-1',
    email: 'ada@example.edu',
    full_name: 'Ada Lovelace',
    phone: '',
    personal_info: '',
    research_interests: '',
    onboarding_required: true,
    has_password: false,
    providers: ['google'],
  };

  mock.method(globalThis, 'fetch', async (url, init) => {
    if (url === '/api/v1/auth/complete') {
      const body = JSON.parse(init.body);
      if (body.ticket === 't-ok') {
        assert.equal(init.headers.Authorization, undefined);
        return Response.json({ token: 'tok-1', user: oauthUser });
      }
      if (body.ticket === 't-link') {
        assert.equal(init.headers.Authorization, 'Bearer active-tok');
        return Response.json({ token: 'tok-2', user: { ...oauthUser, providers: ['google', 'github'] } });
      }
      if (body.ticket === 't-verify') {
        return Response.json({
          registration_id: 'reg-9',
          email: 'ada@example.edu',
          resend_after: 45,
          verification_required: true,
        });
      }
      return Response.json({ email_required: true, oauth_ticket: 't-pending-email' });
    }
    throw new Error(`Unexpected URL ${url}`);
  });

  const okRes = await api.completeOAuth({ ticket: 't-ok', client_nonce: 'n'.repeat(43) });
  assert.ok('token' in okRes);
  assert.equal(okRes.user.onboarding_required, true);
  assert.equal(okRes.user.has_password, false);
  assert.deepEqual(okRes.user.providers, ['google']);

  const linkRes = await api.completeOAuth(
    { ticket: 't-link', client_nonce: 'n'.repeat(43) },
    'active-tok',
  );
  assert.ok('token' in linkRes);
  assert.deepEqual(linkRes.user.providers, ['google', 'github']);

  const verifyRes = await api.completeOAuth({ ticket: 't-verify', client_nonce: 'n'.repeat(43) });
  assert.ok('verification_required' in verifyRes);
  assert.equal(verifyRes.registration_id, 'reg-9');

  const emailRes = await api.completeOAuth({ ticket: 't-no-email', client_nonce: 'n'.repeat(43) });
  assert.ok('email_required' in emailRes);
  assert.equal(emailRes.oauth_ticket, 't-pending-email');
});

test('minimal registration, oauth email OTP, password reset, reauth, and password rotation follow contract', async () => {
  const seen = [];
  mock.method(globalThis, 'fetch', async (url, init) => {
    seen.push({ url, init });
    if (url === '/api/v1/auth/register') {
      return Response.json({
        registration_id: 'reg-min',
        email: 'min@example.edu',
        message: 'Sent',
        resend_after: 60,
      });
    }
    if (url === '/api/v1/auth/oauth/email') {
      return Response.json({
        registration_id: 'reg-oauth',
        email: 'gh@example.edu',
        message: 'Sent OTP',
        resend_after: 60,
      });
    }
    if (url === '/api/v1/auth/verify') {
      return Response.json({
        verified: true,
        token: 'oauth-verified-tok',
        user: {
          id: 'u-gh',
          email: 'gh@example.edu',
          full_name: 'GH User',
          phone: '',
          personal_info: '',
          research_interests: '',
          onboarding_required: true,
          has_password: false,
          providers: ['github'],
        },
      });
    }
    if (url === '/api/v1/auth/forgot-password') {
      return Response.json({ message: 'If an account exists, instructions were sent.' });
    }
    if (url === '/api/v1/auth/reset-password') {
      return Response.json({ ok: true, message: 'Password reset complete.' });
    }
    if (url === '/api/v1/auth/reauthenticate') {
      return Response.json({ ok: true });
    }
    if (url === '/api/v1/auth/change-password') {
      return Response.json({
        token: 'rotated-tok',
        user: {
          id: 'u-gh',
          email: 'gh@example.edu',
          full_name: 'GH User',
          phone: '',
          personal_info: '',
          research_interests: 'RAG',
          onboarding_required: false,
          has_password: true,
          providers: ['github'],
        },
      });
    }
    throw new Error(`Unexpected URL ${url}`);
  });

  const reg = await api.registerAccount({
    full_name: 'Minimal User',
    email: 'min@example.edu',
    password: 'very-long-password-123',
  });
  assert.equal(reg.registration_id, 'reg-min');

  const oauthOtp = await api.submitOAuthEmail({
    ticket: 't-pending-email',
    client_nonce: 'x'.repeat(43),
    email: 'gh@example.edu',
  });
  assert.equal(oauthOtp.registration_id, 'reg-oauth');

  const verified = await api.verifyRegistration({ registration_id: 'reg-oauth', code: '123456' });
  assert.equal(verified.verified, true);
  assert.equal(verified.token, 'oauth-verified-tok');
  assert.equal(verified.user?.onboarding_required, true);

  const forgot = await api.forgotPassword({ email: 'gh@example.edu' });
  assert.match(forgot.message, /instructions/i);

  const reset = await api.resetPassword({ token: 'rst-1', password: 'new-strong-password-123' });
  assert.equal(reset.ok, true);

  const reauth = await api.reauthenticateAccount('oauth-verified-tok', { password: 'old-password' });
  assert.equal(reauth.ok, true);

  const rotated = await api.changePassword('oauth-verified-tok', {
    current_password: '',
    password: 'new-strong-password-123',
  });
  assert.equal(rotated.token, 'rotated-tok');
  assert.equal(rotated.user.has_password, true);

  assert.equal(seen[5].init.headers.Authorization, 'Bearer oauth-verified-tok');
  assert.equal(seen[6].init.headers.Authorization, 'Bearer oauth-verified-tok');
});
