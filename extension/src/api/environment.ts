/** Public website/API origin is fixed per build. Never derive it from an arXiv page. */
export const backendOrigin = (process.env.BACKEND_URL || 'http://localhost:8000').replace(/\/+$/, '');

/** Support both the source-root and the distributable manifest layouts. */
export function bundledUrl(resource: string): string {
  const background = chrome.runtime.getManifest?.().background;
  const worker = background && 'service_worker' in background ? background.service_worker : '';
  return chrome.runtime.getURL((worker.startsWith('dist/') ? 'dist/' : '') + resource);
}

export function privacyUrl(): string {
  return typeof chrome !== 'undefined' && chrome.runtime
    ? bundledUrl('privacy.html')
    : backendOrigin + '/extension-privacy.html';
}
