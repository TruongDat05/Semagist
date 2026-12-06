import { apiUrl } from './environment.ts';
import { getAccountToken, notifySessionExpired } from './account-api.ts';
import { fetchWithAdminReauth } from './admin-security.ts';

export class CreditsApiError extends Error {
  status: number;
  code?: string;
  detail: string;

  constructor(status: number, detail: string, code?: string) {
    super(detail);
    this.name = 'CreditsApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export interface RollingQuotaWindow {
  limit: number;
  used: number;
  held: number;
  remaining: number;
  reset_at: number | null;
  next_recovery_at: number | null;
  unlimited?: boolean;
}

export interface PublicPlanSpec {
  id: 'free' | 'pro' | 'max' | string;
  name: string;
  price_vnd: number;
  duration_days: number | null;
  credits: number;
  welcome_bonus: boolean;
  tokens_5h: number;
  tokens_7d: number;
  chat_token_limit?: number;
  notebook_limit?: number;
  auto_renew: boolean;
}

export interface PublicPlansResponse {
  plans: PublicPlanSpec[];
  auto_renew: boolean;
  payments_enabled: boolean;
  usd_to_vnd_rate?: number;
  credits_per_usd?: number;
}

export interface PlanSummary {
  plan: 'free' | 'pro' | 'max' | 'ultimate' | string;
  expires_at: number | null;
  unlimited?: boolean;
  pro_price_vnd?: number;
  pro_days?: number;
  pro_credits?: number;
  max_price_vnd?: number;
  max_days?: number;
  max_credits?: number;
  chat_token_limit?: number;
  plans?: PublicPlanSpec[];
  auto_renew?: boolean;
  payments_enabled?: boolean;
  usd_to_vnd_rate?: number;
  message?: string;
}

export interface PaymentOrder {
  order_id: string;
  order_code: number;
  owner_id: string;
  owner_email?: string;
  owner_name?: string;
  item_type: 'pro' | 'max' | string;
  plan_id: 'pro' | 'max' | string;
  amount_vnd: number;
  currency: string;
  credits_to_grant: number;
  duration_days: number;
  description: string;
  provider: string;
  payment_link_id: string | null;
  checkout_url: string;
  qr_code?: string;
  bin: string;
  account_number: string;
  account_name: string;
  status: 'pending' | 'processing' | 'paid' | 'expired' | 'cancelled' | 'failed' | 'amount_mismatch' | 'late_payment' | string;
  paid_amount_vnd: number;
  provider_status: string;
  provider_reference: string;
  transaction_datetime: string;
  idempotency_key: string;
  granted_lot_id: string | null;
  plan_expires_at: number | null;
  lot_expires_at: number | null;
  failure_reason: string;
  created_at: number;
  updated_at: number;
  expires_at: number;
  paid_at: number | null;
  fulfilled_at: number | null;
}

export interface PaymentWebhookLog {
  webhook_id: string;
  provider: string;
  order_code: number | null;
  payment_link_id: string;
  event_type: string;
  signature_valid: boolean;
  processing_status: string;
  http_status: number;
  code: string;
  desc: string;
  amount_vnd: number | null;
  currency: string;
  reference: string;
  raw_payload_json: string;
  error_message: string;
  received_at: number;
  processed_at: number | null;
}

export interface AdminPaymentStatus {
  provider: string;
  environment: string;
  payment_flag_enabled: boolean;
  payments_enabled: boolean;
  credentials_configured: boolean;
  client_id_configured: boolean;
  api_key_configured: boolean;
  checksum_key_configured: boolean;
  expiration_minutes: number;
  currency: string;
  webhook_path: string;
  webhook_url: string;
  return_url: string;
  cancel_url: string;
  https_webhook_ready: boolean;
  https_returns_ready: boolean;
  warnings: string[];
  orders_summary: {
    total_orders?: number;
    pending_orders?: number;
    paid_orders?: number;
    review_orders?: number;
    paid_revenue_vnd?: number;
  };
  last_webhook: {
    received_at: number;
    processing_status: string;
    signature_valid: number | boolean;
  } | null;
}

export interface CreditLot {
  lot_id: string;
  owner_id: string;
  source_type: 'welcome' | 'promo' | 'pro' | 'topup' | string;
  granted_microrc: number;
  remaining_microrc: number;
  reserved_microrc: number;
  granted_credits: number;
  remaining_credits: number;
  reserved_credits: number;
  expires_at: number | null;
  campaign_id: string | null;
  created_at: number;
  idempotency_key: string;
  revenue_vnd: number;
}

export interface CreditTransaction {
  transaction_id: string;
  owner_id: string;
  kind: string;
  amount_microrc: number;
  credits: number;
  lot_id: string | null;
  hold_id: string | null;
  idempotency_key: string;
  created_at: number;
  revenue_vnd: number;
}

export interface ActiveHoldSummary {
  hold_id: string;
  operation_key?: string;
  model?: string;
  reserved_microrc?: number;
  reserved_credits?: number;
  reserved_tokens?: number;
  status?: string;
  created_at?: number;
}

export interface ConversationCreditUsage {
  conversation_id: string;
  title?: string;
  paper_title?: string;
  can_open?: boolean;
  credits_used: number;
  debit_count?: number;
  last_used_at: number;
}

export interface AccountFeedbackReview {
  id: number;
  rating: number;
  comment: string;
  created_at: number;
}

export interface WalletSummary {
  balance_credits: number;
  available_credits: number;
  held_credits: number;
  is_unlimited?: boolean;
  rc_per_service_usd: number;
  plan: PlanSummary;
  quotas: {
    '5h': RollingQuotaWindow;
    '7d': RollingQuotaWindow;
  };
  lots: CreditLot[];
  transactions: CreditTransaction[];
  holds?: ActiveHoldSummary[];
  conversation_usage?: ConversationCreditUsage[];
}

export interface RedeemResult {
  campaign_id: string;
  credits: number;
  lot_id: string;
  expires_at?: number;
}

export interface AdminCreditSettings {
  pricing_multiplier: number;
  usd_to_vnd_rate?: number;
  credits_per_usd?: number;
  nominal_vnd_per_1k_credits?: number;
  estimated_api_cost_vnd_per_1k_credits?: number;
  free_tokens_5h: number;
  free_tokens_7d: number;
  pro_tokens_5h: number;
  pro_tokens_7d: number;
  max_tokens_5h: number;
  max_tokens_7d: number;
  max_active_holds_per_user: number;
  pro_price_vnd: number;
  pro_days: number;
  pro_credits: number;
  max_price_vnd: number;
  max_days: number;
  max_credits: number;
  topup_lifetime_days: number;
  signup_ip_limit: number;
  signup_window_seconds: number;
  disposable_domains: string[];
}

export interface BatchCampaignInput {
  name_prefix: string;
  code_prefix: string;
  count: number;
  reward_credits: number;
  credit_lifetime_days: number;
  max_redemptions: number;
  cost_budget_usd: number | null;
  expires_at: number | null;
  enabled: boolean;
  per_account_limit: number;
  audience: CampaignAudience;
  target_accounts: string[];
  stacking_group: string;
  stackable: boolean;
}

export interface AdjustCreditsInput {
  amount_credits: number;
  kind: 'adjustment' | 'refund' | 'revocation';
  reason: string;
  days?: number | null;
  revenue_vnd_delta: number;
  order_id?: string | null;
  revoke_plan?: boolean;
  idempotency_key: string;
}

export interface AdjustCreditsResult {
  owner_id: string;
  kind: string;
  amount_credits: number;
  revenue_vnd_delta: number;
  reason: string;
  order_id?: string | null;
  revoke_plan?: boolean;
  before_available_credits: number;
  after_available_credits: number;
  affected_lots: Array<{ lot_id: string; delta_credits: number }>;
}

export type CampaignAudience = 'all' | 'free' | 'pro' | 'max' | 'targeted';

export interface AdminCampaignInput {
  name: string;
  code: string | null;
  reward_credits: number;
  credit_lifetime_days: number;
  max_redemptions: number;
  budget_credits: number;
  cost_budget_usd: number | null;
  expires_at: number | null;
  enabled: boolean;
  per_account_limit: number;
  audience: CampaignAudience;
  target_accounts: string[];
  stacking_group: string;
  stackable: boolean;
}

export interface AdminCreditCampaign extends AdminCampaignInput {
  campaign_id: string;
  kind: 'welcome' | 'promo' | string;
  created_at: number;
  updated_at: number;
  redemptions: number;
  granted_credits: number;
  remaining_credits: number;
  used_credits: number;
  expired_credits?: number;
  actual_api_cost_usd?: number;
  actual_api_cost_vnd?: number;
  service_charge_usd?: number;
  estimated_api_cost_usd?: number;
  estimated_api_cost_vnd?: number;
  estimated_budget_cost_usd?: number;
  estimated_budget_cost_vnd?: number;
}

export interface AdminGrantInput {
  source_type: 'pro' | 'max' | 'topup';
  credits: number | null;
  days: number | null;
  expires_at: number | null;
  revenue_vnd: number;
  idempotency_key: string;
}

export interface AdminGrantResult {
  owner_id: string;
  lot_id: string;
  credits: number;
  source_type: 'pro' | 'max' | 'topup' | string;
  expires_at: number;
}

export interface AdminUserEntitlements {
  owner_id: string;
  plan: {
    owner_id: string;
    plan: string;
    expires_at: number | null;
    updated_at: number;
  } | null;
  lots: CreditLot[];
  transactions?: CreditTransaction[];
  wallet?: WalletSummary;
  holds?: ActiveHoldSummary[];
}

export interface ReconcileHoldInput {
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  verified_zero_cost: boolean;
  evidence_ref: string;
  reason: string;
  idempotency_key: string;
}

export interface ReconcileHoldResult {
  hold_id: string;
  owner_id: string;
  status: string;
  usage_status: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  verified_zero_cost: boolean;
  actual_cost_usd: number;
  service_charge_usd: number;
  credits_debited: number;
  uncollected_credits: number;
  evidence_ref: string;
  reason: string;
}

export interface RuntimePolicy {
  max_active_runs: number;
  max_runs_per_user: number;
  max_sse_per_user: number;
  sse_queue_size: number;
  sse_history_size: number;
}

export interface CachePolicy {
  ram_budget_bytes: number;
  ssd_budget_bytes: number;
  ttl_seconds: number;
}

export interface CacheMetrics extends CachePolicy {
  ram_bytes: number;
  ram_entries: number;
  hits: number;
  misses: number;
  ssd_bytes: number;
  artifacts: number;
}

export interface RuntimeResources {
  observed_at: number;
  platform: string;
  rss_bytes: number;
  available_ram_bytes: number;
  ssd_used_bytes: number;
  ssd_free_bytes: number;
  database_bytes: number;
  wal_bytes: number;
  active_runs: number;
  sse_connections: number;
}

export interface AdminOperationsState {
  runtime: RuntimePolicy;
  cache: CachePolicy;
  cache_metrics?: CacheMetrics;
  resources: RuntimeResources;
}

export interface CampaignFinanceBreakdown {
  campaign_id: string;
  name?: string;
  kind?: string;
  code?: string | null;
  redemptions?: number;
  granted_credits?: number;
  used_credits?: number;
  remaining_credits?: number;
  expired_credits?: number;
  actual_api_cost_usd: number;
  actual_api_cost_vnd?: number;
  service_charge_usd: number;
  estimated_api_cost_usd?: number;
  estimated_api_cost_vnd?: number;
  revenue_vnd?: number;
}

export interface AdminOperationsFinance {
  usd_to_vnd_rate?: number;
  pricing_multiplier?: number;
  credits_per_usd?: number;
  nominal_vnd_per_1k_credits?: number;
  estimated_api_cost_vnd_per_1k_credits?: number;
  actual_api_cost_usd: number;
  actual_api_cost_vnd?: number;
  provider_billed_cost_usd?: number;
  estimated_api_cost_usd?: number;
  estimated_usage_attempts?: number;
  estimated_cost_attempts?: number;
  unpriced_attempts?: number;
  total_attempts?: number;
  service_charge_usd: number;
  revenue_vnd: number;
  gross_revenue_vnd?: number;
  refunds_vnd?: number;
  payos_revenue_vnd?: number;
  manual_revenue_vnd?: number;
  gross_margin_vnd?: number;
  gross_margin_pct?: number | null;
  outstanding_credits?: number;
  outstanding_nominal_usd?: number;
  outstanding_estimated_api_cost_usd?: number;
  outstanding_estimated_api_cost_vnd?: number;
  outstanding_by_source?: Array<{
    source_type: string;
    remaining_credits: number;
    reserved_credits: number;
    nominal_usd: number;
    estimated_api_cost_usd: number;
    estimated_api_cost_vnd: number;
  }>;
  payment_orders_summary?: {
    total_orders?: number;
    paid_orders?: number;
    pending_orders?: number;
    review_orders?: number;
    paid_vnd?: number;
  };
  recent_transactions?: Array<CreditTransaction & { owner_email?: string | null }>;
  campaigns?: CampaignFinanceBreakdown[];
  breakdown?: Record<string, Array<Record<string, unknown>>>;
  error_logs?: Array<Record<string, unknown>>;
  uncertain_attempts?: Array<{
    hold_id: string;
    owner_id: string;
    model: string;
    reserved_cost_usd: number;
    created_at: number;
  }>;
  cost_note?: string;
}

async function parseError(res: Response): Promise<{ detail: string; code?: string }> {
  try {
    const body = (await res.json()) as { detail?: unknown; message?: unknown };
    if (typeof body?.detail === 'string' && body.detail.trim()) {
      return { detail: body.detail.trim() };
    }
    if (body?.detail && typeof body.detail === 'object' && !Array.isArray(body.detail)) {
      const obj = body.detail as { message?: unknown; code?: unknown };
      if (typeof obj.message === 'string' && obj.message.trim()) {
        return { detail: obj.message.trim(), code: typeof obj.code === 'string' ? obj.code : undefined };
      }
    }
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: unknown };
      if (typeof first?.msg === 'string' && first.msg.trim()) {
        return { detail: first.msg.replace(/^Value error,\s*/i, '').trim() };
      }
    }
    if (typeof body?.message === 'string' && body.message.trim()) {
      return { detail: body.message.trim() };
    }
  } catch {
    // Non-JSON response body.
  }
  return { detail: res.statusText ? `Request failed (${res.status} ${res.statusText})` : `Request failed (${res.status})` };
}

