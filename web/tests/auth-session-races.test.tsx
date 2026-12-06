/** Real AuthProvider/AuthModal and API helpers: stale requests must not undo a first login. */
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from '../src/auth';
import { clearAccountSession, getAccountToken, getCachedAccountSession, persistAccountSession, type AuthUser } from '../src/account-api';
import { fetchWalletSummary } from '../src/credits-api';
import { fetchFields } from '../src/api';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
const user = { id: 'fixture-user', email: 'session@semagist.test', full_name: 'Session Fixture', phone: '',
  personal_info: '', research_interests: 'RAG', onboarding_required: false, has_password: true,
  providers: [], role: 'user', is_active: true, must_change_password: false, registration_method: 'email' } as AuthUser;
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;
let responseFor: (path: string, init?: RequestInit) => Promise<Response>;
const signouts: string[] = [];

function Consumer() {
  const auth = useAuth();
  return <><output data-token>{auth.token ?? 'none'}</output><button data-login onClick={() => auth.openAuth('login')}>Open login</button>
    <button data-logout onClick={() => void auth.logout()}>Log out</button></>;
}

beforeEach(async () => {
  await clearAccountSession(); localStorage.clear(); sessionStorage.clear(); signouts.length = 0;
  history.replaceState(null, '', '/');
  host = document.createElement('div'); document.body.append(host); root = createRoot(host);
  responseFor = async () => Response.json({});
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    const path = String(url).split('?')[0];
    if (path.endsWith('/auth/providers')) return Response.json({ google: false, github: false });
    if (path.endsWith('/auth/login')) return Response.json({ token: 'fresh-session', user });
    if (path.endsWith('/auth/signout')) { signouts.push(new Headers(init?.headers).get('Authorization') ?? ''); return Response.json({ ok: true }); }
    return responseFor(path, init);
  });
});
afterEach(async () => {
  await act(async () => root.unmount()); host.remove(); vi.restoreAllMocks(); await clearAccountSession();
});
const render = () => act(async () => root.render(<AuthProvider><Consumer /></AuthProvider>));
async function login() {
  await act(async () => host.querySelector<HTMLButtonElement>('[data-login]')!.click());
  for (const [selector, value] of [['[name=email]', user.email], ['[name=password]', 'correct fixture passphrase']]) {
    const input = host.querySelector<HTMLInputElement>(selector)!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(host.querySelector('[data-token]')?.textContent).toBe('fresh-session');
}

for (const status of [200, 401]) it(`the first login survives a delayed old-session bootstrap ${status}`, async () => {
  await persistAccountSession({ token: 'old-session', user });
  let finish!: (response: Response) => void;
  responseFor = async path => path.endsWith('/auth/me') ? new Promise(resolve => { finish = resolve; }) : Response.json({});
  await render();
  await login();
  await act(async () => finish(Response.json(status === 200 ? { user: { ...user, full_name: 'Old session profile' } } : { detail: 'Expired' }, { status })));
  expect(host.querySelector('[data-token]')?.textContent).toBe('fresh-session');
  expect(getCachedAccountSession()?.token).toBe('fresh-session');
  expect(signouts).not.toContain('Bearer fresh-session');
});

it('a delayed old-wallet 401 does not revoke a new successful login', async () => {
  await persistAccountSession({ token: 'old-session', user });
  let finish!: (response: Response) => void;
  responseFor = async path => path.endsWith('/credits') ? new Promise(resolve => { finish = resolve; }) : Response.json({ user });
  await render();
  const rejected = fetchWalletSummary().catch(error => error);
  await act(async () => { await Promise.resolve(); });
  await login();
  await act(async () => { finish(Response.json({ detail: 'Old token expired' }, { status: 401 })); await rejected; });
  expect(host.querySelector('[data-token]')?.textContent).toBe('fresh-session');
  expect(getCachedAccountSession()?.token).toBe('fresh-session');
  expect(signouts).not.toContain('Bearer fresh-session');
});

it('a delayed anonymous request failure cannot log out the first authenticated session', async () => {
  let finish!: (response: Response) => void;
  responseFor = async path => path.endsWith('/catalog/fields') ? new Promise(resolve => { finish = resolve; }) : Response.json({ user });
  await render();
  const rejected = fetchFields().catch(error => error);
  await act(async () => { await Promise.resolve(); });
  await login();
  await act(async () => { finish(Response.json({ detail: 'Sign in required' }, { status: 401 })); await rejected; });
  expect(host.querySelector('[data-token]')?.textContent).toBe('fresh-session');
  expect(getCachedAccountSession()?.token).toBe('fresh-session');
});

it('a 401 for the current session still clears it and requires a fresh login', async () => {
  await render(); await login();
  responseFor = async () => Response.json({ detail: 'Current token expired' }, { status: 401 });
  await act(async () => { await fetchWalletSummary().catch(error => error); });
  expect(host.querySelector('[data-token]')?.textContent).toBe('none');
  expect(getCachedAccountSession()).toBeNull();
});

it('logging out while bootstrap is pending cannot restore the old session later', async () => {
  await persistAccountSession({ token: 'old-session', user });
  let finish!: (response: Response) => void;
  responseFor = async path => path.endsWith('/auth/me') ? new Promise(resolve => { finish = resolve; }) : Response.json({});
  await render();
  await act(async () => host.querySelector<HTMLButtonElement>('[data-logout]')!.click());
  await act(async () => finish(Response.json({ user })));
  expect(host.querySelector('[data-token]')?.textContent).toBe('none');
  expect(getCachedAccountSession()).toBeNull();
});

it('cross-tab logout and login StorageEvents update cached memorySession without stale token', async () => {
  await persistAccountSession({ token: 'old-session', user });
  await render();
  expect(host.querySelector('[data-token]')?.textContent).toBe('old-session');

  await act(async () => {
    localStorage.removeItem('semagist_account_session_v1');
    window.dispatchEvent(new StorageEvent('storage', { key: 'semagist_account_session_v1', newValue: null }));
  });
  expect(host.querySelector('[data-token]')?.textContent).toBe('none');
  expect(getCachedAccountSession()).toBeNull();
  expect(await getAccountToken()).toBeNull();

  const tab2Payload = JSON.stringify({ token: 'tab2-session', user });
  await act(async () => {
    localStorage.setItem('semagist_account_session_v1', tab2Payload);
    window.dispatchEvent(new StorageEvent('storage', { key: 'semagist_account_session_v1', newValue: tab2Payload }));
  });
  expect(host.querySelector('[data-token]')?.textContent).toBe('tab2-session');
  expect(getCachedAccountSession()?.token).toBe('tab2-session');
  expect(await getAccountToken()).toBe('tab2-session');
});

it('autofilled DOM login values succeed on the first submit without React input events', async () => {
  await render();
  await act(async () => host.querySelector<HTMLButtonElement>('[data-login]')!.click());
  const emailInput = host.querySelector<HTMLInputElement>('[name=email]')!;
  const pwInput = host.querySelector<HTMLInputElement>('[name=password]')!;
  emailInput.value = user.email;
  pwInput.value = 'autofilled passphrase';
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(host.querySelector('[data-token]')?.textContent).toBe('fresh-session');
  expect(getCachedAccountSession()?.token).toBe('fresh-session');
});
