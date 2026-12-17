import type {
  CatalogQueryState,
  DatePreset,
  NavTab,
  Paper,
  SavedPaper,
  SortOption,
  ThemeMode,
  ViewMode,
} from './types';

const LIBRARY_STORAGE_KEY = 'semagist_saved_library_v1';
const THEME_STORAGE_KEY = 'semagist_web_theme';
const VIEW_STORAGE_KEY = 'semagist_web_view';
const RESEARCH_INTRO_STORAGE_KEY = 'semagist_research_intro_dismissed_v1';

export const RESEARCH_INTRO_VERSION = '2026-12-01-v1';

const inMemoryDismissedIntroVersions = new Set<string>();
const inMemoryFailedStorageVersions = new Set<string>();

export function isResearchIntroDismissed(version: string = RESEARCH_INTRO_VERSION): boolean {
  if (inMemoryFailedStorageVersions.has(version)) return true;
  try {
    if (typeof localStorage !== 'undefined') {
      const saved = localStorage.getItem(RESEARCH_INTRO_STORAGE_KEY);
      if (saved === version) return true;
      return false;
    }
  } catch {
    // Fall back to in-memory dismissal when localStorage is unavailable or blocked.
  }
  return inMemoryDismissedIntroVersions.has(version);
}

export function dismissResearchIntro(version: string = RESEARCH_INTRO_VERSION): boolean {
  inMemoryDismissedIntroVersions.add(version);
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(RESEARCH_INTRO_STORAGE_KEY, version);
      inMemoryFailedStorageVersions.delete(version);
      return true;
    }
  } catch {
    // Keep in-memory fallback when localStorage throws (e.g. private mode or quota exceeded).
  }
  inMemoryFailedStorageVersions.add(version);
  return false;
}

export function resetResearchIntroFallbackForTests(): void {
  inMemoryDismissedIntroVersions.clear();
  inMemoryFailedStorageVersions.clear();
}

export function loadSavedLibrary(userId?: string): SavedPaper[] {
  try {
    const raw = localStorage.getItem(userId ? `${LIBRARY_STORAGE_KEY}:${userId}` : LIBRARY_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is SavedPaper =>
        Boolean(item) &&
        typeof item === 'object' &&
        typeof (item as SavedPaper).savedAt === 'string' &&
        isValidPaper((item as SavedPaper).paper),
    );
  } catch {
    return [];
  }
}

function isValidPaper(paper: unknown): paper is Paper {
  if (!paper || typeof paper !== 'object') return false;
  const p = paper as Paper;
  return (
    typeof p.id === 'string' &&
    typeof p.title === 'string' &&
    Array.isArray(p.authors) &&
    p.authors.every(author => typeof author === 'string') &&
    typeof p.abstract === 'string' &&
    typeof p.published === 'string' &&
    Array.isArray(p.categories) && p.categories.every(category => typeof category === 'string') &&
    typeof p.primary_category === 'string' &&
    (p.html_url === '' || p.html_url === 'https://arxiv.org/html/' + p.id) &&
    typeof p.abstract_url === 'string' && /^https:\/\/arxiv\.org\/abs\//.test(p.abstract_url)
  );
}

export function persistSavedLibrary(items: SavedPaper[], userId?: string): boolean {
  try {
    const key = userId ? `${LIBRARY_STORAGE_KEY}:${userId}` : LIBRARY_STORAGE_KEY;
    const raw = localStorage.getItem(key);
    if (userId && raw !== null) {
      const original: unknown = JSON.parse(raw);
      if (!Array.isArray(original) || original.length !== loadSavedLibrary(userId).length) return false;
    }
    localStorage.setItem(key, JSON.stringify(items));
    return true;
  } catch {
    return false;
  }
}

export function loadUserTheme(userId: string): ThemeMode | null {
  if (!userId) return null;
  try {
    const saved = localStorage.getItem(`${THEME_STORAGE_KEY}:${userId}`);
    if (saved === 'github') return 'dark';
    if (saved === 'dark' || saved === 'light') return saved;
  } catch {
    // Ignore storage access errors.
  }
  return null;
}

export function loadTheme(userId?: string): ThemeMode {
  if (userId) {
    const userSaved = loadUserTheme(userId);
    if (userSaved) return userSaved;
  }
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'github') return 'dark';
    if (saved === 'dark' || saved === 'light') return saved;
  } catch {
    // Ignore storage access errors.
  }
  return 'light';
}

export function persistTheme(theme: ThemeMode, userId?: string): void {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
    if (userId) {
      localStorage.setItem(`${THEME_STORAGE_KEY}:${userId}`, theme);
    }
  } catch {
    // Ignore storage access errors.
  }
}

export function ensureDefaultLightForNewUser(userId: string): void {
  if (!userId || loadUserTheme(userId) !== null) return;
  persistTheme('light', userId);
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('semagist:select-theme', { detail: 'light' }));
  }
}

