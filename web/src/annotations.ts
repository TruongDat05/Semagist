import { getAccountToken, notifySessionExpired } from './account-api.ts';
import { apiUrl } from './environment.ts';

export type AnnotationKind = 'highlight' | 'bold' | 'underline' | 'note' | 'area' | 'ink';
export type AnnotationColor = 'amber' | 'moss' | 'sky' | 'rose';
export type AnnotationTool = 'select' | 'highlight' | 'underline' | 'note' | 'area' | 'ink' | 'eraser';

export interface AreaGeometry {
  anchorId: string;
  anchorPath: number[];
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface InkGeometry {
  anchorId: string;
  anchorPath: number[];
  strokes: [number, number][][];
  strokeWidth?: number;
}

export type SpatialGeometry = AreaGeometry | InkGeometry;

export const ANNOTATION_COLORS: readonly { id: AnnotationColor; label: string }[] = [
  { id: 'amber', label: 'Amber' },
  { id: 'moss', label: 'Cobalt' },
  { id: 'sky', label: 'Sky' },
  { id: 'rose', label: 'Rose' },
];

export const MAX_QUOTE_LENGTH = 2000;
export const MAX_NOTE_LENGTH = 4000;
const CONTEXT_WINDOW = 64;

export interface TextQuoteSelector {
  quote: string;
  prefix: string;
  suffix: string;
  start: number | null;
  end: number | null;
}

export interface AnnotationRecord {
  annotation_id: string;
  paper_key: string;
  kind: AnnotationKind;
  quote: string;
  prefix: string;
  suffix: string;
  start_offset: number | null;
  end_offset: number | null;
  body: string;
  color: AnnotationColor;
  geometry_json?: string;
  created_at: string;
  updated_at: string;
}

export interface ResolvedAnnotation extends AnnotationRecord {
  resolvedStart: number | null;
  resolvedEnd: number | null;
  anchored: boolean;
}

export interface ReadingStateRecord {
  paper_key: string;
  anchor: string;
  scroll_ratio: number;
  font_size: number;
  updated_at: string | null;
}

export interface SelectionRect {
  top: number;
  left: number;
  bottom: number;
  right: number;
  width: number;
  height: number;
}

export interface SelectionDraft {
  selector: TextQuoteSelector;
  rect: SelectionRect;
  tooLong: boolean;
  /** Quote for notes with the paper's math kept as LaTeX ($…$, from MathML alttext) instead of flattened glyphs ("1dk"). */
  readableQuote?: string;
  inputMode?: 'mouse' | 'pen' | 'touch';
}

/** LaTeX source of a MathML element (arXiv/LaTeXML keep it in alttext or a TeX annotation). */
export function mathElementTex(math: Element): string {
  const raw =
    math.getAttribute('alttext') ||
    math.querySelector('annotation[encoding="application/x-tex"]')?.textContent ||
    math.getAttribute('data-tex') ||
    '';
  return raw.replace(/^\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle)\s*/g, '').trim();
}

/** Inline-math delimiters for a TeX fragment, or display delimiters for display equations. */
export function wrapTex(tex: string, display = false): string {
  return display ? `\n$$${tex}$$\n` : `$${tex}$`;
}

/** Text of a range in which each <math> element is written as its LaTeX source, so notes can render it. */
export function readableRangeText(range: Range): string {
  const closestMath = (node: Node | null): Element | null =>
    (node instanceof Element ? node : node?.parentElement ?? null)?.closest('math') ?? null;

  const commonMath = closestMath(range.commonAncestorContainer);
  if (commonMath) {
    const tex = mathElementTex(commonMath);
    const isDisplay =
      commonMath.getAttribute('display') === 'block' ||
      Boolean(commonMath.closest('table.ltx_equation, table.ltx_equationgroup, .ltx_equation, .ltx_equationgroup'));
    return (tex ? wrapTex(tex, isDisplay) : (commonMath.textContent ?? '')).trim();
  }

  const workingRange = range.cloneRange();
  const startMath = closestMath(range.startContainer);
  if (startMath) workingRange.setStartBefore(startMath);
  const endMath = closestMath(range.endContainer);
  if (endMath) workingRange.setEndAfter(endMath);

  const fragment = workingRange.cloneContents();
  const mathNodes = [...fragment.querySelectorAll('math')];
  mathNodes.forEach((math) => {
    const tex = mathElementTex(math);
    const isDisplay =
      math.getAttribute('display') === 'block' ||
      Boolean(math.closest('table.ltx_equation, table.ltx_equationgroup, .ltx_equation, .ltx_equationgroup'));
    math.replaceWith(document.createTextNode(tex ? wrapTex(tex, isDisplay) : (math.textContent ?? '')));
  });
  fragment.querySelectorAll(EXCLUDED_TEXT_ANCESTORS).forEach((node) => node.remove());
  // If user selected a display equation cell together with its equation number, strip standalone eqno when no prose exists.
  if (mathNodes.length > 0) {
    const eqnos = [...fragment.querySelectorAll('.ltx_eqn_eqno')];
    if (eqnos.length > 0) {
      const cloneNoEqno = fragment.cloneNode(true) as DocumentFragment;
      cloneNoEqno.querySelectorAll('.ltx_eqn_eqno').forEach((n) => n.remove());
      const withoutEqno = (cloneNoEqno.textContent ?? '').replace(/\s+/g, '');
      if (withoutEqno.startsWith('$') && withoutEqno.endsWith('$')) {
        eqnos.forEach((n) => n.remove());
      }
    }
  }
  return (fragment.textContent ?? '').replace(/[ \t\r\f\v]+/g, ' ').replace(/ ?\n ?/g, '\n').replace(/\n{2,}/g, '\n').trim();
}

