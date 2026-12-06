/** @vitest-environment jsdom */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanMarkdownContent, MarkdownRenderer } from '../src/sidepanel/MarkdownRenderer';
import { Answer } from '../src/sidepanel/Answer';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let element: HTMLDivElement;
let root: Root;
beforeEach(() => { element = document.createElement('div'); document.body.append(element); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); element.remove(); vi.restoreAllMocks(); });

it('renders an attention derivation, matrices, calculus and numbered cross references', async () => {
  const content = String.raw`### Scaled attention
Given queries \(Q\in\mathbb{R}^{n\times d_k}\), define:
\[
\begin{aligned}
A &= \operatorname{softmax}\left(\frac{QK^\top}{\sqrt{d_k}}\right)\\
O &= AV
\end{aligned}\tag{1}\label{eq:attention}
\]
Equation \eqref{eq:attention} uses the original notation.

$$M=\begin{bmatrix}1&0\\0&1\end{bmatrix},\quad \int_0^1 x^2\,dx=\frac{1}{3},\quad \frac{\partial L}{\partial Q}=\nabla_Q L$$`;
  await act(async () => root.render(<MarkdownRenderer content={content} />));
  expect(element.querySelectorAll('.md-math-display')).toHaveLength(2);
  expect(element.querySelectorAll('.katex-error')).toHaveLength(0);
  expect(element.querySelectorAll('.md-math-pending')).toHaveLength(0);
  expect(element.querySelector('.mfrac')).not.toBeNull();
  expect(element.querySelector('.mtable')).not.toBeNull();
  const reference = element.querySelector<HTMLAnchorElement>('.md-equation-ref')!;
  expect(reference.textContent).toBe('(1)');
  expect(document.getElementById(reference.getAttribute('href')!.slice(1))).not.toBeNull();
});

it('holds incomplete streamed equations and renders the completed expression on update', async () => {
  await act(async () => root.render(<MarkdownRenderer content={String.raw`The normalization is \(\frac{QK^T}{`} streaming />));
  expect(element.textContent).toContain('The normalization is');
  expect(element.textContent).toContain('Completing equation…');
  expect(element.textContent).not.toContain('frac');
  await act(async () => root.render(<MarkdownRenderer content={String.raw`The normalization is \(\frac{QK^T}{\sqrt{d_k}}\).`} />));
  expect(element.querySelector('.mfrac')).not.toBeNull();
  expect(element.querySelector('.md-math-pending')).toBeNull();
  await act(async () => root.render(<MarkdownRenderer content={String.raw`$$\begin{aligned} A &= QK^T \\`} streaming />));
  expect(element.textContent).toBe('Completing equation…');
});

it('copies the original LaTeX separately from the answer text', async () => {
  const writeText = vi.fn(async () => {});
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  const source = String.raw`\sum_{i=1}^n x_i`;
  await act(async () => root.render(<MarkdownRenderer content={`$$${source}$$`} />));
  await act(async () => element.querySelector<HTMLButtonElement>('.md-copy-equation')!.click());
  expect(writeText).toHaveBeenCalledWith(source);
  expect(element.querySelector('.md-copy-equation')?.getAttribute('aria-label')).toBe('Copied');
});

it('preserves scientific table cells containing equation pipes, code pipes and escaped pipes', async () => {
  const content = String.raw`| Quantity | Value |
| :--- | ---: |
| $p(x|y)$ | 0.9 |
| \`a|b\` | A \| B |`.replaceAll('\\`', '`');
  await act(async () => root.render(<MarkdownRenderer content={content} />));
  const rows = element.querySelectorAll('tbody tr');
  expect(rows).toHaveLength(2);
  expect(rows[0].querySelectorAll('td')).toHaveLength(2);
  expect(rows[0].querySelector('annotation')?.textContent).toBe('p(x|y)');
  expect(rows[1].querySelector('code')?.textContent).toBe('a|b');
  expect(rows[1].querySelectorAll('td')[1].textContent).toBe('A | B');
});

