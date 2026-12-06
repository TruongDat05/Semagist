/** Retry a rejected Admin mutation only after explicit, successful reauthentication. */
export interface AdminReauthRequest {
  token: string;
  resolve: () => void;
  reject: () => void;
}

export const ADMIN_REAUTH_EVENT = 'semagist-admin-reauth';
let pending: { token: string; promise: Promise<void> } | null = null;

export async function fetchWithAdminReauth(url: string, init: RequestInit, token: string): Promise<Response> {
  const response = await fetch(url, init);
  if (response.status !== 403 || typeof window === 'undefined') return response;
  const body = await response.clone().json().catch(() => null);
  if (body?.detail?.code !== 'ADMIN_REAUTH_REQUIRED') return response;
  if (init.signal?.aborted) return response;
  if (!pending || pending.token !== token) {
    const promise = new Promise<void>((resolve, reject) => {
      const event = new CustomEvent<AdminReauthRequest>(ADMIN_REAUTH_EVENT, {
        cancelable: true,
        detail: { token, resolve, reject: () => reject(new Error('Administrator verification cancelled.')) },
      });
      if (window.dispatchEvent(event)) reject(new Error('Sign in again to continue.'));
    });
    const entry = { token, promise };
    pending = entry;
    void promise.finally(() => { if (pending === entry) pending = null; }).catch(() => undefined);
  }
  try { await pending.promise; } catch { return response; }
  if (init.signal?.aborted) return response;
  // The first response was a dependency rejection, before any mutation occurred.
  return fetch(url, init);
}
