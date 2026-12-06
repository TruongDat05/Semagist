import { useId, useState } from 'react';
import { ChevronDown, Paperclip, Search } from 'lucide-react';
import { useI18n } from '../i18n';
import './paper-attachments.css';

const MAX_PAPERS = 3;

export function PaperAttachments({ selected, onChange, disabled, papers }: {
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
  papers: { paper_id: string; title: string }[];
}) {
  const { t } = useI18n();
  const [query, setQuery] = useState('');
  const helpId = useId();
  if (!papers.length) return null;
  const selectedSet = new Set(selected);
  const atLimit = selected.length >= MAX_PAPERS;
  const search = query.trim().toLocaleLowerCase();
  const visiblePapers = papers.filter(paper => selectedSet.has(paper.paper_id) ||
    (paper.title || paper.paper_id).toLocaleLowerCase().includes(search));

  const attachedLabel = selected.length
    ? t(selected.length === 1 ? 'reader.attachedSingular' : 'reader.attachedPlural', { count: selected.length })
    : t('attach.btnTitle');

  return (
    <details className="pl-research-controls">
      <summary className="pl-research-summary">
        <span className="pl-research-summary-title">
          <Paperclip size={14} aria-hidden="true" />
          <span>{attachedLabel}</span>
        </span>
        <ChevronDown size={14} className="pl-research-chevron" aria-hidden="true" />
      </summary>
      <fieldset className="pl-research-body" disabled={disabled} aria-label={t('attach.dialogTitle')} aria-describedby={helpId}>
        <p id={helpId} className="pl-compare-helper">{t('attach.subtitle')}</p>
        {papers.length > 4 && <label className="pl-compare-search">
          <Search size={14} aria-hidden="true" />
          <input type="search" aria-label={t('attach.findAria')} placeholder={t('attach.findPlaceholder')} value={query} onChange={event => setQuery(event.target.value)} />
        </label>}
        <div className="pl-compare-list">
          {visiblePapers.length === 0 && <p className="pl-compare-helper">{t('attach.noMatch')}</p>}
          {visiblePapers.map(paper => {
            const checked = selectedSet.has(paper.paper_id);
            const title = paper.title.trim() || paper.paper_id;
            return (
              <label key={paper.paper_id} className={`pl-compare-item${checked ? ' is-selected' : ''}${disabled || (atLimit && !checked) ? ' is-disabled' : ''}`}>
                <input type="checkbox" className="pl-compare-checkbox" checked={checked} disabled={atLimit && !checked}
                  onChange={() => onChange(checked ? selected.filter(id => id !== paper.paper_id) : [...selected, paper.paper_id])} />
                <span className="pl-compare-item-title" title={title}>{title}</span>
              </label>
            );
          })}
        </div>
      </fieldset>
    </details>
  );
}