export interface CreateAnnotationInput {
  paper_key: string;
  kind: AnnotationKind;
  quote?: string;
  prefix?: string;
  suffix?: string;
  start_offset?: number | null;
  end_offset?: number | null;
  body?: string;
  color?: AnnotationColor;
  geometry_json?: string;
}

export interface UpdateAnnotationInput {
  body?: string;
  color?: AnnotationColor;
}

export interface SaveReadingStateInput {
  paper_key: string;
  anchor: string;
  scroll_ratio: number;
  font_size: number;
}

export class AnnotationAuthError extends Error {
  constructor(message = 'Sign in to save highlights and notes.') {
    super(message);
    this.name = 'AnnotationAuthError';
  }
}

async function requireToken(): Promise<string> {
  const token = (await getAccountToken())?.trim() ?? '';
  if (!token) {
    throw new AnnotationAuthError('Sign in to save highlights and notes.');
  }
  return token;
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { signal?: AbortSignal; keepalive?: boolean } = {},
): Promise<T> {
  const token = await requireToken();
  const headers = new Headers(options.headers);
  headers.set('Authorization', `Bearer ${token}`);
  if (options.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const response = await fetch(apiUrl(`/api/v1${path}`), {
    ...options,
    headers,
  });

  if (response.status === 401) {
    notifySessionExpired(token);
    throw new AnnotationAuthError('Sign in to save highlights and notes.');
  }

  if (!response.ok) {
    let detail = 'Could not save your changes. Please try again.';
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === 'string' && payload.detail.trim()) {
        detail = payload.detail.trim();
      }
    } catch {
      // Keep fallback message for non-JSON responses.
    }
    throw new Error(detail);
  }

  return response.json() as Promise<T>;
}

export function listAnnotations(paperKey: string, signal?: AbortSignal): Promise<AnnotationRecord[]> {
  const query = new URLSearchParams({ paper_key: paperKey });
  return requestJson<AnnotationRecord[]>(`/annotations?${query.toString()}`, { method: 'GET', signal });
}

export function createAnnotation(
  input: CreateAnnotationInput,
  signal?: AbortSignal,
): Promise<AnnotationRecord> {
  return requestJson<AnnotationRecord>('/annotations', {
    method: 'POST',
    signal,
    body: JSON.stringify({
      paper_key: input.paper_key,
      kind: input.kind,
      quote: input.quote ?? '',
      prefix: input.prefix ?? '',
      suffix: input.suffix ?? '',
      start_offset: input.start_offset ?? null,
      end_offset: input.end_offset ?? null,
      body: input.body ?? '',
      color: input.color ?? 'amber',
      ...(input.geometry_json ? { geometry_json: input.geometry_json } : {}),
    }),
  });
}

export function updateAnnotation(
  annotationId: string,
  input: UpdateAnnotationInput,
  signal?: AbortSignal,
): Promise<AnnotationRecord> {
  return requestJson<AnnotationRecord>(`/annotations/${encodeURIComponent(annotationId)}`, {
    method: 'PATCH',
    signal,
    body: JSON.stringify(input),
  });
}

export function deleteAnnotation(annotationId: string, signal?: AbortSignal): Promise<{ status: string }> {
  return requestJson<{ status: string }>(`/annotations/${encodeURIComponent(annotationId)}`, {
    method: 'DELETE',
    signal,
  });
}

