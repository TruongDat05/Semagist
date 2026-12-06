import React, { useEffect, useMemo, useState } from 'react';
import { Bookmark, Compass, LayoutGrid, List, Search, Trash2, X } from 'lucide-react';
import { useI18n } from '../i18n';
import type { Paper, SavedPaper, ViewMode } from '../types';
import { PaperCard } from './PaperCard';

type LibrarySort = 'saved_desc' | 'published_desc' | 'published_asc' | 'title_asc';

interface LibraryViewProps {
  savedPapers: SavedPaper[];
  viewMode: ViewMode;
  onChangeViewMode: (view: ViewMode) => void;
  onOpenPaper: (paper: Paper) => void;
  onToggleSave: (paper: Paper) => void;
  onClearLibrary: () => void;
  onBrowseDiscover: () => void;
  categoryNames: Map<string, string>;
}

export const LibraryView: React.FC<LibraryViewProps> = ({
  savedPapers,
  viewMode,
  onChangeViewMode,
  onOpenPaper,
  onToggleSave,
  onClearLibrary,
  onBrowseDiscover,
  categoryNames,
}) => {
  const { t } = useI18n();
  const [query, setQuery] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [sort, setSort] = useState<LibrarySort>('saved_desc');
  const [confirmClear, setConfirmClear] = useState(false);

  useEffect(() => {
    if (savedPapers.length === 0) setConfirmClear(false);
  }, [savedPapers.length]);

  const availableCategories = useMemo(() => {
    const set = new Set<string>();
    for (const item of savedPapers) {
      if (item.paper.primary_category) set.add(item.paper.primary_category);
      for (const c of item.paper.categories) set.add(c);
    }
    return Array.from(set).sort();
  }, [savedPapers]);

  const filteredItems = useMemo(() => {
    const term = query.trim().toLowerCase();
    const list = savedPapers.filter(({ paper }) => {
      if (
        selectedCategory &&
        paper.primary_category !== selectedCategory &&
        !paper.categories.includes(selectedCategory)
      ) {
        return false;
      }
      if (!term) return true;
      return (
        paper.title.toLowerCase().includes(term) ||
        paper.abstract.toLowerCase().includes(term) ||
        paper.id.toLowerCase().includes(term) ||
        paper.authors.some((a) => a.toLowerCase().includes(term))
      );
    });

    const sorted = [...list];
    sorted.sort((a, b) => {
      if (sort === 'saved_desc') return b.savedAt.localeCompare(a.savedAt);
      if (sort === 'published_desc') return b.paper.published.localeCompare(a.paper.published);
      if (sort === 'published_asc') return a.paper.published.localeCompare(b.paper.published);
      return a.paper.title.localeCompare(b.paper.title);
    });
    return sorted;
  }, [savedPapers, query, selectedCategory, sort]);

  return (
    <section className="library-section" aria-labelledby="library-heading">
      <div className="library-hero">
        <div>
          <p className="eyebrow">{t('workspace.libraryEyebrow')}</p>
          <h1 id="library-heading" className="library-title">
            {t('nav.library')}
          </h1>
          <p className="library-subtitle">
            {t('workspace.librarySub')}
          </p>
        </div>

        {savedPapers.length > 0 && (
          confirmClear ? (
            <div className="library-confirm-clear" role="group" aria-label={t('library.confirmClearAria')}>
              <span className="library-confirm-note">{t('library.confirmClearLabel')}</span>
              <button
                type="button"
                className="btn btn-danger btn-sm"
                onClick={() => {
                  setConfirmClear(false);
                  onClearLibrary();
                }}
              >
                {t('workspace.clearAll')}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setConfirmClear(false)}
              >
                {t('ann.cancel')}
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setConfirmClear(true)}
            >
              <Trash2 size={15} strokeWidth={1.75} aria-hidden="true" />
              <span>{t('workspace.clearLibrary')}</span>
            </button>
          )
        )}
      </div>

      {savedPapers.length === 0 ? (
        <div className="state-card">
          <div className="state-icon-wrap" aria-hidden="true">
            <Bookmark size={24} strokeWidth={1.6} />
          </div>
          <h2 className="state-title">{t('workspace.libraryEmpty')}</h2>
          <p className="state-body">
            {t('workspace.libraryEmptySub')}
          </p>
          <button type="button" className="btn btn-primary" onClick={onBrowseDiscover}>
            <Compass size={16} strokeWidth={1.75} aria-hidden="true" />
            <span>{t('workspace.browsePapers')}</span>
          </button>
        </div>
      ) : (
        <>
          <div className="library-toolbar">
            <div className="library-search-wrap">
              <Search size={15} strokeWidth={1.75} className="library-search-icon" aria-hidden="true" />
              <input
                type="search"
                className="library-search-input"
                placeholder={t('workspace.searchPlaceholder')}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label={t('library.searchAria')}
              />
              {query && (
                <button
                  type="button"
                  className="category-search-clear"
                  onClick={() => setQuery('')}
                  aria-label={t('library.clearSearchAria')}
                >
                  <X size={14} strokeWidth={1.75} aria-hidden="true" />
                </button>
              )}
            </div>

            <div className="toolbar-controls">
              <select
                className="select-control"
                value={selectedCategory}
                onChange={(e) => setSelectedCategory(e.target.value)}
                aria-label={t('library.filterCategoryAria')}
              >
                <option value="">{t('library.allCategories')}</option>
                {availableCategories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>

              <select
                className="select-control"
                value={sort}
                onChange={(e) => setSort(e.target.value as LibrarySort)}
                aria-label={t('library.sortAria')}
              >
                <option value="saved_desc">{t('library.sortRecent')}</option>
                <option value="published_desc">{t('library.sortNewest')}</option>
                <option value="published_asc">{t('library.sortOldest')}</option>
                <option value="title_asc">{t('library.sortTitle')}</option>
              </select>

              <div className="view-toggle" role="group" aria-label={t('catalog.layoutViewAria')}>
                <button
                  type="button"
                  className={`view-btn ${viewMode === 'grid' ? 'is-selected' : ''}`}
                  aria-pressed={viewMode === 'grid'}
                  aria-label={t('catalog.gridView')}
                  onClick={() => onChangeViewMode('grid')}
                >
                  <LayoutGrid size={15} strokeWidth={1.75} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className={`view-btn ${viewMode === 'list' ? 'is-selected' : ''}`}
                  aria-pressed={viewMode === 'list'}
                  aria-label={t('catalog.listView')}
                  onClick={() => onChangeViewMode('list')}
                >
                  <List size={15} strokeWidth={1.75} aria-hidden="true" />
                </button>
              </div>
            </div>
          </div>

          <div className="results-status-bar">
            <span className="status-count">
              {t('library.showingCount', {
                filtered: filteredItems.length,
                total: savedPapers.length,
                unit: savedPapers.length === 1 ? t('library.paperSingular') : t('library.paperPlural'),
              })}
            </span>
          </div>

          {filteredItems.length === 0 ? (
            <div className="state-card">
              <h2 className="state-title">{t('library.noMatchTitle')}</h2>
              <p className="state-body">
                {t('library.noMatchBody', { total: savedPapers.length })}
              </p>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setQuery('');
                  setSelectedCategory('');
                }}
              >
                {t('library.clearBtn')}
              </button>
            </div>
          ) : (
            <div className={`paper-collection is-${viewMode}`}>
              {filteredItems.map(({ paper }) => (
                <PaperCard
                  key={paper.id}
                  paper={paper}
                  isSaved={true}
                  onOpen={onOpenPaper}
                  onToggleSave={onToggleSave}
                  categoryNames={categoryNames}
                />
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
};
