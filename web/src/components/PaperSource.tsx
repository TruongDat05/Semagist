import { forwardRef, useEffect, useLayoutEffect, useRef } from 'react';
import {
  applyAnnotationsToSource,
  captureSpatialAnchor,
  clearShadowSelection,
  collectTextSegments,
  computeSourceHash,
  extractSelectionDraft,
  isSpatialAnnotation,
  parseSpatialGeometry,
  resolveSpatialAnchorElement,
  type AnnotationColor,
  type AnnotationRecord,
  type AnnotationTool,
  type AreaGeometry,
  type InkGeometry,
  type ResolvedAnnotation,
  type SelectionDraft,
  type SelectionRect,
} from '../annotations';
import { assetUrl } from '../environment';

let mathFont: FontFace | undefined;

const SHADOW_ANNOTATION_CSS = `

:host([data-theme="light"]) {
  --background-color: #faf8f5;
  --text-color: #1c1917;
  --border-color: #3f3b35;
  --border-light-color: #cfc6b8;
  --link-text-color: #1d5fa7;
  --email-link-color: #1d5fa7;
  --note-mark-color: #1d5fa7;
  --note-highlight-color: #f3ecd9;
  --selection-color: #e7eef8;
  --surface-subtle: #f3eee4;
  --headings-font-family: 'Inter', 'Geist', system-ui, -apple-system, sans-serif;
  --text-font-family: 'Inter', 'Geist', system-ui, -apple-system, sans-serif;
  --code-font-family: 'JetBrains Mono', 'Geist Mono', ui-monospace, monospace;
  --math-font-family: 'STIX Two Math', 'Cambria Math', math;
  --math-caligraphic-font-family: 'STIX Two Math', 'Cambria Math', math;
  --pl-ann-amber: rgba(234, 179, 8, 0.3);
  --pl-ann-moss: rgba(37, 99, 235, 0.18);
  --pl-ann-sky: rgba(14, 165, 233, 0.24);
  --pl-ann-rose: rgba(244, 63, 94, 0.22);
  --pl-ann-amber-line: #ca8a04;
  --pl-ann-moss-line: #1d5fa7;
  --pl-ann-sky-line: #0284c7;
  --pl-ann-rose-line: #e11d48;
  --pl-fb-bg: #f4efe6;
  --pl-fb-border: #d7cebf;
  --pl-fb-ink: #1c1917;
  --pl-fb-muted: #5e584e;
  --pl-fb-link: #1d5fa7;
}

:host([data-theme="dark"]) {
  color-scheme: dark;
  --background-color: #11151c;
  --text-color: #e6ebf2;
  --border-color: #303947;
  --border-light-color: #465164;
  --link-text-color: #60a5fa;
  --email-link-color: #60a5fa;
  --note-mark-color: #60a5fa;
  --surface-subtle: #181e28;
  --text-color-author-black-dark: #e6ebf2;
  --headings-font-family: 'Inter', 'Geist', system-ui, -apple-system, sans-serif;
  --text-font-family: 'Inter', 'Geist', system-ui, -apple-system, sans-serif;
  --code-font-family: 'JetBrains Mono', 'Geist Mono', ui-monospace, monospace;
  --math-font-family: 'STIX Two Math', 'Cambria Math', math;
  --math-caligraphic-font-family: 'STIX Two Math', 'Cambria Math', math;
  --pl-ann-amber: rgba(210, 153, 34, 0.3);
  --pl-ann-moss: rgba(59, 130, 246, 0.26);
  --pl-ann-sky: rgba(56, 189, 248, 0.26);
  --pl-ann-rose: rgba(248, 81, 73, 0.25);
  --pl-ann-amber-line: #eab308;
  --pl-ann-moss-line: #60a5fa;
  --pl-ann-sky-line: #38bdf8;
  --pl-ann-rose-line: #f87171;
  --pl-fb-bg: #181e28;
  --pl-fb-border: #303947;
  --pl-fb-ink: #e6ebf2;
  --pl-fb-muted: #9aa5b5;
  --pl-fb-link: #60a5fa;
}

:host,
.pl-source-root,
.pl-source-root * {
  caret-color: transparent;
}
.pl-source-root :is(input, textarea, select, [contenteditable="true"], [contenteditable=""]) {
  caret-color: auto;
}
mark.pl-ann {
  background: transparent;
  color: inherit;
  border-radius: 3px;
  padding: 0.05em 0;
  box-decoration-break: clone;
  -webkit-box-decoration-break: clone;
}
mark.pl-ann[role="button"] {
  cursor: pointer;
}
mark.pl-ann[role="button"]:focus-visible {
  outline: 2px solid var(--pl-fb-link, currentColor);
  outline-offset: 2px;
}
mark.pl-ann.pl-ann-color-amber { --pl-ann-bg: var(--pl-ann-amber); --pl-ann-line: var(--pl-ann-amber-line); }
mark.pl-ann.pl-ann-color-moss { --pl-ann-bg: var(--pl-ann-moss); --pl-ann-line: var(--pl-ann-moss-line); }
mark.pl-ann.pl-ann-color-sky { --pl-ann-bg: var(--pl-ann-sky); --pl-ann-line: var(--pl-ann-sky-line); }
mark.pl-ann.pl-ann-color-rose { --pl-ann-bg: var(--pl-ann-rose); --pl-ann-line: var(--pl-ann-rose-line); }
mark.pl-ann.pl-ann-highlight {
  background: var(--pl-ann-bg);
}
mark.pl-ann.pl-ann-bold {
  font-weight: 700;
}
mark.pl-ann.pl-ann-underline {
  text-decoration: underline;
  text-decoration-thickness: 2px;
  text-underline-offset: 3px;
  text-decoration-color: var(--pl-ann-line, currentColor);
}
mark.pl-ann.pl-ann-note {
  background: var(--pl-ann-bg);
  border-bottom: 2px dotted var(--pl-ann-line, currentColor);
}
mark.pl-ann.pl-ann-active {
  background: var(--pl-ann-bg);
  box-shadow: 0 2px 0 0 var(--pl-ann-line, #d99c33);
}
math.pl-ann-math {
  border-radius: 4px;
  padding: 0.06em 0.14em;
  background: var(--pl-ann-amber);
}
math.pl-ann-math.pl-ann-color-moss { background: var(--pl-ann-moss); }
math.pl-ann-math.pl-ann-color-sky { background: var(--pl-ann-sky); }
math.pl-ann-math.pl-ann-color-rose { background: var(--pl-ann-rose); }
math.pl-ann-math.pl-ann-active { box-shadow: 0 2px 0 0 var(--pl-fb-link, currentColor); }
.pl-img-fallback {
  display: inline-flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  margin: 8px 0;
  padding: 12px 14px;
  max-width: 100%;
  border-radius: 10px;
  border: 1px dashed var(--pl-fb-border);
  background: var(--pl-fb-bg);
  color: var(--pl-fb-ink);
  font-family: system-ui, sans-serif;
  font-size: 13px;
  line-height: 1.45;
  text-align: left;
}
.pl-img-fallback-label {
  color: var(--pl-fb-muted);
  font-size: 12.5px;
}
.pl-img-fallback-link {
  color: var(--pl-fb-link) !important;
  font-weight: 600;
  font-size: 12.5px;
  text-decoration: underline;
  text-underline-offset: 3px;
}
/* The source page's frontmatter notes assume a full-width arXiv viewport.
   Keep their original nodes and locators, using the original marker as a disclosure. */
.ltx_authors:has(.pl-source-note) { position: relative; }
.ltx_note.ltx_note_frontmatter.pl-source-note {
  position: static !important;
  display: inline-block !important;
  inset: auto !important;
  width: auto !important;
  max-width: 100%;
  margin: 0;
  padding: 0;
  align-self: center;
}
.ltx_note.pl-source-note > .ltx_note_mark {
  display: inline-block !important;
  opacity: 1;
  color: var(--pl-fb-link);
  cursor: pointer;
  padding: 3px 8px;
  min-width: 24px;
  min-height: 24px;
  text-align: center;
  border-radius: 4px;
}
.pl-source-note > .ltx_note_mark:focus-visible {
  outline: 2px solid var(--pl-fb-link);
  outline-offset: 2px;
}
.ltx_note.ltx_note_frontmatter.pl-source-note > .ltx_note_outer:not([hidden]) {
  position: absolute !important;
  display: block !important;
  float: none !important;
  opacity: 1 !important;
  inset-inline: 0 !important;
  width: auto !important;
  height: auto !important;
  max-width: 100%;
  max-height: min(60vh, 26rem);
  overflow: auto;
  box-sizing: border-box;
  margin: 4px 0 0;
  padding: 14px;
  border: 1px solid var(--pl-fb-border);
  border-radius: 8px;
  background: var(--pl-fb-bg);
  color: var(--pl-fb-ink);
  box-shadow: 0 8px 24px rgb(0 0 0 / 12%);
  z-index: 10;
}
.ltx_note.ltx_note_frontmatter.pl-source-note .ltx_note_content {
  width: auto;
  margin: 0;
  padding: 0;
  line-height: 1.6;
}
.pl-source-note > .ltx_note_outer[hidden] { display: none !important; }

/* Responsive containment & typography scaling inside the split Reading Room */
:host {
  display: flex;
  flex-direction: column;
  position: relative;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  min-height: 100%;
  flex: 1;
  font-size: var(--paper-font-size, 17px);
  color: var(--text-color);
  background: var(--background-color);
}
.pl-source-root {
  position: relative;
  container-type: inline-size;
  flex: 1;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  min-height: 100%;
  box-sizing: border-box;
  padding: 20px clamp(24px, 4vw, 72px) 52px;
  overflow-x: clip;
  font-size: var(--paper-font-size, 17px);
  font-family: var(--text-font-family);
  color: var(--text-color);
  background: var(--background-color);
}
.pl-source-root > *:not([data-pl-ann-ui]) {
  max-width: var(--paper-content-max, 840px);
  margin-inline: auto;
}
.pl-source-root .ltx_document,
.pl-source-root .ltx_page_content,
.pl-source-root .ltx_section,
.pl-source-root .ltx_subsection,
.pl-source-root .ltx_subsubsection,
.pl-source-root .ltx_para {
  max-width: 100%;
  min-width: 0;
}
.pl-source-root .ltx_p,
.pl-source-root .ltx_para,
.pl-source-root .ltx_li,
.pl-source-root .ltx_caption,
.pl-source-root .ltx_bibitem {
  font-size: 1em;
  line-height: 1.72;
  hyphens: auto;
  overflow-wrap: break-word;
}
.pl-source-root .ltx_caption {
  text-align: left;
  margin-top: 0.5rem;
}
.pl-source-root .ltx_title_document {
  font-size: 1.65em !important;
  line-height: 1.25;
  font-family: var(--headings-font-family);
}
.pl-source-root .ltx_title_section,
.pl-source-root .ltx_title_abstract,
.pl-source-root .ltx_title_bibliography {
  font-size: 1.28em;
  line-height: 1.3;
  font-family: var(--headings-font-family);
  color: var(--text-color);
}
.pl-source-root .ltx_title_subsection {
  font-size: 1.12em;
  line-height: 1.35;
  font-family: var(--headings-font-family);
}
.pl-source-root math,
.pl-source-root .ltx_font_mathcaligraphic,
.pl-source-root .ltx_font_mathscr,
.pl-source-root .ltx_font_mathbb {
  font-family: var(--math-font-family) !important;
}
.pl-source-root .ltx_font_typewriter,
.pl-source-root code,
.pl-source-root pre {
  font-family: var(--code-font-family);
}
/* Prevent floated figures/tables from overlapping narrow prose columns */
.pl-source-root .ltx_align_floatright {
  margin: 0.5rem 0 1rem 1.5rem !important;
  max-width: min(52%, 380px);
}
.pl-source-root .ltx_align_floatleft {
  margin: 0.5rem 1.5rem 1rem 0 !important;
  max-width: min(52%, 380px);
}
@container (max-width: 820px) {
  .pl-source-root .ltx_align_floatright,
  .pl-source-root .ltx_align_floatleft {
    float: none !important;
    margin: 1.4rem auto !important;
    max-width: 100% !important;
    clear: both !important;
  }
}
.pl-source-root table.ltx_tabular {
  border-collapse: collapse;
  margin-inline: auto;
  font-size: 0.92em;
}
.pl-source-root table.ltx_tabular .ltx_td,
.pl-source-root table.ltx_tabular .ltx_th {
  padding: 0.35em 0.6em;
  border-color: var(--border-light-color);
}
.pl-source-root .ltx_border_t { border-top: 1px solid var(--border-color); }
.pl-source-root .ltx_border_tt { border-top: 2px solid var(--border-color); }
.pl-source-root .ltx_border_b { border-bottom: 1px solid var(--border-color); }
.pl-source-root .ltx_border_bb { border-bottom: 2px solid var(--border-color); }
.pl-source-root .ltx_border_l { border-left: 1px solid var(--border-color); }
.pl-source-root .ltx_border_r { border-right: 1px solid var(--border-color); }
:host([data-theme="dark"]) .pl-source-root .ltx_figure img.ltx_graphics:not(.pl-inline-icon) {
  background: #ffffff;
  border-radius: 6px;
  padding: 4px;
}

/* Spatial Annotations Overlay (Area selection & Freehand ink) */
.pl-spatial-overlay {
  position: absolute;
  inset: 0;
  pointer-events: none;
  z-index: 15;
}
.pl-area-ann {
  position: absolute;
  pointer-events: auto;
  border-radius: 4px;
  cursor: pointer;
  box-sizing: border-box;
  border: 0;
  border-bottom: 2px solid color-mix(in srgb, var(--pl-ann-line, var(--pl-ann-amber-line)) 65%, transparent);
  background: var(--pl-ann-bg, var(--pl-ann-amber));
  transition: background-color 120ms ease, filter 120ms ease;
}
.pl-area-ann.pl-ann-color-amber { --pl-ann-bg: rgba(234, 179, 8, 0.16); --pl-ann-line: var(--pl-ann-amber-line); }
.pl-area-ann.pl-ann-color-moss { --pl-ann-bg: rgba(37, 99, 235, 0.14); --pl-ann-line: var(--pl-ann-moss-line); }
.pl-area-ann.pl-ann-color-sky { --pl-ann-bg: rgba(14, 165, 233, 0.15); --pl-ann-line: var(--pl-ann-sky-line); }
.pl-area-ann.pl-ann-color-rose { --pl-ann-bg: rgba(244, 63, 94, 0.15); --pl-ann-line: var(--pl-ann-rose-line); }
.pl-area-ann.pl-ann-active,
.pl-area-ann:hover {
  filter: brightness(0.96);
}
.pl-area-ann.is-erasable,
.pl-ink-box.is-erasable {
  pointer-events: auto;
  cursor: crosshair;
}
.pl-ink-box.is-erasable:hover path {
  opacity: 0.45;
  stroke-dasharray: 4 3;
}
.pl-spatial-badge {
  position: absolute;
  top: -10px;
  right: -8px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--pl-ann-line, #1d5fa7);
  color: #ffffff;
  font-family: system-ui, sans-serif;
  font-size: 11px;
  font-weight: 700;
  display: grid;
  place-items: center;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.25);
}
.pl-ink-box {
  position: absolute;
  pointer-events: none;
  overflow: visible;
}
.pl-ink-box svg {
  width: 100%;
  height: 100%;
  overflow: visible;
  display: block;
}
.pl-ink-box.pl-ann-color-amber { --pl-ann-line: var(--pl-ann-amber-line); }
.pl-ink-box.pl-ann-color-moss { --pl-ann-line: var(--pl-ann-moss-line); }
.pl-ink-box.pl-ann-color-sky { --pl-ann-line: var(--pl-ann-sky-line); }
.pl-ink-box.pl-ann-color-rose { --pl-ann-line: var(--pl-ann-rose-line); }
.pl-ink-box.pl-ann-active {
  filter: drop-shadow(0 0 2px var(--pl-ann-line));
}
.pl-draw-surface {
  position: absolute;
  inset: 0;
  z-index: 20;
  cursor: crosshair;
  touch-action: none;
  user-select: none;
  -webkit-user-select: none;
  -webkit-touch-callout: none;
}
.pl-draw-surface.is-eraser {
  cursor: none;
}
.pl-eraser-cursor {
  position: absolute;
  top: 0;
  left: 0;
  width: 26px;
  height: 26px;
  margin: -13px 0 0 -13px;
  border-radius: 50%;
  border: 2px solid var(--pl-fb-ink, #1c1917);
  background: rgba(255, 255, 255, 0.78);
  box-shadow: 0 3px 10px rgba(0, 0, 0, 0.2), inset 0 0 0 1px rgba(0, 0, 0, 0.14);
  pointer-events: none;
  opacity: 0;
  transform: scale(0.92);
  transition: opacity 110ms ease, transform 90ms ease;
  z-index: 25;
}
:host([data-theme="dark"]) .pl-eraser-cursor {
  border-color: #f8fafc;
  background: rgba(23, 29, 39, 0.8);
  box-shadow: 0 3px 12px rgba(0, 0, 0, 0.52), inset 0 0 0 1px rgba(255, 255, 255, 0.16);
}
.pl-eraser-cursor.is-visible {
  opacity: 1;
  transform: scale(1);
}
.pl-eraser-cursor.is-active {
  transform: scale(0.86);
  border-color: #e11d48;
}
.pl-draw-preview-area {
  position: absolute;
  border: 2px dashed var(--pl-fb-link);
  background: rgba(29, 95, 167, 0.14);
  border-radius: 4px;
  pointer-events: none;
}
.pl-draw-preview-svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
  pointer-events: none;
}
/* Keep author affiliations inside reading column instead of 100dvw offsets */
.pl-source-root .ltx_authors,
.pl-source-root .ltx_authors .ltx_role_address,
.pl-source-root .ltx_authors .ltx_role_affiliation {
  position: static !important;
  inset-inline-start: auto !important;
  width: auto !important;
  max-width: 100% !important;
}
/* Keep inline footnotes contained inside the reading pane at every viewport width */
.pl-source-root .ltx_note:not(.ltx_note_frontmatter):not(.ltx_role_affiliationmark):not(.ltx_role_footnotemark) {
  position: relative;
}
.pl-source-root .ltx_note:not(.ltx_note_frontmatter):not(.ltx_role_affiliationmark):not(.ltx_role_footnotemark) > .ltx_note_outer {
  display: none !important;
  position: static !important;
  float: none !important;
  inset-inline: auto !important;
  margin: 8px 0 !important;
  width: 100% !important;
  max-width: 100% !important;
  box-sizing: border-box;
  opacity: 1 !important;
}
.pl-source-root .ltx_note:not(.ltx_note_frontmatter):not(.ltx_role_affiliationmark):not(.ltx_role_footnotemark).pl-note-open > .ltx_note_outer {
  display: block !important;
  padding: 10px 14px !important;
  border: 1px solid var(--pl-fb-border) !important;
  border-radius: 8px;
  background: var(--pl-fb-bg) !important;
  color: var(--pl-fb-ink) !important;
}
.pl-source-root .ltx_note:not(.ltx_note_frontmatter):not(.ltx_role_affiliationmark):not(.ltx_role_footnotemark).pl-note-open > .ltx_note_outer .ltx_note_content {
  border: 0 !important;
  margin: 0 !important;
  padding: 0 !important;
  width: auto !important;
}
.pl-source-root .ltx_note[tabindex] {
  cursor: pointer;
}
/* Prevent wide equations, tables, figures, SVGs, and code blocks from overflowing the pane
   while preserving 100%-width equation row alignment (equation numbers flush right). */
.pl-source-root table.ltx_eqn_table,
.pl-source-root table.ltx_equation,
.pl-source-root table.ltx_equationgroup {
  display: block;
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  -webkit-overflow-scrolling: touch;
}
.pl-source-root table.ltx_eqn_table > tbody,
.pl-source-root table.ltx_equation > tbody,
.pl-source-root table.ltx_equationgroup > tbody {
  display: table;
  width: 100%;
}
.pl-source-root math[display="block"] {
  display: block;
  max-width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  padding-block: 4px;
}
.pl-source-root .ltx_table,
.pl-source-root .ltx_listing,
.pl-source-root .ltx_framed_verbatim,
.pl-source-root pre {
  max-width: 100% !important;
  overflow-x: auto !important;
  overflow-y: hidden;
  box-sizing: border-box;
}
.pl-source-root .ltx_para > table.ltx_tabular,
.pl-source-root .ltx_section > table.ltx_tabular,
.pl-source-root .ltx_subsection > table.ltx_tabular,
.pl-source-root .ltx_document > table.ltx_tabular {
  display: block;
  max-width: 100%;
  overflow-x: auto;
}
.pl-source-root .ltx_flex_figure .ltx_flex_cell,
.pl-source-root .ltx_flex_figure .ltx_flex_cell img.ltx_graphics {
  min-width: 0 !important;
  max-width: 100%;
}
.pl-source-root img:not(.ltx_scalerel img):not(.pl-inline-icon),
.pl-source-root svg:not(.ltx_scalerel svg) {
  max-width: 100%;
  height: auto;
}
.pl-source-root img.pl-inline-icon {
  display: inline-block !important;
  max-width: 64px !important;
  min-width: 0 !important;
  min-height: 0 !important;
  background: transparent !important;
  margin: 0 2px;
  vertical-align: -0.125em;
}
:host([data-theme="dark"]) .pl-source-root img.pl-inline-icon {
  background: rgba(255, 255, 255, 0.9) !important;
  border-radius: 3px;
  padding: 1px;
  filter: none !important;
}
.pl-source-root .ltx_scalerel img,
.pl-source-root .ltx_scalerel svg {
  width: auto;
  height: 100%;
  max-width: none;
}
.pl-source-root svg {
  z-index: auto;
}
.pl-source-root svg.ltx_picture {
  background-color: var(--image-background-color, #ffffff);
  color: #111827;
  border-radius: 4px;
}
.pl-source-root svg.ltx_picture foreignobject,
.pl-source-root svg.ltx_picture foreignobject .ltx_p,
.pl-source-root svg.ltx_picture foreignobject .ltx_para {
  line-height: 1.18;
  margin-block: 0;
}
.pl-source-root img:not(.pl-inline-icon):not(.ltx_scalerel img),
.pl-source-root svg.ltx_picture {
  cursor: grab;
  user-select: none;
  -webkit-user-drag: none;
  border-radius: 6px;
  transition: outline-color 140ms ease, box-shadow 140ms ease, opacity 140ms ease;
}
.pl-source-root img:not(.pl-inline-icon):not(.ltx_scalerel img):hover,
.pl-source-root svg.ltx_picture:hover {
  outline: 2px solid color-mix(in srgb, var(--pl-fb-link, #1d5fa7) 48%, transparent);
  outline-offset: 3px;
}
.pl-source-root [data-pl-figure-selected="true"] {
  outline: 2.5px solid var(--pl-fb-link, #1d5fa7) !important;
  outline-offset: 4px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.14);
}
.pl-source-root [data-pl-figure-dragging="true"] {
  opacity: 0.45;
  outline: 2px dashed var(--pl-fb-link, #1d5fa7) !important;
  outline-offset: 4px;
  cursor: grabbing !important;
}

@media print {
  .ltx_note.ltx_note_frontmatter.pl-source-note > .ltx_note_outer[hidden] {
    display: block !important;
    position: static !important;
  }
}
`;

