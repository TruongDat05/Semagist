/**
 * @vitest-environment jsdom
 */
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it } from 'vitest';
import { NotionNoteEditor, noteTextHasMath } from '../src/sidepanel/notebook/NotionNoteEditor';
import { createBlock, exportNotebookToMarkdown, extractPureMathClip, insertClipAfterBlock, type NotebookBlock } from '../src/sidepanel/notebook/notebook-model';

const INLINE = 'Scaling by $1/\\sqrt{d_k}$ keeps the logits at unit variance.';
const DISPLAY = 'The full operation:\n$$\n\\operatorname{Attention}(Q,K,V)=\\operatorname{softmax}\\left(\\frac{QK^{\\top}}{\\sqrt{d_k}}\\right)V\n$$';
const MATRIX = 'A $2\\times2$ case: $$\\begin{pmatrix} q_1 & q_2 \\\\ k_1 & k_2 \\end{pmatrix}^{\\top}$$';

let container: HTMLDivElement;
let root: Root;
let latest: NotebookBlock[] = [];
beforeEach(() => { container = document.createElement('div'); document.body.append(container); root = createRoot(container); });
afterEach(async () => { await act(async () => root.unmount()); container.remove(); });

function Harness({ initial }: { initial: NotebookBlock[] }) {
  const [blocks, setBlocks] = useState(initial);
  latest = blocks;
  return <NotionNoteEditor blocks={blocks} onChange={setBlocks} />;
}

it('detects inline and display LaTeX but not prices or plain text', () => {
  expect(noteTextHasMath(INLINE)).toBe(true);
  expect(noteTextHasMath(DISPLAY)).toBe(true);
  expect(noteTextHasMath('\\(x^2\\) and \\[y\\]')).toBe(true);
  expect(noteTextHasMath('It costs $5 and $10 later.')).toBe(false);
  expect(noteTextHasMath('No formulas here.')).toBe(false);
});

it('renders inline and display math in note text, keeps the LaTeX source, and edits it on click', async () => {
  const blocks = [
    { ...createBlock('paragraph'), text: INLINE },
    { ...createBlock('quote'), text: '“we scale the dot products by $\\frac{1}{\\sqrt{d_k}}$”' },
    { ...createBlock('paragraph'), text: DISPLAY },
    { ...createBlock('paragraph'), text: MATRIX },
  ];
  await act(async () => root.render(<Harness initial={blocks} />));
  const previews = [...container.querySelectorAll<HTMLElement>('.pl-nb-math-text')];
  expect(previews).toHaveLength(4);
  // fractions, roots, subscripts, superscripts and matrices are typeset by KaTeX
  const html = previews.map((p) => p.innerHTML).join('');
  for (const cls of ['mfrac', 'sqrt', 'msupsub', 'katex-display']) expect(html).toContain(cls);
  expect([...previews[3].querySelectorAll('annotation')].map((a) => a.textContent).join(' ')).toContain('\\begin{pmatrix}');
  expect(previews[0].textContent).toContain('keeps the logits at unit variance.');
  const visible = [...previews[0].childNodes].map((n) => (n as HTMLElement).querySelector?.('.katex-html')?.textContent ?? n.textContent).join('');
  expect(visible).not.toMatch(/\\sqrt|\$/);
  expect(previews[2].querySelector('.md-math-display .katex-display')).not.toBeNull();
  // the source is still the textarea value, so it persists and exports unchanged
  const sources = [...container.querySelectorAll<HTMLTextAreaElement>('.pl-nb-input')].map((t) => t.value);
  expect(sources).toEqual(blocks.map((b) => b.text));
  expect(exportNotebookToMarkdown({ paper_title: 'Attention Is All You Need', paper_key: '1706.03762v7', canonical_url: 'https://arxiv.org/abs/1706.03762', blocks: latest })).toContain('$1/\\sqrt{d_k}$');

  // click → raw LaTeX source for editing; blur → rendered again
  await act(async () => { previews[0].dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); await new Promise((r) => setTimeout(r, 30)); });
  const ta = container.querySelectorAll<HTMLTextAreaElement>('.pl-nb-input')[0];
  await act(async () => { ta.focus(); });
  expect(ta.classList.contains('is-math-source-hidden')).toBe(false);
  expect(container.querySelectorAll('.pl-nb-math-text')).toHaveLength(3);
  await act(async () => { ta.blur(); });
  expect(container.querySelectorAll('.pl-nb-math-text')).toHaveLength(4);
});

it('shows saved math notes rendered when the notebook is reopened (fresh mount)', async () => {
  const saved = JSON.parse(JSON.stringify([{ ...createBlock('paragraph'), text: INLINE }, { ...createBlock('paragraph'), text: DISPLAY }]));
  await act(async () => root.render(<Harness initial={saved} />));
  expect(container.querySelectorAll('.pl-nb-math-text .katex')).toHaveLength(2);
  expect(latest.map((b) => b.text)).toEqual([INLINE, DISPLAY]);
});

it('extracts pure math clips into dedicated math blocks that show both rendered KaTeX and exact LaTeX', async () => {
  const latex = String.raw`\operatorname{Attention}(Q,K,V)=\operatorname{softmax}\left(\frac{QK^{\top}}{\sqrt{d_k}}\right)V`;
  const extracted = extractPureMathClip(`“$$${latex}$$”`);
  expect(extracted).toBe(latex);
  expect(extractPureMathClip('We scale by $\\frac{1}{\\sqrt{d_k}}$ in eq. 1.')).toBeNull();

  const initial = [createBlock('paragraph', { id: 'p0', text: 'Notes:' })];
  const inserted = insertClipAfterBlock(initial, 'p0', extracted!, {
    blockType: 'math',
    addTrailingParagraph: true,
  });
  expect(inserted.blocks[1].type).toBe('math');
  expect(inserted.blocks[1].text).toBe(latex);

  await act(async () => root.render(<Harness initial={inserted.blocks} />));
  const preview = container.querySelector('.pl-nb-math-preview');
  expect(preview?.querySelector('.katex')).not.toBeNull();
  const latexCode = container.querySelector('.pl-nb-math-latex-code');
  expect(latexCode?.textContent).toBe(latex);
});
