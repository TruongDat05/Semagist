import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

export interface MarkdownDiagramProps {
  source: string;
  pending?: boolean;
}

type MermaidModule = typeof import('mermaid').default;

let mermaidPromise: Promise<MermaidModule> | null = null;
let renderQueue: Promise<void> = Promise.resolve();

function loadMermaid(): Promise<MermaidModule> {
  if (!mermaidPromise) {
    mermaidPromise = import('mermaid').then((mod) => mod.default ?? (mod as unknown as MermaidModule));
  }
  return mermaidPromise;
}

function enqueueMermaidRender<T>(task: () => Promise<T>): Promise<T> {
  const run = renderQueue.then(task, task);
  renderQueue = run.then(() => undefined, () => undefined);
  return run;
}

export function inferDiagramKind(source: string): string {
  const lines = source
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('%%'));
  const first = lines[0]?.toLowerCase() ?? '';
  if (/^(?:flowchart|graph)\b/.test(first)) return 'Workflow';
  if (/^sequencediagram\b/.test(first)) return 'Sequence';
  if (/^statediagram(?:-v2)?\b/.test(first)) return 'State Machine';
  if (/^classdiagram\b/.test(first)) return 'Class Diagram';
  if (/^erdiagram\b/.test(first)) return 'ER Diagram';
  if (/^xychart(?:-beta)?\b/.test(first)) return 'Chart';
  if (/^pie\b/.test(first)) return 'Pie Chart';
  if (/^(?:gantt|timeline)\b/.test(first)) return 'Timeline';
  if (/^mindmap\b/.test(first)) return 'Mindmap';
  if (/^quadrantchart\b/.test(first)) return 'Quadrant';
  if (/^gitgraph\b/.test(first)) return 'Git Graph';
  if (/^block(?:-beta)?\b/.test(first)) return 'Architecture';
  return 'Diagram';
}

function detectDarkTheme(el: HTMLElement | null): boolean {
  if (typeof document === 'undefined') return false;
  const scoped = el?.closest?.('[data-theme]')?.getAttribute('data-theme');
  if (scoped) return scoped === 'dark';
  return document.documentElement?.getAttribute('data-theme') === 'dark';
}

function useDarkThemeFlag(anchorRef: React.RefObject<HTMLDivElement | null>): boolean {
  const [isDark, setIsDark] = useState<boolean>(() => detectDarkTheme(null));

  useEffect(() => {
    const update = () => setIsDark(detectDarkTheme(anchorRef.current));
    update();
    if (typeof MutationObserver === 'undefined') return;
    const targets: Node[] = [];
    if (document.documentElement) targets.push(document.documentElement);
    const scopedHost = anchorRef.current?.closest?.('[data-theme]');
    if (scopedHost && scopedHost !== document.documentElement) targets.push(scopedHost);
    const observer = new MutationObserver(update);
    for (const target of targets) {
      observer.observe(target, { attributes: true, attributeFilter: ['data-theme'] });
    }
    return () => observer.disconnect();
  }, [anchorRef]);

  return isDark;
}

function buildMermaidConfig(isDark: boolean) {
  return {
    startOnLoad: false,
    suppressErrors: true,
    securityLevel: 'strict' as const,
    theme: (isDark ? 'dark' : 'neutral') as 'dark' | 'neutral',
    fontFamily: "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
    flowchart: {
      useMaxWidth: true,
      htmlLabels: true,
      curve: 'basis' as const,
      padding: 14,
    },
    sequence: {
      useMaxWidth: true,
      mirrorActors: false,
    },
    themeVariables: isDark
      ? {
          background: 'transparent',
          primaryColor: '#1f2937',
          primaryBorderColor: '#4b5563',
          primaryTextColor: '#f3f4f6',
          lineColor: '#9ca3af',
          secondaryColor: '#111827',
          tertiaryColor: '#1e293b',
        }
      : {
          background: 'transparent',
          primaryColor: '#f8fafc',
          primaryBorderColor: '#cbd5e1',
          primaryTextColor: '#111827',
          lineColor: '#475569',
          secondaryColor: '#f1f5f9',
          tertiaryColor: '#ffffff',
        },
  };
}

