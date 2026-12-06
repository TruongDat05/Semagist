import { useId, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import './Citation.css';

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
      const width = Math.min(300, window.innerWidth - 24);
      const tokens = getComputedStyle(trigger.current!);
      setStyle({width, left: Math.min(Math.max(12, rect.left - 12), window.innerWidth - width - 12),
        top: Math.max(12, rect.top > height + 24 ? rect.top - height - 16 : Math.min(rect.bottom + 16, window.innerHeight - height - 12)),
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
      className="citation-popover" style={style} onMouseEnter={show} onMouseLeave={hide}
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) hide(); }}>
      <span className="citation-popover-head">
        <span className="citation-popover-eyebrow">
          Source {String(label).padStart(2, '0')} · {source.source_type === 'attachment' ? 'Image observations (machine-interpreted)' : external ? 'External source' : 'Current paper'}
        </span>
        {external && url ? (
          <a className="citation-popover-head-link" href={url} target="_blank" rel="noopener noreferrer" aria-label="Open external source">↗</a>
        ) : onSelect && source.source_type !== 'attachment' ? (
          <button type="button" className="citation-popover-head-link" onClick={() => { setOpen(false); onSelect(id); }} aria-label="Jump to passage in paper">↗</button>
        ) : null}
      </span>
      {(source.source_title || paperTitle) && <strong className="citation-popover-title">{source.source_title || paperTitle}</strong>}
      {(source.section_heading || source.section_path || source.locator?.page_number != null) && (
        <span className="citation-popover-location">
          {source.section_heading || source.section_path}
          {source.locator?.page_number != null ? `${source.section_heading || source.section_path ? ' · ' : ''}Page ${source.locator.page_number}` : ''}
        </span>
      )}
      <span className="citation-popover-quote">{source.text}</span>
      {external && url ? (
        <a className="citation-popover-jump" href={url} target="_blank" rel="noopener noreferrer">
          <span>View source</span>
          <span aria-hidden="true">↗</span>
        </a>
      ) : onSelect && source.source_type !== 'attachment' ? (
        <button type="button" className="citation-popover-jump" onClick={() => { setOpen(false); onSelect(id); }}>
          <span>View in paper</span>
          <span aria-hidden="true">→</span>
        </button>
      ) : null}
    </span>, document.body)}
  </>;
}
