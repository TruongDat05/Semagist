import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

globalThis.location = { protocol: 'http:' };
globalThis.__SEMAGIST_BACKEND_URL__ = 'http://127.0.0.1:8000';
const { isSpatialAnnotation, parseSpatialGeometry } = await import('../src/annotations.ts');

test('i18n dictionaries cover all six languages and replace user-facing RC with Credits', () => {
  const i18nSource = readFileSync(new URL('../src/i18n.tsx', import.meta.url), 'utf8');
  for (const code of ["'en'", "'vi'", "'fr'", "'de'", "'zh'", "'es'"]) {
    assert.equal(i18nSource.includes(`code: ${code}`), true, `Missing locale ${code}`);
  }
  assert.equal(i18nSource.includes('semagist_web_locale_v1'), true);
  assert.equal(i18nSource.includes('Credits'), true);
  assert.equal(/\bRC\b/.test(i18nSource), false, 'Found user-facing RC in i18n.tsx');

  for (const filename of [
    '../src/UsageDashboard.tsx',
    '../src/components/PricingPlans.tsx',
    '../src/components/AccountMenu.tsx',
  ]) {
    const src = readFileSync(new URL(filename, import.meta.url), 'utf8');
    assert.equal(/\bRC\b/.test(src), false, `Found user-facing RC in ${filename}`);
  }
});

test('spatial annotation parser handles Zotero area and ink geometry cleanly', () => {
  assert.equal(isSpatialAnnotation({ kind: 'area' }), true);
  assert.equal(isSpatialAnnotation({ kind: 'ink' }), true);
  assert.equal(isSpatialAnnotation({ kind: 'highlight' }), false);

  const area = parseSpatialGeometry(
    JSON.stringify({
      anchorId: 'fig1',
      anchorPath: [0, 1],
      x: 0.12,
      y: 0.2,
      w: 0.5,
      h: 0.3,
    }),
  );
  assert.equal(area?.anchorId, 'fig1');
  assert.equal(area && 'w' in area ? area.w : 0, 0.5);

  const ink = parseSpatialGeometry(
    JSON.stringify({
      anchorId: 'eq1',
      anchorPath: [1, 0],
      strokeWidth: 2.4,
      strokes: [[[0.1, 0.2], [0.3, 0.4]]],
    }),
  );
  assert.equal(ink?.anchorId, 'eq1');
  assert.equal(ink && 'strokes' in ink ? ink.strokes[0].length : 0, 2);

  assert.equal(parseSpatialGeometry('not-json'), null);
  assert.equal(parseSpatialGeometry(JSON.stringify({ anchorId: 'fig1', anchorPath: [0], strokes: [] })), null);
});

test('Notebook and NotesPanel remove Highlights tab and avoid hardcoded Vietnamese', () => {
  const nbView = readFileSync(new URL('../src/components/NotebookView.tsx', import.meta.url), 'utf8');
  const notesPanel = readFileSync(new URL('../src/components/NotesPanel.tsx', import.meta.url), 'utf8');
  assert.equal(nbView.includes('Sổ tay Note'), false);
  assert.equal(nbView.includes('nb-highlights-drawer'), false);
  assert.equal(nbView.includes("['highlights'"), false);
  assert.equal(notesPanel.includes('pl-notes-mode-tabs'), false);
});

test('ScrollTextReveal and RotatingHeadline remount on localized content changes', () => {
  const motionSrc = readFileSync(new URL('../src/components/PremiumMotion.tsx', import.meta.url), 'utf8');
  assert.equal(motionSrc.includes('getRevealContentKey'), true);
  assert.equal(motionSrc.includes('${locale}:${getRevealContentKey(props.children)}'), true);
  assert.equal(motionSrc.includes('<ScrollTextRevealInner key={contentKey}'), true);
  assert.equal(motionSrc.includes('<RotatingHeadlineInner'), true);
  assert.equal(motionSrc.includes('key={phrasesKey}'), true);
  assert.equal(motionSrc.includes('ScrollTrigger.refresh()'), true);
});

test('all six locales define distinct Landing workflow and extension headlines', () => {
  const i18nSource = readFileSync(new URL('../src/i18n.tsx', import.meta.url), 'utf8');
  const workflowMatches = [...i18nSource.matchAll(/'landing\.workflowTitle':\s*'([^']+)'/g)].map(m => m[1]);
  const extMatches = [...i18nSource.matchAll(/'landing\.extTitle':\s*'([^']+)'/g)].map(m => m[1]);
  assert.equal(workflowMatches.length, 6);
  assert.equal(extMatches.length, 6);
  assert.equal(new Set(workflowMatches).size, 6);
  assert.equal(new Set(extMatches).size, 6);
});
