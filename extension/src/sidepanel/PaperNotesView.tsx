import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ApiClient } from '../api/client';
import { IconBookOpen, IconCheck, IconExternalLink } from './Icons';
import { NotionNoteEditor } from './notebook/NotionNoteEditor';
import {
  downloadMarkdownFile,
  ensureInitialBlocks,
  exportNotebookToMarkdown,
  hasNotebookContent,
  notebookMarkdownFilename,
  type NotebookBlock,
  type NotebookSummary,
} from './notebook/notebook-model';

interface PaperNotesViewProps {
  client: ApiClient;
  ownerId: string;
  paperKey?: string | null;
  paperTitle?: string;
  canonicalUrl?: string;
  initialMode?: 'paper' | 'all';
  externalBlocks?: NotebookBlock[] | null;
  onExternalBlocksSynced?: (blocks: NotebookBlock[]) => void;
}

function localNotebookKey(ownerId: string, paperKey: string): string {
  return `semagist_notebook_${ownerId}:${paperKey}`;
}

export const PaperNotesView: React.FC<PaperNotesViewProps> = ({
  client,
  ownerId,
  paperKey,
  paperTitle = '',
  canonicalUrl = '',
  initialMode = 'paper',
  externalBlocks,
  onExternalBlocksSynced,
}) => {
  const [subMode, setSubMode] = useState<'paper' | 'all'>(
    paperKey ? initialMode : 'all'
  );
  const [activeKey, setActiveKey] = useState<string>(paperKey || '');
  const [activeTitle, setActiveTitle] = useState<string>(paperTitle);
  const [activeUrl, setActiveUrl] = useState<string>(canonicalUrl);
  const [blocks, setBlocks] = useState<NotebookBlock[]>(() => ensureInitialBlocks());
  const [loading, setLoading] = useState<boolean>(false);
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [error, setError] = useState<string>('');
  const [notebooks, setNotebooks] = useState<NotebookSummary[]>([]);
  const [query, setQuery] = useState<string>('');
  const [exportedMd, setExportedMd] = useState<boolean>(false);
  const [confirmDelete, setConfirmDelete] = useState<boolean>(false);

  const saveTimerRef = useRef<number | null>(null);
  const loadedKeyRef = useRef<string>('');

  useEffect(() => {
    if (paperKey && subMode === 'paper' && activeKey !== paperKey) {
      setActiveKey(paperKey);
      setActiveTitle(paperTitle);
      setActiveUrl(canonicalUrl);
    }
  }, [paperKey, paperTitle, canonicalUrl, subMode, activeKey]);

  const loadPaperNotebook = useCallback(
    async (targetKey: string, fallbackTitle = '', fallbackUrl = '') => {
      if (!targetKey) return;
      setLoading(true);
      setError('');
      loadedKeyRef.current = targetKey;
      try {
        const doc = await client.getNotebook(targetKey);
        if (loadedKeyRef.current !== targetKey) return;
        const normalized = ensureInitialBlocks(doc.blocks);
        setBlocks(normalized);
        setActiveTitle(doc.paper_title || fallbackTitle || `arXiv:${targetKey}`);
        setActiveUrl(doc.canonical_url || fallbackUrl || `https://arxiv.org/html/${targetKey}`);
        onExternalBlocksSynced?.(normalized);
      } catch (err) {
        // Fallback to local chrome storage if offline
        if (typeof chrome !== 'undefined' && chrome.storage?.local) {
          try {
            const cached = await chrome.storage.local.get(localNotebookKey(ownerId, targetKey));
            const raw = cached[localNotebookKey(ownerId, targetKey)] as NotebookBlock[] | undefined;
            if (raw) {
              const normalized = ensureInitialBlocks(raw);
              setBlocks(normalized);
              setLoading(false);
              return;
            }
          } catch {
            // ignore
          }
        }
        setError(err instanceof Error ? err.message : 'Could not load notebook.');
        setBlocks(ensureInitialBlocks());
      } finally {
        if (loadedKeyRef.current === targetKey) setLoading(false);
      }
    },
    [client, ownerId, onExternalBlocksSynced]
  );

  const loadAllNotebooks = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const list = await client.getNotebooks();
      setNotebooks(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load notebooks.');
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    if (subMode === 'paper' && activeKey) {
      void loadPaperNotebook(activeKey, activeTitle, activeUrl);
    } else if (subMode === 'all') {
      void loadAllNotebooks();
    }
  }, [subMode, activeKey, loadPaperNotebook, loadAllNotebooks]);

  useEffect(() => {
    if (externalBlocks && subMode === 'paper') {
      setBlocks(ensureInitialBlocks(externalBlocks));
    }
  }, [externalBlocks, subMode]);

  useEffect(() => {
    return () => {
      if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
    };
  }, []);

  const persistBlocks = useCallback(
    async (targetKey: string, nextBlocks: NotebookBlock[]) => {
      if (!targetKey) return;
      setSaveState('saving');
      setError('');
      if (typeof chrome !== 'undefined' && chrome.storage?.local) {
        void chrome.storage.local
          .set({ [localNotebookKey(ownerId, targetKey)]: nextBlocks })
          .catch(() => {});
      }
      try {
        await client.saveNotebook(targetKey, {
          paper_title: activeTitle || paperTitle || `arXiv:${targetKey}`,
          canonical_url: activeUrl || canonicalUrl || `https://arxiv.org/html/${targetKey}`,
          blocks: nextBlocks,
        });
        setSaveState('saved');
      } catch (err) {
        setSaveState('error');
        setError(err instanceof Error ? err.message : 'Could not save notebook.');
      }
    },
    [client, ownerId, activeTitle, paperTitle, activeUrl, canonicalUrl]
  );

  const handleBlocksChange = (nextBlocks: NotebookBlock[]) => {
    setBlocks(nextBlocks);
    onExternalBlocksSynced?.(nextBlocks);
    setSaveState('saving');
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
    const targetKey = activeKey;
    saveTimerRef.current = window.setTimeout(() => {
      void persistBlocks(targetKey, nextBlocks);
    }, 650);
  };

  const handleExportMarkdownFile = () => {
    const md = exportNotebookToMarkdown({
      paper_key: activeKey,
      paper_title: activeTitle || `arXiv:${activeKey}`,
      canonical_url: activeUrl || `https://arxiv.org/html/${activeKey}`,
      blocks,
    });
    if (downloadMarkdownFile(notebookMarkdownFilename(activeTitle, activeKey), md)) {
      setExportedMd(true);
      window.setTimeout(() => setExportedMd(false), 2000);
    }
  };

  const handleDeleteNotebook = async () => {
    if (!activeKey) return;
    setError('');
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    try {
      await client.deleteNotebook(activeKey);
      if (typeof chrome !== 'undefined' && chrome.storage?.local) {
        void chrome.storage.local.remove(localNotebookKey(ownerId, activeKey)).catch(() => {});
      }
      const empty = ensureInitialBlocks();
      setBlocks(empty);
      onExternalBlocksSynced?.(empty);
      setConfirmDelete(false);
      await loadAllNotebooks();
      if (activeKey !== paperKey) {
        setSubMode('all');
        setActiveKey('');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete notebook.');
    }
  };

  const filteredNotebooks = notebooks.filter((item) =>
    `${item.paper_title} ${item.paper_key} ${item.preview_text}`
      .toLowerCase()
      .includes(query.trim().toLowerCase())
  );

  return (
    <section className="notes-workspace" aria-label="Paper notebook">
      <div className="notes-subnav" role="tablist" aria-label="Notes scope">
        {paperKey && (
          <button
            type="button"
            role="tab"
            aria-selected={subMode === 'paper'}
            className={`notes-subnav-btn ${subMode === 'paper' ? 'is-active' : ''}`}
            onClick={() => {
              setActiveKey(paperKey);
              setActiveTitle(paperTitle);
              setActiveUrl(canonicalUrl);
              setSubMode('paper');
            }}
          >
            This paper
          </button>
        )}
        <button
          type="button"
          role="tab"
          aria-selected={subMode === 'all'}
          className={`notes-subnav-btn ${subMode === 'all' ? 'is-active' : ''}`}
          onClick={() => setSubMode('all')}
        >
          All notebooks
        </button>

        {subMode === 'paper' && (
          <div className="notes-subnav-meta">
            {saveState === 'saving' && <span className="notes-save-pill">Saving…</span>}
            {saveState === 'saved' && <span className="notes-save-pill">Saved</span>}
            {saveState === 'error' && <span className="notes-save-pill">Offline copy</span>}
            {hasNotebookContent(blocks) && (
              <>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={handleExportMarkdownFile}
                  title="Export full notebook as Markdown file (.md)"
                >
                  {exportedMd ? <IconCheck size={12} /> : null}
                  <span>{exportedMd ? 'Exported .md' : 'Export .md'}</span>
                </button>
                {confirmDelete ? (
                  <>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => setConfirmDelete(false)}
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm text-warning"
                      onClick={() => void handleDeleteNotebook()}
                    >
                      Delete notebook
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setConfirmDelete(true)}
                    title="Delete notebook"
                  >
                    Delete
                  </button>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {error && (
        <div className="alert alert-warning notes-alert" role="alert">
          {error}
        </div>
      )}

      {subMode === 'all' ? (
        <div className="notes-library-pane">
          <div className="notes-library-head">
            <h2>Paper Notebooks</h2>
            <p className="description">
              Every arXiv paper where you saved Notion notes, sketches, or highlights.
            </p>
          </div>

          <input
            type="search"
            className="text-input notes-library-search"
            placeholder="Search noted papers…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search noted papers"
          />

          {loading ? (
            <p className="description" role="status">
              Loading notebooks…
            </p>
          ) : filteredNotebooks.length === 0 ? (
            <div className="notes-library-empty">
              <IconBookOpen size={22} />
              <p className="description">
                {query
                  ? 'No noted papers match your search.'
                  : 'You have not created notes in any paper yet.'}
              </p>
            </div>
          ) : (
            <ul className="notes-library-list">
              {filteredNotebooks.map((item) => (
                <li key={item.paper_key} className="notes-library-item">
                  <button
                    type="button"
                    className="notes-library-card"
                    onClick={() => {
                      setActiveKey(item.paper_key);
                      setActiveTitle(item.paper_title);
                      setActiveUrl(item.canonical_url);
                      setSubMode('paper');
                    }}
                  >
                    <div className="notes-library-card-top">
                      <span className="badge badge-meta">{item.paper_key}</span>
                      <span className="notes-library-date">
                        {new Date(item.updated_at).toLocaleDateString()}
                      </span>
                    </div>
                    <strong>{item.paper_title || `arXiv:${item.paper_key}`}</strong>
                    {item.preview_text && <p>{item.preview_text}</p>}
                    <div className="notes-library-tags">
                      {item.block_count > 0 && (
                        <span>{item.block_count} {item.block_count === 1 ? 'block' : 'blocks'}</span>
                      )}
                      {item.annotation_count > 0 && (
                        <span>{item.annotation_count} highlights</span>
                      )}
                      {item.has_images && <span>Images</span>}
                      {item.has_sketches && <span>Sketch</span>}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <div
          className="notes-editor-scroll"
          onClick={(e) => {
            const target = e.target as HTMLElement;
            if (target.closest('button, input, textarea, select, a, canvas, .notes-paper-banner, .pl-nb-editor')) return;
            const canvas = e.currentTarget.querySelector<HTMLElement>('.pl-nb-canvas');
            if (canvas) {
              canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: e.clientX, clientY: e.clientY }));
            }
          }}
        >
          <div className="notes-paper-banner">
            <div className="notes-paper-banner-copy">
              <span className="badge badge-meta">{activeKey}</span>
              <h3>{activeTitle || `arXiv:${activeKey}`}</h3>
            </div>
            {activeUrl && activeKey !== paperKey && (
              <a
                href={activeUrl}
                target="_blank"
                rel="noreferrer"
                className="btn btn-secondary btn-sm"
                title="Open paper on arXiv"
              >
                <span>Open</span>
                <IconExternalLink size={12} />
              </a>
            )}
          </div>

          {loading ? (
            <p className="description" role="status">
              Opening paper notebook…
            </p>
          ) : (
            <NotionNoteEditor
              blocks={blocks}
              onChange={handleBlocksChange}
              monochromeOnly={true}
              compact={true}
              placeholder="Write notes, type # for heading, - for bullets, [] for todo, / for image or GoodNotes sketch…"
            />
          )}
        </div>
      )}
    </section>
  );
};
