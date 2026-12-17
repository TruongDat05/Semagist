import React, { useEffect, useRef, useState } from 'react';
import { BookOpen, Bookmark, BookmarkCheck, ExternalLink, FileCheck2 } from 'lucide-react';
import { useI18n } from '../i18n';
import { formatDisplayDate } from '../storage';
import { MathText } from './MathText';
import type { Paper } from '../types';

interface PaperCardProps {
  paper: Paper;
  isSaved: boolean;
  onOpen: (paper: Paper) => void;
  onToggleSave: (paper: Paper) => void;
  categoryNames?: Map<string, string>;
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

export const PaperCard: React.FC<PaperCardProps> = ({
  paper,
  isSaved,
  onOpen,
  onToggleSave,
  categoryNames,
}) => {
  const { t, locale } = useI18n();
  const cardRef = useRef<HTMLElement>(null);
  const [revealed, setRevealed] = useState<boolean>(
    () => typeof IntersectionObserver === 'undefined' || prefersReducedMotion(),
  );

  useEffect(() => {
    if (revealed) return;
    const node = cardRef.current;
    if (!node || typeof IntersectionObserver === 'undefined') {
      setRevealed(true);
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (!entry) return;
        if (entry.isIntersecting || entry.boundingClientRect.top < window.innerHeight) {
          setRevealed(true);
          observer.disconnect();
        }
      },
      { threshold: 0.02, rootMargin: '32px 0px -8px 0px' },
    );

    observer.observe(node);

    // Fallback so cards never remain hidden if an observer callback is throttled.
    const fallbackTimer = window.setTimeout(() => {
      setRevealed(true);
      observer.disconnect();
    }, 450);

    return () => {
      window.clearTimeout(fallbackTimer);
      observer.disconnect();
    };
  }, [revealed]);

  const secondaryCategories = paper.categories.filter((c) => c !== paper.primary_category);
  const visibleSecondary = secondaryCategories.slice(0, 2);
  const extraCount = secondaryCategories.length - visibleSecondary.length;

  const visibleAuthors = paper.authors.slice(0, 4);
  const extraAuthors = paper.authors.length - visibleAuthors.length;
  const formattedDate = formatDisplayDate(paper.published, locale);

  return (
    <article
      ref={cardRef}
      className={`paper-card reveal-ready ${revealed ? 'is-revealed' : ''}`}
      data-paper-id={paper.id}
    >
      <div className="paper-card-top">
        <div className="paper-categories" aria-label={t('filter.categories')}>
          {paper.primary_category && (
            <span
              className="cat-chip cat-chip-primary"
              title={categoryNames?.get(paper.primary_category) || paper.primary_category}
            >
              {paper.primary_category}
            </span>
          )}
          {visibleSecondary.map((cat) => (
            <span
              key={cat}
              className="cat-chip"
              title={categoryNames?.get(cat) || cat}
            >
              {cat}
            </span>
          ))}
          {extraCount > 0 && (
            <span className="cat-chip cat-chip-more" title={secondaryCategories.slice(2).join(', ')}>
              +{extraCount}
            </span>
          )}
        </div>

        {paper.html_url && <span className="verified-html-pill" title={t('catalog.htmlLinkedTitle')}>
          <FileCheck2 size={13} strokeWidth={1.75} aria-hidden="true" />
          <span>{t('workspace.htmlEditionPill')}</span>
        </span>}
      </div>

      <h3 className="paper-title" translate="no">
        <button
          type="button"
          className="paper-title-btn"
          onClick={() => onOpen(paper)}
        >
          <MathText text={paper.title} />
        </button>
      </h3>

      <div className="paper-meta-line">
        <span className="paper-authors" title={paper.authors.join(', ')} translate="no">
          {visibleAuthors.length > 0 ? visibleAuthors.join(', ') : t('catalog.authorsUnlisted')}
          {extraAuthors > 0 ? t('catalog.moreAuthors', { count: extraAuthors }) : ''}
        </span>
      </div>

      <p className="paper-abstract" translate="no"><MathText text={paper.abstract} /></p>

      <div className="paper-submeta">
        <span className="paper-id-mono">arXiv:{paper.id}</span>
        {formattedDate && (
          <>
            <span aria-hidden="true" className="meta-dot">·</span>
            <time dateTime={paper.published}>{formattedDate}</time>
          </>
        )}
      </div>

      <footer className="paper-card-footer">
        <div className="paper-primary-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onOpen(paper)}
          >
            <BookOpen size={15} strokeWidth={1.75} aria-hidden="true" />
            <span>{t('workspace.readPaper')}</span>
          </button>

          <button
            type="button"
            className={`btn btn-secondary ${isSaved ? 'is-saved' : ''}`}
            aria-pressed={isSaved}
            aria-label={t(isSaved ? 'catalog.removeAria' : 'catalog.saveAria', { title: paper.title })}
            onClick={() => onToggleSave(paper)}
          >
            {isSaved ? (
              <BookmarkCheck size={15} strokeWidth={1.75} aria-hidden="true" />
            ) : (
              <Bookmark size={15} strokeWidth={1.75} aria-hidden="true" />
            )}
            <span>{isSaved ? t('workspace.saved') : t('workspace.save')}</span>
          </button>
        </div>

        <div className="paper-external-links">
          {paper.html_url && <a
            href={paper.html_url}
            target="_blank"
            rel="noopener noreferrer"
            className="ext-link"
            aria-label={t('catalog.htmlAria', { id: paper.id })}
          >
            <span>HTML</span>
            <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
          </a>}
          <a
            href={paper.abstract_url}
            target="_blank"
            rel="noopener noreferrer"
            className="ext-link"
            aria-label={t('catalog.abstractAria', { id: paper.id })}
          >
            <span>{t('nb.viewArxiv')}</span>
            <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
          </a>
        </div>
      </footer>
    </article>
  );
};