export function getReadingState(paperKey: string, signal?: AbortSignal): Promise<ReadingStateRecord> {
  const query = new URLSearchParams({ paper_key: paperKey });
  return requestJson<ReadingStateRecord>(`/annotations/reading-state?${query.toString()}`, {
    method: 'GET',
    signal,
  });
}

export function saveReadingState(
  input: SaveReadingStateInput,
  options: { signal?: AbortSignal; keepalive?: boolean } = {},
): Promise<ReadingStateRecord> {
  return requestJson<ReadingStateRecord>('/annotations/reading-state', {
    method: 'PUT',
    signal: options.signal,
    keepalive: options.keepalive,
    body: JSON.stringify({
      paper_key: input.paper_key,
      anchor: input.anchor,
      scroll_ratio: Math.min(1, Math.max(0, Number.isFinite(input.scroll_ratio) ? input.scroll_ratio : 0)),
      font_size: Math.round(input.font_size),
    }),
  });
}

export function computeSourceHash(paperKey: string, fullText: string): string {
  // Deterministic FNV-1a 64-bit hash (two 32-bit lanes) for source version tracking.
  let h1 = 0x811c9dc5;
  let h2 = 0x9e3779b9;
  const input = `${paperKey}\n${fullText}`;
  for (let i = 0; i < input.length; i += 1) {
    const code = input.charCodeAt(i);
    h1 ^= code;
    h1 = Math.imul(h1, 0x01000193);
    h2 ^= code + (i & 0xff);
    h2 = Math.imul(h2, 0x85ebca6b);
  }
  return `${(h1 >>> 0).toString(16).padStart(8, '0')}${(h2 >>> 0).toString(16).padStart(8, '0')}`;
}

interface TextSegment {
  node: Text;
  start: number;
  end: number;
}

const EXCLUDED_TEXT_ANCESTORS = 'annotation, annotation-xml, script, style, title, desc, [data-pl-ann-ui]';
const UNWRAPPABLE_PARENTS = new Set(['TABLE', 'TBODY', 'THEAD', 'TFOOT', 'TR', 'COLGROUP', 'COL']);

export function collectTextSegments(sourceRoot: Element): { segments: TextSegment[]; fullText: string } {
  const segments: TextSegment[] = [];
  const parts: string[] = [];
  let offset = 0;

  const walker = document.createTreeWalker(sourceRoot, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent) return NodeFilter.FILTER_REJECT;
      if (parent.closest(EXCLUDED_TEXT_ANCESTORS)) return NodeFilter.FILTER_REJECT;
      if (!node.nodeValue) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });

  let current = walker.nextNode();
  while (current) {
    const textNode = current as Text;
    const value = textNode.nodeValue ?? '';
    if (value.length > 0) {
      segments.push({ node: textNode, start: offset, end: offset + value.length });
      parts.push(value);
      offset += value.length;
    }
    current = walker.nextNode();
  }

  return { segments, fullText: parts.join('') };
}

type ShadowRootWithSelection = ShadowRoot & {
  getSelection?: () => Selection | null;
};

type SelectionWithComposed = Selection & {
  getComposedRanges?: (options?: { shadowRoots?: ShadowRoot[] }) => StaticRange[];
};

export function getSelectionRangeInShadow(shadowRoot: ShadowRoot): Range | null {
  // 1. Chrome/Blink shadowRoot.getSelection()
  const shadowSel = (shadowRoot as ShadowRootWithSelection).getSelection?.();
  if (shadowSel && shadowSel.rangeCount > 0) {
    const range = shadowSel.getRangeAt(0);
    if (!range.collapsed && shadowRoot.contains(range.commonAncestorContainer)) {
      return range.cloneRange();
    }
  }

  // 2. Standard Selection.getComposedRanges({ shadowRoots: [shadowRoot] }) + Safari 17 variadic signature
  const docSel = window.getSelection() as SelectionWithComposed | null;
  if (docSel && typeof docSel.getComposedRanges === 'function') {
    const extractComposed = (composed: StaticRange[] | undefined): Range | null => {
      if (!composed || composed.length === 0) return null;
      const sr = composed[0];
      if (!sr.collapsed && shadowRoot.contains(sr.startContainer) && shadowRoot.contains(sr.endContainer)) {
        const range = document.createRange();
        range.setStart(sr.startContainer, sr.startOffset);
        range.setEnd(sr.endContainer, sr.endOffset);
        if (!range.collapsed) return range;
      }
      return null;
    };
    try {
      const range = extractComposed(docSel.getComposedRanges({ shadowRoots: [shadowRoot] }));
      if (range) return range;
    } catch {
      // Fall through to Safari 17 variadic signature or window.getSelection fallback.
    }
    try {
      const variadic = docSel.getComposedRanges as unknown as (...roots: ShadowRoot[]) => StaticRange[];
      const range = extractComposed(variadic.call(docSel, shadowRoot));
      if (range) return range;
    } catch {
      // Ignore browsers where getComposedRanges throws for detached nodes.
    }
  }

  // 3. Fallback when window.getSelection() already exposes shadow DOM nodes
  if (docSel && docSel.rangeCount > 0) {
    const range = docSel.getRangeAt(0);
    if (!range.collapsed && shadowRoot.contains(range.commonAncestorContainer)) {
      return range.cloneRange();
    }
  }

  return null;
}

