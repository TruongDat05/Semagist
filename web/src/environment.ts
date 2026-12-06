/** The same UI runs in an extension tab and in the local development preview. */
declare const __SEMAGIST_BACKEND_URL__: string;

export const inExtension = location.protocol === 'chrome-extension:';
export const backendOrigin = __SEMAGIST_BACKEND_URL__.replace(/\/+$/, '');

export function apiUrl(path: string): string {
  return (inExtension ? backendOrigin : '') + path;
}

export function assetUrl(path: string): string {
  const runtime = (globalThis as typeof globalThis & { chrome?: { runtime?: { getURL(path: string): string } } }).chrome?.runtime;
  if (inExtension && runtime) return runtime.getURL('workspace/' + path);
  return new URL(path, inExtension ? document.baseURI : location.origin + '/').href;
}

interface SessionStorage {
  get(key: string): Promise<Record<string, unknown>>;
  set(items: Record<string, string>): Promise<void>;
}

export function extensionSessionStorage(): SessionStorage | undefined {
  return (globalThis as typeof globalThis & { chrome?: { storage?: { local?: SessionStorage } } }).chrome?.storage?.local;
}
