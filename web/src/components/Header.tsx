import React from 'react';
import { Bookmark, Compass, History, Home, NotebookPen, SlidersHorizontal } from 'lucide-react';
import type { AuthUser } from '../account-api';
import type { WalletSummary } from '../credits-api';
import type { NavTab, ThemeMode } from '../types';
import { AccountMenu } from './AccountMenu';
import { BrandLogo } from './BrandMark';
import { ThemeSwitcher } from './ThemeSwitcher';
import { LanguageSelector, useI18n } from '../i18n';

interface HeaderProps {
  tab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  savedCount: number;
  notesCount?: number;
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  activeFilterCount: number;
  mobileFiltersOpen: boolean;
  onToggleMobileFilters: () => void;
  filterButtonRef: React.RefObject<HTMLButtonElement>;
  onBrandClick: () => void;
  user?: AuthUser | null;
  walletSummary?: WalletSummary | null;
  onOpenUsage?: () => void;
  onOpenRedeem?: () => void;
  onOpenUpgrade?: () => void;
  onOpenAccount?: () => void;
  onOpenAdmin?: () => void;
  onLogout?: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  tab,
  onSelectTab,
  savedCount,
  notesCount = 0,
  theme,
  onSelectTheme,
  activeFilterCount,
  mobileFiltersOpen,
  onToggleMobileFilters,
  filterButtonRef,
  onBrandClick,
  user,
  walletSummary,
  onOpenUsage,
  onOpenRedeem,
  onOpenUpgrade,
  onOpenAccount,
  onOpenAdmin,
  onLogout,
}) => {
  const { t } = useI18n();

  return (
    <header className="site-header" role="banner">
      <div className="header-inner">
        <button
          type="button"
          className="brand-button"
          onClick={onBrandClick}
          aria-label={t('nav.home')}
        >
          <span className="brand-mark-wrap">
            <BrandLogo size={20} />
          </span>
          <span className="brand-copy">
            <span className="brand-name">Semagist</span>
            <span className="brand-edition">arXiv HTML</span>
          </span>
        </button>

        <nav className="header-nav" aria-label={t('nav.primaryAria')}>
          <button type="button" className="nav-tab product-home-nav" onClick={onBrandClick}>
            <Home size={16} strokeWidth={1.65} aria-hidden="true" /><span>{t('nav.home')}</span>
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'discover' ? 'is-active' : ''}`}
            onClick={() => onSelectTab('discover')}
            aria-current={tab === 'discover' ? 'page' : undefined}
          >
            <Compass size={16} strokeWidth={1.65} aria-hidden="true" />
            <span>{t('nav.discover')}</span>
          </button>
          <button type="button" className={`nav-tab ${tab === 'history' ? 'is-active' : ''}`}
            onClick={() => onSelectTab('history')} aria-current={tab === 'history' ? 'page' : undefined}>
            <History size={16} strokeWidth={1.65} aria-hidden="true" /><span>{t('nav.conversations')}</span>
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'library' ? 'is-active' : ''}`}
            onClick={() => onSelectTab('library')}
            aria-current={tab === 'library' ? 'page' : undefined}
          >
            <Bookmark size={16} strokeWidth={1.65} aria-hidden="true" />
            <span>{t('nav.library')}</span>
            {savedCount > 0 && (
              <span className="nav-count" aria-label={t('nav.savedCount', { count: savedCount })}>
                {savedCount}
              </span>
            )}
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === 'notes' ? 'is-active' : ''}`}
            onClick={() => onSelectTab('notes')}
            aria-current={tab === 'notes' ? 'page' : undefined}
          >
            <NotebookPen size={16} strokeWidth={1.65} aria-hidden="true" />
            <span>{t('nav.notes')}</span>
            {notesCount > 0 && (
              <span className="nav-count" aria-label={t('nav.notedCount', { count: notesCount })}>
                {notesCount}
              </span>
            )}
          </button>
        </nav>

        <div className="header-actions">
          {tab === 'discover' && (
            <button
              ref={filterButtonRef}
              type="button"
              className="btn btn-secondary mobile-filter-btn"
              onClick={onToggleMobileFilters}
              aria-expanded={mobileFiltersOpen}
              aria-controls="catalog-filter-drawer"
            >
              <SlidersHorizontal size={15} strokeWidth={1.65} aria-hidden="true" />
              <span>{t('nav.filters')}</span>
              {activeFilterCount > 0 && (
                <span className="filter-badge">{activeFilterCount}</span>
              )}
            </button>
          )}

          {user && (
            <AccountMenu
              placement="header"
              user={user}
              walletSummary={walletSummary}
              theme={theme}
              onSelectTheme={onSelectTheme}
              onOpenUsage={onOpenUsage}
              onOpenRedeem={onOpenRedeem}
              onOpenUpgrade={onOpenUpgrade}
              onOpenAccount={onOpenAccount}
              onOpenAdmin={onOpenAdmin}
              onLogout={onLogout}
            />
          )}

          <LanguageSelector compact />
          <ThemeSwitcher theme={theme} onSelectTheme={onSelectTheme} compact />
        </div>
      </div>
    </header>
  );
};
