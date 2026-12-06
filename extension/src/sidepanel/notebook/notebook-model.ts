export type NotebookBlockType =
  | 'paragraph'
  | 'heading1'
  | 'heading2'
  | 'heading3'
  | 'bullet'
  | 'numbered'
  | 'todo'
  | 'quote'
  | 'callout'
  | 'code'
  | 'math'
  | 'image'
  | 'sketch'
  | 'divider';

export type NotebookColorKey =
  | 'default'
  | 'gray'
  | 'brown'
  | 'orange'
  | 'yellow'
  | 'green'
  | 'blue'
  | 'purple'
  | 'pink'
  | 'red';

export interface NotebookColorSpec {
  id: NotebookColorKey;
  label: string;
  keywords: string;
  swatchText: string;
  swatchBg: string;
}

export const NOTEBOOK_COLORS: readonly NotebookColorSpec[] = [
  { id: 'default', label: 'Default', keywords: 'default reset normal none', swatchText: '#37352f', swatchBg: 'transparent' },
  { id: 'gray', label: 'Gray', keywords: 'gray grey muted slate xam', swatchText: '#787774', swatchBg: 'rgba(120, 119, 116, 0.14)' },
  { id: 'brown', label: 'Brown', keywords: 'brown nau bronze', swatchText: '#9f6b53', swatchBg: 'rgba(159, 107, 83, 0.15)' },
  { id: 'orange', label: 'Orange', keywords: 'orange cam amber', swatchText: '#d9730d', swatchBg: 'rgba(217, 115, 13, 0.15)' },
  { id: 'yellow', label: 'Yellow', keywords: 'yellow gold vang highlight', swatchText: '#cb912f', swatchBg: 'rgba(234, 179, 8, 0.18)' },
  { id: 'green', label: 'Green', keywords: 'green xanh la mint emerald', swatchText: '#2f855a', swatchBg: 'rgba(34, 197, 94, 0.15)' },
  { id: 'blue', label: 'Blue', keywords: 'blue xanh duong sky cyan', swatchText: '#2b6cb0', swatchBg: 'rgba(59, 130, 246, 0.15)' },
  { id: 'purple', label: 'Purple', keywords: 'purple violet tim', swatchText: '#7c3aed', swatchBg: 'rgba(139, 92, 246, 0.15)' },
  { id: 'pink', label: 'Pink', keywords: 'pink rose hong magenta', swatchText: '#c0266a', swatchBg: 'rgba(236, 72, 153, 0.15)' },
  { id: 'red', label: 'Red', keywords: 'red do crimson alert', swatchText: '#c53030', swatchBg: 'rgba(239, 68, 68, 0.15)' },
];

export type SketchBackground = 'blank' | 'dots' | 'grid';

export interface SketchStroke {
  color: string;
  width: number;
  points: [number, number][];
}

export interface NotebookBlock {
  id: string;
  type: NotebookBlockType;
  text: string;
  checked?: boolean;
  indent?: number;
  imageUrl?: string;
  caption?: string;
  sketchBg?: SketchBackground;
  strokes?: SketchStroke[];
  textColor?: NotebookColorKey;
  bgColor?: NotebookColorKey;
}

export interface NotebookEditorLabels {
  toolbarAria: string;
  blocksAria: string;
  placeholder: string;
  blockPlaceholder: string;
  addBlockBtn: string;
  addBelow: string;
  changeColor: string;
  moveUp: string;
  deleteBlock: string;
  slashMenuAria: string;
  colorDialogAria: string;
  textColorHeading: string;
  bgColorHeading: string;
  colorButtonTitle: string;
  imageUploadAria: string;
  imageAlt: string;
  imageClickPlaceholder: string;
  imageCaptionPlaceholder: string;
  sketchCaptionPlaceholder: string;
  mathPlaceholder: string;
  mathEditTitle: string;
  catBlocks: string;
  catMedia: string;
  catTextColor: string;
  catBgColor: string;
  blockTypes: Record<NotebookBlockType, { label: string; hint: string; placeholder?: string }>;
  colorDefault: string;
  colorDefaultText: string;
  colorDefaultBg: string;
  colorTextHint: string;
  colorBgHint: string;
  colorTextFmt: (colorLabel: string) => string;
  colorBgFmt: (colorLabel: string) => string;
  colors: Record<NotebookColorKey, string>;
  sketchToolsAria: string;
  sketchPen: string;
  sketchErase: string;
  sketchFine: string;
  sketchMed: string;
  sketchBold: string;
  sketchDots: string;
  sketchGrid: string;
  sketchPlain: string;
  sketchUndo: string;
  sketchClear: string;
  sketchCanvasAria: string;
}

