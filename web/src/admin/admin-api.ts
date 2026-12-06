import { apiUrl } from '../environment.ts';
import { fetchWithAdminReauth } from '../admin-security.ts';
import { notifySessionExpired, type UserRole } from '../account-api.ts';

export class AdminApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'AdminApiError';
    this.status = status;
    this.detail = detail;
  }
}

export interface AdminBillingSettings {
  usd_to_vnd_rate: number;
  daily_budget_usd: number | null;
  monthly_budget_usd: number | null;
  alert_threshold_pct: number;
  enforce_hard_cap: boolean;
  updated_at: string;
  updated_by: string | null;
}

export interface AdminUserLimits {
  daily_agent_turns_limit: number | null;
  daily_new_indexes_limit: number | null;
  daily_semantic_retrievals_limit: number | null;
  daily_token_limit: number | null;
  monthly_token_limit: number | null;
  daily_cost_limit_usd: number | null;
  monthly_cost_limit_usd: number | null;
}

export interface AdminUserSummary {
  account_id: string;
  email: string;
  full_name: string;
  username?: string;
  phone: string;
  research_interests: string;
  verified: boolean;
  role: UserRole;
  is_active: boolean;
  must_change_password: boolean;
  has_password: boolean;
  registration_method: string;
  providers: string[];
  created_at: string;
  last_active_at: string;
  active_sessions: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  request_count: number;
  failed_count: number;
  cost_usd: number;
  cost_vnd: number;
  unpriced_requests: number;
  limits: AdminUserLimits;
}

export interface AdminModelMetrics {
  model: string;
  provider: string;
  request_count: number;
  failed_count: number;
  error_rate_pct: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  cost_usd: number;
  cost_vnd: number;
  unpriced_requests: number;
}

export interface AdminRequestLog {
  id: number;
  owner_id: string;
  email: string;
  full_name?: string;
  run_id: string | null;
  request_id: string | null;
  operation: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  latency_ms: number;
  cost_usd: number | null;
  cost_vnd: number | null;
  usd_to_vnd_rate?: number | null;
  pricing_snapshot_id?: string | null;
  usage_is_estimated: boolean;
  cost_is_estimated: boolean;
  status: string;
  error_type: string | null;
  created_at: string;
}

export interface AdminAlert {
  severity: 'warning' | 'critical';
  scope: string;
  account_id?: string;
  title: string;
  message: string;
  percent: number;
}

export interface AdminAuditEntry {
  id: number;
  actor_id: string;
  actor_email: string;
  action: string;
  target_id: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface AdminOverviewResponse {
  consumption: {
    scope: 'current' | 'all';
    provider: string;
    models: string[];
    operations: string[];
  };
  period: {
    range: string;
    date_from: string;
    date_to: string;
    days: number;
  };
  users: {
    total: number;
    verified: number;
    unverified: number;
    active_accounts: number;
    suspended_accounts: number;
    dau: number;
    wau: number;
    mau: number;
    online_users: number;
    active_sessions: number;
    new_registrations_in_range: number;
    new_registrations_today: number;
    registration_methods: Record<string, number>;
    growth_series: Array<{
      date: string;
      new_users: number;
      cumulative_users: number;
      active_users: number;
    }>;
  };
  tokens: {
    total_input_tokens: number;
    total_output_tokens: number;
    total_cached_tokens: number;
    total_reasoning_tokens: number;
    total_tokens: number;
    daily_tokens: number;
    weekly_tokens: number;
    monthly_tokens: number;
    request_count: number;
    success_count: number;
    failed_count: number;
    error_rate_pct: number;
    avg_latency_ms: number;
    p95_latency_ms: number;
    provider_reported_requests: number;
    estimated_usage_requests: number;
    by_model: AdminModelMetrics[];
    by_operation: AdminDistributionMetrics[];
    by_role: AdminDistributionMetrics[];
    by_user: Array<{
      account_id: string;
      email: string;
      full_name: string;
      username?: string;
      role: UserRole;
      request_count: number;
      failed_count: number;
      input_tokens: number;
      output_tokens: number;
      cached_tokens: number;
      reasoning_tokens: number;
      total_tokens: number;
      cost_usd: number;
      cost_vnd: number;
      avg_latency_ms: number;
      unpriced_requests: number;
    }>;
    daily_series: Array<{
      date: string;
      input_tokens: number;
      output_tokens: number;
      cached_tokens: number;
      reasoning_tokens: number;
      total_tokens: number;
      requests: number;
      failed_requests: number;
      cost_usd: number;
      cost_vnd: number;
    }>;
  };
  cost: {
    usd_to_vnd_rate: number;
    total_cost_usd: number;
    total_cost_vnd: number;
    daily_cost_usd: number;
    daily_cost_vnd: number;
    monthly_cost_usd: number;
    monthly_cost_vnd: number;
    avg_cost_per_request_usd: number;
    avg_cost_per_request_vnd: number;
    priced_requests: number;
    unpriced_requests: number;
    estimated_cost_requests: number;
    provider_billed_requests: number;
    pricing_disclaimer: string;
    billing: AdminBillingSettings;
    alerts: AdminAlert[];
  };
  audit_logs: AdminAuditEntry[];
  viewer: {
    account_id: string;
    email: string;
    role: UserRole;
  };
}

export interface AdminDistributionMetrics {
  label: string;
  request_count: number;
  total_tokens: number;
  cost_usd: number;
  cost_vnd: number;
  unpriced_requests: number;
  error_rate_pct: number;
}

export type ConsumptionFilters = {
  scope?: 'current' | 'all';
  model?: string;
  owner_id?: string;
  operation?: string;
};

export interface PricingSnapshot {
  snapshot_id: string;
  provider: string;
  model: string;
  aliases: string[];
  input_usd_per_1m: number;
  output_usd_per_1m: number;
  cached_input_usd_per_1m: number | null;
  reasoning_usd_per_1m: number | null;
  usd_to_vnd_rate: number;
  pricing_source: string;
  notes: string;
  effective_from: string;
  effective_to: string | null;
  is_active: boolean;
  created_by: string;
}

export interface PricingCatalogResponse {
  billing: AdminBillingSettings;
  active: PricingSnapshot[];
  history: PricingSnapshot[];
}

export interface LiveModelRate {
  model: string;
  canonical_slug: string;
  context_length: number | null;
  input_usd_per_1m: number;
  output_usd_per_1m: number;
}

export interface AdminUsageWindow {
  calls: number;
  unpriced_requests: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  cost_usd: number;
  cost_vnd: number;
}

export interface UserDetailResponse {
  user: AdminUserSummary;
  today_usage: AdminUsageWindow;
  month_usage: AdminUsageWindow;
  remaining_quotas: {
    new_indexes: number | null;
    agent_turns: number | null;
    semantic_retrievals: number | null;
  };
  recent_requests: AdminRequestLog[];
}

async function parseErrorDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown; message?: unknown };
    if (typeof body?.detail === 'string') return body.detail;
    if (body?.detail && typeof body.detail === 'object') {
      const msg = (body.detail as { message?: unknown }).message;
      if (typeof msg === 'string') return msg;
    }
    if (typeof body?.message === 'string') return body.message;
  } catch {
    // Fall back to status code.
  }
  return `Administrator request failed (${res.status}).`;
}

