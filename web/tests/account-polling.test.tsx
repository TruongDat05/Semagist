/** Behavioral regressions: real components, controlled transport and clock. */
import React, { act, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { UsageDashboard } from '../src/UsageDashboard';
import { CheckoutModal } from '../src/components/CheckoutModal';
import { PaymentReturnView } from '../src/components/PaymentReturnView';
import { fetchUsageWallet } from '../src/usage-refresh';
import { createPaymentOrder, CreditsApiError, fetchPaymentOrder, redeemPromoCode, type PaymentOrder, type WalletSummary } from '../src/credits-api';
import { keepPaymentOrder } from '../src/usePaymentStatus';

vi.mock('../src/usage-refresh', async () => ({ ...await vi.importActual('../src/usage-refresh'), fetchUsageWallet: vi.fn() }));
vi.mock('../src/credits-api', async () => ({ ...await vi.importActual('../src/credits-api'), createPaymentOrder: vi.fn(), fetchPaymentOrder: vi.fn(), redeemPromoCode: vi.fn() }));
vi.mock('qrcode', () => ({ default: { toDataURL: async () => 'data:image/png;base64,fixture' } }));
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;
const quota = { limit: 200000, used: 20000, held: 0, remaining: 180000, reset_at: null, next_recovery_at: null };
const wallet = { balance_credits: 420, available_credits: 420, held_credits: 0, rc_per_service_usd: 1000,
  plan: { plan: 'free', expires_at: null, pro_price_vnd: 50000, plans: [] },
  quotas: { '5h': quota, '7d': quota }, lots: [], transactions: [], holds: [] } as WalletSummary;
const plan = { id: 'pro', name: 'Research Pro', price_vnd: 50000, credits: 5000, duration_days: 30, tokens_5h: 1000000, tokens_7d: 10000000, welcome_bonus: false, auto_renew: false };
const order = { order_id: 'fixture-order', order_code: 12345, plan_id: 'pro', status: 'pending', amount_vnd: 50000,
  credits_to_grant: 5000, duration_days: 30, expires_at: Date.now() / 1000 + 1800,
  description: 'Fixture payment', qr_code: 'fixture-qr', fulfilled_at: null } as PaymentOrder;
beforeEach(() => {
  vi.useFakeTimers(); vi.resetAllMocks();
  host = document.createElement('div'); document.body.append(host); root = createRoot(host);
  vi.mocked(fetchUsageWallet).mockImplementation(async () => structuredClone(wallet));
  vi.mocked(fetchPaymentOrder).mockImplementation(async () => ({ order: structuredClone(order) }));
});
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.useRealTimers(); });

it('recent activity displays a chat topic and opens that exact conversation', async () => {
  const open = vi.fn();
  vi.mocked(fetchUsageWallet).mockResolvedValue({ ...structuredClone(wallet), conversation_usage: [{
    conversation_id: 'chat_topic', title: 'Explaining self-attention', paper_title: 'Attention Is All You Need',
    can_open: true, credits_used: 14.426, last_used_at: 1796401560,
  }] } as WalletSummary);
  await act(async () => root.render(<UsageDashboard embedded onOpenConversation={open} />));
  const link = host.querySelector<HTMLAnchorElement>('a.usage-conv-row');
  expect(link?.textContent).toContain('Explaining self-attention');
  expect(link?.textContent).not.toContain('chat_topic');
  expect(link?.getAttribute('href')).toContain('chat=chat_topic');
  await act(async () => link!.click());
  expect(open).toHaveBeenCalledWith('chat_topic');
  expect(host.textContent).toContain('14.426');
});

it('recent activity remains a real navigation link without a parent callback', async () => {
  vi.mocked(fetchUsageWallet).mockResolvedValue({ ...structuredClone(wallet), conversation_usage: [{
    conversation_id: 'chat_fallback', title: 'Paper limitations', can_open: true, credits_used: 1, last_used_at: 1796401560,
  }] } as WalletSummary);
  await act(async () => root.render(<UsageDashboard embedded />));
  expect(host.querySelector<HTMLAnchorElement>('a.usage-conv-row')?.getAttribute('href')).toBe('/workspace?chat=chat_fallback');
});

it('unavailable conversations retain their debit without a broken chat link', async () => {
  vi.mocked(fetchUsageWallet).mockResolvedValue({ ...structuredClone(wallet), conversation_usage: [{
    conversation_id: 'deleted_chat_id', title: '', can_open: false, credits_used: 2, last_used_at: 1796401560,
  }] } as WalletSummary);
  await act(async () => root.render(<UsageDashboard embedded />));
  expect(host.querySelector('a.usage-conv-row')).toBeNull();
  expect(host.textContent).not.toContain('deleted_chat_id');
  expect(host.textContent).toContain('2');
});

