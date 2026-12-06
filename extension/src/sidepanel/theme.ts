/**
 * Monochrome Black & White Theme System for Semagist Extension.
 *
 * Uses a single editorial sans-serif font (Inter, matching the Semagist Home page)
 * and two soft monochrome presets: White (light) and Black (dark).
 * Persists user theme and base font size across the side panel and arXiv overlay.
 */

export type ThemePreset = 'light' | 'dark';

export function isThemePreset(value: unknown): value is ThemePreset {
  return value === 'light' || value === 'dark';
}

// Retain the appearance of the retired GitHub preset when loading saved settings.
export function normalizeThemePreset(value: unknown): ThemePreset | undefined {
  return value === 'github' ? 'dark' : isThemePreset(value) ? value : undefined;
}

export interface AppearancePreferences {
  theme: ThemePreset;
  accentColor: string;
  textColor: string;
  fontFamily: string;
  fontSize: number; // Base font size in px (12 to 18, default 13.5)
}

export const THEME_STORAGE_KEY = 'semagist_ui_theme';
export const APPEARANCE_STORAGE_KEY = 'semagist_appearance_prefs';

export const SINGLE_FONT_STACK = "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif";

export const DEFAULT_PRESET_LIGHT: AppearancePreferences = {
  theme: 'light',
  accentColor: '',
  textColor: '',
  fontFamily: 'inter',
  fontSize: 13.5,
};

export const DEFAULT_PRESET_DARK: AppearancePreferences = {
  theme: 'dark',
  accentColor: '',
  textColor: '',
  fontFamily: 'inter',
  fontSize: 13.5,
};

export function getDefaultPreset(theme: ThemePreset): AppearancePreferences {
  return theme === 'dark' ? DEFAULT_PRESET_DARK : DEFAULT_PRESET_LIGHT;
}

export interface ColorPresetOption {
  id: string;
  name: string;
  lightValue: string;
  darkValue: string;
}

export const ACCENT_COLOR_OPTIONS: ColorPresetOption[] = [
  { id: 'default', name: 'Monochrome Ink', lightValue: '#111113', darkValue: '#f5f5f7' },
];

export interface FontOption {
  id: string;
  name: string;
  cssValue: string;
  displayCssValue?: string;
  sample: string;
}

export const FONT_OPTIONS: FontOption[] = [
  {
    id: 'inter',
    name: 'Inter',
    cssValue: SINGLE_FONT_STACK,
    displayCssValue: SINGLE_FONT_STACK,
    sample: 'Unified Semagist Home typography',
  },
];

/**
 * Apply monochrome appearance preferences directly to documentElement CSS custom properties.
 */
export function applyAppearanceToDOM(prefs: AppearancePreferences): void {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  const theme = normalizeThemePreset(prefs.theme) ?? 'light';

  root.setAttribute('data-theme', theme);

  // Enforce the single monochrome Black & White palette and single Inter font stack
  root.style.removeProperty('--color-primary');
  root.style.removeProperty('--color-on-primary');
  root.style.removeProperty('--color-primary-hover');
  root.style.removeProperty('--color-primary-text');
  root.style.removeProperty('--color-primary-link-hover');
  root.style.removeProperty('--color-primary-subtle');
  root.style.removeProperty('--color-primary-border');
  root.style.removeProperty('--color-primary-focus');
  root.style.removeProperty('--color-text-main');
  root.style.removeProperty('--font-sans');
  root.style.removeProperty('--font-display');

  if (prefs.fontSize && prefs.fontSize >= 11 && prefs.fontSize <= 20) {
    root.style.setProperty('--font-size-base', `${prefs.fontSize}px`);
    root.style.fontSize = `${prefs.fontSize}px`;
  } else {
    root.style.removeProperty('--font-size-base');
    root.style.removeProperty('font-size');
  }
}

/**
 * Load preferences from storage or initialize with defaults.
 */
export async function loadAppearancePreferences(): Promise<AppearancePreferences> {
  const defaultTheme: ThemePreset =
    typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
      ? 'dark'
      : 'light';

  let savedTheme: ThemePreset = defaultTheme;
  let savedPrefs: Partial<AppearancePreferences> = {};

  if (typeof chrome !== 'undefined' && chrome.storage?.local) {
    try {
      const data = await chrome.storage.local.get([THEME_STORAGE_KEY, APPEARANCE_STORAGE_KEY]);
      savedTheme = normalizeThemePreset(data[THEME_STORAGE_KEY]) ?? savedTheme;
      if (data[APPEARANCE_STORAGE_KEY]) {
        savedPrefs = data[APPEARANCE_STORAGE_KEY];
      }
    } catch {
      // Fallback
    }
  } else if (typeof localStorage !== 'undefined') {
    try {
      const storedTheme = localStorage.getItem(THEME_STORAGE_KEY);
      savedTheme = normalizeThemePreset(storedTheme) ?? savedTheme;
      const storedPrefs = localStorage.getItem(APPEARANCE_STORAGE_KEY);
      if (storedPrefs) savedPrefs = JSON.parse(storedPrefs);
    } catch {
      // Fallback
    }
  }

  const resolvedTheme = normalizeThemePreset(savedPrefs.theme) ?? savedTheme;
  const baseDefault = getDefaultPreset(resolvedTheme);
  return {
    ...baseDefault,
    fontSize: typeof savedPrefs.fontSize === 'number' ? savedPrefs.fontSize : baseDefault.fontSize,
    theme: resolvedTheme,
    accentColor: '',
    textColor: '',
    fontFamily: 'inter',
  };
}

/**
 * Persist appearance preferences to storage and apply to DOM.
 */
export async function saveAppearancePreferences(prefs: AppearancePreferences): Promise<void> {
  const normalized: AppearancePreferences = {
    theme: normalizeThemePreset(prefs.theme) ?? 'light',
    accentColor: '',
    textColor: '',
    fontFamily: 'inter',
    fontSize: typeof prefs.fontSize === 'number' ? prefs.fontSize : 13.5,
  };
  applyAppearanceToDOM(normalized);

  if (typeof chrome !== 'undefined' && chrome.storage?.local) {
    try {
      await chrome.storage.local.set({
        [THEME_STORAGE_KEY]: normalized.theme,
        [APPEARANCE_STORAGE_KEY]: normalized,
      });
    } catch {
      // Fallback
    }
  }

  if (typeof localStorage !== 'undefined') {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, normalized.theme);
      localStorage.setItem(APPEARANCE_STORAGE_KEY, JSON.stringify(normalized));
    } catch {
      // Fallback
    }
  }
}
