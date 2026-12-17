import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Calendar, Check, ChevronDown, RotateCcw, Search, SlidersHorizontal, Sparkles, X } from 'lucide-react';
import { useI18n, type I18nKey } from '../i18n';
import { categoryName } from '../catalog-presentation';
import { detectDatePreset } from '../storage';
import type { Category, DatePreset } from '../types';

const QUICK_AI_TOPICS = ['cs.AI', 'cs.LG', 'cs.CL', 'cs.CV', 'cs.RO', 'stat.ML', 'cs.NE', 'cs.IR'];
const QUICK_STEM_TOPICS = ['cs.AI', 'cs.LG', 'cs.CL', 'math.OC', 'quant-ph', 'stat.ML', 'eess.SP', 'q-bio.QM'];

const DATE_PRESETS: Array<{ id: Exclude<DatePreset, 'custom'>; label: I18nKey }> = [
  { id: 'all', label: 'filter.presetAll' },
  { id: '7d', label: 'filter.preset7d' },
  { id: '30d', label: 'filter.preset30d' },
  { id: '90d', label: 'filter.preset90d' },
  { id: 'year', label: 'filter.presetYear' },
];

interface FilterSidebarProps {
  categories: Category[];
  fieldsLoading: boolean;
  fieldsError: string | null;
  onRetryFields: () => void;
  selectedFields: string[];
  onToggleField: (fieldId: string) => void;
  onClearFields: () => void;
  dateFrom: string;
  dateTo: string;
  onApplyDatePreset: (preset: Exclude<DatePreset, 'custom'>) => void;
  onChangeDateRange: (dateFrom: string, dateTo: string) => void;
  onResetAll: () => void;
  hasActiveFilters: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export const FilterSidebar: React.FC<FilterSidebarProps> = ({
  categories,
  fieldsLoading,
  fieldsError,
  onRetryFields,
  selectedFields,
  onToggleField,
  onClearFields,
  dateFrom,
  dateTo,
  onApplyDatePreset,
  onChangeDateRange,
  onResetAll,
  hasActiveFilters,
  mobileOpen,
  onCloseMobile,
}) => {
  const { t } = useI18n();
  const [categoryFilter, setCategoryFilter] = useState('');
  const drawerRef = useRef<HTMLElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  const selectedSet = useMemo(() => new Set(selectedFields), [selectedFields]);
  const activeDatePreset = useMemo(() => detectDatePreset(dateFrom, dateTo), [dateFrom, dateTo]);

  const filteredCategories = useMemo(() => {
    const term = categoryFilter.trim().toLowerCase();
    if (!term) return categories;
    return categories.filter(
      (cat) =>
        cat.id.toLowerCase().includes(term) ||
        cat.name.toLowerCase().includes(term) ||
        cat.group.toLowerCase().includes(term),
    );
  }, [categories, categoryFilter]);

  const groupedCategories = useMemo(() => {
    const groups = new Map<string, Category[]>();
    for (const cat of filteredCategories) {
      const groupName = cat.group || t('filter.group.cs');
      const list = groups.get(groupName);
      if (list) {
        list.push(cat);
      } else {
        groups.set(groupName, [cat]);
      }
    }
    return Array.from(groups.entries());
  }, [filteredCategories, t]);

  // Move focus into the mobile drawer when opened and close on Escape.
  useEffect(() => {
    if (!mobileOpen) return;
    closeButtonRef.current?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onCloseMobile();
      }
      if (e.key === 'Tab') {
        const controls = Array.from(drawerRef.current?.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), select, summary, a[href], [tabindex="0"]',
        ) || []).filter(node => node.getClientRects().length > 0);
        const first = controls[0];
        const last = controls[controls.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
        if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileOpen, onCloseMobile]);

