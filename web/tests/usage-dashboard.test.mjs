import test from 'node:test';
import assert from 'node:assert/strict';
import {
  MICRORC,
  buildUsageSnapshot,
  derivePlanPresentation,
  normalizeAndValidatePromoCode,
  presentActiveHolds,
  presentQuotaWindow,
  presentTransactions,
  summarizeWalletLots,
} from '../src/usage-presentation.ts';

const NOW = 1_800_000_000;

test('derivePlanPresentation detects active Pro, expired Pro, and omits unprovided server pricing', () => {
  const free = derivePlanPresentation({ plan: 'free', expires_at: null }, NOW);
  assert.equal(free.status, 'free');
  assert.equal(free.isPro, false);
  assert.equal(free.isExpired, false);
  assert.equal(free.proPriceVnd, null);
  assert.equal(free.proDays, null);
  assert.equal(free.proCredits, null);
  assert.equal(free.autoRenew, false);
  assert.equal(free.paymentsEnabled, false);

  const pro = derivePlanPresentation(
    {
      plan: 'pro',
      expires_at: NOW + 10 * 86400,
      pro_price_vnd: 50000,
      pro_days: 30,
      pro_credits: 5000,
      auto_renew: false,
      payments_enabled: false,
      message: 'Manual grant only.',
    },
    NOW,
  );
  assert.equal(pro.status, 'pro');
  assert.equal(pro.isPro, true);
  assert.equal(pro.badgeLabel, 'Research Pro');
  assert.equal(pro.proPriceVnd, 50000);
  assert.equal(pro.proDays, 30);
  assert.equal(pro.proCredits, 5000);

  // Backend returns plan='free' with past expires_at when a Pro grant expires
  const expired = derivePlanPresentation({ plan: 'free', expires_at: NOW - 3600 }, NOW);
  assert.equal(expired.status, 'expired');
  assert.equal(expired.isPro, false);
  assert.equal(expired.isExpired, true);
  assert.equal(expired.badgeLabel, 'Free · Pro expired');
});

test('summarizeWalletLots separates expired unused credits from used credits and calculates expiring alerts', () => {
  const summary = summarizeWalletLots(
    [
      {
        lot_id: 'lot_expired_partial',
        owner_id: 'u1',
        source_type: 'welcome',
        granted_microrc: 5000 * MICRORC,
        remaining_microrc: 1200 * MICRORC,
        reserved_microrc: 0,
        granted_credits: 5000,
        remaining_credits: 1200,
        reserved_credits: 0,
        expires_at: NOW - 60,
        campaign_id: 'welcome',
        created_at: NOW - 31 * 86400,
        idempotency_key: 'k1',
        revenue_vnd: 0,
      },
      {
        lot_id: 'lot_expiring_soon',
        owner_id: 'u1',
        source_type: 'promo',
        granted_microrc: 2500 * MICRORC,
        remaining_microrc: 2000 * MICRORC,
        reserved_microrc: 500 * MICRORC,
        granted_credits: 2500,
        remaining_credits: 2000,
        reserved_credits: 500,
        expires_at: NOW + 2 * 86400,
        campaign_id: 'camp_1',
        created_at: NOW - 10 * 86400,
        idempotency_key: 'k2',
        revenue_vnd: 0,
      },
      {
        lot_id: 'lot_depleted',
        owner_id: 'u1',
        source_type: 'topup',
        granted_microrc: 1000 * MICRORC,
        remaining_microrc: 0,
        reserved_microrc: 0,
        granted_credits: 1000,
        remaining_credits: 0,
        reserved_credits: 0,
        expires_at: NOW + 300 * 86400,
        campaign_id: null,
        created_at: NOW - 5 * 86400,
        idempotency_key: 'k3',
        revenue_vnd: 10000,
      },
    ],
    NOW,
  );

  // Used: (5000 - 1200) + (2500 - 2000) + (1000 - 0) = 3800 + 500 + 1000 = 5300 RC
  assert.equal(summary.usedCreditsTotal, 5300);
  // Expired unused: 1200 RC from lot_expired_partial ONLY
  assert.equal(summary.expiredCreditsTotal, 1200);
  assert.equal(summary.expiredCount, 1);
  assert.equal(summary.usedCount, 1);
  assert.equal(summary.activeCount, 1);
  assert.equal(summary.heldLotsCount, 1);
  // Expiring soon available (remaining - reserved) = 2000 - 500 = 1500 RC
  assert.equal(summary.expiringSoonCredits, 1500);
  assert.equal(summary.earliestExpiringAt, NOW + 2 * 86400);
  assert.equal(summary.earliestExpiringCredits, 1500);
});

