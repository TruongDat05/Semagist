import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { beforeEach, test } from 'node:test';
import {
  RESEARCH_INTRO_VERSION,
  dismissResearchIntro,
  isResearchIntroDismissed,
  resetResearchIntroFallbackForTests,
} from '../src/storage.ts';

let store;

beforeEach(() => {
  resetResearchIntroFallbackForTests();
  store = new Map();
  globalThis.localStorage = {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
  };
});

test('research intro dismissal is shared across surfaces and versioned', () => {
  assert.equal(isResearchIntroDismissed(), false);
  assert.equal(dismissResearchIntro(), true);
  assert.equal(isResearchIntroDismissed(), true);
  assert.equal(isResearchIntroDismissed(RESEARCH_INTRO_VERSION), true);

  // New announcement version shows again until dismissed for that version
  assert.equal(isResearchIntroDismissed('2026-12-15-v2'), false);
  assert.equal(dismissResearchIntro('2026-12-15-v2'), true);
  assert.equal(isResearchIntroDismissed('2026-12-15-v2'), true);
});

test('research intro falls back safely in memory when localStorage throws or is unavailable', () => {
  globalThis.localStorage = {
    getItem: () => {
      throw new Error('SecurityError: storage disabled');
    },
    setItem: () => {
      throw new Error('QuotaExceededError');
    },
  };

  assert.equal(isResearchIntroDismissed(), false);
  assert.equal(dismissResearchIntro(), false);
  assert.equal(isResearchIntroDismissed(), true);

  // Undefined localStorage also falls back safely
  resetResearchIntroFallbackForTests();
  delete globalThis.localStorage;
  assert.equal(isResearchIntroDismissed(), false);
  assert.equal(dismissResearchIntro(), false);
  assert.equal(isResearchIntroDismissed(), true);
});

test('ResearchIntro uses accurate generic copy, semantic buttons, reduced-motion, stays off Home, and hides outside Discover', () => {
  const introSource = readFileSync(new URL('../src/components/ResearchIntro.tsx', import.meta.url), 'utf8');
  const introCss = readFileSync(new URL('../src/components/research-intro.css', import.meta.url), 'utf8');
  const appSource = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8');
  const landingSource = readFileSync(new URL('../src/Landing.tsx', import.meta.url), 'utf8');

  assert.equal(/5,?000\s*RC|50\s*slots|50,?000\s*VND/i.test(introSource), false);
  assert.equal(introSource.includes('type="button"'), true);
  assert.equal(
    introSource.includes("aria-label={t('intro.dismissAria')}") ||
      introSource.includes('aria-label="Dismiss quick start guide"'),
    true,
  );
  assert.equal(introCss.includes('@media (prefers-reduced-motion: reduce)'), true);
  assert.equal(introCss.includes('200ms'), true);

  // Omitted from Home/Landing, shown only on Discover, hidden in Usage/Reader/Library/History contexts
  assert.equal(landingSource.includes('<ResearchIntro'), false);
  assert.equal(
    appSource.includes(
      '!introDismissed && !usageOpen && !activePaper && !deepLinkPaperId && !chatLinkLoading && !chatLinkError',
    ),
    true,
  );
});
