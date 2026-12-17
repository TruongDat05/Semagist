import { bundledUrl } from '../api/environment';
/**
 * In-Page Floating Semagist AI Research Agent Widget for arXiv pages.
 *
 * Provides:
 * 1. Floating Action Button (FAB) docked on page when hidden/minimized.
 * 2. Draggable & 8-direction resizable floating window (4 corners, 4 edges).
 * 3. Header controls: Minimize (_), Free Transform, Maximize/Restore, Close (x).
 * 4. Isolated Shadow DOM synced with Semagist White / Dark themes.
 * 5. Transparent pointer-events shield during drag and resize so iframe never eats mouse events.
 */

export function initOverlay(): void {
  // Only inject once in top frame of arXiv pages
  if (window.top !== window.self) return;
  if (document.getElementById('semagist-agent-host')) return;

  // Register bundled typography in document.head so Shadow DOM inherits @font-face cleanly
  const fontsUrl = typeof chrome !== 'undefined' && chrome.runtime
    ? bundledUrl('sidepanel/fonts/fonts.css')
    : '';
  if (fontsUrl && !document.getElementById('semagist-fonts-link')) {
    const fontLink = document.createElement('link');
    fontLink.id = 'semagist-fonts-link';
    fontLink.rel = 'stylesheet';
    fontLink.href = fontsUrl;
    document.head?.appendChild(fontLink);
  }

  const host = document.createElement('div');
  host.id = 'semagist-agent-host';
  document.documentElement.appendChild(host);
  const shadow = host.attachShadow({ mode: 'open' });

  // Detect active arXiv context for titlebar badge without touching page DOM
  const pathname = typeof window !== 'undefined' && window.location ? window.location.pathname || '' : '';
  const arxivMatch = pathname.match(/^\/(html|abs)\/([^/?#]+)/i);
  const activePaperMode = arxivMatch ? arxivMatch[1].toLowerCase() : '';
  const activePaperId = arxivMatch ? decodeURIComponent(arxivMatch[2]).replace(/\/+$/, '') : '';
  const headerBadgeText = activePaperId ? activePaperId.slice(0, 22) : 'arXiv';

  // Styles for FAB, floating modal, header, resizers, and iframe
  const style = document.createElement('style');
  style.textContent = `
    :host {
      all: initial;
      --pl-font-sans: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      --pl-font-display: var(--pl-font-sans);
      --pl-font-mono: 'Geist Mono', 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
      --pl-ease-spring: cubic-bezier(0.22, 1, 0.36, 1);

      /* Warm Archival Paper & Deep Charcoal Ink (Synced with Semagist Web) */
      --pl-frame-bg: rgba(250, 248, 245, 0.97);
      --pl-header-bg: rgba(242, 239, 232, 0.94);
      --pl-frame-border: rgba(27, 28, 23, 0.13);
      --pl-frame-specular: rgba(255, 253, 249, 0.95);
      --pl-frame-shadow:
        0 26px 64px -18px rgba(27, 28, 23, 0.22),
        0 8px 22px -8px rgba(27, 28, 23, 0.10),
        0 0 0 1px rgba(27, 28, 23, 0.04),
        inset 0 1px 0 var(--pl-frame-specular);
      --pl-divider: rgba(27, 28, 23, 0.09);
      --pl-ink: #1b1c17;
      --pl-ink-muted: #5e6256;
      --pl-badge-bg: #fffdf9;
      --pl-badge-border: rgba(27, 28, 23, 0.11);
      --pl-badge-text: #474a3f;
      --pl-ctrl-hover: rgba(27, 28, 23, 0.065);
      --pl-accent: #1f4eb8;
      --pl-accent-soft: rgba(31, 78, 184, 0.10);
      --pl-accent-border: rgba(31, 78, 184, 0.28);
      --pl-teal: #0a6866;
      --pl-resizer: rgba(27, 28, 23, 0.26);
      --pl-resizer-active: #1f4eb8;
      --pl-transform-bg: #f2efe8;
      --pl-transform-border: rgba(27, 28, 23, 0.12);

      /* Floating Launcher Pill (High-Contrast Ink Capsule) */
      --pl-fab-bg: #1b1c17;
      --pl-fab-hover-bg: #292b23;
      --pl-fab-text: #faf8f5;
      --pl-fab-border: rgba(250, 248, 245, 0.14);
      --pl-fab-hover-ring: rgba(31, 78, 184, 0.32);
      --pl-fab-shadow:
        0 14px 32px -8px rgba(27, 28, 23, 0.36),
        0 3px 10px -2px rgba(27, 28, 23, 0.18),
        inset 0 1px 0 rgba(255, 255, 255, 0.08);
      --pl-fab-dot: #57dbc7;
      --pl-fab-dot-ring: #1b1c17;
      --pl-fab-kbd-bg: rgba(250, 248, 245, 0.10);
      --pl-fab-kbd-border: rgba(250, 248, 245, 0.16);
      --pl-fab-kbd-text: rgba(250, 248, 245, 0.78);
      --sg-fab-t0: #82b1ff;
      --sg-fab-t1: #5c91f5;
      --sg-fab-t2: #356cd9;
      --sg-fab-b0: #57dbc7;
      --sg-fab-b1: #2ac9b3;
      --sg-fab-b2: #0a8d8b;
      --sg-hdr-t0: #1f4eb8;
      --sg-hdr-t1: #1b46a8;
      --sg-hdr-t2: #173c91;
      --sg-hdr-b0: #165ea8;
      --sg-hdr-b1: #0e7898;
      --sg-hdr-b2: #0a6866;
      --sg-brand-ink: #1b1c17;

      font-family: var(--pl-font-sans);
    }

    :host([data-theme='dark']) {
      --pl-frame-bg: rgba(15, 20, 28, 0.97);
      --pl-header-bg: rgba(20, 26, 36, 0.95);
      --pl-frame-border: rgba(240, 242, 238, 0.12);
      --pl-frame-specular: rgba(240, 242, 238, 0.06);
      --pl-frame-shadow:
        0 30px 72px -14px rgba(0, 0, 0, 0.76),
        0 10px 26px -6px rgba(0, 0, 0, 0.52),
        0 0 0 1px rgba(240, 242, 238, 0.05),
        inset 0 1px 0 var(--pl-frame-specular);
      --pl-divider: rgba(240, 242, 238, 0.09);
      --pl-ink: #f0f2ee;
      --pl-ink-muted: #969e98;
      --pl-badge-bg: #161c26;
      --pl-badge-border: rgba(240, 242, 238, 0.11);
      --pl-badge-text: #c3c9c2;
      --pl-ctrl-hover: rgba(240, 242, 238, 0.09);
      --pl-accent: #82b1ff;
      --pl-accent-soft: rgba(130, 177, 255, 0.14);
      --pl-accent-border: rgba(130, 177, 255, 0.32);
      --pl-teal: #57dbc7;
      --pl-resizer: rgba(240, 242, 238, 0.28);
      --pl-resizer-active: #82b1ff;
      --pl-transform-bg: #141a24;
      --pl-transform-border: rgba(240, 242, 238, 0.11);

      --pl-fab-bg: #faf8f5;
      --pl-fab-hover-bg: #ffffff;
      --pl-fab-text: #1b1c17;
      --pl-fab-border: rgba(27, 28, 23, 0.14);
      --pl-fab-hover-ring: rgba(130, 177, 255, 0.34);
      --pl-fab-shadow:
        0 16px 36px -8px rgba(0, 0, 0, 0.62),
        0 3px 10px -2px rgba(0, 0, 0, 0.38);
      --pl-fab-dot: #0a6866;
      --pl-fab-dot-ring: #faf8f5;
      --pl-fab-kbd-bg: rgba(27, 28, 23, 0.07);
      --pl-fab-kbd-border: rgba(27, 28, 23, 0.12);
      --pl-fab-kbd-text: #474a3f;
      --sg-fab-t0: #1f4eb8;
      --sg-fab-t1: #1b46a8;
      --sg-fab-t2: #173c91;
      --sg-fab-b0: #165ea8;
      --sg-fab-b1: #0e7898;
      --sg-fab-b2: #0a6866;
      --sg-hdr-t0: #82b1ff;
      --sg-hdr-t1: #5c91f5;
      --sg-hdr-t2: #356cd9;
      --sg-hdr-b0: #57dbc7;
      --sg-hdr-b1: #2ac9b3;
      --sg-hdr-b2: #0a8d8b;
      --sg-brand-ink: #f0f2ee;
    }

    *, *::before, *::after { box-sizing: border-box; }

    /* Floating Action Button (FAB) */
    .semagist-fab {
      position: fixed;
      right: 24px;
      bottom: 24px;
      z-index: 2147483647;
      display: inline-flex;
      align-items: center;
      gap: 9px;
      padding: 8px 16px 8px 10px;
      background: var(--pl-fab-bg);
      color: var(--pl-fab-text);
      border: 1px solid var(--pl-fab-border);
      border-radius: 9999px;
      box-shadow: var(--pl-fab-shadow);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      cursor: pointer;
      font-family: var(--pl-font-sans);
      font-size: 13px;
      font-weight: 500;
      letter-spacing: -0.01em;
      transition: transform 0.24s var(--pl-ease-spring), box-shadow 0.2s ease, background-color 0.2s ease;
      user-select: none;
    }

    .semagist-fab:hover {
      transform: translateY(-2px);
      background: var(--pl-fab-hover-bg);
      box-shadow: var(--pl-fab-shadow), 0 0 0 1px var(--pl-fab-hover-ring);
    }

    .semagist-fab:active {
      transform: translateY(0) scale(0.97);
    }

    .semagist-fab:focus-visible {
      outline: 2px solid var(--pl-accent);
      outline-offset: 3px;
    }

    .semagist-fab.hidden {
      display: none !important;
    }

    .fab-icon-glow {
      position: relative;
      display: flex;
      align-items: center;
      justify-content: center;
      width: 24px;
      height: 24px;
      border-radius: 50%;
      background: color-mix(in srgb, var(--pl-fab-text) 10%, transparent);
    }

    .fab-dot {
      position: absolute;
      top: 0;
      right: 0;
      width: 6px;
      height: 6px;
      background-color: var(--pl-fab-dot);
      border: 1.5px solid var(--pl-fab-dot-ring);
      border-radius: 50%;
      opacity: 0.9;
    }

    .fab-label {
      white-space: nowrap;
      font-family: var(--pl-font-sans);
      font-weight: 600;
      font-size: 13.5px;
      letter-spacing: -0.015em;
    }

    .fab-kbd {
      padding: 1.5px 6px;
      border-radius: 6px;
      border: 1px solid var(--pl-fab-kbd-border);
      background: var(--pl-fab-kbd-bg);
      color: var(--pl-fab-kbd-text);
      font-family: var(--pl-font-mono);
      font-size: 10px;
      font-weight: 500;
      letter-spacing: 0.01em;
      line-height: 1.4;
      white-space: nowrap;
    }

    /* Floating Modal Window */
    .semagist-modal {
      position: fixed;
      right: 24px;
      bottom: 24px;
      width: 456px;
      height: 700px;
      max-width: calc(100vw - 24px);
      max-height: calc(100vh - 24px);
      min-width: min(320px, calc(100vw - 24px));
      min-height: min(380px, calc(100vh - 24px));
      z-index: 2147483646;
      background: var(--pl-frame-bg);
      border: 1px solid var(--pl-frame-border);
      border-radius: 18px;
      box-shadow: var(--pl-frame-shadow);
      backdrop-filter: blur(18px);
      -webkit-backdrop-filter: blur(18px);
      display: flex;
      flex-direction: column;
      overflow: hidden;
      opacity: 0;
      transform: scale(0.97) translateY(8px);
      pointer-events: none;
      transition: opacity 0.22s var(--pl-ease-spring), transform 0.22s var(--pl-ease-spring), border-color 0.2s ease, border-radius 0.2s ease;
    }

    .semagist-modal.visible {
      opacity: 1;
      transform: scale(1) translateY(0);
      pointer-events: auto;
    }

    .semagist-modal.docked-right {
      width: min(444px, calc(100vw - 24px)) !important;
      height: calc(100vh - 24px) !important;
      border-radius: 16px;
    }

    .semagist-modal.maximized {
      width: min(920px, calc(100vw - 32px)) !important;
      height: min(860px, calc(100vh - 32px)) !important;
      border-radius: 20px;
    }

    /* Slim Unified Window Chrome */
    .modal-header {
      height: 40px;
      min-height: 40px;
      background: var(--pl-header-bg);
      border-bottom: 1px solid var(--pl-divider);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 10px 0 14px;
      cursor: grab;
      user-select: none;
      transition: background-color 0.2s ease;
    }

    .modal-header:active {
      cursor: grabbing;
    }

    .header-brand-group {
      display: flex;
      align-items: center;
      gap: 8px;
      min-width: 0;
    }

    .header-brand-icon {
      color: var(--pl-ink);
      flex-shrink: 0;
    }

    .header-title {
      font-family: var(--pl-font-sans);
      font-size: 13.5px;
      font-weight: 650;
      color: var(--sg-brand-ink);
      letter-spacing: -0.028em;
      white-space: nowrap;
    }

    .header-badge {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-family: var(--pl-font-mono);
      font-size: 10.5px;
      font-weight: 500;
      font-variant-numeric: tabular-nums;
      background: var(--pl-badge-bg);
      color: var(--pl-badge-text);
      border: 1px solid var(--pl-badge-border);
      padding: 1.5px 8px;
      border-radius: 9999px;
      white-space: nowrap;
      max-width: 140px;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .header-badge-dot {
      width: 5.5px;
      height: 5.5px;
      border-radius: 9999px;
      background: var(--pl-teal);
      flex-shrink: 0;
    }

    .header-badge-dot.is-abstract {
      background: var(--pl-ink-muted);
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 2px;
      flex-shrink: 0;
    }

    .header-btn {
      width: 26px;
      height: 26px;
      display: flex;
      align-items: center;
      justify-content: center;
      background: transparent;
      border: 1px solid transparent;
      border-radius: 8px;
      color: var(--pl-ink-muted);
      cursor: pointer;
      transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease, transform 0.12s ease;
      padding: 0;
    }

    .header-btn:hover {
      background: var(--pl-ctrl-hover);
      color: var(--pl-ink);
    }

    .header-btn:active {
      transform: scale(0.93);
    }

    .header-btn:focus-visible {
      outline: 2px solid var(--pl-accent);
      outline-offset: 1px;
    }

    .header-btn[aria-pressed='true'] {
      background: var(--pl-accent-soft);
      color: var(--pl-accent);
      border-color: var(--pl-accent-border);
    }

    .header-btn.btn-close:hover {
      background: rgba(180, 35, 24, 0.10);
      color: #b42318;
    }

    :host([data-theme='dark']) .header-btn.btn-close:hover {
      background: rgba(255, 133, 125, 0.14);
      color: #ff857d;
    }

    /* Iframe Container */
    .modal-body {
      flex: 1;
      position: relative;
      width: 100%;
      height: calc(100% - 40px);
      overflow: hidden;
      background: transparent;
    }

    .modal-iframe {
      width: 100%;
      height: 100%;
      border: none;
      display: block;
    }

    /* Transparent Drag Shield to prevent iframe capturing mouse events */
    .drag-shield {
      position: absolute;
      inset: 0;
      z-index: 9999;
      display: none;
      background: transparent;
    }

    .drag-shield.active {
      display: block !important;
    }

    /* 8-Way Resizer Handles (Refined tactile pills & corner arcs) */
    .resizer {
      position: absolute;
      z-index: 10000;
      border: 0;
      padding: 0;
      background: transparent;
      touch-action: none;
    }

    .resizer.nw { top: 0; left: 0; width: 14px; height: 14px; cursor: nwse-resize; }
    .resizer.ne { top: 0; right: 0; width: 14px; height: 14px; cursor: nesw-resize; }
    .resizer.sw { bottom: 0; left: 0; width: 14px; height: 14px; cursor: nesw-resize; }
    .resizer.se { bottom: 0; right: 0; width: 14px; height: 14px; cursor: nwse-resize; }

    .resizer.n { top: 0; left: 16px; right: 16px; height: 6px; cursor: ns-resize; }
    .resizer.s { bottom: 0; left: 16px; right: 16px; height: 6px; cursor: ns-resize; }
    .resizer.w { left: 0; top: 16px; bottom: 16px; width: 6px; cursor: ew-resize; }
    .resizer.e { right: 0; top: 16px; bottom: 16px; width: 6px; cursor: ew-resize; }

    .resizer::after {
      content: '';
      position: absolute;
      opacity: 0;
      transition: opacity 0.16s ease, background-color 0.16s ease, border-color 0.16s ease;
    }

    .resizer.n::after,
    .resizer.s::after {
      left: 50%;
      width: 26px;
      height: 3px;
      border-radius: 9999px;
      background: var(--pl-resizer);
      transform: translateX(-50%);
    }
    .resizer.n::after { top: 2px; }
    .resizer.s::after { bottom: 2px; }

    .resizer.w::after,
    .resizer.e::after {
      top: 50%;
      width: 3px;
      height: 26px;
      border-radius: 9999px;
      background: var(--pl-resizer);
      transform: translateY(-50%);
    }
    .resizer.w::after { left: 2px; }
    .resizer.e::after { right: 2px; }

    .resizer.nw::after,
    .resizer.ne::after,
    .resizer.sw::after,
    .resizer.se::after {
      width: 9px;
      height: 9px;
      border-color: var(--pl-resizer);
      border-style: solid;
      border-width: 0;
    }
    .resizer.nw::after { left: 4px; top: 4px; border-top-width: 2px; border-left-width: 2px; border-top-left-radius: 4px; }
    .resizer.ne::after { right: 4px; top: 4px; border-top-width: 2px; border-right-width: 2px; border-top-right-radius: 4px; }
    .resizer.sw::after { left: 4px; bottom: 4px; border-bottom-width: 2px; border-left-width: 2px; border-bottom-left-radius: 4px; }
    .resizer.se::after { right: 4px; bottom: 4px; border-bottom-width: 2px; border-right-width: 2px; border-bottom-right-radius: 4px; }

    .semagist-modal:hover .resizer.se::after,
    .semagist-modal.transform-active .resizer::after,
    .resizer:hover::after,
    .resizer:focus-visible::after {
      opacity: 1;
    }

    .resizer:hover::after,
    .resizer:focus-visible::after {
      border-color: var(--pl-resizer-active);
    }
    .resizer.n:hover::after,
    .resizer.s:hover::after,
    .resizer.w:hover::after,
    .resizer.e:hover::after {
      background: var(--pl-resizer-active);
    }

    .resizer:focus-visible {
      outline: 2px solid var(--pl-accent);
      outline-offset: -2px;
      border-radius: 4px;
    }

    .semagist-modal.transform-active {
      outline: 2px solid var(--pl-accent);
      outline-offset: 2px;
    }

    .transform-bar {
      display: flex;
      gap: 6px;
      align-items: center;
      justify-content: center;
      padding: 6px 10px;
      background: var(--pl-transform-bg);
      border-bottom: 1px solid var(--pl-divider);
      color: var(--pl-ink-muted);
      font-family: var(--pl-font-mono);
      font-size: 10.5px;
    }
    .transform-bar[hidden] { display: none; }
    .transform-bar button {
      padding: 3px 8px;
      border: 1px solid var(--pl-transform-border);
      border-radius: 6px;
      background: var(--pl-frame-bg);
      color: var(--pl-ink);
      cursor: pointer;
      font-family: var(--pl-font-mono);
      font-size: 10.5px;
      font-weight: 500;
      transition: border-color 0.15s ease, background-color 0.15s ease;
    }
    .transform-bar button:hover {
      border-color: var(--pl-accent);
    }
    .transform-bar button:focus-visible {
      outline: 2px solid var(--pl-accent);
    }

    @keyframes pl-dot-breathe {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.6; transform: scale(0.86); }
    }

    @media (prefers-reduced-motion: reduce) {
      .semagist-modal,
      .resizer::after,
      .semagist-fab,
      .header-btn {
        transition: none;
      }
      .fab-dot {
        animation: none;
      }
    }
  `;
  shadow.appendChild(style);

  // Sync window chrome theme with Semagist appearance preferences
  const applyHostTheme = (themeValue?: unknown) => {
    const prefersDark = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-color-scheme: dark)').matches;
    const resolved =
      themeValue === 'github' ? 'dark' :
      themeValue === 'dark' || themeValue === 'light'
        ? themeValue
        : (prefersDark ? 'dark' : 'light');
    host.setAttribute('data-theme', resolved);
  };
  applyHostTheme();
  if (typeof chrome !== 'undefined' && chrome.storage?.local) {
    void chrome.storage.local.get(['semagist_ui_theme', 'semagist_appearance_prefs']).then((data) => {
      const prefsTheme = (data.semagist_appearance_prefs as { theme?: string } | undefined)?.theme;
      applyHostTheme(prefsTheme || data.semagist_ui_theme);
    }).catch(() => {});
    chrome.storage.onChanged?.addListener((changes, area) => {
      if (area !== 'local') return;
      if (changes.semagist_appearance_prefs?.newValue?.theme) {
        applyHostTheme(changes.semagist_appearance_prefs.newValue.theme);
      } else if (changes.semagist_ui_theme?.newValue) {
        applyHostTheme(changes.semagist_ui_theme.newValue);
      }
    });
  }

  // 1. Create Floating Action Button (FAB)
  const fab = document.createElement('button');
  fab.className = 'semagist-fab';
  fab.setAttribute('type', 'button');
  fab.setAttribute('title', 'Open Semagist Research Assistant (Alt+S)');
  fab.setAttribute('aria-label', 'Open Semagist Research Assistant');
  fab.innerHTML = `
    <div class="fab-icon-glow">
      <svg width="16" height="16" viewBox="0 0 64 64" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="sg-fab-top" gradientUnits="userSpaceOnUse" x1="53" y1="10" x2="8" y2="44">
            <stop offset="0%" style="stop-color:var(--sg-fab-t0)" />
            <stop offset="55%" style="stop-color:var(--sg-fab-t1)" />
            <stop offset="100%" style="stop-color:var(--sg-fab-t2)" />
          </linearGradient>
          <linearGradient id="sg-fab-bot" gradientUnits="userSpaceOnUse" x1="56" y1="20" x2="12" y2="56">
            <stop offset="0%" style="stop-color:var(--sg-fab-b0)" />
            <stop offset="52%" style="stop-color:var(--sg-fab-b1)" />
            <stop offset="100%" style="stop-color:var(--sg-fab-b2)" />
          </linearGradient>
        </defs>
        <path fill="url(#sg-fab-top)" d="M 37.5 4.1 Q 39.6 2.8 41.3 3.7 L 52.6 10.1 Q 53.4 10.6 52.2 11.2 L 14.4 31.1 Q 13.6 31.6 14.2 32.0 L 25.0 39.0 Q 25.9 39.6 25.2 40.2 L 17.8 45.7 Q 17.1 46.2 16.2 45.6 L 10.2 41.5 C 3.5 33.5 3.0 25.9 12.5 19.4 Z" />
        <path fill="url(#sg-fab-bot)" d="M 26.5 59.9 Q 24.4 61.2 22.7 60.3 L 11.4 53.9 Q 10.6 53.4 11.8 52.8 L 49.6 32.9 Q 50.4 32.4 49.8 32.0 L 39.0 25.0 Q 38.1 24.4 38.8 23.8 L 46.2 18.3 Q 46.9 17.8 47.8 18.4 L 53.8 22.5 C 60.5 30.5 61.0 38.1 51.5 44.6 Z" />
      </svg>
      <span class="fab-dot"></span>
    </div>
    <span class="fab-label">Semagist</span>
    <kbd class="fab-kbd" aria-hidden="true">Alt+S</kbd>
  `;
  shadow.appendChild(fab);

  // 2. Create Floating Modal Window
  const modal = document.createElement('div');
  modal.className = 'semagist-modal';
  modal.innerHTML = `
    <!-- Header with Drag Handle & Window Controls -->
    <div class="modal-header" title="Drag to move · Double-click to expand">
      <div class="header-brand-group">
        <svg class="header-brand-icon" width="17" height="17" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <defs>
            <linearGradient id="sg-hdr-top" gradientUnits="userSpaceOnUse" x1="53" y1="10" x2="8" y2="44">
              <stop offset="0%" style="stop-color:var(--sg-hdr-t0)" />
              <stop offset="55%" style="stop-color:var(--sg-hdr-t1)" />
              <stop offset="100%" style="stop-color:var(--sg-hdr-t2)" />
            </linearGradient>
            <linearGradient id="sg-hdr-bot" gradientUnits="userSpaceOnUse" x1="56" y1="20" x2="12" y2="56">
              <stop offset="0%" style="stop-color:var(--sg-hdr-b0)" />
              <stop offset="52%" style="stop-color:var(--sg-hdr-b1)" />
              <stop offset="100%" style="stop-color:var(--sg-hdr-b2)" />
            </linearGradient>
          </defs>
          <path fill="url(#sg-hdr-top)" d="M 37.5 4.1 Q 39.6 2.8 41.3 3.7 L 52.6 10.1 Q 53.4 10.6 52.2 11.2 L 14.4 31.1 Q 13.6 31.6 14.2 32.0 L 25.0 39.0 Q 25.9 39.6 25.2 40.2 L 17.8 45.7 Q 17.1 46.2 16.2 45.6 L 10.2 41.5 C 3.5 33.5 3.0 25.9 12.5 19.4 Z" />
          <path fill="url(#sg-hdr-bot)" d="M 26.5 59.9 Q 24.4 61.2 22.7 60.3 L 11.4 53.9 Q 10.6 53.4 11.8 52.8 L 49.6 32.9 Q 50.4 32.4 49.8 32.0 L 39.0 25.0 Q 38.1 24.4 38.8 23.8 L 46.2 18.3 Q 46.9 17.8 47.8 18.4 L 53.8 22.5 C 60.5 30.5 61.0 38.1 51.5 44.6 Z" />
        </svg>
        <span class="header-title">Semagist</span>
        <span class="header-badge" title="${activePaperId ? `arXiv ${activePaperId}` : 'arXiv paper'}"><span class="header-badge-dot ${activePaperMode === 'abs' ? 'is-abstract' : ''}" aria-hidden="true"></span><span class="header-badge-text"></span></span>
      </div>
      <div class="header-actions">
        <!-- Minimize -->
        <button type="button" class="header-btn btn-minimize" title="Minimize to floating button (Alt+S)" aria-label="Minimize">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="5" y1="12" x2="19" y2="12"></line></svg>
        </button>
        <!-- Dock Right Side Rail -->
        <button type="button" class="header-btn btn-dock" title="Dock to right side rail" aria-label="Dock to right side rail" aria-pressed="false">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2.5"></rect><line x1="15" y1="3" x2="15" y2="21"></line></svg>
        </button>
        <button type="button" class="header-btn btn-transform" title="Free transform" aria-label="Free transform" aria-pressed="false"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5M7 7h10v10H7z"/></svg></button>
        <!-- Maximize / Expand -->
        <button type="button" class="header-btn btn-maximize" title="Expand / Restore window" aria-label="Expand or Restore" aria-pressed="false">
          <svg class="icon-max" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2.5" ry="2.5"></rect></svg>
        </button>
        <!-- Close -->
        <button type="button" class="header-btn btn-close" title="Close" aria-label="Close">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
        </button>
      </div>
    </div>

    <!-- 8 Resizer Handles for 4 corners and 4 edges -->
    <button type="button" class="resizer nw" aria-label="Resize top left" title="Resize top left; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer ne" aria-label="Resize top right" title="Resize top right; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer sw" aria-label="Resize bottom left" title="Resize bottom left; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer se" aria-label="Resize bottom right" title="Resize bottom right; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer n" aria-label="Resize top" title="Resize top; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer s" aria-label="Resize bottom" title="Resize bottom; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer w" aria-label="Resize left" title="Resize left; arrow keys resize, Shift for larger steps"></button>
    <button type="button" class="resizer e" aria-label="Resize right" title="Resize right; arrow keys resize, Shift for larger steps"></button>

    <div class="transform-bar" hidden><span>Free transform</span><button type="button" data-size="width:-40" aria-label="Decrease width">W−</button><button type="button" data-size="width:40" aria-label="Increase width">W+</button><button type="button" data-size="height:-40" aria-label="Decrease height">H−</button><button type="button" data-size="height:40" aria-label="Increase height">H+</button><button type="button" data-size="reset">Reset</button><button type="button" data-size="done">Done</button></div>
    <!-- Body Container with Iframe and Drag Shield -->
    <div class="modal-body">
      <div class="drag-shield"></div>
      <iframe class="modal-iframe" src="${bundledUrl('sidepanel/index.html')}" allow="clipboard-read; clipboard-write"></iframe>
    </div>
  `;
  shadow.appendChild(modal);

  // Element references
  const header = modal.querySelector('.modal-header') as HTMLElement;
  const headerBadgeTextEl = modal.querySelector('.header-badge-text') as HTMLElement | null;
  if (headerBadgeTextEl) headerBadgeTextEl.textContent = headerBadgeText;
  const btnMinimize = modal.querySelector('.btn-minimize') as HTMLButtonElement;
  const btnDock = modal.querySelector('.btn-dock') as HTMLButtonElement;
  const btnMaximize = modal.querySelector('.btn-maximize') as HTMLButtonElement;
  const btnClose = modal.querySelector('.btn-close') as HTMLButtonElement;
  const dragShield = modal.querySelector('.drag-shield') as HTMLElement;

  // Toggle Visibility
  function openModal() {
    fab.classList.add('hidden');
    modal.classList.add('visible');
  }

  function closeModal() {
    modal.classList.remove('visible');
    fab.classList.remove('hidden');
  }

  fab.addEventListener('click', openModal);
  btnMinimize.addEventListener('click', closeModal);
  window.addEventListener('semagist-reveal-source', closeModal);
  btnClose.addEventListener('click', closeModal);

  // Keyboard shortcut: Alt+S toggles the floating companion on arXiv pages
  window.addEventListener('keydown', (event) => {
    if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key.toLowerCase() !== 's') return;
    const target = event.target as HTMLElement | null;
    if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
      return;
    }
    event.preventDefault();
    if (modal.classList.contains('visible')) closeModal();
    else openModal();
  });

  // Dock Right Side Rail & Maximize / Restore Toggle
  let isMaximized = false;
  let isDockedRight = false;
  let prevRect = { width: '456px', height: '700px', left: '', top: '', right: '24px', bottom: '24px' };
  const capturePrevRect = () => {
    prevRect = {
      width: modal.style.width || '456px',
      height: modal.style.height || '700px',
      left: modal.style.left,
      top: modal.style.top,
      right: modal.style.right || '24px',
      bottom: modal.style.bottom || '24px',
    };
  };
  const positionMaximized = () => Object.assign(modal.style, {
    left: `${Math.max(16, (innerWidth - Math.min(920, innerWidth - 32)) / 2)}px`,
    top: `${Math.max(16, (innerHeight - Math.min(860, innerHeight - 32)) / 2)}px`,
    right: 'auto',
    bottom: 'auto',
  });
  const positionDockedRight = () => Object.assign(modal.style, {
    left: 'auto',
    top: '12px',
    right: '12px',
    bottom: '12px',
  });

  const setDockedRight = (next: boolean) => {
    if (next === isDockedRight) return;
    setTransform(false);
    if (next) {
      if (isMaximized) {
        isMaximized = false;
        modal.classList.remove('maximized');
        btnMaximize.setAttribute('aria-pressed', 'false');
      } else {
        capturePrevRect();
      }
      isDockedRight = true;
      modal.classList.add('docked-right');
      btnDock.setAttribute('aria-pressed', 'true');
      positionDockedRight();
    } else {
      isDockedRight = false;
      modal.classList.remove('docked-right');
      btnDock.setAttribute('aria-pressed', 'false');
      Object.assign(modal.style, prevRect);
    }
  };

  btnDock.addEventListener('click', () => setDockedRight(!isDockedRight));

  const toggleMaximize = () => {
    setTransform(false);
    if (isDockedRight) {
      isDockedRight = false;
      modal.classList.remove('docked-right');
      btnDock.setAttribute('aria-pressed', 'false');
    } else if (!isMaximized) {
      capturePrevRect();
    }
    isMaximized = !isMaximized;
    btnMaximize.setAttribute('aria-pressed', String(isMaximized));
    if (isMaximized) {
      modal.classList.add('maximized');
      positionMaximized();
    } else {
      modal.classList.remove('maximized');
      Object.assign(modal.style, prevRect);
    }
  };

  btnMaximize.addEventListener('click', toggleMaximize);
  header.addEventListener('dblclick', (event) => {
    if (!(event.target as HTMLElement).closest('.header-btn')) toggleMaximize();
  });

  // One geometry path for dragging, eight resize handles, buttons and keyboard.
  const margin = 12;
  const geometryKey = 'semagist_window_geometry';
  type Rect = { left: number; top: number; width: number; height: number };
  const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(value, max));
  const readRect = (): Rect => {
    const r = modal.getBoundingClientRect();
    return { left: r.left, top: r.top, width: r.width, height: r.height };
  };
  function apply(rect: Rect) {
    const width = clamp(rect.width, Math.min(320, innerWidth - margin * 2), innerWidth - margin * 2);
    const height = clamp(rect.height, Math.min(380, innerHeight - margin * 2), innerHeight - margin * 2);
    Object.assign(modal.style, {
      width: width + 'px',
      height: height + 'px',
      left: clamp(rect.left, margin, innerWidth - width - margin) + 'px',
      top: clamp(rect.top, margin, innerHeight - height - margin) + 'px',
      right: 'auto',
      bottom: 'auto',
    });
  }
  const persist = () => {
    if (typeof chrome !== 'undefined' && chrome.storage?.local) {
      void chrome.storage.local.set({ [geometryKey]: readRect() });
    }
  };
  if (typeof chrome !== 'undefined' && chrome.storage?.local) {
    void chrome.storage.local.get(geometryKey).then((saved) => {
      const r = saved[geometryKey];
      if (r && ['left', 'top', 'width', 'height'].every((key) => Number.isFinite(r[key]))) apply(r);
    });
  }
  const transformButton = modal.querySelector<HTMLButtonElement>('.btn-transform')!;
  const transformBar = modal.querySelector<HTMLElement>('.transform-bar')!;
  const setTransform = (active: boolean) => {
    if (active && isMaximized) toggleMaximize();
    if (active && isDockedRight) setDockedRight(false);
    modal.classList.toggle('transform-active', active);
    transformBar.hidden = !active;
    transformButton.setAttribute('aria-pressed', String(active));
  };
  transformButton.addEventListener('click', () => setTransform(!modal.classList.contains('transform-active')));
  transformBar.addEventListener('click', (event) => {
    const size = (event.target as HTMLElement).closest<HTMLElement>('[data-size]')?.dataset.size;
    if (!size) return;
    if (size === 'done') {
      setTransform(false);
      transformButton.focus();
      return;
    }
    if (size === 'reset') {
      apply({ left: innerWidth - 484, top: Math.max(margin, innerHeight - 724), width: 460, height: 700 });
    } else {
      const [axis, delta] = size.split(':');
      const r = readRect();
      apply({ ...r, [axis]: r[axis as 'width' | 'height'] + Number(delta) });
    }
    persist();
  });
  let operation: { rect: Rect; x: number; y: number; direction: string; target: HTMLElement } | null = null;
  function resized(rect: Rect, direction: string, dx: number, dy: number): Rect {
    let { left, top, width, height } = rect;
    const minW = Math.min(320, innerWidth - margin * 2);
    const minH = Math.min(380, innerHeight - margin * 2);
    if (direction.includes('e')) width = clamp(rect.width + dx, minW, innerWidth - left - margin);
    if (direction.includes('w')) {
      left = clamp(rect.left + dx, margin, rect.left + rect.width - minW);
      width = rect.left + rect.width - left;
    }
    if (direction.includes('s')) height = clamp(rect.height + dy, minH, innerHeight - top - margin);
    if (direction.includes('n')) {
      top = clamp(rect.top + dy, margin, rect.top + rect.height - minH);
      height = rect.top + rect.height - top;
    }
    return { left, top, width, height };
  }
  const begin = (event: PointerEvent, direction: string, target: HTMLElement) => {
    if (event.button !== 0 || isMaximized) return;
    if (isDockedRight) setDockedRight(false);
    operation = { rect: readRect(), x: event.clientX, y: event.clientY, direction, target };
    target.setPointerCapture?.(event.pointerId);
    dragShield.classList.add('active');
    event.preventDefault();
    event.stopPropagation();
  };
  header.addEventListener('pointerdown', (event) => {
    if (!(event.target as HTMLElement).closest('.header-btn')) begin(event, 'move', header);
  });
  modal.querySelectorAll<HTMLButtonElement>('.resizer').forEach((handle) => {
    const direction = Array.from(handle.classList).find((c) => /^(nw|ne|sw|se|n|s|w|e)$/.test(c))!;
    handle.addEventListener('pointerdown', (event) => begin(event, direction, handle));
    handle.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key) || isMaximized) return;
      const step = event.shiftKey ? 40 : 10;
      apply(
        resized(
          readRect(),
          direction,
          event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0,
          event.key === 'ArrowUp' ? -step : event.key === 'ArrowDown' ? step : 0
        )
      );
      persist();
      event.preventDefault();
    });
  });
  window.addEventListener('pointermove', (event) => {
    if (!operation) return;
    const { rect, direction, x, y } = operation;
    const dx = event.clientX - x;
    const dy = event.clientY - y;
    apply(direction === 'move' ? { ...rect, left: rect.left + dx, top: rect.top + dy } : resized(rect, direction, dx, dy));
  });
  const finish = () => {
    if (operation) {
      operation = null;
      dragShield.classList.remove('active');
      persist();
    }
  };
  window.addEventListener('pointerup', finish);
  window.addEventListener('pointercancel', finish);
  window.addEventListener('blur', finish);
  window.addEventListener('resize', () => {
    if (modal.classList.contains('visible')) {
      if (isMaximized) positionMaximized();
      else if (isDockedRight) positionDockedRight();
      else apply(readRect());
    }
  });
  modal.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && modal.classList.contains('transform-active')) {
      setTransform(false);
      transformButton.focus();
    }
  });
}
