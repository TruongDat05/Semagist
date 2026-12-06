import { useEffect, useMemo, useRef, useState } from 'react';
import { History, MessageSquare, Search, Trash2 } from 'lucide-react';
import { fetchPaperById } from '../api';
import { useI18n } from '../i18n';
import {
  clearCachedConversationState,
  deleteConversation,
  fetchConversations,
  type ConversationSummary,
} from '../reader-api';
import type { Paper } from '../types';

export function HistoryView({ onOpenConversation, onBrowseDiscover, onConversationDeleted }: {
  onOpenConversation: (paper: Paper, chatId: string) => void;
  onBrowseDiscover: () => void;
  onConversationDeleted?: (chatId: string) => void;
}) {
  const { t } = useI18n();
  const [rows, setRows] = useState<ConversationSummary[]>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [errorSource, setErrorSource] = useState<'load' | 'action'>('load');
  const [statusMessage, setStatusMessage] = useState('');
  const [opening, setOpening] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const openRequest = useRef<AbortController | null>(null);
  const deleteRequest = useRef<AbortController | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const cancelButtonRef = useRef<HTMLButtonElement | null>(null);
  const deleteButtonRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      openRequest.current?.abort();
      deleteRequest.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (confirmDeleteId) {
      cancelButtonRef.current?.focus();
    }
  }, [confirmDeleteId]);

  useEffect(() => {
    const abort = new AbortController();
    setLoading(true); setError(''); setErrorSource('load');
    void (async () => {
      try {
        const items = await fetchConversations(abort.signal);
        if (!abort.signal.aborted) setRows(items);
      } catch (cause) {
        if (!abort.signal.aborted) {
          setErrorSource('load');
          setError(cause instanceof Error ? cause.message : t('history.loadError'));
        }
      } finally { if (!abort.signal.aborted) setLoading(false); }
    })();
    return () => abort.abort();
  }, [revision, t]);

  const filtered = useMemo(() => rows.filter(row => `${row.title} ${row.paper_title}`.toLowerCase().includes(query.toLowerCase())), [rows, query]);

  const open = async (row: ConversationSummary) => {
    if (deletingId !== null) return;
    openRequest.current?.abort();
    const controller = new AbortController();
    openRequest.current = controller;
    setOpening(row.chat_id); setError(''); setErrorSource('action');
    try {
      const id = row.canonical_url.match(/arxiv\.org\/(?:html|abs)\/([^?#]+)/)?.[1] || row.arxiv_id;
      if (!id) throw new Error(t('history.noEdition'));
      const paper = await fetchPaperById(id, controller.signal);
      controller.signal.throwIfAborted();
      onOpenConversation(paper, row.chat_id);
    } catch (cause) {
      if (!controller.signal.aborted) {
        setErrorSource('action');
        setError(cause instanceof Error ? cause.message : t('history.reopenError'));
      }
    } finally { if (!controller.signal.aborted) setOpening(null); }
  };

  const handleDelete = async (row: ConversationSummary) => {
    if (deletingId !== null || opening !== null) return;
    deleteRequest.current?.abort();
    const controller = new AbortController();
    deleteRequest.current = controller;
    const title = row.title || t('history.untitled');
    setDeletingId(row.chat_id);
    setError('');
    setErrorSource('action');
    setStatusMessage('');
    try {
      await deleteConversation(row.chat_id, controller.signal);
      if (controller.signal.aborted || !mountedRef.current) return;
      clearCachedConversationState(row.chat_id);
      onConversationDeleted?.(row.chat_id);
      setRows(previous => previous.filter(item => item.chat_id !== row.chat_id));
      setConfirmDeleteId(null);
      setStatusMessage(t('history.deletedNotice', { title }));
      requestAnimationFrame(() => headingRef.current?.focus({ preventScroll: true }));
    } catch (cause) {
      if (controller.signal.aborted || !mountedRef.current) return;
      const status = (cause as { status?: number } | null)?.status;
      setErrorSource('action');
      if (status === 409) {
        setError(
          cause instanceof Error && cause.message && !cause.message.startsWith('Request failed')
            ? cause.message
            : t('history.activeChatDeleteError'),
        );
      } else {
        setError(cause instanceof Error ? cause.message : t('history.deleteError'));
      }
    } finally {
      if (!controller.signal.aborted && mountedRef.current) {
        setDeletingId(null);
      }
    }
  };

  return <section className="research-history" aria-labelledby="history-title">
    <div className="research-history-heading"><div><p className="eyebrow">{t('workspace.historyEyebrow')}</p>
      <h1 id="history-title" ref={headingRef} tabIndex={-1}>{t('nav.conversations')}</h1><p>{t('workspace.historySub')}</p></div>
      <label className="research-history-search"><Search size={17} aria-hidden="true" /><span className="sr-only">{t('workspace.searchConvPlaceholder')}</span>
        <input type="search" placeholder={t('workspace.searchConvPlaceholder')} value={query} onChange={event => setQuery(event.target.value)} /></label>
    </div>
    <p className="sr-only" role="status" aria-live="polite">{statusMessage}</p>
    {error && <p className="warnings-banner" role="alert">{error} <button type="button" className="text-btn" onClick={() => { setError(''); if (errorSource === 'load') setRevision(value => value + 1); }}>{errorSource === 'load' ? t('usage.retry') : t('intro.dismissTitle')}</button></p>}
    {loading ? <p role="status">{t('reader.restoringChat')}</p> : filtered.length ? <div className="research-history-list">
      {filtered.map(row => {
        const title = row.title || t('history.untitled');
        const isConfirming = confirmDeleteId === row.chat_id;
        const isDeletingRow = deletingId === row.chat_id;
        return <div key={row.chat_id} className={`research-history-item${isDeletingRow ? ' is-deleting' : ''}`}>
          <button
            type="button"
            className="research-history-row"
            disabled={opening !== null || deletingId !== null}
            onClick={() => void open(row)}
          >
            <MessageSquare size={19} aria-hidden="true" />
            <span><strong>{title}</strong><span>{row.paper_title}</span></span>
            <span className="research-history-meta">{opening === row.chat_id ? '…' : t('history.turnsCount', { count: row.turns, unit: row.turns === 1 ? t('history.questionSingular') : t('history.questionPlural') })}</span>
          </button>
          <div className="research-history-actions">
            {isConfirming ? (
              <div
                className="research-history-confirm"
                role="group"
                aria-label={t('history.confirmDeleteAria', { title })}
                onKeyDown={(event) => {
                  if (event.key === 'Escape' && !isDeletingRow) {
                    event.preventDefault();
                    setConfirmDeleteId(null);
                    requestAnimationFrame(() => deleteButtonRefs.current.get(row.chat_id)?.focus());
                  }
                }}
              >
                <span className="research-history-confirm-note">{t('history.confirmDeleteLabel')}</span>
                <button
                  ref={cancelButtonRef}
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={isDeletingRow}
                  onClick={() => {
                    setConfirmDeleteId(null);
                    requestAnimationFrame(() => deleteButtonRefs.current.get(row.chat_id)?.focus());
                  }}
                >
                  {t('ann.cancel')}
                </button>
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  disabled={isDeletingRow}
                  aria-busy={isDeletingRow || undefined}
                  onClick={() => void handleDelete(row)}
                >
                  {isDeletingRow ? t('history.deleting') : t('history.confirmDeleteBtn')}
                </button>
              </div>
            ) : (
              <button
                ref={(el) => {
                  if (el) deleteButtonRefs.current.set(row.chat_id, el);
                  else deleteButtonRefs.current.delete(row.chat_id);
                }}
                type="button"
                className="btn btn-secondary btn-sm research-history-delete-btn"
                disabled={opening !== null || deletingId !== null}
                aria-label={t('history.deleteAria', { title })}
                onClick={() => {
                  setError('');
                  setStatusMessage('');
                  setConfirmDeleteId(row.chat_id);
                }}
              >
                <Trash2 size={14} aria-hidden="true" />
                <span>{t('ann.deleteBtn')}</span>
              </button>
            )}
          </div>
        </div>;
      })}
    </div> : <div className="state-card"><History size={30} aria-hidden="true" /><h2>{query ? t('workspace.noResults') : t('workspace.historyEmpty')}</h2>
      <p>{query ? '' : t('workspace.historyEmptySub')}</p>
      {!query && <button type="button" className="btn btn-primary" onClick={onBrowseDiscover}>{t('reader.discoverPapers')}</button>}
    </div>}
  </section>;
}
