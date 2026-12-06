import { accountKey } from '../api/account-session';
import { backendOrigin } from '../api/environment';

let syncing: Promise<unknown> = Promise.resolve();
export function syncWebSession(message: { session?: unknown }, sender: chrome.runtime.MessageSender): Promise<void> {
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 || !sender.tab ||
      !sender.url || new URL(sender.url).origin !== backendOrigin) {
    return Promise.reject(new Error('Untrusted website session source'));
  }
  // Serialize login/logout so an older validation cannot overwrite a newer logout.
  const next = syncing.catch(() => undefined).then(async () => {
    const key = accountKey(backendOrigin);
    if (message.session === null) {
      await chrome.storage.local.remove(key);
      return;
    }
    if (typeof message.session !== 'string' || message.session.length > 65536) throw new Error('Invalid session');
    const session = JSON.parse(message.session);
    if (typeof session?.token !== 'string' || !session.token.trim()) throw new Error('Invalid session');
    const response = await fetch(backendOrigin + '/api/v1/auth/me', {
      headers: { Authorization: 'Bearer ' + session.token },
    });
    if (response.status === 401 || response.status === 403) {
      await chrome.storage.local.remove(key);
      return;
    }
    if (!response.ok) throw new Error('Could not validate website session');
    const user = await response.json();
    await chrome.storage.local.set({ [key]: JSON.stringify({ token: session.token, user }) });
  });
  syncing = next;
  return next;
}
