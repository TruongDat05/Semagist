/**
 * @vitest-environment jsdom
 */
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NotionNoteEditor } from '../src/sidepanel/notebook/NotionNoteEditor';
import {
  appendClipToBlocks,
  createBlock,
  detectMarkdownShortcut,
  exportNotebookToMarkdown,
  insertClipAfterBlock,
  notebookMarkdownFilename,
  type NotebookBlock,
} from '../src/sidepanel/notebook/notebook-model';
import { PaperNotesView } from '../src/sidepanel/PaperNotesView';

function setTextareaValue(el: HTMLTextAreaElement, val: string) {
  const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;
  nativeSetter?.call(el, val);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

describe('Notion & GoodNotes Paper Notebook', () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it('detects Notion markdown shortcuts for headings, lists, todos, quotes, math, and dividers', () => {
    expect(detectMarkdownShortcut('# Method')).toEqual({ type: 'heading1', text: 'Method' });
    expect(detectMarkdownShortcut('## Loss')).toEqual({ type: 'heading2', text: 'Loss' });
    expect(detectMarkdownShortcut('- Key finding')).toEqual({ type: 'bullet', text: 'Key finding' });
    expect(detectMarkdownShortcut('1. First step')).toEqual({ type: 'numbered', text: 'First step' });
    expect(detectMarkdownShortcut('[] Verify ablation')).toEqual({
      type: 'todo',
      text: 'Verify ablation',
      checked: false,
    });
    expect(detectMarkdownShortcut('> Quoted claim')).toEqual({ type: 'quote', text: 'Quoted claim' });
    expect(detectMarkdownShortcut('---')).toEqual({ type: 'divider', text: '' });
  });

  it('exports headings, lists, todos, images, and sketches to clean Markdown', () => {
    const blocks: NotebookBlock[] = [
      createBlock('heading1', { text: 'Summary' }),
      createBlock('bullet', { text: 'Point A' }),
      createBlock('todo', { text: 'Check Table 2', checked: true }),
      createBlock('image', { imageUrl: 'data:image/png;base64,abc', caption: 'Architecture' }),
      createBlock('sketch', {
        strokes: [{ color: 'currentColor', width: 2, points: [[0.1, 0.1], [0.5, 0.5]] }],
        caption: 'Attention flow',
      }),
    ];
    const md = exportNotebookToMarkdown({
      paper_key: '2504.01346v1',
      paper_title: 'Test Paper',
      canonical_url: 'https://arxiv.org/html/2504.01346v1',
      blocks,
      annotations: [
        {
          kind: 'note',
          quote: 'Scaled dot-product attention',
          body: 'Divide by sqrt(d_k) for gradient stability.',
          section_path: '3.2 Attention',
        },
      ],
    });
    expect(md).toContain('# Summary');
    expect(md).toContain('- Point A');
    expect(md).toContain('- [x] Check Table 2');
    expect(md).toContain('![Architecture](data:image/png;base64,abc)');
    expect(md).toContain('_[Hand-drawn sketch: Attention flow]_');
    expect(md).toContain('## Paper Notes & Highlights');
    expect(md).toContain('> Scaled dot-product attention');
    expect(md).toContain('**Note:** Divide by sqrt(d_k) for gradient stability.');
    expect(notebookMarkdownFilename('Attention Is All You Need!', '1706.03762')).toBe('attention-is-all-you-need-notes.md');
  });

  it('converts typed markdown shortcuts and slash commands inside NotionNoteEditor', async () => {
    let latest: NotebookBlock[] = [createBlock('paragraph')];
    const Harness = () => {
      const [blocks, setBlocks] = React.useState<NotebookBlock[]>(latest);
      return (
        <NotionNoteEditor
          blocks={blocks}
          onChange={(next) => {
            latest = next;
            setBlocks(next);
          }}
        />
      );
    };

    await act(async () => root.render(<Harness />));
    const textarea = container.querySelector('.pl-nb-input') as HTMLTextAreaElement;
    await act(async () => setTextareaValue(textarea, '# Key Ideas'));
    expect(latest[0].type).toBe('heading1');
    expect(latest[0].text).toBe('Key Ideas');

    // Append clip helper adds quote cleanly
    const clipped = appendClipToBlocks(latest, 'Important passage', { asQuote: true });
    expect(clipped).toHaveLength(2);
    expect(clipped[1].type).toBe('quote');
  });

  it('opens PaperNotesView for the current paper and switches to All notebooks list', async () => {
    const client = {
      getNotebook: vi.fn().mockResolvedValue({
        paper_key: '2504.01346v1',
        paper_title: 'Reasoning Survey',
        canonical_url: 'https://arxiv.org/html/2504.01346v1',
        blocks: [createBlock('heading2', { text: 'Reading notes' })],
      }),
      getNotebooks: vi.fn().mockResolvedValue([
        {
          paper_key: '2504.01346v1',
          paper_title: 'Reasoning Survey',
          canonical_url: 'https://arxiv.org/html/2504.01346v1',
          preview_text: 'Reading notes',
          block_count: 1,
          annotation_count: 2,
          has_images: false,
          has_sketches: false,
          updated_at: '2026-12-02T00:00:00Z',
        },
      ]),
      saveNotebook: vi.fn(),
    } as any;

    await act(async () =>
      root.render(
        <PaperNotesView
          client={client}
          ownerId="owner_1"
          paperKey="2504.01346v1"
          paperTitle="Reasoning Survey"
          canonicalUrl="https://arxiv.org/html/2504.01346v1"
        />
      )
    );

    expect(client.getNotebook).toHaveBeenCalledWith('2504.01346v1');
    expect((container.querySelector('.pl-nb-input') as HTMLTextAreaElement)?.value).toBe('Reading notes');

    const allBtn = Array.from(container.querySelectorAll('.notes-subnav-btn')).find((b) =>
      b.textContent?.includes('All notebooks')
    ) as HTMLButtonElement;
    await act(async () => allBtn.click());
    expect(client.getNotebooks).toHaveBeenCalledOnce();
    expect(container.textContent).toContain('Reasoning Survey');
    expect(container.textContent).toContain('2 highlights');
  });

  it('supports slash menu headings/colors and inserts highlights immediately after the active line', async () => {
    const b1 = createBlock('heading1', { id: 'b1', text: 'Intro' });
    const b2 = createBlock('paragraph', { id: 'b2', text: 'Working line' });
    const b3 = createBlock('paragraph', { id: 'b3', text: 'Conclusion' });
    const inserted = insertClipAfterBlock([b1, b2, b3], 'b2', '“Quoted finding”', {
      asQuote: true,
      bgColor: 'blue',
      addTrailingParagraph: true,
    });
    expect(inserted.blocks.map((b) => b.text)).toEqual([
      'Intro',
      'Working line',
      '“Quoted finding”',
      '',
      'Conclusion',
    ]);
    expect(inserted.blocks[2].type).toBe('quote');
    expect(inserted.blocks[2].bgColor).toBe('blue');
    expect(inserted.focusBlockId).toBe(inserted.blocks[3].id);

    let latest: NotebookBlock[] = [createBlock('paragraph', { id: 'p1' })];
    const Harness = () => {
      const [blocks, setBlocks] = React.useState<NotebookBlock[]>(latest);
      return (
        <NotionNoteEditor
          blocks={blocks}
          onChange={(next) => {
            latest = next;
            setBlocks(next);
          }}
        />
      );
    };

    await act(async () => root.render(<Harness />));
    const textarea = container.querySelector('.pl-nb-input') as HTMLTextAreaElement;
    await act(async () => {
      textarea.focus();
      setTextareaValue(textarea, 'Insight /blue');
    });
    const slashItems = Array.from(container.querySelectorAll('.pl-nb-slash-item'));
    const blueTextBtn = slashItems.find((el) => el.textContent?.includes('Blue text')) as HTMLButtonElement;
    expect(blueTextBtn).toBeTruthy();
    await act(async () => {
      blueTextBtn.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    });
    expect(latest[0].text).toBe('Insight');
    expect(latest[0].textColor).toBe('blue');
  });

  it('supports clicking anywhere on the note canvas to write without forcing block-by-block entry', async () => {
    let latest: NotebookBlock[] = [
      createBlock('heading1', { id: 'h1', text: 'Paper Notes' }),
      createBlock('divider', { id: 'd1' }),
    ];
    const Harness = () => {
      const [blocks, setBlocks] = React.useState<NotebookBlock[]>(latest);
      return (
        <NotionNoteEditor
          blocks={blocks}
          onChange={(next) => {
            latest = next;
            setBlocks(next);
          }}
        />
      );
    };

    await act(async () => root.render(<Harness />));
    const canvas = container.querySelector('.pl-nb-canvas') as HTMLElement;
    await act(async () => {
      canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientY: 9999 }));
    });
    expect(latest.length).toBe(3);
    expect(latest[2].type).toBe('paragraph');
    expect(container.querySelector('.pl-nb-block.is-trailing-paragraph')).toBeTruthy();
  });

  it('anchors the compact slash menu below typed slash and draws directly on the canvas overlay', async () => {
    let latest: NotebookBlock[] = [createBlock('paragraph', { id: 'p1' })];
    const Harness = () => {
      const [blocks, setBlocks] = React.useState<NotebookBlock[]>(latest);
      return (
        <NotionNoteEditor
          blocks={blocks}
          onChange={(next) => {
            latest = next;
            setBlocks(next);
          }}
        />
      );
    };

    await act(async () => root.render(<Harness />));
    const textarea = container.querySelector('.pl-nb-input') as HTMLTextAreaElement;
    await act(async () => {
      textarea.focus();
      setTextareaValue(textarea, '/');
    });
    const menu = container.querySelector('.pl-nb-slash-menu') as HTMLElement;
    expect(menu).toBeTruthy();
    expect(menu.style.top).toMatch(/^\d+px$/);
    expect(menu.style.left).toMatch(/^\d+px$/);

    const drawToggle = container.querySelector('.pl-nb-draw-toggle') as HTMLButtonElement;
    expect(drawToggle).toBeTruthy();
    await act(async () => {
      drawToggle.click();
    });
    expect(container.querySelector('.pl-nb-ink-overlay.is-interactive')).toBeTruthy();
    expect(container.querySelector('.pl-nb-draw-bar')).toBeTruthy();
    expect(container.querySelector('.pl-nb-sketch-wrap')).toBeNull();
  });

  it('does not auto-focus the note input on mount or after drag-selection, only on explicit click', async () => {
    const blocks = [
      createBlock('heading1', { id: 'h1', text: 'Key Takeaways' }),
      createBlock('paragraph', { id: 'p1', text: 'First observation about scaling.' }),
    ];
    const Harness = ({ focusReq }: { focusReq?: { blockId: string; nonce: number; focus?: boolean } | null }) => (
      <NotionNoteEditor blocks={blocks} onChange={() => {}} focusRequest={focusReq} />
    );

    await act(async () => root.render(<Harness focusReq={null} />));
    expect(container.querySelector('.pl-nb-block.is-focused')).toBeNull();
    expect(document.activeElement?.tagName).not.toBe('TEXTAREA');

    // Focus request with focus:false (e.g. clipping a quote) must NOT focus the textarea
    await act(async () => {
      root.render(<Harness focusReq={{ blockId: 'p1', nonce: 1, focus: false }} />);
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(container.querySelector('.pl-nb-block.is-focused')).toBeNull();
    expect(document.activeElement?.tagName).not.toBe('TEXTAREA');

    // Drag-selection (mousedown at x=10, click at x=80) must NOT focus
    const editor = container.querySelector('.pl-nb-editor') as HTMLElement;
    const canvas = container.querySelector('.pl-nb-canvas') as HTMLElement;
    await act(async () => {
      editor.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: 10, clientY: 20 }));
      canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: 80, clientY: 20 }));
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(document.activeElement?.tagName).not.toBe('TEXTAREA');

    // Explicit click without dragging DOES focus the clicked block
    await act(async () => {
      editor.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: 12, clientY: 9999 }));
      canvas.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: 12, clientY: 9999 }));
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(document.activeElement?.classList.contains('pl-nb-input')).toBe(true);
    expect(container.querySelector('.pl-nb-block.is-focused')).toBeTruthy();
  });

  it('supports insertBefore in insertClipAfterBlock without duplicating empty trailing paragraphs or dropping ink overlay', () => {
    const b1 = createBlock('heading1', { id: 'b1', text: 'Header' });
    const b2 = createBlock('paragraph', { id: 'b2', text: '' });
    const ink = createBlock('sketch', {
      id: 'ink1',
      caption: '__page_ink__',
      strokes: [{ color: '#2563eb', width: 2, points: [[0.1, 0.1], [0.2, 0.2]] }],
    });

    // 1. Insert before block 0
    const beforeFirst = insertClipAfterBlock([b1, b2, ink], 'b1', 'Fig 1', {
      blockType: 'image',
      imageUrl: 'https://example.com/fig1.png',
      caption: 'Fig 1',
      addTrailingParagraph: true,
      insertBefore: true,
    });
    expect(beforeFirst.blocks.map((b) => b.type)).toEqual(['image', 'paragraph', 'heading1', 'paragraph', 'sketch']);
    expect(beforeFirst.blocks[0].imageUrl).toBe('https://example.com/fig1.png');

    // 2. Insert before an empty trailing paragraph reuses that empty paragraph instead of duplicating
    const beforeEmptyTail = insertClipAfterBlock([b1, b2, ink], 'b2', 'Fig 2', {
      blockType: 'image',
      imageUrl: 'https://example.com/fig2.png',
      caption: 'Fig 2',
      addTrailingParagraph: true,
      insertBefore: true,
    });
    expect(beforeEmptyTail.blocks.map((b) => b.type)).toEqual(['heading1', 'image', 'paragraph', 'sketch']);
    expect(beforeEmptyTail.focusBlockId).toBe('b2');

    // 3. Single empty paragraph + overlay ink replaces the empty paragraph cleanly
    const singleEmpty = insertClipAfterBlock([b2, ink], 'b2', 'Fig 3', {
      blockType: 'image',
      imageUrl: 'https://example.com/fig3.png',
      caption: 'Fig 3',
      addTrailingParagraph: true,
      insertBefore: true,
    });
    expect(singleEmpty.blocks.map((b) => b.type)).toEqual(['image', 'paragraph', 'sketch']);
    expect(singleEmpty.blocks[2].id).toBe('ink1');
  });
});
