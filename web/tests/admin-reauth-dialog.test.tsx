/** @vitest-environment jsdom */
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AdminReauthDialog } from '../src/AuthDialogs';
import { reauthenticateAccount, type AuthUser } from '../src/account-api';

vi.mock('../src/account-api', async () => ({ ...await vi.importActual('../src/account-api'), reauthenticateAccount: vi.fn() }));
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;
beforeEach(() => { host = document.createElement('div'); document.body.append(host); root = createRoot(host); });
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.resetAllMocks(); });
const user = { id: 'admin', email: 'admin@example.test', role: 'super_admin', has_password: true } as AuthUser;

it('focuses the password and resolves only after the server verifies it', async () => {
  const verified = vi.fn();
  vi.mocked(reauthenticateAccount).mockRejectedValueOnce(new Error('Incorrect current password.')).mockResolvedValueOnce({ ok: true });
  await act(async () => root.render(<AdminReauthDialog user={user} token="test-session" onVerified={verified} onClose={vi.fn()} onSignIn={vi.fn()} />));
  const input = host.querySelector('input')!;
  expect(document.activeElement).toBe(input);
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'current-password');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(verified).not.toHaveBeenCalled();
  expect(host.querySelector('[role=alert]')?.textContent).toContain('Incorrect');
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(reauthenticateAccount).toHaveBeenLastCalledWith('test-session', { password: 'current-password' });
  expect(verified).toHaveBeenCalledOnce();
});

it('offers OAuth-only Admins a fresh sign-in without requesting a password', async () => {
  const signIn = vi.fn(), close = vi.fn();
  await act(async () => root.render(<AdminReauthDialog user={{ ...user, has_password: false }} token="test-session" onVerified={vi.fn()} onClose={close} onSignIn={signIn} />));
  expect(host.querySelector('input')).toBeNull();
  await act(async () => [...host.querySelectorAll('button')].find(button => button.textContent === 'Sign in again')!.click());
  expect(signIn).toHaveBeenCalledOnce();
  expect(reauthenticateAccount).not.toHaveBeenCalled();
  await act(async () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
  expect(close).toHaveBeenCalledOnce();
});
