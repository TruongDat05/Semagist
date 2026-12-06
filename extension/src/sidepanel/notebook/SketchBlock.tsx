import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  DEFAULT_NOTEBOOK_LABELS,
  type NotebookEditorLabels,
  type SketchBackground,
  type SketchStroke,
} from './notebook-model';
import {
  NbIconDots,
  NbIconEraser,
  NbIconGrid,
  NbIconPlain,
  NbIconSketch,
  NbIconTrash,
  NbIconUndo,
} from './NotebookIcons';

interface SketchBlockProps {
  strokes: SketchStroke[];
  background: SketchBackground;
  caption?: string;
  monochromeOnly?: boolean;
  labels?: NotebookEditorLabels;
  onChange: (patch: { strokes?: SketchStroke[]; sketchBg?: SketchBackground; caption?: string }) => void;
}

const PEN_WIDTHS = [
  { id: 'fine', label: 'Fine', width: 1.6 },
  { id: 'med', label: 'Med', width: 2.8 },
  { id: 'bold', label: 'Bold', width: 4.8 },
] as const;

const COLOR_OPTIONS = [
  { id: 'currentColor', label: 'Ink' },
  { id: '#71717a', label: 'Muted' },
  { id: '#2563eb', label: 'Blue' },
  { id: '#b45309', label: 'Amber' },
] as const;

export function resolveInkColor(raw: string, host: HTMLElement | null): string {
  if (raw !== 'currentColor') return raw;
  if (host && typeof getComputedStyle === 'function') {
    return getComputedStyle(host).color || '#111113';
  }
  return '#111113';
}

/** Draw normalized freehand strokes smoothly onto a HiDPI HTML5 canvas. */
export function paintInkStrokes(
  canvas: HTMLCanvasElement,
  strokes: SketchStroke[],
  active?: SketchStroke | null,
  minSize: { width: number; height: number } = { width: 240, height: 150 }
): void {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const rect = canvas.getBoundingClientRect();
  const dpr = typeof window !== 'undefined' ? Math.min(2, window.devicePixelRatio || 1) : 1;
  const w = Math.max(minSize.width, Math.round(rect.width || canvas.width));
  const h = Math.max(minSize.height, Math.round(rect.height || canvas.height));
  if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
    canvas.width = w * dpr;
    canvas.height = h * dpr;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const all = active ? [...strokes, active] : strokes;
  for (const stroke of all) {
    if (!stroke.points.length) continue;
    ctx.save();
    ctx.strokeStyle = resolveInkColor(stroke.color, canvas);
    ctx.lineWidth = stroke.width;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    const [x0, y0] = stroke.points[0];
    ctx.moveTo(x0 * w, y0 * h);
    if (stroke.points.length === 2) {
      ctx.lineTo(stroke.points[1][0] * w, stroke.points[1][1] * h);
    } else {
      for (let i = 1; i < stroke.points.length - 1; i += 1) {
        const [cx, cy] = stroke.points[i];
        const [nx, ny] = stroke.points[i + 1];
        ctx.quadraticCurveTo(cx * w, cy * h, ((cx + nx) / 2) * w, ((cy + ny) / 2) * h);
      }
      const last = stroke.points[stroke.points.length - 1];
      ctx.lineTo(last[0] * w, last[1] * h);
    }
    ctx.stroke();
    ctx.restore();
  }
}

