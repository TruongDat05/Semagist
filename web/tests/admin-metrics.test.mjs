import test from 'node:test';
import assert from 'node:assert/strict';
import { groupUsageSeries } from '../src/admin/admin-metrics.ts';

test('UTC week/month rollups preserve tokens, failures and cost across year boundaries', () => {
  const data = ['2026-12-27', '2026-12-28', '2027-01-01', '2027-01-04'].map(date => ({
    date, input_tokens: 10, output_tokens: 3, cached_tokens: 4, reasoning_tokens: 1,
    total_tokens: 13, requests: 2, failed_requests: 1, cost_usd: 0.25, cost_vnd: 6350,
  }));
  assert.deepEqual(groupUsageSeries(data, 'week').map(p => [p.date, p.requests]),
    [['2026-12-21', 2], ['2026-12-28', 4], ['2027-01-04', 2]]);
  assert.deepEqual(groupUsageSeries(data, 'month').map(p => [p.date, p.total_tokens]),
    [['2026-12-01', 26], ['2027-01-01', 26]]);
  for (const grain of ['day', 'week', 'month']) {
    const grouped = groupUsageSeries(data, grain);
    for (const key of Object.keys(data[0]).filter(k => k !== 'date')) {
      assert.equal(grouped.reduce((sum, p) => sum + p[key], 0), data.reduce((sum, p) => sum + p[key], 0));
    }
  }
  assert.equal(data[1].date, '2026-12-28', 'rollups must not mutate source days');
  assert.deepEqual(groupUsageSeries([], 'week'), []);
});
