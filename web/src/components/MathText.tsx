import React, { useMemo } from 'react';
import katex from 'katex';

interface MathSegment {
  kind: 'text' | 'math';
  value: string;
  displayMode: boolean;
}

const INLINE_MATH_TOKEN = /\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]|\$\$([\s\S]+?)\$\$|(?<!\\)\$(?!\s)([^\$\n]+?)(?<!\s|\\)\$/g;

function splitMathSegments(input: string): MathSegment[] {
  if (!input || (!input.includes('$') && !input.includes('\\(') && !input.includes('\\['))) {
    return [{ kind: 'text', value: input, displayMode: false }];
  }
  const segments: MathSegment[] = [];
  let cursor = 0;
  for (const match of input.matchAll(INLINE_MATH_TOKEN)) {
    const start = match.index ?? 0;
    if (start > cursor) {
      segments.push({ kind: 'text', value: input.slice(cursor, start), displayMode: false });
    }
    const paren = match[1];
    const bracket = match[2];
    const ddollar = match[3];
    const dollar = match[4];
    const rawTex = paren ?? bracket ?? ddollar ?? dollar ?? '';
    const displayMode = bracket !== undefined || ddollar !== undefined;
    // Ignore currency amounts such as "$50" that accidentally pair across a paragraph.
    const looksLikeCurrency = dollar !== undefined && /^\d[\d,.\s]*(?:k|m|b)?$/i.test(dollar.trim());
    if (looksLikeCurrency || !rawTex.trim()) {
      segments.push({ kind: 'text', value: match[0], displayMode: false });
    } else {
      segments.push({ kind: 'math', value: rawTex.trim(), displayMode });
    }
    cursor = start + match[0].length;
  }
  if (cursor < input.length) {
    segments.push({ kind: 'text', value: input.slice(cursor), displayMode: false });
  }
  return segments;
}

/**
 * Render plain text interspersed with inline LaTeX ($...$, \(...\)) via KaTeX.
 * Keeps literal fallback text if an upstream expression cannot be parsed cleanly.
 */
export const MathText: React.FC<{ text: string }> = React.memo(({ text }) => {
  const parts = useMemo(() => splitMathSegments(text), [text]);
  return (
    <>
      {parts.map((part, index) => {
        if (part.kind === 'text') {
          return <React.Fragment key={index}>{part.value}</React.Fragment>;
        }
        try {
          const html = katex.renderToString(part.value, {
            displayMode: part.displayMode,
            throwOnError: true,
            trust: false,
            strict: 'ignore',
            maxExpand: 1000,
            maxSize: 10,
            output: 'htmlAndMathml',
          });
          return (
            <span
              key={index}
              className="pl-inline-katex"
              dangerouslySetInnerHTML={{ __html: html }}
            />
          );
        } catch {
          return <React.Fragment key={index}>{part.value}</React.Fragment>;
        }
      })}
    </>
  );
});
MathText.displayName = 'MathText';