export async function adminRequest<T>(
  path: string,
  token: string,
  options: RequestInit = {},
): Promise<T> {
  const res = await fetchWithAdminReauth(apiUrl(`/api/v1/admin${path}`), {
    ...options,
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${token}`,
      ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(options.headers ?? {}),
    },
  }, token);
  if (!res.ok) {
    if (res.status === 401) {
      notifySessionExpired(token);
    }
    const message = await parseErrorDetail(res);
    const missingReportingRoute = res.status === 404 && message === 'Not Found' &&
      (/^\/(insights|records|cost-reference)(?:[?/]|$)/.test(path) || /^\/users\/[^/]+\/activity(?:[?]|$)/.test(path));
    const detail = missingReportingRoute
      ? 'This server has not loaded the reporting update. Restart the Semagist backend, then refresh this page.'
      : message;
    throw new AdminApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export function buildQueryString(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : '';
}

export function fetchAdminOverview(
  token: string,
  params: ConsumptionFilters & { range: string; date_from?: string; date_to?: string },
  signal?: AbortSignal,
): Promise<AdminOverviewResponse> {
  return adminRequest<AdminOverviewResponse>(
    `/overview${buildQueryString(params)}`,
    token, { signal },
  );
}

export function fetchAdminUsers(
  token: string,
  params: {
    q?: string;
    role?: string;
    status?: string;
    verified?: string;
    method?: string;
    sort?: string;
    page?: number;
    page_size?: number;
  },
  signal?: AbortSignal,
): Promise<{ items: AdminUserSummary[]; total: number; page: number; page_size: number }> {
  return adminRequest(`/users${buildQueryString(params)}`, token, { signal });
}

export function fetchAdminUserDetail(
  token: string,
  accountId: string,
  signal?: AbortSignal,
): Promise<UserDetailResponse> {
  return adminRequest(`/users/${encodeURIComponent(accountId)}`, token, { signal });
}

export function updateAdminUserStatus(
  token: string,
  accountId: string,
  payload: { is_active: boolean; reason?: string },
): Promise<{ account_id: string; is_active: boolean }> {
  return adminRequest(`/users/${encodeURIComponent(accountId)}/status`, token, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export function updateAdminUserRole(
  token: string,
  accountId: string,
  role: UserRole,
): Promise<{ account_id: string; role: UserRole }> {
  return adminRequest(`/users/${encodeURIComponent(accountId)}/role`, token, {
    method: 'PATCH',
    body: JSON.stringify({ role }),
  });
}

export function updateAdminUserProfile(
  token: string,
  accountId: string,
  payload: { full_name: string; username: string },
): Promise<{ account_id: string; full_name: string; username: string }> {
  return adminRequest(`/users/${encodeURIComponent(accountId)}/profile`, token, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export function updateAdminUserLimits(
  token: string,
  accountId: string,
  limits: AdminUserLimits,
): Promise<{ account_id: string; limits: AdminUserLimits }> {
  return adminRequest(`/users/${encodeURIComponent(accountId)}/limits`, token, {
    method: 'PUT',
    body: JSON.stringify(limits),
  });
}

export function fetchAdminRequests(
  token: string,
  params: ConsumptionFilters & {
    q?: string;
    status?: string;
    date_from?: string;
    date_to?: string;
    page?: number;
    page_size?: number;
  },
  signal?: AbortSignal,
): Promise<{ items: AdminRequestLog[]; total: number; page: number; page_size: number }> {
  return adminRequest(`/requests${buildQueryString(params)}`, token, { signal });
}

export function fetchAdminPricing(token: string, signal?: AbortSignal): Promise<PricingCatalogResponse> {
  return adminRequest('/pricing', token, { signal });
}

export function createAdminPricingSnapshot(
  token: string,
  payload: {
    provider: string;
    model: string;
    input_usd_per_1m: number;
    output_usd_per_1m: number;
    cached_input_usd_per_1m?: number | null;
    reasoning_usd_per_1m?: number | null;
    pricing_source?: string;
    notes?: string;
  },
): Promise<{ snapshot: PricingSnapshot; catalog: PricingCatalogResponse }> {
  return adminRequest('/pricing', token, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function syncAdminPricing(
  token: string,
  apply: boolean,
): Promise<{
  live_models: LiveModelRate[];
  applied: boolean;
  updated_models: string[];
  catalog: PricingCatalogResponse;
}> {
  return adminRequest('/pricing/sync', token, {
    method: 'POST',
    body: JSON.stringify({ apply }),
  });
}

export function updateAdminBudget(
  token: string,
  payload: {
    usd_to_vnd_rate: number;
    daily_budget_usd: number | null;
    monthly_budget_usd: number | null;
    alert_threshold_pct: number;
    enforce_hard_cap: boolean;
  },
): Promise<{ billing: AdminBillingSettings }> {
  return adminRequest('/budget', token, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export interface AdminFeedbackItem {
  id: number;
  owner_id: string;
  email: string;
  full_name: string;
  run_id: string | null;
  paper_id: string | null;
  paper_title: string;
  arxiv_id: string;
  question: string;
  answer_preview: string;
  vote: 'like' | 'dislike' | null;
  rating: number;
  comment: string;
  created_at: number;
  updated_at: number;
}

export interface AdminFeedbackResponse {
  summary: {
    total: number;
    likes: number;
    dislikes: number;
    like_rate_pct: number | null;
    total_users: number;
    voted_users: number;
  };
  total: number;
  limit: number;
  offset: number;
  items: AdminFeedbackItem[];
}

export function fetchAdminFeedback(
  token: string,
  params: { vote?: string; q?: string; answer_only?:string; limit?: number; offset?: number; range?:string;timezone?:string;date_from?:string;date_to?:string;model?:string },
  signal?: AbortSignal,
): Promise<AdminFeedbackResponse> {
  return adminRequest<AdminFeedbackResponse>(
    `/feedback${buildQueryString(params)}`,
    token,
    { signal },
  );
}

export interface AdminReviewItem {
  id: number;
  owner_id: string;
  email: string;
  full_name: string;
  rating: number;
  comment: string;
  created_at: number;
  updated_at: number;
}

export interface AdminReviewsResponse {
  summary: {
    average_rating: number;
    total_reviews: number;
    with_comment_count: number;
    star_counts: Record<'5' | '4' | '3' | '2' | '1', number>;
  };
  total: number;
  limit: number;
  offset: number;
  items: AdminReviewItem[];
}

export function fetchAdminReviews(
  token: string,
  params: { star?: number; has_comment?: boolean; q?: string; limit?: number; offset?: number },
  signal?: AbortSignal,
): Promise<AdminReviewsResponse> {
  return adminRequest<AdminReviewsResponse>(
    `/reviews${buildQueryString({
      star: params.star,
      has_comment: params.has_comment ? 'true' : undefined,
      q: params.q,
      limit: params.limit,
      offset: params.offset,
    })}`,
    token,
    { signal },
  );
}

export async function downloadAdminCsv(
  token: string,
  kind: 'users' | 'requests' | 'report' | 'records',
  params: Record<string, string | undefined | null>,
  format: 'csv' | 'json' = 'csv',
): Promise<void> {
  const res = await fetch(
    apiUrl(`/api/v1/admin/export/${kind}.${format}${buildQueryString(params)}`),
    {
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: format === 'json' ? 'application/json' : 'text/csv',
      },
    },
  );
  if (!res.ok) {
    throw new AdminApiError(res.status, await parseErrorDetail(res));
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `semagist_${kind}.${format}`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
