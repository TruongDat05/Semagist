/**
 * Display answers and link them to the corresponding evidence.
 *
 * Show backend-validated answer blocks for completed, partial, or
 * evidence_only outcomes. Link evidence_ids to evidence cards and display
 * the actual model, fallback reason, or limitations when available.
 */

import React, { useId, useState } from 'react';
import { AnswerBlock, EvidenceItem } from '../api/types';
import { answerProvenance, evidenceFor, sortCitationIdsByPaperOrder } from '../api/research-evidence';
import { cleanMarkdownContent, MarkdownRenderer } from './MarkdownRenderer';
import {
  IconCopy,
  IconCheck,
  IconBookmark,
  IconJump,
  IconSparkles,
  IconExternalLink,
  IconRefresh,
  IconThumbUp,
  IconThumbDown,
} from './Icons';

export interface AnswerProps {
  answerBlocks: AnswerBlock[];
  evidence: EvidenceItem[];
  fallbackReason?: string | null;
  limitations?: string | null;
  onSelectEvidence?: (evidenceId: string) => void;
  onSaveAnswer?: (text: string) => void;
  onJump?: (item: EvidenceItem) => void;
  feedbackVote?: 'like' | 'dislike' | null;
  onFeedback?: (vote: 'like' | 'dislike') => void;
  onRegenerate?: () => void;
  fallbackText?: string;
  isStreaming?: boolean;
  activeStreamingBlockIndex?: number;
  isReasoningPause?: boolean;
  paperTitle?: string;
}