function safePreviewHref(rawSrc: string | null, paperHtmlUrl?: string): string | null {
  const candidates = [rawSrc, paperHtmlUrl];
  for (const candidate of candidates) {
    if (!candidate) continue;
    try {
      const parsed = new URL(candidate, paperHtmlUrl || 'https://arxiv.org/');
      if (
        parsed.protocol === 'https:' &&
        (parsed.hostname === 'arxiv.org' || parsed.hostname === 'static.arxiv.org')
      ) {
        return parsed.href;
      }
    } catch {
      // Try next candidate.
    }
  }
  return null;
}

function createBrokenImageFallback(img: HTMLImageElement, paperHtmlUrl?: string): HTMLElement {
  const alt = (img.getAttribute('alt') || '').trim();
  const hasMeaningfulAlt = Boolean(
    alt &&
      !/^(?:\[?uncaptioned image\]?|paper figure|refer to caption|vector figure;\s*refer to caption)$/i.test(
        alt,
      ),
  );
  const description = hasMeaningfulAlt
    ? `Figure preview unavailable: ${alt}`
    : 'Figure preview unavailable in this view.';

  const wrapper = document.createElement('span');
  wrapper.className = 'pl-img-fallback';
  wrapper.setAttribute('data-pl-ann-ui', 'true');
  wrapper.setAttribute('role', 'group');
  wrapper.setAttribute('aria-label', description);

  const label = document.createElement('span');
  label.className = 'pl-img-fallback-label';
  label.textContent = description;
  wrapper.appendChild(label);

  const href = safePreviewHref(img.getAttribute('src'), paperHtmlUrl);
  if (href) {
    const link = document.createElement('a');
    link.className = 'pl-img-fallback-link';
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Open original figure on arXiv';
    link.setAttribute(
      'aria-label',
      hasMeaningfulAlt ? `Open original figure on arXiv: ${alt}` : 'Open original figure on arXiv',
    );
    wrapper.appendChild(link);
  }

  return wrapper;
}

