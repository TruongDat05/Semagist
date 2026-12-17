import type { CatalogProgress } from './api.ts';
import type { I18nKey } from './i18n.tsx';
import { CATALOG_MESSAGES, type CatalogI18nKey } from './i18n-catalog.ts';
import type { Category, HtmlCheckSummary } from './types.ts';

type Translate = (key: I18nKey, vars?: Record<string, string | number>) => string;
export type CatalogActivity = CatalogProgress | { type: 'scan'; scanned: number; more?: boolean };

export function catalogActivityText(event: CatalogActivity | null, t: Translate): string | null {
  if (!event) return null;
  if (event.type === 'scan') return t(event.more ? 'catalog.scanningMore' : 'catalog.scanningNextBatch', { scanned: event.scanned });
  if (event.checked != null && event.total != null) return t('catalog.checked', { checked: event.checked, total: event.total });
  if (event.phase === 'queued') return t('catalog.connecting');
  return t(event.phase === 'metadata' ? 'catalog.metadata' : 'catalog.verifying');
}

export function catalogWarningText(warning: string, t: Translate, checks?: HtmlCheckSummary | null): string {
  if (/exact-title cache matches/.test(warning)) return t('catalog.warnExactCache');
  if (/Atom API/.test(warning)) return t('catalog.warnAtom');
  if (/previously fetched/.test(warning)) return t('catalog.warnStale');
  if (/30,000/.test(warning)) return t('catalog.warnLimit');
  if (checks && checks.failed_count > 0) {
    return t('catalog.warnPartialCount', { failed: checks.failed_count, verified: checks.verified_count });
  }
  return t('catalog.warnPartial');
}

export function catalogErrorText(message: string, t: Translate): string {
  if (/verification took too long/i.test(message)) return t('catalog.verificationTimeout');
  if (/cancelled/i.test(message)) return t('catalog.searchCancelled');
  if (/expired/i.test(message)) return t('catalog.expired');
  if (/no .*HTML|not found|could not be found|not have.*HTML/i.test(message)) return t('catalog.notFound');
  if (/invalid|rejected|different search|start date|date range|valid CS|cursor/i.test(message)) return t('catalog.invalidQuery');
  if (/unavailable|temporarily|retry in|429|rate.limit/i.test(message)) return t('catalog.sourceBusy');
  return t('catalog.loadFailedDefault');
}

export function categoryName(category: Pick<Category, 'id' | 'name'>, t: Translate): string {
  const key = `category.${category.id}` as CatalogI18nKey;
  return Object.prototype.hasOwnProperty.call(CATALOG_MESSAGES, key) ? t(key) : category.name;
}

const GROUP_KEY_MAP: Record<string, CatalogI18nKey> = {
  'AI & machine learning': 'filter.group.ai',
  'Systems & software': 'filter.group.systems',
  'Computer science': 'filter.group.cs',
  'Computer Science': 'filter.group.cs',
  'Mathematics': 'filter.group.math',
  'Physics': 'filter.group.physics',
  'Statistics': 'filter.group.stats',
  'Electrical Engineering and Systems Science': 'filter.group.eess',
  'Quantitative Biology': 'filter.group.qbio',
  'Quantitative Finance': 'filter.group.qfin',
  'Economics': 'filter.group.econ',
};

export function localizeCategory(category: Category, t: Translate): Category {
  const groupKey = GROUP_KEY_MAP[category.group];
  if (!groupKey) {
    return { ...category, name: categoryName(category, t) };
  }
  return { ...category, name: categoryName(category, t), group: t(groupKey) };
}