export function clearShadowSelection(shadowRoot: ShadowRoot | null): void {
  if (shadowRoot) {
    try {
      (shadowRoot as ShadowRootWithSelection).getSelection?.()?.removeAllRanges();
    } catch {
      // Ignore
    }
  }
  try {
    window.getSelection()?.removeAllRanges();
  } catch {
    // Ignore
  }
}

function resolveBoundaryOffset(
  segments: TextSegment[],
  container: Node,
  containerOffset: number,
  isEnd: boolean,
): number | null {
  if (segments.length === 0) return null;

  if (container.nodeType === Node.TEXT_NODE) {
    const seg = segments.find((item) => item.node === container);
    if (seg) {
      return seg.start + Math.min(Math.max(0, containerOffset), seg.end - seg.start);
    }
  }

  const boundaryRange = document.createRange();
  try {
    boundaryRange.setStart(container, containerOffset);
    boundaryRange.collapse(true);
  } catch {
    return null;
  }

  if (!isEnd) {
    for (const seg of segments) {
      const cmpEnd = boundaryRange.comparePoint(seg.node, seg.end - seg.start);
      if (cmpEnd > 0) {
        return seg.start;
      }
    }
    return segments[segments.length - 1].end;
  }

  for (let i = segments.length - 1; i >= 0; i -= 1) {
    const seg = segments[i];
    const cmpStart = boundaryRange.comparePoint(seg.node, 0);
    if (cmpStart < 0) {
      return seg.end;
    }
  }
  return segments[0].start;
}

export function extractSelectionDraft(
  shadowRoot: ShadowRoot,
  sourceRoot: Element,
): SelectionDraft | null {
  const range = getSelectionRangeInShadow(shadowRoot);
  if (!range || !sourceRoot.contains(range.commonAncestorContainer)) {
    return null;
  }

  const { segments, fullText } = collectTextSegments(sourceRoot);
  if (segments.length === 0) return null;

  const rawStart = resolveBoundaryOffset(segments, range.startContainer, range.startOffset, false);
  const rawEnd = resolveBoundaryOffset(segments, range.endContainer, range.endOffset, true);
  if (rawStart === null || rawEnd === null || rawEnd <= rawStart) {
    return null;
  }

  let start = rawStart;
  let end = rawEnd;
  while (start < end && /\s/.test(fullText[start])) start += 1;
  while (end > start && /\s/.test(fullText[end - 1])) end -= 1;

  const quote = fullText.slice(start, end);
  if (!quote.trim()) return null;

  const rawRect = range.getBoundingClientRect();
  const rectSource =
    rawRect.width > 0 || rawRect.height > 0 ? rawRect : range.getClientRects()[0] ?? rawRect;

  return {
    selector: {
      quote,
      prefix: fullText.slice(Math.max(0, start - CONTEXT_WINDOW), start),
      suffix: fullText.slice(end, Math.min(fullText.length, end + CONTEXT_WINDOW)),
      start,
      end,
    },
    rect: {
      top: rectSource.top,
      left: rectSource.left,
      bottom: rectSource.bottom,
      right: rectSource.right,
      width: rectSource.width,
      height: rectSource.height,
    },
    tooLong: quote.length > MAX_QUOTE_LENGTH,
    readableQuote: readableRangeText(range) || undefined,
  };
}

function commonSuffixLength(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  let matched = 0;
  while (matched < limit && a[a.length - 1 - matched] === b[b.length - 1 - matched]) {
    matched += 1;
  }
  return matched;
}

function commonPrefixLength(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  let matched = 0;
  while (matched < limit && a[matched] === b[matched]) {
    matched += 1;
  }
  return matched;
}