export interface FigureSelectionDraft {
  rect: SelectionRect;
  imageUrl: string;
  svgMarkup?: string;
  caption: string;
  quote: string;
  geometry_json: string;
}

export interface PaperSourceProps {
  html: string;
  paperKey?: string;
  paperHtmlUrl?: string;
  annotations?: AnnotationRecord[];
  activeAnnotationId?: string | null;
  annotationTool?: AnnotationTool;
  activeColor?: AnnotationColor;
  selectedFigureActive?: boolean;
  onNavigate: (id: string) => void;
  onSourceReady?: (info: { sourceHash: string; fullText: string }) => void;
  onResolvedAnnotations?: (resolved: ResolvedAnnotation[]) => void;
  onSelectionChange?: (draft: SelectionDraft | null) => void;
  onFigureSelect?: (figure: FigureSelectionDraft | null) => void;
  onFigureDragStart?: (payload: { figure: FigureSelectionDraft; clientX: number; clientY: number }) => void;
  onFigureDragMove?: (payload: { clientX: number; clientY: number }) => void;
  onFigureDragEnd?: (payload: { cancelled: boolean; clientX: number; clientY: number }) => void;
  onPaperBackgroundClick?: () => void;
  onAnnotationActivate?: (annotationId: string) => void;
  onEraseAnnotation?: (annotationId: string) => void;
  onCreateSpatialAnnotation?: (payload: {
    kind: 'area' | 'ink';
    color: AnnotationColor;
    geometry_json: string;
    quote: string;
  }) => void;
  onCreateMarginNote?: (payload: { geometry_json: string; quote: string }) => void;
}

const INK_PREVIEW_COLORS: Record<AnnotationColor, string> = {
  amber: '#ca8a04',
  moss: '#1d5fa7',
  sky: '#0284c7',
  rose: '#e11d48',
};

function buildRawSvgPath(points: ReadonlyArray<readonly [number, number]>): string {
  if (points.length === 0) return '';
  return points
    .map(([x, y], idx) => `${idx === 0 ? 'M' : 'L'} ${x.toFixed(2)} ${y.toFixed(2)}`)
    .join(' ');
}

