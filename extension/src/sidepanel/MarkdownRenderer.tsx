import React, { useDeferredValue, useId, useState } from 'react';
import katex from 'katex';
import hljs from 'highlight.js/lib/core';
import python from 'highlight.js/lib/languages/python';
import javascript from 'highlight.js/lib/languages/javascript';
import typescript from 'highlight.js/lib/languages/typescript';
import json from 'highlight.js/lib/languages/json';
import bash from 'highlight.js/lib/languages/bash';
import './MarkdownRenderer.css';
import './Response.css';
import { Citation, type CitationSource } from './Citation';
import { MarkdownDiagram } from './MarkdownDiagram';
import { evidenceFor } from '../api/research-evidence';

for (const [name, grammar] of Object.entries({ python, javascript, typescript, json, bash })) {
  hljs.registerLanguage(name, grammar);
}

export interface MarkdownRendererProps {
  content: string;
  onCitationClick?: (citationId: string) => void;
  activeCitationId?: string | null;
  className?: string;
  citationLabels?: Record<string, number>;
  citationEvidence?: CitationSource[];
  paperTitle?: string;
  /** Only approved answer text should be passed here; internal drafts stay private. */
  streaming?: boolean;
  /** Complete approved response when rendering its separately cited blocks. */
  equationContext?: string;
  /** Shared response ID; use together with equationContext across those blocks. */
  equationScope?: string;
  /** Internal recursion guard for fenced markdown preview cards. */
  previewDepth?: number;
}

export const KATEX_COMMON_MACROS: Record<string, string> = {
  '\\bm': '\\boldsymbol{#1}',
  '\\mathds': '\\mathbb{#1}',
  '\\mathbbm': '\\mathbb{#1}',
  '\\coloneqq': '\\mathrel{:=}',
  '\\eqqcolon': '\\mathrel{=:}',
  '\\argmax': '\\operatorname*{arg\\,max}',
  '\\argmin': '\\operatorname*{arg\\,min}',
  '\\diag': '\\operatorname{diag}',
  '\\softmax': '\\operatorname{softmax}',
  '\\tr': '\\operatorname{tr}',
  '\\R': '\\mathbb{R}',
  '\\N': '\\mathbb{N}',
  '\\Z': '\\mathbb{Z}',
  '\\E': '\\mathbb{E}',
  '\\Var': '\\operatorname{Var}',
  '\\Cov': '\\operatorname{Cov}',
  '\\Prob': '\\mathbb{P}',
  '\\ind': '\\mathbb{1}',
  '\\mbox': '\\text{#1}',
  '\\emph': '\\textit{#1}',
  '\\abs': '\\left|#1\\right|',
  '\\norm': '\\left\\|#1\\right\\|',
  '\\nonumber': '',
  '\\notag': '',
  '\\displaystyle': '',
};

/**
 * Strip generic meta-openers such as "Trả lời trực tiếp:" or "### Direct Answer"
 * from the beginning of an agent response so prose starts directly with the substance.
 */