test('presentQuotaWindow handles idle, partial recovery, near-limit, exhausted with reset_at, and hold-only limit', () => {
  const idle = presentQuotaWindow('5h', {
    limit: 100_000,
    used: 0,
    held: 0,
    remaining: 100_000,
    reset_at: null,
    next_recovery_at: null,
  });
  assert.equal(idle.state, 'idle');
  assert.equal(idle.recoveryMode, 'unused');

  const partial = presentQuotaWindow('5h', {
    limit: 100_000,
    used: 82_000,
    held: 3_000,
    remaining: 15_000,
    reset_at: null,
    next_recovery_at: NOW + 1800,
  });
  assert.equal(partial.state, 'near_limit');
  assert.equal(partial.recoveryMode, 'partial_recovery');
  assert.equal(partial.recoveryAt, NOW + 1800);
  assert.equal(partial.totalPct, 85);

  const exhausted = presentQuotaWindow('7d', {
    limit: 1_000_000,
    used: 990_000,
    held: 10_000,
    remaining: 0,
    reset_at: NOW + 7200,
    next_recovery_at: NOW + 3600,
  });
  assert.equal(exhausted.state, 'exhausted');
  assert.equal(exhausted.recoveryMode, 'reopens_at');
  assert.equal(exhausted.recoveryAt, NOW + 7200);

  const holdOnlyLimit = presentQuotaWindow('5h', {
    limit: 10_000,
    used: 0,
    held: 10_000,
    remaining: 0,
    reset_at: null,
    next_recovery_at: null,
  });
  assert.equal(holdOnlyLimit.state, 'exhausted');
  assert.equal(holdOnlyLimit.recoveryMode, 'held_only_limit');
  assert.equal(holdOnlyLimit.recoveryAt, null);
});

test('presentActiveHolds omits internal model/provider/cost fields and tracks uncertain holds', () => {
  const summary = presentActiveHolds([
    {
      hold_id: 'hold_uncertain_abc123',
      operation_key: 'internal_op',
      model: 'chat-model',
      reserved_microrc: 8_200_000,
      reserved_credits: 8.2,
      reserved_tokens: 1500,
      status: 'uncertain',
      created_at: NOW - 600,
    },
    {
      hold_id: 'hold_running_xyz789',
      model: 'Secret-Model',
      reserved_microrc: 2_000_000,
      reserved_tokens: 400,
      status: 'dispatched',
      created_at: NOW - 10,
    },
  ]);

  assert.equal(summary.uncertainCount, 1);
  assert.equal(summary.uncertainCredits, 8.2);
  assert.equal(summary.inFlightCount, 1);
  assert.equal(summary.items[0].statusLabel, 'Pending verification');
  assert.equal(summary.items[1].statusLabel, 'In progress');
  assert.equal(summary.items[1].reservedCredits, 2);
  assert.equal('model' in summary.items[0], false);
  assert.equal('operation_key' in summary.items[0], false);
});

