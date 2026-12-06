import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MessageSquare, RefreshCw, Search, ShieldAlert, Star } from 'lucide-react';
import { useI18n } from '../i18n.tsx';
import {
  AdminApiError,
  fetchAdminReviews,
  type AdminReviewItem,
  type AdminReviewsResponse,
} from './admin-api.ts';

interface AdminReviewsPanelProps {
  token: string;
  timezone: string;
  revision: number;
  onUser: (accountId: string) => void;
}

const STAR_TIERS = [5, 4, 3, 2, 1] as const;

function reviewerInitials(fullName?: string, email?: string): string {
  const src = (fullName || email || 'U').trim();
  const parts = src.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return src.slice(0, 2).toUpperCase();
}

function renderStars(count: number, size = 14) {
  return (
    <span className="admin-reviews-stars-row" aria-hidden="true">
      {[1, 2, 3, 4, 5].map((value) => (
        <Star
          key={value}
          size={size}
          className={count >= value ? 'is-filled' : 'is-empty'}
          fill={count >= value ? 'currentColor' : 'none'}
        />
      ))}
    </span>
  );
}

export const AdminReviewsPanel: React.FC<AdminReviewsPanelProps> = ({
  token,
  timezone,
  revision,
  onUser,
}) => {
  const { locale } = useI18n();
  const isVi = locale === 'vi';

  const copy = useMemo(
    () =>
      isVi
        ? {
            avgScoreLabel: 'Điểm đánh giá trung bình',
            outOfFive: '/ 5',
            usersRated: (n: number) => `${n.toLocaleString()} người dùng đánh giá`,
            withCommentsCount: (n: number) => `${n.toLocaleString()} có bình luận`,
            onePerUser: 'Mỗi tài khoản chỉ đánh giá 1 lần',
            filterAll: 'Tất cả',
            starWord: 'sao',
            withCommentsFilter: 'Có bình luận',
            searchPlaceholder: 'Tìm theo tên, email hoặc nội dung bình luận…',
            searchAria: 'Tìm kiếm đánh giá người dùng',
            refresh: 'Làm mới',
            loading: 'Đang tải danh sách đánh giá…',
            loadError: 'Không thể tải đánh giá người dùng.',
            retry: 'Thử lại',
            emptyAll: 'Chưa có người dùng nào gửi đánh giá.',
            emptyFiltered: 'Không có đánh giá nào khớp bộ lọc hiện tại.',
            noWrittenComment: 'Người dùng chấm sao không kèm nhận xét.',
            openUserAria: (name: string) => `Mở chi tiết tài khoản ${name}`,
            pageStatus: (page: number, total: number) => `Trang ${page} · ${total.toLocaleString()} đánh giá`,
            prev: 'Trước',
            next: 'Sau',
            reviewsCount: (n: number) => `${n.toLocaleString()} đánh giá`,
          }
        : {
            avgScoreLabel: 'Average user score',
            outOfFive: '/ 5',
            usersRated: (n: number) => `${n.toLocaleString()} ${n === 1 ? 'user rated' : 'users rated'}`,
            withCommentsCount: (n: number) => `${n.toLocaleString()} with comments`,
            onePerUser: 'One review per registered user',
            filterAll: 'All',
            starWord: 'Stars',
            withCommentsFilter: 'With comments',
            searchPlaceholder: 'Search user name, email, or comment…',
            searchAria: 'Search user reviews',
            refresh: 'Refresh',
            loading: 'Loading user reviews…',
            loadError: 'Unable to load user reviews.',
            retry: 'Retry',
            emptyAll: 'No users have submitted an account review yet.',
            emptyFiltered: 'No user reviews match the current filter.',
            noWrittenComment: 'Rated without a written comment.',
            openUserAria: (name: string) => `Open user drawer for ${name}`,
            pageStatus: (page: number, total: number) => `Page ${page} · ${total.toLocaleString()} reviews`,
            prev: 'Previous',
            next: 'Next',
            reviewsCount: (n: number) => `${n.toLocaleString()} ${n === 1 ? 'review' : 'reviews'}`,
          },
    [isVi],
  );

  const [starFilter, setStarFilter] = useState<number | null>(null);
  const [hasCommentOnly, setHasCommentOnly] = useState(false);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const [data, setData] = useState<AdminReviewsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef<AbortController | null>(null);
  const limit = 50;

  const loadReviews = useCallback(async () => {
    requestRef.current?.abort();
    const controller = new AbortController();
    requestRef.current = controller;
    setLoading(true);
    setError(null);
    try {
      const result = await fetchAdminReviews(
        token,
        {
          star: starFilter ?? undefined,
          has_comment: hasCommentOnly || undefined,
          q: search.trim() || undefined,
          limit,
          offset: page * limit,
        },
        controller.signal,
      );
      if (!controller.signal.aborted) {
        setData(result);
      }
    } catch (err) {
      if (!controller.signal.aborted && !(err instanceof DOMException && err.name === 'AbortError')) {
        setError(err instanceof AdminApiError ? err.detail : copy.loadError);
      }
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [token, starFilter, hasCommentOnly, search, page, copy.loadError]);

  useEffect(() => {
    void loadReviews();
    return () => requestRef.current?.abort();
  }, [loadReviews, revision]);

  const summary = data?.summary ?? {
    average_rating: 0,
    total_reviews: 0,
    with_comment_count: 0,
    star_counts: { '5': 0, '4': 0, '3': 0, '2': 0, '1': 0 },
  };

  const groupedTiers = useMemo(() => {
    const items = data?.items ?? [];
    const tiers = starFilter ? [starFilter] : [...STAR_TIERS];
    return tiers
      .map((tier) => ({
        star: tier,
        items: items.filter((item) => item.rating === tier),
      }))
      .filter((group) => group.items.length > 0);
  }, [data?.items, starFilter]);

  const formatTimestamp = (ts: number) => {
    try {
      return new Date(ts * 1000).toLocaleString(isVi ? 'vi-VN' : 'en-GB', {
        timeZone: timezone,
        day: '2-digit',
        month: 'short',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return new Date(ts * 1000).toISOString().slice(0, 16).replace('T', ' ');
    }
  };

  const renderReviewCard = (item: AdminReviewItem) => {
    const displayName = item.full_name || item.email;
    return (
      <article key={item.id} className="admin-review-card">
        <div className="admin-review-card-top">
          <button
            type="button"
            className="admin-review-author"
            aria-label={copy.openUserAria(displayName)}
            onClick={() => onUser(item.owner_id)}
          >
            <span className="admin-review-avatar" aria-hidden="true">
              {reviewerInitials(item.full_name, item.email)}
            </span>
            <span className="admin-review-author-copy">
              <strong>{displayName}</strong>
              {item.full_name && <small>{item.email}</small>}
            </span>
          </button>

          <div className="admin-review-card-meta">
            <span className="admin-review-star-badge">
              {renderStars(item.rating, 13)}
              <span>{item.rating}.0</span>
            </span>
            <time className="admin-review-date">{formatTimestamp(item.created_at)}</time>
          </div>
        </div>

        <p className={`admin-review-body ${item.comment.trim() ? '' : 'is-empty'}`}>
          {item.comment.trim() || copy.noWrittenComment}
        </p>
      </article>
    );
  };

  return (
    <div className="admin-panel-stack admin-reviews-root">
      {/* Shopee-inspired Hero Summary & 5-to-1 Star Distribution */}
      <section className="admin-card admin-reviews-summary-card" aria-label={copy.avgScoreLabel}>
        <div className="admin-reviews-score-pillar">
          <span className="admin-reviews-kicker">{copy.avgScoreLabel}</span>
          <div className="admin-reviews-score-row">
            <strong className="admin-reviews-score-value">
              {summary.total_reviews > 0 ? summary.average_rating.toFixed(1) : '0.0'}
            </strong>
            <span className="admin-reviews-score-denom">{copy.outOfFive}</span>
          </div>
          {renderStars(Math.round(summary.average_rating), 18)}
          <div className="admin-reviews-score-stats">
            <strong>{copy.usersRated(summary.total_reviews)}</strong>
            <span>
              {copy.withCommentsCount(summary.with_comment_count)} · {copy.onePerUser}
            </span>
          </div>
        </div>

        <div className="admin-reviews-bars" role="group" aria-label="Rating breakdown">
          {STAR_TIERS.map((star) => {
            const count = summary.star_counts[String(star) as '5' | '4' | '3' | '2' | '1'] ?? 0;
            const pct = summary.total_reviews > 0 ? Math.round((count / summary.total_reviews) * 100) : 0;
            const active = starFilter === star;
            return (
              <button
                key={star}
                type="button"
                className={`admin-reviews-bar-row ${active ? 'is-active' : ''}`}
                aria-pressed={active}
                onClick={() => {
                  setStarFilter((prev) => (prev === star ? null : star));
                  setPage(0);
                }}
              >
                <span className="admin-reviews-bar-label">
                  <span>{star}</span>
                  <Star size={12} fill="currentColor" aria-hidden="true" />
                </span>
                <span className="admin-reviews-bar-track" aria-hidden="true">
                  <span className="admin-reviews-bar-fill" style={{ width: `${pct}%` }} />
                </span>
                <span className="admin-reviews-bar-count">
                  {count.toLocaleString()} <small>({pct}%)</small>
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Wrapping Filter Chips + Search Bar */}
      <section className="admin-card admin-reviews-feed-card">
        <div className="admin-reviews-toolbar">
          <div className="admin-reviews-chips" role="group" aria-label="Filter reviews by star rating">
            <button
              type="button"
              className={`admin-reviews-chip ${starFilter === null ? 'is-active' : ''}`}
              aria-pressed={starFilter === null}
              onClick={() => {
                setStarFilter(null);
                setPage(0);
              }}
            >
              <span>
                {copy.filterAll} ({summary.total_reviews.toLocaleString()})
              </span>
            </button>

            {STAR_TIERS.map((star) => {
              const count = summary.star_counts[String(star) as '5' | '4' | '3' | '2' | '1'] ?? 0;
              const active = starFilter === star;
              return (
                <button
                  key={star}
                  type="button"
                  className={`admin-reviews-chip ${active ? 'is-active' : ''}`}
                  aria-pressed={active}
                  onClick={() => {
                    setStarFilter((prev) => (prev === star ? null : star));
                    setPage(0);
                  }}
                >
                  <Star size={12} fill={active ? 'currentColor' : 'none'} aria-hidden="true" />
                  <span>
                    {star} {isVi ? copy.starWord : star === 1 ? 'Star' : copy.starWord} ({count.toLocaleString()})
                  </span>
                </button>
              );
            })}

            <button
              type="button"
              className={`admin-reviews-chip is-comment-chip ${hasCommentOnly ? 'is-active' : ''}`}
              aria-pressed={hasCommentOnly}
              onClick={() => {
                setHasCommentOnly((v) => !v);
                setPage(0);
              }}
            >
              <MessageSquare size={12} aria-hidden="true" />
              <span>
                {copy.withCommentsFilter} ({summary.with_comment_count.toLocaleString()})
              </span>
            </button>
          </div>

          <div className="admin-reviews-search-row">
            <div className="admin-search-box" style={{ flex: 1, minWidth: 210 }}>
              <Search size={14} aria-hidden="true" />
              <input
                type="search"
                aria-label={copy.searchAria}
                placeholder={copy.searchPlaceholder}
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(0);
                }}
              />
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={loading}
              onClick={() => void loadReviews()}
            >
              <RefreshCw size={13} aria-hidden="true" />
              <span>{copy.refresh}</span>
            </button>
          </div>
        </div>

        {error && (
          <div className="admin-banner is-danger" role="alert">
            <ShieldAlert size={16} aria-hidden="true" />
            <div className="admin-banner-copy">
              <span>{error}</span>
            </div>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadReviews()}>
              {copy.retry}
            </button>
          </div>
        )}

        {loading && !data ? (
          <div className="admin-reviews-empty" role="status">
            {copy.loading}
          </div>
        ) : groupedTiers.length === 0 ? (
          <div className="admin-reviews-empty">
            {summary.total_reviews === 0 && !search.trim() && !hasCommentOnly && starFilter === null
              ? copy.emptyAll
              : copy.emptyFiltered}
          </div>
        ) : (
          <div className="admin-reviews-groups" aria-busy={loading}>
            {groupedTiers.map((group) => {
              const tierCount =
                starFilter === null
                  ? summary.star_counts[String(group.star) as '5' | '4' | '3' | '2' | '1'] ?? group.items.length
                  : group.items.length;
              return (
                <section
                  key={group.star}
                  className="admin-reviews-group"
                  aria-label={`${group.star} ${copy.starWord}`}
                >
                  <header className="admin-reviews-group-head">
                    <div className="admin-reviews-group-title">
                      {renderStars(group.star, 14)}
                      <strong>
                        {group.star} {isVi ? copy.starWord : group.star === 1 ? 'Star' : copy.starWord}
                      </strong>
                    </div>
                    <span className="admin-pill">{copy.reviewsCount(tierCount)}</span>
                  </header>
                  <div className="admin-reviews-list">{group.items.map(renderReviewCard)}</div>
                </section>
              );
            })}
          </div>
        )}

        {data && data.total > limit && (
          <div className="admin-pagination">
            <span className="admin-hint">{copy.pageStatus(page + 1, data.total)}</span>
            <div className="admin-row-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={page === 0 || loading}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
              >
                {copy.prev}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={loading || (page + 1) * limit >= data.total}
                onClick={() => setPage((p) => p + 1)}
              >
                {copy.next}
              </button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
};