export const DEFAULT_NOTEBOOK_LABELS: NotebookEditorLabels = {
  toolbarAria: 'Note block tools',
  blocksAria: 'Note blocks',
  placeholder: "Type '/' for commands, '#' heading, or start writing…",
  blockPlaceholder: "Type '/' for commands & colors…",
  addBlockBtn: 'Add note block',
  addBelow: 'Add block below',
  changeColor: 'Text & background color',
  moveUp: 'Move up',
  deleteBlock: 'Delete block',
  slashMenuAria: 'Insert block or color',
  colorDialogAria: 'Block text and highlight colors',
  textColorHeading: 'Text color',
  bgColorHeading: 'Background highlight',
  colorButtonTitle: 'Text & highlight color',
  imageUploadAria: 'Upload note image',
  imageAlt: 'Note image',
  imageClickPlaceholder: 'Click or drop an image here',
  imageCaptionPlaceholder: 'Image caption (optional)…',
  sketchCaptionPlaceholder: 'Sketch caption (optional)…',
  mathPlaceholder: 'Write LaTeX equation, e.g. \\mathcal{L} = -\\sum y_i \\log \\hat{y}_i',
  mathEditTitle: 'Click to edit LaTeX equation',
  catBlocks: 'Blocks',
  catMedia: 'Media & Math',
  catTextColor: 'Text Color',
  catBgColor: 'Highlight Background',
  blockTypes: {
    paragraph: { label: 'Text', hint: 'Plain writing block' },
    heading1: { label: 'Heading 1', hint: 'Large section heading', placeholder: 'Heading 1' },
    heading2: { label: 'Heading 2', hint: 'Medium section heading', placeholder: 'Heading 2' },
    heading3: { label: 'Heading 3', hint: 'Small section heading', placeholder: 'Heading 3' },
    bullet: { label: 'Bulleted list', hint: 'Simple bullet item', placeholder: 'List item' },
    numbered: { label: 'Numbered list', hint: 'Ordered list item', placeholder: 'List item' },
    todo: { label: 'To-do list', hint: 'Track tasks with checkbox', placeholder: 'To-do' },
    quote: { label: 'Quote', hint: 'Highlighted excerpt or quote', placeholder: 'Quote or insight…' },
    callout: { label: 'Callout', hint: 'Emphasized note box', placeholder: 'Callout note…' },
    code: { label: 'Code block', hint: 'Monospace snippet or pseudocode', placeholder: 'Paste snippet or pseudocode…' },
    divider: { label: 'Divider', hint: 'Visual horizontal separator' },
    math: { label: 'Equation', hint: 'Rendered LaTeX formula' },
    image: { label: 'Image', hint: 'Upload or paste screenshot' },
    sketch: { label: 'Sketch pad', hint: 'Freehand drawing canvas' },
  },
  colorDefault: 'Default',
  colorDefaultText: 'Default text color',
  colorDefaultBg: 'Default background',
  colorTextHint: 'Change text color',
  colorBgHint: 'Highlight block background',
  colorTextFmt: (c) => `${c} text`,
  colorBgFmt: (c) => `${c} background`,
  colors: {
    default: 'Default',
    gray: 'Gray',
    brown: 'Brown',
    orange: 'Orange',
    yellow: 'Yellow',
    green: 'Green',
    blue: 'Blue',
    purple: 'Purple',
    pink: 'Pink',
    red: 'Red',
  },
  sketchToolsAria: 'Sketch tools',
  sketchPen: 'Pen',
  sketchErase: 'Erase',
  sketchFine: 'Fine',
  sketchMed: 'Med',
  sketchBold: 'Bold',
  sketchDots: 'Dots',
  sketchGrid: 'Grid',
  sketchPlain: 'Plain',
  sketchUndo: 'Undo last stroke',
  sketchClear: 'Clear sketch',
  sketchCanvasAria: 'Freehand sketch pad',
};

