import React, { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { MotionConfig, motion } from 'motion/react';
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CalendarDays,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Clock,
  Gift,
  LoaderCircle,
  MessageSquare,
  RefreshCw,
  Search,
  ShieldCheck,
  Star,
  Ticket,
  X,
} from 'lucide-react';
import { CheckoutModal } from './components/CheckoutModal.tsx';
import { formatLocaleNumber, formatLocalizedPriceFromVnd, PricingPlans } from './components/PricingPlans.tsx';
import { useI18n } from './i18n.tsx';
import {
  CreditsApiError,
  createIdempotencyKey,
  fetchMyAccountFeedback,
  formatRc as formatRcBase,
  formatRelativeCountdown as formatRelativeCountdownBase,
  formatUnixDateTime as formatUnixDateTimeBase,
  redeemPromoCode,
  submitAccountFeedback,
  type AccountFeedbackReview,
  type PublicPlanSpec,
  type WalletSummary,
} from './credits-api.ts';
import { fetchUsageWallet, UsageRefreshTimeout } from './usage-refresh.ts';
import {
  buildUsageSnapshot,
  normalizeAndValidatePromoCode,
  type PresentedQuota,
  type PresentedTransaction,
} from './usage-presentation.ts';
import './usage.css';
import { localizeUsageSnapshot } from './usage-labels';
import { conversationTarget } from './navigation';

interface UsageDashboardProps {
  onClose?: () => void;
  onBalanceChanged?: (wallet: WalletSummary) => void;
  onOpenConversation?: (conversationId: string) => void;
  userEmail?: string;
  latestRunId?: string | null;
  embedded?: boolean;
  initialAction?: 'overview' | 'redeem' | 'plans';
}

type UsageTab = 'overview' | 'plans' | 'history';

function getFocusableControls(container: Element | null): HTMLElement[] {
  if (!container) return [];
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]',
    ),
  ).filter((el) => el.getClientRects().length > 0);
}

function trapTabKey(event: KeyboardEvent, container: Element | null) {
  const controls = getFocusableControls(container);
  if (controls.length === 0) {
    event.preventDefault();
    if (container instanceof HTMLElement) container.focus();
    return;
  }
  const first = controls[0];
  const last = controls[controls.length - 1];
  const active = document.activeElement;
  if (!container?.contains(active)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
    return;
  }
  if (event.shiftKey && active === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus();
  }
}

function formatCompactTokens(tokens: number): string {
  if (tokens < 0) return '∞';
  if (tokens >= 1_000_000) {
    const m = tokens / 1_000_000;
    return `${Number.isInteger(m) ? m : m.toFixed(1)}M`;
  }
  if (tokens >= 1_000) {
    const k = tokens / 1_000;
    return `${Number.isInteger(k) ? k : k.toFixed(1)}K`;
  }
  return tokens.toLocaleString();
}

function useUsageFormatting() {
  const { locale } = useI18n();
  return {
    formatRc: (value: number | null | undefined) => formatRcBase(value, locale),
    formatUnixDateTime: (value: number | null | undefined) => formatUnixDateTimeBase(value, '—', locale),
    formatRelativeCountdown: (value: number | null | undefined) => formatRelativeCountdownBase(value, locale),
  };
}

