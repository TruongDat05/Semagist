import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchPaymentOrder, fetchPaymentOrderByCode, type PaymentOrder } from './credits-api';

interface PaymentStatusOptions {
  orderId?: string | null;
  orderCode?: number | null;
  status?: string;
  enabled?: boolean;
  immediate?: boolean;
  poll?: boolean;
  maxAttempts?: number;
  onOrder: (order: PaymentOrder) => void;
  onError: (error: unknown | null) => void;
}

/** One cancellable status read at a time; background reads never toggle button feedback. */
export function usePaymentStatus({ orderId, orderCode, status, enabled = true,
  immediate = false, poll = true, maxAttempts = Infinity, onOrder, onError }: PaymentStatusOptions) {
  const [checking, setChecking] = useState(false);
  const callbacks = useRef({ onOrder, onError });
  callbacks.current = { onOrder, onError };
  const checkRef = useRef<() => Promise<void>>(async () => {});
  const budgetRef = useRef({ key: '', attempts: 0 });
  const refresh = useCallback(() => checkRef.current(), []);

  useEffect(() => {
    setChecking(false);
    if ((!orderId && !orderCode) || !enabled || (status && status !== 'pending' && status !== 'processing')) {
      checkRef.current = async () => {};
      return;
    }
    let disposed = false;
    let terminal = false;
    const key = orderId || `code:${orderCode}`;
    if (budgetRef.current.key !== key) budgetRef.current = { key, attempts: 0 };
    const budget = budgetRef.current;
    let failures = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    let inFlight: Promise<void> | null = null;

    const schedule = () => {
      clearTimeout(timer);
      if (disposed || terminal || !poll || document.hidden || budget.attempts >= maxAttempts) return;
      timer = setTimeout(() => { void check(false); }, Math.min(30000, 3000 * 2 ** failures));
    };
    const check = (manual: boolean): Promise<void> => {
      if (disposed || terminal) return Promise.resolve();
      if (manual) setChecking(true);
      if (inFlight) return inFlight;
      clearTimeout(timer);
      budget.attempts++;
      const current = new AbortController();
      controller = current;
      let deadline: ReturnType<typeof setTimeout>;
      const timeout = new Promise<never>((_, reject) => {
        deadline = setTimeout(() => {
          reject(new Error('Payment status request timed out'));
          current.abort();
        }, 15000);
        current.signal.addEventListener('abort', () => reject(new DOMException('Cancelled', 'AbortError')), { once: true });
      });
      const read = orderId ? fetchPaymentOrder(orderId, true, current.signal)
        : fetchPaymentOrderByCode(orderCode!, true, current.signal);
      inFlight = Promise.race([read, timeout]).then(({ order }) => {
        if (disposed || current.signal.aborted) return;
        failures = 0;
        terminal = order.status !== 'pending' && order.status !== 'processing';
        callbacks.current.onOrder(order);
        callbacks.current.onError(null);
      }).catch(error => {
        if (disposed) return;
        failures = Math.min(failures + 1, 4);
        callbacks.current.onError(error);
      }).finally(() => {
        clearTimeout(deadline);
        inFlight = null;
        if (disposed) return;
        setChecking(false);
        schedule();
      });
      return inFlight;
    };
    checkRef.current = () => check(true);
    const onVisibility = () => {
      clearTimeout(timer);
      const needsInitialRead = immediate && !status && budget.attempts === 0;
      if (!document.hidden && (poll || needsInitialRead) && budget.attempts < maxAttempts) void check(false);
    };
    document.addEventListener('visibilitychange', onVisibility);
    if (immediate && !status && !document.hidden) void check(false);
    else schedule();
    return () => {
      disposed = true;
      clearTimeout(timer);
      controller?.abort();
      document.removeEventListener('visibilitychange', onVisibility);
      checkRef.current = async () => {};
    };
  }, [orderId, orderCode, status, enabled, immediate, poll, maxAttempts]);

  return { checking, refresh };
}

/** Preserve React state when the backend returns the same order again. */
export function keepPaymentOrder(previous: PaymentOrder | null, next: PaymentOrder): PaymentOrder {
  if (previous?.order_id === next.order_id) {
    // A delayed pending read must never undo a confirmed terminal state.
    if (previous.status === 'paid' ||
      (previous.status !== 'pending' && previous.status !== 'processing' &&
        (next.status === 'pending' || next.status === 'processing'))) return previous;
    if (JSON.stringify(previous) === JSON.stringify(next)) return previous;
  }
  return next;
}
