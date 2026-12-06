import {extractClipboardImages, MAX_IMAGE_BYTES, MAX_IMAGES, prepareImage, validateImageRequest, type PreparedImage, type ImageInput} from '../../extension/src/api/image-input';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import {
  ArrowLeft,
  ArrowUp,
  ArrowDown,
  Copy,
  Pencil,
  RefreshCw,
  PanelLeftClose,
  PanelLeftOpen,
  Maximize2,
  Minimize2,
  Library,
  History,
  ImagePlus,
  PlusCircle,
  BookOpen,
  Check,
  ChevronRight,
  Coins,
  ExternalLink,
  List,
  LoaderCircle,
  MessageSquare,
  MessageSquarePlus,
  Minus,
  PenTool,
  Plus,
  ShieldAlert,
  Sparkles,
  Square,
  StickyNote,
  ThumbsDown,
  ThumbsUp,
  X,
} from 'lucide-react';
import { cleanMarkdownContent, MarkdownRenderer } from '../../extension/src/sidepanel/MarkdownRenderer';
import { MathText } from './components/MathText';
import {
  AnnotationAuthError,
  clearShadowSelection,
  createAnnotation,
  deleteAnnotation,
  findAnnotationMark,
  getReadingState,
  listAnnotations,
  resolveAnnotations,
  saveReadingState,
  updateAnnotation,
  type AnnotationColor,
  type AnnotationRecord,
  type AnnotationTool,
  type ResolvedAnnotation,
  type SaveReadingStateInput,
  type SelectionDraft,
} from './annotations';
import {
  NotesPanel,
  SelectionToolbar,
  ZoteroAnnotationBar,
  type FigureDropTarget,
  type NotebookInsertRequest,
  type PendingNoteDraft,
  type SaveFeedbackState,
} from './components/NotesPanel';
import { LanguageSelector, useI18n } from './i18n';
import { PaperSource, type FigureSelectionDraft } from './components/PaperSource';
import { isTerminalRunStatus } from '../../extension/src/api/run-status';
import type { Paper, ThemeMode } from './types';
import { AccountMenu } from './components/AccountMenu';
import { ThemeSwitcher } from './components/ThemeSwitcher';
import { PaperAttachments } from './components/PaperAttachments';
import { ActivityProgress } from '../../extension/src/sidepanel/ActivityProgress';
import { useProgressiveDeepReveal } from '../../extension/src/sidepanel/useProgressiveDeepReveal';
import { answerProvenance, evidenceFor } from '../../extension/src/api/research-evidence';
import { mergeStreamedEvidence, recordResearchStep } from '../../extension/src/api/research-progress';
import { branchConversation, cancelResearch, conversationTurns, fetchConversation, fetchConversations, fetchReader, fetchRun, startResearch, streamResearch, submitRunFeedback } from './reader-api';
import type { ConversationSummary, Evidence, ReaderDocument, ResearchRun } from './reader-api';
import { UsageDashboard } from './UsageDashboard';
import { fetchWalletSummary, type WalletSummary } from './credits-api';
import './reader.css';
import 'katex/dist/katex.min.css';

interface Turn {
  images?: ImageInput[];
  question: string;
  result: ResearchRun;
}

type CompanionTab = 'chat' | 'notes';
type MobileTab = 'read' | 'chat' | 'notes';

async function rasterizeSvgToPngDataUrl(svgMarkup: string): Promise<string> {
  if (typeof window === 'undefined' || typeof Image === 'undefined') return '';
  const blob = new Blob([svgMarkup], { type: 'image/svg+xml;charset=utf-8' });
  const blobUrl = URL.createObjectURL(blob);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('Could not decode SVG'));
      el.src = blobUrl;
    });
    const w = Math.max(1, Math.min(1400, img.naturalWidth || img.width || 640));
    const h = Math.max(1, Math.min(1200, img.naturalHeight || img.height || 400));
    const canvas = window.document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    if (!ctx) return '';
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    return canvas.toDataURL('image/png');
  } catch {
    return '';
  } finally {
    URL.revokeObjectURL(blobUrl);
  }
}

function buildFigureAttachmentName(caption: string): string {
  const cleaned = (caption || '')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[^\w.\- ]+/g, '_')
    .slice(0, 80)
    .trim();
  return `${cleaned || 'paper-figure'}.jpg`;
}

function encodeImageElementToPreparedImage(img: HTMLImageElement, name: string): PreparedImage {
  const natW = Math.max(1, img.naturalWidth || img.width || 640);
  const natH = Math.max(1, img.naturalHeight || img.height || 400);
  const baseScale = Math.min(1, 1600 / Math.max(natW, natH));
  const canvas = window.document.createElement('canvas');
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Could not prepare this image.');

  const encode = (scaleFactor: number, quality: number) => {
    canvas.width = Math.max(1, Math.round(natW * baseScale * scaleFactor));
    canvas.height = Math.max(1, Math.round(natH * baseScale * scaleFactor));
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', quality);
    const encoded = dataUrl.split(',')[1] || '';
    const padding = encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0;
    const size = Math.floor((encoded.length * 3) / 4) - padding;
    return { dataUrl, size };
  };

  for (const quality of [0.9, 0.72, 0.55]) {
    const attempt = encode(1, quality);
    if (attempt.size > 0 && attempt.size <= MAX_IMAGE_BYTES) {
      return { id: crypto.randomUUID(), name, type: 'image/jpeg', size: attempt.size, dataUrl: attempt.dataUrl };
    }
  }
  for (const quality of [0.72, 0.55]) {
    const attempt = encode(0.7, quality);
    if (attempt.size > 0 && attempt.size <= MAX_IMAGE_BYTES) {
      return { id: crypto.randomUUID(), name, type: 'image/jpeg', size: attempt.size, dataUrl: attempt.dataUrl };
    }
  }
  throw new Error('This image is too detailed. Crop the relevant figure and attach it again.');
}

function loadCorsImageElement(url: string, useCors: boolean): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const el = new Image();
    if (useCors) el.crossOrigin = 'anonymous';
    el.referrerPolicy = 'no-referrer';
    el.onload = () => resolve(el);
    el.onerror = () => reject(new Error('Could not load figure image.'));
    el.src = url;
  });
}

async function prepareFigureForChat(fig: FigureSelectionDraft): Promise<PreparedImage> {
  if (typeof window === 'undefined' || typeof Image === 'undefined') {
    throw new Error('Could not prepare this figure.');
  }
  const name = buildFigureAttachmentName(fig.caption);
  if (fig.imageUrl) {
    const isInline = fig.imageUrl.startsWith('data:');
    let sameOrigin = false;
    if (!isInline) {
      try {
        sameOrigin = new URL(fig.imageUrl, window.location.href).origin === window.location.origin;
      } catch {
        sameOrigin = false;
      }
    }
    if (isInline || sameOrigin) {
      const img = await loadCorsImageElement(fig.imageUrl, false);
      return encodeImageElementToPreparedImage(img, name);
    }
    try {
      const img = await loadCorsImageElement(fig.imageUrl, true);
      return encodeImageElementToPreparedImage(img, name);
    } catch {
      const bust = new URL(fig.imageUrl, window.location.href);
      bust.searchParams.set('pl_cors', '1');
      const img = await loadCorsImageElement(bust.toString(), true);
      return encodeImageElementToPreparedImage(img, name);
    }
  }
  if (fig.svgMarkup) {
    const blob = new Blob([fig.svgMarkup], { type: 'image/svg+xml;charset=utf-8' });
    const blobUrl = URL.createObjectURL(blob);
    try {
      const img = await loadCorsImageElement(blobUrl, false);
      return encodeImageElementToPreparedImage(img, name);
    } finally {
      URL.revokeObjectURL(blobUrl);
    }
  }
  throw new Error('Could not prepare this figure.');
}

function clampPanelWidth(side: 'left' | 'right', width: number, otherWidth: number): number {
  if (!Number.isFinite(width)) width = side === 'left' ? 224 : 416;
  const minimum = side === 'left' ? 184 : 320;
  const maximum = Math.min(side === 'left' ? 360 : 760, window.innerWidth - otherWidth - 280);
  return Math.max(minimum, Math.min(Math.max(minimum, maximum), width));
}

function clampFontSize(value: number): number {
  if (!Number.isFinite(value)) return 17;
  return Math.min(23, Math.max(15, Math.round(value)));
}

interface QuestionDraft { scope: string; question: string; editRunId: string | null }

interface SavedPanelLayout {
  left: number;
  right: number;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
}

function readPanelWidths(ownerId?: string): SavedPanelLayout {
  try {
    const saved = JSON.parse(localStorage.getItem(`semagist_panels_v1:${ownerId || 'session'}`) || 'null');
    if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.right)) {
      return {
        left: Math.max(184, Math.min(360, saved.left)),
        right: Math.max(320, Math.min(760, saved.right)),
        leftCollapsed: Boolean(saved.leftCollapsed),
        rightCollapsed: false,
      };
    }
  } catch { /* Layout controls do not depend on storage access. */ }
  return { left: 224, right: 416, leftCollapsed: false, rightCollapsed: false };
}

function readDraft(scope: string): QuestionDraft {
  try {
    const draft = JSON.parse(sessionStorage.getItem(scope) || 'null');
    if (draft && typeof draft.question === 'string') return {scope, question: draft.question.slice(0, 4096), editRunId: typeof draft.editRunId === 'string' ? draft.editRunId : null};
  } catch { /* Drafting remains available when browser storage is restricted. */ }
  return {scope, question: '', editRunId: null};
}

interface ReaderTurnItemProps {
  turn: Turn;
  index: number;
  isLatestTurn: boolean;
  isLiveDeep: boolean;
  paperTitle: string;
  busy: boolean;
  chatExhausted: boolean;
  copiedRun: string;
  selectedEvidence: Evidence | null;
  locale: string;
  t: ReturnType<typeof useI18n>['t'];
  isCreditAlert: (msg?: string | null) => boolean;
  passageAnchorUrl: (item: Evidence) => string | null;
  onEdit: (index: number, turn: Turn) => void;
  onCopy: (turn: Turn) => void;
  onAsk: (question: string, branchIndex?: number | null) => void;
  onVote: (runId: string, vote: 'like' | 'dislike') => void;
  onSelectCitation: (id: string, evidence: Evidence[]) => void;
  onJumpTo: (elementId: string, sectionId?: string) => void;
  onOpenCreditTopUp: () => void;
  onRevealProgress: (key: string) => void;
}

