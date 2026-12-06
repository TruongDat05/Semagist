import { AccountProfile, CreditSummary } from '../api/types';

export function getBackendOrigin(): string {
  const raw =
    (typeof process !== 'undefined' && process.env?.BACKEND_URL) || 'http://localhost:8000';
  return raw.replace(/\/+$/, '');
}

export function isUnlimitedAccount(
  account?: Pick<AccountProfile, 'role'> | null,
  credits?: CreditSummary | null
): boolean {
  const role = account?.role;
  return Boolean(
    role === 'admin' ||
      role === 'super_admin' ||
      credits?.is_unlimited ||
      credits?.plan?.unlimited
  );
}

export function resolvePlanLabel(
  credits?: CreditSummary | null,
  unlimited = false
): string {
  const plan = credits?.plan?.plan;
  const expiresAt = credits?.plan?.expires_at;
  if (unlimited || plan === 'ultimate') return 'Ultimate';
  if ((plan === 'max' || plan === 'pro') && (!expiresAt || expiresAt > Date.now() / 1000)) {
    return plan === 'max' ? 'Research Max' : 'Research Pro';
  }
  return 'Free plan';
}

export function formatCreditsCount(value: number): string {
  return Math.round(value).toLocaleString();
}

export function computeCreditProgressPct(
  credits?: CreditSummary | null,
  unlimited = false
): number {
  if (unlimited) return 100;
  const available = credits?.available_credits;
  if (typeof available !== 'number') return 0;
  const now = Date.now() / 1000;
  const lots = credits?.lots || [];
  const activeGranted = lots
    .filter((lot) => lot.expires_at === null || lot.expires_at > now)
    .reduce((sum, lot) => sum + (lot.granted_credits || 0), 0);
  const denominator = activeGranted > 0 ? activeGranted : 5000;
  if (available <= 0) return 0;
  return Math.min(100, Math.max(0, (available / denominator) * 100));
}
