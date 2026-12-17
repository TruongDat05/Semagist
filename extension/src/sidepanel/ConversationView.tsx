import React, { useRef, useEffect, useState, useCallback } from 'react';
import { ChatMessage } from './useAgentRun';
import { Answer } from './Answer';
import { ActivityProgress } from './ActivityProgress';
import { useProgressiveDeepReveal } from './useProgressiveDeepReveal';
import { EvidenceItem } from '../api/types';
import {
  IconArrowDown,
  IconEdit,
  IconFile,
  IconLogo,
  IconRefresh,
  IconSparkles,
} from './Icons';

const AGENT_ZOOM_KEY = 'semagist_agent_text_zoom';
const normalizeZoom = (value: unknown) => typeof value === 'number' && Number.isFinite(value)
  ? Math.max(80, Math.min(150, Math.round(value / 10) * 10)) : 100;

interface ConversationViewProps {
  paperTitle?: string;
  arxivId?: string;
  messages: ChatMessage[];
  onFollowUp?: (question: string) => void;
  onEditMessage?: (index: number, content: string) => void;
  editingIndex?: number | null;
  exhausted?: boolean;
  onSelectEvidence?: (evidenceId: string) => void;
  onJump: (item: EvidenceItem) => void;
  onSaveAnswer?: (text: string) => void;
  onFeedback?: (messageId: string, vote: 'like' | 'dislike') => void;
  onRetry: () => void;
  isBusy: boolean;
  activeStep?: string | null;
}

interface AssistantTurnViewProps {
  msg: ChatMessage;
  isLastMessage: boolean;
  isBusy: boolean;
  exhausted: boolean;
  activeStep?: string | null;
  paperTitle?: string;
  onSelectEvidence?: (evidenceId: string) => void;
  onJump: (item: EvidenceItem) => void;
  onSaveAnswer?: (text: string) => void;
  onFeedback?: (messageId: string, vote: 'like' | 'dislike') => void;
  onRetry: () => void;
  onRevealProgress: (key: string) => void;
}

const AssistantTurnView: React.FC<AssistantTurnViewProps> = ({
  msg,
  isLastMessage,
  isBusy,
  exhausted,
  activeStep,
  paperTitle,
  onSelectEvidence,
  onJump,
  onSaveAnswer,
  onFeedback,
  onRetry,
  onRevealProgress,
}) => {
  const isInFlight = isLastMessage && (msg.isStreaming || isBusy);
  const rawBlocks = (msg.answerBlocks || []).filter(Boolean);
  const msgEvidence = msg.evidence || [];
  const canRevealDeep =
    Boolean(msg.isLiveDeepResearch) &&
    isLastMessage &&
    rawBlocks.length > 0 &&
    msg.status !== 'needs_clarification' &&
    msg.status !== 'refused';

  const reveal = useProgressiveDeepReveal(msg.runId || msg.id, rawBlocks, canRevealDeep);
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
  const effectiveInFlight = isInFlight || reveal.isRevealing;
  const isDeepTurn = Boolean(
    msg.isLiveDeepResearch || msg.researchOptions?.deep_research || msg.answeringMetadata?.deep_research
  );
  const comparedCount = msg.researchOptions?.comparison_paper_ids?.length || 0;

  return (
    <div className="message-wrapper message-assistant-wrapper">
      <div className="research-assistant-label">
        <span className={`research-assistant-avatar ${effectiveInFlight ? 'is-pulsing' : ''}`} aria-hidden="true">
          <IconLogo size={14} />
        </span>
        <span className="research-assistant-name">Semagist</span>
        {effectiveInFlight ? (
          <span className="agent-turn-badge is-live">
            {isDeepTurn ? 'Deep Research' : 'Thinking'}
          </span>
        ) : isDeepTurn ? (
          <span className="agent-turn-badge is-deep">
            <IconSparkles size={10} />
            Deep Research
          </span>
        ) : blocks.length > 0 && ['completed', 'partial'].includes(msg.status || '') ? (
          <span className="agent-turn-badge is-grounded">Grounded</span>
        ) : null}
        {comparedCount > 0 && (
          <span className="agent-turn-badge is-compare">
            +{comparedCount} {comparedCount === 1 ? 'paper' : 'papers'}
          </span>
        )}
      </div>
      <ActivityProgress
        steps={msg.stepProgress}
        running={isInFlight}
        status={msg.status}
        liveReveal={isInFlight && Boolean(msg.isLiveDeepResearch || msg.researchOptions?.deep_research)}
        fallback={activeStep || undefined}
      />

      {!effectiveInFlight && msg.status === 'evidence_only' && blocks.length === 0 && !msg.content && (
        <p className="description" aria-label="Evidence check status">
          Insufficient evidence in checked passages
        </p>
      )}
      <Answer
        paperTitle={paperTitle}
        answerBlocks={blocks}
        evidence={msgEvidence}
        fallbackReason={msg.fallbackReason}
        limitations={effectiveInFlight ? undefined : msg.limitations}
        fallbackText={isInFlight ? msg.content : (msg.status === 'cancelled' || msg.status === 'failed' ? '' : msg.content)}
        isStreaming={effectiveInFlight}
        activeStreamingBlockIndex={reveal.isRevealing ? reveal.activeBlockIndex : -1}
        isReasoningPause={reveal.isReasoningPause}
        onSelectEvidence={onSelectEvidence}
        onSaveAnswer={onSaveAnswer}
        onJump={onJump}
        feedbackVote={msg.userFeedback ?? null}
        onFeedback={onFeedback ? (vote) => onFeedback(msg.id, vote) : undefined}
        onRegenerate={
          isLastMessage && !effectiveInFlight && !exhausted && ['completed', 'partial'].includes(msg.status || '')
            ? onRetry
            : undefined
        }
      />

      {!effectiveInFlight && blocks.length === 0 && !msg.content && msg.limitations && (
        <div className="alert alert-warning" role="alert"><p>{msg.limitations}</p>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry} disabled={!isLastMessage || isBusy || exhausted}>Retry question</button>
        </div>
      )}

      {msg.status === 'cancelled' && !effectiveInFlight && (
        <div className="message-stopped" role="status">
          <p className="description">Response stopped.</p>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry} disabled={!isLastMessage || isBusy || exhausted}>Retry question</button>
        </div>
      )}
      {(msg.error || msg.status === 'failed') ? (
        <div className="alert alert-danger message-error" role="alert">
          <p>{msg.error || 'Request failed'}</p>
          <button
            type="button"
            disabled={!isLastMessage || isBusy || exhausted}
            className="btn btn-secondary btn-sm retry-btn"
            onClick={onRetry}
          >
            <IconRefresh size={12} />
            <span>Retry question</span>
          </button>
        </div>
      ) : null}
    </div>
  );
};