function findNormalizedWhitespaceMatch(
  fullText: string,
  quote: string,
  prefix: string,
  suffix: string,
  hintStart: number | null,
): { start: number; end: number } | null {
  const collapsedChars: string[] = [];
  const rawIndices: number[] = [];
  let inSpace = false;

  for (let i = 0; i < fullText.length; i += 1) {
    const ch = fullText[i];
    if (/\s/.test(ch)) {
      if (!inSpace && collapsedChars.length > 0) {
        collapsedChars.push(' ');
        rawIndices.push(i);
        inSpace = true;
      }
    } else {
      collapsedChars.push(ch);
      rawIndices.push(i);
      inSpace = false;
    }
  }

  const normalizedText = collapsedChars.join('');
  const normalizedQuote = quote.replace(/\s+/g, ' ').trim();
  if (!normalizedQuote) return null;

  let bestScore = -1;
  let bestSpan: { start: number; end: number } | null = null;
  let searchFrom = 0;
  let attempts = 0;

  while (attempts < 80) {
    const idx = normalizedText.indexOf(normalizedQuote, searchFrom);
    if (idx === -1) break;
    attempts += 1;
    searchFrom = idx + 1;

    const rawStart = rawIndices[idx];
    const lastNormIdx = idx + normalizedQuote.length - 1;
    let rawEnd = rawIndices[lastNormIdx] + 1;
    while (rawEnd < fullText.length && /\s/.test(fullText[rawEnd]) && !/\s/.test(quote[quote.length - 1])) {
      break;
    }

    const before = fullText.slice(Math.max(0, rawStart - prefix.length), rawStart);
    const after = fullText.slice(rawEnd, Math.min(fullText.length, rawEnd + suffix.length));
    const contextScore =
      commonSuffixLength(before, prefix) * 2 + commonPrefixLength(after, suffix) * 2;
    const distancePenalty =
      hintStart !== null ? Math.min(50, Math.abs(rawStart - hintStart) / 200) : 0;
    const score = contextScore - distancePenalty;

    if (score > bestScore) {
      bestScore = score;
      bestSpan = { start: rawStart, end: rawEnd };
    }
  }

  return bestSpan;
}

export function isSpatialAnnotation(ann: Pick<AnnotationRecord, 'kind'>): boolean {
  return ann.kind === 'area' || ann.kind === 'ink';
}

export function parseSpatialGeometry(raw?: string): SpatialGeometry | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<AreaGeometry & InkGeometry>;
    if (!parsed || typeof parsed !== 'object') return null;
    if (typeof parsed.anchorId !== 'string' || !Array.isArray(parsed.anchorPath)) return null;
    if (typeof parsed.x === 'number' && typeof parsed.y === 'number' && typeof parsed.w === 'number' && typeof parsed.h === 'number') {
      return {
        anchorId: parsed.anchorId,
        anchorPath: parsed.anchorPath,
        x: parsed.x,
        y: parsed.y,
        w: parsed.w,
        h: parsed.h,
      };
    }
    if (Array.isArray(parsed.strokes) && parsed.strokes.length > 0) {
      return {
        anchorId: parsed.anchorId,
        anchorPath: parsed.anchorPath,
        strokes: parsed.strokes,
        strokeWidth: typeof parsed.strokeWidth === 'number' ? parsed.strokeWidth : 2.4,
      };
    }
    return null;
  } catch {
    return null;
  }
}

function elementPathFromRoot(root: Element, target: Element): number[] {
  const path: number[] = [];
  let current: Element | null = target;
  while (current && current !== root) {
    const parent: Element | null = current.parentElement;
    if (!parent) break;
    const siblings = [...parent.children].filter((c) => !c.hasAttribute('data-pl-ann-ui'));
    const idx = siblings.indexOf(current);
    if (idx < 0) break;
    path.unshift(idx);
    current = parent;
  }
  return path;
}

export function resolveSpatialAnchorElement(sourceRoot: Element, geometry: SpatialGeometry): Element | null {
  if (geometry.anchorId) {
    const rootNode = sourceRoot.getRootNode();
    if (rootNode instanceof ShadowRoot || rootNode instanceof Document) {
      const byId = rootNode.getElementById(geometry.anchorId);
      if (byId && sourceRoot.contains(byId)) return byId;
    }
    const local = sourceRoot.querySelector(`[id="${CSS.escape(geometry.anchorId)}"]`);
    if (local) return local;
  }
  let current: Element = sourceRoot;
  for (const idx of geometry.anchorPath) {
    const children = [...current.children].filter((c) => !c.hasAttribute('data-pl-ann-ui'));
    if (idx < 0 || idx >= children.length) return null;
    current = children[idx];
  }
  return current === sourceRoot ? sourceRoot : current;
}

