import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';

globalThis.location = { protocol: 'http:' };
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
const { fetchHtmlPage } = await import('../src/api.ts');
const { clearCatalogMemory } = await import('../src/catalog-memory.ts');
afterEach(() => { clearCatalogMemory(); mock.restoreAll(); });

const options = { q: '', fields: [], sort: 'newest', dateFrom: '', dateTo: '' };
const page = { papers: [], scanned: 12, has_more: true, next_cursor: 'next', source: 'arxiv.org',
  fetched_at: '2026-11-29T00:00:00Z', cache_status: 'live', warnings: [], total_candidates: 100 };

test('HTML scanning retains stale provenance and warnings across empty batches', async () => {
  const calls = [], progress = [];
  mock.method(globalThis, 'fetch', async url => {
    calls.push(url);
    return Response.json(calls.length === 1
      ? { ...page, cache_status: 'stale', fetched_at: '2026-11-28T00:00:00Z', warnings: ['Dated source data'] }
      : { ...page, papers: [{ id: '2410.12345v1' }], has_more: false, next_cursor: null });
  });
  const result = await fetchHtmlPage(options, new AbortController().signal, count => progress.push(count));
  assert.equal(result.cache_status, 'stale');
  assert.deepEqual(result.warnings, ['Dated source data']);
  assert.equal(result.scanned, 24);
  assert.equal(result.fetched_at, '2026-11-28T00:00:00Z');
  assert.equal(new URL(calls[1], 'http://test').searchParams.get('cursor'), 'next');
  assert.deepEqual(progress, [12]);
});

test('HTML scanning is bounded and honours cancellation before another source request', async () => {
  let calls = 0;
  mock.method(globalThis, 'fetch', async () => { calls++; return Response.json({ ...page, next_cursor: 'next-' + calls }); });
  const result = await fetchHtmlPage(options, new AbortController().signal, () => {});
  assert.equal(calls, 3); assert.equal(result.scanned, 36); assert.equal(result.next_cursor, 'next-3');
  clearCatalogMemory();
  const controller = new AbortController(); calls = 0;
  await assert.rejects(fetchHtmlPage(options, controller.signal, () => controller.abort()), { name: 'AbortError' });
  assert.equal(calls, 1);
});

test('stream parser handles split UTF-8, progress, early papers and final provenance', async () => {
  const encoder = new TextEncoder();
  const expected = { ...page, papers: [{ id: '2410.12345v1', title: 'Étude' }] };
  const data = encoder.encode([
    { type: 'progress', checked: 1, total: 2, message: 'Checking Étude' },
    { type: 'paper', paper: expected.papers[0] },
    { type: 'result', page: expected },
  ].map(event => JSON.stringify(event)).join('\n'));
  mock.method(globalThis, 'fetch', async () => new Response(new ReadableStream({
    start(controller) { for (let i = 0; i < data.length; i++) controller.enqueue(data.slice(i, i + 1)); controller.close(); },
  }), { headers: { 'content-type': 'application/x-ndjson' } }));
  const events = [];
  const result = await fetchHtmlPage(options, new AbortController().signal, () => {}, event => events.push(event));
  assert.deepEqual(result.papers, expected.papers);
  assert.equal(events[0].message, 'Checking Étude');
  assert.equal(events[1].paper.id, expected.papers[0].id);
});

test('stream parser surfaces errors and rejects truncated results', async () => {
  for (const body of ['{"type":"error","status":503,"detail":"arXiv unavailable"}\n', '{"type":"progress"}\n']) {
    mock.method(globalThis, 'fetch', async () => new Response(body, { headers: { 'content-type': 'application/x-ndjson' } }));
    await assert.rejects(fetchHtmlPage(options, new AbortController().signal, () => {}, () => {}), /arXiv unavailable|ended early/);
    mock.restoreAll();
  }
});

test('a bounded ranked snapshot reaches the UI before terminal source verification', async () => {
  const events = [];
  const paper = { id: '2410.12345v1', title: 'Verified source paper' };
  mock.method(globalThis, 'fetch', async () => new Response([
    { type: 'snapshot', papers: [paper], cache_status: 'live', fetched_at: page.fetched_at },
    { type: 'progress', phase: 'metadata', checked: 2, total: 50 },
    { type: 'result', page: { ...page, papers: [paper] } },
  ].map(event => JSON.stringify(event)).join('\n'), { headers: { 'content-type': 'application/x-ndjson' } }));
  const result = await fetchHtmlPage(options, new AbortController().signal, () => {}, event => events.push(event));
  assert.equal(events[0].type, 'snapshot');
  assert.deepEqual(events[0].papers, result.papers);
  assert.equal(events[1].checked, 2);
});
