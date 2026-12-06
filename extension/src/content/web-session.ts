import { ACCOUNT_KEY } from '../api/account-session';
import { backendOrigin } from '../api/environment';

/** Runs only on this build's own website, in the isolated content-script world.
 * No token is posted to the DOM or exposed to arXiv. Polling also supports
 * already-deployed websites without requiring a frontend release.
 */
if (window.top === window.self && location.origin === backendOrigin) {
  let last: string | null | undefined;
  let syncing = false;
  const sync = async () => {
    if (syncing) return;
    syncing = true;
    try {
      const raw = localStorage.getItem(ACCOUNT_KEY);
      if (raw === last) return;
      const result = await chrome.runtime.sendMessage({ type: 'SYNC_WEB_SESSION', session: raw });
      if (result?.ok) last = raw;
    } catch {
      // Retry on the next tick after network errors or an extension reload.
    } finally { syncing = false; }
  };
  void sync();
  window.addEventListener('storage', () => void sync());
  window.addEventListener('focus', () => void sync());
  window.setInterval(() => void sync(), 1500);
}