function distPointToSegment(
  px: number,
  py: number,
  x1: number,
  y1: number,
  x2: number,
  y2: number,
): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const lenSq = dx * dx + dy * dy;
  if (lenSq <= 0.0001) return Math.hypot(px - x1, py - y1);
  const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / lenSq));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

function renderSpatialOverlay(
  source: HTMLDivElement,
  overlay: HTMLDivElement,
  annotations: AnnotationRecord[],
  activeAnnotationId: string | null,
  tool: AnnotationTool,
  onActivate: (id: string) => void,
  onErase?: (id: string) => void,
) {
  overlay.replaceChildren();
  const spatial = annotations.filter(isSpatialAnnotation);
  if (!spatial.length) return;
  const sourceRect = source.getBoundingClientRect();
  if (sourceRect.width <= 0 || sourceRect.height <= 0) return;
  const erasable = tool === 'eraser';

  for (const ann of spatial) {
    const geom = parseSpatialGeometry(ann.geometry_json);
    if (!geom) continue;
    const anchor = resolveSpatialAnchorElement(source, geom);
    if (!anchor) continue;
    const anchorRect = anchor.getBoundingClientRect();
    if (anchorRect.width <= 0 || anchorRect.height <= 0) continue;

    if (ann.kind === 'area' && 'w' in geom) {
      const box = document.createElement('div');
      box.className = `pl-area-ann pl-ann-color-${ann.color}${activeAnnotationId === ann.annotation_id ? ' pl-ann-active' : ''}${erasable ? ' is-erasable' : ''}`;
      box.dataset.spatialAnnId = ann.annotation_id;
      box.setAttribute('role', 'button');
      box.tabIndex = 0;
      box.setAttribute('aria-label', erasable ? 'Erase area highlight' : (ann.body ? `Area note: ${ann.body.slice(0, 60)}` : 'Area highlight'));
      const left = anchorRect.left - sourceRect.left + geom.x * anchorRect.width;
      const top = anchorRect.top - sourceRect.top + geom.y * anchorRect.height;
      const width = Math.max(8, geom.w * anchorRect.width);
      const height = Math.max(8, geom.h * anchorRect.height);
      box.style.left = `${left}px`;
      box.style.top = `${top}px`;
      box.style.width = `${width}px`;
      box.style.height = `${height}px`;
      if (ann.body) {
        const badge = document.createElement('span');
        badge.className = 'pl-spatial-badge';
        badge.textContent = '✎';
        badge.setAttribute('aria-hidden', 'true');
        box.appendChild(badge);
      }
      box.addEventListener('click', (e) => {
        e.stopPropagation();
        if (erasable) {
          onErase?.(ann.annotation_id);
        } else {
          onActivate(ann.annotation_id);
        }
      });
      box.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          if (erasable) onErase?.(ann.annotation_id);
          else onActivate(ann.annotation_id);
        }
      });
      overlay.appendChild(box);
    } else if (ann.kind === 'ink' && 'strokes' in geom) {
      const box = document.createElement('div');
      box.className = `pl-ink-box pl-ann-color-${ann.color}${activeAnnotationId === ann.annotation_id ? ' pl-ann-active' : ''}${erasable ? ' is-erasable' : ''}`;
      box.dataset.spatialAnnId = ann.annotation_id;
      const left = anchorRect.left - sourceRect.left;
      const top = anchorRect.top - sourceRect.top;
      box.style.left = `${left}px`;
      box.style.top = `${top}px`;
      box.style.width = `${anchorRect.width}px`;
      box.style.height = `${anchorRect.height}px`;
      box.style.pointerEvents = 'none';

      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', `0 0 ${anchorRect.width} ${anchorRect.height}`);
      svg.setAttribute('preserveAspectRatio', 'none');
      svg.style.pointerEvents = 'none';
      for (const stroke of geom.strokes) {
        if (stroke.length < 2) continue;
        const scaled: [number, number][] = stroke.map(([px, py]) => [px * anchorRect.width, py * anchorRect.height]);
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', buildRawSvgPath(scaled));
        path.setAttribute('fill', 'none');
        path.setAttribute('stroke', 'var(--pl-ann-line, #ca8a04)');
        path.setAttribute('stroke-width', String(geom.strokeWidth ?? 2.4));
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        path.style.pointerEvents = 'visibleStroke';
        path.style.cursor = erasable ? 'crosshair' : 'pointer';
        path.addEventListener('click', (e) => {
          e.stopPropagation();
          if (erasable) {
            onErase?.(ann.annotation_id);
          } else {
            onActivate(ann.annotation_id);
          }
        });
        svg.appendChild(path);
      }
      box.appendChild(svg);
      overlay.appendChild(box);
    }
  }
}

function extractFigureDraft(
  source: HTMLDivElement,
  figureTarget: HTMLImageElement | SVGSVGElement,
): FigureSelectionDraft | null {
  const figRect = figureTarget.getBoundingClientRect();
  if (figRect.width < 32 || figRect.height < 24) return null;

  const figureContainer = figureTarget.closest('figure, .ltx_figure');
  const captionNode = figureContainer?.querySelector('figcaption, .ltx_caption');
  const rawCaption = (captionNode?.textContent || '').replace(/\s+/g, ' ').trim();
  const rawAlt = (figureTarget.getAttribute('alt') || '').replace(/\s+/g, ' ').trim();
  const meaningfulAlt =
    rawAlt && !/^(?:\[?uncaptioned image\]?|paper figure|refer to caption|vector figure;\s*refer to caption)$/i.test(rawAlt)
      ? rawAlt
      : '';
  const caption = (rawCaption || meaningfulAlt || 'Paper figure').slice(0, 260);
  const anchor = captureSpatialAnchor(source, figRect.left + figRect.width / 2, figRect.top + figRect.height / 2);
  const anchorRect = anchor.element.getBoundingClientRect();
  const geom: AreaGeometry = {
    anchorId: anchor.anchorId,
    anchorPath: anchor.anchorPath,
    x: anchorRect.width > 0 ? Math.max(-0.5, Math.min(2.0, (figRect.left - anchorRect.left) / anchorRect.width)) : 0,
    y: anchorRect.height > 0 ? Math.max(-0.5, Math.min(1.5, (figRect.top - anchorRect.top) / anchorRect.height)) : 0,
    w: anchorRect.width > 0 ? Math.max(0.05, Math.min(2.0, figRect.width / anchorRect.width)) : 1,
    h: anchorRect.height > 0 ? Math.max(0.05, Math.min(1.5, figRect.height / anchorRect.height)) : 1,
  };
  let imageUrl = '';
  let svgMarkup: string | undefined;
  if (figureTarget instanceof HTMLImageElement) {
    imageUrl = figureTarget.currentSrc || figureTarget.getAttribute('src') || '';
  } else {
    const clone = figureTarget.cloneNode(true) as SVGSVGElement;
    if (!clone.getAttribute('xmlns')) clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    if (!clone.getAttribute('width')) clone.setAttribute('width', String(Math.round(figRect.width)));
    if (!clone.getAttribute('height')) clone.setAttribute('height', String(Math.round(figRect.height)));
    const liveForeignObjects = Array.from(figureTarget.querySelectorAll('foreignObject, foreignobject'));
    if (liveForeignObjects.length > 0 && figRect.width > 0 && figRect.height > 0) {
      const vbAttr = (figureTarget.getAttribute('viewBox') || figureTarget.getAttribute('viewbox') || '').trim();
      const vbParts = vbAttr.split(/[\s,]+/).map(Number).filter((n) => Number.isFinite(n));
      const [vbX, vbY, vbW, vbH] =
        vbParts.length === 4 && vbParts[2] > 0 && vbParts[3] > 0
          ? vbParts
          : [0, 0, figRect.width, figRect.height];
      if (!clone.getAttribute('viewBox') && !clone.getAttribute('viewbox')) {
        clone.setAttribute('viewBox', `${vbX} ${vbY} ${vbW} ${vbH}`);
      }
      const scaleX = vbW / figRect.width;
      const scaleY = vbH / figRect.height;
      const svgNs = 'http://www.w3.org/2000/svg';
      const overlay = document.createElementNS(svgNs, 'g');
      overlay.setAttribute('class', 'pl-svg-flattened');

      for (const fo of liveForeignObjects) {
        for (const imgEl of Array.from(fo.querySelectorAll('img'))) {
          const r = imgEl.getBoundingClientRect();
          const src = imgEl.currentSrc || imgEl.getAttribute('src') || '';
          if (!src || r.width < 1 || r.height < 1) continue;
          const svgImg = document.createElementNS(svgNs, 'image');
          svgImg.setAttribute('href', src);
          svgImg.setAttribute('x', ((r.left - figRect.left) * scaleX + vbX).toFixed(2));
          svgImg.setAttribute('y', ((r.top - figRect.top) * scaleY + vbY).toFixed(2));
          svgImg.setAttribute('width', (r.width * scaleX).toFixed(2));
          svgImg.setAttribute('height', (r.height * scaleY).toFixed(2));
          svgImg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
          overlay.appendChild(svgImg);
        }

        const walker = document.createTreeWalker(fo, NodeFilter.SHOW_TEXT);
        let textNode = walker.nextNode();
        while (textNode) {
          const content = (textNode.textContent || '').replace(/\s+/g, ' ').trim();
          if (content) {
            const range = document.createRange();
            range.selectNodeContents(textNode);
            const r = range.getBoundingClientRect();
            if (r.width > 0.5 && r.height > 0.5) {
              const parentEl = textNode.parentElement;
              const style = parentEl ? window.getComputedStyle(parentEl) : null;
              const fontPx = Math.max(7, Math.min(28, (parseFloat(style?.fontSize || '11') || 11) * scaleY));
              const svgText = document.createElementNS(svgNs, 'text');
              svgText.setAttribute('x', ((r.left - figRect.left) * scaleX + vbX).toFixed(2));
              svgText.setAttribute('y', ((r.top - figRect.top + r.height * 0.8) * scaleY + vbY).toFixed(2));
              svgText.setAttribute('font-size', fontPx.toFixed(1));
              svgText.setAttribute('font-family', 'system-ui, -apple-system, sans-serif');
              svgText.setAttribute('fill', style?.color || '#111827');
              if (style?.fontWeight && Number(style.fontWeight) >= 600) {
                svgText.setAttribute('font-weight', style.fontWeight);
              }
              svgText.textContent = content;
              overlay.appendChild(svgText);
            }
          }
          textNode = walker.nextNode();
        }
      }

      for (const foClone of Array.from(clone.querySelectorAll('foreignObject, foreignobject'))) {
        foClone.remove();
      }
      clone.appendChild(overlay);
    }
    svgMarkup = new XMLSerializer().serializeToString(clone);
  }
  return {
    rect: {
      top: figRect.top,
      left: figRect.left,
      bottom: figRect.bottom,
      right: figRect.right,
      width: figRect.width,
      height: figRect.height,
    },
    imageUrl,
    svgMarkup,
    caption,
    quote: caption,
    geometry_json: JSON.stringify(geom),
  };
}