export const MarkdownDiagram: React.FC<MarkdownDiagramProps> = ({ source, pending = false }) => {
  const rawId = useId();
  const safeId = useMemo(() => `pl-mmd-${rawId.replace(/[^A-Za-z0-9_-]/g, '')}`, [rawId]);
  const containerRef = useRef<HTMLDivElement>(null);
  const isDark = useDarkThemeFlag(containerRef);
  const kindLabel = useMemo(() => inferDiagramKind(source), [source]);

  const [svg, setSvg] = useState<string>('');
  const [renderFailed, setRenderFailed] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [zoom, setZoom] = useState(1);
  const expandBtnRef = useRef<HTMLButtonElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const modalRef = useRef<HTMLDivElement>(null);
  const modalTitleId = `${safeId}-modal-title`;

  const trimmed = source.trim();

  useEffect(() => {
    if (!expanded) return;
    const prevOverflow = typeof document !== 'undefined' ? document.body.style.overflow : '';
    if (typeof document !== 'undefined') document.body.style.overflow = 'hidden';
    const focusTimer = window.setTimeout(() => closeBtnRef.current?.focus(), 20);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setExpanded(false);
        return;
      }
      if (event.key === '+' || event.key === '=') {
        event.preventDefault();
        setZoom((z) => Math.min(2.5, Number((z + 0.25).toFixed(2))));
        return;
      }
      if (event.key === '-' || event.key === '_') {
        event.preventDefault();
        setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))));
        return;
      }
      if (event.key === '0') {
        event.preventDefault();
        setZoom(1);
        return;
      }
      if (event.key === 'Tab' && modalRef.current) {
        const focusable = Array.from(
          modalRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((node) => node.getClientRects().length > 0);
        if (focusable.length === 0) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.clearTimeout(focusTimer);
      window.removeEventListener('keydown', onKeyDown, true);
      if (typeof document !== 'undefined') document.body.style.overflow = prevOverflow;
      window.requestAnimationFrame(() => {
        if (expandBtnRef.current?.isConnected) expandBtnRef.current.focus();
      });
    };
  }, [expanded]);

  useEffect(() => {
    if (pending || !trimmed) {
      setSvg('');
      setRenderFailed(false);
      setRendering(false);
      return;
    }

    let cancelled = false;
    setRendering(true);
    setRenderFailed(false);

    void enqueueMermaidRender(async () => {
      const mermaid = await loadMermaid();
      if (cancelled) return;
      mermaid.initialize(buildMermaidConfig(isDark));
      const renderId = `${safeId}-${Date.now()}`;
      const result = await mermaid.render(renderId, trimmed);
      if (cancelled) return;
      if (result && typeof result.svg === 'string' && result.svg.trim().startsWith('<svg')) {
        setSvg(result.svg);
        setRenderFailed(false);
      } else {
        setSvg('');
        setRenderFailed(true);
      }
    })
      .catch(() => {
        if (!cancelled) {
          setSvg('');
          setRenderFailed(true);
        }
      })
      .finally(() => {
        if (!cancelled) setRendering(false);
      });

    return () => {
      cancelled = true;
    };
  }, [trimmed, pending, isDark, safeId]);

  const canExpand = Boolean(svg && !renderFailed && !pending);

  const expandedModal =
    expanded && canExpand && typeof document !== 'undefined'
      ? createPortal(
          <div
            className="md-diagram-modal-backdrop"
            data-theme={isDark ? 'dark' : 'light'}
            role="presentation"
            onClick={() => setExpanded(false)}
          >
            <div
              ref={modalRef}
              className="md-diagram-modal"
              role="dialog"
              aria-modal="true"
              aria-labelledby={modalTitleId}
              onClick={(e) => e.stopPropagation()}
            >
              <header className="md-diagram-modal-header">
                <div className="md-diagram-modal-title-group">
                  <span id={modalTitleId} className="md-diagram-modal-title">
                    {kindLabel}
                  </span>
                </div>
                <div className="md-diagram-modal-controls">
                  <button
                    type="button"
                    className="md-diagram-modal-btn"
                    aria-label="Zoom out"
                    title="Zoom out (-)"
                    disabled={zoom <= 0.5}
                    onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))))}
                  >
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                      <line x1="5" y1="12" x2="19" y2="12" />
                    </svg>
                  </button>
                  <button
                    type="button"
                    className="md-diagram-modal-btn md-diagram-modal-reset"
                    aria-label="Reset zoom to 100%"
                    title="Reset zoom (0)"
                    onClick={() => setZoom(1)}
                  >
                    {Math.round(zoom * 100)}%
                  </button>
                  <button
                    type="button"
                    className="md-diagram-modal-btn"
                    aria-label="Zoom in"
                    title="Zoom in (+)"
                    disabled={zoom >= 2.5}
                    onClick={() => setZoom((z) => Math.min(2.5, Number((z + 0.25).toFixed(2))))}
                  >
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                      <line x1="12" y1="5" x2="12" y2="19" />
                      <line x1="5" y1="12" x2="19" y2="12" />
                    </svg>
                  </button>
                  <button
                    ref={closeBtnRef}
                    type="button"
                    className="md-diagram-modal-btn md-diagram-modal-close"
                    aria-label={`Close expanded ${kindLabel.toLowerCase()}`}
                    title="Close (Esc)"
                    onClick={() => setExpanded(false)}
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                      <line x1="18" y1="6" x2="6" y2="18" />
                      <line x1="6" y1="6" x2="18" y2="18" />
                    </svg>
                  </button>
                </div>
              </header>
              <div className="md-diagram-modal-body">
                <div
                  className="md-diagram-modal-svg"
                  style={{ width: `${Math.round(zoom * 100)}%` }}
                  dangerouslySetInnerHTML={{ __html: svg }}
                />
              </div>
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <>
      <figure ref={containerRef} className="md-diagram-block" aria-label={kindLabel}>
        <div className="md-diagram-header">
          <figcaption className="md-diagram-label">{kindLabel}</figcaption>
          {canExpand && (
            <button
              ref={expandBtnRef}
              type="button"
              className="md-diagram-expand-btn"
              aria-label={`Expand ${kindLabel.toLowerCase()}`}
              title={`Expand ${kindLabel.toLowerCase()}`}
              onClick={() => {
                setZoom(1);
                setExpanded(true);
              }}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <polyline points="15 3 21 3 21 9" />
                <polyline points="9 21 3 21 3 15" />
                <line x1="21" y1="3" x2="14" y2="10" />
                <line x1="3" y1="21" x2="10" y2="14" />
              </svg>
              <span>Expand</span>
            </button>
          )}
        </div>

        {pending ? (
          <div className="md-diagram-loading" role="status">
            Preparing {kindLabel.toLowerCase()}…
          </div>
        ) : rendering && !svg ? (
          <div className="md-diagram-loading" role="status">
            Rendering {kindLabel.toLowerCase()}…
          </div>
        ) : svg && !renderFailed ? (
          <div
            className="md-diagram-canvas"
            dangerouslySetInnerHTML={{ __html: svg }}
          />
        ) : (
          <div className="md-diagram-fallback-note" role="status">
            Unable to render {kindLabel.toLowerCase()} diagram.
          </div>
        )}
      </figure>
      {expandedModal}
    </>
  );
};
