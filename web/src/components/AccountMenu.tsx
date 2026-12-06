import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { MotionConfig, motion } from 'motion/react';
import {
  ArrowUpRight,
  ChevronsUpDown,
  CreditCard,
  Gift,
  LogOut,
  Moon,
  Settings,
  Shield,
  Sun,
  User,
} from 'lucide-react';
import { formatRc, type WalletSummary } from '../credits-api';
import { LanguageSelector, useI18n } from '../i18n';
import type { ThemeMode } from '../types';
import './AccountMenu.css';

export interface AccountMenuUser {
  email?: string;
  full_name?: string;
  role?: string;
}

export interface AccountMenuProps {
  user?: AccountMenuUser | null;
  walletSummary?: WalletSummary | null;
  theme?: ThemeMode;
  onSelectTheme?: (theme: ThemeMode) => void;
  onOpenUsage?: () => void;
  onOpenRedeem?: () => void;
  onOpenUpgrade?: () => void;
  onOpenAccount?: () => void;
  onOpenAdmin?: () => void;
  onLogout?: () => void;
  placement?: 'sidebar' | 'header';
}

interface PopoverCoords {
  left: number;
  top?: number;
  bottom?: number;
  maxHeight: number;
}

function planDisplayName(plan?: string | null, expiresAt?: number | null, unlimited?: boolean): string {
  if (unlimited || plan === 'ultimate') return 'Ultimate';
  const active = plan === 'max' || plan === 'pro';
  if (active && (!expiresAt || expiresAt > Date.now() / 1000)) {
    return plan === 'max' ? 'Research Max' : 'Research Pro';
  }
  return 'Free plan';
}