const SPATIAL_ANCHOR_SELECTOR =
  'figure, table.ltx_tabular, table.ltx_equation, table.ltx_equationgroup, .ltx_equation, .ltx_equationgroup, svg.ltx_picture, img, .ltx_p, .ltx_para, .ltx_bibitem, h1, h2, h3, h4, section, [id]';

export function captureSpatialAnchor(
  sourceRoot: Element,
  clientX: number,
  clientY: number,
): { element: Element; anchorId: string; anchorPath: number[] } {
  const rootNode = sourceRoot.getRootNode();
  let hit: Element | null = null;
  if (rootNode instanceof ShadowRoot || rootNode instanceof Document) {
    const stack = rootNode.elementsFromPoint(clientX, clientY);
    for (const candidate of stack) {
      if (candidate.closest('[data-pl-ann-ui]') || !sourceRoot.contains(candidate)) continue;
      const preferred = candidate.closest(SPATIAL_ANCHOR_SELECTOR);
      if (preferred && sourceRoot.contains(preferred) && preferred !== sourceRoot) {
        hit = preferred;
        break;
      }
      if (candidate !== sourceRoot) {
        hit = candidate;
        break;
      }
    }
  }
  if (!hit) {
    // Only snap to a nearby block if the pointer was vertically aligned inside an inner block's column;
    // clicks/draws in outer left/right/bottom margin whitespace anchor directly to sourceRoot.
    const sourceRect = sourceRoot.getBoundingClientRect();
    const firstContent = sourceRoot.querySelector<HTMLElement>('.ltx_document, article, section, p, .ltx_p');
    const contentRect = firstContent?.getBoundingClientRect() ?? sourceRect;
    const insideContentHorizontally = clientX >= contentRect.left && clientX <= contentRect.right;
    if (insideContentHorizontally) {
      const blocks = [...sourceRoot.querySelectorAll(SPATIAL_ANCHOR_SELECTOR)].filter(
        (el) => !el.closest('[data-pl-ann-ui]'),
      );
      let bestDist = Infinity;
      for (const block of blocks) {
        const rect = block.getBoundingClientRect();
        if (rect.height <= 0 || rect.width <= 0) continue;
        const dy = clientY < rect.top ? rect.top - clientY : clientY > rect.bottom ? clientY - rect.bottom : 0;
        const dx = clientX < rect.left ? rect.left - clientX : clientX > rect.right ? clientX - rect.right : 0;
        const dist = dy * 2 + dx;
        if (dist < bestDist) {
          bestDist = dist;
          hit = block;
        }
      }
    }
  }
  const element = hit ?? sourceRoot;
  const anchorId = element.id || element.closest('[id]')?.id || '';
  const anchorTarget = anchorId && element.id === anchorId ? element : element;
  return {
    element: anchorTarget,
    anchorId: anchorTarget.id || '',
    anchorPath: elementPathFromRoot(sourceRoot, anchorTarget),
  };
}

export function resolveAnnotation(ann: AnnotationRecord, fullText: string): ResolvedAnnotation {
  if (isSpatialAnnotation(ann)) {
    const geom = parseSpatialGeometry(ann.geometry_json);
    return { ...ann, resolvedStart: null, resolvedEnd: null, anchored: Boolean(geom) };
  }
  if (!ann.quote) {
    return { ...ann, resolvedStart: null, resolvedEnd: null, anchored: true };
  }

  const { quote, prefix, suffix, start_offset: hintStart, end_offset: hintEnd } = ann;

  // 1. Exact offset fast-path
  if (
    hintStart !== null &&
    hintEnd !== null &&
    hintStart >= 0 &&
    hintEnd <= fullText.length &&
    fullText.slice(hintStart, hintEnd) === quote
  ) {
    return { ...ann, resolvedStart: hintStart, resolvedEnd: hintEnd, anchored: true };
  }

  // 2. Exact quote search scored by prefix + suffix + offset proximity
  let bestIdx = -1;
  let bestScore = -Infinity;
  let searchFrom = 0;
  let matches = 0;

  while (matches < 100) {
    const idx = fullText.indexOf(quote, searchFrom);
    if (idx === -1) break;
    matches += 1;
    searchFrom = idx + 1;

    const before = fullText.slice(Math.max(0, idx - prefix.length), idx);
    const after = fullText.slice(
      idx + quote.length,
      Math.min(fullText.length, idx + quote.length + suffix.length),
    );
    const prefixScore = prefix ? commonSuffixLength(before, prefix) : 0;
    const suffixScore = suffix ? commonPrefixLength(after, suffix) : 0;
    const distancePenalty =
      hintStart !== null ? Math.min(40, Math.abs(idx - hintStart) / 250) : 0;
    const score = prefixScore * 3 + suffixScore * 3 - distancePenalty;

    if (score > bestScore) {
      bestScore = score;
      bestIdx = idx;
    }
  }

  if (bestIdx !== -1) {
    return {
      ...ann,
      resolvedStart: bestIdx,
      resolvedEnd: bestIdx + quote.length,
      anchored: true,
    };
  }

  // 3. Whitespace-normalized fallback
  const fuzzy = findNormalizedWhitespaceMatch(fullText, quote, prefix, suffix, hintStart);
  if (fuzzy) {
    return {
      ...ann,
      resolvedStart: fuzzy.start,
      resolvedEnd: fuzzy.end,
      anchored: true,
    };
  }

  return { ...ann, resolvedStart: null, resolvedEnd: null, anchored: false };
}

