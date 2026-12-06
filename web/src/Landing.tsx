import React, { lazy, Suspense, useEffect, useId, useState } from 'react';
import {
  ArrowRight,
  BookOpenCheck,
  ChevronDown,
  Compass,
  FileText,
  Highlighter,
  ShieldCheck,
} from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useAuth } from './auth';
import { AccountMenu } from './components/AccountMenu';
import { BrandLogo } from './components/BrandMark';
import {
  HeroSpotlight,
  MagneticButton,
  RotatingHeadline,
  ScrollStaggerGrid,
  ScrollTextReveal,
  SmoothScrollProvider,
  type HeadlinePhrase,
} from './components/PremiumMotion';
import { formatLocalizedPriceFromVnd } from './components/PricingPlans';
import {
  fetchPublicPlans,
  fetchWalletSummary,
  type PublicPlansResponse,
  type WalletSummary,
} from './credits-api';
import { ThemeSwitcher } from './components/ThemeSwitcher';
import { LanguageSelector, useI18n } from './i18n';
import type { ThemeMode } from './types';
import './landing.css';

const UsageDashboard = lazy(() =>
  import('./UsageDashboard').then((module) => ({ default: module.UsageDashboard })),
);


interface LandingProps {
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  pendingPaperId?: string | null;
  pendingQuery?: string | null;
  onOpenWorkspace: () => void;
  onOpenConversation?: (conversationId: string) => void;
  onOpenAdmin?: () => void;
}