/** Keep arXiv typography isolated from the workspace's component styles. */
export const PaperSource = forwardRef<HTMLDivElement, PaperSourceProps>(function PaperSource(
  {
    html,
    paperKey = '',
    paperHtmlUrl,
    annotations,
    activeAnnotationId = null,
    annotationTool = 'select',
    activeColor = 'amber',
    selectedFigureActive = false,
    onNavigate,
    onSourceReady,
    onResolvedAnnotations,
    onSelectionChange,
    onFigureSelect,
    onFigureDragStart,
    onFigureDragMove,
    onFigureDragEnd,
    onPaperBackgroundClick,
    onAnnotationActivate,
    onEraseAnnotation,
    onCreateSpatialAnnotation,
    onCreateMarginNote,
  },
  ref,
) {
  const navigateRef = useRef(onNavigate);
  navigateRef.current = onNavigate;
  const sourceReadyRef = useRef(onSourceReady);
  sourceReadyRef.current = onSourceReady;
  const resolvedRef = useRef(onResolvedAnnotations);
  resolvedRef.current = onResolvedAnnotations;
  const selectionChangeRef = useRef(onSelectionChange);
  selectionChangeRef.current = onSelectionChange;
  const figureSelectRef = useRef(onFigureSelect);
  figureSelectRef.current = onFigureSelect;
  const figureDragStartRef = useRef(onFigureDragStart);
  figureDragStartRef.current = onFigureDragStart;
  const figureDragMoveRef = useRef(onFigureDragMove);
  figureDragMoveRef.current = onFigureDragMove;
  const figureDragEndRef = useRef(onFigureDragEnd);
  figureDragEndRef.current = onFigureDragEnd;
  const backgroundClickRef = useRef(onPaperBackgroundClick);
  backgroundClickRef.current = onPaperBackgroundClick;
  const activateRef = useRef(onAnnotationActivate);
  activateRef.current = onAnnotationActivate;
  const eraseRef = useRef(onEraseAnnotation);
  eraseRef.current = onEraseAnnotation;
  const createSpatialRef = useRef(onCreateSpatialAnnotation);
  createSpatialRef.current = onCreateSpatialAnnotation;
  const createMarginNoteRef = useRef(onCreateMarginNote);
  createMarginNoteRef.current = onCreateMarginNote;
  const paperHtmlUrlRef = useRef(paperHtmlUrl);
  paperHtmlUrlRef.current = paperHtmlUrl;
  const toolRef = useRef<AnnotationTool>(annotationTool);
  toolRef.current = annotationTool;
  const colorRef = useRef<AnnotationColor>(activeColor);
  colorRef.current = activeColor;
  const annotationsRef = useRef<AnnotationRecord[]>(annotations ?? []);
  annotationsRef.current = annotations ?? [];
  const activeIdRef = useRef<string | null>(activeAnnotationId);
  activeIdRef.current = activeAnnotationId;

  const host = useRef<HTMLDivElement | null>(null);
  const sourceContainerRef = useRef<HTMLDivElement | null>(null);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const drawSurfaceRef = useRef<HTMLDivElement | null>(null);
  const pointerDownRef = useRef(false);
  const lastPointerTypeRef = useRef<'mouse' | 'pen' | 'touch'>('mouse');
  const toolbarGuardUntilRef = useRef<number>(0);

  useEffect(() => {
    if (!selectedFigureActive && sourceContainerRef.current) {
      sourceContainerRef.current.querySelectorAll('[data-pl-figure-selected]').forEach((el) => {
        el.removeAttribute('data-pl-figure-selected');
      });
    }
  }, [selectedFigureActive]);

  useLayoutEffect(() => {
    const node = host.current;
    if (!node) return;
    const root = node.shadowRoot || node.attachShadow({ mode: 'open' });

    // Font faces inside a shadow stylesheet are not registered by all browsers.
    if (!mathFont) {
      mathFont = new FontFace('STIX Two Math', `url("${assetUrl('arxiv/STIXTwoMath-Regular.woff2')}")`);
      document.fonts.add(mathFont);
      void mathFont.load().catch(() => {
        /* Native MathML fonts remain available. */
      });
    }

    const stylesheet = document.createElement('link');
    stylesheet.rel = 'stylesheet';
    stylesheet.href = assetUrl('arxiv/paper.css');

    const localStyle = document.createElement('style');
    localStyle.textContent = SHADOW_ANNOTATION_CSS;

    const source = document.createElement('div');
    source.className = 'pl-source-root';
    source.innerHTML = html; // Strictly sanitised by catalog_reader.py, never model output.
    sourceContainerRef.current = source;

    const overlay = document.createElement('div');
    overlay.className = 'pl-spatial-overlay';
    overlay.setAttribute('data-pl-ann-ui', 'true');
    overlayRef.current = overlay;

    const drawSurface = document.createElement('div');
    drawSurface.className = `pl-draw-surface${toolRef.current === 'eraser' ? ' is-eraser' : ''}`;
    drawSurface.setAttribute('data-pl-ann-ui', 'true');
    drawSurface.hidden = toolRef.current !== 'area' && toolRef.current !== 'ink' && toolRef.current !== 'eraser';
    drawSurfaceRef.current = drawSurface;

    const eraserCursor = document.createElement('div');
    eraserCursor.className = 'pl-eraser-cursor';
    eraserCursor.setAttribute('aria-hidden', 'true');
    drawSurface.appendChild(eraserCursor);

    // Do not move or rewrite the note content: annotation offsets and evidence
    // locators must refer to exactly the same source text before and after opening.
    const frontmatterNotes = [...source.querySelectorAll<HTMLElement>('.ltx_note_frontmatter')]
      .flatMap((note, index) => {
        const marker = note.querySelector<HTMLElement>(':scope > .ltx_note_mark');
        const body = note.querySelector<HTMLElement>(':scope > .ltx_note_outer');
        if (!marker || !body) return [];
        note.classList.add('pl-source-note');
        body.id ||= `pl-source-note-panel-${index}`;
        body.hidden = true;
        body.setAttribute('role', 'note');
        marker.tabIndex = 0;
        marker.setAttribute('role', 'button');
        marker.setAttribute('aria-label', 'Show author note');
        marker.setAttribute('aria-expanded', 'false');
        marker.setAttribute('aria-controls', body.id);
        return [{ note, marker, body }];
      });
    const setFrontmatterNoteOpen = (entry: typeof frontmatterNotes[number], open: boolean) => {
      entry.body.hidden = !open;
      entry.marker.setAttribute('aria-expanded', String(open));
      entry.marker.setAttribute('aria-label', open ? 'Hide author note' : 'Show author note');
    };

    const handleImageError = (event: Event) => {
      const target = event.target;
      if (!(target instanceof HTMLImageElement) || !source.contains(target)) return;
      if (target.classList.contains('pl-inline-icon')) {
        target.remove();
        return;
      }
      target.replaceWith(createBrokenImageFallback(target, paperHtmlUrlRef.current));
    };

    const refreshOverlay = () => {
      renderSpatialOverlay(
        source,
        overlay,
        annotationsRef.current,
        activeIdRef.current,
        toolRef.current,
        (id) => activateRef.current?.(id),
        (id) => eraseRef.current?.(id),
      );
    };

    const handleImageLoad = (event: Event) => {
      if (event.target instanceof HTMLImageElement && source.contains(event.target)) {
        refreshOverlay();
      }
    };

    root.addEventListener('error', handleImageError, true);
    root.addEventListener('load', handleImageLoad, true);
    source.appendChild(overlay);
    source.appendChild(drawSurface);
    root.replaceChildren(stylesheet, localStyle, source);

    const resizeObserver = new ResizeObserver(() => {
      refreshOverlay();
    });
    resizeObserver.observe(source);

    const updateTheme = () => {
      node.dataset.theme = document.documentElement.dataset.theme || 'light';
    };
    updateTheme();
    const observer = new MutationObserver(updateTheme);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

    const { fullText } = collectTextSegments(source);
    sourceReadyRef.current?.({
      sourceHash: computeSourceHash(paperKey, fullText),
      fullText,
    });

    let selectionRaf = 0;
    let touchDelayTimer = 0;
    const notifySelection = () => {
      if (selectionRaf) window.cancelAnimationFrame(selectionRaf);
      selectionRaf = window.requestAnimationFrame(() => {
        selectionRaf = 0;
        if (pointerDownRef.current) return;
        if (toolRef.current === 'area' || toolRef.current === 'ink') return;
        const draft = extractSelectionDraft(root, source);
        if (draft) {
          selectionChangeRef.current?.({ ...draft, inputMode: lastPointerTypeRef.current });
        } else if (
          Date.now() >= toolbarGuardUntilRef.current &&
          !document.activeElement?.closest('.pl-selection-toolbar')
        ) {
          selectionChangeRef.current?.(null);
        }
      });
    };

    const onDocumentPointerGuard = (event: Event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('.pl-selection-toolbar, .pl-inline-add-note-chip, .pl-figure-note-toolbar')) {
        toolbarGuardUntilRef.current = Date.now() + 650;
      }
    };

    let suppressNextClick = false;
    let activeFigureDrag: {
      target: HTMLImageElement | SVGSVGElement;
      pointerId: number;
      startX: number;
      startY: number;
      started: boolean;
    } | null = null;

    const detachFigureDragListeners = () => {
      window.removeEventListener('pointermove', onFigurePointerMove);
      window.removeEventListener('pointerup', onFigurePointerUp);
      window.removeEventListener('pointercancel', onFigurePointerCancel);
      window.removeEventListener('keydown', onFigureDragKeyDown);
      window.removeEventListener('blur', onFigureWindowBlur);
    };

    const finishFigureDrag = (cancelled: boolean, clientX: number, clientY: number) => {
      const current = activeFigureDrag;
      if (!current) return;
      activeFigureDrag = null;
      detachFigureDragListeners();
      pointerDownRef.current = false;
      current.target.removeAttribute('data-pl-figure-dragging');
      if (current.started) {
        suppressNextClick = true;
        window.setTimeout(() => {
          suppressNextClick = false;
        }, 0);
        figureDragEndRef.current?.({ cancelled, clientX, clientY });
      }
    };

    const onFigurePointerMove = (event: PointerEvent) => {
      const current = activeFigureDrag;
      if (!current || event.pointerId !== current.pointerId) return;
      if (!current.started) {
        if (Math.hypot(event.clientX - current.startX, event.clientY - current.startY) < 6) {
          return;
        }
        const draft = extractFigureDraft(source, current.target);
        if (!draft) {
          finishFigureDrag(true, event.clientX, event.clientY);
          return;
        }
        current.started = true;
        clearSelectedFigureMarker();
        figureSelectRef.current?.(null);
        clearShadowSelection(root);
        current.target.setAttribute('data-pl-figure-dragging', 'true');
        figureDragStartRef.current?.({
          figure: draft,
          clientX: event.clientX,
          clientY: event.clientY,
        });
        return;
      }
      figureDragMoveRef.current?.({ clientX: event.clientX, clientY: event.clientY });
    };

    const onFigurePointerUp = (event: PointerEvent) => {
      if (!activeFigureDrag || event.pointerId !== activeFigureDrag.pointerId) return;
      finishFigureDrag(false, event.clientX, event.clientY);
    };

    const onFigurePointerCancel = (event: PointerEvent) => {
      if (!activeFigureDrag || event.pointerId !== activeFigureDrag.pointerId) return;
      finishFigureDrag(true, event.clientX, event.clientY);
    };

    const onFigureDragKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && activeFigureDrag) {
        finishFigureDrag(true, activeFigureDrag.startX, activeFigureDrag.startY);
      }
    };

    const onFigureWindowBlur = () => {
      if (activeFigureDrag) {
        finishFigureDrag(true, activeFigureDrag.startX, activeFigureDrag.startY);
      }
    };

    const onNativeDragStart = (event: Event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('img:not(.pl-inline-icon):not(.ltx_scalerel img)')) {
        event.preventDefault();
      }
    };

    const onPointerDown = (event: Event) => {
      if (event instanceof PointerEvent) {
        lastPointerTypeRef.current =
          event.pointerType === 'touch' ? 'touch' : event.pointerType === 'pen' ? 'pen' : 'mouse';
        if (event.pointerType !== 'touch') {
          pointerDownRef.current = true;
        }
        if (event.button !== 0 || event.pointerType === 'touch') return;
      } else {
        pointerDownRef.current = true;
        return;
      }
      if (toolRef.current === 'area' || toolRef.current === 'ink' || toolRef.current === 'eraser') return;
      const target = event.target instanceof Element ? event.target : null;
      const figureTarget = target?.closest('img:not(.pl-inline-icon):not(.ltx_scalerel img), svg.ltx_picture') as
        | HTMLImageElement
        | SVGSVGElement
        | null;
      if (!figureTarget || !source.contains(figureTarget) || target?.closest('a[href]')) return;
      const figRect = figureTarget.getBoundingClientRect();
      if (figRect.width < 32 || figRect.height < 24) return;
      event.preventDefault();
      if (activeFigureDrag) {
        finishFigureDrag(true, event.clientX, event.clientY);
      }
      activeFigureDrag = {
        target: figureTarget,
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        started: false,
      };
      window.addEventListener('pointermove', onFigurePointerMove);
      window.addEventListener('pointerup', onFigurePointerUp);
      window.addEventListener('pointercancel', onFigurePointerCancel);
      window.addEventListener('keydown', onFigureDragKeyDown);
      window.addEventListener('blur', onFigureWindowBlur);
    };
    const onPointerUp = () => {
      pointerDownRef.current = false;
      notifySelection();
    };
    const onTouchEnd = () => {
      lastPointerTypeRef.current = 'touch';
      pointerDownRef.current = false;
      notifySelection();
      if (touchDelayTimer) window.clearTimeout(touchDelayTimer);
      touchDelayTimer = window.setTimeout(() => {
        touchDelayTimer = 0;
        notifySelection();
      }, 80);
    };
    const onSelectionChangeEvent = () => {
      if (!pointerDownRef.current) {
        notifySelection();
      }
    };

    // Interactive drawing for Zotero Area Selection, Freehand Ink, and Drag-Eraser
    let drawState: {
      mode: 'area' | 'ink' | 'eraser';
      startX: number;
      startY: number;
      points: [number, number][];
      previewEl?: HTMLElement | SVGSVGElement;
      previewPath?: SVGPathElement;
      erasedIds?: Set<string>;
    } | null = null;

    const ERASER_RADIUS_PX = 15;

    const eraseAtClientPoint = (clientX: number, clientY: number, erasedIds: Set<string>) => {
      // 1. Check ink strokes & area boxes via geometric proximity to eraser circle
      for (const ann of annotationsRef.current) {
        if (erasedIds.has(ann.annotation_id) || !isSpatialAnnotation(ann)) continue;
        const geom = parseSpatialGeometry(ann.geometry_json);
        if (!geom) continue;
        const anchor = resolveSpatialAnchorElement(source, geom);
        if (!anchor) continue;
        const rect = anchor.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) continue;

        let hit = false;
        if (ann.kind === 'area' && 'w' in geom) {
          const left = rect.left + geom.x * rect.width;
          const top = rect.top + geom.y * rect.height;
          const right = left + geom.w * rect.width;
          const bottom = top + geom.h * rect.height;
          hit =
            clientX >= left - ERASER_RADIUS_PX &&
            clientX <= right + ERASER_RADIUS_PX &&
            clientY >= top - ERASER_RADIUS_PX &&
            clientY <= bottom + ERASER_RADIUS_PX;
        } else if (ann.kind === 'ink' && 'strokes' in geom) {
          for (const stroke of geom.strokes) {
            for (let i = 0; i < stroke.length; i += 1) {
              const x1 = rect.left + stroke[i][0] * rect.width;
              const y1 = rect.top + stroke[i][1] * rect.height;
              if (i === stroke.length - 1) {
                if (Math.hypot(clientX - x1, clientY - y1) <= ERASER_RADIUS_PX) {
                  hit = true;
                  break;
                }
              } else {
                const x2 = rect.left + stroke[i + 1][0] * rect.width;
                const y2 = rect.top + stroke[i + 1][1] * rect.height;
                if (distPointToSegment(clientX, clientY, x1, y1, x2, y2) <= ERASER_RADIUS_PX) {
                  hit = true;
                  break;
                }
              }
            }
            if (hit) break;
          }
        }

        if (hit) {
          erasedIds.add(ann.annotation_id);
          const domBox = overlay.querySelector<HTMLElement>(`[data-spatial-ann-id="${ann.annotation_id}"]`);
          if (domBox) domBox.style.opacity = '0.18';
          eraseRef.current?.(ann.annotation_id);
        }
      }

      // 2. Also check inline text marks beneath the eraser point
      drawSurface.style.pointerEvents = 'none';
      const el = root.elementFromPoint(clientX, clientY);
      drawSurface.style.pointerEvents = '';
      const markEl = el?.closest('mark.pl-ann[data-ann-id]') as HTMLElement | null;
      const markId = markEl?.dataset.annId;
      if (markId && !erasedIds.has(markId)) {
        erasedIds.add(markId);
        markEl.style.opacity = '0.25';
        eraseRef.current?.(markId);
      }
    };

    const updateEraserCursor = (clientX: number, clientY: number, active: boolean) => {
      if (toolRef.current !== 'eraser') {
        eraserCursor.classList.remove('is-visible', 'is-active');
        return;
      }
      const sourceRect = source.getBoundingClientRect();
      eraserCursor.style.left = `${clientX - sourceRect.left}px`;
      eraserCursor.style.top = `${clientY - sourceRect.top}px`;
      eraserCursor.classList.add('is-visible');
      eraserCursor.classList.toggle('is-active', active);
    };

    const onDrawPointerLeave = () => {
      eraserCursor.classList.remove('is-visible', 'is-active');
    };

    const onDrawPointerDown = (event: PointerEvent) => {
      const mode = toolRef.current;
      if (mode !== 'area' && mode !== 'ink' && mode !== 'eraser') return;
      if (event.button !== 0) return;
      event.preventDefault();
      try {
        drawSurface.setPointerCapture(event.pointerId);
      } catch {
        // Ignore browsers that reject capture for synthetic or cancelled pointers.
      }
      const sourceRect = source.getBoundingClientRect();
      const x = event.clientX - sourceRect.left;
      const y = event.clientY - sourceRect.top;

      if (mode === 'eraser') {
        updateEraserCursor(event.clientX, event.clientY, true);
        const erasedIds = new Set<string>();
        drawState = { mode, startX: event.clientX, startY: event.clientY, points: [[event.clientX, event.clientY]], erasedIds };
        eraseAtClientPoint(event.clientX, event.clientY, erasedIds);
        return;
      }

      if (mode === 'area') {
        const previewEl = document.createElement('div');
        previewEl.className = 'pl-draw-preview-area';
        previewEl.style.left = `${x}px`;
        previewEl.style.top = `${y}px`;
        previewEl.style.width = '0px';
        previewEl.style.height = '0px';
        drawSurface.appendChild(previewEl);
        drawState = { mode, startX: event.clientX, startY: event.clientY, points: [[event.clientX, event.clientY]], previewEl };
      } else {
        const previewEl = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        previewEl.setAttribute('class', 'pl-draw-preview-svg');
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('fill', 'none');
        path.setAttribute('stroke', INK_PREVIEW_COLORS[colorRef.current] || '#ca8a04');
        path.setAttribute('stroke-width', '2.6');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        path.setAttribute('d', `M ${x.toFixed(1)} ${y.toFixed(1)}`);
        previewEl.appendChild(path);
        drawSurface.appendChild(previewEl);
        drawState = { mode, startX: event.clientX, startY: event.clientY, points: [[event.clientX, event.clientY]], previewEl, previewPath: path };
      }
    };

    const onDrawPointerMove = (event: PointerEvent) => {
      if (toolRef.current === 'eraser') {
        updateEraserCursor(event.clientX, event.clientY, Boolean(drawState));
      }
      if (!drawState) return;
      if (drawState.mode === 'eraser') {
        if (drawState.erasedIds) {
          eraseAtClientPoint(event.clientX, event.clientY, drawState.erasedIds);
        }
        return;
      }
      const sourceRect = source.getBoundingClientRect();
      if (drawState.mode === 'area' && drawState.previewEl) {
        const x1 = Math.min(drawState.startX, event.clientX) - sourceRect.left;
        const y1 = Math.min(drawState.startY, event.clientY) - sourceRect.top;
        const w = Math.abs(event.clientX - drawState.startX);
        const h = Math.abs(event.clientY - drawState.startY);
        drawState.previewEl.style.left = `${x1}px`;
        drawState.previewEl.style.top = `${y1}px`;
        drawState.previewEl.style.width = `${w}px`;
        drawState.previewEl.style.height = `${h}px`;
      } else if (drawState.previewPath) {
        const last = drawState.points[drawState.points.length - 1];
        if (!last || Math.hypot(event.clientX - last[0], event.clientY - last[1]) >= 1) {
          drawState.points.push([event.clientX, event.clientY]);
          const localPts: [number, number][] = drawState.points.map(([cx, cy]) => [
            cx - sourceRect.left,
            cy - sourceRect.top,
          ]);
          drawState.previewPath.setAttribute('d', buildRawSvgPath(localPts));
        }
      }
    };

    const onDrawPointerUp = (event: PointerEvent) => {
      if (!drawState) return;
      const current = drawState;
      drawState = null;
      if (drawSurface.hasPointerCapture?.(event.pointerId)) {
        try {
          drawSurface.releasePointerCapture(event.pointerId);
        } catch {
          // Ignore already-released pointer capture.
        }
      }
      if (current.mode === 'eraser') {
        updateEraserCursor(event.clientX, event.clientY, false);
        return;
      }
      current.previewEl?.remove();

      const travel = Math.hypot(event.clientX - current.startX, event.clientY - current.startY);
      if (travel < 4 && current.points.length <= 2) {
        drawSurface.style.pointerEvents = 'none';
        const hit = root.elementFromPoint(event.clientX, event.clientY);
        drawSurface.style.pointerEvents = '';
        const spatial = hit?.closest('[data-spatial-ann-id]') as HTMLElement | null;
        if (spatial?.dataset.spatialAnnId) {
          activateRef.current?.(spatial.dataset.spatialAnnId);
          return;
        }
        const markEl = hit?.closest('mark.pl-ann[data-ann-id]') as HTMLElement | null;
        if (markEl?.dataset.annId) {
          activateRef.current?.(markEl.dataset.annId);
          return;
        }
      }

      if (current.mode === 'area') {
        const left = Math.min(current.startX, event.clientX);
        const top = Math.min(current.startY, event.clientY);
        const width = Math.abs(event.clientX - current.startX);
        const height = Math.abs(event.clientY - current.startY);
        if (width < 12 || height < 12) return;
        const centerX = left + width / 2;
        const centerY = top + height / 2;
        const anchor = captureSpatialAnchor(source, centerX, centerY);
        const anchorRect = anchor.element.getBoundingClientRect();
        if (anchorRect.width <= 0 || anchorRect.height <= 0) return;
        const geom: AreaGeometry = {
          anchorId: anchor.anchorId,
          anchorPath: anchor.anchorPath,
          x: Math.max(-1.5, Math.min(2.5, (left - anchorRect.left) / anchorRect.width)),
          y: Math.max(-0.5, Math.min(1.5, (top - anchorRect.top) / anchorRect.height)),
          w: Math.max(0.004, Math.min(2.0, width / anchorRect.width)),
          h: Math.max(0.004, Math.min(1.5, height / anchorRect.height)),
        };
        const quote = (anchor.element.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 140);
        createSpatialRef.current?.({
          kind: 'area',
          color: colorRef.current,
          geometry_json: JSON.stringify(geom),
          quote,
        });
      } else {
        if (current.points.length < 2) return;
        const xs = current.points.map((p) => p[0]);
        const ys = current.points.map((p) => p[1]);
        const centerX = (Math.min(...xs) + Math.max(...xs)) / 2;
        const centerY = (Math.min(...ys) + Math.max(...ys)) / 2;
        const anchor = captureSpatialAnchor(source, centerX, centerY);
        const anchorRect = anchor.element.getBoundingClientRect();
        if (anchorRect.width <= 0 || anchorRect.height <= 0) return;
        const normalizedStroke: [number, number][] = current.points.slice(0, 900).map(([cx, cy]) => [
          Math.max(-1.5, Math.min(2.5, Number(((cx - anchorRect.left) / anchorRect.width).toFixed(5)))),
          Math.max(-0.5, Math.min(1.5, Number(((cy - anchorRect.top) / anchorRect.height).toFixed(5)))),
        ]);
        const geom: InkGeometry = {
          anchorId: anchor.anchorId,
          anchorPath: anchor.anchorPath,
          strokes: [normalizedStroke],
          strokeWidth: 2.6,
        };
        createSpatialRef.current?.({
          kind: 'ink',
          color: colorRef.current,
          geometry_json: JSON.stringify(geom),
          quote: '',
        });
      }
    };

    const clearSelectedFigureMarker = () => {
      source.querySelectorAll('[data-pl-figure-selected]').forEach((el) => {
        el.removeAttribute('data-pl-figure-selected');
      });
    };

    const click = (event: Event) => {
      if (suppressNextClick) {
        suppressNextClick = false;
        return;
      }
      const target = event.target instanceof Element ? event.target : null;
      const frontmatter = frontmatterNotes.find(entry => entry.marker.contains(target));
      if (frontmatter) {
        clearSelectedFigureMarker();
        figureSelectRef.current?.(null);
        backgroundClickRef.current?.();
        event.preventDefault();
        const open = frontmatter.body.hidden;
        for (const entry of frontmatterNotes) setFrontmatterNoteOpen(entry, entry === frontmatter && open);
        return;
      }
      for (const entry of frontmatterNotes) {
        if (!entry.note.contains(target)) setFrontmatterNoteOpen(entry, false);
      }
      const anchor = target?.closest('a[href^="#pl-"]');
      if (anchor) {
        clearSelectedFigureMarker();
        figureSelectRef.current?.(null);
        backgroundClickRef.current?.();
        event.preventDefault();
        navigateRef.current(anchor.getAttribute('href')!.slice(1));
        return;
      }
      const note = target?.closest('.ltx_note[tabindex]');
      if (note) {
        clearSelectedFigureMarker();
        figureSelectRef.current?.(null);
        backgroundClickRef.current?.();
        const open = note.classList.toggle('pl-note-open');
        note.setAttribute('aria-expanded', String(open));
        return;
      }

      // Clicking a paper figure image or vector diagram enters figure "Add note" mode.
      const figureTarget = target?.closest('img:not(.pl-inline-icon):not(.ltx_scalerel img), svg.ltx_picture') as
        | HTMLImageElement
        | SVGSVGElement
        | null;
      if (
        figureTarget &&
        source.contains(figureTarget) &&
        !target?.closest('a[href]') &&
        toolRef.current !== 'area' &&
        toolRef.current !== 'ink' &&
        toolRef.current !== 'eraser' &&
        !extractSelectionDraft(root, source)
      ) {
        const figureDraft = extractFigureDraft(source, figureTarget);
        if (figureDraft) {
          clearSelectedFigureMarker();
          figureTarget.setAttribute('data-pl-figure-selected', 'true');
          backgroundClickRef.current?.();
          figureSelectRef.current?.(figureDraft);
          return;
        }
      }

      clearSelectedFigureMarker();
      figureSelectRef.current?.(null);

      const annMark = target?.closest('mark.pl-ann[data-ann-id]') as HTMLElement | null;
      if (annMark && !target?.closest('a[href]')) {
        const draft = extractSelectionDraft(root, source);
        if (!draft && annMark.dataset.annId) {
          backgroundClickRef.current?.();
          if (toolRef.current === 'eraser') {
            eraseRef.current?.(annMark.dataset.annId);
          } else {
            activateRef.current?.(annMark.dataset.annId);
          }
        }
        return;
      }
      if (toolRef.current === 'note' && event instanceof MouseEvent && !target?.closest('a[href], button, [data-spatial-ann-id]')) {
        const draft = extractSelectionDraft(root, source);
        if (!draft) {
          backgroundClickRef.current?.();
          const anchor = captureSpatialAnchor(source, event.clientX, event.clientY);
          const anchorRect = anchor.element.getBoundingClientRect();
          if (anchorRect.width > 0 && anchorRect.height > 0) {
            const boxW = Math.min(0.18, Math.max(0.036, 34 / anchorRect.width));
            const boxH = Math.min(0.18, Math.max(0.032, 30 / anchorRect.height));
            const relX = (event.clientX - anchorRect.left) / anchorRect.width - boxW / 2;
            const relY = (event.clientY - anchorRect.top) / anchorRect.height - boxH / 2;
            const geom: AreaGeometry = {
              anchorId: anchor.anchorId,
              anchorPath: anchor.anchorPath,
              x: Math.max(-1.5, Math.min(2.5, relX)),
              y: Math.max(-0.5, Math.min(1.5, relY)),
              w: boxW,
              h: boxH,
            };
            const quote = anchor.element === source ? 'Margin note' : (anchor.element.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120);
            createMarginNoteRef.current?.({
              geometry_json: JSON.stringify(geom),
              quote,
            });
          }
          return;
        }
      }
      if (!extractSelectionDraft(root, source)) {
        backgroundClickRef.current?.();
      }
    };

    const keydown = (event: Event) => {
      const key = event as KeyboardEvent;
      const target = key.target instanceof Element ? key.target : null;
      if (key.key === 'Escape') {
        const open = frontmatterNotes.find(entry => !entry.body.hidden);
        if (open) {
          key.preventDefault();
          setFrontmatterNoteOpen(open, false);
          open.marker.focus();
        }
        return;
      }
      if ((key.key === 'Enter' || key.key === ' ') && frontmatterNotes.some(entry => entry.marker === target)) {
        key.preventDefault();
        click(key);
        return;
      }
      if ((key.key === 'Enter' || key.key === ' ') && target?.matches('.ltx_note[tabindex]')) {
        key.preventDefault();
        click(key);
        return;
      }
      if ((key.key === 'Enter' || key.key === ' ') && target?.matches('mark.pl-ann[data-ann-id]')) {
        key.preventDefault();
        const annId = (target as HTMLElement).dataset.annId;
        if (annId) activateRef.current?.(annId);
      }
    };

    const keyup = (event: Event) => {
      const key = event as KeyboardEvent;
      if (key.shiftKey || key.key.startsWith('Arrow')) {
        notifySelection();
      }
    };

    drawSurface.addEventListener('pointerdown', onDrawPointerDown);
    drawSurface.addEventListener('pointermove', onDrawPointerMove);
    drawSurface.addEventListener('pointerup', onDrawPointerUp);
    drawSurface.addEventListener('pointercancel', onDrawPointerUp);
    drawSurface.addEventListener('pointerleave', onDrawPointerLeave);
    root.addEventListener('dragstart', onNativeDragStart);
    root.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('pointerdown', onDocumentPointerGuard, true);
    document.addEventListener('touchstart', onDocumentPointerGuard, true);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('pointercancel', onPointerUp);
    window.addEventListener('blur', onPointerUp);
    window.addEventListener('touchend', onTouchEnd);
    window.addEventListener('touchcancel', onTouchEnd);
    document.addEventListener('selectionchange', onSelectionChangeEvent);
    root.addEventListener('click', click);
    root.addEventListener('keydown', keydown);
    root.addEventListener('keyup', keyup);

    return () => {
      if (selectionRaf) window.cancelAnimationFrame(selectionRaf);
      if (touchDelayTimer) window.clearTimeout(touchDelayTimer);
      if (activeFigureDrag) {
        activeFigureDrag.target.removeAttribute('data-pl-figure-dragging');
        activeFigureDrag = null;
      }
      detachFigureDragListeners();
      resizeObserver.disconnect();
      observer.disconnect();
      drawSurface.removeEventListener('pointerdown', onDrawPointerDown);
      drawSurface.removeEventListener('pointermove', onDrawPointerMove);
      drawSurface.removeEventListener('pointerup', onDrawPointerUp);
      drawSurface.removeEventListener('pointercancel', onDrawPointerUp);
      drawSurface.removeEventListener('pointerleave', onDrawPointerLeave);
      root.removeEventListener('error', handleImageError, true);
      root.removeEventListener('load', handleImageLoad, true);
      root.removeEventListener('dragstart', onNativeDragStart);
      root.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('pointerdown', onDocumentPointerGuard, true);
      document.removeEventListener('touchstart', onDocumentPointerGuard, true);
      window.removeEventListener('pointerup', onPointerUp);
      window.removeEventListener('pointercancel', onPointerUp);
      window.removeEventListener('blur', onPointerUp);
      window.removeEventListener('touchend', onTouchEnd);
      window.removeEventListener('touchcancel', onTouchEnd);
      document.removeEventListener('selectionchange', onSelectionChangeEvent);
      root.removeEventListener('click', click);
      root.removeEventListener('keydown', keydown);
      root.removeEventListener('keyup', keyup);
      sourceContainerRef.current = null;
      overlayRef.current = null;
      drawSurfaceRef.current = null;
    };
  }, [html, paperKey]);

  useEffect(() => {
    if (drawSurfaceRef.current) {
      drawSurfaceRef.current.hidden =
        annotationTool !== 'area' && annotationTool !== 'ink' && annotationTool !== 'eraser';
      drawSurfaceRef.current.classList.toggle('is-eraser', annotationTool === 'eraser');
      const cursor = drawSurfaceRef.current.querySelector('.pl-eraser-cursor');
      if (annotationTool !== 'eraser' && cursor) {
        cursor.classList.remove('is-visible', 'is-active');
      }
    }
  }, [annotationTool]);

  useEffect(() => {
    if (!selectedFigureActive && sourceContainerRef.current) {
      sourceContainerRef.current.querySelectorAll('[data-pl-figure-selected]').forEach((el) => {
        el.removeAttribute('data-pl-figure-selected');
      });
    }
  }, [selectedFigureActive]);

  useLayoutEffect(() => {
    const source = sourceContainerRef.current;
    const overlay = overlayRef.current;
    if (!source) return;
    const resolved = applyAnnotationsToSource(source, annotations ?? [], activeAnnotationId);
    resolvedRef.current?.(resolved);
    if (overlay) {
      renderSpatialOverlay(
        source,
        overlay,
        annotations ?? [],
        activeAnnotationId,
        annotationTool,
        (id) => activateRef.current?.(id),
        (id) => eraseRef.current?.(id),
      );
    }
  }, [html, paperKey, annotations, activeAnnotationId, annotationTool]);

  return (
    <div
      className="pl-paper-content"
      ref={(node) => {
        host.current = node;
        if (typeof ref === 'function') ref(node);
        else if (ref) ref.current = node;
      }}
    />
  );
});
