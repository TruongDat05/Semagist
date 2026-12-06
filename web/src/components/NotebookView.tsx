import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BookOpen,
  Check,
  Compass,
  Copy,
  Download,
  ExternalLink,
  Image as ImageIcon,
  LoaderCircle,
  NotebookPen,
  PenTool,
  Search,
  Trash2,
} from 'lucide-react';
import { listAnnotations, type AnnotationRecord } from '../annotations';
import { fetchPaperById } from '../api';
import { useI18n } from '../i18n';
import {
  deleteNotebook,
  getNotebook,
  listNotebooks,
  saveNotebook,
  type NotebookBlock,
  type NotebookSummary,
} from '../notebooks-api';
import type { Paper } from '../types';
import { NotionNoteEditor } from '../../../extension/src/sidepanel/notebook/NotionNoteEditor';
import {
  downloadMarkdownFile,
  ensureInitialBlocks,
  exportNotebookToMarkdown,
  hasNotebookContent,
  notebookMarkdownFilename,
} from '../../../extension/src/sidepanel/notebook/notebook-model';
import '../../../extension/src/sidepanel/notebook/notebook.css';
import './notebook-view.css';

interface NotebookViewProps {
  onOpenPaper: (paper: Paper) => void;
  onBrowseDiscover: () => void;
  onCountChange?: (count: number) => void;
}

type NotebookFilter = 'all' | 'images' | 'sketches';

