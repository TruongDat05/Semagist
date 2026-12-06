import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import {
  computeAxisTicks,
  computeComparisonShare,
  formatAxisUsd,
  formatCurrencyDisplay,
  formatExactUsd,
  formatMoneyInline,
  formatUsd,
} from '../src/admin/admin-metrics.ts';

const adminDir = path.resolve(import.meta.dirname, '../src/admin');

test('computeAxisTicks avoids duplicate integer ticks for small ranges', () => {
  assert.deepEqual(computeAxisTicks(1, 4, true), [0, 1]);
  assert.deepEqual(computeAxisTicks(2, 4, true), [0, 1, 2]);
  assert.deepEqual(computeAxisTicks(0, 4, true), [0, 1]);
  const ticks = computeAxisTicks(1200, 4, true);
  assert.deepEqual(ticks, [0, 300, 600, 900, 1200]);
});

test('formatAxisUsd preserves small API amounts without collapsing to $0.000', () => {
  assert.equal(formatAxisUsd(0), '$0');
  assert.equal(formatAxisUsd(Number.NaN), '$0');
  assert.equal(formatAxisUsd(0.000012), '$0.000012');
  assert.equal(formatAxisUsd(0.0004), '$0.0004');
  assert.equal(formatAxisUsd(0.025), '$0.025');
  assert.equal(formatAxisUsd(1.5), '$1.50');
});

test('formatUsd and formatCurrencyDisplay preserve tiny nonzero costs and obey currency mode', () => {
  assert.equal(formatUsd(0), '$0.00');
  assert.equal(formatUsd(0.0000002), '<$0.000001');
  assert.equal(formatExactUsd(0.0000002), '$0.0000002');
  assert.equal(formatUsd(0.000012), '$0.000012');
  assert.deepEqual(formatCurrencyDisplay(null, null, 'vnd', 25400), {
    primary: 'Unpriced',
    secondary: null,
    title: 'Unpriced',
  });
  assert.equal(formatMoneyInline(0.01, null, 'usd', 25400), '$0.01');
  assert.equal(formatMoneyInline(0.01, null, 'vnd', 25400), '254 ₫');
  assert.equal(formatMoneyInline(0.01, null, 'both', 25400), '$0.01 (254 ₫)');
});

test('computeComparisonShare handles zero totals and computes accurate shares', () => {
  assert.deepEqual(computeComparisonShare(0, 0, 0), { sharePct: 0, barPct: 0 });
  assert.deepEqual(computeComparisonShare(Number.NaN, 100, 100), { sharePct: 0, barPct: 0 });
  assert.deepEqual(computeComparisonShare(50, 200, 100), { sharePct: 25, barPct: 50 });
  assert.deepEqual(computeComparisonShare(150, 200, 100), { sharePct: 75, barPct: 100 });
});

test('admin reporting retains sidebar, financial confidence labels and focus behavior', async () => {
  const [dashboard, credits, charts, panels, drawer, css] = await Promise.all([
    readFile(path.join(adminDir, 'AdminDashboard.tsx'), 'utf8'),
    readFile(path.join(adminDir, 'AdminCreditsPanel.tsx'), 'utf8'),
    readFile(path.join(adminDir, 'AdminCharts.tsx'), 'utf8'),
    readFile(path.join(adminDir, 'InsightCharts.tsx'), 'utf8'),
    readFile(path.join(adminDir, 'AdminUserDrawer.tsx'), 'utf8'),
    readFile(path.join(adminDir, 'admin.css'), 'utf8'),
  ]);

  // All 10 reorganized sidebar sections present
  for (const label of [
    'Overview',
    'Users',
    'Agent Runs',
    'Analytics',
    'Credits & Billing',
    'Gift Codes',
    'Plans',
    'System Health',
    'Cache & Storage',
    'Logs',
  ]) {
    assert.ok(dashboard.includes(label), `Missing sidebar section: ${label}`);
  }

  // No donuts remaining
  assert.ok(panels.includes('Distribution'), 'Distribution charts must remain paired with tables');
  assert.ok(panels.includes('unknown_cost_requests'), 'Partial costs must be visible');
  assert.ok(!css.includes('.admin-donut'), 'admin-donut CSS must be removed');
  assert.ok(charts.includes('UserGrowthChart'), 'Shared growth chart must be reused');
  assert.ok(panels.includes('Trend'), 'General trend chart must replace obsolete duplicated charts');

  // Stale-while-error preservation in overview
  assert.ok(!dashboard.includes('setOverview(null)'), 'loadOverview must preserve stale overview on error');
  assert.ok(dashboard.includes('overviewStaleAt'), 'Overview must indicate stale timestamp on refresh error');

  // Focus trap stability: onClose stored in ref, not effect dependency array
  assert.ok(drawer.includes('onCloseRef'), 'useDialogFocusTrap must keep onClose in a ref');
  assert.ok(drawer.includes('}, [isOpen, initialFocusRef]);'), 'useDialogFocusTrap effect must not depend on onClose');
  assert.ok(drawer.includes("document.body.style.overflow = 'hidden'"), 'Dialog must lock background body scroll');

  // Campaign drawer in-drawer errors & validation
  assert.ok(credits.includes('campaignDrawerError'), 'CampaignDrawer must display errors inside drawer');
  assert.ok(credits.includes('noValidate'), 'CampaignDrawer must handle accessible validation inside drawer');
  assert.ok(credits.includes('provider_billed_cost_usd'), 'Wallets must surface provider_billed_cost_usd subtotal');
  assert.ok(credits.includes('estimated_api_cost_usd'), 'Wallets must surface estimated_api_cost_usd subtotal');
  assert.ok(dashboard.includes('r.cost_is_estimated'), 'Request ledger must distinguish cost_is_estimated from usage_is_estimated');

  // Scoped dark danger button contrast & scoped header height
  assert.ok(css.includes('[data-theme="dark"] .admin-shell .btn-danger'), 'Dark .btn-danger must override global styles.css');
  assert.ok(css.includes('--admin-header-h:'), 'Admin shell must scope its own header height token');
  assert.ok(css.includes('prefers-reduced-motion: reduce'), 'CSS must respect reduced motion');
  assert.ok(css.includes('.admin-table-mobile-cards'), 'Mobile card table fallback must exist');
});
