import assert from 'node:assert/strict';
import fs from 'node:fs';
import { test } from 'node:test';

const appSource = fs.readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8');
const stemSource = fs.readFileSync(new URL('../src/components/StemDiscovery.tsx', import.meta.url), 'utf8');

function extractIsExternalDoiQuery() {
  const match = stemSource.match(/export function isExternalDoiQuery\(raw: string\): boolean \{([\s\S]*?)\n\}/);
  assert.ok(match, 'isExternalDoiQuery should be exported from StemDiscovery.tsx');
  return new Function('raw', match[1]);
}

test('isExternalDoiQuery matches external DOIs and excludes arXiv DOIs and plain queries', () => {
  const isExternalDoiQuery = extractIsExternalDoiQuery();
  assert.equal(isExternalDoiQuery('10.1038/nature14539'), true);
  assert.equal(isExternalDoiQuery('https://doi.org/10.1126/science.1127647'), true);
  assert.equal(isExternalDoiQuery('doi:10.1000/xyz'), true);
  assert.equal(isExternalDoiQuery('10.48550/arXiv.1706.03762'), false);
  assert.equal(isExternalDoiQuery('https://doi.org/10.48550/arxiv.1706.03762'), false);
  assert.equal(isExternalDoiQuery('1706.03762'), false);
  assert.equal(isExternalDoiQuery('Attention Is All You Need'), false);
  assert.equal(isExternalDoiQuery(''), false);
});

test('Discover integrates Explore STEM into the single hero search bar with embedded StemDiscovery', () => {
  assert.match(appSource, /<StemDiscovery[\s\S]*?embedded/);
  assert.doesNotMatch(appSource, /<StemDiscovery\s+key=\{user\.id\}\s+owner=\{user\.id\}\s+onOpen=\{openPaper\}\s*\/>/);
  assert.match(appSource, /aria-controls="hero-search-options"/);
  assert.match(stemSource, /if \(embedded\) \{\s*return \(\s*<section className="stem is-embedded"/);
});
