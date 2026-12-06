import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  isAdminLocation,
  isWorkspaceLocation,
  parsePaymentCheckoutRoute,
  parsePaymentReturnRoute,
  paymentCheckoutTarget,
  productPaths,
  conversationTarget,
  safeWorkspaceReturn,
} from '../src/navigation.ts';
import { buildUrlSearch, readUrlState } from '../src/storage.ts';

test('conversation links reopen the chat in web and extension workspaces', () => {
  assert.equal(conversationTarget('https:', '/', 'chat_123'), '/workspace?chat=chat_123');
  assert.equal(conversationTarget('chrome-extension:', '/index.html', 'chat_123'), '/index.html?page=workspace&chat=chat_123');
});

test('home, workspace, and admin paths are distinct, and legacy paper/session URLs still open research', () => {
  assert.equal(isWorkspaceLocation('/', ''), false);
  assert.equal(isWorkspaceLocation('/workspace', ''), true);
  assert.equal(isAdminLocation('/admin', ''), true);
  assert.equal(isWorkspaceLocation('/admin', ''), false);
  assert.equal(isWorkspaceLocation('/', '?paper=1706.03762v7&chat=owned-chat'), true);
  assert.deepEqual(productPaths('https:', '/'), { home: '/', workspace: '/workspace', admin: '/admin' });
  assert.deepEqual(productPaths('chrome-extension:', '/workspace/index.html'), {
    home: '/workspace/index.html',
    workspace: '/workspace/index.html?page=workspace',
    admin: '/workspace/index.html?page=admin',
  });
  assert.equal(isWorkspaceLocation('/workspace/index.html', ''), false);
  assert.equal(isWorkspaceLocation('/workspace/index.html', '?page=workspace'), true);
  assert.equal(isAdminLocation('/workspace/index.html', '?page=admin'), true);
  assert.deepEqual(parsePaymentReturnRoute('/payment/success', '?orderCode=123456&orderId=ord_abc'), {
    kind: 'success',
    orderId: 'ord_abc',
    orderCode: 123456,
  });
  assert.deepEqual(parsePaymentReturnRoute('/payment/cancel', '?orderCode=789'), {
    kind: 'cancel',
    orderId: null,
    orderCode: 789,
  });
  assert.equal(parsePaymentReturnRoute('/workspace', '?orderCode=123'), null);
  assert.equal(isWorkspaceLocation('/payment/success', '?orderCode=123'), false);
});

test('workspace return never navigates to an external site or a different extension file', () => {
  for (const value of ['https://example.org', '//example.org', '/\\example.org', '/admin', '/workspace\n']) {
    assert.equal(safeWorkspaceReturn(value, 'https:', '/workspace'), '/workspace');
  }
  assert.equal(safeWorkspaceReturn('/workspace?paper=1706.03762v7&chat=owned', 'https:', '/workspace'), '/workspace?paper=1706.03762v7&chat=owned');
  assert.equal(safeWorkspaceReturn('/other.html?page=workspace', 'chrome-extension:', '/workspace/index.html?page=workspace'), '/workspace/index.html?page=workspace');
});

test('conversation and library links retain research context through URL serialization', () => {
  const state = { q: 'attention', fields: ['cs.CL'], sort: 'newest', dateFrom: '', dateTo: '',
    tab: 'history', view: 'list', paperId: '1706.03762v7', chatId: 'owned-conversation' };
  assert.deepEqual(readUrlState(buildUrlSearch(state)), state);
});

test('checkout portal routes resolve Pro and Max plans cleanly and Discover omits From arXiv pill', () => {
  assert.equal(paymentCheckoutTarget('https:', '/', 'pro'), '/checkout?plan=pro');
  assert.equal(paymentCheckoutTarget('https:', '/', 'max'), '/checkout?plan=max');
  assert.equal(paymentCheckoutTarget('chrome-extension:', '/workspace/index.html', 'max'), '/workspace/index.html?page=checkout&plan=max');
  assert.equal(parsePaymentCheckoutRoute('/checkout', '?plan=pro'), 'pro');
  assert.equal(parsePaymentCheckoutRoute('/checkout', '?plan=max'), 'max');
  assert.equal(parsePaymentCheckoutRoute('/workspace/index.html', '?page=checkout&plan=max'), 'max');
  assert.equal(isWorkspaceLocation('/checkout', '?plan=pro'), false);

  const appSource = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8');
  const landingSource = readFileSync(new URL('../src/Landing.tsx', import.meta.url), 'utf8');
  const usageSource = readFileSync(new URL('../src/UsageDashboard.tsx', import.meta.url), 'utf8');
  assert.equal(appSource.includes('PaymentPortalView'), true);
  assert.equal(appSource.includes('parsePaymentCheckoutRoute'), true);
  assert.equal(appSource.includes('cache-pill'), false);
  assert.equal(landingSource.includes('onUpgradePlan'), false);
  assert.equal(landingSource.includes('<PricingPlans'), false);
  assert.equal(landingSource.includes('id="pricing"'), false);
  assert.equal(usageSource.includes('<PricingPlans'), true);
  assert.equal(usageSource.includes('<CheckoutModal'), true);
});
