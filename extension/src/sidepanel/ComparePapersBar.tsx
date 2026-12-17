import React, { useMemo, useState } from 'react';
import { IconCheck, IconClose, IconPaperclip, IconSearch } from './Icons';

export interface ComparisonPaperOption {
  paperId: string;
  title: string;
  arxivId?: string;
}

export interface ComparePapersBarProps {
  papers: ComparisonPaperOption[];
  selectedIds: string[];
  onToggle: (paperId: string) => void;
  onClear: () => void;
  disabled?: boolean;
  maxSelected?: number;
}

export const ComparePapersBar: React.FC<ComparePapersBarProps> = ({
  papers,
  selectedIds,
  onToggle,
  onClear,
  disabled = false,
  maxSelected = 3,
}) => {
  const [query, setQuery] = useState('');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return papers;
    return papers.filter(
      (p) =>
        p.title.toLowerCase().includes(q) ||
        (p.arxivId && p.arxivId.toLowerCase().includes(q))
    );
  }, [papers, query]);

  if (papers.length === 0) return null;

  const selectedPapers = papers.filter((p) => selectedIds.includes(p.paperId));

  return (
    <div className="compare-papers-bar">
      <details className="compare-papers-details">
        <summary className="compare-papers-summary">
          <span className="compare-papers-summary-left">
            <IconPaperclip size={13} className="compare-papers-icon" />
            <span>Compare papers</span>
            {selectedIds.length > 0 && (
              <span className="compare-papers-count" aria-label={`${selectedIds.length} comparison papers attached`}>
                {selectedIds.length}/{maxSelected}
              </span>
            )}
          </span>
          <span className="compare-papers-summary-hint">
            {selectedIds.length > 0 ? 'Attached' : `Up to ${maxSelected}`}
          </span>
        </summary>

        <div className="compare-papers-drawer">
          {papers.length > 4 && (
            <div className="compare-papers-search-wrap">
              <IconSearch size={13} className="compare-papers-search-icon" />
              <input
                type="search"
                className="compare-papers-search"
                placeholder="Filter indexed papers..."
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="Filter comparison papers"
              />
            </div>
          )}

          <div className="compare-papers-list" role="group" aria-label="Indexed papers for comparison">
            {filtered.length === 0 ? (
              <p className="compare-papers-empty">No matching papers found.</p>
            ) : (
              filtered.map((paper) => {
                const isSelected = selectedIds.includes(paper.paperId);
                const limitReached = !isSelected && selectedIds.length >= maxSelected;
                return (
                  <button
                    key={paper.paperId}
                    type="button"
                    className={`compare-paper-option ${isSelected ? 'is-selected' : ''}`}
                    disabled={disabled || limitReached}
                    aria-pressed={isSelected}
                    onClick={() => onToggle(paper.paperId)}
                    title={paper.title}
                  >
                    <span className="compare-paper-check" aria-hidden="true">
                      {isSelected && <IconCheck size={11} strokeWidth={2.5} />}
                    </span>
                    <span className="compare-paper-title">{paper.title}</span>
                    {paper.arxivId && <span className="compare-paper-id">{paper.arxivId}</span>}
                  </button>
                );
              })
            )}
          </div>

          {selectedIds.length > 0 && (
            <div className="compare-papers-footer">
              <span className="compare-papers-limit-note">
                Agent will cross-reference {selectedIds.length} attached {selectedIds.length === 1 ? 'paper' : 'papers'}.
              </span>
              <button
                type="button"
                className="compare-papers-clear-btn"
                onClick={onClear}
                disabled={disabled}
              >
                Clear
              </button>
            </div>
          )}
        </div>
      </details>

      {selectedPapers.length > 0 && (
        <div className="compare-papers-pills" aria-label="Attached comparison papers">
          {selectedPapers.map((paper) => (
            <span key={paper.paperId} className="compare-paper-pill" title={paper.title}>
              <span className="compare-paper-pill-text">{paper.title}</span>
              <button
                type="button"
                className="compare-paper-pill-remove"
                aria-label={`Remove ${paper.title}`}
                onClick={() => onToggle(paper.paperId)}
                disabled={disabled}
              >
                <IconClose size={11} />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
};
