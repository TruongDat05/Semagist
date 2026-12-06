import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';

globalThis.location = { protocol: 'http:' };
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
const { fetchPapers } = await import('../src/api.ts');
const { CatalogMemory, catalogMemoryBudget, clearCatalogMemory } = await import('../src/catalog-memory.ts');
const { persistAccountSession, clearAccountSession } = await import('../src/account-api.ts');
afterEach(async () => { clearCatalogMemory(); await clearAccountSession(); mock.restoreAll(); });

const options = { q: 'browser memory regression', fields: [], sort: 'relevance', dateFrom: '', dateTo: '' };
const page = { papers: [{ id: '1706.03762v7', title: 'Attention Is All You Need' }],
  scanned: 6, has_more: true, next_cursor: 'next', source: 'arxiv.org',
  fetched_at: '2026-12-04T00:00:00Z', cache_status: 'live', warnings: [], total_candidates: 24 };

test('repeating an unchanged search uses browser RAM without another server request', async () => {
  let calls = 0;
  mock.method(globalThis, 'fetch', async () => { calls++; return Response.json(page); });
  const first = await fetchPapers(options);
  const second = await fetchPapers(options);
  assert.equal(calls, 1);
  assert.equal(second.cache_status, 'cached');
  assert.equal(second.fetched_at, first.fetched_at);
  assert.equal(second.next_cursor, first.next_cursor);
  assert.deepEqual(second.papers, first.papers);
});

test('all server query filters and continuation participate in the browser cache key', async () => {
  let calls = 0;
  mock.method(globalThis, 'fetch', async () => { calls++; return Response.json(page); });
  await fetchPapers(options);
  for (const change of [{ q: 'another query' }, { fields: ['cs.AI'] }, { sort: 'newest' },
    { dateFrom: '2025-01-01' }, { dateTo: '2025-12-31' }, { cursor: 'next' }, { pageSize: 6 }]) {
    await fetchPapers({ ...options, ...change });
  }
  assert.equal(calls, 8);
  await fetchPapers({ ...options, fields: ['cs.AI', 'cs.LG'] });
  await fetchPapers({ ...options, fields: ['cs.LG', 'cs.AI', 'cs.AI'] });
  assert.equal(calls, 9);
});

test('explicit refresh bypasses RAM while preserving progressive cached snapshots', async () => {
  let calls = 0;
  mock.method(globalThis, 'fetch', async () => { calls++; return Response.json(page); });
  await fetchPapers(options);
  const progress = [];
  await fetchPapers(options, undefined, event => progress.push(event));
  assert.equal(calls, 1);
  assert.equal(progress[0].type, 'snapshot');
  assert.equal(progress[0].fetched_at, page.fetched_at);
  await fetchPapers({ ...options, refresh: true });
  assert.equal(calls, 2);
});

test('simultaneous consumers share one fetch and abort independently', async () => {
  let calls = 0, upstreamSignal, complete;
  mock.method(globalThis, 'fetch', async (_url, init) => {
    calls++; upstreamSignal = init.signal;
    return await new Promise(resolve => { complete = () => resolve(Response.json(page)); });
  });
  const first = new AbortController(), second = new AbortController();
  const one = fetchPapers(options, first.signal);
  const two = fetchPapers(options, second.signal);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls, 1);
  first.abort();
  await assert.rejects(one, { name: 'AbortError' });
  assert.equal(upstreamSignal.aborted, false);
  complete();
  assert.deepEqual((await two).papers, page.papers);
});

test('leaving the last consumer cancels upstream and cannot poison a new identical request', async () => {
  let calls = 0, upstreamSignal;
  mock.method(globalThis, 'fetch', async (_url, init) => {
    calls++;
    if (calls > 1) return Response.json(page);
    upstreamSignal = init.signal;
    return new Promise((_resolve, reject) => init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true }));
  });
  const controller = new AbortController();
  const first = fetchPapers(options, controller.signal);
  await new Promise(resolve => setImmediate(resolve));
  controller.abort();
  await assert.rejects(first, { name: 'AbortError' });
  assert.equal(upstreamSignal.aborted, true);
  assert.deepEqual((await fetchPapers(options)).papers, page.papers);
  assert.equal(calls, 2);
});

