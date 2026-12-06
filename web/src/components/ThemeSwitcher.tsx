import React from 'react';
import { Moon, Sun } from 'lucide-react';
import { useI18n } from '../i18n';
import type { ThemeMode } from '../types';

interface ThemeSwitcherProps {
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  compact?: boolean;
}

export const ThemeSwitcher: React.FC<ThemeSwitcherProps> = ({
  theme,
  onSelectTheme,
  compact = false,
}) => {
  const { t } = useI18n();
  const isDark = theme === 'dark';
  const nextTheme: ThemeMode = isDark ? 'light' : 'dark';
  const currentLabel = isDark ? t('theme.dark') : t('theme.light');
  const nextLabel = isDark ? t('theme.light') : t('theme.dark');
  const iconSize = compact ? 14 : 15;

  return (
    <button
      type="button"
      role="switch"
      aria-checked={isDark}
      aria-label={`${currentLabel} — ${nextLabel}`}
      title={`${currentLabel} → ${nextLabel}`}
      className={`theme-switcher ${compact ? 'is-compact' : ''} ${isDark ? 'is-dark' : 'is-light'}`}
      onClick={() => onSelectTheme(nextTheme)}
    >
      <span className="theme-switcher-thumb" aria-hidden="true" />
      <span className={`theme-switcher-slot is-sun ${!isDark ? 'is-active' : ''}`} aria-hidden="true">
        <Sun size={iconSize} strokeWidth={2} className="theme-option-icon" />
      </span>
      <span className={`theme-switcher-slot is-moon ${isDark ? 'is-active' : ''}`} aria-hidden="true">
        <Moon size={iconSize} strokeWidth={2} className="theme-option-icon" />
      </span>
    </button>
  );
};
