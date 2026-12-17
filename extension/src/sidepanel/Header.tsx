import React, { useEffect, useId, useRef, useState } from 'react';
import { AccountProfile, CreditSummary, PaperStatusResponse } from '../api/types';
import { PageContext, PageType } from '../messages';
import {
  IconChevronRight,
  IconExternalLink,
  IconHistory,
  IconLogo,
  IconLogOut,
  IconMoon,
  IconPen,
  IconPlus,
  IconRefresh,
  IconSettings,
  IconSliders,
  IconSun,
  IconWallet,
} from './Icons';
import {
  computeCreditProgressPct,
  formatCreditsCount,
  getBackendOrigin,
  isUnlimitedAccount,
  resolvePlanLabel,
} from './credits';
import { ThemePreset } from './theme';

interface HeaderProps {
  context: PageContext | null;
  paperStatus: PaperStatusResponse | null;
  theme: ThemePreset;
  onToggleTheme: () => void;
  onNewConversation: () => void;
  isBusy: boolean;
  isAnalyzing?: boolean;
  activeStep?: string | null;
  displayName?: string;
  account?: AccountProfile | null;
  credits?: CreditSummary | null;
  onRefreshCredits?: () => void;
  onSignOut?: () => void;
  onHistory?: () => void;
  onNotes?: () => void;
  onSettings?: () => void;
  view?: 'chat' | 'notes' | 'history' | 'settings';
}

