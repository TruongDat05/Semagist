import type { CatalogQueryState, FieldsResponse, Paper, PapersResponse } from './types';
import { apiUrl } from './environment.ts';
import { getAccountToken, notifySessionExpired } from './account-api.ts';
import { catalogMemory } from './catalog-memory.ts';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError';
}

async function readErrorDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown; message?: unknown };
    if (typeof body?.detail === 'string' && body.detail.trim()) {
      return body.detail.trim();
    }
    if (body?.detail && typeof body.detail === 'object' && !Array.isArray(body.detail)) {
      const obj = body.detail as { message?: unknown };
      if (typeof obj.message === 'string' && obj.message.trim()) return obj.message.trim();
    }
    if (typeof body?.message === 'string' && body.message.trim()) {
      return body.message.trim();
    }
  } catch {
    // Non-JSON error body; fall back to HTTP status text.
  }
  return res.statusText ? `Request failed (${res.status} ${res.statusText})` : `Request failed (${res.status})`;
}

async function requestJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const token = await getAccountToken();
  const res = await fetch(apiUrl(url), {
    method: 'GET',
    headers: { Accept: 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    signal,
  });
  if (!res.ok) {
    if (res.status === 401) notifySessionExpired(token);
    const detail = await readErrorDetail(res);
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export function fetchFields(signal?: AbortSignal): Promise<FieldsResponse> {
  return requestJson<FieldsResponse>('/api/v1/catalog/fields', signal);
}

export interface FetchPapersOptions extends CatalogQueryState {
  cursor?: string | null;
  pageSize?: number;
  refresh?: boolean;
}

export interface CatalogProgress {
  type: 'progress' | 'paper' | 'snapshot' | 'heartbeat';
  message?: string;
  phase?: string;
  checked?: number;
  total?: number;
  paper?: Paper;
  papers?: Paper[];
  cache_status?: PapersResponse['cache_status'];
  fetched_at?: string;
}

export async function fetchPapers(opts: FetchPapersOptions, signal?: AbortSignal,
  onProgress?: (event: CatalogProgress) => void): Promise<PapersResponse> {
  signal?.throwIfAborted();
  const token = await getAccountToken();
  signal?.throwIfAborted();
  catalogMemory.setScope(token);
  const key = JSON.stringify([opts.q.trim(), [...new Set(opts.fields)].sort(), opts.sort,
    opts.dateFrom, opts.dateTo, opts.cursor ?? null, opts.pageSize ?? 12, new Date().toISOString().slice(0, 10)]);
  return catalogMemory.request(key, (sharedSignal, publish) => fetchPapersNetwork(opts, sharedSignal, publish),
    signal, onProgress, opts.refresh);
}

async function fetchPapersNetwork(opts: FetchPapersOptions, signal?: AbortSignal,
  onProgress?: (event: CatalogProgress) => void): Promise<PapersResponse> {
  const params = new URLSearchParams();
  const q = opts.q.trim();
  if (q) params.set('q', q);
  if (opts.fields.length > 0) params.set('fields', opts.fields.join(','));
  params.set('sort', opts.sort);
  if (opts.dateFrom) params.set('date_from', opts.dateFrom);
  if (opts.dateTo) params.set('date_to', opts.dateTo);
  if (opts.cursor) params.set('cursor', opts.cursor);
  params.set('page_size', String(opts.pageSize ?? 12));

  if (!onProgress) return requestJson<PapersResponse>(`/api/v1/catalog/papers?${params.toString()}`, signal);
  params.set('stream', 'true');
  const token = await getAccountToken();
  const response = await fetch(apiUrl(`/api/v1/catalog/papers?${params}`), {
    headers: { Accept: 'application/x-ndjson', ...(token ? { Authorization: `Bearer ${token}` } : {}) }, signal,
  });
  if (!response.ok) {
    if (response.status === 401) notifySessionExpired(token);
    throw new ApiError(response.status, await readErrorDetail(response));
  }
  // Older servers retain the ordinary JSON contract.
  if (!response.headers.get('content-type')?.includes('application/x-ndjson')) return response.json();
  if (!response.body) throw new ApiError(502, 'The catalogue stream was empty. Please retry.');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      signal?.throwIfAborted();
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      if (buffer.length > 4 * 1024 * 1024) throw new ApiError(502, 'The catalogue stream exceeded its limit.');
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';
      if (done && buffer.trim()) { lines.push(buffer); buffer = ''; }
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line) as CatalogProgress | { type: 'result'; page: PapersResponse } | { type: 'error'; status: number; detail: string };
        if (event.type === 'error') throw new ApiError(event.status ?? 503, event.detail ?? 'Source verification failed. Please retry.');
        if (event.type === 'result' && event.page) return event.page;
        if (event.type === 'progress' || event.type === 'paper' || event.type === 'snapshot') onProgress(event);
      }
      if (done) throw new ApiError(502, 'Source verification ended early. Please retry.');
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export function fetchPaperById(id: string, signal?: AbortSignal): Promise<Paper> {
  return requestJson<Paper>(`/api/v1/catalog/papers/${encodeURIComponent(id)}`, signal);
}

/** Scan a bounded number of empty HTML batches, retaining every source warning. */
export async function fetchHtmlPage(
  opts: FetchPapersOptions,
  signal: AbortSignal,
  onScan: (scanned: number) => void,
  onProgress?: (event: CatalogProgress) => void,
): Promise<PapersResponse> {
  let cursor = opts.cursor;
  let scanned = 0;
  const warnings = new Set<string>();
  let status: PapersResponse['cache_status'] = 'cached';
  let fetchedAt = '';
  for (let hop = 0; ; hop += 1) {
    signal.throwIfAborted();
    if (hop > 0) onScan(scanned);
    signal.throwIfAborted();
    const page = await fetchPapers({ ...opts, cursor }, signal, onProgress);
    signal.throwIfAborted();
    scanned += page.scanned;
    (page.warnings ?? []).forEach(warning => warnings.add(warning));
    if (page.cache_status === 'stale' || status === 'stale') status = 'stale';
    else if (page.cache_status === 'live') status = 'live';
    if (!fetchedAt || page.fetched_at < fetchedAt) fetchedAt = page.fetched_at;
    if (page.papers.length || !page.has_more || !page.next_cursor || hop === 2) {
      return { ...page, scanned, warnings: [...warnings], cache_status: status, fetched_at: fetchedAt };
    }
    cursor = page.next_cursor;
  }
}
