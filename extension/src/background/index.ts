/** The toolbar and reader open the deployed website. */
import { backendOrigin } from '../api/environment';
import { syncWebSession } from './web-session';

let openingWorkspace: Promise<void> | undefined;

async function focusWorkspace(route?: 'home' | 'workspace' | 'admin'): Promise<void> {
  const base = backendOrigin + '/workspace';
  const url = route === 'admin' ? backendOrigin + '/admin' : base;
  const tabs = await chrome.tabs.query({});
  const existing = tabs.find(tab => tab.url?.split('?')[0].split('#')[0] === base);
  if (existing?.id !== undefined) {
    await chrome.tabs.update(existing.id, route ? { active: true, url } : { active: true });
    if (existing.windowId !== undefined) await chrome.windows.update(existing.windowId, { focused: true });
  } else {
    await chrome.tabs.create({ url });
  }
}

export function openWorkspace(route?: 'home' | 'workspace' | 'admin'): Promise<void> {
  if (!openingWorkspace) openingWorkspace = focusWorkspace(route).finally(() => { openingWorkspace = undefined; });
  return openingWorkspace;
}

chrome.action.onClicked.addListener(() => {
  void openWorkspace().catch(error => console.error('Could not open Semagist workspace:', error));
});

// Only this extension's pages/content scripts can request website navigation.
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (message?.type === 'SYNC_WEB_SESSION') {
    void syncWebSession(message, sender).then(() => respond({ ok: true }), () => respond({ ok: false }));
    return true;
  }
  if (message?.type !== 'OPEN_WORKSPACE' || sender.id !== chrome.runtime.id) return false;
  void openWorkspace(message.route).then(() => respond({ ok: true }), () => respond({ ok: false }));
  return true;
});