export const NotebookView: React.FC<NotebookViewProps> = ({
  onOpenPaper,
  onBrowseDiscover,
  onCountChange,
}) => {
  const { t } = useI18n();
  const [summaries, setSummaries] = useState<NotebookSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [listError, setListError] = useState('');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<NotebookFilter>('all');

  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [selectedTitle, setSelectedTitle] = useState('');
  const [selectedUrl, setSelectedUrl] = useState('');
  const [blocks, setBlocks] = useState<NotebookBlock[]>(() => ensureInitialBlocks());
  const [docAnnotations, setDocAnnotations] = useState<AnnotationRecord[]>([]);
  const [loadingDoc, setLoadingDoc] = useState(false);
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [docError, setDocError] = useState('');
  const [openingPaper, setOpeningPaper] = useState(false);
  const [copiedMd, setCopiedMd] = useState(false);
  const [exportedMd, setExportedMd] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const saveTimerRef = useRef<number | null>(null);
  const loadedKeyRef = useRef<string | null>(null);
  const panePointerDownRef = useRef<{ x: number; y: number; selText: string; activeSel: string } | null>(null);

  const capturePointerDown = (e: React.MouseEvent) => {
    const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const activeSel =
      (activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement) &&
      activeEl.selectionStart !== null &&
      activeEl.selectionEnd !== null
        ? `${activeEl.selectionStart}:${activeEl.selectionEnd}`
        : '';
    panePointerDownRef.current = {
      x: e.clientX,
      y: e.clientY,
      selText: sel && !sel.isCollapsed ? sel.toString() : '',
      activeSel,
    };
  };

  const shouldIgnoreCanvasForwardClick = useCallback((e: React.MouseEvent): boolean => {
    const start = panePointerDownRef.current;
    panePointerDownRef.current = null;
    if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4) return true;
    const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
    const selText = sel && !sel.isCollapsed ? sel.toString() : '';
    if (selText.length > 0 && (!start || selText !== start.selText)) return true;
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    if (
      (activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement) &&
      activeEl.selectionStart !== null &&
      activeEl.selectionEnd !== null &&
      activeEl.selectionStart !== activeEl.selectionEnd
    ) {
      const activeSel = `${activeEl.selectionStart}:${activeEl.selectionEnd}`;
      if (!start || activeSel !== start.activeSel) return true;
    }
    return false;
  }, []);

  const loadList = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingList(true);
      setListError('');
      try {
        const items = await listNotebooks(signal);
        if (signal?.aborted) return;
        setSummaries(items);
        onCountChange?.(items.length);
        setSelectedKey((prev) => {
          if (prev && items.some((i) => i.paper_key === prev)) return prev;
          return items[0]?.paper_key ?? null;
        });
      } catch (err) {
        if (!signal?.aborted) {
          setListError(err instanceof Error ? err.message : t('nb.errLoadList'));
        }
      } finally {
        if (!signal?.aborted) setLoadingList(false);
      }
    },
    [onCountChange, t]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void loadList(ctrl.signal);
    return () => ctrl.abort();
  }, [loadList]);

  useEffect(() => {
    if (!selectedKey) return;
    const ctrl = new AbortController();
    loadedKeyRef.current = selectedKey;
    setLoadingDoc(true);
    setDocError('');
    setDocAnnotations([]);
    setConfirmDelete(false);
    setSaveState('idle');

    void Promise.all([
      getNotebook(selectedKey, ctrl.signal),
      listAnnotations(selectedKey, ctrl.signal).catch(() => [] as AnnotationRecord[]),
    ])
      .then(([doc, anns]) => {
        if (ctrl.signal.aborted || loadedKeyRef.current !== selectedKey) return;
        setSelectedTitle(doc.paper_title);
        setSelectedUrl(doc.canonical_url);
        setBlocks(ensureInitialBlocks(doc.blocks));
        setDocAnnotations(anns);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) {
          setDocError(err instanceof Error ? err.message : t('nb.errOpenDoc'));
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoadingDoc(false);
      });

    return () => ctrl.abort();
  }, [selectedKey, t]);

  useEffect(() => {
    return () => {
      if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
    };
  }, []);

  const persistNotebook = useCallback(
    async (key: string, nextBlocks: NotebookBlock[]) => {
      setSaveState('saving');
      setDocError('');
      try {
        const updated = await saveNotebook(key, {
          paper_title: selectedTitle,
          canonical_url: selectedUrl,
          blocks: nextBlocks,
        });
        setSaveState('saved');
        const list = await listNotebooks();
        setSummaries(list);
        onCountChange?.(list.length);
        if (updated.paper_title) setSelectedTitle(updated.paper_title);
      } catch (err) {
        setSaveState('error');
        setDocError(err instanceof Error ? err.message : t('nb.errSaveDoc'));
      }
    },
    [selectedTitle, selectedUrl, onCountChange, t]
  );

  const handleBlocksChange = (nextBlocks: NotebookBlock[]) => {
    if (!selectedKey) return;
    setBlocks(nextBlocks);
    setSaveState('saving');
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
    const key = selectedKey;
    saveTimerRef.current = window.setTimeout(() => {
      void persistNotebook(key, nextBlocks);
    }, 650);
  };

  const handleOpenInReader = async () => {
    if (!selectedKey) return;
    setOpeningPaper(true);
    setDocError('');
    try {
      const paper = await fetchPaperById(selectedKey);
      onOpenPaper(paper);
    } catch (err) {
      setDocError(err instanceof Error ? err.message : t('nb.errOpenReader'));
    } finally {
      setOpeningPaper(false);
    }
  };

  const handleDeleteCurrent = async () => {
    if (!selectedKey) return;
    setDocError('');
    try {
      await deleteNotebook(selectedKey);
      setConfirmDelete(false);
      const list = await listNotebooks();
      setSummaries(list);
      onCountChange?.(list.length);
      setSelectedKey(list[0]?.paper_key ?? null);
    } catch (err) {
      setDocError(err instanceof Error ? err.message : t('nb.errDeleteDoc'));
    }
  };

  const buildCurrentMarkdown = () => {
    if (!selectedKey) return '';
    return exportNotebookToMarkdown({
      paper_key: selectedKey,
      paper_title: selectedTitle || `arXiv:${selectedKey}`,
      canonical_url: selectedUrl || `https://arxiv.org/html/${selectedKey}`,
      blocks,
      annotations: docAnnotations,
    });
  };

  const handleExportMarkdownFile = () => {
    if (!selectedKey) return;
    const md = buildCurrentMarkdown();
    const ok = downloadMarkdownFile(notebookMarkdownFilename(selectedTitle, selectedKey), md);
    if (ok) {
      setExportedMd(true);
      window.setTimeout(() => setExportedMd(false), 2000);
    }
  };

  const handleCopyMarkdown = async () => {
    if (!selectedKey) return;
    const md = buildCurrentMarkdown();
    try {
      await navigator.clipboard.writeText(md);
      setCopiedMd(true);
      window.setTimeout(() => setCopiedMd(false), 2000);
    } catch {
      // ignore
    }
  };

  const filteredSummaries = useMemo(() => {
    const q = query.trim().toLowerCase();
    return summaries.filter((item) => {
      if (filter === 'images' && !item.has_images) return false;
      if (filter === 'sketches' && !item.has_sketches) return false;
      if (!q) return true;
      return `${item.paper_title} ${item.paper_key} ${item.preview_text}`
        .toLowerCase()
        .includes(q);
    });
  }, [summaries, query, filter]);

  return (
    <section className="nb-view" aria-labelledby="nb-view-title">
      <div className="nb-view-header">
        <div>
          <p className="eyebrow">{t('nb.eyebrow')}</p>
          <h1 id="nb-view-title">{t('nb.title')}</h1>
          <p className="nb-view-sub">{t('nb.subtitle')}</p>
        </div>
      </div>

      {listError && (
        <p className="warnings-banner" role="alert">
          {listError}{' '}
          <button type="button" className="text-btn" onClick={() => void loadList()}>
            {t('usage.retry')}
          </button>
        </p>
      )}

      {loadingList ? (
        <div className="state-card" role="status">
          <LoaderCircle className="pl-spin" size={24} aria-hidden="true" />
          <p>{t('nb.loadingList')}</p>
        </div>
      ) : summaries.length === 0 ? (
        <div className="state-card">
          <div className="state-icon-wrap" aria-hidden="true">
            <NotebookPen size={24} strokeWidth={1.6} />
          </div>
          <h2 className="state-title">{t('nb.emptyTitle')}</h2>
          <p className="state-body">{t('nb.emptyBody')}</p>
          <button type="button" className="btn btn-primary" onClick={onBrowseDiscover}>
            <Compass size={16} aria-hidden="true" />
            <span>{t('nb.exploreBtn')}</span>
          </button>
        </div>
      ) : (
        <div className="nb-shell">
          <aside className="nb-sidebar" aria-label={t('nb.searchAria')}>
            <label className="nb-search-wrap">
              <Search size={15} aria-hidden="true" />
              <span className="sr-only">{t('nb.searchAria')}</span>
              <input
                type="search"
                placeholder={t('nb.searchPlaceholder')}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>

            <div className="nb-filter-row" role="group" aria-label={t('nb.filterAria')}>
              {(
                [
                  ['all', t('nb.filterAll')],
                  ['images', t('nb.filterImages')],
                  ['sketches', t('nb.filterSketch')],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`nb-filter-chip ${filter === id ? 'is-active' : ''}`}
                  aria-pressed={filter === id}
                  onClick={() => setFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="nb-list" role="list">
              {filteredSummaries.length === 0 ? (
                <p className="nb-empty-filter">{t('nb.emptyFilter')}</p>
              ) : (
                filteredSummaries.map((item) => {
                  const isActive = item.paper_key === selectedKey;
                  return (
                    <button
                      key={item.paper_key}
                      type="button"
                      role="listitem"
                      className={`nb-paper-item ${isActive ? 'is-active' : ''}`}
                      onClick={() => setSelectedKey(item.paper_key)}
                    >
                      <div className="nb-paper-item-top">
                        <span className="nb-paper-id">{item.paper_key}</span>
                        <span className="nb-paper-date">
                          {new Date(item.updated_at).toLocaleDateString()}
                        </span>
                      </div>
                      <strong className="nb-paper-title">
                        {item.paper_title || `arXiv:${item.paper_key}`}
                      </strong>
                      {item.preview_text && (
                        <p className="nb-paper-preview">{item.preview_text}</p>
                      )}
                      <div className="nb-paper-badges">
                        {item.block_count > 0 && (
                          <span>
                            {item.block_count} {item.block_count === 1 ? t('nb.blockSingular') : t('nb.blockPlural')}
                          </span>
                        )}
                        {item.has_images && (
                          <span>
                            <ImageIcon size={11} aria-hidden="true" />
                            {t('nb.imageBadge')}
                          </span>
                        )}
                        {item.has_sketches && (
                          <span>
                            <PenTool size={11} aria-hidden="true" />
                            {t('nb.sketchBadge')}
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          <main
            className="nb-editor-pane"
            aria-label={t('nb.selectedPaneAria')}
            onMouseDown={capturePointerDown}
            onClick={(e) => {
              if (shouldIgnoreCanvasForwardClick(e)) return;
              const target = e.target as HTMLElement;
              if (target.closest('button, input, textarea, select, a, canvas, .nb-doc-header, .pl-nb-editor')) return;
              const canvas = e.currentTarget.querySelector<HTMLElement>('.pl-nb-canvas');
              if (canvas) {
                canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: e.clientX, clientY: e.clientY }));
              }
            }}
          >
            {selectedKey ? (
              <>
                <header className="nb-doc-header">
                  <div className="nb-doc-title-block">
                    <div className="nb-doc-meta-row">
                      <span className="nb-paper-id">{selectedKey}</span>
                      {saveState === 'saving' && <span className="nb-save-badge">{t('nb.saving')}</span>}
                      {saveState === 'saved' && <span className="nb-save-badge is-saved">{t('nb.saved')}</span>}
                      {saveState === 'error' && <span className="nb-save-badge is-err">{t('nb.saveError')}</span>}
                    </div>
                    <h2>{selectedTitle || `arXiv:${selectedKey}`}</h2>
                  </div>

                  <div className="nb-doc-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={openingPaper}
                      onClick={() => void handleOpenInReader()}
                    >
                      <BookOpen size={14} aria-hidden="true" />
                      <span>{openingPaper ? t('nb.opening') : t('nb.openReader')}</span>
                    </button>

                    {selectedUrl && (
                      <a
                        href={selectedUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="btn btn-secondary btn-sm"
                      >
                        <span>{t('nb.viewArxiv')}</span>
                        <ExternalLink size={13} aria-hidden="true" />
                      </a>
                    )}

                    {(hasNotebookContent(blocks) || docAnnotations.some((a) => Boolean(a.body?.trim() || a.quote?.trim()))) && (
                      <>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={handleExportMarkdownFile}
                        >
                          {exportedMd ? <Check size={13} aria-hidden="true" /> : <Download size={13} aria-hidden="true" />}
                          <span>{exportedMd ? t('nb.exportedMd') : t('nb.exportMd')}</span>
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          aria-label={t('nb.copyMdAria')}
                          title={t('nb.copyMdAria')}
                          onClick={() => void handleCopyMarkdown()}
                        >
                          {copiedMd ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
                        </button>
                      </>
                    )}

                    {confirmDelete ? (
                      <div className="nb-confirm-delete">
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setConfirmDelete(false)}
                        >
                          {t('nb.cancel')}
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          onClick={() => void handleDeleteCurrent()}
                        >
                          {t('nb.deleteNotebook')}
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        aria-label={t('nb.deleteAria')}
                        onClick={() => setConfirmDelete(true)}
                      >
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    )}
                  </div>
                </header>

                {docError && (
                  <p className="warnings-banner" role="alert">
                    {docError}
                  </p>
                )}

                {loadingDoc ? (
                  <div className="nb-doc-loading" role="status">
                    <LoaderCircle className="pl-spin" size={18} aria-hidden="true" />
                    <span>{t('nb.loadingDoc')}</span>
                  </div>
                ) : (
                  <div
                    className="nb-doc-scroll"
                    onMouseDown={capturePointerDown}
                    onClick={(e) => {
                      if (shouldIgnoreCanvasForwardClick(e)) return;
                      const target = e.target as HTMLElement;
                      if (target.closest('button, input, textarea, select, a, canvas, .pl-nb-editor')) return;
                      const canvas = e.currentTarget.querySelector<HTMLElement>('.pl-nb-canvas');
                      if (canvas) {
                        canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: e.clientX, clientY: e.clientY }));
                      }
                    }}
                  >
                    <div className="nb-notion-page">
                      <NotionNoteEditor
                        blocks={blocks}
                        onChange={handleBlocksChange}
                        placeholder={t('nb.ed.placeholder')}
                        labels={{
                          toolbarAria: t('nb.ed.toolbarAria'),
                          blocksAria: t('nb.ed.blocksAria'),
                          clickAnywhereHint: t('nb.clickAnywhere'),
                        }}
                      />
                    </div>
                  </div>
                )}
              </>
            ) : null}
          </main>
        </div>
      )}
    </section>
  );
};
