type Citation = 'apa' | 'ieee' | 'mla' | 'bibtex' | 'plain';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  BookOpen,
  Bookmark,
  BookmarkCheck,
  Check,
  ChevronDown,
  Compass,
  Copy,
  Download,
  ExternalLink,
  Folder,
  Link2,
  LoaderCircle,
  Quote,
  Rss,
  Search,
  SlidersHorizontal,
  Tag,
  X,
} from 'lucide-react';
import { requestJson } from '../api';
import { useI18n } from '../i18n';
import { formatDisplayDate } from '../storage';
import type { Paper, ReaderPassage, ResearchWorkSummary as Work } from '../types';
import { MathText } from './MathText';
import { StemDetails, StemFeed, StemImport, type Config } from './StemDetails';
import {
  formatSourceStatus,
  formatStemError,
  getStemCopy,
  localizeStemGroup,
  type StemCopy,
} from './stem-i18n';
import './stem.css';

type Membership = {
  item: Work;
  revision: number;
  deleted: boolean;
  tags: string[];
  collection: string;
  scroll_ratio: number | null;
  status: string;
};

type SearchResults = {
  items: Work[];
  source_status: Record<string, string>;
  partial: boolean;
  next_offset: number | null;
};

export type StemViewTab = 'search' | 'saved' | 'feed';
export type StemSourceOption = 'arxiv' | 'openalex' | 'combined' | 'crossref';
export type StemSearchMode = 'all' | 'ti' | 'au';
export type StemConfig = Config;
type ViewTab = StemViewTab;
type SourceOption = StemSourceOption;
type SortMode = 'relevance' | 'newest' | 'oldest';

export function isExternalDoiQuery(raw: string): boolean {
  const trimmed = (raw || '').trim();
  if (!trimmed || /10\.48550\/arxiv\./i.test(trimmed)) return false;
  return /^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)?10\.\d{4,9}\/\S+$/i.test(trimmed);
}

export function getAvailableStemSources(config?: Config): SourceOption[] {
  if (!config) return ['arxiv'];
  const list: SourceOption[] = [];
  if (config.sources.includes('arxiv')) list.push('arxiv');
  if (config.sources.includes('openalex')) {
    list.push('openalex', 'combined');
  }
  if (config.sources.includes('crossref')) list.push('crossref');
  return list;
}

export function stemSourceLabel(source: string, copy: StemCopy): string {
  switch (source) {
    case 'openalex':
      return copy.sourceOpenalex;
    case 'crossref':
      return copy.sourceCrossref;
    case 'combined':
      return copy.sourceCombined;
    default:
      return copy.sourceArxiv;
  }
}

const api = '/api/v1/';

function toReaderPaper(item: Work, config: Config): Paper | null {
  const { version: v } = item;
  if (item.record.source !== 'arxiv') return null;
  if (v.html && v.html.url !== 'https://arxiv.org/html/' + v.external_id) return null;
  const granted =
    Boolean(v.html) &&
    ['reader', 'cache', 'fetch', 'parse', 'figure'].every(
      (action) => item.access[action]?.outcome === 'allow',
    );
  if (!granted && !config.cc_reader && !config.workspace_reader) return null;
  return {
    id: v.external_id,
    title: item.title,
    authors: item.authors,
    abstract: item.abstract ?? '',
    published: item.published ?? '',
    updated: null,
    categories: item.categories,
    primary_category: item.categories[0] ?? '',
    html_url: v.html?.url ?? '',
    abstract_url: v.source_link.url,
  };
}

function statusLabelFor(status: string, copy: StemCopy): string {
  switch (status) {
    case 'reading':
      return copy.statusReading;
    case 'completed':
      return copy.statusCompleted;
    case 'archived':
      return copy.statusArchived;
    default:
      return copy.statusUnread;
  }
}

function sourceDisplayName(source: string, copy: StemCopy): string {
  return stemSourceLabel(source, copy);
}

