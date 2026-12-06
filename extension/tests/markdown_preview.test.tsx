/** @vitest-environment jsdom */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const renderSpy = vi.fn(async (_id: string, code: string) => ({
  svg: `<svg data-testid="mermaid-svg" viewBox="0 0 200 80"><text>${code.split('\n')[0]}</text></svg>`,
}));
const initializeSpy = vi.fn();

vi.mock('mermaid', () => ({
  default: {
    initialize: initializeSpy,
    render: renderSpy,
  },
}));

import { MarkdownRenderer, stripDirectAnswerPreamble } from '../src/sidepanel/MarkdownRenderer';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let element: HTMLDivElement;
let root: Root;

const flushMicrotasks = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 15));
  });
};

beforeEach(() => {
  element = document.createElement('div');
  document.body.append(element);
  root = createRoot(element);
  renderSpy.mockClear();
  initializeSpy.mockClear();
});

afterEach(async () => {
  await act(async () => root.unmount());
  element.remove();
});

describe('Inline Diagram & Markdown Rendering', () => {
  it('renders mermaid workflows with a clean label and SVG directly underneath without preview/markdown chrome', async () => {
    const content = [
      '### Attention Workflow',
      '```mermaid',
      'flowchart LR',
      '  Q["Query"] --> S["QK^T / sqrt(d_k)"]',
      '  S --> O["Softmax * V"]',
      '```',
    ].join('\n');

    await act(async () => root.render(<MarkdownRenderer content={content} />));
    await flushMicrotasks();

    expect(initializeSpy).toHaveBeenCalled();
    expect(renderSpy).toHaveBeenCalledTimes(1);
    const block = element.querySelector('.md-diagram-block');
    expect(block).not.toBeNull();
    expect(block?.querySelector('.md-diagram-label')?.textContent).toBe('Workflow');
    expect(block?.querySelector('svg[data-testid="mermaid-svg"]')).not.toBeNull();

    // No card chrome, Preview/Markdown tabs, zoom controls, SVG download, or Copy buttons
    expect(element.querySelector('.md-preview-card')).toBeNull();
    expect(element.querySelector('.md-preview-tab')).toBeNull();
    expect(element.querySelector('.md-diagram-zoom-readout')).toBeNull();
    expect(element.querySelector('.md-copy-code')).toBeNull();
  });

  it('defers mermaid rendering while fence is still streaming and renders once closed', async () => {
    const partial = '```mermaid\nxychart-beta\n  x-axis [h1, h8]';
    await act(async () => root.render(<MarkdownRenderer content={partial} streaming />));
    await flushMicrotasks();

    expect(renderSpy).not.toHaveBeenCalled();
    expect(element.querySelector('.md-diagram-label')?.textContent).toBe('Chart');
    expect(element.querySelector('.md-diagram-loading')?.textContent).toContain('Preparing chart');

    const complete = `${partial}\n  bar [24.9, 25.8]\n\`\`\``;
    await act(async () => root.render(<MarkdownRenderer content={complete} streaming={false} />));
    await flushMicrotasks();

    expect(renderSpy).toHaveBeenCalledTimes(1);
    expect(element.querySelector('.md-diagram-label')?.textContent).toBe('Chart');
    expect(element.querySelector('svg[data-testid="mermaid-svg"]')).not.toBeNull();
  });

  it('shows a clean fallback note without raw preview/markdown tabs when mermaid render fails', async () => {
    renderSpy.mockRejectedValueOnce(new Error('Parse error'));
    const bad = '```mermaid\ngraph TD\n  A -->\n```';
    await act(async () => root.render(<MarkdownRenderer content={bad} />));
    await flushMicrotasks();

    expect(element.querySelector('.md-diagram-fallback-note')).not.toBeNull();
    expect(element.querySelector('.md-preview-tab')).toBeNull();
  });

  it('renders fenced markdown blocks directly as normal text with nested diagrams', async () => {
    const content = [
      '````markdown',
      '## Sketch Summary',
      '> [!NOTE]',
      '> Grounded in Section 3.2.1.',
      '- [x] Scale dot products',
      '- [ ] Compare multi-head ablations',
      '',
      '```mermaid',
      'sequenceDiagram',
      '  Encoder->>Decoder: Cross-Attention',
      '```',
      '````',
    ].join('\n');

    await act(async () => root.render(<MarkdownRenderer content={content} />));
    await flushMicrotasks();

    expect(element.querySelector('.md-preview-card')).toBeNull();
    expect(element.querySelector('.md-preview-tab')).toBeNull();
    expect(element.querySelector('.md-h2')?.textContent).toBe('Sketch Summary');
    expect(element.querySelector('.md-callout.is-note .md-callout-title')?.textContent).toBe('Note');
    const checkboxes = element.querySelectorAll<HTMLInputElement>('.md-task-checkbox');
    expect(checkboxes).toHaveLength(2);
    expect(checkboxes[0].checked).toBe(true);
    expect(checkboxes[1].checked).toBe(false);
    expect(element.querySelector('.md-diagram-block .md-diagram-label')?.textContent).toBe('Sequence');
    expect(element.querySelector('svg[data-testid="mermaid-svg"]')).not.toBeNull();
  });

  it('groups consecutive blockquote lines into one blockquote element', async () => {
    const content = '> Line one\n> Line two';
    await act(async () => root.render(<MarkdownRenderer content={content} />));
    expect(element.querySelectorAll('blockquote.md-blockquote')).toHaveLength(1);
    expect(element.querySelector('blockquote.md-blockquote')?.textContent).toContain('Line one');
    expect(element.querySelector('blockquote.md-blockquote')?.textContent).toContain('Line two');
  });

  it('strips leading direct-answer preambles without altering normal prose', async () => {
    expect(stripDirectAnswerPreamble('### Trả lời trực tiếp\nCơ chế attention nhân Q với K.')).toBe('Cơ chế attention nhân Q với K.');
    expect(stripDirectAnswerPreamble('**Trả lời trực tiếp:** Mô hình dùng self-attention.')).toBe('Mô hình dùng self-attention.');
    expect(stripDirectAnswerPreamble('Direct Answer: Scaled dot-product attention.')).toBe('Scaled dot-product attention.');
    expect(stripDirectAnswerPreamble('Direct answer accuracy improves by 4%.')).toBe('Direct answer accuracy improves by 4%.');

    await act(async () => root.render(<MarkdownRenderer content={'**Trả lời trực tiếp:** Cơ chế cốt lõi [p1].'} />));
    expect(element.textContent).toBe('Cơ chế cốt lõi [p1].');
    expect(element.textContent).not.toContain('Trả lời trực tiếp');
  });

  it('provides an expand button on rendered mermaid workflows that opens a zoomable modal', async () => {
    const content = [
      '```mermaid',
      'flowchart LR',
      '  Input["Input"] --> Encoder["Encoder"]',
      '```',
    ].join('\n');

    await act(async () => root.render(<MarkdownRenderer content={content} />));
    await flushMicrotasks();

    const expandBtn = element.querySelector<HTMLButtonElement>('.md-diagram-expand-btn');
    expect(expandBtn).not.toBeNull();
    expect(document.querySelector('.md-diagram-modal')).toBeNull();

    await act(async () => expandBtn!.click());
    const modal = document.querySelector('.md-diagram-modal');
    expect(modal).not.toBeNull();
    expect(modal?.querySelector('svg[data-testid="mermaid-svg"]')).not.toBeNull();

    const zoomIn = modal?.querySelector<HTMLButtonElement>('button[aria-label="Zoom in"]');
    expect(zoomIn).not.toBeNull();
    await act(async () => zoomIn!.click());
    expect(modal?.querySelector('.md-diagram-modal-reset')?.textContent).toBe('125%');

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    });
    expect(document.querySelector('.md-diagram-modal')).toBeNull();
  });
});