export interface NotebookDocument {
  paper_key: string;
  paper_title: string;
  canonical_url: string;
  blocks: NotebookBlock[];
  annotation_count?: number;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface NotebookSummary {
  paper_key: string;
  paper_title: string;
  canonical_url: string;
  preview_text: string;
  block_count: number;
  annotation_count: number;
  has_images: boolean;
  has_sketches: boolean;
  updated_at: string;
}

export function createBlock(
  type: NotebookBlockType = 'paragraph',
  partial: Partial<NotebookBlock> = {}
): NotebookBlock {
  return {
    id: `blk_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`,
    type,
    text: '',
    checked: false,
    indent: 0,
    imageUrl: '',
    caption: '',
    sketchBg: 'dots',
    strokes: [],
    textColor: 'default',
    bgColor: 'default',
    ...partial,
  };
}

export const OVERLAY_SKETCH_CAPTION = '__page_ink__';

export function isOverlayInkBlock(block: Pick<NotebookBlock, 'type' | 'caption'>): boolean {
  return block.type === 'sketch' && block.caption === OVERLAY_SKETCH_CAPTION;
}

export function ensureInitialBlocks(blocks?: NotebookBlock[] | null): NotebookBlock[] {
  if (Array.isArray(blocks) && blocks.length > 0) {
    const normalized = blocks.map((b) => ({
      ...createBlock(b.type),
      ...b,
    }));
    const hasNonOverlay = normalized.some((b) => !isOverlayInkBlock(b));
    return hasNonOverlay ? normalized : [createBlock('paragraph'), ...normalized];
  }
  return [createBlock('paragraph')];
}

export function hasNotebookContent(blocks: NotebookBlock[]): boolean {
  return blocks.some((b) => {
    if (b.type === 'divider') return true;
    if (b.type === 'image') return Boolean(b.imageUrl);
    if (b.type === 'sketch') return Boolean(b.strokes && b.strokes.length > 0);
    return Boolean(b.text.trim());
  });
}

export function detectMarkdownShortcut(
  raw: string
): { type: NotebookBlockType; text: string; checked?: boolean } | null {
  if (raw === '---') {
    return { type: 'divider', text: '' };
  }
  if (raw === '$$ ' || raw === '$$\n') {
    return { type: 'math', text: '' };
  }
  if (raw === '``` ' || raw === '```\n') {
    return { type: 'code', text: '' };
  }
  if (raw.startsWith('!> ')) {
    return { type: 'callout', text: raw.slice(3) };
  }
  if (raw.startsWith('### ')) {
    return { type: 'heading3', text: raw.slice(4) };
  }
  if (raw.startsWith('## ')) {
    return { type: 'heading2', text: raw.slice(3) };
  }
  if (raw.startsWith('# ')) {
    return { type: 'heading1', text: raw.slice(2) };
  }
  if (raw.startsWith('- ') || raw.startsWith('* ')) {
    return { type: 'bullet', text: raw.slice(2) };
  }
  if (/^1\.\s/.test(raw)) {
    return { type: 'numbered', text: raw.replace(/^1\.\s/, '') };
  }
  if (raw.startsWith('[] ') || raw.startsWith('[ ] ')) {
    return { type: 'todo', text: raw.replace(/^\[ ?\]\s/, ''), checked: false };
  }
  if (raw.startsWith('[x] ') || raw.startsWith('[X] ')) {
    return { type: 'todo', text: raw.replace(/^\[[xX]\]\s/, ''), checked: true };
  }
  if (raw.startsWith('> ')) {
    return { type: 'quote', text: raw.slice(2) };
  }
  return null;
}

export function computeNumberedIndex(blocks: NotebookBlock[], index: number): number {
  const current = blocks[index];
  if (!current || current.type !== 'numbered') return 1;
  const indent = current.indent ?? 0;
  let count = 1;
  for (let i = index - 1; i >= 0; i -= 1) {
    const prev = blocks[i];
    if (prev.type !== 'numbered') break;
    const prevIndent = prev.indent ?? 0;
    if (prevIndent < indent) break;
    if (prevIndent === indent) count += 1;
  }
  return count;
}

export function annotationColorToNotebookBg(color?: string | null): NotebookColorKey {
  switch (color) {
    case 'green':
      return 'green';
    case 'blue':
      return 'blue';
    case 'rose':
      return 'pink';
    case 'amber':
      return 'yellow';
    default:
      return 'yellow';
  }
}

export function extractPureMathClip(raw: string): string | null {
  let trimmed = raw.trim();
  if (!trimmed) return null;
  if (
    (trimmed.startsWith('“') && trimmed.endsWith('”')) ||
    (trimmed.startsWith('"') && trimmed.endsWith('"'))
  ) {
    trimmed = trimmed.slice(1, -1).trim();
  }
  const ddollar = trimmed.match(/^\$\$([\s\S]+?)\$\$$/);
  if (ddollar && ddollar[1].trim()) return ddollar[1].trim();
  const bracket = trimmed.match(/^\\\[([\s\S]+?)\\\]$/);
  if (bracket && bracket[1].trim()) return bracket[1].trim();
  const paren = trimmed.match(/^\\\(([\s\S]+?)\\\)$/);
  if (paren && paren[1].trim()) return paren[1].trim();
  const dollar = trimmed.match(/^\$([^$\n]+)\$$/);
  if (dollar && dollar[1].trim() && !/^\d[\d,.\s]*(?:k|m|b)?$/i.test(dollar[1].trim())) {
    return dollar[1].trim();
  }
  const env = trimmed.match(/^\\begin\{(equation\*?|align\*?|gather\*?|aligned|gathered)\}([\s\S]*)\\end\{\1\}$/);
  if (env) return trimmed;
  return null;
}

export function insertClipAfterBlock(
  blocks: NotebookBlock[],
  afterBlockId: string | null | undefined,
  text: string,
  options: {
    asQuote?: boolean;
    blockType?: 'quote' | 'math' | 'image';
    imageUrl?: string;
    caption?: string;
    heading?: string;
    bgColor?: NotebookColorKey;
    textColor?: NotebookColorKey;
    addTrailingParagraph?: boolean;
    insertBefore?: boolean;
  } = {}
): { blocks: NotebookBlock[]; quoteBlockId: string; focusBlockId: string } {
  const safeBlocks = ensureInitialBlocks(blocks);
  const trimmed = text.trim();
  if (!trimmed && options.blockType !== 'image') {
    const fallbackId = safeBlocks[safeBlocks.length - 1]?.id || '';
    return { blocks: safeBlocks, quoteBlockId: fallbackId, focusBlockId: fallbackId };
  }

  const additions: NotebookBlock[] = [];
  if (options.heading) {
    additions.push(createBlock('heading3', { text: options.heading }));
  }
  const resolvedType: NotebookBlockType = options.blockType
    ? options.blockType
    : options.asQuote
      ? 'quote'
      : 'paragraph';
  const clipBlock = createBlock(resolvedType, {
    text: resolvedType === 'image' ? '' : trimmed,
    imageUrl: resolvedType === 'image' ? (options.imageUrl || '') : '',
    caption: resolvedType === 'image' ? (options.caption ?? trimmed) : '',
    bgColor: options.bgColor ?? (resolvedType === 'quote' ? 'yellow' : 'default'),
    textColor: options.textColor ?? 'default',
  });
  additions.push(clipBlock);

  const trailing = options.addTrailingParagraph ? createBlock('paragraph') : null;
  if (trailing) {
    additions.push(trailing);
  }

  const targetIdx = afterBlockId ? safeBlocks.findIndex((b) => b.id === afterBlockId) : -1;
  const targetBlock = targetIdx >= 0 ? safeBlocks[targetIdx] : null;
  const visibleBlocks = safeBlocks.filter((b) => !isOverlayInkBlock(b));
  const overlayBlocks = safeBlocks.filter((b) => isOverlayInkBlock(b));
  let next: NotebookBlock[];
  let focusBlockId = trailing ? trailing.id : clipBlock.id;

  if (options.insertBefore) {
    if (
      targetBlock &&
      targetBlock.type === 'paragraph' &&
      !targetBlock.text.trim() &&
      visibleBlocks.length === 1 &&
      visibleBlocks[0].id === targetBlock.id
    ) {
      next = [...additions, ...overlayBlocks];
    } else if (
      targetIdx >= 0 &&
      targetBlock &&
      targetBlock.type === 'paragraph' &&
      !targetBlock.text.trim() &&
      trailing
    ) {
      next = [...safeBlocks];
      next.splice(targetIdx, 0, ...additions.slice(0, -1));
      focusBlockId = targetBlock.id;
    } else if (targetIdx >= 0) {
      next = [...safeBlocks];
      next.splice(targetIdx, 0, ...additions);
    } else {
      next = [...additions, ...safeBlocks];
    }

    return {
      blocks: next,
      quoteBlockId: clipBlock.id,
      focusBlockId,
    };
  }

  if (
    targetBlock &&
    targetBlock.type === 'paragraph' &&
    !targetBlock.text.trim() &&
    safeBlocks.length === 1
  ) {
    next = [...additions];
  } else if (targetIdx >= 0) {
    next = [...safeBlocks];
    next.splice(targetIdx + 1, 0, ...additions);
  } else if (
    safeBlocks.length === 1 &&
    safeBlocks[0].type === 'paragraph' &&
    !safeBlocks[0].text.trim()
  ) {
    next = [...additions];
  } else {
    next = [...safeBlocks, ...additions];
  }

  return {
    blocks: next,
    quoteBlockId: clipBlock.id,
    focusBlockId,
  };
}

export function appendClipToBlocks(
  blocks: NotebookBlock[],
  text: string,
  options: {
    asQuote?: boolean;
    heading?: string;
    afterBlockId?: string | null;
    bgColor?: NotebookColorKey;
    textColor?: NotebookColorKey;
  } = {}
): NotebookBlock[] {
  return insertClipAfterBlock(blocks, options.afterBlockId ?? null, text, {
    asQuote: options.asQuote,
    heading: options.heading,
    bgColor: options.bgColor,
    textColor: options.textColor,
    addTrailingParagraph: false,
  }).blocks;
}

export async function compressImageToDataUrl(
  file: File,
  maxDimension = 1100,
  maxBytes = 750_000
): Promise<string> {
  if (!file.type.startsWith('image/')) {
    throw new Error('Please select an image file (PNG, JPEG, or WebP).');
  }
  const rawUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('Could not read image file.'));
    reader.readAsDataURL(file);
  });

  if (typeof Image === 'undefined' || typeof document === 'undefined') {
    return rawUrl;
  }

  const img = await new Promise<HTMLImageElement>((resolve, reject) => {
    const el = new Image();
    el.onload = () => resolve(el);
    el.onerror = () => reject(new Error('Could not decode image.'));
    el.src = rawUrl;
  });

  const scale = Math.min(1, maxDimension / Math.max(img.width || 1, img.height || 1));
  const width = Math.max(1, Math.round((img.width || 1) * scale));
  const height = Math.max(1, Math.round((img.height || 1) * scale));

  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (!ctx) return rawUrl;
  ctx.drawImage(img, 0, 0, width, height);

  let quality = 0.86;
  let encoded = canvas.toDataURL('image/webp', quality);
  if (!encoded.startsWith('data:image/webp')) {
    encoded = canvas.toDataURL('image/jpeg', quality);
  }
  while (encoded.length > maxBytes * 1.37 && quality > 0.45) {
    quality -= 0.12;
    encoded = canvas.toDataURL('image/jpeg', quality);
  }
  if (encoded.length > maxBytes * 1.45) {
    throw new Error('Image is too large even after compression.');
  }
  return encoded;
}

