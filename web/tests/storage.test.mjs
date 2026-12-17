import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { buildUrlSearch, ensureDefaultLightForNewUser, loadSavedLibrary, loadTheme, loadUserTheme, persistSavedLibrary, persistTheme, readUrlState } from '../src/storage.ts';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

let store;
beforeEach(() => {
  store = new Map();
  globalThis.localStorage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
});

test('unset theme defaults to Light even under OS dark preference, and per-account themes persist afterward', () => {
  const startupScript = readFileSync(new URL('../public/theme-init.js', import.meta.url), 'utf8');
  assert.equal(loadTheme(), 'light');

  const attributes = {};
  const document = { documentElement: { dataset: {} }, querySelector: () => ({ setAttribute: (key, value) => attributes[key] = value }) };
  runInNewContext(startupScript, { localStorage, document, matchMedia: () => ({ matches: true }) });
  assert.equal(document.documentElement.dataset.theme, 'light');
  assert.equal(attributes.content, '#faf8f5');

  persistTheme('dark');
  ensureDefaultLightForNewUser('user-new');
  assert.equal(loadUserTheme('user-new'), 'light');
  assert.equal(loadTheme('user-new'), 'light');

  persistTheme('dark', 'user-new');
  assert.equal(loadUserTheme('user-new'), 'dark');
  assert.equal(loadTheme('user-new'), 'dark');

  // Calling ensureDefaultLightForNewUser again must not overwrite an already-set user preference.
  ensureDefaultLightForNewUser('user-new');
  assert.equal(loadUserTheme('user-new'), 'dark');
});

test('legacy GitHub and Dark selections resolve to slate Dark at first paint and after reload', () => {
  const startupScript = readFileSync(new URL('../public/theme-init.js', import.meta.url), 'utf8');
  for (const [saved, expected, color] of [['github', 'dark', '#0f141c'], ['dark', 'dark', '#0f141c'], ['light', 'light', '#faf8f5']]) {
    store.set('semagist_web_theme', saved);
    assert.equal(loadTheme(), expected);
    const attributes = {};
    const document = { documentElement: { dataset: {} }, querySelector: () => ({ setAttribute: (key, value) => attributes[key] = value }) };
    runInNewContext(startupScript, { localStorage, document, matchMedia: () => ({ matches: false }) });
    assert.equal(document.documentElement.dataset.theme, expected);
    assert.equal(attributes.content, color);
    persistTheme(loadTheme());
    assert.equal(store.get('semagist_web_theme'), expected);
  }
});

test('shareable URLs retain the chosen fields, date range, sort, library and paper', () => {
  const state = { q: 'language & vision', fields: ['cs.CL', 'cs.CV'], sort: 'relevance', dateFrom: '2024-01-01',
    dateTo: '2026-11-29', tab: 'library', view: 'list', paperId: '2410.12345v2' };
  assert.deepEqual(readUrlState(buildUrlSearch(state)), state);
  assert.deepEqual(readUrlState('?fields=cs.AI,cs.AI&sort=bad').fields, ['cs.AI']);
});

test('malformed saved records and non-arXiv links cannot break the reading list', () => {
  store.set('semagist_saved_library_v1', '{broken'); assert.deepEqual(loadSavedLibrary(), []);
  const paper = { id: '2410.12345v2', title: 'Research', authors: ['A'], abstract: 'Source', published: '2024-10-01',
    categories: ['cs.AI'], primary_category: 'cs.AI', html_url: 'https://arxiv.org/html/2410.12345v2',
    abstract_url: 'https://arxiv.org/abs/2410.12345v2' };
  const saved = { paper, savedAt: '2026-11-29' };
  assert.equal(persistSavedLibrary([saved]), true); assert.deepEqual(loadSavedLibrary(), [saved]);
  store.set('semagist_saved_library_v1', JSON.stringify([saved,
    { ...saved, paper: { ...paper, authors: [{}] } },
    { ...saved, paper: { ...paper, html_url: 'javascript:alert(1)' } }]));
  assert.deepEqual(loadSavedLibrary(), [saved]);
});

test('storage failures are reported while the calling UI can keep its in-memory list', () => {
  globalThis.localStorage.setItem = () => { throw new Error('Quota exceeded'); };
  assert.equal(persistSavedLibrary([]), false);
});

test('account libraries are separated and do not silently claim guest records',()=>{
 const paper={id:'1706.03762v7',title:'Attention',authors:['A'],abstract:'Source',published:'2017-06-12',categories:['cs.CL'],primary_category:'cs.CL',html_url:'https://arxiv.org/html/1706.03762v7',abstract_url:'https://arxiv.org/abs/1706.03762v7'};
 const records=[{paper,savedAt:'2026-11-29'}];
 persistSavedLibrary(records);
 assert.deepEqual(loadSavedLibrary('alice'),[]);
 persistSavedLibrary(records,'alice');
 assert.equal(loadSavedLibrary('alice').length,1);
 assert.deepEqual(loadSavedLibrary('bob'),[]);
 assert.equal(loadSavedLibrary().length,1);
});

test('invalid owner data survives attempted empty persistence', () => {
  for (const raw of ['{broken','[{"savedAt":"old","paper":null}]']) {
    store.set('semagist_saved_library_v1:a',raw);
    assert.equal(persistSavedLibrary(loadSavedLibrary('a'),'a'),false);
    assert.equal(store.get('semagist_saved_library_v1:a'),raw);
  }
});

test('import inventory excludes guest, other owner, and private text and retains malformed positions',async()=>{
  const {libraryInventory}=await import('../src/storage.ts');
  const key='semagist_saved_library_v1';
  store.set(key,'[{"text":"guest"}]');
  store.set(key+':other','[{"text":"other"}]');
  store.set(key+':me',JSON.stringify([null,{paper:{id:'hep-th/9901001v1',abstract:'private'},savedAt:'2026-01-01'}]));
  assert.deepEqual(libraryInventory('me'),[{key:'',saved_at:''},{key:'hep-th/9901001v1',saved_at:'2026-01-01'}]);
  assert.throws(()=>libraryInventory(''));
});
