import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import katex from 'katex';
import { KATEX_COMMON_MACROS, MathText } from '../MarkdownRenderer';
import { extractClipboardImages } from '../../api/image-input';
import {
  compressImageToDataUrl,
  computeNumberedIndex,
  createBlock,
  detectMarkdownShortcut,
  ensureInitialBlocks,
  isOverlayInkBlock,
  NOTEBOOK_COLORS,
  OVERLAY_SKETCH_CAPTION,
  type NotebookBlock,
  type NotebookBlockType,
  type NotebookColorKey,
  type SketchBackground,
  type SketchStroke,
} from './notebook-model';
import {
  NbIconArrowUp,
  NbIconBulletList,
  NbIconCallout,
  NbIconCode,
  NbIconDivider,
  NbIconDots,
  NbIconEraser,
  NbIconGrid,
  NbIconH1,
  NbIconH2,
  NbIconH3,
  NbIconImage,
  NbIconMath,
  NbIconNumberedList,
  NbIconPalette,
  NbIconPlain,
  NbIconQuote,
  NbIconSketch,
  NbIconText,
  NbIconTodo,
  NbIconTrash,
  NbIconUndo,
} from './NotebookIcons';
import { paintInkStrokes, SketchBlock } from './SketchBlock';

type SlashCategory = 'Blocks' | 'Media & Math' | 'Text Color' | 'Highlight Background';

type SlashItem =
  | {
      id: string;
      kind: 'block';
      type: NotebookBlockType;
      category: 'Blocks' | 'Media & Math';
      label: string;
      hint: string;
      shortcut?: string;
      keywords: string;
    }
  | {
      id: string;
      kind: 'textColor';
      color: NotebookColorKey;
      category: 'Text Color';
      label: string;
      hint: string;
      keywords: string;
    }
  | {
      id: string;
      kind: 'bgColor';
      color: NotebookColorKey;
      category: 'Highlight Background';
      label: string;
      hint: string;
      keywords: string;
    };

const BLOCK_ICON_MAP: Record<NotebookBlockType, React.FC<{ size?: number }>> = {
  paragraph: NbIconText,
  heading1: NbIconH1,
  heading2: NbIconH2,
  heading3: NbIconH3,
  bullet: NbIconBulletList,
  numbered: NbIconNumberedList,
  todo: NbIconTodo,
  quote: NbIconQuote,
  callout: NbIconCallout,
  code: NbIconCode,
  math: NbIconMath,
  image: NbIconImage,
  sketch: NbIconSketch,
  divider: NbIconDivider,
};

const SLASH_ITEMS: readonly SlashItem[] = [
  { id: 'blk-paragraph', kind: 'block', type: 'paragraph', category: 'Blocks', label: 'Text', hint: 'Plain writing block', shortcut: 'Text', keywords: 'text paragraph p body normal' },
  { id: 'blk-heading1', kind: 'block', type: 'heading1', category: 'Blocks', label: 'Heading 1', hint: 'Large section heading', shortcut: '#', keywords: 'h1 heading1 heading title large' },
  { id: 'blk-heading2', kind: 'block', type: 'heading2', category: 'Blocks', label: 'Heading 2', hint: 'Medium section heading', shortcut: '##', keywords: 'h2 heading2 heading subtitle medium' },
  { id: 'blk-heading3', kind: 'block', type: 'heading3', category: 'Blocks', label: 'Heading 3', hint: 'Small section heading', shortcut: '###', keywords: 'h3 heading3 heading small' },
  { id: 'blk-bullet', kind: 'block', type: 'bullet', category: 'Blocks', label: 'Bulleted list', hint: 'Simple bullet item', shortcut: '-', keywords: 'bullet list ul unordered' },
  { id: 'blk-numbered', kind: 'block', type: 'numbered', category: 'Blocks', label: 'Numbered list', hint: 'Ordered list item', shortcut: '1.', keywords: 'numbered list ol ordered' },
  { id: 'blk-todo', kind: 'block', type: 'todo', category: 'Blocks', label: 'To-do list', hint: 'Track tasks with checkbox', shortcut: '[]', keywords: 'todo task checkbox check' },
  { id: 'blk-quote', kind: 'block', type: 'quote', category: 'Blocks', label: 'Quote', hint: 'Highlighted excerpt or quote', shortcut: '>', keywords: 'quote cite excerpt' },
  { id: 'blk-callout', kind: 'block', type: 'callout', category: 'Blocks', label: 'Callout', hint: 'Emphasized note box', shortcut: '!>', keywords: 'callout box note tip info' },
  { id: 'blk-code', kind: 'block', type: 'code', category: 'Blocks', label: 'Code block', hint: 'Monospace snippet or pseudocode', shortcut: '```', keywords: 'code snippet pre monospace' },
  { id: 'blk-divider', kind: 'block', type: 'divider', category: 'Blocks', label: 'Divider', hint: 'Visual horizontal separator', shortcut: '---', keywords: 'divider hr line separator' },

  { id: 'blk-math', kind: 'block', type: 'math', category: 'Media & Math', label: 'Equation', hint: 'Rendered LaTeX formula', shortcut: '$$', keywords: 'math latex equation formula katex' },
  { id: 'blk-image', kind: 'block', type: 'image', category: 'Media & Math', label: 'Image', hint: 'Upload or paste screenshot', keywords: 'image photo figure screenshot' },
  { id: 'blk-sketch', kind: 'block', type: 'sketch', category: 'Media & Math', label: 'Draw on note', hint: 'Freehand pen & highlighter overlay', keywords: 'sketch draw pen ink highlighter' },

  ...NOTEBOOK_COLORS.map((c): SlashItem => ({
    id: `txt-${c.id}`,
    kind: 'textColor',
    color: c.id,
    category: 'Text Color',
    label: c.id === 'default' ? 'Default text color' : `${c.label} text`,
    hint: 'Change text color',
    keywords: `color text ${c.keywords} mau chu`,
  })),
  ...NOTEBOOK_COLORS.map((c): SlashItem => ({
    id: `bg-${c.id}`,
    kind: 'bgColor',
    color: c.id,
    category: 'Highlight Background',
    label: c.id === 'default' ? 'Default background' : `${c.label} background`,
    hint: 'Highlight block background',
    keywords: `bg background highlight ${c.keywords} nen`,
  })),
];

const DRAW_COLORS = [
  { id: 'currentColor', label: 'Ink', swatch: 'var(--nb-ink)' },
  { id: '#2563eb', label: 'Blue', swatch: '#2563eb' },
  { id: '#7c3aed', label: 'Purple', swatch: '#7c3aed' },
  { id: '#e11d48', label: 'Rose', swatch: '#e11d48' },
  { id: '#16a34a', label: 'Green', swatch: '#16a34a' },
  { id: '#d97706', label: 'Amber', swatch: '#d97706' },
] as const;

const HIGHLIGHT_INK_MAP: Record<string, string> = {
  currentColor: 'rgba(250, 204, 21, 0.34)',
  '#2563eb': 'rgba(59, 130, 246, 0.28)',
  '#7c3aed': 'rgba(139, 92, 246, 0.28)',
  '#e11d48': 'rgba(244, 63, 94, 0.26)',
  '#16a34a': 'rgba(34, 197, 94, 0.28)',
  '#d97706': 'rgba(250, 204, 21, 0.36)',
};

const DRAW_WIDTHS = [
  { id: 'fine', label: 'Fine', width: 1.8 },
  { id: 'med', label: 'Med', width: 3.2 },
  { id: 'bold', label: 'Bold', width: 5.4 },
] as const;