test('presentTransactions categorizes grants/usage/holds and distinguishes active vs resolved holds and expired lots', () => {
  const lots = [
    {
      lot_id: 'lot_pro_1',
      owner_id: 'u1',
      source_type: 'pro',
      granted_microrc: 5000 * MICRORC,
      remaining_microrc: 5000 * MICRORC,
      reserved_microrc: 0,
      granted_credits: 5000,
      remaining_credits: 5000,
      reserved_credits: 0,
      expires_at: NOW - 100,
      campaign_id: null,
      created_at: NOW - 31 * 86400,
      idempotency_key: 'k_pro',
      revenue_vnd: 50000,
    },
  ];
  const holds = [
    {
      hold_id: 'hold_active_1',
      reserved_credits: 5,
      status: 'uncertain',
      created_at: NOW - 120,
    },
  ];
  const txns = [
    {
      transaction_id: 'txn_1',
      owner_id: 'u1',
      kind: 'grant',
      amount_microrc: 5000 * MICRORC,
      credits: 5000,
      lot_id: 'lot_pro_1',
      hold_id: null,
      idempotency_key: 'i1',
      created_at: NOW - 31 * 86400,
      revenue_vnd: 50000,
    },
    {
      transaction_id: 'txn_2',
      owner_id: 'u1',
      kind: 'hold',
      amount_microrc: -5 * MICRORC,
      credits: -5,
      lot_id: null,
      hold_id: 'hold_active_1',
      idempotency_key: 'i2',
      created_at: NOW - 120,
      revenue_vnd: 0,
    },
    {
      transaction_id: 'txn_3',
      owner_id: 'u1',
      kind: 'hold',
      amount_microrc: -3 * MICRORC,
      credits: -3,
      lot_id: null,
      hold_id: 'hold_done_old',
      idempotency_key: 'i3',
      created_at: NOW - 3600,
      revenue_vnd: 0,
    },
    {
      transaction_id: 'txn_4',
      owner_id: 'u1',
      kind: 'debit',
      amount_microrc: -2.4 * MICRORC,
      credits: -2.4,
      lot_id: 'lot_pro_1',
      hold_id: 'hold_done_old',
      idempotency_key: 'i4',
      created_at: NOW - 3500,
      revenue_vnd: 0,
    },
    {
      transaction_id: 'txn_5',
      owner_id: 'u1',
      kind: 'release',
      amount_microrc: 0.6 * MICRORC,
      credits: 0.6,
      lot_id: null,
      hold_id: 'hold_done_old',
      idempotency_key: 'i5',
      created_at: NOW - 3500,
      revenue_vnd: 0,
    },
  ];

  const presented = presentTransactions(txns, lots, holds, NOW);
  assert.equal(presented[0].typeLabel, 'Pro plan credit');
  assert.equal(presented[0].statusLabel, 'Credited · Lot expired');
  assert.equal(presented[0].lotExpired, true);
  assert.equal(presented[0].revenueVnd, 50000);

  assert.equal(presented[1].typeLabel, 'Temporary hold');
  assert.equal(presented[1].statusLabel, 'Pending verification');
  assert.equal(presented[1].isTemporaryHold, true);

  assert.equal(presented[2].statusLabel, 'Settled or released');

  assert.equal(presented[3].typeLabel, 'Research usage');
  assert.equal(presented[3].statusLabel, 'Used');
  assert.equal(presented[3].isTemporaryHold, false);

  assert.equal(presented[4].typeLabel, 'Hold released');
  assert.equal(presented[4].statusLabel, 'Returned');
  assert.equal(presented[4].isPositive, true);
});

test('normalizeAndValidatePromoCode rejects empty and invalid codes and uppercases valid codes', () => {
  assert.equal(normalizeAndValidatePromoCode('   ').valid, false);
  assert.equal(normalizeAndValidatePromoCode('bad code!').valid, false);
  const ok = normalizeAndValidatePromoCode('  save-2026_a ');
  assert.deepEqual(ok, { valid: true, code: 'SAVE-2026_A', error: null });
});

test('buildUsageSnapshot distinguishes exhausted wallet with held credits vs truly empty wallet', () => {
  const wallet = {
    balance_credits: 10,
    available_credits: 0,
    held_credits: 10,
    rc_per_service_usd: 1000,
    plan: { plan: 'free', expires_at: null },
    quotas: {
      '5h': { limit: 100_000, used: 0, held: 500, remaining: 99_500, reset_at: null, next_recovery_at: null },
      '7d': { limit: 1_000_000, used: 0, held: 500, remaining: 999_500, reset_at: null, next_recovery_at: null },
    },
    lots: [],
    transactions: [],
    holds: [{ hold_id: 'h1', reserved_credits: 10, status: 'reserved', created_at: NOW - 10 }],
  };
  const snap = buildUsageSnapshot(wallet, NOW);
  assert.equal(snap.creditsExhausted, true);
  assert.equal(snap.hasHeldCredits, true);
});

test('buildUsageSnapshot handles admin ultimate unlimited plan and quotas without exhaustion', () => {
  const adminWallet = {
    balance_credits: 0,
    available_credits: 0,
    held_credits: 0,
    is_unlimited: true,
    rc_per_service_usd: 1000,
    plan: { plan: 'ultimate', expires_at: null, unlimited: true },
    quotas: {
      '5h': { limit: -1, used: 1200, held: 0, remaining: -1, reset_at: null, next_recovery_at: null, unlimited: true },
      '7d': { limit: -1, used: 5400, held: 0, remaining: -1, reset_at: null, next_recovery_at: null, unlimited: true },
    },
    lots: [],
    transactions: [],
    holds: [],
  };
  const snap = buildUsageSnapshot(adminWallet, NOW);
  assert.equal(snap.plan.status, 'ultimate');
  assert.equal(snap.plan.isUltimate, true);
  assert.equal(snap.plan.badgeLabel, 'Ultimate');
  assert.equal(snap.creditsExhausted, false);
  assert.equal(snap.quota5h.limit, -1);
  assert.equal(snap.quota5h.state, 'active');
});

