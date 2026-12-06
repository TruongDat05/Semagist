import React, { useEffect, useState } from 'react';
import { MotionConfig, motion } from 'motion/react';
import { Check } from 'lucide-react';
import {
  fetchPublicPlans,
  type PublicPlanSpec,
} from '../credits-api.ts';
import { useI18n, type Locale } from '../i18n';
import './PricingPlans.css';

interface PricingPlansProps {
  plans?: PublicPlanSpec[];
  currentPlan?: string;
  paymentsEnabled?: boolean;
  usdToVndRate?: number | null;
  compact?: boolean;
  onSelectPlan?: (plan: PublicPlanSpec) => void;
  onSelectManualAction?: (plan: PublicPlanSpec) => void;
  actionNote?: string | null;
}

const DEFAULT_VND_PER_USD = 25_400;

interface CurrencyConfig {
  code: 'USD' | 'VND' | 'EUR' | 'CNY';
  intlLocale: string;
  perUsd: number;
  decimals: number;
}

export function currencyForLocale(locale: Locale, usdToVndRate = DEFAULT_VND_PER_USD): CurrencyConfig {
  const safeRate = Number.isFinite(usdToVndRate) && usdToVndRate > 0 ? usdToVndRate : DEFAULT_VND_PER_USD;
  switch (locale) {
    case 'vi':
      return { code: 'VND', intlLocale: 'vi-VN', perUsd: safeRate, decimals: 0 };
    case 'fr':
      return { code: 'EUR', intlLocale: 'fr-FR', perUsd: 0.92, decimals: 2 };
    case 'de':
      return { code: 'EUR', intlLocale: 'de-DE', perUsd: 0.92, decimals: 2 };
    case 'es':
      return { code: 'EUR', intlLocale: 'es-ES', perUsd: 0.92, decimals: 2 };
    case 'zh':
      return { code: 'CNY', intlLocale: 'zh-CN', perUsd: 7.25, decimals: 2 };
    case 'en':
    default:
      return { code: 'USD', intlLocale: 'en-US', perUsd: 1, decimals: 2 };
  }
}

export function formatLocalizedPriceFromVnd(
  amountVnd: number,
  locale: Locale,
  usdToVndRate = DEFAULT_VND_PER_USD,
): string {
  const safeRate = Number.isFinite(usdToVndRate) && usdToVndRate > 0 ? usdToVndRate : DEFAULT_VND_PER_USD;
  const cfg = currencyForLocale(locale, safeRate);
  if (!amountVnd) {
    if (cfg.code === 'VND') return '0đ';
    return new Intl.NumberFormat(cfg.intlLocale, {
      style: 'currency',
      currency: cfg.code,
      maximumFractionDigits: 0,
    }).format(0);
  }
  if (cfg.code === 'VND') {
    return `${Math.round(amountVnd).toLocaleString('vi-VN')}đ`;
  }
  const converted = (amountVnd / safeRate) * cfg.perUsd;
  return new Intl.NumberFormat(cfg.intlLocale, {
    style: 'currency',
    currency: cfg.code,
    minimumFractionDigits: cfg.decimals,
    maximumFractionDigits: cfg.decimals,
  }).format(converted);
}

export function formatLocaleNumber(value: number, locale: Locale): string {
  return value.toLocaleString(currencyForLocale(locale).intlLocale);
}

function formatQuotaTokens(tokens: number): string {
  if (tokens >= 1_000_000) {
    const millions = tokens / 1_000_000;
    return `${Number.isInteger(millions) ? millions : millions.toFixed(1)}M`;
  }
  if (tokens >= 1_000) {
    const thousands = tokens / 1_000;
    return `${Number.isInteger(thousands) ? thousands : thousands.toFixed(1)}K`;
  }
  return tokens.toLocaleString();
}

