/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';

describe('website workspace entry points', () => {
  const action = vi.fn();
  const message = vi.fn();
  const query = vi.fn();
  const create = vi.fn();
  const update = vi.fn();
  const focus = vi.fn();
  const behavior = vi.fn();
  beforeEach(() => {
    vi.resetModules(); vi.clearAllMocks();
    behavior.mockResolvedValue(undefined); query.mockResolvedValue([]);
    create.mockResolvedValue({ id: 12 }); update.mockResolvedValue({}); focus.mockResolvedValue({});
    vi.stubGlobal('chrome', {
      runtime: { id: 'semagist', getURL: (path: string) => `chrome-extension://semagist/${path}`, onMessage: { addListener: message } },
      sidePanel: { setPanelBehavior: behavior }, action: { onClicked: { addListener: action } },
      tabs: { query, create, update }, windows: { update: focus },
    });
  });

  it('opens the deployed website without requiring the sidePanel API', async () => {
    const { openWorkspace } = await import('../src/background/index');
    await openWorkspace();
    expect(behavior).not.toHaveBeenCalled();
    expect(create).toHaveBeenCalledWith({ url: 'http://localhost:8000/workspace' });
    expect(action).toHaveBeenCalledOnce();
  });

  it('focuses an existing workspace including reader deep links instead of duplicating tabs', async () => {
    query.mockResolvedValue([{ id: 42, windowId: 7, url: 'http://localhost:8000/workspace?paper=2410.12345' }]);
    const { openWorkspace } = await import('../src/background/index');
    await openWorkspace();
    expect(create).not.toHaveBeenCalled();
    expect(update).toHaveBeenCalledWith(42, { active: true });
    expect(focus).toHaveBeenCalledWith(7, { focused: true });
  });

  it('coalesces rapid repeated clicks into one tab creation', async () => {
    const { openWorkspace } = await import('../src/background/index');
    await Promise.all([openWorkspace(), openWorkspace(), openWorkspace()]);
    expect(query).toHaveBeenCalledOnce();
    expect(create).toHaveBeenCalledOnce();
  });

  it('accepts the overlay launcher from this extension and ignores other messages', async () => {
    await import('../src/background/index');
    const listener = message.mock.calls[0][0]; const respond = vi.fn();
    expect(listener({ type: 'OPEN_WORKSPACE' }, { id: 'foreign' }, respond)).toBe(false);
    expect(listener({ type: 'ANALYZE_PAGE' }, { id: 'semagist' }, respond)).toBe(false);
    expect(listener({ type: 'OPEN_WORKSPACE' }, { id: 'semagist' }, respond)).toBe(true);
    await vi.waitFor(() => expect(respond).toHaveBeenCalledWith({ ok: true }));
    expect(create).toHaveBeenCalledOnce();
  });
});
