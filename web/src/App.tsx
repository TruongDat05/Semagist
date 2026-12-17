import { StemDiscovery, getAvailableStemSources, isExternalDoiQuery, stemSourceLabel, type StemConfig, type StemSearchMode, type StemSourceOption, type StemViewTab } from './components/StemDiscovery';
import { getStemCopy } from './components/stem-i18n';
import React, { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import 'katex/dist/katex.min.css';
import {
  Globe,
  Layers,
  Link2,
  Rss,
  ChevronDown,
  AlertCircle,
  ArrowLeft,
  LayoutGrid,
  List,
  RefreshCw,
  RotateCcw,
  Search,
  Shield,
  FileText,
  Bookmark,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { ApiError, fetchFields, fetchPaperById, fetchHtmlPage, isAbortError, recheckHtmlEditions, requestJson } from './api';
import { useI18n } from './i18n';
import { catalogActivityText, catalogErrorText, catalogWarningText, localizeCategory, type CatalogActivity } from './catalog-presentation';
import { useAuth, type AuthUser } from './auth';
import { fetchWalletSummary, type WalletSummary } from './credits-api';
import {
  explicitWorkspaceTarget,
  isAdminLocation,
  isWorkspaceLocation,
  parsePaymentCheckoutRoute,
  parsePaymentReturnRoute,
  paymentCheckoutTarget,
  PENDING_CHECKOUT_PLAN_KEY,
  productPaths,
} from './navigation';
import { PaymentPortalView } from './components/PaymentPortalView';
import { PaymentReturnView } from './components/PaymentReturnView';
import { HistoryView } from './components/HistoryView';
import { NotebookView } from './components/NotebookView';
import { listNotebooks } from './notebooks-api';
import { fetchConversation } from './reader-api';
import { CatalogLoading } from './components/CatalogLoading';
import { ResearchIntro } from './components/ResearchIntro';
import { BrandLogo } from './components/BrandMark';
import { ThemeSwitcher } from './components/ThemeSwitcher';
import { FilterSidebar } from './components/FilterSidebar';
import { Header } from './components/Header';
import { LibraryView } from './components/LibraryView';
import { PaperCard } from './components/PaperCard';
import {
  buildUrlSearch,
  computeDateRangeForPreset,
  dismissResearchIntro,
  isResearchIntroDismissed,
  loadTheme,
  loadUserTheme,
  loadSavedLibrary,
  loadViewMode,
  persistTheme,
  persistSavedLibrary,
  persistViewMode,
  readUrlState,
} from './storage';
import type {
  HtmlCheckSummary,
  ReaderPassage,
  CacheStatus,
  Category,
  DatePreset,
  NavTab,
  Paper,
  SavedPaper,
  SortOption,
  ThemeMode,
  ViewMode,
} from './types';

const PAGE_SIZE = 12;
const Landing = lazy(() => import('./Landing').then(module => ({ default: module.Landing })));
const Reader = lazy(() => import('./Reader').then(module => ({ default: module.Reader })));
const UsageDashboard = lazy(() => import('./UsageDashboard').then(module => ({ default: module.UsageDashboard })));
const AdminDashboard = lazy(() =>
  import('./admin/AdminDashboard').then((module) => ({ default: module.AdminDashboard })),
);

interface WorkspaceProps {
  active?: boolean;
  routePathname: string;
  routeSearch: string;
  routeSeq: number;
  user: AuthUser;
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  onOpenAccount: () => void;
  onOpenAdmin?: () => void;
  onLogout: () => void;
  onHome: () => void;
  introDismissed: boolean;
  onDismissIntro: () => void;
}

export const Workspace: React.FC<WorkspaceProps> = ({
  active = true,
  routePathname,
  routeSearch,
  routeSeq,
  user,
  theme,
  onSelectTheme,
  onOpenAccount,
  onOpenAdmin,
  onLogout,
  onHome,
  introDismissed,
  onDismissIntro,
}) => {
  const { t, locale } = useI18n();
  const stemCopy = useMemo(() => getStemCopy(locale), [locale]);
  const [stemConfig, setStemConfig] = useState<StemConfig | null>(null);
  const [searchSource, setSearchSource] = useState<StemSourceOption>('arxiv');
  const [arxivMode, setArxivMode] = useState<StemSearchMode>('all');
  const [stemView, setStemView] = useState<StemViewTab>('search');
  const [stemSearchSeq, setStemSearchSeq] = useState(0);
  const [searchGuideOpen, setSearchGuideOpen] = useState(false);
  const searchDockRef = useRef<HTMLDivElement>(null);
  const searchOptionsRef = useRef<HTMLButtonElement>(null);
  const availableStemSources = useMemo(() => getAvailableStemSources(stemConfig ?? undefined), [stemConfig]);
  const stemModeActive = Boolean(stemConfig) && (stemView !== 'search' || searchSource !== 'arxiv' || arxivMode !== 'all');

  useEffect(() => {
    if (!searchGuideOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (searchDockRef.current && !searchDockRef.current.contains(event.target as Node)) {
        setSearchGuideOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setSearchGuideOpen(false);
        searchOptionsRef.current?.focus();
      }
    };
    const frame = window.requestAnimationFrame(() => searchDockRef.current?.querySelector<HTMLButtonElement>('#hero-search-options button')?.focus());
    window.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [searchGuideOpen]);

  const activeSearchPlaceholder =
    searchSource === 'crossref'
      ? stemCopy.doiPlaceholder
      : searchSource === 'openalex'
        ? stemCopy.placeholderOpenalex
        : searchSource === 'combined'
          ? stemCopy.placeholderCombined
          : t('workspace.searchPlaceholder');

  const renderSourceIcon = (src: StemSourceOption) => {
    if (src === 'openalex') return <Globe size={13} strokeWidth={1.8} aria-hidden="true" />;
    if (src === 'combined') return <Layers size={13} strokeWidth={1.8} aria-hidden="true" />;
    if (src === 'crossref') return <Link2 size={13} strokeWidth={1.8} aria-hidden="true" />;
    return <FileText size={13} strokeWidth={1.8} aria-hidden="true" />;
  };

  const selectDockSource = (src: StemSourceOption) => {
    const activeQ = searchDraft.trim() || q.trim();
    setSearchSource(src);
    setStemView('search');
    setSearchGuideOpen(false);
    searchInputRef.current?.focus();
    if (src !== 'arxiv') setArxivMode('all');
    if (src !== 'arxiv' && activeQ && (src !== 'crossref' || isExternalDoiQuery(activeQ))) {
      setQ(activeQ);
      setStemSearchSeq((s) => s + 1);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    setStemConfig(null);
    setSearchSource('arxiv');
    setArxivMode('all');
    setStemView('search');
    void requestJson<StemConfig>('/api/v1/discovery/sources', controller.signal)
      .then((cfg) => {
        if (!controller.signal.aborted) setStemConfig(cfg);
      })
      .catch(() => {
        /* STEM multi-source search is opt-in; silently stay on standard arXiv catalog when unavailable. */
      });
    return () => controller.abort();
  }, [user.id]);
  const initialUrl = useMemo(() => readUrlState(), []);
  const workspaceActiveRef = useRef(active);
  workspaceActiveRef.current = active;
  const [syncedRouteSeq, setSyncedRouteSeq] = useState(routeSeq);

  // Layout preferences
  const [viewMode, setViewMode] = useState<ViewMode>(() => initialUrl.view ?? loadViewMode());
  const [tab, setTab] = useState<NavTab>(initialUrl.tab);
  const [notesCount, setNotesCount] = useState<number>(0);
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);
  const closeMobileFilters = useCallback(() => setMobileFiltersOpen(false), []);

  // Taxonomy categories
  const [categories, setCategories] = useState<Category[]>([]);
  const [fieldsLoading, setFieldsLoading] = useState(true);
  const [fieldsError, setFieldsError] = useState<string | null>(null);

  // Committed catalogue query state (synced to URL)
  const [q, setQ] = useState(initialUrl.q);
  const [searchDraft, setSearchDraft] = useState(initialUrl.q);
  const [selectedFields, setSelectedFields] = useState<string[]>(initialUrl.fields);
  const [sort, setSort] = useState<SortOption>(initialUrl.sort);
  const [dateFrom, setDateFrom] = useState(initialUrl.dateFrom);
  const [dateTo, setDateTo] = useState(initialUrl.dateTo);

  // Catalogue response state
  const [papers, setPapers] = useState<Paper[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [scannedCount, setScannedCount] = useState(0);
  const [cacheStatus, setCacheStatus] = useState<CacheStatus | null>(null);
  const [fetchedAt, setFetchedAt] = useState<string>('');
  const [warnings, setWarnings] = useState<string[]>([]);
  const [htmlChecks, setHtmlChecks] = useState<HtmlCheckSummary | null>(null);
  const [recheckingFailed, setRecheckingFailed] = useState(false);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [catalogErrorAction, setCatalogErrorAction] = useState<'refresh' | 'more'>('refresh');
  const [scanProgressNote, setScanProgressNote] = useState<CatalogActivity | null>(null);
  const scanProgressText = catalogActivityText(scanProgressNote, t);

  // User-scoped library state
  const [savedLibrary, setSavedLibrary] = useState<SavedPaper[]>(() =>
    loadSavedLibrary(user.id),
  );
  const [libraryStorageError, setLibraryStorageError] = useState(false);

  // Reader / deep-link state
  const [activePaper, setActivePaper] = useState<Paper | null>(null);
  const [mountedReaderPaper, setMountedReaderPaper] = useState<(Paper & { passage?: ReaderPassage }) | null>(null);
  const [deepLinkPaperId, setDeepLinkPaperId] = useState<string | null>(initialUrl.paperId);
  const [usageOpen, setUsageOpen] = useState(() => Boolean(initialUrl.usage && !initialUrl.paperId));
  const [usageInitialAction, setUsageInitialAction] = useState<'overview' | 'redeem' | 'plans'>('overview');
  const [walletSummary, setWalletSummary] = useState<WalletSummary | null>(null);
  const [deepLinkLoading, setDeepLinkLoading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void fetchWalletSummary(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setWalletSummary(data);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [user.id]);
  const [deepLinkError, setDeepLinkError] = useState<string | null>(null);
  const [chatLinkId, setChatLinkId] = useState<string | null>(() =>
    initialUrl.chatId && !initialUrl.paperId ? initialUrl.chatId : null,
  );
  const [chatLinkLoading, setChatLinkLoading] = useState(Boolean(initialUrl.chatId && !initialUrl.paperId));
  const [chatLinkError, setChatLinkError] = useState('');
  useEffect(() => {
    if (!chatLinkId) {
      setChatLinkLoading(false);
      return;
    }
    const controller = new AbortController();
    setChatLinkLoading(true);
    setChatLinkError('');
    void fetchConversation(chatLinkId, controller.signal).then(detail => {
      if (controller.signal.aborted) return;
      const id = detail.canonical_url.match(/arxiv\.org\/(?:abs|html)\/([^?#]+)/)?.[1];
      if (!id) throw new Error(t('catalog.convNoEdition'));
      setDeepLinkPaperId(id);
      setChatLinkId(null);
      setChatLinkLoading(false);
    }).catch(cause => {
      if (!controller.signal.aborted) {
        setChatLinkError(cause instanceof Error ? cause.message : t('catalog.unableLoadConv'));
        setChatLinkLoading(false);
      }
    });
    return () => controller.abort();
  }, [chatLinkId]);

  // Refs for race safety, focus restoration, and browser history
  const catalogAbortRef = useRef<AbortController | null>(null);
  const fieldsAbortRef = useRef<AbortController | null>(null);
  const deepLinkAbortRef = useRef<AbortController | null>(null);
  const requestEpochRef = useRef(0);
  const lastLoadedQueryKeyRef = useRef<string | null>(null);
  const completedQueryKeyRef = useRef<string | null>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const filterButtonRef = useRef<HTMLButtonElement>(null);
  const wasMobileFiltersOpenRef = useRef(false);
  const pushedPaperEntryRef = useRef(false);
  const explicitReaderCloseRef = useRef(false);
  const mountedReaderPaperRef = useRef<Paper | null>(null);
  mountedReaderPaperRef.current = mountedReaderPaper;
  const openerElementRef = useRef<HTMLElement | null>(null);
  const hadPaperOpenRef = useRef(Boolean(initialUrl.paperId));
  hadPaperOpenRef.current = Boolean(activePaper || deepLinkPaperId);

  const savedIdSet = useMemo(
    () => new Set(savedLibrary.map((item) => item.paper.id)),
    [savedLibrary],
  );

  const localizedCategories = useMemo(() => categories.map(category => localizeCategory(category, t)), [categories, t]);
  const categoryNames = useMemo(() => {
    const map = new Map<string, string>();
    for (const c of localizedCategories) map.set(c.id, c.name);
    return map;
  }, [localizedCategories]);

  const queryKey = useMemo(
    () => JSON.stringify({ q: q.trim(), fields: selectedFields, sort, dateFrom, dateTo }),
    [q, selectedFields, sort, dateFrom, dateTo],
  );

  // Persist view mode
  useEffect(() => {
    persistViewMode(viewMode);
  }, [viewMode]);

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void listNotebooks(ctrl.signal)
      .then((items) => {
        if (!ctrl.signal.aborted) setNotesCount(items.length);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [active, activePaper, user.id]);

  // Loading or remounting is never an instruction to overwrite browser data.
  const lastLibrary = useRef(savedLibrary);
  useEffect(() => {
    if (lastLibrary.current === savedLibrary) return;
    lastLibrary.current = savedLibrary;
    setLibraryStorageError(!persistSavedLibrary(savedLibrary, user.id));
  }, [user.id, savedLibrary]);

  // Restore focus to mobile Filter button when drawer closes
  useEffect(() => {
    if (wasMobileFiltersOpenRef.current && !mobileFiltersOpen) {
      filterButtonRef.current?.focus();
    }
    wasMobileFiltersOpenRef.current = mobileFiltersOpen;
  }, [mobileFiltersOpen]);

  // Keyboard shortcut: '/' focuses Discover search input
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!active) return;
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
      if (tab !== 'discover' || activePaper || deepLinkPaperId) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      e.preventDefault();
      searchInputRef.current?.focus();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, tab, activePaper, deepLinkPaperId]);

  // Sync URL query parameters (replaceState for filter/tab changes; paper deep-link handled separately)
  useEffect(() => {
    if (!active || syncedRouteSeq !== routeSeq) return;
    const nextSearch = buildUrlSearch({
      q,
      fields: selectedFields,
      sort,
      dateFrom,
      dateTo,
      tab,
      view: viewMode,
      paperId: deepLinkPaperId ?? activePaper?.id ?? null,
      chatId: activePaper || deepLinkPaperId || chatLinkLoading || Boolean(chatLinkId)
        ? new URLSearchParams(window.location.search).get('chat') : null,
      usage: activePaper || deepLinkPaperId
        ? new URLSearchParams(window.location.search).get('usage') === '1'
        : usageOpen,
    });
    const current = window.location.search;
    if (nextSearch !== current) {
      window.history.replaceState(null, '', `${window.location.pathname}${nextSearch}`);
    }
  }, [active, routeSeq, syncedRouteSeq, q, selectedFields, sort, dateFrom, dateTo, tab, viewMode, activePaper, deepLinkPaperId, chatLinkId, chatLinkLoading, usageOpen]);

  // Load the enabled arXiv taxonomy
  const loadFields = useCallback(async () => {
    fieldsAbortRef.current?.abort();
    const controller = new AbortController();
    fieldsAbortRef.current = controller;

    setFieldsLoading(true);
    setFieldsError(null);
    try {
      const data = await fetchFields(controller.signal);
      if (controller.signal.aborted) return;
      setCategories(data.fields);
    } catch (err) {
      if (isAbortError(err)) return;
      const msg = err instanceof ApiError ? err.detail : t('catalog.categoriesFailed');
      setFieldsError(msg);
    } finally {
      if (!controller.signal.aborted) {
        setFieldsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadFields();
    return () => fieldsAbortRef.current?.abort();
  }, [loadFields]);

  // Fetch initial page (auto-advancing across zero-HTML pages while has_more & next_cursor exist)
  const runCatalogQuery = useCallback(async (refresh = false) => {
    catalogAbortRef.current?.abort();
    const controller = new AbortController();
    catalogAbortRef.current = controller;
    const epoch = ++requestEpochRef.current;
    completedQueryKeyRef.current = null;

    const retryingSameQuery = lastLoadedQueryKeyRef.current === queryKey;
    lastLoadedQueryKeyRef.current = queryKey;
    setCatalogLoading(true);
    setCatalogErrorAction('refresh');
    setLoadingMore(false);
    setCatalogError(null);
    setScanProgressNote(null);
    if (!retryingSameQuery) {
      setPapers([]); setNextCursor(null); setHasMore(false); setScannedCount(0);
      setWarnings([]); setHtmlChecks(null); setCacheStatus(null); setFetchedAt('');
    } else {
      setCacheStatus(previous=>previous ? 'stale' : previous);
    }

    try {
      const page = await fetchHtmlPage(
        { q, fields: selectedFields, sort, dateFrom, dateTo, pageSize: PAGE_SIZE, refresh },
        controller.signal,
        scanned => {
          if (!controller.signal.aborted && epoch === requestEpochRef.current) setScanProgressNote({ type: 'scan', scanned });
        },
        event => {
          if (controller.signal.aborted || epoch !== requestEpochRef.current) return;
          if (event.type === 'progress') setScanProgressNote(event);
          if (event.cache_status) setCacheStatus(previous => previous === 'stale' ? previous : event.cache_status ?? previous);
          if (event.fetched_at) setFetchedAt(event.fetched_at);
          if (event.type === 'snapshot' && event.papers) setPapers(event.papers);
          if (event.type === 'paper' && event.paper) {
            const paper = event.paper;
            setPapers(previous => previous.some(item => item.id === paper.id) ? previous : [...previous, paper]);
          }
        },
      );
      if (controller.signal.aborted || epoch !== requestEpochRef.current) return;
      completedQueryKeyRef.current = queryKey;
      setPapers(page.papers);
      setNextCursor(page.next_cursor);
      setHasMore(page.has_more);
      setScannedCount(page.scanned);
      setCacheStatus(page.cache_status);
      setFetchedAt(page.fetched_at);
      setWarnings(page.warnings);
      setHtmlChecks(page.html_checks ?? null);
      setScanProgressNote(null);
    } catch (err) {
      if (isAbortError(err) || epoch !== requestEpochRef.current) return;
      const msg =
        err instanceof ApiError
          ? err.detail
          : t('catalog.loadFailedDefault');
      setCatalogError(msg);
      setScanProgressNote(null);
    } finally {
      if (!controller.signal.aborted && epoch === requestEpochRef.current) {
        setCatalogLoading(false);
      }
    }
  }, [queryKey, q, selectedFields, sort, dateFrom, dateTo]);

  // Trigger query when Discover tab is active and query changed
  useEffect(() => {
    if (!active || tab !== 'discover' || stemModeActive || activePaper || deepLinkPaperId || chatLinkLoading || chatLinkId || usageOpen) return;
    if (completedQueryKeyRef.current === queryKey) return;
    void runCatalogQuery();
    return () => {
      catalogAbortRef.current?.abort();
      requestEpochRef.current += 1;
      setCatalogLoading(false);
      setLoadingMore(false);
    };
  }, [active, tab, stemModeActive, queryKey, runCatalogQuery, activePaper, deepLinkPaperId, chatLinkLoading, chatLinkId, usageOpen]);

  // Cleanup catalog & deep-link requests on unmount
  useEffect(() => {
    return () => {
      catalogAbortRef.current?.abort();
      deepLinkAbortRef.current?.abort();
    };
  }, []);

  // Load the next cursor page, scanning at most three empty batches
  const handleLoadMore = useCallback(async () => {
    if (catalogLoading || loadingMore || !hasMore || !nextCursor) return;

    catalogAbortRef.current?.abort();
    const controller = new AbortController();
    catalogAbortRef.current = controller;
    const epoch = requestEpochRef.current;

    setLoadingMore(true);
    setCatalogErrorAction('more');
    setCatalogError(null);
    setScanProgressNote(null);

    try {
      const page = await fetchHtmlPage(
        { q, fields: selectedFields, sort, dateFrom, dateTo, cursor: nextCursor, pageSize: PAGE_SIZE },
        controller.signal,
        scanned => {
          if (!controller.signal.aborted && epoch === requestEpochRef.current) setScanProgressNote({ type: 'scan', scanned, more: true });
        },
        event => {
          if (!controller.signal.aborted && epoch === requestEpochRef.current) {
            if (event.type === 'progress') setScanProgressNote(event);
            if (event.type === 'snapshot' && event.papers) {
              const incoming = event.papers;
              setPapers([...papers, ...incoming.filter(paper => !papers.some(existing => existing.id === paper.id))]);
            }
          }
        },
      );
      if (controller.signal.aborted || epoch !== requestEpochRef.current) return;
      const existing = new Set(papers.map(p => p.id));
      setPapers([...papers, ...page.papers.filter(p => !existing.has(p.id))]);
      setScannedCount(prev => prev + page.scanned);
      setNextCursor(page.next_cursor);
      setHasMore(page.has_more);
      setCacheStatus(previous => previous === 'stale' ? previous : page.cache_status);
      setFetchedAt(previous => !previous || page.fetched_at < previous ? page.fetched_at : previous);
      setWarnings(previous => [...new Set([...previous, ...page.warnings])]);
      if (page.html_checks) {
        const incoming = page.html_checks;
        setHtmlChecks(previous => {
          const mergedFailed = Array.from(new Set([...(previous?.failed_ids ?? []), ...(incoming.failed_ids ?? [])]));
          return {
            verified_count: (previous?.verified_count ?? papers.length) + incoming.verified_count,
            unavailable_count: (previous?.unavailable_count ?? 0) + incoming.unavailable_count,
            failed_count: mergedFailed.length,
            failed_ids: mergedFailed,
          };
        });
      }
      setScanProgressNote(null);
    } catch (err) {
      if (isAbortError(err) || epoch !== requestEpochRef.current) return;
      const msg = err instanceof ApiError ? err.detail : t('catalog.moreFailedDefault');
      setCatalogError(msg);
      setScanProgressNote(null);
    } finally {
      if (!controller.signal.aborted && epoch === requestEpochRef.current) {
        setLoadingMore(false);
      }
    }
  }, [
    catalogLoading,
    loadingMore,
    hasMore,
    nextCursor,
    cacheStatus,
    fetchedAt,
    warnings,
    papers,
    q,
    selectedFields,
    sort,
    dateFrom,
    dateTo,
  ]);

  const handleRecheckFailed = useCallback(async () => {
    const failedIds = htmlChecks?.failed_ids ?? [];
    if (!failedIds.length || recheckingFailed || catalogLoading) return;
    setRecheckingFailed(true);
    try {
      const result = await recheckHtmlEditions(failedIds);
      if (result.papers.length > 0) {
        setPapers(previous => {
          const existing = new Set(previous.map(p => p.id));
          return [...previous, ...result.papers.filter(p => !existing.has(p.id))];
        });
      }
      setHtmlChecks(previous => {
        const nextFailed = result.failed_ids ?? [];
        return {
          verified_count: (previous?.verified_count ?? papers.length) + result.papers.length,
          unavailable_count: (previous?.unavailable_count ?? 0) + (result.unavailable_ids?.length ?? 0),
          failed_count: nextFailed.length,
          failed_ids: nextFailed,
        };
      });
      if ((result.failed_ids?.length ?? 0) === 0) {
        setWarnings(previous => previous.filter(w => !/could not be checked/i.test(w)));
      }
    } catch (err) {
      if (!isAbortError(err)) {
        const msg = err instanceof ApiError ? err.detail : t('catalog.sourceBusy');
        setCatalogError(msg);
      }
    } finally {
      setRecheckingFailed(false);
    }
  }, [htmlChecks, recheckingFailed, catalogLoading, papers.length, t]);

  // Deep-link resolution when ?paper=<id> is set without an already-loaded Paper
  const resolveDeepLinkPaper = useCallback(
    async (paperId: string) => {
      if (mountedReaderPaperRef.current?.id === paperId) {
        setActivePaper(mountedReaderPaperRef.current);
        setDeepLinkLoading(false);
        setDeepLinkError(null);
        return;
      }
      const fromCatalog = papers.find((p) => p.id === paperId);
      if (fromCatalog) {
        setMountedReaderPaper(fromCatalog);
        setActivePaper(fromCatalog);
        setDeepLinkLoading(false);
        setDeepLinkError(null);
        return;
      }
      const fromLibrary = savedLibrary.find((item) => item.paper.id === paperId)?.paper;
      if (fromLibrary) {
        setMountedReaderPaper(fromLibrary);
        setActivePaper(fromLibrary);
        setDeepLinkLoading(false);
        setDeepLinkError(null);
        return;
      }

      deepLinkAbortRef.current?.abort();
      const controller = new AbortController();
      deepLinkAbortRef.current = controller;
      setDeepLinkLoading(true);
      setDeepLinkError(null);

      try {
        const paper = await fetchPaperById(paperId, controller.signal);
        if (controller.signal.aborted) return;
        setMountedReaderPaper(paper);
        setActivePaper(paper);
      } catch (err) {
        if (isAbortError(err)) return;
        const msg =
          err instanceof ApiError
            ? err.detail
            : `Unable to load paper ${paperId} from the catalogue.`;
        setDeepLinkError(msg);
      } finally {
        if (!controller.signal.aborted) {
          setDeepLinkLoading(false);
        }
      }
    },
    [papers, savedLibrary],
  );

  useEffect(() => {
    if (!deepLinkPaperId) {
      deepLinkAbortRef.current?.abort();
      setDeepLinkLoading(false);
      setDeepLinkError(null);
      return;
    }
    if (activePaper?.id === deepLinkPaperId) return;
    void resolveDeepLinkPaper(deepLinkPaperId);
  }, [deepLinkPaperId, activePaper?.id, resolveDeepLinkPaper]);

  // Sync mounted Workspace state from App's authoritative route transitions (popstate & navigatePath)
  useEffect(() => {
    if (syncedRouteSeq === routeSeq) return;
    setSyncedRouteSeq(routeSeq);
    if (!isWorkspaceLocation(routePathname, routeSearch)) return;

    const state = readUrlState(routeSearch);
    setTab(state.tab);
    setQ(state.q);
    setSearchDraft(state.q);
    setSelectedFields(state.fields);
    setSort(state.sort);
    setDateFrom(state.dateFrom);
    setDateTo(state.dateTo);
    if (state.view) setViewMode(state.view);
    setUsageOpen(Boolean(state.usage && !state.paperId));
    setMobileFiltersOpen(false);

    if (!state.paperId) {
      pushedPaperEntryRef.current = false;
      const shouldRestoreOpenerFocus = workspaceActiveRef.current && hadPaperOpenRef.current;
      const shouldUnmountReader = explicitReaderCloseRef.current;
      explicitReaderCloseRef.current = false;
      if (shouldUnmountReader) {
        setMountedReaderPaper(null);
      }
      setActivePaper(null);
      setDeepLinkPaperId(null);
      setDeepLinkError(null);
      setDeepLinkLoading(false);
      if (state.chatId) {
        setChatLinkId(state.chatId);
      } else {
        setChatLinkId(null);
        setChatLinkLoading(false);
        setChatLinkError('');
      }
      if (shouldRestoreOpenerFocus) {
        const opener = openerElementRef.current;
        openerElementRef.current = null;
        requestAnimationFrame(() => opener?.focus());
      } else {
        openerElementRef.current = null;
      }
    } else {
      explicitReaderCloseRef.current = false;
      setChatLinkId(null);
      setChatLinkLoading(false);
      setChatLinkError('');
      setActivePaper((previous) => {
        if (previous?.id === state.paperId) return previous;
        if (mountedReaderPaperRef.current?.id === state.paperId) return mountedReaderPaperRef.current;
        return null;
      });
      setDeepLinkPaperId(state.paperId);
    }
  }, [routeSeq, syncedRouteSeq, routePathname, routeSearch]);

  const handleSelectTab = useCallback((nextTab: NavTab) => {
    setTab(nextTab);
    setUsageOpen(false);
    setDeepLinkPaperId(null);
    setDeepLinkError(null);
    setDeepLinkLoading(false);
    setChatLinkId(null);
    setChatLinkLoading(false);
    setChatLinkError('');
    setMobileFiltersOpen(false);
  }, []);

  const handleOpenConversationById = useCallback((conversationId: string) => {
    const trimmed = conversationId.trim();
    if (!trimmed) return;
    setUsageOpen(false);
    setUsageInitialAction('overview');
    explicitReaderCloseRef.current = false;
    pushedPaperEntryRef.current = true;
    const params = new URLSearchParams(window.location.search);
    params.delete('usage');
    params.delete('paper');
    params.set('chat', trimmed);
    window.history.pushState(null, '', `${window.location.pathname}?${params.toString()}`);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, []);

  const openPaper = useCallback(
    (paper: Paper, passage?: ReaderPassage) => {
      openerElementRef.current = document.activeElement as HTMLElement | null;
      explicitReaderCloseRef.current = false;
      setMountedReaderPaper(passage ? { ...paper, passage } : paper);
      setActivePaper(paper);
      setDeepLinkPaperId(paper.id);
      setDeepLinkError(null);
      setDeepLinkLoading(false);

      const nextSearch = buildUrlSearch({
        q,
        fields: selectedFields,
        sort,
        dateFrom,
        dateTo,
        tab,
        view: viewMode,
        paperId: paper.id,
      });
      if (window.location.search !== nextSearch) {
        window.history.pushState({ paperId: paper.id }, '', `${window.location.pathname}${nextSearch}`);
        pushedPaperEntryRef.current = true;
      }
    },
    [q, selectedFields, sort, dateFrom, dateTo, tab, viewMode],
  );

  const closeReader = useCallback(() => {
    if (pushedPaperEntryRef.current) {
      explicitReaderCloseRef.current = true;
      pushedPaperEntryRef.current = false;
      window.history.back();
      return;
    }
    explicitReaderCloseRef.current = false;
    setMountedReaderPaper(null);
    setActivePaper(null);
    setDeepLinkPaperId(null);
    setDeepLinkError(null);
    setDeepLinkLoading(false);
    const nextSearch = buildUrlSearch({
      q,
      fields: selectedFields,
      sort,
      dateFrom,
      dateTo,
      tab,
      view: viewMode,
      paperId: null,
    });
    window.history.replaceState(null, '', `${window.location.pathname}${nextSearch}`);
    requestAnimationFrame(() => openerElementRef.current?.focus());
  }, [q, selectedFields, sort, dateFrom, dateTo, tab, viewMode]);

  // Escape closes Reader or deep-link overlay if not already consumed by Reader
  useEffect(() => {
    if (!activePaper && !deepLinkPaperId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (!active) return;
      if (e.key === 'Escape' && !e.defaultPrevented) {
        closeReader();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, activePaper, deepLinkPaperId, closeReader]);

  const handleToggleSave = useCallback((paper: Paper) => {
    setSavedLibrary((prev) => {
      const exists = prev.some((item) => item.paper.id === paper.id);
      if (exists) {
        return prev.filter((item) => item.paper.id !== paper.id);
      }
      return [{ paper, savedAt: new Date().toISOString() }, ...prev];
    });
  }, []);

  const handleToggleField = useCallback((fieldId: string) => {
    setSelectedFields((prev) =>
      prev.includes(fieldId) ? prev.filter((id) => id !== fieldId) : [...prev, fieldId],
    );
  }, []);

  const handleApplyDatePreset = useCallback((preset: Exclude<DatePreset, 'custom'>) => {
    const range = computeDateRangeForPreset(preset);
    setDateFrom(range.dateFrom);
    setDateTo(range.dateTo);
  }, []);

  const handleChangeDateRange = useCallback((nextFrom: string, nextTo: string) => {
    setDateFrom(nextFrom);
    setDateTo(nextTo);
  }, []);

  const handleResetAllFilters = useCallback(() => {
    setQ('');
    setSearchDraft('');
    setSelectedFields([]);
    setDateFrom('');
    setDateTo('');
    setSort('newest');
    setArxivMode('all');
  }, []);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = searchDraft.trim();
    if (tab !== 'discover') setTab('discover');
    if (stemConfig && searchSource === 'arxiv' && availableStemSources.includes('crossref') && isExternalDoiQuery(trimmed)) {
      setSearchSource('crossref');
      setArxivMode('all');
      setStemView('search');
      setQ(trimmed);
      setStemSearchSeq((s) => s + 1);
      return;
    }
    if (stemConfig && (searchSource !== 'arxiv' || arxivMode !== 'all')) {
      setStemView('search');
      setQ(trimmed);
      if (trimmed && sort === 'newest') setSort('relevance');
      setStemSearchSeq((s) => s + 1);
      return;
    }
    if (stemView !== 'search') setStemView('search');
    if (trimmed === q.trim() && tab === 'discover') {
      void runCatalogQuery();
      return;
    }
    setQ(trimmed);
    setSort(trimmed ? 'relevance' : 'newest');
  };

  const handleClearSearch = () => {
    setSearchDraft('');
    setQ('');
    setSort('newest');
    if (stemModeActive && stemView === 'search') {
      setStemSearchSeq((s) => s + 1);
    }
    searchInputRef.current?.focus();
  };

  const activeFilterCount =
    selectedFields.length + (dateFrom || dateTo ? 1 : 0) + (q.trim() ? 1 : 0);

  const hasActiveSidebarFilters = selectedFields.length > 0 || Boolean(dateFrom || dateTo);

  const readerVisible = Boolean(activePaper && mountedReaderPaper && activePaper.id === mountedReaderPaper.id);

  return (
    <>
      {mountedReaderPaper && (
        <div
          style={{ display: readerVisible ? undefined : 'none' }}
          aria-hidden={!readerVisible || undefined}
        >
          <Suspense fallback={<div className="deeplink-shell" role="status">{t('catalog.openingRoom')}</div>}>
            <Reader
              key={mountedReaderPaper.id}
              paper={mountedReaderPaper}
              passage={mountedReaderPaper.passage}
              ownerId={user.id}
              onClose={closeReader}
              active={active && readerVisible}
              onHome={onHome}
              theme={theme}
              onSelectTheme={onSelectTheme}
              user={user}
              onOpenAdmin={onOpenAdmin}
              onOpenAccount={onOpenAccount}
              onLogout={onLogout}
              onOpenConversation={handleOpenConversationById}
              onOpenLibrary={() => {
                explicitReaderCloseRef.current = false;
                pushedPaperEntryRef.current = false;
                setMountedReaderPaper(null);
                setActivePaper(null);
                setDeepLinkPaperId(null);
                setTab('library');
              }}
            />
          </Suspense>
        </div>
      )}

      {!readerVisible && (chatLinkLoading || chatLinkError ? (
        <div className="deeplink-shell" role="status"><div className="deeplink-card">
          <h1 className="state-title">{chatLinkLoading ? t('catalog.openingConv') : t('catalog.couldNotOpenConv')}</h1>
          {chatLinkError && <p role="alert">{t('catalog.unableLoadConv')}</p>}
          <button className="btn btn-secondary" onClick={() => { setChatLinkId(null); setChatLinkLoading(false); setChatLinkError(''); setTab('history'); }}>{t('catalog.backToConv')}</button>
        </div></div>
      ) : deepLinkPaperId && (deepLinkLoading || deepLinkError) ? (
        <div className="deeplink-shell" role="dialog" aria-modal="true" aria-label={t('catalog.loadingPaper')}>
          <div className="deeplink-card">
            {deepLinkLoading ? (
              <>
                <div className="spinner-ring" aria-hidden="true" />
                <h1 className="state-title">{t('catalog.openingPaper', { id: deepLinkPaperId })}</h1>
                <p className="state-body">
                  {t('catalog.loadingPaperBody')}
                </p>
                <button type="button" className="btn btn-secondary" onClick={closeReader}>
                  <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                  <span>{t('catalog.backToCatalog')}</span>
                </button>
              </>
            ) : (
              <>
                <div className="state-icon-wrap is-error" aria-hidden="true">
                  <AlertCircle size={24} strokeWidth={1.65} />
                </div>
                <h1 className="state-title">{t('catalog.couldNotOpenPaper')}</h1>
                <p className="state-body">{catalogErrorText(deepLinkError ?? '', t)}</p>
                <div className="state-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => void resolveDeepLinkPaper(deepLinkPaperId)}
                  >
                    <RefreshCw size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('usage.retry')}</span>
                  </button>
                  <button type="button" className="btn btn-secondary" onClick={closeReader}>
                    <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('catalog.backToCatalog')}</span>
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      ) : (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        {t('nav.skipToContent')}
      </a>

      <Header
        tab={tab}
        onSelectTab={handleSelectTab}
        savedCount={savedLibrary.length}
        notesCount={notesCount}
        theme={theme}
        onSelectTheme={onSelectTheme}
        activeFilterCount={activeFilterCount}
        mobileFiltersOpen={mobileFiltersOpen}
        onToggleMobileFilters={() => setMobileFiltersOpen((prev) => !prev)}
        filterButtonRef={filterButtonRef}
        onBrandClick={onHome}
        user={user}
        walletSummary={walletSummary}
        onOpenUsage={() => { setUsageInitialAction('overview'); setUsageOpen(true); }}
        onOpenRedeem={() => { setUsageInitialAction('redeem'); setUsageOpen(true); }}
        onOpenUpgrade={() => { setUsageInitialAction('plans'); setUsageOpen(true); }}
        onOpenAccount={onOpenAccount}
        onOpenAdmin={onOpenAdmin}
        onLogout={onLogout}
      />

      <main id="main-content" className="page-main">
        {libraryStorageError && (
          <p className="warnings-banner" role="alert">
            {t('catalog.libraryStorageError')}
          </p>
        )}
        {tab === 'discover' ? (
          <div className="discover-stage">
            {!introDismissed && !usageOpen && !activePaper && !deepLinkPaperId && !chatLinkLoading && !chatLinkError && (
              <ResearchIntro
                surface="discover"
                signedIn={true}
                onPrimaryAction={() => {
                  searchInputRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
                  searchInputRef.current?.focus();
                }}
                onDismiss={onDismissIntro}
              />
            )}
            {/* Editorial Hero */}
            <section
              className="hero-band"
              aria-labelledby="hero-heading"
            >
              <div className="hero-inner">
                <div className="hero-copy">
                  <p className="eyebrow">
                    <span>{t('workspace.eyebrow')}</span>
                  </p>
                  <h1 id="hero-heading" className="hero-title">
                    <span className="hero-title-line">{t('workspace.heroLine1')}</span>
                    <span className="hero-title-line hero-title-line--second">
                      {t('workspace.heroLine2Prefix')} <em>{t('workspace.heroLine2Accent')}</em>
                    </span>
                  </h1>
                  <p className="hero-coverage-note">
                    {t('workspace.heroSub')}
                  </p>

                  <div ref={searchDockRef} className={`hero-search-dock${stemConfig ? ' has-controls' : ''}`}>
                    <form
                      className="hero-search-form"
                      role="search"
                      aria-label={t('catalog.searchAria')}
                      onSubmit={event => { setSearchGuideOpen(false); handleSearchSubmit(event); }}
                    >
                      <div className="search-input-box">
                        <Search
                          size={18}
                          strokeWidth={1.75}
                          className="search-leading-icon"
                          aria-hidden="true"
                        />
                        <input
                          ref={searchInputRef}
                          type="search"
                          maxLength={240}
                          className="hero-search-input"
                          placeholder={activeSearchPlaceholder}
                          value={searchDraft}
                          onChange={(e) => {
                            const next = e.target.value;
                            setSearchDraft(next);
                            if (!next && q) {
                              setQ('');
                              setSort('newest');
                              if (stemModeActive && stemView === 'search') {
                                setStemSearchSeq((s) => s + 1);
                              }
                            }
                          }}
                          aria-label={activeSearchPlaceholder}
                        />
                        {searchDraft ? (
                          <button
                            type="button"
                            className="search-clear-btn"
                            onClick={handleClearSearch}
                            aria-label={t('workspace.clearSearch')}
                          >
                            <X size={15} strokeWidth={1.75} aria-hidden="true" />
                          </button>
                        ) : (
                          <kbd className="search-kbd" aria-hidden="true">
                            /
                          </kbd>
                        )}
                      </div>
                      {stemConfig && (
                        <button
                          ref={searchOptionsRef}
                          type="button"
                          className={`hero-options-toggle ${searchGuideOpen ? 'is-active' : ''}`}
                          aria-label={locale === 'vi' ? 'Tùy chọn tìm kiếm' : 'Search options'}
                          title={`${locale === 'vi' ? 'Tùy chọn tìm kiếm' : 'Search options'} · ${stemSourceLabel(searchSource, stemCopy)}`}
                          aria-expanded={searchGuideOpen}
                          aria-controls="hero-search-options"
                          onClick={() => setSearchGuideOpen(open => !open)}
                        >
                          <SlidersHorizontal size={15} aria-hidden="true" />
                          <span>{stemView === 'saved' ? stemCopy.tabSaved : stemView === 'feed' ? stemCopy.tabFeed : stemSourceLabel(searchSource, stemCopy)}</span>
                          <ChevronDown size={12} aria-hidden="true" />
                        </button>
                      )}
                      <button type="submit" className="btn btn-primary search-submit-btn">
                        {searchSource === 'crossref' ? stemCopy.resolveDoi : t('workspace.searchBtn')}
                      </button>
                    </form>

                    {stemConfig && searchGuideOpen && (
                      <div id="hero-search-options" className="hero-guide-popover" role="region" aria-label={locale === 'vi' ? 'Tùy chọn tìm kiếm' : 'Search options'}>
                        <div className="hero-guide-head">
                          <strong>{locale === 'vi' ? 'Tùy chọn tìm kiếm' : 'Search options'}</strong>
                          <button type="button" className="hero-guide-close" aria-label={stemCopy.closePanel}
                            onClick={() => { setSearchGuideOpen(false); searchOptionsRef.current?.focus(); }}>
                            <X size={14} aria-hidden="true" />
                          </button>
                        </div>
                        <div className="hero-guide-grid">
                          <div className="hero-guide-col">
                            <span className="hero-guide-col-label">{stemCopy.guideSources}</span>
                            {availableStemSources.map(src => (
                              <button key={src} type="button"
                                className={`hero-guide-item ${stemView === 'search' && searchSource === src ? 'is-active' : ''}`}
                                aria-pressed={stemView === 'search' && searchSource === src}
                                onClick={() => selectDockSource(src)}>
                                <span className={`hero-guide-item-title is-${src}`}>
                                  {renderSourceIcon(src)}<span>{stemSourceLabel(src, stemCopy)}</span>
                                </span>
                                <span className="hero-guide-item-desc">{src === 'openalex' ? stemCopy.hintOpenalex : src === 'combined' ? stemCopy.hintCombined : src === 'crossref' ? stemCopy.hintCrossref : stemCopy.hintArxiv}</span>
                              </button>
                            ))}
                          </div>
                          <div className="hero-guide-col">
                            {searchSource === 'arxiv' && (
                              <div className="hero-options-scope">
                                <label htmlFor="hero-search-scope" className="hero-guide-col-label">{stemCopy.scopeLabel}</label>
                                <select id="hero-search-scope" className="select-control" aria-label={stemCopy.scopeLabel}
                                  aria-describedby="hero-search-scope-hint" value={arxivMode}
                                  onChange={event => {
                                    setArxivMode(event.target.value as StemSearchMode);
                                    setStemView('search');
                                    if (searchDraft.trim() || q.trim() || selectedFields.length > 0) {
                                      setQ(searchDraft.trim() || q.trim());
                                      setStemSearchSeq(value => value + 1);
                                    }
                                  }}>
                                  <option value="all">{stemCopy.scopeAll}</option>
                                  <option value="ti">{stemCopy.scopeTitle}</option>
                                  <option value="au">{stemCopy.scopeAuthor}</option>
                                </select>
                                <p id="hero-search-scope-hint" className="hero-guide-item-desc">{arxivMode === 'all' ? stemCopy.hintScopeAll : arxivMode === 'ti' ? stemCopy.hintScopeTitle : stemCopy.hintScopeAuthor}</p>
                              </div>
                            )}
                            {(stemConfig.library || stemConfig.feed) && <span className="hero-guide-col-label">{stemCopy.guideTools}</span>}
                            {stemConfig.library && (
                              <button type="button" className={`hero-guide-item ${stemView === 'saved' ? 'is-active' : ''}`}
                                aria-pressed={stemView === 'saved'}
                                onClick={() => { setStemView('saved'); setSearchGuideOpen(false); searchOptionsRef.current?.focus(); }}>
                                <span className="hero-guide-item-title"><Bookmark size={13} aria-hidden="true" /><span>{stemCopy.tabSaved}</span></span>
                                <span className="hero-guide-item-desc">{stemCopy.hintSaved}</span>
                              </button>
                            )}
                            {stemConfig.feed && (
                              <button type="button" className={`hero-guide-item ${stemView === 'feed' ? 'is-active' : ''}`}
                                aria-pressed={stemView === 'feed'}
                                onClick={() => { setStemView('feed'); setSearchGuideOpen(false); searchOptionsRef.current?.focus(); }}>
                                <span className="hero-guide-item-title"><Rss size={13} aria-hidden="true" /><span>{stemCopy.tabFeed}</span></span>
                                <span className="hero-guide-item-desc">{stemCopy.hintFeed}</span>
                              </button>
                            )}
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                </div>

              </div>
            </section>

            {stemModeActive && stemConfig ? (
              <StemDiscovery
                key={user.id}
                owner={user.id}
                onOpen={openPaper}
                embedded
                initialConfig={stemConfig}
                externalView={stemView}
                externalSource={searchSource}
                externalMode={arxivMode}
                externalQuery={q}
                externalField={selectedFields[0] || ''}
                externalSort={sort}
                searchSeq={stemSearchSeq}
                onSelectQuery={(nextQ) => {
                  setSearchDraft(nextQ);
                  setQ(nextQ);
                }}
                onSortChange={setSort}
                onFieldChange={(nextField) => setSelectedFields(nextField ? [nextField] : [])}
              />
            ) : (
            /* Workspace: Left Filter Sidebar + Paper Catalogue */
            <div className="workspace-grid">
              <FilterSidebar
                categories={localizedCategories}
                fieldsLoading={fieldsLoading}
                fieldsError={fieldsError}
                onRetryFields={() => void loadFields()}
                selectedFields={selectedFields}
                onToggleField={handleToggleField}
                onClearFields={() => setSelectedFields([])}
                dateFrom={dateFrom}
                dateTo={dateTo}
                onApplyDatePreset={handleApplyDatePreset}
                onChangeDateRange={handleChangeDateRange}
                onResetAll={handleResetAllFilters}
                hasActiveFilters={activeFilterCount > 0}
                mobileOpen={mobileFiltersOpen}
                onCloseMobile={closeMobileFilters}
              />

              <section className="catalog-pane" aria-label={t('catalog.catalogueAria')}
                data-loaded-query={completedQueryKeyRef.current === queryKey ? q.trim() : undefined}>
                {/* Toolbar */}
                <div className="catalog-toolbar">
                  <div className="catalog-status" aria-live="polite">
                    <span className="status-primary">
                      {catalogLoading
                        ? t('workspace.searching')
                        : t('workspace.exploreCount', { count: papers.length })}
                    </span>

                    {!catalogLoading && scannedCount > 0 && (
                      <span className="status-secondary">
                        · {t('workspace.officialHtmlSub')}
                      </span>
                    )}
                  </div>

                  <div className="toolbar-controls">
                    <label className="sort-label" htmlFor="catalog-sort">
                      {t('workspace.sortLabel')}
                    </label>
                    <select
                      id="catalog-sort"
                      className="select-control"
                      value={sort}
                      onChange={(e) => setSort(e.target.value as SortOption)}
                    >
                      <option value="newest">{t('workspace.sortNewest')}</option>
                      <option value="oldest">{t('workspace.sortOldest')}</option>
                      <option value="relevance">{t('workspace.sortRelevance')}</option>
                    </select>

                    <div className="view-toggle" role="group" aria-label={t('catalog.layoutViewAria')}>
                      <button
                        type="button"
                        className={`view-btn ${viewMode === 'grid' ? 'is-selected' : ''}`}
                        aria-pressed={viewMode === 'grid'}
                        aria-label={t('catalog.gridView')}
                        onClick={() => setViewMode('grid')}
                      >
                        <LayoutGrid size={15} strokeWidth={1.75} aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className={`view-btn ${viewMode === 'list' ? 'is-selected' : ''}`}
                        aria-pressed={viewMode === 'list'}
                        aria-label={t('catalog.listView')}
                        onClick={() => setViewMode('list')}
                      >
                        <List size={15} strokeWidth={1.75} aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                </div>

                {/* Active Filter Chips */}
                {activeFilterCount > 0 && (
                  <div className="active-filters-strip" aria-label={t('catalog.activeFiltersAria')}>
                    {q.trim() && (
                      <button
                        type="button"
                        className="active-chip"
                        onClick={handleClearSearch}
                        aria-label={t('catalog.removeQuery', { query: q.trim() })}
                      >
                        <span>{t('catalog.queryChip', { query: q.trim() })}</span>
                        <X size={12} strokeWidth={2} aria-hidden="true" />
                      </button>
                    )}
                    {selectedFields.map((fieldId) => (
                      <button
                        key={fieldId}
                        type="button"
                        className="active-chip"
                        onClick={() => handleToggleField(fieldId)}
                        aria-label={t('catalog.removeCategory', { category: fieldId })}
                      >
                        <span className="active-chip-mono">{fieldId}</span>
                        <X size={12} strokeWidth={2} aria-hidden="true" />
                      </button>
                    ))}
                    {(dateFrom || dateTo) && (
                      <button
                        type="button"
                        className="active-chip"
                        onClick={() => handleApplyDatePreset('all')}
                        aria-label={t('catalog.clearDateRangeAria')}
                      >
                        <span>
                          {t('catalog.dateChip', { from: dateFrom || '…', to: dateTo || t('catalog.today') })}
                        </span>
                        <X size={12} strokeWidth={2} aria-hidden="true" />
                      </button>
                    )}
                    <button
                      type="button"
                      className="text-btn text-btn-sm"
                      onClick={handleResetAllFilters}
                    >
                      {t('workspace.clearAll')}
                    </button>
                  </div>
                )}

                {/* Truthful Source Warnings */}
                {(() => {
                  const visibleWarnings = warnings.filter((w) => !/Atom API/i.test(w));
                  const hasFailedChecks = (htmlChecks?.failed_ids?.length ?? 0) > 0;
                  return visibleWarnings.length > 0 ? (
                    <div className="warnings-banner" role="status">
                      <AlertCircle size={16} strokeWidth={1.75} aria-hidden="true" />
                      <ul>
                        {visibleWarnings.map((w, idx) => (
                          <li key={idx}>{catalogWarningText(w, t, htmlChecks)}</li>
                        ))}
                      </ul>
                      <div className="warnings-actions">
                        {hasFailedChecks && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={recheckingFailed || catalogLoading}
                            onClick={() => void handleRecheckFailed()}
                          >
                            <RefreshCw size={13} className={recheckingFailed ? 'spin-icon' : undefined} aria-hidden="true" />
                            <span>{t(recheckingFailed ? 'catalog.recheckingFailed' : 'catalog.retryFailedChecks')}</span>
                          </button>
                        )}
                        <button type="button" className="text-btn" disabled={catalogLoading} onClick={() => void runCatalogQuery(true)}>
                          {t('catalog.refreshResults')}
                        </button>
                      </div>
                    </div>
                  ) : null;
                })()}

                {/* Main Content Area */}
                {catalogLoading ? (
                  <div className="loading-region" aria-busy="true">
                    <CatalogLoading message={scanProgressText} onCancel={() => {
                      catalogAbortRef.current?.abort();
                      requestEpochRef.current += 1;
                      setCatalogLoading(false);
                      setLoadingMore(false);
                      setCatalogError('Search cancelled');
                    }} />
                    {papers.length > 0 && <div className={`paper-collection is-${viewMode}`}>
                      {papers.map(paper => <PaperCard key={paper.id} paper={paper}
                        isSaved={savedIdSet.has(paper.id)} onOpen={openPaper}
                        onToggleSave={handleToggleSave} categoryNames={categoryNames} />)}
                    </div>}
                    <div className={`paper-collection is-${viewMode}`}>
                      {Array.from({ length: papers.length ? 2 : 6 }).map((_, idx) => (
                        <div key={idx} className="paper-card is-skeleton" aria-hidden="true">
                          <div className="skel-row">
                            <span className="skel-pill" />
                            <span className="skel-pill skel-pill-sm" />
                          </div>
                          <div className="skel-title" />
                          <div className="skel-title skel-title-short" />
                          <div className="skel-line" />
                          <div className="skel-line" />
                          <div className="skel-line skel-line-short" />
                          <div className="skel-footer" />
                        </div>
                      ))}
                    </div>
                  </div>
                ) : catalogError && papers.length === 0 ? (
                  <div className="state-card" role="alert">
                    <div className="state-icon-wrap is-error" aria-hidden="true">
                      <AlertCircle size={24} strokeWidth={1.65} />
                    </div>
                    <h2 className="state-title">{t('catalog.loadFailedTitle')}</h2>
                    <p className="state-body">{catalogErrorText(catalogError, t)}</p>
                    <div className="state-actions">
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => void runCatalogQuery()}
                      >
                        <RefreshCw size={15} strokeWidth={1.75} aria-hidden="true" />
                        <span>{t('usage.retry')}</span>
                      </button>
                      {activeFilterCount > 0 && (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          onClick={handleResetAllFilters}
                        >
                          <RotateCcw size={15} strokeWidth={1.75} aria-hidden="true" />
                          <span>{t('catalog.resetFiltersBtn')}</span>
                        </button>
                      )}
                    </div>
                  </div>
                ) : papers.length === 0 && hasMore && nextCursor ? (
                  <div className="state-card">
                    <h2 className="state-title">{t('catalog.noVerifiedBatch')}</h2>
                    <p className="state-body">
                      {t('catalog.noVerifiedBatchBody', { count: scannedCount })}
                    </p>
                    <div className="state-actions">
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={loadingMore}
                        onClick={() => void handleLoadMore()}
                      >
                        <RefreshCw size={15} strokeWidth={1.75} aria-hidden="true" />
                        <span>{t(loadingMore ? 'catalog.scanningBtn' : 'catalog.scanNextBatch')}</span>
                      </button>
                      {hasActiveSidebarFilters && (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          onClick={handleResetAllFilters}
                        >
                          {t('catalog.resetFiltersBtn')}
                        </button>
                      )}
                    </div>
                  </div>
                ) : papers.length === 0 ? (
                  <div className="state-card">
                    <h2 className="state-title">{t('catalog.noVerifiedMatched')}</h2>
                    <p className="state-body">
                      {scannedCount > 0
                        ? t('catalog.noVerifiedBatchBody', { count: scannedCount })
                        : t('catalog.noVerifiedMatchedBody')}
                    </p>
                    {activeFilterCount > 0 && (
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={handleResetAllFilters}
                      >
                        <RotateCcw size={15} strokeWidth={1.75} aria-hidden="true" />
                        <span>{t('catalog.resetSearchFiltersBtn')}</span>
                      </button>
                    )}
                  </div>
                ) : (
                  <>
                    <div className={`paper-collection is-${viewMode}`}>
                      {papers.map((paper) => (
                        <PaperCard
                          key={paper.id}
                          paper={paper}
                          isSaved={savedIdSet.has(paper.id)}
                          onOpen={openPaper}
                          onToggleSave={handleToggleSave}
                          categoryNames={categoryNames}
                        />
                      ))}
                    </div>

                    {catalogError && (
                      <div className="inline-error-bar" role="alert">
                        <span>{catalogErrorText(catalogError, t)}</span>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => void (catalogErrorAction === 'more' && nextCursor ? handleLoadMore() : runCatalogQuery())}
                        >
                          {t('usage.retry')}
                        </button>
                      </div>
                    )}

                    <div className="pagination-bar">
                      <p className="pagination-summary">
                        {t('catalog.pagination', { count: papers.length, scanned: scannedCount })}
                        {htmlChecks && htmlChecks.unavailable_count > 0 && (
                          <> · {t('catalog.unavailableSummary', { count: htmlChecks.unavailable_count })}</>
                        )}
                      </p>

                      {hasMore && nextCursor ? (
                        <button
                          type="button"
                          className="btn btn-secondary btn-load-more"
                          disabled={loadingMore}
                          onClick={() => void handleLoadMore()}
                        >
                          {loadingMore ? (
                            <>
                              <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                              <span>
                                {t(scanProgressNote ? 'catalog.scanningHtmlBtn' : 'catalog.loadingMoreBtn')}
                              </span>
                            </>
                          ) : (
                            <span>{t('workspace.loadMore')}</span>
                          )}
                        </button>
                      ) : (
                        <span className="pagination-end">{t('workspace.endOfResults')}</span>
                      )}
                    </div>
                  </>
                )}
              </section>
            </div>
            )}
          </div>
        ) : tab === 'notes' ? (
          <NotebookView
            onOpenPaper={openPaper}
            onBrowseDiscover={() => handleSelectTab('discover')}
            onCountChange={setNotesCount}
          />
        ) : tab === 'history' ? (
          <HistoryView onOpenConversation={(paper, chatId) => {
            if (!workspaceActiveRef.current) return;
            explicitReaderCloseRef.current = false;
            pushedPaperEntryRef.current = true;
            setMountedReaderPaper(paper);
            setActivePaper(paper);
            setDeepLinkPaperId(paper.id);
            const params = new URLSearchParams(window.location.search);
            params.set('paper', paper.id);
            params.set('chat', chatId);
            window.history.pushState(null, '', `${window.location.pathname}?${params}`);
            window.dispatchEvent(new PopStateEvent('popstate'));
          }} onConversationDeleted={(chatId) => {
            if (chatLinkId === chatId) {
              setChatLinkId(null);
              setChatLinkLoading(false);
              setChatLinkError('');
            }
          }} onBrowseDiscover={() => handleSelectTab('discover')} />
        ) : (
          <LibraryView
            savedPapers={savedLibrary}
            viewMode={viewMode}
            onChangeViewMode={setViewMode}
            onOpenPaper={openPaper}
            onToggleSave={handleToggleSave}
            onClearLibrary={() => setSavedLibrary([])}
            onBrowseDiscover={() => handleSelectTab('discover')}
            categoryNames={categoryNames}
          />
        )}
      </main>


      {usageOpen && !activePaper && !deepLinkPaperId && (
        <Suspense fallback={null}>
          <UsageDashboard
            onClose={() => { setUsageOpen(false); setUsageInitialAction('overview'); }}
            onBalanceChanged={setWalletSummary}
            onOpenConversation={handleOpenConversationById}
            userEmail={user.email}
            initialAction={usageInitialAction}
          />
        </Suspense>
      )}
    </div>
      ))}
    </>
  );
};

const THEME_META_COLORS: Record<ThemeMode, string> = {
  light: '#faf8f5',
  dark: '#0f141c',
};

export const App: React.FC = () => {
  const { t } = useI18n();
  const { user, token, loading, openAuth, openAccount, logout } = useAuth();
  const [theme, setTheme] = useState<ThemeMode>(() => loadTheme(user?.id));
  const userIdRef = useRef<string | undefined>(user?.id);
  userIdRef.current = user?.id;

  // Media protection: block dragging and media-specific context menu on Semagist-owned assets,
  // while never interfering with scientific figures inside PaperSource's Shadow DOM.
  useEffect(() => {
    const isPaperSourceEvent = (event: Event) =>
      typeof event.composedPath === 'function' &&
      event.composedPath().some(
        (node) =>
          (typeof ShadowRoot !== 'undefined' && node instanceof ShadowRoot) ||
          (node instanceof Element && node.classList.contains('pl-paper-content')),
      );
    const onDragStart = (event: DragEvent) => {
      if (isPaperSourceEvent(event)) return;
      const target = event.target;
      if (target instanceof HTMLImageElement || target instanceof HTMLVideoElement) {
        event.preventDefault();
      }
    };
    const onContextMenu = (event: MouseEvent) => {
      if (isPaperSourceEvent(event)) return;
      const target = event.target;
      if (target instanceof HTMLVideoElement || target instanceof HTMLImageElement) {
        event.preventDefault();
      }
    };
    document.addEventListener('dragstart', onDragStart, true);
    document.addEventListener('contextmenu', onContextMenu, true);
    return () => {
      document.removeEventListener('dragstart', onDragStart, true);
      document.removeEventListener('contextmenu', onContextMenu, true);
    };
  }, []);
  const [pathname, setPathname] = useState<string>(() => {
    if (typeof window === 'undefined') return '/';
    const p = window.location.pathname || '/';
    if (p === '/admin/') {
      try {
        window.history.replaceState(null, '', `/admin${window.location.search}${window.location.hash}`);
      } catch {
        // Ignore history restrictions.
      }
      return '/admin';
    }
    return p;
  });
  const pendingUrl = useMemo(() => readUrlState(), []);
  const autoOpenedAdminLoginRef = useRef(false);
  const paths = productPaths(window.location.protocol, window.location.pathname);
  const [search, setSearch] = useState<string>(() => (typeof window !== 'undefined' ? window.location.search : ''));
  const [routeSeq, setRouteSeq] = useState(0);
  const [workspaceRoute, setWorkspaceRoute] = useState(() => isWorkspaceLocation(window.location.pathname, window.location.search));
  const [workspaceVisited, setWorkspaceVisited] = useState(workspaceRoute);
  const [introDismissed, setIntroDismissed] = useState<boolean>(() => isResearchIntroDismissed());

  const handleDismissIntro = useCallback(() => {
    dismissResearchIntro();
    setIntroDismissed(true);
  }, []);

  const isAdminRoute = isAdminLocation(pathname, search);
  const paymentReturn = parsePaymentReturnRoute(pathname, search);
  const checkoutPlan = parsePaymentCheckoutRoute(pathname, search);

  const navigatePath = useCallback((nextPath: string) => {
    if (typeof window !== 'undefined' && window.location.pathname + window.location.search !== nextPath) {
      window.history.pushState(null, '', nextPath);
    }
    const nextPathname = window.location.pathname || '/';
    const nextSearch = window.location.search || '';
    setPathname(nextPathname);
    setSearch(nextSearch);
    setRouteSeq((seq) => seq + 1);
    const workspace = isWorkspaceLocation(nextPathname, nextSearch);
    setWorkspaceRoute(workspace);
    if (workspace) setWorkspaceVisited(true);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, []);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onPopState = () => {
      const nextPathname = window.location.pathname || '/';
      const nextSearch = window.location.search || '';
      setPathname(nextPathname);
      setSearch(nextSearch);
      setRouteSeq((seq) => seq + 1);
      const workspace = isWorkspaceLocation(nextPathname, nextSearch);
      setWorkspaceRoute(workspace);
      if (workspace) setWorkspaceVisited(true);
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    const metaTheme = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    if (metaTheme) metaTheme.content = THEME_META_COLORS[theme];
    persistTheme(theme);
  }, [theme]);

  useEffect(() => {
    if (!user?.id) return;
    const savedForUser = loadUserTheme(user.id);
    if (savedForUser) {
      setTheme(savedForUser);
    }
  }, [user?.id]);

  useEffect(() => {
    if (!loading && (!user || !token) && isAdminRoute && !autoOpenedAdminLoginRef.current && !window.location.search) {
      autoOpenedAdminLoginRef.current = true;
      openAuth('login');
    }
  }, [loading, user, token, isAdminRoute, openAuth]);

  const themeTransitionTimerRef = useRef<number | null>(null);
  const handleSelectTheme = useCallback((nextTheme: ThemeMode) => {
    persistTheme(nextTheme, userIdRef.current);
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

    if (reduced || typeof document === 'undefined') {
      setTheme(nextTheme);
      return;
    }

    const docWithVt = document as Document & {
      startViewTransition?: (cb: () => void) => { finished: Promise<void> };
    };

    if (typeof docWithVt.startViewTransition === 'function') {
      try {
        docWithVt.startViewTransition(() => {
          flushSync(() => {
            document.documentElement.setAttribute('data-theme', nextTheme);
            setTheme(nextTheme);
          });
        });
        return;
      } catch {
        // Fallback to lightweight container transition below
      }
    }

    document.documentElement.classList.add('pl-theme-transitioning');
    if (themeTransitionTimerRef.current !== null) {
      window.clearTimeout(themeTransitionTimerRef.current);
    }
    themeTransitionTimerRef.current = window.setTimeout(() => {
      document.documentElement.classList.remove('pl-theme-transitioning');
      themeTransitionTimerRef.current = null;
    }, 280);
    setTheme(nextTheme);
  }, []);

  useEffect(() => {
    const selectFromSettings = (event: Event) => {
      const next = (event as CustomEvent<unknown>).detail;
      if (next === 'light' || next === 'dark') handleSelectTheme(next);
    };
    window.addEventListener('semagist:select-theme', selectFromSettings);
    return () => window.removeEventListener('semagist:select-theme', selectFromSettings);
  }, [handleSelectTheme]);

  const handleLogout = useCallback(() => {
    const state = readUrlState();
    if (state.paperId) {
      const nextSearch = buildUrlSearch({
        q: state.q,
        fields: state.fields,
        sort: state.sort,
        dateFrom: state.dateFrom,
        dateTo: state.dateTo,
        tab: state.tab,
        view: state.view ?? loadViewMode(),
        paperId: null,
      });
      window.history.replaceState(null, '', `${window.location.pathname}${nextSearch}`);
    }
    void logout();
    setWorkspaceVisited(false);
    navigatePath(paths.home);
  }, [logout, navigatePath, paths.home]);

  useEffect(() => {
    const onLoggedOut = () => {
      setWorkspaceVisited(false);
      if (isAdminLocation(window.location.pathname, window.location.search) || isWorkspaceLocation(window.location.pathname, window.location.search)) {
        navigatePath(paths.home);
      }
    };
    window.addEventListener('semagist-logged-out', onLoggedOut);
    return () => window.removeEventListener('semagist-logged-out', onLoggedOut);
  }, [navigatePath, paths.home]);

  const openWorkspace = useCallback(() => {
    navigatePath(explicitWorkspaceTarget(window.location.protocol, window.location.pathname));
    window.scrollTo(0, 0);
  }, [navigatePath]);

  const openHome = useCallback(() => {
    navigatePath(paths.home);
    window.scrollTo(0, 0);
  }, [navigatePath, paths.home]);

  const openAdmin = useCallback(() => {
    navigatePath(paths.admin);
    window.scrollTo(0, 0);
  }, [navigatePath, paths.admin]);

  const openUsageInWorkspace = useCallback(() => {
    const sep = paths.workspace.includes('?') ? '&' : '?';
    navigatePath(`${paths.workspace}${sep}usage=1`);
    window.scrollTo(0, 0);
  }, [navigatePath, paths.workspace]);

  const openConversation = useCallback((conversationId: string) => {
    const trimmed = conversationId.trim();
    if (!trimmed) return;
    const sep = paths.workspace.includes('?') ? '&' : '?';
    navigatePath(`${paths.workspace}${sep}chat=${encodeURIComponent(trimmed)}`);
    window.scrollTo(0, 0);
  }, [navigatePath, paths.workspace]);

  useEffect(() => {
    if (!user || !token) return;
    let pending: string | null = null;
    try {
      pending = sessionStorage.getItem(PENDING_CHECKOUT_PLAN_KEY);
      if (pending) sessionStorage.removeItem(PENDING_CHECKOUT_PLAN_KEY);
    } catch {
      pending = null;
    }
    if (pending === 'pro' || pending === 'max') {
      navigatePath(paymentCheckoutTarget(window.location.protocol, window.location.pathname, pending));
      window.scrollTo(0, 0);
    }
  }, [user, token, navigatePath]);

  if (loading) {
    return (
      <div className="deeplink-shell" role="status" aria-label={t('catalog.loadingApp')}>
        <div className="deeplink-card">
          <div className="spinner-ring" aria-hidden="true" />
          <h1 className="state-title">{t('catalog.preparingApp')}</h1>
          <p className="state-body">{t('catalog.checkingSession')}</p>
        </div>
      </div>
    );
  }

  if (!user || !token) {
    if (checkoutPlan) {
      return (
        <div className="deeplink-shell">
          <div className="deeplink-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '0.5rem' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem', fontWeight: 700 }}>
                <BrandLogo size={20} />
                <span>Semagist</span>
              </span>
              <ThemeSwitcher theme={theme} onSelectTheme={handleSelectTheme} compact />
            </div>
            <h1 className="state-title">{t('pay.portalHeading')}</h1>
            <p className="state-body">{t('pay.portalSignInBody')}</p>
            <div className="state-actions">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  try {
                    sessionStorage.setItem(PENDING_CHECKOUT_PLAN_KEY, checkoutPlan);
                  } catch {
                    // Ignore storage restrictions.
                  }
                  openAuth('login');
                }}
              >
                {t('nav.signIn')}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => navigatePath(paths.home)}
              >
                <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                <span>{t('pay.portalBackHome')}</span>
              </button>
            </div>
          </div>
        </div>
      );
    }
    if (paymentReturn) {
      return (
        <div className="deeplink-shell">
          <div className="deeplink-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '0.5rem' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem', fontWeight: 700 }}>
                <BrandLogo size={20} />
                <span>Semagist Billing</span>
              </span>
              <ThemeSwitcher theme={theme} onSelectTheme={handleSelectTheme} compact />
            </div>
            <h1 className="state-title">Sign In to Verify Payment</h1>
            <p className="state-body">
              Sign in to your Semagist account to check the server-verified status of your VietQR payment order.
            </p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={() => openAuth('login')}>
                Sign in
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => navigatePath('/')}>
                <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                <span>Back to Semagist</span>
              </button>
            </div>
          </div>
        </div>
      );
    }
    if (isAdminRoute) {
      return (
        <div className="deeplink-shell">
          <div className="deeplink-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '0.5rem' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem', fontWeight: 700 }}>
                <BrandLogo size={20} />
                <span>Semagist Admin</span>
              </span>
              <ThemeSwitcher theme={theme} onSelectTheme={handleSelectTheme} compact />
            </div>
            <div className="state-icon-wrap" aria-hidden="true">
              <Shield size={24} strokeWidth={1.65} />
            </div>
            <h1 className="state-title">Administrator Sign In Required</h1>
            <p className="state-body">
              Sign in with a verified Administrator or Super Admin account to access platform telemetry and controls.
            </p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={() => openAuth('login')}>
                Sign in as Administrator
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => navigatePath('/')}>
                <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                <span>Back to Semagist</span>
              </button>
            </div>
          </div>
        </div>
      );
    }

    return (
      <Suspense fallback={<div className="deeplink-shell" role="status">Opening Semagist…</div>}><Landing
        theme={theme}
        onSelectTheme={handleSelectTheme}
        pendingPaperId={pendingUrl.paperId}
        pendingQuery={pendingUrl.q}
        onOpenWorkspace={openWorkspace}
      /></Suspense>
    );
  }

  if (user.must_change_password) {
    return (
      <div
        className="app-shell"
        style={{ minHeight: '100vh', background: 'var(--bg-canvas)' }}
        aria-label="Password rotation required"
      />
    );
  }

  let adminContent: React.ReactNode = null;
  if (isAdminRoute) {
    if (user.role !== 'admin' && user.role !== 'super_admin') {
      adminContent = (
        <div className="deeplink-shell">
          <div className="deeplink-card" role="alert">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '0.5rem' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem', fontWeight: 700 }}>
                <BrandLogo size={20} />
                <span>Semagist</span>
              </span>
              <ThemeSwitcher theme={theme} onSelectTheme={handleSelectTheme} compact />
            </div>
            <div className="state-icon-wrap is-error" aria-hidden="true">
              <Shield size={24} strokeWidth={1.65} />
            </div>
            <h1 className="state-title">403 — Administrator Access Required</h1>
            <p className="state-body">
              Signed in as <strong>{user.email}</strong> (role: <code>{user.role}</code>). Administrator privileges are required to view <code>/admin</code>.
            </p>
            <div className="state-actions">
              <button type="button" className="btn btn-primary" onClick={() => navigatePath('/')}>
                <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                <span>Return to Semagist</span>
              </button>
              <button type="button" className="btn btn-secondary" onClick={handleLogout}>
                Sign out
              </button>
            </div>
          </div>
        </div>
      );
    } else {
    adminContent = (
      <Suspense
        fallback={
          <div className="deeplink-shell" role="status">
            <div className="deeplink-card">
              <div className="spinner-ring" aria-hidden="true" />
              <h1 className="state-title">Loading Admin Console</h1>
              <p className="state-body">Preparing analytics, user governance, and provider pricing metrics…</p>
            </div>
          </div>
        }
      >
        <AdminDashboard
          user={user}
          token={token}
          theme={theme}
          onSelectTheme={handleSelectTheme}
          onExitAdmin={openWorkspace}
          onOpenHome={openHome}
          onLogout={handleLogout}
        />
      </Suspense>
    );
    }
  }

  if (checkoutPlan) {
    return (
      <PaymentPortalView
        planId={checkoutPlan}
        userEmail={user.email}
        theme={theme}
        onSelectTheme={handleSelectTheme}
        onSelectPlan={(plan) => navigatePath(paymentCheckoutTarget(window.location.protocol, window.location.pathname, plan))}
        onBackHome={openHome}
        onOpenUsage={openUsageInWorkspace}
        onOpenWorkspace={openWorkspace}
      />
    );
  }

  if (paymentReturn) {
    return (
      <PaymentReturnView
        kind={paymentReturn.kind}
        orderId={paymentReturn.orderId}
        orderCode={paymentReturn.orderCode}
        theme={theme}
        onSelectTheme={handleSelectTheme}
        onOpenUsage={openUsageInWorkspace}
        onOpenWorkspace={openWorkspace}
      />
    );
  }

  return (
    <>
    {adminContent}
    {!workspaceRoute && !isAdminRoute && <Suspense fallback={<div className="deeplink-shell" role="status">{t('catalog.loadingApp')}</div>}><Landing theme={theme} onSelectTheme={handleSelectTheme} onOpenWorkspace={openWorkspace} onOpenConversation={openConversation} onOpenAdmin={user.role === 'admin' || user.role === 'super_admin' ? openAdmin : undefined} /></Suspense>}
    {workspaceVisited && <div style={{ display: workspaceRoute ? undefined : 'none' }} aria-hidden={!workspaceRoute || undefined}>
    <Workspace
      key={user.id}
      user={user}
      theme={theme}
      onSelectTheme={handleSelectTheme}
      onOpenAccount={openAccount}
      onOpenAdmin={user.role === 'admin' || user.role === 'super_admin' ? openAdmin : undefined}
      onLogout={handleLogout}
      active={workspaceRoute}
      routePathname={pathname}
      routeSearch={search}
      routeSeq={routeSeq}
      onHome={openHome}
      introDismissed={introDismissed}
      onDismissIntro={handleDismissIntro}
    />
    </div>}
    </>
  );
};

export default App;
