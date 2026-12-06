import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { beforeEach, test } from 'node:test';
import { explicitWorkspaceTarget, isAdminLocation, isWorkspaceLocation, productPaths } from '../src/navigation.ts';
import { buildUrlSearch, loadSavedLibrary, persistSavedLibrary, readUrlState } from '../src/storage.ts';

let localStore;

beforeEach(() => {
  localStore = new Map();
  globalThis.localStorage = {
    getItem: (key) => (localStore.has(key) ? localStore.get(key) : null),
    setItem: (key, value) => localStore.set(key, String(value)),
  };
  delete globalThis.location;
});

test('explicit Workspace navigation target always resolves to clean Discover on web and extension', () => {
  assert.equal(explicitWorkspaceTarget('https:', '/'), '/workspace');
  assert.equal(explicitWorkspaceTarget('https:', '/admin'), '/workspace');
  assert.equal(explicitWorkspaceTarget('https:', '/workspace'), '/workspace');
  assert.equal(
    explicitWorkspaceTarget('chrome-extension:', '/workspace/index.html'),
    '/workspace/index.html?page=workspace',
  );
  assert.deepEqual(productPaths('https:', '/'), { home: '/', workspace: '/workspace', admin: '/admin' });
});

test('clean workspace URL defaults to Discover while targeted deep links and ?usage=1 stay targeted', () => {
  const clean = readUrlState('');
  assert.equal(clean.tab, 'discover');
  assert.equal(clean.paperId, null);
  assert.equal(clean.chatId, undefined);
  assert.equal(clean.usage, undefined);
  assert.equal(clean.q, '');
  assert.deepEqual(clean.fields, []);
  assert.equal(clean.sort, 'newest');

  assert.equal(
    buildUrlSearch({
      q: '',
      fields: [],
      sort: 'newest',
      dateFrom: '',
      dateTo: '',
      tab: 'discover',
      view: 'grid',
      paperId: null,
    }),
    '',
  );

  // Extension clean workspace retains ?page=workspace
  globalThis.location = { protocol: 'chrome-extension:' };
  assert.equal(
    buildUrlSearch({
      q: '',
      fields: [],
      sort: 'newest',
      dateFrom: '',
      dateTo: '',
      tab: 'discover',
      view: 'grid',
      paperId: null,
    }),
    '?page=workspace',
  );
  delete globalThis.location;

  const paperChat = readUrlState('?paper=1706.03762v7&chat=chat-123');
  assert.equal(paperChat.paperId, '1706.03762v7');
  assert.equal(paperChat.chatId, 'chat-123');
  assert.equal(paperChat.tab, 'discover');

  const historyItem = readUrlState('?tab=history&paper=1706.03762v7&chat=chat-123');
  assert.equal(historyItem.tab, 'history');
  assert.equal(historyItem.paperId, '1706.03762v7');
  assert.equal(historyItem.chatId, 'chat-123');

  const usageLink = readUrlState('?usage=1');
  assert.equal(usageLink.usage, true);
  assert.equal(usageLink.paperId, null);
  assert.equal(isWorkspaceLocation('/workspace', '?usage=1'), true);
  assert.equal(isAdminLocation('/workspace', '?usage=1'), false);
});

test('App and Header remove session return restoration and reset mounted Workspace state on clean URL', () => {
  const appSource = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8');
  const headerSource = readFileSync(new URL('../src/components/Header.tsx', import.meta.url), 'utf8');

  assert.equal(appSource.includes('lastWorkspaceUrl'), false);
  assert.equal(appSource.includes('semagist_workspace_return'), false);
  assert.equal(appSource.includes('explicitWorkspaceTarget'), true);
  assert.equal(appSource.includes('setChatLinkId(null)'), true);
  assert.equal(appSource.includes('setUsageOpen(Boolean(state.usage && !state.paperId))'), true);
  assert.equal(appSource.includes('if (!active || syncedRouteSeq !== routeSeq) return;'), true);
  assert.equal(appSource.includes('mountedReaderPaper'), true);
  assert.equal(appSource.includes('explicitReaderCloseRef'), true);
  assert.equal(appSource.includes('active={active && readerVisible}'), true);
  assert.equal(headerSource.includes('onClick={onBrandClick}'), true);
  assert.equal(headerSource.includes('window.location.reload()'), false);
});

test('account switching preserves per-owner library records without cross-account leakage', () => {
  const paper = {
    id: '2410.12345v1',
    title: 'Semagist Ownership Check',
    authors: ['Alice'],
    abstract: 'Abstract',
    published: '2024-10-01',
    categories: ['cs.AI'],
    primary_category: 'cs.AI',
    html_url: 'https://arxiv.org/html/2410.12345v1',
    abstract_url: 'https://arxiv.org/abs/2410.12345v1',
  };

  assert.equal(persistSavedLibrary([{ paper, savedAt: '2026-12-01T00:00:00Z' }], 'acct_a'), true);
  assert.equal(loadSavedLibrary('acct_a').length, 1);
  assert.equal(loadSavedLibrary('acct_b').length, 0);
  assert.equal(loadSavedLibrary().length, 0);
});