test('presentTransactions categorizes manual adjustments, refunds, and revocations without top-up UI', async () => {
  const { readFile } = await import('node:fs/promises');
  const txs = presentTransactions(
    [
      {
        transaction_id: 'txn_adj_1',
        owner_id: 'u1',
        kind: 'adjustment',
        amount_microrc: 500 * MICRORC,
        credits: 500,
        lot_id: 'lot_adj_1',
        hold_id: null,
        idempotency_key: 'admin-adjust:u1:k1',
        created_at: NOW - 30,
        revenue_vnd: 0,
      },
      {
        transaction_id: 'txn_ref_1',
        owner_id: 'u1',
        kind: 'refund',
        amount_microrc: -5000 * MICRORC,
        credits: -5000,
        lot_id: 'lot_pro_1',
        hold_id: null,
        idempotency_key: 'admin-adjust:u1:k2',
        created_at: NOW - 10,
        revenue_vnd: -50000,
      },
    ],
    [
      {
        lot_id: 'lot_adj_1',
        owner_id: 'u1',
        source_type: 'adjustment',
        granted_microrc: 500 * MICRORC,
        remaining_microrc: 500 * MICRORC,
        reserved_microrc: 0,
        granted_credits: 500,
        remaining_credits: 500,
        reserved_credits: 0,
        expires_at: NOW + 30 * 86400,
        campaign_id: null,
        created_at: NOW - 30,
        idempotency_key: 'k1',
        revenue_vnd: 0,
      },
    ],
    [],
    NOW,
  );
  assert.equal(txs[0].category, 'grant');
  assert.equal(txs[0].typeLabel, 'Manual adjustment');
  assert.equal(txs[0].statusLabel, 'Added');
  assert.equal(txs[1].category, 'grant');
  assert.equal(txs[1].typeLabel, 'Payment refund');
  assert.equal(txs[1].statusLabel, 'Adjusted');
  assert.equal(txs[1].revenueVnd, -50000);

  const pricingSrc = await readFile(new URL('../src/components/PricingPlans.tsx', import.meta.url), 'utf8');
  assert.equal(pricingSrc.includes('calculateCustomTopupVnd'), false);
  assert.equal(pricingSrc.includes('26_000'), false);
  assert.equal(pricingSrc.includes('26000'), false);
  assert.equal(pricingSrc.includes('pricing.rateNote'), false);

  const usageSrc = await readFile(new URL('../src/UsageDashboard.tsx', import.meta.url), 'utf8');
  assert.equal(usageSrc.includes('usage.ordersTitle'), false);
  assert.equal(usageSrc.includes('fetchPaymentOrders'), false);
  assert.equal(usageSrc.includes('role="tablist"'), true);
  assert.equal(usageSrc.includes('role="tabpanel"'), true);
  assert.equal(usageSrc.includes("activeTab === 'plans'"), true);
  assert.equal(usageSrc.includes("t('usage.lastSyncedData')"), true);

  const checkoutSrc = await readFile(new URL('../src/components/CheckoutModal.tsx', import.meta.url), 'utf8');
  const portalSrc = await readFile(new URL('../src/components/PaymentPortalView.tsx', import.meta.url), 'utf8');
  const benefitsSrc = await readFile(new URL('../src/components/PlanBenefitsPanel.tsx', import.meta.url), 'utf8');
  assert.equal(checkoutSrc.includes('PlanBenefitsPanel'), true);
  assert.equal(checkoutSrc.includes("stage === 'benefits'"), true);
  assert.equal(portalSrc.includes('PlanBenefitsPanel'), true);
  assert.equal(portalSrc.includes("stage === 'benefits'"), true);
  assert.equal(benefitsSrc.includes('pay.proceedToPay'), true);
  assert.equal(/\bRC\b/.test(benefitsSrc), false);

  const landingSrc = await readFile(new URL('../src/Landing.tsx', import.meta.url), 'utf8');
  assert.equal(landingSrc.includes('<AccountMenu'), true);
  assert.equal(landingSrc.includes('<UsageDashboard'), true);

  const accountMenuSrc = await readFile(new URL('../src/components/AccountMenu.tsx', import.meta.url), 'utf8');
  assert.equal(accountMenuSrc.includes('is-icon-only'), true);
  assert.equal(accountMenuSrc.includes('pl-acct-icon-btn'), true);
});