export function loadViewMode(): ViewMode {
  try {
    const saved = localStorage.getItem(VIEW_STORAGE_KEY);
    if (saved === 'grid' || saved === 'list') return saved;
  } catch {
    // Ignore.
  }
  return 'grid';
}

export function persistViewMode(view: ViewMode): void {
  try {
    localStorage.setItem(VIEW_STORAGE_KEY, view);
  } catch {
    // Ignore.
  }
}

export interface UrlState extends CatalogQueryState {
  tab: NavTab;
  view: ViewMode | null;
  paperId: string | null;
  chatId?: string;
  usage?: boolean;
}

const VALID_SORTS = new Set<SortOption>(['newest', 'oldest', 'relevance']);

export function readUrlState(search: string = window.location.search): UrlState {
  const params = new URLSearchParams(search);
  const q = params.get('q') ?? '';
  const rawFields = params.get('fields') ?? '';
  const fields = Array.from(
    new Set(
      rawFields
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  );
  const rawSort = params.get('sort') as SortOption | null;
  const sort: SortOption = rawSort && VALID_SORTS.has(rawSort) ? rawSort : q.trim() ? 'relevance' : 'newest';
  const dateFrom = normalizeDateParam(params.get('date_from'));
  const dateTo = normalizeDateParam(params.get('date_to'));
  const rawTab = params.get('tab');
  const tab: NavTab =
    rawTab === 'library'
      ? 'library'
      : rawTab === 'history'
        ? 'history'
        : rawTab === 'notes'
          ? 'notes'
          : 'discover';
  const rawView = params.get('view');
  const view: ViewMode | null = rawView === 'grid' || rawView === 'list' ? rawView : null;
  const paperId = params.get('paper')?.trim() || null;

  const chatId = params.get('chat')?.trim();
  const usage = params.get('usage') === '1';
  return { q, fields, sort, dateFrom, dateTo, tab, view, paperId, ...(chatId ? { chatId } : {}), ...(usage ? { usage: true } : {}) };
}

function normalizeDateParam(value: string | null): string {
  if (!value) return '';
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : '';
}

export function buildUrlSearch(state: {
  q: string;
  fields: string[];
  sort: SortOption;
  dateFrom: string;
  dateTo: string;
  tab: NavTab;
  view: ViewMode;
  paperId: string | null;
  chatId?: string | null;
  usage?: boolean;
}): string {
  const params = new URLSearchParams();
  if (state.tab !== 'discover') params.set('tab', state.tab);
  if (state.q.trim()) params.set('q', state.q.trim());
  if (state.fields.length > 0) params.set('fields', state.fields.join(','));
  if (state.q.trim() || state.sort !== 'newest') params.set('sort', state.sort);
  if (state.dateFrom) params.set('date_from', state.dateFrom);
  if (state.dateTo) params.set('date_to', state.dateTo);
  if (state.view === 'list') params.set('view', 'list');
  if (state.paperId) params.set('paper', state.paperId);
  if (state.chatId) params.set('chat', state.chatId);
  if (state.usage) params.set('usage', '1');
  // Extension pages cannot use history paths outside their packaged files.
  if (typeof location !== 'undefined' && location.protocol === 'chrome-extension:') params.set('page', 'workspace');

  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

function toIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function computeDateRangeForPreset(preset: Exclude<DatePreset, 'custom'>): {
  dateFrom: string;
  dateTo: string;
} {
  if (preset === 'all') return { dateFrom: '', dateTo: '' };
  const today = new Date();
  const dateTo = toIsoDate(today);
  if (preset === 'year') {
    return { dateFrom: `${today.getFullYear()}-01-01`, dateTo };
  }
  const days = preset === '7d' ? 7 : preset === '30d' ? 30 : 90;
  const from = new Date(today);
  from.setDate(from.getDate() - days);
  return { dateFrom: toIsoDate(from), dateTo };
}

export function detectDatePreset(dateFrom: string, dateTo: string): DatePreset {
  if (!dateFrom && !dateTo) return 'all';
  for (const preset of ['7d', '30d', '90d', 'year'] as const) {
    const range = computeDateRangeForPreset(preset);
    if (range.dateFrom === dateFrom && range.dateTo === dateTo) {
      return preset;
    }
  }
  return 'custom';
}

export function formatDisplayDate(iso: string, locale: string = 'en'): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);
  return new Intl.DateTimeFormat(locale, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  }).format(date);
}

/** Read one authenticated browser bucket only. Never send bodies or guess a version. */
export function libraryInventory(userId: string) {
  if (!userId) throw new Error('Missing user');
  const raw = localStorage.getItem(`${LIBRARY_STORAGE_KEY}:${userId}`);
  const parsed: unknown = raw === null ? [] : JSON.parse(raw);
  if (!Array.isArray(parsed)) throw new Error('Invalid library');
  return parsed.map((entry) => ({
    key: typeof entry?.paper?.id === 'string' && entry.paper.id.length <= 120 ? entry.paper.id : '',
    saved_at: typeof entry?.savedAt === 'string' && entry.savedAt.length <= 64 ? entry.savedAt : '',
  }));
}
