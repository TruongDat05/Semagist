import type { CatalogProgress } from './api.ts';
import type { PapersResponse } from './types';

interface Subscriber {
  resolve: (page: PapersResponse) => void;
  reject: (error: unknown) => void;
  progress?: (event: CatalogProgress) => void;
  detach: () => void;
}
interface PendingSearch {
  controller: AbortController;
  subscribers: Set<Subscriber>;
}

export function catalogMemoryBudget(deviceMemory?: number): { maxBytes: number; maxEntries: number } {
  // This browser hint is approximate and optional. Unsupported devices get
  // the conservative budget, never a reservation based on total physical RAM.
  return deviceMemory && deviceMemory >= 4
    ? { maxBytes: 8 * 1024 * 1024, maxEntries: 32 }
    : { maxBytes: 2 * 1024 * 1024, maxEntries: 8 };
}

/** Completed public catalogue pages only. No persistence or background fetches. */
export class CatalogMemory {
  private pages = new Map<string, { payload: string; expires: number; bytes: number }>();
  private pending = new Map<string, PendingSearch>();
  private bytes = 0;
  private scope: string | null = null;
  readonly maxBytes: number;
  readonly maxEntries: number;
  private now: () => number;

  constructor(budget = catalogMemoryBudget(), now = () => performance.now()) {
    this.maxBytes = budget.maxBytes;
    this.maxEntries = budget.maxEntries;
    this.now = now;
  }

  setScope(scope: string | null): void {
    if (scope !== this.scope) { this.clear(); this.scope = scope; }
  }

  clear(): void {
    this.pages.clear(); this.bytes = 0;
    const pending = [...this.pending.values()];
    this.pending.clear();
    for (const task of pending) {
      task.controller.abort();
      for (const subscriber of task.subscribers) {
        subscriber.detach(); subscriber.reject(new DOMException('Aborted', 'AbortError'));
      }
      task.subscribers.clear();
    }
  }

  private remove(key: string): void {
    const previous = this.pages.get(key);
    if (previous) { this.bytes -= previous.bytes; this.pages.delete(key); }
  }

  private save(key: string, page: PapersResponse): void {
    // Failures and partial/deteriorated source results must be retryable.
    if (page.cache_status === 'stale' || page.warnings?.length) return;
    const payload = JSON.stringify(page);
    const bytes = 2 * (payload.length + key.length);
    if (bytes > this.maxBytes) return;
    for (const [old, value] of this.pages) if (value.expires <= this.now()) this.remove(old);
    this.remove(key);
    while (this.pages.size && (this.pages.size >= this.maxEntries || this.bytes + bytes > this.maxBytes)) {
      this.remove(this.pages.keys().next().value!);
    }
    // Less than the minimum configurable server page TTL. Source timestamps
    // remain unchanged; browser reuse never extends the server's cache entry.
    this.pages.set(key, { payload, bytes, expires: this.now() + 30_000 });
    this.bytes += bytes;
  }

  request(key: string,
    load: (signal: AbortSignal, progress: (event: CatalogProgress) => void) => Promise<PapersResponse>,
    signal?: AbortSignal, progress?: (event: CatalogProgress) => void, refresh = false,
  ): Promise<PapersResponse> {
    if (signal?.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'));
    const cached = this.pages.get(key);
    if (!refresh && cached && cached.expires > this.now()) {
      this.pages.delete(key); this.pages.set(key, cached);
      const page = JSON.parse(cached.payload) as PapersResponse;
      page.cache_status = 'cached';
      progress?.({ type: 'snapshot', papers: JSON.parse(JSON.stringify(page.papers)),
        cache_status: page.cache_status, fetched_at: page.fetched_at });
      return Promise.resolve(page);
    }
    this.remove(key);
    let task = this.pending.get(key);
    const created = !task;
    if (!task) {
      task = { controller: new AbortController(), subscribers: new Set() };
      this.pending.set(key, task);
    }
    const current = task;
    const result = new Promise<PapersResponse>((resolve, reject) => {
      const abort = () => {
        current.subscribers.delete(subscriber); subscriber.detach();
        reject(new DOMException('Aborted', 'AbortError'));
        if (!current.subscribers.size) {
          if (this.pending.get(key) === current) this.pending.delete(key);
          current.controller.abort();
        }
      };
      const subscriber: Subscriber = { resolve, reject, progress,
        detach: () => signal?.removeEventListener('abort', abort) };
      current.subscribers.add(subscriber);
      signal?.addEventListener('abort', abort, { once: true });
    });
    if (created) {
      void Promise.resolve().then(() => {
        current.controller.signal.throwIfAborted();
        return load(current.controller.signal, event => {
          for (const subscriber of current.subscribers) {
            // Each UI consumer owns its copy; a faulty callback cannot break
            // the shared network stream for other consumers.
            try { subscriber.progress?.(JSON.parse(JSON.stringify(event))); }
            catch (error) { subscriber.detach(); current.subscribers.delete(subscriber); subscriber.reject(error); }
          }
          if (!current.subscribers.size) {
            if (this.pending.get(key) === current) this.pending.delete(key);
            current.controller.abort();
          }
        });
      }).then(page => {
        if (this.pending.get(key) !== current || current.controller.signal.aborted) return;
        this.pending.delete(key);
        this.save(key, page);
        for (const subscriber of current.subscribers) {
          subscriber.detach(); subscriber.resolve(JSON.parse(JSON.stringify(page)));
        }
      }).catch(error => {
        if (this.pending.get(key) === current) this.pending.delete(key);
        for (const subscriber of current.subscribers) { subscriber.detach(); subscriber.reject(error); }
      }).finally(() => {
        current.subscribers.clear();
        if (this.pending.get(key) === current) this.pending.delete(key);
      });
    }
    return result;
  }
}

const hint = typeof navigator === 'undefined' ? undefined : (navigator as Navigator & { deviceMemory?: number }).deviceMemory;
export const catalogMemory = new CatalogMemory(catalogMemoryBudget(hint));
export const clearCatalogMemory = () => catalogMemory.clear();

if (typeof window !== 'undefined' && window.addEventListener) {
  window.addEventListener('semagist-session-expired', clearCatalogMemory);
  window.addEventListener('pagehide', clearCatalogMemory);
  window.addEventListener('storage', event => {
    if (event.key === null || event.key === 'semagist_account_session_v1') clearCatalogMemory();
  });
}
