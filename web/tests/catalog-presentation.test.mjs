import assert from 'node:assert/strict';
import { test } from 'node:test';
import { catalogMessages, CATALOG_MESSAGES } from '../src/i18n-catalog.ts';
import { catalogActivityText, catalogErrorText, catalogWarningText, localizeCategory } from '../src/catalog-presentation.ts';
import { readUrlState, formatDisplayDate } from '../src/storage.ts';

const locales = ['en', 'vi', 'fr', 'de', 'zh', 'es'];
const vars = value => [...value.matchAll(/\{(\w+)\}/g)].map(match => match[1]).sort();
const translate = locale => (key, variables = {}) => {
  const value = catalogMessages(locale)[key];
  assert.equal(typeof value, 'string', `Missing ${locale}:${key}`);
  return value.replace(/\{(\w+)\}/g, (_, name) => variables[name] ?? `{${name}}`);
};

test('Every catalog message has six complete translations with matching variables', () => {
  for (const [key, row] of Object.entries(CATALOG_MESSAGES)) {
    assert.equal(row.length, 6, key);
    for (const value of row) {
      assert.ok(value.trim(), key);
      assert.deepEqual(vars(value), vars(row[0]), key);
    }
  }
  for (const locale of locales) {
    assert.equal(Object.keys(catalogMessages(locale)).filter(key => key.startsWith('category.')).length, 41);
    assert.notEqual(translate(locale)('filter.group.ai'), 'filter.group.ai');
  }
});

test('Live progress and upstream errors are rendered from the current locale, preserving counters', () => {
  for (const locale of locales) {
    const t = translate(locale);
    const message = catalogActivityText({ type: 'progress', phase: 'verification', checked: 2, total: 9, message: 'Raw English from backend' }, t);
    assert.ok(message.includes('2') && message.includes('9'));
    assert.ok(!message.includes('Raw English'));
    assert.equal(catalogWarningText('The arXiv Atom API is unavailable; official HTML search.', t), t('catalog.warnAtom'));
    assert.equal(catalogWarningText('arXiv is unavailable; showing previously fetched source data.', t), t('catalog.warnStale'));
    assert.equal(catalogErrorText('arXiv is temporarily unavailable. Please retry.', t), t('catalog.sourceBusy'));
    assert.equal(catalogErrorText('The arXiv results snapshot expired.', t), t('catalog.expired'));
  }
});

test('Category labels and formatted dates follow the chosen language', () => {
  const input = { id: 'cs.AI', name: 'Artificial Intelligence', group: 'AI & machine learning' };
  const localized = localizeCategory(input, translate('vi'));
  assert.equal(localized.name, 'Trí tuệ nhân tạo');
  assert.equal(localized.group, 'Trí tuệ nhân tạo và học máy');
  assert.equal(input.name, 'Artificial Intelligence', 'Do not mutate the source taxonomy');
  assert.notEqual(formatDisplayDate('2026-06-12T00:00:00Z', 'vi'), formatDisplayDate('2026-06-12T00:00:00Z', 'en'));
});

test('Shared search links prefer relevance while preserving explicit user sorting', () => {
  assert.equal(readUrlState('?q=Attention+Is+All+You+Need').sort, 'relevance');
  assert.equal(readUrlState('?q=transformer&sort=newest').sort, 'newest');
  assert.equal(readUrlState('').sort, 'newest');
});