async function requestCredits<T>(
  path: string,
  options: RequestInit & { token?: string | null } = {},
): Promise<T> {
  const { token: explicitToken, headers, ...rest } = options;
  const authToken = explicitToken ?? (await getAccountToken());
  if (!authToken) {
    throw new CreditsApiError(401, 'Sign in to view your credits and usage.');
  }
  const res = await fetchWithAdminReauth(apiUrl(`/api/v1${path}`), {
    ...rest,
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${authToken}`,
      ...(rest.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(headers ?? {}),
    },
  }, authToken);
  if (!res.ok) {
    if (res.status === 401) {
      notifySessionExpired(authToken);
    }
    const { detail, code } = await parseError(res);
    throw new CreditsApiError(res.status, detail, code);
  }
  return (await res.json()) as T;
}

export function createIdempotencyKey(prefix = 'ui'): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') {
    return `${prefix}_${globalThis.crypto.randomUUID()}`;
  }
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
}

export async function fetchPublicPlans(signal?: AbortSignal): Promise<PublicPlansResponse> {
  const res = await fetch(apiUrl('/api/v1/credits/plans'), {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  });
  if (!res.ok) {
    const { detail, code } = await parseError(res);
    throw new CreditsApiError(res.status, detail, code);
  }
  return (await res.json()) as PublicPlansResponse;
}

export async function fetchPlanSummary(signal?: AbortSignal): Promise<PlanSummary> {
  return requestCredits<PlanSummary>('/credits/plan', { method: 'GET', signal });
}

export async function fetchWalletSummary(signal?: AbortSignal): Promise<WalletSummary> {
  const wallet = await requestCredits<WalletSummary>('/credits', { method: 'GET', signal });
  if (wallet.plan?.pro_price_vnd === undefined) {
    try {
      const plan = await requestCredits<PlanSummary>('/credits/plan', { method: 'GET', signal });
      return { ...wallet, plan: { ...plan, ...wallet.plan, pro_price_vnd: plan.pro_price_vnd, pro_days: plan.pro_days, pro_credits: plan.pro_credits, auto_renew: plan.auto_renew, payments_enabled: plan.payments_enabled, message: plan.message } };
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') throw err;
    }
  }
  return wallet;
}

export function redeemPromoCode(code: string, idempotencyKey: string): Promise<RedeemResult> {
  return requestCredits<RedeemResult>('/credits/redeem', {
    method: 'POST',
    body: JSON.stringify({ code: code.trim().toUpperCase(), idempotency_key: idempotencyKey }),
  });
}

export function fetchAdminCreditSettings(token: string, signal?: AbortSignal): Promise<AdminCreditSettings> {
  return requestCredits<AdminCreditSettings>('/admin/credits/settings', { method: 'GET', token, signal });
}

export function updateAdminCreditSettings(token: string, payload: AdminCreditSettings): Promise<AdminCreditSettings> {
  return requestCredits<AdminCreditSettings>('/admin/credits/settings', {
    method: 'PUT',
    token,
    body: JSON.stringify(payload),
  });
}

export function fetchAdminCampaigns(token: string, signal?: AbortSignal): Promise<{ items: AdminCreditCampaign[] }> {
  return requestCredits<{ items: AdminCreditCampaign[] }>('/admin/credits/campaigns', { method: 'GET', token, signal });
}

export function createAdminCampaign(token: string, payload: AdminCampaignInput): Promise<AdminCreditCampaign> {
  return requestCredits<AdminCreditCampaign>('/admin/credits/campaigns', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

export function updateAdminCampaign(
  token: string,
  campaignId: string,
  payload: AdminCampaignInput,
): Promise<AdminCreditCampaign> {
  return requestCredits<AdminCreditCampaign>(`/admin/credits/campaigns/${encodeURIComponent(campaignId)}`, {
    method: 'PUT',
    token,
    body: JSON.stringify(payload),
  });
}

export function deleteAdminCampaign(
  token: string,
  campaignId: string,
): Promise<{ status: string; campaign_id: string }> {
  return requestCredits<{ status: string; campaign_id: string }>(
    `/admin/credits/campaigns/${encodeURIComponent(campaignId)}`,
    {
      method: 'DELETE',
      token,
    },
  );
}

export function grantAdminUserEntitlement(
  token: string,
  ownerId: string,
  payload: AdminGrantInput,
): Promise<AdminGrantResult> {
  return requestCredits<AdminGrantResult>(`/admin/credits/users/${encodeURIComponent(ownerId)}/grant`, {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

export function fetchAdminUserEntitlements(
  token: string,
  ownerId: string,
  signal?: AbortSignal,
): Promise<AdminUserEntitlements> {
  return requestCredits<AdminUserEntitlements>(
    `/admin/credits/users/${encodeURIComponent(ownerId)}/entitlements`,
    { method: 'GET', token, signal },
  );
}

export function fetchAdminOperations(token: string, signal?: AbortSignal): Promise<AdminOperationsState> {
  return requestCredits<AdminOperationsState>('/admin/operations', { method: 'GET', token, signal });
}

export function updateAdminOperations(
  token: string,
  payload: { runtime?: Partial<RuntimePolicy>; cache?: Partial<CachePolicy> },
): Promise<AdminOperationsState> {
  return requestCredits<AdminOperationsState>('/admin/operations', {
    method: 'PUT',
    token,
    body: JSON.stringify(payload),
  });
}

export function fetchAdminOperationsFinance(token: string, signal?: AbortSignal): Promise<AdminOperationsFinance> {
  return requestCredits<AdminOperationsFinance>('/admin/operations/finance', { method: 'GET', token, signal });
}

export function reconcileAdminHold(
  token: string,
  holdId: string,
  payload: ReconcileHoldInput,
): Promise<ReconcileHoldResult> {
  return requestCredits<ReconcileHoldResult>(`/admin/credits/holds/${encodeURIComponent(holdId)}/reconcile`, {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

export function fetchMyAccountFeedback(signal?: AbortSignal): Promise<{ submitted: boolean; review: AccountFeedbackReview | null }> {
  return requestCredits<{ submitted: boolean; review: AccountFeedbackReview | null }>('/account/feedback', {
    signal,
  });
}

export function submitAccountFeedback(payload: {
  rating: number;
  comment: string;
  run_id?: string | null;
}): Promise<{ status: string; review?: AccountFeedbackReview }> {
  return requestCredits<{ status: string; review?: AccountFeedbackReview }>('/account/feedback', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

async function requestPaymentMutation(path: string, body: Record<string, string>): Promise<{ order: PaymentOrder }> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(new CreditsApiError(408,
        'The payment request took too long. Retry or check the order status before continuing.', 'payment_timeout'));
      controller.abort();
    }, 30000);
  });
  try {
    return await Promise.race([requestCredits<{ order: PaymentOrder }>(path, {
      method: 'POST', body: JSON.stringify(body), signal: controller.signal,
    }), deadline]);
  } finally {
    clearTimeout(timer);
  }
}

export function createPaymentOrder(planId: 'pro' | 'max', idempotencyKey: string): Promise<{ order: PaymentOrder }> {
  return requestPaymentMutation('/payments/orders', { plan_id: planId, idempotency_key: idempotencyKey });
}

export function fetchPaymentOrder(orderId: string, sync = true, signal?: AbortSignal): Promise<{ order: PaymentOrder }> {
  return requestCredits<{ order: PaymentOrder }>(
    `/payments/orders/${encodeURIComponent(orderId)}?sync=${sync ? 'true' : 'false'}`,
    { method: 'GET', signal },
  );
}

export function fetchPaymentOrderByCode(orderCode: number, sync = true, signal?: AbortSignal): Promise<{ order: PaymentOrder }> {
  return requestCredits<{ order: PaymentOrder }>(
    `/payments/orders/by-code/${encodeURIComponent(String(orderCode))}?sync=${sync ? 'true' : 'false'}`,
    { method: 'GET', signal },
  );
}

export function cancelPaymentOrder(orderId: string): Promise<{ order: PaymentOrder }> {
  return requestPaymentMutation(`/payments/orders/${encodeURIComponent(orderId)}/cancel`, {});
}

export function fetchAdminPaymentStatus(token: string, signal?: AbortSignal): Promise<AdminPaymentStatus> {
  return requestCredits<AdminPaymentStatus>('/admin/payments/status', { method: 'GET', token, signal });
}

export function confirmAdminPayosWebhook(
  token: string,
  webhookUrl?: string,
): Promise<{ webhook_url: string; response: unknown }> {
  return requestCredits<{ webhook_url: string; response: unknown }>('/admin/payments/confirm-webhook', {
    method: 'POST',
    token,
    body: JSON.stringify({ ...(webhookUrl ? { webhook_url: webhookUrl } : {}) }),
  });
}

export function fetchAdminPaymentOrders(
  token: string,
  status = 'all',
  signal?: AbortSignal,
): Promise<{ items: PaymentOrder[] }> {
  return requestCredits<{ items: PaymentOrder[] }>(
    `/admin/payments/orders?status=${encodeURIComponent(status)}&limit=200`,
    { method: 'GET', token, signal },
  );
}

export function fetchAdminPaymentWebhooks(token: string, signal?: AbortSignal): Promise<{ items: PaymentWebhookLog[] }> {
  return requestCredits<{ items: PaymentWebhookLog[] }>('/admin/payments/webhooks?limit=200', {
    method: 'GET',
    token,
    signal,
  });
}

export function reconcileAdminPaymentOrder(
  token: string,
  orderId: string,
  payload: {
    action: 'fulfill' | 'mark_cancelled' | 'mark_failed' | 'sync';
    paid_amount_vnd?: number;
    reason: string;
  },
): Promise<{ order: PaymentOrder; action: string }> {
  return requestCredits<{ order: PaymentOrder; action: string }>(
    `/admin/payments/orders/${encodeURIComponent(orderId)}/reconcile`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

export function createAdminCampaignBatch(
  token: string,
  payload: BatchCampaignInput,
): Promise<{ items: AdminCreditCampaign[]; count: number }> {
  return requestCredits<{ items: AdminCreditCampaign[]; count: number }>('/admin/credits/campaigns/batch', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

export function adjustAdminUserCredits(
  token: string,
  ownerId: string,
  payload: AdjustCreditsInput,
): Promise<AdjustCreditsResult> {
  return requestCredits<AdjustCreditsResult>(`/admin/credits/users/${encodeURIComponent(ownerId)}/adjust`, {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

export type OperationsExportKind = 'feedback' | 'transactions' | 'lots' | 'allocations' | 'audit' | 'payments' | 'webhooks';

export async function downloadOperationsExport(token: string, kind: OperationsExportKind): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/admin/operations/export/${encodeURIComponent(kind)}`), {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'text/csv',
    },
  });
  if (!res.ok) {
    const { detail, code } = await parseError(res);
    throw new CreditsApiError(res.status, detail, code);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `semagist_${kind}.csv`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return '0 B';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ['KiB', 'MiB', 'GiB', 'TiB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[unit]}`;
}

export function formatRc(value: number | null | undefined, locale?: string): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '0';
  const rounded = Math.abs(value) >= 100 ? Math.round(value * 100) / 100 : Math.round(value * 1000) / 1000;
  return rounded.toLocaleString(locale, { maximumFractionDigits: 3 });
}

