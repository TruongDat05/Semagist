import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  Check,
  Download,
  ExternalLink,
  FileText,
  GitBranch,
  Link2,
  LoaderCircle,
  Plus,
  RefreshCw,
  Rss,
  SlidersHorizontal,
  Sparkles,
  Star,
  Upload,
  X,
} from 'lucide-react';
import { requestJson } from '../api';
import { useI18n } from '../i18n';
import { formatDisplayDate, libraryInventory } from '../storage';
import type { ReaderPassage, ResearchWorkSummary as Work } from '../types';
import { MathText } from './MathText';
import { formatSourceStatus, formatStemError, getStemCopy, type StemCopy } from './stem-i18n';

export type Config = {
  sources: string[];
  library: boolean;
  import: boolean;
  feed: boolean;
  overview: boolean;
  overview_ai: boolean;
  cc_reader: boolean;
  workspace_reader?: boolean;
  resources: boolean;
  reviews: boolean;
};

type Link = {
  url: string;
  kind: string;
  version_id: string;
  name?: string;
  relationship?: string;
  license?: string;
  access?: string;
  updated?: string | null;
  fork?: boolean;
  stars?: number | null;
  downloads?: number | null;
  section?: string;
};

type Excerpt = ReaderPassage & {
  version_id: string;
  text: string;
  url: string;
  section: string;
};

type SavedSearch = { id: string; query: string };
type FeedEvent = { id: string; item: Work; reason: string };
type Preview = Link & {
  revision?: string;
  notes?: { kind: string; url: string; fields: Record<string, string> }[];
};

const api = '/api/v1/';
const OVERVIEW_TOPICS = ['contribution', 'method', 'findings', 'limitations'] as const;
const MAX_FEED_TOPICS = 12;

type FeedPreset = {
  query: string;
  code?: string;
  label: string;
  labelVi?: string;
};

const FEED_DISCIPLINES: FeedPreset[] = [
  { query: 'cs.AI', code: 'cs.AI', label: 'Artificial Intelligence', labelVi: 'Trí tuệ nhân tạo' },
  { query: 'cs.LG', code: 'cs.LG', label: 'Machine Learning', labelVi: 'Học máy' },
  { query: 'cs.CL', code: 'cs.CL', label: 'NLP & Language', labelVi: 'Ngôn ngữ & LLM' },
  { query: 'cs.CV', code: 'cs.CV', label: 'Computer Vision', labelVi: 'Thị giác máy tính' },
  { query: 'stat.ML', code: 'stat.ML', label: 'Statistical ML', labelVi: 'Học máy thống kê' },
  { query: 'quant-ph', code: 'quant-ph', label: 'Quantum Physics', labelVi: 'Vật lý lượng tử' },
  { query: 'hep-th', code: 'hep-th', label: 'High Energy Theory', labelVi: 'Vật lý năng lượng cao' },
  { query: 'math.OC', code: 'math.OC', label: 'Optimization', labelVi: 'Tối ưu hóa' },
  { query: 'math.AG', code: 'math.AG', label: 'Algebraic Geometry', labelVi: 'Hình học đại số' },
  { query: 'eess.SP', code: 'eess.SP', label: 'Signal Processing', labelVi: 'Xử lý tín hiệu' },
  { query: 'q-bio.QM', code: 'q-bio.QM', label: 'Quant. Biology', labelVi: 'Sinh học định lượng' },
  { query: 'q-fin.RM', code: 'q-fin.RM', label: 'Quant. Finance', labelVi: 'Tài chính định lượng' },
  { query: 'econ.EM', code: 'econ.EM', label: 'Econometrics', labelVi: 'Kinh tế lượng' },
];

const FEED_TRACKS: FeedPreset[] = [
  { query: 'transformer language models', label: 'Transformers & LLMs', labelVi: 'Transformers & LLMs' },
  { query: 'diffusion models', label: 'Diffusion Models', labelVi: 'Mô hình khuếch tán' },
  { query: 'quantum error correction', label: 'Quantum Error Correction', labelVi: 'Sửa lỗi lượng tử' },
  { query: 'graph neural networks', label: 'Graph Neural Networks', labelVi: 'Mạng nơ-ron đồ thị' },
  { query: 'causal inference', label: 'Causal Inference', labelVi: 'Suy luận nhân quả' },
  { query: 'protein folding', label: 'Protein Structure', labelVi: 'Cấu trúc protein' },
];

