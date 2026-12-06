/** Recovery guidance follows the actual server outcome, including failed delivery. */
import React, { act, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AuthModal, type AuthModalMode } from '../src/AuthDialogs';
import { AccountApiError, forgotPassword } from '../src/account-api';

vi.mock('../src/account-api', async () => ({ ...await vi.importActual('../src/account-api'), forgotPassword: vi.fn() }));
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;
const authenticated = vi.fn();
function Harness() {
  const [mode, setMode] = useState<AuthModalMode>('forgot');
  return <AuthModal mode={mode} onChangeMode={setMode} onClose={vi.fn()} onAuthenticated={authenticated} />;
}
beforeEach(() => { sessionStorage.clear(); host = document.createElement('div'); document.body.append(host); root = createRoot(host); });
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.resetAllMocks(); sessionStorage.clear(); });
async function fillEmail(email = 'researcher@example.org') {
  await act(async () => root.render(<Harness />));
  const input = host.querySelector<HTMLInputElement>('input[type=email]')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, email);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function submit() { await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))); }

it('unknown email offers account creation with that email instead of claiming delivery', async () => {
  vi.mocked(forgotPassword).mockRejectedValue(new AccountApiError(404, 'No account is registered with this email.', undefined, 'account_not_found'));
  await fillEmail(); await submit();
  expect(host.querySelector('.auth-alert.is-success')).toBeNull();
  expect(host.querySelector('[role=alert]')?.textContent).toContain('No account');
  const create = [...host.querySelectorAll('button')].find(button => button.textContent === 'Create account');
  expect(create).toBeDefined();
  await act(async () => create!.click());
  expect(host.querySelector('[name=full_name]')).not.toBeNull();
  expect(host.querySelector<HTMLInputElement>('[name=email]')?.value).toBe('researcher@example.org');
  expect(authenticated).not.toHaveBeenCalled();
});

it('a pending account offers email verification without pretending a reset was sent', async () => {
  vi.mocked(forgotPassword).mockRejectedValue(new AccountApiError(403, 'Verify your email before resetting your password.', undefined, 'verification_required'));
  await fillEmail(); await submit();
  expect(host.querySelector('.auth-alert.is-success')).toBeNull();
  const verify = [...host.querySelectorAll('button')].find(button => button.textContent === 'Verify email');
  expect(verify).toBeDefined();
  await act(async () => verify!.click());
  expect(host.querySelector<HTMLInputElement>('input[type=email]')?.value).toBe('researcher@example.org');
  expect(host.textContent).toContain('Send code');
});

it('check-inbox confirmation waits for accepted delivery and the form cannot duplicate a pending request', async () => {
  let finish!: (value: { message: string }) => void;
  vi.mocked(forgotPassword).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  await fillEmail(); await submit(); await submit();
  expect(forgotPassword).toHaveBeenCalledTimes(1);
  expect(host.querySelector('.auth-alert.is-success')).toBeNull();
  await act(async () => finish({ message: 'We sent a password reset link. Check your inbox to continue.' }));
  expect(host.querySelector('.auth-alert.is-success')?.textContent).toContain('Check your inbox');
});

it('delivery failure preserves the email, offers retry and never renders success', async () => {
  vi.mocked(forgotPassword).mockRejectedValue(new AccountApiError(503, 'Email is unavailable. Please try again.', undefined, 'reset_delivery_failed'));
  await fillEmail(); await submit();
  expect(host.querySelector('.auth-alert.is-success')).toBeNull();
  expect(host.querySelector('[role=alert]')?.textContent).toMatch(/try again/i);
  expect(host.querySelector<HTMLInputElement>('input[type=email]')?.value).toBe('researcher@example.org');
  expect(host.querySelector<HTMLButtonElement>('button[type=submit]')?.disabled).toBe(false);
});
