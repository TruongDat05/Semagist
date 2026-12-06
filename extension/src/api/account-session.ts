/** Shared verified account session written by the full-tab workspace. */
export const ACCOUNT_KEY = 'semagist_account_session_v1';
export function accountKey(origin: string): string { return `${ACCOUNT_KEY}:${origin.replace(/\/+$/, '')}`; }
export async function readAccountToken(origin: string): Promise<string | null> {
  const storage = typeof chrome !== 'undefined' ? chrome.storage?.local : undefined;
  if (!storage) return null;
  const values = await storage.get(accountKey(origin));
  try {
    const raw = values[accountKey(origin)];
    const session = typeof raw === 'string' ? JSON.parse(raw) : raw;
    return typeof session?.token === 'string' && session.token ? session.token : null;
  } catch { return null; }
}