export function stripDirectAnswerPreamble(raw: string): string {
  if (!raw) return '';
  let text = raw.trimStart();
  const headingLineRe =
    /^(?:#{1,6}\s+)?(?:\*\*|__)?(?:câu\s+)?(?:trả\s+lời\s+trực\s+tiếp|direct\s+answer)(?:\*\*|__)?\s*:?\s*(?:\r?\n)+/iu;
  const inlinePrefixRe =
    /^(?:\*\*|__)?(?:câu\s+)?(?:trả\s+lời\s+trực\s+tiếp|direct\s+answer)(?:\*\*|__)?\s*(?:[:\-–—]|,\s*)\s*(?:\*\*|__)?\s*/iu;

  const afterHeading = text.replace(headingLineRe, '');
  if (afterHeading !== text) {
    return afterHeading.trimStart();
  }
  const afterPrefix = text.replace(inlinePrefixRe, '');
  if (afterPrefix !== text) {
    const trimmed = afterPrefix.trimStart();
    if (!trimmed) return '';
    return trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
  }
  return text;
}

/**
 * Clean any accidental internal artifacts (raw JSON, system tags, reasoning tags)
 * so only human-facing response text is rendered.
 */
export function cleanMarkdownContent(raw: string): string {
  if (!raw) return '';
  let text = raw.trim();

  // 1. Strip internal reasoning, thinking, or tool_call tags first
  text = text.replace(/<(reasoning|thought|think|tool_call|function_call)\b[^>]*>[\s\S]*?(?:<\/\1>|$)/gi, '');
  text = text.trim();

  // 2. If text contains a json code fence wrapping answer_blocks or response json, unwrap it
  const jsonFenceMatch = text.match(/```(?:json)?\s*(\{[\s\S]*?\})\s*```/);
  if (jsonFenceMatch) {
    try {
      const parsed = JSON.parse(jsonFenceMatch[1]);
      if (Array.isArray(parsed.answer_blocks)) {
        const extracted = parsed.answer_blocks.map((b: any) => b.text || '').join('\n\n');
        text = text.replace(jsonFenceMatch[0], extracted).trim();
      } else if (parsed.text) {
        text = text.replace(jsonFenceMatch[0], parsed.text).trim();
      }
    } catch {
      // Not valid JSON
    }
  }

  // 3. If the entire text is a raw JSON blob (e.g. {"answer_blocks": ...}), extract text
  if (text.startsWith('{') && text.endsWith('}')) {
    try {
      const parsed = JSON.parse(text);
      if (Array.isArray(parsed.answer_blocks)) {
        text = parsed.answer_blocks.map((b: any) => b.text || '').join('\n\n');
      } else if (parsed.text) {
        text = parsed.text;
      }
    } catch {
      // Continue
    }
  }

  // 4. Also check if there's any stray {"answer_blocks": ...} anywhere in the text
  const rawBlocksMatch = text.match(/\{[\s\S]*?"answer_blocks"\s*:\s*(\[[\s\S]*?\])[\s\S]*?\}/);
  if (rawBlocksMatch) {
    try {
      const blocks = JSON.parse(rawBlocksMatch[1]);
      if (Array.isArray(blocks)) {
        const extracted = blocks.map((b: any) => b.text || '').join('\n\n');
        text = text.replace(rawBlocksMatch[0], extracted).trim();
      }
    } catch {
      // Continue
    }
  }

  return stripDirectAnswerPreamble(text).trim();
}

interface MathContext {
  scope: string;
  streaming: boolean;
  labels: Map<string, string>;
  citation?: (id: string) => React.ReactNode;
}

function equationId(context: MathContext, label: string): string {
  // Keep fragment IDs ASCII without percent escapes, so native fragment
  // navigation resolves labels containing colons or other TeX punctuation.
  return `${context.scope}-${[...context.labels.keys()].indexOf(label)}`;
}

function unwrapMath(source: string): string {
  return source.trim().replace(/^\$\$([\s\S]*)\$\$$/, '$1')
    .replace(/^\\\[([\s\S]*)\\\]$/, '$1').replace(/^\\\(([\s\S]*)\\\)$/, '$1')
    .replace(/^\$([^$]+)\$$/, '$1').trim();
}

function mathEnvironment(source: string) {
  return source.match(/^\\begin\{(equation\*?|align\*?|gather\*?|aligned|gathered)\}([\s\S]*)\\end\{\1\}$/);
}

/** Split align/gather rows without splitting matrices or other nested environments. */
function equationRows(source: string): string[] {
  const rows: string[] = [];
  let start = 0;
  let depth = 0;
  for (const token of source.matchAll(/\\begin\{[^}]+\}|\\end\{[^}]+\}|\\\\/g)) {
    if (token[0].startsWith('\\begin')) depth++;
    else if (token[0].startsWith('\\end')) depth--;
    else if (depth === 0) {
      rows.push(source.slice(start, token.index));
      start = token.index! + token[0].length;
    }
  }
  rows.push(source.slice(start));
  return rows;
}

function CopySource({ text, equation = false }: { text: string; equation?: boolean }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle');
  return <button type="button" className={equation ? 'md-copy-equation' : 'md-copy-code'}
    aria-label={state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed; try again' : equation ? 'Copy equation as LaTeX' : 'Copy code'}
    title={equation ? 'Copy equation as LaTeX' : 'Copy code'}
    onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setState('copied');
      } catch { setState('failed'); }
    }}>
    {state === 'copied' ? 'Copied' : state === 'failed' ? 'Retry copy' : 'Copy'}
  </button>;
}