test('stale, warning-bearing, and failed responses stay retryable', async () => {
  for (const variant of [{ ...page, cache_status: 'stale' }, { ...page, warnings: ['Partial source scope'] }, null]) {
    clearCatalogMemory(); let calls = 0;
    mock.method(globalThis, 'fetch', async () => {
      calls++;
      return variant ? Response.json(variant) : Response.json({ detail: 'Unavailable' }, { status: 503 });
    });
    for (let i = 0; i < 2; i++) {
      if (variant) await fetchPapers(options);
      else await assert.rejects(fetchPapers(options), /Unavailable/);
    }
    assert.equal(calls, 2);
    mock.restoreAll();
  }
});

test('cached and coalesced consumers cannot mutate each other or the stored source page', async () => {
  mock.method(globalThis, 'fetch', async () => Response.json(page));
  const [first, second] = await Promise.all([fetchPapers(options), fetchPapers(options)]);
  first.papers[0].title = 'Mutated'; first.warnings.push('Mutated');
  assert.equal(second.papers[0].title, page.papers[0].title);
  const cached = await fetchPapers(options);
  cached.papers.length = 0;
  assert.deepEqual((await fetchPapers(options)).papers, page.papers);
});

test('account switch and logout discard pages rather than reusing another session', async () => {
  let calls = 0;
  mock.method(globalThis, 'fetch', async () => { calls++; return Response.json(page); });
  const user = { id: 'first', email: 'first@semagist.test', full_name: 'First' };
  await persistAccountSession({ token: 'first-fixture-token', user });
  await fetchPapers(options); await fetchPapers(options);
  assert.equal(calls, 1);
  await persistAccountSession({ token: 'second-fixture-token', user: { ...user, id: 'second' } });
  await fetchPapers(options);
  assert.equal(calls, 2);
  await clearAccountSession();
  await fetchPapers(options);
  assert.equal(calls, 3);
});

test('expiry, LRU eviction, oversized pages and optional device hints bound memory use', async () => {
  let now = 0, calls = 0;
  const store = new CatalogMemory({ maxBytes: 4096, maxEntries: 2 }, () => now);
  const load = async () => { calls++; return page; };
  await store.request('a', load); await store.request('b', load); await store.request('a', load);
  await store.request('c', load); await store.request('b', load);
  assert.equal(calls, 4);
  now = 30_001;
  await store.request('b', load);
  assert.equal(calls, 5);
  const huge = async () => { calls++; return { ...page, papers: [{ ...page.papers[0], abstract: 'x'.repeat(5000) }] }; };
  await store.request('huge', huge); await store.request('huge', huge);
  assert.equal(calls, 7);
  assert.deepEqual(catalogMemoryBudget(undefined), { maxBytes: 2 * 1024 * 1024, maxEntries: 8 });
  assert.deepEqual(catalogMemoryBudget(1), catalogMemoryBudget(undefined));
  assert.deepEqual(catalogMemoryBudget(8), { maxBytes: 8 * 1024 * 1024, maxEntries: 32 });
});

test('clearing a pending session rejects waiters and prevents a late response refilling RAM', async () => {
  const store = new CatalogMemory(); let complete, calls = 0;
  const load = async () => { calls++; return new Promise(resolve => { complete = resolve; }); };
  const pending = store.request('query', load);
  await new Promise(resolve => setImmediate(resolve));
  store.clear();
  await assert.rejects(pending, { name: 'AbortError' });
  complete(page);
  await new Promise(resolve => setImmediate(resolve));
  await store.request('query', async () => { calls++; return page; });
  assert.equal(calls, 2);
});
