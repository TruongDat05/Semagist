import { fetchWalletSummary, type WalletSummary } from './credits-api.ts';

export const USAGE_REFRESH_TIMEOUT_MS = 15_000;

export class UsageRefreshTimeout extends Error {
  constructor() {
    super('Usage refresh timed out');
    this.name = 'UsageRefreshTimeout';
  }
}

/** Bound only dashboard reads, including session lookup and response-body reads. */
export async function fetchUsageWallet(signal?: AbortSignal): Promise<WalletSummary> {
  signal?.throwIfAborted();
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onAbort: (() => void) | undefined;
  const deadline = new Promise<never>((_, reject) => {
    onAbort = () => {
      controller.abort(signal?.reason);
      reject(signal?.reason ?? new DOMException('Usage refresh cancelled', 'AbortError'));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
    timer = setTimeout(() => {
      // Settle even if a browser/storage implementation ignores cancellation.
      reject(new UsageRefreshTimeout());
      controller.abort();
    }, USAGE_REFRESH_TIMEOUT_MS);
  });
  try {
    return await Promise.race([fetchWalletSummary(controller.signal), deadline]);
  } finally {
    clearTimeout(timer);
    if (onAbort) signal?.removeEventListener('abort', onAbort);
  }
}