it('highlights code without interpreting HTML, formulas, or untrusted links as active content', async () => {
  const content = ['```python', 'def attention(q, k):', '    return "<img src=x onerror=alert(1)>"  # $x$', '```',
    '[Unsafe](javascript:alert(1))', String.raw`\(\href{javascript:alert(1)}{x}\)`,
    '[Official paper](https://arxiv.org/abs/1706.03762)', '<script>alert(1)</script>'].join('\n');
  await act(async () => root.render(<MarkdownRenderer content={content} />));
  expect(element.querySelector('.hljs-keyword')?.textContent).toBe('def');
  expect(element.querySelector('pre')?.textContent).toContain('$x$');
  expect(element.querySelectorAll('img,script,a[href^="javascript:"]')).toHaveLength(0);
  expect(element.querySelector('.external-paper-link')?.getAttribute('href')).toBe('https://arxiv.org/abs/1706.03762');
  expect(element.querySelector('.md-math-pending')?.textContent).toBe('Equation unavailable');
});

it('does not expose incomplete reasoning tags, and keeps incomplete code visible as literal code', async () => {
  expect(cleanMarkdownContent('Answer.<think>private unclosed reasoning')).toBe('Answer.');
  await act(async () => root.render(<MarkdownRenderer content={'```js\nconst x = "$x$";'} streaming />));
  expect(element.querySelector('code')?.textContent).toBe('const x = "$x$";');
  expect(element.querySelector('.katex')).toBeNull();
});

it('handles equation environments and inline math soft line breaks without raw TeX', async () => {
  await act(async () => root.render(<MarkdownRenderer content={String.raw`A vector is \(\mathbf{x} =
\begin{bmatrix}x_1\\x_2\end{bmatrix}\).

\begin{equation}
E=mc^2\label{eq:energy}
\end{equation}
See \eqref{eq:energy}.`} />));
  expect(element.querySelectorAll('.katex')).toHaveLength(2);
  expect(element.querySelectorAll('.md-math-pending')).toHaveLength(0);
  expect(element.querySelector('.md-equation-ref')?.textContent).toBe('(1)');
});

it('retains mapped evidence citation callbacks and leaves unknown citations unchanged', async () => {
  const onCitationClick = vi.fn();
  await act(async () => root.render(<MarkdownRenderer content={'Grounded [p1], unknown [made_up].'} citationLabels={{ p1: 1 }} onCitationClick={onCitationClick} />));
  await act(async () => element.querySelector<HTMLButtonElement>('.citation-link')!.click());
  expect(onCitationClick).toHaveBeenCalledWith('p1');
  expect(element.textContent).toContain('[made_up]');
});

it('keeps DOI parentheses exact and repairs redundant display delimiters without inventing notation', async () => {
  await act(async () => root.render(<MarkdownRenderer content={String.raw`[Publisher](https://doi.org/10.1016/S1234-5678(01)00001-2)

$$\[\frac{x}{y}\]$$

Compute costs \$5 and $10 per trial.`} />));
  expect(element.querySelector('a')?.getAttribute('href')).toBe('https://doi.org/10.1016/S1234-5678(01)00001-2');
  expect(element.querySelector('.mfrac')).not.toBeNull();
  expect(element.querySelector('.md-math-pending')).toBeNull();
  expect(element.textContent).toContain('Compute costs $5 and $10 per trial.');
});

it('keeps completed inline display math from consuming subsequent Markdown blocks', async () => {
  await act(async () => root.render(<MarkdownRenderer content={String.raw`The result is $$2^n$$.

## Limitations
The bound assumes independent inputs.`} />));
  expect(element.querySelector('.katex')).not.toBeNull();
  expect(element.querySelector('h4')?.textContent).toBe('Limitations');
  expect(element.querySelector('.md-math-pending')).toBeNull();
});

it('holds numeric-start streamed math without treating currency ranges as equations', async () => {
  await act(async () => root.render(<MarkdownRenderer content={'The complexity is $2^{n'} streaming />));
  expect(element.textContent).toBe('The complexity is Completing equation…');
  await act(async () => root.render(<MarkdownRenderer content={'Prices range from $5–$10; the bound is $2^n$.'} />));
  expect(element.textContent).toContain('Prices range from $5–$10; the bound is');
  expect(element.querySelector('annotation')?.textContent).toBe('2^n');
  expect(element.querySelectorAll('.katex')).toHaveLength(1);
});

