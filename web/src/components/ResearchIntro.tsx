import React from 'react';
import { ArrowRight, X } from 'lucide-react';
import { useI18n } from '../i18n';
import './research-intro.css';

export type ResearchIntroSurface = 'landing' | 'discover';

interface ResearchIntroProps {
  surface: ResearchIntroSurface;
  signedIn?: boolean;
  onPrimaryAction: () => void;
  onDismiss: () => void;
}

export const ResearchIntro: React.FC<ResearchIntroProps> = ({
  surface,
  signedIn = false,
  onPrimaryAction,
  onDismiss,
}) => {
  const { t } = useI18n();
  const introSteps = [t('intro.step1'), t('intro.step2'), t('intro.step3')] as const;
  const ctaLabel =
    surface === 'landing'
      ? signedIn
        ? t('intro.openDiscover')
        : t('nav.getStarted')
      : t('intro.explorePapers');

  return (
    <aside
      className={`research-intro is-${surface}`}
      aria-label={t('intro.ariaLabel')}
      data-testid={`research-intro-${surface}`}
    >
      <div className="research-intro-body">
        <div className="research-intro-head">
          <span className="research-intro-badge">{t('intro.badge')}</span>
          <p className="research-intro-summary">
            {t('intro.summary')}
          </p>
        </div>

        <ol className="research-intro-steps" aria-label={t('intro.stepsAria')}>
          {introSteps.map((label, index) => (
            <li key={index} className="research-intro-step">
              <span className="research-intro-step-num" aria-hidden="true">
                {index + 1}
              </span>
              <span>{label}</span>
            </li>
          ))}
        </ol>
      </div>

      <div className="research-intro-actions">
        <button
          type="button"
          className="btn btn-primary btn-sm research-intro-cta"
          onClick={onPrimaryAction}
        >
          <span>{ctaLabel}</span>
          <ArrowRight size={14} strokeWidth={2} aria-hidden="true" />
        </button>

        <button
          type="button"
          className="icon-btn research-intro-dismiss"
          onClick={onDismiss}
          aria-label={t('intro.dismissAria')}
          title={t('intro.dismissTitle')}
        >
          <X size={15} strokeWidth={1.85} aria-hidden="true" />
        </button>
      </div>
    </aside>
  );
};
