import React, { useEffect, useRef, useState } from 'react';
import { MotionConfig, motion } from 'motion/react';
import QRCode from 'qrcode';
import {
  AlertCircle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  CreditCard,
  Download,
  ExternalLink,
  Lock,
  QrCode,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import {
  CreditsApiError,
  cancelPaymentOrder,
  createIdempotencyKey,
  createPaymentOrder,
  fetchPlanSummary,
  fetchPublicPlans,
  formatRc,
  formatUnixDateTime,
  type PaymentOrder,
  type PlanSummary,
  type PublicPlanSpec,
} from '../credits-api.ts';
import { useI18n } from '../i18n.tsx';
import type { CheckoutPlanId } from '../navigation.ts';
import type { ThemeMode } from '../types.ts';
import { BrandLogo } from './BrandMark.tsx';
import { PlanBenefitsPanel } from './PlanBenefitsPanel.tsx';
import { formatLocalizedPriceFromVnd } from './PricingPlans.tsx';
import { ThemeSwitcher } from './ThemeSwitcher.tsx';
import { keepPaymentOrder, usePaymentStatus } from '../usePaymentStatus';
import './CheckoutModal.css';

interface PaymentPortalViewProps {
  planId: CheckoutPlanId;
  userEmail: string;
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  onSelectPlan: (planId: CheckoutPlanId) => void;
  onBackHome: () => void;
  onOpenUsage: () => void;
  onOpenWorkspace: () => void;
}

function formatCountdownMmSs(secondsLeft: number): string {
  const clamped = Math.max(0, Math.floor(secondsLeft));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export const PaymentPortalView: React.FC<PaymentPortalViewProps> = ({
  planId,
  userEmail,
  theme,
  onSelectTheme,
  onSelectPlan,
  onBackHome,
  onOpenUsage,
  onOpenWorkspace,
}) => {
  const { locale, t } = useI18n();
  const translate = useRef(t);
  translate.current = t;
  const [plans, setPlans] = useState<PublicPlanSpec[]>([]);
  const [paymentsEnabled, setPaymentsEnabled] = useState<boolean | null>(null);
  const [usdToVndRate, setUsdToVndRate] = useState<number>(25_400);
  const [planState, setPlanState] = useState<PlanSummary | null>(null);
  const [planLoaded, setPlanLoaded] = useState(false);
  const [stage, setStage] = useState<'benefits' | 'payment'>('benefits');
  const [order, setOrder] = useState<PaymentOrder | null>(null);
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedField, setCopiedField] = useState<string | null>(null);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [creationRetry, setCreationRetry] = useState(0);
  const [attemptKey, setAttemptKey] = useState(() => createIdempotencyKey(`portal_${planId}`));

  const currentPlanKey = String(planState?.plan || 'free').toLowerCase();
  const hasActivePro = currentPlanKey === 'pro';
  const hasActiveMax = currentPlanKey === 'max' || currentPlanKey === 'ultimate';
  const blockedDuplicatePro = hasActivePro && planId === 'pro';
  const requiresAdminForMax = (hasActivePro || hasActiveMax) && planId === 'max';
  const blockedByExistingPlan = hasActiveMax || blockedDuplicatePro || requiresAdminForMax;

  useEffect(() => {
    setStage('benefits');
    setOrder(null);
    setQrDataUrl(null);
    setError(null);
    setLoading(false);
    setAttemptKey(createIdempotencyKey(`portal_${planId}`));
  }, [planId]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.allSettled([
      fetchPublicPlans(controller.signal),
      fetchPlanSummary(controller.signal),
    ]).then(([pubRes, sumRes]) => {
      if (controller.signal.aborted) return;
      if (pubRes.status === 'fulfilled') {
        setPlans(pubRes.value.plans);
        setPaymentsEnabled(Boolean(pubRes.value.payments_enabled));
        if (typeof pubRes.value.usd_to_vnd_rate === 'number' && Number.isFinite(pubRes.value.usd_to_vnd_rate) && pubRes.value.usd_to_vnd_rate > 0) {
          setUsdToVndRate(pubRes.value.usd_to_vnd_rate);
        }
      } else {
        setPaymentsEnabled(true);
      }
      if (sumRes.status === 'fulfilled') {
        setPlanState(sumRes.value);
      }
      setPlanLoaded(true);
    });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!planLoaded || stage !== 'payment') {
      if (planLoaded && stage !== 'payment') setLoading(false);
      return;
    }
    if (blockedByExistingPlan) {
      setLoading(false);
      setOrder(null);
      setError(null);
      return;
    }
    if (order) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    void createPaymentOrder(planId, attemptKey)
      .then((res) => {
        if (!cancelled) setOrder(res.order);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof CreditsApiError ? err.detail : translate.current('pay.startErr'));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [planLoaded, stage, blockedByExistingPlan, planId, attemptKey, creationRetry]);

  useEffect(() => {
    const rawQr = order?.qr_code;
    if (!rawQr) {
      setQrDataUrl(null);
      return;
    }
    let active = true;
    void QRCode.toDataURL(rawQr, {
      width: 440,
      margin: 2,
      errorCorrectionLevel: 'M',
      color: { dark: '#09090b', light: '#ffffff' },
    })
      .then((url) => {
        if (active) setQrDataUrl(url);
      })
      .catch(() => {
        if (active) setQrDataUrl(null);
      });
    return () => {
      active = false;
    };
  }, [order?.qr_code]);

  useEffect(() => {
    if (!order || (order.status !== 'pending' && order.status !== 'processing')) return;
    const timer = window.setInterval(() => {
      setNowSec(Math.floor(Date.now() / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [order?.order_id, order?.status]);

  const { checking, refresh: syncStatus } = usePaymentStatus({
    orderId: order?.order_id,
    status: order?.status,
    enabled: stage === 'payment' && !cancelling,
    onOrder: next => setOrder(previous => keepPaymentOrder(previous, next)),
    onError: err => setError(err ? (err instanceof CreditsApiError ? err.detail : t('pay.verifyErr')) : null),
  });

  const handleCopy = async (label: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(label);
      window.setTimeout(() => setCopiedField((prev) => (prev === label ? null : prev)), 1800);
    } catch {
      // Clipboard blocked
    }
  };

  const handleCancelOrder = async () => {
    if (!order || cancelling) return;
    setCancelling(true);
    setError(null);
    try {
      const res = await cancelPaymentOrder(order.order_id);
      setOrder(previous => keepPaymentOrder(previous, res.order));
    } catch (err) {
      setError(err instanceof CreditsApiError ? err.detail : t('pay.cancelErr'));
    } finally {
      setCancelling(false);
    }
  };

  const handleRetryNewOrder = () => {
    setOrder(null);
    setQrDataUrl(null);
    setError(null);
    if (order) setAttemptKey(createIdempotencyKey(`portal_${planId}`));
    else setCreationRetry(value => value + 1);
  };

  const activeSpec = plans.find((p) => p.id === planId);
  const planTitle = planId === 'max' ? 'Research Max' : 'Research Pro';
  const displayAmountVnd = order?.amount_vnd ?? activeSpec?.price_vnd ?? (planId === 'max' ? 100_000 : 50_000);
  const localizedPrice = formatLocalizedPriceFromVnd(displayAmountVnd, locale, usdToVndRate);
  const secondsLeft = order ? Math.max(0, Math.floor(order.expires_at - nowSec)) : 0;
  const isPending = order?.status === 'pending' || order?.status === 'processing';
  const isPaid = order?.status === 'paid';
  const isTerminalError =
    order && ['expired', 'cancelled', 'failed', 'amount_mismatch', 'late_payment'].includes(order.status);
  const quota5h = activeSpec ? `${Math.round(activeSpec.tokens_5h / 1_000_000)}M` : (planId === 'max' ? '3M' : '1M');
  const quota7d = activeSpec ? `${Math.round(activeSpec.tokens_7d / 1_000_000)}M` : (planId === 'max' ? '30M' : '10M');
  const creditsAmount = order?.credits_to_grant ?? activeSpec?.credits ?? (planId === 'max' ? 15_000 : 5_000);
  const durationDays = order?.duration_days ?? activeSpec?.duration_days ?? 30;
  const stepLabels = [t('pay.stepChoose'), t('pay.stepPay'), t('pay.stepConfirm')];
  const activeStep = stage === 'benefits' ? 1 : isPaid ? 3 : 2;

  return (
    <MotionConfig reducedMotion="user">
    <div className="pl-portal-shell">
      <header className="pl-portal-topbar">
        <div className="pl-portal-topbar-inner">
          <div className="pl-portal-topbar-left">
            <button type="button" className="pl-portal-brand" onClick={onBackHome}>
              <BrandLogo size={20} />
              <span>Semagist</span>
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onBackHome}>
              <ArrowLeft size={14} aria-hidden="true" />
              <span>{t('pay.portalBackHome')}</span>
            </button>
          </div>
          <div className="pl-portal-topbar-right">
            <span className="pl-portal-user-pill" title={userEmail}>
              {userEmail}
            </span>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenUsage}>
              <CreditCard size={14} aria-hidden="true" />
              <span>{t('pay.openUsageBtn')}</span>
            </button>
            <ThemeSwitcher theme={theme} onSelectTheme={onSelectTheme} compact />
          </div>
        </div>
      </header>

      <main className="pl-portal-main">
        <div className="pl-portal-intro">
          <div className="pl-portal-intro-copy">
            <span className="pl-checkout-kicker">
              <QrCode size={13} aria-hidden="true" />
              <span>{t('pay.portalBadge')}</span>
            </span>
            <h1>{t('pay.completeTitle')}</h1>
            <p>{t('pay.completeSub')}</p>
          </div>

          <div className="pl-portal-plan-tabs" role="tablist" aria-label="Plan">
            {(['pro', 'max'] as const).map((tier) => {
              const isSubscribedTier = (tier === 'pro' && hasActivePro) || (tier === 'max' && hasActiveMax);
              const disableProTab = tier === 'pro' && (hasActivePro || hasActiveMax);
              return (
                <button
                  key={tier}
                  type="button"
                  role="tab"
                  disabled={disableProTab}
                  aria-selected={planId === tier}
                  className={`pl-portal-plan-tab ${planId === tier ? 'is-active' : ''} ${disableProTab ? 'is-locked' : ''}`}
                  onClick={() => onSelectPlan(tier)}
                >
                  <span>{tier === 'max' ? 'Research Max' : 'Research Pro'}</span>
                  {isSubscribedTier && (
                    <span className="pl-tab-active-chip">{t('pay.activeChip')}</span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        <ol className="pl-portal-steps" aria-label={t('pay.stepPay')}>
          {stepLabels.map((label, idx) => {
            const stepNum = idx + 1;
            const done = stepNum < activeStep || (isPaid && stepNum === 3);
            const current = stepNum === activeStep && !isPaid;
            return (
              <li
                key={label}
                className={`pl-portal-step ${done ? 'is-done' : ''} ${current ? 'is-current' : ''}`}
                aria-current={current ? 'step' : undefined}
              >
                <span className="pl-portal-step-dot" aria-hidden="true">
                  {done ? <Check size={12} strokeWidth={2.6} /> : stepNum}
                </span>
                <span className="pl-portal-step-label">{label}</span>
              </li>
            );
          })}
        </ol>

        <section className="pl-portal-card" aria-label={`${planTitle} checkout`}>
          <div className="pl-checkout-body">
            {paymentsEnabled === false && !blockedByExistingPlan && (
              <div className="pl-checkout-banner is-error" role="alert">
                <AlertCircle size={16} aria-hidden="true" />
                <span>{t('pay.portalUnavailable')}</span>
              </div>
            )}

            {error && !blockedByExistingPlan && (
              <div className="pl-checkout-banner is-error" role="alert">
                <AlertCircle size={16} aria-hidden="true" />
                <span>{error}</span>
              </div>
            )}

            {!planLoaded || (stage === 'payment' && loading && !blockedByExistingPlan) ? (
              <div className="pl-checkout-loading" role="status" aria-label={t('pay.generatingOrder')}>
                <div className="spinner-ring" aria-hidden="true" />
                <p>{t('pay.creatingLink')}</p>
              </div>
            ) : blockedByExistingPlan ? (
              <div className="pl-admin-upgrade-panel" role="region" aria-label="Subscription & upgrade status">
                <div className="pl-admin-upgrade-icon" aria-hidden="true">
                  {hasActivePro && planId === 'max' ? <Sparkles size={26} /> : <Lock size={24} />}
                </div>
                <h2>
                  {hasActiveMax
                    ? t('pay.lockMaxTitle')
                    : blockedDuplicatePro
                      ? t('pay.lockProTitle')
                      : t('pay.upgradeAdminTitle')}
                </h2>
                <p className="pl-admin-upgrade-desc">
                  {hasActiveMax
                    ? t('pay.lockMaxBody')
                    : blockedDuplicatePro
                      ? t('pay.lockProBody')
                      : t('pay.upgradeAdminBody')}
                </p>

                {planState?.expires_at && (
                  <p className="pl-admin-expiry-pill">
                    <Clock size={13} aria-hidden="true" />
                    <span>
                      {t('pay.activeUntil', { date: formatUnixDateTime(planState.expires_at) })}
                    </span>
                  </p>
                )}



                <div className="pl-checkout-actions">
                  {blockedDuplicatePro && (
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => onSelectPlan('max')}
                    >
                      {t('pay.viewMaxGuide')}
                    </button>
                  )}
                  <button type="button" className="btn btn-secondary" onClick={onOpenWorkspace}>
                    {t('pay.backWorkspaceBtn')}
                  </button>
                  <button type="button" className="btn btn-secondary" onClick={onOpenUsage}>
                    {t('pay.openUsageBtn')}
                  </button>
                </div>
              </div>
            ) : stage === 'benefits' ? (
              <motion.div
                key={`benefits-${planId}`}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
              >
                <PlanBenefitsPanel
                  planId={planId}
                  planSpec={activeSpec}
                  usdToVndRate={usdToVndRate}
                  paymentsEnabled={paymentsEnabled}
                  secondaryLabel={t('pay.portalBackHome')}
                  onSecondary={onBackHome}
                  onProceedToPay={() => {
                    setError(null);
                    setStage('payment');
                  }}
                />
              </motion.div>
            ) : order ? (
              <motion.div
                key={`payment-${planId}`}
                className="pl-checkout-grid"
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
              >
                <div className="pl-checkout-summary">
                  <div className="pl-checkout-summary-card">
                    <div className="pl-checkout-summary-eyebrow">
                      {t('pay.orderSummary')}
                    </div>
                    <div className="pl-checkout-plan-row">
                      <span className="pl-checkout-plan-name">{planTitle}</span>
                      <span className="pl-checkout-plan-badge">
                        {t('pay.daysAccessNoAutoRenew', { days: durationDays })}
                      </span>
                    </div>

                    <div className="pl-checkout-amount-row">
                      <strong className="pl-checkout-vnd">
                        {displayAmountVnd.toLocaleString('vi-VN')} ₫
                      </strong>
                      {locale !== 'vi' && (
                        <span className="pl-checkout-equiv">≈ {localizedPrice}</span>
                      )}
                    </div>

                    <ul className="pl-checkout-perks">
                      <li>
                        <Check size={14} aria-hidden="true" />
                        <span>{formatRc(creditsAmount)} {t('pricing.creditsUnit')}</span>
                      </li>
                      <li>
                        <Check size={14} aria-hidden="true" />
                        <span>{t('pay.perksHours', { quota: quota5h })}</span>
                      </li>
                      <li>
                        <Check size={14} aria-hidden="true" />
                        <span>{t('pay.perksWeek', { quota: quota7d })}</span>
                      </li>
                      <li>
                        <Check size={14} aria-hidden="true" />
                        <span>{t('pay.perksWindow')}</span>
                      </li>
                    </ul>

                    <div className="pl-checkout-total-bar">
                      <span>{t('pay.totalDue')}</span>
                      <strong>{displayAmountVnd.toLocaleString('vi-VN')} ₫</strong>
                    </div>
                  </div>

                  <dl className="pl-checkout-details">
                    <div className="pl-checkout-detail-row">
                      <dt>{t('pay.amountLabel')}</dt>
                      <dd>
                        <span className="pl-checkout-mono">{displayAmountVnd.toLocaleString('vi-VN')} VND</span>
                        <button
                          type="button"
                          className="pl-copy-btn"
                          onClick={() => void handleCopy('amount', String(displayAmountVnd))}
                          aria-label={t('pay.copyField', { field: t('pay.amountLabel') })}
                        >
                          {copiedField === 'amount' ? <Check size={13} /> : <Copy size={13} />}
                        </button>
                      </dd>
                    </div>
                    <div className="pl-checkout-detail-row">
                      <dt>{t('pay.orderCode')}</dt>
                      <dd>
                        <span className="pl-checkout-mono">#{order.order_code}</span>
                        <button
                          type="button"
                          className="pl-copy-btn"
                          onClick={() => void handleCopy('order_code', String(order.order_code))}
                          aria-label={t('pay.copyField', { field: t('pay.orderCode') })}
                        >
                          {copiedField === 'order_code' ? <Check size={13} /> : <Copy size={13} />}
                        </button>
                      </dd>
                    </div>
                    <div className="pl-checkout-detail-row">
                      <dt>{t('pay.transferNote')}</dt>
                      <dd>
                        <span className="pl-checkout-mono">{order.description}</span>
                        <button
                          type="button"
                          className="pl-copy-btn"
                          onClick={() => void handleCopy('description', order.description)}
                          aria-label={t('pay.copyField', { field: t('pay.transferNote') })}
                        >
                          {copiedField === 'description' ? <Check size={13} /> : <Copy size={13} />}
                        </button>
                      </dd>
                    </div>
                    {order.account_number && (
                      <div className="pl-checkout-detail-row">
                        <dt>{t('pay.accountNumber')}</dt>
                        <dd>
                          <span className="pl-checkout-mono">{order.account_number}</span>
                          <button
                            type="button"
                            className="pl-copy-btn"
                            onClick={() => void handleCopy('account_number', order.account_number)}
                            aria-label={t('pay.copyField', { field: t('pay.accountNumber') })}
                          >
                            {copiedField === 'account_number' ? <Check size={13} /> : <Copy size={13} />}
                          </button>
                        </dd>
                      </div>
                    )}
                    {order.account_name && (
                      <div className="pl-checkout-detail-row">
                        <dt>{t('pay.beneficiary')}</dt>
                        <dd>{order.account_name}</dd>
                      </div>
                    )}
                  </dl>
                </div>

                <div className="pl-checkout-qr-pane">
                  {isPaid ? (
                    <div className="pl-checkout-state is-paid" role="status" aria-live="polite">
                      <div className="pl-checkout-state-icon is-paid">
                        <CheckCircle2 size={36} aria-hidden="true" />
                      </div>
                      <h3>{t('pay.confirmedTitle')}</h3>
                      <p>
                        {t('pay.confirmedBody', { credits: formatRc(order.credits_to_grant), plan: planTitle })}
                        {order.plan_expires_at ? ` ${t('pay.untilDate', { date: formatUnixDateTime(order.plan_expires_at) })}` : ''}.
                      </p>
                      <div className="pl-checkout-actions">
                        <button type="button" className="btn btn-primary" onClick={onOpenWorkspace}>
                          {t('pay.backWorkspaceBtn')}
                        </button>
                        <button type="button" className="btn btn-secondary" onClick={onOpenUsage}>
                          {t('pay.openUsageBtn')}
                        </button>
                      </div>
                    </div>
                  ) : isTerminalError ? (
                    <div className="pl-checkout-state is-error" role="status" aria-live="polite">
                      <div className="pl-checkout-state-icon is-error">
                        <XCircle size={32} aria-hidden="true" />
                      </div>
                      <h3>
                        {order.status === 'expired'
                          ? t('pay.statusExpired')
                          : order.status === 'cancelled'
                            ? t('pay.statusCancelled')
                            : order.status === 'amount_mismatch'
                              ? t('pay.statusMismatch')
                              : order.status === 'late_payment'
                                ? t('pay.statusLate')
                                : t('pay.statusIncomplete')}
                      </h3>
                      <p>
                        {order.failure_reason ||
                          (order.status === 'expired'
                            ? t('pay.expiredReason')
                            : t('pay.inactiveReason'))}
                      </p>
                      <button type="button" className="btn btn-primary" onClick={handleRetryNewOrder}>
                        {t('pay.retryOrderBtn')}
                      </button>
                    </div>
                  ) : (
                    <div className="pl-checkout-qr-stack">
                      <div className="pl-checkout-qr-header">
                        <h2>{t('pay.scanToPay')}</h2>
                        <span className={`pl-checkout-status-pill ${secondsLeft <= 120 ? 'is-warn' : ''}`} role="timer" aria-live="off">
                          <Clock size={12} aria-hidden="true" />
                          <span>{formatCountdownMmSs(secondsLeft)}</span>
                        </span>
                      </div>

                      <div className="pl-checkout-live-pill">
                        <span className="pl-pulse-dot" aria-hidden="true" />
                        <span>{t('pay.awaitingPayment')}</span>
                      </div>

                      <div className="pl-checkout-qr-frame">
                        {qrDataUrl ? (
                          <img
                            src={qrDataUrl}
                            alt={t('pay.qrAlt', { plan: planTitle, code: order.order_code })}
                            className="pl-checkout-qr-img"
                            width={220}
                            height={220}
                          />
                        ) : (
                          <div className="pl-checkout-qr-fallback">
                            <QrCode size={42} aria-hidden="true" />
                            <span>{t('pay.qrFallback')}</span>
                          </div>
                        )}
                      </div>
                      <p className="pl-checkout-qr-hint">
                        {t('pay.qrHint')}
                      </p>

                      <div className="pl-checkout-primary-actions">
                        {order.checkout_url && (
                          <a
                            href={order.checkout_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn btn-primary btn-sm"
                          >
                            <span>{t('pay.openPayPage')}</span>
                            <ExternalLink size={13} aria-hidden="true" />
                          </a>
                        )}
                        {qrDataUrl && (
                          <a
                            href={qrDataUrl}
                            download={`semagist-vietqr-${order.order_code}.png`}
                            className="btn btn-secondary btn-sm"
                          >
                            <Download size={13} aria-hidden="true" />
                            <span>{t('pay.saveQrCode')}</span>
                          </a>
                        )}
                      </div>

                      <div className="pl-checkout-secondary-actions">
                        <button
                          type="button"
                          className="pl-checkout-text-btn"
                          disabled={cancelling}
                          onClick={() => {
                            setError(null);
                            setStage('benefits');
                          }}
                        >
                          <ArrowLeft size={12} aria-hidden="true" />
                          <span>{t('pay.backToBenefits')}</span>
                        </button>
                        <button
                          type="button"
                          className="pl-checkout-text-btn"
                          disabled={checking || !isPending}
                          onClick={() => void syncStatus()}
                        >
                          <RefreshCw size={12} className={checking ? 'usage-spin' : ''} aria-hidden="true" />
                          <span>{checking ? t('pay.checking') : t('pay.checkStatus')}</span>
                        </button>
                        <button
                          type="button"
                          className="pl-checkout-text-btn is-danger"
                          disabled={cancelling || !isPending}
                          onClick={() => void handleCancelOrder()}
                        >
                          {cancelling ? t('pay.cancelling') : t('pay.cancelOrder')}
                        </button>
                      </div>

                      <p className="pl-checkout-poll-caption">
                        {t('pay.autoChecking')}
                      </p>
                    </div>
                  )}
                </div>
              </motion.div>
            ) : (
              <div className="pl-checkout-state is-error">
                <p>{error || t('pay.initErr')}</p>
                <button type="button" className="btn btn-primary" onClick={handleRetryNewOrder}>
                  {t('pay.tryAgain')}
                </button>
              </div>
            )}

            <footer className="pl-portal-trust-footer">
              <div className="pl-portal-support-row">
                <span>{t('pay.supportTrouble')}</span>

              </div>
              <div className="pl-portal-powered">
                <ShieldCheck size={14} aria-hidden="true" />
                <span>{t('pay.poweredByPayos')}</span>
              </div>
            </footer>
          </div>
        </section>
      </main>
    </div>
    </MotionConfig>
  );
};
