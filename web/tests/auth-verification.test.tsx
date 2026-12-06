/** @vitest-environment jsdom */
import React, { act, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AuthModal, type AuthModalMode } from '../src/AuthDialogs';
import { AccountApiError, loginAccount, resendVerification, resendVerificationByEmail, verifyRegistration } from '../src/account-api';
vi.mock('../src/account-api', async () => ({ ...await vi.importActual('../src/account-api'), loginAccount: vi.fn(), verifyRegistration: vi.fn(), resendVerification: vi.fn(), resendVerificationByEmail: vi.fn() }));
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;
const authenticated = vi.fn();
const registrationId = 'a'.repeat(43);
function Harness() {
  const [mode, setMode] = useState<AuthModalMode>('login');
  return <AuthModal mode={mode} onChangeMode={setMode} onClose={vi.fn()} onAuthenticated={authenticated} />;
}
beforeEach(() => { sessionStorage.clear(); host = document.createElement('div'); document.body.append(host); root = createRoot(host); });
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.resetAllMocks(); sessionStorage.clear(); });
async function type(selector: string, value: string) {
  const input = host.querySelector<HTMLInputElement>(selector)!;
  await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value); input.dispatchEvent(new Event('input', { bubbles: true })); });
}
async function login() {
  await act(async () => root.render(<Harness />));
  await type('[name=email]', 'pending@example.org');
  await type('[name=password]', 'correct research passphrase');
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
}
it('routes an unverified password login to OTP and never authenticates before server verification', async () => {
  vi.mocked(loginAccount).mockResolvedValue({ verification_required: true, registration_id: registrationId, email: 'pending@example.org', resend_after: 60, expires_in: 300, message: 'Verify your email before signing in.' });
  vi.mocked(verifyRegistration).mockResolvedValue({ verified: true, message: 'Email verified. You can now sign in.' });
  await login();
  expect(authenticated).not.toHaveBeenCalled();
  expect(host.querySelector('[name=one-time-code]')).not.toBeNull();
  expect(host.textContent).toContain('Verify your email');
  expect(sessionStorage.getItem('semagist_verification_pending_v1')).toContain(registrationId);
  await type('[name=one-time-code]', '123456');
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(verifyRegistration).toHaveBeenCalledWith({ registration_id: registrationId, code: '123456' });
  expect(authenticated).not.toHaveBeenCalled();
  expect(host.querySelector('[name=password]')).not.toBeNull();
  expect(sessionStorage.getItem('semagist_verification_pending_v1')).toBeNull();
});
it('keeps the browser-owned pending challenge when login is within the send cooldown', async () => {
  sessionStorage.setItem('semagist_verification_pending_v1', JSON.stringify({ registrationId, email: 'pending@example.org', flow: 'register', resendAt: Date.now() + 60000, expiresAt: Date.now() + 300000 }));
  vi.mocked(loginAccount).mockResolvedValue({ verification_required: true, registration_id: '', email: 'pending@example.org', resend_after: 50, message: 'Use your latest code.' });
  await login();
  expect(host.querySelector('[name=one-time-code]')).not.toBeNull();
  expect(authenticated).not.toHaveBeenCalled();
  expect(resendVerificationByEmail).not.toHaveBeenCalled();
  expect([...host.querySelectorAll('button')].find(b => b.textContent?.includes('Resend code in'))?.disabled).toBe(true);
});
it('offers a bounded resend after a new-tab pending login without claiming a code was sent', async () => {
  vi.mocked(loginAccount).mockResolvedValue({ verification_required: true, registration_id: '', email: 'pending@example.org', resend_after: 42, message: 'Use your latest code or request a new one after the countdown.' });
  await login();
  expect(host.querySelector('[name=one-time-code]')).toBeNull();
  expect(host.querySelector<HTMLInputElement>('input[type=email]')?.value).toBe('pending@example.org');
  const send = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('Send code in'))!;
  expect(send.disabled).toBe(true);
  expect(host.textContent).not.toContain('Sent to');
  expect(resendVerificationByEmail).not.toHaveBeenCalled();
});
it('retains credentials and presents an account creation route on generic invalid login', async () => {
  vi.mocked(loginAccount).mockRejectedValue(new AccountApiError(401, 'Email or password is incorrect. Check your details or create an account if you have not registered.'));
  await login();
  expect(host.querySelector('[role=alert]')?.textContent).toContain('create an account');
  expect(host.querySelector<HTMLInputElement>('[name=email]')?.value).toBe('pending@example.org');
  expect(host.querySelector<HTMLInputElement>('[name=password]')?.value).toBe('correct research passphrase');
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === 'Create account')!.click());
  expect(host.querySelector('[name=full_name]')).not.toBeNull();
  expect(authenticated).not.toHaveBeenCalled();
});
it('accepts paste of the configured eight-digit OTP without truncating it', async () => {
  vi.mocked(loginAccount).mockResolvedValue({ verification_required: true, registration_id: registrationId, email: 'pending@example.org', resend_after: 60, otp_length: 8, message: 'Verify email.' });
  vi.mocked(verifyRegistration).mockResolvedValue({ verified: false });
  await login();
  expect(host.querySelector<HTMLInputElement>('[name=one-time-code]')?.maxLength).toBe(8);
  await type('[name=one-time-code]', '12345678');
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(verifyRegistration).toHaveBeenCalledWith({ registration_id: registrationId, code: '12345678' });
  expect(authenticated).not.toHaveBeenCalled();
});
it('recovers a challenge invalidated in another tab through email recovery after resend rejects it', async () => {
  const freshId = 'b'.repeat(43);
  sessionStorage.setItem('semagist_verification_pending_v1', JSON.stringify({ registrationId, email: 'pending@example.org', flow: 'register', resendAt: Date.now() - 1000, expiresAt: Date.now() + 300000 }));
  vi.mocked(loginAccount).mockResolvedValue({ verification_required: true, registration_id: '', email: 'pending@example.org', resend_after: 0, message: 'Verify your email.' });
  vi.mocked(resendVerification).mockRejectedValue(new AccountApiError(400, 'Start verification again to request a new code.'));
  vi.mocked(resendVerificationByEmail).mockResolvedValue({ registration_id: freshId, email: 'pending@example.org', resend_after: 60, message: 'A fresh code has been sent.' });
  await login();
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === 'Resend code')!.click());
  expect(resendVerification).toHaveBeenCalledWith({ registration_id: registrationId });
  expect(host.querySelector('[name=one-time-code]')).toBeNull();
  expect(host.querySelector<HTMLInputElement>('input[type=email]')?.value).toBe('pending@example.org');
  expect(sessionStorage.getItem('semagist_verification_pending_v1')).toBeNull();
  expect(host.querySelector('[role=alert]')?.textContent).toContain('Start verification again');
  expect(host.querySelector('.auth-alert.is-success')).toBeNull();
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === 'Send code')!.click());
  expect(resendVerificationByEmail).toHaveBeenCalledWith({ email: 'pending@example.org' });
  expect(host.querySelector('[name=one-time-code]')).not.toBeNull();
  expect(sessionStorage.getItem('semagist_verification_pending_v1')).toContain(freshId);
  expect(host.querySelector('.auth-alert.is-success')?.textContent).toContain('A fresh code has been sent.');
  expect(authenticated).not.toHaveBeenCalled();
});
