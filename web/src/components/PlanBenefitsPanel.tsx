import React from 'react';
import { ArrowRight, Check, ShieldCheck } from 'lucide-react';
import { formatRc, type PublicPlanSpec } from '../credits-api.ts';
import { useI18n } from '../i18n.tsx';
import { formatLocalizedPriceFromVnd } from './PricingPlans.tsx';

interface PlanBenefitsPanelProps {
  planId: 'pro' | 'max';
  planSpec?: PublicPlanSpec;
  usdToVndRate?: number | null;
  paymentsEnabled?: boolean | null;
  secondaryLabel: string;
  onSecondary: () => void;
  onProceedToPay: () => void;
}

function formatMillionTokens(tokens: number): string {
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

export const PlanBenefitsPanel: React.FC<PlanBenefitsPanelProps> = ({
  planId,
  planSpec,
  usdToVndRate,
  paymentsEnabled = true,
  secondaryLabel,
  onSecondary,
  onProceedToPay,
}) => {
  const { locale, t } = useI18n();
  const isMax = planId === 'max';
  const planTitle = isMax ? 'Research Max' : 'Research Pro';
  const tagline = isMax ? t('pricing.tagline.max') : t('pricing.tagline.pro');
  const priceVnd = planSpec?.price_vnd ?? (isMax ? 100_000 : 50_000);
  const localizedPrice = formatLocalizedPriceFromVnd(priceVnd, locale, usdToVndRate ?? 25_400);
  const creditsAmount = planSpec?.credits ?? (isMax ? 15_000 : 5_000);
  const durationDays = planSpec?.duration_days ?? 30;
  const quota5h = formatMillionTokens(planSpec?.tokens_5h ?? (isMax ? 3_000_000 : 1_000_000));
  const quota7d = formatMillionTokens(planSpec?.tokens_7d ?? (isMax ? 30_000_000 : 10_000_000));
  const chatWindow = formatMillionTokens(planSpec?.chat_token_limit ?? 2_000_000);

  const benefits = [
    {
      title: `+${formatRc(creditsAmount)} ${t('pricing.creditsUnit')}`,
      desc: t('pay.benefitCreditsDesc'),
    },
    {
      title: `${t('pricing.tokens5h', { tokens: quota5h })} · ${t('pricing.tokens7d', { tokens: quota7d })}`,
      desc: null,
    },
    {
      title: t('pricing.chatWindow', { tokens: chatWindow }),
      desc: null,
    },
    {
      title: t('pay.benefitAgent'),
      desc: null,
    },
    {
      title: t('pricing.notebooks', { count: planSpec?.notebook_limit ?? (isMax ? 20 : 10) }),
      desc: t('pricing.notebooksDesc'),
    },
    {
      title: t('pay.benefitOneTime'),
      desc: null,
    },
  ];

  return (
    <div className="pl-benefits-panel" role="region" aria-label={t('pay.benefitsTitle', { plan: planTitle })}>
      <div className="pl-benefits-hero">
        <div className="pl-benefits-hero-copy">
          <div className="pl-benefits-badges">
            <span className="pl-checkout-plan-badge">
              {t('pay.daysNoAutoRenew', { days: durationDays })}
            </span>
          </div>
          <h3 className="pl-benefits-title">{t('pay.benefitsTitle', { plan: planTitle })}</h3>
          <p className="pl-benefits-sub">
            {tagline} {t('pay.benefitsSub', { days: durationDays })}
          </p>
        </div>

        <div className="pl-benefits-price-box">
          <strong className="pl-checkout-vnd">{priceVnd.toLocaleString('vi-VN')} ₫</strong>
          {locale !== 'vi' && <span className="pl-checkout-equiv">≈ {localizedPrice}</span>}
        </div>
      </div>

      <div className="pl-benefits-metrics">
        <div className="pl-benefits-metric">
          <strong>+{formatRc(creditsAmount)}</strong>
          <span>{t('pricing.creditsUnit')}</span>
        </div>
        <div className="pl-benefits-metric">
          <strong>{quota5h} / 5h</strong>
          <span>{quota7d} / 7d</span>
        </div>
        <div className="pl-benefits-metric">
          <strong>{durationDays} {t('pricing.days')}</strong>
          <span>{t('pricing.chatWindow', { tokens: chatWindow })}</span>
        </div>
      </div>

      <div className="pl-benefits-card">
        <div className="pl-benefits-card-head">
          <span>{t('pay.whatsIncluded')}</span>
        </div>
        <ul className="pl-benefits-list">
          {benefits.map((item) => (
            <li key={item.title}>
              <span className="pl-benefits-check" aria-hidden="true">
                <Check size={14} strokeWidth={2.2} />
              </span>
              <div className="pl-benefits-item-text">
                <strong>{item.title}</strong>
                {item.desc && <span>{item.desc}</span>}
              </div>
            </li>
          ))}
        </ul>
      </div>

      <div className="pl-checkout-security-note">
        <ShieldCheck size={14} aria-hidden="true" />
        <span>{t('pay.securityNote')}</span>
      </div>

      <div className="pl-benefits-actions">
        <button type="button" className="btn btn-secondary" onClick={onSecondary}>
          {secondaryLabel}
        </button>
        <button
          type="button"
          className="btn btn-primary pl-benefits-pay-btn"
          disabled={paymentsEnabled === false}
          onClick={onProceedToPay}
        >
          <span>{t('pay.proceedToPay')}</span>
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
};