function MathExpression({ source, displayMode, incomplete = false, context }: {
  source: string; displayMode: boolean; incomplete?: boolean; context?: MathContext;
}) {
  // Repair only redundant delimiters; never invent mathematical content.
  let tex = unwrapMath(source);
  const labels = [...tex.matchAll(/\\label\{([^}]+)\}/g)].map(match => match[1]);
  const addNumber = (row: string) => {
    const label = row.match(/\\label\{([^}]+)\}/)?.[1];
    const number = label && context?.labels.get(label);
    const clean = row.replace(/\\label\{[^}]+\}/g, '');
    return displayMode && number && !/\\tag\*?\{/.test(clean) ? `${clean}\\tag{${number}}` : clean;
  };
  const environment = mathEnvironment(tex);
  if (environment && /^(?:align|gather)\*?$/.test(environment[1])) {
    // KaTeX supports these environments directly, including a tag on each row.
    tex = `\\begin{${environment[1]}}${equationRows(environment[2]).map(addNumber).join('\\\\')}\\end{${environment[1]}}`;
  } else if (environment && /^equation\*?$/.test(environment[1])) {
    tex = `\\begin{${environment[1]}}${addNumber(environment[2])}\\end{${environment[1]}}`;
  } else tex = addNumber(tex);
  let html = '';
  if (!incomplete && !/\\(?:html\w*|href|url|includegraphics)\b/.test(tex)) {
    try {
      html = katex.renderToString(tex, {
        displayMode,
        throwOnError: true,
        trust: false,
        strict: 'ignore',
        maxExpand: 1000,
        maxSize: 12,
        macros: KATEX_COMMON_MACROS,
        output: 'htmlAndMathml',
      });
    } catch {
      try {
        html = katex.renderToString(tex, {
          displayMode,
          throwOnError: false,
          errorColor: 'currentColor',
          trust: false,
          strict: 'ignore',
          maxExpand: 1000,
          maxSize: 12,
          macros: KATEX_COMMON_MACROS,
          output: 'htmlAndMathml',
        });
      } catch { /* Keep malformed TeX out of the reading flow; preserve it in Copy. */ }
    }
  }
  return <span id={labels[0] && context ? equationId(context, labels[0]) : undefined}
    className={displayMode ? 'md-math-display md-math-expression' : 'md-math-inline md-math-expression'}>
    {context && labels.slice(1).map(label => <span key={label} id={equationId(context, label)} className="md-equation-anchor" />)}
    {html ? <span className="md-math-rendered" dangerouslySetInnerHTML={{ __html: html }} />
      : <span className="md-math-pending" role="status">{incomplete && context?.streaming ? 'Completing equation…' : 'Equation unavailable'}</span>}
    {displayMode && !incomplete && <CopySource text={source.trim()} equation />}
  </span>;
}

function renderMath(source: string, displayMode: boolean, key: string, context?: MathContext, incomplete = false) {
  return <MathExpression key={key} source={source} displayMode={displayMode} context={context} incomplete={incomplete} />;
}

// Evidence markers such as [S3.E1] or [pl-S3.E1]; equation tags like [1] or (1) are left to TeX.
const EQUATION_CITATION = /(?:\\[,;:!]|\\q?quad|\\ |~|\s)*\[((?:pl-)?[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)+|p\d+)\]/g;

/**
 * Models sometimes put the evidence marker inside display math ("... V \quad [pl-S3.E1]$$").
 * KaTeX would typeset it as italic prose (and clip it), so lift the markers out of the TeX and
 * cite them after the equation like any other claim.
 */
export function splitEquationCitations(source: string): { tex: string; citations: string[] } {
  const citations: string[] = [];
  const tex = source.replace(EQUATION_CITATION, (_, id: string) => { citations.push(id); return ''; })
    .replace(/(?:\\[,;:!]|\\q?quad|\\ |~|\s)+(?=(?:\$\$|\\\]|\\end\{[^}]+\})?\s*$)/, '');
  return { tex: citations.length ? tex : source, citations };
}

/** Markers for lifted citations, matched to this answer's evidence (with or without the pl- prefix). */
function equationCitationMarkers(ids: string[], labels: Record<string, number>): string {
  return ids.map((id) => (id in labels ? id : id.startsWith('pl-') ? id.slice(3) : `pl-${id}`))
    .filter((id, index, all) => id in labels && all.indexOf(id) === index).map((id) => `[${id}]`).join('');
}

function renderDisplayMath(source: string, key: string, renderCitations: (ids: string[]) => React.ReactNode,
  context?: MathContext, incomplete = false): React.ReactNode {
  const { tex, citations } = incomplete ? { tex: source, citations: [] } : splitEquationCitations(source);
  if (!citations.length) return renderMath(source, true, key, context, incomplete);
  return <React.Fragment key={key}>
    {renderMath(tex, true, `${key}_tex`, context)}
    <span className="md-equation-citations">{renderCitations(citations)}</span>
  </React.Fragment>;
}

function CodeBlock({
  source,
  language,
  pending = false,
  previewDepth = 0,
  onCitationClick,
  activeCitationId,
  citationLabels,
  citationEvidence,
  paperTitle,
}: {
  source: string;
  language: string;
  pending?: boolean;
  previewDepth?: number;
  onCitationClick?: (citationId: string) => void;
  activeCitationId?: string | null;
  citationLabels?: Record<string, number>;
  citationEvidence?: CitationSource[];
  paperTitle?: string;
}) {
  const normalizedLang = language.trim().toLowerCase();
  if (normalizedLang === 'mermaid') {
    return <MarkdownDiagram source={source} pending={pending} />;
  }
  if ((normalizedLang === 'markdown' || normalizedLang === 'md') && previewDepth < 2) {
    return (
      <MarkdownRenderer
        content={source}
        streaming={pending}
        previewDepth={previewDepth + 1}
        onCitationClick={onCitationClick}
        activeCitationId={activeCitationId}
        citationLabels={citationLabels}
        citationEvidence={citationEvidence}
        paperTitle={paperTitle}
      />
    );
  }
  const alias: Record<string, string> = { py: 'python', js: 'javascript', ts: 'typescript', sh: 'bash', shell: 'bash' };
  const name = alias[normalizedLang] || normalizedLang;
  // highlight.js escapes all input before producing its own token spans.
  const highlighted = hljs.getLanguage(name) ? hljs.highlight(source, { language: name }).value : null;
  return <div className="md-code-block-container">
    <div className="md-code-header"><span className="md-code-lang">{language || 'Code'}</span><CopySource text={source} /></div>
    <pre className="md-code-pre"><code className={highlighted ? `hljs language-${name}` : undefined}
      {...(highlighted ? { dangerouslySetInnerHTML: { __html: highlighted } } : { children: source })} /></pre>
  </div>;
}

