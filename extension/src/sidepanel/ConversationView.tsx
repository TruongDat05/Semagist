import React, { useRef, useEffect, useState, useCallback } from 'react';
import { ChatMessage } from './useAgentRun';
import { Answer } from './Answer';
import { ActivityProgress } from './ActivityProgress';
import { MathText } from './MarkdownRenderer';
import { useProgressiveDeepReveal } from './useProgressiveDeepReveal';
import { EvidenceItem } from '../api/types';
import { IconArrowDown, IconRefresh, IconBookOpen, IconFile } from './Icons';

interface ConversationViewProps {
  paperTitle?: string;
  messages: ChatMessage[];
  onFollowUp: (question: string) => void;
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
  onFollowUp: (question: string) => void;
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
  onFollowUp,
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

  return (
    <div className="message-wrapper message-assistant-wrapper">
      <div className="research-assistant-label">Semagist</div>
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
      />

      {!effectiveInFlight && !!msg.followUps?.length && ['completed', 'partial'].includes(msg.status || '') && (
        <div className="follow-up-questions" aria-label="Continue this research discussion">
          {msg.followUps.map(question => (
            <button
              type="button"
              key={question}
              disabled={isBusy || exhausted}
              className="follow-up-question"
              onClick={() => onFollowUp(question)}
            >
              <MathText text={question} />
            </button>
          ))}
        </div>
      )}

      {!effectiveInFlight && blocks.length === 0 && !msg.content && msg.limitations && (
        <div className="alert alert-warning" role="alert"><p>{msg.limitations}</p>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry} disabled={isBusy || exhausted}>Retry question</button>
        </div>
      )}

      {msg.status === 'cancelled' && !effectiveInFlight && (
        <div className="message-stopped" role="status">
          <p className="description">Response stopped.</p>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry} disabled={isBusy || exhausted}>Retry question</button>
        </div>
      )}
      {(msg.error || msg.status === 'failed') ? (
        <div className="alert alert-danger message-error" role="alert">
          <p>{msg.error || 'Request failed'}</p>
          <button
            type="button"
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
  onFollowUp,
  exhausted = false,
  onSelectEvidence,
  onJump,
  onSaveAnswer,
  onFeedback,
  onRetry,
  isBusy,
  activeStep,
  paperTitle,
}) => {
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const bottomAnchorRef = useRef<HTMLDivElement>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const [revealTick, setRevealTick] = useState('');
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
    <div className="conversation-container">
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
          <div className="starter-hero-icon" aria-hidden="true">
            <IconBookOpen size={24} strokeWidth={1.5} />
          </div>
          <h2 className="starter-hero-title">Explore this paper</h2>
          <p className="starter-hero-description">
            Ask for an explanation, a derivation, or a comparison with related research.
          </p>
          <p className="starter-hero-footnote">
            Every claim links directly to supporting paragraphs in the active arXiv paper.
          </p>
        </section>
      ) : (
        <div className="messages-list">
          {messages.map((msg, index) => {
            if (msg.role === 'user') {
              return (
                <div key={msg.id} className="message-wrapper message-user-wrapper">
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
                    <p className="message-text">{msg.content}</p>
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
                onFollowUp={onFollowUp}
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