export interface ExportAnnotationItem {
  kind?: string;
  quote?: string;
  body?: string;
  color?: string;
  section_path?: string;
  created_at?: string;
}

export function notebookMarkdownFilename(paperTitle: string, paperKey: string): string {
  const base = (paperTitle || paperKey || 'semagist-notes')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64);
  return `${base || `paper-${paperKey}`}-notes.md`;
}

export function downloadMarkdownFile(filename: string, content: string): boolean {
  if (typeof document === 'undefined' || typeof URL === 'undefined' || !URL.createObjectURL) {
    return false;
  }
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename.endsWith('.md') ? filename : `${filename}.md`;
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  return true;
}

export function exportNotebookToMarkdown(doc: {
  paper_title: string;
  paper_key: string;
  canonical_url: string;
  blocks: NotebookBlock[];
  annotations?: ExportAnnotationItem[];
}): string {
  const lines: string[] = [];
  lines.push(`# ${doc.paper_title || `arXiv:${doc.paper_key}`}`);
  lines.push(`Source: ${doc.canonical_url || `https://arxiv.org/html/${doc.paper_key}`}`);
  lines.push('');

  doc.blocks.forEach((b, idx) => {
    const pad = '  '.repeat(b.indent ?? 0);
    switch (b.type) {
      case 'heading1':
        if (b.text.trim()) lines.push(`# ${b.text.trim()}`, '');
        break;
      case 'heading2':
        if (b.text.trim()) lines.push(`## ${b.text.trim()}`, '');
        break;
      case 'heading3':
        if (b.text.trim()) lines.push(`### ${b.text.trim()}`, '');
        break;
      case 'bullet':
        if (b.text.trim()) lines.push(`${pad}- ${b.text.trim()}`);
        break;
      case 'numbered':
        if (b.text.trim()) lines.push(`${pad}${computeNumberedIndex(doc.blocks, idx)}. ${b.text.trim()}`);
        break;
      case 'todo':
        if (b.text.trim()) lines.push(`${pad}- [${b.checked ? 'x' : ' '}] ${b.text.trim()}`);
        break;
      case 'quote':
        if (b.text.trim()) lines.push(`> ${b.text.trim().replace(/\n/g, '\n> ')}`, '');
        break;
      case 'callout':
        if (b.text.trim()) lines.push(`> **Note:** ${b.text.trim().replace(/\n/g, '\n> ')}`, '');
        break;
      case 'code':
        if (b.text.trim()) lines.push('```', b.text.trim(), '```', '');
        break;
      case 'math':
        if (b.text.trim()) lines.push('$$', b.text.trim(), '$$', '');
        break;
      case 'image':
        if (b.imageUrl) {
          lines.push(`![${b.caption?.trim() || 'Note image'}](${b.imageUrl})`, '');
        }
        break;
      case 'sketch':
        if (b.strokes && b.strokes.length > 0) {
          const cap = b.caption?.trim();
          const label = cap && cap !== OVERLAY_SKETCH_CAPTION ? `: ${cap}` : '';
          lines.push(`_[Hand-drawn sketch${label}]_`, '');
        }
        break;
      case 'divider':
        lines.push('---', '');
        break;
      case 'paragraph':
      default:
        if (b.text.trim()) lines.push(b.text.trim(), '');
        break;
    }
  });

  const meaningfulNotes = (doc.annotations || []).filter(
    (ann) => Boolean(ann.body?.trim() || ann.quote?.trim())
  );
  if (meaningfulNotes.length > 0) {
    lines.push('', '## Paper Notes & Highlights', '');
    meaningfulNotes.forEach((ann) => {
      const quote = ann.quote?.trim();
      const body = ann.body?.trim();
      const section = ann.section_path?.trim();
      if (section) {
        lines.push(`*${section}*`, '');
      }
      if (quote) {
        lines.push(`> ${quote.replace(/\n/g, '\n> ')}`, '');
      }
      if (body) {
        lines.push(quote ? `**Note:** ${body}` : `- ${body}`, '');
      }
    });
  }

  return lines.join('\n').trim() + '\n';
}