export const ConversationView: React.FC<ConversationViewProps> = ({
  messages = [],
  onEditMessage,
  editingIndex = null,
  exhausted = false,
  onSelectEvidence,
  onJump,
  onSaveAnswer,
  onFeedback,
  onRetry,
  isBusy,
  activeStep,
  paperTitle,
  arxivId,
}) => {
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const bottomAnchorRef = useRef<HTMLDivElement>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const [revealTick, setRevealTick] = useState('');
  const [textZoom, setTextZoom] = useState(() => {
    try { return normalizeZoom(JSON.parse(localStorage.getItem(AGENT_ZOOM_KEY) || 'null')); }
    catch { return 100; }
  });
  const zoomEdited = useRef(false);
  useEffect(() => {
    let disposed = false;
    const storage = typeof chrome !== 'undefined' ? chrome.storage : undefined;
    if (storage?.local) {
      void storage.local.get(AGENT_ZOOM_KEY).then(data => {
        if (!disposed && !zoomEdited.current) setTextZoom(normalizeZoom(data[AGENT_ZOOM_KEY]));
      }).catch(() => {});
    }
    const onChromeChange = (changes: Record<string, chrome.storage.StorageChange>, area: string) => {
      if (area === 'local' && changes[AGENT_ZOOM_KEY]) {
        zoomEdited.current = true;
        setTextZoom(normalizeZoom(changes[AGENT_ZOOM_KEY].newValue));
      }
    };
    const onLocalChange = (event: StorageEvent) => {
      if (event.key === AGENT_ZOOM_KEY) {
        zoomEdited.current = true;
        try { setTextZoom(normalizeZoom(JSON.parse(event.newValue || 'null'))); } catch { setTextZoom(100); }
      }
    };
    storage?.onChanged?.addListener(onChromeChange);
    window.addEventListener('storage', onLocalChange);
    return () => {
      disposed = true;
      storage?.onChanged?.removeListener(onChromeChange);
      window.removeEventListener('storage', onLocalChange);
    };
  }, []);
  const changeTextZoom = (value: number) => {
    const next = normalizeZoom(value);
    zoomEdited.current = true;
    setTextZoom(next);
    try { localStorage.setItem(AGENT_ZOOM_KEY, JSON.stringify(next)); } catch { /* Session preference still works. */ }
    if (typeof chrome !== 'undefined' && chrome.storage?.local) {
      void chrome.storage.local.set({[AGENT_ZOOM_KEY]: next}).catch(() => {});
    }
  };
  const isNearBottomRef = useRef(true);

  // Check scroll position to determine if user is near bottom
  const handleScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceToBottom < 70;
    isNearBottomRef.current = nearBottom;
    setShowScrollBottom(!nearBottom && el.scrollHeight > el.clientHeight + 100);
  }, []);

  // Smooth scroll to bottom
  const scrollToBottom = useCallback((smooth = true) => {
    const el = scrollContainerRef.current;
    if (el) {
      el.scrollTo?.({ top: el.scrollHeight, behavior: smooth && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'smooth' : 'auto' });
      isNearBottomRef.current = true;
      setShowScrollBottom(false);
    }
  }, []);

  // Auto-scroll when messages update, but ONLY if user is already near bottom
  useEffect(() => {
    if (isNearBottomRef.current) {
      scrollToBottom(true);
    }
  }, [messages, activeStep, revealTick, scrollToBottom]);

  const hasMessages = messages.length > 0;

  return (
    <div className="conversation-container" style={{'--agent-text-scale': textZoom / 100} as React.CSSProperties}>
    <div className="agent-text-controls" role="group" aria-label="Agent text size">
      <span>Text size</span>
      <button type="button" aria-label="Smaller agent text" title="Smaller agent text" disabled={textZoom <= 80} onClick={() => changeTextZoom(textZoom - 10)}>A−</button>
      <button type="button" className="agent-text-reset" aria-label="Reset agent text size" title="Reset agent text size" onClick={() => changeTextZoom(100)}>{textZoom}%</button>
      <button type="button" aria-label="Larger agent text" title="Larger agent text" disabled={textZoom >= 150} onClick={() => changeTextZoom(textZoom + 10)}>A+</button>
    </div>
    <div
      ref={scrollContainerRef}
      className="conversation-scroll-area"
      onScroll={handleScroll}
      role="log"
      aria-live="off"
      aria-label="Conversation with Semagist"
    >
      {!hasMessages ? (
        <section className="starter-hero" aria-label="Research conversation">
          <div className="starter-agent-emblem" aria-hidden="true">
            <span className="starter-agent-halo" />
            <IconLogo size={26} />
          </div>
          <div className="starter-agent-kicker">
            <span className="starter-agent-dot" aria-hidden="true" />
            <span>Active Research Agent</span>
          </div>
          <h2 className="starter-hero-title">Explore this paper</h2>
          {(paperTitle || arxivId) && (
            <div className="starter-paper-chip" title={paperTitle || `arXiv:${arxivId}`}>
              {arxivId && <span className="starter-paper-id">{arxivId}</span>}
              {paperTitle && <span className="starter-paper-title">{paperTitle}</span>}
            </div>
          )}
          <p className="starter-hero-footnote">
            Answers are verified against cited paragraphs in this arXiv paper.
          </p>
        </section>
      ) : (
        <div className="messages-list">
          {messages.map((msg, index) => {
            if (msg.role === 'user') {
              const isBeingEdited = editingIndex === index;
              return (
                <div
                  key={msg.id}
                  className={`message-wrapper message-user-wrapper ${isBeingEdited ? 'is-editing' : ''}`}
                >
                  <div className="message-user-row">
                    {onEditMessage && !isBusy && !exhausted && (
                      <button
                        type="button"
                        className="user-edit-btn"
                        aria-label="Edit question"
                        title="Edit and branch from this question"
                        onClick={() => onEditMessage(index, msg.content)}
                      >
                        <IconEdit size={12.5} />
                      </button>
                    )}
                    <div className="message-user-bubble">
                      {msg.attachments && msg.attachments.length > 0 ? (
                        <div className="user-message-attachments">
                          {msg.attachments.map((att) => (
                            <div key={att.id} className="user-attachment-card">
                              {att.dataUrl ? (
                                <img
                                  src={att.dataUrl}
                                  alt={att.name}
                                  className="user-attachment-img"
                                  title={att.name}
                                />
                              ) : (
                                <div className="user-attachment-doc">
                                  <IconFile size={14} className="doc-icon" />
                                  <span className="doc-name">{att.name}</span>
                                  <span className="doc-size">({Math.round(att.size / 1024)} KB)</span>
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      ) : null}
                      {!!msg.attachments?.length && messages[index + 1]?.isStreaming && !messages[index + 1]?.runId && !activeStep?.startsWith('Queued') && (
                        <span role="status">Sending images…</span>
                      )}
                      <p className="message-text">{msg.content}</p>
                    </div>
                  </div>
                </div>
              );
            }

            // Assistant message
            return (
              <AssistantTurnView
                key={msg.id}
                msg={msg}
                isLastMessage={index === messages.length - 1}
                isBusy={isBusy}
                exhausted={exhausted}
                activeStep={activeStep}
                paperTitle={paperTitle}
                onSelectEvidence={onSelectEvidence}
                onJump={onJump}
                onSaveAnswer={onSaveAnswer}
                onFeedback={onFeedback}
                onRetry={onRetry}
                onRevealProgress={setRevealTick}
              />
            );
          })}
        </div>
      )}

      {/* Anchor for auto-scrolling */}
      <div ref={bottomAnchorRef} className="scroll-anchor" />

    </div>
      <div className="conversation-scroll-controls">
      {/* Reserved space keeps the scroll control off the answer text. */}
      {showScrollBottom ? (
        <button
          type="button"
          className="jump-to-bottom-btn"
          onClick={() => scrollToBottom(true)}
          aria-label="Jump to latest message"
        >
          <IconArrowDown size={14} />
          <span>Jump to latest</span>
        </button>
      ) : null}
      </div>
    </div>
  );
};
