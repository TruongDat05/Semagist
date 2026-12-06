import React, { useEffect, useId, useRef, useState } from 'react';
import { MotionConfig, motion } from 'motion/react';
import QRCode from 'qrcode';
import {
  AlertCircle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  Lock,
  QrCode,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
  XCircle,
} from 'lucide-react';
import {
  CreditsApiError,
  cancelPaymentOrder,
  createIdempotencyKey,
  createPaymentOrder,
  formatRc,
  formatUnixDateTime,
  type PaymentOrder,
  type PublicPlanSpec,
} from '../credits-api.ts';
import { useI18n } from '../i18n.tsx';
import { PlanBenefitsPanel } from './PlanBenefitsPanel.tsx';
import { formatLocalizedPriceFromVnd } from './PricingPlans.tsx';
import { keepPaymentOrder, usePaymentStatus } from '../usePaymentStatus';
import './CheckoutModal.css';

interface CheckoutModalProps {
  plan: PublicPlanSpec;
  currentPlan?: string;
  initialOrder?: PaymentOrder | null;
  usdToVndRate?: number | null;
  onClose: () => void;
  onPaid: (order: PaymentOrder) => void;
}

function formatCountdownMmSs(secondsLeft: number): string {
  const clamped = Math.max(0, Math.floor(secondsLeft));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export const CheckoutModal: React.FC<CheckoutModalProps> = ({
  plan,
  currentPlan,
  initialOrder = null,
  usdToVndRate,
  onClose,
  onPaid,
}) => {
  const { locale, t } = useI18n();
  const normalizedCurrent = (currentPlan || '').toLowerCase();
  const blockedByExistingPlan =
    !initialOrder &&
    (normalizedCurrent === 'max' ||
      normalizedCurrent === 'ultimate' ||
      (normalizedCurrent === 'pro' && (plan.id === 'pro' || plan.id === 'max')));
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);
  const onPaidRef = useRef(onPaid);
  const paidHandledRef = useRef(false);
  onCloseRef.current = onClose;
  onPaidRef.current = onPaid;

  const [stage, setStage] = useState<'benefits' | 'payment'>(initialOrder ? 'payment' : 'benefits');
  const [order, setOrder] = useState<PaymentOrder | null>(initialOrder);
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedField, setCopiedField] = useState<string | null>(null);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [creationRetry, setCreationRetry] = useState(0);
  const [attemptKey, setAttemptKey] = useState(() => createIdempotencyKey(`pay_${plan.id}`));

  // Focus trap, scroll lock & Escape handler
  useEffect(() => {
    const prevFocus = document.activeElement as HTMLElement | null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialogRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key === 'Tab') {
        const controls = Array.from(
          dialogRef.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled), a[href], input:not(:disabled), [tabindex="0"]',
          ) ?? [],
        ).filter((el) => el.getClientRects().length > 0);
        if (controls.length === 0) {
          event.preventDefault();
          return;
        }
        const first = controls[0];
        const last = controls[controls.length - 1];
        if (!dialogRef.current?.contains(document.activeElement)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', onKeyDown, true);
      if (prevFocus?.isConnected) prevFocus.focus();
    };
  }, []);

  // Create order only after the user reviews benefits and clicks Proceed to Payment
  useEffect(() => {
    if (stage !== 'payment') {
      setLoading(false);
      return;
    }
    if (blockedByExistingPlan) {
      setLoading(false);
      setOrder(null);
      setError(null);
      return;
    }
    if (initialOrder) {
      setOrder(initialOrder);
      setLoading(false);
      return;
    }
    const targetPlan = plan.id === 'max' ? 'max' : 'pro';
    if (order) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    void createPaymentOrder(targetPlan, attemptKey)
      .then((res) => {
        if (cancelled) return;
        setOrder(res.order);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof CreditsApiError ? err.detail : 'Unable to start VietQR checkout.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [stage, attemptKey, creationRetry, blockedByExistingPlan, initialOrder, plan.id]);

  // Render VietQR string to high-contrast PNG data URL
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

  // Live 1-second countdown ticker while pending
  useEffect(() => {
    if (!order || (order.status !== 'pending' && order.status !== 'processing')) return;
    const timer = window.setInterval(() => {
      setNowSec(Math.floor(Date.now() / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [order?.order_id, order?.status]);

  // Notify parent once when order becomes paid
  useEffect(() => {
    if (order?.status === 'paid' && !paidHandledRef.current) {
      paidHandledRef.current = true;
      onPaidRef.current(order);
    }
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
      setError(err instanceof CreditsApiError ? err.detail : 'Unable to cancel payment order.');
    } finally {
      setCancelling(false);
    }
  };

  const handleRetryNewOrder = () => {
    paidHandledRef.current = false;
    setOrder(null);
    setQrDataUrl(null);
    setError(null);
    if (order) setAttemptKey(createIdempotencyKey(`pay_${plan.id}`));
    else setCreationRetry(value => value + 1);
  };

  const secondsLeft = order ? Math.max(0, Math.floor(order.expires_at - nowSec)) : 0;
  const isPending = order?.status === 'pending' || order?.status === 'processing';
  const isPaid = order?.status === 'paid';
  const isTerminalError =
    order && ['expired', 'cancelled', 'failed', 'amount_mismatch', 'late_payment'].includes(order.status);

  const planTitle = plan.id === 'max' ? 'Research Max' : 'Research Pro';
  const displayAmountVnd = order?.amount_vnd ?? plan.price_vnd;
  const localizedPrice = formatLocalizedPriceFromVnd(displayAmountVnd, locale, usdToVndRate ?? 25400);

  return (
    <MotionConfig reducedMotion="user">
    <div
      className="pl-checkout-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !cancelling) onClose();
      }}
    >
      <motion.div
        ref={dialogRef}
        className="pl-checkout-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        initial={{ opacity: 0, y: 12, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
      >
        <header className="pl-checkout-head">
          <div className="pl-checkout-title-wrap">
            <span className="pl-checkout-kicker">
              <span>
                {stage === 'benefits' && !blockedByExistingPlan
                  ? t('pay.benefitsKicker')
                  : t('pay.checkoutKicker')}
              </span>
            </span>
            <h2 id={titleId} className="pl-checkout-title">
              {planTitle}
            </h2>
          </div>
          <div className="pl-checkout-head-right">
            {!blockedByExistingPlan && (
              <div className="pl-checkout-mini-steps" aria-label="Checkout progress">
                <span className={`pl-mini-step ${stage === 'benefits' ? 'is-current' : 'is-done'}`}>
                  1. {t('pay.stepChoose')}
                </span>
                <span className="pl-mini-sep" aria-hidden="true">→</span>
                <span className={`pl-mini-step ${isPaid ? 'is-done' : stage === 'payment' ? 'is-current' : ''}`}>
                  2. {t('pay.stepPay')}
                </span>
              </div>
            )}
            <button
              ref={closeBtnRef}
              type="button"
              className="pl-checkout-close"
              onClick={onClose}
              aria-label={t('pay.closeModal')}
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        </header>

        <div className="pl-checkout-body">
          {error && (
            <div className="pl-checkout-banner is-error" role="alert">
              <AlertCircle size={16} aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          {blockedByExistingPlan ? (
            <div className="pl-admin-upgrade-panel" role="region" aria-label="Upgrade via Admin">
              <div className="pl-admin-upgrade-icon" aria-hidden="true">
                {normalizedCurrent === 'pro' && plan.id === 'max' ? <Sparkles size={24} /> : <Lock size={22} />}
              </div>
              <h2>
                {normalizedCurrent === 'max' || normalizedCurrent === 'ultimate'
                  ? t('pay.lockMaxTitle')
                  : plan.id === 'pro'
                    ? t('pay.lockProTitle')
                    : t('pay.upgradeAdminTitle')}
              </h2>
              <p className="pl-admin-upgrade-desc">
                {normalizedCurrent === 'max' || normalizedCurrent === 'ultimate'
                  ? t('pay.lockMaxBody')
                  : plan.id === 'pro'
                    ? t('pay.lockProBody')
                    : t('pay.upgradeAdminBody')}
              </p>

            </div>
          ) : stage === 'benefits' ? (
            <motion.div
              key="benefits"
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
            >
              <PlanBenefitsPanel
                planId={plan.id === 'max' ? 'max' : 'pro'}
                planSpec={plan}
                usdToVndRate={usdToVndRate}
                secondaryLabel={t('pay.cancelReview')}
                onSecondary={onClose}
                onProceedToPay={() => {
                  setError(null);
                  setStage('payment');
                }}
              />
            </motion.div>
          ) : loading ? (
            <div className="pl-checkout-loading" role="status" aria-label={t('pay.generatingOrder')}>
              <div className="spinner-ring" aria-hidden="true" />
              <p>{t('pay.creatingLink')}</p>
            </div>
          ) : order ? (
            <motion.div
              key="payment"
              className="pl-checkout-grid"
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
            >
              {/* Left: Order summary & bank transfer details */}
              <div className="pl-checkout-summary">
                <div className="pl-checkout-plan-card">
                  <div className="pl-checkout-plan-row">
                    <span className="pl-checkout-plan-name">{planTitle}</span>
                    <span className="pl-checkout-plan-badge">
                      {t('pay.daysNoAutoRenew', { days: order.duration_days })}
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
                  <p className="pl-checkout-credits-line">
                    <Sparkles size={14} aria-hidden="true" />
                    <span>
                      {t('pay.grantsCredits', { credits: formatRc(order.credits_to_grant) })}
                    </span>
                  </p>
                </div>

                <dl className="pl-checkout-details">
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

                <div className="pl-checkout-security-note">
                  <ShieldCheck size={15} aria-hidden="true" />
                  <span>{t('pay.securityNote')}</span>
                </div>
              </div>

              {/* Right: VietQR / Status panel */}
              <div className="pl-checkout-qr-pane">
                {isPaid ? (
                  <div className="pl-checkout-state is-paid" role="status" aria-live="polite">
                    <div className="pl-checkout-state-icon is-paid">
                      <CheckCircle2 size={34} aria-hidden="true" />
                    </div>
                    <h3>{t('pay.confirmedTitle')}</h3>
                    <p>
                      {t('pay.confirmedBody', { credits: formatRc(order.credits_to_grant), plan: planTitle })}
                      {order.plan_expires_at ? ` ${t('pay.untilDate', { date: formatUnixDateTime(order.plan_expires_at) })}` : ''}.
                    </p>
                    <button type="button" className="btn btn-primary" onClick={onClose}>
                      {t('pay.doneBtn')}
                    </button>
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
                    {!initialOrder && (
                      <button type="button" className="btn btn-primary" onClick={handleRetryNewOrder}>
                        {t('pay.retryOrderBtn')}
                      </button>
                    )}
                  </div>
                ) : (
                  <div className="pl-checkout-qr-stack">
                    <div className="pl-checkout-timer-row">
                      <span className={`pl-checkout-status-pill ${secondsLeft <= 120 ? 'is-warn' : ''}`} role="timer" aria-live="off">
                        <Clock size={13} aria-hidden="true" />
                        <span>{t('pay.expiresIn', { time: formatCountdownMmSs(secondsLeft) })}</span>
                      </span>
                      <span className="pl-checkout-live-dot">
                        <span className="pl-pulse-dot" aria-hidden="true" />
                        <span>{t('pay.waitingTransfer')}</span>
                      </span>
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
                    <p className="pl-checkout-qr-hint">{t('pay.qrHint')}</p>

                    <div className="pl-checkout-actions">
                      {!initialOrder && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={cancelling}
                          onClick={() => {
                            setError(null);
                            setStage('benefits');
                          }}
                        >
                          <ArrowLeft size={13} aria-hidden="true" />
                          <span>{t('pay.backToBenefits')}</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={checking || !isPending}
                        onClick={() => void syncStatus()}
                      >
                        <RefreshCw size={13} className={checking ? 'usage-spin' : ''} aria-hidden="true" />
                        <span>{checking ? t('pay.checking') : t('pay.checkStatus')}</span>
                      </button>
                      {order.checkout_url && (
                        <a
                          href={order.checkout_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="btn btn-secondary btn-sm"
                        >
                          <span>{t('pay.payosPage')}</span>
                          <ExternalLink size={13} aria-hidden="true" />
                        </a>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm pl-checkout-cancel-btn"
                        disabled={cancelling || !isPending}
                        onClick={() => void handleCancelOrder()}
                      >
                        {cancelling ? t('pay.cancelling') : t('pay.cancelOrder')}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </motion.div>
          ) : (
            <div className="pl-checkout-state is-error">
              <p>{t('pay.initErr')}</p>
              <button type="button" className="btn btn-primary" onClick={handleRetryNewOrder}>
                {t('pay.tryAgain')}
              </button>
            </div>
          )}

          <footer className="pl-portal-trust-footer">
            <div className="pl-portal-support-row">
              <span>{t('pay.needHelpShort')}</span>

            </div>
            <div className="pl-portal-powered">
              <ShieldCheck size={14} aria-hidden="true" />
              <span>{t('pay.poweredByPayos')}</span>
            </div>
          </footer>
        </div>
      </motion.div>
    </div>
    </MotionConfig>
  );
};
