import base from './vitest.security.config.mjs';

export default { ...base, test: { ...base.test, include: [
  'tests/account-polling.test.tsx',
  'tests/auth-session-races.test.tsx',
  'tests/auth-verification.test.tsx',
  'tests/password-recovery.test.tsx',
  'tests/admin-reauth-dialog.test.tsx',
  'tests/turnstile-and-cross-tab-logout.test.tsx',
] } };
