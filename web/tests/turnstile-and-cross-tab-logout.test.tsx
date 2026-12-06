/** @vitest-environment jsdom */
import React, { act, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AuthModal, type AuthModalMode } from '../src/AuthDialogs';
import { AuthProvider, useAuth } from '../src/auth';
import {
  ACCOUNT_SESSION_KEY,
  clearAccountSession,
  forgotPassword,
  loginAccount,
  persistAccountSession,
  registerAccount,
  resendVerification,
  resendVerificationByEmail,
  type AuthUser,
} from '../src/account-api';

vi.mock('../src/account-api', async () => ({
  ...(await vi.importActual('../src/account-api')),
  loginAccount: vi.fn(),
  registerAccount: vi.fn(),
  forgotPassword: vi.fn(),
  resendVerification: vi.fn(),
  resendVerificationByEmail: vi.fn(),
}));

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

const user: AuthUser = {
  id: 'u-cross-tab',
  email: 'email@example.com',
  full_name: 'Cross Tab User',
  phone: '',
  personal_info: '',
  research_interests: 'IR',
  onboarding_required: false,
  has_password: true,
  providers: [],
  role: 'user',
  is_active: true,
  must_change_password: false,
  registration_method: 'email',
};

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

interface MockTurnstileCall {
  options: Record<string, any>;
  widgetId: string;
}

function installTurnstileMock() {
  const rendered: MockTurnstileCall[] = [];
  const resets: string[] = [];
  const removed: string[] = [];
  let seq = 0;

  window.turnstile = {
    render: (_container: HTMLElement, options: any) => {
      seq += 1;
      const widgetId = `widget-${seq}`;
      rendered.push({ options, widgetId });
      return widgetId;
    },
    reset: (widgetId?: string) => {
      resets.push(widgetId ?? '');
    },
    remove: (widgetId?: string) => {
      removed.push(widgetId ?? '');
    },
  };
  return { rendered, resets, removed };
}

class FakeBroadcastChannel {
  static channels = new Map<string, Set<FakeBroadcastChannel>>();
  name: string;
  onmessage: ((event: MessageEvent) => void) | null = null;
  posted: unknown[] = [];

  constructor(name: string) {
    this.name = name;
    if (!FakeBroadcastChannel.channels.has(name)) {
      FakeBroadcastChannel.channels.set(name, new Set());
    }
    FakeBroadcastChannel.channels.get(name)!.add(this);
  }

  postMessage(data: unknown) {
    this.posted.push(data);
    for (const peer of FakeBroadcastChannel.channels.get(this.name) ?? []) {
      if (peer === this) continue;
      peer.onmessage?.({ data } as MessageEvent);
    }
  }

  close() {
    FakeBroadcastChannel.channels.get(this.name)?.delete(this);
  }
}