export function resolveAnnotations(
  annotations: AnnotationRecord[],
  fullText: string,
): ResolvedAnnotation[] {
  return annotations.map((ann) => resolveAnnotation(ann, fullText));
}

export function clearAnnotationsFromSource(sourceRoot: Element): void {
  const parents = new Set<Element>();
  const marks = sourceRoot.querySelectorAll('mark.pl-ann[data-pl-user-ann="true"]');
  marks.forEach((mark) => {
    const parent = mark.parentElement;
    if (parent) parents.add(parent);
    const fragment = document.createDocumentFragment();
    while (mark.firstChild) {
      fragment.appendChild(mark.firstChild);
    }
    mark.replaceWith(fragment);
  });
  parents.forEach((parent) => parent.normalize());

  sourceRoot.querySelectorAll('math[data-pl-ann-math]').forEach((mathEl) => {
    mathEl.removeAttribute('data-pl-ann-math');
    mathEl.classList.remove(
      'pl-ann-math',
      'pl-ann-color-amber',
      'pl-ann-color-moss',
      'pl-ann-color-sky',
      'pl-ann-color-rose',
      'pl-ann-active',
    );
  });
}

function choosePrimaryAnnotation(
  items: ResolvedAnnotation[],
  activeAnnotationId: string | null,
): ResolvedAnnotation {
  if (activeAnnotationId) {
    const active = items.find((item) => item.annotation_id === activeAnnotationId);
    if (active) return active;
  }
  const priority: Record<AnnotationKind, number> = {
    note: 6,
    area: 5,
    ink: 4,
    highlight: 3,
    underline: 2,
    bold: 1,
  };
  return [...items].sort((a, b) => priority[b.kind] - priority[a.kind])[0];
}