export function formatUnixDateTime(epochSeconds: number | null | undefined, fallback = 'Never', locale?: string): string {
  if (!epochSeconds || !Number.isFinite(epochSeconds)) return fallback;
  return new Date(epochSeconds * 1000).toLocaleString(locale, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatRelativeCountdown(epochSeconds: number | null | undefined, locale?: string): string {
  if (!epochSeconds || !Number.isFinite(epochSeconds)) return '';
  const diffSec = Math.max(0, Math.round(epochSeconds - Date.now() / 1000));
  if (locale) {
    const unit = diffSec >= 86400 ? 'day' : diffSec >= 3600 ? 'hour' : 'minute';
    const divisor = unit === 'day' ? 86400 : unit === 'hour' ? 3600 : 60;
    return new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(
      diffSec === 0 ? 0 : Math.ceil(diffSec / divisor), unit,
    );
  }
  if (diffSec === 0) return 'now';
  const days = Math.floor(diffSec / 86400);
  const hours = Math.floor((diffSec % 86400) / 3600);
  const mins = Math.floor((diffSec % 3600) / 60);
  if (days > 0) return `in ${days}d ${hours}h`;
  if (hours > 0) return `in ${hours}h ${mins}m`;
  return `in ${Math.max(1, mins)}m`;
}