function pendingMath(text: string): { index: number; source: string; display: boolean } | null {
  const opener = /`+[^`]*`+|\\\(|\\\[|(?<!\\)\$\$|(?<![\\$])\$(?![\s$])/g;
  let match: RegExpExecArray | null;
  while ((match = opener.exec(text))) {
    if (match[0].startsWith('`')) continue;
    const close = match[0] === '\\(' ? '\\)' : match[0] === '\\[' ? '\\]' : match[0];
    const start = match.index! + match[0].length;
    let end = text.indexOf(close, start);
    while (end >= 0 && (text[end - 1] === '\\' || (close === '$' && /\s/.test(text[end - 1])))) {
      end = text.indexOf(close, end + close.length);
    }
    if (end >= 0) {
      // Skip the entire completed expression, including its closing delimiter.
      // Scanning the closing $$ as an opener used to consume later headings.
      opener.lastIndex = end + close.length;
      continue;
    }
    const source = text.slice(start);
    // A bare price is prose; numeric math becomes identifiable at an operator.
    if (close === '$' && /^\d/.test(source) && !/[\\^_{}=+]/.test(source)) continue;
    return { index: match.index!, source, display: match[0] === '$$' || match[0] === '\\[' };
  }
  return null;
}

function tableCells(row: string): string[] {
  const tokens: string[] = [];
  const protectedRow = row.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '')
    .replace(/`[^`]*`|\$[^$]*\$|\\\([\s\S]*?\\\)|\\\|/g, (token) => {
      tokens.push(token === '\\|' ? '|' : token);
      return `\u0000${tokens.length - 1}\u0000`;
    });
  return protectedRow.split('|').map((cell) => cell.trim()
    .replace(/\u0000(\d+)\u0000/g, (_, index: string) => tokens[Number(index)] ?? ''));
}

/**
 * Parse and render inline elements: Bold, Italic, Code, Math, Citations.
 */
function renderInline(
  text: string,
  onCitationClick?: (id: string) => void,
  activeCitationId?: string | null,
  citationLabels: Record<string, number> = {},
  context?: MathContext,
): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  let remaining = text;
  let keyIndex = 0;

  // Pattern matching inline tokens:
  // 1. Inline code: `code`
  // 2. Math inline: $math$
  // 3. Bold-Italic: ***text***
  // 4. Bold: **text** or __text__
  // 5. Italic: *text* or _text_
  // 6. Strikethrough: ~~text~~
  // 7. Citation: [p1], [S1.p2], [C1], [1], [2], etc.
  const inlineRegex = /(`+[^`]+`+|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|(?<!\\)\$\$[\s\S]*?\$\$|(?<![\\$])\$(?!\s)[^$\n]+(?<![\\\s])\$|\\(?:eqref|ref)\{[^}]+\}|\*\*\*[^*]+\*\*\*|\*\*[^*]+\*\*|__[^_]+__|\*[^*]+\*|(?<![\p{L}\p{N}])_[^_]+_(?![\p{L}\p{N}])|~~[^~]+~~|\[[^\]]+\]\(https?:\/\/(?:[^\s()]+|\([^\s()]*\))+\)|https?:\/\/[^\s<]+[^<.,:;"')\]\s]|\[(?:p\d+|[A-Za-z0-9_.-]+)\])/u;

  while (remaining.length > 0) {
    const match = remaining.match(inlineRegex);
    const pending = pendingMath(remaining);
    if (pending && (!match || pending.index < (match.index ?? Infinity))) {
      if (pending.index > 0) nodes.push(remaining.slice(0, pending.index).replace(/\\\$/g, '$'));
      nodes.push(renderMath(pending.source, pending.display, `pending_${keyIndex++}`, context, true));
      break;
    }
    if (!match || match.index === undefined) {
      nodes.push(remaining.replace(/\\\$/g, '$'));
      break;
    }

    const matchIndex = match.index;
    if (matchIndex > 0) {
      nodes.push(remaining.slice(0, matchIndex).replace(/\\\$/g, '$'));
    }

    const token = match[0];
    const key = `inline_${keyIndex++}`;

    if (token.startsWith('`') && token.endsWith('`')) {
      // Inline code
      nodes.push(
        <code key={key} className="md-inline-code">
          {token.replace(/^`+|`+$/g, '')}
        </code>
      );
    } else if (token.startsWith('$') || token.startsWith('\\(') || token.startsWith('\\[')) {
      const display = token.startsWith('$$') || token.startsWith('\\[');
      const delimiter = token.startsWith('\\') || token.startsWith('$$') ? 2 : 1;
      const source = token.slice(delimiter, -delimiter);
      const after = remaining.slice(matchIndex + token.length);
      // A currency range such as $5–$10 has no mathematical closing delimiter.
      if (delimiter === 1 && /^\d[\d,.]*\s*[-–—/]\s*$/.test(source) && /^\d/.test(after)) nodes.push(token);
      else if (display) nodes.push(renderDisplayMath(source, key, (ids) => renderInline(equationCitationMarkers(ids, citationLabels),
        onCitationClick, activeCitationId, citationLabels, context), context));
      else nodes.push(renderMath(source, display, key, context));
    } else if (/^\\(?:eqref|ref)\{/.test(token)) {
      const label = token.slice(token.indexOf('{') + 1, -1);
      const number = context?.labels.get(label);
      const text = token.startsWith('\\eqref') ? `(${number ?? label})` : number ?? label;
      nodes.push(number && context ? <a key={key} className="md-equation-ref" href={`#${equationId(context, label)}`}>{text}</a>
        : <span key={key} className="md-equation-ref-unresolved" title="Equation is not included in this response">{text}</span>);
    } else if (token.startsWith('***') && token.endsWith('***')) {
      // Bold Italic
      nodes.push(
        <strong key={key}>
          <em>{renderInline(token.slice(3, -3), onCitationClick, activeCitationId, citationLabels, context)}</em>
        </strong>
      );
    } else if (
      (token.startsWith('**') && token.endsWith('**')) ||
      (token.startsWith('__') && token.endsWith('__'))
    ) {
      // Bold
      nodes.push(
        <strong key={key}>
          {renderInline(token.slice(2, -2), onCitationClick, activeCitationId, citationLabels, context)}
        </strong>
      );
    } else if (
      (token.startsWith('*') && token.endsWith('*')) ||
      (token.startsWith('_') && token.endsWith('_'))
    ) {
      // Italic
      nodes.push(
        <em key={key}>
          {renderInline(token.slice(1, -1), onCitationClick, activeCitationId, citationLabels, context)}
        </em>
      );
    } else if (token.startsWith('~~') && token.endsWith('~~')) {
      // Strikethrough
      nodes.push(
        <del key={key}>
          {renderInline(token.slice(2, -2), onCitationClick, activeCitationId, citationLabels, context)}
        </del>
      );
    } else if (token.startsWith('[') && token.includes('](') && token.endsWith(')')) {
      const linkMatch = token.match(/^\[([^\]]+)\]\((https?:\/\/(?:[^\s()]+|\([^\s()]*\))+)\)$/);
      if (linkMatch) {
        const linkText = linkMatch[1];
        const url = linkMatch[2];
        nodes.push(
          <a
            key={key}
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="external-paper-link"
            title={`Open: ${linkText}`}
          >
            {linkText}
          </a>
        );
      } else {
        nodes.push(token);
      }
    } else if (token.startsWith('http://') || token.startsWith('https://')) {
      nodes.push(
        <a
          key={key}
          href={token}
          target="_blank"
          rel="noopener noreferrer"
          className="external-paper-link"
          title={`Open: ${token}`}
        >
          {token}
        </a>
      );
    } else if (token.startsWith('[') && token.endsWith(']')) {
      // Citation note: e.g. [p1], [S1.p2], [1], [C1]
      const citationId = token.slice(1, -1);
      if (!(citationId in citationLabels)) {
        nodes.push(token);
        remaining = remaining.slice(matchIndex + token.length);
        continue;
      }
      const isActive = activeCitationId === citationId;
      if (context?.citation) {
        nodes.push(<React.Fragment key={key}>{context.citation(citationId)}</React.Fragment>);
      } else if (onCitationClick) {
        nodes.push(
          <button
            key={key}
            type="button"
            className={`citation-link ${isActive ? 'active' : ''}`}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onCitationClick(citationId);
            }}
            aria-expanded={isActive}
            aria-label={`View citation for evidence ${citationId}`}
          >
            [{citationLabels[citationId] ?? citationId}]
          </button>
        );
      } else {
        nodes.push(
          <span key={key} className="citation-link">
            [{citationLabels[citationId] ?? citationId}]
          </span>
        );
      }
    } else {
      nodes.push(token);
    }

    remaining = remaining.slice(matchIndex + token.length);
  }

  return nodes;
}