/** Measure exact x/y pixel coordinates directly below the typed `/` inside a textarea. */
function measureSlashCaretPosition(
  textarea: HTMLTextAreaElement,
  hostEl: HTMLElement | null,
  slashCharIndex: number
): { left: number; top: number } {
  const cs = typeof getComputedStyle === 'function' ? getComputedStyle(textarea) : null;
  const lineHeight = parseFloat(cs?.lineHeight || '') || 22;
  const paddingTop = parseFloat(cs?.paddingTop || '') || 2;
  const paddingLeft = parseFloat(cs?.paddingLeft || '') || 0;

  if (!cs || typeof document === 'undefined' || textarea.clientWidth <= 0) {
    return { left: Math.max(0, paddingLeft), top: Math.round(paddingTop + lineHeight + 4) };
  }

  const mirror = document.createElement('div');
  const styleProps = [
    'boxSizing',
    'fontFamily',
    'fontSize',
    'fontWeight',
    'fontStyle',
    'letterSpacing',
    'lineHeight',
    'textTransform',
    'wordSpacing',
    'paddingTop',
    'paddingRight',
    'paddingBottom',
    'paddingLeft',
    'borderTopWidth',
    'borderRightWidth',
    'borderBottomWidth',
    'borderLeftWidth',
  ] as const;
  for (const prop of styleProps) {
    (mirror.style as any)[prop] = cs[prop];
  }
  mirror.style.position = 'fixed';
  mirror.style.top = '-9999px';
  mirror.style.left = '-9999px';
  mirror.style.visibility = 'hidden';
  mirror.style.whiteSpace = 'pre-wrap';
  mirror.style.wordBreak = 'break-word';
  mirror.style.overflowWrap = 'break-word';
  mirror.style.width = `${textarea.clientWidth}px`;

  const prefix = textarea.value.slice(0, Math.max(0, slashCharIndex));
  mirror.textContent = prefix;
  const marker = document.createElement('span');
  marker.textContent = '/';
  mirror.appendChild(marker);
  document.body.appendChild(mirror);

  const markerLeft = marker.offsetLeft;
  const markerBottom = marker.offsetTop + (marker.offsetHeight || lineHeight);
  document.body.removeChild(mirror);

  const hostWidth = hostEl?.clientWidth || textarea.clientWidth || 320;
  const taRect = textarea.getBoundingClientRect();
  const hostRect = hostEl?.getBoundingClientRect();
  const offsetX = hostRect && taRect.width > 0 ? taRect.left - hostRect.left : textarea.offsetLeft || 0;
  const offsetY = hostRect && taRect.height > 0 ? taRect.top - hostRect.top : textarea.offsetTop || 0;

  const menuWidth = Math.min(244, Math.max(180, hostWidth));
  const rawLeft = offsetX + markerLeft - textarea.scrollLeft;
  const maxLeft = Math.max(0, hostWidth - menuWidth);

  return {
    left: Math.max(0, Math.min(Math.round(rawLeft), maxLeft)),
    top: Math.max(20, Math.round(offsetY + markerBottom - textarea.scrollTop + 4)),
  };
}

const SLASH_MATCH_RE = /(?:^|([\s\S]*\s))\/([^\s/]*(?:\s+[^\s/]*)?)$/;

function parseSlashTrigger(value: string): { prefix: string; query: string; slashIndex: number } | null {
  if (value.startsWith('/')) {
    return { prefix: '', query: value.slice(1).trim().toLowerCase(), slashIndex: 0 };
  }
  const m = value.match(SLASH_MATCH_RE);
  if (!m) return null;
  const prefix = m[1] || '';
  return {
    prefix,
    query: (m[2] || '').trim().toLowerCase(),
    slashIndex: prefix.length,
  };
}

export interface NotionEditorLabels {
  toolbarAria?: string;
  blocksAria?: string;
  clickAnywhereHint?: string;
}

export interface NotionNoteEditorProps {
  blocks: NotebookBlock[];
  onChange: (nextBlocks: NotebookBlock[]) => void;
  monochromeOnly?: boolean;
  compact?: boolean;
  placeholder?: string;
  labels?: NotionEditorLabels;
  onActiveBlockChange?: (blockId: string | null) => void;
  focusRequest?: { blockId: string; nonce: number; focus?: boolean } | null;
}

/** Text that contains LaTeX ($…$, $$…$$, \(…\), \[…\]) and should be shown rendered when not being edited. */
export function noteTextHasMath(text: string): boolean {
  return /\$\$[\s\S]+?\$\$|(?<![\\$])\$(?=\S)[^$\n]+?(?<![\s\\])\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]/.test(text);
}

/** Extract clean LaTeX expressions from a text block containing $...$ or $$...$$. */
function extractLatexExpressions(text: string): string[] {
  const results: string[] = [];
  const re = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\\$])\$(?!\s)([^$\n]+?)(?<![\\\s])\$/g;
  for (const m of text.matchAll(re)) {
    const tex = (m[1] ?? m[2] ?? m[3] ?? m[4] ?? '').trim();
    if (tex && !/^\d[\d,.\s]*(?:k|m|b)?$/i.test(tex)) {
      results.push(tex);
    }
  }
  return results;
}