it('one wallet load survives a parent rerender with an inline balance callback', async () => {
  let requests = 0;
  vi.mocked(fetchUsageWallet).mockImplementation(async () => {
    requests++;
    if (requests > 2) return new Promise(() => {});
    return structuredClone(wallet);
  });
  function Parent() {
    const [, setBalance] = useState<WalletSummary>();
    return <UsageDashboard embedded onBalanceChanged={next => setBalance(next)} />;
  }
  await act(async () => root.render(<Parent />));
  expect(requests).toBe(1);
  expect(host.querySelector('.usage-body')?.getAttribute('aria-busy')).toBe('false');
});

it('QR polling stays silent and never overlaps a slow status read', async () => {
  let finish!: (value: { order: PaymentOrder }) => void;
  vi.mocked(fetchPaymentOrder).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  await act(async () => root.render(<CheckoutModal plan={plan} initialOrder={order} onClose={vi.fn()} onPaid={vi.fn()} />));
  await act(async () => vi.advanceTimersByTimeAsync(3000));
  expect(fetchPaymentOrder).toHaveBeenCalledTimes(1);
  expect(host.textContent).not.toContain('Checking…');
  await act(async () => vi.advanceTimersByTimeAsync(6000));
  expect(fetchPaymentOrder).toHaveBeenCalledTimes(1);
  await act(async () => finish({ order: structuredClone(order) }));
});

it('payment return has a finite polling budget even when each response is a new pending object', async () => {
  await act(async () => root.render(<PaymentReturnView kind="success" orderId={order.order_id} orderCode={null}
    theme="light" onSelectTheme={vi.fn()} onOpenUsage={vi.fn()} onOpenWorkspace={vi.fn()} />));
  for (let n = 0; n < 12; n++) await act(async () => vi.advanceTimersByTimeAsync(3000));
  expect(fetchPaymentOrder.mock.calls.length).toBeLessThanOrEqual(7);
  expect(host.textContent).not.toContain('Payment confirmed');
});

it('unchanged background wallets preserve both content and balance notifications', async () => {
  const changed = vi.fn();
  await act(async () => root.render(<UsageDashboard embedded onBalanceChanged={changed} />));
  const before = host.textContent;
  await act(async () => vi.advanceTimersByTimeAsync(30000));
  expect(fetchUsageWallet).toHaveBeenCalledTimes(2);
  expect(changed).toHaveBeenCalledTimes(1);
  expect(host.textContent).toBe(before);
  expect(host.querySelector('.usage-body')?.getAttribute('aria-busy')).toBe('false');
});

it('a deadline unlocks manual checking, retains the QR and ignores a late paid response', async () => {
  let finish!: (value: { order: PaymentOrder }) => void;
  const paid = vi.fn();
  vi.mocked(fetchPaymentOrder).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  await act(async () => root.render(<CheckoutModal plan={plan} initialOrder={order} onClose={vi.fn()} onPaid={paid} />));
  await act(async () => vi.advanceTimersByTimeAsync(3000));
  const button = [...host.querySelectorAll('button')].find(button => button.textContent === 'Check status')!;
  await act(async () => button.click());
  expect(button.disabled).toBe(true);
  expect(fetchPaymentOrder).toHaveBeenCalledTimes(1);
  await act(async () => vi.advanceTimersByTimeAsync(15000));
  expect(button.disabled).toBe(false);
  expect(host.querySelector('img[src^="data:image/png"]')).not.toBeNull();
  await act(async () => finish({ order: { ...order, status: 'paid' } }));
  expect(paid).not.toHaveBeenCalled();
});

it('payment status work is aborted on unmount and late completion has no paid notification', async () => {
  const paid = vi.fn();
  let signal!: AbortSignal, finish!: (value: { order: PaymentOrder }) => void;
  vi.mocked(fetchPaymentOrder).mockImplementation((_id, _sync, readSignal) => {
    signal = readSignal!;
    return new Promise(resolve => { finish = resolve; });
  });
  await act(async () => root.render(<CheckoutModal plan={plan} initialOrder={order} onClose={vi.fn()} onPaid={paid} />));
  await act(async () => vi.advanceTimersByTimeAsync(3000));
  await act(async () => root.unmount());
  expect(signal.aborted).toBe(true);
  await act(async () => finish({ order: { ...order, status: 'paid' } }));
  await act(async () => vi.advanceTimersByTimeAsync(30000));
  expect(paid).not.toHaveBeenCalled();
  expect(fetchPaymentOrder).toHaveBeenCalledTimes(1);
});