export const SketchBlock: React.FC<SketchBlockProps> = ({
  strokes,
  background,
  caption = '',
  monochromeOnly = false,
  labels = DEFAULT_NOTEBOOK_LABELS,
  onChange,
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [tool, setTool] = useState<'pen' | 'eraser'>('pen');
  const [penWidth, setPenWidth] = useState<number>(2.8);
  const [penColor, setPenColor] = useState<string>('currentColor');
  const activeStrokeRef = useRef<SketchStroke | null>(null);
  const drawingRef = useRef(false);

  const inkColors = monochromeOnly ? COLOR_OPTIONS.slice(0, 2) : COLOR_OPTIONS;

  const renderStrokes = useCallback((list: SketchStroke[], active?: SketchStroke | null) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    paintInkStrokes(canvas, list, active);
  }, []);

  useEffect(() => {
    renderStrokes(strokes);
  }, [strokes, renderStrokes]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || typeof ResizeObserver === 'undefined') return;
    const obs = new ResizeObserver(() => renderStrokes(strokes, activeStrokeRef.current));
    obs.observe(canvas);
    return () => obs.disconnect();
  }, [strokes, renderStrokes]);

  const toNormalized = (event: React.PointerEvent<HTMLCanvasElement>): [number, number] => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)));
    const y = Math.max(0, Math.min(1, (event.clientY - rect.top) / Math.max(1, rect.height)));
    return [Number(x.toFixed(4)), Number(y.toFixed(4))];
  };

  const eraseNear = (pt: [number, number]) => {
    const thresholdSq = 0.032 * 0.032;
    const filtered = strokes.filter(
      (s) => !s.points.some(([px, py]) => (px - pt[0]) ** 2 + (py - pt[1]) ** 2 <= thresholdSq)
    );
    if (filtered.length !== strokes.length) {
      onChange({ strokes: filtered });
    }
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const pt = toNormalized(event);
    if (tool === 'eraser') {
      drawingRef.current = true;
      event.currentTarget.setPointerCapture?.(event.pointerId);
      eraseNear(pt);
      return;
    }
    drawingRef.current = true;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    const stroke: SketchStroke = {
      color: penColor,
      width: penWidth,
      points: [pt, [Math.min(1, pt[0] + 0.001), pt[1]]],
    };
    activeStrokeRef.current = stroke;
    renderStrokes(strokes, stroke);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current) return;
    const pt = toNormalized(event);
    if (tool === 'eraser') {
      eraseNear(pt);
      return;
    }
    if (!activeStrokeRef.current) return;
    activeStrokeRef.current = {
      ...activeStrokeRef.current,
      points: [...activeStrokeRef.current.points, pt],
    };
    renderStrokes(strokes, activeStrokeRef.current);
  };

  const finishStroke = () => {
    if (!drawingRef.current) return;
    drawingRef.current = false;
    if (tool === 'pen' && activeStrokeRef.current) {
      const finished = activeStrokeRef.current;
      activeStrokeRef.current = null;
      onChange({ strokes: [...strokes, finished] });
    }
  };

  return (
    <div className="pl-nb-sketch-wrap">
      <div className="pl-nb-sketch-toolbar" role="toolbar" aria-label={labels.sketchToolsAria}>
        <div className="pl-nb-sketch-group">
          <button
            type="button"
            className={`pl-nb-sketch-btn ${tool === 'pen' ? 'is-active' : ''}`}
            aria-label={labels.sketchPen}
            title={labels.sketchPen}
            onClick={() => setTool('pen')}
          >
            <NbIconSketch size={13} />
            <span>{labels.sketchPen}</span>
          </button>
          <button
            type="button"
            className={`pl-nb-sketch-btn ${tool === 'eraser' ? 'is-active' : ''}`}
            aria-label={labels.sketchErase}
            title={labels.sketchErase}
            onClick={() => setTool('eraser')}
          >
            <NbIconEraser size={13} />
            <span>{labels.sketchErase}</span>
          </button>
        </div>

        <div className="pl-nb-sketch-group">
          {PEN_WIDTHS.map((w) => {
            const wLabel = w.id === 'fine' ? labels.sketchFine : w.id === 'med' ? labels.sketchMed : labels.sketchBold;
            return (
              <button
                key={w.id}
                type="button"
                className={`pl-nb-sketch-btn ${tool === 'pen' && penWidth === w.width ? 'is-active' : ''}`}
                onClick={() => {
                  setTool('pen');
                  setPenWidth(w.width);
                }}
                title={wLabel}
              >
                {wLabel}
              </button>
            );
          })}
        </div>

        {inkColors.length > 1 && (
          <div className="pl-nb-sketch-group" aria-label="Ink color">
            {inkColors.map((c) => (
              <button
                key={c.id}
                type="button"
                className={`pl-nb-sketch-swatch ${penColor === c.id ? 'is-active' : ''}`}
                aria-label={`${c.label} ink`}
                title={c.label}
                onClick={() => {
                  setTool('pen');
                  setPenColor(c.id);
                }}
              >
                <span
                  style={{
                    backgroundColor: c.id === 'currentColor' ? 'var(--nb-ink)' : c.id,
                  }}
                />
              </button>
            ))}
          </div>
        )}

        <div className="pl-nb-sketch-group">
          {(['dots', 'grid', 'blank'] as const).map((bg) => {
            const bgLabel = bg === 'dots' ? labels.sketchDots : bg === 'grid' ? labels.sketchGrid : labels.sketchPlain;
            return (
              <button
                key={bg}
                type="button"
                className={`pl-nb-sketch-btn ${background === bg ? 'is-active' : ''}`}
                aria-label={bgLabel}
                onClick={() => onChange({ sketchBg: bg })}
                title={bgLabel}
              >
                {bg === 'dots' ? <NbIconDots size={12} /> : bg === 'grid' ? <NbIconGrid size={12} /> : <NbIconPlain size={12} />}
                <span>{bgLabel}</span>
              </button>
            );
          })}
        </div>

        <div className="pl-nb-sketch-group pl-nb-sketch-right">
          <button
            type="button"
            className="pl-nb-sketch-btn"
            aria-label={labels.sketchUndo}
            title={labels.sketchUndo}
            disabled={strokes.length === 0}
            onClick={() => onChange({ strokes: strokes.slice(0, -1) })}
          >
            <NbIconUndo size={13} />
          </button>
          <button
            type="button"
            className="pl-nb-sketch-btn"
            aria-label={labels.sketchClear}
            title={labels.sketchClear}
            disabled={strokes.length === 0}
            onClick={() => onChange({ strokes: [] })}
          >
            <NbIconTrash size={13} />
          </button>
        </div>
      </div>

      <canvas
        ref={canvasRef}
        className={`pl-nb-sketch-canvas bg-${background}`}
        aria-label={labels.sketchCanvasAria}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={finishStroke}
        onPointerCancel={finishStroke}
      />

      <input
        type="text"
        className="pl-nb-caption-input"
        placeholder={labels.sketchCaptionPlaceholder}
        value={caption}
        maxLength={300}
        onChange={(e) => onChange({ caption: e.target.value })}
      />
    </div>
  );
};
