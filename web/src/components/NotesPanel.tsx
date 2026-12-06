import { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  Bold,
  BookOpen,
  Check,
  Copy,
  Download,
  Highlighter,
  LoaderCircle,
  PenTool,
  Pencil,
  Plus,
  Scan,
  StickyNote,
  Trash2,
  Underline,
  X,
} from 'lucide-react';
import {
  ANNOTATION_COLORS,
  MAX_NOTE_LENGTH,
  isSpatialAnnotation,
  type AnnotationColor,
  type AnnotationKind,
  type ResolvedAnnotation,
  type SelectionDraft,
} from '../annotations';
import { useI18n } from '../i18n';
import { deleteNotebook, getNotebook, saveNotebook, type NotebookBlock } from '../notebooks-api';
import { NotionNoteEditor } from '../../../extension/src/sidepanel/notebook/NotionNoteEditor';
import {
  annotationColorToNotebookBg,
  downloadMarkdownFile,
  ensureInitialBlocks,
  exportNotebookToMarkdown,
  extractPureMathClip,
  hasNotebookContent,
  insertClipAfterBlock,
  isOverlayInkBlock,
  notebookMarkdownFilename,
} from '../../../extension/src/sidepanel/notebook/notebook-model';
import '../../../extension/src/sidepanel/notebook/notebook.css';
import { MathText } from './MathText';
import { SelectionToolbar, ZoteroAnnotationBar } from './SelectionToolbar';
import './notes.css';

export { SelectionToolbar, ZoteroAnnotationBar };

export type SaveFeedbackState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'saved' }
  | { status: 'error'; message: string };

interface ColorPickerProps {
  value: AnnotationColor;
  onChange: (color: AnnotationColor) => void;
  label?: string;
}

export function ColorPicker({ value, onChange, label = 'Annotation color' }: ColorPickerProps) {
  const { t } = useI18n();
  return (
    <div className="pl-color-picker" role="group" aria-label={label}>
      {ANNOTATION_COLORS.map((color) => (
        <button
          key={color.id}
          type="button"
          className="pl-color-option"
          aria-label={t(`ann.color.${color.id}`)}
          aria-pressed={value === color.id}
          onClick={() => onChange(color.id)}
        >
          <span className={`pl-color-dot is-${color.id}`} aria-hidden="true" />
        </button>
      ))}
    </div>
  );
}

export interface PendingNoteDraft {
  mode: 'inline' | 'standalone' | 'attach' | 'spatial';
  draft?: SelectionDraft;
  annotationId?: string;
  geometry_json?: string;
  quote?: string;
  color?: AnnotationColor;
}

export interface FigureDropTarget {
  mode: 'before' | 'after' | 'end';
  blockId?: string | null;
}

export interface NotebookInsertRequest {
  id: number;
  quote: string;
  color?: AnnotationColor;
  imageUrl?: string;
  caption?: string;
  insertTarget?: FigureDropTarget;
}

interface NotesPanelProps {
  paperKey?: string;
  paperTitle?: string;
  paperUrl?: string;
  annotations: ResolvedAnnotation[];
  loading: boolean;
  authRequired: boolean;
  errorMessage: string;
  saveFeedback: SaveFeedbackState;
  activeAnnotationId: string | null;
  pendingNote: PendingNoteDraft | null;
  notebookInsertRequest?: NotebookInsertRequest | null;
  figureDragActive?: boolean;
  figureDropOver?: boolean;
  onDismissError: () => void;
  onStartStandaloneNote: () => void;
  onCancelPendingNote: () => void;
  onCreateNote: (body: string, color: AnnotationColor, pending: PendingNoteDraft) => Promise<boolean>;
  onUpdateAnnotation: (
    annotationId: string,
    patch: { body?: string; color?: AnnotationColor },
  ) => Promise<boolean>;
  onDeleteAnnotation: (annotationId: string) => Promise<void>;
  onJumpToAnnotation: (annotationId: string) => void;
  onNotebookDeleted?: () => void;
}

function KindIcon({ kind }: { kind: AnnotationKind }) {
  if (kind === 'note') return <StickyNote size={12} aria-hidden="true" />;
  if (kind === 'highlight') return <Highlighter size={12} aria-hidden="true" />;
  if (kind === 'bold') return <Bold size={12} aria-hidden="true" />;
  if (kind === 'area') return <Scan size={12} aria-hidden="true" />;
  if (kind === 'ink') return <PenTool size={12} aria-hidden="true" />;
  return <Underline size={12} aria-hidden="true" />;
}