const MathBlockView: React.FC<{
  text: string;
  autoEdit: boolean;
  onChange: (val: string) => void;
  onRequestNext: () => void;
  onRequestPrev: () => void;
  onDeleteIfEmpty: () => void;
}> = ({ text, autoEdit, onChange, onRequestNext, onRequestPrev, onDeleteIfEmpty }) => {
  const [editing, setEditing] = useState(autoEdit);
  const [copied, setCopied] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (autoEdit) setEditing(true);
  }, [autoEdit]);

  useEffect(() => {
    if (editing) inputRef.current?.focus();
  }, [editing]);

  const renderedHtml = useMemo(() => {
    if (!text.trim()) return '';
    try {
      return katex.renderToString(text.trim(), {
        displayMode: true,
        throwOnError: false,
        errorColor: 'currentColor',
        trust: false,
        strict: 'ignore',
        maxExpand: 1000,
        maxSize: 12,
        macros: KATEX_COMMON_MACROS,
        output: 'htmlAndMathml',
      });
    } catch {
      return '';
    }
  }, [text]);

  const handleCopyLatex = async (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await navigator.clipboard.writeText(text.trim());
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failure
    }
  };

  return (
    <div className="pl-nb-math-block">
      {editing ? (
        <div className="pl-nb-math-edit-wrap">
          <textarea
            ref={inputRef}
            className="pl-nb-math-input"
            value={text}
            rows={2}
            placeholder="Write LaTeX equation, e.g. \mathcal{L} = -\sum y_i \log \hat{y}_i"
            onChange={(e) => onChange(e.target.value)}
            onBlur={() => {
              if (text.trim()) setEditing(false);
            }}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                e.preventDefault();
                setEditing(false);
                onRequestNext();
              } else if (e.key === 'Escape' && text.trim()) {
                e.preventDefault();
                setEditing(false);
              } else if (e.key === 'Backspace' && !text) {
                e.preventDefault();
                onDeleteIfEmpty();
              } else if (e.key === 'ArrowUp' && e.currentTarget.selectionStart === 0) {
                e.preventDefault();
                onRequestPrev();
              }
            }}
          />
          {renderedHtml && (
            <div className="pl-nb-math-live-preview" aria-label="Rendered formula preview">
              <span className="pl-nb-math-rendered" dangerouslySetInnerHTML={{ __html: renderedHtml }} />
            </div>
          )}
        </div>
      ) : (
        <div className="pl-nb-math-card">
          <button
            type="button"
            className="pl-nb-math-preview"
            onClick={() => setEditing(true)}
            title="Click to edit LaTeX equation"
          >
            {renderedHtml ? (
              <span className="pl-nb-math-rendered" dangerouslySetInnerHTML={{ __html: renderedHtml }} />
            ) : (
              <code>{text}</code>
            )}
          </button>
          {text.trim() && (
            <div className="pl-nb-math-latex-row" onClick={(e) => e.stopPropagation()}>
              <span className="pl-nb-math-latex-tag">LaTeX</span>
              <code className="pl-nb-math-latex-code">{text.trim()}</code>
              <button
                type="button"
                className="pl-nb-math-latex-btn"
                onClick={(e) => void handleCopyLatex(e)}
                aria-label={copied ? 'Copied LaTeX' : 'Copy LaTeX'}
                title={copied ? 'Copied' : 'Copy LaTeX'}
              >
                {copied ? 'Copied' : 'Copy'}
              </button>
              <button
                type="button"
                className="pl-nb-math-latex-btn"
                onClick={() => setEditing(true)}
                aria-label="Edit LaTeX"
                title="Edit LaTeX"
              >
                Edit
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export const NotionNoteEditor: React.FC<NotionNoteEditorProps> = ({
  blocks: rawBlocks,
  onChange,
  monochromeOnly = false,
  compact = false,
  placeholder = "Type '/' for commands, '#' heading, or highlight paper text…",
  labels,
  onActiveBlockChange,
  focusRequest,
}) => {
  const allBlocks = useMemo(() => ensureInitialBlocks(rawBlocks), [rawBlocks]);
  const overlayBlock = useMemo(() => allBlocks.find((b) => isOverlayInkBlock(b)) || null, [allBlocks]);
  const blocks = useMemo(() => {
    const visible = allBlocks.filter((b) => !isOverlayInkBlock(b));
    return visible.length > 0 ? visible : [createBlock('paragraph')];
  }, [allBlocks]);
  const overlayStrokes = overlayBlock?.strokes || [];
  const paperBg: SketchBackground = overlayBlock?.sketchBg || 'blank';

  const emitChange = useCallback(
    (nextVisible: NotebookBlock[], nextOverlay: NotebookBlock | null | undefined = overlayBlock) => {
      const safeVisible = nextVisible.length > 0 ? nextVisible : [createBlock('paragraph')];
      const keepOverlay =
        nextOverlay &&
        ((nextOverlay.strokes && nextOverlay.strokes.length > 0) ||
          (nextOverlay.sketchBg && nextOverlay.sketchBg !== 'blank'));
      onChange(keepOverlay ? [...safeVisible, nextOverlay] : safeVisible);
    },
    [onChange, overlayBlock]
  );

  const [focusedId, setFocusedId] = useState<string | null>(null);
  // The text block whose LaTeX source is being edited; every other block with math shows it rendered.
  const [editingId, setEditingId] = useState<string | null>(null);
  const [slashTargetId, setSlashTargetId] = useState<string | null>(null);
  const [slashIndex, setSlashIndex] = useState(0);
  const [slashAnchor, setSlashAnchor] = useState<{ left: number; top: number } | null>(null);
  const [colorMenuBlockId, setColorMenuBlockId] = useState<string | null>(null);
  const [toolbarColorOpen, setToolbarColorOpen] = useState(false);
  const [imageError, setImageError] = useState('');
  const [drawMode, setDrawMode] = useState(false);
  const [drawTool, setDrawTool] = useState<'pen' | 'highlighter' | 'eraser'>('pen');
  const [penWidth, setPenWidth] = useState<number>(3.2);
  const [penColor, setPenColor] = useState<string>('currentColor');

  const textareaRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});
  const blockRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const contentRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const slashItemRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const imageInputRef = useRef<HTMLInputElement>(null);
  const pendingImageInsertAfterRef = useRef<string | null>(null);
  const editorRootRef = useRef<HTMLDivElement>(null);
  const inkCanvasRef = useRef<HTMLCanvasElement>(null);
  const activeInkStrokeRef = useRef<SketchStroke | null>(null);
  const drawingRef = useRef(false);
  const pointerDownStateRef = useRef<{
    x: number;
    y: number;
    selText: string;
    activeSel: string;
  } | null>(null);

  const updateOverlayInk = useCallback(
    (patch: { strokes?: SketchStroke[]; sketchBg?: SketchBackground }) => {
      const current = overlayBlock || createBlock('sketch', { caption: OVERLAY_SKETCH_CAPTION, sketchBg: 'blank', strokes: [] });
      const nextOverlay: NotebookBlock = {
        ...current,
        caption: OVERLAY_SKETCH_CAPTION,
        ...patch,
      };
      emitChange(blocks, nextOverlay);
    },
    [blocks, emitChange, overlayBlock]
  );

  const renderOverlayInk = useCallback(
    (list: SketchStroke[], active?: SketchStroke | null) => {
      const canvas = inkCanvasRef.current;
      if (!canvas) return;
      paintInkStrokes(canvas, list, active, { width: 280, height: 320 });
    },
    []
  );

  useEffect(() => {
    if (!drawMode && overlayStrokes.length === 0) return;
    renderOverlayInk(overlayStrokes);
  }, [drawMode, overlayStrokes, renderOverlayInk, blocks]);

  useEffect(() => {
    const canvas = inkCanvasRef.current;
    if (!canvas || typeof ResizeObserver === 'undefined' || (!drawMode && overlayStrokes.length === 0)) return;
    const obs = new ResizeObserver(() => renderOverlayInk(overlayStrokes, activeInkStrokeRef.current));
    obs.observe(canvas);
    return () => obs.disconnect();
  }, [drawMode, overlayStrokes, renderOverlayInk]);

  const toOverlayNormalized = (event: React.PointerEvent<HTMLCanvasElement>): [number, number] => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)));
    const y = Math.max(0, Math.min(1, (event.clientY - rect.top) / Math.max(1, rect.height)));
    return [Number(x.toFixed(4)), Number(y.toFixed(4))];
  };

  const eraseOverlayNear = (pt: [number, number]) => {
    const thresholdSq = 0.028 * 0.028;
    const filtered = overlayStrokes.filter(
      (s) => !s.points.some(([px, py]) => (px - pt[0]) ** 2 + (py - pt[1]) ** 2 <= thresholdSq)
    );
    if (filtered.length !== overlayStrokes.length) {
      updateOverlayInk({ strokes: filtered });
    }
  };

  const handleOverlayPointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawMode || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const pt = toOverlayNormalized(event);
    drawingRef.current = true;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (drawTool === 'eraser') {
      eraseOverlayNear(pt);
      return;
    }
    const stroke: SketchStroke = {
      color: drawTool === 'highlighter' ? HIGHLIGHT_INK_MAP[penColor] || HIGHLIGHT_INK_MAP.currentColor : penColor,
      width: drawTool === 'highlighter' ? 14 : penWidth,
      points: [pt, [Math.min(1, pt[0] + 0.001), pt[1]]],
    };
    activeInkStrokeRef.current = stroke;
    renderOverlayInk(overlayStrokes, stroke);
  };

  const handleOverlayPointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current || !drawMode) return;
    const pt = toOverlayNormalized(event);
    if (drawTool === 'eraser') {
      eraseOverlayNear(pt);
      return;
    }
    if (!activeInkStrokeRef.current) return;
    activeInkStrokeRef.current = {
      ...activeInkStrokeRef.current,
      points: [...activeInkStrokeRef.current.points, pt],
    };
    renderOverlayInk(overlayStrokes, activeInkStrokeRef.current);
  };

  const finishOverlayStroke = () => {
    if (!drawingRef.current) return;
    drawingRef.current = false;
    if (drawTool !== 'eraser' && activeInkStrokeRef.current) {
      const finished = activeInkStrokeRef.current;
      activeInkStrokeRef.current = null;
      updateOverlayInk({ strokes: [...overlayStrokes, finished] });
    }
  };

  const selectFocused = useCallback(
    (id: string | null) => {
      setFocusedId(id);
      onActiveBlockChange?.(id);
    },
    [onActiveBlockChange]
  );

  const focusBlock = useCallback(
    (id: string, atEnd = false, scrollIntoView = false) => {
      selectFocused(id);
      window.requestAnimationFrame(() => {
        const el = textareaRefs.current[id];
        if (el) {
          el.focus();
          const pos = atEnd ? el.value.length : 0;
          el.setSelectionRange?.(pos, pos);
        }
        if (scrollIntoView) {
          blockRefs.current[id]?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
        }
      });
    },
    [selectFocused]
  );

  const isTrailingParagraphIndex = (idx: number) =>
    idx === blocks.length - 1 && blocks[idx]?.type === 'paragraph';

  useEffect(() => {
    for (let idx = 0; idx < blocks.length; idx += 1) {
      const b = blocks[idx];
      const el = textareaRefs.current[b.id];
      if (el) {
        const minPx = isTrailingParagraphIndex(idx) ? (compact ? 160 : 220) : 24;
        el.style.height = 'auto';
        el.style.height = `${Math.max(minPx, el.scrollHeight)}px`;
      }
    }
  }, [blocks, compact]);

  // Keep external active-block listener synced when an explicit block focus is active
  useEffect(() => {
    if (!focusedId) return;
    if (blocks.some((b) => b.id === focusedId)) {
      onActiveBlockChange?.(focusedId);
    } else {
      setFocusedId(null);
    }
  }, [blocks, focusedId, onActiveBlockChange]);

  // Honor external focus requests (e.g. Highlight -> Add note inserted right after cursor)
  useEffect(() => {
    if (!focusRequest?.blockId) return;
    if (!blocks.some((b) => b.id === focusRequest.blockId)) return;
    if (focusRequest.focus === false) {
      window.requestAnimationFrame(() => {
        blockRefs.current[focusRequest.blockId]?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
      });
      return;
    }
    focusBlock(focusRequest.blockId, true, true);
  }, [focusRequest?.blockId, focusRequest?.nonce, focusRequest?.focus, blocks, focusBlock]);

  // Close popovers on outside click
  useEffect(() => {
    if (!colorMenuBlockId && !toolbarColorOpen && !slashTargetId) return;
    const onDocDown = (e: MouseEvent) => {
      if (!editorRootRef.current?.contains(e.target as Node)) {
        setColorMenuBlockId(null);
        setToolbarColorOpen(false);
        setSlashTargetId(null);
      }
    };
    document.addEventListener('mousedown', onDocDown);
    return () => document.removeEventListener('mousedown', onDocDown);
  }, [colorMenuBlockId, toolbarColorOpen, slashTargetId]);

  const updateBlock = useCallback(
    (id: string, patch: Partial<NotebookBlock>) => {
      emitChange(blocks.map((b) => (b.id === id ? { ...b, ...patch } : b)));
    },
    [blocks, emitChange]
  );

  const insertBlockAfter = useCallback(
    (afterId: string | null, type: NotebookBlockType = 'paragraph', partial: Partial<NotebookBlock> = {}) => {
      const created = createBlock(type, partial);
      const idx = afterId ? blocks.findIndex((b) => b.id === afterId) : blocks.length - 1;
      const next = [...blocks];
      next.splice(idx + 1, 0, created);
      emitChange(next);
      setSlashTargetId(null);
      if (type !== 'divider' && type !== 'image' && type !== 'sketch') {
        focusBlock(created.id, false);
      } else {
        selectFocused(created.id);
      }
      return created;
    },
    [blocks, emitChange, focusBlock, selectFocused]
  );

  const removeBlock = useCallback(
    (id: string) => {
      const idx = blocks.findIndex((b) => b.id === id);
      if (idx === -1) return;
      if (blocks.length === 1) {
        const fresh = createBlock('paragraph');
        emitChange([fresh]);
        focusBlock(fresh.id, false);
        return;
      }
      const next = blocks.filter((b) => b.id !== id);
      emitChange(next);
      const prev = next[Math.max(0, idx - 1)];
      if (prev) focusBlock(prev.id, true);
    },
    [blocks, emitChange, focusBlock]
  );

  const moveBlock = useCallback(
    (id: string, delta: -1 | 1) => {
      const idx = blocks.findIndex((b) => b.id === id);
      const target = idx + delta;
      if (idx < 0 || target < 0 || target >= blocks.length) return;
      const next = [...blocks];
      const [item] = next.splice(idx, 1);
      next.splice(target, 0, item);
      emitChange(next);
    },
    [blocks, emitChange]
  );

  const handleImageFiles = useCallback(
    async (files: File[], afterId: string | null) => {
      setImageError('');
      for (const file of files) {
        if (!file.type.startsWith('image/')) continue;
        try {
          const dataUrl = await compressImageToDataUrl(file);
          const targetIdx = afterId ? blocks.findIndex((b) => b.id === afterId) : blocks.length - 1;
          const active = targetIdx >= 0 ? blocks[targetIdx] : null;
          if (active && active.type === 'paragraph' && !active.text.trim()) {
            emitChange(
              blocks.map((b) =>
                b.id === active.id ? { ...b, type: 'image', imageUrl: dataUrl, caption: '' } : b
              )
            );
          } else {
            insertBlockAfter(afterId, 'image', { imageUrl: dataUrl, caption: '' });
          }
        } catch (err) {
          setImageError(err instanceof Error ? err.message : 'Could not add image.');
        }
      }
    },
    [blocks, emitChange, insertBlockAfter]
  );

  const applyBlockType = useCallback(
    (blockId: string, nextType: NotebookBlockType, strippedPrefix?: string) => {
      setSlashTargetId(null);
      const target = blocks.find((b) => b.id === blockId);
      const parsed = target ? parseSlashTrigger(target.text) : null;
      const cleanText =
        strippedPrefix !== undefined
          ? strippedPrefix.trimEnd()
          : parsed
            ? parsed.prefix.trimEnd()
            : target?.text ?? '';

      if (nextType === 'sketch') {
        if (target && strippedPrefix !== undefined) {
          emitChange(blocks.map((b) => (b.id === blockId ? { ...b, text: cleanText } : b)));
        }
        setDrawMode(true);
        return;
      }
      if (nextType === 'image') {
        if (strippedPrefix !== undefined) {
          updateBlock(blockId, { text: cleanText });
        }
        pendingImageInsertAfterRef.current = blockId;
        imageInputRef.current?.click();
        return;
      }
      if (!target) return;
      if (nextType === 'divider') {
        const nextBlocks = blocks.map((b) =>
          b.id === blockId ? { ...b, type: 'divider' as const, text: '' } : b
        );
        const trailing = createBlock('paragraph');
        const idx = nextBlocks.findIndex((b) => b.id === blockId);
        nextBlocks.splice(idx + 1, 0, trailing);
        emitChange(nextBlocks);
        focusBlock(trailing.id, false);
        return;
      }
      emitChange(
        blocks.map((b) =>
          b.id === blockId ? { ...b, type: nextType, text: cleanText } : b
        )
      );
      focusBlock(blockId, true);
    },
    [blocks, emitChange, focusBlock, updateBlock]
  );

  const applySlashItem = useCallback(
    (blockId: string, item: SlashItem) => {
      const target = blocks.find((b) => b.id === blockId);
      if (!target) return;
      const parsed = parseSlashTrigger(target.text);
      const cleanText = parsed ? parsed.prefix.trimEnd() : target.text;

      if (item.kind === 'block') {
        applyBlockType(blockId, item.type, cleanText);
        return;
      }
      setSlashTargetId(null);
      if (item.kind === 'textColor') {
        updateBlock(blockId, { text: cleanText, textColor: item.color });
      } else {
        updateBlock(blockId, { text: cleanText, bgColor: item.color });
      }
      focusBlock(blockId, true);
    },
    [blocks, applyBlockType, updateBlock, focusBlock]
  );

  const slashBlock = slashTargetId ? blocks.find((b) => b.id === slashTargetId) : null;
  const slashParsed = slashBlock ? parseSlashTrigger(slashBlock.text) : null;
  const slashQuery = slashParsed?.query ?? '';

  const filteredSlashItems = useMemo(() => {
    if (!slashTargetId || !slashParsed) return [];
    if (!slashQuery) return [...SLASH_ITEMS];
    return SLASH_ITEMS.filter(
      (opt) =>
        opt.label.toLowerCase().includes(slashQuery) ||
        opt.keywords.toLowerCase().includes(slashQuery) ||
        opt.category.toLowerCase().includes(slashQuery)
    );
  }, [slashTargetId, slashParsed, slashQuery]);

  // Keep selected slash item visible during keyboard navigation
  useEffect(() => {
    const picked = filteredSlashItems[slashIndex];
    if (!picked) return;
    slashItemRefs.current[picked.id]?.scrollIntoView?.({ block: 'nearest' });
  }, [slashIndex, filteredSlashItems]);

  const activeBlock = useMemo(
    () => (focusedId ? blocks.find((b) => b.id === focusedId) ?? null : null),
    [blocks, focusedId]
  );

  const insertFromToolbar = (type: NotebookBlockType) => {
    setToolbarColorOpen(false);
    setColorMenuBlockId(null);
    if (type === 'sketch') {
      setSlashTargetId(null);
      setDrawMode((v) => !v);
      return;
    }
    setDrawMode(false);
    const anchor = focusedId || blocks[blocks.length - 1]?.id || null;
    if (type === 'image') {
      pendingImageInsertAfterRef.current = anchor;
      imageInputRef.current?.click();
      return;
    }
    const active = anchor ? blocks.find((b) => b.id === anchor) : null;
    if (active && active.type === 'paragraph' && !active.text.trim()) {
      applyBlockType(active.id, type, '');
    } else if (active && active.type === type && type !== 'divider') {
      updateBlock(active.id, { type: 'paragraph' });
    } else if (active && type !== 'divider' && active.text.trim() && ['paragraph', 'heading1', 'heading2', 'heading3', 'bullet', 'numbered', 'todo', 'quote', 'callout', 'code'].includes(active.type)) {
      applyBlockType(active.id, type, active.text);
    } else {
      insertBlockAfter(anchor, type);
    }
  };

  const renderColorPopover = (targetBlock: NotebookBlock, onDone: () => void) => (
    <div
      className="pl-nb-color-popover"
      role="dialog"
      aria-label="Block text and highlight colors"
      onMouseDown={(e) => e.stopPropagation()}
    >
      <div className="pl-nb-color-section">
        <span className="pl-nb-color-heading">Text color</span>
        <div className="pl-nb-color-grid">
          {NOTEBOOK_COLORS.map((c) => {
            const active = (targetBlock.textColor || 'default') === c.id;
            return (
              <button
                key={`txt-${c.id}`}
                type="button"
                className={`pl-nb-color-chip is-text-${c.id} ${active ? 'is-active' : ''}`}
                title={`${c.label} text`}
                aria-label={`${c.label} text color`}
                aria-pressed={active}
                onClick={() => {
                  updateBlock(targetBlock.id, { textColor: c.id });
                  onDone();
                }}
              >
                Aa
              </button>
            );
          })}
        </div>
      </div>
      <div className="pl-nb-color-section">
        <span className="pl-nb-color-heading">Background highlight</span>
        <div className="pl-nb-color-grid">
          {NOTEBOOK_COLORS.map((c) => {
            const active = (targetBlock.bgColor || 'default') === c.id;
            return (
              <button
                key={`bg-${c.id}`}
                type="button"
                className={`pl-nb-color-chip is-swatch-bg is-bg-${c.id} ${active ? 'is-active' : ''}`}
                title={`${c.label} background`}
                aria-label={`${c.label} highlight background`}
                aria-pressed={active}
                onClick={() => {
                  updateBlock(targetBlock.id, { bgColor: c.id });
                  onDone();
                }}
              >
                {c.id === 'default' ? '∅' : ' '}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );

  const groupedSlashItems = useMemo(() => {
    const groups: { category: SlashCategory; items: { item: SlashItem; flatIndex: number }[] }[] = [];
    const seen = new Map<SlashCategory, number>();
    filteredSlashItems.forEach((item, flatIndex) => {
      let groupIdx = seen.get(item.category);
      if (groupIdx === undefined) {
        groupIdx = groups.length;
        seen.set(item.category, groupIdx);
        groups.push({ category: item.category, items: [] });
      }
      groups[groupIdx].items.push({ item, flatIndex });
    });
    return groups;
  }, [filteredSlashItems]);

  const focusTailOrBlock = useCallback(
    (blockEl?: HTMLElement | null, clientY?: number) => {
      if (blockEl) {
        const blockId = blockEl.getAttribute('data-block-id');
        if (blockId && textareaRefs.current[blockId]) {
          focusBlock(blockId, true);
          return;
        }
        if (blockId) {
          const idx = blocks.findIndex((b) => b.id === blockId);
          const next = blocks[idx + 1];
          if (next && next.type === 'paragraph' && !next.text.trim()) {
            focusBlock(next.id, false);
            return;
          }
          insertBlockAfter(blockId, 'paragraph');
          return;
        }
      }

      // If clicked in a gap between blocks, focus or insert right at that vertical slot.
      if (typeof clientY === 'number') {
        for (let i = 0; i < blocks.length; i += 1) {
          const b = blocks[i];
          const el = blockRefs.current[b.id];
          if (!el) continue;
          const rect = el.getBoundingClientRect();
          if (clientY >= rect.top && clientY <= rect.bottom) {
            if (textareaRefs.current[b.id]) {
              focusBlock(b.id, true);
            } else {
              insertBlockAfter(b.id, 'paragraph');
            }
            return;
          }
          if (clientY < rect.top) {
            const prev = i > 0 ? blocks[i - 1] : null;
            if (prev && prev.type === 'paragraph' && !prev.text.trim()) {
              focusBlock(prev.id, false);
            } else if (b.type === 'paragraph' && !b.text.trim()) {
              focusBlock(b.id, false);
            } else {
              const created = createBlock('paragraph');
              const nextBlocks = [...blocks];
              nextBlocks.splice(i, 0, created);
              emitChange(nextBlocks);
              focusBlock(created.id, false);
            }
            return;
          }
        }
      }

      const last = blocks[blocks.length - 1];
      if (last && last.type === 'paragraph') {
        focusBlock(last.id, true);
      } else {
        insertBlockAfter(last?.id ?? null, 'paragraph');
      }
    },
    [blocks, focusBlock, insertBlockAfter, emitChange]
  );

  const isDragOrTextSelection = useCallback((e: React.MouseEvent): boolean => {
    const start = pointerDownStateRef.current;
    pointerDownStateRef.current = null;
    if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4) return true;
    const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
    const selText = sel && !sel.isCollapsed ? sel.toString() : '';
    if (selText.length > 0) {
      if (!start || selText !== start.selText) return true;
    }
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

  const handleCanvasClick = useCallback(
    (e: React.MouseEvent<HTMLDivElement>) => {
      if (drawMode || isDragOrTextSelection(e)) return;
      const target = e.target as HTMLElement;
      if (target.closest('button, input, textarea, select, a, [role="option"], [role="listbox"], .pl-nb-toolbar-wrap, .pl-nb-draw-bar, .pl-nb-color-popover, .pl-nb-sketch-wrap')) {
        return;
      }
      const clickedBlock = target.closest('.pl-nb-block') as HTMLElement | null;
      focusTailOrBlock(clickedBlock, e.clientY || undefined);
    },
    [drawMode, focusTailOrBlock, isDragOrTextSelection]
  );

  return (
    <div
      ref={editorRootRef}
      className={`pl-nb-editor ${compact ? 'is-compact' : ''}`}
      onMouseDown={(e) => {
        const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
        const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
        const activeSel =
          (activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement) &&
          activeEl.selectionStart !== null &&
          activeEl.selectionEnd !== null
            ? `${activeEl.selectionStart}:${activeEl.selectionEnd}`
            : '';
        pointerDownStateRef.current = {
          x: e.clientX,
          y: e.clientY,
          selText: sel && !sel.isCollapsed ? sel.toString() : '',
          activeSel,
        };
      }}
      onClick={handleCanvasClick}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        const files = Array.from(e.dataTransfer.files).filter((f) => f.type.startsWith('image/'));
        if (files.length > 0) {
          e.preventDefault();
          void handleImageFiles(files, focusedId || blocks[blocks.length - 1]?.id || null);
        }
      }}
    >
      {/* Crisp Notion / GoodNotes Toolbar with SVG Vector Icons */}
      <div className="pl-nb-toolbar-wrap">
        <div className="pl-nb-toolbar" role="toolbar" aria-label={labels?.toolbarAria || 'Note block tools'}>
          <div className="pl-nb-tool-group">
            {(
              [
                ['paragraph', 'Plain text', NbIconText],
                ['heading1', 'Heading 1 (# )', NbIconH1],
                ['heading2', 'Heading 2 (## )', NbIconH2],
                ['heading3', 'Heading 3 (### )', NbIconH3],
              ] as const
            ).map(([type, title, Icon]) => (
              <button
                key={type}
                type="button"
                className={`pl-nb-tool-btn ${activeBlock?.type === type ? 'is-active' : ''}`}
                onClick={() => insertFromToolbar(type)}
                title={title}
                aria-label={title}
                aria-pressed={activeBlock?.type === type}
              >
                <Icon size={15} />
              </button>
            ))}
          </div>

          <span className="pl-nb-toolbar-sep" aria-hidden="true" />

          <div className="pl-nb-tool-group">
            {(
              [
                ['bullet', 'Bulleted list (- )', NbIconBulletList],
                ['numbered', 'Numbered list (1. )', NbIconNumberedList],
                ['todo', 'To-do checklist ([] )', NbIconTodo],
              ] as const
            ).map(([type, title, Icon]) => (
              <button
                key={type}
                type="button"
                className={`pl-nb-tool-btn ${activeBlock?.type === type ? 'is-active' : ''}`}
                onClick={() => insertFromToolbar(type)}
                title={title}
                aria-label={title}
                aria-pressed={activeBlock?.type === type}
              >
                <Icon size={15} />
              </button>
            ))}
          </div>

          <span className="pl-nb-toolbar-sep" aria-hidden="true" />

          <div className="pl-nb-tool-group">
            {(
              [
                ['quote', 'Quote (> )', NbIconQuote],
                ['callout', 'Callout (!> )', NbIconCallout],
                ['code', 'Code block (``` )', NbIconCode],
                ['math', 'LaTeX equation ($$ )', NbIconMath],
                ['divider', 'Divider (---)', NbIconDivider],
              ] as const
            ).map(([type, title, Icon]) => (
              <button
                key={type}
                type="button"
                className={`pl-nb-tool-btn ${activeBlock?.type === type ? 'is-active' : ''}`}
                onClick={() => insertFromToolbar(type)}
                title={title}
                aria-label={title}
                aria-pressed={activeBlock?.type === type}
              >
                <Icon size={15} />
              </button>
            ))}
          </div>

          <span className="pl-nb-toolbar-sep" aria-hidden="true" />

          <div className="pl-nb-tool-group">
            <button
              type="button"
              className="pl-nb-tool-btn"
              onClick={() => insertFromToolbar('image')}
              title="Insert image"
              aria-label="Insert image"
            >
              <NbIconImage size={15} />
            </button>
            <button
              type="button"
              className={`pl-nb-tool-btn pl-nb-draw-toggle ${drawMode ? 'is-active' : ''} ${overlayStrokes.length > 0 ? 'has-ink' : ''}`}
              onClick={() => insertFromToolbar('sketch')}
              title={drawMode ? 'Done drawing' : 'Draw directly on note'}
              aria-label={drawMode ? 'Done drawing' : 'Draw directly on note'}
              aria-pressed={drawMode}
            >
              <NbIconSketch size={15} />
              <span className="pl-nb-draw-toggle-label">{drawMode ? 'Drawing' : 'Draw'}</span>
            </button>
            {activeBlock && (
              <button
                type="button"
                className={`pl-nb-tool-btn ${toolbarColorOpen || (activeBlock.textColor && activeBlock.textColor !== 'default') || (activeBlock.bgColor && activeBlock.bgColor !== 'default') ? 'is-active' : ''}`}
                onClick={() => {
                  setColorMenuBlockId(null);
                  setToolbarColorOpen((v) => !v);
                }}
                title="Text & highlight color"
                aria-label="Text and highlight color"
                aria-expanded={toolbarColorOpen}
              >
                <NbIconPalette size={15} />
              </button>
            )}
          </div>
        </div>

        {drawMode && (
          <div className="pl-nb-draw-bar" role="toolbar" aria-label="Direct drawing tools">
            <div className="pl-nb-draw-group">
              <button
                type="button"
                className={`pl-nb-draw-btn ${drawTool === 'pen' ? 'is-active' : ''}`}
                onClick={() => setDrawTool('pen')}
                title="Pen"
              >
                <NbIconSketch size={13} />
                <span>Pen</span>
              </button>
              <button
                type="button"
                className={`pl-nb-draw-btn ${drawTool === 'highlighter' ? 'is-active' : ''}`}
                onClick={() => setDrawTool('highlighter')}
                title="Highlighter"
              >
                <span>Highlight</span>
              </button>
              <button
                type="button"
                className={`pl-nb-draw-btn ${drawTool === 'eraser' ? 'is-active' : ''}`}
                onClick={() => setDrawTool('eraser')}
                title="Eraser"
              >
                <NbIconEraser size={13} />
                <span>Erase</span>
              </button>
            </div>

            {drawTool === 'pen' && (
              <div className="pl-nb-draw-group">
                {DRAW_WIDTHS.map((w) => (
                  <button
                    key={w.id}
                    type="button"
                    className={`pl-nb-draw-btn ${penWidth === w.width ? 'is-active' : ''}`}
                    onClick={() => setPenWidth(w.width)}
                    title={`${w.label} stroke`}
                  >
                    {w.label}
                  </button>
                ))}
              </div>
            )}

            {drawTool !== 'eraser' && (
              <div className="pl-nb-draw-group" aria-label="Ink color">
                {(monochromeOnly ? DRAW_COLORS.slice(0, 1) : DRAW_COLORS).map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    className={`pl-nb-sketch-swatch ${penColor === c.id ? 'is-active' : ''}`}
                    title={c.label}
                    aria-label={`${c.label} ink`}
                    onClick={() => setPenColor(c.id)}
                  >
                    <span style={{ backgroundColor: c.swatch }} />
                  </button>
                ))}
              </div>
            )}

            <div className="pl-nb-draw-group">
              {(['blank', 'dots', 'grid'] as const).map((bg) => (
                <button
                  key={bg}
                  type="button"
                  className={`pl-nb-draw-btn ${paperBg === bg ? 'is-active' : ''}`}
                  title={`Paper: ${bg}`}
                  onClick={() => updateOverlayInk({ sketchBg: bg })}
                >
                  {bg === 'dots' ? <NbIconDots size={12} /> : bg === 'grid' ? <NbIconGrid size={12} /> : <NbIconPlain size={12} />}
                </button>
              ))}
            </div>

            <div className="pl-nb-draw-group pl-nb-draw-right">
              <button
                type="button"
                className="pl-nb-draw-btn"
                title="Undo last stroke"
                disabled={overlayStrokes.length === 0}
                onClick={() => updateOverlayInk({ strokes: overlayStrokes.slice(0, -1) })}
              >
                <NbIconUndo size={13} />
              </button>
              <button
                type="button"
                className="pl-nb-draw-btn"
                title="Clear drawing"
                disabled={overlayStrokes.length === 0}
                onClick={() => updateOverlayInk({ strokes: [] })}
              >
                <NbIconTrash size={13} />
              </button>
              <button
                type="button"
                className="pl-nb-draw-done"
                onClick={() => setDrawMode(false)}
              >
                Done
              </button>
            </div>
          </div>
        )}

        {toolbarColorOpen && activeBlock && renderColorPopover(activeBlock, () => setToolbarColorOpen(false))}
      </div>

      <input
        ref={imageInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        multiple
        hidden
        aria-label="Upload note image"
        onChange={(e) => {
          const files = Array.from(e.target.files || []);
          e.target.value = '';
          if (files.length) {
            void handleImageFiles(
              files,
              pendingImageInsertAfterRef.current || focusedId || blocks[blocks.length - 1]?.id || null
            );
          }
        }}
      />

      {imageError && (
        <p className="pl-nb-error" role="alert">
          {imageError}
        </p>
      )}

      <div className={`pl-nb-canvas bg-${paperBg} ${drawMode ? 'is-drawing' : ''}`}>
      {(drawMode || overlayStrokes.length > 0) && (
        <canvas
          ref={inkCanvasRef}
          className={`pl-nb-ink-overlay ${drawMode ? 'is-interactive' : ''} ${drawTool === 'eraser' ? 'is-eraser' : ''}`}
          aria-label="Freehand note ink overlay"
          onPointerDown={handleOverlayPointerDown}
          onPointerMove={handleOverlayPointerMove}
          onPointerUp={finishOverlayStroke}
          onPointerCancel={finishOverlayStroke}
        />
      )}
      <div
        className={`pl-nb-blocks ${blocks.length === 1 && blocks[0]?.type === 'paragraph' ? 'is-single-page' : ''}`}
        role="list"
        aria-label={labels?.blocksAria || 'Note blocks'}
      >
        {blocks.map((block, index) => {
          const indentPx = (block.indent ?? 0) * 18;
          const isList = block.type === 'bullet' || block.type === 'numbered' || block.type === 'todo';
          const showSlashMenu = slashTargetId === block.id && filteredSlashItems.length > 0;
          const textColorKey = block.textColor && block.textColor !== 'default' ? block.textColor : '';
          const bgColorKey = block.bgColor && block.bgColor !== 'default' ? block.bgColor : '';
          const colorClasses = [
            textColorKey ? `is-text-${textColorKey}` : '',
            bgColorKey ? `is-bg-${bgColorKey}` : '',
          ]
            .filter(Boolean)
            .join(' ');

          return (
            <div
              key={block.id}
              data-block-id={block.id}
              ref={(el) => {
                blockRefs.current[block.id] = el;
              }}
              role="listitem"
              className={`pl-nb-block is-${block.type} ${isTrailingParagraphIndex(index) ? 'is-trailing-paragraph' : ''} ${focusedId === block.id ? 'is-focused' : ''} ${colorClasses}`}
              style={{ paddingLeft: indentPx ? `${indentPx}px` : undefined }}
            >
              <div className="pl-nb-gutter" aria-hidden={focusedId !== block.id}>
                <button
                  type="button"
                  className={`pl-nb-gutter-btn ${colorMenuBlockId === block.id ? 'is-active' : ''}`}
                  title="Text & background color"
                  aria-label="Change block color"
                  onClick={() => {
                    setToolbarColorOpen(false);
                    setColorMenuBlockId((curr) => (curr === block.id ? null : block.id));
                  }}
                >
                  <NbIconPalette size={12.5} />
                </button>
                <button
                  type="button"
                  className="pl-nb-gutter-btn"
                  title="Move up"
                  aria-label="Move block up"
                  disabled={index === 0}
                  onClick={() => moveBlock(block.id, -1)}
                >
                  <NbIconArrowUp size={13} />
                </button>
                <button
                  type="button"
                  className="pl-nb-gutter-btn is-danger"
                  title="Delete block"
                  aria-label="Delete block"
                  onClick={() => removeBlock(block.id)}
                >
                  <NbIconTrash size={12.5} />
                </button>
              </div>

              <div
                className="pl-nb-content"
                ref={(el) => {
                  contentRefs.current[block.id] = el;
                }}
              >
                {colorMenuBlockId === block.id &&
                  renderColorPopover(block, () => setColorMenuBlockId(null))}

                {block.type === 'divider' ? (
                  <hr className="pl-nb-divider" />
                ) : block.type === 'image' ? (
                  <div className="pl-nb-image-card">
                    {block.imageUrl ? (
                      <img src={block.imageUrl} alt={block.caption || 'Note image'} className="pl-nb-image-el" />
                    ) : (
                      <button
                        type="button"
                        className="pl-nb-image-placeholder"
                        onClick={() => {
                          pendingImageInsertAfterRef.current = block.id;
                          imageInputRef.current?.click();
                        }}
                      >
                        Click or drop an image here
                      </button>
                    )}
                    <input
                      type="text"
                      className="pl-nb-caption-input"
                      placeholder="Image caption (optional)…"
                      value={block.caption || ''}
                      maxLength={300}
                      onChange={(e) => updateBlock(block.id, { caption: e.target.value })}
                    />
                  </div>
                ) : block.type === 'sketch' ? (
                  <SketchBlock
                    strokes={block.strokes || []}
                    background={block.sketchBg || 'dots'}
                    caption={block.caption || ''}
                    monochromeOnly={monochromeOnly}
                    onChange={(patch) => updateBlock(block.id, patch)}
                  />
                ) : block.type === 'math' ? (
                  <MathBlockView
                    text={block.text}
                    autoEdit={!block.text.trim() && focusedId === block.id}
                    onChange={(val) => updateBlock(block.id, { text: val })}
                    onRequestNext={() => insertBlockAfter(block.id, 'paragraph')}
                    onRequestPrev={() => {
                      const prev = blocks[index - 1];
                      if (prev) focusBlock(prev.id, true);
                    }}
                    onDeleteIfEmpty={() => removeBlock(block.id)}
                  />
                ) : (
                  <>
                  <div className={`pl-nb-row is-row-${block.type}`}>
                    {block.type === 'bullet' && (
                      <span className="pl-nb-marker pl-nb-marker-bullet" aria-hidden="true" />
                    )}
                    {block.type === 'numbered' && (
                      <span className="pl-nb-marker pl-nb-marker-num" aria-hidden="true">
                        {computeNumberedIndex(blocks, index)}.
                      </span>
                    )}
                    {block.type === 'todo' && (
                      <input
                        type="checkbox"
                        className="pl-nb-checkbox"
                        checked={Boolean(block.checked)}
                        aria-label="Toggle task"
                        onChange={(e) => updateBlock(block.id, { checked: e.target.checked })}
                      />
                    )}
                    {block.type === 'callout' && (
                      <span className="pl-nb-callout-icon" aria-hidden="true">
                        <NbIconCallout size={15} />
                      </span>
                    )}
                    {block.type !== 'code' && editingId !== block.id && noteTextHasMath(block.text) && (
                      <div
                        className={`pl-nb-math-text md-formatted-content is-${block.type}`}
                        role="button"
                        tabIndex={-1}
                        title="Click to edit (LaTeX source is kept)"
                        aria-label="Note with rendered math; click to edit the LaTeX source"
                        onClick={(e) => {
                          if (isDragOrTextSelection(e)) return;
                          e.stopPropagation();
                          focusBlock(block.id, true);
                        }}
                      >
                        <MathText text={block.text} />
                      </div>
                    )}
                    <textarea
                      ref={(el) => {
                        textareaRefs.current[block.id] = el;
                      }}
                      rows={1}
                      className={`pl-nb-input is-${block.type} ${block.type === 'todo' && block.checked ? 'is-done' : ''} ${block.type !== 'code' && editingId !== block.id && noteTextHasMath(block.text) ? 'is-math-source-hidden' : ''}`}
                      value={block.text}
                      placeholder={
                        block.type === 'heading1'
                          ? 'Heading 1'
                          : block.type === 'heading2'
                            ? 'Heading 2'
                            : block.type === 'heading3'
                              ? 'Heading 3'
                              : block.type === 'quote'
                                ? 'Quote or insight…'
                                : block.type === 'callout'
                                  ? 'Callout note…'
                                  : block.type === 'code'
                                    ? 'Paste snippet or pseudocode…'
                                    : block.type === 'todo'
                                      ? 'To-do'
                                      : isList
                                        ? 'List item'
                                        : index === 0 && blocks.length === 1
                                          ? placeholder
                                          : ''
                      }
                      onFocus={() => {
                        setEditingId(block.id);
                        selectFocused(block.id);
                      }}
                      onBlur={(e) => {
                        setEditingId((curr) => (curr === block.id ? null : curr));
                        const nextFocused = e.relatedTarget as Node | null;
                        if (!nextFocused || !editorRootRef.current?.contains(nextFocused)) {
                          setFocusedId((curr) => (curr === block.id ? null : curr));
                        }
                      }}
                      onPaste={(e) => {
                        const files = extractClipboardImages(e.clipboardData);
                        if (files.length > 0) {
                          e.preventDefault();
                          void handleImageFiles(files, block.id);
                        }
                      }}
                      onChange={(e) => {
                        const val = e.target.value;
                        if (block.type === 'paragraph') {
                          const shortcut = detectMarkdownShortcut(val);
                          if (shortcut) {
                            if (shortcut.type === 'divider') {
                              applyBlockType(block.id, 'divider', '');
                            } else {
                              emitChange(
                                blocks.map((b) =>
                                  b.id === block.id
                                    ? {
                                        ...b,
                                        type: shortcut.type,
                                        text: shortcut.text,
                                        checked: shortcut.checked ?? b.checked,
                                      }
                                    : b
                                )
                              );
                            }
                            setSlashTargetId(null);
                            return;
                          }
                        }
                        updateBlock(block.id, { text: val });
                        const parsedTrigger = parseSlashTrigger(val);
                        if (parsedTrigger) {
                          setSlashTargetId(block.id);
                          setSlashIndex(0);
                          setSlashAnchor(
                            measureSlashCaretPosition(
                              e.currentTarget,
                              contentRefs.current[block.id] || null,
                              parsedTrigger.slashIndex
                            )
                          );
                        } else if (slashTargetId === block.id) {
                          setSlashTargetId(null);
                          setSlashAnchor(null);
                        }
                      }}
                      onKeyDown={(e) => {
                        if (showSlashMenu) {
                          if (e.key === 'ArrowDown') {
                            e.preventDefault();
                            setSlashIndex((i) => (i + 1) % filteredSlashItems.length);
                            return;
                          }
                          if (e.key === 'ArrowUp') {
                            e.preventDefault();
                            setSlashIndex(
                              (i) => (i - 1 + filteredSlashItems.length) % filteredSlashItems.length
                            );
                            return;
                          }
                          if (e.key === 'Enter') {
                            e.preventDefault();
                            const picked = filteredSlashItems[slashIndex] ?? filteredSlashItems[0];
                            if (picked) applySlashItem(block.id, picked);
                            return;
                          }
                          if (e.key === 'Escape') {
                            e.preventDefault();
                            setSlashTargetId(null);
                            return;
                          }
                        }

                        if (e.key === 'Tab' && isList) {
                          e.preventDefault();
                          const curr = block.indent ?? 0;
                          const nextIndent = e.shiftKey ? Math.max(0, curr - 1) : Math.min(2, curr + 1);
                          updateBlock(block.id, { indent: nextIndent });
                          return;
                        }

                        if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && block.type !== 'code' && block.type !== 'paragraph') {
                          e.preventDefault();
                          if (isList && !block.text.trim()) {
                            updateBlock(block.id, { type: 'paragraph', indent: 0 });
                            return;
                          }
                          const nextType: NotebookBlockType = isList ? block.type : 'paragraph';
                          insertBlockAfter(block.id, nextType, {
                            indent: isList ? block.indent ?? 0 : 0,
                          });
                          return;
                        }

                        if (e.key === 'Backspace' && !block.text) {
                          e.preventDefault();
                          if (block.type !== 'paragraph') {
                            updateBlock(block.id, { type: 'paragraph', indent: 0 });
                          } else {
                            removeBlock(block.id);
                          }
                          return;
                        }

                        if (
                          e.key === 'ArrowUp' &&
                          e.currentTarget.selectionStart === 0 &&
                          e.currentTarget.selectionEnd === 0
                        ) {
                          const prev = blocks[index - 1];
                          if (prev) {
                            e.preventDefault();
                            focusBlock(prev.id, true);
                          }
                        } else if (
                          e.key === 'ArrowDown' &&
                          e.currentTarget.selectionStart === block.text.length
                        ) {
                          const next = blocks[index + 1];
                          if (next) {
                            e.preventDefault();
                            focusBlock(next.id, false);
                          }
                        }
                      }}
                    />
                  </div>
                  {block.type === 'quote' && editingId !== block.id && noteTextHasMath(block.text) && (() => {
                    const formulas = extractLatexExpressions(block.text);
                    if (!formulas.length) return null;
                    return (
                      <div className="pl-nb-math-latex-row is-inline-quote" onClick={(e) => e.stopPropagation()}>
                        <span className="pl-nb-math-latex-tag">LaTeX</span>
                        <code className="pl-nb-math-latex-code">{formulas.join('  ·  ')}</code>
                        <button
                          type="button"
                          className="pl-nb-math-latex-btn"
                          onClick={() => focusBlock(block.id, true)}
                          aria-label="Edit LaTeX"
                          title="Edit LaTeX"
                        >
                          Edit
                        </button>
                      </div>
                    );
                  })()}
                  </>
                )}

                {showSlashMenu && (
                  <div
                    className="pl-nb-slash-menu"
                    role="listbox"
                    aria-label="Insert block or color"
                    style={
                      slashAnchor
                        ? { left: `${slashAnchor.left}px`, top: `${slashAnchor.top}px` }
                        : undefined
                    }
                  >
                    {groupedSlashItems.map((group) => (
                      <div key={group.category} className="pl-nb-slash-group">
                        <div className="pl-nb-slash-group-label">{group.category}</div>
                        {group.items.map(({ item, flatIndex }) => {
                          const selected = flatIndex === slashIndex;
                          return (
                            <button
                              key={item.id}
                              ref={(el) => {
                                slashItemRefs.current[item.id] = el;
                              }}
                              type="button"
                              role="option"
                              aria-selected={selected}
                              className={`pl-nb-slash-item ${selected ? 'is-selected' : ''}`}
                              onMouseEnter={() => setSlashIndex(flatIndex)}
                              onMouseDown={(e) => {
                                e.preventDefault();
                                applySlashItem(block.id, item);
                              }}
                            >
                              {item.kind === 'block' ? (
                                <span className="pl-nb-slash-icon" aria-hidden="true">
                                  {(() => {
                                    const Icon = BLOCK_ICON_MAP[item.type];
                                    return <Icon size={13} />;
                                  })()}
                                </span>
                              ) : (
                                <span
                                  className={`pl-nb-slash-icon is-swatch ${
                                    item.kind === 'textColor'
                                      ? `is-text-${item.color}`
                                      : `is-bg-${item.color}`
                                  }`}
                                  aria-hidden="true"
                                >
                                  Aa
                                </span>
                              )}
                              <strong className="pl-nb-slash-label">{item.label}</strong>
                              {item.kind === 'block' && item.shortcut && (
                                <kbd className="pl-nb-slash-kbd">{item.shortcut}</kbd>
                              )}
                            </button>
                          );
                        })}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <div
        className="pl-nb-canvas-tail"
        aria-hidden="true"
      >
        <span>{labels?.clickAnywhereHint || "Click anywhere to write, or type '/' for commands…"}</span>
      </div>
      </div>
    </div>
  );
};