export function StemDiscovery({
  owner,
  onOpen,
  embedded = false,
  initialConfig,
  externalView,
  externalSource,
  externalMode,
  externalQuery,
  externalField,
  externalSort,
  searchSeq = 0,
  onSelectQuery,
  onSortChange,
  onFieldChange,
}: {
  owner: string;
  onOpen: (paper: Paper, passage?: ReaderPassage) => void;
  embedded?: boolean;
  initialConfig?: Config;
  externalView?: ViewTab;
  externalSource?: SourceOption;
  externalMode?: StemSearchMode;
  externalQuery?: string;
  externalField?: string;
  externalSort?: SortMode;
  searchSeq?: number;
  onSelectQuery?: (q: string) => void;
  onSortChange?: (sort: SortMode) => void;
  onFieldChange?: (field: string) => void;
}) {
  const { locale } = useI18n();
  const copy = getStemCopy(locale);

  const [config, setConfig] = useState<Config | undefined>(initialConfig);
  const [groups, setGroups] = useState<Record<string, Record<string, string>>>({});
  const [activeView, setActiveView] = useState<ViewTab>(externalView ?? 'search');

  // Search filters
  const [source, setSource] = useState<SourceOption>(externalSource ?? 'arxiv');
  const [field, setField] = useState(externalField ?? '');
  const [mode, setMode] = useState<'all' | 'ti' | 'au'>(externalMode ?? 'all');
  const [sort, setSort] = useState<SortMode>(externalSort ?? 'relevance');
  const [q, setQ] = useState(externalQuery ?? '');

  // Results & library state
  const [rows, setRows] = useState<Work[]>([]);
  const [nextUrl, setNextUrl] = useState<string>();
  const [members, setMembers] = useState<Membership[]>([]);
  const [membersLoaded, setMembersLoaded] = useState(false);
  const [feedEventCount, setFeedEventCount] = useState(0);

  // Saved library local filters
  const [savedFilter, setSavedFilter] = useState('');
  const [savedCollection, setSavedCollection] = useState('');
  const [savedStatus, setSavedStatus] = useState('');

  // Per-card UI state
  const [expandedAbstracts, setExpandedAbstracts] = useState<Record<string, boolean>>({});
  const [openCiteId, setOpenCiteId] = useState<string | null>(null);
  const [citeStyle, setCiteStyle] = useState<Citation>('apa');
  const [editingMemberId, setEditingMemberId] = useState<string | null>(null);
  const [savingIds, setSavingIds] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);

  // Request states
  const [searching, setSearching] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'info' | 'warn' | 'error' | 'ok'; text: string } | null>(null);
  const searchAbortRef = useRef<AbortController | null>(null);
  const libraryAbortRef = useRef<AbortController | null>(null);
  const actionAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        const cfg = initialConfig ?? await requestJson<Config>(api + 'discovery/sources', controller.signal);
        if (controller.signal.aborted) return;
        setConfig(cfg);
        const taxonomy = await requestJson<Record<string, Record<string, string>>>(
          api + 'discovery/taxonomy',
          controller.signal,
        );
        if (!controller.signal.aborted) setGroups(taxonomy);
      } catch {
        if (!controller.signal.aborted) {
          setNotice({ kind: 'error', text: copy.errGeneric });
        }
      }
    };
    void load();
    return () => {
      controller.abort();
      searchAbortRef.current?.abort();
      libraryAbortRef.current?.abort();
      actionAbortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialConfig]);

  const prevExternalSourceRef = useRef<SourceOption | undefined>(externalSource);
  const lastSearchSeqRef = useRef<number>(-1);
  useEffect(() => {
    if (!embedded) return;
    const nextView = externalView ?? 'search';
    const nextSource = externalSource ?? 'arxiv';
    const nextMode = externalMode ?? 'all';
    const nextQ = externalQuery ?? '';
    const nextField = externalField ?? '';
    const nextSort = externalSort ?? 'relevance';

    setActiveView(nextView);
    setSource(nextSource);
    setMode(nextMode);
    setQ(nextQ);
    setField(nextField);
    setSort(nextSort);

    if (prevExternalSourceRef.current !== nextSource) {
      prevExternalSourceRef.current = nextSource;
      searchAbortRef.current?.abort();
      setSearching(false);
      setRows([]);
      setNextUrl(undefined);
      setNotice(null);
    }

    if (nextView === 'saved') {
      if (config?.library && !membersLoaded) {
        void refreshLibrary().catch(() => {});
      }
      return;
    }
    if (nextView === 'feed') return;

    const trimmed = nextQ.trim();
    const shouldTrigger =
      lastSearchSeqRef.current === -1
        ? Boolean(searchSeq > 0 || trimmed || (nextSource === 'arxiv' && nextField))
        : searchSeq !== lastSearchSeqRef.current;
    if (shouldTrigger) {
      lastSearchSeqRef.current = searchSeq;
      if (trimmed || (nextSource === 'arxiv' && nextField)) {
        void runSearch({
          q: trimmed,
          source: nextSource,
          mode: nextMode,
          field: nextField,
          sort: nextSort,
        });
      } else {
        searchAbortRef.current?.abort();
        setSearching(false);
        setRows([]);
        setNextUrl(undefined);
        setNotice(null);
      }
    } else if (lastSearchSeqRef.current === -1) {
      lastSearchSeqRef.current = searchSeq;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [embedded, config, searchSeq, externalView, externalSource, externalMode, externalQuery, externalField, externalSort]);

  async function refreshLibrary(signal?: AbortSignal) {
    if (!config?.library) return [];
    const ownController = signal ? null : new AbortController();
    if (ownController) {
      libraryAbortRef.current?.abort();
      libraryAbortRef.current = ownController;
    }
    const activeSignal = signal ?? ownController!.signal;
    const result: Membership[] = [];
    for (;;) {
      const batch = await requestJson<Membership[]>(
        api + 'library/items?include_deleted=true&offset=' + result.length,
        activeSignal,
      );
      result.push(...batch);
      if (batch.length < 100) break;
    }
    activeSignal.throwIfAborted();
    setMembers(result);
    setMembersLoaded(true);
    return result;
  }

  async function runSearch(override?: {
    url?: string;
    q?: string;
    source?: SourceOption;
    field?: string;
    mode?: 'all' | 'ti' | 'au';
    sort?: SortMode;
  }) {
    const targetUrl = override?.url;
    const targetQ = (override?.q ?? q).trim();
    const targetSource = override?.source ?? source;
    const targetField = override?.field ?? field;
    const targetMode = override?.mode ?? mode;
    const targetSort = override?.sort ?? sort;

    if (!targetUrl && !targetQ && !(targetSource === 'arxiv' && targetField)) {
      setNotice({ kind: 'error', text: copy.errInvalidQuery });
      return;
    }

    searchAbortRef.current?.abort();
    const controller = (searchAbortRef.current = new AbortController());
    setSearching(true);
    setNotice(null);
    setActiveView('search');

    try {
      if (!targetUrl) {
        setNextUrl(undefined);
        setRows([]);
      }
      const params = new URLSearchParams({
        q: targetQ,
        source: targetSource,
        sort: targetSort,
      });
      if (targetSource === 'arxiv') {
        if (targetField) params.set('field', targetField);
        if (targetMode !== 'all') params.set('mode', targetMode);
      }
      const path = targetUrl ?? api + 'discovery/search?' + params.toString();
      const result: SearchResults =
        targetSource === 'crossref'
          ? {
              items: [
                await requestJson<Work>(api + 'imports/doi/resolve', controller.signal, {
                  doi: targetQ,
                }),
              ],
              partial: false,
              next_offset: null,
              source_status: { crossref: 'success' },
            }
          : await requestJson<SearchResults>(path, controller.signal);

      controller.signal.throwIfAborted();

      setRows((prev) => [
        ...new Map(
          [...(targetUrl ? prev : []), ...result.items].map((w) => [w.version.id, w]),
        ).values(),
      ]);

      setNextUrl(
        result.next_offset
          ? path.split('&offset=')[0] + '&offset=' + result.next_offset
          : undefined,
      );

      if (result.partial) {
        const details = Object.entries(result.source_status)
          .filter(([, st]) => !['success', 'empty'].includes(st))
          .map(([k, st]) => `${sourceDisplayName(k, copy)}: ${formatSourceStatus(st, copy)}`)
          .join(' · ');
        setNotice({
          kind: 'warn',
          text: details ? `${copy.partialPrefix} (${details})` : copy.partialPrefix,
        });
      } else if (!result.items.length) {
        setNotice({ kind: 'info', text: copy.empty });
      }

      if (config?.library && !membersLoaded) {
        void refreshLibrary(controller.signal).catch(() => {});
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setNotice({ kind: 'error', text: formatStemError(err, copy) });
      }
    } finally {
      if (!controller.signal.aborted) setSearching(false);
    }
  }

  async function toggleSaveItem(item: Work, member?: Membership) {
    if (!config?.library) return;
    const versionId = item.version.id;
    const inLibrary = Boolean(member && !member.deleted);
    setSavingIds((prev) => ({ ...prev, [versionId]: true }));
    try {
      const controller = new AbortController();
      await requestJson(api + 'library/sync', controller.signal, {
        op: crypto.randomUUID(),
        version_id: versionId,
        revision: member?.revision ?? 0,
        deleted: inLibrary,
        tags: member?.tags ?? [],
        collection: member?.collection ?? '',
        status: member?.status ?? 'unread',
      });
      await refreshLibrary();
    } catch (err) {
      const status =
        err && typeof err === 'object' && 'status' in err
          ? (err as { status: number }).status
          : 0;
      if (status === 409) {
        await refreshLibrary().catch(() => {});
      }
      setNotice({ kind: 'error', text: formatStemError(err, copy) });
    } finally {
      setSavingIds((prev) => {
        const next = { ...prev };
        delete next[versionId];
        return next;
      });
    }
  }

  async function updateMemberMetadata(
    item: Work,
    member: Membership,
    collection: string,
    tags: string[],
    status: string,
  ) {
    const versionId = item.version.id;
    setSavingIds((prev) => ({ ...prev, [versionId]: true }));
    try {
      const controller = new AbortController();
      await requestJson(api + 'library/sync', controller.signal, {
        op: crypto.randomUUID(),
        version_id: versionId,
        revision: member.revision,
        deleted: false,
        collection,
        tags,
        status,
      });
      await refreshLibrary();
      setEditingMemberId(null);
    } catch (err) {
      const code =
        err && typeof err === 'object' && 'status' in err
          ? (err as { status: number }).status
          : 0;
      if (code === 409) await refreshLibrary().catch(() => {});
      setNotice({ kind: 'error', text: formatStemError(err, copy) });
    } finally {
      setSavingIds((prev) => {
        const next = { ...prev };
        delete next[versionId];
        return next;
      });
    }
  }

  async function handleExportCitation(
    versionId: string,
    format: Citation | 'ris',
    copyOnly = false,
  ) {
    actionAbortRef.current?.abort();
    const controller = (actionAbortRef.current = new AbortController());
    try {
      const body = await requestJson<string>(
        api + 'versions/' + versionId + '/export?format=' + format,
        controller.signal,
        undefined,
        true,
      );
      controller.signal.throwIfAborted();
      if (copyOnly || format === 'plain' || format === 'apa' || format === 'ieee' || format === 'mla') {
        await navigator.clipboard.writeText(body);
        setCopiedId(`${versionId}:cite`);
        setNotice({ kind: 'ok', text: copy.copied });
        window.setTimeout(() => setCopiedId((cur) => (cur === `${versionId}:cite` ? null : cur)), 2000);
        return;
      }
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([body], { type: 'text/plain;charset=utf-8' }));
      a.download = versionId + (format === 'ris' ? '.ris' : '.bib');
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch (err) {
      if (!controller.signal.aborted) {
        setNotice({ kind: 'error', text: formatStemError(err, copy) });
      }
    }
  }

  async function copyPlainText(text: string, tokenKey: string, confirmText: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(tokenKey);
      setNotice({ kind: 'ok', text: confirmText });
      window.setTimeout(() => setCopiedId((cur) => (cur === tokenKey ? null : cur)), 2000);
    } catch {
      setNotice({ kind: 'error', text: copy.errGeneric });
    }
  }

  function selectWorkFromSubpanel(item: Work) {
    setActiveView('search');
    setRows((prev) => [item, ...prev.filter((w) => w.version.id !== item.version.id)]);
    if (config?.library) void refreshLibrary().catch(() => {});
  }

  const activeMembers = useMemo(
    () => members.filter((m) => !m.deleted),
    [members],
  );

  const memberByVersion = useMemo(() => {
    const map = new Map<string, Membership>();
    for (const m of members) map.set(m.item.version.id, m);
    return map;
  }, [members]);

  const savedCollections = useMemo(() => {
    const set = new Set<string>();
    for (const m of activeMembers) {
      if (m.collection) set.add(m.collection);
    }
    return Array.from(set).sort();
  }, [activeMembers]);

  const filteredSavedMembers = useMemo(() => {
    const term = savedFilter.trim().toLowerCase();
    return activeMembers.filter((m) => {
      if (savedCollection && m.collection !== savedCollection) return false;
      if (savedStatus && m.status !== savedStatus) return false;
      if (!term) return true;
      return (
        m.item.title.toLowerCase().includes(term) ||
        m.item.version.external_id.toLowerCase().includes(term) ||
        m.collection.toLowerCase().includes(term) ||
        m.tags.some((tag) => tag.toLowerCase().includes(term))
      );
    });
  }, [activeMembers, savedCollection, savedFilter, savedStatus]);

  const availableSources: SourceOption[] = useMemo(
    () => getAvailableStemSources(config),
    [config],
  );

  if (!config) return null;

  const sourceHint = source === 'openalex' ? copy.hintOpenalex
    : source === 'combined' ? copy.hintCombined
      : source === 'crossref' ? copy.hintCrossref : copy.hintArxiv;
  const scopeHint = mode === 'ti' ? copy.hintScopeTitle
    : mode === 'au' ? copy.hintScopeAuthor : copy.hintScopeAll;
  const searchPlaceholder = source === 'crossref' ? copy.doiPlaceholder
    : source === 'openalex' ? copy.placeholderOpenalex
      : source === 'combined' ? copy.placeholderCombined : copy.placeholder;
  const hasSavedFilters = Boolean(savedFilter.trim() || savedCollection || savedStatus);

  const displayedWorks =
    activeView === 'saved' ? filteredSavedMembers.map((m) => m.item) : rows;

  const renderCard = (item: Work) => {
    const { version: v } = item;
    const paper = toReaderPaper(item, config);
    const member = memberByVersion.get(v.id);
    const inLibrary = Boolean(member && !member.deleted);
    const isSaving = Boolean(savingIds[v.id]);
    const isExpanded = Boolean(expandedAbstracts[v.id]);
    const isLongAbstract = Boolean(item.abstract && item.abstract.length > 260);
    const isCiteOpen = openCiteId === v.id;
    const isEditingMeta = editingMemberId === v.id;
    const formattedDate = item.published ? formatDisplayDate(item.published, locale) : '';
    const visibleAuthors = item.authors.slice(0, 5);
    const extraAuthors = item.authors.length - visibleAuthors.length;
    const visibleCategories = item.categories.slice(0, 2);
    const extraCategories = item.categories.length - visibleCategories.length;
    const recordDoi = item.record.source === 'crossref' ? v.external_id : item.record.ids?.doi;

    return (
      <article key={v.id} className="stem-card" data-stem-version={v.id}>
        <div className="stem-card-top">
          <div className="stem-card-badges">
            <span className={`stem-source-tag is-${item.record.source}`}>
              {item.record.source === 'openalex'
                ? 'OpenAlex'
                : item.record.source === 'crossref'
                  ? 'Crossref'
                  : 'arXiv'}
            </span>
            <span className="stem-edition-id">{v.external_id}</span>
            {formattedDate && (
              <>
                <span className="stem-meta-dot" aria-hidden="true">·</span>
                <time className="stem-card-date" dateTime={item.published ?? undefined}>
                  {formattedDate}
                </time>
              </>
            )}
            {visibleCategories.map((cat, idx) => (
              <span
                key={cat}
                className={`stem-cat-chip ${idx === 0 ? 'is-primary' : ''}`}
              >
                {cat}
              </span>
            ))}
            {extraCategories > 0 && (
              <span className="stem-cat-chip" title={item.categories.slice(2).join(', ')}>
                +{extraCategories}
              </span>
            )}
          </div>

          <div className="stem-card-status-group">
            {item.cited_by_count != null && (
              <span
                className="stem-access-pill is-cited"
                title={item.updated_date ? `OpenAlex · ${item.updated_date.slice(0, 10)}` : 'OpenAlex'}
              >
                {copy.citedBy} {item.cited_by_count.toLocaleString()}
              </span>
            )}
            <span
              className={`stem-access-pill ${
                paper ? 'is-reader' : item.abstract ? 'is-abstract' : 'is-meta'
              }`}
            >
              {paper ? copy.readerReady : item.abstract ? copy.abstractLabel : copy.metadataOnly}
            </span>
          </div>
        </div>

        <h3 className="stem-card-title" translate="no">
          {paper ? (
            <button
              type="button"
              className="stem-card-title-btn"
              onClick={() => onOpen(paper)}
            >
              <MathText text={item.title} />
            </button>
          ) : (
            <a
              href={v.source_link.url}
              target="_blank"
              rel="noopener noreferrer"
              className="stem-card-title-link"
            >
              <MathText text={item.title} />
            </a>
          )}
        </h3>

        {visibleAuthors.length > 0 && (
          <p className="stem-card-authors" title={item.authors.join(', ')} translate="no">
            {visibleAuthors.join(', ')}
            {extraAuthors > 0 ? ` +${extraAuthors} ${copy.moreAuthors}` : ''}
          </p>
        )}

        {item.abstract && (
          <div className="stem-card-abstract-wrap">
            <p
              className={`stem-card-abstract ${isExpanded ? 'is-expanded' : ''}`}
              translate="no"
            >
              <MathText text={item.abstract} />
            </p>
            {isLongAbstract && (
              <button
                type="button"
                className="stem-text-toggle"
                onClick={() =>
                  setExpandedAbstracts((prev) => ({ ...prev, [v.id]: !prev[v.id] }))
                }
              >
                {isExpanded ? copy.showLessAbstract : copy.showMoreAbstract}
              </button>
            )}
          </div>
        )}

        {inLibrary && member && (
          <div className="stem-library-strip">
            <div className="stem-library-pills">
              <span className="stem-lib-pill">
                <Folder size={12} strokeWidth={1.75} aria-hidden="true" />
                <span>{member.collection || copy.readingStatus}</span>
              </span>
              <span className={`stem-lib-pill is-status-${member.status}`}>
                {statusLabelFor(member.status, copy)}
              </span>
              {member.scroll_ratio != null && (
                <span className="stem-lib-pill">
                  {Math.round(100 * member.scroll_ratio)}%
                </span>
              )}
              {member.tags.map((tag) => (
                <span key={tag} className="stem-lib-pill is-tag">
                  <Tag size={11} strokeWidth={1.75} aria-hidden="true" />
                  <span>{tag}</span>
                </span>
              ))}
            </div>
            <button
              type="button"
              className="stem-chip-btn"
              onClick={() => setEditingMemberId(isEditingMeta ? null : v.id)}
            >
              <SlidersHorizontal size={12} strokeWidth={1.75} aria-hidden="true" />
              <span>{copy.editLibraryMeta}</span>
            </button>
          </div>
        )}

        {inLibrary && member && isEditingMeta && (
          <form
            key={member.revision}
            className="stem-meta-editor"
            onSubmit={(event) => {
              event.preventDefault();
              const data = new FormData(event.currentTarget);
              const nextCollection = String(data.get('collection') ?? '').trim();
              const nextTags = [
                ...new Set(
                  String(data.get('tags') ?? '')
                    .split(/[,，]/)
                    .map((t) => t.trim())
                    .filter(Boolean),
                ),
              ];
              const nextStatus = String(data.get('status') ?? 'unread');
              void updateMemberMetadata(item, member, nextCollection, nextTags, nextStatus);
            }}
          >
            <input
              name="collection"
              className="stem-text-input"
              aria-label={copy.collection}
              placeholder={copy.collection}
              maxLength={96}
              defaultValue={member.collection}
            />
            <input
              name="tags"
              className="stem-text-input"
              aria-label={copy.tags}
              placeholder={copy.tags}
              defaultValue={member.tags.join(', ')}
            />
            <select
              name="status"
              className="select-control"
              aria-label={copy.readingStatus}
              defaultValue={member.status}
            >
              <option value="unread">{copy.statusUnread}</option>
              <option value="reading">{copy.statusReading}</option>
              <option value="completed">{copy.statusCompleted}</option>
              <option value="archived">{copy.statusArchived}</option>
            </select>
            <div className="stem-meta-editor-actions">
              <button type="submit" className="btn btn-primary btn-sm" disabled={isSaving}>
                {copy.update}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setEditingMemberId(null)}
              >
                {copy.cancel}
              </button>
            </div>
          </form>
        )}

        <div className="stem-card-footer">
          <div className="stem-primary-actions">
            {paper ? (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => onOpen(paper)}
              >
                <BookOpen size={14} strokeWidth={1.75} aria-hidden="true" />
                <span>{copy.read}</span>
              </button>
            ) : (
              <a
                href={v.source_link.url}
                target="_blank"
                rel="noopener noreferrer"
                className="btn btn-primary btn-sm"
              >
                <span>{copy.openSource}</span>
                <ExternalLink size={13} strokeWidth={1.75} aria-hidden="true" />
              </a>
            )}

            {config.library && (
              <button
                type="button"
                className={`btn btn-secondary btn-sm ${inLibrary ? 'is-saved' : ''}`}
                aria-pressed={inLibrary}
                disabled={isSaving}
                onClick={() => void toggleSaveItem(item, member)}
              >
                {isSaving ? (
                  <LoaderCircle size={14} className="spin-icon" aria-hidden="true" />
                ) : inLibrary ? (
                  <BookmarkCheck size={14} strokeWidth={1.75} aria-hidden="true" />
                ) : (
                  <Bookmark size={14} strokeWidth={1.75} aria-hidden="true" />
                )}
                <span>{inLibrary ? copy.remove : copy.save}</span>
              </button>
            )}

            <button
              type="button"
              className={`btn btn-secondary btn-sm ${isCiteOpen ? 'is-saved' : ''}`}
              aria-expanded={isCiteOpen}
              onClick={() => setOpenCiteId(isCiteOpen ? null : v.id)}
            >
              <Quote size={14} strokeWidth={1.75} aria-hidden="true" />
              <span>{copy.cite}</span>
            </button>
          </div>

          <div className="stem-card-ext">
            {recordDoi && item.record.source === 'arxiv' && (
              <span className="stem-doi-tag" title={`DOI: ${recordDoi}`}>
                DOI
              </span>
            )}
            <a
              href={v.source_link.url}
              target="_blank"
              rel="noopener noreferrer"
              className="ext-link"
            >
              <span>{copy.officialSource}</span>
              <ExternalLink size={12} strokeWidth={1.75} aria-hidden="true" />
            </a>
          </div>
        </div>

        {isCiteOpen && (
          <div className="stem-cite-bar">
            <select
              className="select-control stem-cite-style-select"
              aria-label={copy.copyCitation}
              value={citeStyle}
              onChange={event => setCiteStyle(event.target.value as Citation)}
            >
              {(['apa', 'ieee', 'mla', 'bibtex', 'plain'] as const).map(style => (
                <option key={style} value={style}>{style.toUpperCase()}</option>
              ))}
            </select>
            <div className="stem-cite-actions">
              <button
                type="button"
                className="stem-chip-btn"
                onClick={() => void handleExportCitation(v.id, citeStyle, true)}
              >
                {copiedId === `${v.id}:cite` ? (
                  <Check size={12} strokeWidth={2.2} aria-hidden="true" />
                ) : (
                  <Copy size={12} strokeWidth={1.75} aria-hidden="true" />
                )}
                <span>{copiedId === `${v.id}:cite` ? copy.copied : copy.copyCitation}</span>
              </button>
              <button
                type="button"
                className="stem-chip-btn"
                onClick={() => void handleExportCitation(v.id, 'bibtex')}
              >
                <Download size={12} strokeWidth={1.75} aria-hidden="true" />
                <span>BibTeX</span>
              </button>
              <button
                type="button"
                className="stem-chip-btn"
                onClick={() => void handleExportCitation(v.id, 'ris')}
              >
                <Download size={12} strokeWidth={1.75} aria-hidden="true" />
                <span>RIS</span>
              </button>
              <button
                type="button"
                className="stem-chip-btn"
                onClick={() =>
                  void copyPlainText(v.source_link.url, `${v.id}:link`, copy.linkCopied)
                }
              >
                {copiedId === `${v.id}:link` ? (
                  <Check size={12} strokeWidth={2.2} aria-hidden="true" />
                ) : (
                  <Link2 size={12} strokeWidth={1.75} aria-hidden="true" />
                )}
                <span>{copy.copyLink}</span>
              </button>
              {recordDoi && (
                <button
                  type="button"
                  className="stem-chip-btn"
                  onClick={() =>
                    void copyPlainText(recordDoi, `${v.id}:doi`, copy.doiCopied)
                  }
                >
                  {copiedId === `${v.id}:doi` ? (
                    <Check size={12} strokeWidth={2.2} aria-hidden="true" />
                  ) : (
                    <Copy size={12} strokeWidth={1.75} aria-hidden="true" />
                  )}
                  <span>{copy.copyDoi}</span>
                </button>
              )}
            </div>
          </div>
        )}

        <StemDetails
          item={item}
          config={config}
          select={selectWorkFromSubpanel}
          jump={paper ? (passage) => onOpen(paper, passage) : undefined}
        />
      </article>
    );
  };

  const bodyContent = (
    <div className="stem-body">
      {/* SEARCH VIEW */}
      {activeView === 'search' && (
        <div className="stem-search-panel">
          {!embedded && (
            /* Row 1: Unified Command Search Shell (standalone only) */
            <form
              className="stem-search-shell"
              onSubmit={(e) => {
                e.preventDefault();
                void runSearch();
              }}
            >
              <div className="stem-search-input-wrap">
                <Search size={16} strokeWidth={1.8} className="stem-search-icon" aria-hidden="true" />
                <input
                  type="text"
                  className="stem-search-input"
                  maxLength={240}
                  aria-label={searchPlaceholder}
                  placeholder={searchPlaceholder}
                  value={q}
                  onChange={(e) => {
                    setQ(e.target.value);
                    setNextUrl(undefined);
                  }}
                />
                {q && (
                  <button
                    type="button"
                    className="stem-search-clear"
                    aria-label={copy.clearFilter}
                    onClick={() => {
                      setQ('');
                      setNextUrl(undefined);
                    }}
                  >
                    <X size={14} strokeWidth={1.8} aria-hidden="true" />
                  </button>
                )}
              </div>
              <button type="submit" className="btn btn-primary stem-submit-btn" disabled={searching}>
                {searching && <LoaderCircle size={14} className="spin-icon" aria-hidden="true" />}
                <span>{source === 'crossref' ? copy.resolveDoi : copy.search}</span>
              </button>
            </form>
          )}

          {/* Row 2: Single Compact Source & Filter Utility Strip */}
          {(!embedded || source === 'arxiv' || source === 'openalex') && (
          <div className="stem-utility-bar">
            {!embedded && availableSources.length > 1 && (
              <div className="stem-source-seg" role="group" aria-label={copy.sourceLabel}>
                {availableSources.map((src) => (
                  <button
                    key={src}
                    type="button"
                    title={src === 'openalex' ? copy.hintOpenalex : src === 'combined' ? copy.hintCombined : src === 'crossref' ? copy.hintCrossref : copy.hintArxiv}
                    className={`stem-source-opt is-${src} ${source === src ? 'is-active' : ''}`}
                    aria-pressed={source === src}
                    onClick={() => {
                      searchAbortRef.current?.abort();
                      setSearching(false);
                      setRows([]);
                      setSource(src);
                      setMode('all');
                      setField('');
                      setNextUrl(undefined);
                      setNotice(null);
                    }}
                  >
                    {sourceDisplayName(src, copy)}
                  </button>
                ))}
              </div>
            )}

            {source === 'arxiv' ? (
              <div className="stem-filter-controls">
                <div className="stem-discipline-wrap">
                  <select
                    className="select-control stem-discipline-select"
                    aria-label={copy.allDisciplines}
                    value={field}
                    onChange={(e) => {
                      const nextField = e.target.value;
                      setField(nextField);
                      setNextUrl(undefined);
                      onFieldChange?.(nextField);
                      if (embedded && (q.trim() || nextField)) {
                        void runSearch({ field: nextField });
                      }
                    }}
                  >
                    <option value="">{copy.allDisciplines}</option>
                    {Object.entries(groups).map(([group, codes]) => (
                      <optgroup key={group} label={localizeStemGroup(group, locale)}>
                        {Object.entries(codes).map(([code, name]) => (
                          <option value={code} key={code}>
                            {code} · {name}
                          </option>
                        ))}
                      </optgroup>
                    ))}
                  </select>
                  {field && (
                    <button
                      type="button"
                      className="stem-chip-btn stem-reset-field"
                      aria-label={copy.clearFilter}
                      title={copy.clearFilter}
                      onClick={() => {
                        setField('');
                        setNextUrl(undefined);
                        onFieldChange?.('');
                        if (embedded && q.trim()) {
                          void runSearch({ field: '' });
                        }
                      }}
                    >
                      <span>{field}</span>
                      <X size={11} strokeWidth={2.2} aria-hidden="true" />
                    </button>
                  )}
                </div>

                {!embedded && (
                  <select
                    className="select-control stem-compact-select"
                    aria-label={copy.scopeLabel}
                    value={mode}
                    onChange={(e) => {
                      setMode(e.target.value as 'all' | 'ti' | 'au');
                      setNextUrl(undefined);
                    }}
                  >
                    <option value="all">{copy.scopeAll}</option>
                    <option value="ti">{copy.scopeTitle}</option>
                    <option value="au">{copy.scopeAuthor}</option>
                  </select>
                )}

                <select
                  className="select-control stem-compact-select"
                  aria-label={copy.sortLabel}
                  value={sort}
                  onChange={(e) => {
                    const nextSort = e.target.value as SortMode;
                    setSort(nextSort);
                    setNextUrl(undefined);
                    onSortChange?.(nextSort);
                    if (embedded && (q.trim() || field)) {
                      void runSearch({ sort: nextSort });
                    }
                  }}
                >
                  <option value="relevance">{copy.sortRelevance}</option>
                  <option value="newest">{copy.sortNewest}</option>
                  <option value="oldest">{copy.sortOldest}</option>
                </select>
              </div>
            ) : (
              <div className="stem-source-hint-row">
                {source === 'openalex' && (
                  <select
                    className="select-control stem-compact-select"
                    aria-label={copy.sortLabel}
                    value={sort}
                    onChange={(e) => {
                      const nextSort = e.target.value as SortMode;
                      setSort(nextSort);
                      setNextUrl(undefined);
                      onSortChange?.(nextSort);
                      if (embedded && q.trim()) {
                        void runSearch({ sort: nextSort });
                      }
                    }}
                  >
                    <option value="relevance">{copy.sortRelevance}</option>
                    <option value="newest">{copy.sortNewest}</option>
                    <option value="oldest">{copy.sortOldest}</option>
                  </select>
                )}
              </div>
            )}
          </div>
          )}

          {!embedded && (
            <p className="stem-context-note">
              <strong>{sourceDisplayName(source, copy)}</strong>
              <span>{sourceHint}</span>
            </p>
          )}
          {source === 'arxiv' && (
            <p className="stem-scope-note">
              <strong>{mode === 'ti' ? copy.scopeTitle : mode === 'au' ? copy.scopeAuthor : copy.scopeAll}:</strong>{' '}
              {scopeHint}
            </p>
          )}

          {rows.length === 0 && !searching && !notice && (
            <div className="stem-examples">
              <span className="stem-examples-label">{copy.tryExamples}</span>
              {(source === 'crossref'
                ? ['10.1038/nature14539', '10.1126/science.1127647']
                : source === 'openalex' || source === 'combined'
                  ? ['graph neural networks', 'quantum error correction', 'climate modeling']
                  : mode === 'au' ? ['Yoshua Bengio', 'Nima Arkani-Hamed']
                    : mode === 'ti' ? ['Attention Is All You Need', 'quantum error correction']
                      : ['Attention Is All You Need', 'quantum error correction', '1706.03762', 'hep-th/9711200']
              ).map((example) => (
                <button
                  key={example}
                  type="button"
                  className="stem-example-chip"
                  onClick={() => {
                    setQ(example);
                    onSelectQuery?.(example);
                    void runSearch({ q: example });
                  }}
                >
                  {example}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* SAVED EDITIONS VIEW */}
      {activeView === 'saved' && config.library && (
        <div className="stem-saved-panel">
          <div className="stem-workspace-intro">
            <h3><Bookmark size={16} aria-hidden="true" />{copy.tabSaved}</h3>
            <p>{copy.savedIntro}</p>
          </div>
          <div className="stem-saved-controls">
            <div className="stem-search-input-wrap">
              <Search size={15} strokeWidth={1.75} className="stem-search-icon" aria-hidden="true" />
              <input
                type="search"
                className="stem-search-input stem-saved-search-input"
                value={savedFilter}
                onChange={(e) => setSavedFilter(e.target.value)}
                placeholder={copy.filterSavedPlaceholder}
                aria-label={copy.filterSavedPlaceholder}
              />
            </div>
            {savedCollections.length > 0 && (
              <select
                className="select-control"
                value={savedCollection}
                onChange={(e) => setSavedCollection(e.target.value)}
                aria-label={copy.allCollections}
              >
                <option value="">{copy.allCollections}</option>
                {savedCollections.map((col) => (
                  <option key={col} value={col}>
                    {col}
                  </option>
                ))}
              </select>
            )}
            <select
              className="select-control"
              value={savedStatus}
              onChange={(e) => setSavedStatus(e.target.value)}
              aria-label={copy.allStatuses}
            >
              <option value="">{copy.allStatuses}</option>
              <option value="unread">{copy.statusUnread}</option>
              <option value="reading">{copy.statusReading}</option>
              <option value="completed">{copy.statusCompleted}</option>
              <option value="archived">{copy.statusArchived}</option>
            </select>
          </div>

          {config.import && (
            <StemImport owner={owner} onImported={() => void refreshLibrary().catch(() => {})} />
          )}

          {membersLoaded && filteredSavedMembers.length === 0 && (
            <div className="stem-empty-state">
              <Bookmark size={22} strokeWidth={1.5} aria-hidden="true" />
              <p>{activeMembers.length > 0 ? copy.savedFilteredEmpty : copy.emptySaved}</p>
              {hasSavedFilters && (
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => {
                  setSavedFilter('');
                  setSavedCollection('');
                  setSavedStatus('');
                }}>{copy.clearFilter}</button>
              )}
            </div>
          )}
        </div>
      )}

      {/* FEED VIEW */}
      {activeView === 'feed' && config.feed && (
        <StemFeed
          query={q}
          select={selectWorkFromSubpanel}
          canRead={(item) => Boolean(toReaderPaper(item, config))}
          openReader={(item) => {
            const paper = toReaderPaper(item, config);
            if (paper) onOpen(paper);
            else selectWorkFromSubpanel(item);
          }}
          onEventCount={setFeedEventCount}
        />
      )}

      {/* STATUS / NOTICE BANNER */}
      {(searching || notice) && activeView !== 'feed' && (
        <div
          className={`stem-status-banner ${notice ? `is-${notice.kind}` : 'is-loading'}`}
          role="status"
          aria-live="polite"
        >
          {searching ? (
            <>
              <LoaderCircle size={15} className="spin-icon" aria-hidden="true" />
              <span>{copy.searching}</span>
            </>
          ) : notice ? (
            <>
              {notice.kind === 'ok' ? (
                <Check size={15} strokeWidth={2} aria-hidden="true" />
              ) : notice.kind === 'warn' || notice.kind === 'error' ? (
                <AlertCircle size={15} strokeWidth={1.8} aria-hidden="true" />
              ) : null}
              <span>{notice.text}</span>
            </>
          ) : null}
        </div>
      )}

      {/* RESULTS LIST (Search & Saved views) */}
      {activeView !== 'feed' && displayedWorks.length > 0 && (
        <div className="stem-results">
          {displayedWorks.map(renderCard)}
        </div>
      )}

      {activeView === 'search' && nextUrl && (
        <div className="stem-load-more">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={searching}
            onClick={() => void runSearch({ url: nextUrl })}
          >
            {searching && <LoaderCircle size={14} className="spin-icon" aria-hidden="true" />}
            <span>{copy.more}</span>
          </button>
        </div>
      )}
    </div>
  );

  if (embedded) {
    return (
      <section className="stem is-embedded" aria-label={copy.title}>
        {bodyContent}
      </section>
    );
  }

  return (
    <details
      className="stem"
      onToggle={(event) => {
        if (event.currentTarget.open && config.library && !membersLoaded) {
          void refreshLibrary().catch(() => {});
        }
      }}
    >
      <summary className="stem-header">
        <div className="stem-header-main">
          <span className="stem-header-icon" aria-hidden="true">
            <Compass size={16} strokeWidth={1.85} />
          </span>
          <div className="stem-header-copy">
            <span className="stem-header-title">{copy.title}</span>
            <span className="stem-header-sub">{copy.subtitle}</span>
          </div>
        </div>
        <div className="stem-header-right">
          <div className="stem-header-badges" aria-hidden="true">
            {config.sources.includes('arxiv') && <span className="stem-mini-tag">arXiv</span>}
            {config.sources.includes('openalex') && <span className="stem-mini-tag">OpenAlex</span>}
            {config.sources.includes('crossref') && <span className="stem-mini-tag">DOI</span>}
          </div>
          <ChevronDown size={16} strokeWidth={1.85} className="stem-chevron" aria-hidden="true" />
        </div>
      </summary>

      {/* Editorial underline mode strip */}
      <nav className="stem-nav" role="tablist" aria-label={copy.title}>
        <button
          type="button"
          role="tab"
          aria-selected={activeView === 'search'}
          className={`stem-nav-tab ${activeView === 'search' ? 'is-active' : ''}`}
          onClick={() => setActiveView('search')}
        >
          <Search size={14} strokeWidth={1.8} aria-hidden="true" />
          <span>{copy.tabSearch}</span>
        </button>

        {config.library && (
          <button
            type="button"
            role="tab"
            aria-selected={activeView === 'saved'}
            className={`stem-nav-tab ${activeView === 'saved' ? 'is-active' : ''}`}
            onClick={() => {
              setActiveView('saved');
              void refreshLibrary().catch(() => {});
            }}
          >
            <Bookmark size={14} strokeWidth={1.8} aria-hidden="true" />
            <span>{copy.tabSaved}</span>
            {activeMembers.length > 0 && (
              <span className="stem-tab-count">{activeMembers.length}</span>
            )}
          </button>
        )}

        {config.feed && (
          <button
            type="button"
            role="tab"
            aria-selected={activeView === 'feed'}
            className={`stem-nav-tab ${activeView === 'feed' ? 'is-active' : ''}`}
            onClick={() => setActiveView('feed')}
          >
            <Rss size={14} strokeWidth={1.8} aria-hidden="true" />
            <span>{copy.tabFeed}</span>
            {feedEventCount > 0 && (
              <span className="stem-tab-count">{feedEventCount}</span>
            )}
          </button>
        )}
      </nav>

      {bodyContent}
    </details>
  );
}
