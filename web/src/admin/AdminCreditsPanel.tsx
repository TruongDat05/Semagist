import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Check,
  CheckCircle2,
  Coins,
  Copy,
  Download,
  FileSpreadsheet,
  Info,
  Pencil,
  Plus,
  RefreshCw,
  Scale,
  Search,
  Server,
  ShieldAlert,
  Trash2,
  UserPlus,
  X,
} from 'lucide-react';
import {
  CreditsApiError,
  createAdminCampaign,
  createAdminCampaignBatch,
  createIdempotencyKey,
  deleteAdminCampaign,
  downloadOperationsExport,
  fetchAdminCampaigns,
  fetchAdminCreditSettings,
  fetchAdminOperations,
  fetchAdminOperationsFinance,
  fetchAdminPaymentOrders,
  fetchAdminPaymentStatus,
  fetchAdminPaymentWebhooks,
  fetchAdminUserEntitlements,
  formatBytes,
  formatRc,
  formatUnixDateTime,
  grantAdminUserEntitlement,
  reconcileAdminHold,
  updateAdminCampaign,
  updateAdminCreditSettings,
  updateAdminOperations,
  type AdminCreditCampaign,
  type AdminCreditSettings,
  type AdminOperationsFinance,
  type AdminOperationsState,
  type AdminPaymentStatus,
  type AdminUserEntitlements,
  type CampaignAudience,
  type OperationsExportKind,
  type PaymentOrder,
  type PaymentWebhookLog,
} from '../credits-api.ts';
import type { AdminAuditEntry } from './admin-api.ts';
import {
  formatCurrencyDisplay,
  formatMoneyInline,
  formatUsd,
  formatVnd,
  type CurrencyView,
} from './AdminCharts.tsx';
import { ArxivHealthPanel } from './ArxivHealthPanel';
import { AdminPaymentsPanel } from './AdminPaymentsPanel.tsx';
import { AdminPricingPanel } from './AdminPricingPanel.tsx';
import { useDialogFocusTrap } from './AdminUserDrawer.tsx';

export type AdminCreditsSection =
  | 'credits'
  | 'gift-codes'
  | 'plans'
  | 'health'
  | 'cache'
  | 'logs';

interface AdminCreditsPanelProps {
  token: string;
  currency: CurrencyView;
  usdToVndRate?: number;
  section?: AdminCreditsSection;
  users?: Array<{ account_id: string; email: string; full_name?: string }>;
  auditLogs?: AdminAuditEntry[];
  onExportUsersCsv?: () => Promise<void>;
  onExportRequestsCsv?: () => Promise<void>;
  onUpdated: () => void;
}

