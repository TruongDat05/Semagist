import React, { useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2, Clock, CreditCard, RefreshCw, ShieldAlert, XCircle } from 'lucide-react';
import {
  CreditsApiError,
  formatRc,
  formatUnixDateTime,
  type PaymentOrder,
} from '../credits-api.ts';
import { BrandLogo } from './BrandMark.tsx';
import { ThemeSwitcher } from './ThemeSwitcher.tsx';
import { useI18n } from '../i18n.tsx';
import type { ThemeMode } from '../types.ts';
import { keepPaymentOrder, usePaymentStatus } from '../usePaymentStatus';

interface PaymentReturnViewProps {
  kind: 'success' | 'cancel';
  orderId: string | null;
  orderCode: number | null;
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  onOpenUsage: () => void;
  onOpenWorkspace: () => void;
}

export const PaymentReturnView: React.FC<PaymentReturnViewProps> = ({
  kind,
  orderId,
  orderCode,
  theme,
  onSelectTheme,
  onOpenUsage,
  onOpenWorkspace,
}) => {
  const { t } = useI18n();
  const [order, setOrder] = useState<PaymentOrder | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const { checking, refresh: verifyServerStatus } = usePaymentStatus({
    orderId, orderCode,
    status: order?.status,
    poll: kind !== 'cancel',
    immediate: true,
    maxAttempts: 7,
    onOrder: next => {
      setOrder(previous => keepPaymentOrder(previous, next));
      setLoading(false);
    },
    onError: err => {
      setError(err ? (err instanceof CreditsApiError ? err.detail : t('pay.verifyServerErr')) : null);
      setLoading(false);
    },
  });

  useEffect(() => {
    setOrder(null);
    setError(!orderId && !orderCode ? t('pay.missingRefErr') : null);
    setLoading(Boolean(orderId || orderCode));
  }, [orderId, orderCode]);

  const isPaid = order?.status === 'paid';
  const isPending = order?.status === 'pending' || order?.status === 'processing';
  const planTitle = order?.plan_id === 'max' ? 'Research Max' : 'Research Pro';

  return (
    <div className="deeplink-shell pl-return-shell">
      <div className="deeplink-card pl-return-card">
        <div className="pl-return-head">
          <span className="pl-return-brand">
            <BrandLogo size={20} />
            <span>{t('pay.returnTitle')}</span>
          </span>
          <ThemeSwitcher theme={theme} onSelectTheme={onSelectTheme} compact />
        </div>

        {loading && !order ? (
          <>
            <div className="spinner-ring" aria-hidden="true" />
            <h1 className="state-title">{t('pay.verifyingTitle')}</h1>
            <p className="state-body">{t('pay.verifyingBody')}</p>
          </>
        ) : error ? (
          <>
            <div className="state-icon-wrap is-error" aria-hidden="true">
              <ShieldAlert size={24} strokeWidth={1.65} />
            </div>
            <h1 className="state-title">{t('pay.unableVerifyTitle')}</h1>
            <p className="state-body">{error}</p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={() => void verifyServerStatus()} disabled={checking}>
                <RefreshCw size={15} aria-hidden="true" />
                <span>{t('pay.retryVerifyBtn')}</span>
              </button>
              <button type="button" className="btn btn-secondary" onClick={onOpenUsage}>
                <span>{t('pay.openUsageBtn')}</span>
              </button>
            </div>
          </>
        ) : isPaid && order ? (
          <>
            <div className="state-icon-wrap" style={{ color: '#16a34a' }} aria-hidden="true">
              <CheckCircle2 size={26} strokeWidth={1.75} />
            </div>
            <h1 className="state-title">{t('pay.verifiedTitle')}</h1>
            <p className="state-body">
              {t('pay.verifiedBody', {
                code: order.order_code,
                amount: `${order.amount_vnd.toLocaleString('vi-VN')} ₫`,
                credits: formatRc(order.credits_to_grant),
                plan: planTitle,
              })}
              {order.plan_expires_at ? ` ${t('pay.untilDate', { date: formatUnixDateTime(order.plan_expires_at) })}` : ''}.
            </p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={onOpenUsage}>
                <CreditCard size={15} aria-hidden="true" />
                <span>{t('pay.viewWalletBtn')}</span>
              </button>
              <button type="button" className="btn btn-secondary" onClick={onOpenWorkspace}>
                <ArrowLeft size={15} aria-hidden="true" />
                <span>{t('pay.backWorkspaceBtn')}</span>
              </button>
            </div>
          </>
        ) : isPending && order ? (
          <>
            <div className="state-icon-wrap" aria-hidden="true">
              <Clock size={24} strokeWidth={1.65} />
            </div>
            <h1 className="state-title">
              {kind === 'cancel' ? t('pay.checkoutCancelledTitle') : t('pay.awaitingTitle')}
            </h1>
            <p className="state-body">
              {t('pay.awaitingBody', {
                code: order.order_code,
                plan: planTitle,
                amount: `${order.amount_vnd.toLocaleString('vi-VN')} ₫`,
                status: order.status,
              })}
            </p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={() => void verifyServerStatus()} disabled={checking}>
                <RefreshCw size={15} aria-hidden="true" />
                <span>{checking ? t('pay.checking') : t('pay.checkStatus')}</span>
              </button>
              <button type="button" className="btn btn-secondary" onClick={onOpenUsage}>
                <span>{t('pay.openUsageBtn')}</span>
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="state-icon-wrap is-error" aria-hidden="true">
              <XCircle size={24} strokeWidth={1.65} />
            </div>
            <h1 className="state-title">
              {order?.status === 'cancelled'
                ? t('pay.statusCancelled')
                : order?.status === 'expired'
                  ? t('pay.statusExpired')
                  : order?.status === 'amount_mismatch'
                    ? t('pay.statusMismatch')
                    : order?.status === 'late_payment'
                      ? t('pay.statusLate')
                      : t('pay.statusIncomplete')}
            </h1>
            <p className="state-body">
              {order?.failure_reason ||
                (order
                  ? t('pay.orderFallbackStatus', { code: order.order_code, status: order.status })
                  : t('pay.noOrderFound'))}
            </p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={onOpenUsage}>
                <span>{t('pay.returnPlansBtn')}</span>
              </button>
              <button type="button" className="btn btn-secondary" onClick={onOpenWorkspace}>
                <ArrowLeft size={15} aria-hidden="true" />
                <span>{t('pay.workspaceBtn')}</span>
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
