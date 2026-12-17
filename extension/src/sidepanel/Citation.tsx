import katex from 'katex';
import { useId, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import './Citation.css';

function Quote({text}: {text: string}) {
  const parts = text.split(/(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\(.+?\\\)|(?<!\\)\$(?!\s)[^$\n]+?\$)/g);
  return <>{parts.map((part, index) => {
    if (index % 2 === 0 || part.length > 4096) return part;
    const displayMode = part.startsWith('$$') || part.startsWith('\\[');
    const delimiter = displayMode || part.startsWith('\\') ? 2 : 1;
    try {
      const html = katex.renderToString(part.slice(delimiter, -delimiter), {
        displayMode, trust: false, throwOnError: true, maxExpand: 300, maxSize: 10,
      });
      return <span key={index} dangerouslySetInnerHTML={{__html: html}} />;
    } catch {
      return part;
    }
  })}</>;
}

export interface CitationSource {
  passage_id: string;
  parent_passage_id?: string;
  source_title?: string;
  section_heading?: string;
  section_path?: string;
  text: string;
  source_type?: 'paper' | 'external' | 'comparison' | 'calculation' | 'attachment';
  source_url?: string;
  paper_id?: string;
  locator?: {element_id?: string | null; xpath?: string | null; page_number?: number | null};
}

/** Preview the supplied source verbatim; navigation remains owned by the reader. */
export function Citation({id, label, source, paperTitle, active, onSelect}: {
  id: string; label: number; source?: CitationSource; paperTitle?: string;
  active?: boolean; onSelect?: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [copyStatus, setCopyStatus] = useState('');
  const quoteId = useId();
  const copyPassage = async () => {
    try {
      await navigator.clipboard.writeText(source?.text || '');
      setCopyStatus('Copied');
    } catch { setCopyStatus('Could not copy'); }
  };
  const [style, setStyle] = useState<CSSProperties>({});
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLSpanElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const popupId = useId();
  const linkedUrl = source?.source_url || source?.locator?.xpath || '';
  const external = source && (['external', 'comparison'].includes(source.source_type || '') || /^ext_/.test(source.passage_id) || /^https?:/.test(source.locator?.xpath || ''));
  const url = /^https?:\/\//i.test(linkedUrl) ? linkedUrl : null;
  const show = () => { clearTimeout(timer.current); setOpen(true); };
  const hide = () => { clearTimeout(timer.current); timer.current = setTimeout(() => setOpen(false), 150); };
  useLayoutEffect(() => {
    if (!open || !trigger.current || !popup.current) return;
    const update = () => {
      const rect = trigger.current!.getBoundingClientRect();
      const height = popup.current!.offsetHeight;
      const width = Math.min(276, window.innerWidth - 24);
      const tokens = getComputedStyle(trigger.current!);
      // Respect sticky top chrome/headers so the popover never slides under or over the panel tabs.
      let topSafe = 12;
      const chatPane = trigger.current!.closest('.pl-chat-panel, .pl-reader-chat, aside');
      if (chatPane) {
        const headers = chatPane.querySelectorAll('.pl-panel-tabs, .pl-chat-header, .pl-reader-tabs, header');
        headers.forEach(el => {
          const r = el.getBoundingClientRect();
          if (r.height > 0 && r.bottom > topSafe && r.bottom < window.innerHeight * 0.4) {
            topSafe = Math.ceil(r.bottom) + 8;
          }
        });
      }
      const fitsAbove = rect.top - height - 16 >= topSafe;
      const belowTop = Math.min(rect.bottom + 12, window.innerHeight - height - 12);
      const top = fitsAbove
        ? rect.top - height - 16
        : Math.max(topSafe, belowTop);
      setStyle({width, left: Math.min(Math.max(12, rect.left - 12), window.innerWidth - width - 12),
        top, maxHeight: Math.max(60, window.innerHeight - top - 12),
        '--cite-paper': tokens.getPropertyValue('--reader-paper') || tokens.getPropertyValue('--color-bg'),
        '--cite-ink': tokens.getPropertyValue('--reader-ink') || tokens.getPropertyValue('--color-text-main'),
        '--cite-muted': tokens.getPropertyValue('--reader-muted') || tokens.getPropertyValue('--color-text-muted'),
        '--cite-line': tokens.getPropertyValue('--reader-line') || tokens.getPropertyValue('--color-border'),
      } as CSSProperties);
    };
    update();
    const frame = requestAnimationFrame(update);
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(popup.current);
    const themeObserver = new MutationObserver(update);
    themeObserver.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme', 'style', 'class']});
    const themeRoot = trigger.current.closest('[data-theme]');
    if (themeRoot && themeRoot !== document.documentElement) themeObserver.observe(themeRoot, {attributes: true, attributeFilter: ['data-theme', 'style', 'class']});
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, true);
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); trigger.current?.focus(); setOpen(false); } };
    document.addEventListener('keydown', escape);
    return () => { cancelAnimationFrame(frame); observer?.disconnect(); themeObserver.disconnect(); window.removeEventListener('resize', update); window.removeEventListener('scroll', update, true); document.removeEventListener('keydown', escape); clearTimeout(timer.current); };
  }, [open]);
  return <>
    <button ref={trigger} type="button" className={`citation-link ${active ? 'active' : ''}`}
      aria-label={`View source ${label}`} aria-describedby={open && source ? popupId : undefined}
      aria-haspopup={source ? 'dialog' : undefined} aria-expanded={source ? open : undefined}
      onKeyDown={event => { if (event.key === 'ArrowDown' && source) { event.preventDefault(); show(); requestAnimationFrame(() => popup.current?.querySelector<HTMLElement>('button, a')?.focus()); } }}
      onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={event => {
        if (!popup.current?.contains(event.relatedTarget)) hide();
      }} onClick={() => { setOpen(false); onSelect?.(id); }}>[{label}]</button>
    {open && source && createPortal(<span ref={popup} id={popupId} role="dialog" aria-label={`Source ${label}`}
      className={`citation-popover${expanded ? " is-expanded" : ""}`} style={style} onMouseEnter={show} onMouseLeave={hide}
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) hide(); }}>
      <span className="citation-popover-head">
        <span className="citation-popover-eyebrow">
          <span className="citation-popover-num">[{label}]</span>
          <span>{source.source_type === 'attachment' ? 'Image' : external ? 'External' : 'Paper'}</span>
        </span>
        {external && url ? (
          <a className="citation-popover-action" href={url} target="_blank" rel="noopener noreferrer" aria-label="Open external source">
            <span>Open</span>
            <span aria-hidden="true">↗</span>
          </a>
        ) : onSelect && source.source_type !== 'attachment' ? (
          <button type="button" className="citation-popover-action" onClick={() => { setOpen(false); onSelect(id); }} aria-label="Jump to passage in paper">
            <span>Jump</span>
            <span aria-hidden="true">→</span>
          </button>
        ) : null}
      </span>
      {(source.source_title || paperTitle) && <strong className="citation-popover-title">{source.source_title || paperTitle}</strong>}
      {(source.section_heading || source.section_path || source.locator?.page_number != null) && (
        <span className="citation-popover-location">
          {source.section_heading || source.section_path}
          {source.locator?.page_number != null ? `${source.section_heading || source.section_path ? ' · ' : ''}p. ${source.locator.page_number}` : ''}
        </span>
      )}
      <span id={quoteId} className="citation-popover-quote"><Quote text={source.text} /></span>
      <span className="citation-popover-footer">
        <button type="button" className="citation-popover-action" aria-expanded={expanded} aria-controls={quoteId}
          onClick={() => setExpanded(value => !value)}>{expanded ? 'Collapse passage' : 'Expand passage'}</button>
        <button type="button" className="citation-popover-action" onClick={copyPassage} aria-label="Copy source passage">Copy</button>
        <span role="status" className="citation-copy-status">{copyStatus}</span>
      </span>
    </span>, document.body)}
  </>;
}