it('a cancelled return permits manual backend verification without automatic polling', async () => {
  await act(async () => root.render(<PaymentReturnView kind="cancel" orderId={order.order_id} orderCode={null}
    theme="light" onSelectTheme={vi.fn()} onOpenUsage={vi.fn()} onOpenWorkspace={vi.fn()} />));
  await act(async () => vi.advanceTimersByTimeAsync(30000));
  expect(fetchPaymentOrder).toHaveBeenCalledTimes(1);
  vi.mocked(fetchPaymentOrder).mockResolvedValue({ order: { ...order, status: 'paid' } });
  await act(async () => [...host.querySelectorAll('button')].find(button => button.textContent === 'Check status')!.click());
  expect(fetchPaymentOrder).toHaveBeenCalledTimes(2);
  expect(host.querySelector('.state-title')?.textContent?.toLowerCase()).toContain('verified');
});

it('backend processing transitions do not reset the payment return polling budget', async () => {
  let reads = 0;
  vi.mocked(fetchPaymentOrder).mockImplementation(async () => ({ order: { ...order, status: ++reads > 3 ? 'processing' : 'pending' } }));
  await act(async () => root.render(<PaymentReturnView kind="success" orderId={order.order_id} orderCode={null}
    theme="light" onSelectTheme={vi.fn()} onOpenUsage={vi.fn()} onOpenWorkspace={vi.fn()} />));
  for (let n = 0; n < 15; n++) await act(async () => vi.advanceTimersByTimeAsync(3000));
  expect(reads).toBe(7);
});

it('stale pending responses cannot downgrade terminals, while backend reconciled payment is accepted', () => {
  const paid = { ...order, status: 'paid' };
  const expired = { ...order, status: 'expired' };
  expect(keepPaymentOrder(paid, order)).toBe(paid);
  expect(keepPaymentOrder(expired, order)).toBe(expired);
  expect(keepPaymentOrder(expired, paid)).toBe(paid);
  expect(keepPaymentOrder(order, structuredClone(order))).toBe(order);
});

it('gift redemption queues a fresh wallet read after an older background read', async () => {
  let finish!: (value: WalletSummary) => void;
  const updated = { ...wallet, available_credits: 520, balance_credits: 520 };
  vi.mocked(fetchUsageWallet).mockResolvedValueOnce(wallet)
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockResolvedValue(updated);
  vi.mocked(redeemPromoCode).mockResolvedValue({ campaign_id: 'gift', credits: 100, lot_id: 'gift-lot' });
  const changed = vi.fn();
  await act(async () => root.render(<UsageDashboard embedded initialAction="redeem" onBalanceChanged={changed} />));
  await act(async () => vi.advanceTimersByTimeAsync(30000));
  const input = host.querySelector<HTMLInputElement>('[data-redeem-dialog] input')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'RESEARCH-GIFT');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => host.querySelector('[data-redeem-dialog] form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(redeemPromoCode).toHaveBeenCalledTimes(1);
  await act(async () => finish(wallet));
  expect(fetchUsageWallet).toHaveBeenCalledTimes(3);
  expect(changed).toHaveBeenLastCalledWith(updated);
});

it('uncertain checkout retries reuse the idempotency key and reviewing benefits reuses the known order', async () => {
  vi.mocked(createPaymentOrder).mockRejectedValueOnce(new CreditsApiError(408, 'Payment request timeout', 'payment_timeout'))
    .mockResolvedValue({ order });
  await act(async () => root.render(<CheckoutModal plan={plan} onClose={vi.fn()} onPaid={vi.fn()} />));
  await act(async () => host.querySelector<HTMLButtonElement>('.pl-benefits-pay-btn')!.click());
  expect(createPaymentOrder).toHaveBeenCalledTimes(1);
  await act(async () => [...host.querySelectorAll('button')].find(button => button.textContent === 'Try Again')!.click());
  expect(createPaymentOrder).toHaveBeenCalledTimes(2);
  expect(vi.mocked(createPaymentOrder).mock.calls[1][1]).toBe(vi.mocked(createPaymentOrder).mock.calls[0][1]);
  await act(async () => [...host.querySelectorAll('button')].find(button => button.textContent === 'Back to plan benefits')!.click());
  await act(async () => host.querySelector<HTMLButtonElement>('.pl-benefits-pay-btn')!.click());
  expect(createPaymentOrder).toHaveBeenCalledTimes(2);
  expect(host.querySelector('.pl-checkout-qr-img')).not.toBeNull();
});