export const AccountMenu: React.FC<AccountMenuProps> = ({
  user,
  walletSummary,
  theme = 'light',
  onSelectTheme,
  onOpenUsage,
  onOpenRedeem,
  onOpenUpgrade,
  onOpenAccount,
  onOpenAdmin,
  onLogout,
  placement = 'sidebar',
}) => {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const [popoverCoords, setPopoverCoords] = useState<PopoverCoords | null>(null);
  const menuId = useId();

  const isAdmin = user?.role === 'admin' || user?.role === 'super_admin';
  const isUnlimited = Boolean(isAdmin || walletSummary?.is_unlimited || walletSummary?.plan?.unlimited);
  const displayName = user?.full_name?.trim() || user?.email?.split('@')[0] || 'Researcher';
  const initial = displayName.slice(0, 1).toUpperCase();
  const planName = planDisplayName(walletSummary?.plan?.plan, walletSummary?.plan?.expires_at, isUnlimited);
  const availableRc = walletSummary?.available_credits;
  const totalGrantedRc = useMemoTotalGranted(walletSummary);
  const creditProgressPct = isUnlimited
    ? 100
    : typeof availableRc === 'number' && totalGrantedRc > 0
      ? Math.min(100, Math.max(0, (availableRc / totalGrantedRc) * 100))
      : typeof availableRc === 'number' && availableRc > 0
        ? 100
        : 0;

  const updatePopoverCoords = useCallback(() => {
    if (!triggerRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    if (placement === 'sidebar') {
      const sidebarRect = rootRef.current?.closest('.pl-toc')?.getBoundingClientRect();
      if (rect.width < 1 || rect.height < 1 || rect.right < 4 || (sidebarRect && sidebarRect.width < 4)) {
        setOpen(false);
        return;
      }
      const popWidth = Math.min(300, window.innerWidth - 24);
      const left = Math.max(12, Math.min(rect.left, window.innerWidth - popWidth - 12));
      const bottom = Math.max(12, window.innerHeight - rect.top + 8);
      const maxHeight = Math.max(140, Math.min(window.innerHeight - 24, rect.top - 16));
      setPopoverCoords({ left, bottom, maxHeight });
      return;
    }

    if (rect.width < 1 || rect.height < 1) return;
    const popWidth = Math.min(300, window.innerWidth - 24);
    const left = Math.max(12, Math.min(rect.right - popWidth, window.innerWidth - popWidth - 12));
    const top = Math.max(12, Math.min(rect.bottom + 8, window.innerHeight - 160));
    const maxHeight = Math.max(160, window.innerHeight - top - 12);
    setPopoverCoords({ left, top, maxHeight });
  }, [placement]);

  useLayoutEffect(() => {
    if (!open) return;
    updatePopoverCoords();
  }, [open, updatePopoverCoords]);

  useEffect(() => {
    if (!open) return;
    const triggerEl = triggerRef.current;
    const sidebarEl = placement === 'sidebar' ? rootRef.current?.closest('.pl-toc') : null;
    const resizeObs =
      triggerEl && typeof ResizeObserver !== 'undefined'
        ? new ResizeObserver(() => updatePopoverCoords())
        : null;
    if (resizeObs && triggerEl) {
      resizeObs.observe(triggerEl);
      if (sidebarEl) resizeObs.observe(sidebarEl);
    }
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      const inRoot = Boolean(rootRef.current?.contains(target));
      const inPopover = Boolean(popoverRef.current?.contains(target));
      const inLangMenu = target instanceof Element && Boolean(target.closest('.pl-lang-menu'));
      if (!inRoot && !inPopover && !inLangMenu) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
      if (
        ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key) &&
        (document.activeElement === triggerEl || document.activeElement?.matches('.pl-acct-item'))
      ) {
        const items = Array.from(popoverRef.current?.querySelectorAll<HTMLButtonElement>('.pl-acct-item') ?? []);
        if (!items.length) return;
        event.preventDefault();
        const index = items.indexOf(document.activeElement as HTMLButtonElement);
        const next =
          event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? items.length - 1
              : event.key === 'ArrowDown'
                ? (index + 1) % items.length
                : (index - 1 + items.length) % items.length;
        items[next]?.focus();
      }
    };
    window.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('resize', updatePopoverCoords);
    window.addEventListener('scroll', updatePopoverCoords, true);
    return () => {
      resizeObs?.disconnect();
      window.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('resize', updatePopoverCoords);
      window.removeEventListener('scroll', updatePopoverCoords, true);
    };
  }, [open, placement, updatePopoverCoords]);

  const runAction = (fn?: () => void) => {
    setOpen(false);
    fn?.();
  };

  const planLabel = planName === 'Free plan' ? t('account.freePlan') : planName;
  const triggerTooltip =
    isUnlimited
      ? `${displayName} · ${planLabel} · ∞ ${t('pricing.creditsUnit')}`
      : typeof availableRc === 'number'
        ? `${displayName} · ${planLabel} · ${formatRc(availableRc, locale)} ${t('pricing.creditsUnit')}`
        : `${displayName} · ${planLabel}`;

  const quota5h = walletSummary?.quotas?.['5h'];

  return (
    <div
      ref={rootRef}
      className={`pl-acct-menu pl-acct-menu--${placement} ${open ? 'is-open' : ''}`}
    >
      <button
        ref={triggerRef}
        type="button"
        className={`pl-acct-trigger ${placement === 'header' ? 'is-icon-only' : ''}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={t('account.menuFor', { name: displayName })}
        title={placement === 'header' ? triggerTooltip : undefined}
        onClick={() => setOpen((prev) => !prev)}
      >
        {placement === 'header' ? (
          <span className="pl-acct-icon-btn" aria-hidden="true">
            <User size={16} strokeWidth={1.8} />
          </span>
        ) : (
          <>
            <span className="pl-acct-avatar" aria-hidden="true">
              {initial}
            </span>
            <span className="pl-acct-trigger-copy">
              <strong>{displayName}</strong>
              <small>{planLabel}</small>
            </span>
            <ChevronsUpDown size={14} className="pl-acct-chevron" aria-hidden="true" />
          </>
        )}
      </button>

      {(() => {
        if (!open) return null;
        const popoverNode = (
          <MotionConfig reducedMotion="user">
            <motion.div
              ref={popoverRef}
              id={menuId}
              className={`pl-acct-popover ${placement === 'sidebar' ? 'is-portaled-sidebar' : 'is-portaled-header'}`}
              initial={{ opacity: 0, y: placement === 'sidebar' ? 8 : -8, scale: 0.965 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
              style={{
                position: 'fixed',
                transformOrigin: placement === 'sidebar' ? 'bottom left' : 'top right',
                ...(popoverCoords
                  ? {
                      left: popoverCoords.left,
                      ...(popoverCoords.top !== undefined ? { top: popoverCoords.top } : {}),
                      ...(popoverCoords.bottom !== undefined ? { bottom: popoverCoords.bottom } : {}),
                      maxHeight: popoverCoords.maxHeight,
                    }
                  : {}),
                overflowY: 'auto',
                zIndex: 260,
              }}
              role="menu"
              aria-label={t('account.options')}
            >
              <div className="pl-acct-pop-head">
                <span className="pl-acct-avatar pl-acct-avatar--lg" aria-hidden="true">
                  {initial}
                </span>
                <div className="pl-acct-pop-identity">
                  <div className="pl-acct-pop-name-row">
                    <strong title={displayName}>{displayName}</strong>
                    <span className={`pl-acct-plan-pill ${planName !== 'Free plan' ? 'is-paid' : ''}`}>
                      {planLabel}
                    </span>
                  </div>
                  {user?.email && (
                    <span className="pl-acct-pop-email" title={user.email}>
                      {user.email}
                    </span>
                  )}
                </div>
              </div>

              <div className="pl-acct-credits-box">
                <div className="pl-acct-credits-row">
                  <span className="pl-acct-credits-label">{t('account.availableCredits')}</span>
                  {isUnlimited ? (
                    <strong className="pl-acct-credits-val">{t('account.unlimited')}</strong>
                  ) : typeof availableRc === 'number' ? (
                    <strong className="pl-acct-credits-val">
                      {formatRc(availableRc, locale)} {t('pricing.creditsUnit')}
                    </strong>
                  ) : (
                    <span className="pl-acct-credits-skeleton" aria-hidden="true" />
                  )}
                </div>
                <div className="pl-acct-credits-track" aria-hidden="true">
                  <div className="pl-acct-credits-fill" style={{ width: `${creditProgressPct}%` }} />
                </div>
                {quota5h && (
                  <p className="pl-acct-credits-sub">
                    {isUnlimited
                      ? t('account.unlimitedSub')
                      : t('account.shortQuota', {
                          remaining: quota5h.remaining.toLocaleString(locale),
                          limit: quota5h.limit.toLocaleString(locale),
                        })}
                  </p>
                )}
              </div>

              <div className="pl-acct-group">
                {onOpenUsage && (
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item"
                    onClick={() => runAction(onOpenUsage)}
                  >
                    <CreditCard size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('account.usage')}</span>
                  </button>
                )}
                {!isUnlimited && onOpenRedeem && (
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item"
                    onClick={() => runAction(onOpenRedeem)}
                  >
                    <Gift size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('account.redeem')}</span>
                  </button>
                )}
                {!isUnlimited && onOpenUpgrade && (
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item pl-acct-item--upgrade"
                    onClick={() => runAction(onOpenUpgrade)}
                  >
                    <ArrowUpRight size={15} strokeWidth={1.85} aria-hidden="true" />
                    <span>{t('account.upgrade')}</span>
                  </button>
                )}
                {onOpenAccount && (
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item"
                    onClick={() => runAction(onOpenAccount)}
                  >
                    <Settings size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('account.settings')}</span>
                  </button>
                )}
              </div>

              <div className="pl-acct-group pl-acct-group--prefs">
                {onSelectTheme && (
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item"
                    onClick={() => onSelectTheme(theme === 'dark' ? 'light' : 'dark')}
                  >
                    {theme === 'dark' ? (
                      <Sun size={15} strokeWidth={1.75} aria-hidden="true" />
                    ) : (
                      <Moon size={15} strokeWidth={1.75} aria-hidden="true" />
                    )}
                    <span>{t('settings.appearance')}</span>
                    <small className="pl-acct-setting-value">
                      {theme === 'dark' ? t('settings.dark') : t('settings.light')}
                    </small>
                  </button>
                )}
                <div className="pl-acct-lang-row">
                  <LanguageSelector />
                </div>
                {isAdmin && onOpenAdmin && (
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item"
                    onClick={() => runAction(onOpenAdmin)}
                  >
                    <Shield size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('account.adminConsole')}</span>
                  </button>
                )}
              </div>

              {onLogout && (
                <div className="pl-acct-group pl-acct-group--footer">
                  <button
                    type="button"
                    role="menuitem"
                    className="pl-acct-item pl-acct-item--signout"
                    onClick={() => runAction(onLogout)}
                  >
                    <LogOut size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('account.signOut')}</span>
                  </button>
                </div>
              )}
            </motion.div>
          </MotionConfig>
        );
        return typeof document !== 'undefined' ? createPortal(popoverNode, document.body) : popoverNode;
      })()}
    </div>
  );
};

function useMemoTotalGranted(wallet?: WalletSummary | null): number {
  if (!wallet?.lots?.length) return 5000;
  const now = Date.now() / 1000;
  const activeGranted = wallet.lots
    .filter((lot) => lot.expires_at === null || lot.expires_at > now)
    .reduce((sum, lot) => sum + (lot.granted_credits || 0), 0);
  return activeGranted > 0 ? activeGranted : 5000;
}