function QuotaCard({ quota }: { quota: PresentedQuota }) {
  const { t, locale } = useI18n();
  const { formatRelativeCountdown, formatUnixDateTime } = useUsageFormatting();
  const isUnlimited = quota.limit < 0;
  const countdown = formatRelativeCountdown(quota.recoveryAt);
  const title = quota.windowKey === '5h' ? t('usage.quota5hTitle') : t('usage.quota7dTitle');
  const Icon = quota.windowKey === '5h' ? Clock : CalendarDays;
  const stateLabel = isUnlimited
    ? t('usage.unlimitedBadge')
    : quota.state === 'exhausted'
      ? t('usage.quotaExhausted')
      : t('usage.quotaUsed', { pct: quota.totalPct });

  let subtitle: string;
  if (isUnlimited) {
    subtitle = `${t('usage.unlimitedAdminLine')} · ${t('usage.tokensUsed', { tokens: quota.used.toLocaleString(locale) })}`;
  } else if (quota.recoveryMode === 'reopens_at' && quota.recoveryAt) {
    subtitle = t('usage.quotaRecovery', { time: countdown || formatUnixDateTime(quota.recoveryAt) });
  } else if (quota.recoveryMode === 'held_only_limit') {
    subtitle = t('usage.holdsSettling');
  } else if (quota.recoveryMode === 'partial_recovery' && quota.recoveryAt) {
    subtitle =
      quota.windowKey === '5h' && countdown
        ? t('usage.nextRecovery', { time: countdown })
        : t(quota.windowKey === '5h' ? 'usage.rolling5h' : 'usage.rolling7d');
  } else {
    subtitle = t('usage.tokenCap', { window: t(quota.windowKey === '5h' ? 'usage.rolling5h' : 'usage.rolling7d'), tokens: quota.limit.toLocaleString(locale) });
  }

  return (
    <div className="usage-quota-card">
      <div className="usage-quota-top">
        <span className="usage-quota-title-wrap">
          <span className="usage-quota-icon" aria-hidden="true">
            <Icon size={14} strokeWidth={1.9} />
          </span>
          <span className="usage-quota-label">{title}</span>
        </span>
        <span
          className={`usage-quota-pill ${
            isUnlimited
              ? 'is-unlimited'
              : quota.state === 'exhausted'
                ? 'is-danger'
                : quota.state === 'near_limit'
                  ? 'is-warn'
                  : ''
          }`}
        >
          {stateLabel}
        </span>
      </div>

      <div
        className="usage-progress-track is-quota"
        role="progressbar"
        aria-label={`${title} · ${stateLabel}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={isUnlimited ? 100 : quota.totalPct}
      >
        <div
          className={`usage-progress-used ${
            quota.state === 'exhausted' ? 'is-danger' : quota.state === 'near_limit' ? 'is-warn' : ''
          }`}
          style={{ width: isUnlimited ? '100%' : `${Math.min(100, quota.usedPct)}%` }}
        />
        {!isUnlimited && quota.heldPct > 0 && (
          <div
            className="usage-progress-held"
            style={{ width: `${Math.min(100 - quota.usedPct, quota.heldPct)}%` }}
          />
        )}
      </div>

      <div className="usage-quota-sub">
        <span className="usage-quota-recovery">{subtitle}</span>
        <span className="usage-mono usage-quota-remaining">
          {isUnlimited
            ? t('usage.unlimitedTokens')
            : `${formatCompactTokens(quota.remaining)} / ${formatCompactTokens(quota.limit)}`}
        </span>
      </div>
    </div>
  );
}

function TransactionRow({
  tx,
  expanded,
  onToggle,
}: {
  tx: PresentedTransaction;
  expanded: boolean;
  onToggle: () => void;
}) {
  const { t } = useI18n();
  const { formatRc, formatUnixDateTime } = useUsageFormatting();
  const Icon = tx.category === 'grant' ? Gift : tx.category === 'hold' ? Search : BookOpen;
  const deltaPrefix = tx.credits > 0 ? '+' : tx.credits < 0 ? '−' : '';
  return (
    <div className="usage-history-row-wrap">
      <button
        type="button"
        className="usage-history-row"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <span className={`usage-history-icon is-${tx.category}`} aria-hidden="true">
          <Icon size={14} />
        </span>
        <span className="usage-history-meta">
          <span className="usage-history-title-row">
            <strong className="usage-history-title">{tx.typeLabel}</strong>
            <span className={`usage-tx-badge is-${tx.statusTone}`}>{tx.statusLabel}</span>
          </span>
          <span className="usage-history-date">{formatUnixDateTime(tx.createdAt)}</span>
        </span>
        <span className={`usage-history-amount ${tx.credits > 0 ? 'is-positive' : ''}`}>
          {deltaPrefix}
          {formatRc(Math.abs(tx.credits))} {t('pricing.creditsUnit')}
        </span>
      </button>
      {expanded && (
        <div className="usage-history-detail">
          <span>{t('usage.txStatusPrefix', { status: tx.statusLabel })}</span>
          {tx.lotExpiresAt && (
            <span>{t('usage.txLotExpiresPrefix', { date: formatUnixDateTime(tx.lotExpiresAt) })}</span>
          )}
          {tx.revenueVnd > 0 && (
            <span>{t('usage.txPaymentPrefix', { amount: `${tx.revenueVnd.toLocaleString('vi-VN')}đ` })}</span>
          )}
          {tx.referenceShort && (
            <span className="usage-mono">{t('usage.txRefPrefix', { ref: tx.referenceShort })}</span>
          )}
        </div>
      )}
    </div>
  );
}

export const UsageDashboard: React.FC<UsageDashboardProps> = ({
  onClose,
  onBalanceChanged,
  onOpenConversation,
  userEmail,
  latestRunId: _latestRunId = null,
  embedded = false,
  initialAction = 'overview',
}) => {
  const { locale, t } = useI18n();
  const { formatRc, formatUnixDateTime, formatRelativeCountdown } = useUsageFormatting();
  const titleId = useId();
  const redeemTitleId = useId();
  const redeemInputId = useId();
  const redeemFeedbackId = useId();
  const feedbackCommentId = useId();

  const dialogRef = useRef<HTMLDivElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const redeemDialogRef = useRef<HTMLDivElement>(null);
  const redeemInputRef = useRef<HTMLInputElement>(null);
  const redeemTriggerRef = useRef<HTMLButtonElement | null>(null);
  const bodyScrollRef = useRef<HTMLDivElement>(null);

  const [activeTab, setActiveTab] = useState<UsageTab>(
    initialAction === 'plans' ? 'plans' : 'overview',
  );
  const [wallet, setWallet] = useState<WalletSummary | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [redeemOpen, setRedeemOpen] = useState(initialAction === 'redeem');
  const [promoCode, setPromoCode] = useState('');
  const [idempotencyKey, setIdempotencyKey] = useState(() => createIdempotencyKey('redeem'));
  const [redeeming, setRedeeming] = useState(false);
  const [redeemError, setRedeemError] = useState<string | null>(null);
  const [redeemSuccess, setRedeemSuccess] = useState<string | null>(null);

  const [showAllTx, setShowAllTx] = useState(false);
  const [showAllConversations, setShowAllConversations] = useState(false);
  const [expandedTxId, setExpandedTxId] = useState<string | null>(null);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [feedbackOpen, setFeedbackOpen] = useState(false);

  const [myReview, setMyReview] = useState<AccountFeedbackReview | null>(null);
  const [myReviewLoaded, setMyReviewLoaded] = useState(false);
  const [myReviewLoading, setMyReviewLoading] = useState(false);
  const [feedbackRating, setFeedbackRating] = useState(5);
  const [feedbackComment, setFeedbackComment] = useState('');
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [planSupportNote, setPlanSupportNote] = useState<string | null>(null);
  const [checkoutTarget, setCheckoutTarget] = useState<PublicPlanSpec | null>(null);

  const walletCallbacks = useRef({ onBalanceChanged, t });
  walletCallbacks.current = { onBalanceChanged, t };
  const walletSignature = useRef<string | null>(null);
  const walletLifetime = useRef<AbortController | null>(null);
  const walletRequest = useRef<Promise<void> | null>(null);

  const loadWallet = useCallback((signal?: AbortSignal, background = false): Promise<void> => {
    const activeSignal = signal ?? walletLifetime.current?.signal;
    if (activeSignal?.aborted) return Promise.resolve();
    if (walletRequest.current) return walletRequest.current;
    if (!background) setLoading(true);
    const request = (async () => {
      try {
        const next = await fetchUsageWallet(activeSignal);
        if (activeSignal?.aborted) return;
        const signature = JSON.stringify(next);
        if (signature !== walletSignature.current) {
          walletSignature.current = signature;
          setWallet(next);
          setLastSyncedAt(Math.floor(Date.now() / 1000));
          walletCallbacks.current.onBalanceChanged?.(next);
        }
        setError(null);
      } catch (err) {
        if (activeSignal?.aborted) return;
        const translate = walletCallbacks.current.t;
        setError(err instanceof UsageRefreshTimeout
          ? translate('usage.loadTimeout')
          : err instanceof CreditsApiError ? err.detail : translate('usage.loadErr'));
      } finally {
        if (!activeSignal?.aborted && !background) setLoading(false);
      }
    })();
    walletRequest.current = request;
    void request.finally(() => {
      if (walletRequest.current === request) walletRequest.current = null;
    });
    return request;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    walletLifetime.current = controller;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async (initial = false) => {
      if (controller.signal.aborted) return;
      if (initial || !document.hidden) await loadWallet(controller.signal, !initial);
      if (!controller.signal.aborted) {
        clearTimeout(timer);
        timer = setTimeout(() => { void poll(); }, 30000);
      }
    };
    const onVisibility = () => {
      clearTimeout(timer);
      if (!document.hidden) void poll();
    };
    void poll(true);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      controller.abort();
      clearTimeout(timer);
      walletRequest.current = null;
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [loadWallet]);

  const refreshAfterMutation = async () => {
    // A read begun before redemption/payment may contain the old balance.
    await walletRequest.current;
    await loadWallet();
  };

  useEffect(() => {
    if (initialAction === 'redeem') {
      setActiveTab('overview');
      setRedeemError(null);
      setRedeemSuccess(null);
      setRedeemOpen(true);
    } else if (initialAction === 'plans') {
      setActiveTab('plans');
    } else {
      setActiveTab('overview');
    }
  }, [initialAction]);

  const switchTab = (nextTab: UsageTab) => {
    setActiveTab(nextTab);
    bodyScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const parentModal = !embedded && Boolean(onClose);

  useEffect(() => {
    if (!parentModal) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closeBtnRef.current;
    dialogRef.current?.focus();

    return () => {
      document.body.style.overflow = previousOverflow;
      if (previousFocus?.isConnected) previousFocus.focus();
    };
  }, [parentModal]);

  useEffect(() => {
    if (!embedded || !redeemOpen) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [embedded, redeemOpen]);

  useLayoutEffect(() => {
    if (!redeemOpen) return;
    (redeemInputRef.current ?? redeemDialogRef.current)?.focus();
  }, [redeemOpen]);

  const closeRedeemModal = useCallback(() => {
    setRedeemOpen(false);
    const trigger = redeemTriggerRef.current;
    window.setTimeout(() => {
      if (trigger?.isConnected) trigger.focus();
    }, 0);
  }, []);

  useEffect(() => {
    const hasParentModal = !embedded && Boolean(onClose);
    if ((!hasParentModal && !redeemOpen) || checkoutTarget) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (redeemOpen) {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          closeRedeemModal();
          return;
        }
        if (event.key === 'Tab') {
          trapTabKey(event, redeemDialogRef.current);
        }
        return;
      }

      if (hasParentModal && onClose) {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          onClose();
          return;
        }
        if (event.key === 'Tab') {
          trapTabKey(event, dialogRef.current);
        }
      }
    };

    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [embedded, onClose, redeemOpen, closeRedeemModal, checkoutTarget]);

  const openRedeemModal = (trigger: HTMLButtonElement | null) => {
    redeemTriggerRef.current = trigger;
    setRedeemError(null);
    setRedeemSuccess(null);
    setRedeemOpen(true);
  };

  const handleRedeem = async (event: React.FormEvent) => {
    event.preventDefault();
    const validation = normalizeAndValidatePromoCode(promoCode);
    if (!validation.valid) {
      setRedeemError(validation.error);
      return;
    }
    if (redeemDialogRef.current?.contains(document.activeElement)) {
      redeemDialogRef.current.focus({ preventScroll: true });
    }
    setRedeeming(true);
    setRedeemError(null);
    setRedeemSuccess(null);
    try {
      const res = await redeemPromoCode(validation.code, idempotencyKey);
      setRedeemSuccess(
        `${t('usage.redeemCredited', { credits: formatRc(res.credits) })}${res.expires_at ? ` · ${formatUnixDateTime(res.expires_at)}` : ''}`,
      );
      setPromoCode('');
      setIdempotencyKey(createIdempotencyKey('redeem'));
      await refreshAfterMutation();
    } catch (err) {
      setRedeemError(err instanceof CreditsApiError ? err.detail : t('usage.redeemError'));
    } finally {
      setRedeeming(false);
    }
  };

  useEffect(() => {
    if (!feedbackOpen || myReviewLoaded) return;
    const controller = new AbortController();
    setMyReviewLoading(true);
    void fetchMyAccountFeedback(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setMyReview(res.submitted && res.review ? res.review : null);
        setMyReviewLoaded(true);
      })
      .catch(() => {
        // Silent fallback if isolated fixture doesn't expose GET /account/feedback
        if (!controller.signal.aborted) setMyReviewLoaded(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setMyReviewLoading(false);
      });
    return () => controller.abort();
  }, [feedbackOpen, myReviewLoaded]);

  const handleFeedbackSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (myReview) return;
    setFeedbackBusy(true);
    setFeedbackError(null);
    setFeedbackSuccess(null);
    const trimmedComment = feedbackComment.trim();
    try {
      const res = await submitAccountFeedback({
        rating: feedbackRating,
        comment: trimmedComment,
      });
      setMyReview(
        res.review ?? {
          id: 0,
          rating: feedbackRating,
          comment: trimmedComment,
          created_at: Math.floor(Date.now() / 1000),
        },
      );
      setMyReviewLoaded(true);
      setFeedbackComment('');
      setFeedbackSuccess(t('usage.feedbackSuccess'));
    } catch (err) {
      if (err instanceof CreditsApiError && err.status === 409) {
        try {
          const existing = await fetchMyAccountFeedback();
          if (existing.submitted && existing.review) {
            setMyReview(existing.review);
            setMyReviewLoaded(true);
            setFeedbackError(null);
            return;
          }
        } catch {
          // Fall through to showing error detail
        }
      }
      setFeedbackError(err instanceof CreditsApiError ? err.detail : t('usage.feedbackErr'));
    } finally {
      setFeedbackBusy(false);
    }
  };

  const nowSeconds = Date.now() / 1000;
  const snapshot = useMemo(
    () => (wallet ? localizeUsageSnapshot(buildUsageSnapshot(wallet, nowSeconds), t) : null),
    [wallet, nowSeconds, t],
  );

  // Credit history only displays credit additions & plan grants (no debits or holds).
  const grantTransactions = useMemo(
    () => (snapshot ? snapshot.transactions.filter((tx) => tx.category === 'grant' && tx.credits > 0) : []),
    [snapshot],
  );

  const displayedGrants = useMemo(
    () => (showAllTx ? grantTransactions : grantTransactions.slice(0, 8)),
    [grantTransactions, showAllTx],
  );

  const conversationUsage = wallet?.conversation_usage ?? [];
  const visibleConversations = useMemo(
    () => (showAllConversations ? conversationUsage : conversationUsage.slice(0, 4)),
    [conversationUsage, showAllConversations],
  );

  const totalGrantedActive = useMemo(() => {
    if (!snapshot) return 0;
    return snapshot.lotSummary.lots
      .filter((lot) => lot.status === 'active' || lot.status === 'held')
      .reduce((sum, lot) => sum + lot.grantedCredits, 0);
  }, [snapshot]);

  const creditBarRatio = useMemo(() => {
    if (!wallet || totalGrantedActive <= 0) return wallet && wallet.available_credits > 0 ? 100 : 0;
    return Math.min(100, Math.max(0, Math.round((wallet.available_credits / totalGrantedActive) * 100)));
  }, [wallet, totalGrantedActive]);

  const isUnlimitedAccount = Boolean(snapshot?.plan.isUltimate || wallet?.is_unlimited);
  const canUpgradePlan = Boolean(snapshot && !isUnlimitedAccount && !snapshot.plan.isMax);
  const currentPlanId = snapshot?.plan.isPaid ? wallet?.plan.plan : 'free';
  const activePlanSpec = useMemo(() => {
    if (!snapshot?.plan.plans?.length) return null;
    return snapshot.plan.plans.find((p) => p.id === (currentPlanId || 'free')) ?? null;
  }, [snapshot, currentPlanId]);

  const shellContent = (
    <MotionConfig reducedMotion="user">
    <div
      ref={dialogRef}
      tabIndex={parentModal ? -1 : undefined}
      className={embedded ? 'usage-shell usage-embedded' : 'usage-shell usage-dialog'}
    >
      <header className="usage-header">
        <div className="usage-header-copy">
          <div className="usage-eyebrow-row">
            <h2 id={titleId} className="usage-title">{t('usage.title')}</h2>
            {wallet && (
              <span className={`usage-sync-pill ${loading ? 'is-syncing' : ''}`} role="status">
                <span className="usage-sync-dot" aria-hidden="true" />
                <span>
                  {loading
                    ? t('usage.refreshing')
                    : lastSyncedAt
                      ? `${t('usage.syncedStatus')} · ${formatUnixDateTime(lastSyncedAt)}`
                      : t('usage.syncedStatus')}
                </span>
              </span>
            )}
          </div>
          <p className="usage-subtitle">
            {t('usage.subtitleFull')}
            {userEmail ? ` · ${userEmail}` : ''}
          </p>
        </div>

        <div className="usage-header-actions">
          <button
            type="button"
            className="btn btn-secondary btn-sm usage-refresh-btn"
            onClick={() => void loadWallet()}
            disabled={loading}
            aria-label={t('usage.refresh')}
          >
            <RefreshCw size={14} className={loading ? 'usage-spin' : ''} aria-hidden="true" />
            <span className="usage-refresh-label">{loading ? t('usage.refreshing') : t('usage.refresh')}</span>
          </button>
          {onClose && (
            <button
              ref={closeBtnRef}
              type="button"
              className="btn btn-secondary btn-sm usage-close-btn"
              onClick={onClose}
              aria-label={t('usage.close')}
            >
              <X size={15} aria-hidden="true" />
            </button>
          )}
        </div>
      </header>

      <div className="usage-nav-bar" role="tablist" aria-label={t('usage.navAria')}>
        {(
          [
            ['overview', t('usage.overviewTab'), null],
            ['plans', t('usage.upgradeTab'), null],
            ['history', t('usage.historyTab'), snapshot && snapshot.transactions.length > 0 ? snapshot.transactions.length : null],
          ] as const
        ).map(([tabKey, label, badge], index, list) => (
          <button
            key={tabKey}
            id={`${titleId}-tab-${tabKey}`}
            type="button"
            role="tab"
            aria-selected={activeTab === tabKey}
            aria-controls={`${titleId}-panel-${tabKey}`}
            tabIndex={activeTab === tabKey ? 0 : -1}
            className={`usage-nav-tab ${activeTab === tabKey ? 'is-active' : ''}`}
            onClick={() => switchTab(tabKey)}
            onKeyDown={(event) => {
              if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
              event.preventDefault();
              const nextIdx =
                event.key === 'ArrowRight'
                  ? (index + 1) % list.length
                  : (index - 1 + list.length) % list.length;
              const nextKey = list[nextIdx][0];
              switchTab(nextKey);
              const nextEl = document.getElementById(`${titleId}-tab-${nextKey}`);
              nextEl?.focus();
            }}
          >
            <span>{label}</span>
            {typeof badge === 'number' && <span className="usage-nav-count">{badge}</span>}
            {activeTab === tabKey && (
              <motion.span
                layoutId={`${titleId}-tab-bar`}
                className="usage-nav-indicator"
                transition={{ type: 'spring', stiffness: 400, damping: 34 }}
                aria-hidden="true"
              />
            )}
          </button>
        ))}
      </div>

      <div ref={bodyScrollRef} className="usage-body" aria-busy={loading}>
        {error && (
          <div className="usage-banner is-error" role="alert">
            <AlertCircle size={15} aria-hidden="true" />
            <div className="usage-banner-body">
              <span>
                {error}
                {wallet ? ` · ${t('usage.lastSyncedData')}` : ''}
              </span>
              <button
                type="button"
                className="usage-inline-action"
                onClick={() => void loadWallet()}
                disabled={loading}
              >
                {t('usage.retry')}
              </button>
            </div>
          </div>
        )}

        {loading && !wallet ? (
          <div className="usage-loading-state" role="status" aria-label={t('usage.loadingAria')}>
            <div className="usage-bento-grid">
              <div className="usage-skel usage-skel-card" />
              <div className="usage-skel usage-skel-card" />
            </div>
            <div className="usage-skel usage-skel-md" />
            <div className="usage-skel usage-skel-sm" />
          </div>
        ) : wallet && snapshot ? (
          <>
            {(snapshot.plan.isExpired ||
              snapshot.creditsExhausted ||
              snapshot.lotSummary.expiringSoonCredits > 0 ||
              snapshot.holdsSummary.uncertainCount > 0) && (
              <div className="usage-alerts" aria-label={t('usage.alertsAria')}>
                {snapshot.plan.isExpired && snapshot.plan.expiresAt && (
                  <div className="usage-banner is-warn" role="status">
                    <AlertTriangle size={15} aria-hidden="true" />
                    <div className="usage-banner-body">
                      <span>
                        {t('usage.previousPlanExpired', { date: formatUnixDateTime(snapshot.plan.expiresAt) })}
                      </span>
                      {activeTab !== 'plans' && (
                        <button
                          type="button"
                          className="usage-inline-action"
                          onClick={() => switchTab('plans')}
                        >
                          {t('usage.upgradeCta')}
                        </button>
                      )}
                    </div>
                  </div>
                )}
                {snapshot.creditsExhausted && (
                  <div className="usage-banner is-warn" role="status">
                    <AlertCircle size={15} aria-hidden="true" />
                    <div className="usage-banner-body">
                      <span>
                        {snapshot.hasHeldCredits
                          ? t('usage.heldAmount', { credits: formatRc(wallet.held_credits) })
                          : t('usage.redeemModalSub')}
                      </span>
                      {activeTab !== 'plans' && (
                        <button
                          type="button"
                          className="usage-inline-action"
                          onClick={() => switchTab('plans')}
                        >
                          {t('usage.upgradeCta')}
                        </button>
                      )}
                    </div>
                  </div>
                )}
                {snapshot.lotSummary.expiringSoonCredits > 0 && snapshot.lotSummary.earliestExpiringAt && (
                  <div className="usage-banner is-warn" role="status">
                    <Clock size={15} aria-hidden="true" />
                    <span>
                      {t('usage.expiringAmount', {
                        credits: formatRc(snapshot.lotSummary.expiringSoonCredits),
                        relative: formatRelativeCountdown(snapshot.lotSummary.earliestExpiringAt),
                        date: formatUnixDateTime(snapshot.lotSummary.earliestExpiringAt),
                      })}
                    </span>
                  </div>
                )}
                {snapshot.holdsSummary.uncertainCount > 0 && (
                  <div className="usage-banner is-warn" role="status">
                    <AlertTriangle size={15} aria-hidden="true" />
                    <span>
                      {t('usage.verifyingRequests', {
                        count: snapshot.holdsSummary.uncertainCount,
                        credits: formatRc(snapshot.holdsSummary.uncertainCredits),
                      })}
                    </span>
                  </div>
                )}
              </div>
            )}

            {activeTab === 'overview' && (
              <motion.div
                key="overview"
                id={`${titleId}-panel-overview`}
                role="tabpanel"
                aria-labelledby={`${titleId}-tab-overview`}
                className="usage-tab-panel"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
              >
                {/* Bento Hero Grid: Credits Wallet + Plan Summary */}
                <div className="usage-bento-grid">
                  <section className="usage-card usage-wallet-card" aria-label={t('usage.availableCredits')}>
                    <div className="usage-card-top">
                      <span className="usage-section-kicker">{t('usage.availableCredits')}</span>
                      {!isUnlimitedAccount && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm usage-redeem-trigger"
                          onClick={(e) => openRedeemModal(e.currentTarget)}
                        >
                          <Gift size={13} aria-hidden="true" />
                          <span>{t('usage.redeemGiftBtn')}</span>
                        </button>
                      )}
                    </div>

                    <div className="usage-credits-number-row">
                      <strong className="usage-hero-value">
                        {isUnlimitedAccount
                          ? `Ultimate (∞ ${t('pricing.creditsUnit')})`
                          : `${formatRc(wallet.available_credits)} ${t('pricing.creditsUnit')}`}
                      </strong>
                    </div>

                    <div className="usage-progress-track" aria-hidden="true">
                      <div
                        className="usage-progress-used is-credit"
                        style={{ width: `${isUnlimitedAccount ? 100 : creditBarRatio}%` }}
                      />
                    </div>

                    <div className="usage-stat-grid">
                      <div className="usage-stat-chip">
                        <span className="usage-stat-label">{t('usage.statUsed')}</span>
                        <strong className="usage-stat-val usage-mono">
                          {formatRc(snapshot.lotSummary.usedCreditsTotal)}
                        </strong>
                      </div>
                      <div className="usage-stat-chip">
                        <span className="usage-stat-label">{t('usage.statHeld')}</span>
                        <strong className="usage-stat-val usage-mono">
                          {formatRc(wallet.held_credits)}
                        </strong>
                      </div>
                      <div className="usage-stat-chip">
                        <span className="usage-stat-label">{t('usage.statExpired')}</span>
                        <strong className="usage-stat-val usage-mono">
                          {formatRc(snapshot.lotSummary.expiredCreditsTotal)}
                        </strong>
                      </div>
                    </div>

                    {snapshot.lotSummary.lots.length > 0 && (
                      <div className="usage-card-footer-link">
                        <button
                          type="button"
                          className="usage-text-btn"
                          aria-expanded={sourcesOpen}
                          onClick={() => setSourcesOpen((v) => !v)}
                        >
                          <span>
                            {sourcesOpen
                              ? t('usage.hideLots')
                              : t('usage.viewLots', { count: snapshot.lotSummary.lots.length })}
                          </span>
                          {sourcesOpen ? (
                            <ChevronUp size={13} aria-hidden="true" />
                          ) : (
                            <ChevronDown size={13} aria-hidden="true" />
                          )}
                        </button>
                      </div>
                    )}

                    {sourcesOpen && (
                      <div className="usage-lots-box">
                        <table className="usage-lots-table">
                          <thead>
                            <tr>
                              <th>{t('usage.lotsSource')}</th>
                              <th>{t('usage.lotsRemaining')}</th>
                              <th>{t('usage.lotsGranted')}</th>
                              <th>{t('usage.lotsExpires')}</th>
                              <th>{t('usage.lotsStatus')}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {snapshot.lotSummary.lots.map((lot) => (
                              <tr key={lot.lotId}>
                                <td>{lot.sourceLabel}</td>
                                <td className="usage-mono">
                                  {formatRc(lot.availableCredits)} {t('pricing.creditsUnit')}
                                </td>
                                <td className="usage-mono">
                                  {formatRc(lot.grantedCredits)} {t('pricing.creditsUnit')}
                                </td>
                                <td className="usage-mono">
                                  {lot.expiresAt ? formatUnixDateTime(lot.expiresAt) : '—'}
                                </td>
                                <td>
                                  <span className={`usage-lot-pill is-${lot.status}`}>{lot.statusLabel}</span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </section>

                  <section className="usage-card usage-plan-card" aria-label={t('usage.currentPlanLabel')}>
                    <div className="usage-card-top">
                      <span className="usage-section-kicker">{t('usage.currentPlanLabel')}</span>
                      {(snapshot.plan.isPaid || snapshot.plan.isExpired || isUnlimitedAccount) && (
                        <span className={`usage-plan-pill ${snapshot.plan.isPaid ? 'is-paid' : ''}`}>
                          {snapshot.plan.badgeLabel}
                        </span>
                      )}
                    </div>

                    <div className="usage-plan-card-body">
                      <h3 className="usage-plan-card-title">{snapshot.plan.headline}</h3>
                      <p className="usage-muted-line">
                        {isUnlimitedAccount
                          ? t('usage.unlimitedAdminLine')
                          : snapshot.plan.isPaid && snapshot.plan.expiresAt
                            ? t('usage.activeUntil', {
                                date: `${formatUnixDateTime(snapshot.plan.expiresAt)} (${formatRelativeCountdown(snapshot.plan.expiresAt)})`,
                              })
                            : t('usage.noAutoRenewBadge')}
                      </p>
                    </div>

                    <dl className="usage-plan-mini-specs">
                      <div>
                        <dt>{t('pricing.spec5h')}</dt>
                        <dd className="usage-mono">{formatCompactTokens(snapshot.quota5h.limit)}</dd>
                      </div>
                      <div>
                        <dt>{t('pricing.spec7d')}</dt>
                        <dd className="usage-mono">{formatCompactTokens(snapshot.quota7d.limit)}</dd>
                      </div>
                      <div>
                        <dt>{t('pricing.specChat')}</dt>
                        <dd className="usage-mono">
                          {isUnlimitedAccount
                            ? '∞'
                            : formatCompactTokens(
                                activePlanSpec?.chat_token_limit ??
                                  wallet.plan.chat_token_limit ??
                                  (snapshot.plan.isPaid ? 2_000_000 : 500_000),
                              )}
                        </dd>
                      </div>
                      <div>
                        <dt>{t('nb.title')}</dt>
                        <dd className="usage-mono">
                          {activePlanSpec?.notebook_limit ??
                            (isUnlimitedAccount || currentPlanId === 'max' ? 20 : snapshot.plan.isPaid ? 10 : 5)}
                        </dd>
                      </div>
                    </dl>

                    {!isUnlimitedAccount && (
                      <button
                        type="button"
                        className={`btn btn-sm usage-plan-card-cta ${canUpgradePlan ? 'btn-primary' : 'btn-secondary'}`}
                        onClick={() => switchTab('plans')}
                      >
                        <span>{canUpgradePlan ? t('usage.upgradeCta') : t('usage.managePlanCta')}</span>
                        <ArrowRight size={14} aria-hidden="true" />
                      </button>
                    )}
                  </section>
                </div>

                {/* Rolling Token Quotas */}
                <section className="usage-card" aria-label={t('usage.limitsHeading')}>
                  <div className="usage-section-head">
                    <div>
                      <h3 className="usage-section-heading">{t('usage.limitsHeading')}</h3>
                      <p className="usage-muted-line">{t('usage.limitsSub')}</p>
                    </div>
                  </div>
                  <div className="usage-quota-grid">
                    <QuotaCard quota={snapshot.quota5h} />
                    <QuotaCard quota={snapshot.quota7d} />
                  </div>
                </section>

                {/* Recent Activity Preview — per-conversation credit usage */}
                <section className="usage-card" aria-label={t('usage.recentActivity')}>
                  <div className="usage-section-head">
                    <h3 className="usage-section-heading">{t('usage.recentActivity')}</h3>
                    {conversationUsage.length > 4 && (
                      <button
                        type="button"
                        className="usage-text-btn"
                        aria-expanded={showAllConversations}
                        onClick={() => setShowAllConversations((v) => !v)}
                      >
                        <span>{showAllConversations ? t('usage.showLess') : t('usage.viewAllHistory')}</span>
                        <ArrowRight size={13} aria-hidden="true" />
                      </button>
                    )}
                  </div>

                  {visibleConversations.length === 0 ? (
                    <p className="usage-empty-note">{t('usage.recentConvEmpty')}</p>
                  ) : (
                    <div className="usage-history-list">
                      {visibleConversations.map((item) => {
                        const canOpen = item.can_open !== false;
                        const title = item.title?.trim() || item.paper_title?.trim() || t(canOpen ? 'history.untitled' : 'usage.convUnavailable');
                        const content = (
                          <>
                            <span className="usage-history-icon is-usage" aria-hidden="true">
                              <MessageSquare size={14} />
                            </span>
                            <div className="usage-history-meta">
                              <span className="usage-history-title-row">
                                <strong className="usage-conv-title">{title}</strong>
                              </span>
                              {item.paper_title && item.paper_title !== title && (
                                <span className="usage-conv-paper">{item.paper_title}</span>
                              )}
                              <span className="usage-history-date">
                                {formatUnixDateTime(item.last_used_at)}
                              </span>
                            </div>
                            <span className="usage-history-amount">
                              −{formatRc(item.credits_used)} {t('pricing.creditsUnit')}
                            </span>
                            {canOpen && (
                              <ChevronRight size={14} className="usage-conv-arrow" aria-hidden="true" />
                            )}
                          </>
                        );
                        return (
                          <div key={item.conversation_id} className="usage-history-row-wrap">
                            {canOpen ? (
                              <a
                                className="usage-conv-row is-clickable"
                                href={conversationTarget(window.location.protocol, window.location.pathname, item.conversation_id)}
                                title={title}
                                onClick={(event) => {
                                  if (onOpenConversation && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && event.button === 0) {
                                    event.preventDefault();
                                    onOpenConversation(item.conversation_id);
                                  }
                                }}
                              >
                                {content}
                              </a>
                            ) : (
                              <div className="usage-conv-row">{content}</div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>

                {/* Feedback (1 review per account) */}
                <section className="usage-card usage-feedback-section" aria-label={t('usage.feedbackHeading')}>
                  <div className="usage-feedback-head">
                    <div>
                      <h3 className="usage-section-heading">
                        <span>{t('usage.feedbackHeading')}</span>
                      </h3>
                      <p className="usage-muted-line">{t('usage.feedbackSub')}</p>
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      aria-expanded={feedbackOpen}
                      onClick={() => setFeedbackOpen((v) => !v)}
                    >
                      {feedbackOpen ? (
                        <ChevronUp size={14} aria-hidden="true" />
                      ) : (
                        <ChevronDown size={14} aria-hidden="true" />
                      )}
                      <span>{feedbackOpen ? t('usage.feedbackHide') : t('usage.feedbackSend')}</span>
                    </button>
                  </div>

                  {feedbackOpen && (
                    myReviewLoading && !myReviewLoaded ? (
                      <p className="usage-muted-line" role="status">…</p>
                    ) : myReview ? (
                      <div className="usage-review-submitted" role="status">
                        <div className="usage-review-submitted-top">
                          <span className="usage-review-stars" aria-label={`${myReview.rating} / 5`}>
                            {[1, 2, 3, 4, 5].map((value) => (
                              <Star
                                key={value}
                                size={15}
                                className={myReview.rating >= value ? 'is-filled' : 'is-empty'}
                                fill={myReview.rating >= value ? 'currentColor' : 'none'}
                                aria-hidden="true"
                              />
                            ))}
                            <strong>{myReview.rating} / 5</strong>
                          </span>
                          <span className="usage-history-date">{formatUnixDateTime(myReview.created_at)}</span>
                        </div>
                        <p className="usage-review-comment">
                          {myReview.comment ? myReview.comment : <span className="usage-muted-line">{t('usage.feedbackNoComment')}</span>}
                        </p>
                        <div className="usage-review-foot">
                          <CheckCircle2 size={14} aria-hidden="true" />
                          <span>{t('usage.feedbackAlreadySubmitted')} · {t('usage.feedbackOnePerAccount')}</span>
                        </div>
                      </div>
                    ) : (
                      <form
                        className="usage-feedback-form"
                        onSubmit={(e) => void handleFeedbackSubmit(e)}
                      >
                        <div className="usage-rating-row" role="group" aria-label={t('usage.ratingAria')}>
                          {[1, 2, 3, 4, 5].map((value) => (
                            <button
                              key={value}
                              type="button"
                              className={`usage-rating-btn ${feedbackRating >= value ? 'is-active' : ''} ${feedbackRating === value ? 'is-selected' : ''}`}
                              aria-pressed={feedbackRating === value}
                              aria-label={t('usage.starAria', { value })}
                              onClick={() => setFeedbackRating(value)}
                            >
                              <Star
                                size={13}
                                fill={feedbackRating >= value ? 'currentColor' : 'none'}
                                aria-hidden="true"
                              />
                              <span>{value}</span>
                            </button>
                          ))}
                        </div>
                        <label htmlFor={feedbackCommentId} className="usage-label">
                          {t('usage.commentsLabel')}
                        </label>
                        <textarea
                          id={feedbackCommentId}
                          className="usage-textarea"
                          maxLength={2000}
                          placeholder={t('usage.commentsPlaceholder')}
                          value={feedbackComment}
                          onChange={(e) => setFeedbackComment(e.target.value)}
                        />
                        <div className="usage-feedback-actions">
                          <button
                            type="submit"
                            className="btn btn-primary btn-sm"
                            disabled={feedbackBusy}
                          >
                            {feedbackBusy ? t('usage.submittingFeedback') : t('usage.feedbackSubmit')}
                          </button>
                        </div>
                        {feedbackError && (
                          <div className="usage-banner is-error" role="alert">
                            <AlertCircle size={15} aria-hidden="true" />
                            <span>{feedbackError}</span>
                          </div>
                        )}
                        {feedbackSuccess && (
                          <div className="usage-banner is-success" role="status">
                            <CheckCircle2 size={15} aria-hidden="true" />
                            <span>{feedbackSuccess}</span>
                          </div>
                        )}
                      </form>
                    )
                  )}
                </section>
              </motion.div>
            )}

            {activeTab === 'plans' && (
              <motion.div
                key="plans"
                id={`${titleId}-panel-plans`}
                role="tabpanel"
                aria-labelledby={`${titleId}-tab-plans`}
                className="usage-tab-panel"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
              >
                <section className="usage-plans-banner" aria-label={t('usage.plansHeading')}>
                  <div className="usage-plans-banner-copy">
                    <h3 className="usage-section-heading">{t('settings.upgradeTitle')}</h3>
                    <p className="usage-muted-line">
                      {t('usage.plansSub')}
                    </p>
                  </div>
                  <div className="usage-plans-meta-pills">
                    <span className={`usage-plan-pill ${snapshot.plan.isPaid ? 'is-paid' : ''}`}>
                      {t('usage.currentPlanLabel')}: {snapshot.plan.badgeLabel}
                    </span>
                    <span className="usage-plans-assurance">
                      <ShieldCheck size={14} aria-hidden="true" />
                      <span>{t('usage.noAutoRenewBadge')}</span>
                    </span>
                  </div>
                </section>

                <PricingPlans
                  plans={snapshot.plan.plans}
                  currentPlan={snapshot.plan.isPaid ? wallet.plan.plan : 'free'}
                  paymentsEnabled={snapshot.plan.paymentsEnabled}
                  usdToVndRate={snapshot.plan.usdToVndRate}
                  actionNote={planSupportNote}
                  onSelectPlan={(plan) => {
                    setPlanSupportNote(null);
                    setCheckoutTarget(plan);
                  }}
                  onSelectManualAction={(plan) => {
                    setPlanSupportNote(
                      t('pricing.manualActivation', {
                        plan: plan.name,
                        price: formatLocalizedPriceFromVnd(
                          plan.price_vnd,
                          locale,
                          snapshot.plan.usdToVndRate ?? 25400,
                        ),
                        days: plan.duration_days ?? 30,
                        credits: `${formatLocaleNumber(plan.credits, locale)} ${t('pricing.creditsUnit')}`,
                      }),
                    );
                  }}
                />

                <div className="usage-contact-strip">
                  <span className="usage-muted-line">{t('usage.contactStrip')}</span>

                </div>
              </motion.div>
            )}

            {activeTab === 'history' && (
              <motion.div
                key="history"
                id={`${titleId}-panel-history`}
                role="tabpanel"
                aria-labelledby={`${titleId}-tab-history`}
                className="usage-tab-panel"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
              >
                {snapshot.lotSummary.lots.length > 0 && (
                  <section className="usage-card" aria-label={t('usage.activeLotsHeading')}>
                    <div className="usage-section-head">
                      <h3 className="usage-section-heading">{t('usage.activeLotsHeading')}</h3>
                      <span className="usage-plan-pill">
                        {snapshot.lotSummary.lots.length}
                      </span>
                    </div>
                    <div className="usage-lots-box">
                      <table className="usage-lots-table">
                        <thead>
                          <tr>
                            <th>{t('usage.lotsSource')}</th>
                            <th>{t('usage.lotsRemaining')}</th>
                            <th>{t('usage.lotsGranted')}</th>
                            <th>{t('usage.lotsExpires')}</th>
                            <th>{t('usage.lotsStatus')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {snapshot.lotSummary.lots.map((lot) => (
                            <tr key={lot.lotId}>
                              <td>{lot.sourceLabel}</td>
                              <td className="usage-mono">
                                {formatRc(lot.availableCredits)} {t('pricing.creditsUnit')}
                              </td>
                              <td className="usage-mono">
                                {formatRc(lot.grantedCredits)} {t('pricing.creditsUnit')}
                              </td>
                              <td className="usage-mono">
                                {lot.expiresAt ? formatUnixDateTime(lot.expiresAt) : '—'}
                              </td>
                              <td>
                                <span className={`usage-lot-pill is-${lot.status}`}>{lot.statusLabel}</span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                <section className="usage-card" aria-label={t('usage.historyHeading')}>
                  <div className="usage-section-head">
                    <h3 className="usage-section-heading">{t('usage.historyHeading')}</h3>
                    <span className="usage-plan-pill">{grantTransactions.length}</span>
                  </div>

                  {displayedGrants.length === 0 ? (
                    <p className="usage-empty-note">{t('usage.creditsAddedEmpty')}</p>
                  ) : (
                    <div className="usage-history-list">
                      {displayedGrants.map((tx) => (
                        <TransactionRow
                          key={tx.transactionId}
                          tx={tx}
                          expanded={expandedTxId === tx.transactionId}
                          onToggle={() =>
                            setExpandedTxId((prev) =>
                              prev === tx.transactionId ? null : tx.transactionId,
                            )
                          }
                        />
                      ))}
                    </div>
                  )}

                  {grantTransactions.length > 8 && (
                    <button
                      type="button"
                      className="usage-view-all-btn"
                      onClick={() => setShowAllTx((v) => !v)}
                    >
                      <span>
                        {showAllTx
                          ? t('usage.showRecentTx')
                          : t('usage.viewAllTx', { count: grantTransactions.length })}
                      </span>
                      <span aria-hidden="true">→</span>
                    </button>
                  )}
                </section>
              </motion.div>
            )}
          </>
        ) : null}
      </div>
    </div>
    </MotionConfig>
  );

  const redeemModal = redeemOpen ? (
    <MotionConfig reducedMotion="user">
    <div
      className="usage-submodal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !redeeming) closeRedeemModal();
      }}
    >
      <motion.div
        ref={redeemDialogRef}
        className="usage-submodal"
        role="dialog"
        tabIndex={-1}
        aria-modal="true"
        aria-labelledby={redeemTitleId}
        data-redeem-dialog="true"
        initial={{ opacity: 0, y: 10, scale: 0.975 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
      >
        <div className="usage-redeem-header">
          <div className="usage-redeem-head-main">
            <span className="usage-redeem-emblem" aria-hidden="true">
              <Gift size={18} />
            </span>
            <div className="usage-redeem-head-copy">
              <h3 id={redeemTitleId} className="usage-submodal-title">{t('usage.redeemModalTitle')}</h3>
              <p className="usage-submodal-copy">{t('usage.redeemModalSub')}</p>
            </div>
          </div>
          <button
            type="button"
            className="usage-submodal-close"
            onClick={closeRedeemModal}
            disabled={redeeming}
            aria-label={t('usage.closeRedeemAria')}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <form className="usage-redeem-form" onSubmit={(e) => void handleRedeem(e)} noValidate>
          <div className="usage-redeem-label-row">
            <label htmlFor={redeemInputId} className="usage-redeem-label">
              {t('usage.redeemGiftBtn')}
            </label>
            {wallet && !isUnlimitedAccount && (
              <span className="usage-redeem-balance">
                {formatRc(wallet.available_credits)} {t('pricing.creditsUnit')}
              </span>
            )}
          </div>

          <div className="usage-redeem-input-wrap">
            <Ticket size={15} className="usage-redeem-input-icon" aria-hidden="true" />
            <input
              ref={redeemInputRef}
              id={redeemInputId}
              type="text"
              className="usage-input usage-redeem-input"
              maxLength={64}
              autoComplete="off"
              spellCheck={false}
              placeholder={t('usage.redeemPlaceholder')}
              value={promoCode}
              disabled={redeeming}
              aria-invalid={redeemError ? 'true' : undefined}
              aria-describedby={redeemError || redeemSuccess ? redeemFeedbackId : undefined}
              onChange={(e) => {
                setPromoCode(e.target.value);
                setIdempotencyKey(createIdempotencyKey('redeem'));
                if (redeemError) setRedeemError(null);
              }}
            />
            {promoCode.length > 0 && !redeeming && (
              <button
                type="button"
                className="usage-redeem-clear"
                tabIndex={-1}
                aria-label="Clear code"
                onClick={() => {
                  setPromoCode('');
                  setRedeemError(null);
                  redeemInputRef.current?.focus();
                }}
              >
                <X size={13} aria-hidden="true" />
              </button>
            )}
          </div>

          {redeemError && (
            <motion.div
              id={redeemFeedbackId}
              className="usage-banner is-error"
              role="alert"
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              <AlertCircle size={15} aria-hidden="true" />
              <span>{redeemError}</span>
            </motion.div>
          )}

          {redeemSuccess && (
            <motion.div
              id={redeemFeedbackId}
              className="usage-banner is-success"
              role="status"
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              <CheckCircle2 size={15} aria-hidden="true" />
              <span className="usage-mono">{redeemSuccess}</span>
            </motion.div>
          )}

          <div className="usage-redeem-actions">
            <button
              type="button"
              className="btn btn-secondary usage-redeem-cancel"
              onClick={closeRedeemModal}
              disabled={redeeming}
            >
              <span>{t('ann.cancel')}</span>
            </button>
            <button type="submit" className="btn btn-primary usage-redeem-submit" disabled={redeeming}>
              {redeeming ? (
                <>
                  <LoaderCircle size={15} className="usage-spin" aria-hidden="true" />
                  <span>{t('usage.redeemBtn')}</span>
                </>
              ) : (
                <>
                  <span>{t('usage.redeemBtn')}</span>
                  <ArrowRight size={14} className="usage-redeem-arrow" aria-hidden="true" />
                </>
              )}
            </button>
          </div>
        </form>

        <div className="usage-redeem-footer">
          <ShieldCheck size={14} aria-hidden="true" />
          <p className="usage-submodal-note">{t('usage.redeemNote')}</p>
        </div>
      </motion.div>
    </div>
    </MotionConfig>
  ) : null;

  const checkoutModal = checkoutTarget ? (
    <CheckoutModal
      plan={checkoutTarget}
      currentPlan={snapshot?.plan.isPaid ? wallet?.plan.plan : 'free'}
      usdToVndRate={snapshot?.plan.usdToVndRate}
      onClose={() => setCheckoutTarget(null)}
      onPaid={() => {
        void refreshAfterMutation();
      }}
    />
  ) : null;

  if (embedded) {
    return (
      <>
        {shellContent}
        {redeemModal}
        {checkoutModal}
      </>
    );
  }

  return (
    <>
      <div
        className="usage-backdrop"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-hidden={redeemOpen || Boolean(checkoutTarget) || undefined}
        onClick={(e) => {
          if (e.target === e.currentTarget && onClose && !redeemOpen && !checkoutTarget) onClose();
        }}
      >
        {shellContent}
      </div>
      {redeemModal}
      {checkoutModal}
    </>
  );
};
