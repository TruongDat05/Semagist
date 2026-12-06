/**
 * @vitest-environment jsdom
 */
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

import { act } from 'react';
import { createRoot, Root } from 'react-dom/client';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  ACCENT_COLOR_OPTIONS,
  FONT_OPTIONS,
  SINGLE_FONT_STACK,
  DEFAULT_PRESET_LIGHT,
  DEFAULT_PRESET_DARK,
  applyAppearanceToDOM,
  loadAppearancePreferences,
  saveAppearancePreferences,
} from '../src/sidepanel/theme';
import { Header } from '../src/sidepanel/Header';
import { AccountPanel } from '../src/sidepanel/AccountPanel';
import { AccountProfile, CreditSummary } from '../src/api/types';
import { PageType } from '../src/messages';
import { initOverlay } from '../src/content/overlay';

describe('Monochrome Black & White Theme System (Single Inter Font)', () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    document.documentElement.removeAttribute('data-theme');
    document.documentElement.removeAttribute('style');
    localStorage.clear();
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    document.getElementById('semagist-agent-host')?.remove();
    document.getElementById('semagist-fonts-link')?.remove();
    vi.unstubAllGlobals();
  });

  it('uses a single Inter font stack and pure Black & White monochrome tokens', () => {
    expect(ACCENT_COLOR_OPTIONS).toEqual([
      { id: 'default', name: 'Monochrome Ink', lightValue: '#111113', darkValue: '#f5f5f7' },
    ]);
    expect(FONT_OPTIONS).toHaveLength(1);
    expect(FONT_OPTIONS[0].id).toBe('inter');
    expect(FONT_OPTIONS[0].cssValue).toBe(SINGLE_FONT_STACK);
    expect(SINGLE_FONT_STACK).toContain("'Inter'");
  });

  it('saves, loads, and applies White and Black theme presets cleanly', async () => {
    await saveAppearancePreferences(DEFAULT_PRESET_DARK);
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');

    const loaded = await loadAppearancePreferences();
    expect(loaded.theme).toBe('dark');
    expect(loaded.fontFamily).toBe('inter');

    applyAppearanceToDOM({ ...DEFAULT_PRESET_DARK, fontSize: 15 });
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(document.documentElement.style.getPropertyValue('--color-primary')).toBe('');
    expect(document.documentElement.style.getPropertyValue('--font-size-base')).toBe('15px');

    applyAppearanceToDOM(DEFAULT_PRESET_LIGHT);
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(document.documentElement.style.getPropertyValue('--color-primary')).toBe('');
  });

  it('cycles theme button labels cleanly across light -> dark -> light in Header', async () => {
    const baseProps = {
      context: {
        isSupported: true,
        arxivId: '2504.01346',
        version: 'v1',
        pageType: PageType.HTML,
        canonicalUrl: 'https://arxiv.org/html/2504.01346v1',
        htmlUrl: 'https://arxiv.org/html/2504.01346v1',
      },
      paperStatus: null,
      onToggleTheme: vi.fn(),
      onNewConversation: vi.fn(),
      isBusy: false,
    };

    for (const [theme, expectedTitle] of [
      ['light', 'Switch to dark theme'],
      ['dark', 'Switch to light theme'],
    ] as const) {
      await act(async () => {
        root.render(<Header {...baseProps} theme={theme} />);
      });
      const btn = container.querySelector('.icon-control-btn[title*="theme"]') as HTMLButtonElement;
      expect(btn).not.toBeNull();
      expect(btn.getAttribute('title')).toBe(expectedTitle);
      expect(btn.getAttribute('aria-label')).toBe(expectedTitle);
    }
  });

  it('displays live credits and account details in Header popover', async () => {
    const account: AccountProfile = {
      owner_id: 'owner_1',
      verified_email: 'linh@example.com',
      name: 'Linh Nguyen',
      research_area: 'RAG',
      nationality: 'VN',
      memory_enabled: true,
      onboarded: true,
      identities: [],
      auth_providers: { google: true, github: false },
    };
    const credits: CreditSummary = {
      available_credits: 4250,
      held_credits: 50,
      plan: { plan: 'pro', expires_at: null },
      quotas: {
        '5h': { remaining: 120000, limit: 150000 },
        '7d': { remaining: 880000, limit: 1000000 },
      },
    };
    const onRefreshCredits = vi.fn();

    await act(async () => {
      root.render(
        <Header
          context={null}
          paperStatus={null}
          theme="light"
          onToggleTheme={vi.fn()}
          onNewConversation={vi.fn()}
          isBusy={false}
          account={account}
          credits={credits}
          onRefreshCredits={onRefreshCredits}
          onSettings={vi.fn()}
        />
      );
    });

    const pill = container.querySelector('.account-pill-btn') as HTMLButtonElement;
    expect(pill).not.toBeNull();
    expect(pill.textContent).toContain('4,250 RC');

    await act(async () => {
      pill.click();
    });

    expect(onRefreshCredits).toHaveBeenCalledOnce();
    const popover = container.querySelector('.account-popover');
    expect(popover).not.toBeNull();
    expect(popover?.textContent).toContain('Linh Nguyen');
    expect(popover?.textContent).toContain('linh@example.com');
    expect(popover?.textContent).toContain('Research Pro');
    expect(popover?.textContent).toContain('4,250 RC');
    expect(popover?.textContent).toContain('50 RC held');
    expect(popover?.textContent).toContain('120,000 / 150,000');
  });

  it('normalizes legacy preferences to monochrome Inter and Dark mode', async () => {
    localStorage.setItem('semagist_ui_theme', 'github');
    localStorage.setItem(
      'semagist_appearance_prefs',
      JSON.stringify({
        theme: 'github',
        accentColor: '#a371f7',
        textColor: '#f0f6fc',
        fontFamily: 'manrope',
        fontSize: 16,
      })
    );
    const preferences = await loadAppearancePreferences();
    expect(preferences).toMatchObject({
      theme: 'dark',
      accentColor: '',
      textColor: '',
      fontFamily: 'inter',
      fontSize: 16,
    });
    await saveAppearancePreferences(preferences);
    expect(localStorage.getItem('semagist_ui_theme')).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('renders only White and Black preset radio buttons in AccountPanel and switches to Dark', async () => {
    const account: AccountProfile = {
      owner_id: 'owner_theme',
      name: 'Researcher',
      research_area: 'IR',
      nationality: 'VN',
      memory_enabled: true,
      onboarded: true,
      identities: [],
      auth_providers: { google: false, github: false },
    };
    const onAppearanceChange = vi.fn();

    await act(async () => {
      root.render(
        <AccountPanel
          client={{ getMemories: vi.fn().mockResolvedValue([]) } as any}
          account={account}
          onSaved={vi.fn()}
          refresh={vi.fn()}
          appearance={DEFAULT_PRESET_LIGHT}
          onAppearanceChange={onAppearanceChange}
        />
      );
    });

    const radios = Array.from(
      container.querySelectorAll('.preset-toggle-grid [role="radio"]')
    ) as HTMLButtonElement[];
    expect(radios).toHaveLength(2);
    expect(radios.map((r) => r.textContent)).toEqual(
      expect.arrayContaining([
        expect.stringContaining('White'),
        expect.stringContaining('Black'),
      ])
    );
    expect(container.querySelector('[aria-label="Electric Blue accent"]')).toBeNull();
    expect(container.querySelector('#font-family-label')).toBeNull();

    const darkBtn = radios.find((r) => r.textContent?.includes('Black'))!;
    await act(async () => {
      darkBtn.click();
    });

    expect(onAppearanceChange).toHaveBeenCalledWith(expect.objectContaining({ theme: 'dark' }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
  });

  it('migrates legacy GitHub settings to Dark in the Shadow DOM without blue or green slop', async () => {
    const addListener = vi.fn();
    vi.stubGlobal('chrome', {
      runtime: { getURL: (path: string) => `chrome-extension://test/${path}` },
      storage: {
        local: {
          get: vi.fn(async () => ({ semagist_appearance_prefs: { theme: 'github' } })),
          set: vi.fn(async () => {}),
        },
        onChanged: { addListener },
      },
    });

    initOverlay();
    await vi.waitFor(() => {
      const host = document.getElementById('semagist-agent-host');
      expect(host?.getAttribute('data-theme')).toBe('dark');
    });

    const host = document.getElementById('semagist-agent-host');
    expect(host).not.toBeNull();
    const styleText = host?.shadowRoot?.querySelector('style')?.textContent || '';
    expect(styleText).toContain(":host([data-theme='dark'])");
    expect(styleText).not.toMatch(/#0066ff|#3b82f6|#58a6ff|#365314|#a3e635|#84cc16/i);
    expect(host?.shadowRoot?.textContent).not.toContain('Scholar');

    const onChangedListener = addListener.mock.calls[0]?.[0] as
      | ((changes: Record<string, any>, area: string) => void)
      | undefined;
    expect(onChangedListener).toBeTypeOf('function');
    onChangedListener?.({ semagist_appearance_prefs: { newValue: { theme: 'light' } } }, 'local');
    expect(host?.getAttribute('data-theme')).toBe('light');
    onChangedListener?.({ semagist_ui_theme: { newValue: 'github' } }, 'local');
    expect(host?.getAttribute('data-theme')).toBe('dark');
  });
});
