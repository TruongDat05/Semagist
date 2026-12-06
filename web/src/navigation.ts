/** Product routes keep both the standalone web app and packaged extension valid. */
export function productPaths(protocol: string, pathname: string) {
  return protocol === 'chrome-extension:'
    ? { home: pathname, workspace: pathname + '?page=workspace', admin: pathname + '?page=admin' }
    : { home: '/', workspace: '/workspace', admin: '/admin' };
}

/** Explicit Workspace navigation always lands on clean Discover instead of restoring prior tabs or papers. */
export function explicitWorkspaceTarget(protocol: string, pathname: string): string {
  return productPaths(protocol, pathname).workspace;
}


export function conversationTarget(protocol: string, pathname: string, chatId: string): string {
  const base = productPaths(protocol, pathname).workspace;
  const params = new URLSearchParams({ chat: chatId });
  return `${base}${base.includes('?') ? '&' : '?'}${params}`;
}

export function isAdminLocation(pathname: string, search: string): boolean {
  const params = new URLSearchParams(search);
  return pathname === '/admin' || pathname.startsWith('/admin/') || params.get('page') === 'admin';
}

export function parsePaymentReturnRoute(
  pathname: string,
  search: string,
): { kind: 'success' | 'cancel'; orderId: string | null; orderCode: number | null } | null {
  const clean = pathname.replace(/\/+$/, '');
  if (clean !== '/payment/success' && clean !== '/payment/cancel') return null;
  const params = new URLSearchParams(search);
  const rawOrderCode = params.get('orderCode') ?? params.get('order_code');
  const parsedCode = rawOrderCode && /^\d+$/.test(rawOrderCode.trim()) ? Number(rawOrderCode.trim()) : null;
  const orderId = params.get('orderId') ?? params.get('order_id');
  return {
    kind: clean === '/payment/success' ? 'success' : 'cancel',
    orderId: orderId ? orderId.trim() : null,
    orderCode: parsedCode !== null && Number.isSafeInteger(parsedCode) && parsedCode > 0 ? parsedCode : null,
  };
}

export type CheckoutPlanId = 'pro' | 'max';

export const PENDING_CHECKOUT_PLAN_KEY = 'semagist_pending_checkout_plan_v1';

export function paymentCheckoutTarget(
  protocol: string,
  pathname: string,
  plan: CheckoutPlanId,
): string {
  return protocol === 'chrome-extension:'
    ? `${pathname}?page=checkout&plan=${plan}`
    : `/checkout?plan=${plan}`;
}

export function parsePaymentCheckoutRoute(
  pathname: string,
  search: string,
): CheckoutPlanId | null {
  const clean = pathname.replace(/\/+$/, '') || '/';
  const params = new URLSearchParams(search);
  const isCheckout =
    clean === '/checkout' ||
    clean === '/payment/checkout' ||
    params.get('page') === 'checkout';
  if (!isCheckout) return null;
  const rawPlan = (params.get('plan') || 'pro').trim().toLowerCase();
  return rawPlan === 'max' ? 'max' : 'pro';
}

export function isWorkspaceLocation(pathname: string, search: string): boolean {
  if (
    isAdminLocation(pathname, search) ||
    parsePaymentReturnRoute(pathname, search) ||
    parsePaymentCheckoutRoute(pathname, search)
  ) {
    return false;
  }
  const params = new URLSearchParams(search);
  return (
    pathname === '/workspace' ||
    (pathname.startsWith('/workspace/') && !pathname.endsWith('index.html')) ||
    params.get('page') === 'workspace' ||
    params.has('paper') ||
    params.has('chat') ||
    params.has('tab') ||
    params.has('q')
  );
}

export function safeWorkspaceReturn(value: string | null, protocol: string, fallback: string): string {
  if (!value || !value.startsWith('/') || value.startsWith('//') || /[\\\r\n]/.test(value)) return fallback;
  const [pathname, search = ''] = value.split('?');
  if (protocol === 'chrome-extension:' && pathname !== fallback.split('?')[0]) return fallback;
  if (protocol !== 'chrome-extension:' && pathname !== '/workspace') return fallback;
  return isWorkspaceLocation(pathname, '?' + search) ? value : fallback;
}