/**
 * Modern Markdown Renderer that renders web-standard formatted text,
 * headers, lists, code blocks, tables, and clickable citation notes.
 */
export const MarkdownRenderer: React.FC<MarkdownRendererProps> = ({
  content,
  onCitationClick,
  activeCitationId,
  className = '',
  citationLabels = {},
  citationEvidence,
  paperTitle,
  streaming = false,
  equationContext,
  equationScope,
  previewDepth = 0,
}) => {
  const scope = useId();
  const deferredContent = useDeferredValue(content);
  const cleaned = cleanMarkdownContent(streaming ? deferredContent : content);
  const labels = new Map<string, string>();
  let equationNumber = 0;
  const mathOnly = (equationContext === undefined ? cleaned : cleanMarkdownContent(equationContext))
    .replace(/```[\s\S]*?(?:```|$)|`+[^`]*`+/g, '');
  for (const match of mathOnly.matchAll(/\$\$([\s\S]*?)\$\$|\\\[([\s\S]*?)\\\]|\\begin\{(equation\*?|align\*?|gather\*?|aligned|gathered)\}([\s\S]*?)\\end\{\3\}/g)) {
    const source = unwrapMath(match[1] ?? match[2] ?? match[0]);
    const environment = mathEnvironment(source);
    const rows = environment && /^(?:align|gather)\*?$/.test(environment[1]) ? equationRows(environment[2]) : [source];
    for (const row of rows) {
      if (!row.trim()) continue;
      equationNumber++;
      const number = row.match(/\\tag\*?\{([^}]+)\}/)?.[1] ?? String(equationNumber);
      for (const label of row.matchAll(/\\label\{([^}]+)\}/g)) labels.set(label[1], number);
    }
  }
  const sharedScope = equationScope === undefined ? null
    : [...equationScope].map(char => char.codePointAt(0)!.toString(16)).join('-');
  const context: MathContext = { scope: sharedScope === null ? `equation-${scope.replace(/:/g, '')}` : `equation-shared-${sharedScope}`, streaming, labels };
  if (citationEvidence) context.citation = id => <Citation id={id} label={citationLabels[id]}
    source={evidenceFor(citationEvidence, id)} paperTitle={paperTitle}
    active={activeCitationId === id} onSelect={onCitationClick} />;
  if (!cleaned) return null;

  // Split into lines for block-level parsing
  const lines = cleaned.split('\n');
  const elements: React.ReactNode[] = [];
  let blockKey = 0;

  let inCodeBlock = false;
  let codeBlockFenceChar = '`';
  let codeBlockFenceLen = 3;
  let codeBlockLang = '';
  let codeBlockLines: string[] = [];

  let inList: 'ul' | 'ol' | null = null;
  let listItems: React.ReactNode[] = [];
  let listIsTask: boolean[] = [];

  let tableLines: string[] = [];
  let quoteLines: string[] = [];

  const flushList = () => {
    if (inList && listItems.length > 0) {
      const Tag = inList;
      elements.push(
        <Tag key={`list_${blockKey++}`} className={`md-list md-${inList}`}>
          {listItems.map((item, idx) => (
            <li key={idx} className={`md-list-item ${listIsTask[idx] ? 'md-task-item' : ''}`}>
              {item}
            </li>
          ))}
        </Tag>
      );
      inList = null;
      listItems = [];
      listIsTask = [];
    }
  };

  const flushQuote = () => {
    if (quoteLines.length === 0) return;
    const first = quoteLines[0].trim();
    const calloutMatch = first.match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i);
    if (calloutMatch) {
      const kind = calloutMatch[1].toLowerCase();
      const titleMap: Record<string, string> = {
        note: 'Note',
        tip: 'Tip',
        important: 'Important',
        warning: 'Warning',
        caution: 'Caution',
      };
      const bodyLines = [calloutMatch[2], ...quoteLines.slice(1)].filter((l, idx) => idx > 0 || l.trim().length > 0);
      const bodyText = bodyLines.join('\n').trim();
      elements.push(
        <div key={`callout_${blockKey++}`} className={`md-callout is-${kind}`} role="note">
          <div className="md-callout-title">{titleMap[kind] || calloutMatch[1]}</div>
          {bodyText && (
            <div className="md-callout-body">
              {bodyText.split(/\n{2,}/).map((para, pIdx) => (
                <p key={pIdx} className="md-paragraph">
                  {renderInline(para, onCitationClick, activeCitationId, citationLabels, context)}
                </p>
              ))}
            </div>
          )}
        </div>
      );
    } else {
      const paragraphs = quoteLines.join('\n').split(/\n{2,}/).filter((p) => p.trim().length > 0);
      elements.push(
        <blockquote key={`quote_${blockKey++}`} className="md-blockquote">
          {paragraphs.length <= 1
            ? renderInline(quoteLines.join('\n'), onCitationClick, activeCitationId, citationLabels, context)
            : paragraphs.map((para, pIdx) => (
                <p key={pIdx} className="md-paragraph">
                  {renderInline(para, onCitationClick, activeCitationId, citationLabels, context)}
                </p>
              ))}
        </blockquote>
      );
    }
    quoteLines = [];
  };

  const flushTable = () => {
    if (tableLines.length >= 2 && tableCells(tableLines[1]).every(cell => /^:?-{3,}:?$/.test(cell))) {
      const headerLine = tableLines[0];
      const bodyLines = tableLines.slice(2); // Skip separator line |---|---|

      const headers = tableCells(headerLine);
      const alignment = tableCells(tableLines[1]).map(cell => cell.startsWith(':') && cell.endsWith(':') ? 'center' : cell.endsWith(':') ? 'right' : 'left');
      const rows = bodyLines.map(tableCells);

      elements.push(
        <div key={`table_${blockKey++}`} className="md-table-wrapper">
          <table className="md-table">
            <thead>
              <tr>
                {headers.map((h, i) => (
                  <th key={i} scope="col" style={{ textAlign: alignment[i] as 'left' | 'right' | 'center' }}>{renderInline(h, onCitationClick, activeCitationId, citationLabels, context)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, rIdx) => (
                <tr key={rIdx}>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} style={{ textAlign: alignment[cIdx] as 'left' | 'right' | 'center' }}>{renderInline(r[cIdx] ?? '', onCitationClick, activeCitationId, citationLabels, context)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    } else for (const line of tableLines) {
      elements.push(<p key={`table_text_${blockKey++}`} className="md-paragraph">{renderInline(line, onCitationClick, activeCitationId, citationLabels, context)}</p>);
    }
    tableLines = [];
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();

    // 1. Fenced Code Block Handler (```lang or ~~~lang with matching fence length)
    const fenceMatch = trimmed.match(/^(`{3,}|~{3,})(.*)$/);
    if (!inCodeBlock && fenceMatch) {
      flushList();
      flushTable();
      flushQuote();
      inCodeBlock = true;
      codeBlockFenceChar = fenceMatch[1][0];
      codeBlockFenceLen = fenceMatch[1].length;
      codeBlockLang = fenceMatch[2].trim().split(/\s+/)[0] || '';
      codeBlockLines = [];
      continue;
    }
    if (inCodeBlock) {
      const closeMatch = trimmed.match(/^(`{3,}|~{3,})\s*$/);
      if (closeMatch && closeMatch[1][0] === codeBlockFenceChar && closeMatch[1].length >= codeBlockFenceLen) {
        inCodeBlock = false;
        const codeText = codeBlockLines.join('\n');
        elements.push(
          <CodeBlock
            key={`code_${blockKey++}`}
            source={codeText}
            language={codeBlockLang}
            previewDepth={previewDepth}
            onCitationClick={onCitationClick}
            activeCitationId={activeCitationId}
            citationLabels={citationLabels}
            citationEvidence={citationEvidence}
            paperTitle={paperTitle}
          />
        );
        codeBlockLines = [];
        codeBlockLang = '';
        continue;
      }
      codeBlockLines.push(line);
      continue;
    }

    // Display math is consumed as a unit before Markdown can interpret _ or |.
    const equationEnvironment = trimmed.match(/^\\begin\{(equation\*?|align\*?|gather\*?|aligned|gathered)\}/);
    if (trimmed.startsWith('$$') || trimmed.startsWith('\\[') || equationEnvironment) {
      flushList(); flushTable(); flushQuote();
      const open = equationEnvironment ? equationEnvironment[0] : trimmed.startsWith('$$') ? '$$' : '\\[';
      const close = equationEnvironment ? `\\end{${equationEnvironment[1]}}` : open === '$$' ? '$$' : '\\]';
      let source = equationEnvironment ? trimmed : trimmed.slice(2);
      while (!source.includes(close) && i + 1 < lines.length) source += '\n' + lines[++i];
      const end = source.indexOf(close);
      const tex = end >= 0 ? source.slice(0, end + (equationEnvironment ? close.length : 0)) : source;
      elements.push(renderDisplayMath(tex, `math_${blockKey++}`, (ids) => renderInline(equationCitationMarkers(ids, citationLabels),
        onCitationClick, activeCitationId, citationLabels, context), context, end < 0));
      if (end >= 0 && source.slice(end + close.length).trim()) elements.push(<p key={`after_math_${blockKey++}`}>{renderInline(source.slice(end + close.length).trim(), onCitationClick, activeCitationId, citationLabels, context)}</p>);
      continue;
    }

    // 2. Table row detection (| Cell | Cell |)
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      flushList();
      flushQuote();
      tableLines.push(trimmed);
      continue;
    } else if (tableLines.length > 0) {
      flushTable();
    }

    // 3. Blank line
    if (!trimmed) {
      flushList();
      flushTable();
      flushQuote();
      continue;
    }

    // 4. Headings (#, ##, ###, ####)
    if (trimmed.startsWith('#')) {
      flushList();
      flushTable();
      flushQuote();
      const match = trimmed.match(/^(#{1,6})\s+(.*)$/);
      if (match) {
        const level = match[1].length;
        const headingText = match[2];
        const inlineContent = renderInline(headingText, onCitationClick, activeCitationId, citationLabels, context);

        if (level === 1) {
          elements.push(
            <h3 key={`h_${blockKey++}`} className="md-heading md-h1">
              {inlineContent}
            </h3>
          );
        } else if (level === 2) {
          elements.push(
            <h4 key={`h_${blockKey++}`} className="md-heading md-h2">
              {inlineContent}
            </h4>
          );
        } else if (level === 3) {
          elements.push(
            <h5 key={`h_${blockKey++}`} className="md-heading md-h3">
              {inlineContent}
            </h5>
          );
        } else {
          elements.push(
            <h6 key={`h_${blockKey++}`} className="md-heading md-h4">
              {inlineContent}
            </h6>
          );
        }
        continue;
      }
    }

    // 5. Blockquote (> quote) & Callouts (> [!NOTE])
    if (trimmed.startsWith('>')) {
      flushList();
      flushTable();
      quoteLines.push(trimmed.replace(/^>\s?/, ''));
      continue;
    } else if (quoteLines.length > 0) {
      flushQuote();
    }

    // 6. Horizontal Rule (---, ***, ___)
    if (/^(\*\*\*|---|___)$/.test(trimmed)) {
      flushList();
      flushTable();
      flushQuote();
      elements.push(<hr key={`hr_${blockKey++}`} className="md-hr" />);
      continue;
    }

    // 7. Unordered List Items (- Item, * Item, + Item, or - [ ] / - [x] Task items)
    const ulMatch = trimmed.match(/^[-*+]\s+(.*)$/);
    if (ulMatch) {
      if (inList !== 'ul') {
        flushList();
        inList = 'ul';
      }
      const taskMatch = ulMatch[1].match(/^\[([ xX])\]\s+(.*)$/);
      if (taskMatch) {
        const checked = taskMatch[1].toLowerCase() === 'x';
        listItems.push(
          <>
            <input
              type="checkbox"
              checked={checked}
              readOnly
              tabIndex={-1}
              aria-label={checked ? 'Completed task' : 'Open task'}
              className="md-task-checkbox"
            />
            <span>{renderInline(taskMatch[2], onCitationClick, activeCitationId, citationLabels, context)}</span>
          </>
        );
        listIsTask.push(true);
      } else {
        listItems.push(renderInline(ulMatch[1], onCitationClick, activeCitationId, citationLabels, context));
        listIsTask.push(false);
      }
      continue;
    }

    // 8. Ordered List Items (1. Item, 2. Item)
    const olMatch = trimmed.match(/^\d+\.\s+(.*)$/);
    if (olMatch) {
      if (inList !== 'ol') {
        flushList();
        inList = 'ol';
      }
      listItems.push(renderInline(olMatch[1], onCitationClick, activeCitationId, citationLabels, context));
      listIsTask.push(false);
      continue;
    }

    // 9. Standard Paragraph
    flushList();
    flushTable();
    flushQuote();
    // Join soft line breaks before tokenizing so multi-line inline mathematics stays intact.
    const paragraph = [trimmed];
    while (i + 1 < lines.length && (pendingMath(paragraph.join('\n'))
      || (lines[i + 1].trim() && !/^(?:#{1,6}\s|[-*+]\s|\d+\.\s|>|```|~~~|\||\$\$|\\\[|\\begin\{)/.test(lines[i + 1].trim())))) {
      paragraph.push(lines[++i].trim());
    }
    elements.push(
      <p key={`p_${blockKey++}`} className="md-paragraph">
        {renderInline(paragraph.join('\n'), onCitationClick, activeCitationId, citationLabels, context)}
      </p>
    );
  }

  flushList();
  flushTable();
  flushQuote();

  if (inCodeBlock && codeBlockLines.length > 0) {
    elements.push(
      <CodeBlock
        key={`code_unf_${blockKey++}`}
        source={codeBlockLines.join('\n')}
        language={codeBlockLang}
        pending={true}
        previewDepth={previewDepth}
        onCitationClick={onCitationClick}
        activeCitationId={activeCitationId}
        citationLabels={citationLabels}
        citationEvidence={citationEvidence}
        paperTitle={paperTitle}
      />
    );
  }

  return <div className={`md-formatted-content ${className}`}>{elements}</div>;
};

/**
 * Render concise inline text with LaTeX expressions ($...$, \(...\), $$...$$) via KaTeX.
 * Keeps plain-text content intact for non-math labels such as follow-up chips.
 */
export const MathText: React.FC<{ text: string }> = React.memo(({ text }) => {
  const value = String(text ?? '');
  if (!value || (!value.includes('$') && !value.includes('\\(') && !value.includes('\\['))) {
    return <>{value}</>;
  }
  return <>{renderInline(value)}</>;
});
MathText.displayName = 'MathText';