export const Answer: React.FC<AnswerProps> = ({
  answerBlocks,
  evidence,
  fallbackReason,
  limitations,
  onSelectEvidence,
  onSaveAnswer,
  onJump,
  feedbackVote = null,
  onFeedback,
  onRegenerate,
  fallbackText,
  isStreaming = false,
  activeStreamingBlockIndex = -1,
  paperTitle,
}) => {
  const equationScope = useId();
  const [copied, setCopied] = useState(false);
  const [saved, setSaved] = useState(false);

  const hasBlocks = answerBlocks && answerBlocks.length > 0;
  const hasFallbackText = Boolean(fallbackText && fallbackText.trim());

  if (!hasBlocks && !hasFallbackText) {
    return null;
  }

  const fullAnswerText = hasBlocks
    ? answerBlocks.map((b, idx) => (idx === 0 ? cleanMarkdownContent(b.text) : b.text)).filter(Boolean).join('\n\n')
    : cleanMarkdownContent(fallbackText || '');

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(fullAnswerText);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // fallback
    }
  };

  const handleSave = () => {
    if (onSaveAnswer && fullAnswerText) {
      onSaveAnswer(fullAnswerText);
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    }
  };

  const rawCitationIds = [...new Set(answerBlocks.flatMap(block => block.evidence_ids || []))].filter(id => evidenceFor(evidence, id));
  const citationIds = sortCitationIdsByPaperOrder(rawCitationIds, evidence);
  const citationLabels = Object.fromEntries(citationIds.map((id, index) => [id, index + 1]));
  const isExternalSource = (item: EvidenceItem) =>
    item.source_type === 'external' || item.source_type === 'comparison' ||
    /^ext_/.test(item.passage_id) || Boolean(item.locator.xpath?.startsWith('http'));
  const canJump = (item: EvidenceItem) => !isExternalSource(item) &&
    item.source_type !== 'calculation' && !/^(img_|chat_|mem_|profile_)/.test(item.passage_id);
  const handleCitationClick = (id: string) => {
    const source = evidenceFor(evidence, id);
    if (source && canJump(source) && onJump) onJump(source);
    else if (onSelectEvidence) onSelectEvidence(id);
    else if (source && isExternalSource(source)) {
      const url = source.source_url || source.locator.xpath || '';
      if (/^https?:\/\//i.test(url)) window.open(url, '_blank', 'noopener,noreferrer');
    }
  };

  const rawLimitations = (limitations || '')
    .replace(/\s*Search queries checked:[\s\S]*$/i, '')
    .replace(/\bLiterature coverage is bounded\.?\s*/gi, '')
    .trim();
  const actionableLimitations = hasBlocks ? '' : rawLimitations;
  const sanitizedFallbackReason = fallbackReason || null;

  return (
    <article className="card answer-card" aria-label="Generated Answer">
      <header className="answer-header">
        <div className="answer-title-group">
          <IconSparkles size={16} className="assistant-avatar-icon" />
          <h2 className="card-title">Semagist</h2>
        </div>


      </header>

      {sanitizedFallbackReason ? (
        <div className="alert alert-warning" role="note">
          {sanitizedFallbackReason}
        </div>
      ) : null}

      <div className="answer-content">
        {hasBlocks ? (
          <>
            {answerBlocks.map((block, idx) => {
              const isBlockStreaming = idx === activeStreamingBlockIndex;
              // Include any evidence_ids not already present in block text once the block finishes streaming
              const unmentionedEids = isBlockStreaming
                ? []
                : (block.evidence_ids || []).filter((eid) => !block.text.includes(`[${eid}]`));
              const blockText = unmentionedEids.length > 0
                ? `${block.text} ${unmentionedEids.map((id) => `[${id}]`).join(' ')}`
                : block.text;

              return (
                <div key={idx} className="answer-block-item">
                  {answerProvenance(block, evidence) !== 'Current paper' && (idx === 0 || answerProvenance(block, evidence) !== answerProvenance(answerBlocks[idx - 1], evidence)) && (
                    <span className="answer-provenance">{answerProvenance(block, evidence)}</span>
                  )}
                  <MarkdownRenderer
                    content={blockText}
                    streaming={isBlockStreaming}
                    equationContext={isBlockStreaming ? block.text : fullAnswerText}
                    equationScope={equationScope}
                    onCitationClick={handleCitationClick}
                    citationEvidence={evidence}
                    paperTitle={paperTitle}
                    citationLabels={citationLabels}
                  />
                </div>
              );
            })}
            {activeStreamingBlockIndex >= 0 && (
              <div className="pl-deep-reveal-status" role="status" aria-live="polite">
                <span className="pl-deep-reveal-dot" aria-hidden="true" />
                <span>Showing the response…</span>
              </div>
            )}
          </>
        ) : (
          <MarkdownRenderer
            content={fallbackText || ''}
            equationContext={fullAnswerText}
            equationScope={equationScope}
            onCitationClick={handleCitationClick}
            citationEvidence={evidence}
            paperTitle={paperTitle}
            citationLabels={Object.fromEntries(
              sortCitationIdsByPaperOrder(evidence.map((item) => item.passage_id), evidence).map((id, index) => [id, index + 1]),
            )}
            streaming={isStreaming}
          />
        )}
      </div>

      {actionableLimitations ? (
        <p className="description answer-limitations" role="note">
          {actionableLimitations}
        </p>
      ) : null}

      <div className="answer-response-footer" hidden={isStreaming && citationIds.length === 0}>
        {!isStreaming && citationIds.length > 0 ? (
          <details className="answer-references">
            <summary className="answer-references-summary">
              {citationIds.length} {citationIds.length === 1 ? 'reference' : 'references'}
            </summary>
            <ol className="answer-references-list">
              {citationIds.map((id) => {
                const item = evidenceFor(evidence, id);
                if (!item) return null;
                const title = item.source_title || paperTitle || item.section_heading || '';
                const section = item.section_heading || item.section_path || '';
                const displayLabel = !isExternalSource(item) && section ? section : title;
                const fullTooltip = [title, section].filter(Boolean).join(' · ');
                const url = item.source_url && /^https?:\/\//.test(item.source_url)
                  ? item.source_url
                  : item.locator?.xpath && /^https?:\/\//.test(item.locator.xpath)
                    ? item.locator.xpath
                    : null;
                return (
                  <li key={id} className="answer-reference-item">
                    <button
                      type="button"
                      className="answer-reference-badge"
                      onClick={() => handleCitationClick(id)}
                      aria-label={`Preview reference ${citationLabels[id]}`}
                    >
                      [{citationLabels[id]}]
                    </button>
                    <span className="answer-reference-title" title={fullTooltip}>{displayLabel}</span>
                    {url ? (
                      <a href={url} target="_blank" rel="noopener noreferrer" className="answer-reference-link" aria-label="Open source">
                        <IconExternalLink size={11} />
                      </a>
                    ) : onJump && canJump(item) ? (
                      <button type="button" className="answer-reference-link" onClick={() => onJump(item)} aria-label="Jump to source">
                        <IconJump size={11} />
                      </button>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          </details>
        ) : <span />}
        <div className="answer-bottom-actions" hidden={isStreaming}>
          <button
            type="button"
            className="action-btn"
            onClick={handleCopy}
            title={copied ? 'Copied to clipboard' : 'Copy answer'}
            aria-label={copied ? 'Answer copied' : 'Copy answer to clipboard'}
          >
            {copied ? <IconCheck size={14} className="text-success" /> : <IconCopy size={14} />}
            <span className="action-label">{copied ? 'Copied' : 'Copy'}</span>
          </button>

          {onSaveAnswer ? (
            <button
              type="button"
              className="action-btn"
              onClick={handleSave}
              title={saved ? 'Saved to notes' : 'Save to notes'}
              aria-label={saved ? 'Answer saved' : 'Save answer to local notes'}
            >
              {saved ? <IconCheck size={14} className="text-success" /> : <IconBookmark size={14} />}
              <span className="action-label">{saved ? 'Saved' : 'Save'}</span>
            </button>
          ) : null}

          {onRegenerate ? (
            <button
              type="button"
              className="action-btn"
              onClick={onRegenerate}
              title="Regenerate response"
              aria-label="Regenerate response"
            >
              <IconRefresh size={13.5} />
              <span className="action-label">Regenerate</span>
            </button>
          ) : null}

          {onFeedback ? (
            <>
              <button
                type="button"
                className={`action-btn ${feedbackVote === 'like' ? 'is-voted-like' : ''}`}
                aria-pressed={feedbackVote === 'like'}
                onClick={() => onFeedback('like')}
                title="Helpful answer"
                aria-label="Helpful answer"
              >
                <IconThumbUp size={13.5} />
                <span className="action-label">Like</span>
              </button>
              <button
                type="button"
                className={`action-btn ${feedbackVote === 'dislike' ? 'is-voted-dislike' : ''}`}
                aria-pressed={feedbackVote === 'dislike'}
                onClick={() => onFeedback('dislike')}
                title="Unhelpful answer"
                aria-label="Unhelpful answer"
              >
                <IconThumbDown size={13.5} />
                <span className="action-label">Dislike</span>
              </button>
            </>
          ) : null}
        </div>
      </div>
    </article>
  );
};