export const Landing: React.FC<LandingProps> = ({
  theme,
  onSelectTheme,
  pendingPaperId,
  pendingQuery,
  onOpenWorkspace,
  onOpenConversation,
  onOpenAdmin,
}) => {
  const { locale, t } = useI18n();
  const { user, token, openAuth, openAccount, logout, authModalOpen, accountModalOpen } = useAuth();
  const signedIn = Boolean(user && token);
  const startWorkspace = () => { if (signedIn) onOpenWorkspace(); else openAuth('register'); };
  const signIn = () => { if (signedIn) openAccount(); else openAuth('login'); };
  const [openFaqIndex, setOpenFaqIndex] = useState<number | null>(0);
  const [usageOpen, setUsageOpen] = useState(false);
  const [usageInitialAction, setUsageInitialAction] = useState<'overview' | 'redeem' | 'plans'>('overview');
  const [walletSummary, setWalletSummary] = useState<WalletSummary | null>(null);
  const faqIdPrefix = useId();
  const [plansMeta, setPlansMeta] = useState<PublicPlansResponse | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void fetchPublicPlans(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setPlansMeta(res);
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!signedIn) {
      setWalletSummary(null);
      setUsageOpen(false);
      return;
    }
    const controller = new AbortController();
    void fetchWalletSummary(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setWalletSummary(res);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [signedIn]);
  const liveRate = plansMeta?.usd_to_vnd_rate ?? 25_400;
  const liveProVnd = plansMeta?.plans.find((p) => p.id === 'pro')?.price_vnd ?? 50_000;
  const liveMaxVnd = plansMeta?.plans.find((p) => p.id === 'max')?.price_vnd ?? 100_000;

  const headlinePhrases: readonly HeadlinePhrase[] = [
    { emphasis: t('landing.phrase1.emphasis'), context: t('landing.phrase1.context') },
    { emphasis: t('landing.phrase2.emphasis'), context: t('landing.phrase2.context') },
    { emphasis: t('landing.phrase3.emphasis'), context: t('landing.phrase3.context') },
    { emphasis: t('landing.phrase4.emphasis'), context: t('landing.phrase4.context') },
    { emphasis: t('landing.phrase5.emphasis'), context: t('landing.phrase5.context') },
    { emphasis: t('landing.phrase6.emphasis'), context: t('landing.phrase6.context') },
  ];

  const workflowSteps = [
    { step: '01', icon: Compass, title: t('landing.wf1.title'), body: t('landing.wf1.body') },
    { step: '02', icon: BookOpenCheck, title: t('landing.wf2.title'), body: t('landing.wf2.body') },
    { step: '03', icon: ShieldCheck, title: t('landing.wf3.title'), body: t('landing.wf3.body') },
    { step: '04', icon: Highlighter, title: t('landing.wf4.title'), body: t('landing.wf4.body') },
  ];

  const faqItems = [
    { q: t('faq.1.q'), a: t('faq.1.a') },
    { q: t('faq.2.q'), a: t('faq.2.a') },
    { q: t('faq.3.q'), a: t('faq.3.a') },
    {
      q: t('faq.4.q'),
      a: t('faq.4.a', {
        proPrice: formatLocalizedPriceFromVnd(liveProVnd, locale, liveRate),
        maxPrice: formatLocalizedPriceFromVnd(liveMaxVnd, locale, liveRate),
      }),
    },
    { q: t('faq.5.q'), a: t('faq.5.a') },
    { q: t('faq.6.q'), a: t('faq.6.a') },
  ];

  return (
    <SmoothScrollProvider paused={authModalOpen || accountModalOpen || usageOpen}>
      <div className="landing-shell">
        <a className="skip-link" href="#landing-main">
          {t('nav.skipToContent')}
        </a>

        <header className="landing-header" role="banner">
          <div className="landing-header-inner">
            <a href={window.location.href} onClick={(event) => { event.preventDefault(); window.location.reload(); }} className="brand-button landing-brand" aria-label="Semagist home">
              <span className="brand-mark-wrap">
                <BrandLogo size={20} />
              </span>
              <span className="brand-copy">
                <span className="brand-name">Semagist</span>
              </span>
            </a>

            <nav className="landing-nav" aria-label="Public sections">
              <a href="#product" className="landing-nav-link">
                {t('nav.product')}
              </a>
              <a href="#workflow" className="landing-nav-link">
                {t('nav.workflow')}
              </a>
              <a href="#extension" className="landing-nav-link">
                {t('nav.extension')}
              </a>
              <a href="#faq" className="landing-nav-link">
                {t('nav.faq')}
              </a>
            </nav>

            <div className="landing-header-actions">
              {signedIn && user ? (
                <AccountMenu
                  placement="header"
                  user={user}
                  walletSummary={walletSummary}
                  theme={theme}
                  onSelectTheme={onSelectTheme}
                  onOpenUsage={() => {
                    setUsageInitialAction('overview');
                    setUsageOpen(true);
                  }}
                  onOpenRedeem={() => {
                    setUsageInitialAction('redeem');
                    setUsageOpen(true);
                  }}
                  onOpenUpgrade={() => {
                    setUsageInitialAction('plans');
                    setUsageOpen(true);
                  }}
                  onOpenAccount={openAccount}
                  onOpenAdmin={onOpenAdmin}
                  onLogout={logout}
                />
              ) : (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm landing-signin-btn"
                  onClick={signIn}
                >
                  {t('nav.signIn')}
                </button>
              )}

              <LanguageSelector compact />
              <ThemeSwitcher theme={theme} onSelectTheme={onSelectTheme} compact />

              <MagneticButton
                type="button"
                className="btn btn-primary btn-sm landing-cta-btn"
                onClick={startWorkspace}
              >
                <span>{signedIn ? t('nav.openWorkspace') : t('nav.getStarted')}</span>
                <ArrowRight size={14} strokeWidth={2} aria-hidden="true" />
              </MagneticButton>
            </div>
          </div>
        </header>

        <main id="landing-main" className="landing-main">
          {/* Hero + macOS-Framed Main Product Demo Window */}
          <HeroSpotlight id="top" className="landing-hero" aria-labelledby="landing-hero-heading">
            <div className="landing-container landing-hero-stack">
              <div className="landing-hero-copy">
                <div className="landing-kicker-row">
                  <p className="landing-kicker">{t('landing.kicker')}</p>
                </div>

                {(pendingPaperId || pendingQuery) && (
                  <div className="landing-deeplink-note" role="status">
                    <FileText size={14} strokeWidth={1.8} aria-hidden="true" />
                    <span>
                      {pendingPaperId
                        ? `arXiv:${pendingPaperId} →`
                        : `“${pendingQuery}” →`}
                    </span>
                  </div>
                )}

                <h1 id="landing-hero-heading" className="landing-hero-title"
                  aria-label={`${t('landing.heroPrefix')} ${t('landing.phrase1.emphasis')}`}>
                  <span className="landing-hero-prefix" aria-hidden="true">
                    <ScrollTextReveal as="span" mode="words" immediate>{t('landing.heroPrefix')}</ScrollTextReveal>
                  </span>
                  <RotatingHeadline phrases={headlinePhrases} intervalMs={4800}
                    paused={authModalOpen || accountModalOpen || usageOpen} />
                </h1>

                <ScrollTextReveal as="p" mode="words" immediate delay={0.3} className="landing-hero-lead">
                  {t('landing.heroLead')}
                </ScrollTextReveal>

                <div className="landing-hero-actions">
                  <MagneticButton
                    type="button"
                    className="btn btn-primary landing-primary-cta"
                    onClick={startWorkspace}
                  >
                    <span>{signedIn ? t('nav.openWorkspace') : t('nav.createWorkspace')}</span>
                    <ArrowRight size={15} strokeWidth={2} aria-hidden="true" />
                  </MagneticButton>
                </div>
              </div>

            </div>
          </HeroSpotlight>
          {/* Research workflow */}
          <section
            id="workflow"
            className="landing-section landing-border-section"
            aria-labelledby="workflow-heading"
          >
            <div className="landing-container">
              <div className="landing-section-head">
                <ScrollTextReveal as="h2" id="workflow-heading" className="landing-section-title">
                  {t('landing.workflowTitle')}<span className="kw-blue">{t('landing.workflowTitleAccent')}</span>
                </ScrollTextReveal>
              </div>

              <ScrollStaggerGrid className="landing-workflow-row" itemSelector=".landing-workflow-item">
                {workflowSteps.map((item) => {
                  const Icon = item.icon;
                  return (
                    <div key={item.step} className="landing-workflow-item">
                      <div className="landing-wf-top">
                        <span className="landing-wf-step">{item.step}</span>
                        <Icon size={16} strokeWidth={1.85} className="landing-wf-icon" aria-hidden="true" />
                      </div>
                      <h3 className="landing-wf-title">{item.title}</h3>
                      <p className="landing-wf-body">{item.body}</p>
                    </div>
                  );
                })}
              </ScrollStaggerGrid>
            </div>
          </section>

          {/* Clean Chrome Companion Split */}
          <section id="extension" className="landing-section" aria-labelledby="extension-heading">
            <div className="landing-container landing-extension-split">
              <div className="landing-extension-copy">
                <span className="landing-section-kicker">{t('landing.extKicker')}</span>
                <ScrollTextReveal as="h2" id="extension-heading" className="landing-section-title">
                  {t('landing.extTitle')}<span className="kw-blue">{t('landing.extTitleAccent')}</span>
                </ScrollTextReveal>
                <ScrollTextReveal as="p" mode="words" className="landing-section-lead">
                  {t('landing.extLead')}
                </ScrollTextReveal>
                <div className="landing-extension-actions">
                  <MagneticButton
                    type="button"
                    className="btn btn-secondary"
                    onClick={startWorkspace}
                  >
                    <span>{signedIn ? t('nav.openWorkspace') : t('nav.startFreeWorkspace')}</span>
                    <ArrowRight size={15} strokeWidth={2} aria-hidden="true" />
                  </MagneticButton>
                </div>
                <p className="landing-ext-store-note">{t('landing.extStoreNote')}</p>
              </div>

              <div className="macos-window landing-ext-window">
                <div className="macos-titlebar">
                  <div className="macos-traffic-lights" aria-hidden="true">
                    <span className="macos-dot is-close" />
                    <span className="macos-dot is-minimize" />
                    <span className="macos-dot is-zoom" />
                  </div>
                  <div className="macos-titlebar-label">arxiv.org/html/1706.03762v7</div>
                  <div className="macos-titlebar-meta" aria-hidden="true">Chrome</div>
                </div>
                <div className="landing-ext-img" role="img" aria-label="Semagist browser extension">Semagist browser extension</div>
              </div>
            </div>
          </section>

          {/* Clean Hairline FAQ */}
          <section
            id="faq"
            className="landing-section landing-border-section"
            aria-labelledby="faq-heading"
          >
            <div className="landing-container landing-faq-layout">
              <div>
                <span className="landing-section-kicker">{t('landing.faqKicker')}</span>
                <ScrollTextReveal as="h2" id="faq-heading" className="landing-section-title">
                  {t('landing.faqTitle')}<span className="kw-blue">{t('landing.faqTitleAccent')}</span>
                </ScrollTextReveal>
              </div>

              <div className="landing-faq-list">
                {faqItems.map((item, index) => {
                  const isOpen = openFaqIndex === index;
                  const buttonId = `${faqIdPrefix}-btn-${index}`;
                  const panelId = `${faqIdPrefix}-panel-${index}`;
                  return (
                    <div
                      key={item.q}
                      className={`landing-faq-item ${isOpen ? 'is-open' : ''}`}
                    >
                      <h3 className="landing-faq-q-wrap">
                        <button
                          id={buttonId}
                          type="button"
                          className="landing-faq-trigger"
                          aria-expanded={isOpen}
                          aria-controls={panelId}
                          onClick={() =>
                            setOpenFaqIndex((prev) => (prev === index ? null : index))
                          }
                        >
                          <span>{item.q}</span>
                          <ChevronDown
                            size={16}
                            strokeWidth={1.85}
                            className="landing-faq-chevron"
                            aria-hidden="true"
                          />
                        </button>
                      </h3>
                      <AnimatePresence initial={false}>
                        {isOpen && (
                          <motion.div
                            id={panelId}
                            role="region"
                            aria-labelledby={buttonId}
                            initial={{ height: 0, opacity: 0 }}
                            animate={{ height: 'auto', opacity: 1 }}
                            exit={{ height: 0, opacity: 0 }}
                            transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
                            className="landing-faq-answer-motion"
                          >
                            <div className="landing-faq-answer">
                              <p>{item.a}</p>
                            </div>
                          </motion.div>
                        )}
                      </AnimatePresence>
                    </div>
                  );
                })}
              </div>
            </div>
          </section>

          {/* Open Architectural Closing Band */}
          <section
            id="contact"
            className="landing-section landing-closing-open"
            aria-labelledby="contact-heading"
          >
            <div className="landing-container landing-closing-inner">
              <ScrollTextReveal as="h2" id="contact-heading" className="landing-closing-title">
                {t('landing.closingTitle')}<span className="kw-blue">{t('landing.closingTitleAccent')}</span>
              </ScrollTextReveal>
              <p className="landing-closing-sub">
                {t('landing.closingSub')}
              </p>
              <div className="landing-closing-actions">
                <MagneticButton
                  type="button"
                  className="btn btn-primary landing-primary-cta"
                  onClick={startWorkspace}
                >
                  <span>{signedIn ? t('nav.openWorkspace') : t('nav.createWorkspace')}</span>
                  <ArrowRight size={15} strokeWidth={2} aria-hidden="true" />
                </MagneticButton>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={signedIn ? openAccount : signIn}
                >
                  {signedIn ? t('nav.account') : t('nav.signIn')}
                </button>
              </div>
            </div>
          </section>
        </main>

        <footer className="site-footer landing-footer">
          <div className="footer-inner">
            <div className="footer-brand-meta">
              <span className="footer-brand-title">{t('landing.footerTag')}</span>
              <span>{t('landing.footerMeta')}</span>
            </div>

          </div>
        </footer>
      </div>
      {signedIn && usageOpen && (
        <Suspense fallback={null}>
          <UsageDashboard
            userEmail={user?.email}
            initialAction={usageInitialAction}
            onOpenConversation={(chatId) => {
              setUsageOpen(false);
              setUsageInitialAction('overview');
              onOpenConversation?.(chatId);
            }}
            onClose={() => {
              setUsageOpen(false);
              setUsageInitialAction('overview');
            }}
            onBalanceChanged={(nextWallet) => {
              setWalletSummary(nextWallet);
            }}
          />
        </Suspense>
      )}
    </SmoothScrollProvider>
  );
};
