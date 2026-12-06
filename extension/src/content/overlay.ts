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

  // Styles for FAB, floating modal, header, resizers, and iframe
  const style = document.createElement('style');
  style.textContent = `
    :host {
      all: initial;
      --pl-font-sans: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      --pl-font-display: var(--pl-font-sans);
      --pl-font-mono: var(--pl-font-sans);
      --pl-ease-spring: cubic-bezier(0.22, 1, 0.36, 1);

      /* Soft White (Monochrome Black & White) defaults */
      --pl-frame-bg: rgba(255, 255, 255, 0.96);
      --pl-header-bg: rgba(255, 255, 255, 0.94);
      --pl-frame-border: rgba(17, 17, 19, 0.10);
      --pl-frame-specular: rgba(255, 255, 255, 0.96);
      --pl-frame-shadow: 0 24px 60px -16px rgba(0, 0, 0, 0.14), 0 6px 18px -6px rgba(0, 0, 0, 0.06), inset 0 1px 0 var(--pl-frame-specular);
      --pl-divider: rgba(17, 17, 19, 0.08);
      --pl-ink: #111113;
      --pl-ink-muted: #5c5c63;
      --pl-badge-bg: #f7f7f8;
      --pl-badge-border: rgba(17, 17, 19, 0.09);
      --pl-badge-text: #111113;
      --pl-ctrl-hover: rgba(17, 17, 19, 0.06);
      --pl-accent: #111113;
      --pl-resizer: rgba(17, 17, 19, 0.28);
      --pl-resizer-active: #111113;
      --pl-transform-bg: #f7f7f8;
      --pl-transform-border: rgba(17, 17, 19, 0.10);

      /* Soft FAB tokens (Monochrome Black & White pill) */
      --pl-fab-bg: #111113;
      --pl-fab-hover-bg: #1f1f23;
      --pl-fab-text: #ffffff;
      --pl-fab-border: rgba(255, 255, 255, 0.12);
      --pl-fab-hover-ring: rgba(255, 255, 255, 0.22);
      --pl-fab-shadow: 0 12px 28px -8px rgba(0, 0, 0, 0.28), 0 2px 8px -2px rgba(0, 0, 0, 0.14);
      --pl-fab-dot: #ffffff;
      --pl-fab-dot-ring: #111113;

      font-family: var(--pl-font-sans);
    }

    :host([data-theme='dark']) {
      --pl-frame-bg: rgba(11, 11, 13, 0.96);
      --pl-header-bg: rgba(15, 15, 18, 0.94);
      --pl-frame-border: rgba(255, 255, 255, 0.11);
      --pl-frame-specular: rgba(255, 255, 255, 0.05);
      --pl-frame-shadow: 0 28px 68px -12px rgba(0, 0, 0, 0.72), 0 8px 24px -6px rgba(0, 0, 0, 0.48), inset 0 1px 0 var(--pl-frame-specular);
      --pl-divider: rgba(255, 255, 255, 0.08);
      --pl-ink: #f5f5f7;
      --pl-ink-muted: #a1a1aa;
      --pl-badge-bg: #16161a;
      --pl-badge-border: rgba(255, 255, 255, 0.10);
      --pl-badge-text: #f5f5f7;
      --pl-ctrl-hover: rgba(255, 255, 255, 0.08);
      --pl-accent: #f5f5f7;
      --pl-resizer: rgba(255, 255, 255, 0.28);
      --pl-resizer-active: #f5f5f7;
      --pl-transform-bg: #141417;
      --pl-transform-border: rgba(255, 255, 255, 0.10);

      --pl-fab-bg: #f5f5f7;
      --pl-fab-hover-bg: #ffffff;
      --pl-fab-text: #0b0b0d;
      --pl-fab-border: rgba(11, 11, 13, 0.12);
      --pl-fab-hover-ring: rgba(11, 11, 13, 0.18);
      --pl-fab-shadow: 0 14px 32px -8px rgba(0, 0, 0, 0.56), 0 2px 8px -2px rgba(0, 0, 0, 0.36);
      --pl-fab-dot: #0b0b0d;
      --pl-fab-dot-ring: #f5f5f7;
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

    /* Floating Modal Window */
    .semagist-modal {
      position: fixed;
      right: 24px;
      bottom: 24px;
      width: 456px;
      height: 700px;
      max-width: calc(100vw - 32px);
      max-height: calc(100vh - 32px);
      min-width: min(320px, calc(100vw - 24px));
      min-height: min(380px, calc(100vh - 24px));
      z-index: 2147483646;
      background: var(--pl-frame-bg);
      border: 1px solid var(--pl-frame-border);
      border-radius: 20px;
      box-shadow: var(--pl-frame-shadow);
      backdrop-filter: blur(20px);
      -webkit-backdrop-filter: blur(20px);
      display: flex;
      flex-direction: column;
      overflow: hidden;
      opacity: 0;
      transform: scale(0.97) translateY(8px);
      pointer-events: none;
      transition: opacity 0.22s var(--pl-ease-spring), transform 0.22s var(--pl-ease-spring), border-color 0.2s ease;
    }

    .semagist-modal.visible {
      opacity: 1;
      transform: scale(1) translateY(0);
      pointer-events: auto;
    }

    .semagist-modal.maximized {
      width: min(920px, calc(100vw - 32px)) !important;
      height: min(860px, calc(100vh - 32px)) !important;
      border-radius: 22px;
    }

    /* Slim Unified Window Chrome */
    .modal-header {
      height: 38px;
      min-height: 38px;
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
      font-size: 13px;
      font-weight: 600;
      color: var(--pl-ink);
      letter-spacing: -0.015em;
      white-space: nowrap;
    }

    .header-badge {
      font-family: var(--pl-font-sans);
      font-size: 10.5px;
      font-weight: 500;
      background: var(--pl-badge-bg);
      color: var(--pl-ink-muted);
      border: 1px solid var(--pl-badge-border);
      padding: 1px 7px;
      border-radius: 9999px;
      white-space: nowrap;
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 2px;
    }

    .header-btn {
      width: 26px;
      height: 26px;
      display: flex;
      align-items: center;
      justify-content: center;
      background: transparent;
      border: 1px solid transparent;
      border-radius: 9999px;
      color: var(--pl-ink-muted);
      cursor: pointer;
      transition: background-color 0.15s ease, color 0.15s ease, transform 0.12s ease;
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

    .header-btn.btn-transform[aria-pressed='true'] {
      background: var(--pl-ctrl-hover);
      color: var(--pl-ink);
      border-color: var(--pl-frame-border);
    }

    .header-btn.btn-close:hover {
      background: var(--pl-ctrl-hover);
      color: var(--pl-ink);
    }

    /* Iframe Container */
    .modal-body {
      flex: 1;
      position: relative;
      width: 100%;
      height: calc(100% - 38px);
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
  fab.setAttribute('title', 'Open Semagist (Click to expand)');
  fab.setAttribute('aria-label', 'Open Semagist Research Assistant');
  fab.innerHTML = `
    <div class="fab-icon-glow">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M18 9V7l-5-5H5a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-1M13 2v4a1 1 0 0 0 1 1h4M7 8h4M7 19h5" />
        <path fill="currentColor" stroke="none" fill-rule="evenodd" d="M7 11h13l3 3-3 3H7a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1Zm1.3 2.2a.8.8 0 0 0 0 1.6h6.4a.8.8 0 0 0 0-1.6H8.3Zm8.92-1.26a.75.75 0 0 0 0 1.06l1 1-1 1a.75.75 0 0 0 1.06 1.06l1.53-1.53a.75.75 0 0 0 0-1.06l-1.53-1.53a.75.75 0 0 0-1.06 0Z" />
      </svg>
      <span class="fab-dot"></span>
    </div>
    <span class="fab-label">Semagist</span>
  `;
  shadow.appendChild(fab);

  // 2. Create Floating Modal Window
  const modal = document.createElement('div');
  modal.className = 'semagist-modal';
  modal.innerHTML = `
    <!-- Header with Drag Handle & Window Controls -->
    <div class="modal-header">
      <div class="header-brand-group">
        <svg class="header-brand-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M18 9V7l-5-5H5a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-1M13 2v4a1 1 0 0 0 1 1h4M7 8h4M7 19h5" />
          <path fill="currentColor" stroke="none" fill-rule="evenodd" d="M7 11h13l3 3-3 3H7a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1Zm1.3 2.2a.8.8 0 0 0 0 1.6h6.4a.8.8 0 0 0 0-1.6H8.3Zm8.92-1.26a.75.75 0 0 0 0 1.06l1 1-1 1a.75.75 0 0 0 1.06 1.06l1.53-1.53a.75.75 0 0 0 0-1.06l-1.53-1.53a.75.75 0 0 0-1.06 0Z" />
        </svg>
        <span class="header-title">Semagist</span>
        <span class="header-badge">arXiv</span>
      </div>
      <div class="header-actions">
        <!-- Minimize -->
        <button type="button" class="header-btn btn-minimize" title="Minimize to floating button (_)" aria-label="Minimize">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="5" y1="12" x2="19" y2="12"></line></svg>
        </button>
        <button type="button" class="header-btn btn-transform" title="Free transform" aria-label="Free transform" aria-pressed="false"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5M7 7h10v10H7z"/></svg></button>
        <!-- Maximize / Expand -->
        <button type="button" class="header-btn btn-maximize" title="Expand / Restore window (▢)" aria-label="Expand or Restore">
          <svg class="icon-max" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2.5" ry="2.5"></rect></svg>
        </button>
        <!-- Close -->
        <button type="button" class="header-btn btn-close" title="Close (✕)" aria-label="Close">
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
  const btnMinimize = modal.querySelector('.btn-minimize') as HTMLButtonElement;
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

  // Maximize / Restore Toggle
  let isMaximized = false;
  let prevRect = { width: '460px', height: '700px', left: '', top: '', right: '24px', bottom: '24px' };
  const positionMaximized = () => Object.assign(modal.style, {
    left: `${Math.max(16, (innerWidth - Math.min(920, innerWidth - 32)) / 2)}px`,
    top: `${Math.max(16, (innerHeight - Math.min(860, innerHeight - 32)) / 2)}px`,
    right: 'auto',
    bottom: 'auto',
  });

  btnMaximize.addEventListener('click', () => {
    setTransform(false);
    isMaximized = !isMaximized;
    if (isMaximized) {
      prevRect = {
        width: modal.style.width || '460px',
        height: modal.style.height || '700px',
        left: modal.style.left,
        top: modal.style.top,
        right: modal.style.right || '24px',
        bottom: modal.style.bottom || '24px',
      };
      modal.classList.add('maximized');
      positionMaximized();
    } else {
      modal.classList.remove('maximized');
      Object.assign(modal.style, prevRect);
    }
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
    if (active && isMaximized) btnMaximize.click();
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
