import React, { useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  CreditCard,
  Download,
  QrCode,
  RefreshCw,
  Scale,
  ShieldCheck,
} from 'lucide-react';
import {
  CreditsApiError,
  adjustAdminUserCredits,
  confirmAdminPayosWebhook,
  createIdempotencyKey,
  formatRc,
  formatUnixDateTime,
  reconcileAdminPaymentOrder,
  type AdminOperationsFinance,
  type AdminPaymentStatus,
  type OperationsExportKind,
  type PaymentOrder,
} from '../credits-api.ts';
import { formatVnd } from './AdminCharts.tsx';

interface AdminPaymentsPanelProps {
  token: string;
  paymentStatus: AdminPaymentStatus | null;
  orders: PaymentOrder[];
  finance: AdminOperationsFinance | null;
  users: Array<{ account_id: string; email: string; full_name?: string }>;
  onRefresh: () => Promise<void>;
  onExportCsv: (kind: OperationsExportKind) => Promise<void>;
  onNotify: (msg: string) => void;
  onError: (msg: string) => void;
}

export const AdminPaymentsPanel: React.FC<AdminPaymentsPanelProps> = ({
  token,
  paymentStatus,
  orders,
  finance,
  users,
  onRefresh,
  onExportCsv,
  onNotify,
  onError,
}) => {
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [busy, setBusy] = useState<string | null>(null);
  const [copiedWebhook, setCopiedWebhook] = useState(false);
  const [webhookInput, setWebhookInput] = useState('');
  const [reconcileOrderId, setReconcileOrderId] = useState<string | null>(null);
  const [reconcileReason, setReconcileReason] = useState('Verified bank settlement in payOS dashboard');
  const [reconcileAmount, setReconcileAmount] = useState('');

  const [adjustForm, setAdjustForm] = useState({
    owner_id: '',
    amount_credits: '',
    kind: 'adjustment' as 'adjustment' | 'refund' | 'revocation',
    reason: '',
    days: '30',
    revenue_vnd_delta: '0',
    order_id: '',
    revoke_plan: false,
    idempotency_key: createIdempotencyKey('adjust'),
  });

  const filteredOrders = statusFilter === 'all' ? orders : orders.filter((o) => o.status === statusFilter);
  const recentTx = finance?.recent_transactions ?? [];

  const handleCopyWebhook = async () => {
    if (!paymentStatus?.webhook_url) return;
    try {
      await navigator.clipboard.writeText(paymentStatus.webhook_url);
      setCopiedWebhook(true);
      window.setTimeout(() => setCopiedWebhook(false), 1800);
    } catch {
      // Ignore clipboard failure
    }
  };

  const handleConfirmWebhook = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy('confirm-webhook');
    try {
      const res = await confirmAdminPayosWebhook(token, webhookInput.trim() || undefined);
      onNotify(`Confirmed payOS webhook URL: ${res.webhook_url}`);
      await onRefresh();
    } catch (err) {
      onError(err instanceof CreditsApiError ? err.detail : 'Unable to confirm webhook with payOS.');
    } finally {
      setBusy(null);
    }
  };

  const handleOrderAction = async (
    order: PaymentOrder,
    action: 'sync' | 'fulfill' | 'mark_cancelled' | 'mark_failed',
    reason = 'Admin payment reconciliation',
    paidAmountVnd?: number,
  ) => {
    setBusy(`${action}-${order.order_id}`);
    try {
      const res = await reconcileAdminPaymentOrder(token, order.order_id, {
        action,
        reason,
        ...(paidAmountVnd ? { paid_amount_vnd: paidAmountVnd } : {}),
      });
      onNotify(`Order #${res.order.order_code}: ${res.action} (${res.order.status}).`);
      setReconcileOrderId(null);
      await onRefresh();
    } catch (err) {
      onError(err instanceof CreditsApiError ? err.detail : 'Unable to reconcile payment order.');
    } finally {
      setBusy(null);
    }
  };

  const handleAdjustSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const ownerId = adjustForm.owner_id.trim();
    const amount = Number(adjustForm.amount_credits);
    if (!ownerId || !Number.isFinite(amount) || amount === 0) {
      onError('Select an account ID and enter a non-zero Credit adjustment.');
      return;
    }
    setBusy('adjust');
    try {
      const res = await adjustAdminUserCredits(token, ownerId, {
        amount_credits: amount,
        kind: adjustForm.kind,
        reason: adjustForm.reason.trim(),
        days: amount > 0 && adjustForm.days.trim() ? Math.round(Number(adjustForm.days)) : null,
        revenue_vnd_delta: Math.round(Number(adjustForm.revenue_vnd_delta) || 0),
        order_id: adjustForm.order_id.trim() || null,
        revoke_plan: amount < 0 ? adjustForm.revoke_plan : false,
        idempotency_key: adjustForm.idempotency_key.trim() || createIdempotencyKey('adjust'),
      });
      onNotify(
        `Applied ${res.kind} (${res.amount_credits > 0 ? '+' : ''}${formatRc(res.amount_credits)} RC) for ${res.owner_id}. Available: ${formatRc(res.after_available_credits)} RC.`,
      );
      setAdjustForm((p) => ({
        ...p,
        amount_credits: '',
        reason: '',
        revenue_vnd_delta: '0',
        order_id: '',
        revoke_plan: false,
        idempotency_key: createIdempotencyKey('adjust'),
      }));
      await onRefresh();
    } catch (err) {
      onError(err instanceof CreditsApiError ? err.detail : 'Unable to apply manual Credit adjustment.');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="admin-panel-stack">
      {/* payOS Connection Status & Manual Credit Adjustments */}
      <div className="admin-two-col">
        <section className="admin-card" aria-label="payOS connection status">
          <div className="admin-card-head admin-card-head-row">
            <div>
              <h3>
                <QrCode size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                payOS VietQR Gateway
              </h3>
              <p>Live provider readiness, webhook endpoint, and order totals.</p>
            </div>
            <span className={`admin-pill ${paymentStatus?.payments_enabled ? 'is-ok' : 'is-warn'}`}>
              {paymentStatus?.payments_enabled ? 'Active' : 'Gated / Disabled'}
            </span>
          </div>

          {paymentStatus ? (
            <div className="admin-panel-stack" style={{ gap: '0.75rem' }}>
              <div className="admin-kv-list">
                <div className="admin-kv-row">
                  <span>Environment</span>
                  <strong className="admin-mono">{paymentStatus.environment}</strong>
                </div>
                <div className="admin-kv-row">
                  <span>Credentials (ID / API / Checksum)</span>
                  <strong className="admin-mono">
                    {paymentStatus.client_id_configured ? 'OK' : 'Missing'} /{' '}
                    {paymentStatus.api_key_configured ? 'OK' : 'Missing'} /{' '}
                    {paymentStatus.checksum_key_configured ? 'OK' : 'Missing'}
                  </strong>
                </div>
                <div className="admin-kv-row">
                  <span>Orders (Paid / Pending / Review)</span>
                  <strong className="admin-mono">
                    {paymentStatus.orders_summary.paid_orders ?? 0} / {paymentStatus.orders_summary.pending_orders ?? 0} /{' '}
                    {paymentStatus.orders_summary.review_orders ?? 0}
                  </strong>
                </div>
                <div className="admin-kv-row">
                  <span>Last Webhook</span>
                  <strong className="admin-mono">
                    {paymentStatus.last_webhook
                      ? `${paymentStatus.last_webhook.processing_status} (${formatUnixDateTime(paymentStatus.last_webhook.received_at)})`
                      : 'None recorded yet'}
                  </strong>
                </div>
              </div>

              <div className="admin-inline-input">
                <input type="text" readOnly value={paymentStatus.webhook_url} aria-label="payOS webhook URL" />
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => void handleCopyWebhook()}>
                  {copiedWebhook ? <Check size={13} /> : <Copy size={13} />}
                  <span>{copiedWebhook ? 'Copied' : 'Copy'}</span>
                </button>
              </div>

              {paymentStatus.warnings.length > 0 && (
                <div className="admin-banner is-warn">
                  <AlertTriangle size={15} aria-hidden="true" />
                  <div className="admin-banner-copy">
                    {paymentStatus.warnings.map((w) => (
                      <span key={w}>{w}</span>
                    ))}
                  </div>
                </div>
              )}

              <form onSubmit={(e) => void handleConfirmWebhook(e)} className="admin-inline-input">
                <input
                  type="url"
                  placeholder="https://your-tunnel-or-domain.trycloudflare.com/api/v1/payments/payos/webhook"
                  value={webhookInput}
                  onChange={(e) => setWebhookInput(e.target.value)}
                />
                <button type="submit" className="btn btn-secondary btn-sm" disabled={busy !== null}>
                  <ShieldCheck size={13} aria-hidden="true" />
                  <span>{busy === 'confirm-webhook' ? 'Confirming…' : 'Confirm Webhook'}</span>
                </button>
              </form>
            </div>
          ) : (
            <p className="admin-hint">Loading payment gateway status…</p>
          )}
        </section>

        {/* Manual Positive / Negative Credit Adjustments & Refunds */}
        <form className="admin-card" onSubmit={(e) => void handleAdjustSubmit(e)}>
          <div className="admin-card-head">
            <div>
              <h3>
                <Scale size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                Manual Credit Adjustment &amp; Refund
              </h3>
              <p>Add (+) or deduct (−) Credits using FEFO lots with mandatory reason and immutable audit log.</p>
            </div>
          </div>

          <div className="admin-limits-grid">
            <label>
              <span>Account ID *</span>
              <input
                type="text"
                list="admin-adjust-accounts"
                placeholder="acct_..."
                value={adjustForm.owner_id}
                onChange={(e) => setAdjustForm((p) => ({ ...p, owner_id: e.target.value }))}
                required
              />
              <datalist id="admin-adjust-accounts">
                {users.map((u) => (
                  <option key={u.account_id} value={u.account_id}>
                    {u.email}
                  </option>
                ))}
              </datalist>
            </label>
            <label>
              <span>Adjustment Type</span>
              <select
                value={adjustForm.kind}
                onChange={(e) =>
                  setAdjustForm((p) => ({
                    ...p,
                    kind: e.target.value as 'adjustment' | 'refund' | 'revocation',
                  }))
                }
              >
                <option value="adjustment">Manual Adjustment</option>
                <option value="refund">Payment Refund</option>
                <option value="revocation">Credit Revocation</option>
              </select>
            </label>
            <label>
              <span>Credits Delta (+ or −) *</span>
              <input
                type="number"
                step="0.001"
                placeholder="e.g. 500 or -5000"
                value={adjustForm.amount_credits}
                onChange={(e) => setAdjustForm((p) => ({ ...p, amount_credits: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Cash VND Delta (+ or −)</span>
              <input
                type="number"
                step="1000"
                value={adjustForm.revenue_vnd_delta}
                onChange={(e) => setAdjustForm((p) => ({ ...p, revenue_vnd_delta: e.target.value }))}
              />
            </label>
            <label>
              <span>Lifetime Days (if +Credits)</span>
              <input
                type="number"
                min="1"
                max="3650"
                value={adjustForm.days}
                onChange={(e) => setAdjustForm((p) => ({ ...p, days: e.target.value }))}
              />
            </label>
            <label>
              <span>Order ID (optional)</span>
              <input
                type="text"
                placeholder="ord_..."
                value={adjustForm.order_id}
                onChange={(e) => setAdjustForm((p) => ({ ...p, order_id: e.target.value }))}
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Mandatory Reason *</span>
              <input
                type="text"
                minLength={3}
                maxLength={1000}
                placeholder="e.g. Refund for duplicate transfer or goodwill compensation"
                value={adjustForm.reason}
                onChange={(e) => setAdjustForm((p) => ({ ...p, reason: e.target.value }))}
                required
              />
            </label>
          </div>

          {Number(adjustForm.amount_credits) < 0 && (
            <label className="admin-checkbox-row">
              <input
                type="checkbox"
                checked={adjustForm.revoke_plan}
                onChange={(e) => setAdjustForm((p) => ({ ...p, revoke_plan: e.target.checked }))}
              />
              <span>Also revert account plan to Free (for full subscription refunds)</span>
            </label>
          )}

          <div className="admin-form-actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              <CheckCircle2 size={14} aria-hidden="true" />
              <span>{busy === 'adjust' ? 'Applying…' : 'Apply Adjustment'}</span>
            </button>
          </div>
        </form>
      </div>

      {/* Payment Orders & Reconciliation Table */}
      <section className="admin-card" aria-label="payOS payment orders and reconciliation">
        <div className="admin-card-head admin-card-head-row">
          <div>
            <h3>
              <CreditCard size={15} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
              payOS Payment Orders ({filteredOrders.length})
            </h3>
            <p>Monitor VietQR orders, sync with payOS API, and reconcile late or mismatched payments.</p>
          </div>
          <div className="admin-row-actions">
            <div className="admin-seg" role="group" aria-label="Filter payment orders">
              {(['all', 'pending', 'paid', 'late_payment', 'amount_mismatch', 'expired', 'cancelled'] as const).map(
                (st) => (
                  <button
                    key={st}
                    type="button"
                    className={`admin-seg-btn ${statusFilter === st ? 'is-active' : ''}`}
                    onClick={() => setStatusFilter(st)}
                  >
                    {st.replace('_', ' ')}
                  </button>
                ),
              )}
            </div>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void onExportCsv('payments')}>
              <Download size={13} aria-hidden="true" />
              <span>CSV</span>
            </button>
          </div>
        </div>

        {filteredOrders.length === 0 ? (
          <p className="admin-hint">No payment orders in this view yet.</p>
        ) : (
          <div className="admin-table-scroll">
            <table className="admin-table is-compact admin-table-mobile-cards">
              <thead>
                <tr>
                  <th>Order Code</th>
                  <th>Account</th>
                  <th>Plan</th>
                  <th>Amount (VND)</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredOrders.map((po) => {
                  const needsReview = po.status === 'late_payment' || po.status === 'amount_mismatch';
                  const isReconciling = reconcileOrderId === po.order_id;
                  return (
                    <React.Fragment key={po.order_id}>
                      <tr>
                        <td data-label="Order Code" className="admin-mono">#{po.order_code}</td>
                        <td data-label="Account" className="admin-mono">{po.owner_email || po.owner_id}</td>
                        <td data-label="Plan">
                          {po.plan_id.toUpperCase()} (+{po.credits_to_grant.toLocaleString()} RC)
                        </td>
                        <td data-label="Amount" className="admin-mono">
                          {formatVnd(po.amount_vnd)}
                          {po.paid_amount_vnd > 0 && po.paid_amount_vnd !== po.amount_vnd
                            ? ` (paid ${formatVnd(po.paid_amount_vnd)})`
                            : ''}
                        </td>
                        <td data-label="Status">
                          <span
                            className={`admin-pill ${
                              po.status === 'paid'
                                ? 'is-ok'
                                : needsReview
                                  ? 'is-warn'
                                  : po.status === 'pending'
                                    ? 'is-accent'
                                    : 'is-danger'
                            }`}
                          >
                            {po.status}
                          </span>
                        </td>
                        <td data-label="Created" className="admin-mono">{formatUnixDateTime(po.created_at)}</td>
                        <td data-label="Actions">
                          <div className="admin-row-actions">
                            {po.status !== 'paid' && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={busy !== null}
                                onClick={() => void handleOrderAction(po, 'sync')}
                              >
                                <RefreshCw size={12} aria-hidden="true" />
                                <span>Sync</span>
                              </button>
                            )}
                            {po.status !== 'paid' && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={busy !== null}
                                onClick={() => {
                                  setReconcileOrderId(isReconciling ? null : po.order_id);
                                  setReconcileAmount(String(po.paid_amount_vnd || po.amount_vnd));
                                }}
                              >
                                Reconcile
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isReconciling && (
                        <tr>
                          <td colSpan={7}>
                            <div className="admin-inline-input" style={{ padding: '6px 0', flexWrap: 'wrap' }}>
                              <input
                                type="number"
                                min="1"
                                placeholder="Paid VND"
                                value={reconcileAmount}
                                onChange={(e) => setReconcileAmount(e.target.value)}
                                style={{ maxWidth: 140 }}
                              />
                              <input
                                type="text"
                                placeholder="Reconciliation reason (min 3 chars)"
                                value={reconcileReason}
                                onChange={(e) => setReconcileReason(e.target.value)}
                              />
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                disabled={busy !== null}
                                onClick={() =>
                                  void handleOrderAction(
                                    po,
                                    'fulfill',
                                    reconcileReason.trim() || 'Admin manual fulfillment',
                                    Number(reconcileAmount) || po.amount_vnd,
                                  )
                                }
                              >
                                Approve &amp; Fulfill
                              </button>
                              <button
                                type="button"
                                className="btn btn-danger btn-sm"
                                disabled={busy !== null}
                                onClick={() =>
                                  void handleOrderAction(
                                    po,
                                    'mark_cancelled',
                                    reconcileReason.trim() || 'Admin marked cancelled',
                                  )
                                }
                              >
                                Mark Cancelled
                              </button>
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Immutable Credit Ledger */}
      <section className="admin-card" aria-label="Platform credit ledger">
        <div className="admin-card-head admin-card-head-row">
          <div>
            <h3>Immutable Credit Ledger (Latest {recentTx.length})</h3>
            <p>All credit grants, adjustments, refunds, holds, and settlements across accounts.</p>
          </div>
          <div className="admin-row-actions">
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void onExportCsv('transactions')}>
              <Download size={13} aria-hidden="true" />
              <span>Transactions CSV</span>
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void onExportCsv('lots')}>
              <Download size={13} aria-hidden="true" />
              <span>Lots CSV</span>
            </button>
          </div>
        </div>

        {recentTx.length === 0 ? (
          <p className="admin-hint">No credit transactions recorded yet.</p>
        ) : (
          <div className="admin-table-scroll">
            <table className="admin-table is-compact">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Account</th>
                  <th>Kind</th>
                  <th>Credits</th>
                  <th>Revenue (VND)</th>
                  <th>Idempotency / Ref</th>
                </tr>
              </thead>
              <tbody>
                {recentTx.slice(0, 30).map((tx) => (
                  <tr key={tx.transaction_id}>
                    <td className="admin-mono">{formatUnixDateTime(tx.created_at)}</td>
                    <td className="admin-mono">{tx.owner_email || tx.owner_id}</td>
                    <td><span className="admin-pill">{tx.kind}</span></td>
                    <td className="admin-mono">
                      {tx.credits > 0 ? `+${formatRc(tx.credits)}` : formatRc(tx.credits)} RC
                    </td>
                    <td className="admin-mono">{tx.revenue_vnd !== 0 ? formatVnd(tx.revenue_vnd) : '—'}</td>
                    <td className="admin-mono">{tx.idempotency_key.slice(0, 28)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};