function toDatetimeLocalValue(epochSeconds: number | null | undefined): string {
  if (!epochSeconds || !Number.isFinite(epochSeconds)) return '';
  const d = new Date(epochSeconds * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fromDatetimeLocalValue(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const ms = Date.parse(trimmed);
  return Number.isFinite(ms) ? ms / 1000 : null;
}

function blankCampaignForm() {
  return {
    name: '',
    code: '',
    reward_credits: '5000',
    credit_lifetime_days: '30',
    max_redemptions: '50',
    budget_credits: '250000',
    cost_budget_usd: '',
    expires_at: '',
    enabled: true,
    per_account_limit: '1',
    audience: 'all' as CampaignAudience,
    target_accounts: '',
    stacking_group: '',
    stackable: true,
  };
}

type CampaignFormState = ReturnType<typeof blankCampaignForm>;
type CampaignFieldErrors = Partial<Record<'name' | 'code' | 'target_accounts', string>>;

/** Live cost preview: converts RC into face value and estimated API cost (USD + VND). */
const GiftCostPreview: React.FC<{
  rewardCredits: string;
  maxRedemptions: string;
  multiplier: number;
  usdToVnd: number;
}> = ({ rewardCredits, maxRedemptions, multiplier, usdToVnd }) => {
  const rc = Math.max(0, Number(rewardCredits) || 0);
  const redemptions = Math.max(0, Math.round(Number(maxRedemptions) || 0));
  const mult = Math.max(1, multiplier || 1);
  const faceUsd = rc / 1000;
  const costUsd = faceUsd / mult;
  const row = (usd: number) => `${formatUsd(usd)} · ${formatVnd(usd * usdToVnd)}`;
  return (
    <div className="admin-banner is-info admin-cost-preview" role="status" style={{ gridColumn: '1 / -1' }}>
      <div className="admin-banner-copy">
        <strong>Ước tính giá vốn API cho {rc.toLocaleString()} RC / lượt đổi</strong>
        <span>Giá trị danh nghĩa (giá bán): {row(faceUsd)}</span>
        <span>Giá vốn API ước tính (≈ danh nghĩa ÷ {mult}): <strong>{row(costUsd)}</strong></span>
        {redemptions > 0 ? (
          <span>
            Tối đa {redemptions.toLocaleString()} lượt: vốn tối đa ≈ <strong>{row(costUsd * redemptions)}</strong>
            {' '}(danh nghĩa {row(faceUsd * redemptions)})
          </span>
        ) : (
          <span>Không giới hạn lượt đổi — nên đặt Cost Budget USD để chặn chi phí.</span>
        )}
        <span className="admin-hint">1.000 RC = $1 danh nghĩa · tỷ giá {Math.round(usdToVnd).toLocaleString()} ₫/USD. Chi phí thật chỉ phát sinh khi người dùng tiêu RC.</span>
      </div>
    </div>
  );
};

const CampaignDrawer: React.FC<{
  editingCampaignId: string | null;
  editingKind: string;
  form: CampaignFormState;
  setForm: React.Dispatch<React.SetStateAction<CampaignFormState>>;
  drawerError: string | null;
  fieldErrors: CampaignFieldErrors;
  busy: string | null;
  pricingMultiplier: number;
  usdToVnd: number;
  onSubmit: (e: React.FormEvent) => void;
  onClose: () => void;
}> = ({ editingCampaignId, editingKind, form, setForm, drawerError, fieldErrors, busy, pricingMultiplier, usdToVnd, onSubmit, onClose }) => {
  const titleId = useId();
  const errorId = useId();
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  useDialogFocusTrap(true, onClose, closeBtnRef);
  const isWelcome = Boolean(editingCampaignId && editingKind === 'welcome');

  useEffect(() => {
    if (drawerError) {
      errorRef.current?.focus();
    }
  }, [drawerError]);

  return (
    <div className="admin-drawer-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside className="admin-drawer" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <div className="admin-drawer-head">
          <div>
            <p className="admin-eyebrow">{editingCampaignId ? 'Edit Campaign' : 'New Campaign'}</p>
            <h2 id={titleId} className="admin-drawer-title">
              {editingCampaignId ? `Edit ${editingKind === 'welcome' ? 'Welcome' : 'Promo'} Campaign` : 'Create Promo Campaign'}
            </h2>
            <p className="admin-drawer-sub">
              Configure gift codes, RC reward, redemption limits, expiry, audience, and stacking rules.
            </p>
          </div>
          <button ref={closeBtnRef} type="button" className="icon-btn" onClick={onClose} aria-label="Close campaign drawer">
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        {drawerError && (
          <div
            id={errorId}
            ref={errorRef}
            className="admin-banner is-danger"
            role="alert"
            aria-live="assertive"
            tabIndex={-1}
          >
            <ShieldAlert size={16} aria-hidden="true" />
            <div className="admin-banner-copy">
              <span>{drawerError}</span>
            </div>
          </div>
        )}

        <form className="admin-drawer-body" noValidate onSubmit={onSubmit}>
          <div className="admin-limits-grid">
            <label>
              <span>Campaign Name</span>
              <input
                type="text"
                maxLength={120}
                value={form.name}
                aria-invalid={Boolean(fieldErrors.name) || undefined}
                aria-describedby={drawerError ? errorId : undefined}
                onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Gift Code {isWelcome ? '(welcome · auto)' : ''}</span>
              <input
                type="text"
                maxLength={64}
                disabled={isWelcome}
                placeholder="SPRING2026"
                value={form.code}
                aria-invalid={Boolean(fieldErrors.code) || undefined}
                aria-describedby={drawerError ? errorId : undefined}
                onChange={(e) => setForm((p) => ({ ...p, code: e.target.value.toUpperCase() }))}
                required={!isWelcome}
              />
            </label>
            <label>
              <span>Reward Credits (RC)</span>
              <input
                type="number"
                min="1"
                value={form.reward_credits}
                onChange={(e) => setForm((p) => ({ ...p, reward_credits: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Credit Lifetime (days)</span>
              <input
                type="number"
                min="1"
                max="3650"
                value={form.credit_lifetime_days}
                onChange={(e) => setForm((p) => ({ ...p, credit_lifetime_days: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Max Redemptions</span>
              <input
                type="number"
                min="0"
                value={form.max_redemptions}
                onChange={(e) => setForm((p) => ({ ...p, max_redemptions: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Budget Credits (RC)</span>
              <input
                type="number"
                min="0"
                value={form.budget_credits}
                onChange={(e) => setForm((p) => ({ ...p, budget_credits: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Cost Budget USD (optional)</span>
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder="No cap"
                value={form.cost_budget_usd}
                onChange={(e) => setForm((p) => ({ ...p, cost_budget_usd: e.target.value }))}
              />
            </label>
            <GiftCostPreview
              rewardCredits={form.reward_credits}
              maxRedemptions={form.max_redemptions}
              multiplier={pricingMultiplier}
              usdToVnd={usdToVnd}
            />
            <label>
              <span>Campaign Expires At (optional)</span>
              <input
                type="datetime-local"
                value={form.expires_at}
                onChange={(e) => setForm((p) => ({ ...p, expires_at: e.target.value }))}
              />
            </label>
            <label>
              <span>Per-Account Limit</span>
              <input
                type="number"
                min="1"
                max="1000"
                value={form.per_account_limit}
                onChange={(e) => setForm((p) => ({ ...p, per_account_limit: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Audience</span>
              <select
                value={form.audience}
                onChange={(e) => setForm((p) => ({ ...p, audience: e.target.value as CampaignAudience }))}
              >
                <option value="all">All verified</option>
                <option value="free">Free accounts only</option>
                <option value="pro">Research Pro / Max</option>
                <option value="max">Research Max only</option>
                <option value="targeted">Targeted accounts</option>
              </select>
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Stacking Group (optional)</span>
              <input
                type="text"
                maxLength={64}
                placeholder="e.g. spring-promo"
                value={form.stacking_group}
                onChange={(e) => setForm((p) => ({ ...p, stacking_group: e.target.value }))}
              />
            </label>
            {form.audience === 'targeted' && (
              <label style={{ gridColumn: '1 / -1' }}>
                <span>Target Account IDs (comma or newline separated)</span>
                <input
                  type="text"
                  value={form.target_accounts}
                  aria-invalid={Boolean(fieldErrors.target_accounts) || undefined}
                  aria-describedby={drawerError ? errorId : undefined}
                  onChange={(e) => setForm((p) => ({ ...p, target_accounts: e.target.value }))}
                  required
                />
              </label>
            )}
          </div>

          <div className="admin-form-actions">
            <label className="admin-checkbox-row">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => setForm((p) => ({ ...p, enabled: e.target.checked }))}
              />
              <span>Enabled</span>
            </label>
            <label className="admin-checkbox-row">
              <input
                type="checkbox"
                checked={form.stackable}
                onChange={(e) => setForm((p) => ({ ...p, stackable: e.target.checked }))}
              />
              <span>Stackable</span>
            </label>
          </div>

          <div className="admin-drawer-footer">
            <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              {busy === 'campaign' ? 'Saving…' : editingCampaignId ? 'Update campaign' : 'Create campaign'}
            </button>
          </div>
        </form>
      </aside>
    </div>
  );
};

export const AdminCreditsPanel: React.FC<AdminCreditsPanelProps> = ({
  token,
  currency,
  usdToVndRate = 25400,
  section = 'credits',
  users = [],
  auditLogs = [],
  onExportUsersCsv,
  onExportRequestsCsv,
  onUpdated,
}) => {
  const [plansSubTab, setPlansSubTab] = useState<'tiers' | 'models'>('tiers');
  const [settings, setSettings] = useState<AdminCreditSettings | null>(null);
  const [disposableText, setDisposableText] = useState('');
  const [campaigns, setCampaigns] = useState<AdminCreditCampaign[]>([]);
  const [operations, setOperations] = useState<AdminOperationsState | null>(null);
  const [finance, setFinance] = useState<AdminOperationsFinance | null>(null);
  const [paymentStatus, setPaymentStatus] = useState<AdminPaymentStatus | null>(null);
  const [paymentOrders, setPaymentOrders] = useState<PaymentOrder[]>([]);
  const [webhookLogs, setWebhookLogs] = useState<PaymentWebhookLog[]>([]);

  const [batchOpen, setBatchOpen] = useState(false);
  const [batchForm, setBatchForm] = useState({
    name_prefix: 'Early Access',
    code_prefix: 'EARLY-',
    count: '5',
    reward_credits: '2000',
    credit_lifetime_days: '30',
    max_redemptions: '1',
    expires_at: '',
    audience: 'all' as CampaignAudience,
    stacking_group: 'early_access',
    stackable: true,
    enabled: true,
  });
  const [batchCreatedCodes, setBatchCreatedCodes] = useState<string[]>([]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [staleAt, setStaleAt] = useState<string | null>(null);

  // Campaign drawer state
  const [campaignDrawerOpen, setCampaignDrawerOpen] = useState(false);
  const [editingCampaignId, setEditingCampaignId] = useState<string | null>(null);
  const [editingKind, setEditingKind] = useState<'welcome' | 'promo' | string>('promo');
  const [campaignForm, setCampaignForm] = useState(blankCampaignForm);
  const [campaignDrawerError, setCampaignDrawerError] = useState<string | null>(null);
  const [campaignFieldErrors, setCampaignFieldErrors] = useState<CampaignFieldErrors>({});
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [giftSearch, setGiftSearch] = useState('');
  const [copiedCodeId, setCopiedCodeId] = useState<string | null>(null);

  // Manual user grant + entitlements inspection
  const [grantForm, setGrantForm] = useState({
    owner_id: '',
    source_type: 'pro' as 'pro' | 'max' | 'topup',
    credits: '',
    days: '30',
    expires_at: '',
    revenue_vnd: '50000',
    idempotency_key: createIdempotencyKey('grant'),
  });
  const [inspectedUser, setInspectedUser] = useState<AdminUserEntitlements | null>(null);
  const [breakdownDim, setBreakdownDim] = useState<'model' | 'owner_id' | 'run_id'>('model');

  // Runtime & Cache draft
  const [runtimeDraft, setRuntimeDraft] = useState({
    max_active_runs: '8',
    max_runs_per_user: '2',
    max_sse_per_user: '4',
    sse_queue_size: '128',
    sse_history_size: '256',
  });
  const [cacheDraft, setCacheDraft] = useState({
    ram_budget_mb: '2048',
    ssd_budget_mb: '30720',
    ttl_seconds: '604800',
  });

  // Uncertain hold reconciliation
  const [reconcileForm, setReconcileForm] = useState({
    hold_id: '',
    input_tokens: '0',
    output_tokens: '0',
    cached_tokens: '0',
    reasoning_tokens: '0',
    verified_zero_cost: false,
    evidence_ref: '',
    reason: '',
    idempotency_key: createIdempotencyKey('reconcile'),
  });

  // Audit filter
  const [auditSearch, setAuditSearch] = useState('');

  const loadAll = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [cfg, campRes, ops, fin, payStat, payOrders, payHooks] = await Promise.all([
        fetchAdminCreditSettings(token, signal),
        fetchAdminCampaigns(token, signal),
        fetchAdminOperations(token, signal),
        fetchAdminOperationsFinance(token, signal),
        fetchAdminPaymentStatus(token, signal).catch(() => null),
        fetchAdminPaymentOrders(token, 'all', signal).catch(() => ({ items: [] as PaymentOrder[] })),
        fetchAdminPaymentWebhooks(token, signal).catch(() => ({ items: [] as PaymentWebhookLog[] })),
      ]);
      if (signal?.aborted) return;
      setSettings(cfg);
      setDisposableText(cfg.disposable_domains.join(', '));
      setCampaigns(campRes.items);
      setOperations(ops);
      setFinance(fin);
      setPaymentStatus(payStat);
      setPaymentOrders(payOrders.items ?? []);
      setWebhookLogs(payHooks.items ?? []);
      setStaleAt(null);
      setRuntimeDraft({
        max_active_runs: String(ops.runtime.max_active_runs),
        max_runs_per_user: String(ops.runtime.max_runs_per_user),
        max_sse_per_user: String(ops.runtime.max_sse_per_user),
        sse_queue_size: String(ops.runtime.sse_queue_size),
        sse_history_size: String(ops.runtime.sse_history_size),
      });
      setCacheDraft({
        ram_budget_mb: String(Math.round(ops.cache.ram_budget_bytes / (1024 * 1024))),
        ssd_budget_mb: String(Math.round(ops.cache.ssd_budget_bytes / (1024 * 1024))),
        ttl_seconds: String(ops.cache.ttl_seconds),
      });
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to load credits and operations.');
      setStaleAt((prev) => prev ?? new Date().toISOString().slice(11, 19) + ' UTC');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    const controller = new AbortController();
    void loadAll(controller.signal);
    return () => controller.abort();
  }, [loadAll]);

  const handleSaveSettings = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!settings) return;
    setBusy('settings');
    setError(null);
    setNotice(null);
    try {
      const domains = disposableText
        .split(/[\n,]+/)
        .map((d) => d.trim().toLowerCase())
        .filter(Boolean);
      const saved = await updateAdminCreditSettings(token, {
        pricing_multiplier: Number(settings.pricing_multiplier),
        ...(settings.usd_to_vnd_rate ? { usd_to_vnd_rate: Number(settings.usd_to_vnd_rate) } : {}),
        free_tokens_5h: Math.round(Number(settings.free_tokens_5h)),
        free_tokens_7d: Math.round(Number(settings.free_tokens_7d)),
        pro_tokens_5h: Math.round(Number(settings.pro_tokens_5h)),
        pro_tokens_7d: Math.round(Number(settings.pro_tokens_7d)),
        max_tokens_5h: Math.round(Number(settings.max_tokens_5h)),
        max_tokens_7d: Math.round(Number(settings.max_tokens_7d)),
        max_active_holds_per_user: Math.round(Number(settings.max_active_holds_per_user)),
        pro_price_vnd: Math.round(Number(settings.pro_price_vnd)),
        pro_days: Math.round(Number(settings.pro_days)),
        pro_credits: Math.round(Number(settings.pro_credits)),
        max_price_vnd: Math.round(Number(settings.max_price_vnd)),
        max_days: Math.round(Number(settings.max_days)),
        max_credits: Math.round(Number(settings.max_credits)),
        topup_lifetime_days: Math.round(Number(settings.topup_lifetime_days)),
        signup_ip_limit: Math.round(Number(settings.signup_ip_limit)),
        signup_window_seconds: Math.round(Number(settings.signup_window_seconds)),
        disposable_domains: domains,
      });
      setSettings(saved);
      setDisposableText(saved.disposable_domains.join(', '));
      setNotice('Credit, quota, and entitlement settings updated.');
      onUpdated();
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to save credit settings.');
    } finally {
      setBusy(null);
    }
  };

  const openCreateCampaign = () => {
    setEditingCampaignId(null);
    setEditingKind('promo');
    setCampaignForm(blankCampaignForm());
    setCampaignDrawerError(null);
    setCampaignFieldErrors({});
    setCampaignDrawerOpen(true);
  };

  const openEditCampaign = (full: AdminCreditCampaign) => {
    setEditingCampaignId(full.campaign_id);
    setEditingKind(full.kind);
    setCampaignForm({
      name: full.name,
      code: full.code ?? '',
      reward_credits: String(full.reward_credits),
      credit_lifetime_days: String(full.credit_lifetime_days),
      max_redemptions: String(full.max_redemptions),
      budget_credits: String(full.budget_credits),
      cost_budget_usd: full.cost_budget_usd !== null ? String(full.cost_budget_usd) : '',
      expires_at: toDatetimeLocalValue(full.expires_at),
      enabled: full.enabled,
      per_account_limit: String(full.per_account_limit),
      audience: full.audience,
      target_accounts: full.target_accounts.join(', '),
      stacking_group: full.stacking_group,
      stackable: full.stackable,
    });
    setCampaignDrawerError(null);
    setCampaignFieldErrors({});
    setCampaignDrawerOpen(true);
  };

  const closeCampaignDrawer = useCallback(() => {
    setCampaignDrawerOpen(false);
    setCampaignDrawerError(null);
    setCampaignFieldErrors({});
  }, []);

  const handleSaveCampaign = async (event: React.FormEvent) => {
    event.preventDefault();
    const isWelcome = editingCampaignId !== null && editingKind === 'welcome';
    const targetAccounts = campaignForm.target_accounts
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const fieldErrors: CampaignFieldErrors = {};
    if (!campaignForm.name.trim()) fieldErrors.name = 'Enter a campaign name.';
    if (!isWelcome && !campaignForm.code.trim()) fieldErrors.code = 'Enter a gift code.';
    if (campaignForm.audience === 'targeted' && targetAccounts.length === 0) {
      fieldErrors.target_accounts = 'Select at least one target account.';
    }
    const firstError = fieldErrors.name || fieldErrors.code || fieldErrors.target_accounts;
    if (firstError) {
      setCampaignFieldErrors(fieldErrors);
      setCampaignDrawerError(firstError);
      return;
    }

    setBusy('campaign');
    setError(null);
    setCampaignDrawerError(null);
    setCampaignFieldErrors({});
    setNotice(null);
    try {
      const payload = {
        name: campaignForm.name.trim(),
        code: isWelcome ? null : (campaignForm.code.trim().toUpperCase() || null),
        reward_credits: Number(campaignForm.reward_credits),
        credit_lifetime_days: Number(campaignForm.credit_lifetime_days),
        max_redemptions: Number(campaignForm.max_redemptions),
        budget_credits: Number(campaignForm.budget_credits),
        cost_budget_usd: campaignForm.cost_budget_usd.trim() ? Number(campaignForm.cost_budget_usd) : null,
        expires_at: fromDatetimeLocalValue(campaignForm.expires_at),
        enabled: campaignForm.enabled,
        per_account_limit: Number(campaignForm.per_account_limit),
        audience: campaignForm.audience,
        target_accounts: campaignForm.audience === 'targeted' ? targetAccounts : [],
        stacking_group: campaignForm.stacking_group.trim(),
        stackable: campaignForm.stackable,
      };
      const saved = editingCampaignId
        ? await updateAdminCampaign(token, editingCampaignId, payload)
        : await createAdminCampaign(token, payload);
      setNotice(`Campaign "${saved.name}" saved.`);
      setCampaignDrawerOpen(false);
      setCampaignDrawerError(null);
      setCampaignFieldErrors({});
      setEditingCampaignId(null);
      setEditingKind('promo');
      setCampaignForm(blankCampaignForm());
      await loadAll();
      onUpdated();
    } catch (err) {
      setCampaignDrawerError(err instanceof CreditsApiError ? err.detail : 'Unable to save campaign.');
    } finally {
      setBusy(null);
    }
  };

  const handleBatchCreate = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy('batch');
    setError(null);
    setNotice(null);
    try {
      const res = await createAdminCampaignBatch(token, {
        name_prefix: batchForm.name_prefix.trim() || 'Promo',
        code_prefix: batchForm.code_prefix.trim().toUpperCase() || 'PL-',
        count: Math.max(1, Math.min(500, Math.round(Number(batchForm.count) || 1))),
        reward_credits: Math.max(1, Math.round(Number(batchForm.reward_credits) || 2000)),
        credit_lifetime_days: Math.max(1, Math.round(Number(batchForm.credit_lifetime_days) || 30)),
        max_redemptions: Math.max(1, Math.round(Number(batchForm.max_redemptions) || 1)),
        cost_budget_usd: null,
        expires_at: fromDatetimeLocalValue(batchForm.expires_at),
        enabled: batchForm.enabled,
        per_account_limit: 1,
        audience: batchForm.audience,
        target_accounts: [],
        stacking_group: batchForm.stacking_group.trim(),
        stackable: batchForm.stackable,
      });
      const codes = res.items.map((item) => item.code || '').filter(Boolean);
      setBatchCreatedCodes(codes);
      setNotice(`Generated ${res.count} promo codes (${batchForm.reward_credits} RC each).`);
      await loadAll();
      onUpdated();
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to generate batch promo codes.');
    } finally {
      setBusy(null);
    }
  };

  const handleToggleCampaignEnabled = async (c: AdminCreditCampaign) => {
    setBusy(`toggle-${c.campaign_id}`);
    setError(null);
    setNotice(null);
    try {
      const saved = await updateAdminCampaign(token, c.campaign_id, {
        name: c.name,
        code: c.kind === 'welcome' ? null : (c.code ?? null),
        reward_credits: c.reward_credits,
        credit_lifetime_days: c.credit_lifetime_days,
        max_redemptions: c.max_redemptions,
        budget_credits: c.budget_credits,
        cost_budget_usd: c.cost_budget_usd,
        expires_at: c.expires_at,
        enabled: !c.enabled,
        per_account_limit: c.per_account_limit,
        audience: c.audience,
        target_accounts: c.target_accounts,
        stacking_group: c.stacking_group,
        stackable: c.stackable,
      });
      setNotice(`Campaign "${saved.name}" ${saved.enabled ? 'enabled' : 'disabled'}.`);
      await loadAll();
      onUpdated();
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to update campaign status.');
    } finally {
      setBusy(null);
    }
  };

  const handleDeleteCampaign = async (campaignId: string, label: string) => {
    setBusy(`delete-${campaignId}`);
    setError(null);
    setNotice(null);
    try {
      await deleteAdminCampaign(token, campaignId);
      setConfirmDeleteId(null);
      setNotice(`Deleted gift code "${label}".`);
      await loadAll();
      onUpdated();
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to delete gift code.');
    } finally {
      setBusy(null);
    }
  };

  const handleCopyGiftCode = async (campaignId: string, code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedCodeId(campaignId);
      window.setTimeout(() => setCopiedCodeId((prev) => (prev === campaignId ? null : prev)), 1800);
    } catch {
      // Clipboard blocked in headless/restricted context; ignore quietly.
    }
  };

  const handleInspectUser = async () => {
    const owner = grantForm.owner_id.trim();
    if (!owner) {
      setError('Enter or select an account ID to inspect.');
      return;
    }
    setBusy('inspect');
    setError(null);
    try {
      const data = await fetchAdminUserEntitlements(token, owner);
      setInspectedUser(data);
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to inspect user entitlements.');
    } finally {
      setBusy(null);
    }
  };

  const handleGrantSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const owner = grantForm.owner_id.trim();
    if (!owner) {
      setError('Enter or select a verified account ID.');
      return;
    }
    setBusy('grant');
    setError(null);
    setNotice(null);
    try {
      const result = await grantAdminUserEntitlement(token, owner, {
        source_type: grantForm.source_type,
        credits: grantForm.credits.trim() ? Number(grantForm.credits) : null,
        days: grantForm.days.trim() ? Number(grantForm.days) : null,
        expires_at: fromDatetimeLocalValue(grantForm.expires_at),
        revenue_vnd: Math.max(0, Math.round(Number(grantForm.revenue_vnd) || 0)),
        idempotency_key: grantForm.idempotency_key.trim() || createIdempotencyKey('grant'),
      });
      setNotice(
        `Granted ${result.source_type.toUpperCase()} (+${formatRc(result.credits)} RC) to ${result.owner_id} (expires ${formatUnixDateTime(result.expires_at)}).`,
      );
      setGrantForm((prev) => ({ ...prev, idempotency_key: createIdempotencyKey('grant') }));
      await Promise.all([loadAll(), fetchAdminUserEntitlements(token, owner).then(setInspectedUser).catch(() => {})]);
      onUpdated();
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to grant credits or plan.');
    } finally {
      setBusy(null);
    }
  };

  const handleSaveOperations = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy('operations');
    setError(null);
    setNotice(null);
    try {
      const updated = await updateAdminOperations(token, {
        runtime: {
          max_active_runs: Number(runtimeDraft.max_active_runs),
          max_runs_per_user: Number(runtimeDraft.max_runs_per_user),
          max_sse_per_user: Number(runtimeDraft.max_sse_per_user),
          sse_queue_size: Number(runtimeDraft.sse_queue_size),
          sse_history_size: Number(runtimeDraft.sse_history_size),
        },
        cache: {
          ram_budget_bytes: Math.round(Number(cacheDraft.ram_budget_mb) * 1024 * 1024),
          ssd_budget_bytes: Math.round(Number(cacheDraft.ssd_budget_mb) * 1024 * 1024),
          ttl_seconds: Math.round(Number(cacheDraft.ttl_seconds)),
        },
      });
      setOperations(updated);
      setNotice('Runtime concurrency and artifact cache policy updated.');
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to update operations policy.');
    } finally {
      setBusy(null);
    }
  };

  const handleReconcileHold = async (event: React.FormEvent) => {
    event.preventDefault();
    const holdId = reconcileForm.hold_id.trim();
    if (!holdId) {
      setError('Select or enter an uncertain hold ID to reconcile.');
      return;
    }
    setBusy('reconcile');
    setError(null);
    setNotice(null);
    try {
      const res = await reconcileAdminHold(token, holdId, {
        input_tokens: Math.max(0, Math.round(Number(reconcileForm.input_tokens) || 0)),
        output_tokens: Math.max(0, Math.round(Number(reconcileForm.output_tokens) || 0)),
        cached_tokens: Math.max(0, Math.round(Number(reconcileForm.cached_tokens) || 0)),
        reasoning_tokens: Math.max(0, Math.round(Number(reconcileForm.reasoning_tokens) || 0)),
        verified_zero_cost: reconcileForm.verified_zero_cost,
        evidence_ref: reconcileForm.evidence_ref.trim(),
        reason: reconcileForm.reason.trim(),
        idempotency_key: reconcileForm.idempotency_key.trim() || createIdempotencyKey('reconcile'),
      });
      setNotice(
        `Reconciled hold ${res.hold_id} (${res.usage_status}): debited ${formatRc(res.credits_debited)} RC ($${res.actual_cost_usd.toFixed(4)} actual / $${res.service_charge_usd.toFixed(4)} charge).`,
      );
      setReconcileForm({
        hold_id: '',
        input_tokens: '0',
        output_tokens: '0',
        cached_tokens: '0',
        reasoning_tokens: '0',
        verified_zero_cost: false,
        evidence_ref: '',
        reason: '',
        idempotency_key: createIdempotencyKey('reconcile'),
      });
      await loadAll();
      onUpdated();
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to reconcile credit hold.');
    } finally {
      setBusy(null);
    }
  };

  const handleExportCsv = async (kind: OperationsExportKind) => {
    setBusy(`export-${kind}`);
    setError(null);
    try {
      await downloadOperationsExport(token, kind);
      setNotice(`Exported ${kind} CSV.`);
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : `Unable to export ${kind} CSV.`);
    } finally {
      setBusy(null);
    }
  };

  const financeCampaigns = finance?.campaigns ?? campaigns;
  const breakdownRows = finance?.breakdown?.[breakdownDim] ?? [];
  const filteredAudit = useMemo(() => {
    const q = auditSearch.trim().toLowerCase();
    if (!q) return auditLogs;
    return auditLogs.filter((entry) =>
      `${entry.actor_email} ${entry.action} ${entry.target_id} ${JSON.stringify(entry.details)}`.toLowerCase().includes(q),
    );
  }, [auditLogs, auditSearch]);

  const campaignTotals = useMemo(() => {
    return financeCampaigns.reduce(
      (acc, c) => {
        const full = campaigns.find((x) => x.campaign_id === c.campaign_id);
        if (full?.enabled ?? true) acc.active += 1;
        acc.redemptions += c.redemptions ?? 0;
        acc.granted += c.granted_credits ?? 0;
        acc.used += c.used_credits ?? 0;
        acc.remaining += c.remaining_credits ?? 0;
        acc.apiCost += c.actual_api_cost_usd ?? 0;
        acc.serviceCharge += c.service_charge_usd ?? 0;
        return acc;
      },
      { active: 0, redemptions: 0, granted: 0, used: 0, remaining: 0, apiCost: 0, serviceCharge: 0 },
    );
  }, [financeCampaigns, campaigns]);

  const statusBanners = (
    <>
      {error && (
        <div className="admin-banner is-danger" role="alert">
          <ShieldAlert size={16} aria-hidden="true" />
          <div className="admin-banner-copy">
            <span>{error}</span>
            {staleAt && (
              <span className="admin-hint">Showing cached operations snapshot (stale since {staleAt}).</span>
            )}
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()}>
            Retry
          </button>
        </div>
      )}
      {notice && (
        <div className="admin-banner is-success" role="status">
          <CheckCircle2 size={16} aria-hidden="true" />
          <span>{notice}</span>
        </div>
      )}
    </>
  );

  const renderMoney = (usd: number | null | undefined, vnd?: number | null) => {
    const { primary, secondary, title } = formatCurrencyDisplay(usd, vnd, currency, usdToVndRate);
    return (
      <span title={title}>
        <span>{primary}</span>
        {secondary && <span className="admin-vnd-sub">{secondary}</span>}
      </span>
    );
  };

  if (section === 'gift-codes') {
    const apiDisplay = formatCurrencyDisplay(campaignTotals.apiCost, null, currency, usdToVndRate);
    const chargeDisplay = formatCurrencyDisplay(campaignTotals.serviceCharge, null, currency, usdToVndRate);
    const needle = giftSearch.trim().toLowerCase();
    const visibleGiftCampaigns = financeCampaigns.filter((c) => {
      if (!needle) return true;
      return `${c.code || ''} ${c.name || ''} ${c.campaign_id}`.toLowerCase().includes(needle);
    });
    return (
      <div className="admin-panel-stack" aria-busy={loading}>
        {statusBanners}

        <section className="admin-card" aria-label="Gift codes management">
          <div className="admin-card-head admin-card-head-row">
            <div>
              <h3>Gift Codes ({financeCampaigns.length})</h3>
              <p>Manage promotional &amp; welcome credit campaigns with redemption limits, editing, and deletion.</p>
            </div>
            <div className="admin-row-actions">
              <div className="admin-search-box admin-search-compact">
                <Search size={14} aria-hidden="true" />
                <input
                  type="search"
                  aria-label="Search gift codes"
                  placeholder="Search code or name…"
                  value={giftSearch}
                  onChange={(e) => setGiftSearch(e.target.value)}
                />
              </div>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()} disabled={loading}>
                <RefreshCw size={14} aria-hidden="true" />
                <span>Refresh</span>
              </button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setBatchOpen((v) => !v)}>
                <Plus size={14} aria-hidden="true" />
                <span>{batchOpen ? 'Hide batch' : 'Batch generate'}</span>
              </button>
              <button type="button" className="btn btn-primary btn-sm" onClick={openCreateCampaign}>
                <Plus size={14} aria-hidden="true" />
                <span>Create code</span>
              </button>
            </div>
          </div>

          {batchOpen && (
            <form className="admin-section-card" style={{ marginBottom: '1rem' }} onSubmit={(e) => void handleBatchCreate(e)}>
              <div className="admin-card-head">
                <div>
                  <h3>Generate Batch Promo Codes</h3>
                  <p>Create up to 500 unique single-use or multi-use codes atomically (e.g. Early Access 2,000 RC).</p>
                </div>
              </div>
              <div className="admin-limits-grid admin-limits-grid-3">
                <label>
                  <span>Campaign Name Prefix</span>
                  <input
                    type="text"
                    value={batchForm.name_prefix}
                    onChange={(e) => setBatchForm((p) => ({ ...p, name_prefix: e.target.value }))}
                    required
                  />
                </label>
                <label>
                  <span>Code Prefix</span>
                  <input
                    type="text"
                    value={batchForm.code_prefix}
                    onChange={(e) => setBatchForm((p) => ({ ...p, code_prefix: e.target.value.toUpperCase() }))}
                    required
                  />
                </label>
                <label>
                  <span>Number of Codes (1–500)</span>
                  <input
                    type="number"
                    min="1"
                    max="500"
                    value={batchForm.count}
                    onChange={(e) => setBatchForm((p) => ({ ...p, count: e.target.value }))}
                    required
                  />
                </label>
                <label>
                  <span>Reward Credits (RC)</span>
                  <input
                    type="number"
                    min="1"
                    value={batchForm.reward_credits}
                    onChange={(e) => setBatchForm((p) => ({ ...p, reward_credits: e.target.value }))}
                    required
                  />
                </label>
                <label>
                  <span>Max Redemptions / Code</span>
                  <input
                    type="number"
                    min="1"
                    value={batchForm.max_redemptions}
                    onChange={(e) => setBatchForm((p) => ({ ...p, max_redemptions: e.target.value }))}
                    required
                  />
                </label>
                <label>
                  <span>Credit Lifetime (days)</span>
                  <input
                    type="number"
                    min="1"
                    max="3650"
                    value={batchForm.credit_lifetime_days}
                    onChange={(e) => setBatchForm((p) => ({ ...p, credit_lifetime_days: e.target.value }))}
                    required
                  />
                </label>
                <label>
                  <span>Expires At (optional)</span>
                  <input
                    type="datetime-local"
                    value={batchForm.expires_at}
                    onChange={(e) => setBatchForm((p) => ({ ...p, expires_at: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Stacking Group</span>
                  <input
                    type="text"
                    placeholder="early_access"
                    value={batchForm.stacking_group}
                    onChange={(e) => setBatchForm((p) => ({ ...p, stacking_group: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Audience</span>
                  <select
                    value={batchForm.audience}
                    onChange={(e) => setBatchForm((p) => ({ ...p, audience: e.target.value as CampaignAudience }))}
                  >
                    <option value="all">All verified accounts</option>
                    <option value="free">Free accounts only</option>
                    <option value="pro">Research Pro / Max</option>
                    <option value="max">Research Max only</option>
                  </select>
                </label>
                <GiftCostPreview
                  rewardCredits={batchForm.reward_credits}
                  maxRedemptions={String((Number(batchForm.max_redemptions) || 0) * (Number(batchForm.count) || 1))}
                  multiplier={settings?.pricing_multiplier ?? finance?.pricing_multiplier ?? 4}
                  usdToVnd={settings?.usd_to_vnd_rate ?? usdToVndRate}
                />
              </div>
              <div className="admin-form-actions">
                <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
                  {busy === 'batch' ? 'Generating…' : `Generate ${batchForm.count} Codes`}
                </button>
              </div>
              {batchCreatedCodes.length > 0 && (
                <div className="admin-banner is-success" style={{ marginTop: '0.75rem' }}>
                  <CheckCircle2 size={15} aria-hidden="true" />
                  <div className="admin-banner-copy">
                    <span>Generated codes: <code className="admin-mono">{batchCreatedCodes.join(', ')}</code></span>
                  </div>
                </div>
              )}
            </form>
          )}

          <div className="admin-gift-list">
            {loading && financeCampaigns.length === 0 ? (
              <p className="admin-hint">Loading gift codes…</p>
            ) : visibleGiftCampaigns.length === 0 ? (
              <p className="admin-hint">
                {financeCampaigns.length === 0 ? 'No gift codes or campaigns configured yet.' : 'No gift codes match your search.'}
              </p>
            ) : (
              visibleGiftCampaigns.map((c) => {
                const full = campaigns.find((x) => x.campaign_id === c.campaign_id);
                const isEnabled = full?.enabled ?? true;
                const isWelcome = full?.kind === 'welcome' || c.campaign_id === 'welcome';
                const redemptions = Number(c.redemptions ?? 0);
                const maxRedemptions = Number(full?.max_redemptions ?? 0);
                const pct = maxRedemptions > 0 ? Math.min(100, Math.round((redemptions / maxRedemptions) * 100)) : 0;
                const rewardCredits = full?.reward_credits ?? c.granted_credits ?? 0;
                const codeLabel = c.code || c.campaign_id.toUpperCase();
                const isConfirmingDelete = confirmDeleteId === c.campaign_id;
                const statusLabel = !isEnabled
                  ? 'Disabled'
                  : maxRedemptions > 0 && redemptions >= maxRedemptions
                    ? 'Completed'
                    : 'Active';
                const statusTone =
                  statusLabel === 'Active' ? 'is-ok' : statusLabel === 'Completed' ? 'is-muted' : 'is-danger';

                return (
                  <div key={c.campaign_id} className="admin-gift-row">
                    <div className="admin-gift-top">
                      <div className="admin-gift-identity">
                        <strong className="admin-mono admin-gift-code">{codeLabel}</strong>
                        {!isWelcome && c.code && (
                          <button
                            type="button"
                            className="icon-btn admin-gift-copy"
                            title="Copy code"
                            aria-label={`Copy ${c.code}`}
                            onClick={() => void handleCopyGiftCode(c.campaign_id, c.code!)}
                          >
                            {copiedCodeId === c.campaign_id ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
                          </button>
                        )}
                        <span className="admin-gift-name">{c.name || c.campaign_id}</span>
                      </div>
                      <div className="admin-gift-right">
                        <span className="admin-mono admin-gift-value">+{formatRc(rewardCredits)} Credits</span>
                        {full && (
                          <div className="admin-row-actions">
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => openEditCampaign(full)}
                            >
                              <Pencil size={13} aria-hidden="true" />
                              <span>Edit</span>
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={busy !== null}
                              onClick={() => void handleToggleCampaignEnabled(full)}
                            >
                              {isEnabled ? 'Disable' : 'Enable'}
                            </button>
                            {!isWelcome && (
                              isConfirmingDelete ? (
                                <>
                                  <button
                                    type="button"
                                    className="btn btn-danger btn-sm"
                                    disabled={busy !== null}
                                    onClick={() => void handleDeleteCampaign(c.campaign_id, codeLabel)}
                                  >
                                    {busy === `delete-${c.campaign_id}` ? 'Deleting…' : 'Confirm Delete'}
                                  </button>
                                  <button
                                    type="button"
                                    className="btn btn-secondary btn-sm"
                                    disabled={busy !== null}
                                    onClick={() => setConfirmDeleteId(null)}
                                  >
                                    Cancel
                                  </button>
                                </>
                              ) : (
                                <button
                                  type="button"
                                  className="btn btn-danger btn-sm"
                                  disabled={busy !== null}
                                  aria-label={`Delete ${codeLabel}`}
                                  onClick={() => setConfirmDeleteId(c.campaign_id)}
                                >
                                  <Trash2 size={13} aria-hidden="true" />
                                  <span>Delete</span>
                                </button>
                              )
                            )}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="admin-gift-progress-meta">
                      <span className="admin-hint admin-mono">
                        {redemptions.toLocaleString()}{maxRedemptions > 0 ? ` / ${maxRedemptions.toLocaleString()} redeemed` : ' redeemed'} · Audience: {full?.audience ?? 'all'}
                        {full?.expires_at ? ` · Exp ${formatUnixDateTime(full.expires_at)}` : ''}
                        {' '}· API cost {renderMoney(c.actual_api_cost_usd ?? 0)}
                      </span>
                      <span className={`admin-pill ${statusTone}`}>{statusLabel}</span>
                    </div>

                    <div className="admin-progress-track" aria-hidden="true">
                      <div className="admin-progress-fill" style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>

        <section className="admin-kpi-grid admin-kpi-grid-4" aria-label="Campaign lifetime summary">
          <article className="admin-kpi-card">
            <div className="admin-kpi-toprow">
              <span className="admin-kpi-label">Active Campaigns</span>
              <span className="admin-pill">All-time</span>
            </div>
            <strong className="admin-kpi-value">{campaignTotals.active} / {financeCampaigns.length}</strong>
            <div className="admin-kpi-meta">
              <span>{campaignTotals.redemptions.toLocaleString()} total redemptions</span>
            </div>
          </article>
          <article className="admin-kpi-card">
            <div className="admin-kpi-toprow">
              <span className="admin-kpi-label">Campaign Credits</span>
              <span className="admin-pill">RC</span>
            </div>
            <strong className="admin-kpi-value">{formatRc(campaignTotals.granted)}</strong>
            <div className="admin-kpi-meta">
              <span>Used {formatRc(campaignTotals.used)} · Rem {formatRc(campaignTotals.remaining)} RC</span>
            </div>
          </article>
          <article className="admin-kpi-card">
            <div className="admin-kpi-toprow">
              <span className="admin-kpi-label">Allocated API Cost</span>
              <span className="admin-pill is-accent">Est.</span>
            </div>
            <strong className="admin-kpi-value" title={apiDisplay.title}>{apiDisplay.primary}</strong>
            <div className="admin-kpi-meta">
              {apiDisplay.secondary && <span>{apiDisplay.secondary}</span>}
              <span>Tariff-derived estimate</span>
            </div>
          </article>
          <article className="admin-kpi-card">
            <div className="admin-kpi-toprow">
              <span className="admin-kpi-label">Service Charge</span>
              <span className="admin-pill">Billed RC</span>
            </div>
            <strong className="admin-kpi-value" title={chargeDisplay.title}>{chargeDisplay.primary}</strong>
            <div className="admin-kpi-meta">
              {chargeDisplay.secondary && <span>{chargeDisplay.secondary}</span>}
              <span>Promotional credits = 0 VND revenue</span>
            </div>
          </article>
        </section>

        <section className="admin-card" aria-label="Campaign finance ledger">
          <div className="admin-card-head">
            <div>
              <h3>Campaign Attribution Ledger</h3>
              <p>Lifetime granted RC, FEFO consumption, API cost, and service charges per campaign.</p>
            </div>
          </div>

          <div className="admin-table-scroll">
            <table className="admin-table is-compact admin-table-mobile-cards">
              <thead>
                <tr>
                  <th>Campaign</th>
                  <th>Code</th>
                  <th>Audience</th>
                  <th>Redemptions</th>
                  <th>Granted / Used / Rem</th>
                  <th>Known estimated API cost</th>
                  <th>Est. Max Cost</th>
                  <th>Service Charge</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {financeCampaigns.map((c) => {
                  const full = campaigns.find((x) => x.campaign_id === c.campaign_id);
                  const isEnabled = full?.enabled ?? true;
                  return (
                    <tr key={`tbl-${c.campaign_id}`}>
                      <td data-label="Campaign"><strong>{c.name || c.campaign_id}</strong></td>
                      <td data-label="Code" className="admin-mono">{c.code || '—'}</td>
                      <td data-label="Audience" className="admin-mono">{full?.audience ?? 'all'}</td>
                      <td data-label="Redemptions" className="admin-mono">{c.redemptions ?? 0}{full ? ` / ${full.max_redemptions}` : ''}</td>
                      <td data-label="RC (G/U/R)" className="admin-mono">{formatRc(c.granted_credits)} / {formatRc(c.used_credits)} / {formatRc(c.remaining_credits)}</td>
                      <td data-label="Known estimated API cost" className="admin-mono">{renderMoney(c.actual_api_cost_usd ?? 0)}</td>
                      <td data-label="Est. Max Cost" className="admin-mono">{renderMoney(c.estimated_api_cost_usd ?? 0, c.estimated_api_cost_vnd ?? null)}</td>
                      <td data-label="Service Charge" className="admin-mono">{renderMoney(c.service_charge_usd ?? 0)}</td>
                      <td data-label="Status"><span className={`admin-pill ${isEnabled ? 'is-ok' : 'is-danger'}`}>{isEnabled ? 'Enabled' : 'Disabled'}</span></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>

        {campaignDrawerOpen && (
          <CampaignDrawer
            editingCampaignId={editingCampaignId}
            editingKind={editingKind}
            form={campaignForm}
            setForm={setCampaignForm}
            drawerError={campaignDrawerError}
            fieldErrors={campaignFieldErrors}
            busy={busy}
            pricingMultiplier={settings?.pricing_multiplier ?? finance?.pricing_multiplier ?? 4}
            usdToVnd={settings?.usd_to_vnd_rate ?? usdToVndRate}
            onSubmit={(e) => void handleSaveCampaign(e)}
            onClose={closeCampaignDrawer}
          />
        )}
      </div>
    );
  }

  if (section === 'health') {
    const rssRatio = operations
      ? Math.min(100, Math.round((operations.resources.rss_bytes / Math.max(1, operations.resources.rss_bytes + operations.resources.available_ram_bytes)) * 100))
      : 0;
    return (
      <div className="admin-panel-stack" aria-busy={loading}>
        {statusBanners}
        <ArxivHealthPanel token={token} />

        {operations && (
          <form className="admin-card" onSubmit={(e) => void handleSaveOperations(e)}>
            <div className="admin-card-head admin-card-head-row">
              <div>
                <h3>
                  <Server size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                  System Health &amp; Concurrency ({operations.resources.platform})
                </h3>
                <p>Live single-worker Uvicorn runtime health, SQLite WAL storage, active agent runs, and SSE limits.</p>
              </div>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()} disabled={loading}>
                <RefreshCw size={14} aria-hidden="true" />
                <span>Refresh</span>
              </button>
            </div>

            <div className="admin-meta-grid">
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Process RSS / Free RAM ({rssRatio}%)</span>
                <strong className="admin-mono">
                  {formatBytes(operations.resources.rss_bytes)} / {formatBytes(operations.resources.available_ram_bytes)}
                </strong>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">SQLite DB / WAL (Physical)</span>
                <strong className="admin-mono">
                  {formatBytes(operations.resources.database_bytes)} / {formatBytes(operations.resources.wal_bytes)}
                </strong>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Active Runs / SSE</span>
                <strong className="admin-mono">
                  <Activity size={12} aria-hidden="true" style={{ marginRight: 4 }} />
                  {operations.resources.active_runs} / {operations.resources.sse_connections}
                </strong>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Disk Used / Free (Data Mount)</span>
                <strong className="admin-mono">
                  {formatBytes(operations.resources.ssd_used_bytes)} / {formatBytes(operations.resources.ssd_free_bytes)}
                </strong>
              </div>
            </div>

            <div className="admin-limits-grid">
              <label>
                <span>Max Active Runs (1–512)</span>
                <input
                  type="number"
                  min="1"
                  max="512"
                  value={runtimeDraft.max_active_runs}
                  onChange={(e) => setRuntimeDraft((p) => ({ ...p, max_active_runs: e.target.value }))}
                  required
                />
              </label>
              <label>
                <span>Max Runs / User (1–32)</span>
                <input
                  type="number"
                  min="1"
                  max="32"
                  value={runtimeDraft.max_runs_per_user}
                  onChange={(e) => setRuntimeDraft((p) => ({ ...p, max_runs_per_user: e.target.value }))}
                  required
                />
              </label>
              <label>
                <span>Max SSE / User (1–32)</span>
                <input
                  type="number"
                  min="1"
                  max="32"
                  value={runtimeDraft.max_sse_per_user}
                  onChange={(e) => setRuntimeDraft((p) => ({ ...p, max_sse_per_user: e.target.value }))}
                  required
                />
              </label>
              <label>
                <span>SSE Queue / History Size</span>
                <div className="admin-inline-input">
                  <input
                    type="number"
                    min="8"
                    max="1024"
                    aria-label="SSE queue size"
                    value={runtimeDraft.sse_queue_size}
                    onChange={(e) => setRuntimeDraft((p) => ({ ...p, sse_queue_size: e.target.value }))}
                    required
                  />
                  <input
                    type="number"
                    min="8"
                    max="2048"
                    aria-label="SSE history size"
                    value={runtimeDraft.sse_history_size}
                    onChange={(e) => setRuntimeDraft((p) => ({ ...p, sse_history_size: e.target.value }))}
                    required
                  />
                </div>
              </label>
            </div>

            <div className="admin-form-actions">
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
                <span>{busy === 'operations' ? 'Saving…' : 'Save runtime policy'}</span>
              </button>
            </div>
          </form>
        )}
      </div>
    );
  }

  if (section === 'cache') {
    const ramPct = operations?.cache_metrics
      ? Math.min(100, Math.round((operations.cache_metrics.ram_bytes / Math.max(1, operations.cache.ram_budget_bytes)) * 100))
      : 0;
    const ssdPct = operations?.cache_metrics
      ? Math.min(100, Math.round((operations.cache_metrics.ssd_bytes / Math.max(1, operations.cache.ssd_budget_bytes)) * 100))
      : 0;
    return (
      <div className="admin-panel-stack" aria-busy={loading}>
        {statusBanners}

        <div className="admin-banner is-info">
          <Info size={16} aria-hidden="true" />
          <span>
            <strong>Storage &amp; process boundary:</strong> RAM (up to 2 GiB) and SSD (up to 30 GiB) budgets bound derived paper artifacts &amp; retrieval caches only. Physical SQLite DB and WAL remain separate.
          </span>
        </div>

        {operations && (
          <form className="admin-card" onSubmit={(e) => void handleSaveOperations(e)}>
            <div className="admin-card-head admin-card-head-row">
              <div>
                <h3>Cache &amp; Derived Storage</h3>
                <p>Monitor live memory/SSD cache consumption and adjust retention TTL and size limits.</p>
              </div>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()} disabled={loading}>
                <RefreshCw size={14} aria-hidden="true" />
                <span>Refresh</span>
              </button>
            </div>

            {operations.cache_metrics && (
              <div className="admin-health-list">
                <div className="admin-health-row">
                  <div className="admin-health-head">
                    <span>Memory Cache ({operations.cache_metrics.ram_entries} entries)</span>
                    <span className="admin-mono">
                      {formatBytes(operations.cache_metrics.ram_bytes)} / {formatBytes(operations.cache.ram_budget_bytes)} ({ramPct}%)
                    </span>
                  </div>
                  <div className="admin-progress-track"><div className="admin-progress-fill" style={{ width: `${ramPct}%` }} /></div>
                </div>

                <div className="admin-health-row">
                  <div className="admin-health-head">
                    <span>Persistent SSD Cache ({operations.cache_metrics.artifacts} artifacts)</span>
                    <span className="admin-mono">
                      {formatBytes(operations.cache_metrics.ssd_bytes)} / {formatBytes(operations.cache.ssd_budget_bytes)} ({ssdPct}%)
                    </span>
                  </div>
                  <div className="admin-progress-track"><div className="admin-progress-fill" style={{ width: `${ssdPct}%` }} /></div>
                </div>

                <div className="admin-split-footer">
                  <span>Cache hits: <strong className="admin-mono">{operations.cache_metrics.hits.toLocaleString()}</strong></span>
                  <span>Cache misses: <strong className="admin-mono">{operations.cache_metrics.misses.toLocaleString()}</strong></span>
                  <span>SQLite DB: <strong className="admin-mono">{formatBytes(operations.resources.database_bytes)}</strong></span>
                  <span>WAL: <strong className="admin-mono">{formatBytes(operations.resources.wal_bytes)}</strong></span>
                </div>
              </div>
            )}

            <div className="admin-limits-grid admin-limits-grid-3">
              <label>
                <span>RAM Cache Budget (MiB, max 2048)</span>
                <input
                  type="number"
                  min="1"
                  max="2048"
                  value={cacheDraft.ram_budget_mb}
                  onChange={(e) => setCacheDraft((p) => ({ ...p, ram_budget_mb: e.target.value }))}
                  required
                />
              </label>
              <label>
                <span>SSD Cache Budget (MiB, max 30720)</span>
                <input
                  type="number"
                  min="1"
                  max="30720"
                  value={cacheDraft.ssd_budget_mb}
                  onChange={(e) => setCacheDraft((p) => ({ ...p, ssd_budget_mb: e.target.value }))}
                  required
                />
              </label>
              <label>
                <span>Artifact TTL (seconds)</span>
                <input
                  type="number"
                  min="60"
                  max={365 * 86400}
                  value={cacheDraft.ttl_seconds}
                  onChange={(e) => setCacheDraft((p) => ({ ...p, ttl_seconds: e.target.value }))}
                  required
                />
              </label>
            </div>

            <div className="admin-form-actions">
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
                <span>{busy === 'operations' ? 'Saving…' : 'Save cache policy'}</span>
              </button>
            </div>
          </form>
        )}
      </div>
    );
  }

  if (section === 'logs') {
    return (
      <div className="admin-panel-stack" aria-busy={loading}>
        {statusBanners}

        <section className="admin-card" aria-label="Recent provider and runtime error logs">
          <div className="admin-card-head admin-card-head-row">
            <div>
              <h3>Runtime &amp; Ledger Error Logs ({finance?.error_logs?.length ?? 0})</h3>
              <p>Latest failed, timed-out, or interrupted AI operations (up to 100 entries).</p>
            </div>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw size={14} aria-hidden="true" />
              <span>Refresh</span>
            </button>
          </div>
          {(finance?.error_logs?.length ?? 0) === 0 ? (
            <p className="admin-hint">No error records logged.</p>
          ) : (
            <div className="admin-table-scroll">
              <table className="admin-table is-compact">
                <thead>
                  <tr>
                    <th>Time (UTC)</th>
                    <th>Owner</th>
                    <th>Operation</th>
                    <th>Error Type</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {finance!.error_logs!.slice(0, 30).map((errRow, idx) => (
                    <tr key={String(errRow.id ?? idx)}>
                      <td className="admin-mono">{String(errRow.created_at ?? '').slice(0, 19).replace('T', ' ')}</td>
                      <td className="admin-mono">{String(errRow.owner_id ?? '—')}</td>
                      <td className="admin-mono">{String(errRow.operation ?? '—')}</td>
                      <td className="admin-mono">{String(errRow.error_type ?? '—')}</td>
                      <td>
                        <span className="admin-pill is-danger">{String(errRow.status ?? 'error')}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="admin-card" aria-label="Operations and feedback CSV exports">
          <div className="admin-card-head">
            <div>
              <h3>
                <FileSpreadsheet size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                Compliance, Feedback &amp; Ledger Exports
              </h3>
              <p>Download immutable audit logs, user feedback, credit lots, transactions, cost allocations, users, and AI request logs as CSV.</p>
            </div>
          </div>
          <div className="admin-form-actions">
            {([
              ['feedback', 'User Feedback CSV'],
              ['transactions', 'Credit Transactions CSV'],
              ['lots', 'Credit Lots CSV'],
              ['allocations', 'Cost Allocations CSV'],
              ['payments', 'payOS Orders CSV'],
              ['webhooks', 'Webhook Logs CSV'],
              ['audit', 'Admin Audit Log CSV'],
            ] as const).map(([kind, label]) => (
              <button
                key={kind}
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={busy !== null}
                onClick={() => void handleExportCsv(kind)}
              >
                <Download size={13} aria-hidden="true" />
                <span>{busy === `export-${kind}` ? 'Exporting…' : label}</span>
              </button>
            ))}
            {onExportUsersCsv && (
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void onExportUsersCsv()}>
                <Download size={13} aria-hidden="true" />
                <span>Users Directory CSV</span>
              </button>
            )}
            {onExportRequestsCsv && (
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void onExportRequestsCsv()}>
                <Download size={13} aria-hidden="true" />
                <span>AI Request Ledger CSV</span>
              </button>
            )}
          </div>
        </section>

        <section className="admin-card" aria-label="payOS webhook logs">
          <div className="admin-card-head admin-card-head-row">
            <div>
              <h3>payOS Webhook Logs ({webhookLogs.length})</h3>
              <p>Cryptographic HMAC verification results, order reconciliation statuses, and duplicate webhook traces.</p>
            </div>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void handleExportCsv('webhooks')}>
              <Download size={13} aria-hidden="true" />
              <span>Export Webhooks CSV</span>
            </button>
          </div>
          {webhookLogs.length === 0 ? (
            <p className="admin-hint">No payOS webhooks received yet.</p>
          ) : (
            <div className="admin-table-scroll">
              <table className="admin-table is-compact">
                <thead>
                  <tr>
                    <th>Received</th>
                    <th>Order Code</th>
                    <th>Signature</th>
                    <th>Status</th>
                    <th>Amount</th>
                    <th>Reference</th>
                    <th>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {webhookLogs.slice(0, 50).map((wh) => (
                    <tr key={wh.webhook_id}>
                      <td className="admin-mono">{formatUnixDateTime(wh.received_at)}</td>
                      <td className="admin-mono">{wh.order_code ? `#${wh.order_code}` : '—'}</td>
                      <td>
                        <span className={`admin-pill ${wh.signature_valid ? 'is-ok' : 'is-danger'}`}>
                          {wh.signature_valid ? 'Valid' : 'Invalid'}
                        </span>
                      </td>
                      <td><span className="admin-pill">{wh.processing_status}</span></td>
                      <td className="admin-mono">{wh.amount_vnd !== null ? formatVnd(wh.amount_vnd) : '—'}</td>
                      <td className="admin-mono">{wh.reference || '—'}</td>
                      <td className="admin-hint">{wh.error_message || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="admin-card" aria-label="Administrator audit log">
          <div className="admin-card-head admin-card-head-row">
            <div>
              <h3>Administrator Audit Log ({filteredAudit.length})</h3>
              <p>Showing latest 25 entries; export Admin Audit Log CSV for full immutable history.</p>
            </div>
            <div className="admin-search-box" style={{ maxWidth: 320 }}>
              <Search size={14} aria-hidden="true" />
              <input
                type="search"
                aria-label="Filter audit logs"
                placeholder="Filter actor, action, or target…"
                value={auditSearch}
                onChange={(e) => setAuditSearch(e.target.value)}
              />
            </div>
          </div>

          {filteredAudit.length === 0 ? (
            <p className="admin-hint">No audit entries match your filter.</p>
          ) : (
            <div className="admin-table-scroll">
              <table className="admin-table is-compact">
                <thead>
                  <tr>
                    <th>Time (UTC)</th>
                    <th>Actor</th>
                    <th>Action</th>
                    <th>Target</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAudit.map((log) => (
                    <tr key={log.id}>
                      <td className="admin-mono">{log.created_at.slice(0, 19).replace('T', ' ')}</td>
                      <td className="admin-mono">{log.actor_email}</td>
                      <td><span className="admin-pill">{log.action}</span></td>
                      <td className="admin-mono">{log.target_id}</td>
                      <td className="admin-mono admin-audit-details">
                        {JSON.stringify(log.details)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    );
  }

  const hasEstimatedCost =
    (finance?.estimated_cost_attempts ?? 0) > 0 || (finance?.unpriced_attempts ?? 0) > 0;

  const grantPlanSection = (
        <form className="admin-card" onSubmit={(e) => void handleGrantSubmit(e)}>
          <div className="admin-card-head">
            <div>
              <h3>
                <UserPlus size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                Grant Plan or Top-up
              </h3>
              <p>Manually grant Research Pro, Research Max, or top-up RC to a verified account.</p>
            </div>
          </div>

          <div className="admin-limits-grid">
            <label>
              <span>Account ID</span>
              <input
                type="text"
                list="admin-credits-accounts"
                placeholder="acct_..."
                value={grantForm.owner_id}
                onChange={(e) => setGrantForm((p) => ({ ...p, owner_id: e.target.value }))}
                required
              />
              <datalist id="admin-credits-accounts">
                {users.map((u) => (
                  <option key={u.account_id} value={u.account_id}>
                    {u.email}
                  </option>
                ))}
              </datalist>
            </label>
            <label>
              <span>Grant Type</span>
              <select
                value={grantForm.source_type}
                onChange={(e) => {
                  const source_type = e.target.value as 'pro' | 'max' | 'topup';
                  setGrantForm((p) => ({
                    ...p,
                    source_type,
                    days:
                      source_type === 'max'
                        ? String(settings?.max_days ?? 30)
                        : source_type === 'pro'
                          ? String(settings?.pro_days ?? 30)
                          : String(settings?.topup_lifetime_days ?? 365),
                    revenue_vnd:
                      source_type === 'max'
                        ? String(settings?.max_price_vnd ?? 100000)
                        : source_type === 'pro'
                          ? String(settings?.pro_price_vnd ?? 50000)
                          : p.revenue_vnd,
                  }));
                }}
              >
                <option value="pro">Research Pro (pro)</option>
                <option value="max">Research Max (max)</option>
                <option value="topup">Credit Top-up (topup)</option>
              </select>
            </label>
            <label>
              <span>Credits (RC){grantForm.source_type === 'topup' ? ' *' : ' — optional'}</span>
              <input
                type="number"
                min="1"
                step="1"
                placeholder={
                  grantForm.source_type === 'max'
                    ? String(settings?.max_credits ?? 15000)
                    : grantForm.source_type === 'pro'
                      ? String(settings?.pro_credits ?? 5000)
                      : 'Required for top-up'
                }
                required={grantForm.source_type === 'topup'}
                value={grantForm.credits}
                onChange={(e) => setGrantForm((p) => ({ ...p, credits: e.target.value }))}
              />
            </label>
            <label>
              <span>Lifetime (days, optional)</span>
              <input
                type="number"
                min="1"
                max="3650"
                step="1"
                value={grantForm.days}
                onChange={(e) => setGrantForm((p) => ({ ...p, days: e.target.value, expires_at: e.target.value.trim() ? '' : p.expires_at }))}
              />
            </label>
            <label>
              <span>Explicit Expires At (optional)</span>
              <input
                type="datetime-local"
                value={grantForm.expires_at}
                onChange={(e) => setGrantForm((p) => ({ ...p, expires_at: e.target.value, days: e.target.value.trim() ? '' : p.days }))}
              />
            </label>
            <label>
              <span>Cash Revenue (VND)</span>
              <input
                type="number"
                min="0"
                step="1000"
                value={grantForm.revenue_vnd}
                onChange={(e) => setGrantForm((p) => ({ ...p, revenue_vnd: e.target.value }))}
                required
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Idempotency Key</span>
              <div className="admin-inline-input">
                <input
                  type="text"
                  minLength={8}
                  maxLength={128}
                  value={grantForm.idempotency_key}
                  onChange={(e) => setGrantForm((p) => ({ ...p, idempotency_key: e.target.value }))}
                  required
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setGrantForm((p) => ({ ...p, idempotency_key: createIdempotencyKey('grant') }))}
                >
                  New Key
                </button>
              </div>
            </label>
          </div>

          <div className="admin-form-actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              <Coins size={14} aria-hidden="true" />
              <span>
                {busy === 'grant'
                  ? 'Granting…'
                  : grantForm.source_type === 'max'
                    ? 'Grant Research Max'
                    : grantForm.source_type === 'pro'
                      ? 'Grant Research Pro'
                      : 'Grant Top-up'}
              </span>
            </button>
            <button type="button" className="btn btn-secondary btn-sm" disabled={busy !== null} onClick={() => void handleInspectUser()}>
              <span>{busy === 'inspect' ? 'Inspecting…' : 'Inspect user lots'}</span>
            </button>
          </div>

          {inspectedUser && (
            <div className="admin-section-card">
              <div className="admin-card-head">
                <div>
                  <h3>Entitlements for {inspectedUser.owner_id}</h3>
                  <p>
                    Plan: <strong>{inspectedUser.plan?.plan ?? 'free'}</strong>
                    {inspectedUser.plan?.expires_at ? ` · Expires ${formatUnixDateTime(inspectedUser.plan.expires_at)}` : ''}
                    {inspectedUser.wallet ? ` · Available ${formatRc(inspectedUser.wallet.available_credits)} RC` : ''}
                    {inspectedUser.wallet && inspectedUser.wallet.held_credits > 0 ? ` (${formatRc(inspectedUser.wallet.held_credits)} RC held)` : ''}
                    {' · '}{inspectedUser.lots.length} lots
                    {inspectedUser.transactions ? ` · ${inspectedUser.transactions.length} txns` : ''}
                  </p>
                </div>
              </div>
              {inspectedUser.lots.length > 0 && (
                <div className="admin-table-scroll">
                  <table className="admin-table is-compact">
                    <thead>
                      <tr>
                        <th>Source</th>
                        <th>Remaining / Granted</th>
                        <th>Revenue</th>
                        <th>Expires</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inspectedUser.lots.slice(0, 8).map((lot) => (
                        <tr key={lot.lot_id}>
                          <td><span className="admin-pill">{lot.source_type}</span></td>
                          <td className="admin-mono">
                            {formatRc(lot.remaining_microrc / 1_000_000)} / {formatRc(lot.granted_microrc / 1_000_000)} RC
                          </td>
                          <td className="admin-mono">{lot.revenue_vnd.toLocaleString()} VND</td>
                          <td className="admin-mono">{formatUnixDateTime(lot.expires_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {inspectedUser.transactions && inspectedUser.transactions.length > 0 && (
                <div className="admin-table-scroll">
                  <table className="admin-table is-compact">
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Txn Type</th>
                        <th>Amount</th>
                        <th>Lot / Hold</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inspectedUser.transactions.slice(0, 6).map((txn) => (
                        <tr key={txn.transaction_id}>
                          <td className="admin-mono">{formatUnixDateTime(txn.created_at)}</td>
                          <td><span className="admin-pill">{txn.kind}</span></td>
                          <td className="admin-mono">{formatRc(txn.credits)} RC</td>
                          <td className="admin-mono">{(txn.lot_id || txn.hold_id || '—').slice(0, 14)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </form>
  );

  const planSettingsForm = settings && (
        <form className="admin-card" onSubmit={(e) => void handleSaveSettings(e)}>
          <div className="admin-card-head">
            <div>
              <h3>Credit, Quota &amp; Plan Settings (Free / Pro / Max)</h3>
              <p>Synchronized with public pricing &amp; User Dashboard. Edit plan prices, credits, rolling quotas, and anti-abuse rules.</p>
            </div>
          </div>

          <div className="admin-limits-grid admin-limits-grid-3">
            <label>
              <span>Pricing Multiplier / Markup (1–100)</span>
              <input
                type="number"
                step="0.1"
                min="1"
                max="100"
                value={settings.pricing_multiplier}
                onChange={(e) => setSettings({ ...settings, pricing_multiplier: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>USD → VND Exchange Rate</span>
              <input
                type="number"
                step="1"
                min="1"
                value={settings.usd_to_vnd_rate ?? usdToVndRate}
                onChange={(e) => setSettings({ ...settings, usd_to_vnd_rate: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Max Active Holds / User</span>
              <input
                type="number"
                min="1"
                max="1000"
                value={settings.max_active_holds_per_user}
                onChange={(e) => setSettings({ ...settings, max_active_holds_per_user: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Free Quota (5h tokens)</span>
              <input
                type="number"
                min="1"
                value={settings.free_tokens_5h}
                onChange={(e) => setSettings({ ...settings, free_tokens_5h: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Free Quota (7d tokens)</span>
              <input
                type="number"
                min="1"
                value={settings.free_tokens_7d}
                onChange={(e) => setSettings({ ...settings, free_tokens_7d: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Signup IP Limit</span>
              <input
                type="number"
                min="1"
                max="1000"
                value={settings.signup_ip_limit}
                onChange={(e) => setSettings({ ...settings, signup_ip_limit: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Pro Price (VND)</span>
              <input
                type="number"
                min="0"
                value={settings.pro_price_vnd}
                onChange={(e) => setSettings({ ...settings, pro_price_vnd: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Pro Duration (days)</span>
              <input
                type="number"
                min="1"
                max="3650"
                value={settings.pro_days}
                onChange={(e) => setSettings({ ...settings, pro_days: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Pro Credits (RC)</span>
              <input
                type="number"
                min="1"
                value={settings.pro_credits}
                onChange={(e) => setSettings({ ...settings, pro_credits: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Pro Quota (5h tokens)</span>
              <input
                type="number"
                min="1"
                value={settings.pro_tokens_5h}
                onChange={(e) => setSettings({ ...settings, pro_tokens_5h: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Pro Quota (7d tokens)</span>
              <input
                type="number"
                min="1"
                value={settings.pro_tokens_7d}
                onChange={(e) => setSettings({ ...settings, pro_tokens_7d: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Signup Window (seconds)</span>
              <input
                type="number"
                min="60"
                max="86400"
                value={settings.signup_window_seconds}
                onChange={(e) => setSettings({ ...settings, signup_window_seconds: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Max Price (VND)</span>
              <input
                type="number"
                min="0"
                value={settings.max_price_vnd}
                onChange={(e) => setSettings({ ...settings, max_price_vnd: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Max Duration (days)</span>
              <input
                type="number"
                min="1"
                max="3650"
                value={settings.max_days}
                onChange={(e) => setSettings({ ...settings, max_days: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Max Credits (RC)</span>
              <input
                type="number"
                min="1"
                value={settings.max_credits}
                onChange={(e) => setSettings({ ...settings, max_credits: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Max Quota (5h tokens)</span>
              <input
                type="number"
                min="1"
                value={settings.max_tokens_5h}
                onChange={(e) => setSettings({ ...settings, max_tokens_5h: Number(e.target.value) })}
                required
              />
            </label>
            <label>
              <span>Max Quota (7d tokens)</span>
              <input
                type="number"
                min="1"
                value={settings.max_tokens_7d}
                onChange={(e) => setSettings({ ...settings, max_tokens_7d: Number(e.target.value) })}
                required
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Disposable Email Domains (comma separated)</span>
              <input
                type="text"
                value={disposableText}
                onChange={(e) => setDisposableText(e.target.value)}
              />
            </label>
          </div>

          <div className="admin-banner is-info" style={{ marginTop: '0.75rem' }}>
            <Info size={15} aria-hidden="true" />
            <span>
              <strong>Conversion model:</strong> 1,000 RC = $1.00 nominal ({formatVnd(Math.round(settings.usd_to_vnd_rate ?? usdToVndRate))}) ·{' '}
              {settings.pricing_multiplier}x markup · Est. API cost per 1,000 RC ={' '}
              <strong>
                {formatVnd(Math.round((settings.usd_to_vnd_rate ?? usdToVndRate) / Math.max(1, settings.pricing_multiplier)))}
              </strong>
            </span>
          </div>

          <div className="admin-form-actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              <span>{busy === 'settings' ? 'Saving…' : 'Save plan & credit settings'}</span>
            </button>
          </div>
        </form>
  );

  if (section === 'plans') {
    return (
      <div className="admin-panel-stack" aria-busy={loading}>
        {statusBanners}
        <div className="admin-seg" role="tablist" aria-label="Plans and pricing views" style={{ alignSelf: 'flex-start' }}>
          <button
            type="button"
            role="tab"
            aria-selected={plansSubTab === 'tiers'}
            className={`admin-seg-btn ${plansSubTab === 'tiers' ? 'is-active' : ''}`}
            onClick={() => setPlansSubTab('tiers')}
          >
            Subscription Plans &amp; Quotas
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={plansSubTab === 'models'}
            className={`admin-seg-btn ${plansSubTab === 'models' ? 'is-active' : ''}`}
            onClick={() => setPlansSubTab('models')}
          >
            Model Tariffs &amp; Global Budgets
          </button>
        </div>

        {plansSubTab === 'tiers' ? (
          <>
            {planSettingsForm}
            {grantPlanSection}
          </>
        ) : (
          <AdminPricingPanel token={token} currency={currency} onUpdated={onUpdated} />
        )}
      </div>
    );
  }

  return (
    <div className="admin-panel-stack" aria-busy={loading}>
      <div className="admin-banner is-info">
        <Info size={16} aria-hidden="true" />
        <span>
          <strong>Automated payOS VietQR &amp; Billing:</strong> Research Pro ({settings ? `${settings.pro_price_vnd.toLocaleString()} VND / ${settings.pro_days} days, +${settings.pro_credits.toLocaleString()} RC` : '50,000 VND / 30 days, +5,000 RC'}), Research Max ({settings ? `${settings.max_price_vnd.toLocaleString()} VND / ${settings.max_days} days, +${settings.max_credits.toLocaleString()} RC` : '100,000 VND / 30 days, +15,000 RC'}) · 1,000 RC = $1 nominal ({formatVnd(finance?.nominal_vnd_per_1k_credits ?? usdToVndRate)}) · {finance?.pricing_multiplier ?? settings?.pricing_multiplier ?? 4}x markup · Est. API cost/1k RC = {formatVnd(finance?.estimated_api_cost_vnd_per_1k_credits ?? Math.round(usdToVndRate / 4))}.
        </span>
      </div>

      {statusBanners}

      {/* Lifetime Finance Summary */}
      {finance && (() => {
        const allCostUnpriced = (finance.total_attempts??0)>0 && finance.unpriced_attempts===finance.total_attempts;
        const apiCostDisplay = formatCurrencyDisplay(allCostUnpriced ? null : finance.actual_api_cost_usd, null, currency, usdToVndRate);
        const chargeDisplay = formatCurrencyDisplay(finance.service_charge_usd, null, currency, usdToVndRate);
        const billedSubtotal = finance.provider_billed_cost_usd ?? 0;
        const estimatedSubtotal = finance.estimated_api_cost_usd ?? 0;
        const outstandingCredits = finance.outstanding_credits ?? 0;
        const outstandingApiCostVnd = finance.outstanding_estimated_api_cost_vnd ?? 0;
        return (
        <section aria-label="Operations finance summary">
          <div className="admin-section-header">
            <span className="admin-eyebrow">Lifetime Platform Ledger · All-time</span>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw size={14} aria-hidden="true" />
              <span>Refresh</span>
            </button>
          </div>
          <div className="admin-kpi-grid" style={{ marginTop: '0.6rem' }}>
            <article className="admin-kpi-card">
              <div className="admin-kpi-toprow">
                <span className="admin-kpi-label">Known estimated API cost</span>
                {hasEstimatedCost && <span className="admin-pill is-accent">Est.</span>}
              </div>
              <strong className="admin-kpi-value" title={apiCostDisplay.title}>{apiCostDisplay.primary}</strong>
              <div className="admin-kpi-meta">
                {apiCostDisplay.secondary && <span>{apiCostDisplay.secondary}</span>}
                <span>
                  Known subset · {finance.unpriced_attempts??0} unknown attempts · Stored reported cost: {formatMoneyInline(billedSubtotal, null, currency, usdToVndRate)} · Snapshot-est.:{' '}
                  {formatMoneyInline(estimatedSubtotal, null, currency, usdToVndRate)}
                </span>
              </div>
            </article>
            <article className="admin-kpi-card">
              <div className="admin-kpi-toprow">
                <span className="admin-kpi-label">Nominal service charges</span>
                <span className="admin-pill">All-time</span>
              </div>
              <strong className="admin-kpi-value" title={chargeDisplay.title}>{chargeDisplay.primary}</strong>
              <div className="admin-kpi-meta">
                {chargeDisplay.secondary && <span>{chargeDisplay.secondary}</span>}
                <span>{formatRc(finance.service_charge_usd * 1000)} RC nominal (not ledger consumption)</span>
                <span>{(finance.uncertain_attempts?.length ?? 0)} uncertain holds</span>
              </div>
            </article>
            <article className="admin-kpi-card">
              <div className="admin-kpi-toprow">
                <span className="admin-kpi-label">Cash collected (net receipts)</span>
                <span className="admin-pill is-ok">VND</span>
              </div>
              <strong className="admin-kpi-value">{formatVnd(finance.revenue_vnd)}</strong>
              <div className="admin-kpi-meta">
                <span>payOS: {formatVnd(finance.payos_revenue_vnd ?? 0)} · Manual: {formatVnd(finance.manual_revenue_vnd ?? 0)}</span>
                {(finance.refunds_vnd ?? 0) > 0 && <span>Refunds: −{formatVnd(finance.refunds_vnd ?? 0)}</span>}
              </div>
            </article>
            <article className="admin-kpi-card">
              <div className="admin-kpi-toprow">
                <span className="admin-kpi-label">Contribution profit</span>
                <span className="admin-pill">N/A</span>
              </div>
              <strong className="admin-kpi-value">N/A</strong>
              <div className="admin-kpi-meta"><span>No reliable revenue recognition or full operating cost data</span></div>
            </article>
            <article className="admin-kpi-card">
              <div className="admin-kpi-toprow">
                <span className="admin-kpi-label">Outstanding Exposure</span>
                <span className="admin-pill">Liability</span>
              </div>
              <strong className="admin-kpi-value">{formatRc(outstandingCredits)} RC</strong>
              <div className="admin-kpi-meta">
                <span>Est. API liability: {formatVnd(outstandingApiCostVnd)}</span>
                <span>Unexpired unspent wallet balances</span>
              </div>
            </article>
          </div>
          {finance.cost_note && <p className="admin-hint" style={{ marginTop: '0.5rem' }}>{finance.cost_note}</p>}
        </section>
        );
      })()}

      <AdminPaymentsPanel
        token={token}
        paymentStatus={paymentStatus}
        orders={paymentOrders}
        finance={finance}
        users={users}
        onRefresh={async () => {
          await loadAll();
          onUpdated();
        }}
        onExportCsv={handleExportCsv}
        onNotify={(msg) => {
          setError(null);
          setNotice(msg);
        }}
        onError={(msg) => {
          setNotice(null);
          setError(msg);
        }}
      />

      {/* Manual Grant & Uncertain Hold Reconciliation */}
      <div className="admin-two-col">
        {grantPlanSection}

        <form className="admin-card" onSubmit={(e) => void handleReconcileHold(e)}>
          <div className="admin-card-head">
            <div>
              <h3>
                <Scale size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                Uncertain Hold Reconciliation ({finance?.uncertain_attempts?.length ?? 0})
              </h3>
              <p>Settle dispatched/uncertain holds atomically using verified tokens, evidence, and reason.</p>
            </div>
          </div>

          {(finance?.uncertain_attempts?.length ?? 0) > 0 ? (
            <div className="admin-table-scroll">
              <table className="admin-table is-compact admin-table-mobile-cards">
                <thead>
                  <tr>
                    <th>Hold ID</th>
                    <th>Owner</th>
                    <th>Model</th>
                    <th>Reserved</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {finance!.uncertain_attempts!.map((attempt) => (
                    <tr key={attempt.hold_id}>
                      <td data-label="Hold ID" className="admin-mono">{attempt.hold_id.slice(0, 14)}</td>
                      <td data-label="Owner" className="admin-mono">{attempt.owner_id}</td>
                      <td data-label="Model" className="admin-mono">{attempt.model}</td>
                      <td data-label="Reserved" className="admin-mono">{renderMoney(attempt.reserved_cost_usd)}</td>
                      <td data-label="Action">
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() =>
                            setReconcileForm((p) => ({
                              ...p,
                              hold_id: attempt.hold_id,
                              idempotency_key: createIdempotencyKey('reconcile'),
                            }))
                          }
                        >
                          Select
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="admin-hint">No uncertain holds currently awaiting reconciliation.</p>
          )}

          <div className="admin-limits-grid">
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Hold ID</span>
              <input
                type="text"
                placeholder="hold_..."
                value={reconcileForm.hold_id}
                onChange={(e) => setReconcileForm((p) => ({ ...p, hold_id: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Verified Input Tokens</span>
              <input
                type="number"
                min="0"
                value={reconcileForm.input_tokens}
                onChange={(e) => setReconcileForm((p) => ({ ...p, input_tokens: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Verified Output Tokens</span>
              <input
                type="number"
                min="0"
                value={reconcileForm.output_tokens}
                onChange={(e) => setReconcileForm((p) => ({ ...p, output_tokens: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Cached Input Tokens</span>
              <input
                type="number"
                min="0"
                value={reconcileForm.cached_tokens}
                onChange={(e) => setReconcileForm((p) => ({ ...p, cached_tokens: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Reasoning Tokens</span>
              <input
                type="number"
                min="0"
                value={reconcileForm.reasoning_tokens}
                onChange={(e) => setReconcileForm((p) => ({ ...p, reasoning_tokens: e.target.value }))}
                required
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Evidence Reference *</span>
              <input
                type="text"
                minLength={3}
                maxLength={256}
                placeholder="e.g. provider-invoice-inv-2026-001 or gateway-log-id"
                value={reconcileForm.evidence_ref}
                onChange={(e) => setReconcileForm((p) => ({ ...p, evidence_ref: e.target.value }))}
                required
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Reconciliation Reason *</span>
              <input
                type="text"
                minLength={3}
                maxLength={1000}
                placeholder="Why these verified token counts / zero-cost proof apply"
                value={reconcileForm.reason}
                onChange={(e) => setReconcileForm((p) => ({ ...p, reason: e.target.value }))}
                required
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Idempotency Key</span>
              <div className="admin-inline-input">
                <input
                  type="text"
                  minLength={8}
                  maxLength={128}
                  value={reconcileForm.idempotency_key}
                  onChange={(e) => setReconcileForm((p) => ({ ...p, idempotency_key: e.target.value }))}
                  required
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setReconcileForm((p) => ({ ...p, idempotency_key: createIdempotencyKey('reconcile') }))}
                >
                  New Key
                </button>
              </div>
            </label>
          </div>

          <label className="admin-checkbox-row">
            <input
              type="checkbox"
              checked={reconcileForm.verified_zero_cost}
              onChange={(e) => setReconcileForm((p) => ({ ...p, verified_zero_cost: e.target.checked }))}
            />
            <span>Explicitly verified $0 actual cost (required if settling 0 input &amp; 0 output tokens)</span>
          </label>

          <div className="admin-form-actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              <span>{busy === 'reconcile' ? 'Reconciling…' : 'Reconcile hold'}</span>
            </button>
          </div>
        </form>
      </div>

      {/* Lifetime Finance Breakdown by Model / Account / Run */}
      {finance?.breakdown && (
        <section className="admin-card" aria-label="Lifetime finance breakdown">
          <div className="admin-card-head admin-card-head-row">
            <div>
              <h3>Lifetime Finance Breakdown</h3>
              <p>All-time API cost, service charge, billed RC, and cash revenue grouped by {breakdownDim.replace('_', ' ')}.</p>
            </div>
            <div className="admin-seg" role="group" aria-label="Breakdown dimension">
              {([
                ['model', 'By Model'],
                ['owner_id', 'By Account'],
                ['run_id', 'By Run'],
              ] as const).map(([dim, label]) => (
                <button
                  key={dim}
                  type="button"
                  className={`admin-seg-btn ${breakdownDim === dim ? 'is-active' : ''}`}
                  aria-pressed={breakdownDim === dim}
                  onClick={() => setBreakdownDim(dim)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {breakdownRows.length === 0 ? (
            <p className="admin-hint">No ledger breakdown recorded yet.</p>
          ) : (
            <div className="admin-table-scroll">
              <table className="admin-table is-compact">
                <thead>
                  <tr>
                    <th>{breakdownDim === 'model' ? 'Model' : breakdownDim === 'owner_id' ? 'Account' : 'Run ID'}</th>
                    <th>Attempts</th>
                    <th>Known estimated API cost</th>
                    <th>Service Charge</th>
                    <th>Debited RC</th>
                    {breakdownDim === 'owner_id' && <th>Cash Revenue</th>}
                    <th>Flags</th>
                  </tr>
                </thead>
                <tbody>
                  {breakdownRows.slice(0, 25).map((row, idx) => {
                    const attempts = Number(row.attempts ?? 0);
                    const unpriced = Number(row.unpriced_attempts ?? 0);
                    const allUnpriced = attempts > 0 && unpriced === attempts;
                    return (
                    <tr key={String(row[breakdownDim] ?? idx)}>
                      <td className="admin-mono">{String(row[breakdownDim] ?? '—')}</td>
                      <td className="admin-mono">{attempts.toLocaleString()}</td>
                      <td className="admin-mono">{allUnpriced ? 'Unpriced' : renderMoney(Number(row.actual_api_cost_usd ?? 0))}</td>
                      <td className="admin-mono">{renderMoney(Number(row.service_charge_usd ?? 0))}</td>
                      <td className="admin-mono">{formatRc(Number(row.credits_debited ?? 0))}</td>
                      {breakdownDim === 'owner_id' && (
                        <td className="admin-mono">{formatVnd(Number(row.revenue_vnd ?? 0))}</td>
                      )}
                      <td>
                        {!allUnpriced && Boolean(row.has_estimated_cost) && <span className="admin-pill is-accent">Est.</span>}
                        {unpriced > 0 && (
                          <span className="admin-pill is-warn" style={{ marginLeft: !allUnpriced && Boolean(row.has_estimated_cost) ? 4 : 0 }}>
                            {unpriced} unpriced
                          </span>
                        )}
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
};