  // Lock background scroll while mobile drawer is open.
  useEffect(() => {
    if (!mobileOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [mobileOpen]);

  return (
    <>
      <div
        className={`drawer-backdrop ${mobileOpen ? 'is-open' : ''}`}
        onClick={onCloseMobile}
        aria-hidden="true"
      />

      <aside
        id="catalog-filter-drawer"
        ref={drawerRef}
        className={`filter-sidebar ${mobileOpen ? 'is-mobile-open' : ''}`}
        aria-label={t('filter.ariaLabel')}
        role={mobileOpen ? 'dialog' : undefined}
        aria-modal={mobileOpen ? true : undefined}
      >
        <div className="sidebar-header">
          <div className="sidebar-title-row">
            <span className="sidebar-title-icon" aria-hidden="true">
              <SlidersHorizontal size={14} strokeWidth={1.75} />
            </span>
            <h2 className="sidebar-heading">{t('filter.refineScope')}</h2>
            {selectedFields.length > 0 && (
              <span className="sidebar-count">{selectedFields.length}</span>
            )}
          </div>
          <div className="sidebar-header-actions">
            {hasActiveFilters && (
              <button
                type="button"
                className="text-btn filter-reset-btn"
                onClick={onResetAll}
              >
                <RotateCcw size={12} strokeWidth={1.75} aria-hidden="true" />
                <span>{t('filter.reset')}</span>
              </button>
            )}
            <button
              ref={closeButtonRef}
              type="button"
              className="icon-btn drawer-close-btn"
              onClick={onCloseMobile}
              aria-label={t('filter.closeAria')}
            >
              <X size={18} strokeWidth={1.75} aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Quick topic pills */}
        <section className="filter-section" aria-labelledby="quick-topics-heading">
          <div className="filter-label-row">
            <h3 id="quick-topics-heading" className="filter-label">
              <Sparkles size={12.5} strokeWidth={1.75} aria-hidden="true" />
              <span>{categories.length > 50 ? t('filter.quickStemTopics') : t('filter.quickTopics')}</span>
            </h3>
          </div>
          <div className="topic-pills">
            {(categories.length > 50 ? QUICK_STEM_TOPICS : QUICK_AI_TOPICS).map((id) => {
              const active = selectedSet.has(id);
              const matched = categories.find((c) => c.id === id);
              return (
                <button
                  key={id}
                  type="button"
                  className={`topic-pill ${active ? 'is-selected' : ''}`}
                  aria-pressed={active}
                  onClick={() => onToggleField(id)}
                  title={`${matched ? matched.name : categoryName({ id, name: id }, t)} (${id})`}
                >
                  {active && <Check size={11.5} strokeWidth={2} className="topic-pill-check" aria-hidden="true" />}
                  <span className="topic-pill-code">{id}</span>
                </button>
              );
            })}
          </div>
        </section>

        {/* Date period */}
        <section className="filter-section" aria-labelledby="date-period-heading">
          <div className="filter-label-row">
            <h3 id="date-period-heading" className="filter-label">
              <Calendar size={13} strokeWidth={1.75} aria-hidden="true" />
              <span>{t('filter.datePeriod')}</span>
            </h3>
            {(dateFrom || dateTo) && (
              <button
                type="button"
                className="text-btn text-btn-sm"
                onClick={() => onApplyDatePreset('all')}
              >
                {t('filter.clear')}
              </button>
            )}
          </div>

          <div className="date-presets" role="group" aria-label={t('filter.datePresetsAria')}>
            {DATE_PRESETS.map((preset) => {
              const active = activeDatePreset === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  className={`date-preset-btn ${active ? 'is-selected' : ''}`}
                  aria-pressed={active}
                  onClick={() => onApplyDatePreset(preset.id)}
                >
                  {t(preset.label)}
                </button>
              );
            })}
          </div>

          <div className="date-inputs">
            <div className="date-field">
              <label htmlFor="filter-date-from">{t('filter.from')}</label>
              <input
                id="filter-date-from"
                type="date"
                className="date-input"
                value={dateFrom}
                max={dateTo || undefined}
                onChange={(e) => onChangeDateRange(e.target.value, dateTo)}
              />
            </div>
            <div className="date-field">
              <label htmlFor="filter-date-to">{t('filter.to')}</label>
              <input
                id="filter-date-to"
                type="date"
                className="date-input"
                value={dateTo}
                min={dateFrom || undefined}
                onChange={(e) => onChangeDateRange(dateFrom, e.target.value)}
              />
            </div>
          </div>
        </section>

        {/* Searchable full category taxonomy */}
        <section className="filter-section filter-section-categories" aria-labelledby="categories-heading">
          <div className="filter-label-row">
            <h3 id="categories-heading" className="filter-label">
              {t('filter.categories')} {categories.length > 0 ? `(${categories.length})` : ''}
            </h3>
            {selectedFields.length > 0 && (
              <button
                type="button"
                className="text-btn text-btn-sm"
                onClick={onClearFields}
              >
                {t('filter.clear')} ({selectedFields.length})
              </button>
            )}
          </div>

          <div className="category-search-wrap">
            <Search size={14} strokeWidth={1.75} className="category-search-icon" aria-hidden="true" />
            <input
              type="search"
              className="category-search-input"
              placeholder={t('filter.filterPlaceholder')}
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              aria-label={t('filter.categories')}
            />
            {categoryFilter && (
              <button
                type="button"
                className="category-search-clear"
                onClick={() => setCategoryFilter('')}
                aria-label={t('filter.clearCategoryAria')}
              >
                <X size={13} strokeWidth={1.75} aria-hidden="true" />
              </button>
            )}
          </div>

          {fieldsLoading && categories.length === 0 ? (
            <div className="category-skeletons" aria-busy="true" aria-label={t('filter.loadingCategories')}>
              {Array.from({ length: 8 }).map((_, idx) => (
                <div key={idx} className="skeleton-line" />
              ))}
            </div>
          ) : fieldsError && categories.length === 0 ? (
            <div className="sidebar-error" role="alert">
              <p>{t('catalog.categoriesFailed')}</p>
              <button type="button" className="btn btn-secondary btn-sm" onClick={onRetryFields}>
                {t('filter.retryCategories')}
              </button>
            </div>
          ) : groupedCategories.length === 0 ? (
            <p className="category-empty">
              {t('filter.noCategories', { query: categoryFilter })}
            </p>
          ) : (
            <div className="category-groups">
              {groupedCategories.map(([groupName, items], groupIndex) => {
                const groupSelectedCount = items.filter((c) => selectedSet.has(c.id)).length;
                const defaultOpen =
                  Boolean(categoryFilter.trim()) ||
                  groupSelectedCount > 0 ||
                  categories.length <= 50 ||
                  groupIndex === 0;
                return (
                  <details key={groupName} className="category-group" open={defaultOpen}>
                    <summary className="category-group-summary">
                      <span className="category-group-label">
                        <ChevronDown size={14} strokeWidth={1.75} className="category-group-chevron" aria-hidden="true" />
                        <span>{groupName}</span>
                        <span className="category-group-count">{items.length}</span>
                      </span>
                      {groupSelectedCount > 0 && (
                        <span className="group-selected-dot">{groupSelectedCount}</span>
                      )}
                    </summary>
                    <div className="category-list">
                      {items.map((cat) => {
                        const checked = selectedSet.has(cat.id);
                        return (
                          <label
                            key={cat.id}
                            className={`category-item ${checked ? 'is-checked' : ''}`}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => onToggleField(cat.id)}
                            />
                            <span className="category-code">{cat.id}</span>
                            <span className="category-name">{cat.name}</span>
                          </label>
                        );
                      })}
                    </div>
                  </details>
                );
              })}
            </div>
          )}
        </section>

        {mobileOpen && (
          <div className="drawer-footer">
            <button type="button" className="btn btn-primary btn-block" onClick={onCloseMobile}>
              {t('filter.showResults')}
            </button>
          </div>
        )}
      </aside>
    </>
  );
};
