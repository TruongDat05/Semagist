import { useEffect, useRef, useState } from 'react';
import {
  Bold,
  ChevronDown,
  Eraser,
  Highlighter,
  MessageSquarePlus,
  MousePointer2,
  PenTool,
  RotateCcw,
  Scan,
  Underline,
  X,
} from 'lucide-react';
import {
  ANNOTATION_COLORS,
  type AnnotationColor,
  type AnnotationTool,
  type SelectionDraft,
} from '../annotations';
import { useI18n } from '../i18n';
import './notes.css';

export interface SelectionToolbarProps {
  draft: SelectionDraft;
  busy: boolean;
  activeColor?: AnnotationColor;
  activeTool?: AnnotationTool;
  onFormat: (kind: 'highlight' | 'bold' | 'underline', color: AnnotationColor) => void;
  onAttachNote: () => void;
  onDismiss: () => void;
}

export function SelectionToolbar({
  draft,
  busy,
  activeColor = 'amber',
  activeTool,
  onFormat,
  onAttachNote,
  onDismiss,
}: SelectionToolbarProps) {
  const { t } = useI18n();

  const viewportWidth = typeof window !== 'undefined' ? window.innerWidth : 1024;
  const approxWidth = 340;
  const centerX = draft.rect.left + draft.rect.width / 2;
  const left = Math.max(12, Math.min(viewportWidth - approxWidth - 12, centerX - approxWidth / 2));
  const viewportHeight = typeof window !== 'undefined' ? window.innerHeight : 768;
  const isTouch =
    draft.inputMode === 'touch' ||
    (typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(pointer: coarse)').matches);
  const preferredTop = isTouch
    ? draft.rect.bottom + 84 <= viewportHeight
      ? draft.rect.bottom + 20
      : draft.rect.top - 108 >= 76
        ? draft.rect.top - 108
        : viewportHeight - 76
    : draft.rect.top < 128
      ? draft.rect.bottom + 10
      : draft.rect.top - 52;
  const top = Math.max(76, Math.min(viewportHeight - 68, preferredTop));

  const colorLabel = (id: AnnotationColor) => t(`ann.color.${id}`);

  return (
    <div
      className="pl-selection-toolbar"
      role="toolbar"
      aria-label="Text annotation tools"
      style={{ top, left }}
      onMouseDown={(event) => event.preventDefault()}
      onPointerDown={(event) => {
        event.stopPropagation();
        if (event.pointerType === 'mouse') {
          event.preventDefault();
        }
      }}
    >
      {draft.tooLong ? (
        <>
          <span className="pl-toolbar-warning">
            Select 2,000 characters or fewer to annotate.
          </span>
          <button
            type="button"
            className="pl-toolbar-btn"
            aria-label="Dismiss selection toolbar"
            onClick={onDismiss}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </>
      ) : (
        <>
          <div className="pl-toolbar-group" role="group" aria-label="Highlight color">
            {ANNOTATION_COLORS.map((color) => (
              <button
                key={color.id}
                type="button"
                className="pl-toolbar-swatch"
                disabled={busy}
                aria-label={`${t('ann.tool.highlight')} (${colorLabel(color.id)})`}
                title={`${t('ann.tool.highlight')} (${colorLabel(color.id)})`}
                onClick={() => onFormat('highlight', color.id)}
              >
                <span className={`pl-color-dot is-${color.id}`} aria-hidden="true" />
              </button>
            ))}
          </div>
          <span className="pl-toolbar-sep" aria-hidden="true" />
          <button
            type="button"
            className={`pl-toolbar-btn ${activeTool === 'underline' ? 'is-active' : ''}`}
            disabled={busy}
            aria-label={t('ann.tool.underline')}
            title={t('ann.tool.underline')}
            onClick={() => onFormat('underline', activeColor)}
          >
            <Underline size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="pl-toolbar-btn"
            disabled={busy}
            aria-label={t('ann.bold')}
            title={t('ann.bold')}
            onClick={() => onFormat('bold', activeColor)}
          >
            <Bold size={14} aria-hidden="true" />
          </button>
          <span className="pl-toolbar-sep" aria-hidden="true" />
          <button
            type="button"
            className="pl-toolbar-btn is-primary"
            disabled={busy}
            aria-label={t('ann.noteBtn')}
            onClick={onAttachNote}
          >
            <MessageSquarePlus size={14} aria-hidden="true" />
            <span>{t('ann.noteBtn')}</span>
          </button>
          <button
            type="button"
            className="pl-toolbar-btn"
            aria-label="Dismiss selection toolbar"
            onClick={onDismiss}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </>
      )}
    </div>
  );
}

export interface ZoteroAnnotationBarProps {
  activeTool: AnnotationTool;
  activeColor: AnnotationColor;
  hasInkStrokes?: boolean;
  onSelectTool: (tool: AnnotationTool) => void;
  onSelectColor: (color: AnnotationColor) => void;
  onUndoLastInk?: () => void;
  onHideBar?: () => void;
}

export function ZoteroAnnotationBar({
  activeTool,
  activeColor,
  hasInkStrokes = false,
  onSelectTool,
  onSelectColor,
  onUndoLastInk,
  onHideBar,
}: ZoteroAnnotationBarProps) {
  const { t } = useI18n();
  const [colorMenuOpen, setColorMenuOpen] = useState(false);
  const colorWrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!colorMenuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (colorWrapRef.current && !colorWrapRef.current.contains(event.target as Node)) {
        setColorMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setColorMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [colorMenuOpen]);

  const tools: { id: AnnotationTool; icon: typeof MousePointer2; label: string }[] = [
    { id: 'select', icon: MousePointer2, label: t('ann.tool.select') },
    { id: 'highlight', icon: Highlighter, label: t('ann.tool.highlight') },
    { id: 'underline', icon: Underline, label: t('ann.tool.underline') },
    { id: 'note', icon: MessageSquarePlus, label: t('ann.tool.note') },
    { id: 'area', icon: Scan, label: t('ann.tool.area') },
    { id: 'ink', icon: PenTool, label: t('ann.tool.ink') },
    { id: 'eraser', icon: Eraser, label: t('ann.tool.eraser') },
  ];

  return (
    <div className="pl-zotero-bar" role="toolbar" aria-label="Annotation tools">
      <div className="pl-zotero-tools">
        {tools.map((tool) => {
          const Icon = tool.icon;
          const pressed = activeTool === tool.id;
          return (
            <button
              key={tool.id}
              type="button"
              className={`pl-zotero-tool-btn ${pressed ? 'is-active' : ''}`}
              aria-pressed={pressed}
              aria-label={tool.label}
              title={tool.label}
              onClick={() => {
                onSelectTool(pressed && tool.id !== 'select' ? 'select' : tool.id);
              }}
            >
              <Icon size={14} strokeWidth={1.85} aria-hidden="true" />
              <span>{tool.label}</span>
            </button>
          );
        })}
        {hasInkStrokes && onUndoLastInk && (
          <button
            type="button"
            className="pl-zotero-tool-btn"
            title={t('ann.undoInk')}
            aria-label={t('ann.undoInk')}
            onClick={onUndoLastInk}
          >
            <RotateCcw size={13} strokeWidth={1.85} aria-hidden="true" />
          </button>
        )}
      </div>
      <div className="pl-zotero-right-controls">
        <div ref={colorWrapRef} className="pl-zotero-color-wrap">
          <button
            type="button"
            className={`pl-zotero-color-trigger ${colorMenuOpen ? 'is-open' : ''}`}
            aria-haspopup="menu"
            aria-expanded={colorMenuOpen}
            aria-label={t(`ann.color.${activeColor}`)}
            title={t(`ann.color.${activeColor}`)}
            onClick={() => setColorMenuOpen((prev) => !prev)}
          >
            <span className={`pl-color-dot is-${activeColor}`} aria-hidden="true" />
            <ChevronDown size={11} strokeWidth={2} className="pl-zotero-color-chevron" aria-hidden="true" />
          </button>
          {colorMenuOpen && (
            <div className="pl-zotero-color-popover" role="menu" aria-label="Active annotation color">
              {ANNOTATION_COLORS.map((color) => (
                <button
                  key={color.id}
                  type="button"
                  role="menuitemradio"
                  aria-checked={activeColor === color.id}
                  className={`pl-zotero-color-btn ${activeColor === color.id ? 'is-active' : ''}`}
                  aria-label={t(`ann.color.${color.id}`)}
                  title={t(`ann.color.${color.id}`)}
                  onClick={() => {
                    onSelectColor(color.id);
                    setColorMenuOpen(false);
                  }}
                >
                  <span className={`pl-color-dot is-${color.id}`} aria-hidden="true" />
                </button>
              ))}
            </div>
          )}
        </div>
        {onHideBar && (
          <button
            type="button"
            className="pl-zotero-hide-btn"
            aria-label={t('ann.hideBar')}
            title={t('ann.hideBar')}
            onClick={onHideBar}
          >
            <X size={14} strokeWidth={1.85} aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}