function ReaderTurnItem({
  turn,
  index,
  isLatestTurn,
  isLiveDeep,
  paperTitle,
  busy,
  chatExhausted,
  copiedRun,
  selectedEvidence,
  locale,
  t,
  isCreditAlert,
  passageAnchorUrl,
  onEdit,
  onCopy,
  onAsk,
  onVote,
  onSelectCitation,
  onJumpTo,
  onOpenCreditTopUp,
  onRevealProgress,
}: ReaderTurnItemProps) {
  const status: string = turn.result.status;
  const isClarification = status === 'needs_clarification';
  const isRefused = status === 'refused';
  const generating = busy && isLatestTurn && !isTerminalRunStatus(turn.result.status);
  const evidence = turn.result.evidence || [];
  const rawBlocks = (turn.result.answer_blocks || []).filter(Boolean);
  const reveal = useProgressiveDeepReveal(
    turn.result.run_id,
    rawBlocks,
    isLiveDeep && isLatestTurn && rawBlocks.length > 0 && !isClarification && !isRefused,
  );
  const wasRevealingRef = useRef(false);
  useEffect(() => {
    if (reveal.isRevealing) {
      wasRevealingRef.current = true;
      onRevealProgress(reveal.progressKey);
    } else if (wasRevealingRef.current) {
      wasRevealingRef.current = false;
      onRevealProgress(reveal.progressKey);
    }
  }, [reveal.isRevealing, reveal.progressKey, onRevealProgress]);

  const blocks = reveal.visibleBlocks;
  const effectiveGenerating = generating || reveal.isRevealing;
  const streamedText = turn.result.streaming_text || '';
  const citationIds = rawBlocks.length > 0
    ? [...new Set(rawBlocks.flatMap((block) => block.evidence_ids || []))].filter(id => evidenceFor(evidence, id))
    : evidence.map((item) => item.passage_id);
  const labels = Object.fromEntries(citationIds.map((id, label) => [id, label + 1]));
  const rawLimitations = (turn.result.limitations || '')
    .replace(/\s*Search queries checked:[\s\S]*$/i, '')
    .replace(/\bLiterature coverage is bounded\.?\s*/gi, '')
    .trim();
  const limitations = rawBlocks.length > 0 ? '' : rawLimitations;
  const equationContext = rawBlocks.length > 0
    ? rawBlocks.map(block => block.text).join('\n\n')
    : streamedText;
  const sourceFor = (id: string) => evidenceFor(evidence, id);
  const provenance = (block: typeof blocks[number]) => answerProvenance(block, evidence);

  return (
    <div className="pl-chat-turn">
      <div className="pl-user-row">
        <div className="pl-user-message">
          {turn.images?.length ? (
            <div className="pl-image-previews pl-user-images">
              {turn.images.map((image, imgIdx) => <img key={imgIdx} src={image.data_url} alt={image.name} />)}
            </div>
          ) : null}
          {turn.question}
        </div>
        {!effectiveGenerating && (
          <button
            type="button"
            className="pl-message-action"
            aria-label={`Edit question ${index + 1}`}
            title="Edit and resend question"
            disabled={busy}
            onClick={() => onEdit(index, turn)}
          >
            <Pencil size={14} aria-hidden="true" />
          </button>
        )}
      </div>
      <div className="research-assistant-label">
        <span className="research-assistant-dot" aria-hidden="true" />
        <span>Semagist</span>
      </div>
      <ActivityProgress
        steps={turn.result.step_progress}
        running={generating}
        status={status}
        liveReveal={generating && Boolean(isLiveDeep || turn.result.deep_research)}
        fallback={turn.result.run_id === 'pending'
          ? (turn.images?.length ? t('reader.sendingImages') : 'Preparing the paper…')
          : 'Starting research…'}
      />
      {!effectiveGenerating && status === 'evidence_only' && blocks.length === 0 && (
        <p className="pl-evidence-check" aria-label="Evidence check status">
          Insufficient evidence in checked passages
        </p>
      )}
      {isClarification ? (
        <div className="pl-assistant-message">
          {blocks.length > 0 ? (
            blocks.map((block, blockIndex) => (
              <div key={blockIndex} className="pl-answer-block">
                <MarkdownRenderer content={block.text} equationContext={equationContext} equationScope={turn.result.run_id} />
              </div>
            ))
          ) : (
            <p className="md-paragraph">
              Could you clarify which part or aspect of the paper you would like to focus on?
            </p>
          )}
        </div>
      ) : isRefused ? (
        <div className="pl-assistant-message">
          {blocks.length > 0 ? (
            blocks.map((block, blockIndex) => (
              <div key={blockIndex} className="pl-answer-block">
                <MarkdownRenderer content={block.text} equationContext={equationContext} equationScope={turn.result.run_id} />
              </div>
            ))
          ) : (
            <p className="md-paragraph">
              {turn.result.error_message ||
                'Semagist focuses on questions grounded in this paper and scientific research.'}
            </p>
          )}
        </div>
      ) : blocks.length > 0 ? (
        <div className={`pl-assistant-message ${reveal.isRevealing ? 'is-streaming' : ''}`}>
          {blocks.map((block, blockIndex) => {
            const isBlockStreaming = reveal.isRevealing && blockIndex === reveal.activeBlockIndex;
            const evidenceIds = block.evidence_ids || [];
            const unmentionedIds = isBlockStreaming ? [] : evidenceIds.filter((id) => !block.text.includes(`[${id}]`));
            const isProposal = block.kind === 'proposal';
            return (
              <div
                key={blockIndex}
                className={`pl-answer-block ${isProposal ? 'is-proposal' : ''}`}
              >
                {provenance(block) !== 'Current paper' && (blockIndex === 0 || provenance(block) !== provenance(blocks[blockIndex - 1])) && <span className="pl-block-label">{provenance(block)}</span>}
                <MarkdownRenderer
                  content={unmentionedIds.length ? `${block.text} ${unmentionedIds.map(id => `[${id}]`).join(' ')}` : block.text}
                  streaming={isBlockStreaming}
                  equationContext={isBlockStreaming ? block.text : equationContext}
                  equationScope={turn.result.run_id}
                  citationLabels={labels}
                  citationEvidence={evidence}
                  paperTitle={paperTitle}
                  activeCitationId={selectedEvidence?.passage_id}
                  onCitationClick={(id) => onSelectCitation(id, evidence)}
                />
              </div>
            );
          })}
          {reveal.isRevealing && (
            <div className="pl-deep-reveal-status" role="status" aria-live="polite">
              <span className="pl-deep-reveal-dot" aria-hidden="true" />
              <span>{reveal.isReasoningPause ? t('reader.deepContinuing') : t('reader.deepWriting')}</span>
            </div>
          )}
        </div>
      ) : generating && streamedText ? (
        <div className="pl-assistant-message is-streaming">
          <MarkdownRenderer
            content={streamedText}
            streaming={true}
            equationContext={streamedText}
            equationScope={turn.result.run_id}
            citationLabels={labels}
            citationEvidence={evidence}
            paperTitle={paperTitle}
            activeCitationId={selectedEvidence?.passage_id}
            onCitationClick={(id) => onSelectCitation(id, evidence)}
          />
        </div>
      ) : generating ? null : (
        <div className="pl-empty-answer">
          {status === 'failed' && turn.result.error_message ? (
            <div className="pl-chat-error" role="alert">
              <ShieldAlert size={16} className="pl-chat-error-icon" aria-hidden="true" />
              <div className="pl-chat-error-body">
                <p className="pl-chat-error-text">{turn.result.error_message}</p>
                {isCreditAlert(turn.result.error_message) && (
                  <button type="button" className="pl-chat-error-cta" onClick={onOpenCreditTopUp}>
                    <Coins size={13} aria-hidden="true" />
                    <span>
                      {locale === 'vi'
                        ? 'Nạp thêm Credit'
                        : locale === 'fr'
                          ? 'Recharger des crédits'
                          : locale === 'de'
                            ? 'Credits aufladen'
                            : locale === 'zh'
                              ? '充值积分'
                              : locale === 'es'
                                ? 'Recargar créditos'
                                : 'Top up Credits'}
                    </span>
                  </button>
                )}
              </div>
            </div>
          ) : (
            <p className="pl-chat-note">
              {turn.result.error_message ||
                (status === 'cancelled'
                  ? 'Response stopped.'
                  : status === 'evidence_only'
                    ? 'Found relevant passages in the paper, though a full synthesis was not generated.'
                    : 'The assistant could not complete this answer. Try a more specific question.')}
            </p>
          )}
          {evidence.length > 0 && (
            <div className="pl-citations">
              {evidence.slice(0, 6).map((item, idx) => (
                <button
                  key={item.passage_id}
                  type="button"
                  aria-pressed={selectedEvidence?.passage_id === item.passage_id}
                  aria-label={`View retrieved source ${idx + 1}: ${item.section_heading || item.section_path}`}
                  onClick={() => onSelectCitation(item.passage_id, evidence)}
                >
                  <BookOpen size={12} aria-hidden="true" />
                  <span>Source {idx + 1}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {!isRefused && turn.result.error_message && blocks.length > 0 && (
        <p className="pl-chat-note" role="status">
          {turn.result.error_message}
        </p>
      )}

      {limitations && !effectiveGenerating && (
        <p className="pl-limitations-note" role="note">
          {limitations}
        </p>
      )}

      {((!effectiveGenerating && !isRefused && !isClarification && citationIds.length > 0) || (!effectiveGenerating && blocks.length > 0)) && (
        <div className="pl-response-footer">
          {!effectiveGenerating && !isRefused && !isClarification && citationIds.length > 0 ? (
            <details className="pl-references">
              <summary>{citationIds.length} {t(citationIds.length === 1 ? 'reader.referenceSingular' : 'reader.referencePlural')}</summary>
              <ol className="pl-references-list">
                {citationIds.map((id) => {
                  const item = sourceFor(id);
                  if (!item) return null;
                  const title = item.source_title || paperTitle;
                  const section = item.section_heading || item.section_path || '';
                  const url = passageAnchorUrl(item);
                  const canJumpLocal = item.source_type !== 'external' && item.source_type !== 'comparison' && item.source_type !== 'calculation' && Boolean(item.locator?.element_id || item.section_id);
                  return (
                    <li key={id} className="pl-reference-item">
                      <button
                        type="button"
                        className="pl-reference-badge"
                        onClick={() => onSelectCitation(id, evidence)}
                        aria-label={`Preview reference ${labels[id]}`}
                      >
                        [{labels[id]}]
                      </button>
                      <div className="pl-reference-meta">
                        <span className="pl-reference-title">
                          {title}{section ? ` · ${section}` : ''}
                        </span>
                        <div className="pl-reference-snippet">
                          <MarkdownRenderer content={item.text} />
                        </div>
                      </div>
                      <div className="pl-reference-actions">
                        {canJumpLocal && (
                          <button
                            type="button"
                            className="pl-reference-action"
                            onClick={() => onJumpTo(item.locator.element_id || item.section_id!, item.section_id ?? undefined)}
                          >
                            <span>{t('reader.jump')}</span>
                            <BookOpen size={12} aria-hidden="true" />
                          </button>
                        )}
                        {url && (
                          <a
                            className="pl-reference-action"
                            href={url}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={url.includes('#') ? 'Open cited passage on arXiv' : 'Open source paper'}
                          >
                            <span>{url.includes('#') ? 'Passage' : 'Link'}</span>
                            <ExternalLink size={12} aria-hidden="true" />
                          </a>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ol>
            </details>
          ) : <span />}

          {!effectiveGenerating && blocks.length > 0 && <div className="pl-response-actions">
            <button type="button" onClick={() => onCopy(turn)} aria-label={`Copy response ${index + 1}`}>{copiedRun === turn.result.run_id ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}<span>{copiedRun === turn.result.run_id ? t('reader.copied') : t('reader.copy')}</span></button>
            <button type="button" disabled={busy} onClick={() => onAsk(turn.question, index)} aria-label={`Regenerate response ${index + 1}`}><RefreshCw size={14} aria-hidden="true" /><span>{t('reader.regenerate')}</span></button>
            {turn.result.run_id && turn.result.run_id !== 'pending' && (
              <>
                <button
                  type="button"
                  className={turn.result.user_feedback === 'like' ? 'is-voted-like' : undefined}
                  aria-pressed={turn.result.user_feedback === 'like'}
                  aria-label={t('reader.answerLike')}
                  title={t('reader.answerLike')}
                  onClick={() => onVote(turn.result.run_id, 'like')}
                >
                  <ThumbsUp size={13.5} aria-hidden="true" />
                  <span>{t('reader.answerLike')}</span>
                </button>
                <button
                  type="button"
                  className={turn.result.user_feedback === 'dislike' ? 'is-voted-dislike' : undefined}
                  aria-pressed={turn.result.user_feedback === 'dislike'}
                  aria-label={t('reader.answerDislike')}
                  title={t('reader.answerDislike')}
                  onClick={() => onVote(turn.result.run_id, 'dislike')}
                >
                  <ThumbsDown size={13.5} aria-hidden="true" />
                  <span>{t('reader.answerDislike')}</span>
                </button>
              </>
            )}
          </div>}
        </div>
      )}
      {isLatestTurn && !effectiveGenerating && !isClarification && !isRefused && ['completed', 'partial'].includes(status) && turn.result.follow_ups?.length ? (
        <div className="pl-question-suggestions pl-followups">
          {turn.result.follow_ups.slice(0, 2).map((prompt) => (
            <button
              key={prompt}
              type="button"
              disabled={busy || chatExhausted}
              onClick={() => onAsk(prompt)}
            >
              <span className="pl-followup-label"><MathText text={prompt} /></span>
              <ChevronRight size={14} aria-hidden="true" />
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function Reader({ paper, onClose, onOpenLibrary, onOpenConversation, theme, onSelectTheme, active = true, ownerId, user, onOpenAdmin, onOpenAccount, onLogout }: {
  paper: Paper; onClose: () => void; onHome?: () => void; onOpenLibrary?: () => void;
  onOpenConversation?: (conversationId: string) => void;
  theme?: ThemeMode; onSelectTheme?: (theme: ThemeMode) => void; active?: boolean; ownerId?: string;
  user?: { role?: string; email?: string; full_name?: string } | null;
  onOpenAdmin?: () => void; onOpenAccount?: () => void; onLogout?: () => void;
}) {
  const [document, setDocument] = useState<ReaderDocument | null>(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [fontSize, setFontSize] = useState(17);
  const draftScope = (id: string | null) => `semagist_question_v1:${ownerId || 'session'}:${paper.id}:${id || 'new'}`;
  const [draft, setDraft] = useState<QuestionDraft>(() => readDraft(draftScope(new URLSearchParams(window.location.search).get('chat'))));
  const question = draft.question;
  const setQuestion = (value: string) => setDraft(previous => ({...previous, question: value, ...(value ? {} : {editRunId: null})}));
  useEffect(() => {
    try {
      if (draft.question) sessionStorage.setItem(draft.scope, JSON.stringify(draft));
      else sessionStorage.removeItem(draft.scope);
    } catch { /* The mounted reader still preserves the draft. */ }
  }, [draft]);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const chatExhaustedRef = useRef(false);
  const activeRef = useRef(active);
  activeRef.current = active;
  const [activeQuestion, setActiveQuestion] = useState('');
  const [activeImages, setActiveImages] = useState<{name: string; data_url: string}[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [copiedRun, setCopiedRun] = useState('');
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const { t, locale } = useI18n();
  const [attachedPapers, setAttachedPapers] = useState<string[]>([]);
  const [deepResearch, setDeepResearch] = useState(false);
  const [images, setImages] = useState<PreparedImage[]>([]);
  const imagesRef = useRef<PreparedImage[]>(images);
  imagesRef.current = images;
  const [preparingImages, setPreparingImages] = useState(false);
  const [dragOverComposer, setDragOverComposer] = useState(false);
  const imageFileInput = useRef<HTMLInputElement>(null);
  const attachingImages = useRef(false);
  const imagePreparationEpoch = useRef(0);
  const imagePrepPromiseRef = useRef<Promise<PreparedImage[]> | null>(null);
  const attachImages = async (files: File[]): Promise<PreparedImage[]> => {
    const imageFiles = files.filter((file) => !file.type || file.type.startsWith('image/'));
    if (busyRef.current || attachingImages.current || !imageFiles.length) return imagesRef.current;
    const preparationEpoch = imagePreparationEpoch.current;
    attachingImages.current = true;
    setPreparingImages(true);
    setAssistantError('');
    const task = (async () => {
      try {
        const base = imagesRef.current;
        if (base.length + imageFiles.length > MAX_IMAGES) throw new Error(t('reader.maxImagesErr'));
        const next = [...base, ...await Promise.all(imageFiles.map(prepareImage))];
        validateImageRequest({ images: next.map(image => ({ name: image.name, data_url: image.dataUrl })) });
        if (preparationEpoch === imagePreparationEpoch.current) {
          imagesRef.current = next;
          setImages(next);
          return next;
        }
        return imagesRef.current;
      } catch (cause) {
        setAssistantError(cause instanceof Error ? cause.message : t('reader.prepareImageErr'));
        return imagesRef.current;
      } finally {
        attachingImages.current = false;
        setPreparingImages(false);
        imagePrepPromiseRef.current = null;
      }
    })();
    imagePrepPromiseRef.current = task;
    return task;
  };

  const attachPaperFigure = useCallback(async (fig: FigureSelectionDraft): Promise<PreparedImage[]> => {
    if (busyRef.current || attachingImages.current) return imagesRef.current;
    const preparationEpoch = imagePreparationEpoch.current;
    attachingImages.current = true;
    setPreparingImages(true);
    setAssistantError('');
    const task = (async () => {
      try {
        const base = imagesRef.current;
        if (base.length + 1 > MAX_IMAGES) throw new Error(t('reader.maxImagesErr'));
        const prepared = await prepareFigureForChat(fig);
        const next = [...base, prepared];
        validateImageRequest({ images: next.map((image) => ({ name: image.name, data_url: image.dataUrl })) });
        if (preparationEpoch === imagePreparationEpoch.current) {
          imagesRef.current = next;
          setImages(next);
          return next;
        }
        return imagesRef.current;
      } catch (cause) {
        setAssistantError(cause instanceof Error ? cause.message : t('reader.prepareImageErr'));
        return imagesRef.current;
      } finally {
        attachingImages.current = false;
        setPreparingImages(false);
        imagePrepPromiseRef.current = null;
      }
    })();
    imagePrepPromiseRef.current = task;
    return task;
  }, [t]);
  const [deepResearchTooltipOpen, setDeepResearchTooltipOpen] = useState(false);
  const [initialPanelLayout] = useState(() => readPanelWidths(ownerId));
  const [leftCollapsed, setLeftCollapsed] = useState(initialPanelLayout.leftCollapsed);
  const [rightCollapsed, setRightCollapsed] = useState(initialPanelLayout.rightCollapsed);
  const [focusMode, setFocusMode] = useState<'split' | 'reading' | 'conversation'>('split');
  const [panelWidths, setPanelWidths] = useState({ left: initialPanelLayout.left, right: initialPanelLayout.right });
  useEffect(() => {
    try {
      localStorage.setItem(
        `semagist_panels_v1:${ownerId || 'session'}`,
        JSON.stringify({ ...panelWidths, leftCollapsed, rightCollapsed }),
      );
    } catch { /* Panel resizing remains available in memory. */ }
  }, [ownerId, panelWidths, leftCollapsed, rightCollapsed]);
  useEffect(() => {
    const resizePanels = () => {
      if (window.innerWidth <= 1000) return;
      setPanelWidths(previous => {
        const otherRight = rightCollapsed ? 0 : previous.right;
        const otherLeft = leftCollapsed ? 0 : previous.left;
        const right = clampPanelWidth('right', previous.right, otherLeft);
        const left = clampPanelWidth('left', previous.left, otherRight);
        return {left, right};
      });
    };
    window.addEventListener('resize', resizePanels);
    resizePanels();
    return () => window.removeEventListener('resize', resizePanels);
  }, [leftCollapsed, rightCollapsed]);

  const historyRequest = useRef<AbortController | null>(null);
  const chatNearBottom = useRef(true);
  const liveDeepRunIdsRef = useRef<Set<string>>(new Set());
  const [revealTick, setRevealTick] = useState('');
  const [showLatest, setShowLatest] = useState(false);
  const currentChat = useRef<string | null>(null);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [chatId, setChatId] = useState<string | null>(null);
  currentChat.current = chatId;
  const [assistantError, setAssistantError] = useState('');
  const [mobileTab, setMobileTab] = useState<MobileTab>('read');
  const [companionTab, setCompanionTab] = useState<CompanionTab>('chat');
  const [contentsOpen, setContentsOpen] = useState(false);
  const [activeSection, setActiveSection] = useState('');
  const [selectedEvidence, setSelectedEvidence] = useState<Evidence | null>(null);
  const [highlighted, setHighlighted] = useState<string | null>(null);
  const [usageOpen, setUsageOpen] = useState(() => new URLSearchParams(window.location.search).get('usage') === '1');
  const [usageInitialAction, setUsageInitialAction] = useState<'overview' | 'redeem' | 'plans'>('overview');
  const [walletSummary, setWalletSummary] = useState<WalletSummary | null>(null);

  const refreshWallet = useCallback((signal?: AbortSignal) => {
    void fetchWalletSummary(signal)
      .then((data) => {
        if (!signal?.aborted) setWalletSummary(data);
      })
      .catch(() => {
        // Balance badge is supplemental and never blocks reading.
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    refreshWallet(controller.signal);
    return () => controller.abort();
  }, [ownerId, refreshWallet]);

  // Per-paper annotations & reading state
  const [annotations, setAnnotations] = useState<AnnotationRecord[]>([]);
  const [resolvedAnnotations, setResolvedAnnotations] = useState<ResolvedAnnotation[]>([]);
  const [annotationsLoading, setAnnotationsLoading] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [notesError, setNotesError] = useState('');
  const [saveFeedback, setSaveFeedback] = useState<SaveFeedbackState>({ status: 'idle' });
  const [selectionDraft, setSelectionDraft] = useState<SelectionDraft | null>(null);
  const [figureDraft, setFigureDraft] = useState<FigureSelectionDraft | null>(null);
  const [toolbarBusy, setToolbarBusy] = useState(false);
  const [pendingNote, setPendingNote] = useState<PendingNoteDraft | null>(null);
  const [notebookInsertRequest, setNotebookInsertRequest] = useState<NotebookInsertRequest | null>(null);
  const notebookInsertSeqRef = useRef(0);
  interface ActiveFigureDrag {
    figure: FigureSelectionDraft;
    previewSrc: string;
    clientX: number;
    clientY: number;
    overChatPanel: boolean;
    overChatTab: boolean;
    overChatEdge: boolean;
    overNotesPanel: boolean;
    overNotesTab: boolean;
    overNotesEdge: boolean;
    dropTarget: FigureDropTarget;
    indicatorRect: { top: number; left: number; width: number } | null;
  }
  const [figureDrag, setFigureDrag] = useState<ActiveFigureDrag | null>(null);
  const figureDragRef = useRef<ActiveFigureDrag | null>(null);
  figureDragRef.current = figureDrag;
  const chatTabRef = useRef<HTMLButtonElement>(null);
  const chatPanelRef = useRef<HTMLDivElement>(null);
  const notesTabRef = useRef<HTMLButtonElement>(null);
  const notesPanelRef = useRef<HTMLDivElement>(null);
  const edgeChatDropRef = useRef<HTMLDivElement>(null);
  const edgeNotesDropRef = useRef<HTMLDivElement>(null);
  const tabHoverTimerRef = useRef<number | null>(null);
  const tabHoverTargetRef = useRef<CompanionTab | null>(null);
  const [recentFormatHint, setRecentFormatHint] = useState<{
    annotationId: string;
    quote: string;
    color: AnnotationColor;
    top: number;
    left: number;
  } | null>(null);
  const formatHintTimerRef = useRef<number | null>(null);
  const [activeAnnotationId, setActiveAnnotationId] = useState<string | null>(null);
  const [annotationTool, setAnnotationTool] = useState<AnnotationTool>('select');
  const [activeAnnotationColor, setActiveAnnotationColor] = useState<AnnotationColor>('amber');
  const [annotationBarOpen, setAnnotationBarOpen] = useState<boolean>(() => {
    try {
      return localStorage.getItem('semagist_ann_bar_open_v1') !== 'false';
    } catch {
      return true;
    }
  });
  const toggleAnnotationBar = useCallback((next?: boolean) => {
    setAnnotationBarOpen((prev) => {
      const resolved = typeof next === 'boolean' ? next : !prev;
      try {
        localStorage.setItem('semagist_ann_bar_open_v1', String(resolved));
      } catch {
        /* Safe fallback when storage is disabled. */
      }
      if (!resolved) setAnnotationTool('select');
      return resolved;
    });
  }, []);

  const article = useRef<HTMLDivElement>(null);
  const source = useRef<HTMLDivElement>(null);
  const chat = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const activeRequest = useRef<AbortController | null>(null);
  const activeRunId = useRef<string | null>(null);
  const requestEpoch = useRef(0);
  const backButton = useRef<HTMLButtonElement>(null);
  const tocButton = useRef<HTMLButtonElement>(null);
  const tocCloseButton = useRef<HTMLButtonElement>(null);
  const wasContentsOpen = useRef(false);

  // Session-cancellation & reading-state persistence refs
  const annotationEpoch = useRef(0);
  const fontSizeRef = useRef(fontSize);
  fontSizeRef.current = fontSize;
  const activeSectionRef = useRef(activeSection);
  activeSectionRef.current = activeSection;
  const readingStateEnabledRef = useRef(false);
  const pendingRestoreRef = useRef<{
    paperKey: string;
    anchor: string;
    scrollRatio: number;
  } | null>(null);
  const restoredForPaperRef = useRef<string | null>(null);
  const dirtyReadingStateRef = useRef<SaveReadingStateInput | null>(null);
  const saveTimerRef = useRef<number | null>(null);
  const feedbackTimerRef = useRef<number | null>(null);
  const sourceTextRef = useRef('');

  const showSaveFeedback = useCallback((next: SaveFeedbackState) => {
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current);
      feedbackTimerRef.current = null;
    }
    setSaveFeedback(next);
    if (next.status === 'saved') {
      feedbackTimerRef.current = window.setTimeout(() => {
        feedbackTimerRef.current = null;
        setSaveFeedback({ status: 'idle' });
      }, 2400);
    }
  }, []);

  const flushReadingState = useCallback((useKeepalive: boolean) => {
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    const pending = dirtyReadingStateRef.current;
    if (!pending) return;
    dirtyReadingStateRef.current = null;
    void saveReadingState(pending, { keepalive: useKeepalive }).catch(() => {
      // Never emit unhandled promise rejections during close/navigation.
    });
  }, []);

  const scheduleReadingStateSave = useCallback(
    (overrides?: { fontSize?: number; anchor?: string }) => {
      if (!readingStateEnabledRef.current || !document) return;
      const scroller = article.current;
      const maxScroll = scroller ? Math.max(0, scroller.scrollHeight - scroller.clientHeight) : 0;
      const scrollRatio =
        scroller && maxScroll > 0
          ? Math.min(1, Math.max(0, scroller.scrollTop / maxScroll))
          : 0;

      dirtyReadingStateRef.current = {
        paper_key: paper.id,
        anchor: overrides?.anchor ?? activeSectionRef.current,
        scroll_ratio: scrollRatio,
        font_size: overrides?.fontSize ?? fontSizeRef.current,
      };

      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
      saveTimerRef.current = window.setTimeout(() => {
        saveTimerRef.current = null;
        flushReadingState(false);
      }, 800);
    },
    [document, flushReadingState, paper.id],
  );

  // Load reader HTML edition
  useEffect(() => {
    const controller = new AbortController();
    setDocument(null);
    setError('');
    setSelectedEvidence(null);
    setHighlighted(null);
    sourceTextRef.current = '';
    fetchReader(paper.id, controller.signal)
      .then(setDocument)
      .catch((cause) => {
        if (!controller.signal.aborted) {
          setError(cause instanceof Error ? cause.message : 'Could not load this HTML edition.');
        }
      });
    return () => controller.abort();
  }, [paper.id, reload]);

  // Load per-paper annotations & reading state with session cancellation
  useEffect(() => {
    const epoch = ++annotationEpoch.current;
    const controller = new AbortController();

    readingStateEnabledRef.current = false;
    pendingRestoreRef.current = null;
    restoredForPaperRef.current = null;
    setAnnotations([]);
    setResolvedAnnotations([]);
    setAnnotationsLoading(true);
    setAuthRequired(false);
    setNotesError('');
    setSelectionDraft(null);
    setFigureDraft(null);
    setPendingNote(null);
    setRecentFormatHint(null);
    setActiveAnnotationId(null);
    setSaveFeedback({ status: 'idle' });

    void (async () => {
      try {
        const [savedAnnotations, savedState] = await Promise.all([
          listAnnotations(paper.id, controller.signal),
          getReadingState(paper.id, controller.signal),
        ]);
        if (controller.signal.aborted || epoch !== annotationEpoch.current) return;
        setAnnotations(savedAnnotations);
        readingStateEnabledRef.current = true;
        if (savedState.updated_at) {
          const nextSize = clampFontSize(savedState.font_size);
          setFontSize(nextSize);
          pendingRestoreRef.current = {
            paperKey: paper.id,
            anchor: savedState.anchor,
            scrollRatio: savedState.scroll_ratio,
          };
        }
      } catch (cause) {
        if (controller.signal.aborted || epoch !== annotationEpoch.current) return;
        if (cause instanceof AnnotationAuthError) {
          setAuthRequired(true);
        } else {
          setNotesError(
            cause instanceof Error ? cause.message : 'Could not load saved notes for this paper.',
          );
        }
      } finally {
        if (!controller.signal.aborted && epoch === annotationEpoch.current) {
          setAnnotationsLoading(false);
        }
      }
    })();

    return () => {
      annotationEpoch.current += 1;
      controller.abort();
      flushReadingState(true);
    };
  }, [paper.id, flushReadingState]);

  // Restore saved reading position once the paper HTML has rendered into shadowRoot
  useEffect(() => {
    if (!document) return;
    const pending = pendingRestoreRef.current;
    if (!pending || pending.paperKey !== paper.id || restoredForPaperRef.current === paper.id) {
      return;
    }

    let innerFrame = 0;
    const outerFrame = window.requestAnimationFrame(() => {
      innerFrame = window.requestAnimationFrame(() => {
        if (restoredForPaperRef.current === paper.id) return;
        restoredForPaperRef.current = paper.id;
        pendingRestoreRef.current = null;

        const scroller = article.current;
        if (pending.scrollRatio > 0 && scroller) {
          const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
          if (maxScroll > 0) {
            scroller.scrollTop = Math.round(pending.scrollRatio * maxScroll);
            return;
          }
        }
        if (pending.anchor) {
          const target = source.current?.shadowRoot?.getElementById(pending.anchor);
          target?.scrollIntoView({ block: 'start', behavior: 'instant' });
        }
      });
    });

    return () => {
      window.cancelAnimationFrame(outerFrame);
      if (innerFrame) window.cancelAnimationFrame(innerFrame);
    };
  }, [document, paper.id]);

  // Flush reading state on pagehide / hidden tab and unmount
  useEffect(() => {
    const onPageHide = () => flushReadingState(true);
    const onVisibilityChange = () => {
      if (window.document.visibilityState === 'hidden') {
        flushReadingState(true);
      }
    };
    window.addEventListener('pagehide', onPageHide);
    window.document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      window.document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [flushReadingState]);

  useEffect(() => {
    if (!active) return;
    const previous = window.document.body.style.overflow;
    window.document.body.style.overflow = 'hidden';
    backButton.current?.focus();
    return () => {
      window.document.body.style.overflow = previous;
    };
  }, [active]);

  useEffect(() => () => {
      historyRequest.current?.abort();
      requestEpoch.current += 1;
      activeRequest.current?.abort();
      // Detach this view; the durable run can be resumed from history.
      // Only the explicit Stop action cancels work on the server.
      if (feedbackTimerRef.current !== null) {
        window.clearTimeout(feedbackTimerRef.current);
      }
      if (tabHoverTimerRef.current !== null) {
        window.clearTimeout(tabHoverTimerRef.current);
      }
  }, []);

  // Focus close button when mobile TOC opens and restore to Contents button when it closes.
  useEffect(() => {
    if (contentsOpen) {
      tocCloseButton.current?.focus();
    } else if (wasContentsOpen.current) {
      tocButton.current?.focus();
    }
    wasContentsOpen.current = contentsOpen;
  }, [contentsOpen]);

  // Close transient reader drawers/toolbars/previews on Escape before allowing App.tsx to close the Reader.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!active || event.key !== 'Escape') return;
      if (usageOpen) {
        event.preventDefault();
        setUsageOpen(false);
        return;
      }
      if (window.document.querySelector('.citation-popover')) return;
      if (deepResearchTooltipOpen) {
        event.preventDefault();
        event.stopImmediatePropagation();
        setDeepResearchTooltipOpen(false);
        return;
      }
      if (contentsOpen) {
        event.preventDefault();
        setContentsOpen(false);
        return;
      }
      if (recentFormatHint) {
        event.preventDefault();
        setRecentFormatHint(null);
        return;
      }
      if (figureDragRef.current) {
        event.preventDefault();
        if (tabHoverTimerRef.current !== null) {
          window.clearTimeout(tabHoverTimerRef.current);
          tabHoverTimerRef.current = null;
        }
        tabHoverTargetRef.current = null;
        setFigureDrag(null);
        return;
      }
      if (figureDraft) {
        event.preventDefault();
        setFigureDraft(null);
        return;
      }
      if (selectionDraft) {
        event.preventDefault();
        setSelectionDraft(null);
        clearShadowSelection(source.current?.shadowRoot ?? null);
        return;
      }
      if (pendingNote) {
        event.preventDefault();
        setPendingNote(null);
        return;
      }
      if (selectedEvidence) {
        event.preventDefault();
        setSelectedEvidence(null);
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [active, usageOpen, deepResearchTooltipOpen, contentsOpen, recentFormatHint, figureDraft, selectionDraft, pendingNote, selectedEvidence]);

  // Ctrl+Z undoes last annotation (highlight/underline/area/ink/note); Backspace/Delete removes selected item.
  const annotationsRef = useRef(annotations);
  annotationsRef.current = annotations;
  const activeAnnRef = useRef(activeAnnotationId);
  activeAnnRef.current = activeAnnotationId;
  useEffect(() => {
    if (!active) return;
    const isEditable = (target: EventTarget | null) => {
      if (!(target instanceof HTMLElement)) return false;
      const tag = target.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
    };
    const onAnnShortcut = (event: KeyboardEvent) => {
      const path = typeof event.composedPath === 'function' ? event.composedPath() : [];
      if (isEditable(event.target) || path.some((n) => isEditable(n))) return;
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === 'z') {
        const list = annotationsRef.current;
        if (list.length > 0) {
          event.preventDefault();
          void handleDeleteAnnotation(list[list.length - 1].annotation_id);
        }
        return;
      }
      if (event.key === 'Backspace' || event.key === 'Delete') {
        const targetId = activeAnnRef.current;
        if (targetId) {
          event.preventDefault();
          void handleDeleteAnnotation(targetId);
        }
      }
    };
    window.addEventListener('keydown', onAnnShortcut);
    return () => window.removeEventListener('keydown', onAnnShortcut);
  }, [active]);

  useEffect(() => {
    if (!document || !article.current) return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setActiveSection(entry.target.id);
            scheduleReadingStateSave({ anchor: entry.target.id });
          }
        }
      },
      { root: article.current, rootMargin: '-8% 0px -65% 0px' },
    );
    document.sections.forEach((section) => {
      const node = source.current?.shadowRoot?.getElementById(section.id);
      if (node) observer.observe(node);
    });
    return () => observer.disconnect();
  }, [document, scheduleReadingStateSave]);

  useEffect(() => {
    if (!chatNearBottom.current) return;
    chat.current?.scrollTo({
      top: chat.current.scrollHeight,
      behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
    });
  }, [turns, activeQuestion, activeImages.length, run?.step_progress?.length, run?.answer_blocks?.length, run?.streaming_text, revealTick, busy, assistantError]);

  const handleClose = useCallback(() => {
    flushReadingState(true);
    onClose();
  }, [flushReadingState, onClose]);

  const openCompanionTab = useCallback((tab: CompanionTab) => {
    setCompanionTab(tab);
    setMobileTab(tab);
    setRightCollapsed(false);
    if (focusMode === 'reading') setFocusMode('split');
  }, [focusMode]);

  const resolveShadowTarget = (id: string, fallbackSectionId?: string | null): HTMLElement | null => {
    const root = source.current?.shadowRoot;
    if (!root) return null;
    const altId = id.startsWith('pl-') ? id.slice(3) : `pl-${id}`;
    const direct = root.getElementById(id) || root.getElementById(altId);
    if (direct) return direct;
    if (fallbackSectionId) {
      const altSec = fallbackSectionId.startsWith('pl-') ? fallbackSectionId.slice(3) : `pl-${fallbackSectionId}`;
      return root.getElementById(fallbackSectionId) || root.getElementById(altSec);
    }
    return null;
  };

  const passageAnchorUrl = (item: Evidence): string | null => {
    if (item.source_url && /^https?:\/\//.test(item.source_url)) return item.source_url;
    if (item.locator?.xpath && /^https?:\/\//.test(item.locator.xpath)) return item.locator.xpath;
    if (item.source_type !== 'external' && item.source_type !== 'comparison' && item.source_type !== 'calculation' && paper.html_url && item.locator?.element_id) {
      const frag = item.locator.element_id.replace(/^pl-/, '');
      return `${paper.html_url.split('#')[0]}#${encodeURIComponent(frag)}`;
    }
    return null;
  };

  const jumpTo = (id: string, fallbackSectionId?: string | null) => {
    if (focusMode === 'conversation') setFocusMode('split');
    setMobileTab('read');
    setContentsOpen(false);
    // Let the mobile reading pane become visible before calculating the scroll.
    window.requestAnimationFrame(() => {
      const target = resolveShadowTarget(id, fallbackSectionId);
      target?.scrollIntoView({
        block: 'center',
        behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
      });
      setHighlighted(target?.id || id);
    });
  };

  const jumpToAnnotation = (annotationId: string) => {
    if (focusMode === 'conversation') setFocusMode('split');
    setActiveAnnotationId(annotationId);
    setMobileTab('read');
    setContentsOpen(false);
    window.requestAnimationFrame(() => {
      const target = findAnnotationMark(source.current?.shadowRoot ?? null, annotationId);
      target?.scrollIntoView({
        block: 'center',
        behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
      });
    });
  };

  useEffect(() => {
    if (!highlighted) return;
    const target = source.current?.shadowRoot?.getElementById(highlighted);
    target?.classList.add('pl-source-highlight');
    const timer = window.setTimeout(() => setHighlighted(null), 4000);
    return () => {
      target?.classList.remove('pl-source-highlight');
      clearTimeout(timer);
    };
  }, [highlighted]);

  const selectCitation = (id: string, evidence: Evidence[]) => {
    const found = evidence.find((item) => item.passage_id === id || item.parent_passage_id === id);
    if (!found) return;
    setSelectedEvidence(found);
    if (found.source_type === 'external' || found.source_type === 'comparison') {
      const url = passageAnchorUrl(found);
      if (url) window.open(url, '_blank', 'noopener,noreferrer');
      return;
    }
    if (found.source_type !== 'calculation' && (found.locator.element_id || found.section_id)) {
      jumpTo(found.locator.element_id || found.section_id!, found.section_id);
    }
  };

  const handleFontSizeChange = (delta: number) => {
    const next = clampFontSize(fontSize + delta);
    if (next === fontSize) return;
    setFontSize(next);
    scheduleReadingStateSave({ fontSize: next });
  };

  const handleToolbarFormat = async (
    kind: 'highlight' | 'bold' | 'underline',
    color: AnnotationColor,
    draftOverride?: SelectionDraft | null,
    options?: { suppressNoteHint?: boolean },
  ) => {
    const draft = draftOverride ?? selectionDraft;
    if (!draft || draft.tooLong || toolbarBusy) return;
    const epoch = annotationEpoch.current;
    const targetPaperKey = paper.id;

    setToolbarBusy(true);
    setNotesError('');
    setRecentFormatHint(null);
    showSaveFeedback({ status: 'saving' });

    try {
      const created = await createAnnotation({
        paper_key: targetPaperKey,
        kind,
        quote: draft.selector.quote,
        prefix: draft.selector.prefix,
        suffix: draft.selector.suffix,
        start_offset: draft.selector.start,
        end_offset: draft.selector.end,
        body: '',
        color,
      });
      if (epoch !== annotationEpoch.current) return;
      setAnnotations((prev) => [...prev, created]);
      setActiveAnnotationId(created.annotation_id);
      setSelectionDraft(null);
      clearShadowSelection(source.current?.shadowRoot ?? null);
      showSaveFeedback({ status: 'saved' });
      if (formatHintTimerRef.current !== null) {
        window.clearTimeout(formatHintTimerRef.current);
      }
      if (!options?.suppressNoteHint) {
        window.requestAnimationFrame(() => {
          if (epoch !== annotationEpoch.current) return;
          const root = source.current?.shadowRoot ?? null;
          const marks = root?.querySelectorAll(`mark.pl-ann[data-ann-id="${CSS.escape(created.annotation_id)}"]`);
          const lastMark = marks && marks.length > 0 ? marks[marks.length - 1] : null;
          const rect = lastMark ? lastMark.getBoundingClientRect() : draft.rect;
          const vw = typeof window !== 'undefined' ? window.innerWidth : 1280;
          const vh = typeof window !== 'undefined' ? window.innerHeight : 800;
          const fitsRight = rect.right + 124 < vw;
          const top = fitsRight
            ? Math.max(76, Math.min(vh - 44, rect.top + (rect.height - 26) / 2))
            : Math.max(76, Math.min(vh - 44, rect.bottom + 6));
          const left = fitsRight
            ? rect.right + 8
            : Math.max(12, Math.min(vw - 124, rect.right - 104));
          setRecentFormatHint({
            annotationId: created.annotation_id,
            quote: created.quote,
            color: created.color,
            top,
            left,
          });
          formatHintTimerRef.current = window.setTimeout(() => {
            setRecentFormatHint(null);
            formatHintTimerRef.current = null;
          }, 8000);
        });
      }
    } catch (cause) {
      if (epoch !== annotationEpoch.current) return;
      if (cause instanceof AnnotationAuthError) {
        setAuthRequired(true);
        openCompanionTab('notes');
      }
      const message =
        cause instanceof Error ? cause.message : 'Could not save your highlight. Please try again.';
      setNotesError(message);
      showSaveFeedback({ status: 'error', message });
    } finally {
      if (epoch === annotationEpoch.current) {
        setToolbarBusy(false);
      }
    }
  };

  const handleCreateSpatialAnnotation = async (payload: {
    kind: 'area' | 'ink';
    color: AnnotationColor;
    geometry_json: string;
    quote: string;
  }) => {
    const epoch = annotationEpoch.current;
    setNotesError('');
    setRecentFormatHint(null);
    showSaveFeedback({ status: 'saving' });
    try {
      const created = await createAnnotation({
        paper_key: paper.id,
        kind: payload.kind,
        quote: payload.quote,
        body: '',
        color: payload.color,
        geometry_json: payload.geometry_json,
      });
      if (epoch !== annotationEpoch.current) return;
      setAnnotations((prev) => [...prev, created]);
      setActiveAnnotationId(created.annotation_id);
      showSaveFeedback({ status: 'saved' });
    } catch (cause) {
      if (epoch !== annotationEpoch.current) return;
      if (cause instanceof AnnotationAuthError) {
        setAuthRequired(true);
        openCompanionTab('notes');
      }
      const message =
        cause instanceof Error ? cause.message : 'Could not save annotation. Please try again.';
      setNotesError(message);
      showSaveFeedback({ status: 'error', message });
    }
  };

  const handleUndoLastInk = () => {
    for (let i = annotations.length - 1; i >= 0; i -= 1) {
      if (annotations[i].kind === 'ink') {
        void handleDeleteAnnotation(annotations[i].annotation_id);
        return;
      }
    }
  };

  const dismissFloatingNoteControls = useCallback(() => {
    if (formatHintTimerRef.current !== null) {
      window.clearTimeout(formatHintTimerRef.current);
      formatHintTimerRef.current = null;
    }
    setRecentFormatHint(null);
    setFigureDraft(null);
  }, []);

  const pushHighlightIntoNotebook = (quoteText: string, color: AnnotationColor) => {
    const cleanQuote = quoteText.trim();
    if (!cleanQuote) return;
    setNotebookInsertRequest({
      id: ++notebookInsertSeqRef.current,
      quote: cleanQuote,
      color,
    });
    openCompanionTab('notes');
  };

  const handleFigureAddNote = useCallback(async (fig: FigureSelectionDraft, insertTarget?: FigureDropTarget) => {
    setFigureDraft(null);
    let imageUrl = fig.imageUrl;
    if (!imageUrl && fig.svgMarkup) {
      imageUrl = await rasterizeSvgToPngDataUrl(fig.svgMarkup);
    }
    setNotebookInsertRequest({
      id: ++notebookInsertSeqRef.current,
      quote: fig.caption,
      caption: fig.caption,
      imageUrl: imageUrl || undefined,
      color: activeAnnotationColor,
      insertTarget,
    });
    openCompanionTab('notes');
  }, [activeAnnotationColor, openCompanionTab]);

  const handleFigureAskAgent = useCallback((fig: FigureSelectionDraft) => {
    setFigureDraft(null);
    openCompanionTab('chat');
    if (chatExhaustedRef.current && editingIndex === null) {
      setAssistantError(t('reader.limitPlaceholder'));
      return;
    }
    void attachPaperFigure(fig);
    window.requestAnimationFrame(() => composerRef.current?.focus({ preventScroll: true }));
  }, [attachPaperFigure, editingIndex, openCompanionTab, t]);

  const clearTabHoverTimer = useCallback(() => {
    if (tabHoverTimerRef.current !== null) {
      window.clearTimeout(tabHoverTimerRef.current);
      tabHoverTimerRef.current = null;
    }
    tabHoverTargetRef.current = null;
  }, []);

  const evaluateFigureDrop = useCallback((clientX: number, clientY: number) => {
    const pointInRect = (rect?: DOMRect | null) =>
      Boolean(rect && rect.width > 0 && rect.height > 0 && clientX >= rect.left && clientX <= rect.right && clientY >= rect.top && clientY <= rect.bottom);

    const overChatTab = pointInRect(chatTabRef.current?.getBoundingClientRect());
    const overChatPanel = pointInRect(chatPanelRef.current?.getBoundingClientRect());
    const overChatEdge = pointInRect(edgeChatDropRef.current?.getBoundingClientRect());
    const overNotesTab = pointInRect(notesTabRef.current?.getBoundingClientRect());
    const panelEl = notesPanelRef.current;
    const overNotesPanel = pointInRect(panelEl?.getBoundingClientRect());
    const overNotesEdge = pointInRect(edgeNotesDropRef.current?.getBoundingClientRect());

    let dropTarget: FigureDropTarget = { mode: 'end' };
    let indicatorRect: { top: number; left: number; width: number } | null = null;

    if (overNotesPanel && panelEl) {
      const scrollEl = panelEl.querySelector<HTMLElement>('.pl-notes-scroll');
      if (scrollEl) {
        const scrollRect = scrollEl.getBoundingClientRect();
        if (clientY < scrollRect.top + 44) {
          scrollEl.scrollTop = Math.max(0, scrollEl.scrollTop - 16);
        } else if (clientY > scrollRect.bottom - 44) {
          scrollEl.scrollTop = Math.min(scrollEl.scrollHeight, scrollEl.scrollTop + 16);
        }

        const blocksList = panelEl.querySelector<HTMLElement>('.pl-nb-blocks');
        const blockEls = blocksList
          ? [...blocksList.querySelectorAll<HTMLElement>('[data-block-id]')]
          : [];

        if (blockEls.length > 0) {
          const listRect = (blocksList ?? scrollEl).getBoundingClientRect();
          const left = listRect.left;
          const width = Math.max(120, listRect.width);
          let rawTop: number | null = null;

          for (let i = 0; i < blockEls.length; i += 1) {
            const el = blockEls[i];
            const rect = el.getBoundingClientRect();
            const mid = rect.top + rect.height / 2;
            const blockId = el.getAttribute('data-block-id');
            if (clientY < mid) {
              if (i === 0) {
                dropTarget = { mode: 'before', blockId };
                rawTop = rect.top - 1;
              } else {
                const prevId = blockEls[i - 1].getAttribute('data-block-id');
                const prevRect = blockEls[i - 1].getBoundingClientRect();
                dropTarget = { mode: 'after', blockId: prevId };
                rawTop = (prevRect.bottom + rect.top) / 2;
              }
              break;
            }
          }

          if (rawTop === null) {
            const lastEl = blockEls[blockEls.length - 1];
            const lastRect = lastEl.getBoundingClientRect();
            dropTarget = { mode: 'end', blockId: lastEl.getAttribute('data-block-id') };
            rawTop = lastEl.classList.contains('is-trailing-paragraph')
              ? Math.min(lastRect.top + 10, scrollRect.bottom - 12)
              : lastRect.bottom + 2;
          }

          const clampedTop = Math.max(scrollRect.top + 4, Math.min(scrollRect.bottom - 6, rawTop));
          indicatorRect = { top: clampedTop, left, width };
        }
      }
    }

    return {
      overChatPanel,
      overChatTab,
      overChatEdge,
      overNotesPanel,
      overNotesTab,
      overNotesEdge,
      dropTarget,
      indicatorRect,
    };
  }, []);

  const handleFigureDragStart = useCallback(
    ({ figure, clientX, clientY }: { figure: FigureSelectionDraft; clientX: number; clientY: number }) => {
      const previewSrc =
        figure.imageUrl ||
        (figure.svgMarkup ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(figure.svgMarkup)}` : '');
      const evalResult = evaluateFigureDrop(clientX, clientY);
      setFigureDrag({
        figure,
        previewSrc,
        clientX,
        clientY,
        ...evalResult,
      });
    },
    [evaluateFigureDrop],
  );

  const handleFigureDragMove = useCallback(
    ({ clientX, clientY }: { clientX: number; clientY: number }) => {
      const current = figureDragRef.current;
      if (!current) return;
      const evalResult = evaluateFigureDrop(clientX, clientY);
      const hoverTabTarget: CompanionTab | null =
        evalResult.overNotesTab && companionTab !== 'notes'
          ? 'notes'
          : evalResult.overChatTab && companionTab !== 'chat'
            ? 'chat'
            : null;
      if (hoverTabTarget) {
        if (tabHoverTargetRef.current !== hoverTabTarget) {
          clearTabHoverTimer();
          tabHoverTargetRef.current = hoverTabTarget;
          tabHoverTimerRef.current = window.setTimeout(() => {
            tabHoverTimerRef.current = null;
            tabHoverTargetRef.current = null;
            openCompanionTab(hoverTabTarget);
          }, 220);
        }
      } else {
        clearTabHoverTimer();
      }
      setFigureDrag((prev) =>
        prev
          ? {
              ...prev,
              clientX,
              clientY,
              ...evalResult,
            }
          : null,
      );
    },
    [clearTabHoverTimer, companionTab, evaluateFigureDrop, openCompanionTab],
  );

  const handleFigureDragEnd = useCallback(
    ({ cancelled, clientX, clientY }: { cancelled: boolean; clientX: number; clientY: number }) => {
      clearTabHoverTimer();
      const current = figureDragRef.current;
      figureDragRef.current = null;
      setFigureDrag(null);
      if (cancelled || !current) return;
      const finalEval = evaluateFigureDrop(clientX, clientY);
      if (finalEval.overChatPanel || finalEval.overChatTab || finalEval.overChatEdge) {
        handleFigureAskAgent(current.figure);
      } else if (finalEval.overNotesPanel || finalEval.overNotesTab || finalEval.overNotesEdge) {
        void handleFigureAddNote(current.figure, finalEval.dropTarget);
      }
    },
    [clearTabHoverTimer, evaluateFigureDrop, handleFigureAddNote, handleFigureAskAgent],
  );

  const handleSelectionChange = (draft: SelectionDraft | null) => {
    if (draft && !draft.tooLong && draft.inputMode !== 'touch') {
      dismissFloatingNoteControls();
      if (annotationTool === 'highlight' || annotationTool === 'underline') {
        void handleToolbarFormat(annotationTool, activeAnnotationColor, draft);
        return;
      }
      if (annotationTool === 'note') {
        setSelectionDraft(null);
        clearShadowSelection(source.current?.shadowRoot ?? null);
        pushHighlightIntoNotebook(draft.readableQuote || draft.selector.quote, activeAnnotationColor);
        if (!authRequired) {
          void handleToolbarFormat('highlight', activeAnnotationColor, draft, { suppressNoteHint: true });
        }
        return;
      }
    }
    if (draft && !draft.tooLong) {
      dismissFloatingNoteControls();
    }
    setSelectionDraft(draft);
  };

  const handleToolbarAttachNote = () => {
    if (!selectionDraft || selectionDraft.tooLong) return;
    const draftSnapshot = selectionDraft;
    setSelectionDraft(null);
    clearShadowSelection(source.current?.shadowRoot ?? null);
    pushHighlightIntoNotebook(draftSnapshot.readableQuote || draftSnapshot.selector.quote, activeAnnotationColor);
    if (!authRequired) {
      void handleToolbarFormat('highlight', activeAnnotationColor, draftSnapshot, { suppressNoteHint: true });
    }
  };

  const handleCreateNote = async (
    body: string,
    color: AnnotationColor,
    pending: PendingNoteDraft,
  ): Promise<boolean> => {
    const epoch = annotationEpoch.current;
    const targetPaperKey = paper.id;
    setNotesError('');
    setRecentFormatHint(null);
    showSaveFeedback({ status: 'saving' });

    try {
      const selector = pending.mode === 'inline' ? pending.draft?.selector : undefined;
      const created = await createAnnotation(
        pending.mode === 'spatial' && pending.geometry_json
          ? {
              paper_key: targetPaperKey,
              kind: 'area',
              quote: pending.quote ?? '',
              prefix: '',
              suffix: '',
              body,
              color,
              geometry_json: pending.geometry_json,
            }
          : {
              paper_key: targetPaperKey,
              kind: 'note',
              quote: selector?.quote ?? '',
              prefix: selector?.prefix ?? '',
              suffix: selector?.suffix ?? '',
              start_offset: selector?.start ?? null,
              end_offset: selector?.end ?? null,
              body,
              color,
            },
      );
      if (epoch !== annotationEpoch.current) return false;
      setAnnotations((prev) => [...prev, created]);
      setActiveAnnotationId(created.annotation_id);
      setPendingNote(null);
      showSaveFeedback({ status: 'saved' });
      return true;
    } catch (cause) {
      if (epoch !== annotationEpoch.current) return false;
      if (cause instanceof AnnotationAuthError) {
        setAuthRequired(true);
      }
      const message =
        cause instanceof Error ? cause.message : 'Could not save your note. Please try again.';
      setNotesError(message);
      showSaveFeedback({ status: 'error', message });
      return false;
    }
  };

  const handleUpdateAnnotation = async (
    annotationId: string,
    patch: { body?: string; color?: AnnotationColor },
  ): Promise<boolean> => {
    const epoch = annotationEpoch.current;
    setNotesError('');
    setRecentFormatHint(null);
    showSaveFeedback({ status: 'saving' });

    try {
      const updated = await updateAnnotation(annotationId, patch);
      if (epoch !== annotationEpoch.current) return false;
      setAnnotations((prev) =>
        prev.map((item) => (item.annotation_id === annotationId ? updated : item)),
      );
      showSaveFeedback({ status: 'saved' });
      return true;
    } catch (cause) {
      if (epoch !== annotationEpoch.current) return false;
      if (cause instanceof AnnotationAuthError) {
        setAuthRequired(true);
      }
      const message =
        cause instanceof Error ? cause.message : 'Could not update this note. Please try again.';
      setNotesError(message);
      showSaveFeedback({ status: 'error', message });
      return false;
    }
  };

  const handleDeleteAnnotation = async (annotationId: string): Promise<void> => {
    const epoch = annotationEpoch.current;
    setNotesError('');
    setRecentFormatHint(null);
    showSaveFeedback({ status: 'saving' });

    try {
      await deleteAnnotation(annotationId);
      if (epoch !== annotationEpoch.current) return;
      setAnnotations((prev) => prev.filter((item) => item.annotation_id !== annotationId));
      setActiveAnnotationId((prev) => (prev === annotationId ? null : prev));
      setRecentFormatHint((prev) => (prev?.annotationId === annotationId ? null : prev));
      showSaveFeedback({ status: 'saved' });
    } catch (cause) {
      if (epoch !== annotationEpoch.current) return;
      if (cause instanceof AnnotationAuthError) {
        setAuthRequired(true);
      }
      const message =
        cause instanceof Error ? cause.message : 'Could not delete this item. Please try again.';
      setNotesError(message);
      showSaveFeedback({ status: 'error', message });
    }
  };

  const displayedAnnotations = useMemo(() => {
    if (resolvedAnnotations.length === annotations.length) {
      return resolvedAnnotations;
    }
    if (sourceTextRef.current) {
      return resolveAnnotations(annotations, sourceTextRef.current);
    }
    return annotations.map((ann) => ({
      ...ann,
      resolvedStart: ann.start_offset,
      resolvedEnd: ann.end_offset,
      anchored: true,
    }));
  }, [annotations, resolvedAnnotations]);

  const latestTurn = turns[turns.length - 1];
  const latestStatus: string | undefined = latestTurn?.result.status;
  const awaitingClarification = latestStatus === 'needs_clarification' && !busy;
  const chatExhausted = Boolean(run?.chat_exhausted || latestTurn?.result.chat_exhausted);
  chatExhaustedRef.current = chatExhausted;

  const syncChatUrl = (id: string | null) => {
    if (!activeRef.current) return;
    const url = new URL(window.location.href);
    if (id) url.searchParams.set('chat', id); else url.searchParams.delete('chat');
    window.history.replaceState(null, '', url.pathname + url.search + url.hash);
  };

  const refreshHistory = async (signal: AbortSignal) => {
    try {
      const items = await fetchConversations(signal);
      if (!signal.aborted) { setConversations(items); setHistoryError(''); }
    } catch (cause) {
      if (!signal.aborted) setHistoryError(cause instanceof Error ? cause.message : 'Conversation history unavailable.');
    }
  };

  const restoreDraft = (id: string | null, restoredTurns: Turn[] = [], clear = false) => {
    const next = clear ? {scope: draftScope(id), question: '', editRunId: null} : readDraft(draftScope(id));
    const index = next.editRunId ? restoredTurns.findIndex(turn => turn.result.run_id === next.editRunId) : -1;
    setDraft({...next, editRunId: index >= 0 ? next.editRunId : null});
    setEditingIndex(index >= 0 ? index : null);
  };

  const watchResearch = async (initial: ResearchRun, controller: AbortController, epoch: number) => {
    let result = initial;
    let steps = initial.step_progress || [];
    const accept = () => !controller.signal.aborted && epoch === requestEpoch.current;
    if (!isTerminalRunStatus(result.status)) {
      try {
        result = await streamResearch(result.run_id, controller.signal, step => {
          if (!accept()) return;
          steps = recordResearchStep(steps, step);
          const stepProgress = steps;
          setRun(previous => previous ? {...previous, step_progress: stepProgress} : previous);
        }, (index, block, evidence) => {
          if (!accept()) return;
          setRun(previous => {
            if (!previous) return previous;
            const blocks = [...(previous.answer_blocks || [])];
            blocks[index] = block;
            return {...previous, answer_blocks: blocks, evidence: mergeStreamedEvidence(previous.evidence || [], evidence)};
          });
        }, (_delta, text) => {
          if (!accept()) return;
          setRun(previous => previous ? {...previous, streaming_text: text} : previous);
        }, (evidence) => {
          if (!accept()) return;
          setRun(previous => previous ? {...previous, evidence: mergeStreamedEvidence(previous.evidence || [], evidence)} : previous);
        });
        if (accept()) setRun(result);
      } catch { controller.signal.throwIfAborted(); }
    }
    while (!isTerminalRunStatus(result.status)) {
      await new Promise<void>((resolve, reject) => {
        const onAbort = () => { clearTimeout(timer); reject(new DOMException('Aborted', 'AbortError')); };
        const timer = window.setTimeout(() => { controller.signal.removeEventListener('abort', onAbort); resolve(); }, 900);
        controller.signal.addEventListener('abort', onAbort, {once: true});
      });
      controller.signal.throwIfAborted();
      result = await fetchRun(result.run_id, controller.signal);
      if (!accept()) return result;
      setRun(result);
    }
    return {...result, step_progress: result.step_progress ?? steps};
  };

  const restoreConversation = async (id: string) => {
    if (busyRef.current || currentChat.current === id) return;
    historyRequest.current?.abort();
    const controller = new AbortController();
    historyRequest.current = controller;
    const epoch = ++requestEpoch.current;
    setHistoryLoading(true); setHistoryError(''); setAssistantError('');
    try {
      const detail = await fetchConversation(id, controller.signal);
      if (controller.signal.aborted || epoch !== requestEpoch.current) return;
      const canonicalId = detail.canonical_url.match(/(?:abs|html)\/([^?#]+)/)?.[1];
      if (canonicalId && canonicalId !== paper.id) throw new Error('This conversation belongs to another paper. Open it from your conversation history.');
      const restored = conversationTurns(detail);
      liveDeepRunIdsRef.current.clear();
      setTurns(restored.filter(turn => isTerminalRunStatus(turn.result.status)));
      setDeepResearch(Boolean(restored[restored.length-1]?.result.deep_research));
      imagePreparationEpoch.current+=1; setImages([]);
      setChatId(id); currentChat.current = id; syncChatUrl(id);
      const lastAttachments = [...detail.messages].reverse().find(message => message.role === 'assistant')
        ?.researchOptions?.comparison_paper_ids;
      setAttachedPapers(lastAttachments || []);
      restoreDraft(id, restored);
      setRun(restored[restored.length - 1]?.result || null); setSelectedEvidence(null);
      chatNearBottom.current = true;
      if (detail.active_run_id) {
        const pending = restored.find(turn => turn.result.run_id === detail.active_run_id);
        setBusy(true); setActiveQuestion(pending?.question || 'Research in progress'); setActiveImages(pending?.images || []);
        activeRequest.current = controller; activeRunId.current = detail.active_run_id;
        const initial = await fetchRun(detail.active_run_id, controller.signal);
        setRun(initial);
        const result = await watchResearch(initial, controller, epoch);
        if (controller.signal.aborted || epoch !== requestEpoch.current) return;
        setTurns(previous => [...previous, {question: pending?.question || 'Research in progress', result, images: pending?.images}]);
        setRun(result); setActiveQuestion(''); setActiveImages([]); setBusy(false); activeRunId.current = null;
      }
      openCompanionTab('chat');
    } catch (cause) {
      if (!controller.signal.aborted && epoch === requestEpoch.current) {
        if ((cause as { status?: number } | null)?.status === 404) {
          setConversations(previous => previous.filter(item => item.chat_id !== id));
          if (new URLSearchParams(window.location.search).get('chat') === id) syncChatUrl(null);
        }
        setHistoryError(cause instanceof Error ? cause.message : 'Could not restore this conversation.');
        setBusy(false); setActiveQuestion(''); setActiveImages([]); activeRunId.current = null;
      }
    } finally { if (!controller.signal.aborted) setHistoryLoading(false); }
  };

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void refreshHistory(controller.signal);
    return () => controller.abort();
  }, [paper.id, active]);

  useEffect(() => {
    const onChatDeleted = (event: Event) => {
      const deletedId = (event as CustomEvent<{ chatId?: string }>).detail?.chatId;
      if (!deletedId) return;
      setConversations(previous => previous.filter(item => item.chat_id !== deletedId));
      try {
        sessionStorage.removeItem(`semagist_question_v1:${ownerId || 'session'}:${paper.id}:${deletedId}`);
      } catch { /* Storage cleanup remains best-effort when restricted. */ }
      if (currentChat.current === deletedId) {
        historyRequest.current?.abort();
        requestEpoch.current += 1;
        setChatId(null);
        currentChat.current = null;
        if (activeRef.current) syncChatUrl(null);
        else {
          const url = new URL(window.location.href);
          if (url.searchParams.get('chat') === deletedId) {
            url.searchParams.delete('chat');
            window.history.replaceState(null, '', url.pathname + url.search + url.hash);
          }
        }
        setDraft({ scope: `semagist_question_v1:${ownerId || 'session'}:${paper.id}:new`, question: '', editRunId: null });
        setAttachedPapers([]);
        liveDeepRunIdsRef.current.clear();
        setTurns([]);
        setRun(null);
        setAssistantError('');
        imagePreparationEpoch.current += 1;
        setImages([]);
        setActiveImages([]);
        setDeepResearch(false);
        setHistoryLoading(false);
        setHistoryError('');
        setEditingIndex(null);
        setSelectedEvidence(null);
      }
    };
    window.addEventListener('semagist-chat-deleted', onChatDeleted);
    return () => window.removeEventListener('semagist-chat-deleted', onChatDeleted);
  }, [ownerId, paper.id]);

  useEffect(() => {
    if (!active) return;
    const restoreFromUrl = () => {
      const id = new URLSearchParams(window.location.search).get('chat');
      if (id && id !== currentChat.current) void restoreConversation(id);
      if (!id && currentChat.current && new URLSearchParams(window.location.search).get('paper') === paper.id) syncChatUrl(currentChat.current);
    };
    restoreFromUrl();
    window.addEventListener('popstate', restoreFromUrl);
    window.addEventListener('semagist-conversation', restoreFromUrl);
    return () => {
      window.removeEventListener('popstate', restoreFromUrl);
      window.removeEventListener('semagist-conversation', restoreFromUrl);
    };
  }, [active, paper.id]);

  const newConversation = () => {
    if (busyRef.current) return;
    historyRequest.current?.abort(); requestEpoch.current += 1;
    setChatId(null); currentChat.current = null; syncChatUrl(null);
    restoreDraft(null, [], true);
    setAttachedPapers([]);
    liveDeepRunIdsRef.current.clear();
    setTurns([]); setRun(null); setAssistantError(''); imagePreparationEpoch.current+=1; setImages([]); setActiveImages([]); setDeepResearch(false);
    setHistoryLoading(false); setHistoryError(''); setEditingIndex(null); setSelectedEvidence(null);
    openCompanionTab('chat'); window.requestAnimationFrame(() => composerRef.current?.focus());
  };

  const isCreditAlert = (msg?: string | null) =>
    Boolean(
      msg &&
        /credit|quota|hết credit|nạp thêm|hạn mức|token limit|épuisés|guthaben|积分|créditos|reconcile/i.test(msg),
    );

  const openCreditTopUp = () => {
    setUsageInitialAction('plans');
    setUsageOpen(true);
  };

  const handleRunVote = async (runId: string, vote: 'like' | 'dislike') => {
    if (!runId || runId === 'pending') return;
    const current = turns.find((item) => item.result.run_id === runId)?.result.user_feedback ?? null;
    const nextVote: 'like' | 'dislike' | null = current === vote ? null : vote;
    setAssistantError('');
    setTurns((prev) =>
      prev.map((item) =>
        item.result.run_id === runId
          ? { ...item, result: { ...item.result, user_feedback: nextVote } }
          : item,
      ),
    );
    try {
      const saved = await submitRunFeedback(runId, nextVote);
      setTurns((prev) =>
        prev.map((item) =>
          item.result.run_id === runId
            ? { ...item, result: { ...item.result, user_feedback: saved.vote ?? null } }
            : item,
        ),
      );
    } catch (cause) {
      setTurns((prev) =>
        prev.map((item) =>
          item.result.run_id === runId
            ? { ...item, result: { ...item.result, user_feedback: current } }
            : item,
        ),
      );
      setAssistantError(cause instanceof Error ? cause.message : 'Unable to save feedback. Please retry.');
    }
  };

  const ask = async (value: string, branchIndex: number | null = editingIndex) => {
    if (!document || busyRef.current || (chatExhausted && branchIndex === null)) return;
    if (imagePrepPromiseRef.current) {
      await imagePrepPromiseRef.current;
    }
    const previousPreparedImages = imagesRef.current;
    const sentImages = previousPreparedImages.map(image=>({name:image.name,data_url:image.dataUrl}));
    const requestImages = sentImages.length ? sentImages : branchIndex !== null && editingIndex !== branchIndex ? turns[branchIndex]?.images || [] : [];
    const fallbackPrompt = requestImages.length > 0 ? t('reader.defaultImagePrompt') : '';
    const clean = value.trim() || fallbackPrompt;
    if (!clean) return;
    const epoch = ++requestEpoch.current;
    const controller = new AbortController();
    historyRequest.current?.abort(); activeRequest.current?.abort(); activeRequest.current = controller;
    busyRef.current = true;
    imagePreparationEpoch.current += 1;
    imagesRef.current = [];
    setImages([]);
    setBusy(true); setAssistantError(''); setRun(null); setActiveQuestion(clean); setActiveImages(requestImages);
    setQuestion(''); setEditingIndex(null); chatNearBottom.current = true;
    openCompanionTab('chat');
    let branched = false;
    try {
      let targetChatId = chatId;
      if (branchIndex !== null && chatId && turns[branchIndex]) {
        const branch = await branchConversation(chatId, turns[branchIndex].result.run_id, controller.signal);
        if (controller.signal.aborted || epoch !== requestEpoch.current) return;
        branched = true;
        targetChatId = branch.chat_id;
        setChatId(targetChatId); currentChat.current = targetChatId; syncChatUrl(targetChatId);
        restoreDraft(targetChatId, [], true);
        const branchDetail = await fetchConversation(targetChatId, controller.signal);
        if (controller.signal.aborted || epoch !== requestEpoch.current) return;
        setTurns(conversationTurns(branchDetail));
      }
      const useDeepResearch = deepResearch;
      const initial = await startResearch(document, clean, targetChatId, controller.signal, attachedPapers, useDeepResearch, requestImages);
      if (controller.signal.aborted || epoch !== requestEpoch.current) return;
      if (useDeepResearch && initial.run_id) liveDeepRunIdsRef.current.add(initial.run_id);
      activeRunId.current = initial.run_id; setRun(initial);
      if (initial.chat_id) {
        if (initial.chat_id !== targetChatId) restoreDraft(initial.chat_id, [], true);
        setChatId(initial.chat_id); currentChat.current = initial.chat_id; syncChatUrl(initial.chat_id);
      }
      const result = await watchResearch(initial, controller, epoch);
      if (controller.signal.aborted || epoch !== requestEpoch.current) return;
      setTurns(previous => [...previous, {question: clean, result, images:requestImages}]); setRun(result); setActiveQuestion(''); setActiveImages([]);
      void refreshHistory(controller.signal);
      refreshWallet();
      if (result.status === 'needs_clarification' && !result.chat_exhausted) {
        window.requestAnimationFrame(() => composerRef.current?.focus({preventScroll: true}));
      }
    } catch (cause) {
      if (!controller.signal.aborted && epoch === requestEpoch.current) {
        setAssistantError(cause instanceof Error ? cause.message : 'The research assistant is unavailable. Please retry.');
        setQuestion(clean); setActiveQuestion(''); setActiveImages([]);
        if (previousPreparedImages.length) setImages(previousPreparedImages);
        if (!branched && branchIndex !== null && turns[branchIndex]) {
          setEditingIndex(branchIndex);
          setDraft(previous => ({...previous, editRunId: turns[branchIndex].result.run_id}));
        }
        // A transport failure is not a user cancellation. Keep the durable
        // run available for restoration instead of stopping its research.
      }
    } finally {
      if (!controller.signal.aborted && epoch === requestEpoch.current) { setBusy(false); activeRunId.current = null; }
    }
  };

  const stop = async () => {
    const epoch = ++requestEpoch.current;
    const id = activeRunId.current;
    const pendingQuestion = activeQuestion;
    const pendingImages = activeImages;
    activeRequest.current?.abort(); activeRequest.current = null; activeRunId.current = null;
    busyRef.current = false;
    setBusy(false); setHistoryLoading(false); setRun(null); setActiveQuestion(''); setActiveImages([]);
    if (id) {
      try {
        const result = await cancelResearch(id);
        if (epoch === requestEpoch.current) {
          setTurns(previous => [...previous, {question: pendingQuestion, result, images: pendingImages}]);
          setAssistantError('Response stopped.');
        }
      } catch { if (epoch === requestEpoch.current) setAssistantError('Could not confirm cancellation. Check the connection before asking again.'); }
    } else {
      setQuestion(pendingQuestion);
      if (pendingImages.length) {
        setImages(pendingImages.map(image => ({id: crypto.randomUUID(), name: image.name, type: 'image/jpeg', size: 0, dataUrl: image.data_url})));
      }
      setAssistantError('Request stopped.');
    }
  };

  const copyResponse = async (turn: Turn) => {
    try {
      const cleaned = (turn.result.answer_blocks || [])
        .map((block, idx) => (idx === 0 ? cleanMarkdownContent(block.text) : block.text))
        .filter(Boolean)
        .join('\n\n');
      await navigator.clipboard.writeText(cleaned);
      setCopiedRun(turn.result.run_id);
    } catch { setAssistantError('Clipboard unavailable. Select the response text to copy it.'); }
  };

  const visibleTurns = busy && activeQuestion
    ? [...turns, {question: activeQuestion, images: activeImages, result: run || {run_id: 'pending', status: 'running' as const, answer_blocks: [], evidence: []}}]
    : turns;
  const paperConversations = conversations.filter(item => item.arxiv_id === paper.id.replace(/v\d+$/, '') || item.canonical_url.endsWith('/' + paper.id));
  const comparisonPapers = [...new Map(conversations.filter(item => !paperConversations.includes(item)).map(item => [item.paper_id, {paper_id: item.paper_id, title: item.paper_title}])).values()];

  const dragPanel = useRef<{side: 'left' | 'right'; x: number; width: number; moved: boolean} | null>(null);
  const resize = (side: 'left' | 'right', delta: number) => setPanelWidths(previous => ({...previous,
    [side]: clampPanelWidth(side, previous[side] + delta, (side === 'left' ? rightCollapsed : leftCollapsed) ? 0 : previous[side === 'left' ? 'right' : 'left']),
  }));
  const separator = (side: 'left' | 'right') => {
    const isCollapsed = side === 'left' ? leftCollapsed : rightCollapsed;
    const collapseThreshold = side === 'left' ? 110 : 190;
    return (
      <div
        className={`pl-panel-resize pl-resize-${side} ${isCollapsed ? 'is-collapsed' : ''}`}
        role="separator"
        aria-label={`Resize ${side === 'left' ? 'navigation' : 'assistant'} panel`}
        aria-orientation="vertical"
        aria-valuemin={side === 'left' ? 184 : 320}
        aria-valuemax={side === 'left' ? 360 : 760}
        aria-valuenow={isCollapsed ? 0 : panelWidths[side]}
        tabIndex={0}
        title={isCollapsed ? (side === 'left' ? t('reader.showLeft') : t('reader.showRight')) : 'Drag to resize or collapse'}
        onDoubleClick={() => {
          if (side === 'left') setLeftCollapsed(v => !v);
          else {
            setRightCollapsed(v => !v);
            if (focusMode === 'reading') setFocusMode('split');
          }
        }}
        onKeyDown={event => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            if (side === 'left') setLeftCollapsed(v => !v);
            else setRightCollapsed(v => !v);
            return;
          }
          if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
            event.preventDefault();
            if (isCollapsed) {
              if (side === 'left') setLeftCollapsed(false);
              else setRightCollapsed(false);
            }
            resize(side, (event.key === 'ArrowRight' ? 16 : -16) * (side === 'right' ? -1 : 1));
          }
        }}
        onPointerDown={event => {
          event.currentTarget.setPointerCapture(event.pointerId);
          dragPanel.current = {
            side,
            x: event.clientX,
            width: isCollapsed ? 0 : panelWidths[side],
            moved: false,
          };
        }}
        onPointerMove={event => {
          const drag = dragPanel.current;
          if (!drag || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
          const delta = (event.clientX - drag.x) * (side === 'right' ? -1 : 1);
          if (Math.abs(delta) > 3) drag.moved = true;
          const rawWidth = drag.width + delta;
          if (rawWidth < collapseThreshold) {
            if (side === 'left') setLeftCollapsed(true);
            return;
          }
          if (side === 'left') setLeftCollapsed(false);
          else {
            setRightCollapsed(false);
            if (focusMode === 'reading') setFocusMode('split');
          }
          setPanelWidths(previous => ({
            ...previous,
            [side]: clampPanelWidth(side, rawWidth, (side === 'left' ? rightCollapsed : leftCollapsed) ? 0 : previous[side === 'left' ? 'right' : 'left']),
          }));
        }}
        onPointerUp={event => {
          const drag = dragPanel.current;
          dragPanel.current = null;
          if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
          if (drag && !drag.moved && isCollapsed) {
            if (side === 'left') setLeftCollapsed(false);
            else {
              setRightCollapsed(false);
              if (focusMode === 'reading') setFocusMode('split');
            }
          }
        }}
        onPointerCancel={() => { dragPanel.current = null; }}
      />
    );
  };


  return (
    <div
      className={`pl-reader pl-focus-${focusMode} ${leftCollapsed ? 'pl-left-collapsed' : ''} ${rightCollapsed ? 'pl-right-collapsed' : ''} ${figureDrag ? 'is-dragging-figure' : ''}`}
      data-testid="reader"
      style={{'--pl-left-width': `${panelWidths.left}px`, '--pl-right-width': `${panelWidths.right}px`} as CSSProperties}
    >
      <header className="pl-reader-bar">
        <button ref={backButton} type="button" className="pl-reader-back" aria-label={t('reader.discover')} onClick={handleClose}>
          <ArrowLeft size={18} aria-hidden="true" />
          <span>{t('reader.discover')}</span>
        </button>
        <div className="pl-reader-current">
          <span className="pl-eyebrow">{t('reader.eyebrow')}</span>
          <strong title={paper.title}>{paper.title}</strong>
          <span className="pl-reader-paper-meta">
            arXiv:{paper.id.replace(/v\d+$/, '')} · {paper.id.match(/v\d+$/)?.[0] || 'v1'}
            {paper.primary_category ? ` · ${paper.primary_category}` : ''}
            {document
              ? ` · ${
                  document.cache_status === 'live'
                    ? t('catalog.fromArxiv')
                    : document.cache_status === 'stale'
                      ? t('catalog.cachedCopy')
                      : t('catalog.savedCopy')
                } (${new Date(document.fetched_at).toLocaleDateString()})`
              : ''}
          </span>
        </div>
        <div className="pl-reader-tools">
          <div className="pl-layout-controls" role="group" aria-label="Workspace layout">
            <button
              type="button"
              title={leftCollapsed || focusMode === 'reading' ? t('reader.showLeft') : t('reader.collapseLeft')}
              aria-label={leftCollapsed || focusMode === 'reading' ? t('reader.showLeft') : t('reader.collapseLeft')}
              aria-pressed={leftCollapsed && focusMode !== 'reading'}
              onClick={() => {
                if (focusMode === 'reading') {
                  setFocusMode('split');
                  setLeftCollapsed(false);
                } else {
                  setLeftCollapsed((value) => !value);
                }
              }}
            >
              {leftCollapsed || focusMode === 'reading' ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
            </button>
            <button
              type="button"
              title={
                focusMode === 'reading'
                  ? locale === 'vi'
                    ? 'Thoát chế độ chỉ đọc paper'
                    : 'Exit full paper view'
                  : locale === 'vi'
                    ? 'Xem toàn màn hình paper'
                    : 'Fullscreen paper'
              }
              aria-label={
                focusMode === 'reading'
                  ? locale === 'vi'
                    ? 'Thoát chế độ chỉ đọc paper'
                    : 'Exit full paper view'
                  : locale === 'vi'
                    ? 'Xem toàn màn hình paper'
                    : 'Fullscreen paper'
              }
              aria-pressed={focusMode === 'reading'}
              onClick={() => {
                setRightCollapsed(false);
                setFocusMode((value) => (value === 'reading' ? 'split' : 'reading'));
              }}
            >
              {focusMode === 'reading' ? <Minimize2 size={18} /> : <Maximize2 size={18} />}
            </button>
          </div>
          <button
            type="button"
            className={`pl-ann-bar-toggle ${annotationBarOpen ? 'is-active' : ''}`.trim()}
            title={t('ann.toggleBar')}
            aria-label={t('ann.toggleBar')}
            aria-pressed={annotationBarOpen}
            onClick={() => toggleAnnotationBar()}
          >
            <PenTool size={16} aria-hidden="true" />
          </button>
          <LanguageSelector compact />
          {theme && onSelectTheme && <ThemeSwitcher theme={theme} onSelectTheme={onSelectTheme} compact />}
          <div className="pl-type-controls" aria-label="Reading font size">
            <button
              type="button"
              aria-label="Decrease text size"
              disabled={fontSize <= 15}
              onClick={() => handleFontSizeChange(-1)}
            >
              <Minus size={15} aria-hidden="true" />
            </button>
            <span aria-live="polite">Aa</span>
            <button
              type="button"
              aria-label="Increase text size"
              disabled={fontSize >= 23}
              onClick={() => handleFontSizeChange(1)}
            >
              <Plus size={15} aria-hidden="true" />
            </button>
          </div>
          <a className="pl-original" href={paper.html_url} target="_blank" rel="noopener noreferrer">
            <span>{t('reader.originalArxiv')}</span>
            <ExternalLink size={15} aria-hidden="true" />
          </a>
        </div>
      </header>

      <nav className="pl-reader-mobile-nav" aria-label="Reading workspace">
        <button type="button" aria-pressed={mobileTab === 'read'} onClick={() => setMobileTab('read')}>
          <BookOpen size={17} aria-hidden="true" />
          <span>{t('reader.paperTab')}</span>
        </button>
        <button
          type="button"
          aria-pressed={mobileTab === 'chat'}
          onClick={() => openCompanionTab('chat')}
        >
          <MessageSquare size={17} aria-hidden="true" />
          <span>{t('reader.chatTab')}</span>
        </button>
        <button
          type="button"
          aria-pressed={mobileTab === 'notes'}
          onClick={() => openCompanionTab('notes')}
        >
          <StickyNote size={17} aria-hidden="true" />
          <span>{t('reader.notesTab')}{annotations.length > 0 ? ` (${annotations.length})` : ''}</span>
        </button>
        <button
          ref={tocButton}
          type="button"
          aria-expanded={contentsOpen}
          aria-controls="pl-reader-toc"
          onClick={() => setContentsOpen((open) => !open)}
        >
          <List size={17} aria-hidden="true" />
          <span>{t('reader.contentsTab')}</span>
        </button>
      </nav>

      {selectionDraft && (
        <SelectionToolbar
          draft={selectionDraft}
          busy={toolbarBusy}
          activeColor={activeAnnotationColor}
          activeTool={annotationTool}
          onFormat={(kind, color) => void handleToolbarFormat(kind, color)}
          onAttachNote={handleToolbarAttachNote}
          onDismiss={() => {
            setSelectionDraft(null);
            clearShadowSelection(source.current?.shadowRoot ?? null);
          }}
        />
      )}

      {recentFormatHint && !selectionDraft && !pendingNote && (
        <button
          type="button"
          className="pl-inline-add-note-chip"
          style={{ top: recentFormatHint.top, left: recentFormatHint.left }}
          onMouseDown={(event) => event.preventDefault()}
          onPointerDown={(event) => {
            event.stopPropagation();
            if (event.pointerType === 'mouse') event.preventDefault();
          }}
          onClick={() => {
            const hint = recentFormatHint;
            setRecentFormatHint(null);
            if (formatHintTimerRef.current !== null) {
              window.clearTimeout(formatHintTimerRef.current);
              formatHintTimerRef.current = null;
            }
            setActiveAnnotationId(hint.annotationId);
            pushHighlightIntoNotebook(hint.quote, hint.color);
          }}
        >
          <MessageSquarePlus size={12} aria-hidden="true" />
          <span>{t('ann.noteBtn')}</span>
        </button>
      )}

      {figureDraft && !selectionDraft && (() => {
        const vw = typeof window !== 'undefined' ? window.innerWidth : 1280;
        const vh = typeof window !== 'undefined' ? window.innerHeight : 800;
        const toolbarWidth = 176;
        const left = Math.max(12, Math.min(vw - toolbarWidth - 12, figureDraft.rect.left + figureDraft.rect.width / 2 - toolbarWidth / 2));
        const top = figureDraft.rect.top >= 118
          ? Math.max(76, figureDraft.rect.top - 44)
          : Math.min(vh - 54, figureDraft.rect.bottom + 8);
        return (
          <div
            className="pl-figure-note-toolbar"
            role="toolbar"
            aria-label="Figure note tools"
            style={{ top, left }}
            onMouseDown={(event) => event.preventDefault()}
            onPointerDown={(event) => {
              event.stopPropagation();
              if (event.pointerType === 'mouse') event.preventDefault();
            }}
          >
            <button
              type="button"
              className="pl-toolbar-btn is-primary"
              aria-label={t('ann.noteBtn')}
              onClick={() => void handleFigureAddNote(figureDraft)}
            >
              <MessageSquarePlus size={14} aria-hidden="true" />
              <span>{t('ann.noteBtn')}</span>
            </button>
            <button
              type="button"
              className="pl-toolbar-btn"
              aria-label="Dismiss figure note toolbar"
              onClick={() => setFigureDraft(null)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        );
      })()}

      <div className={`pl-reader-layout pl-mobile-${mobileTab}`}>
        <div
          className={`pl-toc-backdrop ${contentsOpen ? 'is-open' : ''}`}
          onClick={() => setContentsOpen(false)}
          aria-hidden="true"
        />

        <aside
          id="pl-reader-toc"
          className={`pl-toc ${contentsOpen ? 'pl-toc-open' : ''}`}
          aria-label="Table of contents"
        >
          <div className="pl-toc-scroll">
            <div className="pl-reader-nav-links">
              <button type="button" onClick={handleClose}><BookOpen size={16} aria-hidden="true" />{t('reader.discoverPapers')}</button>
              {onOpenLibrary && <button type="button" onClick={() => {flushReadingState(true); onOpenLibrary();}}><Library size={16} aria-hidden="true" />{t('reader.library')}</button>}
              <button type="button" disabled={busy} onClick={newConversation}><PlusCircle size={16} aria-hidden="true" />{t('reader.newChat')}</button>
            </div>
            <div className="pl-toc-heading">
              <span className="pl-eyebrow">{t('reader.inThisPaper')}</span>
              <button
                ref={tocCloseButton}
                type="button"
                className="pl-toc-close"
                aria-label="Close contents"
                onClick={() => setContentsOpen(false)}
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>
            {paper.primary_category && (
              <span className="pl-reader-category">{paper.primary_category}</span>
            )}
            <nav>
              {document?.sections.map((section) => (
                <button
                  key={section.id}
                  type="button"
                  aria-current={activeSection === section.id ? 'location' : undefined}
                  onClick={() => jumpTo(section.id)}
                >
                  <MathText text={section.heading} />
                </button>
              ))}
            </nav>
            <div className="pl-reader-history">
              <div className="pl-toc-heading"><span className="pl-eyebrow"><History size={13} aria-hidden="true" /> {t('reader.conversations')}</span><button type="button" className="pl-small-button" aria-label={t('reader.refreshChats')} disabled={busy} onClick={() => void refreshHistory(new AbortController().signal)}><RefreshCw size={14} aria-hidden="true" /></button></div>
              {historyError && <p className="pl-history-error" role="alert">{historyError}</p>}
              {historyLoading && <p role="status">{t('reader.restoringChat')}</p>}
              {paperConversations.length ? paperConversations.map(item => <button type="button" key={item.chat_id} title={item.title} aria-current={chatId === item.chat_id ? 'true' : undefined} disabled={busy || historyLoading} onClick={() => void restoreConversation(item.chat_id)}><MessageSquare size={14} aria-hidden="true" /><span>{item.title || t('history.untitled')}</span></button>) : <p>{t('reader.noConversations')}</p>}
            </div>
          </div>
          <AccountMenu
            placement="sidebar"
            user={user}
            walletSummary={walletSummary}
            theme={theme}
            onSelectTheme={onSelectTheme}
            onOpenUsage={() => { setUsageInitialAction('overview'); setUsageOpen(true); }}
            onOpenRedeem={() => { setUsageInitialAction('redeem'); setUsageOpen(true); }}
            onOpenUpgrade={() => { setUsageInitialAction('plans'); setUsageOpen(true); }}
            onOpenAccount={onOpenAccount}
            onOpenAdmin={onOpenAdmin ? () => { flushReadingState(true); onOpenAdmin(); } : undefined}
            onLogout={onLogout ? () => { flushReadingState(true); onLogout(); } : undefined}
          />
        </aside>

        {separator('left')}
        <main
          className="pl-paper-scroll"
          ref={article}
          aria-label="Paper full text"
          onScroll={() => {
            scheduleReadingStateSave();
            dismissFloatingNoteControls();
          }}
          onMouseDown={(event) => {
            const target = event.target as HTMLElement;
            if (!target.closest('.pl-zotero-bar, .pl-paper-content, button, a')) {
              dismissFloatingNoteControls();
              setSelectionDraft(null);
              clearShadowSelection(source.current?.shadowRoot ?? null);
            }
          }}
          style={{ fontSize, '--paper-font-size': `${fontSize}px` } as CSSProperties}
        >
          {error ? (
            <div className="pl-reader-state" role="alert">
              <div className="pl-state-badge is-error" aria-hidden="true">
                <BookOpen size={26} />
              </div>
              <h1>{t('reader.errorTitle')}</h1>
              <p>{error}</p>
              <div className="pl-state-actions">
                <button type="button" onClick={() => setReload((value) => value + 1)}>
                  {t('reader.tryAgain')}
                </button>
                <a href={paper.html_url} target="_blank" rel="noopener noreferrer">
                  {t('reader.readOnArxiv')}
                </a>
              </div>
            </div>
          ) : !document ? (
            <div className="pl-paper-skeleton" role="status" aria-busy="true">
              <div className="pl-paper-loading-pill">
                <LoaderCircle className="pl-spin" size={16} aria-hidden="true" />
                <span>{t('reader.loadingHtml')}</span>
              </div>
              <div className="pl-skel-doc">
                <div className="pl-skel-bar pl-skel-meta" />
                <div className="pl-skel-bar pl-skel-h1" />
                <div className="pl-skel-bar pl-skel-h1-sub" />
                <div className="pl-skel-bar pl-skel-authors" />
                <div className="pl-skel-abstract">
                  <div className="pl-skel-bar" />
                  <div className="pl-skel-bar" />
                  <div className="pl-skel-bar pl-skel-short" />
                </div>
                <div className="pl-skel-bar pl-skel-h2" />
                <div className="pl-skel-bar" />
                <div className="pl-skel-bar" />
                <div className="pl-skel-bar pl-skel-mid" />
              </div>
            </div>
          ) : (
            <div className="pl-paper-ready">
              {annotationBarOpen && (
                <ZoteroAnnotationBar
                  activeTool={annotationTool}
                  activeColor={activeAnnotationColor}
                  hasInkStrokes={annotations.some((ann) => ann.kind === 'ink')}
                  onSelectTool={(nextTool) => {
                    setAnnotationTool(nextTool);
                    dismissFloatingNoteControls();
                  }}
                  onSelectColor={setActiveAnnotationColor}
                  onUndoLastInk={handleUndoLastInk}
                  onHideBar={() => toggleAnnotationBar(false)}
                />
              )}
              <PaperSource
                ref={source}
                html={document.content_html}
                paperKey={paper.id}
                paperHtmlUrl={paper.html_url}
                annotations={annotations}
                activeAnnotationId={activeAnnotationId}
                annotationTool={annotationTool}
                activeColor={activeAnnotationColor}
                selectedFigureActive={Boolean(figureDraft)}
                onNavigate={jumpTo}
                onSourceReady={({ fullText }) => {
                  sourceTextRef.current = fullText;
                }}
                onResolvedAnnotations={setResolvedAnnotations}
                onSelectionChange={handleSelectionChange}
                onFigureSelect={(fig) => {
                  if (fig) {
                    setSelectionDraft(null);
                    clearShadowSelection(source.current?.shadowRoot ?? null);
                    setRecentFormatHint(null);
                  }
                  setFigureDraft(fig);
                }}
                onFigureDragStart={handleFigureDragStart}
                onFigureDragMove={handleFigureDragMove}
                onFigureDragEnd={handleFigureDragEnd}
                onPaperBackgroundClick={dismissFloatingNoteControls}
                onCreateSpatialAnnotation={(payload) => void handleCreateSpatialAnnotation(payload)}
                onCreateMarginNote={(payload) => {
                  setPendingNote({ mode: 'spatial', geometry_json: payload.geometry_json, quote: payload.quote });
                  setSelectionDraft(null);
                  openCompanionTab('notes');
                }}
                onEraseAnnotation={(annotationId) => void handleDeleteAnnotation(annotationId)}
                onAnnotationActivate={(annotationId) => {
                  setActiveAnnotationId(annotationId);
                  const target = annotations.find((item) => item.annotation_id === annotationId);
                  if (target && (target.kind === 'note' || Boolean(target.body.trim()))) {
                    openCompanionTab('notes');
                  }
                }}
              />
              <footer className="pl-paper-footer">
                {t('reader.endOfPaper')}
                <a href={paper.abstract_url} target="_blank" rel="noopener noreferrer">
                  {t('reader.viewSourceArxiv')} <ExternalLink size={13} aria-hidden="true" />
                </a>
              </footer>
            </div>
          )}
        </main>

        {separator('right')}
        <aside
          className="pl-assistant"
          aria-label={
            companionTab === 'notes' ? t('ann.notesTitle') : t('reader.assistantTitle')
          }
        >
          <div className="pl-companion-tabs" role="tablist" aria-label="Reading companion" onKeyDown={event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const tabs = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
            const index = tabs.findIndex(tab => tab === window.document.activeElement);
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
            tabs[next]?.click(); tabs[next]?.focus();
          }}>
            <button
              ref={chatTabRef}
              type="button"
              role="tab"
              id="pl-tab-chat"
              className={`pl-companion-tab ${figureDrag ? 'is-figure-drop-ready' : ''} ${figureDrag?.overChatTab ? 'is-figure-drop-over' : ''}`}
              aria-selected={companionTab === 'chat'}
              tabIndex={companionTab === 'chat' ? 0 : -1}
              aria-controls="pl-panel-chat"
              onClick={() => openCompanionTab('chat')}
            >
              <MessageSquare size={14} aria-hidden="true" />
              <span>{t('reader.askTab')}</span>
            </button>
            <button
              ref={notesTabRef}
              type="button"
              role="tab"
              id="pl-tab-notes"
              className={`pl-companion-tab ${figureDrag ? 'is-figure-drop-ready' : ''} ${figureDrag?.overNotesTab ? 'is-figure-drop-over' : ''}`}
              aria-selected={companionTab === 'notes'}
              tabIndex={companionTab === 'notes' ? 0 : -1}
              aria-controls="pl-panel-notes"
              onClick={() => openCompanionTab('notes')}
            >
              <StickyNote size={14} aria-hidden="true" />
              <span>{t('reader.notesTab')}</span>
              {annotations.filter((ann) => ann.kind === 'note' || Boolean(ann.body.trim())).length > 0 && (
                <span className="pl-tab-count">
                  {annotations.filter((ann) => ann.kind === 'note' || Boolean(ann.body.trim())).length}
                </span>
              )}
            </button>
          </div>

          {companionTab === 'notes' ? (
            <div ref={notesPanelRef} id="pl-panel-notes" role="tabpanel" aria-labelledby="pl-tab-notes" className="pl-notes-panel">
              <NotesPanel
                paperKey={paper.id}
                paperTitle={paper.title}
                paperUrl={paper.html_url || paper.abstract_url}
                annotations={displayedAnnotations}
                loading={annotationsLoading}
                authRequired={authRequired}
                errorMessage={notesError}
                saveFeedback={saveFeedback}
                activeAnnotationId={activeAnnotationId}
                pendingNote={pendingNote}
                notebookInsertRequest={notebookInsertRequest}
                figureDragActive={Boolean(figureDrag)}
                figureDropOver={Boolean(figureDrag?.overNotesPanel)}
                onDismissError={() => setNotesError('')}
                onStartStandaloneNote={() => setPendingNote({ mode: 'standalone' })}
                onCancelPendingNote={() => setPendingNote(null)}
                onCreateNote={handleCreateNote}
                onUpdateAnnotation={handleUpdateAnnotation}
                onDeleteAnnotation={handleDeleteAnnotation}
                onJumpToAnnotation={jumpToAnnotation}
                onNotebookDeleted={() => {
                  setAnnotations([]);
                  setPendingNote(null);
                  setActiveAnnotationId(null);
                }}
              />
            </div>
          ) : (
            <div
              ref={chatPanelRef}
              id="pl-panel-chat"
              role="tabpanel"
              aria-labelledby="pl-tab-chat"
              className={`pl-chat-panel ${figureDrag ? 'is-figure-drop-ready' : ''} ${figureDrag?.overChatPanel || dragOverComposer ? 'is-figure-drop-over' : ''}`}
              style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}
              onDragOver={event => {
                if (Array.from(event.dataTransfer.types || []).includes('Files')) {
                  event.preventDefault();
                  if (!dragOverComposer) setDragOverComposer(true);
                }
              }}
              onDragLeave={event => {
                if (!event.currentTarget.contains(event.relatedTarget as Node)) {
                  setDragOverComposer(false);
                }
              }}
              onDrop={event => {
                if (event.dataTransfer.files.length > 0) {
                  event.preventDefault();
                  setDragOverComposer(false);
                  void attachImages(Array.from(event.dataTransfer.files));
                  window.requestAnimationFrame(() => composerRef.current?.focus({ preventScroll: true }));
                }
              }}
            >
              {(figureDrag?.overChatPanel || dragOverComposer) && (
                <div className="pl-chat-drop-banner" aria-live="polite">
                  <span>{t('ann.dropFigureChat')}</span>
                </div>
              )}
              <header className="pl-assistant-header">
                <div className="pl-assistant-icon">
                  <MessageSquare size={18} aria-hidden="true" />
                </div>
                <div>
                  <h2>{t('reader.assistantTitle')}</h2>
                </div>
                <button type="button" className="pl-small-button" aria-label={t('reader.newChat')} title={t('reader.newChat')} disabled={busy} onClick={newConversation}><PlusCircle size={18} aria-hidden="true" /></button>
              </header>
              <PaperAttachments selected={attachedPapers} onChange={setAttachedPapers} disabled={busy || historyLoading} papers={comparisonPapers} />
              <div className="pl-chat-scroll" ref={chat} onScroll={event => {
                const el = event.currentTarget;
                chatNearBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 100;
                setShowLatest(!chatNearBottom.current);
              }}>
                {!turns.length && !busy && (
                  <div className="pl-chat-welcome">
                    <div className="pl-chat-illustration" aria-hidden="true">
                      <BookOpen size={30} strokeWidth={1.3} />
                      <span>?</span>
                    </div>
                    <h3>
                      {t('reader.welcomeHeading1')}
                      <br />
                      {t('reader.welcomeHeading2')}
                    </h3>
                    <p>{t('reader.welcomeSub')}</p>
                    <div className="pl-question-suggestions">
                      {[
                        t('reader.sugg1'),
                        t('reader.sugg2'),
                        t('reader.sugg3'),
                      ].map((prompt) => (
                        <button
                          key={prompt}
                          type="button"
                          disabled={!document || historyLoading}
                          onClick={() => void ask(prompt)}
                        >
                          <span className="pl-followup-label"><MathText text={prompt} /></span>
                          <ChevronRight size={15} aria-hidden="true" />
                        </button>
                      ))}
                    </div>
                    <span className="pl-assistant-note">
                      {t('reader.citationsNote')}
                    </span>
                  </div>
                )}

                {visibleTurns.map((turn, index) => (
                  <ReaderTurnItem
                    key={turn.result.run_id || index}
                    turn={turn}
                    index={index}
                    isLatestTurn={index === visibleTurns.length - 1}
                    isLiveDeep={
                      liveDeepRunIdsRef.current.has(turn.result.run_id) ||
                      (turn.result.run_id === 'pending' && deepResearch)
                    }
                    paperTitle={paper.title}
                    busy={busy}
                    chatExhausted={chatExhausted}
                    copiedRun={copiedRun}
                    selectedEvidence={selectedEvidence}
                    locale={locale}
                    t={t}
                    isCreditAlert={isCreditAlert}
                    passageAnchorUrl={passageAnchorUrl}
                    onEdit={(turnIdx, selectedTurn) => {
                      setDraft(previous => ({...previous, question: selectedTurn.question, editRunId: selectedTurn.result.run_id}));
                      setEditingIndex(turnIdx);
                      setDeepResearch(Boolean(selectedTurn.result.deep_research));
                      setImages((selectedTurn.images || []).map(image=>({id:crypto.randomUUID(),name:image.name,type:"image/jpeg",size:0,dataUrl:image.data_url})));
                      composerRef.current?.focus();
                    }}
                    onCopy={(selectedTurn) => void copyResponse(selectedTurn)}
                    onAsk={(qText, branchIdx) => void ask(qText, branchIdx)}
                    onVote={(runId, vote) => void handleRunVote(runId, vote)}
                    onSelectCitation={(id, ev) => selectCitation(id, ev)}
                    onJumpTo={(elId, secId) => jumpTo(elId, secId)}
                    onOpenCreditTopUp={openCreditTopUp}
                    onRevealProgress={setRevealTick}
                  />
                ))}

                {assistantError && (
                  <div className="pl-chat-error" role="alert">
                    <ShieldAlert size={16} className="pl-chat-error-icon" aria-hidden="true" />
                    <div className="pl-chat-error-body">
                      <p className="pl-chat-error-text">{assistantError}</p>
                      {isCreditAlert(assistantError) && (
                        <button type="button" className="pl-chat-error-cta" onClick={openCreditTopUp}>
                          <Coins size={13} aria-hidden="true" />
                          <span>
                            {locale === 'vi'
                              ? 'Nạp thêm Credit'
                              : locale === 'fr'
                                ? 'Recharger des crédits'
                                : locale === 'de'
                                  ? 'Credits aufladen'
                                  : locale === 'zh'
                                    ? '充值积分'
                                    : locale === 'es'
                                      ? 'Recargar créditos'
                                      : 'Top up Credits'}
                          </span>
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </div>

              {showLatest && visibleTurns.length > 0 && <div className="pl-latest-row"><button type="button" className="pl-jump-latest" onClick={() => {
                if (chat.current) chat.current.scrollTop = chat.current.scrollHeight;
                chatNearBottom.current = true; setShowLatest(false);
              }}><ArrowDown size={14} aria-hidden="true" /><span>{t('reader.latestResponse')}</span></button></div>}


              {editingIndex !== null && <div className="pl-edit-banner"><span>{t('reader.editingBranch', { num: editingIndex + 1 })}</span><button type="button" onClick={() => {setEditingIndex(null); setQuestion('');}} aria-label={t('reader.cancelEdit')}><X size={14} aria-hidden="true" /></button></div>}
              <form
                onPaste={event => {
                  const files = extractClipboardImages(event.clipboardData);
                  if (files.length) {
                    event.preventDefault();
                    void attachImages(files);
                  }
                }}
                className={`pl-chat-composer ${awaitingClarification ? 'is-clarifying' : ''} ${dragOverComposer || Boolean(figureDrag?.overChatPanel) ? 'is-drag-over' : ''}`}
                onSubmit={(event) => {
                  event.preventDefault();
                  void ask(question);
                }}
              >
                <input ref={imageFileInput} type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" multiple hidden aria-label={t('reader.attachImagesAria')} onChange={event=>{void attachImages(Array.from(event.target.files || []));event.target.value='';}} />
                {images.length>0 && (
                  <div className="pl-image-previews">
                    {images.map(image => (
                      <div key={image.id} className="pl-image-preview-item">
                        <img src={image.dataUrl} alt={image.name} />
                        <button
                          type="button"
                          className="pl-image-remove"
                          disabled={busy}
                          aria-label={`Remove ${image.name}`}
                          onClick={() => setImages(current => current.filter(i => i.id !== image.id))}
                        >
                          <X size={12} aria-hidden="true" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
                <label className="sr-only" htmlFor="pl-paper-question">
                  {awaitingClarification
                    ? t('reader.clarifyPlaceholder')
                    : t('reader.askPlaceholder')}
                </label>
                <textarea
                  ref={composerRef}
                  id="pl-paper-question"
                  placeholder={
                    chatExhausted
                      ? t('reader.limitPlaceholder')
                      : awaitingClarification
                        ? t('reader.clarifyPlaceholder')
                        : t('reader.askPlaceholder')
                  }
                  value={question}
                  maxLength={4096}
                  rows={2}
                  disabled={!document || busy || historyLoading || (chatExhausted && editingIndex === null)}
                  onChange={(event) => setQuestion(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                      event.preventDefault();
                      void ask(question);
                    }
                  }}
                />
                <div className="pl-composer-footer">
                  <div className="pl-composer-tools">
                    <button
                      type="button"
                      className="pl-composer-upload"
                      aria-label={t('reader.attachImagesBtnTitle')}
                      title={t('reader.attachImagesTooltip')}
                      disabled={!document || busy || preparingImages || historyLoading}
                      onClick={() => imageFileInput.current?.click()}
                    >
                      <ImagePlus size={17} strokeWidth={1.85} aria-hidden="true" />
                    </button>
                    <div
                      className="pl-deep-research-control"
                      onMouseEnter={() => setDeepResearchTooltipOpen(true)}
                      onMouseLeave={() => setDeepResearchTooltipOpen(false)}
                    >
                      <button
                        type="button"
                        role="switch"
                        aria-checked={deepResearch}
                        aria-describedby="pl-deep-research-tooltip"
                        className={`pl-deep-research-toggle ${deepResearch ? 'is-active' : ''}`}
                        disabled={!document || busy || historyLoading || (chatExhausted && editingIndex === null)}
                        onClick={() => setDeepResearch((prev) => !prev)}
                        onFocus={() => setDeepResearchTooltipOpen(true)}
                        onBlur={() => setDeepResearchTooltipOpen(false)}
                        onKeyDown={(event) => {
                          if (event.key === 'Escape' && deepResearchTooltipOpen) {
                            event.stopPropagation();
                            setDeepResearchTooltipOpen(false);
                          }
                        }}
                      >
                        <Sparkles size={13.5} aria-hidden="true" />
                        <span>{t('reader.deepResearch')}</span>
                        {deepResearch && <span className="pl-deep-research-dot" aria-hidden="true" />}
                      </button>
                      <span
                        id="pl-deep-research-tooltip"
                        role="tooltip"
                        className={`pl-deep-research-tooltip ${deepResearchTooltipOpen ? 'is-visible' : ''}`}
                      >
                        {t('reader.deepResearchTooltip')}
                      </span>
                    </div>
                  </div>
                  {(() => {
                    const activePlanKey = String(walletSummary?.plan?.plan || '').toLowerCase();
                    const planWindowDefault = ['pro', 'max', 'ultimate', 'unlimited'].includes(activePlanKey)
                      ? 2_000_000
                      : 500_000;
                    const windowLimit = Math.max(planWindowDefault, run?.token_limit || 0);
                    const windowUsed = Math.min(windowLimit, Math.max(0, run?.tokens_used ?? 0));
                    const usedPct = Math.min(100, (windowUsed / Math.max(1, windowLimit)) * 100);
                    const pctLeft = Math.max(0, Math.min(100, Math.round(((windowLimit - windowUsed) / Math.max(1, windowLimit)) * 100)));
                    const ringTone = usedPct >= 92 ? 'is-danger' : usedPct >= 75 ? 'is-warn' : '';
                    const windowTooltip = t('reader.windowLeft', { pct: pctLeft });
                    return (
                      <div className="pl-composer-submit-group">
                        <div
                          className={`pl-token-meter ${ringTone}`}
                          role="meter"
                          tabIndex={0}
                          aria-label={t('reader.contextWindowAria')}
                          aria-valuemin={0}
                          aria-valuemax={windowLimit}
                          aria-valuenow={windowUsed}
                          aria-valuetext={windowTooltip}
                          title={windowTooltip}
                        >
                          <svg viewBox="0 0 32 32" aria-hidden="true">
                            <circle cx="16" cy="16" r="11.5" className="pl-token-track" />
                            <circle
                              cx="16"
                              cy="16"
                              r="11.5"
                              className="pl-token-progress"
                              pathLength="100"
                              strokeDasharray={`${usedPct} 100`}
                            />
                          </svg>
                          <span className="pl-token-tooltip" role="tooltip">
                            {windowTooltip}
                          </span>
                        </div>
                        {busy ? (
                          <button type="button" className="pl-composer-submit is-stop" aria-label={t('reader.stopResponse')} onClick={() => void stop()}>
                            <Square size={13} aria-hidden="true" />
                          </button>
                        ) : (
                          <button
                            type="submit"
                            className="pl-composer-submit"
                            aria-label={awaitingClarification ? t('reader.sendClarification') : t('reader.sendQuestion')}
                            disabled={!document || (!question.trim() && images.length === 0 && !preparingImages) || historyLoading || (chatExhausted && editingIndex === null)}
                          >
                            <ArrowUp size={17} strokeWidth={2.2} aria-hidden="true" />
                          </button>
                        )}
                      </div>
                    );
                  })()}
                </div>
              </form>
              <p className="pl-composer-caption">
                {chatExhausted
                  ? t('reader.limitPlaceholder')
                  : editingIndex !== null
                    ? t('reader.editingBranch', { num: editingIndex + 1 })
                    : deepResearch
                      ? t('reader.deepResearchActive')
                      : t('reader.shiftEnter')}
              </p>
            </div>
          )}
        </aside>
      </div>
      {figureDrag && (rightCollapsed || focusMode === 'reading') && typeof window !== 'undefined' && window.innerWidth > 1000 && (
        <div className="pl-figure-edge-dock" aria-hidden="true">
          <div
            ref={edgeChatDropRef}
            className={`pl-figure-edge-dropzone ${figureDrag.overChatEdge ? 'is-over' : ''}`}
          >
            <MessageSquare size={18} aria-hidden="true" />
            <span>{t('ann.dropFigureChatEdge')}</span>
          </div>
          <div
            ref={edgeNotesDropRef}
            className={`pl-figure-edge-dropzone ${figureDrag.overNotesEdge ? 'is-over' : ''}`}
          >
            <StickyNote size={18} aria-hidden="true" />
            <span>{t('ann.dropFigureEdge')}</span>
          </div>
        </div>
      )}
      {figureDrag && figureDrag.overNotesPanel && figureDrag.indicatorRect && (
        <div
          className="pl-note-drop-line"
          style={{
            top: figureDrag.indicatorRect.top,
            left: figureDrag.indicatorRect.left,
            width: figureDrag.indicatorRect.width,
          }}
          aria-hidden="true"
        />
      )}
      {figureDrag && (() => {
        const vw = typeof window !== 'undefined' ? window.innerWidth : 1280;
        const vh = typeof window !== 'undefined' ? window.innerHeight : 800;
        const ghostX = Math.max(12, Math.min(vw - 248, figureDrag.clientX + 14));
        const ghostY = Math.max(12, Math.min(vh - 96, figureDrag.clientY + 14));
        const overChat = figureDrag.overChatPanel || figureDrag.overChatTab || figureDrag.overChatEdge;
        const overNotes = figureDrag.overNotesPanel || figureDrag.overNotesTab || figureDrag.overNotesEdge;
        const overTarget = overChat || overNotes;
        const statusText = overChat
          ? t('ann.dropFigureChat')
          : overNotes
            ? t('ann.dropFigureHere')
            : t('ann.dragFigureHint');
        return (
          <div
            className={`pl-figure-drag-ghost ${overTarget ? 'is-over-target' : ''}`}
            style={{ transform: `translate3d(${ghostX}px, ${ghostY}px, 0)` }}
            aria-hidden="true"
          >
            {figureDrag.previewSrc && (
              <img src={figureDrag.previewSrc} alt="" className="pl-figure-drag-thumb" />
            )}
            <div className="pl-figure-drag-meta">
              <span className="pl-figure-drag-caption">{figureDrag.figure.caption}</span>
              <span className={`pl-figure-drag-status ${overTarget ? 'is-ready' : ''}`}>
                {statusText}
              </span>
            </div>
          </div>
        );
      })()}
      {usageOpen && (
        <UsageDashboard
          onClose={() => { setUsageOpen(false); setUsageInitialAction('overview'); }}
          onBalanceChanged={setWalletSummary}
          onOpenConversation={(targetChatId) => {
            setUsageOpen(false);
            setUsageInitialAction('overview');
            if (targetChatId === currentChat.current) {
              openCompanionTab('chat');
              return;
            }
            if (paperConversations.some((item) => item.chat_id === targetChatId) && !busyRef.current) {
              void restoreConversation(targetChatId);
              return;
            }
            onOpenConversation?.(targetChatId);
          }}
          userEmail={user?.email}
          latestRunId={latestTurn?.result.run_id ?? run?.run_id ?? null}
          initialAction={usageInitialAction}
        />
      )}
    </div>
  );
}