it('renders and resolves each labelled align row, including explicit tags and nested matrices', async () => {
  await act(async () => root.render(<MarkdownRenderer content={String.raw`\begin{align}
A &= \begin{bmatrix}1&0\\0&1\end{bmatrix}\label{eq:a}\\
y &= Ax\tag{B}\label{eq:b}
\end{align}
Use \eqref{eq:a} in \eqref{eq:b}.`} />));
  expect(element.querySelector('.md-math-pending')).toBeNull();
  expect(element.querySelector('.mtable')).not.toBeNull();
  const references = element.querySelectorAll<HTMLAnchorElement>('.md-equation-ref');
  expect([...references].map(reference => reference.textContent)).toEqual(['(1)', '(B)']);
  for (const reference of references) {
    expect(document.getElementById(reference.getAttribute('href')!.slice(1))).not.toBeNull();
  }
});

it('numbers and resolves equations across separately cited answer blocks without linking another response', async () => {
  const blocks = [String.raw`$$a=b\label{eq:a}$$`, String.raw`$$c=d\label{eq:b}$$
Use \eqref{eq:a} and \eqref{eq:b}.`];
  const context = blocks.join('\n\n');
  await act(async () => root.render(<>
    {blocks.map((content, index) => <MarkdownRenderer key={index} content={content}
      equationContext={context} equationScope="run:first/1" />)}
    <MarkdownRenderer content={context} equationContext={context} equationScope="run:second/1" />
  </>));
  const references = element.querySelectorAll<HTMLAnchorElement>('.md-equation-ref');
  expect([...references].map(reference => reference.textContent)).toEqual(['(1)', '(2)', '(1)', '(2)']);
  const targets = [...references].map(reference => document.getElementById(reference.getAttribute('href')!.slice(1)));
  expect(targets.every(Boolean)).toBe(true);
  expect(targets[0]).not.toBe(targets[2]);
  const ids = [...element.querySelectorAll('[id]')].map(target => target.id);
  expect(new Set(ids).size).toBe(ids.length);
});

it('shares equation references in the extension answer while retaining evidence callbacks per block', async () => {
  const onSelectEvidence = vi.fn();
  await act(async () => root.render(<Answer answerBlocks={[
    { text: String.raw`$$a=b\label{eq:source}$$`, evidence_ids: ['p1'] },
    { text: String.raw`Apply \eqref{eq:source}.`, evidence_ids: ['p2'] },
  ]} evidence={['p1','p2'].map(id => ({passage_id: id, parent_passage_id: id, rank: 1, score: 1, section_heading: 'Method', section_path: 'Method', text: 'Supplied equation premise.', locator: {}, contributing_chunks: []}))} onSelectEvidence={onSelectEvidence} />));
  const reference = element.querySelector<HTMLAnchorElement>('.md-equation-ref')!;
  expect(reference.textContent).toBe('(1)');
  expect(document.getElementById(reference.getAttribute('href')!.slice(1))).not.toBeNull();
  const citations = element.querySelectorAll<HTMLButtonElement>('.citation-link');
  expect(citations).toHaveLength(2);
  await act(async () => citations[1].click());
  expect(onSelectEvidence).toHaveBeenCalledWith('p2');
});

it('lifts evidence markers out of display math and cites them after the equation', async () => {
  const onCitationClick = vi.fn();
  const content = 'The full operation is\n\n$$\\mathrm{Attention}(Q,K,V)=\\mathrm{softmax}\\left(\\frac{QK^{T}}{\\sqrt{d_k}}\\right)V \\quad [pl-S3.E1]$$\n\nInline too: $$x=y \\quad [S3.E1]$$ done.';
  await act(async () => root.render(<MarkdownRenderer content={content} citationLabels={{ 'S3.E1': 1 }} onCitationClick={onCitationClick} />));
  const rendered = [...element.querySelectorAll('.md-math-rendered')].map((node) => node.textContent ?? '');
  expect(rendered).toHaveLength(2);
  for (const text of rendered) expect(text).not.toMatch(/pl|S3|\[/);
  expect(element.querySelectorAll('.md-equation-citations .citation-link')).toHaveLength(2);
  await act(async () => element.querySelector<HTMLButtonElement>('.md-equation-citations .citation-link')!.click());
  expect(onCitationClick).toHaveBeenCalledWith('S3.E1');
  expect(element.textContent).not.toContain('[pl-');
  // Equation tags and bracketed TeX are not evidence markers.
  await act(async () => root.render(<MarkdownRenderer content={'$$a=b \\tag{1} \\quad [x]$$'} citationLabels={{}} />));
  expect(element.querySelectorAll('.md-equation-citations')).toHaveLength(0);
});