export const Header: React.FC<HeaderProps> = ({
  context,
  paperStatus,
  theme,
  onToggleTheme,
  onNewConversation,
  isBusy,
  isAnalyzing,
  activeStep,
  displayName,
  account,
  credits,
  onRefreshCredits,
  onSignOut,
  onHistory,
  onNotes,
  onSettings,
  view,
}) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const resolvedName =
    displayName ||
    account?.identities?.[0]?.display_name ||
    account?.name ||
    account?.verified_email?.split('@')[0] ||
    'Researcher';
  const initials = resolvedName
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => part[0])
    .slice(0, 2)
    .join('')
    .toUpperCase();

  const paperTitle = paperStatus?.title || (context?.arxivId ? `arXiv:${context.arxivId}` : '');
  const isLexicalReady = Boolean(paperStatus?.lexical_ready);
  const isSemanticReady = Boolean(paperStatus?.semantic_ready);

  const unlimited = isUnlimitedAccount(account, credits);
  const planLabel = resolvePlanLabel(credits, unlimited);
  const availableRc = credits?.available_credits;
  const heldRc = credits?.held_credits ?? 0;
  const progressPct = computeCreditProgressPct(credits, unlimited);
  const quota5h = credits?.quotas?.['5h'];
  const quota7d = credits?.quotas?.['7d'];
  const hasCreditSummary = Boolean(credits || account);

  const nextThemeLabel =
    theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme';

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        setMenuOpen(false);
      }
    };
    window.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [menuOpen]);

  const openFullWorkspace = () => {
    setMenuOpen(false);
    void chrome.runtime
      .sendMessage({ type: 'OPEN_WORKSPACE' })
      .catch((error) => console.error('Could not open workspace:', error));
  };

  return (
    <header className="panel-header" role="banner">
      <div className="header-main-row">
        <div className="header-brand">
          <span className="header-logo-wrap" aria-hidden="true">
            <IconLogo size={20} className="brand-logo" />
          </span>
          <div className="brand-text">
            <div className="brand-title-line">
              <h1 className="panel-title">Semagist</h1>
              {context?.arxivId ? (
                <span
                  className="badge badge-meta"
                  title={`arXiv ${context.arxivId} ${context.version || ''}`}
                >
                  {context.arxivId}
                  {context.version ? ` (${context.version})` : ''}
                </span>
              ) : null}
            </div>
            {paperTitle ? (
              <p className="paper-title-compact" title={paperTitle}>
                {paperTitle}
              </p>
            ) : null}
          </div>
        </div>

        <div className="header-controls">
          <button
            type="button"
            className="icon-control-btn"
            onClick={onNewConversation}
            disabled={isBusy}
            title="Start a new conversation"
            aria-label="Start new conversation"
          >
            <IconPlus size={15} />
          </button>

          {onNotes && (
            <button
              type="button"
              className={`icon-control-btn ${view === 'notes' ? 'selected' : ''}`}
              disabled={isBusy}
              onClick={onNotes}
              aria-label="Paper notes and notebooks"
              title="Paper notes & notebooks"
            >
              <IconPen size={14} />
            </button>
          )}

          {onHistory && (
            <button
              type="button"
              className={`icon-control-btn ${view === 'history' ? 'selected' : ''}`}
              disabled={isBusy}
              onClick={onHistory}
              aria-label="Chat history"
              title="Chat history"
            >
              <IconHistory size={15} />
            </button>
          )}

          <button
            type="button"
            className="icon-control-btn"
            onClick={openFullWorkspace}
            title="Explore papers in the full workspace"
            aria-label="Explore papers in the full workspace"
          >
            <IconExternalLink size={14} />
          </button>

          <button
            type="button"
            className="icon-control-btn"
            onClick={onToggleTheme}
            title={nextThemeLabel}
            aria-label={nextThemeLabel}
          >
            {theme === 'light' ? <IconMoon size={15} /> : <IconSun size={15} />}
          </button>

          {(onSettings || hasCreditSummary) && (
            <div className="header-account-wrap" ref={menuRef}>
              <button
                type="button"
                className={`account-pill-btn ${view === 'settings' || menuOpen ? 'selected' : ''}`}
                disabled={isBusy}
                aria-haspopup={hasCreditSummary ? 'menu' : undefined}
                aria-expanded={hasCreditSummary ? menuOpen : undefined}
                aria-controls={hasCreditSummary ? menuId : undefined}
                onClick={() => {
                  if (hasCreditSummary) {
                    if (!menuOpen) onRefreshCredits?.();
                    setMenuOpen((prev) => !prev);
                  } else {
                    onSettings?.();
                  }
                }}
                aria-label="Account, credits, and settings"
                title={
                  displayName
                    ? `${displayName} · Credits & account`
                    : 'Credits & account'
                }
              >
                <span className="account-pill-avatar" aria-hidden="true">
                  {initials || <IconSettings size={13} />}
                </span>
                {credits ? (
                  <span className="account-pill-rc">
                    {unlimited
                      ? '∞ RC'
                      : `${formatCreditsCount(availableRc ?? 0)} RC`}
                  </span>
                ) : null}
              </button>

              {menuOpen && hasCreditSummary && (
                <div
                  id={menuId}
                  className="account-popover"
                  role="menu"
                  aria-label="Account and credits"
                >
                  <div className="account-pop-head">
                    <span className="account-pop-avatar" aria-hidden="true">
                      {initials || 'P'}
                    </span>
                    <div className="account-pop-identity">
                      <strong>{resolvedName}</strong>
                      <span>
                        {account?.verified_email
                          ? `${account.verified_email} · ${planLabel}`
                          : planLabel}
                      </span>
                    </div>
                  </div>

                  <div className="account-pop-credits">
                    <div className="account-pop-credits-row">
                      <span className="account-pop-credits-label">
                        Available credits
                      </span>
                      <div className="account-pop-credits-val-wrap">
                        <strong className="account-pop-credits-val">
                          {unlimited
                            ? 'Ultimate (∞ RC)'
                            : typeof availableRc === 'number'
                              ? `${formatCreditsCount(availableRc)} RC`
                              : '—'}
                        </strong>
                        {onRefreshCredits && (
                          <button
                            type="button"
                            className="account-pop-refresh"
                            onClick={onRefreshCredits}
                            aria-label="Refresh credit balance"
                            title="Refresh credit balance"
                          >
                            <IconRefresh size={11} />
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="account-pop-track" aria-hidden="true">
                      <div
                        className="account-pop-fill"
                        style={{ width: `${progressPct}%` }}
                      />
                    </div>

                    <div className="account-pop-meta">
                      {heldRc > 0 && !unlimited ? (
                        <span>{formatCreditsCount(heldRc)} RC held</span>
                      ) : null}
                      {quota5h ? (
                        <span>
                          {unlimited
                            ? '5h & 7d quotas: Unlimited'
                            : `5h: ${(quota5h.remaining ?? 0).toLocaleString()} / ${(quota5h.limit ?? 0).toLocaleString()} tokens`}
                        </span>
                      ) : null}
                      {quota7d && !unlimited ? (
                        <span>
                          7d: {(quota7d.remaining ?? 0).toLocaleString()} /{' '}
                          {(quota7d.limit ?? 0).toLocaleString()} tokens
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <div className="account-pop-group">
                    <a
                      href={`${getBackendOrigin()}/workspace?usage=1`}
                      target="_blank"
                      rel="noreferrer"
                      role="menuitem"
                      className="account-pop-item"
                      onClick={() => setMenuOpen(false)}
                    >
                      <IconWallet size={14} />
                      <span>Usage &amp; top-ups</span>
                      <IconChevronRight size={13} className="account-pop-arrow" />
                    </a>

                    <button
                      type="button"
                      role="menuitem"
                      className="account-pop-item"
                      onClick={openFullWorkspace}
                    >
                      <IconExternalLink size={14} />
                      <span>Full web workspace</span>
                      <IconChevronRight size={13} className="account-pop-arrow" />
                    </button>

                    {onSettings && (
                      <button
                        type="button"
                        role="menuitem"
                        className="account-pop-item"
                        onClick={() => {
                          setMenuOpen(false);
                          onSettings();
                        }}
                      >
                        <IconSliders size={14} />
                        <span>Account &amp; memory</span>
                        <IconChevronRight size={13} className="account-pop-arrow" />
                      </button>
                    )}

                    <button
                      type="button"
                      role="menuitem"
                      className="account-pop-item"
                      onClick={onToggleTheme}
                    >
                      {theme === 'light' ? (
                        <IconMoon size={14} />
                      ) : (
                        <IconSun size={14} />
                      )}
                      <span>
                        {theme === 'light'
                          ? 'Theme: White'
                          : 'Theme: Black'}
                      </span>
                      <IconChevronRight size={13} className="account-pop-arrow" />
                    </button>
                  </div>

                  {onSignOut && (
                    <div className="account-pop-group account-pop-group--footer">
                      <button
                        type="button"
                        role="menuitem"
                        className="account-pop-item"
                        onClick={() => {
                          setMenuOpen(false);
                          onSignOut();
                        }}
                      >
                        <IconLogOut size={14} />
                        <span>Sign out</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Live Agent Presence & Indexing Status */}
      {paperStatus?.paper_id || context?.pageType === PageType.HTML ? (
        <div className={`header-sub-row ${isBusy ? 'is-agent-working' : ''}`}>
          <div className="status-indicator-pill" role="status">
            <span
              className={`status-dot ${
                isBusy
                  ? 'status-working'
                  : isLexicalReady
                    ? 'status-ready'
                    : 'status-indexing'
              }`}
              aria-hidden="true"
            />
            <span className="status-text">
              {isBusy
                ? activeStep || 'Researching paper…'
                : isLexicalReady
                  ? isSemanticReady
                    ? 'Agent ready · Dense Ready'
                    : 'Agent ready · Lexical Ready'
                  : isAnalyzing
                    ? 'Indexing paper…'
                    : 'Preparing paper…'}
            </span>
          </div>
          {credits && (
            <span className="header-plan-hint" aria-label={`Current plan ${planLabel}`}>
              {planLabel}
            </span>
          )}
        </div>
      ) : null}
    </header>
  );
};