export function applyAnnotationsToSource(
  sourceRoot: Element,
  annotations: AnnotationRecord[],
  activeAnnotationId: string | null = null,
): ResolvedAnnotation[] {
  clearAnnotationsFromSource(sourceRoot);
  const { segments, fullText } = collectTextSegments(sourceRoot);
  const resolved = resolveAnnotations(annotations, fullText);
  const activeIntervals = resolved.filter(
    (ann): ann is ResolvedAnnotation & { resolvedStart: number; resolvedEnd: number } =>
      ann.anchored && ann.resolvedStart !== null && ann.resolvedEnd !== null && ann.resolvedEnd > ann.resolvedStart,
  );

  if (activeIntervals.length === 0 || segments.length === 0) {
    return resolved;
  }

  const assignedElementIds = new Set<string>();

  for (const seg of segments) {
    const parent = seg.node.parentElement;
    if (!parent) continue;

    // Never inject HTML <mark> inside MathML, SVG, or structural table wrappers.
    const mathEl = parent.closest('math');
    if (mathEl) {
      const coveringMath = activeIntervals.filter(
        (iv) => iv.resolvedStart < seg.end && iv.resolvedEnd > seg.start,
      );
      if (coveringMath.length > 0) {
        const primary = choosePrimaryAnnotation(coveringMath, activeAnnotationId);
        mathEl.setAttribute('data-pl-ann-math', primary.annotation_id);
        mathEl.classList.add('pl-ann-math', `pl-ann-color-${primary.color}`);
        if (activeAnnotationId && coveringMath.some((c) => c.annotation_id === activeAnnotationId)) {
          mathEl.classList.add('pl-ann-active');
        }
      }
      continue;
    }

    if (parent.closest('svg') || UNWRAPPABLE_PARENTS.has(parent.tagName)) {
      continue;
    }

    const covering = activeIntervals.filter(
      (iv) => iv.resolvedStart < seg.end && iv.resolvedEnd > seg.start,
    );
    if (covering.length === 0) continue;

    const cutPoints = new Set<number>([0, seg.end - seg.start]);
    for (const iv of covering) {
      const localStart = Math.max(0, iv.resolvedStart - seg.start);
      const localEnd = Math.min(seg.end - seg.start, iv.resolvedEnd - seg.start);
      if (localStart > 0 && localStart < seg.end - seg.start) cutPoints.add(localStart);
      if (localEnd > 0 && localEnd < seg.end - seg.start) cutPoints.add(localEnd);
    }

    const sortedCuts = [...cutPoints].sort((a, b) => a - b);
    let currentNode: Text = seg.node;
    let consumed = 0;

    for (let i = 0; i < sortedCuts.length - 1; i += 1) {
      const sliceLocalStart = sortedCuts[i];
      const sliceLocalEnd = sortedCuts[i + 1];
      const sliceLen = sliceLocalEnd - sliceLocalStart;
      if (sliceLen <= 0) continue;

      const sliceTextNode = currentNode;
      if (sliceLen < (sliceTextNode.nodeValue?.length ?? 0)) {
        currentNode = sliceTextNode.splitText(sliceLen);
      }

      const sliceStart = seg.start + sliceLocalStart;
      const sliceEnd = seg.start + sliceLocalEnd;
      consumed += sliceLen;

      const sliceCovering = covering.filter(
        (iv) => iv.resolvedStart < sliceEnd && iv.resolvedEnd > sliceStart,
      );
      if (sliceCovering.length === 0) continue;

      const primary = choosePrimaryAnnotation(sliceCovering, activeAnnotationId);
      const colorCarrier =
        sliceCovering.find((c) => c.kind === 'highlight' || c.kind === 'note') ?? primary;

      const mark = document.createElement('mark');
      mark.className = 'pl-ann';
      mark.dataset.plUserAnn = 'true';
      mark.dataset.annId = primary.annotation_id;
      mark.dataset.annIds = sliceCovering.map((item) => item.annotation_id).join(',');

      if (sliceCovering.some((item) => item.kind === 'highlight')) mark.classList.add('pl-ann-highlight');
      if (sliceCovering.some((item) => item.kind === 'bold')) mark.classList.add('pl-ann-bold');
      if (sliceCovering.some((item) => item.kind === 'underline')) mark.classList.add('pl-ann-underline');
      if (sliceCovering.some((item) => item.kind === 'note')) mark.classList.add('pl-ann-note');

      mark.classList.add(`pl-ann-color-${colorCarrier.color}`);
      if (activeAnnotationId && sliceCovering.some((c) => c.annotation_id === activeAnnotationId)) {
        mark.classList.add('pl-ann-active');
      }

      if (!assignedElementIds.has(primary.annotation_id)) {
        assignedElementIds.add(primary.annotation_id);
        mark.id = `pl-user-ann-${primary.annotation_id}`;
        if (!parent.closest('a, button, [role="button"]')) {
          mark.tabIndex = 0;
          mark.setAttribute('role', 'button');
          const labelKind = primary.kind === 'note' ? 'Inline note' : primary.kind;
          mark.setAttribute('aria-label', `${labelKind}: ${primary.quote.slice(0, 80)}`);
        }
      }

      sliceTextNode.parentNode?.insertBefore(mark, sliceTextNode);
      mark.appendChild(sliceTextNode);
    }
    void consumed;
  }

  return resolved;
}

export function findAnnotationMark(shadowRoot: ShadowRoot | null, annotationId: string): HTMLElement | null {
  if (!shadowRoot) return null;
  const direct = shadowRoot.getElementById(`pl-user-ann-${annotationId}`);
  if (direct) return direct;

  const marks = shadowRoot.querySelectorAll<HTMLElement>('mark[data-ann-ids]');
  for (const mark of marks) {
    const ids = mark.dataset.annIds?.split(',') ?? [];
    if (ids.includes(annotationId)) return mark;
  }

  const mathEl = shadowRoot.querySelector<HTMLElement>(`math[data-pl-ann-math="${CSS.escape(annotationId)}"]`);
  if (mathEl) return mathEl;

  return shadowRoot.querySelector<HTMLElement>(`[data-spatial-ann-id="${CSS.escape(annotationId)}"]`);
}