function formatCompactCount(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

type OverviewResult = {
  version_id: string;
  evidence: Partial<Record<(typeof OVERVIEW_TOPICS)[number], { text: string }>>;
};

function useTask(copy: StemCopy) {
  const ref = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [isError, setIsError] = useState(false);

  useEffect(() => () => ref.current?.abort(), []);

  async function run(fn: (signal: AbortSignal) => Promise<string | void>) {
    ref.current?.abort();
    const controller = (ref.current = new AbortController());
    setBusy(true);
    setMessage('');
    setIsError(false);
    try {
      const nextMsg = await fn(controller.signal);
      if (!controller.signal.aborted) {
        setMessage(nextMsg || '');
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setIsError(true);
        setMessage(formatStemError(err, copy));
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return {
    run,
    busy,
    message,
    isError,
    clear: () => {
      setMessage('');
      setIsError(false);
    },
  };
}

function LinkPreview({ link, copy }: { link: Link; copy: StemCopy }) {
  const { run, busy, message, isError } = useTask(copy);
  const [data, setData] = useState<Preview>();

  const isDiscovered = Boolean(link.relationship);
  const kindLabel =
    link.kind === 'forum'
      ? 'OpenReview'
      : link.kind === 'repository'
        ? 'GitHub'
        : `Hugging Face · ${link.kind}`;

  const provenanceLabel =
    link.relationship === 'arxiv_tag'
      ? copy.sourceHfBadge
      : link.relationship === 'arxiv_mention'
        ? copy.sourceGithubBadge
        : copy.sourceAbstractBadge;

  const displayInfo: Preview | undefined = data ?? (isDiscovered ? link : undefined);

  return (
    <div className="stem-link-row">
      <div className="stem-link-head">
        <div className="stem-link-meta">
          <span className={`stem-mini-tag ${link.kind === 'repository' ? 'is-strong' : ''}`}>
            {kindLabel}
          </span>
          <span className="stem-mini-tag is-muted">{provenanceLabel}</span>
          <a href={link.url} target="_blank" rel="noopener noreferrer" className="stem-link-url">
            <span>{link.name || link.url.replace(/^https?:\/\//, '')}</span>
            <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
          </a>
        </div>
        {!isDiscovered && (
          <button
            type="button"
            className="stem-chip-btn"
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                setData(undefined);
                const result = await requestJson<Preview>(
                  api + 'versions/' + link.version_id + '/link-preview',
                  signal,
                  { url: link.url, forum: link.kind === 'forum' },
                );
                signal.throwIfAborted();
                setData(result);
                if (result.notes?.length === 0) return copy.noResults;
              })
            }
          >
            {busy && <LoaderCircle size={12} className="spin-icon" aria-hidden="true" />}
            <span>{copy.checkPublicDetails}</span>
          </button>
        )}
      </div>

      {message && (
        <p className={`stem-inline-msg ${isError ? 'is-error' : ''}`} role="status">
          {message}
        </p>
      )}

      {displayInfo && !displayInfo.notes && (
        <div className="stem-preview-pills">
          {typeof displayInfo.stars === 'number' && (
            <span className="stem-mini-tag is-metric" title={`${displayInfo.stars} ${copy.starsLabel}`}>
              <Star size={11} strokeWidth={1.9} aria-hidden="true" />
              <span>{formatCompactCount(displayInfo.stars)}</span>
            </span>
          )}
          {typeof displayInfo.downloads === 'number' && displayInfo.downloads > 0 && (
            <span
              className="stem-mini-tag is-metric"
              title={`${displayInfo.downloads.toLocaleString()} ${copy.downloadsLabel}`}
            >
              <Download size={11} strokeWidth={1.9} aria-hidden="true" />
              <span>{formatCompactCount(displayInfo.downloads)}</span>
            </span>
          )}
          {displayInfo.fork && <span className="stem-mini-tag">fork</span>}
          {displayInfo.access && <span className="stem-mini-tag">{displayInfo.access}</span>}
          {displayInfo.license && displayInfo.license !== 'unknown' && (
            <span className="stem-mini-tag">
              {copy.license}: {displayInfo.license}
            </span>
          )}
          {displayInfo.updated && <span className="stem-mini-tag">{displayInfo.updated.slice(0, 10)}</span>}
          {displayInfo.revision && <span className="stem-mini-tag">{displayInfo.revision.slice(0, 8)}</span>}
        </div>
      )}

      {data?.notes && data.notes.length > 0 && (
        <div className="stem-review-list">
          {data.notes.map((note) => (
            <blockquote key={note.url} className="stem-review-card">
              <div className="stem-review-head">
                <a href={note.url} target="_blank" rel="noopener noreferrer">
                  OpenReview · {note.kind.replace(/_/g, ' ')}
                  <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
                </a>
              </div>
              {Object.entries(note.fields).map(([key, value]) => (
                <p key={key} className="stem-review-field">
                  <strong>{key}:</strong> {value}
                </p>
              ))}
            </blockquote>
          ))}
        </div>
      )}
    </div>
  );
}

type ToolTab =
  | null
  | 'overview_ai'
  | 'excerpts'
  | 'links'
  | 'versions'
  | 'references'
  | 'citations'
  | 'related';

export function StemDetails({
  item,
  config,
  jump,
  select,
}: {
  item: Work;
  config: Config;
  jump?: (target: ReaderPassage) => void;
  select: (w: Work) => void;
}) {
  const { locale, t } = useI18n();
  const copy = getStemCopy(locale);
  const { run, busy, message, isError, clear } = useTask(copy);

  const [activeTab, setActiveTab] = useState<ToolTab>(null);
  const [list, setList] = useState<Work[]>([]);
  const [assets, setAssets] = useState<Link[]>([]);
  const [quotes, setQuotes] = useState<Excerpt[]>([]);
  const [aiOverview, setAiOverview] = useState<OverviewResult>();

  const path = api + 'works/' + item.work_id + '/';
  const isArxiv = item.record.source === 'arxiv';
  const isOpenAlex = item.record.source === 'openalex';

  const topicLabels: Record<(typeof OVERVIEW_TOPICS)[number], string> = {
    contribution: copy.topicContribution,
    method: copy.topicMethod,
    findings: copy.topicFindings,
    limitations: copy.topicLimitations,
  };

  function toggleTab(next: Exclude<ToolTab, null>, loader?: () => void) {
    if (activeTab === next) {
      setActiveTab(null);
      clear();
      return;
    }
    setActiveTab(next);
    clear();
    loader?.();
  }

  function loadEdge(edge: 'versions' | 'references' | 'citations' | 'related') {
    setList([]);
    void run(async (signal) => {
      const response = await requestJson<Work[] | { items: Work[]; status: string }>(
        path + edge,
        signal,
      );
      signal.throwIfAborted();
      const works = Array.isArray(response) ? response : response.items;
      setList(works);
      if (!Array.isArray(response) && !['empty', 'success'].includes(response.status)) {
        return formatSourceStatus(response.status, copy);
      }
      if (!works.length) return copy.noResults;
    });
  }

  function loadLinks() {
    setAssets([]);
    void run(async (signal) => {
      const requests: Promise<Link[]>[] = [];
      if (config.resources) {
        requests.push(requestJson<Link[]>(path + 'resources?discover=true', signal));
      }
      if (config.reviews) {
        requests.push(requestJson<Link[]>(path + 'reviews', signal));
      }
      const raw = (await Promise.all(requests))
        .flat()
        .filter((l) => l.version_id === item.version.id);
      signal.throwIfAborted();
      const deduped = new Map<string, Link>();
      for (const link of raw) {
        const key = link.url.toLowerCase();
        if (!deduped.has(key)) deduped.set(key, link);
      }
      const found = Array.from(deduped.values());
      setAssets(found);
      if (!found.length) return copy.noResourcesFound;
    });
  }

  function loadExcerpts() {
    setQuotes([]);
    void run(async (signal) => {
      const canSections =
        ['quote', 'fetch', 'parse', 'cache', 'reader', 'figure'].every(
          (k) => item.access[k]?.outcome === 'allow',
        ) &&
        (Boolean(item.version.html) || Boolean(config.workspace_reader));
      const result = await requestJson<{ evidence: Excerpt[] }>(
        api + 'versions/' + item.version.id + '/overviews?sections=' + canSections,
        signal,
        {},
      );
      signal.throwIfAborted();
      const current = result.evidence.filter((e) => e.version_id === item.version.id);
      setQuotes(current);
      if (!current.length) return copy.noResults;
    });
  }

  function generateAiOverview() {
    void run(async (signal) => {
      const data = await requestJson<OverviewResult>(
        api + 'versions/' + item.version.id + '/abstract-overview',
        signal,
        {},
      );
      signal.throwIfAborted();
      if (data.version_id !== item.version.id) throw Error('edition_mismatch');
      setAiOverview(data);
    });
  }

  const hasAnyTool = isArxiv || isOpenAlex;
  if (!hasAnyTool) return null;

  return (
    <div className="stem-tools">
      <div className="stem-tool-bar" role="group" aria-label={copy.title}>
        {isArxiv && item.abstract && config.overview_ai && (
          <button
            type="button"
            className={`stem-tool-btn ${activeTab === 'overview_ai' ? 'is-active' : ''}`}
            aria-expanded={activeTab === 'overview_ai'}
            onClick={() => toggleTab('overview_ai')}
          >
            <Sparkles size={13} strokeWidth={1.75} aria-hidden="true" />
            <span>{copy.aiOverview}</span>
          </button>
        )}

        {isArxiv && config.overview && (
          <button
            type="button"
            className={`stem-tool-btn ${activeTab === 'excerpts' ? 'is-active' : ''}`}
            aria-expanded={activeTab === 'excerpts'}
            onClick={() => toggleTab('excerpts', loadExcerpts)}
          >
            <FileText size={13} strokeWidth={1.75} aria-hidden="true" />
            <span>{copy.sourceExcerpts}</span>
          </button>
        )}

        {isArxiv && (config.resources || config.reviews) && (
          <button
            type="button"
            className={`stem-tool-btn ${activeTab === 'links' ? 'is-active' : ''}`}
            aria-expanded={activeTab === 'links'}
            onClick={() => toggleTab('links', loadLinks)}
          >
            <Link2 size={13} strokeWidth={1.75} aria-hidden="true" />
            <span>{copy.linksAndReviews}</span>
          </button>
        )}

        {isArxiv && (
          <button
            type="button"
            className={`stem-tool-btn ${activeTab === 'versions' ? 'is-active' : ''}`}
            aria-expanded={activeTab === 'versions'}
            onClick={() => toggleTab('versions', () => loadEdge('versions'))}
          >
            <GitBranch size={13} strokeWidth={1.75} aria-hidden="true" />
            <span>{copy.versions}</span>
          </button>
        )}

        {isOpenAlex && (
          <>
            <button
              type="button"
              className={`stem-tool-btn ${activeTab === 'references' ? 'is-active' : ''}`}
              aria-expanded={activeTab === 'references'}
              onClick={() => toggleTab('references', () => loadEdge('references'))}
            >
              <span>{copy.references}</span>
            </button>
            <button
              type="button"
              className={`stem-tool-btn ${activeTab === 'citations' ? 'is-active' : ''}`}
              aria-expanded={activeTab === 'citations'}
              onClick={() => toggleTab('citations', () => loadEdge('citations'))}
            >
              <span>{copy.citedBy}</span>
              {item.cited_by_count != null && (
                <span className="stem-tool-count">{item.cited_by_count.toLocaleString()}</span>
              )}
            </button>
            <button
              type="button"
              className={`stem-tool-btn ${activeTab === 'related' ? 'is-active' : ''}`}
              aria-expanded={activeTab === 'related'}
              onClick={() => toggleTab('related', () => loadEdge('related'))}
            >
              <span>{copy.related}</span>
            </button>
          </>
        )}
      </div>

      {activeTab && (
        <div className="stem-drawer">
          <div className="stem-drawer-head">
            <span className="stem-drawer-title">
              {activeTab === 'overview_ai'
                ? copy.aiOverview
                : activeTab === 'excerpts'
                  ? copy.sourceExcerpts
                  : activeTab === 'links'
                    ? copy.codeAndReviews
                    : activeTab === 'versions'
                      ? copy.versions
                      : activeTab === 'references'
                        ? copy.references
                        : activeTab === 'citations'
                          ? `${copy.citedBy}${item.cited_by_count != null ? ` (${item.cited_by_count.toLocaleString()})` : ''}`
                          : copy.related}
            </span>
            <button
              type="button"
              className="stem-icon-close"
              aria-label={copy.closePanel}
              onClick={() => {
                setActiveTab(null);
                clear();
              }}
            >
              <X size={14} strokeWidth={1.75} aria-hidden="true" />
            </button>
          </div>

          {activeTab === 'overview_ai' && (
            <div className="stem-overview-body">
              <p className="stem-drawer-note">{copy.aiOverviewNotice}</p>
              {!aiOverview && (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={busy}
                  onClick={generateAiOverview}
                >
                  {busy ? (
                    <LoaderCircle size={14} className="spin-icon" aria-hidden="true" />
                  ) : (
                    <Sparkles size={14} strokeWidth={1.75} aria-hidden="true" />
                  )}
                  <span>{copy.aiOverviewRun}</span>
                </button>
              )}
              {aiOverview && (
                <dl className="stem-overview-grid">
                  {OVERVIEW_TOPICS.map((key) => {
                    const text = aiOverview.evidence[key]?.text;
                    return (
                      <div key={key} className="stem-overview-cell">
                        <dt>{topicLabels[key]}</dt>
                        <dd className={text ? undefined : 'is-empty'}>
                          {text ?? copy.aiOverviewMissing}
                        </dd>
                      </div>
                    );
                  })}
                </dl>
              )}
            </div>
          )}

          {busy && activeTab !== 'overview_ai' && (
            <div className="stem-inline-loading" role="status">
              <LoaderCircle size={14} className="spin-icon" aria-hidden="true" />
              <span>{copy.searching}</span>
            </div>
          )}

          {message && (
            <p className={`stem-inline-msg ${isError ? 'is-error' : ''}`} role="status">
              {message}
            </p>
          )}

          {activeTab === 'excerpts' && quotes.length > 0 && (
            <div className="stem-excerpt-list">
              {quotes.map((excerpt) => (
                <blockquote key={excerpt.anchor} className="stem-excerpt-card">
                  <div className="stem-excerpt-head">
                    <a href={excerpt.url} target="_blank" rel="noopener noreferrer">
                      <span>{excerpt.section}</span>
                      <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
                    </a>
                    {jump && excerpt.parser !== 'atom-1' && (
                      <button
                        type="button"
                        className="stem-chip-btn"
                        onClick={() => {
                          const { anchor, parser, span_hash, artifact_hash } = excerpt;
                          jump({ anchor, parser, span_hash, artifact_hash });
                        }}
                      >
                        <span>{t('reader.jump')}</span>
                        <ArrowRight size={12} strokeWidth={1.75} aria-hidden="true" />
                      </button>
                    )}
                  </div>
                  <p>{excerpt.text}</p>
                </blockquote>
              ))}
            </div>
          )}

          {activeTab === 'links' && assets.length > 0 && (
            <div className="stem-link-list">
              {assets.map((link) => (
                <LinkPreview key={link.url} link={link} copy={copy} />
              ))}
            </div>
          )}

          {(activeTab === 'versions' ||
            activeTab === 'references' ||
            activeTab === 'citations' ||
            activeTab === 'related') &&
            list.length > 0 && (
              <ul className="stem-edge-list">
                {list.map((w) => (
                  <li key={w.version.id}>
                    <button type="button" className="stem-edge-row" onClick={() => select(w)}>
                      <span className="stem-edge-id">{w.version.external_id}</span>
                      <span className="stem-edge-title">{w.title}</span>
                      {w.published && (
                        <span className="stem-edge-year">{w.published.slice(0, 4)}</span>
                      )}
                      <ArrowRight size={13} strokeWidth={1.75} className="stem-edge-arrow" aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
        </div>
      )}
    </div>
  );
}

export function StemFeed({
  query,
  select,
  openReader,
  canRead,
  onEventCount,
}: {
  query: string;
  select: (w: Work) => void;
  openReader?: (w: Work) => void;
  canRead?: (w: Work) => boolean;
  onEventCount?: (count: number) => void;
}) {
  const { locale } = useI18n();
  const copy = getStemCopy(locale);
  const { run, busy, message, isError } = useTask(copy);

  const [saved, setSaved] = useState<SavedSearch[]>([]);
  const [events, setEvents] = useState<FeedEvent[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [topicsOpen, setTopicsOpen] = useState(true);
  const [customOpen, setCustomOpen] = useState(false);
  const [topicDraft, setTopicDraft] = useState('');

  const searchesPath = api + 'saved-searches';
  const feedPath = api + 'feed';
  const isVi = locale === 'vi';

  const presetLabelMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const preset of [...FEED_DISCIPLINES, ...FEED_TRACKS]) {
      const text = isVi && preset.labelVi ? preset.labelVi : preset.label;
      map.set(preset.query.toLowerCase(), preset.code ? `${preset.code} · ${text}` : text);
    }
    return map;
  }, [isVi]);

  const savedByQuery = useMemo(() => {
    const map = new Map<string, SavedSearch>();
    for (const s of saved) map.set(s.query.toLowerCase(), s);
    return map;
  }, [saved]);

  async function load(signal: AbortSignal) {
    const [follows, items] = await Promise.all([
      requestJson<SavedSearch[]>(searchesPath, signal),
      requestJson<FeedEvent[]>(feedPath, signal),
    ]);
    signal.throwIfAborted();
    setSaved(follows);
    setEvents(items);
    setLoaded(true);
    onEventCount?.(items.length);
    if (follows.length > 0 && items.length > 0) {
      setTopicsOpen(false);
    }
  }

  useEffect(() => {
    void run(load);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function refreshNow(signal: AbortSignal): Promise<string | void> {
    const states = await requestJson<Record<string, string>>(feedPath + '/refresh', signal, {});
    await load(signal);
    const problems = Object.values(states).filter((x) => !['empty', 'success'].includes(x));
    if (problems.length) {
      return problems.map((s) => formatSourceStatus(s, copy)).join(', ');
    }
  }

  function followTopic(topic: string, autoRefresh = true) {
    const cleaned = topic.trim();
    if (!cleaned) return;
    if (savedByQuery.has(cleaned.toLowerCase())) return;
    if (saved.length >= MAX_FEED_TOPICS) {
      void run(async () => copy.feedLimitReached);
      return;
    }
    void run(async (signal) => {
      await requestJson(searchesPath, signal, { query: cleaned });
      if (autoRefresh) {
        return await refreshNow(signal);
      }
      await load(signal);
    });
  }

  function unfollowEntry(entry: SavedSearch) {
    void run(async (signal) => {
      await requestJson(searchesPath + '/' + entry.id, signal, undefined, false, 'DELETE');
      await load(signal);
    });
  }

  function togglePreset(preset: FeedPreset) {
    const existing = savedByQuery.get(preset.query.toLowerCase());
    if (existing) {
      unfollowEntry(existing);
    } else {
      followTopic(preset.query, true);
    }
  }

  const formatTopicName = (raw: string) => presetLabelMap.get(raw.toLowerCase()) ?? raw;
  const trimmedQuery = query.trim();
  const canFollowCurrent =
    Boolean(trimmedQuery) && !savedByQuery.has(trimmedQuery.toLowerCase()) && saved.length < MAX_FEED_TOPICS;
  const followValue = topicDraft.trim();

  return (
    <div className="stem-subpanel">
      <div className="stem-subpanel-head">
        <div>
          <h3 className="stem-subpanel-title">
            <Rss size={15} strokeWidth={1.8} aria-hidden="true" />
            <span>{copy.feedTitle}</span>
            {saved.length > 0 && (
              <span className="stem-mini-tag">
                {saved.length}/{MAX_FEED_TOPICS}
              </span>
            )}
          </h3>
          <p className="stem-subpanel-desc">{copy.feedHint}</p>
        </div>
        <div className="stem-feed-head-actions">
          {saved.length > 0 && (
            <button
              type="button"
              className="stem-chip-btn"
              aria-expanded={topicsOpen}
              onClick={() => setTopicsOpen((open) => !open)}
            >
              <SlidersHorizontal size={12} strokeWidth={1.8} aria-hidden="true" />
              <span>{topicsOpen ? copy.feedHideTopics : copy.feedManageTopics}</span>
            </button>
          )}
          <button
            type="button"
            className="stem-chip-btn"
            aria-expanded={customOpen}
            onClick={() => setCustomOpen((open) => !open)}
          >
            <Plus size={12} strokeWidth={2} aria-hidden="true" />
            <span>{copy.feedCustomTopic}</span>
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy || saved.length === 0}
            onClick={() => void run(refreshNow)}
          >
            <RefreshCw size={13} className={busy ? 'spin-icon' : undefined} aria-hidden="true" />
            <span>{copy.refreshFeed}</span>
          </button>
        </div>
      </div>

      {/* Active subscriptions strip */}
      {saved.length > 0 && (
        <div className="stem-followed-bar" aria-label={copy.followedSearches}>
          <span className="stem-followed-label">{copy.feedFollowingHeading}:</span>
          <div className="stem-followed-chips">
            {saved.map((entry) => (
              <span key={entry.id} className="stem-follow-chip">
                <span>{formatTopicName(entry.query)}</span>
                <button
                  type="button"
                  aria-label={`${copy.unfollow} ${entry.query}`}
                  title={copy.unfollow}
                  disabled={busy}
                  onClick={() => unfollowEntry(entry)}
                >
                  <X size={12} strokeWidth={2} aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Optional custom topic form (collapsed by default — zero typing required!) */}
      {customOpen && (
        <form
          className="stem-feed-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!followValue) return;
            void run(async (signal) => {
              await requestJson(searchesPath, signal, { query: followValue });
              setTopicDraft('');
              setCustomOpen(false);
              return await refreshNow(signal);
            });
          }}
        >
          <div className="stem-search-input-wrap">
            <input
              type="text"
              className="stem-text-input stem-feed-custom-input"
              maxLength={240}
              value={topicDraft}
              onChange={(e) => setTopicDraft(e.target.value)}
              placeholder={copy.followPlaceholder}
              aria-label={copy.followSearch}
            />
            {topicDraft && (
              <button
                type="button"
                className="stem-search-clear"
                aria-label={copy.clearFilter}
                onClick={() => setTopicDraft('')}
              >
                <X size={13} strokeWidth={1.9} aria-hidden="true" />
              </button>
            )}
          </div>
          <button
            type="submit"
            className="btn btn-primary btn-sm"
            disabled={busy || !followValue || saved.length >= MAX_FEED_TOPICS}
          >
            <Plus size={14} strokeWidth={1.9} aria-hidden="true" />
            <span>{copy.followSearch}</span>
          </button>
        </form>
      )}

      {/* 1-Click Curated STEM Discipline & Track Picker */}
      {(topicsOpen || saved.length === 0) && (
        <div className="stem-topic-picker">
          {canFollowCurrent && (
            <div className="stem-picker-row">
              <button
                type="button"
                className="stem-preset-chip is-accent"
                disabled={busy}
                onClick={() => followTopic(trimmedQuery, true)}
              >
                <Plus size={12} strokeWidth={2} aria-hidden="true" />
                <span>
                  {copy.feedFollowCurrent}: “{trimmedQuery}”
                </span>
              </button>
            </div>
          )}

          <div className="stem-picker-group">
            <span className="stem-picker-label">{copy.feedDisciplinesHeading}</span>
            <div className="stem-preset-grid">
              {FEED_DISCIPLINES.map((preset) => {
                const active = savedByQuery.has(preset.query.toLowerCase());
                return (
                  <button
                    key={preset.query}
                    type="button"
                    className={`stem-preset-chip ${active ? 'is-active' : ''}`}
                    aria-pressed={active}
                    disabled={busy}
                    onClick={() => togglePreset(preset)}
                  >
                    {active ? (
                      <Check size={12} strokeWidth={2.2} aria-hidden="true" />
                    ) : (
                      <Plus size={12} strokeWidth={1.9} aria-hidden="true" />
                    )}
                    <span className="stem-preset-code">{preset.code}</span>
                    <span>{isVi && preset.labelVi ? preset.labelVi : preset.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="stem-picker-group">
            <span className="stem-picker-label">{copy.feedTracksHeading}</span>
            <div className="stem-preset-grid">
              {FEED_TRACKS.map((preset) => {
                const active = savedByQuery.has(preset.query.toLowerCase());
                return (
                  <button
                    key={preset.query}
                    type="button"
                    className={`stem-preset-chip ${active ? 'is-active' : ''}`}
                    aria-pressed={active}
                    disabled={busy}
                    onClick={() => togglePreset(preset)}
                  >
                    {active ? (
                      <Check size={12} strokeWidth={2.2} aria-hidden="true" />
                    ) : (
                      <Plus size={12} strokeWidth={1.9} aria-hidden="true" />
                    )}
                    <span>{isVi && preset.labelVi ? preset.labelVi : preset.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {busy && (
        <div className="stem-inline-loading" role="status">
          <LoaderCircle size={14} className="spin-icon" aria-hidden="true" />
          <span>{copy.searching}</span>
        </div>
      )}

      {message && (
        <p className={`stem-inline-msg ${isError ? 'is-error' : ''}`} role="status">
          {message}
        </p>
      )}

      {/* Editorial Feed Stream */}
      {loaded && saved.length === 0 && events.length === 0 ? (
        <p className="stem-empty-note">{copy.emptyFeed}</p>
      ) : events.length > 0 ? (
        <div className="stem-feed-list">
          {events.map((event) => {
            const readable = Boolean(canRead?.(event.item));
            const formattedDate = event.item.published
              ? formatDisplayDate(event.item.published, locale)
              : '';
            const visibleAuthors = event.item.authors.slice(0, 4);
            const extraAuthors = event.item.authors.length - visibleAuthors.length;
            return (
              <article key={event.id} className="stem-feed-card">
                <div className="stem-feed-card-meta">
                  <div className="stem-card-badges">
                    <span className="stem-source-tag is-arxiv">{formatTopicName(event.reason)}</span>
                    <span className="stem-edition-id">{event.item.version.external_id}</span>
                    {formattedDate && (
                      <time className="stem-card-date" dateTime={event.item.published ?? undefined}>
                        {formattedDate}
                      </time>
                    )}
                  </div>
                  <button
                    type="button"
                    className="stem-icon-close"
                    aria-label={copy.dismiss}
                    title={copy.dismiss}
                    disabled={busy}
                    onClick={() =>
                      void run(async (signal) => {
                        await requestJson(feedPath + '/' + event.id + '/dismiss', signal, {});
                        await load(signal);
                      })
                    }
                  >
                    <X size={14} strokeWidth={1.8} aria-hidden="true" />
                  </button>
                </div>

                <h4 className="stem-feed-card-title" translate="no">
                  <button
                    type="button"
                    className="stem-card-title-btn"
                    onClick={() => (readable && openReader ? openReader(event.item) : select(event.item))}
                  >
                    <MathText text={event.item.title} />
                  </button>
                </h4>

                {visibleAuthors.length > 0 && (
                  <p className="stem-card-authors" translate="no">
                    {visibleAuthors.join(', ')}
                    {extraAuthors > 0 ? ` +${extraAuthors} ${copy.moreAuthors}` : ''}
                  </p>
                )}

                {event.item.abstract && (
                  <p className="stem-feed-abstract" translate="no">
                    <MathText text={event.item.abstract} />
                  </p>
                )}

                <div className="stem-feed-card-actions">
                  {readable && openReader && (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => openReader(event.item)}
                    >
                      <BookOpen size={13} strokeWidth={1.8} aria-hidden="true" />
                      <span>{copy.read}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className="stem-chip-btn"
                    onClick={() => select(event.item)}
                  >
                    <span>{copy.feedInspect}</span>
                    <ArrowRight size={12} strokeWidth={1.8} aria-hidden="true" />
                  </button>
                  <a
                    href={event.item.version.source_link.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="ext-link"
                  >
                    <span>{copy.officialSource}</span>
                    <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
                  </a>
                </div>
              </article>
            );
          })}
        </div>
      ) : loaded && saved.length > 0 && !busy ? (
        <p className="stem-empty-note">{copy.noResults}</p>
      ) : null}
    </div>
  );
}

export function StemImport({
  owner,
  onImported,
}: {
  owner: string;
  onImported?: () => void;
}) {
  const { locale } = useI18n();
  const copy = getStemCopy(locale);
  const { run, busy, message, isError } = useTask(copy);

  type Batch = {
    batch: string;
    records: ReturnType<typeof libraryInventory>;
    digest: string;
  };
  const [pending, setPending] = useState<Batch[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});

  function process(confirming: boolean) {
    void run(async (signal) => {
      const records = confirming ? [] : libraryInventory(owner);
      const batches = confirming
        ? pending
        : Array.from({ length: Math.ceil(records.length / 100) }, (_, i) => ({
            batch: crypto.randomUUID(),
            records: records.slice(i * 100, i * 100 + 100),
          }));
      const next: Batch[] = [];
      const totals: Record<string, number> = {};
      for (const batch of batches) {
        const response = await requestJson<{ states: string[]; digest: string }>(
          api + 'library/import' + (confirming ? '' : '/preview'),
          signal,
          batch,
        );
        signal.throwIfAborted();
        next.push({ ...batch, digest: response.digest });
        for (const state of response.states) {
          totals[state] = (totals[state] ?? 0) + 1;
        }
      }
      setCounts(totals);
      setPending(confirming ? [] : next);
      if (confirming) onImported?.();
      if (!next.length) return copy.noResults;
    });
  }

  return (
    <details className="stem-import-box">
      <summary className="stem-import-summary">
        <Upload size={14} strokeWidth={1.75} aria-hidden="true" />
        <span>{copy.previewImport}</span>
      </summary>
      <div className="stem-import-body">
        <p className="stem-drawer-note">{copy.importRetain}</p>
        <div className="stem-import-actions">
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => process(false)}
          >
            {busy && <LoaderCircle size={13} className="spin-icon" aria-hidden="true" />}
            <span>{copy.previewImport}</span>
          </button>
          {pending.length > 0 && Boolean(counts.ready) && (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={busy}
              onClick={() => process(true)}
            >
              <span>{copy.importEligible}</span>
            </button>
          )}
        </div>
        {(message || Object.keys(counts).length > 0) && (
          <div className={`stem-inline-msg ${isError ? 'is-error' : ''}`} role="status">
            {message && <span>{message} </span>}
            {Object.entries(counts)
              .map(([k, v]) => `${k}: ${v}`)
              .join(' · ')}
          </div>
        )}
      </div>
    </details>
  );
}