export const PricingPlans: React.FC<PricingPlansProps> = ({
  plans: suppliedPlans,
  currentPlan,
  paymentsEnabled,
  usdToVndRate,
  compact = false,
  onSelectPlan,
  onSelectManualAction,
  actionNote,
}) => {
  const { locale, t } = useI18n();
  const [fetchedPlans, setFetchedPlans] = useState<PublicPlanSpec[] | null>(null);
  const [fetchedPaymentsEnabled, setFetchedPaymentsEnabled] = useState<boolean>(false);
  const [fetchedRate, setFetchedRate] = useState<number>(DEFAULT_VND_PER_USD);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedPlanMessage, setSelectedPlanMessage] = useState<string | null>(null);

  const hasSupplied = Boolean(suppliedPlans && suppliedPlans.length > 0);

  useEffect(() => {
    if (hasSupplied && paymentsEnabled !== undefined && usdToVndRate != null) return;
    const controller = new AbortController();
    fetchPublicPlans(controller.signal)
      .then((res) => {
        if (!hasSupplied) setFetchedPlans(res.plans);
        setFetchedPaymentsEnabled(Boolean(res.payments_enabled));
        if (typeof res.usd_to_vnd_rate === 'number' && Number.isFinite(res.usd_to_vnd_rate) && res.usd_to_vnd_rate > 0) {
          setFetchedRate(res.usd_to_vnd_rate);
        }
        setLoadError(null);
      })
      .catch((err) => {
        if (controller.signal.aborted || hasSupplied) return;
        setLoadError(err instanceof Error ? err.message : 'Unable to load pricing plans.');
      });
    return () => controller.abort();
  }, [hasSupplied, paymentsEnabled, usdToVndRate]);

  const plans = hasSupplied ? suppliedPlans! : fetchedPlans;
  const effectivePaymentsEnabled = paymentsEnabled ?? fetchedPaymentsEnabled;
  const effectiveRate =
    typeof usdToVndRate === 'number' && Number.isFinite(usdToVndRate) && usdToVndRate > 0
      ? usdToVndRate
      : fetchedRate;

  const formatPrice = (amountVnd: number): string =>
    formatLocalizedPriceFromVnd(amountVnd, locale, effectiveRate);
  const formatPlanCredits = (amount: number): string =>
    `${formatLocaleNumber(amount, locale)} ${t('pricing.creditsUnit')}`;

  const planDisplayTitle = (plan: PublicPlanSpec): string => {
    if (plan.id === 'max') return t('pricing.max');
    if (plan.id === 'pro') return t('pricing.pro');
    return t('pricing.free');
  };

  const planTagline = (id: string): string => {
    if (id === 'max') return t('pricing.tagline.max');
    if (id === 'pro') return t('pricing.tagline.pro');
    return t('pricing.tagline.free');
  };

  const planQuotaSpecs = (plan: PublicPlanSpec) => [
    {
      label: t('pricing.specCredits'),
      value: `${formatLocaleNumber(plan.credits, locale)}`,
    },
    {
      label: t('pricing.spec5h'),
      value: formatQuotaTokens(plan.tokens_5h),
    },
    {
      label: t('pricing.spec7d'),
      value: formatQuotaTokens(plan.tokens_7d),
    },
    {
      label: t('pricing.specChat'),
      value: formatQuotaTokens(plan.chat_token_limit ?? (plan.id === 'free' ? 500_000 : 2_000_000)),
    },
  ];

  const planBullets = (plan: PublicPlanSpec): string[] => {
    const notebooks = t('pricing.notebooks', { count: plan.notebook_limit ?? ({ free: 5, pro: 10, max: 20 }[plan.id] ?? 5) });
    if (plan.id === 'max') {
      return [
        t('pricing.tierSummary.max'),
        t('pricing.everythingPro'),
        notebooks,
        plan.auto_renew ? t('pricing.autoRenew') : t('pricing.noAutoRenew'),
      ];
    }
    if (plan.id === 'pro') {
      return [
        t('pricing.tierSummary.pro'),
        t('pricing.everythingFree'),
        notebooks,
        plan.auto_renew ? t('pricing.autoRenew') : t('pricing.noAutoRenew'),
      ];
    }
    return [
      t('pricing.welcomeBonus', { credits: formatPlanCredits(plan.credits) }),
      t('pricing.tierSummary.free'),
      notebooks,
      t('pricing.analysisAgent'),
      t('pricing.citationsRoom'),
    ];
  };

  if (loadError && !plans) {
    return (
      <div className="pl-pricing-status" role="status">
        {loadError}
      </div>
    );
  }

  if (!plans) {
    return (
      <div className={`pl-pricing-grid ${compact ? 'is-compact' : ''}`} aria-label="Loading plans">
        {[0, 1, 2].map((i) => (
          <div key={i} className="pl-pricing-card is-skeleton" aria-hidden="true">
            <div className="pl-pricing-skel-line is-short" />
            <div className="pl-pricing-skel-line is-price" />
            <div className="pl-pricing-skel-line" />
          </div>
        ))}
      </div>
    );
  }

  const normalizedCurrent = currentPlan?.toLowerCase();

  return (
    <MotionConfig reducedMotion="user">
    <div className="pl-pricing-wrap">
      <div className={`pl-pricing-grid ${compact ? 'is-compact' : ''}`}>
        {plans.map((plan, idx) => {
          const isCurrent = Boolean(normalizedCurrent && normalizedCurrent === plan.id);
          const isPaidTier = plan.id !== 'free';
          const isRecommended =
            !isCurrent &&
            (((!normalizedCurrent || normalizedCurrent === 'free') && plan.id === 'pro') ||
              (normalizedCurrent === 'pro' && plan.id === 'max'));
          const isBlockedDowngrade = normalizedCurrent === 'max' && plan.id === 'pro';
          const isAdminMaxUpgrade = normalizedCurrent === 'pro' && plan.id === 'max';
          const isDisabled =
            isCurrent ||
            isBlockedDowngrade ||
            (Boolean(normalizedCurrent) && !isPaidTier);

          let ctaLabel = t('pricing.freeTier');
          if (isCurrent) {
            ctaLabel = t('pricing.currentPlan');
          } else if (isBlockedDowngrade) {
            ctaLabel = t('pricing.includedInMax');
          } else if (isAdminMaxUpgrade) {
            ctaLabel = t('pricing.contactAdminMax');
          } else if (isPaidTier) {
            ctaLabel = plan.id === 'max' ? t('pricing.upgradeMax') : t('pricing.upgradePro');
          } else if (normalizedCurrent) {
            ctaLabel = t('pricing.freeTier');
          } else {
            ctaLabel = t('pricing.startFree');
          }

          return (
            <motion.article
              key={plan.id}
              className={`pl-pricing-card ${isCurrent ? 'is-current' : ''} ${isRecommended ? 'is-recommended' : ''}`}
              aria-label={`${planDisplayTitle(plan)}`}
              initial={{ opacity: 0, y: 24, scale: 0.965 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              transition={{
                duration: 0.42,
                delay: 0.04 + idx * 0.11,
                ease: [0.22, 1, 0.36, 1],
              }}
            >
              <header className="pl-pricing-head">
                <div className="pl-pricing-title-row">
                  <h3 className="pl-pricing-name">{planDisplayTitle(plan)}</h3>
                  {isCurrent ? (
                    <span className="pl-pricing-current-badge">{t('pricing.currentPlan')}</span>
                  ) : isRecommended ? (
                    <span className="pl-pricing-rec-badge">{t('pricing.recommended')}</span>
                  ) : null}
                </div>
                <p className="pl-pricing-desc">{planTagline(plan.id)}</p>
              </header>

              <div className="pl-pricing-price-row">
                <strong className="pl-pricing-price">{formatPrice(plan.price_vnd)}</strong>
                {plan.duration_days != null && (
                  <span className="pl-pricing-duration">/ {plan.duration_days} {t('pricing.days')}</span>
                )}
              </div>

              <button
                type="button"
                disabled={isDisabled}
                className={`pl-pricing-cta ${
                  isDisabled
                    ? 'is-muted'
                    : isRecommended
                      ? 'is-primary'
                      : isPaidTier
                        ? 'is-solid'
                        : 'is-secondary'
                }`}
                onClick={() => {
                  if (isDisabled) return;
                  if (onSelectPlan && isPaidTier && effectivePaymentsEnabled) {
                    setSelectedPlanMessage(null);
                    onSelectPlan(plan);
                    return;
                  }
                  if (onSelectManualAction) {
                    onSelectManualAction(plan);
                    return;
                  }
                  if (isPaidTier && !effectivePaymentsEnabled) {
                    setSelectedPlanMessage(
                      t('pricing.manualActivation', {
                        plan: planDisplayTitle(plan),
                        price: formatPrice(plan.price_vnd),
                        days: plan.duration_days ?? 30,
                        credits: formatPlanCredits(plan.credits),
                      }),
                    );
                  }
                }}
              >
                {ctaLabel}
              </button>

              <dl className="pl-pricing-specs">
                {planQuotaSpecs(plan).map((spec) => (
                  <div key={spec.label} className="pl-pricing-spec-cell">
                    <dt>{spec.label}</dt>
                    <dd>{spec.value}</dd>
                  </div>
                ))}
              </dl>

              <ul className="pl-pricing-features">
                {planBullets(plan).map((item) => (
                  <li key={item}>
                    <Check size={14} strokeWidth={2.2} aria-hidden="true" />
                    <span>{item}</span>
                  </li>
                ))}
              </ul>
            </motion.article>
          );
        })}
      </div>

      {(actionNote || selectedPlanMessage) && (
        <p className="pl-pricing-footnote" role="status">
          {selectedPlanMessage || actionNote}
        </p>
      )}
    </div>
    </MotionConfig>
  );
};
