import React, { useState, useRef, useEffect } from 'react';
import { IconSend, IconStop, IconImage, IconSparkles } from './Icons';
import { ComposerAttachment } from './useAgentRun';
import {extractClipboardImages, MAX_IMAGES, prepareImage, validateImageRequest} from '../api/image-input';
export {prepareImage} from '../api/image-input';
import { CHAT_TOKEN_LIMIT } from '../api/types';

export interface ComposerProps {
  onSend: (text: string, attachments?: ComposerAttachment[]) => void;
  onStop: () => void;
  isBusy: boolean;
  disabled?: boolean;
  draftText?: string;
  onDraftChange?: (text: string) => void;
  placeholder?: string;
  tokensUsed?: number;
  tokenLimit?: number;
  exhausted?: boolean;
  usageEstimated?: boolean;
  deepResearch?: boolean;
  onToggleDeepResearch?: (next: boolean) => void;
  locale?: string;
}

const DEEP_RESEARCH_COPY: Record<string, { label: string; active: string; tooltip: string }> = {
  en: {
    label: 'Deep Research',
    active: 'Deep Research active',
    tooltip: 'Enables deeper thinking and more thorough source verification. May take longer and consume more usage.',
  },
  vi: {
    label: 'Nghiên cứu sâu',
    active: 'Đang bật Nghiên cứu sâu',
    tooltip: 'Bật suy luận sâu hơn và kiểm chứng nguồn kỹ lưỡng hơn. Có thể mất nhiều thời gian và tiêu tốn nhiều hạn mức hơn.',
  },
  fr: {
    label: 'Recherche approfondie',
    active: 'Recherche approfondie active',
    tooltip: 'Active un raisonnement plus approfondi et une vérification plus rigoureuse des sources. Peut prendre plus de temps et consommer davantage de crédits.',
  },
  de: {
    label: 'Tiefe Recherche',
    active: 'Tiefe Recherche aktiv',
    tooltip: 'Aktiviert tieferes Denken und eine gründlichere Quellenprüfung. Kann länger dauern und mehr Nutzung verbrauchen.',
  },
  zh: {
    label: '深度研究',
    active: '已启用深度研究',
    tooltip: '启用更深入的推理与更严格的来源核验。可能耗时更长并消耗更多额度。',
  },
  es: {
    label: 'Investigación profunda',
    active: 'Investigación profunda activa',
    tooltip: 'Activa un razonamiento más profundo y una verificación más rigurosa de las fuentes. Puede tardar más y consumir más uso.',
  },
};

function resolveDeepResearchCopy(locale?: string) {
  const raw = (locale || (typeof navigator !== 'undefined' ? navigator.language : 'en') || 'en').toLowerCase().split('-')[0];
  return DEEP_RESEARCH_COPY[raw] || DEEP_RESEARCH_COPY.en;
}