export function NotesPanel({
  paperKey,
  paperTitle = '',
  paperUrl = '',
  annotations,
  loading,
  authRequired,
  errorMessage,
  saveFeedback,
  activeAnnotationId,
  pendingNote,
  notebookInsertRequest = null,
  figureDragActive = false,
  figureDropOver = false,
  onDismissError,
  onStartStandaloneNote,
  onCancelPendingNote,
  onCreateNote,
  onUpdateAnnotation,
  onDeleteAnnotation,
  onJumpToAnnotation,
  onNotebookDeleted,
}: NotesPanelProps) {
  const { t } = useI18n();
  const [nbBlocks, setNbBlocks] = useState<NotebookBlock[]>(() => ensureInitialBlocks());
  const nbBlocksRef = useRef<NotebookBlock[]>(nbBlocks);
  const [nbLoading, setNbLoading] = useState(false);
  const [nbSaveState, setNbSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [nbError, setNbError] = useState('');
  const [copiedMd, setCopiedMd] = useState(false);
  const [exportedMd, setExportedMd] = useState(false);
  const [confirmDeleteNb, setConfirmDeleteNb] = useState(false);
  const [deletingNb, setDeletingNb] = useState(false);
  const [focusRequest, setFocusRequest] = useState<{ blockId: string; nonce: number; focus?: boolean } | null>(null);
  const nbTimerRef = useRef<number | null>(null);
  const nbLoadedKeyRef = useRef<string>('');
  const nbReadyKeyRef = useRef<string>('');
  const lastActiveBlockIdRef = useRef<string | null>(null);
  const lastConsumedInsertIdRef = useRef<number>(0);
  const pendingInsertRef = useRef<NotebookInsertRequest | null>(null);
  const scrollPointerDownRef = useRef<{ x: number; y: number; selText: string; activeSel: string } | null>(null);

  const [filter, setFilter] = useState<'all' | 'notes' | 'formatting' | 'spatial'>('all');
  const [composerBody, setComposerBody] = useState('');
  const [composerColor, setComposerColor] = useState<AnnotationColor>('amber');
  const [composerError, setComposerError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editBody, setEditBody] = useState('');
  const [editColor, setEditColor] = useState<AnnotationColor>('amber');
  const [editError, setEditError] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);

  const composerId = useId();
  const editFieldId = useId();
  const composerInputRef = useRef<HTMLTextAreaElement>(null);
  const editInputRef = useRef<HTMLTextAreaElement>(null);

  const hasLatexSyntax = (text: string): boolean =>
    /\$[^$\n]+\$|\$\$[\s\S]+?\$\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]/.test(text);

  const insertLatexSnippet = (
    kind: 'inline' | 'block',
    target: 'composer' | 'edit',
  ) => {
    const refEl = target === 'composer' ? composerInputRef.current : editInputRef.current;
    const currentVal = target === 'composer' ? composerBody : editBody;
    const setter = target === 'composer' ? setComposerBody : setEditBody;
    const placeholder = kind === 'inline' ? 'x^2 + y^2' : '\\sum_{i=1}^{n} x_i';
    const open = kind === 'inline' ? '$' : '$$\n';
    const close = kind === 'inline' ? '$' : '\n$$';

    if (!refEl) {
      setter(`${currentVal}${currentVal ? ' ' : ''}${open}${placeholder}${close}`.slice(0, MAX_NOTE_LENGTH));
      return;
    }

    const start = refEl.selectionStart ?? currentVal.length;
    const end = refEl.selectionEnd ?? currentVal.length;
    const selected = currentVal.slice(start, end) || placeholder;
    const nextVal = `${currentVal.slice(0, start)}${open}${selected}${close}${currentVal.slice(end)}`.slice(
      0,
      MAX_NOTE_LENGTH,
    );
    setter(nextVal);
    window.requestAnimationFrame(() => {
      refEl.focus();
      const cursorStart = start + open.length;
      const cursorEnd = cursorStart + selected.length;
      refEl.setSelectionRange(cursorStart, cursorEnd);
    });
  };

  const kindLabel = (kind: AnnotationKind, hasQuote: boolean): string => {
    if (kind === 'note') return hasQuote ? t('ann.kind.noteInline') : t('ann.kind.notePage');
    if (kind === 'highlight') return t('ann.kind.highlight');
    if (kind === 'bold') return t('ann.kind.bold');
    if (kind === 'area') return t('ann.kind.area');
    if (kind === 'ink') return t('ann.kind.ink');
    return t('ann.kind.underline');
  };

  const persistNotebookNow = useCallback(
    async (nextBlocks: NotebookBlock[]) => {
      if (!paperKey || authRequired) return;
      setNbSaveState('saving');
      setNbError('');
      try {
        await saveNotebook(paperKey, {
          paper_title: paperTitle,
          canonical_url: paperUrl,
          blocks: nextBlocks,
        });
        setNbSaveState('saved');
      } catch (cause) {
        setNbSaveState('error');
        setNbError(cause instanceof Error ? cause.message : 'Could not save notebook.');
      }
    },
    [paperKey, paperTitle, paperUrl, authRequired]
  );

  const commitClipIntoNotebook = useCallback(
    (
      baseBlocks: NotebookBlock[],
      snippet: string,
      color?: AnnotationColor,
      nonce?: number,
      saveImmediately = true,
      media?: { imageUrl?: string; caption?: string; insertTarget?: FigureDropTarget },
    ) => {
      const formatted = snippet.trim();
      if (!formatted && !media?.imageUrl) return baseBlocks;
      const pureMath = media?.imageUrl ? null : extractPureMathClip(formatted);
      const inserted = (() => {
        if (media?.imageUrl) {
          const target = media.insertTarget;
          const visibleBlocks = baseBlocks.filter((b) => !isOverlayInkBlock(b));
          const lastVisible = visibleBlocks[visibleBlocks.length - 1] ?? null;
          let targetBlockId: string | null = lastActiveBlockIdRef.current;
          let insertBefore = false;

          if (target?.mode === 'before' && target.blockId) {
            targetBlockId = target.blockId;
            insertBefore = true;
          } else if (target?.mode === 'after' && target.blockId) {
            const targetBlock = visibleBlocks.find((b) => b.id === target.blockId);
            if (
              targetBlock &&
              lastVisible?.id === targetBlock.id &&
              targetBlock.type === 'paragraph' &&
              !targetBlock.text.trim()
            ) {
              targetBlockId = targetBlock.id;
              insertBefore = true;
            } else {
              targetBlockId = target.blockId;
            }
          } else if (target?.mode === 'end') {
            if (lastVisible && lastVisible.type === 'paragraph' && !lastVisible.text.trim()) {
              targetBlockId = lastVisible.id;
              insertBefore = true;
            } else {
              targetBlockId = lastVisible?.id ?? null;
            }
          }

          return insertClipAfterBlock(baseBlocks, targetBlockId, formatted, {
            blockType: 'image',
            imageUrl: media.imageUrl,
            caption: media.caption ?? formatted,
            addTrailingParagraph: true,
            insertBefore,
          });
        }
        if (pureMath !== null) {
          return insertClipAfterBlock(baseBlocks, lastActiveBlockIdRef.current, pureMath, {
            blockType: 'math',
            bgColor: annotationColorToNotebookBg(color),
            addTrailingParagraph: true,
          });
        }
        return insertClipAfterBlock(baseBlocks, lastActiveBlockIdRef.current, `“${formatted}”`, {
          asQuote: true,
          bgColor: annotationColorToNotebookBg(color),
          addTrailingParagraph: true,
        });
      })();
      nbBlocksRef.current = inserted.blocks;
      setNbBlocks(inserted.blocks);
      lastActiveBlockIdRef.current = inserted.focusBlockId;
      setFocusRequest({ blockId: inserted.focusBlockId, nonce: nonce ?? Date.now(), focus: false });
      if (saveImmediately) {
        if (nbTimerRef.current !== null) window.clearTimeout(nbTimerRef.current);
        void persistNotebookNow(inserted.blocks);
      }
      return inserted.blocks;
    },
    [persistNotebookNow]
  );

  useEffect(() => {
    if (!paperKey || authRequired) return;
    const ctrl = new AbortController();
    if (nbLoadedKeyRef.current !== paperKey) {
      lastActiveBlockIdRef.current = null;
    }
    nbLoadedKeyRef.current = paperKey;
    nbReadyKeyRef.current = '';
    setNbLoading(true);
    setNbError('');
    void getNotebook(paperKey, ctrl.signal)
      .then((doc) => {
        if (ctrl.signal.aborted || nbLoadedKeyRef.current !== paperKey) return;
        const loaded = ensureInitialBlocks(doc.blocks);
        nbReadyKeyRef.current = paperKey;
        nbBlocksRef.current = loaded;
        setNbBlocks(loaded);
        const queued = pendingInsertRef.current;
        if (queued && queued.id > lastConsumedInsertIdRef.current) {
          lastConsumedInsertIdRef.current = queued.id;
          pendingInsertRef.current = null;
          const trimmed = queued.quote.trim();
          if (trimmed || queued.imageUrl) {
            commitClipIntoNotebook(loaded, trimmed, queued.color, queued.id, true, {
              imageUrl: queued.imageUrl,
              caption: queued.caption,
              insertTarget: queued.insertTarget,
            });
          }
        }
      })
      .catch((cause) => {
        if (ctrl.signal.aborted) return;
        setNbError(cause instanceof Error ? cause.message : 'Could not load notebook.');
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setNbLoading(false);
      });
    return () => ctrl.abort();
  }, [paperKey, authRequired, commitClipIntoNotebook]);

  useEffect(() => {
    if (!notebookInsertRequest || notebookInsertRequest.id <= lastConsumedInsertIdRef.current) {
      return;
    }
    if (nbReadyKeyRef.current === paperKey && !nbLoading) {
      lastConsumedInsertIdRef.current = notebookInsertRequest.id;
      pendingInsertRef.current = null;
      const trimmed = notebookInsertRequest.quote.trim();
      if (trimmed || notebookInsertRequest.imageUrl) {
        commitClipIntoNotebook(
          nbBlocksRef.current,
          trimmed,
          notebookInsertRequest.color,
          notebookInsertRequest.id,
          true,
          {
            imageUrl: notebookInsertRequest.imageUrl,
            caption: notebookInsertRequest.caption,
            insertTarget: notebookInsertRequest.insertTarget,
          },
        );
      }
    } else {
      pendingInsertRef.current = notebookInsertRequest;
    }
  }, [notebookInsertRequest, paperKey, nbLoading, commitClipIntoNotebook]);

  useEffect(() => {
    return () => {
      if (nbTimerRef.current !== null) window.clearTimeout(nbTimerRef.current);
    };
  }, []);

  const handleNotebookChange = (nextBlocks: NotebookBlock[]) => {
    nbBlocksRef.current = nextBlocks;
    setNbBlocks(nextBlocks);
    setNbSaveState('saving');
    if (nbTimerRef.current !== null) window.clearTimeout(nbTimerRef.current);
    nbTimerRef.current = window.setTimeout(() => {
      void persistNotebookNow(nextBlocks);
    }, 650);
  };

  const buildFullMarkdown = () => {
    if (!paperKey) return '';
    return exportNotebookToMarkdown({
      paper_key: paperKey,
      paper_title: paperTitle || `arXiv:${paperKey}`,
      canonical_url: paperUrl || `https://arxiv.org/html/${paperKey}`,
      blocks: nbBlocksRef.current,
      annotations,
    });
  };

  const handleExportMarkdownFile = () => {
    if (!paperKey) return;
    const md = buildFullMarkdown();
    if (downloadMarkdownFile(notebookMarkdownFilename(paperTitle, paperKey), md)) {
      setExportedMd(true);
      window.setTimeout(() => setExportedMd(false), 2000);
    }
  };

  const handleCopyMarkdown = async () => {
    if (!paperKey) return;
    const md = buildFullMarkdown();
    try {
      await navigator.clipboard.writeText(md);
      setCopiedMd(true);
      window.setTimeout(() => setCopiedMd(false), 2000);
    } catch {
      // ignore
    }
  };

  const handleDeleteNotebook = async () => {
    if (!paperKey || deletingNb) return;
    setDeletingNb(true);
    setNbError('');
    if (nbTimerRef.current !== null) {
      window.clearTimeout(nbTimerRef.current);
      nbTimerRef.current = null;
    }
    try {
      await deleteNotebook(paperKey);
      const reset = ensureInitialBlocks();
      nbBlocksRef.current = reset;
      setNbBlocks(reset);
      setConfirmDeleteNb(false);
      setNbSaveState('idle');
      onNotebookDeleted?.();
    } catch (cause) {
      setNbError(cause instanceof Error ? cause.message : t('nb.errDeleteDoc'));
    } finally {
      setDeletingNb(false);
    }
  };

  useEffect(() => {
    if (pendingNote) {
      setComposerBody('');
      if (pendingNote.color) setComposerColor(pendingNote.color);
      setComposerError('');
      window.requestAnimationFrame(() => composerInputRef.current?.focus());
    }
  }, [pendingNote]);

  const visibleAnnotations = annotations.filter(
    (ann) => ann.kind === 'note' || Boolean(ann.body.trim()),
  );

  const filtered = visibleAnnotations.filter((ann) => {
    if (filter === 'notes') return ann.kind === 'note' || Boolean(ann.body.trim());
    if (filter === 'formatting') return ann.kind === 'highlight' || ann.kind === 'underline' || ann.kind === 'bold';
    if (filter === 'spatial') return isSpatialAnnotation(ann);
    return true;
  });

  const submitNewNote = async () => {
    if (!pendingNote) return;
    const trimmed = composerBody.trim();
    if (!trimmed) {
      setComposerError('Write a short note before saving.');
      return;
    }
    setSubmitting(true);
    setComposerError('');
    const ok =
      pendingNote.mode === 'attach' && pendingNote.annotationId
        ? await onUpdateAnnotation(pendingNote.annotationId, {
            body: trimmed,
            color: composerColor,
          })
        : await onCreateNote(trimmed, composerColor, pendingNote);
    setSubmitting(false);
    if (ok) {
      setComposerBody('');
      if (pendingNote.mode === 'attach') {
        onCancelPendingNote();
      }
    }
  };

  const beginEdit = (ann: ResolvedAnnotation) => {
    setEditingId(ann.annotation_id);
    setEditBody(ann.body);
    setEditColor(ann.color);
    setEditError('');
  };

  const submitEdit = async (ann: ResolvedAnnotation) => {
    const trimmed = editBody.trim();
    if (ann.kind === 'note' && !trimmed) {
      setEditError('A note cannot be empty.');
      return;
    }
    setBusyId(ann.annotation_id);
    setEditError('');
    const ok = await onUpdateAnnotation(ann.annotation_id, {
      body: trimmed,
      color: editColor,
    });
    setBusyId(null);
    if (ok) {
      setEditingId(null);
    }
  };

  const handleDelete = async (annotationId: string) => {
    setBusyId(annotationId);
    await onDeleteAnnotation(annotationId);
    setBusyId(null);
    if (editingId === annotationId) {
      setEditingId(null);
    }
  };

  return (
    <div
      className={`pl-notes-panel ${figureDragActive ? 'is-figure-drop-ready' : ''} ${figureDropOver ? 'is-figure-drop-over' : ''}`}
      aria-label={t('ann.notesTitle')}
    >
      <header className="pl-notes-header">
        <div>
          <h2>{paperKey ? t('ann.nbTab') : t('ann.notesTitle')}</h2>
          <p className="pl-notes-subtitle">
            {paperKey
              ? t('ann.nbSub')
              : visibleAnnotations.length === 0
                ? t('ann.privateSub')
                : t('ann.savedItems', { count: visibleAnnotations.length })}
          </p>
        </div>
        <div className="pl-notes-header-actions">
          {(paperKey ? nbSaveState : saveFeedback.status) === 'saving' && (
            <span className="pl-save-status" role="status" aria-live="polite">
              <LoaderCircle className="pl-spin" size={12} aria-hidden="true" />
              <span>{t('ann.saving')}</span>
            </span>
          )}
          {(paperKey ? nbSaveState : saveFeedback.status) === 'saved' && (
            <span className="pl-save-status is-saved" role="status" aria-live="polite">
              <Check size={12} aria-hidden="true" />
              <span>{t('ann.saved')}</span>
            </span>
          )}
          {(paperKey ? nbSaveState : saveFeedback.status) === 'error' && (
            <span className="pl-save-status is-error" role="status" aria-live="polite">
              <span>{t('ann.notSaved')}</span>
            </span>
          )}
          {paperKey && (hasNotebookContent(nbBlocks) || annotations.some((a) => Boolean(a.body?.trim() || a.quote?.trim()))) ? (
            <>
              <button
                type="button"
                className="pl-note-btn-secondary pl-note-header-action"
                onClick={handleExportMarkdownFile}
                title={t('nb.exportMd')}
              >
                {exportedMd ? <Check size={12} aria-hidden="true" /> : <Download size={12} aria-hidden="true" />}
                <span>{exportedMd ? t('nb.exportedMd') : t('nb.exportMd')}</span>
              </button>
              <button
                type="button"
                className="pl-note-btn-secondary pl-note-header-action"
                onClick={() => void handleCopyMarkdown()}
                aria-label={t('nb.copyMdAria')}
                title={t('nb.copyMdAria')}
              >
                {copiedMd ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
              </button>
              {confirmDeleteNb ? (
                <div className="pl-note-confirm-delete">
                  <button
                    type="button"
                    className="pl-note-btn-secondary pl-note-header-action"
                    disabled={deletingNb}
                    onClick={() => setConfirmDeleteNb(false)}
                  >
                    {t('nb.cancel')}
                  </button>
                  <button
                    type="button"
                    className="pl-note-btn-danger pl-note-header-action"
                    disabled={deletingNb}
                    onClick={() => void handleDeleteNotebook()}
                  >
                    {t('nb.deleteNotebook')}
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="pl-note-btn-secondary pl-note-header-action"
                  aria-label={t('nb.deleteAria')}
                  title={t('nb.deleteAria')}
                  onClick={() => setConfirmDeleteNb(true)}
                >
                  <Trash2 size={12} aria-hidden="true" />
                </button>
              )}
            </>
          ) : null}
          {!paperKey && (
            <button
              type="button"
              className="pl-notes-add-btn"
              disabled={authRequired || submitting}
              onClick={onStartStandaloneNote}
            >
              <Plus size={14} aria-hidden="true" />
              <span>{t('ann.pageNote')}</span>
            </button>
          )}
        </div>
      </header>

      {paperKey ? (
        <div
          className={`pl-notes-scroll ${figureDragActive ? 'is-figure-drop-ready' : ''} ${figureDropOver ? 'is-figure-drop-over' : ''}`}
          onMouseDown={(e) => {
            const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
            const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
            const activeSel =
              (activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement) &&
              activeEl.selectionStart !== null &&
              activeEl.selectionEnd !== null
                ? `${activeEl.selectionStart}:${activeEl.selectionEnd}`
                : '';
            scrollPointerDownRef.current = {
              x: e.clientX,
              y: e.clientY,
              selText: sel && !sel.isCollapsed ? sel.toString() : '',
              activeSel,
            };
          }}
          onClick={(e) => {
            const start = scrollPointerDownRef.current;
            scrollPointerDownRef.current = null;
            if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4) return;
            const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
            const selText = sel && !sel.isCollapsed ? sel.toString() : '';
            if (selText.length > 0 && (!start || selText !== start.selText)) return;
            const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
            if (
              (activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement) &&
              activeEl.selectionStart !== null &&
              activeEl.selectionEnd !== null &&
              activeEl.selectionStart !== activeEl.selectionEnd
            ) {
              const activeSel = `${activeEl.selectionStart}:${activeEl.selectionEnd}`;
              if (!start || activeSel !== start.activeSel) return;
            }
            const target = e.target as HTMLElement;
            if (target.closest('button, input, textarea, select, a, canvas, form, .pl-nb-editor')) return;
            const canvas = e.currentTarget.querySelector<HTMLElement>('.pl-nb-canvas');
            if (canvas) {
              canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: e.clientX, clientY: e.clientY }));
            }
          }}
        >
          {figureDropOver && (
            <div className="pl-notes-drop-banner" aria-live="polite">
              <span>{t('ann.dropFigureHere')}</span>
            </div>
          )}
          {authRequired && (
            <div className="pl-notes-banner is-auth" role="status">
              <span>{t('ann.signInPrompt')}</span>
            </div>
          )}
          {nbError && (
            <div className="pl-notes-banner is-error" role="alert">
              <span>{nbError}</span>
              <button type="button" aria-label={t('ann.closeErrAria')} onClick={() => setNbError('')}>
                <X size={14} aria-hidden="true" />
              </button>
            </div>
          )}
          {pendingNote && (
            <form
              className="pl-note-composer"
              onSubmit={(event) => {
                event.preventDefault();
                void submitNewNote();
              }}
            >
              <div className="pl-note-composer-head">
                <span>
                  {pendingNote.mode === 'inline' || pendingNote.mode === 'attach'
                    ? t('ann.noteSelectedPassage')
                    : pendingNote.mode === 'spatial'
                      ? t('ann.marginNote')
                      : t('ann.newPageNote')}
                </span>
                <button
                  type="button"
                  className="pl-note-icon-btn"
                  aria-label={t('ann.cancelNewAria')}
                  onClick={onCancelPendingNote}
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </div>
              <textarea
                ref={composerInputRef}
                id={composerId}
                className="pl-note-textarea"
                placeholder={t('ann.notePlaceholder')}
                value={composerBody}
                maxLength={MAX_NOTE_LENGTH}
                onChange={(event) => {
                  setComposerBody(event.target.value);
                  if (composerError) setComposerError('');
                }}
              />
              {composerError && <p className="pl-note-validation">{composerError}</p>}
              <div className="pl-note-composer-foot">
                <ColorPicker value={composerColor} onChange={setComposerColor} />
                <div className="pl-note-actions-row">
                  <button
                    type="button"
                    className="pl-note-btn-secondary"
                    onClick={onCancelPendingNote}
                  >
                    {t('ann.cancel')}
                  </button>
                  <button
                    type="submit"
                    className="pl-note-btn-primary"
                    disabled={submitting}
                  >
                    {t('ann.saveNote')}
                  </button>
                </div>
              </div>
            </form>
          )}
          {nbLoading ? (
            <div className="pl-researching" role="status">
              <LoaderCircle className="pl-spin" size={16} aria-hidden="true" />
              <span>{t('ann.nbOpening')}</span>
            </div>
          ) : (
            <NotionNoteEditor
              blocks={nbBlocks}
              onChange={handleNotebookChange}
              onActiveBlockChange={(id) => {
                if (id) lastActiveBlockIdRef.current = id;
              }}
              focusRequest={focusRequest}
              placeholder={t('nb.ed.placeholderReader')}
              labels={{
                toolbarAria: t('nb.ed.toolbarAria'),
                blocksAria: t('nb.ed.blocksAria'),
                clickAnywhereHint: t('nb.clickAnywhere'),
              }}
            />
          )}
        </div>
      ) : (
        <>
          {visibleAnnotations.length > 0 && (
        <div className="pl-notes-filters" role="group" aria-label="Filter annotations">
          {(
            [
              ['all', t('ann.filter.all')],
              ['notes', t('ann.filter.notes')],
              ['formatting', t('ann.filter.formatting')],
              ['spatial', t('ann.filter.spatial')],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className="pl-notes-filter"
              aria-pressed={filter === id}
              onClick={() => setFilter(id)}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      <div className="pl-notes-scroll">
        {authRequired && (
          <div className="pl-notes-banner is-auth" role="status">
            <span>{t('ann.signInPrompt')}</span>
          </div>
        )}

        {errorMessage && (
          <div className="pl-notes-banner is-error" role="alert">
            <span>{errorMessage}</span>
            <button type="button" aria-label="Dismiss error message" onClick={onDismissError}>
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        )}

        {pendingNote && (
          <form
            className="pl-note-composer"
            onSubmit={(event) => {
              event.preventDefault();
              void submitNewNote();
            }}
          >
            <div className="pl-note-composer-head">
              <span>
                {pendingNote.mode === 'inline' || pendingNote.mode === 'attach'
                  ? 'Note on selected passage'
                  : pendingNote.mode === 'spatial'
                    ? 'Margin note on paper'
                    : 'New page note'}
              </span>
              <button
                type="button"
                className="pl-note-icon-btn"
                aria-label="Cancel new note"
                onClick={onCancelPendingNote}
              >
                <X size={14} aria-hidden="true" />
              </button>
            </div>
            {(pendingNote.mode === 'inline' && pendingNote.draft) || (pendingNote.mode === 'attach' && pendingNote.quote) ? (
              <blockquote className={`pl-note-quote is-${composerColor}`}>
                <MathText text={pendingNote.mode === 'inline' ? (pendingNote.draft?.readableQuote || pendingNote.draft?.selector.quote || '') : (pendingNote.quote || '')} />
              </blockquote>
            ) : null}
            <div className="pl-note-label-row">
              <label className="pl-note-field-label" htmlFor={composerId}>
                {t('ann.writeNote')}
              </label>
              <div className="pl-note-latex-tools" role="group" aria-label="Insert LaTeX formula">
                <button
                  type="button"
                  className="pl-note-latex-btn"
                  title="Insert inline LaTeX ($...$)"
                  onClick={() => insertLatexSnippet('inline', 'composer')}
                >
                  $x$
                </button>
                <button
                  type="button"
                  className="pl-note-latex-btn"
                  title="Insert block LaTeX ($$...$$)"
                  onClick={() => insertLatexSnippet('block', 'composer')}
                >
                  $$x$$
                </button>
              </div>
            </div>
            <textarea
              ref={composerInputRef}
              id={composerId}
              className="pl-note-textarea"
              value={composerBody}
              maxLength={MAX_NOTE_LENGTH}
              placeholder={`${t('ann.notePlaceholder')} (LaTeX: $...$)`}
              disabled={submitting}
              onChange={(event) => {
                setComposerBody(event.target.value);
                if (composerError) setComposerError('');
              }}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
                  event.preventDefault();
                  void submitNewNote();
                } else if (event.key === 'Escape') {
                  event.preventDefault();
                  onCancelPendingNote();
                }
              }}
            />
            {hasLatexSyntax(composerBody) && (
              <div className="pl-note-math-preview" aria-label="LaTeX preview">
                <span className="pl-note-math-preview-label">Preview</span>
                <div className="pl-note-body">
                  <MathText text={composerBody} />
                </div>
              </div>
            )}
            {composerError && (
              <p className="pl-note-validation" role="alert">
                {composerError}
              </p>
            )}
            <div className="pl-note-composer-foot">
              <ColorPicker
                value={composerColor}
                onChange={setComposerColor}
                label="Choose note color"
              />
              <div className="pl-note-actions-row">
                <button
                  type="button"
                  className="pl-note-btn-secondary"
                  disabled={submitting}
                  onClick={onCancelPendingNote}
                >
                  {t('ann.cancel')}
                </button>
                <button type="submit" className="pl-note-btn-primary" disabled={submitting}>
                  {submitting ? t('ann.saving') : t('ann.saveNote')}
                </button>
              </div>
            </div>
          </form>
        )}

        {loading ? (
          <div className="pl-researching" role="status">
            <LoaderCircle className="pl-spin" size={16} aria-hidden="true" />
            <span>{t('ann.saving')}</span>
          </div>
        ) : filtered.length === 0 && !pendingNote ? (
          <div className="pl-notes-empty">
            <div className="pl-notes-empty-icon" aria-hidden="true">
              <StickyNote size={24} strokeWidth={1.5} />
            </div>
            <h3>
              {visibleAnnotations.length === 0 ? t('ann.emptyTitle') : t('ann.emptyFiltered')}
            </h3>
            <p>
              {visibleAnnotations.length === 0
                ? t('ann.emptySub')
                : t('ann.emptyFilteredSub')}
            </p>
          </div>
        ) : (
          filtered.map((ann) => {
            const isEditing = editingId === ann.annotation_id;
            const isBusy = busyId === ann.annotation_id;
            const isActive = activeAnnotationId === ann.annotation_id;
            const hasQuote = Boolean(ann.quote);

            return (
              <article
                key={ann.annotation_id}
                className={`pl-note-card ${isActive ? 'is-active' : ''}`}
                aria-label={kindLabel(ann.kind, hasQuote)}
              >
                <div className="pl-note-card-head">
                  <span className="pl-note-kind">
                    <span className={`pl-color-dot is-${ann.color}`} aria-hidden="true" />
                    <KindIcon kind={ann.kind} />
                    <span>{kindLabel(ann.kind, hasQuote)}</span>
                  </span>
                  <div className="pl-note-card-controls">
                    <button
                      type="button"
                      className="pl-note-icon-btn"
                      disabled={isBusy}
                      aria-label={ann.body ? 'Edit note or color' : 'Add note or change color'}
                      title={ann.body ? 'Edit' : 'Add note / color'}
                      onClick={() => (isEditing ? setEditingId(null) : beginEdit(ann))}
                    >
                      <Pencil size={13} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="pl-note-icon-btn is-danger"
                      disabled={isBusy}
                      aria-label={`Delete ${kindLabel(ann.kind, hasQuote).toLowerCase()}`}
                      title="Delete"
                      onClick={() => void handleDelete(ann.annotation_id)}
                    >
                      <Trash2 size={13} aria-hidden="true" />
                    </button>
                  </div>
                </div>

                {hasQuote && (
                  <blockquote className={`pl-note-quote is-${ann.color}`}>
                    <MathText text={ann.quote} />
                  </blockquote>
                )}

                {hasQuote && !ann.anchored && (
                  <div className="pl-note-unanchored" role="note">
                    Could not match this exact passage in the current view. Your saved note is preserved.
                  </div>
                )}

                {isEditing ? (
                  <form
                    className="pl-note-composer"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void submitEdit(ann);
                    }}
                  >
                    <div className="pl-note-label-row">
                      <label className="pl-note-field-label" htmlFor={`${editFieldId}-${ann.annotation_id}`}>
                        {ann.kind === 'note' ? 'Edit note' : 'Attached note (optional)'}
                      </label>
                      <div className="pl-note-latex-tools" role="group" aria-label="Insert LaTeX formula">
                        <button
                          type="button"
                          className="pl-note-latex-btn"
                          title="Insert inline LaTeX ($...$)"
                          onClick={() => insertLatexSnippet('inline', 'edit')}
                        >
                          $x$
                        </button>
                        <button
                          type="button"
                          className="pl-note-latex-btn"
                          title="Insert block LaTeX ($$...$$)"
                          onClick={() => insertLatexSnippet('block', 'edit')}
                        >
                          $$x$$
                        </button>
                      </div>
                    </div>
                    <textarea
                      ref={editInputRef}
                      id={`${editFieldId}-${ann.annotation_id}`}
                      className="pl-note-textarea"
                      value={editBody}
                      maxLength={MAX_NOTE_LENGTH}
                      disabled={isBusy}
                      onChange={(event) => {
                        setEditBody(event.target.value);
                        if (editError) setEditError('');
                      }}
                      onKeyDown={(event) => {
                        if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
                          event.preventDefault();
                          void submitEdit(ann);
                        } else if (event.key === 'Escape') {
                          event.preventDefault();
                          setEditingId(null);
                        }
                      }}
                    />
                    {hasLatexSyntax(editBody) && (
                      <div className="pl-note-math-preview" aria-label="LaTeX preview">
                        <span className="pl-note-math-preview-label">Preview</span>
                        <div className="pl-note-body">
                          <MathText text={editBody} />
                        </div>
                      </div>
                    )}
                    {editError && (
                      <p className="pl-note-validation" role="alert">
                        {editError}
                      </p>
                    )}
                    <div className="pl-note-composer-foot">
                      <ColorPicker value={editColor} onChange={setEditColor} />
                      <div className="pl-note-actions-row">
                        <button
                          type="button"
                          className="pl-note-btn-secondary"
                          disabled={isBusy}
                          onClick={() => setEditingId(null)}
                        >
                          Cancel
                        </button>
                        <button type="submit" className="pl-note-btn-primary" disabled={isBusy}>
                          {isBusy ? 'Saving…' : 'Save'}
                        </button>
                      </div>
                    </div>
                  </form>
                ) : (
                  ann.body && (
                    <div className="pl-note-body">
                      <MathText text={ann.body} />
                    </div>
                  )
                )}

                <div className="pl-note-card-foot">
                  <span>{new Date(ann.updated_at).toLocaleDateString()}</span>
                  <div className="pl-note-foot-actions">
                    {(hasQuote || isSpatialAnnotation(ann)) && ann.anchored && (
                      <button
                        type="button"
                        className="pl-note-jump"
                        onClick={() => onJumpToAnnotation(ann.annotation_id)}
                      >
                        <BookOpen size={12} aria-hidden="true" />
                        <span>{t('ann.jumpTo')}</span>
                      </button>
                    )}
                  </div>
                </div>
              </article>
            );
          })
        )}
      </div>
        </>
      )}
    </div>
  );
}
