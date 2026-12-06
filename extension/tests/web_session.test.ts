import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { backendOrigin } from '../src/api/environment';
import { accountKey } from '../src/api/account-session';
import { bundledUrl } from '../src/api/environment';

describe('website session boundary', () => {
  const set = vi.fn(); const remove = vi.fn();
  const sender = { id: 'ours', frameId: 0, tab: { id: 1 } as chrome.tabs.Tab, url: backendOrigin + '/workspace' };
  beforeEach(() => {
    vi.resetModules(); set.mockReset(); remove.mockReset();
    vi.stubGlobal('chrome', { runtime: { id: 'ours' }, storage: { local: { set, remove } } });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ id: 'verified-owner' })));
  });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('validates on the configured API before storing the origin-scoped account', async () => {
    const { syncWebSession } = await import('../src/background/web-session');
    await syncWebSession({ session: JSON.stringify({ token: 'session', user: { id: 'untrusted' } }) }, sender);
    expect(fetch).toHaveBeenCalledWith(backendOrigin + '/api/v1/auth/me', { headers: { Authorization: 'Bearer session' } });
    expect(set).toHaveBeenCalledWith({ [accountKey(backendOrigin)]: JSON.stringify({ token: 'session', user: { id: 'verified-owner' } }) });
  });

  it.each([
    { ...sender, id: 'foreign' }, { ...sender, url: 'https://arxiv.org/html/123' },
    { ...sender, url: 'https://beta.example.test/workspace' }, { ...sender, frameId: 1 },
    { ...sender, url: 'https://evil.example.test/workspace' },
  ])('rejects untrusted source %# before fetching or writing', async badSender => {
    const { syncWebSession } = await import('../src/background/web-session');
    await expect(syncWebSession({ session: '{"token":"stolen"}' }, badSender)).rejects.toThrow();
    expect(fetch).not.toHaveBeenCalled(); expect(set).not.toHaveBeenCalled(); expect(remove).not.toHaveBeenCalled();
  });

  it('applies logout after an in-flight login validation', async () => {
    let resolve!: (value: Response) => void;
    vi.mocked(fetch).mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const { syncWebSession } = await import('../src/background/web-session');
    const login = syncWebSession({ session: '{"token":"session"}' }, sender);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    const logout = syncWebSession({ session: null }, sender);
    resolve(Response.json({ id: 'owner' }));
    await Promise.all([login, logout]);
    expect(remove).toHaveBeenCalledWith(accountKey(backendOrigin));
    expect(set.mock.invocationCallOrder[0]).toBeLessThan(remove.mock.invocationCallOrder[0]);
  });

  it('preserves the account during transient network failures and clears revoked sessions', async () => {
    const { syncWebSession } = await import('../src/background/web-session');
    vi.mocked(fetch).mockResolvedValueOnce(new Response('', { status: 503 }));
    await expect(syncWebSession({ session: '{"token":"session"}' }, sender)).rejects.toThrow();
    expect(remove).not.toHaveBeenCalled();
    vi.mocked(fetch).mockResolvedValueOnce(new Response('', { status: 401 }));
    await syncWebSession({ session: '{"token":"revoked"}' }, sender);
    expect(remove).toHaveBeenCalledWith(accountKey(backendOrigin));
  });
});

describe('manifest-relative resource paths', () => {
  afterEach(() => { vi.unstubAllGlobals(); });
  it.each(['background.js', 'dist/background.js'])('resolves the embedded iframe for %s', worker => {
    vi.stubGlobal('chrome', {runtime: {getManifest: () => ({background: {service_worker: worker}}), getURL: (p: string) => 'chrome-extension://ours/' + p }});
    expect(bundledUrl('sidepanel/index.html')).toBe('chrome-extension://ours/' + (worker.startsWith('dist/') ? 'dist/' : '') + 'sidepanel/index.html');
  });
});