async function setInput(selector: string, value: string) {
  const input = host.querySelector<HTMLInputElement>(selector)!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

beforeEach(async () => {
  await clearAccountSession();
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.dataset.theme = 'light';
  FakeBroadcastChannel.channels.clear();
  (globalThis as any).BroadcastChannel = FakeBroadcastChannel;
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  delete window.turnstile;
  vi.restoreAllMocks();
  await clearAccountSession();
});

it('uses email@example.com placeholder across all authentication forms', async () => {
  const modes: AuthModalMode[] = ['login', 'register', 'forgot', 'oauth-email', 'verify'];
  for (const mode of modes) {
    await act(async () => {
      root.render(
        <AuthModal
          mode={mode}
          onChangeMode={vi.fn()}
          onClose={vi.fn()}
          onAuthenticated={vi.fn()}
        />,
      );
    });
    const emailInput = host.querySelector<HTMLInputElement>('input[type="email"]');
    expect(emailInput, `missing email input for ${mode}`).not.toBeNull();
    expect(emailInput?.placeholder).toBe('email@example.com');
    expect(host.innerHTML).not.toContain('researcher@university.edu');
    expect(host.innerHTML).not.toContain('name@institution.edu');
  }
});

it('integrates Managed Turnstile across Login, Register, Forgot Password, and Resend OTP with theme sync and auto-reset', async () => {
  const mockTs = installTurnstileMock();
  vi.mocked(loginAccount).mockRejectedValueOnce(new Error('Invalid credentials'));
  vi.mocked(loginAccount).mockResolvedValueOnce({ token: 'tok-ok', user });
  vi.mocked(registerAccount).mockResolvedValue({
    registration_id: 'r'.repeat(43),
    email: 'email@example.com',
    message: 'Code sent.',
    resend_after: 60,
  });
  vi.mocked(forgotPassword).mockResolvedValue({ ok: true, message: 'Sent.' });
  vi.mocked(resendVerificationByEmail).mockResolvedValue({
    registration_id: 's'.repeat(43),
    email: 'email@example.com',
    message: 'Sent.',
    resend_after: 60,
  });
  vi.mocked(resendVerification).mockResolvedValue({
    registration_id: 's'.repeat(43),
    email: 'email@example.com',
    message: 'Resent.',
    resend_after: 60,
  });

  function Harness({ initialMode }: { initialMode: AuthModalMode }) {
    const [mode, setMode] = useState<AuthModalMode>(initialMode);
    return (
      <AuthModal
        mode={mode}
        onChangeMode={setMode}
        onClose={vi.fn()}
        onAuthenticated={vi.fn()}
        turnstile={{ enabled: true, site_key: 'site-key-beta', configured: true }}
      />
    );
  }

  // 1. Login: blocks submit without token, syncs theme, forwards token, resets on failure & expiration
  await act(async () => root.render(<Harness key="login" initialMode="login" />));
  expect(mockTs.rendered.at(-1)?.options.action).toBe('login');
  expect(mockTs.rendered.at(-1)?.options.theme).toBe('light');

  await setInput('[name=email]', 'email@example.com');
  await setInput('[name=password]', 'correct passphrase');
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(loginAccount).not.toHaveBeenCalled();
  expect(host.textContent).toContain('complete the security check');

  // Switch theme -> re-renders widget in dark mode
  await act(async () => {
    document.documentElement.dataset.theme = 'dark';
    await new Promise((r) => setTimeout(r, 0));
  });
  expect(mockTs.rendered.at(-1)?.options.theme).toBe('dark');

  // Complete challenge -> failed login resets widget automatically
  await act(async () => mockTs.rendered.at(-1)!.options.callback('ts-login-fail'));
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(loginAccount).toHaveBeenCalledWith({
    email: 'email@example.com',
    password: 'correct passphrase',
    turnstile_token: 'ts-login-fail',
  });
  expect(mockTs.resets.length).toBeGreaterThanOrEqual(1);

  // Expiry callback clears token and resets widget automatically
  await act(async () => mockTs.rendered.at(-1)!.options['expired-callback']());
  expect(mockTs.resets.length).toBeGreaterThanOrEqual(2);
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(loginAccount).toHaveBeenCalledTimes(1);

  // Valid second challenge succeeds
  await act(async () => mockTs.rendered.at(-1)!.options.callback('ts-login-pass'));
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(loginAccount).toHaveBeenLastCalledWith({
    email: 'email@example.com',
    password: 'correct passphrase',
    turnstile_token: 'ts-login-pass',
  });

  // 2. Register
  await act(async () => root.render(<Harness key="register" initialMode="register" />));
  expect(mockTs.rendered.at(-1)?.options.action).toBe('register');
  await setInput('[name=full_name]', 'Ada Lovelace');
  await setInput('[name=email]', 'email@example.com');
  await setInput('[name=password]', 'long-passphrase-123');
  await setInput('[name=confirm_password]', 'long-passphrase-123');
  await act(async () => mockTs.rendered.at(-1)!.options.callback('ts-register'));
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(registerAccount).toHaveBeenCalledWith(
    expect.objectContaining({ turnstile_token: 'ts-register' }),
  );

  // 3. Forgot password
  await act(async () => root.render(<Harness key="forgot" initialMode="forgot" />));
  expect(mockTs.rendered.at(-1)?.options.action).toBe('forgot_password');
  await setInput('[name=email]', 'email@example.com');
  await act(async () => mockTs.rendered.at(-1)!.options.callback('ts-forgot'));
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(forgotPassword).toHaveBeenCalledWith({
    email: 'email@example.com',
    turnstile_token: 'ts-forgot',
  });

  // 4. Resend OTP by email
  sessionStorage.clear();
  await act(async () => root.render(<Harness key="verify" initialMode="verify" />));
  expect(mockTs.rendered.at(-1)?.options.action).toBe('resend_otp');
  await setInput('input[type=email]', 'email@example.com');
  await act(async () => mockTs.rendered.at(-1)!.options.callback('ts-resend-email'));
  const sendBtn = [...host.querySelectorAll('button')].find((b) => b.textContent?.includes('Send code'))!;
  await act(async () => sendBtn.click());
  expect(resendVerificationByEmail).toHaveBeenCalledWith({
    email: 'email@example.com',
    turnstile_token: 'ts-resend-email',
  });
});

it('fails closed when Turnstile is enabled without site key configuration', async () => {
  await act(async () => {
    root.render(
      <AuthModal
        mode="login"
        onChangeMode={vi.fn()}
        onClose={vi.fn()}
        onAuthenticated={vi.fn()}
        turnstile={{ enabled: true, site_key: '', configured: false }}
      />,
    );
  });
  expect(host.textContent).toContain('not configured on this server');
  const submit = host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
  expect(submit.disabled).toBe(true);
});

it('synchronizes logout across tabs via BroadcastChannel, StorageEvent, and focus revalidation while revoking backend session', async () => {
  await persistAccountSession({ token: 'active-tab-session', user });
  const signouts: Array<{ auth: string; keepalive?: boolean }> = [];
  let meStatus = 200;

  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    const path = String(url).split('?')[0];
    if (path.endsWith('/auth/providers')) return Response.json({ google: false, github: false });
    if (path.endsWith('/auth/turnstile')) return Response.json({ enabled: false, site_key: '', configured: true });
    if (path.endsWith('/auth/me')) {
      return meStatus === 200
        ? Response.json({ user })
        : Response.json({ detail: 'Invalid session' }, { status: meStatus });
    }
    if (path.endsWith('/auth/signout')) {
      signouts.push({
        auth: new Headers(init?.headers).get('Authorization') ?? '',
        keepalive: init?.keepalive,
      });
      return Response.json({ ok: true });
    }
    return Response.json({});
  });

  function Consumer() {
    const auth = useAuth();
    return (
      <>
        <output data-token>{auth.token ?? 'none'}</output>
        <button data-logout onClick={() => void auth.logout()}>
          Logout
        </button>
      </>
    );
  }

  let loggedOutEvents = 0;
  const onLoggedOut = () => {
    loggedOutEvents += 1;
  };
  window.addEventListener('semagist-logged-out', onLoggedOut);

  await act(async () => root.render(<AuthProvider><Consumer /></AuthProvider>));
  expect(host.querySelector('[data-token]')?.textContent).toBe('active-tab-session');

  // A. Peer tab broadcasts logout over BroadcastChannel
  const peerChannel = new FakeBroadcastChannel('semagist_auth_v1');
  await act(async () => {
    peerChannel.postMessage({ type: 'logout', sender: 'other-tab-id' });
  });
  expect(host.querySelector('[data-token]')?.textContent).toBe('none');
  expect(loggedOutEvents).toBe(1);
  // Receiving cross-tab broadcast must NOT re-revoke backend unnecessarily or lose local state
  expect(localStorage.getItem(ACCOUNT_SESSION_KEY)).toBeNull();

  // B. Re-seed session & trigger logout locally -> broadcasts to sibling tabs AND revokes backend with keepalive
  await persistAccountSession({ token: 'tab-two-session', user });
  await act(async () => {
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: ACCOUNT_SESSION_KEY,
        newValue: JSON.stringify({ token: 'tab-two-session', user }),
      }),
    );
  });
  expect(host.querySelector('[data-token]')?.textContent).toBe('tab-two-session');

  const receivedByPeer: unknown[] = [];
  peerChannel.onmessage = (ev) => receivedByPeer.push(ev.data);
  await act(async () => host.querySelector<HTMLButtonElement>('[data-logout]')!.click());
  expect(host.querySelector('[data-token]')?.textContent).toBe('none');
  expect(signouts).toEqual([{ auth: 'Bearer tab-two-session', keepalive: true }]);
  expect(receivedByPeer.some((m: any) => m?.type === 'logout')).toBe(true);

  // C. Focus checks localStorage cleared by another tab OR 401 from backend
  await persistAccountSession({ token: 'focus-check-session', user });
  await act(async () => {
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: ACCOUNT_SESSION_KEY,
        newValue: JSON.stringify({ token: 'focus-check-session', user }),
      }),
    );
  });
  expect(host.querySelector('[data-token]')?.textContent).toBe('focus-check-session');
  meStatus = 401;
  await act(async () => {
    window.dispatchEvent(new Event('focus'));
    await Promise.resolve();
  });
  expect(host.querySelector('[data-token]')?.textContent).toBe('none');

  peerChannel.close();
  window.removeEventListener('semagist-logged-out', onLoggedOut);
});