export const Composer: React.FC<ComposerProps> = ({ onSend, onStop, isBusy, disabled = false,
  draftText, onDraftChange, placeholder = 'Ask about this paper…',
  tokensUsed = 0, tokenLimit = CHAT_TOKEN_LIMIT, exhausted = false,
  deepResearch = false, onToggleDeepResearch, locale,
}) => {
  const [internal, setInternal] = useState('');
  const [error, setError] = useState('');
  const [attachments, setAttachments] = useState<ComposerAttachment[]>([]);
  const [preparing, setPreparing] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const attaching = useRef(false);
  const [tooltipOpen, setTooltipOpen] = useState(false);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const composing = useRef(false);
  const value = draftText ?? internal;
  const update = (text: string) => { setInternal(text); onDraftChange?.(text); };
  const deepCopy = resolveDeepResearchCopy(locale);
  useEffect(() => { if (textarea.current) { textarea.current.style.height = 'auto'; textarea.current.style.height = `${Math.min(150, Math.max(34, textarea.current.scrollHeight))}px`; } }, [value]);

  const attach = async (files: File[]) => {
    if (isBusy || disabled || exhausted || attaching.current || !files.length) return;
    attaching.current = true; setPreparing(true); setError('');
    try {
      if (attachments.length + files.length > MAX_IMAGES) throw new Error('Attach at most 5 images.');
      const next = [...attachments, ...await Promise.all(files.map(prepareImage))];
      validateImageRequest({images:next.map(image=>({name:image.name,data_url:image.dataUrl!}))});
      setAttachments(next);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not prepare this image.'); }
    finally { attaching.current=false; setPreparing(false); }
  };
  const send = () => {
    if (isBusy) { onStop(); return; }
    if (disabled || exhausted || preparing || (!value.trim() && attachments.length === 0)) return;
    const outgoingText = value.trim() || (locale === 'vi' ? 'Phân tích hình ảnh đính kèm trong ngữ cảnh bài báo này.' : 'Analyze the attached image(s) in the context of this paper.');
    const outgoingAttachments = attachments.length ? [...attachments] : undefined;
    setAttachments([]);
    update('');
    setError('');
    if (outgoingAttachments) onSend(outgoingText, outgoingAttachments);
    else onSend(outgoingText);
  };
  const used = Math.min(tokenLimit, Math.max(0, tokensUsed));
  const usedRatio = used / Math.max(1, tokenLimit);
  const nearFull = usedRatio >= 0.9;
  const pctLeft = Math.max(0, Math.min(100, Math.round(((tokenLimit - used) / Math.max(1, tokenLimit)) * 100)));
  const windowLeftText = `${pctLeft}% window left`;
  const label = exhausted ? `${windowLeftText} · Start a new session` : windowLeftText;
  return <footer className="composer-container" aria-label="Message Composer"
    onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); void attach(Array.from(event.dataTransfer.files)); }}>
    <div className="composer-box">
      <input ref={input} type="file" accept="image/png,image/jpeg,image/webp" multiple hidden aria-label="Attach research images" onChange={event=>{void attach(Array.from(event.target.files || []));event.target.value='';}} />
      {attachments.length>0 && <div className="composer-image-previews">{attachments.map(image=><div key={image.id}><img src={image.dataUrl} alt={image.name}/><button type="button" aria-label={`Remove ${image.name}`} disabled={isBusy} onClick={()=>setAttachments(current=>current.filter(i=>i.id!==image.id))}>×</button></div>)}</div>}
      <label htmlFor="semagist-composer-input" className="sr-only">Ask a research question</label>
      <textarea id="semagist-composer-input" ref={textarea} className="composer-textarea" value={value} onChange={event => update(event.target.value)} onInput={event => update(event.currentTarget.value)}
        onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
        onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && !composing.current) { event.preventDefault(); send(); } }}
        onPaste={event => {
      const files = extractClipboardImages(event.clipboardData);
      if (files.length) {
        event.preventDefault();
        void attach(files);
      }
    }}
        placeholder={placeholder} rows={1} maxLength={1024} disabled={disabled || exhausted} aria-label="Ask a question about this paper" />
      <div className="composer-toolbar">
        <div className="composer-tools">
          <button type="button" className="composer-icon-action-btn" disabled={disabled || exhausted || isBusy || preparing} onClick={()=>input.current?.click()} aria-label="Upload figure or diagram" title="Attach up to 5 images (512 KiB each, 1600 KiB total after preparation)"><IconImage size={16} /></button>
          <div
            className="composer-deep-research-wrap"
            onMouseEnter={() => setTooltipOpen(true)}
            onMouseLeave={() => setTooltipOpen(false)}
          >
            <button
              type="button"
              role="switch"
              aria-checked={Boolean(deepResearch)}
              aria-describedby="semagist-deep-research-tooltip"
              className={`composer-deep-research-btn ${deepResearch ? 'is-active' : ''}`}
              disabled={disabled || exhausted || isBusy}
              onClick={() => onToggleDeepResearch?.(!deepResearch)}
              onFocus={() => setTooltipOpen(true)}
              onBlur={() => setTooltipOpen(false)}
              onKeyDown={event => {
                if (event.key === 'Escape') setTooltipOpen(false);
              }}
            >
              <IconSparkles size={13.5} />
              <span>{deepCopy.label}</span>
              {deepResearch && <span className="composer-deep-research-dot" aria-hidden="true" />}
            </button>
            <span
              id="semagist-deep-research-tooltip"
              role="tooltip"
              className={`composer-deep-research-tooltip ${tooltipOpen ? 'is-visible' : ''}`}
            >
              {deepCopy.tooltip}
            </span>
          </div>
        </div>
        <div className="composer-actions">
          <div className={`token-meter ${nearFull ? 'token-meter-warning' : ''}`} role="meter" tabIndex={0} aria-label="Session context" aria-valuemin={0} aria-valuemax={tokenLimit} aria-valuenow={used} aria-valuetext={label} title={windowLeftText}>
            <svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="11.5" className="token-track" />
              <circle cx="16" cy="16" r="11.5" className="token-progress" pathLength="100" strokeDasharray={`${usedRatio * 100} 100`} /></svg>
            <span className="token-meter-tooltip" role="tooltip">{windowLeftText}</span>
          </div>
          <button type="button" className={`composer-btn ${isBusy ? 'composer-btn-stop' : 'composer-btn-send'}`} onClick={send}
            disabled={!isBusy && (disabled || exhausted || preparing || (!value.trim() && attachments.length === 0))} aria-label={isBusy ? 'Stop generating response' : 'Send question'}>
            {isBusy ? <IconStop size={13} /> : <IconSend size={14} />}
          </button>
        </div>
      </div>
    </div>
    {error && <p className="description text-warning" role="alert">{error}</p>}
    {exhausted || nearFull ? <p className="context-notice" role="status">{exhausted ? 'Context đã hết. Vui lòng tạo session mới.' : 'Context sắp hết. Vui lòng tạo session mới.'}</p> : <div className="composer-hint">{deepResearch ? deepCopy.active : 'Enter sends · Shift+Enter adds a line'}</div>}
  </footer>;
};
