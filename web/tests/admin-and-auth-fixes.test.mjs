import test from 'node:test';
import assert from 'node:assert/strict';

function createStorage() {
  const store = new Map();
  return {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
    removeItem: (key) => store.delete(key),
    clear: () => store.clear(),
  };
}

function setupMockWindow(pathname = '/') {
  const sessionStorage = createStorage();
  const localStorage = createStorage();
  let assignedUrl = '';
  const listeners = new Map();
  const loc = {
    protocol: 'http:',
    origin: 'http://127.0.0.1:5173',
    pathname,
    search: '',
    hash: '',
    assign: (url) => { assignedUrl = url; },
  };
  globalThis.location = loc;
  globalThis.__SEMAGIST_BACKEND_URL__ = '';
  globalThis.window = {
    location: loc,
    sessionStorage,
    localStorage,
    addEventListener: (name, fn) => listeners.set(name, fn),
    removeEventListener: (name) => listeners.delete(name),
    dispatchEvent: () => true,
  };
  return { sessionStorage, getAssignedUrl: () => assignedUrl };
}

test('admin-api and auth normalization handle roles, structured 429 errors, and /admin OAuth redirect normalization', async () => {
  const { sessionStorage, getAssignedUrl } = setupMockWindow('/admin');

  const {
    AccountApiError,
    OAUTH_RETURN_PATH_KEY,
    clearAccountSession,
    launchOAuthFlow,
    persistAccountSession,
    resendVerificationByEmail,
  } = await import('../src/account-api.ts');
  const {
    AdminApiError,
    buildQueryString,
    fetchAdminOverview,
    updateAdminBudget,
    updateAdminUserLimits,
    updateAdminUserRole,
    updateAdminUserStatus,
  } = await import('../src/admin/admin-api.ts');

  const adminUser = {
    id: 'acct_admin_1',
    email: 'admin@example.test',
    full_name: 'Super Admin',
    phone: '',
    personal_info: '',
    research_interests: '',
    onboarding_required: false,
    has_password: true,
    providers: [],
    role: 'super_admin',
    is_active: true,
    must_change_password: true,
    registration_method: 'bootstrap',
  };
  await persistAccountSession({ token: 'tok-admin', user: adminUser });
  const storedRaw = JSON.parse(sessionStorage.getItem('semagist_account_session_v1'));
  assert.equal(storedRaw.user.role, 'super_admin');
  assert.equal(storedRaw.user.must_change_password, true);
  assert.equal(storedRaw.user.is_active, true);
  await clearAccountSession();

  const requests = [];
  globalThis.fetch = async (url, init = {}) => {
    requests.push({ url, init, body: init.body ? JSON.parse(init.body) : null });
    if (String(url).endsWith('/api/v1/auth/google/start') || String(url).endsWith('/api/v1/auth/github/start')) {
      const isGh = String(url).endsWith('/github/start');
      return new Response(
        JSON.stringify({
          authorization_url: isGh
            ? 'https://github.com/login/oauth/authorize?state=s2'
            : 'https://accounts.google.com/o/oauth2/v2/auth?state=s1',
          state: isGh ? 's2' : 's1',
        }),
        { status: 200 },
      );
    }
    if (String(url).endsWith('/api/v1/auth/resend-by-email')) {
      return new Response(
        JSON.stringify({
          registration_id: 'reg_123',
          email: 'pending@example.com',
          resend_after: 60,
          message: 'Code sent.',
        }),
        { status: 200 },
      );
    }
    if (String(url).includes('/api/v1/admin/overview')) {
      return new Response(JSON.stringify({ detail: 'Administrator privileges required.' }), { status: 403 });
    }
    if (
      String(url).includes('/status') ||
      String(url).includes('/role') ||
      String(url).includes('/limits') ||
      String(url).includes('/budget')
    ) {
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    return new Response(
      JSON.stringify({ detail: { code: 'USER_DAILY_TOKEN_LIMIT', message: 'Daily token limit reached.' } }),
      { status: 429 },
    );
  };

  await launchOAuthFlow('google', 'login');
  assert.equal(requests[0].body.redirect_uri, 'http://127.0.0.1:5173/');
  assert.equal(sessionStorage.getItem(OAUTH_RETURN_PATH_KEY), '/admin');
  assert.match(getAssignedUrl(), /^https:\/\/accounts\.google\.com/);

  globalThis.window.location.pathname = '/workspace';
  await launchOAuthFlow('github', 'login');
  assert.equal(requests[1].body.redirect_uri, 'http://127.0.0.1:5173/');
  assert.equal(sessionStorage.getItem(OAUTH_RETURN_PATH_KEY), '/workspace');

  const resendRes = await resendVerificationByEmail({ email: 'pending@example.com' });
  assert.equal(resendRes.registration_id, 'reg_123');

  await assert.rejects(
    () => fetchAdminOverview('tok-user', { range: '7d' }),
    (err) => err instanceof AdminApiError && err.status === 403 && /Administrator privileges/.test(err.detail),
  );

  await updateAdminUserStatus('tok-admin', 'acct_2', { is_active: false, reason: 'policy' });
  await updateAdminUserRole('tok-admin', 'acct_2', 'admin');
  await updateAdminUserLimits('tok-admin', 'acct_2', {
    daily_agent_turns_limit: 5,
    daily_new_indexes_limit: null,
    daily_semantic_retrievals_limit: null,
    daily_token_limit: 50000,
    monthly_token_limit: null,
    daily_cost_limit_usd: 1.5,
    monthly_cost_limit_usd: null,
  });
  await updateAdminBudget('tok-admin', {
    usd_to_vnd_rate: 25400,
    daily_budget_usd: 10,
    monthly_budget_usd: 200,
    alert_threshold_pct: 80,
    enforce_hard_cap: true,
  });
  assert.equal(buildQueryString({ range: '30d', q: 'alice', empty: '' }), '?range=30d&q=alice');

  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({ detail: { code: 'USER_DAILY_TOKEN_LIMIT', message: 'Daily token limit reached.' } }),
      { status: 429 },
    );
  await assert.rejects(
    () => resendVerificationByEmail({ email: 'x@example.com' }),
    (err) => err instanceof AccountApiError && err.status === 429 && err.detail === 'Daily token limit reached.',
  );
});
